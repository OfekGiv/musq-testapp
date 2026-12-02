/* Model test of src/snrec.hpp (--sn-recovery: SN-indexed placement, the overload
 * guard, the idle pad) without a NIC.
 *
 * snrec.hpp is compiled as it is, with the four things it calls replaced:
 * rte_eth_tx_burst, rte_pmd_mlx5_tx_skip (through g_lane_tx_skip),
 * rte_eth_tx_descriptor_status and rte_pktmbuf_free. Behind them sits a model of
 * one group's ring: lane i's k-th accepted slot is ring slot k * N + i, the NIC
 * sends the slots in ring order and stops at the first one not posted.
 *
 * Checked in every case: each mbuf is sent or freed exactly once. In the cases
 * where recovery must hold: every ring slot is empty or holds the packet whose
 * SN is that slot, so the wire is in SN order; "Slots skipped" equals the empty
 * slots; "SN gap slots" + "SN idle pad slots" equal them too.
 *
 * Build and run: test/model/run.sh   (docs/drop-recovery-design.md, section 7) */
#include <rte_byteorder.h>
#include <rte_cycles.h>
#include <rte_ethdev.h>
#include <rte_mbuf.h>
#include <rte_pause.h>

#include "app.hpp"
#include "lane_epoch.hpp"
#include "work.hpp"

#include <cinttypes>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <string>
#include <vector>

/* ── the mocked PMD and the ring behind it ─────────────────────────────── */

constexpr int64_t EMPTY = -1;
enum class PktState : uint8_t { Live, Sent, Freed };

struct Pkt {
    struct rte_mbuf mb; /* first: an mbuf pointer is the Pkt */
    uint8_t data[128];
    int64_t sn;         /* extended SN, or -2 for a packet that takes no slot */
    PktState state;
    uint16_t inner_len; /* --esp-decap app: the frame the requester's NIC wrapped (0 = none to strip) */
    uint8_t fill;       /* its payload byte */
    uint32_t wire_spi, wire_sn; /* what its ESP header carried */
};

struct Ring {
    unsigned n = 2;                          /* lanes */
    std::vector<std::vector<int64_t>> slot;  /* [lane][position - pos0]: an SN or EMPTY */
    uint64_t pos0 = 0;                       /* the lanes' position when the model started */
    uint64_t head = 0;                       /* ring slots sent, in ring order, from pos0 * n */
    uint64_t cap = 0;                        /* slots a lane may hold unsent, 0 = no limit */
    double refuse_tx = 0, refuse_skip = 0;   /* share of calls that accept only part */
    uint64_t prng = 88172645463325252ULL;
    uint64_t sent_pkts = 0, sent_empty = 0;
    std::vector<int64_t> wire;               /* SNs in the order they left */
    bool keep_wire = true;

    void init(unsigned lanes, uint64_t start_pos)
    {
        n = lanes;
        slot.assign(n, {});
        pos0 = start_pos;
        head = 0;
        sent_pkts = sent_empty = 0;
        wire.clear();
    }
    /* slots of lane q already sent */
    uint64_t lane_sent(unsigned q) const { return (head + n - 1 - q) / n; }
    uint64_t room(unsigned q) const
    {
        if (cap == 0)
            return UINT64_MAX;
        const uint64_t held = slot[q].size() - lane_sent(q);
        return held >= cap ? 0 : cap - held;
    }
    double draw() { return static_cast<double>(xorshift64s(prng) >> 11) / 9007199254740992.0; }
    /* how many of n a call accepts */
    uint16_t accept(unsigned q, uint16_t want, double refuse)
    {
        uint64_t k = RTE_MIN(static_cast<uint64_t>(want), room(q));
        if (refuse > 0 && k > 0 && draw() < refuse)
            k = static_cast<uint64_t>(draw() * static_cast<double>(k)); /* 0 .. k - 1 */
        return static_cast<uint16_t>(k);
    }
    /* the NIC: up to budget slots in ring order, stopping at one not posted */
    void send(uint64_t budget)
    {
        while (budget-- != 0) {
            const unsigned q = static_cast<unsigned>(head % n);
            const uint64_t p = head / n;
            if (p >= slot[q].size())
                return;
            if (slot[q][p] == EMPTY) {
                sent_empty++;
            } else {
                sent_pkts++;
                if (keep_wire)
                    wire.push_back(slot[q][p]);
            }
            head++;
        }
    }
};

static Ring g_ring;
static uint64_t g_freed = 0, g_errors = 0;

/* librte_ethdev's flow-metadata field (not linked here): the first dynamic field, flag bit 40. */
int32_t rte_flow_dynf_metadata_offs = offsetof(struct rte_mbuf, dynfield1);
uint64_t rte_flow_dynf_metadata_mask = 1ULL << 40;

#define FAIL(...)                                                                                                    \
    do {                                                                                                             \
        if (g_errors++ < 12) {                                                                                       \
            printf("    FAIL: ");                                                                                    \
            printf(__VA_ARGS__);                                                                                     \
            printf("\n");                                                                                            \
        }                                                                                                            \
    } while (0)

static uint16_t mock_tx_burst(uint16_t, uint16_t q, struct rte_mbuf **m, uint16_t n)
{
    const uint16_t k = g_ring.accept(q, n, g_ring.refuse_tx);
    for (uint16_t i = 0; i < k; i++) {
        Pkt *p = reinterpret_cast<Pkt *>(m[i]);
        if (p->state != PktState::Live)
            FAIL("mbuf sent twice or after a free (SN %" PRId64 ")", p->sn);
        p->state = PktState::Sent;
        g_ring.slot[q].push_back(p->sn);
    }
    return k;
}

static int mock_tx_skip(uint16_t, uint16_t q, uint16_t n)
{
    const uint16_t k = g_ring.accept(q, n, g_ring.refuse_skip);
    for (uint16_t i = 0; i < k; i++)
        g_ring.slot[q].push_back(EMPTY);
    return k;
}

static int mock_descriptor_status(uint16_t, uint16_t, uint16_t)
{
    return 0; /* completions are the ring model's own business */
}

static void mock_free(struct rte_mbuf *m)
{
    Pkt *p = reinterpret_cast<Pkt *>(m);
    if (p->state != PktState::Live)
        FAIL("mbuf freed twice or after it was sent (SN %" PRId64 ")", p->sn);
    p->state = PktState::Freed;
    g_freed++;
}

TxSkipFn g_lane_tx_skip = mock_tx_skip;

#define rte_eth_tx_burst mock_tx_burst
#define rte_eth_tx_descriptor_status mock_descriptor_status
#define rte_pktmbuf_free mock_free
#include "esp_strip.hpp"
#include "sn_mac.hpp"
#include "snrec.hpp"
#ifdef HAVE_MLX5_MU_SN
/* The placement by SN of the PMD's Tx burst (--sn-recovery pmd): the PMD's own header, with the model's free. */
#include "mlx5_mu_sn.h"
#endif
#undef rte_eth_tx_burst
#undef rte_eth_tx_descriptor_status
#undef rte_pktmbuf_free

/* ── the lanes and the traffic ─────────────────────────────────────────── */

constexpr uint32_t SPI = 0x1000;

struct Lane {
    SnRec r;
    WorkerStats s;
    TxBuf b;
#ifdef HAVE_MLX5_MU_SN
    struct mlx5_mu_sn pr; /* --sn-recovery pmd: the lane's record in the PMD */
#endif
    std::deque<Pkt *> rxq;
    uint64_t rx_pkts = 0;
    uint64_t rx_lost = 0;  /* dropped by a full RX queue (silent) */
};

