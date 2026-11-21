# Stressing the SW-SQ lock (2026-11-16)

Question: how does contention on the software-shared SQ's lock affect (1) throughput and CPU, (2) missed doorbells,
seen as packets stranded at the end of a run, and (3) the latency tail? Plan:
`/csl/ofek.givony/.claude/plans/can-we-think-of-curious-gem.md`. The request followed `docs/test-request-template.md`
and the user's "go"; harness only, no PMD or app change. Finding 45 in `docs/musq-investigation.md`; workbook
`../swsq-lock-2026-11-16.xlsx`; charts `plot.png` and `plot-detail.png`.

![lock busy vs contenders per lock](plot.png)

## The lock

Each shared SQ has one try-lock word, `sq->lock` (prom-dpdk, uncommitted tree). Every send pass of every queue tries
it twice:
- **Completion poll** at the top of the pass (`mlx5_tx.c:324-383`): at most 16 CQEs, then publishes `comp_head`.
- **Doorbell** at the end of publish (`mlx5_tx.h:917-974`): walks up to 16 bitmap words and rings the MMIO doorbell
  while holding the lock.

Both use test-and-test-and-set. A loser never spins or retries: it counts `sw_comp_busy` / `sw_db_busy` and leaves.
Nothing re-scans on unlock. So a doorbell skipped while the lock is held waits for the next publish by any queue of
the group, and when traffic stops there is no next publish: the packets are **stranded**, posted but never sent.

## Setup

- **DUT** (danger51): 8 worker lcores (14,16,20,22,24,26,28,30), main 18, -O3, 1 packet per WQE, esp_rr, NIC
  decap, `--work header` (0 µs), 128 B at the application (162 B ESP on the wire), `--rxd 2048`, `--txd` = 4096
  slots per lane, `mu_sq_comp_n=128`.
  - Layouts: 4x2, 2x4 and 1x8 give 2, 4 and 8 contenders per lock on the same 8 cores.
  - `s` = stride placement (`--sw-sq-stride`), `c` = claims placement.
  - mu_sq at the same layout is the lock-free control (`--db-wqes 128`, or 0 in L5).
  - Bursts are 32 unless named (`imm8`, `imm64`). `acc` = `--tx-mode accumulate` (the default), `imm` = immediate.
- **Traffic** (danger50, `harness/lockstress.py`): one SA per group, from 8 requester lcores, sport 1025 →
  2.2.2.2:12345.
  - Sources from the DUT's hash probe with `--group-hash src`: 1.1.1.3 / .7 / .1 / .2 for G=4, .1 / .2 for G=2, .1
    for G=1.
  - Placement was exact in every run: groups at 1/G, lanes at 1/N of their group.
- **Verdict:** in the steady windows, nothing refused at TX, nothing lost at RX (`rx_missed` and NIC buffer
  discards), and offered ≥ 98 % of the target (else GEN).
  - Strict search: resolution 0.5 Mpps, ladder 4 ×, bisection, the maximum confirmed by 3 passing runs, one rerun of
    an isolated failure.
  - **Clean run:** no TX refusal and no RX loss over the whole run. `stranded` = packets the app handed to
    `tx_burst` minus the NIC's `tx_phy_packets`, at the end.
- **Lock measures**, from the PMD's per-queue counters over the steady windows:
  - `db_busy_frac` = doorbell attempts that found the lock held / all doorbell attempts (rings + busy + silent wins
    with nothing to announce).
  - `comp_busy_frac` likewise for completion polls.
  - Attempts per lock per second, and lock attempts per forwarded packet.
- **Runs:** 306 (8 smoke, 134 L1, 47 L2, 19 L3, 80 L4, 18 L5), 00:09-01:26. No firmware reset; both hosts left
  idle.

## Results

### Contention is set by attempts per lock, and the attempts are set by the tx-mode

![detail](plot-detail.png)

- **One curve for every layout:** the doorbell busy fraction depends only on doorbell attempts per lock per second.
  - About 0.1 at 0.25 M/s, 0.45 at 1-1.5 M/s, 0.8-0.85 at 5-8.5 M/s (top left of `plot-detail.png`).
  - Completion polls follow the same curve.
- **Contenders matter because they add attempts per lock.** In tx-mode accumulate, doorbell busy at 32 Mpps (L1):

| Contenders per lock | 2 (4x2) | 4 (2x4) | 8 (1x8) | 8, claims |
|---|---|---|---|---|
| doorbell busy | 0.040 | 0.178 | 0.404 | 0.364 |
| completion busy | 0.064 | 0.187 | 0.375 | 0.369 |
| doorbell attempts per lock | 0.26 M/s | 0.52 M/s | 1.04 M/s | — |

