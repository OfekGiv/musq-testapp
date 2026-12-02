// Model of the software-shared SQ doorbell protocols of the lock-stress PMD (MLX5_SW_SQ_LOCK 0..3), in user space.
// N lane threads post slots (stride: lane i's k-th slot is k*N+i; or claims: fetch_add on tail), publish them in the
// bitmap and run the variant's doorbell; a NIC thread "sends" what the doorbell record announces and completes it
// (comp_head), which bounds the claims (max_inflight). The code of each variant follows mlx5_tx.h line by line, with
// the WQE, CQ and UAR parts replaced by plain memory. Checks:
//   - no slot is announced before its lane wrote it (a per-slot payload stamp the NIC reads);
//   - the doorbell record never goes backwards; out-of-order "UAR writes" are counted (variant 3);
//   - at the end every published slot is announced (no stranding) and head == slots published.
// Build: g++ -O2 -std=c++17 -pthread -DLOCK=<0..3> [-DRECHECK=0] [-DCOMP_OWED=0] swsq_model.cpp
// COMP_OWED (LOCK 2, default 1, MLX5_SW_SQ_COMP_OWED): a completion pass that found the ticket lock held or waited
// for is made by the same queue under its next doorbell turn. With 0 (the code of 2026-11-21) the pass only tries
// the lock, and with the queues queuing all the time it never runs: claims are refused (2026-12-02, 8 queues in
// immediate mode on the NIC).
#include <atomic>
#include <cassert>
#include <cinttypes>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <thread>
#include <vector>
#include <immintrin.h>
#include <pthread.h>
#include <sched.h>

#ifndef LOCK
#define LOCK 0
#endif
#ifndef RECHECK
#define RECHECK 1
#endif
#ifndef COMP_OWED
#define COMP_OWED 1
#endif
#define DB_WORDS 16
#define DB_ROUNDS 64

static const int SEQ = __ATOMIC_SEQ_CST;
#if (LOCK == 0 && RECHECK) || LOCK == 1 || LOCK == 3
static const int MO_PUB = __ATOMIC_SEQ_CST, MO_TEST = __ATOMIC_SEQ_CST, MO_UNLOCK = __ATOMIC_SEQ_CST,
                 MO_WALK = __ATOMIC_SEQ_CST;
#else
static const int MO_PUB = __ATOMIC_RELEASE, MO_TEST = __ATOMIC_RELAXED, MO_UNLOCK = __ATOMIC_RELEASE,
                 MO_WALK = __ATOMIC_ACQUIRE;
#endif

struct alignas(64) Line { uint64_t v; };

struct SQ {
    unsigned n = 0;           // lanes
    uint64_t slots = 0, slot_mask = 0, max_inflight = 0;
    bool stride = true;
    uint64_t *bitmap = nullptr; // one word per cache line: word w at bitmap[w*8]
    alignas(64) uint64_t tail = 0;
    alignas(64) uint64_t head = 0;
    uint64_t db_end = 0;        // variant 3: the furthest run end rung so far (64-bit gate before the 16-bit DBR)
    alignas(64) uint32_t lock = 0;
    uint32_t db_wanted = 0;
    uint16_t t_current = 0, t_next = 0; // ticket lock
    alignas(64) uint64_t comp_head = 0;
    alignas(64) uint32_t dbr = 0;     // the doorbell record: PI in 16 bits (one WQEBB per slot in the model)
    alignas(64) uint64_t uar_last = 0; // what the "NIC" saw last through the UAR (a 64-bit slot number)
    uint64_t *stamp = nullptr;          // payload: lap+1 of the slot written by its lane (the WQE)
};

static SQ sq;
static std::atomic<bool> g_stop{false};
static std::atomic<uint64_t> g_uar_backwards{0}, g_dbr_backwards{0}, g_unwritten{0};

