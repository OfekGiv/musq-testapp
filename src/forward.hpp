/* Per-packet forwarding helpers shared by the responder loop and by the
 * software distributor's master and worker loops (dist.cpp): sending on a
 * worker's own TX queue, the header swap and the mock work. Header-only so
 * every loop inlines them. */
#pragma once

#include "app.hpp"
#include "lane_epoch.hpp"
#include "nf.hpp"
#include "work.hpp"

#include <rte_ethdev.h>
#include <rte_prefetch.h>

#include <cstring>

#ifdef __SSSE3__
#include <tmmintrin.h>
#endif

/* Packets ahead whose header line is prefetched before it is rewritten: the NIC
 * wrote it to the LLC (DDIO), a few hundred cycles of lookahead hides the load. */
constexpr uint16_t HDR_PREFETCH = 8;

/* The --work sampler, set up by responder_init(). */
extern WorkSampler g_sampler;
/* --reply-src (network order), 0 = off; set by responder_init(). */
extern rte_be32_t g_reply_src;

/* --reply-src: the response's IPv4 source becomes src, the header checksum
 * updated incrementally (RFC 1624). After the swap. */
static __rte_always_inline void reply_from(uint8_t *data, rte_be32_t src)
{
    auto *eth = reinterpret_cast<struct rte_ether_hdr *>(data);
    if (eth->ether_type != rte_cpu_to_be_16(RTE_ETHER_TYPE_IPV4))
        return;
    auto *ip = reinterpret_cast<struct rte_ipv4_hdr *>(eth + 1);
    const uint32_t from = ip->src_addr, to = src;
    uint32_t s = static_cast<uint16_t>(~ip->hdr_checksum);
    s += static_cast<uint16_t>(~from) + static_cast<uint16_t>(~(from >> 16));
    s += (to & 0xFFFFu) + (to >> 16);
    s = (s & 0xFFFFu) + (s >> 16);
    s = (s & 0xFFFFu) + (s >> 16);
    ip->hdr_checksum = static_cast<uint16_t>(~s);
    ip->src_addr = src;
}

/* rte_eth_tx_burst on the worker's own queue; anything refused is freed (l3fwd
 * send_burst / korba flush_tx_batch). Never more than tx_burst packets per call:
 * under mu_sq one call is one eMPW slot. */
static inline uint16_t tx_send(WorkerCtx *w, uint16_t queue, struct rte_mbuf **m, uint16_t n)
{
    const uint16_t sent = rte_eth_tx_burst(w->port_id, queue, m, n);
    w->stats.tx_pkts += sent;
    if (unlikely(sent < n)) {
        w->stats.tx_drops += static_cast<uint64_t>(n - sent);
        for (uint16_t i = sent; i < n; i++)
            rte_pktmbuf_free(m[i]);
    }
    return sent;
}

/* A burst that may hold packets the responder dropped (nullptr, --test-drop-every):
 * runs of packets go out with rte_eth_tx_burst, runs of drops become empty slots
 * on a mu_sq / --sw-sq lane (rte_pmd_mlx5_tx_skip), at their place in the lane's
 * sequence, so the lane stays in step with the NIC's round robin; elsewhere, or
 * with --skip-holes off, a drop is nothing. A refusal frees the rest, as tx_send. */
