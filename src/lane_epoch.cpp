#include "lane_epoch.hpp"

#include <rte_cycles.h>
#include <rte_ethdev.h>
#include <rte_malloc.h>

#include <dlfcn.h>

#include <cinttypes>
#include <cstdio>

/* Mirror of struct rte_pmd_mlx5_txq_lane_status (prom-dpdk rte_pmd_mlx5.h).
 * The accessor checks the size we pass, so a layout change is caught at init. */
struct PmdLaneStatus {
    uint16_t wqe_ci;
    uint16_t wqe_pi;
    uint16_t wqe_free;
    uint16_t wqe_s;
    uint16_t elts_free;
    uint16_t log_group_size;
    uint16_t slot_wqebbs;
    uint16_t slot_max_pkts;
    uint64_t slots;
    uint64_t slot_pkts;
    uint64_t slots_full;
};
using lane_status_fn = int (*)(uint16_t, uint16_t, PmdLaneStatus *, size_t);
static lane_status_fn g_lane_status = nullptr;
static unsigned g_slot_wqebbs = 0; /* 0 = unknown (no accessor) */
static unsigned g_wqe_s = 0;       /* TX ring size in WQEBBs, 0 = unknown */

/* Mirror of struct rte_pmd_mlx5_txq_cq_status (prom-dpdk rte_pmd_mlx5.h). */
struct PmdCqStatus {
    uint16_t cq_ci;
    uint16_t cq_pi;
    uint16_t cq_step;
    uint16_t cqe_s;
    uint16_t cq_used;
    uint16_t cq_free;
    uint16_t cq_done;
    uint16_t reserved;
};
using cq_status_fn = int (*)(uint16_t, uint16_t, PmdCqStatus *, size_t);
static cq_status_fn g_cq_status = nullptr;
static unsigned g_cqe_s = 0;   /* TX CQ size in entries (shared by a mu_sq group), 0 = unknown */
static unsigned g_cq_step = 0; /* CQ entries between two of a lane's completion requests */

/* Mirror of struct rte_pmd_mlx5_txq_burst_stats (prom-dpdk rte_pmd_mlx5.h). */
struct PmdBurstStats {
    uint64_t calls;
    uint64_t passes;
    uint64_t doorbells;
};
using burst_stats_fn = int (*)(uint16_t, uint16_t, PmdBurstStats *, size_t);
static burst_stats_fn g_burst_stats = nullptr;

/* Mirror of struct rte_pmd_mlx5_txq_mu_group (prom-dpdk rte_pmd_mlx5.h): a TX
 * queue's mu_sq group and lane, and the port's group count. */
struct PmdMuGroup {
    uint16_t nb_groups;
    uint16_t group;
    uint16_t lane;
    uint16_t group_size;
    uint32_t master_sqn;
    uint32_t sqn;
};
using mu_group_fn = int (*)(uint16_t, uint16_t, PmdMuGroup *, size_t);
static mu_group_fn g_mu_group = nullptr;

using sw_sq_stats_fn = int (*)(uint16_t, uint16_t, PmdSwSqStats *, size_t);
static sw_sq_stats_fn g_sw_sq_stats = nullptr;
using sn_stats_fn = int (*)(uint16_t, uint16_t, PmdSnStats *, size_t);
static sn_stats_fn g_sn_stats = nullptr;

/* A PMD symbol: visible through RTLD_DEFAULT when the PMD is linked into the
 * app (the DOCA build); when EAL loaded it as a plugin (the no-DOCA build),
 * through the handle of the already loaded library (RTLD_NOLOAD). */
static void *pmd_sym(const char *name)
{
    void *p = dlsym(RTLD_DEFAULT, name);
    if (p != nullptr)
        return p;
    void *h = dlopen("librte_net_mlx5.so.26", RTLD_NOW | RTLD_NOLOAD);
    return h != nullptr ? dlsym(h, name) : nullptr;
}

TxSkipFn g_lane_tx_skip = nullptr;

