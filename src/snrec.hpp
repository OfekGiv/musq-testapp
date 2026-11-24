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
 * lane's own state: no cross-core access.
 *
 * Two additions (2026-11-21, docs/drop-recovery-design.md sections 8 and R2):
 * - The overload guard (--sn-guard-ms). Where the ring is the limit it has no
 *   room for the empty slots. While a skip comes back short the lane asks the
 *   PMD again only every retry_tsc; when skips have kept coming back short
 *   for guard_tsc it places packets at its fill count (degraded), as without
 *   recovery, until it is realigned.
 * - The idle pad, R2 (--sn-idle-pad-us). A lane that has been idle reads its
 *   siblings' posted on its idle tick, the one cross-core read, and posts
 *   empty slots up to the group's frontier.
 *
 * The functions take the lane's SnRec and TX buffer, not the worker: a lane
 * can be handed to another lcore with its state (the elastic loop).
 *
 * For the elastic layout's group changes (2026-11-23, elastic.hpp):
 * - A lane's offset (off) is its position minus the SN row it puts there. The
 *   lanes of a ring are in step when their offsets are equal. In fill-count
 *   placement (degraded) the offset follows the lane, so it always says where
 *   the lane's next packet goes; sn_align() brings a lane to the offset the
 *   controller chose for the group, the highest of the lanes' own, with empty
 *   slots, and the lane places by SN again.
 * - share: on a ring that several SAs may feed, an ESP packet of another SA
 *   takes the lane's next slot instead of being freed, and a lane that was
 *   placing by SN gives that up.
 * - resync: a lane that joins an SA in the middle (a bucket moved to its
 *   ring) learns the SA and where its SNs are from its first packet, and
 *   places at its fill count until the group is aligned. With share a lane
 *   does the same by itself when its SA's first packet is far from --sn-base. */
#pragma once

#include "app.hpp"
#include "lane_epoch.hpp"
#include "work.hpp"

#include <rte_byteorder.h>
#include <rte_cycles.h>
#include <rte_ethdev.h>
#include <rte_flow.h>
#include <rte_mbuf.h>
#include <rte_pause.h>

#include <cstring>

/* sn_classify: the packet takes no slot (no ESP, another SA, another lane's SN). */
constexpr uint64_t SN_NOT_SLOT = UINT64_MAX;
/* sn_classify with share: an ESP packet of another SA; it takes the lane's next slot. */
constexpr uint64_t SN_OTHER_SA = UINT64_MAX - 1;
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
static inline uint16_t sn_skip(SnRec &r, WorkerStats &s, uint16_t port, uint16_t queue, uint16_t n, uint64_t now)
{
    /* Guard: the ring had no room less than retry_tsc ago; do not ask again yet. */
    if (unlikely(now < r.retry_at))
        return 0;
    int k = g_lane_tx_skip(port, queue, n);
    uint16_t done = k > 0 ? static_cast<uint16_t>(k) : 0;
    if (unlikely(done < n)) {
        (void)rte_eth_tx_descriptor_status(port, queue, 0);
        k = g_lane_tx_skip(port, queue, static_cast<uint16_t>(n - done));
        done = static_cast<uint16_t>(done + (k > 0 ? k : 0));
        if (done < n) {
            s.sn_skip_short++;
            if (r.guard_tsc != 0) {
                /* A run of short skips lasts until none came for guard_tsc. One that lasts
                 * guard_tsc is not a lane catching up after a loss (that ends once the ring has
                 * sent the empty slots): the ring is the limit, and the lane gives up its positions. */
                if (r.short_since == 0 || now - r.short_last > r.guard_tsc)
                    r.short_since = now;
                r.short_last = now;
                r.retry_at = now + r.retry_tsc;
                if (now - r.short_since > r.guard_tsc && !r.degraded) {
                    r.degraded = true;
                    s.sn_guard++;
                }
            }
        }
    }
    s.tx_skips += done;
    r.posted += done;
    return done;
}

/* A gap longer than the TX buffer: cnt empty slots straight away (the buffer
 * is empty). False if the PMD had no room for all of them; the rest stays a
 * gap, which the lane's next packet asks for again (not a lost slot). */
