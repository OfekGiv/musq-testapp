# The SN read on the PMD's Rx side: the app is the same as under RSS (2026-12-01)

Finding 70 of [docs/musq-investigation.md](../../musq-investigation.md). The request, the run card and what was
done during the run are in [run-card.md](run-card.md); the workbook is
[sn-pmd-rx-2026-12-01.xlsx](../sn-pmd-rx-2026-12-01.xlsx).

**The question.** After finding 69 the PMD placed by SN, but the app still copied the SN from the destination MAC
into the mbuf, in the elastic loop, and its stage stayed 13-14 cycles a packet above RSS's. The user: "it still
looks like the app is affected by the pmd selection". Step 3 moves that read into the PMD's Rx burst
(`--sn-source pmd`, devarg `mu_sq_sn_mac=1`), so that a ring group runs the plain responder loop that RSS runs. Does
it keep order, and is the app's cost then RSS's?

## Result in short

Strict maxima (3 of 3), one flow, one group of two lanes, burst 32, `MUSQ_BUILD=o3sn`, the PMD places by SN in every
ring case. Every run of every case is in order.

| The app stage, cycles a packet a core | no work | NAT | LB |
|---|---|---|---|
| RSS, 1 core (plain loop) | 23.0 | 24.1 | 22.2 |
| mu_sq, elastic loop, the app copies the SN (finding 69) | 37.5 | 39.2 | 38.2 |
| mu_sq, elastic loop, the PMD reads the SN | 24.2 | 25.2 | 23.9 |
| mu_sq, plain loop, the PMD reads the SN | (see below) | 25.3 | 24.5 |
| sw-sq, plain loop, the PMD reads the SN | 22.9 | 25.2 | 23.5 |

| Strict maximum, Mpps | RSS, 1 core | mu_sq, elastic, app copies | mu_sq, elastic, PMD reads | mu_sq, plain, PMD reads | sw-sq, elastic, app copies | sw-sq, plain, PMD reads |
|---|---|---|---|---|---|---|
| no work | 31.5 | 38.25 | 38.25 | 40.0 | 32.75 | 33.25 |
| NAT | 16.5 | 25.5 | 25.5 | 26.0 | 22.5 | 22.5 |
| LB | 23.5 | 33.25 | 33.0 | 33.75 | 28.25 | 28.75 |

- **The app is no longer affected.** With the PMD reading the SN the app stage of a ring lane is within 0-2.3
  cycles a packet of RSS's, in the plain loop and in the elastic loop. `responder_loop` costs 24.6 cycles a packet
  on a mu_sq lane and 23.6 on the RSS core (NAT).
- **It keeps order under the plain loop.** All 87 judged runs with the PMD's read, 21 of them overloaded, had 0
  responses out of order; the PMD dropped nothing as late or foreign (a foreign count of 0 means every packet
  reached the Tx side with its SN). This is the loop that failed on order in 56 of 60 runs in finding 68.
- **The read did not get cheaper by moving: it costs 14 cycles a packet in the PMD's Rx burst**
  (`mlx5_rx_burst_mu_sn` 13.5-14.5), exactly what left the app. In the elastic loop the total is unchanged
  (187.8 cycles a packet through NAT either way, 25.5 Mpps either way).
- **The plain loop itself is worth 3-5 cycles a packet:** 26.0 / 40.0 / 33.75 Mpps against 25.5 / 38.25 / 33.25
  with the elastic loop (1.5-5 % on mu_sq, 0-2 % on sw-sq).
- **What a mu_sq lane now costs over an RSS core is all in the PMD:** 39-40 cycles a packet through NAT and LB,
  24-27 of them in TX (the mu_sq burst routine at one packet a WQE, and 5 for the placement) and 14-19 in RX (the
  SN read). Two mu_sq cores carry 1.27 / 1.58 / 1.44 times one RSS core (no work / NAT / LB).

![plot](plot.png)

## Setup

- DUT danger51, requester danger50. Both hosts had been powered down and booted again at 19:27 / 19:32; the host
  state was restored from the host-state table before the run (run card). Traffic, work and verdict as findings 68
  and 69, order a gate.
