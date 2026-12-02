# One flow on RSS and on one ring of 2, 4 and 8 lanes, mu_sq and sw-sq (2026-12-02)

Finding 74 of [docs/musq-investigation.md](../../musq-investigation.md). The request, the run card and what was
done during the run are in [run-card.md](run-card.md); the workbook is
[lanes-scaling-2026-12-02.xlsx](../lanes-scaling-2026-12-02.xlsx).

**The mu_sq 1x8 maxima were measured again the same evening (finding 75,
[lanes8-pool-2026-12-02](../lanes8-pool-2026-12-02/README.md)).** The first run of mu_sq 1x8 had the mbuf pools the
app derives, 8 x 65,535, and those, not the 8 lanes, held its ring at 34 Mpps without work and through NAT. The
mu_sq 1x8 maxima below, in the workbook and in the plot are the same command line with `--pool-size 16383` (8 x
16,383, the amount sw-sq 1x8 has): 41 / 41.5 / 7.40 Mpps where the first run gave 34 / 34 / 7.40. The workbook's
Summary sheet lists every case's pools and keeps the first run beside the new one. The tables against the load
(the ladders) are still the first run's.

**The question.** The user: "Lets now compare RSS1, {MUSQ1x2,MUSQ1x4,MUSQ1x8},{SWSQ1x2,SWSQ1x4,SWSQ1x8}. I expect
the synchronization cost to rise as more cores operate together. I am interested in max lossless throughput,
latency, per cpu usage". So finding 71's same-app comparison, widened: one flow on one RSS core and on one ring
group of 2, 4 and 8 lanes, the ring once mu_sq and once sw-sq. What does the flow get, what does it cost the cores,
and does sw-sq's synchronisation cost more when more cores share the queue?

## Result in short

Strict maxima (3 of 3), one flow, 128 B, bursts of 32, accumulate mode. All 249 judged runs are in order, and so
are the 18 of the mu_sq 1x8 searches that replace the first ones.

| Strict maximum, Mpps | RSS, 1 core | mu_sq 1x2 | mu_sq 1x4 | mu_sq 1x8 | sw-sq 1x2 | sw-sq 1x4 | sw-sq 1x8 |
|---|---|---|---|---|---|---|---|
| no work | 31.5 | 39.5 | 43.5 | 41 | 33.5 | 43.5 | 41 |
| - what stops the next step | cores | cores | ring's TX | ring's TX | cores | ring's TX | ring's TX |
| - CPU busy a core, % | 100 | 99 | 75 | 52 | 99 | 86 | 59 |
| - RTT p50 / p99, us | 13 / 17 | 38 / 69 | 151 / 212 | 244 / 326 | 23 / 49 | 217 / 276 | 240 / 327 |
| NAT | 16.3 | 26 | 44 | 41.5 | 22.75 | 43.5 | 41 |
| - what stops the next step | cores | cores | ring's TX | ring's TX | cores | ring's TX, cores full too | ring's TX |
| - CPU busy a core, % | 100 | 100 | 96 | 66 | 100 | 99 | 72 |
| - RTT p50 / p99, us | 13 / 27 | 15 / 21 | 228 / 293 | 356 / 428 | 17 / 29 | 170 / 229 | 211 / 282 |
| 1 us of work a packet | 0.94 | 1.86 | 3.70 | 7.40 | 1.84 | 3.65 | 7.30 |
| - times the RSS core | 1 | 1.98 | 3.94 | 7.87 | 1.96 | 3.88 | 7.77 |
| - what stops the next step | cores | cores | cores | cores | cores | cores | cores |
| - RTT p50 / p99, us | 55 / 80 | 85 / 101 | 72 / 86 | 68 / 81 | 75 / 93 | 58 / 70 | 57 / 66 |

