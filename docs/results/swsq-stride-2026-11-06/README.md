# The software-shared SQ in stride placement: imbalance, order, scaling, latency and knobs (2026-11-07)

The PMD's software-shared SQ (`--sw-sq N --sw-sq-stride`, prom-dpdk devarg `sw_sq_stride=1`) with fixed-stride
placement: queue i's k-th packet goes to slot k·N+i of the shared hardware SQ, mu_sq's own placement, so a flow the
NIC round-robins over the ring's cores comes back in order. Measured as the PMD is (no PMD or app change), against
mu_sq in the same layout and RSS at equal cores. Write-up: finding 35 in
[../../musq-investigation.md](../../musq-investigation.md). Workbook: [../swsq-stride-2026-11-06.xlsx](../swsq-stride-2026-11-06.xlsx).
Earlier results for the same SQ with equal round-robin load: findings 31 to 33 and
[../musq2x2-work-2026-11-02](../musq2x2-work-2026-11-02/README.md).

**Status:**
- The night plan started 2026-11-07 10:35. It was stopped at the user's request at 11:17, after smoke, K0, A1, A1b,
  A2 and two of A3's four work specs.
- Block CMP then ran 11:35-13:43 (353 runs, no firmware reset). It compares stride with mu_sq and RSS on max
  throughput, stranded packets and order.
- Not run: the rest of A3, and B2, B3, C1, D1, C2, D2, S, K1. `campaign.py plan` resumes from the CSVs.

## What the PMD does, read from the source

- **An idle queue holds its ring for good.** Nothing pads an idle queue's fixed slots (no NOP, no timer), an
  empty `tx_burst` returns before any sw-sq code (`mlx5_tx.h` ~4625), and the doorbell walk announces only the
  run of done slots from `head` (`mlx5_tx_sw_doorbell`, the `run == 0` break). The other queues post on until they
  are `max_inflight` (auto: slots − N·64 = 8064 for 8192 slots) past the last completion, about 4032 slots each for
  N = 2, and then every claim is refused.
- **A slower queue caps the ring** at about N times its own slot rate; the faster queues are refused beyond the
  in-flight bound and the responder drops what is refused.
- **A doorbell can be missed.** A queue marks its slots done, then try-locks the doorbell; the completion pass
  takes the same lock (`mlx5_tx.c` `mlx5_tx_sw_handle_completion`). A queue that finds the lock held skips the
  doorbell, and its slots wait for the next publish by any queue of the group; nothing re-scans on unlock.

## Setup

- danger51 (DUT, ConnectX-9 0000:17:00.1) and danger50 (requester), both rebooted 2026-11-07 and set up again
  that morning: 1 GB pages and mounts, pause off, `numa_balancing` 0, governor performance on every CPU, danger51's
  IRQs on the odd CPUs (all 198 mlx5 IRQs checked), firmware syndrome 0. No other user on the NIC.
- DUT: `MUSQ_BUILD=o3` (`build-ppw1-o3`, `build-nodoca-ppw1-o3`, prom-dpdk `-O3` with 1-packet slots), 1 packet per
  WQE, `--rxd 1024`, `mu_sq_comp_n=128`, 4096 descriptors per lane (`--txd` = 4096 × N, at most 32768; 8192 for RSS
  and the plain-mode cases), mu_sq with `--db-wqes 128` (not in the RTT runs), RSS with bursts of 64. Cores 20,22 /
  20-26 / 14,16,20-30 / 0-30 (even) for 2 / 4 / 8 / 16, main lcore 18 (31 for 16).
- Requester: 8 lcores, the NIC's ESP encapsulation with one SA per ring (`--src-ips`, 1.1.1.1 and 1.1.1.2 for two
  rings, one address per group from the DUT's `--hash-probe` for four), UDP for RSS; software ESP (one SA per
  lcore) and `--work header` for the RTT runs; one software-ESP SA from one lcore for the stream test.
- Harness: [harness/campaign.py](harness/campaign.py) (`plan --hours 12 --fw-reset`, `block <name>`, `smoke`,
  `dry-run`); the SQ-number guard of finding 27 reads every DUT log since the boot across all campaigns; firmware
  resets were allowed only when the guard needs one, no VF exists and michlpd runs nothing but shells.

