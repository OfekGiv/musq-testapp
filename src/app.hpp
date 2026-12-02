/* SPDX-License-Identifier: BSD-3-Clause
 *
 * musq-testapp: receive-then-send-back DPDK test application for the mu_sq
 * (multi-user SQ, "PROM") mlx5 PMD feature and its DOCA Flow steering.
 * Shared types used by every module.
 */
#pragma once

#include <rte_common.h>
#include <rte_log.h>
#include <rte_mbuf.h>
#include <rte_mempool.h>
#include <rte_lcore.h>

#include <atomic>
#include <cstdint>
#include <string>
#include <vector>

#define RTE_LOGTYPE_MUSQ RTE_LOGTYPE_USER2
#define APP_LOG(level, ...) RTE_LOG(level, MUSQ, __VA_ARGS__)
#define APP_LOG_INFO(fmt, ...) APP_LOG(INFO, fmt "\n", ##__VA_ARGS__)
#define APP_LOG_WARN(fmt, ...) APP_LOG(WARNING, fmt "\n", ##__VA_ARGS__)
#define APP_LOG_ERR(fmt, ...) APP_LOG(ERR, fmt "\n", ##__VA_ARGS__)

/* Array capacity for RX/TX bursts; the configured bursts must be <= this. */
constexpr uint16_t MAX_BURST = 512;
/* mlx5 mu_sq eMPW slot size (MLX5_MU_EMPW_PKTS in drivers/net/mlx5/mlx5.h). */
constexpr uint16_t MUSQ_EMPW_PKTS = 32;
constexpr uint16_t MUSQ_MAX_GROUP = 128; /* MLX5_MU_SQ_LOG_GRP_MAX_SIZE = 7 */
/* Most mu_sq groups (shared rings) on the port; the NIC's hash pipe needs a
 * power of 2 of them. */
constexpr unsigned MUSQ_MAX_GROUPS = 64;
/* Most TX queues (mu_sq lanes) one responder lcore can post to (--tx-lanes). */
constexpr unsigned MAX_TX_LANES = 8;
/* Most RX queues one responder lcore polls (--rx-queues). */
constexpr unsigned MAX_RX_QUEUES = 8;
/* Most worker lcores one software-distributor master deals to (--masters). */
constexpr unsigned MAX_DIST_WORKERS = 16;
/* Most worker lcores on one software shared TX queue (--shared-txq). */
constexpr unsigned MAX_SHQ_CORES = 16;

enum class DocaMode { None, MetaRr, EspRr, EspRss };
enum class TxMode { Immediate, Accumulate };
/* L3: swap the IPv4 addresses (and UDP ports) but not the MACs, for an NF that
 * writes the MACs itself (--nf l3fwd). */
enum class SwapMode { L2L3, L2, None, L3 };
enum class Role { Responder, Requester };
enum class WorkKind { Fixed, Bimodal, Exp, Header };
enum class XstatsMode { Filtered, All, Final };
enum class TrafficKind { Udp, Esp };
/* Requester: how responses reach the lcore that owns the request. */
enum class RxSteer { Flow, Rss, None };
/* Requester: how a request frame is produced from the template. */
enum class TxFill { Prefill, Copy };
/* Software distributor (--masters): how a master restores the arrival order
 * (rr: deal and collect round robin, the order is implicit; seqn: sequence
 * numbers and a reorder buffer), which worker gets the next chunk (rr, or lb =
 * the one with the fewest packets in flight), and an lcore's part in it. */
enum class DistOrder { Rr, Seqn };
enum class DistDeal { Rr, Lb };
enum class DistRole { None, Master, Worker, TxMaster };
/* Software shared TX queue (--shared-txq, shq.hpp): how the lcores on one
 * queue synchronise (a shared ring with a done bitmap, or a spinlock around
 * each core's own sends), and when a core claims its slots of the ring
 * (right after its RX burst, before the per-packet work, or after it). */
enum class ShqSync { Bitmap, Lock };
enum class ShqReserve { Rx, Tx };
/* --nf: the real network function a responder runs on every packet before the
 * header swap (nf.hpp). All shared tables are read-only after start-up; stats
 * and billing write only per-lcore counter tables. */
enum class NfKind { None, Nat, Lb, L3fwd, Stats, Billing };

struct WorkSpec {
    WorkKind kind = WorkKind::Fixed;
    uint64_t lo_ns = 0;   /* fixed: the value; bimodal: low; exp: mean */
    uint64_t hi_ns = 0;   /* bimodal: high */
    uint32_t pct_hi = 0;  /* bimodal: percent of packets that get hi_ns */
};

struct AppConfig {
    std::string pci = "0000:17:00.1";
    std::string devargs;            /* extra mlx5 devargs */
    int musq_group = -1;            /* lanes per group: -1 = auto (TX queues / groups), 0 = off */
    /* mu_sq groups on the port, each its own shared ring: group g = TX queues
     * g*N .. g*N+N-1 (N = musq_group_eff()); the PMD derives the count from
     * the TX queues and the group size. In a DOCA mode the NIC hashes a flow
     * (outer IPv4 src + dst) to one group and round-robins inside it. */
    unsigned musq_groups = 1;
    /* --hash-probe: log at start which group the flows src..src+n-1 -> dst
     * land in (the requester's src_ip + lcore index convention). */
    std::string hash_probe_src, hash_probe_dst;
    unsigned hash_probe_n = 0;
    std::vector<unsigned> lcores;   /* worker lcores */
    unsigned main_lcore = 0;
    DocaMode doca_mode = DocaMode::EspRr;
    uint16_t doca_group = 1;
    uint16_t rx_burst = 32;
    uint16_t tx_burst = 32;
    TxMode tx_mode = TxMode::Accumulate;
    uint64_t tx_drain_us = 100;
    WorkSpec work;
    SwapMode swap = SwapMode::L2L3;
    uint16_t rxd = 1024;
    uint16_t txd = 1024;
    bool per_lcore_pool = true;
    unsigned pool_size = 0;         /* mbufs per pool, 0 = sized from the rings (bringup.cpp pool_size_for) */
    bool promisc = true;
    double duration_s = 0;
    double warmup_s = 0;
    double stats_interval_s = 1.0;
    std::string stats_csv;
    XstatsMode xstats = XstatsMode::Filtered;
    Role role = Role::Responder;
    std::string file_prefix = "musq";
    int log_level = 7;
    std::string eal_args;
    bool dry_run = false;

