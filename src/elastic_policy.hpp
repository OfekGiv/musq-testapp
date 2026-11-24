#pragma once
/* Stage S4 of the elastic layout: the policy that takes the steps itself (--el-policy).
 *
 * Every window (--el-policy-ms) the main lcore hands the policy what each group did (ElWin: packets received,
 * sent, refused by the ring and lost at RX, RX bursts and full ones, the lanes' guard trips and packets placed
 * beside another SA, a sample of the flows of its ring lanes) and what each hash bucket carried (the NIC's
 * counters). Per group:
 *
 *   cores hot  (RX bursts of >= burst_hot packets, or >= full_hot of them full, or packets lost at RX; the ring
 *              does not refuse): the next core count that divides the lanes (1 > 2 > 4); with all cores on, the
 *              group sheds a flow as below.
 *   ring hot   (the ring refuses what the lanes post): a ring that carries two or more flows (active buckets)
 *              sheds the one that best halves its load to a group that is off, which comes on with enough cores
 *              for that flow's rate; a ring that carries one flow (or has no free group) turns to RSS when RSS is
 *              estimated to carry rss_gain times what the ring now sends.
 *   RSS mode   the switch is checked confirm_s later and undone (back-off doubling from backoff_s) when it did
 *              not forward keep_gain times what the ring did while packets are still lost; the group goes back to
 *              its ring when its busiest core is full while the others are not and the ring carried more.
 *   quiet      (quiet_s without pressure): a ring whose guard tripped is aligned, a ring a flow left is relearnt.
 *
 * Only growth: nothing turns cores off or brings a group back from RSS because the load fell (the plan's S4).
 * A decision needs hot_windows windows in a row (one when packets are lost), and a group waits cool_s after a
 * core step, cool_big_s after a move or a switch.
 *
 * The buckets' packets come from the NIC's flow counters, which the PMD refreshes every 500 ms (mlx5 devarg
 * svc_cycle_time): most windows see no change, one sees 500 ms of it, and the buckets need not change in the same
 * window. The policy therefore takes from them only which flows a ring carries and their shares: each bucket's rate
 * between its own changes over the last bucket_avg_s (until the policy has seen bucket_min_s it does not know, and
 * takes no decision that depends on it: a move, the switch to RSS); the rates come from the window's own counters
 * (a group's offered load = received + lost at RX, the refused ones being received).
 *
 * The RSS estimate: the lanes sample one packet a burst into a histogram of a hash of its 5-tuple; spread over
 * the group's L own queues by that hash, the busiest queue gets share s of the packets, so RSS carries about
 * core_mpps / s. Optimistic where the NIC's hash spreads worse than this one: hence the check and the undo.
 *
 * Written against an environment so the model test runs the same code:
 *   unsigned groups(), L(), cores(g); bool rss(g), rss_ready(), moves_ready(); unsigned nb_buckets();
 *   int bucket_group(b); bool set_cores(g, c), move(b, g), align(g, relearn), to_rss(g), to_ring(g);
 *   void log(const std::string &)
 */
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <string>
#include <vector>

constexpr unsigned EL_FH_BINS = 256; /* flow-hash histogram of a lane (one sample per RX burst) */

struct ElPolicyCfg {
    double core_mpps = 15;      /* one core's capacity (Mpps): sizes a group that comes on, the RSS estimate */
    double burst_hot = 16;      /* packets per RX burst that mark a group's cores as near their limit */
    double full_hot = 0.25;     /* share of full RX bursts that marks the same (clumpy arrivals fill bursts too:
                                 * one SA from 4 requester lcores gave 7.6 % full at 12.6 packets a burst) */
    double loss_hot = 0.001;    /* lost at RX / received: overload */
    double ref_hot = 0.002;     /* refused / (sent + refused): the ring is the limit */
    unsigned hot_windows = 2;   /* windows in a row before a decision (one when packets are lost) */
    double cool_s = 0.5;        /* after a core step, before the group's next decision */
    double cool_big_s = 1.0;    /* after a move or a switch */
    double rss_gain = 1.2;      /* RSS must be estimated to carry this times what the ring sends */
    double confirm_s = 1.0;     /* a switch to RSS is checked this long after it */
    double keep_gain = 1.05;    /* ... and kept if it forwards this times what the ring did, or nothing is lost */
    double quiet_s = 1.0;       /* a ring is aligned or relearnt after this long without pressure */
    double backoff_s = 10;      /* after an undone switch: first back-off, doubling up to 8 times */
    double active_share = 0.02; /* a bucket below this share of its group's packets does not count as a flow */
    double imbalance = 2.0;     /* RSS mode: the busiest own queue carries this times the others' mean */
    double bucket_avg_s = 3.0;  /* a bucket's rate is taken between its counter's changes over this (the PMD
                                 * refreshes the counters every 0.5 s or slower, not all at once) */
    double bucket_min_s = 1.5;  /* ... and not used before the policy has seen this much */
};

