# The SN in the mbuf metadata and re-pointing steering under traffic (experiments E5 and E1, 2026-11-21)

Two experiments of the elastic plan, both on the pipelines SDK copy of the `o3el` build variant
(`/homes/ofekdg/dpdk-eval/src-elastic`, `scripts/build_prom_o3.sh o3el-ppw1`, `MUSQ_BUILD=o3el`).

- Workbook: [../elastic-e1-e5-2026-11-21.xlsx](../elastic-e1-e5-2026-11-21.xlsx), with sheets Summary, SN metadata,
  Cost, Re-point, Runs and Charts.
- Plots: [plot.png](plot.png) (busy cycles a packet of each variant), [plot-detail.png](plot-detail.png) (the time of
  one re-point).
- Data: `runs-M.csv`, `runs-A.csv`, `runs-R.csv`, `runs-SMOKE.csv`, and [raw/](raw/). Logs: `smoke.out` (the first
  smoke, which failed), `smoke2.out`, `run.out`.
- Harness: [harness/e15.py](harness/e15.py), which imports finding 35's `campaign.py`, and
  [harness/build_xlsx.py](harness/build_xlsx.py).

**Questions.**
1. E5: does the ESP SN reach the mbuf through the NIC's packet metadata, on every packet, and in which byte order?
2. E5: does `--sn-recovery` then work behind `--esp-decap nic`?
3. E5: what does that path cost?
4. E1: does an in-place update of a steering entry work while traffic flows, how long does it take, and is any
   packet lost?

**Answers.**
- **The SN reaches the mbuf on every packet, in host byte order.** The metadata equals the header's SN on all
  56.3 M packets of every 8 Mpps run and all 415 M of every 59 Mpps run, with none byte-swapped and none wrong.
  - **One edge:** each SA's first packet, SN 0, arrives without the metadata flag, because the mlx5 PMD neither
    writes nor flags a zero value. The lane reads a missing flag as SN 0.
- **R1 works behind the NIC decap.** With 1 packet in 10,000 dropped before the lane, the slots skipped equal the
  injected losses exactly (5,632 of 5,632) in all 12 loss runs: SN from the header, from the metadata, and from the
  metadata behind the decap. Nothing is stranded, nothing late or foreign.
- **The metadata path is expensive: 34 busy cycles a packet for mu_sq** (124 → 158), and 46 against the same layout
  behind the decap without recovery (112 → 158).

  | 58.95 Mpps, busy cycles a packet (CPU) | recovery off | R1, header | R1, metadata | decap, off | decap, R1 metadata |
  |---|---:|---:|---:|---:|---:|
  | mu_sq 2x2 | 107.7 (66 %) | 124.0 (76 %) | **158.1** (97 %) | 111.9 (69 %) | **158.0** (97 %) |
  | stride 2x2 | 130.5 (80 %) | 145.3 (89 %) | 161.2 (99 %) | 134.4 (83 %) | 161.2 (99 %) |

  - Stride's cores are full with the metadata, so its 161 is the clock rate divided by the packet rate, a lower
    bound of the cost; one of its two decap runs lost 76,633 packets at RX.
  - The SDK's note expected about 4 ns (10 cycles) for losing RX CQE compression. What else the 34 cycles hold is
    not separated: the PMD's write and the app's read of the metadata field in the mbuf, and the metadata TX
    routine that the registration selects for the whole port.
- **Re-pointing a bucket under traffic works, and no packet is lost.** 41,316 updates in 16 runs at 10 Mpps, up to
  one every 2 ms: none failed, 0 packets lost at RX and 0 refused at TX of the 1.13 billion received in those runs.
  The traffic follows every move (the per-core RX shares are 12.5 / 12.5 / 37.5 / 37.5 %, as half of one of two
  flows moving predicts).

  | Method | Updates | p50 | p99 | Max |
  |---|---:|---:|---:|---:|
  | Entry update (`doca_flow_pipe_basic_update_entry`) | 21,274 | 1.6-3.3 µs | 2.4-6.4 µs | 9.2 µs |
  | Miss forward (`doca_flow_pipe_update_miss`) | 20,042 | 147-191 µs | 155-309 µs | 309 µs |

  - **The entry update needs room in the pipe.** On a pipe created for one entry every update failed with "Memory
    allocation failure" (the first smoke). Created for 4 entries it works.
  - The update time is the call up to its completion. It says when the rule is written, not when the last packet
    steered by the old rule has reached its queue.

