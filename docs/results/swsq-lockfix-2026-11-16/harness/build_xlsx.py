#!/usr/bin/env python3
"""Workbook and plots of the SW-SQ lock-stress campaign (lockstress.py): docs/results/swsq-lock-2026-11-16.xlsx,
plot.png (lock busy vs contenders per lock) and plot-detail.png (busy vs attempts/s, max lossless, sw-mu cycles,
stranding probability, RTT).

Measured numbers only, as plain values (no LibreOffice on the hosts); native Excel scatter charts on the tables'
cells, every line with its own marker symbol (CLAUDE.md), the same in the PNGs. Busiest-lane cycles come from the raw
DUT CSVs over the verdict's steady windows.
"""
import csv
import math
import os
import sys
from collections import defaultdict

import matplotlib

matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart.marker import Marker  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RES = os.path.dirname(ROOT)
sys.path.insert(0, os.path.join(RES, 'trace-nat-2026-11-07', 'harness'))
import build_xlsx as B  # noqa: E402  (cell, table, chart helpers of trace-nat)

OUT = os.path.join(RES, 'swsq-lockfix-2026-11-16.xlsx')
PNG = os.path.join(ROOT, 'plot.png')
PNG_DETAIL = os.path.join(ROOT, 'plot-detail.png')
MARKS = [('circle', 'o'), ('square', 's'), ('diamond', 'D'), ('triangle', '^'), ('x', 'X'), ('star', '*'),
         ('plus', 'P'), ('dash', 'v'), ('dot', 'h')]  # the 9 distinct Excel marker symbols
PALETTE = ['2A78D6', 'EB6834', '1BAF7A', '7D4FB8', '9C3A12', '163F73', 'C2185B', '5F5E5A', 'B8860B']


def rows_of(name):
    p = os.path.join(ROOT, name)
    if not os.path.exists(p):
        return []
    with open(p) as f:
        return [{k: B.num(v) for k, v in r.items()} for r in csv.DictReader(f)]


def truth(v):
    return v in (True, 'True', 'yes')


def busiest(tag):
    """Over the verdict's steady windows: the busiest lane's (most RX) busy %, busy cycles per packet, RX burst."""
    win, secs = defaultdict(lambda: defaultdict(dict)), {}
    path = os.path.join(ROOT, 'raw', f'dut_{tag}.csv')
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        for x in csv.reader(f):
            if len(x) != 11 or x[4] != '0':
                continue
            w = int(x[1])
            secs[w] = float(x[3])
            win[w][(x[5], x[6])][x[7]] = int(x[9])
    off = {w: win[w][('summary', 'port0')].get('offered_pps', 0) / secs[w] for w in win}
    top = max(off.values()) if off else 0
    plat = [w for w in sorted(win) if top and off[w] >= 0.98 * top]
    plat = plat[1:-1] if len(plat) >= 4 else plat
    cores = sorted({i for w in win for s, i in win[w] if s == 'core'})
    if not cores:
        return {}
    get = lambda c, m: sum(win[w][('core', c)].get(m, 0) for w in plat)  # noqa: E731
    c = max(cores, key=lambda i: get(i, 'rx_packets'))
    rx = get(c, 'rx_packets') or 1
    used, wasted = get(c, 'cycles_used'), get(c, 'cycles_wasted')
    return dict(busiest_cpu=100 * used / ((used + wasted) or 1), busiest_cyc=used / rx,
                busiest_burst=rx / (get(c, 'rx_bursts') or 1))


def wilson(k, n, z=1.96):
    if not n:
        return None, None, None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return p, max(0.0, c - h), min(1.0, c + h)


def add(ch, ws, xcol, ycol, r1, r2, title, i, dash=None):
    xm, _ = MARKS[i % len(MARKS)]
    color = PALETTE[i % len(PALETTE)]
    s = B.Series(B.Reference(ws, min_col=ycol, min_row=r1, max_row=r2),
                 B.Reference(ws, min_col=xcol, min_row=r1, max_row=r2), title=title)
    s.smooth = False
    s.graphicalProperties = B.GraphicalProperties(ln=B.LineProperties(solidFill=color, w=19050, prstDash=dash))
    s.marker = Marker(symbol=xm, size=8)
    s.marker.graphicalProperties = B.GraphicalProperties(solidFill=color, ln=B.LineProperties(solidFill=color))
    ch.series.append(s)


