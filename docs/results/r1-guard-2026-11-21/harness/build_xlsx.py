#!/usr/bin/env python3
"""Workbook and plots of the guard and idle-pad test: ../../r1-guard-2026-11-21.xlsx (Summary, Rings limit, Cores
limit, Runs, Charts; values only, native charts) and ../plot.png (forwarded against offered where the rings limit),
../plot-detail.png (the cores-limit block: forwarded, stranded, cycles a packet)."""
import csv
import os
from collections import defaultdict
from statistics import mean

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart import BarChart, Reference, ScatterChart, Series  # noqa: E402
from openpyxl.chart.marker import Marker  # noqa: E402
from openpyxl.styles import Alignment, Font, PatternFill  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
XLSX = os.path.join(os.path.dirname(ROOT), 'r1-guard-2026-11-21.xlsx')
CASES = [('musq2x2', 'mu_sq 2x2', '1F5FAF'), ('swsq2x2s', 'stride 2x2', 'E07B1A')]
VARIANTS = [('off', 'recovery off'), ('bare', 'R1'), ('new', 'R1 + guard + idle pad')]
# a unique marker per line: (case, variant) -> excel symbol, matplotlib marker, dash
MARK = {('musq2x2', 'off'): ('circle', 'o', ':'), ('musq2x2', 'bare'): ('square', 's', '--'),
        ('musq2x2', 'new'): ('triangle', '^', '-'), ('swsq2x2s', 'off'): ('diamond', 'D', ':'),
        ('swsq2x2s', 'bare'): ('x', 'x', '--'), ('swsq2x2s', 'new'): ('star', '*', '-')}
DASH = {':': 'sysDot', '--': 'dash', '-': 'solid'}
HEAD = PatternFill('solid', fgColor='E8E8E4')
F47 = {  # finding 47, busy cycles a packet at the strict maximum, 100 ns
    ('musq2x2', 'off'): 425.6, ('musq2x2', 'bare'): 445.4, ('swsq2x2s', 'off'): 450.7, ('swsq2x2s', 'bare'): 472.9}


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


def agg(block):
    """(case, variant, factor) -> the means of the block's runs."""
    d = defaultdict(list)
    for r in rows(f'runs-{block}.csv'):
        d[(r['case'], r['variant'], n(r['factor']))].append(r)
    out = {}
    for k, rr in d.items():
        out[k] = dict(
            runs=len(rr), target=mean(n(r['target_mpps']) for r in rr), offered=mean(n(r['offered_mpps']) for r in rr),
            fwd=mean(n(r['forwarded_mpps']) for r in rr), fwd_min=min(n(r['forwarded_mpps']) for r in rr),
            fwd_max=max(n(r['forwarded_mpps']) for r in rr),
            reorder_pct=mean(n(r['sn_reorder_pct']) for r in rr), reorders=max(n(r['sn_reorders']) for r in rr),
            stranded=max(n(r['stranded']) for r in rr), stranded_min=min(n(r['stranded']) for r in rr),
            trips=max(n(r['tot_sn_guard']) for r in rr), guard_slots=mean(n(r['tot_sn_guard_slots']) for r in rr),
            pad=mean(n(r['tot_sn_idle_pad']) for r in rr), skips=mean(n(r['tot_tx_skips']) for r in rr),
            gap=mean(n(r['tot_sn_gap_slots']) for r in rr), short=mean(n(r['tot_sn_skip_short']) for r in rr),
            late=max(n(r['tot_sn_late']) for r in rr), refused=mean(n(r['refused_whole_run']) for r in rr),
            rxlost=mean(n(r['rx_lost_whole_run']) for r in rr), cpu=mean(n(r['cpu_avg']) for r in rr),
            cyc=mean(n(r['cyc_per_pkt']) for r in rr),
            verdict=f"{sum(r['verdict'] == 'True' for r in rr)}/{len(rr)}")
    return out


