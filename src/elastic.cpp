/* The elastic layout's worker loop and controller (--elastic); the idea and the
 * protocols are in elastic.hpp, the worker's side of the commands in
 * elastic_lane.hpp. */
#include "bringup.hpp"
#include "forward.hpp"
#include "lane_epoch.hpp"
#include "esp_strip.hpp"
#include "sn_mac.hpp"
#include "snrec.hpp"
#include "elastic_lane.hpp"
#include "elastic_ctl.hpp"

#include <arpa/inet.h>

#include <rte_cycles.h>
#include <rte_ethdev.h>
#include <rte_malloc.h>
#include <rte_mempool.h>
#include <rte_pause.h>

#include <algorithm>
#include <new>
#include <string>
#include <vector>

struct ElasticState {
    unsigned groups = 0;
    unsigned lanes_per_group = 0;
    unsigned nb_lanes = 0;
    Lane *lanes = nullptr;          /* [group * L + idx] */
    ElMailbox *mbox = nullptr;      /* per worker */
    ElLaneSet *start = nullptr;     /* per worker: its lanes at launch, read once by the worker */
    /* the main lcore's own from here */
    /* --el-rss: lanes[nb_lanes + w] is worker w's own queue (owner[] covers those too) */
    bool rss_ready = false;
    std::vector<uint8_t> rss;       /* per group: 1 = its gate points to RSS, its workers serve their own queues */
    uint64_t to_rss = 0, to_ring = 0, switch_failed = 0;
    std::vector<int> owner;         /* the worker that owns each lane, -1 = none (its group is off) */
    std::vector<unsigned> cores;    /* active cores of each group, 0 = the group is off */
    std::vector<int> bucket_group;  /* --buckets: the group each bucket points to */
    std::vector<int> step_bucket;   /* --reconf: the bucket of each move step */
    bool can_mark = false;          /* the PMD can tell when a lane's TX mark has been passed */
    uint64_t seq = 0;
    size_t next_step = 0;           /* --reconf */
    uint64_t t_first = 0;           /* TSC when the first packet was seen, 0 = none yet */
    bool broken = false;            /* a command got no acknowledgement: no further steps */
    uint64_t handovers = 0, failed = 0;
    std::vector<uint64_t> handover_ns;
    uint64_t moves = 0, moves_failed = 0, aligns = 0;
    struct ElPolicyRun *pol = nullptr; /* --el-policy */
};

/* The cores that serve group g at the start: 0 = the group is off. */
static unsigned el_start_cores(const AppConfig &cfg, unsigned g, unsigned L)
{
    if (g >= cfg.elastic_start_g.size())
        return cfg.elastic_start ? cfg.elastic_start : L;
    const int c = cfg.elastic_start_g[g];
    return c < 0 ? 0 : c == 0 ? L : static_cast<unsigned>(c);
}

/* --buckets: the SDK deals bucket i to group i mod G. Buckets of a group that is off at the start go to the
 * groups that are on, in turn; the main lcore keeps the map. */
static int el_buckets_init(AppState &st, ElasticState &el)
{
    const AppConfig &cfg = st.cfg;
    el.bucket_group.assign(cfg.buckets, -1);
    std::vector<unsigned> on;
    for (unsigned g = 0; g < el.groups; g++)
        if (el.cores[g] != 0)
            on.push_back(g);
    unsigned moved = 0;
    for (unsigned b = 0; b < cfg.buckets; b++) {
        int g = doca_bucket_group(static_cast<uint16_t>(b));
        if (g < 0 || static_cast<unsigned>(g) >= el.groups) {
            APP_LOG_ERR("--elastic: cannot read the group of bucket %u (the pipelines SDK of MUSQ_BUILD=o3el has it)", b);
            return -1;
        }
        if (el.cores[g] == 0) {
            const unsigned to = on[moved % on.size()];
            if (doca_bucket_set_group(static_cast<uint16_t>(b), static_cast<uint16_t>(to), nullptr) != 0) {
                APP_LOG_ERR("--elastic: cannot point bucket %u to group %u", b, to);
                return -1;
            }
            g = static_cast<int>(to);
            moved++;
        }
        el.bucket_group[b] = g;
    }
    if (moved != 0)
        APP_LOG_INFO("elastic: %u of %u buckets pointed away from the group(s) that are off at the start", moved,
                     cfg.buckets);
    /* The move steps' buckets, and where the probe flows land now. Keep the wording: the harnesses parse it. */
    el.step_bucket.assign(cfg.reconf.size(), -1);
    for (size_t i = 0; i < cfg.reconf.size(); i++) {
        const AppConfig::ReconfStep &sp = cfg.reconf[i];
        if (sp.kind != AppConfig::ReconfStep::Kind::Move)
            continue;
        uint16_t b = 0, g = 0;
        if (sp.bucket >= 0) {
            b = static_cast<uint16_t>(sp.bucket);
        } else if (doca_bucket_of(cfg, sp.src, &b, &g) < 0) {
            APP_LOG_ERR("--reconf: cannot find the bucket of the flow from %s", sp.src.c_str());
            return -1;
        }
        el.step_bucket[i] = b;
        APP_LOG_INFO("elastic: move step at %.3f s: bucket %u%s%s, now in group %d, goes to group %u", sp.t, b,
                     sp.src.empty() ? "" : " of the flow from ", sp.src.c_str(), el.bucket_group[b], sp.group);
    }
    if (!cfg.hash_probe_src.empty()) {
        struct in_addr src;
        inet_pton(AF_INET, cfg.hash_probe_src.c_str(), &src);
        for (unsigned i = 0; i < cfg.hash_probe_n; i++) {
            struct in_addr a;
            a.s_addr = rte_cpu_to_be_32(rte_be_to_cpu_32(src.s_addr) + i);
            char ss[INET_ADDRSTRLEN];
            inet_ntop(AF_INET, &a, ss, sizeof(ss));
            uint16_t b = 0, g = 0;
            if (doca_bucket_of(cfg, ss, &b, &g) == 0)
                APP_LOG_INFO("elastic: flow from %s is in bucket %u, which points to group %d", ss, b,
                             el.bucket_group[b]);
        }
    }
    return 0;
}

