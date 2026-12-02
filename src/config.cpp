#include "config.hpp"
#include "nf.hpp"

#include <cxxopts.hpp>
#include <fmt/format.h>

#include <arpa/inet.h>

#include <rte_ether.h>

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <sstream>

static bool parse_lcore_list(const std::string &s, std::vector<unsigned> &out, std::string &err)
{
    out.clear();
    std::stringstream ss(s);
    std::string tok;
    while (std::getline(ss, tok, ',')) {
        if (tok.empty())
            continue;
        const auto dash = tok.find('-');
        char *end = nullptr;
        if (dash == std::string::npos) {
            const unsigned long v = strtoul(tok.c_str(), &end, 10);
            if (end == tok.c_str() || *end != '\0' || v >= RTE_MAX_LCORE) {
                err = "bad lcore '" + tok + "'";
                return false;
            }
            out.push_back(static_cast<unsigned>(v));
        } else {
            const std::string a = tok.substr(0, dash), b = tok.substr(dash + 1);
            const unsigned long lo = strtoul(a.c_str(), &end, 10);
            if (end == a.c_str() || *end != '\0') { err = "bad lcore range '" + tok + "'"; return false; }
            const unsigned long hi = strtoul(b.c_str(), &end, 10);
            if (end == b.c_str() || *end != '\0' || hi < lo || hi >= RTE_MAX_LCORE) {
                err = "bad lcore range '" + tok + "'";
                return false;
            }
            for (unsigned long v = lo; v <= hi; v++)
                out.push_back(static_cast<unsigned>(v));
        }
    }
    std::sort(out.begin(), out.end());
    if (std::adjacent_find(out.begin(), out.end()) != out.end()) {
        err = "duplicate lcore in '" + s + "'";
        return false;
    }
    if (out.empty()) {
        err = "empty lcore list";
        return false;
    }
    return true;
}

static bool parse_u64(const std::string &s, uint64_t &v)
{
    char *end = nullptr;
    v = strtoull(s.c_str(), &end, 10);
    return end != s.c_str() && *end == '\0';
}

static bool parse_port_range(const std::string &s, uint16_t &lo, uint16_t &hi)
{
    uint64_t a, b;
    const auto dash = s.find('-');
    if (dash == std::string::npos) {
        if (!parse_u64(s, a) || a > 65535)
            return false;
        lo = hi = static_cast<uint16_t>(a);
        return true;
    }
    if (!parse_u64(s.substr(0, dash), a) || !parse_u64(s.substr(dash + 1), b) || a > 65535 || b > 65535 || b < a)
        return false;
    lo = static_cast<uint16_t>(a);
    hi = static_cast<uint16_t>(b);
    return true;
}

/* fixed:<ns> | bimodal:<lo_ns>/<hi_ns>/<pct_hi> | exp:<mean_ns> | header */
static bool parse_work_spec(const std::string &s, WorkSpec &w, std::string &err)
{
    w = WorkSpec{};
    if (s == "header") {
        w.kind = WorkKind::Header;
        return true;
    }
    const auto colon = s.find(':');
    const std::string kind = s.substr(0, colon);
    const std::string arg = colon == std::string::npos ? "" : s.substr(colon + 1);
    if (kind == "fixed") {
        w.kind = WorkKind::Fixed;
        if (!parse_u64(arg, w.lo_ns)) { err = "fixed:<ns> expected"; return false; }
        return true;
    }
    if (kind == "exp") {
        w.kind = WorkKind::Exp;
        if (!parse_u64(arg, w.lo_ns)) { err = "exp:<mean_ns> expected"; return false; }
        return true;
    }
    if (kind == "bimodal") {
        w.kind = WorkKind::Bimodal;
        std::stringstream ss(arg);
        std::string a, b, c;
        uint64_t pct;
        if (!std::getline(ss, a, '/') || !std::getline(ss, b, '/') || !std::getline(ss, c, '/') ||
            !parse_u64(a, w.lo_ns) || !parse_u64(b, w.hi_ns) || !parse_u64(c, pct) || pct > 100) {
            err = "bimodal:<lo_ns>/<hi_ns>/<pct_hi> expected (pct 0..100)";
            return false;
        }
        w.pct_hi = static_cast<uint32_t>(pct);
        return true;
    }
    err = "unknown work kind '" + kind + "'";
    return false;
}

std::string work_spec_to_string(const WorkSpec &w)
{
    switch (w.kind) {
    case WorkKind::Fixed: return fmt::format("fixed:{}", w.lo_ns);
    case WorkKind::Bimodal: return fmt::format("bimodal:{}/{}/{}", w.lo_ns, w.hi_ns, w.pct_hi);
    case WorkKind::Exp: return fmt::format("exp:{}", w.lo_ns);
    case WorkKind::Header: return "header";
    }
    return "?";
}

const char *doca_mode_name(DocaMode m)
{
    switch (m) {
    case DocaMode::None: return "none";
    case DocaMode::MetaRr: return "meta_rr";
    case DocaMode::EspRr: return "esp_rr";
    case DocaMode::EspRss: return "esp_rss";
    }
    return "?";
}
const char *tx_mode_name(TxMode m) { return m == TxMode::Immediate ? "immediate" : "accumulate"; }
const char *swap_mode_name(SwapMode m)
{
    switch (m) {
    case SwapMode::L2L3: return "l2l3";
    case SwapMode::L2: return "l2";
    case SwapMode::None: return "none";
    case SwapMode::L3: return "l3";
    }
    return "?";
}
const char *role_name(Role r) { return r == Role::Responder ? "responder" : "requester"; }
const char *dist_order_name(DistOrder o) { return o == DistOrder::Seqn ? "seqn" : "rr"; }
const char *dist_deal_name(DistDeal d) { return d == DistDeal::Lb ? "lb" : "rr"; }
const char *shq_sync_name(ShqSync s) { return s == ShqSync::Lock ? "lock" : "bitmap"; }
const char *shq_reserve_name(ShqReserve r) { return r == ShqReserve::Tx ? "tx" : "rx"; }
const char *tx_fill_name(TxFill f) { return f == TxFill::Prefill ? "prefill" : "copy"; }
const char *rx_steer_name(RxSteer s)
{
    switch (s) {
    case RxSteer::Flow: return "flow";
    case RxSteer::Rss: return "rss";
    case RxSteer::None: return "none";
    }
    return "?";
}
const char *xstats_mode_name(XstatsMode m)
{
    switch (m) {
    case XstatsMode::Filtered: return "filtered";
    case XstatsMode::All: return "all";
    case XstatsMode::Final: return "final";
    }
    return "?";
}

template <typename T>
static bool parse_enum(const std::string &s, const std::vector<std::pair<const char *, T>> &tbl, T &out)
{
    for (const auto &e : tbl)
        if (s == e.first) { out = e.second; return true; }
    return false;
}

