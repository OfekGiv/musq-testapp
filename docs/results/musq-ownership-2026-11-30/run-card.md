# Test request and run card: mu_sq's ownership transfers (2026-11-30)

Shown to the user before any host was touched; the run starts on their "go". Asked for with "Lets examine mu_sq
ownership transfer", after finding 66's side result.

## The request in the template (A-H)

**A. Purpose and control**
- Question: a mu_sq lane asks for ownership of a line "modified in another core" 0.27-0.34 times a packet with 2 and
  4 lanes and never with 8 lanes or plain SQs (finding 66). Is a hardware prefetcher taking the neighbouring slot the
  cause, which prefetcher, and what do the transfers cost a lane in cycles and a ring in Mpps?
- Decision it informs: whether mu_sq's slot layout at 1 packet per WQE should change (a PMD change, not part of this
  test), and what a 2-lane lane's cost over an RSS core is made of.
- Mode: full run. Confirm before run: yes.
- Time budget: about 1 h (209 runs at 14 s, the smoke, one or two firmware resets); no run starts after start + 1 h 20.
- Stop and ask if: the smoke fails, a harness bug would change results, a host problem, anything outside this card.
- Allowed changes: harness only; nothing in `src/` or in a PMD tree, no rebuild. **One host change on danger51:**
  the `msr` kernel module is loaded and MSR 0x1A4 (the four hardware prefetcher switches) is written on the lane
  CPUs 14,16,20-30 during the run. The values found at the start are recorded and written back at the end, also when
  the run stops early (`harness/own.py restore` does it by hand); a reboot resets them anyway.
- Firmware reset: gated (default). One is expected within the first 17 starts (highest SQ number 0x5216).
- Host restore: none needed (preflight 22:03: both hosts ready, nothing running, no VF, michlpd idle).

**B. Cases** (DUT danger51; `MUSQ_BUILD=o3el`, 1 packet a WQE, accumulate mode, burst 32, `--rxd 1024`, main lcore 18;
mu_sq without `--db-wqes`)

| Block | id | design | layout | lcores | options |
|---|---|---|---|---|---|
| Z, H, P | musq_n2, n4, n8 | mu_sq | 1 x 2, 1 x 4, 1 x 8 | 20,22 / 20-26 / 14,16,20-30 | finding 66's block N lines: `--doca-mode esp_rr --musq-groups 1 --txd 4096xN --devargs mu_sq_comp_n=128 --esp-decap nic --rx-burst 32 --tx-burst 32 --work header` |
| H | plain2 | plain SQs | 2 of 8 SQs fed | 14,16,20-30 | finding 66's block K control: `--doca-mode none --musq-group 0 --steer-src 1.1.1.1,...,1.1.1.8 --txd 4096 --rx-burst 32 --tx-burst 32 --work header` |
| G | musq_n2_txd2048, _txd32768 | mu_sq | 1 x 2 | 20,22 | musq_n2 with `--txd 2048` and `--txd 32768` (H has 8192) |
| T | T_musq2x2_nat | mu_sq | 2 x 2 | 20-26 | the configuration of record, finding 66's block T line, NAT |
| T | T_musq2x4_spin | mu_sq | 2 x 4 | 14,16,20-30 | the same with `--work fixed:100` |
| T | T_rss2_nat | RSS | 2 cores | 20,22 | `--doca-mode none --musq-group 0 --steer-src 1.1.1.1,1.1.1.7 --txd 4096 --rx-burst 64 --tx-burst 64 --nf nat --nf-pop-file heavy1-nat-2026-11-13/nat-table.dst --work header` |

Prefetcher settings (MSR 0x1A4 bits 0-3, 1 = off) on the lane CPUs: `0x0` all on (the default), `0x1` L2 streamer
off, `0x2` L2 adjacent line off, `0x4` L1 next line off, `0x8` L1 IP stride off, `0xf` all off.

**C. Traffic** (requester danger50, 128 B at the application, 2.2.2.2, warm-up 1 s + 7 s)
- mu_sq cases: ESP by the requester's NIC (162 B on the wire), 8 lcores, one SA per ring (two in T: 1.1.1.1 and
  1.1.1.7), 16 connections per SA (`--sport 1025-1040`, `--rx-steer rss`).
- plain2: plain UDP, 2 requester lcores, one source each (sport 1025), as finding 66's block K.
- T_rss2_nat: plain UDP from 1.1.1.1 and 1.1.1.7, 4 lcores each, 16 ports; the DUT steers each source to one core.

**D. Load schedule**
- Z, H, G: fixed rates. H: 3 and 8 Mpps a core for mu_sq 1x2, 1x4 and plain2, 3 for mu_sq 1x8; under each of the six
  settings; two runs a point, one per event set. G: default setting, 3 and 8 Mpps a core.
- T: strict search (resolution 0.5 at >= 40 Mpps, 0.25 at >= 20, ladder 4 x, 3 of 3) from the known maxima (48.5,
  41.0, 36), under three settings: the default, "the fix" and all off.
- "The fix" is decided from block H by rule: the single prefetcher whose switch-off brings mu_sq 1x2's demand
  transfers at 8 Mpps a core under a quarter of the default's (the lowest if several do); if none does but all-off
  does, the fix is all-off; if nothing does, block T and P's last point are skipped and I report.

**E. Verdict:** the steady 1 s windows: TX refused, RX missed or NIC discards (> 2), late drops (> 2), GEN
(offered < 98 %). A fixed-rate run that fails is repeated once and both are reported. Order: measured, not a gate.

