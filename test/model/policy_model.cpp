/* The S4 policy (src/elastic_policy.hpp) in a closed loop with a fluid model of the groups: every 100 ms the model
 * turns the offered load of each hash bucket into what the hardware showed in findings 51-58, the policy decides,
 * the model applies its steps.
 *
 * The model, per group of L lanes:
 *   ring mode  it carries min(offered, cores x core_cap, ring_cap); short of cores the rest is lost at RX and the
 *              RX bursts fill up (5 packets a burst at 70 % of the cores' capacity, 32 at 100 %; full bursts from
 *              85 %), short of ring the rest is refused at TX; a ring with one flow that loses or refuses trips the
 *              guard; a ring with two flows places packets beside another SA.
 *              A ring fed by one flow also gets 7.6 % full bursts from about a third of its cores' capacity on
 *              (clumps of the requester's sends, as the hardware showed), which is no sign of a limit.
 *   RSS mode   each of the L own queues carries its connections (by their real queue) up to rss_cap; the rest
 *              is lost at RX.
 *   The lanes' flow sample: one sample a burst, into the bin of each connection by its share.
 *   The NIC's bucket counters: exact every window, or (lumpy) refreshed every 0.5 s as the mlx5 PMD's counter
 *   service does by default (svc_cycle_time 500 ms), each bucket at its own phase, and (lumpy, slow) every 1 s,
 *   half a second apart (the second smoke of 2026-11-24 read 33 % for one of two equal flows, which a 1.5 s
 *   average over such counters gives).
 * The port's RX loss is given to the groups by their full bursts, as the application does.
 *
 * Scenarios (G = 2, L = 4, the policy plans with 15 Mpps a core):
 *   cj    flow A 10 > 16 > 30 > 38 Mpps on group 0 with 1 core (cores of 18 Mpps): the cores grow ahead of loss
 *   cjl   A 10 > 28 on 1 core of 15: one core step within a window of the loss, then the next
 *   mig   A 18, B joins at 18 on the same ring, both 30 at 11 s: one flow moves to group 1, ring 0 relearns
 *   rss   A 30 > 55 > 30 on 4 cores, 256 equal connections: to RSS once, kept, no way back (growth only)
 *   (mig and rss also with lumpy bucket counters, L every 0.5 s and S every 1 s: the same decisions; the first
 *    2026-11-24 smoke went to RSS instead of moving a flow because a window showed no bucket packets, the second
 *    sized the new group for a third of the load)
 *   migP  as mig, the step at 11.09 s inside a window, the ring's overload also lost at RX: decided on that first
 *         window, the new group takes all its cores rather than a size from the partial reading
 *   migU  the policy plans with 30 Mpps a core where one carries 12.8: the new group starts short and loses; that
 *         loss is not charged to the ring the flow left, which relearns on time (finding 59, sw-sq pmig run 1)
 *   skew  A 55 with one connection of 60 %: RSS would not help, the ring stays
 *   undo  A 55 in 4 connections the estimate spreads over 4 queues but the NIC puts 2 on one: switched, undone,
 *         tried again after the back-off, undone again; no more than that
 *   back  as rss, then one connection grows to 70 % at 8 s: back to the ring once, and it stays there
 */
#include "elastic_policy.hpp"

#include <cstdio>
#include <cstdlib>
#include <functional>
#include <map>
#include <string>
#include <vector>

struct Conn {
    double share; /* of its bucket's packets */
    int bin;      /* bin of the lanes' flow sample */
    int real_q;   /* the own queue the NIC's RSS gives it */
};
struct Bucket {
    int group;
    std::vector<std::pair<double, double>> rate; /* (from t, Mpps) */
    std::vector<Conn> conn;
    std::vector<std::pair<double, std::vector<Conn>>> conn_at; /* the connections change at t */
    double at1(double t) const
    {
        double r = 0;
        for (const auto &p : rate)
            if (t >= p.first)
                r = p.second;
        return r;
    }
    /* the mean rate of the window ending at t (0.1 s): a step inside it gives a partial reading */
    double at(double t) const
    {
        double r = 0;
        for (int i = 0; i < 10; i++)
            r += at1(t - 0.1 + (i + 0.5) * 0.01);
        return r / 10;
    }
    const std::vector<Conn> &conns(double t) const
    {
        const std::vector<Conn> *c = &conn;
        for (const auto &p : conn_at)
            if (t >= p.first)
                c = &p.second;
        return *c;
    }
};