| sw-sq minus mu_sq, same width and load | 2 cores | 4 cores | 8 cores |
|---|---|---|---|
| accumulate, busy cycles a packet: 12 Mpps in all | 14.1 | 20.7 | 33.9 |
| accumulate: 24 Mpps in all | 18.4 | 22.5 | 19.4 |
| accumulate: 1 us of work, the cores full | 24.6 | 20.9 | 24.8 |
| accumulate: at the maximum where the ring limits both, at the same rate (no work / NAT) | - | 25.8 / - | 32.6 / 31-32 |
| accumulate: at the maximum where the cores limit both (no work / NAT) | 21.6 / 24.2 | - | - |
| doorbell lock found taken: accumulate, 12 / 24 Mpps in all | 5 / 9 % | 9 / 24 % | 28 / 28 % |
| doorbell lock found taken: at the no-work maximum | 17 % | 41 % | 52 % |
| immediate, cycles of a pass that carried packets (3 / 6 / 12 Mpps in all) | 1013 / 1042 / 1101 | 1220 / 1107 / 1122 | 1206 / 1140 / 1274 |
| immediate, busy cycles a packet: 12 / 24 Mpps in all | 62 / 26 | 237 / 84 | 832 / 247 |
| doorbell lock found taken: immediate, 12 / 24 Mpps in all | 21 / 13 % | 69 / 58 % | 87 / 85 % |

- **Throughput.** With work that makes the cores the limit (1 us a packet) a flow gets the lanes' number of RSS
  cores: 1.98 / 3.94 / 7.87 times from mu_sq, 1.96 / 3.88 / 7.77 from sw-sq. Without work and through NAT the cores
  limit only at 2 lanes (mu_sq 39.5 / 26, sw-sq 33.5 / 22.75: sw-sq 0.85 / 0.875 of mu_sq, as in finding 71); from 4
  lanes on the one ring's TX stops both with CPU to spare: at 43.5-44 Mpps with 4 lanes and at 41-41.5 with 8,
  mu_sq and sw-sq within one search step of each other at both widths.
- **The synchronisation cost does not grow with the cores as the contention does.** From 2 to 8 cores the lock is
  found taken 3 to 6 times as often (5-9 % to 28 % at a fixed rate, 17 % to 52 % at the maxima, 13-21 % to 85-87 %
  in immediate mode). The cost stays 14-34 cycles a packet at every width in accumulate mode: flat in two of the
  three tight series (24 Mpps in all, and the cores full with 1 us of work), rising from 14 to 34 in the third. With
  1 us of work it is 21-25 cycles a packet, 0.8-1.0 % of the capacity, at 2, 4 and 8 cores alike. The lock is a
  try-lock: a core that finds it taken does not wait.
- **What multiplies the cost is the number of send passes, and wider groups make more of them in immediate mode.**
  There a sw-sq pass costs 1000-1300 cycles more than a mu_sq pass at every width (10-15 % more at 4 and 8 cores
  than at 2). A packet pays that divided by the packets a pass, and at one total rate a core of a wider group gets
  fewer packets a pass: +62 / +237 / +832 cycles a packet at 12 Mpps in all on 2 / 4 / 8 cores. The user's
  expectation holds in this form.
- **CPU.** Where the ring limits, the synchronisation is CPU: at 4 lanes both carry 43.5 Mpps, a sw-sq core 86 %
  busy, a mu_sq core 75 %; at 8 lanes both carry 41, a sw-sq core 59 % busy, a mu_sq core 52 %. At a fixed load in accumulate mode a sw-sq core is 0-9 points busier than a mu_sq core.
  In immediate mode sw-sq's cores are 86-98 % busy from 1.5 Mpps a core on, where mu_sq's are 40-84 %.
- **Latency.** At the same load below the maximum mu_sq and sw-sq differ by at most 2 us at p50 and at p99, at
  every width, in both TX modes. In accumulate mode a response waits for its lane's 32 packets, so the RTT grows
  with the lanes at one total rate (p50 at 3 Mpps in all: RSS 9 us, 2 lanes 19-20, 4 lanes 38, 8 lanes 79-80); in
  immediate mode all seven cases answer in 5-11 us p50 and 6-13 us p99. At a maximum that the ring's TX sets the
  RTT is the full ring ahead: 151-356 us p50.

![plot](plot.png)

![plot-detail](plot-detail.png)

## Setup

- DUT danger51, requester danger50; hosts restored at 16:34 after the boot of 13:45 (host-state table), danger50
  synced. No rebuild, nothing in `src/` or in a PMD tree changed.
- **The same in all seven cases:** the source, the plain `responder_loop`, the PMD library (`MUSQ_BUILD=o3sn`),
  `--pkts-per-wqe 1 --rxd 1024 --rx-burst 32 --tx-burst 32`, accumulate mode, main lcore 18.
