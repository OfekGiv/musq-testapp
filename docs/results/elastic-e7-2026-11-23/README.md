# Experiment E7: the ESP SN and SPI carried in the packet's destination MAC address (2026-11-23)

Finding 56 in [docs/musq-investigation.md](../../musq-investigation.md). Workbook:
[elastic-e7-2026-11-23.xlsx](../elastic-e7-2026-11-23.xlsx) (Summary, Charts, Runs). Harness:
[harness/e7.py](harness/e7.py) (`dry | plan | preflight | smoke | run`),
[harness/build_xlsx.py](harness/build_xlsx.py). Raw logs and CSVs of every run in `raw/`; `smoke.out`, `run.out`,
`sweep.log`.

![Busy cycles a packet by the carrier of the SN](plot.png)

The blue bars are experiment E6's runs (the lane strips ESP), 25 to 40 minutes earlier on the same build.

## Question

A ring behind the NIC's decryption needs the SN and the SPI, which the NIC's decap removes with the ESP header. The
carriers tried so far: the packet metadata (finding 50: 34 cycles a packet, and no SPI), the flow mark (refused by
DOCA Flow 3.3), the lane stripping ESP itself (finding 55: 43-45 cycles a packet, more than the lanes have near
their limit). Can the NIC put both into a field of the packet that the application does not need, and what does a
lane pay then?

## Answer

Yes, and about 9 cycles a packet.

- **DOCA Flow copies the ESP SN and 16 bits of the SPI into the destination MAC address,** ahead of its decrypt
  and decap. They matched the packet's own ESP header in all 112.7 M packets compared, with and without decryption.
- **It costs a lane 8.4 to 9.1 cycles a packet** in three of the four points measured, where the metadata costs
  14 to 55 and the lane's strip 44 or more. In the fourth point (mu_sq, 58.95 Mpps) the two runs differ: 137.3 and
  152.4 cycles, 11.8 and 26.9 above no decryption; see below.
- **Every run passes** and the lanes stay in step, also at 58.95 Mpps, where the lane's strip overloaded the cores.
- **Stage S2's steps work behind the NIC's decap:** a bucket moved to a new ring with all 4 lanes in step, the
  ring it left drained and was aligned, nothing lost or refused, no request lost (4 of 4 runs).

## What was built

- **Pipelines SDK** (the private copy `/homes/ofekdg/dpdk-eval/src-elastic`, `MUSQ_BUILD=o3el`):
  `DOCA_PIPELINES_SN_MAC=dst` adds two COPY descriptors to the root pipe (`pb::ActionCopyEspToMac`), in the plain
  root and in the decrypt chain's: `tunnel.esp.sn` (32 bits) into `outer.eth.dst_mac` bits 31..0 and the low 16
  bits of `tunnel.esp.spi` into bits 47..32. The steer bits still go to the packet metadata as before (the queue
  index, the same for every packet of a queue).
- **App:** `--sn-source mac` (`--sn-mac-layout` 0 by default). The elastic loop calls `sn_mac_burst`
  ([src/sn_mac.hpp](../../../src/sn_mac.hpp)) before the NF and the work: it keeps the six bytes' SN and SPI bits
  in the mbuf's first cache line, as the strip of experiment E6 does, and writes the port's own address back, so the
  packet goes on with a normal Ethernet header. The lanes place by the kept values (`SnRec::saved`). While the ESP
  header is still on the packet (`--esp-decap none` or `keep`) the loop compares the address with the header in all
  four possible layouts of the bytes.
- **Model test** (`test/model/sn_model.cpp`): 1.6 M such packets in the four layouts, with and without the header;
  passes with the rest of the suite. A discrepancy of a diagnostic counter that these cases first showed is in the
  old header path too and is recorded there as a known, open item (deviations, below).

## Setup

- danger51 = DUT (ConnectX-9 `0000:17:00.1`), danger50 = requester with 8 lcores and NIC ESP encapsulation; hosts
  as restored at 13:20, the machine-check poll off; preflight clean.
- `MUSQ_BUILD=o3el`, `--doca-mode esp_rr --pkts-per-wqe 1 --rxd 1024 --main-lcore 18`, the groups with
  `--devargs mu_sq_comp_n=128` (mu_sq also `--db-wqes 128`). Two NIC-ESP SAs from 1.1.1.1 and 1.1.1.2 (SPIs 0x1000
  and 0x1001), 4 requester lcores each, `--frame-size 162` on the wire (128 B wrapped).
