/* --sn-recovery: SN-indexed placement on mu_sq / --sw-sq --sw-sq-stride lanes
 * (docs/drop-recovery-design.md, R1 in its eager form), and the responder's
 * silent-loss injectors (--test-rx-loss, --test-stall-us).
 *
 * Lane i of a group of N, one packet per slot, fills its k-th slot with the
 * k-th packet it hands the PMD; esp_rr steers SN s to lane s mod N, and the
 * SA starts at SN 0, so on a clean run the k-th packet of lane i is SN
 * k*N + i and the ring is in SN order. A packet the lane never posts would
 * shift every later one by a slot. Here the lane posts SN s at its position
 * (s - base) >> log2(N) instead: a gap before it becomes empty slots
 * (rte_pmd_mlx5_tx_skip), a packet behind the lane's position is freed, and
 * the lane's position (snr.posted) moves only by what the PMD accepted, so a
 * refusal leaves a gap that the lane's next packet skips. All of it is the
 * lane's own state: no cross-core access. */
#pragma once

#include "app.hpp"
#include "lane_epoch.hpp"
#include "work.hpp"

#include <rte_byteorder.h>
#include <rte_cycles.h>
#include <rte_ethdev.h>
#include <rte_mbuf.h>
#include <rte_pause.h>

#include <cstring>

/* sn_classify: the packet takes no slot (no ESP, another SA, another lane's SN). */
constexpr uint64_t SN_NOT_SLOT = UINT64_MAX;
/* A jump of more positions than this, forward or back, is taken as a new SN
 * stream (the SA restarted, or a stream far from --sn-base): the packet is
 * placed at the lane's position and counted, the lane may leave step. */
constexpr uint64_t SN_REBASE = 1ULL << 20;
/* Empty slots asked of the PMD per rte_pmd_mlx5_tx_skip call for a long gap. */
constexpr uint16_t SN_SKIP_CHUNK = 4096;

/* n empty slots on the lane, with one retry after handling the queue's
 * completions when the PMD has no room (rte_pmd_mlx5_tx_skip leaves them to the
 * next send pass, and a lane that only skips would never get room back;
 * mlx5_tx_descriptor_status handles completions without sending). Returns the
 * slots posted. */
static inline uint16_t sn_skip(WorkerCtx *w, uint16_t queue, uint16_t n)
{
    int k = g_lane_tx_skip(w->port_id, queue, n);
    uint16_t done = k > 0 ? static_cast<uint16_t>(k) : 0;
    if (unlikely(done < n)) {
        (void)rte_eth_tx_descriptor_status(w->port_id, queue, 0);
        k = g_lane_tx_skip(w->port_id, queue, static_cast<uint16_t>(n - done));
        done = static_cast<uint16_t>(done + (k > 0 ? k : 0));
        if (done < n)
            w->stats.sn_skip_short++;
    }
    w->stats.tx_skips += done;
    w->snr.posted += done;
    return done;
}

/* A gap longer than the TX buffer: cnt empty slots straight away (the buffer
 * is empty). False if the PMD had no room for all of them; the rest stays a
 * gap, which the lane's next packet asks for again (not a lost slot). */
static inline bool sn_skip_run(WorkerCtx *w, uint16_t queue, uint64_t cnt)
{
    while (cnt != 0) {
        const uint16_t h = cnt > SN_SKIP_CHUNK ? SN_SKIP_CHUNK : static_cast<uint16_t>(cnt);
        const uint16_t d = sn_skip(w, queue, h);
        cnt -= d;
        if (d < h)
            return false;
    }
    return true;
}

/* Send the lane's buffer, positions posted .. posted + len - 1 in order: runs of
 * packets with rte_eth_tx_burst, runs of nullptr as empty slots. At the first
 * refusal the rest is freed (packets count as TX refused; an empty slot not
 * posted is no loss); posted then stops there, and the next packet of the
 * lane skips the gap. */