static inline uint16_t tx_send_holes(WorkerCtx *w, uint16_t queue, struct rte_mbuf **m, uint16_t n)
{
    uint16_t i = 0, sent_all = 0;
    while (i < n) {
        uint16_t j = i;
        if (m[i] == nullptr) {
            while (j < n && m[j] == nullptr)
                j++;
            const uint16_t h = static_cast<uint16_t>(j - i);
            const int k = w->skip_holes ? g_lane_tx_skip(w->port_id, queue, h) : 0;
            const uint16_t done = k > 0 ? static_cast<uint16_t>(k) : 0;
            w->stats.tx_skips += done;
            w->stats.skip_fail += static_cast<uint64_t>(h - done);
            i = j;
            continue;
        }
        while (j < n && m[j] != nullptr)
            j++;
        const uint16_t len = static_cast<uint16_t>(j - i);
        const uint16_t sent = rte_eth_tx_burst(w->port_id, queue, m + i, len);
        w->stats.tx_pkts += sent;
        sent_all = static_cast<uint16_t>(sent_all + sent);
        if (unlikely(sent < len)) {
            for (uint16_t x = static_cast<uint16_t>(i + sent); x < n; x++) {
                if (m[x] != nullptr) {
                    rte_pktmbuf_free(m[x]);
                    w->stats.tx_drops++;
                } else {
                    w->stats.skip_fail++;
                }
            }
            return sent_all;
        }
        i = j;
    }
    return sent_all;
}

static inline void flush_txbuf(WorkerCtx *w, WorkerCtx::TxBuf &b)
{
    if (b.len == 0)
        return;
    if (unlikely(b.holes))
        tx_send_holes(w, b.queue_id, b.m, b.len);
    else
        tx_send(w, b.queue_id, b.m, b.len);
    b.len = 0;
    b.holes = false;
}

/* --tx-lanes > 1: the same, and keep this lane's own share of the counters. */
static inline void flush_lane(WorkerCtx *w, WorkerCtx::TxBuf &b)
{
    if (b.len == 0)
        return;
    const uint16_t sent = tx_send(w, b.queue_id, b.m, b.len);
    b.tx_pkts += sent;
    b.tx_drops += static_cast<uint64_t>(b.len - sent);
    b.len = 0;
}

/* Swap the headers so the packet goes back to its sender. Swapping IPv4
 * addresses and UDP ports keeps both checksums valid (one's-complement sums are
 * order independent), so nothing is recomputed and no TX offload is needed. */
static __rte_always_inline bool swap_headers_data(uint8_t *data, SwapMode mode)
{
    auto *eth = reinterpret_cast<struct rte_ether_hdr *>(data);
    if (mode == SwapMode::L2L3 || mode == SwapMode::L2) {
#ifdef __SSSE3__
        /* dst and src MAC (bytes 0-5, 6-11) swapped in one 16-byte shuffle;
         * bytes 12-15 (ether type, start of the IP header) are written back
         * unchanged. Every frame is at least 60 bytes. */
        const __m128i mac_swap = _mm_setr_epi8(6, 7, 8, 9, 10, 11, 0, 1, 2, 3, 4, 5, 12, 13, 14, 15);
        auto *v = reinterpret_cast<__m128i *>(eth);
        _mm_storeu_si128(v, _mm_shuffle_epi8(_mm_loadu_si128(v), mac_swap));
#else
        struct rte_ether_addr tmp;
        rte_ether_addr_copy(&eth->src_addr, &tmp);
        rte_ether_addr_copy(&eth->dst_addr, &eth->src_addr);
        rte_ether_addr_copy(&tmp, &eth->dst_addr);
#endif
    }
    if (eth->ether_type != rte_cpu_to_be_16(RTE_ETHER_TYPE_IPV4))
        return false;
    if (mode != SwapMode::L2L3 && mode != SwapMode::L3)
        return true;
    auto *ip = reinterpret_cast<struct rte_ipv4_hdr *>(eth + 1);
    const rte_be32_t tip = ip->src_addr;
    ip->src_addr = ip->dst_addr;
    ip->dst_addr = tip;
    if (ip->next_proto_id == IPPROTO_UDP) {
        auto *udp = reinterpret_cast<struct rte_udp_hdr *>(
            reinterpret_cast<uint8_t *>(ip) + ((ip->version_ihl & 0x0f) << 2));
        const rte_be16_t tp = udp->src_port;
        udp->src_port = udp->dst_port;
        udp->dst_port = tp;
    }
    return true;
}

static __rte_always_inline bool swap_headers(struct rte_mbuf *m, SwapMode mode)
{
    return swap_headers_data(rte_pktmbuf_mtod(m, uint8_t *), mode);
}