- **rss1:** `--lcores 20 --doca-mode none --musq-group 0 --txd 4096`; the flow arrives as plain UDP.
- **musq1xN:** `--doca-mode esp_rr --musq-groups 1 --txd 4096 x N --devargs mu_sq_comp_n=128 --esp-decap nic
  --sn-recovery pmd --sn-source pmd`, lcores 20,22 / 20,22,24,26 / 14,16,20,22,24,26,28,30. The flow arrives inside
  ESP by the requester's NIC (one SA), the DUT's NIC deals it to the N lanes by sequence number and strips it, the
  PMD reads the SN and places by it; its overload guard is on.
- **swsq1xN:** the same line with `--sw-sq N --sw-sq-stride`.
- **mbuf pools** (from the DUT logs): rss1 1 x 16,383; mu_sq 2 x 16,383, 4 x 32,767 and, for the maxima, 8 x 16,383
  by `--pool-size 16383` (the first run and the ladders: 8 x 65,535 as the app derives them); sw-sq one pool of
  32,767, 65,535 and 131,071. So no maximum here has more than 131 K mbufs in all.
- **Work:** `w0` = `--work header`, no spin; `nat` = `--nf nat` with the 8-destination table of findings 38-73;
  `w1` = the requester's `--service-time fixed:1000` (the DUT measured 2394 cycles of work a packet).
- **Requester:** 8 lcores, 128 B at the application (162 B on the wire for the rings), one flow of 16 connections,
  `--rx-steer rss`, warm-up 1 s + 7 s. The exact lines are in [run-card.md](run-card.md) and `dry.txt`.

## Method

- **M and W, strict maxima** (21 searches): 3 of 3 lossless and in order; resolution 0.5 Mpps at 40 and above, 0.25
  at 20 and above, 0.1 below, about 1 % of the rate with 1 us of work. At each maximum two `perf stat` runs (two
  event sets over the whole run) and one `perf record` run, none of them judged.
- **L, the ladder:** every case at 3, 6, 12 and 24 Mpps in all, no work, two runs a point. **I:** the same with
  `--tx-mode immediate` on the DUT (a send pass per RX burst instead of per 32 packets).
- **Verdict** over the steady 1 s windows: TX refused, RX missed or NIC discards (> 2), late drops (> 2), GEN
  (offered < 98 %), ORDER (any response out of order).
- **CPU busy** = the share of a core's cycles in passes that carried packets; **busy cycles a packet** = those
  cycles / packets. At low load a pass carries one or two packets and costs 440-620 cycles a packet on any of the
  seven cases, so the designs are compared by differences at the same width and rate.