int lane_skip_init(AppState &st)
{
    const AppConfig &cfg = st.cfg;
    /* --sn-recovery pmd: a dropped packet is just dropped here; the PMD posts the empty slot when the lane's
     * next packet shows the gap (a skip of the app's own would move the lane out of step) */
    const bool want_drops = !cfg.sn_pmd && cfg.app_drops_on() && cfg.skip_holes && cfg.musq_group_eff() > 1;
    const bool want = want_drops || cfg.sn_recovery;
    for (unsigned i = 0; i < st.nb_workers; i++) {
        WorkerCtx &w = st.workers[i];
        w.skip_holes = false;
        w.drop_every = cfg.test_drop_lane < 0 || static_cast<unsigned>(cfg.test_drop_lane) == i ? cfg.test_drop_every : 0;
        w.snr = WorkerCtx::SnRec{};
        /* --test-rx-loss / --test-stall-us: every worker, or the one given */
        w.rxloss_on = cfg.test_rx_loss != AppConfig::RxLoss::Off &&
                      (cfg.test_rx_loss_lane < 0 || static_cast<unsigned>(cfg.test_rx_loss_lane) == i);
        w.rxloss_ctr = 0;
        w.rxloss_thr = cfg.test_rx_loss_p >= 1.0 ? UINT64_MAX
                                                 : static_cast<uint64_t>(cfg.test_rx_loss_p * 18446744073709551616.0);
        w.stall_on = cfg.test_stall_us != 0 &&
                     (cfg.test_stall_lane < 0 || static_cast<unsigned>(cfg.test_stall_lane) == i);
    }
    char who[32];
    if (cfg.test_rx_loss != AppConfig::RxLoss::Off) {
        if (cfg.test_rx_loss_lane < 0)
            snprintf(who, sizeof(who), "every worker");
        else
            snprintf(who, sizeof(who), "worker %d", cfg.test_rx_loss_lane);
        APP_LOG_INFO("test RX loss %s on %s, before the app looks at the packets", cfg.test_rx_loss_spec.c_str(), who);
    }
    if (cfg.test_stall_us != 0) {
        if (cfg.test_stall_lane < 0)
            snprintf(who, sizeof(who), "every worker");
        else
            snprintf(who, sizeof(who), "worker %d", cfg.test_stall_lane);
        APP_LOG_INFO("test stall: %u us every %u ms on %s", cfg.test_stall_us, cfg.test_stall_every_ms, who);
    }
    if (cfg.sn_pmd) {
        const unsigned nq = cfg.nb_group_tx_queues();
        bool guard_on = false;
        for (unsigned q = 0; q < nq; q++) {
            PmdSnStats ss;
            if (!lane_sn_stats(st.workers[0].port_id, static_cast<uint16_t>(q), &ss) || !ss.on) {
                APP_LOG_ERR("--sn-recovery pmd: TX queue %u does not place by SN (needs a PMD built with "
                            "-DMLX5_MU_SN=1, MUSQ_BUILD=o3sn, and a mu_sq or --sw-sq-stride group)", q);
                return -1;
            }
            guard_on = guard_on || ss.guard;
        }
        APP_LOG_INFO("SN recovery in the PMD (devarg mu_sq_sn): %u lanes place the packet with SN s in slot "
                     "(s - %u) >> %u of its lane, from the SN %s; overload guard %s, no idle pad",
                     nq, cfg.sn_base, __builtin_ctz(cfg.musq_group_eff()),
                     cfg.sn_mac_pmd ? "the PMD's Rx burst takes from the destination MAC (mu_sq_sn_mac)"
                                    : "the lane leaves in the mbuf",
                     guard_on ? "on (mu_sq_sn_guard)" : "off");
    }
    if (!want) {
        if (cfg.app_drops_on() && !cfg.sn_pmd)
            APP_LOG_INFO("dropped packets are just dropped (%s)",
                         cfg.musq_group_eff() > 1 ? "--skip-holes off" : "no shared ring: nothing to keep in step");
        return 0;
    }
    g_lane_tx_skip = reinterpret_cast<TxSkipFn>(pmd_sym("rte_pmd_mlx5_tx_skip"));
    if (g_lane_tx_skip == nullptr) {
        APP_LOG_ERR("%s: this mlx5 PMD has no rte_pmd_mlx5_tx_skip (install the prom-dpdk build with it%s)",
                    cfg.sn_recovery ? "--sn-recovery on" : "--skip-holes on",
                    cfg.sn_recovery ? "" : ", or --skip-holes off");
        return -1;
    }
    const unsigned n = cfg.musq_group_eff();
    const uint64_t hz = rte_get_tsc_hz();
    /* R2 runs on the drain tick: the idle time in whole ticks, at least one */
    const uint64_t tick_us = cfg.tx_drain_us ? cfg.tx_drain_us : 1;
    const uint32_t pad_ticks =
        cfg.sn_idle_pad_us == 0 ? 0 : static_cast<uint32_t>((cfg.sn_idle_pad_us + tick_us - 1) / tick_us);
    if (cfg.sn_recovery)
        st.sn_lanes.assign(st.nb_workers, nullptr);
    for (unsigned i = 0; i < st.nb_workers; i++) {
        WorkerCtx &w = st.workers[i];
        const int r = g_lane_tx_skip(w.port_id, w.txbuf[0].queue_id, 0);
        if (r != 0) {
            APP_LOG_ERR("rte_pmd_mlx5_tx_skip on TX queue %u: %d (needs a mu_sq group or a software-shared SQ "
                        "with 1 packet per slot)", w.txbuf[0].queue_id, r);
            return -1;
        }
        w.skip_holes = want_drops;
        if (cfg.sn_recovery) {
            w.snr.on = true;
            w.snr.log_n = static_cast<uint8_t>(__builtin_ctz(n));
            w.snr.lane = w.lane_in_group;
            w.snr.base = cfg.sn_base;
            w.snr.guard_tsc = hz / 1000ULL * cfg.sn_guard_ms;
            w.snr.retry_tsc = cfg.sn_guard_ms ? hz / 1000000ULL * SN_SKIP_RETRY_US : 0;
            w.snr.idle_pad_ticks = pad_ticks;
            w.snr.meta = cfg.sn_meta;
            w.snr.mark = cfg.sn_mark;
            w.snr.meta_swap = cfg.sn_meta_swap;
            /* one RX and one TX queue per lcore (validate_config): the workers are in (group, lane) order */
            const unsigned slot = w.musq_group * n + w.lane_in_group;
            if (slot >= st.sn_lanes.size() || st.sn_lanes[slot] != nullptr) {
                APP_LOG_ERR("--sn-recovery: worker %u is not lane %u of group %u alone", i, w.lane_in_group, w.musq_group);
                return -1;
            }
            st.sn_lanes[slot] = &w.snr;
        }
    }
    if (cfg.sn_recovery) {
        for (unsigned i = 0; i < st.nb_workers; i++) {
            WorkerCtx &w = st.workers[i];
            w.snr.sib = &st.sn_lanes[w.musq_group * n];
            w.snr.nb_sib = pad_ticks ? static_cast<uint16_t>(n) : 0;
        }
        APP_LOG_INFO("SN recovery: lane i of %u places ESP SN s at its position (s - %u) >> %u; gaps become empty "
                     "slots (rte_pmd_mlx5_tx_skip), late packets are freed", n, cfg.sn_base, __builtin_ctz(n));
        if (cfg.sn_guard_ms)
            APP_LOG_INFO("SN recovery guard: skips short for %u ms -> the lane places at its fill count (order "
                         "lost until realigned); a new skip attempt at most every %u us meanwhile",
                         cfg.sn_guard_ms, SN_SKIP_RETRY_US);
        if (pad_ticks)
            APP_LOG_INFO("SN recovery idle pad: a lane idle for %u drain ticks (%u us) posts empty slots up to "
                         "its group's frontier", pad_ticks, static_cast<unsigned>(pad_ticks * tick_us));
    } else
        APP_LOG_INFO("dropped packets become empty slots on their lane (rte_pmd_mlx5_tx_skip), every %u-th packet "
                     "dropped per lcore", cfg.test_drop_every);
    return 0;
}

