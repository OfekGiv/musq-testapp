# The overload guard and the idle pad of `--sn-recovery` on the NIC (2026-11-21)

Stage S0 of the elastic plan; the follow-up of finding 47 ([../r1-throughput-2026-11-21/](../r1-throughput-2026-11-21/README.md)).
Design: [../../drop-recovery-design.md](../../drop-recovery-design.md), section 9.

- Workbook: [../r1-guard-2026-11-21.xlsx](../r1-guard-2026-11-21.xlsx), with sheets Summary, Rings limit, Cores limit, Runs
  and Charts.
- Plots: [plot.png](plot.png) (the rings limit), [plot-detail.png](plot-detail.png) (the cores limit).
- Data: `runs-G0.csv`, `runs-C1.csv`, `runs-SMOKE.csv`, and [raw/](raw/) with the DUT logs and CSVs and the requester
  logs. `run.out` and `smoke.out` are the logs.
- Harness: [harness/guard.py](harness/guard.py), which imports finding 35's `campaign.py`, and
  [harness/build_xlsx.py](harness/build_xlsx.py).

**Questions.**
1. Where the rings limit, does `--sn-guard-ms` remove R1's collapse under overload?
2. Where the cores limit, does the guard stay quiet, and does `--sn-idle-pad-us` leave nothing stranded?
3. Did the day's code change move the paths that should not have changed?

**Answers.**
- **The guard removes the collapse.** Past the rings' rate, R1 alone forwards 39-41 Mpps at 1.05 × and 0.02-0.45 Mpps
  at 1.2 ×. With the guard it forwards 59-69 Mpps at every overload up to 1.5 ×.

  | Offered | mu_sq off | mu_sq R1 | mu_sq R1 + guard + pad | stride off | stride R1 | stride R1 + guard + pad |
  |---|---:|---:|---:|---:|---:|---:|
  | 58.95 (0.9 ×) | 58.97 | 58.96 | 58.96 | 58.94 | 58.93 | 58.93 |
  | 65.5 (1.0 ×) | | | 65.48 | | | 65.46 |
  | 68.8 (1.05 ×) | 62.81 | 39.51 | **65.99** | 67.04 | 41.10 | **67.53** |
  | 72.0 (1.1 ×) | | | 66.28 | | | 69.08 |
  | 78.6 (1.2 ×) | 69.23 | 0.02 | **64.88** | 71.46 | 0.45 | **64.82** |
  | 98.2 (1.5 ×) | | | 59.14 | | | 64.66 |

  Forwarded Mpps, the mean of 2 runs, 0 ns of work.
- **Against recovery off:** 105 % (mu_sq) and 101 % (stride) at 1.05 ×, 94 % and 91 % at 1.2 ×.
- **The price of a trip is the order,** as designed. Once the guard has tripped, 14-19.5 % of the responses are
  reordered, as with recovery off (16-19 %). The lanes stay out of step until they are realigned.
- **The guard does not trip on a start-of-traffic catch-up.** At 65.5 Mpps all 4 runs stayed in order with 96-230 K
  empty slots and 500-1,060 short skips, and no trip.
- **Where the cores limit, the guard never trips:** 0 trips in 12 runs with the two options, and 0 reorders. Forwarding
  equals R1 alone to within 0.03 Mpps at every rate.
- **The idle pad leaves nothing stranded:** 0 packets in all 36 runs with the two options, the 16 tripped ones
  included. R1 alone strands up to 44 where the cores limit and up to 98 at 1.05 × where the rings do; recovery off
  up to 65.
- **The unchanged paths did not move by more than about 1 %.**
  - Finding 47's four maxima at 100 ns still pass, 2 of 2 each: 22.5 / 21.5 Mpps for mu_sq off / on, 21.25 / 20.25 for
    stride.
  - Below saturation (0 ns, 58.95 Mpps), busy cycles a packet against this morning's binary: mu_sq off 106.6 → 108.3
    (the runs spread 105.8-109.4), mu_sq R1 122.4 → 123.4, stride off 131.1 → 131.3.
  - The two options add nothing on the fast path: 123.2 against 123.4, and 145.6 against 145.3.

**Open.**
- **Why a tripped mu_sq ring forwards 6 % less than recovery off at 1.2 ×** (64.9 against 69.2 Mpps). Its cores are
  at 90 %, and it refuses 17.4 % at TX against 11.9 %. Both lanes of each ring end at the same position and refuse
  the same share, so it is not a lane left behind. Recovery off itself is not monotonic here: 62.8 Mpps at 1.05 ×,
  below the guard's 66.0.
