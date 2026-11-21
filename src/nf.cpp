/* Network functions (--nf), see nf.hpp. */
#include "nf.hpp"
#include "pop.hpp"
#include "tok.hpp"

#include <rte_byteorder.h>
#include <rte_cycles.h>
#include <rte_errno.h>
#include <rte_ethdev.h>
#include <rte_ether.h>
#include <rte_fib.h>
#include <rte_hash.h>
#include <rte_hash_crc.h>
#include <rte_ip.h>

#include <arpa/inet.h>
#include <cerrno>
#include <rte_malloc.h>
#include <rte_mbuf.h>
#include <rte_prefetch.h>

#include <algorithm>
#include <cinttypes>
#include <cstdio>
#include <cstring>
#include <numeric>
#include <random>
#include <unordered_map>
#include <vector>

const char *nf_kind_name(NfKind k)
{
    switch (k) {
    case NfKind::None: return "none";
    case NfKind::Nat: return "nat";
    case NfKind::Lb: return "lb";
    case NfKind::L3fwd: return "l3fwd";
    case NfKind::Stats: return "stats";
    case NfKind::Billing: return "billing";
    }
    return "?";
}

namespace {

/* Frame offsets: Ethernet, then IPv4 with a 20-byte header (the only kind the
 * NFs touch), then the ESP SPI (or the UDP ports). */
constexpr uint32_t OFF_ETYPE = 12;
constexpr uint32_t OFF_VIHL = 14;
constexpr uint32_t OFF_TTL = 22;
constexpr uint32_t OFF_CK = 24;
constexpr uint32_t OFF_SRC = 26;
constexpr uint32_t OFF_DST = 30;
constexpr uint32_t OFF_L4 = 34;
constexpr uint32_t MIN_LEN = OFF_L4 + 4;
constexpr uint32_t CHUNK = 64; /* RTE_HASH_LOOKUP_BULK_MAX */
constexpr uint32_t AHEAD = 8;  /* frames whose header line is prefetched ahead */

inline uint32_t ld32(const uint8_t *p) { uint32_t v; memcpy(&v, p, 4); return v; }
inline uint16_t ld16(const uint8_t *p) { uint16_t v; memcpy(&v, p, 2); return v; }
inline void st32(uint8_t *p, uint32_t v) { memcpy(p, &v, 4); }
inline void st16(uint8_t *p, uint16_t v) { memcpy(p, &v, 2); }

inline bool parse_ok(const uint8_t *d, uint32_t len)
{
    return len >= MIN_LEN && ld16(d + OFF_ETYPE) == RTE_BE16(RTE_ETHER_TYPE_IPV4) && d[OFF_VIHL] == 0x45;
}

/* RFC 1624 incremental update, HC' = ~(~HC + ~m + m'), on 16-bit words as
 * they lie in memory (a one's-complement sum does not depend on byte order). */
inline uint16_t fold(uint32_t s)
{
    s = (s & 0xFFFFu) + (s >> 16);
    s = (s & 0xFFFFu) + (s >> 16);
    return static_cast<uint16_t>(s);
}
inline void ck_replace32(uint8_t *ck, uint32_t from, uint32_t to)
{
    uint32_t s = static_cast<uint16_t>(~ld16(ck));
    s += static_cast<uint16_t>(~from);
    s += static_cast<uint16_t>(~(from >> 16));
    s += (to & 0xFFFFu) + (to >> 16);
    st16(ck, static_cast<uint16_t>(~fold(s)));
}
inline void ck_replace16(uint8_t *ck, uint16_t from, uint16_t to)
{
    uint32_t s = static_cast<uint16_t>(~ld16(ck));
    s += static_cast<uint16_t>(~from);
    s += to;
    st16(ck, static_cast<uint16_t>(~fold(s)));
}

inline uint32_t prefix_mask(uint32_t depth) { return depth == 0 ? 0u : ~0u << (32 - depth); }

inline uint64_t mix64(uint64_t x)
{
    x += 0x9E3779B97F4A7C15ull;
    x = (x ^ (x >> 30)) * 0xBF58476D1CE4E5B9ull;
    x = (x ^ (x >> 27)) * 0x94D049BB133111EBull;
    return x ^ (x >> 31);
}

struct Backend {
    uint32_t ip; /* network order */
    uint8_t mac[6];
    uint16_t pad;
};
struct NextHop {
    uint8_t mac[12]; /* the new destination MAC, then the new source MAC */
    uint32_t pad;
};
struct Plan {
    uint32_t rate;
    uint32_t shift;
};
struct FlowCnt {
    uint64_t pkts, bytes;
};
struct SubCnt {
    uint64_t pkts, bytes, units, pad;
};
/* A prefix as it was added (l3fwd routes, billing subscribers): the
 * self-test's reference. */
struct Route {
    uint32_t prefix;
    uint8_t depth;
    uint32_t value;
};

/* The shared, read-only tables. */
struct NfTables {
    NfKind kind = NfKind::None;
    std::vector<uint32_t> pop;
    struct rte_hash *nat = nullptr;
    uint32_t lb_mask = 0, lb_m = 0, lb_pool = 0, lb_seed_svc = 0, lb_seed_flow = 0;
    uint16_t *maglev = nullptr;
    Backend *backends = nullptr;
    struct rte_fib *fib = nullptr; /* l3fwd routes, or billing subscribers */
    NextHop *nh = nullptr;
    uint32_t nnh = 0;
    struct rte_hash *flows = nullptr;
    uint32_t nflows = 0;
    uint8_t *sub_plan = nullptr;
    uint32_t nsubs = 0;
    Plan plans[256] = {};
    std::vector<Route> routes;
    double table_mb = 0;
    bool miss_drop = false;           /* --nf-miss drop (nat) */
};
NfTables g_t;

} /* namespace */

/* An lcore's NF: the kind and its own counters (stats: FlowCnt per flow plus
 * one "other"; billing: SubCnt per subscriber plus one "unbilled"; LB: one
 * packet count per backend of the pool). */
struct NfLcore {
    NfKind kind = NfKind::None;
    void *cnt = nullptr;
    size_t cnt_bytes = 0;
    /* --nf-miss drop: the packets of the current burst the NF misses (their
     * index), taken by nf_take_drops() after the burst's processing. */
    uint16_t ndrop = 0;
    uint16_t drop_idx[MAX_BURST];
};

