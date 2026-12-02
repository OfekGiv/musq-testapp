# What a packet costs on RSS with one core, on a mu_sq group of two lanes and on a sw-sq group of two lanes (2026-12-01)

Finding 68 of [docs/musq-investigation.md](../../musq-investigation.md). The request, the run card and what was
agreed during the run are in [run-card.md](run-card.md); the workbook is
[cost-1x2-2026-12-01.xlsx](../cost-1x2-2026-12-01.xlsx).

**The question.** Findings 66 and 67 measured sw-sq's synchronisation and mu_sq's ownership transfers one at a
time. Here the three designs are put side by side on one flow, where the cores are the limit: RSS with one core, one
mu_sq group of two lanes, one sw-sq group of two lanes. What does a packet cost on each, how much of it is sw-sq's
synchronisation and how much is the ring, and what do those costs weigh without work and through real network
functions (NAT, LB)?

## Result in short

Strict maxima (3 of 3), one flow, burst 32, all prefetchers on; the rings in the configuration of record. Every
point stops on RX loss with its cores 98-100 % busy, so every point is core-limited. **Every figure here is in
order** (order is a pass criterion, section "Order" below).

| Work | RSS, 1 core | mu_sq 1x2 | sw-sq 1x2 | sw-sq / mu_sq | mu_sq / RSS, a flow | mu_sq / RSS, a core |
|---|---|---|---|---|---|---|
| no work | 31.5 Mpps | 35.5 | 29.25 | 0.82 | 1.13 | 0.56 |
| NAT | 16.1 | 23.5 | 20.75 | 0.88 | 1.46 | 0.73 |
| LB | 23.25 | 30.5 | 25.75 | 0.84 | 1.31 | 0.66 |

| Cycles a packet a core at the maximum | RSS, 1 core | mu_sq 1x2 | sw-sq 1x2 | sw-sq - mu_sq | mu_sq - RSS |
|---|---|---|---|---|---|
| no work | 76.0 | 134.9 | 163.8 | +28.8 | +58.9 |
| NAT | 148.8 | 203.8 | 230.8 | +27.0 | +55.1 |
| LB | 103.0 | 157.0 | 186.0 | +29.0 | +54.0 |

- **sw-sq's synchronisation costs a core 27-29 cycles a packet over a mu_sq lane, the same with and without work.**
  25-27 of them are in the TX functions and 3-4 in RX. At 31.6 packets a send pass that is 850-890 cycles a send
  pass. It is 18 % of the throughput without work, 16 % through LB and 12 % through NAT.
