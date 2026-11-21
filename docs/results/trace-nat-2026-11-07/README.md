# stride sw-sq and mu_sq with a real trace, NIC ESP steering + decapsulation, and NAT (2026-11-07)

Plan: ESP is only a steering shim. The requester's NIC encrypts every packet with one SA
(`--esp-encap hw --esp-sa port`, SN counted in wire order over all its lcores) so that its sequence
number can drive the DUT NIC's round robin; the DUT's NIC decrypts and strips it right after the
steering, and the application (NAT) sees the original packet. Then a real trace replayed through
stride, mu_sq and RSS behind the same NIC decap, and a slot-skip API so an NF can drop a packet
without putting the lanes out of step.

## Phase 0: NIC decrypt + decap on the DUT (done, go)

What was built (prom-dpdk `doca_pipelines_sdk`, uncommitted; musq-testapp, uncommitted):

- `doca_pipelines_esp_decap.cpp`: a SECURE_INGRESS chain, the layout of DOCA 3.3's
  `ipsec_security_gw` sample: root (IPv4 + ESP, copy the SN steer bits into `pkt_meta` while the ESP
  header still exists) → ordered list DECRYPT (IPsec SA 0 = the requester's test SA from
  `src/esp_hw.cpp`, AES-GCM-128, no anti-replay) → syndrome check (bad → drop) → ordered list DECAP
  (`REFORMAT_DECAP`, ESP transport mode) → the esp_rr HASH/STEER pipes, or RSS. The earlier esp_rr
  decap delivered nothing because it used the generic tunnel decap; ESP is undone through the crypto
  action framework.
- `DOCA_PIPELINES_ESP_DECAP=1` turns it on for esp_rr (PORT resource mode with one IPsec SA);
  `DOCA_PIPELINES_MODE=esp_rss` is the RSS baseline behind the same decap (RSS on IPv4 + TCP/UDP).
- App: `--esp-decap nic` (sets the variable), `--doca-mode esp_rss` (RSS, `--musq-group 0`);
  `--rx-sn-check` is refused with decap (the ESP header is gone).
- Rebuild: `ninja -C /homes/ofekdg/prom-dpdk/<build dir> doca_pipelines_sdk/libdoca_pipelines_meta_rr.a`
  for each prom build the app links (`build-o2-nometa`, `-ppw1`, `dpdk-eval/build-prom-o3[-ppw1]`),
  then `ninja -C build-<variant>`.

Checks (`harness/phase0.py`, raw logs in `raw/p0*`, log `phase0.log`), 128 B, requester 4 or 8 lcores:

| Run | Result |
|---|---|
| mu_sq 1x2, stride 1x2, RSS2, 1 Mpps, `--work header` | every response matched (4.01 M of 4.01 M: the request header reached the app intact, which it can only do decrypted and decapped); lanes equal within 1 packet; DOCA `esp_decap_root` = `esp_decap_ok` (0 bad syndromes); NIC TX = RX; 0 stranded |
| mu_sq 1x2, decap off / on, 30-46 Mpps | the same forwarding: 46 offered → 45.54 (off) / 45.99 (on) Mpps; 0 bad syndromes |
| RSS2 behind decap, 30-46 Mpps | forwards everything |
| RSS8 behind decap, 60 / 80 / 100 Mpps | forwards everything, 0 lost, 0 bad syndromes: the NIC's decrypt + decap is not the limit up to the generator's ~100 Mpps |

## Phase 1: the slot skip (done)

What was built (prom-dpdk mlx5 PMD and musq-testapp, uncommitted):