static std::vector<Conn> equal_conns(unsigned n, unsigned L, unsigned salt)
{
    std::vector<Conn> v;
    for (unsigned k = 0; k < n; k++) {
        uint32_t h = (k + 1) * 0x9E3779B1u ^ salt * 0x85EBCA77u;
        h ^= h >> 15;
        h *= 0x2C1B3C6Du;
        const int bin = static_cast<int>(h >> 24);
        v.push_back({1.0 / n, bin, static_cast<int>(k % L)}); /* the NIC spread equal ports evenly (S3, finding 58) */
    }
    return v;
}

struct Step {
    double t;
    std::string what;
};

struct Model {
    unsigned G = 2, L = 4;
    double core_cap = 15, ring_cap = 43, rss_cap = 15;
    double ring_loss_share = 0; /* of a ring's excess, the part lost at RX rather than refused (sw-sq lost some) */
    std::vector<unsigned> cores;
    std::vector<uint8_t> rss;
    std::vector<Bucket> b;
    std::vector<Step> steps;
    double t = 0;
    bool quiet = true;
    bool lumpy = false;       /* the NIC's counters change only every lumpy_period windows (mlx5 svc_cycle_time) */
    long lumpy_period = 5;    /* windows of 0.1 s */
    long lumpy_phase = 1;     /* bucket k refreshes lumpy_phase x k windows after bucket 0 */
    std::vector<double> held; /* lumpy: the buckets' packets not yet shown */
    double lost_total = 0, offered_total = 0;
    std::map<std::string, double> lost_in; /* by phase name, for the checks */
    mutable std::vector<std::string> said;  /* the policy's log lines */

    /* the environment of elastic_policy.hpp */
    unsigned groups() const { return G; }
    unsigned cores_(unsigned g) const { return cores[g]; }
    bool rss_ready() const { return true; }
    bool moves_ready() const { return true; }
    unsigned nb_buckets() const { return static_cast<unsigned>(b.size()); }
    int bucket_group(unsigned k) const { return b[k].group; }
    void note(const std::string &s) { steps.push_back({t, s}); }
    bool set_cores(unsigned g, unsigned c)
    {
        note("cores " + std::to_string(g) + " " + std::to_string(cores[g]) + ">" + std::to_string(c));
        cores[g] = c;
        return true;
    }
    bool move(unsigned k, unsigned g)
    {
        note("move b" + std::to_string(k) + ">" + std::to_string(g));
        b[k].group = static_cast<int>(g);
        return true;
    }
    bool align(unsigned g, bool relearn)
    {
        note(std::string(relearn ? "relearn " : "align ") + std::to_string(g));
        return true;
    }
    bool to_rss(unsigned g)
    {
        if (cores[g] != L)
            return false;
        note("rss " + std::to_string(g));
        rss[g] = 1;
        return true;
    }
    bool to_ring(unsigned g)
    {
        note("ring " + std::to_string(g));
        rss[g] = 0;
        return true;
    }
    void log(const std::string &m) const
    {
        said.push_back(m);
        if (!quiet)
            printf("    %s\n", m.c_str());
    }
    /* the share (%) the policy gave the flow it moved, -1 = no move */
    double moved_share() const
    {
        for (const std::string &l : said) {
            const size_t at = l.find(" % of ");
            const size_t from = l.rfind('(', at);
            if (at != std::string::npos && from != std::string::npos && l.find("moves there") != std::string::npos)
                return atof(l.c_str() + from + 1);
        }
        return -1;
    }