/* --test-drop-every K: drop every K-th packet of the lcore after processing, as
 * an NF that drops would; the slot becomes nullptr (tx_send_holes). Returns the
 * number dropped from this burst. */
static inline uint16_t drop_every(WorkerCtx *w, struct rte_mbuf **pkts, uint16_t n, uint32_t every)
{
    uint16_t dropped = 0;
    uint32_t c = w->drop_ctr;
    for (uint16_t i = 0; i < n; i++) {
        if (pkts[i] == nullptr) /* already dropped by the NF */
            continue;
        if (++c == every) {
            c = 0;
            rte_pktmbuf_free(pkts[i]);
            pkts[i] = nullptr;
            dropped++;
        }
    }
    w->drop_ctr = c;
    w->stats.app_drops += dropped;
    return dropped;
}

/* The responder's per-packet processing of one received burst: the network
 * function (--nf, out of line, once per burst), header prefetch, mock work
 * (--work) and header swap (--swap), counters into w->stats. nf_on, work_on,
 * header_work and swap are loop invariants of the caller. Returns the packets
 * the NF dropped (--nf-miss drop): nullptr in pkts, after all the processing. */
static __rte_always_inline uint16_t process_burst(WorkerCtx *w, struct rte_mbuf **pkts, uint16_t nb_rx,
                                                  bool nf_on, bool work_on, bool header_work, SwapMode swap)
{
    WorkerStats &s = w->stats;
    const rte_be32_t rsrc = g_reply_src;
    if (nf_on)
        nf_mbufs(w->nf, pkts, nb_rx, s);
    /* The PMD has just written each mbuf's first line, so only the packet
     * headers are prefetched. With --swap none and no work the packets go
     * back unread, as testpmd's io mode sends them. */
    if (work_on || swap != SwapMode::None) {
        const uint16_t ahead = RTE_MIN(HDR_PREFETCH, nb_rx);
        for (uint16_t i = 0; i < ahead; i++)
            rte_prefetch0(rte_pktmbuf_mtod(pkts[i], void *));
    }
    if (!work_on && swap != SwapMode::None) {
        uint64_t non_ipv4 = 0;
        for (uint16_t i = 0; i < nb_rx; i++) {
            if (i + HDR_PREFETCH < nb_rx)
                rte_prefetch0(rte_pktmbuf_mtod(pkts[i + HDR_PREFETCH], void *));
            non_ipv4 += !swap_headers(pkts[i], swap);
            if (rsrc)
                reply_from(rte_pktmbuf_mtod(pkts[i], uint8_t *), rsrc);
        }
        s.non_ipv4 += non_ipv4;
    }
    for (uint16_t i = 0; work_on && i < nb_rx; i++) {
        if (i + HDR_PREFETCH < nb_rx)
            rte_prefetch0(rte_pktmbuf_mtod(pkts[i + HDR_PREFETCH], void *));
        struct rte_mbuf *m = pkts[i];

        request_header *rh = nullptr;
        struct rte_udp_hdr *rh_udp = nullptr;
        uint64_t cyc;
        if (header_work) {
            rh = find_request_header(m, &rh_udp);
            cyc = rh ? static_cast<uint64_t>(rh->processing_time_us) * g_sampler.cycles_per_us : 0;
        } else {
            cyc = sample_cycles(g_sampler, w->prng, m);
        }
        if (cyc) {
            busy_wait_cycles(cyc);
            s.work_cycles += cyc;
        }
        if (!swap_headers(m, swap))
            s.non_ipv4++;
        if (rsrc)
            reply_from(rte_pktmbuf_mtod(m, uint8_t *), rsrc);
        if (rh) {
            rh->magic_number = RESPONSE_MAGIC;
            /* Payload changed: a UDP checksum would be wrong now, zero = none. */
            if (rh_udp)
                rh_udp->dgram_cksum = 0;
        }
    }
    return nf_on ? nf_take_drops(w->nf, pkts, s) : 0;
}
