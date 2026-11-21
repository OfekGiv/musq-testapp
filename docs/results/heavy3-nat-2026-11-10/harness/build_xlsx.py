#!/usr/bin/env python3
"""Workbook of the 3-heavy-flow NAT test: docs/results/heavy3-nat-2026-11-10.xlsx, and plot.png.

From runs.csv (heavy3.py). Measured numbers only, as plain values (no LibreOffice on the hosts); native Excel
scatter charts on the tables' cells, every line with its own marker symbol (CLAUDE.md), the same in the PNG."""
import csv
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
import build_xlsx as B  # noqa: E402  (table, chart, add, cell helpers)

OUT = os.path.join(os.path.dirname(ROOT), 'heavy3-nat-2026-11-10.xlsx')
PNG = os.path.join(ROOT, 'plot.png')                # the max throughput, one bar per case
PNG_DETAIL = os.path.join(ROOT, 'plot-detail.png')  # forwarded, lost, busiest core against offered
CASES = ['rss2', 'musq2x2', 'swsq2x2']
KIND = {'rss2': 'rss', 'musq2x2': 'musq', 'swsq2x2': 'swsq'}
LABEL = {'rss2': 'RSS2 (2 cores)', 'musq2x2': 'MUSQ2x2 (4 cores)', 'swsq2x2': 'SWSQ2x2 stride (4 cores)'}
MARK = {'rss2': 'D', 'musq2x2': 's', 'swsq2x2': 'o'}


def load():
    with open(os.path.join(ROOT, 'runs.csv')) as f:
        rows = [{k: B.num(v) for k, v in r.items()} for r in csv.DictReader(f)]
    return [r for r in rows if r['block'] == 'main']


def per_core(s):
    return [float(x) for x in str(s).split('/') if x not in ('', 'None')]


def summarise(rows):
    """Mean of the runs at each (case, target)."""
    acc = defaultdict(list)
    for r in rows:
        acc[(r['case'], r['target_mpps'])].append(r)
    out = []
    for (case, t), rr in sorted(acc.items(), key=lambda kv: (CASES.index(kv[0][0]), kv[0][1])):
        n = len(rr)
        mean = lambda k: sum(float(x[k] or 0) for x in rr) / n  # noqa: E731
        cpu = [max(per_core(x['cpu_per_core']) or [0]) for x in rr]
        load = [max(per_core(x['rx_per_core_mpps']) or [0]) for x in rr]
        out.append(dict(case=case, label=LABEL[case], target_mpps=t, runs=n,
                        passed=sum(1 for x in rr if x['pass'] in (True, 'yes')),
                        limits=', '.join(sorted({str(x['limit']) for x in rr if x['limit']})) or '-',
                        whole_run=', '.join(sorted({str(x['whole_run_limit']) for x in rr if x['whole_run_limit']})) or '-',
                        offered_mpps=mean('offered_mpps'), forwarded_mpps=mean('forwarded_mpps'),
                        steady_nic_tx_mpps=mean('steady_nic_tx_mpps'),
                        steady_lost_pct=100 * sum(float(x['steady_rx_missed'] or 0) for x in rr) /
                        max(1.0, sum(float(x['offered_mpps']) * 1e6 * float(x['steady_windows'] or 0) for x in rr)),
                        steady_refused=mean('steady_refused'), stranded=mean('stranded'),
                        busiest_core_mpps=sum(load) / n, busiest_core_share=mean('busiest_core_share'),
                        busiest_cpu=sum(cpu) / n, cyc_per_pkt=mean('cyc_per_pkt'),
                        cpu_per_core=rr[-1]['cpu_per_core'], rx_per_core_mpps=rr[-1]['rx_per_core_mpps'],
                        group_shares=rr[-1]['group_shares'] or '-', req_lost=mean('req_lost'),
                        bad_syndrome=sum(float(x['bad_syndrome'] or 0) for x in rr),
                        nf_miss=sum(float(x['nf_miss'] or 0) for x in rr)))
    return out


