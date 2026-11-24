/* SPDX-License-Identifier: BSD-3-Clause */
#pragma once
/* --esp-decap app: strip the ESP layer of packets that the NIC has decrypted and left as they came
 * (pipelines SDK, DOCA_PIPELINES_ESP_DECAP=keep). ESP in transport mode over IPv4, AES-GCM with an explicit IV
 * and a 16-byte ICV, as the requester's NIC builds it (esp_hw.cpp):
 *
 *   Ethernet 14 | IPv4 20, protocol 50 | SPI 4 | SN 4 | IV 8 | payload | padding | pad length 1 | next header 1 | ICV 16
 *
 * Before the layer goes, its SPI and SN are kept in the mbuf's first cache line, as they are on the wire:
 * hash.fdir.lo and hash.fdir.hi, with RTE_MBUF_F_RX_FDIR_ID as the sign that they are there. Nothing else uses
 * those fields here (no RX offload is on, no flow carries a mark), and a lane that places by SN reads them from
 * there (snrec.hpp, SnRec::saved). Then the Ethernet and IPv4 headers move 16 bytes up over the ESP header and the
 * IV, the trailer and the ICV are cut, and the IPv4 protocol, length and checksum are set for the packet that the
 * requester's NIC wrapped. The trailer is in another cache line of the packet than the headers: the one line this
 * costs beyond what the NIC's own decap would. */
#include <cstdint>
#include <cstring>

#include <rte_mbuf.h>
#include <rte_prefetch.h>

#include "app.hpp"

constexpr uint32_t ESP_STRIP_HEAD = 16; /* ESP header + explicit IV */
constexpr uint32_t ESP_STRIP_ICV = 16;
constexpr uint32_t ESP_STRIP_L2L3 = 34; /* Ethernet + IPv4 without options */

/* RFC 1624: the checksum after the 16-bit word `was` of the header became `now` (any one byte order). */
static inline uint16_t esp_strip_csum(uint16_t csum, uint16_t was, uint16_t now)
{
    uint32_t x = static_cast<uint16_t>(~csum) + static_cast<uint32_t>(static_cast<uint16_t>(~was)) + now;
    x = (x & 0xffff) + (x >> 16);
    x = (x & 0xffff) + (x >> 16);
    return static_cast<uint16_t>(~x);
}

static inline void esp_strip_burst(WorkerStats &s, struct rte_mbuf **pkts, uint16_t n)
{
    for (uint16_t i = 0; i < n; i++) {
        const struct rte_mbuf *m = pkts[i];
        rte_prefetch0(rte_pktmbuf_mtod_offset(m, const uint8_t *, m->data_len - ESP_STRIP_ICV - 2));
    }
    uint16_t done = 0;
    for (uint16_t i = 0; i < n; i++) {
        struct rte_mbuf *m = pkts[i];
        uint8_t *d = rte_pktmbuf_mtod(m, uint8_t *);
        const uint32_t len = m->data_len;
        /* IPv4 without options carrying ESP, in one segment */
        if (unlikely(len < ESP_STRIP_L2L3 + ESP_STRIP_HEAD + 2 + ESP_STRIP_ICV || d[12] != 0x08 || d[13] != 0x00 ||
                     d[14] != 0x45 || d[23] != 50 || m->nb_segs != 1))
            continue;
        uint16_t tot_be, csum, w8;
        memcpy(&tot_be, d + 16, 2);
        const uint32_t end = 14u + rte_be_to_cpu_16(tot_be); /* the IPv4 packet's end: the frame may be padded */
        if (unlikely(end > len || end < ESP_STRIP_L2L3 + ESP_STRIP_HEAD + 2 + ESP_STRIP_ICV))
            continue;
        const uint32_t pad = d[end - ESP_STRIP_ICV - 2];
        const uint8_t next = d[end - ESP_STRIP_ICV - 1];
        const uint32_t cut = ESP_STRIP_HEAD + pad + 2 + ESP_STRIP_ICV; /* everything ESP added */
        if (unlikely(ESP_STRIP_L2L3 + cut > end || (next != IPPROTO_UDP && next != IPPROTO_TCP)))
            continue;
        memcpy(&m->hash.fdir.lo, d + 34, 4); /* SPI */
        memcpy(&m->hash.fdir.hi, d + 38, 4); /* SN */
        m->ol_flags |= RTE_MBUF_F_RX_FDIR_ID;
        /* IPv4: total length and protocol, the checksum following both */
        const uint16_t new_tot_be = rte_cpu_to_be_16(static_cast<uint16_t>(end - 14 - cut));
        memcpy(&csum, d + 24, 2);
        memcpy(&w8, d + 22, 2); /* TTL, protocol */
        csum = esp_strip_csum(csum, tot_be, new_tot_be);
        memcpy(d + 16, &new_tot_be, 2);
        d[23] = next;
        uint16_t w8n;
        memcpy(&w8n, d + 22, 2);
        csum = esp_strip_csum(csum, w8, w8n);
        memcpy(d + 24, &csum, 2);
        memmove(d + ESP_STRIP_HEAD, d, ESP_STRIP_L2L3);
        m->data_off = static_cast<uint16_t>(m->data_off + ESP_STRIP_HEAD);
        m->data_len = static_cast<uint16_t>(end - cut);
        m->pkt_len = m->data_len;
        done++;
    }
    s.esp_stripped += done;
    s.esp_strip_bad += static_cast<uint16_t>(n - done);
}