## Pass rule and what is recorded

- **Strict points** (K0, A3, C1, C2, D2): the highest offered rate at which 3 of 3 runs lose nothing — nothing
  refused at TX and nothing lost at RX over the whole run, start of traffic included — with offered ≥ 98 % of the
  target and, for stride and mu_sq with one flow per group, no ESP SN reorder at the requester. Search as in
  [../musq2x2-work-2026-11-02](../musq2x2-work-2026-11-02/README.md): ladder of 4 resolution steps, bisection,
  3 confirming runs. Two changes: up to 2 frames per run that the NIC counts at RX and the app never sees are not a
  loss (MAC control and other non-test frames; the smoke run of mu_sq 1x16 lost exactly 1), and a loss inside the
  1 s windows alone, with the whole run complete, is window timing, not a loss. A point whose next step fails only
  on the generator is marked generator-bound.
- **Fixed-rate blocks** (A1, A1b, A2, B2, B3, D1, the D2 screen) record and do not pass or fail.
- **Stranded** = packets the app's TX queues accepted minus packets the NIC sent, over the DUT's life (final rows of
  its stats CSV): posted but never announced, i.e. a held ring, or a missed doorbell when traffic stops.

## Blocks

| Block | What | Layout |
|---|---|---|
| smoke | every command form once at 1-5 Mpps; the stream requester's rate (10 Mpps per lcore with the file) | |
| K0 / K1 | control: swsq2x2s at 0 ns strict, before and 3 runs at that rate after everything | 2 rings × 2 |
| A1 | one queue idle: `--rps-per-src 16M,0` | 1 ring × 2, plain mode, `--steer-src` (one SA per core) |
| A1b | queue 1 idle for 3 s, then both at 16 Mpps (one DUT, two requester runs) | same |
| A2 | queue 1 at 1, 0.9, 0.75, 0.5, 0.25, 0.1, 0.01 of queue 0's 16 Mpps | same |
| A3 | variable work: `exp:50`, `exp:100`, `bimodal:0/5000/1` (mean 50 ns), `bimodal:0/1000/10` (mean 100 ns), strict | 2 × 2, RSS2 |
| B2 | order at fixed rates, 50-120 % of the strict max | 2 × 2 at 0 ns |
| B3 | stream test: a file as one flow, compared chunk by chunk (`scripts/stream_compare.py`), load set with `--work` | 1 × 2 |
| C1 | scaling at 0 ns, strict: 1x2 4x2 1x4 1x8 1x16 4x4, RSS4/8/16 | |
| D1 | RTT against load, `--tx-mode immediate`, 0.1-36 Mpps; plus stride in plain RSS mode and accumulate mode at 0.1 Mpps | 1 × 2, RSS2 |
| C2 | frames 98, 256, 512, 1024, 1518 B at 0 ns, strict | 1 × 2, RSS2 |
| D2 | knobs: `mu_sq_comp_n`, `sw_sq_inflight`, `--txd`, bursts, `--tx-mode`, `--pool-size`: screen at 85 Mpps, strict for the top 3 | 2 × 2 |
| CMP | stride against mu_sq and RSS: strict max, then 2 runs each at 0.9-1.5 × each case's own max (`campaign.py block CMP`) | 2 × 2, 2 × 4, RSS4/RSS8 with one SA per core, RSS2 UDP |

## Stride against mu_sq and RSS: max throughput, stranded packets, order (block CMP, 2026-11-07)

![forwarded, stranded and out-of-order share against the offered rate](cmp.png)

### Method

- **Layouts:**
  - 2 rings × 2 cores (`swsq2x2s`, `musq2x2`, 4 cores);
  - 2 rings × 4 cores (`swsq2x4s`, `musq2x4`, 8 cores, 16384-entry rings).

  Both use the NIC's ESP with one SA per ring, so each SA is one flow that the NIC sprays over the ring's cores.
