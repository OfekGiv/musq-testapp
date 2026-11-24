#include "bringup.hpp"
#include "config.hpp"
#include "dist.hpp"
#include "shq.hpp"

#include <rte_ethdev.h>
#include <rte_flow.h>
#include <rte_cycles.h>
#include <rte_random.h>
#include <rte_malloc.h>

#include <arpa/inet.h>

#include <algorithm>
#include <cstdlib>
#include <cstring>

#if ENABLE_DOCA
#include "doca_pipelines_shim.h"
/* The elastic-layout calls of the pipelines SDK (the full SN in the metadata, re-pointable hash buckets) exist
 * only in the SDK copy the o3el variants build from. Declared weak, so every other variant still links against
 * its own SDK; the pointers are tested before use. */
extern "C" {
int l3fwd_doca_pipelines_caps(void) __attribute__((weak));
int l3fwd_doca_pipelines_nb_buckets(void) __attribute__((weak));
int l3fwd_doca_pipelines_bucket_of_ipv4(uint32_t src_ip_be, uint32_t dst_ip_be, uint16_t *bucket) __attribute__((weak));
int l3fwd_doca_pipelines_bucket_group(uint16_t bucket) __attribute__((weak));
int l3fwd_doca_pipelines_bucket_set_group(uint16_t bucket, uint16_t group, uint64_t *latency_ns) __attribute__((weak));
int l3fwd_doca_pipelines_bucket_counters(uint64_t *pkts, uint16_t n) __attribute__((weak));
int l3fwd_doca_pipelines_group_set_target(uint16_t group, int rss, uint64_t *latency_ns) __attribute__((weak));
}
#endif

int doca_probe(const AppConfig &cfg)
{
#if ENABLE_DOCA
    const std::string devargs = musq_devargs(cfg);
    APP_LOG_INFO("EAL ok; probing DOCA DPDK bridge for PCI %s (devargs '%s', mode %s)",
                 cfg.pci.c_str(), devargs.c_str(), doca_mode_name(cfg.doca_mode));
    if (l3fwd_doca_pipelines_dpdk_probe(cfg.pci.c_str(), devargs.c_str()) < 0) {
        APP_LOG_ERR("DOCA DPDK bridge probe failed for %s", cfg.pci.c_str());
        return -1;
    }
    const uint16_t n = rte_eth_dev_count_avail();
    if (n != 1) {
        APP_LOG_ERR("expected exactly one ethdev after the DOCA probe, found %u "
                    "(the DOCA pipeline SDK hard-codes port 0)", n);
        return -1;
    }
    char name[RTE_ETH_NAME_MAX_LEN] = {};
    rte_eth_dev_get_name_by_port(0, name);
    APP_LOG_INFO("DOCA probe ok: ethdev port 0 = %s", name);
    return 0;
#else
    (void)cfg;
    APP_LOG_ERR("built without DOCA support");
    return -1;
#endif
}

