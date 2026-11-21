# `--sn-recovery` (R1) throughput: strict maxima and overload (2026-11-21)

Work-plan row 1.7, after the smoke in [../drop-recovery-smoke-2026-11-21/](../drop-recovery-smoke-2026-11-21/README.md).
Design: [../../drop-recovery-design.md](../../drop-recovery-design.md) (R1 in its eager form).

- Workbook: [../r1-throughput-2026-11-21.xlsx](../r1-throughput-2026-11-21.xlsx), with sheets Summary, Points, Pass counts,
  Slot budget, Overload, Runs and Charts.
- Plots:
  - [plot.png](plot.png): the strict maxima;
  - [plot-detail.png](plot-detail.png): the overload ladder, forwarded, reorders and stranded;
  - [plot-slots.png](plot-slots.png): where the rings' slots went under overload.
- Data: `runs-TP.csv` (strict searches), `points-TP.csv` (one row per point), `runs-TPL.csv` (overload ladder),
  `runs-SMOKE.csv`, and [raw/](raw/) with the DUT logs and CSVs and the requester logs. `run.out` is the log.
- Harness: [harness/tp.py](harness/tp.py), which imports finding 35's `campaign.py`, and
  [harness/build_xlsx.py](harness/build_xlsx.py).

**Question.** What does R1 cost at the strict maximum, and what does it change under overload, for mu_sq and stride
sw-sq?

**Answer.**
- **Where the cores limit (100 ns of work), R1 does what it was built for.**
  - It costs 4.4 % (mu_sq) and 4.7 % (stride) of the maximum, which is about 20 busy cycles a packet.
  - Under overload it keeps every response in order, with 0 reorders in 46 of 46 runs (strict and ladder), and strands
    at most 38 packets.
  - Without R1, the same overload reorders 42.8 % of the responses and strands 3.3-7.9 K packets.
  - The price is forwarding: R1 forwards 5-11 % less than R1 off, falling as the overload grows (mu_sq 21.6 → 20.8,
    stride 20.5 → 19.4 Mpps).
- **Where the rings limit (0 ns), R1 collapses under overload.**

  | Offered | mu_sq R1 off | mu_sq R1 on | stride R1 off | stride R1 on |
  |---|---:|---:|---:|---:|
  | 1.05 × its max | 62 Mpps | 37 Mpps | 67 Mpps | 27 Mpps |
  | 1.1 × and above | 62-71 Mpps | 0.01-0.03 Mpps | 62-71 Mpps | 0.2-2 Mpps |

  R1 off loses the order (16-20 % reordered), but it keeps forwarding.
- **The cause** is the design itself, not a bug:
  - With fixed placement, every SN takes a ring slot, whether its packet is sent or lost.
  - In every R1-on overload run, packets posted + empty slots = the offered rate to within 0.1 %, as long as the
    rings can post that many slots.
  - Where the rings are the bottleneck, every loss therefore costs a slot. Past the rings' slot rate, the lanes fall a
    whole ring behind, and they free every packet they receive.
- **Near the rings' edge (0 ns, 65-68.5 Mpps), R1 helps.**
  - At these rates, single runs pass or fail on losses when traffic starts. R1 heals those losses.
  - With R1, every passing run is in order.
  - Without R1, stride passed in order in only 1 of its 4 passes at 65-65.5 Mpps. The other 3 reordered 10-20 %.
  - The strict maxima at 0 ns (65.5 / 65.5 for mu_sq, 65.5 / 68.5 for stride) sit inside this noisy band. They do not
    measure a cost.

## Setup

