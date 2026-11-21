# 3 heavy flows through the DUT as NAT: RSS2, MUSQ2x2 and SWSQ2x2 (2026-11-10)

Question: with all of the load in 3 heavy flows, how much can RSS2, MUSQ2x2 and SWSQ2x2 (stride) forward through a
NAT, at 18, 20 and 22 Mpps and above? RSS cannot split a flow over cores; mu_sq and stride spread every flow of a
group over its lanes. Throughput only.

## Setup

- **Traffic** (danger50, `harness/heavy3.py`):
  - **3 flows.** Each is one source address (1.1.1.1, 1.1.1.2, 1.1.1.3) with its own NIC ESP SA (`--esp-encap hw`,
    `--esp-sa lcore`), destination 2.2.2.2 and ports 1025 → 12345. Frames are 128 B.
  - **6 requester lcores,** 2 per flow sharing that flow's SA, each at a sixth of the rate.
- **DUT** (danger51), -O3 build, 1 packet per WQE, main lcore 18:
  - **Decap:** the NIC decrypts and strips the ESP shim after the steering (`--esp-decap nic`).
  - **NAT:** static NAT from `nat-table.dst`, where 2.2.2.2 becomes 10.0.0.1. The other seven addresses are fillers,
    because `rte_hash` refuses fewer than 8 entries.
  - **`--work header`:** marks the response for the requester and adds no busy-wait.

| Case | Cores | DUT options (plus `--esp-decap nic --nf nat --nf-pop-file nat-table.dst --work header --pkts-per-wqe 1 --rxd 1024`) |
|---|---|---|
| RSS2 | 20,22 | `--doca-mode esp_rss --musq-group 0 --txd 8192 --rx-burst 64 --tx-burst 64` (RSS on the decapped IPv4 + UDP header) |
| MUSQ2x2 | 20-26 | `--doca-mode esp_rr --musq-groups 2 --txd 8192 --devargs mu_sq_comp_n=128 --db-wqes 128` |
| SWSQ2x2 | 20-26 | `--doca-mode esp_rr --musq-groups 2 --sw-sq 2 --sw-sq-stride --txd 8192 --devargs mu_sq_comp_n=128` |

- **The 2:1 split.** The NIC's group hash (outer source + destination) puts 1.1.1.1 and 1.1.1.3 in group 0 and
  1.1.1.2 in group 1. RSS2's hash puts the same two flows on core 20.
  - So the heavy core (RSS2) or the heavy group's two lanes (MUSQ2x2, SWSQ2x2) carry 2/3 of the load.
  - That is 12 / 13.3 / 14.7 Mpps at 18 / 20 / 22. On the 2x2 cases it is 6 / 6.7 / 7.3 Mpps per heavy lane.
  - Every run records its per-core RX: 0.667 / 0.333 throughout.
- **Pass (throughput):** nothing missed at RX and nothing refused at TX in the steady 1 s windows (offered ≥ 98 % of
  the top, first and last dropped), and offered ≥ 98 % of the target.
  - Start-of-traffic losses and stranded packets are recorded apart (`whole_run_limit`).
- **Runs:** 2 runs per rate. 18/20/22 for all three cases, then +2 Mpps per case until both runs at a rate fail.
  64 measured runs, 2026-11-10 22:25-22:41.
- **Order is not measured.** After the decap the responses carry no SN.
  - In the 2x2 cases, group 0 carries two SAs whose SN streams interleave on its lanes. That reorders within flows by
    design (finding 23 measured 12.4 % adjacent swaps).

**Smoke (go/no-go, 3 Mpps, `smoke-try*/` and `runs.csv` block `smoke`).** This was the first run of the NIC decap
with 3 SAs and 2 groups. 21.1 M packets entered the decap root, all 21.1 M decrypted (SA 0 decrypts the 3 SPIs),
0 NF misses, every response matched. Two harness fixes came out of it:
- `--work fixed:0` doesn't mark responses, so the requester matched 0 of them. The harness now uses `--work header`.
- RSS2's first run lost 254 packets in the first second only. The verdict now uses the steady windows.