struct ElGroupWin {
    double rx = 0, tx = 0, ref = 0, lost = 0; /* packets in the window: received, sent, refused, lost at RX */
    double bursts = 0, full = 0;              /* RX bursts and the full ones */
    double guard = 0, other_sa = 0;           /* overload-guard trips; packets placed beside another SA */
    std::vector<double> own_rx;               /* RSS mode, per worker of the group: received on its own queue */
    std::vector<double> own_bursts, own_full; /* ... its RX bursts and full ones */
    std::array<double, EL_FH_BINS> hist{};    /* sampled flows of the ring lanes */
};

struct ElWin {
    double t = 0, dt = 0;       /* seconds from the first packet at the window's end; its length */
    std::vector<ElGroupWin> g;  /* per group (lost: filled by the policy from port_lost) */
    std::vector<double> bucket; /* per bucket: packets the NIC counted in the window (empty: no buckets) */
    double port_lost = 0;       /* packets the port lost at RX in the window (missed + NIC discards) */
};

/* The RSS estimate (Mpps) from a group's flow sample over its L own queues: core_mpps / the busiest queue's
 * share, 0 when there are too few samples to tell. The bins are packed onto the queues largest first, so many
 * small flows spread evenly (as the NIC spread the requester's 16 and 256 ports, findings 57-58) and a heavy
 * connection still sets its share; with a few heavy connections this is optimistic (two may share a queue),
 * which the check after the switch catches. */
static inline double el_rss_estimate(const std::array<double, EL_FH_BINS> &h, unsigned L, double core_mpps,
                                     double *busiest = nullptr)
{
    double n = 0;
    std::vector<double> bins(h.begin(), h.end());
    for (double v : bins)
        n += v;
    if (n < 64)
        return 0;
    std::sort(bins.begin(), bins.end(), [](double a, double b) { return a > b; });
    std::vector<double> q(L ? L : 1, 0.0);
    for (double v : bins) {
        if (v <= 0)
            break;
        *std::min_element(q.begin(), q.end()) += v;
    }
    const double s = std::max(*std::max_element(q.begin(), q.end()) / n, 1.0 / static_cast<double>(q.size()));
    if (busiest)
        *busiest = s;
    return core_mpps / s;
}

template <typename Env>
struct ElPolicy {
    struct State {
        unsigned hot_core = 0, hot_ring = 0, hot_rss = 0;
        double busy_until = 0;    /* no decision before */
        double quiet_since = -1;  /* start of the current stretch without pressure, -1 = under pressure */
        bool need_align = false;  /* the guard tripped: align when quiet */
        bool need_relearn = false;/* a flow left the ring: relearn when quiet */
        bool trial = false;       /* RSS mode, the check is due at trial_t + confirm_s */
        double trial_t = 0, ring_before = 0;
        double ring_cap = 0;      /* the most the ring sent while it refused (Mpps) */
        double prev_off = 0;      /* what the group was offered in the window before (Mpps) */
        double backoff = 0, backoff_until = 0;
    };
    ElPolicyCfg c;
    std::vector<State> s;
    unsigned decisions = 0, undone = 0;
    /* per bucket: the windows in which its counter changed, (t, packets since the start), recent ones */
    std::vector<std::vector<std::pair<double, double>>> bch;
    std::vector<double> bcum;
    double bt0 = -1;
    std::vector<double> bavg; /* each bucket's packets per window; empty = not known */

