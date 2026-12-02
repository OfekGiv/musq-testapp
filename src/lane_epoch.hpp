/* Per-epoch lane status log.
 *
 * Every lane (TX queue) samples its own work-queue position once per epoch on a
 * common TSC grid: an epoch boundary is a multiple of epoch_tsc on the absolute
 * TSC, so all lanes see the same boundaries without sharing any memory. The
 * sample is taken by the lane's own lcore through
 * rte_pmd_mlx5_txq_lane_status(), which reads only state that lcore writes
 * (wqe_ci, wqe_pi, free, slot counters), and is stored in a log only that lcore
 * writes. The logs are read once, after the workers stopped, and dumped as CSV.
 *
 * The lane's completion-queue state comes from rte_pmd_mlx5_txq_cq_status()
 * in the same way: its own cq_ci and cq_pi, the free entries of its share of
 * the CQ, and how many of its outstanding completion requests the NIC has
 * already completed (found by reading a few of the lane's own CQEs; nothing is
 * consumed). A PMD without that accessor leaves the CQ fields at zero. The
 * doorbell count comes from rte_pmd_mlx5_txq_burst_stats(), likewise.
 *
 * Each record also carries the lane's cumulative RX/TX packet counters and its
 * busy/idle cycle counters (the app's own WorkerStats, written by the same
 * lcore), so the difference between two records is the packets that lane
 * received and the CPU time it spent busy in that epoch. Those need no PMD
 * support: without the accessor the WQ fields stay zero.
 *
 * With --tx-lanes > 1 one lcore posts to several TX queues: it keeps one log
 * per TX queue, sampled together. rx_pkts and the cycle counters are then the
 * lcore's own (the same in each of its lanes' records), tx_pkts and tx_drops
 * the lane's.
 */
#pragma once

#include "app.hpp"

/* One record, 96 bytes, written sequentially by the lane's own lcore. */
struct LaneEpochRec {
    uint64_t tsc;        /* when the sample was taken (first loop pass after the boundary) */
    uint64_t slots;      /* mu_sq slots closed, cumulative */
    uint64_t slot_pkts;  /* packets in those slots, cumulative */
    uint64_t slots_full; /* slots closed with 32 packets, cumulative */
    uint64_t rx_pkts;    /* app counters of this lane, cumulative */
    uint64_t tx_pkts;
    uint64_t tx_drops;
    /* CPU accounting of this lane's loop, cumulative TSC cycles (the same
     * counters as the "CPU busy %" row): loop passes that handled packets,
     * including mock work, and empty polls. */
    uint64_t cycles_busy;
    uint64_t cycles_idle;
    uint64_t doorbells;  /* doorbell register writes by the PMD, cumulative */
    uint16_t wqe_ci;
    uint16_t wqe_pi;
    uint16_t wqe_free;
    uint16_t elts_free;
    uint16_t cq_ci;   /* oldest completion request not consumed (CQ index) */
    uint16_t cq_pi;   /* next completion request to make (CQ index) */
    uint16_t cq_free; /* free entries of the lane's share of the CQ */
    uint16_t cq_done; /* requests the NIC completed that the lane has not consumed */
};

struct LaneEpochLog {
    LaneEpochRec *recs = nullptr;
    uint32_t cap = 0;
    uint32_t n = 0;
    uint64_t missed = 0;    /* samples not stored because the log was full */
    uint64_t next_tsc = 0;  /* next epoch boundary on the common grid */
    uint64_t epoch_tsc = 0;
};

/* Mirror of struct rte_pmd_mlx5_txq_sw_sq_stats (prom-dpdk rte_pmd_mlx5.h):
 * a TX queue's counters on the PMD's software-shared SQ and the SQ's state. */
struct PmdSwSqStats {
    uint64_t claims;
    uint64_t claims_short;
    uint64_t refused;
    uint64_t nop_slots;
    uint64_t db_rings;
    uint64_t db_busy;
    uint64_t comp_calls;
    uint64_t comp_busy;
    uint64_t freed_slots;
    uint64_t tail;
    uint64_t head;
    uint64_t comp_head;
    uint64_t foreign_cqes;
    uint32_t slots;
    uint32_t max_inflight;
    uint16_t group_size;
    uint16_t comp_n;
    uint16_t error;
    uint16_t stride;
};
/* The queue's software-shared SQ counters (--sw-sq); false when the PMD has
 * no such accessor or the queue is not on one. May be called from any thread
 * (relaxed reads of the lane's own counters). */
bool lane_sw_sq_stats(uint16_t port, uint16_t queue, PmdSwSqStats *out);

/* Mirror of struct rte_pmd_mlx5_txq_sn_stats (the PMD of MUSQ_BUILD=o3sn, rte_pmd_mlx5.h): a lane's counters of
 * the placement by SN in the PMD's Tx burst (--sn-recovery pmd). */
