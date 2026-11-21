/* SPDX-License-Identifier: BSD-3-Clause
 * Copyright 2021 6WIND S.A.
 * Copyright 2021 Mellanox Technologies, Ltd
 */

#include <stdint.h>
#include <string.h>
#include <stdlib.h>

#include <eal_export.h>
#include <rte_mbuf.h>
#include <rte_mempool.h>
#include <rte_prefetch.h>
#include <rte_common.h>
#include <rte_branch_prediction.h>
#include <rte_ether.h>
#include <rte_cycles.h>
#include <rte_flow.h>

#include <mlx5_prm.h>
#include <mlx5_common.h>

#include "mlx5_autoconf.h"
#include "mlx5_defs.h"
#include "mlx5.h"
#include "mlx5_utils.h"
#include "mlx5_rxtx.h"
#include "mlx5_tx.h"

#define MLX5_TXOFF_INFO(func, olx) {mlx5_tx_burst_##func, olx},

/**
 * Move QP from error state to running state and initialize indexes.
 *
 * @param txq_ctrl
 *   Pointer to TX queue control structure.
 *
 * @return
 *   0 on success, else -1.
 */
static int
tx_recover_qp(struct mlx5_txq_ctrl *txq_ctrl)
{
	struct mlx5_mp_arg_queue_state_modify sm = {
			.is_wq = 0,
			.queue_id = txq_ctrl->txq.idx,
	};

	/* Only a group's master (or a plain queue) owns the QP object. */
	if (txq_ctrl->is_master) {
		if (mlx5_queue_state_modify(ETH_DEV(txq_ctrl->priv), &sm))
			return -1;
	}
	txq_ctrl->txq.wqe_ci = 0;
	txq_ctrl->txq.wqe_pi = 0;
	txq_ctrl->txq.elts_comp = 0;
	return 0;
}

/* Return 1 if the error CQE is signed otherwise, sign it and return 0. */
static int
check_err_cqe_seen(volatile struct mlx5_error_cqe *err_cqe)
{
	static const uint8_t magic[] = "seen";
	int ret = 1;
	unsigned int i;

	for (i = 0; i < sizeof(magic); ++i)
		if (!ret || err_cqe->rsvd1[i] != magic[i]) {
			ret = 0;
			err_cqe->rsvd1[i] = magic[i];
		}
	return ret;
}

/**
 * Handle error CQE.
 *
 * @param txq
 *   Pointer to TX queue structure.
 * @param error_cqe
 *   Pointer to the error CQE.
 *
 * @return
 *   Negative value if queue recovery failed, otherwise
 *   the error completion entry is handled successfully.
 */
static int
mlx5_tx_error_cqe_handle(struct mlx5_txq_data *__rte_restrict txq,
			 volatile struct mlx5_error_cqe *err_cqe)
{
	if (err_cqe->syndrome != MLX5_CQE_SYNDROME_WR_FLUSH_ERR) {
		const uint16_t wqe_m = ((1 << txq->wqe_n) - 1);
		struct mlx5_txq_ctrl *txq_ctrl =
				container_of(txq, struct mlx5_txq_ctrl, txq);
		uint16_t new_wqe_pi = rte_be_to_cpu_16(err_cqe->wqe_counter);
		int seen = check_err_cqe_seen(err_cqe);

		if (!seen && txq_ctrl->dump_file_n <
		    txq_ctrl->priv->config.max_dump_files_num) {
			MKSTR(err_str, "Unexpected CQE error syndrome "
			      "0x%02x CQN = %u SQN = %u wqe_counter = %u "
			      "wq_ci = %u cq_ci = %u", err_cqe->syndrome,
			      txq->cqe_s, txq->qp_num_8s >> 8,
			      rte_be_to_cpu_16(err_cqe->wqe_counter),
			      txq->wqe_ci, txq->cq_ci);
			MKSTR(name, "dpdk_mlx5_port_%u_txq_%u_index_%u_%u",
			      PORT_ID(txq_ctrl->priv), txq->idx,
			      txq_ctrl->dump_file_n, (uint32_t)rte_rdtsc());
			mlx5_dump_debug_information(name, NULL, err_str, 0);
			mlx5_dump_debug_information(name, "MLX5 Error CQ:",
						    (const void *)((uintptr_t)
						    txq->cqes),
						    sizeof(struct mlx5_error_cqe) *
						    (size_t)RTE_BIT32(txq->cqe_n));
			mlx5_dump_debug_information(name, "MLX5 Error SQ:",
						    (const void *)((uintptr_t)
						    txq->wqes),
						    MLX5_WQE_SIZE *
						    (size_t)RTE_BIT32(txq->wqe_n));
			txq_ctrl->dump_file_n++;
		}
		if (!seen)
			/*
			 * Count errors in WQEs units.
			 * Later it can be improved to count error packets,
			 * for example, by SQ parsing to find how much packets
			 * should be counted for each WQE.
			 */
			txq->stats.oerrors += ((txq->wqe_ci & wqe_m) -
						new_wqe_pi) & wqe_m;
		if (tx_recover_qp(txq_ctrl)) {
			/* Recovering failed - retry later on the same WQE. */
			return -1;
		}
		/* Release all the remaining buffers. */
		txq_free_elts(txq_ctrl);
	}
	return 0;
}

/**
 * Update completion queue consuming index via doorbell
 * and flush the completed data buffers.
 *
 * @param txq
 *   Pointer to TX queue structure.
 * @param last_cqe
 *   valid CQE pointer, if not NULL update txq->wqe_pi and flush the buffers.
 * @param olx
 *   Configured Tx offloads mask. It is fully defined at
 *   compile time and may be used for optimization.
 */
static __rte_always_inline void
mlx5_tx_comp_flush(struct mlx5_txq_data *__rte_restrict txq,
		   volatile struct mlx5_cqe *last_cqe,
		   unsigned int olx __rte_unused)
{
	if (likely(last_cqe != NULL)) {
		uint16_t tail;
		uint16_t gsh = txq->mu_log_stride;
		uint16_t req_idx;

		/*
		 * Under mu_sq this is now always called with txq == the
		 * calling lane's own queue (mlx5_tx_handle_completion services
		 * only its own lane's completions, never a sibling's -- see
		 * that function's comment). wqe_pi is still read from other
		 * contexts on other threads (the /mlx5/musq/txq_status
		 * telemetry callback), so it keeps release ordering rather
		 * than a plain write, but it is no longer a cross-lane write.
		 */
		__atomic_store_n(&txq->wqe_pi,
				  rte_be_to_cpu_16(last_cqe->wqe_counter),
				  __ATOMIC_RELEASE);
		/* Match request_completion's indexing: request count space
		 * (cq_ci >> log_group_size) - 1 gives the slot of the head
		 * for the CQE we just advanced past.
		 */
		req_idx = ((txq->cq_ci >> gsh) - 1U) & txq->cqe_m;
		tail = txq->fcqs[req_idx];
		if (likely(tail != txq->elts_tail)) {
			mlx5_tx_free_elts(txq, tail, olx);
			MLX5_ASSERT(tail == txq->elts_tail);
		}
	}
}

/*
 * The CQE at this lane's own index n does not carry the WQE counter of the
 * slot this lane requested it on (mlx5_tx_mu_req_wqe), so the lanes did not
 * request completions on the same rows and the CQE-to-lane mapping is
 * broken. The caller leaves the CQE unconsumed, so this lane stops completing
 * (and the group stalls on its full ring) rather than free mbufs on someone
 * else's completion. The lane finds the same CQE on every call, so log the
 * first time and then at every power of two.
 */
static __rte_noinline __rte_cold void
mlx5_tx_mu_foreign_cqe(struct mlx5_txq_data *__rte_restrict txq, uint16_t n,
		       uint16_t wqe_counter, uint16_t expect)
{
	uint64_t cnt = ++txq->mu_cqe_foreign;

	if (cnt & (cnt - 1))
		return;
	DRV_LOG(ERR,
		"Port %u Tx queue %u: mu_sq CQE %u (this lane's own index) "
		"completes WQE %u, expected WQE %u; CQE-to-lane mapping broken, "
		"lane stopped completing (seen %" PRIu64 " times).",
		txq->port_id, txq->idx, n, wqe_counter, expect, cnt);
}