static inline void sn_flush(WorkerCtx *w, WorkerCtx::TxBuf &b)
{
    const uint16_t n = b.len;
    if (n == 0)
        return;
    uint16_t i = 0;
    while (i < n) {
        uint16_t j = i;
        if (b.m[i] == nullptr) {
            while (j < n && b.m[j] == nullptr)
                j++;
            const uint16_t h = static_cast<uint16_t>(j - i);
            const uint16_t done = sn_skip(w, b.queue_id, h);
            i = static_cast<uint16_t>(i + done);
            if (done < h)
                break;
            continue;
        }
        while (j < n && b.m[j] != nullptr)
            j++;
        const uint16_t len = static_cast<uint16_t>(j - i);
        const uint16_t sent = rte_eth_tx_burst(w->port_id, b.queue_id, b.m + i, len);
        w->stats.tx_pkts += sent;
        w->snr.posted += sent;
        i = static_cast<uint16_t>(i + sent);
        if (sent < len)
            break;
    }
    for (; i < n; i++) {
        if (b.m[i] != nullptr) {
            rte_pktmbuf_free(b.m[i]);
            w->stats.tx_drops++;
        }
    }
    b.len = 0;
    b.holes = false;
}

/* The lane position of each packet (before the rebase offset), or SN_NOT_SLOT.
 * After process_burst, so the headers are in the cache; nullptr (dropped by the
 * NF or --test-drop-every) is left to sn_place. */
static __rte_always_inline void sn_classify(WorkerCtx *w, struct rte_mbuf **pkts, uint16_t n, uint64_t *pos)
{
    WorkerCtx::SnRec &r = w->snr;
    const uint32_t mask = (1u << r.log_n) - 1;
    for (uint16_t i = 0; i < n; i++) {
        const struct rte_mbuf *m = pkts[i];
        if (m == nullptr) {
            pos[i] = SN_NOT_SLOT;
            continue;
        }
        const uint8_t *d = rte_pktmbuf_mtod(m, const uint8_t *);
        /* IPv4 without options carrying ESP: SPI at 34, SN at 38 */
        if (unlikely(m->data_len < 42 || d[12] != 0x08 || d[13] != 0x00 || d[14] != 0x45 || d[23] != 50)) {
            pos[i] = SN_NOT_SLOT;
            continue;
        }
        uint32_t spi, sn_be;
        memcpy(&spi, d + 34, 4);
        memcpy(&sn_be, d + 38, 4);
        if (unlikely(!r.have_spi)) {
            r.spi = spi;
            r.have_spi = true;
        }
        const uint32_t rel = rte_be_to_cpu_32(sn_be) - r.base;
        if (unlikely(spi != r.spi || (rel & mask) != r.lane)) {
            pos[i] = SN_NOT_SLOT;
            continue;
        }
        /* The 64-bit SN nearest the highest one seen: continues past the 2^32
         * wrap (61 s at 70 Mpps) without an ESN. */
        const int64_t ext = static_cast<int64_t>(r.last_ext) +
                            static_cast<int32_t>(rel - static_cast<uint32_t>(r.last_ext));
        if (unlikely(ext < 0)) {
            pos[i] = SN_NOT_SLOT;
            continue;
        }
        if (static_cast<uint64_t>(ext) > r.last_ext)
            r.last_ext = static_cast<uint64_t>(ext);
        pos[i] = static_cast<uint64_t>(ext) >> r.log_n;
    }
}

/* Count the empty positions fill .. k - 1 once: a gap the lane could not skip
 * yet (no room) shows again at its next packet. */
static __rte_always_inline void sn_count_gap(WorkerCtx *w, uint64_t fill, uint64_t k)
{
    WorkerCtx::SnRec &r = w->snr;
    const uint64_t from = fill > r.gap_seen ? fill : r.gap_seen;
    if (k > from)
        w->stats.sn_gap_slots += k - from;
    if (k > r.gap_seen)
        r.gap_seen = k;
}

/* Put a classified burst into the lane's buffer at its positions and send as the
 * TX mode says (accumulate: whenever tx_burst slots are buffered, and on the drain
 * timer; immediate: at the end of the burst). A packet dropped by the NF inside
 * the burst is covered by the gap the next packet shows; one after the last
 * packet of the burst takes the next position, so its slot is not held until
 * the lane's next burst. */
