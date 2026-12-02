#!/usr/bin/env python3
"""Workbook and plots of the 1x2 cost comparison (2026-12-01): docs/results/cost-1x2-2026-12-01.xlsx and, in the
campaign directory, plot.png (maxima, Mpps a core, the cost split a packet) and plot-detail.png (the TX burst's
parts, burst 8 against 32, the prefetchers, the send-pass fit). Plain values, native charts on those cells, a
unique marker per line; RSS aqua, mu_sq blue, sw-sq stride orange. Runs analyze.py first."""
import csv
import json
import os
import subprocess
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart import BarChart, Reference, Series  # noqa: E402
from openpyxl.styles import Font, PatternFill  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RESULTS = os.path.dirname(ROOT)
XLSX = os.path.join(RESULTS, 'cost-1x2-2026-12-01.xlsx')
HEAD = PatternFill('solid', fgColor='E8E8E4')
COLOR = {'rss1': '0e9aa7', 'musq1x2': '2563eb', 'musq1x2db': '7c3aed', 'swsq1x2': 'ea7a1e', 'musq1x2p': '1e40af',
         'swsq1x2p': 'c2410c', 'swsq1x2cp': 'be185d'}
MARK = {'rss1': 'D', 'musq1x2': 'o', 'musq1x2db': '^', 'swsq1x2': 's', 'musq1x2p': 'v', 'swsq1x2p': 'P',
        'swsq1x2cp': 'X'}
SHORT = {'rss1': 'RSS 1', 'musq1x2': 'mu_sq 1x2', 'musq1x2db': 'mu_sq 1x2\n--db-wqes 128', 'swsq1x2': 'sw-sq 1x2',
         'musq1x2p': 'mu_sq 1x2\nplain loop', 'swsq1x2p': 'sw-sq 1x2\nplain loop', 'swsq1x2cp': 'sw-sq claims\nplain loop'}
STAGES = ['RX', 'app', 'NF', 'TX', 'other']
ST_COLOR = {'RX': '0e9aa7', 'app': '525252', 'NF': '15803d', 'TX': 'ea7a1e', 'other': 'a3a3a3'}
ST_HATCH = {'RX': '', 'app': '//', 'NF': '..', 'TX': 'xx', 'other': '--'}
TXC = ['done bitmap', 'tail claim', 'doorbell lock', 'loads of the shared words', 'completion pass', 'rest of the TX burst']
TX_COLOR = ['15803d', 'c2410c', '7c3aed', '0e9aa7', 'ea7a1e', '2563eb']
TX_HATCH = ['--', '\\\\', '..', 'xx', '//', '']
CNT = ['lock_ld', 'rfo_hitm', 'pf_hitm', 'gave_m_inv', 'rd_hitm', 'hitm_ld', 'gave_m_shared']
CNT_T = {'lock_ld': 'locked loads', 'rfo_hitm': 'demand RFO HITM', 'pf_hitm': 'prefetch HITM',
         'gave_m_inv': 'gave modified (invalidated)', 'rd_hitm': 'read HITM', 'hitm_ld': 'HITM loads',
         'gave_m_shared': 'gave modified (shared)'}
WORKS = ['w0', 'nat', 'lb']
W_LABEL = {'w0': 'no work', 'nat': 'NAT', 'lb': 'LB'}
MAIN = ['rss1', 'musq1x2', 'musq1x2db', 'swsq1x2']


# what the legend calls a stage: on the rings the app's loop also keeps the order (SN read, classify, place)
ST_LABEL = {'app': 'app loop (rings: with SN order keeping)'}


def cell(v):
    return round(v, 4) if isinstance(v, float) else v