HDR = ['Case', 'Variant', 'x base', 'Target (Mpps)', 'Offered (Mpps)', 'Forwarded (Mpps)', 'Forwarded min', 'Forwarded max',
       'Of recovery off', 'Reordered %', 'Stranded (max)', 'Guard trips (max, lanes)', 'Guard slots', 'Idle pad slots',
       'Slots skipped', 'SN gap slots', 'Short skips', 'Late dropped (max)', 'TX refused (run)', 'RX lost (run)',
       'CPU %', 'Busy cyc/pkt', 'Template verdict', 'Runs']
FMT = [None, None, '0.00', '0.00', '0.00', '0.00', '0.00', '0.00', '0.0%', '0.000', '0', '0', '#,##0', '#,##0', '#,##0',
       '#,##0', '#,##0', '0', '#,##0', '#,##0', '0.0', '0.0', None, '0']
WID = [11, 22, 7, 9, 9, 10, 9, 9, 9, 10, 9, 10, 12, 9, 12, 12, 10, 9, 12, 12, 7, 9, 9, 6]


def block_rows(a):
    data = []
    for case, cname, _ in CASES:
        for v, vname in VARIANTS:
            for f in sorted({k[2] for k in a if k[0] == case and k[1] == v}):
                x = a[(case, v, f)]
                # recovery off at the same factor of the same block, where it ran
                off = a.get((case, 'off', f))
                data.append([cname, vname, f, x['target'], x['offered'], x['fwd'], x['fwd_min'], x['fwd_max'],
                             x['fwd'] / off['fwd'] if off and off['fwd'] else None, x['reorder_pct'], x['stranded'],
                             x['trips'], x['guard_slots'], x['pad'], x['skips'], x['gap'], x['short'], x['late'],
                             x['refused'], x['rxlost'], x['cpu'], x['cyc'], x['verdict'], x['runs']])
    return data


def line_chart(ws, title, xcol, ycol, groups, anchor, ytitle, xtitle='Offered (Mpps)'):
    """groups: [(label, color, symbol, dash, first_row, last_row)] over the sheet's own cells."""
    ch = ScatterChart()
    ch.title, ch.style, ch.height, ch.width = title, 13, 9.5, 17
    ch.x_axis.title, ch.y_axis.title = xtitle, ytitle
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


