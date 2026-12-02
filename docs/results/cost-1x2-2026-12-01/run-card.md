# Test request and run card: what a packet costs on mu_sq 1x2, sw-sq 1x2 and RSS 1 (2026-12-01)

Shown to the user before any host was touched; the run starts on their "go". The request: "a thorough comparison
test between MUSQ1x2, SWSQ1x2, and RSS1 ... cover all cases examined above. Show the real cost of SWSQ
synchronization, MUSQ cost, RSS1 cost ... test with 0 ns work (no synthetic work) and then with real work".

## The request in the template (A-H)

**A. Purpose and control**
- Question: with one flow, where the cores are the limit, what does a packet cost on RSS with one core and on one
  group of two lanes, once as mu_sq and once as sw-sq; how much of sw-sq's cost is its synchronisation and how much of
  mu_sq's is the ring; and how do those costs weigh without work and through real network functions?
- Decision it informs: the wording of the mu_sq / sw-sq / RSS comparison (findings, README, later the paper).
- Mode: full run. Confirm before run: yes.
- Time budget: **about 2.3 h** (522 runs at 14.5 s and one or two firmware resets), which is over the 2 h mark of
  the template. A core of about 1.2 h is marked below; the rest can be dropped at the "go".
- Stop and ask if: the smoke fails, a harness bug would change results, a host problem, anything outside this card.
- Allowed changes: harness only; nothing in `src/` or in a PMD tree, no rebuild. One host change on danger51, as in
  finding 67: MSR 0x1A4 on the lane CPUs is written for block X (both L2 prefetchers off) and written back.
- Firmware reset: gated (default); one or two are expected (highest SQ number 0x2403).
- Host restore: none needed (preflight 09:33: both hosts ready, up since 2026-11-30 18:13, nothing running).

**B. Cases** (DUT danger51; `MUSQ_BUILD=o3el`, 1 packet a WQE, accumulate mode, `--rxd 1024`, main lcore 18)

| id | design | layout | lcores | options |
|---|---|---|---|---|
| rss1 | RSS | 1 core | 20 | `--doca-mode none --musq-group 0 --txd 4096` |
| musq1x2 | mu_sq | 1 group x 2 lanes | 20,22 | `--doca-mode esp_rr --musq-groups 1 --txd 8192 --devargs mu_sq_comp_n=128 --esp-decap nic --elastic --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300 --sn-source mac --elastic-start 2` (the configuration of record), no `--db-wqes` |
| musq1x2db | mu_sq | 1 group x 2 lanes | 20,22 | musq1x2 with `--db-wqes 128` |
| swsq1x2 | sw-sq, stride | 1 group x 2 lanes | 20,22 | musq1x2 with `--sw-sq 2 --sw-sq-stride` |
| musq1x2p, swsq1x2p, swsq1x2cp | mu_sq, sw-sq stride, sw-sq claims | 1 group x 2 lanes | 20,22 | the same in the plain responder loop (no `--elastic`, no recovery); claims cannot run with recovery |
| sw2k1, sw2k2 | sw-sq, claims (controls, not part of the comparison) | the same group of 2 lanes with 1 or both lanes fed | 20,22 | `--doca-mode none --sw-sq 2 --steer-src 1.1.1.1,1.1.1.2 --txd 8192 --devargs mu_sq_comp_n=128` |
| plain2k2 | plain SQs (control) | 2 SQs, both fed | 20,22 | `--doca-mode none --musq-group 0 --steer-src 1.1.1.1,1.1.1.2 --txd 4096` |

- Bursts (RX and TX): 32; also 8 and 64 where listed in D.
- Work: `w0` = `--work header` with 0 us asked (no synthetic work; the header is read so that the requester can match
  its responses); `nat` = `--nf nat`, `lb` = `--nf lb`, both with `--nf-pop-file heavy1-nat-2026-11-13/nat-table.dst`
  and `--work header`, as findings 38-66.
- Fairness: per flow. RSS gives the flow one core, the rings give it two; every table also shows Mpps per core.

**C. Traffic** (requester danger50, 8 lcores, 128 B at the application, 2.2.2.2, 16 connections a source
(`--sport 1025-1040`, `--rx-steer rss`), warm-up 1 s + 7 s)
- rss1, sw2k1: plain UDP from 1.1.1.1. sw2k2, plain2k2: plain UDP from 1.1.1.1 and 1.1.1.2, one source a queue.
- The ring cases: the same packet inside ESP by the requester's NIC, one SA (1.1.1.1), 162 B on the wire.