def sheet(wb, name, cols, rows, note=None, widths=None):
    ws = wb.create_sheet(name)
    r0 = 1
    for ln in note or []:
        ws.cell(row=r0, column=1, value=ln)
        r0 += 1
    r0 += 1 if note else 0
    for j, (key, title) in enumerate(cols, 1):
        c = ws.cell(row=r0, column=j, value=title)
        c.font, c.fill = Font(bold=True), HEAD
        ws.column_dimensions[get_column_letter(j)].width = (widths or {}).get(key, max(11, min(28, len(title) + 2)))
    for i, r in enumerate(rows, r0 + 1):
        for j, (key, _) in enumerate(cols, 1):
            ws.cell(row=i, column=j, value=cell(r.get(key)))
    ws.freeze_panes = ws.cell(row=r0 + 1, column=1)
    return ws, r0 + 1, r0 + len(rows)


def chart(ws, anchor, title, ytitle, cat_col, val_cols, r0, r1, colors, stacked=False):
    ch = BarChart()
    ch.type, ch.title, ch.height, ch.width = 'col', title, 9.5, 20
    ch.y_axis.title = ytitle
    ch.x_axis.delete = ch.y_axis.delete = False
    if stacked:
        ch.grouping, ch.overlap = 'stacked', 100
    for col, color in zip(val_cols, colors):
        s = Series(Reference(ws, min_col=col, min_row=r0, max_row=r1), title=ws.cell(row=r0 - 1, column=col).value)
        s.graphicalProperties.solidFill = color
        ch.series.append(s)
    ch.set_categories(Reference(ws, min_col=cat_col, min_row=r0, max_row=r1))
    ws.add_chart(ch, anchor)