/* Whether mlx5_tx_error_cqe_handle() has already handled this error CQE. */
static int
mlx5_tx_err_cqe_was_seen(volatile struct mlx5_error_cqe *err_cqe)
{
	static const uint8_t magic[] = "seen";
	unsigned int i;

	for (i = 0; i < sizeof(magic); ++i)
		if (err_cqe->rsvd1[i] != magic[i])
			return 0;
	return 1;
}

/*
 * An error CQE at this lane's own CQE index n. After an error the SQ
 * completes nothing successfully (later WQEs are flushed with error CQEs),
 * so the CQE that caused it lies after this lane's last consumed CQE and at
 * or before n. Scan that window -- every lane's CQEs, the failing WQE may be
 * another lane's -- and let the master, which owns the real QP, handle each
 * error CQE once. The CQEs stay unconsumed. Serialized by cq_lock; a lane
 * losing the trylock finds the error again on its next call. This cold path
 * is the only place a lane reads other lanes' CQEs.
 */
static __rte_noinline __rte_cold void
mlx5_tx_mu_error_cqe(struct mlx5_txq_data *__rte_restrict txq, uint16_t n)
{
	struct mlx5_mu_group *grp = txq->mu_grp;
	struct mlx5_txq_data *master = grp->lanes[0];
	uint16_t ci = (uint16_t)(txq->cq_ci - (1U << txq->mu_log_stride) + 1);

	if (!rte_spinlock_trylock(&grp->cq_lock))
		return;
	for (; (int16_t)(uint16_t)(n - ci) >= 0; ++ci) {
		volatile struct mlx5_cqe *cqe = &txq->cqes[ci & txq->cqe_m];
		volatile struct mlx5_error_cqe *err_cqe =
			(volatile struct mlx5_error_cqe *)cqe;

		if (check_cqe(cqe, txq->cqe_s, ci) != MLX5_CQE_STATUS_ERR ||
		    mlx5_tx_err_cqe_was_seen(err_cqe))
			continue;
		rte_wmb();
		if (mlx5_tx_error_cqe_handle(master, err_cqe) < 0)
			break;
	}
	rte_spinlock_unlock(&grp->cq_lock);
}

/*
 * A software-shared SQ: an error CQE at index ci. Logged once; the SQ stops
 * (claims are refused from then on, mlx5_tx_sw_claim) rather than being
 * reset under the other queues. Under the SQ's lock.
 */
static __rte_noinline __rte_cold void
mlx5_tx_sw_error_cqe(struct mlx5_txq_data *__rte_restrict txq,
		     volatile struct mlx5_cqe *cqe, uint16_t ci)
{
	struct mlx5_sw_sq *sq = txq->sw_sq;
	volatile struct mlx5_error_cqe *err =
		(volatile struct mlx5_error_cqe *)cqe;

	if (sq->error)
		return;
	sq->error = 1;
	DRV_LOG(ERR,
		"Port %u Tx queue %u: software-shared SQ %u (SQN 0x%x) error "
		"CQE %u, syndrome 0x%02x, WQE counter %u; the SQ stopped "
		"(claimed %" PRIu64 ", announced %" PRIu64 ", completed %" PRIu64 ").",
		txq->port_id, txq->idx, sq->idx, sq->sqn, ci, err->syndrome,
		rte_be_to_cpu_16(err->wqe_counter), sq->tail, sq->head,
		sq->comp_head);
}

/*
 * A software-shared SQ: the CQE at ci does not carry the WQE counter of the
 * slot the next completion was requested on, so the request rule broke
 * somewhere: a bug. The CQE stays unconsumed and the SQ stops completing.
 * Logged the first time and at every power of two.
 */
static __rte_noinline __rte_cold void
mlx5_tx_sw_foreign_cqe(struct mlx5_txq_data *__rte_restrict txq, uint16_t ci,
		       uint16_t wqe_counter, uint16_t expect)
{
	struct mlx5_sw_sq *sq = txq->sw_sq;
	uint64_t cnt = ++sq->foreign;

	if (cnt & (cnt - 1))
		return;
	DRV_LOG(ERR,
		"Port %u Tx queue %u: software-shared SQ %u CQE %u completes "
		"WQE %u, expected WQE %u (slot %" PRIu64 "); the SQ stopped "
		"completing (seen %" PRIu64 " times).",
		txq->port_id, txq->idx, sq->idx, ci, wqe_counter, expect,
		sq->next_req, cnt);
}

/**
 * Manage the completions of a software-shared SQ, for the whole group, if
 * this queue gets the lock (else another queue is at it). A completion was
 * requested on every comp_n-th slot by slot number, and one SQ completes in
 * order, so the CQEs are expected for slots next_req, next_req + comp_n,
 * ...; each must carry its slot's WQE counter. Completing slot k moves
 * comp_head past it, which claims are bounded by and from which every
 * queue frees its own mbufs (mlx5_tx_sw_reap); nothing is freed here. At
 * most MLX5_SW_SQ_COMP_MAX_CQE CQEs per call.
 *
 * @param txq
 *   Pointer to TX queue structure.
 * @param olx
 *   Configured Tx offloads mask.
 */
static void
mlx5_tx_sw_handle_completion(struct mlx5_txq_data *__rte_restrict txq,
			     unsigned int olx __rte_unused)
{
	struct mlx5_sw_sq *sq = txq->sw_sq;
	unsigned int count = MLX5_SW_SQ_COMP_MAX_CQE;
	uint64_t comp_head, next_req;
	uint16_t cq_ci;
	bool any = false;

	if (__atomic_load_n(&sq->lock, __ATOMIC_RELAXED) != 0 ||
	    __atomic_exchange_n(&sq->lock, 1, __ATOMIC_ACQUIRE) != 0) {
		txq->sw_comp_busy++;
		return;
	}
	txq->sw_comp_calls++;
	cq_ci = sq->cq_ci;
	comp_head = sq->comp_head;
	next_req = sq->next_req;
	while (count--) {
		volatile struct mlx5_cqe *cqe = &sq->cqes[cq_ci & sq->cqe_m];
		int ret = check_cqe(cqe, sq->cqe_s, cq_ci);
		uint16_t wqe_counter, expect;

		if (unlikely(ret != MLX5_CQE_STATUS_SW_OWN)) {
			if (unlikely(ret == MLX5_CQE_STATUS_ERR)) {
				rte_wmb();
				mlx5_tx_sw_error_cqe(txq, cqe, cq_ci);
			}
			break;
		}
		wqe_counter = rte_be_to_cpu_16(cqe->wqe_counter);
		expect = (uint16_t)(next_req * sq->slot_wqebbs);
		if (unlikely(wqe_counter != expect)) {
			mlx5_tx_sw_foreign_cqe(txq, cq_ci, wqe_counter, expect);
			break;
		}
		if (__rte_trace_point_fp_is_enabled()) {
			uint64_t ts = rte_be_to_cpu_64(cqe->timestamp);

			if (txq->rt_timestamp)
				ts = mlx5_txpp_convert_rx_ts(NULL, ts);
			rte_pmd_mlx5_trace_tx_complete(txq->port_id, txq->idx,
						       wqe_counter, ts);
		}
		comp_head = next_req + 1;
		next_req += sq->comp_n;
		cq_ci++;
		any = true;
	}
	if (any) {
		sq->cq_ci = cq_ci;
		sq->next_req = next_req;
		rte_compiler_barrier();
		*sq->cq_db = rte_cpu_to_be_32(cq_ci);
		/* Release: the slots completed may be reaped and claimed again. */
		__atomic_store_n(&sq->comp_head, comp_head, __ATOMIC_RELEASE);
		txq->sw_comp_seen = comp_head;
	}
	__atomic_store_n(&sq->lock, 0, __ATOMIC_RELEASE);
}

/**
 * Manage TX completions. This routine checks the CQ for
 * arrived CQEs, deduces the last accomplished WQE in SQ,
 * updates SQ producing index and frees all completed mbufs.
 *
 * @param txq
 *   Pointer to TX queue structure.
 * @param olx
 *   Configured Tx offloads mask. It is fully defined at
 *   compile time and may be used for optimization.
 *
 * NOTE: not inlined intentionally, it makes tx_burst
 * routine smaller, simple and faster - from experiments.
 */