void lane_pmd_init()
{
    g_burst_stats = reinterpret_cast<burst_stats_fn>(pmd_sym("rte_pmd_mlx5_txq_burst_stats"));
    g_mu_group = reinterpret_cast<mu_group_fn>(pmd_sym("rte_pmd_mlx5_txq_mu_group"));
    g_sw_sq_stats = reinterpret_cast<sw_sq_stats_fn>(pmd_sym("rte_pmd_mlx5_txq_sw_sq_stats"));
    g_sn_stats = reinterpret_cast<sn_stats_fn>(pmd_sym("rte_pmd_mlx5_txq_sn_stats"));
}

static lane_status_fn resolve_lane_status();

bool lane_tx_mark_init()
{
    if (g_lane_status == nullptr)
        g_lane_status = resolve_lane_status();
    return g_lane_status != nullptr || g_sw_sq_stats != nullptr;
}

void lane_tx_mark(uint16_t port, uint16_t queue, unsigned lane, unsigned lanes, uint64_t posted, LaneTxMark *m)
{
    *m = LaneTxMark{};
    PmdSwSqStats ss = {};
    if (g_sw_sq_stats != nullptr && g_sw_sq_stats(port, queue, &ss, sizeof(ss)) == 0 && ss.group_size != 0) {
        m->sw = true;
        m->target = posted == 0 ? 0 : (posted - 1) * lanes + lane + 1;
        return;
    }
    PmdLaneStatus st = {};
    if (g_lane_status == nullptr || g_lane_status(port, queue, &st, sizeof(st)) != 0) {
        m->none = true;
        return;
    }
    m->target = static_cast<uint16_t>(st.wqe_ci - st.wqe_pi);
    m->pi = st.wqe_pi;
}

