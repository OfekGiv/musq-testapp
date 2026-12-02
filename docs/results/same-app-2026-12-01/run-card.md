# Test request and run card: the same app on RSS, mu_sq 1x2 and sw-sq 1x2 (2026-12-01)

Shown to the user before any host is touched; the run starts on their "go". The request: "I dont want to use
elastic loop in the app anymore. Any elasticity shall be implemented in the pmd (future steps). For now I want a
real comparison of the same app, one time for RSS, one time for musq1x2 and one time for swsq1x2. The application
doesnt need to know which pmd is used."

## The request in the template (A-H)

**A. Purpose and control**
- Question: with one and the same application (the same source, the same loop `responder_loop`, the same PMD
  library, the same loop options), what does one flow get from RSS on one core, from a mu_sq group of two lanes and
  from a sw-sq group of two lanes, and where do a core's cycles go in each?
- Decision it informs: the comparison of record from here on (it replaces finding 68's, which ran the rings in the
  elastic loop with the recovery in the app).
- Mode: full run. Confirm before run: yes. Time budget: about 1 h (about 240 runs at 14.5 s); block M alone 25 min.
- Stop and ask if: the smoke fails on a condition of this card; a ring run is out of order; a harness bug would
  change results; a host problem; anything outside this card.
- Allowed changes: harness only. Nothing in `src/` or in a PMD tree, no rebuild (the two o3sn binaries are current
  against `src/`, danger50 has the same sources).
- Firmware reset: gated; none expected (the SQ numbers restarted at the boot of 19:27).
- Host restore: none needed (hosts restored at 19:52, preflight 20:49: both hosts ready).

**B. Cases** (DUT danger51, `MUSQ_BUILD=o3sn` for all three, main lcore 18, 1 packet a WQE, accumulate mode,
`--rxd 1024`, RX and TX burst 32, no `--elastic`)

| id | design | layout | lcores | what selects it (NIC steering and PMD layout only) |
|---|---|---|---|---|
| rss1 | RSS | 1 core | 20 | `--doca-mode none --musq-group 0 --txd 4096` |
| musq1x2 | mu_sq | 1 group x 2 lanes | 20,22 | `--doca-mode esp_rr --musq-groups 1 --txd 8192 --devargs mu_sq_comp_n=128 --esp-decap nic --sn-recovery pmd --sn-source pmd` |
| swsq1x2 | sw-sq, stride | 1 group x 2 lanes | 20,22 | musq1x2 with `--sw-sq 2 --sw-sq-stride` |

- The loop's options are the same in all three: `--pkts-per-wqe 1 --rxd 1024 --rx-burst B --tx-burst B` and the
  work. `--sn-recovery pmd --sn-source pmd` only become the PMD's devargs `mu_sq_sn=1,mu_sq_sn_mac=1` and the NIC
  rule that carries the SN; no per-packet code of the app depends on them.
- Work: `w0` = `--work header` with 0 us; `nat` = `--nf nat`, `lb` = `--nf lb`, both with the 8-destination table
  of findings 38-70 and `--work header`.
- Fairness: per flow (RSS gives the flow one core, a group two); every table also shows Mpps per core.

**C. Traffic** (requester danger50, 8 lcores, 128 B at the application, one flow of 16 connections,
`--sport 1025-1040`, `--rx-steer rss`, warm-up 1 s + 7 s): rss1 plain UDP from 1.1.1.1; the rings the same packet
inside ESP by the requester's NIC, one SA, 162 B on the wire (the rule of the template).

**D. Load schedule:** strict maxima (resolution 0.5 at >= 40 Mpps, 0.25 at >= 20, 0.1 below; ladder 4 x; 3 of 3);
at each maximum two counter runs and one `perf record` run.
- **M, the main points:** the three cases x no work, NAT, LB at burst 32 (9 searches).
- **F, further:** the three cases x no work, NAT at bursts 8 and 64 (12 searches).

**E. Verdict:** the steady 1 s windows: TX refused, RX missed or NIC discards (> 2), late drops (> 2, the PMD's
count), GEN (offered < 98 %); a run with any response out of order fails. The sampled runs are not judged.

