# One core driving a mu_sq ring of 2, 4 and 8 lanes (experiment E2, 2026-11-21)

Experiment E2 of the elastic plan: the plan keeps a ring's L lanes fixed and lets 1 to L cores serve them, so one
core on L lanes is its smallest step. Finding 11 measured L = 2 at 256 B with the -O2 build.

- Workbook: [../one-core-lanes-2026-11-21.xlsx](../one-core-lanes-2026-11-21.xlsx), with sheets Summary, Rates, Runs
  and Charts.
- Plots: [plot.png](plot.png) (the maxima), [plot-detail.png](plot-detail.png) (forwarded and busy cycles a packet
  against the offered rate).
- Data: `runs-E2.csv`, `runs-SMOKE.csv`, and [raw/](raw/) with the DUT logs and CSVs and the requester logs.
  `run.out` and `smoke.out` are the logs.
- Harness: [harness/e2.py](harness/e2.py), which imports finding 35's `campaign.py`, and
  [harness/build_xlsx.py](harness/build_xlsx.py).

**Question.** What does a core pay per packet for posting to 2, 4 or 8 lanes itself, and where does it stop?

**Answer.**

| Case | Max, both runs pass | CPU there | Busy cyc/pkt there | Next rate |
|---|---:|---:|---:|---|
| One plain core (`rss1`) | **32 Mpps** | 100 % | 75 | 34: one run of two loses 0.4 %; 36: forwards 33.9 |
| One core, 2 lanes | **26 Mpps** | 100 % | 92 | 28: RX missed, forwards 27.5-27.8 |
| One core, 4 lanes | **26 Mpps** | 100 % | 92 | 28: RX missed, forwards 27.9 |
| One core, 8 lanes | **14 Mpps** | 84 % | 143 | 16: NIC buffer discards, with the core at 88 % |

- **4 lanes cost a core the same as 2.** Both stop at 26 Mpps and saturate near 27.8, and their busy cycles a packet
  agree to within 2 at every rate.
- **A core that drives a ring alone forwards 0.82 of a plain core:** about 27.8 Mpps against 34. At saturation that
  is 86 busy cycles a packet against 70, 16 more.
- **So at 0 ns of work one core fills about 60 % of a ring,** whose own limit is 42-46 Mpps (findings 25 and 39). A
  second core reaches the ring's limit; the third and fourth matter only with work per packet.
- **The order holds.** 0 reorders and nothing stranded in all 42 mu_sq runs: the core deals the packets to the lanes
  in arrival order.
- **8 lanes failed early, and the lanes themselves may not be the reason.**
  - At 16 Mpps both runs lose 0.6-0.8 M packets as NIC buffer discards. They start in the fifth second of traffic
    and grow from window to window, with the core at 88 %.
  - The core's mempool is 524,287 mbufs there, against 131,071 for 4 lanes and 32,767 for 2: the pool is sized from
    `--txd` per lane, and `--txd` was 4096 × L.
  - Finding 33 saw a 262 K pool slow the NIC in the same way. This run does not separate the pool from the 8 lanes.
    One more case with `--pool-size` would.
- **What E2 does not measure:** the RX side of a multi-lane core. This binary gives it one RX queue; the elastic
  loop will poll L of them.

## Setup

- **Cases,** all on DUT lcore 20 with main lcore 18, `MUSQ_BUILD=o3`, `--pkts-per-wqe 1 --rxd 1024`, work `fixed:0`:
  - `musq1c2`, `musq1c4`, `musq1c8`: `--doca-mode esp_rr --musq-groups 1 --tx-lanes L --txd 4096·L
    --devargs mu_sq_comp_n=128 --db-wqes 128`. One RX queue; the core deals the packets to its L TX queues in turn.
  - `rss1`: `--doca-mode none --musq-group 0 --txd 8192 --rx-burst 64 --tx-burst 64`.
- **Traffic.**
  - mu_sq cases: one NIC-ESP SA from 1.1.1.1, shared by the 8 requester lcores; `--frame-size 162` on the wire, the
    ESP header kept to the app.
  - `rss1`: plain UDP at 128 B, source ports 1025-2048.
  - Warm-up 1 s, then 7 s.
- **Binaries.** `build-ppw1-o3` and `build-nodoca-ppw1-o3`, rebuilt at 16:28; PMD `prom-o3-ppw1`.
- **Host state.** As for the guard test an hour earlier; no reboot since 10:16 and no firmware reset.

## Method

- **Step-up** from 12 Mpps by 2, two runs a rate, a fresh DUT every run. A case leaves once both its runs at a rate
  fail. 68 runs in 25 min, and 4 smoke runs at 8 Mpps, which all passed.
- **Verdict:** the template's defaults. A run fails on TX refusals, RX misses or NIC buffer discards in the steady
  1 s windows, or when the generator offers less than 98 % of the target.

## Results

Busy cycles a packet, the mean of the two runs:

| Offered (Mpps) | 12 | 14 | 16 | 18 | 20 | 22 | 24 | 26 | 28 | 30 | 32 | 34 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| One plain core | 148 | 131 | 119 | 108 | 100 | 95 | 90 | 86 | 83 | 79 | 75 | 70 |
| One core, 2 lanes | 182 | 162 | 144 | 129 | 117 | 107 | 99 | 92 | 87 | | | |
| One core, 4 lanes | 182 | 160 | 142 | 128 | 116 | 106 | 99 | 92 | 86 | | | |
| One core, 8 lanes | 166 | 143 | 132 | | | | | | | | | |

- **The figure falls as the load rises** because the bursts fill: it counts every cycle of a loop pass that handled
  packets. At 100 % busy it is the clock rate divided by the packet rate, so the saturated values (70, 86) are the
  ones to compare.
- **Every failure is on RX.** Nothing was refused at TX in any run: one core cannot overrun a ring that sends
  42-46 Mpps.
- **One isolated failure:** the second 4-lane run at 22 Mpps missed 32 packets in one steady window. The first run
  at 22 and both runs at 24 and 26 passed. It was not rerun.
- **8 lanes are cheaper per packet than 2 or 4 at the rates they ran** (132 against 142-144 at 16 Mpps), so the early
  failure is not the core's cost.

## Deviations from the request

- None in the schedule or the verdict.
- The isolated failure at 22 Mpps was reported, not rerun (the template's default is one rerun).
