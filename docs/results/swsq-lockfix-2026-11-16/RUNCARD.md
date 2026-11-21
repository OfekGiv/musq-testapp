# Run card: SW-SQ lock stress, rerun with the missed-doorbell fix (2026-11-16)

The user's request (2026-11-16, about 01:30): "Apply the fix and rerun the test. Dont ask my permission to run the
test. I am going to sleep." So this card is recorded, not confirmed: the run started right after the smoke passed.

**What changed (the only difference from `../swsq-lock-2026-11-16`):** the prom-dpdk mlx5 PMD, `pmd/fix.patch`,
built as `MUSQ_BUILD=o3` ppw1 (`/homes/ofekdg/dpdk-eval/prom-o3-ppw1`, via `scripts/build_prom_o3.sh o3-ppw1`).
- **The re-check:** after releasing `sq->lock` (after a doorbell or a completion pass), the holder reads the bitmap at
  `head` again. If that slot is done but not announced, it takes the lock again and rings. The rounds per call are
  bounded by `MLX5_SW_SQ_DB_ROUNDS` = 64, and each round happens only when new work waits at `head`.
- **The ordering:** publishing (bitmap OR, then the lock test) and releasing (unlock, then the bitmap test) are
  seq_cst. On x86 only the unlock changes, from `mov` to `xchg`. A queue that found the lock held is therefore always
  seen by the holder's re-check.
- **The old build:** `-DMLX5_SW_SQ_DB_RECHECK=0` builds the PMD as before. The previous library is saved as
  `/homes/ofekdg/dpdk-eval/backup-before-db-recheck-2026-11-16/librte_net_mlx5.so.26.0`.
- **Counters:** the public sw-sq stats struct is unchanged; the app checks its size. Rings made by the re-check are
  logged per queue at queue release: "sw-sq: N doorbell rings by the re-check".
- **Not rebuilt:** the other PMD installs (install-o2-nometa[-ppw1], prom-o3, prom-o3nt*) still have the old code.

**Cases, traffic, blocks, verdict:** exactly as `../swsq-lock-2026-11-16/README.md`: pick, smoke, L1-L5, the same
harness (`harness/lockstress.py`, copied). Deviations from that campaign:
1. **L4 rates** are pinned to the previous campaign's (29 / 29 / 35 / 29 Mpps) rather than 70 % of the new maxima,
   for a like-for-like A/B.
2. **The smoke** also requires the fixed PMD's release log line in every sw-sq DUT log.
3. **Recorded per run:** `db_rechecks` (rings by the re-check, summed over queues).

**Stop rules while the user sleeps:**
- **A smoke failure or a crash:** debug the fix (allowed: PMD), document it, rerun.
- **A host problem or firmware error that the gated reset cannot fix:** stop and leave the hosts idle.
- **Anything else outside the spec:** note it here and in the README.