- **A mu_sq lane costs 53-59 cycles a packet over an RSS core, also the same with and without work.** 32-34 are in
  the app (the elastic loop with the SN carrier, and the recovery's placement), 22-23 in the TX function and 3-7 in
  RX. Without the elastic loop and the recovery 19-30 remain, but that loop fails on order and gives no throughput.
- **Both costs are fixed amounts a packet, so their weight falls as the work grows.** Per flow the two mu_sq cores
  carry 1.13 times one RSS core without work, 1.31 times through LB and 1.46 times through NAT. The two sw-sq cores
  carry 0.93, 1.11 and 1.29 times one RSS core: without work they carry less than the one core.
- **Smaller bursts make the synchronisation dearer, as finding 66 said:** at burst 8 it is 89-93 cycles a packet
  (710-740 a send pass), and sw-sq carries 0.66 (no work) and 0.74 (NAT) of mu_sq.
- **It is not the prefetchers.** With both L2 prefetchers off the ownership transfers of both rings vanish and both
  gain (mu_sq +5 %, sw-sq +1 to +7 %), while sw-sq's locked instructions, its HITM loads and its 25-34 cycles over
  mu_sq stay.

![plot](plot.png)

## Setup

- DUT danger51 (Xeon Silver 4314, Ice Lake-SP), requester danger50; hosts as restored on 2026-11-30 19:15, no
  rebuild, nothing in `src/` or in a PMD tree changed. `MUSQ_BUILD=o3el`, 128 B at the application, 1 packet per
  WQE, accumulate mode, `--rxd 1024`, RX and TX burst 32 unless said, main lcore 18.
- **rss1:** `--lcores 20 --doca-mode none --musq-group 0 --txd 4096`; plain UDP from 1.1.1.1.
- **musq1x2:** one group of two lanes on lcores 20,22 in the configuration of record: `--doca-mode esp_rr
  --musq-groups 1 --txd 8192 --devargs mu_sq_comp_n=128 --esp-decap nic --elastic --elastic-start 2 --sn-recovery on
  --sn-guard-ms 10 --sn-idle-pad-us 300 --sn-source mac`, without `--db-wqes`. **musq1x2db:** the same with
  `--db-wqes 128`.
- **swsq1x2:** musq1x2 with `--sw-sq 2 --sw-sq-stride`.
- **musq1x2p, swsq1x2p, swsq1x2cp:** mu_sq, sw-sq stride and sw-sq claims in the plain responder loop (no
  `--elastic`, no recovery).
- The rings receive the same packet inside ESP by the requester's NIC, one SA, 162 B on the wire; the NIC decrypts
  and removes the ESP header.
- Work: **no work** = `--work header` with 0 us (no spin; the header is read so that the requester can match);
  **NAT** = `--nf nat`, **LB** = `--nf lb`, both with the 8-destination table of findings 38-66 and
  `--work header`.
- Requester: 8 lcores, 16 connections (`--sport 1025-1040`, `--rx-steer rss`), warm-up 1 s + 7 s.
- Verdict: the steady 1 s windows: TX refused, RX missed or NIC discards (> 2), late drops (> 2), GEN (offered
  < 98 %). Strict search: resolution 0.5 at >= 40 Mpps, 0.25 at >= 20, 0.1 below; ladder 4 x; 3 of 3.
- At every maximum: two `perf stat` runs over the whole run on the lane CPUs (one per event set), one `perf record`
  run, and `perf c2c` for rss1, musq1x2 and swsq1x2 without work and through NAT. The search itself runs without
  perf.
- **Cycles a packet a core** = TSC rate (2.395 GHz) / packets a second a core at the maximum. perf's cycle count
  on the lane CPUs gives 2.394 GHz in every run, so the cores run at the TSC rate and nothing here depends on turbo.
  The app's own count of busy cycles a packet is 0-2.6 cycles lower on the main cases (the cores are 98.4-100 %
  busy); with it the two differences are +27.0 / +27.0 / +28.0 and +58.2 / +54.8 / +52.7.
- **The stages** are the shares of the lane cores' cycles in `perf record` at the maximum, times the cycles a packet
  a core. NF = `run_nat`, `run_lb`, the hash library and the copies it calls; the profile's NF agrees with the app's
  own NF counter within 2 cycles.

| Block | What | Runs |
|---|---|---|
| smoke | one run per shape at 3 Mpps a core, one with both L2 prefetchers off | 12 |
| Z | rss1, musq1x2, swsq1x2 up without traffic, both event sets | 6 |
| S | 27 strict searches with their counter and sampled runs: the four main cases x 3 works; the three plain-loop cases x no work, NAT; rss1, musq1x2, swsq1x2 at burst 8 x no work, NAT; rss1 at burst 64 x 3 works | 337 |
| X | rss1, musq1x2, swsq1x2 x no work, NAT with both L2 prefetchers off (MSR 0x1A4 = 0x3) | 63 |
| B | fixed rates in the plain loop, no work: rss1, musq1x2p, swsq1x2p, swsq1x2cp at bursts 8, 16, 32, 64 and 3 and 8 Mpps a core, both event sets | 64 |

