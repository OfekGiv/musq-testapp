# NAT, all cases on the same charts (2026-11-15)

This directory regroups the NAT campaigns into one workbook with the same layout as the LB workbook
(`../lb-flows-2026-11-14.xlsx`), so that RSS2, the 2x2 cases and the 2x4 cases share each chart. The cells the earlier
campaigns left empty were measured in `../nat-fill-2026-11-15/` (finding 43), so every (test, case) cell is now
measured.

- **Workbook:** `../nat-combined-2026-11-15.xlsx`.
- **Plots:** `plot.png` (the maxima) and `plot-detail.png` (forwarded, lost, busiest core, CPU and, for the trace,
  order, each against offered).
- **Rebuild:** `python3 harness/build_xlsx.py`. It reads each campaign's `runs.csv` and `raw/dut_*.csv`, and computes
  the maxima the way the LB builder does. The `SOURCES` list in it says which campaign gives which cells.

## Sources

| Test | Campaign | Cases | Finding |
|---|---|---|---|
| 1 flow | `heavy1-nat-2026-11-13` | RSS2, MUSQ2x2, SWSQ2x2 | 38 |
| 1 flow | `heavy1-nat-2x4-2026-11-14` | MUSQ2x4, SWSQ2x4 (its RSS2 repeat, also 17, is not used) | 39 |
| 2 flows | `flows-nat-2026-11-14` (test f2) | RSS2, MUSQ2x4, SWSQ2x4 | 40 |
| 2 flows | `nat-fill-2026-11-15` (test f2) | MUSQ2x2, SWSQ2x2 | 43 |
| 3 flows (2:1) | `nat-fill-2026-11-15` (test f3) | all five | 43 |
| 20 flows | `flows-nat-2026-11-14` (test f20) | RSS2, MUSQ2x4, SWSQ2x4 | 40 |
| 20 flows | `nat-fill-2026-11-15` (test f20) | MUSQ2x2, SWSQ2x2 | 43 |
| Real traffic (MAWI, 2 SAs) | `trace2sa-nat-2026-11-14` | RSS2, MUSQ2x4, SWSQ2x4 | 41 |
| Real traffic (MAWI, 2 SAs) | `nat-fill-2026-11-15` (test trace) | MUSQ2x2, SWSQ2x2 | 43 |

The 3-flow row comes from nat-fill and replaces `heavy3-nat-2026-11-10` (finding 37). That campaign predates the
template's traffic rule: RSS2 got ESP, the frames were 128 B on the wire, with 6 requester lcores and `--rxd 1024`. Its
numbers were RSS2 26, MUSQ2x2 42 and SWSQ2x2 36.

## Maxima

The highest rate where both runs pass, in Mpps.

| Test | RSS2 | MUSQ2x2 | SWSQ2x2 | MUSQ2x4 | SWSQ2x4 |
|---|---|---|---|---|---|
| 1 flow | 17 | 28 | 24 | 42 | 42 |
| 2 flows | 34 | 58 | 52 | 72 | 72 |
| 3 flows (2:1) | 26 | 44 | 38 | 56 | 56 |
| 20 flows | 36 | 58 | 52 | 72 | 72 |
| Real traffic | 20 | 48 | 40 | ≥ 64 | ≥ 64 |

- The recomputed maxima match each campaign's README.
- For the trace, ≥ 64 means the next rate, 68, failed only because the generator fell short (about 65.3 Mpps
  offered); the DUT lost nothing there.
- There is no 5-flow NAT test.

## The setups

The synthetic tests now share one setup:

- **What RSS2 receives:** plain UDP (`--doca-mode none`, 128 B on the wire). On the trace it gets ESP that the DUT NIC
  decrypts and strips (`esp_rss`).
- **The ESP cases:** 162 B on the wire, 128 B after the decap.
- **`--rxd`:** 1024 (RSS2), 4096 (2x2), 2048 (2x4).
- **`--txd`:** 4096 (RSS2), 8192 (2x2), 16384 (2x4).
- **`--work`:** `header` everywhere except the trace, which uses `fixed:0`. On the trace, the NAT table also holds
  655,653 destinations instead of one.
- **Group hash:**
  - The NIC's default at 1, 2 and 20 flows.
  - `--group-hash src` at 3 flows and on the trace.
  - Both place 1.1.1.1-8 the same way.

What still differs:

- **Requester lcores:** 6 at 1 flow, 8 at 2 and 20 flows, 12 at 3 flows, 14 on the trace.
- **Rate steps:**
  - 1 flow: 2 Mpps steps from 18.
  - Everything else: 4 Mpps steps, refined by 2 below the first failure.
