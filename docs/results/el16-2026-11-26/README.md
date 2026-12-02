# 16 cores: mu_sq 4x4 and sw-sq 4x4 in the elastic design against RSS 16, through NAT and LB (2026-11-26)

Finding 62 in [docs/musq-investigation.md](../../musq-investigation.md). Workbook:
[el16-2026-11-26.xlsx](../el16-2026-11-26.xlsx):
- **Summary:**
  - 1. order, the three maxima, cores at the end, start-up loss, RTT and CPU, per block and case;
  - 2. the maximum;
  - 3. the strict maximum.
- **Max:** a table and a bar chart per mix.
- **Load:** per block: forwarded, reorders, late drops and cores against offered, with native charts.
- **Runs.**

Harness:
- [harness/e16.py](harness/e16.py) (`plan | dry | preflight | pick | smoke | run`). It is order-cmp's `ocmp.py` with
  these cases and mixes, a LATE gate and the elastic columns. It imports finding 36's
  [campaign.py](../trace-nat-2026-11-07/harness/campaign.py).
- [harness/build_xlsx.py](harness/build_xlsx.py) builds the workbook and the plots.

Data:
- `runs.csv`: one row per run, the pick and the smoke included;
- `raw/`: every run's DUT log, DUT stats CSV and requester log, 404 MB;
- `night.out` and `e16.log`: the run log;
- `sweep.log` and `fw-resets.log`: the firmware resets;
- `state.json`: the pick;
- `dry.txt`: the `--dry-run` of all 30 command forms;
- `run-card.md`: the request and run card, written before the first run;
- `builds.txt`: the commits, the binaries' and library's sha256, the firmware.

![Maximum per mix and work](plot.png)

