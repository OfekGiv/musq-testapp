#include "responder.hpp"
#include "forward.hpp"
#include "lane_epoch.hpp"
#include "snrec.hpp"

#include <rte_ethdev.h>

#include <arpa/inet.h>

#include <cstring>

WorkSampler g_sampler;
rte_be32_t g_reply_src = 0;

/* --rx-sn-check: per SA, did the ESP sequence numbers arrive increasing? */
static __attribute__((noinline, cold)) void rx_sn_scan(WorkerCtx *w, struct rte_mbuf **pkts, uint16_t n,
                                                       uint32_t spi_base, uint32_t lane_mask, uint32_t log_burst)
{
    for (uint16_t i = 0; i < n; i++) {
        const uint8_t *d = rte_pktmbuf_mtod(pkts[i], const uint8_t *);
        if (pkts[i]->data_len < 42 || d[12] != 0x08 || d[13] != 0x00 || d[14] != 0x45 || d[23] != 50)
            continue;
        uint32_t spi, sn;
        memcpy(&spi, d + 34, 4);
        memcpy(&sn, d + 38, 4);
        const uint32_t k = rte_be_to_cpu_32(spi) - spi_base;
        if (k >= 4)
            continue;
        sn = rte_be_to_cpu_32(sn);
        w->rx_spi_pkts[k]++;
        /* esp_rr: the lane is SN bits log_burst.. of the group (doca_pipelines_esp_rr.cpp) */
        if (lane_mask != 0 && ((sn >> log_burst) & lane_mask) != w->lane_in_group)
            w->stats.rx_steer_miss++;
        if (w->rx_sn_seen[k] && sn <= w->rx_last_sn[k])
            w->stats.rx_sn_reorder++;
        else
            w->rx_last_sn[k] = sn;
        w->rx_sn_seen[k] = true;
        w->stats.rx_sn_checked++;
    }
}

void responder_init(const AppConfig &cfg, uint64_t tsc_hz)
{
    g_sampler.init(cfg.work, tsc_hz);
    g_reply_src = 0;
    if (!cfg.reply_src.empty())
        inet_pton(AF_INET, cfg.reply_src.c_str(), &g_reply_src);
}