- **RSS at equal cores:** `p_rss4` and `p_rss8` run with `--doca-mode none --steer-src 1.1.1.1..n`, bursts of 64,
  and one NIC-ESP SA per core. Each flow stays on one core, and its order is checked the same way as stride's and
  mu_sq's.
- **RSS2 with UDP** (`rss2`) is the reference of findings 28 and 32. It has no order check.
- **Work:** `--work fixed:0` and `fixed:100`. The 100 ns spin measured 238 cycles a packet, 99 ns.
- **Runs per case:**
  1. a strict search;
  2. then 2 runs each at 0.9, 0.95, 1.0, 1.03, 1.06, 1.1, 1.2, 1.35 and 1.5 × the case's own strict max. Rates
     above 110 Mpps, the requester's NIC-ESP ceiling, are skipped.
- **Stranded:** the app's TX count minus the NIC's when the DUT stops, 1.5 s after the traffic.
- **Out of order:** ESP SN reorders at the requester divided by the responses its NIC received over the run.
- **Clean run:** at most 2 packets dropped (refused or lost at RX) over the whole run.

### 1. Max throughput (Mpps)

| Layout, work | Case | Max, loss-free and in order | Next step fails on | Saturation: most forwarded | Forwarded at 1.5 × max | Busy cycles/pkt at max |
|---|---|---|---|---|---|---|
| 2x2, 0 ns | stride 2x2 | 73 | 73.5 DROP+ORDER | 79.0 | 72.0 | 119 |
| | mu_sq 2x2 | 74 | 74.5 DROP+ORDER | 77.7 | 72.5 at 1.35 × (1.5 × above 110) | 104 |
| | RSS4, 1 SA per core | 92 | 92.5 DROP | 95.5 | 93.7 at 1.1 × | 85 |
| | RSS2 UDP | 65.5 | 66 DROP | 66.3 | 65.3 | 71 |
| 2x2, 100 ns | stride 2x2 | 21.25 | 21.5 DROP+ORDER | 21.8 | 21.8 | 451 |
| | mu_sq 2x2 | 22.5 | 22.75 RX+ORDER | 22.9 | 22.9 | 426 |
| | RSS4, 1 SA per core | 24.25 | 24.5 RX | 24.5 | 24.5 | 395 |
| | RSS2 UDP | 11.8 | 11.9 RX | 12.1 | 12.1 | 406 |
| 2x4, 0 ns | stride 2x4 | 72.5 | 73 TX+ORDER | 74.3 | 65.4 | 168 |
| | mu_sq 2x4 | 71 | 71.5 DROP+ORDER | 73.3 | 68.2 | 146 |
| | RSS8, 1 SA per core | 97 | 97.5 DROP | 100.1 | 99.3 at 1.1 × | 116 |
| 2x4, 100 ns | stride 2x4 | 41 | 41.5 DROP+ORDER | 43.5 | 43.5 | 467 |
| | mu_sq 2x4 | 44.5 | 45 DROP+ORDER | 45.8 | 45.8 | 430 |
| | RSS8, 1 SA per core | 48.5 | 49 DROP | 49.6 | 49.6 | 395 |

- **0 ns: the rings are the limit.**
  - Stride and mu_sq are equal within the search's step: 73 vs 74 at 2x2, and 72.5 vs 71 at 2x4.
  - 2x4 is no faster than 2x2: it hits the rings' shared TX limit (findings 25 and 33).
  - RSS at equal cores goes further, 92 (1.24 × mu_sq 2x2) and 97 (1.37 × mu_sq 2x4). But that needs 4 or 8 flows,
    one per core.
- **100 ns: the cores are the limit.**
  - Stride gets 0.94 (2x2) and 0.92 (2x4) of mu_sq, as in finding 32.
  - At 100 % busy, stride costs 25 (2x2) and 37 (2x4) cycles a packet more than mu_sq, and mu_sq 31-35 more than an
    RSS core.
  - RSS at equal cores is 1.08 and 1.09 × mu_sq.