- Cases: `musq2x2`, `swsq2x2s` (two rings of 2 lanes, lcores 20-26, `--txd 8192`) and `musq2x4`, `swsq2x4s` (two
  rings of 4 lanes, lcores 14,16,20,...,30, `--txd 16384`).
- Every variant has `--elastic --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300`:

| Variant | Adds | The lane receives |
|---|---|---|
| `hdr` | nothing | the ESP packet as the requester's NIC sent it, encrypted |
| `macv` | `--sn-source mac` | the same, with the SN and SPI bits in the address too: compared |
| `macvk` | `--esp-decap keep --sn-source mac` | the decrypted packet with its ESP layer, and the address: compared |
| `mac` | `--esp-decap nic --sn-source mac` | the wrapped packet; the SN and SPI bits only in the address |
| `meta` | `--esp-decap nic --sn-source meta` | the wrapped packet, the SN in the mbuf's metadata (finding 50) |
| `mv_mac` | S2's strict move (`--buckets 64 --elastic-start 4,off --reconf 4:1=4,5:ip1.1.1.2=1,9:relearn=0 --el-gate strict`) with `--esp-decap nic --sn-source mac --work header` | as `mac` |

`--work fixed:0` except where `--work header` is named (the DUT then marks a packet as a response, which the
requester needs to match it).

## Method

A fresh DUT for every run; the verdict of finding 35 (fail on TX refused, RX lost, or an offered rate below 98 %
of the target). A run is also "not OK" when the lanes are not in step at the end, when a compared form does not
find every packet right in exactly one layout, or when a move or an align step does not take all 4 lanes.

- **Smoke:** 6 forms at 8 Mpps, stopping at the first failure; the first finds the layout of the address's bytes.
- **Block C, the cost:** `hdr`, `mac`, `meta` on `musq2x2` and `swsq2x2s` at 40 and 58.95 Mpps, 2 runs, 7 s.
- **Block M, the steps:** `mv_mac` on `musq2x4` and `swsq2x4s` at 20 Mpps, 2 runs, 14 s; the reference without
  decryption is experiment E6's `mv_hdr`.

34 runs: 6 smoke, 24 C, 4 M. Highest SQ number 0x6758; no firmware reset.

## Results

### What arrives in the address

| Form | Packets compared | SN right in bytes 2-5, big-endian | SPI bits right in bytes 0-1 | Any other layout |
|---|---|---|---|---|
| `macv` (no decryption) | 56,333,814 | 56,333,814 | 56,333,814 | 0, 860 and 4 (SNs that read the same swapped) |
| `macvk` (the NIC decrypts, ESP stays) | 56,335,213 | 56,335,213 | 56,335,213 | 0, 860 and 4 |

The first packets of the four lanes: `10:00:00:00:00:00` for SPI 0x1000, SN 0; `10:00:00:00:00:01` for SN 1;
`10:01:00:00:00:00` for SPI 0x1001, SN 0; `10:01:00:00:00:01` for SN 1. So DOCA's bit offset 0 of a MAC field is
its last byte, as in its samples that copy from one, and layout 0 was right at the first try. The requester saw
every SA's SNs in order in both runs.

### Smoke

All six forms pass at the first run: nothing lost, refused or stranded, no late or foreign packet on a lane, both
rings in step at the end. Behind the NIC's decap with `--work header` the requester matched every request (its
own "lost" count is 0 on both engines).

### Block C: busy cycles a packet of the lanes

Mean of 2 runs; in brackets the difference to `hdr` of this experiment. The last column is experiment E6's.

| Case, offered | `hdr` | `mac` | `meta` | lane strips (E6) |
|---|---|---|---|---|
| mu_sq 2 x 2, 40 Mpps | 159.3 | 168.5 (+9.1) | 214.5 (+55.2) | 203.8 |
| mu_sq 2 x 2, 58.95 Mpps | 125.5 | 137.3 and 152.4 (+11.8, +26.9) | 158.6 (+33.1) | cores full |
| sw-sq 2 x 2, 40 Mpps | 181.7 | 190.4 (+8.8) | 224.6 (+42.9) | 225.6 |
| sw-sq 2 x 2, 58.95 Mpps | 147.0 | 155.4 (+8.4) | 161.4 (+14.4, cores 99.3 % busy) | cores full |

