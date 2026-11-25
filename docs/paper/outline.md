# Paper outline and claims (draft for sign-off)

Action item C1 of [action-items.md](../action-items.md), drafted 2026-11-24. It is planning material, not paper text.
The story is the one chosen that day: **mu_sq, the NIC feature**; sw-sq, the distributor and RSS are baselines; the
elastic layout is a short section. Finding numbers refer to [musq-investigation.md](../musq-investigation.md); item
codes (M3, S2, ...) to the action list. Sign-off is decision U3.

**Target and roles (decided 2026-11-24):** NSDI '28, spring deadline, 12 pages plus references and appendices,
double-blind. The author writes the text. This outline and its fact sheets are notes to write from: claims, numbers
and their sources, not sentences to copy.

## 1. Thesis

One heavy flow, such as an IPsec tunnel, can use N cores and still leave in its original order when the N cores
share one send queue of the NIC and the NIC deals the flow's packets to them by sequence number. No core orders
packets in software.

**What the thesis does not yet stand on** (the three risks of the action list):
- that this beats doing the same in software (M3, then decision U4);
- that the order holds on real traffic (M7, M8);
- when it beats RSS on the inner flows behind the NIC's decryption (M4).

## 2. Contributions, as they can be claimed today

| # | Contribution | State |
|---|---|---|
| 1 | The mechanism: a send ring shared by per-core lanes, the NIC's round robin by sequence number on receive, and the argument for why the order holds | Built and measured (findings 5, 9, 23-25). The firmware's side needs a description from NVIDIA (U1). |
| 2 | What breaks the order, and how to keep it: loss, refused posts, idle lanes; placement by sequence number, an overload guard, an idle pad; carrying the sequence number past the NIC's decryption | Built (findings 47, 47b, 56). The campaign is M9. |
| 3 | An evaluation against RSS, a software distributor and the same ring built in software: when it wins, what a lane costs, where a ring stops | Throughput is measured; latency, scaling at equal cores, repeats and stress are M3-M11. |
| 4 | Short: changing the layout while traffic runs (cores join, flows move to another ring, fallback to RSS, a policy that decides) | Built and demonstrated (findings 51-59). |

If M3 shows no advantage over the software ring, contribution 3 changes from "cheaper than software" to "the same
ring in hardware and in software, compared", and the software ring becomes a second design in the paper (U4).

## 3. Sections, with a 12-page budget

| § | Section | Pages | Content | Source |
|---|---|---|---|---|
| 1 | Introduction | 1 | The problem, the idea, the headline numbers, contributions | written last (W8) |
| 2 | Background and motivation | 1.25 | Heavy flows on IPsec gateways; RSS cannot split a flow; what ordering in software costs; figure F1 | findings 38-40, M4 |
| 3 | Design | 2.5 | Ring, lanes, slots; steering by sequence number; why the order holds and under which conditions; completions and doorbells; several rings; limits | `docs/musq-design.md` (B8) |
| 4 | Keeping the order under loss | 1.25 | What puts lanes out of step; placement by sequence number; guard; idle pad; the sequence number behind the decryption | `docs/drop-recovery-design.md` |
| 5 | Implementation | 0.5 | PMD, steering pipeline, test application; what was built with a coding assistant | B8 |
| 6 | Evaluation | 4 | See section 4 below | findings, M1-M11 |
| 7 | Adapting at run time | 0.75 | Hand-over of lanes, moving flows, RSS fallback, the policy; one time series | `docs/elastic-design.md` (B7), findings 51-59 |
| 8 | Discussion and limits | 0.5 | See section 6 below | W8 |
| 9 | Related work | 0.5 | See section 7 below | C4 |

## 4. Evaluation: questions, figures, and what each has

"Ready" means measured and written as a finding; it still passes through C3 (one verdict rule, re-judged) and M1 (the
anchor check on the frozen builds).

| Id | Question | Figure or table | Evidence | State |
|---|---|---|---|---|
| F1 | Does one heavy flow scale with cores? | Throughput against cores, one flow: RSS, inner RSS, distributor, software ring, mu_sq | findings 38, 39 (one flow through NAT: RSS 17, 2 lanes 28, 4 lanes 42 Mpps) | points only; M4 |
| F2 | - | Diagram: ring, lanes, slots, the NIC's round robin | - | to draw (W2) |
| F3 | - | Diagram: how a loss shifts the order, and how placement by sequence number heals it | - | to draw (W2) |
| F4 | How much per-packet work can it carry? | Throughput against work, 2, 4, 8 cores | findings 18-20, 27-33, 35 | ready |
| F5 | Does it scale at equal cores? | Throughput against cores, 0 and 100 ns | findings 15, 16, 25, 30, 33 at different settings | M4 |
| F6 | What does it do to latency? | p50, p99, p99.9 against load | spot loads (18-20, 31, 45, 46, 58) | M5 |
| T2 | Does it hold through network functions? | NAT and LB by number of flows | findings 37-43, 34 | ready except the distributor column (M4, S1) |
| F7 | Does it hold on real traffic, in order? | Throughput and reordered share on the trace | findings 36, 41-43 | M7 |
| F8 | How does frame size change it? | Throughput against frame size | finding 44 | ready |
| F9 | What does a loss cost? | Reordered and stranded packets against loss rate, recovery off and on | findings 47, 47b, 50 | points only; M9 |
| F10 | What does uneven work cost? | Throughput and tail with bimodal work and one slow lane | finding 18 (`exp:`), 35 | M6 |
| F11 | How does the software ring behave under stress? | Lock contention; a stalled lock holder | findings 45, 46 | M3, S3 |
| T3 | Where do a lane's extra cycles go? | Cycles a packet by step | findings 28, 32 (+20 and +24 cycles) | S2 |
| F12 | Where does a ring stop? | 1, 2, 4 rings; a plain queue like for like | findings 22, 25, 26 | M10, S4 |
| F13 | Does the layout adapt? | Time series: a flow joins, a ring overloads | findings 58, 59 | data exists; rerun with 5 runs and the missing directions (M12) |

