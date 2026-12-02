#include "stats.hpp"
#include "config.hpp"
#include "esp_hw.hpp"
#include "lane_epoch.hpp"
#include "shq.hpp"

#include <fmt/format.h>

#include <rte_cycles.h>

#include <hdr/hdr_histogram.h>

#include <algorithm>
#include <cstring>
#include <ctime>
#include <functional>

/* ── formatting helpers (korba stats_report.cpp) ─────────────────────────── */

static std::string group_u64(uint64_t n)
{
    std::string s = fmt::format("{}", n);
    const std::size_t len = s.size();
    std::string r;
    r.reserve(len + len / 3);
    for (std::size_t i = 0; i < len; ++i) {
        if (i > 0 && (len - i) % 3 == 0)
            r.push_back(',');
        r.push_back(s[i]);
    }
    return r;
}

static std::string fmt_bandwidth(uint64_t delta_bytes, double window_s)
{
    if (window_s <= 0.0 || delta_bytes == 0)
        return "-";
    const double bps = static_cast<double>(delta_bytes) * 8.0 / window_s;
    if (bps >= 1e9) return fmt::format("{:.2f} Gbps", bps / 1e9);
    if (bps >= 1e6) return fmt::format("{:.2f} Mbps", bps / 1e6);
    if (bps >= 1e3) return fmt::format("{:.2f} Kbps", bps / 1e3);
    return fmt::format("{:.0f} bps", bps);
}

static std::string fmt_total_delta(uint64_t total, uint64_t delta)
{
    if (delta > 0)
        return fmt::format("{} (+{})", group_u64(total), group_u64(delta));
    return group_u64(total);
}

static std::string fmt_counter(uint64_t total, uint64_t delta, uint64_t pps)
{
    std::string s = fmt_total_delta(total, delta);
    if (pps > 0)
        s += fmt::format("  [{} pps]", group_u64(pps));
    return s;
}

/* Two-column label | value table (korba GlobalTable). */
class KvTable {
public:
    void add(const char *label, const std::string &value) { rows_.push_back({label, value}); }
    bool empty() const { return rows_.empty(); }
    void print(const char *title, FILE *fp = stdout) const
    {
        if (rows_.empty())
            return;
        std::size_t lw = 0, vw = 0;
        for (const auto &r : rows_) {
            lw = std::max(lw, r.first.size());
            vw = std::max(vw, r.second.size());
        }
        if (title)
            fprintf(fp, "\n=== %s ===\n", title);
        const std::string sep = std::string(lw, '-') + "-+-" + std::string(vw, '-');
        fprintf(fp, "%-*s | %s\n", static_cast<int>(lw), "Metric", "Value");
        fprintf(fp, "%s\n", sep.c_str());
        for (const auto &r : rows_)
            fprintf(fp, "%-*s | %s\n", static_cast<int>(lw), r.first.c_str(), r.second.c_str());
    }

private:
    std::vector<std::pair<std::string, std::string>> rows_;
};

/* Metrics as rows, cores as columns (korba StatsTable, reduced). */
class CoreTable {
public:
    void add_column(const std::string &hdr) { headers_.push_back(hdr); }
    void add_row(const std::string &label, const std::vector<std::string> &cells)
    {
        rows_.push_back({label, cells});
    }
    void print(FILE *fp = stdout) const
    {
        if (headers_.empty()) {
            fprintf(fp, "  (no active cores)\n");
            return;
        }
        const std::size_t ncols = headers_.size() + 1;
        std::vector<std::size_t> widths(ncols, 0);
        widths[0] = std::strlen("Metric");
        for (std::size_t j = 0; j < headers_.size(); j++)
            widths[j + 1] = headers_[j].size();
        for (const auto &r : rows_) {
            widths[0] = std::max(widths[0], r.first.size());
            for (std::size_t j = 0; j < r.second.size() && j + 1 < ncols; j++)
                widths[j + 1] = std::max(widths[j + 1], r.second[j].size());
        }
        fprintf(fp, "%-*s", static_cast<int>(widths[0]), "Metric");
        for (std::size_t j = 0; j < headers_.size(); j++)
            fprintf(fp, " | %*s", static_cast<int>(widths[j + 1]), headers_[j].c_str());
        fprintf(fp, "\n");
        std::string sep(widths[0], '-');
        for (std::size_t j = 1; j < ncols; j++)
            sep += "-+-" + std::string(widths[j], '-');
        fprintf(fp, "%s\n", sep.c_str());
        for (const auto &r : rows_) {
            fprintf(fp, "%-*s", static_cast<int>(widths[0]), r.first.c_str());
            for (std::size_t j = 0; j < r.second.size() && j + 1 < ncols; j++)
                fprintf(fp, " | %*s", static_cast<int>(widths[j + 1]), r.second[j].c_str());
            fprintf(fp, "\n");
        }
    }

private:
    std::vector<std::string> headers_;
    std::vector<std::pair<std::string, std::vector<std::string>>> rows_;
};

/* ── StatsReporter ───────────────────────────────────────────────────────── */

CoreSnapshot StatsReporter::snapshot(const WorkerCtx &w) const
{
    CoreSnapshot s;
    const WorkerStats &ws = w.stats;
#define LD(f) __atomic_load_n(&ws.f, __ATOMIC_RELAXED)
    s.rx_pkts = LD(rx_pkts);
    s.tx_pkts = LD(tx_pkts);
    s.tx_drops = LD(tx_drops);
    s.rx_bursts = LD(rx_bursts);
    s.rx_full_bursts = LD(rx_full_bursts);
    s.non_ipv4 = LD(non_ipv4);
    s.work_cycles = LD(work_cycles);
    s.cycles_used = LD(cycles_used);
    s.cycles_wasted = LD(cycles_wasted);
    s.req_sent = LD(req_sent);
    s.resp_matched = LD(resp_matched);
    s.resp_unmatched = LD(resp_unmatched);
    s.req_lost = LD(req_lost);
    s.tx_batch_capped = LD(tx_batch_capped);
    s.sn_reorder = LD(sn_reorder);
    s.sn_gap_pkts = LD(sn_gap_pkts);
    s.sn_max_back = LD(sn_max_back);
    s.spi_foreign = LD(spi_foreign);
    s.dealt = LD(dealt);
    s.collected = LD(collected);
    s.rx_held = LD(rx_held);
    s.stalls = LD(stalls);
    s.self_pkts = LD(self_pkts);
    s.ring_retries = LD(ring_retries);
    s.nf_pkts = LD(nf_pkts);
    s.nf_miss = LD(nf_miss);
    s.app_drops = LD(app_drops);
    s.flow_reorders = LD(flow_reorders);
    s.flow_reorders3 = LD(flow_reorders3);
    s.flow_max_back = LD(flow_max_back);
    s.flow_gaps = LD(flow_gaps);
    for (unsigned k = 0; k < RTT_L2_N; k++)
        s.rtt_l2[k] = LD(rtt_l2[k]);
    s.heavy_resp = LD(heavy_resp);
    s.heavy_reorders = LD(heavy_reorders);
    s.heavy_max_back = LD(heavy_max_back);
    s.heavy_gaps = LD(heavy_gaps);
    s.tx_skips = LD(tx_skips);
    s.skip_fail = LD(skip_fail);
    s.sn_gap_slots = LD(sn_gap_slots);
    s.sn_late = LD(sn_late);
    s.sn_foreign = LD(sn_foreign);
    s.sn_rebase = LD(sn_rebase);
    s.sn_skip_short = LD(sn_skip_short);
    s.sn_guard = LD(sn_guard);
    s.sn_guard_slots = LD(sn_guard_slots);
    s.sn_idle_pad = LD(sn_idle_pad);
    s.sn_meta_none = LD(sn_meta_none);
    s.sn_meta_ok = LD(sn_meta_ok);
    s.sn_meta_swapped = LD(sn_meta_swapped);
    s.sn_meta_bad = LD(sn_meta_bad);
    s.el_lanes = LD(el_lanes);
    s.sn_other_sa = LD(sn_other_sa);
    s.sn_shared = LD(sn_shared);
    s.sn_align_pad = LD(sn_align_pad);
    s.sn_drain_pad = LD(sn_drain_pad);
    s.el_rss_rx = LD(el_rss_rx);
    s.esp_stripped = LD(esp_stripped);
    s.esp_strip_bad = LD(esp_strip_bad);
    s.sn_mac_checked = LD(sn_mac_checked);
    s.sn_mac_ok0 = LD(sn_mac_ok0);
    s.sn_mac_ok1 = LD(sn_mac_ok1);
    s.sn_mac_ok2 = LD(sn_mac_ok2);
    s.sn_mac_ok3 = LD(sn_mac_ok3);
    s.sn_mac_spi_ok = LD(sn_mac_spi_ok);
    s.test_rx_lost = LD(test_rx_lost);
    s.test_stalls = LD(test_stalls);
    s.nf_cycles = LD(nf_cycles);
    s.rx_sn_reorder = LD(rx_sn_reorder);
    s.rx_sn_checked = LD(rx_sn_checked);
    s.rx_steer_miss = LD(rx_steer_miss);
    s.shq_posted = LD(shq_posted);
    s.shq_sends = LD(shq_sends);
    s.shq_busy = LD(shq_busy);
    s.shq_wait = LD(shq_wait);
    s.shq_full = LD(shq_full);
#undef LD
    for (unsigned l = 0; l < w.nb_tx_lanes; l++) {
        uint64_t db = 0;
        if (!lane_doorbells(w.port_id, w.txbuf[l].queue_id, &db))
            break;
        s.doorbells += db;
        s.have_doorbells = true;
    }
    if (st_->cfg.sw_sq_on() && w.nb_tx_lanes == 1 && !w.plain) {
        PmdSwSqStats ss;
        if (lane_sw_sq_stats(w.port_id, w.txbuf[0].queue_id, &ss)) {
            s.have_sw = true;
            s.sw_claims = ss.claims;
            s.sw_claims_short = ss.claims_short;
            s.sw_refused = ss.refused;
            s.sw_nops = ss.nop_slots;
            s.sw_db_rings = ss.db_rings;
            s.sw_db_busy = ss.db_busy;
            s.sw_comp_calls = ss.comp_calls;
            s.sw_comp_busy = ss.comp_busy;
            s.sw_freed = ss.freed_slots;
            s.sw_tail = ss.tail;
            s.sw_head = ss.head;
            s.sw_comp_head = ss.comp_head;
            s.sw_foreign = ss.foreign_cqes;
            s.sw_error = ss.error;
            s.sw_stride = ss.stride;
        }
    }
    if (st_->cfg.sn_pmd && !w.plain) {
        /* --sn-recovery pmd: the lanes' counters are the PMD's. A lane has no worker of its own under --elastic;
         * lane q's are shown with worker q mod workers. */
        const unsigned nq = st_->cfg.nb_group_tx_queues();
        for (unsigned q = w.worker_idx; q < nq; q += st_->nb_workers) {
            PmdSnStats ss;
            if (!lane_sn_stats(w.port_id, static_cast<uint16_t>(q), &ss))
                break;
            s.sn_gap_slots += ss.gap_slots;
            s.tx_skips += ss.gap_slots;
            s.sn_late += ss.late;
            s.sn_foreign += ss.foreign;
            s.sn_rebase += ss.rebases;
            s.sn_skip_short += ss.skip_short;
            /* the PMD's overload guard: its rounds as "SN guard trips", their pads as "SN align pad slots" */
            s.sn_guard += ss.guard_trips;
            s.sn_align_pad += ss.guard_pad_slots;
            s.tx_skips += ss.guard_pad_slots;
        }
    }
    return s;
}

