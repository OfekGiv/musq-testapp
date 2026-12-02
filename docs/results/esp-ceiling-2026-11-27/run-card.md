# Test request and run card: where is the ESP receive ceiling of 4 mu_sq rings? (2026-11-27)

Shown to the user before any host was touched; the run starts on their "go".

## The request in the template (A-H)

**A. Purpose and control**
- Question: finding 63's 4 rings with 4 SAs stop at 69.0-69.2 Mpps on NIC receive-buffer discards, with the cores
  41-50 % busy. Which stage of the NIC's chain sets that ceiling? And does RSS on the same encrypted traffic (RSS on
  the inner flows behind the decryption) hit it too, i.e. is finding 63's 4-flow loss to RSS the ESP path's?
- Mode: full run. Confirm before run: yes.
- Time budget: about 16 minutes; no run starts after start + 25 min (`--until`).
- Stop and ask if: the smoke fails (except the rssi4 placement fallback in B), a harness bug, a host problem,
  anything the spec does not cover (default).
- Allowed changes: none. Firmware reset: gated (default), at most one. Host restore: none needed (preflight 10:27:
  both ready).

**B. Cases** (DUT danger51; `MUSQ_BUILD=o3el`, 1 packet a WQE)

The mu_sq cases are 4 groups x 4 lanes on 0,2..30, main 31, every group on 4 cores from the start (no policy), with
`--doca-mode esp_rr --musq-groups 4 --group-hash src --rxd 1024 --txd 16384 --devargs mu_sq_comp_n=128 --db-wqes 128
--hash-probe 1.1.1.1+16:2.2.2.2 --buckets 64 --elastic --elastic-start 4,4,4,4`. Each takes one stage out of the
NIC's chain:

| id | NIC chain | options beyond the common ones |
|---|---|---|
| mac | decrypt + SN/SPI copy into the MAC + decap + hash + buckets + SN round robin (finding 63) | `--sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300 --esp-decap nic --sn-source mac` |
| nosn | the same without the copy into the MAC | `--esp-decap nic` (no recovery: the lanes place by fill count) |
| keep | decrypt only: no decap pipe, no copy into the MAC | `--sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300 --esp-decap keep` |
| none | no decryption at all | `--sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300 --esp-decap none` |
| rssi4 | decrypt + decap + RSS on the inner flows, no SN steering | `--lcores 0,2,4,6 --doca-mode esp_rss --musq-group 0 --rxd 1024 --txd 4096 --rx-burst 64 --tx-burst 64 --esp-decap nic` |

- If rssi4's smoke puts two flows on one core (the inner hash of single connections has never been run), rssi16
  (the same on all 16 cores) replaces it.
- Work: the mu_sq cases `--work fixed:0` and no NF (`keep` and `none` leave ESP on the packet, so neither NAT nor LB
  can run there). rssi4 `--nf lb --nf-pop-file heavy1-nat-2026-11-13/nat-table.dst --work header`: an LB core
  carries 26 Mpps, so its 4 cores have room above the ceiling.

**C. Traffic** (requester danger50): finding 63's H4 lines unchanged. 8 lcores 2-16, sources 1.1.1.3, .7, .1, .2
(groups 0-3), one SA a source, encrypted by the requester's NIC, 162 B on the wire, sport 1025 -> 12345, 2.2.2.2.

**D. Load schedule:** per case 60, 64, 68 … by 4 Mpps, 2 runs a rate, until both fail or the generator falls short
(about 76-78 with 8 lcores); 2 runs half a step below the first failing rate; one rerun of an isolated failure. No
overload points.

**E. Verdict:** as finding 63. A run fails on any of these in the steady 1 s windows: TX refused, RX missed or NIC
discards (> 2), late drops (> 2), GEN.

How to read it:

| Outcome | Where the ceiling is |
|---|---|
| rssi4 also stops at about 69 | the decryption of 4 SAs; RSS on the same ESP traffic loses its lead over mu_sq |
| rssi4 passes, none passes, keep stops | the decryption together with the SN round robin |
| keep passes, nosn stops | the decap pipe |
| nosn passes, mac stops | the SN copy into the MAC |
| none stops too | the steering itself with 4 groups (hash, buckets, round robin), not ESP |

**F. Recorded:** as finding 63 (runs.csv, raw/), including the NIC's pipeline counters at shutdown.

**G. Display:**
- Workbook `docs/results/esp-ceiling-2026-11-27.xlsx`.
- `plot.png`: forwarded and NIC discards against offered, one line per case, a unique marker each.
- Chat summary: one table and 3-5 bullets.
- Compared with findings 25, 61 and 63.

**H. Write-up:** `docs/results/esp-ceiling-2026-11-27/` (README, raw/, harness/), finding 64, memory. No commit.

## Run card

1. **Cases.** All 6 forms (rssi16 included) in `dry.txt`, from `harness/ec.py dry`: DUT and requester `--dry-run`,
   12 of 12 rc 0. The resolved configs show `esp_decap=nic|keep` (none: no decap), `sn_recovery=on` (nosn: off),
   `work=fixed:0 nf=none` for the mu_sq cases, and `work=header nf=lb` for rssi4/16.
2. **Schedule.** Blocks H4-w0 (mac, none, keep, nosn, interleaved per rate) then H4-lb (rssi4).
   - About 60 runs (12 a case) and 5 smoke runs at about 14 s each: about 16 min.
   - With at most one firmware reset, about 19 min.
   - SQN: about 52 four-group starts at about 196 SQNs each, from 0x4703, so a reset is unlikely.
   - No run starts after start + 25 min.
3. **Verdict.** As in E.
4. **Checks first.**
   - Preflight: done at 10:27, both hosts ready, no instance running.
   - **Smoke:** each case once at 3 Mpps. Each run must show:
     - decap counted with no bad syndrome (none: no decap counted);
     - nothing lost;
     - the requester's count back (LB: all matched; w0: the DUT's NIC sent what the requester sent);
     - each flow in its own group (the hash probe as in C) or on its own core;
     - every group on its 4 cores.

     Otherwise the run stops and I report, except the rssi4 fallback in B.
5. **Outputs.** As in G and H.
6. **Deviations.**
   - **a.** The mu_sq cases run without NF or work. The ceiling did not depend on the work in finding 63 (NAT and
     LB both 69.0-69.2); `mac` reruns it as the control.
   - **b.** Order is not measured on the w0 cases: the requester matches only `--work header` responses. Order is
     not a gate.
   - **c.** nosn runs without `--sn-recovery`; keep and none read the SN from the ESP header.
   - **d.** rssi16 replaces rssi4 if its smoke shows two flows on one core.
   - **e.** No NAT block for rssi4: with NAT its 4 cores are the limit at 72, as for plain RSS 4. LB alone shows
     the NIC.
   - **f.** One ladder for every case (60 + 4), with no overload points.
   - **g.** Requester at 8 lcores as in finding 63, so the generator tops out at about 76-78. A stage that lifts the
     ceiling shows as "≥ 76", not as its own maximum.