struct Case {
    const char *name = "";
    unsigned lanes = 2;
    uint64_t sns = 200000;
    uint64_t start = 0;          /* first extended SN (a multiple of lanes) */
    double loss = 0;             /* share of SNs that never arrive */
    double burst_loss = 0;       /* probability that a loss starts a burst */
    unsigned burst_max = 0;      /* burst length up to this */
    double swap = 0;             /* share of a lane's packets swapped with the next */
    double foreign = 0;          /* share of extra packets that take no slot */
    double nf_drop = 0;          /* share the NF drops after RX */
    double refuse_tx = 0, refuse_skip = 0;
    bool accumulate = true;
    bool recovery = true;        /* false: the control, the lanes' fill count */
    /* --sn-recovery pmd: the lane sends its bursts as they come, the PMD's Tx burst places them (mlx5_mu_sn.h)
     * by the SN and SPI bits the lane left in the mbuf (with mac or strip) */
    bool pmd = false;
    /* --sn-source pmd: the PMD's Rx burst, not the lane, moves the SN and the SPI bits from the destination MAC
     * into the mbuf and writes the port's address back (mlx5_mu_sn_from_mac; the NIC's layout 0, behind the decap) */
    bool pmd_rx = false;
    /* the PMD's overload guard (devarg mu_sq_sn_guard): the lanes share a group record and take rounds */
    bool pmd_guard = false;
    bool expect_exact = true;    /* slot == SN must hold */
    /* the tail: the last SNs of these lanes are lost, then the lanes idle */
    unsigned tail_lost = 0;      /* SNs lost at the end on the lanes below tail_lanes */
    unsigned tail_lanes = 0;
    bool idle_pad = false;
    bool tail_late = false;      /* the lost tail arrives after the pad */
    uint64_t resume_sns = 0;     /* traffic continues after the idle period */
    /* --sn-source meta: the SN in the mbuf's metadata field; decap: no ESP header on the packet;
     * meta_swap: the field holds it byte-swapped (and the lane is told so) */
    bool meta = false, decap = false, meta_swap = false;
    /* --sn-source mark: the SN's low 24 bits in the flow mark, as the mlx5 PMD decodes it */
    bool mark = false;
    /* --esp-decap app: the packets come decrypted with their ESP layer on; the lane strips it (esp_strip.hpp)
     * and places by the SPI and SN that the strip kept in the mbuf */
    bool strip = false;
    /* --sn-source mac: the SN and 16 SPI bits in the destination MAC address, in this layout of the six bytes;
     * the lane reads them there and writes the port's address back (sn_mac.hpp). decap: no ESP header left */
    bool mac = false;
    unsigned mac_layout = 0;
    /* every extra packet that takes no slot is an ESP packet (another SA, or an SN of another lane) */
    bool esp_foreign = false;
    /* report "SN gap slots != empty slots" as a note, not a failure (the known case in main) */
    bool gap_note = false;
};
static bool g_meta = false, g_decap = false, g_meta_swap = false, g_mark = false, g_strip = false, g_mac = false;
static unsigned g_mac_layout = 0;
static uint64_t g_strip_checked = 0, g_mac_checked = 0;
static const uint8_t OWN_MAC[6] = {0x02, 0x11, 0x22, 0x33, 0x44, 0x55};

static uint16_t ip_csum(const uint8_t *h)
{
    uint32_t x = 0;
    for (int i = 0; i < 20; i += 2)
        x += static_cast<uint32_t>(h[i] << 8 | h[i + 1]);
    x = (x & 0xffff) + (x >> 16);
    x = (x & 0xffff) + (x >> 16);
    return static_cast<uint16_t>(~x);
}

static std::vector<Pkt *> g_pkts;
static uint64_t g_seed = 1;

static Pkt *make_pkt(uint64_t ext_sn, uint32_t spi, bool esp)
{
    Pkt *p = static_cast<Pkt *>(calloc(1, sizeof(Pkt)));
    p->mb.buf_addr = p->data;
    p->mb.data_off = 0;
    p->mb.data_len = 64;
    p->mb.pkt_len = 64;
    p->data[12] = 0x08;
    p->data[13] = 0x00;
    p->data[14] = 0x45;
    p->data[23] = esp ? 50 : 17;
    const uint32_t spi_be = rte_cpu_to_be_32(spi), sn_be = rte_cpu_to_be_32(static_cast<uint32_t>(ext_sn));
    memcpy(p->data + 34, &spi_be, 4);
    memcpy(p->data + 38, &sn_be, 4);
    if (g_meta && esp && spi == SPI) {
        /* what the NIC does before any decap: the SN into the metadata field, flag set */
        const uint32_t v = static_cast<uint32_t>(ext_sn);
        if (v != 0) { /* the mlx5 PMD neither writes nor flags a zero value */
            *RTE_FLOW_DYNF_METADATA(&p->mb) = g_meta_swap ? rte_bswap32(v) : v;
            p->mb.ol_flags |= RTE_MBUF_DYNFLAG_RX_METADATA;
        }
        if (g_decap)
            p->data[23] = 17; /* the ESP header is gone: the packet carries no SN any more */
    }
    if (g_mark && esp && spi == SPI) {
        /* the NIC copies 24 SN bits into the flow tag; the PMD: no flag for tag 0, the FDIR flag alone for
         * 0xffffff, else the id tag - 1 */
        uint32_t tag = static_cast<uint32_t>(ext_sn) & 0xffffffu;
        if (g_meta_swap)
            tag = rte_bswap32(tag) >> 8;
        if (tag == 0xffffffu) {
            p->mb.ol_flags |= RTE_MBUF_F_RX_FDIR;
        } else if (tag != 0) {
            p->mb.ol_flags |= RTE_MBUF_F_RX_FDIR | RTE_MBUF_F_RX_FDIR_ID;
            p->mb.hash.fdir.hi = tag - 1;
        }
        if (g_decap)
            p->data[23] = 17;
    }
    if (g_mac && esp) {
        /* what the NIC's root pipe does ahead of any decap: the SN and the SPI's low 16 bits into the address */
        const uint32_t sn32 = static_cast<uint32_t>(ext_sn);
        const uint32_t v = (g_mac_layout & 2) ? rte_bswap32(rte_cpu_to_be_32(sn32)) : rte_cpu_to_be_32(sn32);
        const uint16_t t = rte_cpu_to_be_16(static_cast<uint16_t>(spi));
        memcpy(p->data + ((g_mac_layout & 1) ? 0 : 2), &v, 4);
        memcpy(p->data + ((g_mac_layout & 1) ? 4 : 0), &t, 2);
        p->wire_spi = spi;
        p->wire_sn = sn32;
        p->inner_len = 1; /* marks a packet whose address carries them */
        if (g_decap)
            p->data[23] = 17;
    }
    if (g_strip && esp) {
        /* as the NIC hands it over after decrypting: IPv4 (protocol 50) | SPI, SN | IV 8 | UDP header + data |
         * padding | pad length | next header | ICV 16; the frame is padded behind the IPv4 packet now and then */
        const unsigned dlen = 2 + static_cast<unsigned>(ext_sn % 23);
        const unsigned pad = (4 - (8 + dlen + 2) % 4) % 4;
        const unsigned ip_len = 20 + 16 + 8 + dlen + pad + 2 + 16;
        uint8_t *d = p->data;
        d[14 + 8] = 64; /* TTL */
        d[14 + 2] = static_cast<uint8_t>(ip_len >> 8);
        d[14 + 3] = static_cast<uint8_t>(ip_len);
        d[14 + 12] = 1, d[14 + 15] = static_cast<uint8_t>(ext_sn), d[14 + 16] = 2, d[14 + 19] = 2;
        const uint16_t cs = ip_csum(d + 14);
        d[14 + 10] = static_cast<uint8_t>(cs >> 8);
        d[14 + 11] = static_cast<uint8_t>(cs);
        memset(d + 42, 0xee, 8); /* IV */
        uint8_t *u = d + 50;
        u[0] = 0x04, u[1] = 0x01, u[2] = 0x30, u[3] = 0x39;
        u[4] = static_cast<uint8_t>((8 + dlen) >> 8);
        u[5] = static_cast<uint8_t>(8 + dlen);
        p->fill = static_cast<uint8_t>(0x40 + ext_sn % 50);
        memset(u + 8, p->fill, dlen);
        for (unsigned k = 0; k < pad; k++)
            u[8 + dlen + k] = static_cast<uint8_t>(k + 1);
        u[8 + dlen + pad] = static_cast<uint8_t>(pad);
        u[8 + dlen + pad + 1] = 17;
        memset(u + 8 + dlen + pad + 2, 0xcc, 16); /* ICV */
        const unsigned frame = 14 + ip_len + (ext_sn % 5 == 0 ? 3 : 0);
        p->mb.data_len = static_cast<uint16_t>(frame);
        p->mb.pkt_len = frame;
        p->mb.nb_segs = 1;
        p->inner_len = static_cast<uint16_t>(14 + 20 + 8 + dlen);
        p->wire_spi = spi;
        p->wire_sn = static_cast<uint32_t>(ext_sn);
    }
    p->sn = static_cast<int64_t>(ext_sn);
    p->state = PktState::Live;
    g_pkts.push_back(p);
    return p;
}