![The elastic cases' cores at the end of each run, against the offered rate](plot-cores.png)

![The trace: packets the rings drop as late, against the offered rate](plot-late.png)

`plot-detail.png` shows order per block; `plot-load.png` shows forwarded and reorders against offered.

## Question

On 16 cores, what does each design carry without loss, and does it keep every connection's order?

- **The designs:**
  - mu_sq 4x4 and sw-sq 4x4 in the elastic design, as the user defined it: "4 groups with 4 lanes each. If a
    group is not loaded, only one core should serve it. If it gets loaded, more cores should join."
  - RSS on 16 cores.
- **The traffic:** 2 heavy flows (128 B and 1024 B) and the MAWI trace, through NAT and through Maglev LB. On the
  user's answer, a 4-heavy-flow mix was added, at both sizes.
- **Also:** how many cores does the elastic design use?

The user went to sleep at about 02:00 with "I won't be able to approve. Keep going as much as you can". The run card
was written into `run-card.md` before the first run and the night ran without a "go" (deviation a).

## Answer

The maximum without loss, in Mpps, under the steady rule of the run card. A run fails on TX refusals, RX misses or
NIC buffer discards, **late drops** (counted this time, on the user's answer), or GEN. "≥" means the generator was
the limit.

| Mix, NAT / LB | mu_sq 4x4 elastic | sw-sq 4x4 elastic | RSS 16 |
|---|---|---|---|
| 2 heavy flows, 128 B | ≥ 64 (68 passed once) / 70, **in order 64 / 64** | 68 / 70, **in order 64 / 64** | 36 / 52 |
| 2 heavy flows, 1024 B | 23.5 / 23 | 23.5 / 23 | 22.5 / 22.5 |
| 4 heavy flows, 128 B | 68 / 68 | 68 / 68 | 72 / ≥ 76 |
| 4 heavy flows, 1024 B | 25 / 25 | 25 / 25 | 24.5 / 24.5 |
| MAWI trace over 4 SAs | **none**: late drops at every rate down to 2 Mpps | **none** (the same) | ≥ 60 / ≥ 60 (RSS on the inner flows; strict 36 with NAT) |

The cores the elastic policy gave each group by the end of the run at the maximum. RSS 16 always polls 16 cores; on
the heavy flows only 2-5 of them receive.

| Mix | mu_sq 4x4 | sw-sq 4x4 |
|---|---|---|
| 2 heavy flows, 128 B | 4/4/1/1 = 10 cores | 4/4/1/1 = 10 |
| 2 heavy flows, 1024 B | 2/2/1/1 = 6 | 2/2/1/1 = 6 |
| 4 heavy flows, 128 B | 2/2/2/2 = 8 | 2/2/2/2 (once 2/2/2/4) = 8-10 |
| 4 heavy flows, 1024 B | 1/1/1/1 = 4 | 1/1/1/1 = 4 |
| the trace (all failed) | 1-2 a group, 4-7 | 1-2 a group, 4-7 |

- **Order holds below the maximum, except at the top of the 2-flow ladders, where the elastic start costs it.**
  - 242 ring runs at or below their maximum passed the steady rule. 232 of them reordered nothing; so did every
    RSS run.
  - The other 10 are the rings' runs at 68-70 Mpps with 2 flows: the top of their 2-flow maxima. Each reordered
    29-60 M packets: 31-75 % of its matched responses (a ~20 % sample at these rates), up to
    16,722 places back.
    - while the cores came in at the start, the ring refused 7,000-255,000 packets;
    - the guard tripped on 4-8 lanes;
    - the ring placed by fill count for the rest of the run.
  - With 2 flows, both rings are therefore in order only up to **64 Mpps**, against the 68-70 they carry without
    loss.
  - Finding 61's static 2x4 rings (4 cores from the start) were in order up to 68 there.
  - Elsewhere the rings reorder only above their maxima, once their TX side refuses: at 24 Mpps at 1024 B and in
    the overload points.
  - RSS never reorders.
  - With 4 flows the rings stop on RX discards instead, with no refusals. Nothing is reordered there, even in
    overload.
- **Two heavy flows: the rings carry 1.2-1.8 times RSS 16 in order at 128 B, on 10 cores.**
  - The rings reach 64 in order (68-70 without loss) against RSS's 36 with NAT and 52 with LB.
  - The 2 flows feed 2 of the 4 rings. The policy gives those 2 groups 4 cores each, and the 2 idle groups keep
    1 core each.
  - RSS 16 puts each flow on one core: its 14 other cores do nothing.
- **Four heavy flows: RSS on 4 cores beats 4 rings on 8-16 cores** (72 and ≥ 76 against 68).
  - The rings stop at about 69 Mpps on NIC receive-buffer discards (`nic_discards`). Their busiest core is 41-63 %
    busy, even after the policy has turned on all 16 cores at 70-72.
  - So the limit is on the NIC's side for ESP, not the cores. The same ceiling appears with 2 flows on 2 rings
    (finding 61: 68-72). Plain RSS without ESP passes it.
- **At 1024 B every design sits at the DUT's PCIe link: 22.5-25 Mpps,** as in finding 44.
  - The rings use 4-6 cores for it.
  - RSS 16 uses 2 cores (2 flows) and 4 cores (4 flows).
- **The trace: the rings have no lossless rate at all.**
  - Both rings drop late at every measured rate:
    - mu_sq: 9.9 % at 32 Mpps, 6.0 % at 24, 2.1 % at 16, 0.31 % at 8, 0.02 % at 4, 0.001 % at 2;
    - sw-sq: 7.5 % at 28, 5.5 % at 24, 1.8 % at 16, 0.13 % at 8, 0.005 % at 4, 0.0004 % at 2.
  - With 4 SAs (3-4 requester lcores each) the share is lower than finding 61's 2 SAs (7 lcores each): 9.9 against
    13.2 % at 32 Mpps.
  - It still rises with the total rate, and it is never zero. sw-sq drops 2-4 times fewer at 4-8 Mpps, which
    finding 61 (≥ 28 Mpps only) could not see.
  - RSS on the inner flows carries ≥ 60 Mpps in order. The cause of the disorder is still open: the next step is
    M7 (below).
- **The elastic start costs packets.**
  - Every run starts at its target rate on 1 core a group. The policy adds the second core after a median 0.10 s
    (574 steps), but the fourth only at 0.64 s: after a core step a group waits `cool_s` = 0.5 s
    (`src/elastic_policy.hpp:59`).
  - At the 2-flow rates a 2-core group cannot carry its ring's load, so each run loses 1.8-23.6 M packets in its
    first 0.6 s. The 4-flow runs lose up to 4.4 M; at 1024 B, 0.3 M at most.
  - The steady windows are clean. The whole run is lossless only where 1-2 cores suffice:
    - 2 flows at 128 B: never;
    - 4 flows: up to 40-48 (sw-sq with LB: never);
    - 1024 B: up to 18-25.
  - At 68-70 Mpps with 2 flows the start also costs order (above).
- **mu_sq against sw-sq: equal maxima everywhere.**
  - At 128 B sw-sq's busiest core is 6-12 points busier at the same maximum (H2-nat 88 against 77 %). At 1024 B the
    two are within 3 points.
  - At 1024 B mu_sq's RTT is twice sw-sq's (p50 115 against 62 µs, 4 flows), as in finding 61 (`--db-wqes 128`).

## Setup

- **Hosts.**
  - DUT danger51: ConnectX-9 `0000:17:00.1`, firmware 82.48.0455.
  - Requester danger50.
  - Host state as restored on 2026-11-23 (no reboot since); the preflight checked the governor on all 17 DUT CPUs,
    pause frames, the MCE poll, VFs and the other user.
- **Build.** One build, `MUSQ_BUILD=o3el` at 1 packet a WQE (the configuration of record), the same binaries as
  finding 61 (`builds.txt`: musq-testapp a4115cf, prom-dpdk `elastic-layout` da25c743db).
- **DUT cores.** 16 worker lcores 0, 2 … 30: every CPU of the NIC's NUMA node, as MUSQ2x8 in findings 30 and 33. The
  main lcore is 31, on the other node.
- **Cases.** Every DUT line starts with `MUSQ_BUILD=o3el scripts/run.sh --stats-interval 1 --stats-csv <csv>
  --main-lcore 31 --lcores 0,2,...,30`.

| Case | DUT options |
|---|---|
| mu_sq 4x4 elastic | `--doca-mode esp_rr --musq-groups 4 --group-hash src --pkts-per-wqe 1 --rxd 1024 --txd 16384 --devargs mu_sq_comp_n=128 --db-wqes 128 --hash-probe 1.1.1.1+16:2.2.2.2 --buckets 64 --elastic --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300 --esp-decap nic --sn-source mac --elastic-start 1,1,1,1 --el-policy` |
| sw-sq 4x4 elastic | the same with `--sw-sq 4 --sw-sq-stride` in place of `--db-wqes 128` |
| RSS 16 | `--doca-mode none --musq-group 0 --pkts-per-wqe 1 --rxd 1024 --txd 4096 --rx-burst 64 --tx-burst 64` |
| RSS 16 inner (the trace) | the same with `--doca-mode esp_rss --esp-decap nic` |

  - **The work on every line:**
    - NAT and LB: `--nf nat|lb --nf-pop-file heavy1-nat-2026-11-13/nat-table.dst` on the heavy flows, the trace's
      `mawi-20261001.dst` on the trace.
    - `--work header` on the heavy flows (the order check); `--work fixed:0` on the trace.
  - **The policy** (finding 59, `--el-policy` without `--el-rss`) only adds cores. It moves a flow only to a group
    that is off, and none was off, so it made only core steps: 0 elastic errors in 398 ring runs.
- **Traffic.**
  - Every requester line ends `--rxd 8192 --rx-burst 512 --tx-burst 512 --warmup 1 --duration 7 --rps
    <rate/lcores>`.
  - The sources come from the pick: A 1.1.1.3, B 1.1.1.7, C 1.1.1.1, D 1.1.1.2. They land in groups 0, 1, 2, 3 and
    on RSS 16 cores 15, 1, 2, 4.

| Mix | Requester | RSS 16 (plain UDP) | Rings, RSS 16 inner (ESP, one SA a source) |
|---|---|---|---|
| H2 / H2k: 2 heavy flows, 128 / 1024 B | 8 lcores | `--traffic udp --rx-steer rss --src-ips A×4,B×4 --frame-size 128 or 1024 --dst-ip 2.2.2.2 --sport 1025 --dport 12345` | `--traffic esp --esp-encap hw --src-ips A,B --frame-size 162 or 1058 ... --rx-steer rss --devargs mprq_en=1,rxqs_min_mprq=1` |
| H4 / H4k: 4 heavy flows | 8 lcores | the same with A×2,B×2,C×2,D×2 | the same with A,B,C,D |
| R: MAWI trace | 14 lcores | (none: the trace requester sends only ESP) | `--traffic esp --esp-encap hw --esp-sa lcore --src-ips <CDAADBACCBDDBC as A-D> --frame-size 162 --tx-trace mawi-20261001.trc --trace-sizes fixed` |

  The trace's 14 lcores are split in the best 4-way split of their packet shares: 24.5 / 23.1 / 26.6 / 25.9 % for
  A-D.

## Method

- **Load.** The method of finding 61 (order-cmp-2026-11-25), applied per (mix, work) block and case:
  - a step-up ladder from 0.6 times the expected maximum (0.8 at 1024 B) by about 8 % of it, 2 runs a rate, until
    both runs at a rate fail or the generator falls short;
  - step down if the start fails both;
  - 2 runs half a step below the first failing rate;
  - one rerun of an isolated failure;
  - the overload points at 1.25 and 1.5 times the first failing rate.
- **Verdict.** Steady 1 s windows at ≥ 98 % of the top offered rate, with the first and last dropped. A run passes
  with:
  - nothing refused at TX;
  - nothing missed at RX and no NIC buffer discard (> 2 strays);
  - **no packet dropped late by the rings' SN placement (> 2)**;
  - an offered rate ≥ 98 % of the target.

  The maximum is the highest rate at which both runs passed. The strict maximum ends at the first failure below
  it. The whole-run maximum also needs nothing lost over the whole run, start-up included.
- **Order.** The requester's per-connection check, measured, not a gate. Order "at or below the maximum" counts
  every run there that passed the steady rule. Finding 61 counted only runs that lost nothing over the whole run;
  here every 2-flow ring run loses at its start, by design.
- **Counts.**
  - The night: 02:22-04:52, 595 runs (438 ladder, 52 step-down, 52 refine, 1 rerun, 52 overload).
  - 3 gated firmware resets for the SQN guard (02:44, 03:47, 04:48); 4 groups use 0x140-0x1c1 SQ numbers a start.
  - Before the night: 5 pick runs and a smoke of 21 runs at 3 Mpps, all passed. Every group stayed on 1 core.
    Late drops: 282-1,473 on the trace, 0 elsewhere.

## Deviations

From the run card (`run-card.md`):

- **a.** No "go": the user's message waived the confirmation for this test.
- **b.** The 4-flow mix (H4, H4k) was added on the user's answer.
- **c.** The trace runs over 4 SAs, one a group (3-4 requester lcores each), instead of finding 61's 2.
- **d.** RSS on the trace is RSS 16 inner, behind the decryption.
- **e.** The verdict counts late drops (the user's answer).
- **f.** The main lcore is on CPU 31.
- **g.** The 1024 B ladders start at 0.8 of the expected 22.5.
- **h.** The elastic cases start every run on 1 core a group. The whole-run columns show what the policy's reaction
  costs.
- **i.** No user was there to answer. Nothing hit the stop rules: no smoke failed, no block stopped, there was no
  host problem.

Found in the analysis:

- **j.** Order at or below the maximum counts the steady-passing runs (see Method), not only the whole-run-clean
  ones. Order is measured, not a gate, as agreed. The workbook adds a "max in order" column: the highest rate at
  which both runs passed and reordered nothing. It differs from the maximum only on the rings with 2 flows at
  128 B.
- **k.** `plot.png` is the maximum per mix and `plot-detail.png` the order: the reverse of finding 61's names,
  following the template's "plot.png = the first chart".

## Open

- **The cause of the trace's SN disorder (M7).** Now known:
  - it falls with fewer requester lcores per SA;
  - it falls with the total rate;
  - it is a little higher on mu_sq than on sw-sq at low rates.

  The tests that would separate the requester from the DUT's NIC: the tunnels mix with 14 requester lcores, the
  trace with 1 lcore per SA, and `--rx-record` of a lane's arrival order.
- **The policy's start.** `cool_s` = 0.5 s between core steps costs a 2-flow ring up to 24 M packets in its first
  0.6 s. At 68-70 Mpps its refusals also trip the guard, and the ring is reordered for the rest of the run (the
  policy's realign after a quiet second did not restore order within these 7 s runs). A group that loses packets could take the core count its load needs in one step, or the cool-down could be
  shorter for growth.
- **The rings' ESP receive ceiling (~69 Mpps at 162 B)**, which 16 cores do not lift. RSS on 4 plain cores passes
  it.
- **mu_sq's RTT under `--db-wqes 128`** (method.md (f)).
