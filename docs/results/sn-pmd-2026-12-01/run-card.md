# Test request and run card: placement by SN in the PMD against the app's (2026-12-01)

Shown to the user before any host is touched; the run starts on their "go". The request: "Recovery should be part
of the pmd, not the app", answered with "Implement step 1" and "TX placement only": the PMD's Tx burst places by SN
(`--sn-recovery pmd`, `MUSQ_BUILD=o3sn`), the app still copies the SN into the mbuf. Built and model-tested; this is
its first run on the NIC.

## The request in the template (A-H)

**A. Purpose and control**
- Question: does the PMD's placement keep one flow in order on the NIC, and what does a packet cost with it against
  the app's placement (the configuration of record), on a mu_sq and on a sw-sq group of two lanes?
- Decision it informs: whether to go on to steps 2 and 3 (guard, idle pad and group steps in the PMD; the SN read
  on the PMD's RX side).
- Mode: full run. Confirm before run: yes. Time budget: about 55 min (about 200 runs at 14.5 s, 5 min of setup).
- Stop and ask if: the smoke fails; any run of a `pmd` case is out of order; a harness bug would change results;
  a host problem; anything outside this card.
- Allowed changes: harness only during the run. Before it, after the "go": `ninja -C build-ppw1-o3el` and
  `build-nodoca-ppw1-o3el` (src/ changed in the option parsing, the lane setup and the counters; the elastic loop
  did not), and `scripts/remote_build.sh danger50 /opt/mellanox/dpdk dpdk/pmds-26.1` (same sources on both hosts).
- Firmware reset: gated; one is likely (SQ numbers at 0x5f39).
- Host restore: none needed (preflight 12:57: both hosts idle and as restored on 2026-11-30).

**B. Cases** (DUT danger51, lcores 20,22 (rss1: 20), main lcore 18, 1 packet a WQE, accumulate mode, `--rxd 1024`,
burst 32; ring cases: `--doca-mode esp_rr --musq-groups 1 --txd 8192 --devargs mu_sq_comp_n=128 --esp-decap nic
--elastic --elastic-start 2 --sn-source mac`)

| id | build | placement | options |
|---|---|---|---|
| rss1 | o3el | - | `--doca-mode none --musq-group 0 --txd 4096` (the day's reference) |
| musq1x2 | o3el | the app | `--sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300` (the configuration of record) |
| musq1x2pmd | o3sn | the PMD | `--sn-recovery pmd` |
| swsq1x2 | o3el | the app | musq1x2 with `--sw-sq 2 --sw-sq-stride` |
| swsq1x2pmd | o3sn | the PMD | musq1x2pmd with `--sw-sq 2 --sw-sq-stride` |
| musq1x2sn | o3sn | the app | musq1x2 on the o3sn build, NAT only: what the build itself costs with the devarg off |

- Work: `w0` (`--work header`, 0 us), `nat`, `lb`, as finding 68. Fairness: per flow, with Mpps a core beside it.

**C. Traffic:** as finding 68: requester danger50, 8 lcores, 128 B, one flow of 16 connections, the ring cases
inside ESP by the requester's NIC (one SA), warm-up 1 s + 7 s.

**D. Load schedule:** strict maxima (resolution 0.25 at >= 20 Mpps, 0.1 below; ladder 4 x; 3 of 3), NAT first, then
no work, then LB; at each maximum two counter runs and one `perf record` run.

**E. Verdict:** the steady 1 s windows: TX refused, RX missed or NIC discards (> 2), late drops (> 2; for the `pmd`
cases the PMD's own count), GEN (offered < 98 %); **order: a run with any response out of order fails** (the
template's default since 2026-12-01). The sampled runs are not judged.

**F. Recorded:** the defaults; the PMD's counters of the `pmd` cases (empty slots for gaps, late, foreign, rebases,
gaps the ring had no room for); packets stranded at the end of a run (the PMD has no idle pad yet); the stage split
from `perf record` as finding 68 (RX, app, NF, TX) and the counters of its two event sets.

**G. Display:** workbook `docs/results/sn-pmd-2026-12-01.xlsx`; per design and work the app's placement beside the
PMD's: Mpps, Mpps a core, cycles a packet a core by stage; bars with the template's colours; chat summary: one
table and 3-5 bullets. Compared against finding 68.

**H. Write-up:** `docs/results/sn-pmd-2026-12-01/` (README, raw/, harness/), finding 69, memory. No commit.

## Run card

1. **Cases.** 16 command-line pairs in `dry.txt` (`harness/snpmd.py dry`): 32 of 32 `--dry-run` rc 0.
2. **Schedule** (`harness/snpmd.py plan`): smoke 8 runs; 16 searches (5 cases x 3 works and the build control) of
   about 9 runs with 3 counter and sampled runs each: about 200 runs, 48 min; no run starts after start + 1 h 15.
   Searches start from finding 68's maxima (the `pmd` cases 4 % above).
3. **Verdict.** As E.
4. **Checks first.**
   - Preflight (12:57, read only): nothing but the three expected items, which the setup above removes: the two
     o3el app builds are older than src/, danger50 has other sources.
   - Smoke (3 Mpps a core; stops at the first failure): lossless and in order; the right cores receive; the
     requester matches its requests; NF without misses; the elastic cases on their 2 cores without an error; for the
     `pmd` cases the DUT log says "SN recovery in the PMD" and the PMD counts no late, foreign or rebased packet
     and under 5000 empty slots.
5. **Outputs.** As G and H; `runs.csv`, `points.csv`, `raw/`.
6. **Deviations from the template and from earlier decisions.**
   - a. The `pmd` cases run without the overload guard and the idle pad (not in the PMD yet); the app's cases keep
     them. In finding 68 neither acted in a steady window (0 guard trips, 0 idle-pad slots).
   - b. The plain responder loop with the PMD's placement cannot run yet: the copy of the SN into the mbuf is in
     the elastic loop (step 3).
   - c. The app's "TX pkts" of a `pmd` case includes packets the PMD dropped as late or foreign; they are counted
     by the PMD and judged as late drops.
   - d. No burst 8, burst 64, prefetcher or fixed-rate blocks: one burst size, the main points only.

## Agreed and done during the run (2026-12-01)

- **13:00 "go".** Setup as A: the two o3el app builds rebuilt, danger50 synced and built; preflight 13:04 clean.
- **13:05 the smoke stopped at its third run on a wrong check of mine, fixed without asking.** The run itself
  (musq1x2pmd, no work, 3 Mpps a core) met every condition of the card: lossless, 100 % matched, 0 responses out of
  order, both cores at the end, the PMD's counters all 0. The harness took "cores at the end" from a per-group log
  line that the app prints only with its own recovery, so it read nothing for a `pmd` case. The check now reads the
  summary line that every elastic run prints ("cores per group at the end"). The criterion of the card is unchanged
  and no number is touched; the three smoke runs already made are kept.
- **13:44 end of the run.** 169 runs (smoke 8, 16 searches), 13:05-13:44; the card estimated about 200 runs and 48
  min. All 16 searches found a strict maximum; no run was out of order. No firmware reset was needed (SQ numbers
  0x5f39 at the start, 0x7740 at the end: the next run with rings needs the gated reset first). MSR 0x1A4 reads
  0x0; nothing is left running on either host.
- **Not asked about during the run; none changes a number of the agreed spec:**
  - 7 of the 32 counter runs at a maximum lost packets and are kept, as in finding 68; the write-up names the two
    maxima where both failed.
  - The split of the TX functions by instruction class is not made (it rests on the o3el library's addresses);
    the stage split is, with the PMD's placement functions counted as TX.
  - The profile of mu_sq with the PMD's placement without work comes from a sampled run that lost packets; the
    write-up says so and does not use its split.