namespace {

/* ── data path ─────────────────────────────────────────────────────────── */

struct MbufView {
    static uint8_t *data(void *const *p, uint32_t i) { return rte_pktmbuf_mtod(static_cast<struct rte_mbuf *>(p[i]), uint8_t *); }
    static uint32_t len(void *const *p, uint32_t i) { return static_cast<const struct rte_mbuf *>(p[i])->data_len; }
};
struct TokView {
    static uint8_t *data(void *const *p, uint32_t i) { return tok_data(p[i]); }
    static uint32_t len(void *const *p, uint32_t i) { return tok_len(p[i]); }
};

/* Static 1:1 destination NAT: the destination is replaced by its private
 * address (exact match on the 4-byte destination). */
template <class V>
void run_nat(NfLcore *c, void *const *p, uint32_t n, uint64_t &miss)
{
    const void *key[CHUNK];
    uint8_t *d[CHUNK];
    uint16_t idx[CHUNK];
    void *val[CHUNK];
    const bool drop = g_t.miss_drop;
    for (uint32_t b = 0; b < n; b += CHUNK) {
        const uint32_t m = std::min(CHUNK, n - b);
        uint32_t k = 0;
        for (uint32_t j = 0; j < m; j++) {
            const uint32_t i = b + j;
            if (i + AHEAD < n)
                rte_prefetch0(V::data(p, i + AHEAD));
            uint8_t *x = V::data(p, i);
            if (likely(parse_ok(x, V::len(p, i)))) {
                d[k] = x;
                idx[k] = static_cast<uint16_t>(i);
                key[k] = x + OFF_DST;
                k++;
            } else {
                miss++;
                if (drop)
                    c->drop_idx[c->ndrop++] = static_cast<uint16_t>(i);
            }
        }
        if (k == 0)
            continue;
        uint64_t hit = 0;
        rte_hash_lookup_bulk_data(g_t.nat, key, k, &hit, val);
        for (uint32_t j = 0; j < k; j++) {
            if (unlikely(!((hit >> j) & 1))) {
                miss++;
                if (drop)
                    c->drop_idx[c->ndrop++] = idx[j];
                continue;
            }
            const uint32_t to = static_cast<uint32_t>(reinterpret_cast<uintptr_t>(val[j]));
            uint8_t *x = d[j];
            const uint32_t from = ld32(x + OFF_DST);
            ck_replace32(x + OFF_CK, from, to);
            /* The TCP / UDP checksum covers the destination too (pseudo-header);
             * a UDP checksum of 0 means none and stays 0. */
            if (x[OFF_VIHL + 9] == IPPROTO_TCP)
                ck_replace32(x + OFF_L4 + 16, from, to);
            else if (x[OFF_VIHL + 9] == IPPROTO_UDP && ld16(x + OFF_L4 + 6) != 0)
                ck_replace32(x + OFF_L4 + 6, from, to);
            st32(x + OFF_DST, to);
        }
    }
}

/* Maglev load balancer: the destination picks a service, a hash of (src,
 * dst, SPI or ports) picks the slot of its lookup table, the slot names the
 * backend; the destination IP and MAC become the backend's. */
template <class V>
void run_lb(NfLcore *c, void *const *p, uint32_t n, uint64_t &miss)
{
    uint8_t *d[CHUNK];
    const uint16_t *slot[CHUNK];
    uint64_t *const cnt = static_cast<uint64_t *>(c->cnt);
    const uint32_t mask = g_t.lb_mask, M = g_t.lb_m, s_svc = g_t.lb_seed_svc, s_flow = g_t.lb_seed_flow;
    const uint16_t *const tab = g_t.maglev;
    const Backend *const be = g_t.backends;
    for (uint32_t b = 0; b < n; b += CHUNK) {
        const uint32_t m = std::min(CHUNK, n - b);
        uint32_t k = 0;
        for (uint32_t j = 0; j < m; j++) {
            const uint32_t i = b + j;
            if (i + AHEAD < n)
                rte_prefetch0(V::data(p, i + AHEAD));
            uint8_t *x = V::data(p, i);
            if (likely(parse_ok(x, V::len(p, i)))) {
                const uint32_t svc = rte_hash_crc_4byte(ld32(x + OFF_DST), s_svc) & mask;
                const uint32_t h = rte_hash_crc(x + OFF_SRC, 12, s_flow);
                const uint32_t idx = static_cast<uint32_t>((static_cast<uint64_t>(h) * M) >> 32);
                slot[k] = tab + static_cast<size_t>(svc) * M + idx;
                rte_prefetch0(slot[k]);
                d[k++] = x;
            } else {
                miss++;
            }
        }
        for (uint32_t j = 0; j < k; j++) {
            const uint16_t g = *slot[j];
            const Backend &e = be[g];
            uint8_t *x = d[j];
            ck_replace32(x + OFF_CK, ld32(x + OFF_DST), e.ip);
            st32(x + OFF_DST, e.ip);
            memcpy(x, e.mac, 6);
            cnt[g]++;
        }
    }
}

/* L3 forwarding: longest-prefix match of the destination in the rte_fib
 * DIR24_8 table, the next hop's MACs written, TTL decremented. */
template <class V>
void run_l3fwd(NfLcore *, void *const *p, uint32_t n, uint64_t &miss)
{
    uint8_t *d[CHUNK];
    uint32_t ip[CHUNK];
    uint64_t hop[CHUNK];
    const NextHop *const nh = g_t.nh;
    const uint32_t nnh = g_t.nnh;
    for (uint32_t b = 0; b < n; b += CHUNK) {
        const uint32_t m = std::min(CHUNK, n - b);
        uint32_t k = 0;
        for (uint32_t j = 0; j < m; j++) {
            const uint32_t i = b + j;
            if (i + AHEAD < n)
                rte_prefetch0(V::data(p, i + AHEAD));
            uint8_t *x = V::data(p, i);
            if (likely(parse_ok(x, V::len(p, i)) && x[OFF_TTL] > 1)) {
                ip[k] = rte_be_to_cpu_32(ld32(x + OFF_DST));
                d[k++] = x;
            } else {
                miss++;
            }
        }
        if (k == 0)
            continue;
        rte_fib_lookup_bulk(g_t.fib, ip, hop, static_cast<int>(k));
        for (uint32_t j = 0; j < k; j++) {
            const NextHop &h = nh[likely(hop[j] < nnh) ? hop[j] : 0];
            uint8_t *x = d[j];
            memcpy(x, h.mac, 12);
            const uint16_t from = ld16(x + OFF_TTL);
            x[OFF_TTL] = static_cast<uint8_t>(x[OFF_TTL] - 1);
            ck_replace16(x + OFF_CK, from, ld16(x + OFF_TTL));
        }
    }
}

/* Per-flow statistics: exact match of (dst, SPI) gives the flow id, whose
 * packet and byte counters in this lcore's table go up. */
template <class V>
void run_stats(NfLcore *c, void *const *p, uint32_t n, uint64_t &miss)
{
    const void *key[CHUNK];
    uint32_t len[CHUNK], id[CHUNK];
    void *val[CHUNK];
    FlowCnt *const cnt = static_cast<FlowCnt *>(c->cnt);
    const uint32_t other = g_t.nflows;
    for (uint32_t b = 0; b < n; b += CHUNK) {
        const uint32_t m = std::min(CHUNK, n - b);
        uint32_t k = 0;
        for (uint32_t j = 0; j < m; j++) {
            const uint32_t i = b + j;
            if (i + AHEAD < n)
                rte_prefetch0(V::data(p, i + AHEAD));
            uint8_t *x = V::data(p, i);
            const uint32_t l = V::len(p, i);
            if (likely(parse_ok(x, l))) {
                key[k] = x + OFF_DST;
                len[k++] = l;
            } else {
                miss++;
                cnt[other].pkts++;
                cnt[other].bytes += l;
            }
        }
        if (k == 0)
            continue;
        uint64_t hit = 0;
        rte_hash_lookup_bulk_data(g_t.flows, key, k, &hit, val);
        for (uint32_t j = 0; j < k; j++) {
            if (likely((hit >> j) & 1)) {
                id[j] = static_cast<uint32_t>(reinterpret_cast<uintptr_t>(val[j]));
            } else {
                id[j] = other;
                miss++;
            }
            rte_prefetch0_write(&cnt[id[j]]);
        }
        for (uint32_t j = 0; j < k; j++) {
            FlowCnt &f = cnt[id[j]];
            f.pkts++;
            f.bytes += len[j];
        }
    }
}

/* Billing: longest-prefix match of the destination gives the subscriber,
 * whose tariff plan turns the bytes into charge units; packets, bytes and
 * units go up in this lcore's table. */
template <class V>
void run_billing(NfLcore *c, void *const *p, uint32_t n, uint64_t &miss)
{
    uint32_t ip[CHUNK], len[CHUNK], sub[CHUNK];
    uint64_t hop[CHUNK];
    SubCnt *const cnt = static_cast<SubCnt *>(c->cnt);
    const uint32_t unbilled = g_t.nsubs;
    const uint8_t *const plan_of = g_t.sub_plan;
    for (uint32_t b = 0; b < n; b += CHUNK) {
        const uint32_t m = std::min(CHUNK, n - b);
        uint32_t k = 0;
        for (uint32_t j = 0; j < m; j++) {
            const uint32_t i = b + j;
            if (i + AHEAD < n)
                rte_prefetch0(V::data(p, i + AHEAD));
            uint8_t *x = V::data(p, i);
            const uint32_t l = V::len(p, i);
            if (likely(parse_ok(x, l))) {
                ip[k] = rte_be_to_cpu_32(ld32(x + OFF_DST));
                len[k++] = l;
            } else {
                miss++;
                cnt[unbilled].pkts++;
                cnt[unbilled].bytes += l;
            }
        }
        if (k == 0)
            continue;
        rte_fib_lookup_bulk(g_t.fib, ip, hop, static_cast<int>(k));
        for (uint32_t j = 0; j < k; j++) {
            sub[j] = static_cast<uint32_t>(hop[j]);
            if (unlikely(sub[j] >= unbilled)) {
                sub[j] = unbilled;
                miss++;
            }
            rte_prefetch0_write(&cnt[sub[j]]);
            rte_prefetch0(&plan_of[sub[j]]);
        }
        for (uint32_t j = 0; j < k; j++) {
            SubCnt &e = cnt[sub[j]];
            e.pkts++;
            e.bytes += len[j];
            if (likely(sub[j] != unbilled)) {
                const Plan &pl = g_t.plans[plan_of[sub[j]]];
                e.units += (static_cast<uint64_t>(len[j]) * pl.rate) >> pl.shift;
            }
        }
    }
}

template <class V>
inline void nf_burst(NfLcore *c, void *const *p, uint16_t n, WorkerStats &s)
{
    const uint64_t t0 = rte_rdtsc();
    uint64_t miss = 0;
    c->ndrop = 0;
    switch (c->kind) {
    case NfKind::Nat: run_nat<V>(c, p, n, miss); break;
    case NfKind::Lb: run_lb<V>(c, p, n, miss); break;
    case NfKind::L3fwd: run_l3fwd<V>(c, p, n, miss); break;
    case NfKind::Stats: run_stats<V>(c, p, n, miss); break;
    case NfKind::Billing: run_billing<V>(c, p, n, miss); break;
    case NfKind::None: break;
    }
    s.nf_miss += miss;
    s.nf_pkts += n;
    s.nf_cycles += rte_rdtsc() - t0;
}

/* ── tables ────────────────────────────────────────────────────────────── */

void *zalloc(const char *name, size_t sz, int socket)
{
    void *p = rte_zmalloc_socket(name, sz, RTE_CACHE_LINE_SIZE, socket);
    if (p == nullptr)
        APP_LOG_ERR("nf: cannot allocate %zu bytes for %s", sz, name);
    return p;
}

struct Mix {
    uint8_t depth;
    double frac;
};

int build_nat(const AppConfig &cfg, int socket)
{
    const uint32_t n = static_cast<uint32_t>(g_t.pop.size());
    /* --nf-miss-rate: this share of the destinations gets no mapping (a fixed
     * subset, by a hash of the address), so its packets miss. */
    const uint64_t cut = static_cast<uint64_t>(cfg.nf_miss_rate * 1000000.0);
    uint32_t left_out = 0;
    struct rte_hash_parameters hp;
    memset(&hp, 0, sizeof(hp));
    hp.name = "nf_nat";
    hp.entries = rte_align32pow2(n);
    hp.key_len = 4;
    hp.hash_func = rte_hash_crc;
    hp.socket_id = socket;
    hp.extra_flag = RTE_HASH_EXTRA_FLAGS_EXT_TABLE;
    g_t.nat = rte_hash_create(&hp);
    if (g_t.nat == nullptr) {
        APP_LOG_ERR("nf nat: rte_hash_create: %s", rte_strerror(rte_errno));
        return -1;
    }
    for (uint32_t i = 0; i < n; i++) {
        if (cut && mix64(g_t.pop[i] ^ 0x4D495353ull) % 1000000ull < cut) {
            left_out++;
            continue;
        }
        const uint32_t key = rte_cpu_to_be_32(g_t.pop[i]);
        const uint32_t val = rte_cpu_to_be_32(0x0A000000u | i);
        if (rte_hash_add_key_data(g_t.nat, &key, reinterpret_cast<void *>(static_cast<uintptr_t>(val))) < 0) {
            APP_LOG_ERR("nf nat: cannot add entry %u", i);
            return -1;
        }
    }
    g_t.table_mb = hp.entries * 40.0 / 1e6;
    APP_LOG_INFO("nf nat: %u destinations -> 10.0.0.0/8, rte_hash of %u entries (~%.0f MB)", n - left_out, hp.entries,
                 g_t.table_mb);
    if (left_out)
        APP_LOG_INFO("nf nat: %u destinations (%.3f %%) left unmapped (--nf-miss-rate): their packets %s", left_out,
                     100.0 * left_out / n, g_t.miss_drop ? "are dropped (--nf-miss drop)" : "pass unchanged");
    return 0;
}

int build_lb(const AppConfig &cfg, int socket)
{
    const uint32_t V = cfg.nf_lb_services, B = cfg.nf_lb_backends, P = cfg.nf_lb_pool, M = cfg.nf_lb_table;
    g_t.lb_mask = V - 1;
    g_t.lb_m = M;
    g_t.lb_pool = P;
    g_t.lb_seed_svc = static_cast<uint32_t>(mix64(cfg.dst_seed ^ 0x5356ull));
    g_t.lb_seed_flow = static_cast<uint32_t>(mix64(cfg.dst_seed ^ 0x464Cull));
    g_t.backends = static_cast<Backend *>(zalloc("nf_lb_backends", sizeof(Backend) * P, socket));
    g_t.maglev = static_cast<uint16_t *>(zalloc("nf_lb_maglev", sizeof(uint16_t) * V * M, socket));
    if (g_t.backends == nullptr || g_t.maglev == nullptr)
        return -1;
    for (uint32_t g = 0; g < P; g++) {
        Backend &e = g_t.backends[g];
        e.ip = rte_cpu_to_be_32(0xAC100000u + g + 1);
        const uint8_t mac[6] = {0x02, 0x00, 0x00, 0x00, static_cast<uint8_t>(g >> 8), static_cast<uint8_t>(g)};
        memcpy(e.mac, mac, 6);
    }
    /* Maglev population (Eisenbud et al., NSDI 2016): every backend walks its
     * own permutation of the M slots (offset, skip), taking the next free one
     * in turn until the table is full. */
    std::mt19937_64 rng(mix64(cfg.dst_seed ^ 0x4C42ull));
    std::vector<uint32_t> ids(P);
    std::iota(ids.begin(), ids.end(), 0u);
    std::vector<int32_t> table(M);
    std::vector<uint64_t> off(B), skip(B), next(B);
    for (uint32_t s = 0; s < V; s++) {
        std::shuffle(ids.begin(), ids.end(), rng);
        for (uint32_t b = 0; b < B; b++) {
            const uint64_t h = mix64((static_cast<uint64_t>(ids[b]) << 32) | s);
            off[b] = h % M;
            skip[b] = mix64(h) % (M - 1) + 1;
            next[b] = 0;
        }
        std::fill(table.begin(), table.end(), -1);
        uint32_t filled = 0;
        while (filled < M) {
            for (uint32_t b = 0; b < B && filled < M; b++) {
                uint64_t c;
                do {
                    c = (off[b] + next[b] * skip[b]) % M;
                    next[b]++;
                } while (table[c] >= 0);
                table[c] = static_cast<int32_t>(ids[b]);
                filled++;
            }
        }
        for (uint32_t c = 0; c < M; c++)
            g_t.maglev[static_cast<size_t>(s) * M + c] = static_cast<uint16_t>(table[c]);
    }
    g_t.table_mb = (sizeof(uint16_t) * static_cast<double>(V) * M + sizeof(Backend) * P) / 1e6;
    APP_LOG_INFO("nf lb: %u services x %u backends of %u, Maglev tables of %u slots (%.1f MB)", V, B, P, M,
                 g_t.table_mb);
    return 0;
}

/* One rte_fib DIR24_8 with 4-byte next hops, as DPDK's l3fwd. */
struct rte_fib *make_fib(const char *name, int socket, uint32_t routes, uint32_t tbl8, uint64_t default_nh,
                         bool vector)
{
    struct rte_fib_conf fc;
    memset(&fc, 0, sizeof(fc));
    fc.type = RTE_FIB_DIR24_8;
    fc.default_nh = default_nh;
    fc.max_routes = static_cast<int>(routes + 64);
    fc.rib_ext_sz = 0;
    fc.dir24_8.nh_sz = RTE_FIB_DIR24_8_4B;
    fc.dir24_8.num_tbl8 = rte_align32pow2(tbl8 + 1024);
    struct rte_fib *f = rte_fib_create(name, socket, &fc);
    if (f == nullptr) {
        APP_LOG_ERR("nf: rte_fib_create %s: %s", name, rte_strerror(rte_errno));
        return nullptr;
    }
    if (vector) {
        if (rte_fib_select_lookup(f, RTE_FIB_LOOKUP_DIR24_8_VECTOR_AVX512) != 0)
            APP_LOG_WARN("nf: %s: no AVX-512 lookup (needs AVX-512 and EAL --force-max-simd-bitwidth=512), "
                         "scalar lookup", name);
        else
            APP_LOG_INFO("nf: %s: AVX-512 vector lookup", name);
    }
    return f;
}

int build_l3fwd(const AppConfig &cfg, int socket, const struct rte_ether_addr &port_mac, bool distinct_macs)
{
    const uint32_t n = static_cast<uint32_t>(g_t.pop.size());
    g_t.fib = make_fib("nf_fib", socket, cfg.nf_routes + cfg.nf_long_routes, cfg.nf_long_routes, 0, cfg.nf_fib_vector);
    if (g_t.fib == nullptr)
        return -1;
    std::mt19937_64 rng(mix64(cfg.dst_seed ^ 0x4C33ull));
    const uint32_t nnh = cfg.nf_nexthops;
    auto add = [&](uint32_t prefix, uint8_t depth) -> int {
        const uint32_t nh = nnh > 1 ? 1 + static_cast<uint32_t>(rng() % (nnh - 1)) : 0;
        if (rte_fib_add(g_t.fib, prefix, depth, nh) != 0) {
            APP_LOG_ERR("nf l3fwd: rte_fib_add %08x/%u failed", prefix, depth);
            return -1;
        }
        g_t.routes.push_back({prefix, depth, nh});
        return 0;
    };
    auto random_unicast = [&]() -> uint32_t {
        uint32_t a;
        do
            a = static_cast<uint32_t>(rng());
        while (!pop_valid(a));
        return a;
    };
    /* A BGP-like prefix-length mix (most routes /24, then /22, /23, ...). */
    static const Mix mix[] = {{23, .11}, {22, .12}, {21, .057}, {20, .046}, {19, .026}, {18, .014}, {17, .008},
                              {16, .014}, {15, .0003}, {14, .0002}, {13, .0002}, {12, .0001}, {11, .0001},
                              {10, .0001}, {9, .0001}};
    uint32_t added = 0;
    for (const Mix &e : mix) {
        const uint32_t cnt = static_cast<uint32_t>(cfg.nf_routes * e.frac);
        for (uint32_t c = 0; c < cnt; c++)
            if (add(random_unicast() & prefix_mask(e.depth), e.depth) < 0)
                return -1;
        added += cnt;
    }
    for (uint32_t c = 0; c < 8 && added < cfg.nf_routes; c++, added++)
        if (add(random_unicast() & prefix_mask(8), 8) < 0)
            return -1;
    for (; added < cfg.nf_routes; added++)
        if (add(random_unicast() & prefix_mask(24), 24) < 0)
            return -1;
    /* Longer than /24, anchored at population addresses: those lookups go
     * through a tbl8 group. */
    for (uint32_t c = 0; c < cfg.nf_long_routes; c++) {
        const uint8_t depth = static_cast<uint8_t>(25 + rng() % 8);
        if (add(g_t.pop[rng() % n] & prefix_mask(depth), depth) < 0)
            return -1;
    }
    g_t.nnh = nnh;
    g_t.nh = static_cast<NextHop *>(zalloc("nf_nh", sizeof(NextHop) * nnh, socket));
    if (g_t.nh == nullptr)
        return -1;
    struct rte_ether_addr nh_mac{};
    if (!distinct_macs && rte_ether_unformat_addr(cfg.nf_nh_mac.c_str(), &nh_mac) != 0) {
        APP_LOG_ERR("nf l3fwd: bad --nf-nh-mac '%s'", cfg.nf_nh_mac.c_str());
        return -1;
    }
    for (uint32_t i = 0; i < nnh; i++) {
        if (distinct_macs) {
            const uint8_t m[6] = {0x02, 0xAA, 0x00, 0x00, static_cast<uint8_t>(i >> 8), static_cast<uint8_t>(i)};
            memcpy(g_t.nh[i].mac, m, 6);
        } else {
            memcpy(g_t.nh[i].mac, nh_mac.addr_bytes, 6);
        }
        memcpy(g_t.nh[i].mac + 6, port_mac.addr_bytes, 6);
    }
    g_t.table_mb = (4.0 * (1u << 24) + 1024.0 * rte_align32pow2(cfg.nf_long_routes + 1024)) / 1e6;
    APP_LOG_INFO("nf l3fwd: %zu routes (%u up to /24, %u longer), %u next hops, rte_fib DIR24_8 (~%.0f MB)",
                 g_t.routes.size(), cfg.nf_routes, cfg.nf_long_routes, nnh, g_t.table_mb);
    return 0;
}

int build_stats(const AppConfig &cfg, int socket)
{
    const uint32_t n = static_cast<uint32_t>(g_t.pop.size());
    g_t.nflows = n * cfg.nf_spi_n;
    struct rte_hash_parameters hp;
    memset(&hp, 0, sizeof(hp));
    hp.name = "nf_flows";
    hp.entries = rte_align32pow2(g_t.nflows);
    hp.key_len = 8;
    hp.hash_func = rte_hash_crc;
    hp.socket_id = socket;
    hp.extra_flag = RTE_HASH_EXTRA_FLAGS_EXT_TABLE;
    g_t.flows = rte_hash_create(&hp);
    if (g_t.flows == nullptr) {
        APP_LOG_ERR("nf stats: rte_hash_create: %s", rte_strerror(rte_errno));
        return -1;
    }
    for (uint32_t j = 0; j < cfg.nf_spi_n; j++)
        for (uint32_t i = 0; i < n; i++) {
            uint8_t key[8];
            st32(key, rte_cpu_to_be_32(g_t.pop[i]));
            st32(key + 4, rte_cpu_to_be_32(cfg.nf_spi_base + j));
            const uint32_t id = j * n + i;
            if (rte_hash_add_key_data(g_t.flows, key, reinterpret_cast<void *>(static_cast<uintptr_t>(id))) < 0) {
                APP_LOG_ERR("nf stats: cannot add flow %u", id);
                return -1;
            }
        }
    g_t.table_mb = hp.entries * 48.0 / 1e6;
    APP_LOG_INFO("nf stats: %u flows (%u destinations x %u SPIs from 0x%x), rte_hash of %u entries (~%.0f MB), "
                 "%.0f MB of counters per lcore",
                 g_t.nflows, n, cfg.nf_spi_n, cfg.nf_spi_base, hp.entries, g_t.table_mb,
                 sizeof(FlowCnt) * (g_t.nflows + 1.0) / 1e6);
    return 0;
}

int build_billing(const AppConfig &cfg, int socket)
{
    const uint32_t n = static_cast<uint32_t>(g_t.pop.size());
    const uint32_t S = cfg.nf_bill_subs;
    std::mt19937_64 rng(mix64(cfg.dst_seed ^ 0x4249ull));
    /* One subscriber prefix anchored at each population address: mostly /24,
     * /20-/23, a few business blocks /25-/30. */
    static const Mix mix[] = {{24, .60},  {23, .095}, {22, .095}, {21, .095}, {20, .095}, {25, .004},
                              {26, .004}, {27, .004}, {28, .003}, {29, .003}, {30, .002}};
    std::vector<uint8_t> depth_of(n);
    uint32_t longer = 0;
    for (uint32_t i = 0; i < n; i++) {
        double u = std::uniform_real_distribution<double>(0.0, 1.0)(rng);
        uint8_t d = 24;
        for (const Mix &e : mix) {
            if (u < e.frac) {
                d = e.depth;
                break;
            }
            u -= e.frac;
        }
        depth_of[i] = d;
        longer += d > 24;
    }
    g_t.nsubs = S;
    /* A miss returns S: the unbilled bucket. */
    g_t.fib = make_fib("nf_bill", socket, n, longer, S, cfg.nf_fib_vector);
    if (g_t.fib == nullptr)
        return -1;
    for (uint32_t i = 0; i < n; i++) {
        const uint32_t prefix = g_t.pop[i] & prefix_mask(depth_of[i]);
        const uint32_t sub = i % S;
        if (rte_fib_add(g_t.fib, prefix, depth_of[i], sub) != 0) {
            APP_LOG_ERR("nf billing: rte_fib_add %08x/%u failed", prefix, depth_of[i]);
            return -1;
        }
        g_t.routes.push_back({prefix, depth_of[i], sub});
    }
    g_t.sub_plan = static_cast<uint8_t *>(zalloc("nf_sub_plan", S, socket));
    if (g_t.sub_plan == nullptr)
        return -1;
    for (uint32_t s = 0; s < S; s++)
        g_t.sub_plan[s] = static_cast<uint8_t>(rng() % cfg.nf_bill_plans);
    for (uint32_t p = 0; p < cfg.nf_bill_plans; p++)
        g_t.plans[p] = {1 + 3 * p, 10};
    g_t.table_mb = (4.0 * (1u << 24) + 1024.0 * rte_align32pow2(longer + 1024) + S) / 1e6;
    APP_LOG_INFO("nf billing: %u subscriber prefixes (%u longer than /24) of %u subscribers, %u plans, rte_fib "
                 "DIR24_8 (~%.0f MB), %.1f MB of counters per lcore",
                 n, longer, S, cfg.nf_bill_plans, g_t.table_mb, sizeof(SubCnt) * (S + 1.0) / 1e6);
    return 0;
}

int nf_build(const AppConfig &cfg, int socket, const struct rte_ether_addr &port_mac, bool selftest)
{
    const uint64_t t0 = rte_rdtsc();
    g_t.kind = cfg.nf;
    g_t.miss_drop = cfg.nf_miss_drop;
    if (!cfg.nf_pop_file.empty()) {
        /* --nf-pop-file: the destinations of a trace, one dotted quad per line. */
        FILE *f = fopen(cfg.nf_pop_file.c_str(), "r");
        if (f == nullptr) {
            APP_LOG_ERR("nf: --nf-pop-file %s: %s", cfg.nf_pop_file.c_str(), strerror(errno));
            return -1;
        }
        char line[64];
        g_t.pop.clear();
        while (fgets(line, sizeof(line), f) != nullptr) {
            struct in_addr a;
            line[strcspn(line, "\r\n")] = 0;
            if (line[0] && inet_pton(AF_INET, line, &a) == 1)
                g_t.pop.push_back(rte_be_to_cpu_32(a.s_addr));
        }
        fclose(f);
        if (g_t.pop.empty()) {
            APP_LOG_ERR("nf: --nf-pop-file %s holds no address", cfg.nf_pop_file.c_str());
            return -1;
        }
        APP_LOG_INFO("nf: %zu destinations from %s", g_t.pop.size(), cfg.nf_pop_file.c_str());
    } else {
        g_t.pop = pop_build(cfg.dst_pop, cfg.dst_seed);
        if (g_t.pop.size() != cfg.dst_pop) {
            APP_LOG_ERR("nf: population of %u addresses could not be built", cfg.dst_pop);
            return -1;
        }
    }
    int r = -1;
    switch (cfg.nf) {
    case NfKind::Nat: r = build_nat(cfg, socket); break;
    case NfKind::Lb: r = build_lb(cfg, socket); break;
    case NfKind::L3fwd: r = build_l3fwd(cfg, socket, port_mac, selftest); break;
    case NfKind::Stats: r = build_stats(cfg, socket); break;
    case NfKind::Billing: r = build_billing(cfg, socket); break;
    case NfKind::None: r = 0; break;
    }
    if (r == 0)
        APP_LOG_INFO("nf %s: tables for %u destinations (seed %" PRIu64 ") built in %.1f s", nf_kind_name(cfg.nf),
                     cfg.dst_pop, cfg.dst_seed, static_cast<double>(rte_rdtsc() - t0) / rte_get_tsc_hz());
    return r;
}

NfLcore *lcore_new(NfKind kind, int socket)
{
    auto *c = static_cast<NfLcore *>(zalloc("nf_lcore", sizeof(NfLcore), socket));
    if (c == nullptr)
        return nullptr;
    c->kind = kind;
    switch (kind) {
    case NfKind::Stats: c->cnt_bytes = sizeof(FlowCnt) * (g_t.nflows + 1ull); break;
    case NfKind::Billing: c->cnt_bytes = sizeof(SubCnt) * (g_t.nsubs + 1ull); break;
    case NfKind::Lb: c->cnt_bytes = sizeof(uint64_t) * g_t.lb_pool; break;
    default: break;
    }
    if (c->cnt_bytes != 0) {
        c->cnt = zalloc("nf_lcore_cnt", c->cnt_bytes, socket);
        if (c->cnt == nullptr) {
            rte_free(c);
            return nullptr;
        }
    }
    return c;
}

void lcore_free(NfLcore *c)
{
    if (c == nullptr)
        return;
    rte_free(c->cnt);
    rte_free(c);
}

void tables_free()
{
    if (g_t.nat)
        rte_hash_free(g_t.nat);
    if (g_t.flows)
        rte_hash_free(g_t.flows);
    if (g_t.fib)
        rte_fib_free(g_t.fib);
    rte_free(g_t.maglev);
    rte_free(g_t.backends);
    rte_free(g_t.nh);
    rte_free(g_t.sub_plan);
    g_t = NfTables();
}

} /* namespace */

