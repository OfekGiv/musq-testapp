/* Threaded model test of the elastic layout (src/elastic.hpp, elastic_lane.hpp,
 * elastic_ctl.hpp) without a NIC.
 *
 * Worker threads run the loop shape of elastic_loop on the real Lane / mailbox /
 * gate code and the real placement code (src/snrec.hpp), with the PMD mocked as
 * in sn_model.cpp. The controller thread runs the real step sequences of
 * elastic_ctl.hpp against a mocked NIC (a "bucket" is a flag that lets a group's
 * RX queues deliver) and, all the time, hands lanes from worker to worker at
 * random: single moves, and whole changes of the core count, parking included.
 *
 * Part 1, hand-overs (S1). Checked:
 *  - a lane is never in two threads at once (a flag around every burst and every
 *    mocked PMD call), and under ThreadSanitizer (run.sh builds a second binary)
 *    no access to a Lane, its buffer or its ring is unordered: the mailbox's
 *    release / acquire pair is the only thing ordering them;
 *  - every mbuf is sent or freed exactly once;
 *  - with --sn-recovery every ring slot is empty or holds the packet whose SN is
 *    that slot, across any number of hand-overs, with losses and refusals;
 *  - without it and without loss, lane i's k-th slot holds SN k * L + i: the lane's
 *    fill count travels with the lane too.
 *
 * Part 2, group steps (S2). Two SAs, A and B. Checked, beside the above:
 *  - a ring both SAs feed forwards both (nothing of the other SA is freed);
 *  - after an align step every lane of the ring has the same offset, and from the
 *    slot where a lane took it on, every slot is empty or holds the packet of the
 *    ring's SA whose SN row + offset is that slot: the ring is in SN order again;
 *  - a ring that B's bucket is moved to starts in step: that holds from its very
 *    first slot;
 *  - with the strict gate the new ring sends nothing of B before the old ring has
 *    sent or freed everything it had of B;
 *  - a hold that ends early, and lanes whose first packets straddle the SN's 32-bit
 *    wrap, leave the ring forwarding by fill count, and a later align step brings
 *    it into step;
 *  - a flow that is alone on its ring and moves away leaves that ring idle. The
 *    mocked PMD completes slots as the real one does: a lane's up to its last
 *    COMP_N-th slot (mu_sq), or the ring's up to the last COMP_N-th row that all
 *    its lanes have filled (a software-shared SQ). So the ring reports its drain
 *    only because every lane posts the same pad behind its mark, and the lanes'
 *    offsets are equal afterwards; without the pad (the control) it must not report.
 *
 * Part 3, the RSS fallback (S3). One SA on one ring, and every worker's own queue (a Lane with `plain` set). The
 * mocked NIC's gate sends the flow's packets to the ring's lanes (by SN), then to the own queues (by a hash of
 * the packet's flow), then to the ring again; the controller runs el_ctl_to_rss and el_ctl_to_ring at those
 * points, each with a backlog on the side the flow leaves. Checked, beside the above:
 *  - every packet is sent or freed once across both switches, and an own queue sends in arrival order;
 *  - the ring's lanes are released only after they reported their drain, and the own queues likewise;
 *  - with the strict gate no packet goes out on an own queue while the ring still has one of before the
 *    switch, and none on the ring after the way back while an own queue still has one;
 *  - the ring is in step from its first slot after the way back, and its slots of before the switch are as
 *    they were placed.
 *
 * Build and run: test/model/run.sh */
#include <rte_byteorder.h>
#include <rte_cycles.h>
#include <rte_ethdev.h>
#include <rte_flow.h>
#include <rte_mbuf.h>
#include <rte_pause.h>

#include "app.hpp"
#include "lane_epoch.hpp"
#include "work.hpp"

#include <atomic>
#include <chrono>
#include <cinttypes>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <thread>
#include <vector>

constexpr int64_t EMPTY = -1;
constexpr uint32_t SPI_A = 0x1000, SPI_B = 0x2000;
constexpr size_t NEVER = SIZE_MAX;
constexpr unsigned MAX_GROUPS = 2;

struct Pkt {
    struct rte_mbuf mb; /* first: an mbuf pointer is the Pkt */
    uint8_t data[64];
    int64_t sn;         /* the SN on the wire (32 bits) */
    uint8_t sa;         /* 0 = A, 1 = B */
    bool b_old;         /* a packet of B steered to the old ring, before the move */
    bool b_new;         /* one steered to the new ring */
    uint8_t phase;      /* part 3: 0 = to the ring before the switch, 1 = to an own queue, 2 = to the ring after
                         * the way back; 0xff = not that test */
    std::atomic<uint8_t> state; /* 0 live, 1 sent, 2 freed */
};

/* One lane's side of the mocked PMD and of the test: its ring slots, its RX queue, its random numbers. All of it
 * is touched by the lane's owner alone, as the Lane itself. */
struct LaneSide {
    std::vector<int64_t> slot;
    std::vector<uint8_t> slot_sa;
    std::deque<Pkt *> rxq;
    uint64_t prng = 1;
    std::atomic<int> in_use{0}; /* the check: a thread is working on the lane */
    uint64_t taken = 0;         /* packets taken from rxq */
    uint64_t old_end = 0;       /* rxq entries up to the last b_old packet: what the RX ring holds at the mark */
    size_t strict_from = 0;     /* ring slots from here on were posted under the lane's present offset */
    std::atomic<uint64_t> nslots{0}; /* slot.size(), for the lanes of the same ring to read */
    std::atomic<bool> late{false}; /* this lane's RX queue delivers only once the test says so */
    /* The RX queue delivers its first `cap` packets only: the controller raises the caps step by step, so its
     * steps happen at set points of every lane's traffic, whatever the scheduling. */
    std::atomic<uint64_t> cap{UINT64_MAX};
    uint64_t size0 = 0;         /* packets in rxq at the start */
};

static std::vector<LaneSide> g_side;
static std::atomic<uint64_t> g_errors{0};
static std::atomic<bool> g_refuse{true};
static double g_refuse_tx = 0, g_refuse_skip = 0;
static std::atomic<bool> g_feed[MAX_GROUPS];    /* the mocked NIC: the group's RX queues deliver */
static std::atomic<int64_t> g_b_old_live{0};    /* B's packets of before the move, not yet sent or freed */
static std::atomic<bool> g_strict{false};       /* the check of the strict gate is on */
/* part 3: packets of phase 0 and of phase 1 not yet sent or freed, and the two strict checks */
static std::atomic<int64_t> g_p0_live{0}, g_p1_live{0};
static std::atomic<bool> g_strict_rss{false}, g_strict_ring{false};

int32_t rte_flow_dynf_metadata_offs = offsetof(struct rte_mbuf, dynfield1);
uint64_t rte_flow_dynf_metadata_mask = 1ULL << 40;

#define FAIL(...)                                                                                                    \
    do {                                                                                                             \
        if (g_errors.fetch_add(1) < 12) {                                                                            \
            printf("    FAIL: ");                                                                                    \
            printf(__VA_ARGS__);                                                                                     \
            printf("\n");                                                                                            \
        }                                                                                                            \
    } while (0)

