# Real traffic split over 2 SAs through the DUT as NAT: RSS2, MUSQ2x4 and SWSQ2x4 (2026-11-14)

Question: with real traffic, what is the maximum lossless throughput of RSS2, MUSQ2x4 and SWSQ2x4 (stride) through
a NAT, with both mu_sq / stride groups loaded? This follows findings 38-40 (synthetic 1, 2 and 20 flows) and the
stopped 1024-flow attempt (`../flows1024-nat-2026-11-14/`, below). The request followed
`docs/test-request-template.md`; the agreed deviations are listed at the end.

## Why two SAs, and the requester change

The 1024-flow attempt drew each packet's destination from 1,024 addresses under one SA. Its smoke failed on musq2x4:
- The NIC's group hash (outer source + destination) gave each group a random half of the one SA's sequence numbers.
- mu_sq then picks a lane by SN, so the 4 lanes of a group got uneven, drifting counts.
- The ring sends slots in order, so the packets of a lane that was ahead waited for the others.
- At the end of each 3 Mpps run, 10,632-15,392 packets were stranded. That is exactly the sum over each group of (the
  busiest lane's packets − each lane's).

The trace replay of finding 36 has the same problem on two groups: it sends everything under one SA
(`--esp-sa port`). You chose to split the trace over two SAs, one per group. That needed a requester change, now in
`src/` (uncommitted):
- **The new mode:** `--tx-trace` with `--esp-sa lcore --src-ips` (`fill_trace` in `requester.cpp`, the validation
  and help in `config.cpp`, a log line in `esp_hw.cpp`).
  - Each lcore sends its trace flows from its own `--src-ips` address instead of the trace's source.
  - The NIC encrypts them under that address's SA, so each SA carries its lcores' flows whole, with an unbroken SN
    stream.
- **The DUT** takes `--group-hash src`, so each SA lands in one group.
- **What stays the trace's:** destinations, ports, protocols and TCP flags.
- **Checks before the runs:**
  - Scratch builds on both hosts compiled cleanly under `werror`.
  - The new validation rejects the mode without `--src-ips`.
  - The `--esp-sa port` path is unchanged.
  - The live binaries were rebuilt after "go".

## Setup

- **Traffic** (danger50, `harness/trace2sa.py`): the MAWI trace of finding 36.
  - The capture is samplepoint-F, 2026-10-01 14:00: 50 M IPv4 TCP/UDP packets, 9,775,859 flows, 655,653
    destinations.
  - `prep` rebuilt it into danger50's `/dev/shm` in 345 s and checked it against 11-07: the same counts and the same
    destination list.
  - **14 requester lcores** (2-28), each at its share of the trace's packets (`--trace-pace proportional`).
  - **Sources:** 1.1.1.1 (group 0) and 1.1.1.2 (group 1), picked by the hash probe under `--group-hash src`.
  - **The 7/7 split** of lcores between the two SAs was chosen for equal shares of the trace (`ABAAABAABBABBB`):
    49.995 % / 50.005 %.
  - **Frames:** 162 B on the wire (`--trace-sizes fixed`), 128 B after the DUT NIC's decap.
  - **Order:** each flow carries its own sequence, and the requester counts reorders per flow.
- **DUT** (danger51):
  - -O3 build, 1 packet per WQE, main lcore 18.
  - `--esp-decap nic`.
  - NAT on the trace's 655,653 destinations (`--nf-pop-file`).
  - `--work fixed:0`: the trace requester matches requests too, and header work would write into TCP packets.

| Case | Cores | DUT options |
|---|---|---|
| RSS2 | 20,22 | `--doca-mode esp_rss --musq-group 0 --txd 4096 --rxd 1024 --rx-burst 64 --tx-burst 64` (RSS on the decapped inner header) |
| MUSQ2x4 | 14,16,20,22 (group 0), 24,26,28,30 (group 1) | `--doca-mode esp_rr --musq-groups 2 --group-hash src --txd 16384 --rxd 2048 --devargs mu_sq_comp_n=128 --db-wqes 128` |
| SWSQ2x4 | the same | `--doca-mode esp_rr --musq-groups 2 --group-hash src --sw-sq 4 --sw-sq-stride --txd 16384 --rxd 2048 --devargs mu_sq_comp_n=128` |

- **Placement,** checked in the smoke and recorded in every run:
  - RSS2's busier core takes 51.7-51.9 % of the trace.
  - In the 2x4 cases the groups take 0.500/0.500 up to 44 Mpps and 0.508/0.492 at 68. Every lane takes 0.250 of its
    group.
- **Pass (throughput):** within the steady 1 s windows, nothing missed at RX and nothing refused at TX. The steady
  windows are those where offered is at least 98 % of the top; the first and last of them are dropped.
  - The offered load must also be at least 98 % of the target, else the run fails as GEN.
  - The maximum is the highest rate where both runs pass.
- **Order** is taken from the runs without any whole-run loss only (the template default). It is recorded, not a
  gate.
- **Runs:**
  - Steps of 4 Mpps: RSS2 from 12, the 2x4 cases from 24.
  - Then 2 runs 2 Mpps below the first failing rate, and one rerun of each isolated failure.
  - 63 runs, 13:20-13:39, plus 4 smoke runs. No firmware reset.

## Results