void nf_mbufs(NfLcore *c, struct rte_mbuf **pkts, uint16_t n, WorkerStats &s)
{
    nf_burst<MbufView>(c, reinterpret_cast<void *const *>(pkts), n, s);
}

void nf_tokens(NfLcore *c, void *const *tok, uint16_t n, WorkerStats &s)
{
    nf_burst<TokView>(c, tok, n, s);
}

uint16_t nf_take_drops(NfLcore *c, struct rte_mbuf **pkts, WorkerStats &s)
{
    const uint16_t n = c->ndrop;
    for (uint16_t k = 0; k < n; k++) {
        rte_pktmbuf_free(pkts[c->drop_idx[k]]);
        pkts[c->drop_idx[k]] = nullptr;
    }
    c->ndrop = 0;
    s.app_drops += n;
    return n;
}

/* ── set-up, report, tear-down ─────────────────────────────────────────── */

int nf_init(AppState &st)
{
    const AppConfig &cfg = st.cfg;
    if (cfg.nf == NfKind::None)
        return 0;
    int socket = rte_eth_dev_socket_id(st.port_id);
    if (socket < 0)
        socket = static_cast<int>(rte_socket_id());
    struct rte_ether_addr mac;
    if (rte_eth_macaddr_get(st.port_id, &mac) != 0) {
        APP_LOG_ERR("nf: cannot read the port's MAC");
        return -1;
    }
    if (nf_build(cfg, socket, mac, false) < 0)
        return -1;
    unsigned n = 0;
    for (unsigned i = 0; i < st.nb_workers; i++) {
        WorkerCtx &w = st.workers[i];
        /* Every lcore that processes packets: plain workers, distributor
         * workers and masters that take a share themselves (--dist-self). */
        const bool runs = w.dist_role == DistRole::None || w.dist_role == DistRole::Worker ||
                          (w.dist_role == DistRole::Master && cfg.dist_self > 0);
        if (!runs)
            continue;
        w.nf = lcore_new(cfg.nf, static_cast<int>(rte_lcore_to_socket_id(w.lcore_id)));
        if (w.nf == nullptr)
            return -1;
        n++;
    }
    APP_LOG_INFO("nf %s on %u lcore(s), tables on socket %d", nf_kind_name(cfg.nf), n, socket);
    return 0;
}