bool lane_tx_passed(uint16_t port, uint16_t queue, LaneTxMark *m)
{
    if (m->none || m->target == 0)
        return true;
    /* mlx5_tx_descriptor_status handles the queue's completions without sending */
    (void)rte_eth_tx_descriptor_status(port, queue, 0);
    if (m->sw) {
        PmdSwSqStats ss = {};
        return g_sw_sq_stats(port, queue, &ss, sizeof(ss)) != 0 || ss.comp_head >= m->target;
    }
    PmdLaneStatus st = {};
    if (g_lane_status(port, queue, &st, sizeof(st)) != 0)
        return true;
    const uint16_t moved = static_cast<uint16_t>(st.wqe_pi - m->pi);
    m->pi = st.wqe_pi;
    m->target = moved >= m->target ? 0 : m->target - moved;
    return m->target == 0;
}

bool lane_sn_stats(uint16_t port, uint16_t queue, PmdSnStats *out)
{
    PmdSnStats s{};
    if (g_sn_stats == nullptr || g_sn_stats(port, queue, &s, sizeof(s)) != 0)
        return false;
    *out = s;
    return true;
}

bool lane_sw_sq_stats(uint16_t port, uint16_t queue, PmdSwSqStats *out)
{
    PmdSwSqStats s = {};
    if (g_sw_sq_stats == nullptr || g_sw_sq_stats(port, queue, &s, sizeof(s)) != 0 || s.group_size == 0)
        return false;
    *out = s;
    return true;
}

bool lane_doorbells(uint16_t port, uint16_t queue, uint64_t *doorbells)
{
    PmdBurstStats bs = {};
    if (g_burst_stats == nullptr || g_burst_stats(port, queue, &bs, sizeof(bs)) != 0)
        return false;
    *doorbells = bs.doorbells;
    return true;
}

static lane_status_fn resolve_lane_status()
{
    /* Looked up at run time: only the prom-dpdk mlx5 PMD has it. */
    return reinterpret_cast<lane_status_fn>(pmd_sym("rte_pmd_mlx5_txq_lane_status"));
}