def build(g0, c1):
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    cell(ws, 1, 1, 'The overload guard (--sn-guard-ms 10) and the idle pad (--sn-idle-pad-us 300) of --sn-recovery, '
                   '2026-11-21: 2 rings x 2 lanes (4 DUT cores), 2 NIC-ESP SAs, 162 B on the wire, ESP kept to the '
                   'app. Fixed rates around finding 47\'s maxima, 2 runs each; the means of the runs.', bold=True, wrap=True)
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=12)
    ws.row_dimensions[1].height = 40
    r = 3
    cell(ws, r, 1, 'Rings limit (0 ns of work): forwarded Mpps at each offered rate', bold=True)
    fs = sorted({k[2] for k in g0})
    hdr = ['Case', 'Variant'] + [f'{f:g} x ({round(65.5 * f, 2):g})' for f in fs]
    data = [[cname, vname] + [g0[(case, v, f)]['fwd'] if (case, v, f) in g0 else None for f in fs]
            for case, cname, _ in CASES for v, vname in VARIANTS]
    r = table(ws, r + 1, hdr, data, [None, None] + ['0.00'] * len(fs), [12, 24] + [13] * 10) + 2
    cell(ws, r, 1, 'Cores limit (100 ns): forwarded Mpps, reordered %, stranded (max of the runs), guard trips', bold=True)
    fs = sorted({k[2] for k in c1})
    hdr = ['Case', 'Variant'] + [f'{m} at {f:g} x' for f in fs for m in ('Forwarded', 'Reordered %', 'Stranded', 'Trips')]
    data = []
    for case, cname, _ in CASES:
        for v, vname in VARIANTS:
            row = [cname, vname]
            for f in fs:
                x = c1.get((case, v, f))
                row += [x['fwd'], x['reorder_pct'], x['stranded'], x['trips']] if x else [None] * 4
            data.append(row)
    r = table(ws, r + 1, hdr, data, [None, None] + ['0.00', '0.000', '0', '0'] * len(fs)) + 2
    cell(ws, r, 1, 'Busy cycles a packet at the 100 ns maximum, against finding 47 (same day, before the code change)',
         bold=True)
    data = []
    for case, cname, _ in CASES:
        for v, vname in VARIANTS:
            x = c1.get((case, v, 1.0))
            if x:
                ref = F47.get((case, v))
                data.append([cname, vname, x['target'], x['cyc'], ref, x['cyc'] / ref - 1 if ref else None, x['cpu']])
    table(ws, r + 1, ['Case', 'Variant', 'Rate (Mpps)', 'Busy cyc/pkt', 'Finding 47', 'Change', 'CPU %'], data,
          [None, None, '0.00', '0.0', '0.0', '0.0%', '0.0'])

    for name, a in (('Rings limit', g0), ('Cores limit', c1)):
        w = wb.create_sheet(name)
        table(w, 1, HDR, block_rows(a), FMT, WID)
        w.freeze_panes = 'D2'

    w = wb.create_sheet('Runs')
    keep = ['time', 'block', 'case', 'work', 'variant', 'factor', 'target_mpps', 'tag', 'verdict', 'verdict_limit',
            'offered_mpps', 'forwarded_mpps', 'tx_refused_pct', 'rx_lost_pct', 'cpu_avg', 'cpu_max', 'cyc_per_pkt',
            'refused_whole_run', 'rx_lost_whole_run', 'stranded', 'sn_reorders', 'sn_reorder_pct', 'sn_max_back',
            'sn_gap_pkts', 'steady_windows', 'steady_refused', 'steady_rx_missed', 'steady_nic_discards', 'tot_tx_skips',
            'tot_sn_gap_slots', 'tot_sn_skip_short', 'tot_sn_late', 'tot_sn_foreign', 'tot_sn_rebase', 'tot_sn_guard',
            'tot_sn_guard_slots', 'tot_sn_idle_pad', 'tot_tx_drops', 'cpu_per_core', 'sqn_top']
    allr = rows('runs-SMOKE.csv') + rows('runs-G0.csv') + rows('runs-C1.csv')
    num = {'time', 'block', 'case', 'work', 'variant', 'tag', 'verdict', 'verdict_limit', 'cpu_per_core', 'sqn_top'}
    table(w, 1, keep, [[x.get(k, '') if k in num else n(x.get(k)) for k in keep] for x in allr])
    w.freeze_panes = 'A2'

    # charts on cells of their own sheet: one block of rows per line
    w = wb.create_sheet('Charts')
    r, groups_g0, groups_c1, groups_cyc = 1, [], [], []
    table(w, r, ['Line', 'Offered (Mpps)', 'Forwarded (Mpps)', 'Stranded (max)', 'Busy cyc/pkt'], [])
    r += 1
    for blk, a, groups in (('0 ns', g0, groups_g0), ('100 ns', c1, groups_c1)):
        for case, cname, color in CASES:
            for v, vname in VARIANTS:
                fs = sorted({k[2] for k in a if k[0] == case and k[1] == v})
                if not fs:
                    continue
                r0 = r
                for f in fs:
                    x = a[(case, v, f)]
                    for c, val in enumerate([f'{cname}, {vname}, {blk}', x['offered'], x['fwd'], x['stranded'], x['cyc']], 1):
                        cell(w, r, c, val, fmt='0.00' if c in (2, 3) else None)
                    r += 1
                sym, _, dash = MARK[(case, v)]
                groups.append((f'{cname}, {vname}', color, sym, dash, r0, r - 1))
    w.column_dimensions['A'].width = 40
    line_chart(w, 'Rings limit (0 ns): forwarded against offered', 2, 3, groups_g0, 'G2', 'Forwarded (Mpps)')
    line_chart(w, 'Cores limit (100 ns): forwarded against offered', 2, 3, [g for g in groups_c1 if g[5] > g[4]], 'G22',
               'Forwarded (Mpps)')
    line_chart(w, 'Cores limit (100 ns): stranded packets (max of the runs)', 2, 4, [g for g in groups_c1 if g[5] > g[4]],
               'G42', 'Stranded packets')
    # busy cycles a packet at the maximum against finding 47: a bar chart on its own cells
    r += 2
    b0 = r
    table(w, r, ['At the 100 ns maximum', 'Busy cyc/pkt today', 'Finding 47'], [])
    r += 1
    for case, cname, _ in CASES:
        for v, vname in VARIANTS[:2]:
            x = c1.get((case, v, 1.0))
            if x:
                for c, val in enumerate([f'{cname}, {vname}', x['cyc'], F47[(case, v)]], 1):
                    cell(w, r, c, val, fmt='0.0' if c > 1 else None)
                r += 1
    if r > b0 + 1:
        bar = BarChart()
        bar.title, bar.style, bar.height, bar.width = 'Busy cycles a packet at the 100 ns maximum', 10, 9.5, 17
        bar.y_axis.title = 'Busy cycles a packet'
        bar.x_axis.delete = bar.y_axis.delete = False
        bar.add_data(Reference(w, min_col=2, max_col=3, min_row=b0, max_row=r - 1), titles_from_data=True)
        bar.set_categories(Reference(w, min_col=1, min_row=b0 + 1, max_row=r - 1))
        w.add_chart(bar, 'G62')
    wb.save(XLSX)
    print('wrote', XLSX)