int elastic_init(AppState &st)
{
    const AppConfig &cfg = st.cfg;
    if (!cfg.elastic)
        return 0;
    const unsigned L = cfg.musq_group_eff(), G = cfg.musq_groups, n = G * L;
    if (L == 0 || n != st.nb_workers) {
        APP_LOG_ERR("--elastic: %u groups of %u lanes need %u worker lcores, there are %u", G, L, n, st.nb_workers);
        return -1;
    }
    int socket = rte_eth_dev_socket_id(st.port_id);
    if (socket < 0)
        socket = static_cast<int>(rte_socket_id());
    auto *el = new ElasticState;
    el->groups = G;
    el->lanes_per_group = L;
    el->nb_lanes = n;
    /* --el-rss: behind the n lanes, the n workers' own queues */
    const unsigned total = cfg.el_rss ? 2 * n : n;
    void *lanes = rte_zmalloc_socket("el_lanes", sizeof(Lane) * total, RTE_CACHE_LINE_SIZE, socket);
    void *mbox = rte_zmalloc_socket("el_mbox", sizeof(ElMailbox) * n, RTE_CACHE_LINE_SIZE, socket);
    void *start = rte_zmalloc_socket("el_start", sizeof(ElLaneSet) * n, RTE_CACHE_LINE_SIZE, socket);
    if (lanes == nullptr || mbox == nullptr || start == nullptr) {
        APP_LOG_ERR("--elastic: no memory for %u lanes", n);
        delete el;
        return -1;
    }
    el->lanes = static_cast<Lane *>(lanes);
    el->mbox = static_cast<ElMailbox *>(mbox);
    el->start = static_cast<ElLaneSet *>(start);
    /* Lane j starts from what worker j was given: one RX and one TX queue per lcore (validate_config), queue j,
     * lane j mod L of group j / L, and the worker's --sn-recovery state (lane_skip_init). */
    for (unsigned j = 0; j < n; j++) {
        Lane *ln = new (&el->lanes[j]) Lane;
        new (&el->mbox[j]) ElMailbox;
        new (&el->start[j]) ElLaneSet;
        const WorkerCtx &w = st.workers[j];
        ln->id = static_cast<uint16_t>(j);
        ln->group = static_cast<uint16_t>(j / L);
        ln->idx = static_cast<uint16_t>(j % L);
        ln->rxq = w.queue_id;
        ln->txbuf.queue_id = w.txbuf[0].queue_id;
        ln->snr = w.snr;
        /* a ring may get a second SA (a bucket moved to it): its packets are forwarded, not freed */
        ln->snr.share = true;
        /* --esp-decap app: the loop strips ESP before the lane places; the SPI and the SN are in the mbuf */
        ln->snr.saved = cfg.esp_strip || cfg.sn_mac; /* --sn-source mac: read from the address the same way */
        if (w.musq_group != ln->group || w.lane_in_group != ln->idx || w.queue_id != j || w.txbuf[0].queue_id != j) {
            APP_LOG_ERR("--elastic: worker %u is not lane %u of group %u on queue %u", j, ln->idx, ln->group, j);
            delete el;
            return -1;
        }
    }
    if (cfg.sn_recovery) {
        /* the lanes' own records are the ones siblings read from now on (the idle pad) */
        st.sn_lanes.assign(n, nullptr);
        for (unsigned j = 0; j < n; j++)
            st.sn_lanes[j] = &el->lanes[j].snr;
        for (unsigned j = 0; j < n; j++)
            el->lanes[j].snr.sib = &st.sn_lanes[(j / L) * L];
    }
    for (unsigned j = n; j < total; j++) {
        Lane *ln = new (&el->lanes[j]) Lane;
        const WorkerCtx &w = st.workers[j - n];
        ln->id = static_cast<uint16_t>(j);
        ln->group = static_cast<uint16_t>((j - n) / L);
        ln->idx = static_cast<uint16_t>((j - n) % L);
        ln->plain = true;
        /* its queue pair, set up behind the groups' queues (configure_port) */
        ln->rxq = static_cast<uint16_t>(cfg.nb_group_rx_queues() + w.worker_idx);
        ln->txbuf.queue_id = static_cast<uint16_t>(cfg.nb_group_tx_queues() + w.worker_idx);
    }
    el->rss_ready = cfg.el_rss;
    el->rss.assign(G, 0);
    el->owner.assign(total, -1);
    el->cores.assign(G, 0);
    std::string desc;
    unsigned on = 0;
    for (unsigned g = 0; g < G; g++) {
        const unsigned c0 = el_start_cores(cfg, g, L);
        el->cores[g] = c0;
        on += c0 != 0;
        desc += (g ? "," : "") + (c0 ? std::to_string(c0) : std::string("off"));
        for (unsigned idx = 0; c0 != 0 && idx < L; idx++) {
            const unsigned j = g * L + idx, w = g * L + el_core_of_lane(idx, c0);
            el->start[w].add(&el->lanes[j]);
            el->owner[j] = static_cast<int>(w);
        }
    }
    if (on == 0) {
        APP_LOG_ERR("--elastic-start: every group is off");
        delete el;
        return -1;
    }
    el->can_mark = cfg.sn_recovery && lane_tx_mark_init();
    st.el = el;
    if (cfg.buckets != 0 && el_buckets_init(st, *el) < 0) {
        st.el = nullptr;
        delete el;
        return -1;
    }
    /* Keep the wording up to "the others are parked": the harnesses wait for the line. */
    const unsigned c0 = el->cores[0] ? el->cores[0] : L;
    APP_LOG_INFO("elastic: %u group(s) of %u lanes; %u of a group's %u cores serve it at the start (%u lane(s) each), "
                 "the others are parked; %zu --reconf step(s); cores per group at the start: %s; gate %s, hold %u us%s",
                 G, L, c0, L, L / c0, cfg.reconf.size(), desc.c_str(), cfg.el_gate_strict ? "strict" : "fast",
                 cfg.el_hold_us, !el->can_mark ? "; the old ring of a move is not watched (needs --sn-recovery on)"
                                 : cfg.el_drain_pad ? "; a marked lane pads to a completion" : "; drain pad off");
    return 0;
}

/* Send on a lane and keep the lane's own count (the --db-wqes tick compares it). */
static __rte_always_inline void el_send(WorkerCtx *w, TxBuf &b, struct rte_mbuf **m, uint16_t n, bool holes)
{
    b.tx_pkts += unlikely(holes) ? tx_send_holes(w, b.queue_id, m, n) : tx_send(w, b.queue_id, m, n);
}

static inline void el_flush(WorkerCtx *w, TxBuf &b)
{
    if (b.len == 0)
        return;
    el_send(w, b, b.m, b.len, b.holes);
    b.len = 0;
    b.holes = false;
}

