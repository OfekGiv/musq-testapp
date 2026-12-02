# What the software-shared SQ's synchronisation costs (2026-11-30)

Finding 66 of [docs/musq-investigation.md](../../musq-investigation.md). The request, the run card and every change
agreed during the run are in [run-card.md](run-card.md); the workbook is
[swsq-sync-2026-11-30.xlsx](../swsq-sync-2026-11-30.xlsx).

**The question.** Every earlier comparison called sw-sq "equal" to mu_sq, because it was taken where the ring's TX
limits. Where the cores limit, sw-sq cost 21-37 busy cycles a packet more (findings 32-57), but nobody had shown where
those cycles go. The owner's objection: cores that share a bitmap, a lock and counters must pay for moving cache
lines between them, atomics or not. This campaign measures that cost and names its parts.

## Result in short

- **The cost is real, and it is a cost per send pass, not per packet.** Fitting cycles/pkt = a + c x (send passes a
  packet) over TX bursts of 8-64, sw-sq and its control have the same a (within 8 cycles) and a different c:

  | Cycles a send pass, sw-sq over its control | 2 sharers | 4 | 8 |
  |---|---|---|---|
  | stride over mu_sq, one ring, 3 Mpps a core | 555 | 593 | 772 |
  | stride over mu_sq, 8 Mpps a core | 404 | 530 | - |
  | claims over plain SQs, 3 Mpps a core (362 of it with one sharer alone) | 780 | 1,061 | 1,307 |
  | claims over plain SQs, 8 Mpps a core (203 with one sharer) | 606 | 1,146 | - |

- **Per packet it is that divided by the burst:** at the default burst of 32, stride costs 12-25 cycles a packet over
  a mu_sq lane (the "+21 to +26" of the earlier findings); at a burst of 8 it costs 55-93, at 64 it costs 9-18.
- **The hardware counters see it.** Per send pass a sw-sq core executes 7-9 locked instructions at burst 32 (fewer
  when it finds the lock busy, 13 for stride on 8 queues at burst 64); a mu_sq lane and a plain SQ execute none. Requests for ownership answered "modified in another
  core" (RFO HITM): 0.00 a pass for plain SQs and for sw-sq with one active sharer, 8-9 a pass from two sharers on
  (burst 32).
  Counted line transfers a pass, stride over mu_sq: 3.9 / 5.5 / 7.4 at 2 / 4 / 8 queues; times what one transfer costs
  on this CPU (about 130 cycles, block C) that is 524 / 684 / 772 cycles, against 555 / 593 / 772 from the fit.
- **Which lines (perf c2c).** With plain SQs and with mu_sq every HITM load is an RX completion entry the NIC wrote:
  no line moves between cores. With sw-sq 80-95 % of the HITM loads are on three lines of `struct mlx5_sw_sq`: the
  lock word (55-70 %), `head` (10-23 %) and `comp_head` (8-13 %); `tail` adds 6-7 % in claims mode.
- **Which instructions (perf record).** A send pass spends 2,180 cycles in the TX functions with stride on 8 queues
  and 2,630-2,720 with claims, against 1,230 for a mu_sq lane and 790 for a plain SQ. Of stride's extra 950: the done
  bitmap's `lock or` 251, the completion pass 249 more than mu_sq's, the doorbell lock's two `xchg` 121, loads of
  the shared words 47, the rest of the burst function 284. **The bitmap is the single dearest instruction in stride
  mode** (every word holds bits of all the queues); in claims mode the doorbell lock's two `xchg` are (301-311), then
  the bitmap (171-191).
- **In Mpps, where the cores limit (configuration of record, strict maxima):** 2x2 through NAT mu_sq 48.5, stride
  43.0 (0.89); with a 100 ns spin 20.5 / 19.5 (0.95) on 2x2 and 41.0 / 38.5 (0.94) on 2x4; stride's cores spend
  24-30 cycles a packet more at the maximum. Where the rings' TX limits (2x4 through NAT) the two are 73.5 and 72.5:
  "equal", with mu_sq's cores 84 % busy and stride's 94-96 %.

![plot](plot.png)

## Setup

- DUT danger51 (ConnectX-9 `0000:17:00.1`, Xeon Silver 4314, lanes on node 0), requester danger50. Both hosts were
  rebooted at 18:13 / 18:18 and restored at 19:15 (setup script, `numa_balancing=0`, performance governor, danger51's
  device IRQs on the odd CPUs, machine-check poll off).
