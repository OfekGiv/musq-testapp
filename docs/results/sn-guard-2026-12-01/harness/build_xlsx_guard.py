#!/usr/bin/env python3
"""Workbook docs/results/sn-guard-2026-12-01.xlsx and plot.png from analyze_guard.py's analysis.json.
Plain values, native charts on them, a unique marker per line."""
import csv
import json
import os
import subprocess
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart import LineChart, Reference  # noqa: E402
from openpyxl.chart.marker import Marker  # noqa: E402
from openpyxl.styles import Font, PatternFill  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
XLSX = os.path.join(os.path.dirname(ROOT), 'sn-guard-2026-12-01.xlsx')
HEAD = PatternFill('solid', fgColor='E8EEF7')
COL = {'mu_sq': '2563eb', 'sw-sq': 'ea7a1e'}


def table(ws, row, title, heads, data, width=16, first=34):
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


def mean(v):
    v = [x for x in v if x is not None]
    return sum(v) / len(v) if v else None


def main():
    subprocess.run([sys.executable, os.path.join(HERE, 'analyze_guard.py')], check=True)
    A = json.load(open(os.path.join(ROOT, 'analysis.json')))
    T = A['table']
    by = {(t['block'], t['design'], t['work'], t['rate'], t['guard']): t for t in T}
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    lines = ['The PMD\'s overload guard of the placement by SN, 2026-12-02 (docs/results/sn-guard-2026-12-01, finding 72)',
             'The same app as finding 71 (responder_loop, MUSQ_BUILD=o3sn, one flow, one group of two lanes, burst 32, '
             'the PMD reads the SN and places by it). Guard on = the PMD\'s default (devarg mu_sq_sn_guard); off = '
             'mu_sq_sn_guard=0.',
             'D: both lane cores stop polling for 1 ms every 2 s. O: a load above the maximum. Forwarded = the port\'s '
             'TX rate, the mean of the seconds with the load there; 2 runs a point. A run with any response out of '
             'order fails.']
    for i, ln in enumerate(lines, 1):
        ws.cell(row=i, column=1, value=ln)
    ws['A1'].font = Font(bold=True, size=12)
    rows, nxt = [], 5
    for blk, title in (('D', 'D: 1 ms stalls every 2 s'), ('O', 'O: above the maximum')):
        data = []
        for key in sorted({(t['design'], t['work'], t['rate']) for t in T if t['block'] == blk},
                          key=lambda k: (k[0], k[1] != 'w0', k[2])):
            on, off = by.get((blk,) + key + ('on',)), by.get((blk,) + key + ('off',))
            if not (on and off):
                continue
            data.append((f"{key[0]} 1x2, {on['work_label']}", key[2], mean(on['forwarded']), mean(off['forwarded']),
                         min(x for x in on['tx_min'] if x is not None), min(x for x in off['tx_min'] if x is not None),
                         mean(on['matched_pct']), mean(off['matched_pct']), sum(1 for x in on['reorders'] if x),
                         sum(1 for x in off['reorders'] if x), sum(on['late']) / len(on['late']),
                         sum(on['gap_slots']) / len(on['gap_slots']), sum(off['gap_slots']) / len(off['gap_slots']),
                         sum(on['pad_slots']) / len(on['pad_slots']), max(on['stranded']), max(off['stranded'])))
        _, _, nxt = table(ws, nxt, title,
                          ['case', 'offered Mpps', 'forwarded, guard on', 'guard off', 'lowest second, on', 'off',
                           'matched %, on', 'off', 'runs out of order, on (of 2)', 'off', 'late a run, on',
                           'empty slots a run, on', 'off', 'round pads a run, on', 'stranded at the end, on', 'off'], data)
        rows.append(data)
    table(ws, nxt, 'M: the strict maxima with the guard on, beside finding 71\'s without it (the guard did not exist)',
          ['case, work', 'Mpps, guard on', 'finding 71', 'cycles a packet a core', 'finding 71', 'locked loads a packet',
           'finding 71', 'ownership requests answered HITM', 'finding 71', 'HITM loads', 'finding 71', 'order'],
          [(f"{m['label'].replace(', guard on', '')}, {m['work_label']}", m['mpps'], m['mpps_f71'], m['cyc'], m['cyc_f71'],
            m['lock_ld'], m['lock_ld_f71'], m['rfo_hitm'], m['rfo_hitm_f71'], m['hitm_ld'], m['hitm_ld_f71'], m['order'])
           for m in A['maxima']])
    # the seconds of the disturbance runs at the no-work maxima, as cells with a native line chart
    wl = wb.create_sheet('Seconds')
    cols, names = [], []
    for des, rate in (('mu_sq', 40.0), ('sw-sq', 33.25)):
        for g in ('on', 'off'):
            t = by.get(('D', des, 'w0', rate, g))
            if t:
                cols.append(t['series'][0])
                names.append(f'{des} {rate:g} Mpps, guard {g}')
    n = max(len(c) for c in cols) if cols else 0
    l0, l1, _ = table(wl, 1, 'D, no work, the first run: the port\'s TX rate second by second (Mpps)',
                      ['second'] + names, [(i + 1,) + tuple(c[i] if i < len(c) else None for c in cols) for i in range(n)],
                      width=26, first=10)
    if n:
        lc = LineChart()
        lc.title, lc.y_axis.title, lc.x_axis.title = 'TX rate through 1 ms stalls every 2 s', 'Mpps', 'second'
        lc.add_data(Reference(wl, min_col=2, max_col=1 + len(cols), min_row=l0 - 1, max_row=l1), titles_from_data=True)
        lc.set_categories(Reference(wl, min_col=1, min_row=l0, max_row=l1))
        for s, sym, col in zip(lc.series, ('circle', 'x', 'square', 'triangle'), ('2563eb', '1e3a8a', 'ea7a1e', '9a3412')):
            s.marker = Marker(symbol=sym, size=8)
            s.marker.graphicalProperties.solidFill = col
            s.graphicalProperties.line.solidFill = col
        lc.height, lc.width = 9, 18
        wl.add_chart(lc, 'G2')
    wf = wb.create_sheet('Fixed runs')
    keys = [k for k in A['fixed'][0] if k != 'tx_series'] + ['tx_series']
    table(wf, 1, 'Every run of blocks D and O', keys,
          [tuple(' '.join(f'{x:g}' for x in f[k]) if k == 'tx_series' else f[k] for k in keys) for f in A['fixed']])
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

    fig, ax = plt.subplots(1, 3, figsize=(19, 5.6))
    for (des, rate), (m_on, m_off) in zip((('mu_sq', 40.0), ('sw-sq', 33.25)), (('o', 'x'), ('s', '^'))):
        for g, mk, ls in (('on', m_on, '-'), ('off', m_off, '--')):
            t = by.get(('D', des, 'w0', rate, g))
            if t:
                y = t['series'][0]
                ax[0].plot(range(1, len(y) + 1), y, marker=mk, markersize=8, linestyle=ls, color='#' + COL[des],
                           label=f'{des} at {rate:g} Mpps, guard {g}')
    ax[0].set_xlabel('second of the run')
    ax[0].set_ylabel('TX rate, Mpps')
    ax[0].set_title('Both lane cores stall 1 ms every 2 s (no work, at the maximum)')
    ax[0].set_ylim(0, 46)
    ax[0].grid(alpha=0.3)
    ax[0].legend(fontsize=8, loc='center right')
    for a, des, marks in ((ax[1], 'mu_sq', ('o', 'x')), (ax[2], 'sw-sq', ('s', '^'))):
        rates = sorted({t['rate'] for t in T if t['block'] == 'O' and t['design'] == des and t['work'] == 'w0'})
        for g, mk, ls in (('on', marks[0], '-'), ('off', marks[1], '--')):
            y = [mean(by[('O', des, 'w0', r, g)]['forwarded']) for r in rates]
            a.plot(rates, y, marker=mk, markersize=8, linestyle=ls, color='#' + COL[des], label=f'guard {g}')
            for xx, yy in zip(rates, y):
                a.annotate(f'{yy:.1f}', (xx, yy), textcoords='offset points', xytext=(0, 8 if g == 'on' else -14),
                           ha='center', fontsize=8)
        a.set_xlabel('offered, Mpps (above the maximum)')
        a.set_ylabel('forwarded, Mpps')
        a.set_title(f'{des} 1x2, no work: a load above the maximum')
        a.set_ylim(0, 46)
        a.grid(alpha=0.3)
        a.legend(fontsize=8, loc='lower left')
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot.png'), dpi=130)
    print(os.path.join(ROOT, 'plot.png'))


if __name__ == '__main__':
    main()