void
mlx5_tx_handle_completion(struct mlx5_txq_data *__rte_restrict txq,
			  unsigned int olx __rte_unused)
{
	if (txq->sw_sq != NULL) {
		mlx5_tx_sw_handle_completion(txq, olx);
		return;
	}
	if (txq->mu_log_grp == 0) {
		/* Single-user SQ: this lane owns its CQ outright, original
		 * per-queue logic applies unchanged. */
		unsigned int count = MLX5_TX_COMP_MAX_CQE;
		volatile struct mlx5_cqe *last_cqe = NULL;
		bool ring_doorbell = false;
		int ret;

		do {
			volatile struct mlx5_cqe *cqe;

			cqe = &txq->cqes[txq->cq_ci & txq->cqe_m];
			ret = check_cqe(cqe, txq->cqe_s, txq->cq_ci);
			if (unlikely(ret != MLX5_CQE_STATUS_SW_OWN)) {
				if (likely(ret != MLX5_CQE_STATUS_ERR)) {
					/* No new CQEs in completion queue. */
					MLX5_ASSERT(ret == MLX5_CQE_STATUS_HW_OWN);
					break;
				}
				/*
				 * Some error occurred, try to restart.
				 * We have no barrier after WQE related Doorbell
				 * written, make sure all writes are completed
				 * here, before we might perform SQ reset.
				 */
				rte_wmb();
				ret = mlx5_tx_error_cqe_handle
					(txq, (volatile struct mlx5_error_cqe *)cqe);
				if (unlikely(ret < 0)) {
					/*
					 * Some error occurred on queue error
					 * handling, we do not advance the index
					 * here, allowing to retry on next call.
					 */
					return;
				}
				/*
				 * We are going to fetch all entries with
				 * MLX5_CQE_SYNDROME_WR_FLUSH_ERR status.
				 * The send queue is supposed to be empty.
				 */
				ring_doorbell = true;
				txq->cq_ci += 1;
				txq->cq_pi = txq->cq_ci;
				last_cqe = NULL;
				continue;
			}
			/* Normal transmit completion. */
			MLX5_ASSERT(txq->cq_ci != txq->cq_pi);
#ifdef RTE_LIBRTE_MLX5_DEBUG
			MLX5_ASSERT((txq->fcqs[txq->cq_ci & txq->cqe_m] >> 16) ==
				    cqe->wqe_counter);
#endif
			if (__rte_trace_point_fp_is_enabled()) {
				uint64_t ts = rte_be_to_cpu_64(cqe->timestamp);
				uint16_t wqe_id = rte_be_to_cpu_16(cqe->wqe_counter);

				if (txq->rt_timestamp)
					ts = mlx5_txpp_convert_rx_ts(NULL, ts);
				rte_pmd_mlx5_trace_tx_complete(txq->port_id, txq->idx,
							       wqe_id, ts);
			}
			ring_doorbell = true;
			txq->cq_ci += 1;
			last_cqe = cqe;
			/*
			 * We have to restrict the amount of processed CQEs
			 * in one tx_burst routine call. The CQ may be large
			 * and many CQEs may be updated by the NIC in one
			 * transaction. Buffers freeing is time consuming,
			 * multiple iterations may introduce significant latency.
			 */
			if (likely(--count == 0))
				break;
		} while (true);
		if (likely(ring_doorbell)) {
			/* Ring doorbell to notify hardware. */
			rte_compiler_barrier();
			*txq->cq_db = rte_cpu_to_be_32(txq->cq_ci);
			mlx5_tx_comp_flush(txq, last_cqe, olx);
		}
		return;
	}

	/*
	 * Multi-user SQ: every lane in the group shares one physical CQ.
	 *
	 * Each lane services only its own completions -- writing only its own
	 * cq_ci/wqe_pi/elts_tail and freeing only its own mbufs, on its own
	 * core, into its own mempool cache. (Servicing them from whichever lane
	 * held a lock made a lane's state and mbufs routinely written and freed
	 * by a sibling's core: a large source of cross-core cache-line traffic,
	 * see MUSQ_TEST_RESULTS.md, 2026-09-08.)
	 *
	 * All lanes request a completion on every comp_n-th slot, the same rows
	 * (mlx5_tx_mu_request_completion), and hardware writes CQEs in WQE
	 * order, so CQE n belongs to lane n % group_size. A lane's outstanding
	 * requests are therefore at txq->cq_ci, cq_ci + group_size, ...,
	 * cq_pi - group_size, and since one SQ completes in order, finding one
	 * of them done means every earlier one is done too. So the lane does not
	 * read them one by one: it probes the newest, then steps back 1, 2, 4,
	 * ... requests until one is done, and consumes everything up to it --
	 * usually one or two CQE reads per call, all on lines no other lane
	 * reads. The CQE it consumes must carry the WQE counter of the slot the
	 * request was made on (mlx5_tx_mu_req_wqe).
	 *
	 * Nothing is published: the CQ is created with overrun_ignore and the
	 * WQ flow control keeps hardware from overwriting a CQE before its lane
	 * has passed it (mlx5_txq_devx_obj_new), so the completion path takes
	 * no lock and writes no shared state.
	 */
	{
		const uint16_t step = 1U << txq->mu_log_stride;
		const uint16_t lo = txq->cq_ci;
		const uint16_t hi = (uint16_t)(txq->cq_pi - step);
		uint16_t back = 0;

		/* Nothing requested that is not consumed: no CQE to read. */
		if (lo == txq->cq_pi)
			return;
		for (;;) {
			uint16_t n = (uint16_t)(hi - lo) > back ?
				     (uint16_t)(hi - back) : lo;
			volatile struct mlx5_cqe *cqe = &txq->cqes[n & txq->cqe_m];
			int ret = check_cqe(cqe, txq->cqe_s, n);

			if (likely(ret == MLX5_CQE_STATUS_SW_OWN)) {
				uint16_t wqe_counter = rte_be_to_cpu_16(cqe->wqe_counter);
				uint16_t expect = mlx5_tx_mu_req_wqe(txq, n);

				if (unlikely(wqe_counter != expect)) {
					/* Left unconsumed: freeing on another
					 * slot's completion could free mbufs
					 * hardware has not sent yet. */
					mlx5_tx_mu_foreign_cqe(txq, n, wqe_counter,
							       expect);
					return;
				}
				if (__rte_trace_point_fp_is_enabled()) {
					uint64_t ts = rte_be_to_cpu_64(cqe->timestamp);

					if (txq->rt_timestamp)
						ts = mlx5_txpp_convert_rx_ts(NULL, ts);
					rte_pmd_mlx5_trace_tx_complete(txq->port_id,
								       txq->idx,
								       wqe_counter, ts);
				}
				txq->cq_ci = (uint16_t)(n + step);
				mlx5_tx_comp_flush(txq, cqe, olx);
				return;
			}
			if (unlikely(ret == MLX5_CQE_STATUS_ERR)) {
				mlx5_tx_mu_error_cqe(txq, n);
				return;
			}
			/* Not done yet. Not even the oldest: nothing to do. */
			if (n == lo)
				return;
			back = back ? (uint16_t)(back << 1) : step;
		}
	}
}

/**
 * DPDK callback to check the status of a Tx descriptor.
 *
 * @param tx_queue
 *   The Tx queue.
 * @param[in] offset
 *   The index of the descriptor in the ring.
 *
 * @return
 *   The status of the Tx descriptor.
 */
int
mlx5_tx_descriptor_status(void *tx_queue, uint16_t offset)
{
	struct mlx5_txq_data *__rte_restrict txq = tx_queue;
	uint16_t used;

	mlx5_tx_handle_completion(txq, 0);
	used = txq->elts_head - txq->elts_tail;
	if (offset < used)
		return RTE_ETH_TX_DESC_FULL;
	return RTE_ETH_TX_DESC_DONE;
}

/*
 * Array of declared and compiled Tx burst function and corresponding
 * supported offloads set. The array is used to select the Tx burst
 * function for specified offloads set at Tx queue configuration time.
 */