int doca_init(const AppConfig &cfg, unsigned groups, unsigned lanes)
{
#if ENABLE_DOCA
    APP_LOG_INFO("installing DOCA %s pipeline: %u group(s) x %u queues, steering group %u",
                 doca_mode_name(cfg.doca_mode), groups, lanes, cfg.doca_group);
    if (cfg.sn_meta || cfg.test_meta || cfg.sn_mark || cfg.buckets != 0 || cfg.esp_keep || cfg.sn_mac || cfg.el_rss) {
        /* Without the SDK's support the environment switches would be ignored in silence: the lanes would then
         * read 1 or 2 steer bits as the SN, or the app would count buckets that do not exist. */
        const int caps = l3fwd_doca_pipelines_caps != nullptr ? l3fwd_doca_pipelines_caps() : 0;
        const char *missing = (cfg.sn_meta || cfg.test_meta) && !(caps & 1) ? "SN-in-metadata copy (--sn-source meta)"
                              : cfg.sn_mark && !(caps & 4) ? "SN-in-mark copy (--sn-source mark)"
                              : cfg.buckets != 0 && !(caps & 2) ? "hash buckets (--buckets)"
                              : cfg.esp_keep && !(caps & 8) ? "decrypt without decap (--esp-decap keep|app)"
                              : cfg.sn_mac && !(caps & 16) ? "SN-in-MAC copy (--sn-source mac)"
                              : cfg.el_rss && !(caps & 32) ? "gates and RSS pipes (--el-rss)" : nullptr;
        if (missing != nullptr) {
            APP_LOG_ERR("this binary's pipelines SDK has no %s (build and run the o3el variant: "
                        "scripts/build_prom_o3.sh o3el-ppw1, MUSQ_BUILD=o3el)", missing);
            return -1;
        }
    }
    if (l3fwd_doca_pipelines_init_groups(static_cast<uint16_t>(groups), static_cast<uint16_t>(lanes),
                                         cfg.doca_group) < 0) {
        APP_LOG_ERR("DOCA pipeline init failed");
        return -1;
    }
    if (!cfg.hash_probe_src.empty()) {
        /* Which group each probe flow lands in, from the hash pipe's own
         * function: the way to pick requester source IPs that fall into
         * distinct groups. */
        struct in_addr src, dst;
        inet_pton(AF_INET, cfg.hash_probe_src.c_str(), &src);
        inet_pton(AF_INET, cfg.hash_probe_dst.c_str(), &dst);
        for (unsigned i = 0; i < cfg.hash_probe_n; i++) {
            struct in_addr s;
            s.s_addr = rte_cpu_to_be_32(rte_be_to_cpu_32(src.s_addr) + i);
            char ss[INET_ADDRSTRLEN], ds[INET_ADDRSTRLEN];
            inet_ntop(AF_INET, &s, ss, sizeof(ss));
            inet_ntop(AF_INET, &dst, ds, sizeof(ds));
            uint16_t g = 0;
            if (l3fwd_doca_pipelines_group_of_ipv4(s.s_addr, dst.s_addr, &g) < 0) {
                APP_LOG_WARN("hash probe: %s -> %s: the pipeline cannot compute the hash", ss, ds);
                break;
            }
            uint16_t b = 0;
            if (cfg.buckets != 0 && l3fwd_doca_pipelines_bucket_of_ipv4 != nullptr &&
                l3fwd_doca_pipelines_bucket_of_ipv4(s.s_addr, dst.s_addr, &b) == 0)
                /* the same wording as without buckets up to the queues: the harnesses parse "lands in group" */
                APP_LOG_INFO("hash probe: %s -> %s lands in group %u (RX queues %u..%u), bucket %u of %u", ss, ds, g,
                             g * lanes, g * lanes + lanes - 1, b, cfg.buckets);
            else
                APP_LOG_INFO("hash probe: %s -> %s lands in group %u (RX queues %u..%u)", ss, ds, g, g * lanes,
                             g * lanes + lanes - 1);
        }
    }
    if (cfg.buckets != 0 && (l3fwd_doca_pipelines_nb_buckets == nullptr ||
                             l3fwd_doca_pipelines_nb_buckets() != static_cast<int>(cfg.buckets))) {
        APP_LOG_ERR("--buckets %u, but the pipeline has %d", cfg.buckets,
                    l3fwd_doca_pipelines_nb_buckets != nullptr ? l3fwd_doca_pipelines_nb_buckets() : 0);
        return -1;
    }
    return 0;
#else
    (void)cfg;
    (void)groups;
    (void)lanes;
    return -1;
#endif
}

int doca_bucket_of(const AppConfig &cfg, const std::string &src_ip, uint16_t *bucket, uint16_t *group)
{
#if ENABLE_DOCA
    struct in_addr src, dst;
    if (l3fwd_doca_pipelines_bucket_of_ipv4 == nullptr || l3fwd_doca_pipelines_bucket_group == nullptr ||
        inet_pton(AF_INET, src_ip.c_str(), &src) != 1 ||
        inet_pton(AF_INET, cfg.hash_probe_dst.empty() ? "2.2.2.2" : cfg.hash_probe_dst.c_str(), &dst) != 1 ||
        l3fwd_doca_pipelines_bucket_of_ipv4(src.s_addr, dst.s_addr, bucket) != 0)
        return -1;
    const int g = l3fwd_doca_pipelines_bucket_group(*bucket);
    if (g < 0)
        return -1;
    *group = static_cast<uint16_t>(g);
    return 0;
#else
    (void)cfg;
    (void)src_ip;
    (void)bucket;
    (void)group;
    return -1;
#endif
}

int doca_bucket_group(uint16_t bucket)
{
#if ENABLE_DOCA
    return l3fwd_doca_pipelines_bucket_group != nullptr ? l3fwd_doca_pipelines_bucket_group(bucket) : -1;
#else
    (void)bucket;
    return -1;
#endif
}

int doca_bucket_set_group(uint16_t bucket, uint16_t group, uint64_t *latency_ns)
{
#if ENABLE_DOCA
    if (l3fwd_doca_pipelines_bucket_set_group == nullptr)
        return -1;
    return l3fwd_doca_pipelines_bucket_set_group(bucket, group, latency_ns);
#else
    (void)bucket;
    (void)group;
    (void)latency_ns;
    return -1;
#endif
}

int doca_bucket_counters(uint64_t *pkts, uint16_t n)
{
#if ENABLE_DOCA
    if (l3fwd_doca_pipelines_bucket_counters == nullptr)
        return -1;
    return l3fwd_doca_pipelines_bucket_counters(pkts, n);
#else
    (void)pkts;
    (void)n;
    return -1;
#endif
}

int doca_group_set_target(uint16_t group, bool rss, uint64_t *latency_ns)
{
#if ENABLE_DOCA
    if (l3fwd_doca_pipelines_group_set_target == nullptr)
        return -1;
    return l3fwd_doca_pipelines_group_set_target(group, rss ? 1 : 0, latency_ns);
#else
    (void)group;
    (void)rss;
    (void)latency_ns;
    return -1;
#endif
}

void doca_cleanup()
{
#if ENABLE_DOCA
    l3fwd_doca_pipelines_cleanup();
#endif
}

