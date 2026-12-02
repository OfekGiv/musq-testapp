// What one synchronising operation costs on this CPU, alone and on a cache line that other cores write.
//
// N threads, one per CPU given, each repeat: private work for about <think> TSC cycles (+-25 %), then ONE operation,
// timed with the TSC. Each operation is measured twice: on a line only this thread touches ("private": the cost of
// the instruction and of the measurement) and on one line all threads share ("shared": with N >= 2 and a think time
// far above the transfer time, every operation finds the line modified in another core's cache). shared - private is
// what the cache-line transfer costs. The cycles are TSC cycles, the unit of the app's "Cycles/pkt".
//
// Operations: xadd  lock xadd            (the sw-sq claim on tail)
//             or    lock or              (the done bitmap)
//             ttas  load, xchg 1, xchg 0 (the try-lock and its seq_cst unlock)
//             store plain store          (head, comp_head, the doorbell record)
//             load  plain load           (reading head / comp_head; on the shared line one thread stores instead)
//             empty nothing              (the measurement alone)
//
// Build: g++ -O2 -std=c++17 -pthread -o linecost linecost.cpp
// Run:   linecost <cpu,cpu,...> <think cycles> <seconds per operation>
// Output, one line per operation: op,think,ops per core,median,mean,p10,p90 (cycles)
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <thread>
#include <vector>
#include <pthread.h>
#include <sched.h>
#include <x86intrin.h>

enum Op { EMPTY, XADD, OR, TTAS, STORE, LOAD };
static const char *const kName[] = {"empty", "xadd", "or", "ttas", "store", "load"};
static const int kBuckets = 8192;

struct alignas(64) Line { volatile uint64_t v; char pad[56]; };
static Line g_shared[3];           // the middle one is used: no neighbour shares its line
static std::atomic<int> g_go{0};
static std::atomic<bool> g_stop{false};

struct alignas(64) Thr {
    Line own[3];
    uint64_t hist[kBuckets];
    uint64_t ops = 0, sum = 0;
    uint64_t sink = 0;
};

static inline uint64_t rng(uint64_t &s) { s ^= s << 13; s ^= s >> 7; s ^= s << 17; return s; }

static void worker(int cpu, int idx, Op op, bool shared, uint64_t think, Thr *t)
{
    cpu_set_t set;
    CPU_ZERO(&set);
    CPU_SET(cpu, &set);
    pthread_setaffinity_np(pthread_self(), sizeof(set), &set);
    uint64_t *p = const_cast<uint64_t *>(shared ? &g_shared[1].v : &t->own[1].v);
    uint64_t seed = 88172645463325252ULL + 7919u * (unsigned)idx;
    const bool writer = op == LOAD && shared && idx == 0; // someone must dirty the line the others load
    unsigned aux;
    g_go.fetch_add(1);
    while (g_go.load() >= 0)
        _mm_pause();
    while (!g_stop.load(std::memory_order_relaxed)) {
        const uint64_t wait = think - think / 4 + rng(seed) % (think / 2 + 1);
        const uint64_t w0 = __rdtsc();
        while (__rdtsc() - w0 < wait)
            t->sink += rng(seed) & 1; // private work, no shared memory
        _mm_lfence();
        const uint64_t t0 = __rdtsc();
        switch (op) {
        case EMPTY: break;
        case XADD: __atomic_fetch_add(p, 1, __ATOMIC_RELAXED); break;
        case OR: __atomic_fetch_or(p, 1ULL << (idx & 63), __ATOMIC_SEQ_CST); break;
        case TTAS:
            if (__atomic_load_n(p, __ATOMIC_SEQ_CST) == 0 && __atomic_exchange_n(p, 1, __ATOMIC_SEQ_CST) == 0)
                __atomic_store_n(p, 0, __ATOMIC_SEQ_CST);
            break;
        case STORE: __atomic_store_n(p, t0, __ATOMIC_RELEASE); break;
        case LOAD:
            if (writer)
                __atomic_store_n(p, t0, __ATOMIC_RELEASE);
            else
                t->sink += __atomic_load_n(p, __ATOMIC_ACQUIRE);
            break;
        }
        const uint64_t t1 = __rdtscp(&aux);
        _mm_lfence();
        if (writer)
            continue; // its stores are not what this row measures
        const uint64_t d = t1 - t0;
        t->hist[d < (uint64_t)kBuckets ? d : kBuckets - 1]++;
        t->sum += d;
        t->ops++;
    }
}

int main(int argc, char **argv)
{
    if (argc != 4) {
        fprintf(stderr, "usage: %s <cpu,cpu,...> <think cycles> <seconds per operation>\n", argv[0]);
        return 2;
    }
    std::vector<int> cpus;
    for (char *s = strtok(argv[1], ","); s; s = strtok(nullptr, ","))
        cpus.push_back(atoi(s));
    const uint64_t think = strtoull(argv[2], nullptr, 10);
    const double secs = atof(argv[3]);
    const int n = (int)cpus.size();
    if (n < 1 || think < 16 || secs <= 0)
        return 2;
    std::vector<Thr> thr(n);
    for (int o = EMPTY; o <= LOAD; o++) {
        for (int shared = 0; shared <= 1; shared++) {
            if (o == EMPTY && shared)
                continue;
            if (o == LOAD && shared && n < 2)
                continue;
            for (auto &t : thr) {
                memset(t.hist, 0, sizeof(t.hist));
                t.ops = t.sum = 0;
                t.own[1].v = 0; // the xadd and or rows leave it non-zero, and ttas would then only test it
            }
            g_shared[1].v = 0;
            g_go = 0;
            g_stop = false;
            std::vector<std::thread> th;
            for (int i = 0; i < n; i++)
                th.emplace_back(worker, cpus[i], i, (Op)o, shared != 0, think, &thr[i]);
            while (g_go.load() < n)
                std::this_thread::yield();
            g_go = -1;
            timespec ts{(time_t)secs, (long)((secs - (time_t)secs) * 1e9)};
            nanosleep(&ts, nullptr);
            g_stop = true;
            for (auto &t : th)
                t.join();
            std::vector<uint64_t> h(kBuckets, 0);
            uint64_t ops = 0, sum = 0;
            int measured = 0;
            for (auto &t : thr) {
                for (int b = 0; b < kBuckets; b++)
                    h[b] += t.hist[b];
                ops += t.ops;
                sum += t.sum;
                measured += t.ops != 0;
            }
            auto pct = [&](double q) {
                uint64_t acc = 0;
                for (int b = 0; b < kBuckets; b++) {
                    acc += h[b];
                    if ((double)acc >= q * (double)ops)
                        return b;
                }
                return kBuckets - 1;
            };
            printf("%s_%s,%llu,%llu,%d,%.1f,%d,%d\n", kName[o], o == EMPTY ? "none" : shared ? "shared" : "private",
                   (unsigned long long)think, (unsigned long long)(measured ? ops / measured : 0), pct(0.5),
                   ops ? (double)sum / (double)ops : 0.0, pct(0.1), pct(0.9));
            fflush(stdout);
        }
    }
    return 0;
}
