# Paragraph outline with fact sheets

Notes for the author to write from, prepared 2026-11-24 for [outline.md](outline.md) (NSDI '28, 12 pages). Not text
to copy. Each paragraph has a **point** (what it must establish), its **facts** and what is **missing**.

- A fact reads `claim | numbers | source | conditions or caveat`.
- Sources: `INV:n` = line n of [../musq-investigation.md](../musq-investigation.md), with the finding as `F38`;
  `DR:n` = [../drop-recovery-design.md](../drop-recovery-design.md); `CL` = CLAUDE.md; `RM` = README.md; `TP:n` =
  [../throughput.md](../throughput.md). Line numbers are those of 2026-11-24 and move when a document is edited; the
  finding number is the stable reference.
- Marks: **[ready]** measured and written up; **[waits M4]** needs that action item; **[check]** the findings
  disagree, settle under C3 before the number goes into the paper (list at the end).
- Every number here still passes C3 (one verdict rule) and M1 (the anchor check on the frozen builds) before it is
  final.

---

## §1 Introduction (written last)

- **P1.1 Problem.** One heavy flow (one IPsec SA) is bound to one core under RSS. Facts: §2.2.
- **P1.2 Idea.** The NIC deals the flow's packets to N cores by sequence number, and the cores send into one shared
  ring in which each owns every N-th slot, so the ring leaves in order. Facts: §3.
- **P1.3 Headline numbers.** [waits M4, M7] Candidates today: one flow through NAT, RSS on 2 cores 17 Mpps, 2 lanes
  28, 4 lanes 42 (F38, F39); a flow in order through 1, 2, 4 rings (F25).
- **P1.4 Contributions.** From [outline.md](outline.md) §2.

## §2 Background and motivation (1.25 pages)

**P2.1 What a heavy flow is here.**
- one SA = one source address = one ESP sequence-number stream, numbered by the sender's NIC | - | F34 INV:1664-1666; F38 INV:1902-1905 |
- a "flow" in the run-time tests = one SA carrying 256 connections (ports) | - | F58 INV:2877 | that is what RSS behind the decryption can spread
- Missing: how common such flows are (IPsec gateways, tunnels between sites). Not in the repository; C4.

**P2.2 RSS keeps order and cannot spread a flow.** [ready]
- one 5-tuple through NAT: RSS on 2 cores carries 17 Mpps, the second core idles | 141 cycles a packet on the busy core | F38 INV:1915-1917 | RSS got plain UDP at 128 B, the rings ESP at 162 B with the NIC's decryption: state it
- RSS "never reorders, even at 1.5 × overload, but cannot spread a flow over cores" | - | F35 INV:1780 | one SA per core
- balanced flows: RSS2 34 Mpps with 2 flows, 36 with 20 (cores at about 18 each) | - | F40 INV:1991-2002 |

**P2.3 Ordering in software costs a core, and the core is a wall.** [ready]
- distributor master 100 % busy at 70-78 cycles a packet; 34.0 Mpps at 98/128 B, 30.5 at 256 B, whatever the number of workers | - | F17 INV:861-872 | schedutil governor then (INV:891)
- splitting the master into RX and TX: 131 cycles on two cores against 69 on one; the wall is one core's RX + TX, 34-35 Mpps at 128 B | - | F19 INV:1011-1015, 1031-1034 | the extra cycles come from handing the mbuf between cores
- the best distributor (`--dist-self`, the master also works) equals mu_sq where the cores limit; mu_sq ahead only at the wall: 12-20 % without work | - | F20 INV:1072-1084 |
- through NAT the master stays the wall: 33.75 Mpps (4 workers), 32.75 (8) | against 44 on 4 lanes and 72.5 on 8 | F34 INV:1689-1699 | the distributor ran multi-packet WQEs, the others one packet a WQE
- **Risk for the story:** counted by workers (the project's rule) the distributor leads with work: +51-53 % with 2 workers from 50 ns, +25-27 % with 4 from 100 ns, +10-12 % with 8 from 200 ns | - | F20 INV:1108-1118 | P2.3 must say what mu_sq buys: no master core, no wall at 34 Mpps, one-flow scaling

**P2.4 The opportunity.** The NIC already reads the SA's sequence number (it decrypts and steers by it), so it can
deal by it. Figure F1 (one flow against cores, every design) [waits M4].

## §3 Design (2.5 pages)

Extra source keys: `P/` = prom-dpdk `drivers/net/mlx5/`, `CM/` = prom-dpdk `drivers/common/mlx5/`, `S/` = prom-dpdk
`doca_pipelines_sdk/src/doca_pipelines/`, `N:n` / `T:n` = prom-dpdk `NOTES.md` / `MUSQ_TEST_RESULTS.md`. Several
design notes in `MUSQ_TEST_RESULTS.md` were later replaced in the code (marked SUPERSEDED below): cite the code.

**P3.1 Overview (figure F2).** Three parts: a send ring shared by per-core lanes; the NIC's steering by sequence
number; posting and completion per lane, without locks.

**P3.2 The ring and its lanes.** [ready]
- a slot is `MLX5_MU_WQE_SIZE = (2 + pkts + 3) / 4` WQEBBs: 1 WQEBB at one packet, 9 at 32 | must stay ≤ 15 (6-bit DS field) | P/mlx5.h:125-128 | packets a slot are a compile-time constant (`MLX5_MU_EMPW_PKTS`, P/mlx5.h:93-96), hence two PMD builds
- slot k starts at WQE counter k · slot size and belongs to lane k mod N | - | P/mlx5.h:1613-1614 |
- lane i starts at `wqe_ci = slot size × i` and advances one row (N slots) a post | - | P/mlx5_trigger.c:550; P/mlx5_tx.h:1153-1160 | finding 2: a post moves the lane a whole round (INV:251-252)
- a group of N lanes = N consecutive SQ numbers; the first TX queue owns the SQ, the CQ and the doorbell records; each lane rings with its own SQ number | - | RM:270-273; P/mlx5.h:1596-1602; P/mlx5_trigger.c:556 |
- the SQ context field `log_multi_user_group_size` is 3 bits: at most 128 lanes | `MLX5_MU_SQ_MAX_GROUP_SIZE 128` | CM/mlx5_prm.h:3230; P/mlx5.h:150 | the lane count is fixed when the SQ is created
- groups: a power of 2 up to 64; the PMD takes G = TX queues / N | - | RM:150; P/mlx5_trigger.c |

**P3.3 The NIC sends in ring order.** [ready; the firmware side needs U1]
- "hardware runs the group only up to min(PI) over all lanes" | - | P/mlx5_tx.h:566-569 | a PMD comment, inferred by the author, not in vendor documentation
- each lane announces its whole row, so min(PI) never reaches an unwritten slot (safe) and no completed slot waits for the next lane to ring (tight) | - | P/mlx5_tx.h:570-579 |
- an empty slot is a NOP; `rte_pmd_mlx5_tx_skip` posts n of them "as if n packets had been sent" and they complete like sent ones | - | P/rte_pmd_mlx5.h:622-643 | NOPs cost the NIC something (T:2672-2676)
- a slot never posted holds min(PI): everything behind it waits, silently | - | F9 INV:499-503 |
- slots run round the whole ring without a NOP tail; at most `slots` (the largest power of 2 that fits) in flight | - | P/mlx5_devx.c:1644-1676, 1870-1876 | SUPERSEDED: the NOP-prefilled tail in T:2474-2483

**P3.4 The NIC deals by sequence number.** [ready]
- steering graph: ROOT → HASH (only with G > 1) → STEER_g | - | S/doca_pipelines_esp_rr.cpp:22-44 |
- ROOT matches IPv4 + ESP and copies only the SN bits STEER needs (log2 N bits) into the packet metadata | a full 32-bit copy ends RX CQE compression, about 4.1 ns a packet | S/doca_pipelines_esp_rr.cpp:149-158 | SUPERSEDED: whole SN copied (T:22-23)
- STEER_g has N entries: metadata & (N − 1) = q sends the packet to RX queue g·N + q, so lane = SN mod N | per packet (`log_burst` 0) | S/doca_pipelines_esp_rr.cpp:24-28, 52-56, 102-108 | grouping 32 packets a lane was tried and reverted (T:2640-2647)
- HASH picks the group from the outer source + destination (or the source only, `--group-hash src`); the NIC chooses, no core does | - | S/doca_pipelines_esp_rr.cpp:30-35; RM:280-287 | HASH with a mask works on ConnectX-9, ROUND_ROBIN does not (INV:1222-1224)
- with the NIC's decryption: ROOT copies the SN bits, then decrypt, syndrome check, and ESP decap | - | S/doca_pipelines_esp_decap.cpp:25-38 | a generic decap action delivered nothing (S/doca_pipelines_esp_decap.cpp:40-41)

**P3.5 Why the order holds, and when it does not.** [ready]
- conditions: one SA (one SN sequence) a group; one packet a slot; no refused post; no loss before the lane | - | RM:316-321; INV:493-509 |
- then slot = SN: lane s mod N receives SN s as its (s div N)-th packet and posts it into slot s | - | DR:88-96 |
- evidence: a file sent as one flow comes back identical at 8 and 16 Mpps; one SA a group: 0 reordered, lanes even to one packet | - | F9 INV:487-488; F23 INV:1237-1241 |
- breaks with 32-packet slots (reordered up to 13,055 back; 6,370 chunks stranded); one refusal (the lane shifts for the rest of the run; 1,211 start-up refusals at `--txd` 2048 ended the order); two SAs in a group (12.4 %, adjacent swaps); one port-wide SA split by the hash (49 %) | - | F9 INV:489-509; F24 INV:1259-1271; RM:332-338 |
- repair: placement by SN (§4) |

**P3.6 Posting and doorbells.** [ready]
- the doorbell value is built once a burst from registers: index chosen so that PI = `wqe_ci`, DS = the slot | - | P/mlx5_tx.h:530-538, 552-585 | reading the WQE back had cost about 21 cycles a packet (F8 INV:451-457)
- each lane has its own doorbell record (master record + lane × record size); each ring writes the record, then one 64-bit store to the UAR; no lock | - | P/mlx5_trigger.c:537; CM/mlx5_common.h:433-441 | no CQ doorbell is written at all (INV:627-631)
- by default a lane rings once a send pass, or once every 8 packets when the ring is full | - | RM:863-865 |
- batching (`mu_sq_db_wqes`): ring every n slots, at most half a lane's slots in flight | about +1 Mpps on its own; with `mu_sq_comp_n` 64 36.2 Mpps | P/mlx5_tx.h:202-208, 1171-1172; P/mlx5_devx.c:1700-1717; F13 INV:655-682 | held slots are flushed by an empty burst after `--tx-drain-us` (100 µs): RTT p50 53 against 9 µs (RM:154, 873-876)

**P3.7 Completions.** [ready]
- one CQ a group, `cqe_n = slots / comp_n`, overrun ignored | - | P/mlx5_devx.c:1686, 1718 |
- a lane asks for a completion every comp_n of its own slots; all lanes ask on the same rows, so CQE n belongs to lane n mod N | default comp_n 8 at one packet a slot; campaigns use 128; ≥ 32 is what matters | P/mlx5.h:129-139; RM:177; F14 INV:717 | SUPERSEDED: the owner formula of T:2481
- each lane reads only its own CQEs (start at `cq_ci` = lane, step N; probe the newest, back off), "takes no lock and writes no shared state" | - | P/mlx5_tx.c:507-572; P/mlx5_trigger.c:564 | SUPERSEDED: the shared, locked read pass of 2026-09-08 (T:856-897), replaced 2026-10-04
- overrun safety: a lane posts slot k only after it consumed its own CQE for slot k − slots + N | - | P/mlx5_devx.c:1654-1659; P/mlx5_tx.h:709-716 | assumes CQEs come out in WQE order across lanes (P/mlx5_tx.c:508-509): firmware side, U1
- error CQEs only are serialised by a lock; the reset runs on the master | - | P/mlx5.h:1624-1636 |

**P3.8 Limits of the design** (for §8).
- one packet a slot runs at the send queue's WQE rate: about 43 M a second (F22); 32-packet slots carry more and lose the order (F9)
- the lane count is fixed in the firmware SQ (CL:58)
- Missing [U1]: what the firmware does with N doorbell records of one SQ; why N consecutive SQ numbers; which NIC models and firmware support it; what `max_multi_user_ggroup_size` (CM/mlx5_prm.h:1925, never read by the PMD) means; the assert when an SQ number reaches 0x8000 (F27).

## §5 Implementation (0.5 page)

**P5.1 PMD.** [ready]
- against DPDK v25.11: 18 files, +4,168 / −258 lines (prom-main a08bd797eb; the elastic branch da25c743db adds more) | - | `git diff --stat` |
- devargs `mu_sq_log_grp_size`, `mu_sq_comp_n`, `mu_sq_db_wqes`; for the software ring `sw_sq_log_grp_size`, `sw_sq_stride`, `sw_sq_inflight` | - | P/mlx5.c:83-102 |
- API: `rte_pmd_mlx5_txq_mu_group`, `rte_pmd_mlx5_tx_skip`, `rte_pmd_mlx5_txq_sw_sq_stats` | - | P/rte_pmd_mlx5.h:579-643 |

**P5.2 Steering.** [ready]
- a pipelines SDK on DOCA Flow 3.3, vendored; the mu_sq parts in `doca_pipelines_esp_rr.cpp`, `doca_pipelines_esp_decap.cpp`, `pipe_builder.*`, `pipeline_graph.*` | - | prom-dpdk `doca_pipelines_sdk/` | [check] vendored headers say 3.3.0087, the host has 3.3.0109
- the PF is probed through the DOCA DPDK bridge with the mu_sq devargs; the pipeline is installed after the port starts | - | RM:735-744 |

**P5.3 The test application.** [ready]
- C++17, one binary with a responder (the DUT) and a requester (the generator) role; `src/` 14,391 lines | - | CL:7; RM:1069-1092 |
- the generator encrypts with the NIC (one SA a source address) and checks each SA's SN order on return | - | F12; RM:979-1020 |

**P5.4 The baselines as built** (or in §6.1).
- RSS: plain queues, one SA a core where order is checked (`--steer-src`) | - | F35 |
- distributor: the master deals tokens (frame address + length) over `rte_ring`s and collects them in order; mbufs stay with the master; the best form also works on packets (`--dist-self`) | - | CL (software distributor) |
- software ring (sw-sq) in the same PMD: N queues on one plain SQ; stride placement (queue i's k-th slot = k·N + i), a done bitmap (one word a cache line), one try-lock for doorbell and completions, the holder re-checks the bitmap after unlocking | - | P/mlx5.h:1640-1727; P/mlx5_tx.h:850-976; F46 |
- the software ring's mempool must stay small: 262,143 mbufs (512 MB) drained the SQ at a third of its rate, 131,071 gave 72 Mpps | - | N:288-302; F33 | [check] a code comment blames the CQ size (P/mlx5_devx.c:1762-1771)

**P5.5 Disclosure.** The PMD changes, the application and the harnesses were written with a coding assistant: say
so where the venue asks (W10).

## §4 Keeping the order under loss (1.25 pages)

**P4.1 One lost packet misaligns a lane for good.** [ready]
- lane i posts its k-th packet into slot k·N + i, where k = the slots the lane has filled | - | DR:88-91 |
- the NIC sends SN s to lane s mod N; the SA starts at SN 0, so on a clean run slot = SN | - | DR:93-96 |
- a packet the lane never posts leaves its k one behind its SNs for the rest of the run: its packets go out one row early, rows mix, the empty slot holds the ring head and everything behind it strands | - | DR:98-103 |
- if a lane's last packets are lost, no later packet shows the gap | - | DR:124-126 |
- stream test: one refused packet on one lane swaps every pair from then on; with 32-packet slots 6,370 chunks were never sent, silently | - | F9 INV:489-506 |
- stranding happens if and only if a run dropped a packet: 0 of 79 clean runs, all 117 runs with a drop; RSS 0 in 154 | stranded medians at 100 ns: stride 7.8 K (2x2) / 21.7 K (2x4), mu_sq 5.5 K / 12.7 K | F35 INV:1762-1768 |
- reordered share after a drop: up to 50 % on a 2-lane ring, 75 % on a 4-lane ring; 24-42 % at 0 ns | - | F35 INV:1777-1779 |
- Figure F3 (diagram: a loss shifts a lane; placement by SN heals it) [W2]

**P4.2 Placement by sequence number (R1).** [ready]
- position = (SN − base) >> log2 N; a gap becomes empty slots (`rte_pmd_mlx5_tx_skip`), a late packet is freed, the position advances only by what the PMD accepted | - | F47 INV:2344-2348; DR:132-155 |
- needs one packet a slot, one SA per group, the first SN, and the SN visible to the application | - | DR:158-162 |
- smoke with injected silent losses: 0 reordered, 0 stranded, slots skipped = losses | 2,816 injected; 89,949 = 58,087 + 31,862 | F47 INV:2353-2356 | 1 ring × 2 lanes, 8 Mpps
- cost where the cores limit: −4.4 % (mu_sq, 22.5 → 21.5 Mpps), −4.7 % (stride, 21.25 → 20.25), about 20 busy cycles a packet | - | F47 INV:2366-2376 | 2x2, 100 ns | [check] DR:57 gives R1's own cost as 16 cycles at 0 ns (INV:2509)
- under 1.05-1.5 × overload at 100 ns: 0 reordered in 46 runs (recovery off: 42.8 %) | - | F47 INV:2371-2381 | forwarding 5-11 % below recovery off

**P4.3 Under overload every lost SN still takes a slot.** [ready]
- posted + empty = offered within 0.1 % | 20.78 + 11.48 = 32.26 for 32.25 offered | F47 INV:2382-2384 |
- at 0 ns R1 alone collapses: at 1.05 × mu_sq 37 Mpps, stride 27; from 1.1 × 0.01-2; recovery off keeps 62-71 | - | F47 INV:2369 |
- why: from 1.1 × the rings post 70.2-70.9 M empty slots a second, their limit, below the offered SN rate, so each lane stays a ring behind and frees every packet | - | F47 INV:2385-2394; DR:318-326 |

**P4.4 Overload guard and idle pad.** [ready]
- guard: after a short skip the lane retries every 10 µs; once short skips last the guard time (10 ms) it places by fill count | - | DR:341-353 |
- forwarded with the guard at 1.05 ×: 66.0 / 67.5 Mpps (mu_sq / stride) against 39.5 / 41.1 for R1 alone and 62.8 / 67.0 with recovery off; at 1.2 ×: 64.9 / 64.8 against 0.02 / 0.45 and 69.2 / 71.5 | - | F47b INV:2438-2444 | 76 runs
- a trip costs the order: 14-19.5 % reordered, all 4 lanes trip in 16 of 16 runs from 1.05 ×, none below | - | F47b INV:2445-2446 |
- no false trips: 65.5 Mpps in order through 96-230 K empty slots; 0 trips in 12 runs at 100 ns | - | F47b INV:2447-2450 |
- idle pad: an idle lane pads to max_j(posted_j − (i > j ? 1 : 0)); 0 stranded in 36 of 36 runs; R1 alone strands up to 98 | - | DR:363-368; F47b INV:2451-2452 |
- after a trip the align step brings the lanes into step under traffic (a ring 25-75 % out of order goes to 0) | - | F52 | only in the elastic loop; with the plain loop a tripped ring needs a restart [check: stale text DR:356, RM:185, INV:2464-2465]
- model test: `src/snrec.hpp` against a mocked PMD, 19 cases (every slot empty or holding its own SN, the wire in SN order, each mbuf sent or freed once) | - | DR:386-398 | shows the mechanism, not the rates

**P4.5 The sequence number behind the NIC's decryption.** [ready]
- the decryption removes the ESP header; three carriers tried | - | F50, F55, F56 |
- metadata: +34 cycles a packet for mu_sq (124.0 → 158.1 at 58.95 Mpps); the NIC's copy alone costs it: a per-packet value ends RX CQE compression | - | F50 INV:2505-2512, 2533-2537 | [check] the title says 34-46
- the lane strips ESP itself: +43.3 / +44.8 cycles (mu_sq / sw-sq) at 40 Mpps | - | F55 INV:2758-2761 | needs `DOCA_FLOW_RSS_IPV4` in the forward; with the automatic type every decrypted packet is dropped as a steering miss (INV:2763-2767)
- the destination MAC carries SN bits 31..0 and 16 SPI bits: +9.1 (mu_sq), +8.8 (sw-sq) cycles at 40 Mpps; +10.4 at 58.95 for mu_sq | correct on 112.7 M packets | F56 INV:2786-2807; F57 INV:2863-2864 |
- limits: two SAs must differ in the low 16 bits of their SPI | - | F56 INV:2815-2817 |
- Missing: the campaign over loss rate, pattern, layout and engine [waits M9]; figure F9.

## §6 Evaluation (4 pages)

**P6.1 Testbed.** [ready]
- two hosts, Xeon Silver 4314 at 2.4 GHz without turbo, ConnectX-9 400 Gb/s, PCIe Gen4 x16 | - | TP:11-13 | the generator's link reads "downgraded"
- NIC firmware 82.48.455; DOCA Flow 3.3; DPDK 26.0 (the PMD fork) and 26.1 (generator) | - | INV:1423-1424, 2531; TP:14 |
- generator: the test application's requester role with the NIC's ESP encryption | limits: about 50 Mpps with 4 SAs, 55 Mpps at 256 B, 65 on the trace; receiving one 5-tuple 15.3-16.5 M/s | INV:2266, 1490, 2048, 1931 | points the generator caps are lower bounds ("≥")
- work knob: busy-wait in 29 ns steps; the 50 / 100 / 200 ns of finding 18 spun 80 / 139 / 226 | - | F27 INV:1387-1392 | report the measured spin
- configuration of record (decided 2026-11-25): mu_sq and sw-sq in the elastic loop with recovery on (placement by SN, guard, idle pad); RSS and the distributor on the same build in their own loops | costs: loop ≤ 2.6 cycles (F51), R1 4.4-4.7 % where cores limit (F47) | [../action-items.md](../action-items.md) C3 |
- Missing: the rest of the method paragraph (verdict, runs, core counting) [waits C3].

**P6.2 One heavy flow (figure F1).** [ready in parts; waits M4]
- through NAT, 2 rings: RSS2 17, MUSQ2x2 28 (1.65 ×), SWSQ2x2 24 (1.41 ×, 0.86 of mu_sq) | per core: RSS 17.0 at 141 cycles, mu_sq lane 14.0 at 171, stride lane 12.0 at 199 | F38 INV:1915-1926 |
- 4 lanes a ring: MUSQ2x4 42 = SWSQ2x4 42 (2.47 × RSS2); overloaded both forward 42.75, the NIC's rate from one ring | - | F39 INV:1954-1970 | cores not full: the ring limits
- through LB: RSS2 24, MUSQ2x2 38, SWSQ2x2 32, both 2x4 cases 42 | - | F42 INV:2089 |
- one SA of 256 connections at 55 Mpps: on its ring 43.3-44.4 forwarded; in RSS mode behind the decryption 55 on the same 4 cores; RTT p99 < 512 → < 32 µs | - | F58 INV:2889, 2911-2914 | **risk:** RSS on inner flows wins when the SA carries many inner flows; the paper must state the regime
- Missing: the distributor with one flow; inner RSS at equal cores; one sweep over 1-8 cores [M4]. The software ring equals mu_sq at 4 lanes: say what mu_sq adds there [M3, U4].

**P6.3 Per-packet work.** [ready]
- MUSQ2x2 vs RSS2 with work: 1.8-1.9 × on twice the cores; a mu_sq core carries 0.86-0.97 of an RSS core | about 20 cycles (8 ns) more a packet | F28 INV:1443-1451 | [check] RSS2 at 0 ns is 65.5, not 57.5 (F35 INV:1757-1759); the 0 ns ratio is 1.13
- equal total cores against the distributor (1 master + N−1 workers), 128 B: 0 ns mu_sq / dist / plain 41.1 / 32.7 / 65.1 (2 cores), 42.6 / 34.4 / 80 (4), 39.3 / 34.7 / 80 (8); at 800 ns 2.3 / 1.2 / 2.4, 4.6 / 3.6 / 4.8, 9.3 / 8.4 / 9.5 | - | F18 INV:924-929 | saturation runs, 1-6 % optimistic (INV:956)
- best distributor within ±2 % of mu_sq from 50 / 100 / 200 ns at 2 / 4 / 8 cores | - | F20 INV:1072-1084 | counted by workers see P2.3
- software ring: SWSQ2x2 0.94 of MUSQ2x2 from 20 ns, about 24 cycles more a packet than a lane | - | F32 INV:1608-1616 | stride against mu_sq at 100 ns: 0.94 (2x2), 0.92 (2x4) (F35 INV:1749-1754)
- 4 lanes a ring: MUSQ2x4 1.98-2.0 × MUSQ2x2 from 70 ns; 8 lanes: MUSQ2x8 flat at 46.5-50 | - | F30 INV:1516-1527 |
- Figure F4 [ready, W2]

**P6.4 Scaling with rings and lanes (figure F5).** [ready in parts; waits M4, M10]
- 1 / 2 / 4 rings: 44 / 75 / 105 Mpps without loss, about 46 / 77.5 / 107 at most; per ring 46 / 38.8 / 26.8 | - | F25 INV:1308-1310 | what the rings share is not settled (INV:1329-1331)
- ring 0 drops from 45.59 to 38.92 Mpps as ring 1 goes from 0 to 36; not doorbells, not ring 1's events | - | F26 INV:1345-1350 |
- one send queue does about 43 M one-packet WQEs a second; the same plain queue carries 62.1 Mpps with multi-packet WQEs | - | F22 INV:1184-1190 | the limit is the WQE rate, plain or shared
- lanes a ring at 0 ns: 75.5 / 71.5 / 50 for 2 / 4 / 8 lanes (two rings) | - | F30 INV:1523-1524 | the 8-lane loss is open [M10]

**P6.5 Latency (figure F6).** [waits M5; spot values only]
- no work, 16 Mpps: mu_sq and distributor p50 8-9 µs, p99 11-13; plain 6-8 / 9-12 | at 30 Mpps 11-13 / 14-18 | F18 INV:965-969 | immediate mode
- `--db-wqes 128` raises p50 to 18 / 29 / 53 µs at 2 / 4 / 8 lanes | - | F18 INV:969-971 | throughput and latency settings differ today [C3 f]
- software ring 1x8 within 1 µs of mu_sq at p50 and p99.9 (8 and 10-11 µs at 8 Mpps), maximum 19 µs | - | F45 INV:2284-2288 |

**P6.6 Network functions and real traffic (table T2, figure F7).** [ready; trace waits M7]
- NAT, Mpps, RSS2 / MUSQ2x2 / SWSQ2x2 / MUSQ2x4 / SWSQ2x4: 1 flow 17 / 28 / 24 / 42 / 42; 2 flows 34 / 58 / 52 / 72 / 72; 3 flows (2:1) 26 / 44 / 38 / 56 / 56; 20 flows 36 / 58 / 52 / 72 / 72; trace 20 / **44** / **36** / ≥ 64 / ≥ 64 | - | F43 INV:2148-2152 and its correction of 2026-11-25 | the trace column re-judged with NIC discards ([rejudge](rejudge/README.md)); was 48 / 40
- LB, same columns: 1 flow 24 / 38 / 32 / 42 / 42; 2 flows 48 / 68 / 66 / 72 / 72; 3 flows 36 / 52 / 48 / 58 / 56; 5 flows 42 / 58 / 54 / 60 / 60; trace 36 / ≥ 60 / 58 / ≥ 60 / ≥ 60 | - | F42 INV:2089-2093 |
- the distributor column: only 2 SAs through NAT (P2.3) [M4, S1]
- trace, reordered within flows with nothing lost: mu_sq 2.0 % at 24 Mpps → 5.7 % at 68, stride 1.8 → 5.9; RSS 0 | - | F41 INV:2049; F36 |
- likely cause: an SA whose outer destination varies reaches the DUT out of order already: 1.81 % on RSS cores, 6.34 % on mu_sq lanes at 40 Mpps; 0 with a fixed destination; end to end mu_sq 8.7 %, RSS2 1.6 % | - | F34 INV:1712-1728 | raw runs lost; which NIC loses the order not separated. **Risk:** claim 2 needs M7

**P6.7 Frame size (figure F8, appendix candidate).** [ready]
- RSS2 / MUSQ2x2 / SWSQ2x2: 64 B 65 / 65 / 65; 128 B 64 / 67 / 67.5; 512 B 38.5 / 35.5 / 35.5; 1024 B 22.5 for all; 1484 B 16.5 / 17 / 17 | - | F44 INV:2205-2209 |
- from 1024 B every design is bound by the DUT's PCIe (23-25 GB/s each way) | - | F44 INV:2219-2221 |
- [check] F44's 128 B maxima (65-67.5) are 10 % below the earlier 74-75.5; not isolated (INV:2224-2226)

**P6.8 Loss (figure F9).** [waits M9] Facts so far in §4.

**P6.9 Uneven work (figure F10).** [waits M6] No measurement yet beyond single `exp:` points.

**P6.10 The software ring under stress (figure F11).** [ready in parts; waits M3]
- lock contention follows attempts per lock: doorbell busy about 0.1 at 0.25 M attempts a lock a second, 0.8-0.85 at 5-8.5 M | - | F45 INV:2251-2252 |
- maxima stride / claims / mu_sq: 8 contenders 41.5 / 41 / 34 Mpps | - | F45 INV:2262-2264 | the 8-lane mu_sq loss again [M10]
- immediate mode at 1x8 costs +250 to +914 cycles a packet over mu_sq | - | F45 INV:2271-2274 |
- missed-doorbell fix: stranding in 28 of 155 clean runs → 0 of 157, maxima within one step | - | F46 INV:2312-2323 |
- Missing: a stalled lock holder, lock hold times [M3]; the best lock [S3].

**P6.11 Where a lane's cycles go (table T3).** [waits S2] [check] the published differences disagree: about 20 (F28), 8 (F32, the hardware merge), 31-35 (F35), +30 (F38) cycles.

## §7 Adapting at run time (0.75 page)

**P7.1 Lanes move between cores.** [ready]
- 264 hand-overs under load, nothing lost, refused or reordered; 1.2-2.2 µs p50, 5.5 µs at most | - | F51 INV:2549-2551 |
- the elastic loop costs −0.2 to +1.6 cycles a packet, +1.9 to +2.6 with recovery | - | F51 INV:2554-2555 |
- 4 lanes: 1 core 20 Mpps, 2 cores 40, in order | - | F51 INV:2562-2567 | 0 ns, 162 B
- a core joins a loaded group in 4-12 µs, 0 lost or reordered | - | F58 INV:2885 |

**P7.2 Flows move between rings.** [ready]
- bucket re-point under traffic 1.6-3.3 µs p50, 9.2 µs at most, 0 of 1.13 billion packets lost | - | F50 INV:2517-2521 |
- the moved flow's new ring is in step from its first slot in 24 of 24 moves | - | F52 INV:2612-2628 |
- leaving the old ring: the drain is seen 30-55 µs after the update; the new lanes are held 55-73 µs | - | F52 INV:2650-2658 |

**P7.3 Fallback to RSS.** [ready]
- gate update 5.8-7.2 µs to RSS, 4.1-4.7 µs back; nothing lost up to 25 Mpps a group | - | F57 INV:2837-2862 | [check] 5-7 vs 4-7 µs in the title and README
- one SA beyond its ring: 43-44 → 55 Mpps on the same 4 cores | - | F58 INV:2911-2914 |
- the gate decides the price: fast 0 lost / about 15,400 reordered; strict about 16,300 lost / 0 reordered | - | F58 INV:2915-2921 |

**P7.4 A policy takes the steps.** [ready]
- decides every 100 ms, acts within 0.1-0.3 s; 20-30 times less loss than steps scripted seconds late | - | F59 INV:2935-2961 |
- cannot anticipate: a move after the overload loses 2.3-3.1 M packets where a step scripted ahead loses 0 | - | F59 INV:2951, 2960-2961 |
- growth only; shrinking, anticipation and undo on hardware are open | - | F59 INV:2981 |
- Figure F13 (time series) [waits M12]: today two runs a point (F58, F59); M12 gives 5 and adds cores leaving under load, a flow moving back, a move into a loaded group.

## §8 Discussion and limits (0.5 page)

- one-packet slots: a ring runs at one send queue's WQE rate, about 43 M a second (F22)
- strict order needs one SA a ring: a ring shared by two SAs is 21 % out of SN order, 70 % when overloaded (F52 INV:2594)
- needs a sequence number in the packet that the NIC reads; only ESP tested
- a rekey needs a restart today; the decrypting direction only
- per-flow state of an NF is touched by N cores [S5]
- one testbed, one NIC model, one firmware; the firmware asserts when a send-queue number reaches 0x8000 (F27 INV:1423-1424)
- generator-bound points are lower bounds; order checks at high rates saw part of the responses (F57)
- threats to validity: verdict rules changed over time (list below); the PMD builds differ until B9

## §9 Related work (0.5 page)

Groups in [outline.md](outline.md) §7. Reading notes and the comparison table come from C4.

---

## Numbers to settle before writing (C3)

| # | What disagrees | Where | Settle by |
|---|---|---|---|
| 1 | RSS2 at 0 ns: 57.5 (F28, F32's "1.5-2.3 × RSS2") against 65.5 (F35's correction) | INV:1443, 1757-1759 | use 65.5; recompute F32's ratio |
| 2 | RSS2 at 50 / 60 ns: the cell "17.6, 18.5" and the ratio row "1.84, 1.93" are in opposite order | F28 INV:1444-1445; F30 INV:1518; F32 INV:1606 | read the raw rows |
| 3 | mu_sq's cycles over an RSS core: about 20 (F28), 8 (F32), 31-35 (F35), +30 (F38); F18 gives +75 against +65 | INV:935-947, 1449, 1616, 1754 | S2, one method |
| 4 | one ring's ceiling: 43.7 (F22), 44.0 (F24 citing F22), 44-46 (F39), 42-46 (F49, F51), 42.75 (F39, 4 lanes) | - | M10; one definition (lossless or most) |
| 5 | MUSQ2x2 at 0 ns: 75.5 (F27, F28), 75 (F24, F34), 74 (F35), 65-67 (F44) | - | M1 anchor; F44's 10 % gap is open |
| 6 | software ring 8 lanes: 1.23 × MUSQ2x8 (F33) against 1.22 × (F45) | - | cite one |
| 7 | F36 title "3-4 %" against 2.7-3.8 % in its body | INV:1834-1839 | body |
| 8 | F41: RSS2's busier core "about 14.4 Mpps" at 166 cycles is an overload figure; at the maximum it is 10.4 (F43 uses 10.4 at 227) | F41; trace2sa README | use the maximum's numbers |
| 9 | F20 against F18 in a few cells (21.1 vs 21.2, 34.7 vs 34.8, 17.4 vs 17.5) | F18, F20 | one table |
| 10 | stranding "0 of 79 clean runs" (F35) against "finding 35's 3-5 %" (F45, from the campaign README) | F35, F45 | different measures: say which |
| 11 | metadata cost: title 34-46, body 34 (46 is with the decryption) | F50 | state both conditions |
| 12 | gate update: 5-7 µs (F57 title), 4-7 µs (README) | F57 | 5.8-7.2 to RSS, 4.1-4.7 back |
| 13 | a tripped ring "needs a restart" (DR:356, RM:185, INV:2464-2465) against the align step (F52) | - | fix the stale text |
| 14 | design notes in prom-dpdk `MUSQ_TEST_RESULTS.md` that the code replaced: whole SN copied, NOP-prefilled tail, the CQE owner formula, a locked shared read pass | T:22-23, 2474-2483, 2481, 856-897 | cite the code |
| 15 | why a software ring drained at a third: the mempool (NOTES) or the CQ size (code comment) | N:288-302; P/mlx5_devx.c:1762-1771 | the mempool (F33); fix the comment |
| 17 | verdict rules: whole run (F27-35) against steady windows (F36-46); up to about 20 % apart on the same runs | [rejudge/README.md](rejudge/README.md) | [method.md](method.md) (b), M2 |
| 18 | maxima that drop under the steady rule with NIC discards: F22 `musq2` 41 → 38, `app_2rx_1wqe` 38 → 36; F24-26 `rss2` 60 → 55, `ctl_plain2q` 60 → 50 | [rejudge/groups.csv](rejudge/groups.csv) | use the lower values or rerun |
| 16 | DOCA version: vendored headers 3.3.0087, host 3.3.0109 | prom-dpdk `doca_pipelines_sdk/include/doca_version.h:50` | read it on the DUT at B9 |