static thread_local uint64_t t_rng = 88172645463325252ULL;
static inline uint64_t rng() { t_rng ^= t_rng << 13; t_rng ^= t_rng >> 7; t_rng ^= t_rng << 17; return t_rng; }
// a lock holder (or, for 3, a queue between its CAS and its ring) that stops for a while: 1 in STALL_P
#ifndef STALL_P
#define STALL_P 256
#endif
#ifndef STALL_PAUSES
#define STALL_PAUSES 2000
#endif
static inline void maybe_stall() { if (STALL_P && rng() % STALL_P == 0) for (int k = 0; k < STALL_PAUSES; k++) _mm_pause(); }

struct Lane {
    unsigned idx;
    uint64_t next = 0;      // stride: own slot index k
    uint64_t comp_seen = 0;
    uint64_t posted = 0, busy = 0, rings = 0, rechecks = 0, flags = 0, refused = 0;
    uint64_t comp_calls = 0, comp_busy = 0, comp_held = 0; // passes made, tries that failed, passes under a doorbell turn
    bool comp_owed = false;
};

static inline uint64_t *word_of(uint64_t slot) { return &sq.bitmap[((slot & sq.slot_mask) >> 6) << 3]; }

// --- the "NIC": a UAR write tells it the producer index; it sends what is announced (checking the payload) ---
static void uar_write(uint64_t pi_slot)
{
    // what the real NIC would see: a doorbell write with this PI
    uint64_t prev = __atomic_load_n(&sq.uar_last, __ATOMIC_RELAXED);
    while (true) {
        if ((int64_t)(pi_slot - prev) < 0) { g_uar_backwards++; return; }
        if (__atomic_compare_exchange_n(&sq.uar_last, &prev, pi_slot, false, SEQ, __ATOMIC_RELAXED))
            return;
    }
}

static void ring(Lane &l, uint64_t head) // variants 0-2: DBR then UAR, by the lock holder
{
    const uint32_t old = __atomic_load_n(&sq.dbr, __ATOMIC_RELAXED);
    if ((int16_t)(uint16_t)((uint16_t)head - (uint16_t)old) < 0)
        g_dbr_backwards++;
    __atomic_store_n(&sq.dbr, (uint32_t)(uint16_t)head, __ATOMIC_RELEASE);
    uar_write(head);
    l.rings++;
}

// The completion pass proper, for a caller that holds the lock (mlx5_tx_sw_complete_locked): the NIC completes
// everything the UAR announced (the model's NIC is instant).
static void complete_locked(Lane &l)
{
    l.comp_calls++;
    const uint64_t done = __atomic_load_n(&sq.uar_last, __ATOMIC_ACQUIRE);
    if (done > __atomic_load_n(&sq.comp_head, __ATOMIC_RELAXED)) {
        // payload check: every slot completed was written by its lane before it was announced
        for (uint64_t s = __atomic_load_n(&sq.comp_head, __ATOMIC_RELAXED); s < done; s++)
            if (__atomic_load_n(&sq.stamp[s & sq.slot_mask], __ATOMIC_ACQUIRE) != s / (sq.slot_mask + 1) + 1)
                g_unwritten++;
        __atomic_store_n(&sq.comp_head, done, __ATOMIC_RELEASE);
    }
}

#if LOCK != 3
// mlx5_tx_sw_doorbell_locked / _walk
static bool walk(Lane &l, bool *more)
{
    uint64_t head, head0;
    unsigned words = 0;
    *more = false;
    maybe_stall();
    head0 = head = sq.head;
    while (words < DB_WORDS) {
        const unsigned off = (unsigned)(head & 63);
        uint64_t *wp = word_of(head);
        const uint64_t word = __atomic_load_n(wp, MO_WALK);
        const uint64_t undone = ~(word >> off);
        const unsigned run = undone == 0 ? 64 : (unsigned)__builtin_ctzll(undone);
        if (run == 0)
            break;
        if (off == 0 && run == 64)
            __atomic_store_n(wp, 0, __ATOMIC_RELAXED);
        else
            __atomic_fetch_and(wp, ~(((1ULL << run) - 1) << off), __ATOMIC_RELAXED);
        head += run;
        words++;
        if (run < 64 - off)
            break;
        if (words == DB_WORDS)
            *more = true;
    }
    if (head != head0) {
        ring(l, head);
        __atomic_store_n(&sq.head, head, __ATOMIC_RELEASE);
        return true;
    }
    return false;
}
#endif