int setup_workers(AppState &st)
{
    const AppConfig &cfg = st.cfg;
    for (unsigned i = 0; i < RTE_MAX_LCORE; i++)
        st.lcore_to_worker[i] = -1;
    unsigned idx = 0, nb_masters = 0, nb_tx_masters = 0, nb_plain = 0;
    const unsigned wpm = cfg.workers_per_master();
    auto position = [](const std::vector<unsigned> &v, unsigned l) -> int {
        const auto it = std::find(v.begin(), v.end(), l);
        return it == v.end() ? -1 : static_cast<int>(it - v.begin());
    };
    unsigned lcore;
    RTE_LCORE_FOREACH_WORKER(lcore) {
        WorkerCtx &w = st.workers[idx];
        w.lcore_id = lcore;
        w.worker_idx = static_cast<uint16_t>(idx);
        w.port_id = st.port_id;
        w.role = cfg.role;
        w.prng = rte_rand() | 1;
        st.lcore_to_worker[lcore] = static_cast<int>(idx);
        idx++;
        /* Master index: the lcore's position in --masters (sorted, so lcore
         * order); a TX master's is its position in --tx-masters, which pairs
         * it with the master of the same index. */
        const int mpos = cfg.dist() ? position(cfg.masters, lcore) : -1;
        const int tpos = cfg.dist_split() ? position(cfg.tx_masters, lcore) : -1;
        if (cfg.dist() && mpos < 0 && tpos < 0) {
            /* Software worker (--masters): no NIC queues and no pool; worker j
             * in lcore order belongs to master j / workers-per-master. */
            w.dist_role = DistRole::Worker;
            w.master_idx = static_cast<uint16_t>(wpm ? nb_plain / wpm : 0);
            w.queue_id = 0;
            w.nb_rx_queues = 0;
            w.nb_tx_lanes = 0;
            nb_plain++;
            continue;
        }
        if (tpos >= 0) {
            /* TX master (--tx-masters): its master's TX queue, no RX queue, no
             * pool of its own (it frees into its master's). */
            w.dist_role = DistRole::TxMaster;
            w.master_idx = static_cast<uint16_t>(tpos);
            w.queue_id = 0;
            w.nb_rx_queues = 0;
            w.nb_tx_lanes = 1;
            w.next_lane = 0;
            w.txbuf[0].len = 0;
            w.txbuf[0].queue_id = static_cast<uint16_t>(tpos);
            nb_tx_masters++;
            continue;
        }
        /* Owner of NIC queues: a master (queue ids by master index) or, outside
         * the distributor mode, a worker (by worker index). */
        unsigned q;
        if (mpos >= 0) {
            w.dist_role = DistRole::Master;
            w.master_idx = static_cast<uint16_t>(mpos);
            q = static_cast<unsigned>(mpos);
            nb_masters++;
        } else {
            q = nb_plain++;
        }
        w.queue_id = static_cast<uint16_t>(q * cfg.rx_queues);
        w.nb_rx_queues = static_cast<uint16_t>(cfg.rx_queues);
        if (cfg.shq()) {
            /* --shared-txq: workers q, q+1, .. of a group of N share TX queue
             * q / N, set up by the first of them (the only one with a lane
             * of its own); every one of them posts to that queue id. */
            const unsigned n = cfg.shared_txq;
            w.nb_tx_lanes = static_cast<uint16_t>(q % n == 0 ? 1 : 0);
            w.next_lane = 0;
            w.txbuf[0].len = 0;
            w.txbuf[0].queue_id = static_cast<uint16_t>(q / n);
            w.musq_group = static_cast<uint16_t>(q / n);
            w.lane_in_group = static_cast<uint16_t>(q % n);
            continue;
        }
        /* With --tx-masters the master's TX queue is its TX master's. */
        w.nb_tx_lanes = static_cast<uint16_t>(mpos >= 0 && cfg.dist_split() ? 0 : cfg.tx_lanes);
        w.next_lane = 0;
        for (unsigned l = 0; l < cfg.tx_lanes; l++) {
            w.txbuf[l].len = 0;
            w.txbuf[l].queue_id = static_cast<uint16_t>(q * cfg.tx_lanes + l);
        }
        /* --musq-groups: group g = queues g*N..g*N+N-1 (one RX and one TX
         * queue per lcore there), the lane is the queue's offset in it. */
        const unsigned per_group = cfg.group_rx_queues();
        w.musq_group = static_cast<uint16_t>(per_group ? w.queue_id / per_group : 0);
        w.lane_in_group = static_cast<uint16_t>(per_group ? w.queue_id % per_group : 0);
        if (cfg.plain_lcores != 0 && q >= cfg.nb_group_tx_queues()) {
            /* --plain-lcores: after the groups' queues, in no group. */
            w.plain = true;
            w.musq_group = static_cast<uint16_t>(cfg.musq_groups);
            w.lane_in_group = 0;
        }
    }
    st.nb_workers = idx;
    if (idx != cfg.nb_lcores() || nb_masters != cfg.nb_masters() || nb_tx_masters != cfg.tx_masters.size() ||
        nb_plain != cfg.nb_workers()) {
        APP_LOG_ERR("EAL reports %u worker lcores (%u masters, %u TX masters), config has %u (%u, %zu)", idx,
                    nb_masters, nb_tx_masters, cfg.nb_lcores(), cfg.nb_masters(), cfg.tx_masters.size());
        return -1;
    }
    const int nic_socket = rte_eth_dev_socket_id(st.port_id);
    for (unsigned i = 0; i < st.nb_workers; i++) {
        const int s = static_cast<int>(rte_lcore_to_socket_id(st.workers[i].lcore_id));
        if (nic_socket >= 0 && s != nic_socket)
            APP_LOG_WARN("lcore %u is on socket %d but port %u is on socket %d",
                         st.workers[i].lcore_id, s, st.port_id, nic_socket);
    }
    return 0;
}

