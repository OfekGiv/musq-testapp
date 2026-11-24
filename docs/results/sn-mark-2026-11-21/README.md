# The flow mark as the SN's carrier, and where the metadata path's cycles go (2026-11-21)

Follow-up of finding 50 ([../elastic-e1-e5-2026-11-21/](../elastic-e1-e5-2026-11-21/README.md)): reading the ESP SN from
the mbuf metadata works behind the NIC decap but costs a mu_sq lane 34 busy cycles a packet. On the `o3el` build
variant.

- Workbook: [../sn-mark-2026-11-21.xlsx](../sn-mark-2026-11-21.xlsx), with sheets Summary, Runs and Charts.
- Plot: [plot.png](plot.png).
- Data: `runs-C.csv`, `runs-C59.csv`, `runs-SMOKE.csv`, and [raw/](raw/). Logs: `smoke.out` (the mark smoke, which
  stopped at its first step) and `run.out` (the breakdown).
- Harness: [harness/mark.py](harness/mark.py), which imports finding 35's `campaign.py`, and
  [harness/build_xlsx.py](harness/build_xlsx.py).

**Questions.**
1. Is the flow mark a cheaper carrier of the SN than the packet metadata?
2. Where do the metadata path's cycles go?

**Answers.**
- **The flow mark cannot be tried with DOCA Flow 3.3.** `doca_flow_pipe_create` refuses the root pipe with a copy of
  the SN into `meta.mark`: "Operation not supported", on 3 of 3 starts. The library has that field only for its
  connection-tracking module; the public metadata struct has no mark. No traffic was sent in that part.
- **The whole cost is the NIC's copy of the SN into the packet metadata.** Nothing else adds anything:

  | Busy cycles a packet (CPU) | R1, SN from the header | + the NIC copies the SN to the metadata | + the metadata field registered | the lane reads it |
  |---|---:|---:|---:|---:|
  | mu_sq 2x2, 40 Mpps | 156.8 (66 %) | **209.8** (88 %) | 207.6 | 208.2 |
  | stride 2x2, 40 Mpps | 179.1 (75 %) | **218.7** (91 %) | 217.5 | 217.5 |
  | mu_sq 2x2, 58.95 Mpps | 123.3 (76 %) | **157.7** (97 %) | 157.8 | 157.7 |

  - The copy alone costs 53 (mu_sq) and 40 (stride) cycles at 40 Mpps and 34 at 58.95, with nothing reading the
    value.
  - Registering the mbuf metadata field, which makes the PMD write it and gives the port the metadata TX routine,
    costs nothing measurable (−2 to 0 cycles). Neither does the lane's read (0 to +1).
  - The field sits at mbuf offset 92, in the mbuf's second cache line. That does not show either.
- **So the cost is on the completion side:** a value that differs per packet in every RX completion, which ends RX
  CQE compression. It is 3 to 5 times the 10 cycles the pipelines SDK's note expected for that. Not checked
  directly: the same header-path run with compression switched off in the PMD (`rxq_cqe_comp_en=0`) would confirm
  it.
- **A cheaper way to hand the value to the application cannot help,** since handing it over is free. What remains:
  - keep the SN in the packet: the NIC decrypts but does not strip ESP, and the application strips it (option C of
    the design note), at the price of a software strip;
  - or pay the 34 cycles on the rings that need exact order behind the decap.

## Setup

- **Cases.** Finding 47's `musq2x2` and `swsq2x2s`, `MUSQ_BUILD=o3el`: two rings of 2 lanes, DUT lcores 20, 22, 24, 26,
  main 18, `--pkts-per-wqe 1 --rxd 1024 --txd 8192 --devargs mu_sq_comp_n=128` (mu_sq also `--db-wqes 128`),
  `--doca-mode esp_rr --musq-groups 2`, the ESP header kept to the app, work `fixed:0`.
- **Variants** (appended to the DUT command):

  | Variant | Options | What it adds |
  |---|---|---|
  | `hdr` | `--sn-recovery on` | the baseline |
  | `copy` | `--sn-recovery on --test-meta copy` | the SDK copies all 32 SN bits into `pkt_meta`; nothing reads it |
  | `reg` | `--sn-recovery on --test-meta register` | the app also registers the mbuf metadata field |
  | `meta` | `--sn-recovery on --sn-source meta` | the lane reads the SN there |
  | `mark` | `--sn-recovery on --sn-source mark` | the SDK copies 24 SN bits into the flow mark (does not build) |

- **Traffic.** Two NIC-ESP SAs from 1.1.1.1 and 1.1.1.2, 8 requester lcores, `--frame-size 162` on the wire. Warm-up
  1 s, then 7 s.
- **Host state.** As for the day's earlier tests; no firmware reset.

## Method

- **The mark smoke** (one `mark` run per design at 8 Mpps) stopped at the first DUT start: the pipeline did not build.
  Blocks K, C and C59 of the request were not run.
- **The breakdown, agreed after that:** blocks C and C59 without the mark variant, 2 runs each, a fresh DUT every run:
  24 runs in 9 min, after one `reg` run at 8 Mpps as its smoke (passed).
  - **C, 40 Mpps, both designs:** every variant below full cores.
  - **C59, 58.95 Mpps, mu_sq:** finding 50's rate.
- **Verdict.** The template's defaults, recorded per run: all 24 pass, in order, nothing stranded.

## Results

- **The two runs of a variant agree to within 1.5 cycles** in every row.
- **The RX bursts shrink a little with the copy** (12.2 → 9.3 packets a burst for mu_sq at 40 Mpps, 23.1 → 19.1 at
  58.95), far less than the cost grows.
- **At 58.95 Mpps the copy leaves mu_sq's cores 97 % busy,** against 76 % with the header. One of the two `copy` runs
  lost 71,171 packets at RX when traffic started; R1 healed them (132,129 slots skipped, in order).
- **The header's SN and the metadata agree** on all 282 M packets of every 40 Mpps `meta` run and all 415 M at 58.95.

## Deviations from the request

- The mark variants and block K could not run.
- The breakdown ran without the mark variant, as agreed after the smoke.