int elastic_loop(void *arg)
{
    AppState *st = static_cast<AppState *>(arg);
    const unsigned lcore_id = rte_lcore_id();
    const int widx = st->lcore_to_worker[lcore_id];
    if (widx < 0 || st->el == nullptr)
        return 0;
    WorkerCtx *w = &st->workers[widx];
    WorkerStats &s = w->stats;
    const AppConfig &cfg = st->cfg;
    ElasticState &el = *st->el;
    ElMailbox &mb = el.mbox[widx];
    ElLaneSet set = el.start[widx]; /* this worker's own copy from here on */
    ElSide side;                    /* its lanes that wait at their gate, and the count of those that need a look */
    const uint16_t port = w->port_id;
    const unsigned lanes_per_group = el.lanes_per_group;
    const uint16_t rx_burst = cfg.rx_burst, tx_burst = cfg.tx_burst;
    const bool accumulate = cfg.tx_mode == TxMode::Accumulate;
    const bool db_flush = cfg.db_wqes != 0;
    const bool nf_on = w->nf != nullptr;
    const uint32_t test_drop = w->drop_every;
    const bool header_work = g_sampler.kind == WorkKind::Header;
    const bool work_on = g_sampler.enabled();
    const SwapMode swap = cfg.swap;
    const bool snr_on = cfg.sn_recovery;
    const bool strip_on = cfg.esp_strip; /* --esp-decap app */
    /* --sn-source mac: the SN and the SPI bits are in the destination MAC; compared with the ESP header while
     * the NIC leaves it on */
    const bool mac_on = cfg.sn_mac && !cfg.sn_mac_pmd; /* --sn-source pmd: the PMD's Rx burst has done it */
    SnMac smc;
    smc.layout = static_cast<uint8_t>(cfg.sn_mac_layout);
    smc.check = !cfg.esp_decap;
    SnMacFirst mac_first;
    bool mac_shown = false;
    if (mac_on) {
        struct rte_ether_addr own;
        rte_eth_macaddr_get(w->port_id, &own);
        memcpy(smc.mac, own.addr_bytes, 6);
    }
    const bool r2_on = snr_on && cfg.sn_idle_pad_us != 0;
    const bool fh_on = cfg.el_policy && cfg.el_rss; /* the flow sample of the ring lanes */
    static_assert(EL_FH_BINS == 256, "the flow sample takes the hash's top 8 bits");
    const bool rxloss_on = w->rxloss_on;
    const bool stall_on = w->stall_on;
    const uint64_t stall_tsc = st->tsc_hz / 1000000ULL * cfg.test_stall_us;
    const uint64_t stall_every_tsc = st->tsc_hz / 1000ULL * cfg.test_stall_every_ms;
    /* The tick: the drain timer of accumulate mode, the lanes' idle tick, the --db-wqes flush, and the stop
     * flag. Always on here (100 us when --tx-drain-us is 0). */
    const uint64_t tick_tsc = (st->tsc_hz + 999999ULL) / 1000000ULL * (cfg.tx_drain_us ? cfg.tx_drain_us : 100);
    const uint32_t drain = cfg.el_drain_pad; /* empty slots a marked lane posts behind its mark */
    struct rte_mbuf *pkts[MAX_BURST];
    uint64_t sn_pos[MAX_BURST];

    /* Post what a lane's buffer holds. (The worker's own queue, --el-rss, has no ring to place in.) */
    const auto flush = [&](Lane &ln) {
        if (snr_on && !ln.plain)
            sn_flush(ln.snr, s, port, ln.txbuf, rte_rdtsc());
        else
            el_flush(w, ln.txbuf);
    };
    /* What a lane needs before it leaves this worker: nothing buffered, no doorbell held back. */
    const auto give_up = [&](Lane &ln) {
        flush(ln);
        if (db_flush && !ln.plain)
            rte_eth_tx_burst(port, ln.txbuf.queue_id, pkts, 0);
    };
    /* What a lane's RX ring holds now; the whole ring where the PMD cannot tell. */
    const auto rx_backlog = [&](const Lane &ln) -> uint32_t {
        const int q = rte_eth_rx_queue_count(port, ln.rxq);
        return q >= 0 ? static_cast<uint32_t>(q) : cfg.rxd;
    };

    s.el_lanes = set.n;
    /* Keep this exact wording: the harnesses wait for it. */
    APP_LOG_INFO("entering main loop on lcore %u (worker %u, port %u, queue %u)", lcore_id, w->worker_idx, port,
                 w->queue_id);
    APP_LOG_INFO("lcore %u: elastic loop, %u lane(s) at the start", lcore_id, set.n);

    /* Not the mailbox's current word: the main lcore may have stored its first command before this lcore got
     * here, and that command must still be seen as new (found by the threaded model test). */
    uint64_t seen = 0;
    uint64_t prev_tick = rte_rdtsc();
    s.loop_start_tsc = prev_tick;
    w->stall_next_tsc = prev_tick + stall_every_tsc;
    uint64_t t_prev = prev_tick;
    bool prev_busy = false;

    for (;;) {
        /* The pass's one cross-core load: a line only the main lcore writes, and only at a change. */
        const uint64_t cmd = mb.cmd.load(std::memory_order_acquire);
        if (unlikely(cmd != seen)) {
            const unsigned before = set.n + side.held.n;
            el_worker_cmd(mb, cmd, set, side, el.lanes, s, port, rte_rdtsc(), give_up, rx_backlog);
            seen = cmd;
            s.el_lanes = set.n + side.held.n;
            if (s.el_lanes == 0 && before != 0 && w->pool != nullptr) {
                /* parked: hand the mbufs this lcore's cache holds back to the group's pool */
                struct rte_mempool_cache *c = rte_mempool_default_cache(w->pool, lcore_id);
                if (c != nullptr)
                    rte_mempool_cache_flush(c, w->pool);
            }
        }
        const uint64_t t0 = rte_rdtsc();
        if (prev_busy)
            s.cycles_used += t0 - t_prev;
        else
            s.cycles_wasted += t0 - t_prev;
        t_prev = t0;

        if (unlikely(stall_on) && t0 >= w->stall_next_tsc)
            test_stall(w, stall_tsc, stall_every_tsc);

        if (unlikely(t0 - prev_tick > tick_tsc)) {
            if (st->force_quit)
                break;
            bool reported = false;
            for (unsigned i = 0; i < set.n; i++) {
                Lane &ln = *set.lane[i];
                TxBuf &b = ln.txbuf;
                const bool by_sn = snr_on && !ln.plain;
                if (accumulate) {
                    if (by_sn)
                        sn_flush(ln.snr, s, port, b, t0);
                    else
                        el_flush(w, b);
                }
                if (r2_on && by_sn)
                    sn_idle_tick(ln.snr, s, port, b, ln.rx_pkts, t0);
                if (db_flush && !ln.plain) {
                    /* a lane that posted nothing since the last tick: a burst of no packets makes the PMD ring
                     * for what it holds back (a skip does not ring under --db-wqes) */
                    const uint64_t sent = snr_on ? ln.snr.posted : b.tx_pkts;
                    if (sent == b.db_seen)
                        rte_eth_tx_burst(port, b.queue_id, pkts, 0);
                    b.db_seen = sent;
                }
                if (unlikely(side.special))
                    reported |= el_lane_report(ln);
            }
            if (reported)
                side.recount(set);
            prev_tick = t0;
        }

        if (unlikely(set.n == 0)) {
            /* parked, or every lane waits at its gate: nothing to poll until the main lcore says so */
            rte_pause();
            prev_busy = false;
            continue;
        }
        Lane &ln = *set.next();
        TxBuf &b = ln.txbuf;
        uint16_t nb_rx = rte_eth_rx_burst(port, ln.rxq, pkts, rx_burst);
        prev_busy = nb_rx != 0;
        if (nb_rx == 0) {
            if (unlikely(side.special) && ln.watch != ElWatch::None &&
                el_lane_watch(ln, s, port, lanes_per_group, 0, t0, drain, give_up))
                side.recount(set);
            continue;
        }
        const uint16_t got = nb_rx;
        s.rx_bursts++;
        s.rx_pkts += nb_rx;
        ln.rx_pkts += nb_rx;
        if (nb_rx == rx_burst)
            s.rx_full_bursts++;
        if (unlikely(rxloss_on)) {
            nb_rx = test_rx_loss(w, cfg, pkts, nb_rx);
            if (nb_rx == 0)
                continue;
        }
        if (strip_on) /* the packet the NF and the work see is the one the requester's NIC wrapped */
            esp_strip_burst(s, pkts, nb_rx);
        if (mac_on) {
            sn_mac_burst(smc, s, pkts, nb_rx, mac_first);
            if (unlikely(mac_first.seen && !mac_shown)) {
                mac_shown = true;
                APP_LOG_INFO("lcore %u: --sn-source mac, first ESP packet: destination MAC %02x:%02x:%02x:%02x:%02x:%02x, "
                             "header SPI 0x%08x SN 0x%08x", lcore_id, mac_first.mac[0], mac_first.mac[1],
                             mac_first.mac[2], mac_first.mac[3], mac_first.mac[4], mac_first.mac[5], mac_first.spi,
                             mac_first.sn);
            }
        }
        if (fh_on && !ln.plain) {
            /* --el-policy: the flow of the burst's first packet (a plain IPv4 packet once the NIC has stripped
             * ESP), for the RSS estimate; before process_burst swaps the addresses */
            const uint8_t *d = rte_pktmbuf_mtod(pkts[0], const uint8_t *);
            if (likely(pkts[0]->data_len >= 38 && d[12] == 0x08 && d[13] == 0x00)) {
                uint32_t sa, da, pp;
                memcpy(&sa, d + 26, 4);
                memcpy(&da, d + 30, 4);
                memcpy(&pp, d + 34, 4);
                uint32_t h = sa * 0x9E3779B1u ^ da * 0x85EBCA77u ^ pp * 0xC2B2AE3Du;
                h ^= h >> 15;
                h *= 0x2C1B3C6Du;
                ln.fh[h >> 24]++;
            }
        }
        uint16_t holes = process_burst(w, pkts, nb_rx, nf_on, work_on, header_work, swap);
        if (unlikely(test_drop))
            holes = static_cast<uint16_t>(holes + drop_every(w, pkts, nb_rx, test_drop));

        if (unlikely(ln.plain))
            s.el_rss_rx += nb_rx;
        if (snr_on && !ln.plain) {
            sn_classify(ln.snr, s, pkts, nb_rx, sn_pos);
            if (unlikely(side.special) && ln.gate == ElGate::Armed) {
                /* the first burst of a new ring's lane: kept in its buffer until the group's offset comes */
                if (el_lane_first_burst(ln, s, port, pkts, sn_pos, nb_rx, t0)) {
                    set.remove(&ln);
                    side.held.add(&ln);
                    side.recount(set);
                }
                continue;
            }
            sn_place(ln.snr, s, port, b, pkts, sn_pos, nb_rx, accumulate, tx_burst, t0);
        } else if (!accumulate) {
            el_send(w, b, pkts, nb_rx, holes != 0);
        } else {
            uint16_t len = b.len;
            if (len == 0 && nb_rx == tx_burst) {
                /* A whole TX burst with nothing buffered: send it as it is. */
                el_send(w, b, pkts, nb_rx, holes != 0);
            } else {
                b.holes = b.holes || holes != 0;
                for (uint16_t i = 0; i < nb_rx;) {
                    const uint16_t n = RTE_MIN(static_cast<uint16_t>(nb_rx - i), static_cast<uint16_t>(tx_burst - len));
                    memcpy(&b.m[len], &pkts[i], n * sizeof(pkts[0]));
                    len = static_cast<uint16_t>(len + n);
                    i = static_cast<uint16_t>(i + n);
                    if (len == tx_burst) {
                        el_send(w, b, b.m, len, b.holes);
                        len = 0;
                        b.holes = holes != 0;
                    }
                }
                b.len = len;
                if (len == 0)
                    b.holes = false;
            }
        }
        if (unlikely(side.special) && ln.watch != ElWatch::None &&
            el_lane_watch(ln, s, port, lanes_per_group, got, t0, drain, give_up))
            side.recount(set);
    }

    /* Do not transmit after the stop request: just release what is buffered. */
    for (unsigned k = 0; k < 2; k++) {
        const ElLaneSet &ls = k == 0 ? set : side.held;
        for (unsigned i = 0; i < ls.n; i++) {
            TxBuf &b = ls.lane[i]->txbuf;
            for (uint16_t m = 0; m < b.len; m++)
                if (b.m[m] != nullptr)
                    rte_pktmbuf_free(b.m[m]);
            b.len = 0;
        }
    }
    APP_LOG_INFO("lcore %u leaving main loop: rx=%lu tx=%lu drops=%lu, %u lane(s) at the end", lcore_id,
                 static_cast<unsigned long>(s.rx_pkts), static_cast<unsigned long>(s.tx_pkts),
                 static_cast<unsigned long>(s.tx_drops), set.n + side.held.n);
    return 0;
}