def plots(g0, c1):
    fig, ax = plt.subplots(figsize=(8.4, 5.2))
    for case, cname, color in CASES:
        for v, vname in VARIANTS:
            fs = sorted({k[2] for k in g0 if k[0] == case and k[1] == v})
            if fs:
                _, mk, dash = MARK[(case, v)]
                ax.plot([g0[(case, v, f)]['offered'] for f in fs], [g0[(case, v, f)]['fwd'] for f in fs], dash, marker=mk,
                        color='#' + color, ms=8, lw=1.6, label=f'{cname}, {vname}')
    ax.set_xlabel('Offered (Mpps)')
    ax.set_ylabel('Forwarded (Mpps)')
    ax.set_title('Where the rings limit (0 ns of work): forwarded against offered')
    ax.set_ylim(bottom=0)
    ax.grid(alpha=0.3)
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot.png'), dpi=130)
    plt.close(fig)

    fig, axs = plt.subplots(1, 3, figsize=(15, 4.8))
    for ax, key, ylab in ((axs[0], 'fwd', 'Forwarded (Mpps)'), (axs[1], 'stranded', 'Stranded packets (max of the runs)'),
                          (axs[2], 'reorder_pct', 'Reordered responses (%)')):
        for case, cname, color in CASES:
            for v, vname in VARIANTS:
                fs = sorted({k[2] for k in c1 if k[0] == case and k[1] == v})
                if fs:
                    _, mk, dash = MARK[(case, v)]
                    ax.plot([c1[(case, v, f)]['offered'] for f in fs], [c1[(case, v, f)][key] for f in fs], dash, marker=mk,
                            color='#' + color, ms=8, lw=1.6, label=f'{cname}, {vname}')
        ax.set_xlabel('Offered (Mpps)')
        ax.set_ylabel(ylab)
        ax.grid(alpha=0.3)
    axs[0].legend(fontsize=7)
    fig.suptitle('Where the cores limit (100 ns of work)')
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot-detail.png'), dpi=130)
    plt.close(fig)
    print('wrote plot.png, plot-detail.png')


if __name__ == '__main__':
    G0, C1 = agg('G0'), agg('C1')
    build(G0, C1)
    plots(G0, C1)