def maxima(summ):
    out = []
    for case in CASES:
        pts = [s for s in summ if s['case'] == case]
        ok = [s for s in pts if s['passed'] == s['runs']]
        best = max(ok, key=lambda s: s['target_mpps']) if ok else None
        above = [s for s in pts if best is None or s['target_mpps'] > best['target_mpps']]
        nxt = min(above, key=lambda s: s['target_mpps']) if above else None
        top = max(pts, key=lambda s: s['forwarded_mpps']) if pts else None
        out.append(dict(label=LABEL[case], max_mpps=best['target_mpps'] if best else None,
                        fwd_at_max=best['forwarded_mpps'] if best else None,
                        busiest_core_at_max=best['busiest_core_mpps'] if best else None,
                        cpu_at_max=best['busiest_cpu'] if best else None,
                        next_mpps=nxt['target_mpps'] if nxt else None, next_limit=nxt['limits'] if nxt else '',
                        next_passed=f"{nxt['passed']}/{nxt['runs']}" if nxt else '',
                        top_fwd=top['forwarded_mpps'] if top else None,
                        top_at=top['target_mpps'] if top else None))
    return out


SUM_COLS = [('Case', 'label', None), ('Target, Mpps', 'target_mpps', '0.0'), ('Runs', 'runs', '0'),
            ('Passed (steady)', 'passed', '0'), ('What failed (steady)', 'limits', None),
            ('Whole run (start, stranded)', 'whole_run', None), ('Offered, Mpps', 'offered_mpps', '0.00'),
            ('Forwarded, Mpps', 'forwarded_mpps', '0.00'), ('NIC TX steady, Mpps', 'steady_nic_tx_mpps', '0.00'),
            ('Lost in steady windows, %', 'steady_lost_pct', '0.000'), ('Refused in steady windows', 'steady_refused', '#,##0'),
            ('Stranded at the end', 'stranded', '#,##0'), ('Busiest core, Mpps', 'busiest_core_mpps', '0.00'),
            ('Busiest core share', 'busiest_core_share', '0.000'), ('Busiest core CPU busy %', 'busiest_cpu', '0.0'),
            ('Busy cycles per packet (mean of cores)', 'cyc_per_pkt', '0'), ('CPU busy % per core (last run)', 'cpu_per_core', None),
            ('RX per core, Mpps (last run)', 'rx_per_core_mpps', None), ('Group shares', 'group_shares', None),
            ('Requester lost (mean)', 'req_lost', '#,##0'), ('Bad syndromes', 'bad_syndrome', '0'), ('NF misses', 'nf_miss', '0')]
MAX_COLS = [('Case', 'label', None), ('Highest rate, both runs pass, Mpps', 'max_mpps', '0.0'),
            ('Forwarded there', 'fwd_at_max', '0.00'), ('Busiest core there, Mpps', 'busiest_core_at_max', '0.00'),
            ('Busiest core CPU %', 'cpu_at_max', '0.0'), ('Next rate', 'next_mpps', '0.0'),
            ('Passed there', 'next_passed', None), ('What failed there', 'next_limit', None),
            ('Most forwarded in any point, Mpps', 'top_fwd', '0.00'), ('at target', 'top_at', '0.0')]


