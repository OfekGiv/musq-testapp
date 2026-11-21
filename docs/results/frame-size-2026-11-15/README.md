# Max lossless throughput against the frame size: RSS2, MUSQ2x2, SWSQ2x2 stride (2026-11-15)

Question: how does the frame size change the highest lossless rate of RSS2, MUSQ2x2 and SWSQ2x2 (stride placement)?
The request followed `docs/test-request-template.md`; the agreed deviations are listed at the end. Finding 44 in
`docs/musq-investigation.md`; workbook `../frame-size-2026-11-15.xlsx`; charts `plot.png` (the maxima) and
`plot-detail.png` (Gbit/s, busiest core CPU, cycles per packet).

![max lossless throughput against the frame size](plot.png)

## Setup

- **Frame size** is counted at the application, FCS included: every case carries the same inner packet.
  - RSS2 gets it as plain UDP.
  - MUSQ2x2 and SWSQ2x2 get it inside ESP, one SA per source, encrypted by the requester's NIC: 34 B more on the
    wire (98, 162, 226, 290, 418, 546, 1058, 1518 B). The DUT's NIC decrypts and strips the ESP (`--esp-decap nic`)
    before the app.
  - Sizes: 64, 128, 192, 256, 384, 512, 1024, 1484 B. 1484 is the largest whose ESP form fits the requester's 1518 B
    maximum.
