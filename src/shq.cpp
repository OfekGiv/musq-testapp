#include "shq.hpp"
#include "config.hpp"
#include "forward.hpp"
#include "lane_epoch.hpp"

#include <rte_cycles.h>
#include <rte_ethdev.h>
#include <rte_malloc.h>
#include <rte_pause.h>

#include <cstring>
#include <new>
#include <string>
#include <vector>

/* What the sender hands a run of slots to: tx_send on the shared queue. A
 * test of the ring may include this file with its own sink defined first. */
#ifndef SHQ_SEND
#define SHQ_SEND tx_send
#endif

/* ── set-up and tear-down ──────────────────────────────────────────────── */

int shq_init(AppState &st)
{
    const AppConfig &cfg = st.cfg;
    if (!cfg.shq())
        return 0;
    const unsigned n = cfg.shared_txq;
    const bool bitmap = cfg.shq_sync == ShqSync::Bitmap;
    std::vector<ShqRing *> rings(cfg.nb_shq(), nullptr);

    for (unsigned i = 0; i < st.nb_workers; i++) {
        WorkerCtx &w = st.workers[i];
        const unsigned g = w.musq_group, lane = w.lane_in_group;
        if (g >= rings.size() || lane >= n) {
            APP_LOG_ERR("lcore %u: shared queue group %u lane %u out of range", w.lcore_id, g, lane);
            return -1;
        }
        ShqRing *r = rings[g];
        if (r == nullptr) {
            /* The ring lives on the socket of the group's first lcore, which
             * also set up the NIC queue. */
            const int socket = static_cast<int>(rte_lcore_to_socket_id(w.lcore_id));
            void *mem = rte_zmalloc_socket("shq_ring", sizeof(ShqRing), RTE_CACHE_LINE_SIZE, socket);
            if (mem == nullptr) {
                APP_LOG_ERR("cannot allocate shared queue %u", g);
                return -1;
            }
            r = new (mem) ShqRing();
            r->txq = static_cast<uint16_t>(g);
            r->nb_cores = static_cast<uint16_t>(n);
            r->group = static_cast<uint16_t>(g);
            r->size = cfg.shq_ring;
            r->mask = cfg.shq_ring - 1;
            if (bitmap) {
                r->bmp = static_cast<uint64_t *>(rte_zmalloc_socket(
                    "shq_bmp", static_cast<size_t>(cfg.shq_ring / 64) * RTE_CACHE_LINE_SIZE, RTE_CACHE_LINE_SIZE, socket));
                r->slots = static_cast<struct rte_mbuf **>(rte_zmalloc_socket(
                    "shq_slots", sizeof(*r->slots) * cfg.shq_ring, RTE_CACHE_LINE_SIZE, socket));
                if (r->bmp == nullptr || r->slots == nullptr) {
                    APP_LOG_ERR("cannot allocate the ring of shared queue %u (%u slots)", g, cfg.shq_ring);
                    return -1;
                }
            }
            rings[g] = r;
        }
        if (r->lcores[lane] != 0) {
            APP_LOG_ERR("lcore %u: lane %u of shared queue %u is already lcore %u", w.lcore_id, lane, g, r->lcores[lane]);
            return -1;
        }
        r->lcores[lane] = w.lcore_id;
        if (w.txbuf[0].queue_id != r->txq) {
            APP_LOG_ERR("lcore %u: tx queue %u is not its shared queue %u", w.lcore_id, w.txbuf[0].queue_id, r->txq);
            return -1;
        }
        w.shq = r;
    }
    for (unsigned g = 0; g < rings.size(); g++) {
        const ShqRing *r = rings[g];
        if (r == nullptr) {
            APP_LOG_ERR("shared queue %u has no lcores", g);
            return -1;
        }
        std::string lc;
        for (unsigned k = 0; k < n; k++)
            lc += (k ? "," : "") + std::to_string(r->lcores[k]);
        if (bitmap)
            APP_LOG_INFO("shared tx queue %u: lcores %s, ring of %u slots (bitmap %u words), claims at %s, sends of >= %u "
                         "(%s mode)",
                         r->txq, lc.c_str(), r->size, r->size / 64, shq_reserve_name(cfg.shq_reserve),
                         cfg.tx_mode == TxMode::Accumulate ? cfg.tx_burst : 1u, tx_mode_name(cfg.tx_mode));
        else
            APP_LOG_INFO("shared tx queue %u: lcores %s, spinlock (%s mode)", r->txq, lc.c_str(), tx_mode_name(cfg.tx_mode));
    }
    return 0;
}

