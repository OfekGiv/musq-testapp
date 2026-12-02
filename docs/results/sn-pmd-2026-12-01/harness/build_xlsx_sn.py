#!/usr/bin/env python3
"""Workbook docs/results/sn-pmd-2026-12-01.xlsx and plot.png from analyze_sn.py's analysis.json.
Plain values; a native bar chart of the maxima; the plot shows the maxima and the cycles a packet by stage."""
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
XLSX = os.path.join(os.path.dirname(ROOT), 'sn-pmd-2026-12-01.xlsx')
HEAD = PatternFill('solid', fgColor='E8EEF7')
STAGES = ['RX', 'app', 'NF', 'TX', 'other']
ST_COLOR = {'RX': '0e9aa7', 'app': '4b5563', 'NF': '15803d', 'TX': 'ea7a1e', 'other': 'a3a3a3'}
ST_HATCH = {'RX': '', 'app': '//', 'NF': '..', 'TX': 'xx', 'other': ''}
ST_LABEL = {'app': 'app loop (with what is left of the SN handling)', 'TX': 'TX (with the PMD\'s placement)'}


def table(ws, row, title, heads, data, width=18):
    ws.cell(row=row, column=1, value=title).font = Font(bold=True)
    row += 1
    for j, h in enumerate(heads, 1):
        c = ws.cell(row=row, column=j, value=h)
        c.font, c.fill = Font(bold=True), HEAD
        ws.column_dimensions[get_column_letter(j)].width = 34 if j == 1 else width
    first = row + 1
    for d in data:
        row += 1
        for j, v in enumerate(d, 1):
            ws.cell(row=row, column=j, value=round(v, 3) if isinstance(v, float) else v)
    return first, row, row + 2