const struct {
	eth_tx_burst_t func;
	unsigned int olx;
} txoff_func[] = {
MLX5_TXOFF_INFO(full_empw,
		MLX5_TXOFF_CONFIG_MULTI | MLX5_TXOFF_CONFIG_TSO |
		MLX5_TXOFF_CONFIG_SWP |	MLX5_TXOFF_CONFIG_CSUM |
		MLX5_TXOFF_CONFIG_INLINE | MLX5_TXOFF_CONFIG_VLAN |
		MLX5_TXOFF_CONFIG_METADATA | MLX5_TXOFF_CONFIG_EMPW)

MLX5_TXOFF_INFO(none_empw,
		MLX5_TXOFF_CONFIG_NONE | MLX5_TXOFF_CONFIG_EMPW)

MLX5_TXOFF_INFO(md_empw,
		MLX5_TXOFF_CONFIG_METADATA | MLX5_TXOFF_CONFIG_EMPW)

MLX5_TXOFF_INFO(mt_empw,
		MLX5_TXOFF_CONFIG_MULTI | MLX5_TXOFF_CONFIG_TSO |
		MLX5_TXOFF_CONFIG_METADATA | MLX5_TXOFF_CONFIG_EMPW)

MLX5_TXOFF_INFO(mtsc_empw,
		MLX5_TXOFF_CONFIG_MULTI | MLX5_TXOFF_CONFIG_TSO |
		MLX5_TXOFF_CONFIG_SWP |	MLX5_TXOFF_CONFIG_CSUM |
		MLX5_TXOFF_CONFIG_METADATA | MLX5_TXOFF_CONFIG_EMPW)

MLX5_TXOFF_INFO(mti_empw,
		MLX5_TXOFF_CONFIG_MULTI | MLX5_TXOFF_CONFIG_TSO |
		MLX5_TXOFF_CONFIG_INLINE |
		MLX5_TXOFF_CONFIG_METADATA | MLX5_TXOFF_CONFIG_EMPW)

MLX5_TXOFF_INFO(mtv_empw,
		MLX5_TXOFF_CONFIG_MULTI | MLX5_TXOFF_CONFIG_TSO |
		MLX5_TXOFF_CONFIG_VLAN |
		MLX5_TXOFF_CONFIG_METADATA | MLX5_TXOFF_CONFIG_EMPW)

MLX5_TXOFF_INFO(mtiv_empw,
		MLX5_TXOFF_CONFIG_MULTI | MLX5_TXOFF_CONFIG_TSO |
		MLX5_TXOFF_CONFIG_INLINE | MLX5_TXOFF_CONFIG_VLAN |
		MLX5_TXOFF_CONFIG_METADATA | MLX5_TXOFF_CONFIG_EMPW)

MLX5_TXOFF_INFO(sc_empw,
		MLX5_TXOFF_CONFIG_SWP |	MLX5_TXOFF_CONFIG_CSUM |
		MLX5_TXOFF_CONFIG_METADATA | MLX5_TXOFF_CONFIG_EMPW)

MLX5_TXOFF_INFO(sci_empw,
		MLX5_TXOFF_CONFIG_SWP |	MLX5_TXOFF_CONFIG_CSUM |
		MLX5_TXOFF_CONFIG_INLINE |
		MLX5_TXOFF_CONFIG_METADATA | MLX5_TXOFF_CONFIG_EMPW)

MLX5_TXOFF_INFO(scv_empw,
		MLX5_TXOFF_CONFIG_SWP |	MLX5_TXOFF_CONFIG_CSUM |
		MLX5_TXOFF_CONFIG_VLAN |
		MLX5_TXOFF_CONFIG_METADATA | MLX5_TXOFF_CONFIG_EMPW)

MLX5_TXOFF_INFO(sciv_empw,
		MLX5_TXOFF_CONFIG_SWP |	MLX5_TXOFF_CONFIG_CSUM |
		MLX5_TXOFF_CONFIG_INLINE | MLX5_TXOFF_CONFIG_VLAN |
		MLX5_TXOFF_CONFIG_METADATA | MLX5_TXOFF_CONFIG_EMPW)

MLX5_TXOFF_INFO(i_empw,
		MLX5_TXOFF_CONFIG_INLINE |
		MLX5_TXOFF_CONFIG_METADATA | MLX5_TXOFF_CONFIG_EMPW)

MLX5_TXOFF_INFO(v_empw,
		MLX5_TXOFF_CONFIG_VLAN |
		MLX5_TXOFF_CONFIG_METADATA | MLX5_TXOFF_CONFIG_EMPW)

MLX5_TXOFF_INFO(iv_empw,
		MLX5_TXOFF_CONFIG_INLINE | MLX5_TXOFF_CONFIG_VLAN |
		MLX5_TXOFF_CONFIG_METADATA | MLX5_TXOFF_CONFIG_EMPW)

MLX5_TXOFF_INFO(full_ts_nompw,
		MLX5_TXOFF_CONFIG_FULL | MLX5_TXOFF_CONFIG_TXPP)

MLX5_TXOFF_INFO(full_ts_nompwi,
		MLX5_TXOFF_CONFIG_MULTI | MLX5_TXOFF_CONFIG_TSO |
		MLX5_TXOFF_CONFIG_SWP | MLX5_TXOFF_CONFIG_CSUM |
		MLX5_TXOFF_CONFIG_VLAN | MLX5_TXOFF_CONFIG_METADATA |
		MLX5_TXOFF_CONFIG_TXPP)

MLX5_TXOFF_INFO(full_ts,
		MLX5_TXOFF_CONFIG_FULL | MLX5_TXOFF_CONFIG_TXPP |
		MLX5_TXOFF_CONFIG_EMPW)

MLX5_TXOFF_INFO(full_ts_noi,
		MLX5_TXOFF_CONFIG_MULTI | MLX5_TXOFF_CONFIG_TSO |
		MLX5_TXOFF_CONFIG_SWP | MLX5_TXOFF_CONFIG_CSUM |
		MLX5_TXOFF_CONFIG_VLAN | MLX5_TXOFF_CONFIG_METADATA |
		MLX5_TXOFF_CONFIG_TXPP | MLX5_TXOFF_CONFIG_EMPW)

MLX5_TXOFF_INFO(none_ts,
		MLX5_TXOFF_CONFIG_NONE | MLX5_TXOFF_CONFIG_TXPP |
		MLX5_TXOFF_CONFIG_EMPW)

MLX5_TXOFF_INFO(mdi_ts,
		MLX5_TXOFF_CONFIG_INLINE | MLX5_TXOFF_CONFIG_METADATA |
		MLX5_TXOFF_CONFIG_TXPP | MLX5_TXOFF_CONFIG_EMPW)

MLX5_TXOFF_INFO(mti_ts,
		MLX5_TXOFF_CONFIG_MULTI | MLX5_TXOFF_CONFIG_TSO |
		MLX5_TXOFF_CONFIG_INLINE | MLX5_TXOFF_CONFIG_METADATA |
		MLX5_TXOFF_CONFIG_TXPP | MLX5_TXOFF_CONFIG_EMPW)

MLX5_TXOFF_INFO(mtiv_ts,
		MLX5_TXOFF_CONFIG_MULTI | MLX5_TXOFF_CONFIG_TSO |
		MLX5_TXOFF_CONFIG_INLINE | MLX5_TXOFF_CONFIG_VLAN |
		MLX5_TXOFF_CONFIG_METADATA | MLX5_TXOFF_CONFIG_TXPP |
		MLX5_TXOFF_CONFIG_EMPW)

MLX5_TXOFF_INFO(full,
		MLX5_TXOFF_CONFIG_MULTI | MLX5_TXOFF_CONFIG_TSO |
		MLX5_TXOFF_CONFIG_SWP |	MLX5_TXOFF_CONFIG_CSUM |
		MLX5_TXOFF_CONFIG_INLINE | MLX5_TXOFF_CONFIG_VLAN |
		MLX5_TXOFF_CONFIG_METADATA)

MLX5_TXOFF_INFO(none,
		MLX5_TXOFF_CONFIG_NONE)

MLX5_TXOFF_INFO(md,
		MLX5_TXOFF_CONFIG_METADATA)

MLX5_TXOFF_INFO(mt,
		MLX5_TXOFF_CONFIG_MULTI | MLX5_TXOFF_CONFIG_TSO |
		MLX5_TXOFF_CONFIG_METADATA)

MLX5_TXOFF_INFO(mtsc,
		MLX5_TXOFF_CONFIG_MULTI | MLX5_TXOFF_CONFIG_TSO |
		MLX5_TXOFF_CONFIG_SWP |	MLX5_TXOFF_CONFIG_CSUM |
		MLX5_TXOFF_CONFIG_METADATA)

MLX5_TXOFF_INFO(mti,
		MLX5_TXOFF_CONFIG_MULTI | MLX5_TXOFF_CONFIG_TSO |
		MLX5_TXOFF_CONFIG_INLINE |
		MLX5_TXOFF_CONFIG_METADATA)

MLX5_TXOFF_INFO(mtv,
		MLX5_TXOFF_CONFIG_MULTI | MLX5_TXOFF_CONFIG_TSO |
		MLX5_TXOFF_CONFIG_VLAN |
		MLX5_TXOFF_CONFIG_METADATA)

MLX5_TXOFF_INFO(mtiv,
		MLX5_TXOFF_CONFIG_MULTI | MLX5_TXOFF_CONFIG_TSO |
		MLX5_TXOFF_CONFIG_INLINE | MLX5_TXOFF_CONFIG_VLAN |
		MLX5_TXOFF_CONFIG_METADATA)

MLX5_TXOFF_INFO(sc,
		MLX5_TXOFF_CONFIG_SWP |	MLX5_TXOFF_CONFIG_CSUM |
		MLX5_TXOFF_CONFIG_METADATA)

MLX5_TXOFF_INFO(sci,
		MLX5_TXOFF_CONFIG_SWP |	MLX5_TXOFF_CONFIG_CSUM |
		MLX5_TXOFF_CONFIG_INLINE |
		MLX5_TXOFF_CONFIG_METADATA)

MLX5_TXOFF_INFO(scv,
		MLX5_TXOFF_CONFIG_SWP |	MLX5_TXOFF_CONFIG_CSUM |
		MLX5_TXOFF_CONFIG_VLAN |
		MLX5_TXOFF_CONFIG_METADATA)

MLX5_TXOFF_INFO(sciv,
		MLX5_TXOFF_CONFIG_SWP |	MLX5_TXOFF_CONFIG_CSUM |
		MLX5_TXOFF_CONFIG_INLINE | MLX5_TXOFF_CONFIG_VLAN |
		MLX5_TXOFF_CONFIG_METADATA)

MLX5_TXOFF_INFO(i,
		MLX5_TXOFF_CONFIG_INLINE |
		MLX5_TXOFF_CONFIG_METADATA)

MLX5_TXOFF_INFO(v,
		MLX5_TXOFF_CONFIG_VLAN |
		MLX5_TXOFF_CONFIG_METADATA)

MLX5_TXOFF_INFO(iv,
		MLX5_TXOFF_CONFIG_INLINE | MLX5_TXOFF_CONFIG_VLAN |
		MLX5_TXOFF_CONFIG_METADATA)

MLX5_TXOFF_INFO(none_mpw,
		MLX5_TXOFF_CONFIG_NONE | MLX5_TXOFF_CONFIG_EMPW |
		MLX5_TXOFF_CONFIG_MPW)

MLX5_TXOFF_INFO(mci_mpw,
		MLX5_TXOFF_CONFIG_MULTI | MLX5_TXOFF_CONFIG_CSUM |
		MLX5_TXOFF_CONFIG_INLINE | MLX5_TXOFF_CONFIG_EMPW |
		MLX5_TXOFF_CONFIG_MPW)

MLX5_TXOFF_INFO(mc_mpw,
		MLX5_TXOFF_CONFIG_MULTI | MLX5_TXOFF_CONFIG_CSUM |
		MLX5_TXOFF_CONFIG_EMPW | MLX5_TXOFF_CONFIG_MPW)

MLX5_TXOFF_INFO(i_mpw,
		MLX5_TXOFF_CONFIG_INLINE | MLX5_TXOFF_CONFIG_EMPW |
		MLX5_TXOFF_CONFIG_MPW)
};