**F. Recorded:** the defaults; the PMD's order counters of the rings (empty slots, late, foreign, rebases, gaps
without room); the stage split from `perf record` (RX, app, NF, TX) with the cost of `responder_loop` itself in
each case; the two counter sets of finding 68 (locked loads, ownership requests, HITM loads).

**G. Display:** workbook `docs/results/same-app-2026-12-01.xlsx`; bars of Mpps and of Mpps a core per work; stacked
bars of cycles a packet by stage; lines of Mpps against the burst with a unique marker per line; the three designs
in the template's colours; chat summary: one table and 3-5 bullets. Compared against findings 68 and 70.

**H. Write-up:** `docs/results/same-app-2026-12-01/` (README, raw/, harness/), finding 71, memory. No commit.

## Run card

1. **Cases.** 21 command-line pairs in `dry.txt` (`harness/sameapp.py dry`): 42 of 42 `--dry-run` rc 0.
2. **Schedule** (`harness/sameapp.py plan`): smoke 9 runs; M 9 searches, about 99 runs, 24 min; F 12 searches,
   about 132 runs, 32 min; in all about 240 runs, 58 min; no run starts after start + 1 h 20. Searches start from
   finding 70's maxima (burst 32) and from estimates (bursts 8 and 64).
3. **Verdict.** As E.
4. **Checks first.**
   - Preflight (20:49, read only): both hosts ready; the two o3sn binaries current against `src/`.
   - Smoke (3 Mpps a core, bursts 8, 32 and 64 over the three cases and works; stops at the first failure):
     lossless and in order; the right cores receive; the requester matches its requests; NF without misses; no case
     runs the elastic loop; for the rings the DUT log says that the PMD reads the SN and places by it, and the PMD
     counts no late, foreign or rebased packet and under 5000 empty slots.
5. **Outputs.** As G and H; `runs.csv`, `points.csv`, `raw/`.
6. **Deviations from the template and from earlier decisions.**
   - a. The elastic loop is not used (the user's decision of today); the rings run without the overload guard, the
     idle pad and the group steps, which exist only in the app's elastic path and are not in the PMD yet.
   - b. "The same app" is the same source, loop, options and PMD library. The binary of rss1 is the no-DOCA build
     of that source (`build-nodoca-ppw1-o3sn`): the DOCA libraries in-process stop the plain mode, as always.
   - c. RSS gets the flow as plain UDP, the rings inside ESP that the NIC decrypts and strips (the template's
     rule); the app sees the same 128 B packet in all three.
   - d. mu_sq without `--db-wqes 128` (the like-for-like setting of finding 68).
   - e. Without work at burst 64 the mu_sq group may stop at the ring's TX (about 43.5 Mpps) before its cores are
     full; the verdict and the busy share say which. The PMD has no overload guard for that case yet.
   - f. NAT and LB look up one warm entry of an 8-destination table, as findings 38-70.
   - g. No prefetcher block and no fixed-rate block (findings 67 and 68 have them).

## Agreed and done during the run (2026-12-01)

- **20:52 "go"** (the whole card, blocks M and F). No setup was needed; preflight 20:52 both hosts ready. Smoke 9 of
  9 at 20:55; the searches started at 20:55, no run starts after 22:15.
- **21:42 end of the run.** 215 runs (smoke 9, M 81, F 125), 20:53-21:42; the card estimated about 240 and 58 min.
  All 21 searches found a strict maximum; no run was out of order; no firmware reset. MSR 0x1A4 reads 0x0; nothing
  is left running on either host.
- **Not asked about during the run; none changes a number of the agreed spec:**
  - 5 of the 42 counter runs at a maximum lost packets and are kept; the write-up names the one maximum where both
    did (sw-sq, no work, burst 8).
  - The profile of mu_sq without work comes from a sampled run that lost packets (at bursts 32 and 64); the
    write-up brackets its split and does not use it.
  - The loads of sw-sq's shared words are not separated in the TX split (finding 66's list of them is by address
    in the o3el library); the lock, the bitmap and the completion pass are.