/* --el-rss: the descriptors of an lcore's own TX queue. An ordinary SQ never holds a ring's worth for a
 * sibling, and the group's pool should stay small (finding 33). */
static uint16_t el_rss_txd(const AppConfig &cfg)
{
    return static_cast<uint16_t>(RTE_MIN(cfg.txd, 4096u));
}

static unsigned pool_size_for(const AppConfig &cfg, unsigned nb_owners, bool plain = false)
{
    if (cfg.pool_size != 0) {
        /* --pool-size: as given, rounded to 2^n - 1. */
        uint64_t p = 1;
        while (p - 1 < cfg.pool_size)
            p <<= 1;
        return static_cast<unsigned>(p - 1);
    }
    if ((cfg.sw_sq_on() || cfg.elastic) && !plain) {
        /* --sw-sq: the pool of a group of sw_sq lcores holds their RX rings,
         * the one shared SQ (at most txd packets in flight, reaped up to
         * mu_sq_comp_n slots behind), a burst per lcore and their caches.
         * Not txd per lcore: a pool sized that way (262,143 mbufs for 4
         * lcores on a 16384 ring) made the NIC drain the SQ at a third of
         * its rate, the DMA working set too large (2026-11-04); 131,071
         * forwards at full rate.
         * --elastic: the same for a group of mu_sq lanes, whose lcores take
         * turns at the lanes: one pool a group, sized for the group's L RX
         * rings and its one ring's descriptors. */
        const unsigned lanes = cfg.sw_sq_on() ? cfg.sw_sq : cfg.musq_group_eff();
        const uint64_t groups = nb_owners / lanes;
        uint64_t per = static_cast<uint64_t>(lanes) * (static_cast<uint64_t>(cfg.rx_queues) * cfg.rxd + MAX_BURST) +
                       cfg.txd + 4096 + static_cast<uint64_t>(lanes) * 2 * RTE_MEMPOOL_CACHE_MAX_SIZE;
        /* --el-rss: an RX ring and an ordinary TX queue (el_rss_txd) more per lcore, on the group's pool */
        if (cfg.el_rss)
            per += static_cast<uint64_t>(lanes) * (cfg.rxd + el_rss_txd(cfg) + MAX_BURST);
        uint64_t n = groups * per;
        n = n + n / 4;
        if (n < 8192)
            n = 8192;
        uint64_t p = 1;
        while (p - 1 < n)
            p <<= 1;
        return static_cast<unsigned>(p - 1);
    }
    /* Per queue owner (a worker, or a master with --masters): its RX rings +
     * TX rings in flight + bursts in the app; with --masters also what each
     * of its workers can hold (at most the ring size) and the reorder buffer;
     * then some headroom, rounded to 2^n - 1 (optimum for rte_mempool). */
    uint64_t per = static_cast<uint64_t>(cfg.rx_queues) * cfg.rxd + cfg.tx_lanes * (cfg.txd + MAX_BURST) + MAX_BURST;
    if (cfg.dist()) {
        per += static_cast<uint64_t>(cfg.workers_per_master() + (cfg.dist_self ? 1 : 0)) * (cfg.dist_ring + MAX_BURST);
        if (cfg.dist_order == DistOrder::Seqn)
            per += dist_rob_size(cfg);
        if (cfg.dist_split()) /* the TX master's mempool cache (flushed at 1.5 x its size) */
            per += 2 * RTE_MEMPOOL_CACHE_MAX_SIZE;
    }
    if (cfg.shq()) {
        /* The shared ring may hold one lcore's packets alone, and every
         * lcore of the queue has a cache on the queue's pool (flushed at
         * 1.5 x the cache size). */
        per += static_cast<uint64_t>(cfg.shq_ring) + static_cast<uint64_t>(cfg.shared_txq) * 2 * RTE_MEMPOOL_CACHE_MAX_SIZE;
    }
    uint64_t n = static_cast<uint64_t>(nb_owners) * per + static_cast<uint64_t>(nb_owners) * RTE_MEMPOOL_CACHE_MAX_SIZE;
    n = n + n / 4;
    if (n < 8192)
        n = 8192;
    uint64_t p = 1;
    while (p - 1 < n)
        p <<= 1;
    return static_cast<unsigned>(p - 1);
}

