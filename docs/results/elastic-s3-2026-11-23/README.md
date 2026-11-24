# Stage S3 on the NIC: a group turns from its shared ring to RSS and back under traffic (2026-11-23)

Finding 57 in [docs/musq-investigation.md](../../musq-investigation.md). Workbook:
[elastic-s3-2026-11-23.xlsx](../elastic-s3-2026-11-23.xlsx) (Summary, Charts, Chart data, Runs). Harness:
[harness/s3.py](harness/s3.py) (`dry | plan | preflight | smoke | run`),
[harness/build_xlsx.py](harness/build_xlsx.py). Raw logs and CSVs of every run in `raw/`; `smoke.out`, `run.out`,
`sweep.log`.

![Flow reorders a second across a switch run](plot.png)

![The times of the two switches, and what provisioning costs](plot-detail.png)

## Question

Stage S3 of the elastic plan is the RSS fallback: a group that its ring cannot serve (one SA that overloads it, or
a ring that underperforms) should leave the ring for RSS over its cores, and come back.

1. Do the two switches work under traffic, on mu_sq and on the software-shared SQ: the NIC update, what is lost,
   and is the ring in step from its first slot after the way back?
2. Fast gate against strict gate: is a flow's order kept across each switch, and what does the hold cost?
3. What does a group carry in RSS mode, and how do its flows spread over its cores?
4. Does provisioning alone (the gates in the NIC, the idle queues) cost the rings anything?
5. (Block R) Finding 56's unsettled point: mu_sq 2 x 2 at 58.95 Mpps with the SN in the MAC gave 137.3 and 152.4
   cycles a packet.

## Answer

| | mu_sq 2 x 4 | sw-sq 2 x 4 (stride) |
|---|---|---|
| Provisioning alone, 40 Mpps: busy cycles a packet | 261.3 > 263.2 (+1.9) | 291.3 > 293.5 (+2.3) |
| Switch runs with both switches complete, nothing lost or refused, both rings in step at the end | 8 of 8 | 8 of 8 |
| NIC update of the gate (µs): to RSS / to the ring | 5.8-7.2 / 4.1-4.7 | 5.9-7.2 / 4.2-5.1 |
| To RSS: the ring reported its drain, after the update (µs) | 41-66 | 29-34 |
| To the ring: lanes in step from the first packet; held (µs) | 4 of 4 in 8 runs; 43-55 | 4 of 4 in 8 runs; 49-56 |
| Flow reorders at ring > RSS, strict gate (4 runs) | 0 | 0 |
| Flow reorders at ring > RSS, fast gate, 20 Mpps (every response checked) | 172, 442 | 107, 65 |
| Flow reorders at RSS > ring, either gate (8 runs) | 0 | 0 |
| RSS mode, 20 and 50 Mpps over both groups | nothing lost, 4 of 4 | nothing lost, 4 of 4 |
| RSS mode entered at 70 Mpps (strict gate) | 134 and 139 packets lost at the switch, none in the 5 s after | 717 and 447, none after |

- **Both switches work in both engines.** 16 of 16 switch runs at 20 and 50 Mpps completed both steps with no
  packet lost or refused at the DUT, the ring's lanes resting after their reported drain, all 4 lanes in step from
  the first packet after the way back, the own queues released and both rings in step at the end.
- **The strict gate keeps every flow's order; the fast gate does not on the way to RSS.** Strict: 0 flow reorders
  in all 8 runs. Fast: 65 to 442 reorders in the second of ring to RSS, a flow stepping back 3 to 13 requests. The
  way back to the ring had 0 reorders with either gate. That fits the times: the ring's lanes hold their first
  packets 43 to 56 µs for their alignment, and the own queues were reported empty by then (after 21 to 22 µs in 13
  runs, as the hold ended in 3). At higher rates the fast gate's way back is not covered by this.
- **The order check at 50 Mpps is a sample.** The requester's receive side took 40 % of the responses there (see
  "The requester's receive side"). The check is complete at 20 Mpps, where the result is the same.
- **Entering RSS mode with the strict gate loses packets from about 35 Mpps a group.** At 70 Mpps over two groups
  the own queues were taken 68 to 93 µs (group 0) and 114 to 132 µs (group 1) after the NIC update; an own RX queue
  of 1024 descriptors fills in 117 µs at its 8.75 Mpps. 134 to 717 packets were lost in that second and none in the
  five seconds after. Which group lost them is not in the counters, so the cause is an inference from these times.
- **In RSS mode the group's flows went to its 4 cores in equal quarters** (25.0 % each in every run). The load is
  16 five-tuples with consecutive source ports per group, so this says the RSS pipe covers all four queues, not
  how real traffic spreads.