    /* requester role (phase 2) */
    uint64_t rps = 1000000;             /* per requester lcore */
    /* --tx-on-off: send only in the on windows of one TSC grid common to every lcore (all pause together);
     * 0/0 = always on */
    uint32_t tx_on_us = 0, tx_off_us = 0;
    WorkSpec service_time;              /* ns spec, sent on the wire in us */
    TrafficKind traffic = TrafficKind::Esp;
    uint16_t frame_size = 92;           /* on the wire incl. FCS */
    std::string dst_mac = "f4:20:4d:24:44:86";
    std::string src_mac;                /* empty = port MAC */
    std::string src_ip = "1.1.1.1";        /* base; flow/rss steer: + worker index per lcore */
    std::string dst_ip = "2.2.2.2";
    uint16_t sport_lo = 1025, sport_hi = 1040;
    uint16_t dport_lo = 12345, dport_hi = 12345;
    uint32_t tracker_size = 1u << 20;   /* outstanding-request slots per lcore, power of 2 */
    RxSteer rx_steer = RxSteer::Flow;   /* flow: per-lcore src IP + rte_flow dst IP -> owner queue */
    TxFill tx_fill = TxFill::Prefill;   /* prefill: TX-only pool, template written once per mbuf */
    /* --traffic esp: false = the lcores write the ESP header and sequence
     * number themselves (nothing is encrypted); true = they send plain UDP
     * frames and the NIC encapsulates and encrypts them (IPsec packet offload,
     * see esp_hw.hpp), with the sequence number counted by the NIC. */
    bool esp_hw = false;
    /* --esp-encap hw: one IPsec SA, i.e. one SPI and one NIC sequence-number
     * counter, per lcore (true; SPI = esp_spi + lcore index, which the sw
     * encap writes as well) or one SA for the whole port (false, the original
     * mode: one SN stream over all lcores). */
    bool esp_sa_per_lcore = true;
    uint32_t esp_spi = 0x1000;
    /* Explicit source IPv4 per lcore (as many as lcores) instead of
     * src_ip + lcore index: to pick flows that land in distinct mu_sq groups
     * of the responder (its --hash-probe). */
    std::vector<std::string> src_ips;
    /* --rps-per-src: requests per second for each --src-ips address, split
     * evenly over the lcores that send from it (instead of --rps per lcore):
     * uneven load on the responder's flows. 0 = that address sends nothing. */
    std::vector<uint64_t> src_rps;
    /* --rps-steps: the rates of the --src-ips addresses change at these times (seconds from the requester's
     * first packet), one rate per address in each step; before the first step --rps-per-src (or --rps) holds. */
    struct RpsStep {
        double t = 0;
        std::vector<uint64_t> rps;
    };
    std::vector<RpsStep> rps_steps;
    /* --traffic esp: check that each lcore's responses come back with
     * increasing ESP sequence numbers (the SPI and SN are clear text, also
     * with hw encap), counting reorders and gaps: the order proof. */
    bool esp_sn_check = true;
    /* Stream correctness test: every requester lcore sends this file once, as
     * its own flow, one chunk per request ([8 B chunk index][file bytes]), and
     * stops sending when it is done. */
    std::string tx_file;
    /* Record what comes back on each requester lcore's queue, in arrival
     * order, to <prefix>.w<worker>.{data,idx,json} at exit (see
     * scripts/stream_compare.py). */
    std::string rx_record;

    /* Packets per TX WQE: 32 = multi-packet WQEs (mu_sq 32-packet slots of 9
     * WQEBBs, or eMPW without mu_sq); 1 = one packet per WQE (mu_sq 1-packet
     * slots of 1 WQEBB, which is a separate PMD build picked by scripts/run.sh,
     * or txq_mpw_en=0 without mu_sq). */
    unsigned pkts_per_wqe = 32;

    /* Responder, one worker lcore: TX queues (mu_sq lanes) that lcore posts
     * to, dealing the packets to them in turn. 1 = one TX queue per worker. */
    unsigned tx_lanes = 1;

    /* Responder, --doca-mode none: RX queues per worker lcore, polled in
     * turn; RSS spreads the traffic over all workers' queues. TX is not
     * affected (one TX queue per worker, or --tx-lanes). */
    unsigned rx_queues = 1;

    /* Responder with mu_sq: the PMD rings a lane's doorbell once every this
     * many WQEs (mu_sq slots) the lane posts, through the mlx5 devarg
     * mu_sq_db_wqes. 0 = the PMD's own rule, one doorbell per send pass. */
    unsigned db_wqes = 0;

    /* Software distributor (responder): master lcores that receive, deal the
     * packets to the worker lcores (--lcores, split evenly among the masters in
     * lcore order) over rings, take them back in arrival order and send them
     * on their own TX queue; the workers only process packets. Empty = off,
     * every lcore in --lcores runs the whole path itself (see dist.hpp). */
    std::vector<unsigned> masters;
    /* --tx-masters: one lcore per master, paired in lcore order, that takes
     * over the collecting and sending half of that master (a two-stage
     * pipeline); the master then only receives and deals. Empty = off. */
    std::vector<unsigned> tx_masters;
    DistOrder dist_order = DistOrder::Rr;
    DistDeal dist_deal = DistDeal::Rr;
    unsigned dist_chunk = 32;   /* consecutive packets dealt to one worker before moving on */
    unsigned dist_ring = 2048;  /* entries of each master <-> worker ring (power of 2) */
    /* --dist-self: the master processes up to this many packets per deal
     * cycle itself (one more slot in the round robin) whenever a worker has
     * at least dist_self_backlog packets outstanding, i.e. the workers are
     * the limit and the master has cycles to spare. 0 = off. */
    unsigned dist_self = 0;
    unsigned dist_self_backlog = 128;  /* tokens waiting in some worker's input ring */
    unsigned dist_self_idle = 5;       /* percent of the master's recent passes that were idle */

    /* Software shared TX queue (responder, shq.hpp): every this many worker
     * lcores, consecutive in lcore order, share one TX queue (0 = off; 1 is
     * refused, it is the plain layout). Each keeps its own RX queue(s). */
    unsigned shared_txq = 0;
    ShqSync shq_sync = ShqSync::Bitmap;
    ShqReserve shq_reserve = ShqReserve::Rx;
    unsigned shq_ring = 4096;          /* slots of each shared ring (bitmap), power of 2 */