- **DUT** (danger51): -O3 build, 1 packet per WQE, main lcore 18, no NF, `--work header` (with a 0 µs service time,
  so the responder only marks the responses for the requester's matching). The case options are those of findings
  40-43:

| Case | Cores | DUT options |
|---|---|---|
| RSS2 | 20,22 | `--doca-mode none --musq-group 0 --txd 4096 --rxd 1024 --rx-burst 64 --tx-burst 64` |
| MUSQ2x2 | 20,22 (group 0), 24,26 (group 1) | `--doca-mode esp_rr --musq-groups 2 --group-hash src --txd 8192 --rxd 4096 --devargs mu_sq_comp_n=128 --db-wqes 128 --esp-decap nic` |
| SWSQ2x2 | the same | the same with `--sw-sq 2 --sw-sq-stride`, without `--db-wqes` |

- **Traffic** (danger50, `harness/frames.py`):
  - 2 flows: 1.1.1.1 (group 0, RSS2 core 0) and 1.1.1.7 (group 1, RSS2 core 1), as picked for lb-flows' f2.
  - sport 1025 → 2.2.2.2:12345, 8 requester lcores (4 per source), 1 s warm-up and 7 s.
  - The requester got `--txd 4096` and MPRQ at every size (finding 29: without them its TX stops at 53-55 Mpps at
    256 B).
- **Placement** held in every passing run: RSS2 cores 0.500/0.500; groups 0.500/0.500 with every lane at half its
  group.
- **Pass:** within the steady 1 s windows (offered ≥ 98 % of the top; first and last dropped), nothing refused at
  TX and nothing lost at RX, and the offered load ≥ 98 % of the target (else GEN).
  - RX loss = `rx_missed` (the RX queue was full) **plus the NIC's receive-buffer discards**
    (`rx_prio0_buf_discard_packets`, the DUT CSV's `nic_discards`). The discards were added after the first 4 runs;
    see "Deviations".
- **Search** per (case, frame), the frames in increasing order and the three cases in turn at each:
  - From a start rate, a ladder by 4 × the resolution (0.5 Mpps at ≥ 20, 0.25 at ≥ 8): up until a fail, or down
    until a pass. Then a bisection to the resolution.
  - The maximum is confirmed by 3 passing runs.
  - A failed run (other than a generator-only one) is rerun once. If the rerun passes, the rate passes and the
    failure is listed as isolated.
  - "≥": the first failing rate failed only on GEN, so the maximum is the generator's, a lower bound for the DUT.
- **Runs:** 293 (plus a 6-run smoke at 3 Mpps, 64 B and 1484 B), 20:03-21:29. One gated firmware reset at 21:19,
  taken by the SQN guard at 0x7b01. Both hosts were left idle.

## Result

Max lossless throughput, Mpps (× = against RSS2), and Gbit/s of application bytes at that rate:

| Frame at the app (B) | RSS2 | MUSQ2x2 | SWSQ2x2 stride | Gbit/s (RSS2 / 2x2) | What stops each |
|---|---|---|---|---|---|
| 64 | **65** | **65** (1.00) | **65** (1.00) | 33 / 33 | RSS2: NIC RX discards, cores 99 %; 2x2: TX refusals |
| 128 | **64** | **67** (1.05) | **67.5** (1.05) | 66 / 69 | RSS2: NIC RX discards, cores 99 %; 2x2: TX refusals |
| 192 | **60** | **56** (0.93) | **57** (0.95) | 92 / 86-88 | the same |
| 256 | **≥ 52.6** (target 53.5) | **51.5** (≤ 0.98) | **52.5** (≤ 1.00) | 108 / 105-107 | RSS2: the generator; 2x2: TX refusals |
| 384 | **45.5** | **41.5** (0.91) | **41.5** (0.91) | 140 / 128 | RSS2: NIC RX discards, cores 92 %; 2x2: TX refusals |
| 512 | **38.5** | **35.5** (0.92) | **35.5** (0.92) | 158 / 145 | the same, RSS2 cores 85 % |
| 1024 | **22.5** | **22.5** (1.00) | **22.5** (1.00) | 184 / 184 | the same, cores 47-58 % |
| 1484 | **16.5** | **17** (1.03) | **17** (1.03) | 196 / 202 | the same, cores 41-44 % |

![Gbit/s, busiest core CPU and cycles per packet at the maximum](plot-detail.png)

- **Three regimes:**
  - **64-128 B: within 5 % of each other** (64-67.5 Mpps). RSS2's two cores are at 99 %. The 2x2 cases stop on TX
    refusals with their cores at 81-92 %.
  - **192-512 B: RSS2 leads by 5-10 %** (3-4 Mpps) at 192, 384 and 512 B. At 256 B all three are within 1 Mpps of
    the generator's ceiling. From 384 B MUSQ2x2 and SWSQ2x2 have identical maxima. The
    shared rings' TX limit falls faster with the frame size than RSS2's RX limit. Per ring: 28 Mpps at 192 B, 20.75 at
    384, 17.75 at 512 (43 → 73 Gbit/s). Per RSS2 RX queue: 30, 22.75 and 19.25 Mpps.
  - **1024-1484 B: all three equal within half a step** (16.5-17 Mpps, 184-202 Gbit/s), whatever the design and with
    the cores at 41-58 %. That is 23-25 GB/s of payload each way, close to the ~27.5 GB/s a Gen4 x16 link carries
    (`docs/throughput.md`). It matches stock testpmd on this port at 1022 and 1518 B: 23 and 16.4 Mpps (finding 16).
    The port (400 Gb/s) is far from full: 209 Gbit/s on the wire for the ESP cases at 1484 B.
- **RSS2 loses at the NIC, not in its queues, at every size.** Every RSS2 failure was receive-buffer discards with
  `rx_missed` = 0, even at 64-192 B with the cores at 98-99 %. Without counting the discards, RSS2 at 64 B "passed"
  67.5-71.5 Mpps while forwarding only 66.
- **The 2x2 cases stop on TX refusals at every size,** with RX clean. At 64 and 128 B both 2x2 cases are well short
  of the 74-75.5 Mpps of findings 24, 30 and 35. Those runs had no NIC decap, `fixed:0` work, `--rxd 1024` and a
  requester without MPRQ or `--txd 4096`. Which of these costs the 10 % was not isolated.
- **Stride vs mu_sq:** stride is 0.5-1 Mpps ahead at 128-256 B (one search step) and equal from 384 B. Its busiest
  lane spends 7-14 cycles a packet more (130.7 against 117.6 at 128 B), and its cores are busier at the same rate.
  Neither is CPU-bound here.
- **The generator** limited only RSS2 at 256 B: plain UDP 256 B tops out at 52.6-52.7 Mpps offered, even with
  `--txd 4096` and MPRQ (finding 29: 55.0). RSS2's cores were at 94 % there, so it would carry a little more.
- **CPU and cycles at the maximum:**
  - The busiest core's busy cycles per packet rise with the frame size: RSS2 73 → 127, MUSQ2x2 118 → 231, SWSQ2x2
    131 → 245.
  - This is not a per-byte cost (the app never touches the payload). The RX bursts shrink as the packet rate falls:
    RSS2 56 → 16 packets, the 2x2 lanes 21-26 → 10. The per-burst overhead is then spread over fewer packets
    (finding 8).
  - Busy % falls with the size for all three: RSS2 99 → 44 %, MUSQ2x2 81 → 41 %, SWSQ2x2 90 → 44 %.
- **Order:** the requester counted 0 reorders in every run at every maximum, for all three cases.
  - At 128 B the 2x2 cases' maximum runs still refused packets in the start-up window, outside the steady windows:
    24-27 K (MUSQ2x2) and 8.6-9.6 K (SWSQ2x2). They also stranded 11-50 at the end. One MUSQ2x2 run at 64 B did the
    same (3.7 K refused, 32 stranded).
  - The requester's own RX dropped responses in many runs ("Req lost", recorded only). It cannot absorb more than
    about 31 M responses a second from 2 flows.

## Deviations (all agreed before or during the run)

1. **Frame sizes** were chosen by Claude: denser below 512 B, with 1484 B at the top (the requester's 1518 B limit
   minus ESP's 34).
2. **Flows and ports:** the template's "one 5-tuple per source" and "sport 1025-1040 cycled" contradict each other.
   The run used a fixed sport 1025, as in findings 40 and 42.
3. **`--work header` with 0 µs** instead of `fixed:0`, so the requester can match responses and check order. The
   header is in the first cache line, which the swap already touches.
4. **Requester `--txd 4096` and MPRQ at every size.**
5. **The search ran case by case** (not all cases at one rate). The one-rerun rule for isolated failures is part of
   the search.
6. **Verdict fix during the run (agreed after the stop at 20:06):** the steady windows' NIC receive-buffer discards
   count as RX loss. The first 4 runs (RSS2 64 B at 65.5-71.5) were re-judged from their raw CSVs
   (`harness/rejudge.py`; the earlier verdicts are in `runs-before-rejudge.csv`). 65.5 stayed a pass, and
   67.5/69.5/71.5 became RX fails. Nothing else changed.

## Caveat for earlier campaigns

The harnesses of findings 36-43 judged RX by `rx_missed` alone. A read-only re-check of their raw CSVs (2026-11-15)
found NIC discards in the steady windows of a few passing runs, all on real traffic and all in the 2x cases. None
were found in the synthetic tests.

| Campaign | Cases | Passing runs with discards | Rates (Mpps) | Most discards in a run |
|---|---|---|---|---|
| lb-flows-2026-11-14 | trace MUSQ2x2, MUSQ2x4 | 2 of 21, 1 of 13 | 48-52 | 3 K |
| lb-flows-2026-11-14 | trace SWSQ2x2, SWSQ2x4 | 5 of 23, 4 of 13 | 40-52 | 25 K |
| nat-fill-2026-11-15 | trace MUSQ2x2, SWSQ2x2 | 2 of 15, 1 of 14 | 40-48 | 5.7 K |
| trace2sa-nat-2026-11-14 | MUSQ2x4, SWSQ2x4 | 1 of 24, 6 of 23 | 40-52 | 20 K |

Under this campaign's rule those runs fail. The trace maxima of findings 41-43 may therefore be a step too high. They
have not been re-judged.

## Files

- `harness/frames.py`: `preflight | dry | smoke | main [--fw-reset] [--frames ...]`. It imports the trace-nat
  campaign's helpers (`../trace-nat-2026-11-07/harness/campaign.py`).
- `harness/build_xlsx.py`: the workbook, `plot.png` and `plot-detail.png`, from `points.csv`, `runs.csv` and `raw/`.
- `harness/rejudge.py`: the re-judging of the first runs after the verdict fix.
- `points.csv`: one row per (case, frame): max, generator-bound, first failing rate and its limit, forwarded, Gbit/s,
  CPU, the tags of the confirming runs.
- `runs.csv`: every run (293 main + 6 smoke), with the steady and whole-run counters, per-core RX and CPU, NIC
  counters and the requester's rows.
- `raw/`: the DUT log and CSV and the requester log of each run (62 MB).
- `frames.log`, `smoke.out`, `main.out`, `dry-run.out`, `fw-resets.log`.
