# The SW-SQ missed-doorbell fix, measured (2026-11-16)

The user's request after finding 45: "Apply the fix and rerun the test. Dont ask my permission to run the test." The
fix went into the prom-dpdk PMD. The same lock-stress test as `../swsq-lock-2026-11-16` then ran against it, from
01:41 to 02:58. The run card is `RUNCARD.md`, recorded but not confirmed (the user was asleep). Comparison workbook:
`../swsq-lock-before-after-2026-11-16.xlsx`; this campaign's own workbook: `../swsq-lockfix-2026-11-16.xlsx`. Finding
46 in `docs/musq-investigation.md`.

![before and after](compare.png)

## The fix (`pmd/fix.patch`)

**The problem (finding 45).** One try-lock word per shared SQ is taken by every send pass twice: once by the
completion poll and once by the doorbell. A queue that publishes its slots while the lock is held leaves the
doorbell to the holder. But a completion holder never rings, and a doorbell holder may already have read the bitmap
word. Nothing re-checks after the unlock, so once traffic stops those slots are never announced: the packets are
stranded.

**The change** (prom-dpdk `drivers/net/mlx5`, uncommitted tree):
- **Re-check on unlock.** `mlx5_tx_sw_doorbell_try()` (mlx5_tx.h): after each unlock the holder reads the bitmap bit
  at `head` (`mlx5_tx_sw_head_pending()`). If that slot is done but unannounced, it takes the lock again and rings.
  It goes round again while new work waits at `head`, at most `MLX5_SW_SQ_DB_ROUNDS` = 64 rounds per call.
- **The completion pass too.** `mlx5_tx_sw_handle_completion()` (mlx5_tx.c) does the same re-check after its unlock.
- **Ordering.** Publishing (bitmap OR, then the lock test) and releasing (unlock, then the bitmap test) are
  `seq_cst`, so either the holder sees the loser's bit or the loser sees the lock free. On x86 only the unlock
  instruction changes, from `mov` to `xchg`.
- **Side effect.** A run of done slots longer than the doorbell's 16-word walk no longer waits for the next publish
  either.
- **Switch.** `-DMLX5_SW_SQ_DB_RECHECK=0` builds the old code. The public stats struct is unchanged; the app checks
  its size.
- **Diagnostics.** Rings made by the re-check are counted per queue and logged at port stop (`mlx5_txq_stop`,
  NOTICE): "sw-sq: N doorbell rings by the re-check after an unlock".
- **Installed:** `MUSQ_BUILD=o3` ppw1 only (`/homes/ofekdg/dpdk-eval/prom-o3-ppw1`, via `scripts/build_prom_o3.sh
  o3-ppw1`). The old library is in `/homes/ofekdg/dpdk-eval/backup-before-db-recheck-2026-11-16/`. The other installs
  (install-o2-nometa[-ppw1], prom-o3, prom-o3nt*) still run the old code.

## Method

- **The test:** identical to `../swsq-lock-2026-11-16` (harness copied): 8 DUT lcores, 4x2, 2x4 and 1x8 layouts,
  stride and claims, mu_sq at the same layout as the lock-free control, and blocks L1-L5. 289 runs.
- **L4 rates:** pinned to the first campaign's (29 / 29 / 35 / 29 Mpps), so stranding is compared at equal load.
- **Busy fraction:** `db_busy / claims`. A queue's first doorbell attempts are its claims, one per publish; the old
  formula gives exactly this without the fix. `db_rings` now also counts the re-check's rings.
