/* Threaded model test of the PMD's placement by SN with its overload guard (mlx5_mu_sn.h of the private prom-dpdk
 * copy: mlx5_mu_sn_burst, the rounds of a group). No NIC, no EAL.
 *
 * A thread a lane calls mlx5_mu_sn_burst as the PMD's Tx burst does, on the SNs the NIC's round robin gives it (of
 * every row received, lane l gets SN row * N + l), with single losses, an RX queue that overruns when the lane is
 * away, and pauses. One more thread is the NIC: it receives the rows and sends the ring's slots in ring order,
 * stopping at a slot that is not posted, in phases of a load the ring carries and of a load above its rate, so
 * that the lanes hold back, ask for rounds and take them while the others run.
 *
 * Checked at the end: the SNs left in strictly rising order (the flow is in order whatever the lanes and the rounds
 * did); a lane only ever posted SNs of its own; every packet was sent, freed by the placement or left to the caller,
 * once; the lanes' counters agree with what the ring holds. Run a second time under ThreadSanitizer (run.sh), which
 * checks what the lanes read of each other in a round.
 *
 *   mu_sn_threads [lanes [rows]]     default 4 lanes, 400000 rows (a row = one packet a lane)
 */
#include <atomic>
#include <chrono>
#include <cinttypes>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <thread>
#include <vector>

#include <rte_byteorder.h>
#include <rte_mbuf.h>

constexpr int64_t EMPTY = -1;
constexpr unsigned BURST = 32;
constexpr uint64_t CAP = 256; /* slots a lane may hold unsent */

struct Pkt {
    struct rte_mbuf mb; /* first: an mbuf pointer is the Pkt */
    uint64_t sn;        /* extended */
    int state;          /* 0 = in the burst, 1 = sent, 2 = freed by the placement */
};

static std::atomic<uint64_t> g_errors{0};
#define FAIL(...)                                                                                                    \
    do {                                                                                                             \
        if (g_errors.fetch_add(1) < 12) {                                                                            \
            printf("    FAIL: ");                                                                                    \
            printf(__VA_ARGS__);                                                                                     \
            printf("\n");                                                                                            \
        }                                                                                                            \
    } while (0)

static void mock_free(struct rte_mbuf *m)
{
    Pkt *p = reinterpret_cast<Pkt *>(m);
    if (p->state != 0)
        FAIL("mbuf freed twice or after it was sent (SN %" PRIu64 ")", p->sn);
    p->state = 2;
}

#define rte_pktmbuf_free mock_free
#include "mlx5_mu_sn.h"
#undef rte_pktmbuf_free

struct LaneT {
    struct mlx5_mu_sn r;
    unsigned idx = 0;
    std::vector<int64_t> slot;            /* written by the lane, read by the NIC below `posted` */
    std::atomic<uint64_t> posted{0};      /* slots the lane has written */
    std::atomic<bool> finished{false};    /* the lane has no more packets */
    uint64_t sent = 0, freed = 0, refused = 0, made = 0, empties = 0;
};

static unsigned g_n = 4;
static std::vector<LaneT> g_lane;
static std::atomic<uint64_t> g_head{0}; /* ring slots the NIC has sent */
static std::atomic<bool> g_stop{false};
static std::vector<int64_t> g_wire;     /* the NIC thread's own */

static uint64_t lane_sent(unsigned q)
{
    return (g_head.load(std::memory_order_acquire) + g_n - 1 - q) / g_n;
}

static uint32_t t_room(void *q)
{
    LaneT *l = static_cast<LaneT *>(q);
    const uint64_t held = l->posted.load(std::memory_order_relaxed) - lane_sent(l->idx);
    return held >= CAP ? 0 : static_cast<uint32_t>(CAP - held);
}

