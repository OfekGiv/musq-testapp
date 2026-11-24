#!/usr/bin/env python3
"""Workbook and plots of experiment E2 (one core driving L lanes): ../../one-core-lanes-2026-11-21.xlsx (Summary,
Rates, Runs, Charts; values only, native charts), ../plot.png (the maxima) and ../plot-detail.png (forwarded and
busy cycles a packet against the offered rate)."""
import csv
import os
from collections import defaultdict
from statistics import mean

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart import BarChart, Reference, ScatterChart, Series  # noqa: E402
from openpyxl.chart.label import DataLabelList  # noqa: E402
from openpyxl.chart.marker import Marker  # noqa: E402
from openpyxl.styles import Alignment, Font, PatternFill  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
XLSX = os.path.join(os.path.dirname(ROOT), 'one-core-lanes-2026-11-21.xlsx')
# case, label, colour, excel marker, matplotlib marker, dash: a unique marker per line
CASES = [('rss1', 'RSS, 1 core (plain queue)', '17A2A2', 'circle', 'o', '-'),
         ('musq1c2', 'mu_sq, 1 core x 2 lanes', '1F5FAF', 'square', 's', '-'),
         ('musq1c4', 'mu_sq, 1 core x 4 lanes', '1F5FAF', 'triangle', '^', '--'),
         ('musq1c8', 'mu_sq, 1 core x 8 lanes', '1F5FAF', 'diamond', 'D', ':')]
DASH = {':': 'sysDot', '--': 'dash', '-': 'solid'}
HEAD = PatternFill('solid', fgColor='E8E8E4')


def rows(name):
    p = os.path.join(ROOT, name)
    return list(csv.DictReader(open(p))) if os.path.exists(p) else []


