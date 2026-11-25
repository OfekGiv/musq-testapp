# Work plan: drop recovery, SW-SQ lock stress, paper benchmarks

**Status 2026-11-24: replaced by [action-items.md](action-items.md).** None of the testbed nights below ran: the testbed went to the elastic layout (findings 49-59). The task tables carry a "Status 24 Nov" column; the codes after the arrow (B9, M3, ...) are the items of the new list that took the row over. The dates, the week table and the Gantt below are history.

Mon 23 Nov to Fri 18 Dec 2026, 20 working days. Written 2026-11-21. The page version (Gantt with a priority filter) is generated from the same task list.

## The three action items

1. **Drops misalign the shared TX queue.** Finding 35: stride sw-sq and mu_sq do not resynchronise their lanes after a loss, so one drop costs the order and strands up to the ring's in-flight bound. Finding 36's `rte_pmd_mlx5_tx_skip` covers only drops the application knows about (the NF). Losses before the lane sees the packet, and skips refused on a full SQ, still misalign the lanes. Rows 1.1-1.8 design, build and measure a recovery (finding 47).
2. **More ways to stress the SW-SQ lock**, beyond findings 45 and 46 (layouts 4x2/2x4/1x8, tx-mode, bursts of 8 and 64, comp_n 16-1024, stranding, RTT). Rows 2.0-2.9, opened by a short discussion (finding 48).
3. **Other benchmarks before the paper.** Rows 3.1-3.11: latency, repeatability, scaling, head-of-line blocking, the distributor in the NF matrix, a cost breakdown, corrections, and optional energy, dynamics and standard reorder metrics (findings 49+).

## How to read the plan

- A testbed night holds about 250-400 runs: finding 45 ran 306 runs in 77 min, finding 36 439 runs in about 2 h, and one strict sweep takes up to 8 h.
- Dev bars are day work (mornings and afternoons). Testbed bars run on danger51 (DUT) and danger50 (requester) in the evening and night after their day. Only one process can own the PF, so testbed bars never overlap.
- Every testbed bar starts with the CLAUDE.md gate: the request template A-H filled in, the run card, then your go.
- PMD and SDK changes are marked prom-dpdk and need your OK; nothing is committed in either repo unless you ask.
- Design rule for every fix: no new cross-core memory traffic in the hot path (investigation doc, Design constraints agreed).
- Cut order if time runs short: optional rows first (2.8, 3.8, 3.9, 3.10), then should rows. The filter on the page shows what is left.

Totals by priority (dev days / testbed nights): must 14.5 / 8, should 4.5 / 4.5, optional 1 / 2.5; plus 3 spare nights.

## Decisions you make

| When | Point | Decision |
|---|---|---|
| Tue 24 Nov | M2 | Which of 2.2-2.8 to keep (the discussion, 2.0). |
| Wed 25 Nov | M1 | R1, R2 and the hole timeout T for drop recovery (1.2). |
| Thu 26 Nov | 1.3 | Go or no-go for the SN in the mbuf, which decides R1's form. |
| Thu 3 Dec | G1 | Go for the drop-recovery campaign after its run card and smoke. |
| Thu 10 Dec | G2 | Go for the lock campaign after its run card and smoke. |
| - | Every night | Each testbed bar starts with the request template (A-H) and run card; it runs only after your go. |

## Week by week