- Ring cases: `MUSQ_BUILD=o3sn --doca-mode esp_rr --musq-groups 1 --txd 8192 --devargs mu_sq_comp_n=128
  --esp-decap nic --sn-recovery pmd`, and
  - **elastic, the app copies** (musq1x2pmd, swsq1x2pmd; finding 69's case): `--elastic --elastic-start 2
    --sn-source mac`;
  - **elastic, the PMD reads** (musq1x2rxe): `--elastic --elastic-start 2 --sn-source pmd`;
  - **plain, the PMD reads** (musq1x2rx, swsq1x2rx): `--sn-source pmd`, no `--elastic`: `responder_loop`.
- **rss1:** `MUSQ_BUILD=o3el --doca-mode none --musq-group 0 --txd 4096`, the same `responder_loop`.
- 184 runs, 19:54-20:37: smoke 8, then 18 strict searches with two counter runs and one `perf record` run each. No
  firmware reset (the boot had reset the SQ numbers).

## Where the cycles go

Cycles a packet a core at the maximum, from `perf record`, and the difference to the RSS core:

| Design, work | RX | app | NF | TX | all | over RSS: RX | app | TX | all |
|---|---|---|---|---|---|---|---|---|---|
| RSS, NAT | 34.8 | 24.1 | 59.4 | 24.0 | 145.2 | | | | |
| mu_sq, elastic, app copies, NAT | 37.3 | 39.2 | 59.6 | 51.5 | 187.8 | +2.5 | +15.1 | +27.5 | +42.7 |
| mu_sq, elastic, PMD reads, NAT | 51.9 | 25.2 | 58.4 | 52.1 | 187.8 | +17.1 | +1.0 | +28.1 | +42.7 |
| mu_sq, plain, PMD reads, NAT | 48.9 | 25.3 | 58.4 | 51.1 | 184.2 | +14.2 | +1.2 | +27.1 | +39.1 |
| sw-sq, elastic, app copies, NAT | 35.8 | 39.4 | 61.6 | 75.8 | 212.9 | +1.1 | +15.2 | +51.8 | +67.7 |
| sw-sq, plain, PMD reads, NAT | 50.7 | 25.2 | 59.4 | 77.2 | 212.9 | +15.9 | +1.1 | +53.2 | +67.7 |
| RSS, LB | 28.3 | 22.2 | 23.3 | 25.0 | 101.9 | | | | |
| mu_sq, elastic, app copies, LB | 34.8 | 38.2 | 20.1 | 50.5 | 144.1 | +6.5 | +16.0 | +25.6 | +42.1 |
| mu_sq, elastic, PMD reads, LB | 49.9 | 23.9 | 20.4 | 50.5 | 145.2 | +21.6 | +1.7 | +25.5 | +43.2 |
| mu_sq, plain, PMD reads, LB | 47.5 | 24.5 | 20.1 | 49.4 | 141.9 | +19.2 | +2.3 | +24.5 | +40.0 |
| sw-sq, elastic, app copies, LB | 33.6 | 37.3 | 20.7 | 77.7 | 169.6 | +5.3 | +15.0 | +52.7 | +67.6 |
| sw-sq, plain, PMD reads, LB | 46.5 | 23.5 | 20.1 | 76.2 | 166.6 | +18.2 | +1.3 | +51.2 | +64.7 |
| RSS, no work | 25.7 | 23.0 | - | 24.5 | 76.0 | | | | |
| mu_sq, elastic, app copies, no work | 34.9 | 37.5 | - | 51.4 | 125.2 | +9.1 | +14.6 | +26.9 | +49.2 |
| mu_sq, elastic, PMD reads, no work | 49.1 | 24.2 | - | 50.6 | 125.2 | +23.4 | +1.2 | +26.1 | +49.2 |
| sw-sq, elastic, app copies, no work | 30.2 | 37.2 | - | 78.0 | 146.3 | +4.5 | +14.3 | +53.5 | +70.2 |
| sw-sq, plain, PMD reads, no work | 43.7 | 22.9 | - | 77.1 | 144.1 | +18.0 | 0.0 | +52.6 | +68.0 |

- **The 14 cycles are the same wherever the read is done.** In the app they were inside `elastic_loop` (38.5 ->
  24.5 when the read leaves); in the PMD they are `mlx5_rx_burst_mu_sn` (13.5-14.5). Finding 56 had estimated the
  carrier at 9. The read is the first touch of the packet's header right after it is received.
- **mu_sq in the plain loop without work has no usable split:** its sampled run lost packets when perf started and
  shows the handling of that loss (`mlx5_tx_mu_skip` 22, `rte_pktmbuf_free` 16). Its total, 119.8 cycles a packet,
  comes from the maxima.
- sw-sq's synchronisation is where it was: 51-54 cycles a packet over RSS in TX against mu_sq's 24-28.

## Against finding 69 and between runs

- The step-1 cases repeat finding 69 within a step through NAT and LB (25.5 and 22.5 against 25.75 and 22.75; 33.25
  and 28.25 equal). Without work mu_sq came out at 38.25 (39.25 at noon) and sw-sq at 32.75 (30.5 at noon), and RSS
  at 31.5 / 16.5 / 23.5 (30.0 / 16.1 / 22.75 at noon). Between the two runs the hosts were rebooted and the
  binaries rebuilt: differences of up to 7 % between runs without work are not effects of the change, and only
  cases of the same run are compared here.

## Limits

- One burst size, one flow, one group of two lanes.
- No overload guard and no idle pad in the PMD yet (step 2). Without work the plain loop at 40 Mpps is near the
  ring's TX limit: the PMD counted 14 thousand gaps that the ring had no room for at once, all outside the judged
  windows.
- The PMD's Rx read takes the SN from the destination MAC, so it touches the packet's first cache line in the
  receive call. Delivering the SN in the completion entry (the flow mark) could remove those 14 cycles; it is
  not built for this path and its cost is not measured.
- The Rx read is applied by queue index (the Rx queues that pair with the groups' Tx queues) and to IPv4 frames
  only, and it knows the one layout the NIC writes.
- 1 of the 36 counter runs at the maxima lost 6 packets.

## Files

- `runs.csv` (184 runs), `points.csv` (18 maxima), `analysis.json`, `snrx.log`, `run.out`, `smoke.out`, `dry.txt`,
  `raw/`.
- `harness/snrx.py` (a layer over finding 68's `cost.py`), `harness/analyze_rx.py`, `harness/build_xlsx_rx.py`,
  `go.sh`.
- The code: `mlx5_mu_sn_from_mac` in `mlx5_mu_sn.h`, `mlx5_rx_burst_mu_sn` in `mlx5_rx.c` of
  `/homes/ofekdg/dpdk-eval/src-elastic/drivers/net/mlx5/`; `--sn-source pmd` in `src/`; three model cases in
  `test/model/sn_model.cpp`.