def main():
    subprocess.run([sys.executable, os.path.join(HERE, 'analyze.py')], check=True)
    A = json.load(open(os.path.join(ROOT, 'analysis.json')))
    P = A['points']
    by = {(r['case'], r['work'], r['burst'], r['pf']): r for r in P}
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    ws.column_dimensions['A'].width = 30
    lines = ['What a packet costs on mu_sq 1x2, sw-sq 1x2 and RSS 1, 2026-12-01 (docs/results/cost-1x2-2026-12-01, '
             'finding 68)',
             'One flow. DUT danger51, MUSQ_BUILD=o3el, 128 B, 1 packet per WQE, burst 32 unless said. mu_sq and sw-sq: '
             'one group of two lanes on two cores, configuration of record; RSS: one core.',
             'Maxima are strict (3 of 3). Cycles a packet a core = TSC rate / packets a second a core at the maximum; '
             'the stages are perf record shares of the lane cores at the maximum times that.',
             'no work = --work header with 0 us; NAT and LB = --nf with the 8-destination table of findings 38-66.',
             'Order is a pass criterion (the user\'s rule of 2026-12-01, applied to the recorded runs): RSS and the rings '
             'in the configuration of record had 0 responses out of order in all 313 judged runs; the plain-loop cases '
             'FAIL it (56 of 60 runs out of order) and have no throughput figure.']
    for i, ln in enumerate(lines, 1):
        ws.cell(row=i, column=1, value=ln)
    ws['A1'].font = Font(bold=True, size=12)
    row = len(lines) + 2

    def block(title, heads, data):
        nonlocal row
        ws.cell(row=row, column=1, value=title).font = Font(bold=True)
        row += 1
        for j, h in enumerate(heads, 1):
            c = ws.cell(row=row, column=j, value=h)
            c.font, c.fill = Font(bold=True), HEAD
            if j > 1:
                ws.column_dimensions[get_column_letter(j)].width = 19
        for d in data:
            row += 1
            for j, v in enumerate(d, 1):
                ws.cell(row=row, column=j, value=cell(v))
        row += 2

    main_rows = [by[(n, w, 32, '0x0')] for w in WORKS for n in MAIN if (n, w, 32, '0x0') in by]
    block('Strict maxima, burst 32, all prefetchers on',
          ['case', 'work', 'Mpps', 'Mpps a core', 'cycles a packet a core', 'busy %', 'one step up fails on'],
          [(r['label'], r['work_label'], r['max_mpps'], r['mpps_per_core'], r['cyc_core'], r['busy'], r['first_fail'])
           for r in main_rows])
    block('Where a core\'s cycles go, a packet (perf record at the maximum)',
          ['case', 'work'] + STAGES + ['all'],
          [(r['label'], r['work_label']) + tuple(r.get(f'st_{k}') for k in STAGES) + (r['cyc_core'],)
           for r in main_rows])
    block('The differences, cycles a packet a core',
          ['work', 'sw-sq - mu_sq (synchronisation)', 'of it in TX', 'mu_sq - RSS (the ring)', 'of it in TX',
           'sw-sq / mu_sq Mpps', 'mu_sq / RSS Mpps', 'mu_sq / RSS, a core', 'sw-sq - mu_sq, busy cycles (app)',
           'mu_sq - RSS, busy cycles (app)'],
          [(r['work_label'], r['sync_cyc'], r.get('sync_TX'), r['ring_cyc'], r.get('ring_TX'), r['swsq_over_musq'],
            r['musq_over_rss'], r['musq_core_over_rss'], r['sync_busy_cyc'], r['ring_busy_cyc']) for r in A['compare']])
    block('The other settings (busy cycles a packet, the app; sheet Settings)',
          ['setting', 'work', 'RSS 1 Mpps', 'mu_sq 1x2 Mpps', 'sw-sq 1x2 Mpps', 'sw-sq / mu_sq', 'mu_sq / RSS (a flow)',
           'sw-sq - mu_sq cycles', 'mu_sq - RSS cycles', 'sw-sq - mu_sq a send pass', 'mu_sq fails on', 'mu_sq order',
           'sw-sq order'],
          [(r['setting'], r['work_label'], r['rss1'], r['musq'], r['swsq'], r['swsq_over_musq'], r['musq_over_rss'],
            r['sync_cyc'], r['ring_cyc'], r.get('sync_per_pass'), r['musq_fail'], r['musq_order'], r['swsq_order'])
           for r in A['settings']])

    cols = ([('label', 'case'), ('work_label', 'work'), ('burst', 'burst'), ('pf', 'MSR 0x1A4'), ('cores', 'cores'),
             ('max_mpps', 'strict maximum Mpps'), ('mpps_per_core', 'Mpps a core'),
             ('cyc_core', 'cycles a packet a core'), ('cyc_pkt', 'busy cycles a packet (app)'), ('busy', 'busy %'),
             ('first_fail', 'one step up fails on'), ('order', 'order (a gate)'),
             ('max_in_order', 'strict maximum in order, Mpps')]
            + [(f'st_{k}', f'{k} cycles a packet') for k in STAGES]
            + [(f'tx_{k}', f'TX: {k}') for k in TXC]
            + [(f'{k}_pkt', f'{CNT_T[k]} / pkt') for k in CNT]
            + [('pkts_per_rx_burst', 'pkts / RX burst'), ('rtt_p50', 'RTT p50 us'), ('rtt_p99', 'RTT p99 us'),
               ('flow_reorders', 'flow reorders'), ('reorder_pct_max', 'responses out of order %, worst run'),
               ('lost_whole_run', 'RX lost over a whole run, worst'), ('pkts_per_pass', 'pkts / send pass (sw-sq)'),
               ('cpu_per_core', 'busy % per core'), ('runs', 'runs')])
    sheet(wb, 'Maxima', cols, P, widths={'label': 30, 'cpu_per_core': 22})
    # the cost split of the main cases as its own table with a stacked chart
    split = [dict(name=f"{r['label']}, {r['work_label']}", **{k: r.get(f'st_{k}') for k in STAGES}) for r in main_rows]
    wsc, c0, c1 = sheet(wb, 'Cost split', [('name', 'case, work')] + [(k, ST_LABEL.get(k, k)) for k in STAGES], split,
                        note=['Cycles a packet a core at the maximum, by stage (burst 32, all prefetchers on).',
                              'The stages are by binary: "app" is every function of musq-testapp but the NF. RSS runs '
                              'responder_loop; the rings run elastic_loop with the recovery, which reads each '
                              'packet\'s SN, turns it into a slot and places it. The same rings in responder_loop '
                              'spend 25-26 there (and fail on order).'],
                        widths={'name': 36})
    if split:
        chart(wsc, wsc.cell(row=c1 + 2, column=1).coordinate, 'Where a core\'s cycles go, a packet', 'cycles a packet',
              1, list(range(2, 2 + len(STAGES))), c0, c1, [ST_COLOR[k] for k in STAGES], stacked=True)
    mx = [dict(work=W_LABEL[w], **{n: (by.get((n, w, 32, '0x0')) or {}).get('max_mpps') for n in MAIN},
               **{n + '_core': (by.get((n, w, 32, '0x0')) or {}).get('mpps_per_core') for n in MAIN})
          for w in WORKS if any((n, w, 32, '0x0') in by for n in MAIN)]
    wsm, m0, m1 = sheet(wb, 'Mpps', [('work', 'work')] + [(n, SHORT[n].replace('\n', ' ')) for n in MAIN]
                        + [(n + '_core', SHORT[n].replace('\n', ' ') + ', a core') for n in MAIN], mx,
                        note=['Strict maxima and the same per core (burst 32, all prefetchers on).'])
    if mx:
        chart(wsm, wsm.cell(row=m1 + 2, column=1).coordinate, 'Strict maximum', 'Mpps', 1, [2, 3, 4, 5], m0, m1,
              [COLOR[n] for n in MAIN])
        chart(wsm, wsm.cell(row=m1 + 22, column=1).coordinate, 'Strict maximum a core', 'Mpps a core', 1,
              [6, 7, 8, 9], m0, m1, [COLOR[n] for n in MAIN])
    sheet(wb, 'Compare', [('work_label', 'work'), ('rss1', 'RSS 1 Mpps'), ('musq', 'mu_sq 1x2 Mpps'),
                          ('musqdb', 'mu_sq --db-wqes 128 Mpps'), ('swsq', 'sw-sq 1x2 Mpps'),
                          ('swsq_over_musq', 'sw-sq / mu_sq'), ('musq_over_rss', 'mu_sq / RSS (a flow)'),
                          ('swsq_over_rss', 'sw-sq / RSS (a flow)'), ('musq_core_over_rss', 'mu_sq / RSS, a core'),
                          ('swsq_core_over_rss', 'sw-sq / RSS, a core'), ('rss_cyc', 'RSS cycles a packet a core'),
                          ('musq_cyc', 'mu_sq cycles'), ('swsq_cyc', 'sw-sq cycles'), ('sync_cyc', 'sw-sq - mu_sq'),
                          ('ring_cyc', 'mu_sq - RSS')]
          + [(f'sync_{k}', f'sw-sq - mu_sq: {k}') for k in STAGES] + [(f'ring_{k}', f'mu_sq - RSS: {k}') for k in STAGES]
          + [('rss_busy', 'RSS busy %'), ('musq_busy', 'mu_sq busy %'), ('swsq_busy', 'sw-sq busy %'),
             ('rss_fail', 'RSS fails on'), ('musq_fail', 'mu_sq fails on'), ('swsq_fail', 'sw-sq fails on')],
          A['compare'])
    sheet(wb, 'Settings', [('setting', 'setting'), ('work_label', 'work'), ('rss1', 'RSS 1 Mpps'),
                           ('musq', 'mu_sq 1x2 Mpps'), ('swsq', 'sw-sq 1x2 Mpps'), ('swsq_over_musq', 'sw-sq / mu_sq'),
                           ('musq_over_rss', 'mu_sq / RSS (a flow)'), ('musq_core_over_rss', 'mu_sq / RSS, a core'),
                           ('rss_cyc', 'RSS busy cycles a packet'), ('musq_cyc', 'mu_sq busy cycles'),
                           ('swsq_cyc', 'sw-sq busy cycles'), ('sync_cyc', 'sw-sq - mu_sq'), ('ring_cyc', 'mu_sq - RSS'),
                           ('pkts_per_pass', 'sw-sq pkts / send pass'), ('sync_per_pass', 'sw-sq - mu_sq a send pass'),
                           ('rss_busy', 'RSS busy %'), ('musq_busy', 'mu_sq busy %'), ('swsq_busy', 'sw-sq busy %'),
                           ('musq_fail', 'mu_sq fails on'), ('swsq_fail', 'sw-sq fails on'),
                           ('musq_order', 'mu_sq order (a gate)'), ('swsq_order', 'sw-sq order (a gate)'),
                           ('musq_reorder_max', 'mu_sq responses out of order %, worst run'),
                           ('swsq_reorder_max', 'sw-sq responses out of order %, worst run')]
          + [(f'sync_{k}', f'sw-sq - mu_sq: {k}') for k in STAGES] + [(f'ring_{k}', f'mu_sq - RSS: {k}') for k in STAGES],
          A['settings'], widths={'setting': 28},
          note=['Every setting, one row a work. Cycles here are the busy cycles a packet the app counts (a point that '
                'is not core-limited, mu_sq plain loop without work, is then not overstated).',
                'The plain loop has no recovery: its lanes lose their step on the packets lost while the run starts. With '
                'order as a pass criterion its rows FAIL: the Mpps shown are forwarded out of order and are not a '
                'throughput; they are kept for the cost attribution only.'])
    sheet(wb, 'Send pass', [('label', 'case'), ('rate_core', 'Mpps a core'), ('burst', 'burst'),
                            ('pkts_per_pass', 'pkts / send pass'), ('cyc_pkt', 'busy cycles a packet'),
                            ('over_musq_cyc', 'over mu_sq, cycles a packet'),
                            ('over_musq_per_pass', 'over mu_sq, cycles a send pass')]
          + [(f'{k}_pkt', f'{CNT_T[k]} / pkt') for k in CNT] + [('valid', 'valid runs')], A['B'],
          note=['Block B: fixed rates in the plain loop; a send pass = one rte_eth_tx_burst.'], widths={'label': 30})
    sheet(wb, 'Send pass fit', [('label', 'case'), ('rate_core', 'Mpps a core'), ('a', 'cycles a packet (a)'),
                                ('c', 'cycles a send pass (c)'), ('r2', 'R2'), ('n', 'points')], A['fits'],
          note=['cycles/pkt = a + c x send passes a packet, over bursts of 8-64.'], widths={'label': 30})
    sheet(wb, 'Idle', [('id', 'case'), ('evset', 'event set')] + [(f'{k}_per_s', f'{CNT_T[k]} / s') for k in CNT],
          A['idle'], note=['Each design up without traffic: its lane CPUs together, per second.'])
    runs = list(csv.DictReader(open(os.path.join(ROOT, 'runs.csv'))))
    ws = wb.create_sheet('Runs')
    heads = list(runs[0].keys())
    for j, h in enumerate(heads, 1):
        ws.cell(row=1, column=j, value=h).font = Font(bold=True)
    for i, r in enumerate(runs, 2):
        for j, h in enumerate(heads, 1):
            v = r[h]
            if h not in ('time', 'tag', 'id', 'pf') and v not in ('', 'True', 'False'):
                try:
                    v = float(v)
                except ValueError:
                    pass
            ws.cell(row=i, column=j, value=v)
    ws.freeze_panes = 'A2'
    wb.save(XLSX)
    print(XLSX)
    plots(A, by)


