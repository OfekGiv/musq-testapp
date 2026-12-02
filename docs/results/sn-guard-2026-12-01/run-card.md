# Test request and run card: the PMD's overload guard of the placement by SN (2026-12-01)

Shown to the user before any host is touched; the run starts on their "go". The request: after finding 71 showed
that a mu_sq group at its no-work maximum forwards nothing any more once a burst of loss has hit it, "Lets build it
in the PMD" (the overload guard). Built (devarg `mu_sq_sn_guard`, on by default in the o3sn build) and model-tested;
this is its first run on the NIC.

## The request in the template (A-H)

**A. Purpose and control**
- Question: does the guard end the collapse on the NIC (after a disturbance at the maximum, and under a load above
  the maximum), does the flow stay in order through it, and does it cost anything when nothing is wrong?
- Decision it informs: whether the maxima of finding 71 are usable as they stand, and what is left of step 2.
- Mode: full run. Confirm before run: yes. Time budget: about 40 min (about 136 runs at 14.5 s, 5 min of setup).
- Stop and ask if: the smoke fails on a condition of this card; a run with the guard on is out of order; a harness
  bug would change results; a host problem; anything outside this card.
- Allowed changes: harness only during the run. Before it, after the "go": `scripts/remote_build.sh danger50
  /opt/mellanox/dpdk dpdk/pmds-26.1` (src/ changed in the counters the app reads; the o3sn binaries on danger51 are
  built).
- Firmware reset: gated; none expected (SQ numbers at about 0x4b5b).
- Host restore: none needed (hosts restored at 19:52; preflight 22:33 finds only the source difference on danger50
  and the two o3el app builds, which this run does not use).

**B. Cases** (finding 71's: DUT danger51, `MUSQ_BUILD=o3sn`, `responder_loop`, lcores 20,22, main lcore 18, 1 packet
a WQE, accumulate mode, `--rxd 1024`, burst 32, `--doca-mode esp_rr --musq-groups 1 --txd 8192 --esp-decap nic
--sn-recovery pmd --sn-source pmd`)

| id | design | guard | devargs |
|---|---|---|---|
| musq1x2 | mu_sq, 1 group x 2 lanes | on (the PMD's default) | `mu_sq_comp_n=128` |
| musq1x2off | the same | off | `mu_sq_comp_n=128,mu_sq_sn_guard=0` |
| swsq1x2 | sw-sq stride, 1 group x 2 lanes (`--sw-sq 2 --sw-sq-stride`) | on | `mu_sq_comp_n=128` |
| swsq1x2off | the same | off | `mu_sq_comp_n=128,mu_sq_sn_guard=0` |

- Work: `w0` (`--work header`, 0 us), `nat`, `lb`, as finding 71. No RSS case: the guard does not exist there.

**C. Traffic:** as finding 71: one flow of 16 connections inside ESP by the requester's NIC, 128 B at the
application, warm-up 1 s + 7 s.

**D. Load schedule**
- **D, a disturbance at a load the group carries:** both lane cores stop polling for 1 ms every 2 s
  (`--test-stall-us 1000 --test-stall-every-ms 2000`: their RX queues overrun, about 20 thousand packets a lane a
  stall at 40 Mpps). Fixed rates: the no-work maximum of finding 71 (mu_sq 40.0, sw-sq 33.25), 0.9 of it (36.0,
  29.75) and the NAT maximum (26.0, 22.75); guard on and off; 2 runs a point (24 runs).
- **O, a load above the maximum:** 1.05, 1.1, 1.2 and 1.35 times the no-work maximum (mu_sq 42, 44, 48, 54; sw-sq
  34.75, 36.5, 39.75, 44.5) and 1.2 times the NAT maximum (31.0, 27.25); guard on and off; 2 runs a point (40 runs).
- **M, the maxima with the guard on:** strict maxima (3 of 3) of musq1x2 and swsq1x2 x no work, NAT, LB, with two
  counter runs and one `perf record` run each (6 searches), against finding 71's without the guard.

**E. Verdict:** M: as finding 71 (TX refused, RX missed or NIC discards > 2, late drops > 2, GEN; order a gate). D
and O are not judged on loss, which they provoke: recorded are the packets forwarded over the run and second by
second, and how long after a stall the group is back at the offered rate. **A run with any response out of order
fails, in every block.**

**F. Recorded:** the defaults; per second the DUT's TX rate; the PMD's counters (empty slots, late, rounds taken
= "SN guard trips", pads, gaps without room); stranded packets at the end of a run; for M the stage split and the
counters as finding 71.
- **What the guard's synchronisation costs** (the user's note of 22:40): in block M, at each maximum, the locked
  loads, the requests for ownership answered "modified in another core" and the HITM loads a packet with the guard
  on against finding 71's without it, and the cycles a packet a core (the steady state: nothing of the group is
  written, the lanes read one shared word a burst); in blocks D and O the rounds a second and a lane.

