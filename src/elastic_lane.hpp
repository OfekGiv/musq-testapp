/* The elastic layout: a worker's side of the commands and of the gate (elastic.hpp
 * has the protocol). Shared by elastic_loop and the threaded model test
 * (test/model/el_model.cpp), which compiles it with the PMD mocked. Include
 * after snrec.hpp. */
#pragma once

#include "elastic.hpp"
#include "snrec.hpp"

/* What a worker keeps beside the lanes it polls: the lanes that wait at their gate
 * (not polled), and how many of its lanes need a look outside the plain path
 * (armed, watched, an offset to report), so the loop tests one local counter. */
struct ElSide {
    ElLaneSet held;
    unsigned special = 0;

    void recount(const ElLaneSet &set)
    {
        unsigned n = 0;
        for (unsigned i = 0; i < set.n; i++) {
            const Lane &l = *set.lane[i];
            n += l.gate != ElGate::Open || l.watch != ElWatch::None || l.want_nat;
        }
        special = n;
    }
};

/* ARM / RELEARN: the lane's SA is learnt again from its next ESP packet, and until the
 * group's offset comes it places at its fill count, its offset following it. */
static inline void el_lane_learn(Lane &ln)
{
    SnRec &r = ln.snr;
    r.have_spi = false;
    r.resync = true;
    r.degraded = true;
    ln.ctl.nat.store(SN_NO_OFF, std::memory_order_relaxed);
}

/* An armed lane's burst, classified: placed in the lane's buffer and kept there. With a
 * packet of an SA in it the lane has its offset, the one that puts that packet where the
 * buffer has it: it reports it and waits. True then. */
static inline bool el_lane_first_burst(Lane &ln, WorkerStats &s, uint16_t port, struct rte_mbuf **pkts,
                                       const uint64_t *pos, uint16_t n, uint64_t now)
{
    SnRec &r = ln.snr;
    /* the buffer is empty (ARM flushed it): packet i goes to posted + the packets placed before it */
    uint64_t at = r.posted;
    bool found = false;
    for (uint16_t i = 0; i < n && !found; i++) {
        if (pkts[i] == nullptr || pos[i] == SN_NOT_SLOT)
            continue;
        if (pos[i] == SN_OTHER_SA) {
            at++;
            continue;
        }
        ln.first_nat = static_cast<int64_t>(at) - static_cast<int64_t>(pos[i]);
        found = true;
    }
    /* fill-count placement, never flushed: the buffer holds MAX_BURST and gets at most n */
    sn_place(r, s, port, ln.txbuf, pkts, pos, n, true, MAX_BURST + 1, now);
    if (!found)
        return false;
    ln.gate = ElGate::Waiting;
    ln.ctl.nat.store(ln.first_nat, std::memory_order_release);
    return true;
}

/* SET_OFF on a waiting lane: the held burst is taken out of the buffer and placed again, by
 * SN under the group's offset, behind the empty slots that bring the lane to it. So the ring is
 * in step from its first slot, a packet lost inside the burst included. Returns the lane's
 * offset afterwards (as sn_align). Without an offset to take (SN_NO_OFF), or with the lane
 * ahead of it, the burst goes out as it was placed and the lane stays in fill-count placement. */
static inline __attribute__((noinline)) int64_t el_lane_open(Lane &ln, WorkerStats &s, uint16_t port, int64_t off,
                                                            uint64_t now)
{
    SnRec &r = ln.snr;
    TxBuf &b = ln.txbuf;
    if (off == SN_NO_OFF || off < ln.first_nat)
        return r.off;
    struct rte_mbuf *held[MAX_BURST];
    uint64_t pos[MAX_BURST];
    const uint16_t n = b.len;
    memcpy(held, b.m, n * sizeof(held[0]));
    b.len = 0;
    b.holes = false;
    const uint64_t from = r.posted;
    r.retry_at = 0;
    /* a pad that comes back short leaves a gap in front of the first packet: sn_place asks again */
    (void)sn_skip_run(r, s, port, b.queue_id, static_cast<uint64_t>(off - ln.first_nat), now);
    s.sn_align_pad += r.posted - from;
    r.off = off;
    r.degraded = false;
    r.retrack = false;
    r.short_since = 0;
    sn_classify(r, s, held, n, pos);
    sn_place(r, s, port, b, held, pos, n, true, MAX_BURST, now);
    return off;
}

/* The tick's look at a lane that owes its offset (NAT / RELEARN on a running lane). */
static inline bool el_lane_report(Lane &ln)
{
    if (!ln.want_nat || ln.snr.resync)
        return false;
    ln.want_nat = false;
    ln.ctl.nat.store(ln.snr.off, std::memory_order_release);
    return true;
}

