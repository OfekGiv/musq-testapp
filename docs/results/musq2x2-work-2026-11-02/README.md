# mu_sq with 2 groups of 2, 4 and 8 lanes, the software-shared SQ in the PMD, and RSS2, at 128 B: max dropless throughput against synthetic work (2026-11-02 to 04)

The highest offered rate forwarded with nothing lost, 3 runs of 3, against `--work fixed:<ns>` from 0 to
200 ns in steps of 10, for MUSQ2x2 (2 mu_sq groups x 2 lanes, 4 cores, 2 shared SQs) and RSS2 (2 cores, 2
plain SQs), and on 2026-11-04 for MUSQ2x4 and MUSQ2x8 (2 groups of 4 and 8 lanes, 8 and 16 cores; section
"MUSQ2x4 and MUSQ2x8", with all four side by side). All 21 points of each. MUSQ2x2 0 to 140 ns ran on 2026-11-02 until 23:37, when the NIC firmware
asserted at the first DUT start whose mu_sq SQ numbers reached 0x8000 (see Limits); MUSQ2x2 150 to 200 ns and
all of RSS2 ran on 2026-11-03 after a firmware reset. MUSQ2x2's 150 ns spins as long as its 130 and 140 ns and
gives the same 19.3 Mpps, so the two halves agree.

On 2026-11-04 (afternoon and evening) the same sweep ran for the software-shared SQ in the PMD at 2, 4 and 8
queues per SQ, slots claimed in burst order (SWSQ2xN) and fixed-stride placement (SWSQ2xNS): the last section,
findings 32 and 33.

Workbook with the charts: [../musq2x2-vs-rss2-work-128B-2026-11-02.xlsx](../musq2x2-vs-rss2-work-128B-2026-11-02.xlsx).
Write-up: findings 27 (MUSQ2x2), 28 (RSS2 against MUSQ2x2), 29 (RSS2 at 256 B) and 30 (MUSQ2x4 and MUSQ2x8) in
[../../musq-investigation.md](../../musq-investigation.md).

![Max dropless throughput against synthetic work, MUSQ2x2 and RSS2](musq2x2-vs-rss2-work.png)

| `--work fixed:` ns | Spin (benchmark), ns | MUSQ2x2 max, Mpps | per core | busy cyc/pkt | RSS2 max, Mpps | per core | busy cyc/pkt | MUSQ2x2 / RSS2 |
|---|---|---|---|---|---|---|---|---|
| 0 | 0 | 75.5 | 18.88 | 102 | 57.5 | 28.74 | 78 | 1.31 |
| 10 | 22 | 62 | 15.50 | 143 | 34.5 | 17.25 | 128 | 1.80 |
| 20 | 51 | 45 | 11.25 | 211 | 24.75 | 12.37 | 193 | 1.82 |
| 30 | 51 | 44.5 | 11.12 | 212 | 25.75 | 12.87 | 186 | 1.73 |
| 40 | 51 | 45 | 11.25 | 211 | 25.25 | 12.62 | 190 | 1.78 |
| 50 | 80 | 34 | 8.50 | 281 | 18.5 | 9.25 | 259 | 1.84 |
| 60 | 80 | 34 | 8.50 | 281 | 17.6 | 8.80 | 272 | 1.93 |
| 70 | 109 | 28.5 | 7.12 | 336 | 17.3 | 8.65 | 277 | 1.65 |
| 80 | 110 | 27 | 6.75 | 355 | 14.3 | 7.15 | 335 | 1.89 |
| 90 | 110 | 27 | 6.75 | 355 | 14.3 | 7.15 | 335 | 1.89 |
| 100 | 139 | 22.5 | 5.62 | 426 | 11.8 | 5.90 | 406 | 1.91 |
| 110 | 139 | 22.5 | 5.62 | 426 | 11.8 | 5.90 | 406 | 1.91 |
| 120 | 138 | 22.5 | 5.62 | 426 | 11.7 | 5.85 | 409 | 1.92 |
| 130 | 168 | 19.25 | 4.81 | 498 | 10.1 | 5.05 | 474 | 1.91 |
| 140 | 168 | 19.3 | 4.82 | 496 | 8.2 | 4.10 | 566 | 2.35 |
| 150 | 168 | 19.3 | 4.82 | 496 | 8.2 | 4.10 | 566 | 2.35 |
| 160 | 197 | 16.9 | 4.22 | 567 | 8.3 | 4.15 | 576 | 2.04 |
| 170 | 197 | 16.9 | 4.22 | 567 | 8.4 | 4.20 | 570 | 2.01 |
| 180 | 197 | 16.9 | 4.22 | 567 | 8.4 | 4.20 | 570 | 2.01 |
| 190 | 226 | 15 | 3.75 | 638 | 7.8 | 3.90 | 614 | 1.92 |
| 200 | 226 | 15 | 3.75 | 638 | 7.8 | 3.90 | 614 | 1.92 |

Per core = max / forwarding cores (4 and 2). Busy cyc/pkt = TSC cycles a forwarding core spends per packet at
the max (2.4 GHz), the spin included: it shows how long the spin really took in each loop (see the steps below).

## MUSQ2x2 against RSS2

- **With work, MUSQ2x2 forwards 1.8 to 1.9 times what RSS2 does, on twice the cores.** Wherever both loops spin
  the same (10 to 130 ns except 70, and 190 to 200), the ratio is 1.73 to 1.93: each MUSQ2x2 core carries 0.86
  to 0.97 of an RSS2 core's packets. Both are core-limited there (99 to 100 % busy), so the difference is the
  per-packet cost: at each step both loops share a MUSQ2x2 core spends about 20 TSC cycles (8 ns) more per
  packet than an RSS2 core (211 against 186 to 193 at 51 ns of spin, 355 against 335 at 110, 426 against 406 at
  139, 498 against 474 at 168, 638 against 614 at 226). Outside the spin that is 37 to 40 ns per packet under
  mu_sq and 26 to 33 under plain RSS.