/* ── the controller: the main lcore ─────────────────────────────────────── */

static double el_us(const AppState &st, uint64_t tsc)
{
    return static_cast<double>(tsc) * 1e6 / static_cast<double>(st.tsc_hz);
}

/* Wait for a worker's acknowledgement, spinning: a command holds a lane still. */
static bool el_wait(const AppState &st, const ElMailbox &mb, uint64_t word)
{
    const uint64_t deadline = rte_rdtsc() + st.tsc_hz; /* 1 s */
    while (!el_ctl_acked(mb, word)) {
        if (rte_rdtsc() > deadline)
            return false;
        rte_pause();
    }
    return true;
}

/* One command to a worker, acknowledged. */
static bool el_cmd(AppState &st, int worker, ElOp op, unsigned lane)
{
    ElasticState &el = *st.el;
    const uint64_t word = el_word(++el.seq, op, static_cast<uint16_t>(lane));
    el_ctl_send(el.mbox[worker], word);
    if (el_wait(st, el.mbox[worker], word))
        return true;
    APP_LOG_ERR("elastic: worker %d did not answer command %u for lane %u within 1 s", worker,
                static_cast<unsigned>(op), lane);
    el.failed++;
    el.broken = true;
    return false;
}

/* Lane to worker `to`: release by its owner, then acquire; -1 on either side = no owner (a group that is off).
 * False when a worker did not answer. */
