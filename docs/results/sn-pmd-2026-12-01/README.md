# Placement by SN in the PMD's Tx burst against the app's (2026-12-01)

Finding 69 of [docs/musq-investigation.md](../../musq-investigation.md). The request, the run card and what was
done during the run are in [run-card.md](run-card.md); the workbook is
[sn-pmd-2026-12-01.xlsx](../sn-pmd-2026-12-01.xlsx).

**The question.** Finding 68 showed that a ring lane spends 32-34 cycles a packet in the app on keeping order, and
the user decided that this recovery belongs in the PMD. Step 1 moved the placement into the PMD's Tx burst
(`--sn-recovery pmd`, `MUSQ_BUILD=o3sn`, devarg `mu_sq_sn=1`); the app still copies the SN from the destination MAC
into the mbuf. Does it keep one flow in order on the NIC, and what does a packet cost with it?

## Result in short

Strict maxima (3 of 3), one flow, one group of two lanes, burst 32. Every run of every case is in order.

| Mpps | RSS, 1 core | mu_sq, the app places | mu_sq, the PMD places | sw-sq, the app places | sw-sq, the PMD places |
|---|---|---|---|---|---|
| no work | 30.0 | 35.75 | 39.25 (+10 %) | 29.5 | 30.5 (+3 %) |
| NAT | 16.1 | 23.75 | 25.75 (+8 %) | 21.0 | 22.75 (+8 %) |
| LB | 22.75 | 30.75 | 33.25 (+8 %) | 25.5 | 28.25 (+11 %) |

| Cycles a packet a core | mu_sq, app | mu_sq, PMD | difference | sw-sq, app | sw-sq, PMD | difference |
|---|---|---|---|---|---|---|
| no work | 134.0 | 122.0 | -11.9 | 162.4 | 157.0 | -5.3 |
| NAT | 201.7 | 186.0 | -15.7 | 228.1 | 210.5 | -17.5 |
| LB | 155.8 | 144.1 | -11.7 | 187.8 | 169.6 | -18.3 |

- **It keeps order.** All 63 judged runs of the two `pmd` cases, 48 at or below their maxima and 15 overloaded, had
  0 responses out of order; the PMD dropped no packet as late or foreign and rebased nothing. The gaps of lost
  packets became empty slots as designed (100 thousand in the passing runs, almost all while a run starts; 13
  million in the overloaded ones). Nothing was stranded at the end of a run.
- **It is cheaper: 12-16 cycles a packet less on a mu_sq lane, 5-18 on a sw-sq lane, 8-10 % more throughput on
  mu_sq and 3-11 % on sw-sq.** The PMD's placement function costs 4-5 cycles a packet (`mlx5_tx_burst_mu_sn`),
  where the app's classification, placement and flush cost about 19.
- **A mu_sq lane is now 37-42 cycles a packet over an RSS core** (finding 68: 53-59). Two mu_sq cores carry 1.31 /
  1.60 / 1.46 times one RSS core (no work / NAT / LB) against 1.19 / 1.48 / 1.35 with the app's placement.
- **About 2 points of the gain may be the build:** the o3sn build with the app's placement carries 24.25 Mpps
  through NAT where o3el carries 23.75. On the same build the PMD's placement gains 6 % there.

![plot](plot.png)

## Setup

- DUT danger51, requester danger50, hosts as restored on 2026-11-30; traffic, work and verdict as finding 68, with
  order as a gate (a run with any response out of order fails).
- **The app places** (musq1x2, swsq1x2): `MUSQ_BUILD=o3el`, the configuration of record: `--elastic
  --elastic-start 2 --esp-decap nic --sn-source mac --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300`.
- **The PMD places** (musq1x2pmd, swsq1x2pmd): `MUSQ_BUILD=o3sn`, the same with `--sn-recovery pmd` (devarg
  `mu_sq_sn=1`); no guard and no idle pad, which are not in the PMD yet.
- **musq1x2sn:** the app's placement on the o3sn build, NAT only. **rss1:** RSS on one core, the day's reference.
- Before the run the two o3el app builds were rebuilt (src/ had changed in the option parsing, the lane setup and
  the counters) and danger50 was synced.
- 169 runs, 13:05-13:44: smoke 8, then 16 strict searches with two counter runs and one `perf record` run each. No
  firmware reset.

## Where the cycles go

Cycles a packet a core at the maximum, from `perf record`:

| Design, work | RX | app | NF | TX | all |
|---|---|---|---|---|---|
| RSS, NAT | 33.6 | 24.4 | 62.2 | 25.2 | 148.8 |
| mu_sq, the app places, NAT | 38.3 | 57.8 | 58.0 | 47.2 | 201.7 |
| mu_sq, the PMD places, NAT | 37.5 | 38.7 | 56.9 | 52.6 | 186.0 |
| sw-sq, the app places, NAT | 40.4 | 54.2 | 60.4 | 72.8 | 228.1 |
| sw-sq, the PMD places, NAT | 36.7 | 38.6 | 59.3 | 75.7 | 210.5 |
| RSS, LB | 29.5 | 25.1 | 23.0 | 24.5 | 105.3 |
| mu_sq, the app places, LB | 33.7 | 56.4 | 19.1 | 46.3 | 155.8 |
| mu_sq, the PMD places, LB | 35.7 | 37.7 | 20.0 | 50.3 | 144.1 |
| sw-sq, the app places, LB | 38.5 | 55.0 | 19.9 | 74.1 | 187.8 |
| sw-sq, the PMD places, LB | 33.9 | 38.2 | 20.5 | 76.6 | 169.6 |

- **The app stage falls by 16-19 cycles a packet and TX rises by 3-5** (7 for sw-sq without work). In functions (mu_sq, NAT): `elastic_loop`
  45.6 -> 37.9 (the classification is gone), `sn_place` 9.0 and `sn_flush` 2.8 gone, `mlx5_tx_burst_mu_sn` 5.0 new;
  the burst routine under it is unchanged (44.8 -> 45.1).
- **What is left in the app over RSS is 13-14 cycles** (38 against 24-25): the copy of the SN from the destination
  MAC into the mbuf (about 9, finding 56) and the elastic loop. That is step 3.
- **Without work the split of this one profile is not usable for mu_sq with the PMD's placement:** its sampled run
  lost packets when perf started and shows the handling of that loss (`mlx5_tx_mu_skip` 11.8, `rte_pktmbuf_free`
  8.9). The total, 122.0 cycles a packet, comes from the maxima and stands.
- sw-sq's synchronisation is untouched: 26-32 cycles a packet over mu_sq with the app's placement, 25-35 with
  the PMD's (the 35 without work: 30.5 against 39.25 Mpps).

## Against finding 68 and between builds

- The ring cases with the app's placement repeat this morning's maxima within one step (35.75 / 23.75 / 30.75 and
  29.5 / 21.0 / 25.5 against 35.5 / 23.5 / 30.5 and 29.25 / 20.75 / 25.75).
- **RSS without work came out at 30.0 Mpps where the morning had 31.5** (79.8 against 76.0 cycles a packet); NAT is
  equal (16.1) and LB 0.5 lower. The app binary was rebuilt in between. So a rebuild alone can move a 76-cycle loop
  by 5 %; the ratios to RSS without work carry that uncertainty (1.31 becomes 1.25 with the morning's RSS).
- The build control puts o3sn 2 % above o3el with the same placement (24.25 against 23.75 through NAT, two steps).

## Limits

- One burst size, one flow, one group of two lanes.
- No guard and no idle pad in the PMD yet: where the ring's TX is the limit the placement will collapse as finding
  47 described, and a lost tail can strand packets at the end of a flow (none here).
- 7 of the 32 counter runs at the maxima lost packets, which is more than in finding 68 (3 of 66). For sw-sq
  through NAT both counter runs failed with either placement (the app's: 98 and 4107 packets; the PMD's: 650 and 2 %):
  those two maxima are clean in 3 of 5 runs and may be one step high.
- Through LB from 28 Mpps the requester's own receive side is the limit again (finding 68): response times of
  about 1 ms and unmatched responses. For those runs order rests on the PMD's counters.
- The firmware's SQ numbers stand at 0x7740: the next run with rings needs the gated firmware reset first.

## Files

- `runs.csv` (169 runs), `points.csv` (16 maxima), `analysis.json`, `snpmd.log`, `run.out`, `smoke.out`,
  `smoke2.out`, `dry.txt`, `raw/`.
- `harness/snpmd.py` (a layer over finding 68's `cost.py`), `harness/analyze_sn.py`, `harness/build_xlsx_sn.py`,
  `go.sh`.
- The code: `mlx5_mu_sn.h` and the changes around it in `/homes/ofekdg/dpdk-eval/src-elastic/drivers/net/mlx5/`
  (see `dpdk-eval/src-elastic.README`); `--sn-recovery pmd` in `src/`; the model cases in `test/model/sn_model.cpp`.
