# mu_sq's ownership transfers: the L2 prefetchers take the neighbour lanes' slots (2026-11-30)

Finding 67 of [docs/musq-investigation.md](../../musq-investigation.md). The request, the run card and what was
agreed during the run are in [run-card.md](run-card.md); the workbook is
[musq-ownership-2026-11-30.xlsx](../musq-ownership-2026-11-30.xlsx).

**The question.** Finding 66 saw, beside its subject, that a mu_sq lane asks for ownership of a line "modified in
another core" 0.27-0.34 times a packet with 2 and 4 lanes, and never with 8 lanes or with plain SQs. The lanes' slots
are neighbouring 64-byte lines of one ring. Is a hardware prefetcher taking the neighbour's slot the cause, which
one, and what does it cost?

## Result in short

- **The cause is the two L2 hardware prefetchers together.** With both off (the L1 prefetchers left on) the
  transfers are 0.000 a packet at 2 and at 4 lanes; with all four prefetchers off the same. With only one off they
  stay: at 2 lanes fully (0.33-0.37), at 4 lanes at three quarters (0.20-0.22 of 0.27). The L1 prefetchers have no
  part.
- **What happens:** 0.38-0.45 times a packet an L2 prefetch for ownership takes a modified line out of another
  lane's cache, and 0.27-0.34 times a packet a lane's own store finds its line modified in another lane's cache and
  fetches it back. The giving side counts exactly the sum (0.71-0.73 modified lines a packet given up over the
  plain-SQ level). It is the same at 3 and 8 Mpps a core and at saturation, and on rings of 2048, 8192 and 32768
  slots. `perf c2c` cannot see it: no load is involved, only stores.
- **It costs little.** Switching both L2 prefetchers off takes about 5 busy cycles a packet off a lane and adds 2-3
  to a plain core. At saturation in the configuration of record:

  | Strict maximum, Mpps | all prefetchers on | both L2 off | all off |
  |---|---|---|---|
  | mu_sq 2x2, NAT | 49.0 | 50.5 (+3 %) | 50.5 (+3 %) |
  | mu_sq 2x4, 100 ns spin | 41.5 | 42.0 (+1 %) | 42.5 (+2 %) |
  | RSS on 2 cores, NAT | 35.5 | 34.75 (-2 %) | 35.0 (-1 %) |

- **So this is not what makes a mu_sq lane dearer than an RSS core.** Through NAT a lane spends 194.9 cycles a
  packet at its maximum and an RSS core 134.9; the ownership transfers are 5-6 of those 60.

![plot](plot.png)

## Setup

- DUT danger51 (Xeon Silver 4314, Ice Lake-SP), requester danger50; hosts as restored at 19:15 (finding 66), no
  rebuild, nothing in `src/` or in a PMD tree changed. `MUSQ_BUILD=o3el`, 128 B at the application, 1 packet per WQE,
  burst 32, `mu_sq_comp_n=128`, mu_sq without `--db-wqes`.
- The prefetchers of the lane CPUs (14,16,20-30) were switched through MSR 0x1A4, bits 0-3 (1 = off): bit 0 the L2
  streamer, bit 1 the L2 adjacent-line prefetcher, bit 2 the L1 next-line prefetcher, bit 3 the L1 IP-stride
  prefetcher. The `msr` module was loaded for it. All 8 CPUs held 0x0 before the run and hold 0x0 after it.
