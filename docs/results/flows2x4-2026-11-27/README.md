# One and two heavy flows on the elastic build: mu_sq 2x4 and sw-sq 2x4 against RSS 2 (2026-11-27)

Finding 65 in [docs/musq-investigation.md](../../musq-investigation.md). Workbook:
[flows2x4-2026-11-27.xlsx](../flows2x4-2026-11-27.xlsx) (Summary: the maxima, per flow and per core, order, CPU,
RTT; Max; Load; Runs).

Harness:
- [harness/fx.py](harness/fx.py): finding 63's `pf.py` with these cases and mixes, a ladder from one step below each
  known maximum, and no refine;
- [harness/build_xlsx.py](harness/build_xlsx.py): the workbook and the plots. A rate counts as passed only when both
  of its runs passed. Per core is the maximum divided by the cores the flows use: 4 a flow for the rings, 1 for RSS.

Data:
- `run-card.md`: the request and run card, shown before the "go";
- `dry.txt`: 6 forms, 24 dry runs, all rc 0;
- `runs.csv`, `raw/` (30 MB), `run.out` and `fx.log`;
- `builds.txt`: the same binaries as findings 61-64.

![Mpps per flow and per core at the maximum](plot.png)

`plot-detail.png`: order per block; `plot-load.png`: forwarded and reorders against offered.

## Question

Findings 38-43 compared mu_sq 2x4, sw-sq 2x4 and RSS 2 on the older build, before recovery and the elastic loop.
What do the three carry without loss with 1 and 2 heavy flows, through NAT and LB, on the elastic build (the
configuration of record)? Asked for the per-flow slide of the 2026-11-27 presentation.

## Answer

Maximum Mpps without loss under the steady rule (per flow = the maximum / the flows):

| Flows, work | mu_sq 2x4 | sw-sq 2x4 | RSS 2 | per flow, mu_sq / sw-sq / RSS | mu_sq / RSS per flow |
|---|---|---|---|---|---|
| 1, NAT | 44 | 40 | 17 | 44 / 40 / 17 | **2.6** |
| 1, LB | 42 | 42 | 25 | 42 / 42 / 25 | **1.7** |
| 2, NAT | 72 | 72 | 36 | 36 / 36 / 18 | **2.0** |
| 2, LB | 72 | 72 | 52 | 36 / 36 / 26 | **1.4** |

- **One heavy flow gets 1.7-2.6 times as much from a ring group as from an RSS core.**
  - One RSS core is full (100 % busy) at 17 Mpps through NAT and 25 through LB.
  - A flow on a group of 4 lanes carries 40-44.
  - mu_sq stops at 46 on the ring's TX side (one ring sends about 44-46 Mpps). sw-sq stops at 42 through NAT
    with its cores 99 % busy, where mu_sq's are at 98 %.
  - Through LB both rings stop on TX at 44 (42 passes).
- **Two heavy flows: 2.0 times per flow through NAT, 1.4 times through LB.**
  - Both rings carry 72 and refuse at 76 (two rings' TX, as in findings 61 and 63).
  - Their cores have room: at 72 the busiest is 68-84 % on mu_sq and 83-96 % on sw-sq.
  - RSS 2 stops at 36 and 52 with both cores full.
- **Order.** No run at or below its maximum reordered a connection, in any case. The requester matched 13-65 % of the
  responses, so the check is a sample.
- **mu_sq against sw-sq.** Equal everywhere except one flow through NAT: 44 against 40, where sw-sq's cores fill
  first. At the same rate sw-sq's cores are busier: one flow through LB, 94-95 % against 84-87 % at 42.
- **The older build** (findings 38-43) gave the same picture within a step:
  - RSS 2: 17 / 24 / 34 / 48 (1 flow NAT / LB, 2 flows NAT / LB), now 17 / 25 / 36 / 52;
  - the rings: 42 / 42 / 72 / 72, now mu_sq 44 / 42 / 72 / 72 and sw-sq 40 / 42 / 72 / 72.

  Recovery, the elastic loop and the SN carrier in the MAC cost nothing visible here.

## Setup

- **Hosts and build:** as findings 61-64. The DUT is danger51 (ConnectX-9, firmware 82.48.0455) and the requester
  danger50. `MUSQ_BUILD=o3el`, 1 packet a WQE, the binaries of `builds.txt` (sha256 checked after the run).
- **Cases:**

| Case | DUT lcores | DUT options |
|---|---|---|
| mu_sq 2x4 | 14,16,20-30, main 18 | `--doca-mode esp_rr --musq-groups 2 --group-hash src --pkts-per-wqe 1 --rxd 1024 --txd 16384 --devargs mu_sq_comp_n=128 --db-wqes 128 --hash-probe 1.1.1.1+16:2.2.2.2 --buckets 64 --elastic --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300 --esp-decap nic --sn-source mac --elastic-start 4,4` |
| sw-sq 2x4 | 14,16,20-30, main 18 | the same with `--sw-sq 4 --sw-sq-stride` in place of `--db-wqes 128` |
| RSS 2 | 14,16, main 18 | `--doca-mode none --musq-group 0 --pkts-per-wqe 1 --rxd 1024 --txd 4096 --rx-burst 64 --tx-burst 64` |

  Every line also takes `--nf nat|lb --nf-pop-file heavy1-nat-2026-11-13/nat-table.dst --work header`.

- **Traffic:**
  - finding 63's requester lines on 8 lcores (2-16), one connection a flow (sport 1025 -> 12345, 2.2.2.2);
  - one flow from 1.1.1.1 (group 0, RSS 2 queue 0); two from 1.1.1.1 and 1.1.1.7 (groups 0 and 1, queues 0 and 1);
  - the rings get NIC-encrypted ESP, one SA a source (162 B on the wire); RSS gets plain UDP (128 B).

## Method

- **Ladder:** from one step below each case's known maximum, by about 8 % of it (1-4 Mpps), 2 runs a rate, until both
  runs at a rate fail or the generator falls short. One step down if the start fails both; one rerun of an isolated
  failure below the maximum. No refine and no overload points (time).
- **Verdict:** the steady 1 s windows. A run passes with:
  - nothing refused at TX;
  - nothing missed at RX and no NIC buffer discard (> 2);
  - no late drop (> 2);
  - an offered rate ≥ 98 % of the target.

  Order is measured, not a gate.
- **Smoke and run.**
  - Smoke at 14:00: 3 runs at 3 Mpps, one flow through NAT, all passed. The flow went to group 0 or one RSS core,
    nothing was lost, every response was matched, and both groups were on their 4 cores.
  - Run 14:01-14:20: 78 runs. No firmware reset was needed: the mu_sq SQ numbers were back at 0x1b40 when the run
    started, so the firmware had been reset since the morning.

## Deviations (all on the run card)

- **a.** No refine, so the maxima have the resolution of one step (1-4 Mpps).
- **b.** Only 1 and 2 flows; findings 42-43's 3, 5 and 20 flows and the real trace are left out (time).
- **c.** Every group on 4 cores from the start, without the controller, as finding 63.
- **d.** Late drops count in the verdict (none occurred).
- **e. The deadline** cut the last two runs of the one-flow LB block.
  - mu_sq's second run at 46: its first had failed on TX, and 44 had already failed once, so the maximum, 42, stands.
  - RSS 2's second run at 26: its first passed, so RSS 2 through LB with one flow is 25, possibly 26.
