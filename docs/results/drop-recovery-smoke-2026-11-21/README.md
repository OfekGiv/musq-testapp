# `--sn-recovery` smoke on real traffic (2026-11-21)

Work-plan row 1.7 (smoke only). Design: [../../drop-recovery-design.md](../../drop-recovery-design.md) (R1 eager).
Workbook: [../drop-recovery-smoke-2026-11-21.xlsx](../drop-recovery-smoke-2026-11-21.xlsx) (Summary, Charts, Runs);
plot: [plot.png](plot.png); runs: [runs.csv](runs.csv) (as run: `runs-as-run.csv`); raw logs and DUT CSVs:
[raw/](raw/); harness: [harness/](harness/) (`smoke.py`, `build_xlsx.py`).

**Question.** With silent losses on one lane, does `--sn-recovery on` keep a ring's lanes in step (0 reorders, 0
stranded), and what does it cost a clean run?

**Answer.**
- **Yes, on both mu_sq and stride sw-sq.** Every loss and stall run with R1 on had 0 reorders and 0 stranded. Every
  lost slot was skipped exactly once: the slots skipped equal the injected losses, or the NIC RX losses plus the TX
  refusals, to the packet.
- **With R1 off**, the same losses reorder 42.8 % of the responses and strand one packet per loss (finding 35's
  failure mode).
- **The cost** is not resolvable at this load. Busy cycles per packet at 8 Mpps (about 70 % CPU) vary by ±30 between
  runs, and R1 on and off fall inside that.

## Setup

- **Cases.** `musq1x2` and `swsq1x2s` of finding 35's harness
  (`../swsq-stride-2026-11-06/harness/campaign.py`, imported unchanged):
  - one ring of 2 lanes on DUT lcores 20,22, main 18;
  - `MUSQ_BUILD=o3`, `--pkts-per-wqe 1 --rxd 1024 --txd 8192 --devargs mu_sq_comp_n=128` (mu_sq also
    `--db-wqes 128`), `--work fixed:0`;
  - `--doca-mode esp_rr` with the **ESP header kept to the app**, since R1 reads the SN.
- **PMD.** `prom-o3-ppw1`, with `rte_pmd_mlx5_tx_skip` and finding 46's re-check fix.
- **Traffic.**
  - One NIC-ESP SA (`--esp-encap hw --src-ips 1.1.1.1`) over 8 requester lcores 2-16, sport 1025-1040 cycled,
    dport 12345.
  - `--frame-size 162` on the wire, which is 128 B at the application.
  - 8 Mpps offered (4 per lane), warm-up 1 s + 7 s.
  - Order comes from the requester's ESP SN check on the one SA's responses.
- **Variants,** each with R1 off and `--sn-recovery on`:

  | Variant | DUT options | What it does |
  |---|---|---|
  | clean | – | no injected loss |
  | loss | `--test-rx-loss every:10000 --test-rx-loss-lane 1` | lane 1 drops every 10,000th packet before the app sees it |
  | stall | `--test-stall-us 2000 --test-stall-every-ms 1000 --test-stall-lane 1` | lane 1 stops polling for 2 ms a second; about 8,000 packets meet its 1,024-entry RX ring and the NIC drops the rest (real RX loss); meanwhile lane 0 fills the ring behind lane 1's slot and is refused |

- **Runs.** 2 runs each, a fresh DUT per run: 24 runs, plus 1 rerun.
- **Host state.** Both hosts had rebooted at 10:17. They were restored from the host-state table before the runs:
  - hugepages, mounts, pause off (`scripts/setup_hugepages_pause.sh`);
  - `numa_balancing=0`, `swappiness=0`, `sched_rt_runtime_us=-1`;
  - the performance governor (danger51 CPUs 0, 2-30 even; danger50 0, 2-16);
  - danger51 IRQs on the odd CPUs (backup `dpdk-eval/irq-affinity-danger51-2026-11-21-1127.txt`).

  The requester was rebuilt with `scripts/remote_build.sh` (source digests equal). No firmware reset was needed.

## Results

Means of the counted runs (2 each). Stranded, max back, "skip fail" and late are maxima.

