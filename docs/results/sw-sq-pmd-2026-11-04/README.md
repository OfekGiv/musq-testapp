# Software-shared SQ in the mlx5 PMD (`--sw-sq`), first traffic tests, 2026-11-04

The TX analog of the shRing receive-ring bitmap, inside the prom-dpdk mlx5 PMD
(devarg `sw_sq_log_grp_size`): N Tx queues post into one plain hardware SQ, no
mu_sq in the NIC. Each queue claims slots (one atomic add per burst) or owns
every N-th slot (`sw_sq_stride=1`, mu_sq's placement), builds its WQEs there
with the mu_sq slot code, marks them done in a bitmap (one atomic OR per
word), and whichever queue takes a try-lock rings the SQ doorbell for the done
run at the ring's head and services the one CQ; each queue frees its own mbufs
from its own elts once the shared completion count passes its claims. Details:
README, "Software-shared SQ in the PMD"; finding 31 in
`docs/musq-investigation.md`; the PMD code in `/homes/ofekdg/prom-dpdk`
(`mlx5_tx.h` `mlx5_tx_sw_*`, `mlx5_tx.c`, `mlx5_trigger.c`, `mlx5_devx.c`).

## Setup

- Responder (DUT): danger51, ConnectX-9 `0000:17:00.1`, PMD
  `install-o2-nometa-ppw1` (1 packet per WQE, `-O2` debugoptimized; `p12` the
  32-packet `install-o2-nometa`), `--txd 8192 --rxd 4096 --rx-burst 64
  --tx-burst 64`, `scripts/run.sh` (build-nodoca-ppw1 for `--doca-mode none`,
  build-ppw1 for `esp_rr`). Host state as in the doc's table (hugepages,
  pause off, performance governor, numa_balancing 0).
- Requester: danger50, `scripts/run.sh --role requester`, UDP or ESP (sw
  encapsulation, one SPI and SN stream per lcore) 128 B frames unless noted,
  `--rxd 8192 --rx-burst 512 --tx-burst 512`. Matching runs: 4 lcores x 2 Mpps
  with `--work header` on the responder. Saturation: 8 lcores x 10 Mpps UDP
  (80 Mpps offered) or 8 x 7 Mpps ESP. Stream runs: one lcore, `--tx-file`
  of 4,000,000 chunks of 184 B (256 B frames), `--rx-record`,
  `scripts/stream_compare.py`.
- Harness: `harness/run_case.sh NAME "<responder args>" "<requester args>"`
  (starts the DUT, waits for its ready lines, runs the requester over ssh,
  stops the DUT, summarises with `summ.py`). Raw logs in `raw/` (`.resp.log`
  = responder, `.req.log` = requester); the numbers below are the busiest 1 s
  window of the responder's report and the requester's final report.

## Results