    /* The mlx5 PMD's software-shared SQ (prom-dpdk devarg sw_sq_log_grp_size):
     * every this many worker lcores' TX queues post into one hardware SQ,
     * synchronised in the PMD by a claimed-slot bitmap (0 = off). The queue
     * layout is mu_sq's (groups of N lanes); mu_sq itself stays off. */
    unsigned sw_sq = 0;
    /* --sw-sq-stride: queue i's k-th packet goes to slot k*N+i (mu_sq's
     * placement, no claims; order kept under round-robin steering, a lagging
     * queue holds the ring) instead of slots claimed in burst order. */
    bool sw_sq_stride = false;
    /* --plain-lcores N (responder, --doca-mode none, beside mu_sq or --sw-sq groups): the last N of --lcores stay
     * outside the groups. Each has one RX queue and one ordinary TX queue, an SQ of its own, after the groups'
     * queues (prom-dpdk devarg sq_grp_txqs, the elastic copy's PMD only). The mixed port that the RSS fallback of
     * the elastic plan needs: a group's ring and plain queues side by side. */
    unsigned plain_lcores = 0;

    /* Destination population (pop.hpp), the same on both hosts: dst_pop
     * addresses scattered over unicast space by dst_seed. The requester draws
     * each packet's outer destination from it (Zipf with exponent dst_zipf,
     * 0 = uniform, from a per-lcore sequence of dst_seq draws); the responder's
     * NF tables are built for it. 0 = off (one fixed --dst-ip). */
    uint32_t dst_pop = 0;
    uint64_t dst_seed = 1;
    double dst_zipf = 0.99;
    uint32_t dst_seq = 1u << 20;
    /* Requester, --traffic esp --esp-encap sw: the drawn destination goes to
     * an inner IPv4/UDP header after the ESP SPI/SN (plaintext, a tunnel
     * carrying many flows) instead of the outer header, which then stays
     * fixed per SA (--dst-inner). */
    bool dst_inner = false;