    /* Each bucket's rate between its own counter changes over the last bucket_avg_s, in packets per window; a
     * bucket that changed only once there is counted at the median spacing of the others' changes (0.5 s when
     * none has two). */
    void bucket_average(const ElWin &w)
    {
        if (w.bucket.empty()) {
            bavg.clear();
            return;
        }
        if (bch.size() != w.bucket.size()) {
            bch.assign(w.bucket.size(), {});
            bcum.assign(w.bucket.size(), 0.0);
        }
        if (bt0 < 0)
            bt0 = w.t;
        for (size_t b = 0; b < w.bucket.size(); b++) {
            if (w.bucket[b] <= 0)
                continue;
            bcum[b] += w.bucket[b];
            bch[b].emplace_back(w.t, bcum[b]);
            while (bch[b].size() > 2 && w.t - bch[b][1].first > c.bucket_avg_s)
                bch[b].erase(bch[b].begin());
        }
        if (w.t - bt0 < c.bucket_min_s) {
            bavg.clear();
            return;
        }
        std::vector<double> gaps;
        for (const auto &h : bch)
            for (size_t k = 1; k < h.size(); k++)
                gaps.push_back(h[k].first - h[k - 1].first);
        double spacing = 0.5;
        if (!gaps.empty()) {
            std::nth_element(gaps.begin(), gaps.begin() + static_cast<long>(gaps.size() / 2), gaps.end());
            spacing = std::max(gaps[gaps.size() / 2], w.dt > 0 ? w.dt : 0.1);
        }
        const double dt = w.dt > 0 ? w.dt : 1;
        bavg.assign(w.bucket.size(), 0.0);
        for (size_t b = 0; b < bch.size(); b++) {
            const auto &h = bch[b];
            if (h.empty() || w.t - h.back().first > c.bucket_avg_s)
                continue; /* idle */
            size_t k0 = 0;
            while (k0 + 1 < h.size() && w.t - h[k0].first > c.bucket_avg_s)
                k0++;
            if (h.size() - k0 >= 2)
                bavg[b] = (h.back().second - h[k0].second) / (h.back().first - h[k0].first) * dt;
            else /* one change in the span: its own packets over the usual spacing */
                bavg[b] = (h.back().second - (h.size() >= 2 ? h[h.size() - 2].second : 0.0)) / spacing * dt;
        }
    }
    /* Do the buckets tell how many flows group g carries? (Not without buckets, nor before bucket_min_s.) */
    bool flows_known(Env &e) const { return !e.moves_ready() || !bavg.empty(); }

    static unsigned next_divisor(unsigned L, unsigned cores)
    {
        for (unsigned d = cores + 1; d <= L; d++)
            if (L % d == 0)
                return d;
        return 0;
    }
    static unsigned cores_for(unsigned L, double mpps, double core_mpps)
    {
        for (unsigned d = 1; d <= L; d++)
            if (L % d == 0 && d * core_mpps >= 1.25 * mpps)
                return d;
        return L;
    }

    void say(Env &e, const ElWin &w, unsigned g, const ElGroupWin &x, const std::string &what, const std::string &act)
    {
        char buf[384];
        const double dt = w.dt > 0 ? w.dt : 1;
        snprintf(buf, sizeof(buf),
                 "elastic policy: %.2f s: group %u %s (rx %.1f, sent %.1f, refused %.2f, lost %.2f Mpps, %.1f pkts a "
                 "burst, %.0f %% full): %s",
                 w.t, g, what.c_str(), x.rx / dt / 1e6, x.tx / dt / 1e6, x.ref / dt / 1e6, x.lost / dt / 1e6,
                 x.bursts > 0 ? x.rx / x.bursts : 0.0, x.bursts > 0 ? 100.0 * x.full / x.bursts : 0.0, act.c_str());
        e.log(buf);
    }

