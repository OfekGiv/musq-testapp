/* Real, stateless network functions run by the responder on every packet
 * before the header swap (--nf): static destination NAT, a Maglev load
 * balancer, L3 forwarding on an rte_fib route table, per-flow statistics and
 * per-subscriber billing. They act on the outer Ethernet/IPv4 header and the
 * SPI (the ESP payload is the requester NIC's ciphertext), never drop a packet
 * and never change a length: a packet they cannot handle (not IPv4 with a
 * 20-byte header, or no table entry) passes unchanged and counts as an NF miss.
 * Shared tables are built once at start-up on the port's socket and only read
 * afterwards; stats, billing and the LB's backend counts go into per-lcore
 * tables, summed after the workers stop (nf_report). One TSC pair per burst
 * times the NF (WorkerStats::nf_cycles). See README, "Network functions". */
#pragma once

#include "app.hpp"

struct NfLcore;

/* One burst through the lcore's NF: from process_burst (mbufs: responder,
 * mu_sq, software SQ, RSS, shared TX queue, a distributor master's own share)
 * and from process_tokens (tokens: distributor workers). */
void nf_mbufs(NfLcore *c, struct rte_mbuf **pkts, uint16_t n, WorkerStats &s);
void nf_tokens(NfLcore *c, void *const *tok, uint16_t n, WorkerStats &s);
/* --nf-miss drop: free the packets of the last nf_mbufs() burst the NF missed
 * and leave nullptr in their place (tx_send_holes); returns how many. */
uint16_t nf_take_drops(NfLcore *c, struct rte_mbuf **pkts, WorkerStats &s);

/* Build the tables and give every lcore that processes packets its NfLcore
 * (after dist_init/shq_init, before the workers start). 0 when --nf none. */
int nf_init(AppState &st);
/* After the workers have stopped: the summed NF counters and "NF check:" lines. */
void nf_report(AppState &st);
void nf_cleanup(AppState &st);
/* --nf-selftest N: build the tables without a NIC, run N synthetic packets
 * through both burst paths at several burst sizes and compare every output
 * frame and counter with a scalar reference. 0 = PASS. */
int nf_selftest(AppState &st);

const char *nf_kind_name(NfKind k);