int parse_cli(int argc, char **argv, AppConfig &cfg)
{
    cxxopts::Options opts("musq-testapp",
        "Receive-and-send-back DPDK test app for the mu_sq / DOCA Flow mlx5 feature");
    std::string lcores, doca_mode, tx_mode, work, swap, xstats, role, musq_group, esp_encap, masters, tx_masters;
    bool shared_pool = false, no_promisc = false, no_esp_sn_check = false, sw_sq_stride = false;
    opts.add_options()
        ("pci", "PCI BDF of the data-path port", cxxopts::value<std::string>()->default_value(cfg.pci))
        ("devargs", "Extra mlx5 devargs (appended after mu_sq_log_grp_size)", cxxopts::value<std::string>()->default_value(""))
        ("musq-group", "mu_sq group size (lanes per group): auto (= TX queues / --musq-groups; 0 with --masters), 0 (off) or a power of 2 <= 128", cxxopts::value<std::string>()->default_value("auto"))
        ("musq-groups", "mu_sq groups on the port, each its own shared TX ring (power of 2 <= 64): group g = TX queues g*N..g*N+N-1 with N lanes (--musq-group), so --lcores is G x N lcores, one RX and one TX queue each. In a DOCA mode the NIC hashes a flow (outer IPv4 src+dst) to one group and round-robins inside it (esp_rr only). Needs the prom-dpdk PMD with multi-group mu_sq", cxxopts::value<unsigned>()->default_value("1"))
        ("hash-probe", "responder, DOCA mode with --musq-groups > 1: <src-ip>[+n]:<dst-ip>. Log at start which group each of the n flows src-ip, src-ip+1, .. -> dst-ip lands in (the requester sends from --src-ip + lcore index), e.g. 1.1.1.1+8:2.2.2.2", cxxopts::value<std::string>()->default_value(""))
        ("l,lcores", "Worker lcores, e.g. 2,4,6,8 or 2-8", cxxopts::value<std::string>())
        ("main-lcore", "Lcore running EAL main + stats (not a worker)", cxxopts::value<unsigned>()->default_value("0"))
        ("doca-mode", "none | meta_rr | esp_rr (DOCA Flow steering pipeline) | esp_rss (the RSS baseline behind the NIC's ESP decrypt + decap: the decapped packet is RSS-hashed on IPv4 + TCP/UDP over all queues, one group, no mu_sq)", cxxopts::value<std::string>()->default_value("esp_rr"))
        ("doca-group", "DOCA round-robin steering group size (power of 2)", cxxopts::value<uint16_t>()->default_value("1"))
        ("rx-burst", "rte_eth_rx_burst size (<= tx-burst, except for a responder in accumulate mode, which splits a large RX burst into tx-burst sends)", cxxopts::value<uint16_t>()->default_value("32"))
        ("tx-burst", "Max packets per rte_eth_tx_burst call (power of 2; one mu_sq slot)", cxxopts::value<uint16_t>()->default_value("32"))
        ("tx-mode", "immediate | accumulate (buffer up to tx-burst, drain on timer)", cxxopts::value<std::string>()->default_value("accumulate"))
        ("tx-drain-us", "TX buffer drain interval in us (accumulate mode)", cxxopts::value<uint64_t>()->default_value("100"))
        ("work", "Mock work per packet: fixed:<ns> | bimodal:<lo_ns>/<hi_ns>/<pct_hi> | exp:<mean_ns> | header", cxxopts::value<std::string>()->default_value("fixed:0"))
        ("swap", "Header rewrite before send-back: l2l3 | l2 | none | l3 (the IPv4 addresses and UDP ports but not the MACs: for --nf l3fwd, which writes the MACs itself)", cxxopts::value<std::string>()->default_value("l2l3"))
        ("nf", "responder: a real network function on every packet before the swap, on the outer IPv4 header and SPI: none | nat (static 1:1 destination NAT into 10/8) | lb (Maglev load balancer: destination IP and MAC become a backend's) | l3fwd (rte_fib DIR24_8 route lookup, next-hop MACs, TTL) | stats (per-flow packet/byte counters, flow = destination + SPI) | billing (per-subscriber accounting: longest-prefix match of the destination, tariff plan, charge units). Tables are read-only, counters per lcore; needs --dst-pop. See README, \"Network functions\"", cxxopts::value<std::string>()->default_value("none"))
        ("dst-pop", "Destination population: this many IPv4 unicast addresses (power of 2, 1024..16M) scattered over the address space by --dst-seed, the same on both hosts. Requester: each packet's outer destination is drawn from it (--dst-zipf); responder: the --nf tables are built for it. 0 = off", cxxopts::value<uint32_t>()->default_value("0"))
        ("dst-seed", "--dst-pop: seed of the population (and of the NF tables)", cxxopts::value<uint64_t>()->default_value("1"))
        ("dst-zipf", "requester, --dst-pop: Zipf exponent of the destinations' popularity (rank r drawn with probability ~ 1/(r+1)^s); 0 = uniform", cxxopts::value<double>()->default_value("0.99"))
        ("dst-inner", "requester, --dst-pop with --traffic esp --esp-encap sw: put the drawn destination into a plaintext inner IPv4/UDP header after the ESP SPI/SN, as a tunnel carries its flows; the outer header stays fixed per SA (lcore)", cxxopts::value<bool>()->default_value("false"))
        ("dst-seq", "requester, --dst-pop: destinations drawn ahead per lcore and sent in a loop (power of 2)", cxxopts::value<uint32_t>()->default_value("1048576"))
        ("nf-lb-services", "--nf lb: services (a destination hash picks one; power of 2 <= 4096)", cxxopts::value<unsigned>()->default_value("16"))
        ("nf-lb-backends", "--nf lb: backends per service", cxxopts::value<unsigned>()->default_value("64"))
        ("nf-lb-pool", "--nf lb: distinct backends (172.16/12, MAC 02:00:00:00:xx:xx) the services draw from", cxxopts::value<unsigned>()->default_value("1024"))
        ("nf-lb-table", "--nf lb: Maglev lookup table slots per service (a prime)", cxxopts::value<unsigned>()->default_value("65537"))
        ("nf-routes", "--nf l3fwd: synthetic routes /8../24 with a BGP-like prefix-length mix", cxxopts::value<unsigned>()->default_value("524288"))
        ("nf-long-routes", "--nf l3fwd: routes /25../32 anchored at population addresses (each needs a tbl8 group)", cxxopts::value<unsigned>()->default_value("16384"))
        ("nf-nexthops", "--nf l3fwd: next-hop table entries", cxxopts::value<unsigned>()->default_value("256"))
        ("nf-nh-mac", "--nf l3fwd: the next hops' MAC, i.e. the requester's port", cxxopts::value<std::string>()->default_value(""))
        ("nf-fib-lookup", "--nf l3fwd|billing: rte_fib lookup: vector (AVX-512; EAL gets --force-max-simd-bitwidth=512) | scalar", cxxopts::value<std::string>()->default_value("vector"))
        ("nf-spis", "--nf stats: the SPIs the flows carry, <base>+<n> (the requester's --esp-spi and its number of SAs)", cxxopts::value<std::string>()->default_value("0x1000+2"))
        ("nf-bill-subs", "--nf billing: subscribers", cxxopts::value<unsigned>()->default_value("65536"))
        ("nf-bill-plans", "--nf billing: tariff plans (<= 256)", cxxopts::value<unsigned>()->default_value("16"))
        ("nf-selftest", "--nf: build the tables without a NIC (EAL --no-pci --no-huge), run this many synthetic packets through both burst paths at burst sizes 1..512 and compare every frame and counter with a scalar reference; exit 0 on PASS", cxxopts::value<uint64_t>()->default_value("0"))
        ("esp-decap", "responder, --doca-mode esp_rr: none (the packet reaches the app with its ESP header) | nic (the NIC decrypts the requester's ESP, its test SA from --esp-encap hw, and strips it after copying the SN steer bits, so the app gets the original packet; prom-dpdk DOCA pipeline with DOCA_PIPELINES_ESP_DECAP) | keep (the NIC decrypts and leaves the ESP layer on the packet, SPI and SN included, and so does the app: the packet goes back with ESP around the plain payload; a diagnostic) | app (the NIC decrypts, the app strips the ESP layer itself after keeping the SPI and the SN for the lane, so --sn-recovery and the elastic steps work as with the header; --elastic only; rows \"ESP stripped\", \"ESP strip bad\"). keep and app need the elastic copy's pipelines SDK (MUSQ_BUILD=o3el). esp_rss always decaps", cxxopts::value<std::string>()->default_value("none"))
        ("nf-pop-file", "responder, --nf: build the NF tables for the destinations in this file (one dotted quad per line, e.g. a trace's .dst from trace_convert.py) instead of --dst-pop", cxxopts::value<std::string>()->default_value(""))
        ("nf-miss", "responder, --nf nat: pass (a packet without a mapping goes on unchanged) | drop (it is dropped; with --skip-holes its slot on a mu_sq / --sw-sq lane is skipped)", cxxopts::value<std::string>()->default_value("pass"))
        ("nf-miss-rate", "responder, --nf nat: this share (0..1) of the destinations gets no mapping (a fixed subset, by a hash of the address), so their packets miss", cxxopts::value<double>()->default_value("0"))
        ("test-drop-every", "responder, diagnostic: drop every K-th packet each lcore receives, after processing, as an NF that drops would (0 = off). With --skip-holes the drop becomes an empty slot on a mu_sq / --sw-sq lane", cxxopts::value<uint32_t>()->default_value("0"))
        ("test-drop-lane", "responder, with --test-drop-every: only the worker with this index in --lcores drops (one lane dropping alone is what puts a ring's lanes out of step); -1 = every worker", cxxopts::value<int>()->default_value("-1"))
        ("skip-holes", "responder: on (a packet it drops becomes an empty slot on a mu_sq / --sw-sq lane, rte_pmd_mlx5_tx_skip of the prom-dpdk PMD, so the lane stays in step with the NIC's round robin; needs 1 packet per WQE) | off (just drop: the lanes fall out of step)", cxxopts::value<std::string>()->default_value("on"))
        ("elastic", "responder, esp_rr with mu_sq or --sw-sq lanes, 1 packet per slot: the elastic layout. The groups and their lanes are as without it (one worker lcore provisioned per lane); which of a group's lcores serve its lanes can change while traffic flows, a core then polls several lanes in turn (see --elastic-start, --reconf)", cxxopts::value<bool>()->default_value("false"))
        ("elastic-start", "--elastic: this many of a group's L lcores serve it at the start, L / C lanes each; the others are parked. A divisor of L; 0 = all L (the fixed layout). Or a list with one entry per group, where 'off' = the group is off at the start: no core serves its lanes and, with --buckets, no bucket points to it (its buckets go to the groups that are on) until a --reconf step turns it on, e.g. 2,off", cxxopts::value<std::string>()->default_value("0"))
        ("reconf", "--elastic: a schedule of steps, each t seconds after the first packet, separated by commas. <t>:<group>=<cores>: the group's lanes are handed over so that this many of its lcores serve it (a divisor of L; 0 = the group goes off, from 0 = it comes on), e.g. 3:0=2,5:0=4. With --sn-recovery on: <t>:align=<group> brings the group's lanes into step (they take the highest of their SN-to-position offsets, post the difference as empty slots and place by SN from then on: after an overload, when the ring has room again); <t>:relearn=<group> the same after each lane learnt its SA again from its next packet (a ring that other SAs left). With --buckets: <t>:b<bucket>=<group> or <t>:ip<source address>=<group> re-points the bucket (of the flow from that address to --hash-probe's destination) to the group; a ring that nothing fed starts in step from its first packet (see --el-gate)", cxxopts::value<std::string>()->default_value(""))
        ("el-gate", "--elastic, a --reconf bucket move to a ring that nothing feeds yet: fast (the new ring's lanes start as soon as each has its first burst and the group's offset is set) | strict (they also wait until the old ring has sent what it received of the flow before the move, so the flow stays in order across it; their RX rings hold what arrives meanwhile). Both waits end after --el-hold-us", cxxopts::value<std::string>()->default_value("fast"))
        ("el-hold-us", "--elastic: the longest a bucket move holds a new ring's lanes, us", cxxopts::value<uint32_t>()->default_value("300"))
        ("el-settle-us", "--elastic: the wait between the NIC's bucket update and the old lanes' mark of what they hold, us", cxxopts::value<uint32_t>()->default_value("20"))
        ("el-policy", "--elastic: the policy takes the steps itself (stage S4), every --el-policy-ms: a group whose cores are near their limit (RX bursts of 16+ packets, 25 % of them full, or packets lost) takes the next core count; with all cores on, or when its ring refuses, a ring that carries two or more flows sheds one to a group that is off (--buckets); a ring with one flow turns to RSS when RSS is estimated to carry 1.2 x what the ring sends (--el-rss), checked after 1 s and undone with back-off if it did not gain; an RSS group whose busiest core is full while the others are not goes back to its ring; a ring is aligned or relearnt after 1 s without pressure. Growth only. Not with --reconf", cxxopts::value<bool>()->default_value("false"))
        ("el-policy-ms", "--el-policy: the window the policy looks at, ms", cxxopts::value<uint32_t>()->default_value("100"))
        ("el-core-mpps", "--el-policy: one core's capacity (Mpps) the policy plans with: how many cores a group that comes on gets, and the RSS estimate", cxxopts::value<double>()->default_value("15"))
        ("el-rss", "--elastic, --esp-decap nic: provision the RSS fallback (also done by any --reconf rss= / ring= step). Every worker lcore gets one more RX queue and an ordinary TX queue of its own behind the groups' queues (PMD devarg sq_grp_txqs), and the NIC a gate per group that sends the group's flows to its ring's round robin or to RSS over those queues (the wrapped packet's 5-tuple). --reconf <t>:rss=<group> turns a group to RSS: the gate first with --el-gate fast, after the ring has sent what it had with strict; its lanes then rest and each of its lcores serves its own queue. <t>:ring=<group> turns it back: the lanes start in step as a new ring does, and the lcores' own queues are left once they are empty. Needs the elastic copy's PMD and pipelines SDK (MUSQ_BUILD=o3el)", cxxopts::value<bool>()->default_value("false"))
        ("el-drain-pad", "--elastic: empty slots every lane of the ring a bucket left posts behind what it held, once it has received what its RX ring had; 0 = none. The PMD asks for a completion on every comp_n-th slot only, so a ring whose flow has left never learns that its last slots were sent; with at least comp_n slots (mu_sq_comp_n, 128 in the campaigns) each lane crosses a completion and the ring reports its drain. The same number on every lane, and the lane's offset moves with it, so the lanes stay in step. A marked lane also rings a doorbell the PMD held back at once", cxxopts::value<uint32_t>()->default_value("128"))
        ("sn-recovery", "responder, esp_rr with mu_sq or --sw-sq --sw-sq-stride lanes, 1 packet per slot: off | pmd (the PMD's Tx burst places every packet in the slot of the SN its mbuf carries: devarg mu_sq_sn, a PMD built with -DMLX5_MU_SN=1, MUSQ_BUILD=o3sn; the lane only leaves the SN in the mbuf, with --sn-source mac behind --esp-decap nic or with --esp-decap app, and sends its bursts as they come; --elastic with a static start only, no --sn-guard-ms, --sn-idle-pad-us, --reconf, --el-rss or --el-policy yet) | on (each lane places the packet with ESP SN s at its position (s - --sn-base) >> log2(lanes), so a packet that never reaches the lane -- lost before the DUT, NIC discard, RX ring overrun, TX refusal -- becomes an empty slot at the lane's next packet and the lanes stay in step; a packet behind its lane's position is freed; docs/drop-recovery-design.md)", cxxopts::value<std::string>()->default_value("off"))
        ("sn-base", "responder, --sn-recovery: the SA's first ESP SN, a multiple of the lanes per group (both requesters start at 0)", cxxopts::value<uint32_t>()->default_value("0"))
        ("sn-source", "responder, --sn-recovery: header (the lane reads the ESP SN from the packet) | pmd (--sn-recovery pmd behind --esp-decap nic: the NIC copies the SN into the destination MAC as for mac, and the PMD's own Rx burst moves it into the mbuf and restores the address: devarg mu_sq_sn_mac, MUSQ_BUILD=o3sn; the app reads nothing, so it needs no --elastic) | mac (from the packet's destination MAC address, where the NIC copied it with 16 SPI bits ahead of any decap: see --sn-mac-layout) | meta (from the mbuf's flow-metadata field, where the NIC copied the whole SN; ends RX CQE compression) | mark (its low 24 bits from the flow mark, mbuf.hash.fdir.hi; an experiment). meta or mark is needed behind --esp-decap nic; both need the pipelines SDK of MUSQ_BUILD=o3el", cxxopts::value<std::string>()->default_value("header"))
        ("test-meta", "responder, diagnostic, --sn-source header: off | copy (the NIC copies the whole ESP SN into the packet metadata though nothing reads it) | register (and the app registers the mbuf metadata field, so the PMD delivers it): the parts of what --sn-source meta costs", cxxopts::value<std::string>()->default_value("off"))
        ("sn-mac-layout", "responder, --sn-source mac (the NIC copies the ESP SN and 16 SPI bits into the destination MAC address ahead of any decap; --elastic only, the elastic copy's pipelines SDK): where they are in the address: 0 (SN big-endian in bytes 2-5, SPI bits in bytes 0-1) | 1 (SN in bytes 0-3, SPI bits in 4-5) | 2, 3 (the same with the SN byte-swapped). With the ESP header still on the packet (--esp-decap none|keep) the rows \"SN in MAC ...\" count how many packets each layout reads right", cxxopts::value<unsigned>()->default_value("0"))
        ("sn-meta-order", "responder, --sn-source meta: host | swap (the metadata field holds the SN byte-swapped). With the ESP header still on the packet the rows \"SN meta ok / swapped / bad\" show which", cxxopts::value<std::string>()->default_value("host"))
        ("buckets", "responder, esp_rr with --musq-groups >= 2: the NIC's group hash gets this many entries (buckets, a power of 2 from the group count to 1024), each pointing to a group through an entry that can be re-pointed while traffic flows; bucket i starts in group i mod groups (a pipelines SDK with DOCA_PIPELINES_BUCKETS, MUSQ_BUILD=o3el). 0 = one hash entry per group, fixed", cxxopts::value<uint32_t>()->default_value("0"))
        ("bucket-update", "responder, --buckets: entry (a bucket is re-pointed by an in-place update of its pipe's entry) | miss (the bucket's pipe has no entry and its miss forward is re-pointed)", cxxopts::value<std::string>()->default_value("entry"))
        ("test-retarget", "responder, diagnostic, with --buckets: <src-ip>:<ms>. The main lcore moves the bucket of the flow src-ip -> 2.2.2.2 (or --hash-probe's destination) to the next group and back every <ms> ms and reports every update's time. Tests the steering update under traffic; the lanes are not realigned, so order and stranding mean nothing in such a run", cxxopts::value<std::string>()->default_value(""))
        ("sn-guard-ms", "responder, --sn-recovery: the overload guard. A lane whose empty-slot skips have kept coming back short for this many ms (the ring has no room for them: the ring is the limit) places its packets at its fill count from then on, as without recovery, and while skips are short it asks the PMD again only every 10 us. 0 = off: where the ring is the limit the lanes then forward almost nothing (finding 47). The lanes leave step until they are realigned", cxxopts::value<uint32_t>()->default_value("0"))
        ("sn-idle-pad-us", "responder, --sn-recovery: R2, the idle pad. A lane that received nothing for this long and holds nothing posts empty slots up to its group's frontier (it reads its siblings' positions, on that idle tick only), so a lane whose last packets were lost does not strand what the others posted. Rounded up to whole --tx-drain-us ticks; 0 = off", cxxopts::value<uint32_t>()->default_value("0"))
        ("test-rx-loss", "responder, diagnostic: drop packets right after the RX burst, before the app looks at them, as a loss before the DUT would: every:K (every K-th packet of the lcore), rand:P (each with probability P), burst:L/K (L consecutive packets out of every K); empty = off", cxxopts::value<std::string>()->default_value(""))
        ("test-rx-loss-lane", "responder, with --test-rx-loss: only the worker with this index in --lcores drops; -1 = every worker", cxxopts::value<int>()->default_value("-1"))
        ("test-stall-us", "responder, diagnostic: the worker spins this many us without polling every --test-stall-every-ms, so its RX ring overruns in the NIC (a real RX loss); 0 = off", cxxopts::value<uint32_t>()->default_value("0"))
        ("test-stall-every-ms", "responder, with --test-stall-us: ms between two stalls", cxxopts::value<uint32_t>()->default_value("1000"))
        ("test-stall-lane", "responder, with --test-stall-us: only the worker with this index in --lcores stalls; -1 = every worker", cxxopts::value<int>()->default_value("-1"))
        ("group-hash", "responder, --doca-mode esp_rr with --musq-groups > 1: the NIC's group hash on src+dst (outer IPv4, the default) | src (source only, so one SA whose destinations vary stays in one group; needs the prom-dpdk DOCA pipeline with DOCA_PIPELINES_GROUP_HASH)", cxxopts::value<std::string>()->default_value("src+dst"))
        ("reply-src", "responder: every response leaves with this outer IPv4 source (after the NF and the swap, checksum updated), so each SA's responses keep one address pair (the requester's NIC reorders responses whose source varies); empty = off", cxxopts::value<std::string>()->default_value(""))
        ("steer-src", "responder, --doca-mode none: comma-separated IPv4 sources; source i goes to RX queue i through an rte_flow rule ahead of RSS (one SA per queue, the order-keeping RSS reference)", cxxopts::value<std::string>()->default_value(""))
        ("rx-sn-check", "responder, diagnostic: check on arrival that each SA's ESP sequence numbers (SPI --nf-spis base + 0..3) increase on each lcore (rows \"RX SN ...\"): whether the order was already lost before the DUT's software", cxxopts::value<bool>()->default_value("false"))
        ("rss-hash", "responder, --doca-mode none: RSS on ip-l4 (IPv4 addresses and UDP/TCP ports, the default) | src (the outer IPv4 source only: one SA per queue)", cxxopts::value<std::string>()->default_value("ip-l4"))
        ("rxd", "RX descriptors per queue", cxxopts::value<uint16_t>()->default_value("1024"))
        ("txd", "TX descriptors per queue", cxxopts::value<uint16_t>()->default_value("1024"))
        ("shared-pool", "One mbuf pool shared by all workers (default: one pool per worker lcore)", cxxopts::value<bool>(shared_pool))
        ("pool-size", "mbufs per pool (rounded to 2^n - 1), instead of the size derived from the rings; 0 = derived. The NIC's DMA working set grows with it", cxxopts::value<unsigned>()->default_value("0"))
        ("no-promisc", "Do not enable promiscuous mode", cxxopts::value<bool>(no_promisc))
        ("duration", "Run time in seconds (0 = until SIGINT/SIGTERM)", cxxopts::value<double>()->default_value("0"))
        ("warmup", "Seconds before measurement baselines are taken", cxxopts::value<double>()->default_value("0"))
        ("stats-interval", "Seconds between stats reports", cxxopts::value<double>()->default_value("1"))
        ("stats-csv", "Append long-format CSV rows to this file", cxxopts::value<std::string>()->default_value(""))
        ("xstats", "filtered | all | final (xstats printing)", cxxopts::value<std::string>()->default_value("filtered"))
        ("role", "responder | requester (requester: phase 2, not implemented)", cxxopts::value<std::string>()->default_value("responder"))
        ("file-prefix", "EAL --file-prefix", cxxopts::value<std::string>()->default_value("musq"))
        ("log-level", "EAL --log-level (7 = INFO, needed for the \"entering main loop\" ready line)", cxxopts::value<int>()->default_value("7"))
        ("eal-args", "Extra EAL arguments, space separated (e.g. \"--trace=pmd.net.mlx5.tx.lcore\")", cxxopts::value<std::string>()->default_value(""))
        ("rps", "requester: requests per second PER requester lcore", cxxopts::value<uint64_t>()->default_value("1000000"))
        ("tx-on-off", "requester: <on_us>/<off_us>: every lcore sends at --rps only in the on windows of one TSC grid common to all lcores (they pause together, so the DUT's lanes see every burst at once) and only receives in the off windows; the ESP SNs run on. A response whose RTT exceeds the off window is counted as late (it waited in the DUT for the next traffic); a summary per lcore is logged at exit. Default: always on", cxxopts::value<std::string>()->default_value(""))
        ("service-time", "requester: per-request service time asked of the responder (ns spec like --work; sent as us): fixed:<ns> | bimodal:<lo>/<hi>/<pct_hi> | exp:<mean>", cxxopts::value<std::string>()->default_value("fixed:0"))
        ("traffic", "requester: udp | esp (esp = IPv4 proto 50 with incrementing SN, for the esp_rr DUT)", cxxopts::value<std::string>()->default_value("esp"))
        ("frame-size", "requester: frame size on the wire incl. FCS", cxxopts::value<uint16_t>()->default_value("92"))
        ("dst-mac", "requester: destination MAC", cxxopts::value<std::string>()->default_value("f4:20:4d:24:44:86"))
        ("src-mac", "requester: source MAC (default: port MAC)", cxxopts::value<std::string>()->default_value(""))
        ("src-ip", "requester: source IPv4", cxxopts::value<std::string>()->default_value("1.1.1.1"))
        ("dst-ip", "requester: destination IPv4", cxxopts::value<std::string>()->default_value("2.2.2.2"))
        ("sport", "requester/udp: source port or range a-b, cycled per packet", cxxopts::value<std::string>()->default_value("1025-1040"))
        ("dport", "requester/udp: destination port or range a-b", cxxopts::value<std::string>()->default_value("12345"))
        ("tracker-size", "requester: outstanding-request slots per lcore (power of 2)", cxxopts::value<uint32_t>()->default_value("1048576"))
        ("rx-steer", "requester: flow (each lcore sends from src-ip+index, an rte_flow rule returns its responses to its own queue) | rss (per-lcore src IP, RSS spreads responses) | none (one src IP; ESP responses all land on one queue)", cxxopts::value<std::string>()->default_value("flow"))
        ("tx-fill", "requester: prefill (dedicated TX mbuf pool per lcore, the frame template is written into every mbuf once and only the per-request fields are rewritten) | copy (rte_memcpy the whole template into each mbuf, korba behaviour)", cxxopts::value<std::string>()->default_value("prefill"))
        ("esp-encap", "requester, --traffic esp: sw (the lcores write the ESP header and sequence number; nothing is encrypted) | hw (the lcores send plain UDP frames and the NIC encapsulates them as ESP transport mode with AES-GCM: SPI, one sequence number stream counted by the NIC over all lcores together, IV, trailer and ICV; IPsec packet offload through DOCA Flow, needs the build-esphw binary that scripts/run.sh selects; responses come back encrypted and are only counted)", cxxopts::value<std::string>()->default_value("sw"))
        ("esp-sa", "requester, --esp-encap hw: lcore (one IPsec SA per lcore: its own SPI, --esp-spi + lcore index, and its own sequence-number counter in the NIC; needs distinct source IPs) | port (one SA and one SN counter over all lcores together, the original mode; not against a responder with --musq-groups > 1, whose hash would split that one SN stream)", cxxopts::value<std::string>()->default_value("lcore"))
        ("esp-spi", "requester, --traffic esp: SPI base (decimal or 0x..); lcore i writes/gets base + i with --esp-sa lcore (the sw encap too), base alone with --esp-sa port", cxxopts::value<std::string>()->default_value("0x1000"))
        ("rps-steps", "requester, with --src-ips: a schedule of rates, '<t>:<rate>,<rate>,.../<t>:...', one rate per --src-ips address in each step, t seconds after the requester's first packet (rates like --rps-per-src; 0 = the address sends nothing). Before the first step --rps-per-src (or --rps per lcore) holds, so a flow can start, grow, shrink or stop while the others run", cxxopts::value<std::string>()->default_value(""))
        ("rps-per-src", "requester, with --src-ips: requests per second for each of those addresses (comma separated, as many as addresses, e.g. 50e6,10e6), split evenly over the lcores sending from it, instead of --rps per lcore. 0 = the address sends nothing", cxxopts::value<std::string>()->default_value(""))
        ("src-ips", "requester: source IPv4 addresses, comma separated, instead of --src-ip + lcore index: one per lcore in lcore order, or fewer, the lcores then split evenly over them (consecutive lcores share an address; needs --esp-encap hw, where the lcores on one address share one SA and one sequence-number counter in the NIC and so form one flow). Pick them from the responder's --hash-probe log so that each flow lands in its own mu_sq group", cxxopts::value<std::string>()->default_value(""))
        ("no-esp-sn-check", "requester, --traffic esp: do not check that each lcore's responses come back with increasing ESP sequence numbers (rows \"ESP SN reorders\" etc.)", cxxopts::value<bool>(no_esp_sn_check))
        ("tx-file", "requester: stream correctness test; each lcore sends this file once as its own flow, one chunk per request ([8 B chunk index][file bytes], ESP SN = chunk index), then stops sending", cxxopts::value<std::string>()->default_value(""))
        ("tx-trace", "requester, --esp-encap hw --esp-sa port: replay this trace (docs/results/trace-nat-2026-11-07/harness/trace_convert.py: IPv4 TCP/UDP headers, sizes, flow ids) instead of one flow; each flow stays on one lcore in trace order and carries its own sequence, checked per flow on return (rows \"Flow reorders\"); the responses are RSS-hashed over all lcores. With --esp-sa lcore --src-ips instead: each lcore sends from its --src-ips address (not the trace's source) under that address's SA, so the trace splits into one SA, one unbroken SN stream, per address (e.g. one per mu_sq group with the DUT's --group-hash src)", cxxopts::value<std::string>()->default_value(""))
        ("trace-sizes", "requester, --tx-trace: fixed (every frame --frame-size on the wire) | real (the trace's frame sizes on the wire, at least 120 B with the NIC's ESP)", cxxopts::value<std::string>()->default_value("fixed"))
        ("trace-gap-log", "requester, --tx-trace, diagnostic: at exit, describe (addresses, ports, protocol, TCP flags, size) the first N packets per lcore whose flow came back with a gap", cxxopts::value<uint32_t>()->default_value("0"))
        ("trace-pace", "requester, --tx-trace: proportional (each lcore at --rps x lcores x its share of the trace's packets, so the trace's mix holds in time) | equal (every lcore at --rps)", cxxopts::value<std::string>()->default_value("proportional"))
        ("rx-record", "requester: record each lcore's responses in arrival order to <prefix>.w<worker>.{data,idx,json} at exit (needs --tx-file; compare with scripts/stream_compare.py)", cxxopts::value<std::string>()->default_value(""))
        ("pkts-per-wqe", "Packets per TX WQE: 32 (default; mu_sq 32-packet slots / eMPW) or 1 (one packet per WQE: mu_sq 1-WQEBB slots, needs the 1-packet PMD build that scripts/run.sh selects; without mu_sq adds txq_mpw_en=0)", cxxopts::value<unsigned>()->default_value("32"))
        ("tx-lanes", "responder, one worker lcore: TX queues (mu_sq lanes) that lcore posts to, dealing the packets to them in turn (packet i to lane i % n), each lane with its own buffer and rte_eth_tx_burst calls: one core doing the TX work of n. A power of 2 <= 8; --musq-group auto then is n. (One lcore with ONE TX queue that drives every lane of a group itself is --tx-lanes 1 --musq-group <lanes>.)", cxxopts::value<unsigned>()->default_value("1"))
        ("rx-queues", "responder, --doca-mode none: RX queues per worker lcore, polled in turn (one rte_eth_rx_burst per queue per loop pass); RSS spreads the traffic over all workers' queues. TX is unchanged: one TX queue per worker, or --tx-lanes. At most 8", cxxopts::value<unsigned>()->default_value("1"))
        ("masters", "responder: software distributor. These lcores receive, deal the packets to the worker lcores (--lcores, split evenly among the masters in lcore order) over rings, take them back in arrival order and send them on their own TX queue; the workers only process packets (--work, --swap). Master m owns RX queue(s) m*rx-queues.. and TX queue m. The software alternative to mu_sq (no mu_sq; not the EAL main lcore). See README, \"Software distributor\"", cxxopts::value<std::string>()->default_value(""))
        ("tx-masters", "--masters: one lcore per master (paired in lcore order) that takes over the collecting and sending half of that master, a two-stage pipeline: the master then only receives and deals, the TX master collects the workers' returns in arrival order and sends them on the master's TX queue. Not in --masters, --lcores or the main lcore", cxxopts::value<std::string>()->default_value(""))
        ("dist-order", "--masters: how a master restores the arrival order: rr (deal and collect round robin; the order is implicit, no sequence numbers) | seqn (sequence numbers kept by the master and a reorder buffer)", cxxopts::value<std::string>()->default_value("rr"))
        ("dist-deal", "--masters: which worker gets the next chunk: rr (round robin) | lb (the one with the fewest packets in flight; needs --dist-order seqn)", cxxopts::value<std::string>()->default_value("rr"))
        ("dist-chunk", "--masters: consecutive packets dealt to one worker before moving to the next (1 = per-packet round robin, like 1-packet mu_sq slots; 32 = whole bursts, far fewer ring operations per packet; the order is kept either way)", cxxopts::value<unsigned>()->default_value("32"))
        ("dist-self", "--masters: the master processes up to this many packets per deal cycle itself (one more slot in the round robin, after the workers) whenever a worker has --dist-self-backlog or more packets outstanding: the workers are the limit and the master has cycles to spare. 0 = off", cxxopts::value<unsigned>()->default_value("0"))
        ("dist-self-backlog", "--dist-self: tokens waiting in some worker's input ring from which the master takes its share", cxxopts::value<unsigned>()->default_value("128"))
        ("dist-self-idle", "--dist-self: the master takes a share only when at least this percent of its recent loop passes (windows of 1024) were idle, i.e. it has the cycles; 0 = always when a worker is behind", cxxopts::value<unsigned>()->default_value("5"))
        ("dist-ring", "--masters: entries of each master <-> worker ring (power of 2, >= 4 x rx-burst); a worker has at most ring - rx-burst packets in flight, beyond that the master stops receiving", cxxopts::value<unsigned>()->default_value("2048"))
        ("shared-txq", "responder: software shared TX queue, the second software alternative to mu_sq: every N worker lcores (consecutive in lcore order) share ONE TX queue, each still with its own RX queue(s) and doing the per-packet work itself. A core claims slots of a ring in front of the queue with one atomic add per burst, writes its packets there and marks them done in a shared bitmap (one bit per slot, one atomic OR per burst); the core that finds done slots at the ring's head sends them on the queue in slot order (a try-lock makes it the one sender), the way the shRing receive rings ring their doorbell. 0 = off. --musq-group must be 0 (auto); with --doca-mode none RSS spreads the flows over the cores, with esp_rr and --musq-groups G the NIC round-robins each group's flow over its N cores (G x N = --lcores). See README, \"Shared TX queue in software\"", cxxopts::value<unsigned>()->default_value("0"))
        ("shq-sync", "--shared-txq: bitmap (the ring and bitmap above) | lock (no ring: each core sends its own bursts on the shared queue under a spinlock, in lock order; the plain shared queue the bitmap is compared with)", cxxopts::value<std::string>()->default_value("bitmap"))
        ("shq-reserve", "--shared-txq bitmap: when a core claims its slots: rx (right after its RX burst, before the per-packet work: the ring order is the arrival order of the bursts and a slow core holds the stream, as a lagging mu_sq lane does) | tx (after the work: completion order, nothing waits for a slow core)", cxxopts::value<std::string>()->default_value("rx"))
        ("sw-sq", "responder: the mlx5 PMD's software-shared SQ (prom-dpdk devarg sw_sq_log_grp_size): every N worker lcores (their TX queues) post into ONE hardware SQ with no mu_sq in the NIC. In rte_eth_tx_burst a queue claims slots of the ring with one atomic add per burst, writes its WQEs there, stores the slots' mbufs in a shared free list and marks the slots done in a bitmap; whichever queue holds a try-lock rings the SQ doorbell for the done slots at the ring's head, in slot order, and services the one CQ (the TX analog of the shRing receive rings, inside the PMD). The queue layout is mu_sq's: --musq-groups G x N lcores, one RX and one TX queue each; with --doca-mode esp_rr the NIC round-robins each group's flow over its N queues. A power of 2 <= 128, 0 = off; --musq-group must stay auto. See README, \"Software-shared SQ in the PMD\"", cxxopts::value<unsigned>()->default_value("0"))
        ("plain-lcores", "responder, --doca-mode none, beside mu_sq or --sw-sq groups: the last N of --lcores stay outside the groups, each with one RX queue and one ordinary TX queue (an SQ of its own) after the groups' queues; the groups take the lcores before them. Needs the prom-dpdk PMD of the elastic copy (devarg sq_grp_txqs; MUSQ_BUILD=o3el). 0 = every lcore is a lane of a group", cxxopts::value<unsigned>()->default_value("0"))
        ("sw-sq-stride", "--sw-sq: fixed-stride placement (PMD devarg sw_sq_stride=1): queue i's k-th packet goes to slot k*N+i of the shared SQ, mu_sq's own placement, with no claim at all; under round-robin steering (--doca-mode esp_rr) the ring order is the arrival order, and a queue that lags holds the ring at its slot as a mu_sq lane does. Default: slots are claimed in burst order (one atomic add per burst; a round-robinned flow comes back reordered within a burst, as mu_sq's 32-packet slots do)", cxxopts::value<bool>(sw_sq_stride))
        ("shq-ring", "--shared-txq bitmap: slots of each shared ring (power of 2 >= 4 x N x rx-burst, at most 65536); a core whose claim does not fit waits for the head to move (its RX queue absorbs, then drops)", cxxopts::value<unsigned>()->default_value("4096"))
        ("db-wqes", "responder with mu_sq: WQEs (mu_sq slots) a lane posts per doorbell. The PMD then rings the doorbell every that many WQEs, wherever a burst ends, instead of once per send pass (mlx5 devarg mu_sq_db_wqes; at most half the slots a lane has in the ring). A lane that posts nothing for --tx-drain-us rings what is held back. 0 = the PMD's own rule", cxxopts::value<unsigned>()->default_value("0"))
        ("lane-epoch-us", "responder: record each lane's cumulative RX/TX packets, busy/idle CPU cycles and WQ position (wqe_ci/pi/free, slots) once per epoch of this many us on a common TSC grid, dumped as CSV at exit (0 = off; the WQ columns need the prom-dpdk mlx5 PMD, DOCA build)", cxxopts::value<uint64_t>()->default_value("0"))
        ("lane-epoch-out", "CSV file for --lane-epoch-us", cxxopts::value<std::string>()->default_value("lane_epoch.csv"))
        ("lane-epoch-max", "Max records per lane for --lane-epoch-us (80 B each)", cxxopts::value<uint32_t>()->default_value("120000"))
        ("dry-run", "Print the resolved config and EAL argv, then exit")
        ("h,help", "Show help");

    cxxopts::ParseResult r;
    try {
        r = opts.parse(argc, argv);
    } catch (const std::exception &e) {
        fprintf(stderr, "error: %s\n", e.what());
        return -1;
    }
    if (r.count("help")) {
        printf("%s\n", opts.help().c_str());
        return 1;
    }

    std::string err;
    cfg.pci = r["pci"].as<std::string>();
    cfg.devargs = r["devargs"].as<std::string>();
    musq_group = r["musq-group"].as<std::string>();
    if (musq_group == "auto") {
        cfg.musq_group = -1;
    } else {
        uint64_t v;
        if (!parse_u64(musq_group, v) || v > MUSQ_MAX_GROUP) {
            fprintf(stderr, "error: --musq-group must be auto, 0 or a power of 2 <= %u\n", MUSQ_MAX_GROUP);
            return -1;
        }
        cfg.musq_group = static_cast<int>(v);
    }
    cfg.musq_groups = r["musq-groups"].as<unsigned>();
    {
        /* <src-ip>[+n]:<dst-ip> */
        const std::string hp = r["hash-probe"].as<std::string>();
        if (!hp.empty()) {
            const size_t colon = hp.find(':');
            if (colon == std::string::npos || colon == 0 || colon + 1 >= hp.size()) {
                fprintf(stderr, "error: --hash-probe must be <src-ip>[+n]:<dst-ip>\n");
                return -1;
            }
            std::string src = hp.substr(0, colon);
            cfg.hash_probe_dst = hp.substr(colon + 1);
            cfg.hash_probe_n = 1;
            const size_t plus = src.find('+');
            if (plus != std::string::npos) {
                uint64_t n;
                if (!parse_u64(src.substr(plus + 1), n) || n == 0 || n > 1024) {
                    fprintf(stderr, "error: --hash-probe: +n must be in 1..1024\n");
                    return -1;
                }
                cfg.hash_probe_n = static_cast<unsigned>(n);
                src.resize(plus);
            }
            cfg.hash_probe_src = src;
        }
    }
    if (!r.count("lcores")) {
        fprintf(stderr, "error: --lcores is required\n%s\n", opts.help().c_str());
        return -1;
    }
    if (!parse_lcore_list(r["lcores"].as<std::string>(), cfg.lcores, err)) {
        fprintf(stderr, "error: --lcores: %s\n", err.c_str());
        return -1;
    }
    cfg.main_lcore = r["main-lcore"].as<unsigned>();
    if (!parse_enum<DocaMode>(r["doca-mode"].as<std::string>(),
            {{"none", DocaMode::None}, {"meta_rr", DocaMode::MetaRr}, {"esp_rr", DocaMode::EspRr},
             {"esp_rss", DocaMode::EspRss}}, cfg.doca_mode)) {
        fprintf(stderr, "error: --doca-mode must be none|meta_rr|esp_rr|esp_rss\n");
        return -1;
    }
    cfg.doca_group = r["doca-group"].as<uint16_t>();
    cfg.rx_burst = r["rx-burst"].as<uint16_t>();
    cfg.tx_burst = r["tx-burst"].as<uint16_t>();
    if (!parse_enum<TxMode>(r["tx-mode"].as<std::string>(),
            {{"immediate", TxMode::Immediate}, {"accumulate", TxMode::Accumulate}}, cfg.tx_mode)) {
        fprintf(stderr, "error: --tx-mode must be immediate|accumulate\n");
        return -1;
    }
    cfg.tx_drain_us = r["tx-drain-us"].as<uint64_t>();
    if (!parse_work_spec(r["work"].as<std::string>(), cfg.work, err)) {
        fprintf(stderr, "error: --work: %s\n", err.c_str());
        return -1;
    }
    if (!parse_enum<SwapMode>(r["swap"].as<std::string>(),
            {{"l2l3", SwapMode::L2L3}, {"l2", SwapMode::L2}, {"none", SwapMode::None}, {"l3", SwapMode::L3}}, cfg.swap)) {
        fprintf(stderr, "error: --swap must be l2l3|l2|none|l3\n");
        return -1;
    }
    if (!parse_enum<NfKind>(r["nf"].as<std::string>(),
            {{"none", NfKind::None}, {"nat", NfKind::Nat}, {"lb", NfKind::Lb}, {"l3fwd", NfKind::L3fwd},
             {"stats", NfKind::Stats}, {"billing", NfKind::Billing}}, cfg.nf)) {
        fprintf(stderr, "error: --nf must be none|nat|lb|l3fwd|stats|billing\n");
        return -1;
    }
    cfg.dst_pop = r["dst-pop"].as<uint32_t>();
    cfg.dst_seed = r["dst-seed"].as<uint64_t>();
    cfg.dst_zipf = r["dst-zipf"].as<double>();
    cfg.dst_seq = r["dst-seq"].as<uint32_t>();
    cfg.dst_inner = r["dst-inner"].as<bool>();
    cfg.nf_lb_services = r["nf-lb-services"].as<unsigned>();
    cfg.nf_lb_backends = r["nf-lb-backends"].as<unsigned>();
    cfg.nf_lb_pool = r["nf-lb-pool"].as<unsigned>();
    cfg.nf_lb_table = r["nf-lb-table"].as<unsigned>();
    cfg.nf_routes = r["nf-routes"].as<unsigned>();
    cfg.nf_long_routes = r["nf-long-routes"].as<unsigned>();
    cfg.nf_nexthops = r["nf-nexthops"].as<unsigned>();
    cfg.nf_nh_mac = r["nf-nh-mac"].as<std::string>();
    {
        const std::string fl = r["nf-fib-lookup"].as<std::string>();
        if (fl != "vector" && fl != "scalar") {
            fprintf(stderr, "error: --nf-fib-lookup must be vector|scalar\n");
            return -1;
        }
        cfg.nf_fib_vector = fl == "vector";
        const std::string sp = r["nf-spis"].as<std::string>();
        const size_t plus = sp.find('+');
        char *end = nullptr;
        const unsigned long base = strtoul(sp.substr(0, plus).c_str(), &end, 0);
        uint64_t cnt = 0;
        if (plus == std::string::npos || plus == 0 || end == nullptr || *end != '\0' || base > 0xffffffffUL ||
            !parse_u64(sp.substr(plus + 1), cnt) || cnt == 0 || cnt > 1024) {
            fprintf(stderr, "error: --nf-spis must be <base>+<n>, n 1..1024\n");
            return -1;
        }
        cfg.nf_spi_base = static_cast<uint32_t>(base);
        cfg.nf_spi_n = static_cast<unsigned>(cnt);
        const std::string gh = r["group-hash"].as<std::string>();
        if (gh != "src+dst" && gh != "src") {
            fprintf(stderr, "error: --group-hash must be src+dst|src\n");
            return -1;
        }
        cfg.group_hash_src = gh == "src";
        const std::string dc = r["esp-decap"].as<std::string>();
        if (dc != "none" && dc != "nic" && dc != "keep" && dc != "app") {
            fprintf(stderr, "error: --esp-decap must be none|nic|keep|app\n");
            return -1;
        }
        cfg.esp_decap = dc == "nic" || cfg.doca_mode == DocaMode::EspRss;
        cfg.esp_keep = dc == "keep" || dc == "app";
        cfg.esp_strip = dc == "app";
        cfg.test_drop_every = r["test-drop-every"].as<uint32_t>();
        cfg.test_drop_lane = r["test-drop-lane"].as<int>();
        cfg.nf_pop_file = r["nf-pop-file"].as<std::string>();
        const std::string nm = r["nf-miss"].as<std::string>();
        if (nm != "pass" && nm != "drop") {
            fprintf(stderr, "error: --nf-miss must be pass|drop\n");
            return -1;
        }
        cfg.nf_miss_drop = nm == "drop";
        cfg.nf_miss_rate = r["nf-miss-rate"].as<double>();
        cfg.tx_trace = r["tx-trace"].as<std::string>();
        const std::string ts = r["trace-sizes"].as<std::string>();
        if (ts != "fixed" && ts != "real") {
            fprintf(stderr, "error: --trace-sizes must be fixed|real\n");
            return -1;
        }
        cfg.trace_real_sizes = ts == "real";
        cfg.trace_gap_log = r["trace-gap-log"].as<uint32_t>();
        const std::string tp = r["trace-pace"].as<std::string>();
        if (tp != "proportional" && tp != "equal") {
            fprintf(stderr, "error: --trace-pace must be proportional|equal\n");
            return -1;
        }
        cfg.trace_pace_equal = tp == "equal";
        const std::string sh = r["skip-holes"].as<std::string>();
        if (sh != "on" && sh != "off") {
            fprintf(stderr, "error: --skip-holes must be on|off\n");
            return -1;
        }
        cfg.skip_holes = sh == "on";
        const std::string sr = r["sn-recovery"].as<std::string>();
        if (sr != "on" && sr != "off" && sr != "pmd") {
            fprintf(stderr, "error: --sn-recovery must be on|off|pmd\n");
            return -1;
        }
        cfg.sn_recovery = sr == "on";
        cfg.sn_pmd = sr == "pmd";
        cfg.sn_base = r["sn-base"].as<uint32_t>();
        cfg.elastic = r["elastic"].as<bool>();
        /* --elastic-start: one count for every group, or a list with one entry per group (off = the group is off) */
        cfg.elastic_start_spec = r["elastic-start"].as<std::string>();
        if (cfg.elastic_start_spec.find(',') == std::string::npos && cfg.elastic_start_spec != "off") {
            uint64_t c = 0;
            if (!parse_u64(cfg.elastic_start_spec, c) || c > 1024) {
                fprintf(stderr, "error: --elastic-start must be a core count, or a list of counts and 'off', one per group\n");
                return -1;
            }
            cfg.elastic_start = static_cast<unsigned>(c);
        } else {
            for (size_t pos = 0; pos <= cfg.elastic_start_spec.size();) {
                size_t end = cfg.elastic_start_spec.find(',', pos);
                if (end == std::string::npos)
                    end = cfg.elastic_start_spec.size();
                const std::string item = cfg.elastic_start_spec.substr(pos, end - pos);
                uint64_t c = 0;
                if (item != "off" && (!parse_u64(item, c) || c > 1024)) {
                    fprintf(stderr, "error: --elastic-start item '%s' must be a core count or 'off'\n", item.c_str());
                    return -1;
                }
                cfg.elastic_start_g.push_back(item == "off" ? -1 : static_cast<int>(c));
                pos = end + 1;
            }
        }
        cfg.reconf_spec = r["reconf"].as<std::string>();
        for (size_t pos = 0; pos < cfg.reconf_spec.size();) {
            /* <t>:<group>=<cores> | <t>:b<bucket>=<group> | <t>:ip<src>=<group> | <t>:align=<group> |
             * <t>:relearn=<group> */
            size_t end = cfg.reconf_spec.find(',', pos);
            if (end == std::string::npos)
                end = cfg.reconf_spec.size();
            const std::string item = cfg.reconf_spec.substr(pos, end - pos);
            const size_t colon = item.find(':'), eq = item.find('=');
            AppConfig::ReconfStep sp;
            uint64_t rhs = 0, lhs = 0;
            sp.t = -1;
            char *tail = nullptr;
            if (colon != std::string::npos && eq != std::string::npos && eq > colon) {
                const std::string ts = item.substr(0, colon);
                sp.t = strtod(ts.c_str(), &tail);
                if (ts.empty() || tail == nullptr || *tail != '\0')
                    sp.t = -1;
            }
            bool ok = sp.t >= 0 && sp.t <= 86400 && parse_u64(item.substr(eq + 1), rhs) && rhs <= 1024;
            const std::string what = ok ? item.substr(colon + 1, eq - colon - 1) : "";
            struct in_addr a;
            if (!ok) {
            } else if (what == "align" || what == "relearn") {
                sp.kind = AppConfig::ReconfStep::Kind::Align;
                sp.relearn = what == "relearn";
                sp.group = static_cast<unsigned>(rhs);
            } else if (what == "rss" || what == "ring") {
                sp.kind = what == "rss" ? AppConfig::ReconfStep::Kind::Rss : AppConfig::ReconfStep::Kind::Ring;
                sp.group = static_cast<unsigned>(rhs);
                cfg.el_rss = true;
            } else if (what.rfind("ip", 0) == 0 && inet_pton(AF_INET, what.c_str() + 2, &a) == 1) {
                sp.kind = AppConfig::ReconfStep::Kind::Move;
                sp.src = what.substr(2);
                sp.group = static_cast<unsigned>(rhs);
            } else if (what.size() > 1 && what[0] == 'b' && parse_u64(what.substr(1), lhs) && lhs < 1024) {
                sp.kind = AppConfig::ReconfStep::Kind::Move;
                sp.bucket = static_cast<int>(lhs);
                sp.group = static_cast<unsigned>(rhs);
            } else if (parse_u64(what, lhs) && lhs <= 1024) {
                sp.group = static_cast<unsigned>(lhs);
                sp.cores = static_cast<unsigned>(rhs);
            } else {
                ok = false;
            }
            if (!ok) {
                fprintf(stderr, "error: --reconf item '%s' must be <seconds>:<group>=<cores>, <seconds>:b<bucket>=<group>, "
                                "<seconds>:ip<source address>=<group>, <seconds>:align=<group>, "
                                "<seconds>:relearn=<group>, <seconds>:rss=<group> or <seconds>:ring=<group>\n",
                        item.c_str());
                return -1;
            }
            cfg.reconf.push_back(sp);
            pos = end + 1;
        }
        const std::string eg = r["el-gate"].as<std::string>();
        if (eg != "fast" && eg != "strict") {
            fprintf(stderr, "error: --el-gate must be fast|strict\n");
            return -1;
        }
        cfg.el_gate_strict = eg == "strict";
        cfg.el_rss = cfg.el_rss || r["el-rss"].as<bool>();
        cfg.el_policy = r["el-policy"].as<bool>();
        cfg.el_policy_ms = r["el-policy-ms"].as<uint32_t>();
        cfg.el_core_mpps = r["el-core-mpps"].as<double>();
        cfg.el_hold_us = r["el-hold-us"].as<uint32_t>();
        cfg.el_settle_us = r["el-settle-us"].as<uint32_t>();
        cfg.el_drain_pad = r["el-drain-pad"].as<uint32_t>();
        std::stable_sort(cfg.reconf.begin(), cfg.reconf.end(),
                         [](const AppConfig::ReconfStep &a, const AppConfig::ReconfStep &b) { return a.t < b.t; });
        cfg.sn_guard_ms = r["sn-guard-ms"].as<uint32_t>();
        cfg.sn_idle_pad_us = r["sn-idle-pad-us"].as<uint32_t>();
        const std::string ss = r["sn-source"].as<std::string>(), so = r["sn-meta-order"].as<std::string>();
        const std::string tm = r["test-meta"].as<std::string>();
        if ((ss != "header" && ss != "meta" && ss != "mark" && ss != "mac" && ss != "pmd") ||
            (so != "host" && so != "swap") ||
            (tm != "off" && tm != "copy" && tm != "register")) {
            fprintf(stderr, "error: --sn-source must be header|meta|mark|mac|pmd, --sn-meta-order host|swap, --test-meta "
                            "off|copy|register\n");
            return -1;
        }
        cfg.sn_meta = ss == "meta";
        cfg.sn_mark = ss == "mark";
        cfg.sn_mac = ss == "mac" || ss == "pmd";
        cfg.sn_mac_pmd = ss == "pmd";
        cfg.sn_mac_layout = r["sn-mac-layout"].as<unsigned>();
        cfg.sn_meta_swap = so == "swap";
        cfg.test_meta = tm == "copy" ? 1 : tm == "register" ? 2 : 0;
        cfg.buckets = r["buckets"].as<uint32_t>();
        const std::string bu = r["bucket-update"].as<std::string>();
        if (bu != "entry" && bu != "miss") {
            fprintf(stderr, "error: --bucket-update must be entry|miss\n");
            return -1;
        }
        cfg.bucket_by_miss = bu == "miss";
        const std::string tr = r["test-retarget"].as<std::string>();
        if (!tr.empty()) {
            const size_t colon = tr.rfind(':');
            uint64_t ms = 0;
            struct in_addr a;
            if (colon == std::string::npos || !parse_u64(tr.substr(colon + 1), ms) || ms < 1 || ms > 60000 ||
                inet_pton(AF_INET, tr.substr(0, colon).c_str(), &a) != 1) {
                fprintf(stderr, "error: --test-retarget must be <src-ip>:<ms>, ms 1..60000\n");
                return -1;
            }
            cfg.test_retarget_src = tr.substr(0, colon);
            cfg.test_retarget_ms = static_cast<uint32_t>(ms);
        }
        cfg.test_rx_loss_spec = r["test-rx-loss"].as<std::string>();
        cfg.test_rx_loss_lane = r["test-rx-loss-lane"].as<int>();
        if (!cfg.test_rx_loss_spec.empty()) {
            const std::string &ls = cfg.test_rx_loss_spec;
            const size_t colon = ls.find(':');
            const std::string kind = ls.substr(0, colon), arg = colon == std::string::npos ? "" : ls.substr(colon + 1);
            uint64_t a = 0, b = 0;
            bool ok = false;
            if (kind == "every") {
                ok = parse_u64(arg, a) && a >= 1 && a <= 0xffffffffULL;
                cfg.test_rx_loss = AppConfig::RxLoss::Every;
                cfg.test_rx_loss_k = static_cast<uint32_t>(a);
            } else if (kind == "burst") {
                const size_t slash = arg.find('/');
                ok = slash != std::string::npos && parse_u64(arg.substr(0, slash), a) && parse_u64(arg.substr(slash + 1), b) &&
                     a >= 1 && b > a && b <= 0xffffffffULL;
                cfg.test_rx_loss = AppConfig::RxLoss::Burst;
                cfg.test_rx_loss_l = static_cast<uint32_t>(a);
                cfg.test_rx_loss_k = static_cast<uint32_t>(b);
            } else if (kind == "rand") {
                char *end = nullptr;
                const double p = strtod(arg.c_str(), &end);
                ok = !arg.empty() && end != nullptr && *end == '\0' && p > 0.0 && p < 1.0;
                cfg.test_rx_loss = AppConfig::RxLoss::Rand;
                cfg.test_rx_loss_p = p;
            }
            if (!ok) {
                fprintf(stderr, "error: --test-rx-loss must be every:K (K >= 1), rand:P (0 < P < 1) or burst:L/K (1 <= L < K)\n");
                return -1;
            }
        }
        cfg.test_stall_us = r["test-stall-us"].as<uint32_t>();
        cfg.test_stall_every_ms = r["test-stall-every-ms"].as<uint32_t>();
        cfg.test_stall_lane = r["test-stall-lane"].as<int>();
        const std::string rh = r["rss-hash"].as<std::string>();
        if (rh != "ip-l4" && rh != "src") {
            fprintf(stderr, "error: --rss-hash must be ip-l4|src\n");
            return -1;
        }
        cfg.rss_src_only = rh == "src";
    }
    cfg.rx_sn_check = r["rx-sn-check"].as<bool>();
    cfg.reply_src = r["reply-src"].as<std::string>();
    {
        std::stringstream ss(r["steer-src"].as<std::string>());
        std::string ip;
        while (std::getline(ss, ip, ','))
            if (!ip.empty())
                cfg.steer_src.push_back(ip);
    }
    cfg.nf_bill_subs = r["nf-bill-subs"].as<unsigned>();
    cfg.nf_bill_plans = r["nf-bill-plans"].as<unsigned>();
    cfg.nf_selftest = r["nf-selftest"].as<uint64_t>();
    cfg.rxd = r["rxd"].as<uint16_t>();
    cfg.txd = r["txd"].as<uint16_t>();
    cfg.per_lcore_pool = !shared_pool;
    cfg.pool_size = r["pool-size"].as<unsigned>();
    cfg.promisc = !no_promisc;
    cfg.duration_s = r["duration"].as<double>();
    cfg.warmup_s = r["warmup"].as<double>();
    cfg.stats_interval_s = r["stats-interval"].as<double>();
    cfg.stats_csv = r["stats-csv"].as<std::string>();
    if (!parse_enum<XstatsMode>(r["xstats"].as<std::string>(),
            {{"filtered", XstatsMode::Filtered}, {"all", XstatsMode::All}, {"final", XstatsMode::Final}}, cfg.xstats)) {
        fprintf(stderr, "error: --xstats must be filtered|all|final\n");
        return -1;
    }
    if (!parse_enum<Role>(r["role"].as<std::string>(),
            {{"responder", Role::Responder}, {"requester", Role::Requester}}, cfg.role)) {
        fprintf(stderr, "error: --role must be responder|requester\n");
        return -1;
    }
    cfg.file_prefix = r["file-prefix"].as<std::string>();
    cfg.log_level = r["log-level"].as<int>();
    cfg.eal_args = r["eal-args"].as<std::string>();
    cfg.dry_run = r.count("dry-run") > 0;

    cfg.rps = r["rps"].as<uint64_t>();
    {
        const std::string oo = r["tx-on-off"].as<std::string>();
        if (!oo.empty()) {
            const size_t slash = oo.find('/');
            uint64_t on = 0, off = 0;
            if (slash == std::string::npos || !parse_u64(oo.substr(0, slash), on) ||
                !parse_u64(oo.substr(slash + 1), off) || on == 0 || off == 0 || on > UINT32_MAX || off > UINT32_MAX) {
                fprintf(stderr, "error: --tx-on-off must be <on_us>/<off_us>, both > 0\n");
                return -1;
            }
            cfg.tx_on_us = static_cast<uint32_t>(on);
            cfg.tx_off_us = static_cast<uint32_t>(off);
        }
    }
    if (!parse_work_spec(r["service-time"].as<std::string>(), cfg.service_time, err) ||
        cfg.service_time.kind == WorkKind::Header) {
        fprintf(stderr, "error: --service-time: %s\n", err.empty() ? "header is not a service-time spec" : err.c_str());
        return -1;
    }
    if (!parse_enum<TrafficKind>(r["traffic"].as<std::string>(),
            {{"udp", TrafficKind::Udp}, {"esp", TrafficKind::Esp}}, cfg.traffic)) {
        fprintf(stderr, "error: --traffic must be udp|esp\n");
        return -1;
    }
    cfg.frame_size = r["frame-size"].as<uint16_t>();
    cfg.dst_mac = r["dst-mac"].as<std::string>();
    cfg.src_mac = r["src-mac"].as<std::string>();
    cfg.src_ip = r["src-ip"].as<std::string>();
    cfg.dst_ip = r["dst-ip"].as<std::string>();
    if (!parse_port_range(r["sport"].as<std::string>(), cfg.sport_lo, cfg.sport_hi) ||
        !parse_port_range(r["dport"].as<std::string>(), cfg.dport_lo, cfg.dport_hi)) {
        fprintf(stderr, "error: --sport/--dport must be <port> or <lo>-<hi>\n");
        return -1;
    }
    cfg.tracker_size = r["tracker-size"].as<uint32_t>();
    cfg.pkts_per_wqe = r["pkts-per-wqe"].as<unsigned>();
    cfg.tx_lanes = r["tx-lanes"].as<unsigned>();
    cfg.rx_queues = r["rx-queues"].as<unsigned>();
    cfg.db_wqes = r["db-wqes"].as<unsigned>();
    masters = r["masters"].as<std::string>();
    if (!masters.empty() && !parse_lcore_list(masters, cfg.masters, err)) {
        fprintf(stderr, "error: --masters: %s\n", err.c_str());
        return -1;
    }
    tx_masters = r["tx-masters"].as<std::string>();
    if (!tx_masters.empty() && !parse_lcore_list(tx_masters, cfg.tx_masters, err)) {
        fprintf(stderr, "error: --tx-masters: %s\n", err.c_str());
        return -1;
    }
    if (!parse_enum<DistOrder>(r["dist-order"].as<std::string>(),
            {{"rr", DistOrder::Rr}, {"seqn", DistOrder::Seqn}}, cfg.dist_order)) {
        fprintf(stderr, "error: --dist-order must be rr|seqn\n");
        return -1;
    }
    if (!parse_enum<DistDeal>(r["dist-deal"].as<std::string>(),
            {{"rr", DistDeal::Rr}, {"lb", DistDeal::Lb}}, cfg.dist_deal)) {
        fprintf(stderr, "error: --dist-deal must be rr|lb\n");
        return -1;
    }
    cfg.dist_chunk = r["dist-chunk"].as<unsigned>();
    cfg.dist_ring = r["dist-ring"].as<unsigned>();
    cfg.dist_self = r["dist-self"].as<unsigned>();
    cfg.dist_self_backlog = r["dist-self-backlog"].as<unsigned>();
    cfg.dist_self_idle = r["dist-self-idle"].as<unsigned>();
    cfg.shared_txq = r["shared-txq"].as<unsigned>();
    if (!parse_enum<ShqSync>(r["shq-sync"].as<std::string>(),
            {{"bitmap", ShqSync::Bitmap}, {"lock", ShqSync::Lock}}, cfg.shq_sync)) {
        fprintf(stderr, "error: --shq-sync must be bitmap|lock\n");
        return -1;
    }
    if (!parse_enum<ShqReserve>(r["shq-reserve"].as<std::string>(),
            {{"rx", ShqReserve::Rx}, {"tx", ShqReserve::Tx}}, cfg.shq_reserve)) {
        fprintf(stderr, "error: --shq-reserve must be rx|tx\n");
        return -1;
    }
    cfg.shq_ring = r["shq-ring"].as<unsigned>();
    cfg.sw_sq = r["sw-sq"].as<unsigned>();
    cfg.sw_sq_stride = sw_sq_stride;
    cfg.plain_lcores = r["plain-lcores"].as<unsigned>();
    cfg.lane_epoch_us = r["lane-epoch-us"].as<uint64_t>();
    cfg.lane_epoch_out = r["lane-epoch-out"].as<std::string>();
    cfg.lane_epoch_max = r["lane-epoch-max"].as<uint32_t>();
    if (!parse_enum<RxSteer>(r["rx-steer"].as<std::string>(),
            {{"flow", RxSteer::Flow}, {"rss", RxSteer::Rss}, {"none", RxSteer::None}}, cfg.rx_steer)) {
        fprintf(stderr, "error: --rx-steer must be flow|rss|none\n");
        return -1;
    }
    esp_encap = r["esp-encap"].as<std::string>();
    if (esp_encap != "sw" && esp_encap != "hw") {
        fprintf(stderr, "error: --esp-encap must be sw|hw\n");
        return -1;
    }
    cfg.esp_hw = esp_encap == "hw";
    {
        const std::string sa = r["esp-sa"].as<std::string>();
        if (sa != "lcore" && sa != "port") {
            fprintf(stderr, "error: --esp-sa must be lcore|port\n");
            return -1;
        }
        cfg.esp_sa_per_lcore = sa == "lcore";
        const std::string spi = r["esp-spi"].as<std::string>();
        char *end = nullptr;
        const unsigned long v = strtoul(spi.c_str(), &end, 0);
        if (spi.empty() || end == nullptr || *end != '\0' || v > 0xffffffffUL) {
            fprintf(stderr, "error: --esp-spi must be a 32-bit number (decimal or 0x..)\n");
            return -1;
        }
        cfg.esp_spi = static_cast<uint32_t>(v);
        cfg.esp_sn_check = !no_esp_sn_check;
        std::stringstream ips(r["src-ips"].as<std::string>());
        std::string ip;
        while (std::getline(ips, ip, ','))
            if (!ip.empty())
                cfg.src_ips.push_back(ip);
        std::stringstream rates(r["rps-per-src"].as<std::string>());
        std::string rate;
        while (std::getline(rates, rate, ',')) {
            char *end = nullptr;
            const double v = strtod(rate.c_str(), &end);
            if (rate.empty() || end == nullptr || *end != '\0' || v < 0 || v > 1e10) {
                fprintf(stderr, "error: --rps-per-src: '%s' is not a rate\n", rate.c_str());
                return -1;
            }
            cfg.src_rps.push_back(static_cast<uint64_t>(v + 0.5));
        }
        std::stringstream steps(r["rps-steps"].as<std::string>());
        std::string step;
        while (std::getline(steps, step, '/')) {
            const size_t colon = step.find(':');
            char *end = nullptr;
            AppConfig::RpsStep sp;
            sp.t = colon == std::string::npos ? -1 : strtod(step.substr(0, colon).c_str(), &end);
            if (colon == std::string::npos || end == nullptr || *end != '\0' || sp.t < 0 || sp.t > 1e6) {
                fprintf(stderr, "error: --rps-steps: '%s' is not <t>:<rate>,<rate>,...\n", step.c_str());
                return -1;
            }
            std::stringstream rs(step.substr(colon + 1));
            std::string one;
            while (std::getline(rs, one, ',')) {
                end = nullptr;
                const double v = strtod(one.c_str(), &end);
                if (one.empty() || end == nullptr || *end != '\0' || v < 0 || v > 1e10) {
                    fprintf(stderr, "error: --rps-steps: '%s' is not a rate\n", one.c_str());
                    return -1;
                }
                sp.rps.push_back(static_cast<uint64_t>(v + 0.5));
            }
            cfg.rps_steps.push_back(sp);
        }
    }
    if (cfg.nf_selftest != 0 && cfg.file_prefix == "musq")
        cfg.file_prefix = "musq-nfst"; /* never the runtime directory of a real run */
    cfg.tx_file = r["tx-file"].as<std::string>();
    cfg.rx_record = r["rx-record"].as<std::string>();
    if (!parse_enum<TxFill>(r["tx-fill"].as<std::string>(),
            {{"prefill", TxFill::Prefill}, {"copy", TxFill::Copy}}, cfg.tx_fill)) {
        fprintf(stderr, "error: --tx-fill must be prefill|copy\n");
        return -1;
    }
    return 0;
}