static inline bool sn_skip_run(SnRec &r, WorkerStats &s, uint16_t port, uint16_t queue, uint64_t cnt, uint64_t now)
{
    while (cnt != 0) {
        const uint16_t h = cnt > SN_SKIP_CHUNK ? SN_SKIP_CHUNK : static_cast<uint16_t>(cnt);
        const uint16_t d = sn_skip(r, s, port, queue, h, now);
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
static inline void sn_flush(SnRec &r, WorkerStats &s, uint16_t port, TxBuf &b, uint64_t now)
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
            const uint16_t done = sn_skip(r, s, port, b.queue_id, h, now);
            i = static_cast<uint16_t>(i + done);
            if (done < h)
                break;
            continue;
        }
        while (j < n && b.m[j] != nullptr)
            j++;
        const uint16_t len = static_cast<uint16_t>(j - i);
        const uint16_t sent = rte_eth_tx_burst(port, b.queue_id, b.m + i, len);
        s.tx_pkts += sent;
        r.posted += sent;
        i = static_cast<uint16_t>(i + sent);
        if (sent < len)
            break;
    }
    /* What is left sits at positions posted, posted + 1, ... A packet freed below gap_seen
     * leaves an empty position that the gap count has already passed: count it here. One at
     * or above gap_seen is counted when the lane's next packet shows the gap. */
    for (uint64_t p = r.posted; i < n; i++, p++) {
        if (b.m[i] != nullptr) {
            rte_pktmbuf_free(b.m[i]);
            s.tx_drops++;
            if (p < r.gap_seen && !r.degraded)
                s.sn_gap_slots++;
        }
    }
    b.len = 0;
    b.holes = false;
}

/* The lane position of the SN rel (relative to --sn-base), before the rebase offset, or
 * SN_NOT_SLOT for an SN of another lane. rel holds the SN's low `bits` bits (32 from the
 * header or the metadata, 24 from the mark); it is extended to the 64-bit SN nearest the
 * highest one seen, so the stream continues past every wrap (2^32: 61 s at 70 Mpps) without
 * an ESN. */
static __rte_always_inline uint64_t sn_position(SnRec &r, uint32_t rel, uint32_t mask, unsigned bits = 32)
{
    if (unlikely((rel & mask) != r.lane))
        return SN_NOT_SLOT;
    const unsigned sh = 32 - bits;
    const int32_t d = static_cast<int32_t>((rel - static_cast<uint32_t>(r.last_ext)) << sh) >> sh;
    const int64_t ext = static_cast<int64_t>(r.last_ext) + d;
    if (unlikely(ext < 0))
        return SN_NOT_SLOT;
    if (static_cast<uint64_t>(ext) > r.last_ext)
        r.last_ext = static_cast<uint64_t>(ext);
    return static_cast<uint64_t>(ext) >> r.log_n;
}

/* --sn-source meta: the SN is in the mbuf's flow-metadata field, where the NIC copied it
 * before any decap (pipelines SDK, DOCA_PIPELINES_SN_META). No SPI there: the lane cannot
 * tell a second SA apart, its packets show as late ones and gaps. The metadata flag is
 * cleared, or the PMD would send the value back out as TX metadata. While the ESP header
 * is still on the packet, the field is checked against it, in both byte orders. */
static inline void sn_classify_meta(SnRec &r, WorkerStats &s, struct rte_mbuf **pkts, uint16_t n, uint64_t *pos)
{
    const uint32_t mask = (1u << r.log_n) - 1;
    for (uint16_t i = 0; i < n; i++) {
        struct rte_mbuf *m = pkts[i];
        if (m == nullptr) {
            pos[i] = SN_NOT_SLOT;
            continue;
        }
        /* The mlx5 PMD sets the flag and the field only for a value that is not 0, so a packet
         * without the flag carries SN 0: each SA's first packet, and one in every 2^32. */
        uint32_t raw = 0;
        if (likely(m->ol_flags & RTE_MBUF_DYNFLAG_RX_METADATA)) {
            raw = *RTE_FLOW_DYNF_METADATA(m);
            m->ol_flags &= ~RTE_MBUF_DYNFLAG_RX_METADATA;
        } else {
            s.sn_meta_none++;
        }
        const uint32_t sn = r.meta_swap ? rte_bswap32(raw) : raw;
        if (unlikely(r.resync)) {
            r.last_ext = sn - r.base;
            r.resync = false;
            r.retrack = true;
        }
        const uint8_t *d = rte_pktmbuf_mtod(m, const uint8_t *);
        if (m->data_len >= 42 && d[12] == 0x08 && d[13] == 0x00 && d[14] == 0x45 && d[23] == 50) {
            uint32_t sn_be;
            memcpy(&sn_be, d + 38, 4);
            const uint32_t hdr = rte_be_to_cpu_32(sn_be);
            if (raw == hdr)
                s.sn_meta_ok++;
            else if (rte_bswap32(raw) == hdr)
                s.sn_meta_swapped++;
            else
                s.sn_meta_bad++;
        }
        pos[i] = sn_position(r, sn - r.base, mask);
    }
}

