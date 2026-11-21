# 1 heavy flow through the DUT as NAT: RSS2, MUSQ2x2 and SWSQ2x2 (2026-11-13)

Question: when all of the load is a single flow, what is the maximum lossless throughput of RSS2, MUSQ2x2 and
SWSQ2x2 (stride) through a NAT? RSS cannot split a flow over cores. mu_sq and stride spread a flow over the lanes of
the group the NIC hashes it to. The request followed `docs/test-request-template.md`; the agreed deviations are
listed at the end.

## Setup

- **Traffic** (danger50, `harness/heavy1.py`):
  - **One flow:** source 1.1.1.1, destination 2.2.2.2, UDP 1025 → 12345, 128 B at the application.
  - **6 requester lcores** all send that flow, each at 1/6 of the rate.
  - **rss2 gets plain UDP,** 128 B on the wire (`--traffic udp --rx-steer none`).
  - **musq2x2 and swsq2x2 get the same packet inside ESP.** The requester's NIC encrypts it (`--esp-encap hw`), with
    one SA and one SN counter for all 6 lcores (`--src-ips 1.1.1.1`).
    - It is 162 B on the wire, so that the DUT NIC's decap leaves the same 128 B frame as rss2's.
- **DUT** (danger51): -O3 build, 1 packet per WQE, main lcore 18.
  - **NAT:** static NAT from `nat-table.dst`, which maps 2.2.2.2 to 10.0.0.1. The table also holds 7 filler entries,
    because `rte_hash` needs at least 8.
  - **`--work header`:** marks the response for the requester and adds no busy-wait.

| Case | Cores | DUT options (plus `--nf nat --nf-pop-file nat-table.dst --work header --pkts-per-wqe 1`) |
|---|---|---|
| RSS2 | 20,22 | `--doca-mode none --musq-group 0 --txd 4096 --rxd 1024 --rx-burst 64 --tx-burst 64` |
| MUSQ2x2 | 20-26 | `--doca-mode esp_rr --musq-groups 2 --txd 8192 --rxd 4096 --devargs mu_sq_comp_n=128 --db-wqes 128 --esp-decap nic` |
| SWSQ2x2 | 20-26 | `--doca-mode esp_rr --musq-groups 2 --sw-sq 2 --sw-sq-stride --txd 8192 --rxd 4096 --devargs mu_sq_comp_n=128 --esp-decap nic` |

- **Placement,** checked in the smoke and recorded in every run:
  - RSS2 puts the flow on core 20; core 22 gets nothing.
  - In the 2x2 cases the NIC's group hash puts the one SA in group 0. Its two lanes split the flow by SN at exactly
    0.500/0.500 in every run. Group 1's two cores stay idle.
- **Pass (throughput):** within the steady 1 s windows, nothing missed at RX and nothing refused at TX. The steady
  windows are those where offered is at least 98 % of the top; the first and last of them are dropped.
  - The offered load must also be at least 98 % of the target, else the run fails as GEN.
  - The maximum is the highest rate where both runs pass.
  - Start-of-traffic losses, stranded packets and the requester's own losses are recorded apart.
- **Runs:**
  - 18, 20 and 22 Mpps, 2 runs each, all cases at one rate before the next.
  - Then +2 Mpps from 24 until both runs at a rate fail.
  - RSS2 failed both runs at 18, so it stepped down from 17 Mpps by 1 instead.
  - 32 measured runs, 17:21-17:29. There were no isolated failures to rerun and no firmware reset.
- **Order is not measured.** After the decap the responses carry no SN.

## Results

| | RSS2 (2 cores) | MUSQ2x2 (4 cores) | SWSQ2x2 stride (4 cores) |
|---|---|---|---|
| 18 Mpps: forwarded | 17.60, both runs lose | 18.00 | 18.00 |
| 20 Mpps | 17.74, both lose | 20.00 | 20.00 |
| 22 Mpps | 17.92, both lose | 22.00 | 22.00 |
| **highest rate, both runs pass** | **17** (step-down) | **28** | **24** |
| its busiest core there | 17.0 Mpps, 100 % | 14.0 Mpps per lane, 100 % | 12.0 Mpps per lane, 100 % |
| busy cycles per packet there (NAT part) | 141 (58) | 171 (60) | 199 (62) |
| next rate | 18: both lose 2.3 %, forward 17.6 | 30: both lose 4.5 %, forward 28.7 | 26: both lose 2.4 %, forward 25.4 |
| relative | 1 | 1.65 × RSS2 | 1.41 × RSS2, 0.86 × MUSQ2x2 |

- **At the loads you asked for (18-22 Mpps), mu_sq and stride forward everything and RSS2 forwards none of them
  losslessly.**
  - The one flow pins one RSS core. That core forwards 17.6-17.9 Mpps when overloaded and 17 losslessly, while the
    second core idles at 0 %.
- **One flow uses 2 of the 4 cores in the 2x2 cases.**
  - mu_sq and stride share the flow evenly over the two lanes of its group.
  - The other group gets nothing: a single SA lands in a single group.
  - So the 2x2 cases reach 1.65 × and 1.41 × RSS2 on twice RSS2's active cores.
- **The core with the most load decides, as in finding 37.**
  - The lossless rate per busy core is 17 Mpps on RSS, 14 on a mu_sq lane and 12 on a stride lane.
  - Finding 37 (3 flows split 2:1) got 17.3, 14.0 and 12.0. The number of flows doesn't change the per-core
    limit; it only sets how much load lands on the busiest core.
  - The setups differ: RSS2 now takes plain UDP, and the ESP cases 162 B frames with `--rxd 4096`, where 11-10
    used 128 B and `--rxd 1024`. At this 1 Mpps-per-lane resolution that makes no visible difference.