    /* --nf and its tables (nf.cpp). */
    NfKind nf = NfKind::None;
    unsigned nf_lb_services = 16;     /* LB: services (a destination hash picks one), power of 2 */
    unsigned nf_lb_backends = 64;     /* LB: backends per service */
    unsigned nf_lb_pool = 1024;       /* LB: distinct backends the services draw from */
    unsigned nf_lb_table = 65537;     /* LB: Maglev lookup table size per service, prime */
    unsigned nf_routes = 524288;      /* l3fwd: synthetic routes /8../24 */
    unsigned nf_long_routes = 16384;  /* l3fwd: routes /25../32 anchored at population addresses */
    unsigned nf_nexthops = 256;       /* l3fwd: next-hop table entries */
    std::string nf_nh_mac;            /* l3fwd: the next hops' MAC (the requester's port) */
    bool nf_fib_vector = true;        /* l3fwd: rte_fib AVX-512 lookup (EAL SIMD width 512) */
    uint32_t nf_spi_base = 0x1000;    /* stats: the SPIs the flows use, base .. base + n - 1 */
    unsigned nf_spi_n = 2;
    unsigned nf_bill_subs = 65536;    /* billing: subscribers */
    unsigned nf_bill_plans = 16;      /* billing: tariff plans */
    uint64_t nf_selftest = 0;         /* packets for the offline NF self-test, 0 = off */
    /* esp_rr with --musq-groups > 1: the NIC's group hash takes the outer
     * IPv4 source only (DOCA_PIPELINES_GROUP_HASH=src), so one SA whose
     * destinations vary stays in one group. */
    bool group_hash_src = false;
    /* --esp-decap nic: the NIC decrypts the requester's ESP and strips it after
     * the SN steering (DOCA_PIPELINES_ESP_DECAP); always on in esp_rss. */
    bool esp_decap = false;
    /* --esp-decap keep | app: the NIC decrypts but leaves the ESP layer on the packet (DOCA_PIPELINES_ESP_DECAP=keep,
     * the elastic pipelines SDK), so the SPI and the SN are still in it. keep: the app leaves the layer as well
     * (the packet goes back with ESP around the plain payload: a diagnostic). app: the app strips it
     * (esp_strip.hpp; the elastic loop only), after it has kept the SPI and the SN in the mbuf for the lane. */
    bool esp_keep = false;
    bool esp_strip = false;
    /* --sn-source mac: the NIC copies the ESP SN and 16 SPI bits into the packet's destination MAC address ahead
     * of any decap (the elastic pipelines SDK, DOCA_PIPELINES_SN_MAC), and the lane reads them there (sn_mac.hpp;
     * the elastic loop only) and writes the port's own address back. --sn-mac-layout: where they are in the six
     * bytes (0: SN big-endian in bytes 2-5, the SPI bits in bytes 0-1; 1: SN in bytes 0-3, SPI bits in 4-5; 2 and
     * 3: the same with the SN byte-swapped). With the ESP header still on the packet every layout is checked
     * against it (rows "SN in MAC ..."). */
    bool sn_mac = false;
    unsigned sn_mac_layout = 0;
    /* --sn-source pmd (with --sn-recovery pmd, behind --esp-decap nic): the NIC copies the SN into the destination
     * MAC as for mac (sn_mac is set too), and the PMD's own Rx burst moves it into the mbuf and writes the port's
     * address back (prom-dpdk devarg mu_sq_sn_mac, mlx5_mu_sn_from_mac in mlx5_mu_sn.h). The app reads nothing: any
     * loop keeps order, the plain responder loop included. Step 3 of moving the recovery into the PMD. */
    bool sn_mac_pmd = false;
    /* --test-drop-every K (responder, diagnostic): drop every K-th packet each
     * lcore receives, after processing, as an NF that drops would. 0 = off. */
    uint32_t test_drop_every = 0;
    /* --test-drop-lane: only this worker (index in --lcores) drops; -1 = all. One
     * lane dropping alone is what puts the lanes of a ring out of step. */
    int test_drop_lane = -1;
    /* --skip-holes: a packet the responder drops becomes an empty slot on a
     * mu_sq / --sw-sq lane (rte_pmd_mlx5_tx_skip), so the lane stays in step
     * with the NIC's round robin; off = just drop (the lanes fall out of step). */
    bool skip_holes = true;
    /* --nf-pop-file: the NF tables' destinations from a file (a trace's, one
     * dotted quad per line) instead of --dst-pop; --nf-miss drop: a packet the
     * NF misses is dropped (nat), --nf-miss-rate: that share of the
     * destinations gets no NAT mapping. */
    std::string nf_pop_file;
    bool nf_miss_drop = false;
    double nf_miss_rate = 0.0;
    bool app_drops_on() const { return test_drop_every != 0 || nf_miss_drop; }
    /* --sn-recovery on (responder, esp_rr, mu_sq or --sw-sq --sw-sq-stride lanes, one packet per slot): each lane
     * places the packet with ESP SN s at its position (s - sn_base) >> log2(N), so a packet that never reaches the
     * lane (lost before the DUT, NIC discard, RX ring overrun, TX refusal) becomes an empty slot at the next packet
     * of that lane, and the lanes stay in step (src/snrec.hpp, docs/drop-recovery-design.md R1). sn_base: the SA's
     * first SN (both requesters start at 0). */
    bool sn_recovery = false;
    uint32_t sn_base = 0;
    /* --sn-recovery pmd: the same placement, done by the PMD's Tx burst (prom-dpdk devarg mu_sq_sn, a PMD built
     * with -DMLX5_MU_SN=1: MUSQ_BUILD=o3sn; mlx5_mu_sn.h there). The lane only leaves the SN and the SA's token in
     * the mbuf (--sn-source mac behind the NIC's decap, or --esp-decap app) and sends its bursts as they come; the
     * app's own SnRec stays off. Step 1 of the move: no overload guard, no idle pad, no group steps yet. */
    bool sn_pmd = false;
    bool sn_any() const { return sn_recovery || sn_pmd; }
    /* --sn-guard-ms (--sn-recovery, 0 = off): the overload guard. Where the ring is the limit there is no room
     * for the empty slots, and a lane that keeps asking for them forwards nothing (finding 47). With the guard a
     * lane whose skips have kept coming back short for this long places its packets at its fill count, as
     * without recovery, and counts it; while skips are short it asks the PMD again only every SN_SKIP_RETRY_US.
     * The lanes then leave step until they are realigned (a restart; the elastic controller later). */
    uint32_t sn_guard_ms = 0;
    /* --sn-idle-pad-us (--sn-recovery, 0 = off): R2. A lane that received nothing for this long and holds
     * nothing reads its siblings' positions and posts empty slots up to the group's frontier, so a lane whose
     * last packets were lost does not hold the ring's head (docs/drop-recovery-design.md). Checked on the drain
     * tick (--tx-drain-us), so the time is rounded up to whole ticks. */
    uint32_t sn_idle_pad_us = 0;
    /* --sn-source meta (--sn-recovery, esp_rr): the lane reads the ESP SN from the mbuf's flow-metadata field,
     * where the NIC copied all 32 bits of it (pipelines SDK with DOCA_PIPELINES_SN_META), not from the packet.
     * That is the only place the SN is once the NIC has stripped ESP (--esp-decap nic). --sn-meta-order swap:
     * the field holds the SN byte-swapped. While the ESP header is still on the packet every packet's metadata
     * is compared with it ("SN meta ..." rows). */
    bool sn_meta = false;
    bool sn_meta_swap = false;
    /* --sn-source mark: the same from the flow mark, where the NIC copied the SN's low 24 bits (SDK with
     * DOCA_PIPELINES_SN_MARK). The PMD decodes the mark into mbuf.hash.fdir.hi, in the mbuf's first cache line:
     * no metadata field, no change of the port's TX routine. An experiment (finding 50's cost of the metadata).
     * --test-meta copy | register (diagnostic, with --sn-source header): the NIC copies the whole SN into
     * pkt_meta although nothing reads it (copy), and the app also registers the metadata field, so the PMD
     * delivers it (register): the parts of what --sn-source meta costs. */
    bool sn_mark = false;
    unsigned test_meta = 0;            /* 0 off, 1 copy, 2 register */
    /* --buckets B (esp_rr, --musq-groups >= 2): the NIC's group hash has B entries (buckets), each pointing to
     * a group through an entry that can be re-pointed while traffic flows (SDK with DOCA_PIPELINES_BUCKETS).
     * --test-retarget <src-ip>:<ms>: the main lcore moves the bucket of the flow src-ip -> --hash-probe's
     * destination (2.2.2.2 by default) to the next group and back every <ms> ms, and reports each update's
     * time; a test of the update itself, the lanes are not realigned. */
    uint32_t buckets = 0;
    std::string test_retarget_src;
    uint32_t test_retarget_ms = 0;
    /* --bucket-update entry | miss: how the SDK re-points a bucket (DOCA_PIPELINES_BUCKET_UPDATE): an in-place
     * update of the bucket pipe's entry, or of the miss forward of a bucket pipe that has no entry. */
    bool bucket_by_miss = false;
    /* --elastic (responder, esp_rr, mu_sq or --sw-sq lanes, one packet per slot): the elastic layout
     * (src/elastic.hpp). The groups and their L lanes are as without it, one worker lcore provisioned per lane;
     * what changes at run time is which of a group's lcores serve its lanes. --elastic-start C: C of a group's L
     * lcores serve it at the start, L / C lanes each, the others are parked (0 = all L, the fixed layout).
     * --reconf "<t>:<group>=<cores>,...": t seconds after the first packet, the group goes to that many cores;
     * its lanes are handed over while traffic flows. C and cores divide L. */
    bool elastic = false;
    unsigned elastic_start = 0;
    /* --elastic-start as a list, one entry per group: the cores that serve the group at the start, or -1 = the
     * group is off (no core serves its lanes and no bucket points to it until a --reconf step turns it on).
     * Empty = elastic_start for every group. */
    std::vector<int> elastic_start_g;
    std::string elastic_start_spec;
    /* --reconf steps. Cores: <group>=<cores> (0 = the group goes off). Move: b<bucket>=<group> or
     * ip<src>=<group>, the bucket (of the flow src -> --hash-probe's destination) is re-pointed to the group.
     * Align: align=<group> / relearn=<group>, the group's lanes take one common SN-to-position offset and place
     * by SN from then on (relearn: after learning their SA again). */
    struct ReconfStep {
        enum class Kind : uint8_t { Cores, Move, Align, Rss, Ring };
        double t = 0;
        unsigned group = 0;
        unsigned cores = 0;
        Kind kind = Kind::Cores;
        int bucket = -1;        /* Move: the bucket, or -1 = the bucket of src */
        std::string src;        /* Move by flow: its source address */
        bool relearn = false;   /* Align */
    };
    std::vector<ReconfStep> reconf;
    std::string reconf_spec;
    /* --el-rss, and with any --reconf rss= / ring= step: the RSS fallback is provisioned. Every worker lcore gets,
     * beside its lane, one more RX queue and an ordinary TX queue (an SQ of its own: PMD devarg sq_grp_txqs) after
     * the groups' queues, and the NIC a gate per group that points the group's flows to its ring's steering or to
     * RSS over those RX queues (pipelines SDK, DOCA_PIPELINES_RSS_QUEUES). A step rss=<g> turns group g to RSS
     * (its cores then serve their own queue each, the ring's lanes rest), ring=<g> back. */
    bool el_rss = false;
    /* --el-gate fast | strict: a bucket that moves to a group whose ring nothing feeds yet starts that ring's
     * lanes together (each holds its first burst until the group's common offset is set); strict also holds
     * them until the old ring has sent what it received of the flow before the move, for at most --el-hold-us.
     * --el-settle-us: the wait between the NIC update and the old lanes' mark. */
    bool el_gate_strict = false;
    uint32_t el_hold_us = 300;
    /* --el-policy (S4): the main lcore takes the steps itself from what the groups do, every el_policy_ms;
     * el_core_mpps = one core's capacity it plans with (a group that comes on, the RSS estimate) */
    bool el_policy = false;
    uint32_t el_policy_ms = 100;
    double el_core_mpps = 15;
    uint32_t el_settle_us = 20;
    /* --el-drain-pad N: every lane of the ring a bucket left posts N empty slots behind what it held (0 = none).
     * The PMD asks for a completion on every comp_n-th slot only; with N >= comp_n each lane crosses one, so the
     * ring reports its drain although nothing follows on it. The same N on every lane keeps them in step. */
    uint32_t el_drain_pad = 128;
    /* --test-rx-loss (responder, diagnostic): drop packets right after rte_eth_rx_burst, before anything looks
     * at them, as a loss before the DUT would: every:K (every K-th packet of the lcore), rand:P (each with
     * probability P), burst:L/K (L consecutive packets out of every K). --test-rx-loss-lane: only this worker. */
    enum class RxLoss : uint8_t { Off, Every, Rand, Burst };
    RxLoss test_rx_loss = RxLoss::Off;
    std::string test_rx_loss_spec;
    uint32_t test_rx_loss_k = 0;
    uint32_t test_rx_loss_l = 0;
    double test_rx_loss_p = 0.0;
    int test_rx_loss_lane = -1;
    /* --test-stall-us U --test-stall-every-ms M (responder, diagnostic): the worker spins U us without polling
     * every M ms, so its RX ring overruns in the NIC (a real RX loss, finding 10); --test-stall-lane: only this
     * worker. */
    uint32_t test_stall_us = 0;
    uint32_t test_stall_every_ms = 0;
    int test_stall_lane = -1;
    /* --tx-trace (requester): replay this trace file (docs/results/trace-nat-2026-11-07/
     * harness/trace_convert.py) instead of the template's one flow; --trace-sizes real
     * (the trace's frame sizes, minus the NIC's ESP overhead) | fixed (--frame-size). */
    std::string tx_trace;
    bool trace_real_sizes = false;
    uint32_t trace_gap_log = 0;       /* --trace-gap-log N: describe the first N missing packets per lcore at exit */
    /* --trace-pace proportional (default): each lcore sends at --rps x lcores x its share of the trace's packets,
     * so the trace's mix holds in time (an elephant flow dealt to one lcore keeps its share); equal: every lcore
     * at --rps (the 2026-11-07 campaign). */
    bool trace_pace_equal = false;
    /* --doca-mode none: RSS on the outer IPv4 source only. */
    bool rss_src_only = false;
    /* Responder diagnostic: check on arrival that each SA's ESP sequence
     * numbers (SPI nf_spi_base + 0..3) increase per lcore, i.e. whether the
     * order is already lost before the DUT's software. */
    bool rx_sn_check = false;
    /* --reply-src: every response leaves with this outer IPv4 source (after
     * the NF and the swap; checksum updated), so each SA's responses keep one
     * address pair: the requester's NIC reorders responses whose source varies
     * (finding 34). Empty = off. */
    std::string reply_src;
    /* --steer-src: --doca-mode none, one rte_flow rule per address: outer
     * IPv4 source i -> RX queue i (one SA per queue, e.g. one per core),
     * ahead of RSS. */
    std::vector<std::string> steer_src;