def plots(A, by):
    works = [w for w in WORKS if any((n, w, 32, '0x0') in by for n in MAIN)]
    fig, ax = plt.subplots(1, 3, figsize=(19, 5.8))
    w = 0.2
    for key, a, title, yl in (('max_mpps', ax[0], 'Strict maximum, one flow', 'Mpps'),
                              ('mpps_per_core', ax[1], 'The same per core', 'Mpps a core')):
        for i, n in enumerate(MAIN):
            v = [(by.get((n, x, 32, '0x0')) or {}).get(key) or 0 for x in works]
            b = a.bar([j + (i - 1.5) * w for j in range(len(works))], v, w, color='#' + COLOR[n],
                      hatch=['', '', '..', '//'][i], edgecolor='white', label=SHORT[n].replace('\n', ' '))
            a.bar_label(b, [f'{y:g}' if key == 'max_mpps' else f'{y:.1f}' for y in v], fontsize=7.5)
        a.set_xticks(range(len(works)), [W_LABEL[x] for x in works])
        a.set_ylabel(yl)
        a.set_title(title)
        a.set_ylim(0, 1.3 * max([(by.get((n, x, 32, '0x0')) or {}).get(key) or 0 for n in MAIN for x in works] or [1]))
        a.grid(alpha=0.3, axis='y')
        a.legend(fontsize=8)
    cats = [(n, x) for x in works for n in ('rss1', 'musq1x2', 'swsq1x2') if 'st_RX' in (by.get((n, x, 32, '0x0')) or {})]
    bottom = [0.0] * len(cats)
    for k in STAGES:
        v = [by[(n, x, 32, '0x0')].get(f'st_{k}') or 0 for n, x in cats]
        ax[2].bar(range(len(cats)), v, 0.7, bottom=bottom, color='#' + ST_COLOR[k], hatch=ST_HATCH[k], edgecolor='white',
                  label=ST_LABEL.get(k, k))
        bottom = [p + q for p, q in zip(bottom, v)]
    for j, t in enumerate(bottom):
        ax[2].text(j, t + 3, f'{t:.0f}', ha='center', fontsize=8)
    ax[2].set_xticks(range(len(cats)), [f"{SHORT[n]}\n{W_LABEL[x]}" for n, x in cats], fontsize=7.5)
    ax[2].set_ylabel('cycles a packet a core at the maximum')
    ax[2].set_title('Where a core\'s cycles go')
    ax[2].set_ylim(0, 1.2 * max(bottom or [1]))
    ax[2].grid(alpha=0.3, axis='y')
    ax[2].legend(fontsize=7.5, ncol=3, loc='upper left')
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot.png'), dpi=130)
    plt.close(fig)

    fig, ax = plt.subplots(2, 2, figsize=(15, 10.5))
    cats = [(n, x) for x in works for n in ('musq1x2', 'swsq1x2') if 'tx_done bitmap' in (by.get((n, x, 32, '0x0')) or {})]
    bottom = [0.0] * len(cats)
    for i, k in enumerate(reversed(TXC)):
        j = TXC.index(k)
        v = [by[(n, x, 32, '0x0')].get(f'tx_{k}') or 0 for n, x in cats]
        ax[0][0].bar(range(len(cats)), v, 0.7, bottom=bottom, color='#' + TX_COLOR[j], hatch=TX_HATCH[j],
                     edgecolor='white', label=k)
        bottom = [p + q for p, q in zip(bottom, v)]
    for j, t in enumerate(bottom):
        ax[0][0].text(j, t + 1, f'{t:.0f}', ha='center', fontsize=8)
    ax[0][0].set_xticks(range(len(cats)), [f"{SHORT[n]}\n{W_LABEL[x]}" for n, x in cats], fontsize=8)
    ax[0][0].set_ylabel('cycles a packet a core in the TX functions')
    ax[0][0].set_title('The TX functions at the maximum, by instruction class')
    ax[0][0].set_ylim(0, 1.45 * max(bottom or [1]))
    ax[0][0].grid(alpha=0.3, axis='y')
    ax[0][0].legend(fontsize=7.5)
    # the other points: burst 8 and 64, the plain loop, the prefetchers
    others = [('burst 8', lambda n, x: by.get((n, x, 8, '0x0')), ('rss1', 'musq1x2', 'swsq1x2')),
              ('burst 32', lambda n, x: by.get((n, x, 32, '0x0')), ('rss1', 'musq1x2', 'swsq1x2')),
              ('burst 64', lambda n, x: by.get((n, x, 64, '0x0')), ('rss1',)),
              ('both L2\nprefetchers off', lambda n, x: by.get((n, x, 32, '0x3')), ('rss1', 'musq1x2', 'swsq1x2')),
              ('plain loop', lambda n, x: by.get((n + 'p', x, 32, '0x0')), ('musq1x2', 'swsq1x2'))]
    for a, x in ((ax[0][1], 'w0'), (ax[1][0], 'nat')):
        ww = 0.25
        for i, n in enumerate(('rss1', 'musq1x2', 'swsq1x2')):
            v = [((get(n, x) or {}).get('max_mpps') or 0) if n in names else 0 for _, get, names in others]
            b = a.bar([j + (i - 1) * ww for j in range(len(others))], v, ww, color='#' + COLOR[n],
                      hatch=['', '', '//'][i], edgecolor='white', label=SHORT[n])
            bad = [bool(n in names and ((get(n, x) or {}).get('runs_out_of_order') or 0)) for _, get, names in others]
            for rect, q in zip(b, bad):
                if q:
                    rect.set_alpha(0.3)
            a.bar_label(b, [(f'{y:g}' + ('\nout of order:\nfails' if q else '')) if y else '' for y, q in zip(v, bad)],
                        fontsize=7)
        a.set_xticks(range(len(others)), [o[0] for o in others], fontsize=8)
        a.set_ylabel('strict maximum, Mpps')
        a.set_title(f'The other settings, {W_LABEL[x]} (the plain loop fails on order)')
        a.set_ylim(0, 1.25 * max(max(((get(n, x) or {}).get('max_mpps') or 0) for n in ('rss1', 'musq1x2', 'swsq1x2'))
                                 for _, get, _ in others))
        a.grid(alpha=0.3, axis='y')
        a.legend(fontsize=8, loc='upper left')
    B = A['B']
    for n in ('rss1', 'musq1x2p', 'swsq1x2p', 'swsq1x2cp'):
        for rate, ls in ((3, '-'), (8, '--')):
            pts = sorted((1 / r['pkts_per_pass'], r['cyc_pkt']) for r in B
                         if r['case'] == n and r['rate_core'] == rate and r.get('pkts_per_pass'))
            if pts:
                ax[1][1].plot([p[0] for p in pts], [p[1] for p in pts], marker=MARK[n] if rate == 3 else
                              {'rss1': 'd', 'musq1x2p': '<', 'swsq1x2p': 'p', 'swsq1x2cp': 'x'}[n], linestyle=ls,
                              color='#' + COLOR[n], label=f"{SHORT[n].replace(chr(10), ' ')}, {rate} Mpps a core")
    ax[1][1].set_xlabel('send passes a packet')
    ax[1][1].set_ylabel('busy cycles a packet')
    ax[1][1].set_title('Fixed rates, plain loop: cycles/pkt = a + c x passes/pkt')
    ax[1][1].grid(alpha=0.3)
    ax[1][1].legend(fontsize=7, ncol=2, loc='upper center', bbox_to_anchor=(0.5, -0.11))
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot-detail.png'), dpi=130)
    plt.close(fig)
    print(os.path.join(ROOT, 'plot.png'), os.path.join(ROOT, 'plot-detail.png'))


if __name__ == '__main__':
    main()