int StatsReporter::init(AppState &st)
{
    st_ = &st;
    hz_ = st.tsc_hz;
    const uint16_t port = st.port_id;

    const int n = rte_eth_xstats_get_names(port, nullptr, 0);
    if (n > 0) {
        std::vector<struct rte_eth_xstat_name> names(n);
        std::vector<uint64_t> ids(n);
        if (rte_eth_xstats_get_names(port, names.data(), n) == n) {
            for (int i = 0; i < n; i++) {
                xs_names_.emplace_back(names[i].name);
                xs_ids_.push_back(static_cast<uint64_t>(i));
                if (strcmp(names[i].name, "rx_phy_packets") == 0)
                    sum_ids_[0] = i;
                else if (strcmp(names[i].name, "rx_prio0_buf_discard_packets") == 0)
                    sum_ids_[1] = i;
            }
            xs_base_.assign(n, 0);
            xs_prev_.assign(n, 0);
            /* Per-queue RX counts: how RSS splits over --rx-queues, or how the
             * hash splits the flows over the mu_sq groups and the round
             * robin inside each of them. */
            if (st.cfg.rx_queues > 1 || st.cfg.musq_groups > 1) {
                for (unsigned q = 0; q < st.cfg.nb_rx_queues(); q++) {
                    const std::string want = fmt::format("rx_q{}_packets", q);
                    for (int i = 0; i < n; i++)
                        if (want == names[i].name) {
                            rxq_ids_.push_back(static_cast<uint64_t>(i));
                            break;
                        }
                }
                if (rxq_ids_.size() != st.cfg.nb_rx_queues()) {
                    APP_LOG_WARN("port %u has no rx_q<N>_packets xstat for every RX queue; no per-queue RX rows", port);
                    rxq_ids_.clear();
                }
                rxq_base_.assign(rxq_ids_.size(), 0);
                rxq_prev_.assign(rxq_ids_.size(), 0);
            }
        }
    }
    core_base_.assign(st.nb_workers, CoreSnapshot{});
    core_prev_.assign(st.nb_workers, CoreSnapshot{});

    if (!st.cfg.stats_csv.empty()) {
        csv_ = fopen(st.cfg.stats_csv.c_str(), "a");
        if (csv_ == nullptr) {
            APP_LOG_ERR("cannot open %s for writing", st.cfg.stats_csv.c_str());
            return -1;
        }
        if (ftell(csv_) == 0)
            fprintf(csv_, "timestamp_s,window_index,elapsed_s,window_s,is_final,scope,id,metric,total,delta,rate\n");
    }
    rebase();
    return 0;
}

void StatsReporter::rebase()
{
    start_tsc_ = rte_rdtsc();
    window_index_ = 0;
    rte_eth_stats_get(st_->port_id, &port_base_);
    port_prev_ = port_base_;
    std::vector<uint64_t> sv;
    if (read_summary_xstats(sv))
        for (int k = 0; k < 2; k++)
            sum_base_[k] = sum_prev_[k] = sv[k];
    if (!xs_ids_.empty()) {
        std::vector<uint64_t> vals(xs_ids_.size());
        if (rte_eth_xstats_get_by_id(st_->port_id, xs_ids_.data(), vals.data(),
                                     static_cast<unsigned>(xs_ids_.size())) == static_cast<int>(xs_ids_.size())) {
            xs_base_ = vals;
            xs_prev_ = vals;
        }
    }
    if (!rxq_ids_.empty() &&
        rte_eth_xstats_get_by_id(st_->port_id, rxq_ids_.data(), rxq_base_.data(),
                                 static_cast<unsigned>(rxq_ids_.size())) == static_cast<int>(rxq_ids_.size()))
        rxq_prev_ = rxq_base_;
    for (unsigned i = 0; i < st_->nb_workers; i++) {
        core_base_[i] = snapshot(st_->workers[i]);
        core_prev_[i] = core_base_[i];
        if (st_->workers[i].rtt_hist)
            hdr_reset(st_->workers[i].rtt_hist);
    }
}

void StatsReporter::csv_row(const char *scope, const std::string &id, const char *metric,
                            uint64_t total, uint64_t delta, double rate)
{
    if (csv_ == nullptr)
        return;
    fprintf(csv_, "%ld,%lu,%.3f,%.3f,%d,%s,%s,%s,%lu,%lu,%.3f\n",
            static_cast<long>(time(nullptr)), static_cast<unsigned long>(window_index_),
            elapsed_s_, window_s_, is_final_ ? 1 : 0, scope, id.c_str(), metric,
            static_cast<unsigned long>(total), static_cast<unsigned long>(delta), rate);
}

void StatsReporter::report(uint64_t window_tsc, bool is_final)
{
    const uint64_t now = rte_rdtsc();
    window_index_++;
    elapsed_s_ = hz_ ? static_cast<double>(now - start_tsc_) / static_cast<double>(hz_) : 0.0;
    window_s_ = hz_ ? static_cast<double>(window_tsc) / static_cast<double>(hz_) : 0.0;
    is_final_ = is_final;

    printf("\n######## %s report #%lu: elapsed %.1fs, window %.3fs ########\n",
           is_final ? "FINAL" : "interval", static_cast<unsigned long>(window_index_), elapsed_s_, window_s_);
    struct rte_eth_stats ps;
    if (rte_eth_stats_get(st_->port_id, &ps) != 0)
        memset(&ps, 0, sizeof(ps));
    if (st_->cfg.role == Role::Requester)
        report_summary(ps, window_tsc, window_s_);
    else
        report_responder_summary(ps, window_tsc, window_s_);
    report_port(ps, window_tsc, window_s_, is_final);
    report_xstats(window_tsc, window_s_, is_final);
    report_cores(window_tsc, window_s_, is_final);
    if (st_->cfg.role == Role::Requester)
        report_rtt(is_final);
    fflush(stdout);
    if (csv_)
        fflush(csv_);
}

/* Requester headline: totals since measurement start, window rates, and the
 * end-to-end drops (requests sent that never came back, incl. in flight). */
