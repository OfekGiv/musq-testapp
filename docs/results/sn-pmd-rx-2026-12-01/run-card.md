# Test request and run card: the SN read on the PMD's Rx side (2026-12-01)

Shown to the user before any host is touched; the run starts on their "go". The request: "It still looks like the
app is affected by the pmd selection. cycles per packet on app for rss are lesser than musq", answered with "PMD RX
reads the MAC": step 3 of the recovery in the PMD. Built and model-tested; this is its first run on the NIC.

## The request in the template (A-H)

**A. Purpose and control**
- Question: with the SN read moved into the PMD's Rx burst (`--sn-source pmd`, devarg `mu_sq_sn_mac=1`), does a
  ring group keep one flow in order under the plain responder loop, the loop RSS runs, and is the app's cost a
  packet then the same as with RSS? Where do the cycles of the read go?
- Decision it informs: whether the recovery in the PMD is complete for the data path (what is left is step 2: the
  guard, the idle pad, the group steps).
- Mode: full run. Confirm before run: yes. Time budget: about 60 min (about 206 runs at 14.5 s, 5 min of setup, one
  firmware reset).
- Stop and ask if: the smoke fails on a condition of this card; any run of a case with the PMD's read is out of
  order; a harness bug would change results; a host problem; anything outside this card.
- Allowed changes: harness only during the run. Before it, after the "go": `ninja -C build-ppw1-o3el` and
  `build-nodoca-ppw1-o3el` (src/ changed again in the option parsing), `scripts/remote_build.sh danger50
  /opt/mellanox/dpdk dpdk/pmds-26.1`.
- Firmware reset: gated; one at the start is needed (SQ numbers at 0x7740 of 0x8000).
- Host restore: none needed (preflight 14:09: both hosts idle and as restored on 2026-11-30).

**B. Cases** (DUT danger51, lcores 20,22 (rss1: 20), main lcore 18, 1 packet a WQE, accumulate mode, `--rxd 1024`,
burst 32; ring cases: `MUSQ_BUILD=o3sn --doca-mode esp_rr --musq-groups 1 --txd 8192 --devargs mu_sq_comp_n=128
--esp-decap nic --sn-recovery pmd`)

| id | loop | the SN gets into the mbuf by | options |
|---|---|---|---|
| rss1 | plain | - | o3el, `--doca-mode none --musq-group 0 --txd 4096` (the day's reference) |
| musq1x2pmd | elastic | the app (step 1, finding 69) | `--elastic --elastic-start 2 --sn-source mac` |
| musq1x2rxe | elastic | the PMD's Rx burst | `--elastic --elastic-start 2 --sn-source pmd` |
| musq1x2rx | plain | the PMD's Rx burst | `--sn-source pmd` (no `--elastic`): the target |
| swsq1x2pmd | elastic | the app | musq1x2pmd with `--sw-sq 2 --sw-sq-stride` |
| swsq1x2rx | plain | the PMD's Rx burst | musq1x2rx with `--sw-sq 2 --sw-sq-stride` |

- Work: `w0`, `nat`, `lb`, as findings 68 and 69. Fairness: per flow, with Mpps a core beside it.

**C. Traffic:** as finding 68: one flow of 16 connections, 128 B, the ring cases inside ESP by the requester's NIC.

**D. Load schedule:** strict maxima (resolution 0.25 at >= 20 Mpps, 0.1 below; ladder 4 x; 3 of 3), NAT first, then
no work, then LB; at each maximum two counter runs and one `perf record` run.

**E. Verdict:** the steady 1 s windows: TX refused, RX missed or NIC discards (> 2), late drops (> 2, the PMD's
count), GEN (offered < 98 %); a run with any response out of order fails. The sampled runs are not judged.

**F. Recorded:** the defaults; the PMD's counters (empty slots, late, foreign, rebases, gaps without room);
stranded packets at the end of a run; the stage split from `perf record` (RX, app, NF, TX).

**G. Display:** workbook `docs/results/sn-pmd-rx-2026-12-01.xlsx`; per work the app stage and the RX stage of RSS
beside the ring cases, Mpps and Mpps a core; stacked bars of cycles a packet by stage; chat summary: one table and
3-5 bullets. Compared against findings 68 and 69.

**H. Write-up:** `docs/results/sn-pmd-rx-2026-12-01/` (README, raw/, harness/), finding 70, memory. No commit.

## Run card

1. **Cases.** 18 command-line pairs in `dry.txt` (`harness/snrx.py dry`): 36 of 36 `--dry-run` rc 0.
2. **Schedule** (`harness/snrx.py plan`): smoke 8 runs; 18 searches (6 cases x 3 works) of about 9 runs with 3
   counter and sampled runs each: about 206 runs, 50 min; no run starts after start + 1 h 20. Searches start from
   finding 69's maxima (the cases with the PMD's read in the plain loop 4 % above).
