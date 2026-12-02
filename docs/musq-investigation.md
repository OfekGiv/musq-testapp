# mu_sq investigation: findings and state

The numbered findings of the mu_sq evaluation (60 written, from the first TX drops on the esp_rr responder to the
elastic layout's run-time steps at 5 runs a scenario), the host state they need, and the tools added along the way. What is left to do
is in [action-items.md](action-items.md). Throughput ceilings of the requester and the plain RSS responder are in
[throughput.md](throughput.md).

## Where things stand (2026-11-24)

Terms: mu_sq ("multi-user SQ", PROM) is one hardware send queue shared by several cores; each core owns a *lane*,
every N-th slot of the shared *ring*, and the NIC sends the slots in ring order. A *group* is one ring with its N
lanes and the RX queues that feed them; the NIC picks the group by a hash and the lane by the ESP sequence number.
sw-sq is the same ring built in software inside the PMD (a lock and a done bitmap). The *responder* (danger51, this
repo's app on the prom-dpdk mlx5 PMD) receives packets and sends them back; the *requester* (danger50, same app)
generates the traffic.

- **Evidence.** Complete sweeps: throughput against per-packet work for mu_sq, sw-sq, the distributor and RSS
  (findings 18-21, 27-33, 35), the NAT and LB tables (37-43), frame size (44), the first lock-stress round (45, 46).
  A few points only: latency against load, core scaling at equal cores, repeatability, head-of-line blocking, drop
  recovery (47, 47b). The elastic layout (49-59) was demonstrated at two runs a point; its run-time steps were
  repeated 5 times a scenario on the paper's build on 2026-11-25 (60). Finding 34 was written up on
  2026-11-24 from its data; 48 is reserved for the second lock-stress round, which never ran.
- **Open questions that bear on the paper** ([action-items.md](action-items.md) has all of them):
  - what mu_sq gives over the best software ring and the best distributor (findings 20, 45);
  - why real traffic reorders 2-6 % within flows without loss on a shared ring (findings 36, 41-43), and whether
    placement by SN repairs it: an SA whose outer destination varies arrives out of order already (finding 34);
  - when a ring beats RSS on the inner flows behind the NIC's decap (finding 58);
  - what sets one send queue's ~43 M one-packet WQEs a second (findings 13, 22).
- **Code.** Everything is committed and pushed: this repository at b0ba2ac (branch `requester-throughput`; `main`
  is still at 2323bec of 2026-09-26), prom-dpdk at a08bd797eb (`prom-main`) and da25c743db (`elastic-layout`: the
  PMD and pipelines-SDK changes of the elastic layout, developed in the private copy
  `/homes/ofekdg/dpdk-eval/src-elastic`). Not in git: the lock variants of the second lock-stress round
  (`/homes/ofekdg/dpdk-eval/src-lock`), and the owner's own uncommitted `examples/l3fwd` and `tools/` in the
  prom-dpdk checkout (leave those alone).
- **Binaries.** The PMD installs are not from one source state: `install-o2-nometa` (2026-11-04), `-ppw1`
  (2026-11-07), `prom-o3` and `prom-o3nt*` (2026-11-04) predate the doorbell re-check of finding 46; only
  `prom-o3-ppw1` (2026-11-16) and `prom-o3el-ppw1` (2026-11-24, from the elastic branch) carry it. The `o3lk*`
  lock variants are older than the app's current source. **The paper's build** (decided 2026-11-25) is the latest:
  prom-dpdk `elastic-layout`, run as `MUSQ_BUILD=o3el`. Findings 58-60 ran on it; the static sweeps before it
  ran on older PMDs and are checked against it (action items B9, M1).
- **Hosts.** Both were rebooted on 2026-11-23 at about 11:50 and restored at 13:20 (table below), with the
  machine-check poll off (finding 53). All of it is lost at the next reboot. `/` on danger51 has about 4 GB free.
  The firmware asserts when a mu_sq SQN reaches 0x8000, after about 220 responder starts (finding 27): the
  harnesses guard it and reset the firmware when allowed.
- **Working with the owner.** They run their own responder and requester by hand between requests: check
  `pgrep -a -x musq-testapp` on both hosts before starting anything, stop only a process you started, and run a
  test only after its request (template sections A-H and run card) has their go.

## Host state to restore first

The setup below does not survive a reboot. Check it before any run.
`scripts/setup_hugepages_pause.sh danger51 danger50` sets the first four rows
(hugepages, mounts, pause off) and the machine-check poll on both hosts and
prints the result.

| item | danger50 | danger51 | how to set |
|---|---|---|---|
| 1 GB hugepages | 4 per NUMA node | 4 per NUMA node | `echo 4 \| sudo tee /sys/devices/system/node/node{0,1}/hugepages/hugepages-1048576kB/nr_hugepages` |
| 2 MB hugepages | 2048 per NUMA node | 2048 per NUMA node | same with `hugepages-2048kB` and 2048 |
| 1 GB hugetlbfs mounts | `/mnt/huge-1G`, `/mnt/huge` | same | `sudo mount -t hugetlbfs -o pagesize=1G nodev /mnt/huge-1G` (and `/mnt/huge`) |
| global pause | off | off | `sudo ethtool -A enp23s0f1np1 rx off tx off` |
| automatic NUMA balancing | off (the campaign preflights require it on both hosts; set again 2026-11-15) | off | `sudo sysctl -w kernel.numa_balancing=0` |
| machine-check poll | off (set 2026-11-23, finding 53) | off (same) | `echo 0 \| sudo tee /sys/devices/system/machinecheck/machinecheck0/check_interval` (one file sets every CPU; the setup script does it). With the default 300 it runs on every CPU at the same instant every 327.68 s and stalls each for 0.2-0.6 ms |
| device IRQs off the lane CPUs | irqbalance running (not changed) | all on odd (node 1) CPUs, set 2026-10-18 | `echo aaaaaaaa \| sudo tee /proc/irq/default_smp_affinity`, then `seq -s, 1 2 31` into every `/proc/irq/*/smp_affinity_list` (megasas, dmar and the timer refuse; they do not fire on polling lanes) |
| swappiness, RT throttling | 0, -1 | 0, -1 | `sudo sysctl -w vm.swappiness=0 kernel.sched_rt_runtime_us=-1` |
| CPU governor on CPUs 0, 2-16 | performance (set 2026-10-22, again 2026-10-27 after the reboot) | performance (same) | `echo performance \| sudo tee /sys/devices/system/cpu/cpu{0,2,4,6,8,10,12,14,16}/cpufreq/scaling_governor`; with schedutil + nohz_full a lane core can stay at 1.4 GHz, which inflates busy % |

With pause on, a receiver that falls behind pauses the link and caps the
sender's TX, which makes every loss figure misleading. With NUMA balancing on,
the kernel runs its page scan inside the lane threads and stalls them for up to
1 ms (finding 10).

danger51 runs a rebuilt mlx5 PMD with per-lane WQ telemetry (see below). The
original library is kept next to it:

```
/homes/ofekdg/prom-dpdk/install-o2-nometa/lib/x86_64-linux-gnu/dpdk/pmds-26.0/
    librte_net_mlx5.so.26.0                        # with /mlx5/txq/lane_wq
    librte_net_mlx5.so.26.0.bak-before-lane-tel    # original, copy back to revert
```

It was built with `ninja -C build-o2-nometa drivers/librte_net_mlx5.so.26.0` and
copied into place. A full `meson install` was avoided because 37 unrelated
targets were pending in that build directory.

## Tools added (to 2026-11-04)

The log stops on 2026-11-04. What came later is described in [README.md](../README.md) under its option and in the
finding that introduced it: network functions and the trace requester (findings 36-43), drop recovery
(`--sn-recovery`, the guard, the idle pad and the loss injectors: 47, 47b), the elastic layout (`--elastic`,
`--reconf`, `--el-rss`, `--el-policy`: 49-59), the requester's rate schedule and per-second RTT (`--rps-steps`: 58),
and the model tests in `test/model/`.

- **Responder summary** in every stats interval: RX/TX pps and wire Gbps, the
  rate offered at the port (`rx_phy_packets`), NIC discards
  (`rx_prio0_buf_discard_packets`), RX missed and not-forwarded packets.
- **`/mlx5/txq/lane_wq`** (prom-dpdk, `struct mlx5_txq_lane_tel`, switch
  `MLX5_MU_LANE_TELEMETRY`): each TX queue's own core records, inside its
  `rte_eth_tx_burst`, calls and packets offered and refused, free WQEBBs at each
  resource check (sum, min, latest, log2 histogram), and the WQEBBs a post needs
  (`room_need`). It writes only its own cache-aligned record from values the
  burst already computed, and the telemetry command reads only those records.
  No measurable overhead: 33.37 vs 33.30 Mpps on one CPU-bound core at 128 B.
- **Per-epoch lane log** (`--lane-epoch-us <us> --lane-epoch-out <csv>`,
  responder, DOCA build): every lane samples its own `wqe_ci`, `wqe_pi`, free
  WQEBBs and slot counters once per epoch on a common TSC grid (an epoch
  boundary is a multiple of the epoch length on the absolute TSC, so lanes agree
  on boundaries without sharing memory). The sample is taken by the lane's own
  lcore through `rte_pmd_mlx5_txq_lane_status()` (prom-dpdk), which reads only
  lane-owned state, into a log only that lcore writes; it is dumped as CSV after
  the workers stop. `scripts/lane_epoch_report.py <csv> --active-only` lines the
  lanes up by epoch and reports per-lane slots and short slots, skew and drift,
  the completion frontier and a timeline. Lanes sampled within 11 µs of each
  other in one epoch. Since 2026-10-08 each record also has the lane's CQ state
  (`cq_ci`, `cq_pi`, `cq_free`, and `cq_done`: completions the NIC has written
  that the lane has not consumed), through `rte_pmd_mlx5_txq_cq_status()`
  (prom-dpdk, installed in the 1-packet PMD only; README, "per-epoch lane
  log").
- **Doorbell count and control** (2026-10-09, README "Doorbell rate"): the PMD
  counts doorbell register writes per TX queue (`doorbells` in
  `/mlx5/txq/lane_wq`, `rte_pmd_mlx5_txq_burst_stats()`); the responder prints
  `TX doorbells/s` and `TX pkts/doorbell` per core and logs the count per
  epoch. `--db-wqes N` (devarg `mu_sq_db_wqes`) makes a lane ring once every N
  slots, from the slot close path, and not per send pass; a `rte_eth_tx_burst`
  of no packets rings what is held back, which the responder sends for a lane
  that was idle for `--tx-drain-us`. Installed in the 1-packet PMD only. Not
  yet run with traffic.
- **Software distributor** (2026-10-25, `--masters`; README, "Software
  distributor"): the software alternative to mu_sq for the comparison. A master
  lcore receives, deals the packets to worker lcores over SPSC rings, takes them
  back in arrival order (`--dist-order rr`: round-robin deal and collect, no
  sequence numbers; `seqn`: master-kept sequence numbers and a reorder buffer,
  optionally least-loaded dealing) and transmits on its own queue; the workers
  only process. Overload shows as RX missed (the master stops receiving when a
  worker is a ring behind), not as TX drops. Checked the same day (UDP 128 B,
  2 x 4 Mpps, `--work header`): every request matched for rr, seqn, seqn + lb,
  chunks of 8, immediate TX and two masters; the finding-9 stream test with
  `--work exp:300` on four workers is IDENTICAL for rr, seqn and seqn + lb; with
  1 us of work per packet the master holds RX and the excess shows as RX missed.
  At 8 Mpps the master costs about 290 cycles per packet with 5-packet bursts
  (per-pass overhead, not a ceiling). The plain responder path is unchanged by
  the shared per-packet code (`src/forward.hpp`): 38 cycles/pkt and 61.6 Mpps
  on one core at 64 B before and after. Not measured against mu_sq yet.
- **Split distributor** (2026-10-27 evening, `--tx-masters`; README, "Software
  distributor"): each master's collecting and sending half on a second lcore
  (`DistRole::TxMaster`; `src/dist.cpp` runs one master loop template with the
  RX and TX halves as template flags; the link state is in dealer-owned and
  collector-owned cache lines, the collector's count read lazily with
  acquire/release). Matching and stream tests pass; finding 19 measures it
  (no gain). Harness: finding 18's with `RESP_MODE=split`,
  [results/swdist-split-2026-10-27/harness](results/swdist-split-2026-10-27/harness/).
- **The master works too** (2026-10-27 evening, `--dist-self <n>`; README,
  "Software distributor"): the master is one more slot of its own round
  robin and keeps n packets per cycle for itself whenever a worker is behind
  (`--dist-self-backlog` 128 tokens in its input ring) and the master had
  idle passes lately (`--dist-self-idle` 5 % of the last 1024), processing
  them in place in its FIFO right after dealing the burst; rr records the slot's length per
  cycle for the collector, seqn and lb treat it as one more link. Order
  verified by the stream test under backlog (rr, seqn, lb: IDENTICAL). The
  first version cost the master 6 to 12 cycles per packet with self off (a
  lambda in the per-packet deal loop and a 4 KB staging array): the self
  support is now a template flag so the plain path compiles to the previous
  code, and the self path's per-packet loop is the same loop (34.5 Mpps, 69
  cycles, either way). Finding 20 measures it.
- **Shared TX queue in software** (2026-11-04, `--shared-txq N`; README,
  "Shared TX queue in software"): the second software alternative to mu_sq.
  N worker lcores on one NIC TX queue, each with its own RX queue(s) and
  doing the work itself, no master. `--shq-sync bitmap` is the TX analog of
  the shRing receive rings (BorisPis/shRing-dpdk, `mlx5_rx_burst_rmp`): a
  ring of slots in front of the queue, one atomic add per burst to claim
  slots, one atomic OR per burst into a done bitmap (64 slots per word), and
  whichever core finds done slots at the ring's head sends them in slot order
  under a try-lock (a slot claimed and not yet done holds the head, as a
  lagging mu_sq lane does; runs of at least `--tx-burst` in accumulate mode,
  any run in immediate mode or from the drain timer). `--shq-reserve rx|tx`
  claims before or after the per-packet work; `--shq-sync lock` is the plain
  shared queue it is measured against (a spinlock around each core's own
  sends). With `--doca-mode esp_rr --musq-groups G` the NIC steers G groups
  of N cores round robin: the mu_sq layout with the ring in software. What
  crosses cores: the ring's tail, head, lock and bitmap, and the mbufs (sent
  and freed on another core than the one that received them, finding 19's
  hand-over). New per-core rows: `Posted`, `Shared sends`, `Pkts/send`,
  `Flush busy` / `Lock waits`, `Head held` / `Lock spins`, `Ring full waits`,
  `In flight now`. `src/shq.{hpp,cpp}`, the loop a template over the sync
  and the claim point. Built in every variant and checked with `--dry-run`;
  not yet run with traffic.
- **Software-shared SQ in the PMD** (2026-11-04, `--sw-sq N`
  [`--sw-sq-stride`]; README, "Software-shared SQ in the PMD"; prom-dpdk
  devargs `sw_sq_log_grp_size`, `sw_sq_stride`): the shRing scheme one level
  down. N Tx queues post into one plain hardware SQ: a queue claims slots
  with one atomic add per burst (or owns every N-th slot with stride, mu_sq's
  placement), builds its WQEs there with the mu_sq slot code, marks them
  done in a bitmap (one atomic OR per word), and whichever queue takes a
  try-lock rings the SQ doorbell for the done run at the ring's head and
  services the one CQ (completion requested on every comp_n-th slot by slot
  number, each CQE checked against its slot); each queue frees its own mbufs
  from its own elts once the shared completed count passes its claims, so
  only slot numbers cross cores. Group g's first queue owns the DevX SQ, CQ
  and doorbell records, the others attach to its ring (`mlx5_txq_start`).
  `rte_pmd_mlx5_txq_sw_sq_stats()` exposes the counters (new per-core rows
  `SQ claims`, `SQ doorbells rung`, `SQ comp passes`, `SQ in flight now`,
  ...). The lcores of a group share one mempool (fast free returns a batch
  to the first mbuf's pool). Finding 31 measures it. The app-level
  `--shared-txq` found the same mempool rule (one pool per shared queue).
- **Work-matrix harness** (2026-10-27,
  [results/musq-vs-swdist-work-2026-10-27/harness](results/musq-vs-swdist-work-2026-10-27/harness/)):
  `one_run.sh` with `RESP_MODE=musq|dist|plain`, `WORK=<spec>` and
  `TRAFFIC=esp|udp|esp_sw`; `sat.py` (one saturation run per layout, core count
  and work level), `strict_points.py` (finding-16 strict search from a matrix
  point), `rtt_runs.py` + `rtt.py` (requester RTT percentiles with
  `--work header` and readable ESP), `sat_table.py`, `plot.py`.
- **`scripts/musq_lane_wq.py`** prints it per interval:
  `sudo scripts/musq_lane_wq.py -i 1`, or `--raw` for the cumulative counters.
- **`/mlx5/musq/txq_status`** (already in prom-dpdk) adds per-lane `wqe_ci`,
  `wqe_pi`, completion-queue state and slot-fill histograms
  (`mu_slot_hist_*`). It reads live ring state from the telemetry thread, so use
  it for diagnosis, not during benchmarks.

## Findings so far

### 1. mu_sq TX has a lower ceiling than separate queues

esp_rr responder, 4 cores, `--txd 16384 --rxd 4096`, ESP traffic from 4
requester lcores:

| frame | mu_sq, 4 lanes: TX at the limit | refused on TX | without mu_sq (`--musq-group 0`) |
|---|---|---|---|
| 128 B | 71.9 Mpps (73.7 Gbps) | 27 % | not measured (run failed to start) |
| 256 B | 48.0 Mpps (98.4 Gbps) | 30 % | 65.9 Mpps, RX-bound |
| 512 B | 29.9 Mpps (122.8 Gbps) | 37 % | 42.1 Mpps, RX-bound |

Time per packet fits about 7 ns fixed plus 0.05 ns per byte. Without mu_sq the
esp_rr responder is limited on RX, not TX (MPRQ is not enabled in DOCA mode), so
separate queues' TX ceiling in this setup is still unknown; it is at least the
figures shown. At 60 Mpps offered and 256 B, the same load with
`--musq-group 0` forwarded all 60 Mpps with no drops, against 52 Mpps with
mu_sq.

Fewer lanes were faster at 256 B: 2 lanes forwarded 54.2 Mpps with no TX
refusals (CPU-bound at 98 % busy), 4 lanes 48.0 Mpps with 30 % refused.

### 2. The drops are full rings, and on a fresh responder the NIC is the limit

At 60 Mpps offered (256 B, fresh responder), every lane's ring was full
(`used` 16,348 of 16,380 usable WQEBBs) while unread completions stayed at 0
to 29 (`scan_lag`), so software reads completions promptly. Each lane writes its
own doorbell record (`*db_rec = wqe_ci`) on every burst, so the NIC's
executable limit is the minimum `wqe_ci` over the lanes. 600 samples at 10 ms
showed lane skew mostly 0 to 1 rounds (max 6, 162 WQEBBs) while the
fully-posted, not-yet-completed backlog never fell below 16,204 WQEBBs, about
1 ms of work. So in that run a lagging lane did not starve the NIC.

A mu_sq post needs `room_need` = (9 << log_group_size) + lap pad = 40 WQEBBs
for 4 lanes, not one slot: posting advances the lane by a whole round. Lanes
refuse with 36 free. In the 60 Mpps run `no-slot%` equalled `refused%` on every
lane.

### 3. Lanes drift apart over a responder's lifetime

On a responder that has run through several traffic runs, lanes drift far
apart. At 10 Mpps per lane:

| lane | received | posted to TX | refused | tx_burst calls | slots ahead of lane 3 | min free WQEBBs |
|---|---|---|---|---|---|---|
| 0 | 100,280,044 | 100,278,332 | 1,712 | 3,188,371 | 430 | 36 |
| 1 | 100,280,042 | 100,280,042 | 0 | 3,188,073 | 187 | 7,632 |
| 2 | 100,280,042 | 100,280,042 | 0 | 3,187,999 | 113 | 11,704 |
| 3 | 100,280,040 | 100,280,040 | 0 | 3,187,886 | 0 | 12,856 |

- **Steering is balanced**: RX per lane is equal within 4 packets in 100 M
  (`SN & 3` round-robin).
- **Slot counts are not.** Each slot advances a lane one round (36 WQEBBs), so
  a lane that closes more short slots runs ahead. The NIC completes only up to
  the slowest lane, so the lanes that are ahead hold the backlog: lane 0 reached
  36 free and refused 1,712 packets at a load far below the NIC's limit.
- **The skew never shrinks.** With traffic stopped it stays frozen, and the
  extra slots of the lanes that are ahead (about 11,000 packets on lane 0 in an
  earlier run) are posted but not executed until the other lanes post as many
  slots. At 10 Mpps per lane, 363 slots of skew is about 1.1 ms extra latency on
  the leading lane. A lane 455 rounds ahead (the whole 16,380-WQEBB ring) cannot
  post at all.
- **The order is systematic**: in two separate runs lane 0 was furthest ahead,
  then 1, 2, 3.

### 4. Cause of the drift: the responder's drain timer (confirmed 2026-10-02)

In `--tx-mode accumulate` each lane flushes its partial TX buffer every
`--tx-drain-us` (100 µs), and `prev_drain` is reset only when the timer fires,
not when a full 32-packet buffer is sent ([responder.cpp](../src/responder.cpp),
the `flush_txbuf` call at the top of the loop). So under continuous traffic
every lane forces a short slot about every 100 µs whenever its buffer is
non-empty, with its own timer phase. With `SN & 3` a lower lane receives its
packet earlier in every group of four sequence numbers, so it is more often
non-empty when its timer fires. Each lane showed about 100,000 short slots,
differing by a few hundred between lanes, which matches the skew.

Tested with the per-epoch lane log (`--lane-epoch-us 1000`, see Tools), fresh
responder each time, 4 lanes, 256 B ESP at 10 Mpps per lane for 20 s:

| responder setting | short slots per lane | max skew (rounds) | drift | TX drops | rings |
|---|---|---|---|---|---|
| default, 100 µs drain | 9,600 /s | 452 | +22 slots/s over the run, about +48 /s before lane 0 hit the ring limit | 15,493, lane 0 only | lane 0 down to 36 free |
| `--tx-drain-us 100000` | 10 /s | 8 | +0.3 slots/s | 0 | all near empty |
| `--tx-mode immediate` | 573,000 /s | 67 | about 0 | 14 % on every lane | all full |

- With the default timer every lane closes one short slot per 100 µs tick. The
  short-slot counts are equal across lanes, but lane 0's short slots hold
  slightly fewer packets (13.8 vs 14.0 on average), so it needs more slots for
  the same packets. It reached 442 rounds ahead in 9 s, close to the 455 the
  ring holds, and refused packets from then on while the other lanes had
  9,000+ WQEBBs free.
- With the timer at 100 ms the short slots, the drift and the drops disappear.
  A small drift remains (+0.3 slots/s), so skew is reduced, not bounded.
- In `immediate` mode every RX burst becomes a slot (14 packets on average).
  Slots cost a full row whatever they hold, so all four rings fill and every
  lane refuses; the lanes then stay aligned because the NIC paces all of them.
  The NIC executed 2.4 M slots/s here against about 1.6 M/s with full 32-packet
  slots, so its limit has a per-slot and a per-packet part.

### 5. One packet per WQE (2026-10-03)

`--pkts-per-wqe 1`: mu_sq slots of 1 packet and 1 WQEBB (lane step 4 WQEBBs for
4 lanes) from a second PMD build, and `txq_mpw_en=0` without mu_sq. Every WQE
still carries the master SQN under mu_sq and every doorbell the ringing lane's
own SQN. 256 B, 4 responder cores, default 100 µs drain timer:

| responder | load per lane | forwarded | TX drops | lane skew |
|---|---|---|---|---|
| mu_sq 4 lanes, 1 pkt/WQE | 10 Mpps | 32.7 Mpps | 19 % on every lane, rings full | max 77 packets, no drift |
| mu_sq 4 lanes, 1 pkt/WQE | 6 Mpps | 24.0 Mpps (all) | 0 | max 49, no drift |
| mu_sq 2 lanes, 1 pkt/WQE | 10 Mpps | 20.0 Mpps (all) | 0 | max 52, no drift |
| esp_rr, no mu_sq, 1 pkt/WQE | 15 Mpps | 60.0 Mpps (all) | 0 | n/a |
| plain RSS, 1 pkt/WQE | 15 Mpps | 60.0 Mpps (all) | 0 | n/a |
| esp_rr / plain RSS, 32 pkt/WQE | 15 Mpps | 60.0 Mpps (all) | 0 | n/a |

- With 1-packet slots a lane's slot count equals its packet count, and steering
  is balanced, so the drift is gone whatever the drain timer does: the leading
  lane rotates evenly and stays within about 80 packets.
- The mu_sq ceiling is lower: about 32.7 Mpps at 256 B with 4 lanes (all rings
  full), against about 48 to 52 Mpps with full 32-packet slots.
- Without mu_sq, one SEND WQE per packet forwarded the same 60 Mpps as
  multi-packet WQEs, at about 20 to 25 % more CPU per packet (120 to 130 against
  96 to 113 cycles). 60 Mpps was all that was offered, so this is not a ceiling.
- PMD fixes needed for it (prom-dpdk): the slot size is now overridable; the Tx
  CQ is doubled for slots smaller than the completion threshold; and the
  single-packet SEND path, which this fork had left unusable with more than one
  queue, now writes the queue's own SQN when mu_sq is off and stages its own
  doorbell value.

### 6. Skew with 1-packet slots, 2 lanes (2026-10-03)

With 1-packet slots a lane's slot count is the packets it posted, so

    skew = (packets received, lane A - lane B) - (TX drops, lane A - lane B), within one TX buffer

and this held in every epoch of every run. 2 lanes, esp_rr, `--txd 8192 --rxd 4096
--pkts-per-wqe 1 --lane-epoch-us 100`, 256 B ESP, 10 to 14 s:

| case | each lane posts | loss | rings | skew p50 / p99 / max (slots) | trend |
|---|---|---|---|---|---|
| 18 Mpps per lane (NIC is the limit) | 17.61 of 18.0 Mpps | 2.1 % refused on TX, equal on both lanes | both full in 96 % of epochs | 16 / 63 / 1,180 | +0.16 slots/s |
| same, repeated | 17.65 Mpps | 2.0 % | both full in 95 % | 16 / 63 / 1,121 | +0.06 |
| 16 Mpps per lane (below the ceiling) | 16.0 Mpps, all | none | both nearly empty | 10 / 41 / 455 | 0.00 |
| 18 Mpps per lane, `--work fixed:20` (cores are the limit) | 10.71 Mpps | 12 to 14 Mpps missed on RX, none refused on TX | neither full | 1,539 / 1,990 / 3,065 | none, holds |
| same, `--work exp:20` | 11.05 Mpps | missed on RX | neither full | 1,731 / 2,109 / 2,304 | none, holds |
| same, fixed 20 ns, `--txd 16384` | 10.72 Mpps | missed on RX | neither full | 1,161 / 1,527 / 1,865 | none, holds |
| 8 Mpps per lane, `--work exp:20` (cores not saturated) | 8.0 Mpps, all | none | both empty | 10 / 31 / 63 | 0.00 |

- **The mu_sq ceiling with 1-packet slots and 2 lanes is about 35.2 Mpps** (4 lanes:
  32.7 Mpps). At 36 Mpps offered both rings are full and both lanes refuse the
  same number of packets, to within 0.1 kpps in every second.
- **When the NIC is the limit the skew does not accumulate.** The lane that is
  behind has both room in its ring and more packets than it can post, so it
  catches up at the rate the lanes are dropping (200 to 950 kpps here). The skew
  stays within one or two TX bursts (p99 63 slots), with short excursions:
  - the first 1 to 2 ms of traffic, about 1,100 to 1,200 slots;
  - a pause of the requester (both lanes' RX falls to almost zero for about
    200 µs, at 819 ms and 2,826 ms after traffic start in two independent runs);
    the rings drain and the lanes work through the backlog at slightly different
    speeds: 200 to 400 slots for under 1 ms;
  - one responder core delayed by about 18 µs: about 300 slots for 0.1 to 0.3 ms.
- **Below the ceiling nothing is lost**, so the skew is only the difference in
  how far each core has got through its share of the stream.
- **When the cores are the limit a standing skew forms and nothing removes it.**
  A lane whose RX queue is overflowing can never post the packets it did not
  process, so every moment in which one core falls behind shifts the lanes for
  good. In every such run lane 0 fell 1,500 to 1,900 slots behind within the
  first 25 to 50 ms and stayed there. The first stats report during traffic
  flipped the sign: this port's `mlx5_async0` interrupt (firmware command
  completions, 944 in one run) is routed to CPU 4, lane 1's core, and each report
  costs lane 1 about 1,300 packets within 20 ms. The skew then held at a similar
  size with lane 0 ahead. It never reached the ring limit (4,096 rounds), and
  with a ring twice as deep it was smaller, not larger.
- **Not explained:** why the standing skew settles at 1,200 to 1,900 slots. One
  idea, that lanes writing neighbouring cache lines of the shared ring slow each
  other while they are close, is not supported: store misses per packet
  (`l2_rqsts.rfo_miss`, `ocr.demand_rfo.l3_hit`) were not higher on either lane
  core while the gap was opening than afterwards.
- **Host noise on the lane cores:** the lane CPUs are in `isolcpus` but not
  `nohz_full`, so each takes the 1 kHz timer tick, and the port's async interrupt
  may be routed to a lane CPU (`cat /proc/irq/<n>/effective_affinity_list`). For
  skew measurements use a long `--stats-interval`, or move that interrupt to a
  housekeeping CPU.
- `scripts/lane_epoch_report.py` now reports the skew as a distribution with a
  least-squares trend, lists excursions with the RX and TX-drop difference
  between the leading and the lagging lane, and states whether all rings or only
  some are full. Its earlier "drift" line was the difference of two single
  samples of a noisy value and could show a drift where there is none.

### 7. NIC or CPU? (2026-10-04)

Same offered traffic, 2 requester lcores x 18 Mpps of 256 B ESP (36 Mpps), 1 packet per WQE:

| setup | CPU busy | cycles/pkt | RX missed | refused on TX | TX rings | completions unread by the lane | forwarded |
|---|---|---|---|---|---|---|---|
| mu_sq, 2 lanes, `--txd 8192` | 99 % | 130 | 0 | 1.4 % | full in 94 % of epochs | median 1, max 4 | 35.5 Mpps |
| same 2 cores, no mu_sq | 88 % | 112 | 0 | 0 | never full | n/a | 36.0 Mpps |
| mu_sq, 4 lanes, `--txd 16384` | 81 % | 201 | 0 | 9.0 % | full in 99.9 % | median 2, max 8 | 32.8 Mpps |

- The cores received and processed every packet (no RX missed). A CPU limit shows
  as RX missed with empty TX rings (finding 6, `--work fixed:20`); here the TX
  rings are full instead.
- The lanes read completions promptly (1 to 2 written but unread), so a full ring
  means WQEs the NIC has not completed, not completions the CPU has not seen.
- The same two cores forward all 36 Mpps without mu_sq, at 88 % busy.
- With 4 lanes the cores have about 20 % headroom, yet all four rings are full and
  the group completes less (32.8 against 35.5 Mpps).
- The two limits are close at 2 lanes only because the mu_sq path costs about 16 %
  more per packet (130 against 112 cycles), so two cores need about 97 % of their
  time for 36 Mpps. Cycles per packet rise when refusals rise (201 with 4 lanes):
  refused packets still cost receive, retry and free.
- "CPU busy %" counts every loop pass that handled a packet, so it approaches 100 %
  at high load before a core runs out of capacity. RX missed is the sign of that.

### 8. Why the mu_sq path costs more CPU per packet (2026-10-04)

2 lanes, 1 packet per WQE, 16 Mpps per lane (nothing refused), perf on lane 0's
core. Cycles per packet by function, out of 149.7 (the core's whole time at this
rate, including empty polls):

| function | esp_rr + mu_sq | esp_rr, no mu_sq | plain RSS, no DOCA |
|---|---|---|---|
| TX burst | 57.9 (`mlx5_tx_burst_none_empw`) | 36.1 (`mlx5_tx_burst_none`) | 35.6 |
| TX completions (`mlx5_tx_handle_completion`) | 8.2 | 4.4 | 4.0 |
| RX (`rxq_cq_process_v`, `mlx5_rx_burst_vec`, decompress) | 55.6 | 75.8 | 75.4 |
| app loop | 26.4 | 29.7 | 31.2 |
| busy cycles per packet | 141.2 | 129.7 | 131.1 |

- esp_rr steering and ESP traffic cost the same as plain RSS with UDP; the whole
  difference is the mu_sq TX path (+22 cycles in the burst, +4 in completions),
  partly offset by cheaper RX per packet (the longer loop gets larger RX bursts,
  and there are fewer empty polls).
- 36.6 % of the mu_sq burst (about 21 cycles per packet) is one instruction, the
  load at the start of `mlx5_tx_mu_prepare_db` (`mlx5_tx.h`):
  `uint64_t db = *(uint64_t *)&loc->wqe_last->cseg;`. It reads back the control
  segment the lane has just written as two 4-byte stores, so it cannot be
  forwarded from the store buffer and waits until the stores reach L1. With
  1-packet slots it runs once per packet (the SEND path reads the doorbell value
  once per burst).
- The wait is long because the WQE line is often not yet owned: 0.54 L2 store
  misses per packet with mu_sq against 0.13 without (store-forwarding blocks 0.93
  against 0.75, so the block itself is not the difference). The lanes' 1-WQEBB
  slots alternate cache line by cache line in the shared ring, while a queue of
  its own is a sequential stream the L2 prefetcher keeps ahead of.
- Completions cost more because every lane scans the group's whole shared CQ,
  its sibling's entries included.
- Applied 2026-10-04 in prom-dpdk (uncommitted): the doorbell value is built from
  registers once per burst, and each lane reads only its own CQEs (requests on
  every n-th slot of every lane, devarg `mu_sq_comp_n`, CQ = slots / n created
  with `overrun_ignore`, no shared consumer index). Busy cycles per packet in
  this test: 141.2 -> about 125 at n = 8 (esp_rr without mu_sq: 129.7).
  Part of the TX saving is re-spent on RX, because a shorter loop polls smaller
  RX bursts; compare variants at saturation, not at a fixed rate.

### 9. Stream correctness: does a flow come back intact? (2026-10-05)

Requester `--tx-file` / `--rx-record` (README): one flow per requester lcore
sends a 2.9 GB random file once (16 M chunks of 184 B in 256 B ESP frames, ESP
SN = chunk index); the requester records what comes back in arrival order and
`scripts/stream_compare.py` checks it. Responder esp_rr, `--txd 8192 --rxd 4096`,
accumulate mode, PMD with the changes of finding 8; requester `--rxd 8192 --txd
4096 --rx-burst 512 --tx-burst 512` (with the defaults one requester lcore
missed 16 % of the responses on its own NIC at 8 Mpps).

| DUT | flows x rate | result |
|---|---|---|
| 1 lane, no mu_sq | 1 x 8 Mpps | **identical** (`cmp` equal) |
| 2 lanes, no mu_sq | 1 x 8 Mpps | 49 % of chunks late, extent up to 379 (mean 28); nothing lost |
| mu_sq, 1-packet slots | 1 x 8 Mpps | **identical** |
| mu_sq, 1-packet slots | 1 x 16 Mpps | **identical** |
| mu_sq, 32-packet slots | 1 x 8 Mpps | reordered throughout, extent up to 13,055 (mean 6,034); **6,370 chunks never sent, no counter shows it** |
| mu_sq, 1-packet slots, `--txd 128` (5.3 M TX refusals) | 1 x 8 Mpps | missing = refusals (+1); from the first refusal on, every pair arrives swapped |
| mu_sq, 1-packet slots | 2 x 8 Mpps | nothing lost; adjacent pairs swapped in both flows (19 % and 2 % of chunks) |

- With one flow and nothing refused, mu_sq with 1-packet slots keeps the flow
  intact at both rates: every chunk once, in order, byte for byte.
- 32-packet slots do not keep order. A row pairs lane 0's k-th slot with lane
  1's k-th slot, but once the lanes fill their slots differently (short slots,
  findings 3-4) those slots hold packets from different times, so the error
  grows to thousands of packets, not just the 31 within a row.
- The 6,370 missing chunks are lane 1's last 6,370 packets (all odd SNs above
  15,987,259). Lane 1 was about 199 slots ahead; when traffic stopped, its last
  slots sat in rows lane 0 never posted, so they stay behind min(PI) and are
  never transmitted. `rte_eth_tx_burst` accepted them, so neither side counts a
  drop: a stranded tail is silent.
- One refused packet on one lane shifts that lane's slots by one SN pair for
  the rest of the run (TX refusals, and the same holds for RX loss on a lane).
  Order needs equal per-lane loss, which nothing enforces.
- Two flows in one group break order without any loss: steering by each
  flow's own SN parity puts unequal numbers of each flow on the lanes, so rows
  pair packets of different flows. Ordering holds per group of one flow.

### 10. A lane is at about 88 % or at 100 % busy at the same load (2026-10-05)

2 lanes, 1 packet per WQE, `--txd 8192 --rxd 4096`, 17.1 Mpps of 256 B ESP per
lane (34.2 Mpps, 97 % of the ceiling of finding 6), PMD with the changes of
finding 8. A lane runs in one of two regimes, and "CPU busy %" follows:

| | ring not full | ring seen as full |
|---|---|---|
| TX ring in use, as the lane sees it (of 8,192 WQEBBs) | 2,100 to 4,200 | 8,178 to 8,192 |
| passes per `rte_eth_tx_burst` call (`passes` / `calls` in `/mlx5/txq/lane_wq`) | 1.00 | 3.9 to 4.0 |
| free WQEBBs found per pass | 6,400 | 16 to 18 (8 packets) |
| `mlx5_tx_handle_completion`, cycles per packet | 5 to 6 | 21 to 22 |
| `mlx5_tx_burst_none_empw`, cycles per packet | 40 to 44 | 47 to 52 |
| busy cycles per packet | 114 to 121 | 136 to 138 |
| CPU busy | 86 to 90 % | 98.5 to 100 % |

The two telemetry rows of the second column were read at 18 Mpps offered per
lane, where that regime is permanent; the rest at 17.1 Mpps.

- **Cause of the extra cost.** The completion probe reads the newest request,
  then 1, 2, 4 ... 256 requests back, then the oldest
  (`mlx5_tx_handle_completion`, mu_sq branch). With 512 requests outstanding
  (a full ring at one request per 8 slots) and more than 256 of them not yet
  done, only the oldest is found, so a pass frees room for 8 packets although
  more are complete. The burst routine then loops (`goto send_loop`): four
  completion polls, four posts of 8 packets and four doorbells for one call of
  32 packets.
- **The per-epoch value scatters.** In the first regime the 25 µs `busy_pct`
  column ranges from 81 % (1st percentile) to 98 % (99th), median 90 %: an
  epoch holds only about 13 TX bursts.
- **The 2 s interval report dilutes it.** A 2 s run never fills a 2 s window,
  so "CPU busy %" there shows 13 to 81 % for these runs.

How a lane gets into the full regime:

1. **First run after a responder start, sometimes.** In 3 of 30 fresh starts
   both rings stayed full with both lanes at 99 to 100 % and equal refusals on
   both lanes: for about 1 s (553,000 and 622,000 packets refused per lane, two
   cases) and for a whole 8 s run (4.3 M refused per lane, 3.1 %; the NIC
   completed 15.9 rising to 16.8 Mpps per lane against 17.1 offered). None of
   81 later runs on the same responders did this. The runs looked at in detail
   fill both rings in their first 2 to 4 ms; what makes them stay full is not
   known. Starting the responder before, at or after the start of traffic made
   no difference (12 starts, none stayed full).
2. **A lane offset left by RX loss on one lane.** A lane core that stalls for
   more than 240 µs at this rate overflows its 4,096-entry RX ring. The other
   lane is then ahead, refuses what its TX ring cannot hold, and stays ahead by
   what is left, until the responder restarts (finding 6). It holds that many
   slots in its ring:

   | lane 1 ahead by | lane 0 busy, cycles/pkt | lane 1 busy, cycles/pkt | lane 1 ring in use (median) |
   |---|---|---|---|
   | 0 slots | 88 %, 118 | 88 %, 118 | 2,120 |
   | 1,358 slots | 86 %, 115 | 91 %, 123 | 4,176 |
   | 2,078 slots | 84 %, 112 | 99.7 %, 138 | 8,186 |

   No packet is refused in the last row: the ring is never really full, the
   lane only sees it as full.

- **The stalls are the kernel's automatic NUMA balancing**
  (`kernel.numa_balancing=1`, the default, on both hosts). Its scan
  (`task_numa_work`) runs inside the thread that takes the scheduler tick, here
  the lane thread, and sends TLB-flush interrupts to the other lane. Three
  captures show stalls at 29.0 and 30.0 s after the workers start, and later
  ones (33.0, 35.6 and 46.0 s in the two idle captures): 0.1 to 0.5 ms each,
  except about 1 ms on CPU 2 at 30.0 s (966 and 1,067 µs; 2.9 ms with perf
  sampling the kernel). Two of them hit a run and cost lane 0 14,018 and 989
  packets, which gave the offsets in the table above.
- With `kernel.numa_balancing=0` on danger51: no gap above 45 µs on either lane
  core in 72 s, and 14 consecutive runs with the lanes within 11 slots of each
  other.
- Not done: a probe that searches between the last request found not done and
  the oldest one, so that one pass consumes everything that is complete.

### 11. One core driving both lanes (2026-10-05)

Two ways to run a 2-lane group from a single lcore with one RX queue (README,
"One core, two lanes"); `struct mlx5_txq_data` is the PMD's "data path
structure":

1. **One data path structure**: `--lcores 2 --musq-group 2`. A port with one Tx
   queue and `mu_sq_log_grp_size` > 0 makes that queue drive every lane
   (prom-dpdk `mlx5_txq_start`): it posts every slot in turn
   (`mu_log_stride` = 0) and rings each lane's doorbell with its own position
   (`mu_db_lanes`, `mlx5_tx_mu_ring_siblings`). The doorbell record area is now
   sized from the configured group size; before, the second lane's record lay
   outside it.
2. **Two data path structures**: `--lcores 2 --tx-lanes 2`. The lcore owns two
   Tx queues and deals packet i to lane i % 2, each lane with its own buffer,
   `rte_eth_tx_burst` calls and doorbell (app only).

256 B ESP, 1 packet per WQE, `--txd 8192 --rxd 4096`, lcore 2, one 6 s run per
rate:

| offered | version 1: forwarded, busy | version 2: forwarded, busy |
|---|---|---|
| 8 Mpps | all, 74 % | all, 73 % |
| 12 Mpps | all, 90 % | all, 88 % |
| 16 Mpps | all, 97 % | all, 95 % |
| 24 Mpps | 23.6 Mpps, 100 % (100 cycles/pkt, 0.4 Mpps missed on RX) | all, 99.9 % (97 cycles/pkt) |

- Both versions took one pass per `rte_eth_tx_burst` call and refused nothing.
  A single core is the limit at about 24 Mpps.
- The user's own run of version 2 at 2 x 11 Mpps (22 Mpps on the one core,
  requester with `--esp-encap hw`): no loss, the ring barely left empty.
- Two cores, one lane each, at 2 x 18 Mpps: ring full, both cores 100 %. That
  is 36 Mpps, above the 35.2 to 35.5 Mpps of findings 6 and 7; 2 x 17.1 and
  2 x 17.5 Mpps ran clean the same day. So this pair differs in load, not only
  in the number of cores, and does not yet show a two-core problem.
- What could cap two cores at about 35 Mpps: (a) the NIC's rate for one SQ at
  one packet per WQE, whoever posts; (b) lane coupling, since the NIC runs only
  up to the lowest lane position and two cores ring independently; (c) the
  full-ring feedback of finding 10 (posts of 8 packets, four doorbells per
  burst; the NIC completed only 15.9 to 16.8 Mpps per lane while stuck);
  (d) cross-core cache traffic on the shared ring, which costs CPU but the
  cores had headroom (88 % at 34.2 Mpps).
- Checked in the code: the doorbell is rung once per pass, about 32 WQEs per
  doorbell normally and about 8 in the full-ring state. Each lane writes its
  own doorbell record, and the shared UAR register gets one 64-bit store per
  doorbell carrying that lane's SQN, so no lock is needed in software; under
  mu_sq no CQ doorbell is written at all. How the firmware treats two doorbells
  for one SQ arriving together cannot be seen from software.

### 12. ESP encapsulation by the requester's NIC (2026-10-05)

`--esp-encap hw` on the requester (README, "ESP encapsulation by the NIC";
[src/esp_hw.cpp](../src/esp_hw.cpp); binary `build-esphw` on danger50). The
lcores send plain IPv4/UDP frames and the NIC inserts ESP transport mode (SPI
0x1000, IV, trailer, 16 B ICV) and encrypts with AES-GCM-128 through DOCA Flow's
IPsec packet offload. One SA for the whole port: the NIC counts one sequence
number over all lcores together, in the order the packets leave (changed from
one SA per source IP on the user's request).

- Wire frame 254 B for `--frame-size 256`; `tx_phy_bytes / tx_phy_packets` =
  254.0. Responses come back as protocol 50 with the NIC's sequence numbers.
  They stay encrypted, so they are counted but not matched (no RTT).
- 2 x 17.1 Mpps against the 2-lane responder (measured with one SA per source
  IP): nothing lost, requester 68 cycles/pkt and responder 89.5 % busy at 120
  cycles/pkt, the same as with software encapsulation.
- TX only, 4 lcores to a dummy MAC: 112 Mpps against 99.7 Mpps in software,
  probably because each packet is 34 B smaller on its way to the NIC.
- The single-SA version was run with traffic by the user only (log: one lcore's
  first responses SN 0 to 3, the other's SN 96 to 99).

### 13. Fewer doorbells and fewer completions: the wall moves to 36.2 Mpps (2026-10-09)

The user's runs, 2 lanes, one packet per WQE (eMPW slots), `--txd 8192 --rxd
4096`, 256 B ESP with `--esp-encap hw`, with `mu_sq_comp_n` 32 or 64 and
`--db-wqes` 16 to 128 at 2 x 17 to 20 Mpps. Each run overwrote the epoch log,
so only the last one could be analysed: `mu_sq_comp_n=64 --db-wqes 128` at
2 x 18.5 Mpps, 100 us epochs, 5 s.

| | value |
|---|---|
| received per lane | 18.50 Mpps, all that was offered (no RX loss) |
| forwarded | 18.0 to 18.3 Mpps per lane, 36.0 to 36.6 Mpps in total (mean 36.2) |
| refused on TX | 0.2 to 0.5 Mpps per lane (2.1 %), equal on both lanes |
| CPU | 97 % busy, 123 busy cycles per received packet |
| doorbells | 141,500 per second per lane, one per 128 WQEs |
| rings | full in 96 % of epochs; lanes level (skew p50 13 slots) |
| completions written by the NIC and not read | mean 0.25, p99 1 (of 62 to 63 outstanding) |

- The lanes receive everything, are not out of CPU, ring the doorbell 15 times
  less often than a full ring did before, and have read every completion the
  NIC wrote. What is left is the NIC: it completes about 36.2 Mpps for this SQ.
- Against the 2026-10-08 run at 2 x 18 Mpps with the defaults (finding 10's
  states): 34.9 to 35.2 Mpps while one lane led, 32.4 Mpps with the lanes
  level. The level state, the one seen here, gained about 3.8 Mpps and the cost
  per packet fell from 133 to 137 cycles to 123. The user reports about
  +1 Mpps for `--db-wqes 64` on its own.
- So the doorbell rate and the four passes per burst explain the slow level
  state and about 1 Mpps of the ceiling, not the ceiling itself.
- **Four lanes hit a wall on the total, not per lane.** 4 lanes, `--txd 16384`,
  default doorbells and `mu_sq_comp_n=8`, 4 x 10 Mpps offered (the last of the
  user's 4-lane runs, the only one whose log was kept): every lane received
  10.0 Mpps and forwarded 8.66 Mpps, 34.6 Mpps in total, with 13 % refused on
  every lane. The cores were 80 to 82 % busy, all four rings full in every
  epoch, 1 to 2 completions unread. Each lane rang 1.08 M doorbells per second
  (one per 8 WQEs), 4.3 M in total. So the limit is the SQ's, shared by however
  many lanes there are. The 4-lane runs with `--db-wqes 64` were overwritten.
- Not known: whether 36.2 M WQEs per second is a limit per WQE, per byte, or of
  one SQ as such. Four plain SQs carried 60 Mpps at one packet per WQE (finding
  5), so it is not the port.

### 14. Settings sweep for two cores (2026-10-09)

150 short runs (3 to 4 s of traffic each, a fresh responder per run), 2 lanes on
lcores 2 and 4, `--txd 8192 --rxd 4096`, 256 B ESP with `--esp-encap hw`,
varying `mu_sq_comp_n`, `--db-wqes`, `--pkts-per-wqe`, `--rx-burst`,
`--tx-burst` and `--tx-mode`. Forwarded = packets the PMD accepted, from the
per-epoch log with the first and last 0.4 s cut off. `kernel.numa_balancing` was
1. Every run is in `/tmp/musq-sweep/results.csv` on danger51 (lost at reboot).

One packet per WQE, 2 requester lcores:

| setting | offered | forwarded |
|---|---|---|
| defaults (`comp_n` 8, doorbell per pass) | 38 Mpps | 34.2 Mpps; cores at 100 %, 2.1 Mpps missed on RX |
| `comp_n` 32 to 128 with `--db-wqes` 0 or 64 to 512 | 38 Mpps | 36.9 to 37.4 Mpps |
| `comp_n` 256 | 38 Mpps | 35.5 to 37.1 Mpps |
| `--db-wqes 16` (any `comp_n`) | 38 Mpps | 35.7 to 36.9 Mpps |
| `comp_n=128 --db-wqes 128`, 3 runs | 39 Mpps | 38.2, 37.8, 38.1 (mean 38.05) |
| `comp_n=64 --db-wqes 128`, 3 runs | 39 Mpps | 37.5, 38.2, 38.1 (mean 37.9) |
| `comp_n=32`, default doorbell, 3 runs | 39 Mpps | 37.7, 37.9, 37.9 (mean 37.8) |
| `comp_n` 8 or 16, 3 runs each | 39 Mpps | means 36.7 to 37.0, runs from 35.9 to 38.1 |

- **`comp_n` of 32 or more is what matters**; the doorbell interval adds little
  on top (0.1 to 0.2 Mpps, inside the run-to-run scatter of about 0.4 Mpps).
- **`--rx-burst` 8 to 64, `--tx-burst` 32 or 64 and `--tx-mode`** move the best
  settings by at most 0.3 Mpps (37.4 to 38.3 Mpps at 39 Mpps offered). Two
  combinations are bad: immediate mode with `--rx-burst 8` and the default
  doorbell (34.6 Mpps, 2.2 M doorbells per second per lane, cores at 100 %), and
  immediate mode with `--rx-burst 8` at `--db-wqes 128` (36.3 Mpps).
- **Offered-rate ladder for `comp_n=128 --db-wqes 128`**: 36 Mpps offered, 35.94
  forwarded (0.06 refused); 37, 35.94; 38, 36.98; 39, 38.04; 40, 37.86; 41, 37.78.
  So about 36 Mpps without loss and about 38 Mpps at most. Between 37 and 39 Mpps
  offered the lanes refuse about 1 Mpps whatever is offered; that is not
  explained. In all of these the rings are full, the lanes have nothing unread
  and receive everything, so the NIC is what is behind.

32 packets per WQE (the 32-packet PMD, rebuilt and installed that day), 4
requester lcores:

| setting | offered | forwarded |
|---|---|---|
| defaults | 39 Mpps | 39.0 Mpps, all; 89 % busy |
| defaults, 3 runs | 58 Mpps | 53.6, 56.0, 56.2 (mean 55.3) |
| `--db-wqes 8`, 3 runs | 58 Mpps | 57.0, 56.8, 56.9 (mean 56.9) |
| other `comp_n` 1 to 8 and `--db-wqes` 0 to 8 | 58 Mpps | 52.1 to 57.8 Mpps |
| `--db-wqes 8` ladder | 52, 54, 56, 58, 64 Mpps | 52.0, 54.0, 55.9, 57.6, 56.3 Mpps |
| immediate mode with `--rx-burst 16` | 58 Mpps | 44.1 Mpps, 10 Mpps refused (short slots fill the ring) |

- Nothing is refused on TX and the ring stays almost empty: with 32-packet
  slots the two cores are the limit (77 to 87 cycles per packet), not the NIC.
  About 56 Mpps without loss.
- The scatter comes from the lane offset: in the slower runs one lane was 240
  slots ahead, close to the 256 a lane has (findings 3 and 4).
- 32-packet slots do not keep packet order (finding 9).

One core driving both lanes at 32 packets per WQE (lcore 2, one RX queue, 2
requester lcores, 26 runs; the first runs of finding 11's version 1 on the
32-packet PMD):

| layout | forwards everything up to | most forwarded |
|---|---|---|
| one TX queue for both lanes (`--lcores 2 --musq-group 2`) | 30 Mpps | 30.6 to 30.9 Mpps (5 runs at 31 to 34 Mpps offered) |
| two TX queues (`--lcores 2 --tx-lanes 2`) | 31 Mpps | 31.3 Mpps (4 runs at 32 to 34 Mpps offered) |
| either, with `--db-wqes 8` | | 30.1 to 30.9 Mpps |

- The core is the limit: 100 % busy at 75 to 76 cycles per packet, nothing
  refused on TX, ring almost empty. Two cores reach about 57 Mpps, 1.84 times
  one core.
- The single TX queue writes two doorbells per slot, its own and its sibling
  lane's (1.9 M register writes per second at the limit), and is 0.5 Mpps
  behind two queues. Fewer doorbells did not help either layout.

### 15. One, two and four cores compared (2026-10-09)

Same method as finding 14 (short runs, a fresh responder each, 256 B ESP,
forwarded = packets the PMD accepted), 98 more runs. Four cores: lcores 2, 4, 6
and 8, four lanes, `--txd 16384`, four requester lcores. One core: lcore 2
driving two lanes. "Without loss" is the highest offered rate at which
everything was forwarded; "most" is the highest forwarded rate seen at any
offered rate.

| cores (lanes) | packets per WQE | best settings | without loss | most | defaults | what is behind |
|---|---|---|---|---|---|---|
| 1 (2) | 1 | `mu_sq_comp_n=128 --db-wqes 128`, `--tx-lanes 2` | 26 Mpps | 26.3 Mpps | 23.6 (one TX queue), 25.4 (`--tx-lanes 2`) | the core (100 % busy, 90 cycles/pkt) |
| 2 (2) | 1 | `mu_sq_comp_n=128 --db-wqes 128` | 36 Mpps | 38.0 Mpps | 34.2 | the NIC (rings full) |
| 4 (4) | 1 | `mu_sq_comp_n=128 --db-wqes 64` or `128` | 35 Mpps | 36.7 Mpps | 34.1 | the NIC (rings full, cores 73 % busy) |
| 1 (2) | 32 | defaults, `--tx-lanes 2` | 31 Mpps | 31.3 Mpps | 31.3 | the core (100 % busy, 75 cycles/pkt) |
| 2 (2) | 32 | `--db-wqes 8` | 56 Mpps | 57 Mpps | 55.3 | the cores (ring almost empty) |
| 4 (4) | 32 | defaults | 56 Mpps | 58 Mpps, rarely | 56 | the NIC (rings full above 56 Mpps) |

- **A second core helps, a third and fourth do not.** At one packet per WQE:
  26, 38, 36.7 Mpps. At 32 packets per WQE: 31, 57, 56 to 58 Mpps. With two
  cores the shared SQ is already at or near what the NIC completes for it.
- **Four cores at one packet per WQE**: `comp_n` 32 to 128 with `--db-wqes` 64
  to 256 all give 35.8 to 36.5 Mpps at 40 Mpps offered (three runs each of the
  best four: means 36.0 to 36.4). Ladder for `comp_n=128 --db-wqes 128`: 34 and
  35 Mpps offered are forwarded whole; 36, 35.3; 38, 36.7; 40, 36.3; 42, 35.7;
  44, 35.3; 48, 34.0. Overload costs throughput. `--rx-burst 8` is bad (33.0).
- **Four cores at 32 packets per WQE**: 48 to 56 Mpps offered are forwarded
  whole. At 58 Mpps offered 2 of 29 runs forwarded everything; the others had
  all four rings full and forwarded 53.4 to 55.8 Mpps (median 53.8), whatever
  `comp_n` (1 to 8) and `--db-wqes` (0 to 16) were. At 60 Mpps, 53.3; at 68,
  50.5; from 76 Mpps offered the NIC also discards on RX. Immediate mode is bad
  (40.1 Mpps).
- **One core at one packet per WQE**: both layouts forward 26 Mpps whole with
  the best settings (26.1 and 26.3 Mpps at 28 offered). With the defaults the
  single TX queue stops at 23.6 Mpps: it rings two doorbells per 32 WQEs, 1.5 M
  register writes per second.

### 16. Two, four and eight cores across frame sizes (2026-10-22)

The highest offered rate forwarded before the TX queue overflows, one lane per core,
1 packet per WQE, `MUSQ_BUILD=o3`, `--rxd 1024 --txd <1024 x lanes>
--devargs mu_sq_comp_n=128 --db-wqes 128`, ESP frames of each size from 8 requester
lcores with `--esp-encap hw`, performance governor on both hosts. A rate passes when TX
refused and RX lost are each at most 0.01 % over the steady window; each value below
passed three runs and the next step (0.5 Mpps, 0.25 from 1024 B) failed. 178 runs;
method, raw CSVs and graph in
[results/musq-ppw1-cores-frames-2026-10-22](results/musq-ppw1-cores-frames-2026-10-22/README.md).

![mu_sq 2/4/8 cores vs frame size](results/musq-ppw1-cores-frames-2026-10-22/musq-ppw1-cores-frames.png)

| frame (wire) | 2 cores: Mpps, busy avg/max | 4 cores | 8 cores |
|---|---|---|---|
| 98 | 42.0, 90.6 / 91.2 % | 45.0, 62.1 / 62.6 % | 42.0, 46.7 / 47.0 % |
| 128 (126) | 41.5, 88.9 / 89.4 % | 44.5, 60.3 / 60.8 % | 41.5, 44.6 / 45.0 % |
| 256 (254) | 38.0, 84.6 / 85.3 % | 39.5, 48.9 / 49.6 % | 35.5, 36.6 / 36.9 % |
| 512 (510) | 29.5, 73.6 / 74.8 % | 29.5, 47.2 / 47.7 % | 27.0, 40.4 / 40.6 % |
| 1024 (1022) | 19.75, 58.4 / 60.0 % | 20.0, 45.1 / 45.4 % | 19.5, 43.3 / 43.5 % |
| 1518 | 14.5, 48.8 / 49.9 % | 15.25, 42.0 / 42.4 % | 15.25, 37.3 / 37.7 % |

- **Every point is limited by TX refusals.** Nothing was lost on RX in any of the
  178 runs, the generator always delivered the target (≥ 99.95 %), and the lanes
  received equal shares (within 0.005 %).
- **Small frames: four cores are best, by 3 Mpps.** Two cores reach 42 Mpps at 98 B
  with 91 % busy cores; four reach 45 Mpps at 62 %; eight fall back to 42 Mpps at
  47 %. The overflow is soft there: the next 0.5 Mpps refuses only 0.01 to 0.04 %
  (0.1 to 0.2 % with eight cores).
- **From 256 B (four and eight cores) and 512 B (all) the queue overflows hard**:
  the next step refuses 1.7 to 6.4 %. The ceiling follows bytes: about 120 Gbps at
  510 B, 160 at 1022 B, 176 to 185 at 1518 B, against 38, 23 and 16.4 Mpps for
  these sizes from stock testpmd io on this port (2026-10-16, two plain queues): mu_sq
  is 22 % below it at 512 B and within 7 % at 1518 B. Eight cores are 2.5 Mpps below
  two and four at 256 and 512 B.
- **CPU.** Busy % per core falls with more cores, but the total does not: at 42 Mpps
  and 98 B two cores spend 103 busy cycles per packet each, eight spend 213. With
  more lanes each core handles fewer packets per loop pass.
- Against finding 15 (2 cores, 256 B, `--txd 8192 --rxd 4096`, -O2 PMD, "without
  loss" = everything forwarded): 36 Mpps there, 38.0 here with a quarter of the
  ring. The pass rule differs (0.01 % here), so this is not a like-for-like gain.
- In about a quarter of the passing runs the first, partial traffic window shows a
  start-up burst of refusals (at most 0.12 % of that window's packets); the steady
  window leaves it out.

### 17. The software distributor against mu_sq, first sweep (2026-10-25)

The software alternative (`--masters`, README "Software distributor": one master
lcore receives, deals the packets to worker lcores over rings, collects them in
arrival order and transmits; the workers only process) measured by the method of
finding 16: ESP frames from 8 requester lcores with NIC encapsulation, pass = RX
lost and TX refused each ≤ 0.01 %, three passing runs, 0.5 Mpps resolution. One
master plus two workers (3 cores), the master's best settings (`--rx-burst 64
--tx-burst 64`, chunks of 32 packets per worker, `rr` order). Data, harness and the
saturation runs that led to the settings:
[results/swdist-cores-frames-2026-10-25](results/swdist-cores-frames-2026-10-25/README.md).

| frame (wire) | SW 1 master + 2 workers | master busy, cycles/pkt | workers busy | mu_sq 2 cores (finding 16) | mu_sq 4 cores |
|---|---|---|---|---|---|
| 98 | 34.0 Mpps | 100 %, 70 | 21-22 % | 42.0 Mpps, 91 % | 45.0, 62 % |
| 128 (126) | 34.0 | 100 %, 70 | 22 % | 41.5, 89 % | 44.5, 60 % |
| 256 (254) | 30.5 | 100 %, 78 | 21-22 % | 38.0, 85 % | 39.5, 49 % |

- **The master is the ceiling**, at 100 % busy and 70 to 78 cycles per packet:
  one core's RX + TX cost (a run-to-completion core forwarding alone costs 73
  cycles and reaches 31.4 Mpps at 256 B in a saturation run). The worker count
  does not move it: saturation runs gave 31.6 Mpps at 256 B with 1, 3 and 7
  workers alike. mu_sq's ceiling is the NIC's shared send queue, with CPU left on
  the lanes.
- **mu_sq forwards 19 to 20 % more with two cores than the distributor with
  three** (42 vs 34, 38 vs 30.5), and 24 % more with four. The distributor's
  workers are almost idle (21-22 %): at these rates the software design has about
  1.6 cores of processing headroom, the two mu_sq lanes 10 to 15 % each. With real
  per-packet work the comparison shifts towards the distributor until the master
  saturates; not measured yet.
- **What the master pays** (saturation runs, 256 B, 64 Mpps offered): with the
  mbuf pointers crossing the rings and per-packet round robin a master managed 17
  to 19 Mpps at 125 to 166 cycles, worse with more workers (ring operations per
  pass grow with the worker count). Passing a token (frame address and length)
  instead, so that no worker touches an mbuf and the mbuf cache lines stay with
  the master, saved 24 to 30 cycles in every configuration; dealing whole bursts
  (chunk 32) and 64-packet bursts took it to 75 cycles. TX inlining, the o3 PMD
  build, immediate TX and two RX queues changed nothing. `seqn` (sequence numbers
  and a reorder buffer) costs 94 cycles tuned.
- The knee is soft: the next 0.5 Mpps loses 0.6 to 1.2 % on RX at 98/128 B and
  0.12 % at 256 B. Nothing was refused on TX; the master's single queue never
  filled.
- Conditions differ from finding 16 in the governor (schedutil; the lane CPUs
  were at 2400 MHz when sampled) and numa_balancing (1; each run is shorter than
  its first scan). Same requester, frames and pass rule.
- **Plain UDP instead of ESP (2026-10-27,
  [udp-2026-10-27](results/swdist-cores-frames-2026-10-25/udp-2026-10-27/README.md)):**
  the distributor does not need the ESP steering, so the same sweep with UDP
  requests gives 34.5 / 34.0 / 30.5 Mpps at 98 / 128 / 256 B (equal to ESP within
  one 0.5 Mpps step) and 35.5 Mpps at 64 B, master at 67 to 78 cycles per packet.
  The frame contents do not matter to the master, which never reads them.

### 18. mu_sq against the software distributor with per-packet work (2026-10-27)

The question finding 17 left open: with real work per packet, which layout
forwards more for the same number of cores? Measured at equal total cores
(mu_sq groups are powers of two): mu_sq N lanes, the distributor 1 master +
N-1 workers, and plain RSS with N run-to-completion cores (no ordering, the
upper bound), N = 2, 4, 8; mock work `--work fixed:<ns>` of 0 to 800 ns per
packet (the spin costs its nominal cycles plus 30 to 90); 128 B frames, 80 Mpps
offered, the forwarded rate over the steady window as the capacity. Hosts on
the performance governor, numa_balancing 0 (set that day). Setup, data, graph
and harness in
[results/musq-vs-swdist-work-2026-10-27](results/musq-vs-swdist-work-2026-10-27/README.md).

![mu_sq vs distributor vs plain RSS against work](results/musq-vs-swdist-work-2026-10-27/musq-vs-swdist-work.png)

- **The mu_sq ceilings of finding 16 reproduce on the performance governor**
  (strict rule, ESP, 66 runs): 2 lanes 42.5 / 41.5 / 38 Mpps, 4 lanes 45 /
  44.5 / 38.5, 8 lanes 42.5 / 42 / 36 at 98 / 128 / 256 B, every row within
  one 0.5 Mpps step of 2026-10-22. The governor did not matter for mu_sq, and
  finding 17's distributor numbers (schedutil) stand against them.

| work/pkt, 128 B | 2 cores: mu_sq / dist / plain Mpps | 4 cores | 8 cores | mu_sq vs dist, 2 / 4 / 8 | mu_sq vs plain |
|---|---|---|---|---|---|
| 0 | 41.1 / 32.7 / 65.1 | 42.6 / 34.4 / 80 (= offered) | 39.3 / 34.7 / 80 | +26 / +24 / +13 % | -37 / -47 / -51 % |
| 50 ns | 17.7 / 11.8 / 20.6 | 34.8 / 35.0 / 41.0 | 36.3 / 34.8 / 80 | +50 / 0 / +4 % | -14 / -15 / -55 % |
| 100 ns | 11.8 / 7.1 / 13.0 | 23.2 / 21.2 / 25.8 | 37.7 / 34.8 / 51.4 | +67 / +10 / +8 % | -10 / -10 / -27 % |
| 200 ns | 7.8 / 4.4 / 8.3 | 15.5 / 13.1 / 16.5 | 31.1 / 30.6 / 33.0 | +79 / +18 / +2 % | -6 / -6 / -6 % |
| 400 ns | 4.4 / 2.3 / 4.5 | 8.7 / 7.0 / 9.0 | 17.5 / 16.3 / 18.0 | +89 / +25 / +7 % | -3 / -3 / -3 % |
| 800 ns | 2.3 / 1.2 / 2.4 | 4.6 / 3.6 / 4.8 | 9.3 / 8.4 / 9.5 | +93 / +29 / +10 % | -3 / -3 / -3 % |

- **Without work the ordered layouts are walls and plain RSS is not:** mu_sq
  39 to 43 Mpps (the shared send queue), the distributor 33 to 35 (the master),
  plain RSS 65 Mpps on two cores and the whole 80 offered on four and eight.
- **With work the comparison is a core count.** From 100 ns on every layout
  is CPU-bound: a mu_sq lane costs its work plus 75 cycles per packet, a
  distributor worker its work plus 23 (no RX, no TX), a plain core its work plus
  65, and the distributor has one core fewer doing the work (the master is 22 %
  busy at 800 ns, but dedicated). mu_sq's lead therefore tends to N / (N - 1)
  times the ratio of the per-packet costs: 2x at 2 cores, +29 % at 4, +10 % at 8.
- **They tie at 4 cores and 50 ns** (35 Mpps both): three workers at 205
  cycles saturate exactly where the master does, four lanes at 274 cycles
  reach the same. At 8 cores mu_sq is held by its queue up to about 150 ns
  (36 to 39 Mpps with the lanes at 100 % busy on refusals), the distributor by
  its master up to about 200 ns; from 200 ns on they are 2 to 10 % apart.
- **Ordering costs little once there is work.** mu_sq is 3 % behind plain RSS
  at 400 and 800 ns at every core count (a lane spends about 60 cycles per
  packet more than a plain core on the shared queue), 6 % at 200 ns, 10 to
  15 % at 50 to 100 ns, and 37 to 51 % with no work. The distributor is behind
  plain by the master's share of the cores: 3 % at 8 cores and 800 ns, 100 % at
  2 cores.

- **Uneven work changes nothing at saturation.** `exp:<mean>` instead of
  `fixed:` forwards 1 to 3 % less at 100 ns and 6 to 7 % less at 200 ns, by the
  same amount in all three layouts, plain RSS included (the longer spins, not
  the order); mu_sq's lead over the distributor is unchanged.
- **Strict rule at the crossover points** (78 runs): saturation runs are 1 to
  6 % optimistic, mu_sq's more so, because near CPU saturation mu_sq fails on
  TX refusals (0.01 to 0.03 % one step up), not on RX loss: a lane that falls
  slightly behind holds the others' slots in ring order. The distributor's
  workers are decoupled by their rings; it fails only on RX. Strict standings
  at 128 B: 4 cores, 50 ns: distributor 34, mu_sq 33; 100 ns: mu_sq 22 vs 21 (4
  cores), 39.5 vs 34 (8 cores, wall against master), 11 vs 7 (2 cores); 8 cores,
  200 ns: 30.5 vs 30. Plain RSS 3 to 14 % ahead of the better one.

- **Latency** (requester RTT, responder `--tx-mode immediate --work header`,
  35 runs): without work mu_sq and the distributor are equal and 1 to 3 us over
  plain RSS (p50 8 to 9 us, p99 11 to 13 at 16 Mpps; 11 to 13 / 14 to 18 at
  30 Mpps against plain's 6 to 8 / 9 to 12), **provided mu_sq runs with the
  PMD's own doorbell rule**: `--db-wqes 128` (finding 13's +1 Mpps of wall)
  makes a lane ring every 128 WQEs, p50 18 / 29 / 53 us at 2 / 4 / 8 lanes and
  16 Mpps, 150 to 270 us with 1 us of work at low rates. With 1 us of work per
  packet the distributor's chunk of 32 costs p50 16 to 30 us (plain 5 to 6);
  `--dist-chunk 1` restores plain's 6 / 8 / 9 us at the finding-17 master cost;
  mu_sq (PMD doorbell) is at p50 11 to 13, p99 20 to 23 us.
- **In one line:** mu_sq's advantage over the software distributor is the
  master core it saves. Without work that is the queue's 39 to 43 Mpps against
  the master's 33 to 35; with work it is N / (N - 1) corrected by the per-packet
  costs, 2x at 2 cores and 2 to 10 % at 8, and the strict rule gives the
  distributor two of the five crossover points by 2 to 3 %. Both are 37 to 55 %
  behind plain RSS without work and within 3 to 6 % of it from 200 ns of work
  per packet on.

### 19. The split distributor: RX master and TX master (2026-10-27, evening)

Finding 18 put the distributor's wall at the master, one core's RX plus TX
cost (69 cycles, 34 to 35 Mpps). The user asked to test the obvious lever, a
two-stage pipeline: `--tx-masters` gives each master a second lcore, the master
(now the RX master) only receives and deals, the TX master collects the
workers' returns in arrival order and sends on the master's TX queue. The two
share the per-worker FIFOs (written before the token enters a ring, read after
it comes back out, so the rings' release/acquire order carries the writes) and
the collector's count per worker, which the dealer reads only when its own
copy says a worker is at the limit; every other field lives in one half's
cache lines. Verified by the matching test (rr; seqn + lb, immediate mode) and
the stream test (16 M chunks, six workers with `exp:300` work: IDENTICAL for
rr and seqn). Measured at 4 and 8 cores (RX master + TX master + N-2 workers)
against the single master (run again on the rebuilt binary), mu_sq and plain
RSS of finding 18, 128 B, 80 Mpps offered. Setup, tables, graph and harness in
[results/swdist-split-2026-10-27](results/swdist-split-2026-10-27/README.md).

![split distributor vs single master vs mu_sq vs plain RSS](results/swdist-split-2026-10-27/swdist-split.png)

| work/pkt, 128 B | 4 cores: split / dist / mu_sq Mpps | 8 cores | split vs dist, 4 / 8 |
|---|---|---|---|
| 0 | 33.6 / 34.7 / 42.6 | 34.0 / 34.5 / 39.3 | -3 / -1 % |
| 50 ns | 23.6 / 34.6 / 34.8 | 34.2 / 33.8 / 36.3 | -32 / +1 % |
| 100 ns | 14.1 / 21.1 / 23.2 | 34.2 / 33.7 / 37.7 | -33 / +1 % |
| 200 ns | 8.7 / 13.1 / 15.5 | 26.2 / 30.6 / 31.1 | -33 / -14 % |
| 800 ns | 2.4 / 3.6 / 4.6 | 7.2 / 8.4 / 9.3 | -33 / -14 % |

- **The split does not move the wall.** The RX master alone costs 70 to 71
  cycles per packet at 99 % busy, as much as the whole single master (69),
  and the TX master another 60 at 85 %: 131 cycles on two cores for what one
  core does in 69. Unloaded (8 cores, 400 to 800 ns) the halves cost 51 + 36
  against 62. The 25 (unloaded) to 60 (saturated) extra cycles are the mbuf's
  hand-over: its first line is written by the RX PMD on one core, read by the
  TX PMD on the other and written again on the next refill, and the pointer
  goes round through the mempool ring. The link state was made cheap by design
  and is (one FIFO line per 8 packets, the counter never read at these rates).
- **With work the split is the single master minus one worker:** -14 % at 8
  cores from 200 ns on (6/7), -33 % at 4 cores (2/3); +1 % in the band where
  the master is the limit and the 6 workers are not (8 cores, 50 to 100 ns).
  Against mu_sq it is 13 to 48 % behind everywhere.
- **Latency** is the single master's: p50 8 us at 16 Mpps, 10 against 11 at
  30 Mpps (the TX side sends as soon as the returns are in), and the same
  chunk-of-32 cost with 1 us of work (p50 17 and 31 us).
- **Strict rule** (42 runs, 128 B): split 33.5 Mpps against the single
  master's 34.0 at 4 cores without work, 8 cores without work and 8 cores
  with 100 ns, one 0.5 step below in every pair; both fail on RX loss at the
  next step, the master (or RX master) at 96 to 100 % busy.
- **In one line:** the master's cost is the NIC work of one core, not the
  dealing; splitting RX from TX moves the mbuf between cores, which costs more
  than the TX work it moves, so the wall of a single-stream software
  distributor is one core's RX + TX on this PMD (34 to 35 Mpps at 128 B).
  What is left: a NIC core + dealer core split (the mbufs never leave the NIC
  core; estimate +8 to 15 %, mu_sq's 8-lane level, for one core more) and
  several masters over RSS, which doubles the wall but splits the stream.

### 20. The improved distributor: the master works too (2026-10-27, late evening)

The user asked for the best version of the distributor, to evaluate mu_sq
against it properly. Findings 18 and 19 had located its two losses: the
master's wall (one core's RX + TX, 34 to 35 Mpps) and, with per-packet work,
a master that idles while N−1 workers carry the load against mu_sq's N lanes.
Three steps: a settings sweep of the master (8 cores, no work: bursts,
chunks, immediate TX, ring depths, two RX queues, `seqn`, the stock DPDK
v25.11 PMD), `--dist-self` (the master becomes one more slot of its own round
robin and keeps a chunk per cycle for itself whenever a worker is behind,
measured as tokens waiting in its input ring, and the master itself had idle
passes lately; README, "Software distributor"), and the finding-18 matrix
again with the result (2, 4 and 8 cores, 128 B, 0 to 800 ns, saturation),
against finding 18's mu_sq, first distributor and plain RSS rows (same day,
same state). Setup, tables, graph and harness in
[results/swdist-best-2026-10-27](results/swdist-best-2026-10-27/README.md).

![best distributor vs finding 18](results/swdist-best-2026-10-27/swdist-best.png)

| work/pkt, 128 B | 2 cores: best / dist / mu_sq Mpps | 4 cores | 8 cores | best vs mu_sq, 2 / 4 / 8 |
|---|---|---|---|---|
| 0 | 32.8 / 32.7 / 41.1 | 34.3 / 34.4 / 42.6 | 34.4 / 34.7 / 39.3 | -20 / -19 / -12 % |
| 50 ns | 18.4 / 11.8 / 17.7 | 34.4 / 35.0 / 34.8 | 34.5 / 34.7 / 36.3 | +4 / -1 / -5 % |
| 100 ns | 12.1 / 7.1 / 11.8 | 23.7 / 21.1 / 23.2 | 34.4 / 34.8 / 37.7 | +3 / +2 / -9 % |
| 200 ns | 7.9 / 4.4 / 7.8 | 15.7 / 13.1 / 15.5 | 31.1 / 30.6 / 31.1 | +1 / +2 / 0 % |
| 400 ns | 4.4 / 2.3 / 4.4 | 8.8 / 7.0 / 8.7 | 17.5 / 16.3 / 17.4 | +1 / +1 / 0 % |
| 800 ns | 2.3 / 1.2 / 2.3 | 4.7 / 3.6 / 4.6 | 9.3 / 8.4 / 9.3 | +1 / 0 / 0 % |

- **The master's settings were already optimal.** Bigger bursts, rx 128,
  immediate TX, deeper rings, two RX queues: all within 0.5 % of 34.5 Mpps;
  smaller chunks and `seqn` cost. The stock PMD with two RX queues gains 4 %
  (36.0 at 67 cycles), the only setting that moves the wall; not used, the
  comparison stays on mu_sq's PMD.
- **With the master working too, the distributor equals mu_sq wherever the
  cores are the limit**: within ±2 % from 50 ns at 2 cores (1 to 4 % ahead),
  from 100 ns at 4 cores and from 200 ns at 8, the exp rows included. The
  master takes 35 to 49 % of the packets at 2 cores, 11 to 23 % at 4, 1 to
  9 % at 8, and runs at 98 to 100 % busy: its cost per packet received is 69
  plus its share times the work (100 cycles at 4 cores and 100 ns, 256 at 8
  cores and 800 ns). Against the first distributor that is +56 to +95 % at 2
  cores, +10 to +29 % at 4 from 100 ns on, +2 to +10 % at 8 from 200 ns on.
- **mu_sq's remaining lead is the wall, and only the wall**: 12 to 20 %
  without work and 5 to 9 % at 8 cores with 50 to 100 ns, where the shared
  send queue's 36 to 43 Mpps stand against one core's RX + TX at 34. Below
  that the two are the same machine: N cores of work with the same per-packet
  overhead within a few cycles.
- **Two policy details mattered.** Backlog must be the worker's input-ring
  count, not packets outstanding (returns waiting for the collector are not
  backlog), and the master must take a share only when its own recent passes
  had idle time; without both it took work while it was the bottleneck (4
  cores, 50 ns: 33.0 against 35.0) or stalled its dealing until the workers
  ran dry (8 cores, 200 ns: 29.2 against 30.6). With them no row is below the
  first distributor beyond the 2 % spread, and the self slot costs nothing at
  the wall (34.7 against 34.5). Order verified by the stream test with the
  master taking 1.4 to 2.3 M of 16 M chunks (rr, seqn, lb: IDENTICAL).
- **Latency is unchanged** (the self slot is never taken below capacity):
  p50 8 us at 16 Mpps, 11 at 30, and the chunk-of-32 cost with 1 us of work
  (16 and 31 us at 4 and 8 cores; 5 us at 2 cores, where the one worker gets
  every chunk at once).
- A regression on the way: the first `--dist-self` build cost the plain path
  6 to 12 cycles per packet (a lambda in the per-packet loop, a 4 KB stack
  array); found by an A/B against the pre-self binary, fixed by templating
  the self support out of the plain path. Any change to the master loop
  should be A/B'd at the 0-work wall first.
- **Strict rule** (30 runs, 128 B): best 11.25 / 34.0 / 22.5 / 30.5 Mpps at
  2 cores 100 ns, 4 cores 50 ns, 4 cores 100 ns, 8 cores 200 ns against
  mu_sq's 11.0 / 33.0 / 22.0 / 30.0 of finding 18 (+2 to +3 %): the
  distributor fails on RX loss one step later than mu_sq fails on TX
  refusals.
- **Addendum 2026-10-29, counted by worker cores** (the user's rule: N is the
  distributor's workers, the master not counted, so mu_sq N lanes against
  1 master + N workers; measured after a reboot with the host state restored,
  a repeat point within 1 %; results/swdist-best-2026-10-27 README, addendum,
  and the workbook results/musq-vs-distributor-2026-10-27.xlsx): without work
  the distributor is the master's 34 Mpps wall for any N (12 to 20 % under
  mu_sq); with work it is ahead by about the extra core, +51 to +53 % with 2
  workers from 50 ns on, +25 to +27 % with 4 from 100 ns on, +10 to +12 % with
  8 from 200 ns on; strict 17.25 / 28.5 / 34.0 against mu_sq's 11.0 / 22.0 /
  30.0 at (2, 100 ns), (4, 100 ns), (8, 200 ns). mu_sq leads only at 0 ns and
  at N = 8 up to 100 ns.
- **In one line:** the best software distributor is mu_sq's equal from 50 to
  200 ns of work per packet on (the earlier the fewer the cores), and behind
  it only where the master's RX + TX wall is below the shared send queue:
  12 to 20 % without work, 5 to 9 % at 8 cores with 50 to 100 ns. What mu_sq
  buys on this NIC is therefore the 36 to 43 Mpps single-stream wall against
  34 for one core's RX + TX, not the per-core efficiency.

### 21. Frame-size sweep at 2 worker cores: mu_sq 2 lanes against 1 master + 2 workers (2026-10-29)

The user's request: throughput against the frame size, 128 / 256 / 512 /
1024 B, mu_sq with 2 lanes against the best distributor with 2 workers (plus
its master), no work and 100 / 200 ns per packet; saturation runs and the
strict rule at the no-work walls; ESP encapsulated by the requester's NIC.
Setup, tables and harness in
[results/musq-vs-dist-frames-2026-10-29](results/musq-vs-dist-frames-2026-10-29/README.md),
the charts in `results/musq-vs-distributor-frames-2026-10-29.xlsx`.

| frame | mu_sq: loss-free / saturated Mpps | distributor: loss-free / saturated | distributor, 2 RX queues: loss-free / saturated | 100 ns: mu_sq / dist | 200 ns: mu_sq / dist |
|---|---|---|---|---|---|
| 128 B | 40.5 / 40.9 | 34.0 / 34.2 | 29.0 / 35.8 | 11.8 / 17.9 | 7.8 / 11.8 |
| 256 B | 38.0 / 36.6 | 30.5 / 31.4 | 29.5 / 35.5 | 11.8 / 17.9 | 7.8 / 11.8 |
| 512 B | 29.5 / 26.5 | 25.0 / 25.1 | 30.0 / 31.3 | 11.8 / 17.8 | 7.8 / 11.8 |
| 1024 B | 19.5 / 12.6 | 16.75 / 16.8 | 22.0 / 22.2 | 11.8 / 16.8 | 7.8 / 11.8 |

- **Without work mu_sq's loss-free ceiling leads the distributor's by 16 to
  25 % at every frame size** (the shared send queue against one core's RX +
  TX); mu_sq fails on TX refusals at the next step, the distributor on RX
  loss at its master.
- **Under overload mu_sq collapses at the larger frames**: 26.5 Mpps
  saturated against 29.5 loss-free at 512 B, 12.6 against 19.5 at 1024 B,
  with 44 to 54 % of the packets refused at TX (a refused packet has cost its
  lane the RX and the send attempt, and the queue's slots stay occupied). The
  distributor's two numbers agree within 3 % everywhere (its master holds RX
  instead of refusing). mu_sq at large frames must be judged by the loss-free
  ceiling, never by an overload run.
- **The distributor's single RX queue caps it at 512 and 1024 B** (master
  80 % busy at 1024 B). Two RX queues on the master (`--rx-queues 2`, order
  kept per flow) lift the loss-free ceiling to 30.0 and 22.0 Mpps there, 2
  and 13 % above mu_sq, but lower it to 29.0 and 29.5 at 128 and 256 B (the
  uneven RSS split drops first): one queue up to 256 B, two from 512 B on.
- **With work the frame size is irrelevant** (the cores are the limit): the
  distributor is 50 to 52 % ahead at every size, its extra core, except
  1024 B at 100 ns where the single RX queue caps it at 16.8 (+42 %).

### 22. What limits one queue: RX queue, plain SQ and mu_sq at 128 B (2026-10-31)

The user's question: mu_sq forwards about 44 Mpps, testpmd with one queue stops at
about 37 (35 at 128 B); if a single queue is the limit, why do they differ, and is
the mu_sq test wrong? Offered-rate ladders, 89 runs, a fresh DUT each. Method and
data: [results/queue-limits-2026-10-31](results/queue-limits-2026-10-31/README.md);
charts: results/queue-limits-128B-2026-10-31.xlsx.

| Layout, 128 B | Nothing lost up to | Most forwarded | What stops it |
|---|---|---|---|
| testpmd: 1 RX queue, 1 TX queue | 34 Mpps | 35.6 | RX: excess lost on RX, nothing refused, core 90 % |
| musq-testapp: 1 RX queue, 1 TX queue | 34 Mpps | 35.4 | RX: same, core 97 % |
| musq-testapp: 2 RX queues, 1 TX queue, multi-packet WQEs | 60 Mpps | 62.1 | the core (100 %), nothing refused |
| musq-testapp: 2 RX queues, 1 TX queue, 1 packet per WQE | 38 Mpps | 42.6 | TX: refused with RX complete, 42 to 48 offered |
| mu_sq: 2 cores, 2 RX queues, shared ring, 1 packet per WQE | 41 Mpps | 43.7 | TX: refused with RX complete, up to 56 offered |

- **The mu_sq rate is real.** In all 89 runs the port counters agree across the link
  with difference 0 (danger50 TX = danger51 RX, danger51 TX = danger50 RX, 211 to
  451 M packets per run), and the wire counter is within 0.003 Mpps of the driver's TX
  count. About 44 Mpps forwarded means about 1 % refused at 44 offered; the loss-free
  rate is 41.
- **The two numbers are limits of different queues.** One RX queue stops at about
  35 Mpps at 128 B. This is not an effect of overload: paced runs level off there
  whether 36 or 60 Mpps is offered, the excess lost on RX. mu_sq has an RX queue per
  lane, about 22 Mpps each, so that limit never applies.
- **One send queue at one WQE per packet stops at about 43 M WQEs per second, with no
  sharing.** The same plain queue carries 62 Mpps with multi-packet WQEs, so the limit
  follows WQEs, not packets. The core is close to full in that run (97 to 100 %), but
  a core that runs out shows as RX loss with room in the ring; from 42 to 48 offered
  it is the reverse, and RX loss joins only from 52.
- **Sharing the ring costs little at this frame size:** mu_sq is within 3 % of the
  plain queue, so its ceiling here looks like the same one-WQE-per-packet limit. This
  corrects the reading in findings 13 and 15 that the limit is "the SQ's" as such: it
  is the WQE rate of one send queue, and multi-packet WQEs avoid it.
- **Not settled:** the two runs differ in more than sharing (UDP and RSS against ESP
  and esp_rr, SEND WQEs against one-packet eMPW slots, doorbell and completion
  settings, loop flags, one core against two), so the 2.6 % gap is not an advantage of
  either. What sets 43 M WQEs per second inside the NIC, and why one RX queue stops at
  35 Mpps with the core at 90 %, are not visible from these runs.

### 23. Several mu_sq groups per port: what was built and the first checks (2026-10-31)

The user wanted G groups on one port, each its own shared ring, with flows spread
over the groups "like RSS". Where the hash may live follows from the ordering
argument: a group keeps order only because lane l gets exactly every N-th packet
of *that group's* stream, so the group must be chosen in the NIC ahead of the
round robin; a core reading `mbuf->hash.rss` and re-dispatching would leave holes
in the other groups' rings and stall them. Built (uncommitted, README "Several
groups"):

- **PMD** (prom-dpdk): the group state moved from the device-shared context to
  the port (`mlx5_priv.mu_groups`), one `struct mlx5_mu_group` per
  `mu_sq_log_grp_size` consecutive TX queues (master g·N, its own DevX SQ with N
  SQNs, CQ and doorbell records; `txqs_n % N != 0` is refused instead of
  silently aliasing the first group). The datapath reads per-queue copies
  (`mu_log_grp`, `mu_sqn_8s`) instead of `sh->mu_group`, which also makes the
  WQE SQN stamping branch-free and correct for plain multi-queue ports.
  Telemetry rows carry `group`, `lane`, `sqn`; new `rte_pmd_mlx5_txq_mu_group()`.
- **Steering SDK**: `l3fwd_doca_pipelines_init_groups(G, N, burst)`; esp_rr =
  ROOT → `DOCA_FLOW_PIPE_HASH` (G entries, outer IPv4 src + dst, the HASH
  algorithm with a mask works on this ConnectX-9; ROUND_ROBIN does not) →
  STEER_g (SN bits round robin over queues g·N..). `calc_hash` predicts the
  hardware exactly. meta_rr refuses G > 1.
- **App**: `--musq-groups`, `--hash-probe`, Group row and per-queue RX rows,
  `group` column in the epoch CSV, a stale-PMD guard. Requester: one IPsec SA
  per lcore (`--esp-sa lcore`, SPI base + index, own NIC SN counter),
  `--src-ips`, and an ESP SN order check on every response (SPI and SN are
  clear text): rows "ESP SN reorders / max back / gap pkts / foreign SPI".

First checks (2 × 2, 1 packet per WQE, `mu_sq_comp_n=128 --db-wqes 128`, 2
requester lcores at 2 Mpps each, 6 M responses per lcore, hw encap):

| requester | groups | SN reorders | max back | responder TX drops | lanes of group 0 |
|---|---|---|---|---|---|
| one SA per lcore, `--src-ips 1.1.1.1,1.1.1.2` | 0 and 1 | 0 | 0 | 0 | 4,014,473 / 4,014,472 |
| one SA per lcore, `--src-ips 1.1.1.1,1.1.1.3` | both 0 | 12.4 % | 1 | 0 | 8,028,881 / 8,028,879 |
| `--esp-sa port`, `--src-ips 1.1.1.1,1.1.1.2` | 0 and 1 | 49 % | 4,879 | 361 k per group | 3,974,257 / 4,054,572 |

So: one flow per group keeps order exactly and the lanes even to one packet; two
SAs in one group reorder each other by adjacent swaps (finding 9) but stay
balanced; one port-wide SN stream split by the hash is the failure mode — random
`SN mod N` inside a group, unbounded lane skew, refusals on the leading lane.
The steering-only check before the PMD work (mu_sq off, 4 flows, sw encap) gave
the hash split 9,043,839 : 3,014,621 exactly as predicted per flow. The G = 1
start logs are unchanged apart from the new group line (SQN 0x1e80..0x1e81, CQ 16
entries); the G = 1 throughput A/B against the `.bak-before-groups` PMD and the
2 × 2 against 1 × 4 against 1 × 2 ladders (128 B, strict and max, into a
workbook with one marker per line) are the next runs.

### 24. Two rings, two flows: 75 Mpps in order, 77.5 at most; one refusal at the start of traffic ends the order (2026-11-01)

The user asked for the most MUSQ2x2 forwards with two flows in different groups. 128 B
(126 B on the wire), 1 packet per WQE, 8 requester lcores, one SA per flow, 7 s runs. Method
and data: [results/rss2-vs-musq2x2-2026-11-01](results/rss2-vs-musq2x2-2026-11-01/README.md);
charts: results/rss2-vs-musq2x2-128B-2026-11-01.xlsx.

| `--txd` per ring | Nothing lost, in order, up to | Most forwarded | What fails first |
|---|---|---|---|
| 8192 | 75 Mpps | 77.5 Mpps at 78 offered (77.36 to 77.73) | 76: refusals, then order |
| 2048 | 55 Mpps | 73.0 Mpps at 75 offered | 60: refusals at the start, then order |

- **The ring size decides the in-order rate.** With 2048 the first sweep failed its order check
  from 60 Mpps on, at about 45 % of the packets, although the steady part of the run refused
  nothing. Over the whole run it had: 1,211 refusals at 60 Mpps, all in one window in the first
  second or so of traffic, about 300 per lane on all 4 lanes. Every run that reorders has
  refusals and every run without refusals has no reorders, among all the mu_sq runs here. It is
  finding 9 again: a refused packet takes no slot, its lane stays a row out of step for good, and
  every pair comes back swapped until the end. With 8192: 0 refused and 0 reorders in all 23 runs
  from 20 to 75 Mpps.
- **Not the generator or the steering.** The same generator against a DUT with plain RSS or with
  the steering pipeline but no mu_sq: 0 reorders at 30 to 32 Mpps per flow. One mu_sq ring with
  `--txd 2048` has the same step on its own: 0 up to 35 Mpps, 38 % at 40.
- **The wall is the send queues, not the cores.** At 78 Mpps offered RX is complete and all 4 cores
  are 80.5 to 81.1 % busy while 0.3 to 0.8 % is refused. Overload costs throughput: 74.2 Mpps at 100 offered,
  26 % refused.
- **Not twice one ring, and not each ring's own limit.** At the same `--txd 2048` one ring peaks at
  44.0 Mpps (finding 22) and two at 73.0, 36.5 per ring: 1.66 times, so the rings slow each other.
  With `--txd 8192` each carries 38.8; one ring has not been measured at that size at 128 B.
- **Not bandwidth, and not a total.** 78 Gb/s of 400 on the wire. Four rings forward 100 Mpps with
  nothing lost, in order, rings 12 % full, on 8 cores at 56 %; 100 was the highest rate run. Four plain
  SQs at one SEND WQE per packet carry 85 Mpps with nothing refused, where RX loss stops them with the
  cores at 94 %. So there is no NIC limit near 78 M WQEs per second, which is what I expected before
  these runs. (One packet per WQE, `--txd 8192`, lane-epoch log on, one run per rate.)
- **Each ring drains more slowly with a second ring beside it.** One ring alone: 44 Mpps with nothing
  refused and the ring 29 % full (median), 45.8 at most. Two rings: at 37.5 Mpps per ring, less than
  one ring carries alone, each is already 43 % full, and at 39 per ring 96 % and refusing. In both
  the lanes have read what the NIC completed (`cq_done` 0.15 on average), so the NIC is what is behind.
  Finding 25 measures how far the rings go and what one costs another.
- The lane-epoch log costs little: at 78 Mpps offered 77.43 with it, 77.53 without (mean of 3).
- **Against RSS2 not yet like for like.** RSS2 reached 60 Mpps (366 refused at the start) and 66.0
  at most on 2 cores with `--txd 1024`, one run per rate; it has not had a larger ring.
- **Not settled:** what stalls all lanes in the first second; whether a longer run meets a stall
  the larger ring cannot absorb, since one refusal is enough; why a second ring slows the first.
  The order check saw 72 % of the responses at 75 Mpps: the requester's NIC drops part of a flow
  above about 27 Mpps per flow, after the wire, and port counters agree across the link in every run.

### 25. Where the rings stop: 46, 77.5 and 107 Mpps for 1, 2 and 4 rings; each ring slows the others (2026-11-01)

128 B (126 B on the wire), 1 packet per WQE, `--txd 8192`, `mu_sq_comp_n=128 --db-wqes 128`, one flow per
ring, 8 requester lcores, lane-epoch log on except the 2-ring row. Three runs around each limit. Data:
[results/rss2-vs-musq2x2-2026-11-01](results/rss2-vs-musq2x2-2026-11-01/README.md); workbook sheets Summary
and Ring interaction.

| Rings x lanes | Cores | Nothing lost, in order, up to | Most forwarded | Per ring at the peak | Cores busy at the peak |
|---|---|---|---|---|---|
| 1 x 2 | 2 | 44 Mpps | about 46 | 46 | 92 % |
| 2 x 2 | 4 | 75 Mpps | 77.5 | 38.8 | 81 % |
| 4 x 2 | 8 | 105 Mpps | about 107 | 26.8 | 64 % |
| 2 x 4 (one run per rate) | 8 | below 78 Mpps | 75.0 | 37.5 | 52 % |

- **Every limit is on TX.** The rings are full and refusing, `cq_done` about 0.1 to 0.15, nothing is lost on
  RX even at 120 Mpps offered, and the generator delivers every target. Past the peak the rate falls: 102.3
  Mpps at 120 offered on 4 rings.
- **Not the cores:** the 4 lanes per ring of 2 x 4 forward less than 2 x 2 with twice the cores (finding 16
  saw the same on one ring beyond 4 lanes). **Not the ring size:** `--txd 16384` on 2 x 2 peaks at 78.0, against
  77.5. **Not the second ring's existence or the hash pipe:** two rings with one idle forward 45.5, as one ring does.
- **Each ring slows the others, in proportion to what they carry.** Ring 0 above its limit, ring 1 far from
  its own (3 to 9 % full):

| Ring 1 forwards | 0 | 7.0 | 16.0 | 30.0 | 38.7 |
|---|---|---|---|---|---|
| Ring 0 forwards | 45.5 | 43.1 | 41.6 | 39.2 | 38.7 |

  There is no threshold, and one capacity is shared by all rings, not a fixed total: 46, then 77.5, then 107.
  The "about 0.2 Mpps off ring 0 per Mpps on ring 1" first read here is the average of a concave curve:
  finding 26 measures it finely (0.40 per Mpps at first, 0.05 at the end).
- **Not settled:** what is shared. It lies between the WQE and the wire: the NIC's TX path or its PCIe reads.
  `outbound_pci_stalled_rd`/`_wr` stay 0 over these runs, which argues against PCIe stalls unless this NIC does
  not count them. Eight plain SQs at one packet per WQE would tell whether mu_sq has a part in it; four carried
  85 Mpps with nothing refused, limited on RX (finding 24).

### 26. What one ring costs another: steep at first, flat near the shared limit; not the doorbells, not ring 1's events (2026-11-02)

The user's question: how much does one ring cost the other? Ring 0 is offered a fixed 50 Mpps (more than
it forwards alone, so it stays full and refusing), ring 1 the rest, each flow its own rate through the
requester's new `--rps-per-src`. 2 x 2 lanes, 128 B, 1 packet per WQE, `--txd 8192`,
`mu_sq_comp_n=128 --db-wqes 128`, 16 rates x 3 runs, lane-epoch log on; per-ring rates from the lanes'
posted packets. Data: [results/rss2-vs-musq2x2-2026-11-01](results/rss2-vs-musq2x2-2026-11-01/README.md)
("How much one ring costs the other"); workbook sheet Ring interaction.

| Ring 1 forwards, Mpps | 0 | 2 | 4 | 8 | 12 | 16 | 20 | 28 | 36 | both full (90 offered) |
|---|---|---|---|---|---|---|---|---|---|---|
| Ring 0 forwards, Mpps | 45.59 | 44.78 | 44.24 | 42.79 | 41.87 | 41.06 | 40.73 | 39.36 | 38.92 | 38.58 (ring 1 38.59) |

- **The cost is concave, not linear.** Per Mpps of ring 1, ring 0 loses 0.40 over the first 2 Mpps, 0.29
  from 2 to 12, 0.16 from 12 to 28 and 0.05 from 28 to 36: a ring that starts carrying anything costs the
  other most, and ring 0 levels off near 38.9, about its share when both rings are full (38.6 each, 77.2
  in all). This replaces finding 25's "about 0.2 per Mpps", which was the average over the whole range.
  More overload lowers both full rings: 75.4 Mpps in all at 94 offered, 73.9 at 100.
- **It does not follow ring 1's events.** In 100 µs epochs ring 0 forwards the same whether ring 1 rang 0,
  1 or 2 doorbells or completed 0 or 256 WQEBBs in that epoch (44.88 against 44.75 at ring 1 = 2 Mpps,
  where ring 0 is 0.8 below its 45.59 alone). The cost lasts for as long as ring 1 carries traffic.
- **It is not the doorbell batch or the wait for the slower lane.** With `--db-wqes 512` ring 1's lanes
  ring a quarter as often, the ring waits about 4 times longer for its slower lane and holds 3 times as many
  packets, and ring 0 loses the same (1.12, 1.57, 2.94, 4.65 Mpps at ring 1 = 2, 4, 10, 20, against 0.80,
  1.35, 3.04, 4.85 at 128). `--db-wqes 16` loses more (0.98 to 6.12), but there ring 0's own cores are at
  100 % and lose on RX, so it does not separate the two.
- **Not the cores:** ring 0's lanes run at 89 to 94 % busy and ring 1's on cores of their own.
- **Not settled:** what the rings share. The NIC's TX path or its PCIe/memory traffic (ring 1 adds RX
  writes, WQE and data reads and CQEs) remain. Tests that would separate them: two plain SQs in the same
  roles (does a non-mu_sq queue pay the same?), ring 1's packets received but not sent (RX against TX), and
  ring 1 at another frame size at the same packet rate (per packet against per byte).
- The NIC firmware held an internal error during the first 11 runs (another user's VF set-up, cleared by a
  reboot); their reruns agree within 0.2 Mpps except one run 0.5 low, and only the reruns are used.

### 27. MUSQ2x2 with synthetic work: the cores are the limit from 20 ns on; the work knob moves in 29 ns steps (2026-11-02)

The user asked for MUSQ2x2's max dropless throughput at 128 B against `--work fixed:<ns>` from 0 to 200 ns in
steps of 10. MUSQ2x2 as in finding 24 (2 groups x 2 lanes, 4 cores, `--txd 8192`, 1 packet per WQE, 2 flows,
one per group); per point a ladder, a bisection and 3 passing runs at the reported rate; 197 runs. 0 to 140 ns
on 2026-11-02, 150 to 200 on 2026-11-03 after a NIC firmware reset (the firmware asserted at 23:37, below);
150 ns repeats 140 ns's spin and result, so the halves agree. Data:
[results/musq2x2-work-2026-11-02](results/musq2x2-work-2026-11-02/README.md); workbook
results/musq2x2-vs-rss2-work-128B-2026-11-02.xlsx (with RSS2, finding 28).

![MUSQ2x2 and RSS2 max dropless throughput against synthetic work](results/musq2x2-work-2026-11-02/musq2x2-vs-rss2-work.png)

| Spin measured, ns | 0 | 22 | 51 | 80 | 109 | 139 | 168 | 197 | 226 |
|---|---|---|---|---|---|---|---|---|---|
| `--work fixed:` ns | 0 | 10 | 20, 30, 40 | 50, 60 | 70, 80, 90 | 100, 110, 120 | 130, 140, 150 | 160, 170, 180 | 190, 200 |
| Max dropless, Mpps | 75.5 | 62 | 45, 44.5, 45 | 34, 34 | 28.5, 27, 27 | 22.5 (all 3) | 19.25, 19.3, 19.3 | 16.9 (all 3) | 15, 15 |
| CPU busy at the max | 80 % | 93 % | 99 % | 100 % | 100 % | 100 % | 100 % | 100 % | 100 % |
| Core ns/pkt outside the spin | 53.0 | 42.0 | 37.6 to 38.6 | 37.3 | 31.8 to 38.6 | 39.0 to 39.9 | 39.4 to 39.9 | 39.6 | 40.4, 40.5 |

- **`--work fixed:<ns>` is quantised to 29 ns.** The spin loops `while (rdtsc() - start < cycles) rte_pause();`,
  about 70 TSC cycles a turn on these Ice Lake cores (PAUSE 38, RDTSC 27), so a request is rounded up to whole
  turns: 10 ns spins 22.5, 20 to 40 spin 51, 50 and 60 spin 80, and so on to 190 and 200 spinning 226
  (`harness/spin_cost.c`). That is the "nominal cycles plus 30 to 90" of finding 18, and the steps in the curve.
  All `--work` campaigns share it, so their comparisons hold, but their work axis is low by up to 29 ns
  (finding 18's 50, 100 and 200 ns spun 80, 139 and 226).
- **The cores are the limit from 20 ns on.** Outside the spin a packet costs a core 37 to 40.5 ns at every step
  from 20 ns on (31.8 at 70 ns, whose request falls on a turn boundary), so the max is about 4 × 1000 /
  (39 + spin) Mpps with the 4 cores at 99 to 100 %, and the step above it loses on RX. Without work the shared
  SQs are the limit (75.5 Mpps, cores at 80 %, the step above refuses on TX; finding 24 had 75).
- **The start of traffic sets the max.** At 7 of the 21 points (10 to 80 ns except 60) the step above the max loses 3 to
  5,052 packets only in the first two seconds of traffic, which a plateau rule leaves out (at 60, 90 and 140 ns a
  trickle of 61 to 7,791 through the run, under 0.01 %); one lost packet puts its lane a row
  out of step and the rest of the run comes back 9 to 43 % reordered, so the order check fails the run. At 10 ns
  this costs most: 62.5 to 69.5 Mpps ran loss-free in the steady part but lost 192 to 3,628 at the start, max 62.
  From 20 ns on the max is 0.4 to 4.5 % below the most the cores forwarded in any run at that point, the gap
  narrowing with more work; from 100 ns on the step above loses in the steady part too. `--rxd 1024` (finding 24's
  setting) is what fills; a deeper RX ring was not tried.
- **Two rings make no difference once there is work.** Finding 18's one ring of 4 lanes on 4 cores forwarded
  34.8 and 23.2 Mpps under overload at the same spins as 50 and 100 ns here; MUSQ2x2 carries 34 and 22.5 with
  nothing lost. The second ring pays only without work (75.5 against 44 for one ring, finding 25).
- All 116 passing runs lost nothing over the whole run (0 refused, 0 RX lost, 0 reorders, every request
  answered); every failing run lost packets at the DUT. Two passing runs just after the reset show one frame
  more sent by danger51's port than counted by danger50, outside the test traffic (most likely one of the 2
  MAC control frames the port sent after the reset; no pause counted).
- **NIC firmware assert, 23:37:13: the first mu_sq SQ numbered 0x8000.** During a DUT start (150 ns point) the
  hash pipe's second entry never completed and both PFs logged "firmware internal error" (syndrome 0x1,
  ext_synd 0x85a6). The firmware tracer in the devlink dump gives the reason: a reference count went below zero
  (`lmh_access_tree: negative counter!`, 8 entries spanning 512 KB, one 8192-WQEBB ring),
  `cmdif_dealloc_qplist_pages: reference counter expected to be greater then 0 ... qpi = 0x8000`, and
  `return_idx_to_freelist, one of the indexes is already free`: a double release of a queue's pages and index.
  Every DUT start takes the next 0x80 SQ numbers (the firmware does not reuse them at once); that start was the
  first to reach 0x8000, as mu_sq group 1's master SQ, created with the firmware's multi-user SQ attribute
  (`log_multi_user_group_size`). The previous boot fits: its hash pipe failures began at 21:36 to 21:38, exactly
  where its SQ numbers reached 0x8000 (they jumped back to 0x4000 there, then on to 0x8040), on firmware already
  in error since a 16:21:31 assert with the same ext_synd during another user's test on this PF (cause of that
  one unknown). So a fresh boot allows about 220 DUT starts (from about 0x1000, 0x80 each) before a mu_sq SQ
  reaches 0x8000. Most likely a firmware bug in the multi-user SQ feature at QP index 32768 (FW 82.48.455);
  whether a plain SQ at 0x8000 fails too is not tested. Evidence (dump, kernel logs, SQN per start):
  results/musq2x2-work-2026-11-02/fw-assert/. Recovery without a reboot (2026-11-03 00:21):
  `sudo devlink dev reload pci/0000:17:00.1 action fw_activate` (a firmware reset of both PFs) clears it
  (syndrome 0) and restarts the numbering (next start 0x13c0, 0x1400); afterwards the port is down, pause
  is on and the NIC's 66 IRQs are spread over all CPUs: `ip link set enp23s0f1np1 up`,
  `scripts/setup_hugepages_pause.sh danger51`, odd CPUs into each `/proc/irq/<n>/smp_affinity_list`.

### 28. RSS2 with synthetic work: MUSQ2x2 carries 1.8 to 1.9 times as much on twice the cores; mu_sq costs a core about 20 cycles a packet (2026-11-03)

The user asked for the same sweep for RSS2: finding 24's RSS2 (2 cores, one RX queue and one SQ each, plain RSS,
1 packet per WQE, UDP over 1024 source ports) with `--txd 8192` like MUSQ2x2 instead of 1024, and the pass rule
written out: nothing refused or lost over the whole run, start of traffic included (MUSQ2x2's passing runs of
finding 27 meet it too). 203 runs, 00:50 to 01:59, firmware healthy before and after every run. Data:
[results/musq2x2-work-2026-11-02](results/musq2x2-work-2026-11-02/README.md); workbook
results/musq2x2-vs-rss2-work-128B-2026-11-02.xlsx.

| `--work fixed:` ns | 0 | 10 | 20 to 40 | 50, 60 | 70 | 80, 90 | 100 to 120 | 130 | 140, 150 | 160 to 180 | 190, 200 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| MUSQ2x2 (4 cores), Mpps | 75.5 | 62 | 44.5 to 45 | 34 | 28.5 | 27 | 22.5 | 19.25 | 19.3 | 16.9 | 15 |
| RSS2 (2 cores), Mpps | 57.5 | 34.5 | 24.75 to 25.75 | 17.6, 18.5 | 17.3 | 14.3 | 11.7 to 11.8 | 10.1 | 8.2 | 8.3 to 8.4 | 7.8 |
| MUSQ2x2 / RSS2 | 1.31 | 1.80 | 1.73 to 1.82 | 1.84, 1.93 | 1.65 | 1.89 | 1.91, 1.92 | 1.91 | 2.35 | 2.01 to 2.04 | 1.92 |

- **With work, MUSQ2x2 forwards 1.8 to 1.9 times RSS2's rate on twice the cores.** Where both loops spin alike
  (10 to 130 ns except 70, and 190 to 200) the ratio is 1.73 to 1.93, so a mu_sq core carries 0.86 to 0.97 of a
  plain RSS core's packets. Both are core-limited there (99 to 100 % busy), and at each step both share a MUSQ2x2
  core spends about 20 TSC cycles (8 ns) more per packet (busy cycles 211 against 186 to 193 at 51 ns of spin,
  426 against 406 at 139, 638 against 614 at 226): 37 to 40 ns per packet outside the spin against 26 to 33.
  Finding 8 looked at why the mu_sq path costs more per packet; that cost stays when the work grows.
- **Without work: the shared SQs against the cores.** 75.5 against 57.5 Mpps, 1.31 times on twice the cores:
  MUSQ2x2's cores are 80 % busy and its SQs refuse one step up; RSS2's 2 cores are 94 % busy at 78 cycles per
  packet (28.7 Mpps each against 18.9). RSS2 never refused a packet in its 203 runs with `--txd 8192` (finding
  24's `--txd 1024` refused 366 at the start at 60 Mpps).
- **The spin's steps fall differently in the two loops.** Near a turn edge the code around the spin decides
  whether it takes a turn more: RSS2's 70 ns spins with its 50 and 60 ns (277 against 272 cycles per packet), its
  140 and 150 ns with 160 to 180 (566 to 576), one turn more than its 130 ns (474). The ratios 1.65, 2.35 and 2.0
  at those points come from that, not from the send queues; compare the two at equal busy cycles.
- **RSS2 loses packets at the start of traffic too.** At 11 of the 21 points the step above its max fails only on
  drops in the first two seconds of traffic (12 to 13,650 packets; 952,384 at 0 ns), at 4 on a trickle through
  the run under 0.01 %, at 6 on 0.08 to 0.74 % at RX. At 10 ns, runs from 35 to 42.5 Mpps lost nothing in their
  steady part but lost 126 to 2,215 packets at the start about one time in three, so the strict max is 34.5,
  19 % below what the steady state carries (MUSQ2x2 at 10 ns: 62 against 69.5, 11 %). The same random drops
  spread a strict max by up to 5 % across one spin step (20 to 40 ns: 24.75, 25.75, 25.25).
- All 123 passing RSS2 runs lost nothing over the whole run, with port counters equal across the link both
  ways; every failing run lost packets at the DUT. The requester's "Req lost" row is not a loss: the responder
  marks responses only under `--work header`, so with `--work fixed` the requester matches none.
- **Not settled:** where mu_sq's extra 20 cycles per packet go when the cores are the limit (lane slot
  bookkeeping, the 128-slot doorbell batch, completions), and what stalls both layouts at the start of traffic;
  a deeper RX ring or a ramped start would show how much of each strict max that costs.

### 29. RSS2 at 256 B: the same 79 cycles a packet as at 128 B; the generator stops at 55 Mpps before the cores (2026-11-03)

The user remembered an RSS core limit of about 22 Mpps and asked whether it came from 256 B frames. Finding 28's
RSS2 search at 0 ns with the requester's `--frame-size 256`, after a reboot of both hosts with the host setup
restored (pause off on both). 10 runs, 23:11 to 23:16; data in
[results/musq2x2-work-2026-11-02](results/musq2x2-work-2026-11-02/README.md), sheet "Other frames" of
results/musq2x2-vs-rss2-work-128B-2026-11-02.xlsx.

| frame | max dropless (target), Mpps | offered = forwarded, Mpps | per core | Gbit/s | CPU busy % | busy cyc/pkt | one step up |
|---|---|---|---|---|---|---|---|
| 128 B (finding 28) | 57.5 | 57.49 | 28.74 | 68.1 | 94.2 | 78.5 | 58: 952,384 lost at the start of traffic |
| 256 B | 56 | 54.92 | 27.46 | 121.3 | 90.4 | 78.8 | 56.5: the requester offers only 55.0 |

- **The cost per packet does not depend on the frame size.** 78.8 busy cycles at 256 B, 78.5 at 128 B: the
  responder swaps headers and never reads the payload. 90.4 % busy at 54.9 Mpps scales to 94.6 % at 57.5, where
  128 B stops at 94.2 %. The user's 2-core 254 B run of 2026-10-24 agrees: 28.0 Mpps per core at 93 %, 79 cycles.
- **The generator stops first at 256 B.** The requester's TX holds at 55.0 to 55.3 Mpps whatever the target (8
  lcores 98 % busy, TX rings of 1024 refusing about 0.34 Mpps each), so 54.9 Mpps is a lower bound for RSS2 here.
  Without MPRQ on the requester it stopped at 52.7 to 53.0 (the first 4 runs, kept apart); the harness now gives
  the requester MPRQ above 128 B.
- **Not the port either.** No run had a NIC discard; the 256 B RX DMA limit of about 66 Mpps (throughput.md, 4
  cores at about 80 % busy) is above this.
- **The ~22 Mpps per core the user remembered is finding 7's (2026-10-04)**: 2 cores without mu_sq, 256 B ESP,
  36 Mpps at 88 % busy and 112 cycles per packet, about 21 Mpps per core at full load; finding 8's plain RSS core
  spent 131. The cost per packet has fallen to 78 since then: the app's fast path and the -O3 PMD (2026-10-17/18,
  README "Release builds for lowest cycles per packet"), `--rxd 1024` instead of 4096, bursts of 64 instead of 32.
  Findings 7 and 8 also measured below saturation, where smaller RX bursts cost more per packet (finding 8). How
  much each change contributed was not measured, but the frame size played no part.
- **Not settled:** RSS2's exact max at 256 B. It needs a requester that offers more than 58 Mpps of 256 B (deeper
  TX rings or more lcores; on 2026-09-30, 4 lcores with MPRQ and `--txd 4096` offered 64 Mpps).

### 30. Two groups of 4 and 8 lanes: MUSQ2x4 doubles MUSQ2x2 once the cores are the limit; MUSQ2x8 stays at the rings' 47 Mpps (2026-11-04)

The user asked to add mu_sq with 2 groups of 2, 4 and 8 cores to the max dropless test: MUSQ2x4 (8 cores) and
MUSQ2x8 (16 cores, every CPU of the NIC's NUMA node, main lcore 31 on the other), same search, requester and
pass rule as finding 27, 4096 descriptors per lane as MUSQ2x2 (`--txd 16384` and `32768` per ring). 338 runs,
00:10 to 02:14. Data: [results/musq2x2-work-2026-11-02](results/musq2x2-work-2026-11-02/README.md) (section
"MUSQ2x4 and MUSQ2x8"); workbook results/musq2x2-vs-rss2-work-128B-2026-11-02.xlsx, now with all four cases.

| `--work fixed:` ns | 0 | 10 | 20 to 40 | 50, 60 | 70 | 80, 90 | 100 to 120 | 130 to 150 | 160 to 180 | 190, 200 |
|---|---|---|---|---|---|---|---|---|---|---|
| MUSQ2x2 (4 cores), Mpps | 75.5 | 62 | 44.5 to 45 | 34 | 28.5 | 27 | 22.5 | 19.25 to 19.3 | 16.9 | 15 |
| MUSQ2x4 (8 cores), Mpps | 71.5 | 67.5 | 62 to 62.5 | 61.5, 62.5 | 57 | 53.5 | 44.5 | 36.5 to 38.5 | 33.75 | 30 |
| MUSQ2x8 (16 cores), Mpps | 50 | 50 | 46.5 to 48 | 47, 46.5 | 47 | 46.5 | 46.5 to 47.5 | 46.5 to 47.5 | 47 | 47, 46.5 |
| RSS2 (2 cores), Mpps | 57.5 | 34.5 | 24.75 to 25.75 | 18.5, 17.6 | 17.3 | 14.3 | 11.7 to 11.8 | 8.2 to 10.1 | 8.3 to 8.4 | 7.8 |

- **Core-limited, a mu_sq core costs the same in a group of 4 lanes as of 2.** From 70 ns on MUSQ2x4's cores
  are 99 to 100 % busy and it forwards 1.98 to 2.0 times MUSQ2x2 (1.90 at 130 ns, a low draw), with the same busy
  cycles per packet at each spin step (336, 355 to 358, 426 to 430, 496 to 498, 567 to 568, 638).
- **The two shared rings carry less the more lanes share them.** At 0 ns, refused at TX one step up in each
  case: 75.5, 71.5 and 50 Mpps for 2, 4 and 8 lanes per ring, the cores 80, 53 and 38 % busy. They also carry
  less as the cores get busier: MUSQ2x4 71.5 at 0 ns, 61.5 to 62.5 from 20 to 60 ns at 82 to 98 % busy,
  refused at TX each time; MUSQ2x8 50 at 0 and 10 ns, 46.5 to 48 from 20 ns on.
- **MUSQ2x8 never reaches its cores' limit up to 200 ns.** 46.5 to 50 Mpps at every point (23 to 25 per ring),
  refused at TX one step up at every point, its cores 38 to 88 % busy. It is behind MUSQ2x4 up to 90 ns and
  ahead from 100 ns (47 against 44.5; 46.5 against 30 at 200 ns). Its cores also spend more per packet (292 busy
  cycles at 0 ns against MUSQ2x4's 141; 727 against 638 at 226 ns of spin): at about 3 Mpps per core each loop
  pass handles fewer packets (finding 16 saw the same with 8 lanes).
- All 216 passing runs lost nothing over the whole run and kept the order (0 refused, 0 lost, 0 reorders, port
  counters equal across the link both ways).
- **SQ numbers and the firmware.** Each start takes 0x80 SQ numbers for 2 groups of 2, 4 or 8 lanes alike (one
  0x40 block per group). The harness now reads them from each DUT start and stops before 0x8000 (finding 27),
  or with `--fw-reset` (allowed by the user for these sweeps) resets the firmware and restores the port. It
  reset once (01:26, SQ numbers at 0x7e87); no firmware error occurred, and the runs after the reset match those
  before.
- **Not settled:** whether MUSQ2x8's rings are held back by their 32768 descriptors or by their 8 lanes (finding
  16's single ring of 8 lanes at `--txd 8192` carried 41.5 Mpps alone, against about 25 per ring here; a few
  0 ns runs at `--txd 8192` and `16384` would tell), and why a ring carries less when its lanes are busier.

### 31. The shared SQ in software, inside the PMD: the same wall as mu_sq, 20-30 cycles per packet above an RSS core, exact order with stride placement (2026-11-04)

Requested as "another SW baseline that uses a shared bit map for core
synchronization", the example being the shRing receive rings
(github.com/BorisPis/shRing-dpdk, `mlx5_rx_burst_rmp`: every core refills
its own WQEs of a shared ring, marks them in a bitmap, whoever finds the 64
at the head done rings the doorbell), then "I want to test it in a mlx PMD".
Two implementations exist: `--shared-txq` in the app (a ring of mbuf slots
in front of one TX queue, whoever finds done slots at the head sends them
with `rte_eth_tx_burst`) and `--sw-sq` in the prom-dpdk mlx5 PMD (N queues
post into one hardware SQ, README "Software-shared SQ in the PMD"). The PMD
version was tested with traffic (`docs/results/sw-sq-pmd-2026-11-04/`, table
in its README; 128 B, 1 packet per WQE, `-O2` PMD, `--txd 8192 --rxd 4096`,
bursts of 64):

- **It works** in every layout tried: RSS and the NIC's ESP round robin,
  one and two shared SQs, 2 and 4 queues on one SQ, 1-packet and 32-packet
  slots. At 8 Mpps with request matching nothing is lost, every CQE names
  the slot expected, RTT p50 11-19 us.
- **The wall is the SQ's, as under mu_sq**: 2 cores forward 39.2 Mpps with
  claims and 40.8 Mpps with stride placement at saturation (TX drops from
  refused claims beyond that, the ring full at 8,064 slots), against the
  39-43 Mpps of two mu_sq lanes (findings 16, 18, 25). 4 cores on one SQ
  stay there (34.8 Mpps, the doorbell lock busy 36 % and the completion lock
  70 % of attempts). 2 x 2 forwards 61.9 Mpps with the cores at 96 %.
- **Cost per core**: 99-101 cycles per packet at the wall with claims, 110
  with stride, against 79 for an RSS core (finding 28) and about 99 for a
  mu_sq lane (RSS + 20). A first design that freed every slot's mbufs on
  the completing core from a shared per-slot list cost 141-144 cycles and
  left the cores the limit at 33.5 Mpps (34.6 with one completion per 32
  slots instead of 8): the mbuf hand-over, not the CQ reads, was the cost.
  Keeping the mbufs lane-local (each queue's own elts, a per-queue FIFO of
  claims, only the completed slot count shared) removed 40 cycles per
  packet.
- **Order**: a single flow round-robinned over the two cores by the NIC
  comes back in exact order with the stride placement (the 4 M-chunk stream
  IDENTICAL), as under mu_sq with 1-packet slots, since queue i's k-th slot
  is slot k*N+i; with claims in burst order it is reordered within about a
  burst (49 % of chunks, extent mean 37, max 165), since each core's burst
  of consecutive claims holds every other packet. With four flows sharing
  the two queues the stride placement still shows reorders of up to 5 (the
  finding-9 effect).
- **The mempool rule**: the port's `MBUF_FAST_FREE` returns a completed
  batch to the first mbuf's pool, so queues fed from per-lcore pools drain
  one pool into another (44 M `rx_mbuf_allocation_errors` in the app-level
  mode's first run); the lcores of a shared queue or SQ now share one pool.

Not measured: strict (loss-free) ceilings, the `-O3` builds (rebuilt with
the new PMD the same day), other frame sizes, per-packet work, latency at
low rates, 8 queues on one SQ, and the app-level mode at saturation.

### 32. The software-shared SQ in the PMD against MUSQ2x2 and RSS2 with work: 0.94 of mu_sq, 24 cycles per packet more per core, order kept with stride placement at no cost (2026-11-04)

**Read with finding 66 (added 2026-11-30).** "At no cost" compares stride with claims. Against mu_sq the shared SQ
costs 400-770 cycles per send pass (finding 66), the 24 cycles a packet below at bursts of 32. mu_sq ran `--db-wqes
128` here and sw-sq did not, which is worth 3 % through NAT at 2x2 and nothing with the spin at 2x4.

Finding 27's strict sweep (`docs/results/musq2x2-work-2026-11-02/`, cases `swsq2x2` and `swsq2x2s`,
harness `sweep.py`; table and chart in that README's last section and in the workbook
`musq2x2-vs-rss2-work-128B-2026-11-02.xlsx`) run on the PMD's software-shared SQ in MUSQ2x2's layout: 2
groups x 2 queues on 2 plain SQs, 4 cores, `--txd 8192`, 1 packet per WQE, `mu_sq_comp_n=128`, the
requester's NIC-encapsulated ESP with one flow per group, `MUSQ_BUILD=o3`, all 21 work points, 3 passing runs
of 3 at the reported rate. SWSQ2x2 claims slots in burst order (no order check: a round-robinned flow is
reordered within a burst by design); SWSQ2x2S uses mu_sq's own placement (queue i's k-th packet at slot
k*N+i) and is held to MUSQ2x2's order check.

- Max dropless throughput, Mpps, MUSQ2x2 / claims / stride / RSS2: 0 ns 75.5 / 73 / 70 / 57.5; 10 ns 62 / 56 /
  53.5 / 34.5; 20 ns 45 / 40.5 / 41 / 24.75; 50 ns 34 / 31.25 / 31.25 / 18.5; 100 ns 22.5 / 21.5 / 21.25 / 11.8;
  150 ns 19.3 / 18.6 / 18.5 / 8.2; 200 ns 15 / 14.6 / 14.5 / 7.8.
- Both placements run at 0.86 to 0.97 of MUSQ2x2 everywhere, 0.94 on average from 20 ns on, and are equal to
  each other within the search's resolution (one claims point, 120 ns, landed a step low): keeping a flow's
  exact order with the stride placement costs nothing. Against RSS2 they are 1.5 to 2.3 times, 1.8 on
  average, on twice the cores, as MUSQ2x2 is.
- Per core apart from the spin, averaged over 20 to 200 ns: 181 busy cycles per packet for both placements
  against MUSQ2x2's 157 and RSS2's 149. So the software sharing (one atomic add per burst with claims, one
  atomic OR per bitmap word, the try-locked doorbell and completion pass, one acquire read of the completed
  count per burst) costs a core about 24 cycles per packet more than a mu_sq lane and 32 more than a plain RSS
  core, where mu_sq's hardware merge costs 8.
- At 0 ns, where the two rings' rate limits MUSQ2x2 (75.5, finding 24), the claims reach 73 and the stride 70;
  what stops every case one step up is drops at the start of traffic (and so the order, for the stride
  placement and mu_sq alike). No refusal or loss in any passing run; no firmware reset was needed (a `--sw-sq`
  start takes about 0x15 SQ numbers).

So the hardware mu_sq buys 6 % of throughput over the best software sharing of one SQ at equal cores, and
the ordering guarantee under round-robin steering is available in software at the same price. Larger groups:
finding 33. (The 0 and 10 ns points above were redone the same evening with the right-sized mempool of
finding 33: claims 71.5 and 59.5, stride 74 and 52 Mpps; the order-checked cases' 0 to 10 ns points scatter
by a few Mpps from run to run, one packet lost at the start of traffic failing a run.)

### 33. The software-shared SQ at 4 and 8 queues per SQ: equal to MUSQ2x4, 1.23 times MUSQ2x8; a too-large mempool, not the ring, collapses a shared SQ (2026-11-04, afternoon and evening)

**Read with finding 66 (added 2026-11-30).** "Equal to MUSQ2x4" holds where the rings' TX limits (0-60 ns of work).
Where the cores limit, sw-sq carries 5-11 % less: its send pass costs 400-770 cycles more than a mu_sq lane's.

Finding 32's sweep on MUSQ2x4's and MUSQ2x8's layouts (cases `swsq2x4[s]`, `swsq2x8[s]`: 2 shared SQs x 4
queues on 8 cores with 16384-WQEBB rings, x 8 queues on 16 cores with 32768; table and per-size charts in
`docs/results/musq2x2-work-2026-11-02/`, workbook `musq2x2-vs-rss2-work-128B-2026-11-02.xlsx`):

- 4 queues per SQ: equal to MUSQ2x4 within the search's step at 0 to 60 ns (72 against 71.5 Mpps at 0 ns; the
  two plain SQs drain what the two mu_sq rings drain), 0.93 to 0.96 from 70 ns on where the cores limit, 0.97
  on average; per core apart from the spin 192 busy cycles per packet against the lane's 166.
- 8 queues per SQ: 1.23 times MUSQ2x8 at every work level, 55 to 65 Mpps against 47 to 50. MUSQ2x8 sits at
  its rings' 47 Mpps (finding 30); two plain SQs under 8 queues each drain 57 to 65, below the 72 of 4 queues
  (the 8-way contention costs the SQ wall about 10 Mpps); 16 cores never limit below 160 ns.
- Claims and stride placement equal at every size; the stride placement's order check passes everywhere.

So, with the sizes measured: at 2 queues per SQ mu_sq is 6 % ahead and costs a core 24 cycles per packet
less; at 4 it is even (the plain SQ's rate equals the mu_sq ring's, the extra 26 cycles per core show only
when the cores limit); at 8 the software sharing is 23 % ahead, since the mu_sq rings stop at 47 Mpps while
plain SQs reach 57 to 65.

The mempool lesson: the first 4-queue sweep collapsed (37.5 Mpps loss-free; at 74 offered 24 forwarded with
the SQs pinned at their in-flight bound and the cores half idle). Not the CQ, the placement, the completion
spacing, the in-flight count (new devarg `sw_sq_inflight` caps it; 7936 slots on a 16384 ring still
collapsed) nor the ring size alone (2 queues on a 16384 ring drain 43 Mpps when full): the app sized a
group's pool from `--txd` per lcore plus the shared ring, 262,143 mbufs (512 MB) for 4 lcores on a 16384 ring;
with 131,071 the same ring forwards 72 Mpps, and an 8192 ring with 262,143 collapses to 24. A DMA working set
of 1 GB across the two groups is what the NIC cannot drain at full rate; mu_sq and RSS never see it with their
16 to 32K per-lane pools. The app now sizes a `--sw-sq` group's pool for what it holds (`--pool-size`
overrides it), and the sw-sq CQ has 4 x headroom. Keep the pool small in any shared-queue design.

### 34. The first NAT sweep, with the only distributor runs through an NF: the distributor stays at its master's 33-34 Mpps with or without NAT; an SA whose outer destination varies reaches the DUT already out of order (2026-11-05, written up 2026-11-24)

Campaign `docs/results/nf-transit-2026-11-05/` (points and runs CSVs per case, raw logs, `order-issue/`). It was
written up from those files on 2026-11-24: no README or workbook was made at the time, and the sweep script is not in
the directory (its `harness/` holds only `build_xlsx.py`, `plot.py` and the group-hash patch).

**Setup.**
- 128 B ESP frames from 8 requester lcores, encrypted by the requester's NIC: 2 SAs (sources 1.1.1.1 and 1.1.1.2,
  4 lcores each), 16 source ports. Each packet's outer destination is drawn with Zipf 0.99 from 1,048,576 addresses
  (`--dst-pop`).
- NF `nat`: an `rte_hash` of the same 1,048,576 destinations, about 42 MB. Every run's NF check passed (no miss; NF
  packets = port RX packets). Calibrated on one RSS core at 15 Mpps: 38.4 ns a packet.
- Cases:
  - RSS on 2 cores with each SA on one core (`rss2o`), and on 4 cores with the SAs spread by the hash (`rss4`); one
    packet a WQE (`txq_mpw_en=0`).
  - MUSQ2x2 and MUSQ2x4, SWSQ2x2 and SWSQ2x4 in stride placement: `--group-hash src`, one SA per group, 1-packet
    slots, `--txd 8192`.
  - The distributor with `--dist-self`, order `rr`: 1 master with 4 or 8 workers (`dist4`, `dist8`), on
    multi-packet WQEs (`--pkts-per-wqe 32`).
- Verdict: the highest rate at which 3 of 3 runs of 7 s lose nothing, in steps of 0.25-0.5 Mpps. Order was reported
  and not judged, for the reason in part 2. 0 ns of work.

**1. Maxima.**

| Case | Cores | No NF, Mpps | NAT, Mpps | NAT's time, ns a packet | What limits with NAT |
|---|---|---|---|---|---|
| RSS, each SA on one core | 2 | 58.5 | 25.0 | 39.8 | the cores (96 % busy) |
| RSS spread | 4 | 91.0 | 50.0 | 39.1 | the cores (two at 95 %) |
| MUSQ2x2 | 4 | 75.0 | 44.0 | 40.7 | the cores (94 %) |
| SWSQ2x2 stride | 4 | 75.0 | 39.5 | 41.2 | the cores (95 %) |
| MUSQ2x4 | 8 | 74.0 | 72.5 | 43.2 | the rings: cores 85 % busy, loss at the next step |
| SWSQ2x4 stride | 8 | 73.0 | 72.0 | 42.8 | the rings: TX refused at the next step |
| Distributor, 4 workers | 1 + 4 | 33.75 | 33.75 | 39.0 | the master (100 %); workers 44-47 % busy |
| Distributor, 8 workers | 1 + 8 | 34.0 | 32.75 | 38.7 | the master (100 %); workers 22-23 % busy |

- **NAT costs every design 39-43 ns a packet.** With 2 cores a ring the cores then limit, and the order at four
  cores is RSS 50, mu_sq 44, stride 39.5: what a lane costs over an RSS core shows. With 4 cores a ring the two
  rings' TX limit is back (72.5 and 72).
- **The distributor does not move.** Its master is the limit with and without the NF: 33.75 and 33.75 Mpps with 4
  workers, 34.0 and 32.75 with 8. The workers have most of their time left.
- **Through NAT the distributor is behind every other design.** By the project's rule (workers against lanes): 4
  workers carry 33.75 Mpps against 44 on 4 lanes, 8 workers 32.75 against 72.5 on 8 lanes. Counting the master
  too: 5 cores carry 0.77 of MUSQ2x2's 4 and 0.68 of RSS's 4.
- **Limits of this comparison.** RSS and the rings ran at one packet a WQE, the distributor on multi-packet WQEs.
  Two SAs only: no column for one heavy flow or for more flows. RSS on 8 cores has no points. Action items M4 and
  S1 take these up.

**2. An SA whose outer destination varies is out of order before the DUT's software sees it.**
- At the sweep's first point (MUSQ2x2, no NF, 74 Mpps) the requester counted 38 % of the responses out of SN order,
  with nothing lost. The sweep went on with order reported only. Its reorder column (2.6-68 %) mixes what follows
  with the return path and is not used.
- Experiments of that day (`order-issue/exp*.py`, figure `order-issue/order-issue.png`). Their raw runs were in a
  session scratch directory and are gone; the numbers are the ones in `order-issue/draw.py`.
  - The DUT checked each SA's SNs on arrival (`--rx-sn-check`), per core for RSS and per lane for mu_sq.

    | Case | Destination fixed | Destination varies per packet |
    |---|---|---|
    | RSS2, 5 Mpps | 0 | 4 of 35.2 M |
    | RSS2, 20 Mpps | - | 0.049 % |
    | RSS2, 40 Mpps | - | 1.81 % |
    | MUSQ2x2, 20 Mpps, one SA | - | 0.40 % |
    | MUSQ2x2, 40 Mpps, two SAs | 0 | 6.34 % |

  - So the order is lost between the requester NIC's numbering and the DUT's RX queues, before any DUT software. It
    grows with the rate, and the DOCA steering path loses more than rte_flow. Which of the two NICs does it was not
    separated.
  - With a fixed reply source (`--reply-src`) the requester's count for RSS2 matched the arrival count: 1.6 %
    against 1.8 % at 40 Mpps. RSS and the return path add nothing.
- **What a ring does with such input.** Placement by fill count puts a lane's k-th packet into slot k·N + lane.
  - Two neighbours that swapped, in different lanes: sent in order again.
  - Two packets of the same lane that swapped: sent in their swapped slots.
  - End to end at 40 Mpps: mu_sq 8.7 % out of order, RSS2 1.6 %.
- **What followed.** `--group-hash src` and `--rss-hash src` (an SA stays in one group or on one core),
  `--reply-src` and `--rx-sn-check` came from this day. Later NF tests kept each SA's outer addresses fixed, or
  measured order within inner flows behind the NIC's decap (findings 36-43).
- **Open.** This is what finding 36 names as the likely cause of its reordering within flows without loss: a trace
  varies its addresses per packet. Here it was measured without the decap. Whether placement by SN (finding 47)
  repairs it, and how many packets arrive too late for their slot, has not been tested (action item M7).

### 35. Stride sw-sq against mu_sq and RSS: equal where the rings limit, 0.92-0.94 where the cores do; in order exactly up to the first drop, then out of order and stranding for the rest of the run, as mu_sq (2026-11-07)

Campaign `docs/results/swsq-stride-2026-11-06/` (README, `cmp.png`, workbook `swsq-stride-2026-11-06.xlsx`).

**Setup.**
- The night plan was stopped after its first blocks. Block CMP then compared the software-shared SQ in stride
  placement (`--sw-sq N --sw-sq-stride`) with mu_sq and RSS.
- Layouts: 2 rings × 2 cores and 2 rings × 4 cores, at 128 B and 0 or 100 ns of work.
- RSS ran at equal cores with one NIC-ESP SA per core (`--steer-src`), so its order is checked the same way. RSS2
  UDP was kept as the earlier reference.
- Each case got a strict search, then 2 runs each at 0.9-1.5 × its own max. 353 runs.

**1. Max throughput.**
- **0 ns, where the rings limit:** stride and mu_sq are equal within the search's step: 73 / 74 Mpps at 2x2 and
  72.5 / 71 at 2x4.
- **100 ns, where the cores limit:** stride gets 0.94 (2x2) and 0.92 (2x4) of mu_sq: 21.25 / 22.5 and 41 / 44.5. It
  costs 25-37 busy cycles a packet more per core, and mu_sq costs 31-35 more than an RSS core.
- **RSS at equal cores** reaches 92 / 97 at 0 ns (1.24 / 1.37 × mu_sq) and 24.25 / 48.5 at 100 ns (1.08 / 1.09 ×),
  but only with one flow per core.
- **Under overload** every case forwards 1-8 % above its strict max, since the strict max is set by chance losses
  when traffic starts. At 0 ns, 1.5 × overload costs the rings 7-12 % of that peak; RSS stays flat.
- **Correction to findings 28 and 32:** RSS2 UDP at 0 ns is 65.5 Mpps, not 57.5. The 2026-11-03 search failed its
  first try at 58 on a start-of-traffic loss and never went higher. MUSQ2x2/RSS2 at 0 ns is 1.13, not 1.31. The
  points with work are unaffected (11.8 at 100 ns again).

**2. Stranded packets at the end.**
- Stride and mu_sq strand packets if and only if the run dropped one. 0 of 79 clean runs stranded anything; every
  one of their 117 runs with a drop did. RSS never stranded, in 154 runs.
- **0 ns:** the NIC's RX drops fall evenly on the cores, the lanes end a few packets apart, and tens to about 1,000
  are stranded.
- **100 ns:** one lane per ring falls behind and the others post on to the in-flight bound. Stride strands 7.8 K
  (2x2) and 21.7 K (2x4) at the median; mu_sq strands 0.6-0.7 of that, 5.5 K and 12.7 K. These packets never leave
  the DUT.
- The idle-queue blocks this morning show the same mechanism at its extreme:
  - **A1:** with one of two queues idle, stride and mu_sq forward 0 and hold 4,032 / 4,096 packets.
  - **A1b:** after 3 s idle, both queues at 16 Mpps forward everything, but the 3.3 K / 3.7 K gap stays stranded.
  - **A2:** stride and mu_sq forward exactly 2 × the slower queue. Claims and RSS forward the sum.

**3. Order at high throughput.**
- Stride and mu_sq are indistinguishable. Every clean run is in order at any load up to the max. Every run with a
  drop is out of order from the first drop to the end.
- Once a lane lags, the share sits at its ceiling: every response of the lagging lanes, 50 % per 2-lane ring and
  75 % per 4-lane ring in the requester's 1 s rows. At 0 ns it is 24-42 %.
- The reorder depth reaches the stranded count: ESP SN max back up to 23 K at 2x4, 100 ns.
- RSS with one SA per core never reorders, even at 1.5 × overload, but cannot spread a flow over cores.

**Conclusion.** Stride buys mu_sq's order guarantee in software at mu_sq's ring-limited rate and about 6-8 % less
when the cores limit. It shares mu_sq's failure mode exactly: neither design resynchronises its lanes after a
loss. A single drop costs the order and strands up to the ring's in-flight bound for as long as the queues run.
Order at high throughput therefore holds only below the strict maximum. The morning's other results were K0 = 73.5
Mpps, and with variable work (A3) stride gets 0.93-0.95 of mu_sq, as with fixed work.

### 36. A real trace through NIC ESP steering + decap and NAT: RSS leads at 2 cores, stride 0.93 of mu_sq; stride and mu_sq reorder within flows without any loss, 0.04-0.09 % at 20 Mpps on 2 lanes and 3-4 % at 32 Mpps on 4 and 8; the slot skip makes NAT drops harmless (2026-11-07)

Campaign `docs/results/trace-nat-2026-11-07/` (README, `plot.png`, workbook `trace-nat-2026-11-07.xlsx`).

**Setup.**
- **ESP is only a steering shim.** The requester's NIC encrypts every packet with one SA, and the SN drives the DUT
  NIC's round robin.
- **The DUT's NIC decrypts and strips it** right after the steering: a new SECURE_INGRESS chain in the prom-dpdk
  pipelines SDK, `--esp-decap nic`.
- **RSS (`esp_rss`) gets the same decap** and hashes on the inner 5-tuple.
- **The application runs static NAT** on the original packet, with 655 K destinations, the L4 checksum updated.
- **Traffic:** a MAWI samplepoint-F trace (2026-10-01, 50 M IPv4 TCP/UDP packets, 9.78 M flows) replayed with
  per-flow sequence numbers, so order is checked per flow.
- **A new PMD call, `rte_pmd_mlx5_tx_skip`,** lets a dropping lane give up its slot: a NOP slot on mu_sq, a published
  empty slot on the shared SQ.
- **Layouts:** one ring of 2, 4 or 8 lanes, -O3, 1 packet per WQE. 439 runs.
- **Found on the way:** UDP 4500 (NAT-T) and 4791 (RoCEv2) packets vanish in the esp_rr steering once the NIC has
  removed the shim. The requester shifts those ports by one.

**Correction made the same night.** The harness first read "Flow reorders >= 3" as the reorder count, which is 0.2-23 %
of the real one. `harness/recount.py` re-derived every run from the raw logs. Order is now measured, not a pass
criterion.

**1. Max throughput.** The lossless maxima below mean nothing refused, lost or stranded, at the DUT or at the
requester.
- **2 cores (the cores limit):**
  - RSS 21.75, mu_sq 20.75, stride 19.25 Mpps at 128 B.
  - Busy cycles per packet: 217 / 229 / 248. Stride is 0.93 of mu_sq, as in findings 32 and 35.
  - The trace's sizes give 21.75 / 19.75 / 18.7.
  - RSS's busiest core gets 52.9 % of the packets. The trace's flows are not skewed enough to hurt it.
- **4 and 8 cores:** every case is lossless up to the requester's RX limit with the trace, 32-33 Mpps. The DUT's own
  counters go further:
  - 4 cores: stride ≥ 36, mu_sq 38, RSS 36.3-39.6.
  - 8 cores: stride 40, mu_sq 34 (one 8-lane ring stops sending there), RSS ≥ 50.7 (the generator).
- **Under overload** (2 cores, 1.5 ×), RSS rises to 29.9 Mpps, while mu_sq levels at 25.3 and stride at 23.0.

**2. Stranded packets.**
- Without a loss, nothing is stranded.
- Overload strands 1.7-3.4 K on 2 lanes, as in finding 35.
- NAT drops without the skip strand 12-11,868. With the skip they strand 0.
- RSS never strands.

**3. Order.**
- **With the trace, stride and mu_sq reorder packets within flows even when nothing is lost.** Flow reorders per
  million responses:
  - 0 at 2 Mpps;
  - 400-900 at 19-21 Mpps on 2 lanes (2,100-2,500 at the trace's sizes);
  - 120-360 at 5 Mpps, 1,000-2,500 at 10, 12-14 K at 20, 25-29 K at 30 and 27-38 K at 32 on 4 and 8 lanes.
- **stride and mu_sq are alike.** 4 lanes reorder 15-25 × as much as 2 near 20 Mpps.
- **The displacements are short:** max back ≤ 26. Reorders 3 or more back are 0.2 % of them on 2 lanes, 2-8 % on 4
  and 10-23 % on 8.
- **RSS reorders nothing in any run.**
- **Likely cause:** RSS's zero shows each flow keeps its own order on the way. Finding 35 showed the rings exact with
  synthetic traffic. So the SN stream likely reaches the DUT's queues out of order between flows, as nf-transit
  measured on arrival when the addresses vary. A lane that is a row early or late then swaps two packets of a flow
  that sit less than a row apart.
- **Not yet measured:** each lane's arrival order. The NIC decap removes the SN before the app sees it.
- Once a loss puts the lanes out of step (overload, or drops without the skip), 8-42 % of the responses are reordered.

**4. NAT drops and the slot skip.**
- **With the skip,** dropping 0.002 % to 8 % of the packets (unmapped destinations) leaves the order at the no-drop
  level for the rate and strands nothing, on mu_sq at 2 and 4 lanes and on stride at 4.
- **Exception: stride 1x2 at 8 %.**
  - It lost at RX at 99.9 % CPU, and 120 K skips were refused on a full SQ. 30 % reordered, 2.8 K stranded.
  - The same run without the skip lost only 10, so the skips' own cost is the likely cause: one claim + publish per
    run of holes.
  - A burst-with-holes call, one claim per burst, would remove it.
- **Without the skip,** the smallest drop share already reorders 8-16 %.

**Conclusion.**
- On real traffic behind a real NF, the SN round robin splits the load exactly (RSS's busiest of 2 cores carries
  52.9 %), but does not keep flows in order. At rates where lanes help, 1-4 % of the packets are reordered within
  their flows, with no loss anywhere.
- RSS keeps every flow in order and is also the fastest at 2 cores with this NF.
- The slot skip fixes the NF-drop problem of finding 35 for mu_sq and, at moderate drop shares, for stride.
- The order between flows before the queues is the next thing to localise: the README lists the experiment.

### 37. Three heavy flows through NAT: all three forward 18-22 Mpps; RSS2 stops at 26, MUSQ2x2 at 42, SWSQ2x2 at 36, each where its busiest core does (2026-11-10)

Campaign `docs/results/heavy3-nat-2026-11-10/` (README, `plot.png`, workbook `heavy3-nat-2026-11-10.xlsx`).

**Setup.**
- **Traffic:** 3 flows carry all the load. Each is one source with its own NIC ESP SA, destination 2.2.2.2, 128 B.
- **DUT:** the NIC decrypts and strips the shim (`--esp-decap nic`); static NAT maps 2.2.2.2 to 10.0.0.1.
- **The split is 2:1.** RSS2 puts two flows on one core. In MUSQ2x2 and SWSQ2x2 the NIC's group hash puts two flows
  in group 0, whose 2 lanes then each carry 1/3 of the load.
- **Pass:** nothing lost or refused in the steady windows. 2 runs per rate, 64 runs.
- **First run of the decap with 3 SAs and 2 groups:** SA 0 decrypted every SPI, with 0 bad syndromes in all runs.

**Result.**

| | RSS2 (2 cores) | MUSQ2x2 (4 cores) | SWSQ2x2 stride (4 cores) |
|---|---|---|---|
| 18 / 20 / 22 Mpps | all forwarded | all forwarded* | all forwarded |
| busiest core at 22 Mpps | 14.7 Mpps, 99.5 % busy | 7.3 Mpps, 88 % | 7.3 Mpps, 92 % |
| highest rate, both runs pass | **26** | **42** | **36** |
| its busiest core there | 17.3 Mpps | 14.0 Mpps per heavy lane | 12.0 Mpps per heavy lane |

\* One MUSQ2x2 run at 18 Mpps lost 5,428 packets in one mid-run second. That is isolated: the repeat run, and every
run from 20 to 42 Mpps, lost nothing.

- **The core with the most load decides.** RSS2's busy core carries 2/3 of the load, a 2x2 heavy lane 1/3. So
  MUSQ2x2 reaches 1.62 × RSS2 and SWSQ2x2 1.38 ×, on twice the cores.
- **The 2:1 split wastes capacity:** the light group's lanes are 75-80 % busy at those rates.
- **Per busy core:** RSS 17.3 Mpps, mu_sq 14.0, stride 12.0. Stride is 0.86 of mu_sq here, below the 0.92-0.94 of
  findings 32 and 35.
- **NAT on one cached entry costs 26-27 ns a packet** in all three.
- **Not measured:** order (the decap removes the SN, and group 0's two SAs interleave anyway), and RSS on 4 cores.

### 38. One heavy flow through NAT: RSS2 forwards none of 18-22 Mpps losslessly (max 17, one core); MUSQ2x2 reaches 28 and SWSQ2x2 24, on the 2 lanes of one group (2026-11-13)

Campaign `docs/results/heavy1-nat-2026-11-13/` (README, `plot.png`, workbook `heavy1-nat-2026-11-13.xlsx`).

**Setup.**
- **Traffic:** one flow from 6 requester lcores: 1.1.1.1 → 2.2.2.2, UDP 1025 → 12345, 128 B at the application.
  - RSS2 gets it as plain UDP.
  - MUSQ2x2 and SWSQ2x2 get it inside ESP, with one NIC SA, 162 B on the wire. The DUT NIC decrypts and strips it
    (`--esp-decap nic`).
- **DUT:** static NAT (2.2.2.2 → 10.0.0.1), `--work header`, -O3, 1 packet per WQE.
- **Placement:** RSS2 puts the flow on one core. In the 2x2 cases the group hash puts the single SA in group 0,
  whose 2 lanes split it exactly 50/50; group 1 idles.
- **Pass:** nothing lost or refused in the steady windows, both runs at a rate. 32 runs.

**Result.**

| | RSS2 (2 cores) | MUSQ2x2 (4 cores) | SWSQ2x2 stride (4 cores) |
|---|---|---|---|
| 18 / 20 / 22 Mpps | forwards 17.6 / 17.7 / 17.9, loses the rest | all forwarded | all forwarded |
| highest rate, both runs pass | **17** | **28** (1.65 × RSS2) | **24** (1.41 × RSS2, 0.86 × MUSQ2x2) |
| busiest core there | 17.0 Mpps, 141 cycles/pkt | 14.0 Mpps per lane, 171 | 12.0 Mpps per lane, 199 |

- **Each design uses half of its cores.** RSS cannot split the flow, so its second core idles. mu_sq and stride
  spread the flow over the 2 lanes of one group, and the other group's 2 cores idle. The ratios to RSS2, 1.65 ×
  and 1.41 ×, are close to finding 37's 1.62 × and 1.38 × with 3 flows split 2:1.
- **The per-core limits are those of finding 37:** RSS 17-17.3 Mpps, a mu_sq lane 14.0, a stride lane 12.0. So the
  number of flows only decides how much load lands on the busiest core.
- **Per packet on a full core at 2.4 GHz:**
  - RSS 134-141 cycles, a mu_sq lane 167-171 (+30), a stride lane 189-199 (+58).
  - NAT is 58-62 cycles of each.
- **Busy % misleads on lanes at low load:**
  - At 9 Mpps a lane shows 95-98 % busy, with 8-10-packet bursts and 253-260 busy cycles per packet.
  - It is full only when its bursts reach the 32-packet `--rx-burst`.
- **The requester is the limit for matching, not for the verdict.**
  - One 5-tuple puts every response on one requester RX lcore. It takes 15.3-16.5 M/s at about 120-130 cycles
    each, five of six completing cross-core; the requester NIC drops the rest (requester LOST in every run).
  - "Req lost" is booked to the sending core when it reuses an unanswered tracker slot, so it shows on the TX-only
    cores. Every loss is an RX drop; the requester's TX dropped nothing.
  - Offered was 100.0 % of the target throughout. The verdict uses the DUT's counters, and the DUT's NIC TX equalled
    the offered rate in every passing run.
- **Not measured:** order (the decap removes the SN).

### 39. One elephant flow on 4 lanes per group: MUSQ2x4 and SWSQ2x4 both reach 42 Mpps, stopped by the NIC sending from the one ring, not by the cores (2026-11-14)

**Read with finding 66 (added 2026-11-30).** Equal because the one ring's TX limits both. sw-sq spends 400-770 cycles
more per send pass (12-25 a packet at bursts of 32); it shows as CPU here and as 5-11 % of the throughput where the
cores limit.

Campaign `docs/results/heavy1-nat-2x4-2026-11-14/` (README, `plot.png`, workbook `heavy1-nat-2x4-2026-11-14.xlsx`).

**Setup.** Finding 38's test with 4 lanes per group:
- The same single flow, NAT and verdict.
- MUSQ2x4 and SWSQ2x4 (stride) on 8 cores, `--txd 16384 --rxd 2048`. The one SA lands in group 0, whose 4 lanes
  split it exactly 25 % each; group 1's 4 cores idle.
- RSS2 rerun as a same-day control.
- 65 runs.

**Result.**

| | RSS2 (2 cores) | MUSQ2x4 (8 cores) | SWSQ2x4 stride (8 cores) |
|---|---|---|---|
| highest rate, both runs pass | **17** | **42** (2.47 × RSS2) | **42** (2.47 × RSS2) |
| next rate | 18: RX missed | 44: refused at TX, forwards 42.76 | 44: refused at TX, forwards 42.75 |
| busiest core at the max | 17.0 Mpps, full | 10.5 Mpps, RX bursts 13.5 of 32 | 10.5 Mpps, RX bursts 20.7 of 32 |
| 2 lanes per group (finding 38) | 17 | 28, its cores | 24, its cores |

- **The limit moved from the cores to the NIC.**
  - At 44 Mpps both designs are refused at TX, every lane equally, with nothing missed at RX; the stride SQ is full.
  - Both forward 42.75 Mpps when overloaded: the rate at which the NIC sends from one ring with 4 lanes.
  - This agrees with finding 25 (one ring, 44-46 Mpps with 2 lanes), finding 30 (rings carry less with more lanes)
    and finding 33 (a plain SQ under 4 queues drains what a 4-lane mu_sq ring drains).
- **Doubling the lanes on the flow's group:**
  - takes mu_sq from 28 to 42 Mpps (× 1.5), because the ring stops it first;
  - takes stride from 24 to 42 (× 1.75).
  - Stride's per-core cost (+20-28 cycles per packet, finding 38) no longer matters once the ring limits. Stride
    is closer to its own core limit, though: 99 % busy at 42-44 against mu_sq's 96 %.
- **So for one elephant flow, the ceiling is the NIC's rate for one ring, about 42-43 Mpps here.** More lanes on the
  flow's group cannot raise it, and neither mu_sq nor stride gets past it.
- **RSS2 repeats finding 38:** 17 Mpps on its one core.
- **Unchanged from finding 38:** the requester's single RX core shows losses in every run (TX 0 drops, no GEN), and
  order is not measured.

### 40. Two and twenty flows through NAT: RSS2 34-36 Mpps (2 cores at about 18 each), MUSQ2x4 and SWSQ2x4 both 72 (two rings' TX); 20 flows change nothing against 2 balanced ones (2026-11-14)

**Read with finding 66 (added 2026-11-30).** Equal because the two rings' TX limits both (cores 73 % against 85 % busy
below). Where the cores limit, sw-sq carries 5-11 % less.

Campaign `docs/results/flows-nat-2026-11-14/` (README, `plot.png`, workbook `flows-nat-2026-11-14.xlsx`).

**Setup.**
- **Sources:** 1.1.1.3 and 1.1.1.2, picked so the group hash puts them in different groups and plain RSS on different
  rss2 cores. Each carries half the load from 8 requester lcores.
- **f2:** one 5-tuple per source. **f20:** sports 1025-1034, so 20 5-tuples.
- **RSS2 gets plain UDP.** MUSQ2x4 and SWSQ2x4 get ESP with one SA per source (one per group), decapped by the DUT NIC.
- **DUT:** NAT and `--work header`, with finding 39's options.
- **Runs:** step 4 from 24 Mpps, refined by 2; 143 runs.

**Result.**

| | RSS2 (2 cores) | MUSQ2x4 (8 cores) | SWSQ2x4 stride (8 cores) |
|---|---|---|---|
| 2 flows, max lossless | **34** | **72** (2.12 × RSS2) | **72** |
| 20 flows, max lossless | **36** | **72** (2.00 × RSS2) | **72** |
| next rate fails on | RX: 2 cores full at about 18 Mpps each | TX: 2 rings, about 74.5 Mpps together | TX, the same |
| 1 flow (findings 38, 39) | 17 | 42 | 42 |

- **RSS2 is limited by its cores, about 18 Mpps each** (132-133 cycles per packet at 2.4 GHz, NAT 58).
  - f2's 34 and f20's 36 are that same limit either side of a 2 Mpps step. At 36 each core needs exactly 18.0: f2
    lost 0.35 % at RX and f20 passed.
  - Both tests were balanced 1:1 on the two cores; the 20 5-tuples hashed 10:10 by chance. More flows add nothing
    over 2 well-placed ones.
- **The 2x4 cases are limited by the NIC's TX from two rings,** about 74.5 Mpps together (37 per ring), against
  42.75 for one ring alone (finding 39).
  - Their cores are well below their limit: 9 Mpps per lane, RX bursts 19-21 of 32, 73 % (mu_sq) and 85 % (stride)
    busy.
  - mu_sq and stride are equal.
- **f20 repeats f2 for mu_sq and stride.** They steer by SA, and both tests carry 2 SAs.
- **With balanced flows, the shared rings give 2.0-2.1 × RSS2 on 4 × the cores.** With one flow it was 2.47 ×,
  because RSS2 then used one core.
- **Requester:**
  - 0 TX drops, no GEN.
  - In f2 the responses of each source land on one requester core (17.4 and 14.7 M/s), so losses are recorded.
  - In f20 they spread over all 8 cores.
- **Not measured:** order (the decap removes the SN).

### 41. Real traffic over two SAs: MUSQ2x4 and SWSQ2x4 forward everything the generator sends (≥ 64 Mpps, 3.2 × RSS2's 20) and reorder 2-6 % within flows; one SA spread over two groups strands packets (2026-11-14)

Campaign `docs/results/trace2sa-nat-2026-11-14/` (README, `plot.png`, workbook `trace2sa-nat-2026-11-14.xlsx`), and the
stopped `docs/results/flows1024-nat-2026-11-14/`.

**One SA over two groups breaks lane balance.**
- The 1024-flow attempt sent one SA to 1,024 destinations. The group hash (outer source + destination) gave each
  group a random half of the SA's sequence numbers.
- The 4 lanes of a group, chosen by SN, drifted apart. The ring held the packets of the lanes ahead.
- Every 3 Mpps musq2x4 run stranded 10,632-15,392 packets at the end: exactly the sum over each group of (the
  busiest lane's packets − each lane's).
- So with more than one group, each group needs its own SA with an unbroken SN stream: `--group-hash src` and one SA
  per group, as finding 34 used.

**Requester change (uncommitted):** `--tx-trace` with `--esp-sa lcore --src-ips`. Each lcore replays its trace flows
from its own address under that address's SA. The trace's destinations, ports, protocols and TCP flags stay.

**Setup.**
- **Traffic:** finding 36's MAWI trace (50 M packets, 9.78 M flows, 655,653 destinations), rebuilt and checked against
  11-07.
- **Requester:** 14 lcores split 7/7 between SA 1.1.1.1 (group 0) and SA 1.1.1.2 (group 1), for 50.0/50.0 % of the
  trace.
- **Frames:** 162 B on the wire, 128 B after the DUT NIC's decap.
- **DUT:** NAT on the trace's destinations.
  - RSS2 uses `esp_rss`.
  - MUSQ2x4 and SWSQ2x4 use `--group-hash src`, `--txd 16384 --rxd 2048`.
- **Runs:** 63.

**Result.**

| | RSS2 (2 cores) | MUSQ2x4 (8 cores) | SWSQ2x4 stride (8 cores) |
|---|---|---|---|
| highest rate, both runs pass | **20** | **≥ 64** (GEN at 68) | **≥ 64** (GEN at 68) |
| what stops it | its busier core, 51.8 % of the trace (166 cycles per packet, NAT 71) | the generator: 14 lcores give 65 Mpps | the same |
| flow reorders, loss-free runs | 0 | 2.0 % at 24 Mpps, rising to 5.7 % at 68 | 1.8 % at 24, rising to 5.9 % at 68 |

- **At 65.3 Mpps the DUT loses and strands nothing.**
  - Its lanes are at 94-97 % with RX bursts of 12-15 of 32, so they still have room.
  - The two rings' ~74.5 (finding 40) is not reached.
  - So the shared-ring cases forward at least 3.2 × RSS2 on 4 × the cores, and their own limit with real traffic is
    still unmeasured.
- **The groups stay balanced** (0.500/0.500 up to 44 Mpps, 0.508/0.492 at 68), and every lane takes exactly a quarter
  of its group. The SA split does what it should.
- **RSS2's real-traffic limit is about 20 Mpps** (finding 36: 21.75).
  - Its busier core carries 51.8 % of the trace and saturates at about 14.4 Mpps.
  - NAT over 655 K destinations costs 71 cycles per packet, against 58 with one entry.
- **Order:** with no loss, mu_sq and stride reorder 2-6 % of the responses within flows, rising with the rate, by at
  most 9-34 packets. RSS never reorders. This is the disorder of finding 36.
- **Recorded, outside the verdict:**
  - 2 isolated MUSQ2x4 losses (at 28 and 48 Mpps), both rerun clean.
  - 8 runs at 40-52 Mpps that stranded 30-192 packets at the end without a steady-window loss; their order is left
    out.
  - The requester's receive side misses responses from 40 Mpps up.

### 42. The LB network function (stateless Maglev) with 1, 2, 3, 5 flows and real traffic: every case forwards 1.2-1.8 × what it did through NAT where its cores limit; the shared rings give 1.3-1.75 × RSS2, and the rings' TX caps the 2x4 cases (2026-11-14)

Campaign `docs/results/lb-flows-2026-11-14/` (README, `plot.png`, workbook `lb-flows-2026-11-14.xlsx`).

**Setup.**
- **NF:** `--nf lb` with its defaults: 16 services × 64 backends of 1,024, Maglev tables of 65,537 slots. It keeps no
  per-flow state.
- **Synthetic tests:** N flows = N sources, one 5-tuple each. A pick step (hash probe plus one-source RSS runs) chose
  sets that split 1:0, 1:1, 2:1 and 3:2 on both the groups and RSS2's cores.
  - RSS2 gets plain UDP. The 2x cases get ESP with one SA per source, decapped by the DUT NIC, with
    `--group-hash src`.
- **Real traffic:** finding 41's MAWI trace over 2 SAs, 14 requester lcores.
- **Cases:** RSS2; MUSQ2x2 and SWSQ2x2 stride (4 cores, 11-13 options); MUSQ2x4 and SWSQ2x4 stride (8 cores, 11-14
  options).
- **Runs:** step 4, refined by 2; 423 runs; one gated firmware reset.

**Result** (highest rate where both runs pass, Mpps; × = against RSS2):

| Test | RSS2 | MUSQ2x2 | SWSQ2x2 stride | MUSQ2x4 | SWSQ2x4 stride |
|---|---|---|---|---|---|
| 1 flow | 24 | 38 (1.58) | 32 (1.33) | 42 (1.75) | 42 (1.75) |
| 2 flows | 48 | 68 (1.42) | 66 (1.38) | 72 (1.50) | 72 (1.50) |
| 3 flows, 2:1 | 36 | 52 (1.44) | 48 (1.33) | 58 (1.61) | 56 (1.56) |
| 5 flows, 3:2 | 42 | 58 (1.38) | 54 (1.29) | 60 (1.43) | 60 (1.43) |
| real traffic | 36 | ≥ 60 (GEN at 64) | 58 | ≥ 60 (GEN at 64) | ≥ 60 (GEN at 64) |
| through NAT, same test | 17 / 34 / 26 / – / 20 | 28 / – / 42 / – / – | 24 / – / 36 / – / – | 42 / 72 / – / – / ≥ 64 | 42 / 72 / – / – / ≥ 64 |

- **LB costs 21-27 cycles per packet on the busiest core**, against 58 for NAT with one entry (finding 40) and 71 over
  the trace's 655 K destinations (finding 41). The trace barely raises LB's cost: it has no per-flow table.
- **RSS2 is its busier core:** 24-25 Mpps (95-100 cycles per packet at 2.4 GHz; NAT about 18).
  - Each test's maximum is that divided by the busier core's share (1.0, 0.5, 0.667, 0.6).
  - On the trace the core does 18.7 Mpps (128 cycles, NAT 14.4); with 51.8 % on it that gives 36.
- **SWSQ2x2 stride is its lanes:** 16 Mpps each at 100 % busy, 144-148 cycles, 22 more than a mu_sq lane (finding 32:
  24). Its maxima follow the busier group's share the same way. On the trace it does 14.5 per lane, 58 in all.
- **MUSQ2x2 is its lanes with one flow** (19 Mpps each, 126 cycles).
  - With both groups loaded it fails on TX refusals first, with lanes at 95-96 %. The rings and the cores limit it
    about equally.
  - On the trace its lanes are at 99 % at 60. The generator, not the DUT, stopped it at 64.
- **The 2x4 cases are the rings' TX limit, mu_sq and stride alike, lanes 59-89 % busy:**
  - one ring 42 (as finding 39);
  - two equal rings 72 (as finding 40);
  - unequal rings 56-58 at 2:1 and 60 at 3:2. The busier ring fails near 40 when the other carries 20: finding 26's
    shared TX capacity.
  - On the trace both pass 60, and only the generator (62 offered at 64) stops them.
- **Against RSS2:** the 2 extra cores of MUSQ2x2 give 1.38-1.67 ×, stride 1.29-1.61 ×. The 6 extra cores of the 2x4
  cases give 1.43-1.75 ×, capped by the rings. Where the cores limit, every case forwards more with LB than with NAT
  (RSS2 1.4-1.8 ×, the 2x2 cases 1.24-1.36 ×). Where the rings limit, the numbers are unchanged.
- **Order (trace only, runs without whole-run loss):**
  - RSS never reorders.
  - The 2x2 cases reorder 0.9-1.2 % at 20-24 Mpps, rising to 2.5-2.7 % at 58-64.
  - The 2x4 cases reorder 3.9 % at 40 and 5.0-5.6 % at 56-64.
  - At most 27 packets back. mu_sq and stride are equal (findings 36, 41).
- **With 2-3 SAs in one group (f3, f5) the 2x4 lanes end 3-5 packets apart.** Each SA stops at its own place in the SN
  round robin, so those packets are stranded at the end of the run. It is bounded by the number of SAs and doesn't
  drift, unlike one SA over two groups (finding 41).
- **Harness fix during the run, agreed:** a stop counts as generator-bound only if the DUT lost nothing at that rate.
  SWSQ2x2 on the trace had failed at 60 with real losses and 97.8 % offered. Its refine at 58 passed.

### 43. The NAT matrix filled in: MUSQ2x2 58 / SWSQ2x2 52 at 2 and 20 flows, 48 / 40 on real traffic; 3 flows again RSS2 26, MUSQ2x2 44, SWSQ2x2 38, both 2x4 cases 56 (TX); the 2x2 cases stay at their busiest group's two cores, the 2x4 cases at the rings' shared TX (2026-11-15)

Campaign `docs/results/nat-fill-2026-11-15/` (README). All the NAT rows are now in one workbook,
`docs/results/nat-combined-2026-11-15.xlsx`, with the same layout as the LB workbook.

**Setup.**
- **The cells measured:**
  - MUSQ2x2 and SWSQ2x2 at 2 and 20 flows, with finding 40's traffic: 1.1.1.3 and 1.1.1.2, 8 lcores, the NIC's
    default group hash.
  - All five cases at 3 flows, with LB's traffic (finding 42): 1.1.1.1-3, 12 lcores, `--group-hash src`, RSS2 on
    plain UDP, the 2x cases on 162 B ESP. This replaces finding 37's row, which predates the template's traffic rule.
  - MUSQ2x2 and SWSQ2x2 on real traffic, with finding 41's traffic: MAWI over 2 SAs, 14 lcores, `--work fixed:0`,
    NAT over the trace's destinations. The trace rebuild took 4 h that day: the MAWI archive served it at 13-205 KB/s.
- **NAT:** one entry plus 7 fillers, `--work header` (synthetic), and the 11-13/11-14 case options.
- **Runs:** step 4 Mpps, refined by 2. 168 runs, 36 of them on the trace. 4 were reruns of isolated failures, all of
  which passed. No firmware reset.

**Result** (highest rate where both runs pass, Mpps; × = against RSS2):

| Test | RSS2 | MUSQ2x2 | SWSQ2x2 stride | MUSQ2x4 | SWSQ2x4 stride |
|---|---|---|---|---|---|
| 1 flow (findings 38, 39) | 17 | 28 (1.65) | 24 (1.41) | 42 (2.47) | 42 (2.47) |
| 2 flows | 34 (40) | **58** (1.71) | **52** (1.53) | 72 (40) | 72 (40) |
| 3 flows, 2:1 | **26** | **44** (1.69) | **38** (1.46) | **56** (2.15) | **56** (2.15) |
| 20 flows | 36 (40) | **58** (1.61) | **52** (1.44) | 72 (40) | 72 (40) |
| real traffic | 20 (41) | **48** (2.40) | **40** (2.00) | ≥ 64 (41) | ≥ 64 (41) |

- **MUSQ2x2 is its busiest group's two lanes, at 14.0-14.7 Mpps each** (163-171 busy cycles per packet). That gives
  28 with one group loaded, 58 with two (29 each), and 44 at 2:1 (29.3 in the busier group). It fails on RX with
  those lanes at 100 %; the rings never refuse at these rates.
- **SWSQ2x2 stride does the same at 12.0-13.0 per lane:** 24, 52 and 38, 0.86-0.90 of MUSQ2x2. Its busiest lane
  spends 184-188 cycles per packet against mu_sq's 163-164: the shared SQ's 20-25 cycles (findings 32, 42: 22-24).
- **20 flows = 2 balanced flows** for the 2x2 cases too (58 / 52 both times), as finding 40 found for RSS2 and the
  2x4 cases.
- **The 2x4 cases at 2:1 stop on TX refusals at 58, with lanes at 80-89 %.** The busier ring then carries 38.7 Mpps
  next to 19.3 on the other.
  - So one ring gives about 42.75 alone (finding 39), about 37.3 next to a ring at 18.7, and 36 next to a ring at 36.
  - The second ring costs the first about 0.29 Mpps per Mpps up to 18.7, then about 0.08: the concave cost of
    finding 26.
  - LB's 56-58 at 2:1 (finding 42) is the same limit.
- **Against finding 37's 3-flow row:** RSS2 gives 26 again, now on plain UDP. MUSQ2x2 and SWSQ2x2 each gain 2 Mpps
  (42 → 44, 36 → 38), with 162 B ESP on the wire, `--rxd 4096` and 12 requester lcores instead of 6.
- **Against RSS2, through NAT:**
  - The 2 extra cores of MUSQ2x2 give 1.61-1.71 ×, stride 1.41-1.53 ×.
  - The 6 extra cores of the 2x4 cases give 2.0-2.5 × in every synthetic test, capped by the rings.
  - These ratios are higher than LB's (1.38-1.58 and 1.43-1.75): NAT costs more cycles per packet, so the extra cores
    count for more before the rings cap them.
- **On real traffic each 2x2 lane does less, and RSS2's core does even less:**
  - A mu_sq lane: 12.0 Mpps, 199 cycles, 74 of them in NAT over 655 K destinations.
  - A stride lane: 10.0 Mpps, 239 cycles. Stride's extra cost doubles to 40 cycles, with smaller bursts (22 packets
    against 28).
  - RSS2's busier core: 10.4 Mpps at about 52 % of the trace (227 cycles, mean burst 13.7; finding 41).
  - So the 2x2 cases gain 2.40 × and 2.00 × here, against 1.4-1.7 × in the synthetic tests. One mu_sq lane forwards
    more than one RSS core on this traffic, the reverse of the synthetic tests (14.5 against 17-18).
  - The cause was not examined; RSS2 on the trace also takes ESP decapsulated by its NIC (`esp_rss`).
- **Order on the trace** (runs with no whole-run loss):
  - MUSQ2x2 reorders 1.2-2.2 % within flows (24-48 Mpps), SWSQ2x2 0.9-2.1 % (20-44).
  - At most 19 packets back.
  - This is in line with LB's 2x2 cases (finding 42: 0.9-1.2 % at 20-24, 2.5-2.7 % at 58-64) and below the 2x4 cases'
    2-6 % (finding 41).
- **Correction (2026-11-25, offline re-judge, [paper/rejudge](paper/rejudge/README.md)):** with the NIC's buffer
  discards counted in the steady windows, as finding 44 introduced, the trace maxima are one step lower: MUSQ2x2
  **44** (5,651 discards in a run at 48), SWSQ2x2 **36** (2,909 at 40). The other cells of this table, and the maxima
  of findings 41 and 42, do not change.

### 44. Frame size: RSS2, MUSQ2x2 and SWSQ2x2 are within 5 % at 64-128 B and equal again from 1024 B (the DUT's PCIe link); in between RSS2 leads by 5-10 %, because the shared rings' TX limit falls faster with the bytes than RSS2's RX limit; RSS2 loses only as NIC buffer discards (2026-11-15)

**Read with finding 66 (added 2026-11-30).** "Stride equals mu_sq" holds because neither is CPU-bound here; its 7-14
cycles a packet more are the send-pass cost of finding 66.

Campaign `docs/results/frame-size-2026-11-15/` (README, `plot.png`, `plot-detail.png`), workbook
`docs/results/frame-size-2026-11-15.xlsx`.

**Setup.**
- **Frames:** 64-1484 B at the application. RSS2 gets plain UDP; the 2x2 cases get the same packet inside ESP (one
  SA per source, +34 B on the wire), decapped by the DUT's NIC.
- **Cases and traffic:** finding 40-43's case options, no NF, `--work header` (0 µs). 2 flows (1.1.1.1 / 1.1.1.7),
  one per group and one per RSS2 core; 8 requester lcores with `--txd 4096` and MPRQ.
- **Search:** a strict search per (case, frame), resolution 0.5 Mpps (0.25 below 20), the maximum confirmed by 3
  passing runs. 293 runs, one gated firmware reset.
- **Verdict change:** RX loss now includes the NIC's receive-buffer discards (`rx_prio0_buf_discard_packets`) in the
  steady windows, not only `rx_missed`. RSS2 at 64 B had "passed" 67.5-71.5 Mpps while forwarding 66.

**Result** (max lossless, Mpps; × = against RSS2):

| Frame (B) | 64 | 128 | 192 | 256 | 384 | 512 | 1024 | 1484 |
|---|---|---|---|---|---|---|---|---|
| RSS2 | 65 | 64 | 60 | ≥ 52.6 (generator) | 45.5 | 38.5 | 22.5 | 16.5 |
| MUSQ2x2 | 65 (1.00) | 67 (1.05) | 56 (0.93) | 51.5 | 41.5 (0.91) | 35.5 (0.92) | 22.5 (1.00) | 17 (1.03) |
| SWSQ2x2 stride | 65 (1.00) | 67.5 (1.05) | 57 (0.95) | 52.5 | 41.5 (0.91) | 35.5 (0.92) | 22.5 (1.00) | 17 (1.03) |
| Gbit/s at the max | 33 | 66-69 | 86-92 | 105-108 | 128-140 | 145-158 | 184 | 196-202 |

- **What stops RSS2 is the NIC's receive buffer, at every size,** never `rx_missed`, even with its cores at 98-99 %
  at 64-192 B. Per RX queue: 32.5 Mpps at 64 B, 22.75 at 384, 19.25 at 512, 11.25 at 1024. Its cores fall to 85 %
  at 512 B and 44 % at 1484 B. The generator capped it once, at 256 B (52.6 Mpps offered).
- **What stops the 2x2 cases is TX refusals on the shared rings, at every size:** 32.5 Mpps per ring at 64 B, 28 at
  192, 20.75 at 384, 17.75 at 512 (17 → 73 Gbit/s per ring), with the cores at 81-92 % at small frames and 41-50 %
  at large ones. That is the byte-dependent ring ceiling of finding 16 (one ring at 512 B: 29.5 there, two here
  35.5).
- **From 1024 B all three are the same** (22.5 and 16.5-17 Mpps): 23-25 GB/s of payload each way on the DUT's Gen4
  x16 link, as stock testpmd on this port (23 / 16.4 Mpps at 1022 / 1518 B, finding 16). The 400 Gb/s port carries
  only 209 Gbit/s there.
- **Stride equals mu_sq** (0.5-1 Mpps ahead at 128-256 B, identical from 384 B), with 7-14 cycles a packet more on
  its busiest lane. Neither is CPU-bound here.
- **At 64-128 B the 2x2 cases reach only 65-67.5 Mpps,** against the 74-75.5 of findings 24, 30 and 35. Those runs
  had no NIC decap, `fixed:0` work, `--rxd 1024` and a requester without MPRQ. Which of these costs the 10 % was not
  isolated.
- **Busy cycles per packet rise with the frame size** (RSS2 73 → 127, MUSQ2x2 118 → 231) because the RX bursts
  shrink as the packet rate falls (56 → 16 and 21 → 10 packets), not because of the payload.
- **Order:** 0 reorders in every run at every maximum.
- **Earlier campaigns:** the harnesses of findings 36-43 counted `rx_missed` only. A read-only re-check found
  steady-window NIC discards (up to 25 K a run) in 1-6 passing runs per 2x case on real traffic (findings 41-43;
  none in the synthetic tests). Those trace maxima may be one step too high and were not re-judged; the campaign
  README lists them.

### 45. The SW-SQ lock under stress: contention follows the attempts per lock, set by the tx-mode; it costs CPU (hundreds of cycles a packet in immediate mode) and strands packets in half the immediate-mode runs, but never lowers the maximum, which stays the ring's TX (2026-11-16)

**Read with finding 66 (added 2026-11-30).** "Never lowers the maximum" holds for these layouts, where the ring's TX
limits. Where the cores limit, the lock and the lines shared with it cost 5-11 % of the throughput in accumulate mode
(finding 66: the lock word alone takes 55-70 % of the HITM loads `perf c2c` sampled).

Campaign `docs/results/swsq-lock-2026-11-16/` (README, `plot.png`, `plot-detail.png`), workbook
`docs/results/swsq-lock-2026-11-16.xlsx`.

**Setup.**
- **The lock:** one try-lock word per shared SQ (`sq->lock`). Every send pass of every queue tries it twice, once to
  poll completions and once to ring the doorbell. A loser never retries, and nothing re-scans on unlock.
- **Layouts:** 8 DUT lcores as 4x2, 2x4 and 1x8, i.e. 2, 4 and 8 contenders per lock. Stride, with claims at 1x8;
  mu_sq at the same layout as the lock-free control.
- **Traffic:** 128 B, ESP with one SA per group, NIC decap, `--work header`.
- **Blocks:** L1 contenders (fixed 8-32 Mpps plus strict maxima), L2 tx-mode immediate vs accumulate and bursts of 8
  vs 64, L3 `comp_n` 16/128/1024, L4 20 short repeats per case for stranding, L5 RTT at 0.5-8 Mpps.
- **Runs:** 306, no firmware reset.

**Result.**
- **Contention depends only on the attempts per lock.** All layouts fall on one curve: doorbell busy about 0.1 at
  0.25 M attempts per lock per second, 0.45 at 1-1.5 M/s, and 0.8-0.85 at 5-8.5 M/s.
  - In accumulate mode (0.06-0.08 lock attempts per packet), doorbell busy at 32 Mpps is 0.04 / 0.18 / 0.40 for 2 / 4
    / 8 contenders.
  - In immediate mode, a 1-packet RX burst makes a `tx_burst` pass with 2 lock attempts, so 1x8 runs at 0.63-0.85
    from 4 Mpps up.
  - `comp_n` changes nothing (0.845-0.854 at 16 Mpps).
- **The maximum is always the ring's TX, never the lock:**

| Contenders per lock | SW-SQ stride | Claims | mu_sq |
|---|---|---|---|
| 2 | ≥ 50.5 | — | ≥ 49.5 |
| 4 | 74.5 | — | 73 |
| 8 | 41.5 | 41 | 34 |

  - The 2-contender maxima are the generator's: about 50 Mpps with 4 SAs.
  - swsq1x8s also gets 41.5 in immediate mode with bursts of 8 or 64 (83 % and 81 % of doorbell attempts failing),
    and 41-41.5 at every `comp_n`.
  - With 8 lanes on one ring, SW-SQ beats mu_sq (1.22 ×, as finding 33 found at 2x8).
- **The cost is CPU.**
  - In accumulate mode the busiest SW-SQ lane spends 10-57 cycles a packet more than mu_sq at the same layout, with no
    trend in the number of contenders.
  - In immediate mode, 1x8 spends +567, +914, +421 and +250 cycles a packet over mu_sq at 4, 8, 16 and 24 Mpps (25,
    64, 80 and 83 % busy, against mu_sq's 13-52 %). Immediate mode costs mu_sq only 9-17 % over accumulate.
- **Missed doorbells strand packets in about half the immediate-mode runs.** L4 used 20 clean runs per case, each 1 s
  + 3 s at 70 % of the maximum:
  - stride 1x8 with bursts of 8: 10 of 20, 0.50 (0.30-0.70 Wilson), 1-14 packets;
  - claims: 9 of 20, 1-10 packets;
  - accumulate mode at 1x8 and at 4x2: 0 of 20 each.
  - Over the campaign: 26 of 73 clean immediate-mode runs stranded, against 0 of 71 accumulate-mode stride runs and 2
    of 11 accumulate-mode claims runs at 1x8. mu_sq: 0 of 40.
  - Finding 35's 3-5 % was accumulate mode at the plateau; immediate mode multiplies the lock attempts per packet by
    about 8.
- **No latency tail from the lock.** At 0.5-8 Mpps in immediate mode, swsq1x8s stays within 1 µs of mu_sq at p50 and
  p99.9 (8 / 10-11 µs at 8 Mpps), with the same maximum of 19 µs. A doorbell skipped during traffic is repaired by
  the next lane's publish within about a microsecond; only the end of traffic leaves packets behind.
  - swsq4x2s shows a 21-25 µs maximum in every run, with its lock the least busy. That points elsewhere; it was not
    examined.
- **A fix** would let the unlocking holder re-check the bitmap head, or a "doorbell wanted" flag set by the losers,
  after releasing the lock. That is a PMD change, not made. Finding 46 made it.

### 46. The missed-doorbell fix: the lock holder re-checks the bitmap after unlocking; stranding goes from 28 of 155 clean runs to 0 of 157, maxima unchanged, CPU +5-14 points in immediate mode only (2026-11-16)

Campaign `docs/results/swsq-lockfix-2026-11-16/` (README, `RUNCARD.md`, `compare.png`, `pmd/fix.patch`), workbooks
`docs/results/swsq-lockfix-2026-11-16.xlsx` and `docs/results/swsq-lock-before-after-2026-11-16.xlsx`.

**The fix** (prom-dpdk mlx5 PMD, uncommitted; `MLX5_SW_SQ_DB_RECHECK`, default 1):
- After releasing `sq->lock`, from a doorbell or a completion pass, the holder reads the bitmap bit at `head`. If that
  slot is done but unannounced, it takes the lock again and rings, at most 64 rounds per call.
- Publishing (OR, then the lock test) and releasing (unlock, then the bitmap test) are seq_cst, so the holder always
  sees the slots of a queue that found the lock held. On x86 only the unlock changes, to an `xchg`.
- Rings by the re-check are logged per queue at port stop.
- Installed for `MUSQ_BUILD=o3` ppw1 only. The old library is in `/homes/ofekdg/dpdk-eval/backup-before-db-recheck-
  2026-11-16/`.

**The test:** finding 45's, rerun unchanged (same harness, L4 at the same rates). 289 runs, one gated firmware reset.

**Result.**
- **Stranding is gone.** In L4 (1x8, immediate mode, bursts of 8):
  - stride 10 of 20 → **0 of 20**;
  - claims 9 of 20 → **0 of 19** (one run lost at RX, so not clean; it stranded 0 too).
  - Over the campaigns: 28 of 155 clean SW-SQ runs stranded before, 0 of 157 after.
  - The re-check rang 80 K-880 K times per L4 run: the race is common, and before the fix it only showed when traffic
    stopped.
- **Maxima unchanged within one search step:**
  - 1x8: 41.5 / 41.5 (accumulate), 41.5 → 41 (immediate, bursts of 8), 41.5 / 41.5 (bursts of 64), 41 → 40.5 (claims);
  - 2x4: 74.5 → 73.5;
  - 4x2: generator-bound in both;
  - the mu_sq controls are identical (34 / 73 / ≥ 49.5).
- **CPU:**
  - In accumulate mode +0-3 % cycles a packet.
  - In immediate mode at 8 queues per lock, the busiest lane costs +53 / +15 / +7 / +7 % at 4 / 8 / 16 / 24 Mpps
    (25 → 39 %, 64 → 74 %, 80 → 86 %, 83 → 89 % busy). At the maxima the cores are 3.5-5 points busier.
  - The reason: with 85 % of lock attempts failing, nearly every unlock finds new slots and goes round again, 0.2-0.5
    M extra lock-and-doorbell rounds a second per group.
- **Latency unchanged** (L5): swsq1x8s 8 / 11 / 20 µs at 8 Mpps (p50 / p99.9 / max).
- **Not tried, cheaper variants:**
  - a flag set only by losers, so the holder re-checks only after a skipped doorbell;
  - skipping the extra ring when one was rung moments ago.

### 47. SN-indexed placement (`--sn-recovery`, R1) heals every silent loss and keeps the order; it costs 4.4-4.7 % where the cores limit, but past the rings' slot rate it collapses, since every lost SN still takes a slot (2026-11-21)

Campaigns:
- `docs/results/drop-recovery-smoke-2026-11-21/` (smoke);
- `docs/results/r1-throughput-2026-11-21/` (strict maxima and overload; `plot.png`, `plot-detail.png`,
  `plot-slots.png`).

Workbooks: `docs/results/drop-recovery-smoke-2026-11-21.xlsx` and `docs/results/r1-throughput-2026-11-21.xlsx`.
Design: `docs/drop-recovery-design.md`.

**The mechanism (R1 eager, app only, `src/snrec.hpp`).**
- esp_rr steers SN s to lane s mod N, and the SA starts at SN 0. A clean ring is therefore in SN order: lane i's k-th
  slot carries SN k·N + i.
- With `--sn-recovery on`, each lane posts a packet at its SN's position, (SN − base) >> log2 N, instead of the
  lane's next slot:
  - a gap before it becomes empty slots (`rte_pmd_mlx5_tx_skip`);
  - a late packet is freed;
  - the lane's position moves only by what the PMD accepted, so TX refusals heal too.
- Everything is lane-local, with no cross-core reads.
- The test injectors are `--test-rx-loss` (every K-th, random, bursts, one lane) and `--test-stall-us` (a lane stops
  polling, so its RX ring overruns in the NIC).

**Smoke** (one ring of 2 lanes, mu_sq and stride, 8 Mpps, 162 B, 24 runs + 1 rerun):
- **With R1:** 0 reorders and 0 stranded in every loss and stall run.
  - The slots skipped equal the losses exactly: 2,816 injected, or the NIC RX losses plus the TX refusals of a stall,
    for example 89,949 = 58,087 + 31,862.
- **Without R1:** the same losses reorder 42.8 % of the responses, and strand one packet per loss (finding 35).
- Clean runs are 0 either way.

**Throughput** (two rings × 2 lanes, `musq2x2` and `swsq2x2s` of finding 35, 162 B with the ESP header kept to the
app, 0 and 100 ns of work, the template verdict on steady windows):
- 108 strict runs and 112 overload-ladder runs (0.9-1.5 × each point's own maximum).

| | mu_sq R1 off | mu_sq R1 on | stride R1 off | stride R1 on |
|---|---:|---:|---:|---:|
| Max, 100 ns | 22.5 | 21.5 (**−4.4 %**) | 21.25 | 20.25 (**−4.7 %**) |
| Busy cyc/pkt, 100 ns | 425.6 | 445.4 | 450.7 | 472.9 |
| Max, 0 ns | 65.5 | 65.5 | 65.5 | 68.5 |
| Forwarded at 1.05 / 1.1-1.5 × max, 0 ns | 62 / 62-71 | **37 / 0.01-0.03** | 67 / 62-71 | **27 / 0.2-2** |
| Forwarded at 1.05 / 1.5 × max, 100 ns | 22.8 / 22.9 | 21.6 / 20.8 | 21.6 / 21.7 | 20.5 / 19.4 |
| Reordered under overload, 100 ns | 42.8 % | **0** | 42.8 % | **0** |
| Stranded under overload, 100 ns | 3.3-6.1 K | ≤ 20 | 7.8-7.9 K | ≤ 38 |

**Results.**
- **Where the cores limit (100 ns),** R1 costs about 20 busy cycles a packet, and the maximum falls by the same 4.4 /
  4.7 %.
  - Under overload, all 46 R1-on runs are in order, against 42.8 % reordered without R1. Stranding drops from
    thousands of packets to the tail case R1 cannot see: a lane whose last SNs are lost before traffic stops (R2's
    job).
  - Forwarding falls 5-11 % below R1 off as the overload grows, because each NIC RX drop becomes one empty slot that
    the lane writes.
- **Under R1, every SN takes a slot.** In every overload run, packets posted + empty slots equal the offered rate to
  within 0.1 %, as long as the rings can post that many slots. For example, at 100 ns and 1.5 ×: 20.78 + 11.48 =
  32.26 for 32.25 offered.
- **Where the rings limit (0 ns), that is a collapse.** A loss does not free ring capacity there; it costs an empty
  slot.
  - **At 1.05 ×,** mu_sq's rings carried 68.8 M slots/s, but 31.6 M of them were empty:
    - 21 M/s were dropped at RX, with the cores at 93 % and 242 instead of 118 cycles a packet;
    - 10.6 M/s were freed because the skip in front of them did not fit.
  - **From 1.1 × up,** the rings post 70.2-70.9 M empty slots/s, their limit, which is about the rate R1 off sends
    packets at. That is below the offered SN rate, so every lane stays a ring behind and frees every packet it
    receives. Stride, with its claim, manages 39-51 M/s.
  - **The failure path feeds itself.** Every packet does a completion pass and a refused retry, about 30 M/s. The
    cores reach 100 %, and their RX rings overrun into more gaps.
- **Near the rings' edge (65-68.5 Mpps at 0 ns),** single runs pass or fail on start-of-traffic losses.
  - R1 heals those losses: every R1-on pass is in order, and mu_sq passes 5 of 5 at 65.5 against 3 of 5 without R1.
  - The 0 ns maxima sit inside this noisy band. They measure no cost.
  - Stride R1 on's 68.5 passed its 3 strict runs, but both ladder runs at the same rate collapsed.
- **Counters.** Step 0 of the test fixed the smoke's gap counter: each gap slot is counted once, and the new event
  counter "SN skip short" counts refused skips. It still misses refused positions below a gap already counted (up
  to 1.7 %). "Slots skipped" is exact.

**Conclusion.**
- **The good.** R1 solves the misalignment of finding 35 for every silent loss the lane can see: injected, NIC RX
  overrun, TX refusal, and start-up loss. It does so without cross-core traffic, at about 20 cycles a packet.
- **The limit.** R1 is safe only while the rings have slack for the empty slots. With per-packet work (the cores
  limit) that holds, and R1 keeps order under 1.5 × overload. With the rings as the bottleneck, it needs an overload
  guard before it can be used past the rings' rate. Candidates:
  - a lane-local fallback to R1-off placement while skips come back short, with realignment once the ring has room
    or by R2;
  - a cheaper refused-skip path;
  - a cap on the skip run per call.
- **The tail case** (a loss just before traffic stops) still strands up to tens of packets, as expected without R2.

### 47b. The overload guard removes R1's collapse (59-69 Mpps where R1 alone forwards 0.02-41), at the price of the order once it trips; the idle pad leaves nothing stranded; neither costs anything where they are not needed (2026-11-21, evening)

Campaign `docs/results/r1-guard-2026-11-21/` (README, `plot.png`, `plot-detail.png`), workbook
`docs/results/r1-guard-2026-11-21.xlsx`. Design: `docs/drop-recovery-design.md`, section 9. Model test:
`test/model/run.sh`.

**What was added to R1 (application only, `src/snrec.hpp`).**
- **The overload guard, `--sn-guard-ms`.**
  - After a skip comes back short, the lane asks the PMD again only every 10 µs.
  - Once short skips have kept recurring for the guard time, the lane places packets at its fill count, as without
    recovery.
  - The test is the time, not a count: a lane that catches up after a loss also sees short skips, for as long as the
    ring needs to send its empty slots.
- **The idle pad (R2), `--sn-idle-pad-us`.** A lane that has been idle posts empty slots up to its group's frontier,
  read from its siblings' positions on that idle tick only. The lanes after the frontier lane stop one slot short.
- **A counter fix.** "SN gap slots" + "SN idle pad slots" now equal "Slots skipped" exactly.

**Test.** Finding 47's two cases and settings, fixed rates around its maxima, 2 runs each, 76 runs. Variants:
recovery off, R1, and R1 with `--sn-guard-ms 10 --sn-idle-pad-us 300`.

| Where the rings limit (0 ns), forwarded Mpps | mu_sq off | mu_sq R1 | mu_sq R1 + guard + pad | stride off | stride R1 | stride R1 + guard + pad |
|---|---:|---:|---:|---:|---:|---:|
| 1.0 × (65.5 offered) | | | 65.5, in order | | | 65.5, in order |
| 1.05 × | 62.8 | 39.5 | **66.0** | 67.0 | 41.1 | **67.5** |
| 1.2 × | 69.2 | 0.02 | **64.9** | 71.5 | 0.45 | **64.8** |
| 1.5 × | | | 59.1 | | | 64.7 |

**Results.**
- **The collapse is gone.** With the guard, both designs forward 59-69 Mpps at every overload up to 1.5 ×: 101-105 %
  of recovery off at 1.05 ×, and 91-94 % at 1.2 ×.
- **A trip costs the order.** All 4 lanes trip in every run from 1.05 × (16 of 16) and none below (8 of 8). After
  it, 14-19.5 % of the responses are reordered, as with recovery off, until the lanes are realigned.
- **The guard does not trip on the start of traffic.** At 65.5 Mpps all 4 runs stayed in order through 96-230 K empty
  slots and 500-1,060 short skips.
- **Where the cores limit (100 ns), nothing changes:** 0 trips and 0 reorders in 12 runs up to 1.5 × overload, and
  forwarding equal to R1 alone to within 0.03 Mpps. No skip comes back short there.
- **Nothing is stranded with the idle pad:** 0 packets in all 36 runs with the two options. R1 alone strands 1-44
  packets in 6 of its 8 overload runs at 100 ns and up to 98 at 0 ns; recovery off up to 65.
- **The unchanged paths did not move by more than about 1 %.** Finding 47's four maxima at 100 ns still pass, 2 of 2
  each. Below saturation, mu_sq with R1 costs 123.4 busy cycles a packet against 122.4 with the morning's binary.
- **The model test agrees on the mechanism:** of 40,000 ring slots in the last quarter of an overloaded run it sends
  39,992 with recovery off, 0 with R1 alone and 39,992 with the guard.

**Open.**
- **A tripped mu_sq ring forwards 6 % less than recovery off at 1.2 ×** (64.9 against 69.2 Mpps), with its cores at
  90 % and 17.4 % refused at TX against 11.9 %. Both lanes of each ring end at the same position, so no lane is left
  behind. Recovery off is itself not monotonic (62.8 at 1.05 ×). The cause is not established.
- **Stride after a trip is limited by its cores:** the SN is still read on every packet (130 against 116 busy
  cycles), so the cores are full from 1.2 ×.
- **Realignment after a trip** needs a quiet point common to the group's lanes: the elastic controller's `PAD_TO` +
  `SET_BASE`. Until then only a restart restores the order.

### 49. One core driving a ring alone: 2 and 4 lanes cost it the same, 26 Mpps lossless and 0.82 of a plain core; 8 lanes fail at 16 Mpps on NIC discards, probably the 524 K-mbuf pool (2026-11-21)

Campaign `docs/results/one-core-lanes-2026-11-21/` (README, `plot.png`, `plot-detail.png`), workbook
`docs/results/one-core-lanes-2026-11-21.xlsx`. Experiment E2 of the elastic plan: a ring keeps its L lanes, and 1 to
L cores serve them. (48 is kept for the lock stress.)

**Setup.** One DUT core, `--tx-lanes L` with L = 2, 4, 8: one RX queue, the core deals the packets to its L TX
queues in turn. One NIC-ESP SA, 162 B on the wire, 0 ns of work, -O3, 1 packet per WQE. Reference: one plain core
on plain UDP. Step-up by 2 Mpps, 2 runs a rate, 68 runs.

| | One plain core | 1 core, 2 lanes | 1 core, 4 lanes | 1 core, 8 lanes |
|---|---:|---:|---:|---:|
| Max, both runs pass (Mpps) | 32 | 26 | 26 | 14 |
| Forwarded when overloaded (Mpps) | 33.9 | 27.5-27.8 | 27.9 | 16 Mpps offered: NIC discards |
| Busy cycles a packet when full | 70 | 86 | 86 | core at 88 % |

- **4 lanes cost a core the same as 2:** the same maximum, and busy cycles a packet within 2 at every rate.
- **A core that drives a ring alone forwards 0.82 of a plain core,** 16 busy cycles a packet more. At 0 ns of work
  it fills about 60 % of the ring (42-46 Mpps, findings 25 and 39), so a second core reaches the ring's limit.
- **The order holds:** 0 reorders and nothing stranded in all 42 mu_sq runs.
- **8 lanes lose 0.6-0.8 M packets a run at 16 Mpps as NIC buffer discards,** starting in the fifth second and
  growing, with the core at 88 %. The pool is 524,287 mbufs there (131,071 for 4 lanes), sized from `--txd` per lane.
  Finding 33 saw a 262 K pool slow the NIC the same way. The pool and the 8 lanes are not separated yet.
- **Not measured:** the RX side of a multi-lane core. This binary gives it one RX queue.

### 50. The ESP SN reaches the mbuf through the NIC's metadata and R1 works behind the decap, at 34-46 cycles a packet; a hash bucket is re-pointed under traffic in 2-3 µs with no packet lost (2026-11-21)

Campaign `docs/results/elastic-e1-e5-2026-11-21/` (README, `plot.png`, `plot-detail.png`), workbook
`docs/results/elastic-e1-e5-2026-11-21.xlsx`. Experiments E5 and E1 of the elastic plan, on the `o3el` build variant
(a private copy of the pipelines SDK; the PMD is unchanged).

**E5: the SN behind the NIC decap** (`--sn-source meta`; the SDK copies all 32 SN bits into `pkt_meta`).
- **It arrives on every packet, in host byte order:** equal to the header's SN on all 56.3 M packets of every 8 Mpps
  run and all 415 M of every 59 Mpps run.
- **SN 0 arrives without the metadata flag** (the mlx5 PMD does not flag a zero value). The lane reads a missing
  flag as SN 0.
- **R1 works behind `--esp-decap nic`:** with 1 packet in 10,000 dropped before the lane, slots skipped = losses
  (5,632 of 5,632) in all 12 loss runs, nothing stranded.
- **The path costs 34 busy cycles a packet for mu_sq** at 58.95 Mpps, twice what R1 itself costs:

  | Busy cycles a packet | recovery off | R1, header | R1, metadata | decap, off | decap, R1 metadata |
  |---|---:|---:|---:|---:|---:|
  | mu_sq 2x2 | 107.7 | 124.0 | 158.1 | 111.9 | 158.0 |
  | stride 2x2 | 130.5 | 145.3 | 161.2 (cores full) | 134.4 | 161.2 (cores full) |

  The SDK's note expected about 10 cycles for the lost RX CQE compression. The rest is not separated: the metadata
  field's write and read in the mbuf, and the metadata TX routine the registration selects for the port.

**E1: re-pointing steering under traffic** (`--buckets 64`: the group hash's 64 entries each forward to a one-entry
BASIC pipe that points to the group; `--test-retarget` moves one flow's bucket to the other group and back).
- **41,316 updates in 16 runs at 10 Mpps, up to one every 2 ms: none failed, and none of 1.13 billion packets was
  lost at RX.** The traffic follows every move.
- **An in-place entry update takes 1.6-3.3 µs (p50), 9.2 µs at most.** It needs room in the pipe: on a pipe created
  for one entry every update failed with "Memory allocation failure"; created for 4 it works.
- **Re-pointing a pipe's miss forward instead takes 147-191 µs (p50), 309 µs at most.** It works too.
- The lanes are not realigned after a move in this test, so its order and stranding figures mean nothing.

**For the plan.**
- Steering changes are cheap and loss-free: the hold budget of a group change is the old ring's drain, not the NIC
  update.
- The metadata carrier is too expensive to make strict rings depend on it as it is. Next: the flow mark as the
  carrier (the mbuf's first cache line, no metadata field, 24 bits of SN), or decrypt without decap.

**Follow-up the same evening** (`docs/results/sn-mark-2026-11-21/`, workbook `docs/results/sn-mark-2026-11-21.xlsx`).
- **The flow mark cannot be tried:** DOCA Flow 3.3 refuses a pipe with a copy into `meta.mark` ("Operation not
  supported"); it has the mark only for connection tracking.
- **The whole cost is the NIC's copy of the SN into the packet metadata,** with nothing reading it: 156.8 → 209.8
  busy cycles a packet for mu_sq at 40 Mpps (stride 179.1 → 218.7), 123.3 → 157.7 at 58.95. Registering the mbuf
  field and reading it add nothing (−2 to +1 cycles).
- **So it is the completion side** (a per-packet value in every RX completion ends CQE compression), 3-5 times what
  the SDK's note expected. A cheaper hand-over to the application cannot help. What remains is to keep the SN in
  the packet (the NIC decrypts, the application strips ESP), or to pay 34 cycles on rings that need exact order
  behind the decap.

### 51. Lanes handed between cores on the NIC: 264 hand-overs under load with nothing lost or reordered, 1.2-2.2 µs each; the elastic loop costs at most 2.6 cycles a packet; one core serves a 4-lane group at 20 Mpps and two reach 40; 8 lanes are worse at every point at 0 ns of work (2026-11-22)

Campaign `docs/results/elastic-s1-2026-11-22/` (README, `plot.png`, `plot-detail.png`), workbook
`docs/results/elastic-s1-2026-11-22.xlsx`. Stage S1 of the elastic plan (`--elastic`, `--elastic-start`, `--reconf`):
a group keeps its L lanes, the cores that serve them change. mu_sq and stride sw-sq, NIC-ESP with one SA per ring,
162 B on the wire, 0 ns of work, -O3, 1 packet per WQE, 2 runs a point, 202 runs.

**Hand-overs** (1x4 at 12 Mpps, 2x2 at 20, 1x8 at 12; schedules up, down and up again; half with recovery on).
- **264 hand-overs in 32 runs, none failed:** 0 packets lost or refused in the whole run, 0 reorders, nothing stuck,
  no slot skipped.
- **A hand-over takes 1.2-2.2 µs** (p50 of a run), 5.5 µs at most.

**Static cost** (every lane on its own core, against `responder_loop`, busy cycles a packet).
- **−0.2 to +1.6 without recovery, +1.9 to +2.6 with it,** on mu_sq and stride at 2x2 (58.95 Mpps) and 1x4 (30).
  Two runs of a point differ by up to 2.0.
- mu_sq 1x8 is 17 cycles cheaper in the elastic loop (274 against 291): one pool of 131,071 mbufs against eight of
  65,535. Stride 1x8, the same pool in both loops, differs by 0.6.

**Fewer cores than lanes** (step-up by 4 Mpps to 40; "in order" = both runs pass, 0 reorders, nothing lost in the
whole run).

| Mpps | 4 lanes, 1 core | 4 lanes, 2 cores | 8 lanes, 1 core | 8 lanes, 2 cores | 8 lanes, 4 cores |
|---|---:|---:|---:|---:|---:|
| mu_sq, in order | 20 | 40 (the cap) | 16 | 36 | 36 |
| mu_sq, forwarded when overloaded | 24.0 | not reached | 17.6 | 32.2 | 32.8 |
| stride, in order | 16 | 36 | 16 | 32 | 36 |
| stride, forwarded when overloaded | 22.0 | 37.8 | 20.0 | 32.0 | 32.4 |

- **One core serves a 4-lane group:** 100 (mu_sq) and 109 (stride) busy cycles a packet when full, against 86 for
  the TX side alone (finding 49) and 70 for a plain core.
- **Two cores bring a 4-lane mu_sq ring to 40 Mpps** at 93 % busy; the ring's limit is 42-46. Cores 3 and 4 add
  little at 0 ns of work.
- **8 lanes cost one core more** (mu_sq 136 cycles a packet against 100, stride 120 against 109), **and the 8-lane
  ring stops between 36 and 40 Mpps on TX refusals,** on 2 cores and on 4. Overloaded it forwards 32-33.
- **A loss when traffic starts leaves the run out of order.** Four runs with a core at 99.9-100 % lost 981-4,143
  packets in the first second and nothing after it; 36-68 % of their packets then arrive out of order and 35-670
  stay stuck. The steady-window verdict passes them. This block ran without recovery.
- **Busy % is not a load signal for a core with several lanes:** 96-99 % at 12 Mpps, half its capacity. The mean RX
  burst is: 4.8, 11, 21 packets at 12, 16, 20 Mpps and 30-31.5 of 32 at the limit.

**The pool** (finding 49's open point). One core on 8 mu_sq lanes at 16 Mpps passes in order with the group's
131,071-mbuf pool and fails with `--pool-size 524287`: 1.5-3.1 % refused at TX, 31-34 % reordered, the same 149
cycles a packet. So the pool made that failure, not the 8 lanes. Finding 49's own run (`--tx-lanes 8`) failed on
NIC discards and was not rerun.

**For the plan.**
- S1 works on the NIC; S2 (buckets and group activation) can build on the hand-over.
- 4 lanes per group unless a packet needs heavy work: at 0 ns, 8 lanes are worse on one core, on two, and at the
  ring's limit. What 8 lanes buy with work (cores 5 to 8) is not measured.
- The controller (S4) needs the RX burst, not busy %, as its "cores are the limit" signal.
- A group that starts on few cores needs recovery on: a start-up loss otherwise costs the order for good.
- Group pools must stay small (`pool_size_for`), on mu_sq as on sw-sq.

### 52. A flow moves to a new group under load: the new ring is in SN order from its first slot in 24 of 24 moves, the fast gate loses nothing, and an align step brings the old ring from 25-75 % out of order to 0; a ring two SAs share is 21 % out of order, 70 % when overloaded (2026-11-23)

Campaign `docs/results/elastic-s2-2026-11-23/` (README, `plot.png`, `plot-detail.png`), workbook
`docs/results/elastic-s2-2026-11-23.xlsx`. Stage S2 of the elastic plan, on the `o3el` variant (hash buckets in the
pipelines SDK; the application does the rest): `--reconf` bucket moves and align steps, `--el-gate`,
`--elastic-start 4,off`. Two groups of 4 lanes, mu_sq and stride, two NIC-ESP SAs A and B at half the rate each,
162 B on the wire, 0 ns of work. Both SAs start on ring 0; at 5 s B's bucket moves to group 1, which was off; at
9 s ring 0 learns A again and aligns. 20 Mpps (below one ring's limit) and 50 Mpps (ring 0 overloaded while it
is shared); 44 runs, all OK.

**How it works.** A ring's lanes are in step when their offsets (position minus SN row) are equal. In fill-count
placement the offset follows the lane, so it says where the lane's next packet goes. To bring a ring into step
the main lcore collects the lanes' offsets and gives all the highest one; a lane below it posts the difference as
empty slots and places by SN again. A ring that nothing feeds yet is armed before the NIC update: each lane keeps
its first burst, reports the offset that burst needs, and waits for the common one.

| | 20 Mpps | 50 Mpps |
|---|---:|---:|
| New ring: lanes in step from the first slot | 4 of 4, 12 moves | 4 of 4, 12 moves |
| New lanes held, fast gate (µs) | 49-54 | 53-56 |
| Old ring drained after the NIC update (µs) | 40-102 | 523-540 |
| Lost around the move, fast gate | 0 | 0 |
| Out of order on the shared ring, each SA | 21 % | 70-72 % |
| B out of order on its new ring | 0 | 0 |
| A out of order alone on ring 0, before the align step | 0, 25, 50 or 75 % | 62-75 % |
| A out of order after the align step | 0 | 0 |
| Empty slots the align step cost | 0-3 | 2-120 |
| Forwarded before / after the move (Mpps) | 20.0 / 20.0 | 42.1-42.7 / 50.0 |

- **The NIC update takes 5-10 µs,** the align step 30-108 µs.
- **A ring that two SAs share by fill count is far out of order:** 21 % of each SA's packets arrive behind a later
  one, 70 % under overload. The plan called it best effort.
- **The moved SA is in order from its first full second on the new ring; the SA that stays is not, until the
  align step.** Its lanes are still slots apart, by up to three at 20 Mpps and by tens after an overload.
- **The realign-after-overload rule works:** ring 0 refuses 7-8 Mpps while shared at 50 Mpps, B moves away, and
  the align step puts ring 0 in SN order with at most 120 empty slots.
- **The strict gate needs the old ring's drain time:** an overloaded ring takes 523-540 µs. With the default
  300 µs hold and `--rxd 1024` the held lanes lost about 4,100 packets to RX overflow; with a 1000 µs hold and
  `--rxd 4096` none. But `--rxd 4096` costs the overloaded shared ring 14 % (36.4 Mpps against 42.5).
- **The plain path is unchanged:** 125.0 and 146.5 busy cycles a packet against finding 51's 124.8 and 146.6.
- The moved flow's order across the move itself cannot be read from these runs: B's reorders in the move's second
  (1-2 % and 4-8 %) are hidden under the shared ring's own. The follow-up below measures it.
- The model test found one bug before the NIC did: packets buffered across an alignment kept their old positions.

**Follow-up the same afternoon: a flow that is alone on its ring is moved** (block L, 40 runs, all OK; one SA at
10 and 30 Mpps, in order on ring 0, its bucket moved to group 1 at 4 s; `plot-move.png`).
- **Outside the move's second the flow is in order in all 40 runs.**
- **stride loses no order at the move, with the fast gate too** (0 in 20 runs).
- **mu_sq: 2-442 packets arrive late with a hold under about 130 µs, none from 300 µs on.** The likely cause is
  the old lanes' held doorbell (`--db-wqes 128`: a quiet lane's last slots wait 100-200 µs for the tick); not
  checked directly.
- **The strict gate never saw the old ring's drain:** an idle ring's last slots get no completion, so the gate
  waits its full hold (it did see it in blocks M and O, where a second SA kept the ring going).
- **A hold costs packets once it outlasts the RX rings** (`--rxd` / a lane's rate: 137 µs at 30 Mpps with
  `--rxd 1024`): 5,600 missed at 300 µs, 28,000 at 1000 µs.

**The gate fix, the same afternoon** (blocks L2 / O2 and L3 / O3, 40 runs each; `plot-move-fix.png`). A marked
lane rings a held doorbell at once and posts `--el-drain-pad` empty slots (128) behind its mark, the same number
on every lane, so that the NIC's next completion covers its last slots and the lanes stay in step.
- **No packet arrives late at a lone flow's move, with either gate, on either engine** (0 in 24 runs; mu_sq with
  the fast gate had 2-399).
- **The old ring reports its drain 30-55 µs after the NIC update** (24 of 24; never before), and the strict gate
  ends there: the new lanes are held 55-73 µs instead of 327 or 1,025, and nothing is lost while they are held.
- **Without the padding** (the control, doorbell only) the strict gate waits its 300 µs again and loses
  5,500-5,800 packets at 30 Mpps.
- **A first version, where each lane padded by itself until its own completion, was not kept:** the lanes ended
  at different offsets in 11 of 24 runs, and on stride one lane padded alone to its cap, since a software-shared
  SQ completes only what all its lanes have filled.
- **The two-SA move at 50 Mpps is unchanged.**
- **Five loss bursts looked like mu_sq's and are not** (finding 53: the host's machine-check poll): 3,700 to
  17,700 packets missed at RX within one second. Recovery turned them into empty slots.

**For the plan.**
- S3 and S4 can build on the move and the align step. The policy must align a ring after every move away from it,
  and a shared ring should be a short-lived state: it costs the order of every SA on it.
- Either gate now keeps a lone flow in order; strict costs 10-20 µs more hold and nothing else, so it can be the
  default. `--el-drain-pad` must be at least the ring's completion period.
- The loss bursts are finding 53; the poll should be off before the paper's benchmarks.

### 53. The loss bursts are the kernel's machine-check poll: every 327.68 s it stalls every core of the host for 0.2-0.45 ms, and a lane above about 2.3 Mpps misses packets (2026-11-23)

Investigation `docs/results/host-stall-2026-11-23/` (README, `harness/stallprobe.c`, `harness/comb.py`), workbook
`docs/results/host-stall-2026-11-23.xlsx`. No traffic was sent for it.

- **Not mu_sq.** The five bursts finding 52 lists, and two more hidden in an overloaded ring's seconds, sit on a
  grid of 327.68 s counted from the boot (21.02, 22.02, 23.02, 48.02, 49.02, 53.02, 55.02 periods). One of the
  seven hit a stride run.
- **Every grid point inside a run at 20 Mpps or more lost packets** (7 of 7, 3,700-26,000 in that second); the
  one at 8 Mpps lost none. All active lanes lose in the same second, 565-3,390 packets each.
- **A passive probe shows the stall:** at two grid points every probed core stopped at the same instant for
  212-454 µs, the `MCP` count of `/proc/interrupts` went up by one on every CPU, and no SMI was counted. In 400 s
  the isolated cores had no other gap above 100 µs.
- **Why that period:** `check_interval` is 300 s and the timer wheel (HZ = 1000) rounds it to 32.768 s steps. Both
  hosts have it; the requester shows it as "Batches capped" on all its lcores at once.
- **The TX refusals beside some bursts are recovery's catch-up:** thousands of empty slots at once overflow a
  lane's share of the ring for a moment.
- **For earlier results:** a run meets a grid point with probability (its seconds of traffic) / 327.68, 2-5 % for
  our runs, and then fails a rate it would pass. The "isolated failure, rerun once" rule has been absorbing it.
  `comb.py` checks any campaign's losses against the grid, given the boot time.
- **Fixed the same evening:** `check_interval` 0 on both hosts (the setup script and the preflight now have it).
  With the poll off, probes across two former grid points on each host show no gap above 56 µs on the lane and
  requester cores, and the `MCP` count stays still. danger50, probed once with the poll on, stalled 499-600 µs.

### 54. Ordinary TX queues beside a shared ring on one port: they work with sw-sq and with mu_sq, cost the ordinary side nothing, and cost a mu_sq ring what a second ring costs it; a doorbell record per completion queue changes nothing for RSS (2026-11-23)

Experiment E4 of the elastic plan, the first slice of stage S3 (the RSS fallback): a core must be able to have an
ordinary TX queue next to the lanes of its group. Built for it: PMD devarg `sq_grp_txqs=K` in the private copy
(`MUSQ_BUILD=o3el`; the groups take the first K TX queues, the rest are SQs of their own) and the app's
`--plain-lcores N`. The same PMD change gives every TX completion queue outside a mu_sq group its own doorbell
record; until now they all used the first record of the area, TX queue 0's SQ record with them, so every core that
consumed TX completions wrote one cache line. Data, method and deviations:
[results/elastic-e4-2026-11-23](results/elastic-e4-2026-11-23/README.md); workbook
[elastic-e4-2026-11-23.xlsx](results/elastic-e4-2026-11-23.xlsx). 111 runs, `--doca-mode none` with one NIC-ESP
flow steered to each queue, 128 B, 0 ns of work, 1 packet per WQE in the groups.

| | Alone | Beside 2 ordinary SQs at 10 Mpps each |
|---|---|---|
| sw-sq group of 2 lanes (stride): max loss-free | 36.5 Mpps | 36.5 Mpps |
| mu_sq group of 2 lanes: max loss-free | 43.5 Mpps | 37.0 Mpps |
| mu_sq group, overloaded: forwards | 45.96 at 46 offered | 40.42 at 42, 40.66 at 44 offered |

| Ordinary SQ's core, busy cycles a packet at 16 / 20 / 24 / 26 Mpps | |
|---|---|
| on a port of ordinary SQs | 73.1 / 66.8 / 64.7 / 64.0 |
| beside a sw-sq group | 72.8 / 67.0 / 65.3 / 64.8 |
| beside a mu_sq group | 72.6 / 66.4 / 64.8 / 64.4 |

| Plain RSS (1 WQE per packet), strict search | Old PMD: one shared CQ record | New PMD: a record per queue |
|---|---|---|
| 2 cores: max, busy cycles a packet | 62.5 Mpps, 73.0 | 62.5 Mpps, 72.5 |
| 4 cores: max, busy cycles a packet | 92.0 Mpps, 84.6 | 91.5 Mpps, 84.8 |

- **The mixed port works on both engines.** 38 starts with one group and two ordinary SQs (20 of them mu_sq, the
  firmware question): every queue forwards, no firmware error, no ESP SN reorder in any run. The ordinary SQs get
  the SQNs right after the group's.
- **The ordinary side pays nothing:** its cores cost the same within 0.8 cycles a packet, and all 24 runs pass up
  to 26 Mpps a queue (the generator's limit per source; the core is 70 % busy there with multi-packet WQEs).
- **A mu_sq ring pays what finding 26 measured for a second ring.** Beside 20 Mpps on ordinary SQs it tops out at
  40.4-40.7 Mpps (finding 26: 40.73 beside a second ring at 20 Mpps; 45.59 alone), and its loss-free maximum
  falls from 43.5 to 37.0. So what the SQs of a port share is not particular to mu_sq rings: ordinary SQs take
  the same share. This is close to a test finding 26 left open (plain SQs in the second ring's role).
- **The sw-sq group's maximum does not move** because its cores limit it at 36.5 Mpps (the second lane's core at
  95 %). Its ring is affected too: beside the ordinary SQs it refuses 0.24 % at 40 Mpps offered, alone nothing.
- **The doorbell records explain nothing.** Maximum and cycles a packet are the same on both layouts (half a Mpps
  at 92 is one step of the search; single runs pass and fail around the maximum on either PMD). The grouped
  layouts are unchanged too: `swsq2x2s` 134.3 against 135.0 and `musq2x2` 112.3 against 112.8 busy cycles a
  packet at 58.95 Mpps. Earlier RSS and sw-sq numbers stand; the new layout is the stock driver's and is kept.
- **For S3:** the layout the RSS fallback needs is there. A group that falls back to RSS loads the port like any
  other traffic, so the rings of the groups that stay lose what finding 26 gives for that much traffic.
- One smoke run, the first after the rebuilds, lost 235,301 packets at RX in its first second and none after (the
  unchanged old-PMD RSS form at 16 Mpps); rerun once, nothing lost. Not explained.

### 55. The NIC can decrypt ESP and leave the layer on, and a lane can strip it and place by the SN it kept; the strip costs 43-45 cycles a packet, no less than the metadata path, and near the lanes' limit more than they have (2026-11-23)

Experiment E6, for stage S3: the RSS fallback needs the NIC to decrypt, and a ring behind the NIC's own decap has
lost the SN and the SPI with the ESP header. "Option C" of the design note: the NIC only decrypts (pipelines SDK of
the private copy, `DOCA_PIPELINES_ESP_DECAP=keep`) and the lane keeps the SPI and SN in the mbuf, strips the ESP
header, IV, trailer and ICV itself (`--esp-decap app`, `src/esp_strip.hpp`, the elastic loop) and places by what it
kept. Data, method and deviations: [results/elastic-e6-2026-11-23](results/elastic-e6-2026-11-23/README.md);
workbook [elastic-e6-2026-11-23.xlsx](results/elastic-e6-2026-11-23.xlsx). 48 runs, `esp_rr`, two NIC-ESP SAs,
162 B on the wire, 0 ns of work, every variant with `--elastic --sn-recovery on`.

| Busy cycles a packet of the lanes | No decryption | NIC decrypts, nobody strips | NIC decrypts, the lane strips | NIC decrypts and strips, SN in the metadata |
|---|---|---|---|---|
| mu_sq 2 x 2, 40 Mpps | 160.5 | 162.8 | 203.8 (+43.3) | 214.8 (+54.3) |
| mu_sq 2 x 2, 58.95 Mpps | 125.1 | 126.9 | cores full: forwards 52.5 Mpps | 158.6 (+33.5) |
| sw-sq 2 x 2, 40 Mpps | 180.8 | 182.7 | 225.6 (+44.8) | 225.2 (+44.4) |
| sw-sq 2 x 2, 58.95 Mpps | 146.4 | 146.9 | cores full: forwards 41.8 Mpps | 161.5 (+15.2) |

- **DOCA Flow accepts the decrypt without the decap, but the forward to the RX queue must name its hash type.** With
  `DOCA_FLOW_RSS_AUTO` in the steering entries every packet was decrypted, counted in the entries and then dropped
  as a steering miss (the port's `rx_steer_missed_packets` = the run's 56.3 M packets, the app received none). With
  `DOCA_FLOW_RSS_IPV4`, as DOCA's `ipsec_security_gw` sample forwards such packets, all arrive. The automatic type
  does deliver an ESP packet that was not decrypted and one whose ESP the NIC stripped.
- **The strip is right:** every packet stripped (none failed in 3.9 G), and the requester, which matches a response
  by the request header in its payload, matched 100.000 % of what it sent wherever the DUT marked responses.
- **The NIC decrypting costs the lane nothing** (+0.6 to +2.3 cycles, inside the spread of the runs).
- **The strip costs 43-45 cycles a packet at 40 Mpps,** as much as the metadata path there. Its cost does not fall
  with the load as the metadata path's does: at 58.95 Mpps the lanes are full at 52.5 (mu_sq) and 41.8 Mpps
  (sw-sq), while the metadata path carries everything at 98-99 % busy. Not split: the strip reads the pad length
  and the next header in the packet's third cache line, which nothing else on the lane's path touches.
- **What the strip gives that the metadata cannot:** the SPI. Stage S2's steps work behind the NIC's decryption:
  a bucket moved to a new ring under the strict gate with all 4 lanes in step, the ring it left drained 31-41 µs
  after the update and was aligned, nothing lost or refused, every request matched (4 of 4 runs, as the 4 runs
  without decryption beside them).
- **For S3:** neither carrier is cheap. Not built: the NIC copies the SN and an SA id into a header field the app
  does not need (the destination MAC) before its own decap, which would keep both in the packet's first cache
  line and the completions compressible.

### 56. The ESP SN and 16 SPI bits travel in the destination MAC address behind the NIC's decap, for about 9 cycles a packet; stage S2's steps work behind it (2026-11-23)

Experiment E7, the third carrier for a ring behind the NIC's decryption (after the metadata, finding 50, the flow
mark, refused, and the lane's own strip, finding 55). The NIC's root pipe copies `tunnel.esp.sn` into
`outer.eth.dst_mac` bits 31..0 and the low 16 bits of `tunnel.esp.spi` into bits 47..32 (pipelines SDK of the
private copy, `DOCA_PIPELINES_SN_MAC`), then decrypts and strips ESP as before; the lane reads the six bytes, keeps
the two values in the mbuf, writes the port's own address back and places by them (`--sn-source mac`,
`src/sn_mac.hpp`, the elastic loop). Data, method and deviations:
[results/elastic-e7-2026-11-23](results/elastic-e7-2026-11-23/README.md); workbook
[elastic-e7-2026-11-23.xlsx](results/elastic-e7-2026-11-23.xlsx). 34 runs, `esp_rr`, two NIC-ESP SAs, 162 B on the
wire, 0 ns of work, every variant with `--elastic --sn-recovery on`.

| Busy cycles a packet of the lanes | No decryption | NIC decap, SN + SPI in the MAC | NIC decap, SN in the metadata | NIC decrypts, the lane strips (finding 55) |
|---|---|---|---|---|
| mu_sq 2 x 2, 40 Mpps | 159.3 | 168.5 (+9.1) | 214.5 (+55.2) | 203.8 |
| mu_sq 2 x 2, 58.95 Mpps | 125.5 | 137.3 and 152.4 (+11.8, +26.9) | 158.6 (+33.1) | cores full at 52.5 Mpps |
| sw-sq 2 x 2, 40 Mpps | 181.7 | 190.4 (+8.8) | 224.6 (+42.9) | 225.6 |
| sw-sq 2 x 2, 58.95 Mpps | 147.0 | 155.4 (+8.4) | 161.4 (+14.4, cores 99 % busy) | cores full at 41.8 Mpps |

- **DOCA Flow accepts a MAC address as the destination of a copy.** With the ESP header still on the packet the
  lanes compared the address with it: the SN in bytes 2-5 (big-endian) and the SPI bits in bytes 0-1 were right in
  all 112.7 M packets, without decryption and through the decrypt chain. Bit offset 0 of a MAC field is its last
  byte.
- **The carrier costs 8.4 to 9.1 cycles a packet** in three of the four points, a fifth of the metadata's or the
  strip's cost at 40 Mpps. All 24 runs pass with the lanes in step and no late or foreign packet, also at 58.95
  Mpps, where the lane's strip overloaded the cores.
- **One point is not settled:** mu_sq at 58.95 Mpps gave 137.3 cycles in one run (flat, 84.5 % busy) and 152.4 in
  the other (148 to 157 over its seconds, 91 to 96 % busy), nothing lost in either. The runs without decryption and
  with the metadata were flat there in all four runs of the evening each.
- **Stage S2's steps work behind the NIC's decap** (4 of 4 runs): the bucket moved with all 4 lanes of the new
  ring in step (held 57 to 84 µs), the ring it left drained 31 to 46 µs after the update and was aligned, nothing
  lost or refused, no request lost. The lanes tell the SAs apart by the 16 SPI bits; the metadata path has none.
- **Limits:** two SAs on a port must differ in the low 16 bits of their SPI; the application sees the port's own
  address as the destination MAC; where the 9 cycles go was not measured (the decapped packet is also 34 B
  shorter, in and out).
- **For S3:** this is the carrier for the rings behind the NIC's decryption, which the RSS mode needs.
- Found on the way, open: the diagnostic counter "SN gap slots" can end one above the slots a lane skipped (the old
  header path too; model test, a reported case). Placement, order and "Slots skipped" are right.

### 57. A group turns from its shared ring to RSS and back under traffic, in both engines: 5 to 7 µs in the NIC, nothing lost up to 25 Mpps a group, order kept with the strict gate; provisioning costs the rings 2 cycles a packet (2026-11-23)

Stage S3 of the elastic plan, the RSS fallback. Every worker lcore gets one more RX queue and an ordinary TX queue
behind the groups' queues (`--el-rss`; PMD `sq_grp_txqs`, finding 54), and the NIC a gate per group in front of its
round robin, with an RSS pipe over the group's own queues behind the gate's other target (pipelines SDK of the
private copy, `DOCA_PIPELINES_RSS_QUEUES`). `--reconf <t>:rss=<g>` and `<t>:ring=<g>` turn a group over and back
(`el_ctl_to_rss`, `el_ctl_to_ring` in `src/elastic_ctl.hpp`, from stage S1's hand-over and stage S2's MARK, ARM and
SET_OFF). The NIC strips ESP in both modes and the rings read the SN from the destination MAC (finding 56); the
requester checks every flow's order from the request ids of the responses (new, `flow_order`). Data, method and
deviations: [results/elastic-s3-2026-11-23](results/elastic-s3-2026-11-23/README.md); workbook
[elastic-s3-2026-11-23.xlsx](results/elastic-s3-2026-11-23.xlsx). 44 runs and 5 smoke forms, `esp_rr`, two NIC-ESP
SAs (one per group), 162 B on the wire, two rings of 4 lanes on 8 cores.

| | mu_sq 2 x 4 | sw-sq 2 x 4 (stride) |
|---|---|---|
| Provisioning alone, 40 Mpps: busy cycles a packet | 261.3 > 263.2 (+1.9) | 291.3 > 293.5 (+2.3) |
| Switch runs (20 and 50 Mpps) complete, nothing lost or refused, rings in step at the end | 8 of 8 | 8 of 8 |
| NIC update of the gate: to RSS / to the ring (µs) | 5.8-7.2 / 4.1-4.7 | 5.9-7.2 / 4.2-5.1 |
| To RSS: the ring's drain reported after the update (µs) | 41-66 | 29-34 |
| To the ring: lanes in step from the first packet; held (µs) | 4 of 4, 8 runs; 43-55 | 4 of 4, 8 runs; 49-56 |
| Flow reorders at ring > RSS: strict gate / fast gate at 20 Mpps | 0, 0 / 172, 442 | 0, 0 / 107, 65 |
| Flow reorders at RSS > ring, either gate | 0 in 8 runs | 0 in 8 runs |
| RSS mode entered at 70 Mpps, strict gate: lost at the switch / in the 5 s after | 134, 139 / 0 | 717, 447 / 0 |

- **Both switches work, in both engines.** In 16 of 16 switch runs the ring's lanes rested after their reported
  drain, all 4 lanes were in step from the first packet after the way back, the own queues were released, and no
  packet was lost or refused at the DUT.
- **The strict gate keeps every flow's order across the switch to RSS; the fast gate does not** (65 to 442
  reorders in that second, a flow stepping back 3 to 13 requests). The way back had no reorder with either gate:
  the lanes hold their first packets 43 to 56 µs for their alignment, and the own queues were empty by then.
- **Limit of the order check:** at 50 Mpps the requester's two receiving lcores took 40 % of the responses (about
  10.5 Mpps each; with two source addresses all responses return to two lcores). So "0 reorders with the strict
  gate" is complete at 20 Mpps and a sample at 50. The harness criterion "requester matched at least 99.9 %" failed
  in all 24 runs at 40 Mpps and above for this reason; every packet the DUT sent reached the requester's port.
- **Entering RSS mode with the strict gate lost packets at 35 Mpps a group:** the own queues waited 114 to 132 µs
  for the ring's drain there, and an own RX queue of 1024 descriptors fills in 117 µs at 8.75 Mpps. Up to 25 Mpps
  a group (32 to 68 µs) nothing was lost. The link between the two is an inference from the times.
- **RSS mode itself:** about 70 Mpps over the 8 cores without loss once entered; the 16 five-tuples of a group
  went to its 4 cores in equal quarters. Its maximum was not searched. At 6.25 Mpps a core a core was 75.6 % busy
  in RSS mode and 54.7 % on a mu_sq lane (63 to 65 % on a sw-sq lane), with fewer packets a burst; not examined.
- **Provisioning is nearly free:** under 1 % with the gates in the NIC and 8 more queue pairs idle.
- **Finding 56's open point is settled:** mu_sq 2 x 2 at 58.95 Mpps, four runs each: 126.7 cycles a packet without
  decryption (126.4 to 127.1), 137.1 with the SN in the MAC (136.8 to 137.6), so +10.4. The 152.4 did not return.
- **Open:** the order check at 50 Mpps with every response taken (a requester receive side for two SAs); deeper
  own RX queues or a shorter wait for the strict gate above about 30 Mpps a group; RSS mode's maximum, which stage
  S4's policy needs; RSS over fewer of a group's cores (`RSS_g,c`).

### 58. Under traffic that changes while it runs, a core joins a loaded group in 4-12 µs at no cost, a joining flow migrates to another ring without loss, and an overloaded flow falls back to RSS (44 > 55 Mpps); the gate decides whether the switch costs ~16,000 packets lost or ~15,000 reordered (2026-11-24)

The elastic layout's steps (stages S1-S3) under a requester rate schedule, with the DUT's steps scripted at fixed
times (`--reconf`; no policy yet):
- the requester's `--rps-steps` lets flows start, grow and join;
- `--rx-steer rss` spreads each flow's responses over its lcores, so every response is matched;
- the requester's RTT is counted per second.

A flow is one SA carrying 256 connections (ports); the NIC strips ESP and the rings read the SN from the MAC.
Data, method and deviations: [results/elastic-dyn-2026-11-24](results/elastic-dyn-2026-11-24/README.md); workbook
[elastic-dyn-2026-11-24.xlsx](results/elastic-dyn-2026-11-24.xlsx). 20 runs and 4 smoke forms, 2 groups of 4 lanes
on 8 cores, 162 B on the wire.

| | mu_sq 2 x 4 | sw-sq 2 x 4 (stride) |
|---|---|---|
| Runs meeting their criteria | 10 of 10 | 6 of 10 (core joins: sw-sq cores carry less than the planned rates) |
| Hand-over, 1 > 2 / 2 > 4 cores (µs); 1 > 2 under overload | 7.5-11.8 / 4.1-4.3; 13.6-16.0 | 7.9-10.7 / 5.8-6.6; 16.8-17.6 |
| One core on 4 lanes: carried without loss / when overloaded at 28 Mpps | 16 / 13.2 Mpps | 14.2 / 11.9 |
| Two cores on 4 lanes | 30 Mpps without loss | 25.5 at 30 offered |
| Flow B joins ring 0 (36 Mpps), moves to ring 1, then 60 Mpps | nothing lost; new ring 4 of 4 in step; old ring drained 41-55 µs | the same; 38 µs |
| One flow at 55 Mpps on its ring / in RSS mode | 43.3-44.4 forwarded, RTT p99 < 512 µs / 55, < 32 µs | 43.5-44.3 / 55 |
| Switch to RSS, fast gate: lost / reordered | 0 / 15,370 and 15,541 (10 back at most) | 0 / 15,399 and 15,207 |
| Switch to RSS, strict gate: lost / reordered | 15,900 and 16,780 / 0 | 16,662 and 16,354 / 0 |
| Back to the ring at 30 Mpps | nothing lost or reordered, 4 of 4 in step | the same |

- **Adding a core to a loaded ring is free.** At 16 and 30 Mpps (mu_sq):
  - the lanes moved to the new cores in 4-12 µs;
  - no packet was lost or reordered;
  - the RTT p99 stayed below 64 µs.
- **Adding a core to an overloaded ring ends the loss within the second.** One core at 28 Mpps forwarded 13.2
  Mpps, less than the 16 it carries when just full. The ring kept every connection in order through the overload:
  the lanes skipped 46 M slots for the packets lost at RX (R1, finding 47b), and the guard did not trip.
- **sw-sq needs more cores than mu_sq for the same load.** One sw-sq core on 4 lanes carried 14.2 Mpps and two
  carried 25.5, against mu_sq's ≥ 16 and ≥ 30 (finding 32's +24-26 cycles a packet). Its joins behaved the same.
- **A flow that joins a busy ring and is then moved away costs nothing.** No packet was lost when:
  - B joined A's ring 0 (36 Mpps);
  - group 1 came on (2.5-2.7 µs);
  - B's bucket moved to it, the new ring in step from its first packet;
  - ring 0 relearnt A;
  - both rings carried 30 + 30 Mpps.

  No connection saw a reorder while the ring was shared, but this check cannot see SN-level reordering (below).
- **The RSS fallback lifted a single SA beyond its ring:**
  - from 43-44 to 55 Mpps on the same 4 cores (94 % busy);
  - with RTT p99 from < 512 to < 32 µs;
  - and back to the ring without loss or reorder.
- **Leaving an overloaded ring, the two gates trade loss against order.**
  - The ring's backlog takes 356-456 µs to drain.
  - The fast gate takes the cores' own queues at once: nothing lost, about 15,400 packets reordered, by up to 10
    requests of a connection.
  - The strict gate waits for the drain: nothing reordered, about 16,300 lost, as the own RX queues (1024
    descriptors, 74 µs at 13.75 Mpps a core) overflow.
  - For this escape the fast gate is the better default; finding 57's strict gate fits a ring that is not
    overloaded.
- **Limit of the order check:** it counts reorders within connections (256 a flow, their packets 37-57 µs apart),
  which is what TCP sees, but it misses moves of a few slots. S2's 21-70 % of a shared ring's packets out of SN
  order cannot be seen this way behind the NIC's decap.
- **Analysis caveats:** two analysis bugs (the DUT clock's alignment, the CSV's final row) were found and fixed after
  the runs. All runs were re-analysed from the raw files, so the measured columns are unchanged; README,
  deviation 1.
- **Open:** the policy that takes these steps itself (S4, with these timelines as its test bench); RSS mode's
  maximum on one group; an SN-level order check behind the decap; a strict-gate hold capped below the own RX
  queue's fill time.

### 59. The policy takes the steps itself (stage S4): within 0.1-0.3 s of a change, 20-30 times less loss than steps scripted seconds late, no step when nothing is wrong; it cannot anticipate, and the NIC's bucket counters need averaging (2026-11-24)

`--el-policy` (`src/elastic_policy.hpp`) takes the steps that finding 58 scripted, every 100 ms, from what each group
did. Data, method and deviations: [results/elastic-policy-2026-11-24](results/elastic-policy-2026-11-24/README.md);
workbook [elastic-policy-2026-11-24.xlsx](results/elastic-policy-2026-11-24.xlsx). Finding 58's traffic and layouts,
`--el-gate fast`; 20 runs and three smokes.

The signals it uses:
- packets per RX burst (≥ 16), full bursts (≥ 25 %), and the port's RX loss charged to the groups whose bursts
  came full, for the cores;
- TX refusals, for the ring;
- the NIC's bucket counters, for which flows a ring carries;
- a 256-bin sample of the lanes' flows, for the RSS estimate.

| Lost + refused over the run (two runs) | mu_sq 2 x 4: policy / scripted | sw-sq 2 x 4: policy / scripted |
|---|---|---|
| a core joins a loaded group (pcj) | 0, 0 / 0, 0 | 0.44, 0.50 M / 13.1, 13.2 M |
| a core joins an overloaded group (pcjl) | 0.39, 1.37 M / 46.0, 46.0 M | 1.15, 1.63 M / 51.5, 49.7 M |
| two flows outgrow a ring, one moves (pmig) | 2.3, 3.1 M / 0, 0 | 3.4, 1.0 M / 0, 0 |
| one flow outgrows its ring, RSS (prss) | 1.38, 1.22 M / 25.2, 24.3 M | 1.02, 0.78 M / 25.3, 23.4 M |

- **The decisions come within 0.1-0.3 s of a change**, and only those each scenario needs. The two calm runs per
  engine made none, no switch to RSS was undone, and 19 of 20 runs met their expectations.
  - Cores: the next count 0.0-0.1 s after a step on loss. On mu_sq, ahead of loss: 0.2-0.3 s after the step, when
    one core ran 26 packets a burst at 16 Mpps, and nothing was lost.
  - The move: at 11.1 s with the flow's measured share (50 %).
  - RSS: at 3.0-3.1 s, kept at the check 1 s later, RTT p99 from < 512 to < 32 µs.
- **It loses 20-30 times less than steps scripted seconds after the overload,** but more than a script that moves
  a flow before its ring fills (pmig: 1.0-3.4 M, all at the step). It cannot anticipate.
- **The NIC's bucket counters are refreshed every 0.5 s or so, not all at once** (mlx5 `svc_cycle_time`). Read per
  100-ms window they show nothing most of the time: the first smoke took a two-flow ring for one flow and switched
  it to RSS. Over a fixed 1.5-s window they skew the shares: 33 % for one of two equal flows. The policy now takes
  each bucket's rate between its own counter changes over 3 s, uses only the shares, and takes its rates from the
  window's own counters.
- **Full RX bursts alone are no load signal:** one SA sent by 4 requester lcores arrives in clumps, filling 7.6 %
  of the bursts at 12.6 packets a burst. That held up a relearn in the second smoke; packets per burst separate
  the cases (23-31 near the limit, ≤ 13 well within it).
- **The one failure, sw-sq pmig run 1, fixed:**
  - What happened: the move was decided in the first window of the rate step and sized for the 37.8 Mpps seen so
    far: 2 cores, grown to 4 a second later. While that group was short, the loss charged to ring 0 kept it from
    relearning before the traffic ended.
  - The two refinements:
    1. a move decided on its first hot window, or while the load rises more than 10 %, takes all the new group's
       cores (waiting a window instead cost 0.1 s more overload in the model);
    2. the port's loss is charged only to groups whose bursts show saturation.
  - Block R reran the same 20 runs with them: **20 of 20** met their expectations. Both sw-sq pmig runs moved on a
    partial window with all 4 cores, and relearnt 1.2 s later. Every other decision was unchanged, and the losses
    were within block D's run-to-run spread.
- **Open:** anticipation; a shrink policy; the policy's undo and back-off on hardware (model only).

### 60. At 5 runs a scenario on the paper's build, every run-time step of the elastic layout works in every mu_sq run (65 of 65), including cores leaving under load, a flow moving back into a fed ring and a move into a loaded ring, none of which loses or reorders a packet; findings 58 and 59 repeat (2026-11-25)

M12 of [action-items.md](action-items.md): the scenarios of findings 58 (scripted) and 59 (the policy) again, 5 runs
each on both engines, plus three directions never run under changing traffic. Data, method and deviations:
[results/elastic-m12-2026-11-25](results/elastic-m12-2026-11-25/README.md); workbook
[elastic-m12-2026-11-25.xlsx](results/elastic-m12-2026-11-25.xlsx). Build `MUSQ_BUILD=o3el`, identical to prom-dpdk
`elastic-layout` da25c743db and musq-testapp a4115cf (not yet tagged by B9). 130 runs, a 7-run smoke and 3 reruns.

| | mu_sq 2 x 4 | sw-sq 2 x 4 (stride) |
|---|---|---|
| Runs that met their criteria | 65 of 65 | 57 of 65 (cj 0 of 5 by capacity; 3 isolated misses, each met on its rerun) |
| cl: 4 > 2 cores at 20 Mpps, 2 > 1 at 10 (µs) | 4.2 / 4.0; 0 lost, 0 reordered | 5.2 / 3.7; the same |
| back: B returns into the ring A feeds; group 1 off (µs) | NIC 4.4, old ring drained 56; off 2.0; 0 lost, 0 reordered | 5.0, 29; 2.0; the same |
| mload: B moves into ring 0 at 26 Mpps of A (µs) | NIC 6.4, old ring drained 43; 0 lost, 0 reordered | 6.6, 30; the same |
| To RSS, the switch's own cost: fast / strict gate | 0 lost, 14,858-15,708 reordered / 15,878-16,858 lost, 0 reordered | 0 / 14,854-15,650; 16,005-16,839 / 0 |
| The policy: the expected decisions, none when calm | 25 of 25 runs | 25 of 25 runs |

Times are medians of the 5 runs.

- **Shrinking works as growing does.** Cores left a loaded group (4 > 2 at 20 Mpps, 2 > 1 at 10 Mpps) in 3.3-6.4
  µs, with no packet lost and no connection reordered, in 10 of 10 runs.
- **A flow can return, and the group it leaves can go off.**
  - The flow moved to a new ring and moved back into the ring another SA still fed.
  - The emptied group then went off in about 2 µs.
  - The ring it left drained in 27-59 µs, and nothing was lost or reordered (10 of 10).
  - The same holds for a move into a ring loaded to 36 Mpps (10 of 10). The order check is per connection: it
    cannot see SN-level reordering within a ring two SAs share (finding 58's caveat; M8).
- **Findings 58 and 59 repeat at 5 runs.**
  - Every step time lies within or next to their ranges.
  - The gates trade the same ~15,000 reorders (fast) against ~16,000 losses (strict).
  - The policy made exactly the decisions each scenario needs in all 50 runs: core steps 0.18 s after a rate step
    ahead of loss on mu_sq, the move at 11.0-11.1 s, RSS at 3.0-3.1 s, nothing in the calm runs.
  - It loses 16-84 times less than late scripted steps.
- **sw-sq's misses are its capacity and its start.**
  - One sw-sq core cannot carry cj's 16 Mpps (finding 58).
  - Two lost 23 packets at 28 Mpps in one cjl run; finding 58 lost 1,811 and 3,748 there.
  - Two runs lost 28 and 2,443 packets in their first second at 30 Mpps, before any step: the start-up loss of M2.
- **Open:** the start-up loss (M2); SN-level order in a shared ring behind the decap (M8); a shrink policy (X4).

### 61. All designs compared on 8 cores: below its maximum none reorders a connection; under overload only the rings do, once their TX side refuses; two heavy flows give mu_sq 1.3-3.9 times RSS's rate with work, many connections give RSS as much or more; on the MAWI trace both rings keep order only by dropping 11-25 % of the packets as late (2026-11-25)

**Read with finding 66 (added 2026-11-30).** Where mu_sq and sw-sq are equal below, the rings' TX or the work limits;
sw-sq's send pass costs 400-770 cycles more than a mu_sq lane's, 5-11 % of the throughput where the cores limit.

The designs are mu_sq 2x4, sw-sq 2x4 (stride), the distributor 1+7 and 1+8, RSS 8, and RSS 8 on the inner flows
behind the NIC's decryption. They ran on three traffic mixes (H: 2 heavy flows; T: 2 SAs x 256 connections; R: the
MAWI trace over 2 SAs). Works: none, NAT, LB, bimodal 0/10 µs, exponential 1 µs, 1 µs fixed. Each (mix, work) is
a step-up ladder with overload points. Data, method and deviations:
[results/order-cmp-2026-11-25](results/order-cmp-2026-11-25/README.md); workbook
[order-cmp-2026-11-25.xlsx](results/order-cmp-2026-11-25.xlsx). Build `MUSQ_BUILD=o3el` at 1 packet a WQE for
everyone (a4115cf, prom-dpdk `elastic-layout` da25c743db), with mu_sq in the configuration of record (recovery,
guard, idle pad, MAC carrier). 1,690 runs in 6.6 h, 3 firmware resets.

Maximum Mpps under the steady rule (≥ = generator-bound):

| | mu_sq 2x4 | sw-sq 2x4 | dist 1+7 / 1+8 | RSS 8 | RSS 8 inner |
|---|---|---|---|---|---|
| H: none / NAT / LB | 68 / 68 / 68 | 72 / 68 / 68 | 28-29 / 29-30 | 64 / 35 / 52 (2 cores) | |
| H: bimodal / exp / 1 µs | 12 / 7.5 / 7.25 | 12.5 / 7.5 / 7.25 | 10, 7.25, 7.25 / 10, 8, 8.25 | 3.38 / 1.95 / 1.85 | |
| T: none / NAT / LB | 68 / 72 / 72 | 68 / 72 / 68 | 28-29 / 29 | ≥ 64-68 | ≥ 72-80 |
| T: bimodal / exp / 1 µs | 12 / 7.5 / 7.25 | 12 / 7.5 / 7.25 | 10, 7.25, 7.25 / 10.5, 8.25, 8.25 | 13 / 7.5 / 7.25 | |
| R: none / NAT / LB | 48 / 60 / 52, 19-23 % late | 36 / 36 / 40, 15-17 % late | – / 26-27 | | ≥ 64 / ≥ 60 / ≥ 56 |

- **Order holds below the maximum everywhere.** No design reordered a connection in any of the 1,144 runs at or
  below its maximum that lost nothing, in all 15 blocks. On H the check is a 25-33 % sample at the top rates.
- **Under overload only the rings reorder, and only past their TX limit.** Two rings carry about 72 Mpps.
  - At the first refused burst the guard trips on all 8 lanes and placement falls back to fill count.
  - From there 8-74 % of the sampled responses arrive out of order, up to 7,060 places late.
  - With µs work the cores limit first; the rings then lose at RX and keep order (0 reorders in 92 runs above the
    maximum).
  - The distributor and RSS never reorder.
- **On the trace the rings drop late packets instead of reordering them, and the agreed verdict did not count it.**
  - The packets reach the lanes out of SN order. mu_sq and sw-sq drop the same share as "SN late dropped" at the
    same rate: 11 % at 28 Mpps (sw-sq), 13 % at 32 (both), 25 % at 64 (mu_sq).
  - The drops are spread evenly over all 8 lanes, with the lanes in step and each SA in one group.
  - At 3 Mpps the share is 0.006 %. On H and T: none in 580 ring runs.
  - The 2-6 % trace reorders of findings 36 and 41-43 (recovery off) are very likely the same disorder.
  - The cause is open:
    - the requester's 7 TX queues sharing each SA's SN counter (T's 4 show none);
    - or inner-packet-dependent paths in the DUT's NIC between the SN copy and the RX queue.
  - The test that separates them is T with 14 requester lcores, and the trace with 1 lcore per SA (M7).
- **Heavy flows: mu_sq's case.** RSS puts two flows on two cores:
  - with µs work mu_sq carries 3.6-3.9 times as much;
  - with NAT 1.9 times, with LB 1.3 times;
  - with no work only 1.06 times: one RSS core forwards 32 Mpps.
- **Many connections: RSS's case.** RSS equals or beats the rings: ≥ 64-80 Mpps against 68-72, and 13 against 12
  bimodal. On the trace, RSS on the inner flows reaches ≥ 56-64 in order with nothing dropped.
- **The distributor** stops at its master's 28-30 Mpps without work.
  - With µs work it matches the rings on equal total cores (1+7: 7.25) and passes them on equal workers (1+8:
    8-8.25).
  - It falls behind under the bimodal work (10 against 12).
- **mu_sq against sw-sq.**
  - Equal maxima and order on H and T.
  - mu_sq's busiest lane is less loaded at the same rate (59 % against 75 % on H, 82 % against 95 % on T-NAT).
  - mu_sq's RTT is 3-4 times sw-sq's with µs work (p50 164 against 48 µs at 4.5 Mpps), very likely `--db-wqes 128`
    (128 WQEs take 228 µs at 0.56 Mpps a lane; method.md (f)).
- **Open:**
  - the trace's SN disorder (M7);
  - the start-up loss behind the lower whole-run maxima (M2; RSS 8 on H 64 → 52);
  - mu_sq's doorbell batching in latency runs.

### 62. On 16 cores the elastic 4x4 rings carry 2 heavy flows at 1.2-1.8 times RSS 16 in order (64 against 36 / 52) on 10 cores; with 4 flows RSS on 4 cores beats them (72 / ≥ 76 against 68, an ESP receive ceiling); at 1024 B all sit at PCIe; on the trace the rings have no lossless rate at all; starting on 1 core a group costs up to 24 M packets a run and, at 68-70 Mpps, order (2026-11-26)

**Read with finding 66 (added 2026-11-30).** "mu_sq and sw-sq are equal" below is at the rings' and the ESP receive
limits; the 6-12 points by which sw-sq's busiest core is busier are the send-pass cost of finding 66.

The cases: mu_sq 4x4 and sw-sq 4x4 in the elastic design, against RSS on 16 cores.
- The elastic design as the user defined it: every group starts on 1 core, and the policy adds cores to a loaded
  group (`--elastic-start 1,1,1,1 --el-policy`, no RSS fallback).
- RSS 16 runs on the inner flows behind the decryption on the trace.

The traffic: 2 and 4 heavy flows at 128 and 1024 B, and the MAWI trace over 4 SAs, through NAT and LB. The verdict
counts late drops this time. The night ran without a "go" (the user was asleep and waived it); 595 runs and 3
firmware resets. Data, method and deviations: [results/el16-2026-11-26](results/el16-2026-11-26/README.md); workbook
[el16-2026-11-26.xlsx](results/el16-2026-11-26.xlsx).

Maximum without loss, NAT / LB, in Mpps; "≥" = generator-bound:

| Mix | mu_sq 4x4 elastic | sw-sq 4x4 elastic | RSS 16 |
|---|---|---|---|
| 2 heavy flows, 128 B | 64 / 70; in order 64 / 64 | 68 / 70; in order 64 / 64 | 36 / 52 |
| 2 heavy flows, 1024 B | 23.5 / 23 | 23.5 / 23 | 22.5 / 22.5 |
| 4 heavy flows, 128 B | 68 / 68 | 68 / 68 | 72 / ≥ 76 |
| 4 heavy flows, 1024 B | 25 / 25 | 25 / 25 | 24.5 / 24.5 |
| MAWI trace, 4 SAs | none | none | ≥ 60 / ≥ 60 (inner) |

- **The elastic design uses the cores the load needs.**
  - Cores at the maxima:

    | Mix | Cores per group | Of 16 |
    |---|---|---|
    | 2 flows | 4/4/1/1 | 10 |
    | 4 flows | 2/2/2/2 | 8 |
    | 1024 B, 2 flows | 2/2/1/1 | 6 |
    | 1024 B, 4 flows | 1/1/1/1 | 4 |

  - RSS 16 polls 16, of which 2-5 receive on the heavy flows.
  - 0 failed elastic steps in 398 ring runs.
- **Two heavy flows: mu_sq's case again.**
  - The two fed rings carry 64 in order (68-70 without loss), against RSS's one core a flow: 36 with NAT, 52 with LB.
  - mu_sq and sw-sq are equal. sw-sq's busiest core is 6-12 points busier at 128 B.
- **Four heavy flows: RSS on 4 cores beats 4 rings.**
  - The rings stop at about 69 Mpps on NIC buffer discards, with the cores 41-63 % busy even on all 16. That is a
    receive ceiling of the ESP path, not of the cores, and finding 61's 2 rings met it too.
  - Plain RSS passes it.
- **At 1024 B every design is at the DUT's PCIe link** (22.5-25, finding 44): the rings on 4-6 cores, RSS on 2-4.
- **Order.**
  - 232 of the 242 ring runs at or below their maximum reordered nothing, and no RSS run did.
  - The other 10 are the 2-flow runs at 68-70 Mpps, which pass the steady rule. In each:
    - the start on 1 core made the ring refuse 7,000-255,000 packets;
    - the guard tripped on 4-8 lanes;
    - the ring placed by fill count for the rest of the run: 31-75 % of the sampled responses out of order.
  - Finding 61's static 2x4 was in order to 68 there.
- **The elastic start's cost.**
  - The policy adds the second core after 0.10 s (median of 574 steps). The fourth comes only at 0.64 s, because a
    group waits `cool_s` = 0.5 s after a core step.
  - A 2-flow run therefore loses 1.8-23.6 M packets in its first 0.6 s, and no 2-flow ring run at 128 B is lossless
    over the whole run. 4 flows lose ≤ 4.4 M; 1024 B ≤ 0.3 M.
- **The trace: still no lossless rate for either ring, with late drops counted.**
  - With 4 SAs (3-4 requester lcores each), mu_sq drops 9.9 % late at 32 Mpps (finding 61, 2 SAs: 13.2 %).
  - The share falls with the rate: 2.1 % at 16, 0.31 % at 8, 0.02 % at 4, 0.001 % at 2. It is never zero.
  - sw-sq drops 2-4 times fewer at 4-8 Mpps.
- **Open:**
  - the trace's SN disorder (M7: the tunnels mix from 14 requester lcores, the trace from 1 lcore per SA,
    `--rx-record`);
  - the policy's start: one step to the needed core count on loss, or a shorter growth cool-down;
  - the ESP receive ceiling;
  - mu_sq's RTT under `--db-wqes 128`.

### 63. Per flow, a group of 4 lanes carries a heavy flow at 2.0 times one RSS core with NAT and 1.38 times with LB (36 against 18 / 26 Mpps, in order) while 2 flows feed 2 rings; with 4 flows the ESP receive ceiling holds mu_sq to 17 a flow against RSS's 18-19 (2026-11-27)

Findings 61 and 62 compared the designs at equal cores. This test gives each heavy flow what the design can give one
flow: mu_sq one group of 4 lanes (4 cores), RSS one core.
- **The cases:** MUSQ2x4 against RSS2 (2 flows) and MUSQ4x4 against RSS4 (4 flows), through NAT and LB at 128 B.
- **The layout:** mu_sq starts every group on 4 cores, without the policy.
- **The run:** 113 runs in 26 min, from the user's "go". Data, method and deviations:
  [results/perflow-2026-11-27](results/perflow-2026-11-27/README.md); workbook
  [perflow-2026-11-27.xlsx](results/perflow-2026-11-27.xlsx).

| Flows, work | mu_sq max (in order) | RSS max | per flow, mu_sq / RSS | ratio | per core, mu_sq / RSS |
|---|---|---|---|---|---|
| 2, NAT | 72 (72) | 36 | 36 / 18 | 2.0 | 9 / 18 |
| 2, LB | 72 (72) | 52 | 36 / 26 | 1.38 | 9 / 26 |
| 4, NAT | 68 (68) | 72 | 17 / 18 | 0.94 | 4.25 / 18 |
| 4, LB | 68 (68) | ≥ 76 | 17 / ≥ 19 | ≤ 0.89 | 4.25 / ≥ 19 |

- **Two flows: mu_sq doubles what a flow gets through NAT** (1.38 times through LB, whose core already carries 26).
  - The result is in order and lossless over the whole run.
  - The lanes are 69-84 % busy; the two rings' TX side stops mu_sq at 72-74 Mpps, where refusals trip the guard and
    reorder (finding 61).
- **Four flows: the NIC sets the limit.**
  - The 4 rings stop at 68-70 Mpps on receive-buffer discards, with the 16 cores 41-50 % busy. That is the ESP
    receive ceiling of finding 62.
  - Plain RSS on 4 cores passes it, so per flow mu_sq is just behind (0.89-0.94).
- **Per core RSS always leads** (18-26 against 4.25-9): mu_sq spends 4 cores on a flow it does not fill.
- **The static start** gave the 2x4 a lossless whole run up to 72 (finding 62's 1-core start: none), one step above
  finding 61's 68.
- **Open:** the ESP receive ceiling, which caps mu_sq per flow once more than 2 rings carry traffic.

### 64. The ESP receive ceiling of 4 rings (69 Mpps) is the NIC's ESP decap in front of mu_sq's steering: without the decap the same 4 rings decrypt 4 SAs at 86 Mpps (TX-limited), and RSS behind the identical decrypt and decap chain carries 90; the SN copy into the MAC costs almost nothing (2026-11-27)

Finding 63 left open why 4 rings with 4 SAs stop at 69.0-69.2 Mpps on NIC receive-buffer discards, with their cores
41-50 % busy. Each case below takes one stage out of the NIC's chain, on finding 63's 4-flow traffic.
- **The run:** 81 runs, 10:31-10:55, from the user's "go". Two smoke checks new in the harness were wrong; the user
  agreed to fix them, and no number changed.
- **Data:** [results/esp-ceiling-2026-11-27](results/esp-ceiling-2026-11-27/README.md); workbook
  [esp-ceiling-2026-11-27.xlsx](results/esp-ceiling-2026-11-27.xlsx).

| Case (4 groups x 4 lanes unless stated) | NIC chain | Max (Mpps) | Stopped by |
|---|---|---|---|
| mac (finding 63's) | SN-bit copy, decrypt, decap, hash, buckets, round robin; plus the SN copy into the MAC | 68 | NIC discards (69.0 forwarded) |
| nosn | as mac without the copy into the MAC | 68 | NIC discards (69.3-69.4) |
| keep | as nosn without the decap | 86 | the rings' TX at 88 (85.4-85.8) |
| none | no decryption | 86 | the rings' TX at 88 |
| rssi4 (RSS, 4 cores, LB) | decrypt and decap, then RSS on the inner flows | 90 | its cores (97 %) and the generator |

- **The decap costs the rings 17-18 Mpps; decryption costs them nothing.** keep and none, with the same 4 rings and
  4 SAs, are equal at 86 and stop on TX, not RX.
- **The decap is not slow by itself.**
  - rssi4 runs the identical decrypt, syndrome and decap pipes (`doca_pipelines_esp_decap.cpp`) and carries 90
    without a discard.
  - The discards need the decap together with what esp_rr adds around it: the SN-bit copy at the root and the hash,
    bucket and round-robin pipes behind it.
  - The ceiling falls with the groups (2 groups passed 72-74 in finding 63, 4 groups 69). Which of these costs the
    NIC its rate is open.
- **The SN copy into the MAC** (`--sn-source mac`) costs at most about 0.4 Mpps.
- **Finding 63's per-flow question:**
  - RSS's lead with 4 flows is not an artifact of its plain UDP: on the same encrypted traffic it carries 90 with
    LB, 22.5 a flow on one core.
  - Without the decap ceiling the 4 rings would carry 86, 21.5 a flow: about 1.2 times an RSS core with NAT (18),
    level with LB.
  - `--esp-decap app` (the lane strips, 43-45 cycles a packet, finding 55) is the way around the ceiling; not yet
    measured with 4 groups.
- **The generator** (8 lcores, ESP) reached 88-90 Mpps.

### 65. On the elastic build one heavy flow gets 1.7-2.6 times as much from a ring group as from an RSS core (mu_sq 44 / 42 against RSS 2's 17 / 25 through NAT / LB), two flows 2.0 / 1.4 times; sw-sq equals mu_sq except one flow through NAT (40); findings 38-43 repeat within a step (2026-11-27)

**Read with finding 66 (added 2026-11-30).** "sw-sq equals mu_sq" below is where the rings' TX limits; the one point
where the cores fill first (one flow through NAT, 40 against 44) is the general case of finding 66: 5-11 % less on the
same cores.

Findings 38-43 compared mu_sq 2x4, sw-sq 2x4 and RSS 2 on the older build. This repeats their 1- and 2-flow rows on
the configuration of record: elastic loop, recovery, NIC decap with the SN in the MAC, every group on 4 cores from
the start.
- **The run:** 78 runs in 20 min (14:00-14:20), from the user's "go"; the deadline cut the last two runs. No firmware
  reset was needed.
- **Data:** [results/flows2x4-2026-11-27](results/flows2x4-2026-11-27/README.md); workbook
  [flows2x4-2026-11-27.xlsx](results/flows2x4-2026-11-27.xlsx).

| Flows, work | mu_sq 2x4 | sw-sq 2x4 | RSS 2 | per flow, mu_sq / RSS |
|---|---|---|---|---|
| 1, NAT | 44 | 40 | 17 | 2.6 |
| 1, LB | 42 | 42 | 25 | 1.7 |
| 2, NAT | 72 | 72 | 36 | 2.0 |
| 2, LB | 72 | 72 | 52 | 1.4 |

- **One flow:**
  - An RSS core is full at 17 (NAT) and 25 (LB).
  - One ring group carries 40-44. mu_sq stops on the one ring's TX at 46; sw-sq's cores fill first through NAT (99 %
    busy at 40).
- **Two flows:** both rings carry 72 and refuse at 76 (two rings' TX), with cores to spare (68-96 % busy); RSS 2's
  two cores are full at 36 and 52.
- **Order:** no run at or below its maximum reordered a connection; the check sampled 13-65 % of the responses.
- **Against the older build:** within one step (RSS 2: 17 / 24 / 34 / 48 then, 17 / 25 / 36 / 52 now; the rings:
  42 / 42 / 72 / 72 then). Recovery, the elastic loop and the MAC carrier cost nothing visible at these points.

### 66. The software-shared SQ's synchronisation costs a core 400-770 cycles per send pass over a mu_sq lane (12-25 a packet at bursts of 32, 55-93 at 8): 7-9 locked instructions and 4-7 cache-line transfers a pass, on the lock word, `head`, `comp_head` and the done bitmap; where the cores limit that is 5-11 % of the throughput, where the rings limit it is 10 points of CPU (2026-11-30)

The owner's objection to the "sw-sq equals mu_sq" lines of findings 33-65: cores that share a bitmap, a lock and
counters must pay for moving cache lines between them, atomics or not. The earlier findings had the cost as 21-37
busy cycles a packet where the cores limit, but never its mechanism, and every "equal" was taken where the ring's TX
limits. This campaign measures the cost three ways on the unchanged `o3el` build and names its parts.
- **The run:** 394 runs, 19:17-21:21, from the user's "go" (19:14); both hosts had been rebooted at 18:13 and were
  restored first. Three changes were agreed during the run (a wrong smoke check of mine, 16 connections per SA for
  the requester, and the handling of the perf stall below); no firmware reset.
- **Data:** [results/swsq-sync-2026-11-30](results/swsq-sync-2026-11-30/README.md); workbook
  [swsq-sync-2026-11-30.xlsx](results/swsq-sync-2026-11-30.xlsx).
- **Method:** fixed rates of 3 and 8 Mpps a core with TX bursts of 8-64, so that cycles/pkt = a + c x (send passes a
  packet) separates a per-packet from a per-pass cost; `perf stat` on the lane CPUs (locked loads, requests answered
  "modified in another core"); `perf c2c` and `perf record` at six points; a calibration of one transfer on this CPU;
  strict maxima in the configuration of record. Controls: mu_sq without `--db-wqes` on the same ring, and plain SQs
  under one sw-sq SQ of 8 queues of which 1, 2, 4 or 8 are fed (claims mode, per-source steering).

| Cycles a send pass, sw-sq over its control (fit) | 2 sharers | 4 | 8 |
|---|---|---|---|
| stride over mu_sq, one ring, 3 Mpps a core | 555 | 593 | 772 |
| stride over mu_sq, 8 Mpps a core | 404 | 530 | - |
| claims over plain SQs, 3 Mpps a core (362 of it with one sharer alone) | 780 | 1,061 | 1,307 |
| claims over plain SQs, 8 Mpps a core (203 with one sharer) | 606 | 1,146 | - |

- **A cost per send pass.** The per-packet term of the fit is the same for sw-sq and its control (within 8 cycles);
  the whole difference is in the pass. Per packet it is the pass divided by the burst: stride over a mu_sq lane
  +12 to +25 cycles at bursts of 32 (the "+21 to +26" of findings 32-57), +55 to +93 at 8, +9 to +18 at 64. In the
  configuration of record (elastic loop, recovery) the same: +19 and +25 at 1x4.
- **What a core does per pass:** 7-9 locked instructions (mu_sq and plain SQs: none), and from two sharers on 8-9
  requests for ownership answered "modified in another core" (plain SQs and one sharer alone: 0.00). One locked
  instruction costs 16-18 cycles on a line the core owns and 144-154 on a line another core wrote last (316-342
  across the sockets). Counted transfers a pass, stride over mu_sq: 3.9 / 5.5 / 7.4 at 2 / 4 / 8 queues, which at the
  calibrated cost is 524 / 684 / 772 cycles against the fit's 555 / 593 / 772.
- **Which lines (`perf c2c`):** with plain SQs and mu_sq every HITM load is an RX completion entry the NIC wrote.
  With sw-sq 80-95 % are on three lines of `struct mlx5_sw_sq`: the lock word 55-70 % (the try-lock's test, twice a
  pass), `head` 10-23 %, `comp_head` 8-13 %; `tail` 6-7 % in claims mode.
- **Which instructions (`perf record`, cycles a send pass in the TX functions, burst 32, 8 queues):** plain SQ 792,
  mu_sq lane 1,237, stride 2,184, claims 2,635-2,714. Of stride's 947 over mu_sq: the done bitmap's `lock or` 251
  (the dearest single instruction: with stride every word holds bits of all the queues), the completion pass 249,
  the doorbell lock's two `xchg` 121, loads of the shared words 47, the rest of the burst function 284. In claims
  mode the doorbell lock leads (301-311), then the bitmap (171-191), `tail` 40.

| Strict maximum (configuration of record) | mu_sq | sw-sq stride | stride / mu_sq | Cycles a packet, stride - mu_sq |
|---|---|---|---|---|
| 2x2, NAT | 48.5 | 43.0 | 0.89 | +25.4 |
| 2x2, 100 ns spin | 20.5 | 19.5 | 0.95 | +24.0 |
| 2x4, 100 ns spin | 41.0 | 38.5 | 0.94 | +30.3 |
| 2x4, NAT (the rings' TX limits) | 73.5 | 72.5 | 0.99 | +29.9 |

- **Where the cores limit, stride carries 5-11 % less** on the same cores (all at 99-100 % busy): the lighter the
  work, the larger the share. **Where the rings limit, the maxima are equal** and the cost is CPU: mu_sq's cores
  84 % busy, stride's 94-96 %. With 4 sharers at bursts of 8 and 8 Mpps a core, sw-sq cannot carry the load at all
  (cores at 100 %, 29.7 of 32 Mpps) while plain SQs carry it at 61 % and mu_sq at 67 %.
- **So "equal" in findings 33, 39, 40, 44, 45, 61, 62 and 65 means equal where the ring's TX limits.** Each of them
  now carries a line saying so.
- **Also seen:**
  - `--db-wqes 128`, which only mu_sq had in the earlier comparisons, is worth 3 % at 2x2 through NAT (50.0 against
    48.5), up to 19 cycles a packet at 3 Mpps a core and nothing at 8.
  - mu_sq with 2 and 4 lanes shows 0.27-0.34 requests for ownership a packet answered "modified in another core"
    (8 lanes and plain SQs: none), at light load and at saturation. The lanes' slots are neighbouring 64-byte lines;
    a prefetcher taking the neighbour's line is the suspect. Examined in finding 67: it is the two L2 prefetchers,
    and it costs a lane about 5 cycles a packet.
  - The start of `perf stat` stalls every lane CPU for about 130 us (4-57 packets lost at 8 Mpps a core with a
    1024-entry RX queue); the searches therefore ran without it.
  - The maxima at 2x2 are 8-16 % below findings 35 and 43 (50.0 against 58 through NAT with `--db-wqes 128`), which
    ran the older build without recovery and the elastic loop; the ratios repeat. Not examined here.
- **Not measured:** which part a better design removes (lock variants, no re-check, a bitmap word per queue in
  stride mode): action items M3 and S3.

**Read with finding 68 (added 2026-12-01).** The per-pass figures here are from fixed rates of 3 and 8 Mpps a core.
On full cores, one flow on one group of two lanes, the same synchronisation is 700-1080 cycles a send pass: 27-29
cycles a packet at bursts of 32, 89-93 at 8, and 12-18 % of the throughput (26-34 % at bursts of 8).

### 67. mu_sq's ownership transfers at 2 and 4 lanes are made by the two L2 hardware prefetchers, which take the neighbour lanes' freshly written slots (0.7 lines a packet change cores); they cost a lane about 5 cycles a packet, 1-3 % of the throughput, and are not what separates a lane from an RSS core (2026-11-30)

Finding 66 saw, beside its subject, that a mu_sq lane asks for ownership of a line "modified in another core"
0.27-0.34 times a packet with 2 and 4 lanes and never with 8 lanes or with plain SQs. The lanes' slots are
neighbouring 64-byte lines of one ring, so a hardware prefetcher was the suspect. This campaign switched the four
prefetchers of the lane CPUs (MSR 0x1A4) and counted.
- **The run:** 205 runs, 22:07-22:56, from the user's "go" (22:06); one gated firmware reset; one setting (both L2
  prefetchers off) added during the run with the user's OK. The `msr` module was loaded on danger51; the lane CPUs
  held 0x0 (all prefetchers on) before the run and hold it after.
- **Data:** [results/musq-ownership-2026-11-30](results/musq-ownership-2026-11-30/README.md); workbook
  [musq-ownership-2026-11-30.xlsx](results/musq-ownership-2026-11-30.xlsx).

| Demand requests for ownership answered "modified in another core", a packet | all on | L2 streamer off | L2 adjacent line off | both L2 off | either L1 off | all off |
|---|---|---|---|---|---|---|
| mu_sq 1x2 (3 and 8 Mpps a core) | 0.33 | 0.37 | 0.33 | 0.000 | 0.34 | 0.000 |
| mu_sq 1x4 | 0.27 | 0.22 | 0.20 | 0.000 | 0.26-0.27 | 0.000 |
| mu_sq 1x8, plain SQs | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |

- **The cause is the two L2 prefetchers together** (the streamer and the adjacent-line prefetcher). Either alone
  keeps the exchange going at 2 lanes and three quarters of it at 4; the L1 prefetchers have no part.
- **The account closes on the giving side:** with the L2 prefetchers on, a lane's cores give up 0.71-0.73 more
  modified lines a packet. 0.39-0.44 of them are taken by a neighbour's L2 prefetch for ownership and 0.27-0.34 are
  fetched back by the owner's store, to within 0.005. The same at 3 and 8 Mpps a core and at saturation, and on
  rings of 2048, 8192 and 32768 slots.
- **`perf c2c` does not see it:** no load is involved. In the cycle profile the TX functions of mu_sq 1x2 fall from
  46.6 to 40.7 cycles a packet with the prefetchers off, at the close of a slot.

| Strict maximum, Mpps (cycles a packet) | all on | both L2 off | all off |
|---|---|---|---|
| mu_sq 2x2, NAT | 49.0 (194.9) | 50.5 (189.5) | 50.5 (189.3) |
| mu_sq 2x4, 100 ns spin | 41.5 (461.6) | 42.0 (456.1) | 42.5 (450.7) |
| RSS on 2 cores, NAT | 35.5 (134.9) | 34.75 (137.8) | 35.0 (136.8) |

- **It is cheap:** 5.4-5.5 cycles a packet off a lane without the L2 prefetchers, while a plain core loses 2-3. That
  is about 11 cycles per line that changes cores, against the 130 an instruction that waits for a line pays
  (finding 66): a store does not wait.
- **It is not the lane's cost over an RSS core.** Through NAT in the configuration of record a lane spends 194.9
  cycles a packet at its maximum and an RSS core 134.9; 5 of those 60 are these transfers. Where the other 55 go
  stays open. Answered in finding 68 (2026-12-01): 32-34 the elastic loop with the SN carrier and the recovery,
  22-23 the TX function, 3-7 RX.
- **Not shown:** why 8 lanes are free of it (the neighbours' slots are as close); whether a slot of two WQEBBs at
  1 packet per WQE would gain the same 1-3 % without touching the prefetchers; sw-sq stride, which has the same
  layout, was not run.

### 68. One flow, cores the limit: a packet costs a core 76 cycles on RSS, 135 on a mu_sq lane and 164 on a sw-sq lane before any work; sw-sq's synchronisation is 27-29 of them (850-890 a send pass, 12-18 % of the throughput), a lane's extra over an RSS core 53-59 (32-34 the elastic loop with recovery, 22-23 the TX function); the work adds the same to all three, so two mu_sq cores carry 1.13 times one RSS core without work and 1.46 times through NAT (2026-12-01)

The owner asked for the three designs side by side after findings 66 and 67: RSS with one core, one mu_sq group of
two lanes and one sw-sq group of two lanes on one flow, without work and through real network functions, with the
cost of each shown. One flow gives RSS one core and a ring group two, and makes the cores the limit.
- **The run:** 482 runs, 09:43-11:33, from the user's "go without the controls" (09:43): the plan's three control
  cases (one lane of a sw-sq group fed alone, two plain SQs) were left out. No firmware reset; MSR 0x1A4 on the lane
  CPUs was 0x3 for one block and reads 0x0 again. Nothing in `src/` or in a PMD tree changed.
- **Data:** [results/cost-1x2-2026-12-01](results/cost-1x2-2026-12-01/README.md); workbook
  [cost-1x2-2026-12-01.xlsx](results/cost-1x2-2026-12-01.xlsx).
- **Method:** strict maxima (3 of 3) on the `o3el` build, 128 B, 1 packet per WQE, burst 32; the rings in the
  configuration of record (elastic loop, recovery on, NIC decap, SN in the MAC), mu_sq without `--db-wqes`. "No
  work" is `--work header` with 0 us; NAT and LB use the 8-destination table of findings 38-66. At every maximum
  `perf stat` over the whole run and one `perf record` run: the stages are the profile's shares times the cycles a
  packet a core (TSC rate / packets a second a core; perf confirms the cores run at 2.394 GHz).

| Strict maximum, Mpps | RSS, 1 core | mu_sq 1x2 | mu_sq, `--db-wqes 128` | sw-sq 1x2 | sw-sq / mu_sq | mu_sq / RSS, a flow | mu_sq / RSS, a core |
|---|---|---|---|---|---|---|---|
| no work | 31.5 | 35.5 | 36.5 | 29.25 | 0.82 | 1.13 | 0.56 |
| NAT | 16.1 | 23.5 | 23.75 | 20.75 | 0.88 | 1.46 | 0.73 |
| LB | 23.25 | 30.5 | 30.75 | 25.75 | 0.84 | 1.31 | 0.66 |

Every point stops on RX loss with its cores 98-100 % busy. **Every figure is in order:** order is a pass criterion
(the user's rule, given after the run and applied to the recorded runs, nothing rerun). In all 313 judged runs of RSS
and of the rings in the configuration of record, passing and overloaded, the requester saw 0 responses out of order,
and in all 188 ring runs the lanes placed every packet in the slot of its SN (0 guard trips, 0 rebases, 0 late
drops).

| Cycles a packet a core at the maximum | RX | app | NF | TX | other | all |
|---|---|---|---|---|---|---|
| RSS, no work | 25.7 | 22.5 | - | 24.8 | 3.1 | 76.0 |
| mu_sq, no work | 32.3 | 54.8 | - | 47.4 | 0.4 | 134.9 |
| sw-sq, no work | 36.0 | 53.3 | - | 74.1 | 0.3 | 163.8 |
| RSS, NAT | 34.1 | 24.1 | 62.5 | 25.1 | 3.0 | 148.8 |
| mu_sq, NAT | 37.1 | 57.6 | 61.2 | 47.6 | 0.4 | 203.8 |
| sw-sq, NAT | 40.0 | 55.2 | 62.3 | 72.9 | 0.4 | 230.8 |
| RSS, LB | 29.0 | 23.0 | 23.4 | 24.5 | 3.2 | 103.0 |
| mu_sq, LB | 33.1 | 57.1 | 19.7 | 46.7 | 0.4 | 157.0 |
| sw-sq, LB | 37.3 | 55.4 | 20.6 | 72.5 | 0.3 | 186.0 |

- **sw-sq's synchronisation: +28.8 / +27.0 / +29.0 cycles a packet a core over a mu_sq lane** (no work / NAT / LB),
  25-27 of them in TX and 3-4 in RX; 850-890 cycles a send pass of 31.6 packets. In TX: the completion pass +9 (it
  tries the lock and reads `comp_head`), the doorbell lock 6-7, the bitmap's `lock or` 4, the loads of `head` and
  `comp_head` 1, the rest of the burst function +4-7. Counted: 6.7-6.8 locked instructions and 2.9-3.2 HITM loads a
  send pass, none on mu_sq or RSS; `perf c2c` puts 59-61 % of the sampled transfers on the lock word, 12-15 % on
  `head`, 9-11 % on `comp_head`.
- **A mu_sq lane over an RSS core: +58.9 / +55.1 / +54.0.** In the app +32-34: `elastic_loop` 43-45 against
  `responder_loop` 22-24 (it reads the SN from the MAC and classifies), `sn_place` 8-9, `sn_flush` 3. In TX +22-23:
  `mlx5_tx_burst_none_empw` 44-45 against `mlx5_tx_burst_none` 22, about 5 of them the L2 prefetchers' transfers
  (finding 67). In RX +3-7. This is where finding 67's open 55 cycles go.
- **The work adds the same to all three** (NAT 61-63 cycles a packet, LB 20-23) and changes neither extra, so the
  extras weigh less as the work grows: sw-sq carries 18 % less than mu_sq without work, 16 % through LB, 12 %
  through NAT; two mu_sq cores carry 1.13 / 1.31 / 1.46 times one RSS core, two sw-sq cores 0.93 / 1.11 / 1.29
  times. The three works fit mu_sq / RSS = 2 C / (C + 56) within 3 %, C the RSS core's cycles a packet.

| Other settings: Mpps (sw-sq - mu_sq, busy cycles a packet) | RSS 1 | mu_sq 1x2 | sw-sq 1x2 | sw-sq / mu_sq |
|---|---|---|---|---|
| burst 8, no work | 20.75 | 25.75 | 17.0 (+92.8) | 0.66 |
| burst 8, NAT | 11.5 | 18.0 | 13.3 (+89.4) | 0.74 |
| both L2 prefetchers off, no work | 30.0 | 37.5 | 31.25 (+24.8) | 0.83 |
| both L2 prefetchers off, NAT | 15.7 | 24.75 | 21.0 (+34.3) | 0.85 |
| plain loop, no work: **fails on order** | 31.5 | (43.5, the ring's TX) | (36.5, +22.1) | - |
| plain loop, NAT: **fails on order** | 16.1 | (28.5) | (24.25, +29.0) | - |
| RSS at its usual burst of 64: no work / NAT / LB | 33.75 / 17.3 / 25.5 | | | |

- **Burst 8** makes the synchronisation 89-93 cycles a packet (710-740 a send pass): the cost is per send pass, as
  finding 66 said. sw-sq's two cores then carry less than one RSS core without work (17.0 against 20.75).
- **It is not the prefetchers:** with both L2 prefetchers off both rings lose their 0.30-0.32 ownership requests a
  packet (sw-sq stride has them like mu_sq, which finding 67 had not run) and gain, mu_sq 5 %, sw-sq 1-7 %, RSS
  loses 2-5 %; sw-sq's locked instructions, HITM loads and its 25-34 cycles over mu_sq stay.
- **The plain loop fails on order** (no elastic loop, no recovery): 56 of its 60 search runs are out of order, at
  every rate of the searches (23-46 Mpps), up to 48 % of the responses; only at the fixed 6 and 16 Mpps, where a
  start loses nothing, are mu_sq and sw-sq stride in order (32 of 32 runs). Its lanes lose their step on the packets lost while a run starts
  and cannot find it again, so whether a run is in order depends on the start, not on the rate, and a rerun would
  give it no throughput figure either. The rates in brackets are forwarded out of order. What they show is the
  price of order: the plain loop spends 28-36 cycles a packet less on both rings (a mu_sq lane is then 19-30 over an
  RSS core). Findings 38-43 took their maxima in this loop (28 / 24 through NAT there) and need the same reading.
- **Below saturation** (fixed 3 and 8 Mpps a core, plain loop) sw-sq costs 410-660 cycles a send pass over mu_sq,
  as finding 66; at saturation 700-1080. Finding 66's 12-25 cycles a packet at burst 32 is so the lower end of what
  a full core pays (27-29), and its 5-11 % becomes 12-18 % on one flow with two lanes.
- **Not shown, not explained:** the controls (how much an uncontended sw-sq lane still pays) were not run; a large
  NAT or LB table. Through LB from 30 Mpps on the requester matches only 95-97 % of mu_sq's responses and shows a
  99th percentile of about 1 ms: its own receive side (LB's responses reach 5 of its 8 lcores, one at its limit),
  not the DUT; for those runs order rests on the SN counters for the last 3-5 %. The firmware's SQ numbers stand at
  0x5f39: the next campaign with rings needs the gated firmware reset.

### 69. The SN placement moved into the PMD's Tx burst (step 1 of the recovery in the PMD): one flow stays in order in every run, a mu_sq lane costs 12-16 cycles a packet less and carries 8-10 % more (39.25 / 25.75 / 33.25 Mpps without work / NAT / LB), a sw-sq lane 3-11 % more; the placement costs 4-5 cycles in the PMD where the app's cost about 19 (2026-12-01)

Finding 68 put 32-34 of a ring lane's cycles a packet in the app, on keeping order, and the user decided that this
recovery belongs in the PMD. Step 1: the PMD's Tx burst places every packet in the slot of the SN its mbuf carries
(`mlx5_mu_sn.h` in the private copy, devarg `mu_sq_sn=1`, compiled in only with `-DMLX5_MU_SN=1`:
`MUSQ_BUILD=o3sn`; the app's `--sn-recovery pmd`). The app still copies the SN from the destination MAC into the
mbuf. The existing burst routine is unchanged: a run of packets that are the lane's next slots goes to it as it is,
a gap becomes empty slots, a late or foreign packet is dropped and counted.
- **The run:** 169 runs, 13:05-13:44, from the user's "go" (13:00); the smoke first stopped on a wrong check of
  mine (a log line the app prints only with its own recovery), fixed without asking and recorded. No firmware
  reset. Before it: the PMD's code against the ring model (`test/model/sn_model.cpp`, 9 cases, no wrong slot, no
  disorder).
- **Data:** [results/sn-pmd-2026-12-01](results/sn-pmd-2026-12-01/README.md); workbook
  [sn-pmd-2026-12-01.xlsx](results/sn-pmd-2026-12-01.xlsx).
- **Method:** as finding 68 (one flow, one group of two lanes, burst 32, strict maxima), order a gate. The app's
  placement is the configuration of record on o3el (guard and idle pad on); the PMD's runs on o3sn without the
  guard and the idle pad, which it does not have yet.

| Strict maximum, Mpps (cycles a packet a core) | RSS, 1 core | mu_sq, the app places | mu_sq, the PMD places | sw-sq, the app places | sw-sq, the PMD places |
|---|---|---|---|---|---|
| no work | 30.0 (79.8) | 35.75 (134.0) | 39.25 (122.0) | 29.5 (162.4) | 30.5 (157.0) |
| NAT | 16.1 (148.8) | 23.75 (201.7) | 25.75 (186.0) | 21.0 (228.1) | 22.75 (210.5) |
| LB | 22.75 (105.3) | 30.75 (155.8) | 33.25 (144.1) | 25.5 (187.8) | 28.25 (169.6) |

- **Order:** all 63 judged runs of the two `pmd` cases, 15 of them overloaded, had 0 responses out of order; the
  PMD dropped nothing as late or foreign; lost packets became empty slots (100 thousand in the passing runs, 13
  million in the overloaded ones); nothing was stranded.
- **Cost:** the app stage falls by 16-19 cycles a packet (`sn_place` 9.0 and `sn_flush` 2.8 gone, `elastic_loop`
  45.6 -> 37.9) and TX rises by 3-5 (`mlx5_tx_burst_mu_sn` 4.3-5.0). Net 12-16 less on a mu_sq lane, 5-18 on a
  sw-sq lane.
- **A mu_sq lane is now 37-42 cycles a packet over an RSS core** (finding 68: 53-59), and two mu_sq cores carry
  1.31 / 1.60 / 1.46 times one RSS core against 1.19 / 1.48 / 1.35 with the app's placement. What is left in the
  app over RSS is 13-14 cycles: the copy of the SN into the mbuf and the elastic loop (step 3).
- **Uncertainty between builds:** the o3sn build with the app's placement carries 24.25 Mpps through NAT against
  o3el's 23.75 (2 %), and RSS without work came out at 30.0 after the app was rebuilt where the morning had 31.5
  (5 %). So of the 8-10 % about 2 points may be the build, and the ratios to RSS without work carry 5 %.
- **Not in the PMD yet, not shown:** the overload guard and the idle pad (a ring whose TX limits will collapse as
  finding 47, a lost tail can strand packets), the group steps of the elastic layout, the SN read on the PMD's RX
  side so that an unchanged application keeps order. One burst size. For sw-sq through NAT both maxima were clean
  in 3 of 5 runs and may be one step high. The firmware's SQ numbers stand at 0x7740: the next run with rings needs
  the gated firmware reset first.

### 70. With the SN read in the PMD's Rx burst too (step 3) a ring group keeps order under the plain responder loop that RSS runs, and the app's cost a packet is RSS's (within 0-2.3 cycles); the read costs 14 cycles a packet wherever it is done, so the total is unchanged in the elastic loop and 3-5 lower in the plain one (mu_sq 40.0 / 26.0 / 33.75 Mpps); what a mu_sq lane costs over an RSS core, 39-40 cycles, is now all in the PMD (2026-12-01)

After finding 69 the app still copied the SN from the destination MAC into the mbuf, in the elastic loop, and its
stage stayed 13-14 cycles a packet above RSS's; the user: "it still looks like the app is affected by the pmd
selection". Step 3: the PMD's Rx burst does the copy (`mlx5_rx_burst_mu_sn` behind the port's routine,
`mlx5_mu_sn_from_mac`, devarg `mu_sq_sn_mac=1`; the app's `--sn-source pmd`), on the Rx queues that pair with the
groups' Tx queues. The app then carries nothing of the recovery and needs no `--elastic`.
- **The run:** 184 runs, 19:54-20:37, from the user's "go" (19:49, after a pause since 14:15). Both hosts had been
  powered down and booted again in between (19:27 / 19:32): the host state was restored from the host-state table
  first, as the template's default says, and no firmware reset was needed. Before it: three more model cases
  (`test/model/sn_model.cpp`), the whole model suite passing.
- **Data:** [results/sn-pmd-rx-2026-12-01](results/sn-pmd-rx-2026-12-01/README.md); workbook
  [sn-pmd-rx-2026-12-01.xlsx](results/sn-pmd-rx-2026-12-01.xlsx).
- **Method:** as findings 68 and 69 (one flow, one group of two lanes, burst 32, strict maxima, order a gate),
  `MUSQ_BUILD=o3sn`, the PMD places by SN in every ring case.

| Strict maximum, Mpps (the app stage, cycles a packet a core) | no work | NAT | LB |
|---|---|---|---|
| RSS, 1 core, plain loop | 31.5 (23.0) | 16.5 (24.1) | 23.5 (22.2) |
| mu_sq, elastic loop, the app copies the SN (finding 69's case) | 38.25 (37.5) | 25.5 (39.2) | 33.25 (38.2) |
| mu_sq, elastic loop, the PMD reads the SN | 38.25 (24.2) | 25.5 (25.2) | 33.0 (23.9) |
| mu_sq, plain loop, the PMD reads the SN | 40.0 | 26.0 (25.3) | 33.75 (24.5) |
| sw-sq, elastic loop, the app copies the SN | 32.75 (37.2) | 22.5 (39.4) | 28.25 (37.3) |
| sw-sq, plain loop, the PMD reads the SN | 33.25 (22.9) | 22.5 (25.2) | 28.75 (23.5) |

- **The app is no longer affected:** with the PMD's read the app stage of a ring lane is within 0-2.3 cycles a
  packet of RSS's; `responder_loop` costs 24.6 on a mu_sq lane and 23.6 on the RSS core (NAT).
- **Order under the plain loop:** all 87 judged runs with the PMD's read, 21 of them overloaded, had 0 responses
  out of order and no late or foreign packet. The same loop failed on order in 56 of 60 runs in finding 68.
- **The read costs 14 cycles a packet wherever it is done:** `elastic_loop` 38.5 -> 24.5 when it leaves the app,
  `mlx5_rx_burst_mu_sn` 13.5-14.5 where it arrives (finding 56 had estimated 9). In the elastic loop the total
  does not change (187.8 cycles a packet through NAT either way). It is the first touch of the packet's header
  right after it is received.
- **The plain loop is 3-5 cycles a packet cheaper than the elastic one:** 1.5-5 % more on mu_sq, 0-2 % on sw-sq.
- **A mu_sq lane over an RSS core is now 39-40 cycles a packet through NAT and LB, all in the PMD:** 24-27 in TX
  (the burst routine at one packet a WQE, 5 of them the placement) and 14-19 in RX (the read). Two mu_sq cores
  carry 1.27 / 1.58 / 1.44 times one RSS core. sw-sq's TX is 51-54 over RSS, as before.
- **Between runs:** the step-1 cases repeat finding 69 within a step through NAT and LB, but without work mu_sq
  came out at 38.25 (39.25 at noon), sw-sq at 32.75 (30.5) and RSS at 31.5 (30.0), after a reboot and rebuilds:
  up to 7 % between runs without work, so only cases of one run are compared.
- **Not shown, open:** the guard, the idle pad and the group steps in the PMD (step 2); the SN in the completion
  entry instead of the MAC, which could remove the 14 cycles of the read and is not built for this path; one burst
  size. The split of mu_sq in the plain loop without work is not usable (its sampled run lost packets).

### 71. The same app (one loop, one PMD library, no elastic loop) on RSS, a mu_sq group and a sw-sq group: one flow gets 31.5 / 16.4 / 23.5 Mpps from an RSS core, 40.0 / 26.0 / 34.0 from two mu_sq lanes and 33.25 / 22.75 / 28.75 from two sw-sq lanes (no work / NAT / LB), all in order; the app costs the same in all three (22-24 cycles a packet), a mu_sq lane 38-44 more than an RSS core, all in the PMD, sw-sq's synchronisation another 24-26 (2026-12-01)

**Read with finding 73 (added 2026-12-02).** The TX side of the three cases is broken down by mechanism there, from the profiles of this finding: sw-sq's "rest of the burst routine" below is the gathering of the done bits and the release of the doorbell lock, and its whole synchronisation is a fixed 690 cycles a send pass.

The user: "I dont want to use elastic loop in the app anymore. Any elasticity shall be implemented in the pmd
(future steps). For now I want a real comparison of the same app, one time for RSS, one time for musq1x2 and one
time for swsq1x2. The application doesnt need to know which pmd is used." So this is the comparison of record from
here on: the same source, the same loop (`responder_loop`), the same loop options and the same PMD library
(`MUSQ_BUILD=o3sn`) three times; only the NIC's steering and the PMD's Tx queue layout differ, and on the rings the
PMD keeps the flow's order (findings 69 and 70: `--sn-recovery pmd --sn-source pmd`). It replaces finding 68's
comparison, whose rings ran the elastic loop with the recovery in the app.
- **The run:** 215 runs, 20:53-21:42, from the user's "go" (20:52); no rebuild, no firmware reset, nothing asked
  during the run.
- **Data:** [results/same-app-2026-12-01](results/same-app-2026-12-01/README.md); workbook
  [same-app-2026-12-01.xlsx](results/same-app-2026-12-01.xlsx).
- **Method:** one flow of 16 connections, 128 B, 1 packet per WQE, strict maxima (3 of 3), order a gate; RSS on one
  core, each ring one group of two lanes on two cores. "No work" is `--work header` with 0 us; NAT and LB use the
  8-destination table. At every maximum two counter runs and one `perf record` run.

| Strict maximum, Mpps (burst 32) | RSS, 1 core | mu_sq 1x2 | sw-sq 1x2 | mu_sq / RSS, a flow | sw-sq / RSS, a flow | sw-sq / mu_sq | mu_sq / RSS, a core |
|---|---|---|---|---|---|---|---|
| no work | 31.5 | 40.0 | 33.25 | 1.27 | 1.06 | 0.83 | 0.63 |
| NAT | 16.4 | 26.0 | 22.75 | 1.59 | 1.39 | 0.88 | 0.79 |
| LB | 23.5 | 34.0 | 28.75 | 1.45 | 1.22 | 0.85 | 0.72 |

| Cycles a packet a core (burst 32) | RX | app | NF | TX | all |
|---|---|---|---|---|---|
| RSS, no work | 26.8 | 22.4 | - | 23.7 | 76.0 |
| mu_sq, no work | | | | | 119.8 |
| sw-sq, no work | 44.2 | 22.5 | - | 77.0 | 144.1 |
| RSS, NAT | 33.9 | 23.3 | 60.8 | 25.0 | 146.0 |
| mu_sq, NAT | 48.7 | 24.7 | 58.3 | 52.2 | 184.2 |
| sw-sq, NAT | 49.9 | 24.4 | 59.5 | 76.5 | 210.5 |
| RSS, LB | 28.6 | 22.3 | 23.5 | 24.4 | 101.9 |
| mu_sq, LB | 46.7 | 24.1 | 19.2 | 50.4 | 140.9 |
| sw-sq, LB | 46.4 | 24.0 | 19.9 | 76.0 | 166.6 |

Every point stops on RX loss with its cores 98-100 % busy. All 194 judged runs are in order (65 of mu_sq and 66 of
sw-sq, 40 of them overloaded; the PMD dropped nothing as late or foreign and stranded nothing). mu_sq without work
has no split: its sampled run lost packets when perf started.
- **The app is the same and costs the same:** `responder_loop` 21.8-22.7 cycles a packet on the RSS core, 22.8-24.1
  on a mu_sq lane, 21.9-23.8 on a sw-sq lane; the network function too (NAT 58-61, LB 19-24).
- **A mu_sq lane over an RSS core: +43.7 / +38.2 / +39.0 cycles a packet, all in the PMD:** through NAT and LB
  26-27 in TX (the mu_sq burst routine at one packet a WQE, 4.5 of them the placement by SN) and 15-18 in RX (14 of
  them the read of the SN). It is per packet: 35-46 at bursts of 8, 32 and 64.
- **sw-sq's synchronisation over a mu_sq lane: +24.3 / +26.3 / +25.7, all in TX** (the completion pass +8, the
  doorbell lock 6, the bitmap 4, the rest of the burst routine +6-8; 0.21 locked instructions and 0.09-0.10 HITM
  loads a packet). It is per send pass: 92-95 cycles a packet at bursts of 8 and 12-17 at 64.

| Strict maximum, Mpps | RSS, 1 core | mu_sq 1x2 | sw-sq 1x2 | mu_sq / RSS | sw-sq / RSS | sw-sq / mu_sq |
|---|---|---|---|---|---|---|
| burst 8, no work | 20.75 | 29.75 | 18.9 | 1.43 | 0.91 | 0.64 |
| burst 8, NAT | 11.6 | 19.8 | 14.2 | 1.71 | 1.22 | 0.72 |
| burst 64, no work | 33.75 | 41.5 | 37.5 | 1.23 | 1.11 | 0.90 |
| burst 64, NAT | 17.5 | 27.75 | 25.25 | 1.59 | 1.44 | 0.91 |

- **Per flow** two mu_sq cores carry 1.23-1.71 times one RSS core at every burst and work; two sw-sq cores 1.06-1.44
  times at bursts of 32 and 64, and less than the one core without work at burst 8. **Per core** RSS stays ahead
  (a mu_sq core 0.61-0.85 of an RSS core).
- **mu_sq without work does not survive a disturbance.** Its "app" share in the profile (40 cycles) is not the
  app: `responder_loop` is 22.8 there too, the rest is the app freeing refused packets. In the sampled runs at 40.0
  and 41.5 Mpps perf's start cost 49 thousand packets, and from the next second the group forwarded 0 for the rest
  of the run: every dropped packet needs an empty slot, the ring sends about 43.5 million slots a second, and
  3.5 million a second do not pay the gap back while every refused burst adds to it. Every other ring point,
  sw-sq without work included (37.5 Mpps), recovered within the second (98.1-99.9 % forwarded). This is the
  overload guard the PMD does not have yet (findings 47 and 47b); the two maxima hold for undisturbed runs only.
- **Against finding 68:** the same groups carry 10-14 % more than in the elastic loop with the recovery in the app
  (mu_sq 35.5 / 23.5 / 30.5, sw-sq 29.25 / 20.75 / 25.75 there), RSS is the same; a lane's cost over an RSS core
  fell from 53-59 cycles a packet to 38-44. Finding 70's points repeat within a step.
- **Not shown, open:** the rings have no overload guard, no idle pad and no run-time change of cores (they were in
  the app's elastic path and are to come in the PMD); several flows, groups and lanes; the 14 cycles of the SN read
  (the SN in the completion entry could remove them). For sw-sq without work at burst 8 the maximum was clean in 3
  of 5 runs and may be one step high. Through LB the requester matched only 90-91 % of mu_sq's responses (its own
  receive side); order rests on the PMD's counters for the rest.

### 72. The overload guard in the PMD (the lanes of a group drop what they owe together, at one row): a mu_sq group at its no-work maximum forwards 39.98 of 40 Mpps through 1 ms stalls where it forwarded nothing without it, keeps forwarding under any load above the maximum (39.7 / 38.4 / 34.3 / 29.8 Mpps at 1.05-1.35 times), in order in every run, and costs nothing when nothing is wrong; above 1.1 times it still falls short of what the cores carry (2026-12-02)

Finding 71 showed the hole in the placement by SN: every lost packet is an empty slot owed, and near the ring's own
rate the debt is never paid, so one burst of loss stopped a mu_sq group at its no-work maximum for good. The user:
"Lets build it in the PMD". The app's former guard was no model for it: it let a lane place at its fill count,
which loses the order until the group is realigned, and order is a pass criterion. So the guard in the PMD
(`mlx5_mu_sn.h`, devarg `mu_sq_sn_guard`, on by default in the o3sn build) keeps it: a gap of up to 256 slots with
room is paid as before; a larger one, or one without room, is dropped by a **round**, in which every lane of the
group stops posting for about a burst, publishes its slot count and the row of its next SN, and each takes the
highest of both as the common starting point; and while its ring is more than half full a lane first **holds back**
until it has drained to half. The lanes share one word a group (the round asked for), read once a burst and written
only when a round is asked for.
- **The run:** 131 runs, 00:02-00:33, from the user's "Let's continue" (00:01) after their question what the
  synchronisation costs; nothing changed during the run, no firmware reset. Before it: the ring model (without the
  guard the group forwards nothing under overload, with it 98 % of the ring's rate in order at 2, 4 and 8 lanes; a
  first version without the hold-back carried 42 %) and a threaded stress test, clean under ThreadSanitizer.
- **Data:** [results/sn-guard-2026-12-01](results/sn-guard-2026-12-01/README.md); workbook
  [sn-guard-2026-12-01.xlsx](results/sn-guard-2026-12-01.xlsx).
- **Method:** finding 71's ring cases with the guard on and off (`mu_sq_sn_guard=0`). D: both lane cores stop
  polling for 1 ms every 2 s. O: fixed loads above the maximum. M: the strict maxima with the guard on. Forwarded =
  the port's TX rate, the mean of two runs.

| Forwarded, Mpps (guard on / off) | offered | mu_sq 1x2 | offered | sw-sq 1x2 |
|---|---|---|---|---|
| no work, 1 ms stalls every 2 s, at the maximum | 40.0 | 39.98 / 4.7 | 33.25 | 33.23 / 33.14 |
| the same at 0.9 of it | 36.0 | 35.98 / 35.84 | 29.75 | 29.73 / 29.69 |
| NAT, stalls, at the maximum | 26.0 | 25.99 / 25.97 | 22.75 | 22.74 / 22.74 |
| no work, 1.05 times the maximum | 42.0 | 39.74 / 39.93 | 34.75 | 32.47 / 32.70 |
| 1.1 times | 44.0 | 38.44 / 31.7 | 36.5 | 30.75 / 31.27 |
| 1.2 times | 48.0 | 34.35 / 0.01 | 39.75 | 29.16 / 29.77 |
| 1.35 times | 54.0 | 29.80 / 0.01 | 44.5 | 27.60 / 25.4 |
| NAT, 1.2 times | 31.0 | 25.33 / 25.35 | 27.25 | 21.3 / 21.6 |

- **The collapse is gone:** mu_sq at 40 Mpps reads 39.96, 40.0, 39.96, 40.0, 39.96 Mpps second by second through
  the stalls (without the guard 0, 0, 10.4, 0, 4.2), on 9.7 thousand empty slots a run instead of 218 million.
  Where nothing collapsed the guard is still the better recovery (3 thousand empty slots instead of 0.2-1.2
  million).
- **Order: 0 of the 32 fixed-rate runs with the guard are out of order, 8 of the 32 without it are** (a lane whose
  debt passes 2^20 slots takes its stream for a new one, alone).
- **No cost when nothing is wrong:** the maxima with the guard on are finding 71's within one step (mu_sq 40.0 /
  26.0 / 33.75, sw-sq 33.0 / 22.75 / 28.5), the cycles a packet equal, and the counters the same to the third digit
  (a mu_sq lane: 0.000 locked loads a packet, 0.305-0.314 ownership requests answered "modified in another core"
  against 0.306-0.310). The lanes write nothing shared in the steady state.
- **Open in this first version:** (1) it asks the ring for its room before every gap it pays, which costs 0.5 %
  (mu_sq) to 2 % (sw-sq) between 1.05 and 1.2 times the maximum, where no round is needed; (2) the lanes hold back
  one by one, so their slot counts drift apart and the rounds pad the difference: from 1.2 times mu_sq forwards
  34.3 and 29.8 Mpps where its cores would carry about 39.7; (3) a jump of more than 2^20 slots is still taken by
  a lane alone; (4) the number of rounds is not in this run's logs (the app printed that row only with its own
  guard; fixed after the run); (5) no idle pad: up to 721 packets left in the ring at the end of an overloaded
  run. The cost of a round itself is not measured.

### 73. A sw-sq pair's synchronisation, instruction by instruction: about 690 cycles a send pass on four shared words at every burst size (7 locked instructions, 3 loads that fetch a line from the other core, two lock releases that wait for what was written under the lock) and about 6 cycles a packet of plain code; RSS and mu_sq have none of it, and what a mu_sq lane pays over an RSS core is plain code (2026-12-02, offline, from finding 71's profiles)

- **Data:** [results/same-app-2026-12-01](results/same-app-2026-12-01/README.md) (`mechanisms.json`, harness
  `annotate_dbg.py`, `annotate_attr.py`, `annotate_byfn.py`, `annotate_buckets.py`); workbook
  [same-app-2026-12-01.xlsx](results/same-app-2026-12-01.xlsx), sheet "TX by mechanism".
- **Method:** no new run. The perf-annotate samples that finding 71 recorded at its 21 maxima for the send routines
  (`mlx5_tx_burst_none_empw` on the rings, `mlx5_tx_burst_none` on RSS) and for `mlx5_tx_handle_completion`, each
  instruction mapped to its source line through objects compiled again from the same source and flags with debug
  information (6,113 instructions compared with the recorded disassembly, none differs), then summed by mechanism.
  Cycles = share of the samples x cycles a packet a core; a send pass = one `rte_eth_tx_burst` (8.0 / 31.5 / 62.5
  packets at bursts of 8 / 32 / 64, from the PMD's claim counter). The sums equal finding 71's TX stage within 0.5
  cycles in the 19 usable profiles (mu_sq without work at bursts of 32 and 64 has none, its sampled run lost the ring).

| TX side, cycles a packet a core, burst 32 | RSS 1 core, NAT | mu_sq 1x2, NAT | sw-sq 1x2, NAT | sw-sq, LB | sw-sq, no work |
|---|---|---|---|---|---|
| building the WQE and closing the slot | 18.8 | 38.3 | 34.9 | 34.7 | 34.0 |
| completion request of the slot | 3.3 | 6.3 | 7.4 | 7.0 | 7.3 |
| the queue's own doorbell | 0.1 | 0.4 | - | - | - |
| placement by SN (`mlx5_tx_burst_mu_sn`) | - | 4.7 | 4.6 | 4.5 | 4.7 |
| completion pass without its lock | 2.8 | 2.5 | 1.9 | 1.5 | 1.7 |
| sw-sq: plain code of the sharing (claim, reap, gathering the done bits) | - | - | 6.2 | 6.4 | 6.2 |
| sw-sq: on the shared words, send side | - | - | 12.8 | 13.6 | 14.5 |
| sw-sq: on the shared words, completion pass | - | - | 9.0 | 8.6 | 8.6 |
| TX side | 25.0 | 52.1 | 76.7 | 76.3 | 77.2 |

| sw-sq 1x2, NAT: cycles a send pass | burst 8 | burst 32 | burst 64 |
|---|---|---|---|
| marking the slots done: `lock or` on the bitmap word(s) | 106 | 108 | 162 |
| doorbell lock: the test (a load of the lock word) | 38 | 31 | 16 |
| doorbell lock: taking it (`xchg`) | 18 | 17 | 15 |
| under the lock: walking the bitmap, clearing the bits (`lock and`), ringing, storing `head` | 72 | 73 | 59 |
| doorbell lock: releasing it (`xchg`) | 172 | 164 | 173 |
| re-check after the release (loads of `head` and its bitmap word) | 22 | 10 | 9 |
| completion pass: the lock's test (a load) | 108 | 136 | 117 |
| completion pass: taking the lock (`xchg`) | 19 | 22 | 25 |
| completion pass: releasing it (`xchg`) | 32 | 63 | 84 |
| completion pass: re-check after the release | 87 | 63 | 40 |
| **on the shared words, a send pass** | **674** | **686** | **699** |
| the same a packet | 84 | 21.8 | 11.2 |
| plain code of the sharing, a packet | 11.1 | 6.2 | 5.2 |
| sw-sq - mu_sq, TX side, a packet | 90.3 | 24.6 | 15.6 |
| locked instructions / loads answered "modified in another core", a send pass | 5.4 / 2.8 | 6.8 / 2.8 | 8.0 / 3.1 |

- **A fixed price per send pass.** The operations on the shared words cost 674-699 cycles a pass at bursts of 8,
  32 and 64 (735-748 without work), so a packet pays the pass divided by the burst: 84, 22 and 11 cycles. With the
  plain code of the sharing this is all of sw-sq's TX cost over a mu_sq lane (90 / 25 / 16 a packet; a mu_sq lane
  pays about 3 cycles more than a sw-sq lane in the code both run, not explained).
- **Three effects make the 690.** (1) A locked instruction makes the core finish every write it has started before
  it goes on: 15-25 cycles when the core owns the line (the two `xchg` that take the lock, right after the line was
  loaded; 16-18 in finding 66's calibration). A pass has 6.8 of them: about 115 cycles that a lane alone on the SQ
  would also pay. (2) A line the other core wrote last has to be fetched from that core's cache. The cleanest case is
  the lock's test at the start of the completion pass, which the other core released in between: 108-136 cycles a
  pass. The counters give 2.8-3.1 such loads a pass at every burst: about 380 cycles that exist only because a
  second core shares the SQ. (3) The release is a locked instruction too (since the missed-doorbell fix of finding
  46), so the core waits there until what it wrote under the lock has landed: 164-173 cycles a pass after the
  doorbell (the new `head`, the doorbell record, the device write; 0.55 doorbells are rung a pass), 32 / 63 / 84
  after the completion pass, growing with the share of passes that found a completion entry (1 in 16 / 4 / 2) and
  so with the store of `comp_head` into a line the other core reads every pass. Over a locked instruction's own
  cost that is about 190 cycles a pass. 115 + 380 + 190 = 685.
- **The cores do not wait for each other.** The lock is a try-lock and was found taken in 3-7.5 % of the attempts;
  nothing spins. The cost is the lines moving between the two caches and the locked instructions, in every pass,
  also when the cores never meet at the lock.
- **Alone against shared.** Of the 690, about 115 (the locked instructions) need no second core and about 380 (the
  fetched lines) need one; the 190 of the releases are probably the other core's doing too (the lines it read), not
  separated. The plain code (195 cycles a pass at bursts of 32) is paid alone. Finding 66 measured the split
  directly in claims mode: one sharer alone 203-362 cycles a pass over a plain SQ, two sharers 606-780.
- **RSS and mu_sq: no synchronisation in software.** 0.000 locked instructions a packet and no shared word in
  either. A mu_sq lane's 27 cycles over an RSS core on the TX side are plain code: building and closing the slot
  38.3 against 18.8 (the lane runs the multi-packet slot path for one packet a slot and keeps the diagnostic slot
  counters; a sw-sq lane runs the same code, 34.9), the completion request 6.3 against 3.3, the placement by SN
  4.7. The lanes' only cross-core traffic is the prefetchers' (0.31 ownership requests a packet answered "modified
  in another core", about 5 cycles, finding 67; a sw-sq lane has the same 0.29).
- **Not inherent in sharing an SQ, by the code (none of it measured):** the done bits are gathered in a loop over
  the claim's slots (4.5 cycles a packet; with stride placement they are a fixed pattern per word); every lane
  tries the completion lock in every send pass (284 cycles a pass) though a completion entry arrives for one pass
  in four at bursts of 32; the release waits because it is a locked instruction.
- **Limits:** the samples of the two lane cores are mixed; a sample can land on the neighbour of the instruction
  that waited (the rows are sums over source lines, the totals are exact); which loads fetched a line is known from
  the counters' averages, not per instruction; no run with one lane of the pair fed alone (stride placement needs
  both); all at the maxima, the cores full.

### 74. One flow on one ring of 2, 4 and 8 lanes: with 1 us of work it gets 1.98 / 3.94 / 7.87 RSS cores from mu_sq and 1.96 / 3.88 / 7.77 from sw-sq; without it the one ring's TX stops both at 43.5-44 Mpps with 4 lanes and at 41-41.5 with 8; sw-sq's lock is found taken 3-6 times as often at 8 cores as at 2, but its synchronisation stays 14-34 cycles a packet at every width in accumulate mode (1 % with 1 us of work) and 1000-1300 cycles a send pass in immediate mode, where the passes multiply it to 230-1220 a packet; latency is the same within 2 us (2026-12-02)

**The mu_sq 1x8 column was measured again the same evening (finding 75).** Its first run had the mbuf pools the
app derives, 8 x 65,535, and those, not the 8 lanes, held its ring at 34 Mpps without work and through NAT. The
column below is the same command line with `--pool-size 16383` (8 x 16,383, the amount sw-sq 1x8 has): 41 / 41.5 /
7.40 Mpps where the first run gave 34 / 34 / 7.40. The rows against the load (the ladders, up to 24 Mpps in all)
are still the first run's.

- **Data:** [results/lanes-scaling-2026-12-02](results/lanes-scaling-2026-12-02/README.md) (request and run card in
  `run-card.md`, harness `lanes.py`, `analyze_lanes.py`, `build_xlsx_lanes.py`), workbook
  [lanes-scaling-2026-12-02.xlsx](results/lanes-scaling-2026-12-02.xlsx).
- **Question** (the user): compare RSS 1 with mu_sq 1x2 / 1x4 / 1x8 and sw-sq 1x2 / 1x4 / 1x8 in maximum lossless
  throughput, latency and CPU a core; "I expect the synchronization cost to rise as more cores operate together".
- **Method:** finding 71's setup (the same app and PMD library on all cases, `MUSQ_BUILD=o3sn`, plain
  `responder_loop`, the PMD's recovery and guard, one flow of 16 connections = one SA, 128 B, bursts of 32,
  accumulate mode, 4096 slots a lane) at 1, 2, 4 and 8 cores. Strict maxima (3 of 3) without work, through NAT and
  with 1 us of work a packet; a ladder of 3 / 6 / 12 / 24 Mpps in all without work, two runs a point, in accumulate
  and in immediate mode. Order is a gate: 0 of the 249 judged runs were out of order. Synchronisation = sw-sq minus
  mu_sq at the same width and offered rate, in busy cycles a packet. 312 runs, 16:38-17:52, no firmware reset.

| Strict maximum, Mpps | RSS, 1 core | mu_sq 1x2 | mu_sq 1x4 | mu_sq 1x8 | sw-sq 1x2 | sw-sq 1x4 | sw-sq 1x8 |
|---|---|---|---|---|---|---|---|
| no work | 31.5 | 39.5 | 43.5 | 41 | 33.5 | 43.5 | 41 |
| - stopped by / CPU busy a core | cores / 100 % | cores / 99 % | ring's TX / 75 % | ring's TX / 52 % | cores / 99 % | ring's TX / 86 % | ring's TX / 59 % |
| - RTT p50 / p99, us | 13 / 17 | 38 / 69 | 151 / 212 | 244 / 326 | 23 / 49 | 217 / 276 | 240 / 327 |
| NAT | 16.3 | 26 | 44 | 41.5 | 22.75 | 43.5 | 41 |
| - stopped by / CPU busy a core | cores / 100 % | cores / 100 % | ring's TX / 96 % | ring's TX / 66 % | cores / 100 % | ring's TX / 99 % | ring's TX / 72 % |
| - RTT p50 / p99, us | 13 / 27 | 15 / 21 | 228 / 293 | 356 / 428 | 17 / 29 | 170 / 229 | 211 / 282 |
| 1 us of work | 0.94 | 1.86 | 3.70 | 7.40 | 1.84 | 3.65 | 7.30 |
| - times the RSS core (cores stop all) | 1 | 1.98 | 3.94 | 7.87 | 1.96 | 3.88 | 7.77 |
| - cycles a packet of a full core | 2529 | 2568 | 2577 | 2566 | 2592 | 2591 | 2589 |
| - RTT p50 / p99, us | 55 / 80 | 85 / 101 | 72 / 86 | 68 / 81 | 75 / 93 | 58 / 70 | 57 / 66 |

| sw-sq minus mu_sq, same width and offered rate | 2 cores | 4 cores | 8 cores |
|---|---|---|---|
| accumulate, busy cycles a packet: 12 Mpps in all | 14.1 | 20.7 | 33.9 |
| 24 Mpps in all | 18.4 | 22.5 | 19.4 |
| 1 us of work, the cores full (% of a packet) | 24.6 (0.96) | 20.9 (0.81) | 24.8 (0.97) |
| at the maximum where the cores limit both, no work / NAT | 21.6 / 24.2 | - | - |
| locked instructions / lines fetched from another core, a send pass | 6.9-7.4 / 2.5-3.3 | 7.3-7.9 / 2.6-3.0 | 7.9-9.0 / 2.7-3.8 |
| doorbell lock found taken: 12 / 24 Mpps in all / no-work maximum | 5 / 9 / 17 % | 9 / 24 / 41 % | 28 / 28 / 52 % |
| immediate, cycles of a pass that carried packets: 3 / 6 / 12 Mpps in all | 1013 / 1042 / 1101 | 1220 / 1107 / 1122 | 1206 / 1140 / 1274 |
| immediate, busy cycles a packet: 3 / 6 / 12 / 24 Mpps in all | 737 / 227 / 62 / 26 | 1221 / 773 / 237 / 84 | 1206 / 1135 / 832 / 247 |
| immediate, CPU busy a core, sw-sq (mu_sq), %: 3 / 6 / 12 / 24 | 86 (40) / 98 (70) / 95 (79) / 97 (84) | 60 (21) / 90 (41) / 95 (66) / 91 (69) | 30 (11) / 57 (21) / 92 (40) / 90 (59) |
| immediate, doorbell lock found taken: 12 / 24 Mpps in all | 21 / 13 % | 69 / 58 % | 87 / 85 % |

- **Throughput scales with the lanes only while the cores limit.** With 1 us of work a full core spends 2529
  cycles a packet on RSS, 2566-2577 on a mu_sq lane and 2589-2592 on a sw-sq lane at 2, 4 and 8 lanes alike, so the
  flow gets 0.98-0.99 of N RSS cores from mu_sq and 0.97-0.98 from sw-sq. Without work and through NAT the cores
  limit at 2 lanes only (finding 71's numbers within a step: sw-sq 0.85 / 0.875 of mu_sq); 4 lanes stop on the one
  ring's TX at 43.5-44 Mpps with the cores 75-99 % busy, and 8 lanes at 41-41.5 with the cores 52-72 % busy; mu_sq
  and sw-sq are within one search step of each other at both widths. More than 4 lanes on one ring buy nothing
  without heavy work, and 8 cores on one queue send 2-3 Mpps less than 4 on either design (not explained). The
  first run of mu_sq 1x8 stopped at 34 Mpps without work and through NAT: every ring here has 4096 slots a lane,
  so the 8-lane ring is 32768 slots deep and the app gave its 8 lcores 65,535 mbufs each, and finding 75 showed
  that those pools, not the lanes or the depth, held it there (findings 36 and 45 measured the same 34 with the
  same pools). With 1 us of work the pools change nothing: 7.40 both times, and the full cores forwarded 7.466 and
  7.467 Mpps.
- **The contention rises with the cores, the cost does not follow it.** The lock is found taken 3-6 times as often
  at 8 cores as at 2. In accumulate mode (a send pass per about 30 packets) the synchronisation is 14-34 cycles a
  packet at every width: 18 / 23 / 19 at 24 Mpps in all and 25 / 21 / 25 with the cores full under 1 us of work
  (flat), 14 / 21 / 34 at 12 Mpps in all (rising). A rise from 2 to 8 cores is at most 20 cycles a packet. A pass
  has 7 locked instructions at 2 cores and 8-9 at 8, and about 3 fetched lines at every width. The lock is a
  try-lock: a core that finds it taken leaves the doorbell to the holder and goes on.
- **The send passes multiply it, and a wider group makes more of them.** In immediate mode a sw-sq pass costs
  1000-1300 cycles more than a mu_sq pass at every width (10-15 % more at 4 and 8 cores than at 2), although the
  locks are found taken in up to 87 % of the attempts. A packet pays the pass divided by the packets it carries;
  at one total rate a core of a wider group receives fewer packets a pass, so the cost a packet at 12 Mpps in all
  is +62 / +237 / +832 cycles on 2 / 4 / 8 cores, and sw-sq's cores are 86-98 % busy from 1.5 Mpps a core on. This
  is the form in which the user's expectation holds (finding 45 saw +250-914 at 1x8 on the older build).
- **Where the ring limits, the synchronisation is CPU:** at 4 lanes without work both carry 43.5 Mpps, a sw-sq
  core with 190 busy cycles a packet and 86 % busy, a mu_sq core with 165 and 75 %. At 8 lanes both carry 41 (41
  and 41.5 through NAT): a sw-sq core with 277 busy cycles a packet and 59 % busy, a mu_sq core with 244 and 52 %
  (NAT, without the NF: 264 and 72 % at 41 Mpps against 230 and 66 % at 41.5): 31-33 cycles a packet at one
  rate, as at 12 Mpps in all (34).
- **Latency does not separate the designs.** Below the maximum mu_sq and sw-sq differ by at most 2 us at p50 and
  p99 at every width in both modes. In accumulate mode the RTT is the wait for the lane's 32 packets (p50 at 3 Mpps
  in all: RSS 9 us, 2 lanes 19-20, 4 lanes 38, 8 lanes 79-80; at 24 Mpps 9 / 11 / 13 / 18-20); in immediate mode
  all seven cases answer in 5-11 us p50 and 6-13 us p99. At a maximum set by the ring's TX the RTT is the full
  ring: 151-356 us p50.
- **Limits:** one flow on one ring, 128 B, bursts of 32, one session; one ring depth (4096 slots a lane); the
  mu_sq 1x8 maxima are the runs with `--pool-size 16383` (finding 75), not the first ones with the derived pools;
  the 8-core rows against the load still compare a mu_sq group of 524 K mbufs with a sw-sq group of 131 K (at 16
  Mpps the pool size did not change mu_sq's cycles in finding 75); at 3 and 6 Mpps in all the two runs of a ladder
  point differ by up to 23 cycles a packet in accumulate mode, so those points are not used for the 14-34; with 1 us of work the strict
  maxima are one search step apart, so the 1 % comes from what the full cores forwarded in the overloaded runs of
  the search (the planned reading from the busy cycles cannot resolve it: every pass carries packets); no maxima
  in immediate mode; the split by instruction at 4 and 8 lanes (finding 73's method) is not done, the profiles are
  kept.

### 75. One mu_sq ring of 8 lanes sends 41 Mpps, as sw-sq's 8 queues do, not 34: the 34 of findings 30, 36, 45 and 74 is the app's mbuf pools (a pool a lcore sized from the whole ring: 8 x 65,535 at 4096 slots a lane), not the lanes and not the ring's depth; with mu_sq's amount of mbufs in its one pool sw-sq sends 20.5 (2026-12-02)

- **Data:** [results/lanes8-pool-2026-12-02](results/lanes8-pool-2026-12-02/README.md) (request and run card in
  `run-card.md`, harness `pool8.py` over finding 74's `lanes.py`), workbook
  [lanes8-pool-2026-12-02.xlsx](results/lanes8-pool-2026-12-02.xlsx).
- **Question** (the user, on finding 74): "musq1x8 throughput drops while swsq1x8 gives better throughput". The
  8 lanes, the ring's depth, or the mbuf pools?
- **Method:** finding 74's `musq1x8` and `swsq1x8` command lines without work, only `--txd` and `--pool-size`
  changed: ring depth x pool size for mu_sq, and sw-sq with its own pool and with mu_sq's amount of mbufs. Strict
  maxima (3 of 3), one flow, 128 B, bursts of 32. 53 runs, 18:38-18:52, all in order; every run's DUT log checked
  for its pools.

| Case | Ring (`--txd`) | Pools | Mbufs in all | Max Mpps | CPU busy a core |
|---|---|---|---|---|---|
| mu_sq 1x8 (finding 74's point) | 32768 | derived: 8 x 65,535 | 524 K | 33.75 | 55 % |
| mu_sq 1x8 | 32768 | `--pool-size 16383`: 8 x 16,383 | 131 K | 41 | 52 % |
| mu_sq 1x8 | 8192 | derived: 8 x 16,383 | 131 K | 41 | 52 % |
| mu_sq 1x8 | 8192 | `--pool-size 65535`: 8 x 65,535 | 524 K | 33.5 | 55 % |
| sw-sq 1x8 (finding 74's point) | 32768 | derived: 1 x 131,071 | 131 K | 41 | 59 % |
| sw-sq 1x8 | 32768 | `--pool-size 524287`: 1 x 524,287 | 524 K | 20.5 | 49 % |

- **The pools, not the lanes and not the depth.** 41 Mpps with 16,383 mbufs a lcore at either depth, 33.5-33.75
  with 65,535 at either depth. Every maximum stops on refused sends with the cores 49-59 % busy: the NIC sends
  slower from the same queue when the packets lie in more memory (finding 33's "DMA working set"; the mechanism
  is not measured here either).
- **mu_sq 1x8 = sw-sq 1x8 = 41 Mpps at equal mbufs.** Finding 74's "sw-sq 1.21 times mu_sq at 8 lanes" and the
  same ratio in findings 33 (1.23 at 2x8) and 45 (1.22) compared 524 K or 1 M mbufs with 131 K. Given mu_sq's
  amount in its one pool, sw-sq sends half its rate (20.5) and collapses above it (5-14 Mpps forwarded at 21-25
  offered).
- **Where the pools come from.** Under the plain loop every mu_sq lcore gets a pool of its own sized from `--txd`
  as if one lane could hold the whole ring (`pool_size_for` in `src/bringup.cpp`), though a lane holds at most
  `--txd` / lanes. At 4096 slots a lane that is 2 x 16,383, 4 x 32,767 and 8 x 65,535 mbufs: the amount grows
  with the square of the lanes. sw-sq and the elastic loop size one pool for the group (finding 33's fix).
- **The earlier 8-lane mu_sq numbers carry it** (pools read from their DUT logs): finding 30's MUSQ2x8 at 23-25
  Mpps a ring (16 x 65,535), finding 36's 34 (8 x 65,535), finding 45's 34 (8 x 65,535), finding 74's 34.
  Finding 18's 42 Mpps on an 8192-slot ring of 8 lanes had 8 x 16,383. This settles finding 30's open point
  ("the 32768 descriptors or the 8 lanes": neither, the pools sized from the descriptors).
- **Through NAT and with 1 us of work (block E, asked for the same evening for finding 74's chart).** The deep
  ring with the small pools (`--txd 32768 --pool-size 16383`) through NAT: 41.5 Mpps, 3 of 3 (42 fails on refused
  sends, the cores 66 % busy), where the first run with 8 x 65,535 gave 34 and sw-sq 1x8 gives 41. With 1 us of
  work a packet: 7.40, as with the large pools, and the full cores forwarded 7.466 Mpps (7.467 then): the pools
  cost the cores nothing, only the NIC's sending. 20 runs, 19:34-19:39, all in order, the pools checked in every
  DUT log. Finding 74's mu_sq 1x8 column and chart now hold these points and the 41 without work.
- **Not changed, not done:** the app still sizes the pools so, and until `pool_size_for` counts `--txd` / lanes
  for a mu_sq lcore an 8-lane case needs `--pool-size`. Still open: 8 cores on one queue send 41 Mpps on both
  designs where 4 send 43.5-44 (smaller pools not tried); 2 and 4 lanes with other pools; why more mbufs slow
  the NIC. Finding 74's 8-core rows against the load (the ladders) were not repeated at equal pools (at 16 Mpps the
  four mu_sq variants of this test are within 14 busy cycles a packet, inside that load's run-to-run range).
- **Why more mbufs slow the NIC: not measured; what is known** (read-only checks after the run, same evening).
  It is the NIC's sending that slows, not the cores: every maximum fails on refused sends with the cores 51-59 %
  busy, and at 16 Mpps the four mu_sq variants cost the same (509-523 busy cycles a packet). A pool is a FIFO
  ring behind a 512-mbuf cache a core, so the packets pass through all of its mbufs in turn: 524 K mbufs of
  2,368 B are 1.24 GB, 131 K are 0.31 GB. Over the findings the step lies between 0.6 and 1.2 GB (fine: 131 K
  here, 2 x 131,071 in finding 33; slow: 524 K here, 2 x 262,143 in finding 33, 16 x 65,535 in finding 30).
  Two facts of danger51 make address translation the first candidate: the IOMMU translates the NIC's DMA
  (`iommu_group/type` of `0000:17:00.1` is `DMA-FQ`; the kernel has `CONFIG_INTEL_IOMMU_DEFAULT_ON=y` and the
  command line no `iommu` option; EAL selects IOVA mode VA), and the pools most likely lie on 2 MB pages (the
  EAL heap takes the smallest page size first, node 0 has 2048 of them and four of 1 GB; not checked in a
  running process). That is about 590 pages against 150 for the IOMMU's translation cache and for the NIC's own
  table of the registered memory. The CPU caches (24 MB of L3 a socket) are the weaker candidate: 0.3 GB is
  beyond them too, and the cores do not pay more. A test that would separate them: the 524 K cases with the
  pools on the 1 GB pages (`--eal-args`), then the IOMMU in passthrough (a reboot).

### 76. A sw-sq doorbell lock that every queue waits on gives the same maxima as today's try-lock at 2, 4 and 8 lanes (33.0 / 43.5 / 41 against 33.25 / 43.5 / 41 Mpps without work, equal with 1 us of work) and the same latency and CPU in accumulate mode, but costs +4 % CPU a packet at 4 lanes and +11 % at 8 at the ring's limit, keeps every core 97-100 % busy at any load in immediate mode with 4 or 8 lanes (+3 us RTT at 8), and fails at 8 lanes unless the lock's holder also completes (2026-12-02)

- **Data:** [results/swsq-wait-2026-12-02](results/swsq-wait-2026-12-02/README.md) (request, run card and the record
  of the run in `run-card.md`, harness `wait.py` over finding 74's `lanes.py`), workbook
  [swsq-wait-2026-12-02.xlsx](results/swsq-wait-2026-12-02.xlsx).
- **Question** (the user): a sw-sq stride variant that "waits on the doorbell lock. It continues posting new WQEs
  only after submitting the previous with their doorbell", against today's stride. It is the first of two new
  software designs; the second (an extra core that only rings the doorbells) is not built yet.
- **The two locks.** Today's (`MLX5_SW_SQ_LOCK 0`, `MUSQ_BUILD=o3sn`): a queue that finds the lock taken leaves its
  slots to the holder, which re-checks the bitmap after its unlock (finding 46). The waiting lock (`MLX5_SW_SQ_LOCK
  2`, `MUSQ_BUILD=o3snlk2`): a ticket lock; a queue waits for its turn, rings every written slot up to the first one
  a neighbour has not written, unlocks with a plain store and returns. It waits for the lock, not for its
  neighbours' slots (the user's choice). The code is the variant written on 2026-11-21, carried over to the PMD of
  the private copy; everything else of the library, the app, the command lines and the traffic is the same.
- **Method:** finding 74's: one flow (one SA, 16 connections, 128 B), one ring of 2, 4 and 8 lanes, 4096 slots a
  lane, one pool a group of 32,767 / 65,535 / 131,071 mbufs, bursts of 32, the plain `responder_loop` with the PMD's
  recovery. Strict maxima (3 of 3) without work, through NAT and with 1 us of work; a load ladder of 3, 6, 12 and 24
  Mpps in accumulate and in immediate mode, two runs a point; the ladder once more on builds that time the lock
  (`o3snlk0s`, `o3snlk2s`). 326 runs, 20:59-22:19; no run repeated, no firmware reset. Every DUT log was checked for
  the lock's name and the pools. mu_sq was not run: its column is quoted from findings 74 and 75 of the same day.
- **Order:** 0 of 326 runs had a response out of order; no late, foreign or rebased packet in any passing run.

| Work | Lanes | Today's lock, Mpps | Waiting lock, Mpps | mu_sq (quoted) | Limit | CPU busy a core: today's / waiting | Busy cycles a packet: today's / waiting |
|---|---|---|---|---|---|---|---|
| none | 2 | 33.25 | 33.0 | 39.5 | cores | 98.5 / 98.4 % | 141.9 / 142.8 |
| none | 4 | 43.5 | 43.5 | 43.5 | ring's TX | 86.1 / 89.6 % | 189.5 / 197.4 |
| none | 8 | 41 | 41 | 41 | ring's TX | 58.9 / 65.5 % | 275.1 / 306.2 |
| NAT | 2 | 22.75 | 22.75 | 26 | cores | 99.7 / 99.8 % | 151.2 / 150.7 |
| NAT | 4 | 44 | 43.5 | 44 | ring's TX, cores full too | 98.5 / 99.4 % | 156.1 / 159.9 |
| NAT | 8 | 41.5 | 41 | 41.5 | ring's TX | 73.0 / 78.2 % | 265.0 / 294.3 |
| 1 us | 2 | 1.84 | 1.84 | 1.86 | cores | 100 / 100 % | - |
| 1 us | 4 | 3.65 | 3.65 | 3.70 | cores | 100 / 100 % | - |
| 1 us | 8 | 7.30 | 7.30 | 7.40 | cores | 100 / 100 % | - |

- **The maxima are the same.** Six of nine are equal and three are one search step lower with the waiting lock
  (0.25 Mpps at 2 lanes, 0.5 at 4 and 8). The control repeats finding 74's sw-sq maxima within one step.
- **The waiting lock does not close the gap to mu_sq.** Where the cores limit (2 lanes) it costs what today's lock
  costs (142.8 against 141.9 busy cycles a packet without work, 150.7 against 151.2 through NAT), and mu_sq sends
  39.5 and 26 Mpps there. A send pass has one to two fewer locked instructions (no locked unlock, no re-check); it
  does not show as cycles at any width.
- **Where the ring's TX limits it costs more CPU as the lanes grow:** +8 busy cycles a packet at 4 lanes without
  work (+4 %) and +31 at 8 (+11 %, 65.5 against 58.9 % busy); through NAT +4 and +29. At the 8-lane maximum 65 %
  of the send passes waited for the lock, where 0.49 attempts a send pass find today's lock taken and go on.
- **Accumulate mode below the maximum: no difference at 2 and 4 lanes** (-5 to +10 cycles a packet, either sign,
  at most 1.7 %), +7 to +11 cycles a packet at 8 lanes at 12 and 24 Mpps (about 2 %). RTT p50 and p99 are within
  1 us at every point, CPU within 1.1 points. 0.3-14 % of the send passes waited at 2 lanes, 1-34 % at 4, 4-42 %
  at 8; those that waited did so 480-1435 cycles on average.
- **Immediate mode at 4 and 8 lanes: the waiting lock is saturated at every load tested.**

| Lanes | Offered, Mpps | CPU busy a core: today's / waiting | Packets a send pass | Send passes a second, all lanes, M | RTT p50 / p99, us: today's, waiting |
|---|---|---|---|---|---|
| 2 | 3 | 86 / 78 % | 1.3 / 1.3 | 2.4 / 2.4 | 6 / 7, 6 / 7 |
| 2 | 24 | 97 / 96 % | 20.0 / 19.1 | 1.2 / 1.3 | 10 / 12, 10 / 12 |
| 4 | 3 | 58 / 98 % | 1.0 / 1.4 | 3.0 / 2.1 | 6 / 7, 7 / 8 |
| 4 | 24 | 90 / 97 % | 7.7 / 10.6 | 3.1 / 2.3 | 10 / 12, 10 / 12 |
| 8 | 3 | 30 / 100 % | 1.0 / 1.5 | 3.0 / 1.9 | 6 / 7, 9 / 10 |
| 8 | 6 | 57 / 100 % | 1.0 / 3.3 | 6.0 / 1.8 | 6 / 8, 10 / 11 |
| 8 | 12 | 91 / 100 % | 1.4 / 6.5 | 8.9 / 1.9 | 8 / 10, 11 / 13 |
| 8 | 24 | 90 / 100 % | 3.2 / 12.4 | 7.6 / 1.9 | 10 / 13, 13 / 16 |

  - The lock makes about 2 million turns a second (1.8-2.3) whatever the load, every send pass waits (mean wait
    6,300-11,100 cycles at 8 lanes, 1,400-3,000 at 4), and the cores are 97-100 % busy from 3 Mpps on, where
    today's lock leaves them 58 % (4 lanes) and 30 % (8 lanes) busy.
  - It does not empty at low load: at 8 lanes a turn round the queue takes about 4 us and at 3 Mpps a lane gets a
    packet every 2.7 us, so a lane that returns from its turn finds a packet and queues again. A turn costs about
    1,200 cycles at 8 lanes; the walk holds the lock 420-500 of them and a completion pass 40-60, the rest is the
    hand-over between cores (derived, not measured).
  - Latency: +3 us at p50 and p99 at 8 lanes, 0-1 us at 4, nothing at 2. All points were lossless and in order on
    both locks: the waiting lock packs more packets into a pass as the load grows. At 2 lanes the waiting lock is
    level or slightly cheaper.
- **The waiting lock needs a completion rule of its own.** As written, its completion pass only tried the lock. A
  ticket lock is free only while no queue holds it or waits for it, so in the first smoke at 8 lanes in immediate
  mode (16 Mpps) 99.6 % of the passes found it taken: one completion pass ran per 256 send passes, the ring filled
  with slots nobody had completed, 17,652 claims were refused and the run failed on refused sends and late drops,
  where today's lock passed. The user chose "the holder completes" (`MLX5_SW_SQ_COMP_OWED`, default on for variant
  2): a pass that found the lock taken is made by the same queue under its next doorbell turn, before the unlock.
  With it the point is lossless with no refused claim, and at the maxima a queue makes one completion pass a send
  pass (11 / 43 / 61 % of them under a doorbell turn at 2 / 4 / 8 lanes), where today's lock makes 0.91 / 0.62 /
  0.54. The protocol model strands nothing with the rule (2, 8 and 16 lanes); on a tight ring it refused 20,912
  claims against 3.9 million without it. All numbers above are with the rule.
- **Deviations:** the PMD changed during the campaign (the completion rule, on the user's decision of 20:55; the
  card had "harness only"); the control's TX and RX burst routines, completion pass and skip are the same object
  code as the library finding 74 ran. The block on the timing builds was added to the plan. The card expected two
  or three gated firmware resets and none was needed (a sw-sq start takes about 17 SQ numbers).
- **Not changed, not done:** the installed libraries of prom-dpdk are untouched; the variants exist only in the
  private copy (`scripts/build_prom_o3.sh o3snlk<L>[s]-ppw1`). Not done: the immediate-mode maxima; the split of
  the +31 cycles a packet at 8 lanes by instruction from the profiles in `raw/` (finding 73's method); why the
  waiting lock's walk holds the lock longer at low load (221 against 107 cycles at 2 lanes, 3 Mpps); mu_sq and RSS
  on the same evening. The second design, a core that only rings the doorbells, would be variant 4 of the same
  scheme.

## Design constraints agreed

Agreed in early October 2026 for 32-packet slots. The first one still holds for every fix. The other two were never
implemented: 1-packet slots (finding 5) removed the drift they address. One relaxation was agreed on 2026-11-21: an
idle lane may read its siblings' published positions, on an idle tick only (the idle pad of finding 47b).

- Any fix must not add cross-core memory traffic: no reading of sibling lanes'
  indices or counters, no group-shared counters in the hot path.
- Proposed lane-local fix in the PMD (not implemented): split time into epochs
  on the common TSC grid (for example 100 µs); between epoch boundaries close
  only full slots; at each boundary close the partial slot and post NOP slots
  until the lane's slot count equals `floor(packets / 32) + epoch`. Every lane
  computes the same target from its own packet count, which round-robin steering
  keeps equal, so skew stays within about one round. Costs up to one partial and
  a few NOP slots per lane per epoch; needs balanced steering; the app cannot
  post NOP slots, so it has to live in the PMD.
- App-only mitigation: reset `prev_drain` on every flush, so the timer fires
  only after a real traffic pause. Continuous traffic then produces only full
  slots. It does not bound skew from real idle gaps.

## Next steps

The open work is in [action-items.md](action-items.md): its items, their order, and a table that says where every
open point of the findings went.

### As of 2026-10-09 (history)

Kept for the record. Point 1 was done many times since; points 2 and 6 became action item M10 and S4, point 7 is
part of M10; points 3, 4 and 5 were never done and are left open.

Open:

1. **Restore the host state** (table at the top) on both hosts after the
   2026-10-08 reboot, including `kernel.numa_balancing=0`.
2. **TX-only ceilings on the mu_sq host**, so that RX and the CPU do not limit:
   one plain SQ at one packet per WQE, one core driving 2 lanes (both versions
   of finding 11), two cores with one lane each, two plain SQs. If the first
   three stop near 35 Mpps, the limit is the NIC's rate for one SQ. Needs the
   requester role to be allowed with mu_sq and `--tx-lanes` (today it insists
   on `--doca-mode none --musq-group 0`) and to run on danger51 against the
   prom-dpdk PMD, to a dummy destination MAC.
3. **A completion probe that finds the real completion point** (search between
   the last request found not done and the oldest; finding 10), so a full ring
   no longer costs four passes per burst and the ceiling measured is the NIC's.
4. **Same total load, both layouts**: one core x 2 lanes at 22 to 24 Mpps
   against two cores at 11 to 12 Mpps each; compare ring use and cycles per
   packet. A deeper ring with two cores at equal load would point at the cores.
5. **Diagnostic doorbell lock**: a spinlock around the doorbell behind a
   devarg, to see whether the 35 Mpps ceiling moves.
6. At 36 Mpps, lane offset per epoch and refusals per lane (both rings full
   with no offset = the NIC is the limit; one lane lagging = lanes starve each
   other). Vary `--tx-burst` (16, 64) and the frame size at the ceiling: a
   per-WQE limit does not move with the burst size, a per-doorbell one does.
7. **SEND WQEs in the 1-packet slots** (`--devargs txq_mpw_en=0` on top of the
   usual mu_sq command; README, "One packet per WQE"). Until now a 1-packet
   slot was always an Enhanced-MPW WQE with one data segment. Implemented
   2026-10-08; the user ran it that day, the result is not recorded here:
   the burst routine built without eMPW now builds its mu_sq doorbell with
   `mlx5_tx_mu_db_value`, so a lane announces its whole row as the eMPW routine
   does; before, it announced one past its own last WQE. The SQ is then created
   with `allow_multi_pkt_send_wqe` = 0; no earlier note records a mu_sq group
   created that way. Check the startup line `TX burst mode: No MPW`, then compare the
   2-lane ceiling (35.2 Mpps with eMPW slots, finding 6) and cycles per packet.
   Installed in `install-o2-nometa-ppw1` only; the previous PMD is
   `librte_net_mlx5.so.26.0.bak-before-send-db` next to it.

Still open from earlier:

- The first run after a responder start sometimes stays in the full-ring regime
  (finding 10); what makes it stick is not known.
- The `prev_drain` reset in the responder and the PMD epoch padding (findings 3
  and 4, "Design constraints agreed") are not implemented; they matter for
  32-packet slots.
- Order is lost with 32-packet slots, after a refusal, and with two flows in
  one group (finding 9).
- **Restart the responder before every measurement**: a lane offset only resets
  when the queues are recreated.

Done: the drain-timer test (finding 4, 2026-10-02).