| | RSS2 (2 cores) | MUSQ2x4 (8 cores) | SWSQ2x4 stride (8 cores) |
|---|---|---|---|
| **highest rate, both runs pass** | **20** | **≥ 64** (3.2 × RSS2) | **≥ 64** (3.2 × RSS2) |
| next rate | 24: one run of two loses 0.001 % at RX; 26: both lose; 28: forwards 27.9 | 68: GEN, the generator offers 65.3; the DUT loses nothing | 68: GEN, offered 65.4; nothing lost |
| busiest core at the max | 10.4 Mpps, 99 % busy | 7.9 Mpps per lane, 94 %, RX bursts 10 of 32 | 7.9 Mpps per lane, 96 %, RX bursts 13 of 32 |
| flow reorders, runs without whole-run loss | 0 at every rate | 2.0 % at 24 Mpps, rising to 5.7 % at 68 | 1.8 % at 24, rising to 5.9 % at 68 |
| largest displacement in a flow | 0 | 10-34 packets | 9-34 packets |

- **The shared-ring cases forward everything the generator can send.**
  - At 68 Mpps the 14 requester lcores are all 100 % busy and send 64.97 Mpps together. The lcore with the trace's
    heaviest flow sends 6.70 of its 6.76 Mpps.
  - The DUT forwards all 65.3 Mpps with nothing lost or stranded.
  - Its lanes carry 8.3 Mpps each at 94-97 % busy, with RX bursts of 12-15 of 32, so not full.
  - The two rings' TX limit, about 74.5 Mpps (finding 40), is not reached.
  - So "≥ 64" is the generator's limit with this trace (about 65 Mpps with 14 lcores, against about 50 with 8 in
    finding 36). The DUT's own limit is above it.
  - mu_sq and stride are equal throughout.
- **RSS2 stops at 20 Mpps with real traffic.**
  - Its busier core carries 51.8 % of the trace. At 24 Mpps (12.4 Mpps on that core, 99.8 % busy, RX bursts of 28 of
    64) one run of two lost 0.001 %.
  - Overloaded, at 28 Mpps, the core forwards 14.4 Mpps at 166 busy cycles per packet.
  - NAT over 655 K destinations costs 71 cycles of that, against 58 for one entry (finding 40).
  - Finding 36 got 21.75 with the same trace on 2 cores (128 B on the wire).
- **Order:** RSS never reorders. mu_sq and stride reorder 2-6 % of the responses within flows with no loss, rising
  with the rate; the displacements are short.
  - This is the same kind of disorder as finding 36 (2.7-3.8 % at 32 Mpps on 4 lanes there).
  - Finding 36's likely cause is the trace's packets reaching the DUT not in SN order. It is not tested here, because
    the decap removes the SN.
- **Losses and stranding outside the verdict:**
  - MUSQ2x4 had two isolated failures: 28 Mpps run 2 (431 lost at RX, 1,209 stranded) and 48 Mpps run 1 (9,832 lost,
    4,067 stranded). Both reruns passed, as did everything above.
  - 8 runs at 40-52 Mpps (6 stride, 2 mu_sq) stranded 30-192 packets at the end without losing anything in the
    steady windows. Their order is left out (the template default); they reordered 9-23 %, the effect of finding 35.
- **The requester's receive side** misses responses from 40 Mpps up: 0.2 M per run at 40, up to 39.6 M at 68. This is
  the limit finding 36 saw above about 33 Mpps. It is recorded only; its TX is what made GEN.

## Agreed deviations from the request

1. **The requester code change** (option c), as described above.
2. **The trace's source addresses become 1.1.1.1 and 1.1.1.2.** Destinations, ports and protocols stay the trace's.
   Two trace flows that differed only by source become one 5-tuple at the DUT. The requester's order check uses its
   own flow tags, so it is unaffected.
3. **RSS2 uses `esp_rss`, not plain packets:** the trace replay is ESP-only, as in findings 36-37.
4. **14 requester lcores** instead of the template's 8, to push the generator higher. It still limited, at about 65
   Mpps.
5. **Frames are 162 B on the wire,** 128 B at the application. Finding 36 used 128 B on the wire.
6. **`--work fixed:0`,** as in finding 36.
7. **Start rates:** RSS2 from 12 Mpps, the 2x4 cases from 24.
8. **Reporting:** order is taken from the runs without whole-run loss (the template default). The first build of the
   workbook averaged all runs; that was corrected before the write-up.

## Files

- `harness/trace2sa.py`: `prep` (rebuilds and checks the trace, chooses the split), `preflight`, `dry [--bin]`, `smoke`,
  `main`.
- `harness/build_xlsx.py`: builds the workbook `../trace2sa-nat-2026-11-14.xlsx` and the two PNGs.
  - Sheets: Summary; `trace2sa max`, with a native bar chart (generator-bound bars marked); `trace2sa throughput`,
    with native line charts of forwarded, lost, busiest-core load and CPU, and reorders per million against offered;
    Runs.
  - `plot.png` is the maxima. `plot-detail.png` has the five line charts.
- `runs.csv`, `raw/` (DUT logs and CSVs, requester logs), `state.json` (split, lcore shares, pair, group map),
  `prep.out`, `dry-run.out`, `smoke.out`, `main.out`, `trace2sa.log`.
- The 1 GB trace stays in danger50's `/dev/shm/musq-trace/` until the next reboot. `prep` rebuilds it.