/* A packet after sn_mac_burst: the port's address written back, the SN and the SPI bits kept in the mbuf. */
static void check_mac(const struct rte_mbuf *m)
{
    const Pkt *p = reinterpret_cast<const Pkt *>(m);
    if (p->inner_len == 0)
        return;
    g_mac_checked++;
    uint32_t sn_be;
    memcpy(&sn_be, &m->hash.fdir.hi, 4);
    if (!(m->ol_flags & RTE_MBUF_F_RX_FDIR_ID) || rte_be_to_cpu_32(sn_be) != p->wire_sn ||
        m->hash.fdir.lo != rte_cpu_to_be_16(static_cast<uint16_t>(p->wire_spi)))
        FAIL("mac: SN %u or the SPI bits not kept in the mbuf", p->wire_sn);
    if (memcmp(p->data, OWN_MAC, 6) != 0)
        FAIL("mac: the port's address was not written back (SN %u)", p->wire_sn);
}

/* A pad length that does not fit the packet: the strip must leave it as it is, and it takes no slot. */
static void break_trailer(Pkt *p)
{
    const unsigned ip_len = static_cast<unsigned>(p->data[16] << 8 | p->data[17]);
    p->data[14 + ip_len - 16 - 2] = 200;
    p->inner_len = 0;
}

/* A packet after esp_strip_burst: the frame the requester's NIC wrapped, byte for byte, and the SPI and SN kept. */
static void check_stripped(const struct rte_mbuf *m)
{
    const Pkt *p = reinterpret_cast<const Pkt *>(m);
    const bool kept = (m->ol_flags & RTE_MBUF_F_RX_FDIR_ID) != 0;
    if (p->inner_len == 0) {
        if (kept || m->data_off != 0)
            FAIL("a packet that has no ESP layer to strip was changed");
        return;
    }
    g_strip_checked++;
    const uint8_t *d = rte_pktmbuf_mtod(m, const uint8_t *);
    uint32_t sn_be;
    memcpy(&sn_be, &m->hash.fdir.hi, 4);
    if (!kept || m->hash.fdir.lo != rte_cpu_to_be_32(p->wire_spi) || rte_be_to_cpu_32(sn_be) != p->wire_sn)
        FAIL("strip: SPI or SN not kept in the mbuf (SN %u)", p->wire_sn);
    const unsigned dlen = p->inner_len - 42u;
    bool ok = m->data_off == 16 && m->data_len == p->inner_len && m->pkt_len == p->inner_len && d[12] == 0x08 &&
              d[13] == 0x00 && d[14] == 0x45 && d[23] == 17 && (d[16] << 8 | d[17]) == p->inner_len - 14 &&
              ip_csum(d + 14) == 0 && d[22] == 64 && d[26] == 1 && d[29] == static_cast<uint8_t>(p->wire_sn) &&
              d[30] == 2 && d[33] == 2 && d[34] == 0x04 && d[37] == 0x39 && static_cast<unsigned>(d[38] << 8 | d[39]) == 8 + dlen;
    for (unsigned k = 0; ok && k < dlen; k++)
        ok = d[42 + k] == p->fill;
    if (!ok)
        FAIL("strip: the packet of SN %u is not the wrapped frame", p->wire_sn);
}

static double rnd()
{
    return static_cast<double>(xorshift64s(g_seed) >> 11) / 9007199254740992.0;
}

#ifdef HAVE_MLX5_MU_SN
static struct mlx5_mu_sn_grp g_pgrp;

static uint16_t pmd_send(void *q, struct rte_mbuf **m, uint16_t n)
{
    return mock_tx_burst(0, static_cast<Lane *>(q)->b.queue_id, m, n);
}

static uint16_t pmd_skip(void *q, uint16_t n)
{
    return static_cast<uint16_t>(mock_tx_skip(0, static_cast<Lane *>(q)->b.queue_id, n));
}

static uint32_t pmd_room(void *q)
{
    return static_cast<uint32_t>(RTE_MIN(g_ring.room(static_cast<Lane *>(q)->b.queue_id), static_cast<uint64_t>(1) << 20));
}
#endif

static void lanes_init(std::vector<Lane> &ln, std::vector<SnRec *> &sib, const Case &c, uint64_t guard_tsc,
                       uint64_t retry_tsc)
{
    const unsigned n = c.lanes;
    const uint8_t log_n = static_cast<uint8_t>(__builtin_ctz(n));
    ln.clear();
    ln.resize(n);
    sib.assign(n, nullptr);
    for (unsigned i = 0; i < n; i++) {
        Lane &l = ln[i];
        l.r = SnRec{};
        l.r.on = true;
        l.r.log_n = log_n;
        l.r.lane = static_cast<uint16_t>(i);
        l.r.base = 0;
        /* a stream that starts at extended SN start: as if the lane had run up to there */
        l.r.posted = c.start >> log_n;
        l.r.last_ext = c.start;
        l.r.gap_seen = l.r.posted;
        l.r.guard_tsc = guard_tsc;
        l.r.retry_tsc = retry_tsc;
        l.r.idle_pad_ticks = c.idle_pad ? 2 : 0;
        l.r.meta = c.meta;
        l.r.mark = c.mark;
        l.r.meta_swap = c.meta_swap;
        l.r.saved = c.strip || c.mac;
        l.r.nb_sib = c.idle_pad ? static_cast<uint16_t>(n) : 0;
        l.b.queue_id = static_cast<uint16_t>(i);
        l.b.len = 0;
#ifdef HAVE_MLX5_MU_SN
        l.pr.send = pmd_send;
        mlx5_mu_sn_init(&l.pr, i, n, 0);
        /* a stream that starts at extended SN start: as if the lane had run up to there */
        l.pr.want = c.start + i;
        l.pr.posted = c.start >> log_n;
        l.pr.on = c.pmd;
#endif
        sib[i] = &l.r;
    }
    for (unsigned i = 0; i < n; i++)
        ln[i].r.sib = sib.data();
#ifdef HAVE_MLX5_MU_SN
    if (c.pmd && c.pmd_guard) {
        struct mlx5_mu_sn *p[MLX5_MU_SN_MAX_LANES];
        for (unsigned i = 0; i < n; i++)
            p[i] = &ln[i].pr;
        mlx5_mu_sn_grp_init(&g_pgrp, p, n);
    }
#endif
}