#if LOCK == 0 || LOCK == 1
static bool head_pending()
{
    const uint64_t head = __atomic_load_n(&sq.head, __ATOMIC_RELAXED);
    const uint64_t word = __atomic_load_n(word_of(head), SEQ);
    return ((word >> (head & 63)) & 1) != 0;
}
#endif

#if LOCK == 0
static void doorbell_try(Lane &l, bool recheck)
{
    bool more;
#if RECHECK
    unsigned rounds = 0;
    do {
        if (__atomic_load_n(&sq.lock, MO_TEST) != 0 || __atomic_exchange_n(&sq.lock, 1, SEQ) != 0) {
            if (rounds == 0 && !recheck)
                l.busy++;
            return;
        }
        if (walk(l, &more) && (rounds > 0 || recheck))
            l.rechecks++;
        __atomic_store_n(&sq.lock, 0, MO_UNLOCK);
    } while (++rounds < DB_ROUNDS && head_pending());
#else
    if (recheck)
        return;
    if (__atomic_load_n(&sq.lock, MO_TEST) != 0 || __atomic_exchange_n(&sq.lock, 1, __ATOMIC_ACQUIRE) != 0) {
        l.busy++;
        return;
    }
    walk(l, &more);
    __atomic_store_n(&sq.lock, 0, MO_UNLOCK);
#endif
}
#elif LOCK == 1
static void doorbell_try(Lane &l, bool recheck)
{
    unsigned rounds = 0;
    bool lost = false, more;
    do {
        if (__atomic_load_n(&sq.lock, MO_TEST) != 0 || __atomic_exchange_n(&sq.lock, 1, SEQ) != 0) {
            if (!lost && !recheck)
                l.busy++;
            lost = true;
            if (__atomic_load_n(&sq.db_wanted, SEQ) == 0) {
                __atomic_store_n(&sq.db_wanted, 1, SEQ);
                l.flags++;
            }
#ifdef BROKEN_FLAG
            return; // control: no second look at the lock after setting the flag
#endif
            if (__atomic_load_n(&sq.lock, SEQ) != 0)
                return;
            continue;
        }
        if (__atomic_load_n(&sq.db_wanted, __ATOMIC_RELAXED) != 0)
            __atomic_exchange_n(&sq.db_wanted, 0, SEQ);
        if (walk(l, &more) && (rounds > 0 || recheck || lost))
            l.rechecks++;
        __atomic_store_n(&sq.lock, 0, MO_UNLOCK);
        if (__atomic_load_n(&sq.db_wanted, SEQ) == 0)
            return;
    } while (++rounds < DB_ROUNDS);
}
#elif LOCK == 2
static void doorbell_try(Lane &l, bool)
{
    const uint16_t me = __atomic_fetch_add(&sq.t_next, 1, __ATOMIC_RELAXED);
    bool more;
    if (__atomic_load_n(&sq.t_current, __ATOMIC_ACQUIRE) != me) {
        l.busy++;
        while (__atomic_load_n(&sq.t_current, __ATOMIC_ACQUIRE) != me)
            _mm_pause();
    }
    while (walk(l, &more) && more)
        ;
#if COMP_OWED
    if (l.comp_owed) { // the pass this queue could not make at the start of its burst
        l.comp_owed = false;
        l.comp_held++;
        complete_locked(l);
    }
#endif
    const uint16_t i = __atomic_load_n(&sq.t_current, __ATOMIC_RELAXED);
    __atomic_store_n(&sq.t_current, (uint16_t)(i + 1), __ATOMIC_RELEASE);
}
#else
static inline uint64_t done_bits(uint64_t slot, uint64_t word) { return (slot & (sq.slot_mask + 1)) ? ~word : word; }
static bool dbr_max(uint64_t end, uint16_t pi)
{
#ifndef NO_DBEND
    uint64_t e = __atomic_load_n(&sq.db_end, __ATOMIC_RELAXED);
    do {
        if (e >= end)
            return false;
    } while (!__atomic_compare_exchange_n(&sq.db_end, &e, end, false, SEQ, __ATOMIC_RELAXED));
#else
    (void)end;
#endif
    uint32_t cur = __atomic_load_n(&sq.dbr, __ATOMIC_RELAXED);
    for (;;) {
        const uint16_t now = (uint16_t)cur;
        if ((int16_t)(uint16_t)(pi - now) <= 0)
            return false;
        if (__atomic_compare_exchange_n(&sq.dbr, &cur, (uint32_t)pi, false, SEQ, __ATOMIC_RELAXED))
            return true;
    }
}
static void doorbell_try(Lane &l, bool)
{
    for (;;) {
        uint64_t head = __atomic_load_n(&sq.head, SEQ);
        uint64_t end = head;
        unsigned words = 0;
        while (words < DB_WORDS) {
            const unsigned off = (unsigned)(end & 63);
            const uint64_t word = __atomic_load_n(word_of(end), MO_WALK);
            const uint64_t undone = ~(done_bits(end, word) >> off);
            const unsigned run = undone == 0 ? 64 : (unsigned)__builtin_ctzll(undone);
            end += run;
            words++;
            if (run < 64 - off)
                break;
        }
        if (end == head)
            return;
        if (!__atomic_compare_exchange_n(&sq.head, &head, end, false, SEQ, __ATOMIC_RELAXED)) {
            l.busy++;
            continue;
        }
        maybe_stall();
        if (dbr_max(end, (uint16_t)end)) {
            if (__atomic_load_n(&sq.dbr, __ATOMIC_RELAXED) == (uint32_t)(uint16_t)end) {
                uar_write(end);
                l.rings++;
            } else
                l.flags++;
        } else
            l.flags++;
        if (words < DB_WORDS)
            return;
    }
}
#endif

