#!/usr/bin/env python3
"""Workbook docs/results/same-app-2026-12-01.xlsx, plot.png and plot-detail.png from analyze_same.py's
analysis.json. Plain values, native charts on them, a unique marker per line."""
import csv
import json
import os
import subprocess
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart import BarChart, LineChart, Reference  # noqa: E402
from openpyxl.chart.marker import Marker  # noqa: E402
from openpyxl.styles import Font, PatternFill  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
XLSX = os.path.join(os.path.dirname(ROOT), 'same-app-2026-12-01.xlsx')
HEAD = PatternFill('solid', fgColor='E8EEF7')
STAGES = ['RX', 'app', 'NF', 'TX', 'other']
ST_COLOR = {'RX': '0e9aa7', 'app': '4b5563', 'NF': '15803d', 'TX': 'ea7a1e', 'other': 'a3a3a3'}
ST_HATCH = {'RX': '', 'app': '//', 'NF': '..', 'TX': 'xx', 'other': ''}
TXC = ['rest of the TX burst', 'completion pass', 'doorbell lock', 'done bitmap', 'tail claim']
TX_COLOR = ['2563eb', 'ea7a1e', '7c3aed', '15803d', 'be185d']
TX_HATCH = ['', '//', '..', '--', 'xx']
CASES = [('rss1', 'RSS, 1 core', '0e9aa7', '', 'o', 'circle'), ('musq1x2', 'mu_sq 1x2', '2563eb', '//', 's', 'square'),
         ('swsq1x2', 'sw-sq 1x2', 'ea7a1e', 'xx', '^', 'triangle')]
WORKS = [('w0', 'no work'), ('nat', 'NAT'), ('lb', 'LB')]


def table(ws, row, title, heads, data, width=17, first=30):
    ws.cell(row=row, column=1, value=title).font = Font(bold=True)
    row += 1
    for j, h in enumerate(heads, 1):
        c = ws.cell(row=row, column=j, value=h)
        c.font, c.fill = Font(bold=True), HEAD
        ws.column_dimensions[get_column_letter(j)].width = first if j == 1 else width
    r0 = row + 1
    for d in data:
        row += 1
        for j, v in enumerate(d, 1):
            ws.cell(row=row, column=j, value=round(v, 3) if isinstance(v, float) else v)
    return r0, row, row + 2