    /* one window of dt seconds ending at t */
    ElWin window(double dt)
    {
        ElWin w;
        w.t = t;
        w.dt = dt;
        w.g.assign(G, ElGroupWin());
        w.bucket.assign(b.size(), 0);
        double lost = 0;
        for (unsigned g = 0; g < G; g++) {
            ElGroupWin &x = w.g[g];
            x.own_rx.assign(L, 0);
            x.own_bursts.assign(L, 0);
            x.own_full.assign(L, 0);
            double off = 0;
            unsigned flows = 0;
            for (size_t k = 0; k < b.size(); k++)
                if (b[k].group == static_cast<int>(g)) {
                    const double r = b[k].at(t);
                    off += r;
                    flows += r > 0;
                    w.bucket[k] = r * 1e6 * dt;
                }
            offered_total += off * dt;
            if (off <= 0)
                continue;
            if (cores[g] == 0) {
                lost += off * dt;
                continue;
            }
            if (rss[g]) {
                std::vector<double> q(L, 0);
                for (const Bucket &bk : b)
                    if (bk.group == static_cast<int>(g))
                        for (const Conn &c : bk.conns(t))
                            q[static_cast<unsigned>(c.real_q) % L] += bk.at(t) * c.share;
                for (unsigned k = 0; k < L; k++) {
                    const double fw = std::min(q[k], rss_cap), ls = q[k] - fw;
                    const double util = q[k] / rss_cap;
                    const double burst = 5 + 27 * std::min(1.0, std::max(0.0, (util - 0.7) / 0.3));
                    const double rx = fw * 1e6 * dt;
                    x.own_rx[k] = rx;
                    x.own_bursts[k] = rx / burst;
                    x.own_full[k] = x.own_bursts[k] * std::min(0.6, std::max(0.0, (util - 0.85) / 0.15 * 0.6));
                    x.rx += rx;
                    x.tx += rx;
                    x.bursts += x.own_bursts[k];
                    x.full += x.own_full[k];
                    lost += ls * dt;
                }
                continue;
            }
            const double core_lim = cores[g] * core_cap;
            const double cap = std::min(core_lim, ring_cap);
            double fw = 0, ref = 0, ls = 0;
            for (int i = 0; i < 10; i++) { /* 10 ms slices: a step inside the window overloads only its part */
                double o = 0;
                for (const Bucket &bk : b)
                    if (bk.group == static_cast<int>(g))
                        o += bk.at1(t - dt + (i + 0.5) * dt / 10);
                const double f = std::min(o, cap), ex = o - f;
                fw += f / 10;
                if (ex > 0) {
                    if (core_lim <= ring_cap) {
                        ls += ex / 10;
                    } else {
                        ref += ex * (1 - ring_loss_share) / 10;
                        ls += ex * ring_loss_share / 10;
                    }
                }
            }
            const double util = std::min(off, core_lim) / core_lim;
            const double burst = 5 + 27 * std::min(1.0, std::max(0.0, (util - 0.7) / 0.3));
            double full = ref > 0 ? 0.4 : std::min(0.6, std::max(0.0, (util - 0.85) / 0.15 * 0.6));
            if (flows == 1 && util > 0.3) /* one SA from 4 requester lcores arrives in clumps: 7.6 % full bursts at
                                           * 12.6 packets a burst, 2026-11-24 second smoke */
                full = std::max(full, 0.076);
            x.rx = (fw + ref) * 1e6 * dt; /* what was lost at RX never reached the lanes */
            x.tx = fw * 1e6 * dt;
            x.ref = ref * 1e6 * dt;
            x.bursts = x.rx / burst;
            x.full = x.bursts * full;
            if ((ref > 0 || ls > 0) && flows == 1)
                x.guard = 1;
            if (flows > 1)
                x.other_sa = x.rx;
            for (const Bucket &bk : b)
                if (bk.group == static_cast<int>(g))
                    for (const Conn &c : bk.conns(t))
                        x.hist[static_cast<unsigned>(c.bin)] += x.bursts * (bk.at(t) / off) * c.share;
            lost += ls * dt;
        }
        w.port_lost = lost * 1e6; /* the policy charges it to the groups */
        lost_total += lost;
        if (lumpy) { /* each counter shows what came since its last refresh, every lumpy_period windows, not in
                      * step: bucket k refreshes where (window + lumpy_phase k) % lumpy_period == 2 */
            held.resize(w.bucket.size(), 0.0);
            const long win = static_cast<long>(t * 10 + 0.5);
            for (size_t k = 0; k < w.bucket.size(); k++) {
                const bool refresh = (win + lumpy_phase * static_cast<long>(k)) % lumpy_period == 2;
                held[k] += w.bucket[k];
                w.bucket[k] = refresh ? held[k] : 0.0;
                if (refresh)
                    held[k] = 0;
            }
        }
        return w;
    }
};