static bool el_handover(AppState &st, unsigned lane, int to)
{
    ElasticState &el = *st.el;
    const int from = el.owner[lane];
    if (from == to)
        return true;
    const uint64_t t0 = rte_rdtsc();
    if (from >= 0 && !el_cmd(st, from, ElOp::Release, lane))
        return false;
    /* from here the lane is at rest and nobody polls it */
    el.owner[lane] = -1;
    if (to >= 0 && !el_cmd(st, to, ElOp::Acquire, lane))
        return false;
    el.owner[lane] = to;
    el.handovers++;
    el.handover_ns.push_back((rte_rdtsc() - t0) * 1000000000ULL / st.tsc_hz);
    return true;
}

/* Group g to `cores` active cores: lane idx goes to the group's core idx mod cores; 0 = the group goes off. */
static bool el_set_cores(AppState &st, unsigned g, unsigned cores)
{
    ElasticState &el = *st.el;
    const unsigned L = el.lanes_per_group, was = el.cores[g];
    if (el.rss[g]) {
        APP_LOG_ERR("elastic: group %u is in RSS mode: its cores are not changed; step skipped", g);
        return true;
    }
    if (cores == 0) {
        unsigned left = 0;
        for (int bg : el.bucket_group)
            left += bg == static_cast<int>(g);
        if (left != 0) {
            APP_LOG_ERR("elastic: group %u cannot go off: %u bucket(s) still point to it; step skipped", g, left);
            return true;
        }
    }
    const size_t first = el.handover_ns.size();
    const uint64_t t0 = rte_rdtsc();
    for (unsigned idx = 0; idx < L; idx++) {
        const int to = cores == 0 ? -1 : static_cast<int>(g * L + el_core_of_lane(idx, cores));
        if (!el_handover(st, g * L + idx, to))
            return false;
    }
    el.cores[g] = cores;
    uint64_t mx = 0;
    for (size_t i = first; i < el.handover_ns.size(); i++)
        mx = RTE_MAX(mx, el.handover_ns[i]);
    /* Keep this wording: the harnesses parse the line. */
    APP_LOG_INFO("elastic: group %u: %u -> %u cores, %zu lane(s) handed over in %.1f us (longest hand-over %.1f us)", g,
                 was, cores, el.handover_ns.size() - first, el_us(st, rte_rdtsc() - t0), static_cast<double>(mx) / 1e3);
    return true;
}

/* The steps' surroundings in the application (elastic_ctl.hpp). */
struct ElAppEnv {
    AppState &st;
    ElasticState &el;
    Lane *lanes() { return el.lanes; }
    unsigned L() const { return el.lanes_per_group; }
    int owner(unsigned lane) const { return el.owner[lane]; }
    bool cmd(int worker, ElOp op, unsigned lane) { return el_cmd(st, worker, op, lane); }
    uint64_t now() const { return rte_rdtsc(); }
    void pause() const { rte_pause(); }
    int nic_point(unsigned bucket, unsigned group, uint64_t *ns)
    {
        return doca_bucket_set_group(static_cast<uint16_t>(bucket), static_cast<uint16_t>(group), ns);
    }
    void settle() const { rte_delay_us_block(st.cfg.el_settle_us); }
    unsigned plain0() const { return el.nb_lanes; }
    int nic_gate(unsigned group, bool rss, uint64_t *ns)
    {
        return doca_group_set_target(static_cast<uint16_t>(group), rss, ns);
    }
    bool hand(unsigned lane, int to) { return el_handover(st, lane, to); }
};

/* An align step (--reconf align= / relearn=). */
static bool el_align(AppState &st, unsigned g, bool relearn)
{
    ElasticState &el = *st.el;
    if (!st.cfg.sn_recovery || el.cores[g] == 0 || el.rss[g]) {
        APP_LOG_ERR("elastic: group %u cannot be aligned: %s; step skipped", g,
                    !st.cfg.sn_recovery ? "--sn-recovery is off" : el.rss[g] ? "it is in RSS mode" : "it is off");
        return true;
    }
    ElAppEnv env{st, el};
    const uint64_t t0 = rte_rdtsc();
    /* a lane reports on its tick once it has seen a packet of its SA: 20 ms covers a slow flow */
    const ElInStep r = el_ctl_align(env, g, relearn, st.tsc_hz / 50);
    if (!r.answered)
        return false;
    el.aligns++;
    /* Keep this wording: the harnesses parse the lines. */
    if (r.apart)
        APP_LOG_ERR("elastic: group %u not aligned: its lanes' offsets are %ld positions apart (two SAs on the ring, "
                    "or the SN wrapped during the step)", g, static_cast<long>(r.spread));
    else
        APP_LOG_INFO("elastic: group %u aligned%s: %u of %u lanes in step at offset %ld (%u reported), %lu empty "
                     "slot(s), in %.1f us", g, relearn ? " after learning its SA again" : "", r.lanes, r.owned,
                     r.off == SN_NO_OFF ? 0L : static_cast<long>(r.off), r.reported,
                     static_cast<unsigned long>(r.pad), el_us(st, rte_rdtsc() - t0));
    return true;
}

/* A move step (--reconf b<bucket>= / ip<src>=): the bucket is re-pointed to group `to`. A ring that nothing
 * feeds yet is armed first and starts in step; the ring the bucket leaves is watched until it has sent what
 * it had of the flow. */
