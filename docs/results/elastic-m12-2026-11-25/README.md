# M12: the elastic layout's run-time steps, 5 runs a scenario, on the paper's build (2026-11-25)

Finding 60 in [docs/musq-investigation.md](../../musq-investigation.md). Workbook:
[elastic-m12-2026-11-25.xlsx](../elastic-m12-2026-11-25.xlsx) (Summary: verdicts, the smoke, step times, phase by
phase, the policy's decisions, policy against scripted; Runs; Timelines; Charts). Harness:
[harness/m12.py](harness/m12.py) (`plan | dry | preflight | sqn | smoke | run | rerun | reanalyze`), which imports
finding 58's [dyn.py](../elastic-dyn-2026-11-24/harness/dyn.py) and finding 59's
[pol.py](../elastic-policy-2026-11-24/harness/pol.py) unchanged; [harness/build_xlsx.py](harness/build_xlsx.py)
(workbook, plots); [harness/export_page.py](harness/export_page.py) (the results page's data files in `page/`).
Raw logs and CSVs of both hosts for every run in `raw/`; `smoke.out`, `run.out`, `rerun.out`, `sweep.log`,
`builds.txt` (commits, sha256 of the binaries and libraries, firmware).

![mu_sq: run 1 of each scenario](plot.png)

![The spread over the runs: loss per run and the time of every step](plot-repeat.png)

`plot-detail.png` is `plot.png` for sw-sq.

## Question

Under traffic that changes while it runs, does every run-time step of the elastic layout work in every run, both
scripted and taken by the policy? What does each step cost in loss, order, RTT and time? Findings 58 and 59 ran
each scenario twice. This campaign runs each 5 times on the paper's build, and adds three directions never run
under changing traffic: cores leaving under load, a flow moving back to its first ring, and a move into a ring
that already carries a flow (M12 in [docs/action-items.md](../../action-items.md)).

## Answer

| | mu_sq 2 x 4 | sw-sq 2 x 4 (stride) |
|---|---|---|
| Runs that met their scenario's criteria | **65 of 65** | 57 of 65; the 3 isolated misses passed their rerun |
| The three new directions (cl, back, mload) | 15 of 15: nothing lost, no flow reordered | 15 of 15: the same |
| Cores leave under load, 4 > 2 at 20 Mpps / 2 > 1 at 10 (µs) | 4.2 [4.0-5.9] / 4.0 [3.4-4.9] | 5.2 [5.0-6.4] / 3.7 [3.3-5.7] |
| A flow moves back into the ring another flow feeds: NIC update; old ring drained (µs) | 4.4 [4.2-5.1]; 55.9 [38.6-55.9] | 5.0 [4.7-5.5]; 29.4 [27.4-31.3] |
| The emptied group goes off (µs) | 2.0 [1.9-2.2] | 2.0 [1.9-2.0] |
| A flow moves into a loaded ring (to 36 Mpps): NIC update; old ring drained (µs) | 6.4 [6.3-6.8]; 42.6 [38.4-52.6] | 6.6 [6.1-7.7]; 30.2 [29.1-32.4] |
| A core joins a loaded group, 1 > 2 / 2 > 4 (µs) | 8.6 [8.1-9.7] / 5.7 [4.4-7.0] | 8.2 [6.2-14.9] / 6.7 [3.9-9.8] |
| A flow migrates to a new ring: NIC update (µs); new ring in step | 5.8 [5.2-6.3]; 4 of 4 lanes in all 5 | 6.1 [5.8-6.4]; 4 of 4 in all 5 |
| To RSS: NIC update (µs), fast / strict gate | 7.6 [7.0-8.0] / 7.0 [6.4-7.9] | 8.4 [7.6-9.7] / 7.9 [7.7-8.2] |
| The switch's own cost, fast gate: lost; flow reorders | 0 in all 5; 14,858-15,708 | 0 in all 5; 14,854-15,650 |
| The switch's own cost, strict gate: lost; flow reorders | 15,878-16,858; 0 in all 5 | 16,005-16,839; 0 in all 5 |
| One overloaded flow: on its ring / in RSS mode (Mpps) | 44.3 [43.4-44.4] / 55.0, nothing lost | 44.1 [44.0-44.4] / 55.0, nothing lost |
| The policy: decisions a run as expected | 25 of 25 runs | 25 of 25 runs |
| The policy against the script, lost + refused over the run (median) | pcjl 0.55 M / 46.0 M; prss 0.63 M / 23.4 M | pcjl 1.12 M / 49.8 M; prss 1.47 M / 23.3 M |

Cells are median [min-max] over the 5 runs unless they say otherwise.

- **Every step works in every run on mu_sq.** All 65 runs met their criteria: 13 scenarios, 5 runs each, including
  the three new directions.
- **Cores leave as cleanly as they join.** 4 > 2 cores at 20 Mpps and 2 > 1 at 10 Mpps handed the lanes over in
  3.3-6.4 µs. Nothing was lost and no flow was reordered, on either engine.
- **A flow can go to a new group and come back, and the group then goes off.**
  - B moved to ring 1 with ring 1 in step from its first packet, and ring 0 relearnt into step (4 of 4).
  - When the load fell, B moved back into ring 0, which A still fed, and group 1 went off in 2.0 µs.
  - Nothing was lost, and no connection of A or B was reordered, in any of the 10 runs.
- **A move into a loaded ring costs nothing at 36 Mpps.** B's bucket moved into ring 0, which carried A at 26 Mpps.
  The old ring drained in 29-53 µs. Nothing was lost and nothing reordered in 10 runs.
  - The order check is per connection: it cannot see SN-level reordering within a ring that two SAs share (finding
    58's caveat).
- **Findings 58 and 59 hold at 5 runs.** Every step time, the RSS switch's cost by gate, and every policy decision
  fall within or next to the ranges of their two runs.
  - The RSS switch's cost by gate: about 15,000 reordered with the fast gate, about 16,000 lost with the strict one.
  - The policy made exactly the decisions each scenario needs, in all 50 runs, and none in the 10 calm runs.
- **sw-sq's misses are its capacity and its start.**
  - cj (5 of 5): one sw-sq core cannot carry the 16 Mpps step that one mu_sq core carries, as in finding 58.
  - cjl run 4: 23 packets after the join, with two sw-sq cores at 28 Mpps; finding 58 lost 1,811 and 3,748 there.
    The other 4 runs and the rerun met the criteria.
  - prss run 3 and rssf run 5: 28 and 2,443 packets lost in the first second of traffic at 30 Mpps, before any
    step: the start-up loss that M2 is to settle. Both reruns met their criteria.

## Setup

- danger51 = DUT (ConnectX-9 `0000:17:00.1`, firmware 82.48.0455), danger50 = requester. Host state as restored on
  2026-11-23 and checked by the preflight; machine-check poll off; nobody else on the hosts, no VF.
- **Build:**
  - `MUSQ_BUILD=o3el`, the installed build;
  - its mlx5 and pipelines SDK sources equal prom-dpdk `elastic-layout` da25c743db file for file, and the app is
    musq-testapp a4115cf;
  - sha256 sums in `builds.txt`.
  - The build freeze (B9) has not tagged it yet.
- **DUT:** findings 58 and 59's options, the configuration of record:
  `--doca-mode esp_rr --musq-groups 2 --pkts-per-wqe 1 --rxd 1024 --txd 16384 --devargs mu_sq_comp_n=128` (mu_sq also
  `--db-wqes 128`; sw-sq `--sw-sq 4 --sw-sq-stride`), `--main-lcore 18 --lcores 14,16,20,22,24,26,28,30`,
  `--hash-probe 1.1.1.1+2:2.2.2.2 --work header --buckets 64 --elastic --sn-recovery on --sn-guard-ms 10
  --sn-idle-pad-us 300 --esp-decap nic --sn-source mac --el-rss --el-hold-us 1000`, then per scenario
  `--elastic-start <start> --el-gate <gate> --reconf <steps>` or `--el-gate fast --el-policy`.
- **Requester:** 8 lcores, `--traffic esp --esp-encap hw --src-ips <A[,B]> --dst-ip 2.2.2.2 --rx-steer rss
  --sport 1025-1280 --frame-size 162 --rxd 8192 --rx-burst 512 --tx-burst 512 --warmup 1 --duration <T - 1>
  --rps-steps ...`. A = 1.1.1.1 (group 0 by the NIC's hash), B = 1.1.1.2 (group 1), each one SA of 256
  connections, 162 B on the wire.

| Scenario | Start | Traffic (Mpps; t in s) | Steps |
|---|---|---|---|
| cj, cjl, mig, rssf, rsss | as finding 58 | as finding 58 | as finding 58 (scripted) |
| **cl** | group 0 on 4 cores | A 30; 20 at 3; 10 at 7 | 5: 4 > 2 cores; 9: 2 > 1 |
| **back** | group 0 on 4, group 1 off | A 18 + B 18 (both on ring 0); both 10 at 8 | 2: group 1 on; 3: B to group 1; 5: ring 0 relearns; 9: B back to group 0; 11: group 1 off |
| **mload** | both groups on 4 | A 20 on ring 0, B 10 on ring 1; A 26 at 2 | 4: B to group 0 (ring 0 to 36 Mpps) |
| pcj, pcjl, pmig, prss, pcalm | as finding 59 | as finding 59 | the policy (`--el-policy`) |

## Method

- **Smoke:** cl, back and mload on both engines, then pcj on mu_sq, 12:36-12:39. 7 of 7 passed.
- **Campaign:** 13 scenarios × 2 engines × 5 runs = 130 runs, 12:40-13:44.
  - Order: run 1 of every scenario on both engines, then run 2, and so on.
  - One DUT start and one timeline a run.
- **Reruns:** the 3 isolated misses (cells where 1 or 2 of 5 runs missed), once each, 13:44-13:46. All 3 met the
  criteria.
- **Firmware:** no reset needed (highest SQN 0x31cb at the start).
- **Criteria:**
  - the 10 old scenarios: findings 58 and 59's criteria, unchanged;
  - the 3 new ones: the run card's (the docstring of `m12.py`).
  - The per-second analysis, the clock alignment and the phase rules are finding 58's (`dyn.py`).
- **Numbers in the tables:** median [min-max] over the 5 runs of each cell.

## Results

Lost and refused at the DUT over the whole run, median [min-max] of 5 runs:

| Scenario | mu_sq | sw-sq | Met: mu_sq / sw-sq (findings 58/59) |
|---|---|---|---|
| cj, a core joins a loaded group | 0 | 10.1 M [9.9-10.5 M] | 5 / 0 (2 / 0) |
| cjl, a core joins an overloaded group (overload by design) | 46.0 M | 49.8 M | 5 / 4 (2 / 0) |
| mig, a second flow joins and migrates | 0 [0-1] | 0 | 5 / 5 (2 / 2) |
| rssf, to RSS with the fast gate (overload by design) | 23.4 M | 23.3 M | 5 / 4 (2 / 2) |
| rsss, to RSS with the strict gate (overload by design) | 23.1 M | 23.5 M | 5 / 5 (2 / 2) |
| **cl, cores leave under load** | 0 | 0 | 5 / 5 (new) |
| **back, a flow goes and comes back** | 0 | 0 | 5 / 5 (new) |
| **mload, a move into a loaded ring** | 0 | 0 | 5 / 5 (new) |
| pcj, the policy adds cores | 0 | 216 K [127-402 K] | 5 / 5 (2 / 2) |
| pcjl, the policy adds cores to an overloaded group | 547 K [101-785 K] | 1.12 M [0.64-1.51 M] | 5 / 5 (2 / 2) |
| pmig, the policy moves a flow | 2.97 M [2.51-3.11 M] | 1.46 M [0.23-1.68 M] | 5 / 5 (2 / 2) |
| prss, the policy turns to RSS | 633 K [356 K-1.62 M] | 1.47 M [0.63-1.59 M] | 5 / 4 (2 / 2) |
| pcalm, calm | 0 | 0 | 5 / 5 (2 / 2) |

- **The policy's timing, after the rate step:**
  - pcj: mu_sq adds a core 0.18 [0.11-0.21] s after the step, before any loss (0 lost in all 5). sw-sq's cores
    are already losing at that rate, so it adds them in the first window, 0.00 [-0.03-0.08] s after the step.
  - pmig: the move came at 11.14 s (mu_sq) and 11.02 s (sw-sq), with the flow read at 49-50 %, and group 1 on 4
    cores ("load still rising").
  - prss: to RSS at 2.97-3.08 s, kept at the check, never undone.
- **The policy against the script** (workbook section 6):
  - It loses 16-84 times less where the script steps late: pcjl, prss, and sw-sq's pcj.
  - It loses more where the script moves the flow before its ring fills (pmig).
  - These are finding 59's results, repeated.
- **The step times:** the workbook's section 3, every run in section 7. Highlights:
  - core hand-overs 1.9-16.9 µs (the longest when a core joins an overloaded group);
  - NIC updates 4.2-9.7 µs;
  - an old ring drained 27-68 µs after a move;
  - a ring drained 441-500 µs (fast gate) or 356-371 µs (strict) after the switch to RSS;
  - a ring back from RSS held 52-64 µs (mu_sq) and 69-78 µs (sw-sq).
- **Also seen, not judged:** in cl, the requester's RTT p99 window bound was 128 µs on mu_sq and 32 µs on sw-sq in
  every run; in back, mload and mig it was 64-128 µs on mu_sq and 64 µs on sw-sq. Latency against load is M5's to
  measure.

## Deviations from the run card

None during the run. The run card listed these beforehand:
1. No build freeze (B9). The installed build was used: identical to prom-dpdk `elastic-layout` da25c743db and
   musq-testapp a4115cf.
2. `MUSQ_BUILD=o3el` instead of the template's `o3`.
3. Rep-major run order.
4. Order is judged where findings 58/59 judged it, not only measured.
5. Run lengths of 8-14 s.
6. The order check is per connection.

## Open

- The start-up loss (sw-sq prss run 3, rssf run 5): M2.
- SN-level order in a ring two SAs share, behind the NIC's decap: M8.
- The policy shrinks nothing (cores leaving were scripted here). A shrink policy is X4.
