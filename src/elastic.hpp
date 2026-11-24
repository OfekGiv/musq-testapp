/* The elastic layout (--elastic): a group's lanes stay fixed, the cores that serve
 * them change while traffic flows.
 *
 * A mu_sq / --sw-sq group has L lanes for its whole life: the lane count of a
 * mu_sq ring is in the firmware SQ, and the NIC's round robin deals every L-th
 * packet to each lane's RX queue. What changes is who serves a lane. A Lane is an
 * object, the lane's RX queue, TX queue, TX buffer and --sn-recovery state, owned
 * by one worker lcore at a time; a worker polls the lanes it owns in turn, one
 * burst each, and posts each burst on that lane's own TX queue. Giving a lane to
 * another core changes nothing in the NIC and nothing in the ring: the lane's
 * position in the ring travels with the Lane, so the order is kept by
 * construction (finding 49 measured what one core pays for 2 and 4 lanes).
 *
 * Control: one mailbox per worker. The main lcore, the only writer, stores a
 * command word; the worker loads it once per loop pass, the pass's one
 * cross-core load, acts, and stores the same word as its acknowledgement. One
 * command is in flight per worker. The release / acquire pair on the two words
 * orders the old owner's last write to a Lane before the new owner's first read:
 *
 *   main:   cmd[A] = RELEASE lane          wait ack[A]
 *   A:      flush the lane's TX buffer, ring a held doorbell, drop it, ack
 *   main:   cmd[B] = ACQUIRE lane          wait ack[B]
 *   B:      add the lane to its set, ack
 *
 * Between the two acknowledgements nobody polls the lane; its RX ring holds
 * what arrives.
 *
 * Group changes (S2). A ring's lanes are in step when their offsets (SnRec.off =
 * position - SN row) are equal; then they place by SN (--sn-recovery) and the
 * ring is in SN order. A ring that several SAs feed, or one the overload guard
 * tripped on, places by fill count; its lanes' offsets then follow them. The main
 * lcore brings a ring's lanes into step with three more commands:
 *
 *   NAT / RELEARN   the lane reports its offset (RELEARN: after learning its SA
 *                   again from its next packet) in Lane::ctl.nat
 *   SET_OFF         the lane sends what its buffer holds, then takes the offset
 *                   in Lane::ctl.arg, the highest of the lanes' own: it posts
 *                   the difference as empty slots and places by SN from then on
 *                   (sn_align)
 *   ARM             for a ring nothing feeds yet, before a bucket is pointed at
 *                   it: the lane learns its SA from its first burst, keeps that
 *                   burst in its TX buffer, reports the offset that would put
 *                   the burst's first packet at the lane's position, and is not
 *                   polled again until SET_OFF, which places the burst again, by
 *                   SN. The ring then starts in step from its first packet;
 *                   until then the lane's RX ring holds what comes.
 *
 * and watches the ring a bucket left with a fourth:
 *
 *   MARK            the lane notes what its RX ring holds; once it has received
 *                   that much (or found the ring empty) it sends what it holds,
 *                   rings a doorbell the PMD held back, and marks its TX
 *                   position; when the NIC has completed up to the mark it sets
 *                   ctl.drained and keeps the time it took. The PMD asks for a
 *                   completion on every comp_n-th slot only, and a ring whose
 *                   flow has left would never get the one for its last slots:
 *                   every marked lane posts --el-drain-pad empty slots behind
 *                   its mark, the same number on each, so the lanes stay in
 *                   step and each crosses a completion. With --el-gate strict
 *                   the new ring's SET_OFF waits for the report, so the moved
 *                   flow's packets leave in order across the move; both waits
 *                   end at --el-hold-us.
 *
 * The RSS fallback (S3, --el-rss). Every worker also has a queue pair of its own
 * behind the groups' queues, an RX queue and an ordinary TX queue: a Lane with
 * `plain` set, no ring and no placement, that only its own worker ever holds. The
 * NIC has a gate per group. Turning a group to RSS: the gate goes to RSS over the
 * group's own queues, the ring's lanes are marked as above and, once they have
 * sent what they had, released to nobody; the workers take their own queues
 * before the gate turns (--el-gate fast) or after the ring's report (strict: a
 * flow's packets leave in order across the switch). Turning it back: the ring's
 * lanes are acquired and armed, the gate goes back, the own queues are marked
 * (their watch ends when their RX ring is empty and their buffer sent: an
 * ordinary SQ holds nothing back), the ring's lanes take their common offset as a
 * new ring's do, and the own queues are released.
 *
 * This header has the types the application, the main lcore's side and the
 * threaded model test (test/model/el_model.cpp) share; the worker's side of the
 * commands is in elastic_lane.hpp, the loop and the controller in elastic.cpp. */
#pragma once

#include "elastic_policy.hpp"
#include "app.hpp"
#include "lane_epoch.hpp"

#include <atomic>

/* Lanes one worker can own: a whole group. */
constexpr unsigned EL_MAX_LANES = MUSQ_MAX_GROUP;

/* A lane's gate: Armed = its next burst is its first of a new SA and is kept,
 * not sent; Waiting = it holds that burst and is not polled until SET_OFF. */
enum class ElGate : uint8_t { Open = 0, Armed = 1, Waiting = 2 };
/* The watch of a lane a bucket left: Rx = still receiving what its RX ring held at
 * the mark; Tx = waiting for the NIC to send up to the TX mark. */
enum class ElWatch : uint8_t { None = 0, Rx = 1, Tx = 2 };

/* One lane of a group. Written only by the worker that owns it; a sibling lane's
 * owner reads snr.posted on its idle ticks (--sn-idle-pad-us), and the main lcore
 * the three words of ctl. */
