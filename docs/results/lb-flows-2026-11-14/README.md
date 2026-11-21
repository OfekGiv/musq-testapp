# The LB network function with 1, 2, 3 and 5 flows and with real traffic: RSS2, MUSQ2x2, SWSQ2x2, MUSQ2x4, SWSQ2x4 (2026-11-14)

Question: what is the maximum lossless throughput of RSS2, MUSQ2x2, SWSQ2x2 (stride), MUSQ2x4 and SWSQ2x4 (stride)
when the DUT runs the load balancer (`--nf lb`)? Each case runs with 1, 2, 3 and 5 synthetic flows and with real
traffic. This follows the NAT tests of findings 37-41. The request followed `docs/test-request-template.md`; the
agreed deviations are listed at the end.

## Setup

- **The network function:** `--nf lb`, a stateless Maglev load balancer with its defaults.
  - 16 services × 64 backends, drawn from a pool of 1,024.
  - Maglev tables of 65,537 slots, about 2 MB in all.
  - The service comes from a CRC of the destination; the backend from Maglev over a CRC of source, destination and
    ports.
  - It rewrites the destination IP and MAC.
  - It keeps no per-flow state. The `--nf-pop-file` that `--nf` requires only seeds its hashes.
- **DUT** (danger51): -O3 build, 1 packet per WQE, main lcore 18. `--work header` in the synthetic tests,
  `--work fixed:0` on the trace (as finding 41).

| Case | Cores | DUT options |
|---|---|---|
| RSS2 | 20,22 | `--musq-group 0 --txd 4096 --rxd 1024 --rx-burst 64 --tx-burst 64`; synthetic `--doca-mode none` (plain UDP), trace `--doca-mode esp_rss --esp-decap nic` |
| MUSQ2x2 | 20,22 (group 0), 24,26 (group 1) | `--doca-mode esp_rr --musq-groups 2 --group-hash src --txd 8192 --rxd 4096 --devargs mu_sq_comp_n=128 --db-wqes 128 --esp-decap nic` |
| SWSQ2x2 | the same | the same with `--sw-sq 2 --sw-sq-stride`, without `--db-wqes` |
| MUSQ2x4 | 14,16,20,22 (group 0), 24,26,28,30 (group 1) | `--doca-mode esp_rr --musq-groups 2 --group-hash src --txd 16384 --rxd 2048 --devargs mu_sq_comp_n=128 --db-wqes 128 --esp-decap nic` |
| SWSQ2x4 | the same | the same with `--sw-sq 4 --sw-sq-stride`, without `--db-wqes` |

- **Synthetic traffic** (danger50, `harness/lbflows.py`): N flows = N source addresses, one 5-tuple each.
  - sport 1025 → dport 12345, destination 2.2.2.2, 128 B at the application.
  - RSS2 gets plain UDP. The 2x cases get ESP with one NIC SA per source: 162 B on the wire, 128 B after the DUT
    NIC's decap.
  - Requester lcores: 8, 8, 12 and 10 for 1, 2, 3 and 5 flows, so each source gets the same number of lcores.
- **How the sources were picked** (`pick`, 13 runs at 3 Mpps, in `runs.csv` block `probe`):
  - One MUSQ2x2 run with the hash probe gave each of 1.1.1.1-12 its group.
  - 12 one-source RSS2 runs gave each its RSS core. Every source landed 100 % on one core.
  - The harness then chose the sets with the most even split on both:

| Test | Sources | Groups (g0 : g1) | RSS2 cores (c0 : c1) | Busiest group / core share |
|---|---|---|---|---|
| f1 | 1.1.1.1 | 1 : 0 | 1 : 0 | 1.000 |
| f2 | 1.1.1.1, 1.1.1.7 | 1 : 1 | 1 : 1 | 0.500 |
| f3 | 1.1.1.1, 1.1.1.2, 1.1.1.3 | 2 : 1 | 2 : 1 | 0.667 |
| f5 | 1.1.1.1-5 | 3 : 2 | 3 : 2 | 0.600 |

- **Real traffic:** finding 41's setup.
  - The MAWI trace (50 M packets, 9.78 M flows, 655,653 destinations) from 14 requester lcores.
  - Split 7/7 over SA 1.1.1.1 (group 0) and SA 1.1.1.2 (group 1), for 50.0/50.0 % of the trace.
  - `--tx-trace --esp-sa lcore --src-ips`, 162 B on the wire.
