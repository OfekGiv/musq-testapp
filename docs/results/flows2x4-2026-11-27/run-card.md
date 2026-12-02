# Test request and run card: mu_sq 2x4 and sw-sq 2x4 against RSS 2 with 1 and 2 heavy flows, elastic build (2026-11-27)

Shown to the user before any host was touched; the run starts on their "go".

## The request in the template (A-H)

**A. Purpose and control**
- Question: findings 38-43 compared mu_sq 2x4, sw-sq 2x4 and RSS 2 on the older build (no recovery, no elastic
  loop). What do the three carry without loss with 1 and 2 heavy flows, through NAT and LB, on the elastic build
  (the configuration of record)? For the per-flow slide of the presentation.
- Mode: full run. Confirm before run: yes.
- Time budget: 20 minutes (`--until` = start + 20 min).
- Stop and ask if: the smoke fails, a harness bug, a host problem, anything the spec does not cover (default).
- Allowed changes: none. Firmware reset: gated (default); one is expected at the start (mu_sq SQN 0x7d00), about
  30 s. Host restore: none needed (preflight 13:59: both ready).

**B. Cases** (DUT danger51; `MUSQ_BUILD=o3el`, 1 packet a WQE)

| id | design | lcores | options |
|---|---|---|---|
| musq2x4 | mu_sq 2 x 4 | 14,16,20-30, main 18 | `--musq-groups 2 --doca-mode esp_rr --group-hash src --rxd 1024 --txd 16384 --devargs mu_sq_comp_n=128 --db-wqes 128 --hash-probe 1.1.1.1+16:2.2.2.2 --buckets 64 --elastic --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300 --esp-decap nic --sn-source mac --elastic-start 4,4` |
| swsq2x4 | sw-sq 2 x 4 (stride) | 14,16,20-30, main 18 | the same with `--sw-sq 4 --sw-sq-stride` in place of `--db-wqes 128` |
| rss2 | RSS | 14,16, main 18 | `--doca-mode none --musq-group 0 --rxd 1024 --txd 4096 --rx-burst 64 --tx-burst 64` |

- NF: `nat` and `lb` (`--nf-pop-file heavy1-nat-2026-11-13/nat-table.dst`), `--work header`.
- Fairness: per flow: the rings give a flow one group of 4 cores, RSS one core.

**C. Traffic** (requester danger50, 8 lcores 2-16): finding 63's lines.
- H1: one heavy flow from 1.1.1.1 (group 0; RSS 2 queue 0).
- H2: 1.1.1.1 and 1.1.1.7 (groups 0 / 1; RSS 2 queues 0 / 1).
- One connection a flow, sport 1025 -> 12345, 2.2.2.2. The rings get NIC-encrypted ESP (162 B on the wire), RSS
  plain UDP (128 B).

**D. Load schedule:** per case a ladder from one step below its known maximum, by about 8 % of it, 2 runs a rate,
until both fail or the generator falls short; one step down if the start fails both; one rerun of an isolated
failure. No refine, no overload points.

**E. Verdict:** the steady 1 s windows: TX refused, RX missed or NIC discards (> 2), late drops (> 2), GEN. Order
is measured, not a gate.

**F. Recorded:** as finding 63 (runs.csv, raw/).

**G. Display:** workbook `docs/results/flows2x4-2026-11-27.xlsx`; `plot.png` (bars of Mpps per flow); slide 19 of
the presentation from these numbers; chat summary: one table and 3-5 bullets; compared with findings 38-43.

**H. Write-up:** `docs/results/flows2x4-2026-11-27/` (README, raw/, harness/), finding 65, memory. No commit.

## Run card

1. **Cases.** All 6 forms in `dry.txt` (DUT and requester `--dry-run`, 24 of 24 rc 0), from `harness/fx.py dry`.
2. **Schedule.** Blocks H2-nat, H2-lb, H1-nat, H1-lb. Starts and steps (Mpps), from the known maxima:

   | Case | H2 NAT | H2 LB | H1 NAT | H1 LB |
   |---|---|---|---|---|
   | musq2x4 | 68 + 4 (63: 72) | 68 + 4 (63: 72) | 40 + 2 (39: 42) | 40 + 2 (42: 42) |
   | swsq2x4 | 64 + 4 (61: 68) | 64 + 4 (61: 68) | 40 + 2 (39: 42) | 40 + 2 (42: 42) |
   | rss2 | 34 + 2 (63: 36) | 48 + 4 (63: 52) | 16 + 1 (38: 17) | 23 + 1 (42: 24) |

   About 78 runs (6-8 a ladder) at about 14 s: 18 min, with the firmware reset and the smoke about 19.5 min. No run
   starts after start + 20 min; if that cuts the last block (H1-lb), I report what is missing.
3. **Verdict.** As in E.
4. **Checks first.**
   - Preflight: done at 13:59, both hosts ready, no instance running.
   - **Smoke:** each case once at 3 Mpps, H1 through NAT. Each run must show:
     - decap counted, with no bad syndrome (rings);
     - no NF misses;
     - nothing lost;
     - all responses matched;
     - the flow in group 0 (the other group idle) or on one RSS core, the hash probe as in C;
     - both groups on their 4 cores.

     If the smoke fails, the run stops and I report.
5. **Outputs.** As in G and H.
6. **Deviations.**
   - **a.** No refine below the first failing rate, so the maxima have the resolution of one step (1-4 Mpps).
   - **b.** Only 1 and 2 flows; findings 42-43's 3, 5 and 20 flows and the real trace are left out (time; on the
     trace the rings have no lossless rate on this build, finding 62).
   - **c.** Every group on 4 cores from the start, without the controller, as finding 63.
   - **d.** Late drops count in the verdict, as in findings 62-64.