- **Cases.** `musq2x2` and `swsq2x2s` of finding 35's harness
  ([../swsq-stride-2026-11-06/harness/campaign.py](../swsq-stride-2026-11-06/harness/campaign.py), imported unchanged).
  - Two rings of 2 lanes, on DUT lcores 20, 22, 24 and 26, with main lcore 18.
  - `MUSQ_BUILD=o3`, `--pkts-per-wqe 1 --rxd 1024 --txd 8192 --devargs mu_sq_comp_n=128`. mu_sq also gets
    `--db-wqes 128`. Stride is `--sw-sq 2 --sw-sq-stride`.
  - `--doca-mode esp_rr --musq-groups 2`, with the **ESP header kept to the app**, because R1 reads the SN.
  - R1 on means `--sn-recovery on` appended to the same command line. Skips use `rte_pmd_mlx5_tx_skip`.
- **PMD.** `prom-o3-ppw1`: `rte_pmd_mlx5_tx_skip` and finding 46's re-check fix.
- **Binaries.** Rebuilt after the counter fix (below): `build-ppw1-o3`, `build-ppw1`, `build-nodoca-ppw1`. The
  requester was rebuilt with `scripts/remote_build.sh` on danger50, and the source digests are equal.
- **Traffic.**
  - Two NIC-ESP SAs from 1.1.1.1 and 1.1.1.2, one per group (checked).
  - 8 requester lcores, 2-16. `--frame-size 162` on the wire, 128 B at the application.
  - The responses go out at 162 B, since the ESP header is not stripped.
  - Order is measured by the requester's ESP SN check on each SA's responses.
- **Work.** `fixed:0`, where the rings limit, and `fixed:100`, where the cores limit.
- **Host state.** As restored for the smoke at 11:27 (see the smoke README). There was no reboot in between, and no
  firmware reset was needed.

## Method

- **Strict search per point** (finding 35's `strict()`):
  - start at finding 35's maximum (74 / 73 at 0 ns, 22.5 / 21.25 at 100 ns);
  - step down by 4 × the resolution, then bisect;
  - confirm 3 of 3.
  - The resolution was 0.5 Mpps at 0 ns and 0.25 at 100 ns. A fresh DUT was used for every run.
- **Verdict:** the test-request template's defaults. A run fails if:
  - there are TX refusals, RX misses or NIC buffer discards in the steady 1 s windows; or
  - it is GEN-bound (offered < 98 % of the target).

  The steady windows are those with offered ≥ 98 % of the top, with the first and the last dropped (4 per run).
  Order, stranded packets and whole-run losses are recorded but are not gates. Finding 35's rule (whole run lossless
  and in order) is kept beside it (`finding35_pass` / `finding35_limit`).
- **Isolated failure.** In the strict search, a failed run is rerun once. The failed row stays in `runs-TP.csv`, with
  phase `failed-then-rerun`.
- **Overload ladder.** 0.9, 1.0, 1.05, 1.1, 1.2, 1.35 and 1.5 × each point's own maximum, 2 runs each. No rate
  exceeded the generator's 110 Mpps.
- **Totals.** 108 strict runs, 112 ladder runs and 2 smoke runs, from 12:07 to 13:28 (81 min).
- **Smoke before the run.** Both cases with R1 on at 40 Mpps passed: lossless, 0 reorders, R1 idle.

## Results

### Strict maxima (template verdict)

| Case | Work | Max R1 off | Max R1 on | Change | Busy cyc/pkt off → on | CPU % off → on |
|---|---|---:|---:|---:|---|---|
| mu_sq 2x2 | 0 ns | 65.5 | 65.5 | 0 | 106.6 → 120.5 (+13.9) | 72.9 → 82.4 |
| stride 2x2 | 0 ns | 65.5 | 68.5 | (+4.6 %)ᵃ | 128.1 → 134.1ᵇ | 87.6 → 95.9ᵇ |
| mu_sq 2x2 | 100 ns | 22.5 | 21.5 | **−4.4 %** | 425.6 → 445.4 (+19.8, +4.6 %) | 100 → 100 |
| stride 2x2 | 100 ns | 21.25 | 20.25 | **−4.7 %** | 450.7 → 472.9 (+22.3, +4.9 %) | 100 → 100 |

