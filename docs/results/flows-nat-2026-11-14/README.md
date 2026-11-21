# 2 flows and 20 flows through the DUT as NAT: RSS2, MUSQ2x4 and SWSQ2x4 (2026-11-14)

Question: what is the maximum lossless throughput of RSS2, MUSQ2x4 and SWSQ2x4 (stride) through a NAT, with 2 flows
(test f2) and with 20 flows (test f20)? These follow the one-flow tests:
- `../heavy1-nat-2026-11-13/`, finding 38: RSS2 17, MUSQ2x2 28, SWSQ2x2 24 Mpps.
- `../heavy1-nat-2x4-2026-11-14/`, finding 39: RSS2 17, MUSQ2x4 and SWSQ2x4 both 42.

The request followed `docs/test-request-template.md`; the agreed deviations are listed at the end.

## Setup

- **Traffic** (danger50, `harness/flows.py`): 8 requester lcores, the rate split evenly, destination 2.2.2.2,
  dport 12345, 128 B at the application.
  - **Two sources, 1.1.1.3 and 1.1.1.2, each carrying half the load.** The f2 smoke picked them.
    - The NIC's group hash puts 1.1.1.3 in group 0 and 1.1.1.2 in group 1.
    - Plain RSS puts them on different rss2 cores. The first candidate pair, 1.1.1.1 with 1.1.1.2, landed on one
      core.
  - **f2:** sport 1025, so 2 5-tuples.
  - **f20:** sports 1025-1034 on both sources, so 20 5-tuples.
  - **rss2 gets plain UDP,** 128 B on the wire, with `--src-ips 1.1.1.3,1.1.1.2,…` (one address per lcore) and
    `--rx-steer rss`.
  - **MUSQ2x4 and SWSQ2x4 get the same packets inside ESP,** one NIC SA per source (`--src-ips 1.1.1.3,1.1.1.2`,
    4 lcores per SA), 162 B on the wire. The DUT NIC decrypts and strips them (`--esp-decap nic`).
    - That is one SA per group, the template's "one SA per ring" rule.
    - So mu_sq and stride steer exactly the same way in f2 and in f20.
- **DUT** (danger51):
  - -O3 build, 1 packet per WQE, main lcore 18.
  - Static NAT from `nat-table.dst` (2.2.2.2 → 10.0.0.1, plus 7 fillers).
  - `--work header`.

| Case | Cores | DUT options (plus `--nf nat --nf-pop-file nat-table.dst --work header --pkts-per-wqe 1`) |
|---|---|---|
| RSS2 | 20,22 | `--doca-mode none --musq-group 0 --txd 4096 --rxd 1024 --rx-burst 64 --tx-burst 64` |
| MUSQ2x4 | 14,16,20,22 (group 0), 24,26,28,30 (group 1) | `--doca-mode esp_rr --musq-groups 2 --txd 16384 --rxd 2048 --devargs mu_sq_comp_n=128 --db-wqes 128 --esp-decap nic` |
| SWSQ2x4 | the same | `--doca-mode esp_rr --musq-groups 2 --sw-sq 4 --sw-sq-stride --txd 16384 --rxd 2048 --devargs mu_sq_comp_n=128 --esp-decap nic` |

- **Placement, checked in the smokes and recorded in every run:**
  - **rss2:** 0.500/0.500 in both tests. In f20 the 20 5-tuples happened to hash 10:10.
  - **2x4 cases:** the groups split 0.500/0.500, and every lane carries 0.250 of its group.
- **Pass (throughput):** within the steady 1 s windows, nothing missed at RX and nothing refused at TX. The steady
  windows are those where offered is at least 98 % of the top; the first and last of them are dropped.
  - The offered load must also be at least 98 % of the target, else the run fails as GEN.
  - The maximum is the highest rate where both runs pass.
- **Schedule, per test:**
  - From 24 Mpps in steps of 4, 2 runs per rate, all cases at one rate before the next, until both runs of a case
    fail.
  - Then 2 runs 2 Mpps below each case's first failing rate.
  - Then one rerun of each isolated failure.
- **Runs:** 143 measured, 11:53-12:29 (f2 70, f20 73), plus 9 smoke and pair-picking runs. No firmware reset, no GEN.
- **Order is not measured.** After the decap the responses carry no SN.

## Results

| | RSS2 (2 cores) | MUSQ2x4 (8 cores) | SWSQ2x4 stride (8 cores) |
|---|---|---|---|
| **f2 (2 flows): max lossless** | **34** | **72** (2.12 × RSS2) | **72** (2.12 × RSS2) |
| next rates | 36: both lose 0.35 % at RX, forward 35.9 | 74: refused at TX (a few thousand), 76: forward 74.5 | 74: refused at TX, 76: forward 74.2 |
| **f20 (20 flows): max lossless** | **36** | **72** (2.00 × RSS2) | **72** (2.00 × RSS2) |
| next rates | 38 and 40: RX, forward 36.1-36.2 | 74: refused at TX, 76: forward 74.7 | 74: refused at TX, 76: forward 74.2 |
| busiest core at the max | 17.0 (f2) / 18.0 (f20) Mpps, 100 %, RX bursts 51 / 63 of 64 | 9.0 Mpps per lane, 73 %, RX bursts 19 of 32 | 9.0 Mpps per lane, 85 %, RX bursts 21 of 32 |
| what stops it | its 2 cores, at about 18 Mpps each | the NIC sending from the 2 rings, about 74.5 Mpps together | the same as MUSQ2x4 |
| 1 flow (findings 38, 39) | 17 | 42 (4 lanes on 1 ring) | 42 |

