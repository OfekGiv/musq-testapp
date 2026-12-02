# SW-SQ lock stress, round 2: design (work-plan item 2)

Started 2026-11-21. Rows 2.0-2.9 of [work-plan-2026-11.md](work-plan-2026-11.md). Findings 45 and 46 are the
baseline (one TTAS try-lock per shared SQ; the holder re-checks the bitmap after unlocking). Nothing here has run on
the NIC yet. State on 2026-11-24: still nothing run; what is built and what a first run needs is in
[results/lock-stress-2026-11-21/README.md](results/lock-stress-2026-11-21/README.md), the remaining work in
[action-items.md](action-items.md) (M3, S3, X2).

State on 2026-12-02: the whole PMD change (variants 0-3, the statistics, the stall knob) is carried over to the
tree of record, `/homes/ofekdg/dpdk-eval/src-elastic` (the `o3sn` source: recovery in the PMD), where it builds as
`scripts/build_prom_o3.sh o3snlk<L>[s][t]-ppw1` (`MUSQ_BUILD=o3snlk<L>[s][t]`). With the default (variant 0) the
burst, completion and skip code of `o3sn` is the same object code as before. The `o3lk*` builds from `src-lock`
below predate the recovery in the PMD and cannot run today's ring cases. Variant 2 (the waiting ticket lock) is the
first that was measured, against variant 0: [results/swsq-wait-2026-12-02](results/swsq-wait-2026-12-02/README.md),
finding 76.

- **Variant 2 changed on the way.** As §3 describes it, its completion pass only tries the ticket lock. A ticket
  lock is free only while nobody holds it or waits for it, so at 8 queues in immediate mode completions starved
  (one pass per 256 send passes, claims refused, the run failed). Since 2026-12-02 a pass that found the lock taken
  is made by the same queue under its next doorbell turn, before the unlock (`MLX5_SW_SQ_COMP_OWED`, default 1,
  variant 2 only; `mlx5_tx_sw_complete_locked` in `mlx5_tx.c`). The start line names the lock `ticket (waiting),
  the holder completes`; `-DCOMP_OWED=0` in the model gives the rule as first written.
- **Result (finding 76):** the same maxima as variant 0 at 2, 4 and 8 queues, the same latency and CPU in
  accumulate mode; +4 % CPU a packet at 4 queues and +11 % at 8 at the ring's limit; in immediate mode with 4 or 8
  queues every core is 97-100 % busy at any load and the RTT at 8 queues is 3 us higher.
- Variants 1 and 3 have still not run on the NIC.

## 1. What was chosen (M2, 2026-11-21)

Every candidate stays:

| Row | Question | Needs |
|---|---|---|
| 2.1 | Where the lock's time goes: hold time, ticket wait, publish-to-doorbell delay | PMD build `o3lk<L>s` |
| 2.2 | Cost of a holder that stops inside the critical section, against a lane that stops outside it | PMD build `o3lk<L>t` + item 1's `--test-stall-us` |
| 2.3 | Cross-socket cost: a 1x8 group with half its lanes on node 1 | harness only |
| 2.4 | 16 queues per lock (1x16), all on node 0 | harness only |
| 2.5 | Bursts of 1-4 in immediate mode; on/off bursts that reach every lane at once | harness + requester on/off option |
| 2.6 | How much of finding 45's CPU cost is the lock design | PMD builds `o3lk0..3` |
| 2.7 | Stranding over hundreds of stops (soak) | requester on/off option |
| 2.8 | Does the completion side ever contend (`mu_sq_comp_n` 1-4, small `--txd`) | harness only |

Dropped from 2.2: host interference (an IRQ or a CPU hog on a lane core). It is an uncontrolled version of the same
stall.

## 2. Isolation from item 1

Item 1 (drop recovery) runs on the same hosts and may rebuild the shared PMD. The lock work never touches what item 1
loads:
- **Source:** a private copy of `/homes/ofekdg/prom-dpdk` at `/homes/ofekdg/dpdk-eval/src-lock`. It was taken
  2026-11-21 from the finding-46 state (sources unchanged since 2026-11-16), without `.git` or any build or install
  dirs. `src-lock-base/` holds the untouched `drivers/net/mlx5` and `doca_pipelines_sdk/src` for `diff -ru`.