def build(rows):
    summ = summarise(rows)
    mx = maxima(summ)
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    ws.column_dimensions['A'].width = 140
    for i, t in enumerate([
        '3 heavy flows through the DUT as NAT: RSS2 (2 cores), MUSQ2x2 and SWSQ2x2 stride (4 cores) '
        '(docs/results/heavy3-nat-2026-11-10/README.md).',
        'Requester: 3 flows (sources 1.1.1.1-3, one NIC ESP SA each, destination 2.2.2.2, ports 1025 -> 12345, 128 B), 2 '
        'lcores per flow. DUT: the NIC decrypts and strips the ESP shim (--esp-decap nic), static NAT 2.2.2.2 -> '
        '10.0.0.1 (--nf nat), --work header, -O3, 1 packet per WQE. The flows split 2:1: 2/3 of the load on one RSS '
        'core and on one mu_sq / stride group (2 lanes).',
        'Pass (throughput): nothing missed at RX and nothing refused at TX in the steady windows, offered >= 98 % of the '
        'target. Whole-run losses (start of traffic) and stranded packets are listed apart. Order not measured (the '
        'decap removes the SN).'], 1):
        B.cell(ws, i, 1, t, wrap=True)
    ws = wb.create_sheet('Max throughput')
    cm, r1, r2 = B.table(ws, 1, MAX_COLS, mx, 'Where each case stops (2 runs per rate)')
    bar_chart(ws, cm, r1, r2)
    ws = wb.create_sheet('Throughput')
    cm, r1, r2 = B.table(ws, 1, MAX_COLS, mx, 'Where each case stops (2 runs per rate)')
    r = r2 + 3
    blocks = []
    for case in CASES:
        pts = [s for s in summ if s['case'] == case]
        if pts:
            cmp_, a1, a2 = B.table(ws, r, SUM_COLS, pts, LABEL[case])
            blocks.append((case, cmp_, a1, a2))
            r = a2 + 3
    for j, (key, yt) in enumerate((('forwarded_mpps', 'Forwarded (Mpps)'),
                                   ('steady_lost_pct', 'Lost in steady windows (% of offered)'),
                                   ('busiest_cpu', 'Busiest core, CPU busy %'),
                                   ('busiest_core_mpps', 'Busiest core, Mpps received'))):
        ch = B.chart(f'3 heavy flows, NAT: {yt.lower()} against offered', 'Offered (Mpps)', yt)
        for case, cmp_, a1, a2 in blocks:
            B.add(ch, ws, cmp_['offered_mpps'], cmp_[key], a1, a2, LABEL[case], KIND[case])
        ws.add_chart(ch, f'{B.L(len(SUM_COLS) + 2)}{2 + 26 * j}')
    allr = sorted(rows, key=lambda x: (CASES.index(x['case']), x['target_mpps'], x['rep']))
    cols = [(k, k, None) for k in rows[0].keys()] if rows else []
    if rows:
        B.table(wb.create_sheet('Runs'), 1, cols, allr, f'All {len(allr)} runs')
    wb.save(OUT)
    plot(summ)
    plot_max(mx)
    print(f'wrote {OUT}, {PNG} and {PNG_DETAIL}')
    for m in mx:
        print(m)


def plot(summ):
    col = {c: '#' + B.COLOR[KIND[c]] for c in CASES}
    fig, axes = plt.subplots(2, 2, figsize=(14, 10))
    panels = (('forwarded_mpps', 'Forwarded (Mpps)', 'A. Forwarded'),
              ('steady_lost_pct', 'Lost in steady windows (% of offered)', 'B. Lost at the DUT, steady windows'),
              ('busiest_core_mpps', 'Busiest core, Mpps received', 'C. Load on the busiest core'),
              ('busiest_cpu', 'Busiest core, CPU busy %', 'D. CPU of the busiest core'))
    for ax, (key, yl, t) in zip(axes.flat, panels):
        for c in CASES:
            pts = [s for s in summ if s['case'] == c]
            if pts:
                ax.plot([s['offered_mpps'] for s in pts], [s[key] for s in pts], marker=MARK[c], ms=6, lw=1.6,
                        color=col[c], label=LABEL[c])
        if key == 'forwarded_mpps':
            lo = min((s['offered_mpps'] for s in summ), default=0)
            hi = max((s['offered_mpps'] for s in summ), default=1)
            ax.plot([lo, hi], [lo, hi], color='#898781', lw=1, ls='--', marker='|', ms=8, label='forwarded = offered')
        ax.set_title(t, loc='left', fontweight='bold')
        ax.set_xlabel('Offered (Mpps), 3 flows split 2:1')
        ax.set_ylabel(yl)
        ax.set_ylim(bottom=0)
        ax.grid(True, color='#E1E0D9')
        ax.set_axisbelow(True)
        for sp in ('top', 'right'):
            ax.spines[sp].set_visible(False)
        if key == 'forwarded_mpps':
            ax.legend(frameon=False, fontsize=9)
    fig.suptitle('3 heavy flows through NIC ESP decap + NAT: RSS2, MUSQ2x2, SWSQ2x2 (2026-11-10)', x=0.06, ha='left',
                 fontsize=13)
    fig.tight_layout()
    fig.savefig(PNG_DETAIL, dpi=100)



