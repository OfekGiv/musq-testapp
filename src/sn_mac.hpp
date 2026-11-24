/* SPDX-License-Identifier: BSD-3-Clause */
#pragma once
/* --sn-source mac: the ESP SN and SPI carried in the packet's destination MAC address.
 *
 * The NIC's root pipe copies the SN into the address's low 32 bits and the SPI's low 16 bits above them (pipelines
 * SDK, DOCA_PIPELINES_SN_MAC), ahead of any decap, so they reach the lane in the packet's first cache line whether
 * the ESP layer is still there or not, and without a value in the completion that differs per packet (the price
 * of --sn-source meta). The lane keeps them in the mbuf as esp_strip_burst does (hash.fdir.lo = the two SPI bytes
 * as they are, a token that only has to differ between SAs; hash.fdir.hi = the SN in wire order; flag
 * RTE_MBUF_F_RX_FDIR_ID), writes the port's own address back, and places by them (SnRec::saved).
 *
 * Layouts of the six bytes (--sn-mac-layout): 0 = SN big-endian in bytes 2-5 and the SPI bits in bytes 0-1, what
 * DOCA's bit offsets 0 and 32 of a MAC field mean in its samples; 1 = SN in bytes 0-3, SPI bits in 4-5; 2 and 3 =
 * the same with the SN byte-swapped. While the ESP header is still on the packet (--esp-decap none or keep), every
 * layout is checked against it. */
#include <cstdint>
#include <cstring>

#include <rte_byteorder.h>
#include <rte_mbuf.h>

#include "app.hpp"

struct SnMac {
    uint8_t layout = 0;
    bool check = false; /* the ESP header is on the packet: compare */
    uint8_t mac[6] = {}; /* the port's address */
};

/* The first packet compared, for the caller's log line. */
struct SnMacFirst {
    bool seen = false;
    uint8_t mac[6] = {};
    uint32_t spi = 0, sn = 0;
};

/* The SN in wire order and the token, as layout l reads them. */
static __rte_always_inline void sn_mac_read(const uint8_t *d, unsigned l, uint32_t *sn_be, uint16_t *tok)
{
    uint32_t v;
    memcpy(&v, d + ((l & 1) ? 0 : 2), 4);
    memcpy(tok, d + ((l & 1) ? 4 : 0), 2);
    *sn_be = (l & 2) ? rte_bswap32(v) : v;
}

/* The comparison with the ESP header, off the fast path. */
static __rte_noinline void sn_mac_check(const SnMac &c, WorkerStats &s, struct rte_mbuf **pkts, uint16_t n,
                                        SnMacFirst &first)
{
    for (uint16_t i = 0; i < n; i++) {
        const struct rte_mbuf *m = pkts[i];
        const uint8_t *d = rte_pktmbuf_mtod(m, const uint8_t *);
        if (m->data_len < 42 || d[12] != 0x08 || d[13] != 0x00 || d[14] != 0x45 || d[23] != 50)
            continue;
        uint32_t spi_be, hdr_be, sn_be;
        uint16_t tok;
        memcpy(&spi_be, d + 34, 4);
        memcpy(&hdr_be, d + 38, 4);
        s.sn_mac_checked++;
        sn_mac_read(d, 0, &sn_be, &tok);
        s.sn_mac_ok0 += sn_be == hdr_be;
        sn_mac_read(d, 1, &sn_be, &tok);
        s.sn_mac_ok1 += sn_be == hdr_be;
        sn_mac_read(d, 2, &sn_be, &tok);
        s.sn_mac_ok2 += sn_be == hdr_be;
        sn_mac_read(d, 3, &sn_be, &tok);
        s.sn_mac_ok3 += sn_be == hdr_be;
        sn_mac_read(d, c.layout, &sn_be, &tok);
        const uint16_t low = static_cast<uint16_t>(rte_be_to_cpu_32(spi_be));
        s.sn_mac_spi_ok += tok == rte_cpu_to_be_16(low) || tok == low;
        if (!first.seen) {
            first.seen = true;
            memcpy(first.mac, d, 6);
            first.spi = rte_be_to_cpu_32(spi_be);
            first.sn = rte_be_to_cpu_32(hdr_be);
        }
    }
}

template <unsigned L>
static __rte_always_inline void sn_mac_burst_l(const SnMac &c, struct rte_mbuf **pkts, uint16_t n)
{
    uint64_t own;
    memcpy(&own, c.mac, 6);
    for (uint16_t i = 0; i < n; i++) {
        struct rte_mbuf *m = pkts[i];
        uint8_t *d = rte_pktmbuf_mtod(m, uint8_t *);
        /* every packet that reaches a lane came through the root pipe, which passes IPv4 + ESP only */
        if (unlikely(m->data_len < 34 || d[12] != 0x08 || d[13] != 0x00))
            continue;
        uint32_t sn_be;
        uint16_t tok;
        sn_mac_read(d, L, &sn_be, &tok);
        m->hash.fdir.lo = tok;
        m->hash.fdir.hi = sn_be;
        m->ol_flags |= RTE_MBUF_F_RX_FDIR_ID;
        memcpy(d, &own, 6);
    }
}

static inline void sn_mac_burst(const SnMac &c, WorkerStats &s, struct rte_mbuf **pkts, uint16_t n, SnMacFirst &first)
{
    if (unlikely(c.check))
        sn_mac_check(c, s, pkts, n, first);
    switch (c.layout) {
    case 0: sn_mac_burst_l<0>(c, pkts, n); break;
    case 1: sn_mac_burst_l<1>(c, pkts, n); break;
    case 2: sn_mac_burst_l<2>(c, pkts, n); break;
    default: sn_mac_burst_l<3>(c, pkts, n); break;
    }
}