int lane_slot_check(const AppState &st)
{
    const unsigned grp = st.cfg.musq_group_eff();
    if (grp == 0)
        return 0;
    const lane_status_fn fn = resolve_lane_status();
    PmdLaneStatus ls = {};
    if (fn == nullptr || fn(st.port_id, 0, &ls, sizeof(ls)) != 0) {
        APP_LOG_WARN("cannot read the PMD's mu_sq slot size in this build; --pkts-per-wqe %u is not verified",
                     st.cfg.pkts_per_wqe);
        return 0;
    }
    APP_LOG_INFO("%s slot: %u packet(s), %u WQEBB(s), lane step %u WQEBBs",
                 st.cfg.sw_sq_on() ? "software-shared SQ" : "mu_sq", ls.slot_max_pkts, ls.slot_wqebbs,
                 st.cfg.sw_sq_on() ? ls.slot_wqebbs : static_cast<unsigned>(ls.slot_wqebbs) << ls.log_group_size);
    if (ls.slot_max_pkts != st.cfg.pkts_per_wqe) {
        APP_LOG_ERR("--pkts-per-wqe %u, but this mlx5 PMD was built for %u packets per mu_sq slot; "
                    "start through scripts/run.sh, which picks the matching binary",
                    st.cfg.pkts_per_wqe, ls.slot_max_pkts);
        return -1;
    }
    /* Every group's master must see the configured group size (one queue
     * driving a whole group alone excepted: there the port has one queue). */
    for (unsigned g = 0; g < st.cfg.musq_groups; g++) {
        const uint16_t master = static_cast<uint16_t>(g * grp);
        if (master >= st.cfg.nb_tx_queues())
            break;
        if (fn(st.port_id, master, &ls, sizeof(ls)) != 0)
            continue;
        if ((1u << ls.log_group_size) != grp) {
            APP_LOG_ERR("%s group %u (TX queue %u): the PMD runs groups of %u lanes, the app asks %u",
                        st.cfg.sw_sq_on() ? "software-shared SQ" : "mu_sq", g, master, 1u << ls.log_group_size, grp);
            return -1;
        }
    }
    return 0;
}

int lane_group_check(const AppState &st)
{
    const AppConfig &cfg = st.cfg;
    const unsigned grp = cfg.musq_group_eff();
    if (grp == 0)
        return 0;
    PmdMuGroup g = {};
    if (g_mu_group == nullptr || g_mu_group(st.port_id, 0, &g, sizeof(g)) != 0) {
        if (cfg.musq_groups > 1) {
            /* The lane status is in every prom-dpdk PMD: if it is visible and
             * the group call is not, the installed PMD predates the groups. */
            if (resolve_lane_status() != nullptr) {
                APP_LOG_ERR("--musq-groups %u, but this mlx5 PMD has no rte_pmd_mlx5_txq_mu_group: rebuild and "
                            "install prom-dpdk with multi-group mu_sq (README, Build)", cfg.musq_groups);
                return -1;
            }
            APP_LOG_WARN("cannot verify the PMD's mu_sq group count in this build (--musq-groups %u); check the "
                         "PMD's \"mu_sq group\" lines", cfg.musq_groups);
        }
        return 0;
    }
    if (g.nb_groups != cfg.musq_groups) {
        APP_LOG_ERR("the mlx5 PMD formed %u %s group(s), --musq-groups %u", g.nb_groups,
                    cfg.sw_sq_on() ? "software-shared SQ" : "mu_sq", cfg.musq_groups);
        return -1;
    }
    for (unsigned k = 0; k < cfg.musq_groups; k++) {
        const uint16_t master = static_cast<uint16_t>(k * grp);
        if (master >= cfg.nb_tx_queues() || g_mu_group(st.port_id, master, &g, sizeof(g)) != 0)
            break;
        if (cfg.sw_sq_on())
            APP_LOG_INFO("software-shared SQ group %u: TX queues %u..%u, %u queues on SQN 0x%x", k, master,
                         master + g.group_size - 1, g.group_size, g.master_sqn);
        else
            APP_LOG_INFO("mu_sq group %u: TX queues %u..%u, %u lanes, SQN 0x%x..0x%x", k, master,
                         master + g.group_size - 1, g.group_size, g.master_sqn, g.master_sqn + g.group_size - 1);
    }
    /* --plain-lcores, --el-rss: the TX queues behind the groups' must be ordinary SQs, in no group. */
    for (unsigned q = cfg.nb_group_tx_queues(); cfg.nb_plain_queues() != 0 && q < cfg.nb_tx_queues(); q++) {
        if (g_mu_group(st.port_id, static_cast<uint16_t>(q), &g, sizeof(g)) != 0)
            break;
        if (g.group_size != 0) {
            APP_LOG_ERR("%s: the mlx5 PMD made TX queue %u lane %u of group %u, not an ordinary SQ",
                        cfg.el_rss ? "--el-rss" : "--plain-lcores", q, g.lane, g.group);
            return -1;
        }
        APP_LOG_INFO("TX queue %u: an ordinary SQ beside the group(s), SQN 0x%x", q, g.sqn);
    }
    return 0;
}