- `rte_pmd_mlx5_tx_skip(port, queue, n)` (`rte_pmd_mlx5.h`, `mlx5_tx.c`): n empty slots at the queue's
  next slot positions. On a software-shared SQ it claims the lane's next slots (stride: its own
  positions k·N + lane) and publishes them unposted (`mlx5_tx_sw_publish` pads them with NOPs and keeps
  the completion cadence); on mu_sq it writes a NOP title per slot and closes it as a sent slot is
  (`mlx5_tx_mu_slot_done`: completion request on the lane's comp_n-th slot, no mbuf), then rings the
  doorbell. One packet per slot only (`-ENOTSUP` otherwise). Counter `mu_skip_slots` in the queue.
  Installed into `install-o2-nometa-ppw1` (backup `librte_net_mlx5.so.26.0.bak-before-tx-skip-2026-11-07`).
- App: a packet the responder drops becomes a `nullptr` hole in the TX burst; `tx_send_holes` sends the
  runs of packets with `rte_eth_tx_burst` and turns the runs of holes into skips at their place in the
  lane's sequence (`--skip-holes on`, default; the symbol is resolved at run time). Diagnostic drops:
  `--test-drop-every K [--test-drop-lane L]`. Per-core rows "App drops", "Slots skipped", "Drops not
  skipped"; CSV `app_drops`, `tx_skips`, `skip_fail`.

Check (`harness/phase1.py`, ESP left on so the requester's SN check sees the order; 5 Mpps, 1x2,
lane 0 drops every 1000th of its packets):

| Case | `--skip-holes` | Drops | Skipped | TX refused | Stranded | Requester ESP SN reorders (max back) |
|---|---|---|---|---|---|---|
| mu_sq | on | 12,573 | 12,573 | 0 | 0 | 3 (1), one adjacent swap mid-run |
| mu_sq | off | 12,573 | 0 | 8,623 | 3,949 | 10,029,665 (7,919) |
| stride | on | 12,572 | 12,572 | 0 | 0 | 0 |
| stride | off | 12,573 | 0 | 8,629 | 3,944 | 10,029,502 (7,935) |

When every lane drops at the same rate (`--test-drop-lane -1`), the lanes stay in step even without
the skip (each loses a slot in the same row). At 20 Mpps about 6,000 reorders in 100 M appear with and
without drops, before the DUT (the requester's lcores send from different source addresses; nf-transit's
order issue).

## Phase 2: the real trace and NAT (done)

- **Trace.** MAWI WIDE samplepoint-F, 2026-10-01 14:00 (`202610011400.pcap.gz`, 9.5 GB, 360 M packets in 15 min,
  96 B snaplen), streamed through `harness/trace_convert.py` on danger50 (`curl | gzip -dc | python3`; only the
  first 76 M packets were read): the first **50 M IPv4 TCP/UDP packets** (73 % TCP) of **9.78 M flows** (8.75 M of
  one packet), **655,653 destinations**, mean 1,119 B on the wire; the top flow 2.3 % of the packets, the top 1 % of
  flows 72.7 % (`trace/mawi-20261001.json`). The 1 GB `.trc` lives in danger50's `/dev/shm/musq-trace/`; the
  destination list in `trace/mawi-20261001.dst` (the DUT's NAT table).
- **Requester** (`--tx-trace FILE --trace-sizes fixed|real`): flows dealt to the lcores by flow id, each lcore
  replaying its flows in trace order in a loop; every packet built from its record (addresses, protocol, ports, TCP
  flags) with the request header and a tag (flow, the flow's own sequence); the NIC encrypts everything with one SA
  (`--esp-sa port`); the responses are RSS-hashed on the IPv4 pair over all lcores (a DOCA RX pipe; a match on the
  protocol alone is refused by HWS, the parser's L3 type is used), so each flow comes back whole to one lcore, which
  counts per flow: reorders, those 3 or more back, the largest distance back, gaps. Frames above 1518 B in the
  capture (offloaded segments) go out at 1518. `--trace-gap-log N`: at exit, the unanswered requests by protocol and
  TCP flags.
- **DUT NAT** (`--nf nat --nf-pop-file`): the trace's destinations, the TCP/UDP checksum now updated with the IPv4
  one; `--nf-miss drop --nf-miss-rate R` leaves a share of the destinations unmapped and drops their packets
  (holes, skipped on a shared ring).
- **Found on the way: UDP port 4500 (IPsec NAT-T) and 4791 (RoCEv2).** With the esp_rr pipeline and the NIC decap,
  0.2 % of the trace never reached the app though the DOCA counters had steered it to a queue: all of it UDP to or
  from port 4500. Once the NIC has removed the steering ESP such a packet is NAT-T ESP to the NIC again, and the
  esp_rr steering path (not esp_rss's) drops it; whole flows vanish, so no per-flow gap shows. The requester sends
  these ports one up (4501, 4792; 118,032 packets of the 50 M), the same for every case.

Smoke (`harness/phase2.py`, 2 Mpps, 1x2, 128 B frames, 6 s):

| Case | Sent | Matched | Flow reorders | DUT RX per core | Dropped by NAT / skipped | Stranded |
|---|---|---|---|---|---|---|
| mu_sq | 10,038,762 | 10,038,770 | 0 | 6,032,898 / 6,032,898 | - | 0 |
| stride | 10,038,787 | 10,038,779 | 0 | 6,032,828 / 6,032,828 | - | 0 |
| RSS | 10,038,662 | 10,038,643 | 0 | 5,726,021 / 6,339,533 | - | 0 |
| mu_sq, 1 % of destinations unmapped | 10,038,562 | 10,000,209 | 0 | equal | 45,885 / 45,885 | 0 |
| stride, the same | 10,038,624 | 10,000,248 | 0 | equal | 45,885 / 45,885 | 0 |
| RSS, the same | 10,038,674 | 10,000,274 | 0 | | 45,885 / - | 0 |
| mu_sq, the same, `--skip-holes off` | 10,042,616 | 10,002,620 | **2,216,183** (max back 532) | | 45,911 / 0 | 3,150 |

Matched differs from sent by the packets in flight at the end and, with drops, by the dropped requests. Flow reorders
corrected 2026-11-08 (the harness had read the ">= 3 back" row; see Phase 3); the 0s are 0 either way.

## Phase 3: the comparison (done)

**Setup.** `harness/campaign.py`, run 2026-11-07 21:12-23:21 (E1 90 min, E2 27 min, E3 11 min, 439 runs, no firmware
reset needed after the one at 21:00):
- DUT (danger51), -O3 build, 1 packet per WQE, `--esp-decap nic --nf nat --nf-pop-file trace/mawi-20261001.dst
  --work fixed:0 --rxd 1024`. One ring per case (1xN):

  | Case | DUT options |
  |---|---|
  | stride N | `--doca-mode esp_rr --sw-sq N --sw-sq-stride --txd 4096·N --devargs mu_sq_comp_n=128` |
  | mu_sq N | `--doca-mode esp_rr --txd 4096·N --devargs mu_sq_comp_n=128 --db-wqes 128` |
  | RSS N | `--doca-mode esp_rss --musq-group 0 --txd 8192 --rx-burst 64 --tx-burst 64` |

- Requester (danger50): 8 lcores, `--tx-trace` of the 50 M packet trace, one SA (`--esp-sa port`), 7 s runs.
- Blocks:
  - E1: frames 128 B, 2, 4 and 8 cores. A search for the max, then 2 runs each at 0.9-1.5 × that max.
  - E2: the trace's own frame sizes, 2 and 4 cores. The same, with one run each at 1.0, 1.2 and 1.5 ×.
  - E3: NAT drops. `--nf-miss drop --nf-miss-rate 0.0001-0.1` leaves that share of the destinations unmapped;
    with and without the slot skip. 2 cores at 0.9 × the max; 4 cores at 3.15 / 4.73 Mpps (0.9 × the max as run,
    see below).
- Verdict (lossless):
  - nothing refused, lost (DUT NIC RX = app RX) or stranded at the DUT;
  - nothing lost at the requester (LOST is its NIC missing responses);
  - offered ≥ 98 % of the target (GEN).
- Order is measured per flow at the requester, not a criterion.
- Files: `runs-E*.csv`, `points-E*.csv`, the raw logs in `raw/`, the workbook `../trace-nat-2026-11-07.xlsx`, and
  `plot.png`.

**Correction (2026-11-08): the order counts.**
- The harness matched report rows by prefix, so "Flow reorders" took the "Flow reorders >= 3" row. During the
  campaign, the reorder counts and the ORDER verdict (more than ten per million) therefore saw only the reorders 3 or
  more back, which are about 0.2 % of the reorders on 2 lanes and 5-20 % on 4 and 8.
- `harness/recount.py` re-read every raw requester log, made order a measured value and replayed each search on the
  recorded runs. The as-run files are kept (`runs-*-as-run.csv`, `points-*-as-run.csv`).
- **2 lanes:** every failure there involved a loss, so the replayed searches end where they did.
- **4 and 8 lanes:** those searches had stepped down on ORDER to 3.5-5.25 Mpps and never probed the loss edge. Their
  lossless max is the highest rate the descending first ladder passed: one run each, marked incomplete.
- **Notes written during the campaign were wrong:** "0.4-2.3 per million at 20 Mpps on 2 lanes" was the ≥ 3 count.
  The total is 400-900 per million. The first try's "one per million" rule (`order-1ppm/`) had the same flaw.

### Max throughput (E1, 128 B; E2, the trace's sizes)

| | stride | mu_sq | RSS |
|---|---|---|---|
| **2 cores, 128 B**: lossless max, Mpps | 19.25 | 20.75 | **21.75** |
| busy cycles per packet there (CPU ≈ 98-99.5 %) | 248 | 229 | 217 |
| flow reorders per million there | 394 | 900 | 0 |
| **2 cores, the trace's sizes**: lossless max | 18.7 | 19.75 | **21.75** |
| flow reorders per million there | 2,132 | 2,441 | 0 |
| **4 cores, 128 B**: lossless max | 33 * | 32 * | 33 |
| the DUT's own lossless max (requester ignored) | ≥ 36 (99 % CPU, not run higher) | 38 (RX lost at 40) | 36.3-39.6 (RX lost at 44.5) |
| **8 cores, 128 B**: lossless max | 32 * | 32 * | 33 |
| the DUT's own lossless max | 40 (TX refused at 42) | 34 (TX refused from 36) | ≥ 50.7 (the generator) |
| flow reorders per million at 32-33 Mpps, 4 / 8 cores | 27,634 / 38,130 | 26,899 / 37,890 | 0 / 0 |

\* One run, search incomplete. Above 33 Mpps the requester's NIC misses responses with the trace (its RX side,
which tracks 9.78 M flows), so at 4 and 8 cores every case stops at the generator's receiver. The DUT's own counters
(nothing refused, lost or stranded) go further, as the second rows show. Isolated DUT losses below those rates:
- mu_sq 1x4: one run at 20 Mpps, 3,786 lost;
- stride 1x8: one run at 18 Mpps, stranded;
- RSS4: one of two runs at 39.6 Mpps, 151 lost.

- **2 cores (NAT on 655 K destinations; the cores are the limit).** RSS is ahead, and stride gets 0.93 of mu_sq:
  - RSS carries 1.05 × mu_sq and 1.13 × stride at 128 B, 1.10 × and 1.16 × at the trace's sizes.
  - Per packet, stride costs 19 cycles more than mu_sq, and mu_sq 12 more than RSS.
  - RSS's busiest core gets 52.9 % of the packets (26.8 % of 4, 14.3 % of 8): the trace's heaviest flow is 2.3 % of
    it, and the imbalance costs RSS little.
- **8 cores.** One 8-lane mu_sq ring stops sending at about 34 Mpps (refusals from 36). The stride shared SQ goes to
  40.
- **Under overload (2 cores, 1.05-1.5 × the max, 2 runs each).**
  - RSS goes on rising to 29.9 Mpps at 1.5 ×. mu_sq levels at 25.3, stride at 23.0.
  - RSS loses packets at RX but never reorders or strands.
  - stride and mu_sq: once a loss puts the lanes out of step, 25-30 % of the responses are reordered (max back
    500-960), and 1,700-3,400 packets are stranded at the end.

### Order with nothing lost

Flow reorders per million responses, E1 (128 B), the mean of the lossless runs at each rate (`Order vs rate` sheet,
panel B of `plot.png`):

| Offered, Mpps | 2 | 5 | 10 | 20 | 30 | 32-33 |
|---|---|---|---|---|---|---|
| stride 1x2 / mu_sq 1x2 | 0 / 0 (Phase 2 smoke) | | | 394-594 / 900 (at 19-21) | | |
| stride 1x4 | | 124 | 1,362 | 13,961 | 25,285 | 27,634 |
| mu_sq 1x4 | 6 | 363 | 2,460 | (18: 12,264) | 25,370 | 26,899 |
| stride 1x8 | (4: 11) | 21 | 1,063 | 11,944 | 29,168 | 38,130 |
| mu_sq 1x8 | 3 | 178 | 1,761 | 12,842 | 28,899 | 37,890 |
| RSS 2, 4, 8 | 0 | 0 | 0 | 0 | 0 | 0 |

- **Without any loss**, stride and mu_sq reorder packets within flows, and the share grows steeply with the rate:
  - 2 lanes: about 0.04-0.09 % at 19-21 Mpps;
  - 4 and 8 lanes: 1.2-1.4 % at 20 Mpps and 2.7-3.8 % at 32 Mpps.
  - stride and mu_sq are alike. Near 20 Mpps, 4 lanes reorder 15-25 × as much as 2 lanes.
- **The displacements are short.** Every loss-free run's max back is 3-26 packets of the flow. The share 3 or more
  back is about 0.2 % of the reorders on 2 lanes, 2-8 % on 4 and 10-23 % on 8.
- **At the trace's sizes**, 2 lanes reorder 2.7-5.4 × more than at 128 B at about the same packet rate: 2,100-2,500
  per million at 19-20 Mpps. 4 lanes reorder 1.2-1.8 × as much as at 128 B.
- **RSS never reorders**: 0 in all its runs, overload and drops included.
- **What the evidence says about the cause.**
  - RSS's zero means the path keeps each flow's own order.
  - Finding 35 found the rings exact with synthetic traffic.
  - So the likely cause is the order between flows: the trace's packets reach the DUT's queues not in SN order. A
    lane's packets then shift by a row, and two packets of one flow less than a row apart change places.
  - nf-transit (2026-11-05, `order-issue/`) measured the same kind of disorder on arrival at the DUT: an SA whose
    packets vary their addresses loses SN order before the DUT software, more with the rate.
  - Not measured here: the arrival order at each lane. The NIC decap removes the SN before the app can check it.

### NAT drops and the slot skip (E3)

| Dropped (% of packets) | 0.002 | 0.03 | 0.5 | 8 |
|---|---|---|---|---|
| stride 1x2, skip / no skip: flow reorders % | 0.025 / 14.0 | 0.024 / 22.5 | 0.024 / 23.3 | **30.5** / 30.0 |
| mu_sq 1x2, skip / no skip | 0.039 / 15.8 | 0.039 / 17.9 | 0.039 / 26.2 | 0.034 / 27.2 |
| stranded at the end, stride / mu_sq, no skip | 48 / 12 | 227 / 334 | 524 / 384 | 3,029 / 3,242 |
| stride 1x4 (4.73 Mpps), skip / no skip | 0.010 / 16.2 | 0.009 / 18.9 | 0.009 / 39.0 | 0.009 / 42.2 |
| mu_sq 1x4 (3.15 Mpps), skip / no skip | 0.005 / 8.0 | 0.005 / 14.1 | 0.005 / 34.4 | 0.005 / 40.5 |
| stranded, stride / mu_sq 1x4, no skip | 74 / 54 | 128 / 603 | 6,734 / 9,721 | 8,053 / 11,868 |
| RSS 2 / 4 cores | 0 | 0 | 0 | 0 |

- **With the slot skip**, NAT drops cost nothing in order. The reorders stay at the no-drop level for the rate (0.02-0.04 %
  on 2 lanes at 17-19 Mpps, 0.005-0.01 % on 4 lanes at 3-5 Mpps), and nothing is stranded, from 0.002 % to 8 % of the
  packets dropped.
- **One exception: stride 1x2 at 8 % drops.**
  - 120,372 skips were refused on one core, with 1.32 M TX refusals and 1.57 M RX lost at 99.9 % CPU.
  - The lanes left step: 30 % reordered, 2,798 stranded.
  - The same run without the skip lost only 10 at RX, so the skips themselves likely cost the CPU. A skip is one
    claim + publish on the shared SQ for each run of holes, and at 8 % holes a 32-packet burst splits into several
    runs.
  - mu_sq's skip writes NOPs in its own lane and passed at 99.5 %.
  - The burst-with-holes form planned at first (one claim per burst) would avoid this.
- **Without the skip**, the lanes leave step from the first drop:
  - the smallest share already reorders 8-16 % of the responses;
  - 0.5-8 % drops reorder 23-42 % and strand 384-11,868.
- **RSS** just drops; it loses nothing else. Two of its runs at 0.9 × lost a few hundred to 6 K at RX (88-98 % CPU).

### Host notes from that evening

- **Firmware reset at 21:00.**
  - SQ numbers had reached 0x7CC1. The reset ran with the user's go-ahead while michlpd had only an interactive
    Claude session and no VF.
  - Afterwards the port's permanent MAC reads 00:00:00:00:00:01 (port 0: 00:00:00:00:00:00). The firmware version is
    unchanged (82.48.455) and nothing was flashed.
  - The DUT runs promiscuous, so traffic is unaffected. Earlier resets were not checked for this.
- **LDAP stalls.**
  - Every sudo and ssh login goes through nss_ldap. With the LDAP server unreachable, a call took up to 30 s (sudo)
    or 10 s (ssh), which stalled the first relaunch (`campaign-ldap-stall.out`).
  - The harness now reads the port counters without sudo (`ethtool -S` needs none here) and keeps one multiplexed
    SSH connection to danger50.

### What would come next

1. Localise the disorder:
   - add a diagnostic copy of the full SN into the metadata (it costs CQE compression), or run `--esp-decap none` with
     `--rx-sn-check` on a TCP/UDP-free path;
   - count each lane's arrival order with the trace at 5-30 Mpps on 2 and 4 lanes.
2. A burst-with-holes skip for the shared SQ (one claim per burst).
3. A lossless search at 4 and 8 lanes needs a requester that receives more than 33 Mpps with the trace.