bool validate_config(const AppConfig &cfg)
{
    bool ok = true;
    auto fail = [&](const std::string &m) { fprintf(stderr, "error: %s\n", m.c_str()); ok = false; };
    auto warn = [&](const std::string &m) { fprintf(stderr, "warning: %s\n", m.c_str()); };

    const unsigned nw = cfg.nb_workers();
    if (nw == 0)
        fail("at least one worker lcore is required");
    if (std::find(cfg.lcores.begin(), cfg.lcores.end(), cfg.main_lcore) != cfg.lcores.end())
        fail(fmt::format("--main-lcore {} must not be in --lcores", cfg.main_lcore));
    if (cfg.main_lcore >= RTE_MAX_LCORE)
        fail("--main-lcore out of range");

    if (cfg.doca_enabled()) {
        if (!is_pow2(nw))
            fail(fmt::format("DOCA mode needs a power-of-2 number of worker lcores (got {})", nw));
        if (!is_pow2(cfg.doca_group))
            fail(fmt::format("--doca-group {} must be a power of 2", cfg.doca_group));
#if !ENABLE_DOCA
        fail("built without DOCA support; use --doca-mode none");
#endif
    } else {
#if ENABLE_DOCA
        /* Merely loading the DOCA libraries next to the mlx5 PMD leaves the
         * RX queues without steering in plain mode (packets reach the vport,
         * never a queue -- verified 2026-09-25 against testpmd and a no-DOCA
         * build of this app). Plain RSS therefore needs the no-DOCA binary. */
        fail("--doca-mode none needs a build without the DOCA libraries: "
             "meson setup build-nodoca -Denable_doca=disabled -Dpkg_config_path=<...> && "
             "ninja -C build-nodoca (scripts/run.sh picks build-nodoca automatically)");
#endif
    }
    if (!is_pow2(cfg.tx_lanes) || cfg.tx_lanes > MAX_TX_LANES) {
        fail(fmt::format("--tx-lanes {} must be a power of 2 <= {}", cfg.tx_lanes, MAX_TX_LANES));
        return false;
    }
    if (cfg.tx_lanes > 1 && (nw != 1 || cfg.role != Role::Responder))
        fail("--tx-lanes > 1 needs the responder role and exactly one worker lcore");
    if (cfg.rx_queues == 0 || cfg.rx_queues > MAX_RX_QUEUES)
        fail(fmt::format("--rx-queues {} must be in 1..{}", cfg.rx_queues, MAX_RX_QUEUES));
    if (cfg.rx_queues > 1 && (cfg.role != Role::Responder || cfg.doca_enabled()))
        fail("--rx-queues > 1 needs the responder role and --doca-mode none "
             "(the DOCA pipelines and the requester's flow rules steer to one queue per worker)");
    if (cfg.dist()) {
        const unsigned nm = cfg.nb_masters(), wpm = cfg.workers_per_master();
        if (cfg.role != Role::Responder)
            fail("--masters is a responder option");
        if (std::find(cfg.masters.begin(), cfg.masters.end(), cfg.main_lcore) != cfg.masters.end())
            fail(fmt::format("--main-lcore {} must not be in --masters", cfg.main_lcore));
        for (unsigned m : cfg.masters)
            if (std::find(cfg.lcores.begin(), cfg.lcores.end(), m) != cfg.lcores.end())
                fail(fmt::format("lcore {} is in both --masters and --lcores", m));
        if (nw % nm != 0)
            fail(fmt::format("{} worker lcores do not split evenly among {} masters", nw, nm));
        if (wpm == 0 || wpm > MAX_DIST_WORKERS)
            fail(fmt::format("each master needs 1..{} workers (got {})", MAX_DIST_WORKERS, wpm));
        if (cfg.tx_lanes > 1)
            fail("--tx-lanes is not supported with --masters");
        if (cfg.musq_group > 0)
            fail("--masters is the software alternative to mu_sq: use --musq-group 0 (or auto)");
        if (cfg.doca_enabled() && (nm > 1 || cfg.rx_queues > 1))
            fail("a DOCA pipeline steers one flow round robin over all RX queues, which would reorder it before "
                 "the masters: --masters with a DOCA mode needs one master and --rx-queues 1 "
                 "(several masters: --doca-mode none, RSS keeps a flow on one queue)");
        if (cfg.dist_split()) {
            if (cfg.tx_masters.size() != nm)
                fail(fmt::format("--tx-masters needs one lcore per master ({} masters, {} TX masters)", nm,
                                 cfg.tx_masters.size()));
            for (unsigned t : cfg.tx_masters) {
                if (t == cfg.main_lcore)
                    fail(fmt::format("--main-lcore {} must not be in --tx-masters", t));
                if (std::find(cfg.masters.begin(), cfg.masters.end(), t) != cfg.masters.end())
                    fail(fmt::format("lcore {} is in both --masters and --tx-masters", t));
                if (std::find(cfg.lcores.begin(), cfg.lcores.end(), t) != cfg.lcores.end())
                    fail(fmt::format("lcore {} is in both --tx-masters and --lcores", t));
            }
        }
        if (cfg.dist_deal == DistDeal::Lb && cfg.dist_order != DistOrder::Seqn)
            fail("--dist-deal lb needs --dist-order seqn (round-robin collection cannot follow it)");
        if (cfg.dist_chunk == 0 || cfg.dist_chunk > MAX_BURST)
            fail(fmt::format("--dist-chunk {} must be in 1..{}", cfg.dist_chunk, MAX_BURST));
        if (cfg.dist_self > MAX_BURST)
            fail(fmt::format("--dist-self {} must be at most {}", cfg.dist_self, MAX_BURST));
        if (cfg.dist_self_backlog == 0 || cfg.dist_self_backlog + cfg.rx_burst >= cfg.dist_ring)
            fail(fmt::format("--dist-self-backlog {} must be in 1..{} (ring - rx-burst - 1)", cfg.dist_self_backlog,
                             cfg.dist_ring - cfg.rx_burst - 1));
        if (cfg.dist_self_idle > 100)
            fail(fmt::format("--dist-self-idle {} is a percentage", cfg.dist_self_idle));
        if (!is_pow2(cfg.dist_ring) || cfg.dist_ring < 4u * cfg.rx_burst || cfg.dist_ring > 65536)
            fail(fmt::format("--dist-ring {} must be a power of 2 in {}..65536 (4 x rx-burst)", cfg.dist_ring,
                             4u * cfg.rx_burst));
    } else if (!cfg.tx_masters.empty()) {
        fail("--tx-masters needs --masters");
    } else if (cfg.dist_order != DistOrder::Rr || cfg.dist_deal != DistDeal::Rr || cfg.dist_chunk != 32 ||
               cfg.dist_ring != 2048 || cfg.dist_self != 0) {
        warn("--dist-order/--dist-deal/--dist-chunk/--dist-ring have no effect without --masters");
    }
    if (cfg.shq()) {
        const unsigned n = cfg.shared_txq;
        if (cfg.role != Role::Responder)
            fail("--shared-txq is a responder option");
        if (cfg.dist())
            fail("--shared-txq and --masters are two software alternatives to mu_sq: use one of them");
        if (cfg.tx_lanes > 1)
            fail("--tx-lanes is not supported with --shared-txq");
        if (cfg.musq_group > 0)
            fail("--shared-txq is the software alternative to mu_sq: use --musq-group 0 (or auto)");
        if (n > MAX_SHQ_CORES)
            fail(fmt::format("--shared-txq {} must be at most {}", n, MAX_SHQ_CORES));
        else if (nw % n != 0)
            fail(fmt::format("{} worker lcores do not form groups of {} (--shared-txq)", nw, n));
        if (cfg.musq_groups > 1 && cfg.musq_groups * n != nw)
            fail(fmt::format("--musq-groups {} with --shared-txq {} needs {} worker lcores, one steering group per "
                             "shared queue (got {})", cfg.musq_groups, n, cfg.musq_groups * n, nw));
        if (cfg.shq_sync == ShqSync::Bitmap &&
            (!is_pow2(cfg.shq_ring) || cfg.shq_ring < 256 || cfg.shq_ring < 4u * n * cfg.rx_burst || cfg.shq_ring > 65536))
            fail(fmt::format("--shq-ring {} must be a power of 2 in {}..65536 (4 x N x rx-burst, at least 256)",
                             cfg.shq_ring, RTE_MAX(256u, 4u * n * cfg.rx_burst)));
    } else if (cfg.shared_txq == 1) {
        fail("--shared-txq 1 is one TX queue per lcore, the plain layout: use 0 (off) or 2 or more");
    }
    if (cfg.sw_sq != 0) {
        if (cfg.sw_sq == 1 || !is_pow2(cfg.sw_sq) || cfg.sw_sq > MUSQ_MAX_GROUP)
            fail(fmt::format("--sw-sq {} must be 0 (off) or a power of 2 in 2..{}", cfg.sw_sq, MUSQ_MAX_GROUP));
        if (cfg.role != Role::Responder)
            fail("--sw-sq is a responder option");
        if (cfg.musq_group >= 0)
            fail("--sw-sq is the software-shared SQ, not mu_sq: leave --musq-group auto");
        if (cfg.dist() || cfg.shq())
            fail("--sw-sq is one of the software alternatives to mu_sq: not with --masters or --shared-txq");
        if (cfg.tx_lanes > 1)
            fail("--tx-lanes is not supported with --sw-sq");
        if (cfg.db_wqes != 0)
            fail("--db-wqes is a mu_sq option (the software-shared SQ rings per done run)");
    } else if (cfg.sw_sq_stride) {
        fail("--sw-sq-stride needs --sw-sq");
    } else if (cfg.shq_sync != ShqSync::Bitmap || cfg.shq_reserve != ShqReserve::Rx || cfg.shq_ring != 4096) {
        warn("--shq-sync/--shq-reserve/--shq-ring have no effect without --shared-txq");
    }
    if (cfg.plain_lcores != 0) {
        /* Ordinary TX queues beside the groups: the queue counts below are the groups' alone. */
        if (cfg.role != Role::Responder || cfg.doca_enabled())
            fail("--plain-lcores is a responder option for --doca-mode none (the steering pipeline knows only the groups)");
        if (cfg.dist() || cfg.shq() || cfg.elastic || cfg.sn_any())
            fail("--plain-lcores: not with --masters, --shared-txq, --elastic or --sn-recovery");
        if (cfg.rx_queues > 1 || cfg.tx_lanes > 1)
            fail("--plain-lcores needs one RX and one TX queue per lcore (no --rx-queues/--tx-lanes)");
        if (cfg.plain_lcores >= nw) {
            fail(fmt::format("--plain-lcores {}: --lcores has {} lcores, the groups need the ones before the plain", cfg.plain_lcores, nw));
            return false;
        }
        if (cfg.musq_group_eff() < 2)
            fail("--plain-lcores is for a port with mu_sq or --sw-sq groups; without groups every TX queue is ordinary already");
    }
    const unsigned grp = cfg.musq_group_eff();
    const unsigned ntxq = cfg.nb_group_tx_queues();
    const unsigned ngrp = cfg.musq_groups;
    if (!is_pow2(ngrp) || ngrp > MUSQ_MAX_GROUPS) {
        fail(fmt::format("--musq-groups {} must be a power of 2 <= {}", ngrp, MUSQ_MAX_GROUPS));
        return false;
    }
    if (ngrp > 1) {
        /* Group g = queues g*N..g*N+N-1 on both sides: one RX and one TX queue
         * per lcore, so the queue a packet is steered to is the lane that
         * sends it back. */
        if (cfg.role != Role::Responder)
            fail("--musq-groups is a responder option");
        if (cfg.dist())
            fail("--musq-groups needs mu_sq lanes, not --masters");
        if (cfg.rx_queues > 1 || cfg.tx_lanes > 1)
            fail("--musq-groups > 1 needs one RX and one TX queue per lcore (no --rx-queues/--tx-lanes)");
        if ((nw - cfg.plain_lcores) % ngrp != 0 || !is_pow2((nw - cfg.plain_lcores) / ngrp))
            fail(fmt::format("--musq-groups {}: {} lcores do not form {} groups of a power-of-2 lanes", ngrp,
                             nw - cfg.plain_lcores, ngrp));
        if (!cfg.doca_enabled())
            warn("--musq-groups with plain RSS: a flow stays on one lane, nothing is round-robinned inside a group "
                 "(PMD smoke test only; the hash -> group -> round robin steering needs --doca-mode esp_rr)");
        else if (cfg.doca_mode == DocaMode::MetaRr)
            fail("--musq-groups > 1 needs --doca-mode esp_rr (meta_rr's NIC counter cannot serve several groups)");
        if (grp == 0 && !cfg.shq())
            warn(fmt::format("--musq-group 0 with --musq-groups {}: mu_sq off, the NIC still steers {} groups of {} "
                             "queues (steering-only test)", ngrp, ngrp, cfg.group_rx_queues()));
    }
    if (!cfg.hash_probe_src.empty()) {
        struct in_addr a;
        if (inet_pton(AF_INET, cfg.hash_probe_src.c_str(), &a) != 1 ||
            inet_pton(AF_INET, cfg.hash_probe_dst.c_str(), &a) != 1)
            fail("--hash-probe: bad IPv4 address");
        if (!cfg.doca_enabled() || cfg.role != Role::Responder)
            fail("--hash-probe needs the responder role and a DOCA mode (the hash is the steering pipeline's)");
    }
    if (grp != 0 && (!is_pow2(grp) || grp > MUSQ_MAX_GROUP))
        fail(fmt::format("--musq-group {} must be 0 or a power of 2 <= {}", grp, MUSQ_MAX_GROUP));
    if (grp != 0 && grp * ngrp != ntxq) {
        if (ntxq == 1 && ngrp == 1 && cfg.plain_lcores == 0)
            warn(fmt::format("--musq-group {} with one TX queue: that queue drives all {} lanes itself "
                             "(needs the prom-dpdk mlx5 PMD that supports it)", grp, grp));
        else
            /* The PMD derives the group count from the TX queues and the
             * group size: anything else aliases the first group's slots. */
            fail(fmt::format("--musq-group {} x --musq-groups {} = {} lanes, but {} TX queues; a group needs one "
                             "TX queue per lane", grp, ngrp, grp * ngrp, ntxq));
    }

    if (!is_pow2(cfg.tx_burst) || cfg.tx_burst > MAX_BURST)
        fail(fmt::format("--tx-burst {} must be a power of 2 <= {}", cfg.tx_burst, MAX_BURST));
    /* A responder in accumulate mode buffers and sends tx_burst packets at a
     * time whatever the RX burst size (e.g. 64-packet RX bursts into 32-packet
     * mu_sq slots); in immediate mode one RX burst is one TX call. */
    const bool big_rx_ok = cfg.role == Role::Responder && cfg.tx_mode == TxMode::Accumulate;
    if (cfg.rx_burst == 0 || cfg.rx_burst > (big_rx_ok ? MAX_BURST : cfg.tx_burst))
        fail(big_rx_ok ? fmt::format("--rx-burst {} must be in 1..{}", cfg.rx_burst, MAX_BURST)
                       : fmt::format("--rx-burst {} must be in 1..tx-burst ({})", cfg.rx_burst, cfg.tx_burst));
    if (grp != 0 && cfg.pkts_per_wqe == 32 && cfg.tx_burst > MUSQ_EMPW_PKTS)
        warn(fmt::format("--tx-burst {} exceeds the mu_sq slot size ({}); one tx_burst call will span slots",
                         cfg.tx_burst, MUSQ_EMPW_PKTS));
    if (cfg.pkts_per_wqe != 1 && cfg.pkts_per_wqe != 32)
        fail("--pkts-per-wqe must be 1 or 32");
    if (cfg.db_wqes != 0 && (grp == 0 || cfg.role != Role::Responder))
        fail("--db-wqes needs the responder role and a mu_sq group");
    if (cfg.db_wqes > 4096)
        fail("--db-wqes must be in 0..4096");
    if (cfg.lane_epoch_us != 0 && cfg.role != Role::Responder)
        fail("--lane-epoch-us is a responder option");
    if (cfg.lane_epoch_us != 0 && (cfg.lane_epoch_max == 0 || cfg.lane_epoch_out.empty()))
        fail("--lane-epoch-us needs --lane-epoch-max > 0 and an output file");
    if (cfg.tx_mode == TxMode::Accumulate && cfg.tx_drain_us == 0)
        fail("--tx-drain-us must be > 0 in accumulate mode");
    if (cfg.rxd < 64 || cfg.txd < 64)
        fail("--rxd/--txd must be >= 64");
    if (cfg.stats_interval_s <= 0)
        fail("--stats-interval must be > 0");
    if (cfg.work.kind == WorkKind::Header && cfg.doca_mode == DocaMode::EspRr)
        warn("--work header expects UDP requests, but esp_rr steers only IPv4/ESP traffic");
    if (cfg.role == Role::Requester) {
        if (cfg.doca_enabled() || cfg.musq_group_eff() != 0)
            fail("--role requester runs on the traffic-generator host: use --doca-mode none --musq-group 0");
        if (cfg.rps == 0)
            fail("--rps must be > 0");
        if (!is_pow2(cfg.tracker_size) || cfg.tracker_size < 1024)
            fail("--tracker-size must be a power of 2 >= 1024");
        const unsigned min_content = 14 + 20 + 8 + 18; /* eth + ipv4 + (udp | spi+sn) + request_header */
        if (cfg.frame_size < min_content + 4 || cfg.frame_size > 1518)
            fail(fmt::format("--frame-size {} must be in {}..1518 (on the wire incl. FCS)", cfg.frame_size, min_content + 4));
        if (!cfg.tx_file.empty() && cfg.frame_size < min_content + 4 + 8 + 1)
            fail(fmt::format("--tx-file needs --frame-size >= {} (room for the 8 B chunk index and data)", min_content + 4 + 9));
        if (!cfg.rx_record.empty() && cfg.tx_file.empty())
            fail("--rx-record needs --tx-file");
        if (!cfg.src_rps.empty() && cfg.src_rps.size() != cfg.src_ips.size())
            fail(fmt::format("--rps-per-src lists {} rates for {} --src-ips addresses", cfg.src_rps.size(), cfg.src_ips.size()));
        if (!cfg.rps_steps.empty() && cfg.src_ips.empty())
            fail("--rps-steps gives rates per --src-ips address: it needs --src-ips");
        for (size_t i = 0; i < cfg.rps_steps.size(); i++) {
            if (cfg.rps_steps[i].rps.size() != cfg.src_ips.size())
                fail(fmt::format("--rps-steps: step {} lists {} rates for {} --src-ips addresses", i + 1,
                                 cfg.rps_steps[i].rps.size(), cfg.src_ips.size()));
            if (i && cfg.rps_steps[i].t <= cfg.rps_steps[i - 1].t)
                fail("--rps-steps: the times must increase");
        }
        if (!cfg.rps_steps.empty() && (!cfg.tx_file.empty() || !cfg.tx_trace.empty()))
            fail("--rps-steps is not for --tx-file or --tx-trace");
        if (!cfg.src_ips.empty()) {
            const size_t k = cfg.src_ips.size();
            if (k > nw || nw % k != 0)
                fail(fmt::format("--src-ips lists {} addresses for {} lcores: the lcores must split evenly over them", k,
                                 nw));
            else if (k < nw && !cfg.esp_hw)
                /* Lcores on one address are one flow only when one counter
                 * numbers all their packets, the NIC's SA; with the software
                 * encapsulation every lcore writes its own sequence numbers. */
                fail(fmt::format("--src-ips: {} lcores per address needs --esp-encap hw (one SA and sequence-number "
                                 "counter per address); with the sw encap every lcore needs its own address", nw / k));
            if (cfg.rx_steer == RxSteer::None)
                fail("--src-ips sets the lcores' source IPs: not with --rx-steer none (one address for all lcores)");
            struct in_addr a;
            for (const std::string &ip : cfg.src_ips)
                if (inet_pton(AF_INET, ip.c_str(), &a) != 1)
                    fail(fmt::format("--src-ips: bad IPv4 address '{}'", ip));
        }
        if (cfg.esp_hw) {
            if (cfg.esp_sa_per_lcore && cfg.rx_steer == RxSteer::None && nw > 1)
                fail("--esp-sa lcore gives every lcore its own SA by its source IP: needs --rx-steer flow|rss or "
                     "--src-ips (or --esp-sa port)");
            /* IPv4 + ESP hdr + IV + (UDP + request header, padded) + trailer + ICV */
            const unsigned min_hw = 14 + 20 + 16 + 28 + 16 + 4;
            if (cfg.traffic != TrafficKind::Esp)
                fail("--esp-encap hw needs --traffic esp");
            if (cfg.frame_size < min_hw)
                fail(fmt::format("--esp-encap hw needs --frame-size >= {}", min_hw));
            if (!cfg.tx_file.empty())
                fail("--esp-encap hw cannot be combined with --tx-file (the NIC, not the file, sets the sequence number)");
#if !ENABLE_ESP_HW
            fail("--esp-encap hw needs a build with -Desp_hw=enabled (scripts/run.sh picks build-esphw)");
#endif
        }
    } else if (!cfg.tx_file.empty() || !cfg.rx_record.empty()) {
        fail("--tx-file/--rx-record are requester options");
    } else if (cfg.esp_hw) {
        fail("--esp-encap is a requester option");
    }
    if (cfg.role != Role::Requester && cfg.tx_on_us)
        fail("--tx-on-off is a requester option");

    /* Destination population and network functions. */
    if (cfg.dst_pop != 0) {
        if (!is_pow2(cfg.dst_pop) || cfg.dst_pop < 1024 || cfg.dst_pop > (1u << 24))
            fail("--dst-pop must be a power of 2 from 1024 to 16777216");
        if (cfg.dst_zipf < 0 || cfg.dst_zipf > 3)
            fail("--dst-zipf must be in [0, 3]");
        if (!is_pow2(cfg.dst_seq) || cfg.dst_seq < 1024 || cfg.dst_seq > (1u << 24))
            fail("--dst-seq must be a power of 2 from 1024 to 16777216");
        if (cfg.role == Role::Requester && !cfg.tx_file.empty())
            fail("--dst-pop cannot be combined with --tx-file");
        if (cfg.dst_inner && (cfg.role != Role::Requester || cfg.traffic != TrafficKind::Esp || cfg.esp_hw))
            fail("--dst-inner is for a requester with --traffic esp --esp-encap sw");
    }
    auto is_prime = [](unsigned v) {
        if (v < 2)
            return false;
        for (unsigned d = 2; static_cast<uint64_t>(d) * d <= v; d++)
            if (v % d == 0)
                return false;
        return true;
    };
    if (cfg.nf != NfKind::None) {
        if (cfg.role != Role::Responder)
            fail("--nf is a responder option");
        if (cfg.dst_pop == 0 && cfg.nf_pop_file.empty())
            fail("--nf needs --dst-pop (the destination population its tables are built for, the requester's) "
                 "or --nf-pop-file");
        if (cfg.nf == NfKind::L3fwd) {
            if (cfg.swap != SwapMode::L3)
                fail("--nf l3fwd writes the MACs itself: use --swap l3 (the addresses are still swapped)");
            struct rte_ether_addr mac;
            if (cfg.nf_selftest == 0 && rte_ether_unformat_addr(cfg.nf_nh_mac.c_str(), &mac) != 0)
                fail("--nf l3fwd needs --nf-nh-mac <the requester's port MAC>");
            if (cfg.nf_nexthops < 1 || cfg.nf_nexthops > (1u << 16))
                fail("--nf-nexthops must be 1..65536");
            if (cfg.nf_routes < 16 || cfg.nf_routes > (1u << 23))
                fail("--nf-routes must be 16..8388608");
            if (cfg.nf_long_routes > 32768)
                fail("--nf-long-routes must be <= 32768 (one tbl8 group each)");
        } else if (cfg.swap != SwapMode::L2L3) {
            fail(fmt::format("--nf {} rewrites or reads the destination, which the l2l3 swap turns into the response's "
                             "source (the requester matches responses on their destination): use --swap l2l3",
                             nf_kind_name(cfg.nf)));
        }
        if (cfg.nf == NfKind::Lb) {
            if (!is_pow2(cfg.nf_lb_services) || cfg.nf_lb_services > 4096)
                fail("--nf-lb-services must be a power of 2 <= 4096");
            if (cfg.nf_lb_backends < 1 || cfg.nf_lb_backends > cfg.nf_lb_pool || cfg.nf_lb_pool > 65535)
                fail("--nf-lb-backends must be 1..--nf-lb-pool, and --nf-lb-pool <= 65535");
            if (!is_prime(cfg.nf_lb_table) || cfg.nf_lb_table < cfg.nf_lb_backends)
                fail("--nf-lb-table must be a prime >= --nf-lb-backends");
            else if (cfg.nf_lb_table < 100 * cfg.nf_lb_backends)
                warn("--nf-lb-table below 100 x backends: Maglev's balance degrades");
        }
        if (cfg.nf == NfKind::Stats && static_cast<uint64_t>(cfg.dst_pop) * cfg.nf_spi_n > (1u << 24))
            fail("--nf stats: --dst-pop x SPIs must be <= 16777216");
        if (cfg.nf == NfKind::Billing) {
            if (cfg.nf_bill_subs < 1 || cfg.nf_bill_subs > (1u << 24))
                fail("--nf-bill-subs must be 1..16777216");
            if (cfg.nf_bill_plans < 1 || cfg.nf_bill_plans > 256)
                fail("--nf-bill-plans must be 1..256");
        }
    } else {
        if (cfg.swap == SwapMode::L3)
            fail("--swap l3 is for --nf l3fwd");
        if (cfg.nf_selftest != 0)
            fail("--nf-selftest needs --nf");
    }
    if (!cfg.steer_src.empty()) {
        if (cfg.doca_enabled() || cfg.role != Role::Responder)
            fail("--steer-src is for a responder with --doca-mode none");
        if (cfg.steer_src.size() > cfg.nb_rx_queues())
            fail("--steer-src names more sources than there are RX queues");
        for (const auto &ip : cfg.steer_src) {
            struct in_addr a;
            if (inet_pton(AF_INET, ip.c_str(), &a) != 1)
                fail("--steer-src: '" + ip + "' is not an IPv4 address");
        }
    }
    if (!cfg.reply_src.empty()) {
        struct in_addr a;
        if (cfg.role != Role::Responder || inet_pton(AF_INET, cfg.reply_src.c_str(), &a) != 1)
            fail("--reply-src is a responder option and takes an IPv4 address");
    }
    if (cfg.group_hash_src && (cfg.doca_mode != DocaMode::EspRr || cfg.musq_groups < 2))
        fail("--group-hash src needs --doca-mode esp_rr with --musq-groups > 1");
    if (cfg.esp_keep) {
        /* The NIC decrypts and the ESP layer stays: the lanes read the SPI and the SN as without decryption. */
        if (cfg.role != Role::Responder || cfg.doca_mode != DocaMode::EspRr)
            fail("--esp-decap keep|app is for a responder with --doca-mode esp_rr (esp_rss strips ESP in the NIC)");
        if (cfg.esp_strip && !cfg.elastic)
            fail("--esp-decap app: the strip is in the elastic loop only (--elastic)");
        if (cfg.esp_strip && cfg.rx_sn_check)
            fail("--rx-sn-check reads the ESP header, which --esp-decap app strips first");
        if (cfg.sn_meta || cfg.sn_mark || (cfg.sn_mac && cfg.esp_strip))
            fail("--esp-decap keep|app keeps the SN in the packet: leave --sn-source at header (keep also takes mac, "
                 "to check the address against the header)");
    }
    if (cfg.esp_decap) {
        /* The NIC decrypts with one SA (the requester's --esp-encap hw --esp-sa
         * port test SA) and the ESP header is gone before the app runs. */
        if (cfg.role != Role::Responder || (cfg.doca_mode != DocaMode::EspRr && cfg.doca_mode != DocaMode::EspRss))
            fail("--esp-decap nic is for a responder with --doca-mode esp_rr or esp_rss");
        if (cfg.rx_sn_check)
            fail("--rx-sn-check reads the ESP header, which --esp-decap nic has already removed");
    }
    if (!cfg.tx_trace.empty()) {
        /* One NIC SA numbers every lcore's packets in wire order, whatever their
         * addresses: the SN stream the DUT's one-group round robin needs. With
         * --esp-sa lcore --src-ips, each lcore sends from its address instead of
         * the trace's source, so each address's SA carries its lcores' flows
         * whole and its SN stream unbroken (one SA per DUT group, with the DUT's
         * --group-hash src). */
        if (cfg.role != Role::Requester || !cfg.esp_hw || (cfg.esp_sa_per_lcore && cfg.src_ips.empty()))
            fail("--tx-trace is for a requester with --traffic esp --esp-encap hw and --esp-sa port, or --esp-sa lcore "
                 "with --src-ips");
        if (!cfg.tx_file.empty() || cfg.dst_pop != 0)
            fail("--tx-trace replaces --tx-file / --dst-pop");
    }
    if ((cfg.nf_miss_drop || cfg.nf_miss_rate > 0) && cfg.nf != NfKind::Nat)
        fail("--nf-miss drop / --nf-miss-rate are for --nf nat");
    if (cfg.nf_miss_rate < 0 || cfg.nf_miss_rate > 1)
        fail("--nf-miss-rate must be in 0..1");
    if (cfg.app_drops_on()) {
        /* Drops are handled on the plain responder path only (process_burst ->
         * tx_send_holes), one TX queue per lcore. */
        if (cfg.role != Role::Responder || cfg.dist() || cfg.shq() || cfg.tx_lanes > 1)
            fail("--test-drop-every / --nf-miss drop are for a responder with one TX queue per lcore (no --masters / --shared-txq / "
                 "--tx-lanes)");
        if (cfg.skip_holes && cfg.musq_group_eff() > 1 && cfg.pkts_per_wqe != 1)
            fail("--skip-holes on needs --pkts-per-wqe 1 (an empty slot stands for one packet)");
    }
    if (cfg.sn_recovery) {
        /* One SN stream per group, round-robinned packet by packet onto the lanes, one RX and one TX queue per
         * lane, one packet per slot (snrec.hpp). */
        const unsigned n = cfg.musq_group_eff();
        if (cfg.role != Role::Responder || cfg.dist() || cfg.shq() || cfg.tx_lanes > 1 || cfg.rx_queues > 1)
            fail("--sn-recovery is for a responder with one RX and one TX queue per lcore (no --masters / --shared-txq / "
                 "--tx-lanes / --rx-queues)");
        if (n < 2 || (cfg.sw_sq_on() && !cfg.sw_sq_stride))
            fail("--sn-recovery needs lanes with fixed positions: a mu_sq group (--musq-group >= 2) or --sw-sq N "
                 "--sw-sq-stride");
        if (cfg.doca_mode != DocaMode::EspRr)
            fail("--sn-recovery reads the ESP SN: --doca-mode esp_rr");
        if (cfg.esp_decap && !cfg.sn_meta && !cfg.sn_mark && !cfg.sn_mac)
            fail("--sn-recovery behind --esp-decap nic needs --sn-source meta, mark or mac (the NIC has stripped the "
                 "ESP header)");
        if (cfg.doca_group != 1)
            fail("--sn-recovery needs --doca-group 1 (SN s on lane s mod N)");
        if (cfg.pkts_per_wqe != 1)
            fail("--sn-recovery needs --pkts-per-wqe 1 (an empty slot stands for one packet)");
        if (cfg.group_rx_queues() != n)
            fail("--sn-recovery needs one RX queue per lane (the steering group = the mu_sq group)");
        if (!cfg.skip_holes)
            fail("--sn-recovery skips every hole; --skip-holes off contradicts it");
        if (n >= 2 && cfg.sn_base % n != 0)
            fail("--sn-base must be a multiple of the lanes per group");
        if (cfg.sn_guard_ms > 60000)
            fail("--sn-guard-ms is at most 60000");
        if (cfg.sn_idle_pad_us != 0 && cfg.tx_drain_us == 0)
            fail("--sn-idle-pad-us runs on the drain tick: --tx-drain-us must not be 0");
    } else if (cfg.sn_pmd) {
        /* The same layout as --sn-recovery on; the placement is the PMD's (devarg mu_sq_sn). The mbuf must carry
         * the SN: the two readers that leave it there are in the elastic loop. */
        const unsigned n = cfg.musq_group_eff();
        if (cfg.role != Role::Responder || cfg.dist() || cfg.shq() || cfg.tx_lanes > 1 || cfg.rx_queues > 1)
            fail("--sn-recovery pmd is for a responder with one RX and one TX queue per lane (no --masters / "
                 "--shared-txq / --tx-lanes / --rx-queues)");
        if (n < 2 || (cfg.sw_sq_on() && !cfg.sw_sq_stride))
            fail("--sn-recovery pmd needs lanes with fixed positions: a mu_sq group (--musq-group >= 2) or --sw-sq N "
                 "--sw-sq-stride");
        if (cfg.doca_mode != DocaMode::EspRr || cfg.doca_group != 1)
            fail("--sn-recovery pmd needs --doca-mode esp_rr with --doca-group 1 (SN s on lane s mod N)");
        if (!(cfg.sn_mac_pmd && cfg.esp_decap) && (!cfg.elastic || !((cfg.esp_decap && cfg.sn_mac) || cfg.esp_strip)))
            fail("--sn-recovery pmd: the PMD takes the SN from the mbuf, where its own Rx burst puts it (--esp-decap "
                 "nic --sn-source pmd) or --elastic leaves it (--esp-decap nic --sn-source mac, or --esp-decap app)");
        if (cfg.pkts_per_wqe != 1)
            fail("--sn-recovery pmd needs --pkts-per-wqe 1 (an empty slot stands for one packet)");
        if (cfg.group_rx_queues() != n)
            fail("--sn-recovery pmd needs one RX queue per lane (the steering group = the mu_sq group)");
        if (cfg.sn_base % n != 0)
            fail("--sn-base must be a multiple of the lanes per group");
        if (cfg.sn_guard_ms != 0 || cfg.sn_idle_pad_us != 0)
            fail("--sn-recovery pmd has no overload guard and no idle pad yet (--sn-guard-ms, --sn-idle-pad-us are "
                 "for --sn-recovery on)");
        if (!cfg.reconf.empty() || cfg.el_rss || cfg.el_policy || cfg.el_gate_strict || cfg.buckets != 0)
            fail("--sn-recovery pmd: the group steps are not in the PMD yet (no --reconf, --el-rss, --el-policy, "
                 "--el-gate, --buckets); a static --elastic-start only");
    } else if (cfg.sn_base != 0) {
        fail("--sn-base is for --sn-recovery on|pmd");
    } else if (cfg.sn_guard_ms != 0 || cfg.sn_idle_pad_us != 0) {
        fail("--sn-guard-ms and --sn-idle-pad-us are for --sn-recovery on");
    }
    if (cfg.elastic) {
        /* The fixed layout's groups and lanes, one lcore provisioned per lane; the lanes are handed between a
         * group's lcores at run time (elastic.hpp). */
        const unsigned L = cfg.musq_group_eff();
        if (cfg.role != Role::Responder || cfg.dist() || cfg.shq() || cfg.tx_lanes > 1 || cfg.rx_queues > 1)
            fail("--elastic is for a responder with one RX and one TX queue provisioned per lcore (no --masters / "
                 "--shared-txq / --tx-lanes / --rx-queues)");
        if (cfg.doca_mode != DocaMode::EspRr || L < 2)
            fail("--elastic needs --doca-mode esp_rr and lanes: a mu_sq group (--musq-group >= 2) or --sw-sq N");
        if (cfg.pkts_per_wqe != 1)
            fail("--elastic needs --pkts-per-wqe 1");
        if (L >= 2 && cfg.group_rx_queues() != L)
            fail("--elastic needs one RX queue per lane (the steering group = the lanes' group)");
        if (L >= 2 && (cfg.elastic_start > L || (cfg.elastic_start != 0 && L % cfg.elastic_start != 0)))
            fail("--elastic-start must divide the lanes per group");
        if (!cfg.elastic_start_g.empty() && cfg.elastic_start_g.size() != cfg.musq_groups)
            fail("--elastic-start as a list needs one entry per group (--musq-groups)");
        bool any_on = cfg.elastic_start_g.empty();
        for (int c : cfg.elastic_start_g) {
            any_on = any_on || c >= 0;
            if (L >= 2 && c > 0 && (static_cast<unsigned>(c) > L || L % static_cast<unsigned>(c) != 0))
                fail("--elastic-start: every count must divide the lanes per group");
        }
        if (!any_on)
            fail("--elastic-start: at least one group must be on");
        if (cfg.lane_epoch_us != 0 || cfg.rx_sn_check)
            fail("--elastic does not go with --lane-epoch-us or --rx-sn-check (they are per lcore, not per lane)");
        for (const AppConfig::ReconfStep &sp : cfg.reconf) {
            if (sp.group >= cfg.musq_groups || L < 2)
                fail("--reconf: the group must exist");
            else if (sp.kind == AppConfig::ReconfStep::Kind::Cores && (sp.cores > L || (sp.cores != 0 && L % sp.cores != 0)))
                fail("--reconf: the cores must divide the lanes per group (0 = the group goes off)");
            else if (sp.kind == AppConfig::ReconfStep::Kind::Align && !cfg.sn_recovery)
                fail("--reconf align / relearn needs --sn-recovery on (the lanes place by SN afterwards)");
            else if (sp.kind == AppConfig::ReconfStep::Kind::Move &&
                     (cfg.buckets == 0 || (sp.bucket >= 0 && static_cast<unsigned>(sp.bucket) >= cfg.buckets)))
                fail("--reconf: a bucket move needs --buckets and a bucket below it");
        }
        if (cfg.el_rss) {
            /* RSS needs the wrapped packet's headers, so the NIC strips ESP; the rings then need the SN's carrier */
            if (!cfg.esp_decap || !cfg.sn_recovery || !(cfg.sn_mac || cfg.sn_meta))
                fail("--el-rss / --reconf rss= needs --esp-decap nic (the NIC's RSS hashes the wrapped packet) with "
                     "--sn-recovery on and --sn-source mac (or meta) for the rings");
            if (cfg.plain_lcores != 0)
                fail("--el-rss gives every lcore an ordinary queue of its own: not with --plain-lcores");
        }
        if (cfg.el_policy) {
            if (!cfg.sn_recovery)
                fail("--el-policy aligns the rings it works on: it needs --sn-recovery on");
            if (!cfg.reconf.empty())
                fail("--el-policy takes the steps itself: not with --reconf");
            if (cfg.el_policy_ms < 10 || cfg.el_policy_ms > 10000 || !(cfg.el_core_mpps > 0 && cfg.el_core_mpps <= 200))
                fail("--el-policy-ms must be 10..10000 and --el-core-mpps 0..200");
        }
        if (cfg.el_hold_us < 1 || cfg.el_hold_us > 1000000 || cfg.el_settle_us > 10000 || cfg.el_drain_pad > 4096)
            fail("--el-hold-us must be 1..1000000, --el-settle-us at most 10000, --el-drain-pad at most 4096");
        if (cfg.sn_recovery && (cfg.sn_meta || cfg.sn_mark))
            for (const AppConfig::ReconfStep &sp : cfg.reconf)
                if (sp.kind == AppConfig::ReconfStep::Kind::Move)
                    fail("--reconf: a bucket move with --sn-source meta or mark is not supported (the lanes cannot "
                         "tell the SAs of a shared ring apart without the ESP header)");
    } else if (cfg.elastic_start != 0 || !cfg.elastic_start_g.empty() || !cfg.reconf.empty() || cfg.el_gate_strict ||
               cfg.el_drain_pad != 128) {
        fail("--elastic-start, --reconf, --el-gate and --el-drain-pad are for --elastic");
    } else if (cfg.el_rss) {
        fail("--el-rss is for --elastic");
    } else if (cfg.el_policy) {
        fail("--el-policy is for --elastic");
    }
    if ((cfg.sn_meta || cfg.sn_mark || cfg.sn_meta_swap || cfg.test_meta) && !cfg.sn_recovery)
        fail("--sn-source meta|mark, --sn-meta-order and --test-meta are for --sn-recovery on");
    if (cfg.sn_mac_pmd && (!cfg.sn_pmd || !cfg.esp_decap || cfg.sn_mac_layout != 0))
        fail("--sn-source pmd is for --sn-recovery pmd behind --esp-decap nic, with the NIC's own layout "
             "(--sn-mac-layout 0)");
    if (cfg.sn_mac && (!cfg.sn_any() || (!cfg.elastic && !cfg.sn_mac_pmd) || cfg.doca_mode != DocaMode::EspRr ||
                       cfg.sn_mac_layout > 3))
        fail("--sn-source mac needs --sn-recovery on|pmd and --elastic with --doca-mode esp_rr (the lane's read of the "
             "address is in the elastic loop), and --sn-mac-layout 0..3");
    if (cfg.sn_meta_swap && !cfg.sn_meta && !cfg.sn_mark)
        fail("--sn-meta-order is for --sn-source meta or mark");
    if (cfg.test_meta && (cfg.sn_meta || cfg.sn_mark))
        fail("--test-meta is for --sn-source header");
    if (cfg.buckets != 0) {
        if (cfg.role != Role::Responder || cfg.doca_mode != DocaMode::EspRr || cfg.musq_groups < 2)
            fail("--buckets is for a responder with --doca-mode esp_rr and --musq-groups >= 2");
        if (!is_pow2(cfg.buckets) || cfg.buckets < cfg.musq_groups || cfg.buckets > 1024)
            fail("--buckets must be a power of 2 from --musq-groups to 1024");
    }
    if (cfg.test_retarget_ms != 0 && cfg.buckets == 0)
        fail("--test-retarget needs --buckets");
    if (cfg.bucket_by_miss && cfg.buckets == 0)
        fail("--bucket-update is for --buckets");
    if (cfg.test_rx_loss != AppConfig::RxLoss::Off || cfg.test_stall_us != 0) {
        if (cfg.role != Role::Responder || cfg.dist() || cfg.shq())
            fail("--test-rx-loss / --test-stall-us are for the plain responder (no --masters / --shared-txq)");
        if (cfg.test_stall_us != 0 && cfg.test_stall_every_ms == 0)
            fail("--test-stall-every-ms must be > 0");
        if (cfg.test_rx_loss_lane >= static_cast<int>(cfg.nb_workers()) ||
            cfg.test_stall_lane >= static_cast<int>(cfg.nb_workers()))
            fail("--test-rx-loss-lane / --test-stall-lane must be a worker index (0 .. workers - 1) or -1");
    }
    if (cfg.doca_mode == DocaMode::EspRss) {
        if (cfg.musq_groups > 1 || cfg.musq_group_eff() != 0 || cfg.sw_sq_on() || cfg.shq() || cfg.dist())
            fail("--doca-mode esp_rss is the RSS baseline: one queue per lcore, no mu_sq / --sw-sq / --shared-txq / "
                 "--masters / --musq-groups (use --musq-group 0)");
        if (!cfg.hash_probe_src.empty())
            fail("--hash-probe needs esp_rr's group hash, not esp_rss");
    }
    if (cfg.rss_src_only && cfg.doca_enabled())
        fail("--rss-hash src is for --doca-mode none");
    return ok;
}

