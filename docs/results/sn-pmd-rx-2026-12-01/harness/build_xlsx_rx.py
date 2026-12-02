#!/usr/bin/env python3
"""Workbook docs/results/sn-pmd-rx-2026-12-01.xlsx and plot.png from analyze_rx.py's analysis.json.
Plain values; a native bar chart of the app stage; the plot shows the maxima and the cycles a packet by stage."""
import csv
import json
import os
import subprocess
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart import BarChart, Reference  # noqa: E402
from openpyxl.styles import Font, PatternFill  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
XLSX = os.path.join(os.path.dirname(ROOT), 'sn-pmd-rx-2026-12-01.xlsx')
HEAD = PatternFill('solid', fgColor='E8EEF7')
STAGES = ['RX', 'app', 'NF', 'TX', 'other']
ST_COLOR = {'RX': '0e9aa7', 'app': '4b5563', 'NF': '15803d', 'TX': 'ea7a1e', 'other': 'a3a3a3'}
ST_HATCH = {'RX': '', 'app': '//', 'NF': '..', 'TX': 'xx', 'other': ''}
ST_LABEL = {'RX': 'RX (with the PMD\'s SN read)', 'app': 'app loop', 'TX': 'TX (with the PMD\'s placement)'}
SHORT = {'rss1': 'RSS 1', 'musq1x2pmd': 'mu_sq\nelastic\napp copies', 'musq1x2rxe': 'mu_sq\nelastic\nPMD reads',
         'musq1x2rx': 'mu_sq\nplain\nPMD reads', 'swsq1x2pmd': 'sw-sq\nelastic\napp copies',
         'swsq1x2rx': 'sw-sq\nplain\nPMD reads'}
SERIES = [('rss1', '0e9aa7', '', 1.0), ('musq1x2pmd', '2563eb', '//', 0.4), ('musq1x2rxe', '2563eb', '..', 0.7),
          ('musq1x2rx', '2563eb', '', 1.0), ('swsq1x2pmd', 'ea7a1e', '//', 0.4), ('swsq1x2rx', 'ea7a1e', '', 1.0)]


def table(ws, row, title, heads, data, width=17):
    ws.cell(row=row, column=1, value=title).font = Font(bold=True)
    row += 1
    for j, h in enumerate(heads, 1):
        c = ws.cell(row=row, column=j, value=h)
        c.font, c.fill = Font(bold=True), HEAD
        ws.column_dimensions[get_column_letter(j)].width = 48 if j == 1 else width
    first = row + 1
    for d in data:
        row += 1
        for j, v in enumerate(d, 1):
            ws.cell(row=row, column=j, value=round(v, 3) if isinstance(v, float) else v)
    return first, row, row + 2