/* A scope in which the lane must belong to this thread alone. */
struct Use {
    LaneSide &s;
    unsigned q;
    explicit Use(unsigned lane) : s(g_side[lane]), q(lane)
    {
        if (s.in_use.fetch_add(1) != 0)
            FAIL("lane %u is in two threads at once", q);
    }
    ~Use() { s.in_use.fetch_sub(1); }
};

static double draw(LaneSide &s)
{
    return static_cast<double>(xorshift64s(s.prng) >> 11) / 9007199254740992.0;
}

static uint16_t accept(LaneSide &s, uint16_t want, double refuse)
{
    if (!g_refuse.load(std::memory_order_relaxed) || refuse <= 0 || want == 0 || draw(s) >= refuse)
        return want;
    return static_cast<uint16_t>(draw(s) * want); /* 0 .. want - 1 */
}

static uint16_t mock_tx_burst(uint16_t, uint16_t q, struct rte_mbuf **m, uint16_t n)
{
    LaneSide &s = g_side[q];
    const uint16_t k = accept(s, n, g_refuse_tx);
    for (uint16_t i = 0; i < k; i++) {
        Pkt *p = reinterpret_cast<Pkt *>(m[i]);
        if (p->b_new && g_strict.load(std::memory_order_relaxed) && g_b_old_live.load(std::memory_order_acquire) != 0)
            FAIL("strict gate: the new ring sent SN %" PRId64 " while the old ring still had packets of the flow", p->sn);
        if (p->phase == 1 && g_strict_rss.load(std::memory_order_relaxed) && g_p0_live.load(std::memory_order_acquire) != 0)
            FAIL("strict gate: an own queue sent SN %" PRId64 " while the ring still had packets of before the switch", p->sn);
        if (p->phase == 2 && g_strict_ring.load(std::memory_order_relaxed) && g_p1_live.load(std::memory_order_acquire) != 0)
            FAIL("strict gate: the ring sent SN %" PRId64 " while an own queue still had packets", p->sn);
        if (p->state.exchange(1) != 0)
            FAIL("mbuf sent twice or after a free (SN %" PRId64 ")", p->sn);
        if (p->b_old)
            g_b_old_live.fetch_sub(1, std::memory_order_release);
        if (p->phase == 0)
            g_p0_live.fetch_sub(1, std::memory_order_release);
        else if (p->phase == 1)
            g_p1_live.fetch_sub(1, std::memory_order_release);
        s.slot.push_back(p->sn);
        s.slot_sa.push_back(p->sa);
    }
    s.nslots.store(s.slot.size(), std::memory_order_release);
    return k;
}

static int mock_tx_skip(uint16_t, uint16_t q, uint16_t n)
{
    LaneSide &s = g_side[q];
    const uint16_t k = accept(s, n, g_refuse_skip);
    for (uint16_t i = 0; i < k; i++) {
        s.slot.push_back(EMPTY);
        s.slot_sa.push_back(0);
    }
    s.nslots.store(s.slot.size(), std::memory_order_release);
    return k;
}

static int mock_descriptor_status(uint16_t, uint16_t, uint16_t)
{
    return 0;
}

static void mock_free(struct rte_mbuf *m)
{
    Pkt *p = reinterpret_cast<Pkt *>(m);
    if (p->state.exchange(2) != 0)
        FAIL("mbuf freed twice or after it was sent (SN %" PRId64 ")", p->sn);
    if (p->b_old)
        g_b_old_live.fetch_sub(1, std::memory_order_release);
    if (p->phase == 0)
        g_p0_live.fetch_sub(1, std::memory_order_release);
    else if (p->phase == 1)
        g_p1_live.fetch_sub(1, std::memory_order_release);
}

TxSkipFn g_lane_tx_skip = mock_tx_skip;

/* The TX mark: the lane's slots so far. As in the PMD, a completion is asked for on every COMP_N-th slot only:
 * of the lane (mu_sq), so the NIC is known to have sent up to the lane's last multiple of COMP_N; or of the ring
 * (a software-shared SQ, g_ring_comp), which completes only the rows that every lane has filled. */
constexpr uint64_t COMP_N = 16;
constexpr uint32_t DRAIN_PAD = 2 * COMP_N; /* --el-drain-pad in the model */
static bool g_ring_comp = false;
static unsigned g_ring_lanes = 4;

void lane_tx_mark(uint16_t, uint16_t q, unsigned, unsigned, uint64_t, LaneTxMark *m)
{
    *m = LaneTxMark{};
    m->target = g_side[q].slot.size();
}

bool lane_tx_passed(uint16_t, uint16_t q, LaneTxMark *m)
{
    uint64_t rows = g_side[q].slot.size();
    if (g_ring_comp) {
        const unsigned first = q / g_ring_lanes * g_ring_lanes;
        for (unsigned j = first; j < first + g_ring_lanes; j++)
            rows = RTE_MIN(rows, g_side[j].nslots.load(std::memory_order_acquire));
    }
    return rows / COMP_N * COMP_N >= m->target;
}

#define rte_eth_tx_burst mock_tx_burst
#define rte_eth_tx_descriptor_status mock_descriptor_status
#define rte_pktmbuf_free mock_free
#include "snrec.hpp"
#include "elastic_lane.hpp"
#include "elastic_ctl.hpp"
#undef rte_eth_tx_burst
#undef rte_eth_tx_descriptor_status
#undef rte_pktmbuf_free

enum class Step : uint8_t {
    None,       /* part 1: hand-overs only, one SA */
    Shared,     /* A and B on one ring; B ends; relearn + align */
    Realign,    /* one SA; the guard trips under refusals; they stop; align */
    Move,       /* A and B on ring 0; B's bucket moves to ring 1; then ring 0 learns again and aligns */
    Lone,       /* B alone and by SN on ring 0; its bucket moves to ring 1, ring 0 is left idle */
    Rss,        /* B alone and by SN on ring 0; the group turns to RSS over the workers' own queues, and back */
};

struct Case {
    const char *name = "";
    unsigned lanes = 4;
    uint64_t sns = 400000;
    double loss = 0;
    double nf_drop = 0;
    double refuse_tx = 0, refuse_skip = 0;
    bool recovery = true;
    bool accumulate = true;
    Step step = Step::None;
    bool strict = false;        /* Move: the strict gate */
    bool short_hold = false;    /* Move: one lane of the new ring gets its packets late and the hold is short */
    bool wrap = false;          /* Move: B's SNs wrap at 2^32 just as its bucket moves */
    bool no_drain_pad = false;  /* Lone: the control, the marked lanes post no pad */
    bool ring_comp = false;     /* the mocked completions are the ring's (a software-shared SQ), not each lane's */
};

static std::vector<Pkt *> g_pkts;