// The completion pass: a try-lock (ticket try for 2); then the variant's after-unlock re-check.
static void completion(Lane &l)
{
#if LOCK == 2
    uint32_t tk = __atomic_load_n((uint32_t *)&sq.t_current, __ATOMIC_RELAXED); // current | next << 16
    uint32_t nt = tk + (1u << 16);
    if ((uint16_t)tk != (uint16_t)(tk >> 16) ||
        !__atomic_compare_exchange_n((uint32_t *)&sq.t_current, &tk, nt, false, __ATOMIC_ACQUIRE, __ATOMIC_RELAXED)) {
        l.comp_busy++;
#if COMP_OWED
        l.comp_owed = true; // made under this queue's next doorbell turn
#endif
        return;
    }
#else
    if (__atomic_load_n(&sq.lock, __ATOMIC_RELAXED) != 0 || __atomic_exchange_n(&sq.lock, 1, __ATOMIC_ACQUIRE) != 0) {
        l.comp_busy++;
        return;
    }
#endif
    complete_locked(l);
#if LOCK == 2
    const uint16_t i = __atomic_load_n(&sq.t_current, __ATOMIC_RELAXED);
    __atomic_store_n(&sq.t_current, (uint16_t)(i + 1), __ATOMIC_RELEASE);
#elif LOCK == 3
    __atomic_store_n(&sq.lock, 0, __ATOMIC_RELEASE);
#else
    __atomic_store_n(&sq.lock, 0, MO_UNLOCK);
#if LOCK == 1
    if (__atomic_load_n(&sq.db_wanted, SEQ) != 0)
        doorbell_try(l, true);
#elif RECHECK
    if (head_pending())
        doorbell_try(l, true);
#endif
#endif
}