| Day | Dev, AM | Dev, PM | Testbed night |
|---|---|---|---|
| **W1** Mon 23 Nov | P0 | 3.2 (harness and run cards for 3.1 and 3.2) | - |
| Tue 24 Nov | 1.1 | 1.2 | 3.2 |
| Wed 25 Nov | 1.2 | 1.3 | 3.1 |
| Thu 26 Nov | 1.3 | 2.3 (harness and run card for 2.3 and 2.5) | 2.3, 2.5 |
| Fri 27 Nov | 1.4 | 3.3 (harness and run cards for 3.3 and 3.4) | spare |
| **W2** Mon 30 Nov | 1.5 | 1.5 | 3.3 |
| Tue 1 Dec | 1.5 | 1.5 | 3.4 |
| Wed 2 Dec | 1.6 | 1.6 | spare |
| Thu 3 Dec | 1.6 | 1.7 (dry-run, harness, run card) | 1.7 (smoke by day, then night 1) |
| Fri 4 Dec | 2.1 | 2.1 | 1.7 (night 2) |
| **W3** Mon 7 Dec | 1.7 (analysis) | 3.5 (harness and run cards for 3.5 and 2.7) | 1.7 (reserved for reruns) |
| Tue 8 Dec | 2.2 (stall knob) | 2.6 | 3.5 |
| Wed 9 Dec | 2.6 | 2.6 | 2.7 |
| Thu 10 Dec | 2.6 | 2.9 (run card, smoke) | 2.2, 2.4 |
| Fri 11 Dec | 1.8 | 1.8 | 2.6, 2.8 |
| **W4** Mon 14 Dec | 2.9 (write-up) | 2.9 (write-up) | 3.6, 3.7 |
| Tue 15 Dec | 3.6 (analysis) | 3.9 (requester option) | 3.8 |
| Wed 16 Dec | 3.11 | 3.11 | 3.9 |
| Thu 17 Dec | 3.11 | 3.11 | spare |
| Fri 18 Dec | 3.10 | S2 | - |

## Tasks

### 0. Prep

| ID | Status 24 Nov | Task | Priority | Effort | When | Depends on | Notes |
|---|---|---|---|---|---|---|---|
| P0 | not started → B9 | **Freeze the PMD builds.** Rebuild every PMD variant the campaigns load (install-o2-nometa and -ppw1, prom-o3*, prom-o3nt*) with finding 46's re-check fix; today only prom-o3-ppw1 has it. Record each install's source digest. *Out:* One PMD version behind every result from here on. | must | 0.5 d | Mon 23 Nov AM | - | prom-dpdk change |

### 1. Drop recovery for the shared TX queue