| Case | Variant | R1 | Reorders (ppm) | ESP SN max back | Stranded | Injected / NIC RX lost / TX refused | Slots skipped | Busy cyc/pkt |
|---|---|---|---:|---:|---:|---|---:|---:|
| mu_sq 1x2 | clean | off | 0 | 0 | 0 | – | 0 | 391 |
| mu_sq 1x2 | clean | on | 0 | 0 | 0 | – | 0 | 420 |
| mu_sq 1x2 | loss | off | **427,977** | 5,631 | **2,816** | 2,816 / 0 / 0 | 0 | 414 |
| mu_sq 1x2 | loss | on | **0** | 0 | **0** | 2,816 / 0 / 0 | 2,816 | 430 |
| mu_sq 1x2 | stall | off | **427,964** | 20,145 | **3,008** | – / 52,686 / 49,700 | 0 | 415 |
| mu_sq 1x2 | stall | on | **0** | 0 | **0** | – / 59,174 / 31,526 | 90,700 | 402 |
| stride 1x2 | clean | off | 0 | 0 | 0 | – | 0 | 424 |
| stride 1x2 | clean | on | 0 | 0 | 0 | – | 0 | 425 |
| stride 1x2 | loss | off | **427,976** | 5,631 | **2,816** | 2,816 / 0 / 0 | 0 | 421 |
| stride 1x2 | loss | on | **0** | 0 | **0** | 2,816 / 0 / 0 | 2,816 | 413 |
| stride 1x2 | stall | off | **427,969** | 20,067 | **2,987** | – / 52,656 / 49,676 | 0 | 421 |
| stride 1x2 | stall | on | **0** | 0 | **0** | – / 57,622 / 27,104 | 84,726 | 441 |

All forwarded 8.00 Mpps (7.99 with the stall).

- **Loss, R1 on.** In all 4 runs, lane 1's "SN gap slots" = its injected losses = "Slots skipped" = 2,816. Lane 0
  shows 0, and nothing is late, foreign or rebased.
- **Stall, R1 on.** Per run, the slots skipped equal the NIC RX losses plus the TX refusals exactly:
  - mu_sq: 89,949 = 58,087 + 31,862 and 91,451 = 60,261 + 31,190;
  - stride: 84,757 = 57,649 + 27,108 and 84,695 = 57,595 + 27,100.

  So R1 healed both kinds of loss in the stall runs: the overrun of lane 1's RX ring, and lane 0's refusals while
  lane 1 held the ring.
- **R1 off.** One loss on lane 1 shifts it one slot for the rest of the run. The stranded count then equals the
  losses (2,816 of 2,816; about 3,000 with the stall), and the ESP SN max back reaches twice the losses.
- **The requester's "ESP SN gap pkts"** in the stall runs with R1 on is 72-78 K, about 12 K below the DUT's losses.
  It counts SNs skipped between consecutive responses in its own windows; this is not a gate.

## Verdict, deviations and findings on the way

- **Smoke checks.** All 24 planned runs pass (`smoke.py checks()`).
- **Isolated failure.** Run `musq1x2_clean_r1off_1` failed on 7 NIC RX frames the app never saw and stranded −6. The
  NIC counted `rx_multicast_packets` 7 and `tx_multicast_packets` 6 in that run: the kernel's IPv6 traffic on the PF
  netdev after the pause change had renegotiated the link. That is more than the 2-frame stray tolerance. Under the
  template's rule (report it, rerun once), the rerun `musq1x2_clean_r1off_1b` passed. The failed row stays in
  `runs.csv`; Summary counts the rerun.
- **Harness correction during the run** (after runs 1, 2 and 1b). The first `checks()` failed any nonzero stranded
  value, which contradicts the agreed 2-frame stray tolerance (template E). Run 1b showed −1, one kernel multicast
  frame sent by the NIC and not by the app. The check now fails on stranded > 0, or < −2. The runs record the NIC's
  multicast counts, and `smoke.py rescore` re-applied the checks: run 1 stays failed, 2 and 1b pass. The measured
  numbers are unchanged.
- **Agreed deviations:**
  - ESP was kept to the app instead of being stripped by the NIC;
  - smoke checks replaced the lossless verdict;
  - no new finding number (this feeds finding 47);
  - only the variants run were rebuilt.
- **Counter bug found (`src/snrec.hpp`, not fixed: no code changes were allowed in this test).** It was fixed later
  the same day as step 0 of the throughput test ([../r1-throughput-2026-11-21/](../r1-throughput-2026-11-21/README.md)).
  A smaller undercount remains: refused positions below a gap already counted.
  - "SN gap slots" and "Drops not skipped" count *attempts*, not slots, while a lane cannot skip for lack of room. In
    the stall runs lane 0 reads 52-54 M gap slots and the same in failed skips. Each packet arriving while lane 1
    held the ring re-added the whole outstanding gap.
  - "Slots skipped" (`tx_skips`) is the true count, and it matches the losses.
  - Fix: count a gap slot once when it is first seen, and leave an unskipped gap out of "Drops not skipped" (it is
    retried). Optionally count the refused skip attempts as events.
- **R1 cost.** Not measurable here. At 8 Mpps the cores are about 70 % busy with small bursts, and busy cycles per
  packet differ by up to 60 between two runs of the same variant (mu_sq clean, R1 off: 361 and 420). The campaign's
  strict maxima at saturation will measure it.
