# Experiment E6: the NIC decrypts ESP and leaves the layer on the packet, the lane strips it (2026-11-23)

Finding 55 in [docs/musq-investigation.md](../../musq-investigation.md). Workbook:
[elastic-e6-2026-11-23.xlsx](../elastic-e6-2026-11-23.xlsx) (Summary, Charts, Runs). Harness:
[harness/e6.py](harness/e6.py) (`dry | plan | preflight | smoke | run | diag`),
[harness/build_xlsx.py](harness/build_xlsx.py). Raw logs and CSVs of every run in `raw/`; `smoke.out`, `diag.out`,
`run.out`, `sweep.log`.

![Busy cycles a packet by variant](plot.png)

## Question

The RSS fallback (stage S3) needs the NIC to decrypt. A ring behind the NIC's own decap has lost the ESP header,
and with it the SN and the SPI that the lanes place by. The one carrier that worked so far, the packet metadata,
costs a mu_sq lane 34 cycles a packet (finding 50) and has no SPI, so the bucket moves of stage S2 refuse it.
"Option C" of [docs/drop-recovery-design.md](../../drop-recovery-design.md): the NIC only decrypts, and the lane
strips the ESP layer itself after keeping the SPI and the SN. Does it work, and is it cheaper?

## Answer

It works, and it is not cheaper.

- **The NIC decrypts without stripping,** once the forward to the RX queue names the IPv4 hash type. With the
  automatic type it drops every such packet (below).
- **The lane's strip is right:** every packet stripped, and the requester matched 100.000 % of what it sent.
- **The NIC decrypting costs the lane nothing** by itself: +0.6 to +2.3 cycles a packet.
- **The strip costs 43-45 cycles a packet at 40 Mpps,** as much as the metadata path there (44-54). At 58.95 Mpps
  the lanes cannot carry it: the cores are 100 % busy and forward 52.5 (mu_sq) and 41.8 Mpps (sw-sq), where the
  metadata path still carries all 58.95 at 98-99 % busy.
- **What it does give:** the SPI stays, so the steps of stage S2 work behind the NIC's decryption. A bucket moved
  to a new ring with all 4 lanes in step and nothing lost in 4 of 4 runs. The metadata path cannot do that.

## What was built

- **Pipelines SDK** (the private copy `/homes/ofekdg/dpdk-eval/src-elastic`, `MUSQ_BUILD=o3el`):
  `DOCA_PIPELINES_ESP_DECAP=keep` builds the decrypt chain without its ESP_DECAP pipe;
  `DOCA_PIPELINES_ESP_KEEP_RSS=auto|ipv4|ipv4_esp` (default `ipv4`) names the hash types of the steering entries'
  forward; `DOCA_PIPELINES_ESP_KEEP_OL=1` keeps an ordered-list pipe with an empty crypto element (the form of
  DOCA's `ipsec_security_gw` sample; not needed, not run).
- **App:** `--esp-decap keep` (the NIC decrypts, nobody strips: a diagnostic) and `--esp-decap app`: the elastic
  loop calls `esp_strip_burst` ([src/esp_strip.hpp](../../../src/esp_strip.hpp)) before the NF and the work. It
  keeps the SPI and the SN in the mbuf's first cache line (`hash.fdir.lo` / `.hi`, flag `RTE_MBUF_F_RX_FDIR_ID`),
  moves the Ethernet and IPv4 headers 16 bytes up over the ESP header and the IV, reads the pad length and the next
  header from the trailer, cuts the trailer and the ICV and sets the IPv4 protocol, length and checksum. The lanes
  place by the kept values (`SnRec::saved`), also when a new ring's held first burst is placed again.
- **Model test** (`test/model/sn_model.cpp`): 813,219 such packets built, stripped and compared byte for byte with
  the frame that was wrapped, and placed as from the header; passes, as does the rest of the suite.

## Setup

- danger51 = DUT (ConnectX-9 `0000:17:00.1`), danger50 = requester with 8 lcores and NIC ESP encapsulation; hosts
  as restored at 13:20, the machine-check poll off; preflight clean.
- `MUSQ_BUILD=o3el`, `--doca-mode esp_rr --pkts-per-wqe 1 --rxd 1024 --main-lcore 18`, the groups with
  `--devargs mu_sq_comp_n=128` (mu_sq also `--db-wqes 128`). Two NIC-ESP SAs from 1.1.1.1 and 1.1.1.2, 4 requester
  lcores each, `--frame-size 162` on the wire (128 B wrapped).
- Cases: `musq2x2`, `swsq2x2s` (two rings of 2 lanes, lcores 20-26, `--txd 8192`) and `musq2x4`, `swsq2x4s` (two
  rings of 4 lanes, lcores 14,16,20,...,30, `--txd 16384`).
- Every variant has `--elastic --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300`:

| Variant | Adds | The lane receives |
|---|---|---|
| `hdr` | nothing | the ESP packet as the requester's NIC sent it, encrypted (stage S2's form) |
| `keep` | `--esp-decap keep` | the decrypted packet with its ESP layer; it leaves the layer on |
| `app` | `--esp-decap app` | the same, and strips the layer |
| `meta` | `--esp-decap nic --sn-source meta` | the wrapped packet, the SN in the mbuf's metadata (finding 50) |
| `mv_hdr` | S2's strict move: `--buckets 64 --elastic-start 4,off --reconf 4:1=4,5:ip1.1.1.2=1,9:relearn=0 --el-gate strict` | as `hdr` |
| `mv_app` | the same with `--esp-decap app --work header` | as `app` |

