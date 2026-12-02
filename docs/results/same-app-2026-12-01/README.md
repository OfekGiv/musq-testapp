# The same app on RSS, on a mu_sq group and on a sw-sq group (2026-12-01)

Finding 71 of [docs/musq-investigation.md](../../musq-investigation.md). The request, the run card and what was
done during the run are in [run-card.md](run-card.md); the workbook is
[same-app-2026-12-01.xlsx](../same-app-2026-12-01.xlsx).

**The question.** The user: "I dont want to use elastic loop in the app anymore. Any elasticity shall be implemented
in the pmd (future steps). For now I want a real comparison of the same app, one time for RSS, one time for musq1x2
and one time for swsq1x2. The application doesnt need to know which pmd is used." So one application, its plain
loop `responder_loop`, the same loop options and the same PMD library, run three times on one flow: on RSS with one
core, on a mu_sq group of two lanes and on a sw-sq group of two lanes, where the PMD keeps the flow's order
(findings 69 and 70). What does the flow get, and where do a core's cycles go?

## Result in short

Strict maxima (3 of 3), one flow, burst 32. Every point stops on RX loss with its cores 98-100 % busy; every run
is in order.

| Work | RSS, 1 core | mu_sq 1x2 | sw-sq 1x2 | mu_sq / RSS, a flow | sw-sq / RSS, a flow | sw-sq / mu_sq | mu_sq / RSS, a core | sw-sq / RSS, a core |
|---|---|---|---|---|---|---|---|---|
| no work | 31.5 Mpps | 40.0 | 33.25 | 1.27 | 1.06 | 0.83 | 0.63 | 0.53 |
| NAT | 16.4 | 26.0 | 22.75 | 1.59 | 1.39 | 0.88 | 0.79 | 0.69 |
| LB | 23.5 | 34.0 | 28.75 | 1.45 | 1.22 | 0.85 | 0.72 | 0.61 |

| Cycles a packet a core at the maximum | RSS | mu_sq | sw-sq | mu_sq - RSS | sw-sq - mu_sq |
|---|---|---|---|---|---|
| no work | 76.0 | 119.8 | 144.1 | +43.7 | +24.3 |
| NAT | 146.0 | 184.2 | 210.5 | +38.2 | +26.3 |
| LB | 101.9 | 140.9 | 166.6 | +39.0 | +25.7 |

- **The app costs the same in all three.** `responder_loop` takes 21.8-22.7 cycles a packet on the RSS core,
  22.8-24.1 on a mu_sq lane and 21.9-23.8 on a sw-sq lane; the app stage is 22.3-23.3, 24.1-24.7 and 22.5-24.4. The
  network function costs the same too (NAT 58-61, LB 19-24).
- **A mu_sq lane costs 38-44 cycles a packet over an RSS core, all of it in the PMD:** through NAT and LB 26-27 in
  TX (the mu_sq burst routine at one packet a WQE, 4.5 of them the placement by SN) and 15-18 in RX (14 of them the
  read of the SN).
- **sw-sq's synchronisation costs 24-26 cycles a packet over a mu_sq lane, all in TX:** the completion pass +8, the
  doorbell lock 6, the done bitmap 4, the rest of the burst routine +6-8; 0.21 locked instructions a packet and
  0.09-0.10 HITM loads, none on mu_sq or RSS. That is 12-17 % of the throughput.
- **Per flow two mu_sq cores carry 1.27 / 1.59 / 1.45 times one RSS core** (no work / NAT / LB), two sw-sq cores
  1.06 / 1.39 / 1.22 times. Per core RSS stays ahead: a mu_sq core carries 0.63-0.79 of an RSS core.
- **The burst size moves sw-sq most:** at burst 8 it carries 0.64-0.72 of mu_sq (92-95 cycles a packet more) and,
  without work, less than the one RSS core (18.9 against 20.75); at burst 64 it carries 0.90-0.91 of mu_sq (12-17
  cycles more). mu_sq is 1.23-1.71 times RSS at every burst.

![plot](plot.png)

## Setup

- DUT danger51, requester danger50, hosts as restored at 19:52 after the boot of 19:27. No rebuild, nothing in
  `src/` or in a PMD tree changed.
- **The same in all three cases:** the source; the loop (`responder_loop`, no `--elastic`); the PMD library
  (`MUSQ_BUILD=o3sn`); `--pkts-per-wqe 1 --rxd 1024 --rx-burst B --tx-burst B`, accumulate mode, main lcore 18; the
  work options. The binary of rss1 is the no-DOCA build of that source, the rings' the DOCA build.
