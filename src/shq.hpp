/* Software shared TX queue (--shared-txq): the second software alternative to
 * mu_sq, next to the distributor (dist.hpp).
 *
 * N worker lcores share ONE NIC TX queue. Every core still receives from its
 * own RX queue(s) and does the per-packet work itself (no master); only the
 * queue is shared, through a ring of slots in front of it (--shq-sync):
 *
 *   bitmap  A core claims n consecutive slots with one atomic add on the
 *           ring's tail, once per burst (--shq-reserve rx: right after its RX
 *           burst, before the work, so the ring order is the arrival order of
 *           the bursts; tx: after the work, completion order). It writes its
 *           packets into the slots and marks them done in a bitmap of one bit
 *           per slot, 64 slots per word, with one atomic OR per word: the
 *           uwbmp of the shRing receive rings (github.com/BorisPis/shRing-dpdk,
 *           mlx5_rx_burst_rmp), where every core refills its own WQEs of a
 *           shared ring and whoever finds the 64 slots at the head done rings
 *           the doorbell. Here the doorbell is rte_eth_tx_burst: the core
 *           then tries to send (a try-lock makes it the one sender), walks the
 *           bitmap from the head and sends every run of done slots it finds
 *           there, at least --tx-burst long in accumulate mode, any length in
 *           immediate mode or from the drain timer, clears their bits and
 *           moves the head. A slot claimed but not yet done holds the head, as
 *           a lagging lane holds a mu_sq ring; whoever completes a run next
 *           sends it, nobody waits for the lock.
 *   lock    No ring. A core sends its own bursts on the shared queue under a
 *           spinlock, in lock order: the plain shared queue the bitmap is
 *           measured against.
 *
 * What is shared, bitmap: the tail (one atomic add per burst from every
 * core), the head and the sender's lock (written by the sender; a core reads
 * the head only when its last-seen copy says its claim may not fit), the
 * bitmap words (one per cache line) and the slots. The packets themselves
 * cross cores: the RX PMD writes an mbuf on the receiving core, the TX PMD
 * reads it on the sending core and frees it there, into that core's cache of
 * the owner's pool (the hand-over the distributor's --tx-masters measured at
 * 25 to 60 cycles per packet). Flow control: a claim that does not fit in the
 * ring (tail - head > ring) waits for the head to move, sending meanwhile;
 * the core's RX queue absorbs and then drops (RX missed), the ring drops
 * nothing. What the NIC queue refuses is dropped by the sender, as on every
 * other TX path (TX drops).
 *
 * --musq-groups G with --doca-mode esp_rr forms G shared queues of N cores
 * each and the NIC round-robins each group's flow over its N cores, the mu_sq
 * layout with the ring in software. With --doca-mode none RSS keeps a flow on
 * one core and the shared queue merges the cores' flows.
 */
#pragma once

#include "app.hpp"

/* Most rte_eth_tx_burst calls one flush makes, so the sender's own RX queue
 * is served: 16 x --tx-burst packets. */
constexpr unsigned SHQ_FLUSH_MAX = 16;

/* One shared TX queue: the ring in front of it and the locks. One per group
 * of --shared-txq lcores; its lines are laid out so that the tail (every
 * core adds to it), the head (the sender writes it once per flush, a core
 * waiting for room reads it), the sender's lock (cores waiting for room spin
 * on it: on its own line so their reads never bounce with the head's
 * writes) and the lock of the lock mode never share a line. */
struct alignas(RTE_CACHE_LINE_SIZE) ShqRing {
    /* Fixed after shq_init. */
    uint16_t txq = 0;                 /* the shared NIC TX queue */
    uint16_t nb_cores = 0;
    uint16_t group = 0;
    uint32_t size = 0;                /* slots: a power of 2 (so a multiple of 64) */
    uint32_t mask = 0;
    uint64_t *bmp = nullptr;          /* size / 64 words, one per cache line: word w at bmp[w * 8] */
    struct rte_mbuf **slots = nullptr;
    unsigned lcores[MAX_SHQ_CORES] = {};
    /* Claiming: the next slot to claim. Every core adds to it, once per burst. */
    alignas(RTE_CACHE_LINE_SIZE) uint64_t tail = 0;
    /* Sending: the next slot to send, the sender's release store once per
     * flush; a core reads it only when its last-seen copy says its claim
     * does not fit. */
    alignas(RTE_CACHE_LINE_SIZE) uint64_t head = 0;
    /* The sender's try-lock. */
    alignas(RTE_CACHE_LINE_SIZE) uint32_t lock = 0;
    /* --shq-sync lock: the queue's spinlock. */
    alignas(RTE_CACHE_LINE_SIZE) uint32_t qlock = 0;
};

/* Slots claimed and not yet sent (relaxed reads, for the stats lcore). */
static inline uint64_t shq_in_flight(const ShqRing *r)
{
    return __atomic_load_n(&r->tail, __ATOMIC_RELAXED) - __atomic_load_n(&r->head, __ATOMIC_RELAXED);
}

/* Create the rings and link the lcores. Call after the port is configured and
 * before the lcores are launched. 0, or -1 on error. */
int shq_init(AppState &st);
/* Free the packets still in the rings, then the rings. Call after every lcore
 * has stopped and before the mempools go. */
void shq_cleanup(AppState &st);

int shq_loop(void *arg);