void nf_report(AppState &st)
{
    const AppConfig &cfg = st.cfg;
    if (cfg.nf == NfKind::None)
        return;
    uint64_t pkts = 0, miss = 0, cyc = 0;
    std::vector<const NfLcore *> lc;
    for (unsigned i = 0; i < st.nb_workers; i++) {
        const WorkerCtx &w = st.workers[i];
        if (w.nf == nullptr)
            continue;
        lc.push_back(w.nf);
        pkts += w.stats.nf_pkts;
        miss += w.stats.nf_miss;
        cyc += w.stats.nf_cycles;
    }
    struct rte_eth_stats es;
    const bool have_port = rte_eth_stats_get(st.port_id, &es) == 0;
    const bool port_check = have_port && !cfg.dist(); /* the distributor's rings may hold a few at the stop */
    printf("\n=== NF %s (whole run, %zu lcores) ===\n", nf_kind_name(cfg.nf), lc.size());
    printf("NF packets %" PRIu64 ", misses %" PRIu64 ", %.1f ns/pkt\n", pkts, miss,
           pkts ? 1e9 * static_cast<double>(cyc) / static_cast<double>(pkts) / static_cast<double>(st.tsc_hz) : 0.0);
    auto check = [](const char *what, uint64_t a, uint64_t b) {
        printf("NF check: %s %" PRIu64 " == %" PRIu64 ": %s\n", what, a, b, a == b ? "PASS" : "FAIL");
    };
    check("misses", miss, 0);
    if (have_port)
        printf("NF port: RX packets %" PRIu64 ", RX bytes %" PRIu64 "\n", es.ipackets, es.ibytes);
    if (port_check)
        check("NF packets == port RX packets:", pkts, es.ipackets);
    if (cfg.nf == NfKind::Stats) {
        uint64_t p = 0, b = 0, seen = 0, top = 0;
        for (uint32_t f = 0; f <= g_t.nflows; f++) {
            uint64_t fp = 0, fb = 0;
            for (const NfLcore *c : lc) {
                fp += static_cast<const FlowCnt *>(c->cnt)[f].pkts;
                fb += static_cast<const FlowCnt *>(c->cnt)[f].bytes;
            }
            p += fp;
            b += fb;
            if (f < g_t.nflows && fp) {
                seen++;
                top = std::max(top, fp);
            }
        }
        printf("NF stats: %" PRIu64 " packets, %" PRIu64 " bytes in %" PRIu64 " of %u flows; top flow %.2f %%\n", p, b,
               seen, g_t.nflows, p ? 100.0 * static_cast<double>(top) / static_cast<double>(p) : 0.0);
        check("stats packets == NF packets:", p, pkts);
        if (port_check)
            check("stats bytes == port RX bytes:", b, es.ibytes);
    } else if (cfg.nf == NfKind::Billing) {
        uint64_t p = 0, b = 0, u = 0, billed = 0;
        for (uint32_t s = 0; s <= g_t.nsubs; s++) {
            uint64_t sp = 0;
            for (const NfLcore *c : lc) {
                const SubCnt &e = static_cast<const SubCnt *>(c->cnt)[s];
                sp += e.pkts;
                b += e.bytes;
                u += e.units;
            }
            p += sp;
            billed += s < g_t.nsubs && sp;
        }
        printf("NF billing: %" PRIu64 " packets, %" PRIu64 " bytes, %" PRIu64 " units, %" PRIu64 " of %u subscribers billed\n",
               p, b, u, billed, g_t.nsubs);
        check("billing packets == NF packets:", p, pkts);
        if (port_check)
            check("billing bytes == port RX bytes:", b, es.ibytes);
    } else if (cfg.nf == NfKind::Lb) {
        uint64_t total = 0, mx = 0, used = 0;
        for (uint32_t g = 0; g < g_t.lb_pool; g++) {
            uint64_t v = 0;
            for (const NfLcore *c : lc)
                v += static_cast<const uint64_t *>(c->cnt)[g];
            total += v;
            mx = std::max(mx, v);
            used += v != 0;
        }
        printf("NF lb: %" PRIu64 " packets over %" PRIu64 " of %u backends; busiest %.2fx the mean\n", total, used,
               g_t.lb_pool, used && total ? static_cast<double>(mx) * static_cast<double>(used) / static_cast<double>(total) : 0.0);
        check("lb packets == NF packets - misses:", total, pkts - miss);
    }
}

