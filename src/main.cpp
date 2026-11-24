#include "app.hpp"
#include "bringup.hpp"
#include "config.hpp"
#include "dist.hpp"
#include "elastic.hpp"
#include "esp_hw.hpp"
#include "lane_epoch.hpp"
#include "nf.hpp"
#include "requester.hpp"
#include "responder.hpp"
#include "shq.hpp"
#include "stats.hpp"

#include <rte_eal.h>
#include <rte_cycles.h>
#include <rte_launch.h>

#include <algorithm>
#include <csignal>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

AppState g_app;
static volatile bool g_run_loop_active = false;

/* First signal while the run loop is active asks for a clean stop; a signal
 * during bring-up, or a second one, terminates (korba main.cpp). */
static void signal_handler(int signum)
{
    if (signum != SIGINT && signum != SIGTERM)
        return;
    if (!g_run_loop_active || g_app.force_quit) {
        signal(signum, SIG_DFL);
        raise(signum);
        return;
    }
    g_app.force_quit = true;
}

static int worker_entry(void *arg)
{
    AppState *st = static_cast<AppState *>(arg);
    const int widx = st->lcore_to_worker[rte_lcore_id()];
    if (widx < 0)
        return 0;
    const WorkerCtx &w = st->workers[widx];
    switch (w.role) {
    case Role::Responder:
        if (w.shq != nullptr)
            return shq_loop(arg);
        if (w.dist_role == DistRole::Master)
            return dist_master_loop(arg);
        if (w.dist_role == DistRole::TxMaster)
            return dist_tx_master_loop(arg);
        if (w.dist_role == DistRole::Worker)
            return dist_worker_loop(arg);
        if (st->cfg.elastic)
            return elastic_loop(arg);
        return responder_loop(arg);
    case Role::Requester:
        return requester_loop(arg);
    }
    return -1;
}

/* Main lcore: warmup, periodic reports, duration (korba core.cpp main_worker). */
static void monitor_loop(AppState &st, StatsReporter &rep)
{
    const AppConfig &cfg = st.cfg;
    const uint64_t hz = st.tsc_hz;
    const auto s_to_tsc = [hz](double s) { return static_cast<uint64_t>(s * static_cast<double>(hz)); };
    const uint64_t start = rte_rdtsc();
    const uint64_t duration_tsc = s_to_tsc(cfg.duration_s);
    const uint64_t warmup_tsc = s_to_tsc(cfg.warmup_s);
    const uint64_t interval_tsc = s_to_tsc(cfg.stats_interval_s);
    uint64_t prev_report = start;

    if (warmup_tsc == 0) {
        rep.rebase();
        st.measuring = true;
    }
    /* --test-retarget: the bucket of one flow goes to the next group and back, every test_retarget_ms. */
    const uint64_t flip_tsc = s_to_tsc(cfg.test_retarget_ms / 1000.0);
    const unsigned step_ms = cfg.test_retarget_ms != 0 && cfg.test_retarget_ms < 100 ? cfg.test_retarget_ms : 100;
    uint16_t flip_bucket = 0, flip_home = 0;
    bool flip_on = false, flip_away = false;
    uint64_t next_flip = start + flip_tsc, flips = 0, flip_fail = 0;
    std::vector<uint64_t> flip_ns;
    if (cfg.test_retarget_ms != 0) {
        if (doca_bucket_of(cfg, cfg.test_retarget_src, &flip_bucket, &flip_home) < 0) {
            APP_LOG_ERR("--test-retarget: cannot find the bucket of %s", cfg.test_retarget_src.c_str());
        } else {
            flip_on = true;
            flip_ns.reserve(1 << 16);
            APP_LOG_INFO("test retarget: bucket %u (flow %s) moves between group %u and group %u every %u ms",
                         flip_bucket, cfg.test_retarget_src.c_str(), flip_home, (flip_home + 1) % cfg.musq_groups,
                         cfg.test_retarget_ms);
        }
    }
    while (!st.force_quit) {
        rte_delay_ms(step_ms);
        const uint64_t now = rte_rdtsc();
        elastic_ctl_tick(st, now); /* --reconf steps that are due */
        if (flip_on && now >= next_flip) {
            const uint16_t to = flip_away ? flip_home : static_cast<uint16_t>((flip_home + 1) % cfg.musq_groups);
            uint64_t ns = 0;
            if (doca_bucket_set_group(flip_bucket, to, &ns) == 0) {
                flip_away = !flip_away;
                flips++;
                flip_ns.push_back(ns);
                if (flips <= 4)
                    APP_LOG_INFO("test retarget: bucket %u -> group %u in %.1f us", flip_bucket, to,
                                 static_cast<double>(ns) / 1e3);
            } else {
                flip_fail++;
            }
            next_flip = now + flip_tsc;
        }
        if (duration_tsc && now - start >= duration_tsc) {
            APP_LOG_INFO("run duration reached (%.1fs), stopping", cfg.duration_s);
            st.force_quit = true;
            break;
        }
        if (!st.measuring && now - start >= warmup_tsc) {
            APP_LOG_INFO("warmup done (%.1fs), measurement starts", cfg.warmup_s);
            rep.rebase();
            st.measuring = true;
            prev_report = now;
            continue;
        }
        if (st.measuring && now - prev_report >= interval_tsc) {
            rep.report(now - prev_report, false);
            prev_report = now;
        }
    }
    if (flip_on) {
        /* Keep this wording: the E1 harness parses the line. */
        std::sort(flip_ns.begin(), flip_ns.end());
        const size_t n = flip_ns.size();
        uint64_t sum = 0;
        for (uint64_t v : flip_ns)
            sum += v;
        APP_LOG_INFO("test retarget: %lu updates of bucket %u, %lu failed; update time us: min %.1f mean %.1f "
                     "p50 %.1f p99 %.1f max %.1f", static_cast<unsigned long>(flips), flip_bucket,
                     static_cast<unsigned long>(flip_fail), n ? static_cast<double>(flip_ns[0]) / 1e3 : 0.0,
                     n ? static_cast<double>(sum) / static_cast<double>(n) / 1e3 : 0.0,
                     n ? static_cast<double>(flip_ns[n / 2]) / 1e3 : 0.0,
                     n ? static_cast<double>(flip_ns[n - 1 - (n - 1) / 100]) / 1e3 : 0.0,
                     n ? static_cast<double>(flip_ns[n - 1]) / 1e3 : 0.0);
    }
    /* Workers stop; the final report covers the tail window. */
    rte_eal_mp_wait_lcore();
    const uint64_t now = rte_rdtsc();
    if (!st.measuring) {
        rep.rebase();
        st.measuring = true;
    }
    rep.report(now - prev_report, true);
}