    /* The buckets of group g that carry a flow, with their share of the group's packets (averaged). */
    std::vector<std::pair<unsigned, double>> active(Env &e, const ElWin &w, unsigned g) const
    {
        (void)w;
        std::vector<std::pair<unsigned, double>> out;
        double tot = 0;
        for (unsigned b = 0; b < bavg.size() && b < e.nb_buckets(); b++)
            if (e.bucket_group(b) == static_cast<int>(g))
                tot += bavg[b];
        for (unsigned b = 0; b < bavg.size() && b < e.nb_buckets(); b++)
            if (e.bucket_group(b) == static_cast<int>(g) && tot > 0 && bavg[b] >= c.active_share * tot)
                out.emplace_back(b, bavg[b] / tot);
        return out;
    }
    /* What group g was offered in the window, Mpps: received (the refused ones too) and lost at RX. */
    static double offered(const ElWin &w, const ElGroupWin &x)
    {
        return (x.rx + x.lost) / (w.dt > 0 ? w.dt : 1) / 1e6;
    }

    /* A group that is off and fed by no bucket that carries packets: where a flow can go. -1 = none. */
    int free_group(Env &e, const ElWin &w) const
    {
        for (unsigned f = 0; f < e.groups(); f++) {
            if (e.cores(f) != 0 || e.rss(f))
                continue;
            bool fed = false;
            (void)w;
            for (unsigned b = 0; b < bavg.size() && b < e.nb_buckets(); b++)
                fed = fed || (e.bucket_group(b) == static_cast<int>(f) && bavg[b] > 0);
            if (!fed)
                return static_cast<int>(f);
        }
        return -1;
    }

    /* Could group g shed a flow now (two or more flows, a free group)? */
    bool can_shed(Env &e, const ElWin &w, unsigned g) const
    {
        return e.moves_ready() && active(e, w, g).size() >= 2 && free_group(e, w) >= 0;
    }

    /* Shed one of group g's flows to a free group: the one that best halves g's load. Decided on the first hot
     * window (packets lost), the reading may hold only the start of a step (finding 59, sw-sq pmig run 1: 37.8 Mpps
     * seen of a step to 60, the new group sized 2 cores): the group that comes on then takes all its cores, as it
     * does while the load still rises; sized by the flow's rate otherwise. */
    bool shed(Env &e, const ElWin &w, unsigned g, const ElGroupWin &x, const char *why, unsigned hot)
    {
        if (!can_shed(e, w, g))
            return false;
        const auto act = active(e, w, g);
        const int f = free_group(e, w);
        auto best = act[0]; /* the share closest to half */
        for (const auto &a : act)
            if (std::fabs(a.second - 0.5) < std::fabs(best.second - 0.5) ||
                (std::fabs(a.second - 0.5) == std::fabs(best.second - 0.5) && a.second > best.second))
                best = a;
        const double off = offered(w, x), rate = best.second * off;
        /* a load still rising (more than 10 % above the window before) may be caught partway through its step:
         * the group that comes on takes all its cores rather than a size from a partial reading (finding 59,
         * sw-sq pmig run 1: sized 2 cores on 37.8 Mpps of a step to 60) */
        const bool rising = s[g].prev_off > 0 && off > 1.1 * s[g].prev_off;
        const bool early = hot < c.hot_windows;
        const unsigned cores = rising || early ? e.L() : cores_for(e.L(), rate, c.core_mpps);
        char act_s[224];
        snprintf(act_s, sizeof(act_s), "group %d on with %u core(s)%s, bucket %u (%.0f %% of %.1f Mpps offered) moves "
                 "there", f, cores, rising ? " (load still rising)" : early ? " (first hot window)" : "", best.first,
                 100 * best.second, off);
        say(e, w, g, x, why, act_s);
        decisions++;
        const bool ok = e.set_cores(static_cast<unsigned>(f), cores) && e.move(best.first, static_cast<unsigned>(f));
        s[g].need_relearn = true;
        s[g].busy_until = s[f].busy_until = w.t + c.cool_big_s;
        s[g].hot_core = s[g].hot_ring = 0;
        if (!ok)
            e.log("elastic policy: the move failed");
        return true;
    }