## Results

| | RSS2 (2 cores) | MUSQ2x2 (4 cores) | SWSQ2x2 stride (4 cores) |
|---|---|---|---|
| 18 Mpps: forwarded | 18.00 | 18.00 (run 1 lost 5,428 in one mid-run second, see below) | 18.00 |
| 20 Mpps | 20.00 | 20.00 | 20.00 |
| 22 Mpps | 22.00 | 22.00 | 22.00 |
| busiest core at 22 Mpps: load, CPU busy | 14.7 Mpps, 99.5 % | 7.3 Mpps, 88 % | 7.3 Mpps, 92 % |
| **highest rate, both runs pass** | **26** | **42** | **36** |
| its busiest core there | 17.3 Mpps, 100 % | 14.0 Mpps per heavy lane, 99 % | 12.0 Mpps per heavy lane, 99.6 % |
| next rate | 28: both lose 3.4 %, forward 27.05 | 44: 1 of 2 runs loses a few hundred; 46: both lose ~2 %, forward 45.1 | 38: both lose ~2,000 (0.0007 %) |
| relative | 1 | 1.62 × RSS2 | 1.38 × RSS2, 0.86 × MUSQ2x2 |

- **At the loads you asked for, all three forward everything.** At 22 Mpps, RSS2's busy core is already at 99.5 %
  with 14.7 Mpps of its two flows. The 2x2 cases have their heaviest lanes at 88-92 %.
- **What stops each case is the core with the most load.**
  - RSS2's busy core takes about 17.3 Mpps losslessly and 17.7 when overloaded. Since it carries 2/3 of the load,
    RSS2 stops at 26 Mpps.
  - In the 2x2 cases each heavy lane carries 1/3 of the load. mu_sq lanes stop at about 14 Mpps (42 total), stride
    lanes at 12 (36 total).
  - The light group's lanes are 75-80 % busy at those rates and carry half as much. With a 2:1 split, a quarter of
    the 4 cores is wasted.
- **The per-core rate is lower with a shared ring.**
  - The busy core's lossless rate is 17.3 Mpps on RSS, 14.0 on a mu_sq lane and 12.0 on a stride lane.
  - Stride gets 0.86 of mu_sq here, below the 0.92-0.94 of findings 32 and 35.
  - NAT costs the same in all three: 26-27 ns a packet (the NF report), with one table entry, always cached.
- **Isolated loss.** MUSQ2x2 run 1 at 18 Mpps lost 5,428 packets in one second (window 6, 84 % busy) and stranded
  723. The repeat run and every MUSQ2x2 run from 20 to 42 Mpps lost nothing. It is the same kind of isolated
  mid-run event that finding 36 listed for mu_sq 1x4 at 20 Mpps.
- **Start-of-traffic losses** were RSS2 at 24 and 26 Mpps (23-618 in the first second) and MUSQ2x2 at 42. The
  requester's warm-up second hides them from its count; the DUT counted them.
- **Not tested: RSS on 4 cores.** With 3 flows it could at best give each flow its own core, about 3 × 17 Mpps, which
  is beyond the generator's 6 lcores.

## Files

- `harness/heavy3.py`: `preflight`, `smoke` and `main`. It reuses the trace-nat harness's helpers: firmware/SQN
  guard, ethtool without sudo, the SSH mux, `parse_app`, `final_totals`.
- `harness/build_xlsx.py`: builds the workbook `../heavy3-nat-2026-11-10.xlsx` (sheets Summary, Max throughput
  with a native bar chart of the three maxima, Throughput with native line charts against offered load, Runs), plus
  `plot.png` (the max throughput bar chart) and `plot-detail.png` (forwarded, lost and busiest core against offered
  load).
- `runs.csv`: every run, smoke included.
- `raw/`: the DUT logs and CSVs and the requester logs.
- `main.out`, `heavy3.log`.
- `smoke-try1/`, `smoke-try2/`: the two smokes before the harness fixes.
- `nat-table.dst`.
