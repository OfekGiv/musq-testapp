# Dynamic traffic against the elastic layout: cores join, a flow migrates, a flow falls back to RSS (2026-11-24)

Finding 58 in [docs/musq-investigation.md](../../musq-investigation.md). Workbook:
[elastic-dyn-2026-11-24.xlsx](../elastic-dyn-2026-11-24.xlsx) (Summary: verdicts, phase by phase, the steps;
Timelines; Charts; Runs). Harness: [harness/dyn.py](harness/dyn.py) (`dry | plan | preflight | smoke | run |
reanalyze`), [harness/build_xlsx.py](harness/build_xlsx.py). Raw logs and CSVs of both hosts for every run in `raw/`;
`smoke.out`, `run.out`, `reanalyze.out`, `sweep.log`, `fw-resets.log`.

![mu_sq: one run of each scenario](plot.png)

![sw-sq: one run of each scenario](plot-detail.png)

Each point is one measurement window of about 1 s, drawn at its centre on the schedule's clock (t = 0 at the first
packet). Dashed lines are what the requester sent, solid lines what the DUT forwarded. The DUT's windows are not
aligned with whole seconds, so at a rate step the DUT's line trails the requester's by up to half a second. The
right-hand panels show the requester's RTT p99, as the upper bound of a power-of-two bucket, and the flow reorders,
per window. Dotted lines mark the steps.

## Question

Under traffic that changes while it runs, do the elastic layout's three mechanisms work, and what does each step
cost in loss, order and latency, second by second?

1. **A core joins a loaded group:** `--reconf <t>:0=2` and `<t>:0=4`.
2. **A flow migrates to another group:** its hash bucket moves (`<t>:ip<src>=1`).
3. **A flow falls back to RSS:** `<t>:rss=0` and `<t>:ring=0`.

## Answer

| | mu_sq 2 x 4 | sw-sq 2 x 4 (stride) |
|---|---|---|
| Runs meeting their criteria | 10 of 10 | 6 of 10 (cj and cjl: one or two sw-sq cores carry less than the planned rates) |
| Core joins: hand-over of the lanes, 1 > 2 cores / 2 > 4 cores (µs) | 7.5-11.8 / 4.1-4.3; under overload 1 > 2: 13.6-16.0 | 7.9-10.7 / 5.8-6.6; under overload 16.8-17.6 |
| One core on 4 lanes: carried without loss / when overloaded at 28 Mpps | 16 / 13.2-13.3 Mpps | 14.2 at 16 offered / 11.9 |
| Two cores on 4 lanes | 30 Mpps without loss | 25.5-25.6 at 30 offered |
| Flow B joins ring 0, then moves to ring 1 (36, then 60 Mpps) | nothing lost; NIC update 5.5-5.8 µs; new ring 4 of 4 in step; old ring drained 41-55 µs | nothing lost; 5.9-6.0 µs; 4 of 4; 38 µs |
| Ring overloaded by one flow at 55 Mpps | forwards 43.3-44.4, about 11 M refused a second | 43.5-44.3 |
| To RSS: NIC update; the ring's drain after it | 6.9-7.6 µs; 437-454 µs (fast), 356-374 µs (strict) | 7.6-8.9 µs; 446-456, 362-370 µs |
| The switch's own cost, fast gate | 0 lost; 15,370 and 15,541 flow reorders (furthest back 10) | 0 lost; 15,399 and 15,207 |
| The switch's own cost, strict gate | 15,900 and 16,780 lost at RX; 0 reorders | 16,662 and 16,354 lost; 0 reorders |
| RSS mode at 55 Mpps | nothing lost, 0 reorders, RTT p99 < 32 µs (< 512 on the overloaded ring) | the same |
| Back to the ring at 30 Mpps | nothing lost, 0 reorders, 4 of 4 lanes in step, held 52-57 µs | the same; held 73-78 µs |

- **A core joining under load costs nothing measurable.** On mu_sq the step from one to two cores at 16 Mpps, and
  from two to four at 30, lost no packet, reordered no flow and left the RTT p99 in its 64 µs bucket. The lanes
  moved in 4-12 µs.
- **A core joining an overloaded group ends the loss within the second.** One core at 28 Mpps forwarded only 13.2
  (mu_sq) or 11.9 (sw-sq) Mpps, less than the 16 or 14.2 it carries when just full, at RTT p99 512 µs. With the
  second core, all 28 Mpps went through (mu_sq).