def main():
    subprocess.run([sys.executable, os.path.join(HERE, 'analyze_sn.py')], check=True)
    A = json.load(open(os.path.join(ROOT, 'analysis.json')))
    P, pairs = A['points'], A['pairs']
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    lines = ['Placement by SN in the PMD\'s Tx burst against the app\'s, 2026-12-01 (docs/results/sn-pmd-2026-12-01, '
             'finding 69)',
             'One flow, one group of two lanes on two cores, burst 32, 128 B, 1 packet per WQE. The app places: '
             'MUSQ_BUILD=o3el, --sn-recovery on with the guard and the idle pad (the configuration of record). The PMD '
             'places: MUSQ_BUILD=o3sn, --sn-recovery pmd (devarg mu_sq_sn=1), no guard and no idle pad yet.',
             'Strict maxima (3 of 3). A run with any response out of order fails: none was, in any case. Cycles a '
             'packet a core = TSC rate / packets a second a core; the stages are perf record shares at the maximum.']
    for i, ln in enumerate(lines, 1):
        ws.cell(row=i, column=1, value=ln)
    ws['A1'].font = Font(bold=True, size=12)
    r0, r1, nxt = table(ws, 5, 'Strict maxima, Mpps',
                        ['design, work', 'the app places', 'the PMD places', 'gain %', 'RSS 1 core (today)',
                         'app / RSS, a flow', 'PMD / RSS, a flow'],
                        [(f"{r['design']}, {r['work_label']}", r['app_mpps'], r['pmd_mpps'], r['gain_pct'], r['rss_mpps'],
                          r.get('app_over_rss'), r.get('pmd_over_rss')) for r in pairs])
    ch = BarChart()
    ch.type, ch.title, ch.y_axis.title = 'col', 'Strict maximum, one flow', 'Mpps'
    ch.add_data(Reference(ws, min_col=2, max_col=3, min_row=r0 - 1, max_row=r1), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=r0, max_row=r1))
    ch.series[0].graphicalProperties.solidFill = '94a3b8'
    ch.series[1].graphicalProperties.solidFill = '2563eb'
    ch.height, ch.width = 9, 20
    ws.add_chart(ch, 'J5')
    _, _, nxt = table(ws, nxt, 'Cycles a packet a core at the maximum',
                      ['design, work', 'the app places', 'the PMD places', 'difference', 'of it: RX', 'app', 'NF', 'TX',
                       'lane over an RSS core: app', 'PMD'],
                      [(f"{r['design']}, {r['work_label']}", r['app_cyc'], r['pmd_cyc'], r['d_cyc'], r.get('d_RX'),
                        r.get('d_app'), r.get('d_NF'), r.get('d_TX'), r.get('app_minus_rss_cyc'),
                        r.get('pmd_minus_rss_cyc')) for r in pairs])
    b = A['build_control']
    if b:
        table(ws, nxt, 'The build alone (mu_sq 1x2, NAT, the app places)',
              ['', 'o3el', 'o3sn', 'difference %'],
              [('strict maximum, Mpps', b['o3el'], b['o3sn'], 100 * (b['o3sn'] / b['o3el'] - 1)),
               ('cycles a packet a core', b['o3el_cyc'], b['o3sn_cyc'], 100 * (b['o3sn_cyc'] / b['o3el_cyc'] - 1))])
    wm = wb.create_sheet('Maxima')
    cols = ([('label', 'case'), ('work_label', 'work'), ('max_mpps', 'strict maximum Mpps'),
             ('finding68', 'finding 68, the same case'), ('mpps_per_core', 'Mpps a core'),
             ('cyc_core', 'cycles a packet a core'), ('cyc_pkt', 'busy cycles a packet (app)'), ('busy', 'busy %'),
             ('first_fail', 'one step up fails on'), ('order', 'order (a gate)')]
            + [(f'st_{k}', f'{k} cycles a packet') for k in STAGES]
            + [(f'{k}_pkt', f'{k} / pkt') for k in ('lock_ld', 'rfo_hitm', 'hitm_ld', 'gave_m_inv')]
            + [('rtt_p50', 'RTT p50 us'), ('rtt_p99', 'RTT p99 us'), ('lost_whole_run', 'RX lost over a whole run, worst'),
               ('runs', 'runs')])
    table(wm, 1, 'Every maximum', [h for _, h in cols], [tuple(r.get(k) for k, _ in cols) for r in P])
    wp = wb.create_sheet('Pairs')
    keys = [k for k in pairs[0] if k != 'work'] if pairs else []
    table(wp, 1, 'The app\'s placement beside the PMD\'s', keys, [tuple(r.get(k) for k in keys) for r in pairs])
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

    by = {(r['case'], r['work']): r for r in P}
    fig, ax = plt.subplots(1, 2, figsize=(16, 5.8))
    works = [('w0', 'no work'), ('nat', 'NAT'), ('lb', 'LB')]
    series = [('rss1', 'RSS, 1 core', '0e9aa7', '', 1.0), ('musq1x2', 'mu_sq 1x2, the app places', '2563eb', '//', 0.45),
              ('musq1x2pmd', 'mu_sq 1x2, the PMD places', '2563eb', '', 1.0),
              ('swsq1x2', 'sw-sq 1x2, the app places', 'ea7a1e', '//', 0.45),
              ('swsq1x2pmd', 'sw-sq 1x2, the PMD places', 'ea7a1e', '', 1.0)]
    w = 0.16
    for i, (n, lab, col, hatch, alpha) in enumerate(series):
        v = [(by.get((n, x)) or {}).get('max_mpps') or 0 for x, _ in works]
        b = ax[0].bar([j + (i - 2) * w for j in range(3)], v, w, color='#' + col, hatch=hatch, alpha=alpha,
                      edgecolor='white', label=lab)
        ax[0].bar_label(b, [f'{y:g}' for y in v], fontsize=7)
    ax[0].set_xticks(range(3), [x[1] for x in works])
    ax[0].set_ylabel('strict maximum, Mpps')
    ax[0].set_title('One flow: the app\'s placement by SN against the PMD\'s (all in order)')
    ax[0].set_ylim(0, 50)
    ax[0].grid(alpha=0.3, axis='y')
    ax[0].legend(fontsize=8, loc='upper right')
    cats = [(n, x, lab) for x, lab in works for n in ('rss1', 'musq1x2', 'musq1x2pmd', 'swsq1x2', 'swsq1x2pmd')
            if 'st_RX' in (by.get((n, x)) or {})]
    bottom = [0.0] * len(cats)
    for k in STAGES:
        v = [by[(n, x)].get(f'st_{k}') or 0 for n, x, _ in cats]
        ax[1].bar(range(len(cats)), v, 0.72, bottom=bottom, color='#' + ST_COLOR[k], hatch=ST_HATCH[k],
                  edgecolor='white', label=ST_LABEL.get(k, k))
        bottom = [p + q for p, q in zip(bottom, v)]
    for j, t in enumerate(bottom):
        ax[1].text(j, t + 3, f'{t:.0f}', ha='center', fontsize=7.5)
    short = {'rss1': 'RSS 1', 'musq1x2': 'mu_sq\napp', 'musq1x2pmd': 'mu_sq\nPMD', 'swsq1x2': 'sw-sq\napp',
             'swsq1x2pmd': 'sw-sq\nPMD'}
    ax[1].set_xticks(range(len(cats)), [f'{short[n]}\n{lab}' for n, _, lab in cats], fontsize=7)
    ax[1].set_ylabel('cycles a packet a core at the maximum')
    ax[1].set_title('Where a core\'s cycles go')
    ax[1].set_ylim(0, 1.22 * max(bottom or [1]))
    ax[1].grid(alpha=0.3, axis='y')
    ax[1].legend(fontsize=7.5, ncol=3, loc='upper left')
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot.png'), dpi=130)
    print(os.path.join(ROOT, 'plot.png'))


if __name__ == '__main__':
    main()