- **Saturation (most forwarded under overload)** is 1-8 % above the strict max for every case. The strict max is
  set by the first chance packet loss when traffic starts.
  - Deep overload costs the ring cases at 0 ns. At 1.5 × the max, stride 2x2 forwards 72.0 (9 % under its peak),
    stride 2x4 65.4 (12 % under) and mu_sq 2x4 68.2 (7 % under).
  - RSS stays flat under overload, and at 100 ns no case loses rate.
- **RSS2 UDP at 0 ns is 65.5, not 57.5 as in findings 28 and 32.** Same DUT and requester commands. The
  2026-11-03 search (`../musq2x2-work-2026-11-02/runs-rss2.csv`) started at 58 Mpps and failed its one run there
  (DROP: 952,384 packets lost outside the full-rate windows, so at the start of traffic). It then settled at 57.5
  and never tried higher. So its 0 ns MUSQ2x2/RSS2 ratio of 1.31 is 1.13 by today's numbers.
- **Closing control:** 2 of 3 runs pass at stride 2x2's 73. The third lost 98 packets at the start of traffic.
  K0 this morning was 73.5: the edge moves by one step.

### 2. Packets stranded at the end

| Layout, work | Case | Clean runs that stranded | Runs with drops that stranded | Stranded after drops: median | max |
|---|---|---|---|---|---|
| 2x2, 0 ns | stride 2x2 | 0 of 9 | 15 of 15 | 37 | 1,117 |
| | mu_sq 2x2 | 0 of 12 | 16 of 16 | 30 | 1,152 |
| | RSS4 / RSS2 UDP | 0 of 12 / 0 of 14 | 0 of 15 / 0 of 15 | 0 | 0 |
| 2x2, 100 ns | stride 2x2 | 0 of 9 | 15 of 15 | 7,828 | 7,871 |
| | mu_sq 2x2 | 0 of 9 | 15 of 15 | 5,463 | 6,570 |
| | RSS4 / RSS2 UDP | 0 of 11 / 0 of 9 | 0 of 14 / 0 of 15 | 0 | 0 |
| 2x4, 0 ns | stride 2x4 | 0 of 10 | 14 of 14 | 93 | 117 |
| | mu_sq 2x4 | 0 of 12 | 12 of 12 | 69 | 3,792 |
| | RSS8 | 0 of 10 | 0 of 14 | 0 | 0 |
| 2x4, 100 ns | stride 2x4 | 0 of 9 | 15 of 15 | 21,703 | 23,012 |
| | mu_sq 2x4 | 0 of 9 | 15 of 15 | 12,724 | 13,124 |
| | RSS8 | 0 of 9 | 0 of 16 | 0 | 0 |

- **Strands if and only if it dropped.** No clean run stranded anything: 37 stride and 42 mu_sq clean runs, 4 cores
  and 8. Every stride and mu_sq run that dropped a packet stranded some, and no RSS run ever did.
  - The missed doorbell (about 3 % of clean runs at 4 queues per SQ in the earlier data, see below) did not occur
    in these 19 clean 2x4 stride runs. That is consistent with its rate.
- **The amount depends on which side is the limit.**
  - **At 0 ns, tens to about 1,000 stranded.** The NIC drops at RX and spreads the drops evenly over the cores: in
    the 1.5 × run of stride 2x2, 51.1 / 50.2 / 51.0 / 50.1 M dropped per core. So the lanes of a ring end only a
    few packets apart.
  - **At 100 ns, thousands.** One lane per ring falls behind. Refusals land on one core of each ring (565,333 /
    0 / 0 / 567,581 in the same 2x2 run), and the leaders post on to the ring's in-flight bound.
  - Stride then strands close to that bound: about 3,900 per 2-lane ring with 8192 slots (A1's idle queue held
    4,032), and about 11,000 per 4-lane ring with 16384 slots.
  - mu_sq strands 0.6-0.7 of that.
- **These packets never leave the DUT.** The requester sees them as lost.

### 3. Order at high throughput