- **Synchronisation** = sw-sq minus mu_sq at the same width, work and offered rate, in busy cycles a packet; a send
  pass = one `rte_eth_tx_burst` (the PMD's claim counter gives the packets a pass). In immediate mode the two
  designs' RX bursts differ in size, so the pass is compared directly: cycles of a pass that carried packets = busy
  cycles a packet x packets an RX burst.
- **With 1 us of work every pass carries packets**, so the busy share is 100 % at any rate near the maximum and
  the busy cycles a packet are only the clock over the rate. The planned reading (busy cycles less the work) has
  therefore the search step's resolution, 28-35 cycles. The table uses instead what the full cores forwarded in the
  overloaded runs of the search (the runs that failed on RX loss), at the same offered rate for both designs.

## The maxima

| | RSS, 1 core | mu_sq 1x2 | mu_sq 1x4 | mu_sq 1x8 | sw-sq 1x2 | sw-sq 1x4 | sw-sq 1x8 |
|---|---|---|---|---|---|---|---|
| **no work,** Mpps | 31.5 | 39.5 | 43.5 | 41 | 33.5 | 43.5 | 41 |
| a core | 31.50 | 19.75 | 10.88 | 5.12 | 16.75 | 10.88 | 5.12 |
| times RSS, a flow | 1 | 1.25 | 1.38 | 1.30 | 1.06 | 1.38 | 1.30 |
| the next step fails on | 31.75 RX | 40 RX | 44 TX+LATE | 41.5 TX+LATE | 33.75 RX | 44 TX | 41.5 TX |
| busy cycles a packet | 76.0 | 119.5 | 164.5 | 244.0 | 141.1 | 190.3 | 276.6 |
| RTT p50 / p99 / p99.9, us | 13 / 17 / 20 | 38 / 69 / 77 | 151 / 212 / 258 | 244 / 326 / 348 | 23 / 49 / 58 | 217 / 276 / 301 | 240 / 327 / 353 |
| lock found taken, doorbell / completion | - | - | - | - | 0.17 / 0.09 | 0.41 / 0.39 | 0.52 / 0.47 |
| **NAT,** Mpps | 16.3 | 26 | 44 | 41.5 | 22.75 | 43.5 | 41 |
| a core | 16.30 | 13.00 | 11.00 | 5.19 | 11.38 | 10.88 | 5.12 |
| times RSS, a flow | 1 | 1.60 | 2.70 | 2.55 | 1.40 | 2.67 | 2.52 |
| the next step fails on | 16.4 RX | 26.25 RX | 44.5 TX+LATE | 42 TX+LATE | 23 RX | 44 TX+RX+LATE | 41.5 TX+LATE |
| busy cycles a packet without the NF | 87.0 | 125.2 | 147.2 | 230.0 | 149.4 | 157.1 | 264.4 |
| RTT p50 / p99 / p99.9, us | 13 / 27 / 34 | 15 / 21 / 24 | 228 / 293 / 326 | 356 / 428 / 449 | 17 / 29 / 34 | 170 / 229 / 254 | 211 / 282 / 312 |
| lock found taken | - | - | - | - | 0.09 / 0.05 | 0.36 / 0.22 | 0.53 / 0.45 |
| **1 us of work,** Mpps | 0.94 | 1.86 | 3.70 | 7.40 | 1.84 | 3.65 | 7.30 |
| a core | 0.94 | 0.93 | 0.93 | 0.93 | 0.92 | 0.91 | 0.91 |
| the next step fails on | 0.95 RX | 1.88 RX | 3.75 RX | 7.5 RX | 1.86 RX | 3.7 RX | 7.4 RX |
| forwarded by the full cores, Mpps | 0.947 | 1.864 | 3.716 | 7.466 | 1.847 | 3.696 | 7.400 |
| cycles a packet a core then | 2529 | 2568 | 2577 | 2566 | 2592 | 2591 | 2589 |
| RTT p50 / p99 / p99.9, us | 55 / 80 / 83 | 85 / 101 / 103 | 72 / 86 / 87 | 68 / 81 / 82 | 75 / 93 / 96 | 58 / 70 / 71 | 57 / 66 / 69 |
| lock found taken | - | - | - | - | 0.007 / 0.004 | 0.024 / 0.013 | 0.079 / 0.034 |

- **The one ring's TX is the wall from 4 lanes on.** Without work and through NAT, 4 lanes stop at 43.5-44 Mpps on
  refused sends with the cores 75-99 % busy; 8 mu_sq lanes stop at 41 / 41.5 (cores 52 / 66 % busy), 8 sw-sq
  queues at 41 / 41 (59 / 72 %). More lanes on one ring do not carry more than 4 do, and 8 cores on one queue send
  2-3 Mpps less than 4 on either design (not explained).
- **The first run's 34 Mpps of the 8-lane mu_sq ring was the app's mbuf pools, not the lanes** (finding 75,
  [lanes8-pool-2026-12-02](../lanes8-pool-2026-12-02/README.md)). Every ring here has 4096 slots a lane, so the
  8-lane ring is 32768 slots deep and the app gave each of its 8 lcores a pool of 65,535 mbufs (524 K in all;
  mu_sq 1x4 has 4 x 32,767, sw-sq 1x8 one pool of 131,071). With those the ring stopped at 34 Mpps without work
  and through NAT (as findings 36 and 45 measured it, with the same pools); with 16,383 a lcore it sends 41 and
  41.5, and with mu_sq's amount of mbufs sw-sq sends 20.5. With 1 us of work the pools change nothing (7.40 both
  times; the full cores forwarded 7.466 and 7.467 Mpps).
- **2 lanes repeat finding 71** within one step: RSS 31.5 / 16.3 (16.4 there), mu_sq 39.5 / 26 (40.0 / 26.0),
  sw-sq 33.5 / 22.75 (33.25 / 22.75).
- **With 1 us of work the cores limit at every width** and a lane costs nearly what an RSS core costs: a full
  core spends 2529 cycles a packet on RSS, 2566-2577 on a mu_sq lane (+37-48) and 2589-2592 on a sw-sq lane
  (+61-64), the same at 2, 4 and 8.