void shq_cleanup(AppState &st)
{
    if (!st.cfg.shq())
        return;
    for (unsigned i = 0; i < st.nb_workers; i++) {
        WorkerCtx &w = st.workers[i];
        ShqRing *r = w.shq;
        if (r == nullptr)
            continue;
        if (w.lane_in_group == 0) {
            /* The group's first lcore frees the ring: what was claimed and
             * done but not sent (claims are always completed by their core
             * before it leaves its loop). */
            if (r->slots != nullptr) {
                for (uint64_t s = r->head; s != r->tail; s++) {
                    const uint64_t word = r->bmp[((s & r->mask) >> 6) << 3];
                    if (word & (1ULL << (s & 63)))
                        rte_pktmbuf_free(r->slots[s & r->mask]);
                }
            }
            rte_free(r->bmp);
            rte_free(r->slots);
            r->~ShqRing();
            rte_free(r);
        }
        w.shq = nullptr;
    }
}

/* ── the bitmap ring ───────────────────────────────────────────────────── */

/* The bitmap word holding a slot's bit: one word per cache line. */
static __rte_always_inline uint64_t *shq_word(const ShqRing *r, uint64_t slot)
{
    return &r->bmp[((slot & r->mask) >> 6) << 3];
}

/* Length of the run of done slots from head, at most limit: the trailing
 * ones of the head's word from the head's bit, continuing into the next word
 * while a word is done to its end. */
static __rte_always_inline uint32_t shq_run(const ShqRing *r, uint64_t head, uint32_t limit)
{
    uint32_t total = 0;
    while (total < limit) {
        const unsigned off = static_cast<unsigned>(head & 63);
        const uint64_t word = __atomic_load_n(shq_word(r, head), __ATOMIC_ACQUIRE);
        /* Zeros of this are done slots; the zeros shifted in at the top end
         * the count at the word's end. All zero only with off 0 and the word
         * all done. */
        const uint64_t undone = ~(word >> off);
        const uint32_t run = undone == 0 ? 64 : static_cast<uint32_t>(__builtin_ctzll(undone));
        total += run;
        head += run;
        if (run < 64 - off)
            break;
    }
    return RTE_MIN(total, limit);
}

/* Clear the bits of slots [head, head + n) after sending them. A whole word
 * goes with a plain store: no core can have claimed a slot of its next lap,
 * which needs the head past the word's first slot. A part of a word with an
 * atomic AND: the bits below the head's may be the next lap's already, set
 * by a core concurrently. */
static __rte_always_inline void shq_clear(ShqRing *r, uint64_t head, uint32_t n)
{
    uint64_t s = head;
    const uint64_t end = head + n;
    while (s < end) {
        const unsigned off = static_cast<unsigned>(s & 63);
        const uint64_t take = RTE_MIN(end - s, static_cast<uint64_t>(64 - off));
        uint64_t *wp = shq_word(r, s);
        if (take == 64)
            __atomic_store_n(wp, 0, __ATOMIC_RELAXED);
        else
            __atomic_fetch_and(wp, ~(((1ULL << take) - 1) << off), __ATOMIC_RELAXED);
        s += take;
    }
}

/* Put a burst into its claimed slots and mark them done: the slots first,
 * then one release OR per bitmap word, so a sender that sees a bit set sees
 * the slot and the packet behind it. */