- All 24 runs pass; no empty slot, no late and no foreign packet on any lane, both rings in step at the end.
- **The two runs of a point agree within 1 cycle everywhere but one.** mu_sq at 58.95 Mpps with `mac`: one run
  is flat at 137 cycles and 84.5 % busy for all its seconds, the other moves between 148 and 157 cycles and 91 to
  96 % busy from its first second, with nothing lost in either. `hdr` at that point was flat in all four runs of
  the evening (125.1 to 125.9) and `meta` in all four (158.4 to 158.7). Two runs do not say which of the two is
  the carrier's cost there; mu_sq lanes have shown two regimes at one load before (finding 10).
- **The cost at 40 Mpps is the same on both engines,** 9 cycles: a fifth of what the metadata or the strip cost
  there, and 5 to 6 % on top of the lane.
- **Where the 9 cycles go was not measured.** The lane's part is a read of six bytes and a write of six in a
  cache line it has anyway, and two stores into the mbuf. The NIC's decap also shortens the packet from 162 to
  128 B, and the packet sent back is the short one.

### Block M: stage S2's steps behind the NIC's decap

Two SAs share ring 0; at 5 s the bucket of the SA from 1.1.1.2 moves to ring 1 under the strict gate; at 9 s ring 0
learns its SA again and is aligned. 20 Mpps, 2 runs each; the `mv_hdr` rows are experiment E6's.

| Case | Variant | New ring's lanes in step | New lanes held | The ring it left | Align: lanes in step | Lost / refused, whole run | Requester lost |
|---|---|---|---|---|---|---|---|
| mu_sq 2 x 4 | `mv_mac` | 4 of 4, 4 of 4 | 84, 71 µs | drained 46.1, 42.4 µs after the update | 4 of 4, 4 of 4 | 0 / 0 | 0, 0 |
| mu_sq 2 x 4 | `mv_hdr` (E6) | 4 of 4, 4 of 4 | 69, 68 µs | drained 40.7, 41.4 µs | 4 of 4, 4 of 4 | 0 / 0 | |
| sw-sq 2 x 4 | `mv_mac` | 4 of 4, 4 of 4 | 65, 57 µs | drained 34.5, 30.8 µs | 4 of 4, 4 of 4 | 0 / 0 | 0, 0 |
| sw-sq 2 x 4 | `mv_hdr` (E6) | 4 of 4, 4 of 4 | 61, 62 µs | drained 35.5, 33.7 µs | 4 of 4, 4 of 4 | 0 / 0 | |

- The lanes tell the two SAs apart by the 16 SPI bits in the address (0x1000 and 0x1001 here): the steps that the
  metadata path refuses work behind the NIC's decap.
- The requester's sent and matched counts over its measuring window differ by at most 389 of 261 M, in both
  directions (the window's edges); it counted no lost request and no unmatched response.

## What it means for S3

- This is the carrier for a ring behind the NIC's decryption: the NIC strips ESP as the RSS mode needs it to, the
  lanes keep the SN and the SA's identity, and the price is about 9 cycles a packet.
- Two SAs on one port must differ in the low 16 bits of their SPI.
- The application sees the port's own address as the destination MAC, not the one the packet came with.

## Deviations from the request

1. The requester cannot check the SN order behind the NIC's decap (no ESP on the responses); the evidence there is
   the DUT's (lanes in step, no late packet) and the requester's count of lost requests, 0.
2. The spread of the two `mac` runs of mu_sq at 58.95 Mpps is reported as it is; no run was added.
3. **Model test.** While building, a new model case showed the diagnostic counter "SN gap slots" one above the
   slots a lane had skipped (8 lanes, immediate mode, refusals, extra packets of another SA). The old header path
   shows it with the same packets (47,326 against 47,325), so it is not from this work; placement, order and the
   exact "Slots skipped" count are right. It is in `sn_model.cpp` as a reported, non-failing case, and open.
4. The lane's read of the address is in the elastic loop only; `responder_loop` is untouched.
