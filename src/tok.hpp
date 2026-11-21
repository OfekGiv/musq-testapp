/* What a software-distributor worker gets for a packet (dist.cpp): the frame
 * address (48 bits on x86-64) and its length in the top 16 bits. The mbuf
 * itself stays with the master. Shared with the NF code (nf.cpp), which runs
 * on tokens in the workers. */
#pragma once

#include <rte_mbuf.h>

#include <cstdint>

constexpr uint64_t TOK_ADDR_MASK = (1ULL << 48) - 1;

static inline void *make_tok(const struct rte_mbuf *m)
{
    const uint64_t addr = reinterpret_cast<uintptr_t>(rte_pktmbuf_mtod(m, const uint8_t *));
    return reinterpret_cast<void *>(static_cast<uintptr_t>(addr | (static_cast<uint64_t>(m->data_len) << 48)));
}

static inline uint8_t *tok_data(const void *t)
{
    return reinterpret_cast<uint8_t *>(static_cast<uintptr_t>(reinterpret_cast<uintptr_t>(t) & TOK_ADDR_MASK));
}

static inline uint16_t tok_len(const void *t)
{
    return static_cast<uint16_t>(reinterpret_cast<uintptr_t>(t) >> 48);
}