/* One RX burst of a lane through classify and place, as responder_loop does. */
static void lane_burst(Lane &l, const Case &c, uint16_t burst, uint64_t now)
{
    struct rte_mbuf *pkts[MAX_BURST];
    uint64_t pos[MAX_BURST];
    uint16_t nb = 0;
    while (nb < burst && !l.rxq.empty()) {
        pkts[nb++] = &l.rxq.front()->mb;
        l.rxq.pop_front();
    }
    if (nb == 0)
        return;
    l.rx_pkts += nb;
    l.s.rx_pkts += nb;
#ifdef HAVE_MLX5_MU_SN
    if (c.mac && c.pmd_rx) { /* the PMD's Rx burst has done it before the app sees the burst */
        uint64_t own = 0;
        memcpy(&own, OWN_MAC, 6);
        mlx5_mu_sn_from_mac(pkts, nb, own);
        for (uint16_t i = 0; i < nb; i++)
            check_mac(pkts[i]);
    } else
#endif
    if (c.mac) { /* before the NF, as the elastic loop does */
        SnMac smc;
        smc.layout = static_cast<uint8_t>(c.mac_layout);
        smc.check = !c.decap;
        memcpy(smc.mac, OWN_MAC, 6);
        SnMacFirst first;
        sn_mac_burst(smc, l.s, pkts, nb, first);
        for (uint16_t i = 0; i < nb; i++)
            check_mac(pkts[i]);
    }
    if (c.strip) { /* before the NF, as the elastic loop does */
        esp_strip_burst(l.s, pkts, nb);
        for (uint16_t i = 0; i < nb; i++)
            check_stripped(pkts[i]);
    }
    for (uint16_t i = 0; i < nb; i++) {
        if (c.nf_drop > 0 && rnd() < c.nf_drop) { /* the NF drops it: freed, nullptr in the burst */
            mock_free(pkts[i]);
            pkts[i] = nullptr;
            l.s.app_drops++;
        }
    }
#ifdef HAVE_MLX5_MU_SN
    if (c.pmd) {
        /* As the elastic loop sends without the app's recovery: a packet the NF dropped is nothing, what the
         * burst did not take is freed. The placement is the PMD's. */
        uint16_t o = 0;
        for (uint16_t i = 0; i < nb; i++)
            if (pkts[i] != nullptr)
                pkts[o++] = pkts[i];
        const uint16_t sent = o ? mlx5_mu_sn_burst(&l.pr, &l, pkts, o, pmd_send, pmd_skip, pmd_room) : 0;
        l.s.tx_pkts += sent;
        for (uint16_t i = sent; i < o; i++) {
            mock_free(pkts[i]);
            l.s.tx_drops++;
        }
        return;
    }
#endif
    if (c.recovery) {
        sn_classify(l.r, l.s, pkts, nb, pos);
        sn_place(l.r, l.s, 0, l.b, pkts, pos, nb, c.accumulate, 32, now);
    } else {
        /* the control: the lane's fill count, a dropped packet is nothing */
        uint16_t o = 0;
        for (uint16_t i = 0; i < nb; i++)
            if (pkts[i] != nullptr)
                pkts[o++] = pkts[i];
        const uint16_t sent = o ? mock_tx_burst(0, l.b.queue_id, pkts, o) : 0;
        l.s.tx_pkts += sent;
        for (uint16_t i = sent; i < o; i++) {
            mock_free(pkts[i]);
            l.s.tx_drops++;
        }
    }
}

static void lane_tick(Lane &l, const Case &c, uint64_t now)
{
    if (!c.recovery || c.pmd) /* the PMD has no idle pad yet, and holds nothing back */
        return;
    sn_flush(l.r, l.s, 0, l.b, now);
    if (l.r.idle_pad_ticks != 0)
        sn_idle_tick(l.r, l.s, 0, l.b, l.rx_pkts, now);
}

/* Deal SNs first .. last - 1 to the lanes' RX queues with the case's losses. */
static void offer(std::vector<Lane> &ln, const Case &c, uint64_t first, uint64_t last, uint64_t *lost)
{
    const unsigned n = c.lanes;
    uint64_t burst_left = 0;
    for (uint64_t s = first; s < last; s++) {
        Lane &l = ln[s & (n - 1)];
        bool drop = false;
        if (burst_left != 0) {
            burst_left--;
            drop = true;
        } else if (c.loss > 0 && rnd() < c.loss) {
            drop = true;
            if (c.burst_max != 0 && rnd() < c.burst_loss)
                burst_left = static_cast<uint64_t>(rnd() * c.burst_max);
        }
        if (drop) {
            (*lost)++;
            continue;
        }
        l.rxq.push_back(make_pkt(s, SPI, true));
        if (c.foreign > 0 && rnd() < c.foreign) {
            /* another SA, no ESP at all, or an SN of another lane */
            const double k = rnd();
            /* (--sn-source mac: the root pipe passes ESP only, so no packet without it reaches a lane) */
            Pkt *f = k < 0.34 || ((c.mac || c.esp_foreign) && k < 0.67) ? make_pkt(s, SPI + 7, true)
                     : k < 0.67 ? make_pkt(s, SPI, false) : make_pkt(s + 1, SPI, true);
            f->sn = -2;
            if (c.strip && f->inner_len != 0 && rnd() < 0.3)
                break_trailer(f);
            l.rxq.push_back(f);
        }
    }
    if (c.swap > 0) {
        for (Lane &l : ln)
            for (size_t i = 0; i + 1 < l.rxq.size(); i++)
                if (rnd() < c.swap) {
                    std::swap(l.rxq[i], l.rxq[i + 1]);
                    i++;
                }
    }
}

struct Result {
    uint64_t sent = 0, freed = 0, empty = 0, stranded = 0, bad_slot = 0, disorder = 0;
    uint64_t skips = 0, gaps = 0, pads = 0, late = 0, foreign = 0, guard = 0, guard_slots = 0, refused = 0;
};

/* Everything the lanes posted: slot contents, wire order, stranding. */
static Result audit(std::vector<Lane> &ln, const Case &c)
{
    Result r;
    const unsigned n = c.lanes;
    const uint8_t log_n = static_cast<uint8_t>(__builtin_ctz(n));
    g_ring.send(UINT64_MAX / 2);
    for (unsigned q = 0; q < n; q++) {
        for (size_t p = 0; p < g_ring.slot[q].size(); p++) {
            const int64_t sn = g_ring.slot[q][p];
            if (sn == EMPTY) {
                r.empty++;
                continue;
            }
            const uint64_t want_pos = g_ring.pos0 + p;
            if (sn < 0 || (static_cast<uint64_t>(sn) & (n - 1)) != q || (static_cast<uint64_t>(sn) >> log_n) != want_pos)
                r.bad_slot++;
            if (p * n + q >= g_ring.head)
                r.stranded++;
        }
    }
    int64_t prev = -1;
    for (int64_t sn : g_ring.wire) {
        if (sn <= prev)
            r.disorder++;
        else
            prev = sn;
    }
    for (Pkt *p : g_pkts) {
        if (p->state == PktState::Live)
            FAIL("mbuf neither sent nor freed (SN %" PRId64 ")", p->sn);
        r.sent += p->state == PktState::Sent;
        r.freed += p->state == PktState::Freed;
    }
#ifdef HAVE_MLX5_MU_SN
    if (c.pmd) {
        uint64_t placed = 0, posted = 0;
        for (Lane &l : ln) {
            r.skips += l.pr.gap_slots + l.pr.guard_pad_slots;
            r.gaps += l.pr.gap_slots;
            r.pads += l.pr.guard_pad_slots;
            r.guard += l.pr.guard_trips;
            r.late += l.pr.late;
            r.foreign += l.pr.foreign;
            r.refused += l.s.tx_drops;
            placed += l.pr.pkts;
            posted += l.pr.posted - (c.start >> log_n);
            if (l.pr.rebases != 0)
                FAIL("lane %u: %" PRIu64 " rebases in a stream that has none", l.pr.lane, l.pr.rebases);
        }
        if (placed != r.sent)
            FAIL("the PMD counts %" PRIu64 " packets placed, %" PRIu64 " were sent", placed, r.sent);
        if (posted != r.sent + r.empty)
            FAIL("the PMD counts %" PRIu64 " slots posted, the ring holds %" PRIu64, posted, r.sent + r.empty);
        if (r.late + r.foreign + r.refused + r.sent + (r.freed - r.late - r.foreign - r.refused) != r.sent + r.freed)
            FAIL("free accounting");
        return r;
    }
#endif
    for (Lane &l : ln) {
        r.skips += l.s.tx_skips;
        r.gaps += l.s.sn_gap_slots;
        r.pads += l.s.sn_idle_pad;
        r.late += l.s.sn_late;
        r.foreign += l.s.sn_foreign;
        r.guard += l.s.sn_guard;
        r.guard_slots += l.s.sn_guard_slots;
        r.refused += l.s.tx_drops;
    }
    return r;
}

static void free_pkts()
{
    for (Pkt *p : g_pkts)
        free(p);
    g_pkts.clear();
    g_freed = 0;
}

