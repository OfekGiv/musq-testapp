# Test request and run card: per-flow comparison, mu_sq (4 lanes a flow) against RSS (1 core a flow) (2026-11-27)

Shown to the user before any host was touched; the run starts on their "go".

## The request in the template (A-H)

**A. Purpose and control**
- Question: per heavy flow, what does mu_sq carry with one group of 4 lanes against RSS with one core? MUSQ2x4 vs
  RSS2 (2 flows) and MUSQ4x4 vs RSS4 (4 flows).
- Mode: full run. Confirm before run: yes.
- Time budget: no more than 40 minutes (`--until` = start + 40 min).
- Stop and ask if: the smoke fails, a harness bug, a host problem, anything the spec does not cover (default).
- Allowed changes: none. Firmware reset: gated (default). Host restore: none needed (preflight 08:20: both ready).

**B. Cases** (DUT danger51; `MUSQ_BUILD=o3el`, 1 packet a WQE)

| id | design | layout | lcores | options |
|---|---|---|---|---|
| musq2x4 | musq | 2 x 4 | 14,16,20-30, main 18 | `--doca-mode esp_rr --musq-groups 2 --group-hash src --rxd 1024 --txd 16384 --devargs mu_sq_comp_n=128 --db-wqes 128 --hash-probe 1.1.1.1+16:2.2.2.2 --buckets 64 --elastic --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300 --esp-decap nic --sn-source mac --elastic-start 4,4` |
| rss2 | rss | 2 cores | 14,16, main 18 | `--doca-mode none --musq-group 0 --rxd 1024 --txd 4096 --rx-burst 64 --tx-burst 64` |
| musq4x4 | musq | 4 x 4 | 0,2..30, main 31 | as musq2x4 with `--musq-groups 4 --elastic-start 4,4,4,4` |
| rss4 | rss | 4 cores | 0,2,4,6, main 31 | as rss2 |

- NF: `nat` and `lb`, with `--nf-pop-file heavy1-nat-2026-11-13/nat-table.dst`.
- Work: `--work header` (the order check).
- Fairness: per flow. mu_sq gets 4 cores a flow, RSS 1 core a flow, which is what each design can use for one flow.

**C. Traffic** (requester danger50, 8 lcores 2-16)
- **The template's rule:** RSS gets plain UDP, and mu_sq gets the same packets inside ESP, one SA a source,
  encrypted by the NIC.
- **Heavy flows:** one connection each, sport 1025 -> 12345, destination 2.2.2.2.
- **Frames:** 128 B at the application, 162 B on the wire for ESP.

| Mix | Flows | Sources | Expected placement |
|---|---|---|---|
| H2 | 2 | 1.1.1.1, 1.1.1.7 | mu_sq groups 0 / 1; RSS2 queues 0 / 1 |
| H4 | 4 | 1.1.1.3, .7, .1, .2 (finding 62's pick) | mu_sq groups 0-3; RSS4 queues 3 / 1 / 2 / 0 |

**D. Load schedule:** the ladder of findings 61 and 62, but starting at 0.8 of each case's known maximum (findings
61/62), by about 8 % of it, 2 runs a rate, until both fail or GEN; then a step down if the start fails both, a
refine half a step below the first failing rate, and one rerun of an isolated failure. No overload points.

**E. Verdict:** the run fails on any of these in the steady 1 s windows: TX refused, RX missed or NIC discards, late
drops (> 2), GEN. Order is measured, not a gate.

**F. Recorded:** as finding 62, plus Mpps per flow and per core.

**G. Display:**
- Workbook `docs/results/perflow-2026-11-27.xlsx`.
- `plot.png`: bars of Mpps per flow, per mix and work.
- Chat summary: one table and 3-5 bullets.
- Compared with findings 61/62.

**H. Write-up:** `docs/results/perflow-2026-11-27/` (README, raw/, harness/), finding 63, memory. No commit.

## Run card

1. **Cases.** All 8 forms in `dry.txt` (DUT and requester `--dry-run`, 16 of 16 rc 0), from `harness/pf.py dry`.
2. **Schedule.** H2-nat, H4-nat, H2-lb, H4-lb. Starts and steps:

   | Case | NAT (start + step) | LB (start + step) |
   |---|---|---|
   | musq2x4 | 52 + 4 | 52 + 4 |
   | musq4x4 | 52 + 4 | 52 + 4 |
   | rss2 | 28 + 2 | 40 + 4 |
   | rss4 | 56 + 4 | 60 + 4 |

   About 124 runs at about 14 s, so 29 min. With the smoke (4 runs) and at most one firmware reset, about 32 min.
   No run starts after start + 40 min.
3. **Verdict.** As in E.
4. **Checks first.**
   - Preflight: done, both hosts ready.
   - **Smoke:** each case once at 3 Mpps through NAT. Each run must show:
     - decap counted, with no bad syndrome;
     - no NF misses;
     - nothing lost;
     - all responses matched;
     - each flow on its own core or group, and the hash probe agreeing with the sources above;
     - every group on its 4 cores.

     If the smoke fails, the run stops and I report.
5. **Outputs.** As in G and H.
6. **Deviations.**
   - **a.** mu_sq starts every group on 4 cores, without the policy. This is the per-flow peak; finding 62 showed that
     the 1-core start costs loss and, at 68-70 Mpps, order.
   - **b.** sw-sq is not included (not asked).
   - **c.** 128 B only. At 1024 B every design is at the PCIe limit (findings 44 and 62).
   - **d.** No overload points, and the ladders start at 0.8 of the known maxima, to fit the 40 minutes.
   - **e.** The H2 sources are not finding 61's pair: 1.1.1.1 and 1.1.1.2 share one queue when RSS has 2 queues.
   - **f.** Late drops count in the verdict, as in finding 62.
