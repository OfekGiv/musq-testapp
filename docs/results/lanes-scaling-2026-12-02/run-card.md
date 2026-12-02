# Test request and run card: one flow on RSS 1 and on one ring of 2, 4 and 8 lanes, mu_sq and sw-sq (2026-12-02)

Shown to the user before any host is touched; the run starts on their "go". The request: "Lets now compare RSS1,
{MUSQ1x2,MUSQ1x4,MUSQ1x8},{SWSQ1x2,SWSQ1x4,SWSQ1x8}. I expect the synchronization cost to rise as more cores operate
together. I am interested in max lossless throughput, latency, per cpu usage".

## The request in the template (A-H)

**A. Purpose and control**
- Question: what does one flow get from an RSS core and from one ring of 2, 4 and 8 lanes, on mu_sq and on sw-sq
  (maximum lossless rate in order, latency, CPU per core), and does sw-sq's synchronisation cost grow with the
  number of cores that share the queue?
- Decision it informs: none named.
- Mode: full run. Confirm before run: yes. Time budget: about 1 h 30 (host restore and sync 10 min, 298 runs at
  15.5 s = 77 min).
- Stop and ask if: the smoke fails on a condition of this card; a ring run is out of order; a harness bug would
  change results; a host problem; anything outside this card.
- Allowed changes: harness only. Nothing in `src/` or in a PMD tree; no rebuild on danger51 (both o3sn binaries are
  newer than `src/`).
- Firmware reset: gated (only when the SQN guard needs one, no VF, michlpd runs nothing on the NIC). The SQ numbers
  restarted at the boot of 13:45; finding 71's 215 runs needed none.
- Host restore: yes, from the host-state table (both hosts were rebooted at 13:45 and have lost all of it).

**B. Cases** (DUT danger51, `MUSQ_BUILD=o3sn` for all seven, the plain `responder_loop`, main lcore 18, 1 packet a
WQE, accumulate mode, `--rxd 1024`, RX and TX burst 32)

| id | design | layout | lcores | what selects it (NIC steering and PMD layout only) |
|---|---|---|---|---|
| rss1 | RSS | 1 core | 20 | `--doca-mode none --musq-group 0 --txd 4096` |
| musq1x2 | mu_sq | 1 group x 2 lanes | 20,22 | `--doca-mode esp_rr --musq-groups 1 --txd 8192 --devargs mu_sq_comp_n=128 --esp-decap nic --sn-recovery pmd --sn-source pmd` |
| musq1x4 | mu_sq | 1 x 4 | 20,22,24,26 | the same with `--txd 16384` |
| musq1x8 | mu_sq | 1 x 8 | 14,16,20,22,24,26,28,30 | the same with `--txd 32768` |
| swsq1x2 / 1x4 / 1x8 | sw-sq, stride | 1 x 2 / 4 / 8 | as mu_sq | the mu_sq line with `--sw-sq N --sw-sq-stride` |

