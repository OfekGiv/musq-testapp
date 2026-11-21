# 1 elephant flow through the DUT as NAT, 4 lanes per group: RSS2, MUSQ2x4 and SWSQ2x4 (2026-11-14)

Question: with all of the load in one elephant flow, what is the maximum lossless throughput of RSS2, MUSQ2x4 and
SWSQ2x4 (stride) through a NAT? This is the 2026-11-13 test (`../heavy1-nat-2026-11-13/`, finding 38) with 4 lanes
per group instead of 2.
- On 11-13, MUSQ2x2 and SWSQ2x2 stopped where their 2 active lane cores did: 28 and 24 Mpps.
- Here the flow's group has 4 lanes.

The request followed `docs/test-request-template.md`; the agreed deviations are listed at the end.

## Setup

- **Traffic** (danger50, `harness/heavy1.py`):
  - **One elephant flow:** 1.1.1.1 → 2.2.2.2, UDP 1025 → 12345, 128 B at the application.
  - **6 requester lcores** all send that flow, each at 1/6 of the rate.
  - **RSS2 gets plain UDP,** 128 B on the wire.
  - **MUSQ2x4 and SWSQ2x4 get the same packet inside ESP.** The requester's NIC encrypts it with one SA for all 6
    lcores, 162 B on the wire. The DUT NIC's decap (`--esp-decap nic`) leaves the same 128 B frame.
- **DUT** (danger51):
  - -O3 build, 1 packet per WQE, main lcore 18.
  - Static NAT from `nat-table.dst` (2.2.2.2 → 10.0.0.1, plus 7 fillers).
  - `--work header`.

| Case | Cores | DUT options (plus `--nf nat --nf-pop-file nat-table.dst --work header --pkts-per-wqe 1`) |
|---|---|---|
| RSS2 | 20,22 | `--doca-mode none --musq-group 0 --txd 4096 --rxd 1024 --rx-burst 64 --tx-burst 64` |
| MUSQ2x4 | 14,16,20,22 (group 0), 24,26,28,30 (group 1) | `--doca-mode esp_rr --musq-groups 2 --txd 16384 --rxd 2048 --devargs mu_sq_comp_n=128 --db-wqes 128 --esp-decap nic` |
| SWSQ2x4 | the same | `--doca-mode esp_rr --musq-groups 2 --sw-sq 4 --sw-sq-stride --txd 16384 --rxd 2048 --devargs mu_sq_comp_n=128 --esp-decap nic` |

- **Placement,** checked in the smoke and recorded in every run:
  - RSS2 puts the flow on core 20; core 22 gets nothing.
  - In the 2x4 cases the NIC's group hash puts the one SA in group 0. Its 4 lanes split the flow by SN at exactly
    0.250 each in every run. Group 1's 4 cores stay idle.
- **Pass (throughput):** within the steady 1 s windows, nothing missed at RX and nothing refused at TX. The steady
  windows are those where offered is at least 98 % of the top; the first and last of them are dropped.
  - The offered load must also be at least 98 % of the target, else the run fails as GEN.
  - The maximum is the highest rate where both runs pass.
  - Start-of-traffic losses, stranded packets and the requester's own losses are recorded apart.
- **Runs:**
  - 18, 20 and 22 Mpps, 2 runs each, then +2 Mpps from 24 until both runs at a rate fail.
  - RSS2 failed both runs at 18, so it stepped down from 17 by 1 instead.
  - 65 measured runs, 11:03-11:19, plus 3 smokes. One isolated failure was rerun. No firmware reset.
- **Order is not measured.** After the decap the responses carry no SN.

## Results

| | RSS2 (2 cores) | MUSQ2x4 (8 cores) | SWSQ2x4 stride (8 cores) |
|---|---|---|---|
| 18 / 20 / 22 Mpps: forwarded | 17.55 / 17.72 / 17.12, both runs lose | all | all |
| **highest rate, both runs pass** | **17** (step-down) | **42** (2.47 × RSS2) | **42** (2.47 × RSS2, 1.00 × MUSQ2x4) |
| busiest core there | 17.0 Mpps, 100 % | 10.5 Mpps per lane, 96 % | 10.5 Mpps per lane, 99 % |
| RX burst on that core (of the `--rx-burst` cap) | 61 of 64 | 13.5 of 32 | 20.7 of 32 |
| next rate | 18: both lose 2.5 % at RX | 44: both refused at TX, forward 42.76 | 44: both refused at TX, forward 42.75 |
| what stops it | its one core | the NIC sending from the one ring | the NIC sending from the one shared SQ |
| 2026-11-13, 2 lanes per group (finding 38) | 17 | MUSQ2x2 28 (its 2 cores) | SWSQ2x2 24 (its 2 cores) |

- **With 4 lanes, both shared-ring designs stop at the same place: the NIC's TX rate for one ring.**
  - At 44 Mpps both are refused at TX, with nothing missed at RX. Each of the 4 lanes is refused equally, 0.28-0.33
    M/s.
  - The stride SQ reports claims refused and 11,750 packets in flight at the end of the run, so its ring is full.
  - Both forward 42.75-42.76 Mpps when overloaded.
  - That is one ring with 4 lanes. Finding 25 measured 44-46 Mpps for one ring with 2 lanes, and finding 30 found
    that rings carry less the more lanes share them.
  - Finding 33 had already seen that a plain SQ under 4 queues drains what a 4-lane mu_sq ring drains.