Thirteen figures do not fit in four pages. First to go to an appendix or out: F8, F12's ring-sharing part, T3.

## 5. The questions a reviewer will ask

| # | Question | Where it is answered |
|---|---|---|
| 1 | The NIC can decrypt and then RSS the inner flows. Why share a queue? | M4 measures it; finding 58 shows inner RSS ahead for an SA of 256 connections. The paper has to state the regime: few heavy inner flows, or inner flows that the NIC cannot see. |
| 2 | The software ring does the same. Why hardware? | M3, S2, S3, then U4. Today's data: equal throughput, software ahead at 8 lanes (findings 33, 45). |
| 3 | A distributor needs no special NIC. | Findings 18-21, 34; M4 adds one flow. By the project's rule (workers against lanes) the distributor with a working master is ahead with work; the paper shows both ways of counting (U7). |
| 4 | Does the order really hold on real traffic? | M7, M8. Finding 34: an SA with varying outer addresses reaches the DUT out of order already. |
| 5 | What happens when a packet is lost? | Section 4 of the paper; M9. |
| 6 | Is the 43 Mpps of one ring fundamental? | M10: it is the send queue's rate of one-packet WQEs (a plain queue has it too). Larger slots would lift it (X1, U8). |
| 7 | Baselines at equal cores and at their best settings? | M4, C3. |
| 8 | Latency, tail latency? | M5. |
| 9 | One slow packet blocks the ring. | M6. |
| 10 | A stateful NF shares state across the cores of one flow. | S5; otherwise a stated limit. |
| 11 | Only ESP? | Limit: the mechanism needs a per-flow sequence number that the NIC can read. Which other protocols carry one is to be checked (C4). |
| 12 | Rekeying, anti-replay, the encrypting direction? | Limits (section 6). |
| 13 | Can anyone reproduce it? | U1: firmware and PMD availability. One testbed, one NIC model. |
| 14 | Error bars? | C3 (g), M11. |

## 6. Limits the paper states

- One-packet slots: a ring runs at the send queue's WQE rate, about 43 Mpps.
- Strict order needs one SA per ring; a ring shared by two SAs is out of SN order (finding 52).
- A sequence number in the packet is required; tested with ESP only.
- A rekey needs a restart of the responder today.
- The decrypting direction only; the test application answers, it does not encrypt.
- Per-flow state in an NF is touched by N cores.
- One testbed (two hosts, one NIC model, one firmware); generator-bound points are lower bounds.
- The firmware asserts when a send-queue number reaches 0x8000 (finding 27): reported to the vendor (U1).

## 7. Related work: the groups to cover (C4 reads each source)

| Group | Starting points | Against mu_sq |
|---|---|---|
| Flow-level balancing | RSS, RSS++ | Cannot split one flow |
| Packet-level spraying | Sprayer and successors | Splits a flow; order and per-flow state are the problem |
| Software ordering | DPDK distributor, reorder library, eventdev ordered queues | A core or a reorder buffer does the ordering |
| Shared rings | shRing (shared receive rings) | The same structure on the receive side, for memory; the software ring baseline follows it |
| Ordered scheduling in hardware | event devices with ordered scheduling | The device orders; to compare by mechanism |
| IPsec on many cores | per-CPU child SAs | Changes the protocol: several SAs instead of one; needs both ends |

## 8. Names

| Internal | In the paper | Note |
|---|---|---|
| mu_sq, MUSQ, PROM | the system's name: to be chosen (U3) | "PROM" and "mu_sq" may identify the authors in a double-blind submission |
| lane | lane | one core's share of the ring: every N-th slot |
| ring | ring, or shared send queue | |
| slot | slot | one WQE position; one packet in every ordered result |
| group | group | one ring with its lanes and the RX queues that feed them |
| MUSQ GxN | G rings × N lanes | |
| sw-sq stride | software ring | the baseline built after shRing |
| `--dist-self` distributor | distributor (the master also works) | |
| RSS2, RSS4 | RSS on 2, 4 cores | |
| R1, guard, idle pad | placement by sequence number, overload guard, idle pad | |
| elastic layout | run-time layout changes | |
| danger50, danger51 | generator, DUT | |