int create_pools(AppState &st)
{
    int socket = rte_eth_dev_socket_id(st.port_id);
    if (socket < 0)
        socket = static_cast<int>(rte_socket_id());
    const AppConfig &cfg = st.cfg;
    if (cfg.per_lcore_pool && (cfg.shq() || cfg.sw_sq_on() || cfg.elastic)) {
        /* --shared-txq / --sw-sq: one pool per group of lcores sharing a TX
         * queue or an SQ. The port's MBUF_FAST_FREE lets the mlx5 PMD return
         * a completed batch to the pool of its first mbuf, which assumes one
         * pool per queue; with a pool per lcore the shared queue mixed them
         * and one lcore's pool drained into another's
         * (rx_mbuf_allocation_errors, verified 2026-11-04).
         * --elastic: one pool per group of lanes too. A lane's RX and TX queue
         * then keep their pool whichever of the group's lcores serves the lane. */
        const unsigned per_group = cfg.shq() ? cfg.shared_txq : cfg.sw_sq_on() ? cfg.sw_sq : cfg.musq_group_eff();
        const unsigned n = pool_size_for(cfg, per_group);
        std::vector<struct rte_mempool *> group_pool((cfg.nb_workers() - cfg.plain_lcores) / per_group, nullptr);
        for (unsigned i = 0; i < st.nb_workers; i++) {
            WorkerCtx &w = st.workers[i];
            if (w.plain) {
                /* --plain-lcores: an ordinary queue pair of its own, so a pool of its own, sized as a plain
                 * lcore's. */
                const unsigned pn = pool_size_for(cfg, 1, true);
                char name[RTE_MEMPOOL_NAMESIZE];
                snprintf(name, sizeof(name), "mbuf_pool_lc%u", w.lcore_id);
                w.pool = rte_pktmbuf_pool_create(name, pn, RTE_MEMPOOL_CACHE_MAX_SIZE, 0, RTE_MBUF_DEFAULT_BUF_SIZE, socket);
                if (w.pool == nullptr) {
                    APP_LOG_ERR("cannot create mempool %s (%u mbufs): %s", name, pn, rte_strerror(rte_errno));
                    return -1;
                }
                st.pools.push_back(w.pool);
                APP_LOG_INFO("mempool %s: %u mbufs on socket %d (plain lcore)", name, pn, socket);
                continue;
            }
            struct rte_mempool *&p = group_pool[w.musq_group];
            if (p == nullptr) {
                char name[RTE_MEMPOOL_NAMESIZE];
                snprintf(name, sizeof(name), "mbuf_pool_grp%u", w.musq_group);
                p = rte_pktmbuf_pool_create(name, n, RTE_MEMPOOL_CACHE_MAX_SIZE, 0, RTE_MBUF_DEFAULT_BUF_SIZE, socket);
                if (p == nullptr) {
                    APP_LOG_ERR("cannot create mempool %s (%u mbufs): %s", name, n, rte_strerror(rte_errno));
                    return -1;
                }
                st.pools.push_back(p);
                APP_LOG_INFO("mempool %s: %u mbufs on socket %d (the %u lcores of %s %u)", name, n, socket, per_group,
                             cfg.shq() ? "shared tx queue" : cfg.sw_sq_on() ? "software-shared SQ" : "elastic group",
                             w.musq_group);
            }
            w.pool = p;
        }
    } else if (cfg.per_lcore_pool) {
        const unsigned n = pool_size_for(cfg, 1);
        for (unsigned i = 0; i < st.nb_workers; i++) {
            if (st.workers[i].dist_role == DistRole::Worker || st.workers[i].dist_role == DistRole::TxMaster)
                continue; /* no RX queue: its mbufs come from its master's pool */
            char name[RTE_MEMPOOL_NAMESIZE];
            snprintf(name, sizeof(name), "mbuf_pool_lc%u", st.workers[i].lcore_id);
            struct rte_mempool *p = rte_pktmbuf_pool_create(name, n, RTE_MEMPOOL_CACHE_MAX_SIZE, 0,
                                                            RTE_MBUF_DEFAULT_BUF_SIZE, socket);
            if (p == nullptr) {
                APP_LOG_ERR("cannot create mempool %s (%u mbufs): %s", name, n, rte_strerror(rte_errno));
                return -1;
            }
            st.workers[i].pool = p;
            st.pools.push_back(p);
            APP_LOG_INFO("mempool %s: %u mbufs on socket %d", name, n, socket);
        }
    } else {
        const unsigned n = pool_size_for(cfg, cfg.nb_queue_lcores());
        struct rte_mempool *p = rte_pktmbuf_pool_create("mbuf_pool", n, RTE_MEMPOOL_CACHE_MAX_SIZE, 0,
                                                        RTE_MBUF_DEFAULT_BUF_SIZE, socket);
        if (p == nullptr) {
            APP_LOG_ERR("cannot create mempool (%u mbufs): %s", n, rte_strerror(rte_errno));
            return -1;
        }
        for (unsigned i = 0; i < st.nb_workers; i++)
            if (st.workers[i].dist_role != DistRole::Worker && st.workers[i].dist_role != DistRole::TxMaster)
                st.workers[i].pool = p;
        st.pools.push_back(p);
        APP_LOG_INFO("mempool mbuf_pool: %u mbufs on socket %d (shared)", n, socket);
    }
    return 0;
}

