# Drop recovery for the shared TX queue: taxonomy and design

Work-plan rows 1.1 (taxonomy) and 1.2 (design), [work-plan-2026-11.md](work-plan-2026-11.md). Written 2026-11-21.
Status (2026-11-21):
- **M1 agreed** with these choices:
  - stages 1-2 now;
  - R2 may read sibling lane state on an idle tick only;
  - the 1.3 spike tries both A and C.
- **Stages 1-2 are implemented and checked offline**, with no traffic run yet:
  - `--sn-recovery`, `--sn-base`, `--test-rx-loss` and `--test-stall-us` in `src/snrec.hpp`, `src/responder.cpp`,
    `src/lane_epoch.cpp` and `src/config.cpp`;
  - build-ppw1, build-nodoca-ppw1 and build-ppw1-o3 build cleanly;
  - `--dry-run` passes for valid layouts and refuses 14 invalid ones;
  - a model test with the PMD mocked passes 9 of 9 cases, and fails 7 of 9 with R1 bypassed, as it should (§7).
- **Smoke on hardware (2026-11-21, `results/drop-recovery-smoke-2026-11-21/`):**
  - mu_sq 1x2 and stride 1x2 at 8 Mpps;
  - with silent losses on one lane (1 in 10^4, or a 2 ms/s stall that overruns its RX ring), R1 gives 0 reorders and
    0 stranded, and the slots skipped equal the losses exactly;
  - R1 off: 42.8 % reordered, one packet stranded per loss.
- **Throughput test (2026-11-21, `results/r1-throughput-2026-11-21/`, finding 47):** 2 rings × 2 lanes, mu_sq and
  stride, 0 and 100 ns of work.
  - **100 ns (the cores limit):**
    - the maximum costs 4.4 % (mu_sq) and 4.7 % (stride), about 20 busy cycles a packet;
    - under 1.05-1.5 × overload, 0 reorders in all 46 runs (R1 off: 42.8 %), and at most 38 stranded;
    - forwarding is 5-11 % below R1 off.
  - **0 ns (the rings limit):**
    - **R1 collapses under overload:** 37 Mpps at 1.05 × and about 0 from 1.1 × for mu_sq; 27 and 0.2-2 Mpps for
      stride. R1 off keeps 62-71 Mpps.
    - The cause is that every SN takes a ring slot, sent or not. Past the rings' slot rate the lanes stay a ring
      behind and free every packet. Near the rings' maximum, R1 heals start-up losses, and every pass is in order.
  - **Counter fix (step 0 of the test):**
    - each gap slot is counted once;
    - a gap still to be skipped is no longer "Drops not skipped";
    - new "SN skip short" (skip calls that got fewer slots than asked).

    "SN gap slots" still misses refused positions below a gap already counted (up to 1.7 % in runs with TX refusals).
    "Slots skipped" is exact.
- **Open:**
  - an overload guard for R1 where the rings limit (§8);
  - the second counter fix;
  - R2 for the tail case (a loss just before traffic stops strands up to tens of packets).

## 1. Why one loss misaligns the lanes

In a group of N lanes (mu_sq, or `--sw-sq N --sw-sq-stride`) with one packet per slot, lane i posts its k-th
packet into ring slot k·N + i. The PMD keeps k itself: `txq->sw_next` for the shared SQ
(`mlx5_tx_sw_claim`, `mlx5_tx.h`), the lane's `wqe_ci` for mu_sq. In other words, **k is the number of slots the
lane has filled so far.**

The NIC's round robin (esp_rr, `doca_pipelines_esp_rr.cpp`) sends ESP sequence number s to lane `s & (N-1)` (with
`log_burst` 0, which one packet per slot uses). Both requesters start their SA at SN 0 (`esp_hw.cpp`
`sn_initial = 0`, `requester.cpp` `next_sn = 0`). On a clean run, lane i therefore fills slot k·N + i with SN
k·N + i: **slot = SN**. That is why finding 35 found every clean run in exact order.

Any packet that its lane never posts breaks this: the lane's count k falls one behind its SNs for the rest of the
run. From then on:
- the packets of that lane go out one row early;
- the group's rows mix SNs from different rounds (finding 35: 24-75 % of the responses reordered);
- at the end, the lane's missing slot holds the ring head, and everything the other lanes posted behind it strands
  (finding 35: tens to 21.7 K packets).

`rte_pmd_mlx5_tx_skip` (finding 36) fixes this only for packets the application itself drops: it posts an empty slot
in their place.

## 2. Taxonomy (row 1.1)