static Pkt *make_pkt(uint64_t sn, uint8_t sa)
{
    Pkt *p = new Pkt();
    memset(&p->mb, 0, sizeof(p->mb));
    memset(p->data, 0, sizeof(p->data));
    p->mb.buf_addr = p->data;
    p->mb.data_len = 64;
    p->mb.pkt_len = 64;
    p->data[12] = 0x08;
    p->data[14] = 0x45;
    p->data[23] = 50;
    const uint32_t spi_be = rte_cpu_to_be_32(sa ? SPI_B : SPI_A), sn_be = rte_cpu_to_be_32(static_cast<uint32_t>(sn));
    memcpy(p->data + 34, &spi_be, 4);
    memcpy(p->data + 38, &sn_be, 4);
    p->sn = static_cast<int64_t>(sn & 0xffffffffULL);
    p->sa = sa;
    p->b_old = p->b_new = false;
    p->phase = 0xff;
    p->state.store(0);
    g_pkts.push_back(p);
    return p;
}

struct Shared {
    Lane *lanes = nullptr;
    ElMailbox *mbox = nullptr;
    ElLaneSet *start = nullptr;
    std::atomic<uint64_t> left{0};   /* packets still in the RX queues */
    std::atomic<bool> stop{false};
    std::atomic<uint64_t> bursts{0};
};

static void worker(Shared &sh, unsigned widx, const Case &c)
{
    ElMailbox &mb = sh.mbox[widx];
    ElLaneSet set = sh.start[widx];
    ElSide side;
    WorkerStats s;
    uint64_t now = 1000000 + widx, passes = 0;
    const uint32_t drain = c.no_drain_pad ? 0 : DRAIN_PAD;
    struct rte_mbuf *pkts[MAX_BURST];
    uint64_t pos[MAX_BURST];
    const auto flush = [&](Lane &ln) {
        Use use(ln.id);
        if (c.recovery && !ln.plain)
            sn_flush(ln.snr, s, 0, ln.txbuf, now);
    };
    const auto rx_backlog = [&](const Lane &ln) -> uint32_t {
        const LaneSide &ls = g_side[ln.id];
        return ls.old_end > ls.taken ? static_cast<uint32_t>(ls.old_end - ls.taken) : 0;
    };
    uint64_t seen = 0; /* the mailbox's first value, not its current one: a command may be waiting already */
    while (!sh.stop.load(std::memory_order_acquire)) {
        const uint64_t cmd = mb.cmd.load(std::memory_order_acquire);
        if (cmd != seen) {
            /* a SET_OFF that changes the lane's offset or brings it back to SN placement: the slots from here
             * on are under the new offset (the lane is this worker's, the SET_OFF goes to its owner) */
            const bool set_off = el_op(cmd) == ElOp::SetOff;
            Lane *l = &sh.lanes[el_lane(cmd)];
            size_t slots = 0;
            int64_t off = 0;
            bool degraded = false;
            if (set_off) {
                /* an open lane sends its buffer first (as the command will): those slots are old ones */
                if (l->gate != ElGate::Waiting)
                    flush(*l);
                slots = g_side[l->id].slot.size();
                off = l->snr.off;
                degraded = l->snr.degraded;
            }
            el_worker_cmd(mb, cmd, set, side, sh.lanes, s, 0, now, flush, rx_backlog);
            if (set_off && !l->snr.degraded && !l->snr.resync && (degraded || l->snr.off != off))
                g_side[l->id].strict_from = slots;
            seen = cmd;
        }
        now += 300;
        if ((++passes & 31) == 0) { /* the tick */
            bool reported = false;
            for (unsigned i = 0; i < set.n; i++) {
                Lane &ln = *set.lane[i];
                if (c.recovery && c.accumulate && !ln.plain) {
                    Use use(ln.id);
                    sn_flush(ln.snr, s, 0, ln.txbuf, now);
                }
                if (side.special)
                    reported |= el_lane_report(ln);
            }
            if (reported)
                side.recount(set);
        }
        if (set.n == 0) {
            std::this_thread::yield();
            continue;
        }
        /* one burst of a lane, as elastic_loop does it */
        Lane &ln = *set.next();
        LaneSide &ls = g_side[ln.id];
        uint16_t nb = 0;
        {
            Use use(ln.id);
            const uint16_t burst = static_cast<uint16_t>(1 + static_cast<unsigned>(draw(ls) * 64));
            const bool feed = g_feed[ln.group].load(std::memory_order_acquire) && !ls.late.load(std::memory_order_acquire);
            const uint64_t cap = ls.cap.load(std::memory_order_relaxed);
            while (feed && nb < burst && ls.taken + nb < cap && !ls.rxq.empty()) {
                pkts[nb++] = &ls.rxq.front()->mb;
                ls.rxq.pop_front();
            }
            ls.taken += nb;
        }
        sh.bursts.fetch_add(1, std::memory_order_relaxed);
        if (nb == 0) {
            if (side.special && ln.watch != ElWatch::None && el_lane_watch(ln, s, 0, c.lanes, 0, now, drain, flush))
                side.recount(set);
            continue;
        }
        sh.left.fetch_sub(nb, std::memory_order_relaxed);
        ln.rx_pkts += nb;
        {
            Use use(ln.id);
            for (uint16_t i = 0; i < nb; i++) {
                if (c.nf_drop > 0 && draw(ls) < c.nf_drop) {
                    mock_free(pkts[i]);
                    pkts[i] = nullptr;
                }
            }
            if (c.recovery && !ln.plain) {
                sn_classify(ln.snr, s, pkts, nb, pos);
                if (side.special && ln.gate == ElGate::Armed) {
                    if (el_lane_first_burst(ln, s, 0, pkts, pos, nb, now)) {
                        set.remove(&ln);
                        side.held.add(&ln);
                        side.recount(set);
                    }
                    continue;
                }
                sn_place(ln.snr, s, 0, ln.txbuf, pkts, pos, nb, c.accumulate, 32, now);
            } else {
                /* the lane's fill count: what the PMD accepted so far */
                uint16_t o = 0;
                for (uint16_t i = 0; i < nb; i++)
                    if (pkts[i] != nullptr)
                        pkts[o++] = pkts[i];
                const uint16_t sent = o ? mock_tx_burst(0, ln.txbuf.queue_id, pkts, o) : 0;
                for (uint16_t i = sent; i < o; i++)
                    mock_free(pkts[i]);
            }
        }
        if (side.special && ln.watch != ElWatch::None && el_lane_watch(ln, s, 0, c.lanes, nb, now, drain, flush))
            side.recount(set);
    }
    /* stopped: refusals are off by now, send what the lanes still hold */
    for (unsigned k = 0; k < 2; k++) {
        const ElLaneSet &lset = k == 0 ? set : side.held;
        for (unsigned i = 0; i < lset.n; i++) {
            Use use(lset.lane[i]->id);
            if (c.recovery && !lset.lane[i]->plain)
                sn_flush(lset.lane[i]->snr, s, 0, lset.lane[i]->txbuf, now + 1000000);
        }
    }
}

static bool wait_ack(const ElMailbox &mb, uint64_t word)
{
    for (uint64_t spins = 0; !el_ctl_acked(mb, word); spins++) {
        if (spins > 200000000ULL)
            return false;
        std::this_thread::yield();
    }
    return true;
}