int responder_loop(void *arg)
{
    AppState *st = static_cast<AppState *>(arg);
    const unsigned lcore_id = rte_lcore_id();
    const int widx = st->lcore_to_worker[lcore_id];
    if (widx < 0) {
        APP_LOG_INFO("lcore %u has no worker slot, exiting", lcore_id);
        return 0;
    }
    WorkerCtx *w = &st->workers[widx];
    WorkerStats &s = w->stats;
    const AppConfig &cfg = st->cfg;
    const uint16_t port = w->port_id;
    /* RX queues rxq0 .. rxq_end - 1, one burst from each in turn (--rx-queues);
     * TX goes to this worker's own queue(s) whichever RX queue it came from. */
    const uint16_t rxq0 = w->queue_id, rxq_end = static_cast<uint16_t>(rxq0 + w->nb_rx_queues);
    const bool multi_rxq = w->nb_rx_queues > 1;
    const uint16_t txq = w->txbuf[0].queue_id;
    uint16_t rxq = rxq0;
    const uint16_t rx_burst = cfg.rx_burst, tx_burst = cfg.tx_burst;
    const uint16_t nb_lanes = w->nb_tx_lanes;
    const bool accumulate = cfg.tx_mode == TxMode::Accumulate;
    const bool db_flush = cfg.db_wqes != 0;
    const bool nf_on = w->nf != nullptr;
    const bool sn_check = cfg.rx_sn_check;
    const uint32_t test_drop = w->drop_every;
    /* --rx-sn-check under esp_rr: which lane each SN must land on */
    const uint32_t lane_mask = cfg.doca_mode == DocaMode::EspRr && cfg.group_rx_queues() > 1 ? cfg.group_rx_queues() - 1 : 0;
    const uint32_t log_burst = static_cast<uint32_t>(__builtin_ctz(cfg.doca_group ? cfg.doca_group : 1));
    const bool header_work = g_sampler.kind == WorkKind::Header;
    const bool work_on = g_sampler.enabled();
    const SwapMode swap = cfg.swap;
    const uint64_t drain_tsc = (st->tsc_hz + 999999ULL) / 1000000ULL * cfg.tx_drain_us;
    /* --sn-recovery: SN-indexed placement on this lane (snrec.hpp); --test-rx-loss / --test-stall-us */
    const bool snr_on = w->snr.on;
    /* --sn-idle-pad-us (R2): an idle tick on the drain timer, in either TX mode */
    const bool r2_on = snr_on && w->snr.idle_pad_ticks != 0;
    const bool rxloss_on = w->rxloss_on;
    const bool stall_on = w->stall_on;
    const uint64_t stall_tsc = st->tsc_hz / 1000000ULL * cfg.test_stall_us;
    const uint64_t stall_every_tsc = st->tsc_hz / 1000ULL * cfg.test_stall_every_ms;
    struct rte_mbuf *pkts[MAX_BURST];
    uint64_t sn_pos[MAX_BURST];

    /* Keep this exact wording: the TRex harness waits for it. */
    APP_LOG_INFO("entering main loop on lcore %u (worker %u, port %u, queue %u)",
                 lcore_id, w->worker_idx, port, rxq0);

    uint64_t prev_drain = rte_rdtsc();
    s.loop_start_tsc = prev_drain;
    w->stall_next_tsc = prev_drain + stall_every_tsc;
    uint64_t t_prev = prev_drain;
    bool prev_busy = false;

    while (!st->force_quit) {
        /* One TSC read per pass: the cycles since the previous read belong to
         * the previous pass, busy if it handled packets, wasted if it polled
         * nothing. */
        const uint64_t t0 = rte_rdtsc();
        if (prev_busy)
            s.cycles_used += t0 - t_prev;
        else
            s.cycles_wasted += t0 - t_prev;
        t_prev = t0;

        lane_epoch_tick(w, t0);
        if (unlikely(stall_on) && t0 >= w->stall_next_tsc)
            test_stall(w, stall_tsc, stall_every_tsc);

        if ((accumulate || db_flush || r2_on) && unlikely(t0 - prev_drain > drain_tsc)) {
            if (!accumulate) {
                /* nothing buffered in immediate mode */
            } else if (snr_on) {
                sn_flush(w->snr, s, port, w->txbuf[0], t0);
            } else if (likely(nb_lanes == 1)) {
                flush_txbuf(w, w->txbuf[0]);
            } else {
                for (uint16_t l = 0; l < nb_lanes; l++)
                    flush_lane(w, w->txbuf[l]);
            }
            /* R2: a lane idle for long enough pads up to the group's frontier. Before the
             * --db-wqes flush below, which then rings for the empty slots too. */
            if (unlikely(r2_on))
                sn_idle_tick(w->snr, s, port, w->txbuf[0], s.rx_pkts, t0);
            if (unlikely(db_flush)) {
                /* --db-wqes: the PMD rings a lane's doorbell only every so
                 * many WQEs, so the last ones of a burst of traffic wait. A
                 * lane that posted nothing since the previous tick gets a
                 * burst of no packets, which makes the PMD ring for them. */
                for (uint16_t l = 0; l < nb_lanes; l++) {
                    WorkerCtx::TxBuf &b = w->txbuf[l];
                    const uint64_t sent = nb_lanes == 1 ? s.tx_pkts : b.tx_pkts;
                    if (sent == b.db_seen)
                        rte_eth_tx_burst(port, b.queue_id, pkts, 0);
                    b.db_seen = sent;
                }
            }
            prev_drain = t0;
        }

        uint16_t nb_rx = rte_eth_rx_burst(port, rxq, pkts, rx_burst);
        if (unlikely(multi_rxq))
            rxq = static_cast<uint16_t>(rxq + 1 == rxq_end ? rxq0 : rxq + 1);
        prev_busy = nb_rx != 0;
        if (nb_rx == 0)
            continue;
        s.rx_bursts++;
        s.rx_pkts += nb_rx;
        if (nb_rx == rx_burst)
            s.rx_full_bursts++;
        if (unlikely(rxloss_on)) {
            nb_rx = test_rx_loss(w, cfg, pkts, nb_rx);
            if (nb_rx == 0)
                continue;
        }

        if (unlikely(sn_check))
            rx_sn_scan(w, pkts, nb_rx, cfg.nf_spi_base, lane_mask, log_burst);
        /* Dropped packets (--nf-miss drop, --test-drop-every) leave nullptr holes
         * (tx_send_holes). */
        uint16_t holes = process_burst(w, pkts, nb_rx, nf_on, work_on, header_work, swap);
        if (unlikely(test_drop))
            holes = static_cast<uint16_t>(holes + drop_every(w, pkts, nb_rx, test_drop));

        if (unlikely(nb_lanes != 1)) {
            /* One lcore, several TX queues (mu_sq lanes): deal the packets to
             * the lanes in turn, packet i of the stream to lane i % nb_lanes,
             * as round-robin steering to one core per lane would. Each lane
             * has its own buffer and gets its own rte_eth_tx_burst calls. */
            uint16_t lane = w->next_lane;
            for (uint16_t i = 0; i < nb_rx; i++) {
                WorkerCtx::TxBuf &b = w->txbuf[lane];
                b.m[b.len++] = pkts[i];
                if (accumulate && b.len == tx_burst)
                    flush_lane(w, b);
                lane = static_cast<uint16_t>((lane + 1) & (nb_lanes - 1));
            }
            w->next_lane = lane;
            if (!accumulate)
                for (uint16_t l = 0; l < nb_lanes; l++)
                    flush_lane(w, w->txbuf[l]);
        } else if (snr_on) {
            /* Each packet at its SN's position on the lane; gaps become empty slots. */
            sn_classify(w->snr, s, pkts, nb_rx, sn_pos);
            sn_place(w->snr, s, port, w->txbuf[0], pkts, sn_pos, nb_rx, accumulate, tx_burst, t0);
        } else if (!accumulate) {
            /* nb_rx <= rx_burst <= tx_burst: one call, at most one group. */
            if (unlikely(holes))
                tx_send_holes(w, txq, pkts, nb_rx);
            else
                tx_send(w, txq, pkts, nb_rx);
        } else {
            WorkerCtx::TxBuf &b = w->txbuf[0];
            uint16_t len = b.len;
            if (len == 0 && nb_rx == tx_burst) {
                /* A whole TX burst with nothing buffered: send it as it is. */
                if (unlikely(holes))
                    tx_send_holes(w, txq, pkts, nb_rx);
                else
                    tx_send(w, txq, pkts, nb_rx);
            } else {
                /* b.holes: the buffer may hold drops (kept until it is sent). */
                b.holes = b.holes || holes != 0;
                for (uint16_t i = 0; i < nb_rx;) {
                    const uint16_t n = RTE_MIN(static_cast<uint16_t>(nb_rx - i), static_cast<uint16_t>(tx_burst - len));
                    memcpy(&b.m[len], &pkts[i], n * sizeof(pkts[0]));
                    len = static_cast<uint16_t>(len + n);
                    i = static_cast<uint16_t>(i + n);
                    if (len == tx_burst) {
                        if (unlikely(b.holes))
                            tx_send_holes(w, txq, b.m, len);
                        else
                            tx_send(w, txq, b.m, len);
                        len = 0;
                        b.holes = holes != 0;
                    }
                }
                b.len = len;
                if (len == 0)
                    b.holes = false;
            }
        }
    }

    /* Do not transmit after the stop request: just release what is buffered. */
    for (uint16_t l = 0; l < nb_lanes; l++) {
        for (uint16_t i = 0; i < w->txbuf[l].len; i++)
            rte_pktmbuf_free(w->txbuf[l].m[i]);
        w->txbuf[l].len = 0;
    }
    APP_LOG_INFO("lcore %u leaving main loop: rx=%lu tx=%lu drops=%lu", lcore_id,
                 static_cast<unsigned long>(s.rx_pkts), static_cast<unsigned long>(s.tx_pkts),
                 static_cast<unsigned long>(s.tx_drops));
    if (sn_check)
        APP_LOG_INFO("lcore %u (group %u, lane %u) received per SA: SPI 0x%x %lu, 0x%x %lu, 0x%x %lu, 0x%x %lu; "
                     "on the wrong lane %lu, reordered on arrival %lu",
                     lcore_id, w->musq_group, w->lane_in_group, cfg.nf_spi_base, static_cast<unsigned long>(w->rx_spi_pkts[0]),
                     cfg.nf_spi_base + 1, static_cast<unsigned long>(w->rx_spi_pkts[1]), cfg.nf_spi_base + 2,
                     static_cast<unsigned long>(w->rx_spi_pkts[2]), cfg.nf_spi_base + 3,
                     static_cast<unsigned long>(w->rx_spi_pkts[3]), static_cast<unsigned long>(s.rx_steer_miss),
                     static_cast<unsigned long>(s.rx_sn_reorder));
    return 0;
}