def main():
    subprocess.run([sys.executable, os.path.join(HERE, 'analyze_rx.py')], check=True)
    A = json.load(open(os.path.join(ROOT, 'analysis.json')))
    T = A['table']
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    lines = ['The SN read on the PMD\'s Rx side, 2026-12-01 (docs/results/sn-pmd-rx-2026-12-01, finding 70)',
             'One flow, one group of two lanes on two cores, burst 32, 128 B, 1 packet per WQE, MUSQ_BUILD=o3sn, the PMD '
             'places by SN in every ring case (--sn-recovery pmd). "The PMD reads the SN": --sn-source pmd (devarg '
             'mu_sq_sn_mac=1); "plain loop": responder_loop, the loop RSS runs, no --elastic.',
             'Strict maxima (3 of 3). A run with any response out of order fails: none was. Cycles a packet a core = '
             'TSC rate / packets a second a core; the stages are perf record shares at the maximum.']
    for i, ln in enumerate(lines, 1):
        ws.cell(row=i, column=1, value=ln)
    ws['A1'].font = Font(bold=True, size=12)
    r0, r1, nxt = table(ws, 5, 'Every case',
                        ['case, work', 'Mpps', 'Mpps a core', 'cycles a packet a core', 'RX', 'app', 'NF', 'TX',
                         'x RSS, a flow', 'over an RSS core: all', 'RX', 'app', 'TX', 'order'],
                        [(f"{r['label']}, {r['work_label']}", r['mpps'], r['mpps_core'], r['cyc'], r.get('RX'),
                          r.get('app'), r.get('NF'), r.get('TX'), r.get('over_rss'), r.get('cyc_over_rss'),
                          r.get('RX_over_rss'), r.get('app_over_rss'), r.get('TX_over_rss'), r['order']) for r in T])
    ch = BarChart()
    ch.type, ch.title, ch.y_axis.title = 'col', 'The app stage, cycles a packet a core', 'cycles a packet'
    ch.add_data(Reference(ws, min_col=6, max_col=6, min_row=r0 - 1, max_row=r1), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=r0, max_row=r1))
    ch.series[0].graphicalProperties.solidFill = '4b5563'
    ch.height, ch.width = 10, 30
    ws.add_chart(ch, f'A{nxt}')
    wm = wb.create_sheet('Maxima')
    cols = ([('label', 'case'), ('work_label', 'work'), ('max_mpps', 'strict maximum Mpps'),
             ('finding69', 'finding 69, the same case'), ('mpps_per_core', 'Mpps a core'),
             ('cyc_core', 'cycles a packet a core'), ('cyc_pkt', 'busy cycles a packet (app)'), ('busy', 'busy %'),
             ('first_fail', 'one step up fails on'), ('order', 'order (a gate)')]
            + [(f'st_{k}', f'{k} cycles a packet') for k in STAGES]
            + [(f'{k}_pkt', f'{k} / pkt') for k in ('lock_ld', 'rfo_hitm', 'hitm_ld', 'gave_m_inv')]
            + [('rtt_p50', 'RTT p50 us'), ('rtt_p99', 'RTT p99 us'), ('lost_whole_run', 'RX lost over a whole run, worst'),
               ('runs', 'runs')])
    table(wm, 1, 'Every maximum', [h for _, h in cols], [tuple(r.get(k) for k, _ in cols) for r in A['points']])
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
    wb.save(XLSX)
    print(XLSX)

    by = {(r['case'], r['work']): r for r in T}
    works = [('w0', 'no work'), ('nat', 'NAT'), ('lb', 'LB')]
    fig, ax = plt.subplots(1, 2, figsize=(18, 6.2), gridspec_kw={'width_ratios': [1, 1.35]})
    w = 0.135
    for i, (n, col, hatch, alpha) in enumerate(SERIES):
        v = [(by.get((n, x)) or {}).get('mpps') or 0 for x, _ in works]
        b = ax[0].bar([j + (i - 2.5) * w for j in range(3)], v, w, color='#' + col, hatch=hatch, alpha=alpha,
                      edgecolor='white', label=SHORT[n].replace('\n', ', '))
        ax[0].bar_label(b, [f'{y:g}' for y in v], fontsize=6.5)
    ax[0].set_xticks(range(3), [x[1] for x in works])
    ax[0].set_ylabel('strict maximum, Mpps')
    ax[0].set_title('One flow, the PMD places by SN (all in order)')
    ax[0].set_ylim(0, 52)
    ax[0].grid(alpha=0.3, axis='y')
    ax[0].legend(fontsize=7.5, loc='upper right')
    cats = [(n, x, lab) for x, lab in works for n, *_ in SERIES if (by.get((n, x)) or {}).get('RX') is not None]
    bottom = [0.0] * len(cats)
    for k in STAGES:
        v = [by[(n, x)].get(k) or 0 for n, x, _ in cats]
        ax[1].bar(range(len(cats)), v, 0.74, bottom=bottom, color='#' + ST_COLOR[k], hatch=ST_HATCH[k],
                  edgecolor='white', label=ST_LABEL.get(k, k))
        bottom = [p + q for p, q in zip(bottom, v)]
    for j, t in enumerate(bottom):
        ax[1].text(j, t + 3, f'{t:.0f}', ha='center', fontsize=7)
    ax[1].set_xticks(range(len(cats)), [f'{SHORT[n]}\n{lab}' for n, _, lab in cats], fontsize=6)
    ax[1].set_ylabel('cycles a packet a core at the maximum')
    ax[1].set_title('Where a core\'s cycles go (the split of "mu_sq plain, no work" is from a run that lost packets)')
    ax[1].set_ylim(0, 1.22 * max(bottom or [1]))
    ax[1].grid(alpha=0.3, axis='y')
    ax[1].legend(fontsize=7.5, ncol=3, loc='upper left')
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot.png'), dpi=130)
    print(os.path.join(ROOT, 'plot.png'))


if __name__ == '__main__':
    main()