3. **Verdict.** As E.
4. **Checks first.**
   - Preflight (14:09, read only): nothing but the three expected items, which the setup above removes.
   - Smoke (3 Mpps a core; stops at the first failure): lossless and in order; the right cores receive; the
     requester matches its requests; NF without misses; the elastic cases on their 2 cores; for every ring case the
     DUT log says "SN recovery in the PMD" and the PMD counts no late, foreign or rebased packet and under 5000
     empty slots; for the cases with the PMD's read the log says so, and the plain-loop cases do not run the
     elastic loop. (A foreign count of 0 is the proof that the Rx burst put the SN in the mbuf: without it every
     packet would be dropped as foreign.)
5. **Outputs.** As G and H; `runs.csv`, `points.csv`, `raw/`.
6. **Deviations from the template and from earlier decisions.**
   - a. No guard and no idle pad (not in the PMD yet), as finding 69.
   - b. The app-placement cases of finding 69 are not rerun; musq1x2pmd and swsq1x2pmd tie this run to it.
   - c. The plain loop is `responder_loop`, which is not the configuration of record (the elastic loop); it is
     what RSS runs and what "the app is not affected" means. The elastic layout's steps are not used here.
   - d. One burst size, the main points only.

## Agreed and done during the run (2026-12-01)

- **19:49 "go"**, after the user's pause at 14:15. In between both hosts had been powered down (15:11) and booted
  again (danger51 19:27, danger50 19:32), so two lines of A no longer held:
  - **Host restore: done**, as the template's default says ("yes, from the host-state table"), where the card had
    "none needed": `scripts/setup_hugepages_pause.sh danger51 danger50` (hugepages, mounts, pause off, machine-check
    poll off), `kernel.numa_balancing=0`, `vm.swappiness=0`, `kernel.sched_rt_runtime_us=-1`, governor performance
    on the even CPUs of both hosts, danger51's device IRQs to the odd CPUs (248 set, 34 refused as always), and the
    `msr` module loaded on danger51 for the harness's read of MSR 0x1A4 (not written in this run). No other user
    was on the hosts, no VF. Preflight 19:54: both hosts ready.
  - **Firmware reset: not expected any more**: the boot reset the firmware's SQ numbers.
- Setup as A: the two o3el app builds rebuilt, danger50 synced and built (19:53).
- **19:54 smoke 8 of 8, 19:56-20:37 the 18 searches.** 184 runs; the card estimated about 206 and 50 min. All 18
  searches found a strict maximum; no run was out of order; no firmware reset. MSR 0x1A4 reads 0x0; nothing is
  left running on either host.
- **Not asked about during the run; none changes a number of the agreed spec:**
  - The profile of mu_sq in the plain loop without work comes from a sampled run that lost packets; the write-up
    says so and does not use its split.
  - 1 of the 36 counter runs at a maximum lost 6 packets and is kept.