- **Placement** was checked in every smoke and recorded in every run.
  - The shares above held exactly, with every lane at an even share of its group.
  - On the trace, RSS2's busier core took 51.7-51.9 %. The groups took 0.500/0.500 up to 40 Mpps and 0.49/0.51 at
    60-64 (finding 41 saw the same drift).
- **Pass (throughput):** within the steady 1 s windows, nothing missed at RX and nothing refused at TX.
  - The steady windows are those where offered is at least 98 % of the top; the first and last are dropped.
  - The offered load must also be at least 98 % of the target, else the run fails as GEN.
  - The maximum is the highest rate where both runs pass.
  - "≥" marks a case whose next rate failed only because the generator fell short, with nothing lost at the DUT.
- **Schedule:**
  - Each case from its start rate by 4 Mpps, 2 runs per rate, all cases at one rate, until both runs fail.
  - Then 2 runs 2 Mpps below the first failing rate, and one rerun of each isolated failure.
  - 423 runs, 16:42-18:34, plus 25 smoke runs and the 13 pick runs.
  - One gated firmware reset (SQN guard, 17:14, during f2).

## Results

Highest rate where both runs pass, in Mpps:

| Test | RSS2 (2 cores) | MUSQ2x2 (4 cores) | SWSQ2x2 stride (4 cores) | MUSQ2x4 (8 cores) | SWSQ2x4 stride (8 cores) |
|---|---|---|---|---|---|
| 1 flow | **24** | **38** (1.58 ×) | **32** (1.33 ×) | **42** (1.75 ×) | **42** (1.75 ×) |
| 2 flows | **48** | **68** (1.42 ×) | **66** (1.38 ×) | **72** (1.50 ×) | **72** (1.50 ×) |
| 3 flows (2:1) | **36** | **52** (1.44 ×) | **48** (1.33 ×) | **58** (1.61 ×) | **56** (1.56 ×) |
| 5 flows (3:2) | **42** | **58** (1.38 ×) | **54** (1.29 ×) | **60** (1.43 ×) | **60** (1.43 ×) |
| real traffic | **36** | **≥ 60** (≥ 1.67 ×) | **58** (1.61 ×) | **≥ 60** (≥ 1.67 ×) | **≥ 60** (≥ 1.67 ×) |
| with NAT (findings 37-41) | 17 / 34 / 26 / – / 20 | 28 / – / 42 / – / – | 24 / – / 36 / – / – | 42 / 72 / – / – / ≥ 64 | 42 / 72 / – / – / ≥ 64 |

(× = against RSS2 in the same test. The NAT row lists 1 flow / 2 flows / 3 flows / 5 flows / real traffic; – = not
run.)

What stops each case, at the next rate:

| | RSS2 | MUSQ2x2 | SWSQ2x2 stride | MUSQ2x4, SWSQ2x4 |
|---|---|---|---|---|
| limit | its busier core | its lanes with 1 flow; the rings' TX with both groups loaded, the lanes near full | its lanes | the rings' TX |
| busiest core at the max | 24.0-25.2 Mpps, 98-100 % busy, 95-100 cycles per packet (trace: 18.7, 128 cycles) | 17.0-19.0 Mpps per lane, 95-100 %, 126-132 cycles (trace: 15.0, 99 %) | 16.0-16.5 Mpps per lane, 100 %, 144-148 cycles (trace: 14.5) | 9.0-10.5 Mpps per lane, 59-85 % busy, RX bursts 15-19 of 32 |
| fails on | RX | 1 flow: RX; otherwise TX | RX, then TX+RX | TX |

- **LB is cheap.** On the busiest core it costs 21-24 cycles per packet with RSS and the 2x2 lanes, and 25-27 on the
  2x4 lanes (busy cycles are spread over smaller bursts there). NAT cost 58 cycles with one entry (finding 40).
  - So every case forwards more than with NAT, except where the rings limit: one ring (42) and two rings (72) give the
    same numbers as NAT.
  - The real trace barely raises it: 23-25 cycles with RSS2 and the 2x2 lanes, 33-35 on the 2x4 lanes (which run with
    RX bursts of 7-8). Unlike NAT over 655 K destinations (71 cycles, finding 41), LB has no per-flow table.