| Layout, work | Case | Runs out of order: clean / with drops | First ladder step out of order | Out of order at 1.1 × / 1.5 × (% of responses, whole run) | ESP SN max back |
|---|---|---|---|---|---|
| 2x2, 0 ns | stride 2x2 | 0 of 9 / 15 of 15 | 1.0 × (a run at the max that dropped) | 26.1 / 26.3 | 2,623 |
| | mu_sq 2x2 | 0 of 12 / 16 of 16 | 1.03 × | 24.1 / 24.5 at 1.35 × | 2,623 |
| | RSS4, 1 SA per core | 0 of 12 / 0 of 15 | none | 0 / 0 | 0 |
| 2x2, 100 ns | stride 2x2 | 0 of 9 / 15 of 15 | 1.03 × | 42.8 / 42.8 | 11,817 |
| | mu_sq 2x2 | 0 of 9 / 15 of 15 | 1.03 × | 42.8 / 42.8 | 10,609 |
| | RSS4, 1 SA per core | 0 of 11 / 0 of 14 | none | 0 / 0 | 0 |
| 2x4, 0 ns | stride 2x4 | 0 of 10 / 14 of 14 | 1.03 × | 41.9 / 41.4 | 2,587 |
| | mu_sq 2x4 | 0 of 12 / 12 of 12 | 1.03 × | 41.4 / 39.3 | 9,511 |
| | RSS8, 1 SA per core | 0 of 10 / 0 of 14 | none | 0 / 0 | 0 |
| 2x4, 100 ns | stride 2x4 | 0 of 9 / 15 of 15 | 1.03 × | 64.2 / 64.2 | 22,943 |
| | mu_sq 2x4 | 0 of 9 / 15 of 15 | 1.03 × | 64.2 / 64.2 | 22,887 |
| | RSS8, 1 SA per core | 0 of 9 / 0 of 16 | none | 0 / 0 | 0 |

- **Stride and mu_sq behave the same on order.**
  - Every clean run is in order, at every load up to the loss-free max.
  - Every run with a drop is out of order from the first drop on, for the rest of the run.
- **Once a lane lags, the share sits at its ceiling.** The requester's 1 s rows show 50.0 % of each SA's responses
  out of order with 2 lanes per ring: 5.46 M of 10.9 M per second in `CMP_swsq2x2s_fixed-100_x1.5_1`. That is every
  response of the lagging lane. With 4 lanes it is 75 %: 16.4 M of 21.8 M per second in
  `CMP_swsq2x4s_fixed-100_x1.5_1`.
  - The whole-run shares, 42.8 and 64.2 %, are both 0.856 of those ceilings. The same factor at 2 and 4 lanes says
    the gap is in the counting window, not in the traffic.
  - At 0 ns the lanes are only a few to about 1,000 packets apart and drop at the same rate, and the share is lower:
    24-27 % at 2x2, 39-42 % at 2x4.
- **Reorder depth follows the stranded count.** ESP SN max back reaches 11.8 K (2x2) and 22.9 K (2x4) at 100 ns:
  the lagging lane's responses come back that many SNs late.
- **RSS with one SA per core never reorders**, not even at 1.5 × overload: each flow stays on one core. The price is
  that one flow can never use more than one core.

### Conclusion

1. **Max throughput.** Stride equals mu_sq where the rings are the limit (0 ns). Where the cores are the limit it
   gets 0.92-0.94 of mu_sq, 25-37 cycles a packet more per core. RSS at equal cores is 1.08-1.37 × mu_sq, but
   only with one flow per core.
2. **Stranded packets.** Only after a drop, and then always, for stride and mu_sq alike. When the cores limit,
   stride strands 1.4-1.7 × as many as mu_sq: up to its in-flight bound, 7.8 K against 5.5 K at 2x2 and 21.7 K
   against 12.7 K at 2x4. Never in a clean run here, and never with RSS.
3. **Order.** Stride keeps a sprayed flow's order exactly as mu_sq does, up to the loss-free max. The first
   dropped packet breaks it for the rest of the run, at the ceiling share (50 % per 2-lane ring, 75 % per 4-lane
   ring) once a lane lags. Order at high throughput therefore means staying under the strict max: neither design
   resynchronises its lanes after a loss.