struct PmdSnStats {
    uint64_t pkts;
    uint64_t posted;
    uint64_t gap_slots;
    uint64_t late;
    uint64_t foreign;
    uint64_t rebases;
    uint64_t skip_short;
    uint64_t want;
    uint16_t lanes;
    uint16_t lane;
    uint8_t on;
    uint8_t have_sa;
    uint8_t guard;            /* the PMD's overload guard is on for the lane's group (devarg mu_sq_sn_guard) */
    uint64_t guard_trips;     /* rounds taken: the group dropped what it owed together and stayed in order */
    uint64_t guard_pad_slots; /* empty slots posted up to a round's common row */
    uint64_t guard_waits;     /* bursts that took nothing: a round was open, or the lane held back */
    uint64_t guard_sheds;     /* times the lane held back for the ring to drain to half */
};
/* The queue's counters of placement by SN; false when the PMD has no such accessor or the port was not started
 * with mu_sq_sn=1. May be called from any thread (relaxed reads of the lane's own counters). */
bool lane_sn_stats(uint16_t port, uint16_t queue, PmdSnStats *out);

/* Look up the optional accessors of the prom-dpdk mlx5 PMD. Call once, before
 * the workers start. */
void lane_pmd_init();

/* A point in a lane's TX stream, for the elastic layout's gate: "has the NIC sent
 * everything this lane had posted when the mark was taken?". Both calls are for
 * the lane's own lcore.
 *   mu_sq: the lane's WQEBBs posted and not seen completed at the mark; passed once
 *     the lane's completion index has moved that far (a lane asks for a completion
 *     on every comp_n-th of its slots).
 *   software-shared SQ with stride placement: the lane's last slot, (posted - 1) *
 *     lanes + lane; passed once the ring's completed slots reach it (a completion
 *     per comp_n slots of the ring).
 * Both need the ring to keep sending: a ring that stops leaves its last slots
 * without a completion, and the gate's deadline ends the wait. */
struct LaneTxMark {
    uint64_t target = 0;   /* sw-sq: the ring slot count to see completed; mu_sq: WQEBBs still to see completed */
    uint16_t pi = 0;       /* mu_sq: the lane's completion index when last read */
    bool sw = false;
    bool none = false;     /* no accessor in this PMD: passed at once */
};
/* posted: the lane's slots the PMD has accepted since the queue started (SnRec.posted). */
void lane_tx_mark(uint16_t port, uint16_t queue, unsigned lane, unsigned lanes, uint64_t posted, LaneTxMark *m);
/* Handles the queue's completions (without sending) and says whether the mark has been passed. */
bool lane_tx_passed(uint16_t port, uint16_t queue, LaneTxMark *m);
/* Resolve the accessors the two calls use; false when the PMD has neither. Main lcore, once. */
bool lane_tx_mark_init();
/* The prom-dpdk PMD's rte_pmd_mlx5_tx_skip (empty slots on a mu_sq / software-
 * shared SQ lane), resolved at run time; nullptr when the PMD has none. */
using TxSkipFn = int (*)(uint16_t port_id, uint16_t queue_id, uint16_t n);
extern TxSkipFn g_lane_tx_skip;
/* --test-drop-every with --skip-holes: decide per worker whether a drop
 * becomes an empty slot (mu_sq / --sw-sq lane, 1 packet per slot), checking
 * that the PMD has the call and accepts the queue. After the port started. */
int lane_skip_init(AppState &st);
/* Doorbell register writes the PMD has made for a TX queue, cumulative. Reads
 * a record the queue's own lcore writes, kept apart from its hot fields, so it
 * may be called from any thread. False when the PMD cannot tell. */
bool lane_doorbells(uint16_t port, uint16_t queue, uint64_t *doorbells);
/* Resolve the PMD accessor and allocate one log per worker. Returns 0 when the
 * feature is off or ready, -1 on error. */
int lane_epoch_init(AppState &st);
/* Check that the loaded mlx5 PMD's mu_sq slot size matches --pkts-per-wqe and
 * that every group's master runs the configured group size. Returns 0 when it
 * matches or cannot be checked (no accessor), -1 on mismatch. */
int lane_slot_check(const AppState &st);
/* Check that the PMD formed --musq-groups mu_sq groups (rte_pmd_mlx5_txq_mu_group)
 * and log each group's queues and SQNs. -1 when the PMD predates multi-group
 * mu_sq or formed another number of groups; 0 when it matches or the PMD's
 * symbols are not visible in this build. */
int lane_group_check(const AppState &st);
/* Write all logs to cfg.lane_epoch_out (call after the workers have stopped). */
void lane_epoch_dump(AppState &st);
void lane_epoch_cleanup(AppState &st);
/* Slow path: take one sample of every TX lane of the worker and advance to the
 * next boundary. */
void lane_epoch_sample(WorkerCtx *w, uint64_t now);

/* Call once per loop iteration with the TSC value the loop already read. */
static inline void lane_epoch_tick(WorkerCtx *w, uint64_t now)
{
    LaneEpochLog *log = w->epoch_log[0];
    if (log != nullptr && unlikely(now >= log->next_tsc))
        lane_epoch_sample(w, now);
}