static void put(LaneT *l, int64_t v)
{
    const uint64_t p = l->posted.load(std::memory_order_relaxed);
    if (p >= l->slot.size()) {
        FAIL("lane %u: the test's slot array is full", l->idx);
        return;
    }
    l->slot[p] = v;
    l->posted.store(p + 1, std::memory_order_release);
}

static uint16_t t_send(void *q, struct rte_mbuf **m, uint16_t n)
{
    LaneT *l = static_cast<LaneT *>(q);
    const uint16_t k = static_cast<uint16_t>(RTE_MIN(static_cast<uint32_t>(n), t_room(q)));
    for (uint16_t i = 0; i < k; i++) {
        Pkt *p = reinterpret_cast<Pkt *>(m[i]);
        if (p->state != 0)
            FAIL("mbuf sent twice or after a free (SN %" PRIu64 ")", p->sn);
        p->state = 1;
        put(l, static_cast<int64_t>(p->sn));
    }
    return k;
}

static uint16_t t_skip(void *q, uint16_t n)
{
    LaneT *l = static_cast<LaneT *>(q);
    const uint16_t k = static_cast<uint16_t>(RTE_MIN(static_cast<uint32_t>(n), t_room(q)));
    for (uint16_t i = 0; i < k; i++)
        put(l, EMPTY);
    l->empties += k;
    return k;
}

static uint64_t xs(uint64_t &s)
{
    s ^= s >> 12;
    s ^= s << 25;
    s ^= s >> 27;
    return s * 0x2545F4914F6CDD1DULL;
}

constexpr uint64_t RXQ = 128;           /* rows a lane's RX queue holds: what it has not taken of the older is lost */
static std::atomic<uint64_t> g_row{0};  /* rows the "NIC" has received: lane l's packet of row k has SN k * N + l */
static std::atomic<bool> g_gen_done{false};

static void lane_thread(LaneT *l)
{
    uint64_t seed = 0x9E3779B97F4A7C15ULL * (l->idx + 1);
    std::vector<Pkt> pool(BURST);
    struct rte_mbuf *pkts[BURST];
    uint64_t cur = 0; /* the lane's next row */
    for (;;) {
        const uint64_t rows = g_row.load(std::memory_order_acquire);
        if (cur + RXQ < rows)
            cur = rows - RXQ; /* the RX queue overran: a burst of loss */
        if (cur == rows) {
            if (g_gen_done.load(std::memory_order_acquire) && cur == g_row.load(std::memory_order_acquire))
                break;
            /* nothing received: an empty burst, so that a round the others wait in can close */
            (void)mlx5_mu_sn_burst(&l->r, l, pkts, 0, t_send, t_skip, t_room);
            std::this_thread::yield();
            continue;
        }
        const uint64_t r = xs(seed);
        if ((r & 0x3fff) == 0) /* the lane's core is away for a while: its RX queue overruns */
            std::this_thread::sleep_for(std::chrono::microseconds(50 + xs(seed) % 400));
        unsigned n = 0;
        while (n < BURST && cur < rows) {
            const uint64_t row = cur++;
            if ((xs(seed) & 0x1ff) == 0)
                continue; /* a single loss before the lane */
            Pkt &p = pool[n];
            memset(&p.mb, 0, sizeof(p.mb));
            p.sn = row * g_n + l->idx;
            p.state = 0;
            p.mb.ol_flags = RTE_MBUF_F_RX_FDIR_ID;
            p.mb.hash.fdir.lo = 0x1234;
            p.mb.hash.fdir.hi = rte_cpu_to_be_32(static_cast<uint32_t>(p.sn));
            pkts[n++] = &p.mb;
        }
        if (n == 0)
            continue;
        l->made += n;
        const uint16_t took = mlx5_mu_sn_burst(&l->r, l, pkts, static_cast<uint16_t>(n), t_send, t_skip, t_room);
        for (unsigned i = 0; i < n; i++) {
            const int st = pool[i].state;
            if (i < took && st == 0)
                FAIL("lane %u: a packet the burst took was neither sent nor freed", l->idx);
            if (i >= took && st != 0)
                FAIL("lane %u: a packet the burst left was sent or freed", l->idx);
            l->sent += st == 1;
            l->freed += st == 2;
            l->refused += i >= took;
        }
    }
    l->finished.store(true, std::memory_order_release);
    /* no more packets: empty bursts, so that a round the others wait in can close */
    while (!g_stop.load(std::memory_order_acquire)) {
        (void)mlx5_mu_sn_burst(&l->r, l, pkts, 0, t_send, t_skip, t_room);
        std::this_thread::yield();
    }
}