- **Builds:** `scripts/build_prom_o3.sh o3lk<L>[s][t][-ppw1]` builds from the copy (`LOCK_SRC`) into
  `$EVAL_DIR/{build-prom,prom}-o3lk...` and the app dirs `build[-nodoca][-ppw1]-o3lk...`. The app also takes the
  DOCA SDK from the copy (`-Ddoca_sdk_root`). Run with `MUSQ_BUILD=o3lk<L>[s][t]`.
- **Control:** `o3lk0-ppw1` is today's code. Its 46 TX burst, completion and skip functions are byte-identical
  (objdump) to those of `prom-o3-ppw1`, the PMD of finding 46.

| Build | `MLX5_SW_SQ_LOCK` | Extra | Use |
|---|---|---|---|
| `o3lk0-ppw1` | 0 TTAS + re-check | | control (= finding 46) |
| `o3lk1-ppw1` | 1 waiter flag | | 2.6 |
| `o3lk2-ppw1` | 2 ticket, waiting | | 2.6 |
| `o3lk3-ppw1` | 3 lock-free doorbell | | 2.6 |
| `o3lk<L>s-ppw1` | any | `MLX5_SW_SQ_LOCK_STATS` | 2.1, 3.6 (not for maxima) |
| `o3lk<L>t-ppw1` | any | `MLX5_SW_SQ_TEST_STALL` | 2.2 |

## 3. The lock variants (2.6)

The PMD's shared state per SQ is unchanged: `tail` (claims), `head` (announced), the lock word, `comp_head`, and a
bitmap of done slots. `MLX5_SW_SQ_LOCK` only changes how the doorbell is serialised. All four variants are in
`drivers/net/mlx5/mlx5_tx.h` (doorbell, publish) and `mlx5_tx.c` (completion pass).