482 runs, 09:43-11:33, no firmware reset. All 64 fixed-rate runs passed. Of the 66 counter runs at the maxima three
lost packets (a maximum is the edge): rss1 NAT set B (14 packets in the steady windows), swsq1x2cp NAT set A
(0.4 %), swsq1x2 no work with the L2 prefetchers off set A (2 %); their counters are per received packet and are
kept. The 39 sampled runs are not judged (perf's start under traffic costs packets, finding 66).

## Order

The user's rule, given after the run: a run with packets out of order is a failure. The run card had order as
"measured, not a gate", so the rule was applied to the recorded runs; nothing was rerun.

- **RSS and the rings in the configuration of record pass, in every run.** In all 313 judged runs of these cases
  (179 that passed on loss, at and below the maxima, and 134 overloaded ones above them) the requester saw 0
  responses out of order. So the 27 maxima of these cases stand as they are.
- **The rings' own counters say the same for every packet.** In the configuration of record a lane places each
  packet in the slot of its SN. In all 188 ring runs: 0 guard trips (the only path that places by fill count), 0
  rebases, 0 late drops. The requester's check compares packets of one connection (16 connections a requester
  lcore, about 128 packets apart on the wire), so it would not see two neighbours of different connections swap;
  the SN placement covers that. RSS on one core cannot reorder.
- **The plain-loop cases fail.** 56 of their 60 search runs are out of order, at every rate of the searches
  (23-46 Mpps); through NAT also 2.5 Mpps below the highest lossless rate. Their lanes lose their step on the
  350-4900 packets lost while a run starts and have nothing to find it again. Their six "maxima" are forwarded
  rates out of order, not throughput. A rerun would not give them one: whether a run is in order depends on the
  start, not on the rate (mu_sq without work at 43.5 Mpps: one run of five in order).
- **Block B stands for mu_sq and sw-sq stride:** at its fixed 6 and 16 Mpps a start loses nothing, and all 32 of
  their runs are in order. sw-sq claims is out of order in 12 of its 16 runs there too: it does not keep order by
  design, and its rows are a cost reference only.
- **One gap in the requester's check:** through LB from 30 Mpps on, the requester matches only 95-97 % of mu_sq's
  responses. Its own NIC drops the rest: LB's responses reach only 5 of its 8 lcores and one of them is at its
  limit (8.1 Mpps). The DUT's verdict comes from the DUT's counters and is not touched; for these runs the order
  of the remaining 3-5 % rests on the SN counters alone.

## The main cases: where a core's cycles go

Cycles a packet a core at the maximum, by stage:

| Design, work | Mpps | a core | RX | app | NF | TX | other | all | busy % |
|---|---|---|---|---|---|---|---|---|---|
| RSS, 1 core, no work | 31.5 | 31.50 | 25.7 | 22.5 | - | 24.8 | 3.1 | 76.0 | 100.0 |
| mu_sq 1x2, no work | 35.5 | 17.75 | 32.3 | 54.8 | - | 47.4 | 0.4 | 134.9 | 99.5 |
| mu_sq 1x2 `--db-wqes 128`, no work | 36.5 | 18.25 | 27.6 | 53.5 | - | 49.7 | 0.4 | 131.2 | 99.4 |
| sw-sq 1x2, no work | 29.25 | 14.63 | 36.0 | 53.3 | - | 74.1 | 0.3 | 163.8 | 98.4 |
| RSS, 1 core, NAT | 16.1 | 16.10 | 34.1 | 24.1 | 62.5 | 25.1 | 3.0 | 148.8 | 100.0 |
| mu_sq 1x2, NAT | 23.5 | 11.75 | 37.1 | 57.6 | 61.2 | 47.6 | 0.4 | 203.8 | 99.8 |
| mu_sq 1x2 `--db-wqes 128`, NAT | 23.75 | 11.88 | 34.6 | 56.4 | 61.2 | 49.0 | 0.4 | 201.7 | 99.6 |
| sw-sq 1x2, NAT | 20.75 | 10.38 | 40.0 | 55.2 | 62.3 | 72.9 | 0.4 | 230.8 | 99.8 |
| RSS, 1 core, LB | 23.25 | 23.25 | 29.0 | 23.0 | 23.4 | 24.5 | 3.2 | 103.0 | 100.0 |
| mu_sq 1x2, LB | 30.5 | 15.25 | 33.1 | 57.1 | 19.7 | 46.7 | 0.4 | 157.0 | 99.1 |
| mu_sq 1x2 `--db-wqes 128`, LB | 30.75 | 15.38 | 30.2 | 55.4 | 20.0 | 49.8 | 0.4 | 155.8 | 99.2 |
| sw-sq 1x2, LB | 25.75 | 12.88 | 37.3 | 55.4 | 20.6 | 72.5 | 0.3 | 186.0 | 98.8 |