int lane_epoch_init(AppState &st)
{
    const AppConfig &cfg = st.cfg;
    if (cfg.lane_epoch_us == 0)
        return 0;
    g_lane_status = resolve_lane_status();
    PmdLaneStatus probe = {};
    if (g_lane_status == nullptr) {
        /* The per-lane RX/TX packet counters are the app's own and need no PMD
         * support: keep recording those, with the WQ columns left at zero. */
        APP_LOG_WARN("--lane-epoch-us: no rte_pmd_mlx5_txq_lane_status in this build/PMD (needs the prom-dpdk "
                     "mlx5 PMD linked into the app, i.e. the DOCA build); recording RX/TX packet counters only");
    } else {
        const int rc = g_lane_status(st.port_id, 0, &probe, sizeof(probe));
        if (rc != 0) {
            APP_LOG_ERR("rte_pmd_mlx5_txq_lane_status(port %u, queue 0) failed: %d", st.port_id, rc);
            return -1;
        }
        g_slot_wqebbs = probe.slot_wqebbs;
        g_wqe_s = probe.wqe_s;
        /* Added to the PMD later than the lane status: optional on its own. */
        g_cq_status = reinterpret_cast<cq_status_fn>(dlsym(RTLD_DEFAULT, "rte_pmd_mlx5_txq_cq_status"));
        PmdCqStatus cq = {};
        if (g_cq_status != nullptr && g_cq_status(st.port_id, 0, &cq, sizeof(cq)) != 0)
            g_cq_status = nullptr;
        if (g_cq_status == nullptr) {
            APP_LOG_WARN("--lane-epoch-us: no usable rte_pmd_mlx5_txq_cq_status in this mlx5 PMD; "
                         "the CQ columns stay zero");
        } else {
            g_cqe_s = cq.cqe_s;
            g_cq_step = cq.cq_step;
        }
    }
    const uint64_t epoch_tsc = st.tsc_hz / 1000000ULL * cfg.lane_epoch_us;
    for (unsigned i = 0; i < st.nb_workers; i++) {
        WorkerCtx &w = st.workers[i];
        for (unsigned l = 0; l < w.nb_tx_lanes; l++) {
            auto *log = static_cast<LaneEpochLog *>(rte_zmalloc("lane_epoch_log", sizeof(LaneEpochLog), RTE_CACHE_LINE_SIZE));
            if (log == nullptr)
                return -1;
            log->recs = static_cast<LaneEpochRec *>(rte_zmalloc_socket(
                "lane_epoch_recs", sizeof(LaneEpochRec) * cfg.lane_epoch_max, RTE_CACHE_LINE_SIZE,
                static_cast<int>(rte_lcore_to_socket_id(w.lcore_id))));
            if (log->recs == nullptr) {
                APP_LOG_ERR("cannot allocate %u lane-epoch records for lcore %u", cfg.lane_epoch_max, w.lcore_id);
                return -1;
            }
            log->cap = cfg.lane_epoch_max;
            log->epoch_tsc = epoch_tsc;
            log->next_tsc = 0; /* first loop pass samples immediately and aligns to the grid */
            w.epoch_log[l] = log;
        }
    }
    APP_LOG_INFO("lane epoch log: %lu us epochs (%lu TSC ticks, mu_sq group %u), %u records per lane, output %s",
                 static_cast<unsigned long>(cfg.lane_epoch_us), static_cast<unsigned long>(epoch_tsc),
                 probe.log_group_size ? 1u << probe.log_group_size : 0u, cfg.lane_epoch_max,
                 cfg.lane_epoch_out.c_str());
    return 0;
}