void StatsReporter::report_summary(const struct rte_eth_stats &s, uint64_t window_tsc, double window_s)
{
    const struct rte_eth_stats &base = port_base_, &prev = port_prev_;
    auto rate = [&](uint64_t d) -> double {
        return window_tsc ? static_cast<double>(d) * hz_ / window_tsc : 0.0;
    };
    const uint64_t tx_t = s.opackets - base.opackets, rx_t = s.ipackets - base.ipackets;
    const uint64_t txb_t = s.obytes - base.obytes, rxb_t = s.ibytes - base.ibytes;
    const uint64_t tx_d = s.opackets - prev.opackets, rx_d = s.ipackets - prev.ipackets;
    const uint64_t txb_d = s.obytes - prev.obytes, rxb_d = s.ibytes - prev.ibytes;
    const uint64_t drops = tx_t > rx_t ? tx_t - rx_t : 0;
    /* +4 B FCS per packet: report line rate on the wire, like TRex. With
     * --esp-encap hw the port counts the plain frames the lcores send; the NIC
     * adds the ESP encapsulation after that, so add it here too. */
    const double tx_extra = 4.0 + (st_->cfg.esp_hw ? esp_hw_lengths(st_->cfg.frame_size).wire_content -
                                                      esp_hw_lengths(st_->cfg.frame_size).plain_content : 0);
    const double tx_gbps = window_s > 0 ? (txb_d + tx_extra * tx_d) * 8 / window_s / 1e9 : 0;
    const double rx_gbps = window_s > 0 ? (rxb_d + 4.0 * rx_d) * 8 / window_s / 1e9 : 0;
    const double avg_tx_pps = elapsed_s_ > 0 ? tx_t / elapsed_s_ : 0;
    const double avg_rx_pps = elapsed_s_ > 0 ? rx_t / elapsed_s_ : 0;

    KvTable t;
    t.add("TX total", fmt::format("{} pkts  {} bytes{}", group_u64(tx_t), group_u64(txb_t),
                                  st_->cfg.esp_hw ? " (plain, before the NIC's ESP encapsulation)" : ""));
    t.add("RX total", fmt::format("{} pkts  {} bytes", group_u64(rx_t), group_u64(rxb_t)));
    t.add("Drops (TX-RX)", fmt::format("{}  ({:.4f}%)", group_u64(drops), tx_t ? 100.0 * drops / tx_t : 0.0));
    t.add("TX pps", fmt::format("{}  (run avg {})", group_u64(static_cast<uint64_t>(rate(tx_d))),
                                group_u64(static_cast<uint64_t>(avg_tx_pps))));
    t.add("RX pps", fmt::format("{}  (run avg {})", group_u64(static_cast<uint64_t>(rate(rx_d))),
                                group_u64(static_cast<uint64_t>(avg_rx_pps))));
    t.add("TX Gbps (wire)", fmt::format("{:.3f}", tx_gbps));
    t.add("RX Gbps (wire)", fmt::format("{:.3f}", rx_gbps));
    t.print(fmt::format("Requester summary (window {:.3f}s, since start {:.1f}s)", window_s, elapsed_s_).c_str());

    csv_row("summary", "port0", "drops", drops, 0, tx_t ? 100.0 * drops / tx_t : 0.0);
    csv_row("summary", "port0", "tx_gbps_wire", 0, 0, tx_gbps);
    csv_row("summary", "port0", "rx_gbps_wire", 0, 0, rx_gbps);
}

bool StatsReporter::read_summary_xstats(std::vector<uint64_t> &vals) const
{
    vals.assign(2, 0);
    bool any = false;
    for (int k = 0; k < 2; k++) {
        if (sum_ids_[k] < 0)
            continue;
        uint64_t id = static_cast<uint64_t>(sum_ids_[k]);
        if (rte_eth_xstats_get_by_id(st_->port_id, &id, &vals[k], 1) == 1)
            any = true;
    }
    return any;
}

/* Responder headline: forwarding rate (pps and wire Gbps) per window and on
 * average since the measurement start, what the port was offered, and where the
 * packets that were not forwarded were lost. */
void StatsReporter::report_responder_summary(const struct rte_eth_stats &s, uint64_t window_tsc, double window_s)
{
    const struct rte_eth_stats &base = port_base_, &prev = port_prev_;
    auto rate = [&](uint64_t d) -> double {
        return window_tsc ? static_cast<double>(d) * hz_ / window_tsc : 0.0;
    };
    auto avg = [&](uint64_t t) -> double { return elapsed_s_ > 0 ? t / elapsed_s_ : 0.0; };
    /* +4 B FCS per packet: line rate on the wire, as in the requester summary. */
    auto gbps = [](uint64_t bytes, uint64_t pkts, double secs) -> double {
        return secs > 0 ? (bytes + 4.0 * pkts) * 8 / secs / 1e9 : 0.0;
    };
    const uint64_t rx_t = s.ipackets - base.ipackets, tx_t = s.opackets - base.opackets;
    const uint64_t rx_d = s.ipackets - prev.ipackets, tx_d = s.opackets - prev.opackets;
    const uint64_t rxb_t = s.ibytes - base.ibytes, txb_t = s.obytes - base.obytes;
    const uint64_t rxb_d = s.ibytes - prev.ibytes, txb_d = s.obytes - prev.obytes;
    const uint64_t miss_t = s.imissed - base.imissed, miss_d = s.imissed - prev.imissed;
    const uint64_t unfwd_t = rx_t > tx_t ? rx_t - tx_t : 0;

    KvTable t;
    t.add("RX pps", fmt::format("{}  (run avg {})", group_u64(static_cast<uint64_t>(rate(rx_d))),
                                group_u64(static_cast<uint64_t>(avg(rx_t)))));
    t.add("TX pps", fmt::format("{}  (run avg {})", group_u64(static_cast<uint64_t>(rate(tx_d))),
                                group_u64(static_cast<uint64_t>(avg(tx_t)))));
    t.add("RX Gbps (wire)", fmt::format("{:.3f}  (run avg {:.3f})", gbps(rxb_d, rx_d, window_s),
                                        gbps(rxb_t, rx_t, elapsed_s_)));
    t.add("TX Gbps (wire)", fmt::format("{:.3f}  (run avg {:.3f})", gbps(txb_d, tx_d, window_s),
                                        gbps(txb_t, tx_t, elapsed_s_)));

    std::vector<uint64_t> sv;
    const bool have_x = read_summary_xstats(sv);
    uint64_t phy_t = 0, phy_d = 0, disc_t = 0, disc_d = 0;
    if (have_x) {
        phy_t = sv[0] - sum_base_[0];
        phy_d = sv[0] - sum_prev_[0];
        disc_t = sv[1] - sum_base_[1];
        disc_d = sv[1] - sum_prev_[1];
        sum_prev_[0] = sv[0];
        sum_prev_[1] = sv[1];
    }
    if (have_x && sum_ids_[0] >= 0)
        t.add("Offered at port pps", fmt::format("{}  (rx_phy_packets)", group_u64(static_cast<uint64_t>(rate(phy_d)))));
    if (have_x && sum_ids_[1] >= 0)
        t.add("NIC discards", fmt::format("{}  [{} pps]  (rx_prio0_buf_discard_packets)", group_u64(disc_t),
                                          group_u64(static_cast<uint64_t>(rate(disc_d)))));
    t.add("RX missed", fmt::format("{}  [{} pps]  (RX queue out of buffers)", group_u64(miss_t),
                                   group_u64(static_cast<uint64_t>(rate(miss_d)))));
    t.add("Not forwarded (RX-TX)", fmt::format("{}  ({:.4f}%)", group_u64(unfwd_t), rx_t ? 100.0 * unfwd_t / rx_t : 0.0));
    t.print(fmt::format("Responder summary (window {:.3f}s, since start {:.1f}s)", window_s, elapsed_s_).c_str());

    csv_row("summary", "port0", "rx_pps", rx_t, rx_d, rate(rx_d));
    csv_row("summary", "port0", "tx_pps", tx_t, tx_d, rate(tx_d));
    csv_row("summary", "port0", "rx_gbps_wire", 0, 0, gbps(rxb_d, rx_d, window_s));
    csv_row("summary", "port0", "tx_gbps_wire", 0, 0, gbps(txb_d, tx_d, window_s));
    if (have_x && sum_ids_[1] >= 0)
        csv_row("summary", "port0", "nic_discards", disc_t, disc_d, rate(disc_d));
    if (have_x && sum_ids_[0] >= 0)
        csv_row("summary", "port0", "offered_pps", phy_t, phy_d, rate(phy_d));
}