The two differences by stage:

| Cycles a packet a core | RX | app | NF | TX | other | all |
|---|---|---|---|---|---|---|
| sw-sq - mu_sq, no work | +3.7 | -1.6 | - | +26.7 | -0.1 | +28.8 |
| sw-sq - mu_sq, NAT | +3.0 | -2.4 | +1.2 | +25.3 | 0.0 | +27.0 |
| sw-sq - mu_sq, LB | +4.2 | -1.8 | +0.9 | +25.8 | -0.1 | +29.0 |
| mu_sq - RSS, no work | +6.6 | +32.4 | - | +22.5 | -2.7 | +58.9 |
| mu_sq - RSS, NAT | +3.0 | +33.5 | -1.3 | +22.5 | -2.6 | +55.1 |
| mu_sq - RSS, LB | +4.2 | +34.1 | -3.6 | +22.2 | -2.8 | +54.0 |

- **"App" is by binary, not by PMD.** It is every function of `musq-testapp` but the NF. The PMD does not change
  what the app's packet handling costs: the same rings in `responder_loop` spend 25-26 cycles there, RSS 22-24. The
  rings' 53-58 are a different loop, `elastic_loop` with the recovery, which reads each packet's SN, turns it into
  a slot of the lane and places it there. That work keeps the ring in order when a packet is lost; it belongs to
  the ring design and is written in the app.
- **The network function costs the same on all three:** NAT 61-63 cycles a packet, LB 20-23. The work adds to the
  designs' own costs and changes neither.
- **RSS:** `responder_loop` 22-24, `mlx5_tx_burst_none` 22, its completion handling 3, the three RX functions
  26-34.
- **mu_sq over RSS, in the app (+32-34):** `elastic_loop` 43-45 against `responder_loop` 22-24 (it holds the
  reading of the SN from the MAC and the classification), and the recovery's `sn_place` 8-9 and `sn_flush` 3.
- **mu_sq over RSS, in TX (+22-23):** `mlx5_tx_burst_none_empw` 44-45 against `mlx5_tx_burst_none` 22. About 5 of
  them are the L2 prefetchers' ownership transfers (finding 67; 42.0-42.5 with them off).
- **`--db-wqes 128`** gives mu_sq 0.25-1.0 Mpps (1-3 %): 2-5 cycles less in RX, 1-3 more in TX.

### The TX functions by instruction class

| Cycles a packet a core in TX | rest of the TX burst | completion pass | doorbell lock | done bitmap | loads of the shared words | all TX |
|---|---|---|---|---|---|---|
| RSS, no work / NAT / LB | 21.7 / 22.5 / 21.8 | 3.2 / 2.6 / 2.8 | - | - | - | 24.8 / 25.1 / 24.5 |
| mu_sq 1x2 | 45.0 / 45.2 / 44.3 | 2.4 / 2.4 / 2.4 | - | - | - | 47.4 / 47.6 / 46.7 |
| sw-sq 1x2 | 50.6 / 49.5 / 51.1 | 11.2 / 11.6 / 10.9 | 6.8 / 7.2 / 5.7 | 4.5 / 4.1 / 3.8 | 1.0 / 0.5 / 1.2 | 74.1 / 72.9 / 72.5 |

