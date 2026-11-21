# RSS2 against MUSQ2x2 at 128 B (2026-11-01)

MUSQ2x2 with `--txd 8192` forwards 75 Mpps with nothing lost and both flows in order, and
at most 77.5 Mpps. Its first sweep, with `--txd 2048`, lost the order from 60 Mpps on because
of a few hundred TX refusals in the first second of traffic. Write-up: finding 24 in
[../../musq-investigation.md](../../musq-investigation.md). Workbook with the charts:
[../rss2-vs-musq2x2-128B-2026-11-01.xlsx](../rss2-vs-musq2x2-128B-2026-11-01.xlsx).

| Layout, 128 B | Cores | SQs | Nothing lost, in order, up to | Most forwarded | What fails first |
|---|---|---|---|---|---|
| MUSQ2x2, `--txd 8192` per ring | 4 | 2 shared | 75 Mpps | 77.5 Mpps at 78 offered | 76: refusals, then order |
| MUSQ2x2, `--txd 2048` per ring | 4 | 2 shared | 55 Mpps | 73.0 Mpps at 75 offered | 60: refusals at the start, then order |
| RSS2, `--txd 1024` per queue (one run per rate) | 2 | 2 | 60 Mpps, with 366 refused at the start (order not checked) | 66.0 Mpps at 70 offered | 65: TX refused |

RSS2 has not had a larger ring yet, so the comparison is not like for like. The 75 Mpps rests
on 3 runs each at 60, 65, 70, 72, 74 and 75 Mpps and one each at 20 to 55.