void StatsReporter::report_port(const struct rte_eth_stats &s_in, uint64_t window_tsc, double window_s, bool is_final)
{
    (void)is_final;
    struct rte_eth_stats s = s_in;
    struct rte_eth_stats &base = port_base_, &prev = port_prev_;
    const bool reset = s.ipackets < base.ipackets || s.opackets < base.opackets ||
                       s.ipackets < prev.ipackets || s.opackets < prev.opackets;
    if (reset) {
        APP_LOG_WARN("port %u statistics went backwards; rebasing", st_->port_id);
        base = s;
        prev = s;
    }
    auto rate = [&](uint64_t d) -> uint64_t {
        return window_tsc ? static_cast<uint64_t>((static_cast<unsigned __int128>(d) * hz_) / window_tsc) : 0;
    };
    const uint64_t rx_d = s.ipackets - prev.ipackets, tx_d = s.opackets - prev.opackets;
    const uint64_t rxb_d = s.ibytes - prev.ibytes, txb_d = s.obytes - prev.obytes;
    const uint64_t rx_pps = rate(rx_d), tx_pps = rate(tx_d);

    KvTable t;
    t.add("RX pkts", fmt_counter(s.ipackets - base.ipackets, rx_d, rx_pps));
    t.add("RX bytes", fmt::format("{}  [{}]", fmt_total_delta(s.ibytes - base.ibytes, rxb_d), fmt_bandwidth(rxb_d, window_s)));
    t.add("RX errors", fmt_total_delta(s.ierrors - base.ierrors, s.ierrors - prev.ierrors));
    t.add("RX missed", fmt_total_delta(s.imissed - base.imissed, s.imissed - prev.imissed));
    t.add("RX nombuf", fmt_total_delta(s.rx_nombuf - base.rx_nombuf, s.rx_nombuf - prev.rx_nombuf));
    /* --rx-queues > 1: how RSS split the traffic over the queues. */
    std::vector<uint64_t> rxq(rxq_ids_.size());
    const bool have_rxq = !rxq_ids_.empty() &&
        rte_eth_xstats_get_by_id(st_->port_id, rxq_ids_.data(), rxq.data(),
                                 static_cast<unsigned>(rxq_ids_.size())) == static_cast<int>(rxq_ids_.size());
    if (have_rxq)
        for (std::size_t q = 0; q < rxq.size(); q++) {
            const uint64_t d = rxq[q] - rxq_prev_[q];
            t.add(fmt::format("  RX q{} pkts", q).c_str(), fmt_counter(rxq[q] - rxq_base_[q], d, rate(d)));
        }
    t.add("TX pkts", fmt_counter(s.opackets - base.opackets, tx_d, tx_pps));
    t.add("TX bytes", fmt::format("{}  [{}]", fmt_total_delta(s.obytes - base.obytes, txb_d), fmt_bandwidth(txb_d, window_s)));
    t.add("TX errors", fmt_total_delta(s.oerrors - base.oerrors, s.oerrors - prev.oerrors));
    t.print(fmt::format("Port {} (window {:.3f}s)", st_->port_id, window_s).c_str());

    const std::string id = fmt::format("port{}", st_->port_id);
    csv_row("port", id, "rx_packets", s.ipackets - base.ipackets, rx_d, static_cast<double>(rx_pps));
    csv_row("port", id, "rx_bytes", s.ibytes - base.ibytes, rxb_d, window_s > 0 ? rxb_d / window_s : 0);
    csv_row("port", id, "rx_errors", s.ierrors - base.ierrors, s.ierrors - prev.ierrors, 0);
    csv_row("port", id, "rx_missed", s.imissed - base.imissed, s.imissed - prev.imissed, 0);
    csv_row("port", id, "rx_nombuf", s.rx_nombuf - base.rx_nombuf, s.rx_nombuf - prev.rx_nombuf, 0);
    csv_row("port", id, "tx_packets", s.opackets - base.opackets, tx_d, static_cast<double>(tx_pps));
    csv_row("port", id, "tx_bytes", s.obytes - base.obytes, txb_d, window_s > 0 ? txb_d / window_s : 0);
    csv_row("port", id, "tx_errors", s.oerrors - base.oerrors, s.oerrors - prev.oerrors, 0);
    if (have_rxq) {
        for (std::size_t q = 0; q < rxq.size(); q++)
            csv_row("port", fmt::format("{}q{}", id, q), "rx_packets", rxq[q] - rxq_base_[q], rxq[q] - rxq_prev_[q],
                    static_cast<double>(rate(rxq[q] - rxq_prev_[q])));
        rxq_prev_ = rxq;
    }
    prev = s;
}

static bool xstat_interesting(const std::string &n)
{
    static const char *keys[] = {"tx_", "rx_", "phy", "discard", "drop", "missed", "nombuf", "mu_"};
    for (const char *k : keys)
        if (n.find(k) != std::string::npos)
            return true;
    return false;
}

void StatsReporter::report_xstats(uint64_t window_tsc, double window_s, bool is_final)
{
    (void)window_s;
    if (xs_ids_.empty())
        return;
    const XstatsMode mode = st_->cfg.xstats;
    if (mode == XstatsMode::Final && !is_final)
        return;
    std::vector<uint64_t> vals(xs_ids_.size());
    if (rte_eth_xstats_get_by_id(st_->port_id, xs_ids_.data(), vals.data(),
                                 static_cast<unsigned>(xs_ids_.size())) != static_cast<int>(xs_ids_.size()))
        return;
    KvTable t;
    const std::string id = fmt::format("port{}", st_->port_id);
    for (std::size_t i = 0; i < vals.size(); i++) {
        const uint64_t total = vals[i] - xs_base_[i];
        const uint64_t delta = vals[i] - xs_prev_[i];
        xs_prev_[i] = vals[i];
        if (total == 0 && delta == 0)
            continue;
        if (mode == XstatsMode::Filtered && !xstat_interesting(xs_names_[i]))
            continue;
        const uint64_t rate = window_tsc ? static_cast<uint64_t>((static_cast<unsigned __int128>(delta) * hz_) / window_tsc) : 0;
        t.add(xs_names_[i].c_str(), fmt_counter(total, delta, rate));
        csv_row("xstat", id, xs_names_[i].c_str(), total, delta, static_cast<double>(rate));
    }
    t.print(fmt::format("Port {} xstats ({}, non-zero)", st_->port_id, xstats_mode_name(mode)).c_str());
}