    /* per-epoch lane status log (responder; needs the prom-dpdk mlx5 PMD) */
    uint64_t lane_epoch_us = 0;         /* 0 = off */
    uint32_t lane_epoch_max = 120000;   /* records per lane */
    std::string lane_epoch_out = "lane_epoch.csv";

    unsigned nb_workers() const { return static_cast<unsigned>(lcores.size()); }
    /* Requester: the flow order of the responses can be checked from their request ids alone. A flow is one lcore
     * and one source port, the port cycles with the lcore's request sequence, so request s of an lcore belongs to
     * its flow (s - 1) mod ports, and within a flow the sequence only rises. Needs UDP frames (also under the
     * NIC's ESP, when the DUT's NIC strips it), one destination and one destination port, and a response the DUT
     * marked (--work header). The trace replay has its own check; --tx-file sends one stream. */
    bool req_flow_order() const
    {
        return role == Role::Requester && tx_trace.empty() && tx_file.empty() && (esp_hw || traffic == TrafficKind::Udp) &&
               dport_lo == dport_hi && dst_pop == 0;
    }
    bool doca_enabled() const { return doca_mode != DocaMode::None; }
    bool dist() const { return !masters.empty(); }
    bool shq() const { return shared_txq >= 2; }
    bool sw_sq_on() const { return sw_sq >= 2; }
    unsigned nb_shq() const { return shq() ? nb_workers() / shared_txq : 0; }
    bool dist_split() const { return dist() && !tx_masters.empty(); }
    unsigned nb_masters() const { return static_cast<unsigned>(masters.size()); }
    unsigned workers_per_master() const { return dist() ? nb_workers() / nb_masters() : 0; }
    /* Lcores that run a loop: the workers, plus the masters (and their TX
     * masters) in dist mode. */
    unsigned nb_lcores() const { return nb_workers() + nb_masters() + static_cast<unsigned>(tx_masters.size()); }
    /* Queue owners: the masters in dist mode (each with its RX queues and one
     * TX queue, the latter run by its TX master with --tx-masters), else the
     * workers. */
    unsigned nb_queue_lcores() const { return dist() ? nb_masters() : nb_workers(); }
    /* --el-rss: one more RX and TX queue per worker lcore, behind the lanes' (el_rss_queues()). */
    unsigned el_rss_queues() const { return el_rss ? nb_workers() : 0; }
    unsigned nb_rx_queues() const { return nb_queue_lcores() * rx_queues + el_rss_queues(); }
    /* With --shared-txq one TX queue per group of shared_txq workers. */
    unsigned nb_tx_queues() const { return shq() ? nb_shq() : nb_queue_lcores() * tx_lanes + el_rss_queues(); }
    /* The queues of the mu_sq / --sw-sq groups, on either side: all but the ordinary ones, which come last (one RX
     * and one TX queue per lcore there): the --plain-lcores' own, or the --el-rss queues of every worker. */
    unsigned nb_plain_queues() const { return plain_lcores + el_rss_queues(); }
    unsigned nb_group_tx_queues() const { return nb_plain_queues() < nb_tx_queues() ? nb_tx_queues() - nb_plain_queues() : 0; }
    unsigned nb_group_rx_queues() const { return nb_plain_queues() < nb_rx_queues() ? nb_rx_queues() - nb_plain_queues() : 0; }
    /* Effective mu_sq group size (lanes per group): 0 = feature off. Auto is
     * one lane per TX queue, the queues split evenly over the groups. With
     * --masters or --shared-txq (the software alternatives) auto means off;
     * an explicit group there is refused. */
    unsigned musq_group_eff() const {
        if (sw_sq_on()) /* the PMD's software-shared SQ: mu_sq's layout, N lanes per group */
            return sw_sq;
        if (musq_group < 0)
            return dist() || shq() || musq_groups == 0 ? 0 : nb_group_tx_queues() / musq_groups;
        return static_cast<unsigned>(musq_group);
    }
    /* RX queues per steering group: what the DOCA pipeline round-robins over
     * inside a group (= the lanes of a group when mu_sq is on). */
    unsigned group_rx_queues() const { return musq_groups == 0 ? 0 : nb_group_rx_queues() / musq_groups; }
};