def n(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def cell(ws, r, c, v, bold=False, fmt=None, fill=None, wrap=False):
    x = ws.cell(row=r, column=c, value=v)
    x.font = Font(bold=bold, size=10)
    if fmt:
        x.number_format = fmt
    if fill:
        x.fill = fill
    x.alignment = Alignment(wrap_text=wrap, vertical='top')
    return x


def table(ws, r0, hdr, data, fmts=None, widths=None):
    for c, h in enumerate(hdr, 1):
        cell(ws, r0, c, h, bold=True, fill=HEAD, wrap=True)
    for i, row in enumerate(data, r0 + 1):
        for c, v in enumerate(row, 1):
            cell(ws, i, c, v, fmt=(fmts[c - 1] if fmts else None))
    if widths:
        for c, w in enumerate(widths, 1):
            ws.column_dimensions[ws.cell(row=r0, column=c).column_letter].width = w
    return r0 + len(data)


def load():
    """case -> {rate: aggregate of its runs}"""
    d = defaultdict(lambda: defaultdict(list))
    for r in rows('runs-E2.csv'):
        d[r['case']][round(n(r['target_mpps']), 2)].append(r)
    out = {}
    for case, by in d.items():
        out[case] = {}
        for rate, rr in by.items():
            out[case][rate] = dict(
                runs=len(rr), passes=sum(r['verdict'] == 'True' for r in rr),
                limit='/'.join(sorted({r['verdict_limit'] for r in rr if r['verdict_limit']})),
                offered=mean(n(r['offered_mpps']) for r in rr), fwd=mean(n(r['forwarded_mpps']) for r in rr),
                cpu=mean(n(r['cpu_max']) for r in rr), cyc=mean(n(r['cyc_per_pkt']) for r in rr),
                refused=mean(n(r['tx_refused_pct']) for r in rr), rxlost=mean(n(r['rx_lost_pct']) for r in rr),
                reorders=max(n(r['sn_reorders']) for r in rr), stranded=max(n(r['stranded']) for r in rr),
                burst=mean(n(r['avg_rx_burst']) for r in rr))
    return out


def summary(d):
    """Per case: the highest rate both runs pass, and the first rate above it."""
    out = []
    for case, label, *_ in CASES:
        by = d.get(case, {})
        ok = [r for r in sorted(by) if by[r]['passes'] == by[r]['runs']]
        top = max(ok) if ok else None
        above = [r for r in sorted(by) if top is not None and r > top]
        nxt = above[0] if above else None
        most = max((by[r]['fwd'] for r in by), default=0)
        out.append(dict(case=case, label=label, top=top, at=by.get(top), nxt=nxt, at_next=by.get(nxt), most=most))
    return out


def line_chart(ws, title, xcol, ycol, groups, anchor, ytitle):
    ch = ScatterChart()
    ch.title, ch.style, ch.height, ch.width = title, 13, 9.5, 17
    ch.x_axis.title, ch.y_axis.title = 'Offered (Mpps)', ytitle
    ch.x_axis.delete = ch.y_axis.delete = False
    for label, color, sym, dash, r0, r1 in groups:
        s = Series(Reference(ws, min_col=ycol, min_row=r0, max_row=r1), Reference(ws, min_col=xcol, min_row=r0, max_row=r1),
                   title=label)
        s.marker = Marker(symbol=sym, size=8)
        s.marker.graphicalProperties.solidFill = color
        s.marker.graphicalProperties.line.solidFill = color
        s.graphicalProperties.line.solidFill = color
        s.graphicalProperties.line.dashStyle = DASH[dash]
        s.graphicalProperties.line.width = 19050
        ch.series.append(s)
    ws.add_chart(ch, anchor)


def build(d):
    sm = summary(d)
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    cell(ws, 1, 1, 'Experiment E2, 2026-11-21: one DUT core driving a mu_sq ring of L lanes through L TX queues '
                   '(--tx-lanes L, one RX queue), against one plain core. 0 ns of work, -O3, 1 packet per WQE; mu_sq: one '
                   'NIC-ESP SA, 162 B on the wire, ESP kept to the app; RSS: plain UDP, 128 B. Step-up by 2 Mpps, 2 runs a '
                   'rate; max = the highest rate both runs pass (no TX refusals, RX misses or NIC discards in the steady '
                   'windows, offered >= 98 %).', bold=True, wrap=True)
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=11)
    ws.row_dimensions[1].height = 54
    hdr = ['Case', 'Max, both runs pass (Mpps)', 'CPU % at the max', 'Busy cyc/pkt at the max', 'Next rate (Mpps)',
           'Limit there', 'Forwarded there (Mpps)', 'CPU % there', 'Busy cyc/pkt there', 'Most forwarded (Mpps)',
           'Reorders (max of all runs)']
    data = []
    for x in sm:
        a, b = x['at'] or {}, x['at_next'] or {}
        allr = d.get(x['case'], {})
        data.append([x['label'], x['top'], a.get('cpu'), a.get('cyc'), x['nxt'], b.get('limit'), b.get('fwd'), b.get('cpu'),
                     b.get('cyc'), x['most'], max((v['reorders'] for v in allr.values()), default=0)])
    table(ws, 3, hdr, data, [None, '0.0', '0.0', '0.0', '0.0', None, '0.00', '0.0', '0.0', '0.00', '0'],
          [28, 12, 10, 12, 10, 10, 12, 10, 12, 12, 12])

    w = wb.create_sheet('Rates')
    hdr = ['Case', 'Target (Mpps)', 'Offered (Mpps)', 'Forwarded (Mpps)', 'Passes', 'Runs', 'Limit', 'CPU %', 'Busy cyc/pkt',
           'TX refused %', 'RX lost %', 'Avg RX burst', 'Reorders (max)', 'Stranded (max)']
    data = []
    for case, label, *_ in CASES:
        for rate in sorted(d.get(case, {})):
            v = d[case][rate]
            data.append([label, rate, v['offered'], v['fwd'], v['passes'], v['runs'], v['limit'], v['cpu'], v['cyc'],
                         v['refused'], v['rxlost'], v['burst'], v['reorders'], v['stranded']])
    table(w, 1, hdr, data, [None, '0.0', '0.00', '0.00', '0', '0', None, '0.0', '0.0', '0.000', '0.000', '0.0', '0', '0'],
          [28, 9, 9, 10, 7, 6, 8, 7, 9, 9, 9, 9, 9, 9])
    w.freeze_panes = 'B2'

    w = wb.create_sheet('Runs')
    keep = ['time', 'case', 'lanes', 'target_mpps', 'tag', 'verdict', 'verdict_limit', 'offered_mpps', 'forwarded_mpps',
            'tx_refused_pct', 'rx_lost_pct', 'cpu_avg', 'cpu_max', 'cyc_per_pkt', 'avg_rx_burst', 'refused_whole_run',
            'rx_lost_whole_run', 'stranded', 'sn_reorders', 'sn_max_back', 'sn_gap_pkts', 'steady_windows',
            'steady_refused', 'steady_rx_missed', 'steady_nic_discards', 'req_rx_missed', 'sqn_top']
    text = {'time', 'case', 'tag', 'verdict', 'verdict_limit', 'sqn_top'}
    allr = rows('runs-SMOKE.csv') + rows('runs-E2.csv')
    table(w, 1, keep, [[x.get(k, '') if k in text else n(x.get(k)) for k in keep] for x in allr])
    w.freeze_panes = 'A2'

    w = wb.create_sheet('Charts')
    table(w, 1, ['Line', 'Offered (Mpps)', 'Forwarded (Mpps)', 'Busy cyc/pkt', 'CPU %'], [])
    r, groups = 2, []
    for case, label, color, sym, _, dash in CASES:
        r0 = r
        for rate in sorted(d.get(case, {})):
            v = d[case][rate]
            for c, val in enumerate([label, v['offered'], v['fwd'], v['cyc'], v['cpu']], 1):
                cell(w, r, c, val, fmt='0.00' if c in (2, 3) else '0.0' if c > 3 else None)
            r += 1
        if r > r0:
            groups.append((label, color, sym, dash, r0, r - 1))
    w.column_dimensions['A'].width = 30
    line_chart(w, 'Forwarded against offered', 2, 3, groups, 'G2', 'Forwarded (Mpps)')
    line_chart(w, 'Busy cycles a packet against offered', 2, 4, groups, 'G22', 'Busy cycles a packet')
    r += 2
    b0 = r
    table(w, r, ['Case', 'Max, both runs pass (Mpps)'], [])
    r += 1
    for x in sm:
        cell(w, r, 1, x['label'])
        cell(w, r, 2, x['top'] or 0, fmt='0.0')
        r += 1
    bar = BarChart()
    bar.title, bar.style, bar.height, bar.width = 'Max lossless rate of one core', 10, 9.5, 17
    bar.y_axis.title = 'Mpps'
    bar.x_axis.delete = bar.y_axis.delete = False
    bar.add_data(Reference(w, min_col=2, min_row=b0, max_row=r - 1), titles_from_data=True)
    bar.set_categories(Reference(w, min_col=1, min_row=b0 + 1, max_row=r - 1))
    bar.dataLabels = DataLabelList()
    bar.dataLabels.showVal = True
    bar.legend = None
    w.add_chart(bar, 'G42')
    wb.save(XLSX)
    print('wrote', XLSX)
    return sm