- **Firmware:** one gated reset at 02:13 (SQN guard at 0x7d81).
- **Three smoke stops before the run, all in the harness's own checks, no traffic affected:**
  1. The release-log line was INFO-level, and net.mlx5 logs from NOTICE up, so it was raised to NOTICE.
  2. `mlx5_txq_stop()` clears `txq->sw_sq` before releasing the queue, so the log moved there.
  3. The smoke's counter check `claims ≥ rings + busy` no longer holds by design. The new check is `claims +
     rechecks ≥ rings + busy`, and the first smoke's 1x8c run met it with 18,532 to spare.
  - Their rows are kept in `runs-aborted-*.csv`; `lockstress.log` has the notes.

## Results (before → with the fix)

**Missed doorbells are gone.** L4 used 20 runs of 1 s + 3 s each, a fresh DUT per run, at the same rates as before:

| Case | Clean runs stranding before | P before (95 %) | With the fix | P with the fix (95 %) | Re-check rings per run |
|---|---|---|---|---|---|
| swsq1x8s immediate, bursts of 8 | 10 of 20 (1-14 packets) | 0.50 (0.30-0.70) | **0 of 20** | 0 (0-0.16) | 850 K |
| swsq1x8c immediate, bursts of 8 | 9 of 20 (1-10 packets) | 0.45 (0.26-0.66) | **0 of 19** | 0 (0-0.17) | 879 K |
| swsq1x8s accumulate | 0 of 20 | 0 | 0 of 20 | 0 | 170 K |
| swsq4x2s accumulate | 0 of 20 | 0 | 0 of 20 | 0 | 82 K |

- **Across each whole campaign** (clean runs that stranded):
  - immediate stride: 17 of 53 before, 0 of 57 after;
  - immediate claims: 9 of 20 before, 0 of 19 after;
  - accumulate claims: 2 of 11 before, 0 of 11 after;
  - accumulate stride: 0 of 71 and 0 of 70;
  - mu_sq: 0 of 40 and 0 of 39.
- **The excluded run.** One claims L4 run lost 1,152 packets at RX in its steady windows (cores at 84 % at 29 Mpps in
  immediate mode), so it is not clean. It stranded 0 all the same.
- **How often the window is hit.** The re-check rang 3 K to 4 M times per run. The race the fix closes is common;
  before, it only mattered when traffic stopped.

**Throughput: unchanged within one search step.**

| Case | Max before | Max after | Busiest core before → after |
|---|---|---|---|
| swsq4x2s acc | ≥ 50.5 (generator) | ≥ 50.5 | 50 → 52 % |
| swsq2x4s acc | 74.5 | 73.5 | 64 → 68 % |
| swsq1x8s acc | 41.5 | 41.5 | 56 → 57 % |
| swsq1x8c acc | 41 | 40.5 | 55 → 56 % |
| swsq1x8s imm, bursts of 8 / 64 | 41.5 / 41.5 | 41 / 41.5 | 83 → 87 % / 77 → 81 % |
| swsq1x8s imm64, `comp_n` 16 / 1024 | 41 / 41.5 | 41 / 41 | 73 → 78 % / 77 → 81 % |
| musq4x2 / 2x4 / 1x8 (control) | ≥ 49.5 / 73 / 34 | ≥ 49.5 / 73 / 34 | unchanged |

**The cost is CPU, and only in immediate mode.** L2 at 1x8, busiest lane, fixed rates:

| Offered | swsq1x8s immediate: cycles/pkt, CPU | swsq1x8s accumulate | musq1x8 immediate (control) |
|---|---|---|---|
| 4 Mpps | 1,213 → 1,854 (+53 %), 25 → 39 % | 557 → 573, 12 → 12 % | 646 → 666 |
| 8 Mpps | 1,542 → 1,772 (+15 %), 64 → 74 % | 582 → 597, 24 → 25 % | 628 → 627 |
| 16 Mpps | 963 → 1,027 (+7 %), 80 → 86 % | 488 → 500, 41 → 42 % | 542 → 533 |
| 24 Mpps | 664 → 711 (+7 %), 83 → 89 % | 406 → 410, 51 → 51 % | 414 → 407 |

- **Why immediate mode pays.** About 85 % of lock attempts fail there, so almost every unlock finds new slots at
  `head` and goes round again: another lock exchange, a bitmap walk and an MMIO doorbell. That is 0.2-0.5 M extra
  rings a second on the group.
- **Accumulate mode** (0.07 lock attempts per packet) pays 0-3 %.
- **mu_sq** doesn't use this code and is unchanged.

**Latency: unchanged** (L5, immediate mode, worse of 2 runs). swsq1x8s p50 / p99.9 / max at 8 Mpps: 8 / 11 / 19 µs
before, 8 / 11 / 20 µs after. swsq4x2s still shows its 22-29 µs maximum, with the fix too, so that maximum isn't the
missed doorbell. One mu_sq run at 0.5 Mpps had a single 397 µs sample (p99.99 = 7 µs); mu_sq's code is untouched.

## Conclusion

- **The fix removes the stranding.** With it, 0 of 157 clean SW-SQ runs stranded a packet. Before, 28 of 155 did, and
  half the runs in the most stressed case.
- **It costs no throughput:** every maximum is within one search step.
- **It costs CPU only where the lock is hottest.** In immediate mode with 8 queues per lock the cores run 5-14 points
  busier. Cheaper variants are possible but not tried:
  - a flag set only by losers, so the holder re-checks only when a doorbell was actually skipped;
  - letting the re-check announce without ringing when a doorbell rung less than a few hundred ns earlier will
    already cover the slots.
- Accumulate mode, the app's default, pays almost nothing.

## Files

- `pmd/fix.patch`: the change. `pmd/orig/` holds the two files before it.
- `RUNCARD.md`.
- `harness/lockstress.py`: copied from the first campaign, with the L4 rates pinned, `db_rechecks`, and the smoke and
  counter-check changes.
- `harness/build_xlsx.py` and `harness/compare.py`: the comparison workbook and `compare.png`.
- `runs.csv`, `points.csv`, `raw/`, `lockstress.log`, `all.out`, `fw-resets.log`, `runs-aborted-*.csv`.
- `plot.png` and `plot-detail.png`: the same charts as the first campaign, with the fix.