static bool el_move(AppState &st, unsigned bucket, unsigned to)
{
    ElasticState &el = *st.el;
    const AppConfig &cfg = st.cfg;
    if (bucket >= el.bucket_group.size() || el.cores[to] == 0) {
        APP_LOG_ERR("elastic: bucket %u cannot go to group %u: %s; step skipped", bucket, to,
                    bucket >= el.bucket_group.size() ? "no such bucket" : "the group is off");
        el.moves_failed++;
        return true;
    }
    const unsigned from = static_cast<unsigned>(el.bucket_group[bucket]);
    if (from == to)
        return true;
    if (el.rss[from] || el.rss[to]) {
        APP_LOG_ERR("elastic: bucket %u is not moved: group %u is in RSS mode; step skipped", bucket,
                    el.rss[from] ? from : to);
        el.moves_failed++;
        return true;
    }
    unsigned fed = 0;
    for (int bg : el.bucket_group)
        fed += bg == static_cast<int>(to);
    const bool fresh = fed == 0 && cfg.sn_recovery;
    const bool watch = el.can_mark && el.cores[from] != 0;
    const bool strict = cfg.el_gate_strict && watch;
    ElAppEnv env{st, el};
    const ElMoved m = el_ctl_move(env, bucket, from, to, fresh, watch, strict, st.tsc_hz / 1000000ULL * cfg.el_hold_us);
    if (!m.nic_ok) {
        APP_LOG_ERR("elastic: the NIC refused to point bucket %u to group %u", bucket, to);
        el.moves_failed++;
        return m.answered;
    }
    el.bucket_group[bucket] = static_cast<int>(to);
    if (!m.answered)
        return false;
    el.moves++;
    const ElInStep &r = m.ring;
    std::string ring = "already fed, its lanes go on as they are";
    if (fresh) {
        char buf[200];
        snprintf(buf, sizeof(buf), "%u of %u lanes in step at offset %ld (%u reported%s), %lu empty slot(s), held "
                 "%.1f us", r.lanes, r.owned, r.off == SN_NO_OFF ? 0L : static_cast<long>(r.off), r.reported,
                 r.apart ? ", offsets too far apart" : "", static_cast<unsigned long>(r.pad),
                 el_us(st, m.t_open - m.t_nic));
        ring = buf;
    }
    char old[96];
    if (!watch)
        snprintf(old, sizeof(old), "not watched");
    else if (m.drained)
        snprintf(old, sizeof(old), "drained %.1f us after the update", el_us(st, m.t_drained - m.t_nic));
    else
        snprintf(old, sizeof(old), "not drained within %u us", cfg.el_hold_us);
    /* Keep this wording: the harnesses parse the line. */
    APP_LOG_INFO("elastic: bucket %u: group %u -> %u (%s gate), NIC update %.1f us, step %.1f us; new ring: %s; old "
                 "ring: %s", bucket, from, to, strict ? "strict" : "fast", static_cast<double>(m.nic_ns) / 1e3,
                 el_us(st, m.t_open - m.t0), ring.c_str(), old);
    return true;
}

/* A step rss=<g>: the group's flows go to RSS over its workers' own queues, its ring rests. */
static bool el_to_rss(AppState &st, unsigned g)
{
    ElasticState &el = *st.el;
    const AppConfig &cfg = st.cfg;
    if (!el.rss_ready || el.rss[g] || el.cores[g] == 0 || !el.can_mark) {
        APP_LOG_ERR("elastic: group %u is not turned to RSS: %s; step skipped", g,
                    !el.rss_ready ? "--el-rss is off" : el.rss[g] ? "it is in RSS mode already"
                    : el.cores[g] == 0 ? "it is off" : "the lanes cannot tell when the ring has sent what it had");
        el.switch_failed++;
        return true;
    }
    ElAppEnv env{st, el};
    const size_t first = el.handover_ns.size();
    const ElSwitched m = el_ctl_to_rss(env, g, true, cfg.el_gate_strict, st.tsc_hz / 1000000ULL * cfg.el_hold_us);
    if (!m.nic_ok) {
        APP_LOG_ERR("elastic: the NIC refused to turn the gate of group %u to RSS", g);
        el.switch_failed++;
        return m.answered;
    }
    el.rss[g] = 1;
    if (!m.answered)
        return false;
    el.to_rss++;
    char ring[96];
    if (m.drained)
        snprintf(ring, sizeof(ring), "drained %.1f us after the update, its lanes rest", el_us(st, m.t_drained - m.t_nic));
    else
        snprintf(ring, sizeof(ring), "not drained within %u us, its lanes stay with their cores", cfg.el_hold_us);
    /* Keep this wording: the harnesses parse the line. */
    APP_LOG_INFO("elastic: group %u: ring -> RSS (%s gate), NIC update %.1f us, step %.1f us; own queues taken %.1f us "
                 "%s the update; ring: %s; %zu hand-over(s)", g, cfg.el_gate_strict ? "strict" : "fast",
                 static_cast<double>(m.nic_ns) / 1e3, el_us(st, m.t_open - m.t0),
                 cfg.el_gate_strict ? el_us(st, m.t_open - m.t_nic) : el_us(st, m.t_nic - m.t0) - static_cast<double>(m.nic_ns) / 1e3,
                 cfg.el_gate_strict ? "after" : "before", ring, el.handover_ns.size() - first);
    return true;
}

/* A step ring=<g>: the group's flows go back to its ring, which starts in step as a new ring does. */
static bool el_to_ring(AppState &st, unsigned g)
{
    ElasticState &el = *st.el;
    const AppConfig &cfg = st.cfg;
    if (!el.rss_ready || !el.rss[g]) {
        APP_LOG_ERR("elastic: group %u is not turned to its ring: it is not in RSS mode; step skipped", g);
        el.switch_failed++;
        return true;
    }
    ElAppEnv env{st, el};
    const size_t first = el.handover_ns.size();
    const ElSwitched m = el_ctl_to_ring(env, g, el.cores[g], cfg.el_gate_strict, st.tsc_hz / 1000000ULL * cfg.el_hold_us);
    if (!m.nic_ok) {
        APP_LOG_ERR("elastic: the NIC refused to turn the gate of group %u to its ring", g);
        el.switch_failed++;
        return m.answered;
    }
    el.rss[g] = 0;
    if (!m.answered)
        return false;
    el.to_ring++;
    const ElInStep &r = m.ring;
    char own[96];
    if (m.drained)
        snprintf(own, sizeof(own), "empty %.1f us after the update, released", el_us(st, m.t_drained - m.t_nic));
    else
        snprintf(own, sizeof(own), "not empty within %u us, still polled", cfg.el_hold_us);
    /* Keep this wording: the harnesses parse the line. */
    APP_LOG_INFO("elastic: group %u: RSS -> ring (%s gate), NIC update %.1f us, step %.1f us; ring: %u of %u lanes in "
                 "step at offset %ld (%u reported%s), %lu empty slot(s), held %.1f us; own queues: %s; %zu hand-over(s)",
                 g, cfg.el_gate_strict ? "strict" : "fast", static_cast<double>(m.nic_ns) / 1e3,
                 el_us(st, m.t_open - m.t0), r.lanes, r.owned, r.off == SN_NO_OFF ? 0L : static_cast<long>(r.off),
                 r.reported, r.apart ? ", offsets too far apart" : "", static_cast<unsigned long>(r.pad),
                 el_us(st, m.t_open - m.t_nic), own, el.handover_ns.size() - first);
    return true;
}