/**
 * Configure the Tx function to use. The routine checks configured
 * Tx offloads for the device and selects appropriate Tx burst routine.
 * There are multiple Tx burst routines compiled from the same template
 * in the most optimal way for the dedicated Tx offloads set.
 *
 * @param dev
 *   Pointer to private data structure.
 *
 * @return
 *   Pointer to selected Tx burst function.
 */
eth_tx_burst_t
mlx5_select_tx_function(struct rte_eth_dev *dev)
{
	struct mlx5_priv *priv = dev->data->dev_private;
	struct mlx5_port_config *config = &priv->config;
	uint64_t tx_offloads = dev->data->dev_conf.txmode.offloads;
	unsigned int diff = 0, olx = 0, i, m;

	MLX5_ASSERT(priv);
	if (tx_offloads & RTE_ETH_TX_OFFLOAD_MULTI_SEGS) {
		/* We should support Multi-Segment Packets. */
		olx |= MLX5_TXOFF_CONFIG_MULTI;
	}
	if (tx_offloads & (RTE_ETH_TX_OFFLOAD_TCP_TSO |
			   RTE_ETH_TX_OFFLOAD_VXLAN_TNL_TSO |
			   RTE_ETH_TX_OFFLOAD_GRE_TNL_TSO |
			   RTE_ETH_TX_OFFLOAD_IP_TNL_TSO |
			   RTE_ETH_TX_OFFLOAD_UDP_TNL_TSO)) {
		/* We should support TCP Send Offload. */
		olx |= MLX5_TXOFF_CONFIG_TSO;
	}
	if (tx_offloads & (RTE_ETH_TX_OFFLOAD_IP_TNL_TSO |
			   RTE_ETH_TX_OFFLOAD_UDP_TNL_TSO |
			   RTE_ETH_TX_OFFLOAD_OUTER_IPV4_CKSUM)) {
		/* We should support Software Parser for Tunnels. */
		olx |= MLX5_TXOFF_CONFIG_SWP;
	}
	if (tx_offloads & (RTE_ETH_TX_OFFLOAD_IPV4_CKSUM |
			   RTE_ETH_TX_OFFLOAD_UDP_CKSUM |
			   RTE_ETH_TX_OFFLOAD_TCP_CKSUM |
			   RTE_ETH_TX_OFFLOAD_OUTER_IPV4_CKSUM)) {
		/* We should support IP/TCP/UDP Checksums. */
		olx |= MLX5_TXOFF_CONFIG_CSUM;
	}
	if (tx_offloads & RTE_ETH_TX_OFFLOAD_VLAN_INSERT) {
		/* We should support VLAN insertion. */
		olx |= MLX5_TXOFF_CONFIG_VLAN;
	}
	if (tx_offloads & RTE_ETH_TX_OFFLOAD_SEND_ON_TIMESTAMP &&
	    rte_mbuf_dynflag_lookup
			(RTE_MBUF_DYNFLAG_TX_TIMESTAMP_NAME, NULL) >= 0 &&
	    rte_mbuf_dynfield_lookup
			(RTE_MBUF_DYNFIELD_TIMESTAMP_NAME, NULL) >= 0) {
		/* Offload configured, dynamic entities registered. */
		olx |= MLX5_TXOFF_CONFIG_TXPP;
	}
	if (priv->txqs_n && (*priv->txqs)[0]) {
		struct mlx5_txq_data *txd = (*priv->txqs)[0];

		if (txd->inlen_send) {
			/*
			 * Check the data inline requirements. Data inline
			 * is enabled on per device basis, we can check
			 * the first Tx queue only.
			 *
			 * If device does not support VLAN insertion in WQE
			 * and some queues are requested to perform VLAN
			 * insertion offload than inline must be enabled.
			 */
			olx |= MLX5_TXOFF_CONFIG_INLINE;
		}
	}
	if (config->mps == MLX5_MPW_ENHANCED &&
	    config->txq_inline_min <= 0) {
		/*
		 * The NIC supports Enhanced Multi-Packet Write
		 * and does not require minimal inline data.
		 *
		 * mu_sq now uses this path deliberately: each lane batches
		 * MLX5_MU_EMPW_PKTS (32) packets into one Enhanced-MPW WQE
		 * per fixed-size slot (mlx5_tx_burst_empw_simple()'s mu_sq
		 * branch), instead of one single-packet SEND WQE per packet.
		 * An earlier version of this fork excluded eMPW under mu_sq
		 * entirely because the addressing scheme of the time (WQE
		 * slot derived from each packet's own ESP sequence number)
		 * could jump non-monotonically and was never made batch-safe
		 * -- that scheme was rolled back (see mlx5_tx.h,
		 * single_no_inline's history) in favor of a plain per-lane
		 * reserved slot, which eMPW-under-mu_sq is built on.
		 */
		olx |= MLX5_TXOFF_CONFIG_EMPW;
	}
	if (rte_flow_dynf_metadata_avail()) {
		/* We should support Flow metadata. */
		olx |= MLX5_TXOFF_CONFIG_METADATA;
	}
	if (config->mps == MLX5_MPW && config->mu_sq_log_grp_size == 0) {
		/*
		 * The NIC supports Legacy Multi-Packet Write.
		 * The MLX5_TXOFF_CONFIG_MPW controls the descriptor building
		 * method in combination with MLX5_TXOFF_CONFIG_EMPW.
		 *
		 * Still excluded under mu_sq, unlike Enhanced MPW above:
		 * legacy MPW uses a different WQE layout (all packets must
		 * share one length, eseg->mss instead of per-packet dsegs)
		 * that mlx5_tx_burst_empw_simple()'s mu_sq slot-close path
		 * was not written against -- only the Enhanced-MPW format is
		 * exercised there.
		 */
		if (!(olx & (MLX5_TXOFF_CONFIG_TSO |
			     MLX5_TXOFF_CONFIG_SWP |
			     MLX5_TXOFF_CONFIG_VLAN |
			     MLX5_TXOFF_CONFIG_METADATA)))
			olx |= MLX5_TXOFF_CONFIG_EMPW |
			       MLX5_TXOFF_CONFIG_MPW;
	}
	/*
	 * Scan the routines table to find the minimal
	 * satisfying routine with requested offloads.
	 */
	m = RTE_DIM(txoff_func);
	for (i = 0; i < RTE_DIM(txoff_func); i++) {
		unsigned int tmp;

		tmp = txoff_func[i].olx;
		if (tmp == olx) {
			/* Meets requested offloads exactly.*/
			m = i;
			break;
		}
		if ((tmp & olx) != olx) {
			/* Does not meet requested offloads at all. */
			continue;
		}
		if ((olx ^ tmp) & MLX5_TXOFF_CONFIG_MPW)
			/* Do not enable legacy MPW if not configured. */
			continue;
		if ((olx ^ tmp) & MLX5_TXOFF_CONFIG_EMPW)
			/* Do not enable eMPW if not configured. */
			continue;
		if ((olx ^ tmp) & MLX5_TXOFF_CONFIG_INLINE)
			/* Do not enable inlining if not configured. */
			continue;
		if ((olx ^ tmp) & MLX5_TXOFF_CONFIG_TXPP)
			/* Do not enable scheduling if not configured. */
			continue;
		/*
		 * Some routine meets the requirements.
		 * Check whether it has minimal amount
		 * of not requested offloads.
		 */
		tmp = rte_popcount64(tmp & ~olx);
		if (m >= RTE_DIM(txoff_func) || tmp < diff) {
			/* First or better match, save and continue. */
			m = i;
			diff = tmp;
			continue;
		}
		if (tmp == diff) {
			tmp = txoff_func[i].olx ^ txoff_func[m].olx;
			if (rte_ffs32(txoff_func[i].olx & ~tmp) <
			    rte_ffs32(txoff_func[m].olx & ~tmp)) {
				/* Lighter not requested offload. */
				m = i;
			}
		}
	}
	if (m >= RTE_DIM(txoff_func)) {
		DRV_LOG(DEBUG, "port %u has no selected Tx function"
			       " for requested offloads %04X",
				dev->data->port_id, olx);
		return NULL;
	}
	DRV_LOG(DEBUG, "port %u has selected Tx function"
		       " supporting offloads %04X/%04X",
			dev->data->port_id, olx, txoff_func[m].olx);
	if (txoff_func[m].olx & MLX5_TXOFF_CONFIG_MULTI)
		DRV_LOG(DEBUG, "\tMULTI (multi segment)");
	if (txoff_func[m].olx & MLX5_TXOFF_CONFIG_TSO)
		DRV_LOG(DEBUG, "\tTSO   (TCP send offload)");
	if (txoff_func[m].olx & MLX5_TXOFF_CONFIG_SWP)
		DRV_LOG(DEBUG, "\tSWP   (software parser)");
	if (txoff_func[m].olx & MLX5_TXOFF_CONFIG_CSUM)
		DRV_LOG(DEBUG, "\tCSUM  (checksum offload)");
	if (txoff_func[m].olx & MLX5_TXOFF_CONFIG_INLINE)
		DRV_LOG(DEBUG, "\tINLIN (inline data)");
	if (txoff_func[m].olx & MLX5_TXOFF_CONFIG_VLAN)
		DRV_LOG(DEBUG, "\tVLANI (VLAN insertion)");
	if (txoff_func[m].olx & MLX5_TXOFF_CONFIG_METADATA)
		DRV_LOG(DEBUG, "\tMETAD (tx Flow metadata)");
	if (txoff_func[m].olx & MLX5_TXOFF_CONFIG_TXPP)
		DRV_LOG(DEBUG, "\tMETAD (tx Scheduling)");
	if (txoff_func[m].olx & MLX5_TXOFF_CONFIG_EMPW) {
		if (txoff_func[m].olx & MLX5_TXOFF_CONFIG_MPW)
			DRV_LOG(DEBUG, "\tMPW   (Legacy MPW)");
		else
			DRV_LOG(DEBUG, "\tEMPW  (Enhanced MPW)");
	}
	return txoff_func[m].func;
}

