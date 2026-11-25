# SW-SQ lock stress, round 2: built, never run

State on 2026-11-24. The design is in [docs/lock-stress-design.md](../../lock-stress-design.md); the first round is
findings 45 and 46 of [docs/musq-investigation.md](../../musq-investigation.md). **No run of this round has happened,
so this directory holds no data.** Finding 48 is reserved for it. The work is now items M3 (must), S3 (should) and X2
(optional) of [docs/action-items.md](../../action-items.md).

## What is here

| Path | Content |
|---|---|
| `harness/model/swsq_model.cpp`, `README.md` | A model of the shared SQ with the four lock variants, with the PMD mocked; all variants pass. |
| `harness/pmd/lock-variants.patch` | The PMD change against the finding-46 state: `MLX5_SW_SQ_LOCK` 0-3, the lock statistics (`MLX5_SW_SQ_LOCK_STATS`) and the stall knob (`MLX5_SW_SQ_TEST_STALL`). |

## What is built elsewhere

- **PMD source:** the private copy `/homes/ofekdg/dpdk-eval/src-lock` (finding-46 state plus the patch). It is the
  only copy and is not in git (action item U2).
- **PMD installs** in `/homes/ofekdg/dpdk-eval/`, all 1-packet slots, built 2026-11-21:

  | Install | Lock | Extra | For |
  |---|---|---|---|
  | `prom-o3lk0-ppw1` | TTAS with the re-check | | the control, equal to finding 46's PMD |
  | `prom-o3lk1-ppw1` | waiter flag | | best lock (S3) |
  | `prom-o3lk2-ppw1` | ticket | | best lock (S3) |
  | `prom-o3lk3-ppw1` | lock-free doorbell | | best lock (S3) |
  | `prom-o3lk0s-ppw1` | TTAS | hold and wait histograms | where the lock's time goes (M3) |
  | `prom-o3lk0t-ppw1` | TTAS | stall knob (`sw_sq_test_stall_*` devargs) | a stalled holder (M3) |

- **Requester:** `--tx-on-off <on_us>/<off_us>` (synchronised bursts, soak with stops) is in the app's source.

## What a first run still needs

1. The app directories `build[-nodoca]-ppw1-o3lk*` are older than the app's source: rebuild them.
2. Statistics builds of variants 1-3 and a stall build of variant 3 do not exist.
3. The campaign script (`lockstress2.py`) and the run cards are not written.
4. The lock-free variant can send doorbell writes out of order. The firmware's reaction is unknown, so its first
   smoke runs with a firmware reset at hand.
5. Facts for the run cards: lanes on NUMA node 1 must avoid the CPUs that take the NIC's interrupts; 1x16 needs
   `--txd 2048` a lane; `mu_sq_comp_n` 1 needs a ring of at most 16384 slots.
6. The build freeze (action item B9) decides which source state the variants are rebuilt from.