| ID | Status 24 Nov | Task | Priority | Effort | When | Depends on | Notes |
|---|---|---|---|---|---|---|---|
| 1.1 | done | **Drop taxonomy.** Where a packet can be lost before its lane posts it, and which counter shows it: generator or wire, NIC buffer discards (rx_discards_phy), RX ring out of buffers (imissed, out_of_buffer), mbuf allocation errors, NF drops, TX refusals, skips refused on a full SQ, start-of-traffic losses. For each: can the lane see it (an SN gap), or can only a timeout catch it? *Out:* Taxonomy table, first section of the campaign README. | must | 0.5 d | Tue 24 Nov AM | - | - |
| 1.2 | done 21 Nov | **Recovery design and review.** R1, SN-gap skip: lane i of N receives SNs i, i+N, i+2N, so a jump of k·N means k lost packets and the lane posts k empty slots before the packet. Lane-local and exact, for losses before and after the round robin; needs a rule for late SNs (finding 36's disorder between flows). R2, hole timeout: a head slot still empty after T while later slots are done is filled by the sw-sq lock holder, which leaves the lane a skip credit; on mu_sq the lane pads its own row. It catches a lost last packet before idle. Also a burst-with-holes skip (one claim per burst), so skips are not refused on a full SQ (finding 36, stride 1x2 at 8 %). Within the agreed rule: no new cross-core traffic in the hot path. *Out:* Design note; you agree on R1, R2 and T (M1). | must | 1 d | Tue 24 Nov PM; Wed 25 Nov AM | 1.1 | M1: Recovery design agreed |
| 1.3 | done (findings 50, 55, 56) | **Spike: the full SN after the NIC decap.** Today ActionCopyEspSnToMeta copies only the steer bits into pkt_meta before the NIC strips ESP. Copy the SN (or its low 16-24 bits) into metadata the mbuf carries (the rte_flow metadata dynfield) and read it on the lane. *Out:* Go or no-go for R1. Fallback: R1 with ESP left on (SN read in software), or R2 alone. | must | 1 d | Wed 25 Nov PM; Thu 26 Nov AM | 1.2 | prom-dpdk change |
| 1.4 | done | **Silent loss injector.** A responder option that drops packets on RX before the lane's SN tracking, so the lane does not know about them: every K-th, random with probability p, bursts of L, or on one lane only. The existing --test-drop-every drops after processing, as an NF would; the slot skip handles that. *Out:* New --test-rx-loss option, checked with --dry-run. | must | 0.5 d | Fri 27 Nov AM | 1.2 | - |
| 1.5 | R1 and guard done (findings 47, 47b); burst with holes not built | **R1 and the burst-with-holes skip.** An SN tracker per lane in the responder that turns a gap into skips; a TX burst with holes (NULL = empty slot) for mu_sq and the shared SQ in prom-dpdk, one claim per burst. *Out:* R1 working in every build variant the campaign runs. | must | 2 d | Mon 30 Nov; Tue 1 Dec | 1.3, 1.4 | prom-dpdk change |
| 1.6 | done as the app idle pad (finding 47b); no PMD timeout | **R2: hole timeout.** In the PMD, the doorbell or completion holder finds a head hole older than T, fills it and posts a skip credit that the lane reads at its next claim; on mu_sq the lane pads from its drain timer. *Out:* R2 behind a devarg, so the campaign can turn it on and off. | should | 1.5 d | Wed 2 Dec; Thu 3 Dec AM | 1.5 | prom-dpdk change |
| 1.7 | not started → M9 | **Drop-recovery campaign.** Loss rate 1e-6 to 1e-2 × pattern (single, burst, one lane) × layout (1x2, 2x2, 2x4) × design (stride, mu_sq; claims and RSS as controls) × recovery (off, R1, R1+R2), plus finding 35's overload above the strict max. Measures stranded packets, reordered share after a loss, recovery length (packets until in order again), and the strict max and cycles a packet with recovery on. *Out:* Raw runs and tables for finding 47. | must | 1 d + 3 nights | Thu 3 Dec PM; Thu 3 Dec night; Fri 4 Dec night; Mon 7 Dec AM; Mon 7 Dec night | 1.5, 1.6 | gate: template + run card + go; G1: Go for the drop-recovery campaign |
| 1.8 | findings 47, 47b written; campaign → M9 | **Finding 47 write-up.** Campaign directory docs/results/drop-recovery-<date>/ (README, raw data, harness), its workbook, and finding 47 in docs/musq-investigation.md. *Out:* Finding 47. | must | 1 d | Fri 11 Dec | 1.7 | M3: Finding 47: drop recovery |

### 2. SW-SQ lock stress, round 2

**Status 2026-11-21 (started early, M2 done):** every candidate 2.2-2.8 kept; 2.6 with waiter flag, ticket lock and
lock-free head; 2.2 without host interference. PMD work in a private copy built as `MUSQ_BUILD=o3lk*`, never the
installs item 1 loads. Design, model test and build state: [lock-stress-design.md](lock-stress-design.md).

| ID | Status 24 Nov | Task | Priority | Effort | When | Depends on | Notes |
|---|---|---|---|---|---|---|---|
| 2.0 | done 21 Nov: all kept | **Pick the lock-stress candidates.** A short discussion of 2.2 to 2.8 with you. The ones you keep stay in the plan; the rest move to the cut list. *Out:* The chosen set (M2). | must | meeting | M2 Tue 24 Nov | - | M2: Lock-stress candidates chosen |
| 2.1 | built, never run → M3 | **Lock instrumentation.** Compile-time hold and wait histograms (rdtsc) around sq->lock; perf c2c on the lock, head and bitmap cache lines; perf stat on the lane cores. Off in measured builds. Used by 2.6 and 3.6. *Out:* A diagnostic PMD build and a perf recipe. | must | 1 d | Fri 4 Dec | 2.0 | prom-dpdk change |
| 2.2 | knob built, never run → M3 | **Lock holder stalls.** A knob that delays the holder inside the critical section (an IRQ, SMI or preemption while the lock is held), and real interference on one lane core (an IRQ moved there, a co-scheduled CPU hog). Measures throughput, RTT tail, ring-full time and stranding; mu_sq, which has no lock, is the control. *Out:* The cost of a stalled holder, against mu_sq. | must | 0.5 d + 0.5 night | Tue 8 Dec AM; Thu 10 Dec night (½ night) | 2.0 | prom-dpdk change; gate: template + run card + go |
| 2.3 | not started → S3 | **Lanes across both NUMA nodes.** SMT is off on these hosts (one thread per core, 16 cores per node), so the hard topology case is cross-socket: half of a 1x8 group's lanes on node 1, so the lock, head and bitmap lines cross the socket. Compared with the same group on node 0. *Out:* Cross-socket cost of the shared SQ. | must | 0.5 d + 0.5 night | Thu 26 Nov PM; Thu 26 Nov night (½ night) | P0 | gate: template + run card + go |
| 2.4 | not started → X2 | **16 queues per lock.** 1x16 (sw_sq_log_grp_size 4) needs 16 workers, more than node 0 holds next to the main lcore, so some lanes sit on node 1; 2.3 separates the count from the topology. *Out:* Contention at twice finding 45's largest group. | should | 0.5 night | Thu 10 Dec night (½ night) | 2.9 | gate: template + run card + go |
| 2.5 | option built, never run → X2, M5 | **Smallest bursts, synchronised bursts.** RX and TX bursts of 1 to 4 in immediate mode, the most lock attempts per packet; on/off generator bursts that reach every lane at the same moment. If the on/off pattern needs a new requester option, that part moves to the lock campaign nights. *Out:* Worst-case attempts per lock. | should | 0.5 night | Thu 26 Nov night (½ night) | 2.3 | gate: template + run card + go |
| 2.6 | built, never run → S3 | **Lock design A/B.** Compile-time variants: TTAS (today), a ticket lock, a waiter flag set by losers so the holder re-checks only when asked (finding 46's cheaper variant), and a lock-free doorbell (fetch-max on the doorbell index). *Out:* How much of finding 45's CPU cost is the lock design. | should | 2 d + 0.5 night | Tue 8 Dec PM; Wed 9 Dec; Thu 10 Dec AM; Fri 11 Dec night (½ night) | 2.1 | prom-dpdk change; gate: template + run card + go |
| 2.7 | not started → X2 | **Soak with stop and start.** 2 to 4 h near 90 % of the max, traffic stopped and restarted every 30 s, re-check fix installed. Hunts rare races and stranding at stops. *Out:* Stranding count over hundreds of stops. | should | 1 night | Wed 9 Dec night | 3.5, P0 | gate: template + run card + go |
| 2.8 | not started → X2 | **Completion contention.** mu_sq_comp_n 1 to 4 and a small --txd, so completion passes take the lock often (16 to 1024 changed nothing in finding 45). *Out:* Whether the completion side ever contends. | optional | 0.5 night | Fri 11 Dec night (½ night) | 2.9 | gate: template + run card + go |
| 2.9 | not started → M3, S3 | **Lock campaign and finding 48.** Run card and smoke for 2.2, 2.4, 2.6 and 2.8 over two nights, then the write-up: campaign directory, workbook, finding 48. *Out:* Finding 48. | must | 1.5 d | Thu 10 Dec PM; Mon 14 Dec | 2.2, 2.6 | G2: Go for the lock campaign; M4: Finding 48: lock stress |

### 3. Paper benchmarks

| ID | Status 24 Nov | Task | Priority | Effort | When | Depends on | Notes |
|---|---|---|---|---|---|---|---|
| 3.1 | not started → M5 | **Latency against load.** p50, p99, p99.9 and max RTT against offered load for RSS2, MUSQ2x2, SWSQ2x2 (claims and stride) and the best distributor, at 2x2 and 2x4, 0 and 100 ns of work, and through NAT; --db-wqes off. *Out:* The latency figure. | must | 1 night | Wed 25 Nov night | 3.2, P0 | gate: template + run card + go |
| 3.2 | not started → M11 | **Repeatability.** Each headline strict maximum rerun 5 times with a fresh DUT per run and a NIC FW reset in the middle of the night. Mean and range give the error bars. *Out:* Error bars for the headline numbers. | must | 0.5 d + 1 night | Mon 23 Nov PM; Tue 24 Nov night | P0 | gate: template + run card + go |
| 3.3 | not started → M4 | **Core scaling.** One sweep at the same settings: 1, 2, 4 and 8 cores (16 where the layout allows) for RSS, mu_sq, SW-SQ and the distributor, at 0 and 100 ns. Today these points are spread over findings 15, 16, 30 and 33, measured with different settings. *Out:* The scaling figure. | must | 0.5 d + 1 night | Fri 27 Nov PM; Mon 30 Nov night | P0 | gate: template + run card + go |
| 3.4 | not started → M6 | **Head-of-line blocking.** The price of order: --work bimodal (for example 1 % of packets at 50 times the work) and exp, plus one slow lane. Stride and mu_sq wait for their slowest lane; claims and RSS do not. Measures throughput, RTT tail and packets in flight. *Out:* The cost of the order guarantee. | must | 1 night | Tue 1 Dec night | 3.3 | gate: template + run card + go |
| 3.5 | not started → B3, M4, S1 | **Distributor in the NF matrix.** The best distributor (--dist-self) through NAT and LB with 1 elephant, 2, 3, 5 and 20 flows and the trace, so every design appears in every NF table. Needs the MAWI trace on danger50. *Out:* Complete NF tables. | should | 0.5 d + 1 night | Mon 7 Dec PM; Tue 8 Dec night | P0 | gate: template + run card + go |
| 3.6 | not started → S2 | **Cost breakdown.** Cycles a packet split into claim, publish, doorbell and completion; doorbells and PCIe bytes a packet. Explains SW-SQ's +24 cycles a packet over a mu_sq lane. Uses 2.1's instrumentation. *Out:* The cost-breakdown figure. | should | 0.5 d + 0.5 night | Mon 14 Dec night (½ night); Tue 15 Dec AM | 2.1 | gate: template + run card + go |
| 3.7 | not started → M7 | **Correction reruns.** The trace maxima of findings 41 to 43 again, with NIC buffer discards counted in the RX verdict (finding 44 notes they may be a step high). *Out:* Corrected trace maxima. | should | 0.5 night | Mon 14 Dec night (½ night) | P0 | gate: template + run card + go |
| 3.8 | not started → X3 | **Energy.** RAPL package power (turbostat) at fixed loads: Mpps per watt for each design. *Out:* An efficiency table. | optional | 1 night | Tue 15 Dec night | - | gate: template + run card + go |
| 3.9 | flow joins done (findings 58, 59); churn → X4 | **Dynamics.** An elephant flow that starts mid-run, and flow churn, as 1 s time series. Needs a requester option (half a day). *Out:* A time-series figure. | optional | 0.5 d + 1 night | Tue 15 Dec PM; Wed 16 Dec night | - | gate: template + run card + go |
| 3.10 | not started → M8 | **Standard reorder metrics.** Reorder extent (RFC 4737) and n-reordering (RFC 5236) from the requester's reorder data, so the paper reports standard metrics; added to the requester's report where the logs lack them. *Out:* Standard reorder columns in the order tables. | optional | 0.5 d | Fri 18 Dec AM | - | - |
| 3.11 | not started → W2 | **Findings 49+ and paper figures.** One finding per benchmark campaign, and one paper-figures workbook (native Excel charts, a unique marker per line) with the final numbers of findings 35 onward. *Out:* Findings 49+ and the paper-figures workbook (M5). | must | 2 d | Wed 16 Dec; Thu 17 Dec | 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7 | M5: Paper figures ready |

### Buffers

| ID | Status 24 Nov | Task | Priority | Effort | When | Depends on | Notes |
|---|---|---|---|---|---|---|---|
| S1 | none used | **Spare testbed nights.** Nights kept free for reruns, a late go or a lost night (reboot, another user on the hosts). Monday 7 Dec is reserved for 1.7's reruns. *Out:* Slack in the testbed lane. | must | 3 nights | Fri 27 Nov night; Wed 2 Dec night; Thu 17 Dec night | - | - |
| S2 | replaced by action-items.md | **Review and handoff.** Fix what your review of the findings finds; update the handoff memory and this plan's status. *Out:* Plan closed (M6). | must | 0.5 d | Fri 18 Dec PM | 3.11 | M6: Plan end |

## Risks

| Risk | What happens | Handling |
|---|---|---|
| Reboot | A reboot loses hugepages, pause-off, governor, numa_balancing and IRQ affinity; the MAWI trace on danger50 takes 4 h to rebuild. | Restore with scripts/setup_hugepages_pause.sh and the doc's host-state table before each night; start the trace rebuild first. A lost night moves to the next spare night. |
| NIC firmware | The NIC FW asserts after about 220 DUT starts per boot. | The harness gates a devlink reset, as in earlier campaigns; 3.2 places one in the middle on purpose. |
| Shared hosts | Another user runs tests on danger50/51 through a VF of our port, with pause frames on. | Check their processes and sriov_numvfs before each night; a busy night moves to a spare one. |
| 1.3 no-go | The SN may not survive the NIC decap into the mbuf. | R1 runs with ESP left on (SN read in software), or the campaign tests R2 alone; 1.5 shrinks. |
| Late go | Every testbed bar waits for your go on its run card. | A late go shifts that night into the next spare night; the dev lane does not move. |
| prom-dpdk | P0, 1.3, 1.5, 1.6, 2.1, 2.2 and 2.6 change the PMD or the pipelines SDK. | Each needs your OK first; backups of every replaced .so; nothing is committed unless you ask. |
| Generator | The requester tops out below some DUT maxima (about 50 Mpps with 4 SAs, 33 Mpps receiving the trace, 55-65 Mpps sending). | Generator-bound points are labelled as lower bounds, as in findings 41-45. |
| Disk | danger51's / has about 4 GB free; lane-epoch CSVs and perf c2c data are large. | Keep traces short and delete them after extraction. |

## Gantt

Red bars are must-do testbed nights, grey bars spare nights. Weekends are empty.

```mermaid
gantt
    title mu_sq paper work plan, 23 Nov - 18 Dec 2026
    dateFormat YYYY-MM-DD HH:mm
    axisFormat %d %b
    section 0 Prep
    P0 Freeze the PMD builds :t1, 2026-11-23 08:00, 5h
    section 1 Drop recovery
    1.1 Drop taxonomy :t2, 2026-11-24 08:00, 5h
    1.2 Recovery design and review :t3, 2026-11-24 13:00, 5h
    1.2 Recovery design and review :t4, 2026-11-25 08:00, 5h
    M1 Recovery design agreed :milestone, t5, 2026-11-25 12:00, 0h
    1.3 Spike - the full SN after the NIC decap :t6, 2026-11-25 13:00, 5h
    1.3 Spike - the full SN after the NIC decap :t7, 2026-11-26 08:00, 5h
    1.4 Silent loss injector :t8, 2026-11-27 08:00, 5h
    1.5 R1 and the burst-with-holes skip :t9, 2026-11-30 08:00, 10h
    1.5 R1 and the burst-with-holes skip :t10, 2026-12-01 08:00, 10h
    1.6 R2 - hole timeout :t11, 2026-12-02 08:00, 10h
    1.6 R2 - hole timeout :t12, 2026-12-03 08:00, 5h
    1.7 Drop-recovery campaign :t13, 2026-12-03 13:00, 5h
    1.7 Drop-recovery campaign (night) :crit, active, t14, 2026-12-03 18:00, 10h
    1.7 Drop-recovery campaign (night) :crit, active, t15, 2026-12-04 18:00, 10h
    1.7 Drop-recovery campaign :t16, 2026-12-07 08:00, 5h
    1.7 Drop-recovery campaign (night) :crit, active, t17, 2026-12-07 18:00, 10h
    G1 Go for the drop-recovery campaign :milestone, t18, 2026-12-03 17:00, 0h
    1.8 Finding 47 write-up :t19, 2026-12-11 08:00, 10h
    M3 Finding 47 - drop recovery :milestone, t20, 2026-12-11 17:00, 0h
    section 2 Lock stress
    M2 Lock-stress candidates chosen :milestone, t21, 2026-11-24 17:00, 0h
    2.1 Lock instrumentation :t22, 2026-12-04 08:00, 10h
    2.2 Lock holder stalls :t23, 2026-12-08 08:00, 5h
    2.2 Lock holder stalls (night) :crit, active, t24, 2026-12-10 18:00, 5h
    2.3 Lanes across both NUMA nodes :t25, 2026-11-26 13:00, 5h
    2.3 Lanes across both NUMA nodes (night) :crit, active, t26, 2026-11-26 18:00, 5h
    2.4 16 queues per lock (night) :active, t27, 2026-12-10 23:00, 5h
    2.5 Smallest bursts, synchronised bursts (night) :active, t28, 2026-11-26 23:00, 5h
    2.6 Lock design A/B :t29, 2026-12-08 13:00, 5h
    2.6 Lock design A/B :t30, 2026-12-09 08:00, 10h
    2.6 Lock design A/B :t31, 2026-12-10 08:00, 5h
    2.6 Lock design A/B (night) :active, t32, 2026-12-11 18:00, 5h
    2.7 Soak with stop and start (night) :active, t33, 2026-12-09 18:00, 10h
    2.8 Completion contention (night) :active, t34, 2026-12-11 23:00, 5h
    2.9 Lock campaign and finding 48 :t35, 2026-12-10 13:00, 5h
    2.9 Lock campaign and finding 48 :t36, 2026-12-14 08:00, 10h
    G2 Go for the lock campaign :milestone, t37, 2026-12-10 17:00, 0h
    M4 Finding 48 - lock stress :milestone, t38, 2026-12-14 17:00, 0h
    section 3 Benchmarks
    3.1 Latency against load (night) :crit, active, t39, 2026-11-25 18:00, 10h
    3.2 Repeatability :t40, 2026-11-23 13:00, 5h
    3.2 Repeatability (night) :crit, active, t41, 2026-11-24 18:00, 10h
    3.3 Core scaling :t42, 2026-11-27 13:00, 5h
    3.3 Core scaling (night) :crit, active, t43, 2026-11-30 18:00, 10h
    3.4 Head-of-line blocking (night) :crit, active, t44, 2026-12-01 18:00, 10h
    3.5 Distributor in the NF matrix :t45, 2026-12-07 13:00, 5h
    3.5 Distributor in the NF matrix (night) :active, t46, 2026-12-08 18:00, 10h
    3.6 Cost breakdown (night) :active, t47, 2026-12-14 18:00, 5h
    3.6 Cost breakdown :t48, 2026-12-15 08:00, 5h
    3.7 Correction reruns (night) :active, t49, 2026-12-14 23:00, 5h
    3.8 Energy (night) :active, t50, 2026-12-15 18:00, 10h
    3.9 Dynamics :t51, 2026-12-15 13:00, 5h
    3.9 Dynamics (night) :active, t52, 2026-12-16 18:00, 10h
    3.10 Standard reorder metrics :t53, 2026-12-18 08:00, 5h
    3.11 Findings 49+ and paper figures :t54, 2026-12-16 08:00, 10h
    3.11 Findings 49+ and paper figures :t55, 2026-12-17 08:00, 10h
    M5 Paper figures ready :milestone, t56, 2026-12-17 17:00, 0h
    section B Buffers
    S1 Spare testbed nights (night) :crit, done, t57, 2026-11-27 18:00, 10h
    S1 Spare testbed nights (night) :crit, done, t58, 2026-12-02 18:00, 10h
    S1 Spare testbed nights (night) :crit, done, t59, 2026-12-17 18:00, 10h
    S2 Review and handoff :t60, 2026-12-18 13:00, 5h
    M6 Plan end :milestone, t61, 2026-12-18 17:00, 0h
```

