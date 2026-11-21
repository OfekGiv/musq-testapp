#!/usr/bin/env python3
"""Workbook and plot of the --sn-recovery smoke (runs.csv): docs/results/drop-recovery-smoke-2026-11-21.xlsx
(Summary, Charts, Runs; values only, native bar charts) and plot.png. A run with a rerun (<tag>b, the template's
isolated-failure rule) is listed in Runs but replaced by the rerun in Summary."""
import csv
import os
from collections import defaultdict
from statistics import mean

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart import BarChart, Reference  # noqa: E402
from openpyxl.styles import Alignment, Font, PatternFill  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RUNS = os.path.join(ROOT, 'runs.csv')
XLSX = os.path.join(os.path.dirname(ROOT), 'drop-recovery-smoke-2026-11-21.xlsx')
PNG = os.path.join(ROOT, 'plot.png')
CASES = [('musq1x2', 'mu_sq 1x2', '1F5FAF'), ('swsq1x2s', 'stride 1x2', 'E07B1A')]  # mu_sq blue, stride orange
VARS = [(v, r) for v in ('clean', 'loss', 'stall') for r in ('off', 'on')]
HEAD = PatternFill('solid', fgColor='E8E8E4')


def n(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def load():
    rows = list(csv.DictReader(open(RUNS)))
    tags = {r['tag'] for r in rows}
    counted = [r for r in rows if r['tag'] + 'b' not in tags]
    return rows, counted


def agg(counted):
    g = defaultdict(list)
    for r in counted:
        g[(r['case'], r['variant'], r['r1'])].append(r)
    out = {}
    for k, rr in g.items():
        out[k] = dict(
            runs=len(rr), passed=sum(r['smoke_pass'] == 'True' for r in rr),
            reorders_ppm=mean(n(r['reorders_ppm']) for r in rr),
            sn_max_back=max(n(r['sn_max_back']) for r in rr),
            stranded=max(n(r['stranded']) for r in rr),
            injected=mean(n(r['l1_test_rx_lost']) for r in rr),
            gap1=mean(n(r['l1_sn_gap_slots']) for r in rr), gap0=mean(n(r['l0_sn_gap_slots']) for r in rr),
            rx_lost=mean(n(r['rx_lost_whole_run']) for r in rr),
            refused=mean(n(r['refused_whole_run']) for r in rr),
            skips=mean(n(r['l0_tx_skips']) + n(r['l1_tx_skips']) for r in rr),
            skip_fail=max(n(r['l0_skip_fail']) + n(r['l1_skip_fail']) for r in rr),
            late=max(n(r['l0_sn_late']) + n(r['l1_sn_late']) for r in rr),
            req_gaps=mean(n(r['sn_gap_pkts']) for r in rr),
            stalls=mean(n(r['l1_test_stalls']) for r in rr),
            cyc=mean(n(r['cyc_per_pkt']) for r in rr), cpu=mean(n(r['cpu_avg']) for r in rr),
            fwd=mean(n(r['forwarded_mpps']) for r in rr),
            fails='; '.join(sorted({r['smoke_fails'] for r in rr if r['smoke_fails']})))
    return out


def cell(ws, r, c, v, bold=False, fmt=None, fill=None, wrap=False):
    x = ws.cell(row=r, column=c, value=v)
    x.font = Font(bold=bold, size=10)
    if fmt:
        x.number_format = fmt
    if fill:
        x.fill = fill
    x.alignment = Alignment(wrap_text=wrap, vertical='top')
    return x


def summary(wb, a):
    ws = wb.active
    ws.title = 'Summary'
    cell(ws, 1, 1, '--sn-recovery smoke, 2026-11-21: one ring of 2 lanes, 8 Mpps, 162 B on the wire, one NIC-ESP SA; '
                   'loss = lane 1 loses every 10,000th packet before the app; stall = lane 1 stops polling 2 ms a '
                   'second (its RX ring overruns in the NIC). Means over the counted runs (a rerun replaces an isolated '
                   'failure); stranded, max back, skip fail and late are maxima.', bold=True, wrap=True)
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=19)
    ws.row_dimensions[1].height = 42
    hdr = ['Case', 'Variant', 'R1', 'Runs', 'Smoke pass', 'Forwarded Mpps', 'Reorders ppm', 'SN max back',
           'Stranded (max)', 'Lane 1 injected', 'Lane 1 SN gap slots', 'Lane 0 SN gap slots', 'NIC RX lost',
           'TX refused', 'Slots skipped', 'Skip fail (max)', 'Late (max)', 'Requester SN gap pkts', 'Busy cyc/pkt',
           'CPU %', 'Smoke failures']
    for c, h in enumerate(hdr, 1):
        cell(ws, 3, c, h, bold=True, fill=HEAD, wrap=True)
    r = 4
    for case, label, _ in CASES:
        for v, r1 in VARS:
            s = a.get((case, v, r1))
            if not s:
                continue
            vals = [label, v, r1, s['runs'], f"{s['passed']}/{s['runs']}", s['fwd'], s['reorders_ppm'],
                    s['sn_max_back'], s['stranded'], s['injected'], s['gap1'], s['gap0'], s['rx_lost'], s['refused'],
                    s['skips'], s['skip_fail'], s['late'], s['req_gaps'], s['cyc'], s['cpu'], s['fails']]
            fmts = [None, None, None, '0', None, '0.00', '#,##0', '#,##0', '#,##0', '#,##0', '#,##0', '#,##0',
                    '#,##0', '#,##0', '#,##0', '#,##0', '#,##0', '#,##0', '0', '0.0', None]
            for c, (x, f) in enumerate(zip(vals, fmts), 1):
                cell(ws, r, c, x, fmt=f, wrap=c == len(vals))
            r += 1
    for c, w in enumerate([11, 8, 5, 5, 7, 9, 10, 9, 9, 9, 10, 10, 9, 9, 9, 8, 7, 10, 8, 6, 50], 1):
        ws.column_dimensions[ws.cell(row=3, column=c).column_letter].width = w