- **RSS2 is its busier core, about 24-25 Mpps** (2.4 GHz, 95-100 cycles per packet). Each test's maximum is that
  divided by the busier core's share: 24 / 1.0 = 24, 24 / 0.5 = 48, 24 / 0.667 = 36, 25.2 / 0.6 = 42.
  - On real traffic the core manages 18.7 Mpps (128 cycles), against 14.4 with NAT. With 51.8 % on the busier core
    that gives 36.
- **SWSQ2x2 stride is its lanes, 16 Mpps each at 100 % busy** (144-148 cycles per packet, 22 more than a mu_sq lane, as
  finding 32's 24).
  - The maximum follows the busier group's share the same way: 32, 66, 48, 54.
  - On the trace its lanes reach 14.5 Mpps each, 58 in all. At 60 Mpps (58.7 offered) both runs lost at RX and TX.
- **MUSQ2x2 is CPU-bound with one flow** (19 Mpps per lane, 126 cycles, 100 % busy).
  - With both groups loaded it fails on TX refusals first, with the lanes at 95-96 %: at 70 in f2, 54 in f3, 60 in f5.
  - So the two rings and the lanes limit it about equally.
  - On the trace it passes 60 (58.9 offered) with lanes at 99 %. At 64 the generator offered only 62.1, and the DUT
    lost nothing.
- **The 2x4 cases are the rings' TX limit, the same for mu_sq and stride.**
  - One ring: 42 (f1).
  - Two equal rings: 72 (f2).
  - Two unequal rings: 58 / 56 at 2:1 (f3) and 60 at 3:2 (f5). The busier ring fails at about 40 Mpps when the other
    carries 20, below the 42.75 it reaches alone. This is finding 26's effect: the second ring takes part of the
    first one's capacity.
  - Their lanes are 59-89 % busy throughout.
  - On the trace both pass 60 (58.9 offered) and only GEN stops them at 64 (62.0 offered). The DUT lost nothing there,
    with lanes at 83-91 %.
- **The generator on the trace** offers about 62 Mpps at a 64 target with 14 lcores. Finding 41 got 65.3 at 68; the
  schedule stopped at 64 here.
- **Against RSS2:**
  - 2 more cores (MUSQ2x2) give 1.38-1.67 ×. Stride gives 1.29-1.61 ×.
  - 6 more cores (2x4) give 1.43-1.75 ×, capped by the rings.

### Order (real traffic only)

Flow reorders per million responses, from the runs without any whole-run loss (the template default). Recorded, not
a gate:

| | 20-24 Mpps | 40 Mpps | 56-60 Mpps | largest displacement |
|---|---|---|---|---|
| RSS2 | 0 | 0 (every run, losses or not) | – | 0 |
| MUSQ2x2 | 1.2 % (24) | 2.3 % | 2.5-2.7 % | 23 packets |
| SWSQ2x2 stride | 0.9 % (20), 1.3 % (24) | 2.1 % | 2.4-2.5 % | 22 |
| MUSQ2x4 | – | 3.9 % | 5.1-5.6 % | 26 |
| SWSQ2x4 stride | – | 3.9 % | 5.0-5.4 % | 27 |

- This is the disorder of findings 36 and 41: within flows, without loss, short, rising with the rate and with the
  lanes per group.
- mu_sq and stride are equal.
- Runs that stranded or lost packets reorder 5-21 % (finding 35's effect) and are left out.
- In the synthetic tests order is not measured: the decap removes the SN, and the synthetic packets carry no per-flow
  sequence.

### Recorded, outside the verdict

- **7 isolated failures, all passed on rerun:**
  - f1: RSS2 at 12, MUSQ2x4 at 40.
  - f2: RSS2 at 44, SWSQ2x4 at 52.
  - f5: MUSQ2x2 at 56.
  - trace: MUSQ2x2 at 40, SWSQ2x2 at 52.
- **Small strands at the end of 2x4 runs in f3 and f5** (3-5 packets, just over the verdict's stray limit of 2).
  - These tests put 2 or 3 SAs in one group. Each SA ends its sequence numbers at its own place in the lane round
    robin, so the 4 lanes end a few packets apart.
  - It is the mechanism of the 1024-flow attempt (one SA over two groups), but bounded by the number of SAs instead of
    drifting.
- **Passing runs with losses outside the steady windows** (start or end of traffic): 44 of them.
  - f2: 6, f3: 5, f5: 15 (13 of these only the 3-5 packet strand above), trace: 18.
  - At most 10,142 lost at RX, 8,102 refused at TX and 2,733 stranded in one run.
  - On the trace their order is left out (see above).
- **The requester's receive side:**
  - In f1-f3 each source's responses land on one requester core (`--rx-steer rss` on one 5-tuple). Above about
    15-16 M/s per source it misses them: up to 327 M per run in f2.
  - With 5 flows (2 lcores per source and lower rates per source) it lost at most 3.2 M per run and missed none at RX.
  - On the trace it misses tens of thousands per run from 36-40 Mpps and millions from 56 up, as in finding 41.
  - None of this touches the DUT's verdict. The requester's TX never made GEN in the synthetic tests.
- **Bad syndromes 0 and NF misses 0** in every run.

## Agreed deviations from the request

1. **"N flows" = N sources, one SA each,** picked for the most even split the number allows: 1:0, 1:1, 2:1, 3:2 on both
   the groups and RSS2's cores.
2. **`--group-hash src` on all 2x cases.** With one destination it gives the same groups as the default, and the
   trace needs it.
3. **Case options as last given per layout:** 2x2 as 11-13 (`--rxd 4096`), 2x4 as 11-14 (`--rxd 2048`).
4. **Requester lcores 8 / 8 / 12 / 10 / 14,** so each source gets an equal number. The template default is 8.
5. **LB with its default sizes.** The `--nf-pop-file` only feeds LB's hash seeds: the 8-entry NAT table of 11-13 for
   the synthetic tests, the trace's destinations for the trace.
6. **Start rates per case** (about 2/3 of the NAT maxima), with a step-down if a start failed (none did).
7. **Order measured on the trace only.**
8. **One finding (42) and one workbook** for all five tests.
9. **Carried over:** the plain-mode stray rule (up to 10 NF misses in plain RSS2; there were none), cycles per packet
   from the busiest core, 7 s runs. RSS2 uses `esp_rss` on the trace (the trace replay is ESP-only).
10. **Over the time estimate:** the run card said about 1 h 35 of runs. LB being cheap, every case climbed higher and
    the runs took 1 h 52. You chose to continue as agreed (17:12).
11. **A harness fix during the run** (you chose it, 18:33):
    - The harness took any GEN at a case's stop rate as "generator-bound" and skipped the refine.
    - On the trace, SWSQ2x2 failed both runs at 60 with real DUT losses (lanes 100 % busy) and 58.7 offered (97.8 %,
      so GEN as well).
    - `gen_bound()` now counts a stop as generator-bound only when no run at that rate lost at the DUT.
    - The trace block was rerun from the cache; it added the 2 runs at 58, which both passed. SWSQ2x2's trace
      maximum is therefore 58, not "≥ 56".
    - The workbook marks "≥" by the same rule.

## Files

- `harness/lbflows.py`: `preflight`, `dry`, `pick`, `smoke T`, `main T` (T = f1, f2, f3, f5, trace), all with
  `--fw-reset` for the gated SQN guard.
- `harness/build_xlsx.py`: builds the workbook `../lb-flows-2026-11-14.xlsx` and the two PNGs.
  - Sheets: Summary.
  - Maxima: tests × cases, with a native clustered bar chart.
  - Per test, `<test> max`: a native bar chart, value on the bar and the busiest core in the label.
  - Per test, `<test> throughput`: native line charts of forwarded, lost, busiest-core load and CPU against offered,
    plus reorders per million on the trace.
  - Runs.
  - Every line has its own marker: RSS2 diamond, MUSQ2x2 square, SWSQ2x2 circle, MUSQ2x4 triangle, SWSQ2x4 x. The
    2x4 lines are dashed.
- `plot.png`: the maxima per test and an overview of all tests. `plot-detail.png`: the line charts.
- `runs.csv` (blocks `probe`, `smoke`, `main`), `raw/` (DUT logs and CSVs, requester logs), `state.json` (the picked
  groups, RSS cores and source sets), `fw-resets.log`, `pick.out`, `smoke.out`, `main.out`, `dry-run.out`,
  `lbflows.log`.