- **100 ns.** The maxima with R1 off equal finding 35's (22.5 / 21.25). Every point is clean: 5 of 5 runs pass at the
  maximum and 0 of 2 at the next step up. The cost in forwarding equals the cost in busy cycles a packet.
- **0 ns.** The maxima are below finding 35's 74 / 73. This test's responses are 162 B, against finding 35's 128 B
  after NIC decap, and the rings' TX limit falls with the bytes (finding 44).
  - ᵃ The stride difference is not a cost measurement. The pass counts below show why.
  - ᵇ At different rates (65.5 against 68.5).
  - mu_sq at the same 65.5 Mpps costs 13.9 busy cycles a packet with R1, and 9.5 points of CPU.

### Pass counts at the rings' edge (0 ns; strict and ladder runs together)

| Case | R1 | 65 | 65.5 | 66 | 66.5 | 67 | 67.5 | 68 | 68.5 | 69 and up |
|---|---|---|---|---|---|---|---|---|---|---|
| mu_sq | off | 1/2 | **3/5** (3 in order) | 0/2 | – | – | – | 0/2 | – | 0/14 |
| mu_sq | on | – | **5/5** (5 in order) | 2/4 | 2/5 | 1/3 | 2/4 | 0/2 | – | 0/14 |
| stride | off | 1/2 (0 in order) | **3/8** (1 in order) | 0/2 | – | 0/2 | – | – | – | 0/14 |
| stride | on | – | – | – | – | 1/1 | – | 1/1 | **3/5** (3 in order) | 0/14 |

Cells are template passes / runs. Every R1-on pass in the table is in order (0 reorders); 3 of stride R1 off's 4
passes are not. Bold = the reported maximum.

- **Single runs pass or fail on chance losses when traffic starts.** Over a band of about 3 Mpps, the pass rate falls
  gradually rather than at one step.
  - Six of the 39 strict reruns passed, and five of those carried a rate in the search: mu_sq R1 off at 65, and
    stride R1 off at 65 and three times at 65.5.
  - So stride R1 off's reported 65.5 rests on reruns: each of its 3 confirms failed once and passed on its rerun.
- **What R1 changes here:**
  - **The start-up losses no longer cost the order.** For example, in stride R1 on's passes at 67-68.5, R1 skipped
    0.05-1.8 M refused and 0.15-6.7 M RX-lost slots per run, and the runs stayed in order. Stride R1 off's passes at
    65-65.5 with start-up refusals (0.7-4.7 M) reordered 10-20 %.
  - **The steady state stays clean more often at 65.5 for mu_sq** (5/5 against 3/5).