| # | Where the packet is lost | Counter today | Does the lane know? | Today | With R1 (below) |
|---|---|---|---|---|---|
| a | Before the DUT: generator, wire, switch | requester sent − DUT `rx_phy_packets` ("offered") | SN gap at the next packet of the lane | misaligns | skipped |
| b | NIC port buffer, before steering | `rx_prio0_buf_discard_packets` ("NIC discards", finding 44) | SN gap | misaligns | skipped |
| c | RX queue out of descriptors: a slow or stalled lane (finding 10: a 240 µs stall overflows 4,096), overload (finding 35) | `imissed` ("RX missed") | SN gap | misaligns | skipped |
| d | No mbuf to refill the RX ring (finding 31's pool drain) | `rx_nombuf` | SN gap | misaligns | skipped |
| e | The NF drops it (`--nf-miss drop`), `--test-drop-every` | `app_drops` | yes, in the app | **fixed** by the slot skip (finding 36) | skipped at its SN's place |
| f | TX refused: ring or in-flight bound full | `tx_drops` ("TX refused") | yes | **misaligns**: the packet is freed and its slot never claimed | the lane's position does not advance; the gap is skipped at the next packet |
| g | Skip refused (no room), finding 36 stride 1x2 at 8 % | `skip_fail` ("Drops not skipped") | yes | misaligns | retried at the next packet |
| h | Start of traffic: any of b, c, f while the rings fill | as above | as above | misaligns: sets the strict max (findings 24, 35) | as above |
| i | Not a loss: a packet without an SN on a lane (ARP, LLDP) | none | yes | shifts the lane one slot *ahead* | not placed; dropped and counted |
| j | Not a loss: SNs reach a lane out of order (finding 36's likely cause of reorders without loss) | none (`--rx-sn-check` without decap) | yes, an SN below the lane's position | the two packets swap slots | eager: the late one is dropped; window (R1-W): repaired |
| k | The SA restarts on a reused DUT (next run, rekey) | none | yes, a large backward jump | misaligns (hence "fresh DUT per run") | detected and counted; still needs a DUT restart |

In a–d the packet never reaches the lane, so only the SN can reveal it. In e–g the app knows about the loss but
mishandles f and g today. The one case no lane can see is a loss of a lane's *last* packets before traffic stops or
pauses. Nothing later arrives on that lane, so it never sees a gap. R2 handles that case.

## 3. Design

### R1: SN-indexed placement (lane-local, no PMD change)

The idea is to make "slot = SN" explicit. Lane i places packet s at its position k(s) = s >> log2(N), instead of at
its fill count.

Each lane holds a little private state on its own cache line:
- `next`: the PMD's position for the lane, i.e. slots posted plus skipped, 64 bits;
- the SN's high bits, to extend 32-bit SNs past the 2^32 wrap (61 s at 70 Mpps; soak runs reach it);
- the counters below.

Per packet, after the NF:
- **k == next:** post it as today. This is the fast path: one 32-bit header load (bytes 38-41, the line the header
  swap already touches), one shift and one compare.
- **k > next:** first emit k − next holes (`nullptr`) into the TX burst, then the packet. `tx_send_holes` already
  turns runs of holes into `rte_pmd_mlx5_tx_skip` at their place.
- **k < next:** the packet is late. Its slot was skipped or the lane is past it, so it is freed and counted. A jump of
  more than 2^20 positions back counts as an SA restart (k).
- **SN not ≡ lane (mod N), or no ESP header:** freed and counted (i). This should never happen on esp_rr.

**`next` advances only by what the PMD actually accepts.** `tx_send_holes` is changed to return how many slots it
consumed before the first refusal, and `next` moves by that much. With this rule, refusals (f) and refused skips (g)
need no extra state:
1. The refused packets are freed, as today.
2. The next packet of the lane then shows a gap from the old `next`.
3. That gap is skipped, at the next packet or whenever there is room.

In accumulate mode the buffered array is already in slot order, and its holes are buffered with it.

**Requirements:**
- one packet per slot (the skip returns `-ENOTSUP` otherwise);
- one SA per group (already the condition for order, `--esp-sa lcore` with G groups);
- a known first SN, a new `--sn-base`, default 0;
- the SN visible to the app.

The last one holds on esp_rr without decap: the synthetic campaigns of findings 35, 45 and 46. Behind the NIC decap
(trace and NAT) it needs row 1.3.

**What R1 does not fix:**
- the packet already lost, which is gone;
- late SNs, which become losses in the eager form;
- the lost-last-packet case (R2);
- an SA restart (k).

### R1-W: a reorder window (only if needed)

Eager R1 skips a gap as soon as the lane sees it. If SNs reach a lane out of order (j), the eager form turns each
late packet into a loss. R1-W adds a window of W mbuf pointers per lane, indexed by position:
- A packet with next < k < next + W waits in the window.
- An unknown hole is skipped once it is older than T, or when a packet arrives beyond the window.
- Known holes (e, f, g) are skipped at once.
- With T = 0 it is eager R1.

The cost: a hole holds the ring head for up to T (at 40 Mpps, 20 µs is 800 slots behind it), and packets behind a
hole wait up to T.

**It may also remove finding 36's reorders without loss**, if they come from disorder within a lane. R1's late
counter measures exactly that, so the decision on R1-W can wait for the counter's first numbers.

### R2: idle frontier pad (PMD query, idle only)

This handles the case R1 cannot see: a lane whose last packets were lost, followed by idle (A1b: the gap stayed
stranded for 3 s of idle).

When a lane has received nothing for T_idle (e.g. 100 µs) and holds nothing, it asks the PMD how far the group's
frontier is ahead of its own position. It then skips that many of its own slots. A new PMD call,
`rte_pmd_mlx5_tx_lane_lag(port, queue)`, reads the shared state only on that idle tick:
- **Shared SQ:** the done bitmap beyond the lane's next slot. It is shared already, and the call only reads it.
- **mu_sq:** the sibling lanes' posted index (`wqe_ci`). **This is a read of sibling lane state.** The agreed design
  rule forbids that in the hot path; here it happens only when the lane is idle. It needs your OK.

A packet that later arrives for a padded slot counts as late, so T_idle must be much larger than T.

### R3: burst with holes (performance, optional)

`rte_pmd_mlx5_tx_burst_holes(port, queue, pkts, n)`, with `nullptr` meaning an empty slot. It makes one claim (shared
SQ) or one pass (mu_sq) for the packets and the holes of a burst, instead of one skip call per run of holes. That was
finding 36's cost at 8 % drops (120 K skips refused at 99.9 % CPU). It is not needed for correctness.

### The SN behind the NIC decap (row 1.3)

The decap removes the ESP header, and today only the lane bits reach the mbuf (`pkt_meta`). The SDK copies so few
bits on purpose: a per-packet-varying `pkt_meta` disables RX CQE compression, which cost about 4.1 ns/pkt (SDK note,
Sweeps 30/31). The spike compares two options:
- **A:** copy the SN bits above the lane bits into `pkt_meta` and read them from the mbuf. Simple, but loses CQE
  compression.
- **C:** let the NIC decrypt without decap and strip ESP in software: move 20 bytes of IP header and trim the
  trailer. This keeps the SN in the packet and keeps compression, if DOCA Flow allows decrypt without reformat.

R1 does not wait for this: it can be built and measured on the synthetic path first.

## 4. New counters

These are per-core rows and CSV columns, under exact names so the harness can parse them:
- `R1 gap slots skipped` (a–d, f, g)
- `R1 late dropped` (j)
- `R1 foreign dropped` (i)
- `R1 SA restarts` (k)
- `R1 window max` and `R1 timeout skips` (R1-W)
- `R2 idle pad slots`

With R1 on, the existing "Slots skipped" counts every skip.

As built (stage 1), the rows are named differently:
- "SN gap slots" (`sn_gap_slots`);
- "SN late dropped" (`sn_late`);
- "SN foreign dropped" (`sn_foreign`);
- "SN rebases" (`sn_rebase`);
- "SN skip short" (`sn_skip_short`): skip calls that got fewer slots than asked, after the completion pass and the
  retry. Added 2026-11-21.

## 5. How it will be tested (feeds rows 1.4 and 1.7)

**Losses the lane cannot see:**
- `--test-rx-loss` (row 1.4): drop on RX before R1 looks at the packet, every K-th, random p, bursts of L, or on one
  lane only;
- real causes: overload above the strict max (finding 35), a stalled lane (a new `--test-stall-us` on one lane, so
  its RX ring overflows as in finding 10), a small `--rxd`.

**Pass criteria per run with losses:**
- with R2, 0 stranded at the end (with R1 alone, 0 stranded whenever traffic continues past the last loss);
- requester ESP SN reorders 0, where gaps equal losses and nothing more;
- the strict max within one step of R1 off;
- the busy cycles per packet with R1 on reported against R1 off (the fast-path cost).

## 6. Staging and what needs prom-dpdk

| Stage | Content | Repo | Est. |
|---|---|---|---|
| 1 | R1 eager in the responder, `tx_send_holes` reports slots consumed, counters, `--sn-recovery on\|off`, `--sn-base` | musq-testapp only | 1 d |
| 2 | `--test-rx-loss` injector (+ `--test-stall-us`) | musq-testapp only | 0.5 d |
| 3 | R2: `rte_pmd_mlx5_tx_lane_lag` + the app's idle pad | prom-dpdk + app | 1-1.5 d |
| 4 | R1-W window, only if the late counter shows disorder within lanes | musq-testapp | 1 d |
| 5 | R3 burst with holes, if skip cost shows at high drop shares | prom-dpdk | 1 d |
| 6 | 1.3 spike (A or C), for the trace and NAT path | prom-dpdk SDK | 1 d |

Compared with the work plan, R1 needs no PMD change, so 1.3 no longer blocks 1.5. It moves behind stages 1-3 and
matters only for the campaigns that use the NIC decap.

## 7. Implementation notes (stages 1-2)

- **Where.** In the responder loop, after `process_burst` and `--test-drop-every`, so the headers are already in the
  cache:
  - `sn_classify` computes each packet's lane position;
  - `sn_place` puts the packets into `txbuf[0]` by position, with `nullptr` for empty slots;
  - `sn_flush` sends runs of packets and runs of empty slots;
  - the drain timer calls `sn_flush`.
- **Gaps.** A gap shorter than the buffer becomes `nullptr` entries in it, so batching survives sparse losses. A longer
  one flushes the buffer and skips straight away, in chunks of 4,096.
- **No room for a skip.** `rte_pmd_mlx5_tx_skip` handles no completions. A lane that only skips on a full ring would
  never get room back. `sn_skip` therefore retries once after `rte_eth_tx_descriptor_status(port, q, 0)`, which runs
  `mlx5_tx_handle_completion` (both mu_sq and the shared SQ) without sending. If there is still no room, the packet is
  freed (counted in "TX refused"), and the lane's next packet skips the gap.
- **NF drops.** A packet the NF drops inside a burst is covered by the gap the next packet shows. One after the
  burst's last packet takes the next position, so its slot does not wait for the lane's next burst.
- **Foreign packets.** The first SPI a lane sees becomes its SA. Packets of another SA, without ESP, or with another
  lane's SN are freed ("SN foreign dropped"). Two SAs in one group are therefore visible, not silent.
- **Rebases.** A jump of more than 2^20 positions forward or back counts as a new SN stream ("SN rebases"). The packet
  is placed at the lane's position, and the lane may then be out of step, as without R1. A fresh DUT per run stays
  the rule.
- **Model test** (scratchpad `sn_test/sn_test.cpp`, not in the repo). It includes `snrec.hpp` with the TX burst, the
  skip, the descriptor status and the mbuf free mocked, the mocks refusing at random. It runs 2, 4 and 8 lanes over
  200-400 K SNs, with:
  - losses, single and in bursts of up to 3,000;
  - in-lane swaps and foreign packets;
  - 1 % NF drops;
  - TX and skip refusals of up to 30 % and 50 % of calls;
  - both TX modes;
  - an SN stream across the 2^32 wrap.

  It checks that every ring slot holds an empty slot or the packet whose SN is that slot, and that every mbuf is sent
  or freed exactly once. R1: 9 of 9 pass. `CONTROL=1` (R1 bypassed, today's path): both clean cases pass, all 7 with
  losses fail.
- **Not yet measured:**
  - the fast-path cost (expected a few cycles a packet: one header load already in L1, a shift, two compares);
  - everything with traffic.

## 8. Overload: why R1 eager collapses where the rings limit (2026-11-21, finding 47)

- **Every SN takes a slot.** Under fixed placement, every SN takes one ring slot: a packet, or an empty slot for a
  packet that was lost. Packets posted + empty slots = the offered rate, measured to within 0.1 %.
- **Where the cores limit,** the rings have slack, and losses (NIC RX drops at full cores) cost only the cycles to
  write the empty slots.
- **Where the rings limit,** a loss frees no ring capacity. Goodput is the rings' slot rate minus the loss rate.
  - Once the offered SN rate passes the rings' slot rate (about 70.9 M/s of empty slots for two mu_sq rings), the
    lanes stay a whole ring behind. Every packet they receive lies beyond the ring's room and is freed.
  - The refused-skip path makes it self-sustaining. It does a completion pass and a retry per packet, so the cores
    reach 100 % and their RX rings overrun into new gaps.
- **Candidates (none built):**
  - **Overload guard, lane-local.** After a short skip, rebase the lane to its fill position and post packets as R1
    off does (the order is lost while overloaded). Pay the debt back with skips once the ring has room, or let R2
    realign at idle.
  - **Cheaper failure path.** Retry a refused skip only after N packets or T µs, not on every packet.
  - **Cap the skip run per call** (today up to 4,096 empty slots), so a long gap cannot hold a lane off its RX ring.

