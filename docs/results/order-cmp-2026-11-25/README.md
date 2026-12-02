# All designs compared: packet order first, then throughput, with synthetic and real work (2026-11-25)

Finding 61 in [docs/musq-investigation.md](../../musq-investigation.md). Workbook:
[order-cmp-2026-11-25.xlsx](../order-cmp-2026-11-25.xlsx):

- **Summary:**
  - 1. order and the maxima per block and case, with RTT, CPU and work cycles at the maximum;
  - 2. the maximum under the agreed rule;
  - 3. the strict maximum.
- **Max:** a table and a bar chart per mix.
- **Load:** per block, forwarded, reorders and late drops against the offered rate, with native charts.
- **Runs:** every run.

Harness:
- [harness/ocmp.py](harness/ocmp.py) (`plan | dry | preflight | pick | smoke | run`) imports finding 36's
  [campaign.py](../trace-nat-2026-11-07/harness/campaign.py) for the host plumbing (the SQN guard, the firmware reset,
  report parsing);
- [harness/build_xlsx.py](harness/build_xlsx.py) builds the workbook and the plots.

Data:
- `runs.csv`: one row per run, the pick and the smoke included;
- `raw/`: the DUT log and stats CSV and the requester log of every run, 620 MB;
- `night.out` and `ocmp.log`: the run log;
- `sweep.log` and `fw-resets.log`: the firmware resets;
- `state.json`: the pick;
- `dry.txt`: the `--dry-run` of all 100 command forms;
- `host-changes.log`;
- `builds.txt`: the commits, the sha256 of every binary and library, the firmware.

![Per-connection order per block](plot.png)

