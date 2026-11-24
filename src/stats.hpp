#pragma once

#include "app.hpp"

#include <rte_ethdev.h>
#include <rte_lcore.h>

#include <cstdio>
#include <string>
#include <vector>

/* Per-core counter snapshot (relaxed loads of WorkerStats). */
struct CoreSnapshot {
    uint64_t rx_pkts = 0, tx_pkts = 0, tx_drops = 0, rx_bursts = 0, rx_full_bursts = 0,
             non_ipv4 = 0, work_cycles = 0, cycles_used = 0, cycles_wasted = 0,
             req_sent = 0, resp_matched = 0, resp_unmatched = 0, req_lost = 0, tx_batch_capped = 0,
             sn_reorder = 0, sn_gap_pkts = 0, sn_max_back = 0, spi_foreign = 0;
    uint64_t doorbells = 0; /* doorbell register writes of the core's TX queues (prom-dpdk mlx5 PMD) */
    bool have_doorbells = false;
    /* software distributor (--masters) */
    uint64_t dealt = 0, collected = 0, rx_held = 0, stalls = 0, ring_retries = 0, self_pkts = 0;
    /* software shared TX queue (--shared-txq) */
    uint64_t shq_posted = 0, shq_sends = 0, shq_busy = 0, shq_wait = 0, shq_full = 0;
    /* --nf */
    uint64_t nf_pkts = 0, nf_miss = 0, nf_cycles = 0, rx_sn_reorder = 0, rx_sn_checked = 0, rx_steer_miss = 0;
    /* responder drops (--test-drop-every) and the empty slots posted for them */
    uint64_t app_drops = 0, tx_skips = 0, skip_fail = 0;
    /* --sn-recovery and the silent-loss injectors */
    uint64_t sn_gap_slots = 0, sn_late = 0, sn_foreign = 0, sn_rebase = 0, sn_skip_short = 0, test_rx_lost = 0,
             test_stalls = 0, sn_guard = 0, sn_guard_slots = 0, sn_idle_pad = 0, sn_meta_none = 0, sn_meta_ok = 0,
             sn_meta_swapped = 0, sn_meta_bad = 0, el_lanes = 0, sn_other_sa = 0, sn_shared = 0, sn_align_pad = 0, sn_drain_pad = 0, esp_stripped = 0,
             esp_strip_bad = 0, el_rss_rx = 0, sn_mac_checked = 0, sn_mac_ok0 = 0, sn_mac_ok1 = 0, sn_mac_ok2 = 0, sn_mac_ok3 = 0,
             sn_mac_spi_ok = 0;
    /* requester --tx-trace: per-flow order */
    uint64_t flow_reorders = 0, flow_reorders3 = 0, flow_max_back = 0, flow_gaps = 0;
    /* requester: RTT histogram in powers of two of a microsecond (WorkerStats::rtt_l2) */
    uint64_t rtt_l2[RTT_L2_N] = {};
    uint64_t heavy_resp = 0, heavy_reorders = 0, heavy_max_back = 0, heavy_gaps = 0;
    /* the PMD's software-shared SQ (--sw-sq): this queue's counters and the SQ's state */
    bool have_sw = false;
    uint64_t sw_claims = 0, sw_claims_short = 0, sw_refused = 0, sw_nops = 0, sw_db_rings = 0, sw_db_busy = 0,
             sw_comp_calls = 0, sw_comp_busy = 0, sw_freed = 0, sw_tail = 0, sw_head = 0, sw_comp_head = 0,
             sw_foreign = 0;
    uint16_t sw_error = 0, sw_stride = 0;
};

class StatsReporter {
public:
    int init(AppState &st);
    /* Take fresh baselines (end of warmup): totals restart from zero. */
    void rebase();
    /* Print (and optionally append CSV for) one window of window_tsc cycles. */
    void report(uint64_t window_tsc, bool is_final);
    void close();

private:
    void report_summary(const struct rte_eth_stats &s, uint64_t window_tsc, double window_s);
    void report_responder_summary(const struct rte_eth_stats &s, uint64_t window_tsc, double window_s);
    /* Reads the summary xstats (see sum_ids_) into vals; false if unavailable. */
    bool read_summary_xstats(std::vector<uint64_t> &vals) const;
    void report_port(const struct rte_eth_stats &s, uint64_t window_tsc, double window_s, bool is_final);
    void report_xstats(uint64_t window_tsc, double window_s, bool is_final);
    void report_cores(uint64_t window_tsc, double window_s, bool is_final);
    void report_rtt(bool is_final);
    void csv_row(const char *scope, const std::string &id, const char *metric,
                 uint64_t total, uint64_t delta, double rate);
    CoreSnapshot snapshot(const WorkerCtx &w) const;

    AppState *st_ = nullptr;
    uint64_t hz_ = 0;
    uint64_t start_tsc_ = 0;
    uint64_t window_index_ = 0;
    /* current window identity for CSV rows */
    double elapsed_s_ = 0, window_s_ = 0;
    bool is_final_ = false;

    struct rte_eth_stats port_base_{}, port_prev_{};
    std::vector<std::string> xs_names_;
    std::vector<uint64_t> xs_ids_, xs_base_, xs_prev_;
    std::vector<CoreSnapshot> core_base_, core_prev_;
    /* Responder summary: NIC xstats by id, each -1 when the PMD lacks it.
     * [0] rx_phy_packets (offered at the port), [1] rx_prio0_buf_discard_packets
     * (dropped in the NIC before any RX queue). */
    int64_t sum_ids_[2] = {-1, -1};
    uint64_t sum_base_[2] = {0, 0}, sum_prev_[2] = {0, 0};
    /* --rx-queues > 1: xstat ids of rx_q<N>_packets for every RX queue, to
     * show how RSS split the traffic (empty when the PMD lacks them). */
    std::vector<uint64_t> rxq_ids_, rxq_base_, rxq_prev_;
    FILE *csv_ = nullptr;
};

/* DPDK /eal/lcore/usage telemetry callback (rte_lcore_register_usage_cb). */
int lcore_usage_cb(unsigned int lcore_id, struct rte_lcore_usage *usage);