/* The NIC: it receives rows and sends ring slots, in phases: a load the ring carries (4 rows received a turn, 6
 * rows of slots sent), a load above the ring's rate (8 against 5), and a standstill of the sending now and then. */
static void nic_thread(uint64_t total_rows)
{
    uint64_t seed = 88172645463325252ULL, turn = 0, rows = 0;
    for (;;) {
        const bool stop = g_stop.load(std::memory_order_acquire);
        const unsigned phase = static_cast<unsigned>((turn++ / 3000) % 4);
        const unsigned in = phase == 1 || phase == 3 ? 8 : 4;
        unsigned budget = (phase == 1 || phase == 3 ? 5 : 6) * g_n;
        if (rows < total_rows) {
            rows = RTE_MIN(rows + in, total_rows);
            g_row.store(rows, std::memory_order_release);
            if (rows == total_rows)
                g_gen_done.store(true, std::memory_order_release);
        }
        if ((xs(seed) & 0xfff) == 0)
            budget = 0; /* the wire is busy for a turn */
        uint64_t h = g_head.load(std::memory_order_relaxed);
        bool moved = false;
        while (budget-- != 0) {
            LaneT &l = g_lane[h % g_n];
            const uint64_t p = h / g_n;
            if (p >= l.posted.load(std::memory_order_acquire))
                break;
            if (l.slot[p] != EMPTY)
                g_wire.push_back(l.slot[p]);
            h++;
            moved = true;
        }
        g_head.store(h, std::memory_order_release);
        if (stop && !moved)
            break;
        /* a turn is long enough for the lanes to take what was received */
        for (int k = 0; k < 4; k++)
            std::this_thread::yield();
    }
}