// mlx5_tx_sw_publish for one claim [base, end) step `step`
static void publish(Lane &l, uint64_t base, uint64_t end, uint64_t step)
{
    for (uint64_t s = base; s < end; s += step) // the WQEs
        __atomic_store_n(&sq.stamp[s & sq.slot_mask], s / (sq.slot_mask + 1) + 1, __ATOMIC_RELAXED);
    uint64_t *wp = nullptr, bits = 0, wlap = 0;
    const uint64_t lap_bit = sq.slot_mask + 1;
    auto pub = [&](uint64_t *w, uint64_t b, uint64_t lap) {
#if LOCK == 3
        if (lap) __atomic_fetch_and(w, ~b, MO_PUB); else __atomic_fetch_or(w, b, MO_PUB);
#else
        (void)lap; __atomic_fetch_or(w, b, MO_PUB);
#endif
    };
    for (uint64_t s = base; s < end; s += step) {
        uint64_t *w = word_of(s);
        if (w != wp) {
            if (wp) pub(wp, bits, wlap);
            wp = w; bits = 0; wlap = s & lap_bit;
        }
        bits |= 1ULL << (s & 63);
    }
    if (wp) pub(wp, bits, wlap);
    l.posted += (end - base + step - 1) / step;
    doorbell_try(l, false);
}

static uint64_t g_total_per_lane;
static unsigned g_claim_max = 8;
static unsigned g_rounds = 1;
static std::vector<Lane> *g_lanes;
static std::atomic<unsigned> g_arrived{0}, g_gen{0};
static uint64_t g_stranded_rounds = 0, g_stranded_slots = 0, g_stranded_max = 0;

static void barrier()
{
    const unsigned gen = g_gen.load();
    if (g_arrived.fetch_add(1) + 1 == sq.n) {
        g_arrived.store(0);
        g_gen.fetch_add(1);
    } else
        while (g_gen.load() == gen)
            _mm_pause();
}

// Traffic stopped (every lane's doorbell calls returned): is everything published announced to the NIC?
static void check_stop()
{
    uint64_t published = 0;
    if (sq.stride)
        for (auto &l : *g_lanes) published += l.posted;
    else
        published = __atomic_load_n(&sq.tail, SEQ);
    const uint64_t uar = __atomic_load_n(&sq.uar_last, SEQ);
    if (uar != published) {
        g_stranded_rounds++;
        g_stranded_slots += published - uar;
        if (published - uar > g_stranded_max) g_stranded_max = published - uar;
    }
}

static void lane_main(Lane *lp, int cpu)
{
    if (cpu >= 0) {
        cpu_set_t c; CPU_ZERO(&c); CPU_SET(cpu, &c); pthread_setaffinity_np(pthread_self(), sizeof(c), &c);
    }
    Lane &l = *lp;
    unsigned seed = l.idx * 7919u + 1;
    t_rng ^= (uint64_t)(l.idx + 1) * 0x9E3779B97F4A7C15ULL;
    const uint64_t quota = g_total_per_lane / g_rounds;
    for (unsigned r = 0; r < g_rounds; r++) {
    const uint64_t goal = quota * (r + 1);
    while (l.posted < goal) {
        completion(l);
        uint64_t want = 1 + rand_r(&seed) % g_claim_max;
        if (want > goal - l.posted) want = goal - l.posted;
        if (sq.stride) {
            const uint64_t first = l.next * sq.n + l.idx;
            l.comp_seen = __atomic_load_n(&sq.comp_head, __ATOMIC_ACQUIRE);
            const uint64_t limit = l.comp_seen + sq.max_inflight;
            if (first >= limit) { l.refused++; _mm_pause(); continue; }
            if (first + (want - 1) * sq.n >= limit) want = (limit - 1 - first) / sq.n + 1;
            l.next += want;
            publish(l, first, first + want * sq.n, sq.n);
        } else {
            l.comp_seen = __atomic_load_n(&sq.comp_head, __ATOMIC_ACQUIRE);
            uint64_t t = __atomic_load_n(&sq.tail, __ATOMIC_RELAXED);
            if (t + want - l.comp_seen > sq.max_inflight) {
                if (t - l.comp_seen >= sq.max_inflight) { l.refused++; _mm_pause(); continue; }
                want = sq.max_inflight - (t - l.comp_seen);
            }
            const uint64_t base = __atomic_fetch_add(&sq.tail, want, __ATOMIC_RELAXED);
            publish(l, base, base + want, 1);
        }
        if ((rand_r(&seed) & 1023) == 0) // a lane that pauses: holes for the others to wait at
            for (int k = 0; k < 500; k++) _mm_pause();
    }
    barrier(); // traffic stops
    if (l.idx == 0)
        check_stop();
    barrier();
    }
}