- **The R1-on passes with start-up losses** fail finding 35's whole-run rule (`finding35_limit` DROP).
  - Every stride R1-on pass at 67-68.5 is one of them.
  - Under that rule, stride R1 on is confirmed only at 61.65 (the ladder's 0.9 ×).

### Overload ladder (means of 2 runs)

| Case | Work | R1 | Forwarded Mpps at 0.9 / 1.0 / 1.05 / 1.1 / 1.2 / 1.35 / 1.5 × max | Reordered | Stranded (max) |
|---|---|---|---|---|---|
| mu_sq | 0 ns | off | 59.0 / 63.7 / 62.3 / 67.1 / 69.3 / 62.3 / 66.4 | 9-19 % from 1.0 × | 7-65 |
| mu_sq | 0 ns | on | 59.0 / 65.5 / **37.2** / **0.01** / **0.02** / **0.03** / **0.03** | 0 to 1.05 ×, then 0.1-21 % | 0-63 |
| stride | 0 ns | off | 58.9 / 64.3 / 67.1 / 69.9 / 70.3 / 70.9 / 64.2 | 17-20 % from 1.0 × | 14-705 |
| stride | 0 ns | on | 61.6 / **46.6** / **26.8** / **2.1** / **0.32** / **0.20** / **0.17** | 0 to 1.0 ×, then up to 22 % | 0-135 |
| mu_sq | 100 ns | off | 20.3 / 22.5 / 22.8 / 22.8 / 22.8 / 22.9 / 22.9 | 42.8 % from 1.05 × | 3.3-6.1 K |
| mu_sq | 100 ns | on | 19.4 / 21.5 / 21.6 / 21.5 / 21.3 / 21.0 / 20.8 | **0** | ≤ 20 |
| stride | 100 ns | off | 19.1 / 21.3 / 21.6 / 21.6 / 21.7 / 21.7 / 21.7 | 42.8 % from 1.05 × | 7.8-7.9 K |
| stride | 100 ns | on | 18.2 / 20.3 / 20.5 / 20.2 / 19.8 / 19.6 / 19.4 | **0** | ≤ 38 |

The 1.0 × rate is each point's own maximum: 65.5 / 65.5 / 68.5 at 0 ns and 22.5 / 21.5 / 21.25 / 20.25 at 100 ns.

**Stride R1 on at 1.0 ×** is the same 68.5 Mpps that passed 3 strict runs; both ladder runs at it collapsed to 41 and
52 Mpps.

### Where the slots went (`Slot budget` sheet, [plot-slots.png](plot-slots.png))

Steady per-second rates, in M/s, from the DUT CSVs:

| Run (R1 on) | Offered | NIC RX dropped | App RX | Packets posted | Empty slots | Freed by R1 | Short skip calls |
|---|---:|---:|---:|---:|---:|---:|---:|
| mu_sq 100 ns, 1.5 × | 32.25 | 11.48 | 20.78 | 20.78 | 11.48 | 0 | 0 |
| mu_sq 0 ns, 1.0 × | 65.50 | 0 | 65.49 | 65.49 | 0 | 0 | 0 |
| mu_sq 0 ns, 1.05 × | 68.78 | 21.02 | 47.75 | 37.16 | 31.61 | 10.59 | 9.42 |
| mu_sq 0 ns, 1.1 × | 72.05 | 42.44 | 29.61 | 0.01 | 70.39 | 29.60 | 29.60 |
| mu_sq 0 ns, 1.5 × | 98.25 | 59.87 | 29.68 | 0.03 | 70.83 | 29.65 | 29.64 |
| stride 0 ns, 1.0 × | 68.50 | 17.87 | 50.61 | 46.66 | 21.82 | 3.95 | 1.57 |
| stride 0 ns, 1.5 × | 102.74 | 78.55 | 17.43 | 0.17 | 51.39 | 17.26 | 17.22 |

- **With 100 ns of work, the rings have slack.**
  - Every packet the NIC drops at RX (cores full) becomes exactly one empty slot: 11.48 = 11.48.
  - The skips always fit (0 short), and the order holds.
  - Forwarding falls with the overload because the empty slots cost the lanes cycles, about 2-3 % per 10 M/s skipped.
- **With 0 ns of work, the rings are the bottleneck.** A loss does not free ring capacity; it costs an empty slot.
  - **At 1.05 ×,** the rings post 68.8 M slots/s, the offered rate, but 31.6 M of them are empty.
    - 21.0 M/s were dropped by the NIC at RX. The cores were 93 % busy at 242 busy cycles a packet, against 118
      healthy.
    - 10.6 M/s were freed by R1 because the skip in front of them did not fit (9.4 M short skip calls a second).
    - So the losses feed themselves. A lane that cannot skip does a completion pass and retries for every packet it
      receives, which takes cycles. Its 1,024-entry RX ring then overruns, and each overrun is another gap.
    - Long skip runs (up to 4,096 empty slots per call) may also hold a lane off its RX ring. That was not measured.
  - **From 1.1 × up,** mu_sq's rings post 70.2-70.9 M empty slots/s and almost no packets.
    - That is the rings' rate for empty slots. It is about their rate for packets (R1 off forwards 62-71 under the
      same overload), and it is below the offered SN rate.
    - So each lane stays a full ring behind its SNs, and every packet it receives lands beyond the ring's room.
    - The gap keeps growing until it passes R1's rebase limit (2^20 positions; 9-181 rebases a run). That is where
      the few forwarded packets and the reorders come from.
  - **Stride's empty slots go through the SW-SQ claim.** Its lanes, at 100 % CPU, post only 39-51 M/s of them.