/**
 * DPDK callback to get the TX queue information.
 *
 * @param dev
 *   Pointer to the device structure.
 *
 * @param tx_queue_id
 *   Tx queue identificator.
 *
 * @param qinfo
 *   Pointer to the TX queue information structure.
 *
 * @return
 *   None.
 */
void
mlx5_txq_info_get(struct rte_eth_dev *dev, uint16_t tx_queue_id,
		  struct rte_eth_txq_info *qinfo)
{
	struct mlx5_priv *priv = dev->data->dev_private;
	struct mlx5_txq_data *txq = (*priv->txqs)[tx_queue_id];
	struct mlx5_txq_ctrl *txq_ctrl =
			container_of(txq, struct mlx5_txq_ctrl, txq);

	if (!txq)
		return;
	qinfo->nb_desc = txq->elts_s;
	qinfo->conf.tx_thresh.pthresh = 0;
	qinfo->conf.tx_thresh.hthresh = 0;
	qinfo->conf.tx_thresh.wthresh = 0;
	qinfo->conf.tx_rs_thresh = 0;
	qinfo->conf.tx_free_thresh = 0;
	qinfo->conf.tx_deferred_start = txq_ctrl ? 0 : 1;
	qinfo->conf.offloads = dev->data->dev_conf.txmode.offloads;
}

/**
 * DPDK callback to get the TX packet burst mode information.
 *
 * @param dev
 *   Pointer to the device structure.
 *
 * @param tx_queue_id
 *   Tx queue identification.
 *
 * @param mode
 *   Pointer to the burts mode information.
 *
 * @return
 *   0 as success, -EINVAL as failure.
 */
int
mlx5_tx_burst_mode_get(struct rte_eth_dev *dev,
		       uint16_t tx_queue_id,
		       struct rte_eth_burst_mode *mode)
{
	eth_tx_burst_t pkt_burst = dev->tx_pkt_burst;
	struct mlx5_priv *priv = dev->data->dev_private;
	struct mlx5_txq_data *txq = (*priv->txqs)[tx_queue_id];
	unsigned int i, olx;

	for (i = 0; i < RTE_DIM(txoff_func); i++) {
		if (pkt_burst == txoff_func[i].func) {
			olx = txoff_func[i].olx;
			snprintf(mode->info, sizeof(mode->info),
				 "%s%s%s%s%s%s%s%s%s%s",
				 (olx & MLX5_TXOFF_CONFIG_EMPW) ?
				 ((olx & MLX5_TXOFF_CONFIG_MPW) ?
				 "Legacy MPW" : "Enhanced MPW") : "No MPW",
				 (olx & MLX5_TXOFF_CONFIG_MULTI) ?
				 " + MULTI" : "",
				 (olx & MLX5_TXOFF_CONFIG_TSO) ?
				 " + TSO" : "",
				 (olx & MLX5_TXOFF_CONFIG_SWP) ?
				 " + SWP" : "",
				 (olx & MLX5_TXOFF_CONFIG_CSUM) ?
				 "  + CSUM" : "",
				 (olx & MLX5_TXOFF_CONFIG_INLINE) ?
				 " + INLINE" : "",
				 (olx & MLX5_TXOFF_CONFIG_VLAN) ?
				 " + VLAN" : "",
				 (olx & MLX5_TXOFF_CONFIG_METADATA) ?
				 " + METADATA" : "",
				 (olx & MLX5_TXOFF_CONFIG_TXPP) ?
				 " + TXPP" : "",
				 (txq && txq->fast_free) ?
				 " + Fast Free" : "");
			return 0;
		}
	}
	return -EINVAL;
}

