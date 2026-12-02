# Test request and run card: mu_sq 4x4 and sw-sq 4x4 in the elastic design against RSS 16 (2026-11-26)

Written 02:20, before anything touched the hosts. The user asked for this test at about 02:00 and answered three
questions. They then went to sleep with "I won't be able to approve. Keep going as much as you can". That message
is taken as "Confirm before run: no" for this test only.

## The request, filled into the template (sections A-H)

**A. Purpose and control**
- Question: on 16 cores, what does each design carry without loss, and does it keep every connection's order?
  The cases are mu_sq 4x4 and sw-sq 4x4 in the elastic design, against RSS 16. The traffic is 2 heavy flows (128 B
  and 1024 B) and the MAWI trace, through NAT and LB. Asked as well: how many cores does the elastic design use?
- Mode: full run.
- Confirm before run: **no** (the user's message above).
- Time budget: the night. No run starts after 08:00.
- Stop and ask if (the default; the user cannot answer, so):
  - a smoke failure leaves that (mix, case) out of the night;
  - a block stop ends that block, and the run goes on with the next;
  - a host or firmware problem stops everything.
- Allowed changes: none (harness only).
- Firmware reset: gated, the default.
- Host restore: default. The hosts have not rebooted since the 2026-11-23 restore, and the preflight passes.

**B. Cases** (DUT danger51)
- Common to all: `MUSQ_BUILD=o3el`, 1 packet a WQE. 16 worker lcores 0, 2 … 30 (every CPU of the NIC's NUMA node),
  main lcore 31, as MUSQ2x8 ran in findings 30 and 33.

| id | design | layout | options |
|---|---|---|---|
| musq4x4 | musq | 4 x 4 | `--doca-mode esp_rr --musq-groups 4 --group-hash src --rxd 1024 --txd 16384 --devargs mu_sq_comp_n=128 --db-wqes 128 --hash-probe 1.1.1.1+16:2.2.2.2 --buckets 64 --elastic --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300 --esp-decap nic --sn-source mac --elastic-start 1,1,1,1 --el-policy` |
| swsq4x4 | swsq | 4 x 4 | the same with `--sw-sq 4 --sw-sq-stride` in place of `--db-wqes 128` |
| rss16 | rss | 16 cores | `--doca-mode none --musq-group 0 --rxd 1024 --txd 4096 --rx-burst 64 --tx-burst 64` (the heavy-flow mixes) |
| rssi16 | rss | 16 cores | the same with `--doca-mode esp_rss --esp-decap nic` (the trace: its requester sends only ESP) |

- **Elastic, as the user defined it:** "4 groups with 4 lanes each. If a group is not loaded, only one core should
  serve it. If it gets loaded, more cores should join." Each group therefore starts on 1 core (`--elastic-start
  1,1,1,1`), and the policy (`--el-policy`, finding 59) gives a loaded group 2, then 4 cores.
  - The policy only grows: it moves no flow, because it moves one only to a group that is off, and none is off.
  - It does no RSS fallback (no `--el-rss`).
- NF: `nat` and `lb`. The NF tables are `heavy1-nat-2026-11-13/nat-table.dst` (heavy flows) and the trace's
  `mawi-20261001.dst`.
- Work: `--work header` (heavy flows, for the order check); `fixed:0` on the trace.
- Fairness: equal cores (16).

**C. Traffic** (requester danger50)
- Lcores: 8, 2-16 (the trace: 14, 2-28).
- Sources A-D: one per mu_sq group, each on its own rss16 core, chosen by `pick`.

| Mix | Flows | Frame (application / ESP wire) |
|---|---|---|
| H2 | 2 heavy flows: A, B; one SA and one connection each, sport 1025 -> 12345, 2.2.2.2 | 128 / 162 B |
| H2k | the same | 1024 / 1058 B |
| H4 | 4 heavy flows, A-D (added by the user's answer) | 128 / 162 B |
| H4k | the same | 1024 / 1058 B |
| R | the MAWI trace over 4 SAs: the 14 lcores split CDAADBACCBDDBC, carrying 24.5 / 23.1 / 26.6 / 25.9 % (the best 4-way split of the lcores' shares) | fixed 162 B |

- **Encapsulation by the template's rule:** rss16 gets plain UDP, and the rings get the same packet inside ESP
  (`--esp-encap hw`, one SA per source). The plain lines carry `--rx-steer rss`; the ESP lines add MPRQ, as in
  finding 61.
- Expected placement:
  - H2: 2 groups at 50 % each, and the other 2 groups get nothing.
  - H4: 4 groups at 25 % each.
  - rss16: the n busiest cores at 1/n each.
  - The trace: every group at 20-30 %.

**D. Load schedule:** the method of finding 61 (order-cmp-2026-11-25), agreed for that campaign.
- A step-up ladder per case, starting at 0.6 times its expected maximum (0.8 at 1024 B) and stepping by about 8 %
  of it, 2 runs a rate, until both fail or the generator falls short.
- Step down if the start fails both; 2 runs half a step below the first failing rate; one rerun of an isolated
  failure.
- Overload points at 1.25 and 1.5 times the first failing rate.

**E. Verdict**
- **A run fails on any of these in the steady windows:**
  - TX refused;
  - RX missed or NIC buffer discards;
  - **SN late drops** (> 2 each), which are now counted by the user's answer;
  - GEN (offered below 98 % of the target).
- Order is measured, not a gate.
- The whole run is recorded: TX, RX, LATE and DROP. It includes the policy's start-up reaction, because every run
  starts at its target rate on 1 core a group.

**F. Recorded:** as finding 61, plus:
- the late drops (steady and whole run);
- the cores of each group at the end and the cores used;
- the policy's steps with their times;
- elastic errors.

**G. Display**
- Workbook `docs/results/el16-2026-11-26.xlsx`, with values only and native charts:
  - the maximum per case and mix;
  - forwarded against offered;
  - reorders;
  - late drops;
  - cores used against the rate.
- `plot.png`, `plot-detail.png`.
- Chat summary: one table of the headline numbers and 3-5 bullets.
- Compared against finding 61.

**H. Write-up:** `docs/results/el16-2026-11-26/` (README, raw/, harness/), finding 62, memory. No commit.

## Run card

1. **Cases.** The full command line of every form is in `dry.txt`: 30 forms, the DUT and the requester `--dry-run`
   of each, all rc 0. Built by `harness/e16.py dry`.
2. **Schedule.** Blocks in this order, so a short night loses the added 4-flow mix first: H2-nat, H2-lb, R-nat,
   R-lb, H2k-nat, H2k-lb, H4-nat, H4-lb, H4k-nat, H4k-lb. The ladders are printed by `e16.py plan`. About 728 runs,
   3.6 h at 18 s a run, plus the pick, the smoke and about 3-6 firmware resets. Nothing starts after 08:00.
3. **Verdict.** As in E.
4. **Checks first.**
   - **Preflight:** both hosts ready at 02:14 (governor on all 17 DUT CPUs, pause off, MCE poll off, no VF, the
     other user idle, builds current, sources equal).
   - **Pick:** one musq4x4 start with the probe, then rss16 runs at 3 Mpps until each group has an address on an
     rss16 core of its own.
   - **Smoke:** 21 runs at 3 Mpps: H2-nat, H2-lb, H2k-nat, H4-nat, H4k-nat, R-nat and R-lb on every case. Each run
     must show:
     - decap counted, with no bad syndrome;
     - no NF misses;
     - nothing lost over the whole run;
     - the requester matching all but the late drops (within 1/10,000);
     - the expected placement;
     - **every elastic group still on 1 core at the end**, with no failed elastic step.

     Late drops are recorded but do not fail the smoke: they are what the test measures.
5. **Outputs.** As in G and H.
6. **Deviations.**
   - **a. Confirmation waived** by the user's message (above).
   - **b. A 4-flow mix (H4, H4k) added,** at both frame sizes, by the user's answer. With 2 heavy flows only 2 of the
     4 rings carry traffic.
   - **c. The trace runs over 4 SAs,** one per group, instead of finding 61's 2. Each SA is sent by 3-4 requester
     lcores instead of 7. That may change the late drops of finding 61, whose cause is open.
   - **d. RSS on the trace is rssi16, behind the decryption,** because the trace requester sends only ESP (as in
     finding 61).
   - **e. The verdict counts late drops** (the user's answer), unlike finding 61.
   - **f. The DUT's main lcore is on CPU 31 (the other NUMA node),** because the 16 workers take every CPU of the
     NIC's node.
   - **g. At 1024 B every design is expected at the PCIe link's 22.5 Mpps** (finding 44), so those ladders start at
     0.8 of it.
   - **h. The elastic cases start every run on 1 core a group.** The steady windows exclude the start; the
     whole-run columns show what the policy's reaction costs.
   - **i. No user is there to answer,** so the stop rules are those of A.
