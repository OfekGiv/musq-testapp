# Per flow: mu_sq with 4 lanes a flow against RSS with 1 core a flow (2026-11-27)

Finding 63 in [docs/musq-investigation.md](../../musq-investigation.md). Workbook:
[perflow-2026-11-27.xlsx](../perflow-2026-11-27.xlsx) (Summary: the maxima, Mpps per flow and per core, order, CPU,
RTT; Max; Load; Runs). Harness: [harness/pf.py](harness/pf.py) (finding 62's `e16.py` with these cases, a static
4-core start and no overload points) and [harness/build_xlsx.py](harness/build_xlsx.py). `run-card.md` (the request
and run card, shown before the "go"), `dry.txt` (8 forms, 16 dry runs, all rc 0), `runs.csv`, `raw/` (46 MB),
`run.out` and `pf.log`, `builds.txt` (the same binaries as findings 61 and 62).

![Mpps per flow and per core at the maximum](plot.png)

`plot-detail.png`: order per block; `plot-load.png`: forwarded and reorders against offered.

## Question

Findings 61 and 62 compared the designs at equal cores. This test compares them per flow: each heavy flow gets what
the design can give one flow. That is one group of 4 lanes (4 cores) for mu_sq, and one core for RSS. MUSQ2x4 is
measured against RSS2 (2 flows), and MUSQ4x4 against RSS4 (4 flows), through NAT and LB at 128 B.

## Answer

| Flows, work | mu_sq: max (in order) | RSS: max | mu_sq per flow | RSS per flow | per flow, mu_sq / RSS | per core, mu_sq / RSS |
|---|---|---|---|---|---|---|
| 2, NAT | 72 (72) | 36 | 36 | 18 | **2.0** | 9 / 18 |
| 2, LB | 72 (72) | 52 | 36 | 26 | **1.38** | 9 / 26 |
| 4, NAT | 68 (68) | 72 | 17 | 18 | 0.94 | 4.25 / 18 |
| 4, LB | 68 (68) | ≥ 76 (generator) | 17 | ≥ 19 | ≤ 0.89 | 4.25 / ≥ 19 |

Mpps; maximum without loss under the steady rule (TX, RX and NIC discards, late drops, GEN). No case reordered a
connection at or below its maximum.

- **Two flows: mu_sq doubles the rate a flow can get.**
  - A flow on 4 lanes carries 36 Mpps, in order, and lossless over the whole run. One RSS core carries 18 with NAT
    and 26 with LB.
  - The 4 lanes are far from full (busiest 69-84 %). What stops mu_sq is the TX side of the two rings (about
    72-74 Mpps together). At 74-76 the rings refuse, the guard trips on all 8 lanes, and the rings reorder above
    that rate, as in finding 61.
  - The lighter the work, the less the doubling helps: an LB core already carries 26.
- **Four flows: per flow mu_sq falls just behind RSS.**
  - The 4 rings stop at 68-70 Mpps in all, 17 per flow, on NIC receive-buffer discards. The 16 cores are only
    41-50 % busy there.
  - This is the receive ceiling for ESP that finding 62 met (about 69 Mpps at 162 B on the wire). Plain RSS on
    4 cores passes it: 72, and ≥ 76 with LB.
  - So with 4 flows the NIC, not the cores or the lanes, sets mu_sq's rate per flow.
- **Per core, RSS is always ahead** (18-26 against 4.25-9), since mu_sq spends 4 cores on a flow that it does not
  fill.
- **mu_sq's per-flow gain is real when two conditions hold:**
  - one flow needs more than one core (NAT: 18 Mpps a core; with LB less so);
  - the rings' TX and the ESP receive path still have room.

  Finding 61's µs work (3.6-3.9 times RSS on 2 flows) is where the gain is largest.
- **The static start.** Every group on 4 cores from the start gave the 2x4 a lossless whole run up to 72. Finding 62's
  1-core start lost up to 24 M packets a run, and order at 68-70. The 2-flow maximum, 72 here, is also a step above
  finding 61's 68 with the same layout.

## Setup

- **Hosts and build:** as finding 62. The DUT is danger51 (ConnectX-9, firmware 82.48.0455) and the requester
  danger50. `MUSQ_BUILD=o3el`, 1 packet a WQE, the binaries of `builds.txt`.