- **Without work the difference is the send queues against the cores.** MUSQ2x2 75.5 Mpps with its 4 cores 80 %
  busy (the shared SQs refuse one step up); RSS2 57.5 with its 2 cores 94 % busy and never a TX refusal: 1.31
  times on twice the cores.
- **At turn edges the two loops do different work.** A request near the edge of a spin turn (70, 130 to 180 ns)
  can spin a turn more or less depending on the code around it. RSS2's 70 ns spins with its 50 and 60 ns (277
  against 272 cycles), so the ratio there is 1.65; RSS2's 140 and 150 ns spin one turn more than its 130 ns
  (566 against 474 cycles), with 160 to 180 (570 to 576), so the ratio is 2.35 and 2.0. Compare the cases at
  the busy cycles per packet, not at these points.
- **The start of traffic costs both, most at 10 ns.** With the start excluded, RSS2 ran clean up to 42.5 Mpps at
  10 ns against its strict 34.5 (19 % lower), MUSQ2x2 up to 69.5 against 62 (11 %); from 20 ns on the strict
  maxima are within a few percent of that, except RSS2's 140 ns (8.2 against 9.4).

## MUSQ2x2

| `--work fixed:` ns | Spin measured, ns | Max dropless, Mpps | Per core | CPU busy | Core ns/pkt | Of it outside the spin | Next step up fails with |
|---|---|---|---|---|---|---|---|
| 0 | 0 | 75.5 | 18.88 | 80.0 % | 53.0 | 53.0 | 76: 9,912 refused through the run (under 0.01 %) |
| 10 | 22 | 62 | 15.50 | 92.6 % | 64.5 | 42.0 | 62.5: 242 RX lost at the start |
| 20 | 51 | 45 | 11.25 | 99.0 % | 88.9 | 37.6 | 45.5: 36 RX lost at the start |
| 30 | 51 | 44.5 | 11.12 | 98.5 % | 89.9 | 38.6 | 45: 182 RX lost at the start |
| 40 | 51 | 45 | 11.25 | 99.2 % | 88.9 | 37.6 | 45.5: 37 RX lost at the start |
| 50 | 80 | 34 | 8.50 | 99.9 % | 117.7 | 37.3 | 34.5: 5,052 RX lost at the start |
| 60 | 80 | 34 | 8.50 | 99.9 % | 117.7 | 37.3 | 34.25: 589 RX lost through the run (under 0.01 %) |
| 70 | 109 | 28.5 | 7.12 | 99.8 % | 140.4 | 31.8 | 28.75: 11 RX lost at the start |
| 80 | 110 | 27 | 6.75 | 100.0 % | 148.2 | 38.6 | 27.25: 3 RX lost at the start |
| 90 | 110 | 27 | 6.75 | 100.0 % | 148.2 | 38.6 | 27.25: 61 RX lost through the run (under 0.01 %) |
| 100 | 139 | 22.5 | 5.62 | 100.0 % | 177.8 | 39.0 | 22.75: 0.06 % RX lost |
| 110 | 139 | 22.5 | 5.62 | 100.0 % | 177.8 | 39.1 | 22.75: 0.22 % RX lost |
| 120 | 138 | 22.5 | 5.62 | 100.0 % | 177.8 | 39.9 | 22.75: 0.05 % RX lost |
| 130 | 168 | 19.25 | 4.81 | 100.0 % | 207.8 | 39.9 | 19.5: 0.42 % RX lost |
| 140 | 168 | 19.3 | 4.82 | 100.0 % | 207.3 | 39.4 | 19.4: 7,791 RX lost through the run (under 0.01 %) |
| 150 | 168 | 19.3 | 4.82 | 100.0 % | 207.3 | 39.4 | 19.4: 0.01 % RX lost |
| 160 | 197 | 16.9 | 4.22 | 100.0 % | 236.7 | 39.6 | 17: 0.15 % RX lost |
| 170 | 197 | 16.9 | 4.22 | 100.0 % | 236.7 | 39.6 | 17: 0.21 % RX lost |
| 180 | 197 | 16.9 | 4.22 | 100.0 % | 236.7 | 39.6 | 17: 0.18 % RX lost |
| 190 | 226 | 15 | 3.75 | 100.0 % | 266.7 | 40.4 | 15.1: 0.06 % RX lost |
| 200 | 226 | 15 | 3.75 | 100.0 % | 266.7 | 40.5 | 15.1: 0.07 % RX lost |

Core ns/pkt = 4 cores × 1000 / forwarded Mpps; the spin is what `--work fixed:<ns>` really costs (next
section). The drop counts in the last column are over the whole run, start of traffic included.