- **The cores are not the limit here.**
  - At 42 Mpps the active lanes carry 10.5 Mpps each. Their RX bursts are 13.5 (mu_sq) and 20.7 (stride) of 32, so
    neither is full.
  - Stride is closer to its cores' limit, at 99 % busy with bursts of 21-24 at 42-44 Mpps. On 11-13 a stride lane
    saturated at about 12.7 Mpps with 2 lanes.
- **Compared with 2 lanes per group (11-13), doubling the lanes on the flow's group:**
  - takes mu_sq from 28 to 42 Mpps (× 1.5), because the ring stops it before its cores do;
  - takes stride from 24 to 42 (× 1.75).
  - The gap between the designs disappears: it was a per-core cost (+20-28 cycles per packet), and the cores no
    longer limit.
  - A difference to keep in mind: the 2x4 cases ran with `--rxd 2048`, the 2x2 cases with `--rxd 4096`.
- **RSS2 repeats 11-13 exactly:** 17 Mpps lossless on one core, about 17.5-17.9 when overloaded.
  - One overloaded run at 22 Mpps forwarded 16.3. Its NAT took 65 cycles a packet instead of 58, and the cause is not
    known. It is a failing rate, so the result is unaffected.
- **Busy % at partial bursts:** at 18 Mpps (4.5 Mpps per lane) the lanes show 79-81 % busy, at 420-430 busy cycles
  per packet with bursts of 3. Both fall as the bursts grow, as on 11-13.
- **Isolated losses:**
  - MUSQ2x4 run 2 at 24 Mpps lost 4,922 packets in the steady windows and stranded 2,453. Run 1 and the rerun passed,
    as did every MUSQ2x4 run from 26 to 42. This is the kind of isolated mid-run mu_sq event seen in findings 36
    and 37.
  - MUSQ2x4 run 1 at 36 lost 3,960 packets at the start of traffic only (the whole-run count).
- **The requester, as on 11-13:**
  - One 5-tuple puts every response on one requester RX core, which took 11.8-16.5 M responses/s. So every run shows
    requester losses (RX drops at its NIC).
  - Its TX dropped nothing, and offered was 100.0 % of the target in every run (no GEN).
  - The verdict uses only the DUT's counters.

## Agreed deviations from the request

1. **Layout:** the rows were named musq2x4/swsq2x4 but described 2x2 (`2 x 2`, `20-26`, `--sw-sq 2`). You chose 2x4
   with `--txd 16384`, which is 4096 descriptors per lane as in the 2x2 cases and findings 30/33. `--rxd 2048` is as
   requested.
2. **Typo:** RSS2's `--txd 4096--rx-burst 64` was read as `--txd 4096 --rx-burst 64`. RSS2 kept `--rxd 1024`.
3. **Section C leftovers** ("1.1.1.1-3", "2 per flow", "2:1") were read as one elephant flow from 1.1.1.1 on all 6
   requester lcores, as you confirmed.
4. **`--sw-sq-stride`** (the template's default placement).
5. **Traffic by the template's rule:** RSS2 got plain UDP at 128 B, the 2x4 cases ESP at 162 B (128 B inner).
6. **The 11-13 stray rule for plain mode was carried over.**
   - RSS2's smoke had 7 NF misses from stray frames (3 of them on the core without the flow), within the limit of 10.
   - The smoke's log line prints "0 NF misses" there regardless. That message is wrong but changes nothing; the
     row in `runs.csv` has the real 7.
7. **Step-down for RSS2,** from 17 Mpps by 1 Mpps: it passed at 17.
8. **Unchanged from 11-13:** the requester's single RX core (recorded only), order not measured, and cycles per
   packet taken from the busiest core.
9. **Budget raised to 30 min.** The full schedule from 24 Mpps ran; the runs took 16 min.

Also done before the runs:
- The hosts had rebooted at about 09:20, so their setup was restored from the host-state table.
- A system header update (`/usr/include/stdc-predef.h`) made ninja rebuild `build-ppw1-o3` and
  `build-nodoca-ppw1-o3`, from unchanged sources.

## Files

- `harness/heavy1.py`: the 11-13 harness with these cases (`preflight`, `dry`, `smoke`, `main`).
- `harness/build_xlsx.py`: builds the workbook `../heavy1-nat-2x4-2026-11-14.xlsx` and the two PNGs.
  - Sheets: Summary; Max throughput, with a native bar chart (values on the bars, the busiest core in the labels);
    Throughput, with native line charts of forwarded, lost, busiest-core load and CPU against offered; Runs.
  - `plot.png` is the max-throughput bar chart. `plot-detail.png` has the four line charts.
- `runs.csv` (every run, smokes included), `raw/` (DUT logs and CSVs, requester logs), `dry-run.out`, `smoke.out`,
  `main.out`, `heavy1x4.log`, `nat-table.dst`.