def bar_chart(ws, cm, r1, r2):
    """Native Excel column chart of the maxima: one bar per case in its colour, the value on each bar."""
    from openpyxl.chart import BarChart
    from openpyxl.chart.label import DataLabelList
    from openpyxl.chart.series import DataPoint
    ch = BarChart()
    ch.type = 'col'
    ch.title = 'Max throughput, 3 heavy flows through NAT (highest rate where both runs lose nothing)'
    ch.y_axis.title = 'Mpps'
    ch.width, ch.height = 18, 11
    ch.legend = None
    ch.gapWidth = 80
    for ax in (ch.x_axis, ch.y_axis):
        ax.delete = False
    ch.y_axis.scaling.min = 0
    ch.y_axis.majorGridlines = B.ChartLines(spPr=B.GraphicalProperties(ln=B.LineProperties(solidFill=B.GRID, w=9525)))
    s = B.Series(B.Reference(ws, min_col=cm['max_mpps'], min_row=r1, max_row=r2), title='Max lossless, Mpps')
    for i, case in enumerate(CASES):
        pt = DataPoint(idx=i)
        pt.graphicalProperties = B.GraphicalProperties(solidFill=B.COLOR[KIND[case]])
        s.dPt.append(pt)
    s.dLbls = DataLabelList(showVal=True, showSerName=False, showCatName=False, showLegendKey=False)
    ch.series.append(s)
    ch.set_categories(B.Reference(ws, min_col=cm['label'], min_row=r1, max_row=r2))
    ws.add_chart(ch, f'{B.L(len(MAX_COLS) + 2)}2')


def plot_max(mx):
    fig, ax = plt.subplots(figsize=(8.5, 5.8))
    vals = [m['max_mpps'] or 0 for m in mx]
    base = vals[0] or 1
    ax.bar(range(len(mx)), vals, width=0.6, color=['#' + B.COLOR[KIND[c]] for c in CASES], edgecolor='white',
           linewidth=2, zorder=2)
    for i, (m, v) in enumerate(zip(mx, vals)):
        ax.text(i, v + 1.0, f'{v:g} Mpps', ha='center', fontsize=13, fontweight='bold', color='#1B2333')
        rel = '' if i == 0 else f'  ({v / base:.2f} x RSS2)'
        ax.text(i, v + 3.4, f"busiest core {m['busiest_core_at_max']:.1f} Mpps{rel}", ha='center', fontsize=9,
                color='#4A5568')
    ax.axhline(22, color='#898781', lw=1, ls='--', zorder=1)
    ax.set_xticks(range(len(mx)))
    ax.set_xticklabels(['RSS2\n2 cores', 'MUSQ2x2\n4 cores', 'SWSQ2x2 (stride)\n4 cores'], fontsize=11)
    ax.set_ylabel('Max throughput, Mpps (both runs lossless)')
    ax.set_ylim(0, max(vals) * 1.22)
    ax.grid(True, axis='y', color='#E1E0D9', zorder=0)
    ax.set_axisbelow(True)
    for sp in ('top', 'right'):
        ax.spines[sp].set_visible(False)
    fig.suptitle('3 heavy flows through NIC ESP decap + NAT: max throughput', x=0.125, y=0.975, ha='left',
                 fontweight='bold', fontsize=13)
    fig.text(0.125, 0.925, '128 B, flows split 2:1 over the cores / groups, 2 runs per rate, 2 Mpps steps (2026-11-10).\n'
             'Dashed line: the highest load asked for, 22 Mpps.', fontsize=9.5, color='#4A5568', va='top')
    fig.subplots_adjust(top=0.83)
    fig.savefig(PNG, dpi=110)


if __name__ == '__main__':
    build(load())