**What this decides for the plan.**
- **Steering (S2):** buckets re-pointed by entry updates. A re-point costs microseconds, so the hold budget of a
  group change is the old ring's drain time, not the steering update.
- **The SN behind the decap (S0):** it works, but at 34-46 cycles a packet it costs more than R1 itself (16). A
  cheaper carrier is worth one more experiment before strict rings depend on it: the flow mark is delivered in the
  mbuf's first cache line and needs no metadata field or TX routine, at 24 bits of SN.

## Setup

- **Cases.** Finding 47's `musq2x2` and `swsq2x2s`: two rings of 2 lanes, DUT lcores 20, 22, 24, 26, main 18,
  `--pkts-per-wqe 1 --rxd 1024 --txd 8192 --devargs mu_sq_comp_n=128` (mu_sq also `--db-wqes 128`),
  `--doca-mode esp_rr --musq-groups 2`, work `fixed:0`. `MUSQ_BUILD=o3el`.
- **Variants** (appended to the DUT command):

  | Variant | Options |
  |---|---|
  | `off` | none |
  | `hdr` | `--sn-recovery on` |
  | `meta` | `--sn-recovery on --sn-source meta` |
  | `dc_off` | `--esp-decap nic` |
  | `dc_meta` | `--esp-decap nic --sn-recovery on --sn-source meta` |
  | `*_loss` | the same with `--test-rx-loss every:10000` |
  | `bk`, `bk<ms>` | `--buckets 64`, and `--test-retarget 1.1.1.1:<ms>` |
  | `bkm`, `bkm<ms>` | the same with `--bucket-update miss` |

- **What the build adds.**
  - SDK: `DOCA_PIPELINES_SN_META` copies all 32 SN bits into `pkt_meta` (the STEER pipes still match the low bits);
    `DOCA_PIPELINES_BUCKETS` gives the group hash 64 entries, entry i forwarding to `BUCKET_i`, a BASIC pipe whose
    forward is the group's STEER pipe; `DOCA_PIPELINES_BUCKET_UPDATE` picks how it is re-pointed.
  - App: `--sn-source meta` registers the mbuf flow-metadata field before the port starts and reads the SN there;
    `--test-retarget` moves the bucket of flow 1.1.1.1 → 2.2.2.2 to the other group and back from the main lcore.
  - The PMD is unchanged.
- **Traffic.** Two NIC-ESP SAs from 1.1.1.1 and 1.1.1.2, 8 requester lcores, `--frame-size 162` on the wire. Warm-up
  1 s, then 7 s.
- **Host state.** As for the day's earlier tests. One gated NIC firmware reset at 18:13, when the SQ numbers reached
  0x7e81; the harness restored link, pause frames and IRQ affinity, and the firmware was healthy after it.

## Method

- **Fixed rates, 2 runs each, a fresh DUT every run:** 62 runs in 24 min.
  - **M, 8 Mpps, both designs:** `hdr_loss`, `meta`, `meta_loss`, `dc_meta`, `dc_meta_loss`.
  - **A, 58.95 Mpps, both designs:** `off`, `hdr`, `meta`, `dc_off`, `dc_meta`.
  - **R, 10 Mpps, mu_sq:** `off`; then for each update method no moves and a move every 1000, 100, 10 and 2 ms.
- **Verdict.** The template's defaults are recorded per run, not a gate. 61 of 62 runs pass them.

