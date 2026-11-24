/* The elastic layout: the main lcore's group steps (elastic.hpp has the protocol),
 * written against an environment so that the application and the threaded model
 * test (test/model/el_model.cpp) run the same sequences. Env gives:
 *
 *   Lane *lanes();  unsigned L();  int owner(unsigned lane);      the lanes and who owns each (-1: nobody)
 *   bool cmd(int worker, ElOp op, unsigned lane);                 one command, acknowledged; false = no answer
 *   uint64_t now();  void pause();                                a clock (any unit) and a spin step
 *   int nic_point(unsigned bucket, unsigned group, uint64_t *ns); re-point a bucket; 0 = done
 *   void settle();                                                the wait after the NIC update, before the marks
 * and for the RSS fallback (--el-rss):
 *   unsigned plain0();                                            the first of the workers' own queues among
 *                                                                 lanes(): worker w's is plain0() + w
 *   int nic_gate(unsigned group, bool rss, uint64_t *ns);         the group's gate to RSS or to its ring; 0 = done
 *   bool hand(unsigned lane, int to);                             a lane from its owner to worker `to` (-1:
 *                                                                 nobody), acknowledged; false = no answer
 */
#pragma once

#include "elastic.hpp"

#include <vector>

/* Lanes whose offsets are further apart than this are not one SA in step: two SAs on
 * the ring, or the 32-bit SN wrapped between two lanes' first packets. */
constexpr uint64_t EL_APART = 1ULL << 20;

/* The offsets the lanes of a group have reported: how many, the highest and the lowest; *owned = the group's
 * lanes that have an owner. */
template <typename Env>
static inline unsigned el_ctl_offsets(Env &e, unsigned g, int64_t *hi, int64_t *lo, unsigned *owned)
{
    const unsigned L = e.L();
    unsigned n = 0, own = 0;
    *hi = INT64_MIN;
    *lo = INT64_MAX;
    for (unsigned j = g * L; j < g * L + L; j++) {
        if (e.owner(j) < 0)
            continue;
        own++;
        const int64_t v = e.lanes()[j].ctl.nat.load(std::memory_order_acquire);
        if (v == SN_NO_OFF)
            continue;
        n++;
        if (v > *hi)
            *hi = v;
        if (v < *lo)
            *lo = v;
    }
    *owned = own;
    return n;
}

/* Lanes first .. first + n - 1 that have an owner: have all reported the end of their watch? */
template <typename Env>
static inline bool el_ctl_drained_range(Env &e, unsigned first, unsigned n)
{
    for (unsigned j = first; j < first + n; j++)
        if (e.owner(j) >= 0 && e.lanes()[j].ctl.drained.load(std::memory_order_acquire) == 0)
            return false;
    return true;
}

template <typename Env>
static inline bool el_ctl_drained(Env &e, unsigned g)
{
    return el_ctl_drained_range(e, g * e.L(), e.L());
}

/* One command to the owner of each of the lanes first .. first + n - 1. */
template <typename Env>
static inline bool el_ctl_cmd_range(Env &e, unsigned first, unsigned n, ElOp op)
{
    for (unsigned j = first; j < first + n; j++)
        if (e.owner(j) >= 0 && !e.cmd(e.owner(j), op, j))
            return false;
    return true;
}

template <typename Env>
static inline bool el_ctl_cmd_group(Env &e, unsigned g, ElOp op)
{
    return el_ctl_cmd_range(e, g * e.L(), e.L(), op);
}

struct ElInStep {
    bool answered = true;   /* false: a worker did not answer */
    unsigned owned = 0;     /* the group's lanes that have an owner */
    unsigned reported = 0;  /* of them, lanes that had an offset to give */
    unsigned lanes = 0;     /* lanes that took the common offset */
    uint64_t pad = 0;       /* empty slots they posted for it */
    int64_t off = SN_NO_OFF;
    bool apart = false;     /* the reported offsets were too far apart: nothing was set */
    int64_t spread = 0;
};

/* SET_OFF to every lane of a group: off is the highest offset its lanes reported (SN_NO_OFF: only open the
 * gates). A lane that turns out to be ahead raises the offset and the round is done again, three times at
 * most. */
template <typename Env>
static inline void el_ctl_set_off(Env &e, unsigned g, int64_t off, ElInStep *res)
{
    const unsigned L = e.L();
    std::vector<int64_t> before(L, SN_NO_OFF);
    for (unsigned i = 0; i < L; i++)
        before[i] = e.lanes()[g * L + i].ctl.nat.load(std::memory_order_acquire);
    for (unsigned round = 0; round < 3; round++) {
        int64_t hi = off;
        res->lanes = 0;
        res->pad = 0;
        for (unsigned i = 0; i < L; i++) {
            const unsigned j = g * L + i;
            if (e.owner(j) < 0)
                continue;
            e.lanes()[j].ctl.arg.store(off, std::memory_order_relaxed);
            if (!e.cmd(e.owner(j), ElOp::SetOff, j)) {
                res->answered = false;
                return;
            }
            const int64_t got = e.lanes()[j].ctl.nat.load(std::memory_order_acquire);
            if (off != SN_NO_OFF && got == off) {
                res->lanes++;
                if (before[i] != SN_NO_OFF && off > before[i])
                    res->pad += static_cast<uint64_t>(off - before[i]);
            } else if (got != SN_NO_OFF && got > hi) {
                hi = got;
            }
        }
        res->off = off;
        if (off == SN_NO_OFF || hi == off)
            break;
        off = hi;
    }
}