/* The policy sees the model through this (cores() clashes with the model's member vector). */
struct Env {
    Model &m;
    unsigned groups() const { return m.groups(); }
    unsigned L() const { return m.L; }
    unsigned cores(unsigned g) const { return m.cores_(g); }
    bool rss_ready() const { return m.rss_ready(); }
    bool rss(unsigned g) const { return m.rss[g] != 0; }
    bool moves_ready() const { return m.moves_ready(); }
    unsigned nb_buckets() const { return m.nb_buckets(); }
    int bucket_group(unsigned k) const { return m.bucket_group(k); }
    bool set_cores(unsigned g, unsigned c) { return m.set_cores(g, c); }
    bool move(unsigned k, unsigned g) { return m.move(k, g); }
    bool align(unsigned g, bool relearn) { return m.align(g, relearn); }
    bool to_rss(unsigned g) { return m.to_rss(g); }
    bool to_ring(unsigned g) { return m.to_ring(g); }
    void log(const std::string &s) const { m.log(s); }
};

static int g_fail = 0;

static void expect(bool ok, const char *sc, const std::string &what)
{
    printf("  %-5s %s: %s\n", sc, ok ? "ok  " : "FAIL", what.c_str());
    g_fail += !ok;
}

/* Run a scenario: t from 0 to end in windows of 0.1 s; loss is also summed per phase (a, b]. */
static Model run(const char *name, Model m, double end,
                 const std::vector<std::pair<std::string, std::pair<double, double>>> &phases, bool verbose,
                 double core_mpps = 15)
{
    m.quiet = !verbose;
    ElPolicy<Env> p;
    p.c.core_mpps = core_mpps;
    Env e{m};
    const double dt = 0.1;
    for (int k = 1; k * dt <= end + 1e-9; k++) {
        m.t = k * dt;
        const double before = m.lost_total;
        const ElWin w = m.window(dt);
        for (const auto &ph : phases)
            if (m.t > ph.second.first + 1e-9 && m.t <= ph.second.second + 1e-9)
                m.lost_in[ph.first] += m.lost_total - before;
        p.step(e, w);
    }
    printf("%s: %zu step(s):", name, m.steps.size());
    for (const Step &s : m.steps)
        printf(" [%.1f %s]", s.t, s.what.c_str());
    printf("; lost %.2f M of %.1f M offered\n", m.lost_total, m.offered_total);
    return m;
}

static double first(const Model &m, const std::string &what, double after = 0)
{
    for (const Step &s : m.steps)
        if (s.t >= after && s.what == what)
            return s.t;
    return -1;
}
static unsigned count(const Model &m, const std::string &prefix)
{
    unsigned n = 0;
    for (const Step &s : m.steps)
        n += s.what.rfind(prefix, 0) == 0;
    return n;
}