def plots(d, sm):
    fig, ax = plt.subplots(figsize=(7.6, 4.8))
    labels = [x['label'].replace(', ', '\n') for x in sm]
    vals = [x['top'] or 0 for x in sm]
    bars = ax.bar(labels, vals, color=['#' + c[2] for c in CASES], width=0.6)
    for b, x in zip(bars, sm):
        a = x['at'] or {}
        ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 0.3,
                f"{b.get_height():g}\n{a.get('cyc', 0):.0f} cyc/pkt", ha='center', va='bottom', fontsize=9)
    ax.set_ylabel('Max lossless rate (Mpps)')
    ax.set_title('One core: a plain queue against a mu_sq ring of L lanes it drives alone')
    ax.set_ylim(0, max(vals + [1]) * 1.2)
    ax.grid(axis='y', alpha=0.3)
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot.png'), dpi=130)
    plt.close(fig)

    fig, axs = plt.subplots(1, 2, figsize=(13, 4.8))
    for ax, key, ylab in ((axs[0], 'fwd', 'Forwarded (Mpps)'), (axs[1], 'cyc', 'Busy cycles a packet')):
        for case, label, color, _, mk, dash in CASES:
            rs = sorted(d.get(case, {}))
            if rs:
                ax.plot([d[case][r]['offered'] for r in rs], [d[case][r][key] for r in rs], dash, marker=mk,
                        color='#' + color, ms=8, lw=1.6, label=label)
        ax.set_xlabel('Offered (Mpps)')
        ax.set_ylabel(ylab)
        ax.grid(alpha=0.3)
    axs[0].legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot-detail.png'), dpi=130)
    plt.close(fig)
    print('wrote plot.png, plot-detail.png')


if __name__ == '__main__':
    D = load()
    plots(D, build(D))