- **RSS mode's maximum was not searched.** About 70 Mpps over 8 cores ran without loss after the switch (86 % busy
  by the loop's count, 7 packets a burst).
- **Provisioning is nearly free:** +1.9 cycles a packet (mu_sq) and +2.3 (sw-sq) at 40 Mpps, under 1 %, with the
  gate pipes in the NIC and 8 more queue pairs idle.
- **Block R settles finding 56's point.** Four runs each at 58.95 Mpps: no decryption 126.4 to 127.1 cycles (mean
  126.7), SN in the MAC 136.8 to 137.6 (mean 137.1), so +10.4 cycles. The 152.4 of finding 56 did not come back.

## The agreed verdict, run by run

The run card had three layers. They are shown apart in the workbook because one of them failed for a reason
outside the DUT.

| Block | Runs | Base verdict (nothing refused or lost, rate reached) | The run's own criteria, without the matching | Requester matched at least 99.9 % |
|---|---|---|---|---|
| Smoke, 8 Mpps | 5 | 5 | 5 | 5 |
| K, 40 Mpps | 8 | 8 | 8 | 0 |
| S, 20 Mpps | 8 | 8 | 8 | 8 |
| S, 50 Mpps | 8 | 8 | 8 | 0 |
| T, 20 Mpps | 4 | 4 | 4 | 4 |
| T, 50 Mpps | 4 | 4 | 4 | 0 |
| T, 70 Mpps | 4 | 0 (DROP) | 4 | 0 |
| R, 58.95 Mpps | 8 | 8 | 8 | not used (`--work fixed:0`) |

By the criteria as agreed, 20 of the 44 campaign runs are OK and 24 are not: all 24 on the matching criterion, and
the 4 runs at 70 Mpps also on the base verdict.

## The requester's receive side

With two source addresses (one SA per group) every response returns to one of two requester lcores, the one whose
flow rule owns the address. Each takes 10.5 to 10.8 Mpps and drops the rest at its RX queue
(`rx_out_of_buffer`, 18.7 Mpps of 40).

| Offered (Mpps) | Requests matched (% of sent) | The order check |
|---|---|---|
| 8, 20 | 100.00 | complete |
| 40 (block K) | 52.8-54.9 | a sample |
| 50 (block S) | 39.6-40.7 | a sample |
| 50 (block T) | 34.1-35.1 | a sample |
| 70 (block T) | 11.5-21.3 | a sample |

- Every packet the DUT sent reached the requester's port (the two ports' counters are equal in all 44 runs), so
  the DUT's verdicts, cycles and switch times do not depend on this.
- The order check sees only the responses that were taken. A reorder it reports is real; a reorder among dropped
  responses is not seen. So "0 reorders with the strict gate" is proven at 20 Mpps and supported, not proven, at 50.
- The RTT at 40 Mpps and above (0.8 to 1.2 ms) is the wait in the requester's own RX queue (8192 descriptors at
  10.6 Mpps), not the DUT's. The workbook marks it "not valid". At 20 Mpps in RSS mode: p50 17 µs, p99 26-27 µs.
- I did not foresee this when I wrote the criterion: earlier `--work header` runs with two SAs were at 20 Mpps or
  below.

## What was built

- **Pipelines SDK** (the private copy `/homes/ofekdg/dpdk-eval/src-elastic`, `MUSQ_BUILD=o3el`):
  `DOCA_PIPELINES_RSS_QUEUES=P` gives every group a GATE pipe in front of its STEER pipe and an RSS pipe over the
  group's P own queues (IPv4 with UDP or TCP of the packet after the NIC's decap). The hash pipe and the buckets
  forward to the gate. `l3fwd_doca_pipelines_group_set_target(group, rss, &latency_ns)` re-points the gate's one
  entry in place.
- **PMD** (the same copy, unchanged since finding 54): `sq_grp_txqs=K`, the TX queues behind the groups are
  ordinary SQs.
- **App:** `--el-rss`, `--reconf <t>:rss=<g>` and `<t>:ring=<g>`. Every worker lcore has one more RX queue and an
  ordinary TX queue behind the groups' queues: a `Lane` with `plain` set, sent on without placement, held only by
  its own worker. The two switches are `el_ctl_to_rss` and `el_ctl_to_ring`
  ([src/elastic_ctl.hpp](../../../src/elastic_ctl.hpp)), built from the hand-over, MARK, ARM and SET_OFF commands
  of stages S1 and S2:
  - ring to RSS: (fast gate: the cores take their own queues first) the gate turns, the ring's lanes are marked,
    report their drain and are released to nobody; (strict gate: the cores take their own queues only then).
  - RSS to ring: the lanes are acquired and armed, the gate turns, the own queues are marked; the lanes get their
    common offset when all of them reported a first packet (strict: and the own queues are empty); the own queues
    are released once empty.