**F. Recorded:** the defaults, and per run on the active lane CPUs (`perf stat`, counting from before the first
packet until after the last, divided by the packets of the whole run):
- set A: demand requests for ownership answered "modified in another core" (`ocr.demand_rfo.l3_hit.snoop_hitm`);
  the same answer to prefetches (hardware L2 and L1 prefetches and software prefetches; raw offcore event); the
  giving side: `core_snoop_response.i_fwd_m` (this core held the line modified, gave it up) and `.s_fwd_m`;
- set B: the demand count again, the answer to L2 prefetches for ownership alone (raw), `l2_rqsts.all_rfo`,
  `l2_rqsts.rfo_miss`.

**G. Display:** workbook `docs/results/musq-ownership-2026-11-30.xlsx` (Summary, H, G, T, Idle, Lines, Runs); bars
of transfers a packet and of cycles a packet per setting and case, bars of the maxima per setting; `plot.png`,
`plot-detail.png`; chat summary: one table and 3-5 bullets. Compared against finding 66.

**H. Write-up:** `docs/results/musq-ownership-2026-11-30/` (README, raw/, harness/), finding 67, memory. No commit.

## Run card

1. **Cases.** 14 command-line shapes, DUT and requester, in `dry.txt` (`harness/own.py dry`): 28 of 28 `--dry-run`
   rc 0. The mu_sq and plain lines are finding 66's; only `--txd` (G) and the RSS control are new.
2. **Schedule** (`harness/own.py plan`):

   | Step | Runs | What |
   |---|---|---|
   | smoke | 7 | mu_sq 1x2 under the default (both event sets) and all-off, plain2, mu_sq 1x8 with the L2 streamer off, the two new T shapes at half rate; stops at the first failure |
   | Z | 12 | mu_sq 1x4 up without traffic, 6 settings x 2 event sets |
   | H | 84 | 7 points x 6 settings x 2 event sets |
   | G | 8 | mu_sq 1x2 on rings of 2048 and 32768 slots |
   | P | 8 | perf c2c and perf record, 3 s each: mu_sq 1x2 and 1x4 at 8 Mpps a core, 1x8 at 3, default; 1x2 again under the fix |
   | T | ~90 | 9 strict searches (3 cases x 3 settings), without perf, plus one counter run at each maximum |

   About 209 runs, 0.8 h at 14 s a run; with the smoke and the firmware reset about 1 h.
3. **Verdict.** As E. Recorded only: order, RTT, whole-run losses.
4. **Checks first.**
   - Preflight (22:03, read only): builds current, sources equal on both hosts, firmware healthy, host state as
     restored at 19:15, perf takes both event sets without multiplexing, no kernel lockdown, the msr module exists.
   - Smoke pass conditions: lossless; the right cores receive; the requester matches its requests; 0 flow reorders
     for mu_sq; every perf event counted 100 % of the time; T's groups at 50 +- 3 %; after every run MSR 0x1A4 reads
     back the setting on all 8 lane CPUs, and at the end the values of the start.
5. **Outputs.** As G and H; `runs.csv`, `points-T.csv`, `raw/`.
6. **Deviations from the template and from earlier decisions.**
   - a. Z, H, G and P run the plain responder loop (as finding 66's block N), not the elastic loop with recovery
     (decision C3(a)); T is in the configuration of record.
   - b. mu_sq runs without `--db-wqes 128`, as in finding 66.
   - c. The host change of A (msr module, MSR 0x1A4 on the lane CPUs, restored).
   - d. perf counts over the whole run, started before the traffic, instead of 4 s inside it: no start under traffic
     (finding 66's stall), so no run needs a flag. Finding 66's per-packet figures were per steady packet; the
     default-setting points repeat them and show whether the two methods agree.
   - e. H's two runs a point differ in the event set; the cycles a packet come from both.
   - f. The fix is chosen by the rule of D, not by me.
   - g. The RSS control steers by source (`--steer-src`) so that each core gets one source whatever the ports.

## Agreed and done during the run (2026-11-30)

- **22:06 "go".** No host restore was needed. Smoke 7 of 7 at 22:08; MSR 0x1A4 read 0x0 on all 8 lane CPUs at the
  start (every prefetcher on), took 0xf and 0x1, and was written back.
- **h. A column-name collision of the harness** (seen in the smoke's log lines): perf's own count of all cycles was
  stored under `cyc_pkt` and overwrote the app's busy cycles a packet in runs with perf. No measurement was involved.
  The campaign, which had started block Z at 22:08:34, was stopped at 22:08:53 (it stopped its DUT and restored the
  MSR by itself), the column was renamed (`p_cyc`, `p_ins`), the 7 smoke rows were recomputed from their raw CSVs
  (`runs-before-column-fix.csv` is the file before), and the campaign restarted at 22:09:22 and resumed at block Z.
  Log of the first part: `run-smoke-and-stop.out`.
- **i. An extra setting, 0x3 = both L2 prefetchers off with the L1 prefetchers on** (block X), with the user's OK at
  22:33. Block H had shown that the transfers vanish with all prefetchers off but with no single one off, so the
  rule of D made all-off "the fix", which mixes in the L1 prefetchers' own cost. Block X runs after the agreed
  blocks: the idle baseline, H's seven points and T's three searches under 0x3 (about 46 runs).
- **End of the run:** the agreed blocks finished at 22:46:18, block X at 22:56:19. 205 runs (7 smoke, 14 idle, 98 H
  with X's 14, 8 G, 8 sampled, 70 T with 9 counter runs); every fixed-rate and counter run valid; one gated firmware
  reset at 22:42. By the rule of D "the fix" was all-off (no single switch brought mu_sq 1x2's transfers under a
  quarter). MSR 0x1A4 reads 0x0 on all 8 lane CPUs after the run, as before it; the `msr` module stays loaded until
  the next reboot. Nothing is left running on either host.