/* One step of a lane's watch, after a poll of it that returned nb_rx packets (they are
 * placed already). give_up(lane) posts what its buffer holds and rings a doorbell the PMD
 * held back. drain_pad: --el-drain-pad. True when the watch ended.
 *
 * The lane's mark is passed when the NIC has completed everything it had posted. The PMD
 * asks for a completion on every comp_n-th slot only, so on a ring that goes idle (its flow
 * has left) the last slots would never get one. Behind its mark every lane posts drain_pad
 * empty slots, as the ring has room for them. The number is the same on every lane and the
 * lane's offset moves with it: the ring's lanes are as much in step afterwards as before,
 * and on a software-shared SQ, which completes only what all its lanes have filled, they
 * carry the ring past the mark together. */
template <typename GiveUp>
static inline bool el_lane_watch(Lane &ln, WorkerStats &s, uint16_t port, unsigned lanes, uint16_t nb_rx, uint64_t now,
                                 uint32_t drain_pad, GiveUp &&give_up)
{
    if (ln.watch == ElWatch::Rx) {
        if (nb_rx != 0 && nb_rx < ln.watch_rx) {
            ln.watch_rx -= nb_rx;
            return false;
        }
        /* everything the RX ring held at the mark has been received and placed: out with it */
        give_up(ln);
        if (ln.plain) {
            /* an ordinary SQ: what is posted goes out, nothing waits for a sibling or for a completion row */
            ln.watch = ElWatch::None;
            ln.drain_tsc = now - ln.watch_t0;
            ln.ctl.drained.store(1, std::memory_order_release);
            return true;
        }
        lane_tx_mark(port, ln.txbuf.queue_id, ln.idx, lanes, ln.snr.posted, &ln.mark);
        ln.watch = ElWatch::Tx;
        ln.watch_pad = g_lane_tx_skip != nullptr ? drain_pad : 0;
    }
    /* handles the queue's completions too, which is what gives the pad its room on a full ring */
    const bool passed = lane_tx_passed(port, ln.txbuf.queue_id, &ln.mark);
    if (ln.watch_pad != 0) {
        const int k = g_lane_tx_skip(port, ln.txbuf.queue_id, static_cast<uint16_t>(RTE_MIN(ln.watch_pad, 4096u)));
        if (k > 0) {
            ln.snr.posted += static_cast<uint64_t>(k);
            ln.snr.off += k;
            ln.watch_pad -= static_cast<uint32_t>(k);
            s.sn_drain_pad += static_cast<uint64_t>(k);
            s.tx_skips += static_cast<uint64_t>(k);
            give_up(ln); /* a skip does not ring under --db-wqes */
        }
    }
    if (!passed || ln.watch_pad != 0)
        return false;
    ln.watch = ElWatch::None;
    ln.drain_tsc = now - ln.watch_t0;
    ln.ctl.drained.store(1, std::memory_order_release);
    return true;
}

/* Act on a command word and acknowledge it. give_up(lane) sends or frees what the
 * lane's buffer holds and rings a doorbell the PMD held back: the Lane is then at
 * rest. rx_backlog(lane) is what its RX ring holds now. */
template <typename GiveUp, typename Backlog>
static inline void el_worker_cmd(ElMailbox &mb, uint64_t word, ElLaneSet &set, ElSide &side, Lane *lanes,
                                 WorkerStats &s, uint16_t port, uint64_t now, GiveUp &&give_up, Backlog &&rx_backlog)
{
    Lane *l = &lanes[el_lane(word)];
    switch (el_op(word)) {
    case ElOp::Acquire:
        (l->gate == ElGate::Waiting ? side.held : set).add(l);
        break;
    case ElOp::Release:
        give_up(*l);
        if (!set.remove(l))
            side.held.remove(l);
        break;
    case ElOp::Arm:
        give_up(*l);
        el_lane_learn(*l);
        l->want_nat = false;
        l->gate = ElGate::Armed;
        break;
    case ElOp::Relearn:
        el_lane_learn(*l);
        l->want_nat = true;
        break;
    case ElOp::Nat:
        l->ctl.nat.store(SN_NO_OFF, std::memory_order_relaxed);
        l->want_nat = true;
        (void)el_lane_report(*l);
        break;
    case ElOp::SetOff: {
        const int64_t off = l->ctl.arg.load(std::memory_order_relaxed);
        int64_t got;
        if (l->gate == ElGate::Waiting) {
            got = el_lane_open(*l, s, port, off, now);
        } else {
            /* what the buffer holds was placed before: it goes out first, the empty slots behind it */
            give_up(*l);
            got = sn_align(l->snr, s, port, l->txbuf, off, now);
        }
        l->ctl.nat.store(got, std::memory_order_relaxed);
        l->want_nat = false;
        l->gate = ElGate::Open;
        if (side.held.remove(l))
            set.add(l);
        give_up(*l);
        break;
    }
    case ElOp::Mark:
        l->watch_rx = rx_backlog(*l);
        l->watch_t0 = now;
        l->watch = ElWatch::Rx;
        l->ctl.drained.store(0, std::memory_order_relaxed);
        break;
    case ElOp::None:
        break;
    }
    side.recount(set);
    mb.ack.store(word, std::memory_order_release);
}
