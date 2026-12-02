# musq-testapp

Receive-then-send-back DPDK test application for the mu_sq ("PROM", multi-user
send queue) feature of the mlx5 PMD fork in `/homes/ofekdg/prom-dpdk` and its
DOCA Flow steering pipelines. It replaces the modified `examples/l3fwd` used so
far: every packet received on the single port is sent back on the same port,
after an optional, configurable amount of mock per-packet work that emulates
core busyness.

Modelled on korba's responder (`/homes/ofekdg/korba/src/responder.cpp`):
command-line configuration, DPDK port counters + xstats and per-core CPU
busy/idle reported every interval and at exit.

Setup: DUT `danger51`, NIC `0000:17:00.1` (ConnectX-9, NUMA 0 = even CPUs).
Traffic generator: TRex on `danger50` (profiles in `/homes/ofekdg/trex_scripts/`).

## Build

Prerequisites: a prom-dpdk **shared-library** build that was `ninja install`ed
(default `build-o2-nometa` / `install-o2-nometa`), which also produced the DOCA
pipelines SDK static library `<build>/doca_pipelines_sdk/libdoca_pipelines_meta_rr.a`.
`fmt` comes from the system; `cxxopts` is vendored in `third_party/`.

```sh
meson setup build -Dpkg_config_path=/homes/ofekdg/prom-dpdk/install-o2-nometa/lib/x86_64-linux-gnu/pkgconfig
ninja -C build
# second build WITHOUT the DOCA libraries, required for --doca-mode none (plain RSS)
meson setup build-nodoca -Denable_doca=disabled -Dpkg_config_path=/homes/ofekdg/prom-dpdk/install-o2-nometa/lib/x86_64-linux-gnu/pkgconfig
ninja -C build-nodoca
```

Why two builds: with the DOCA libraries loaded into the process, the mlx5 PMD
delivers nothing to the RX queues in plain (non-DOCA) mode -- packets show up in
`rx_phy_packets` / `rx_unicast_packets` but never in a queue -- even though no
DOCA API is called (verified 2026-09-25 against testpmd from the same tree and
against a no-DOCA build of this app, which both receive everything). The DOCA
build therefore refuses `--doca-mode none`, and `scripts/run.sh` runs
`build-nodoca/musq-testapp` automatically when that mode is requested.

One packet per WQE (`--pkts-per-wqe 1`) needs its own binaries: the mu_sq slot
size is a compile-time constant of the mlx5 PMD (`MLX5_MU_EMPW_PKTS`, 32 packets
= 9 WQEBBs by default; 1 packet = 1 WQEBB), so a second prom-dpdk is built and
installed with `-DMLX5_MU_EMPW_PKTS=1`, and the app is built against it.
`scripts/run.sh` picks `build-ppw1` / `build-nodoca-ppw1` and that install when
it sees `--pkts-per-wqe 1`.

```sh
cd /homes/ofekdg/prom-dpdk
meson setup build-o2-nometa-ppw1 -Ddefault_library=shared -Dexamples=l3fwd -Denable_trace_fp=false \
  -Dbuildtype=debugoptimized -Dprefix=$PWD/install-o2-nometa-ppw1 -Dc_args=-DMLX5_MU_EMPW_PKTS=1
ninja -C build-o2-nometa-ppw1 install
cd /homes/ofekdg/musq-testapp
P=/homes/ofekdg/prom-dpdk
meson setup build-ppw1 -Dpkg_config_path=$P/install-o2-nometa-ppw1/lib/x86_64-linux-gnu/pkgconfig \
  -Dprom_install_dir=$P/install-o2-nometa-ppw1 -Dprom_build_dir=$P/build-o2-nometa-ppw1
meson setup build-nodoca-ppw1 -Denable_doca=disabled -Dpkg_config_path=$P/install-o2-nometa-ppw1/lib/x86_64-linux-gnu/pkgconfig \
  -Dprom_install_dir=$P/install-o2-nometa-ppw1 -Dprom_build_dir=$P/build-o2-nometa-ppw1
ninja -C build-ppw1 && ninja -C build-nodoca-ppw1
```

A copy of the install directory is not enough: EAL has its plugin directory
compiled in and would load the 32-packet PMD as well.

Since 2026-10-31 the prom-dpdk PMD forms one mu_sq group per `mu_sq_log_grp_size`
consecutive TX queues (several groups per port, see "Several groups"); the
installed PMDs of both variants have it (the previous libraries are kept as
`librte_net_mlx5.so.26.0.bak-before-groups`), and the app refuses
`--musq-groups` > 1 on an older PMD.

With mu_sq a 1-packet slot is posted as an Enhanced-MPW WQE that holds one
packet. `--devargs txq_mpw_en=0` posts it as a SEND WQE instead (same three
segments in one WQEBB, opcode SEND, and the SQ is created without multi-packet
WQEs); lanes, completions and the doorbell position are the same. The startup
line `port 0 TX burst mode:` shows which one runs: `Enhanced MPW` or `No MPW`.

```sh
scripts/run.sh --lcores 2,4 --doca-mode esp_rr --pkts-per-wqe 1 --txd 8192 --rxd 4096 --devargs txq_mpw_en=0
```

To link against another prom-dpdk build, pass matching options:

```sh
meson setup build-dbg \
  -Dpkg_config_path=/homes/ofekdg/prom-dpdk/install-w-debug/lib/x86_64-linux-gnu/pkgconfig \
  -Dprom_install_dir=/homes/ofekdg/prom-dpdk/install-w-debug \
  -Dprom_build_dir=/homes/ofekdg/prom-dpdk/build-doca-w-debug
```

Options (`meson_options.txt`): `prom_install_dir`, `prom_build_dir`,
`doca_sdk_root`, `dpdk_pmd_subdir`, `enable_doca`. The binary carries a
DT_RPATH to the prom-dpdk libs, its PMD dir and the vendored DOCA bundle, so the
system DPDK in `/opt/mellanox/dpdk` (same sonames) is never picked up. Check with
`ldd build/musq-testapp | grep -E 'rte_|doca'`. A static DPDK build does not work
(the DOCA libraries link shared DPDK). Because of that RPATH, `PROM_INSTALL_DIR`
in the environment of `scripts/run.sh` does not change which libraries load.

### Release builds for lowest cycles per packet

`install-o2-nometa*` are `-O2` debugoptimized builds. `scripts/build_prom_o3.sh`
builds the prom-dpdk tree out of tree (the tree is only read) at `-O3` release,
into `/homes/ofekdg/dpdk-eval/prom-<variant>` (not under `/tmp`: EAL refuses to
load drivers from below a world-writable directory), and the app dirs linked to
each: `o3` (32-packet slots), `o3-ppw1` (1-packet slots), and `o3nt`,
`o3nt-ppw1` without lane telemetry (no `/mlx5/txq/lane_wq`, no doorbell rows).
Rerun it after changing the PMD. `MUSQ_BUILD` picks them in `scripts/run.sh`:

```sh
scripts/build_prom_o3.sh                    # all four, about 5 minutes
MUSQ_BUILD=o3 scripts/run.sh --lcores 2,4 --doca-mode esp_rr --txd 8192 --rxd 1024
```

Measured on 2026-10-17/18 (danger51, 64 B, 2.4 GHz, CPU-bound): without mu_sq,
`-O3` saves 2 cycles/pkt and dropping telemetry 1 more (stock v25.11 is 2
lower still, in `mlx5_tx_burst_none_empw`); with mu_sq (group 2) neither
changes the cycles. `--rxd 1024` instead of 4096 saves about 5 cycles/pkt under
mu_sq (fewer cold mbufs) at the price of less room for lane stalls; keep
`--txd 8192`, smaller TX rings bring back ring-full refusals.

## Run

`scripts/run.sh` runs the binary under `sudo env -i` with the right
`LD_LIBRARY_PATH` (same shape as the prom-dpdk readme). Env overrides:
`PROM_INSTALL_DIR`, `DOCA_SDK_ROOT`, `MUSQ_BIN`, `MUSQ_ENV` (extra vars).

```sh
# 4 mu_sq lanes, ESP sequence-number round robin, 3 us of mock work per packet
scripts/run.sh --lcores 2,4,6,8 --doca-mode esp_rr --work fixed:3000 --stats-interval 5

# plain RSS baseline, no mu_sq, no DOCA (run.sh switches to build-nodoca/)
scripts/run.sh --lcores 2,4,6,8 --doca-mode none --musq-group 0

# one core polling two RSS queues (like testpmd --rxq=2 --nb-cores=1)
scripts/run.sh --lcores 20 --doca-mode none --musq-group 0 --rx-queues 2

# show the resolved config and EAL argv without touching the NIC
build/musq-testapp --lcores 2,4 --dry-run
```

Stop with Ctrl-C (a second signal kills), or `--duration <s>`. A final report is
always printed. The line `entering main loop on lcore N` (one per worker) is the
ready signal the TRex harness waits for; it needs `--log-level 7` (the default).

### Options