- The ring's depth is 4096 slots a lane at every width. The PMD's overload guard is on (its default).
- Work: `w0` = `--work header` with 0 us (the template's default: none); `nat` = `--nf nat` with the 8-destination
  table of findings 38-73 and `--work header`. NAT is my addition to the request (finding 71's second work).
  `w1` = 1 us of work a packet: the DUT line of `w0`, the requester adds `--service-time fixed:1000` (the user,
  16:40: "A 1 us work level - also run this").
- Fairness: per flow (RSS gives the flow one core, a ring N); every table also shows Mpps a core.

**C. Traffic** (requester danger50, 8 lcores, 128 B at the application, one flow of 16 connections,
`--sport 1025-1040`, `--rx-steer rss`, warm-up 1 s + 7 s): rss1 plain UDP from 1.1.1.1; the rings the same packet
inside ESP by the requester's NIC, one SA, 162 B on the wire (the template's rule). The NIC deals the SA's packets to
the ring's lanes in turn: every lane gets 1/N.

**D. Load schedule**
- **M, strict maxima:** the 7 cases x no work, NAT (14 searches): resolution 0.5 at >= 40 Mpps, 0.25 at >= 20, 0.1
  below; ladder 4 x; 3 of 3. At each maximum two counter runs (`perf stat` over the whole run) and one `perf record`
  run (not judged).
- **W, strict maxima with 1 us of work:** the 7 cases (7 searches), the same procedure, resolution about 1 % of
  the rate (0.01 below 1.5 Mpps, 0.02 below 3, 0.05 below 6, 0.1 above). The only work at which the cores limit at
  8 lanes.
- **L, the load ladder:** every case at 3, 6, 12 and 24 Mpps in all, no work, two runs a point (one per counter
  set); all cases at one rate, then the next. It gives latency and CPU against the load, and the cost of a packet
  at an equal load a core: 3 Mpps a core is rss1 at 3, 1x2 at 6, 1x4 at 12 and 1x8 at 24.

**E. Verdict:** the steady 1 s windows: TX refused, RX missed or NIC discards (> 2), late drops (> 2, the PMD's
count), GEN (offered < 98 %); a run with any response out of order fails (ORDER). Isolated failure in L: rerun once.

**F. Recorded:** the defaults, and
- latency: the requester's RTT of every matched response: min, mean, p50, p90, p99, p99.9, p99.99, max;
- CPU: each core's busy share and its cycles a packet (busy cycles / packets), and Mpps a core;
- synchronisation: the shared SQ's counters (packets a send pass, doorbell and completion lock found busy), locked
  loads, HITM loads and ownership requests answered "modified in another core", a packet and a send pass; the
  profile at each maximum (for the split by mechanism of finding 73, offline);
- order: the requester's per-connection check and the PMD's counters (empty slots, late, foreign, rebases).

**G. Display:** workbook `docs/results/lanes-scaling-2026-12-02.xlsx` (Summary, Maxima, Latency, CPU, Ladder, Sync
cost, Runs; values only, native charts, a unique marker per line; RSS aqua, mu_sq blue, sw-sq orange):
- bar; x: case; y: max lossless Mpps; one group per work; labels: value and what limits
- line; x: lanes (1, 2, 4, 8); y: max lossless Mpps; series: design
- bar; x: case; y: CPU busy per core at the maximum
- line; x: lanes; y: cycles a packet a core at 3 Mpps a core; series: design; and sw-sq minus mu_sq a send pass
- line; x: offered Mpps; y: RTT p50 and p99; series: case
- line; x: offered Mpps; y: CPU busy a core; series: case
Chat summary: one table and 3-5 bullets. Compared against findings 66 and 71.

**H. Write-up:** `docs/results/lanes-scaling-2026-12-02/` (README, raw/, harness/), finding 74, memory. No commit.

## Run card

1. **Cases.** 28 command-line pairs in `dry.txt` (`harness/lanes.py dry`: the 21 of M and W and the 7 of the
   optional block I): 56 of 56 `--dry-run` rc 0. The DUT lines
   (no work; NAT puts `--nf nat --nf-pop-file docs/results/heavy1-nat-2026-11-13/nat-table.dst` before
   `--work header`):

   ```
   rss1     MUSQ_BUILD=o3sn scripts/run.sh --stats-interval 1 --stats-csv <csv> --main-lcore 18 --lcores 20 --doca-mode none --musq-group 0 --txd 4096 --pkts-per-wqe 1 --rxd 1024 --rx-burst 32 --tx-burst 32 --work header
   musq1x2  MUSQ_BUILD=o3sn scripts/run.sh --stats-interval 1 --stats-csv <csv> --main-lcore 18 --lcores 20,22 --doca-mode esp_rr --musq-groups 1 --pkts-per-wqe 1 --rxd 1024 --txd 8192 --devargs mu_sq_comp_n=128 --esp-decap nic --rx-burst 32 --tx-burst 32 --sn-recovery pmd --sn-source pmd --work header
   musq1x4  ... --lcores 20,22,24,26 ... --txd 16384 ...
   musq1x8  ... --lcores 14,16,20,22,24,26,28,30 ... --txd 32768 ...
   swsq1xN  the musq1xN line with --sw-sq N --sw-sq-stride after --esp-decap nic
   ```

   The PMD's devargs as resolved: mu_sq `mu_sq_log_grp_size=1|2|3,mu_sq_sn=1,mu_sq_sn_mac=1,mu_sq_comp_n=128`;
   sw-sq `sw_sq_log_grp_size=1|2|3,sw_sq_stride=1,mu_sq_sn=1,mu_sq_sn_mac=1,mu_sq_comp_n=128`. The requester lines
   (`--rps` = the rate / 8):

   ```
   rss1   scripts/run.sh --role requester --lcores 2,4,6,8,10,12,14,16 --doca-mode none --musq-group 0 --traffic udp --rx-steer rss --src-ips 1.1.1.1 (x8) --frame-size 128 --dst-ip 2.2.2.2 --sport 1025-1040 --dport 12345 --rxd 8192 --rx-burst 512 --tx-burst 512 --warmup 1 --duration 7 --rps <R>
   rings  scripts/run.sh --role requester --lcores 2,4,6,8,10,12,14,16 --doca-mode none --musq-group 0 --traffic esp --esp-encap hw --src-ips 1.1.1.1 --frame-size 162 --dst-ip 2.2.2.2 --sport 1025-1040 --dport 12345 --rx-steer rss --devargs mprq_en=1,rxqs_min_mprq=1 --rxd 8192 --rx-burst 512 --tx-burst 512 --warmup 1 --duration 7 --rps <R>
   ```

2. **Schedule** (`harness/lanes.py plan`): smoke 11 runs; M 14 searches, about 154 runs, 40 min; W 7 searches,
   about 77 runs, 20 min; L 56 runs, 14 min; in all about 298 runs, 77 min; no run starts after start + 2 h. Block W
   starts from 0.95 Mpps (rss1), 1.86 / 3.7 / 7.4 (mu_sq) and 1.84 / 3.65 / 7.3 (sw-sq). The searches start from finding 71's maxima at
   2 lanes (rss1 31.5 / 16.4, mu_sq 40.0 / 26.0, sw-sq 33.25 / 22.75) and from 42 (4 lanes), 34 (mu_sq, 8 lanes) and
   41 (sw-sq, 8 lanes), the one ring's TX rates of findings 39 and 45.
3. **Verdict.** As E.
4. **Checks first.**
   - Preflight (16:23, read only): nobody on either host, no `musq-testapp`, no VF, nothing of michlpd; the firmware
     healthy; both o3sn binaries current. To do after "go":
     - host restore on both hosts: 1 GB hugepages and mounts, pause frames off, the machine-check poll off
       (`scripts/setup_hugepages_pause.sh danger51 danger50`), `numa_balancing` 0, the performance governor on the
       lane and generator CPUs, the mlx5 IRQs off danger51's even CPUs, swappiness 0 and RT throttling off;
     - sync of danger50 (`scripts/remote_build.sh danger50 /opt/mellanox/dpdk dpdk/pmds-26.1`): its `src/stats.cpp`
       is one print fix behind danger51's; the requester's code is the same;
     - the preflight again: it must report both hosts ready.
   - Smoke (every case without work at 2 Mpps a core, rss1 at 3; musq1x8 and swsq1x4 through NAT; rss1 and
     swsq1x8 with 1 us of work at 0.5 Mpps a core, where the DUT must report 2395 cycles of work a packet within
     3 %; stops at the first failure): lossless and in order; all N cores receive, the lanes' shares within 1 %; the requester matches
     its requests and prints its RTT table; `perf stat` counts all the time; NF without misses; no case runs the
     elastic loop; the DUT log says that the PMD reads the SN and places by it; the PMD counts no late, foreign or
     rebased packet and under 5000 empty slots; sw-sq reports its shared-SQ counters.
5. **Outputs.** As G and H; `runs.csv`, `points.csv`, `raw/`.
6. **Deviations from the template, and what to expect.**
   - a. The build is o3sn and the rings run the plain loop with the PMD's recovery and guard (the decisions of
     2026-12-01), not the template's o3. rss1's binary is the no-DOCA build of the same source.
   - b. **At 4 and 8 lanes the one ring's TX rate is expected to limit before the cores** (about 42 Mpps, a mu_sq
     ring of 8 lanes about 34: findings 39 and 45). Where it does, the synchronisation cost shows as CPU a core and
     not as Mpps; block L measures it at equal load a core, and the verdict and the busy share say what limited.
   - c. Latency is the requester's RTT in accumulate mode, the mode of the throughput runs: a response waits until
     its lane has 32 packets to send (or 100 us). At low load a lane that is most of the RTT, and it grows with the
     lanes at one total rate (3 Mpps over 8 lanes: 85 us to fill a burst).
   - d. NAT is my addition; it looks up one warm entry of an 8-destination table.
   - e. mu_sq without `--db-wqes 128` (the like-for-like setting since finding 68).
   - f. The 8-lane cases add CPUs 14 and 16 (same NUMA node as the others).
   - g. The `perf record` run at each maximum is not judged (perf's start stalls the lane cores, finding 66).
   - h. Block W searches finer than the template's 0.1 Mpps (about 1 % of the rate): its maxima are 1-8 Mpps. With
     1 us of work the synchronisation is 1-2 % of a packet's cost, so it is read from the cores' cycles a packet
     (busy cycles less the work's), not from the Mpps.
   - i. Optional, only on the user's word: block I, the ladder of L with `--tx-mode immediate` on the DUT (a send
     pass per RX burst instead of per 32 packets): +56 runs, 14 min.

## Agreed and done during the run

- **The go.** The user, 16:33: "go with m,w,l and i": blocks M, W, L and the optional block I (the ladder in
  immediate mode, deviation i). Before it they had added the 1 us work level (block W) and asked what the
  immediate-mode ladder was.
- **Before the run (16:33-16:38).** The IRQ affinities of danger51 saved (`irq-affinity-danger51-before.txt`), the
  host state restored on both hosts, danger50 synced, the preflight: both hosts ready (the two o3el builds, which
  no case uses, are reported stale and ignored).
- **Smoke: 11 of 11** (16:34-16:37). It stopped once at its 10th run, `rss1` with 1 us of work, on a check of the
  harness that was wrong: `lanes.py` applied the condition "NF without misses" to every work but `w0`, and the 1 us
  case has no NF. The run itself was lossless and in order. The check now applies to the NAT runs only, as the card
  says; the ten finished runs were kept and the eleventh run made. No number changed.
- **The run: 16:38-17:52,** 312 runs (137 of the searches, 42 counter runs, 21 sampled runs, 56 + 56 ladder runs)
  where the card estimated 354 with block I. No run was repeated (all 112 ladder runs passed), no firmware reset
  (SQ numbers at 0x14ff at the start), no stop. MSR 0x1A4 was restored on the lane CPUs; nothing was left running
  on either host.
- **Order:** 0 of the 249 judged runs, and 0 of all 323, had a response out of order; the PMD counted no late,
  foreign or rebased packet in any passing run.
- **Deviations in the analysis (no run involved):**
  - Block W's planned reading does not resolve the synchronisation. With 1 us of work every pass carries packets,
    so the busy share is 100 % at any rate near the maximum and the busy cycles a packet are only the clock over the
    rate: their difference between the designs is one search step (28-35 cycles). The write-up uses what the full
    cores forwarded in the overloaded runs of the same searches instead (`analyze_lanes.py`, table "saturated").
  - In accumulate mode the ladder points at 3 and 6 Mpps in all repeat too loosely for a difference of 20 cycles
    (the two runs of a ring point differ by up to 23 cycles a packet, of rss1 by 57); the conclusion uses 12 and
    24 Mpps, the tables show all four with the range.
  - In immediate mode the two designs' RX bursts differ in size, so a pass is compared as busy cycles a packet x
    packets an RX burst, not as the difference a packet x sw-sq's packets a pass.
  - 5 of the 42 counter runs at the maxima lost packets (rss1 and mu_sq 1x8 without work and mu_sq 1x8 through
    NAT, set B; sw-sq 1x2 without work, both sets); their counters are used.
- **Not done:** the split of the synchronisation by instruction at 4 and 8 lanes from the recorded profiles (F's
  "offline"); the profiles are in `raw/`.
- **What the card expected and what came:** the ring's TX limited at 4 and 8 lanes without work and through NAT
  (deviation b) at 43.5-44, 34 (mu_sq, 8 lanes) and 41 Mpps (sw-sq, 8 lanes); with 1 us of work the cores limited
  at every width.
