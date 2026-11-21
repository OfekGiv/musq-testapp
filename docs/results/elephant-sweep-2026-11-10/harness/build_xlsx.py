#!/usr/bin/env python3
"""Workbook of the elephant-share sweep: docs/results/elephant-sweep-2026-11-10.xlsx, plot.png.

From points.csv / runs.csv (sweep.py) and traces/*.json (make_mix.py). Measured numbers only, as plain values;
native Excel charts on the tables' cells, every line with its own marker (CLAUDE.md), the same in the PNG.
Order figures come only from runs that lost nothing over the whole run (a start-of-traffic loss puts the lanes of
mu_sq / stride out of step for the rest of that run, finding 35); how many runs were left out is listed."""
import csv
import json
import os
import sys
from collections import defaultdict

import matplotlib

matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, '..', 'trace-nat-2026-11-07', 'harness'))
import build_xlsx as B  # noqa: E402

OUT = os.path.join(os.path.dirname(ROOT), 'elephant-sweep-2026-11-10.xlsx')
PNG = os.path.join(ROOT, 'plot.png')
KINDS = ('rss', 'musq', 'swsq')
NAME = {'rss': 'RSS', 'musq': 'mu_sq', 'swsq': 'stride'}
XL_MARK = {('rss', 1): 'diamond', ('musq', 1): 'square', ('swsq', 1): 'circle',
           ('rss', 2): 'triangle', ('musq', 2): 'x', ('swsq', 2): 'star'}
MPL_MARK = {('rss', 1): 'D', ('musq', 1): 's', ('swsq', 1): 'o', ('rss', 2): '^', ('musq', 2): 'X', ('swsq', 2): '*'}


def load(name):
    p = os.path.join(ROOT, name)
    if not os.path.exists(p):
        return []
    with open(p) as f:
        return [{k: B.num(v) for k, v in r.items()} for r in csv.DictReader(f)]


def yes(v):
    return v in (True, 'yes', 'True')


def label(kind, n, k):
    return f"{NAME[kind]} {'1x' if kind != 'rss' else ''}{n}{' cores' if kind == 'rss' else ''}" + \
        ('' if k == 1 else f', {k} elephants')


def enrich(points, runs):
    """Order at each point's max from the clean runs only, and how many runs were dropped for a whole-run loss."""
    by = defaultdict(list)
    for r in runs:
        by[(r['case'], r['share'], r['heavy'], r['sizes'], r['target_mpps'])].append(r)
    for p in points:
        rr = [r for r in by[(p['case'], p['share'], p['heavy'], p['sizes'], p['max_mpps'])] if yes(r['pass'])]
        clean = [r for r in rr if not r.get('whole_run_limit')]
        p['order_runs'] = len(clean)
        p['order_runs_dropped'] = len(rr) - len(clean)
        for k in ('flow_reorder_ppm', 'heavy_reorder_ppm', 'bg_reorder_ppm'):
            p[k + '_clean'] = sum(float(r[k]) for r in clean) / len(clean) if clean else None
        p['heavy_max_back'] = max((int(r['heavy_max_back'] or 0) for r in clean), default=None)
        p['kind'] = p['case'].rstrip('0123456789')
        p['n'] = int(p['case'][len(p['kind']):])
        p['label'] = label(p['kind'], p['n'], p['heavy'])
    return points


PT_COLS = [('Case', 'label', None), ('Elephants', 'heavy', '0'), ('Elephants\' share of packets', 'share', '0.00'),
           ('Heaviest flow\'s share', 'heaviest_flow_share', '0.000'), ('Max lossless, Mpps', 'max_mpps', '0.00'),
           ('Generator-bound', 'generator_bound', None), ('Next rate failed on', 'first_fail_limit', None),
           ('Busiest core share', 'busiest_core_share', '0.000'), ('Busiest core CPU %', 'cpu_max', '0.0'),
           ('Flow reorders per million (clean runs)', 'flow_reorder_ppm_clean', '0'),
           ('Elephants\' reorders per million', 'heavy_reorder_ppm_clean', '0'),
           ('Background reorders per million', 'bg_reorder_ppm_clean', '0'),
           ('Elephants\' max back', 'heavy_max_back', '0'), ('Clean runs', 'order_runs', '0'),
           ('Runs left out (whole-run loss)', 'order_runs_dropped', '0'), ('Runs in the search', 'runs', '0')]


def crossover(points, n):
    """The heaviest-flow share where each sprayed design's max passes RSS's (K = 1 points, linear between them)."""
    out = {}
    rss = sorted((p for p in points if p['kind'] == 'rss' and p['n'] == n and p['heavy'] == 1),
                 key=lambda p: p['heaviest_flow_share'])
    for kind in ('musq', 'swsq'):
        other = {p['share']: p for p in points if p['kind'] == kind and p['n'] == n and p['heavy'] == 1}
        prev = None
        for p in rss:
            o = other.get(p['share'])
            if o is None:
                continue
            d = o['max_mpps'] - p['max_mpps']
            if prev and prev[1] < 0 <= d:
                x0, d0 = prev
                x1 = p['heaviest_flow_share']
                out[kind] = x0 + (x1 - x0) * (-d0) / (d - d0)
                break
            if prev is None and d >= 0:
                out[kind] = p['heaviest_flow_share']
                break
            prev = (p['heaviest_flow_share'], d)
    return out