/* korba request header (request_tracker.hpp), for the phase-2 requester and
 * the `--work header` mode: the request carries its own processing time. */
struct __attribute__((packed)) request_header {
    uint8_t magic_number;
    uint64_t request_id;
    uint32_t processing_time_us;
    uint8_t reserved[5];
};
constexpr uint8_t REQUEST_MAGIC = 0xAB;
constexpr uint8_t RESPONSE_MAGIC = 0xAC;

/* Per-worker counters. Written only by the owning lcore, read by the main
 * lcore (relaxed loads); one cache line per worker so lanes never false-share. */
/* requester: buckets of the per-second RTT histogram (WorkerStats::rtt_l2), up to 2^(N-2) us = 262 ms */
constexpr unsigned RTT_L2_N = 20;

struct alignas(RTE_CACHE_LINE_SIZE) WorkerStats {
    uint64_t rx_pkts = 0;
    uint64_t tx_pkts = 0;
    uint64_t tx_drops = 0;        /* refused by rte_eth_tx_burst and freed */
    uint64_t rx_bursts = 0;       /* non-empty rte_eth_rx_burst calls */
    uint64_t rx_full_bursts = 0;  /* nb_rx == rx_burst */
    uint64_t non_ipv4 = 0;
    uint64_t work_cycles = 0;     /* cycles spent in the mock work spin */
    uint64_t cycles_used = 0;     /* loop iterations that handled packets */
    uint64_t cycles_wasted = 0;   /* empty polls */
    uint64_t loop_start_tsc = 0;
    /* requester role */
    uint64_t req_sent = 0;        /* requests handed to the NIC */
    uint64_t resp_matched = 0;    /* responses matched to an outstanding request (on the RX lcore) */
    uint64_t resp_unmatched = 0;  /* response magic but no matching slot (late, duplicate, stale) */
    uint64_t req_lost = 0;        /* slot reused while its request was still outstanding */
    uint64_t tx_batch_capped = 0; /* pacing asked for more than MAX_BURST in one iteration */
    uint64_t rec_chunks = 0;      /* --rx-record: chunks recorded */
    uint64_t rec_bad = 0;         /* --rx-record: frames that carry no chunk */
    uint64_t rec_overflow = 0;    /* --rx-record: chunks beyond the record buffer */
    /* ESP SN order check (requester, --traffic esp; requester.cpp check_esp_sn) */
    uint64_t sn_reorder = 0;      /* responses whose SN did not exceed the previous one: order broken */
    uint64_t sn_gap_pkts = 0;     /* SNs skipped between consecutive responses (lost, or not back yet) */
    uint64_t sn_max_back = 0;     /* largest backward SN step seen */
    uint64_t spi_foreign = 0;     /* ESP responses carrying another SPI than this lcore's */
    /* software distributor (--masters) */
    uint64_t dealt = 0;           /* master: packets handed to its workers */
    uint64_t collected = 0;       /* master (or TX master): packets taken back from them */
    uint64_t rx_held = 0;         /* master: loop passes that skipped RX for lack of ring room */
    uint64_t stalls = 0;          /* master (or TX master): collect passes blocked by one worker while others' returns wait */
    uint64_t ring_retries = 0;    /* ring enqueues that had to be retried (0 by construction) */
    uint64_t self_pkts = 0;       /* master: packets it processed itself (--dist-self) */
    /* software shared TX queue (--shared-txq) */
    uint64_t shq_posted = 0;      /* packets this core put into the shared ring (bitmap) or sent under the lock */
    uint64_t shq_sends = 0;       /* rte_eth_tx_burst calls this core made on the shared queue */
    uint64_t shq_busy = 0;        /* bitmap: flush attempts skipped, another core was sending; lock: acquisitions that found it held */
    uint64_t shq_wait = 0;        /* bitmap: flush attempts that found the head held by another core's undone slot; lock: spin iterations */
    uint64_t shq_full = 0;        /* bitmap: claims that did not fit in the ring and waited for the head */
    /* --nf: packets through the NF, those it left unchanged (not IPv4/ESP,
     * or no table entry), and the cycles it took (one TSC pair per burst) */
    uint64_t nf_pkts = 0;
    uint64_t nf_miss = 0;
    /* Packets the responder dropped after processing (--test-drop-every), the
     * empty slots posted for them on a mu_sq / --sw-sq lane (rte_pmd_mlx5_tx_skip),
     * and drops whose slot was not skipped (no room, or --skip-holes off). */
    uint64_t app_drops = 0;
    uint64_t tx_skips = 0;
    uint64_t skip_fail = 0;
    /* --sn-recovery: positions found empty in the lane's SNs, each counted once (lost before the lane, or
     * refused earlier: the gap the lane's next packet shows), packets that came after their slot
     * (freed), packets the lane cannot place (no ESP, another SA, an SN of another lane; freed), and jumps of
     * more than SN_REBASE positions taken as a new SN stream (placed in place, the lane may leave step). */
    uint64_t sn_gap_slots = 0;
    uint64_t sn_late = 0;
    uint64_t sn_foreign = 0;
    uint64_t sn_rebase = 0;
    /* --sn-recovery: skips the PMD refused for lack of room even after handling the queue's completions
     * (events, not slots; the gap stays and the lane's next packet asks again) */
    uint64_t sn_skip_short = 0;
    /* --sn-guard-ms: times this lane fell back to fill-count placement, and the positions it gave up there
     * (empty slots it did not post); --sn-idle-pad-us: empty slots posted by the idle pad (R2) */
    uint64_t sn_guard = 0;
    uint64_t sn_guard_slots = 0;
    uint64_t sn_idle_pad = 0;
    /* --elastic with --sn-recovery: packets of another SA than the lane's, placed at the lane's next slot (a
     * ring several SAs share); times a lane that was placing by SN gave that up because one arrived; empty slots
     * a lane posted to reach its group's common offset (an align step, a ring's start) */
    uint64_t sn_other_sa = 0;
    uint64_t sn_shared = 0;
    uint64_t sn_align_pad = 0;
    /* --elastic: empty slots a lane of the ring a bucket left posted behind what it held (--el-drain-pad), so
     * that the NIC's next completion covers its last slots */
    uint64_t sn_drain_pad = 0;
    /* --esp-decap app: packets whose ESP layer the lane stripped, and packets it could not strip (no ESP over
     * IPv4, or a trailer that does not fit the packet); those go on as they are and the lane cannot place them. */
    uint64_t esp_stripped = 0;
    uint64_t esp_strip_bad = 0;
    /* --el-rss: packets this lcore received on its own queue (its group in RSS mode), not on a lane */
    uint64_t el_rss_rx = 0;
    /* --sn-source mac with the ESP header still on the packet: packets compared, those whose header SN each
     * layout of --sn-mac-layout reads from the address, and those whose two other bytes are 16 bits of the SPI */
    uint64_t sn_mac_checked = 0;
    uint64_t sn_mac_ok0 = 0, sn_mac_ok1 = 0, sn_mac_ok2 = 0, sn_mac_ok3 = 0;
    uint64_t sn_mac_spi_ok = 0;
    /* --elastic: lanes this lcore owns now (a gauge, not a counter) */
    uint64_t el_lanes = 0;
    /* --sn-source meta: packets without the metadata flag (read as SN 0: the PMD does not flag a zero value),
     * and, while the ESP header is still on the packet, metadata equal to the header's SN, equal to it
     * byte-swapped, or neither */
    uint64_t sn_meta_none = 0;
    uint64_t sn_meta_ok = 0;
    uint64_t sn_meta_swapped = 0;
    uint64_t sn_meta_bad = 0;
    /* --test-rx-loss: packets dropped right after RX; --test-stall-us: stalls taken */
    uint64_t test_rx_lost = 0;
    uint64_t test_stalls = 0;
    /* requester --tx-trace: per-flow order of the responses (each flow's own
     * sequence): responses not above the flow's previous one, of them those
     * 3 or more behind (what makes a TCP sender retransmit), the largest
     * distance back, and sequence numbers skipped (loss, or a reorder still
     * to come) */
    uint64_t flow_reorders = 0;
    uint64_t flow_reorders3 = 0;
    uint64_t flow_max_back = 0;
    uint64_t flow_gaps = 0;
    /* requester: the RTT of the matched responses in powers of two of a microsecond, counted by the receiving
     * lcore: [0] below 1 us, [k] from 2^(k-1) up to 2^k us, the last one everything above. Deltas per interval
     * give a latency distribution per second (--stats-csv rows rtt_b<k>). */
    uint64_t rtt_l2[RTT_L2_N] = {};
    /* the same for the trace's heavy flows only (flow ids from the trace header's heavy base, make_mix.py), and
     * how many of their responses came back */
    uint64_t heavy_resp = 0;
    uint64_t heavy_reorders = 0;
    uint64_t heavy_max_back = 0;
    uint64_t heavy_gaps = 0;
    uint64_t nf_cycles = 0;
    /* --rx-sn-check: ESP SNs that did not exceed the SA's previous one on arrival */
    uint64_t rx_sn_reorder = 0;
    uint64_t rx_sn_checked = 0;
    /* --rx-sn-check with round-robin steering (esp_rr): packets whose SN maps
     * to another lane of the group than the one that received them */
    uint64_t rx_steer_miss = 0;
};