- **What differs** (NIC steering and the PMD's Tx queue layout):
  - **rss1:** `--lcores 20 --doca-mode none --musq-group 0 --txd 4096`; the flow arrives as plain UDP.
  - **musq1x2:** `--lcores 20,22 --doca-mode esp_rr --musq-groups 1 --txd 8192 --devargs mu_sq_comp_n=128
    --esp-decap nic --sn-recovery pmd --sn-source pmd`; the flow arrives inside ESP by the requester's NIC, the
    DUT's NIC deals it to the two lanes by sequence number, decrypts and strips it; the PMD reads the SN in its Rx
    burst and places by it in its Tx burst (devargs `mu_sq_sn=1,mu_sq_sn_mac=1`).
  - **swsq1x2:** musq1x2 with `--sw-sq 2 --sw-sq-stride`.
- Work: **no work** = `--work header` with 0 us; **NAT** = `--nf nat`, **LB** = `--nf lb`, both with the
  8-destination table of findings 38-70 and `--work header`.
- Requester: 8 lcores, 128 B at the application, one flow of 16 connections (`--sport 1025-1040`,
  `--rx-steer rss`), warm-up 1 s + 7 s.
- Verdict: the steady 1 s windows: TX refused, RX missed or NIC discards (> 2), late drops (> 2, the PMD's count),
  GEN (offered < 98 %); a run with any response out of order fails. Strict search: resolution 0.5 at >= 40 Mpps,
  0.25 at >= 20, 0.1 below; 3 of 3. At each maximum two counter runs and one `perf record` run.
- Cycles a packet a core = TSC rate (2.395 GHz) / packets a second a core at the maximum; the stages are the
  shares of the lane cores' cycles in `perf record` times that.
- 215 runs, 20:53-21:42: smoke 9, block M 9 searches (burst 32, three works), block F 12 searches (bursts 8 and 64,
  no work and NAT). No firmware reset.

## Order

All 194 judged runs are in order: RSS 63, mu_sq 65 (18 of them overloaded), sw-sq 66 (22 overloaded). In the 131
ring runs the PMD dropped no packet as late or foreign and rebased nothing; lost packets became empty slots (360
thousand in the passing runs, 98 million in the overloaded ones); nothing was stranded at the end of a run.

## Where a core's cycles go (burst 32)

| Design, work | RX | app | NF | TX | other | all | `responder_loop` | the PMD's SN read | the PMD's placement |
|---|---|---|---|---|---|---|---|---|---|
| RSS, no work | 26.8 | 22.4 | - | 23.7 | 3.1 | 76.0 | 21.9 | - | - |
| mu_sq, no work | (45.0) | (40.2) | - | (34.2) | 0.3 | 119.8 | 22.8 | 14.1 | (22.4) |
| sw-sq, no work | 44.2 | 22.5 | - | 77.0 | 0.3 | 144.1 | 21.9 | 14.0 | 4.7 |
| RSS, NAT | 33.9 | 23.3 | 60.8 | 25.0 | 3.1 | 146.0 | 22.7 | - | - |
| mu_sq, NAT | 48.7 | 24.7 | 58.3 | 52.2 | 0.3 | 184.2 | 24.1 | 13.7 | 4.7 |
| sw-sq, NAT | 49.9 | 24.4 | 59.5 | 76.5 | 0.3 | 210.5 | 23.8 | 13.6 | 4.6 |
| RSS, LB | 28.6 | 22.3 | 23.5 | 24.4 | 3.0 | 101.9 | 21.8 | - | - |
| mu_sq, LB | 46.7 | 24.1 | 19.2 | 50.4 | 0.5 | 140.9 | 23.4 | 14.3 | 4.5 |
| sw-sq, LB | 46.4 | 24.0 | 19.9 | 76.0 | 0.3 | 166.6 | 23.2 | 13.5 | 4.3 |

- **mu_sq without work, in brackets, is not a cost of the app:** `responder_loop` is 22.8 cycles a packet there as
  everywhere. The other 15 in its app stage are `rte_pktmbuf_free`: the app freeing packets the ring refused, in a
  run in which the group had stopped forwarding (next section). Its total, 119.8, comes from the maxima; sw-sq
  without work shows what a clean split looks like.
- **The differences through NAT and LB:**

  | Cycles a packet a core | RX | app | NF | TX | all |
  |---|---|---|---|---|---|
  | mu_sq - RSS, NAT | +14.9 | +1.4 | -2.5 | +27.2 | +38.2 |
  | mu_sq - RSS, LB | +18.1 | +1.8 | -4.4 | +26.0 | +39.0 |
  | sw-sq - mu_sq, NAT | +1.2 | -0.3 | +1.2 | +24.3 | +26.3 |
  | sw-sq - mu_sq, LB | -0.3 | -0.1 | +0.8 | +25.6 | +25.7 |

- **TX by instruction kind** (NAT; LB the same within 2): RSS 22.2 in its burst routine and 2.8 in its completion
  handling; mu_sq 49.7 and 2.5; sw-sq 56.0 in the burst routine, 10.9 in the completion pass (it tries the lock and
  reads `comp_head`), 5.7 on the doorbell lock, 4.0 on the bitmap's `lock or`.
- **Counters a packet at the maxima:** locked loads sw-sq 0.210-0.214, the others 0; requests for ownership
  answered "modified in another core" mu_sq 0.31, sw-sq 0.29, RSS 0 (the L2 prefetchers on the ring's slots, finding
  67); HITM loads sw-sq 0.09-0.10, the others at most 0.003.

## After a disturbance: mu_sq without work stops forwarding

The `perf record` run at each maximum is not judged, because perf's start stalls each lane core for about 0.1 ms
and the RX queues overflow (finding 66). What happens after that loss differs:

| The sampled run at the maximum | offered | forwarded over the run | TX refused |
|---|---|---|---|
| mu_sq, no work, burst 32 | 40.0 Mpps | 18.9 (47 %) | 158 million |
| mu_sq, no work, burst 64 | 41.5 | 17.8 (43 %) | 156 million |
| sw-sq, no work, bursts 32 / 64 | 33.25 / 37.5 | 99.3 % / 98.1 % | 1.0 / 2.9 million |
| every other ring point (NAT, LB, burst 8) | 14.2-34.0 | 99.4-99.9 % | under 0.8 million |

- **mu_sq without work forwards nothing after the disturbance.** At 40 Mpps it ran clean for two seconds; perf's
  start cost 49 thousand packets; in that second it still sent 35.4 Mpps, and from the next second to the end of
  the run 0, with both cores busy: each lane dropped its 20 Mpps and posted 20 million empty slots a second.
- **Why:** the PMD places by SN, so every packet a lane drops needs an empty slot before the lane's next packet
  can go. The ring sends about 43.5 million slots a second (finding 68) and 40 million packets a second keep
  arriving, so there are 3.5 million slots a second to pay the gap back, while every burst that does not fit is
  dropped and adds to it. Below about 37.5 Mpps there is room and the group recovers within the second.
- **This is the overload guard that is missing in the PMD** (finding 47 described the collapse; the guard that
  ended it was in the app's elastic path, finding 47b). The maxima of mu_sq without work, 40.0 and 41.5 Mpps, hold
  for an undisturbed run (3 of 3 and both counter runs clean) and are not robust: one burst of loss ends them.

## The bursts

| Strict maximum, Mpps | RSS, 1 core | mu_sq 1x2 | sw-sq 1x2 | mu_sq / RSS | sw-sq / RSS | sw-sq / mu_sq | mu_sq - RSS, cycles | sw-sq - mu_sq, cycles |
|---|---|---|---|---|---|---|---|---|
| burst 8, no work | 20.75 | 29.75 | 18.9 | 1.43 | 0.91 | 0.64 | +45.6 | +92.4 |
| burst 32, no work | 31.5 | 40.0 | 33.25 | 1.27 | 1.06 | 0.83 | +43.7 | +24.3 |
| burst 64, no work | 33.75 | 41.5 | 37.5 | 1.23 | 1.11 | 0.90 | +44.5 | +12.3 |
| burst 8, NAT | 11.6 | 19.8 | 14.2 | 1.71 | 1.22 | 0.72 | +35.5 | +95.4 |
| burst 32, NAT | 16.4 | 26.0 | 22.75 | 1.59 | 1.39 | 0.88 | +38.2 | +26.3 |
| burst 64, NAT | 17.5 | 27.75 | 25.25 | 1.59 | 1.44 | 0.91 | +35.8 | +17.1 |

- **What a mu_sq lane costs over an RSS core does not depend on the burst** (35-46 cycles a packet at bursts of 8,
  32 and 64): it is per packet.
- **sw-sq's synchronisation is per send pass:** 92-95 cycles a packet at bursts of 8, 24-26 at 32, 12-17 at 64
  (0.65-0.68, 0.21 and 0.12-0.13 locked instructions a packet). At burst 64 sw-sq comes within 9-10 % of mu_sq.
- Without work at burst 64 mu_sq stops at 41.5 Mpps on its cores (99 % busy, RX loss), below the ring's TX limit of
  finding 68 (43.5).

![detail](plot-detail.png)

## The TX side by mechanism (added 2026-12-02, finding 73)

No new run: the perf-annotate samples of the send routines and of the completion pass that this campaign recorded at
its 21 maxima (`raw/rec_*_record.<function>.txt`), each instruction mapped to its source line and summed by mechanism.

- `harness/annotate_dbg.py <dir>` compiles the PMD's three send-path files again with their own flags plus `-g` into
  `<dir>` (nothing is installed); `MUSQ_DBG=<dir>` points the other scripts at it. The recorded disassembly and the
  objects' agree in all 6,113 instructions.
- `harness/annotate_attr.py <function> <case:work:burst> ...` prints the instructions side by side,
  `annotate_byfn.py` sums them by inlined function, `annotate_buckets.py` by mechanism;
  `annotate_buckets.py --json` writes `mechanisms.json`, which `build_xlsx_same.py` puts on the workbook's sheet
  "TX by mechanism". The sums equal the TX stage above within 0.5 cycles.

| sw-sq 1x2, NAT: cycles a send pass on the shared words | burst 8 | burst 32 | burst 64 |
|---|---|---|---|
| marking the slots done (`lock or`) | 106 | 108 | 162 |
| doorbell lock: test, take, work under it, release, re-check | 38 + 18 + 72 + 172 + 22 | 31 + 17 + 73 + 164 + 10 | 16 + 15 + 59 + 173 + 9 |
| completion pass: lock test, take, release, re-check | 108 + 19 + 32 + 87 | 136 + 22 + 63 + 63 | 117 + 25 + 84 + 40 |
| sum | 674 | 686 | 699 |
| locked instructions / fetched lines a pass | 5.4 / 2.8 | 6.8 / 2.8 | 8.0 / 3.1 |

About 690 cycles a send pass at every burst size, so 84 / 22 / 11 cycles a packet, plus 5-11 cycles a packet of plain
code (gathering the done bits in a loop, claim, reap). RSS and mu_sq run no locked instruction and share no word; a
mu_sq lane's TX cost over an RSS core is plain code (slot build 38.3 against 18.8, completion request, placement).
The reading is in finding 73.

## Against the earlier findings

- **Finding 70** (the same loop and PMD in an earlier run tonight): 40.0 / 26.0 / 33.75 and 33.25 / 22.5 / 28.75
  against 40.0 / 26.0 / 34.0 and 33.25 / 22.75 / 28.75 here; RSS 31.5 / 16.5 / 23.5 against 31.5 / 16.4 / 23.5,
  there on the o3el library, here on o3sn. Everything repeats within one step.
- **Finding 68** (the rings in the elastic loop with the recovery in the app): mu_sq 35.5 / 23.5 / 30.5 and sw-sq
  29.25 / 20.75 / 25.75. The same groups now carry 10-14 % more, and a lane's cost over an RSS core fell from 53-59
  cycles a packet to 38-44; sw-sq's cost over mu_sq from 27-29 to 24-26.

## Limits

- One flow, 128 B, one group of two lanes, one pair of hosts. NAT and LB look up one warm entry of an 8-destination
  table.
- The rings run without an overload guard, an idle pad and any run-time change of cores: those were in the app's
  elastic path, which is not used any more, and are not in the PMD yet. Within about 8 % of the ring's TX limit
  the placement by SN does not survive a burst of loss: mu_sq without work, section "After a disturbance".
- "The same app" is the same source, loop, options and PMD library; rss1's binary is the no-DOCA build, and the
  options that select the ring (`--doca-mode esp_rr`, `--sn-recovery pmd --sn-source pmd`, `--sw-sq`) configure
  the NIC and the PMD at start-up.
- RSS receives plain UDP, the rings ESP that the NIC decrypts and strips (the template's rule).
- 5 of the 42 counter runs at the maxima lost packets. For sw-sq without work at burst 8 both did (0.5 % and
  0.03 %): that maximum, 18.9, is clean in 3 of 5 runs and may be one step high.
- Through LB the requester's own receive side limits what it can match (finding 68): it matched 90-91 % of mu_sq's
  responses at 34 Mpps and 98 % of sw-sq's at 28.75. For those runs order rests on the PMD's counters for the rest.
- No split for mu_sq without work (above).

## Files

- `runs.csv` (215 runs), `points.csv` (21 maxima), `analysis.json`, `sameapp.log`, `run.out`, `smoke.out`,
  `dry.txt`, `raw/`.
- `harness/sameapp.py` (a layer over finding 68's `cost.py`), `harness/analyze_same.py`,
  `harness/build_xlsx_same.py`, `go.sh`.
- `plot.png`, `plot-detail.png`; workbook sheets Summary, Bursts, Maxima, Table, Runs, TX by mechanism.
- Added 2026-12-02 (finding 73): `mechanisms.json`, `harness/annotate_dbg.py`, `annotate_attr.py`,
  `annotate_byfn.py`, `annotate_buckets.py`.