| option | default | meaning |
|---|---|---|
| `--pci` | `0000:17:00.1` | data-path PF |
| `--devargs` | | extra mlx5 devargs, appended after `mu_sq_log_grp_size` |
| `--musq-group` | `auto` | mu_sq group size (lanes per group): `auto` = TX queues / `--musq-groups` (workers × `--tx-lanes` with one group), `0` = off, or a power of 2 ≤ 128. With one worker and `--tx-lanes 1`, a group of several lanes is driven by that worker's single TX queue (see "One core, two lanes") |
| `--musq-groups` | 1 | mu_sq groups on the port, each its own shared TX ring (power of 2 ≤ 64): group g = TX queues g·N..g·N+N−1 with N = `--musq-group` lanes, so `--lcores` is G × N lcores with one RX and one TX queue each. In a DOCA mode the NIC hashes a flow (outer IPv4 src + dst) to one group and round-robins inside it (`esp_rr` only). Needs the prom-dpdk PMD with multi-group mu_sq (see "Several groups") |
| `--hash-probe` | | responder, DOCA mode with `--musq-groups` > 1: `<src-ip>[+n]:<dst-ip>`. Logs at start which group each of the n flows src-ip, src-ip+1, .. → dst-ip lands in (the requester sends from `--src-ip` + lcore index), e.g. `1.1.1.1+8:2.2.2.2` |
| `--tx-lanes` | 1 | responder, one worker lcore: TX queues (mu_sq lanes) that lcore posts to, dealing the packets to them in turn. A power of 2 ≤ 8 |
| `--rx-queues` | 1 | responder, `--doca-mode none`: RX queues per worker lcore, one `rte_eth_rx_burst` from each in turn; RSS spreads the traffic over all workers' queues, and the port report shows each queue's share. TX is unchanged (the worker's TX queue, or `--tx-lanes`). At most 8 |
| `--db-wqes` | 0 | responder with mu_sq: WQEs a lane posts per doorbell. The PMD then rings the lane's doorbell every that many WQEs (mu_sq slots), wherever a burst ends, instead of once per send pass (mlx5 devarg `mu_sq_db_wqes`; at most half the slots a lane has in the ring). `0` keeps the PMD's rule. A batch of N costs latency: a lane's packets wait up to N WQEs at that lane's rate (with 128 and 2 Mpps per lane, RTT p50 53 us against 9 with the PMD's rule, finding 18); keep `0` when latency matters. See "Doorbell rate" |
| `--masters` | | responder: software distributor, the master lcores (see "Software distributor"); `--lcores` are then the workers, split evenly among them, with no NIC queues of their own |
| `--tx-masters` | | `--masters`: one lcore per master (paired in lcore order) that takes over its collecting and sending half, a two-stage pipeline: the master then only receives and deals, the TX master collects the workers' returns in order and sends them on the master's TX queue (see "Software distributor") |
| `--dist-order` | `rr` | `--masters`: `rr` (deal and collect round robin, implicit order) or `seqn` (sequence numbers kept by the master and a reorder buffer) |
| `--dist-deal` | `rr` | `--masters`: worker of the next chunk: `rr`, or `lb` (fewest packets in flight; needs `--dist-order seqn`) |
| `--dist-chunk` | 32 | `--masters`: consecutive packets dealt to one worker before moving on (1 = per-packet round robin; 32 = whole bursts, far fewer ring operations per packet; the order is kept either way) |
| `--dist-ring` | 2048 | `--masters`: entries of each master ↔ worker ring (power of 2 ≥ 4 × rx-burst); at most ring − rx-burst packets in flight per worker, beyond that the master stops receiving |
| `--dist-self` | 0 | `--masters`: the master processes up to this many packets per deal cycle itself (one more slot in the round robin, after the workers) whenever a worker is behind (`--dist-self-backlog`) and the master has had idle passes lately (`--dist-self-idle`); 0 = off (see "Software distributor") |
| `--dist-self-backlog` | 128 | `--dist-self`: tokens waiting in some worker's input ring from which the master takes its share |
| `--dist-self-idle` | 5 | `--dist-self`: the master takes a share only when at least this percent of its recent loop passes (windows of 1024) were idle; 0 = whenever a worker is behind |
| `--shared-txq` | 0 | responder: software shared TX queue: every N worker lcores (consecutive in lcore order) share one TX queue, synchronised in software, each still with its own RX queue(s) (see "Shared TX queue in software"); 0 = off. `--musq-group` must be 0 (auto) |
| `--shq-sync` | `bitmap` | `--shared-txq`: `bitmap` (a ring of claimed slots with a done bitmap in front of the queue, the TX analog of the shRing receive rings) or `lock` (a spinlock around each core's own sends, the plain shared queue) |
| `--shq-reserve` | `rx` | `--shared-txq bitmap`: when a core claims its slots: `rx` (right after its RX burst, before the work: the ring order is the arrival order of the bursts, a slow core holds the stream as a lagging mu_sq lane does) or `tx` (after the work: completion order, nothing waits) |
| `--shq-ring` | 4096 | `--shared-txq bitmap`: slots of each shared ring (power of 2 ≥ 4 × N × rx-burst, at most 65536); a claim that does not fit waits for the head to move (the core's RX queue absorbs, then drops) |
| `--sw-sq` | 0 | responder: the mlx5 PMD's software-shared SQ (prom-dpdk devarg `sw_sq_log_grp_size`): every N worker lcores' TX queues post into one hardware SQ, synchronised inside the PMD by a claimed-slot bitmap, mu_sq's queue layout with mu_sq off (see "Software-shared SQ in the PMD"). A power of 2 ≤ 128, 0 = off; `--musq-group` stays auto |
| `--plain-lcores` | 0 | responder, `--doca-mode none`, beside mu_sq or `--sw-sq` groups: the last N of `--lcores` stay outside the groups, each with one RX queue and one ordinary TX queue (an SQ of its own) after the groups' queues; the app adds devarg `sq_grp_txqs=K` (K = the groups' TX queues). Needs the PMD of the elastic copy (`MUSQ_BUILD=o3el`). The mixed port of the elastic plan's RSS fallback; on it the ordinary queues run the port's multi-packet TX routine. Without groups `--pkts-per-wqe 1` adds `txq_mpw_en=0` unless `--devargs` names `txq_mpw_en` itself |
| `--sw-sq-stride` | off | `--sw-sq`: fixed-stride placement (devarg `sw_sq_stride=1`): queue i's k-th packet goes to slot k·N+i, mu_sq's own placement, no claims; a round-robinned flow keeps its order and a lagging queue holds the ring. Default: slots claimed in burst order |
| `--elastic` | off | responder, esp_rr with mu_sq or `--sw-sq` lanes, `--pkts-per-wqe 1`: the elastic layout ([src/elastic.hpp](src/elastic.hpp)). The groups and their lanes are as without it, one worker lcore provisioned per lane, but which of a group's lcores serve its lanes can change while traffic flows: a lane (its RX queue, TX queue, TX buffer and `--sn-recovery` state) is an object that one lcore owns at a time, and an lcore polls the lanes it owns in turn. Handing a lane over changes nothing in the NIC or the ring, so the order is kept. Its own loop (`elastic_loop`); the fixed-layout loop is untouched. One mempool per group. Row "Lanes owned"; the log line `elastic: ... hand-over(s)` at the end. With `--sn-recovery on` a lane forwards the packets of a second SA on its ring instead of freeing them, and gives up placing by SN while it sees one (rows "SN other-SA packets", "SN shared-ring trips", "SN align pad slots"); an SA whose first packet is far from `--sn-base` is joined where it is, by fill count, until an align step |
| `--elastic-start` | 0 | `--elastic`: this many of a group's L lcores serve it at the start, L / C lanes each; the others are parked (they spin on their mailbox). A divisor of L; 0 = all L, the fixed layout. Or a list with one entry per group, where `off` = the group is off at the start: no core serves its lanes, and with `--buckets` its buckets are pointed to the groups that are on, in turn. E.g. `2,off` |
| `--reconf` | | `--elastic`: a schedule of steps, each t seconds after the first packet, separated by commas. **Cores:** `<t>:<group>=<cores>`: the group's lanes are handed over so that this many of its lcores serve it (a divisor of L: a lane gives each core 1/L of the load, so only those counts add capacity; 0 = the group goes off, which needs no bucket pointing to it), e.g. `2:0=2,4:0=4`. **Align** (`--sn-recovery on`): `<t>:align=<group>` brings the group's lanes into step: each reports its SN-to-position offset, all take the highest, post the difference as empty slots and place by SN from then on. For a ring the overload guard tripped on, once it has room again. `<t>:relearn=<group>` does the same after every lane learnt its SA again from its next packet: for a ring that other SAs have left. **Move** (`--buckets`): `<t>:b<bucket>=<group>` or `<t>:ip<source address>=<group>` (the bucket of the flow from that address to `--hash-probe`'s destination) re-points the bucket to the group. A ring that nothing fed starts in step from its first slot (`--el-gate`); a ring that is fed already goes on as it is. The log has one line per step (`elastic: group ...`, `elastic: bucket ...`) and at the end each group's lanes, offsets and positions |
| `--el-gate` / `--el-hold-us` / `--el-settle-us` | `fast` / 300 / 20 | `--elastic`, a bucket move to a ring that nothing feeds yet. The new ring's lanes are armed before the NIC update: each keeps its first burst in its TX buffer, reports the offset that burst needs and is not polled until the main lcore has set the group's common offset; its RX ring holds what arrives meanwhile. `fast`: the offset is set as soon as every lane has reported. `strict`: also only after the old ring has sent what it had received of the flow before the move (its lanes are marked `--el-settle-us` after the NIC update; each reports once it has received what its RX ring held and the NIC has completed what it posted), so the flow stays in order across the move. Both waits end after `--el-hold-us`; lanes without a packet by then go on by fill count until an align step |
| `--el-rss` | off | `--elastic`, `--esp-decap nic` with `--sn-source mac` (or `meta`): the RSS fallback is provisioned (also by any `--reconf` `rss=` / `ring=` step). Every worker lcore gets one more RX queue and an ordinary TX queue of its own behind the groups' queues (PMD devarg `sq_grp_txqs`; at most 4096 descriptors, on its group's pool), and the NIC a gate per group (pipelines SDK, `DOCA_PIPELINES_RSS_QUEUES`) that sends the group's flows to its ring's round robin or to RSS over those queues (IPv4 + UDP/TCP of the wrapped packet). `--reconf <t>:rss=<g>` turns group g to RSS: the gate turns, the ring's lanes are marked and, once they have sent what they had, rest with nobody; the lcores take their own queues before the gate turns (`--el-gate fast`) or after the ring's report (`strict`: a flow's packets leave in order across the switch). `<t>:ring=<g>` turns it back: the lanes are acquired and armed, so the ring starts in step from its first packet as a new ring does, and the own queues are released once they are empty. Rows "RX on own queue"; log lines `elastic: group g: ring -> RSS ...` / `RSS -> ring ...`. Core counts, bucket moves and align steps are refused for a group in RSS mode. Needs `MUSQ_BUILD=o3el`. Measured in finding 57: both switches lose nothing up to 25 Mpps a group and take 4-7 µs in the NIC; the strict gate keeps every flow's order, the fast gate reorders 65-442 packets on the way to RSS; entering RSS mode at 35 Mpps a group with the strict gate overflows the own RX queues (`--rxd 1024`) |
| `--el-policy` | off | `--elastic` with `--sn-recovery on`, not with `--reconf`: the main lcore takes the steps itself (stage S4, `src/elastic_policy.hpp`), every `--el-policy-ms` (100) from the first packet. A group whose cores are near their limit (RX bursts of 16+ packets, or 25 % of them full, or packets lost at RX; the port's loss is given to the groups whose bursts came full) takes the next core count that divides its lanes. (A ring fed by one flow from a few requester lcores fills 7-8 % of its bursts at 12-13 packets a burst, far from its limit: finding 59.) With all cores on, or when its ring refuses what the lanes post, a ring that carries two or more flows (hash buckets with traffic: the NIC's counters, which the PMD refreshes only every 0.5 s or so and not all at once, so each bucket's rate is taken between its own counter's changes over 3 s and only the shares are used; needs `--buckets`) sheds the one that best halves its load to a group that is off, which comes on with enough cores for it at `--el-core-mpps` (15) a core. A ring with one flow turns to RSS (`--el-rss`) when RSS is estimated to carry 1.2 x what the ring sends: the lanes sample one packet a burst into a 256-bin flow histogram, packed onto the group's L queues largest first. The switch is checked 1 s later and undone, with a back-off of 10, 20, ... 80 s, if it forwarded less than 1.05 x the ring while packets were still lost; an RSS group whose busiest core is full while the others are not goes back to its ring. A move decided on its first hot window (packets lost) gives the group that comes on all its cores, as does one while the load still rises (the reading may hold only the start of a step); the port's RX loss is charged only to groups whose bursts show saturation (16+ packets a burst or 25 % full), by their full bursts. A ring is aligned after its guard tripped, or relearnt after a flow left, once it has been 1 s without pressure and while it receives traffic. Decisions need two windows in a row (one when packets are lost); a group waits 0.5 s after a core step, 1 s after a move or a switch. Growth only. Log lines `elastic policy: <t> s: group <g> <why> (...): <action>`. The closed-loop model test is `test/model/policy_model.cpp` |
| `--el-drain-pad` | 128 | `--elastic`, the ring a bucket left. A marked lane, once it has received what its RX ring held, sends what it holds, rings a doorbell the PMD held back (`--db-wqes`), and posts this many empty slots behind it; 0 = none. The PMD asks for a completion on every comp_n-th slot only (`mu_sq_comp_n`, 128 in the campaigns), so a ring whose flow has left would never learn that its last slots were sent; with at least comp_n slots each lane crosses a completion and the ring reports its drain. Every lane posts the same number and its offset moves with it, so the lanes stay in step, and on a software-shared SQ, which completes only what all lanes have filled, they pass the mark together. Row "SN drain pad slots". With 0 the strict gate waits its whole hold on a ring that went idle |
| `--sn-recovery` | `off` | responder, esp_rr with mu_sq or `--sw-sq N --sw-sq-stride` lanes, `--pkts-per-wqe 1`: `pmd` = the PMD's Tx burst places every packet in the slot of the SN its mbuf carries (prom-dpdk devarg `mu_sq_sn=1`, `mlx5_mu_sn.h`; a PMD built with `-DMLX5_MU_SN=1`: `MUSQ_BUILD=o3sn`, `scripts/build_prom_o3.sh o3sn-ppw1`). The lane only leaves the SN in the mbuf (`--elastic` with `--esp-decap nic --sn-source mac`, or `--esp-decap app`) and sends its bursts as they come. The PMD has its own overload guard (devarg `mu_sq_sn_guard`, on by default; `--devargs mu_sq_sn_guard=0` turns it off): a lane whose gap finds no room in the ring holds back until the ring has drained to half, then all lanes of the group drop what they owe together at one common row, so the ring neither fills with empty slots nor loses the order. Measured in finding 72: a mu_sq group at its no-work maximum forwards 39.98 of 40 Mpps through 1 ms stalls (nothing without the guard), keeps forwarding in order under any load above the maximum, and its maxima and counters are unchanged when nothing is wrong. The app's own `--sn-guard-ms`, `--sn-idle-pad-us`, `--reconf`, `--el-rss`, `--el-policy` do not go with `pmd`. Measured in finding 69: in order in every run, 12-16 cycles a packet less on a mu_sq lane, 8-10 % more throughput (39.25 / 25.75 / 33.25 Mpps without work / NAT / LB on one flow and two lanes). `on` = each lane places the packet with ESP SN s at its position (s − `--sn-base`) >> log2(N) instead of at its fill count, so a packet that never reached the lane (lost before the DUT, NIC discard, RX ring overrun, TX refusal) becomes an empty slot (`rte_pmd_mlx5_tx_skip`) at the lane's next packet and the lanes stay in step; a packet behind its lane's position is freed. Lane-local; needs one SA per group and the ESP header (not with `--esp-decap nic`). Rows "SN gap slots", "SN late dropped", "SN foreign dropped", "SN rebases", "SN skip short" (skip calls that got fewer slots than asked); "Slots skipped" is the exact count of empty slots. Costs about 20 cycles a packet; where the rings limit it collapses past their slot rate (every lost SN still takes a slot, finding 47); [docs/drop-recovery-design.md](docs/drop-recovery-design.md) |
| `--sn-base` | 0 | `--sn-recovery`: the SA's first SN, a multiple of the lanes per group (both requesters start at 0) |
| `--esp-decap` | `none` | responder, `--doca-mode esp_rr`: what the DUT NIC does with the requester's ESP (`--esp-encap hw`). `none` = nothing, the encrypted packet reaches the app; `nic` = decrypt and strip (the app gets the wrapped packet; a lane that places by SN then needs `--sn-source meta`); `keep` = decrypt only, the ESP header, IV, trailer and ICV stay around the plain payload and the app leaves them (a diagnostic: the requester still reads the SNs); `app` = decrypt only and the lane strips the layer itself, after keeping the SPI and the SN in the mbuf (`src/esp_strip.hpp`), so `--sn-recovery` and the elastic steps work as with the header; `--elastic` only. `keep` and `app` need the pipelines SDK of the elastic copy (`MUSQ_BUILD=o3el`, `DOCA_PIPELINES_ESP_DECAP=keep`). Rows "ESP stripped", "ESP strip bad". `esp_rss` always decaps in the NIC |
| `--sn-mac-layout` | 0 | `--sn-source mac`: the NIC's root pipe copies the ESP SN and the SPI's low 16 bits into the packet's destination MAC address ahead of any decap (pipelines SDK of the elastic copy, `DOCA_PIPELINES_SN_MAC`), so both reach the lane in the packet's first cache line also behind `--esp-decap nic`. The lane reads them, writes the port's own address back and places by them (`src/sn_mac.hpp`; `--elastic` only). This option says where they are in the six bytes: 0 = SN big-endian in bytes 2-5, SPI bits in bytes 0-1; 1 = SN in bytes 0-3, SPI bits in 4-5; 2, 3 = the same with the SN byte-swapped. While the ESP header is still on the packet (`--esp-decap none` or `keep`) every layout is compared with it: rows "SN in MAC checked", "SN in MAC layout 0..3", "SPI bits in MAC ok" |
| `--sn-source` / `--sn-meta-order` | `header` / `host` | `--sn-recovery`: `pmd` = with `--sn-recovery pmd` behind `--esp-decap nic`: the NIC copies the SN into the destination MAC as for `mac`, and the PMD's own Rx burst moves it into the mbuf and writes the port's address back (devarg `mu_sq_sn_mac=1`, `MUSQ_BUILD=o3sn`). The app then carries nothing of the recovery and needs no `--elastic`: the plain responder loop keeps order (step 3 of moving the recovery into the PMD). Measured in finding 70: in order in every run, the app's cost a packet is RSS's, the read costs 14 cycles a packet in the PMD's Rx burst; mu_sq 40.0 / 26.0 / 33.75 Mpps without work / NAT / LB on one flow and two lanes. `meta` = the lane reads the ESP SN from the mbuf's flow-metadata field, where the NIC copied all 32 bits of it, instead of from the packet. The only place the SN is behind `--esp-decap nic`, so `--sn-recovery on` is allowed there with it. Needs the pipelines SDK of the `o3el` variant (`scripts/build_prom_o3.sh o3el-ppw1`, `MUSQ_BUILD=o3el`). SN 0 arrives without the metadata flag and is read as 0. Costs 34 busy cycles a packet on a mu_sq lane (finding 50), all of it the NIC's per-packet value in the RX completion, not the mbuf field. `mark` (24 SN bits in the flow mark) does not build: DOCA Flow 3.3 refuses the copy. `--test-meta copy|register` (diagnostic) adds the path's parts one at a time. Rows "SN meta ok / swapped / bad" compare the field with the header while ESP is still on; "SN meta missing" counts packets without the flag |
| `--buckets` / `--bucket-update` | 0 / `entry` | responder, esp_rr with `--musq-groups` ≥ 2, `o3el` variant: the NIC's group hash gets this many entries (a power of 2 from the group count to 1024), each pointing to its group through a one-entry pipe that can be re-pointed while traffic flows; bucket i starts in group i mod groups. `--bucket-update miss` re-points a pipe's miss forward instead of an entry (147-191 µs an update against 1.6-3.3 µs, finding 50) |
| `--test-retarget` | | responder, diagnostic, with `--buckets`: `<src-ip>:<ms>` moves the bucket of flow src-ip → 2.2.2.2 to the next group and back every ms from the main lcore and logs each update's time. The lanes are not realigned, so order and stranding mean nothing in such a run |
| `--sn-guard-ms` | 0 (off) | `--sn-recovery`: the overload guard. A lane whose empty-slot skips have kept coming back short for this long (the ring has no room for them, so the ring is the limit) places its packets at its fill count from then on, as without recovery; while skips are short it asks the PMD again only every 10 µs instead of on every packet. Without it the lanes forward almost nothing past the rings' slot rate (finding 47). A lane catching up after a loss does not trip it, as long as the catch-up is shorter than the guard time. With `--sn-guard-ms 10`, two rings of 2 lanes forward 59-69 Mpps at 1.05-1.5 × overload where plain `--sn-recovery on` forwards 39-41 and then under 0.5, and the guard never tripped where the cores limit (finding 47b). Once tripped the lanes are out of step until they are realigned (a restart). Rows "SN guard trips" and "SN guard slots" (positions the lane gave up) |
| `--sn-idle-pad-us` | 0 (off) | `--sn-recovery`: R2, the idle pad. A lane that received nothing for this long and holds nothing posts empty slots up to its group's frontier, so a lane whose last packets were lost does not strand what the other lanes posted. It reads its siblings' positions on that idle tick only (the one cross-core read of the recovery). Lanes after the frontier lane stop one slot short, for a packet that may still come; a packet that arrives for a padded slot is late and freed. Checked on the drain tick, so the time is rounded up to whole `--tx-drain-us`. Row "SN idle pad slots" |
| `-l, --lcores` | required | worker lcores (`2,4,6,8` or `2-8`); one RX + one TX queue each, queue id = worker index (with `--masters`: no queues; with `--shared-txq N`: TX queue = worker index / N, see above) |
| `--main-lcore` | `0` | EAL main lcore (stats only) |
| `--doca-mode` | `esp_rr` | `none` / `meta_rr` (IPv4+UDP) / `esp_rr` (IPv4+ESP, steer on ESP SN). Both pipelines drop non-matching traffic in the NIC |
| `--doca-group` | `1` | steering group: consecutive packets per queue before moving on (was `L3FWD_DOCA_GROUP`) |
| `--rx-burst` / `--tx-burst` | 32 / 32 | tx a power of 2; rx ≤ tx, except for a responder in accumulate mode, which splits larger RX bursts into tx-burst sends (e.g. `--rx-burst 64 --tx-burst 32` under 32-packet mu_sq slots). Under mu_sq one `rte_eth_tx_burst` call ≤ tx-burst = one eMPW slot |
| `--tx-mode` | `accumulate` | `accumulate`: buffer to tx-burst and flush (l3fwd behaviour); `immediate`: send each RX burst as is |
| `--tx-drain-us` | 100 | accumulate-mode drain timer (was `L3FWD_TX_DRAIN_US`) |
| `--work` | `fixed:0` | mock work per packet: `fixed:<ns>`, `bimodal:<lo_ns>/<hi_ns>/<pct_hi>`, `exp:<mean_ns>`, `header` (the request header carries the time in µs; use with the requester role) |
| `--swap` | `l2l3` | header rewrite before send-back: `l2l3` (MACs + IPv4 + UDP ports), `l2`, `none`, `l3` (IPv4 + UDP ports, not the MACs: for `--nf l3fwd`) |
| `--nf` | `none` | responder: a real network function on every packet before the swap: `nat`, `lb`, `l3fwd`, `stats`, `billing` (see "Network functions"); needs `--dst-pop` |
| `--dst-pop` / `--dst-seed` | 0 / 1 | both roles: the destination population, N addresses (power of 2) scattered over unicast space by the seed, identical on both hosts. Requester: each packet's outer destination is drawn from it; responder: the NF tables are built for it |
| `--dst-zipf` / `--dst-seq` | 0.99 / 2^20 | requester, `--dst-pop`: Zipf exponent of the destinations' popularity (0 = uniform), and the destinations drawn ahead per lcore and sent in a loop |
| `--dst-inner` | off | requester, `--dst-pop` with `--traffic esp --esp-encap sw`: put the drawn destination into a plaintext inner IPv4/UDP header after the ESP SPI and SN, as a tunnel carries its flows; the outer header stays fixed per SA (lcore) |
| `--nf-lb-services` / `-backends` / `-pool` / `-table` | 16 / 64 / 1024 / 65537 | `--nf lb`: services, backends per service, distinct backends, Maglev slots per service (a prime) |
| `--nf-routes` / `--nf-long-routes` / `--nf-nexthops` / `--nf-nh-mac` | 524288 / 16384 / 256 / – | `--nf l3fwd`: synthetic routes /8../24, routes /25../32 at population addresses, next hops, their MAC (the requester's port) |
| `--nf-fib-lookup` | `vector` | `--nf l3fwd`/`billing`: rte_fib AVX-512 lookup (EAL then gets `--force-max-simd-bitwidth=512`) or `scalar` |
| `--nf-spis` | `0x1000+2` | `--nf stats`: the SPIs of the flows (`<base>+<n>`) |
| `--nf-pop-file` | | responder, `--nf`: build the NF's tables for the destinations in this file (one dotted quad per line, for example a trace's `.dst` from `trace_convert.py`) instead of `--dst-pop` |
| `--nf-miss` / `--nf-miss-rate` | `pass` / 0 | responder, `--nf nat`: what happens to a packet without a mapping: `pass` (it goes on unchanged) or `drop`; and the share (0..1) of the destinations that get no mapping, a fixed subset chosen by a hash of the address, so that their packets miss |
| `--nf-lb-backends` / `--nf-lb-pool` / `--nf-lb-table` | 64 / 1024 / 65537 | `--nf lb`: backends per service, the distinct backends the services draw from (172.16/12, MAC `02:00:00:00:xx:xx`), and the Maglev lookup-table slots per service (a prime) |
| `--skip-holes` | `on` | responder: `on` = a packet the app drops (an NF drop, `--test-drop-every`) becomes an empty slot on its mu_sq or `--sw-sq` lane (`rte_pmd_mlx5_tx_skip` of the prom-dpdk PMD), so the lane stays in step with the NIC's round robin; needs `--pkts-per-wqe 1`. `off` = just drop: the lanes fall out of step (finding 36) |
| `--test-drop-every` / `--test-drop-lane` | 0 / -1 | responder, diagnostic: drop every K-th packet an lcore receives, after processing, as an NF that drops would (0 = off); and the index in `--lcores` of the only worker that drops (-1 = every worker). One lane dropping alone is what puts a ring's lanes out of step. For losses the lane does not know about, see `--test-rx-loss` |
| `--nf-bill-subs` / `--nf-bill-plans` | 65536 / 16 | `--nf billing`: subscribers and tariff plans |
| `--nf-selftest` | 0 | with `--nf`: build the tables without a NIC (EAL `--no-pci --no-huge`), run this many synthetic packets through both burst paths and compare every frame and counter with a scalar reference; exit 0 on PASS |
| `--group-hash` | `src+dst` | responder, esp_rr with `--musq-groups` > 1: the NIC's group hash on the outer IPv4 pair or on the `src` only (one SA whose destinations vary then stays in one group; needs the prom-dpdk DOCA pipeline that reads `DOCA_PIPELINES_GROUP_HASH`) |
| `--rss-hash` | `ip-l4` | responder, `--doca-mode none`: RSS on IPv4 + UDP/TCP ports, or on the IPv4 `src` only (one SA per queue) |
| `--steer-src` | | responder, `--doca-mode none`: comma-separated IPv4 sources; source i goes to RX queue i through an rte_flow rule ahead of RSS. One SA per queue: the RSS reference that keeps order (finding 35) |
| `--reply-src` | | responder: every response leaves with this outer IPv4 source (after the NF and the swap, checksum updated), so each SA's responses keep one address pair. The requester's NIC reorders responses whose source varies (finding 34) |
| `--rx-sn-check` | off | responder, diagnostic: check on arrival that each SA's ESP sequence numbers (SPIs `--nf-spis`) increase on each lcore (rows "RX SN ..."): shows whether the order was lost before the DUT's software (finding 34) |
| `--rxd` / `--txd` | 1024 / 1024 | descriptors per queue (TX descriptors are effectively shared by a mu_sq group) |
| `--shared-pool` | off | one mempool for all workers instead of one per worker lcore |
| `--pool-size` | 0 | mbufs per pool (rounded to 2^n − 1) instead of the size derived from the rings. The NIC's DMA working set grows with it: a `--sw-sq` group's pool of 262,143 made the NIC drain the shared SQ at a third of its rate (finding 33) |
| `--no-promisc` | off | |
| `--duration` / `--warmup` / `--stats-interval` | 0 / 0 / 1 s | |
| `--stats-csv` | | append long-format CSV rows (`scope,id,metric,total,delta,rate` per window) |
| `--xstats` | `filtered` | `filtered` (tx_/rx_/phy/discard/drop/missed/nombuf/mu_), `all`, `final` (only in the final report) |
| `--pkts-per-wqe` | 32 | `32`: multi-packet WQEs (mu_sq 32-packet slots of 9 WQEBBs, or eMPW without mu_sq). `1`: one packet per WQE. With mu_sq that is a 1-packet slot of 1 WQEBB (lane step = group size) and needs the 1-packet PMD build, which `scripts/run.sh` selects; the app checks the PMD's slot size at start. Without mu_sq the app adds `txq_mpw_en=0` (one SEND WQE per packet); with mu_sq add `--devargs txq_mpw_en=0` for SEND WQEs in the slots |
| `--test-rx-loss` / `--test-rx-loss-lane` | off / −1 | responder, diagnostic: drop packets right after the RX burst, before the app looks at them (a loss before the DUT, silent to the lane): `every:K`, `rand:P`, `burst:L/K` (L consecutive out of every K); only worker L, or all (−1). Row "Test RX lost" |
| `--test-stall-us` / `--test-stall-every-ms` / `--test-stall-lane` | 0 / 1000 / −1 | responder, diagnostic: the worker spins that many µs without polling every that many ms, so its RX ring overruns in the NIC (a real RX loss, finding 10). Row "Test stalls" |
| `--lane-epoch-us` | 0 (off) | responder: each lane (core) records its cumulative RX and TX packet counts and its busy and idle CPU cycles (the CSV also has `busy_pct`, the lane's CPU busy % in that epoch), and in the DOCA build also its `wqe_ci` / `wqe_pi` / free WQEBBs and slot counters and its CQ state (`cq_ci`, `cq_pi`, `cq_free`, `cq_done`, see below) and the doorbells the PMD has rung (`doorbells`, cumulative), once per epoch of this many µs on a TSC grid common to all lanes; no cross-core access. Dumped at exit; `scripts/lane_epoch_report.py` reports RX packets per lane per epoch and their balance across lanes, CPU busy % per lane and per epoch, plus lane skew when the WQ columns are present |
| `--lane-epoch-out` / `--lane-epoch-max` | `lane_epoch.csv` / 120000 | CSV file and records per lane (96 B each) for `--lane-epoch-us` |
| `--file-prefix` | `musq` | EAL file prefix (distinct from l3fwd's `rte`) |
| `--log-level` | 7 | EAL log level (7 = INFO) |
| `--eal-args` | | extra EAL args, e.g. `"--trace=pmd.net.mlx5.tx.lcore --trace-dir=/tmp/t"` |

Mapping from the l3fwd env knobs: `L3FWD_BUSY_WAIT_NS=3000` → `--work fixed:3000`,
`L3FWD_DOCA_GROUP` → `--doca-group`, `L3FWD_TX_DRAIN_US` → `--tx-drain-us`,
`DOCA_PIPELINES_MODE` → `--doca-mode` (the app sets the env var itself),
`--queues N` → implied by the number of `--lcores`, `--per-lcore-pool` → default.

### One core, two lanes

Two ways to run a mu_sq group of two lanes from a single lcore, with one RX
queue (the round-robin steering then has one target, so every packet goes to
that core). Both forward the packets in arrival order.

```sh
# 1. One data path structure: one TX queue (one mlx5_txq_data) posts every slot
#    of the ring, lane 0's and lane 1's in turn, and rings both lanes' doorbells.
scripts/run.sh --lcores 2 --doca-mode esp_rr --pkts-per-wqe 1 --txd 8192 --rxd 4096 --musq-group 2

# 2. Two data path structures: two TX queues, one per lane, as two cores would
#    have. The lcore deals packet i to lane i % 2; each lane has its own buffer
#    of --tx-burst packets and its own rte_eth_tx_burst calls and doorbells.
scripts/run.sh --lcores 2 --doca-mode esp_rr --pkts-per-wqe 1 --txd 8192 --rxd 4096 --tx-lanes 2
```

The first needs the prom-dpdk mlx5 PMD: a port with one TX queue and
`mu_sq_log_grp_size` > 0 makes that queue drive the whole group (`mu_log_stride`
= 0 and `mu_db_lanes` in `struct mlx5_txq_data`; the PMD logs "Tx queue 0 alone
drives all 2 lanes"). One `rte_eth_tx_burst` call of 32 packets there fills 16
rows and rings two doorbells; in the second, each lane rings one doorbell per 32
of its own packets, i.e. two doorbells per 64 packets. `--tx-burst 64` in the
first gives the same doorbell rate.

In the per-epoch lane log the second has one record per TX queue: `tx_pkts`,
`tx_drops` and the WQ columns are the lane's, `rx_pkts` and the CPU cycles are
the lcore's and so appear in both lanes' records.

### Several groups (`--musq-groups`)

One shared send queue stops at about 44 M one-packet WQEs per second (finding 22
in [docs/musq-investigation.md](docs/musq-investigation.md)). `--musq-groups G`
puts G mu_sq groups on the port, each its own shared ring: group g is TX queues
g·N .. g·N+N−1 (N = `--musq-group` lanes), with master TX queue g·N owning the
DevX SQ (N consecutive SQNs), the CQ and the doorbell records that the group's
other lanes attach to. The PMD derives G from the TX queue count and the group
size (`mu_sq_log_grp_size`), so `--lcores` must be G × N lcores with one RX and
one TX queue each; RX queue i and TX queue i belong to the same lcore, so the
queue a packet is steered to is the lane that sends it back.

A flow must stay on one ring to keep its order, and a group keeps order only
because lane l receives exactly every N-th packet of *that group's* stream. The
group decision is therefore taken in the NIC, ahead of the round robin: the
`esp_rr` pipeline gets a `DOCA_FLOW_PIPE_HASH` stage between its root and the
per-group STEER pipes, hashing the outer IPv4 source and destination (the
NIC's own hash function, as RSS would) to one of G entries, each forwarding into
that group's STEER pipe, which round-robins on the ESP sequence-number bits over
the group's N queues as before. No core ever chooses a group: reading a hash from
the mbuf and re-dispatching would leave holes in the other groups' rings and
stall them. `--doca-mode none` with several groups is accepted with a warning
(plain RSS puts a flow on one lane, so nothing is round-robinned inside a group:
a PMD smoke test only); `meta_rr` refuses it.

```sh
# 2 groups x 2 lanes, 1 packet per WQE; which group do the requester's flows land in?
scripts/run.sh --lcores 20,22,24,26 --doca-mode esp_rr --pkts-per-wqe 1 --musq-groups 2 \
  --txd 8192 --rxd 1024 --devargs mu_sq_comp_n=128 --db-wqes 128 --hash-probe 1.1.1.1+8:2.2.2.2
#   mlx5_net: Port 0 mu_sq group 0: master txq 0, lanes txq 0..1, SQN 0x1fc0..0x1fc1, CQN 0x2249, ...
#   mlx5_net: Port 0 mu_sq group 1: master txq 2, lanes txq 2..3, SQN 0x2000..0x2001, CQN 0x224a, ...
#   MUSQ: hash probe: 1.1.1.1 -> 2.2.2.2 lands in group 0 (RX queues 0..1)
#   MUSQ: hash probe: 1.1.1.2 -> 2.2.2.2 lands in group 1 (RX queues 2..3)
# danger50: one flow per group, one SA (own SPI and NIC sequence-number counter) per lcore
scripts/run.sh --role requester --lcores 2,4 --doca-mode none --musq-group 0 --traffic esp \
  --esp-encap hw --frame-size 128 --src-ips 1.1.1.1,1.1.1.2 --rps 2000000 --warmup 1 --duration 10
```

`--hash-probe` evaluates the hash pipe's own function in software
(`doca_flow_pipe_calc_hash`) for the given source IPs; it predicts the hardware
exactly (checked against the per-group counters `esp_rr_hash_g<g>` the pipeline
logs at shutdown). With a hash, G flows land in G distinct groups only by luck
(G!/G^G), so pick the requester's `--src-ips` from the probe. The responder shows
the split in its `RX q<N> pkts` rows (the hash across groups, the round robin
inside each group even to one packet) and a `Group` row (`g0 lane1`) in the
per-core table; the lane-epoch CSV ends every row with the lane's `group` and
carries `groups=` and `grp_size=` in its header. At start the app checks that
the loaded PMD formed G groups (`rte_pmd_mlx5_txq_mu_group`; an older PMD is
refused) and logs each group's queues and SQNs.

**Order inside a group follows each SA's own sequence numbers.** The round robin
is `SN mod N`, so a group preserves a flow's order only while it receives one SN
sequence; two SAs hashed into the same group interleave arbitrarily on the
lanes (finding 9). That is why the requester's hw encap now gives every lcore
its own SA by default (`--esp-sa lcore`): the NIC numbers each lcore's packets
0, 1, 2, .. in the order they leave, so one requester lcore is one SA is one
flow. The SPI and SN of ESP are clear text, also when the payload is encrypted,
so the requester checks on every response that its lcore's SNs increase ("ESP SN
reorders", "ESP SN max back", "ESP SN gap pkts", "ESP foreign SPI"); with one
SA per lcore and the responses on the owner's queue (`--rx-steer flow`, the
default) this is the order proof at full rate. Measured 2026-10-31 with the 2 × 2
responder above, `--txd 2048`, at 2 Mpps per lcore, 6 M responses per lcore:

| requester | groups the flows land in | ESP SN reorders | max back | responder TX drops |
|---|---|---|---|---|
| `--src-ips 1.1.1.1,1.1.1.2`, one SA each | 0 and 1 | 0 | 0 | 0 |
| `--src-ips 1.1.1.1,1.1.1.3`, one SA each | both 0 | 12.4 % | 1 (adjacent swaps) | 0 |
| `--esp-sa port`, `--src-ips 1.1.1.1,1.1.1.2` | 0 and 1 | 49 % | 4,879 | 361 k per group |

The last row is the one to avoid: one port-wide SN stream split by the hash gives
every group a random subsequence, `SN mod N` no longer alternates the lanes, the
lanes drift apart without bound (RX q0 4.20 M against q1 3.83 M) and the leading
lane refuses packets. Several SAs in one group only cost bounded skew (the second
row: no drops), so a throughput test may run more flows than groups.

One requester lcore sends about 17 Mpps with hw encap and a group's ring takes
about 44, so several lcores per flow are needed to load a group: `--src-ips`
with fewer addresses than lcores splits the lcores evenly over the addresses
(consecutive lcores per address). With hw encap the lcores on one address share
one SA, so the NIC numbers all their packets with one counter in departure order
and the responder still sees one SN sequence per flow; the flow's responses all
come back to one of those lcores (RSS hashes the IP pair), which runs the SN
check for the whole flow while the others only send. The sw encap cannot share
an address (every lcore writes its own sequence numbers) and is refused.

```sh
# danger50: 8 lcores on 2 flows, 4 lcores (about 68 Mpps) per mu_sq group
scripts/run.sh --role requester --lcores 2,4,6,8,10,12,14,16 --doca-mode none --musq-group 0 \
  --traffic esp --esp-encap hw --frame-size 128 --src-ips 1.1.1.1,1.1.1.2 --rps 11000000 \
  --warmup 2 --duration 20
```

Measured 2026-11-01 (finding 24): at 128 B and 2 × 2 lanes, `--txd 8192` per ring forwards 75
Mpps with nothing lost and both flows in order, and 77.5 Mpps at most. `--txd 2048` loses the
order from 60 Mpps on: a few hundred refusals in the first second of traffic leave the lanes
out of step for the rest of the run, and the steady part of the run shows no refusals at all.
With 1, 2 and 4 rings of 2 lanes the most forwarded is about 46, 77.5 and 107 Mpps, and nothing is
lost up to 44, 75 and 105 (finding 25): the limit is on TX, and each ring slows the others.

### Software distributor: master and worker cores (`--masters`)

The software alternative to mu_sq, for the comparison. A *master* lcore receives
from its own RX queue(s), deals the packets to *worker* lcores over rings, takes
them back, restores the arrival order and sends them on its own TX queue; the
workers only do the per-packet work (`--work`, `--swap`). `--lcores` stays the
worker list, split evenly among the masters in lcore order; `--main-lcore` is
still only the stats lcore. Master *m* owns RX queues `m*rx-queues..` and TX
queue *m*; with several masters RSS keeps a flow on one master. No mu_sq
(`--musq-group` auto = 0 here), so it runs from the no-DOCA build with
`--doca-mode none` (a DOCA pipeline would spread one flow round robin over the
masters' queues, so with a DOCA mode only one master with one RX queue is
accepted).

```sh
# 1 master (lcore 2) + 2 workers, implicit order; 64-packet bursts are the master's best setting
scripts/run.sh --masters 2 --lcores 4,6 --doca-mode none --musq-group 0 --rx-burst 64 --tx-burst 64
# the same with sequence numbers, least-loaded dealing and chunks of 8 packets
scripts/run.sh --masters 2 --lcores 4,6 --doca-mode none --musq-group 0 --dist-order seqn --dist-deal lb --dist-chunk 8
# two masters with three workers each; RSS splits the flows between the masters
scripts/run.sh --masters 2,10 --lcores 4,6,8,12,14,16 --doca-mode none --musq-group 0
```

Two ways to restore the order, `--dist-order`:

- `rr` (default): the master deals round robin, `--dist-chunk` consecutive
  packets per worker (32 by default: whole bursts; 1 = per packet, like 1-packet
  mu_sq slots behind DOCA round-robin steering, at about 30 more master cycles
  per packet), and collects in exactly the same sequence: a collect
  cursor mirrors the deal cursor, so the order is implicit and no sequence
  number is kept anywhere. The collector stops at the first worker whose next
  packet is not back yet (`Collect stalls`) and resumes there on the next pass:
  a slow worker holds the stream, as a lagging mu_sq lane does.
- `seqn`: the master numbers the packets and keeps each number in a FIFO of its
  own for the worker it dealt the packet to (workers hand packets back in the
  order they got them, so the k-th packet back has the k-th number; nothing is
  written into the mbuf). Returns go into a reorder buffer by number and leave
  from its head. The worker for the next chunk is then chosen round robin
  (`--dist-deal rr`) or as the one with the fewest packets in flight (`lb`).
  Costs a few master cycles per packet more than `rr`; `--dist-deal lb` needs it.

What crosses the rings is a token per packet, the frame's address and length,
not the mbuf: the mbuf pointers stay in a master-local FIFO per worker (indexed
by that worker's dealt and collected counts), so no worker ever reads an mbuf
and the mbuf cache lines are never shared between cores (a worker reading them
makes the master pay a cross-core invalidation on every RX refill). A worker
hands the tokens back in the order it got them; the master only counts them and
takes the mbufs from its FIFO.

Flow control needs no shared counters: the master knows what it dealt to and
collected from each worker and never has more than `--dist-ring` − `--rx-burst`
packets in flight per worker, so neither ring can fill and no enqueue can fail
(`Ring retries` must stay 0). When a worker is that far behind, the master stops
receiving (`RX held passes`) and the NIC's RX ring absorbs and then drops: an
overloaded distributor shows as **RX missed** in the responder summary, where an
overloaded mu_sq lane shows TX drops. The rings are the only memory a master
and a worker share; of the packet itself only the header line crosses cores
(the worker rewrites it, the NIC reads it).

Measured 2026-10-25 (danger51, 256 B ESP frames, 64 Mpps offered, saturation):
a master with 1, 3 or 7 workers forwards 31.6 Mpps at 75 cycles per packet with
`--rx-burst 64 --tx-burst 64` and the default chunk of 32, the same as one
run-to-completion core alone (31.4 Mpps, 73 cycles); per-packet dealing
(`--dist-chunk 1`) costs 101 to 136 cycles depending on the worker count (ring
operations per pass grow with it), `--dist-order seqn` 94 cycles with the tuned
settings. The master is the limit whatever the worker count; its ceiling is one
core's RX + TX cost. Details: `docs/results/swdist-cores-frames-2026-10-25/`.
Against mu_sq and plain RSS at equal total cores with per-packet work
(2026-10-27, finding 18, `docs/results/musq-vs-swdist-work-2026-10-27/`): mu_sq
leads the distributor by the master core it saves (about 2x at 2 cores, 2 to
10 % at 8 cores with 100 ns or more of work per packet, 13 to 26 % without
work), both are 37 to 55 % behind plain RSS without work and within 3 to 6 % of
it from 200 ns of work on; latency is equal to mu_sq's (p50 8 to 13 us) without
work, and with 1 us of work the chunk of 32 costs p50 16 to 30 us unless
`--dist-chunk 1` is used.

**The master works too, `--dist-self`.** With per-packet work the workers
saturate while the master idles (22 % busy at 800 ns of work per packet with
seven workers), and the distributor is simply N−1 cores of work against mu_sq's
N. `--dist-self <n>` makes the master one more slot in its own round robin,
after the workers: when the deal cursor reaches that slot the master keeps the
next n packets of the stream for itself if some worker is behind (at least
`--dist-self-backlog` tokens, 128, waiting in its input ring; returns waiting
for the collector do not count) **and** the master itself had idle passes
lately (at least `--dist-self-idle` percent, 5, of the last 1024 passes),
and none otherwise. It processes them in place right after the burst is
dealt (the workers already have theirs) and publishes their count; with `rr`
order the length it chose for each cycle is recorded for the collector, which
walks the same cycle and takes the master's packets at that slot as it would
a worker's returns. The share is self-adjusting: while the workers keep up
the master takes nothing and the path is unchanged; while the master is the
wall (100 % busy) the idle gate keeps it from taking work it has no cycles
for; in between it takes a chunk per cycle until the backlog clears or its
idle share is used up. Works with `seqn` and `lb` too (the self slot is then
one more candidate). A chunk of n packets at w ns each holds the master's
loop for n × w (32 µs at 1 µs of work), so keep n small against the RX ring.
Measured 2026-10-27 (finding 20, `docs/results/swdist-best-2026-10-27/`):
with `--dist-self 32` the distributor equals mu_sq within ±2 % wherever the
cores are the limit (from 50 ns of work at 2 cores, 100 ns at 4, 200 ns at
8; the master takes up to half of the packets at 2 cores), and stays behind
only at the master's wall (12 to 20 % without work). Latency is unchanged.

**Split pipeline, `--tx-masters`.** The master's ceiling is one core's RX plus
TX cost (about 35 Mpps). `--tx-masters` gives each master a second lcore: the
master (now the RX master) only receives and deals, its TX master collects the
returns in arrival order and sends them on the master's TX queue. The two
halves share the per-worker FIFOs (the dealer writes an entry before the token
enters the ring, the collector reads it after the token comes back out, so the
rings' own release/acquire order carries the writes across) and one counter
per worker, the collector's collected count, which the dealer reads only when
its last-seen copy says a worker is at the in-flight limit (with `seqn` also
the reorder buffer's head number). Everything else stays in one half's cache
lines. What now does cross cores is the mbuf itself: the RX PMD writes it on
the RX master, the TX PMD reads and frees it on the TX master, and it returns
to the RX master's pool cache through the mempool ring. Measured 2026-10-27
(finding 19, `docs/results/swdist-split-2026-10-27/`): that hand-over costs
25 cycles per packet unloaded and 60 at the wall, so the RX master alone costs
what the whole master did (70 against 69 cycles) and the split forwards the
same 34 Mpps at 128 B with one worker fewer: no gain, kept as the measured
answer to "split the master".

```sh
# RX master lcore 2, TX master lcore 4, six workers: 8 cores in all
scripts/run.sh --masters 2 --tx-masters 4 --lcores 6,8,10,12,14,16 --doca-mode none --musq-group 0 --rx-burst 64 --tx-burst 64
```

Per-core report: a `Role` row (`master`, or `rx master` and `tx master` with
`--tx-masters`, and `worker`), the master's `Dealt`, `Collected`, `In flight
now`, `Self-processed` (`--dist-self`), `RX held passes` and `Collect stalls` (collect passes that found nothing
at the cursor's worker while another worker's returns were already staged
behind it: head-of-line blocking by one worker; with `seqn`, passes that
placed packets in the reorder buffer and could send none); a worker's `RX pps`
/ `TX pps` are the packets it took from and handed back to its master, its
`Cycles/pkt` the cost of the work plus the two ring hops. The master's
`Cycles/pkt` is per packet received from the NIC; a TX master's `RX pps` and
`Cycles/pkt` count the packets it collected. `--lane-epoch-us` records the
masters' (or TX masters') TX queues.

Not done (possible follow-ups): masters posting into mu_sq lanes, DOCA
round-robin steering across several masters.

### Shared TX queue in software (`--shared-txq`)

The second software alternative to mu_sq, next to the distributor: N worker
lcores share **one** NIC TX queue, each still receiving from its own RX
queue(s) and doing the per-packet work itself, with no master core; what the
NIC does for a mu_sq group (merge the lanes' posts into one ring in order) is
done here by the cores themselves. `--shared-txq N` groups `--lcores` into
runs of N consecutive lcores, group g owning TX queue g; the group's first
lcore sets the queue up and every lcore of the group sends on it. Runs from
the no-DOCA build with `--doca-mode none` (RSS keeps a flow on one core, the
shared queue merges the cores' flows) or from the DOCA build with
`--doca-mode esp_rr --musq-groups G` (G shared queues of N cores; the NIC
hashes a flow to a group and round-robins it over that group's N RX queues:
the mu_sq layout with the ring in software). `--musq-group` must be 0 (auto).

```sh
# 2 cores on one shared TX queue, RSS over their two RX queues; 64-packet runs
scripts/run.sh --lcores 2,4 --doca-mode none --shared-txq 2 --rx-burst 64 --tx-burst 64
# the plain shared queue to compare with: a spinlock around each core's own sends
scripts/run.sh --lcores 2,4 --doca-mode none --shared-txq 2 --shq-sync lock
# 2 x 2: two shared queues, the NIC steering one flow round robin over each pair (DOCA build)
scripts/run.sh --lcores 2,4,6,8 --doca-mode esp_rr --musq-groups 2 --shared-txq 2 --pkts-per-wqe 1
```

How the queue is shared, `--shq-sync`:

- `bitmap` (default): the TX analog of the shRing receive rings
  ([BorisPis/shRing-dpdk](https://github.com/BorisPis/shRing-dpdk),
  `mlx5_rx_burst_rmp`), where several cores refill their own WQEs of one
  shared RX ring, each marks the WQEs it refilled in a shared bitmap (one bit
  per WQE, 64 per word, one atomic OR per burst), and whichever core finds
  the 64 WQEs at the ring's head marked rings the doorbell. Here a ring of
  `--shq-ring` slots sits in front of the queue and the doorbell is
  `rte_eth_tx_burst`. A core *claims* n consecutive slots with one atomic
  add on the ring's tail (per burst), writes its packets into them and marks
  them *done* in the bitmap with one atomic OR per word. Then it tries to
  *send*: a try-lock makes it the one sender; it walks the bitmap from the
  ring's head and sends every run of done slots it finds there on the shared
  queue (at most `--tx-burst` per call), clears their bits and moves the
  head. A run must be at least `--tx-burst` long in `--tx-mode accumulate`
  (the shRing block with `--tx-burst 64`) and may be any length in
  `immediate`; the drain timer sends whatever is done. A slot claimed but
  not yet done holds the head, as a lagging lane holds a mu_sq ring, and
  whoever completes a run next sends it: nobody waits for the lock, a core
  that finds it taken goes back to its RX queue. `--shq-reserve` says when a
  core claims: `rx`, right after its RX burst and before the work, so the
  ring order is the arrival order of the bursts and a slow core holds the
  stream; or `tx`, after the work: completion order, nothing waits.
- `lock`: no ring; a core sends its own bursts on the shared queue under a
  spinlock, in lock order: the plain shared queue the bitmap is measured
  against.

What crosses cores. Bitmap: the tail (one atomic add per burst from every
core), the head and the sender's lock (written by the sender; a core reads
the head only when its last-seen copy says its claim may not fit), the
bitmap words (one per cache line) and the slots. And the packets: the RX
PMD writes an mbuf on the receiving core, the TX PMD reads it on the sending
core and frees it there, into that core's cache of the owner's pool, from
where it returns to the owner through the mempool ring: the hand-over the
split distributor measured at 25 to 60 cycles per packet (finding 19). Lock:
the TX completion frees other cores' mbufs on the sending core, and the
queue's own state bounces between the cores. Both are what mu_sq's hardware
ring avoids, and what this baseline measures.

Flow control: a claim that does not fit in the ring (tail − head > ring)
waits for the head to move, sending meanwhile; the core's RX queue absorbs
and then drops (**RX missed**), the ring drops nothing. What the NIC queue
refuses is dropped by the sender as on every other TX path (**TX drops**, in
the sender's column).

Order: a flow that stays on one core (RSS) keeps its order; across the cores
of a group the ring order is the order of the claims, so a single flow
round-robinned over N cores by the NIC comes back reordered within about N
bursts, as mu_sq does with 32-packet slots (finding 9). Keeping such a flow
in exact order would need the packet's arrival number (the ESP SN) as its
slot index, which is not implemented.

Per-core report: a `Shared txq` row (queue and lane), `Posted pps` /
`Posted` (what the core put into the ring, or sent under the lock), its
`TX pps` / `TX pkts` (what it sent on the queue, for everyone), `Shared
sends` and `Pkts/send`, `Flush busy` (bitmap: send attempts that found
another core sending) or `Lock waits` (lock), `Head held` (bitmap: send
attempts that got the lock and found nothing to send while the core's own
slots lay beyond the head: another core's undone slot holds it) or `Lock
spins`, `Ring full waits` and `In flight now` (bitmap, on the queue's first
lcore). A core's `Cycles/pkt` is per packet it received and includes the
sends it made for the others. `--lane-epoch-us` records the shared queue on
its first lcore.

Tested 2026-11-04 (`docs/results/sw-sq-pmd-2026-11-04/`, run p14): 2 cores,
8 Mpps UDP with request matching, nothing dropped or lost, 464 cycles per
packet at 78 % busy. The first run found that the port's `MBUF_FAST_FREE`
returns a completed batch to the pool of its first mbuf, so a queue fed from
several per-lcore pools drains one into another: the lcores of a shared queue
(and of a `--sw-sq` group) now share one pool. Not measured at saturation.

 ### Software-shared SQ in the PMD (`--sw-sq`)

The same idea one level down, inside the prom-dpdk mlx5 PMD (devarg
`sw_sq_log_grp_size`, `src/` of that repo: `mlx5_tx.h` `mlx5_tx_sw_*`,
`mlx5_tx.c`, `mlx5_trigger.c`, `mlx5_devx.c`): N TX queues post into **one
plain hardware SQ**, with no multi-user support in the NIC, synchronised among
themselves the way the shRing receive rings are. The queue layout is mu_sq's
(`--musq-groups G` × N lcores, one RX and one TX queue each; group g's first
queue owns the DevX SQ, the CQ and the doorbell records, the others attach to
its ring at start), so every mu_sq command line runs on the software-shared SQ
by replacing `--musq-group N` with `--sw-sq N`:

```sh
# 2 cores on one software-shared SQ, 1-packet slots, RSS (no-DOCA build)
scripts/run.sh --lcores 2,4 --doca-mode none --sw-sq 2 --pkts-per-wqe 1 --txd 8192 --rxd 4096 --rx-burst 64 --tx-burst 64
# the mu_sq layout: the NIC round-robins each flow over the two queues; fixed-stride placement keeps its order
scripts/run.sh --lcores 2,4 --doca-mode esp_rr --sw-sq 2 --sw-sq-stride --pkts-per-wqe 1 --txd 8192 --rxd 4096
# two shared SQs of two queues (RSS, or esp_rr with the hash steering two flows)
scripts/run.sh --lcores 2,4,6,8 --doca-mode none --sw-sq 2 --musq-groups 2 --pkts-per-wqe 1 --txd 8192 --rxd 4096
```

Inside `rte_eth_tx_burst` a queue
- **claims** the slots its burst needs (slots of `MLX5_MU_WQE_SIZE` WQEBBs,
  one packet per slot in the 1-packet build, up to 32 in the 32-packet
  build), with one atomic add on the SQ's `tail`, at most 64 slots per
  claim, as far as they lie within `max_inflight` of the SQ's completed
  count as last read; a claim that does not fit is refused and the burst
  sends less (TX drops on the app side, as a full mu_sq lane does). With
  `--sw-sq-stride` nothing is claimed: queue i's k-th slot is slot k·N+i,
  mu_sq's own placement, and the queue may post it while it lies within
  `max_inflight` of the completed count;
- **builds its WQEs** in the claimed slots with the mu_sq slot code (fixed
  slots, NOP padding, stride one slot or N slots), its mbufs into its own
  `elts` as on a plain queue, and records the claim's last slot and `elts`
  index in a FIFO of its own; a completion is requested on every
  `mu_sq_comp_n`-th slot **by slot number**, so any queue makes and any queue
  consumes it;
- **marks the claim done** in the SQ's bitmap, one bit per slot, 64 per
  word, one atomic OR per word (slots it claimed and did not fill padded
  with NOPs first);
- **rings** if it gets the SQ's try-lock: walks the bitmap from the ring's
  head over the run of done slots, clears their bits, writes the SQ doorbell
  with the run's end as the producer index (a synthetic one-WQEBB index
  whose PI arithmetic lands there, as `mlx5_tx_mu_db_value` builds it) and
  publishes the head. A slot not yet done holds the head, as a lagging lane
  holds a mu_sq ring; whoever completes the run next rings;
- **services the CQ** before a burst if it gets the lock: the CQEs are
  expected in slot order (each checked against the slot it was requested on;
  a mismatch stops the SQ with an error log), and completing slot k moves the
  shared `comp_head` past it, up to 16 CQEs per pass;
- **frees its own mbufs**, on its own core into its own cache, for the claims
  of its FIFO that `comp_head` has passed, in one bulk from its own `elts`.
  Only slot numbers cross cores, never an mbuf: the first design, which freed
  every slot's mbufs on the completing core from a shared per-slot list, cost
  40 cycles per packet more and left the cores the limit.

The group's lcores must share one mempool (`MBUF_FAST_FREE` returns a
completed batch to the first mbuf's pool): the app creates one per group.
`mu_sq_comp_n` sets the completion spacing as for mu_sq (default one per 8
slots at 1 packet per slot). Per-core report: `SQ claims` (`short` = cut to
the room left, `refused` = none), `SQ NOP slots`, `SQ doorbells rung` /
`doorbell busy` (attempts that found the lock held), `SQ comp passes` /
`comp busy`, `SQ slots freed` (claims reaped), and on the group's first
queue `SQ in flight now` (claimed, not completed; announced only with
stride), `SQ foreign CQEs` and `SQ error`, read through
`rte_pmd_mlx5_txq_sw_sq_stats()`; `TX doorbells/s` counts the rings.

Measured 2026-11-04, 128 B, 1 packet per WQE, `-O2` PMD
(`docs/results/sw-sq-pmd-2026-11-04/`, finding 31): two cores on one
software-shared SQ forward 39.2 Mpps (claims) and 40.8 Mpps (stride) at
saturation, the SQ's own rate as under mu_sq (39-43 Mpps), at 99-101 and 110
cycles per packet per core against 79 for an RSS core; four cores on one SQ
stay at the wall (34.8 Mpps); two SQs of two cores forward 61.9 Mpps with the
cores at 96 %. A single flow round-robinned over the two cores by the NIC
comes back in exact order with the stride placement (4 M chunks identical)
and reordered within about a burst with claims (49 % of chunks, extent up to
165). At 8 Mpps with matching nothing is lost in any layout, RTT p50 11-19 us.
Against synthetic work with the `-O3` builds, in the MUSQ2xN layouts (2
shared SQs x N queues, findings 32 and 33,
`docs/results/musq2x2-work-2026-11-02/`): at 2 queues per SQ both placements
forward 0.94 of MUSQ2x2's loss-free rate on average (71.5 and 74 against 75.5
Mpps at 0 ns), a core costing 24 busy cycles per packet more than a mu_sq
lane (32 more than an RSS core); at 4 queues per SQ they equal MUSQ2x4 (72
against 71.5 at 0 ns, 0.97 on average); at 8 they forward 1.23 times
MUSQ2x8 (55 to 65 against 47 to 50 Mpps), the plain SQs draining more than
the mu_sq rings. The stride placement's exact order costs nothing against
claims anywhere. The group's mempool must stay small: sized from `--txd`
per lcore it reached 262,143 mbufs for 4 queues on a 16384 ring and the NIC
then drained the SQ at a third of its rate (a 1 GB DMA working set); the app
sizes it for what the group holds, `--pool-size` overrides. Other frame
sizes and latency are not measured yet.

What the sharing costs (finding 66, `docs/results/swsq-sync-2026-11-30/`,
the `o3el` build): the "equal to mu_sq" figures above hold where the ring's
TX limits. A send pass (one `rte_eth_tx_burst`) costs a sw-sq core 400-770
cycles more than a mu_sq lane and 780-1,300 more than a plain SQ: 7-9 locked
instructions and 4-7 cache-line transfers, on the SQ's lock word (tried
twice a pass), `head`, `comp_head` and the done bitmap. Per packet that is
12-25 cycles at bursts of 32 and 55-93 at bursts of 8, so small bursts and
`--tx-mode immediate` are where it hurts. Where the cores limit, stride
carries 5-11 % less than mu_sq on the same cores (2x2 through NAT: 43.0
against 48.5 Mpps); where the rings limit, the maxima are equal and sw-sq's
cores are about 10 points busier.
On full cores the pass is dearer still (finding 68,
`docs/results/cost-1x2-2026-12-01/`, one flow on one group of two lanes):
27-29 cycles a packet at bursts of 32, so sw-sq carries 12-18 % less than
mu_sq (20.75 against 23.5 Mpps through NAT, 29.25 against 35.5 without
work); per packet a core spends 76 cycles on RSS, 135 on a mu_sq lane in the
configuration of record and 164 on a sw-sq lane before any work.

### Network functions (`--nf`)

`--nf` runs a real, stateless network function on every packet before the
header swap (`src/nf.{hpp,cpp}`), in place of or in addition to the mock
`--work` spin. It acts on the outer Ethernet/IPv4 header and the SPI, so it
works on the requester NIC's encrypted ESP; it never drops a packet or
changes a length, and a packet it cannot handle (not IPv4 with a 20-byte
header, or no table entry) passes unchanged and counts as an NF miss.

| NF | Per packet | Shared table (read-only) | Per lcore |
|---|---|---|---|
| `nat` | static 1:1 destination NAT into 10/8, incremental checksum | `rte_hash` of the population, ~42 MB | – |
| `lb` | Maglev: destination hash picks a service, CRC32C of (src, dst, SPI) a slot, the backend's IP and MAC become the destination | 16 × 65537 slots, 2 MB | backend counts |
| `l3fwd` | `rte_fib` DIR24_8 lookup of the destination, next-hop MACs, TTL − 1 | ~540 K synthetic routes with a BGP-like length mix, ~100 MB | – |
| `stats` | exact match of (destination, SPI) → flow id | `rte_hash` of 2 M flows, ~100 MB | packets and bytes per flow, 34 MB |
| `billing` | longest-prefix match of the destination → subscriber → tariff plan → charge units | `rte_fib` of 1 M subscriber prefixes, ~100 MB | packets, bytes, units per subscriber, 2 MB |

- **Where it runs.** `process_burst` (responder, mu_sq, `--sw-sq`, RSS,
  `--shared-txq`, a distributor master's own share) and `process_tokens`
  (distributor workers) call it once per burst, out of line, behind one
  loop-invariant test, so `--nf none` costs the loops nothing. One TSC pair
  per burst times it: the per-core rows "NF ns/pkt" and "NF misses", CSV
  `nf_cycles`, `nf_pkts`, `nf_miss`.
- **Return path.** The requester matches responses on their destination, so
  an NF may rewrite the destination (it becomes the response's source after
  the `l2l3` swap); `l3fwd` writes the MACs itself and takes `--swap l3`.
- **Traffic.** `--dst-pop` gives both hosts the same population; the
  requester draws each packet's outer destination with Zipf popularity and a
  precomputed header checksum (two stores per packet). With NIC ESP
  (`--esp-encap hw`) the SA is chosen by the source, so one SA keeps one SN
  stream however many destinations it carries; the requester then pins each
  SA's responses to one RX queue, so its order check sees the whole stream.
  The responder needs `--group-hash src` (esp_rr) or `--rss-hash src` to
  keep an SA in one group or on one core.
- **Checks.** After the run, "NF check:" lines compare the summed per-lcore
  counters with the NF's packet count and, outside the distributor, with the
  port's RX counters; `--nf-selftest` checks every NF offline against a
  scalar reference. Measured: `docs/results/nf-transit-2026-11-05/`, finding 34.

### How the DOCA bring-up works

In DOCA mode EAL must not attach the PF itself. The EAL argv is built as
`-l <main>,<workers> --main-lcore ... -a 0000:00:00.0 -a auxiliary:` (the same
shape l3fwd's `pre_parse_args()` produces), then after `rte_eal_init` the PF is
probed through the DOCA DPDK bridge with `dv_flow_en=2,mu_sq_log_grp_size=<log2 group>[,devargs]`
and becomes ethdev port 0. After `rte_eth_dev_start` the steering pipeline is
installed with `l3fwd_doca_pipelines_init_groups(G, N, burst)`: G steering
groups of N queues (one group of all queues without `--musq-groups`), the
root → hash pipe → per-group STEER graph described in "Several groups". In
`--doca-mode none` the PF goes to EAL as
`-a <pci>[,mu_sq_log_grp_size=..][,devargs]`.

### Throughput

Measured ceilings of the responder and the requester, what limits each of them,
and how to reproduce the numbers are in [docs/throughput.md](docs/throughput.md).
In short: one plain RSS responder core forwards ~33 Mpps at 128 B; the port tops
out at ~114 Mpps (128 B) without MPRQ and ~157 Mpps with
`--devargs mprq_en=1,rxqs_min_mprq=1`. Link-level pause must be off on both
ports (`sudo ethtool -a enp23s0f1np1`) or a slow receiver throttles the sender.

## Traffic test with TRex

One script, `scripts/trex_run.py`, with configurable rate, frame size and
duration. Run it from danger51 (it copies itself to danger50 and runs there over
ssh) or directly on danger50 (`/homes/ofekdg/trex_scripts/trex_run.py`; the two
hosts have separate home directories). It starts the TRex server if needed, sends
one burst of `pps x duration` packets and prints TRex's tx/rx/loss as JSON.

```sh
# on danger51: start the DUT, then fire traffic
scripts/run.sh --lcores 2,4,6,8 --doca-mode esp_rr --work fixed:3000 --stats-interval 5 --stats-csv run.csv
scripts/trex_run.py --mode esp --pps 1e6 --duration 10 --frame-size 92
scripts/trex_run.py --mode udp --flows 16 --pps 2e6 --duration 10 --frame-size 1518
scripts/trex_run.py --server-only      # leave the TRex server up for repeated runs
scripts/trex_run.py --stop-server
```

`--mode esp` (IPv4/ESP, incrementing sequence number) matches `--doca-mode esp_rr`;
`--mode udp` (IPv4/UDP, `--flows` source ports) matches `--doca-mode meta_rr` and
plain RSS (`none`). `--frame-size` is bytes on the wire including the FCS (64
minimum; 92 and 1518 are the sizes used in the sweeps). The responder swaps MACs,
so the packets return to TRex's source MAC.

## Telemetry while running

```sh
sudo /homes/ofekdg/prom-dpdk/usertools/dpdk-telemetry.py -f musq
--> /eal/lcore/usage          # busy/total cycles per worker (same accounting as the CPU busy % row)
--> /mlx5/musq/txq_status     # per-lane mu_sq ring state and mu_* diag counters
--> /mlx5/txq/lane_wq         # per-lane WQ status recorded by each lane's own core
--> /ethdev/xstats,0
```

`/mlx5/txq/lane_wq` comes from the prom-dpdk mlx5 PMD (struct `mlx5_txq_lane_tel`,
compile switch `MLX5_MU_LANE_TELEMETRY`, default on). Each TX queue's own core
records, inside its `rte_eth_tx_burst`, the free WQEBBs it found at each
resource check (sum, minimum, log2 histogram, latest), the WQEBBs a post needs
(`room_need`: one lane stride plus the lap pad under mu_sq, 40 for 4 lanes),
checks below that, and calls and packets refused. It writes only its own
cache-aligned record from values the burst already computed, so there are no
cross-core loads on the hot path, and the command reads only those records, not
the lanes' ring indices; a single CPU-bound responder core measured no
difference (33.37 vs 33.30 Mpps at 128 B). Unlike `/mlx5/musq/txq_status`, which
reads each lane's live ring state from the telemetry thread, it is safe to poll
during benchmarks. `scripts/musq_lane_wq.py` prints it as per-interval rates:

```sh
sudo scripts/musq_lane_wq.py -i 1          # Ctrl-C to stop; --raw for one JSON snapshot
```

```
 port/q grp     calls/s refused%  pkts refused/s  free avg free min  need no-room% no-slot%  last free/used
  0/0     4     474,898   14.95%       2,155,892        74        0    40    0.00%   14.95%      36/16348
```

A lane whose `no-slot%` matches its `refused%` is refusing because its share of
the shared ring is full.

The per-epoch lane log (`--lane-epoch-us`) is written lane by lane when the
responder exits. Two scripts read it:

```sh
scripts/lane_epoch_report.py /tmp/lane_epoch.csv --active-only   # summary: RX balance, CPU, TX, skew, rings
scripts/lane_epoch_table.py /tmp/lane_epoch.csv                  # /tmp/lane_epoch_table.csv, one row per epoch
scripts/lane_epoch_table.py /tmp/lane_epoch.csv --long           # /tmp/lane_epoch_long.csv, one row per lane and epoch
```

With `--musq-groups` the CSV header carries `groups=` and `grp_size=` and every
row ends with the lane's `group` column (the lane's TX queue / group size).

The table is sorted by time. The wide form (default) has one row per epoch with
the lanes side by side: packets received, sent and dropped in the epoch, CPU busy
%, free and used WQEBBs, slots ahead of the slowest lane, `cq_free` and `cq_done`,
then group totals and the skew. The long form keeps the original columns, sorted
by `t_us` then lane, and adds the per-epoch packet counts and busy %. Both keep
only the span with traffic unless `--all` is given; `-o` sets the output file.

The CQ columns are the lane's own view of the TX completion queue, read through
`rte_pmd_mlx5_txq_cq_status()` (a PMD without it leaves them at zero; the log's
first line then has `cq=0`):

| column | meaning |
|---|---|
| `cq_ci` | CQ index of the lane's oldest completion request it has not consumed |
| `cq_pi` | CQ index of the next completion request the lane will make. This is the lane's counter, not the NIC's write position |
| `cq_free` | free entries of the lane's share of the CQ: `cqe_s / cq_step - (cq_pi - cq_ci) / cq_step` (both in the log's first line; a mu_sq group shares one CQ and a lane owns one entry in `cq_step`) |
| `cq_done` | of the requests made and not consumed, how many the NIC has already completed. The NIC's position is `cq_ci + cq_done * cq_step` |

`cq_done` is the only column that looks at the NIC's side. A lane makes one
request per `mu_sq_comp_n` slots (8 at one packet per WQE) and may not post
beyond what its CQ share covers, so `cq_free` falls with the free WQEBBs and
reaches zero when the lane sees its ring as full. A large `cq_done` then means
the NIC has finished and the lane has not read it yet; a small one means the NIC
has not finished. Reading it costs up to about 10 reads of the lane's own CQEs
per lane per epoch, so prefer epochs of 100 us or more when CPU cost is measured.

### Doorbell rate

The prom-dpdk mlx5 PMD counts every write to the doorbell register (the rings a
single queue makes for its sibling lanes included). The responder shows it per
core in every stats interval as `TX doorbells/s` and `TX pkts/doorbell` (WQEs
per doorbell at one packet per WQE), the per-epoch log has the cumulative count
in `doorbells` (`scripts/lane_epoch_table.py` gives the count per epoch as
`db<lane>`, `scripts/lane_epoch_report.py` the rate and slots per doorbell per
lane), and `sudo scripts/musq_lane_wq.py` prints `db/s` and `pkts/db`. The rows
are missing in a build that cannot see the PMD's counters (no-DOCA builds, the
stock PMD).

By default the PMD rings once per send pass: once per `rte_eth_tx_burst` call
when the ring has room, and once per 8 packets when a full ring makes a call
take several passes. `--db-wqes N` replaces that with one doorbell every N WQEs
of a lane, so the rate can be lowered (64, 128, ...) or raised (8, 16) at any
load:

```sh
scripts/run.sh --lcores 2,4 --doca-mode esp_rr --pkts-per-wqe 1 --txd 8192 --rxd 4096 --db-wqes 64
```

WQEs a lane has posted beyond the last doorbell are not sent until the next
one, and the other lanes wait for them too. A lane that posts nothing for
`--tx-drain-us` (100 µs) therefore sends the PMD a burst of no packets, which
makes it ring for what is held back; under continuous traffic that never fires.

## Output

Every `--stats-interval` and once at exit:

- Responder summary: RX and TX pps and wire Gbps (bytes + 4 B FCS per packet) for
  the window and as a run average, the rate offered at the port
  (`rx_phy_packets`), packets the NIC dropped before any RX queue
  (`rx_prio0_buf_discard_packets`, the NIC failing to DMA into host memory), RX
  missed (RX queue out of buffers) and received-but-not-forwarded packets. The run
  average counts from the start of measurement, so it includes any time before
  traffic arrived; use `--warmup` or read the window rate. CSV rows use scope
  `summary`.
- Port table from `rte_eth_stats`: RX/TX packets (total, +window, pps), bytes and
  bandwidth, RX errors/missed/nombuf, TX errors.
- Non-zero xstats deltas (per `--xstats`).
- Per-core table: RX/TX pps and totals, TX drops, TX doorbells/s and packets per
  doorbell (prom-dpdk PMD, see "Doorbell rate"), non-IPv4 packets, CPU busy/idle %
  (cycles of loop iterations that handled packets vs. empty polls, including the
  mock work), cycles/pkt, work µs/pkt, average RX burst size, full RX bursts.

## Requester role (phase 2): the built-in traffic generator

`--role requester` turns the same binary into a korba-style paced request
generator with RTT measurement, replacing TRex. It runs on danger50 against the
responder on danger51. Each requester lcore paces its own request stream, stamps
every request with a unique id and a service time (`request_header`, korba's
18-byte header: magic, id, `processing_time_us`), and polls its own RX queue for
responses. The responder must run with `--work header` so it spins for the time
carried in each request and flips the magic to "response".

Build on danger50 (its home directory is separate; this syncs the tree and builds
the no-DOCA variant against the system DPDK in `/opt/mellanox/dpdk`):

```sh
scripts/remote_build.sh danger50 /opt/mellanox/dpdk dpdk/pmds-26.1
```

Run:

```sh
# danger51: responder, honouring the per-request service time
scripts/run.sh --lcores 2,4,6,8 --doca-mode esp_rr --work header --tx-mode immediate --stats-interval 5

# danger50: requester, 4 lcores x 250 kps, ESP frames, 3 us service time, 30 s
ssh danger50 /homes/ofekdg/musq-testapp/scripts/run.sh --role requester --lcores 2,4,6,8 \
    --doca-mode none --musq-group 0 --traffic esp --rps 250000 --service-time fixed:3000 \
    --frame-size 92 --warmup 2 --duration 30 --stats-interval 5 --stats-csv req.csv
```

Requester options:

| option | default | meaning |
|---|---|---|
| `--rps` | 1000000 | requests per second **per requester lcore** (korba semantics); the total is printed at start |
| `--service-time` | `fixed:0` | service time asked of the responder: `fixed:<ns>`, `bimodal:<lo>/<hi>/<pct_hi>`, `exp:<mean>` (ns spec like `--work`, sent as whole microseconds) |
| `--traffic` | `esp` | `esp`: IPv4 proto 50 with SPI + incrementing SN, then the header (for `--doca-mode esp_rr`). `udp`: IPv4/UDP with the header as payload (for `meta_rr` / plain RSS) |
| `--frame-size` | 92 | bytes on the wire incl. FCS, 64..1518 |
| `--dst-mac`, `--src-mac` | `f4:20:4d:24:44:86`, port MAC | |
| `--src-ip`, `--dst-ip` | 1.1.1.1, 2.2.2.2 | with `--rx-steer flow`/`rss` lcore *i* sends from `src-ip + i` |
| `--sport`, `--dport` | 1025-1040, 12345 | udp: port or range, cycled per packet (spreads over the DUT's RSS queues) |
| `--tracker-size` | 1048576 | outstanding-request slots per lcore (power of 2) |
| `--tx-fill` | `prefill` | `prefill`: a dedicated TX mbuf pool per lcore; the frame template and the lengths are written into every mbuf once at start-up, mbufs are taken with `rte_mempool_get_bulk` (no per-mbuf reset) and only the per-request fields are written per packet (request id, source port / ESP SN, and the destination port / service time only when they vary). `copy`: `rte_pktmbuf_alloc_bulk` + `rte_memcpy` of the whole template per packet (korba behaviour) |
| `--rx-steer` | `flow` | `flow`: each lcore uses its own source IP and an ingress rte_flow rule (IPv4 dst = that IP → its queue) returns its responses to its own queue. `rss`: per-lcore source IP, plain RSS decides the queue. `none`: one source IP (ESP responses then all land on one queue) With `--esp-encap hw` DOCA Flow steers the responses: each source address's go to the lcores that send from it, hashed on the IPv4 pair only with `flow` (one queue per address in practice), and on the UDP/TCP ports too with `rss`, so plain responses (a DUT that strips ESP) spread over the address's lcores, each (lcore, port) sequence whole on one queue; the ESP SN check then needs `flow` |
| `--esp-encap` | `sw` | `--traffic esp` only. `sw`: the lcores write the ESP header and sequence number; nothing is encrypted. `hw`: the lcores send plain UDP frames and the NIC encapsulates and encrypts them (see "ESP encapsulation by the NIC") |
| `--esp-sa` | `lcore` | `--esp-encap hw`: `lcore` = one IPsec SA per lcore, i.e. its own SPI (`--esp-spi` + lcore index) and its own sequence-number counter in the NIC (needs distinct source IPs: `--rx-steer flow\|rss` or `--src-ips`). `port` = one SA and one SN counter over all lcores together, the original mode; not against a responder with `--musq-groups` > 1, whose hash would split that one SN stream over the groups |
| `--esp-spi` | `0x1000` | `--traffic esp`: SPI base; lcore i writes (sw) or gets (hw) base + i with `--esp-sa lcore`, the base alone with `--esp-sa port` |
| `--src-ips` | | source IPv4 addresses, comma separated, instead of `--src-ip` + lcore index: one per lcore in lcore order, or fewer, the lcores then split evenly over them (consecutive lcores share an address; needs `--esp-encap hw`, where the lcores on one address share one SA and one SN counter in the NIC and so form one flow). Pick them from the responder's `--hash-probe` log so that each flow lands in its own mu_sq group |
| `--rps-per-src` | | with `--src-ips`: requests per second for each address, comma separated (`50e6,10e6`), split evenly over the lcores sending from it, instead of `--rps` per lcore; 0 = that address sends nothing. For uneven load on the responder's flows |
| `--rps-steps` | | with `--src-ips`: a rate schedule, `<t>:<rate>,<rate>,.../<t>:...`, one rate per address in each step, t seconds after the requester's first packet (the first lcore in its loop sets the clock for all), e.g. `0:18e6,0/3:18e6,18e6/11:30e6,30e6` (B joins at 3 s, both grow at 11 s). Before the first step `--rps-per-src` or `--rps` holds; worker 0 logs each step (`requester: rate step N at T s`). Not with `--tx-file` or `--tx-trace` |
| `--tx-on-off` | | `<on_us>/<off_us>`: every lcore sends at `--rps` only in the on windows of one TSC grid common to all lcores (they pause together, so the DUT's lanes see every burst at once) and only receives in the off windows; the ESP SNs run on. A response whose RTT exceeds the off window is counted as late; a summary per lcore is logged at exit |
| `--tx-trace` | | replay a trace (`docs/results/trace-nat-2026-11-07/harness/trace_convert.py`: IPv4 TCP/UDP headers, sizes, flow ids) instead of one flow. With `--esp-encap hw --esp-sa port`: each flow stays on one lcore in trace order and carries its own sequence, checked per flow on return (rows "Flow reorders"); the responses are RSS-hashed over all lcores. With `--esp-sa lcore --src-ips`: each lcore sends from its own address under that address's SA, so the trace splits into one SA, one unbroken SN stream, per address (for example one per mu_sq group with the DUT's `--group-hash src`; findings 36, 41) |
| `--trace-sizes` / `--trace-pace` | `fixed` / `proportional` | `--tx-trace`: frame sizes `fixed` (every frame `--frame-size` on the wire) or `real` (the trace's sizes, at least 120 B with the NIC's ESP); pacing `proportional` (each lcore at `--rps` × lcores × its share of the trace's packets, so the trace's mix holds in time) or `equal` (every lcore at `--rps`) |
| `--trace-gap-log` | 0 | `--tx-trace`, diagnostic: at exit, describe (addresses, ports, protocol, TCP flags, size) the first N packets per lcore whose flow came back with a gap |
| `--no-esp-sn-check` | off | `--traffic esp`: do not check that each lcore's responses come back with increasing ESP sequence numbers (see "Several groups") |
| `--tx-file` | (off) | stream correctness test: every requester lcore sends this file once, as its own flow, one chunk per request (`[8 B chunk index][file bytes]`, ESP SN = chunk index; 184 file bytes per 256 B frame), then only receives. Requests the requester's own TX refuses are sent again with the same SN |
| `--rx-record` | (off) | with `--tx-file`: record what comes back on each lcore's queue, in arrival order, to `<prefix>.w<worker>.data` (chunk bytes), `.idx` (uint64 chunk index per arrival) and `.json`, written at exit; compare with `scripts/stream_compare.py` |

The requester needs `--doca-mode none --musq-group 0` and therefore the
`build-nodoca` binary (`run.sh` selects it automatically for `--role requester`).

How matching works: request ids are `[owner lcore : 16 bits][sequence : 48 bits]`;
the slot is the low bits of the sequence. With the default `--rx-steer flow` the
responder's address swap brings every response back to the owner's own queue
(source IP `src-ip + lcore index`, one rte_flow rule per lcore), so matching is
local. A response that still arrives on another lcore (`--rx-steer rss|none`,
or traffic that misses the rules) is looked up in the owner's tracker by the
receiving lcore, which records the RTT in its own histogram and marks the slot
done. A request counts as **lost** when its slot is reused while still
outstanding (after `--tracker-size` further requests from that lcore), as
**unmatched** when a response carries an id that is no longer outstanding
(late, duplicate or stale). Without steering, ESP responses have no L4 ports,
so RSS puts them all on one queue: that lcore then does all the matching and
caps the whole run at ~7.5 M responses/s, while cross-lcore completions
cost roughly twice a local one (numbers in [docs/throughput.md](docs/throughput.md)).

Requester output adds per-core rows (Req sent, Resp matched, Resp unmatched, Req
lost, Batches capped, Non-response RX; with `--traffic esp` also ESP SN reorders,
ESP SN max back, ESP SN gap pkts and ESP foreign SPI, see "Several groups") and
an RTT table (samples, min, mean, p50,
p90, p99, p99.9, p99.99, max in µs) merged over all lcores and per lcore,
cumulative since the measurement start (after `--warmup`). CSV rows use scope
`rtt`.

Requester throughput: one lcore sends ~74 Mpps at 128 B and ~45 Mpps at 512 B;
two or more lcores reach the PCIe Gen4 x16 limit at 512 B (~55 Mpps / 225 Gbps).
For the pure-TX recipe (stopped responder, `--dst-mac 02:00:00:00:00:01`), the
per-lcore breakdown and the matching limits see [docs/throughput.md](docs/throughput.md).

Latency note: with the responder in the default `--tx-mode accumulate`, a
response waits in the TX buffer until 32 packets are collected or the 100 µs
drain timer fires, so RTT p99 sits at ~100 µs regardless of service time. Use
`--tx-mode immediate` (or a small `--tx-drain-us`) on the responder when RTT is
the metric; use `accumulate` when reproducing l3fwd's mu_sq slot behaviour.

### ESP encapsulation by the NIC (`--esp-encap hw`)

```sh
# danger50; scripts/run.sh switches to build-esphw/ (built by scripts/remote_build.sh)
scripts/run.sh --role requester --lcores 2,4 --doca-mode none --musq-group 0 \
  --traffic esp --frame-size 256 --rps 17100000 --warmup 1 --duration 10 --esp-encap hw
```

The lcores build a plain IPv4/UDP frame (request header inside) and the NIC turns
it into ESP transport mode on the way out: it inserts the SPI, a sequence number
it counts itself, an 8 B IV, the trailer and a 16 B ICV, encrypts the payload
with AES-GCM-128 and fixes the IPv4 protocol, length and checksum. This is the
NIC's IPsec packet offload, programmed through the system DOCA Flow
([src/esp_hw.cpp](src/esp_hw.cpp)): by default (`--esp-sa lcore`) one SA per
source IP, i.e. per lcore, selected by an egress rule on the source IP, and one
ingress rule per source IP that returns the responses to their owner's queue
(DOCA Flow replaces the rte_flow rule of the software mode). `--esp-sa port` is
the original mode: one SA for the whole port, applied to every IPv4 packet any
lcore sends.

- **Sequence numbers.** With `--esp-sa lcore` every lcore's packets carry their
  own SPI (`--esp-spi` + lcore index) and are numbered 0, 1, 2, .. by their own
  NIC counter in the order they leave: one lcore is one SA is one flow, as in
  the software mode. With `--esp-sa port` one counter runs over all lcores
  together, so an lcore's packets carry the numbers its bursts happened to get,
  not a run of its own; never use it against a responder with several mu_sq
  groups (see "Several groups"). The lcores keep their own source IPs with
  `--rx-steer flow|rss` (or `--src-ips`); those select the SA and steer the
  responses.
- **Frame size.** The encapsulated frame grows in steps of 4 B (ESP padding), so
  the wire frame is `--frame-size` or up to 3 B shorter: 254 B for 256 (the
  lcores send 220 B incl. FCS). The startup log gives both sizes, and the first
  four responses per lcore are described in the log (size, protocol, SPI, SN).
- **Responses stay encrypted.** Nothing decrypts them, so they are counted but
  not matched ("Non-response RX"), and there is no RTT. With an `esp_rr`
  responder that is the same as in the software mode.
- **Counters.** The port and per-queue TX byte counters are the plain frames;
  `tx_phy_bytes` and "TX Gbps (wire)" are the encapsulated ones. The NIC's count
  of encapsulated packets is logged at exit.
- Not with `--tx-file` (the file test sets the SN itself). The key is a fixed
  test key.

### Stream correctness test (`--tx-file` / `--rx-record`)

Sends a file through the DUT and checks that each flow comes back complete,
once, in order and unmodified:

```bash
# danger50: a random input whose size is a multiple of the 184 B chunk (256 B frames)
mkdir -p /dev/shm/musq-file && head -c $((184 * 16000000)) /dev/urandom > /dev/shm/musq-file/in.bin
# danger51: the DUT, e.g. mu_sq with 1-packet slots
scripts/run.sh --lcores 2,4 --doca-mode esp_rr --pkts-per-wqe 1 --txd 8192 --rxd 4096
# danger50: one flow (one lcore) at 8 Mpps; the deep RX ring and 512 bursts keep the requester from missing packets
scripts/run.sh --role requester --lcores 2 --doca-mode none --musq-group 0 --traffic esp --frame-size 256 \
  --rps 8000000 --duration 4 --rxd 8192 --txd 4096 --rx-burst 512 --tx-burst 512 \
  --tx-file /dev/shm/musq-file/in.bin --rx-record /dev/shm/musq-file/run
scripts/stream_compare.py /dev/shm/musq-file/in.bin /dev/shm/musq-file/run.w0   # VERDICT: IDENTICAL / DIFFERENT
cmp /dev/shm/musq-file/in.bin /dev/shm/musq-file/run.w0.data                     # the same, byte for byte
```

`stream_compare.py` classifies every arrival (in order, reordered with its
extent, gap, duplicate, bad index, corrupted) and lists missing chunks. Any loss
anywhere shows as missing chunks, so check the requester's "RX missed" (its own
NIC) and the responder's "TX drops" before blaming the DUT. Results of the
2026-10-05 matrix (2.9 GB per flow) are in
[docs/musq-investigation.md](docs/musq-investigation.md).

Reference run (2026-09-25): 2 requester lcores x 200 kps ESP, 3 µs service, responder
esp_rr with 2 lanes in accumulate mode: 8,007,681 requests, all matched, 0 lost,
RTT p50 58 µs / p99 104 µs; responder work 3.00 µs/pkt, busy 39.5 % per core.

## Notes

- Stale run dir after a crash: `sudo rm -rf /var/run/dpdk/musq`.
- Only one process can own the PF: stop any l3fwd/korba (danger51) or TRex
  (danger50, `scripts/trex_run.py --stop-server`) first.

## Layout

```
src/app.hpp        shared types, config struct, per-worker stats
src/config.cpp     cxxopts CLI, validation, EAL argv construction
src/bringup.cpp    DOCA probe/init, mempools, port configuration
src/work.hpp       mock work sampler (fixed/bimodal/exp/header) and busy spin
src/forward.hpp    per-packet helpers shared by the loops: tx send/flush, header swap, mock work
src/responder.cpp  worker loop: rx burst -> work -> header swap -> tx
src/dist.cpp       software distributor (--masters): master loop (rx, deal, collect in order, tx; the two halves on two lcores with --tx-masters) and worker loop
src/shq.cpp        software shared TX queue (--shared-txq): N cores on one TX queue through a ring of claimed slots with a done bitmap (shRing-style, whoever finds done slots at the head sends them) or a spinlock
                   (--sw-sq is the same scheme inside the prom-dpdk mlx5 PMD, devarg sw_sq_log_grp_size: src/lane_epoch.cpp reads its counters, src/config.cpp passes the devarg)
src/requester.cpp  requester role: paced generation, request tracking, cross-lcore RTT completion
src/stats.cpp      port/xstats/per-core reporting, CSV, lcore usage callback
src/main.cpp       bring-up order, monitor loop, shutdown
scripts/run.sh     sudo env -i wrapper with LD_LIBRARY_PATH
scripts/trex_run.py    TRex burst generator (pps, frame size, duration, esp/udp); runs on danger50, launchable from danger51
scripts/remote_build.sh  rsync the tree to danger50 and build the no-DOCA binary there
scripts/musq_lane_wq.py  per-lane TX WQ status from the /mlx5/txq/lane_wq PMD telemetry
scripts/lane_epoch_report.py  per-lane RX per epoch and balance, lane skew, drift and timeline from a --lane-epoch-us CSV
scripts/lane_epoch_table.py   the same CSV as one table sorted by time (wide: one row per epoch; --long: per lane)
scripts/stream_compare.py     --tx-file/--rx-record stream check: order, loss, duplicates, corruption per flow
src/lane_epoch.cpp   per-epoch lane status log (lane-owned records on a common TSC grid)
docs/throughput.md       measured requester/responder throughput, limits and recipes
docs/musq-investigation.md  status of the mu_sq TX-drop / lane-skew investigation, next steps
third_party/hdr_histogram  HdrHistogram_c core (RTT percentiles)
```