/* --sn-source mark: the SN's low 24 bits are in the flow mark (pipelines SDK,
 * DOCA_PIPELINES_SN_MARK), which the mlx5 PMD decodes from every completion into
 * mbuf.hash.fdir.hi, in the mbuf's first cache line. Its decoding of the 24-bit tag: no flag
 * for tag 0, the FDIR flag without an id for 0xffffff, else id = tag - 1. No SPI either, as
 * with the metadata. While the ESP header is still on the packet the tag is checked against
 * the header's low 24 bits, as it is and byte-swapped. */
static inline void sn_classify_mark(SnRec &r, WorkerStats &s, struct rte_mbuf **pkts, uint16_t n, uint64_t *pos)
{
    const uint32_t mask = (1u << r.log_n) - 1;
    for (uint16_t i = 0; i < n; i++) {
        const struct rte_mbuf *m = pkts[i];
        if (m == nullptr) {
            pos[i] = SN_NOT_SLOT;
            continue;
        }
        uint32_t tag;
        if (likely(m->ol_flags & RTE_MBUF_F_RX_FDIR_ID)) {
            tag = (m->hash.fdir.hi + 1) & 0xffffffu;
        } else if (m->ol_flags & RTE_MBUF_F_RX_FDIR) {
            tag = 0xffffffu;
        } else {
            tag = 0;
            s.sn_meta_none++;
        }
        const uint32_t swapped = rte_bswap32(tag) >> 8;
        const uint8_t *d = rte_pktmbuf_mtod(m, const uint8_t *);
        if (m->data_len >= 42 && d[12] == 0x08 && d[13] == 0x00 && d[14] == 0x45 && d[23] == 50) {
            uint32_t sn_be;
            memcpy(&sn_be, d + 38, 4);
            const uint32_t hdr = rte_be_to_cpu_32(sn_be) & 0xffffffu;
            if (tag == hdr)
                s.sn_meta_ok++;
            else if (swapped == hdr)
                s.sn_meta_swapped++;
            else
                s.sn_meta_bad++;
        }
        pos[i] = sn_position(r, ((r.meta_swap ? swapped : tag) - r.base) & 0xffffffu, mask, 24);
    }
}

/* The lane position of each packet (before the rebase offset), or SN_NOT_SLOT, from the ESP header's SPI and
 * SN. SAVED (--esp-decap app): the header is gone, esp_strip_burst kept the two in the mbuf (esp_strip.hpp).
 * nullptr (dropped by the NF or --test-drop-every) is left to sn_place. */
template <bool SAVED>
static __rte_always_inline void sn_classify_hdr(SnRec &r, struct rte_mbuf **pkts, uint16_t n, uint64_t *pos)
{
    const uint32_t mask = (1u << r.log_n) - 1;
    for (uint16_t i = 0; i < n; i++) {
        const struct rte_mbuf *m = pkts[i];
        if (m == nullptr) {
            pos[i] = SN_NOT_SLOT;
            continue;
        }
        uint32_t spi, sn_be;
        if (SAVED) {
            if (unlikely(!(m->ol_flags & RTE_MBUF_F_RX_FDIR_ID))) { /* it had no ESP layer to strip */
                pos[i] = SN_NOT_SLOT;
                continue;
            }
            spi = m->hash.fdir.lo;
            sn_be = m->hash.fdir.hi;
        } else {
            const uint8_t *d = rte_pktmbuf_mtod(m, const uint8_t *);
            /* IPv4 without options carrying ESP: SPI at 34, SN at 38 */
            if (unlikely(m->data_len < 42 || d[12] != 0x08 || d[13] != 0x00 || d[14] != 0x45 || d[23] != 50)) {
                pos[i] = SN_NOT_SLOT;
                continue;
            }
            memcpy(&spi, d + 34, 4);
            memcpy(&sn_be, d + 38, 4);
        }
        if (unlikely(!r.have_spi)) {
            r.spi = spi;
            r.have_spi = true;
            const uint32_t rel = rte_be_to_cpu_32(sn_be) - r.base;
            if (r.resync || (r.share && (rel >> r.log_n) > SN_REBASE)) {
                /* The lane joins this SA in the middle: it was told to learn its SA, or, on a ring that
                 * may be shared, the SA's first packet here is far from --sn-base. Its SNs go on from
                 * this one, and until the group is aligned it places at its fill count. */
                r.last_ext = rel;
                r.resync = false;
                r.retrack = true;
                r.degraded = true;
            }
        }
        if (unlikely(spi != r.spi)) {
            pos[i] = r.share ? SN_OTHER_SA : SN_NOT_SLOT;
            continue;
        }
        pos[i] = sn_position(r, rte_be_to_cpu_32(sn_be) - r.base, mask);
    }
}