void lane_epoch_sample(WorkerCtx *w, uint64_t now)
{
    const bool one_lane = w->nb_tx_lanes == 1;
    for (unsigned l = 0; l < w->nb_tx_lanes; l++) {
        LaneEpochLog *log = w->epoch_log[l];
        /* Next boundary on the absolute TSC grid, identical on every lane. */
        log->next_tsc = (now / log->epoch_tsc + 1) * log->epoch_tsc;
        if (unlikely(log->n >= log->cap)) {
            log->missed++;
            continue;
        }
        const WorkerCtx::TxBuf &b = w->txbuf[l];
        PmdLaneStatus st = {};
        if (g_lane_status != nullptr && unlikely(g_lane_status(w->port_id, b.queue_id, &st, sizeof(st)) != 0))
            continue;
        LaneEpochRec &r = log->recs[log->n++];
        r.tsc = now;
        r.slots = st.slots;
        r.slot_pkts = st.slot_pkts;
        r.slots_full = st.slots_full;
        r.rx_pkts = w->stats.rx_pkts;
        r.tx_pkts = one_lane ? w->stats.tx_pkts : b.tx_pkts;
        r.tx_drops = one_lane ? w->stats.tx_drops : b.tx_drops;
        r.cycles_busy = w->stats.cycles_used;
        r.cycles_idle = w->stats.cycles_wasted;
        r.wqe_ci = st.wqe_ci;
        r.wqe_pi = st.wqe_pi;
        r.wqe_free = st.wqe_free;
        r.elts_free = st.elts_free;
        PmdCqStatus cq = {};
        if (g_cq_status != nullptr)
            g_cq_status(w->port_id, b.queue_id, &cq, sizeof(cq));
        r.cq_ci = cq.cq_ci;
        r.cq_pi = cq.cq_pi;
        r.cq_free = cq.cq_free;
        r.cq_done = cq.cq_done;
        uint64_t db = 0;
        lane_doorbells(w->port_id, b.queue_id, &db);
        r.doorbells = db;
    }
}