- **The ring kept every flow in order through the overload.** The lanes skipped 46 M slots for the packets lost at
  RX (drop recovery R1) and the overload guard did not trip. The align step 2 s later found the lanes in step.
- **sw-sq needs more cores than mu_sq for the same load.** One sw-sq core on 4 lanes carried 14.2 Mpps and two
  carried 25.5, against mu_sq's 16 and 30 without loss. The joins themselves behaved the same: no reorder, and the
  loss stopped once the cores sufficed. sw-sq's four failed runs are these capacity shortfalls (cj: 1.8 M lost a
  second at 16 Mpps on one core; cjl: 1,811 and 3,748 packets after the join at 28 Mpps on two).
- **The migration lost nothing,** in all 4 runs and in the smoke:
  - group 1's cores came on in 2.5-2.7 µs;
  - B's bucket moved with the new ring in step from its first packet;
  - ring 0 relearnt A, 4 of 4 lanes in step;
  - both rings then carried 30 + 30 Mpps.
- **The fallback to RSS took an overloaded flow from 44 to 55 Mpps,** with RTT p99 from < 512 µs to < 32 µs. The way
  back to the ring lost and reordered nothing in both gates.
- **The gate decides what the switch to RSS costs, as predicted from finding 57:**
  - the fast gate lost nothing but reordered about 15,400 packets, by up to 10 requests of a connection;
  - the strict gate kept order but lost about 16,300 packets, because the cores' own RX queues (1024 descriptors,
    74 µs at 13.75 Mpps a core) overflowed while it waited 356-377 µs for the overloaded ring to drain.
  - For an escape from overload, the fast gate is the better default.

## How fine the order check is (read before using the zero reorder counts)

The order check counts reorders within each connection: each (requester lcore, source port) sequence of a flow.
With 256 ports, two consecutive packets of one connection are about 57 µs apart at 18 Mpps over 4 lcores, and
about 37 µs apart at 55 Mpps over 8. Only a packet that moved by more than that is seen, so:

- **The 0 reorders while A and B shared ring 0 do not mean the ring kept SN order.** The lanes did go into shared
  mode (`sn_shared` 4, 73 M packets placed beside the other SA). The moves were a few slots, invisible to a
  connection whose packets are 57 µs apart. S2 (finding 52) measured 21-70 % of a shared ring's packets out of ESP
  SN order; that check does not exist here, because the NIC strips ESP.
- **What the 0 does show:** at 18 Mpps per tunnel, no connection inside it saw its packets swapped, and that is
  what TCP sees.
- **What reorders this check does catch:** the fast gate's 15,400 come from the ring's 437-µs drain running in
  parallel with RSS, a displacement it can see.

## What was built

- **Requester rate schedule:** `--rps-steps "<t>:<rate per address>,.../<t>:..."`.
  - Each lcore applies the steps itself, on the clock the first lcore sets when it enters its loop, with one TSC
    compare per pass.
  - Worker 0 logs each step (`requester: rate step N at T s`).
  - Code: `rps_step` in [src/requester.cpp](../../../src/requester.cpp).
- **Requester receive side:** with `--esp-encap hw`, `--rx-steer rss` hashes each address's responses on the IPv4
  pair and the UDP/TCP ports over the queues of the lcores that send from it (`esp_hw.cpp`). It took every response
  up to 60 Mpps: 99.9995 % or more matched where the DUT lost nothing, against the 21 Mpps with two addresses of
  finding 57. Each (lcore, port) sequence stays whole on one queue, so the per-connection order check holds.
- **Per-second RTT:**
  - the receiving lcore counts each matched response's RTT in powers of two of a microsecond (`WorkerStats::rtt_l2`);
  - each interval gets CSV rows `rtt_b<k>` and the table row "RTT win <us p50/p99/max";
  - the RTT histogram since the start is unchanged.
- **Harness:**
  - `dyn.py` runs one DUT start and one timeline per run, and fetches the requester's CSV from danger50.
  - Both hosts' windows are aligned on the schedule's first rate step. The window holding the change has
    n = r1 (c − a) + r2 (b − c) packets, which gives the change's time c on that host's clock.
  - Each phase is judged on the windows that lie wholly inside it.
  - `reanalyze` recomputes every run's series and verdict from the raw files.