void StatsReporter::report_cores(uint64_t window_tsc, double window_s, bool is_final)
{
    (void)is_final;
    const unsigned nw = st_->nb_workers;
    std::vector<CoreSnapshot> cur(nw), tot(nw), del(nw);
    for (unsigned i = 0; i < nw; i++) {
        cur[i] = snapshot(st_->workers[i]);
        const CoreSnapshot &b = core_base_[i], &p = core_prev_[i];
#define DIFF(f) tot[i].f = cur[i].f - b.f; del[i].f = cur[i].f - p.f
        DIFF(rx_pkts); DIFF(tx_pkts); DIFF(tx_drops); DIFF(rx_bursts); DIFF(rx_full_bursts);
        DIFF(non_ipv4); DIFF(work_cycles); DIFF(cycles_used); DIFF(cycles_wasted);
        DIFF(req_sent); DIFF(resp_matched); DIFF(resp_unmatched); DIFF(req_lost); DIFF(tx_batch_capped);
        DIFF(sn_reorder); DIFF(sn_gap_pkts); DIFF(spi_foreign);
        /* A maximum, not a counter: shown as is. */
        tot[i].sn_max_back = cur[i].sn_max_back;
        tot[i].flow_max_back = cur[i].flow_max_back;
        tot[i].heavy_max_back = cur[i].heavy_max_back;
        DIFF(doorbells);
        DIFF(dealt); DIFF(collected); DIFF(rx_held); DIFF(stalls); DIFF(ring_retries); DIFF(self_pkts);
        DIFF(shq_posted); DIFF(shq_sends); DIFF(shq_busy); DIFF(shq_wait); DIFF(shq_full);
        DIFF(app_drops); DIFF(tx_skips); DIFF(skip_fail);
        DIFF(sn_gap_slots); DIFF(sn_late); DIFF(sn_foreign); DIFF(sn_rebase); DIFF(sn_skip_short); DIFF(test_rx_lost); DIFF(test_stalls);
        DIFF(sn_guard); DIFF(sn_guard_slots); DIFF(sn_idle_pad);
        DIFF(sn_other_sa); DIFF(sn_shared); DIFF(sn_align_pad); DIFF(sn_drain_pad);
        DIFF(esp_stripped); DIFF(esp_strip_bad); DIFF(el_rss_rx);
        DIFF(sn_mac_checked); DIFF(sn_mac_ok0); DIFF(sn_mac_ok1); DIFF(sn_mac_ok2); DIFF(sn_mac_ok3); DIFF(sn_mac_spi_ok);
        DIFF(sn_meta_none); DIFF(sn_meta_ok); DIFF(sn_meta_swapped); DIFF(sn_meta_bad);
        tot[i].el_lanes = cur[i].el_lanes; /* a gauge: shown as it is */
        DIFF(flow_reorders); DIFF(flow_reorders3); DIFF(flow_gaps);
        for (unsigned k = 0; k < RTT_L2_N; k++) {
            DIFF(rtt_l2[k]);
        }
        DIFF(heavy_resp); DIFF(heavy_reorders); DIFF(heavy_gaps);
        DIFF(nf_pkts); DIFF(nf_miss); DIFF(nf_cycles); DIFF(rx_sn_reorder); DIFF(rx_sn_checked); DIFF(rx_steer_miss);
        DIFF(sw_claims); DIFF(sw_claims_short); DIFF(sw_refused); DIFF(sw_nops); DIFF(sw_db_rings); DIFF(sw_db_busy);
        DIFF(sw_comp_calls); DIFF(sw_comp_busy); DIFF(sw_freed);
#undef DIFF
        core_prev_[i] = cur[i];
    }
    auto rate = [&](uint64_t d) -> uint64_t {
        return window_tsc ? static_cast<uint64_t>((static_cast<unsigned __int128>(d) * hz_) / window_tsc) : 0;
    };

    CoreTable t;
    for (unsigned i = 0; i < nw; i++)
        t.add_column(fmt::format("Core {}", st_->workers[i].lcore_id));
    auto row = [&](const char *label, std::function<std::string(unsigned)> fn) {
        std::vector<std::string> cells;
        for (unsigned i = 0; i < nw; i++)
            cells.push_back(fn(i));
        t.add_row(label, cells);
    };
    /* --masters: a master's RX/TX rows are the NIC's, a worker's are the
     * packets it took from and handed back to its master. */
    const bool dist = st_->cfg.dist(), split = st_->cfg.dist_split();
    auto drole = [&](unsigned i) { return st_->workers[i].dist_role; };
    auto is_master = [&](unsigned i) { return drole(i) == DistRole::Master || drole(i) == DistRole::TxMaster; };
    /* --tx-masters: a master's collected count is its TX master's. */
    auto pair_collected = [&](unsigned i) -> uint64_t {
        if (!split)
            return cur[i].collected;
        for (unsigned j = 0; j < nw; j++)
            if (drole(j) == DistRole::TxMaster && st_->workers[j].master_idx == st_->workers[i].master_idx)
                return cur[j].collected;
        return 0;
    };
    if (dist)
        row("Role", [&](unsigned i) {
            switch (drole(i)) {
            case DistRole::Master: return std::string(split ? "rx master" : "master");
            case DistRole::TxMaster: return std::string("tx master");
            default: return std::string("worker");
            }
        });
    /* --musq-groups: the shared ring (group) each core posts to and its lane. */
    const bool shq = st_->cfg.shq(), shq_lock = st_->cfg.shq_sync == ShqSync::Lock;
    if (shq)
        row("Shared txq", [&](unsigned i) {
            return fmt::format("q{} lane{}", st_->workers[i].txbuf[0].queue_id, st_->workers[i].lane_in_group);
        });
    else if (st_->cfg.musq_groups > 1 || st_->cfg.plain_lcores != 0)
        row("Group", [&](unsigned i) {
            if (st_->workers[i].plain)
                return std::string("plain");
            return fmt::format("g{} lane{}", st_->workers[i].musq_group, st_->workers[i].lane_in_group);
        });
    row("RX pps", [&](unsigned i) { return group_u64(rate(del[i].rx_pkts)); });
    row("TX pps", [&](unsigned i) { return group_u64(rate(del[i].tx_pkts)); });
    row("RX pkts", [&](unsigned i) { return group_u64(tot[i].rx_pkts); });
    row("  RX pkts (+win)", [&](unsigned i) { return group_u64(del[i].rx_pkts); });
    row("TX pkts", [&](unsigned i) { return group_u64(tot[i].tx_pkts); });
    row("  TX pkts (+win)", [&](unsigned i) { return group_u64(del[i].tx_pkts); });
    row("TX drops", [&](unsigned i) { return fmt_total_delta(tot[i].tx_drops, del[i].tx_drops); });
    if (dist) {
        /* Masters only: the hand-offs and the two ways a master waits (README,
         * "Software distributor"); workers show "-". */
        auto mrow = [&](const char *label, std::function<std::string(unsigned)> fn) {
            row(label, [&](unsigned i) { return is_master(i) ? fn(i) : std::string("-"); });
        };
        mrow("Dealt pps", [&](unsigned i) { return group_u64(rate(del[i].dealt)); });
        mrow("Dealt", [&](unsigned i) { return fmt_total_delta(tot[i].dealt, del[i].dealt); });
        mrow("Collected", [&](unsigned i) { return fmt_total_delta(tot[i].collected, del[i].collected); });
        mrow("In flight now", [&](unsigned i) { /* dealt to the workers and kept for itself, not yet sent */
            return drole(i) == DistRole::TxMaster ? std::string("-")
                                                  : group_u64(cur[i].dealt + cur[i].self_pkts - pair_collected(i));
        });
        mrow("RX held passes", [&](unsigned i) { return fmt_total_delta(tot[i].rx_held, del[i].rx_held); });
        mrow("Collect stalls", [&](unsigned i) { return fmt_total_delta(tot[i].stalls, del[i].stalls); });
        if (st_->cfg.dist_self)
            mrow("Self-processed", [&](unsigned i) { return fmt_total_delta(tot[i].self_pkts, del[i].self_pkts); });
        row("Ring retries", [&](unsigned i) { return fmt_total_delta(tot[i].ring_retries, del[i].ring_retries); });
    }
    if (shq) {
        /* --shared-txq: a core's TX rows are what it sent on the shared
         * queue for everyone; Posted is what it put in (README, "Shared TX
         * queue in software"). */
        row("Posted pps", [&](unsigned i) { return group_u64(rate(del[i].shq_posted)); });
        row("Posted", [&](unsigned i) { return fmt_total_delta(tot[i].shq_posted, del[i].shq_posted); });
        row("Shared sends", [&](unsigned i) { return fmt_total_delta(tot[i].shq_sends, del[i].shq_sends); });
        row("Pkts/send", [&](unsigned i) {
            return del[i].shq_sends ? fmt::format("{:.1f}", static_cast<double>(del[i].tx_pkts + del[i].tx_drops) / del[i].shq_sends)
                                    : std::string("-");
        });
        row(shq_lock ? "Lock waits" : "Flush busy", [&](unsigned i) { return fmt_total_delta(tot[i].shq_busy, del[i].shq_busy); });
        row(shq_lock ? "Lock spins" : "Head held", [&](unsigned i) { return fmt_total_delta(tot[i].shq_wait, del[i].shq_wait); });
        if (!shq_lock) {
            row("Ring full waits", [&](unsigned i) { return fmt_total_delta(tot[i].shq_full, del[i].shq_full); });
            row("In flight now", [&](unsigned i) { /* claimed and not yet sent, on the queue's first lcore */
                const WorkerCtx &w = st_->workers[i];
                return w.lane_in_group == 0 && w.shq ? group_u64(shq_in_flight(w.shq)) : std::string("-");
            });
        }
    }
    const bool any_sw = std::any_of(cur.begin(), cur.end(), [](const CoreSnapshot &c) { return c.have_sw; });
    if (any_sw) {
        /* --sw-sq: this queue's part in the PMD's software-shared SQ (README,
         * "Software-shared SQ in the PMD"); the SQ's state on its lane 0. */
        auto srow = [&](const char *label, std::function<std::string(unsigned)> fn) {
            row(label, [&](unsigned i) { return cur[i].have_sw ? fn(i) : std::string("-"); });
        };
        srow("SQ claims", [&](unsigned i) { return fmt_total_delta(tot[i].sw_claims, del[i].sw_claims); });
        srow("SQ claims short", [&](unsigned i) { return fmt_total_delta(tot[i].sw_claims_short, del[i].sw_claims_short); });
        srow("SQ claims refused", [&](unsigned i) { return fmt_total_delta(tot[i].sw_refused, del[i].sw_refused); });
        srow("SQ NOP slots", [&](unsigned i) { return fmt_total_delta(tot[i].sw_nops, del[i].sw_nops); });
        srow("SQ doorbells rung", [&](unsigned i) { return fmt_total_delta(tot[i].sw_db_rings, del[i].sw_db_rings); });
        srow("SQ doorbell busy", [&](unsigned i) { return fmt_total_delta(tot[i].sw_db_busy, del[i].sw_db_busy); });
        srow("SQ comp passes", [&](unsigned i) { return fmt_total_delta(tot[i].sw_comp_calls, del[i].sw_comp_calls); });
        srow("SQ comp busy", [&](unsigned i) { return fmt_total_delta(tot[i].sw_comp_busy, del[i].sw_comp_busy); });
        srow("SQ slots freed", [&](unsigned i) { return fmt_total_delta(tot[i].sw_freed, del[i].sw_freed); });
        auto lane0 = [&](unsigned i) { return cur[i].have_sw && st_->workers[i].lane_in_group == 0; };
        row("SQ in flight now", [&](unsigned i) { /* claimed, not yet completed: announced + unannounced
                                                   * (stride placement claims nothing: announced only) */
            if (!lane0(i))
                return std::string("-");
            if (cur[i].sw_stride)
                return fmt::format("{} announced", group_u64(cur[i].sw_head - cur[i].sw_comp_head));
            return fmt::format("{} (+{} unannounced)", group_u64(cur[i].sw_tail - cur[i].sw_comp_head),
                               group_u64(cur[i].sw_tail - cur[i].sw_head));
        });
        row("SQ foreign CQEs", [&](unsigned i) { return lane0(i) ? group_u64(cur[i].sw_foreign) : std::string("-"); });
        row("SQ error", [&](unsigned i) { return lane0(i) ? std::string(cur[i].sw_error ? "YES" : "no") : std::string("-"); });
    }
    const bool any_doorbells = std::any_of(cur.begin(), cur.end(), [](const CoreSnapshot &c) { return c.have_doorbells; });
    if (any_doorbells) {
        /* What the PMD wrote to the doorbell register for this core's TX
         * queues. At one packet per WQE, packets per doorbell is WQEs per
         * doorbell. */
        row("TX doorbells/s", [&](unsigned i) { return group_u64(rate(del[i].doorbells)); });
        row("TX pkts/doorbell", [&](unsigned i) {
            return del[i].doorbells ? fmt::format("{:.1f}", static_cast<double>(del[i].tx_pkts) / del[i].doorbells)
                                    : std::string("-");
        });
    }
    const bool requester = st_->cfg.role == Role::Requester;
    if (requester) {
        row("Req sent", [&](unsigned i) { return fmt_total_delta(tot[i].req_sent, del[i].req_sent); });
        row("Resp matched", [&](unsigned i) { return fmt_total_delta(tot[i].resp_matched, del[i].resp_matched); });
        row("Resp unmatched", [&](unsigned i) { return fmt_total_delta(tot[i].resp_unmatched, del[i].resp_unmatched); });
        row("Req lost", [&](unsigned i) { return fmt_total_delta(tot[i].req_lost, del[i].req_lost); });
        row("Batches capped", [&](unsigned i) { return fmt_total_delta(tot[i].tx_batch_capped, del[i].tx_batch_capped); });
        row("Non-response RX", [&](unsigned i) { return fmt_total_delta(tot[i].non_ipv4, del[i].non_ipv4); });
        /* this interval's RTT: the power-of-two bucket that holds the 50th / 99th percentile and the highest
         * bucket with a response, each shown as the bucket's upper bound in us */
        row("RTT win <us p50/p99/max", [&](unsigned i) {
            uint64_t n = 0;
            for (unsigned k = 0; k < RTT_L2_N; k++)
                n += del[i].rtt_l2[k];
            if (n == 0)
                return std::string("-");
            auto bound = [](unsigned k) {
                return k + 1 == RTT_L2_N ? std::string("inf") : fmt::format("{}", 1ULL << k);
            };
            std::string out;
            uint64_t acc = 0;
            unsigned top = 0;
            bool p50 = false, p99 = false;
            for (unsigned k = 0; k < RTT_L2_N; k++) {
                acc += del[i].rtt_l2[k];
                if (del[i].rtt_l2[k])
                    top = k;
                if (!p50 && acc * 2 >= n) {
                    out += bound(k);
                    p50 = true;
                }
                if (!p99 && acc * 100 >= n * 99) {
                    out += "/" + bound(k);
                    p99 = true;
                }
            }
            return out + "/" + bound(top);
        });
        if (st_->cfg.traffic == TrafficKind::Esp && st_->cfg.esp_sn_check) {
            /* The order proof: each lcore's ESP responses must come back with
             * increasing sequence numbers (requester.cpp check_esp_sn). */
            row("ESP SN reorders", [&](unsigned i) { return fmt_total_delta(tot[i].sn_reorder, del[i].sn_reorder); });
            row("ESP SN max back", [&](unsigned i) { return group_u64(tot[i].sn_max_back); });
            row("ESP SN gap pkts", [&](unsigned i) { return fmt_total_delta(tot[i].sn_gap_pkts, del[i].sn_gap_pkts); });
            row("ESP foreign SPI", [&](unsigned i) { return fmt_total_delta(tot[i].spi_foreign, del[i].spi_foreign); });
        }
    } else {
        row("Non-IPv4 pkts", [&](unsigned i) { return fmt_total_delta(tot[i].non_ipv4, del[i].non_ipv4); });
    }
    row("CPU busy %", [&](unsigned i) {
        const uint64_t all = del[i].cycles_used + del[i].cycles_wasted;
        return all ? fmt::format("{:.1f}%", 100.0 * del[i].cycles_used / all) : std::string("-");
    });
    row("CPU idle %", [&](unsigned i) {
        const uint64_t all = del[i].cycles_used + del[i].cycles_wasted;
        return all ? fmt::format("{:.1f}%", 100.0 * del[i].cycles_wasted / all) : std::string("-");
    });
    row("Cycles/pkt", [&](unsigned i) {
        const uint64_t n = requester ? del[i].rx_pkts + del[i].tx_pkts : del[i].rx_pkts;
        return n ? group_u64(del[i].cycles_used / n) : std::string("-");
    });
    if (!requester)
        row("Work us/pkt", [&](unsigned i) {
            const uint64_t n = del[i].rx_pkts;
            return n && hz_ ? fmt::format("{:.2f}", 1e6 * del[i].work_cycles / n / hz_) : std::string("-");
        });
    const bool nf = !requester && st_->cfg.nf != NfKind::None;
    if (nf) {
        /* The NF's own time per packet it processed (one TSC pair per burst). */
        row("NF ns/pkt", [&](unsigned i) {
            const uint64_t n = del[i].nf_pkts;
            return n && hz_ ? fmt::format("{:.1f}", 1e9 * del[i].nf_cycles / n / hz_) : std::string("-");
        });
        row("NF misses", [&](unsigned i) { return fmt_total_delta(tot[i].nf_miss, del[i].nf_miss); });
    }
    if (requester && st_->cfg.req_flow_order()) {
        /* per flow (an lcore's source port), from the request ids of the matched responses */
        row("Flow reorders", [&](unsigned i) { return fmt_total_delta(tot[i].flow_reorders, del[i].flow_reorders); });
        row("Flow reorders >= 3", [&](unsigned i) { return fmt_total_delta(tot[i].flow_reorders3, del[i].flow_reorders3); });
        row("Flow max back", [&](unsigned i) { return group_u64(tot[i].flow_max_back); });
        row("Flow gap pkts", [&](unsigned i) { return fmt_total_delta(tot[i].flow_gaps, del[i].flow_gaps); });
    }
    if (requester && !st_->cfg.tx_trace.empty()) {
        row("Flow reorders", [&](unsigned i) { return fmt_total_delta(tot[i].flow_reorders, del[i].flow_reorders); });
        row("Flow reorders >= 3", [&](unsigned i) { return fmt_total_delta(tot[i].flow_reorders3, del[i].flow_reorders3); });
        row("Flow max back", [&](unsigned i) { return group_u64(tot[i].flow_max_back); });
        row("Flow gap pkts", [&](unsigned i) { return fmt_total_delta(tot[i].flow_gaps, del[i].flow_gaps); });
        /* the trace's heavy flows (make_mix.py's elephants): 0 without them */
        row("Heavy responses", [&](unsigned i) { return fmt_total_delta(tot[i].heavy_resp, del[i].heavy_resp); });
        row("Heavy reorders", [&](unsigned i) { return fmt_total_delta(tot[i].heavy_reorders, del[i].heavy_reorders); });
        row("Heavy max back", [&](unsigned i) { return group_u64(tot[i].heavy_max_back); });
        row("Heavy gap pkts", [&](unsigned i) { return fmt_total_delta(tot[i].heavy_gaps, del[i].heavy_gaps); });
    }
    if (!requester && (st_->cfg.app_drops_on() || st_->cfg.sn_any())) {
        if (st_->cfg.app_drops_on())
            row("App drops", [&](unsigned i) { return fmt_total_delta(tot[i].app_drops, del[i].app_drops); });
        row("Slots skipped", [&](unsigned i) { return fmt_total_delta(tot[i].tx_skips, del[i].tx_skips); });
        row("Drops not skipped", [&](unsigned i) { return fmt_total_delta(tot[i].skip_fail, del[i].skip_fail); });
    }
    if (!requester && st_->cfg.elastic)
        row("Lanes owned", [&](unsigned i) { return group_u64(tot[i].el_lanes); });
    if (!requester && st_->cfg.el_rss)
        row("RX on own queue", [&](unsigned i) { return fmt_total_delta(tot[i].el_rss_rx, del[i].el_rss_rx); });
    if (!requester && st_->cfg.sn_mac && !st_->cfg.esp_decap) {
        row("SN in MAC checked", [&](unsigned i) { return fmt_total_delta(tot[i].sn_mac_checked, del[i].sn_mac_checked); });
        row("SN in MAC layout 0", [&](unsigned i) { return fmt_total_delta(tot[i].sn_mac_ok0, del[i].sn_mac_ok0); });
        row("SN in MAC layout 1", [&](unsigned i) { return fmt_total_delta(tot[i].sn_mac_ok1, del[i].sn_mac_ok1); });
        row("SN in MAC layout 2", [&](unsigned i) { return fmt_total_delta(tot[i].sn_mac_ok2, del[i].sn_mac_ok2); });
        row("SN in MAC layout 3", [&](unsigned i) { return fmt_total_delta(tot[i].sn_mac_ok3, del[i].sn_mac_ok3); });
        row("SPI bits in MAC ok", [&](unsigned i) { return fmt_total_delta(tot[i].sn_mac_spi_ok, del[i].sn_mac_spi_ok); });
    }
    if (!requester && st_->cfg.esp_strip) {
        row("ESP stripped", [&](unsigned i) { return fmt_total_delta(tot[i].esp_stripped, del[i].esp_stripped); });
        row("ESP strip bad", [&](unsigned i) { return fmt_total_delta(tot[i].esp_strip_bad, del[i].esp_strip_bad); });
    }
    if (!requester && st_->cfg.sn_any()) {
        row("SN gap slots", [&](unsigned i) { return fmt_total_delta(tot[i].sn_gap_slots, del[i].sn_gap_slots); });
        row("SN late dropped", [&](unsigned i) { return fmt_total_delta(tot[i].sn_late, del[i].sn_late); });
        row("SN foreign dropped", [&](unsigned i) { return fmt_total_delta(tot[i].sn_foreign, del[i].sn_foreign); });
        row("SN rebases", [&](unsigned i) { return fmt_total_delta(tot[i].sn_rebase, del[i].sn_rebase); });
        row("SN skip short", [&](unsigned i) { return fmt_total_delta(tot[i].sn_skip_short, del[i].sn_skip_short); });
        if (st_->cfg.sn_guard_ms != 0 || st_->cfg.sn_pmd) { /* pmd: the rounds of the PMD's own guard */
            row("SN guard trips", [&](unsigned i) { return fmt_total_delta(tot[i].sn_guard, del[i].sn_guard); });
            row("SN guard slots", [&](unsigned i) { return fmt_total_delta(tot[i].sn_guard_slots, del[i].sn_guard_slots); });
        }
        if (st_->cfg.sn_idle_pad_us != 0)
            row("SN idle pad slots", [&](unsigned i) { return fmt_total_delta(tot[i].sn_idle_pad, del[i].sn_idle_pad); });
        if (st_->cfg.sn_pmd) /* the empty slots the PMD's rounds posted up to their common row */
            row("SN align pad slots", [&](unsigned i) { return fmt_total_delta(tot[i].sn_align_pad, del[i].sn_align_pad); });
        if (st_->cfg.elastic) {
            row("SN other-SA packets", [&](unsigned i) { return fmt_total_delta(tot[i].sn_other_sa, del[i].sn_other_sa); });
            row("SN shared-ring trips", [&](unsigned i) { return fmt_total_delta(tot[i].sn_shared, del[i].sn_shared); });
            row("SN align pad slots", [&](unsigned i) { return fmt_total_delta(tot[i].sn_align_pad, del[i].sn_align_pad); });
            row("SN drain pad slots", [&](unsigned i) { return fmt_total_delta(tot[i].sn_drain_pad, del[i].sn_drain_pad); });
        }
        if (st_->cfg.sn_meta || st_->cfg.sn_mark) {
            row("SN meta missing", [&](unsigned i) { return fmt_total_delta(tot[i].sn_meta_none, del[i].sn_meta_none); });
            row("SN meta ok", [&](unsigned i) { return fmt_total_delta(tot[i].sn_meta_ok, del[i].sn_meta_ok); });
            row("SN meta swapped", [&](unsigned i) { return fmt_total_delta(tot[i].sn_meta_swapped, del[i].sn_meta_swapped); });
            row("SN meta bad", [&](unsigned i) { return fmt_total_delta(tot[i].sn_meta_bad, del[i].sn_meta_bad); });
        }
    }
    if (!requester && st_->cfg.test_rx_loss != AppConfig::RxLoss::Off)
        row("Test RX lost", [&](unsigned i) { return fmt_total_delta(tot[i].test_rx_lost, del[i].test_rx_lost); });
    if (!requester && st_->cfg.test_stall_us != 0)
        row("Test stalls", [&](unsigned i) { return fmt_total_delta(tot[i].test_stalls, del[i].test_stalls); });
    if (!requester && st_->cfg.rx_sn_check) {
        row("RX SN checked", [&](unsigned i) { return fmt_total_delta(tot[i].rx_sn_checked, del[i].rx_sn_checked); });
        row("RX SN reorders", [&](unsigned i) { return fmt_total_delta(tot[i].rx_sn_reorder, del[i].rx_sn_reorder); });
        row("RX wrong lane", [&](unsigned i) { return fmt_total_delta(tot[i].rx_steer_miss, del[i].rx_steer_miss); });
    }
    row("Avg RX burst", [&](unsigned i) {
        return del[i].rx_bursts ? fmt::format("{:.1f}", static_cast<double>(del[i].rx_pkts) / del[i].rx_bursts)
                                : std::string("-");
    });
    row("Full RX bursts", [&](unsigned i) { return fmt_total_delta(tot[i].rx_full_bursts, del[i].rx_full_bursts); });
    printf("\n=== Per-core (window %.3fs) ===\n", window_s);
    t.print();

    for (unsigned i = 0; i < nw; i++) {
        const std::string id = fmt::format("lcore{}", st_->workers[i].lcore_id);
        const uint64_t all = del[i].cycles_used + del[i].cycles_wasted;
        csv_row("core", id, "rx_packets", tot[i].rx_pkts, del[i].rx_pkts, static_cast<double>(rate(del[i].rx_pkts)));
        csv_row("core", id, "tx_packets", tot[i].tx_pkts, del[i].tx_pkts, static_cast<double>(rate(del[i].tx_pkts)));
        csv_row("core", id, "tx_drops", tot[i].tx_drops, del[i].tx_drops, 0);
        if (cur[i].have_doorbells)
            csv_row("core", id, "tx_doorbells", tot[i].doorbells, del[i].doorbells, static_cast<double>(rate(del[i].doorbells)));
        csv_row("core", id, "non_ipv4", tot[i].non_ipv4, del[i].non_ipv4, 0);
        csv_row("core", id, "rx_bursts", tot[i].rx_bursts, del[i].rx_bursts, 0);
        csv_row("core", id, "rx_full_bursts", tot[i].rx_full_bursts, del[i].rx_full_bursts, 0);
        csv_row("core", id, "cycles_used", tot[i].cycles_used, del[i].cycles_used, 0);
        csv_row("core", id, "cycles_wasted", tot[i].cycles_wasted, del[i].cycles_wasted, 0);
        csv_row("core", id, "work_cycles", tot[i].work_cycles, del[i].work_cycles, 0);
        if (st_->cfg.rx_sn_check) {
            csv_row("core", id, "rx_sn_checked", tot[i].rx_sn_checked, del[i].rx_sn_checked, 0);
            csv_row("core", id, "rx_sn_reorder", tot[i].rx_sn_reorder, del[i].rx_sn_reorder, 0);
            csv_row("core", id, "rx_steer_miss", tot[i].rx_steer_miss, del[i].rx_steer_miss, 0);
        }
        if (st_->cfg.app_drops_on() || st_->cfg.sn_any()) {
            csv_row("core", id, "app_drops", tot[i].app_drops, del[i].app_drops, 0);
            csv_row("core", id, "tx_skips", tot[i].tx_skips, del[i].tx_skips, 0);
            csv_row("core", id, "skip_fail", tot[i].skip_fail, del[i].skip_fail, 0);
        }
        if (st_->cfg.elastic)
            csv_row("core", id, "lanes_owned", tot[i].el_lanes, 0, 0);
        if (st_->cfg.el_rss)
            csv_row("core", id, "el_rss_rx", tot[i].el_rss_rx, del[i].el_rss_rx, 0);
        if (st_->cfg.sn_mac && !st_->cfg.esp_decap) {
            csv_row("core", id, "sn_mac_checked", tot[i].sn_mac_checked, del[i].sn_mac_checked, 0);
            csv_row("core", id, "sn_mac_ok0", tot[i].sn_mac_ok0, del[i].sn_mac_ok0, 0);
            csv_row("core", id, "sn_mac_ok1", tot[i].sn_mac_ok1, del[i].sn_mac_ok1, 0);
            csv_row("core", id, "sn_mac_ok2", tot[i].sn_mac_ok2, del[i].sn_mac_ok2, 0);
            csv_row("core", id, "sn_mac_ok3", tot[i].sn_mac_ok3, del[i].sn_mac_ok3, 0);
            csv_row("core", id, "sn_mac_spi_ok", tot[i].sn_mac_spi_ok, del[i].sn_mac_spi_ok, 0);
        }
        if (st_->cfg.esp_strip) {
            csv_row("core", id, "esp_stripped", tot[i].esp_stripped, del[i].esp_stripped, 0);
            csv_row("core", id, "esp_strip_bad", tot[i].esp_strip_bad, del[i].esp_strip_bad, 0);
        }
        if (st_->cfg.sn_any()) {
            csv_row("core", id, "sn_gap_slots", tot[i].sn_gap_slots, del[i].sn_gap_slots, 0);
            csv_row("core", id, "sn_late", tot[i].sn_late, del[i].sn_late, 0);
            csv_row("core", id, "sn_foreign", tot[i].sn_foreign, del[i].sn_foreign, 0);
            csv_row("core", id, "sn_rebase", tot[i].sn_rebase, del[i].sn_rebase, 0);
            csv_row("core", id, "sn_skip_short", tot[i].sn_skip_short, del[i].sn_skip_short, 0);
            if (st_->cfg.sn_guard_ms != 0 || st_->cfg.sn_pmd) {
                csv_row("core", id, "sn_guard", tot[i].sn_guard, del[i].sn_guard, 0);
                csv_row("core", id, "sn_guard_slots", tot[i].sn_guard_slots, del[i].sn_guard_slots, 0);
            }
            if (st_->cfg.sn_idle_pad_us != 0)
                csv_row("core", id, "sn_idle_pad", tot[i].sn_idle_pad, del[i].sn_idle_pad, 0);
            if (st_->cfg.sn_pmd)
                csv_row("core", id, "sn_align_pad", tot[i].sn_align_pad, del[i].sn_align_pad, 0);
            if (st_->cfg.elastic) {
                csv_row("core", id, "sn_other_sa", tot[i].sn_other_sa, del[i].sn_other_sa, 0);
                csv_row("core", id, "sn_shared", tot[i].sn_shared, del[i].sn_shared, 0);
                csv_row("core", id, "sn_align_pad", tot[i].sn_align_pad, del[i].sn_align_pad, 0);
                csv_row("core", id, "sn_drain_pad", tot[i].sn_drain_pad, del[i].sn_drain_pad, 0);
            }
            if (st_->cfg.sn_meta || st_->cfg.sn_mark) {
                csv_row("core", id, "sn_meta_none", tot[i].sn_meta_none, del[i].sn_meta_none, 0);
                csv_row("core", id, "sn_meta_ok", tot[i].sn_meta_ok, del[i].sn_meta_ok, 0);
                csv_row("core", id, "sn_meta_swapped", tot[i].sn_meta_swapped, del[i].sn_meta_swapped, 0);
                csv_row("core", id, "sn_meta_bad", tot[i].sn_meta_bad, del[i].sn_meta_bad, 0);
            }
        }
        if (st_->cfg.test_rx_loss != AppConfig::RxLoss::Off)
            csv_row("core", id, "test_rx_lost", tot[i].test_rx_lost, del[i].test_rx_lost, 0);
        if (st_->cfg.test_stall_us != 0)
            csv_row("core", id, "test_stalls", tot[i].test_stalls, del[i].test_stalls, 0);
        if (nf) {
            csv_row("core", id, "nf_pkts", tot[i].nf_pkts, del[i].nf_pkts, 0);
            csv_row("core", id, "nf_miss", tot[i].nf_miss, del[i].nf_miss, 0);
            csv_row("core", id, "nf_cycles", tot[i].nf_cycles, del[i].nf_cycles, 0);
        }
        csv_row("core", id, "cpu_busy_pct", 0, 0, all ? 100.0 * del[i].cycles_used / all : 0.0);
        if (dist) {
            csv_row("core", id, "dealt", tot[i].dealt, del[i].dealt, static_cast<double>(rate(del[i].dealt)));
            csv_row("core", id, "collected", tot[i].collected, del[i].collected, static_cast<double>(rate(del[i].collected)));
            csv_row("core", id, "rx_held", tot[i].rx_held, del[i].rx_held, 0);
            csv_row("core", id, "stalls", tot[i].stalls, del[i].stalls, 0);
            csv_row("core", id, "self_pkts", tot[i].self_pkts, del[i].self_pkts, static_cast<double>(rate(del[i].self_pkts)));
            csv_row("core", id, "ring_retries", tot[i].ring_retries, del[i].ring_retries, 0);
        }
        if (cur[i].have_sw) {
            csv_row("core", id, "sw_claims", tot[i].sw_claims, del[i].sw_claims, 0);
            csv_row("core", id, "sw_claims_short", tot[i].sw_claims_short, del[i].sw_claims_short, 0);
            csv_row("core", id, "sw_refused", tot[i].sw_refused, del[i].sw_refused, 0);
            csv_row("core", id, "sw_nops", tot[i].sw_nops, del[i].sw_nops, 0);
            csv_row("core", id, "sw_db_rings", tot[i].sw_db_rings, del[i].sw_db_rings, static_cast<double>(rate(del[i].sw_db_rings)));
            csv_row("core", id, "sw_db_busy", tot[i].sw_db_busy, del[i].sw_db_busy, 0);
            csv_row("core", id, "sw_comp_calls", tot[i].sw_comp_calls, del[i].sw_comp_calls, 0);
            csv_row("core", id, "sw_comp_busy", tot[i].sw_comp_busy, del[i].sw_comp_busy, 0);
            csv_row("core", id, "sw_freed", tot[i].sw_freed, del[i].sw_freed, 0);
        }
        if (shq) {
            csv_row("core", id, "shq_posted", tot[i].shq_posted, del[i].shq_posted, static_cast<double>(rate(del[i].shq_posted)));
            csv_row("core", id, "shq_sends", tot[i].shq_sends, del[i].shq_sends, 0);
            csv_row("core", id, "shq_busy", tot[i].shq_busy, del[i].shq_busy, 0);
            csv_row("core", id, "shq_wait", tot[i].shq_wait, del[i].shq_wait, 0);
            csv_row("core", id, "shq_full", tot[i].shq_full, del[i].shq_full, 0);
        }
        if (requester) {
            csv_row("core", id, "req_sent", tot[i].req_sent, del[i].req_sent, static_cast<double>(rate(del[i].req_sent)));
            csv_row("core", id, "resp_matched", tot[i].resp_matched, del[i].resp_matched, static_cast<double>(rate(del[i].resp_matched)));
            csv_row("core", id, "resp_unmatched", tot[i].resp_unmatched, del[i].resp_unmatched, 0);
            csv_row("core", id, "req_lost", tot[i].req_lost, del[i].req_lost, 0);
            csv_row("core", id, "tx_batch_capped", tot[i].tx_batch_capped, del[i].tx_batch_capped, 0);
            for (unsigned k = 0; k < RTT_L2_N; k++)
                if (tot[i].rtt_l2[k])
                    csv_row("core", id, fmt::format("rtt_b{}", k).c_str(), tot[i].rtt_l2[k], del[i].rtt_l2[k], 0);
            if (st_->cfg.traffic == TrafficKind::Esp && st_->cfg.esp_sn_check) {
                csv_row("core", id, "sn_reorder", tot[i].sn_reorder, del[i].sn_reorder, 0);
                csv_row("core", id, "sn_gap_pkts", tot[i].sn_gap_pkts, del[i].sn_gap_pkts, 0);
                csv_row("core", id, "sn_max_back", tot[i].sn_max_back, 0, 0);
                csv_row("core", id, "spi_foreign", tot[i].spi_foreign, del[i].spi_foreign, 0);
            }
            if (st_->cfg.req_flow_order()) {
                csv_row("core", id, "flow_reorders", tot[i].flow_reorders, del[i].flow_reorders, 0);
                csv_row("core", id, "flow_reorders3", tot[i].flow_reorders3, del[i].flow_reorders3, 0);
                csv_row("core", id, "flow_max_back", tot[i].flow_max_back, 0, 0);
                csv_row("core", id, "flow_gaps", tot[i].flow_gaps, del[i].flow_gaps, 0);
            }
            if (!st_->cfg.tx_trace.empty()) {
                csv_row("core", id, "flow_reorders", tot[i].flow_reorders, del[i].flow_reorders, 0);
                csv_row("core", id, "flow_reorders3", tot[i].flow_reorders3, del[i].flow_reorders3, 0);
                csv_row("core", id, "flow_max_back", tot[i].flow_max_back, 0, 0);
                csv_row("core", id, "flow_gaps", tot[i].flow_gaps, del[i].flow_gaps, 0);
                csv_row("core", id, "heavy_resp", tot[i].heavy_resp, del[i].heavy_resp, 0);
                csv_row("core", id, "heavy_reorders", tot[i].heavy_reorders, del[i].heavy_reorders, 0);
                csv_row("core", id, "heavy_max_back", tot[i].heavy_max_back, 0, 0);
                csv_row("core", id, "heavy_gaps", tot[i].heavy_gaps, del[i].heavy_gaps, 0);
            }
        }
    }
}