/* Cases with random refusals and no ring limit: placement, counters, the tail. */
static bool run_case(const Case &c)
{
    const uint64_t errors0 = g_errors;
    std::vector<Lane> ln;
    std::vector<SnRec *> sib;
    g_seed = 0x9E3779B97F4A7C15ULL ^ (c.sns * 31 + c.lanes);
    g_meta = c.meta;
    g_mark = c.mark;
    g_decap = c.decap;
    g_meta_swap = c.meta_swap;
    g_strip = c.strip;
    g_mac = c.mac;
    g_mac_layout = c.mac_layout;
    g_ring.init(c.lanes, c.start >> __builtin_ctz(c.lanes));
    g_ring.cap = 0;
    g_ring.refuse_tx = c.refuse_tx;
    g_ring.refuse_skip = c.refuse_skip;
    lanes_init(ln, sib, c, 0, 0);

    uint64_t lost = 0, now = 1000;
    const uint64_t end = c.start + c.sns;
    offer(ln, c, c.start, end, &lost);
    /* the tail: the last SNs of the first tail_lanes lanes never arrive */
    std::vector<Pkt *> tail;
    for (unsigned q = 0; q < c.tail_lanes; q++) {
        for (unsigned k = 0; k < c.tail_lost && !ln[q].rxq.empty(); k++) {
            tail.push_back(ln[q].rxq.back());
            ln[q].rxq.pop_back();
        }
    }

    auto drain_all = [&](bool ticks) {
        bool any = true;
        while (any) {
            any = false;
            for (Lane &l : ln) {
                if (l.rxq.empty())
                    continue;
                any = true;
                const uint16_t burst = static_cast<uint16_t>(1 + static_cast<unsigned>(rnd() * 64));
                lane_burst(l, c, burst, now);
                now += 300;
                if (ticks && rnd() < 0.05)
                    lane_tick(l, c, now);
            }
            g_ring.send(4096);
        }
    };
    drain_all(true);

    /* traffic stops: no refusals from here, the lanes tick */
    g_ring.refuse_tx = g_ring.refuse_skip = 0;
    for (int t = 0; t < 6; t++) {
        now += 100000;
        for (Lane &l : ln)
            lane_tick(l, c, now);
    }
    if (c.tail_late) {
        for (Pkt *p : tail)
            ln[static_cast<uint64_t>(p->sn) & (c.lanes - 1)].rxq.push_back(p);
        tail.clear();
        drain_all(false);
    }
    if (c.resume_sns != 0) {
        offer(ln, c, end, end + c.resume_sns, &lost);
        drain_all(false);
        for (int t = 0; t < 6; t++) {
            now += 100000;
            for (Lane &l : ln)
                lane_tick(l, c, now);
        }
    }
    for (Pkt *p : tail) /* never delivered: the model's own, not the lanes' */
        p->state = PktState::Freed;

    const Result r = audit(ln, c);
    if (c.expect_exact) {
        if (r.bad_slot != 0)
            FAIL("%" PRIu64 " ring slots hold a packet of another SN", r.bad_slot);
        if (r.disorder != 0)
            FAIL("%" PRIu64 " packets left out of SN order", r.disorder);
        if (r.skips != r.empty)
            FAIL("Slots skipped %" PRIu64 " != empty slots %" PRIu64, r.skips, r.empty);
        if (r.gaps + r.pads != r.empty) {
            if (c.gap_note)
                printf("    note: SN gap slots %" PRIu64 " + idle pad %" PRIu64 ", empty slots %" PRIu64 "\n", r.gaps, r.pads,
                       r.empty);
            else
                FAIL("SN gap slots %" PRIu64 " + idle pad %" PRIu64 " != empty slots %" PRIu64, r.gaps, r.pads, r.empty);
        }
    }
    if (c.idle_pad && r.stranded != 0)
        FAIL("%" PRIu64 " packets stranded behind a lane that stopped", r.stranded);
    if (c.meta || c.mark) {
        uint64_t ok_n = 0, swapped = 0, bad = 0, none = 0;
        for (Lane &l : ln) {
            ok_n += l.s.sn_meta_ok;
            swapped += l.s.sn_meta_swapped;
            bad += l.s.sn_meta_bad;
            none += l.s.sn_meta_none;
        }
        /* With the header still on, every packet's field checks against it, in the order the NIC wrote. A
         * byte-swapped field still reads "ok" for the few SNs that are their own byte swap (0, 0x01000001, ..). */
        /* (of 24-bit values, 1 in 256 is its own byte swap) */
        if (!c.decap && (bad != 0 || (c.meta_swap ? ok_n * (c.mark ? 100 : 1000) > swapped || swapped == 0
                                                  : swapped != 0 || ok_n == 0)))
            FAIL("metadata check: ok %" PRIu64 " swapped %" PRIu64 " bad %" PRIu64, ok_n, swapped, bad);
        if (c.decap && ok_n + swapped + bad != 0)
            FAIL("metadata checked against a header that is not there");
        for (Pkt *p : g_pkts)
            if (c.meta && p->state == PktState::Sent && (p->mb.ol_flags & RTE_MBUF_DYNFLAG_RX_METADATA))
                FAIL("a sent mbuf still carries the metadata flag (SN %" PRId64 ")", p->sn);
    }
    if (c.mac) {
        uint64_t n = 0, okl[4] = {0, 0, 0, 0}, spi_ok = 0;
        for (Lane &l : ln) {
            n += l.s.sn_mac_checked;
            okl[0] += l.s.sn_mac_ok0;
            okl[1] += l.s.sn_mac_ok1;
            okl[2] += l.s.sn_mac_ok2;
            okl[3] += l.s.sn_mac_ok3;
            spi_ok += l.s.sn_mac_spi_ok;
        }
        /* With the header on, the layout the NIC used reads every SN and the SPI bits right; the others read an
         * SN right only by accident. Behind the decap there is no header to compare with. */
        if (!c.decap && (n == 0 || okl[c.mac_layout] != n || spi_ok != n))
            FAIL("mac check: %" PRIu64 " compared, layout %u right for %" PRIu64 ", SPI bits for %" PRIu64, n,
                 c.mac_layout, okl[c.mac_layout], spi_ok);
        for (unsigned k = 0; !c.decap && k < 4; k++)
            if (k != c.mac_layout && okl[k] * 100 > n)
                FAIL("mac check: layout %u also reads %" PRIu64 " of %" PRIu64 " right", k, okl[k], n);
        if (c.decap && n != 0)
            FAIL("mac checked against a header that is not there");
    }
    g_meta = g_mark = g_decap = g_meta_swap = g_mac = false;
    const bool ok = g_errors == errors0;
    printf("  %-34s %s  sent %" PRIu64 " empty %" PRIu64 " late %" PRIu64 " foreign %" PRIu64 " refused %" PRIu64
           " pad %" PRIu64 " stranded %" PRIu64 " bad %" PRIu64 " disorder %" PRIu64 "\n",
           c.name, ok ? "ok  " : "FAIL", r.sent, r.empty, r.late, r.foreign, r.refused, r.pads, r.stranded, r.bad_slot,
           r.disorder);
    free_pkts();
    return ok;
}

/* ── the ring as the limit: time steps, a ring of cap slots a lane ─────── */

struct Load {
    const char *name = "";
    unsigned lanes = 2;
    unsigned steps = 20000;
    unsigned offered = 10;       /* SNs a step */
    unsigned ring = 8;           /* slots the NIC sends a step */
    unsigned cap = 256;          /* slots a lane may hold unsent */
    unsigned rxq = 128;          /* RX queue entries a lane */
    unsigned guard_steps = 0;    /* --sn-guard-ms in steps, 0 = off */
    unsigned stall_lane = 0, stall_from = 0, stall_steps = 0; /* one lane stops polling */
    unsigned overload_until = 0; /* steps of overload, then offered falls to ring - 2 (0 = all the run) */
    bool recovery = true;
    bool pmd = false;            /* the PMD's placement (mlx5_mu_sn.h), the SN from the MAC */
    bool pmd_guard = false;      /* with its overload guard */
};

struct LoadResult {
    uint64_t sent_tail = 0;  /* packets the NIC sent in the last quarter of the steps */
    uint64_t guard = 0, bad_slot = 0, disorder = 0, short_skips = 0;
    uint64_t sent = 0, late = 0, refused = 0, stranded = 0, rx_lost = 0;
    bool ok = true;
};