/* l3fwd check_all_ports_link_status, single port. */
static void wait_link_up(uint16_t port_id)
{
    constexpr int CHECK_INTERVAL_MS = 100;
    constexpr int MAX_CHECK = 90;
    struct rte_eth_link link;
    for (int i = 0; i < MAX_CHECK; i++) {
        memset(&link, 0, sizeof(link));
        const int ret = rte_eth_link_get_nowait(port_id, &link);
        if (ret < 0) {
            APP_LOG_WARN("port %u link get failed: %s", port_id, rte_strerror(-ret));
            return;
        }
        if (link.link_status == RTE_ETH_LINK_UP) {
            char text[RTE_ETH_LINK_MAX_STR_LEN];
            rte_eth_link_to_str(text, sizeof(text), &link);
            APP_LOG_INFO("port %u %s", port_id, text);
            return;
        }
        rte_delay_ms(CHECK_INTERVAL_MS);
    }
    APP_LOG_WARN("port %u link is still down after %d ms", port_id, CHECK_INTERVAL_MS * MAX_CHECK);
}

int configure_port(AppState &st)
{
    const AppConfig &cfg = st.cfg;
    const uint16_t port = st.port_id;
    const uint16_t nq = static_cast<uint16_t>(cfg.nb_rx_queues());
    const uint16_t ntxq = static_cast<uint16_t>(cfg.nb_tx_queues());
    struct rte_eth_dev_info dev_info;
    int ret = rte_eth_dev_info_get(port, &dev_info);
    if (ret != 0) {
        APP_LOG_ERR("rte_eth_dev_info_get(%u): %s", port, strerror(-ret));
        return -1;
    }
    if (nq > dev_info.max_rx_queues || ntxq > dev_info.max_tx_queues) {
        APP_LOG_ERR("port %u supports %u rx / %u tx queues, need %u / %u", port,
                    dev_info.max_rx_queues, dev_info.max_tx_queues, nq, ntxq);
        return -1;
    }

    /* l3fwd port_conf (examples/l3fwd/main.c). */
    struct rte_eth_conf conf;
    memset(&conf, 0, sizeof(conf));
    conf.rxmode.mq_mode = nq > 1 ? RTE_ETH_MQ_RX_RSS : RTE_ETH_MQ_RX_NONE;
    /* No RX offloads: nothing reads the checksum flags (testpmd's default too),
     * and each one costs the PMD's RX path per packet. */
    conf.rxmode.offloads = 0;
    conf.rx_adv_conf.rss_conf.rss_key = nullptr;
    /* Hash on L4 ports too (korba), not only IP (l3fwd): a single IP pair with
     * many UDP ports then spreads over the queues in plain RSS mode. In DOCA
     * modes the pipeline steers explicitly and this is moot. */
    conf.rx_adv_conf.rss_conf.rss_hf =
        (RTE_ETH_RSS_IP | RTE_ETH_RSS_UDP | RTE_ETH_RSS_TCP) & dev_info.flow_type_rss_offloads;
    if (cfg.rss_src_only) {
        /* --rss-hash src: the outer IPv4 source only, so each SA (one source
         * address) stays on one queue whatever its destinations. mlx5 takes
         * the L3_SRC_ONLY modifier together with RTE_ETH_RSS_IP. */
        conf.rx_adv_conf.rss_conf.rss_hf = RTE_ETH_RSS_IP | RTE_ETH_RSS_L3_SRC_ONLY;
        if ((conf.rx_adv_conf.rss_conf.rss_hf & dev_info.flow_type_rss_offloads) != conf.rx_adv_conf.rss_conf.rss_hf) {
            APP_LOG_ERR("--rss-hash src: the port does not offer RSS on the IPv4 source only (offloads 0x%lx)",
                        static_cast<unsigned long>(dev_info.flow_type_rss_offloads));
            return -1;
        }
        if (nq <= 1)
            APP_LOG_WARN("--rss-hash src with one RX queue: nothing to spread");
    }
    conf.txmode.mq_mode = RTE_ETH_MQ_TX_NONE;
    if (dev_info.tx_offload_capa & RTE_ETH_TX_OFFLOAD_MBUF_FAST_FREE)
        conf.txmode.offloads |= RTE_ETH_TX_OFFLOAD_MBUF_FAST_FREE;

    APP_LOG_INFO("configuring port %u: %u rx + %u tx queues, rss_hf=%#lx rx_offloads=%#lx tx_offloads=%#lx",
                 port, nq, ntxq, static_cast<unsigned long>(conf.rx_adv_conf.rss_conf.rss_hf),
                 static_cast<unsigned long>(conf.rxmode.offloads),
                 static_cast<unsigned long>(conf.txmode.offloads));
    ret = rte_eth_dev_configure(port, nq, ntxq, &conf);
    if (ret < 0) {
        APP_LOG_ERR("rte_eth_dev_configure(%u): %s", port, rte_strerror(-ret));
        return -1;
    }
    uint16_t rxd = cfg.rxd, txd = cfg.txd;
    ret = rte_eth_dev_adjust_nb_rx_tx_desc(port, &rxd, &txd);
    if (ret < 0) {
        APP_LOG_ERR("rte_eth_dev_adjust_nb_rx_tx_desc(%u): %s", port, rte_strerror(-ret));
        return -1;
    }
    if (rxd != cfg.rxd || txd != cfg.txd)
        APP_LOG_WARN("descriptor counts adjusted by the PMD: rxd %u -> %u, txd %u -> %u",
                     cfg.rxd, rxd, cfg.txd, txd);

    struct rte_ether_addr mac;
    rte_eth_macaddr_get(port, &mac);
    char macs[RTE_ETHER_ADDR_FMT_SIZE];
    rte_ether_format_addr(macs, sizeof(macs), &mac);
    APP_LOG_INFO("port %u MAC %s", port, macs);

    for (unsigned i = 0; i < st.nb_workers; i++) {
        WorkerCtx &w = st.workers[i];
        if (w.dist_role == DistRole::Worker)
            continue; /* software worker: no NIC queues (dist_init logs it) */
        const unsigned socket = rte_lcore_to_socket_id(w.lcore_id);
        struct rte_eth_txconf txconf = dev_info.default_txconf;
        txconf.offloads = conf.txmode.offloads;
        for (unsigned l = 0; l < w.nb_tx_lanes; l++) {
            ret = rte_eth_tx_queue_setup(port, w.txbuf[l].queue_id, txd, socket, &txconf);
            if (ret < 0) {
                APP_LOG_ERR("rte_eth_tx_queue_setup(%u, q%u): %s", port, w.txbuf[l].queue_id, rte_strerror(-ret));
                return -1;
            }
        }
        struct rte_eth_rxconf rxconf = dev_info.default_rxconf;
        rxconf.offloads = conf.rxmode.offloads;
        for (unsigned k = 0; k < w.nb_rx_queues; k++) {
            const uint16_t q = static_cast<uint16_t>(w.queue_id + k);
            ret = rte_eth_rx_queue_setup(port, q, rxd, socket, &rxconf, w.pool);
            if (ret < 0) {
                APP_LOG_ERR("rte_eth_rx_queue_setup(%u, q%u): %s", port, q, rte_strerror(-ret));
                return -1;
            }
        }
        if (w.dist_role == DistRole::TxMaster)
            APP_LOG_INFO("lcore %u: port %u tx queue %u (TX master of master %u), socket %u",
                         w.lcore_id, port, w.txbuf[0].queue_id, w.master_idx, socket);
        else if (cfg.shq())
            APP_LOG_INFO("lcore %u: port %u rx queue(s) %u..%u, shared tx queue %u (lane %u of %u%s), pool %s, socket %u",
                         w.lcore_id, port, w.queue_id, w.queue_id + w.nb_rx_queues - 1, w.txbuf[0].queue_id,
                         w.lane_in_group, cfg.shared_txq, w.nb_tx_lanes ? ", set up here" : "", w.pool->name, socket);
        else if (w.nb_tx_lanes == 0)
            APP_LOG_INFO("lcore %u: port %u rx queue(s) %u..%u (RX master, tx queue %u on its TX master), pool %s, socket %u",
                         w.lcore_id, port, w.queue_id, w.queue_id + w.nb_rx_queues - 1, w.master_idx, w.pool->name,
                         socket);
        else if (w.nb_rx_queues > 1)
            APP_LOG_INFO("lcore %u: port %u rx queues %u..%u (polled in turn), tx queue(s) %u..%u, pool %s, socket %u",
                         w.lcore_id, port, w.queue_id, w.queue_id + w.nb_rx_queues - 1, w.txbuf[0].queue_id,
                         w.txbuf[w.nb_tx_lanes - 1].queue_id, w.pool->name, socket);
        else if (w.nb_tx_lanes == 1)
            APP_LOG_INFO("lcore %u: port %u queue %u (rx+tx%s), pool %s, socket %u",
                         w.lcore_id, port, w.queue_id, w.plain ? "; an ordinary TX queue beside the groups" : "",
                         w.pool->name, socket);
        else
            APP_LOG_INFO("lcore %u: port %u rx queue %u, tx queues %u..%u (%u lanes dealt in turn), pool %s, socket %u",
                         w.lcore_id, port, w.queue_id, w.txbuf[0].queue_id,
                         w.txbuf[w.nb_tx_lanes - 1].queue_id, w.nb_tx_lanes, w.pool->name, socket);
        if (cfg.musq_groups > 1 && !w.plain)
            APP_LOG_INFO("lcore %u: mu_sq group %u, lane %u", w.lcore_id, w.musq_group, w.lane_in_group);
        if (cfg.el_rss) {
            /* --el-rss: the lcore's own queue pair behind the groups' queues, on its group's pool */
            const uint16_t q = static_cast<uint16_t>(cfg.nb_group_tx_queues() + w.worker_idx);
            uint16_t ptxd = el_rss_txd(cfg);
            ret = rte_eth_tx_queue_setup(port, q, ptxd, socket, &txconf);
            if (ret == 0)
                ret = rte_eth_rx_queue_setup(port, q, rxd, socket, &rxconf, w.pool);
            if (ret < 0) {
                APP_LOG_ERR("--el-rss: queue %u of lcore %u: %s", q, w.lcore_id, rte_strerror(-ret));
                return -1;
            }
            APP_LOG_INFO("lcore %u: port %u queue %u (rx+tx, its own: an ordinary TX queue of %u descriptors), pool %s",
                         w.lcore_id, port, q, ptxd, w.pool->name);
        }
    }

    if (cfg.sn_meta || cfg.test_meta == 2) {
        /* --sn-source meta: with the flow-metadata field registered before the port starts, the mlx5 PMD
         * copies each completion's metadata into the mbuf (mlx5_flow_rxq_dynf_set at dev_start). */
        if (rte_flow_dynf_metadata_register() < 0) {
            APP_LOG_ERR("cannot register the mbuf flow-metadata field: %s", rte_strerror(rte_errno));
            return -1;
        }
        APP_LOG_INFO("mbuf flow-metadata field registered at offset %d of the mbuf (cache line %d), flag bit %d: the "
                     "NIC's pkt_meta (the ESP SN) reaches the mbuf", rte_flow_dynf_metadata_offs,
                     rte_flow_dynf_metadata_offs / RTE_CACHE_LINE_SIZE,
                     __builtin_ctzll(rte_flow_dynf_metadata_mask ? rte_flow_dynf_metadata_mask : 1));
    }
    ret = rte_eth_dev_start(port);
    if (ret < 0) {
        APP_LOG_ERR("rte_eth_dev_start(%u): %s", port, rte_strerror(-ret));
        return -1;
    }
    /* The TX routine the PMD selected at start: on mlx5 "Enhanced MPW ..." or,
     * with txq_mpw_en=0, "No MPW ..." (one SEND WQE per packet). */
    struct rte_eth_burst_mode tx_mode;
    if (rte_eth_tx_burst_mode_get(port, 0, &tx_mode) == 0)
        APP_LOG_INFO("port %u TX burst mode: %s", port, tx_mode.info);
    if (cfg.promisc) {
        ret = rte_eth_promiscuous_enable(port);
        if (ret != 0) {
            APP_LOG_ERR("rte_eth_promiscuous_enable(%u): %s", port, rte_strerror(-ret));
            return -1;
        }
    }
    wait_link_up(port);
    /* --steer-src: source i -> RX queue i, ahead of RSS (rules outrank the
     * port's default RSS flow). */
    for (size_t i = 0; i < cfg.steer_src.size(); i++) {
        rte_be32_t a;
        inet_pton(AF_INET, cfg.steer_src[i].c_str(), &a);
        struct rte_flow_attr attr;
        memset(&attr, 0, sizeof(attr));
        attr.ingress = 1;
        struct rte_flow_item_ipv4 spec, mask;
        memset(&spec, 0, sizeof(spec));
        memset(&mask, 0, sizeof(mask));
        spec.hdr.src_addr = a;
        mask.hdr.src_addr = RTE_BE32(0xffffffff);
        struct rte_flow_item pattern[3];
        memset(pattern, 0, sizeof(pattern));
        pattern[0].type = RTE_FLOW_ITEM_TYPE_ETH;
        pattern[1].type = RTE_FLOW_ITEM_TYPE_IPV4;
        pattern[1].spec = &spec;
        pattern[1].mask = &mask;
        pattern[2].type = RTE_FLOW_ITEM_TYPE_END;
        struct rte_flow_action_queue queue;
        queue.index = static_cast<uint16_t>(i);
        struct rte_flow_action actions[2];
        memset(actions, 0, sizeof(actions));
        actions[0].type = RTE_FLOW_ACTION_TYPE_QUEUE;
        actions[0].conf = &queue;
        actions[1].type = RTE_FLOW_ACTION_TYPE_END;
        struct rte_flow_error err;
        memset(&err, 0, sizeof(err));
        if (rte_flow_create(port, &attr, pattern, actions, &err) == nullptr) {
            APP_LOG_ERR("--steer-src: rte_flow_create(src %s -> queue %zu): %s", cfg.steer_src[i].c_str(), i,
                        err.message ? err.message : "?");
            return -1;
        }
        APP_LOG_INFO("--steer-src: IPv4 source %s -> RX queue %zu", cfg.steer_src[i].c_str(), i);
    }
    return 0;
}

void stop_port(AppState &st)
{
    APP_LOG_INFO("stopping port %u", st.port_id);
    const int ret = rte_eth_dev_stop(st.port_id);
    if (ret != 0)
        APP_LOG_WARN("rte_eth_dev_stop(%u): %s", st.port_id, rte_strerror(-ret));
    rte_eth_dev_close(st.port_id);
}

void free_pools(AppState &st)
{
    for (auto *p : st.pools)
        rte_mempool_free(p);
    st.pools.clear();
}
