# Stage S4 on the NIC: the policy takes the steps itself under dynamic traffic (2026-11-24)

Finding 59 in [docs/musq-investigation.md](../../musq-investigation.md). Workbook:
[elastic-policy-2026-11-24.xlsx](../elastic-policy-2026-11-24.xlsx) (Summary: verdicts, the policy's decisions,
phase by phase, policy against scripted, the DUT's steps; Runs; Timelines; Charts). Harness:
[harness/pol.py](harness/pol.py) (imports finding 58's [dyn.py](../elastic-dyn-2026-11-24/harness/dyn.py)),
[harness/build_xlsx.py](harness/build_xlsx.py). Raw logs and CSVs of both hosts in `raw/`; `smoke.out`,
`smoke_v2.out`, `smoke_v3.out`, `run.out`, `smoke_r.out`, `run_r.out` (block R), `sweep.log`.

![mu_sq: one run of each scenario](plot.png)

![sw-sq: one run of each scenario](plot-detail.png)

Dotted grey lines are the requester's rate steps, dashed red lines the policy's decisions. Each point is one
measurement window of about 1 s, drawn at its centre on the schedule's clock.

## Question

Finding 58 drove the elastic layout's steps by script, at fixed times. Can the DUT take them itself (`--el-policy`),
at the right moments, under the same traffic, without flapping and without acting when nothing is wrong?

## Answer

| | mu_sq 2 x 4 | sw-sq 2 x 4 (stride) |
|---|---|---|
| Runs meeting their expectations | 10 of 10 | 9 of 10 |
| Core steps, after the rate step (policy time) | 0.2-0.3 s when ahead of loss (two windows), 0.0-0.1 s on loss | 0.0-0.1 s (all on loss) |
| One core overloaded at 28 Mpps: lost before the second core | 0.4 and 1.4 M (scripted, 3 s later: 46 M) | 1.1 and 1.6 M (scripted: 50 M) |
| Two flows outgrow one ring at 11 s: the move | 11.14 s, 4 cores, the flow read at 50 % | 10.93 and 11.04 s; one run sized 2 cores (see below) |
| Ring 0 relearnt after the move | 12.31 s (both runs) | 12.20 s; not in the other run |
| One flow outgrows its ring at 3 s: to RSS | 2.97 and 3.08 s, kept at the check | 2.97 s (both runs), kept |
| Lost with RSS: policy / scripted (finding 58) | 1.2-1.4 M / 24-25 M | 0.8-1.0 M / 23-25 M |
| Calm traffic (20 > 30 Mpps on 4 cores) | no decision | no decision |

- **The policy reacts within one or two 100-ms windows,** so its losses are those of the first 0.1-0.3 s.
  - Where finding 58's script stepped seconds after an overload began, the policy lost 20-30 times less: 0.4-1.6 M
    against 46-50 M when one core was overloaded, 0.8-1.4 M against 23-25 M for the elephant flow.
  - Where the script stepped before the load changed (the move in pmig at 7 s, ahead of the 11-s step), it did
    better than the policy. The policy cannot anticipate: it moved the flow at 11.1 s, after 2.3-3.4 M refused.
- **Steps ahead of loss work on mu_sq.** At 16 Mpps on one core and 30 on two, the cores were full but nothing was
  lost yet (26 and 23 packets a burst). The policy added a core 0.2-0.3 s after the rate step and nothing was
  lost (pcj: 0 of 283 M).
- **sw-sq cores carry less.** At the same rates sw-sq was already losing, so the policy stepped on the loss in the
  first window: 0.44 and 0.50 M lost in pcj, against 13 M with the scripted steps.
- **No flapping, no needless step.**
  - The calm runs: no decision.
  - Every other run: only the decisions its scenario needs (2 in pcj and pcjl, 1 plus a relearn in pmig, 1 in prss),
    except sw-sq pmig run 1.
  - No switch to RSS was undone.
- **The RSS switch made by the policy** (estimate 60 Mpps from the lanes' flow sample, 25 % on the busiest of 4
  queues) behaved as the scripted one did. It carried the 55 Mpps, the RTT p99 fell from < 512 to < 32 µs, and
  about 15,300 packets were reordered in the switch's window (fast gate, finding 58).
- **Fixed in block R (below): the one failure, sw-sq pmig run 1.**
  - What happened: the policy moved B at 10.93 s, in the first window of the jump to 60 Mpps, which offered only
    37.8 Mpps so far. It turned group 1 on with 2 cores instead of 4, and grew it to 4 at 12.0 s.
  - Why ring 0 was not relearnt: while group 1 was short, part of the port's RX loss was charged to group 0, whose
    one flow arrives in clumps and fills some bursts. Ring 0 never looked quiet before the traffic ended. Nothing
    was lost once group 1 had 4 cores.
  - Block R (below) makes two refinements: a move decided early takes all the new group's cores, and the port's
    loss is charged only to groups whose bursts show saturation. With them, 20 of 20 runs met their expectations.

## Block R: the two refinements, confirmed (13:06-13:18)

Run after the campaign, on your go, with the policy's two refinements:
1. A move decided on its first hot window, or while the group's offered load rises more than 10 % on the window
   before, gives the group that comes on all its cores rather than a size from a partial reading.
2. The port's RX loss is charged by the policy itself, only to groups whose bursts show saturation (≥ 16 packets a
   burst or ≥ 25 % full).

Smoke `_r` passed (4 of 4), then the same 20 runs (`runs-R.csv`): **20 of 20 met their expectations.**

| Scenario | Case | Met, D / R | Lost + refused, block D | Lost + refused, block R |
|---|---|---|---|---|
| a core joins a loaded group | mu_sq | 2 / 2 | 0 / 0 | 0 / 0 |
| | sw-sq | 2 / 2 | 0.44 / 0.50 M | 0.37 / 0.41 M |
| a core joins an overloaded group | mu_sq | 2 / 2 | 0.39 / 1.37 M | 0.49 / 0.63 M |
| | sw-sq | 2 / 2 | 1.15 / 1.63 M | 1.48 / 0.51 M |
| two flows outgrow a ring, one moves | mu_sq | 2 / 2 | 2.30 / 3.09 M | 3.31 / 3.21 M |
| | sw-sq | **1 / 2** | 3.36 / 1.00 M | 0.86 / 1.53 M |
| one flow outgrows its ring, RSS | mu_sq | 2 / 2 | 1.38 / 1.22 M | 0.56 / 0.72 M |
| | sw-sq | 2 / 2 | 1.02 / 0.78 M | 1.21 / 0.59 M |
| calm | both | 4 / 4 | 0 | 0 |

- **The failing case now passes.** Both sw-sq pmig runs moved B at 11.03 s on a window that had seen 46.4 and 55.4
  Mpps of the step to 60. Marked "load still rising", group 1 came on with all 4 cores, and ring 0 relearnt at
  12.21 s. mu_sq's pmig run 2 took the same path; its run 1 was sized from the whole window (4 cores) as before.
- **Nothing else changed:** the same decisions at the same times in every other scenario. The losses are within
  block D's run-to-run spread; a step's loss depends on where in a 100-ms window the step lands.

## How the policy got here: three smokes

The code agreed in the run card failed its smoke twice. Each time the run stopped, I fixed the code offline and
model-tested the fix, and you approved it before the next smoke. All three smokes are kept in `raw/`
(`SMOKE_*`, `*_v2`, `*_v3`).

1. **First smoke: pmig went to RSS instead of moving a flow.**
   - The NIC's per-bucket counters are refreshed by the mlx5 driver every 500 ms (`svc_cycle_time`), so four of five
     100-ms windows saw no traffic in any bucket.
   - The policy took ring 0 for a single flow, and its fallback counted the refused packets twice as offered load.
   - Fix: the counters say only which flows a ring carries and their shares, averaged; rates come from the window's
     own counters; no decision that needs the flow count is made before the counters have been seen for a while.
2. **Second smoke: the move happened, but the flow's share read 33 % instead of 50 %, and the relearn came late.**
   - The bucket counters do not change at the same moments, so a fixed 1.5-s average counted one refresh for one
     bucket and two for the other. The new group got 2 cores, then 4.
   - B alone, sent by 4 requester lcores, arrives in clumps: 7.6 % of its RX bursts came full at only 12.6 packets a
     burst. My 5 % full-burst threshold read that as cores near their limit, so ring 0 never looked quiet.
   - Fix: each bucket's rate is measured between its own counter changes over 3 s; packets per burst (≥ 16) is the
     main load signal and full bursts count only from 25 %; align and relearn only with traffic.
3. **Third smoke:** all four forms passed. That is the code of this campaign.

The model test (`test/model/policy_model.cpp`) now includes each of these cases:
- the counters refreshing every 0.5 s, or every 1 s out of step with each other;
- a check of the share the policy measured (the first fix reads 67 % there, the current code 50 %);
- the single-flow ring's clumpy full bursts.

The old code fails each of them.

## What was built

- **The policy:** `src/elastic_policy.hpp` (`ElPolicy`, written against an environment as `elastic_ctl.hpp` is).
- **Its tick:** `el_policy_tick` in `src/elastic.cpp` hands it each 100-ms window:
  - per group: received, sent, refused, RX bursts and full ones, guard trips, packets placed beside another SA;
  - the port's RX loss (missed and NIC discards), charged to the groups by their full bursts;
  - the lanes' flow sample (`Lane::fh`, one packet a burst, only with `--el-policy --el-rss`);
  - the NIC's bucket counters (`doca_bucket_counters`).
- **Its steps:** `ElPolEnv` maps them to the existing `el_set_cores`, `el_move`, `el_align`, `el_to_rss` and
  `el_to_ring`.
- **The rules** (README `--el-policy`):

| What it sees | Load signal | Action |
|---|---|---|
| Cores near their limit | ≥ 16 packets a burst, ≥ 25 % full bursts, or RX loss | next core count that divides the lanes; with all on, shed a flow |
| The ring refuses, two or more flows | TX refused | a free group comes on, sized for the flow that best halves the load at 15 Mpps a core (`--el-core-mpps`), and that flow's bucket moves there |
| The ring refuses, one flow | TX refused | to RSS when the estimate is ≥ 1.2 × what the ring sends; checked after 1 s and undone, with back-off 10-80 s, if it did not gain while still losing |
| RSS group, busiest core full and the others not | own-queue bursts | back to the ring |
| Quiet for 1 s, with traffic | – | align after a guard trip, relearn after a flow left |

  Decisions need two windows in a row, one when packets are lost. Growth only.
- **Options:** `--el-policy`, `--el-policy-ms` (100), `--el-core-mpps` (15); refused with `--reconf` and without
  `--elastic`.
- **Model test:** `test/model/policy_model.cpp`, a closed loop against a fluid model of the groups with
  capacities, burst sizes and full bursts as findings 51-58 measured them. It has 9 scenarios (cj, cjl, mig, rss,
  the last two also with lumpy counters, plus skew, undo and back). Breaking any of the rules on purpose makes it
  fail.

## Setup

- **Hosts:** as in finding 58. danger51 = DUT (`MUSQ_BUILD=o3el`), danger50 = requester; preflight clean; nobody
  else on the hosts, no VF.
- **DUT:** finding 58's options with `--el-gate fast --el-policy` and no `--reconf`:
  `--doca-mode esp_rr --musq-groups 2 --pkts-per-wqe 1 --rxd 1024 --txd 16384 --devargs mu_sq_comp_n=128`
  (mu_sq also `--db-wqes 128`), `--hash-probe 1.1.1.1+2:2.2.2.2 --work header --buckets 64 --elastic
  --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300 --esp-decap nic --sn-source mac --el-rss --el-hold-us 1000
  --elastic-start <start> --el-gate fast --el-policy`.
- **Requester:** finding 58's, with `--rps-steps`, `--rx-steer rss` and `--sport 1025-1280`, 162 B on the wire.

| Scenario | Start | Traffic (Mpps; t in s) | Expected |
|---|---|---|---|
| pcj | group 0 on 1 core, group 1 off | A 10; 16 at 3; 30 at 7; 38 at 11 | 1 > 2 cores by 3.5 s, 2 > 4 by 7.5 s, nothing else |
| pcjl | the same | A 10; 28 at 3 | 1 > 2 cores by 3.3 s; nothing lost from 4 s |
| pmig | group 0 on 4 cores, group 1 off | A 18; B joins at 3 with 18; both 30 at 11 | nothing before 11 s; a move by 11.5 s; relearn 1-2.5 s later; nothing lost from 12 s; both rings in step |
| prss | the same | A 30; 55 at 3; 30 at 9 | to RSS by 3.5 s, kept, never back; nothing lost from 4 s |
| pcalm | the same | A 20; 30 at 2 | no decision |

The policy's clock starts when the main lcore first sees a packet, up to 0.1 s after the requester's zero, so every
expected window opens 0.15 s before its step.

## Method

- 5 scenarios × 2 cases × 2 runs = 20 runs, one DUT start and one timeline each, 11:46-11:56.
- Smokes:
  - 11:00-11:01: stopped at pmig, code fixed;
  - 11:32-11:33: stopped at pmig, code fixed;
  - 11:44-11:46: all 4 forms pass.
- No firmware reset was needed (highest SQN 0x1e0b at the start).
- The per-second analysis, the clock alignment and the phase rules are finding 58's (`dyn.py`, unchanged).
- The verdict is the scenarios' expectations in `pol.py`'s `check`.

## Results

Policy against finding 58's scripted runs of the same timeline, lost and refused at the DUT over the whole run
(two runs per cell):

| Scenario | Case | Policy | Scripted | The policy's decisions (run 1) |
|---|---|---|---|---|
| a core joins a loaded group | mu_sq | 0 / 0 | 0 / 0 | 3.18 1 > 2 cores; 7.21 2 > 4 cores |
| | sw-sq | 443,847 / 502,844 | 13.1 M / 13.2 M | 2.97 1 > 2; 7.00 2 > 4 |
| a core joins an overloaded group | mu_sq | 390,948 / 1,369,252 | 46.0 M / 46.0 M | 2.97 1 > 2; 3.50 2 > 4 |
| | sw-sq | 1,145,437 / 1,630,427 | 51.5 M / 49.7 M | 2.97 1 > 2; 3.49 2 > 4 |
| a second flow joins and migrates | mu_sq | 2,300,579 / 3,091,580 | 0 / 0 | 11.14 group 1 on, 4 cores, B moves; 12.31 relearn |
| | sw-sq | 3,362,840 / 1,004,591 | 0 / 0 | 10.93 group 1 on, 2 cores, A moves; 12.00 group 1 to 4 cores |
| one flow outgrows its ring | mu_sq | 1,378,376 / 1,220,158 | 25.2 M / 24.3 M | 3.08 to RSS, kept at 4.14 |
| | sw-sq | 1,020,145 / 779,813 | 25.3 M / 23.4 M | 2.97 to RSS, kept at 4.03 |

Phase by phase, with the decisions and their signals: the workbook's Summary, sections 2 and 3.

- **pcj, mu_sq:** the step to 4 cores at 38 Mpps left the four cores 75 % busy with RTT p99 < 64 µs. The policy
  adds no core beyond what the load needs: it stopped at 2 cores through 16 Mpps (43 % group-0 busy).
- **pmig:** the move reorders packets of B, 6,600 in the step's second (fast gate). A shows about 4,000 in the
  window before, while the shared ring was overloaded. After the relearn, both flows had 0.
- **prss:** in RSS mode at 55 Mpps the four cores were 94 % busy with RTT p99 < 32 µs. The way back to the ring is
  not taken when the load falls (growth only).

## Deviations from the run card

1. **The policy's code changed twice after the go,** on two failed smokes, each with your approval (the smokes
   section above). The campaign ran on the third version, which passed its smoke.
2. **sw-sq pmig run 1 did not meet its expectations;** reported as it came. The two refinements were then made,
   model-tested and confirmed in block R on your go (20 of 20).
3. **The decisions' times are the policy's own clock,** up to 0.1 s before the schedule's, as announced.

## Open

- A shrink policy: cores off, back from RSS when the load falls.
- Anticipation: moving a flow before its ring is full, as the script did in finding 58.
- Policy tests where the RSS estimate is wrong or a connection grows inside RSS mode. Only the model covers these:
  the requester cannot make an elephant connection.