`--work fixed:0` everywhere else. Only with `--work header` does the DUT mark a packet as a response, which the
requester needs to match it, and only a stripped packet has the request header where the DUT looks for it.

## Method

A fresh DUT for every run; the verdict of finding 35 (fail on TX refused, RX lost, or an offered rate below 98 %
of the target). A run is also "not OK" when the lanes are not in step at the end, when a strip run did not strip
every packet, or when a move or an align step does not take all 4 lanes.

- **Smoke:** 6 forms at 8 Mpps, stopping at the first failure.
- **Block DIAG** (added, see the deviations): the failed smoke form with other forwards, until one delivers.
- **Block C, the cost:** `hdr`, `keep`, `app`, `meta` on `musq2x2` and `swsq2x2s` at 40 and 58.95 Mpps, 2 runs, 7 s.
- **Block M, the steps:** `mv_hdr` and `mv_app` on `musq2x4` and `swsq2x4s` at 20 Mpps, 2 runs, 14 s.

48 runs: 7 smoke, 1 DIAG, 32 C, 8 M. Highest SQ number 0x5dd8; no firmware reset.

## Results

### The forward to the RX queue

| Forward of the steering entries | Offered | Delivered to the app | The port's `rx_steer_missed_packets` |
|---|---|---|---|
| RSS types automatic (`DOCA_FLOW_RSS_AUTO`) | 8 Mpps, 56,329,385 packets | 0 | 56,329,395 |
| RSS types named: `DOCA_FLOW_RSS_IPV4` | 8 Mpps | all, in SN order | 56,329,396 (1 more) |

In the first smoke run the pipeline's own counters showed every packet through the root, the decrypt check
(syndrome 0) and the hash, and counted evenly in the four steering entries, and the app received none: the NIC
dropped them at the forward to the queue as steering misses. The automatic RSS types deliver an ESP packet that was
not decrypted and a packet whose ESP the NIC stripped, but not a decrypted packet that still carries ESP. DOCA's
`ipsec_security_gw` sample forwards such packets with the IPv4 hash named (`flow_common.c`, `create_rss_pipe`); with
that the first diagnostic run delivered everything. One queue per steering entry, so the hash chooses nothing.

### Smoke (after that change)

| Case | Variant | Stripped / not stripped | Requester matched | Lanes in step at the end |
|---|---|---|---|---|
| mu_sq 2 x 2 | `keep` | | (0 SN reorders) | yes |
| mu_sq 2 x 2 | `app`, `--work header` | 56,328,922 / 0 | 100.000 % of 48,214,518 | yes |
| sw-sq 2 x 2 | `app`, `--work header` | 56,328,782 / 0 | 100.000 % of 48,214,513 | yes |
| mu_sq 2 x 2 | `app` | 56,334,394 / 0 | | yes |
| mu_sq 2 x 2 | `meta` | | | yes |
| mu_sq 2 x 4 | `mv_app`, `--work header` | 112,624,847 / 0 | 100.000 % of 104,511,150 | yes |

Nothing lost, refused or stranded in any of them. The requester matches a response by the request header in its
UDP payload, so a match means the packet was decrypted and stripped to exactly the frame that was wrapped.

### Block C: busy cycles a packet of the lanes

Mean of 2 runs (the two agree within 5.2 cycles everywhere, within 1 on most rows); in brackets the difference
to `hdr`.

| Case, offered | `hdr` | `keep` | `app` | `meta` |
|---|---|---|---|---|
| mu_sq 2 x 2, 40 Mpps | 160.5 | 162.8 (+2.3) | 203.8 (+43.3) | 214.8 (+54.3) |
| mu_sq 2 x 2, 58.95 Mpps | 125.1 | 126.9 (+1.8) | **cores full:** 182.5, forwards 52.5 Mpps | 158.6 (+33.5), 97.6 % busy |
| sw-sq 2 x 2, 40 Mpps | 180.8 | 182.7 (+1.9) | 225.6 (+44.8) | 225.2 (+44.4) |
| sw-sq 2 x 2, 58.95 Mpps | 146.4 | 146.9 (+0.6) | **cores full:** 229.8, forwards 41.8 Mpps | 161.5 (+15.2), 99.4 % busy |