int main(int argc, char **argv)
{
    g_n = argc > 1 ? static_cast<unsigned>(atoi(argv[1])) : 4;
    const uint64_t rows = argc > 2 ? strtoull(argv[2], nullptr, 0) : 400000;
    if (g_n < 2 || g_n > MLX5_MU_SN_MAX_LANES || (g_n & (g_n - 1)) != 0)
        return 2;
    g_lane = std::vector<LaneT>(g_n);
    static struct mlx5_mu_sn_grp grp;
    struct mlx5_mu_sn *lanes[MLX5_MU_SN_MAX_LANES];
    for (unsigned i = 0; i < g_n; i++) {
        LaneT &l = g_lane[i];
        l.idx = i;
        l.slot.assign(rows * 2 + 200000, EMPTY);
        memset(&l.r, 0, sizeof(l.r));
        mlx5_mu_sn_init(&l.r, i, g_n, 0);
        lanes[i] = &l.r;
    }
    mlx5_mu_sn_grp_init(&grp, lanes, g_n);
    g_wire.reserve(static_cast<size_t>(rows) * g_n);

    std::thread nic(nic_thread, rows);
    std::vector<std::thread> th;
    for (unsigned i = 0; i < g_n; i++)
        th.emplace_back(lane_thread, &g_lane[i]);
    /* the lanes run out of packets; give the last rounds time to close, then stop everything */
    for (bool all = false; !all;) {
        std::this_thread::sleep_for(std::chrono::milliseconds(5));
        all = true;
        for (LaneT &l : g_lane)
            all = all && l.finished.load(std::memory_order_acquire);
    }
    std::this_thread::sleep_for(std::chrono::milliseconds(100));
    g_stop.store(true, std::memory_order_release);
    for (std::thread &t : th)
        t.join();
    nic.join();

    uint64_t sent = 0, freed = 0, refused = 0, made = 0, empties = 0, trips = 0, sheds = 0, late = 0, waits = 0;
    uint64_t in_ring = 0, ring_empty = 0, stranded = 0;
    const uint64_t head = g_head.load();
    for (LaneT &l : g_lane) {
        sent += l.sent;
        freed += l.freed;
        refused += l.refused;
        made += l.made;
        empties += l.empties;
        trips += l.r.guard_trips;
        sheds += l.r.guard_sheds;
        late += l.r.late;
        waits += l.r.guard_waits;
        const uint64_t posted = l.posted.load();
        if (posted != l.r.posted)
            FAIL("lane %u: the placement counts %" PRIu64 " slots posted, the ring holds %" PRIu64, l.idx, l.r.posted,
                 posted);
        if (l.r.pkts != l.sent)
            FAIL("lane %u: the placement counts %" PRIu64 " packets placed, %" PRIu64 " were sent", l.idx, l.r.pkts,
                 l.sent);
        if (l.r.late + l.r.foreign != l.freed)
            FAIL("lane %u: %" PRIu64 " late + %" PRIu64 " foreign, %" PRIu64 " freed", l.idx, l.r.late, l.r.foreign,
                 l.freed);
        if (l.r.foreign != 0 || l.r.rebases != 0)
            FAIL("lane %u: %" PRIu64 " foreign, %" PRIu64 " stream rebases in a stream that has none", l.idx,
                 l.r.foreign, l.r.rebases);
        for (uint64_t p = 0; p < posted; p++) {
            const int64_t v = l.slot[p];
            ring_empty += v == EMPTY;
            in_ring += v != EMPTY;
            if (v != EMPTY && static_cast<uint64_t>(v) % g_n != l.idx)
                FAIL("lane %u holds SN %" PRId64 " of another lane", l.idx, v);
            stranded += v != EMPTY && p * g_n + l.idx >= head;
        }
    }
    if (sent + freed + refused != made)
        FAIL("%" PRIu64 " packets made, %" PRIu64 " sent + %" PRIu64 " freed + %" PRIu64 " left to the caller", made, sent,
             freed, refused);
    if (in_ring != sent)
        FAIL("%" PRIu64 " packets in the ring, %" PRIu64 " sent by the lanes", in_ring, sent);
    uint64_t disorder = 0;
    int64_t prev = -1;
    for (int64_t sn : g_wire) {
        disorder += sn <= prev;
        prev = sn > prev ? sn : prev;
    }
    if (disorder != 0)
        FAIL("%" PRIu64 " packets left out of SN order", disorder);
    if (g_wire.size() + stranded != sent)
        FAIL("%zu packets left the ring, %" PRIu64 " are stranded, %" PRIu64 " were posted", g_wire.size(), stranded, sent);
    if (trips == 0 || sheds == 0)
        FAIL("the load did not exercise the guard (%" PRIu64 " rounds taken, %" PRIu64 " times held back)", trips, sheds);
    const uint64_t errs = g_errors.load();
    printf("  %u lanes, %" PRIu64 " rows: %s  made %" PRIu64 ", left in order %zu, late %" PRIu64 ", left to the "
           "caller %" PRIu64 ", empty slots %" PRIu64 ", rounds taken %" PRIu64 ", held back %" PRIu64 " times, stranded at "
           "the end %" PRIu64 ", disorder %" PRIu64 "\n",
           g_n, rows, errs ? "FAIL" : "ok  ", made, g_wire.size(), late, refused, ring_empty, trips, sheds, stranded,
           disorder);
    printf("%s: %" PRIu64 " check failures\n", errs ? "FAILED" : "PASSED", errs);
    return errs ? 1 : 0;
}