def build():
    points = enrich([p for p in load('points.csv') if p['sizes'] == 'fixed'], load('runs.csv'))
    runs = load('runs.csv')
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    ws.column_dimensions['A'].width = 140
    lines = [
        'Elephant-share sweep: RSS, mu_sq and stride sw-sq against how much of the load the heaviest flow carries '
        '(docs/results/elephant-sweep-2026-11-10/README.md).',
        'Traffic: the MAWI trace (50 M packets, 9.78 M flows) with K elephant flows mixed in to carry a share E of all '
        'packets (make_mix.py), 128 B frames, one NIC ESP SA (SN steering), decapsulated by the DUT NIC; static NAT; '
        'requester lcores paced at their share of the trace (--trace-pace proportional).',
        'Max lossless: nothing missed at RX or refused at TX in the steady windows, offered >= 98 % of the target; '
        'strict search, 3 of 3 at the max. Order: from runs without any whole-run loss.']
    for n in (2, 4):
        x = crossover(points, n)
        if x:
            lines.append(f'{n} cores: the sprayed design passes RSS at a heaviest-flow share of ' +
                         ', '.join(f'{NAME[k]} {v:.2f}' for k, v in x.items()))
    for i, t in enumerate(lines, 1):
        B.cell(ws, i, 1, t, wrap=True)
    for n in (2, 4):
        pts = [p for p in points if p['n'] == n]
        if not pts:
            continue
        ws = wb.create_sheet(f'{n} cores')
        r = 1
        series = []
        for kind in KINDS:
            for k in (1, 2):
                rows = sorted((p for p in pts if p['kind'] == kind and p['heavy'] == k),
                              key=lambda p: p['heaviest_flow_share'])
                if rows:
                    cm, r1, r2 = B.table(ws, r, PT_COLS, rows, rows[0]['label'])
                    series.append((kind, k, rows[0]['label'], cm, r1, r2))
                    r = r2 + 3
        for j, (key, yt, logy) in enumerate((('max_mpps', 'Max lossless throughput (Mpps)', False),
                                             ('busiest_core_share', 'Busiest core\'s share of the packets', False),
                                             ('heavy_reorder_ppm_clean', 'Elephants\' reorders per million', False))):
            ch = B.chart(f'{n} cores: {yt.lower()} against the heaviest flow\'s share', 'Heaviest flow\'s share of all packets',
                         yt, logy=logy)
            for kind, k, lab, cm, r1, r2 in series:
                if key == 'heavy_reorder_ppm_clean' and kind == 'rss':
                    continue
                B.add(ch, ws, cm['heaviest_flow_share'], cm[key], r1, r2, lab, kind, dash=None if k == 1 else 'dash')
                ch.series[-1].marker.symbol = XL_MARK[(kind, k)]
            ws.add_chart(ch, f'{B.L(len(PT_COLS) + 2)}{2 + 26 * j}')
    if runs:
        cols = [(k, k, None) for k in runs[0].keys()]
        B.table(wb.create_sheet('Runs'), 1, cols, runs, f'All {len(runs)} runs')
    wb.save(OUT)
    plot(points)
    print(f'wrote {OUT} and {PNG}')
    for n in (2, 4):
        print(n, 'crossover', crossover(points, n))


def plot(points):
    col = {k: '#' + B.COLOR[k] for k in KINDS}
    ns = sorted({p['n'] for p in points})
    fig, axes = plt.subplots(2, len(ns), figsize=(7.5 * len(ns), 10), squeeze=False)
    for c, n in enumerate(ns):
        for r, (key, yl, t) in enumerate((('max_mpps', 'Max lossless throughput (Mpps)', 'max throughput'),
                                          ('heavy_reorder_ppm_clean', 'Elephants\' reorders per million responses',
                                           'order of the elephants'))):
            ax = axes[r][c]
            for kind in KINDS:
                if key == 'heavy_reorder_ppm_clean' and kind == 'rss':
                    continue
                for k in (1, 2):
                    rows = sorted((p for p in points if p['n'] == n and p['kind'] == kind and p['heavy'] == k
                                   and p.get(key) is not None), key=lambda p: p['heaviest_flow_share'])
                    if rows:
                        ax.plot([p['heaviest_flow_share'] for p in rows], [p[key] for p in rows], color=col[kind],
                                marker=MPL_MARK[(kind, k)], ms=7, lw=1.8 if k == 1 else 1.2, ls='-' if k == 1 else '--',
                                label=label(kind, n, k))
            ax.set_title(f'{chr(65 + r * len(ns) + c)}. {n} cores: {t}', loc='left', fontweight='bold')
            ax.set_xlabel('Heaviest flow\'s share of all packets')
            ax.set_ylabel(yl)
            ax.set_ylim(bottom=0)
            ax.grid(True, color='#E1E0D9')
            ax.set_axisbelow(True)
            for sp in ('top', 'right'):
                ax.spines[sp].set_visible(False)
            ax.legend(frameon=False, fontsize=8.5)
    fig.suptitle('MAWI trace + elephant flows through NIC ESP decap + NAT: RSS vs mu_sq vs stride (2026-11-10)',
                 x=0.05, ha='left', fontsize=13)
    fig.tight_layout()
    fig.savefig(PNG, dpi=100)


if __name__ == '__main__':
    build()