- **Requester:** a per-flow order check from the request ids of the matched responses
  (`flow_order` in [src/requester.cpp](../../../src/requester.cpp); rows "Flow reorders", "Flow gap pkts", "Flow
  max back"). It is what checks order behind the NIC's decap, where no ESP SN returns.
- **Model test** (`test/model/el_model.cpp`, part 3): the same two switch sequences against a model of the NIC and
  the rings, 5 cases, also under ThreadSanitizer; passes with the rest of the suite.

## Setup

- danger51 = DUT (ConnectX-9 `0000:17:00.1`), danger50 = requester with 8 lcores and NIC ESP encapsulation; hosts
  as restored at 13:20, the machine-check poll off; preflight clean; nobody else on the hosts, no VF.
- `MUSQ_BUILD=o3el`, `--doca-mode esp_rr --musq-groups 2 --pkts-per-wqe 1 --rxd 1024 --main-lcore 18`,
  `--devargs mu_sq_comp_n=128` (mu_sq also `--db-wqes 128`), `--hash-probe 1.1.1.1+2:2.2.2.2`.
- Traffic: two NIC-ESP SAs from 1.1.1.1 and 1.1.1.2, one per group, 4 requester lcores each, source ports
  1025-1040, `--frame-size 162` on the wire (128 B wrapped). The NIC sees 16 five-tuples a group; the requester
  checks the order of 64 (lcore, port) sequences a group.
- Cases: `musq2x4`, `swsq2x4s` (two rings of 4 lanes, lcores 14,16,20,...,30, `--txd 16384`); block R `musq2x2`
  (lcores 20-26, `--txd 8192`).
- Variants, all but `hdr` with
  `--elastic --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300 --esp-decap nic --sn-source mac`:

| Variant | Added options | Meaning |
|---|---|---|
| ring | none | the rings as in finding 56 |
| prov | `--el-rss` | the gates and the own queues exist, no switch |
| swf | `--reconf 4:rss=0,9:ring=0 --el-gate fast` | group 0 to RSS at 4 s and back at 9 s; group 1 stays |
| sws | `--reconf 4:rss=0,9:ring=0 --el-gate strict` | the same with the strict gate |
| rss | `--reconf 0.5:rss=0,0.5:rss=1 --el-gate strict` | both groups in RSS mode from 0.5 s on |
| hdr | none, and no `--esp-decap nic --sn-source mac` | block R's reference: no decryption |
| mac | none | block R: the same as ring |

- `--work header` in blocks K, S, T (the DUT marks the responses, so the requester can match them);
  `--work fixed:0` in block R, as in finding 56.

## Method

- Fixed rates, a fresh DUT for every run, 1 s warm-up then 7 s (14 s for the switch runs), block by block.
- Base verdict of finding 35's harness: TX refused, RX lost (with the NIC's buffer discards), offered rate under
  98 % of the target; steady 1 s windows; 2 stray frames allowed.
- The run's own criteria are in `run_one` of `s3.py` and in the run card's item 3.
- Times of a switch are the main lcore's TSC readings, printed in the log line of the step.
- Flow reorders a second come from the requester's 1 s tables; second 1 is its first after the warm-up, and a step
  at t s falls in second t.

| Block | Cases | Variants | Mpps | Length | Runs |
|---|---|---|---|---|---|
| Smoke | musq2x4, swsq2x4s | prov, sws, swf, rss, sws | 8 | 7 or 14 s | 5 |
| K | both | ring, prov | 40 | 7 s | 8 |
| S | both | swf, sws | 20, 50 | 14 s | 16 |
| T | both | rss | 20, 50, 70 | 7 s | 12 |
| R | musq2x2 | hdr, mac | 58.95 | 7 s | 8 |

Run times: rebuilds 22:35-22:38, smoke 22:38-22:41 (5 of 5 pass, none rerun), campaign 22:41-23:00.

## Results

### Block K: provisioning alone (40 Mpps, 2 runs each)

| Case | Variant | Busy cycles a packet, the runs | CPU busy (%) | Packets an RX burst |
|---|---|---|---|---|
| mu_sq 2 x 4 | rings only | 261.4 / 261.2 | 54.6 | 5.17 / 5.18 |
| mu_sq 2 x 4 | RSS provisioned | 263.2 / 263.1 | 55.0 | 5.09 / 5.09 |
| sw-sq 2 x 4 | rings only | 291.0 / 291.5 | 60.8 | 5.57 / 5.54 |
| sw-sq 2 x 4 | RSS provisioned | 293.7 / 293.4 | 61.3 | 5.46 / 5.47 |