struct RequestTracker;
struct ElasticState;
struct hdr_histogram;
struct LaneEpochLog;
struct DistMaster;
struct DistWorker;
struct ShqRing;
struct NfLcore;

/* --sn-guard-ms: after a skip came back short, the lane does not ask the PMD again for this long. Far below
 * the time a full ring takes to drain (about 200 us for 4,096 slots a lane), so the ring never runs dry
 * meanwhile. */
constexpr unsigned SN_SKIP_RETRY_US = 10;

/* A responder TX buffer: what one lcore holds for one TX queue (mu_sq lane) before it sends. */
struct TxBuf {
    struct rte_mbuf *m[MAX_BURST];
    uint16_t len = 0;
    uint16_t queue_id = 0;
    uint64_t tx_pkts = 0;              /* --tx-lanes > 1: this lane's share of stats.tx_pkts */
    uint64_t tx_drops = 0;
    uint64_t db_seen = 0;              /* --db-wqes: the lane's TX count at the last drain tick */
    bool holes = false;                /* m[] may hold dropped packets (nullptr) */
};

/* A lane's offset when it has none to give: no packet of its SA seen since it was told to learn it. */
constexpr int64_t SN_NO_OFF = INT64_MIN;

/* --sn-recovery: one lane's state (src/snrec.hpp), written only by the lcore that owns the lane. posted = the
 * lane's slots the PMD has accepted (posted + skipped), i.e. the PMD's own position for the lane; the lane's TX
 * buffer holds positions posted .. posted + len - 1 in order (nullptr = an empty slot). On its own cache lines:
 * a sibling lane reads posted, on its idle ticks only (R2), and that must not touch anything else of the owner. */