void nf_cleanup(AppState &st)
{
    for (unsigned i = 0; i < st.nb_workers; i++) {
        lcore_free(st.workers[i].nf);
        st.workers[i].nf = nullptr;
    }
    tables_free();
}

/* ── self-test ─────────────────────────────────────────────────────────── */

namespace {

constexpr uint32_t ST_LEN = 124; /* a 128-byte frame on the wire, without FCS */
const uint8_t ST_MAC_DUT[6] = {0x02, 0, 0, 0, 0, 0x51};
const uint8_t ST_MAC_REQ[6] = {0x02, 0, 0, 0, 0, 0x50};

void full_cksum(uint8_t *x)
{
    auto *ip = reinterpret_cast<struct rte_ipv4_hdr *>(x + 14);
    ip->hdr_checksum = 0;
    ip->hdr_checksum = rte_ipv4_cksum(ip);
}

/* Longest-prefix match over the prefixes as added (last add wins). */
struct RefLpm {
    std::vector<std::unordered_map<uint32_t, uint32_t>> by_depth = std::vector<std::unordered_map<uint32_t, uint32_t>>(33);
    uint32_t def = 0;
    void build(const std::vector<Route> &r, uint32_t d)
    {
        def = d;
        for (const Route &e : r)
            by_depth[e.depth][e.prefix] = e.value;
    }
    uint32_t lookup(uint32_t a) const
    {
        for (int d = 32; d >= 1; d--) {
            const auto it = by_depth[d].find(a & prefix_mask(static_cast<uint32_t>(d)));
            if (it != by_depth[d].end())
                return it->second;
        }
        return def;
    }
};

} /* namespace */