/* The steps' surroundings in the model (elastic_ctl.hpp). */
struct ModelEnv {
    Shared &sh;
    std::vector<int> &own;
    unsigned lanes_per_group;
    uint64_t &seq;
    Lane *lanes() { return sh.lanes; }
    unsigned L() const { return lanes_per_group; }
    int owner(unsigned lane) const { return own[lane]; }
    bool cmd(int worker, ElOp op, unsigned lane)
    {
        const uint64_t w = el_word(++seq, op, static_cast<uint16_t>(lane));
        el_ctl_send(sh.mbox[worker], w);
        return wait_ack(sh.mbox[worker], w);
    }
    uint64_t now() const
    {
        return static_cast<uint64_t>(std::chrono::duration_cast<std::chrono::microseconds>(
                                         std::chrono::steady_clock::now().time_since_epoch()).count());
    }
    void pause() const { std::this_thread::yield(); }
    int nic_point(unsigned, unsigned group, uint64_t *ns)
    {
        *ns = 0;
        g_feed[group].store(true, std::memory_order_release);
        return 0;
    }
    void settle() const {}
    /* part 3: the workers' own queues come after the lanes; the gate lets the next phase's packets arrive (the
     * caps below); a lane goes from its owner to `to`, either of them nobody */
    unsigned first_plain = 0;
    std::vector<uint64_t> *gate_caps = nullptr; /* [0]: the caps the own queues get at the gate to RSS */
    uint64_t handed = 0;
    unsigned plain0() const { return first_plain; }
    int nic_gate(unsigned, bool rss, uint64_t *ns)
    {
        *ns = 0;
        for (unsigned i = 0; i < lanes_per_group; i++) {
            if (rss)
                g_side[first_plain + i].cap.store((*gate_caps)[i], std::memory_order_release);
            else
                g_side[i].cap.store(UINT64_MAX, std::memory_order_release);
        }
        return 0;
    }
    bool hand(unsigned lane, int to)
    {
        const int from = own[lane];
        if (from == to)
            return true;
        if (from >= 0 && !cmd(from, ElOp::Release, lane))
            return false;
        own[lane] = -1;
        if (to >= 0 && !cmd(to, ElOp::Acquire, lane))
            return false;
        own[lane] = to;
        handed++;
        return true;
    }
};

static const char *g_only = nullptr; /* run only the cases whose name has this in it (the second argument) */
static bool g_verbose = false;

