# What holds one mu_sq ring of 8 lanes at 34 Mpps: the app's mbuf pools (2026-12-02)

Finding 75 of [docs/musq-investigation.md](../../musq-investigation.md), a follow-up of finding 74
([lanes-scaling-2026-12-02](../lanes-scaling-2026-12-02/README.md)). The request, the run card and what was done
during the run are in [run-card.md](run-card.md); the workbook is
[lanes8-pool-2026-12-02.xlsx](../lanes8-pool-2026-12-02.xlsx).

**The question.** Finding 74 measured one mu_sq ring of 8 lanes at 34 Mpps where 4 lanes send 43.5 and sw-sq's 8
queues 41. The user: "musq1x8 throughput drops while swsq1x8 gives better throughput". Is it the 8 lanes, the
ring's depth (32768 slots), or the mbuf pools the app makes at that depth?

## Result in short

Strict maxima (3 of 3), one flow, 128 B, bursts of 32, no work, 8 cores. All 53 runs in order (and the 20 of
block E, below).

| Case | Ring (`--txd`) | Pools | Mbufs in all | Max Mpps | Next step fails on | CPU busy a core | RTT p50 / p99 |
|---|---|---|---|---|---|---|---|
| mu_sq 1x8 (finding 74's point) | 32768 | derived: 8 x 65,535 | 524 K | 33.75 | 34 TX+LATE | 55 % | 121 / 179 us |
| mu_sq 1x8 | 32768 | `--pool-size 16383`: 8 x 16,383 | 131 K | 41 | 41.5 TX+LATE | 52 % | 244 / 326 |
| mu_sq 1x8 | 8192 | derived: 8 x 16,383 | 131 K | 41 | 41.5 TX+LATE | 52 % | 72 / 106 |
| mu_sq 1x8 | 8192 | `--pool-size 65535`: 8 x 65,535 | 524 K | 33.5 | 33.75 TX+LATE | 55 % | 87 / 126 |
| sw-sq 1x8 (finding 74's point) | 32768 | derived: 1 x 131,071 | 131 K | 41 | 41.5 TX+LATE | 59 % | 260 / 337 |
| sw-sq 1x8 | 32768 | `--pool-size 524287`: 1 x 524,287 | 524 K | 20.5 | 21 TX+LATE | 49 % | 159 / 206 |

- **It is the pools.** With 16,383 mbufs a lcore the 8-lane mu_sq ring sends 41 Mpps at either depth; with 65,535
  a lcore it sends 33.5-33.75 at either depth. The ring's depth changes nothing (41 = 41, 33.75 against 33.5) and
  the 8 lanes are not what cost the 7 Mpps.
- **mu_sq 1x8 equals sw-sq 1x8 at 41 Mpps** when both have 131 K mbufs. Finding 74's "sw-sq 1.21 times mu_sq at
  8" compared 524 K mbufs with 131 K.
- **sw-sq is spared only by its smaller pool.** Given mu_sq's amount of mbufs in its one pool it sends 20.5 Mpps,
  half its rate and well below mu_sq with the same amount in 8 pools.
- **Where the pools come from.** Under the plain loop the app gives every mu_sq lcore a pool of its own, sized
  from `--txd` as if one lane could hold the whole ring (`pool_size_for` in `src/bringup.cpp`: RX ring + `--txd` +
  bursts, plus a quarter, rounded up). A lane holds at most `--txd` / lanes. So at 4096 slots a lane the mbufs in
  all grow with the square of the lanes: 2 x 16,383, 4 x 32,767, 8 x 65,535. sw-sq and the elastic loop size one
  pool for the group (131,071 at 8 queues), the fix that finding 33 made after a 262 K pool cut a shared SQ's rate
  to a third.
- **Still open:** 8 cores on one queue send 41 Mpps on both designs where 4 send 43.5-44. Whether smaller pools
  yet (8 x 8,191) close that is not measured.

### Block E, the same evening: the small pools through NAT and with 1 us of work

The user, on finding 74's chart: "Lets update the histogram with the correct 1x8 so we can really compare all
cases". Its mu_sq 1x8 bars through NAT and with 1 us of work had only been measured with the large pools, so the
case `musq1x8_t32k_p16k` (ring 32768, `--pool-size 16383`) was searched at those two works, with the two counter
runs finding 74 has at every maximum (also at this case's no-work maximum of 41). 20 runs, 19:34-19:39, all in
order, the pools 8 x 16,383 in every DUT log.

| mu_sq 1x8, ring 32768 | Pools 8 x 16,383 | Next step fails on | CPU busy a core | RTT p50 / p99 | Finding 74's first run, pools 8 x 65,535 | sw-sq 1x8, pool 1 x 131,071 |
|---|---|---|---|---|---|---|
| no work (block D) | 41 | 41.5 TX+LATE | 52 % | 244 / 326 us | 34 | 41 |
| NAT | 41.5 | 42 TX+LATE | 66 % | 356 / 428 | 34 | 41 |
| 1 us of work a packet | 7.40 | 7.5 RX | 100 % | 68 / 81 | 7.40 | 7.30 |

- **Through NAT the pools held the ring at 34 too:** with the small pools it sends 41.5 Mpps, half a step above
  sw-sq 1x8 (whose 41.5 passed twice and failed once in finding 74).
- **With 1 us of work the pools change nothing:** 7.40 both times, and the overloaded cores forwarded 7.466 Mpps
  (7.467 with the large pools). The pools cost the cores nothing; they slow only the NIC's sending.
- Finding 74's `analyze_lanes.py` takes these three points in place of its own mu_sq 1x8 searches; its workbook and
  plot are rebuilt.

![plot](plot.png)

## Setup and method

- DUT danger51, requester danger50, hosts as restored at 16:34 (preflight clean at 18:36). No rebuild, nothing in
  `src/` or in a PMD tree changed.
- The cases are finding 74's `musq1x8` and `swsq1x8` command lines without work (`MUSQ_BUILD=o3sn`, plain
  `responder_loop`, the PMD's recovery and guard, lcores 14,16,20,22,24,26,28,30, `--rxd 1024`, bursts of 32,
  accumulate mode); only `--txd` and `--pool-size` differ. The traffic is finding 74's: one flow of 16 connections,
  one SA, 128 B at the application, 162 B on the wire.
- A strict search a case (3 of 3; resolution 0.25 Mpps for the searches that start at 34, 0.5 for those from
  41-42). Verdict as finding 74: TX refused, RX missed or NIC discards, late drops, offered below 98 %, any
  response out of order. Every run's DUT log was checked for the case's pools.
- 53 runs (6 smoke, 47 of the searches), 18:38-18:52. No counter or sampled runs.

## Reading

- **Every maximum is the queue's TX**, not the cores: the step above fails on refused sends and late drops with
  the cores 49-59 % busy. The NIC sends slower from the same queue when the packets it sends lie in more memory.
  The mechanism was not measured here; finding 33 called it the NIC's DMA working set. A pool is a FIFO, so a
  lcore's packets cycle through all of its mbufs: 524 K mbufs of about 2.3 KB are 1.2 GB.
- **The cores pay too:** at their maxima the lanes with the large pools spend 314-316 busy cycles a packet, those
  with the small pools 241-244 (at different rates, 33.5 against 41 Mpps). At 16 Mpps (the smoke, one run each)
  the four mu_sq variants are within 14 cycles a packet (509-523), inside that load's run-to-run range.
- **One shared pool of 524 K is worse than 8 pools of 65 K** (20.5 against 33.5-33.75 Mpps).
- **What this changes in finding 74:** its mu_sq 1x8 maxima without work and through NAT (34 Mpps) and the
  "8 lanes send less than 4" are this artefact; the 8-lane ring sends 41. Its 1 us row (the cores limit, 7.4 Mpps)
  and its 2- and 4-lane rows are not touched by this result (mu_sq 1x4 already has 131 K mbufs in all). Its 8-core
  synchronisation rows compared a mu_sq group of 524 K mbufs with a sw-sq group of 131 K; at 16 Mpps the pools
  make no difference beyond the noise, so the 19-34 cycles are not known to be off, but they were not measured at
  equal pools. Its three mu_sq 1x8 maxima were then measured again with the small pools (block E above) and its
  tables, workbook and plot hold those; its rows against the load still have the large pools.
- **Earlier 8-lane mu_sq numbers carry it too** where the plain loop ran 4096 slots a lane; their DUT logs show
  the pools: finding 45's 34 Mpps against sw-sq's 41.5 (8 x 65,535), finding 36's 34 at 8 lanes (8 x 65,535),
  finding 30's MUSQ2x8 at 23-25 Mpps a ring (16 x 65,535, 1 M mbufs), and with it finding 33's 2x8 comparison.
  Finding 18 measured 42 Mpps on an 8192-slot ring of 8 lanes, with 8 x 16,383.

## What was not done, and limits

- No change to the app. `pool_size_for` still sizes a mu_sq lcore's pool from the whole ring under the plain loop;
  until it is changed, 8-lane mu_sq cases need `--pool-size`.
- One flow, one ring, no work, 128 B, one session; two pool sizes a design. 2 and 4 lanes were not run with other
  pools, nor 8 lanes with pools below 16,383.
- Why more mbufs slow the NIC's sending is not measured.
- The search of sw-sq with 524 K mbufs started at 41 Mpps and walked down in steps of 2, so its resolution is
  0.5 Mpps at a maximum of 20.5 (16 runs).

## Files

- [run-card.md](run-card.md) (both requests); `runs.csv` (73 runs: 53 of blocks D and its smoke, 20 of block E),
  `points.csv` (6 maxima of block D, 2 of block E), `analysis.json`, `pool8.log`,
  `smoke.out`, `run.out`, `dry.txt`, `raw/`.
- `harness/pool8.py` (over finding 74's `lanes.py`), `harness/build_xlsx_pool8.py`; `go.sh`. `plot.png`.