## The first smoke failed, and what was changed (agreed before the rerun)

- **The metadata was missing on 2 packets a run.** They are the SN 0 packets of the two SAs. The app dropped them as
  foreign. It now reads a missing flag as SN 0, and the smoke allows one such packet per SA.
- **Every entry update failed** with "Memory allocation failure". The bucket pipes are now created for 4 entries, and
  the second method (the miss forward of a pipe without entries) was added beside it. Both passed the second smoke.

## Results

### M: the metadata and R1 (8 Mpps)

| Variant | Metadata = header SN | Without the flag | Injected | Slots skipped | Stranded | Reorders |
|---|---:|---:|---:|---:|---:|---:|
| R1 header, losses | | | 5,632 | 5,632 | 0 | 0 |
| R1 metadata | 56.33 M of 56.33 M | 2 | 0 | 0 | 0 | 0 |
| R1 metadata, losses | 56.33 M of 56.33 M | 2 | 5,632 | 5,632 | 0 (−1 in the stride runs) | 0 |
| Decap, R1 metadata | no header to compare | 2 | 0 | 0 | 0 | not measurable |
| Decap, R1 metadata, losses | no header to compare | 2 | 5,632 | 5,632 | 0 | not measurable |

The same in every one of the 20 runs, for both designs. A stranded count of −1 is one stray frame the NIC sent that
was not the test's.

### A: cost (58.95 Mpps)

The table is in the answers above. In addition:
- Both runs of a variant agree to within 0.5 cycles for mu_sq and 1.1 for stride.
- R1 from the header costs 16.3 (mu_sq) and 14.8 (stride) cycles, as in finding 47.
- The decap alone costs 4 cycles (107.7 → 111.9, 130.5 → 134.4).
- With the metadata, mu_sq's cores are 97 % busy at this rate, where they were 76 % with the header.

### R: re-pointing a bucket (10 Mpps)

| Method and period | Updates (2 runs) | Failed | p50 µs | p99 µs | Max µs | RX lost | Stranded at the end |
|---|---:|---:|---:|---:|---:|---:|---:|
| entry, no moves | | | | | | 0 | 0 |
| entry, 1000 ms | 17, 17 | 0 | 3.2-3.3 | 5.6-5.9 | 5.9 | 0 | 2 |
| entry, 100 ms | 175, 175 | 0 | 1.8 | 5.9-6.4 | 7.2 | 0 | 0-1 |
| entry, 10 ms | 1,741, 1,775 | 0 | 1.6 | 5.0-5.1 | 9.2 | 0 | 29-47 |
| entry, 2 ms | 8,677, 8,697 | 0 | 1.6 | 2.4 | 6.3 | 0 | 323-369 |
| miss, no moves | | | | | | 0 | 0 |
| miss, 1000 ms | 17, 17 | 0 | 183-191 | 301-309 | 309 | 0 | 0-4 |
| miss, 100 ms | 173, 174 | 0 | 152-153 | 197-248 | 248 | 0 | 5-43 |
| miss, 10 ms | 1,748, 1,704 | 0 | 149 | 162-165 | 227 | 0 | 2-74 |
| miss, 2 ms | 8,119, 8,090 | 0 | 147 | 155-156 | 227 | 0 | 30-186 |

- **Order and stranding mean nothing here.** The lanes are not realigned after a move, and from the first move two
  SAs share one group half of the time. The requester counts 10-30 M reorders in every run with moves, and up to
  369 packets are left in the rings at the end. Aligning the lanes across a move is the gate's job (S2).
- **The bucket layer costs nothing measurable when nothing moves:** both `bk` and `bkm` forward everything in order,
  with the load split 25 % per core.

## Deviations from the request

- The two changes after the first smoke, above.
- Block R ran both update methods (22 runs instead of 12), since both passed the smoke.
- Behind the decap the responses carry no ESP header, so the requester cannot check their order. Those variants are
  judged on the DUT's counters.