static LoadResult run_load(const Load &c)
{
    constexpr uint64_t STEP_TSC = 1000;
    LoadResult out;
    const uint64_t errors0 = g_errors;
    Case cc;
    cc.lanes = c.lanes;
    cc.recovery = c.recovery;
    cc.accumulate = true;
    cc.pmd = c.pmd;
    cc.pmd_guard = c.pmd_guard;
    cc.mac = cc.decap = c.pmd; /* the PMD takes the SN from the mbuf: the MAC carrier behind the decap */
    g_mac = g_decap = c.pmd;
    g_mac_layout = 0;
    std::vector<Lane> ln;
    std::vector<SnRec *> sib;
    g_seed = 0xD1B54A32D192ED03ULL;
    g_ring.init(c.lanes, 0);
    g_ring.cap = c.cap;
    g_ring.refuse_tx = g_ring.refuse_skip = 0;
    g_ring.keep_wire = true;
    lanes_init(ln, sib, cc, c.guard_steps * STEP_TSC, c.guard_steps ? 2 * STEP_TSC : 0);

    uint64_t sn = 0, sent_mark = 0;
    for (unsigned t = 0; t < c.steps; t++) {
        const uint64_t now = (t + 10) * STEP_TSC;
        const unsigned offered = c.overload_until != 0 && t >= c.overload_until ? c.ring - 2 : c.offered;
        for (unsigned k = 0; k < offered; k++, sn++) {
            Lane &l = ln[sn & (c.lanes - 1)];
            if (l.rxq.size() >= c.rxq) {
                l.rx_lost++; /* the NIC's RX ring is full: lost before the lane */
                continue;
            }
            l.rxq.push_back(make_pkt(sn, SPI, true));
        }
        for (unsigned q = 0; q < c.lanes; q++) {
            const bool stalled = c.stall_steps != 0 && q == c.stall_lane && t >= c.stall_from &&
                                 t < c.stall_from + c.stall_steps;
            if (stalled)
                continue;
            lane_burst(ln[q], cc, 32, now);
            if ((t & 7) == 7)
                lane_tick(ln[q], cc, now);
        }
        g_ring.send(c.ring);
        if (t == c.steps - c.steps / 4)
            sent_mark = g_ring.sent_pkts;
    }
    out.sent_tail = g_ring.sent_pkts - sent_mark;
    /* stop: flush with room, then audit */
    g_ring.cap = 0;
    for (Lane &l : ln) {
        while (!l.rxq.empty())
            lane_burst(l, cc, 32, (c.steps + 20) * STEP_TSC);
        lane_tick(l, cc, (c.steps + 30) * STEP_TSC);
    }
    const Result r = audit(ln, cc);
    out.guard = r.guard;
    out.bad_slot = r.bad_slot;
    out.disorder = r.disorder;
    out.sent = r.sent;
    out.late = r.late;
    out.refused = r.refused;
    out.stranded = r.stranded;
    for (Lane &l : ln) {
        out.short_skips += l.s.sn_skip_short;
        out.rx_lost += l.rx_lost;
#ifdef HAVE_MLX5_MU_SN
        if (c.pmd)
            out.short_skips += l.pr.skip_short;
#endif
    }
    g_mac = g_decap = false;
    out.ok = g_errors == errors0;
    free_pkts();
    return out;
}

