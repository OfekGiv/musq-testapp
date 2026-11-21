# NAT: the cells missing from the combined workbook (2026-11-15)

Question: the NAT tests (findings 37-41) were run as separate campaigns with different case sets, so the combined NAT
workbook (`../nat-combined-2026-11-15.xlsx`) had empty cells. This campaign measures them so that RSS2, the 2x2 cases
and the 2x4 cases share every chart, as in the LB workbook. The request followed `docs/test-request-template.md`; the
agreed deviations are listed at the end.

- **2 and 20 flows:** MUSQ2x2 and SWSQ2x2. RSS2, MUSQ2x4 and SWSQ2x4 come from `flows-nat-2026-11-14` (finding 40).
- **3 flows (2:1):** all five cases, measured again. `heavy3-nat-2026-11-10` (finding 37) predates the template's
  traffic rule: its RSS2 took ESP, its frames were 128 B on the wire, and it used 6 requester lcores and `--rxd 1024`.
  The 2x4 cases added alone would not have compared with it.
- **Real traffic:** MUSQ2x2 and SWSQ2x2, with finding 41's traffic. RSS2, MUSQ2x4 and SWSQ2x4 come from
  `trace2sa-nat-2026-11-14`.

## Setup

- **The network function:** `--nf nat`, as in findings 37-41.
  - Synthetic tests: `--nf-pop-file ../heavy1-nat-2026-11-13/nat-table.dst` (2.2.2.2 → 10.0.0.1 plus 7 fillers) and
    `--work header`.
  - Real traffic: the trace's 655,653 destinations (`../trace-nat-2026-11-07/trace/mawi-20261001.dst`) and `--work
    fixed:0`.
- **DUT** (danger51): -O3 build, 1 packet per WQE, main lcore 18. The case options are those of findings 38-42:

| Case | Cores | DUT options |
|---|---|---|
| RSS2 | 20,22 | `--doca-mode none --musq-group 0 --txd 4096 --rxd 1024 --rx-burst 64 --tx-burst 64` |
| MUSQ2x2 | 20,22 (group 0), 24,26 (group 1) | `--doca-mode esp_rr --musq-groups 2 --txd 8192 --rxd 4096 --devargs mu_sq_comp_n=128 --db-wqes 128 --esp-decap nic` |
| SWSQ2x2 | the same | the same with `--sw-sq 2 --sw-sq-stride`, without `--db-wqes` |
| MUSQ2x4 | 14,16,20,22 (group 0), 24,26,28,30 (group 1) | `--doca-mode esp_rr --musq-groups 2 --txd 16384 --rxd 2048 --devargs mu_sq_comp_n=128 --db-wqes 128 --esp-decap nic` |
| SWSQ2x4 | the same | the same with `--sw-sq 4 --sw-sq-stride`, without `--db-wqes` |

- **Traffic** (danger50, `harness/natfill.py`): 128 B at the application, destination 2.2.2.2, sport → dport 12345.
  - RSS2 gets plain UDP (128 B on the wire, `--rx-steer rss`).
  - The 2x cases get ESP with one NIC SA per source: 162 B on the wire, 128 B after the DUT NIC's decap.

| Test | Sources | sport | Requester lcores | Group hash | Expected busiest group / core |
|---|---|---|---|---|---|
| 2 flows | 1.1.1.3 (group 0), 1.1.1.2 (group 1) | 1025 | 8 | NIC default (as flows-nat) | 0.500 |
| 20 flows | the same | 1025-1034 | 8 | NIC default | 0.500 |
| 3 flows | 1.1.1.1, 1.1.1.2, 1.1.1.3 | 1025 | 12 | `--group-hash src` (as LB) | 0.667 (groups .1 .3 / .2; RSS2 cores .1 .2 / .3) |
| Real traffic | SA 1.1.1.1 (group 0) and SA 1.1.1.2 (group 1), split ABAAABAABBABBB over the lcores (50.0/50.0 % of the packets) | the trace's | 14 | `--group-hash src` (as finding 41) | 0.500 ± 0.03 |

- **The trace:** finding 41's MAWI capture.
  - 50 M IPv4 TCP/UDP packets and 9.78 M flows, sent with `--tx-trace --trace-sizes fixed --esp-sa lcore`, 162 B on
    the wire and proportional pacing.
  - It was rebuilt in danger50's `/dev/shm` and matched 11-07 exactly: 76,283,620 packets read, 50 M kept, 9,775,859
    flows, 655,653 destinations, and the same destination list (md5).

- **Placement** held in every smoke and in every passing run.
  - Groups split 0.500/0.500 or 0.667/0.333, and every lane got an even share of its group.
  - RSS2 split 2:1 at 3 flows (14.04 / 7.02 M packets in the smoke).
  - On the trace the groups split 0.500/0.500, and 0.501/0.499 at 48.
  - Only at the failing rates did the shares drift, by up to 0.017, because the busier group lost packets.
- **Order (trace only):** each flow's own sequence, counted by the requester. As in finding 41, it is counted only
  in runs with no whole-run loss, and it is recorded, not a pass condition.
- **Pass (throughput):** within the steady 1 s windows, nothing missed at RX and nothing refused at TX.
  - The steady windows are those where offered is at least 98 % of the top; the first and last are dropped.
  - The offered load must also be at least 98 % of the target, else the run fails as GEN.
  - The maximum is the highest rate where both runs pass.
- **Schedule:**
  - Each case from its start rate by 4 Mpps, 2 runs per rate, all cases at one rate, until both runs fail.
  - Then 2 runs 2 Mpps below the first failing rate, and one rerun of each isolated failure.
  - Start rates: 2 and 20 flows, MUSQ2x2 36 and SWSQ2x2 32. 3 flows, RSS2 16, MUSQ2x2 28, SWSQ2x2 24, and 40 for both 2x4 cases. Trace, MUSQ2x2 24 and SWSQ2x2 20.
  - 168 runs (4 of them reruns): the synthetic tests 15:49-16:22, and the trace 17:50-18:01 once it was rebuilt.
    They came after 11 smoke runs at 3 Mpps. No firmware reset was needed.

## Results

Highest rate where both runs pass, in Mpps. The cells marked † are from the earlier campaign named above; the other
cells are this campaign's.

| Test | RSS2 (2 cores) | MUSQ2x2 (4 cores) | SWSQ2x2 stride (4 cores) | MUSQ2x4 (8 cores) | SWSQ2x4 stride (8 cores) |
|---|---|---|---|---|---|
| 2 flows | 34 † | **58** (1.71 ×) | **52** (1.53 ×) | 72 † | 72 † |
| 20 flows | 36 † | **58** (1.61 ×) | **52** (1.44 ×) | 72 † | 72 † |
| 3 flows (2:1) | **26** | **44** (1.69 ×) | **38** (1.46 ×) | **56** (2.15 ×) | **56** (2.15 ×) |
| Real traffic | 20 † | **48** (2.40 ×) | **40** (2.00 ×) | ≥ 64 † | ≥ 64 † |
| 3 flows on 2026-11-10 (finding 37, other setup) | 26 | 42 | 36 | – | – |

(× = against RSS2 in the same test.)

What stops each case, at the next rate:

| Test | Case | Next rate | Lost | Busiest core at the max | Busy cycles per packet on it |
|---|---|---|---|---|---|
| 2 / 20 flows | MUSQ2x2 | 60 | RX in both runs | 14.5 Mpps, 99 % | 164 |
| 2 / 20 flows | SWSQ2x2 | 54 | RX in both runs (56: TX+RX once) | 13.0 Mpps, 100 % | 184 |
| 3 flows | RSS2 | 28 | RX | 17.3 Mpps, 100 % | 138 |
| 3 flows | MUSQ2x2 | 46 | RX | 14.7 Mpps, 100 % | 163 |
| 3 flows | SWSQ2x2 | 40 | RX | 12.7 Mpps, 100 % | 188 |
| 3 flows | MUSQ2x4 | 58 | **TX refused**, cores at 78-81 % | 9.3 Mpps, 80 % | 203 |
| 3 flows | SWSQ2x4 | 58 | **TX refused**, cores at 89 % | 9.3 Mpps, 89 % | 225 |
| Real traffic | MUSQ2x2 | 50 | RX | 12.0 Mpps, 100 % | 199 |
| Real traffic | SWSQ2x2 | 44 | RX in one run (46 and 48: both) | 10.0 Mpps, 100 % | 239 |

Isolated failures, each passed on its rerun:
- 2 flows: SWSQ2x2 at 48.
- 3 flows: RSS2 at 24, MUSQ2x2 at 32 and SWSQ2x4 at 48.

Each was an RX loss in one run.

## What it shows

- **The 2x2 cases are limited by the busiest group's two cores**, whatever the number of flows or groups in use.
  - MUSQ2x2 tops out at 14.0-14.7 Mpps per core: 28 at 1 flow (one group), 58 at 2 and 20 flows (29 per group), and
    44 at 3 flows (29.3 in the group with two flows).
  - SWSQ2x2 tops out at 12.0-13.0 per core: 24, 52 and 38.
  - Stride costs 20-25 busy cycles per packet more than mu_sq on the busiest core (184-188 against 163-164). It
    reaches 0.86-0.90 of MUSQ2x2.
- **20 flows change nothing against 2 balanced ones**, the same as for RSS2 and the 2x4 cases in finding 40: one
  SA per group, and the extra ports do not reach the group decision.
- **At 3 flows the 2x4 cases are limited by TX, not by their cores.**
  - The group with two flows carries 2/3: 37.3 Mpps on its ring at 56, while the other ring carries 18.7.
  - At 58, both cases get TX refusals with their cores at 80-89 %.
  - So one ring gives about 42.75 alone (1 flow, finding 39), about 37.3 next to a ring at 18.7, and 36 next to a
    ring at 36 (2 flows: 72).
  - The second ring's cost to the first is concave: about 0.29 Mpps per Mpps up to 18.7, then about 0.08. That is the
    shape of finding 26.
  - The NAT and LB 2x4 results at 3 flows (56 and 58) are close for the same reason (finding 42).
- **The 3-flow row of 2026-11-10 holds up:**
  - RSS2 gives 26 again, now on plain UDP instead of ESP that the NIC decapsulates.
  - MUSQ2x2 and SWSQ2x2 each gain 2 Mpps (44 against 42, 38 against 36), with 162 B ESP on the wire, `--rxd 4096`
    and 12 requester lcores.
- **On real traffic, the 2x2 cases are still their lanes, but each lane does less:**
  - MUSQ2x2 reaches 48 at 12.0 Mpps per lane: 199 busy cycles per packet, 74 of them in NAT over the 655 K
    destinations.
  - SWSQ2x2 reaches 40 at 10.0 per lane, 239 cycles.
  - Stride's extra cost doubles here: 40 cycles against 20-25 in the synthetic tests. Its lanes receive smaller
    bursts (22 packets against 28).
- **Against RSS2 the 2x2 cases gain more on the trace** (2.40 × and 2.00 ×) than in the synthetic tests (1.4-1.7 ×).
  - RSS2's busier core stops at 10.4 Mpps (227 cycles, mean RX burst 13.7) with about 52 % of the trace on it
    (finding 41). A mu_sq lane does 12.0.
  - So on this traffic, one mu_sq lane forwards more than one RSS core. In the synthetic tests the reverse holds:
    14.5 against 17-18.
  - The cause was not examined here. RSS2 on the trace also takes ESP that its NIC decapsulates (`esp_rss`), as in
    finding 41.
- **Order on the trace** (runs with no whole-run loss):
  - MUSQ2x2 reorders 1.2 % of the packets within flows at 24 Mpps, rising to 2.2 % at 48.
  - SWSQ2x2 reorders 0.9 % at 20, rising to 2.1 % at 44.
  - At most 19 packets back.
  - This matches LB's 2x2 cases (finding 42: 0.9-1.2 % at 20-24) and is below the 2x4 cases' 2-6 % (finding 41).

## The trace rebuild

- **The trace has to be rebuilt after every boot:** `/dev/shm/musq-trace/mawi-20261001.trc` on danger50, made with
  the converter and checks of `trace2sa-nat-2026-11-14/harness/trace2sa.py prep`.
- **It took about 4 h on 2026-11-15** (13:53-17:48), instead of about 6 min:
  - MAWI served the 10 GB capture at 13-205 KB/s, with a round trip of about 500 ms.
  - Parallel range requests got only 10-18 KB/s each.
- **The synthetic tests ran during the download, as agreed.** The download used one odd, non-isolated CPU on
  danger50 at about 2 %, plus the management link, away from the requester lcores and the test NIC.
- **The trace test ran after the download finished**, with nothing else running.

## Agreed deviations

- **The synthetic tests ran before the trace was built, and during its download.** For this, the preflight requires
  the trace file only for the trace test.
- **The trace was rebuilt with `trace2sa.py prep`'s commands run by hand**, so that trace2sa's own `state.json` was not
  rewritten. The 7/7 split is read from that file.
- **NUMA balancing was also turned off on danger50.** The preflight requires it, and the earlier campaigns ran
  that way too, although the host-state table still says "on" there.
- **These stay as in the rows being filled:**
  - `--rxd` per case;
  - 8 or 12 requester lcores instead of 8;
  - fixed ports (1025 or 1025-1034);
  - the NIC's default group hash at 2 and 20 flows, as flows-nat used (both hashes place 1.1.1.1-8 the same way);
  - no order measurement on the synthetic tests (after the decap, the responses carry no SN).

## Files

- `runs.csv`: one row per run (block `smoke` or `main`).
- `natfill.log`: the harness log.
- `raw/`: the DUT's stats CSV and log for each run, and the requester's log.
- `dry-run.out`: the resolved configuration of all 22 command lines.
- `harness/natfill.py`: preflight, dry, smoke and main. It imports the helpers of `trace-nat-2026-11-07/harness`.
- The combined workbook and its plots: `../nat-combined-2026-11-15.xlsx` and `../nat-combined-2026-11-15/`.