void lane_epoch_dump(AppState &st)
{
    const AppConfig &cfg = st.cfg;
    if (cfg.lane_epoch_us == 0 || cfg.lane_epoch_out.empty())
        return;
    uint64_t t0 = UINT64_MAX, epoch_tsc = 0, total = 0;
    unsigned nb_lanes = 0;
    for (unsigned i = 0; i < st.nb_workers; i++) {
        for (unsigned l = 0; l < st.workers[i].nb_tx_lanes; l++) {
            const LaneEpochLog *log = st.workers[i].epoch_log[l];
            nb_lanes++;
            if (log == nullptr || log->n == 0)
                continue;
            epoch_tsc = log->epoch_tsc;
            t0 = RTE_MIN(t0, log->recs[0].tsc);
            total += log->n;
        }
    }
    if (total == 0) {
        APP_LOG_WARN("lane epoch log is empty, nothing written");
        return;
    }
    FILE *f = fopen(cfg.lane_epoch_out.c_str(), "w");
    if (f == nullptr) {
        APP_LOG_ERR("cannot open %s for writing", cfg.lane_epoch_out.c_str());
        return;
    }
    /* TX queues per mu_sq group: the "group" column is lane / this. */
    const unsigned per_group = cfg.nb_tx_queues() / cfg.musq_groups;
    fprintf(f, "# epoch_us=%" PRIu64 " tsc_hz=%" PRIu64 " lanes=%u wq=%d slot_wqebbs=%u slot_pkts=%u wqe_s=%u"
               " cq=%d cqe_s=%u cq_step=%u db=%d db_wqes=%u groups=%u grp_size=%u\n",
            cfg.lane_epoch_us, st.tsc_hz, nb_lanes, g_lane_status != nullptr ? 1 : 0,
            g_slot_wqebbs ? g_slot_wqebbs : 9u, cfg.pkts_per_wqe, g_wqe_s,
            g_cq_status != nullptr ? 1 : 0, g_cqe_s, g_cq_step,
            g_burst_stats != nullptr ? 1 : 0, cfg.db_wqes, cfg.musq_groups, per_group);
    fprintf(f, "lane,lcore,epoch,t_us,wqe_ci,wqe_pi,wqe_free,elts_free,slots,slot_pkts,slots_full,rx_pkts,tx_pkts,tx_drops,"
               "cycles_busy,cycles_idle,busy_pct,cq_ci,cq_pi,cq_free,cq_done,doorbells,group\n");
    const uint64_t e0 = t0 / epoch_tsc;
    for (unsigned i = 0; i < st.nb_workers * st.cfg.tx_lanes; i++) {
        /* One log per TX queue; the "lane" column is the TX queue index, the
         * "group" column (last, added at dump time) its mu_sq group. */
        const WorkerCtx &w = st.workers[i / st.cfg.tx_lanes];
        const unsigned lane = w.txbuf[i % st.cfg.tx_lanes].queue_id;
        const unsigned group = per_group ? lane / per_group : 0;
        const LaneEpochLog *log = w.epoch_log[i % st.cfg.tx_lanes];
        if (log == nullptr)
            continue;
        uint64_t prev_busy = 0, prev_idle = 0; /* the first record covers loop start .. sample */
        for (uint32_t k = 0; k < log->n; k++) {
            const LaneEpochRec &r = log->recs[k];
            /* CPU busy % of this lane since its previous record, i.e. in this epoch. */
            const uint64_t db = r.cycles_busy - prev_busy, di = r.cycles_idle - prev_idle;
            const double busy_pct = db + di ? 100.0 * static_cast<double>(db) / static_cast<double>(db + di) : 0.0;
            prev_busy = r.cycles_busy;
            prev_idle = r.cycles_idle;
            fprintf(f, "%u,%u,%" PRIu64 ",%.1f,%u,%u,%u,%u,%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64
                       ",%" PRIu64 ",%" PRIu64 ",%.1f,%u,%u,%u,%u,%" PRIu64 ",%u\n",
                    lane, w.lcore_id, r.tsc / epoch_tsc - e0,
                    static_cast<double>(r.tsc - t0) * 1e6 / static_cast<double>(st.tsc_hz),
                    r.wqe_ci, r.wqe_pi, r.wqe_free, r.elts_free, r.slots, r.slot_pkts, r.slots_full,
                    r.rx_pkts, r.tx_pkts, r.tx_drops, r.cycles_busy, r.cycles_idle, busy_pct,
                    r.cq_ci, r.cq_pi, r.cq_free, r.cq_done, r.doorbells, group);
        }
        if (log->missed)
            APP_LOG_WARN("lcore %u: lane epoch log full, %lu later samples not stored (raise --lane-epoch-max)",
                         w.lcore_id, static_cast<unsigned long>(log->missed));
    }
    fclose(f);
    APP_LOG_INFO("lane epoch log: %lu records written to %s", static_cast<unsigned long>(total), cfg.lane_epoch_out.c_str());
}

void lane_epoch_cleanup(AppState &st)
{
    for (unsigned i = 0; i < st.nb_workers; i++) {
        WorkerCtx &w = st.workers[i];
        for (unsigned l = 0; l < MAX_TX_LANES; l++) {
            if (w.epoch_log[l]) {
                rte_free(w.epoch_log[l]->recs);
                rte_free(w.epoch_log[l]);
                w.epoch_log[l] = nullptr;
            }
        }
    }
}