- **Decryption in the NIC is free for the lane** (`keep`: its difference is inside the spread of the runs), and the
  requester saw every SA's SNs in order in all 8
  `keep` runs: the ESP layer arrives intact.
- **The strip costs 43-45 cycles a packet at 40 Mpps** on both engines, 27 % and 25 % on top of the lane.
- **Its cost does not fall with the load, the metadata path's does.** At 58.95 Mpps the metadata path adds 33.5
  (mu_sq, finding 50's 34) and the lanes still carry everything; with the strip the lanes are full at 52.5 Mpps
  (mu_sq) and 41.8 Mpps (sw-sq) and the RX rings lose the rest. The lost packets become empty slots, as recovery
  intends (45-46 M a run on mu_sq, 121 M on sw-sq), and the lanes stay in step.
- **Where the strip's cycles go was not measured.** The strip reads the pad length and the next header from the
  ESP trailer, which is in the packet's third cache line (bytes 144-145 of 162); nothing else on the lane's path
  touches that line. Splitting the cost needs a variant that strips without the trailer (right only for this
  traffic) and one that only reads it.

### Block M: stage S2's steps behind the NIC's decryption

Two SAs share ring 0; at 5 s the bucket of the SA from 1.1.1.2 moves to ring 1 under the strict gate; at 9 s ring 0
learns its SA again and is aligned. 20 Mpps, 2 runs each.

| Case | Variant | New ring's lanes in step | New lanes held | The ring it left | Align: lanes in step | Lost / refused, whole run | Requester matched |
|---|---|---|---|---|---|---|---|
| mu_sq 2 x 4 | `mv_hdr` | 4 of 4, 4 of 4 | 69, 68 µs | drained 40.7, 41.4 µs after the update | 4 of 4, 4 of 4 | 0 / 0 | |
| mu_sq 2 x 4 | `mv_app` | 4 of 4, 4 of 4 | 66, 67 µs | drained 40.3, 40.9 µs | 4 of 4, 4 of 4 | 0 / 0 | 100.000 %, 100.000 % |
| sw-sq 2 x 4 | `mv_hdr` | 4 of 4, 4 of 4 | 61, 62 µs | drained 35.5, 33.7 µs | 4 of 4, 4 of 4 | 0 / 0 | |
| sw-sq 2 x 4 | `mv_app` | 4 of 4, 4 of 4 | 62, 58 µs | drained 36.0, 31.3 µs | 4 of 4, 4 of 4 | 0 / 0 | 100.000 %, 100.000 % |

- The steps behave the same with and without the strip, and both rings are in step at the end of all 8 runs.
- In the `mv_hdr` runs the requester's SN check shows what finding 52 showed: about 4.0 M reorders a second while
  the two SAs share ring 0, the SA left alone on ring 0 out of order until the align step on mu_sq (7.5 M and
  2.5 M a second in the two runs) and in order on sw-sq, and 0 from the align step on.
- In the `mv_app` runs the responses carry no ESP, so the requester cannot check the SN order; the evidence is the
  DUT's (lanes in step, no late packet) and the requester's count: every request matched.

## What it means for S3

- A ring behind the NIC's decryption can get its SN two ways, and neither is cheap: the metadata (34-54 cycles, no
  SPI, so no shared rings and no bucket moves) or the lane's strip (43-45 cycles at moderate load, more than the
  lanes have near their limit, but everything of stage S2 works).
- The strip's cost is the packet's third cache line unless the breakdown says otherwise. A carrier that keeps the
  SN and the SPI in the packet's first line and lets the NIC strip ESP would avoid both costs. Not built: the NIC
  copies them into a header field the app does not need (the destination MAC has 48 bits) before its decap; DOCA
  Flow's copy action names packet fields the same way it names the metadata.

## Deviations from the request

1. **The first smoke run failed and the smoke stopped,** as agreed (nothing delivered, above). The user approved a
   diagnostic series: a change of the pipelines SDK after the go (the switches `DOCA_PIPELINES_ESP_KEEP_RSS` and
   `_KEEP_OL`) and up to five extra runs. One was needed (`ipv4`); that form became the default, and the smoke and
   the run then went as in the run card. The failed run stays in `runs-SMOKE.csv`; form 0 was run again as
   `SMOKE_0_..._fixed`.
2. Whether ESP is stripped, and by whom, is the variable here: the template's default does not apply.
3. The requester checks the SN order only for `hdr` and `keep`. `mv_hdr` fails the base verdict on `ORDER`, as
   every run with two SAs on one ring does; the block's own criteria are the ones listed under Method.
4. `--work header` only on stripped forms (the smoke's two `app` forms and `mv_app`).
5. The strip is in the elastic loop only; `responder_loop` is untouched.
6. At 58.95 Mpps the `app` runs fail the verdict on RX loss; they are in the tables as they came.