sw-sq's 25-27 cycles over mu_sq in TX are: the completion pass +8.5-9.2 (it starts with a try of the lock and reads
`comp_head`), the doorbell lock 5.7-7.2, the bitmap's `lock or` 3.8-4.5, the loads of `head` and `comp_head`
0.5-1.2, and 4.3-6.8 in the rest of the burst function.

### Counters at the maxima

A packet, on the lane CPUs over the whole run:

| | locked loads | demand RFO answered HITM | HITM loads | modified lines given up |
|---|---|---|---|---|
| RSS, 1 core (no work / NAT / LB) | 0.000 | 0.000 | 0.003 / 0.000 / 0.001 | 0.33 / 0.46 / 0.37 |
| mu_sq 1x2 | 0.000 | 0.316 / 0.318 / 0.311 | 0.002 / 0.001 / 0.002 | 1.01 / 1.13 / 1.04 |
| sw-sq 1x2 | 0.216 / 0.217 / 0.213 | 0.319 / 0.300 / 0.305 | 0.100 / 0.095 / 0.093 | 1.20 / 1.35 / 1.18 |
| sw-sq 1x2, burst 8 (no work / NAT) | 0.659 / 0.681 | 0.214 / 0.237 | 0.366 / 0.359 | 2.28 / 2.25 |
| mu_sq 1x2, both L2 prefetchers off (no work / NAT) | 0.000 | 0.002 / 0.000 | 0.002 / 0.001 | 0.28 / 0.39 |
| sw-sq 1x2, both L2 prefetchers off | 0.220 / 0.220 | 0.013 / 0.011 | 0.097 / 0.102 | 0.50 / 0.62 |

- **sw-sq:** 6.7-6.8 locked instructions and 2.9-3.2 HITM loads a send pass at burst 32, 5.3-5.5 and 2.9 at burst 8;
  none on mu_sq or RSS. They do not depend on the work or on the prefetchers.
- **Both rings** have the 0.30-0.32 ownership requests a packet of finding 67 (sw-sq with stride places its
  packets in the same interleaved slots, which finding 67 had not run); both lose them with the L2 prefetchers off.
- **`perf c2c` at sw-sq's maxima** (421 and 407 samples, no work and NAT): the lock word 61 / 59 %, `head`
  12 / 15 %, `comp_head` 9 / 11 %, completion entries the NIC wrote 9 %. RSS has 16 and 0 samples, mu_sq 3 and 2.
  c2c sees loads only; the bitmap's cost is in the profile above.
- **Idle** (block Z): the rings' idle pad makes 10-20 thousand prefetch and read HITMs a second and 30-40 thousand
  lines given up on the two CPUs, RSS under 60 a second of anything; nothing against 20-36 Mpps.

## The other settings

Busy cycles a packet as the app counts them (a point that is not core-limited is then not overstated):

| Setting | Work | RSS 1 | mu_sq 1x2 | sw-sq 1x2 | sw-sq / mu_sq | mu_sq / RSS, a flow | sw-sq - mu_sq, cycles | a send pass | mu_sq - RSS, cycles |
|---|---|---|---|---|---|---|---|---|---|
| burst 32 (the main cases) | no work | 31.5 | 35.5 | 29.25 | 0.82 | 1.13 | +27.0 | 853 | +58.2 |
| | NAT | 16.1 | 23.5 | 20.75 | 0.88 | 1.46 | +27.0 | 849 | +54.8 |
| | LB | 23.25 | 30.5 | 25.75 | 0.84 | 1.31 | +28.0 | 886 | +52.7 |
| burst 8 | no work | 20.75 | 25.75 | 17.0 | 0.66 | 1.24 | +92.8 | 739 | +65.6 |
| | NAT | 11.5 | 18.0 | 13.3 | 0.74 | 1.57 | +89.4 | 711 | +56.2 |
| both L2 prefetchers off | no work | 30.0 | 37.5 | 31.25 | 0.83 | 1.25 | +24.8 | 787 | +47.5 |
| | NAT | 15.7 | 24.75 | 21.0 | 0.85 | 1.58 | +34.3 | 1079 | +41.0 |
| plain loop, sw-sq stride: **fails on order** | no work | 31.5 | (43.5, ring TX) | (36.5) | - | - | +22.1 | 702 | +30.4 |
| | NAT | 16.1 | (28.5) | (24.25) | - | - | +29.0 | 915 | +18.9 |
| plain loop, sw-sq claims: **fails on order** | no work | 31.5 | (43.5, ring TX) | (36.0) | - | - | +26.3 | 833 | +30.4 |
| | NAT | 16.1 | (28.5) | (23.75) | - | - | +33.8 | 1066 | +18.9 |