- **The tx-mode sets the attempts per packet:**
  - In accumulate mode a lane calls `tx_burst` once per 32 packets or every 100 µs: 0.06-0.08 lock attempts per
    packet.
  - In immediate mode every RX burst becomes a `tx_burst` pass with 2 lock attempts. At low load the RX bursts hold 1
    packet, so that is 2.0 attempts per packet at 4-8 Mpps, 1.06 at 16, 0.69 at 24.
  - swsq1x8s in immediate mode therefore sits at 0.63-0.85 doorbell busy at every rate from 4 Mpps up (L2).
- **Completion granularity barely matters:** `comp_n` 16 / 128 / 1024 give 0.854 / 0.847 / 0.845 doorbell busy and
  79-81 % CPU at 16 Mpps (L3).

### Throughput: the lock never set the maximum

| Case (8 cores) | Max lossless, Mpps | Limit | Doorbell / completion busy at the max | Cores |
|---|---|---|---|---|
| swsq4x2s acc | ≥ 50.5 | the generator | 0.10 / 0.12 | 50 % |
| musq4x2 acc | ≥ 49.5 | the generator | — | 43 % |
| swsq2x4s acc | 74.5 | TX | 0.45 / 0.50 | 62 % |
| musq2x4 acc | 73 | TX | — | 50 % |
| swsq1x8s acc | 41.5 | TX | 0.50 / 0.49 | 56 % |
| swsq1x8c acc (claims) | 41 | TX | 0.47 / 0.49 | 55 % |
| musq1x8 acc | 34 | TX | — | 50 % |
| swsq1x8s imm, bursts of 8 | 41.5 | TX | 0.83 / 0.86 | 81 % |
| swsq1x8s imm, bursts of 64 | 41.5 | TX | 0.81 / 0.82 | 76 % |
| musq1x8 imm, bursts of 8 | 34 | TX | — | 53 % |
| swsq1x8s imm64, `comp_n` 16 / 1024 | 41 / 41.5 | TX | 0.82 / 0.80 | 73 / 76 % |

- **Every 2x4 and 1x8 maximum is the ring's TX** (refusals), whatever the lock does. Even with 83 % of doorbell
  attempts failing, swsq1x8s gets 41.5 Mpps, as with 50 % failing.
  - SW-SQ matches mu_sq at 2x4 (74.5 / 73). With 8 lanes on one ring it beats mu_sq, 41.5 against 34 (1.22 ×, as at
    2x8 in finding 33).
  - The 4x2 cases are limited by the generator, not the DUT: with 4 SAs the requester's NIC stops at about 50 Mpps,
    and its non-receiving lcores' TX rings refuse.
- **What the lock costs is CPU.**
  - **In accumulate mode** the busiest SW-SQ lane spends 10-57 busy cycles per packet more than mu_sq at the same
    layout and rate (L1). There is no trend with the number of contenders: +10 / +44 / +13 at 8 Mpps, +51 / +57 / +22
    at 32 for 4x2 / 2x4 / 1x8.
  - **In immediate mode** it costs hundreds, against mu_sq in immediate mode:

| Rate | swsq1x8s imm: busiest lane | musq1x8 imm | Extra cycles per packet |
|---|---|---|---|
| 4 Mpps | 1,213 cycles, 25 % | 646, 13 % | +567 |
| 8 Mpps | 1,542 cycles, 64 % | 628, 26 % | +914 |
| 16 Mpps | 963 cycles, 80 % | 542, 45 % | +421 |
| 24 Mpps | 664 cycles, 83 % | 414, 52 % | +250 |

  - This is the cost of failing on a contended lock line about twice per packet, plus the bitmap and `head` lines
    bouncing between 8 cores. Immediate mode costs mu_sq only 9-17 % more cycles per packet than accumulate.

### Missed doorbells: frequent in immediate mode, never in accumulate mode with stride

L4: 20 runs each of 1 s + 3 s, a fresh DUT every run, at 70 % of the case's maximum. Every run was clean.

| Case | Rate | Clean runs that stranded | P (95 % Wilson) | Packets stranded | Doorbell busy | Lock attempts / pkt |
|---|---|---|---|---|---|---|
| swsq1x8s imm, bursts of 8 | 29 | 10 of 20 | 0.50 (0.30-0.70) | 1, 7, 8, 8, 9, 10, 12, 12, 12, 14 | 0.83 | 0.54 |
| swsq1x8c imm, bursts of 8 (claims) | 29 | 9 of 20 | 0.45 (0.26-0.66) | 1, 1, 1, 2, 2, 2, 4, 7, 10 | 0.83 | 0.50 |
| swsq1x8s acc | 29 | 0 of 20 | 0 (0-0.16) | — | 0.36 | 0.07 |
| swsq4x2s acc | 35 | 0 of 20 | 0 (0-0.16) | — | 0.04 | 0.06 |

