#!/usr/bin/env python3
"""Workbook and plot of the ESP receive-ceiling test (2026-11-27): docs/results/esp-ceiling-2026-11-27.xlsx and, in the
campaign directory, plot.png (forwarded and NIC buffer discards against offered, one line per case). Plain values,
native charts on those cells; a unique marker per line. Reads runs.csv (ec.py)."""
import csv
import os
import sys
from collections import defaultdict

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart import Reference, ScatterChart, Series  # noqa: E402
from openpyxl.chart.marker import Marker  # noqa: E402
from openpyxl.styles import Font, PatternFill  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RESULTS = os.path.dirname(ROOT)
sys.path.insert(0, HERE)
_argv, sys.argv = sys.argv, [sys.argv[0]]
import ec as O  # noqa: E402
sys.argv = _argv

XLSX = os.path.join(RESULTS, 'esp-ceiling-2026-11-27.xlsx')
HEAD = PatternFill('solid', fgColor='E8E8E4')
ORDER = ['mac', 'nosn', 'keep', 'none', 'rssi4', 'rssi16']
LABEL = {'mac': 'mac: decrypt + SN copy + decap (finding 63)', 'nosn': 'nosn: decrypt + decap, no SN copy',
         'keep': 'keep: decrypt only', 'none': 'none: no decryption',
         'rssi4': 'rssi4: RSS inner, decrypt + decap, LB', 'rssi16': 'rssi16: RSS inner (16 cores), LB'}
COLOR = {'mac': '#1e40af', 'nosn': '#7c3aed', 'keep': '#c2410c', 'none': '#15803d', 'rssi4': '#0e9aa7',
         'rssi16': '#0e9aa7'}
MPL_MK = {'mac': 'o', 'nosn': 's', 'keep': 'D', 'none': '^', 'rssi4': 'P', 'rssi16': 'X'}
XL_MK = {'mac': 'circle', 'nosn': 'square', 'keep': 'diamond', 'none': 'triangle', 'rssi4': 'x', 'rssi16': 'star'}
LADDER = ('main', 'down', 'refine', 'rerun')


def num(x, f=float):
    try:
        return f(x)
    except (TypeError, ValueError):
        return None


def load():
    rows = [r for r in csv.DictReader(open(O.RUNS)) if r['phase'] in LADDER]
    for r in rows:
        r['rate'] = float(r['target_mpps'])
        r['ok'] = r['pass'] == 'True'
        for k in ('offered_mpps', 'forwarded_mpps', 'cpu_max', 'steady_nic_tx_mpps'):
            r[k] = num(r[k])
        w = num(r['steady_windows'], int) or 1
        r['disc_mpps'] = (num(r['steady_nic_discards'], int) or 0) / w / 1e6
        r['missed_mpps'] = (num(r['steady_rx_missed'], int) or 0) / w / 1e6
    by = defaultdict(list)
    for r in rows:
        by[r['case']].append(r)
    return {c: by[c] for c in ORDER if c in by}


def summarize(rs):
    at = defaultdict(list)
    for r in rs:
        at[r['rate']].append(r)
    both = [x for x, rr in at.items() if all(r['ok'] for r in rr)]
    best = max(both) if both else None
    fails = sorted(x for x, rr in at.items() if best is not None and x > best)
    first = at[fails[0]] if fails else []
    gen = bool(first) and all('GEN' in r['limit'] and not ({'TX', 'RX', 'LATE'} & set(r['limit'].split('+')))
                              for r in first)
    top = max(at)
    fwd_top = max(r['forwarded_mpps'] for r in at[top])
    lim = ', '.join(sorted({r['limit'] for r in first if r['limit']})) if first else ''
    cpu = max((r['cpu_max'] for r in at.get(best, []) if r['cpu_max'] is not None), default=None)
    return dict(best=best, gen=gen, first_fail=fails[0] if fails else None, limit=lim, top=top, fwd_top=fwd_top,
                cpu=cpu, runs=len(rs))


def means(rs):
    at = defaultdict(list)
    for r in rs:
        at[r['rate']].append(r)
    out = []
    for x in sorted(at):
        rr = at[x]
        m = lambda k: sum(r[k] for r in rr) / len(rr)  # noqa: E731
        out.append(dict(rate=x, offered=m('offered_mpps'), fwd=m('forwarded_mpps'), disc=m('disc_mpps'),
                        missed=m('missed_mpps'), cpu=m('cpu_max'), n=len(rr), passed=sum(r['ok'] for r in rr),
                        limits='; '.join(r['limit'] or 'pass' for r in rr)))
    return out


def header(ws, row, cols):
    for i, c in enumerate(cols, 1):
        cell = ws.cell(row=row, column=i, value=c)
        cell.font = Font(bold=True)
        cell.fill = HEAD


def widths(ws, w):
    for i, x in enumerate(w, 1):
        ws.column_dimensions[get_column_letter(i)].width = x