- **RSS2 stops where its two cores do, about 18 Mpps each, in both tests.** f2's 34 and f20's 36 are the same limit
  seen either side of a 2 Mpps step.
  - Each core saturates at 132-133 busy cycles per packet (NAT 58) at 2.4 GHz.
  - Overloaded, a core forwards 17.95 Mpps in f2 and 18.04-18.09 in f20.
  - 36 Mpps needs exactly 18.0 from each core. f2's runs missed 0.35 % of it at RX, and f20's made it.
  - The flows were balanced in both tests: the 2 picked flows by choice, the 20 5-tuples by chance (10:10). So 20
    flows gain RSS2 nothing that 2 well-placed flows don't already give it.
  - In the one-flow tests a core forwarded 17.5-17.9 when overloaded, a few percent less. The cause is not known.
- **MUSQ2x4 and SWSQ2x4 stop at the same place in both tests: the NIC sending from the two rings.**
  - At 74 Mpps a few to 1.9 M packets are refused at TX. At 76 both forward 74.2-74.7 Mpps, about 37 per ring. RX
    misses nothing.
  - The cores are not the limit: each lane carries 9 Mpps with RX bursts of 19-21 of 32, at 73 % busy (mu_sq) and
    85 % (stride).
  - One ring alone reached 42.75 (finding 39), so two rings together carry less than twice that. This is the
    ring-on-ring cost of findings 25 and 26: 2x4 reached 75.0 there.
- **f20 changes nothing for the 2x4 cases,** as expected. They steer by SA, and both tests have 2 SAs, one per group.
  The maxima, the next rates and the per-lane numbers repeat to within the noise.
- **With 2 or more balanced flows, the shared-ring cases reach 2.0-2.1 × RSS2 on 4 × the cores (8 against 2).** Per
  busy core, RSS does about 18 Mpps and a lane 9, because the ring limits the lanes at half load.
  - For comparison, with one flow the ratio was 2.47 × (finding 39), because RSS2 could use only one of its cores.
- **Isolated losses:**
  - SWSQ2x4 f20 run 1 at 48 Mpps lost 5,890 packets in the steady windows and stranded 4,993. Run 2 and the rerun
    passed, as did everything from 52 to 72.
  - SWSQ2x4 f20 run 2 at 68 lost a few thousand at the start of traffic only (the whole-run count).
- **The requester:**
  - Its TX dropped nothing, and there was no GEN in 143 runs.
  - In f2 each source's responses came back as one 5-tuple to one requester RX core: 17.4 and 14.7 M/s at the top.
    So it recorded losses there, as in the one-flow tests.
  - In f20 the 20 5-tuples spread the responses over all 8 cores, 3.6-5.4 M/s each.

## Agreed deviations from the request

1. **Cases:** "RSS2 always" was read as the 11-14 set: rss2, musq2x4, swsq2x4, with no RSS on more cores.
2. **NAT and `--work header`** carried over from the one-flow tests.
3. **8 requester lcores** (the template default). The one-flow tests used 6.
4. **Plain traffic from 2 sources** used one address per lcore (`A,B,A,B,…`) with `--rx-steer rss`. The ESP cases used
   `--src-ips A,B` with 4 lcores per SA. Both carry the same 5-tuples.
5. **20 flows = 2 SAs × 10 ports,** as chosen. So f20 repeats f2 for the 2x4 cases.
6. **The 2-flow pair was picked to split 1:1** on rss2's cores and on the groups, as chosen. f20 used the same pair.
7. **Schedule, as chosen:** steps of 4 from 24, refined 2 Mpps below the first failing rate, capped at 100 or by the
   generator.
8. **Carried over:**
   - The plain-mode stray rule. In these runs rss2 had 0 NF misses.
   - Cycles per packet taken from the busiest core.
   - Order not measured.
9. **One finding (40) and one workbook** for both tests.

## Files

- `harness/flows.py`: `preflight`, `dry`, `smoke f2|f20` (f2 also picks the pair) and `main f2|f20`.
- `harness/build_xlsx.py`: builds the workbook `../flows-nat-2026-11-14.xlsx` and the two PNGs.
  - Sheets: Summary; `f2 max` and `f20 max`, each with a native bar chart (values on the bars, the busiest core in the
    labels); `f2 throughput` and `f20 throughput`, each with native line charts of forwarded, lost, busiest-core load
    and CPU against offered; Runs.
  - `plot.png` has the maxima of both tests. `plot-detail.png` has the line charts, one row per test.
- `runs.csv` (every run: probe, smoke and main), `raw/` (DUT logs and CSVs, requester logs), `state.json` (the pair and
  the group map of 1.1.1.1-8), `dry-run.out`, `smoke-f2.out`, `main-f2.out`, `smoke-f20.out`, `main-f20.out`,
  `flows.log`, `nat-table.dst`.
