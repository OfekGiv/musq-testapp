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
    unsigned nb_rx_queues() const { return nb_queue_lcores() * rx_queues; }
    /* With --shared-txq one TX queue per group of shared_txq workers. */
    unsigned nb_tx_queues() const { return shq() ? nb_shq() : nb_queue_lcores() * tx_lanes; }
    /* Effective mu_sq group size (lanes per group): 0 = feature off. Auto is
     * one lane per TX queue, the queues split evenly over the groups. With
     * --masters or --shared-txq (the software alternatives) auto means off;
     * an explicit group there is refused. */
    unsigned musq_group_eff() const {
        if (sw_sq_on()) /* the PMD's software-shared SQ: mu_sq's layout, N lanes per group */
            return sw_sq;
        if (musq_group < 0)
            return dist() || shq() || musq_groups == 0 ? 0 : nb_tx_queues() / musq_groups;
        return static_cast<unsigned>(musq_group);
    }
    /* RX queues per steering group: what the DOCA pipeline round-robins over
     * inside a group (= the lanes of a group when mu_sq is on). */
    unsigned group_rx_queues() const { return musq_groups == 0 ? 0 : nb_rx_queues() / musq_groups; }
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
struct hdr_histogram;
struct LaneEpochLog;
struct DistMaster;
struct DistWorker;
struct ShqRing;
struct NfLcore;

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
    Role role = Role::Responder;
    struct rte_mempool *pool = nullptr;
    /* Responder TX: one buffer per TX queue (lane) this lcore posts to. */
    uint16_t nb_tx_lanes = 1;
    uint16_t next_lane = 0;                /* --tx-lanes > 1: lane of the next packet */
    struct TxBuf {
        struct rte_mbuf *m[MAX_BURST];
        uint16_t len = 0;
        uint16_t queue_id = 0;
        uint64_t tx_pkts = 0;              /* --tx-lanes > 1: this lane's share of stats.tx_pkts */
        uint64_t tx_drops = 0;
        uint64_t db_seen = 0;              /* --db-wqes: the lane's TX count at the last drain tick */
        bool holes = false;                /* m[] may hold dropped packets (nullptr) */
    } txbuf[MAX_TX_LANES];
    /* Responder drops (--test-drop-every): the lcore's packet count since the
     * last drop, and whether a drop becomes an empty slot (mu_sq / --sw-sq lane
     * with --skip-holes and a PMD that has rte_pmd_mlx5_tx_skip). */
    uint32_t drop_ctr = 0;
    uint32_t drop_every = 0;               /* this worker's --test-drop-every (0: it does not drop) */
    bool skip_holes = false;
    /* --sn-recovery: this lane's state (src/snrec.hpp), written by this lcore only. posted = the lane's slots
     * the PMD has accepted (posted + skipped), i.e. the PMD's own position for the lane; the TX buffer
     * txbuf[0] holds positions posted .. posted + len - 1 in order (nullptr = an empty slot). */
    struct SnRec {
        bool on = false;
        bool have_spi = false;
        uint8_t log_n = 0;                 /* log2 lanes per group */
        uint16_t lane = 0;                 /* lane in the group: the SNs it gets are lane mod N */
        uint32_t spi = 0;                  /* the SA it serves (network order), learnt from the first packet */
        uint32_t base = 0;                 /* --sn-base */
        uint64_t posted = 0;
        uint64_t last_ext = 0;             /* the highest SN seen, extended past the 32-bit wrap */
        uint64_t gap_seen = 0;             /* positions below this are already counted in sn_gap_slots */
        int64_t off = 0;                   /* positions added by rebases */
    } snr;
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
    volatile bool force_quit = false;
    std::atomic<bool> measuring{false};
};

extern AppState g_app;

static inline bool is_pow2(uint64_t v) { return v != 0 && (v & (v - 1)) == 0; }
static inline unsigned log2_pow2(unsigned v) { return static_cast<unsigned>(__builtin_ctz(v)); }