/* RTT percentiles (us), cumulative since the measurement start: merged over
 * all lcores plus one column per lcore. Histograms are read while the workers
 * record into them; a report may miss the last few samples, which is fine. */
void StatsReporter::report_rtt(bool is_final)
{
    (void)is_final;
    const unsigned nw = st_->nb_workers;
    struct hdr_histogram *all = nullptr;
    if (hdr_init(1, 10000000, 3, &all) != 0)
        return;
    for (unsigned i = 0; i < nw; i++)
        if (st_->workers[i].rtt_hist)
            hdr_add(all, st_->workers[i].rtt_hist);

    static const double pcts[] = {50.0, 90.0, 99.0, 99.9, 99.99};
    CoreTable t;
    t.add_column("All");
    for (unsigned i = 0; i < nw; i++)
        t.add_column(fmt::format("Core {}", st_->workers[i].lcore_id));
    auto row = [&](const char *label, std::function<std::string(struct hdr_histogram *)> fn) {
        std::vector<std::string> cells;
        cells.push_back(fn(all));
        for (unsigned i = 0; i < nw; i++)
            cells.push_back(st_->workers[i].rtt_hist ? fn(st_->workers[i].rtt_hist) : std::string("-"));
        t.add_row(label, cells);
    };
    auto val = [](struct hdr_histogram *h, int64_t v) { return h->total_count ? group_u64(static_cast<uint64_t>(v)) : std::string("-"); };
    row("Samples", [&](struct hdr_histogram *h) { return group_u64(static_cast<uint64_t>(h->total_count)); });
    row("Min us", [&](struct hdr_histogram *h) { return val(h, hdr_min(h)); });
    row("Mean us", [&](struct hdr_histogram *h) { return h->total_count ? fmt::format("{:.1f}", hdr_mean(h)) : std::string("-"); });
    for (double p : pcts)
        row(fmt::format("p{:g} us", p).c_str(), [&](struct hdr_histogram *h) { return val(h, hdr_value_at_percentile(h, p)); });
    row("Max us", [&](struct hdr_histogram *h) { return val(h, hdr_max(h)); });
    printf("\n=== RTT since measurement start (us) ===\n");
    t.print();

    if (all->total_count) {
        csv_row("rtt", "all", "samples", static_cast<uint64_t>(all->total_count), 0, 0);
        csv_row("rtt", "all", "min_us", static_cast<uint64_t>(hdr_min(all)), 0, 0);
        csv_row("rtt", "all", "mean_us", 0, 0, hdr_mean(all));
        for (double p : pcts)
            csv_row("rtt", "all", fmt::format("p{:g}_us", p).c_str(),
                    static_cast<uint64_t>(hdr_value_at_percentile(all, p)), 0, 0);
        csv_row("rtt", "all", "max_us", static_cast<uint64_t>(hdr_max(all)), 0, 0);
    }
    hdr_close(all);
}

void StatsReporter::close()
{
    if (csv_) {
        fclose(csv_);
        csv_ = nullptr;
    }
}

int lcore_usage_cb(unsigned int lcore_id, struct rte_lcore_usage *usage)
{
    if (lcore_id >= RTE_MAX_LCORE)
        return -1;
    const int widx = g_app.lcore_to_worker[lcore_id];
    if (widx < 0)
        return -1;
    const WorkerStats &s = g_app.workers[widx].stats;
    const uint64_t start = __atomic_load_n(&s.loop_start_tsc, __ATOMIC_RELAXED);
    usage->total_cycles = start ? rte_rdtsc() - start : 0;
    usage->busy_cycles = __atomic_load_n(&s.cycles_used, __ATOMIC_RELAXED);
    return 0;
}