/* ── --el-policy (S4): the policy of elastic_policy.hpp, fed every window ─────────────────────── */

/* The policy's surroundings: the steps above. */
struct ElPolEnv {
    AppState &st;
    ElasticState &el;
    unsigned groups() const { return el.groups; }
    unsigned L() const { return el.lanes_per_group; }
    unsigned cores(unsigned g) const { return el.cores[g]; }
    bool rss_ready() const { return el.rss_ready; }
    bool rss(unsigned g) const { return el.rss_ready && g < el.rss.size() && el.rss[g] != 0; }
    bool moves_ready() const { return !el.bucket_group.empty(); }
    unsigned nb_buckets() const { return static_cast<unsigned>(el.bucket_group.size()); }
    int bucket_group(unsigned b) const { return el.bucket_group[b]; }
    bool set_cores(unsigned g, unsigned c) { return el_set_cores(st, g, c); }
    bool move(unsigned b, unsigned g) { return el_move(st, b, g); }
    bool align(unsigned g, bool relearn) { return el_align(st, g, relearn); }
    bool to_rss(unsigned g) { return el_to_rss(st, g); }
    bool to_ring(unsigned g) { return el_to_ring(st, g); }
    void log(const std::string &m) const { APP_LOG_INFO("%s", m.c_str()); }
};

struct ElPolicyRun {
    ElPolicy<ElPolEnv> p;
    struct W {
        uint64_t rx = 0, tx = 0, drops = 0, bursts = 0, full = 0, own = 0, guard = 0, other = 0;
    };
    std::vector<W> w;                                  /* per worker, at the last window's end */
    std::vector<std::array<uint32_t, EL_FH_BINS>> fh;  /* per ring lane */
    std::vector<uint64_t> bucket;                      /* per bucket */
    uint64_t missed = 0, discards = 0;
    uint64_t discard_id = UINT64_MAX;                  /* xstat rx_prio0_buf_discard_packets */
    uint64_t last = 0, next = 0, period = 0;
    bool primed = false;
};

static void el_policy_tick(AppState &st, uint64_t now)
{
    ElasticState &el = *st.el;
    ElPolicyRun &pr = *el.pol;
    if (now < pr.next)
        return;
    const unsigned G = el.groups, L = el.lanes_per_group;
    ElWin w;
    w.t = static_cast<double>(now - el.t_first) / static_cast<double>(st.tsc_hz);
    w.dt = pr.last ? static_cast<double>(now - pr.last) / static_cast<double>(st.tsc_hz) : 0;
    w.g.assign(G, ElGroupWin());
    for (unsigned g = 0; g < G; g++) {
        w.g[g].own_rx.assign(L, 0);
        w.g[g].own_bursts.assign(L, 0);
        w.g[g].own_full.assign(L, 0);
    }
    for (unsigned i = 0; i < st.nb_workers && i < G * L; i++) {
        const WorkerStats &s = st.workers[i].stats;
        ElPolicyRun::W c;
        c.rx = __atomic_load_n(&s.rx_pkts, __ATOMIC_RELAXED);
        c.tx = __atomic_load_n(&s.tx_pkts, __ATOMIC_RELAXED);
        c.drops = __atomic_load_n(&s.tx_drops, __ATOMIC_RELAXED);
        c.bursts = __atomic_load_n(&s.rx_bursts, __ATOMIC_RELAXED);
        c.full = __atomic_load_n(&s.rx_full_bursts, __ATOMIC_RELAXED);
        c.own = __atomic_load_n(&s.el_rss_rx, __ATOMIC_RELAXED);
        c.guard = __atomic_load_n(&s.sn_guard, __ATOMIC_RELAXED);
        c.other = __atomic_load_n(&s.sn_other_sa, __ATOMIC_RELAXED);
        const ElPolicyRun::W &p = pr.w[i];
        ElGroupWin &x = w.g[i / L];
        x.rx += static_cast<double>(c.rx - p.rx);
        x.tx += static_cast<double>(c.tx - p.tx);
        x.ref += static_cast<double>(c.drops - p.drops);
        x.bursts += static_cast<double>(c.bursts - p.bursts);
        x.full += static_cast<double>(c.full - p.full);
        x.guard += static_cast<double>(c.guard - p.guard);
        x.other_sa += static_cast<double>(c.other - p.other);
        x.own_rx[i % L] = static_cast<double>(c.own - p.own);
        x.own_bursts[i % L] = static_cast<double>(c.bursts - p.bursts);
        x.own_full[i % L] = static_cast<double>(c.full - p.full);
        pr.w[i] = c;
    }
    for (unsigned j = 0; j < el.nb_lanes; j++) {
        const Lane &ln = el.lanes[j];
        ElGroupWin &x = w.g[j / L];
        for (unsigned b = 0; b < EL_FH_BINS; b++) {
            const uint32_t v = __atomic_load_n(&ln.fh[b], __ATOMIC_RELAXED);
            x.hist[b] += static_cast<double>(v - pr.fh[j][b]);
            pr.fh[j][b] = v;
        }
    }
    /* what the port lost at RX: the policy charges it to the groups (ElPolicy::charge_loss) */
    struct rte_eth_stats ps;
    uint64_t lost = 0;
    if (rte_eth_stats_get(st.port_id, &ps) == 0) {
        lost += ps.imissed - pr.missed;
        pr.missed = ps.imissed;
    }
    uint64_t disc = 0;
    if (pr.discard_id != UINT64_MAX && rte_eth_xstats_get_by_id(st.port_id, &pr.discard_id, &disc, 1) == 1) {
        lost += disc - pr.discards;
        pr.discards = disc;
    }
    w.port_lost = static_cast<double>(lost);
    if (!pr.bucket.empty()) {
        std::vector<uint64_t> cur(pr.bucket.size(), 0);
        if (doca_bucket_counters(cur.data(), static_cast<uint16_t>(cur.size())) == 0) {
            w.bucket.assign(cur.size(), 0);
            for (size_t b = 0; b < cur.size(); b++) {
                w.bucket[b] = static_cast<double>(cur[b] - pr.bucket[b]);
                pr.bucket[b] = cur[b];
            }
        }
    }
    pr.last = now;
    pr.next = now + pr.period;
    if (!pr.primed) { /* the first window only sets the counters' baseline */
        pr.primed = true;
        return;
    }
    ElPolEnv env{st, el};
    pr.p.step(env, w);
}