All 8 runs: nothing refused or lost, both rings in step at the end, no late or foreign packet, 0 flow reorders
among the matched responses.

### Block S: the two switches (one value per run; µs)

| Case | Gate | Mpps | To RSS: NIC update | Own queues taken, before (-) or after (+) the update | Ring drained after the update | To the ring: NIC update | Lanes in step | Lanes held | Own queues empty after the update |
|---|---|---|---|---|---|---|---|---|---|
| mu_sq | fast | 20 | 7.0 / 6.3 | -4.4 / -4.4 | 41.8 / 41.7 | 4.1 / 4.6 | 4 of 4 / 4 of 4 | 45.6 / 43.1 | 21.4 / 21.5 |
| mu_sq | strict | 20 | 7.2 / 5.8 | +45.6 / +46.9 | 43.1 / 44.3 | 4.2 / 4.3 | 4 of 4 / 4 of 4 | 45.8 / 53.1 | 21.5 / 21.5 |
| sw-sq | fast | 20 | 7.1 / 6.4 | -6.3 / -4.2 | 32.1 / 28.7 | 4.8 / 4.2 | 4 of 4 / 4 of 4 | 49.4 / 52.9 | 21.5 / 53.0 |
| sw-sq | strict | 20 | 6.4 / 5.9 | +34.0 / +34.7 | 31.2 / 32.8 | 4.7 / 4.4 | 4 of 4 / 4 of 4 | 53.5 / 55.8 | 21.6 / 21.9 |
| mu_sq | fast | 50 | 6.4 / 7.0 | -4.9 / -5.7 | 51.1 / 49.3 | 4.3 / 4.7 | 4 of 4 / 4 of 4 | 47.7 / 51.4 | 21.6 / 51.6 |
| mu_sq | strict | 50 | 6.5 / 6.8 | +68.3 / +43.3 | 65.8 / 41.0 | 4.3 / 4.4 | 4 of 4 / 4 of 4 | 54.5 / 50.2 | 21.6 / 21.6 |
| sw-sq | fast | 50 | 7.0 / 7.2 | -6.1 / -9.9 | 33.8 / 31.4 | 4.7 / 5.1 | 4 of 4 / 4 of 4 | 52.3 / 54.0 | 21.5 / 54.2 |
| sw-sq | strict | 50 | 6.3 / 7.2 | +33.4 / +33.5 | 30.4 / 31.0 | 4.4 / 4.9 | 4 of 4 / 4 of 4 | 51.4 / 54.5 | 21.7 / 21.6 |

| Case | Gate | Mpps | Flow reorders, ring > RSS | Flow reorders, RSS > ring | Furthest step back (requests) | RX lost / TX refused at the DUT, whole run | Responses checked (% of sent) |
|---|---|---|---|---|---|---|---|
| mu_sq | fast | 20 | 172 / 442 | 0 / 0 | 7 / 13 | 0 / 0 | 100 |
| mu_sq | strict | 20 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 100 |
| sw-sq | fast | 20 | 107 / 65 | 0 / 0 | 6 / 3 | 0 / 0 | 100 |
| sw-sq | strict | 20 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 100 |
| mu_sq | fast | 50 | 143 / 131 | 0 / 0 | 12 / 9 | 0 / 0 | 40.1 / 39.9 |
| mu_sq | strict | 50 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 40.1 / 39.6 |
| sw-sq | fast | 50 | 94 / 65 | 0 / 0 | 10 / 9 | 0 / 0 | 40.6 / 40.4 |
| sw-sq | strict | 50 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 40.7 / 40.5 |

- No reorder in any second outside the one of the switch to RSS, in any run.
- Forwarded before, in RSS mode and after is the offered rate in every run (20.0 and 50.0 Mpps).
- In RSS mode each core of group 0 received 25.0 % of the group's packets on its own queue.
- A switch to RSS leaves 128 empty slots on each of the ring's lanes (the drain pad); the way back posted 0 to 3
  more.