- Counters: `perf stat` on the active lane CPUs from before the first packet until after the last, divided by the
  packets those cores received (no start under traffic, so no run needed finding 66's flag). Two event sets, one run
  each per point:
  - **demand:** `ocr.demand_rfo.l3_hit.snoop_hitm`, a store that had to fetch a line another core held modified;
  - **prefetch:** the same answer to prefetches (raw offcore events: all hardware and software prefetches, and the L2
    prefetches for ownership alone);
  - **gave:** `core_snoop_response.i_fwd_m`, this core held the line modified and gave it up;
  - `l2_rqsts.all_rfo`, `l2_rqsts.rfo_miss`.

| Block | What | Runs |
|---|---|---|
| Z | mu_sq 1x4 up without traffic, every setting | 14 |
| H | mu_sq 1x2 and 1x4 at 3 and 8 Mpps a core, 1x8 at 3, two plain SQs at 3 and 8, under 7 settings | 98 |
| G | mu_sq 1x2 on rings of 2048 and 32768 slots (H: 8192), default setting | 8 |
| P | perf c2c and perf record at mu_sq 1x2, 1x4 (8 Mpps a core), 1x8 (3); 1x2 again with all off | 8 |
| T | strict maxima (3 of 3) under 3 settings: mu_sq 2x2 NAT and 2x4 with a 100 ns spin in the configuration of record, RSS on 2 cores through NAT | 70 |

205 runs with the 7 of the smoke, 22:07-22:56; every fixed-rate and counter run valid (the 4 perf record runs of
block P lost packets when perf started, as in finding 66; they are not judged); one gated firmware reset.

## H: which prefetcher

Demand requests for ownership answered "modified in another core", a packet:

| Case | all on | L2 streamer off | L2 adjacent off | both L2 off | L1 next line off | L1 IP stride off | all off |
|---|---|---|---|---|---|---|---|
| mu_sq 1x2, 3 Mpps a core | 0.334 | 0.369 | 0.333 | 0.000 | 0.336 | 0.336 | 0.000 |
| mu_sq 1x2, 8 Mpps a core | 0.335 | 0.370 | 0.330 | 0.000 | 0.336 | 0.335 | 0.000 |
| mu_sq 1x4, 3 Mpps a core | 0.267 | 0.216 | 0.200 | 0.000 | 0.265 | 0.260 | 0.000 |
| mu_sq 1x4, 8 Mpps a core | 0.272 | 0.221 | 0.203 | 0.000 | 0.272 | 0.272 | 0.000 |
| mu_sq 1x8, 3 Mpps a core | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| plain SQs, 3 and 8 Mpps a core | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |

L2 prefetches for ownership answered "modified in another core", a packet, and the lines the cores gave up:

| Case | prefetch, all on | L2 streamer off | L2 adjacent off | both L2 off | gave up, all on | gave up, both L2 off | difference | demand + prefetch |
|---|---|---|---|---|---|---|---|---|
| mu_sq 1x2, 3 Mpps a core | 0.392 | 0.341 | 0.385 | 0.000 | 0.966 | 0.242 | 0.724 | 0.726 |
| mu_sq 1x2, 8 Mpps a core | 0.404 | 0.345 | 0.387 | 0.000 | 1.240 | 0.506 | 0.734 | 0.739 |
| mu_sq 1x4, 3 Mpps a core | 0.439 | 0.201 | 0.370 | 0.000 | 1.039 | 0.330 | 0.709 | 0.706 |
| mu_sq 1x4, 8 Mpps a core | 0.444 | 0.204 | 0.373 | 0.000 | 1.147 | 0.430 | 0.717 | 0.716 |

- Either L2 prefetcher alone keeps the exchange going at 2 lanes; at 4 lanes each carries a part. Only both off end
  it. The account closes on the giving side to within 0.005 a packet: every modified line a lane gives up beyond the
  level without L2 prefetchers is either taken by a neighbour's prefetch or fetched back by its owner's store.
- The default-setting points repeat finding 66 (0.33 and 0.25-0.27 there, counted over 4 s of the steady part), so
  the whole-run count used here agrees with it.
- A likely reading, not shown directly: a neighbour's L2 prefetcher asks for ownership of the lines next to the slot
  it is writing. If that reaches a slot its owner has just written, the prefetch takes a modified line (the
  "prefetch" column). If it comes later, it leaves the neighbour holding the only, still unsaved, copy until the
  owner writes the slot again a ring lap later (the "demand" column). About 0.72 of a lane's slots change cores
  this way each lap.
- **Why 8 lanes are free of it is not shown.** The neighbours' slots are as close as with 2 or 4 lanes; with 8 lanes
  a lane writes every eighth line, and neither prefetcher takes anything in any setting.

Busy cycles a packet against all on. H's fixed rates are below saturation, so these are small differences of large
numbers: the two runs of a point differ by 0.9 cycles at the median and by up to 10, so single entries under about
5 are not resolved; block T measures the cost properly.

| Case | L2 streamer off | L2 adjacent off | both L2 off | L1 next line off | L1 IP stride off | all off |
|---|---|---|---|---|---|---|
| mu_sq 1x2, 3 Mpps a core (472.0) | -6.4 | -1.3 | -5.6 | -2.9 | +0.8 | -6.3 |
| mu_sq 1x2, 8 Mpps a core (208.2) | +3.3 | +3.0 | -2.7 | -0.6 | -0.4 | +0.3 |
| mu_sq 1x4, 3 Mpps a core (435.1) | -0.6 | -0.6 | -4.7 | -0.2 | -0.1 | -4.5 |
| mu_sq 1x4, 8 Mpps a core (193.0) | -1.8 | -1.3 | -5.6 | -0.5 | -0.6 | -5.0 |
| mu_sq 1x8, 3 Mpps a core (408.2) | -0.3 | -0.3 | -1.7 | +13.5 | +4.0 | +12.2 |
| plain SQs, 3 Mpps a core (291.0) | -0.8 | -0.3 | +2.4 | +0.4 | -0.3 | +0.9 |
| plain SQs, 8 Mpps a core (186.3) | +0.1 | -0.5 | +1.9 | -0.6 | -0.6 | +1.7 |

The "both L2 off" column is negative in all five mu_sq rows and positive in both plain rows. The L1 next-line
prefetcher is worth 12-13 cycles a packet to mu_sq with 8 lanes at 3 Mpps a core (both settings that switch it off
show it).

## G: ring size

mu_sq 1x2, default setting: 0.335 / 0.334 / 0.331 demand transfers a packet on rings of 2048 / 8192 / 32768 slots at
3 Mpps a core and 0.335 / 0.335 / 0.333 at 8. How long a slot waits for its next use does not matter.

## P: what perf sees

- **perf c2c:** at mu_sq 1x2, 1x4 and 1x8 every HITM load sample is an RX completion entry or a packet the NIC
  wrote (except 2 % TX completion entries at 1x2), with the prefetchers on or off. The exchange is between stores
  and prefetches; no load ever waits for it.
- **perf record, mu_sq 1x2 at 8 Mpps a core:** the TX functions take 15.6 % of the lane CPUs' cycles with the
  prefetchers on and 13.6 % with all off, 46.6 and 40.7 cycles a packet. The 5.9 cycles sit at the close of a slot
  in `mlx5_tx_burst_none_empw` (the three instructions before the WQE's title is written go from 7.4 % of the
  function to 1.6 %). mu_sq 1x4 at 8 Mpps a core: 50.1 cycles a packet in the TX functions; 1x8 at 3: 41.7.

## T: what it is worth where the cores limit

| Case | all on | both L2 off | all off |
|---|---|---|---|
| mu_sq 2x2, NAT: Mpps | 49.0 | 50.5 | 50.5 |
| cycles a packet at the maximum | 194.9 | 189.5 | 189.3 |
| demand transfers a packet | 0.317 | 0.000 | 0.000 |
| mu_sq 2x4, 100 ns spin: Mpps | 41.5 | 42.0 | 42.5 |
| cycles a packet at the maximum | 461.6 | 456.1 | 450.7 |
| demand transfers a packet | 0.266 | 0.000 | 0.000 |
| RSS on 2 cores, NAT: Mpps | 35.5 | 34.75 | 35.0 |
| cycles a packet at the maximum | 134.9 | 137.8 | 136.8 |

Every point stops on RX with its cores at 99.6-100 % busy. The default-setting maxima repeat finding 66 within one
step (48.5 and 41.0 there). Without the L2 prefetchers a mu_sq lane saves 5.4-5.5 cycles a packet and an RSS core
loses 2.9, so the exchange itself costs a lane about 8 cycles a packet: 0.7 line movements a packet at about 11
cycles each, far below the 130 a waiting instruction pays (finding 66), because a store does not wait for its line.

## What follows

- A PMD or host change for this is worth 1-3 % to mu_sq with 2 or 4 lanes (2 lanes more than 4), and switching the
  L2 prefetchers off costs an RSS core 2 %. Whether a layout that keeps the lanes' slots out of each other's reach
  (two WQEBBs a slot at 1 packet per WQE) gains the same without touching the prefetchers was not tested.
- The gap between a mu_sq lane and an RSS core through NAT in the configuration of record (194.9 against 134.9
  cycles a packet at the maximum) is elsewhere: open point of the action items.
- sw-sq stride has the same slot layout and showed the same per-packet part in finding 66; it was not run here.

## Limits

- One CPU model. The four switches are Intel's; the effect of each may differ on another core.
- The event names say which core gave a line up and which request found it modified, not which line; that the lines
  are the WQE ring's is inferred from the layout, from the dependence on the lane count and from where the cycles
  sit in the TX burst.
- `core_snoop_response.s_fwd_m` (in the workbook) also moves with the L1 next-line prefetcher in every design,
  plain SQs included; it was not needed for the account and is not interpreted.

## Files

- `harness/own.py` (plan | dry | preflight | smoke | run | restore), `harness/msr.py`, `harness/build_xlsx.py`
  (-> `analysis.json`, the workbook, `plot.png`, `plot-detail.png`); it imports finding 66's `sync.py` for the cases.
- `runs.csv`, `points-T.csv`, `dry.txt`, `run-card.md`, `go.sh`, `go-x.sh`, the logs (`run-smoke-and-stop.out`,
  `run.out`, `run-x.out`, `own.log`), `runs-before-column-fix.csv`.
- `raw/`: DUT and requester logs, stats CSVs, perf stat CSVs, the perf c2c and perf record text reports.