| run | placement | layout | traffic | forwarded | per core | loss / order |
|---|---|---|---|---|---|---|
| p2 | claim | RSS, 2 cores, 1 SQ | UDP 4x2 Mpps, matching | 8.0 Mpps | 376 cyc/pkt, 63 % busy | 0 TX drops; 32.1 M requests all matched, 0 lost; RTT p50 18 us, p99 34 |
| p3 | claim, shared free list (superseded) | RSS, 2 cores | UDP 80 Mpps | 33.5 Mpps | 141-144 cyc, 100 % | 0 TX drops, the cores the limit (RX missed 29 Mpps) |
| p4 | p3 + `mu_sq_comp_n=32` | RSS, 2 cores | UDP 80 | 34.6 Mpps | 137-139 cyc, 100 % | same |
| p6 | claim, lane-local free (final) | RSS, 2 cores | UDP 80 | **39.2 Mpps** (RX 47.8) | **99-101 cyc**, 100 % | the SQ the limit: 18 % TX drops = claims refused, ring full (8,064 in flight) |
| p8 | claim | RSS, 4 cores, 1 SQ | UDP 80 | 34.8 Mpps (RX 80) | 90 % busy | SQ the limit: 57 % refused; doorbell lock busy 36 %, completion lock busy 70 % |
| p13 | claim | RSS, 2 groups x 2 cores, 2 SQs | UDP 80 | 61.9 Mpps (RX 80) | 96 % busy | 23 % refused; the cores near their limit |
| p7 | claim | esp_rr, 2 cores (NIC round robin) | ESP 4x2 Mpps, matching | 8.0 Mpps | 345 cyc, 58 % | all matched, 0 lost; **ESP SN reorders 47 %**, max back 51-93; p50 16, p99 30 |
| p9 | **stride** | esp_rr, 2 cores | ESP 4x2 Mpps, matching | 8.0 Mpps | 340 cyc, 57 % | all matched, 0 lost; reorders 24 %, **max back 5** (four flows share the two queues, finding 9); p50 19, p99 24 |
| p10 | stride | esp_rr, 2 cores | ESP 8x7 = 56 Mpps | **40.8 Mpps** | **110 cyc**, 100 % | SQ the limit: 5 % refused |
| p11s | stride | esp_rr, 2 cores, 1 flow | ESP 256 B stream, 4 M chunks | 4.0 Mpps | | **IDENTICAL**: in order 4,000,000, reordered 0, nothing lost, byte-identical |
| p11c | claim | esp_rr, 2 cores, 1 flow | same | 4.0 Mpps | | DIFFERENT: reordered 1,970,158 of 4 M (49 %), extent mean 37, max 165 chunks; nothing lost or corrupted |
| p12 | claim, 32-packet slots | RSS, 2 cores | UDP 4x2 Mpps, matching | 8.0 Mpps | 330 cyc, | 0 TX drops; all matched, 0 lost; p50 11, p99 18 |
| p14 | app-level `--shared-txq` bitmap (one pool per queue) | RSS, 2 cores | UDP 4x2 Mpps, matching | 8.0 Mpps | 464 cyc, 78 % | 0 TX drops; all matched, 0 lost; p50 12 (t1 = the same run before the one-pool-per-queue fix: 44 M `rx_mbuf_allocation_errors`, 0.03 % lost) |

References at 128 B, 1 packet per WQE: plain RSS 79 cycles per packet per core
(finding 28/29); mu_sq 2 lanes 39-43 Mpps, the shared SQ's rate (findings 16,
18, 25), a lane about 20 cycles above an RSS core; the software distributor's
master 34 Mpps (finding 20).

## What it shows

1. **It works.** Both placements forward with nothing lost, every CQE naming
   the slot expected, with 1-packet and with 32-packet slots, with RSS and
   with the NIC's round robin, with one and with two shared SQs.
2. **The wall is the SQ's, as for mu_sq.** Two cores on one software-shared
   SQ saturate at 39.2 Mpps (claim) and 40.8 Mpps (stride), the same
   single-SQ rate the mu_sq lanes hit; four cores on one SQ do not go beyond
   it (34.8 Mpps, more lock contention). Two SQs (2 x 2) forward 61.9 Mpps
   with the cores at 96 %.
3. **Per-core cost** at the wall: 99-101 cycles per packet (claim), 110
   (stride), against 79 for an RSS core and about 99 for a mu_sq lane. The
   first design, which freed every slot's mbufs on the completing core from a
   shared per-slot list, cost 141-144 cycles and left the cores the limit at
   33.5 Mpps; keeping the mbufs lane-local (only the completed slot count
   crosses cores, each queue frees its own elts) removed 40 cycles per
   packet and moved the limit to the SQ.
4. **Order.** With fixed-stride placement a single flow round-robinned over
   the two cores comes back in exact order (the 4 M-chunk stream identical),
   as under mu_sq with 1-packet slots. With claims in burst order the same
   flow is reordered within about a burst (49 % of chunks, extent up to 165).
   With four flows sharing the two queues the stride placement still shows
   small reorders (max 5 back), the effect finding 9 saw for mu_sq.
5. **Latency** at 8 Mpps is 11-19 us p50, like the other layouts.

The strict (loss-free) ceilings against synthetic work, with the `-O3` builds
and the MUSQ2x2, 2x4 and 2x8 layouts and method, were measured the same day:
findings 32 and 33 and the last section of
[../musq2x2-work-2026-11-02/README.md](../musq2x2-work-2026-11-02/README.md)
(cases `swsq2x2[s]`, `swsq2x4[s]`, `swsq2x8[s]`, workbook
`../musq2x2-vs-rss2-work-128B-2026-11-02.xlsx`), which also found the
mempool rule (a group's pool must stay small). Still not measured: other
frame sizes and latency at low rates.