/* From the reported offsets to the lanes in step: the highest offset to all, unless they are too far apart. */
template <typename Env>
static inline void el_ctl_take(Env &e, unsigned g, unsigned have, int64_t hi, int64_t lo, unsigned owned, ElInStep *res)
{
    res->owned = owned;
    res->reported = have;
    res->apart = have != 0 && static_cast<uint64_t>(hi - lo) > EL_APART;
    res->spread = have != 0 ? hi - lo : 0;
    el_ctl_set_off(e, g, have != 0 && !res->apart ? hi : SN_NO_OFF, res);
}

/* An align step: the lanes of a running ring report their offsets (relearn: after learning their SA again),
 * take the highest and place by SN from then on. wait: how long to wait for the reports, in the clock's unit. */
template <typename Env>
static inline ElInStep el_ctl_align(Env &e, unsigned g, bool relearn, uint64_t wait)
{
    ElInStep res;
    if (!el_ctl_cmd_group(e, g, relearn ? ElOp::Relearn : ElOp::Nat)) {
        res.answered = false;
        return res;
    }
    const uint64_t deadline = e.now() + wait;
    int64_t hi = 0, lo = 0;
    unsigned have = 0, owned = 0;
    for (;;) {
        have = el_ctl_offsets(e, g, &hi, &lo, &owned);
        if (have == owned || e.now() > deadline)
            break;
        e.pause();
    }
    el_ctl_take(e, g, have, hi, lo, owned, &res);
    return res;
}

struct ElMoved {
    bool answered = true;
    bool nic_ok = true;
    ElInStep ring;           /* the new ring, when it was armed */
    bool drained = false;    /* the old ring sent what it had before the hold ended */
    uint64_t nic_ns = 0;
    uint64_t t0 = 0, t_nic = 0, t_open = 0, t_drained = 0;   /* the clock at: the start, after the NIC update,
                                                              * the new ring opened, the old ring drained */
};

/* A move step: bucket to group `to`. fresh: nothing feeds the ring of `to` yet, so its lanes are armed first
 * and start in step. watch: the lanes of `from` are marked after the NIC update and report when they have sent
 * what they held. strict: the new ring opens only after that report. hold: the longest either wait may last. */
template <typename Env>
static inline ElMoved el_ctl_move(Env &e, unsigned bucket, unsigned from, unsigned to, bool fresh, bool watch,
                                  bool strict, uint64_t hold)
{
    ElMoved m;
    m.t0 = e.now();
    if (fresh && !el_ctl_cmd_group(e, to, ElOp::Arm)) {
        m.answered = false;
        return m;
    }
    if (e.nic_point(bucket, to, &m.nic_ns) != 0) {
        m.nic_ok = false;
        if (fresh)
            el_ctl_set_off(e, to, SN_NO_OFF, &m.ring);
        m.answered = m.ring.answered;
        return m;
    }
    m.t_nic = e.now();
    if (watch) {
        /* what the NIC steered before the update took effect is in the old lanes' RX rings after this */
        e.settle();
        if (!el_ctl_cmd_group(e, from, ElOp::Mark)) {
            m.answered = false;
            return m;
        }
    }
    const uint64_t deadline = m.t_nic + hold;
    int64_t hi = 0, lo = 0;
    unsigned have = 0, owned = 0;
    bool all = !fresh;
    m.drained = !watch;
    for (;;) {
        const uint64_t now = e.now();
        if (!all) {
            have = el_ctl_offsets(e, to, &hi, &lo, &owned);
            all = have == owned;
        }
        if (!m.drained && el_ctl_drained(e, from)) {
            m.drained = true;
            m.t_drained = now;
        }
        if ((all && (!strict || !watch || m.drained)) || now > deadline)
            break;
        e.pause();
    }
    if (fresh)
        el_ctl_take(e, to, have, hi, lo, owned, &m.ring);
    m.answered = m.ring.answered;
    m.t_open = e.now();
    /* nothing is held any more; the old ring's drain time is still worth knowing */
    while (m.answered && !m.drained && e.now() <= deadline) {
        if (el_ctl_drained(e, from)) {
            m.drained = true;
            m.t_drained = e.now();
        }
        e.pause();
    }
    return m;
}

/* ── the RSS fallback (--el-rss) ────────────────────────────────────────── */

struct ElSwitched {
    bool answered = true;
    bool nic_ok = true;
    bool drained = false;    /* the side the flows left sent what it had before the hold ended */
    bool released = false;   /* and was given up: nobody polls it now */
    ElInStep ring;           /* to the ring: its lanes in step */
    uint64_t nic_ns = 0;
    uint64_t t0 = 0, t_nic = 0, t_open = 0, t_drained = 0;   /* the clock at: the start, after the NIC update, the
                                                              * new side open, the old side drained */
};

