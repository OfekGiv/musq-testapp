# First NAT sweep and the order issue, 2026-11-05

Written on 2026-11-24 from the files here; the result is finding 34 in
[docs/musq-investigation.md](../../musq-investigation.md), which has the setup, the table and the reading.

## What is here

| File | Content |
|---|---|
| `points-<case>-noorder.csv` | One row per case and NF (`none`, `nat`): the strict maximum (3 of 3 runs lose nothing), CPU, cycles and NF time a packet, the first failing rate. Order was reported and not judged ("noorder"). |
| `runs-<case>-noorder.csv`, `raw/` | Every run of the searches, and the DUT and requester logs and CSVs. |
| `ab.csv`, `ab.out`, `smoke.csv`, `calib.csv`, `runs-calib.csv` | The A/B smoke of the harness, and the NAT calibration on one RSS core (38.4 ns a packet). |
| `nat.out`, `nat8.out`, `nat-rss2.out`, `sweep.log` | The three sweeps' console output and the harness log. |
| `order-issue/` | The experiments on where an SA loses its order when its outer destination varies (`exp*.py`), and the figure `order-issue.png` with its script `draw.py`, which holds the measured numbers. |
| `harness/` | `build_xlsx.py`, `plot.py` and the pipelines-SDK patch for the group hash (`--group-hash src`). |

## What is missing

- `harness/sweep.py`, which `build_xlsx.py`, `plot.py` and `order-issue/exp*.py` import, was never copied here.
- No workbook was built.
- The raw runs of the order experiments were in a session scratch directory and are gone.

## Maxima (Mpps, 128 B, 2 SAs, 0 ns of work)

| Case | Cores | No NF | NAT |
|---|---|---|---|
| RSS, each SA on one core | 2 | 58.5 | 25.0 |
| RSS spread | 4 | 91.0 | 50.0 |
| MUSQ2x2 | 4 | 75.0 | 44.0 |
| SWSQ2x2 stride | 4 | 75.0 | 39.5 |
| MUSQ2x4 | 8 | 74.0 | 72.5 |
| SWSQ2x4 stride | 8 | 73.0 | 72.0 |
| Distributor (`--dist-self`), 4 workers | 1 + 4 | 33.75 | 33.75 |
| Distributor (`--dist-self`), 8 workers | 1 + 8 | 34.0 | 32.75 |