static __rte_always_inline void shq_post(ShqRing *r, uint64_t base, struct rte_mbuf **pkts, uint16_t n)
{
    const uint32_t mask = r->mask;
    for (uint16_t i = 0; i < n; i++)
        r->slots[(base + i) & mask] = pkts[i];
    uint64_t s = base;
    const uint64_t end = base + n;
    while (s < end) {
        const unsigned off = static_cast<unsigned>(s & 63);
        const uint64_t take = RTE_MIN(end - s, static_cast<uint64_t>(64 - off));
        const uint64_t bits = (take == 64 ? ~0ULL : (1ULL << take) - 1) << off;
        __atomic_fetch_or(shq_word(r, s), bits, __ATOMIC_RELEASE);
        s += take;
    }
}

/* Send what is done at the head, in slot order, if this core gets the
 * sender's lock (else leave it to the sender). Runs of at least min_run slots
 * (--tx-burst in accumulate mode, 1 in immediate), or any run when FORCE (the
 * drain timer; a core waiting for room); at most tx_burst per call and
 * SHQ_FLUSH_MAX calls. The head is published once, after the last send: a
 * store per send would bounce its line between the sender and the cores
 * waiting for room. own is the first slot of the caller's own last claim,
 * for the diagnostic: the head's slot not done while our own slots lie
 * beyond it means a slot of another core holds the head. */
template <bool FORCE>
static __rte_always_inline void shq_flush(WorkerCtx *w, ShqRing *r, uint16_t tx_burst, uint32_t min_run, uint64_t own)
{
    WorkerStats &s = w->stats;
    if (__atomic_load_n(&r->lock, __ATOMIC_RELAXED) != 0 || __atomic_exchange_n(&r->lock, 1, __ATOMIC_ACQUIRE) != 0) {
        s.shq_busy++;
        return;
    }
    const uint64_t head0 = r->head;
    uint64_t head = head0;
    unsigned sends = 0;
    uint32_t run = 0;
    while (sends < SHQ_FLUSH_MAX) {
        run = shq_run(r, head, tx_burst);
        if (run == 0 || (!FORCE && run < min_run))
            break;
        /* The run is contiguous in the slot array except across its end. */
        const uint32_t at = static_cast<uint32_t>(head & r->mask);
        const uint32_t first = RTE_MIN(run, r->size - at);
        SHQ_SEND(w, r->txq, &r->slots[at], static_cast<uint16_t>(first));
        sends++;
        if (first < run) {
            SHQ_SEND(w, r->txq, r->slots, static_cast<uint16_t>(run - first));
            sends++;
        }
        shq_clear(r, head, run);
        head += run;
    }
    /* Release: the slots sent may be claimed again once a core sees this. */
    if (head != head0)
        __atomic_store_n(&r->head, head, __ATOMIC_RELEASE);
    __atomic_store_n(&r->lock, 0, __ATOMIC_RELEASE);
    s.shq_sends += sends;
    /* Nothing sent, the head's own slot not done, and our slots beyond it:
     * another core's slot holds the head (a short run is not that). */
    if (!FORCE && sends == 0 && run == 0 && head < own)
        s.shq_wait++;
}

/* Claim n consecutive slots: one atomic add. When the claim does not fit in
 * the ring by the head as last seen, re-read the head and, while it still
 * does not fit, send what is done (the head may be ours to move) and wait:
 * every slot below ours belongs to a core that is either done with it or
 * still working on it, so the head always moves eventually. */
static __rte_always_inline uint64_t shq_claim(WorkerCtx *w, ShqRing *r, uint64_t &head_seen, uint16_t n,
                                              uint16_t tx_burst, uint32_t min_run)
{
    const uint64_t base = __atomic_fetch_add(&r->tail, n, __ATOMIC_RELAXED);
    if (unlikely(base + n - head_seen > r->size)) {
        head_seen = __atomic_load_n(&r->head, __ATOMIC_ACQUIRE);
        if (base + n - head_seen > r->size) {
            w->stats.shq_full++;
            do {
                shq_flush<true>(w, r, tx_burst, min_run, base);
                rte_pause();
                head_seen = __atomic_load_n(&r->head, __ATOMIC_ACQUIRE);
            } while (base + n - head_seen > r->size);
        }
    }
    return base;
}

/* ── the lock mode ─────────────────────────────────────────────────────── */