RTE_EXPORT_EXPERIMENTAL_SYMBOL(rte_pmd_mlx5_txq_lane_status, 25.11)
int
rte_pmd_mlx5_txq_lane_status(uint16_t port_id, uint16_t queue_id,
			     struct rte_pmd_mlx5_txq_lane_status *status,
			     size_t size)
{
	const struct mlx5_txq_data *txq;
	const struct rte_eth_dev *dev;
	const struct mlx5_priv *priv;
	uint16_t used;

	if (status == NULL || size != sizeof(*status))
		return -EINVAL;
	if (!rte_eth_dev_is_valid_port(port_id))
		return -ENODEV;
	if (rte_eth_tx_queue_is_valid(port_id, queue_id))
		return -EINVAL;
	dev = &rte_eth_devices[port_id];
	priv = dev->data->dev_private;
	txq = (*priv->txqs)[queue_id];
	if (txq == NULL)
		return -EINVAL;
	/*
	 * Plain loads: wqe_ci, wqe_pi, elts_head/tail and the slot counters
	 * are written only by this queue's own Tx lcore, which is the caller.
	 */
	used = (uint16_t)(txq->wqe_ci - txq->wqe_pi);
	status->wqe_ci = txq->wqe_ci;
	status->wqe_pi = txq->wqe_pi;
	status->wqe_free = used <= txq->wqe_s ? (uint16_t)(txq->wqe_s - used) : 0;
	status->wqe_s = txq->wqe_s;
	status->elts_free = (uint16_t)(txq->elts_s -
			    (uint16_t)(txq->elts_head - txq->elts_tail));
	status->log_group_size = txq->mu_log_grp;
	status->slot_wqebbs = MLX5_MU_WQE_SIZE;
	status->slot_max_pkts = MLX5_MU_EMPW_PKTS;
	status->slots = txq->mu_slot_count;
	status->slot_pkts = txq->mu_slot_pkts_sum;
	status->slots_full = txq->mu_slot_full;
	return 0;
}

RTE_EXPORT_EXPERIMENTAL_SYMBOL(rte_pmd_mlx5_txq_mu_group, 25.11)
int
rte_pmd_mlx5_txq_mu_group(uint16_t port_id, uint16_t queue_id,
			  struct rte_pmd_mlx5_txq_mu_group *g, size_t size)
{
	const struct mlx5_txq_data *txq;
	const struct rte_eth_dev *dev;
	const struct mlx5_priv *priv;

	if (g == NULL || size != sizeof(*g))
		return -EINVAL;
	if (!rte_eth_dev_is_valid_port(port_id))
		return -ENODEV;
	if (rte_eth_tx_queue_is_valid(port_id, queue_id))
		return -EINVAL;
	dev = &rte_eth_devices[port_id];
	priv = dev->data->dev_private;
	txq = (*priv->txqs)[queue_id];
	if (txq == NULL)
		return -EINVAL;
	memset(g, 0, sizeof(*g));
	g->nb_groups = priv->mu_groups_n;
	g->sqn = txq->qp_num_8s >> 8;
	if (txq->mu_grp != NULL) {
		g->group = txq->mu_grp->idx;
		g->lane = txq->idx - txq->mu_grp->master_txq;
		g->group_size = txq->mu_grp->group_size;
		g->master_sqn = txq->mu_grp->master_sqn;
	} else if (txq->sw_sq != NULL) {
		/* A software-shared SQ: one SQN for the whole group. */
		g->nb_groups = priv->sw_sqs_n;
		g->group = txq->sw_sq->idx;
		g->lane = txq->idx - txq->sw_sq->master_txq;
		g->group_size = txq->sw_sq->group_size;
		g->master_sqn = txq->sw_sq->sqn;
	}
	return 0;
}

RTE_EXPORT_EXPERIMENTAL_SYMBOL(rte_pmd_mlx5_tx_skip, 25.11)
int
rte_pmd_mlx5_tx_skip(uint16_t port_id, uint16_t queue_id, uint16_t n)
{
	struct mlx5_txq_local loc;
	struct mlx5_txq_data *txq;
	struct rte_eth_dev *dev;
	struct mlx5_priv *priv;
	uint16_t done = 0;

	if (!rte_eth_dev_is_valid_port(port_id))
		return -ENODEV;
	if (rte_eth_tx_queue_is_valid(port_id, queue_id))
		return -EINVAL;
	dev = &rte_eth_devices[port_id];
	priv = dev->data->dev_private;
	txq = (*priv->txqs)[queue_id];
	if (txq == NULL)
		return -EINVAL;
	/* A slot per packet, on a ring shared by lanes. */
	if (!txq->mu_log_grp || MLX5_MU_EMPW_PKTS != 1)
		return -ENOTSUP;
	if (n == 0)
		return 0;
	memset(&loc, 0, sizeof(loc));
	if (txq->sw_sq != NULL) {
		/*
		 * Software-shared SQ: claim the lane's next n slots (with stride
		 * placement its own positions k*N + lane) and publish them with
		 * nothing posted: mlx5_tx_sw_publish() pads them with NOPs (one
		 * of every comp_n-th requesting its completion), records the
		 * claim with no mbufs, marks it done and tries the doorbell.
		 */
		while (done < n) {
			if (!mlx5_tx_sw_claim(txq, &loc, n - done))
				break;
			done += txq->sw_claim_n;
			mlx5_tx_sw_publish(txq, &loc, 0);
		}
		txq->mu_skip_slots += done;
		return done;
	}
	/*
	 * mu_sq: a NOP title WQE per slot, closed as a sent slot is
	 * (mlx5_tx_mu_slot_done: pad, completion request on the lane's
	 * comp_n-th slot with no new mbuf, doorbell batching), then the
	 * burst's doorbell. Completions are left to the next burst.
	 */
	{
		uint16_t wqe_pi = __atomic_load_n(&txq->wqe_pi, __ATOMIC_ACQUIRE);
		uint16_t used = (uint16_t)(txq->wqe_ci - wqe_pi);

		loc.wqe_free = likely(used <= txq->wqe_s) ? (uint16_t)(txq->wqe_s - used) : 0;
	}
	while (done < n && mlx5_tx_mu_slot_avail(txq, &loc)) {
		mlx5_tx_mu_nop(txq, txq->wqe_ci);
		loc.wqe_last = txq->wqes + (txq->wqe_ci & txq->wqe_m);
		mlx5_tx_mu_slot_done(txq, &loc, 1, MLX5_OPCODE_NOP, 0, 0);
		done++;
	}
	txq->mu_skip_slots += done;
	if (done && !txq->mu_db_n) {
		txq->uar_doorbell = mlx5_tx_mu_db_value(txq, MLX5_OPCODE_NOP);
		mlx5_doorbell_ring(&txq->sh->tx_uar.bf_db, txq->uar_doorbell,
				   txq->wqe_ci, txq->qp_db, !txq->db_nc);
		if (unlikely(txq->mu_db_lanes))
			mlx5_tx_mu_ring_siblings(txq, !txq->db_nc);
	}
	return done;
}

RTE_EXPORT_EXPERIMENTAL_SYMBOL(rte_pmd_mlx5_txq_sw_sq_stats, 25.11)
int
rte_pmd_mlx5_txq_sw_sq_stats(uint16_t port_id, uint16_t queue_id,
			     struct rte_pmd_mlx5_txq_sw_sq_stats *stats, size_t size)
{
	const struct mlx5_txq_data *txq;
	const struct rte_eth_dev *dev;
	const struct mlx5_priv *priv;
	const struct mlx5_sw_sq *sq;