- **RTT at a maximum** says how the maximum is limited: 13-38 us p50 where the cores limit without work, 55-85 us
  with 1 us of work (the packets of an RX burst wait for each other's work), 151-356 us where the ring's TX limits
  (the ring of 4096 slots a lane is nearly full).

## Against the load (the ladder, no work)

CPU busy a core, %:

| Offered, Mpps in all | RSS, 1 core | mu_sq 1x2 | mu_sq 1x4 | mu_sq 1x8 | sw-sq 1x2 | sw-sq 1x4 | sw-sq 1x8 |
|---|---|---|---|---|---|---|---|
| accumulate: 3 | 55 | 35 | 19 | 9 | 37 | 19 | 10 |
| 6 | 71 | 59 | 36 | 18 | 60 | 37 | 19 |
| 12 | 78 | 71 | 55 | 35 | 75 | 58 | 37 |
| 24 | 96 | 81 | 64 | 53 | 91 | 70 | 55 |
| immediate: 3 | 61 | 40 | 21 | 11 | 86 | 60 | 30 |
| 6 | 83 | 70 | 41 | 21 | 98 | 90 | 57 |
| 12 | 82 | 79 | 66 | 40 | 95 | 95 | 92 |
| 24 | 98 | 84 | 69 | 59 | 97 | 91 | 90 |

Busy cycles a packet a core:

| Offered, Mpps in all | RSS, 1 core | mu_sq 1x2 | mu_sq 1x4 | mu_sq 1x8 | sw-sq 1x2 | sw-sq 1x4 | sw-sq 1x8 |
|---|---|---|---|---|---|---|---|
| accumulate: 3 | 443 | 554 | 592 | 596 | 587 | 616 | 619 |
| 6 | 284 | 471 | 571 | 588 | 476 | 593 | 621 |
| 12 | 157 | 284 | 443 | 553 | 298 | 463 | 586 |
| 24 | 96 | 162 | 256 | 422 | 181 | 279 | 441 |
| immediate: 3 | 484 | 632 | 679 | 701 | 1369 | 1900 | 1907 |
| 6 | 333 | 558 | 662 | 682 | 785 | 1435 | 1817 |
| 12 | 163 | 316 | 524 | 635 | 379 | 761 | 1467 |
| 24 | 97 | 167 | 277 | 474 | 193 | 361 | 721 |

RTT p50 / p99, us:

| Offered, Mpps in all | RSS, 1 core | mu_sq 1x2 | mu_sq 1x4 | mu_sq 1x8 | sw-sq 1x2 | sw-sq 1x4 | sw-sq 1x8 |
|---|---|---|---|---|---|---|---|
| accumulate: 3 | 9 / 15 | 19 / 26 | 38 / 47 | 79 / 88 | 20 / 26 | 38 / 47 | 80 / 88 |
| 6 | 8 / 11 | 14 / 17 | 23 / 27 | 42 / 48 | 14 / 17 | 22 / 27 | 44 / 48 |
| 12 | 8 / 10 | 11 / 14 | 16 / 19 | 25 / 29 | 11 / 14 | 16 / 19 | 26 / 29 |
| 24 | 9 / 11 | 11 / 13 | 13 / 16 | 20 / 22 | 11 / 14 | 13 / 16 | 18 / 21 |
| immediate: 3 | 5 / 6 | 5 / 6 | 5 / 6 | 5 / 6 | 6 / 7 | 6 / 7 | 6 / 7 |
| 6 | 5 / 6 | 5 / 7 | 5 / 6 | 6 / 7 | 6 / 8 | 7 / 8 | 6 / 8 |
| 12 | 7 / 8 | 7 / 9 | 7 / 8 | 7 / 9 | 8 / 9 | 8 / 9 | 8 / 10 |
| 24 | 9 / 11 | 9 / 12 | 9 / 12 | 11 / 13 | 10 / 12 | 10 / 12 | 10 / 13 |

- **Latency follows the TX mode and the lanes' rate, not the design.** In accumulate mode a lane sends when it has
  32 packets (or after 100 us), so a lane at 0.375 Mpps holds a response about 80 us. mu_sq and sw-sq are equal
  within 2 us everywhere; p99.9 is 1-2 us above p99 and the highest RTT of any ladder run is 105 us. In immediate
  mode sw-sq is 0-2 us above mu_sq and RSS.
- **Immediate mode fills sw-sq's cores.** At 3 Mpps in all on 2 cores a sw-sq core is 86 % busy and a mu_sq core
  40 %. The busy share is not the distance from the maximum: as the load grows the RX bursts grow (1.3 to 20
  packets on 2 cores) and the cost a packet falls from 1369 to 193 cycles. The maxima in immediate mode were not
  searched.

## The synchronisation: sw-sq minus mu_sq

Accumulate mode, busy cycles a packet a core (in brackets half the range of the two designs' two runs):

| Offered, Mpps in all | 2 cores | 4 cores | 8 cores |
|---|---|---|---|
| 3 | 32.9 (15.6) | 24.1 (3.0) | 22.8 (9.7) |
| 6 | 5.0 (2.5) | 21.3 (4.3) | 33.2 (11.1) |
| 12 | 14.1 (0.8) | 20.7 (0.5) | 33.9 (1.1) |
| 24 | 18.4 (1.2) | 22.5 (0.5) | 19.4 (0.9) |
| the same a send pass, 12 / 24 Mpps | 444 / 579 | 623 / 709 | 1019 / 583 |
| locked instructions a send pass | 6.9-7.4 | 7.3-7.9 | 7.9-9.0 |
| loads that fetch a line from another core, a send pass, over mu_sq | 2.5-3.3 | 2.6-3.0 | 2.7-3.8 |
| doorbell lock found taken, 3 / 6 / 12 / 24 Mpps | 0.00 / 0.06 / 0.05 / 0.09 | 0.03 / 0.09 / 0.09 / 0.24 | 0.06 / 0.09 / 0.28 / 0.28 |
| completion lock found taken | 0.00 / 0.07 / 0.07 / 0.13 | 0.02 / 0.07 / 0.07 / 0.25 | 0.02 / 0.05 / 0.20 / 0.24 |

1 us of work, the cores full (what the overloaded cores forwarded, the same offered rate for both):

| | 2 cores | 4 cores | 8 cores |
|---|---|---|---|
| offered, Mpps | 1.88 | 3.75 | 7.5 |
| forwarded: mu_sq / sw-sq | 1.864 / 1.847 | 3.716 / 3.686 | 7.466 / 7.395 |
| cycles a packet a core: mu_sq / sw-sq | 2568.3 / 2592.9 | 2577.2 / 2598.1 | 2566.0 / 2590.8 |
| sw-sq minus mu_sq | 24.6 (0.96 %) | 20.9 (0.81 %) | 24.8 (0.97 %) |
| the same from each design's best overloaded run | 24.2 | 13.8 | 23.3 |
| strict maxima: sw-sq / mu_sq | 0.989 | 0.986 | 0.986 |

Immediate mode:

| Offered, Mpps in all | 2 cores | 4 cores | 8 cores |
|---|---|---|---|
| busy cycles a packet, sw-sq minus mu_sq: 3 | 737 | 1221 | 1206 |
| 6 | 227 | 773 | 1135 |
| 12 | 62 | 237 | 832 |
| 24 | 26 | 84 | 247 |
| packets a pass, sw-sq (mu_sq): 3 | 1.3 (1.2) | 1.0 (1.0) | 1.0 (1.0) |
| 6 | 2.4 (1.5) | 1.2 (1.0) | 1.0 (1.0) |
| 12 | 6.4 (4.2) | 2.7 (1.7) | 1.4 (1.1) |
| 24 | 20.1 (14.1) | 7.8 (5.5) | 3.1 (2.5) |
| cycles of a pass that carried packets, sw-sq minus mu_sq: 3 / 6 / 12 / 24 | 1013 / 1042 / 1101 / 1526 | 1220 / 1107 / 1122 / 1297 | 1206 / 1140 / 1274 / 1102 |
| doorbell lock found taken: 3 / 6 / 12 / 24 | 0.26 / 0.28 / 0.21 / 0.13 | 0.47 / 0.69 / 0.69 / 0.58 | 0.52 / 0.76 / 0.87 / 0.85 |
| locked instructions a pass | 4.8-6.3 | 2.7-4.0 | 1.9-3.3 |

- **Accumulate mode: 14-34 cycles a packet at every width.** The points at 12 and 24 Mpps in all repeat within 1.2
  cycles; at 3 and 6 Mpps the two runs of a point differ by up to 23 cycles on the rings, so those are not used.
  At 24 Mpps in all the cost is 18 / 23 / 19 at 2 / 4 / 8 cores, with the cores full under 1 us of work 25 / 21 /
  25, at 12 Mpps in all 14 / 21 / 34. A rise with the cores is at most 20 cycles a packet from 2 to 8, and absent
  where the cores are full. A send pass costs 440-1020 cycles over mu_sq's (684 and 763 at the 2-lane maxima,
  finding 73's 690).
- **What does rise is the work on the shared words, a little, and the contention, much.** A pass has 7 locked
  instructions at 2 cores and 8-9 at 8, 2.5-3.3 fetched lines at 2 and 2.7-3.8 at 8. The doorbell lock is found
  taken in 5-9 % of the attempts at 2 cores and 28 % at 8 (12-24 Mpps in all), 17 / 41 / 52 % at the no-work
  maxima. A core that finds it taken leaves the doorbell to the holder and goes on, so a taken lock costs no wait.
- **Where the ring limits the cost is CPU:** at 4 lanes without work both designs stop at 43.5 Mpps, sw-sq with
  190 busy cycles a packet and 86 % of its cores, mu_sq with 165 and 75 %. At 8 lanes both stop at 41 (41 and 41.5
  through NAT), sw-sq with 277 busy cycles a packet and 59 %, mu_sq with 244 and 52 % (through NAT, without the
  NF: 264 and 72 % at 41 Mpps against 230 and 66 % at 41.5; at one rate, 41 or 41.5, sw-sq spends 31-32 more):
  31-33 cycles a packet, with equal mbufs on both sides.
- **Immediate mode: about 1000-1300 cycles a pass, at every width.** With one packet a pass on both designs the
  difference is 1013 (2 cores), 1107-1220 (4) and 1140-1206 (8). The locks are found taken in up to 87 % of the
  attempts at 8 cores and the locked instructions a pass fall from 5-6 to 2-3: most passes do not ring. The cost a
  packet is the pass divided by the packets it carries, which is why it grows with the width at one total rate
  (finding 45 saw +250-914 at 1x8 on the older build).
- **mu_sq and RSS have no locked instruction** in any run (0.000 a packet).

## What was not done, and limits

- One flow on one ring, 128 B, bursts of 32, one session, one ring depth (4096 slots a lane). Several flows and several rings are findings 40-43.
- The ladders of mu_sq 1x8 (both TX modes, up to 24 Mpps in all) ran with the derived pools of 8 x 65,535 and
  were not repeated with the small ones; in finding 75 the pool size did not change mu_sq's cycles at 16 Mpps.
- The split of the synchronisation by instruction at 4 and 8 lanes (finding 73's method) was not done; the
  profiles of all 21 maxima are in `raw/` (`rec_*.txt`).
- No maxima in immediate mode. The ladder ends at 24 Mpps in all, 3 Mpps a core at 8 lanes.
- The busy share counts a pass with one packet whole, so at low load it says how often a core finds packets, not
  how far it is from its maximum.
- At the maxima 3 of the 42 counter runs lost packets (rss1 without work, set B; sw-sq 1x2 without work, both
  sets); their counters are in the means. The six of mu_sq 1x8 are those of the second measurement. All 14 `perf record` runs of
  block M lost packets, as expected (perf's start stalls the cores); they are not judged.
- With 1 us of work the strict maxima of the two designs are one search step apart at every width, so the 1 % is
  read from the overloaded runs; those runs carry empty slots for the packets the RX queues dropped (14,000 to
  1.4 million a run), which is part of what a full core pays there.

## Files

- [run-card.md](run-card.md): the request in the template, the run card, what was agreed and done during the run.
- The three mu_sq 1x8 maxima are read from `../lanes8-pool-2026-12-02/` (`runs.csv`, `points.csv`, case
  `musq1x8_t32k_p16k`) by `analyze_lanes.py`; this directory's own mu_sq 1x8 searches (the first run) stay in
  `runs.csv` and `points.csv` and are shown beside them in the workbook's Summary sheet.
- `runs.csv` (323 runs: 11 smoke, 137 search, 42 counter, 21 sampled, 56 + 56 ladder), `points.csv` (21 maxima),
  `analysis.json`, `lanes.log`, `smoke.out`, `run.out`, `dry.txt`, `raw/` (DUT and requester logs, stats CSVs,
  `perf stat` output, profile reports).
- `harness/lanes.py` (cases, smoke, blocks M, W, L, I; over `cost.py`, `own.py`, `sync.py` of findings 66-68),
  `harness/analyze_lanes.py`, `harness/build_xlsx_lanes.py`; `go.sh`.
- Workbook sheets: Summary, Lanes, CPU, Latency, Ladder, Sync cost, Maxima, Runs. `plot.png`, `plot-detail.png`.