static __rte_always_inline void shq_lock(WorkerCtx *w, ShqRing *r)
{
    if (likely(__atomic_exchange_n(&r->qlock, 1, __ATOMIC_ACQUIRE) == 0))
        return;
    w->stats.shq_busy++;
    do {
        do {
            rte_pause();
            w->stats.shq_wait++;
        } while (__atomic_load_n(&r->qlock, __ATOMIC_RELAXED) != 0);
    } while (__atomic_exchange_n(&r->qlock, 1, __ATOMIC_ACQUIRE) != 0);
}

static __rte_always_inline void shq_unlock(ShqRing *r)
{
    __atomic_store_n(&r->qlock, 0, __ATOMIC_RELEASE);
}

/* ── the loop ──────────────────────────────────────────────────────────── */

/* One lcore of a shared queue. The sync and the claim point are template
 * parameters so each combination is its own instantiation (nothing of the
 * others in the per-pass path). */
template <ShqSync SYNC, bool CLAIM_RX>
static int shq_run_loop(AppState *st, WorkerCtx *w)
{
    WorkerStats &s = w->stats;
    const AppConfig &cfg = st->cfg;
    ShqRing *r = w->shq;
    const unsigned lcore_id = w->lcore_id;
    const uint16_t port = w->port_id;
    const uint16_t rxq0 = w->queue_id, rxq_end = static_cast<uint16_t>(rxq0 + w->nb_rx_queues);
    const bool multi_rxq = w->nb_rx_queues > 1;
    uint16_t rxq = rxq0;
    const uint16_t rx_burst = cfg.rx_burst, tx_burst = cfg.tx_burst;
    const uint16_t txq = r->txq;
    const bool accumulate = cfg.tx_mode == TxMode::Accumulate;
    const uint32_t min_run = accumulate ? tx_burst : 1;
    const bool nf_on = w->nf != nullptr;
    const bool header_work = g_sampler.kind == WorkKind::Header;
    const bool work_on = g_sampler.enabled();
    const SwapMode swap = cfg.swap;
    const uint64_t drain_tsc = (st->tsc_hz + 999999ULL) / 1000000ULL * cfg.tx_drain_us;
    WorkerCtx::TxBuf &tb = w->txbuf[0]; /* lock mode, accumulate: this core's own buffer */
    struct rte_mbuf *pkts[MAX_BURST];
    uint64_t head_seen = 0;

    /* Keep the "entering main loop on lcore" wording: harnesses wait for it. */
    APP_LOG_INFO("entering main loop on lcore %u (worker %u, port %u, queue %u; shared tx queue %u, lane %u of %u, %s)",
                 lcore_id, w->worker_idx, port, rxq0, txq, w->lane_in_group, r->nb_cores,
                 SYNC == ShqSync::Lock ? "lock" : CLAIM_RX ? "bitmap, claims at rx" : "bitmap, claims at tx");

    uint64_t prev_drain = rte_rdtsc();
    s.loop_start_tsc = prev_drain;
    uint64_t t_prev = prev_drain;
    bool prev_busy = false;

    while (!st->force_quit) {
        /* One TSC read per pass, as in responder_loop: the cycles since the
         * previous read belong to the previous pass. */
        const uint64_t t0 = rte_rdtsc();
        if (prev_busy)
            s.cycles_used += t0 - t_prev;
        else
            s.cycles_wasted += t0 - t_prev;
        t_prev = t0;

        lane_epoch_tick(w, t0);

        if (unlikely(t0 - prev_drain > drain_tsc)) {
            /* The drain timer: bitmap, send any run that is done at the head
             * (the last packets of a burst of traffic would otherwise wait
             * for a full run); lock, this core's own partial buffer. */
            if constexpr (SYNC == ShqSync::Bitmap) {
                shq_flush<true>(w, r, tx_burst, min_run, 0);
            } else if (accumulate && tb.len != 0) {
                shq_lock(w, r);
                flush_txbuf(w, tb);
                shq_unlock(r);
                s.shq_sends++;
            }
            prev_drain = t0;
        }

        const uint16_t nb_rx = rte_eth_rx_burst(port, rxq, pkts, rx_burst);
        if (unlikely(multi_rxq))
            rxq = static_cast<uint16_t>(rxq + 1 == rxq_end ? rxq0 : rxq + 1);
        prev_busy = nb_rx != 0;
        if (nb_rx == 0)
            continue;
        s.rx_bursts++;
        s.rx_pkts += nb_rx;
        if (nb_rx == rx_burst)
            s.rx_full_bursts++;

        if constexpr (SYNC == ShqSync::Bitmap) {
            uint64_t base = 0;
            if constexpr (CLAIM_RX)
                base = shq_claim(w, r, head_seen, nb_rx, tx_burst, min_run);
            process_burst(w, pkts, nb_rx, nf_on, work_on, header_work, swap);
            if constexpr (!CLAIM_RX)
                base = shq_claim(w, r, head_seen, nb_rx, tx_burst, min_run);
            shq_post(r, base, pkts, nb_rx);
            s.shq_posted += nb_rx;
            shq_flush<false>(w, r, tx_burst, min_run, base);
        } else {
            process_burst(w, pkts, nb_rx, nf_on, work_on, header_work, swap);
            s.shq_posted += nb_rx;
            if (!accumulate) {
                /* nb_rx <= rx_burst <= tx_burst: one call. */
                shq_lock(w, r);
                tx_send(w, txq, pkts, nb_rx);
                shq_unlock(r);
                s.shq_sends++;
            } else {
                uint16_t len = tb.len;
                if (len == 0 && nb_rx == tx_burst) {
                    /* A whole TX burst with nothing buffered: send it as it is. */
                    shq_lock(w, r);
                    tx_send(w, txq, pkts, nb_rx);
                    shq_unlock(r);
                    s.shq_sends++;
                } else {
                    for (uint16_t i = 0; i < nb_rx;) {
                        const uint16_t n = RTE_MIN(static_cast<uint16_t>(nb_rx - i), static_cast<uint16_t>(tx_burst - len));
                        memcpy(&tb.m[len], &pkts[i], n * sizeof(pkts[0]));
                        len = static_cast<uint16_t>(len + n);
                        i = static_cast<uint16_t>(i + n);
                        if (len == tx_burst) {
                            shq_lock(w, r);
                            tx_send(w, txq, tb.m, len);
                            shq_unlock(r);
                            s.shq_sends++;
                            len = 0;
                        }
                    }
                    tb.len = len;
                }
            }
        }
    }

    /* Do not transmit after the stop request. Lock mode: release this core's
     * own buffer; bitmap: what is in the ring is freed by shq_cleanup once
     * every lcore has stopped. */
    for (uint16_t i = 0; i < tb.len; i++)
        rte_pktmbuf_free(tb.m[i]);
    tb.len = 0;
    APP_LOG_INFO("lcore %u leaving main loop: rx=%lu posted=%lu tx=%lu drops=%lu sends=%lu busy=%lu wait=%lu full=%lu",
                 lcore_id, static_cast<unsigned long>(s.rx_pkts), static_cast<unsigned long>(s.shq_posted),
                 static_cast<unsigned long>(s.tx_pkts), static_cast<unsigned long>(s.tx_drops),
                 static_cast<unsigned long>(s.shq_sends), static_cast<unsigned long>(s.shq_busy),
                 static_cast<unsigned long>(s.shq_wait), static_cast<unsigned long>(s.shq_full));
    return 0;
}

int shq_loop(void *arg)
{
    AppState *st = static_cast<AppState *>(arg);
    const int widx = st->lcore_to_worker[rte_lcore_id()];
    if (widx < 0 || st->workers[widx].shq == nullptr)
        return -1;
    WorkerCtx *w = &st->workers[widx];
    if (st->cfg.shq_sync == ShqSync::Lock)
        return shq_run_loop<ShqSync::Lock, false>(st, w);
    return st->cfg.shq_reserve == ShqReserve::Rx ? shq_run_loop<ShqSync::Bitmap, true>(st, w)
                                                 : shq_run_loop<ShqSync::Bitmap, false>(st, w);
}