def mech_sheet(wb):
    """The TX side by mechanism (finding 73): harness/annotate_buckets.py --json wrote mechanisms.json from the
    recorded perf-annotate samples of the send routine and the completion pass."""
    path = os.path.join(ROOT, 'mechanisms.json')
    if not os.path.exists(path):
        return
    M = json.load(open(path))
    order, pts = M['order'], {(r['case'], r['work'], r['burst']): r for r in M['points']}
    ws = wb.create_sheet('TX by mechanism')
    ws.cell(row=1, column=1, value='The TX side at each maximum by mechanism (finding 73): the recorded samples of '
            'the send routine and the completion pass, each instruction mapped to its source line').font = Font(bold=True)
    ws.cell(row=2, column=1, value='Cycles a packet a core. Rows "sw: ..." exist only on the software-shared SQ. mu_sq '
            'without work at bursts of 32 and 64 has no profile (the sampled run lost its ring, finding 71).')
    cols = [(c, w, 32) for w in ('nat', 'lb', 'w0') for c in ('rss1', 'musq1x2', 'swsq1x2')]
    cols = [k for k in cols if k in pts and pts[k]['usable']]
    heads = ['mechanism'] + [f"{pts[k]['label']}, {pts[k]['work_label']}" for k in cols]
    rows = [(m,) + tuple(pts[k]['buckets'][m] for k in cols) for m in order]
    rows.append(('TX side, total',) + tuple(pts[k]['tx_total'] for k in cols))
    rows.append(('strict maximum, Mpps',) + tuple(pts[k]['max_mpps'] for k in cols))
    rows.append(('cycles a packet a core, all stages',) + tuple(pts[k]['cyc_core'] for k in cols))
    rows.append(('locked instructions a packet',) + tuple(pts[k]['lock_pkt'] for k in cols))
    rows.append(('loads answered "modified in another core", a packet',) + tuple(pts[k]['hitm_ld_pkt'] for k in cols))
    rows.append(('requests for ownership answered so, a packet',) + tuple(pts[k]['rfo_hitm_pkt'] for k in cols))
    _, _, nxt = table(ws, 4, 'Cycles a packet, burst 32', heads, rows, width=20, first=52)
    # the software-shared SQ per send pass, at the three bursts
    sw = [k for k in (('swsq1x2', w, b) for w in ('nat', 'w0') for b in (8, 32, 64)) if k in pts]
    shared = [m for m in order if m.startswith('sw') and 'gather' not in m and 'claim' not in m]
    plain = [m for m in order if m.startswith('sw') and m not in shared]
    heads = ['cycles a send pass'] + [f"{pts[k]['work_label']}, burst {k[2]}" for k in sw]
    rows = [(m,) + tuple(pts[k]['buckets'][m] * pts[k]['pkts_per_pass'] for k in sw) for m in shared]
    s0, s1, nxt = table(ws, nxt, 'sw-sq 1x2, the operations on the shared words: cycles a send pass',
                        heads, rows, width=20, first=52)
    rows = [('on the shared words, sum',) + tuple(sum(pts[k]['buckets'][m] for m in shared) * pts[k]['pkts_per_pass'] for k in sw),
            ('plain code of the sharing (claim, reap, gathering the bits)',) + tuple(sum(pts[k]['buckets'][m] for m in plain) * pts[k]['pkts_per_pass'] for k in sw),
            ('packets a send pass',) + tuple(pts[k]['pkts_per_pass'] for k in sw),
            ('locked instructions a send pass',) + tuple(pts[k]['lock_pkt'] * pts[k]['pkts_per_pass'] for k in sw),
            ('loads answered "modified in another core", a send pass',) + tuple(pts[k]['hitm_ld_pkt'] * pts[k]['pkts_per_pass'] for k in sw),
            ('on the shared words, cycles a packet',) + tuple(sum(pts[k]['buckets'][m] for m in shared) for k in sw),
            ('sw-sq - mu_sq, TX side, cycles a packet',) + tuple(
                (pts[k]['tx_total'] - pts[('musq1x2',) + k[1:]]['tx_total']) if pts[('musq1x2',) + k[1:]]['usable'] else None for k in sw)]
    _, _, nxt = table(ws, nxt, 'sw-sq 1x2, sums and counters a send pass', heads, rows, width=20, first=52)
    ch = BarChart()
    ch.type, ch.grouping, ch.overlap = 'col', 'stacked', 100
    ch.title, ch.y_axis.title = 'sw-sq 1x2: cycles a send pass on the shared words', 'cycles a send pass'
    for r in range(s0, s1 + 1):
        ch.add_data(Reference(ws, min_col=1, max_col=1 + len(sw), min_row=r, max_row=r), from_rows=True, titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=2, max_col=1 + len(sw), min_row=s0 - 1, max_row=s0 - 1))
    pal = ['15803d', '7c3aed', 'a78bfa', '2563eb', 'be185d', '9ca3af', 'ea7a1e', 'fdba74', 'b45309', '78350f']
    for s_, col in zip(ch.series, pal):
        s_.graphicalProperties.solidFill = col
    ch.height, ch.width = 11, 22
    ws.add_chart(ch, f'A{nxt + 1}')