The two flows, 1.1.1.1 and 1.1.1.2 to 2.2.2.2, land in groups 0 and 1 in every run (the
responder's `--hash-probe`, checked by the harness). At 75 Mpps each of the 4 RX queues gets
18.75 Mpps.

## What limits two rings

The cases `le_*` run with the lane-epoch log on (100 µs epochs), one run per rate, `--txd 8192`,
1 packet per WQE, one flow per ring or SQ. Ring used is the median of `wqe_s - wqe_free` over the
lanes in the steady part. Plain SQs run behind the steering pipeline with mu_sq off, because a
no-DOCA binary cannot read the PMD's lane status.

| Layout | Cores | Offered | Forwarded | Refused | RX lost | Ring used | CPU busy |
|---|---|---|---|---|---|---|---|
| 1 ring | 2 | 44 Mpps | 44.02 | 0 | 0 | 29 % | 93 % |
| 1 ring | 2 | 48 Mpps | 45.80 | 4.6 % | 0 | 98 % | 92 % |
| 2 rings | 4 | 75 Mpps | 74.98 | 0 | 0 | 43 % | 79 % |
| 2 rings | 4 | 78 Mpps | 77.43 | 0.7 % | 0 | 96 % | 81 % |
| 2 rings | 4 | 85 Mpps | 76.81 | 9.6 % | 0 | 98 % | 83 % |
| 4 rings | 8 | 100 Mpps | 100.01 | 0 | 0 | 12 % | 56 % |
| 4 plain SQs | 4 | 80 Mpps | 80.00 | 0 | 0 | 2 % | 90 % |
| 4 plain SQs | 4 | 90 Mpps | 85.23 | 0 | 5.3 % | 3 % | 94 % |

There is no NIC limit near 78 M WQEs per second: four rings and four plain SQs both pass it. What
stops two rings is each ring filling at about 39 Mpps, when one ring alone carries 46, and the
lanes have read what the NIC completed (`cq_done` about 0.15).

### Where the rings stop

Finding 25. Three runs around each limit, except the 2 x 4 row:

| Rings x lanes | Cores | Nothing lost, in order, up to | Most forwarded | Per ring at the peak | Cores busy at the peak |
|---|---|---|---|---|---|
| 1 x 2 | 2 | 44 Mpps | about 46 | 46 | 92 % |
| 2 x 2 | 4 | 75 Mpps | 77.5 | 38.8 | 81 % |
| 4 x 2 | 8 | 105 Mpps | about 107 | 26.8 | 64 % |
| 2 x 4 | 8 | below 78 Mpps | 75.0 | 37.5 | 52 % |

`--txd 16384` on 2 x 2 peaks at 78.0. With ring 0 above its limit, ring 0 forwards 45.5, 43.1, 41.6, 39.2 and 38.7
Mpps as ring 1 carries 0, 7, 16, 30 and 38.7 (cases `le_2r_*`, an address repeated in `--src-ips` shares the
traffic unevenly; sheet Ring interaction). So the rings share one capacity, which is not a fixed total. The
"about 0.2 Mpps of ring 0 per Mpps on ring 1" read from these five points is an average over a curve that
is steep at first and flat at the end: see the next section. What is shared is not known.

## How much one ring costs the other

Finding 26. Case `ri_2x2`: 2 rings x 2 lanes as above, `--txd 8192`, `mu_sq_comp_n=128 --db-wqes 128`.
The requester offers ring 0 (source 1.1.1.1) a fixed 50 Mpps with `--rps-per-src`, more than one ring
forwards alone, so ring 0 stays full and refusing; ring 1 (source 1.1.1.2) gets the target minus 50.
16 rates, 3 runs each, lane-epoch log on in every run. Each ring's rate is what its lanes posted, from
the lane-epoch log over the steady window (`harness/ring_interaction.py`, `ring-interaction.csv`).

| Ring 1 forwards, Mpps | 0 | 2 | 4 | 6 | 8 | 10 | 12 | 16 | 20 | 24 | 28 | 32 | 36 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Ring 0 forwards, Mpps | 45.59 | 44.78 | 44.24 | 43.78 | 42.79 | 42.55 | 41.87 | 41.06 | 40.73 | 40.10 | 39.36 | 39.04 | 38.92 |
| Ring 0 lost per Mpps of ring 1 | | 0.40 | 0.34 | 0.30 | 0.35 | 0.30 | 0.31 | 0.28 | 0.24 | 0.23 | 0.22 | 0.20 | 0.19 |
| Ring 1 queue, mean packets | 1 | 217 | 238 | 246 | 271 | 286 | 310 | 354 | 524 | 456 | 518 | 1,199 | 2,391 |

- **The cost is concave.** Per Mpps of ring 1, ring 0 loses 0.40 over the first 2 Mpps, 0.29 from 2 to
  12, 0.16 from 12 to 28 and 0.05 from 28 to 36. Ring 0 levels off near 38.9, the share each ring gets
  when both are full. The three runs per rate agree within 0.4 Mpps, mostly within 0.2.
- **Both rings full:** ring 1 refuses from 40 Mpps offered on. Both carry 38.6 at 90 Mpps offered (77.2
  in all); more overload lowers both: 75.4 at 94, 73.9 at 100.
- **Not tied to ring 1's events.** Binned by 100 µs epoch, ring 0 forwards the same whether ring 1 rang
  0, 1 or 2 doorbells or completed 0 or 256 WQEBBs in that epoch: 44.88 against 44.75 at ring 1 = 2,
  where the whole-run cost is 0.8. The cost holds for as long as ring 1 carries traffic.
- **Not the doorbell batch.** Ring 1's lanes post 128 slots per doorbell, so at 1 Mpps per lane the ring
  can wait up to about 128 µs for its slower lane. With `--db-wqes 512` (cases `ri_2x2_db512`, 2 runs
  per rate) those waits and ring 1's queue are about 4 and 3 times longer, and the cost does not
  change:

| Ring 1 forwards, Mpps | 2 | 4 | 10 | 20 |
|---|---|---|---|---|
| Ring 0 loses, `--db-wqes 128` (ring 0 alone 45.59) | 0.80 | 1.35 | 3.04 | 4.85 |
| Ring 0 loses, `--db-wqes 512` (ring 0 alone 45.65) | 1.12 | 1.57 | 2.94 | 4.65 |
| Ring 0 loses, `--db-wqes 16` (ring 0 alone 45.06) | 0.98 | 1.64 | 3.68 | 6.12 |

  `--db-wqes 16` costs more from 10 Mpps on, but there ring 0's cores run at 100 % for 2.8 M doorbells
  per second and lose 0.6 to 2.4 % on RX, so that row is not a clean comparison.
- **The cores are not it:** ring 0's lanes run at 89 to 94 % busy, ring 1's at 23 to 89 %, each on its
  own core.
- The first 11 runs (ring 1 at 0 to 10 Mpps) were made while the NIC firmware held an internal error
  left by another user's VF set-up (devlink `fw` reporter in error, VF pages at -19); after the next
  two-ring start the hash pipe stopped coming up and danger51 was rebooted. Rerun after the reboot,
  they agree within 0.2 Mpps except the one run at ring 1 = 6, which was 0.5 low. The table uses the
  reruns; the old rows are in `runs-ri_2x2-before-reboot.csv`, their logs in `raw/before-reboot/` and
  `lane-epoch/before-reboot/`.
- The requester misses part of the responses at low ring-1 rates (one source IP's responses land on
  one requester queue, which runs out of buffers at about 10 Mpps): requester side only, the DUT's
  counters do not depend on it.

The logs are in `lane-epoch/lane_<case>_r<rate>_<run>.csv`, 40 to 155 MB each, not in git. Rows cover the
DUT's whole life, so most of the first seconds are idle. `wqe_ci` counts ring WQEBBs (2 per packet on
a 2-lane ring, 1 on a plain SQ) and `wqe_pi` the WQEBBs that lane has seen completed, so it moves
when a completion is read, every 128 of the lane's slots under mu_sq. Both wrap at 65,536. The last
column, `group`, is the ring: split on it before using `lane_epoch_report.py`, whose skew figures
assume one ring.