int nf_selftest(AppState &st)
{
    AppConfig &cfg = st.cfg;
    const struct rte_ether_addr port_mac = {{0x02, 0, 0, 0, 0, 0x01}};
    if (nf_build(cfg, SOCKET_ID_ANY, port_mac, true) < 0)
        return 1;
    NfLcore *lc = lcore_new(cfg.nf, SOCKET_ID_ANY);
    if (lc == nullptr)
        return 1;
    const uint32_t N = cfg.dst_pop;
    const uint64_t total = cfg.nf_selftest;

    /* Input frames: Zipf destinations from the population, 1 % outside it,
     * 1 % with an SPI no flow uses, 0.5 % not IPv4. */
    std::mt19937_64 g(mix64(cfg.dst_seed ^ 0x5354ull));
    ZipfSampler zipf;
    zipf.init(N, cfg.dst_zipf);
    const std::vector<uint32_t> pop2 = pop_build(2 * N, cfg.dst_seed);
    std::vector<uint8_t> in(total * ST_LEN), want(total * ST_LEN);
    for (uint64_t i = 0; i < total; i++) {
        uint8_t *x = &in[i * ST_LEN];
        memset(x, 0, ST_LEN);
        memcpy(x, ST_MAC_DUT, 6);
        memcpy(x + 6, ST_MAC_REQ, 6);
        const uint32_t kind = static_cast<uint32_t>(g() % 1000);
        st16(x + OFF_ETYPE, kind < 5 ? RTE_BE16(RTE_ETHER_TYPE_IPV6) : RTE_BE16(RTE_ETHER_TYPE_IPV4));
        const uint32_t src = static_cast<uint32_t>(g() % 2);
        const uint32_t dst = kind < 15 ? pop2[N + g() % N] : g_t.pop[zipf.draw(g)];
        const uint32_t spi = kind >= 15 && kind < 25 ? cfg.nf_spi_base + cfg.nf_spi_n : cfg.nf_spi_base + src;
        auto *ip = reinterpret_cast<struct rte_ipv4_hdr *>(x + 14);
        ip->version_ihl = 0x45;
        ip->total_length = rte_cpu_to_be_16(ST_LEN - 14);
        ip->time_to_live = 64;
        ip->next_proto_id = 50;
        ip->src_addr = rte_cpu_to_be_32(0x01010101u + src);
        ip->dst_addr = rte_cpu_to_be_32(dst);
        full_cksum(x);
        st32(x + OFF_L4, rte_cpu_to_be_32(spi));
        st32(x + OFF_L4 + 4, rte_cpu_to_be_32(static_cast<uint32_t>(i)));
    }

    /* The reference: what each frame must look like afterwards, the misses
     * and the counters, computed scalar and independently of the burst code. */
    std::unordered_map<uint32_t, uint32_t> pop_index;
    for (uint32_t i = 0; i < N; i++)
        pop_index[g_t.pop[i]] = i;
    RefLpm ref;
    if (cfg.nf == NfKind::L3fwd)
        ref.build(g_t.routes, 0);
    else if (cfg.nf == NfKind::Billing)
        ref.build(g_t.routes, g_t.nsubs);
    std::unordered_map<uint32_t, FlowCnt> ref_flow;
    std::unordered_map<uint32_t, SubCnt> ref_sub;
    std::vector<uint64_t> ref_be(g_t.lb_pool, 0);
    uint64_t ref_miss = 0;
    memcpy(want.data(), in.data(), in.size());
    for (uint64_t i = 0; i < total; i++) {
        uint8_t *x = &want[i * ST_LEN];
        if (!parse_ok(x, ST_LEN)) {
            ref_miss++;
            if (cfg.nf == NfKind::Stats) {
                ref_flow[g_t.nflows].pkts++;
                ref_flow[g_t.nflows].bytes += ST_LEN;
            } else if (cfg.nf == NfKind::Billing) {
                ref_sub[g_t.nsubs].pkts++;
                ref_sub[g_t.nsubs].bytes += ST_LEN;
            }
            continue;
        }
        const uint32_t dst = rte_be_to_cpu_32(ld32(x + OFF_DST));
        auto *ip = reinterpret_cast<struct rte_ipv4_hdr *>(x + 14);
        switch (cfg.nf) {
        case NfKind::Nat: {
            const auto it = pop_index.find(dst);
            if (it == pop_index.end()) {
                ref_miss++;
                break;
            }
            ip->dst_addr = rte_cpu_to_be_32(0x0A000000u | it->second);
            full_cksum(x);
            break;
        }
        case NfKind::Lb: {
            const uint32_t svc = rte_hash_crc_4byte(ld32(x + OFF_DST), g_t.lb_seed_svc) & g_t.lb_mask;
            const uint32_t h = rte_hash_crc(x + OFF_SRC, 12, g_t.lb_seed_flow);
            const uint64_t idx = (static_cast<uint64_t>(h) * g_t.lb_m) >> 32;
            const uint16_t be = g_t.maglev[static_cast<size_t>(svc) * g_t.lb_m + idx];
            ip->dst_addr = rte_cpu_to_be_32(0xAC100000u + be + 1);
            const uint8_t mac[6] = {0x02, 0, 0, 0, static_cast<uint8_t>(be >> 8), static_cast<uint8_t>(be)};
            memcpy(x, mac, 6);
            full_cksum(x);
            ref_be[be]++;
            break;
        }
        case NfKind::L3fwd: {
            const uint32_t nh = ref.lookup(dst);
            const uint8_t mac[6] = {0x02, 0xAA, 0x00, 0x00, static_cast<uint8_t>(nh >> 8), static_cast<uint8_t>(nh)};
            memcpy(x, mac, 6);
            memcpy(x + 6, port_mac.addr_bytes, 6);
            ip->time_to_live--;
            full_cksum(x);
            break;
        }
        case NfKind::Stats: {
            const uint32_t spi = rte_be_to_cpu_32(ld32(x + OFF_L4));
            const auto it = pop_index.find(dst);
            uint32_t id = g_t.nflows;
            if (it != pop_index.end() && spi >= cfg.nf_spi_base && spi < cfg.nf_spi_base + cfg.nf_spi_n)
                id = (spi - cfg.nf_spi_base) * N + it->second;
            else
                ref_miss++;
            ref_flow[id].pkts++;
            ref_flow[id].bytes += ST_LEN;
            break;
        }
        case NfKind::Billing: {
            const uint32_t sub = ref.lookup(dst);
            SubCnt &e = ref_sub[sub];
            e.pkts++;
            e.bytes += ST_LEN;
            if (sub == g_t.nsubs)
                ref_miss++;
            else
                e.units += (static_cast<uint64_t>(ST_LEN) * g_t.plans[g_t.sub_plan[sub]].rate) >> g_t.plans[g_t.sub_plan[sub]].shift;
            break;
        }
        case NfKind::None: break;
        }
    }

    /* Maglev: each service's table spreads its slots over its backends
     * within one slot of each other. */
    uint64_t lb_bad = 0;
    if (cfg.nf == NfKind::Lb)
        for (uint32_t s = 0; s <= g_t.lb_mask; s++) {
            std::unordered_map<uint16_t, uint32_t> share;
            for (uint32_t c = 0; c < g_t.lb_m; c++)
                share[g_t.maglev[static_cast<size_t>(s) * g_t.lb_m + c]]++;
            uint32_t lo = UINT32_MAX, hi = 0;
            for (const auto &kv : share) {
                lo = std::min(lo, kv.second);
                hi = std::max(hi, kv.second);
            }
            lb_bad += share.size() != cfg.nf_lb_backends || hi - lo > 1;
        }

    /* Both burst paths, burst sizes cycling through odd and chunk-edge values. */
    static const uint16_t sizes[] = {1, 7, 32, 64, 65, 512};
    struct rte_mempool *mp = rte_pktmbuf_pool_create("nf_st_pool", 1023, 0, 0, RTE_MBUF_DEFAULT_BUF_SIZE, SOCKET_ID_ANY);
    auto *buf = static_cast<uint8_t *>(rte_malloc("nf_st_buf", 512 * ST_LEN, RTE_CACHE_LINE_SIZE));
    if (mp == nullptr || buf == nullptr) {
        APP_LOG_ERR("nf self-test: cannot allocate its mbufs: %s", rte_strerror(rte_errno));
        return 1;
    }
    int fails = 0;
    for (int pass = 0; pass < 2; pass++) {
        const bool tokens = pass == 1;
        if (lc->cnt)
            memset(lc->cnt, 0, lc->cnt_bytes);
        WorkerStats ws;
        uint64_t bad = 0, i = 0;
        unsigned si = 0;
        struct rte_mbuf *m[512];
        void *tok[512];
        while (i < total) {
            const uint16_t b = static_cast<uint16_t>(std::min<uint64_t>(sizes[si++ % 6], total - i));
            if (tokens) {
                for (uint16_t j = 0; j < b; j++) {
                    memcpy(buf + j * ST_LEN, &in[(i + j) * ST_LEN], ST_LEN);
                    tok[j] = reinterpret_cast<void *>(reinterpret_cast<uintptr_t>(buf + j * ST_LEN) |
                                                      (static_cast<uint64_t>(ST_LEN) << 48));
                }
                nf_tokens(lc, tok, b, ws);
                for (uint16_t j = 0; j < b; j++)
                    bad += memcmp(buf + j * ST_LEN, &want[(i + j) * ST_LEN], ST_LEN) != 0;
            } else {
                if (rte_pktmbuf_alloc_bulk(mp, m, b) != 0) {
                    APP_LOG_ERR("nf self-test: mbuf allocation failed");
                    return 1;
                }
                for (uint16_t j = 0; j < b; j++) {
                    memcpy(rte_pktmbuf_append(m[j], ST_LEN), &in[(i + j) * ST_LEN], ST_LEN);
                }
                nf_mbufs(lc, m, b, ws);
                for (uint16_t j = 0; j < b; j++) {
                    bad += memcmp(rte_pktmbuf_mtod(m[j], uint8_t *), &want[(i + j) * ST_LEN], ST_LEN) != 0;
                    rte_pktmbuf_free(m[j]);
                }
            }
            i += b;
        }
        uint64_t cnt_bad = 0;
        if (cfg.nf == NfKind::Stats) {
            const auto *c = static_cast<const FlowCnt *>(lc->cnt);
            uint64_t sum = 0;
            for (uint32_t f = 0; f <= g_t.nflows; f++)
                sum += c[f].pkts;
            for (const auto &kv : ref_flow)
                cnt_bad += c[kv.first].pkts != kv.second.pkts || c[kv.first].bytes != kv.second.bytes;
            cnt_bad += sum != total;
        } else if (cfg.nf == NfKind::Billing) {
            const auto *c = static_cast<const SubCnt *>(lc->cnt);
            uint64_t sum = 0;
            for (uint32_t s = 0; s <= g_t.nsubs; s++)
                sum += c[s].pkts;
            for (const auto &kv : ref_sub)
                cnt_bad += c[kv.first].pkts != kv.second.pkts || c[kv.first].bytes != kv.second.bytes ||
                           c[kv.first].units != kv.second.units;
            cnt_bad += sum != total;
        } else if (cfg.nf == NfKind::Lb) {
            const auto *c = static_cast<const uint64_t *>(lc->cnt);
            for (uint32_t b = 0; b < g_t.lb_pool; b++)
                cnt_bad += c[b] != ref_be[b];
        }
        const bool ok = bad == 0 && cnt_bad == 0 && ws.nf_miss == ref_miss && ws.nf_pkts == total && lb_bad == 0;
        fails += !ok;
        printf("NF self-test %s, %s path: %" PRIu64 " frames, %" PRIu64 " differ from the reference, %" PRIu64
               " counter mismatches, misses %" PRIu64 " (reference %" PRIu64 "), Maglev tables off balance %" PRIu64
               ", %.1f ns/pkt: %s\n",
               nf_kind_name(cfg.nf), tokens ? "token" : "mbuf", total, bad, cnt_bad, ws.nf_miss, ref_miss, lb_bad,
               1e9 * static_cast<double>(ws.nf_cycles) / static_cast<double>(total) / static_cast<double>(rte_get_tsc_hz()),
               ok ? "PASS" : "FAIL");
    }
    rte_free(buf);
    rte_mempool_free(mp);
    lcore_free(lc);
    tables_free();
    return fails ? 1 : 0;
}