- `MUSQ_BUILD=o3el` (`build[-nodoca]-ppw1-o3el`, PMD `dpdk-eval/prom-o3el-ppw1`, unchanged since 2026-11-24), 128 B
  at the application, 1 packet per WQE, accumulate mode, `--rxd 1024`, `mu_sq_comp_n=128`, main lcore 18. Nothing in
  `src/` or in a PMD tree was changed.
- The lane cores run at the TSC's rate (2.395 GHz by both the app and perf), so perf's cycles are the app's cycles.

| Block | What | Runs |
|---|---|---|
| C | `linecost`: one locked operation alone and on a line other cores write, 1-8 cores and across sockets, no NIC | - |
| Z | each design up without traffic, perf stat | 5 |
| K | one sw-sq SQ of 8 queues, claims, `--doca-mode none --steer-src` (source i -> queue i), k = 1, 2, 4, 8 sources sending; plain SQs with the same steering as the control; bursts 8-64; 3 and 8 Mpps a core | 133 |
| N | one ring of N = 2, 4, 8 behind the NIC's SN round robin (`esp_rr`, one SA, 16 connections, NIC decap): sw-sq stride, sw-sq claims, mu_sq without `--db-wqes`; mu_sq `--db-wqes 128` and two cases in the configuration of record at burst 32 | 149 |
| P | perf c2c and perf record, 3 s each, at six points (burst 32) | 12 |
| T | strict maxima (3 of 3) in the configuration of record: 2x2 and 2x4, NAT and a 100 ns spin | 95 |

Cycles a packet are the app's busy TSC cycles over the packets received, summed over the cores that received
(packet-weighted; the busiest core and the old mean of cores are in the workbook). Counters are `perf stat` on those
CPUs for 4 s of the steady part: `mem_inst_retired.lock_loads`, `ocr.demand_rfo.l3_hit.snoop_hitm`,
`ocr.demand_data_rd.l3_hit.snoop_hitm`, `mem_load_l3_hit_retired.xsnp_fwd` (HITM loads on this CPU),
`machine_clears.memory_ordering`. A send pass is one `rte_eth_tx_burst` call = one sw-sq claim; with the default
`--tx-drain-us 100` it holds 7.9 / 15.8 / 30-31 / 60-62 packets at bursts of 8 / 16 / 32 / 64, and the fit uses
that measured figure.

## C: what one transfer costs here

Median TSC cycles of one operation after 2,000-20,000 cycles of private work, the measurement (40) subtracted:

| | `lock xadd` | `lock or` | try-lock + release | plain load |
|---|---|---|---|---|
| line only this core touches | 16-18 | 18 | 38 | 2 |
| line another core wrote last, same socket (2-8 cores) | 144-152 | 146-154 | 162-170 | 126-136 (2 cores) |
| the same across the two sockets | 316-342 | 318-342 | 336-364 | 276-296 |

So a locked instruction costs about 17 cycles when the line is already the core's own and about 150 when it has to
be fetched from another core: the atomic is cheap, the transfer is not. A plain store shows nothing here (the store
buffer hides it from the measured instruction). Idle polling adds nothing to the counters: 6 RFO HITMs and 330 locked
loads a second on 8 CPUs together (block Z), against millions a second under traffic.

## K: k of 8 sharers active on one SQ (claims), against plain SQs

Cycles a packet, 3 Mpps a core (the complete table, 8 Mpps a core included, is sheet `K`):

| Active sharers | Burst | Plain SQ | sw-sq | Difference | A send pass | Locked loads a pass | RFO HITM a pass (plain: 0.0) | Doorbell lock busy |
|---|---|---|---|---|---|---|---|---|
| 1 | 8 | 285.3 | 343.3 | +58.0 | 459 | 7.2 | 0.0 | 0.00 |
| 1 | 32 | 267.4 | 291.7 | +24.3 | 729 | 7.9 | 0.0 | 0.00 |
| 2 | 8 | 319.3 | 426.4 | +107.1 | 846 | 7.1 | 4.2 | 0.06 |
| 2 | 32 | 290.4 | 322.6 | +32.2 | 967 | 7.9 | 8.5 | 0.01 |
| 4 | 8 | 344.1 | 483.7 | +139.6 | 1,104 | 6.4 | 3.6 | 0.25 |
| 4 | 32 | 311.0 | 348.0 | +37.0 | 1,111 | 7.6 | 9.0 | 0.07 |
| 8 | 8 | 313.7 | 489.8 | +176.2 | 1,393 | 4.5 | 2.6 | 0.56 |
| 8 | 32 | 286.2 | 342.8 | +56.6 | 1,702 | 6.9 | 8.1 | 0.24 |