/* Group g from its ring to RSS over its workers' own queues. The gate turns; the ring's lanes are marked and
 * report when they have sent what they held. fast: the workers hold their own queues before the gate turns, so
 * nothing waits there, and a flow's first packets on the new path may pass its last ones in the ring. strict: they
 * take them when the ring has reported, or at the end of `hold`. The ring's lanes are then released to nobody;
 * only when they reported: a lane given up with packets in its RX ring would keep them. watch: the lanes can
 * tell (the PMD's TX mark); without it the lanes stay where they are. */
template <typename Env>
static inline ElSwitched el_ctl_to_rss(Env &e, unsigned g, bool watch, bool strict, uint64_t hold)
{
    ElSwitched m;
    const unsigned L = e.L(), p0 = e.plain0() + g * L;
    m.t0 = e.now();
    const auto take = [&]() {
        for (unsigned i = 0; i < L; i++)
            if (!e.hand(p0 + i, static_cast<int>(g * L + i)))
                return false;
        return true;
    };
    if (!strict && !take()) {
        m.answered = false;
        return m;
    }
    if (e.nic_gate(g, true, &m.nic_ns) != 0) {
        m.nic_ok = false;
        for (unsigned i = 0; !strict && i < L; i++)
            if (!e.hand(p0 + i, -1))
                m.answered = false;
        return m;
    }
    m.t_nic = e.now();
    if (watch) {
        /* what the NIC steered before the update took effect is in the lanes' RX rings after this */
        e.settle();
        if (!el_ctl_cmd_group(e, g, ElOp::Mark)) {
            m.answered = false;
            return m;
        }
    }
    const uint64_t deadline = m.t_nic + hold;
    while (watch && !m.drained) {
        const uint64_t now = e.now();
        if (el_ctl_drained(e, g)) {
            m.drained = true;
            m.t_drained = now;
        } else if (now > deadline) {
            break;
        } else {
            e.pause();
        }
    }
    if (strict && !take()) {
        m.answered = false;
        return m;
    }
    m.t_open = e.now();
    if (m.drained) {
        for (unsigned j = g * L; j < g * L + L; j++)
            if (e.owner(j) >= 0 && !e.hand(j, -1)) {
                m.answered = false;
                return m;
            }
        m.released = true;
    }
    return m;
}

/* Group g from RSS back to its ring, served by `cores` of its workers. The ring's lanes are acquired (those
 * that rest) and armed, so the ring starts in step from its first packet as a new ring does; the gate turns;
 * the workers' own queues are marked and report when their RX ring is empty and their buffer sent. The lanes
 * take their common offset when all have reported theirs; strict: and the own queues have reported; or at the
 * end of `hold`. The own queues are released once they reported. */
template <typename Env>
static inline ElSwitched el_ctl_to_ring(Env &e, unsigned g, unsigned cores, bool strict, uint64_t hold)
{
    ElSwitched m;
    const unsigned L = e.L(), p0 = e.plain0() + g * L;
    m.t0 = e.now();
    for (unsigned i = 0; i < L; i++)
        if (e.owner(g * L + i) < 0 && !e.hand(g * L + i, static_cast<int>(g * L + el_core_of_lane(i, cores)))) {
            m.answered = false;
            return m;
        }
    if (!el_ctl_cmd_group(e, g, ElOp::Arm)) {
        m.answered = false;
        return m;
    }
    if (e.nic_gate(g, false, &m.nic_ns) != 0) {
        m.nic_ok = false;
        el_ctl_set_off(e, g, SN_NO_OFF, &m.ring); /* nothing comes: just open the gates again */
        m.answered = m.ring.answered;
        return m;
    }
    m.t_nic = e.now();
    e.settle();
    if (!el_ctl_cmd_range(e, p0, L, ElOp::Mark)) {
        m.answered = false;
        return m;
    }
    const uint64_t deadline = m.t_nic + hold;
    int64_t hi = 0, lo = 0;
    unsigned have = 0, owned = 0;
    bool all = false;
    for (;;) {
        const uint64_t now = e.now();
        if (!all) {
            have = el_ctl_offsets(e, g, &hi, &lo, &owned);
            all = have == owned;
        }
        if (!m.drained && el_ctl_drained_range(e, p0, L)) {
            m.drained = true;
            m.t_drained = now;
        }
        if ((all && (!strict || m.drained)) || now > deadline)
            break;
        e.pause();
    }
    el_ctl_take(e, g, have, hi, lo, owned, &m.ring);
    m.answered = m.ring.answered;
    m.t_open = e.now();
    while (m.answered && !m.drained && e.now() <= deadline) {
        if (el_ctl_drained_range(e, p0, L)) {
            m.drained = true;
            m.t_drained = e.now();
        }
        e.pause();
    }
    if (m.answered && m.drained) {
        for (unsigned i = 0; i < L; i++)
            if (e.owner(p0 + i) >= 0 && !e.hand(p0 + i, -1)) {
                m.answered = false;
                return m;
            }
        m.released = true;
    }
    return m;
}