The figures in brackets are rates forwarded out of order; they are kept only because the cycle columns beside them
show what the elastic loop and the recovery cost.

- **Burst 8.** Every design loses (RSS 31.5 -> 20.75, mu_sq 35.5 -> 25.75, sw-sq 29.25 -> 17.0 without work); sw-sq
  loses most because its cost is per send pass. Its two cores then carry 0.82 of one RSS core without work and 1.16
  through NAT.
- **Burst 64 for RSS** (its usual burst): 33.75 / 17.3 / 25.5 Mpps (no work / NAT / LB), 7-10 % over its burst 32;
  71.0 / 138.4 / 93.9 cycles a packet. Against it mu_sq at burst 32 carries 1.05 / 1.36 / 1.20 times a flow.
- **Both L2 prefetchers off.** mu_sq +2.0 and +1.25 Mpps (5 %), 7-10 cycles a packet; sw-sq +2.0 and +0.25 (7 % and
  1 %); RSS -1.5 and -0.4 (5 % and 2 %). Finding 67 had +3 % for mu_sq 2x2 through NAT.
- **The plain loop** (no elastic loop, no recovery; fails on order) takes 28-36 cycles a packet off both rings, all
  in the app (25-26 against 53-58). That is the price of order: the configuration of record pays it and is in order
  in every run. What a mu_sq lane then costs over an RSS core is its TX function (+22) and, without work,
  another 8 in RX and the app. Without work mu_sq then stops at the ring's TX (43.5, cores 97 % busy), not at its
  cores.
  In the worst run of a point 4 % (no work) and 39 % (NAT) of mu_sq's responses are out of order, 44-48 % of sw-sq
  stride's and 2-7 % of claims'. Findings 38-43 took their maxima in this loop (28 / 24 Mpps through NAT there,
  28.5 / 24.25 here); under the order rule those figures need the same reading.
- **Claims against stride** (plain loop): claims costs 4-5 cycles a packet more (the `tail` claim 1, the doorbell
  lock 10 against 5-6), carries 0.5 Mpps less, and has 0.24 locked loads a packet against 0.20-0.21.

![detail](plot-detail.png)

## Block B: the cost of a send pass below saturation

Plain loop, no work, fixed rates; sw-sq over mu_sq at the same burst and rate (mu_sq and stride in order in every
run; the claims rows fail on order and are a cost reference only):

| Busy cycles a packet over mu_sq (a send pass) | burst 8 | 16 | 32 | 64 |
|---|---|---|---|---|
| sw-sq stride, 3 Mpps a core | +70.2 (555) | +34.6 (547) | +12.6 (380) | +3.9 (236) |
| sw-sq stride, 8 Mpps a core | +55.4 (441) | +28.9 (458) | +16.9 (527) | +10.4 (640) |
| sw-sq claims, 3 Mpps a core | +76.8 (607) | +45.6 (721) | +18.7 (561) | +3.0 (182) |
| sw-sq claims, 8 Mpps a core | +75.0 (597) | +34.6 (547) | +21.1 (657) | +10.2 (629) |