- In three fast-gate runs the own queues' drain was seen only as the lanes' hold ended (52 to 54 µs after the
  update, the hold's length in those runs) instead of after 21 to 22 µs. The cause was not examined.

### Block T: both groups in RSS mode (2 runs each)

After the switch both builds run the same path (ordinary SQs), and their numbers agree.

| Build | Mpps | Base verdict | RX lost in the second of the switches | RX lost in the 5 s after | Own queues taken after the update: group 0, group 1 (µs) | Busy cycles a packet | CPU busy (%) | Packets an RX burst |
|---|---|---|---|---|---|---|---|---|
| mu_sq 2 x 4 | 20 | 2 of 2 | 0 / 0 | 0 / 0 | 43, 42 / 41, 41 | 401.6 / 401.2 | 41.9 | 1.92 / 1.91 |
| mu_sq 2 x 4 | 50 | 2 of 2 | 0 / 0 | 0 / 0 | 43, 60 / 40, 45 | 289.4 / 290.5 | 75.7 | 4.24 / 4.23 |
| mu_sq 2 x 4 | 70 | 0 of 2 | 134 / 139 | 0 / 0 | 75, 123 / 68, 114 | 237.2 / 236.1 | 86.0 | 7.03 / 6.94 |
| sw-sq 2 x 4 | 20 | 2 of 2 | 0 / 0 | 0 / 0 | 36, 32 / 34, 32 | 404.8 / 392.6 | 41.6 | 1.88 / 2.01 |
| sw-sq 2 x 4 | 50 | 2 of 2 | 0 / 0 | 0 / 0 | 36, 35 / 35, 33 | 289.5 / 289.1 | 75.5 | 4.22 / 4.25 |
| sw-sq 2 x 4 | 70 | 0 of 2 | 717 / 447 | 0 / 0 | 93, 132 / 85, 122 | 235.7 / 233.9 | 85.5 | 6.94 / 6.79 |

- The loss at 70 Mpps is counted as `rx_out_of_buffer` (an RX queue without free descriptors), in the second in
  which the two groups switched. In the five seconds after, about 70 Mpps passed with nothing lost.
- At 70 Mpps the generator reached 69.6 to 70.0 Mpps (99.4 % or more of the target).
- Cycles a packet fall with the rate as the bursts grow (1.9, 4.2 and 7.0 packets a burst).
- At the same 6.25 Mpps a core, a core in RSS mode was 75.6 % busy by the loop's count (290 cycles a packet). A
  core on a mu_sq lane was 54.7 % busy (group 1's cores in block S at 50 Mpps, about 210 cycles) and on a sw-sq lane
  63 to 65 %. RSS mode had fewer packets a burst (4.2; the block S runs as a whole 6.8 to 7.3). Whether the
  own-queue path costs more or only the burst pattern differs was not measured, and the busy share is not a
  capacity measure (finding 51).

### Block R: finding 56's point again (mu_sq 2 x 2, 58.95 Mpps, work 0 ns, 4 runs each)

| Variant | Busy cycles a packet, the runs | Mean | CPU busy (%) | Finding 56 |
|---|---|---|---|---|
| No decryption | 126.8 / 127.1 / 126.4 / 126.5 | 126.7 | 77.8-78.2 | 125.5 |
| NIC decap, SN + SPI in the MAC | 136.9 / 136.8 / 137.6 / 136.9 | 137.1 | 84.2-84.7 | 137.3 and 152.4 |

All 8 runs pass, both rings in step, no late or foreign packet.

## Deviations from the run card

1. **The matching criterion failed in all 24 runs at 40 Mpps and above** for the reason in "The requester's
   receive side". Nothing was changed during the run; the runs are reported as they came out, with the three layers
   of the verdict apart.
2. **The order check at 50 Mpps covers 40 % of the responses,** and the RTT at 40 Mpps and above is not the DUT's.
3. **"64 flows a group" in the run card was wrong:** the NIC sees 16 five-tuples a group, sent by 4 lcores each.
4. **Block T cannot separate RSS mode's capacity from the way into it:** its 70 Mpps point fails on the switch at
   0.5 s, not on the mode.
5. The DUT forms were dry-run on the dev build before the go and again on the rebuilt variant after it, as
   announced.
6. No smoke form was rerun, no firmware reset was needed. The highest SQN is now 0x7a41, so the next campaign will
   need the gated reset early.

## Open

- **Order across the switch at 50 Mpps with every response checked.** It needs a requester whose receive side
  takes 50 Mpps with two SAs, for example responses spread by RSS over its 8 lcores (`--rx-steer rss`; not tried
  with `--src-ips` here).
- **The strict gate's hold against the own RX queue's depth.** Entering RSS mode above about 30 Mpps a group needs
  either deeper own RX queues than 1024 or a shorter wait. Not tried.
- **RSS mode's maximum,** and with it the comparison "ring against RSS" that stage S4's policy needs.
- **RSS over fewer of a group's cores** (the plan's `RSS_g,c`) is not built.