| | Doorbell | A queue that finds it busy | After unlock | Completion pass |
|---|---|---|---|---|
| 0 TTAS + re-check | try-lock | leaves its slots to the holder | holder re-reads the bitmap at `head`; goes round while done slots wait | try-lock, then the re-check |
| 1 waiter flag | try-lock | sets `db_wanted` (on the lock's line), tests the lock again, walks itself if free | holder goes round only if the flag is set | try-lock, then the flag test |
| 2 ticket (waiting) | `fetch_add` ticket, waits its turn | waits, then walks its own slots | nothing to re-check | ticket try-lock |
| 3 lock-free | CAS `head` over the done run, CAS-max on the doorbell record | a failed CAS means progress elsewhere: scan again | none | try-lock (its only user) |

Why each is correct:
- **0 and 1** are Dekker pairs: publish (OR) then lock test on one side, unlock then bitmap/flag test on the other,
  all seq_cst. In 1 the holder clears the flag with an xchg before walking, so its walk sees the slots of the queue
  whose flag it took.
- **2:** every publisher walks under the lock after its own publish, so the last walker sees every earlier slot. The
  walk repeats while it stops at its 16-word bound.
- **3:** two problems are specific to lock-free:
  - **Clearing bits is unsafe without a lock.** A queue that has CASed `head` but not yet cleared its bits can be
    overtaken: another queue rings past its run, the NIC completes it, the slots are claimed for the next lap, and
    the late clear wipes a new lap's done bit. The ring would then stop for good. So the bitmap is never cleared: a
    slot is done when its bit equals its lap's parity (1 on even laps, 0 on odd; the bitmap starts zeroed). Publish
    is an OR on even laps and an AND-NOT on odd ones, still one atomic per word.
  - **The doorbell record must not go backwards.** A 64-bit `db_end` (the furthest run end rung so far, on
    `head`'s line) is raised by CAS-max first; a queue whose run ends at or below it rings nothing. This also covers
    a queue that stopped between its CAS and its ring for longer than the ring's 2^15 WQEBBs, where a plain 16-bit
    compare would wrap and pull the record back. Then the record's 16-bit PI is raised by CAS-max, and a queue skips
    its UAR write when the record has moved past its run by then. **Residual risk:** the UAR writes of two queues can still
    reach the NIC in the other order (a lower PI after a higher one). How the ConnectX FW treats that is unknown, so
    variant 3 needs a careful smoke with a firmware reset at hand (`devlink dev reload ... fw_activate`).

Counters keep their names. Their meaning per variant:
- `db_busy` = try-lock losses (0, 1), waits (2), CAS failures (3).
- `db_rechecks` = rings by a re-check round (0, 1).
- New at port stop: `sw-sq lock ...: N waiter flags set` (1) or `rings left to a queue that rang further` (3).

### Model test

A user-space model ([swsq_model.cpp](results/lock-stress-2026-11-21/harness/model/swsq_model.cpp); the PMD diff
against the copy's base is [lock-variants.patch](results/lock-stress-2026-11-21/harness/pmd/lock-variants.patch))
runs N lane threads and a fake NIC. It follows
the doorbell code of each variant line for line, replacing the WQEs, CQ and UAR with memory.
- Traffic stops 4000 times per run (a barrier); at each stop the model checks that everything published was
  announced.
- It also checks that no slot is announced before its lane wrote it, and that the doorbell record never goes
  backwards.
- Holders are stalled at random (1 in 256), and lanes pause.
- It ran on node-1 CPUs: 8 lanes on a 2048-slot ring in stride and claims mode, 16 lanes on 4096 slots, and 2 lanes
  on 512 slots.

| Code | Stops with stranded slots (of 4000) | Out-of-order UAR writes |
|---|---|---|
| finding 45 (no re-check), control | stride 184, claims 162 | 0 |
| 1 with the loser's second lock test removed, control | stride 8, claims 7 | 0 |
| 0 TTAS + re-check | 0 | 0 |
| 1 waiter flag | 0 | 0 |
| 2 ticket | 0 | 0 |
| 3 lock-free | 0 | stride 174-398, claims 4900-6815 (per 3.2 M slots) |

Every variant passed the other checks in every configuration. Variant 3 also passed with `db_end` and long stalls
between CAS and ring (1 in 512 doorbells, 100 000 pauses, 400 stops). The model is a model: x86 makes every atomic RMW a
full fence, so it cannot catch a missing seq_cst on an RMW.

## 4. Instrumentation (2.1)

`MLX5_SW_SQ_LOCK_STATS` builds keep per-queue histograms, with log2 cycle buckets: bucket b counts [2^(b-1), 2^b)
and there are 24 buckets.
- **`db_hold`:** cycles from taking the lock to unlocking it, on the doorbell path. For variant 3: from the CAS to
  after the ring.
- **`comp_hold`:** the same for the completion pass.
- **`db_wait`:** the ticket wait (variant 2 only). Try-lock losers never wait.
- **`lag`:** the delay from a slot's publish to the doorbell that announced it. It is sampled on every 61st slot by
  slot number, so every lane is sampled, and uses a shared array of publish times.

Each queue logs four NOTICE lines at port stop: `port P Tx queue Q sw-sq hist <name>: c0 ... c23`. At start, the
group logs the variant and the addresses of `tail`, `head`, `lock`, `comp_head` and the bitmap, so `perf c2c` cache
lines can be named.
- perf c2c: `perf c2c record -C <lane cpus> -- sleep 5` while the DUT runs, then `perf c2c report --stdio`, matched
  against those addresses.
- perf stat: `perf stat -C <lane cpus> -e cycles,instructions,LLC-load-misses -- sleep 5`.

## 5. Stall knob (2.2)

`MLX5_SW_SQ_TEST_STALL` builds accept four devargs, passed through `--devargs`:
- `sw_sq_test_stall_us`: the stall length (0 = off).
- `sw_sq_test_stall_ms`: the period, default 1000.
- `sw_sq_test_stall_txq`: the Tx queue that stalls (-1 = every queue).
- `sw_sq_test_stall_at`:
  - 0 = the doorbell: after taking the lock, before the walk; for variant 3, between its CAS and its ring;
  - 1 = the completion pass.

Other builds reject these keys. The stall spins with the lock held. The comparison is, with the same binary and the
same `us` and `ms`:
- inside: this knob;
- outside: item 1's `--test-stall-us/--test-stall-every-ms/--test-stall-lane`, a lane that stops without polling;
- mu_sq: only the outside stall, since it has no lock.

In an ordered ring a stopped lane holds the ring at its slot whether or not it holds the lock. What the lock adds:
- a stopped holder also delays the slots other lanes have already published;
- it stops `comp_head`, so other lanes' claims are refused.

## 6. Requester on/off (2.5, 2.7)

Built 2026-11-21 (`src/requester.cpp`, `config.cpp`, `app.hpp`; compiled so far only into the `o3lk*` app dirs, and
checked with `--dry-run`). Option `--tx-on-off <on_us>/<off_us>`:
- **Timing:** every requester lcore sends at `--rps` during the on windows and only receives during the off ones,
  so `--rps` is the peak rate and the mean is `on / (on + off)` of it. No catch-up after an off window.
  The windows sit on one TSC grid, so all lcores pause together and the NIC's round robin reaches every lane at
  once.
- **Continuous SNs:** the SA's SN never restarts, so a soak needs no DUT restart per stop. Under stride, a requester
  restart puts a reused DUT's lanes out of step.
- **Late responses:** a response whose RTT exceeds the off window is counted as late. Such a request was held in the
  DUT until the next traffic, i.e. stranded.
- **Report:** one line per lcore at exit, `lcore N on/off: W off windows, L late responses (RTT > the X us off
  window) from K windows, max late RTT Y us`. Late responses are counted by the lcore that receives them.

## 7. Experiments (to become the run cards)

Common setup is finding 45's: DUT lcores 14,16,20,22,24,26,28,30 with main 18, `-O3`, 1 packet per WQE, esp_rr,
128 B, one SA per group, NIC decap, `--work header`, `--txd 4096`. mu_sq at the same layout is the lock-free control.
- **2.2:** 1x8 stride, claims and mu_sq at 70 % of the max, in immediate and accumulate mode, with stalls of 1, 10
  and 100 µs every 10 ms on one queue. Measures throughput, RTT p99.9 and max, refusals and stranding. Repeated on
  variants 0 and 3 (lock-free: a stopped queue delays no one).
- **2.3:** 1x8 split 4 + 4 across the sockets, against 1x8 on node 0, sw-sq stride and mu_sq, fixed rates and strict
  maxima.
  - Node-1 lanes must avoid the device IRQs, which the host restore puts on the odd CPUs. The run card picks the
    CPUs.
  - Node 1 is not in `isolcpus` or `nohz_full`.
  - The shared SQ state and the WQE ring sit on node 0 (the NIC's node).
- **2.4:** 1x16 on CPUs 0-30 (even), main lcore on node 1. Stride, claims and mu_sq 1x16
  (`sw_sq_log_grp_size` / `mu_sq_log_grp_size` 4), accumulate and immediate. One ring, so the maximum is the ring's
  TX (about 41 Mpps); the question is the CPU and the busy fraction.
- **2.5:** 1x8 immediate mode with `--rx-burst/--tx-burst` 1, 2 and 4 at 4-24 Mpps, then on/off windows (for
  example 20 µs on / 80 µs off at the same mean rate).
- **2.6:** finding 45's L1/L2 blocks (2/4/8 contenders, accumulate and immediate, bursts of 8 and 64) on `o3lk0..3`,
  plus the 1x16 of 2.4, then stranding repeats (L4) and RTT (L5). Variant 3 runs only after its smoke.
- **2.7:** 2-4 h near 90 % of the max on 1x8 stride, immediate mode with bursts of 8 (finding 46's worst case), and
  30 s on / 1 s off with one DUT and one requester. Measures windows with late responses and the maxima of
  outstanding requests.
- **2.8:** `mu_sq_comp_n` 1, 2 and 4 with `--txd` 512-1024 at 1x8. The CQ holds 4 × slots / comp_n entries (at most
  65535), so comp_n 1 needs a ring of at most 16384 slots.

## 8. Open

- The on/off option is in the shared `src/`: item 1's next rebuild of its own dirs picks it up. It is off by
  default (one extra predictable branch per requester loop pass and per response). The requester on danger50 has
  not been rebuilt or synced.
- Campaign harness (`lockstress2.py`, from finding 45's `lockstress.py`), run cards per testbed night.
- Variant 3 smoke: decide with you when, and the firmware-reset fallback.