## Verdict, deviations and findings on the way

- **Verdict.** All 8 points have a strict maximum, and none is generator-bound. The overload ladder is complete
  (112 of 112 runs).
- **Agreed deviations:**
  - The ESP header is kept to the app instead of being stripped by the NIC, so the responses are 162 B. The 0 ns maxima
    are therefore below finding 35's.
  - The template's verdict (steady windows) replaces finding 35's whole-run and order rule. Both are recorded.
  - Resolution: 0.5 Mpps at 0 ns and 0.25 at 100 ns.
  - Ladder rates above 110 Mpps were to be skipped; none was.
  - **Step 0, the counter fix in `src/snrec.hpp`** (the smoke's open bug):
    - "SN gap slots" now counts each empty position once (`gap_seen`);
    - a gap the lane could not skip yet is no longer a "Drops not skipped";
    - a new event counter, "SN skip short", counts the skip calls that got fewer slots than asked.

    **The fix is only partial.** "Slots skipped" is the exact count of empty slots. "SN gap slots" equals it in 53
    of the 112 R1-on runs: all 46 at 100 ns, for example 80,817,574 = 80,817,574 at 1.5 ×, plus the clean 0 ns runs.
    Otherwise it is off in two ways:
    - **TX refusals.** A refused packet whose position lies below a gap the lane had already counted is skipped but
      never counted. Skips then exceed the gap count by up to 2.9 M a run (1.7 %).
    - **Rebases.** A gap that a rebase drops is counted but never skipped. The gap count then exceeds the skips by
      up to 6.9 M.

    A second counter fix is open; it was not made during the test.
  - Only the variants run were rebuilt.
- **Isolated failures.** 39 strict runs failed and were rerun once. 6 reruns passed (see the pass counts).
  At 0 ns the failures are not isolated: the pass rate is partial over the whole edge band. The pass-count table
  reports the band instead of relying on one search's number.
- **Stray frames.** Two runs saw one kernel multicast frame each (`nic_rx_multicast` / `nic_tx_multicast`). Both
  runs failed for other reasons.
- **Stranded with R1 on (≤ 38 at 100 ns, ≤ 135 at 0 ns).** These are the tail case R1 cannot see. When traffic stops,
  a lane whose last SNs were lost has no later packet to show the gap, so the other lanes' slots after it stay
  stranded. Design row R2 (the idle frontier pad) is meant for this.
- **The DUT CSV `rate` column is 0 for core counters.** The deltas are right, so the slot budget uses `delta /
  window_s`.

## What it means for the design (open, for discussion)

R1 eager is safe where the rings have slack: the cores limit, as with any real NF work. It is also safe near the
rings' maximum, where it heals start-up losses. Run past the rings' slot rate, it turns overload into collapse.
Candidates, none built:

- **(a) An overload guard, lane-local.** When a skip comes back short, the lane stops paying for the gap. It rebases
  to its fill position, which loses the order as R1 off does, and keeps posting packets. It pays the debt back with
  skips once the ring has room again, or R2 realigns the lanes at idle. Under overload this gives R1 off's
  forwarding, and R1's order below the rings' rate.
- **(b) A cheaper failure path.** Today a lane does a completion pass and a retry for every packet while its ring is
  full. Instead it could retry only after N packets or T µs.
- **(c) A cap on the skip run per call,** so that a long gap cannot hold a lane off its RX ring.