- **Cases:**

| Case | DUT lcores | DUT options |
|---|---|---|
| mu_sq 2x4 | 14,16,20-30, main 18 | `--doca-mode esp_rr --musq-groups 2 --group-hash src --pkts-per-wqe 1 --rxd 1024 --txd 16384 --devargs mu_sq_comp_n=128 --db-wqes 128 --hash-probe 1.1.1.1+16:2.2.2.2 --buckets 64 --elastic --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300 --esp-decap nic --sn-source mac --elastic-start 4,4` |
| RSS 2 | 14,16, main 18 | `--doca-mode none --musq-group 0 --pkts-per-wqe 1 --rxd 1024 --txd 4096 --rx-burst 64 --tx-burst 64` |
| mu_sq 4x4 | 0,2..30, main 31 | as mu_sq 2x4 with `--musq-groups 4 --elastic-start 4,4,4,4` |
| RSS 4 | 0,2,4,6, main 31 | as RSS 2 |

  Every line also takes `--nf nat|lb --nf-pop-file heavy1-nat-2026-11-13/nat-table.dst --work header`.

- **Traffic:**
  - The requester runs on 8 lcores (2-16), with every line ending `--rxd 8192 --rx-burst 512 --tx-burst 512 --warmup
    1 --duration 7`.
  - Each heavy flow is one connection: sport 1025 -> 12345, 2.2.2.2.
  - RSS gets plain UDP of 128 B (`--rx-steer rss`). mu_sq gets the same packets inside ESP, one SA a source,
    encrypted by the NIC (162 B on the wire, MPRQ on the requester).
  - The 2 flows come from 1.1.1.1 and 1.1.1.7: mu_sq groups 0 and 1, RSS 2 queues 0 and 1.
  - The 4 flows come from 1.1.1.3, .7, .1 and .2 (finding 62's pick): groups 0-3, RSS 4 queues 3, 1, 2 and 0.

## Method

- **Load.** Finding 62's ladder:
  - start at 0.8 of each case's known maximum (findings 61 and 62) and step by about 8 % of it (2 or 4 Mpps), with 2
    runs a rate, until both fail or the generator falls short;
  - 2 runs half a step below the first failing rate;
  - one rerun of an isolated failure;
  - no overload points.
- **Verdict.** The steady 1 s windows. A run passes with:
  - nothing refused at TX;
  - nothing missed at RX and no NIC buffer discard (> 2);
  - no late drop (> 2);
  - an offered rate ≥ 98 % of the target.

  Order is measured, not a gate.
- **Per flow** = the maximum / the flows. **Per core** = the maximum / the cores the case uses: 8 or 16 for mu_sq,
  2 or 4 for RSS.
- **Smoke and run.**
  - Smoke at 08:22: 4 runs at 3 Mpps, all passed (placement, hash probe, all groups on 4 cores, nothing lost).
  - The run took 08:23-08:49: 113 runs (one a rerun of the only isolated failure, mu_sq 4x4 with NAT at 64 Mpps:
    an RX discard burst, and the rerun passed).
  - No firmware reset was needed.

## Deviations (all on the run card)

- **a.** mu_sq starts every group on 4 cores, without the policy. This measures the per-flow peak; finding 62's
  1-core start costs loss and, near the top, order.
- **b.** No sw-sq (not asked).
- **c.** 128 B only. At 1024 B every design is at the PCIe link (findings 44 and 62).
- **d.** The ladders start at 0.8 of the known maxima, with no overload points, to fit 40 minutes.
- **e.** The 2-flow sources are 1.1.1.1 and 1.1.1.7. Finding 61's pair (1.1.1.1 and 1.1.1.2) shares one RSS 2 queue.
- **f.** Late drops count in the verdict, as in finding 62 (none occurred).

## Open

- The ESP receive ceiling (about 69 Mpps at 162 B): where in the NIC, and whether a setting lifts it. It caps mu_sq per
  flow as soon as more than 2 rings are fed.
- The rings' TX ceiling with 2 rings (72-74 Mpps), finding 25's shared TX capacity.