**D. Load schedule**
- **S, strict maxima** (resolution 0.5 at >= 40 Mpps, 0.25 at >= 20, 0.1 below; ladder 4 x; 3 of 3), all
  prefetchers on. At each maximum: two counter runs and one `perf record` run; `perf c2c` where marked.
  - core: rss1, musq1x2, musq1x2db, swsq1x2 x w0, nat, lb at burst 32 (12 searches; perf c2c for rss1, musq1x2,
    swsq1x2 at w0 and nat); sw2k1, sw2k2, plain2k2 x w0, nat (6);
  - further: musq1x2p, swsq1x2p, swsq1x2cp x w0, nat (6); rss1, musq1x2, swsq1x2 at burst 8 x w0, nat (6); rss1 at
    burst 64 x w0, nat, lb (3).
- **X** (core): the maxima of rss1, musq1x2, swsq1x2 x w0, nat with both L2 prefetchers off (6 searches).
- **B** (further): fixed rates in the plain loop, rss1, musq1x2p, swsq1x2p, swsq1x2cp at bursts 8, 16, 32, 64 and 3
  and 8 Mpps a core, two runs a point (one per event set): the cost of a send pass, as finding 66's block N.
- **Z**: each design up without traffic, both event sets.

**E. Verdict:** the steady 1 s windows: TX refused, RX missed or NIC discards (> 2), late drops (> 2), GEN
(offered < 98 %). A fixed-rate run that fails is repeated once. Order: measured, not a gate.

**F. Recorded:** the defaults, and at every maximum and every fixed-rate point, on the active lane CPUs
(`perf stat` over the whole run, a packet):
- set A: demand requests for ownership answered "modified in another core", prefetches with that answer, modified
  lines the core gave up (`core_snoop_response.i_fwd_m`), locked loads (`mem_inst_retired.lock_loads`);
- set B: the demand requests again, data reads with that answer, HITM loads
  (`mem_load_l3_hit_retired.xsnp_fwd`), `core_snoop_response.s_fwd_m`.
- From `perf record` at the maximum: the share of the cores' cycles in the RX functions, the app with the network
  function, and the TX functions, and inside the TX burst the instruction classes of finding 66 (bitmap, `tail`,
  lock, shared loads); times the cycles a packet at the maximum this is the cost split per packet.

**G. Display:** workbook `docs/results/cost-1x2-2026-12-01.xlsx` (Summary, Maxima, Cost split, Counters, Controls,
Send pass, Prefetchers, Runs); bars of Mpps and of Mpps per core per work; stacked bars of cycles a packet by stage
per design and work; lines of cycles a packet against the burst; unique marker per line, the three designs in the
template's colours; `plot.png`, `plot-detail.png`; chat summary: one table and 3-5 bullets. Compared against
findings 54, 65, 66, 67.

**H. Write-up:** `docs/results/cost-1x2-2026-12-01/` (README, raw/, harness/), finding 68, memory. No commit.

## Run card

1. **Cases.** 26 command-line shapes, DUT and requester, in `dry.txt` (`harness/cost.py dry`): 52 of 52
   `--dry-run` rc 0.
2. **Schedule** (`harness/cost.py plan`), in this order:

   | Step | Runs | What |
   |---|---|---|
   | smoke | 15 | one run per shape family at 3 Mpps a core, among them one with both L2 prefetchers off; stops at the first failure |
   | Z | 8 | idle baselines |
   | S core | ~210 | 18 searches with their counter and sampled runs |
   | S further | ~165 | 15 searches with their counter and sampled runs |
   | X | ~66 | 6 searches with both L2 prefetchers off |
   | B | 64 | fixed rates, bursts 8-64 |

   About 522 runs, 2.1 h at 14.5 s a run, with the firmware resets about 2.3 h; no run starts after start + 2 h 40.
   Searches start from the known or estimated maxima (Mpps): rss1 30 / 17.7 / 25 (w0 / nat / lb), musq1x2
   40 / 24.5 / 34, swsq1x2 34 / 21.5 / 29, sw2k1 24 / 15.5, sw2k2 36 / 23, plain2k2 58 / 35.
3. **Verdict.** As E. Recorded only: order, RTT, whole-run losses. The sampled runs (`perf record`, `perf c2c`)
   are not judged: perf's start under traffic costs them packets (finding 66).