- **One sharer alone already costs 362 cycles a send pass over a plain SQ** (203 at 8 Mpps a core) with no line
  moving: the locked instructions on its own lines (7-9 x 17 cycles), the second completion pass, the claim, publish
  and reap code.
- **Sharing adds 418 / 699 / 945 cycles a pass** for 2 / 4 / 8 active sharers at 3 Mpps a core, and 403 / 942 for
  2 / 4 at 8 Mpps a core. It grows with the sharers and with the load on the lock (doorbell lock found busy in 1 %
  of the attempts with 2 sharers at burst 32, 24 % with 8, 56 % with 8 at burst 8).
- The plain SQs' own cycles move by up to 16 % with k (267-311 at burst 32); the difference is taken at the same k.
- **A throughput effect inside this block:** 4 sharers at burst 8 and 8 Mpps a core cannot be carried (4 runs: cores
  at 100 %, 29.7 of 32 Mpps forwarded, 322 cycles a packet), while the plain SQs carry it at 61 % busy (184 cycles).
  The same on one ring: claims 1x4 at burst 8 forwards 30.5 of 32, stride carries it at 94 % busy, mu_sq at 67 %.

## N: one ring of N queues, stride and claims against mu_sq

Cycles a packet, 3 Mpps a core (sheet `N` has every column and the 8 Mpps rows):

| Queues | Burst | mu_sq | stride | claims | stride - mu_sq | A send pass | Line transfers a pass over mu_sq | Doorbell lock busy (stride) |
|---|---|---|---|---|---|---|---|---|
| 2 | 8 | 506.9 | 574.7 | 579.4 | +67.8 | 536 | 4.7 | 0.08 |
| 2 | 32 | 468.0 | 479.8 | 485.3 | +11.8 | 354 | 3.9 | 0.02 |
| 4 | 8 | 478.0 | 559.7 | 569.4 | +81.8 | 647 | 6.0 | 0.29 |
| 4 | 32 | 434.7 | 458.1 | 461.6 | +23.4 | 703 | 5.5 | 0.10 |
| 8 | 8 | 433.0 | 526.3 | 546.4 | +93.3 | 738 | 5.3 | 0.60 |
| 8 | 32 | 407.9 | 429.5 | 433.8 | +21.6 | 650 | 7.4 | 0.29 |

At 8 Mpps a core and burst 32: +17.5 (1x2) and +25.3 (1x4) for stride, +21.3 and +23.7 for claims.

- The fit gives the same per-packet term for all three designs (within 8 cycles) and, per send pass, stride
  555 / 593 / 772 and claims 568 / 640 / 925 over mu_sq at 2 / 4 / 8 queues (3 Mpps a core).
- **The bridge to the configuration of record** (elastic loop, recovery, SN in the MAC; 1x4, burst 32): stride over
  mu_sq +19.3 and +24.8 cycles a packet at 3 and 8 Mpps a core, against +23.4 and +25.3 in the plain loop. The cost
  is the PMD's, not the loop's.
- **`--db-wqes 128` on mu_sq** (burst 32): -19 cycles a packet at 1x4 and -9 at 1x8 at 3 Mpps a core, +9 at 1x2,
  nothing at 8 Mpps a core. The earlier comparisons, which gave it to mu_sq only, overstated sw-sq's cost by at most
  that.