static bool run_case(const Case &c)
{
    if (g_only != nullptr && strstr(c.name, g_only) == nullptr)
        return true;
    const uint64_t errors0 = g_errors.load();
    const bool lone = c.step == Step::Lone, rss = c.step == Step::Rss;
    const unsigned L = c.lanes, G = c.step == Step::Move || lone ? 2 : 1, n = G * L;
    const unsigned total = rss ? 2 * n : n; /* part 3: behind the lanes, every worker's own queue */
    const uint8_t log_n = static_cast<uint8_t>(__builtin_ctz(L));
    Shared sh;
    std::vector<Lane> lanes(total);
    std::vector<ElMailbox> mbox(n);
    std::vector<ElLaneSet> start(n);
    g_side = std::vector<LaneSide>(total);
    g_p0_live.store(0);
    g_p1_live.store(0);
    g_strict_rss.store(false);
    g_strict_ring.store(false);
    g_ring_comp = c.ring_comp;
    g_ring_lanes = L;
    g_refuse_tx = c.refuse_tx;
    g_refuse_skip = c.refuse_skip;
    g_refuse.store(true);
    g_strict.store(false);
    g_b_old_live.store(0);
    g_feed[0].store(true);
    g_feed[1].store(false);
    sh.lanes = lanes.data();
    sh.mbox = mbox.data();
    sh.start = start.data();
    uint64_t seed = 0x9E3779B97F4A7C15ULL ^ (c.sns + L + static_cast<unsigned>(c.step) * 131 + c.strict * 17 + c.wrap * 5);
    for (unsigned j = 0; j < n; j++) {
        Lane &ln = lanes[j];
        ln.id = ln.rxq = static_cast<uint16_t>(j);
        ln.group = static_cast<uint16_t>(j / L);
        ln.idx = static_cast<uint16_t>(j % L);
        ln.txbuf.queue_id = static_cast<uint16_t>(j);
        ln.snr.on = c.recovery;
        ln.snr.log_n = log_n;
        ln.snr.lane = static_cast<uint16_t>(j % L);
        ln.snr.share = true;
        if (c.step == Step::Realign) {
            /* the overload guard, in the workers' pass clock (300 a pass) */
            ln.snr.guard_tsc = 30000;
            ln.snr.retry_tsc = 3000;
        }
        g_side[j].prng = seed + 7919 * (j + 1);
    }
    for (unsigned j = n; j < total; j++) {
        Lane &ln = lanes[j];
        ln.id = ln.rxq = static_cast<uint16_t>(j);
        ln.group = static_cast<uint16_t>((j - n) / L);
        ln.idx = static_cast<uint16_t>((j - n) % L);
        ln.plain = true;
        ln.txbuf.queue_id = static_cast<uint16_t>(j);
        g_side[j].prng = seed + 7919 * (j + 1);
        g_side[j].cap.store(0); /* nothing arrives there until the gate turns */
    }
    const auto rnd = [&]() { return static_cast<double>(xorshift64s(seed) >> 11) / 9007199254740992.0; };
    /* The packets. A: SNs 0 .., on ring 0 all the time. B: from b0, on ring 0 while it shares it (b_old), then
     * gone (Shared) or on ring 1 (Move, b_new). Each lane's RX queue has its packets in arrival order. */
    uint64_t made = 0;
    /* Lone: no A; B starts at SN 0, so ring 0 places it by SN from its first packet */
    const uint64_t a_sns = lone || rss ? 0 : c.sns;
    const uint64_t b_old_sns = c.step == Step::Shared || c.step == Step::Move ? c.sns / 3 : lone ? c.sns / 2 : 0;
    const uint64_t b_new_sns = c.step == Step::Move || lone ? c.sns / 2 : 0;
    const uint64_t b0 = lone ? 0 : c.wrap ? (1ULL << 32) - b_old_sns - 2 : 3000000000ULL;
    uint64_t a = 0, b = 0;
    while (a < a_sns || b < b_old_sns) {
        const bool take_b = b < b_old_sns && (a >= a_sns || rnd() < 0.5);
        const uint64_t sn = take_b ? b0 + b++ : a++;
        if (c.loss > 0 && rnd() < c.loss)
            continue;
        Pkt *p = make_pkt(sn, take_b);
        p->b_old = take_b;
        LaneSide &ls = g_side[sn & (L - 1)];
        ls.rxq.push_back(p);
        if (take_b) {
            ls.old_end = ls.rxq.size();
            g_b_old_live.fetch_add(1);
        }
        made++;
    }
    for (uint64_t k = 0; k < b_new_sns; k++) {
        const uint64_t sn = b0 + b_old_sns + k;
        if (c.loss > 0 && rnd() < c.loss)
            continue;
        Pkt *p = make_pkt(sn, 1);
        p->b_new = true;
        g_side[L + (sn & (L - 1))].rxq.push_back(p);
        made++;
    }
    /* Part 3: SA A from SN 0. A third of it reaches the ring's lanes (by SN), the next third the workers' own
     * queues (by a hash of the packet's flow, 64 flows), the last third the ring again. p0[j]: lane j's packets of
     * before the switch, which is what its RX ring may hold at the mark. */
    std::vector<uint64_t> p0(L, 0), own_caps(L, 0);
    uint64_t made0 = 0, made1 = 0;
    for (uint64_t sn = 0; rss && sn < c.sns; sn++) {
        if (c.loss > 0 && rnd() < c.loss)
            continue;
        const uint8_t ph = sn < c.sns / 3 ? 0 : sn < 2 * c.sns / 3 ? 1 : 2;
        Pkt *p = make_pkt(sn, 0);
        p->phase = ph;
        if (ph == 1) {
            const uint64_t flow = (sn * 0x9E3779B97F4A7C15ULL >> 40) % 64;
            g_side[n + static_cast<unsigned>(flow * 2654435761ULL >> 7) % L].rxq.push_back(p);
            g_p1_live.fetch_add(1);
            made1++;
        } else {
            LaneSide &ls = g_side[sn & (L - 1)];
            ls.rxq.push_back(p);
            if (ph == 0) {
                p0[sn & (L - 1)]++;
                ls.old_end = ls.rxq.size();
                g_p0_live.fetch_add(1);
                made0++;
            }
        }
        made++;
    }
    for (unsigned j = n; j < total; j++)
        g_side[j].old_end = g_side[j].rxq.size();
    sh.left.store(made);
    for (unsigned j = 0; j < total; j++)
        g_side[j].size0 = g_side[j].rxq.size();
    /* start: each group's first core has all its lanes, the others are parked; nobody has an own queue */
    std::vector<int> owner(total, -1);
    for (unsigned j = 0; j < n; j++) {
        owner[j] = static_cast<int>((j / L) * L);
        start[owner[j]].add(&lanes[j]);
    }
    if (c.short_hold)
        g_side[L + L - 1].late.store(true);

    std::vector<std::thread> threads;
    for (unsigned w = 0; w < n; w++)
        threads.emplace_back(worker, std::ref(sh), w, std::cref(c));

    /* the controller: this thread */
    uint64_t seq = 0, moves = 0, ctl_prng = seed ^ 0x5851F42D4C957F2DULL;
    bool lost = false;
    ModelEnv env{sh, owner, L, seq};
    env.first_plain = n;
    env.gate_caps = &own_caps;
    const auto move = [&](unsigned lane, unsigned to) {
        const int from = owner[lane];
        if (from < 0 || from == static_cast<int>(to) || lost) /* (a lane at rest stays there) */
            return;
        if (!env.cmd(from, ElOp::Release, lane)) {
            FAIL("worker %d never released lane %u", from, lane);
            lost = true;
            return;
        }
        if (!env.cmd(static_cast<int>(to), ElOp::Acquire, lane)) {
            FAIL("worker %u never took lane %u", to, lane);
            lost = true;
            return;
        }
        owner[lane] = static_cast<int>(to);
        moves++;
    };
    /* random hand-overs inside the groups until done() */
    const auto churn = [&](auto &&done) {
        const auto t0 = std::chrono::steady_clock::now();
        while (!done() && sh.left.load(std::memory_order_relaxed) != 0 && !lost) {
            if (std::chrono::steady_clock::now() - t0 > std::chrono::seconds(120)) {
                FAIL("the run made no progress for 120 s (%" PRIu64 " packets left)", sh.left.load());
                lost = true;
                break;
            }
            const uint64_t r = xorshift64s(ctl_prng);
            const unsigned g = static_cast<unsigned>((r >> 4) % G);
            if ((r & 7) == 0) {
                /* a change of the core count: 1, 2, .., L cores, lane idx to core idx mod cores */
                const unsigned cores = 1u << ((r >> 8) % (log_n + 1));
                for (unsigned idx = 0; idx < L; idx++)
                    move(g * L + idx, g * L + el_core_of_lane(idx, cores));
            } else {
                move(g * L + static_cast<unsigned>((r >> 8) % L), g * L + static_cast<unsigned>((r >> 24) % L));
            }
            /* let the workers run a little between changes */
            const uint64_t until = sh.bursts.load(std::memory_order_relaxed) + 1 + (r >> 40) % 24;
            while (sh.bursts.load(std::memory_order_relaxed) < until && sh.left.load(std::memory_order_relaxed) != 0)
                std::this_thread::yield();
        }
    };
    /* every lane of a ring may deliver `share` of its packets */
    double share_now[MAX_GROUPS] = {1.0, 1.0};
    const auto allow = [&](unsigned g, double share) {
        share_now[g] = share;
        for (unsigned j = g * L; j < g * L + L; j++)
            g_side[j].cap.store(share >= 1.0 ? UINT64_MAX
                                             : static_cast<uint64_t>(static_cast<double>(g_side[j].size0) * share));
    };
    /* an align step until every lane of the group is in step (a refused skip, a lane without a packet yet) */
    unsigned align_tries = 0;
    const auto align = [&](unsigned g, bool relearn) {
        for (unsigned t = 0; t < 400 && !lost && align_tries < 4000; t++) {
            align_tries++;
            const ElInStep r = el_ctl_align(env, g, relearn && t == 0, 20000);
            if (g_verbose && t < 6)
                printf("    align ring %u try %u: %u of %u lanes in step, %u reported, offset %" PRId64 ", spread %" PRId64
                       "%s\n", g, t, r.lanes, r.owned, r.reported, r.off == SN_NO_OFF ? 0 : r.off, r.spread,
                       r.apart ? " (apart)" : "");
            if (!r.answered) {
                FAIL("a worker did not answer an align command");
                lost = true;
                return false;
            }
            if (r.lanes == L)
                return true;
            if (r.apart)
                relearn = true, t = static_cast<unsigned>(-1); /* learn the SA again and start over */
            if (sh.left.load(std::memory_order_relaxed) == 0)
                break;
            /* a lane that used up what it may deliver before the command reached it has no packet to learn
             * from: a little more for every lane of the ring, each time round */
            if (share_now[g] < 1.0)
                allow(g, share_now[g] + 0.02 > 1.0 ? 1.0 : share_now[g] + 0.02);
            const uint64_t until = sh.bursts.load(std::memory_order_relaxed) + 64;
            while (sh.bursts.load(std::memory_order_relaxed) < until && sh.left.load(std::memory_order_relaxed) != 0)
                std::this_thread::yield();
        }
        return false;
    };
    /* hand lanes over until every lane has delivered what it may */
    const auto run_out = [&]() {
        uint64_t rest = 0;
        for (unsigned j = 0; j < n; j++) {
            /* a ring that no bucket points to yet delivers nothing */
            const uint64_t cap = g_feed[j / L].load() ? g_side[j].cap.load() : 0;
            rest += g_side[j].size0 - (cap < g_side[j].size0 ? cap : g_side[j].size0);
        }
        churn([&sh, rest]() { return sh.left.load(std::memory_order_relaxed) <= rest; });
    };
    bool in_step[MAX_GROUPS] = {c.step == Step::None && c.recovery, false};
    unsigned ring_lanes = 0;
    bool apart_seen = false, lone_drained = false;
    /* part 3: hand lanes over until all but `rest` packets have been taken from the RX queues */
    const auto until_left = [&](uint64_t rest) {
        churn([&sh, rest]() { return sh.left.load(std::memory_order_relaxed) <= rest; });
        while (sh.left.load(std::memory_order_relaxed) > rest && !lost)
            std::this_thread::yield();
    };
    size_t back_from[EL_MAX_LANES] = {};
    switch (c.step) {
    case Step::None:
        break;
    case Step::Shared:
        /* both SAs feed the ring; B's packets end near the middle of every lane's. When they are through, the
         * lanes learn A again and align */
        allow(0, 0.7);
        churn([&]() { return g_b_old_live.load(std::memory_order_acquire) == 0; });
        if (g_b_old_live.load() != 0)
            FAIL("SA B's packets were not through at 70 %% of the lanes' traffic");
        allow(0, 0.72);
        in_step[0] = align(0, true);
        break;
    case Step::Realign:
        /* refusals trip the guard; they stop (the ring has room again) and the lanes align */
        allow(0, 0.5);
        run_out();
        g_refuse.store(false);
        allow(0, 0.52);
        in_step[0] = align(0, false);
        break;
    case Step::Move: {
        allow(0, 0.15);
        run_out();
        allow(0, 0.7);
        allow(1, 0.6);
        g_strict.store(c.strict && !c.short_hold);
        /* a hold of 5 s never ends in the model; the short one ends before the late lane has a packet */
        const ElMoved m = el_ctl_move(env, 0, 0, 1, true, true, c.strict, c.short_hold ? 2000 : 5000000);
        if (!m.answered) {
            FAIL("a worker did not answer a move command");
            lost = true;
            break;
        }
        ring_lanes = m.ring.lanes;
        apart_seen = m.ring.apart;
        if (g_verbose)
            printf("    move: new ring %u of %u lanes in step, %u reported, offset %" PRId64 ", spread %" PRId64 "%s; old "
                   "ring %s\n", m.ring.lanes, m.ring.owned, m.ring.reported, m.ring.off == SN_NO_OFF ? 0 : m.ring.off,
                   m.ring.spread, m.ring.apart ? " (apart)" : "", m.drained ? "drained" : "not drained");
        in_step[1] = m.ring.lanes == L;
        if (c.strict && !c.short_hold && !m.drained)
            FAIL("strict gate: the old ring did not drain");
        g_strict.store(false);
        g_side[L + L - 1].late.store(false);
        if (!in_step[1]) {
            /* the model's old ring holds half its traffic at the mark, so the new one ran to its cap meanwhile */
            allow(1, 0.62);
            in_step[1] = align(1, c.wrap);
        }
        /* the rest of B's packets on ring 0, then ring 0 learns A again and aligns */
        churn([&]() { return g_b_old_live.load(std::memory_order_acquire) == 0; });
        if (g_b_old_live.load() != 0)
            FAIL("SA B's packets on the old ring were not through at 70 %% of its lanes' traffic");
        allow(0, 0.72);
        in_step[0] = align(0, true);
        break;
    }
    case Step::Lone: {
        /* half of ring 0's packets are through; the rest is what its RX rings hold at the mark */
        allow(0, 0.5);
        run_out();
        allow(0, 1.0);
        allow(1, 0.6);
        g_strict.store(!c.no_drain_pad);
        /* with the padding the old ring reports and the 5 s hold never ends; the control's ends after 50 ms */
        const ElMoved m = el_ctl_move(env, 0, 0, 1, true, true, true, c.no_drain_pad ? 50000 : 5000000);
        if (!m.answered) {
            FAIL("a worker did not answer a move command");
            lost = true;
            break;
        }
        ring_lanes = m.ring.lanes;
        in_step[1] = m.ring.lanes == L;
        in_step[0] = true; /* by SN from its first packet; its lanes' offsets part when they pad */
        lone_drained = m.drained;
        g_strict.store(false);
        break;
    }
    case Step::Rss: {
        /* the ring has sent half of what it gets before the switch; the other half is in its RX rings then */
        uint64_t half = 0;
        for (unsigned i = 0; i < L; i++) {
            g_side[i].cap.store(p0[i] / 2);
            half += p0[i] / 2;
            /* at the gate the own queues deliver 70 % of what they will get */
            own_caps[i] = g_side[n + i].size0 * 7 / 10;
        }
        until_left(made - half);
        for (unsigned i = 0; i < L; i++)
            g_side[i].cap.store(p0[i]);
        g_strict_rss.store(c.strict);
        /* a hold of 5 s never ends in the model */
        const ElSwitched a = el_ctl_to_rss(env, 0, true, c.strict, 5000000);
        if (!a.answered || !a.nic_ok) {
            FAIL("to RSS: a worker did not answer");
            lost = true;
            break;
        }
        if (!a.drained || !a.released)
            FAIL("to RSS: the ring did not report its drain (%d) or was not released (%d)", a.drained, a.released);
        for (unsigned i = 0; i < L; i++) {
            if (owner[i] != -1)
                FAIL("to RSS: lane %u still has an owner", i);
            if (owner[n + i] != static_cast<int>(i))
                FAIL("to RSS: worker %u does not hold its own queue", i);
        }
        if (g_p0_live.load() != 0)
            FAIL("to RSS: the ring was released with %" PRId64 " packets of before the switch not sent", g_p0_live.load());
        uint64_t own70 = 0;
        for (unsigned i = 0; i < L; i++)
            own70 += own_caps[i];
        until_left(made - made0 - own70);
        g_strict_rss.store(false);
        /* the way back: the own queues deliver the rest, which is their backlog at the mark */
        for (unsigned i = 0; i < L; i++)
            g_side[n + i].cap.store(UINT64_MAX);
        g_strict_ring.store(c.strict);
        const ElSwitched b = el_ctl_to_ring(env, 0, 1u << (seed % (log_n + 1)), c.strict, 5000000);
        if (!b.answered || !b.nic_ok) {
            FAIL("to the ring: a worker did not answer");
            lost = true;
            break;
        }
        ring_lanes = b.ring.lanes;
        in_step[0] = b.ring.lanes == L;
        if (g_verbose)
            printf("    to the ring: %u of %u lanes in step, %u reported, offset %" PRId64 ", spread %" PRId64 "%s; own "
                   "queues %s\n", b.ring.lanes, b.ring.owned, b.ring.reported, b.ring.off == SN_NO_OFF ? 0 : b.ring.off,
                   b.ring.spread, b.ring.apart ? " (apart)" : "", b.drained ? "empty" : "not empty");
        if (!b.drained || !b.released)
            FAIL("to the ring: the own queues did not report (%d) or were not released (%d)", b.drained, b.released);
        for (unsigned i = 0; i < L; i++) {
            if (owner[n + i] != -1)
                FAIL("to the ring: worker %u still holds its own queue", i);
            if (owner[i] < 0)
                FAIL("to the ring: lane %u has no owner", i);
            back_from[i] = g_side[i].strict_from;
        }
        if (g_p1_live.load() != 0)
            FAIL("to the ring: the own queues were released with %" PRId64 " packets not sent", g_p1_live.load());
        until_left(0);
        g_strict_ring.store(false);
        break;
    }
    }
    for (unsigned g = 0; g < G; g++)
        allow(g, 1.0);
    for (unsigned j = 0; j < total; j++) {
        g_side[j].late.store(false);
        g_side[j].cap.store(UINT64_MAX);
    }
    churn([]() { return false; });
    while (sh.left.load(std::memory_order_relaxed) != 0 && !lost)
        std::this_thread::yield();
    g_refuse.store(false);
    sh.stop.store(true, std::memory_order_release);
    for (std::thread &t : threads)
        t.join();

    /* audit, single threaded */
    uint64_t sent = 0, freed = 0, empty = 0, bad = 0, strict_slots = 0, other_freed = 0;
    if (g_verbose)
        for (unsigned j = 0; j < n; j++)
            printf("    lane %u: offset %" PRId64 "%s%s, posted %" PRIu64 ", %zu slots, in step from %zu, took %" PRIu64
                   " of %" PRIu64 ", last SN seen %" PRIu64 "\n", j, lanes[j].snr.off, lanes[j].snr.degraded ? " fill-count" : "",
                   lanes[j].snr.resync ? " resync" : "", lanes[j].snr.posted, g_side[j].slot.size(), g_side[j].strict_from,
                   g_side[j].taken, g_side[j].size0, lanes[j].snr.last_ext);
    for (unsigned g = 0; g < G; g++) {
        /* the SA the ring serves at the end: A on ring 0, B on ring 1; Lone has only B */
        const uint8_t sa = lone ? 1 : static_cast<uint8_t>(g);
        const bool by_sn = c.recovery && (c.step == Step::None || in_step[g]);
        /* Lone's ring 0 placed B at offset 0 and was then left; every lane's offset moved by the same pad */
        const bool left = lone && g == 0;
        const int64_t off = left ? 0 : lanes[g * L].snr.off;
        for (unsigned i = 0; left && i < L; i++)
            if (lanes[i].snr.off != (c.no_drain_pad ? 0 : static_cast<int64_t>(DRAIN_PAD)))
                FAIL("the ring the flow left: lane %u ends at offset %" PRId64 ", not at the pad of %u", i, lanes[i].snr.off,
                     c.no_drain_pad ? 0 : DRAIN_PAD);
        for (unsigned i = 0; i < L; i++) {
            const unsigned q = g * L + i;
            const LaneSide &ls = g_side[q];
            if (by_sn && !left && (lanes[q].snr.off != off || lanes[q].snr.degraded || lanes[q].snr.resync))
                FAIL("ring %u lane %u is not in step at the end: offset %" PRId64 " against %" PRId64 "%s", g, i,
                     lanes[q].snr.off, off, lanes[q].snr.degraded ? ", fill-count placement" : "");
            for (size_t p = 0; p < ls.slot.size(); p++) {
                const int64_t sn = ls.slot[p];
                if (sn == EMPTY) {
                    empty++;
                    continue;
                }
                if ((static_cast<uint64_t>(sn) & (L - 1)) != i) {
                    bad++;
                    continue;
                }
                if (!c.recovery) {
                    /* fill count, no loss: lane i's k-th slot is SN k * L + i */
                    bad += (static_cast<uint64_t>(sn) >> log_n) != p;
                } else if (by_sn && p >= ls.strict_from) {
                    strict_slots++;
                    if (ls.slot_sa[p] != sa || static_cast<int64_t>(static_cast<uint64_t>(sn) >> log_n) + off != static_cast<int64_t>(p))
                        bad++;
                } else if (rss) {
                    /* before the switch the ring placed the SA from SN 0: slot p holds SN row p */
                    strict_slots++;
                    bad += (static_cast<uint64_t>(sn) >> log_n) != p;
                }
            }
            if (!ls.rxq.empty())
                FAIL("lane %u still has %zu packets in its RX queue", q, ls.rxq.size());
        }
        if (c.step != Step::None && c.recovery && !in_step[g] && sh.left.load() == 0 && !lost)
            FAIL("ring %u never came into step", g);
    }
    for (unsigned j = n; j < total; j++) {
        /* an own queue: everything taken, sent in the order it came (the SNs rise) */
        const LaneSide &ls = g_side[j];
        if (!ls.rxq.empty())
            FAIL("own queue %u still has %zu packets", j - n, ls.rxq.size());
        for (size_t p = 1; p < ls.slot.size(); p++)
            if (ls.slot[p] <= ls.slot[p - 1])
                FAIL("own queue %u sent SN %" PRId64 " after SN %" PRId64, j - n, ls.slot[p], ls.slot[p - 1]);
    }
    if (rss && !lost) {
        if (ring_lanes != L)
            FAIL("the ring came back with %u of %u lanes in step", ring_lanes, L);
        for (unsigned i = 0; i < L; i++) {
            /* in step from the first slot after the way back: nothing of after it lies below that slot */
            const LaneSide &ls = g_side[i];
            for (size_t p = 0; p < back_from[i] && p < ls.slot.size(); p++)
                if (ls.slot[p] != EMPTY && static_cast<uint64_t>(ls.slot[p]) >= 2 * c.sns / 3)
                    FAIL("ring lane %u: SN %" PRId64 " of after the way back lies below the slot the lane is in step from",
                         i, ls.slot[p]);
            if (g_side[i].strict_from != back_from[i])
                FAIL("ring lane %u left step after the way back (in step from %zu, was %zu)", i, g_side[i].strict_from,
                     back_from[i]);
        }
        if (made1 == 0 || env.handed < 3 * L)
            FAIL("the test did not exercise the switch (%" PRIu64 " packets on own queues, %" PRIu64 " hand-overs)", made1,
                 env.handed);
    }
    for (Pkt *p : g_pkts) {
        const uint8_t st = p->state.load();
        if (st == 0)
            FAIL("mbuf neither sent nor freed (SN %" PRId64 ")", p->sn);
        sent += st == 1;
        freed += st == 2;
        other_freed += st == 2 && p->sa == 1;
    }
    if (bad != 0)
        FAIL("%" PRIu64 " ring slots hold a packet that does not belong there", bad);
    if (!c.recovery && empty != 0)
        FAIL("empty slots without recovery");
    if (moves < 50)
        FAIL("only %" PRIu64 " hand-overs happened: the test did not exercise them", moves);
    if (c.step != Step::None && c.loss == 0 && c.nf_drop == 0 && c.refuse_tx == 0 && c.refuse_skip == 0 && freed != 0)
        FAIL("%" PRIu64 " packets freed on a run without loss, drops or refusals (%" PRIu64 " of them of SA B)", freed,
             other_freed);
    if (lone && lone_drained == c.no_drain_pad)
        FAIL(c.no_drain_pad ? "the idle old ring reported its drain without padding: the mocked completions are too kind"
                            : "the idle old ring never reported its drain");
    if ((c.step == Step::Move || lone) && !c.short_hold && !c.wrap && ring_lanes != L)
        FAIL("the new ring started with %u of %u lanes in step", ring_lanes, L);
    if ((c.step == Step::Move || lone) && !c.short_hold && !c.wrap)
        for (unsigned i = 0; i < L; i++)
            if (g_side[L + i].strict_from != 0)
                FAIL("the new ring's lane %u is in step only from slot %zu on", i, g_side[L + i].strict_from);
    if (c.wrap && !apart_seen)
        FAIL("the SN wrap between the new lanes' first packets was not noticed");
    if (c.short_hold && ring_lanes == L)
        FAIL("the hold was meant to end before the late lane had a packet");
    const bool ok = g_errors.load() == errors0;
    printf("  %-46s %s  %" PRIu64 " hand-overs, sent %" PRIu64 " freed %" PRIu64 " empty slots %" PRIu64, c.name,
           ok ? "ok  " : "FAIL", moves, sent, freed, empty);
    if (c.step != Step::None)
        printf(", slots checked in step %" PRIu64 ", align steps %u", strict_slots, align_tries);
    printf(", bad slots %" PRIu64 "\n", bad);
    for (Pkt *p : g_pkts)
        delete p;
    g_pkts.clear();
    return ok;
}