struct alignas(RTE_CACHE_LINE_SIZE) SnRec {
    bool on = false;
    bool have_spi = false;
    bool degraded = false;             /* fill-count placement (overload guard, a shared ring) until aligned */
    bool share = false;                /* another SA's packet takes the lane's next slot instead of being freed */
    bool resync = false;               /* the lane's SA is to be learnt again: the next ESP packet sets it */
    bool retrack = false;              /* the offset is about to be set from a packet: not a guard slot count */
    bool meta = false;                 /* --sn-source meta: the SN comes from the mbuf's metadata field */
    bool mark = false;                 /* --sn-source mark: its low 24 bits come from the mbuf's flow mark */
    bool meta_swap = false;            /* --sn-meta-order swap */
    bool saved = false;                /* --esp-decap app: the SPI and the SN come from the mbuf (esp_strip.hpp) */
    uint8_t log_n = 0;                 /* log2 lanes per group */
    uint16_t lane = 0;                 /* lane in the group: the SNs it gets are lane mod N */
    uint16_t nb_sib = 0;               /* lanes in sib[] (the group's size), 0 = no idle pad */
    uint32_t spi = 0;                  /* the SA it serves (network order), learnt from the first packet */
    uint32_t base = 0;                 /* --sn-base */
    uint32_t idle_ticks = 0;           /* drain ticks in a row without a received packet (R2) */
    uint32_t idle_pad_ticks = 0;       /* --sn-idle-pad-us in drain ticks, 0 = off */
    uint64_t posted = 0;
    uint64_t last_ext = 0;             /* the highest SN seen, extended past the 32-bit wrap */
    uint64_t gap_seen = 0;             /* positions below this are already counted in sn_gap_slots */
    int64_t off = 0;                   /* position - SN row: rebases, fill-count tracking, the group's alignment */
    uint64_t idle_rx = 0;              /* the lane's RX count at the last drain tick (R2) */
    /* overload guard (--sn-guard-ms), all 0 = off */
    uint64_t guard_tsc = 0;            /* skips short for longer than this: fill-count placement */
    uint64_t retry_tsc = 0;            /* after a short skip, no new attempt for this long */
    uint64_t retry_at = 0;             /* TSC before which the lane does not ask for a skip */
    uint64_t short_since = 0;          /* TSC of the first short skip of the current run of them, 0 = none */
    uint64_t short_last = 0;           /* TSC of the latest short skip */
    SnRec *const *sib = nullptr;       /* the group's lanes in lane order (this one included) */
};

struct alignas(RTE_CACHE_LINE_SIZE) WorkerCtx {
    unsigned lcore_id = 0;
    uint16_t worker_idx = 0;
    uint16_t port_id = 0;
    uint16_t queue_id = 0;                 /* first RX queue; with one RX queue and one TX lane also the TX queue */
    uint16_t nb_rx_queues = 1;             /* RX queues queue_id .. queue_id + n - 1, polled in turn */
    /* --musq-groups: the group of this lcore's queues (group g = queues
     * g*N..g*N+N-1) and the lane in it; cold, for logs and the stats table.
     * --shared-txq: the shared queue (group) and this lcore's place on it. */
    uint16_t musq_group = 0;
    uint16_t lane_in_group = 0;
    bool plain = false;           /* --plain-lcores: outside the groups, an ordinary TX queue of its own */
    Role role = Role::Responder;
    struct rte_mempool *pool = nullptr;
    /* Responder TX: one buffer per TX queue (lane) this lcore posts to. */
    uint16_t nb_tx_lanes = 1;
    uint16_t next_lane = 0;                /* --tx-lanes > 1: lane of the next packet */
    using TxBuf = ::TxBuf;
    TxBuf txbuf[MAX_TX_LANES];
    /* Responder drops (--test-drop-every): the lcore's packet count since the
     * last drop, and whether a drop becomes an empty slot (mu_sq / --sw-sq lane
     * with --skip-holes and a PMD that has rte_pmd_mlx5_tx_skip). */
    uint32_t drop_ctr = 0;
    uint32_t drop_every = 0;               /* this worker's --test-drop-every (0: it does not drop) */
    bool skip_holes = false;
    /* --sn-recovery: this lane's state (src/snrec.hpp), written by this lcore only. posted = the lane's slots
     * the PMD has accepted (posted + skipped), i.e. the PMD's own position for the lane; the TX buffer
     * txbuf[0] holds positions posted .. posted + len - 1 in order (nullptr = an empty slot). */
    using SnRec = ::SnRec;
    SnRec snr;
    /* --test-rx-loss / --test-stall-us: this worker's share (0 = it does not) */
    uint32_t rxloss_ctr = 0;
    uint64_t rxloss_thr = 0;               /* rand:P as a threshold on a 64-bit draw */
    bool rxloss_on = false;
    bool stall_on = false;
    uint64_t stall_next_tsc = 0;
    uint64_t prng = 0;
    RequestTracker *tracker = nullptr;     /* requester: this lcore's outstanding requests */
    struct hdr_histogram *rtt_hist = nullptr; /* requester: RTTs of responses received on this lcore (us) */
    LaneEpochLog *epoch_log[MAX_TX_LANES] = {}; /* responder: per-epoch status of each TX lane, written by this lcore only */
    /* Software distributor (--masters): this lcore's part, None outside the mode. */
    DistRole dist_role = DistRole::None;
    uint16_t master_idx = 0;               /* master: its index among the masters; worker, TX master: its master's */
    DistMaster *dm = nullptr;              /* master and its TX master: links to the workers and the ordering state */
    DistWorker *dw = nullptr;              /* worker: its two rings */
    /* Software shared TX queue (--shared-txq): the queue this lcore shares,
     * nullptr outside the mode. */
    ShqRing *shq = nullptr;
    /* --nf: this lcore's NF state (shared tables, own counters); nullptr
     * when the lcore runs no NF. */
    NfLcore *nf = nullptr;
    /* --rx-sn-check: the last ESP SN seen on arrival per SA (SPI index) */
    uint32_t rx_last_sn[4] = {};
    bool rx_sn_seen[4] = {};
    uint64_t rx_spi_pkts[4] = {};          /* --rx-sn-check: packets per SA (SPI index) */
    WorkerStats stats;
};

struct AppState {
    AppConfig cfg;
    uint16_t port_id = 0;
    unsigned nb_workers = 0;
    uint64_t tsc_hz = 0;
    WorkerCtx workers[RTE_MAX_LCORE];
    int lcore_to_worker[RTE_MAX_LCORE];
    std::vector<struct rte_mempool *> pools;
    /* --sn-recovery: every lane's SnRec in (group, lane) order, group g at [g * N]; a lane's sib points into it. */
    std::vector<SnRec *> sn_lanes;
    /* --elastic: the lanes, the mailboxes and the controller's state (elastic.cpp); nullptr without it */
    ElasticState *el = nullptr;
    volatile bool force_quit = false;
    std::atomic<bool> measuring{false};
};

extern AppState g_app;

static inline bool is_pow2(uint64_t v) { return v != 0 && (v & (v - 1)) == 0; }
static inline unsigned log2_pow2(unsigned v) { return static_cast<unsigned>(__builtin_ctz(v)); }