def main():
    subprocess.run([sys.executable, os.path.join(HERE, 'analyze_same.py')], check=True)
    A = json.load(open(os.path.join(ROOT, 'analysis.json')))
    P, T = A['points'], A['table']
    by = {(r['case'], r['work'], r['burst']): r for r in P}
    main_rows = [r for r in T if r['burst'] == 32]
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    lines = ['The same app on RSS, a mu_sq group and a sw-sq group, 2026-12-01 (docs/results/same-app-2026-12-01, '
             'finding 71)',
             'One flow. The same source, loop (responder_loop), loop options and PMD library (MUSQ_BUILD=o3sn) in all '
             'three; only the NIC steering and the PMD\'s Tx queue layout differ. RSS: 1 core; mu_sq and sw-sq: one '
             'group of two lanes on two cores, the PMD reads the SN and places by it. 128 B, 1 packet per WQE.',
             'Strict maxima (3 of 3). A run with any response out of order fails: none was. Cycles a packet a core = '
             'TSC rate / packets a second a core; the stages are perf record shares at the maximum.']
    for i, ln in enumerate(lines, 1):
        ws.cell(row=i, column=1, value=ln)
    ws['A1'].font = Font(bold=True, size=12)
    r0, r1, nxt = table(ws, 5, 'Strict maxima, burst 32',
                        ['work', 'RSS 1 core Mpps', 'mu_sq 1x2 Mpps', 'sw-sq 1x2 Mpps', 'mu_sq / RSS, a flow',
                         'sw-sq / RSS, a flow', 'sw-sq / mu_sq', 'mu_sq / RSS, a core', 'sw-sq / RSS, a core'],
                        [(r['work_label'], r['rss'], r['musq'], r['swsq'], r['musq_over_rss'], r['swsq_over_rss'],
                          r['swsq_over_musq'], r['musq_core_over_rss'], r['swsq_core_over_rss']) for r in main_rows])
    ch = BarChart()
    ch.type, ch.title, ch.y_axis.title = 'col', 'Strict maximum, one flow, burst 32', 'Mpps'
    ch.add_data(Reference(ws, min_col=2, max_col=4, min_row=r0 - 1, max_row=r1), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=r0, max_row=r1))
    for s, (_, _, col, *_x) in zip(ch.series, CASES):
        s.graphicalProperties.solidFill = col
    ch.height, ch.width = 9, 18
    ws.add_chart(ch, 'L5')
    _, _, nxt = table(ws, nxt, 'Cycles a packet a core at the maximum, burst 32',
                      ['work', 'RSS', 'mu_sq', 'sw-sq', 'mu_sq - RSS', 'of it: RX', 'app', 'NF', 'TX',
                       'sw-sq - mu_sq', 'of it: RX', 'app', 'NF', 'TX'],
                      [(r['work_label'], r['rss_cyc'], r['musq_cyc'], r['swsq_cyc'], r['musq_minus_rss'],
                        r.get('ring_RX'), r.get('ring_app'), r.get('ring_NF'), r.get('ring_TX'), r['swsq_minus_musq'],
                        r.get('sync_RX'), r.get('sync_app'), r.get('sync_NF'), r.get('sync_TX')) for r in main_rows])
    _, _, nxt = table(ws, nxt, 'The app: its stage and the loop function itself, cycles a packet a core, burst 32',
                      ['work', 'app stage: RSS', 'mu_sq', 'sw-sq', 'responder_loop: RSS', 'mu_sq', 'sw-sq'],
                      [(r['work_label'], r.get('rss_app'), r.get('musq_app'), r.get('swsq_app'), r.get('rss_loop'),
                        r.get('musq_loop'), r.get('swsq_loop')) for r in main_rows])
    b0, b1, nxt = table(ws, nxt, 'The bursts: strict maxima, Mpps',
                        ['burst, work', 'RSS 1 core', 'mu_sq 1x2', 'sw-sq 1x2', 'mu_sq / RSS', 'sw-sq / RSS',
                         'sw-sq / mu_sq', 'mu_sq - RSS cycles', 'sw-sq - mu_sq cycles', 'RSS fails on', 'mu_sq fails on',
                         'sw-sq fails on'],
                        [(f"{r['burst']}, {r['work_label']}", r['rss'], r['musq'], r['swsq'], r['musq_over_rss'],
                          r['swsq_over_rss'], r['swsq_over_musq'], r['musq_minus_rss'], r['swsq_minus_musq'],
                          r['rss_fail'], r['musq_fail'], r['swsq_fail'])
                         for r in sorted(T, key=lambda r: (r['work'] != 'w0', r['work'], r['burst']))])
    # lines of Mpps against the burst, on their own sheet (plain cells, a marker per line)
    wl = wb.create_sheet('Bursts')
    for wi, (w, wlab) in enumerate((x for x in WORKS if x[0] != 'lb')):
        rows = [(b,) + tuple((by.get((n, w, b)) or {}).get('max_mpps') for n, *_ in CASES) for b in (8, 32, 64)]
        if not any(v is not None for r in rows for v in r[1:]):
            continue
        l0, l1, _ = table(wl, 1 + wi * 26, f'Strict maximum against the burst, {wlab}',
                          ['burst'] + [c[1] for c in CASES], rows, first=10)
        lc = LineChart()
        lc.title, lc.y_axis.title, lc.x_axis.title = f'{wlab}: Mpps against the burst', 'Mpps', 'RX and TX burst'
        lc.add_data(Reference(wl, min_col=2, max_col=4, min_row=l0 - 1, max_row=l1), titles_from_data=True)
        lc.set_categories(Reference(wl, min_col=1, min_row=l0, max_row=l1))
        for s, (_, _, col, _h, _m, sym) in zip(lc.series, CASES):
            s.marker = Marker(symbol=sym, size=8)
            s.marker.graphicalProperties.solidFill = col
            s.graphicalProperties.line.solidFill = col
        lc.height, lc.width = 9, 16
        wl.add_chart(lc, f'G{1 + wi * 26}')
    wm = wb.create_sheet('Maxima')
    cols = ([('label', 'case'), ('work_label', 'work'), ('burst', 'burst'), ('max_mpps', 'strict maximum Mpps'),
             ('finding70', 'finding 70, the same case'), ('mpps_per_core', 'Mpps a core'),
             ('cyc_core', 'cycles a packet a core'), ('cyc_pkt', 'busy cycles a packet (app)'), ('busy', 'busy %'),
             ('first_fail', 'one step up fails on'), ('order', 'order (a gate)')]
            + [(f'st_{k}', f'{k} cycles a packet') for k in STAGES]
            + [('loop_cyc', 'responder_loop'), ('sn_rx_cyc', 'the PMD\'s SN read (RX)'),
               ('sn_tx_cyc', 'the PMD\'s placement (TX)')]
            + [(f'tx_{k}', f'TX: {k}') for k in TXC]
            + [(f'{k}_pkt', f'{k} / pkt') for k in ('lock_ld', 'rfo_hitm', 'pf_hitm', 'hitm_ld', 'rd_hitm', 'gave_m_inv')]
            + [('pkts_per_rx_burst', 'pkts / RX burst'), ('rtt_p50', 'RTT p50 us'), ('rtt_p99', 'RTT p99 us'),
               ('lost_whole_run', 'RX lost over a whole run, worst'), ('runs', 'runs')])
    table(wm, 1, 'Every maximum', [h for _, h in cols], [tuple(r.get(k) for k, _ in cols) for r in P])
    wt = wb.create_sheet('Table')
    keys = [k for k in T[0] if k != 'work'] if T else []
    table(wt, 1, 'Per burst and work: the three cases side by side', keys, [tuple(r.get(k) for k in keys) for r in T])
    runs = list(csv.DictReader(open(os.path.join(ROOT, 'runs.csv'))))
    wr = wb.create_sheet('Runs')
    heads = list(runs[0].keys())
    for j, h in enumerate(heads, 1):
        wr.cell(row=1, column=j, value=h).font = Font(bold=True)
    for i, r in enumerate(runs, 2):
        for j, h in enumerate(heads, 1):
            v = r[h]
            if h not in ('time', 'tag', 'id', 'pf') and v not in ('', 'True', 'False'):
                try:
                    v = float(v)
                except ValueError:
                    pass
            wr.cell(row=i, column=j, value=v)
    wr.freeze_panes = 'A2'
    mech_sheet(wb)
    wb.save(XLSX)
    print(XLSX)

    # ---- plot.png: maxima, per core, stages (burst 32)
    fig, ax = plt.subplots(1, 3, figsize=(19, 5.8))
    w = 0.25
    for key, a, title, yl in (('max_mpps', ax[0], 'Strict maximum, one flow, the same app', 'Mpps'),
                              ('mpps_per_core', ax[1], 'The same per core', 'Mpps a core')):
        for i, (n, lab, col, hatch, *_x) in enumerate(CASES):
            v = [(by.get((n, x, 32)) or {}).get(key) or 0 for x, _ in WORKS]
            b = a.bar([j + (i - 1) * w for j in range(3)], v, w, color='#' + col, hatch=hatch, edgecolor='white', label=lab)
            a.bar_label(b, [f'{y:g}' if key == 'max_mpps' else f'{y:.1f}' for y in v], fontsize=8)
        a.set_xticks(range(3), [x[1] for x in WORKS])
        a.set_ylabel(yl)
        a.set_title(title)
        a.set_ylim(0, 1.25 * max([(by.get((n, x, 32)) or {}).get(key) or 0 for n, *_ in CASES for x, _ in WORKS] or [1]))
        a.grid(alpha=0.3, axis='y')
        a.legend(fontsize=8)
    cats = [(n, x, lab, wl_) for x, wl_ in WORKS for n, lab, *_ in CASES if (by.get((n, x, 32)) or {}).get('st_RX') is not None]
    bottom = [0.0] * len(cats)
    for k in STAGES:
        v = [by[(n, x, 32)].get(f'st_{k}') or 0 for n, x, _, _ in cats]
        ax[2].bar(range(len(cats)), v, 0.7, bottom=bottom, color='#' + ST_COLOR[k], hatch=ST_HATCH[k], edgecolor='white',
                  label={'RX': 'RX (rings: with the SN read)', 'TX': 'TX (rings: with the placement)',
                         'app': 'app (the same loop)'}.get(k, k))
        bottom = [p + q for p, q in zip(bottom, v)]
    for j, t in enumerate(bottom):
        ax[2].text(j, t + 3, f'{t:.0f}', ha='center', fontsize=8)
    ax[2].set_xticks(range(len(cats)), [f"{lab.replace(', 1 core', ' 1').replace(' 1x2', '')}\n{wl_}"
                                         for _, _, lab, wl_ in cats], fontsize=7.5)
    ax[2].set_ylabel('cycles a packet a core at the maximum')
    ax[2].set_title('Where a core\'s cycles go (mu_sq, no work: the split is of a run that lost packets)', fontsize=10)
    ax[2].set_ylim(0, 1.25 * max(bottom or [1]))
    ax[2].grid(alpha=0.3, axis='y')
    ax[2].legend(fontsize=7.5, ncol=3, loc='upper left')
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot.png'), dpi=130)
    plt.close(fig)

    # ---- plot-detail.png: the bursts (lines), the TX functions by instruction kind
    fig, ax = plt.subplots(1, 3, figsize=(19, 5.8))
    for a, (wk, wlab) in zip(ax[:2], WORKS[:2]):
        for n, lab, col, _h, mk, _s in CASES:
            pts = [(b, (by.get((n, wk, b)) or {}).get('max_mpps')) for b in (8, 32, 64)]
            pts = [p for p in pts if p[1]]
            if pts:
                a.plot([str(p[0]) for p in pts], [p[1] for p in pts], marker=mk, markersize=8, color='#' + col, label=lab)
                for bx, y in pts:
                    a.annotate(f'{y:g}', (str(bx), y), textcoords='offset points', xytext=(0, 7), ha='center', fontsize=8)
        a.set_xlabel('RX and TX burst')
        a.set_ylabel('strict maximum, Mpps')
        a.set_title(f'Against the burst, {wlab}')
        a.set_ylim(0, None)
        a.grid(alpha=0.3)
        a.legend(fontsize=8, loc='lower right')
    cats = [(n, x, lab, wl_) for x, wl_ in WORKS for n, lab, *_ in CASES
            if (by.get((n, x, 32)) or {}).get('tx_rest of the TX burst') is not None]
    bottom = [0.0] * len(cats)
    for j, k in enumerate(TXC):
        v = [by[(n, x, 32)].get(f'tx_{k}') or 0 for n, x, _, _ in cats]
        ax[2].bar(range(len(cats)), v, 0.7, bottom=bottom, color='#' + TX_COLOR[j], hatch=TX_HATCH[j], edgecolor='white',
                  label=k)
        bottom = [p + q for p, q in zip(bottom, v)]
    for j, t in enumerate(bottom):
        ax[2].text(j, t + 1, f'{t:.0f}', ha='center', fontsize=8)
    ax[2].set_xticks(range(len(cats)), [f"{lab.replace(', 1 core', ' 1').replace(' 1x2', '')}\n{wl_}"
                                         for _, _, lab, wl_ in cats], fontsize=7.5)
    ax[2].set_ylabel('cycles a packet a core in the TX functions')
    ax[2].set_title('The TX functions, burst 32 (mu_sq, no work: of a run that lost packets)', fontsize=10)
    ax[2].set_ylim(0, 1.4 * max(bottom or [1]))
    ax[2].grid(alpha=0.3, axis='y')
    ax[2].legend(fontsize=7.5, loc='upper left')
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot-detail.png'), dpi=130)
    print(os.path.join(ROOT, 'plot.png'), os.path.join(ROOT, 'plot-detail.png'))


if __name__ == '__main__':
    main()