/* After process_burst, so the headers are in the cache. */
static __rte_always_inline void sn_classify(SnRec &r, WorkerStats &s, struct rte_mbuf **pkts, uint16_t n, uint64_t *pos)
{
    if (unlikely(r.meta)) {
        sn_classify_meta(r, s, pkts, n, pos);
        return;
    }
    if (unlikely(r.mark)) {
        sn_classify_mark(r, s, pkts, n, pos);
        return;
    }
    if (unlikely(r.saved)) {
        sn_classify_hdr<true>(r, pkts, n, pos);
        return;
    }
    sn_classify_hdr<false>(r, pkts, n, pos);
}

/* Count the empty positions fill .. k - 1 once: a gap the lane could not skip
 * yet (no room) shows again at its next packet. */
static __rte_always_inline void sn_count_gap(SnRec &r, WorkerStats &s, uint64_t fill, uint64_t k)
{
    const uint64_t from = fill > r.gap_seen ? fill : r.gap_seen;
    if (k > from)
        s.sn_gap_slots += k - from;
    if (k > r.gap_seen)
        r.gap_seen = k;
}

/* Put a classified burst into the lane's buffer at its positions and send as the
 * TX mode says (accumulate: whenever tx_burst slots are buffered, and on the drain
 * timer; immediate: at the end of the burst). A packet dropped by the NF inside
 * the burst is covered by the gap the next packet shows; one after the last
 * packet of the burst takes the next position, so its slot is not held until
 * the lane's next burst. */
static inline void sn_place(SnRec &r, WorkerStats &s, uint16_t port, TxBuf &b, struct rte_mbuf **pkts,
                            const uint64_t *pos, uint16_t n, bool accumulate, uint16_t tx_burst, uint64_t now)
{
    const uint16_t flush_at = accumulate ? tx_burst : MAX_BURST;
    int last_pkt = static_cast<int>(n) - 1;
    while (last_pkt >= 0 && pkts[last_pkt] == nullptr)
        last_pkt--;
    for (uint16_t i = 0; i < n; i++) {
        struct rte_mbuf *m = pkts[i];
        const uint64_t fill = r.posted + b.len;
        if (m == nullptr) {
            /* degraded: no empty slots at all, a drop is just a drop */
            if (static_cast<int>(i) < last_pkt || r.degraded)
                continue;
            /* a trailing NF drop: an empty slot at the next position, counted like a gap */
            sn_count_gap(r, s, fill, fill + 1);
        } else if (unlikely(pos[i] >= SN_OTHER_SA)) {
            if (pos[i] == SN_NOT_SLOT) {
                rte_pktmbuf_free(m);
                s.sn_foreign++;
                continue;
            }
            /* Another SA on the ring: the packet takes the lane's next slot, and a lane that
             * was placing by SN gives that up (the ring is shared now, its order best effort). */
            if (!r.degraded) {
                r.degraded = true;
                s.sn_shared++;
            }
            s.sn_other_sa++;
        } else {
            const uint64_t k = static_cast<uint64_t>(static_cast<int64_t>(pos[i]) + r.off);
            if (unlikely(k != fill)) {
                if (unlikely(r.degraded)) {
                    /* Fill-count placement (overload guard, shared ring): the packet takes the
                     * lane's next slot, as without recovery, and the SN-to-position offset
                     * follows it, so the packets after it stay on the k == fill path. The first
                     * packet after a resync only sets the offset: nothing was given up. */
                    if (k > fill && !r.retrack)
                        s.sn_guard_slots += k - fill;
                    r.retrack = false;
                    r.off += static_cast<int64_t>(fill - k);
                } else if (k > fill) {
                    const uint64_t gap = k - fill;
                    if (unlikely(gap > SN_REBASE)) {
                        r.off -= static_cast<int64_t>(gap);
                        s.sn_rebase++;
                    } else if (gap < static_cast<uint64_t>(MAX_BURST - b.len)) {
                        sn_count_gap(r, s, fill, k);
                        for (uint64_t g = 0; g < gap; g++)
                            b.m[b.len++] = nullptr;
                    } else {
                        sn_count_gap(r, s, fill, k);
                        sn_flush(r, s, port, b, now);
                        if (!sn_skip_run(r, s, port, b.queue_id, k - r.posted, now)) {
                            /* no room even after the completions: the packet goes, its
                             * slot is part of the gap the lane's next packet skips */
                            rte_pktmbuf_free(m);
                            s.tx_drops++;
                            continue;
                        }
                    }
                } else {
                    const uint64_t back = fill - k;
                    if (unlikely(back > SN_REBASE)) {
                        r.off += static_cast<int64_t>(back);
                        s.sn_rebase++;
                    } else {
                        rte_pktmbuf_free(m);
                        s.sn_late++;
                        continue;
                    }
                }
            }
        }
        b.m[b.len++] = m; /* nullptr: a trailing NF drop, the next position */
        if (b.len >= flush_at)
            sn_flush(r, s, port, b, now);
    }
    if (!accumulate)
        sn_flush(r, s, port, b, now);
}