	if (stats == NULL || size != sizeof(*stats))
		return -EINVAL;
	if (!rte_eth_dev_is_valid_port(port_id))
		return -ENODEV;
	if (rte_eth_tx_queue_is_valid(port_id, queue_id))
		return -EINVAL;
	dev = &rte_eth_devices[port_id];
	priv = dev->data->dev_private;
	txq = (*priv->txqs)[queue_id];
	if (txq == NULL)
		return -EINVAL;
	memset(stats, 0, sizeof(*stats));
	sq = txq->sw_sq;
	if (sq == NULL)
		return 0;
	stats->claims = txq->sw_claims;
	stats->claims_short = txq->sw_claims_short;
	stats->refused = txq->sw_refused;
	stats->nop_slots = txq->sw_nops;
	stats->db_rings = txq->sw_db_rings;
	stats->db_busy = txq->sw_db_busy;
	stats->comp_calls = txq->sw_comp_calls;
	stats->comp_busy = txq->sw_comp_busy;
	stats->freed_slots = txq->sw_freed_slots;
	stats->tail = __atomic_load_n(&sq->tail, __ATOMIC_RELAXED);
	stats->head = __atomic_load_n(&sq->head, __ATOMIC_RELAXED);
	stats->comp_head = __atomic_load_n(&sq->comp_head, __ATOMIC_RELAXED);
	stats->foreign_cqes = __atomic_load_n(&sq->foreign, __ATOMIC_RELAXED);
	stats->slots = sq->slots;
	stats->max_inflight = sq->max_inflight;
	stats->group_size = sq->group_size;
	stats->comp_n = sq->comp_n;
	stats->error = sq->error;
	stats->stride = sq->stride;
	return 0;
}

RTE_EXPORT_EXPERIMENTAL_SYMBOL(rte_pmd_mlx5_txq_cq_status, 25.11)
int
rte_pmd_mlx5_txq_cq_status(uint16_t port_id, uint16_t queue_id,
			   struct rte_pmd_mlx5_txq_cq_status *status,
			   size_t size)
{
	const struct mlx5_txq_data *txq;
	const struct rte_eth_dev *dev;
	const struct mlx5_priv *priv;
	uint16_t gsh, share, used, lo, hi;

	if (status == NULL || size != sizeof(*status))
		return -EINVAL;
	if (!rte_eth_dev_is_valid_port(port_id))
		return -ENODEV;
	if (rte_eth_tx_queue_is_valid(port_id, queue_id))
		return -EINVAL;
	dev = &rte_eth_devices[port_id];
	priv = dev->data->dev_private;
	txq = (*priv->txqs)[queue_id];
	if (txq == NULL)
		return -EINVAL;
	/*
	 * Plain loads: cq_ci and cq_pi are written only by this queue's own Tx
	 * lcore, which is the caller. Its outstanding requests are at CQ
	 * indices cq_ci, cq_ci + step, ..., cq_pi - step (see
	 * mlx5_tx_handle_completion).
	 */
	gsh = txq->mu_log_stride;
	share = txq->cqe_s >> gsh;
	used = (uint16_t)(txq->cq_pi - txq->cq_ci) >> gsh;
	/*
	 * One SQ completes in order, so the requests hardware has completed
	 * are the oldest ones: binary search for the first one not done.
	 */
	lo = 0;
	hi = txq->cqes != NULL ? used : 0;
	while (lo < hi) {
		uint16_t mid = lo + (hi - lo) / 2;
		uint16_t n = (uint16_t)(txq->cq_ci + (mid << gsh));

		if (check_cqe(&txq->cqes[n & txq->cqe_m], txq->cqe_s, n) ==
		    MLX5_CQE_STATUS_HW_OWN)
			hi = mid;
		else
			lo = mid + 1;
	}
	status->cq_ci = txq->cq_ci;
	status->cq_pi = txq->cq_pi;
	status->cq_step = 1U << gsh;
	status->cqe_s = txq->cqe_s;
	status->cq_used = used;
	status->cq_free = used <= share ? (uint16_t)(share - used) : 0;
	status->cq_done = lo;
	status->reserved = 0;
	return 0;
}

RTE_EXPORT_EXPERIMENTAL_SYMBOL(rte_pmd_mlx5_txq_burst_stats, 25.11)
int
rte_pmd_mlx5_txq_burst_stats(uint16_t port_id, uint16_t queue_id,
			     struct rte_pmd_mlx5_txq_burst_stats *stats,
			     size_t size)
{
	const struct mlx5_txq_data *txq;
	const struct rte_eth_dev *dev;
	const struct mlx5_priv *priv;

	if (stats == NULL || size != sizeof(*stats))
		return -EINVAL;
	if (!rte_eth_dev_is_valid_port(port_id))
		return -ENODEV;
	if (rte_eth_tx_queue_is_valid(port_id, queue_id))
		return -EINVAL;
	dev = &rte_eth_devices[port_id];
	priv = dev->data->dev_private;
	txq = (*priv->txqs)[queue_id];
	if (txq == NULL)
		return -EINVAL;
	memset(stats, 0, sizeof(*stats));
#if MLX5_MU_LANE_TELEMETRY
	/* The lane's own record (struct mlx5_txq_lane_tel), as the
	 * /mlx5/txq/lane_wq telemetry reads it. */
	stats->calls = __atomic_load_n(&txq->lane_tel.calls, __ATOMIC_RELAXED);
	stats->passes = __atomic_load_n(&txq->lane_tel.passes, __ATOMIC_RELAXED);
	stats->doorbells = __atomic_load_n(&txq->lane_tel.doorbells,
					   __ATOMIC_RELAXED);
#endif
	return 0;
}

/**
 * Dump SQ/CQ Context to a file.
 *
 * @param[in] port_id
 *   Port ID
 * @param[in] queue_id
 *   Queue ID
 * @param[in] filename
 *   Name of file to dump the Tx Queue Context
 *
 * @return
 *   0 for success, non-zero value depending on failure.
 *
 */
RTE_EXPORT_EXPERIMENTAL_SYMBOL(rte_pmd_mlx5_txq_dump_contexts, 24.07)
int rte_pmd_mlx5_txq_dump_contexts(uint16_t port_id, uint16_t queue_id, const char *filename)
{
	struct rte_eth_dev *dev;
	struct mlx5_priv *priv;
	struct mlx5_txq_data *txq_data;
	struct mlx5_txq_ctrl *txq_ctrl;
	struct mlx5_txq_obj *txq_obj;
	struct mlx5_devx_sq *sq;
	struct mlx5_devx_cq *cq;
	struct mlx5_devx_obj *sq_devx_obj;
	struct mlx5_devx_obj *cq_devx_obj;

	uint32_t sq_out[MLX5_ST_SZ_DW(query_sq_out)] = {0};
	uint32_t cq_out[MLX5_ST_SZ_DW(query_cq_out)] = {0};

	int ret;
	FILE *fd;
	MKSTR(path, "./%s", filename);

	if (!rte_eth_dev_is_valid_port(port_id))
		return -ENODEV;

	if (rte_eth_tx_queue_is_valid(port_id, queue_id))
		return -EINVAL;

	fd = fopen(path, "w");
	if (!fd) {
		rte_errno = errno;
		return -EIO;
	}

	dev = &rte_eth_devices[port_id];
	priv = dev->data->dev_private;
	txq_data = (*priv->txqs)[queue_id];
	txq_ctrl = container_of(txq_data, struct mlx5_txq_ctrl, txq);
	txq_obj = txq_ctrl->obj;
	sq = &txq_obj->sq_obj;
	cq = &txq_obj->cq_obj;
	sq_devx_obj = sq->sq;
	cq_devx_obj = cq->cq;

	do {
		ret = mlx5_devx_cmd_query_sq(sq_devx_obj, sq_out, sizeof(sq_out));
		if (ret)
			break;

		/* Dump sq query output to file */
		MKSTR(sq_headline, "SQ DevX ID = %u Port = %u Queue index = %u ",
					sq_devx_obj->id, port_id, queue_id);
		mlx5_dump_to_file(fd, NULL, sq_headline, 0);
		mlx5_dump_to_file(fd, "Query SQ Dump:",
					(const void *)((uintptr_t)sq_out),
					sizeof(sq_out));

		ret = mlx5_devx_cmd_query_cq(cq_devx_obj, cq_out, sizeof(cq_out));
		if (ret)
			break;

		/* Dump cq query output to file */
		MKSTR(cq_headline, "CQ DevX ID = %u Port = %u Queue index = %u ",
						cq_devx_obj->id, port_id, queue_id);
		mlx5_dump_to_file(fd, NULL, cq_headline, 0);
		mlx5_dump_to_file(fd, "Query CQ Dump:",
					(const void *)((uintptr_t)cq_out),
					sizeof(cq_out));
	} while (false);

	fclose(fd);
	return ret;
}

