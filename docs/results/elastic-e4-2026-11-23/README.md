# Experiment E4: ordinary TX queues beside a shared ring on one port (2026-11-23)

Finding 54 in [docs/musq-investigation.md](../../musq-investigation.md). Workbook:
[elastic-e4-2026-11-23.xlsx](../elastic-e4-2026-11-23.xlsx) (Summary, Charts, Points, Runs). Harness:
[harness/e4.py](harness/e4.py) (`dry | plan | preflight | smoke | run`), [harness/build_xlsx.py](harness/build_xlsx.py).
Raw logs and CSVs of every run in `raw/`; `smoke.out`, `run.out`, `sweep.log`.

![The group's max](plot.png)

![The ordinary core's cost and the doorbell records](plot-detail.png)

## Question

Stage S3 of the elastic plan (the RSS fallback) needs a core to have an ordinary TX queue of its own next to the
lanes of its group. Can one port carry a shared ring and ordinary SQs together, with the software-shared SQ and with
mu_sq, and does either side lose by it?

## Answer

Yes, for both.

- **It works.** 38 starts of a port with one group and two ordinary SQs (18 with the software-shared SQ, 20 with
  mu_sq): every queue forwarded in every run, the firmware stayed healthy, no ESP SN reorder in any of the 111 runs.
- **The ordinary SQ's core costs the same** beside a group as on a port of ordinary SQs only: within 0.8 cycles a
  packet at 16 to 26 Mpps a queue.
- **The software-shared SQ carries the same** beside the ordinary SQs as alone, 36.5 Mpps; its cores are the limit.
- **The mu_sq ring carries 37.0 Mpps instead of 43.5** beside two ordinary SQs that send 10 Mpps each. This is
  what any other traffic on the port costs a ring: overloaded it forwards 40.4-40.7 Mpps, and finding 26 measured
  40.73 for a ring beside a second ring at 20 Mpps.
- **A doorbell record per completion queue changes nothing** for plain RSS: the same maximum and the same cycles
  a packet as with the one record all queues shared.

## What was built

- **PMD** (the private copy `/homes/ofekdg/dpdk-eval/src-elastic`, build `MUSQ_BUILD=o3el`; `mlx5.c`, `mlx5.h`,
  `mlx5_trigger.c`, `mlx5_devx.c`, `mlx5_txq.c`):
  - devarg `sq_grp_txqs=K`: the mu_sq or software-shared groups take the first K TX queues, every queue after
    them is an SQ of its own (`mlx5_txq_start_plain`), created with no multi-user group;
  - every TX completion queue outside a mu_sq group has a doorbell record of its own (`mlx5_txq_own_dbr`). Before,
    with the consecutive TX memory that the fork uses by default, they all used the first record of the area, which
    is also TX queue 0's SQ record: every core that consumed TX completions wrote that one cache line.
- **App:** `--plain-lcores N` (responder, `--doca-mode none`): the last N of `--lcores` stay outside the groups,
  each with one RX queue and one ordinary TX queue; the app adds `sq_grp_txqs` and checks at start that the PMD made
  those queues ordinary SQs. A `txq_mpw_en` in `--devargs` now overrides the 1-WQE default of `--pkts-per-wqe 1`.

## Setup

- danger51 = DUT (ConnectX-9 `0000:17:00.1`), danger50 = requester, 8 lcores, NIC ESP encapsulation.
- Hosts as restored at 13:20 the same day, the machine-check poll off (finding 53). Preflight clean.
- DUT: `--pkts-per-wqe 1 --rxd 1024 --txd 8192 --main-lcore 18 --work fixed:0`; the groups with
  `--devargs mu_sq_comp_n=128` (mu_sq also `--db-wqes 128`). 128 B frames, warm-up 1 s and 7 s.
- Blocks D, G and P and the smoke run `--doca-mode none --steer-src 1.1.1.1..n`: one NIC-ESP SA (one source
  address) per DUT queue, the ESP header kept to the app. Every queue has its own flow and its own rate
  (`--rps-per-src`), and each flow's order is checked by its SNs.
- Builds: o3el (the patched PMD, installed for this test) and o3 (the shared tree's PMD, untouched: the old
  doorbell layout). The app is the same source on both.

| Case | Layout | DUT lcores |
|---|---|---|
| `p_rss2`, `p_rss4` | ordinary SQs only, finding 35's form: one SEND WQE per packet, bursts of 64 | 20,22 / 20-26 |
| `p_rss4` +burst=32 +mpw=1 | ordinary SQs only, as they run on a mixed port: multi-packet WQEs, bursts of 32 | 20-26 |
| `p_swsq1x2s`, `p_musq1x2` | one group of 2 lanes, alone (`--sw-sq 2 --sw-sq-stride` / `--musq-group 2`) | 20,22 |
| `p_swsq1x2s+2`, `p_musq1x2+2` | the same group and `--plain-lcores 2` | 20,22 + 24,26 |
| `swsq2x2s`, `musq2x2` | finding 35's `esp_rr` forms, two rings of 2 lanes (block K) | 20-26 |

`e4.py dry` prints every DUT and requester command line; each run's resolved
configuration is at the top of its `raw/dut_*.log`.

## Method

A fresh DUT for every run. Verdict of a run, as in finding 35: fail on TX refused or RX lost in the steady 1 s
windows, on any refusal or loss in the whole run (`DROP`), or when the offered rate is below 98 % of the target.

- **Smoke:** the 7 forms once at 2-4 Mpps a queue.
- **Block K, control:** `swsq2x2s` and `musq2x2` at 58.95 Mpps on both PMDs, 2 runs each.
- **Block D, the doorbell records:** strict search (0.5 Mpps steps, 3 of 3 runs at the maximum) of `p_rss2` and
  `p_rss4` on both PMDs.
- **Block G, the group's limit:** strict search of the two lanes' total, the group alone and beside two ordinary
  SQs that carry 10 Mpps each.
- **Block P, the ordinary SQ's cost:** queues 0-1 at 10 Mpps each, queues 2-3 at 16, 20, 24 and 26 Mpps each,
  2 runs: four ordinary SQs against the two mixed ports (where queues 0-1 are the group's lanes).

111 runs: 8 smoke, 8 K, 32 D, 39 G, 24 P. Highest SQ number at the end 0x5043; no firmware reset.

## Results

### The mixed port (smoke and every later run)

The PMD and the app name the layout at every start, for example
`Port 0 mu_sq group 0: master txq 0, lanes txq 0..1, SQN 0x4c00..0x4c01` and
`Port 0 mu_sq: Tx queues 2..3 are ordinary SQs beside the 1 group(s)` (SQNs 0x4c02 and 0x4c03). In the smoke each
core sent back exactly what it received (for example 28,168,302 / 28,168,196 on the mu_sq lanes and 14,084,043 /
14,083,988 on the ordinary SQs), nothing lost or refused.

### Block K: the grouped layouts of earlier findings on the new PMD

| Case | PMD | Runs passing | Forwarded (Mpps) | Busy cycles a packet | Reorders |
|---|---|---|---|---|---|
| `swsq2x2s` | old | 2 of 2 | 58.96 | 134.3 | 0 |
| `swsq2x2s` | new | 2 of 2 | 58.96 | 135.0 | 0 |
| `musq2x2` | old | 2 of 2 | 58.95 | 112.3 | 0 |
| `musq2x2` | new | 2 of 2 | 58.95 | 112.8 | 0 |

### Block D: plain RSS, one shared doorbell record against a record per queue

| Case | PMD | Max loss-free (Mpps) | First failing rate | Busy cycles a packet at the max | Busiest core |
|---|---|---|---|---|---|
| 2 ordinary SQs | old | 62.5 | 63.0 (1,206 lost in the run) | 73.0 | 95.5 % |
| 2 ordinary SQs | new | 62.5 | 63.0 (one run of two, 5,936 lost) | 72.5 | 95.0 % |
| 4 ordinary SQs | old | 92.0 | 92.5 (1,993 lost) | 84.6 | 82.6 % |
| 4 ordinary SQs | new | 91.5 | 92.0 (one run of three, 2,252 lost) | 84.8 | 83.2 % |

Half a Mpps at 92 is one step of the search, and around the maximum single runs pass and fail on a few thousand
packets on either PMD (the old one passed one of two runs at 93.0). No difference.

### Block G: the group's limit

| Engine | Port | Max loss-free, 2 lanes (Mpps) | Lane cores busy | Above it |
|---|---|---|---|---|
| sw-sq (stride) | alone | 36.5 | 88.9 / 95.5 % | at 40.0 offered: 39.99 forwarded, nothing refused, 541 lost at RX (a core at 100 %) |
| sw-sq (stride) | beside 2 ordinary SQs | 36.5 | 86.0 / 93.9 % | at 40.0: 39.86 forwarded, 0.24 % refused |
| mu_sq | alone | 43.5 | 87.6 / 89.8 % | at 46.0: 45.96 forwarded, 0.08 % refused |
| mu_sq | beside 2 ordinary SQs | 37.0 | 74.5 / 77.2 % | at 40.0: 39.98; at 42.0: 40.42; at 44.0: 40.66 forwarded (5.2 % refused) |

- **mu_sq.** The ring is the limit in both rows, not the cores. Beside 20 Mpps of ordinary-SQ traffic its ceiling
  is 40.4-40.7 Mpps against 45.96 or more alone, and the first refusals come at 37.5 instead of 44.5.
- **Finding 26 again.** There a second mu_sq ring at 20 Mpps left the first ring 40.73 Mpps (45.59 alone). Ordinary
  SQs cost a ring the same as a second ring does: what the SQs of a port share is not particular to mu_sq rings.
- **sw-sq.** The second lane's core is the limit at 36.5 Mpps in both rows, so the maximum does not move. The ring
  is affected all the same: beside the ordinary SQs it refuses at 40.0 offered (and a few hundred packets from
  37.0), alone it refuses nothing up to 40.0.
- **Stranded.** In these plain-mode cases each lane has its own flow at the same rate, with no round robin of the
  NIC. The lanes' counts differ a little when the flows stop, and what the ring holds for the lane that ended
  short stays in it: 1,034-1,259 packets a run alone at the maximum, 458-561 beside the ordinary SQs. Reported, not
  a criterion.

### Block P: the ordinary SQ's core

Busy cycles a packet of the cores of queues 2-3, mean of 2 runs; all 24 runs pass.

| Mpps per ordinary queue | Ordinary SQs only | Beside a sw-sq group | Beside a mu_sq group |
|---|---|---|---|
| 16 | 73.1 | 72.8 | 72.6 |
| 20 | 66.8 | 67.0 | 66.4 |
| 24 | 64.7 | 65.3 | 64.8 |
| 26 | 64.0 | 64.8 | 64.4 |

At 26 Mpps a queue the core is 70 % busy with multi-packet WQEs and bursts of 32; two generator lcores per source
cannot offer more, so the core's own limit was not reached. Queues 0-1 at 10 Mpps each cost 95-108 cycles a
packet as ordinary SQs, 141-153 as sw-sq lanes and 121-134 as mu_sq lanes (40-64 % busy, small bursts).

## What it means for S3

- The port layout that the RSS fallback needs is available on both engines, with no cost to the ordinary side.
- A group that falls back to RSS sends through ordinary SQs, and those load the port like any other traffic: the
  rings of the groups that stay lose what finding 26 gives for that much traffic beside them.
- The doorbell-record change is kept (it is the stock driver's layout) but explains nothing: the earlier RSS and
  sw-sq numbers stand.

## Deviations from the request

All but the fifth were in the run card.

1. Every case carries ESP that reaches the app, the ordinary-SQ cases too (finding 35's `p_rss` form). It pins one
   flow to each queue and gives the order check; `--doca-mode none` has no decap.
2. The group cases of blocks D-P have one flow per lane and no NIC round robin; stranded is reported only.
3. Block P's reference runs multi-packet WQEs with bursts of 32, which is what the ordinary SQs of a mixed port run,
   not the 1-WQE form of earlier RSS results.
4. Block P has no search: one source cannot be offered more than about 27 Mpps.
5. **Smoke rerun.** The first run after the rebuilds (the unchanged old-PMD `p_rss4` form at 16 Mpps) lost
   235,301 packets at RX in its first second of traffic, the same share on all four cores, and none after; it
   failed on `DROP`. By the isolated-failure rule it was rerun once and lost nothing. The cause was not looked
   for; every other run below its case's maximum lost nothing.
6. The preflight's check that the installed PMD has the new devarg was corrected before the run (`grep -a`): no
   effect on any number.