struct alignas(RTE_CACHE_LINE_SIZE) Lane {
    uint16_t id = 0;                   /* group * L + idx: also its RX queue */
    uint16_t group = 0;
    uint16_t idx = 0;                  /* lane in the group */
    uint16_t rxq = 0;
    ElGate gate = ElGate::Open;
    ElWatch watch = ElWatch::None;
    bool plain = false;                /* --el-rss: a worker's own RX queue and ordinary TX queue, no ring */
    bool want_nat = false;             /* report the offset once the lane has one (checked on the tick) */
    uint32_t watch_rx = 0;             /* Rx watch: packets still to receive */
    uint64_t rx_pkts = 0;              /* packets received on the lane (its idle tick compares it) */
    int64_t first_nat = 0;             /* Waiting: the offset that puts the held burst's first packet at posted */
    uint64_t watch_t0 = 0;             /* TSC of the mark */
    uint32_t watch_pad = 0;            /* Tx watch: empty slots still to post behind the mark */
    uint64_t drain_tsc = 0;            /* the last watch: TSC from the mark to drained */
    LaneTxMark mark;
    /* --el-policy with --el-rss: one packet a burst of the ring lane, by a hash of its 5-tuple (the main lcore
     * reads it for the RSS estimate, elastic_policy.hpp) */
    alignas(RTE_CACHE_LINE_SIZE) uint32_t fh[EL_FH_BINS] = {};
    SnRec snr;                         /* own cache lines (alignas) */
    TxBuf txbuf;                       /* txbuf.queue_id = the lane's TX queue; txbuf.tx_pkts = packets sent on it */
    /* The words shared with the main lcore, on a line of their own: written at a command or at one of the
     * gate's events, never per burst. */
    struct alignas(RTE_CACHE_LINE_SIZE) Ctl {
        std::atomic<int64_t> arg{0};            /* main -> owner: the offset of a SET_OFF */
        std::atomic<int64_t> nat{SN_NO_OFF};    /* owner -> main: the lane's offset, SN_NO_OFF = none yet */
        std::atomic<uint32_t> drained{0};       /* owner -> main: 1 = the watch ended */
    } ctl;
};

enum class ElOp : uint8_t { None = 0, Acquire = 1, Release = 2, Arm = 3, SetOff = 4, Nat = 5, Relearn = 6, Mark = 7 };

/* A command word: [sequence:40][op:8][lane:16]. The sequence starts at 1 and makes
 * every word differ from the one before and from the mailbox's first value 0, so
 * "cmd != last seen" is the worker's test; its last seen starts at 0. */
static inline uint64_t el_word(uint64_t seq, ElOp op, uint16_t lane)
{
    return seq << 24 | static_cast<uint64_t>(op) << 16 | lane;
}
static inline ElOp el_op(uint64_t w) { return static_cast<ElOp>((w >> 16) & 0xff); }
static inline uint16_t el_lane(uint64_t w) { return static_cast<uint16_t>(w & 0xffff); }

/* The two words on lines of their own: cmd is read by the worker every pass and
 * written by the main lcore only at a change, so its line stays shared; ack is
 * the worker's. */
struct ElMailbox {
    alignas(RTE_CACHE_LINE_SIZE) std::atomic<uint64_t> cmd{0};
    alignas(RTE_CACHE_LINE_SIZE) std::atomic<uint64_t> ack{0};
};

/* The lanes a worker owns, in lane order, and the one it polls next. Worker-local. */
struct ElLaneSet {
    Lane *lane[EL_MAX_LANES + 1];   /* a whole group's lanes and the worker's own queue (--el-rss) */
    unsigned n = 0;
    unsigned cur = 0;

    void add(Lane *l)
    {
        unsigned i = n;
        while (i > 0 && lane[i - 1]->id > l->id) {
            lane[i] = lane[i - 1];
            i--;
        }
        lane[i] = l;
        n++;
        cur = 0;
    }
    bool remove(const Lane *l)
    {
        for (unsigned i = 0; i < n; i++) {
            if (lane[i] != l)
                continue;
            for (unsigned k = i + 1; k < n; k++)
                lane[k - 1] = lane[k];
            n--;
            cur = 0;
            return true;
        }
        return false;
    }
    /* The next lane in turn. n > 0. */
    Lane *next()
    {
        Lane *l = lane[cur];
        cur = cur + 1 == n ? 0 : cur + 1;
        return l;
    }
};

/* Controller side (the main lcore). */
static inline void el_ctl_send(ElMailbox &mb, uint64_t word)
{
    mb.cmd.store(word, std::memory_order_release);
}
static inline bool el_ctl_acked(const ElMailbox &mb, uint64_t word)
{
    return mb.ack.load(std::memory_order_acquire) == word;
}

/* The worker of a group that serves lane idx when `cores` of the group's L cores
 * are active (cores divides L): core idx mod cores. Growing from c to 2c cores
 * moves half of each core's lanes to a new core and leaves the rest in place. */
static inline unsigned el_core_of_lane(unsigned idx, unsigned cores)
{
    return idx % cores;
}

/* ── the application side (elastic.cpp) ─────────────────────────────────── */

/* After lane_skip_init: builds the lanes (each takes over its worker's
 * --sn-recovery state), the mailboxes and the starting ownership. */
int elastic_init(AppState &st);
/* Worker entry point with --elastic (rte_eal_remote_launch). */
int elastic_loop(void *arg);
/* The main lcore, once per monitor pass: runs the --reconf steps that are due.
 * now: the TSC. */
void elastic_ctl_tick(AppState &st, uint64_t now);
/* The main lcore, after the workers stopped: the hand-over summary line. */
void elastic_report(AppState &st);