## CPU per core

CPU busy % of each forwarding core on the DUT: the share of its cycles in loop passes that
handled at least one packet, the rest being empty polls. Means over the runs at a rate; all
rates are on the Table sheet and in the third chart.

| Layout | Offered | lcore 20 | lcore 22 | lcore 24 | lcore 26 | Forwarded |
|---|---|---|---|---|---|---|
| MUSQ2x2, `--txd 8192` | 40 Mpps | 54.1 | 54.3 | 54.1 | 54.4 | 39.98 |
| MUSQ2x2, `--txd 8192` | 60 Mpps | 69.0 | 69.3 | 68.8 | 69.2 | 59.98 |
| MUSQ2x2, `--txd 8192` | 75 Mpps | 79.8 | 80.1 | 79.5 | 80.1 | 74.98 |
| MUSQ2x2, `--txd 8192` | 78 Mpps | 80.8 | 81.0 | 80.5 | 81.1 | 77.53 |
| MUSQ2x2, `--txd 8192` | 100 Mpps | 88.8 | 89.0 | 88.4 | 88.8 | 74.20 |
| RSS2 | 40 Mpps | 75.4 | 76.5 | | | 39.99 |
| RSS2 | 60 Mpps | 95.4 | 96.0 | | | 60.01 |
| RSS2 | 70 Mpps | 95.6 | 95.6 | | | 66.00 |

The cores of a layout stay within 0.7 points of each other with `--txd 8192`. MUSQ2x2's busy
share goes on rising past its peak while it forwards less, on refused packets. RSS2 stays at
96 % from 60 Mpps on.

## Where the reorders come from

The same generator with one suspect removed at a time (`ctl_*` cases, one run per rate):

| DUT | Per-flow rate | Reorders |
|---|---|---|
| plain RSS, one queue per flow (`ctl_plain2q`) | 25, 30, 32 Mpps | 0 |
| steering pipeline, no mu_sq (`ctl_steer`) | 25, 30, 32 Mpps | 0 |
| one mu_sq ring, one flow, `--txd 2048` (`ctl_musq1x2`) | 25, 30, 35 Mpps | 0 |
| one mu_sq ring, one flow, `--txd 2048` (`ctl_musq1x2`) | 40 Mpps | 38 % |

Every run that reorders has TX refusals over the whole run, and every run without refusals
has no reorders. At 60 Mpps with `--txd 2048` the refusals all fall in one window, in the first
second or so of traffic, about 300 per lane on all 4 lanes (1,211 in all). They stop, the
reorders go on at 45 % until the end: one refusal leaves its lane a row out of step for good.
`ctl_plain` is the first attempt at the plain RSS control: both flows hashed to queue 0.

## Run

On danger51, from the repo root, with nothing else using the NICs:

```sh
H=docs/results/rss2-vs-musq2x2-2026-11-01/harness
$H/sweep.py --dry-run                                      # checks and commands, no traffic
$H/sweep.py                                                # RSS2 and MUSQ2x2 --txd 8192, 14 rates each
$H/sweep.py --rss-pkts-per-wqe 32 --cases rss2             # RSS2 with multi-packet WQEs
$H/sweep.py --cases musq2x2_t8k --rates 76,77,78 --reps 3  # more runs around a limit
$H/sweep.py --cases ri_2x2 --rates 50,52,54,56,58,60,62,66,70,74,78,82,86,90,94,100 --reps 3  # ring 1's cost to ring 0
$H/sweep.py --cases ri_2x2_db16,ri_2x2_db512 --rates 50,52,54,60,70 --reps 2   # the same, other doorbell batches
$H/ring_interaction.py                                     # per-ring rates from the lane-epoch logs
$H/sweep.py --report                                       # rebuild the workbook
```

`--cases` also takes `musq2x2` (`--txd 2048`), the controls and the lane-epoch cases. The sweep refuses to start on
stale binaries, a host whose setup was lost at a reboot, or a PF left with VFs or in switchdev mode, and
prints what to run. Finished points are skipped, so a stopped sweep can be restarted. A run whose DUT
fails in the DOCA pipeline install is tried twice more (its log kept as `raw/dut_<tag>.fail<time>.log`).

## Method

- DUT danger51, lcores 20, 22 (and 24, 26), main lcore 18, a fresh DUT per run, prom-dpdk at
  -O3, performance governor, numa_balancing 0, pause off. MUSQ2x2 at 1 packet per WQE with
  `mu_sq_comp_n=128 --db-wqes 128`; RSS2 with `--rx-burst 64 --tx-burst 64`, at 1 packet per
  WQE or, with `--rss-pkts-per-wqe 32`, multi-packet WQEs.
- Requester danger50, 8 lcores, paced, 7 s of traffic. RSS2: UDP, 128 B. MUSQ2x2: ESP from the
  NIC, 126 B on the wire, 2 source IPs, 4 lcores and one SA per IP.
- Pass: TX refused and RX lost each at most 0.01 %, offered at least 98 % of the target;
  MUSQ2x2 also no response out of order (the requester's ESP SN check).
- Rates and the percentages: the DUT's 1 s windows at full rate, first and last dropped.
  `refused_whole_run` includes the start of traffic. `cpu_per_core` lists the forwarding
  lcores in order, over the same windows.

## Limits of these numbers

- 7 s runs. One refusal ends the order for the rest of a run, so a longer run may meet a stall
  these did not.
- What stalls all 4 lanes in the first second is not known. That the larger ring absorbs it is
  measured; the slack (68 µs against 273 µs for a lane at 15 Mpps) is arithmetic.
- The requester checks what it receives. One lcore per flow receives the whole flow and its NIC
  drops part of it above about 27 Mpps per flow, after the wire: the check saw 72 % of the
  responses at 75 Mpps, all of them up to 55. It found the reorders of the failing runs under the
  same drops. Port counters agree across the link in every run (difference 0).
- RTT is not compared: the encrypted ESP responses cannot be matched.

## Files

| file | content |
|---|---|
| `../rss2-vs-musq2x2-128B-2026-11-01.xlsx` | the results: summary, charts, table per rate, every run |
| `runs.csv` | one row per run: rates, loss, CPU, order check, port counters of both hosts |
| `sweep.log` | one line per run, as printed |
| `raw/` | each run's DUT log, requester log and per-second stats CSV |
| `lane-epoch/` | per-lane ring and CQ positions every 100 µs for the `le_*` and `ri_*` runs, about 12 GB, not in git |
| `ring-interaction.csv` | per `ri_*` run: each ring's forwarded and refused rate, ring use, queue, doorbells, CPU, per-epoch coupling |
| `runs-ri_2x2-before-reboot.csv` | the 11 `ri_2x2` runs made while the NIC firmware held an error, replaced by reruns; logs in `raw/before-reboot/`, `lane-epoch/before-reboot/` |
| `harness/` | `sweep.py` (runner), `build_xlsx.py` (workbook), `ring_interaction.py` (per-ring rates from the lane-epoch logs) |