/* Bring the lane to `off`, the SN-to-position offset the controller chose for its group (the
 * highest of the lanes' own, so no lane has to go back). A lane below it posts the difference as
 * empty slots, in front of what its buffer holds (the buffer's positions count from posted), and
 * then places by SN again. Returns the lane's offset afterwards: `off` when it is in step; less
 * when the ring had no room for the slots (the lane stays in fill-count placement, the controller
 * asks again later); more when the lane was ahead (the controller raises the others);
 * SN_NO_OFF when the lane has not seen its SA yet. off = SN_NO_OFF asks for nothing. */
static inline int64_t sn_align(SnRec &r, WorkerStats &s, uint16_t port, TxBuf &b, int64_t off, uint64_t now)
{
    if (r.resync)
        return SN_NO_OFF;
    if (off == SN_NO_OFF)
        return r.off;
    if (off > r.off) {
        const uint64_t from = r.posted;
        r.retry_at = 0;
        (void)sn_skip_run(r, s, port, b.queue_id, static_cast<uint64_t>(off - r.off), now);
        const uint64_t done = r.posted - from;
        /* sn_skip counted them as skipped slots; they are no SN gaps */
        s.sn_align_pad += done;
        r.off += static_cast<int64_t>(done);
    }
    if (r.off == off) {
        r.degraded = false;
        r.retrack = false;
        r.short_since = 0;
        r.retry_at = 0;
    }
    return r.off;
}

/* R2, the idle pad: called on a drain tick once the lane has received nothing for
 * idle_pad_ticks ticks and its buffer is empty. A lane whose last packets were lost sees no
 * later SN, so it would hold the ring's head until traffic returns. It reads how far its
 * siblings have posted, the one cross-core read of this file and only on an idle tick, and
 * posts empty slots up to the frontier. A sibling j at position P has posted row P - 1:
 * the lanes before j in the row must be at P, the lanes after j may still get their packet
 * of that row, so they stop at P - 1. A packet that later arrives for a padded slot is late. */
static inline __attribute__((noinline)) void sn_idle_pad(SnRec &r, WorkerStats &s, uint16_t port, uint16_t queue, uint64_t now)
{
    uint64_t target = 0;
    for (uint16_t j = 0; j < r.nb_sib; j++) {
        if (j == r.lane)
            continue;
        uint64_t p = __atomic_load_n(&r.sib[j]->posted, __ATOMIC_RELAXED);
        if (j < r.lane && p != 0)
            p--;
        if (p > target)
            target = p;
    }
    if (target <= r.posted)
        return;
    const uint64_t from = r.posted;
    (void)sn_skip_run(r, s, port, queue, target - from, now);
    s.sn_idle_pad += r.posted - from;
    /* pad slots are counted as such, not as SN gaps */
    if (r.posted > r.gap_seen)
        r.gap_seen = r.posted;
}

/* The lane's idle tick (the responder's drain tick): count the ticks without a received
 * packet and pad once there were idle_pad_ticks of them. rx_pkts: the lane's RX count. */
static __rte_always_inline void sn_idle_tick(SnRec &r, WorkerStats &s, uint16_t port, const TxBuf &b,
                                             uint64_t rx_pkts, uint64_t now)
{
    if (rx_pkts != r.idle_rx) {
        r.idle_rx = rx_pkts;
        r.idle_ticks = 0;
    } else if (++r.idle_ticks >= r.idle_pad_ticks && b.len == 0) {
        sn_idle_pad(r, s, port, b.queue_id, now);
    }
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