## Setup

- danger51 = DUT (ConnectX-9 `0000:17:00.1`), danger50 = requester.
- Hosts as restored at 13:20 on 2026-11-23, machine-check poll off; preflight clean; nobody else on the hosts, no
  VF.
- **DUT:** `MUSQ_BUILD=o3el`, `--doca-mode esp_rr --musq-groups 2 --pkts-per-wqe 1 --rxd 1024 --txd 16384
  --devargs mu_sq_comp_n=128` (mu_sq also `--db-wqes 128`), `--main-lcore 18`, lcores 14,16,20,22 (group 0) and
  24,...,30 (group 1). Common options: `--hash-probe 1.1.1.1+2:2.2.2.2 --work header --buckets 64 --elastic
  --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300 --esp-decap nic --sn-source mac --el-rss --el-hold-us
  1000`.
- **Requester:** 8 lcores, `--traffic esp --esp-encap hw --src-ips <A[,B]> --dst-ip 2.2.2.2 --rx-steer rss --sport
  1025-1280 --frame-size 162 --rxd 8192 --rx-burst 512 --tx-burst 512 --warmup 1 --duration <T - 1>
  --rps-steps ...`. Flows: A = 1.1.1.1 (group 0 by hash), B = 1.1.1.2 (group 1). Each flow is one SA with 256 inner
  connections.

| Scenario | DUT at the start | Timeline (t in s) | --el-gate |
|---|---|---|---|
| q (smoke only) | group 0 on 4 cores, group 1 off | A 20 Mpps; 1: group 0 to RSS; 2: A 55 | fast |
| cj | group 0 on 1 core (all 4 lanes), group 1 off | A 10; 3: A 16; 5: group 0 to 2 cores; 7: A 30; 9: to 4 cores; 11: A 38 | strict |
| cjl | the same | A 10; 3: A 28; 6: to 2 cores; 8: align group 0 | strict |
| mig | group 0 on 4 cores, group 1 off | A 18; 3: B joins at 18 (both on ring 0); 6: group 1 on; 7: B's bucket to group 1; 9: ring 0 relearns; 11: A and B at 30 | strict |
| rssf | group 0 on 4 cores, group 1 off | A 30; 3: A 55; 5: group 0 to RSS; 9: A 30; 11: back to its ring | fast |
| rsss | the same | the same | strict |

- `--duration` counts the warm-up second: the requester sent from t = 0 to about T − 0.9 s, and its CSV starts at
  1 s.

## Method

- One DUT start and one timeline per run, scenario by scenario; in each, musq2x4 run 1, swsq2x4s run 1, then
  run 2 of each.
- Smoke: q, cj, mig, rssf on musq2x4, stopping at the first failure. All four passed, none was rerun.
- Times: rebuilds 00:38-00:41, smoke 00:42-00:44, campaign 00:44-00:55.
- One firmware reset, by the SQN guard at 00:47 (highest SQN 0x7e4b).
- Verdict per scenario: the run card's criteria, on the windows wholly inside each phase. Measured but not judged:
  - the loss during an overload (cjl 3-6 s, rss 3-5 s);
  - each step's own second;
  - the reorders while two flows share ring 0.

## Results

The workbook's Summary has every phase of every run (two runs per cell). Its Charts sheet has one native chart per
scenario and case. The main rows, two runs per cell:

| Scenario, case | Phase | Sent | Forwarded | Lost + refused at the DUT | Flow reorders | RTT p99 (< µs) |
|---|---|---|---|---|---|---|
| cj, mu_sq | A 16 on 1 core (3-5 s) | 16.0 | 16.0 / 16.0 | 0 / 0 | 0 / 0 | 64 |
| cj, mu_sq | step 1 > 2 cores (5 s) | 16.0 | 16.0 / 16.0 | 0 / 0 | 0 / 0 | 64 |
| cj, mu_sq | A 38 on 4 cores (11 s to the end) | 37.9 | 38.0 / 38.0 | 0 / 0 | 0 / 0 | 64 |
| cj, sw-sq | A 16 on 1 core | 16.0 | 14.2 / 14.2 | 1.80 M / 1.80 M | 0 / 0 | 512 |
| cj, sw-sq | A 30 on 2 cores (7-9 s) | 30.0 | 25.5 / 25.6 | 4.59 M / 4.52 M | 0 / 0 | 256 |
| cjl, mu_sq | A 28 on 1 core: overload (3-6 s) | 28.0 | 13.2 / 13.3 | 30.0 M / 29.8 M | 0 / 0 | 512 |
| cjl, mu_sq | step: align (8 s) | 28.0 | 28.0 / 28.0 | 0 / 0 | 0 / 0 | 64 |
| cjl, sw-sq | A 28 on 1 core: overload | 28.0 | 11.9 / 11.9 | 32.7 M / 32.7 M | 0 / 0 | 512 |
| mig, mu_sq | A 18 + B 18 on ring 0 (3-6 s) | 36.0 | 36.0 / 36.0 | 0 / 0 | 0 / 0 | 64 |
| mig, mu_sq | A 30 + B 30 (11 s to the end) | 59.8 | 60.0 / 60.0 | 0 / 0 | 0 / 0 | 64 / 128 |
| mig, sw-sq | A 18 + B 18 on ring 0 | 36.0 | 36.0 / 36.0 | 0 / 0 | 0 / 0 | 64 |
| rssf, mu_sq | A 55 on the ring: overload (3-5 s) | 55.0 | 43.3 / 43.7 | 11.8 M / 11.4 M | 0 / 0 | 512 |
| rssf, mu_sq | A 55 in RSS mode (6-9 s) | 55.0 | 55.0 / 55.0 | 0 / 0 | 0 / 0 | 32 |
| rssf, mu_sq | step: back to the ring (11 s) | 30.0 | 30.0 / 30.0 | 0 / 0 | 0 / 0 | 64 |
| rsss, sw-sq | A 55 in RSS mode | 55.0 | 55.0 / 55.0 | 0 / 0 | 0 / 0 | 32 |

- **CPU busy:** group 0's at 36 Mpps on the shared ring was 81.7 % (mu_sq) and 91 % (sw-sq); 94 % in RSS mode at
  55 Mpps.
- **What the parked cores count:** a group's busy share averages its 4 cores, the parked ones counting as idle, so
  25 % = one core fully busy.
- **The switch to RSS, separated:**
  - The overload before the switch shows only as TX refused.
  - The strict gate's own loss shows only as RX missed: 15,900, 16,662, 16,780 and 16,354 packets in the window of
    the switch.
  - The fast gate's switch window has 0 RX missed and 15,207 to 15,541 flow reorders (about 1,900 a lcore of them 3
    or more back).

## Deviations from the run card

1. **Two bugs in the analysis, fixed after the runs; all runs were re-analysed from their raw files**
   (`reanalyze`: rows as recorded in `runs-*.csv.before-reanalyze`). The measured columns did not change.
   1. The DUT's clock was aligned on a window still at the old rate, so its series sat up to 0.63 s late. With it,
      sw-sq cjl's overload loss was counted after the join (1.85 M); the correct figure there is 1,811 packets.
   2. The last ~1.6 s of each run is only in the CSV's final row, which was skipped.

   The smoke's verdicts are the same before and after the fix.
2. **"Stranded" criterion corrected from ≠ 0 to > 0.** Six runs had −1: the port sent one frame more than the app,
   a frame that is not test traffic. No packet was left behind in any run.
3. **The sw-sq rates were planned from mu_sq's capacities** (findings 49 and 51), so sw-sq's cj and cjl overloaded
   one and two cores where mu_sq did not. These are reported as failed runs and as sw-sq's capacities.
4. **The order check is per connection** (see "How fine the order check is"): it cannot show the SN-level
   reordering of a shared ring that S2 measured.
5. **The summary's phases:** with ~1-s windows that do not line up with whole seconds, some 1-s phases have no DUT
   window wholly inside them, and their DUT cells are empty. Step rows sum the DUT windows that overlap the step's
   second.

## Open

- **An automatic policy (stage S4)** that takes these steps itself; these timelines are its test bench.
- **RSS mode's maximum on one group:** 55 Mpps was carried at 94 % busy; not searched beyond.
- **The order check:** an SN-level order check behind the NIC's decap (the DUT's lanes' own counters, or a
  requester sequence per SA) would show what a shared ring does to SN order.
- **The strict gate when leaving an overloaded ring:** a hold capped below the own RX queue's fill time, or deeper
  own RX queues, would avoid its ~16,000 losses.