static void el_policy_init(AppState &st, ElasticState &el, uint64_t now)
{
    auto *pr = new ElPolicyRun;
    pr->p.c.core_mpps = st.cfg.el_core_mpps;
    pr->w.assign(st.nb_workers, ElPolicyRun::W());
    pr->fh.assign(el.nb_lanes, std::array<uint32_t, EL_FH_BINS>{});
    pr->bucket.assign(el.bucket_group.size(), 0);
    pr->period = st.tsc_hz / 1000ULL * st.cfg.el_policy_ms;
    pr->next = now;
    if (rte_eth_xstats_get_id_by_name(st.port_id, "rx_prio0_buf_discard_packets", &pr->discard_id) != 0)
        pr->discard_id = UINT64_MAX;
    el.pol = pr;
    APP_LOG_INFO("elastic policy: on, every %u ms from the first packet, planning with %.1f Mpps a core; flows shed "
                 "to a free group: %s; RSS: %s", st.cfg.el_policy_ms, st.cfg.el_core_mpps,
                 el.bucket_group.empty() ? "no (no --buckets)" : "yes", el.rss_ready ? "yes" : "no (no --el-rss)");
}

void elastic_ctl_tick(AppState &st, uint64_t now)
{
    if (st.el == nullptr)
        return;
    ElasticState &el = *st.el;
    const std::vector<AppConfig::ReconfStep> &steps = st.cfg.reconf;
    if (el.broken || (el.next_step >= steps.size() && !st.cfg.el_policy))
        return;
    if (el.t_first == 0) {
        /* the steps' clock starts with the first packet */
        uint64_t rx = 0;
        for (unsigned i = 0; i < st.nb_workers; i++)
            rx += __atomic_load_n(&st.workers[i].stats.rx_pkts, __ATOMIC_RELAXED);
        if (rx == 0)
            return;
        el.t_first = now;
        APP_LOG_INFO("elastic: first packet seen, %zu --reconf step(s) count from here", steps.size());
        if (st.cfg.el_policy)
            el_policy_init(st, el, now);
    }
    if (st.cfg.el_policy) {
        el_policy_tick(st, now);
        return;
    }
    while (el.next_step < steps.size() &&
           static_cast<double>(now - el.t_first) >= steps[el.next_step].t * static_cast<double>(st.tsc_hz)) {
        const size_t i = el.next_step++;
        const AppConfig::ReconfStep &sp = steps[i];
        bool ok = true;
        switch (sp.kind) {
        case AppConfig::ReconfStep::Kind::Cores:
            ok = el_set_cores(st, sp.group, sp.cores);
            break;
        case AppConfig::ReconfStep::Kind::Move:
            ok = el_move(st, static_cast<unsigned>(el.step_bucket[i]), sp.group);
            break;
        case AppConfig::ReconfStep::Kind::Align:
            ok = el_align(st, sp.group, sp.relearn);
            break;
        case AppConfig::ReconfStep::Kind::Rss:
            ok = el_to_rss(st, sp.group);
            break;
        case AppConfig::ReconfStep::Kind::Ring:
            ok = el_to_ring(st, sp.group);
            break;
        }
        if (!ok) {
            el.broken = true;
            return;
        }
    }
}

void elastic_report(AppState &st)
{
    if (st.el == nullptr)
        return;
    ElasticState &el = *st.el;
    if (el.pol != nullptr)
        /* Keep this wording: the harnesses parse the line. */
        APP_LOG_INFO("elastic policy: %u decision(s), %u switch(es) to RSS undone", el.pol->p.decisions,
                     el.pol->p.undone);
    std::vector<uint64_t> v = el.handover_ns;
    std::sort(v.begin(), v.end());
    const size_t n = v.size();
    uint64_t sum = 0;
    for (uint64_t x : v)
        sum += x;
    std::string cores;
    for (unsigned g = 0; g < el.groups; g++)
        cores += (g ? "," : "") + std::to_string(el.cores[g]);
    /* Keep this wording: the harnesses parse the line. */
    APP_LOG_INFO("elastic: %lu hand-over(s), %lu failed; hand-over time us: min %.1f mean %.1f p50 %.1f max %.1f; "
                 "cores per group at the end: %s", static_cast<unsigned long>(el.handovers),
                 static_cast<unsigned long>(el.failed), n ? static_cast<double>(v[0]) / 1e3 : 0.0,
                 n ? static_cast<double>(sum) / static_cast<double>(n) / 1e3 : 0.0,
                 n ? static_cast<double>(v[n / 2]) / 1e3 : 0.0, n ? static_cast<double>(v[n - 1]) / 1e3 : 0.0,
                 cores.c_str());
    if (!st.cfg.sn_recovery)
        return;
    /* The workers have stopped: the lanes are read as they were left. */
    APP_LOG_INFO("elastic: %lu bucket move(s), %lu failed; %lu align step(s)", static_cast<unsigned long>(el.moves),
                 static_cast<unsigned long>(el.moves_failed), static_cast<unsigned long>(el.aligns));
    if (el.rss_ready) {
        std::string mode;
        for (unsigned g = 0; g < el.groups; g++)
            mode += (g ? "," : "") + std::string(el.rss[g] ? "RSS" : "ring");
        /* Keep this wording: the harnesses parse the line. */
        APP_LOG_INFO("elastic: %lu switch(es) to RSS, %lu to the ring, %lu failed or skipped; mode per group at the "
                     "end: %s", static_cast<unsigned long>(el.to_rss), static_cast<unsigned long>(el.to_ring),
                     static_cast<unsigned long>(el.switch_failed), mode.c_str());
    }
    const unsigned L = el.lanes_per_group;
    for (unsigned g = 0; g < el.groups; g++) {
        std::string offs, posted;
        unsigned by_sn = 0;
        bool same = true;
        for (unsigned i = 0; i < L; i++) {
            const SnRec &r = el.lanes[g * L + i].snr;
            by_sn += !r.degraded && !r.resync;
            same = same && r.off == el.lanes[g * L].snr.off;
            offs += (i ? "/" : "") + std::to_string(r.off);
            posted += (i ? "/" : "") + std::to_string(r.posted);
        }
        unsigned fed = 0;
        for (int bg : el.bucket_group)
            fed += bg == static_cast<int>(g);
        /* Keep this wording: the harnesses parse the line. */
        APP_LOG_INFO("elastic: group %u at the end: %u core(s), %u bucket(s), %u of %u lanes place by SN, offsets %s "
                     "(%s), positions %s", g, el.cores[g], fed, by_sn, L, offs.c_str(), same ? "equal" : "not equal",
                     posted.c_str());
    }
}