int main(int argc, char **argv)
{
    /* a smaller load under ThreadSanitizer, which slows the threads 5-15 x */
    const uint64_t scale = argc > 1 ? strtoull(argv[1], nullptr, 10) : 1;
    g_only = argc > 2 ? argv[2] : nullptr;
    g_verbose = g_only != nullptr;
    unsigned failed = 0;
    printf("hand-overs under load (%u hardware threads)\n", std::thread::hardware_concurrency());
    Case c;
    c.sns = 400000 / scale;
    c.name = "recovery off, no loss, 4 lanes";
    c.recovery = false;
    failed += !run_case(c);
    c.name = "recovery, clean, 4 lanes";
    c.recovery = true;
    failed += !run_case(c);
    c.name = "recovery, losses + NF drops, 4 lanes";
    c.loss = 0.003;
    c.nf_drop = 0.005;
    failed += !run_case(c);
    c.name = "the same with refusals";
    c.refuse_tx = 0.1;
    c.refuse_skip = 0.2;
    failed += !run_case(c);
    c.name = "the same, immediate mode, 8 lanes";
    c.lanes = 8;
    c.accumulate = false;
    failed += !run_case(c);
    c.name = "recovery off, no loss, 8 lanes";
    c.recovery = false;
    c.loss = c.nf_drop = c.refuse_tx = c.refuse_skip = 0;
    failed += !run_case(c);

    printf("group steps under load and hand-overs\n");
    Case s;
    s.sns = 300000 / scale;
    s.step = Step::Shared;
    s.name = "two SAs share a ring, one leaves, align";
    failed += !run_case(s);
    s.name = "the same with losses, drops and refusals";
    s.loss = 0.003;
    s.nf_drop = 0.005;
    s.refuse_tx = 0.05;
    s.refuse_skip = 0.2;
    failed += !run_case(s);
    s = Case();
    s.sns = 300000 / scale;
    s.step = Step::Realign;
    s.name = "the guard trips under refusals, then align";
    s.loss = 0.01;
    s.refuse_tx = 0.2;
    s.refuse_skip = 0.98;
    failed += !run_case(s);
    s = Case();
    s.sns = 300000 / scale;
    s.step = Step::Move;
    s.name = "a bucket moves to a new ring, fast gate";
    failed += !run_case(s);
    s.name = "the same, strict gate";
    s.strict = true;
    failed += !run_case(s);
    s.name = "strict gate, losses, drops, refusals, 8 lanes";
    s.lanes = 8;
    s.loss = 0.003;
    s.nf_drop = 0.005;
    s.refuse_tx = 0.05;
    s.refuse_skip = 0.2;
    failed += !run_case(s);
    s = Case();
    s.sns = 300000 / scale;
    s.step = Step::Move;
    s.name = "immediate mode, fast gate";
    s.accumulate = false;
    failed += !run_case(s);
    s = Case();
    s.sns = 300000 / scale;
    s.step = Step::Move;
    s.name = "the hold ends before a lane has a packet";
    s.short_hold = true;
    s.strict = true;
    failed += !run_case(s);
    s = Case();
    s.sns = 300000 / scale;
    s.step = Step::Move;
    s.name = "the SN wraps as the bucket moves";
    s.wrap = true;
    failed += !run_case(s);
    s = Case();
    s.sns = 300000 / scale;
    s.step = Step::Lone;
    s.name = "a lone flow moves, its ring drains by padding";
    failed += !run_case(s);
    s.name = "the same, the ring's completions (sw-sq)";
    s.ring_comp = true;
    failed += !run_case(s);
    s.name = "the same with losses, drops, refusals, 8 lanes";
    s.sns = 1200000 / scale; /* 16 threads: enough traffic for the hand-overs to be exercised, under TSan too */
    s.lanes = 8;
    s.loss = 0.003;
    s.nf_drop = 0.005;
    s.refuse_tx = 0.05;
    s.refuse_skip = 0.2;
    failed += !run_case(s);
    s = Case();
    s.sns = 300000 / scale;
    s.step = Step::Lone;
    s.name = "no padding: the idle ring must not report";
    s.no_drain_pad = true;
    failed += !run_case(s);
    printf("the RSS fallback: a group turns to RSS over its workers' own queues, and back\n");
    s = Case();
    s.sns = 450000 / scale;
    s.step = Step::Rss;
    s.name = "ring -> RSS -> ring, fast gate";
    failed += !run_case(s);
    s.name = "the same, strict gate";
    s.strict = true;
    failed += !run_case(s);
    s.name = "strict, the ring's completions (sw-sq)";
    s.ring_comp = true;
    failed += !run_case(s);
    s.name = "strict, immediate mode";
    s.ring_comp = false;
    s.accumulate = false;
    failed += !run_case(s);
    s = Case();
    s.sns = 1500000 / scale;
    s.step = Step::Rss;
    s.name = "strict, losses, drops, refusals, 8 lanes";
    s.strict = true;
    s.lanes = 8;
    s.loss = 0.003;
    s.nf_drop = 0.005;
    s.refuse_tx = 0.05;
    s.refuse_skip = 0.2;
    failed += !run_case(s);
    printf("%s: %u case(s) failed, %" PRIu64 " check failures\n", failed || g_errors.load() ? "FAILED" : "PASSED", failed,
           g_errors.load());
    return failed || g_errors.load() ? 1 : 0;
}