**G. Display:** workbook `docs/results/sn-guard-2026-12-01.xlsx`; a table guard on / off per point (forwarded, of
offered); lines of the TX rate second by second through the stalls, a unique marker per line; bars of forwarded
against offered above the maximum; the maxima beside finding 71's; chat summary: one table and 3-5 bullets.

**H. Write-up:** `docs/results/sn-guard-2026-12-01/` (README, raw/, harness/), finding 72, memory. No commit.

## Run card

1. **Cases.** 18 command-line pairs in `dry.txt` (`harness/guard.py dry`): 36 of 36 `--dry-run` rc 0.
2. **Schedule** (`harness/guard.py plan`): smoke 6 runs; D 24 runs; O 40 runs; M 6 searches, about 66 runs; about
   136 runs, 33 min; no run starts after start + 1 h.
3. **Verdict.** As E.
4. **Checks first.**
   - Preflight (22:33, read only): both hosts as restored and idle; open: danger50's sources (the setup above).
   - Smoke (3 Mpps a core, no stall; stops at the first failure): lossless and in order; the right cores receive;
     the requester matches; the DUT log says "overload guard on" or "off" as the case asks; the PMD counts no late,
     foreign or rebased packet, no round taken and under 5000 empty slots.
5. **Outputs.** As G and H; `runs.csv`, `points.csv`, `raw/`.
6. **Deviations from the template and from earlier decisions.**
   - a. The guard is not the app's old one. That one let a lane place at its fill count, which loses the order
     until someone realigns the group; with order a pass criterion it is not an option. This one keeps the order:
     the lanes of a group drop what they owe together, at one common row (`mlx5_mu_sn.h`).
   - b. The disturbance is the app's stall injector, in the app's loop, for the test only.
   - c. The overload points are not the template's ladder [0.9 .. 1.5]: 1.05-1.35 times the maximum, the 0.9 point
     is in block D.
   - d. One burst size, one flow, one group of two lanes; no idle pad and no run-time change of cores in the PMD
     yet.

## Agreed and done during the run (2026-12-02)

- **00:01 "Let's continue"**, after the user's question about what the guard's synchronisation costs (answered; the
  measurement of it is in F). Taken as the go for this card as it stands: no option was asked to be built first.
  State checked first: no reboot since 19:27, both hosts idle, no other user, no VF. Setup as A: danger50 synced
  and built.
- **00:02 smoke 6 of 6, 00:04-00:33 the three blocks.** 131 runs (smoke 6, D 24, O 40, M 61); the card estimated
  about 136 and 33 min. No run with the guard on was out of order; no firmware reset. MSR 0x1A4 reads 0x0; nothing
  is left running on either host.
- **Not asked about during the run; none changes a number of the agreed spec:**
  - F asked for the rounds taken ("SN guard trips"): the app prints that row only with its own `--sn-guard-ms`, so
    this run's logs do not have the number. The rounds show in their pads ("Slots skipped" less "SN gap slots") and
    in the late drops; the write-up says so.
  - 2 of the 12 counter runs at a maximum lost packets (95 and 9) and are kept.
  - Forwarded is the port's TX rate over the seconds with the load there (the first and the last left out), not the
    steady-window figure of the harness, which the stalls and the overload make meaningless here.