def charts(wb, a):
    ws = wb.create_sheet('Charts')
    cols = [('Reorders ppm', 'reorders_ppm'), ('Stranded (max)', 'stranded'), ('Busy cyc/pkt', 'cyc')]
    r0 = 1
    # one data block per metric: rows = variants, columns = cases
    blocks = []
    for bi, (title, key) in enumerate(cols):
        top = r0 + bi * 9
        cell(ws, top, 1, title, bold=True, fill=HEAD)
        for ci, (_, label, _) in enumerate(CASES, 2):
            cell(ws, top, ci, label, bold=True, fill=HEAD)
        for vi, (v, r1) in enumerate(VARS, 1):
            cell(ws, top + vi, 1, f'{v}, R1 {r1}')
            for ci, (case, _, _) in enumerate(CASES, 2):
                s = a.get((case, v, r1))
                cell(ws, top + vi, ci, round(s[key], 1) if s else None)
        blocks.append((title, top))
    for i, (title, top) in enumerate(blocks):
        ch = BarChart()
        ch.type = 'col'
        ch.title = title
        ch.y_axis.title = title
        ch.x_axis.title = 'variant'
        ch.height, ch.width = 7.5, 16
        data = Reference(ws, min_col=2, max_col=1 + len(CASES), min_row=top, max_row=top + len(VARS))
        ch.add_data(data, titles_from_data=True)
        ch.set_categories(Reference(ws, min_col=1, min_row=top + 1, max_row=top + len(VARS)))
        for s, (_, _, color) in zip(ch.series, CASES):
            s.graphicalProperties.solidFill = color
            s.graphicalProperties.line.solidFill = color
        ws.add_chart(ch, f'E{1 + i * 16}')


def runs_sheet(wb, rows):
    ws = wb.create_sheet('Runs')
    keys = list(rows[0].keys())
    for c, k in enumerate(keys, 1):
        cell(ws, 1, c, k, bold=True, fill=HEAD)
    for r, row in enumerate(rows, 2):
        for c, k in enumerate(keys, 1):
            v = row[k]
            try:
                v = float(v) if v not in ('', None) and not v.isalpha() else v
            except (ValueError, AttributeError):
                pass
            ws.cell(row=r, column=c, value=v)


def plot(a):
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.2))
    labels = [f'{v}\nR1 {r1}' for v, r1 in VARS]
    x = range(len(VARS))
    w = 0.38
    for ax, (title, key) in zip(axes, [('Requester ESP SN reorders (ppm)', 'reorders_ppm'),
                                       ('Stranded at the end (max of runs)', 'stranded'),
                                       ('Busy cycles per packet', 'cyc')]):
        for k, ((case, label, color), hatch) in enumerate(zip(CASES, ('', '//'))):
            vals = [a.get((case, v, r1), {}).get(key, 0) for v, r1 in VARS]
            bars = ax.bar([i + (k - 0.5) * w for i in x], vals, w, label=label, color='#' + color, hatch=hatch,
                          edgecolor='black', linewidth=0.5)
            for b, val in zip(bars, vals):
                txt = f'{val / 1000:.0f}k' if val >= 10000 else f'{val:,.0f}'
                ax.annotate(txt, (b.get_x() + b.get_width() / 2, b.get_height()), ha='center', va='bottom', fontsize=7)
        ax.set_xticks(list(x))
        ax.set_xticklabels(labels, fontsize=8)
        ax.set_title(title, fontsize=10)
        ax.grid(axis='y', alpha=0.3)
    axes[0].legend(fontsize=8)
    fig.suptitle('--sn-recovery smoke: 1 ring x 2 lanes, 8 Mpps; loss = 1 in 10^4 on lane 1, stall = 2 ms/s on lane 1',
                 fontsize=11)
    fig.tight_layout()
    fig.savefig(PNG, dpi=130)


def main():
    rows, counted = load()
    a = agg(counted)
    wb = Workbook()
    summary(wb, a)
    charts(wb, a)
    runs_sheet(wb, rows)
    wb.save(XLSX)
    plot(a)
    print(f'wrote {XLSX} and {PNG}')
    for case, label, _ in CASES:
        for v, r1 in VARS:
            s = a.get((case, v, r1))
            if s:
                print(f"{label:11s} {v:6s} R1 {r1:3s} pass {s['passed']}/{s['runs']} fwd {s['fwd']:.2f} reorders "
                      f"{s['reorders_ppm']:9.0f} ppm back {s['sn_max_back']:7.0f} stranded {s['stranded']:6.0f} inj "
                      f"{s['injected']:6.0f} gap1 {s['gap1']:6.0f} gap0 {s['gap0']:5.0f} rxlost {s['rx_lost']:6.0f} "
                      f"refused {s['refused']:6.0f} skips {s['skips']:6.0f} sfail {s['skip_fail']:4.0f} late "
                      f"{s['late']:3.0f} cyc {s['cyc']:4.0f}")


if __name__ == '__main__':
    main()