4. **Checks first.**
   - Preflight (09:33, read only): builds current, sources equal on both hosts, firmware healthy, host state as
     restored on 2026-11-30, nothing running, no VF, michlpd idle, both event sets counted 100 % of the time, no
     kernel lockdown.
   - Smoke pass conditions: lossless; the right cores receive (one for rss1 and sw2k1); the requester matches its
     requests; 0 flow reorders for mu_sq and sw-sq stride; NF without misses and with cycles counted; the elastic
     cases on their 2 cores without an error; every perf event counted 100 % of the time; MSR 0x1A4 reads back the
     setting after each run and its starting value at the end.
5. **Outputs.** As G and H; `runs.csv`, `points.csv`, `raw/`.
6. **Deviations from the template and from earlier decisions.**
   - a. The three main ring cases are in the configuration of record (decision C3(a)); the plain-loop cases, the
     controls and block B are not, to tie the result to findings 66 and 67 and to give claims a place.
   - b. mu_sq runs without `--db-wqes 128` as the like-for-like case; `musq1x2db` is the configuration of record's
     setting.
   - c. rss1 runs at burst 32 like the rings; its usual burst of 64 is a further point.
   - d. "0 ns work" is `--work header` with 0 us, not `--work fixed:0`: no spin either way, and the requester can
     match, check order and measure RTT.
   - e. "Real work" is NAT and LB with the 8-destination table of findings 38-66 (one destination sent, so the
     lookups hit a warm entry). A table of a million destinations (the template's default) would cost more per
     packet and is not in this run.
   - f. Without work a mu_sq ring of two lanes may stop at the ring's TX (about 43-46 Mpps) before its cores are
     full; the verdict (TX refused or RX missed) and the busy share say which, and the table marks it.
   - g. sw2k1 / sw2k2 / plain2k2 use claims placement and plain UDP (the template: stride, ESP): only so can one of
     the two queues be fed alone, which is what separates the send path's own cost from the sharing.
   - h. The host change of A (MSR 0x1A4 for block X, restored), as in finding 67.

## Agreed and done during the run (2026-12-01)

- **09:43 "go without the controls".** The user first corrected the wording: both designs are compared as one group
  of two lanes (the cases already were; the table of B now says so). The controls sw2k1, sw2k2 and plain2k2 are left
  out of the smoke, of block Z and of block S: 27 searches in S, 6 in X, block B unchanged; about 450 runs. No run
  starts after 12:23.
- **11:33 end of the run.** 482 runs (smoke 12, Z 6, S 337, X 63, B 64), 09:43-11:33; the card estimated about 450
  runs and 2.3 h. All 33 searches found a strict maximum; all 64 fixed-rate runs passed without a repeat. No
  firmware reset was needed (SQ numbers 0x2403 at the smoke, 0x5f39 at the end: the next campaign with rings needs
  the gated reset). MSR 0x1A4 reads 0x0 on all lane CPUs; nothing is left running on either host.
- **Not asked about during the run; none changes a number of the agreed spec:**
  - Three of the 66 counter runs at a maximum lost packets (rss1 NAT set B: 14 in the steady windows; swsq1x2cp NAT
    set A: 0.4 %; swsq1x2 no work, L2 prefetchers off, set A: 2 %). The card did not say what to do with a failed
    counter run; they are kept, their counters are per received packet, and the write-up names them.
  - The plain-loop maxima are throughput without order (the lanes lose their step on the packets lost while a run
    starts). The card had order as "measured, not a gate"; the write-up marks these points.
  - Workbook sheets against G: Counters and Prefetchers are columns and rows of Maxima and of Settings; Controls
    does not exist (the controls were left out); Mpps, Compare, Settings, Send pass fit and Idle were added.
  - Analysis: the NF stage is taken from the profile by symbol (it agrees with the app's NF counter within 2
    cycles); the Settings table uses the app's busy cycles a packet so that the one point that is not core-limited
    (mu_sq plain loop without work, the ring's TX) is not overstated; the cost a send pass at the maxima uses
    sw-sq's own count of send passes.
  - No comparison against finding 54 (it needed the controls).
  - Beyond H: one sentence in the project README's `--sw-sq` paragraph and one pointer line each under findings 66
    and 67 refer to finding 68.
- **After the run: "The most important thing is order of the TX. If packets are out of order - regard that as
  failure."** Applied to the recorded runs, nothing rerun (README, section "Order"): the 27 maxima of RSS and of the
  rings in the configuration of record stand (0 responses out of order in all 313 judged runs; 0 guard trips,
  rebases and late drops in all 188 ring runs); the six plain-loop points fail and are no longer given as
  throughput. E of this card ("Order: measured, not a gate") is superseded by that rule, and the template's default
  for order is now "gate at 0".