- The fit cycles/pkt = a + c x send passes a packet gives c = 322 / 157 cycles a pass for mu_sq (3 / 8 Mpps a core),
  932 / 568 for sw-sq stride and 983 / 741 for claims: sw-sq 410-660 cycles a pass over mu_sq, as finding 66
  (400-770).
- At saturation the same difference is 700-1080 a pass (850-890 in the main cases): both cores are then in the send
  path all the time. So the fixed-rate figure of finding 66 is the lower end of what a full core pays.
- The RSS rows of block B are one core at half the total rate, another layout; busy cycles below saturation depend
  on how full the passes are, so they are listed in the workbook and not compared.

## What follows

- **For the comparison of the three designs on one flow:** per packet a core pays 76 cycles on RSS, 135 on a mu_sq
  lane and 164 on a sw-sq lane before any work; the work adds the same to all three. The three measured works fit
  two fixed extras within 3 %: mu_sq / RSS a flow = 2 C / (C + 56), with C the RSS core's cycles a packet with that
  work (76, 103, 149), and sw-sq / mu_sq = C' / (C' + 28), with C' the mu_sq lane's (135, 157, 204).
- **Finding 67's open question is answered:** of the 53-59 cycles a lane pays over an RSS core, 32-34 are the
  elastic loop with the SN carrier and the recovery, 22-23 the mu_sq TX function at one packet a WQE, 3-7 RX.
- **Finding 66 stands and is sharpened:** the synchronisation is 27-29 cycles a packet at burst 32 on full cores
  (finding 66: 12-25 below saturation), 12-18 % of the throughput of a two-lane group on one flow (finding 66:
  5-11 % for 2x2 through NAT, where it measured 43.0 against 48.5; here 20.75 against 23.5).
- **One heavy flow against one RSS core** (finding 65: 17 / 25 Mpps through NAT / LB at burst 64): 17.3 / 25.5 here.

## Limits

- One flow, 128 B, one group, one pair of hosts. NAT and LB look up one warm entry of an 8-destination table; a
  large table costs more work and would shift the weights further towards the rings.
- RSS runs at burst 32 like the rings in the main tables; its usual burst of 64 is 7-10 % better and is listed.
- The controls of the plan (one lane of a sw-sq group fed alone, two plain SQs) were left out at the "go". So
  "synchronisation" here is the whole difference sw-sq - mu_sq at equal settings; how much of it an uncontended
  lane would still pay was measured in finding 66 only.
- The stage split comes from sampled runs that are not judged; it is shares of the cores' cycles, which at 98-100 %
  busy includes up to 2 % of empty polls.
- Three counter runs lost packets (above). The plain-loop cases fail on order and have no throughput figure.
- mu_sq through LB shows a 99th percentile response time of about 1 ms in every run from 30 Mpps on (median
  27-35 us). It is the requester's receive side, not the DUT (section "Order"): one requester lcore at its limit
  behind a full RX ring of 8192. No other case sends LB responses that fast.
- The firmware's SQ numbers are at 0x5f39 after this run: the next campaign with rings needs the gated firmware
  reset before about 270 more starts.

## Files

- `runs.csv` (482 runs), `points.csv` (33 maxima), `analysis.json`, `cost.log`, `run.out`, `dry.txt`,
  `raw/` (DUT and requester CSVs and logs, perf stat output, perf record and c2c text reports; no perf.data).
- `harness/cost.py` (plan, dry, preflight, smoke, run), `harness/analyze.py`, `harness/build_xlsx.py`, `go.sh`; the
  harness imports `musq-ownership-2026-11-30/harness/own.py` and `swsq-sync-2026-11-30/harness/sync.py`.
- `plot.png`, `plot-detail.png`; workbook sheets Summary, Maxima, Cost split, Mpps, Compare, Settings, Send pass,
  Send pass fit, Idle, Runs.