def build():
    by = load()
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    ws['A1'] = 'Where is the ESP receive ceiling of 4 mu_sq rings? (2026-11-27): 4 heavy flows, 4 SAs, 162 B ESP'
    ws['A1'].font = Font(bold=True)
    ws['A2'] = ('Max = the highest rate where both runs passed the steady rule (TX, RX + NIC discards, late, GEN); '
                '">=" = the generator was the limit above it.')
    cols = ['Case', 'NIC chain', 'Max lossless (Mpps)', 'Generator-bound above', 'First failing rate', 'Its limits',
            'Highest offered', 'Forwarded there', 'Busiest core at max (%)', 'Runs']
    header(ws, 4, cols)
    for i, (c, rs) in enumerate(by.items(), 5):
        s = summarize(rs)
        for j, v in enumerate([c, LABEL[c], s['best'], 'yes' if s['gen'] else 'no', s['first_fail'], s['limit'],
                               s['top'], round(s['fwd_top'], 2), s['cpu'] and round(s['cpu'], 1), s['runs']], 1):
            ws.cell(row=i, column=j, value=v)
    widths(ws, [9, 46, 12, 12, 12, 16, 10, 10, 12, 6])

    ld = wb.create_sheet('Load')
    ld['A1'] = 'Per case and rate: the mean of its runs (steady windows). Discards and misses in Mpps.'
    r0 = 3
    charts = []
    for c, rs in by.items():
        m = means(rs)
        ld.cell(row=r0, column=1, value=LABEL[c]).font = Font(bold=True)
        header(ld, r0 + 1, ['Target', 'Offered', 'Forwarded', 'NIC discards', 'RX missed', 'Busiest core %', 'Runs',
                            'Passed', 'Limits'])
        for k, x in enumerate(m, r0 + 2):
            for j, v in enumerate([x['rate'], round(x['offered'], 3), round(x['fwd'], 3), round(x['disc'], 3),
                                   round(x['missed'], 3), x['cpu'] and round(x['cpu'], 1), x['n'], x['passed'],
                                   x['limits']], 1):
                ld.cell(row=k, column=j, value=v)
        charts.append((c, r0 + 2, r0 + 1 + len(m)))
        r0 += len(m) + 4
    widths(ld, [9, 9, 10, 12, 10, 13, 6, 7, 30])
    for col, title, anchor in ((3, 'Forwarded against offered (Mpps)', 'K3'),
                               (4, 'NIC buffer discards against offered (Mpps)', 'K24')):
        ch = ScatterChart()
        ch.title = title
        ch.style = 13
        ch.x_axis.title = 'Offered (Mpps)'
        ch.y_axis.title = 'Mpps'
        ch.height, ch.width = 10, 18
        for c, a, b in charts:
            xs = Reference(ld, min_col=2, min_row=a, max_row=b)
            ys = Reference(ld, min_col=col, min_row=a, max_row=b)
            s = Series(ys, xs, title=c)
            s.marker = Marker(symbol=XL_MK[c], size=7)
            s.graphicalProperties.line.solidFill = COLOR[c][1:]
            s.marker.graphicalProperties.solidFill = COLOR[c][1:]
            ch.series.append(s)
        ld.add_chart(ch, anchor)

    rw = wb.create_sheet('Runs')
    keys = O.COLS
    header(rw, 1, keys)
    for i, r in enumerate(csv.DictReader(open(O.RUNS)), 2):
        for j, k in enumerate(keys, 1):
            v = r.get(k, '')
            f = num(v)
            rw.cell(row=i, column=j, value=f if f is not None and v not in ('True', 'False') else v)
    wb.save(XLSX)
    print('wrote', XLSX)

    fig, ax = plt.subplots(1, 2, figsize=(12, 4.6))
    for c, rs in by.items():
        m = means(rs)
        xo = [x['offered'] for x in m]
        ax[0].plot(xo, [x['fwd'] for x in m], marker=MPL_MK[c], color=COLOR[c], label=LABEL[c])
        ax[1].plot(xo, [x['disc'] for x in m], marker=MPL_MK[c], color=COLOR[c], label=LABEL[c])
    lo = min(x['offered'] for rs in by.values() for x in means(rs))
    hi = max(x['offered'] for rs in by.values() for x in means(rs))
    ax[0].plot([lo, hi], [lo, hi], color='#999', lw=0.8, ls=':', label='forwarded = offered')
    ax[0].set(xlabel='Offered (Mpps)', ylabel='Forwarded (Mpps)', title='Forwarded')
    ax[1].set(xlabel='Offered (Mpps)', ylabel='NIC buffer discards (Mpps, steady)', title='NIC receive-buffer discards')
    for a in ax:
        a.grid(alpha=0.3)
    ax[0].legend(fontsize=8, loc='upper left')
    fig.suptitle('4 heavy flows, 4 SAs, 128 B (162 B ESP): which NIC stage sets the ~69 Mpps ceiling', fontsize=11)
    fig.tight_layout()
    out = os.path.join(ROOT, 'plot.png')
    fig.savefig(out, dpi=130)
    print('wrote', out)


if __name__ == '__main__':
    build()