int main(int argc, char **argv)
{
    unsigned n = argc > 1 ? atoi(argv[1]) : 8;
    g_total_per_lane = argc > 2 ? strtoull(argv[2], nullptr, 0) : 2000000;
    sq.stride = argc > 3 ? atoi(argv[3]) != 0 : true;
    uint64_t slots = argc > 4 ? strtoull(argv[4], nullptr, 0) : 4096;
    const char *cpus = argc > 5 ? argv[5] : "";
    g_claim_max = argc > 6 ? atoi(argv[6]) : 8;
    g_rounds = argc > 7 ? atoi(argv[7]) : 1;
    g_total_per_lane -= g_total_per_lane % g_rounds;
    sq.n = n;
    sq.slots = slots;
    uint64_t p2 = 1; while (p2 < slots) p2 <<= 1;
    sq.slot_mask = p2 - 1;
    sq.max_inflight = slots - (uint64_t)n * g_claim_max;
    if (!sq.stride) g_total_per_lane -= g_total_per_lane % 1; // claims: any count
    sq.bitmap = static_cast<uint64_t *>(aligned_alloc(64, (p2 / 64) * 64));
    memset(sq.bitmap, 0, (p2 / 64) * 64);
    sq.stamp = static_cast<uint64_t *>(calloc(p2, sizeof(uint64_t)));
    std::vector<int> cpu;
    for (const char *p = cpus; *p;) { cpu.push_back(atoi(p)); while (*p && *p != ',') p++; if (*p) p++; }
    std::vector<Lane> lanes(n);
    g_lanes = &lanes;
    std::vector<std::thread> th;
    for (unsigned i = 0; i < n; i++) {
        lanes[i].idx = i;
        th.emplace_back(lane_main, &lanes[i], cpu.empty() ? -1 : cpu[i % cpu.size()]);
    }
    for (auto &t : th) t.join();
    uint64_t posted = 0, busy = 0, rings = 0, rech = 0, flags = 0, refused = 0, cc = 0, cb = 0, ch = 0;
    for (auto &l : lanes) {
        posted += l.posted; busy += l.busy; rings += l.rings; rech += l.rechecks; flags += l.flags; refused += l.refused;
        cc += l.comp_calls; cb += l.comp_busy; ch += l.comp_held;
    }
    // claims mode: every claimed slot is published (no partial claims in the model), so posted == tail
    const uint64_t expect = sq.stride ? (uint64_t)n * g_total_per_lane : sq.tail;
    const uint64_t head = __atomic_load_n(&sq.head, SEQ), uar = sq.uar_last;
    const bool ok = g_stranded_rounds == 0 && g_unwritten == 0 && g_dbr_backwards == 0;
    printf("LOCK=%d RECHECK=%d COMP_OWED=%d n=%u %s slots=%" PRIu64 " posted=%" PRIu64 " head=%" PRIu64 " uar=%" PRIu64
           " end-stranded=%" PRId64 " stops=%u stranded-at %" PRIu64 " (sum %" PRIu64 " max %" PRIu64 ")"
           " | rings=%" PRIu64 " busy=%" PRIu64 " rechecks=%" PRIu64 " flags=%" PRIu64
           " refused=%" PRIu64 " | comp passes=%" PRIu64 " (under a doorbell turn %" PRIu64 ") tries busy=%" PRIu64
           " | unwritten=%" PRIu64 " dbr_back=%" PRIu64 " uar_back=%" PRIu64 " -> %s\n",
           LOCK, RECHECK, LOCK == 2 ? COMP_OWED : 0, n, sq.stride ? "stride" : "claims", slots, posted, head, uar, (int64_t)(expect - uar), g_rounds,
           g_stranded_rounds, g_stranded_slots, g_stranded_max, rings,
           busy, rech, flags, refused, cc, ch, cb, g_unwritten.load(), g_dbr_backwards.load(), g_uar_backwards.load(),
           ok ? "PASS" : "FAIL");
    return ok ? 0 : 1;
}
