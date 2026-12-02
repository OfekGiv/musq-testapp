# Where is the ESP receive ceiling of 4 mu_sq rings? (2026-11-27)

Finding 64 in [docs/musq-investigation.md](../../musq-investigation.md). Workbook:
[esp-ceiling-2026-11-27.xlsx](../esp-ceiling-2026-11-27.xlsx) (Summary: the maxima; Load: forwarded, NIC discards
and CPU against offered, with native charts; Runs).

Harness:
- [harness/ec.py](harness/ec.py): finding 63's `pf.py` with these cases, one ladder for all, and the smoke checks
  below;
- [harness/build_xlsx.py](harness/build_xlsx.py): the workbook and the plot.

Data:
- `run-card.md`: the request and run card, shown before the "go";
- `dry.txt`: 6 forms, 12 dry runs, all rc 0;
- `runs.csv`, `raw/` (43 MB), `run.out` and `ec.log`;
- `builds.txt`: the same binaries as findings 61-63.

![Forwarded and NIC buffer discards against offered](plot.png)

## Question

Finding 63's 4 mu_sq rings with 4 SAs stop at 69.0-69.2 Mpps on NIC receive-buffer discards, whatever the work, with
the 16 cores 41-50 % busy. Which stage of the NIC's chain sets that ceiling? And does RSS on the same encrypted
traffic hit it too? If it does, finding 63's 4-flow loss to RSS comes from the ESP path, not from mu_sq.

## Answer

| Case | NIC chain | Max (Mpps) | What stops it |
|---|---|---|---|
| mac | SN-bit copy, decrypt, ESP decap, hash, buckets, SN round robin; plus the SN copy into the MAC (finding 63) | 68 | RX: NIC discards; forwards 69.0 at 70-72 |
| nosn | the same without the SN copy into the MAC | 68 | RX: NIC discards; forwards 69.3-69.4 |
| keep | the same as nosn without the ESP decap | **86** | TX: the 4 rings refuse at 88 (85.4-85.8 forwarded) |
| none | no decryption and no decap | **86** | TX, as keep |
| rssi4 | decrypt and ESP decap, then RSS on the inner flows (no SN copy, no groups); 4 cores, LB | **90** | its cores (97 % busy at 92) and the generator |

The first four cases run with no NF and no work; rssi4 runs LB with `--work header`. "Max" is the highest rate where
both runs passed the steady rule. No case reordered a connection; only rssi4 was checked, the rest has no order
check (deviation b).

- **The ceiling is the ESP decap in front of mu_sq's steering.**
  - Take the decap out (keep) and the same 4 rings, decrypting the same 4 SAs, carry 86 Mpps with no discard until
    their TX side refuses at 88. That is 25 % above the ceiling.
  - Take the decryption out as well (none) and nothing changes: decrypting costs the rings nothing.
  - The decap alone costs them 17-18 Mpps.
- **The decap is not slow by itself.**
  - rssi4 runs the identical chain: the same decrypt, syndrome check and decap pipes, then RSS instead of the steering.
    It carries 90 Mpps of the same 4 SAs without a discard; what stops it is its 4 cores.
  - Finding 61's inner RSS reached 80 with 2 SAs (generator).
  - So the discards need the decap together with what esp_rr puts around it. That is the SN-bit copy at the chain's
    root (esp_rr only) and the hash, bucket and round-robin pipes after it, which match on the headers that the decap
    has just rewritten.
  - With 2 groups the same chain passed 72-74 (finding 63), with 4 groups 69, so the ceiling falls as groups are
    added. Which part of that combination costs the NIC its rate is not settled by this test.
- **The SN copy into the MAC costs almost nothing:** nosn forwards 69.3-69.4 at 70-72, mac 68.9-69.0.
- **For finding 63's per-flow question:**
  - RSS is not ahead because it was given plain UDP. On the same encrypted traffic it carries even more: 90 with
    LB, or 22.5 a flow on one core at 97 %.
  - Without the decap ceiling the 4 rings would carry 86, 21.5 a flow:
    - about 1.2 times an RSS core with NAT (18);
    - level with LB (22.5);
    - more, the heavier the work.
  - `--esp-decap app` (the lane strips ESP itself) avoids the NIC decap, at 43-45 cycles a packet (finding 55).

**Other observations:**
- **Generator:** with 8 lcores the ESP form reached 88-90 Mpps, above the 76-78 the run card assumed (deviation g).
- **rssi4 at 80-90 Mpps:**
  - the requester matched only 44-49 % of the responses, so the order check is a sample;
  - p50 RTT was 0.86-0.90 ms, from the requester's RX queues;
  - each run lost 43-261 packets at the start, so no whole run above 76 was clean.
