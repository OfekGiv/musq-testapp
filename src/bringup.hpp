#pragma once

#include "app.hpp"

/* DOCA DPDK-bridge probe of the real PF (after rte_eal_init, before any
 * ethdev call). Creates ethdev port 0. */
int doca_probe(const AppConfig &cfg);
/* Install the DOCA Flow steering pipeline (after rte_eth_dev_start): groups
 * steering groups of lanes RX queues each (group g = queues g*lanes..); the
 * NIC hashes a flow to a group and round-robins inside it. Then logs the
 * --hash-probe flows' groups. */
int doca_init(const AppConfig &cfg, unsigned groups, unsigned lanes);
/* --buckets: the hash bucket of the flow src_ip -> the --hash-probe destination (2.2.2.2 by default) and the group
 * it points to now; and re-pointing a bucket while traffic flows (main lcore only). -1 without the SDK's support. */
int doca_bucket_of(const AppConfig &cfg, const std::string &src_ip, uint16_t *bucket, uint16_t *group);
int doca_bucket_set_group(uint16_t bucket, uint16_t group, uint64_t *latency_ns);
/* --el-rss: the NIC's gate of a group to RSS over the group's lcores' own queues, or back to its ring. 0 or -1. */
int doca_group_set_target(uint16_t group, bool rss, uint64_t *latency_ns);
/* --buckets: packets the NIC counted in each bucket's hash entry since the start (n <= buckets). 0 or -1. */
int doca_bucket_counters(uint64_t *pkts, uint16_t n);
/* The group a bucket points to now, -1 without the SDK's support. */
int doca_bucket_group(uint16_t bucket);
void doca_cleanup();

/* Fill AppState::workers from the EAL worker lcores (queue id == worker index). */
int setup_workers(AppState &st);
int create_pools(AppState &st);
/* configure + queues + start + promisc + link wait, on st.port_id. */
int configure_port(AppState &st);
void stop_port(AppState &st);
void free_pools(AppState &st);