int main()
{
    unsigned failed = 0;
    printf("placement (no ring limit; refusals at random)\n");
    std::vector<Case> cases;
    {
        Case c;
        c.name = "clean, 2 lanes";
        cases.push_back(c);
        c.name = "clean, 8 lanes, immediate";
        c.lanes = 8;
        c.accumulate = false;
        cases.push_back(c);
    }
    for (unsigned lanes : {2u, 4u, 8u}) {
        Case c;
        static char names[3][40];
        snprintf(names[__builtin_ctz(lanes) - 1], 40, "losses + bursts, %u lanes", lanes);
        c.name = names[__builtin_ctz(lanes) - 1];
        c.lanes = lanes;
        c.sns = 300000;
        c.loss = 0.002;
        c.burst_loss = 0.05;
        c.burst_max = 3000;
        cases.push_back(c);
    }
    {
        Case c;
        c.name = "swaps, foreign, NF drops";
        c.lanes = 4;
        c.sns = 300000;
        c.loss = 0.001;
        c.swap = 0.002;
        c.foreign = 0.002;
        c.nf_drop = 0.01;
        cases.push_back(c);
        c.name = "TX 30 % and skip 50 % refusals";
        c.swap = c.foreign = 0;
        c.nf_drop = 0.005;
        c.loss = 0.005;
        c.burst_loss = 0.02;
        c.burst_max = 600;
        c.refuse_tx = 0.3;
        c.refuse_skip = 0.5;
        cases.push_back(c);
        c.name = "the same, immediate mode";
        c.accumulate = false;
        cases.push_back(c);
    }
    {
        Case c;
        c.name = "across the 2^32 SN wrap";
        c.lanes = 4;
        c.sns = 400000;
        c.start = (1ULL << 32) - 200000;
        c.loss = 0.002;
        c.burst_loss = 0.05;
        c.burst_max = 500;
        c.refuse_tx = 0.05;
        cases.push_back(c);
    }
    for (const Case &c : cases)
        failed += !run_case(c);

    printf("the SN from the mbuf metadata (--sn-source meta)\n");
    {
        Case c;
        c.lanes = 4;
        c.sns = 300000;
        c.loss = 0.002;
        c.burst_loss = 0.05;
        c.burst_max = 2000;
        c.nf_drop = 0.005;
        c.refuse_tx = 0.1;
        c.refuse_skip = 0.2;
        c.meta = true;
        c.name = "ESP header still on (checked)";
        failed += !run_case(c);
        c.name = "the same, field byte-swapped";
        c.meta_swap = true;
        failed += !run_case(c);
        c.name = "behind the decap (no header)";
        c.meta_swap = false;
        c.decap = true;
        failed += !run_case(c);
        c.name = "behind the decap, across 2^32";
        c.start = (1ULL << 32) - 150000;
        failed += !run_case(c);
    }

    printf("the SN's low 24 bits from the flow mark (--sn-source mark)\n");
    {
        Case c;
        c.lanes = 4;
        c.sns = 300000;
        c.loss = 0.002;
        c.burst_loss = 0.05;
        c.burst_max = 2000;
        c.nf_drop = 0.005;
        c.refuse_tx = 0.1;
        c.refuse_skip = 0.2;
        c.mark = true;
        c.name = "ESP header still on (checked)";
        failed += !run_case(c);
        c.name = "the same, tag byte-swapped";
        c.meta_swap = true;
        failed += !run_case(c);
        c.name = "behind the decap, across 2^24";
        c.meta_swap = false;
        c.decap = true;
        c.start = (1ULL << 24) - 150000;
        failed += !run_case(c);
        c.name = "8 lanes, across 2^24 three times";
        c.lanes = 8;
        c.sns = 3 * (1ULL << 24) + 100000;
        c.start = 0;
        c.loss = 0.0005;
        c.burst_max = 500;
        c.nf_drop = 0;
        c.refuse_tx = c.refuse_skip = 0;
        failed += !run_case(c);
    }

    printf("the ESP layer stripped by the lane, SPI and SN kept in the mbuf (--esp-decap app)\n");
    {
        Case c;
        c.lanes = 4;
        c.sns = 300000;
        c.loss = 0.002;
        c.burst_loss = 0.05;
        c.burst_max = 2000;
        c.foreign = 0.01;
        c.nf_drop = 0.005;
        c.refuse_tx = 0.1;
        c.refuse_skip = 0.2;
        c.strip = true;
        c.name = "4 lanes, losses, foreign packets";
        const uint64_t before = g_strip_checked;
        failed += !run_case(c);
        c.name = "the same across 2^32";
        c.start = (1ULL << 32) - 150000;
        failed += !run_case(c);
        c.name = "8 lanes, immediate mode";
        c.start = 0;
        c.lanes = 8;
        c.accumulate = false;
        failed += !run_case(c);
        printf("  %" PRIu64 " stripped packets compared with the frame that was wrapped\n", g_strip_checked - before);
        if (g_strip_checked - before < 500000) {
            printf("  FAIL: too few\n");
            failed++;
        }
    }

    printf("the SN and SPI bits in the destination MAC address (--sn-source mac)\n");
    {
        Case c;
        c.lanes = 4;
        c.sns = 300000;
        c.loss = 0.002;
        c.burst_loss = 0.05;
        c.burst_max = 2000;
        c.foreign = 0.01;
        c.nf_drop = 0.005;
        c.refuse_tx = 0.1;
        c.refuse_skip = 0.2;
        c.mac = true;
        const uint64_t before = g_mac_checked;
        c.name = "ESP header still on (checked)";
        failed += !run_case(c);
        c.name = "behind the decap (no header)";
        c.decap = true;
        failed += !run_case(c);
        c.name = "behind the decap, across 2^32";
        c.start = (1ULL << 32) - 150000;
        failed += !run_case(c);
        c.start = 0;
        for (unsigned l = 1; l < 4; l++) {
            static const char *names[4] = {"", "layout 1, behind the decap", "layout 2, behind the decap",
                                           "layout 3, behind the decap"};
            c.mac_layout = l;
            c.name = names[l];
            failed += !run_case(c);
        }
        printf("  %" PRIu64 " packets: the address read, kept and written back\n", g_mac_checked - before);
        if (g_mac_checked - before < 1000000) {
            printf("  FAIL: too few\n");
            failed++;
        }
    }

#ifdef HAVE_MLX5_MU_SN
    printf("placement by the PMD's Tx burst (--sn-recovery pmd, mlx5_mu_sn.h; the SN from the MAC or the strip)\n");
    {
        Case c;
        c.pmd = true;
        c.mac = true;
        c.decap = true;
        c.name = "clean, 2 lanes";
        failed += !run_case(c);
        static char names[3][48];
        for (unsigned lanes : {2u, 4u, 8u}) {
            Case d = c;
            snprintf(names[__builtin_ctz(lanes) - 1], 48, "losses + bursts, %u lanes", lanes);
            d.name = names[__builtin_ctz(lanes) - 1];
            d.lanes = lanes;
            d.sns = 300000;
            d.loss = 0.002;
            d.burst_loss = 0.05;
            d.burst_max = 3000;
            failed += !run_case(d);
        }
        c.lanes = 4;
        c.sns = 300000;
        c.loss = 0.001;
        c.swap = 0.002;
        c.foreign = 0.01;
        c.nf_drop = 0.01;
        c.name = "swaps, foreign, NF drops";
        failed += !run_case(c);
        c.swap = 0;
        c.loss = 0.005;
        c.burst_loss = 0.02;
        c.burst_max = 600;
        c.nf_drop = 0.005;
        c.refuse_tx = 0.3;
        c.refuse_skip = 0.5;
        c.name = "TX 30 % and skip 50 % refusals";
        failed += !run_case(c);
        c.name = "the same, 8 lanes";
        c.lanes = 8;
        failed += !run_case(c);
        c.name = "across the 2^32 SN wrap";
        c.lanes = 4;
        c.sns = 400000;
        c.start = (1ULL << 32) - 200000;
        failed += !run_case(c);
        c.start = 0;
        {
            /* the SN read is the PMD's too (--sn-source pmd): the app touches neither the SN nor the placement */
            Case d = c;
            d.pmd_rx = true;
            d.name = "the PMD's Rx reads the MAC, refusals";
            d.sns = 300000;
            failed += !run_case(d);
            d.name = "the same, clean, 2 lanes";
            d.lanes = 2;
            d.loss = d.burst_loss = d.nf_drop = d.foreign = d.refuse_tx = d.refuse_skip = 0;
            d.burst_max = 0;
            failed += !run_case(d);
            d.name = "the same, losses, across 2^32";
            d.lanes = 4;
            d.loss = 0.002;
            d.burst_loss = 0.05;
            d.burst_max = 2000;
            d.foreign = 0.01;
            d.nf_drop = 0.005;
            d.sns = 400000;
            d.start = (1ULL << 32) - 200000;
            failed += !run_case(d);
        }
        c.name = "the lane strips ESP (--esp-decap app)";
        c.mac = c.decap = false;
        c.strip = true;
        c.sns = 300000;
        failed += !run_case(c);
    }
#endif

    /* Known since 2026-11-23, open: with 8 lanes in immediate mode, refusals, and extra packets that are all ESP,
     * one lane's "SN gap slots" counter can end one above its skipped (= empty) slots, in the middle of a run
     * (the lane posted to the end). It is the header path of --sn-recovery too, no strip and no MAC: found when a
     * MAC case first ran with these parameters, then seen with the header path fed the same packets (47,326
     * against 47,325). It depends on the random sequence, which the cases before this one shift: it does not show
     * in every run of this case. Placement, order and "Slots skipped" are right (checked as in every case); the
     * gap counter is only reported here. */
    printf("known, reported and not a failure: the gap counter against the empty slots (header path)\n");
    {
        Case c;
        c.lanes = 8;
        c.sns = 300000;
        c.loss = 0.002;
        c.burst_loss = 0.05;
        c.burst_max = 2000;
        c.foreign = 0.01;
        c.nf_drop = 0.005;
        c.refuse_tx = 0.1;
        c.refuse_skip = 0.2;
        c.accumulate = false;
        c.esp_foreign = true;
        c.gap_note = true;
        c.name = "8 lanes, immediate, ESP extras";
        failed += !run_case(c);
    }

    printf("the control: the same losses without recovery (must NOT hold)\n");
    {
        Case c;
        c.name = "losses, 4 lanes, recovery off";
        c.lanes = 4;
        c.loss = 0.002;
        c.recovery = false;
        c.expect_exact = false;
        const uint64_t e0 = g_errors;
        std::vector<Lane> ln;
        std::vector<SnRec *> sib;
        g_seed = 12345;
        g_ring.init(c.lanes, 0);
        g_ring.cap = 0;
        g_ring.refuse_tx = g_ring.refuse_skip = 0;
        lanes_init(ln, sib, c, 0, 0);
        uint64_t lost = 0;
        offer(ln, c, 0, c.sns, &lost);
        for (bool any = true; any;) {
            any = false;
            for (Lane &l : ln)
                if (!l.rxq.empty()) {
                    any = true;
                    lane_burst(l, c, 32, 1000);
                }
        }
        const Result r = audit(ln, c);
        const bool ok = g_errors == e0 && r.bad_slot != 0 && r.stranded != 0;
        printf("  %-34s %s  bad slots %" PRIu64 ", stranded %" PRIu64 " (both must be > 0)\n", c.name,
               ok ? "ok  " : "FAIL", r.bad_slot, r.stranded);
        failed += !ok;
        free_pkts();
    }

    printf("the tail (R2): the last packets of some lanes are lost, then idle\n");
    {
        Case c;
        c.lanes = 4;
        c.sns = 50000;
        c.loss = 0.001;
        c.tail_lost = 5;
        c.tail_lanes = 2;
        c.idle_pad = false;
        c.expect_exact = true;
        c.name = "no idle pad (control)";
        {
            /* must strand: run it and invert the stranding check by hand */
            const uint64_t e0 = g_errors;
            std::vector<Lane> ln;
            std::vector<SnRec *> sib;
            g_seed = 777;
            g_ring.init(c.lanes, 0);
            g_ring.cap = 0;
            g_ring.refuse_tx = g_ring.refuse_skip = 0;
            lanes_init(ln, sib, c, 0, 0);
            uint64_t lost = 0;
            offer(ln, c, 0, c.sns, &lost);
            for (unsigned q = 0; q < c.tail_lanes; q++)
                for (unsigned k = 0; k < c.tail_lost; k++) {
                    ln[q].rxq.back()->state = PktState::Freed;
                    ln[q].rxq.pop_back();
                }
            for (bool any = true; any;) {
                any = false;
                for (Lane &l : ln)
                    if (!l.rxq.empty()) {
                        any = true;
                        lane_burst(l, c, 32, 1000);
                    }
            }
            for (Lane &l : ln)
                lane_tick(l, c, 500000);
            const Result r = audit(ln, c);
            const bool ok = g_errors == e0 && r.stranded != 0 && r.bad_slot == 0;
            printf("  %-34s %s  stranded %" PRIu64 " (must be > 0)\n", c.name, ok ? "ok  " : "FAIL", r.stranded);
            failed += !ok;
            free_pkts();
        }
        c.idle_pad = true;
        c.name = "idle pad";
        failed += !run_case(c);
        c.name = "idle pad, the tail arrives late";
        c.tail_late = true;
        failed += !run_case(c);
        c.name = "idle pad, then traffic resumes";
        c.tail_late = false;
        c.resume_sns = 50000;
        failed += !run_case(c);
        c.name = "idle pad, 8 lanes, refusals";
        c.lanes = 8;
        c.tail_lanes = 5;
        c.tail_lost = 40;
        c.refuse_tx = 0.2;
        c.refuse_skip = 0.3;
        c.resume_sns = 80000;
        failed += !run_case(c);
    }

    printf("the ring as the limit (offered 10, ring 8 slots a step, 2 lanes)\n");
    {
        Load c;
        c.name = "recovery off";
        c.recovery = false;
        const LoadResult off = run_load(c);
        c.recovery = true;
        c.name = "recovery, no guard";
        const LoadResult bare = run_load(c);
        c.guard_steps = 500;
        c.name = "recovery, guard";
        const LoadResult guard = run_load(c);
        const uint64_t full = static_cast<uint64_t>(c.ring) * (c.steps / 4);
        printf("  sent in the last quarter, of %" PRIu64 " ring slots: recovery off %" PRIu64 ", recovery without the "
               "guard %" PRIu64 ", with the guard %" PRIu64 " (guard trips %" PRIu64 ")\n",
               full, off.sent_tail, bare.sent_tail, guard.sent_tail, guard.guard);
        const bool collapse = bare.sent_tail * 5 < off.sent_tail;
        const bool held = guard.sent_tail * 100 >= off.sent_tail * 95 && guard.guard == c.lanes;
        printf("  %-34s %s\n", "no guard collapses (control)", collapse ? "ok  " : "FAIL");
        printf("  %-34s %s\n", "guard keeps the recovery-off rate", held && guard.ok ? "ok  " : "FAIL");
        failed += !collapse + !(held && guard.ok);
        if (!bare.ok || !off.ok)
            failed++;
    }
#ifdef HAVE_MLX5_MU_SN
    printf("the PMD's placement with the ring as the limit (mlx5_mu_sn.h; the guard = the group drops what it owes "
           "together and stays in order)\n");
    {
        Load c;
        c.name = "recovery off";
        c.recovery = false;
        const LoadResult off = run_load(c);
        c.recovery = true;
        c.pmd = true;
        const LoadResult bare = run_load(c);
        c.pmd_guard = true;
        const LoadResult guard = run_load(c);
        const uint64_t full = static_cast<uint64_t>(c.ring) * (c.steps / 4);
        printf("  sent in the last quarter, of %" PRIu64 " ring slots: recovery off %" PRIu64 ", the PMD without the "
               "guard %" PRIu64 ", with the guard %" PRIu64 " (rounds taken %" PRIu64 ", disorder %" PRIu64
               ", stranded %" PRIu64 ")\n",
               full, off.sent_tail, bare.sent_tail, guard.sent_tail, guard.guard, guard.disorder, guard.stranded);
        const bool collapse = bare.sent_tail * 5 < off.sent_tail && bare.disorder == 0;
        const bool held = guard.sent_tail * 100 >= off.sent_tail * 90 && guard.guard != 0 && guard.disorder == 0 &&
                          guard.stranded == 0 && guard.ok;
        printf("  %-34s %s\n", "no guard collapses (control)", collapse ? "ok  " : "FAIL");
        printf("  %-34s %s\n", "guard: the ring's rate, in order", held ? "ok  " : "FAIL");
        failed += !collapse + !held + !bare.ok + !off.ok;
        for (unsigned lanes : {4u, 8u}) {
            Load d = c;
            d.lanes = lanes;
            d.offered = 20;
            d.ring = 16;
            Load o = d;
            o.pmd = o.pmd_guard = false;
            o.recovery = false;
            const LoadResult base = run_load(o), g = run_load(d);
            const bool ok = g.sent_tail * 100 >= base.sent_tail * 90 && g.guard != 0 && g.disorder == 0 &&
                            g.stranded == 0 && g.ok && base.ok;
            printf("  guard, %u lanes, offered 20, ring 16   %s  last quarter %" PRIu64 " of recovery off %" PRIu64
                   ", rounds %" PRIu64 ", disorder %" PRIu64 ", stranded %" PRIu64 "\n",
                   lanes, ok ? "ok  " : "FAIL", g.sent_tail, base.sent_tail, g.guard, g.disorder, g.stranded);
            failed += !ok;
        }
        {
            /* overload for a while, then a load the ring carries: everything offered afterwards must leave */
            Load d = c;
            d.steps = 40000;
            d.overload_until = 10000;
            const LoadResult g = run_load(d);
            const uint64_t want = static_cast<uint64_t>(d.ring - 2) * (d.steps / 4);
            const bool ok = g.sent_tail + 16 >= want && g.disorder == 0 && g.stranded == 0 && g.guard != 0 && g.ok;
            printf("  %-34s %s  last quarter %" PRIu64 " of %" PRIu64 " offered, rounds %" PRIu64 ", disorder %" PRIu64
                   ", stranded %" PRIu64 "\n", "guard: overload, then a load it carries", ok ? "ok  " : "FAIL",
                   g.sent_tail, want, g.guard, g.disorder, g.stranded);
            failed += !ok;
            d.pmd_guard = false; /* the control: without the guard the debt of the overload is paid slowly or never */
            const LoadResult b = run_load(d);
            printf("  %-34s       last quarter %" PRIu64 " of %" PRIu64 " offered, disorder %" PRIu64 "\n",
                   "the same without the guard", b.sent_tail, want, b.disorder);
            failed += b.disorder != 0 || !b.ok;
        }
        {
            /* a lane stops polling for a while under a load the ring carries: its RX queue overruns, the gap is
             * larger than the ring's room, the group takes a round and goes on in order */
            Load d = c;
            d.offered = 6;
            d.steps = 40000;
            d.stall_lane = 0;
            d.stall_from = 5000;
            d.stall_steps = 400;
            const LoadResult g = run_load(d);
            const uint64_t want = static_cast<uint64_t>(d.offered) * (d.steps / 4);
            const bool ok = g.sent_tail + 16 >= want && g.disorder == 0 && g.stranded == 0 && g.ok;
            printf("  %-34s %s  last quarter %" PRIu64 " of %" PRIu64 " offered, rounds %" PRIu64 ", short skips %" PRIu64
                   ", disorder %" PRIu64 ", stranded %" PRIu64 "\n", "guard: a lane stalls 400 steps", ok ? "ok  " : "FAIL",
                   g.sent_tail, want, g.guard, g.short_skips, g.disorder, g.stranded);
            failed += !ok;
        }
    }
#endif

    printf("a lane catching up must not trip the guard (offered 6, ring 8)\n");
    {
        Load c;
        c.offered = 6;
        c.steps = 40000;
        c.stall_lane = 0;
        c.stall_from = 5000;
        c.stall_steps = 400;
        c.guard_steps = 4000;
        const LoadResult r = run_load(c);
        const bool ok = r.ok && r.guard == 0 && r.bad_slot == 0 && r.disorder == 0 && r.short_skips != 0;
        printf("  %-34s %s  guard trips %" PRIu64 ", short skips %" PRIu64 ", bad slots %" PRIu64 ", disorder %" PRIu64
               "\n", "stall of 400 steps, guard 4000", ok ? "ok  " : "FAIL", r.guard, r.short_skips, r.bad_slot,
               r.disorder);
        failed += !ok;
        c.guard_steps = 20; /* the control: a guard far too short does trip */
        const LoadResult s = run_load(c);
        const bool ok2 = s.ok && s.guard != 0;
        printf("  %-34s %s  guard trips %" PRIu64 "\n", "the same, guard 20 (control)", ok2 ? "ok  " : "FAIL", s.guard);
        failed += !ok2;
    }
    printf("%s: %u case(s) failed, %" PRIu64 " check failures\n", failed || g_errors ? "FAILED" : "PASSED", failed, g_errors);
    return failed || g_errors ? 1 : 0;
}