![Maximum per mix and work; on the trace the rings' bars are hatched because they drop packets late](plot-detail.png)

![The trace: packets the rings drop as late, against the offered rate](plot-late.png)

`plot-load.png` shows forwarded and reorders against offered, one panel pair per block.

## Question

Which design keeps packet order, and which carries the most traffic without loss? Order matters most, then
throughput. The designs are mu_sq, the software-shared SQ (sw-sq, stride), the best distributor (counted both ways,
1+7 and 1+8 cores), RSS, and RSS on the inner flows behind the NIC's decryption. They are compared:

- with synthetic work (none, 1 µs fixed, bimodal, exponential) and with real network functions (NAT and Maglev LB);
- under three kinds of traffic: two heavy flows, two tunnels of many connections, and the MAWI trace.

## Answer

The maximum without loss, in Mpps, under the rule agreed for the night (steady windows: nothing refused at TX,
nothing missed at RX, no NIC buffer discard). "≥" means the generator was the limit.

| Block | mu_sq 2x4 | sw-sq 2x4 | dist 1+7 | dist 1+8 | RSS 8 | RSS 8 inner |
|---|---|---|---|---|---|---|
| H: 2 heavy flows, no work | 68 | 72 | 29 | 30 | 64 (2 cores used) | |
| H, NAT | 68 | 68 | 29 | 29 | 35 | |
| H, LB | 68 | 68 | 28 | 30 | 52 | |
| H, bimodal 0/10 µs (mean 0.5) | 12 | 12.5 | 10 | 10 | 3.38 | |
| H, exponential 1 µs | 7.5 | 7.5 | 7.25 | 8 | 1.95 | |
| H, 1 µs fixed | 7.25 | 7.25 | 7.25 | 8.25 | 1.85 | |
| T: 2 tunnels x 256 connections, no work | 68 | 68 | 29 | 29 | ≥ 68 | ≥ 72 |
| T, NAT | 72 | 72 | 28 | 29 | ≥ 64 | ≥ 80 |
| T, LB | 72 | 68 | 29 | 29 | ≥ 64 | ≥ 72 |
| T, bimodal | 12 | 12 | 10 | 10.5 | 13 | |
| T, exponential 1 µs | 7.5 | 7.5 | 7.25 | 8.25 | 7.5 | |
| T, 1 µs fixed | 7.25 | 7.25 | 7.25 | 8.25 | 7.25 | |
| R: MAWI trace over 2 SAs, no work | 48, **19 % dropped late** | 36, **15 % late** | | 26 | | ≥ 64 |
| R, NAT | 60, **23 % late** | 36, **15 % late** | | 27 | | ≥ 60 |
| R, LB | 52, **21 % late** | 40, **17 % late** | | 27 | | ≥ 56 |

Reorders per million matched responses: the runs at or below each case's maximum, then the runs above it
(the failing ladder rates and the overload points at 1.25 and 1.5 times the first failing rate):

| Block | mu_sq 2x4 | sw-sq 2x4 | dist 1+7, 1+8 | RSS 8, RSS 8 inner |
|---|---|---|---|---|
| H, no work / NAT / LB | 0; over: 494,562-590,865 | 0; over: 465,079-698,138 | 0; over: 0 | 0; over: 0 |
| T, no work / NAT / LB | 0; over: 126,527-199,953 | 0; over: 77,621-161,414 | 0; over: 0 | 0; over: 0 |
| R, no work / NAT / LB | 0; over: 57,107-104,838 | 0; over: 0-36,028 | 0; over: 0 | 0; over: 0 |
| H and T, bimodal / exponential / 1 µs | 0; over: 0 | 0; over: 0 | 0; over: 0 | 0; over: 0 |

- **At or below its maximum, no design reordered a single connection, in any of the 15 blocks.**
  - That covers every run that lost nothing: 1,144 runs.
  - On the heavy flows at high rates the check is a sample: 25-33 % of the responses are matched (deviation d).
- **Under overload only the rings reorder, and only where their TX side is the limit.**
  - Two rings carry about 72 Mpps. At the first burst a ring refuses, the overload guard trips on all 8 lanes and
    placement falls back to fill count.
  - Above that point 8-74 % of the sampled responses arrive out of order; on the heavy flows a packet comes up to
    7,060 places late.
  - The guard trips in every such run (8 trips). In H-w0 at 72 Mpps, one run of two refused 832,274 packets and
    reordered 28 M.
  - With µs work the cores are the limit instead. The rings then lose at RX, the SN placement fills the gaps, and
    order holds under overload too (0 in 92 runs above the maximum).
  - The distributor and RSS never reordered, overloaded or not.
- **On the trace the rings keep order only by dropping 11-25 % of the packets as late, and no gate caught it.**
  - Both rings, at every measured rate (28-64 Mpps), drop packets that reach their lane after the lane has moved
    past their SN. The DUT counts them as "SN late dropped"; the requester counts them as lost requests and flow gaps.
  - The share rises with the rate, and mu_sq and sw-sq drop the same share at the same rate: 13.2 / 13.3 % at
    32 Mpps, 16.6 / 16.7 % at 40, 24.7 % at 64 (mu_sq). That makes the arriving SN order the cause, not the TX design.
  - At the smoke's 3 Mpps the share was 0.006 %, which the smoke's check (matched within 1/10,000) let through.
  - The agreed verdict does not count these drops, so the trace's ring maxima above are not lossless. They are
    marked in every table and hatched in the plot.
  - Heavy flows and tunnels, through the same SAs and pipeline, show none: 0 late drops in 580 ring runs, offered up to
    108 Mpps.
  - Findings 36 and 41-43 saw the same trace reorder 2-6 % within flows with recovery off. That is very likely the
    same disorder, which SN-indexed placement now turns into loss. The cause is open (below).
- **Throughput, heavy flows (H):**
  - Two flows give RSS only two of its eight cores:
    - with µs work mu_sq carries 3.6-3.9 times as much (12 / 7.5 / 7.25 against 3.38 / 1.95 / 1.85);
    - with NAT 1.9 times (68 against 35), with LB 1.3 times (68 against 52);
    - with no work, one RSS core forwards 32 Mpps, and the 4-times-larger mu_sq gains only 6 % (68 against 64).
  - The rings (68-72) are bounded by the TX side of two rings, and so are equal to each other.
  - The distributor stops at its master's 28-30 Mpps without work. With µs work it does as well as the rings
    counted on equal total cores (dist 1+7 = 7.25, mu_sq 7.25-7.5), and better counted on equal workers (dist 1+8:
    8-8.25). Under the bimodal work it falls behind: 10 against 12.
- **Throughput, many connections (T):** RSS spreads 512 connections over its 8 cores and equals or beats the rings:
  - ≥ 64-80 Mpps without work, with NAT and with LB, generator-bound;
  - 13 against 12 bimodal; equal at 1 µs.
  The rings stay at 68-72. Behind the decryption RSS also beats the rings on the trace: ≥ 56-64 Mpps under the
  agreed rule (strict 48 with NAT), in order, with nothing dropped late.
- **mu_sq against sw-sq:**
  - Equal in maximum and order everywhere except the trace, where both are lossy.
  - mu_sq's busiest lane is less loaded at the same maximum: H-w0 59 % against 75 %, T-nat 82 % against 95 %.
  - mu_sq's RTT is 3-4 times sw-sq's with µs work at the same rate: T-w1 at 4.5 Mpps, p50 164 against 48 µs, p99
    278 against 62. This is very likely `--db-wqes 128` (deviation g): at 0.56 Mpps a lane, 128 WQEs take 228 µs
    to fill a doorbell batch. It is not a property of the ring (method.md (f)).

## Setup

- **Hosts.** DUT danger51 (ConnectX-9 `0000:17:00.1`, firmware 82.48.0455), requester danger50. Host state as in
  the table of `docs/musq-investigation.md`: hugepages, pause frames off, MCE poll off, governor, IRQs on the odd
  CPUs. Before the night, the governor on danger50's CPUs 18-28 was set to `performance` (`host-changes.log`).
- **Build.** One build for every case: `MUSQ_BUILD=o3el`, 1 packet a WQE, the paper's configuration of record
  (method.md (a)).
  - The binaries are `build-ppw1-o3el` and `build-nodoca-ppw1-o3el`, built 2026-11-24 from musq-testapp a4115cf and
    prom-dpdk `elastic-layout` da25c743db (`builds.txt`).
  - The requester ran `build-esphw` (ESP) and `build-nodoca` (plain).
- **DUT cores.** 8 lcores 14-30 (the even CPUs except 18, the main lcore); the distributor's master is lcore 12.
- **Cases.** Every DUT line starts with `MUSQ_BUILD=o3el scripts/run.sh --stats-interval 1 --stats-csv <csv>
  --main-lcore 18`.

| Case | DUT options |
|---|---|
| mu_sq 2x4 | `--lcores 14,16,20,22,24,26,28,30 --doca-mode esp_rr --musq-groups 2 --group-hash src --pkts-per-wqe 1 --rxd 1024 --txd 16384 --devargs mu_sq_comp_n=128 --db-wqes 128 --hash-probe 1.1.1.1+12:2.2.2.2 --buckets 64 --elastic --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300 --esp-decap nic --sn-source mac --elastic-start 4,4` |
| sw-sq 2x4 | the same with `--sw-sq 4 --sw-sq-stride` in place of `--db-wqes 128` |
| dist 1+7 | `--masters 12 --lcores 14,16,20,22,24,26,28 --doca-mode none --musq-group 0 --pkts-per-wqe 1 --rxd 1024 --txd 1024 --rx-burst 64 --tx-burst 64 --dist-chunk 32 --dist-self 32` |
| dist 1+8 | the same with lcore 30 added; on the trace `--doca-mode esp_rr ... --esp-decap nic` |
| RSS 8 | `--lcores 14,...,30 --doca-mode none --musq-group 0 --pkts-per-wqe 1 --rxd 1024 --txd 4096 --rx-burst 64 --tx-burst 64` |
| RSS 8 inner | the same with `--doca-mode esp_rss --esp-decap nic` |

  On top of the case's options, each work adds:
  - **H and T:** `--work header` (the requester's order check needs it). NAT and LB add
    `--nf nat|lb --nf-pop-file heavy1-nat-2026-11-13/nat-table.dst`.
  - **R:** `--work fixed:0`. NAT and LB add `--nf ... --nf-pop-file` with the trace's destination list.

- **Traffic.** All requester lines end `--rxd 8192 --rx-burst 512 --tx-burst 512 --warmup 1 --duration 7 --rps
  <rate/lcores>`. Source addresses: A = 1.1.1.1 (group 0), B = 1.1.1.2 (group 1), from the pick.

| Mix | Requester | Plain cases (RSS 8, dist on H and T) | ESP cases (rings, RSS 8 inner, dist 1+8 on R) |
|---|---|---|---|
| H: 2 heavy flows | 8 lcores, sport 1025 | `--traffic udp --rx-steer rss --src-ips A,A,A,A,B,B,B,B --frame-size 128 --dst-ip 2.2.2.2 --dport 12345` | `--traffic esp --esp-encap hw --src-ips A,B --frame-size 162 ... --rx-steer rss --devargs mprq_en=1,rxqs_min_mprq=1` |
| T: 2 tunnels | 8 lcores, sport 1025-1280 | as H | as H |
| R: MAWI trace | 14 lcores | (none: the trace requester sends only ESP) | `--traffic esp --esp-encap hw --esp-sa lcore --src-ips <ABAAABAABBABBB> --frame-size 162 --tx-trace mawi-20261001.trc --trace-sizes fixed` |

  The synthetic works are the requester's `--service-time`: `fixed:0`, `fixed:1000`, `bimodal:0/10000/5`, `exp:1000`.
  They are sent in whole µs; `exp:1000` averages 0.96 µs after rounding.
- **The trace** was rebuilt for this campaign and checked against 11-07: 76,283,620 read, 50,000,000 kept,
  9,775,859 flows, 655,653 destinations.

## Method

- **Load.** Each (mix, work) block runs a step-up ladder per case.
  - It starts at 0.6 times the case's expected maximum and steps by about 8 % of it, snapped to 0.1-4 Mpps.
  - The cases are interleaved, with 2 runs a rate, until both runs at a rate fail or the generator falls short.
  - A case that fails both runs at its start steps down.
  - Then come 2 runs half a step below the first failing rate, and one rerun of an isolated failure below the
    maximum.
  - Last come the overload points: 1.25 and 1.5 times the first failing rate, 2 runs each.
- **Verdict (agreed).** The steady 1 s windows at ≥ 98 % of the top offered rate, the first and last dropped. A
  run passes with:
  - nothing refused at TX;
  - nothing missed at RX;
  - no NIC buffer discard (> 2 stray frames);
  - an offered rate ≥ 98 % of the target (otherwise GEN).

  The maximum is the highest rate at which both runs passed. The whole run (start-up included) and the DUT's
  drops are recorded beside it.
- **Order.** The requester's per-connection check on every matched response (rows "Flow reorders", "≥ 3", "Flow max
  back", "Flow gap pkts"). It is measured, not a gate.
- **Columns added in the analysis.** These do not change the agreed verdict or any number:
  - *max strict*: nothing failed at or below the rate;
  - *max whole-run clean*: every run at the rate also lost nothing over the whole run;
  - *late-dropped %*: the DUT's "SN late dropped" over the packets the NIC received.

  The strict maximum differs only in R-nat:
  - mu_sq 60 → 48 (its runs at 52 and 56 failed once each, and so did their reruns, by 333-2,205 packets);
  - dist 1+8 27 → 24;
  - RSS 8 inner 60 → 48.

  The whole-run-clean maximum is lower where the first second loses a few packets (M2):
  - RSS 8 on H-w0: 64 → 52 (4-739 packets per run at 54-64);
  - dist 1+8: 0.25-5 Mpps lower in 7 blocks;
  - sw-sq: T-nat 72 → 68, R-nat 36 → 32, R-lb 40 → 32; mu_sq R-nat 60 → 48;
  - RSS 8 on H-nat 35 → 32, on H-lb 52 → 50, on H-wb 3.38 → 3.25.
- **Counts.** The night ran 2026-11-25 18:21 to 2026-11-26 00:59: 1,690 runs (1,312 ladder, 132 refine, 4
  reruns, 242 overload). It took 3 gated firmware resets for the SQN guard (18:35, 21:04, 23:31), and the
  distributor's ring retries stayed 0 in all 555 of its runs. Before the night: a pick of 3 runs and a smoke of 38
  runs at ≤ 3 Mpps on the final command lines, all passed.

## The trace's late drops

- **Where they happen.** Every lane of both groups drops late, evenly: 3.2-4.3 M of 28.2 M packets each in R-w0 at
  32 Mpps.
- **The lanes themselves are sound.** They stay in step (offsets equal, positions equal at the end), each SA goes
  wholly to one group (group 0 received exactly SA A's 50.0 %), and nothing trips the guard.
- **So the SNs reach the lanes out of order.**
- **After a guard trip (the 80 Mpps overload runs)**, placement is by fill count. The late drops fall to 1.8-2.4 %
  and 225,000-282,000 reorders per million appear instead (mu_sq).

The disorder is in the traffic that reaches the lanes, and the data cannot yet say where it starts. Two
candidates:

1. **The requester.** On the trace, each SA's SN counter in the requester's NIC is shared by 7 TX queues (the
   14 lcores split A/B). In T it is shared by 4 queues and shows none, at up to 38 Mpps per SA.
2. **The DUT's NIC pipeline.** The trace's inner packets differ in protocol and destination, so they may take paths
   of different latency between the SN copy into the MAC and the RX queue. T's packets are all alike.

A cheap test separates the two: T with 14 requester lcores (7 per SA); and the trace at 2 requester lcores, one per
SA, at a rate it can carry. A record of each lane's arrival order (`--rx-record`) would show the disorder's shape.
This is M7 of [docs/action-items.md](../../action-items.md), and it needs a test request.

## Deviations

Agreed on the run card:

- **a.** Synthetic work in whole µs (the order check needs `--work header`).
- **b.** One build for everyone: o3el at 1 packet a WQE. RSS's and the distributor's best PMD setting is left to
  M4. The build is the installed one, before B9's freeze.
- **c.** RSS and the distributor get plain UDP on H and T. On R, RSS and dist 1+8 run behind the NIC's decryption,
  and dist 1+7 cannot run there (power-of-two workers). RSS 8 inner also runs on T without work, with NAT and with
  LB.
- **d.** The heavy-flow order check is a sample at high rates: 25-33 % matched at the rings' and RSS's maxima.
- **e.** The tunnel order check is per connection.
- **f.** A ladder at about 4 % resolution, 2 runs a rate, instead of 3 of 3.
- **g.** `--db-wqes 128` stays on for mu_sq.
- **h.** NIC buffer discards count in the steady RX verdict.
- **i.** Order is reported for overload runs too.

Agreed during the campaign:

- **j.** The distributor's port packets are counted on the master (lcore 12) only. The first dist 1+7 smoke row,
  which counted master and workers together, is kept as `smoke_H_w0_dist7_countbug`.
- **k.** `--group-hash src` for the rings in every mix. Without it, the trace's varying destinations spread each SA
  over both rings (43 % reordered in the first R smoke). The ring smoke rows from before are kept with tag
  `*_hashsrcdst`.

Found after the run, for you to judge:

- **l.** The verdict does not count the rings' late drops, and the smoke's tolerance (1/10,000 unmatched) did not
  catch them at 3 Mpps (0.006 %). The R ring maxima are therefore reported with their late share, not as lossless.
  No run was repeated and no number changed.
- **m.** RSS 8 on two heavy flows without work was expected at 34 Mpps (the NAT-era single-core rate) and reached
  64. The expectations only set start rates and steps, so its ladder took 23 rungs; the night still ended at 00:59,
  two hours earlier than planned.
- **n.** The distributor's cycles per packet are corrected in the workbook to the workers' packets. `ocmp.py`'s
  parse divides by master and worker packets together.

## Open

- The cause of the trace's SN disorder (above; M7).
- The start-up loss that separates the steady and whole-run maxima (M2).
- mu_sq's RTT under `--db-wqes 128` (method.md (f)).
- The rings' overload behaviour: reorders instead of loss once the guard trips. A run past its TX limit is the
  only place a ring reorders a connection on synthetic traffic.