- **The synthetic work moves in steps of 29 ns, so the curve is a staircase.** The spin
  (`busy_wait_cycles`, src/work.hpp) is `while (rdtsc() - start < cycles) rte_pause();`. On this Xeon
  Silver 4314 (Ice Lake) one turn costs about 70 TSC cycles, PAUSE 38 and RDTSC 27: 29 ns at 2.4 GHz. A
  request is rounded up to whole turns: 10 ns spins 22.5, 20 to 40 ns spin 51, 50 and 60 spin 80, 70 to
  90 spin 109, 100 to 120 spin 139, 130 to 150 spin 168, 160 to 180 spin 197, 190 and 200 spin 226
  (`harness/spin_cost.c`, the same loop on an idle core; `spin-cost.csv`). So the 21 requested points are
  9 different amounts of work, and points on one step measure the same thing twice or three times (20, 30,
  40 ns: 45, 44.5, 45 Mpps; 160 to 180 ns: 16.9 each). Finding 18 saw the excess ("the spin costs its nominal
  cycles plus 30 to 90"); this is its cause. Every campaign with `--work` used the same spin, so their
  comparisons hold, but their work axis is low by up to 29 ns (finding 18's "50 ns" spun 80). Near a turn edge
  the forwarding loop can end a turn early or late: MUSQ2x2's 70 ns falls between its 50 and its 80 ns.
- **Without work the shared SQs are the limit, from 10 ns on the cores are.** 0 ns: 75.5 Mpps, cores at 80 %,
  the next step refuses on TX (finding 24 measured 75 the same way). From 20 ns of requested work all 4
  cores are at 99 to 100 % at the max and each step above it loses on RX.
- **Outside the spin a packet costs a core 37 to 40.5 ns, at every step from 20 ns on.** So the max dropless
  rate is 4 cores × 1000 / (39 + spin) Mpps, the cores' capacity (70 ns, at a turn edge, gives 31.8).
- **The start of traffic sets the limit, not the steady state.** At 7 of the 21 points (10 to 80 ns except 60)
  the step above the max loses packets (3 to 5,052) only at the start of traffic, in its first two seconds,
  which the full-rate windows leave out; at 60, 90 and 140 ns it loses 61 to 7,791 through the run, under
  0.01 %. Under mu_sq one lost packet puts its lane a row out of step, so the rest of the run comes back 9 to
  43 % reordered. The cost is largest at 10 ns: runs from 62.5 to 69.5 Mpps lost nothing
  in their steady part (71.5 forwarded at most) but 192 to 3,628 packets at the start (63.5 and 64 passed
  once each and failed once), so the max is 62.
  From 20 ns on, the max is 0.4 to 4.5 % below the most the cores forwarded in any run at that point (20 ns:
  45 against 46.8, 200 ns: 15.0 against 15.09); from 100 ns on the step above fails in the steady part too.
  The RX rings are 1,024 entries per queue (`--rxd 1024`, finding 24's setting); a deeper ring would
  likely absorb more of that start, not measured here.
- **Two rings make no difference once there is work.** Finding 18's one ring of 4 lanes on 4 cores forwarded
  34.8 and 23.2 Mpps under overload at 50 and 100 ns (which spun 80 and 139); MUSQ2x2 carries 34 and 22.5
  with nothing lost. The second ring's lead (75.5 against 44 for one ring of 2 lanes, finding 25) holds only
  without work.
- **Every passing run is loss-free over its whole run.** In all 116 runs that passed: 0 refused, 0 lost at
  RX, 0 reorders, every request answered, start of traffic included. Every failing run lost packets at the
  DUT; no run reordered without a drop. In 2 passing runs just after the NIC reset (150 ns, 00:23 and 00:25)
  danger51's port sent one frame more than danger50 counted, while the test traffic itself matched exactly
  (requests sent = responses received at danger50): not test traffic, most likely one of the 2 MAC control
  frames the port sent after the reset (`tx_pause_ctrl_phy` 2; no per-priority pause, PFC and global pause off).

## RSS2

| `--work fixed:` ns | Max dropless, Mpps | Per core | CPU busy | Busy cyc/pkt | Steady part clean up to (lower bound) | Next step up fails with |
|---|---|---|---|---|---|---|
| 0 | 57.5 | 28.74 | 94.2 % | 78 | 57.5 | 58: 952,384 RX lost at the start |
| 10 | 34.5 | 17.25 | 92.3 % | 128 | 42.5 | 35: 139 RX lost at the start |
| 20 | 24.75 | 12.37 | 99.9 % | 193 | 25.5 | 25: 4,890 RX lost through the run (under 0.01 %) |
| 30 | 25.75 | 12.87 | 100.0 % | 186 | 25.75 | 26: 12 RX lost at the start |
| 40 | 25.25 | 12.62 | 100.0 % | 190 | 26 | 25.5: 104 RX lost at the start |
| 50 | 18.5 | 9.25 | 100.0 % | 259 | 18.5 | 18.75: 0.74 % RX lost |
| 60 | 17.6 | 8.80 | 100.0 % | 272 | 17.7 | 17.7: 2,615 RX lost at the start |
| 70 | 17.3 | 8.65 | 100.0 % | 277 | 17.4 | 17.4: 35 RX lost at the start |
| 80 | 14.3 | 7.15 | 100.0 % | 335 | 14.4 | 14.4: 290 RX lost through the run (under 0.01 %) |
| 90 | 14.3 | 7.15 | 100.0 % | 335 | 14.3 | 14.4: 1,820 RX lost through the run (under 0.01 %) |
| 100 | 11.8 | 5.90 | 100.0 % | 406 | 11.8 | 11.9: 0.08 % RX lost |
| 110 | 11.8 | 5.90 | 100.0 % | 406 | 11.8 | 11.9: 0.27 % RX lost |
| 120 | 11.7 | 5.85 | 100.0 % | 409 | 11.8 | 11.8: 624 RX lost through the run (under 0.01 %) |
| 130 | 10.1 | 5.05 | 100.0 % | 474 | 10.1 | 10.2: 0.72 % RX lost |
| 140 | 8.2 | 4.10 | 97.0 % | 566 | 9.4 | 8.3: 9,514 RX lost at the start |
| 150 | 8.2 | 4.10 | 96.9 % | 566 | 8.5 | 8.3: 13,650 RX lost at the start |
| 160 | 8.3 | 4.15 | 99.9 % | 576 | 8.5 | 8.4: 2,686 RX lost at the start |
| 170 | 8.4 | 4.20 | 100.0 % | 570 | 8.7 | 8.5: 2,674 RX lost at the start |
| 180 | 8.4 | 4.20 | 100.0 % | 570 | 8.6 | 8.5: 1,739 RX lost at the start |
| 190 | 7.8 | 3.90 | 100.0 % | 614 | 7.8 | 7.9: 0.62 % RX lost |
| 200 | 7.8 | 3.90 | 100.0 % | 614 | 7.8 | 7.9: 0.55 % RX lost |

"Steady part clean up to": the highest rate tried at that point whose full-rate windows lost nothing (start of
traffic excluded); a lower bound, since the search does not look far above the strict max.

- **The cores are RSS2's limit at every point; its send queues never are.** Not one TX refusal in all 203 RSS2
  runs with `--txd 8192` (finding 24's RSS2, with `--txd 1024`, refused 366 at the start at 60 Mpps). Without
  work its 2 cores forward 57.5 Mpps at 94 % busy, 78 cycles per packet; from 20 ns on they are at 97 to 100 %
  and the step above fails on RX.
- **Outside the spin a packet costs an RSS2 core 26 to 33 ns** where its loop spins as the benchmark says (20 to
  130 ns except 70, and 190 to 200): about 2,000 / (30 + spin) Mpps.
- **Its spin steps differ from the benchmark's at 70 and 140 ns.** The busy cycles per packet group RSS2's points
  as 20 to 40, 50 to 70, 80 to 90, 100 to 120, 130, 140 to 180 and 190 to 200, about 70 cycles apart, except
  140 to 180 (566 to 576) against 190 to 200 (614). So in this loop 70 ns spins as long as 60, and 140 and 150
  spin as long as 160 to 180, one turn more than 130.
- **Start-of-traffic drops come at random.** At 11 of the 21 points the step above the max loses packets only
  at the start of traffic, in its first two seconds (12 to 13,650; 952,384 at 0 ns); at 4 (20, 80, 90, 120 ns)
  it loses 290 to 4,890 through the run, under 0.01 %; at the other 6 (50, 100, 110, 130, 190, 200) 0.08 to
  0.74 % at RX all along. Of the 40 RSS2 runs that failed with no more than 0.01 % lost, 35 lost their packets
  at the start. At 10 ns, runs from 35 to 42.5 Mpps each lost 126 to 2,215 packets at the start about one time
  in three, so 3 clean runs in a row came only at 34.5: the strict max there is 19 % below what the steady
  state carries. At the same rate, a run that lost packets at the start often ran 2 to 5 points less busy
  afterwards (37.5 Mpps: 92.3 % against 96.3 and 96.4 %), the two levels of finding 10.
  On one spin step the strict max varies by up to 5 % (20 to 40 ns: 24.75, 25.75, 25.25; 50 and 60: 18.5,
  17.6), which is the spread of these random drops.
- **Every passing run is loss-free over its whole run.** In all 123 RSS2 runs that passed: 0 refused, 0 lost at
  RX, start of traffic included, and port counters equal across the link both ways. Every failing run lost
  packets at the DUT.

## MUSQ2x4 and MUSQ2x8: 2 groups of 4 and 8 lanes (2026-11-04)

The same search for 2 mu_sq groups of 4 and of 8 lanes, one core per lane: MUSQ2x4 on lcores 14, 16, 20 to 30
(main lcore 18), MUSQ2x8 on every CPU of the NIC's NUMA node, 0 to 30 (main lcore 31, on the other node, prints
the stats only). Both keep MUSQ2x2's 4096 descriptors per lane: `--txd 16384` and `32768` per shared ring.
Requester, flows (one per group) and pass rule as for MUSQ2x2. MUSQ2x4 00:10 to 01:08 (167 runs), MUSQ2x8 01:08
to 02:14 (171 runs); the sweep reset the NIC firmware once, at 01:26, before the SQ numbers reached 0x8000.

| `--work fixed:` ns | spin, ns | MUSQ2x2 (4 cores) | MUSQ2x4 (8 cores) | busy % | MUSQ2x8 (16 cores) | busy % | RSS2 (2 cores) |
|---|---|---|---|---|---|---|---|
| 0 | 0 | 75.5 | 71.5 | 53 | 50 | 38 | 57.5 |
| 10 | 22 | 62 | 67.5 | 66 | 50 | 43 | 34.5 |
| 20 | 51 | 45 | 62.5 | 82 | 48 | 53 | 24.75 |
| 30 | 51 | 44.5 | 62 | 82 | 47 | 54 | 25.75 |
| 40 | 51 | 45 | 62 | 82 | 46.5 | 54 | 25.25 |
| 50 | 80 | 34 | 61.5 | 96 | 47 | 60 | 18.5 |
| 60 | 80 | 34 | 62.5 | 98 | 46.5 | 60 | 17.6 |
| 70 | 109 | 28.5 | 57 | 100 | 47 | 64 | 17.3 |
| 80 | 110 | 27 | 53.5 | 100 | 46.5 | 66 | 14.3 |
| 90 | 110 | 27 | 53.5 | 100 | 46.5 | 66 | 14.3 |
| 100 | 139 | 22.5 | 44.5 | 100 | 47 | 71 | 11.8 |
| 110 | 139 | 22.5 | 44.5 | 100 | 47.5 | 72 | 11.8 |
| 120 | 138 | 22.5 | 44.5 | 100 | 46.5 | 72 | 11.7 |
| 130 | 168 | 19.25 | 36.5 | 99 | 46.5 | 77 | 10.1 |
| 140 | 168 | 19.3 | 38.5 | 100 | 47.5 | 78 | 8.2 |
| 150 | 168 | 19.3 | 38.5 | 100 | 46.5 | 77 | 8.2 |
| 160 | 197 | 16.9 | 33.75 | 100 | 47 | 83 | 8.3 |
| 170 | 197 | 16.9 | 33.75 | 100 | 47 | 83 | 8.4 |
| 180 | 197 | 16.9 | 33.75 | 100 | 47 | 83 | 8.4 |
| 190 | 226 | 15 | 30 | 100 | 47 | 88 | 7.8 |
| 200 | 226 | 15 | 30 | 100 | 46.5 | 88 | 7.8 |

Max dropless throughput in Mpps; busy % = the forwarding cores' average at the max.

- **Once the cores are the limit, MUSQ2x4 forwards twice what MUSQ2x2 does.** From 70 ns on (cores 99 to 100 %
  busy) the ratio is 1.98 to 2.0, except 1.90 at 130 ns (36.5, a low draw; 140 and 150 ns spin the same and give
  38.5). At each spin step both spend the same busy cycles per packet (336, 355 to 358, 426 to 430, 496 to 498,
  567 to 568, 638), so a core costs the same in a group of 4 lanes as in a group of 2.
- **Below that the two shared SQs are the limit, and they carry less the more lanes share them.** At 0 ns:
  75.5, 71.5 and 50 Mpps for 2, 4 and 8 lanes per ring, the cores 80, 53 and 38 % busy, and every step above
  is refused at TX. MUSQ2x4's rings also carry less as its cores get busier: 71.5 at 0 ns, 61.5 to 62.5 from
  20 to 60 ns (82 to 98 % busy), refused at TX one step up each time. Why was not measured. (Its 10 ns point,
  67.5, failed one step up on refusals at the start of traffic only, which then break the order.)
- **MUSQ2x8 stays at the rings' limit up to 200 ns.** 46.5 to 50 Mpps at every point (about 23 to 25 per ring),
  refused at TX one step up at every point (at 190 and 200 ns all of it in the last second of traffic, 1.5 to
  2.1 M packets, outside the full-rate windows), while its 16 cores go from 38 to 88 % busy. So it forwards less than MUSQ2x4 up to 90 ns (47 against 53.5 to 71.5) and more from
  100 ns (47 against 44.5, 30 at 200 ns). Its cores also spend more per packet (292 busy cycles at 0 ns against
  141, 727 at 226 ns of spin against 638): at about 3 Mpps per core each loop pass handles fewer packets.
- **Not separated: ring size and lanes per ring.** MUSQ2x8's rings have 32768 descriptors. Finding 16's single
  ring of 8 lanes at `--txd 8192` carried 41.5 Mpps alone, against about 25 per ring here. Runs at 0 ns with
  `--txd 8192` and `16384` would tell how much of the drop comes from the ring size.
- Every passing run lost nothing over the whole run and kept the order (115 of MUSQ2x4's 167 runs, 101 of
  MUSQ2x8's 171): 0 refused, 0 lost at RX, 0 reorders, port counters equal across the link both ways.
- The firmware reset changed nothing measurable: at 40 ns, 48 Mpps passed once before it and 47.5 once after,
  both then failing a repeat; the rings' limit varies by about 1 Mpps from run to run.

## RSS2 at 256 B, no work (2026-11-03)

Does RSS2's core limit depend on the frame size? The same search at 0 ns with the requester's `--frame-size 256`,
everything else as at 128 B, after a reboot of both hosts with the host setup restored (hugepages, pause off on
both, governor, NUMA balancing and IRQs on danger51). 10 runs, 23:11 to 23:16; the workbook's "Other frames"
sheet.

| frame | max dropless (target), Mpps | offered = forwarded, Mpps | per core | Gbit/s | CPU busy % | busy cyc/pkt | one step up |
|---|---|---|---|---|---|---|---|
| 128 B | 57.5 | 57.49 | 28.74 | 68.1 | 94.2 | 78.5 | 58: 952,384 lost at the start of traffic |
| 256 B | 56 | 54.92 | 27.46 | 121.3 | 90.4 | 78.8 | 56.5: the requester offers only 55.0 |

- **Same cost per packet.** 78.8 busy cycles at 256 B against 78.5 at 128 B; the responder never reads the payload.
  At 54.9 Mpps the cores are 90.4 % busy, which scales to 94.6 % at 57.5 Mpps (94.2 % there at 128 B).
- **The generator stops first.** The requester's TX holds at 55.0 to 55.3 Mpps whatever the target (its 8 lcores
  98 % busy, its TX rings of 1024 refusing about 0.34 Mpps each), so 54.9 Mpps is a lower bound for the DUT. The
  first 4 runs had no MPRQ on the requester and stopped at 52.7 to 53.0 Mpps; they are kept apart in
  `runs-rss2-256B-req-no-mprq.csv` (tags `rss2_256B_nomprq_*`). Above 128 B the harness now gives the
  requester MPRQ (`REQ_MPRQ` in `sweep.py`).
- **Not the port.** No run had a NIC discard: the 256 B RX DMA limit of about 66 Mpps (docs/throughput.md) is
  above this.
- The 6 runs with MPRQ lost nothing over the whole run; of the 4 without it, the 58 Mpps run lost 33,332 packets
  at the start of traffic.

## Method

- DUT danger51, main lcore 18, a fresh DUT per run, prom-dpdk at -O3, performance governor, numa_balancing 0,
  pause off, RX rings `--rxd 1024`, TX rings `--txd 8192`, 1 packet per WQE, plus `--work fixed:<ns>`.
  - MUSQ2x2 exactly as in finding 24 (`musq2x2_t8k`), `build-ppw1-o3`: lcores 20, 22, 24, 26, `--doca-mode
    esp_rr --musq-groups 2`, 2 lanes per group, `--devargs mu_sq_comp_n=128 --db-wqes 128`.
  - MUSQ2x4 and MUSQ2x8 the same with 4 and 8 lanes per group: lcores 14, 16, 20 to 30 and 0 to 30 (even), main
    lcore 18 and 31, `--txd 16384` and `32768` (4096 descriptors per lane, as MUSQ2x2).
  - RSS2 as in finding 24 (`rss2`) but with `--txd 8192` instead of 1024, like MUSQ2x2's rings,
    `build-nodoca-ppw1-o3`: lcores 20, 22, `--doca-mode none --musq-group 0 --rx-burst 64 --tx-burst 64`, one
    RX queue and one SQ per core, the PMD's SEND WQEs (`txq_mpw_en=0`).
- Requester danger50, 8 lcores, paced, 7 s of traffic, 128 B requested. MUSQ2x2: ESP encapsulated by its NIC,
  126 B on the wire, 2 flows (1.1.1.1 and 1.1.1.2 to 2.2.2.2), one per group (checked by the DUT's
  `--hash-probe` in every run), one SA per flow. RSS2: UDP, 128 B, source ports 1025 to 2048, spread by RSS
  (the cores' RX rates stay equal within 0.01 Mpps).
- Pass: nothing refused and nothing lost at RX over the whole run, start of traffic included (and at most 0.01 %
  of either over the DUT's 1 s windows at full rate, first and last dropped), offered at least 98 % of the
  target, and for MUSQ2x2 no ESP SN reorder at the requester. MUSQ2x2's runs were judged by the 0.01 % rule
  and the order check; under mu_sq any drop breaks the order, and none of its passing runs had a drop, so
  both cases meet the same rule.
- Search per work point: start just below a predicted rate, step up 4 resolution steps while passing (down
  while failing), bisect to the resolution (0.5 Mpps from 40 Mpps, 0.25 from 20, 0.1 below), then 3 passing
  runs at the reported rate, one step lower otherwise. MUSQ2x2 6 to 16 runs per point, 197 in all; RSS2 6 to
  27, 203 in all.
- CPU busy %: the share of a core's cycles in loop passes that handled at least one packet.

## Limits of these numbers

- 7 s runs, one start of traffic each. The start is what fails first at many points, at random, so a strict
  max is a sample: on one spin step it varies by up to 5 %. A different start (ramp, warmer DUT) or a deeper
  RX ring could move it.
- The requester's NIC drops part of the responses above about 27 Mpps per flow (finding 24), after the wire;
  that affects only MUSQ2x2's 0 and 10 ns points' order check, which still found the reorders of the failing
  runs. The requester's "Req lost" row is not a loss: the responder marks a packet as a response only in
  `--work header` mode, so with `--work fixed` the requester matches none; the port counters are the check.
- The spin lengths come from a benchmark on an idle core; in the forwarding loops a turn can end earlier or
  later near its edge (MUSQ2x2's 70 ns, RSS2's 70 and 140 to 150 ns). The busy cycles per packet show what
  each point really cost.
- The NIC firmware asserted at 23:37:12 on 2026-11-02; every run was made on a healthy NIC (no health event
  in the kernel log from the 21:54 reboot to 23:37:12, firmware syndrome 0 after the reset and before and
  after every run since). The assert came at the first DUT start whose mu_sq SQ numbers reached 0x8000: each
  MUSQ2x2 start takes the next 0x80, and the firmware's own trace reports a reference count below zero while
  freeing the pages of qpi 0x8000 (finding 27; `fw-assert/`). About 220 MUSQ2x2 starts fit before that; the
  reset (`devlink dev reload pci/0000:17:00.1 action fw_activate`) restarts the numbering. MUSQ2x2's 150 ns
  runs made just before the assert are in runs-musq2x2.csv; that point was searched again after the reset.
- Since 2026-11-04 the sweep reads every DUT start's SQ numbers (`MUSQ: mu_sq group g: ... SQN a..b`; 0x80
  per start, one 0x40 block per group, for 2, 4 and 8 lanes alike) and stops before a start could reach 0x8000,
  or with `--fw-reset` resets the firmware and restores the port (up, pause off, IRQs on the odd CPUs). The user
  allowed resets for these sweeps; it reset once, at 01:25:55 on 2026-11-04 with the SQ numbers at 0x7e87
  (`fw-resets.log`). No firmware error occurred in the MUSQ2x4 and MUSQ2x8 sweeps.

## Run

On danger51, from the repo root, with nothing else using the NICs:

```sh
H=docs/results/musq2x2-work-2026-11-02/harness
$H/sweep.py --case rss2 --dry-run      # checks and commands, no traffic
$H/sweep.py --case rss2                # every work point not yet in points-rss2.csv, then the workbook
$H/sweep.py --case musq2x2 --work 150  # some points only
$H/sweep.py --case musq2x8 --fw-reset  # reset the NIC firmware when the SQ numbers near 0x8000 or it is in error
$H/sweep.py --report                   # only rebuild the workbook and the PNG
$H/sweep.py --case rss2 --frame 256 --work 0   # another frame size: points-rss2-256B.csv, runs-rss2-256B.csv
gcc -O2 -o /tmp/spin_cost $H/spin_cost.c && taskset -c 10 /tmp/spin_cost > docs/results/musq2x2-work-2026-11-02/spin-cost.csv
```

The sweep checks the NIC firmware (`devlink health diagnose`) before and after every run and stops if it is in
error.

## Files

| file | content |
|---|---|
| `../musq2x2-vs-rss2-work-128B-2026-11-02.xlsx` | the results: summary side by side, charts (max against work requested and against the spin measured, per core, core time per packet, CPU), table per point and case, every run |
| `points-<case>.csv` (musq2x2, musq2x4, musq2x8, swsq2x2[s], swsq2x4[s], swsq2x8[s], rss2) | one row per work point: the max, forwarded, CPU, the failing step above it |
| `runs-<case>.csv` | one row per run: rates, loss over the full-rate windows and over the whole run, CPU, order check, port counters of both hosts |
| `points-rss2-256B.csv`, `runs-rss2-256B.csv` | the same at 256 B, 0 ns, requester with MPRQ |
| `runs-rss2-256B-req-no-mprq.csv` | the 4 runs at 256 B before the requester had MPRQ: the generator's limit without it |
| `spin-cost.csv` | what each `--work fixed:<ns>` really spins, TSC cycles and ns |
| `musq2x2-vs-rss2-work.png` | the first two charts, for this page |
| `sweep.log` | one line per run, as printed |
| `fw-resets.log` | the firmware resets made by the sweep (`--fw-reset`): time and the highest SQ number before it |
| `raw/` | each run's DUT log and per-second stats CSV and requester log (prefixed by case: none for MUSQ2x2, `musq2x4_`, `musq2x8_`, `rss2_`, at 256 B `rss2_256B_`); `*.fail<time>.log` are the three starts that failed on the firmware error |
| `fw-assert/` | the firmware assert: devlink health dump with the firmware trace, kernel logs of both incidents, SQ numbers per DUT start |
| `harness/` | `sweep.py` (runner and search, `--case`, `--frame`, `--fw-reset`), `build_xlsx.py` (workbook), `plot.py` (PNG), `spin_cost.c` (spin benchmark) |

## The software-shared SQ in the PMD: 2, 4 and 8 queues per SQ (2026-11-04, 11:05 to 19:41)

MUSQ2x2's, MUSQ2x4's and MUSQ2x8's layouts, cores, rings, traffic and pass rule on the PMD's software-shared SQ
(`--sw-sq N`, prom-dpdk devarg `sw_sq_log_grp_size`; `docs/results/sw-sq-pmd-2026-11-04/` and finding 31 for what
it is): 2 shared SQs x N queues, N = 2, 4, 8 (4, 8 and 16 cores; `--txd` 8192, 16384, 32768; `--rxd 1024`), 1
packet per WQE, `mu_sq_comp_n=128`, the requester's NIC-encapsulated ESP with one flow per group, `MUSQ_BUILD=o3`.
Two placements: `swsq2xN` claims its slots in burst order (one atomic add per burst; a flow round-robinned over the
queues is reordered within a burst by design, so no order check) and `swsq2xNs` places queue i's k-th packet at
slot k*N+i, mu_sq's own placement, held to the same order check as the mu_sq cases. Cases `swsq2x2` and `swsq2x2s`
11:05 to 13:22 (their 0 and 10 ns points redone 19:19 to 19:41, see below), `swsq2x4s` 14:35 to 15:34, `swsq2x4`
to 16:32, `swsq2x8s` to 17:41, `swsq2x8` to 18:53; one firmware reset (15:27). The table and the per-size charts are
in the workbook; the PNG above has one row per size.

| `--work` ns | spin ns | MUSQ2x2 | SWSQ2x2 | SWSQ2x2S | MUSQ2x4 | SWSQ2x4 | SWSQ2x4S | MUSQ2x8 | SWSQ2x8 | SWSQ2x8S | RSS2 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | 0 | 75.5 | 71.5 | 74 | 71.5 | 70.5 | 72 | 50 | 65.5 | 64 | 57.5 |
| 10 | 22 | 62 | 59.5 | 52 | 67.5 | 68.5 | 68.5 | 50 | 62.5 | 61 | 34.5 |
| 20 | 51 | 45 | 40.5 | 41 | 62.5 | 64 | 65 | 48 | 57 | 61 | 24.75 |
| 30 | 51 | 44.5 | 41 | 41.25 | 62 | 64.5 | 64 | 47 | 57 | 59 | 25.75 |
| 40 | 51 | 45 | 40.5 | 40.25 | 62 | 63 | 64.5 | 46.5 | 57.5 | 57.5 | 25.25 |
| 50 | 80 | 34 | 31.25 | 31.25 | 61.5 | 61 | 60.5 | 47 | 55.5 | 55.5 | 18.5 |
| 60 | 80 | 34 | 31.25 | 31.5 | 62.5 | 61 | 60 | 46.5 | 57 | 58.5 | 17.6 |
| 70 | 109 | 28.5 | 25.75 | 25.75 | 57 | 53 | 53 | 47 | 59.5 | 60.5 | 17.3 |
| 80 | 110 | 27 | 25.25 | 25.5 | 53.5 | 49.5 | 49.5 | 46.5 | 58.5 | 58 | 14.3 |
| 90 | 110 | 27 | 25.5 | 25.25 | 53.5 | 49.5 | 49.5 | 46.5 | 56 | 57.5 | 14.3 |
| 100 | 139 | 22.5 | 21.5 | 21.25 | 44.5 | 42 | 41 | 47 | 57.5 | 58.5 | 11.8 |
| 110 | 139 | 22.5 | 21.5 | 21.4 | 44.5 | 38.75 | 41.75 | 47.5 | 56 | 58 | 11.8 |
| 120 | 138 | 22.5 | 20.2 | 21.4 | 44.5 | 42 | 41.75 | 46.5 | 55.5 | 57 | 11.7 |
| 130 | 168 | 19.25 | 18.6 | 18.5 | 36.5 | 36.5 | 36.25 | 46.5 | 59.5 | 56.5 | 10.1 |
| 140 | 168 | 19.3 | 18.6 | 18.5 | 38.5 | 36.5 | 36.25 | 47.5 | 59 | 59.5 | 8.2 |
| 150 | 168 | 19.3 | 18.6 | 18.5 | 38.5 | 36.5 | 36.25 | 46.5 | 58 | 59.5 | 8.2 |
| 160 | 197 | 16.9 | 16.3 | 16.2 | 33.75 | 32.25 | 32 | 47 | 57 | 59 | 8.3 |
| 170 | 197 | 16.9 | 16.3 | 16.2 | 33.75 | 32.25 | 32 | 47 | 59 | 57 | 8.4 |
| 180 | 197 | 16.9 | 16.3 | 16.2 | 33.75 | 32.25 | 32 | 47 | 54.5 | 58.5 | 8.4 |
| 190 | 226 | 15 | 14.6 | 14.5 | 30 | 28.75 | 28.75 | 47 | 57 | 57 | 7.8 |
| 200 | 226 | 15 | 14.6 | 14.5 | 30 | 28.75 | 28.5 | 46.5 | 57.5 | 58 | 7.8 |

- **2 queues per SQ**: 0.94 of MUSQ2x2 on average (0.86 to 0.97 by point), both placements; 71.5 and 74 against
  75.5 Mpps at 0 ns. Per core apart from the spin, at the core-limited points (20 ns on): 178 and 181 busy cycles
  per packet against MUSQ2x2's 157 and RSS2's 149: the sharing in software costs a core about 24 cycles per packet
  more than a mu_sq lane, 32 more than a plain RSS core, where mu_sq's hardware merge costs 8. Against RSS2: 1.8
  times on twice the cores, as MUSQ2x2.
- **4 queues per SQ**: equal to MUSQ2x4 within the search's step at 0 to 60 ns (1.01 to 1.04; 72 against 71.5 at
  0 ns, the two plain SQs draining what the two mu_sq rings drain), 0.93 to 0.96 from 70 ns on where the cores
  limit; 0.97 on average. Per core apart from the spin 192 and 193 cycles against MUSQ2x4's 166 (+26). The 110 ns
  claims point (38.75) is a search landing one step low, as 120 ns at 2 queues was.
- **8 queues per SQ**: 1.23 times MUSQ2x8 at every point, 55 to 65 Mpps against 47 to 50. MUSQ2x8 sits at its
  rings' 47 Mpps (finding 30); two plain SQs under 8 queues each drain 57 to 65, below the 72 of 4 queues per SQ
  (the 8-way contention on the doorbell lock and the bitmap words costs the SQ wall about 10 Mpps), and 16 cores
  never limit below 160 ns of work. Where they do (190 to 200 ns): 210 busy cycles per packet apart from the spin.
- **Claims and stride are equal** within the search's step at every size and work level; the stride placement's
  exact order (MUSQ2x4's and MUSQ2x8's order check passes at every point) costs nothing.
- **What stops them** one step up: at 2 and 4 queues drops at the start of traffic as for mu_sq (DROP, with ORDER
  for stride), at 8 queues the SQs refusing (TX) as for MUSQ2x8.

**The mempool, found on the way.** The first `swsq2x4s` sweep gave 37.5 Mpps at 0 ns, the SQs pinned at their
in-flight bound while draining a third of their rate and the cores half idle (74 Mpps offered, 24 forwarded, 61 %
refused). Single runs ruled out the CQ (now sized at 4 x the outstanding requests), the placement, `mu_sq_comp_n`,
the in-flight count (devarg `sw_sq_inflight`, 7936 on a 16384 ring: still collapsed) and the ring size alone (2
queues on 16384: 43 Mpps when full). It was the mempool: the app sized a group's pool from `--txd` per lcore plus
the shared ring, 262,143 mbufs (512 MB) for 4 lcores on a 16384 ring; with `--pool-size 131071` the same ring
forwards 72 Mpps, and an 8192 ring with a 262,143 pool collapses to 24. Two such pools make a 1 GB DMA working set,
which this NIC cannot drain at full rate; mu_sq and RSS never see it with per-lane pools of 16 to 32K. The app now
sizes a `--sw-sq` group's pool for what it holds (N RX rings, one SQ, bursts, caches: 32,767 for 4 queues on 16384,
8192 or 32,767 for 2 queues) and has `--pool-size` for experiments. The 2 x 2 sweeps had run with 65,535-mbuf pools;
at 74 Mpps offered a single run forwards the same with 16,383 or 65,535, so their 20 to 200 ns points (CPU-bound)
stand, and their 0 and 10 ns points were redone with the new sizing (19:19 to 19:41: stride 74 and 52 against
70 and 53.5 before, claims 71.5 and 59.5 against 73 and 56; the 0 to 10 ns points of the order-checked cases
scatter by a few Mpps from run to run, since one packet lost at the start of traffic fails a run). The runs,
points and logs of the oversized pools are in `raw/pool-oversized/`. A first attempt at the redo started the ladder
at the 200 ns rate (14.5 Mpps, the harness's "never above the previous point" taking the highest work point done)
and climbed in 0.4 Mpps steps until a chance 24-packet loss at 39.3 ended it; `predict()` now bounds a point by the
points at less work only, and that run's 67 results stay in `runs-swsq2x2s.csv`.