std::string musq_devargs(const AppConfig &cfg)
{
    std::string s;
    const unsigned grp = cfg.musq_group_eff();
    if (cfg.sw_sq_on()) {
        /* The PMD's software-shared SQ: N queues on one SQ, mu_sq off. */
        s = fmt::format("sw_sq_log_grp_size={}", log2_pow2(cfg.sw_sq));
        if (cfg.sw_sq_stride)
            s += ",sw_sq_stride=1";
    } else if (grp != 0) {
        s = fmt::format("mu_sq_log_grp_size={}", log2_pow2(grp));
        if (cfg.db_wqes != 0)
            s += fmt::format(",mu_sq_db_wqes={}", cfg.db_wqes);
    } else if (cfg.pkts_per_wqe == 1 && cfg.devargs.find("txq_mpw_en") == std::string::npos) {
        s = "txq_mpw_en=0"; /* no multi-packet WQEs: one SEND WQE per packet (unless --devargs says otherwise) */
    }
    if (cfg.nb_plain_queues() != 0 && grp != 0) /* the groups take the first TX queues, the rest are ordinary SQs */
        s += fmt::format(",sq_grp_txqs={}", cfg.nb_group_tx_queues());
    if (cfg.sn_pmd) { /* the lanes place by the SN in the mbuf (a PMD built with -DMLX5_MU_SN=1) */
        s += ",mu_sq_sn=1";
        if (cfg.sn_base != 0)
            s += fmt::format(",mu_sq_sn_base={}", cfg.sn_base);
        if (cfg.sn_mac_pmd) /* and their Rx burst takes the SN from the destination MAC */
            s += ",mu_sq_sn_mac=1";
    }
    if (!cfg.devargs.empty()) {
        if (!s.empty())
            s += ",";
        s += cfg.devargs;
    }
    return s;
}