static inline void sn_place(WorkerCtx *w, WorkerCtx::TxBuf &b, struct rte_mbuf **pkts, const uint64_t *pos,
                            uint16_t n, bool accumulate, uint16_t tx_burst)
{
    WorkerCtx::SnRec &r = w->snr;
    const uint16_t flush_at = accumulate ? tx_burst : MAX_BURST;
    int last_pkt = static_cast<int>(n) - 1;
    while (last_pkt >= 0 && pkts[last_pkt] == nullptr)
        last_pkt--;
    for (uint16_t i = 0; i < n; i++) {
        struct rte_mbuf *m = pkts[i];
        const uint64_t fill = r.posted + b.len;
        if (m == nullptr) {
            if (static_cast<int>(i) < last_pkt)
                continue;
        } else if (unlikely(pos[i] == SN_NOT_SLOT)) {
            rte_pktmbuf_free(m);
            w->stats.sn_foreign++;
            continue;
        } else {
            const uint64_t k = static_cast<uint64_t>(static_cast<int64_t>(pos[i]) + r.off);
            if (unlikely(k != fill)) {
                if (k > fill) {
                    const uint64_t gap = k - fill;
                    if (unlikely(gap > SN_REBASE)) {
                        r.off -= static_cast<int64_t>(gap);
                        w->stats.sn_rebase++;
                    } else if (gap < static_cast<uint64_t>(MAX_BURST - b.len)) {
                        sn_count_gap(w, fill, k);
                        for (uint64_t g = 0; g < gap; g++)
                            b.m[b.len++] = nullptr;
                    } else {
                        sn_count_gap(w, fill, k);
                        sn_flush(w, b);
                        if (!sn_skip_run(w, b.queue_id, k - r.posted)) {
                            /* no room even after the completions: the packet goes, its
                             * slot is part of the gap the lane's next packet skips */
                            rte_pktmbuf_free(m);
                            w->stats.tx_drops++;
                            continue;
                        }
                    }
                } else {
                    const uint64_t back = fill - k;
                    if (unlikely(back > SN_REBASE)) {
                        r.off += static_cast<int64_t>(back);
                        w->stats.sn_rebase++;
                    } else {
                        rte_pktmbuf_free(m);
                        w->stats.sn_late++;
                        continue;
                    }
                }
            }
        }
        b.m[b.len++] = m; /* nullptr: a trailing NF drop, the next position */
        if (b.len >= flush_at)
            sn_flush(w, b);
    }
    if (!accumulate)
        sn_flush(w, b);
}

/* --test-rx-loss: drop packets right after the RX burst, before anything looks
 * at them (a loss before the DUT, silent to the lane). Returns the packets left,
 * compacted in their order. */
static inline uint16_t test_rx_loss(WorkerCtx *w, const AppConfig &cfg, struct rte_mbuf **pkts, uint16_t n)
{
    uint16_t o = 0;
    uint32_t c = w->rxloss_ctr;
    for (uint16_t i = 0; i < n; i++) {
        bool drop;
        switch (cfg.test_rx_loss) {
        case AppConfig::RxLoss::Every:
            drop = ++c >= cfg.test_rx_loss_k;
            if (drop)
                c = 0;
            break;
        case AppConfig::RxLoss::Burst:
            drop = c < cfg.test_rx_loss_l;
            if (++c >= cfg.test_rx_loss_k)
                c = 0;
            break;
        case AppConfig::RxLoss::Rand:
            drop = xorshift64s(w->prng) < w->rxloss_thr;
            break;
        default:
            drop = false;
            break;
        }
        if (drop)
            rte_pktmbuf_free(pkts[i]);
        else
            pkts[o++] = pkts[i];
    }
    w->rxloss_ctr = c;
    w->stats.test_rx_lost += static_cast<uint64_t>(n - o);
    return o;
}

/* --test-stall-us: spin without polling, so the lane's RX ring overruns in the NIC. */
static __attribute__((noinline, cold)) void test_stall(WorkerCtx *w, uint64_t stall_tsc, uint64_t every_tsc)
{
    const uint64_t end = rte_rdtsc() + stall_tsc;
    while (rte_rdtsc() < end)
        rte_pause();
    w->stall_next_tsc = end + every_tsc;
    w->stats.test_stalls++;
}