- **For stride the cores explain it:** R1's per-packet cost stays after a trip (130 against 116 busy cycles a packet),
  the cores reach 100 % at 1.2 × and lose 6 % at RX, 26 % at 1.5 ×.
- **Realigning after a trip** (the elastic controller's `PAD_TO` + `SET_BASE`). Until then only a restart restores
  the order.

## Setup

- **Cases.** Finding 47's, unchanged: `musq2x2` and `swsq2x2s` of finding 35's harness.
  - Two rings of 2 lanes, on DUT lcores 20, 22, 24 and 26, with main lcore 18.
  - `MUSQ_BUILD=o3`, `--pkts-per-wqe 1 --rxd 1024 --txd 8192 --devargs mu_sq_comp_n=128`. mu_sq also gets
    `--db-wqes 128`. Stride is `--sw-sq 2 --sw-sq-stride`.
  - `--doca-mode esp_rr --musq-groups 2`, with the ESP header kept to the app, because R1 reads the SN.
- **Variants.**
  - `off`: recovery off.
  - `bare`: `--sn-recovery on`, finding 47's R1.
  - `new`: `--sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300`.
- **Binaries.** `build-ppw1-o3` and `build-nodoca-ppw1-o3`, rebuilt at 16:28 from the sources with the guard, the idle
  pad and the counter fix. The requester was rebuilt with `scripts/remote_build.sh` on danger50; the source digests
  are equal. PMD `prom-o3-ppw1`, as in finding 47.
- **Traffic.** Two NIC-ESP SAs from 1.1.1.1 and 1.1.1.2, one per group. 8 requester lcores, `--frame-size 162` on the
  wire, 128 B at the application. Warm-up 1 s, then 7 s.
- **Host state.** As restored at 11:27. No reboot since 10:16, and no firmware reset was needed (highest SQN 0x6d23
  after the test).

## Method

- **Fixed rates, 2 runs each, a fresh DUT every run:** 76 runs in 28 min, and 2 smoke runs.
  - **G0, 0 ns of work,** base 65.5 Mpps (finding 47's 0 ns maximum of both designs): `new` at 0.9, 1.0, 1.05, 1.1,
    1.2 and 1.5 × the base; `off` and `bare` at 0.9, 1.05 and 1.2 ×.
  - **C1, 100 ns of work,** base = finding 47's R1-on maximum (21.5 Mpps mu_sq, 20.25 stride): `bare` and `new` at 1.0,
    1.2 and 1.5 ×; `off` once at its own maximum (22.5 / 21.25).
- **Verdict.** The template's defaults are recorded per run. No run is gated: overload runs fail them by design.
- **Smoke.** One `new` run per design at 40 Mpps: both passed, in order, nothing stranded, every recovery counter 0.

## Results

### Where the rings limit (0 ns)

| Case | Variant | Offered | Forwarded (runs) | Reordered | Stranded (max) | Guard trips | CPU | Busy cyc/pkt | RX lost | TX refused |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| mu_sq | off | 68.76 | 62.81 (61.71, 63.91) | 18.8 % | 41 | | 79 % | 110 | 0 | 8.6 % |
| mu_sq | R1 | 68.76 | 39.51 (39.33, 39.69) | 0 | 1 | | 93 % | 246 | 31.3 % | 16.4 % |
| mu_sq | new | 68.76 | 65.99 (65.23, 66.74) | 19.5 % | 0 | 4 lanes | 84 % | 117 | 0 | 4.0 % |
| mu_sq | off | 78.59 | 69.23 (69.08, 69.37) | 16.0 % | 12 | | 82 % | 100 | 0 | 11.9 % |
| mu_sq | R1 | 78.62 | 0.02 (0.02, 0.02) | | 0 | | 100 % | 327 | 62.7 % | 99.9 % |
| mu_sq | new | 78.58 | 64.88 (64.14, 65.62) | 14.0 % | 0 | 4 lanes | 90 % | 110 | 0 | 17.4 % |
| mu_sq | new | 98.23 | 59.14 (59.03, 59.25) | 18.8 % | 0 | 4 lanes | 99.5 % | 102 | 5.2 % | 36.5 % |
| stride | off | 68.76 | 67.04 (66.99, 67.10) | 19.1 % | 40 | | 90 % | 125 | 0 | 2.5 % |
| stride | R1 | 68.76 | 41.10 (40.95, 41.25) | 0 | 98 | | 99 % | 275 | 33.2 % | 10.6 % |
| stride | new | 68.77 | 67.53 (67.36, 67.71) | 19.2 % | 0 | 4 lanes | 96 % | 134 | 0 | 1.8 % |
| stride | off | 78.58 | 71.46 (69.50, 73.42) | 17.4 % | 65 | | 95 % | 116 | 0 | 9.1 % |
| stride | R1 | 78.59 | 0.45 (0.43, 0.46) | | 0 | | 100 % | 484 | 74.8 % | 97.8 % |
| stride | new | 78.59 | 64.82 (64.10, 65.54) | 19.5 % | 0 | 4 lanes | 100 % | 130 | 6.3 % | 12.0 % |
| stride | new | 98.24 | 64.66 (63.72, 65.61) | 17.5 % | 0 | 4 lanes | 100 % | 131 | 25.8 % | 11.3 % |

- **The collapse of finding 47 reproduces** with today's binary: R1 alone forwards 39.5 / 41.1 Mpps at 1.05 × and
  0.02 / 0.45 at 1.2 ×, with the cores at 93-100 %.
- **With the guard, all 4 lanes trip in every run from 1.05 ×** (16 of 16 runs) and none below (8 of 8).
- **After the trip the lanes cost what R1 costs,** not what recovery off costs: 110-117 busy cycles a packet for
  mu_sq against 100-110, and 130-134 for stride against 116-125. The SN is still read on every packet.
- **Positions given up** ("SN guard slots"): 8-25 M a run at 1.05 ×, 92-107 M at 1.2 ×, 233-276 M at 1.5 ×. They
  equal the packets the lane could not place: the TX refusals, plus the RX losses the lane sees as gaps.

### Where the cores limit (100 ns)

| Case | Variant | Offered | Forwarded | Reordered | Stranded (runs) | Guard trips | Idle pad slots (runs) |
|---|---|---:|---:|---:|---:|---:|---:|
| mu_sq | off | 22.51 | 22.51 | 0 | 0, 0 | | |
| mu_sq | R1 | 21.51 | 21.51 | 0 | 0, −1 | | |
| mu_sq | new | 21.51 | 21.51 | 0 | 0, 0 | 0 | 0, 0 |
| mu_sq | R1 | 25.81 | 21.19 | 0 | 19, 44 | | |
| mu_sq | new | 25.81 | 21.20 | 0 | 0, 0 | 0 | 0, 0 |
| mu_sq | R1 | 32.26 | 20.69 | 0 | 7, 20 | | |
| mu_sq | new | 32.26 | 20.71 | 0 | 0, 0 | 0 | 29, 19 |
| stride | off | 21.26 | 21.26 | 0 | 0, 0 | | |
| stride | R1 | 20.26 | 20.26 | 0 | 0, 0 | | |
| stride | new | 20.26 | 20.26 | 0 | 0, 0 | 0 | 0, 0 |
| stride | R1 | 24.31 | 19.78 | 0 | 1, 0 | | |
| stride | new | 24.30 | 19.78 | 0 | 0, 0 | 0 | 39, 0 |
| stride | R1 | 30.39 | 19.38 | 0 | 25, 0 | | |
| stride | new | 30.38 | 19.35 | 0 | 0, 0 | 0 | 2, 0 |

- **Under 1.2 × and 1.5 × overload both variants post 32-82 M empty slots a run** (one per packet the NIC dropped at
  RX) and stay in order. No skip comes back short, so the guard has nothing to see.
- **The idle pad posts a few slots at the end of some runs** (2-39) and none in the others; R1 alone strands 1-44
  packets in 6 of its 8 overload runs.
- **Busy cycles a packet at the maxima are the same numbers as in finding 47** (425.6, 445.4, 450.7, 472.9). They
  have to be: the cores are 100 % busy there, so the figure is the clock rate divided by the packet rate. What the
  rows show is that the same maxima still pass.

## Deviations from the request

- Fixed rates from finding 47's maxima, no new strict search.
- The ESP header is kept to the app, as in finding 47: R1 reads the SN from the packet.
- The guard and the idle pad run together in `new`.
- The `--dry-run` before the go used the `-O2` build of the same sources; it was repeated on the rebuilt `-o3`
  binary before the smoke.
- Written up as the second part of finding 47.