- **Per-packet cost on a full core, at 2.4 GHz:**
  - RSS 134-141 cycles; a mu_sq lane 167-171 (+30); a stride lane 189-199 (+58).
  - NAT is 58-62 cycles (24-26 ns) of each.
  - 2.4 GHz divided by these gives the overloaded rates measured: 17.9, 14.3 and 12.7 Mpps.
- **Busy % is not headroom on the lanes.**
  - At 18 Mpps (9 Mpps per lane) the 2x2 lanes show 95-98 % busy, yet they take 50-60 % more.
  - At low load their RX bursts are small (8-10 packets), and the per-burst cost makes the busy cycles per packet
    253-260. Both fall as the bursts fill.
  - A lane is really full when its bursts reach the 32-packet `--rx-burst`: 31.5 at mu_sq's 28 Mpps, 29.4 at
    stride's 24.
- **Overload:**
  - Every failure is RX missed at the DUT, with nothing refused at TX.
  - The 2x2 cases also strand 800-3,100 packets at the end of a failing run. RSS2 strands none.
- **The requester's matching is generator-bound here, as the run card expected; the DUT verdict is not.**
  - A single 5-tuple sends every response to one requester RX queue, so one lcore receives and matches them all.
    - That lcore takes 15.3-16.5 M responses a second, whatever the rate, at about 120-130 cycles each. It also
      sends its own sixth of the load.
    - Five of every six responses complete into another lcore's tracker, a cross-core write.
    - Its 8192-entry RX ring stays full, and the requester NIC drops the rest (`rx_out_of_buffer`). Every main run is
      above 15.5 Mpps, so every run shows requester losses; the 3 Mpps smokes lost none.
  - "Req lost" is booked to the core that sent the request. A sender counts a loss when it reuses a tracker slot whose
    request was never answered. So the losses show up on the TX-only cores, but every one of them is a response the
    requester NIC dropped at RX (or the DUT dropped, in the runs that fail).
    - In RSS2's 17 Mpps runs, the receiving core's own requests lost none: it sends right after it polls, so its
      responses arrive while its ring still has room.
  - The requester's TX loses nothing: 0 TX drops in all 32 runs, and offered was 100.0 % of the target (no GEN).
  - The requester's RTTs here (about 500-770 µs) are the time a response waits in that full RX ring, not the DUT's.
  - In every passing run the DUT's NIC TX equals the offered rate. The DUT verdict uses only the DUT's counters.

## Agreed deviations from the request

1. **One flow.** The request said "1 heavy flow" but kept the 3-flow example's "sources 1.1.1.1-3, 2 per flow,
   2:1". It was read as one source (1.1.1.1) on all 6 requester lcores, with placement 1:0 (1 core, or 1 group of
   2 lanes).
2. **Typo:** RSS2's `--txd 4096--rx-burst 64` was read as `--txd 4096 --rx-burst 64`.
3. **`--sw-sq-stride`** was added to SWSQ2x2 (the template's default placement).
4. **Traffic by the template's rule:** RSS2 gets plain UDP, the 2x2 cases ESP at 162 B on the wire (128 B inner).
   So the numbers are not directly comparable with finding 37, which sent ESP at 128 B on the wire to all three cases.
5. **Requester risk, flagged in the run card:** with a single flow, all the responses land on one requester RX
   queue. Its losses are recorded only (see Results).
6. **Order is not measured:** the NIC decap strips the SN, and the requester's other order check works only with a
   trace.
7. **Step-down for RSS2.** You asked for it ("go with step-down"): because RSS2 failed both runs at 18 Mpps, it
   stepped down from 17 by 1. It passed at 17.
8. **Smoke fix for plain-mode strays,** approved after the first smoke stopped. That attempt is kept in
   `smoke-try1/`.
   - With `--doca-mode none` no pipeline drops non-test frames. 7 of them reached the NAT as misses, 3 of them on
     the core without the flow. The kernel's own frames added 6 to NIC TX.
   - The fix: up to 10 NF misses pass RSS2's smoke, and its whole-run DROP flag counts only packets the app sent that
     never left. No verdict number changed.
9. **Reporting:** `runs.csv`'s `cyc_per_pkt` is the mean over all cores, so the idle cores halve it in every case
   here. The workbook and the table above use the busiest core's cycles per packet instead. `build_xlsx.py` computes
   it from `raw/` over the same steady windows.

Also done before the runs:
- The hosts had rebooted at about 16:05, so their setup was restored from the host-state table.
- A system header update made ninja rebuild all 4 binaries, from unchanged sources and with no warnings.

## Files

- `harness/heavy1.py`: the harness, with `preflight`, `dry` (the `--dry-run` of every command line), `smoke` and
  `main`. It reuses the trace-nat helpers.
- `harness/build_xlsx.py`: builds the workbook `../heavy1-nat-2026-11-13.xlsx` and the two PNGs.
  - Sheets: Summary; Max throughput, with a native bar chart (values on the bars, the busiest core in the labels);
    Throughput, with native line charts of forwarded, lost, busiest-core load and CPU against offered; Runs.
  - `plot.png` is the max-throughput bar chart. `plot-detail.png` has the four line charts.
- `runs.csv`: every run, smoke included. The first smoke's row is tagged `smoke-try1`.
- `raw/`: the DUT logs and CSVs, and the requester logs.
- `dry-run.out`, `smoke.out`, `main.out`, `heavy1.log`.
- `smoke-try1/`: the first rss2 smoke, before the stray fix.
- `nat-table.dst`.