int main(int argc, char **)
{
    const bool verbose = argc > 1;
    const unsigned L = 4;
    Model base;
    base.cores = {1, 0};
    base.rss = {0, 0};

    { /* cj: the cores grow ahead of loss */
        Model m = base;
        m.core_cap = 18;
        m.b = {{0, {{0, 10}, {3, 16}, {7, 30}, {11, 38}}, equal_conns(256, L, 1), {}},
               {0, {}, equal_conns(256, L, 2), {}}};
        m = run("cj", m, 14, {}, verbose);
        expect(count(m, "cores") == 2 && first(m, "cores 0 1>2") > 3 && first(m, "cores 0 1>2") <= 3.5 &&
                   first(m, "cores 0 2>4") > 7 && first(m, "cores 0 2>4") <= 7.5,
               "cj", "1 > 2 cores within 0.5 s of 16 Mpps, 2 > 4 within 0.5 s of 30, nothing else");
        expect(m.lost_total < 1e-9, "cj", "nothing lost");
    }
    { /* cjl: overload, then the cores catch up */
        Model m = base;
        m.b = {{0, {{0, 10}, {3, 28}}, equal_conns(256, L, 1), {}}, {0, {}, equal_conns(256, L, 2), {}}};
        m = run("cjl", m, 11, {{"after", {4, 11}}}, verbose);
        expect(first(m, "cores 0 1>2") >= 3 && first(m, "cores 0 1>2") <= 3.2, "cjl",
               "1 > 2 cores in the first window of the loss (the model's window ending at t has t's rate)");
        expect(m.cores[0] == 4 && count(m, "cores") == 2, "cjl", "then 2 > 4 (two cores at 93 %), nothing else");
        expect(m.lost_in["after"] < 1e-9, "cjl", "nothing lost from 1 s after the step on");
    }
    for (int lumpy = 0; lumpy < 3; lumpy++) { /* mig: a second flow joins the ring, then the ring is short */
        Model m = base;
        m.lumpy = lumpy != 0;
        if (lumpy == 2) {
            m.lumpy_period = 10;
            m.lumpy_phase = 5;
        }
        m.cores = {4, 0};
        m.b = {{0, {{0, 18}, {11, 30}}, equal_conns(256, L, 1), {}}, {0, {{3, 18}, {11, 30}}, equal_conns(256, L, 2), {}}};
        const char *sc = lumpy == 2 ? "migS" : lumpy ? "migL" : "mig";
        m = run(sc, m, 14, {{"shared", {3, 11}}, {"after", {12, 14}}}, verbose);
        expect(m.lost_in["shared"] < 1e-9 && first(m, "cores 1 0>4") > 11, sc,
               "two flows on ring 0 at 36 Mpps: no step before 11 s, nothing lost");
        const double mv = std::max(first(m, "move b0>1"), first(m, "move b1>1"));
        expect(first(m, "cores 1 0>4") > 11 && first(m, "cores 1 0>4") <= 11.3 && mv > 11 && mv <= 11.3 &&
                   count(m, "move") == 1 && count(m, "rss") == 0,
               sc, "at 60 Mpps: group 1 on with 4 cores and one of the two flows (30 Mpps each) moved within 0.3 s, "
                   "no RSS");
        expect(m.moved_share() >= 45 && m.moved_share() <= 55, sc,
               "the moved flow's share read from the bucket counters: " + std::to_string(m.moved_share()) +
                   " % (two equal flows: 45-55 %)");
        expect(first(m, "relearn 0") > 12 && first(m, "relearn 0") < 13, sc, "ring 0 relearns 1-2 s later");
        expect(m.lost_in["after"] < 1e-9, sc, "nothing lost from 1 s after the move on");
    }
    { /* migP: the step to 60 lands at 11.09 s, inside a window, on a ring whose overload also loses at RX (sw-sq):
       * the first hot window has seen 38.4 Mpps only; the move is decided there, and the new group takes all its
       * cores rather than a size from that reading */
        Model m = base;
        m.cores = {4, 0};
        m.ring_loss_share = 0.5;
        m.b = {{0, {{0, 18}, {11.09, 30}}, equal_conns(256, L, 1), {}},
               {0, {{3, 18}, {11.09, 30}}, equal_conns(256, L, 2), {}}};
        m = run("migP", m, 14, {{"after", {12.2, 14}}}, verbose);
        expect(first(m, "cores 1 0>4") > 11.09 && first(m, "cores 1 0>4") <= 11.2 && count(m, "cores") == 1 &&
                   count(m, "move") == 1,
               "migP", "in the first hot window: group 1 on with all 4 cores (not sized on the partial reading), no "
                       "further core step");
        expect(m.lost_in["after"] < 1e-9, "migP", "nothing lost from 1 s after the step on");
    }
    { /* migU: the policy plans with 30 Mpps a core where a core carries 12.8: the moved flow's new group starts
       * short of cores and loses; the ring it left, one flow in clumps, must not be charged that loss, and relearns
       * about 1 s after the move as usual */
        Model m = base;
        m.cores = {4, 0};
        m.core_cap = 12.8;
        m.b = {{0, {{0, 18}}, equal_conns(256, L, 1), {}}, {0, {{0, 30}}, equal_conns(256, L, 2), {}}};
        m = run("migU", m, 8, {}, verbose, 30);
        const double mv = std::max(first(m, "move b0>1"), first(m, "move b1>1"));
        const double rl = first(m, "relearn 0");
        expect(mv > 1.4 && mv < 2.0 && first(m, "cores 1 0>2") > 0, "migU",
               "the move once the buckets are known, the new group sized 2 cores (plans with 30 Mpps a core)");
        expect(first(m, "cores 1 2>4") > mv, "migU", "the new group grows to 4 when it loses");
        expect(rl > mv + 0.9 && rl <= mv + 1.4, "migU",
               "ring 0 relearns 1.0-1.4 s after the move, the new group's loss not charged to it (relearn at " +
                   std::to_string(rl) + ", move at " + std::to_string(mv) + ")");
    }
    Model rss_base = base;
    rss_base.cores = {4, 0};
    for (int lumpy = 0; lumpy < 3; lumpy++) { /* rss: one flow outgrows its ring */
        Model m = rss_base;
        m.lumpy = lumpy != 0;
        if (lumpy == 2) {
            m.lumpy_period = 10;
            m.lumpy_phase = 5;
        }
        m.b = {{0, {{0, 30}, {3, 55}, {9, 30}}, equal_conns(256, L, 1), {}}, {0, {}, equal_conns(256, L, 2), {}}};
        const char *sc = lumpy == 2 ? "rssS" : lumpy ? "rssL" : "rss";
        m = run(sc, m, 14, {{"rss", {4, 14}}}, verbose);
        expect(first(m, "rss 0") > 3 && first(m, "rss 0") <= 3.3 && count(m, "rss") == 1 && count(m, "ring") == 0,
               sc, "to RSS within 0.3 s of 55 Mpps, kept, never back (growth only)");
        expect(m.lost_in["rss"] < 1e-9, sc, "nothing lost from 1 s after the step on");
    }
    { /* skew: one connection of 60 %: RSS would not carry more than the ring */
        Model m = rss_base;
        std::vector<Conn> c = {{0.6, 7, 3}};
        for (unsigned k = 0; k < 255; k++)
            c.push_back({0.4 / 255, static_cast<int>(k + 1) % 256, static_cast<int>(k + 1) % 4});
        m.b = {{0, {{0, 30}, {3, 55}}, c, {}}, {0, {}, equal_conns(256, L, 2), {}}};
        m = run("skew", m, 10, {}, verbose);
        expect(count(m, "rss") == 0 && count(m, "move") == 0, "skew", "the ring stays: no switch, no move");
    }
    { /* undo: the estimate is wrong, the check undoes it, the back-off spaces the tries */
        Model m = rss_base;
        std::vector<Conn> c = {{0.25, 0, 0}, {0.25, 1, 0}, {0.25, 2, 1}, {0.25, 3, 2}};
        m.b = {{0, {{0, 30}, {3, 55}}, c, {}}, {0, {}, equal_conns(256, L, 2), {}}};
        m = run("undo", m, 30, {}, verbose);
        const double t1 = first(m, "rss 0"), t2 = first(m, "rss 0", t1 + 0.05);
        expect(t1 > 3 && t1 <= 3.3 && first(m, "ring 0") > t1 + 0.9 && first(m, "ring 0") < t1 + 1.3, "undo",
               "switched, then undone about 1 s later");
        expect(t2 > t1 + 10 && count(m, "rss") == 2 && count(m, "ring") == 2, "undo",
               "tried once more after the 10 s back-off, undone again, no third try within 30 s (20 s back-off)");
    }
    { /* back: in RSS mode one connection grows to 70 %: back to the ring, and no flapping */
        Model m = rss_base;
        std::vector<Conn> big = {{0.7, 5, 1}};
        for (unsigned k = 0; k < 255; k++)
            big.push_back({0.3 / 255, static_cast<int>(k + 6) % 256, static_cast<int>(k + 6) % 4});
        m.b = {{0, {{0, 30}, {3, 55}}, equal_conns(256, L, 1), {{8, big}}}, {0, {}, equal_conns(256, L, 2), {}}};
        m = run("back", m, 20, {}, verbose);
        expect(count(m, "rss") == 1 && first(m, "ring 0") >= 8 && first(m, "ring 0") <= 8.3 && count(m, "ring") == 1,
               "back", "to RSS once, back to the ring within 0.3 s of the imbalance, then no more switches");
    }
    printf(g_fail ? "policy model: %d check(s) FAILED\n" : "policy model: all checks pass\n", g_fail);
    return g_fail ? 1 : 0;
}
