/* The destination population (--dst-pop): N distinct IPv4 unicast addresses
 * scattered over the address space, the same on both hosts for the same
 * (N, seed). The requester draws each packet's outer destination from it, rank
 * r with Zipf probability ~ 1 / (r + 1)^s; the responder's NF tables (nf.cpp)
 * are built for it. Addresses are pop[r]: a 4-round Feistel bijection on 32
 * bits applied to i = 0, 1, ..., keeping the global-unicast results, so the
 * hot ranks are spread over the space instead of packed into one prefix
 * (which would leave a route table cache-resident). Header-only; init time
 * only, nothing here runs per packet. */
#pragma once

#include <cmath>
#include <cstdint>
#include <random>
#include <vector>

static inline uint32_t pop_round(uint32_t half, uint32_t key)
{
    uint32_t h = (half ^ key) * 0x9E3779B1u;
    h ^= h >> 15;
    h *= 0x85EBCA77u;
    h ^= h >> 13;
    return h & 0xFFFFu;
}

/* A bijection of the 32-bit space. */
static inline uint32_t pop_feistel(uint32_t v, uint64_t seed)
{
    uint32_t l = v >> 16, r = v & 0xFFFFu;
    for (uint32_t i = 0; i < 4; i++) {
        const uint32_t key = static_cast<uint32_t>(seed >> (16 * i)) * 2654435761u + i * 0x632BE5ABu;
        const uint32_t t = r;
        r = l ^ pop_round(r, key);
        l = t;
    }
    return (l << 16) | r;
}

/* Global unicast, outside the ranges the test itself uses: 10/8 (NAT's
 * private side), 172.16/12 (LB backends), the requester's 1.1.1.0/24 sources
 * and its 2.2.2.0/24 template destination. Host byte order. */
static inline bool pop_valid(uint32_t a)
{
    const uint32_t o = a >> 24;
    if (o == 0 || o == 10 || o == 127 || o >= 224)
        return false;
    if ((a & 0xFFC00000u) == 0x64400000u) /* 100.64/10 */
        return false;
    if ((a & 0xFFFF0000u) == 0xA9FE0000u) /* 169.254/16 */
        return false;
    if ((a & 0xFFF00000u) == 0xAC100000u) /* 172.16/12 */
        return false;
    if ((a & 0xFFFF0000u) == 0xC0A80000u) /* 192.168/16 */
        return false;
    if ((a & 0xFFFFFF00u) == 0x01010100u || (a & 0xFFFFFF00u) == 0x02020200u)
        return false;
    return true;
}

/* The first n population addresses (host byte order), rank order. pop_build(2n)
 * extends pop_build(n), so entries n.. of a longer build are addresses that
 * are NOT in the population of n (the self-test's misses). */
static inline std::vector<uint32_t> pop_build(uint32_t n, uint64_t seed)
{
    std::vector<uint32_t> v;
    v.reserve(n);
    for (uint64_t i = 0; v.size() < n && i <= 0xFFFFFFFFull; i++) {
        const uint32_t a = pop_feistel(static_cast<uint32_t>(i), seed);
        if (pop_valid(a))
            v.push_back(a);
    }
    return v;
}

/* Zipf over ranks 0..n-1 with exponent s (0 = uniform), drawn by inverse CDF. */
struct ZipfSampler {
    std::vector<double> cdf;

    void init(uint32_t n, double s)
    {
        cdf.resize(n);
        double acc = 0;
        for (uint32_t r = 0; r < n; r++) {
            acc += s == 0 ? 1.0 : 1.0 / std::pow(static_cast<double>(r) + 1.0, s);
            cdf[r] = acc;
        }
        for (uint32_t r = 0; r < n; r++)
            cdf[r] /= acc;
        cdf[n - 1] = 1.0;
    }

    /* Probability of rank r. */
    double p(uint32_t r) const { return r == 0 ? cdf[0] : cdf[r] - cdf[r - 1]; }

    uint32_t draw(std::mt19937_64 &g) const
    {
        const double u = std::uniform_real_distribution<double>(0.0, 1.0)(g);
        uint32_t lo = 0, hi = static_cast<uint32_t>(cdf.size() - 1);
        while (lo < hi) {
            const uint32_t mid = lo + (hi - lo) / 2;
            if (cdf[mid] < u)
                lo = mid + 1;
            else
                hi = mid;
        }
        return lo;
    }
};