Workbook sheets: "CMP summary", "CMP 2x2 0 ns", "CMP 2x2 100 ns", "CMP 2x4 0 ns", "CMP 2x4 100 ns" (ladder
tables with native charts: forwarded, stranded and out of order against offered) and "CMP runs". Harness:
`campaign.py block CMP --fw-reset`, `build_xlsx.py`, `plot_cmp.py`; log `cmp.out`.

## Blocks run before the stop (2026-11-07 10:35-11:17)

- **K0 (control):** swsq2x2s at 0 ns, 73.5 Mpps loss-free (findings 32-33: 74).
- **A1, one queue idle** (1 ring × 2 cores, one SA per core, 16 and 0 Mpps):
  - stride and mu_sq forward **0**. The active queue posts 4,032 (stride) or 4,096 (mu_sq) packets and is refused
    from then on (112.6 M refused per run), and those packets stay stranded;
  - claims and RSS2 forward the 16 Mpps.
- **A1b, idle for 3 s, then both at 16 Mpps for 7 s.** Stride and mu_sq forward nothing in phase 1. In phase 2 they
  forward everything (forwarded = offered = 32 Mpps in the full-rate windows). The queue that was idle never makes
  up its gap, though: 3.3 K (stride) and 3.7 K (mu_sq) stay stranded at the end. There are no reorders, since each
  core carries its own SA.
- **A2, queue B at a fraction of queue A's 16 Mpps:**
  - stride and mu_sq forward exactly 2 × the slower queue: 16/8 gives 16.0, and 16/0.16 gives 0.32;
  - claims and RSS2 forward the sum.
- **A3, variable work** (2x2, strict), max loss-free in Mpps:

  | Work | stride | mu_sq | RSS2 |
  |---|---|---|---|
  | `exp:50` | 29.5 | 31.75 | 17.2 |
  | `exp:100` | 20.75 | 21.75 | 11.4 |

  Stride gets 0.93-0.95 of mu_sq, the same ratio as with fixed work. `bimodal:0/5000/1` was being searched for
  stride (about 32.75) when the plan was stopped.

## From the runs already made (no traffic)

[harness/analyze_existing.py](harness/analyze_existing.py) re-read the 2,067 runs of
[../musq2x2-work-2026-11-02](../musq2x2-work-2026-11-02/README.md) and [../nf-transit-2026-11-05](../nf-transit-2026-11-05/)
(`existing-runs.csv`, `existing-summary.txt`):

| Case | Clean runs: stranded > 1 | Runs with drops: stranded > 1 (median, max) |
|---|---|---|
| mu_sq 2x2 | 0 of 125 | 87 of 88 (4,110, 7,551) |
| stride 2x2 | 0 of 205 | 95 of 95 (5,255, 7,868) |
| claims 2x2 | 0 of 118 | 0 of 66 |
| mu_sq 2x4 | 0 of 122 | 57 of 57 (108, 14,678) |
| stride 2x4 | 3 of 116 (26, 56) | 62 of 62 (4,206, 22,599) |
| claims 2x4 | 5 of 103 (8, 27) | 0 of 59 |
| mu_sq 2x8 | 0 of 101 | 70 of 70 (160, 275) |
| stride 2x8 | 4 of 118 (97, 115) | 70 of 71 (124, 4,921) |
| claims 2x8 | 5 of 118 (17, 29) | 6 of 80 (17, 22) |
| RSS2 | 0 of 132 | 0 of 81 |

- **After a drop, stride and mu_sq leave thousands of packets in the ring.** One packet lost on one lane puts the
  lanes out of step for the rest of the run; what the leading lane posts past the gap is never announced, and at
  the end of traffic it is still there. Claims and RSS never strand after drops.
- **The missed doorbell shows where the lock is busy.** Clean runs at 2 queues per SQ strand nothing; at 4 and 8
  queues 3-5 % of clean runs strand 8 to 115 packets, under claims as under stride, where the doorbell lock is
  found busy on 23-41 % of attempts (8 % at 2 queues per SQ).
- **After a drop the order is gone for the run**: of the failing runs with drops, a median 42.8 % of responses
  came back out of order (stride and mu_sq alike), 21 % even when 100 packets or fewer were lost.