    /* The port's RX loss is the port's, not a group's: it is charged to the groups whose RX bursts show their
     * cores saturated (>= burst_hot packets a burst or >= full_hot of them full), by their full bursts; when no
     * group is, to all by what they received. (A ring fed by one flow in clumps fills some bursts without being
     * near its limit: charged by full bursts alone it looked lossy while another group was short of cores, and
     * was not relearnt in time: finding 59, sw-sq pmig run 1.) */
    static void charge_loss(ElWin &w, double burst_hot, double full_hot)
    {
        double wf = 0, wr = 0;
        std::vector<char> sat(w.g.size(), 0);
        for (size_t g = 0; g < w.g.size(); g++) {
            const ElGroupWin &x = w.g[g];
            sat[g] = x.bursts > 0 && (x.rx / x.bursts >= burst_hot || x.full / x.bursts >= full_hot);
            if (sat[g])
                wf += std::max(x.full, 1.0);
            wr += x.rx;
        }
        for (size_t g = 0; g < w.g.size(); g++) {
            ElGroupWin &x = w.g[g];
            x.lost = w.port_lost * (wf > 0 ? (sat[g] ? std::max(x.full, 1.0) / wf : 0.0) : wr > 0 ? x.rx / wr : 0.0);
        }
    }

    void step(Env &e, const ElWin &win)
    {
        if (s.size() != e.groups())
            s.assign(e.groups(), State());
        ElWin w = win;
        charge_loss(w, c.burst_hot, c.full_hot);
        bucket_average(w);
        const double dt = w.dt > 0 ? w.dt : 1;
        for (unsigned g = 0; g < e.groups() && g < w.g.size(); g++) {
            State &st = s[g];
            const ElGroupWin &x = w.g[g];
            const unsigned L = e.L(), cores = e.cores(g);
            if (cores == 0 && !e.rss(g))
                continue;
            const bool lossy = x.lost > c.loss_hot * std::max(x.rx, 1.0);
            const unsigned need = lossy ? 1 : c.hot_windows;
            if (e.rss(g)) {
                /* RSS mode: the check after a switch, then the way back when one core is full and the others not */
                if (st.trial && w.t >= st.trial_t + c.confirm_s) {
                    st.trial = false;
                    if (x.tx / dt / 1e6 < c.keep_gain * st.ring_before && lossy) {
                        st.backoff = st.backoff > 0 ? std::min(st.backoff * 2, c.backoff_s * 8) : c.backoff_s;
                        st.backoff_until = w.t + st.backoff;
                        char a[160];
                        snprintf(a, sizeof(a), "back to its ring, RSS forwards less than %.2f x the ring's %.1f Mpps; "
                                 "no RSS for %.0f s", c.keep_gain, st.ring_before, st.backoff);
                        say(e, w, g, x, "RSS checked", a);
                        decisions++;
                        undone++;
                        e.to_ring(g);
                        st.need_align = st.need_relearn = false; /* the ring starts in step again */
                        st.busy_until = w.t + c.cool_big_s;
                        continue;
                    }
                    say(e, w, g, x, "RSS checked", "kept");
                }
                double mx = 0, sum = 0;
                size_t at = 0;
                for (size_t k = 0; k < x.own_rx.size(); k++) {
                    sum += x.own_rx[k];
                    if (x.own_rx[k] > mx) {
                        mx = x.own_rx[k];
                        at = k;
                    }
                }
                const double others = x.own_rx.size() > 1 ? (sum - mx) / static_cast<double>(x.own_rx.size() - 1) : mx;
                const bool full = at < x.own_bursts.size() && x.own_bursts[at] > 0 &&
                                  (x.own_full[at] / x.own_bursts[at] >= c.full_hot ||
                                   x.own_rx[at] / x.own_bursts[at] >= c.burst_hot);
                const bool hot = (full || lossy) && mx > c.imbalance * others &&
                                 (st.ring_cap <= 0 || x.tx / dt / 1e6 < 0.95 * st.ring_cap);
                st.hot_rss = hot ? st.hot_rss + 1 : 0;
                if (w.t >= st.busy_until && st.hot_rss >= need) {
                    say(e, w, g, x, "RSS unbalanced", "back to its ring");
                    decisions++;
                    e.to_ring(g);
                    st.need_align = st.need_relearn = false;
                    st.hot_rss = 0;
                    st.busy_until = w.t + c.cool_big_s;
                }
                continue;
            }
            /* ring mode */
            if (x.guard > 0)
                st.need_align = true;
            const bool ring_hot = x.ref > c.ref_hot * std::max(x.tx + x.ref, 1.0);
            const bool core_hot = !ring_hot && (lossy || (x.bursts > 0 && (x.full / x.bursts >= c.full_hot ||
                                                                            x.rx / x.bursts >= c.burst_hot)));
            if (ring_hot)
                st.ring_cap = std::max(st.ring_cap, x.tx / dt / 1e6);
            if (ring_hot || core_hot)
                st.quiet_since = -1;
            else if (st.quiet_since < 0)
                st.quiet_since = w.t - dt;
            st.hot_core = core_hot ? st.hot_core + 1 : 0;
            st.hot_ring = ring_hot ? st.hot_ring + 1 : 0;
            if (w.t < st.busy_until)
                continue;
            if (core_hot && st.hot_core >= need) {
                const unsigned next = next_divisor(L, cores);
                if (next != 0) {
                    char a[64];
                    snprintf(a, sizeof(a), "%u -> %u cores", cores, next);
                    say(e, w, g, x, "cores hot", a);
                    decisions++;
                    e.set_cores(g, next);
                    st.hot_core = 0;
                    st.busy_until = w.t + c.cool_s;
                } else if (flows_known(e)) {
                    shed(e, w, g, x, "cores hot, all on", st.hot_core);
                }
                continue;
            }
            if (ring_hot && st.hot_ring >= need && !flows_known(e)) {
                if (st.hot_ring == need)
                    say(e, w, g, x, "ring hot", "waits: the buckets' counters do not tell yet how many flows it carries");
                continue;
            }
            if (ring_hot && st.hot_ring >= need) {
                if (shed(e, w, g, x, "ring hot", st.hot_ring))
                    continue;
                if (e.rss_ready() && w.t >= st.backoff_until && active(e, w, g).size() <= 1) {
                    double busiest = 0;
                    const double est = el_rss_estimate(x.hist, L, c.core_mpps, &busiest);
                    const double sent = x.tx / dt / 1e6;
                    const double off = offered(w, x);
                    char a[200];
                    if (est >= c.rss_gain * sent && off > 1.02 * sent) {
                        snprintf(a, sizeof(a), "to RSS: estimated %.1f Mpps (busiest of %u queues %.0f %%) for %.1f "
                                 "offered%s", est, L, 100 * busiest, off, cores < L ? ", all cores on first" : "");
                        say(e, w, g, x, "ring hot, one flow", a);
                        decisions++;
                        if (cores < L)
                            e.set_cores(g, L);
                        st.ring_before = sent;
                        st.need_align = st.need_relearn = false;
                        if (e.to_rss(g)) {
                            st.trial = true;
                            st.trial_t = w.t;
                        }
                        st.hot_ring = 0;
                        st.busy_until = w.t + c.cool_big_s;
                    } else if (st.hot_ring == need) {
                        snprintf(a, sizeof(a), "stays: RSS estimated %.1f Mpps (busiest of %u queues %.0f %%), not %.1f "
                                 "x %.1f", est, L, 100 * busiest, c.rss_gain, sent);
                        say(e, w, g, x, "ring hot, one flow", a);
                    }
                }
                continue;
            }
            /* (with traffic: the lanes report their offsets from the packets they get) */
            if (st.quiet_since >= 0 && w.t - st.quiet_since >= c.quiet_s && (st.need_relearn || st.need_align) &&
                flows_known(e) && x.rx > 0) {
                const size_t flows = active(e, w, g).size();
                if (st.need_relearn && flows <= 1 && e.moves_ready()) {
                    say(e, w, g, x, "quiet, one flow left", "relearn and align");
                    decisions++;
                    e.align(g, true);
                    st.need_relearn = st.need_align = false;
                } else if (st.need_align && flows <= 1 && x.other_sa == 0) {
                    say(e, w, g, x, "quiet after the guard tripped", "align");
                    decisions++;
                    e.align(g, false);
                    st.need_align = false;
                }
            }
        }
        for (unsigned g = 0; g < e.groups() && g < w.g.size(); g++)
            s[g].prev_off = offered(w, w.g[g]);
    }
};
