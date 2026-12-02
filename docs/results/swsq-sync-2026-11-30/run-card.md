# Test request and run card: what sw-sq's synchronisation costs (2026-11-30)

Shown to the user before any host was touched; the run starts on their "go". The approved plan is
`/csl/ofek.givony/.claude/plans/i-find-it-very-velvet-leaf-of-4789058a-8e68-4996-a8c0-f058b043eb91.md`.

## The request in the template (A-H)

**A. Purpose and control**
- Question: what does the software-shared SQ's synchronisation cost a core per send pass and per packet, which
  cache lines carry it, how does it grow with the number of sharing cores and shrink with the burst size, and what
  is it in Mpps where the cores limit?
- Decision it informs: how the comparison with mu_sq is worded (findings, README, later the paper's "why hardware").
- Mode: full run. Confirm before run: yes.
- Time budget: about 1.7 h (372 runs at 14 s, block C, the host restore); no run starts after start + 2 h.
- Stop and ask if: the smoke fails, a harness bug would change results, a host problem, anything outside this card.
- Allowed changes: harness only. Nothing in `src/` or in a PMD tree changes; nothing is rebuilt.
- Firmware reset: gated (default). The hosts booted at 18:13, so none is expected (about 0x3400 SQ numbers needed).
- Host restore: yes, needed. Both hosts were rebooted today (danger51 18:13, danger50 18:18): hugepages, mounts,
  pause off and the machine-check poll by `scripts/setup_hugepages_pause.sh danger51 danger50`; then
  `kernel.numa_balancing=0`, swappiness 0, RT throttling off, the performance governor on the even CPUs of both
  hosts, and danger51's device IRQs onto the odd CPUs (the host-state table of `docs/musq-investigation.md`).

**B. Cases** (DUT danger51; `MUSQ_BUILD=o3el`, 1 packet a WQE, accumulate mode, `--rxd 1024`, main lcore 18)

| Block | id | design | layout | lcores | options |
|---|---|---|---|---|---|
| K | K_sw | sw-sq, **claims** | one SQ of 8 queues, k = 1, 2, 4, 8 of them fed | 14,16,20-30 | `--doca-mode none --sw-sq 8 --steer-src 1.1.1.1,...,1.1.1.8 --txd 32768 --devargs mu_sq_comp_n=128 --rx-burst b --tx-burst b --work header` |
| K | K_plain | plain SQs | 8 queues, the same k fed | 14,16,20-30 | `--doca-mode none --musq-group 0 --steer-src (the same) --txd 4096 --rx-burst b --tx-burst b --work header` |
| N | N_stride | sw-sq, stride | 1 x N, N = 2, 4, 8 | 20,22 / 20-26 / 14,16,20-30 | `--doca-mode esp_rr --musq-groups 1 --sw-sq N --sw-sq-stride --txd 4096xN --devargs mu_sq_comp_n=128 --esp-decap nic --rx-burst b --tx-burst b --work header` |
| N | N_claims | sw-sq, claims | 1 x N | the same | the same without `--sw-sq-stride` |
| N | N_musq | mu_sq | 1 x N | the same | the same without `--sw-sq`; **no `--db-wqes`** |
| N | N_musqdb | mu_sq | 1 x N | the same | N_musq with `--db-wqes 128`; b = 32 only |
| N | N_striderec, N_musqrec | sw-sq stride, mu_sq | 1 x 4 | 20-26 | N_stride / N_musq with `--elastic --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300 --sn-source mac --elastic-start 4`; b = 32 only |
| T | T_musq, T_stride, T_musqdb | mu_sq, sw-sq stride, mu_sq `--db-wqes 128` | 2 x 2 and 2 x 4 | 20-26 / 14,16,20-30 | the configuration of record (finding 65's lines): `--musq-groups 2 --doca-mode esp_rr --group-hash src --txd 4096xN --devargs mu_sq_comp_n=128 --hash-probe 1.1.1.1+16:2.2.2.2 --buckets 64 --elastic --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300 --esp-decap nic --sn-source mac --elastic-start N,N` |

- b (RX and TX burst) = 8, 16, 32, 64 in K and N; 32 (the default) in T.
- Work: `header` (0 us) in K and N. T: NAT (`--nf nat --nf-pop-file heavy1-nat-2026-11-13/nat-table.dst --work
  header`) and a spin (`--work fixed:100`).
- Fairness: equal cores.

**C. Traffic** (requester danger50)
- K: plain UDP, 128 B, one 5-tuple per source (sport 1025 -> 12345, 2.2.2.2); k requester lcores (2, 4, ...), lcore i
  sends from 1.1.1.(1+i), which the DUT steers to queue i.
- N: the same packet inside ESP by the requester's NIC (`--esp-encap hw`, 162 B on the wire), 8 lcores on one SA
  (`--src-ips 1.1.1.1 --rx-steer rss`); the DUT NIC deals the SNs round robin and strips ESP.
- T: two SAs from 1.1.1.1 and 1.1.1.7 (groups 0 / 1 by the source hash), 8 lcores, otherwise as N.
- Run length: warm-up 1 s, 7 s. Expected placement: K: exactly k cores receive; N: every core 1/N; T: 50 / 50.

**D. Load schedule**
- K, N: fixed rates, 3 Mpps per active core (every k and N) and 8 Mpps per active core (k, N <= 4); 2 runs a point,
  all cases at one repetition, then the second.
- T: strict search from the known maximum (resolution 0.5 at >= 40 Mpps, 0.25 at >= 20, ladder 4 x, 3 of 3).

**E. Verdict**
- K, N (validity of a fixed-rate run): TX refused, RX missed or NIC discards (> 2) in the steady 1 s windows, GEN
  (offered < 98 %). An invalid run is repeated once and both are reported.
- T: the same plus late drops (> 2), as agreed for finding 62. Order: measured, not a gate.

**F. Recorded:** the defaults, the SW-SQ counters, and per run on the active lane CPUs (perf stat, 4 s inside the
steady part, counting only): HITM loads, RFO HITMs, data-read HITMs, locked loads, memory-ordering machine clears,
instructions, cycles. Cycles a packet as the packet-weighted figure of the active cores, the busiest core's and the
old mean of cores. RTT percentiles.

**G. Display:** workbook `docs/results/swsq-sync-2026-11-30.xlsx` (Summary, K, N, T, counters, cache lines, Runs);
line charts cycles/pkt against active sharers (series: burst) and against 1/burst (series: design), a stacked bar of
the cost split, bars of block T's maxima; unique marker per line; `plot.png`, `plot-detail.png`; chat summary: one
table and 3-5 bullets. Compared against findings 32, 33, 35, 43, 45, 65.

**H. Write-up:** `docs/results/swsq-sync-2026-11-30/` (README, raw/, harness/), finding 66, one qualifying line on
findings 32, 33, 39, 40, 44, 45, 61, 62, 65 and in the README's `--sw-sq` paragraph, memory. No commit.

## Run card

1. **Cases.** All 28 command-line shapes, DUT and requester, are in `dry.txt` (`harness/sync.py dry`): 56 of 56
   `--dry-run` rc 0. Within a shape only `--rx-burst/--tx-burst`, the requester's lcore count and `--rps` vary.
   K carries plain UDP at 128 B; N and T carry ESP at 162 B on the wire, 128 B at the application.
2. **Schedule** (`harness/sync.py plan`), in this order:

   | Step | Runs | What |
   |---|---|---|
   | host restore | - | the rows of A |
   | smoke | 15 | one run per shape family at 3 Mpps a core (T shapes at 20-26 Mpps), stops at the first failure |
   | C | - | `linecost` on the lane CPUs, about 90 s, no NIC |
   | Z | 5 | each design up without traffic, perf stat |
   | K | 112 | 56 points x 2: sw-sq claims and plain, k 1/2/4/8, b 8/16/32/64, 3 and 8 Mpps a core (k = 8 at 3 only) |
   | N | 138 | 69 points x 2: stride, claims, mu_sq at N 2/4/8 and the same b and rates; mu_sq `--db-wqes 128` and the two bridge cases at b 32 |
   | P | 12 | perf c2c and perf record, 3 s each, at 6 points (K sw and plain k 8; N stride, claims, mu_sq 1x8; N stride 1x4 at 8 Mpps a core) |
   | T | ~90 | 10 strict searches: 2x2 NAT (mu_sq 58, stride 52, mu_sq db128), 2x2 spin (22.5, 21.25), 2x4 spin (44.5, 41, db128), 2x4 NAT (72, 72: expected ring-limited, the "equal" case) |

   About 372 runs, 1.4 h at 14 s a run; with the restore and block C about 1.7 h.
3. **Verdict.** As E. Recorded only: order, RTT, whole-run losses, stranded packets.
4. **Checks first.**
   - Preflight (run 19:12, read only): builds current, sources equal on both hosts, firmware healthy, nothing
     running on either host, no VF, michlpd runs nothing, perf takes the event list, 11 GB free. It fails only on
     the host state the reboot removed (the restore of A).
   - Smoke pass conditions: lossless over the whole run; in K exactly k cores receive, in N and T every core;
     decap counters equal; the requester matches its requests (not with the spin); sw-sq cases claim, the others do
     not, and a claim holds one burst (+- 5 %); 0 flow reorders for stride and mu_sq; every perf event counted
     100 % of the time; T's groups at 50 +- 3 %, every group on its cores, no elastic error; perf stat on / off
     changes cycles a packet by less than 1 %.
5. **Outputs.** As G and H; `runs.csv`, `points-T.csv`, `linecost.csv`, `raw/` (DUT and requester logs, stats CSVs,
   perf stat CSVs, the c2c / record text reports; the perf data files are deleted once reported).
6. **Deviations from the template and from earlier decisions.**
   - a. **K and N run the plain responder loop** (no elastic loop, no recovery), against decision C3(a): fewer moving
     parts for the mechanism. Two bridge cases (N = 4, b = 32, both rates) and all of T are in the configuration of
     record.
   - b. **K uses claims placement and plain UDP for sw-sq** (the template: stride, ESP). Stride needs the NIC's round
     robin on every queue, so "k of 8 sharers active" exists only with claims and per-source steering.
   - c. **mu_sq runs without `--db-wqes 128`** except where marked: sw-sq never had it, so this is the like-for-like
     baseline (open proposal (f) of the method notes).
   - d. K and N are at 3 and 8 Mpps a core, below saturation by design; the saturated view is T.
   - e. K's generator uses k lcores (one source each), not 8.
   - f. T's spin points cannot be matched by the requester (`--work fixed:100` sends no response mark): no order
     or RTT figure there.
   - g. `l2_rqsts.rfo_miss`, named in the plan, is left out: with it the events no longer fit the counters and perf
     multiplexes (checked 19:07 on an idle CPU: 62-87 % counted; without it 100 %).
   - h. perf runs as root on danger51 (`sudo -n perf`): counting on all valid runs, sampling only in block P.

## Agreed during the run (2026-11-30)

- **19:14 "go".** Host restore 19:15-19:17 (setup script, sysctls, governor on the even CPUs of both hosts, danger51's
  IRQs to the odd CPUs; the affinities before are in `irq-affinity-danger51-before.txt`), preflight clean at 19:17.
- **i. Smoke check "a claim holds one burst +- 5 %" was wrong** (first smoke run, 19:17: 30.0 packets a claim at
  burst 32). The `--tx-drain-us 100` timer sends one partial burst each 100 us, 1 pass in 10 at 3 Mpps a core. With
  the user's OK (19:29): the check is 0.75 x burst <= packets a claim <= burst, and the fit takes the measured send
  passes a packet (the sw-sq claim counter at the same point) instead of 1 / burst. No command line changed. The run
  is kept as `smoke_K_sw_k2_b32_r3_check1`.
- **j. A bookkeeping error of the smoke itself** (a missing key for the run without perf, 19:29) stopped it once more;
  fixed, no result involved (`run-smoke2-harness-error.out`).
- **k. Blocks N and T send 16 connections per SA** (`--sport 1025-1040`, the template's default) instead of one
  (`--sport 1025`). With one, every response returned to one requester lcore, which takes about 8.4 Mpps: the smoke
  stopped at 70 % matched at 12 Mpps (DUT side clean), and the RTT was that lcore's own queue (p50 973 us). With the
  user's OK (19:40). The DUT's steering does not look at the ports. The run is kept as
  `smoke_N_stride_n4_b32_r3_sport1`; `dry.txt` was regenerated (56 of 56 rc 0). Block K is unchanged.
- **l. The start of `perf stat` stalls every lane CPU for about 130 us.** Found after block K (20:21): 18 of its 64
  runs at 8 Mpps a core lost 4-57 packets at RX, always in the one second in which perf started, plain SQs and sw-sq
  alike (a 1024-entry RX queue holds 128 us at 8 Mpps; at 3 Mpps nothing is lost). With the user's OK (20:26):
  - K and N: a loss of under 100 packets confined to that second does not invalidate a run; the packets are in the
    column `perf_start_lost`. The 19 runs recorded until then were re-judged by this rule from their raw files
    (`runs-before-perf-start-rule.csv` is the file before).
  - T: the strict searches run without perf; each point gets one more run at its maximum with perf, whose verdict
    is not used.
  - No run starts after 21:50 (was 21:25).
  - The campaign was stopped at 20:32 (after 46 runs of block N) and restarted at 20:33 for N, P, T; the run in
    flight was repeated. Log of the first part: `run-part1-C-Z-K.out`.
- **m. `linecost` had two errors of its own:** the `ttas_private` rows only tested the line (the earlier rows had
  left it non-zero), and a set name with a comma broke its CSV rows. The CSV was rebuilt from the log lines; the
  uncontended try-lock is read from the 1-core `ttas_shared` row. Both are fixed in the source for a later run.
- **End of the run:** block T finished at 21:21:38; 394 runs in all (17 smoke, 5 idle, 133 K, 149 N, 12 sampled,
  95 T with 10 counter runs), no firmware reset, nothing left running on either host. Two points have no valid run
  because the cores cannot carry them (4 sharers at burst 8 and 8 Mpps a core: sw-sq claims under plain steering and
  on one ring); 26 valid runs carry the perf-start flag. The hosts stay in the restored state.
- **n. Report limit:** the instruction listings of block P (`perf annotate`) were cut at 6,000 lines; the TX burst
  function is whole in every case, the completion function is not, so the profile keeps it as one class.
- **o. `harness/analyze.py`, `c2c_lines.py` and `build_xlsx.py` are separate scripts** (the plan named an `analyze`
  mode of `sync.py`).