std::vector<std::string> build_eal_argv(const AppConfig &cfg, const char *prog)
{
    std::vector<std::string> v;
    v.emplace_back(prog);
    std::string l = fmt::format("{}", cfg.main_lcore);
    for (unsigned c : cfg.masters)
        l += fmt::format(",{}", c);
    for (unsigned c : cfg.tx_masters)
        l += fmt::format(",{}", c);
    for (unsigned c : cfg.lcores)
        l += fmt::format(",{}", c);
    v.emplace_back("-l");
    v.push_back(l);
    v.emplace_back("--main-lcore");
    v.push_back(fmt::format("{}", cfg.main_lcore));
    v.emplace_back("--file-prefix");
    v.push_back(cfg.file_prefix);
    v.emplace_back("--log-level");
    v.push_back(fmt::format("{}", cfg.log_level));
    if (cfg.nf != NfKind::None && cfg.nf_fib_vector && (cfg.nf == NfKind::L3fwd || cfg.nf == NfKind::Billing))
        v.emplace_back("--force-max-simd-bitwidth=512"); /* rte_fib's AVX-512 lookup */
    if (cfg.nf_selftest != 0) {
        /* The offline NF self-test: no NIC, no hugepages. */
        for (const char *a : {"--no-pci", "--no-huge", "-m", "4096"})
            v.emplace_back(a);
    } else if (cfg.doca_enabled() || cfg.esp_hw) {
        /* Same shape l3fwd's pre_parse_args() produces: a dummy BDF switches EAL
         * to allow-list mode so the real PF is not attached by EAL, and the
         * auxiliary bus stays scanned. The PF is probed through the DOCA DPDK
         * bridge after rte_eal_init (see doca_probe in bringup.cpp). */
        v.emplace_back("-a");
        v.emplace_back("0000:00:00.0");
        v.emplace_back("-a");
        v.emplace_back("auxiliary:");
    } else {
        const std::string d = musq_devargs(cfg);
        v.emplace_back("-a");
        v.push_back(d.empty() ? cfg.pci : cfg.pci + "," + d);
    }
    std::stringstream ss(cfg.eal_args);
    std::string tok;
    while (ss >> tok)
        v.push_back(tok);
    return v;
}