- Order: stride and mu_sq 0 flow reorders in every run that lost nothing; claims reorders as it must.
- RTT: at 3 Mpps a core sw-sq is within 3 us of its control at p50 and p99 in K and N (1x8, burst 32: 18 / 21 us
  against mu_sq's 19 / 22). At 8 Mpps a core the largest gap is K with 4 sharers at burst 32: 17 / 28 us against the
  plain SQs' 11 / 15.

## P: the lines and the instructions

**perf c2c, share of the HITM load samples** (burst 32; sheet `Lines`, by instruction in `Lines code`):

| Case | Samples | lock word | `head` | `comp_head` | `tail` | done bitmap, WQE ring | RX completion entries the NIC wrote |
|---|---|---|---|---|---|---|---|
| plain SQs, 8 cores | 228 | - | - | - | - | - | 100 % |
| mu_sq 1x8 | 210 | - | - | - | - | - | 100 % |
| sw-sq claims, 8 of 8 fed | 777 | 55.5 % | 18.5 % | 13.3 % | 6.8 % | - | 5.9 % |
| sw-sq claims 1x8 | 646 | 60.2 % | 22.9 % | 7.6 % | 6.2 % | - | 3.1 % |
| sw-sq stride 1x8 | 624 | 69.6 % | 15.5 % | 10.1 % | - | - | 4.8 % |
| sw-sq stride 1x4, 8 Mpps a core | 897 | 58.8 % | 10.5 % | 10.7 % | - | 4.2 % | 14.8 % |

The two loads that carry most of it are the try-lock's test of the lock word: in the completion pass
(`mlx5_tx_handle_completion+1696`, 32-42 % of all samples) and before the doorbell
(`mlx5_tx_burst_none_empw+4904`, 19-25 %); each such load waits 150-180 cycles. The lock is tried twice in every
send pass, so its line is the one every core keeps fetching. perf c2c samples loads: a line that is hit by a locked
instruction or a plain store (the bitmap, `tail`, the WQE ring) pays its transfer in the request for ownership and
shows here only weakly. The cycle profile below has no such bias.

**perf record, cycles a send pass in the TX functions** (burst 32, about 30 packets a pass; sheet `Profile`):

| Case | TX functions, share of the lane CPUs | A packet | A send pass | done bitmap `lock or` | `tail` `lock xadd` | doorbell lock `xchg` x 2 | loads of the shared words | completion pass | rest of the burst function |
|---|---|---|---|---|---|---|---|---|---|
| plain SQs, 8 cores | 3.3 % | 26 | 792 | 0 | 0 | 0 | 0 | 91 | 701 |
| mu_sq 1x8 | 5.2 % | 41 | 1,237 | 0 | 0 | 0 | 0 | 58 | 1,176 |
| sw-sq stride 1x8 | 9.1 % | 73 | 2,184 | 251 | 0 | 121 | 47 | 307 | 1,460 |
| sw-sq claims 1x8 | 11.0 % | 88 | 2,635 | 171 | 40 | 311 | 76 | 369 | 1,665 |
| sw-sq claims, 8 of 8 fed | 11.3 % | 90 | 2,714 | 191 | 40 | 301 | 87 | 403 | 1,694 |
| sw-sq stride 1x4, 8 Mpps a core | 27.4 % | 82 | 2,563 | 225 | 0 | 143 | 71 | 316 | 1,816 |

- sw-sq's send path costs 1.8 (stride) to 2.1-2.2 (claims) times a mu_sq lane's and 2.8-3.4 times a plain SQ's.
- The completion pass is the largest single part (it takes the lock, reads the CQ, writes `comp_head` and the CQ's
  doorbell record, and re-checks the bitmap after releasing); its listing was cut by the report limit, so it is not
  split further.
- The "rest of the burst function" is 280-520 cycles a pass above mu_sq's: the claim, publish, FIFO and reap code,
  and in claims mode the WQE slots, which another core wrote one lap of the ring earlier.

## The three estimates side by side (burst 32, 3 Mpps a core, 8 sharers)

| | Difference of busy cycles | Fit | Counted transfers x 105-135 cycles | perf record, TX functions |
|---|---|---|---|---|
| stride 1x8 over mu_sq 1x8, a send pass | 650 | 772 | 772 (7.4 transfers) | 947 |
| claims, 8 fed, over plain SQs, a send pass | 1,702 | 1,307 | 1,370 (13.1) | 1,922 |

They agree within about 30 %. The busy-cycle difference is the lowest for stride for a reason of the method: below
saturation a longer send lets more packets wait for the next RX poll, which saves a few polls that would have
counted as busy, so part of the added TX time is given back on the RX side. At saturation (block T) there is
nothing to give back.

## T: strict maxima where the cores limit (configuration of record)

Elastic loop with every group on its cores from the start, recovery on, NIC decap, SN in the MAC, two SAs (one per
group), 16 connections each; mu_sq without `--db-wqes` unless marked. The searches ran without perf; the counters
are from one more run at each maximum (verdict not used).

| Layout, work | mu_sq | sw-sq stride | stride / mu_sq | mu_sq `--db-wqes 128` | Cycles a packet at the maximum, mu_sq / stride | Busy, mu_sq / stride | One step up fails on |
|---|---|---|---|---|---|---|---|
| 2x2, NAT | 48.5 | 43.0 | 0.89 | 50.0 | 196.5 / 221.8 (+25.4) | 99.5 % / 99.6 % | RX (the cores) |
| 2x2, 100 ns spin | 20.5 | 19.5 | 0.95 | - | 467.2 / 491.1 (+24.0) | 100 % / 100 % | RX (the cores) |
| 2x4, 100 ns spin | 41.0 | 38.5 | 0.94 | 41.0 | 467.2 / 497.5 (+30.3) | 100 % / 100 % | RX (the cores) |
| 2x4, NAT | 73.5 | 72.5 | 0.99 | - | 220.3 / 250.2 (+29.9) | 84 % / 94-96 % | TX refused at 74 (the rings); stride's run at 73 fell short at the generator |

- **Where the cores limit, sw-sq stride carries 5-11 % less** on the same cores, and the gap is the 24-30 cycles a
  packet of the send passes. The lighter the work, the larger the share: 11 % through NAT (about 200 cycles a
  packet), 5-6 % with the 100 ns spin (about 470).
- **Where the rings limit, the maxima are equal within one step and the cost is in the cores:** 10-11 points more
  busy at the same rate. This is the case every earlier "equal" came from.
- At the maxima the counters show the same picture as blocks K and N: stride 0.22-0.24 locked loads and 0.10-0.15
  HITM loads a packet, mu_sq 0.00 and under 0.01. Both show 0.27-0.34 RFO HITMs a packet (see below).
- Order: 0 flow reorders in every passing NAT run (the spin runs cannot be matched).
- `--db-wqes 128` gives mu_sq 3 % at 2x2 through NAT (50.0 against 48.5) and nothing at 2x4 with the spin.
- Against the older build: findings 35 and 43 had 22.5 / 21.25 and 44.5 / 41 with the 100 ns spin and 58 / 52 through
  NAT on 2x2 (mu_sq with `--db-wqes 128`, no recovery, no elastic loop). The ratios repeat (0.94 / 0.92 / 0.90 then,
  0.95 / 0.94 / 0.89 now); the absolute rates are 8-16 % lower in the configuration of record where the cores
  limit (50.0 against 58 through NAT with `--db-wqes 128`). That difference was not examined here.

## Other things this run showed

- **Read HITMs are a per-packet baseline of every design** (about 0.3 a packet, also with one plain SQ core alone): the
  RX completion entries the NIC writes are reported as "modified elsewhere". They are not core-to-core traffic, and
  every comparison above is a difference that removes them.
- **mu_sq with 2 and 4 lanes is not free of ownership transfers either:** 0.33 and 0.25 RFO HITMs a packet (10.1 and
  7.8 a pass at burst 32), none with 8 lanes and none for plain SQs. sw-sq stride shows the same per-packet part at
  2 and 4 queues. The lanes' WQE slots are neighbouring 64-byte lines; a hardware prefetcher taking the neighbour's
  line is the suspect, not shown here. It may be part of what a 2-lane mu_sq lane costs over an RSS core (open point
  of the action items) and deserves its own test (perf c2c on mu_sq 1x2 and 1x4; prefetchers off).
  Done the same evening: finding 67 (`../musq-ownership-2026-11-30/`): the two L2 prefetchers, about 5 cycles a
  packet, 1-3 % of the throughput.
- **The start of `perf stat` stalls each lane CPU for about 130 us** (deviation l of the run card). Any future run
  with perf must start it before the traffic or keep it out of loss verdicts.
- mu_sq in the plain loop goes out of step after a loss (one run, 22 packets lost at the start of perf: 3.3 M flow
  reorders); stride with the same kind of loss had 3.

## Limits

- K and N are at 3 and 8 Mpps a core, below saturation (block T is the saturated view); cycles a packet there include the RX polls of a lightly
  loaded core (hence 270-580 cycles a packet), and only differences are meaningful.
- perf c2c under-represents lines hit by locked instructions and stores; perf record's split is by instruction, and
  the completion function is not split.
- `linecost`'s `ttas_private` rows are wrong (run-card deviation m); the uncontended try-lock is its 1-core
  `ttas_shared` row.
- Which part could be made cheaper (lock variants, no re-check, a bitmap with one word per queue in stride mode) was
  not tested: action items M3 and S3.

## Files

- `harness/sync.py` (plan | dry | preflight | smoke | run), `harness/linecost.cpp`, `harness/analyze.py`
  (-> `analysis.json`), `harness/c2c_lines.py` (-> `lines.csv`, `lines-code.csv`, `profile.csv`),
  `harness/build_xlsx.py` (-> the workbook, `plot.png`, `plot-detail.png`).
- `runs.csv` (every run), `points-T.csv`, `linecost.csv`, `dry.txt`, `run-card.md`, `go.sh`, the run logs
  (`run-part1-C-Z-K.out`, `run.out`, `sync.log`, the three stopped smoke logs).
- `raw/`: DUT and requester logs, stats CSVs, perf stat CSVs, the perf c2c and perf record text reports.