- **keep at 86:** the second run lost 0.4 M packets in its first second (TX refusals and RX). Its steady windows
  were clean.
- **nosn without recovery:** past the ceiling it strands 3-11 k packets at the end of a run (whole-run DROP). A lost
  packet leaves a hole in a ring that places by fill count.

## Setup

- **Hosts and build:** as finding 63. DUT danger51 (ConnectX-9, firmware 82.48.0455), requester danger50.
  `MUSQ_BUILD=o3el`, 1 packet a WQE, the binaries of `builds.txt`.
- **mu_sq cases:** 4 groups x 4 lanes on 0,2..30, main 31, every group on 4 cores from the start (no policy).
  - Every line: `--doca-mode esp_rr --musq-groups 4 --group-hash src --pkts-per-wqe 1 --rxd 1024 --txd 16384
    --devargs mu_sq_comp_n=128 --db-wqes 128 --hash-probe 1.1.1.1+16:2.2.2.2 --buckets 64 --elastic --elastic-start
    4,4,4,4 --work fixed:0`.
  - mac adds `--sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300 --esp-decap nic --sn-source mac`.
  - nosn adds `--esp-decap nic`.
  - keep and none add the recovery options and `--esp-decap keep` / `none`, and read the SN from the ESP header.
- **rssi4:** `--lcores 0,2,4,6 --doca-mode esp_rss --musq-group 0 --pkts-per-wqe 1 --rxd 1024 --txd 4096 --rx-burst 64
  --tx-burst 64 --esp-decap nic --nf lb --nf-pop-file heavy1-nat-2026-11-13/nat-table.dst --work header`, main 31.
  Its smoke put the 4 flows on 4 cores (0.250 each), so rssi16 was not needed.
- **Traffic:** finding 63's H4 lines. Requester 8 lcores 2-16, sources 1.1.1.3, .7, .1 and .2 (groups 0-3), one SA
  a source, encrypted by the requester's NIC, 128 B (162 B on the wire), sport 1025 -> 12345, 2.2.2.2, warmup 1 s,
  duration 7 s.

## Method

- **Ladder:** from 60 by 4 Mpps for every case, 2 runs a rate, until both runs fail or the generator falls short;
  then 2 runs half a step below the first failing rate (70 or 86, or 90 for rssi4). No isolated failure needed a
  rerun.
- **Verdict:** steady 1 s windows, as finding 63. A run fails on a TX refusal, an RX miss or NIC buffer discard
  (> 2), a late drop (> 2), or an offered rate below 98 % of the target (GEN).
- **Smoke and run:** 5 smoke runs at 3 Mpps (10:31-10:33), then 76 runs (10:35-10:55), 81 in all. No firmware
  reset was needed (SQN 0x4b23 at the start).

## Deviations (all on the run card or agreed)

- **a.** The mu_sq cases run without NF or work, since keep and none leave ESP on the packet. mac is the control: it
  stops at 69 as with NAT and LB in finding 63.
- **b.** No order check on the w0 cases: the requester matches only `--work header` responses.
- **c.** nosn runs without `--sn-recovery`.
- **d.** rssi16 fallback: not needed.
- **e.** No NAT block for rssi4.
- **f.** One ladder (60 + 4) for every case.
- **g.** The run card expected the generator to stop at 76-78. It reached 88-90, so keep, none and rssi4 have
  maxima of their own.
- **h. Agreed during the run (10:35):** two smoke checks new in this harness were wrong and were fixed.
  - The w0 return check compared the requester's "Req sent" with the DUT NIC's TX count, which includes the 1 s
    warmup. It now uses the requester's "Non-response RX".
  - nosn's core count is read from the DUT's summary line, since the per-group lines need `--sn-recovery`.

  All 5 smoke runs pass when judged again with the fixed checks. No measured number changed.

## Open

- Which part of esp_rr's steering after the decap costs the NIC its rate: the SN-bit copy at the root, the hash
  pipe on the rewritten IPv4 header, or the number of groups' pipes. One test would separate them: esp_rr with decap
  and 1, 2 and 4 groups at the same total rate; esp_rss with the SN-bit copy at its root would need a switch in the
  pipelines SDK (prom-dpdk, not changed unasked).
- The practical way around the ceiling: `--esp-decap app` with NAT and LB, for finding 63's per-flow comparison
  without the NIC decap.