void print_resolved_config(const AppConfig &cfg, const std::vector<std::string> &eal_argv)
{
    std::string lc;
    for (unsigned c : cfg.lcores)
        lc += (lc.empty() ? "" : ",") + fmt::format("{}", c);
    printf("musq-testapp config:\n");
    printf("  pci=%s devargs='%s' musq_group=%u musq_groups=%u doca_mode=%s doca_group=%u%s\n",
           cfg.pci.c_str(), musq_devargs(cfg).c_str(), cfg.musq_group_eff(), cfg.musq_groups,
           doca_mode_name(cfg.doca_mode), cfg.doca_group,
           cfg.sw_sq_on() ? fmt::format(" sw_sq={} ({} placement; the PMD's software-shared SQ, mu_sq off)", cfg.sw_sq,
                                        cfg.sw_sq_stride ? "fixed-stride" : "claimed").c_str()
                          : "");
    if (cfg.plain_lcores != 0)
        printf("  plain_lcores=%u: the last %u lcores have RX/TX queues %u..%u, ordinary SQs beside the %u group(s)\n",
               cfg.plain_lcores, cfg.plain_lcores, cfg.nb_group_tx_queues(), cfg.nb_tx_queues() - 1, cfg.musq_groups);
    if (cfg.musq_groups > 1)
        printf("  groups: %u x %u queues (group g = RX/TX queues g*%u..); hash_probe=%s\n", cfg.musq_groups,
               cfg.group_rx_queues(), cfg.group_rx_queues(),
               cfg.hash_probe_src.empty() ? "off"
                   : fmt::format("{}+{}:{}", cfg.hash_probe_src, cfg.hash_probe_n, cfg.hash_probe_dst).c_str());
    printf("  main_lcore=%u workers=[%s] role=%s pkts_per_wqe=%u rx_queues=%u tx_lanes=%u db_wqes=%u\n", cfg.main_lcore,
           lc.c_str(), role_name(cfg.role), cfg.pkts_per_wqe, cfg.rx_queues, cfg.tx_lanes, cfg.db_wqes);
    if (cfg.dist()) {
        std::string ms;
        for (unsigned c : cfg.masters)
            ms += (ms.empty() ? "" : ",") + fmt::format("{}", c);
        std::string ts;
        for (unsigned c : cfg.tx_masters)
            ts += (ts.empty() ? "" : ",") + fmt::format("{}", c);
        printf("  masters=[%s] tx_masters=[%s] (%u workers each) dist_order=%s dist_deal=%s dist_chunk=%u dist_ring=%u "
               "dist_self=%u dist_self_backlog=%u dist_self_idle=%u%%\n",
               ms.c_str(), ts.c_str(), cfg.workers_per_master(), dist_order_name(cfg.dist_order),
               dist_deal_name(cfg.dist_deal), cfg.dist_chunk, cfg.dist_ring, cfg.dist_self, cfg.dist_self_backlog,
               cfg.dist_self_idle);
    }
    if (cfg.shq())
        printf("  shared_txq=%u (%u shared tx queue(s) of %u lcores) shq_sync=%s shq_reserve=%s shq_ring=%u\n",
               cfg.shared_txq, cfg.nb_shq(), cfg.shared_txq, shq_sync_name(cfg.shq_sync),
               shq_reserve_name(cfg.shq_reserve), cfg.shq_ring);
    printf("  rx_burst=%u tx_burst=%u tx_mode=%s tx_drain_us=%lu rxd=%u txd=%u pool=%s promisc=%d\n",
           cfg.rx_burst, cfg.tx_burst, tx_mode_name(cfg.tx_mode),
           static_cast<unsigned long>(cfg.tx_drain_us), cfg.rxd, cfg.txd,
           cfg.per_lcore_pool ? "per-lcore" : "shared", cfg.promisc ? 1 : 0);
    if (cfg.role == Role::Requester)
        printf("  rps/lcore=%lu (total %lu) traffic=%s frame=%uB service=%s dst_mac=%s %s%s->%s sport=%u-%u dport=%u-%u slots=%u rx_steer=%s tx_fill=%s\n",
               static_cast<unsigned long>(cfg.rps), static_cast<unsigned long>(cfg.rps * cfg.nb_workers()),
               cfg.traffic == TrafficKind::Udp ? "udp" : "esp", cfg.frame_size,
               work_spec_to_string(cfg.service_time).c_str(), cfg.dst_mac.c_str(), cfg.src_ip.c_str(),
               cfg.rx_steer == RxSteer::None ? "" : "+idx",
               cfg.dst_ip.c_str(), cfg.sport_lo, cfg.sport_hi, cfg.dport_lo, cfg.dport_hi, cfg.tracker_size,
               rx_steer_name(cfg.rx_steer), tx_fill_name(cfg.tx_fill));
    if (cfg.role == Role::Requester && !cfg.tx_file.empty())
        printf("  tx_file='%s' rx_record='%s'\n", cfg.tx_file.c_str(), cfg.rx_record.c_str());
    if (cfg.role == Role::Requester && cfg.tx_on_us)
        printf("  tx_on_off: on %u us / off %u us on one TSC grid (mean rate %.1f %% of the rps), late = RTT > %u us\n",
               cfg.tx_on_us, cfg.tx_off_us, 100.0 * cfg.tx_on_us / (cfg.tx_on_us + cfg.tx_off_us), cfg.tx_off_us);
    if (cfg.role == Role::Requester && !cfg.src_rps.empty()) {
        std::string rates;
        uint64_t total = 0;
        for (size_t i = 0; i < cfg.src_rps.size(); i++) {
            rates += fmt::format("{}{}={}", i ? " " : "", cfg.src_ips[i], cfg.src_rps[i]);
            total += cfg.src_rps[i];
        }
        printf("  rps per source address (overrides rps/lcore): %s (total %lu)\n", rates.c_str(),
               static_cast<unsigned long>(total));
    }
    if (cfg.role == Role::Requester && !cfg.rps_steps.empty()) {
        std::string steps;
        for (const AppConfig::RpsStep &sp : cfg.rps_steps) {
            uint64_t total = 0;
            std::string rates;
            for (size_t i = 0; i < sp.rps.size(); i++) {
                rates += fmt::format("{}{:g}", i ? "," : "", static_cast<double>(sp.rps[i]) / 1e6);
                total += sp.rps[i];
            }
            steps += fmt::format(" {:g}s:{} ({:g} M)", sp.t, rates, static_cast<double>(total) / 1e6);
        }
        printf("  rps steps (Mpps per source address, total):%s\n", steps.c_str());
    }
    if (cfg.role == Role::Requester && cfg.traffic == TrafficKind::Esp) {
        const std::string ips = cfg.src_ips.empty()
            ? std::string()
            : fmt::format(" src_ips={} ({} lcore(s) each)", cfg.src_ips.size(), cfg.nb_workers() / cfg.src_ips.size());
        printf("  esp_encap=%s esp_sa=%s esp_spi=0x%x%s sn_check=%s%s\n",
               cfg.esp_hw ? "hw (NIC IPsec packet offload)" : "sw", cfg.esp_sa_per_lcore ? "lcore" : "port",
               cfg.esp_spi, cfg.esp_sa_per_lcore ? "+idx" : "", cfg.esp_sn_check ? "on" : "off", ips.c_str());
    }
    if (cfg.role != Role::Requester)
        printf("  work=%s swap=%s nf=%s%s%s%s\n", work_spec_to_string(cfg.work).c_str(), swap_mode_name(cfg.swap),
               nf_kind_name(cfg.nf), cfg.group_hash_src ? " group_hash=src" : "", cfg.rss_src_only ? " rss_hash=src" : "",
               cfg.esp_decap ? " esp_decap=nic (the NIC decrypts and strips ESP after the SN steering)"
               : cfg.esp_strip ? " esp_decap=app (the NIC decrypts, the app strips ESP)"
               : cfg.esp_keep ? " esp_decap=keep (the NIC decrypts, the ESP layer stays)" : "");
    if (cfg.role != Role::Requester && (cfg.sn_any() || cfg.test_rx_loss != AppConfig::RxLoss::Off || cfg.test_stall_us))
        printf("  sn_recovery=%s%s test_rx_loss=%s%s test_stall=%s\n",
               cfg.sn_recovery ? "on" : cfg.sn_pmd ? "pmd" : "off",
               cfg.sn_any() ? fmt::format(" (SN s -> lane position (s - {}) >> log2({}){})", cfg.sn_base,
                                          cfg.musq_group_eff(), cfg.sn_pmd ? ", placed by the PMD's Tx burst" : "").c_str()
                            : "",
               cfg.test_rx_loss_spec.empty() ? "off" : cfg.test_rx_loss_spec.c_str(),
               cfg.test_rx_loss_lane >= 0 ? fmt::format(" (worker {})", cfg.test_rx_loss_lane).c_str() : "",
               cfg.test_stall_us ? fmt::format("{}us/{}ms{}", cfg.test_stall_us, cfg.test_stall_every_ms,
                                               cfg.test_stall_lane >= 0 ? fmt::format(" (worker {})", cfg.test_stall_lane) : "").c_str()
                                 : "off");
    if (cfg.elastic) {
        const unsigned L = cfg.musq_group_eff(), c0 = cfg.elastic_start ? cfg.elastic_start : L;
        if (cfg.elastic_start_g.empty())
            printf("  elastic=on: %u group(s) x %u lanes, %u core(s) a group at the start (%u lane(s) each)%s%s\n",
                   cfg.musq_groups, L, c0, c0 ? L / c0 : 0, cfg.reconf.empty() ? "" : ", reconf ",
                   cfg.reconf_spec.c_str());
        else
            printf("  elastic=on: %u group(s) x %u lanes, cores per group at the start %s%s%s\n", cfg.musq_groups, L,
                   cfg.elastic_start_spec.c_str(), cfg.reconf.empty() ? "" : ", reconf ", cfg.reconf_spec.c_str());
        bool gate = false;
        for (const AppConfig::ReconfStep &sp : cfg.reconf)
            gate = gate || sp.kind == AppConfig::ReconfStep::Kind::Move;
        gate = gate || cfg.el_rss;
        if (gate)
            printf("  el_gate=%s el_hold=%uus el_settle=%uus el_drain_pad=%u\n", cfg.el_gate_strict ? "strict" : "fast",
                   cfg.el_hold_us, cfg.el_settle_us, cfg.el_drain_pad);
        if (cfg.el_rss)
            printf("  el_rss=on: RX/TX queues %u..%u are the lcores' own (ordinary SQs), a gate per group in the NIC\n",
                   cfg.nb_group_tx_queues(), cfg.nb_tx_queues() - 1);
        if (cfg.el_policy)
            printf("  el_policy=on: every %u ms, plans with %.1f Mpps a core; flows shed to a free group %s, RSS %s\n",
                   cfg.el_policy_ms, cfg.el_core_mpps, cfg.buckets ? "on (--buckets)" : "off (no --buckets)",
                   cfg.el_rss ? "on (--el-rss)" : "off (no --el-rss)");
    }
    if (cfg.sn_meta)
        printf("  sn_source=meta (the NIC copies the whole ESP SN into the mbuf metadata; order %s)\n",
               cfg.sn_meta_swap ? "swap" : "host");
    if (cfg.sn_mark)
        printf("  sn_source=mark (the NIC copies 24 ESP SN bits into the flow mark, mbuf.hash.fdir.hi; order %s)\n",
               cfg.sn_meta_swap ? "swap" : "host");
    if (cfg.sn_mac_pmd)
        printf("  sn_source=pmd (the NIC copies the ESP SN and 16 SPI bits into the destination MAC address; the PMD's Rx "
               "burst moves them into the mbuf and restores the address)\n");
    else if (cfg.sn_mac)
        printf("  sn_source=mac (the NIC copies the ESP SN and 16 SPI bits into the destination MAC address; layout %u%s)\n",
               cfg.sn_mac_layout, cfg.esp_decap ? "" : ", checked against the ESP header");
    if (cfg.test_meta)
        printf("  test_meta=%s (the SN is still read from the header)\n", cfg.test_meta == 1 ? "copy" : "register");
    if (cfg.buckets != 0)
        printf("  buckets=%u (bucket i starts in group i mod %u%s; re-pointed by %s)%s\n", cfg.buckets, cfg.musq_groups,
               cfg.elastic_start_g.empty() ? "" : ", the buckets of a group that is off in the groups that are on",
               cfg.bucket_by_miss ? "its pipe's miss forward" : "an entry update",
               cfg.test_retarget_ms ? fmt::format(" test_retarget={} every {}ms", cfg.test_retarget_src,
                                                  cfg.test_retarget_ms).c_str() : "");
    if (cfg.sn_guard_ms != 0 || cfg.sn_idle_pad_us != 0)
        printf("  sn_guard=%s sn_idle_pad=%s\n",
               cfg.sn_guard_ms ? fmt::format("{}ms (then fill-count placement; skip retry every {}us)", cfg.sn_guard_ms,
                                             SN_SKIP_RETRY_US).c_str() : "off",
               cfg.sn_idle_pad_us ? fmt::format("{}us", cfg.sn_idle_pad_us).c_str() : "off");
    if (cfg.dst_pop != 0)
        printf("  dst_pop=%u seed=%lu%s\n", cfg.dst_pop, static_cast<unsigned long>(cfg.dst_seed),
               cfg.role == Role::Requester ? fmt::format(" zipf={:.2f} seq={}/lcore", cfg.dst_zipf, cfg.dst_seq).c_str() : "");
    if (cfg.nf == NfKind::Lb)
        printf("  nf lb: %u services x %u backends of %u, Maglev %u slots (%.1f MB)\n", cfg.nf_lb_services,
               cfg.nf_lb_backends, cfg.nf_lb_pool, cfg.nf_lb_table, 2.0 * cfg.nf_lb_services * cfg.nf_lb_table / 1e6);
    else if (cfg.nf == NfKind::L3fwd)
        printf("  nf l3fwd: %u routes + %u longer than /24, %u next hops -> %s, %s lookup (tbl24 64 MB + tbl8)\n",
               cfg.nf_routes, cfg.nf_long_routes, cfg.nf_nexthops, cfg.nf_nh_mac.c_str(),
               cfg.nf_fib_vector ? "AVX-512" : "scalar");
    else if (cfg.nf == NfKind::Stats)
        printf("  nf stats: %lu flows (SPIs 0x%x+%u), ~%.0f MB table + %.0f MB counters per lcore\n",
               static_cast<unsigned long>(cfg.dst_pop) * cfg.nf_spi_n, cfg.nf_spi_base, cfg.nf_spi_n,
               48.0 * cfg.dst_pop * cfg.nf_spi_n / 1e6, 16.0 * cfg.dst_pop * cfg.nf_spi_n / 1e6);
    else if (cfg.nf == NfKind::Billing)
        printf("  nf billing: %u subscriber prefixes, %u subscribers, %u plans (tbl24 64 MB + tbl8), %.1f MB counters per lcore\n",
               cfg.dst_pop, cfg.nf_bill_subs, cfg.nf_bill_plans, 32.0 * cfg.nf_bill_subs / 1e6);
    printf("  duration=%.1fs warmup=%.1fs stats_interval=%.2fs xstats=%s csv='%s'\n",
           cfg.duration_s, cfg.warmup_s, cfg.stats_interval_s, xstats_mode_name(cfg.xstats),
           cfg.stats_csv.c_str());
    printf("  eal argv:");
    for (const auto &a : eal_argv)
        printf(" %s", a.c_str());
    printf("\n");
    if (cfg.doca_enabled())
        printf("  doca probe: pci=%s devargs='%s' (DOCA_PIPELINES_MODE=%s)\n",
               cfg.pci.c_str(), musq_devargs(cfg).c_str(), doca_mode_name(cfg.doca_mode));
}