int main(int argc, char **argv)
{
    AppState &st = g_app;
    AppConfig &cfg = st.cfg;

    /* Keep stdout (config + stats tables) ordered with the RTE_LOG lines on
     * stderr when both are redirected to one file. */
    setvbuf(stdout, nullptr, _IOLBF, 0);

    const int pr = parse_cli(argc, argv, cfg);
    if (pr != 0)
        return pr < 0 ? EXIT_FAILURE : EXIT_SUCCESS;
    if (!validate_config(cfg))
        return EXIT_FAILURE;

    const std::vector<std::string> eal = build_eal_argv(cfg, argv[0]);
    print_resolved_config(cfg, eal);
    if (cfg.dry_run)
        return EXIT_SUCCESS;

    /* The DOCA SDK reads this when the pipeline is installed; `env -i` runs
     * would otherwise lose it. */
    if (cfg.doca_enabled())
        setenv("DOCA_PIPELINES_MODE", doca_mode_name(cfg.doca_mode), 1);
    /* --group-hash src: the prom-dpdk DOCA pipeline's group hash on the outer
     * IPv4 source only (doca_pipelines_init_groups reads it). */
    if (cfg.group_hash_src)
        setenv("DOCA_PIPELINES_GROUP_HASH", "src", 1);
    /* --esp-decap nic (always with esp_rss): the NIC decrypts and strips ESP
     * after the SN steering (prom-dpdk doca_pipelines_esp_decap.cpp). */
    if (cfg.esp_decap)
        setenv("DOCA_PIPELINES_ESP_DECAP", "1", 1);
    /* --esp-decap keep|app: decrypt only (the elastic pipelines SDK; doca_init checks that it knows it). */
    if (cfg.esp_keep)
        setenv("DOCA_PIPELINES_ESP_DECAP", "keep", 1);
    /* --sn-source meta and --buckets: switches of the elastic pipelines SDK (the o3el variants); doca_init
     * refuses to go on when the linked SDK does not know them. */
    if (cfg.sn_meta || cfg.test_meta)
        setenv("DOCA_PIPELINES_SN_META", "1", 1);
    if (cfg.sn_mark)
        setenv("DOCA_PIPELINES_SN_MARK", "1", 1);
    if (cfg.sn_mac)
        setenv("DOCA_PIPELINES_SN_MAC", "dst", 1);
    /* --el-rss: a gate per group, and RSS over the group's lcores' own RX queues (one a lane) */
    if (cfg.el_rss)
        setenv("DOCA_PIPELINES_RSS_QUEUES", std::to_string(cfg.musq_group_eff()).c_str(), 1);
    if (cfg.buckets != 0) {
        setenv("DOCA_PIPELINES_BUCKETS", std::to_string(cfg.buckets).c_str(), 1);
        setenv("DOCA_PIPELINES_BUCKET_UPDATE", cfg.bucket_by_miss ? "miss" : "entry", 1);
    }

    std::vector<char *> eal_argv;
    for (const auto &a : eal)
        eal_argv.push_back(strdup(a.c_str()));
    eal_argv.push_back(nullptr);
    int ret = rte_eal_init(static_cast<int>(eal.size()), eal_argv.data());
    if (ret < 0) {
        fprintf(stderr, "rte_eal_init failed: %s\n", rte_strerror(rte_errno));
        return EXIT_FAILURE;
    }
    signal(SIGINT, signal_handler);
    signal(SIGTERM, signal_handler);
    st.tsc_hz = rte_get_tsc_hz();
    st.port_id = 0;
    if (cfg.nf_selftest != 0) {
        /* Offline: no port, no workers (EAL --no-pci --no-huge). */
        const int r = nf_selftest(st);
        rte_eal_cleanup();
        return r == 0 ? EXIT_SUCCESS : EXIT_FAILURE;
    }

    int rc = EXIT_FAILURE;
    bool doca_up = false, port_up = false;
    StatsReporter reporter;

    if (cfg.doca_enabled()) {
        if (doca_probe(cfg) < 0)
            goto out;
    } else if (cfg.esp_hw) {
        if (esp_hw_probe(cfg) < 0)
            goto out;
    } else if (rte_eth_dev_count_avail() < 1) {
        APP_LOG_ERR("no ethdev found for %s", cfg.pci.c_str());
        goto out;
    }
    if (setup_workers(st) < 0)
        goto out;
    if (create_pools(st) < 0)
        goto out;
    if (configure_port(st) < 0)
        goto out;
    port_up = true;
    if (cfg.doca_enabled()) {
        if (doca_init(cfg, cfg.musq_groups, cfg.group_rx_queues()) < 0)
            goto out;
        doca_up = true;
    }
    if (cfg.role == Role::Requester) {
        if (requester_init(st) < 0)
            goto out;
    } else {
        responder_init(cfg, st.tsc_hz);
        lane_pmd_init();
        if (lane_slot_check(st) < 0 || lane_group_check(st) < 0 || lane_epoch_init(st) < 0 || dist_init(st) < 0 ||
            shq_init(st) < 0 || nf_init(st) < 0 || lane_skip_init(st) < 0 || elastic_init(st) < 0)
            goto out;
    }
    if (reporter.init(st) < 0)
        goto out;
    rte_lcore_register_usage_cb(lcore_usage_cb);

    g_run_loop_active = true;
    for (unsigned i = 0; i < st.nb_workers; i++) {
        ret = rte_eal_remote_launch(worker_entry, &st, st.workers[i].lcore_id);
        if (ret != 0) {
            APP_LOG_ERR("cannot launch worker on lcore %u: %s", st.workers[i].lcore_id, rte_strerror(-ret));
            st.force_quit = true;
            rte_eal_mp_wait_lcore();
            goto out;
        }
    }
    monitor_loop(st, reporter);
    elastic_report(st);
    nf_report(st); /* the workers have stopped: their counter tables are final */
    rc = EXIT_SUCCESS;

out:
    st.force_quit = true;
    rte_eal_mp_wait_lcore();
    reporter.close();
    lane_epoch_dump(st); /* workers are stopped: the only reader of the lane logs */
    /* l3fwd order: flow rules, ports, DOCA (set up last), then EAL. */
    if (port_up && cfg.role == Role::Requester)
        requester_stop(st);
    if (port_up)
        stop_port(st);
    if (doca_up || cfg.doca_enabled())
        doca_cleanup();
    if (cfg.esp_hw)
        esp_hw_cleanup();
    requester_cleanup(st);
    lane_epoch_cleanup(st);
    dist_cleanup(st); /* every lcore has stopped: frees what the rings still hold */
    shq_cleanup(st);
    nf_cleanup(st);
    free_pools(st);
    rte_eal_cleanup();
    /* eal_argv strings are intentionally not freed: rte_eal_init() takes
     * ownership of (and frees) some of them, so a free here double-frees. */
    APP_LOG_INFO("bye");
    return rc;
}