def mpl(ax, xs, ys, label, i, **kw):
    ax.plot(xs, ys, marker=MARKS[i % len(MARKS)][1], color='#' + PALETTE[i % len(PALETTE)], lw=1.6, ms=6,
            label=label, **kw)


def tidy(ax, xl, yl, logx=False):
    ax.set_xlabel(xl)
    ax.set_ylabel(yl)
    if logx:
        ax.set_xscale('log')
    ax.grid(True, color='#E1E0D9', lw=0.6)
    for s in ('top', 'right'):
        ax.spines[s].set_visible(False)


def main():
    runs = [r for r in rows_of('runs.csv') if r['block'] != 'smoke']
    for r in runs:
        r.update(busiest(r['tag']))
        r['db_attempts_per_lock'] = (r.get('db_attempts_per_s') or 0) / (r['G'] or 1)  # contention is per lock
    pts = {p['point']: p for p in rows_of('points.csv')}
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    ws.column_dimensions['A'].width = 140
    for i, t in enumerate([
        'SW-SQ lock stress WITH the missed-doorbell fix (2026-11-16, docs/results/swsq-lockfix-2026-11-16, harness lockstress.py; finding 46). Same test as swsq-lock-2026-11-16 (finding 45).',
        'Lock = one try-lock word per shared SQ (sq->lock), taken by every send pass twice: the completion poll and '
        'the doorbell. db_busy_frac = doorbell attempts that found it held / all doorbell attempts (rings + busy + '
        'silent wins with nothing to announce); comp_busy_frac likewise for completion polls.',
        '8 DUT lcores; stride unless "c" (claims); mu_sq at the same layout is the lock-free control. 128 B at the '
        'application, ESP decapped by the DUT NIC, --work header 0 us, --txd 4096 slots per lane, --rxd 2048.',
        'Pass: steady windows without TX refusals, RX misses or NIC buffer discards, offered >= 98 % of the target. '
        'Clean (L4): no TX refusal and no RX loss over the whole run.'], 1):
        B.cell(ws, i, 1, t, wrap=True)
    pngs = {}

    # L1: fixed rates, busy fraction and sw-mu cycles vs contenders
    l1 = [r for r in runs if r['block'] == 'L1' and r['phase'] == 'fixed']
    ws = wb.create_sheet('L1 contenders')
    cols = [('Contenders per lock (N)', 'N', None), ('Rate, Mpps', 'target_mpps', '0.0'),
            ('Pass', 'pass', None), ('Forwarded', 'forwarded_mpps', '0.00'),
            ('Doorbell busy frac', 'db_busy_frac', '0.000'), ('Completion busy frac', 'comp_busy_frac', '0.000'),
            ('Lock attempts per pkt', 'lock_attempts_per_pkt', '0.000'), ('Doorbell attempts/s', 'db_attempts_per_s',
                                                                           '0'),
            ('Busiest lane cycles/pkt', 'busiest_cyc', '0.0'), ('mu_sq same layout, cycles/pkt', 'mu_cyc', '0.0'),
            ('sw - mu cycles/pkt', 'delta_cyc', '0.0'), ('Busiest lane CPU %', 'busiest_cpu', '0.0'),
            ('RX burst', 'busiest_burst', '0.0'), ('Stranded', 'stranded', None)]
    rates = sorted({r['target_mpps'] for r in l1})
    r0 = 1
    ch1 = B.chart('Doorbell lock busy vs contenders per lock (stride, accumulate)', 'contenders per lock (N)',
                  'doorbell attempts finding the lock held')
    ch4 = B.chart('Busiest lane: sw-sq minus mu_sq cycles per packet', 'contenders per lock (N)', 'cycles / packet')
    fig1, axs1 = plt.subplots(1, 2, figsize=(14, 5.2))
    for i, rate in enumerate(rates):
        rows = []
        for N in (2, 4, 8):
            sw = next((r for r in l1 if r['kind'] == 'swsq' and truth(r['stride']) and r['N'] == N
                       and r['target_mpps'] == rate), None)
            mu = next((r for r in l1 if r['kind'] == 'musq' and r['N'] == N and r['target_mpps'] == rate), None)
            if sw:
                row = dict(sw, mu_cyc=mu.get('busiest_cyc') if mu else None)
                row['delta_cyc'] = (row['busiest_cyc'] - row['mu_cyc']) if row.get('mu_cyc') and row.get(
                    'busiest_cyc') else None
                rows.append(row)
        if not rows:
            continue
        idx, a, b = B.table(ws, r0, cols, rows, title=f'{rate:g} Mpps')
        add(ch1, ws, idx['N'], idx['db_busy_frac'], a, b, f'{rate:g} Mpps', i)
        add(ch4, ws, idx['N'], idx['delta_cyc'], a, b, f'{rate:g} Mpps', i)
        mpl(axs1[0], [r['N'] for r in rows], [r['db_busy_frac'] for r in rows], f'doorbell, {rate:g} Mpps', i)
        mpl(axs1[1], [r['N'] for r in rows], [r['comp_busy_frac'] for r in rows], f'completion, {rate:g} Mpps', i)
        r0 = b + 3
    claims = [r for r in l1 if r['kind'] == 'swsq' and not truth(r['stride'])]
    if claims:
        idx, a, b = B.table(ws, r0, cols, claims, title='Claims placement, 1x8')
        r0 = b + 3
    ch1.x_axis.scaling.min, ch1.x_axis.scaling.max = 1, 9
    ch4.x_axis.scaling.min, ch4.x_axis.scaling.max = 1, 9
    ws.add_chart(ch1, f'Q1')
    ws.add_chart(ch4, f'Q26')
    for ax, t in zip(axs1, ('Doorbell attempts finding the lock held', 'Completion polls finding the lock held')):
        tidy(ax, 'contenders per lock (N; 8 cores: 4x2, 2x4, 1x8)', t)
        ax.set_xticks([2, 4, 8])
        ax.set_ylim(bottom=0)
        ax.legend(fontsize=8, frameon=False)
    fig1.suptitle('SW-SQ lock: busy fraction against contenders per lock (stride, tx-mode accumulate)', fontsize=10)
    fig1.tight_layout()
    fig1.savefig(PNG, dpi=150)
    plt.close(fig1)

    # Points: max lossless
    ws = wb.create_sheet('Maxima')
    pcols = [('Case', 'case', None), ('Block', 'block', None), ('Max lossless, Mpps', 'max_mpps', '0.00'),
             ('Generator-bound', 'generator_bound', None), ('First fail', 'first_fail_mpps', '0.00'),
             ('Its limit', 'first_fail_limit', None), ('CPU per core', 'cpu_per_core', None),
             ('Doorbell busy', 'db_busy_frac', '0.000'), ('Completion busy', 'comp_busy_frac', '0.000'),
             ('Lock attempts / pkt', 'lock_attempts_per_pkt', '0.000'), ('RX burst', 'avg_rx_burst', '0.0'),
             ('Runs', 'runs', None), ('Isolated', 'isolated_failures', None)]
    plist = list(pts.values())
    B.table(ws, 1, pcols, plist)
    # max vs contenders (L1)
    mx_rows = []
    for N in (2, 4, 8):
        G = 8 // N
        mx_rows.append(dict(N=N, sw=pts.get(f'swsq{G}x{N}s-acc', {}).get('max_mpps'),
                            mu=pts.get(f'musq{G}x{N}-acc', {}).get('max_mpps'),
                            cl=pts.get(f'swsq{G}x{N}c-acc', {}).get('max_mpps')))
    idx, a, b = B.table(ws, len(plist) + 4, [('Contenders per lock', 'N', None), ('SW-SQ stride', 'sw', '0.00'),
                                             ('mu_sq', 'mu', '0.00'), ('SW-SQ claims', 'cl', '0.00')], mx_rows,
                        title='L1 max lossless vs contenders (8 cores)')
    ch3 = B.chart('Max lossless vs contenders per lock (8 cores)', 'contenders per lock (N)', 'Mpps')
    for i, (k, t) in enumerate((('sw', 'SW-SQ stride'), ('mu', 'mu_sq'), ('cl', 'SW-SQ claims'))):
        add(ch3, ws, idx['N'], idx[k], a, b, t, i)
    ws.add_chart(ch3, 'P1')

    # L2/L3 + all swsq runs: busy fraction vs attempts/s
    ws = wb.create_sheet('Busy vs attempts')
    swr = [r for r in runs if r['kind'] == 'swsq' and r['block'] in ('L1', 'L2', 'L3')]
    groups = defaultdict(list)
    for r in swr:
        groups[r['case']].append(r)
    ch2 = B.chart('Doorbell busy vs doorbell attempts per lock per second (all SW-SQ runs of L1-L3)',
                  'doorbell attempts per lock per second', 'busy fraction')
    r0 = 1
    acols = [('Doorbell attempts/s per lock', 'db_attempts_per_lock', '0'), ('Doorbell busy', 'db_busy_frac', '0.000'),
             ('Completion attempts/s', 'comp_attempts_per_s', '0'), ('Completion busy', 'comp_busy_frac', '0.000'),
             ('Rate', 'target_mpps', '0.00'), ('Pass', 'pass', None), ('Attempts/pkt', 'lock_attempts_per_pkt',
                                                                         '0.000'),
             ('RX burst', 'avg_rx_burst', '0.0'), ('Block', 'block', None)]
    fig2, axs2 = plt.subplots(2, 3, figsize=(18, 10))
    for i, (case, rr) in enumerate(sorted(groups.items())):
        rr = sorted(rr, key=lambda r: r['db_attempts_per_lock'] or 0)
        idx, a, b = B.table(ws, r0, acols, rr, title=case)
        add(ch2, ws, idx['db_attempts_per_lock'], idx['db_busy_frac'], a, b, case, i)
        axs2[0][0].plot([r['db_attempts_per_lock'] / 1e6 for r in rr], [r['db_busy_frac'] for r in rr],
                        MARKS[i % len(MARKS)][1], color='#' + PALETTE[i % len(PALETTE)], ms=5, label=case)
        r0 = b + 3
    ws.add_chart(ch2, 'L1')
    tidy(axs2[0][0], 'doorbell attempts per lock, millions per second', 'doorbell busy fraction')
    axs2[0][0].set_ylim(bottom=0)
    axs2[0][0].legend(fontsize=7, frameon=False)
    axs2[0][0].set_title('Busy fraction vs attempt rate (L1-L3)', fontsize=9)

    # max lossless vs contenders, PNG
    ax = axs2[0][1]
    for i, (k, t) in enumerate((('sw', 'SW-SQ stride'), ('mu', 'mu_sq'), ('cl', 'SW-SQ claims'))):
        xs = [r['N'] for r in mx_rows if r[k] is not None]
        mpl(ax, xs, [r[k] for r in mx_rows if r[k] is not None], t, i)
    tidy(ax, 'contenders per lock (N; 8 cores)', 'max lossless, Mpps')
    ax.set_xticks([2, 4, 8])
    ax.set_ylim(bottom=0)
    ax.legend(fontsize=8, frameon=False)
    ax.set_title('L1: max lossless vs contenders', fontsize=9)

    # sw - mu cycles, PNG
    ax = axs2[0][2]
    for i, rate in enumerate(rates):
        xs, ys = [], []
        for N in (2, 4, 8):
            sw = next((r for r in l1 if r['kind'] == 'swsq' and truth(r['stride']) and r['N'] == N
                       and r['target_mpps'] == rate), None)
            mu = next((r for r in l1 if r['kind'] == 'musq' and r['N'] == N and r['target_mpps'] == rate), None)
            if sw and mu and sw.get('busiest_cyc') and mu.get('busiest_cyc'):
                xs.append(N)
                ys.append(sw['busiest_cyc'] - mu['busiest_cyc'])
        if xs:
            mpl(ax, xs, ys, f'{rate:g} Mpps', i)
    tidy(ax, 'contenders per lock (N)', 'sw-sq - mu_sq busy cycles per packet (busiest lane)')
    ax.set_xticks([2, 4, 8])
    ax.axhline(0, color='#898781', lw=0.8)
    ax.legend(fontsize=8, frameon=False)
    ax.set_title('L1: the sharing cost per packet', fontsize=9)

    # L2: tx-mode / rate
    l2 = [r for r in runs if r['block'] == 'L2' and r['phase'] == 'fixed']
    ws = wb.create_sheet('L2 tx-mode')
    r0 = 1
    ax = axs2[1][0]
    ch_l2 = B.chart('L2 (1x8): busiest lane busy cycles per packet vs offered', 'offered, Mpps', 'cycles / packet')
    for i, case in enumerate(sorted({r['case'] for r in l2})):
        rr = sorted([r for r in l2 if r['case'] == case], key=lambda r: r['target_mpps'])
        idx, a, b = B.table(ws, r0, acols + [('Busiest cycles/pkt', 'busiest_cyc', '0.0')], rr, title=case)
        add(ch_l2, ws, idx['target_mpps'], idx['busiest_cyc'], a, b, case, i)
        r0 = b + 3
        if case.startswith('swsq'):
            mpl(ax, [r['target_mpps'] for r in rr], [r['db_busy_frac'] for r in rr], f'{case} doorbell', i)
            mpl(ax, [r['target_mpps'] for r in rr], [r['comp_busy_frac'] for r in rr], f'{case} completion', i + 4,
                ls='--')
    ws.add_chart(ch_l2, 'M1')
    tidy(ax, 'offered, Mpps', 'busy fraction')
    ax.set_ylim(bottom=0)
    ax.legend(fontsize=7, frameon=False)
    ax.set_title('L2: swsq1x8s, tx-mode immediate vs accumulate', fontsize=9)

    # L4: stranding probability
    l4 = [r for r in runs if r['block'] == 'L4']
    ws = wb.create_sheet('L4 stranding')
    srows = []
    for case in sorted({r['case'] for r in l4}):
        rr = [r for r in l4 if r['case'] == case]
        clean = [r for r in rr if truth(r['clean'])]
        k = sum(1 for r in clean if (r['stranded'] or 0) > 0)
        p, lo, hi = wilson(k, len(clean))
        st = sorted(r['stranded'] for r in clean if (r['stranded'] or 0) > 0)
        srows.append(dict(case=case, rate=rr[0]['target_mpps'], runs=len(rr), clean=len(clean), stranding=k, p=p,
                          lo=lo, hi=hi, strand_list=' '.join(map(str, st)),
                          db_busy=sum(r['db_busy_frac'] for r in rr) / len(rr),
                          comp_busy=sum(r['comp_busy_frac'] for r in rr) / len(rr)))
    for j, srow in enumerate(srows, 1):
        srow['idx'] = j
    idx4, a4, b4 = B.table(ws, 1, [('#', 'idx', None), ('Case', 'case', None), ('Rate, Mpps', 'rate', '0.0'), ('Runs', 'runs', None),
                    ('Clean runs', 'clean', None), ('Clean runs stranding', 'stranding', None),
                    ('P(strand | clean)', 'p', '0.000'), ('95 % low', 'lo', '0.000'), ('95 % high', 'hi', '0.000'),
                    ('Stranded counts', 'strand_list', None), ('Doorbell busy', 'db_busy', '0.000'),
                    ('Completion busy', 'comp_busy', '0.000')], srows)
    if srows:
        ch_l4 = B.chart('L4: P(stranded > 0 | clean run) per case (# as in the table)', 'case #', 'probability')
        for k, key in enumerate(('p', 'lo', 'hi')):
            add(ch_l4, ws, idx4['idx'], idx4[key], a4, b4, {'p': 'estimate', 'lo': '95 % low', 'hi': '95 % high'}[key],
                k, dash=None if key == 'p' else 'dash')
        ch_l4.y_axis.scaling.max = 1
        ws.add_chart(ch_l4, 'A10')
    ax = axs2[1][1]
    for i, s in enumerate(srows):
        if s['p'] is None:
            continue
        ax.errorbar([i], [s['p']], yerr=[[s['p'] - s['lo']], [s['hi'] - s['p']]], fmt=MARKS[i % len(MARKS)][1],
                    color='#' + PALETTE[i % len(PALETTE)], ms=7, capsize=4, label=f"{s['case']} ({s['stranding']}/"
                                                                                   f"{s['clean']})")
    ax.set_xticks(range(len(srows)))
    ax.set_xticklabels([s['case'] for s in srows], fontsize=7, rotation=15)
    tidy(ax, '', 'P(stranded > 0 | clean run), 95 % Wilson')
    ax.set_ylim(0, 1)
    ax.legend(fontsize=7, frameon=False)
    ax.set_title('L4: missed doorbells at the end of a run', fontsize=9)

    # L5: RTT
    l5 = [r for r in runs if r['block'] == 'L5']
    ws = wb.create_sheet('L5 latency')
    r0 = 1
    ax = axs2[1][2]
    rtt_cols = [('Rate, Mpps', 'target_mpps', '0.0'), ('Samples', 'rtt_samples', '0'), ('p50 us', 'rtt_p50', '0'),
                ('p99 us', 'rtt_p99', '0'), ('p99.9 us', 'rtt_p99.9', '0'), ('p99.99 us', 'rtt_p99.99', '0'),
                ('Max us', 'rtt_max', '0'), ('Doorbell busy', 'db_busy_frac', '0.000'), ('Pass', 'pass', None),
                ('Requester lost', 'req_lost', None)]
    l5agg = {}
    for i, case in enumerate(sorted({r['case'] for r in l5})):
        rr = sorted([r for r in l5 if r['case'] == case], key=lambda r: (r['target_mpps'], r['tag']))
        idx, a, b = B.table(ws, r0, rtt_cols, rr, title=case)
        r0 = b + 3
        by = defaultdict(list)
        for r in rr:
            by[r['target_mpps']].append(r)
        xs = sorted(by)
        mpl(ax, xs, [max(r['rtt_p99.9'] or 0 for r in by[x]) for x in xs], f'{case} p99.9', i)
        mpl(ax, xs, [max(r['rtt_max'] or 0 for r in by[x]) for x in xs], f'{case} max', i + 3, ls='--')
        l5agg[case] = [dict(rate=x, p999=max(r['rtt_p99.9'] or 0 for r in by[x]), mx=max(r['rtt_max'] or 0 for r in by[x]))
                       for x in xs]
    if l5agg:
        ch_l5 = B.chart('L5: RTT p99.9 and max vs offered (worse of 2 runs)', 'offered, Mpps', 'RTT, us', logx=True)
        for i, (case, agg) in enumerate(sorted(l5agg.items())):
            idx, a, b = B.table(ws, r0, [('Rate, Mpps', 'rate', '0.0'), ('p99.9 us', 'p999', '0'), ('Max us', 'mx', '0')],
                                agg, title=f'{case}: worse of 2 runs')
            add(ch_l5, ws, idx['rate'], idx['p999'], a, b, f'{case} p99.9', i)
            add(ch_l5, ws, idx['rate'], idx['mx'], a, b, f'{case} max', i + 3, dash='dash')
            r0 = b + 3
        ws.add_chart(ch_l5, 'M1')
    tidy(ax, 'offered, Mpps', 'RTT, us (worse of 2 runs)', logx=True)
    ax.set_ylim(bottom=0)
    ax.legend(fontsize=7, frameon=False)
    ax.set_title('L5: latency tail, tx-mode immediate', fontsize=9)
    fig2.tight_layout()
    fig2.savefig(PNG_DETAIL, dpi=130)
    plt.close(fig2)

    ws = wb.create_sheet('Runs')
    keys = list(runs[0]) if runs else []
    B.table(ws, 1, [(k, k, None) for k in keys], runs)
    wb.save(OUT)
    print(OUT, PNG, PNG_DETAIL, sep='\n')
    for p in plist:
        print(f"{p['case']:24s} {p['block']} max {p['max_mpps']} ({p['first_fail_limit']} at {p['first_fail_mpps']}) "
              f"db {p['db_busy_frac']} comp {p['comp_busy_frac']}")
    for s in srows:
        print(f"L4 {s['case']:22s} {s['stranding']}/{s['clean']} clean runs stranded (of {s['runs']}), p {s['p']}")


if __name__ == '__main__':
    main()