- **Over the whole campaign**, 26 of 73 clean SW-SQ runs in immediate mode stranded packets (17 of 53 with stride).
  In accumulate mode: 0 of 71 stride runs, and 2 of 11 claims runs at 1x8 (3 and 7 packets, L1). mu_sq: 0 of 40.
- **The stranded packets stay in the ring** until the next packet reaches that group. With traffic that stops, or
  goes quiet for a long time, they never leave. The cause is the try-lock that never retries; the placement doesn't
  matter.
- **How many strand:**
  - Stride strands more per event (7-14) than claims (1-10).
  - In stride, a skipped doorbell holds back every lane's later slots. In claims only the claim that published while
    the lock was held is affected.
- **Finding 35's figure** (3-5 % of clean runs at 4 and 8 queues per SQ) was accumulate mode at the plateau. Immediate
  mode multiplies the lock attempts per packet by about 8 and raises the probability to about one run in two.

### Latency: no tail from the lock at 0.5-8 Mpps

L5: immediate mode, 2 runs per rate; all runs clean, matched 100 %.

| Case | 0.5 Mpps p50 / p99.9 / max (µs) | 2 Mpps | 8 Mpps | Doorbell busy at 8 Mpps |
|---|---|---|---|---|
| swsq1x8s | 5 / 8-9 / 9-10 | 6 / 8 / 12-18 | 8 / 10-11 / 19 | 0.83 |
| swsq4x2s | 5 / 6-22 / 22-23 | 5 / 8-9 / 22 | 6 / 8 / 24-25 | 0.23-0.27 |
| musq1x8 (`--db-wqes 0`) | 5 / 6 / 9-18 | 6 / 7 / 8-9 | 7 / 10 / 19 | — |

- **SW-SQ 1x8 tracks mu_sq 1x8 within 1 µs** at p50 and p99.9 and has the same maximum, although 83 % of its doorbell
  attempts fail at 8 Mpps.
  - A doorbell skipped during traffic is repaired by the next publish of any of the 8 lanes, which comes within
    about a microsecond at these rates. The requester's 1 µs resolution doesn't see it.
  - Only the end of traffic leaves packets behind (L4). Two of the 8 Mpps L5 runs stranded 1 and 3 packets at the
    end too.
- **swsq4x2s has a 21-25 µs maximum in every run** (and p99 21 µs in one 0.5 Mpps run), although its lock is the
  least busy.
  - That points away from the lock: 4 SAs at the requester, or stride's two-lane groups waiting for the slower lane at
    low rates (each lane at 62.5 kpps).
  - It was not examined; mu_sq 4x2 was not part of L5.

## Conclusion

- **The lock is a CPU and correctness problem, not a throughput one.**
  - Contention follows the attempts per lock: lanes per lock × passes per lane.
  - Immediate mode (one `tx_burst` per RX burst) drives 8 lanes on one lock to about 85 % failed attempts. That costs
    each lane several hundred cycles a packet, 2-2.5 × mu_sq's CPU at the same load.
  - The ring's TX still sets the maximum, at 41.5 Mpps for 1x8, above mu_sq's 34.
- **Correctness depends on the tx-mode.** Since nothing retries, a third of all immediate-mode runs end with 1-14
  packets stuck in the ring (half of L4's repeats at 1x8 with bursts of 8). None of 71 accumulate-mode stride runs
  did.
- **A fix would have to close the window.** For example, the unlocking holder re-checks the bitmap head (or a
  "doorbell wanted" flag set by losers) after releasing the lock. That is a PMD change, not made here.

## Files

- `harness/lockstress.py`:
  - modes `preflight | dry | pick | smoke | L1-L5 | all [--fw-reset]`;
  - built from frame-size-2026-11-15's `frames.py` and the trace-nat `C` helpers.
- `harness/build_xlsx.py`: the workbook and both PNGs, from `runs.csv`, `points.csv` and `raw/`.
- `runs.csv`: every run, with its lock counters and RTT.
- `points.csv`: the strict maxima.
- `state.json`: the picked sources.
- `raw/`: the DUT log and CSV and the requester log of each run.
- `lockstress.log`, `all.out`, `dry-run.out`.
