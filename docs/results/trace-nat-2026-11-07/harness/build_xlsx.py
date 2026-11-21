#!/usr/bin/env python3
"""Workbook of the trace + NIC decap + NAT campaign: docs/results/trace-nat-2026-11-07.xlsx, and plot.png.

From runs-<block>.csv and points-<block>.csv of campaign.py. Measured numbers only, as plain values (no
LibreOffice on the hosts); native Excel scatter charts on the tables' cells, every line in a chart with
its own marker symbol (CLAUDE.md), and the same in the PNG."""
import csv
import os
import re
from collections import defaultdict

import matplotlib

matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart import Reference, ScatterChart, Series  # noqa: E402
from openpyxl.chart.axis import ChartLines  # noqa: E402
from openpyxl.chart.marker import Marker  # noqa: E402
from openpyxl.chart.shapes import GraphicalProperties  # noqa: E402
from openpyxl.drawing.line import LineProperties  # noqa: E402
from openpyxl.styles import Alignment, Font, PatternFill  # noqa: E402
from openpyxl.utils import get_column_letter as L  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(os.path.dirname(ROOT), 'trace-nat-2026-11-07.xlsx')
PNG = os.path.join(ROOT, 'plot.png')
F = 'Arial'
HEAD = PatternFill('solid', fgColor='E8E8E4')
GRID, AXIS = 'E1E0D9', '898781'
COLOR = {'musq': '2A78D6', 'swsq': 'EB6834', 'rss': '1BAF7A'}
XL_MARK = {'swsq': 'circle', 'musq': 'square', 'rss': 'diamond'}
MPL_MARK = {'swsq': 'o', 'musq': 's', 'rss': 'D'}
LABEL = {'swsq': 'stride', 'musq': 'mu_sq', 'rss': 'RSS'}


def load(path):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


def num(v):
    if isinstance(v, (int, float)) or v in ('', None):
        return v if v != '' else None
    for t in (int, float):
        try:
            return t(v)
        except ValueError:
            pass
    return {'True': 'yes', 'False': 'no'}.get(v, v)


def runs(block):
    return [{k: num(v) for k, v in r.items()} for r in load(os.path.join(ROOT, f'runs-{block}.csv'))]


def points(block):
    return [{k: num(v) for k, v in r.items()} for r in load(os.path.join(ROOT, f'points-{block}.csv'))]


def kind_n(case):
    k, n = re.match(r'(swsq|musq|rss)(\d+)', case).groups()
    return k, int(n)


def label(case):
    k, n = kind_n(case)
    return f'{LABEL[k]} {n} cores' if k == 'rss' else f'{LABEL[k]} 1x{n}'


def cell(ws, r, c, v, bold=False, fmt=None, wrap=False, fill=None):
    x = ws.cell(row=r, column=c, value=v)
    x.font = Font(name=F, bold=bold, size=10)
    if fmt:
        x.number_format = fmt
    if wrap:
        x.alignment = Alignment(wrap_text=True, vertical='top')
    if fill:
        x.fill = fill
    return x


def table(ws, r0, cols, rows, title=None):
    if title:
        cell(ws, r0, 1, title, bold=True)
        r0 += 1
    for j, (h, _, _) in enumerate(cols, 1):
        cell(ws, r0, j, h, bold=True, wrap=True, fill=HEAD)
        ws.column_dimensions[L(j)].width = max(ws.column_dimensions[L(j)].width or 0, 13)
    ws.row_dimensions[r0].height = 45
    for i, row in enumerate(rows, 1):
        for j, (_, k, fmt) in enumerate(cols, 1):
            cell(ws, r0 + i, j, row.get(k), fmt=fmt)
    return {k: j for j, (_, k, _) in enumerate(cols, 1)}, r0 + 1, r0 + len(rows)


def chart(title, xt, yt, logx=False, logy=False):
    ch = ScatterChart()
    ch.title = title
    ch.style = 13
    ch.scatterStyle = 'lineMarker'
    ch.width, ch.height = 22, 12
    ch.legend.position = 'b'
    ch.x_axis.title, ch.y_axis.title = xt, yt
    for ax in (ch.x_axis, ch.y_axis):
        ax.delete = False
        ax.tickLblPos = 'low'
        ax.majorGridlines = ChartLines(spPr=GraphicalProperties(ln=LineProperties(solidFill=GRID, w=9525)))
        ax.graphicalProperties = GraphicalProperties(ln=LineProperties(solidFill=AXIS, w=9525))
    if logy:
        ch.y_axis.scaling.logBase = 10
    else:
        ch.y_axis.scaling.min = 0
    if logx:
        ch.x_axis.scaling.logBase = 10
    return ch


def add(ch, ws, xcol, ycol, r1, r2, title, kind, dash=None):
    s = Series(Reference(ws, min_col=ycol, min_row=r1, max_row=r2), Reference(ws, min_col=xcol, min_row=r1, max_row=r2),
               title=title)
    s.smooth = False
    s.graphicalProperties = GraphicalProperties(ln=LineProperties(solidFill=COLOR[kind], w=19050, prstDash=dash))
    s.marker = Marker(symbol=XL_MARK[kind], size=8)
    s.marker.graphicalProperties = GraphicalProperties(solidFill=COLOR[kind], ln=LineProperties(solidFill=COLOR[kind]))
    ch.series.append(s)


def mean_by(rows, keys, vals):
    acc = defaultdict(lambda: defaultdict(list))
    for r in rows:
        k = tuple(r[x] for x in keys)
        for v in vals:
            if isinstance(r.get(v), (int, float)):
                acc[k][v].append(r[v])
    out = []
    for k, d in acc.items():
        row = dict(zip(keys, k))
        row.update({v: sum(d[v]) / len(d[v]) for v in vals if d[v]})
        row['n'] = max((len(d[v]) for v in vals), default=0)
        out.append(row)
    return out


def frac_of(tag):
    m = re.search(r'_x([\d.]+)_\d+$', str(tag))
    return float(m[1]) if m else None


POINT_TABLE = [('Case', 'label', None), ('Frames', 'sizes', None), ('Max lossless, Mpps', 'max_mpps', '0.00'),
               ('Search complete', 'search_complete', None), ('Flow reorders per million there', 'reorder_ppm_at_max', '0'),
               ('As run (order >= 3 back counted as ORDER)', 'max_as_run', '0.00'),
               ('Generator-bound', 'generator_bound', None), ('Forwarded, Mpps', 'forwarded_mpps', '0.00'),
               ('CPU busy %', 'cpu_avg', '0.0'), ('Busy cycles per packet', 'cyc_per_pkt', '0'),
               ('Busiest core share of packets', 'rx_share_max', '0.000'), ('Next rate, failed', 'first_fail_mpps', '0.00'),
               ('What failed there', 'first_fail_limit', None), ('Runs', 'runs', '0')]
LADDER_TABLE = [('Case', 'label', None), ('Fraction of own max', 'frac', '0.00'), ('Offered, Mpps', 'offered_mpps', '0.00'),
                ('Forwarded, Mpps', 'forwarded_mpps', '0.00'), ('NIC TX steady, Mpps', 'steady_nic_tx_mpps', '0.00'),
                ('Refused, whole run', 'refused_whole_run', '#,##0'), ('RX lost, whole run', 'rx_lost_whole_run', '#,##0'),
                ('Stranded', 'stranded', '#,##0'), ('Flow reorders % of responses', 'flow_reorder_pct', '0.0000'),
                ('Flow reorders >= 3 back', 'flow_reorders3', '#,##0'), ('Flow max back', 'flow_max_back', '#,##0'),
                ('Busiest core share', 'rx_share_max', '0.000'), ('Runs', 'n', '0')]
RUN_COLS = [('Block', 'block', None), ('Case', 'case', None), ('Frames', 'sizes', None), ('Unmapped share', 'miss_rate', '0.0000'),
            ('Skip', 'skip', None), ('Target, Mpps', 'target_mpps', '0.00'), ('Pass', 'pass', None), ('What failed', 'limit', None),
            ('Offered', 'offered_mpps', '0.00'), ('Forwarded', 'forwarded_mpps', '0.00'), ('Refused', 'refused_whole_run', '#,##0'),
            ('RX lost', 'rx_lost_whole_run', '#,##0'), ('Stranded', 'stranded', '#,##0'), ('NAT drops', 'app_drops', '#,##0'),
            ('Skipped', 'tx_skips', '#,##0'), ('Flow reorders', 'flow_reorders', '#,##0'),
            ('Flow reorders %', 'flow_reorder_pct', '0.0000'), ('>= 3 back', 'flow_reorders3', '#,##0'),
            ('Max back', 'flow_max_back', '#,##0'), ('Req lost', 'req_lost', '#,##0'), ('CPU %', 'cpu_avg', '0.0'),
            ('Cycles/pkt', 'cyc_per_pkt', '0'), ('Per-core RX', 'rx_per_core', None), ('Tag', 'tag', None)]


def build_points_ladder(wb, block, sizes):
    pts = points(block)
    rr = runs(block)
    if not pts and not rr:
        return {}
    ws = wb.create_sheet(f'{block} {sizes}')
    for p in pts:
        p['label'] = label(p['case'])
    _, _, r = table(ws, 1, POINT_TABLE, pts, f'{block}: max lossless throughput (order measured, not a criterion), trace '
                    f'frames {sizes}; the 0.9-1.5 x ladders below are fractions of the max as run')
    lad = [x for x in rr if frac_of(x['tag']) is not None]
    for x in lad:
        x['frac'] = frac_of(x['tag'])
    m = mean_by(lad, ['case', 'frac'], ['offered_mpps', 'forwarded_mpps', 'steady_nic_tx_mpps', 'refused_whole_run',
                                       'rx_lost_whole_run', 'stranded', 'flow_reorder_pct', 'flow_reorders3',
                                       'flow_max_back', 'rx_share_max'])
    r += 3
    out = {}
    for n in (2, 4, 8):
        blocks = []
        for k in ('swsq', 'musq', 'rss'):
            rows = sorted((x for x in m if x['case'] == f'{k}{n}'), key=lambda x: x['frac'])
            for x in rows:
                x['label'] = label(x['case'])
            if rows:
                cm, r1, r2 = table(ws, r, LADDER_TABLE, rows)
                blocks.append((k, label(f'{k}{n}'), r1, r2, cm))
                r = r2 + 2
        if not blocks:
            continue
        out[n] = blocks
        for j, (key, yt, what) in enumerate((('forwarded_mpps', 'Forwarded (Mpps)', 'forwarded'),
                                              ('stranded', 'Stranded at the end (packets)', 'stranded'),
                                              ('flow_reorder_pct', 'Flow reorders (% of responses)', 'flow order'))):
            ch = chart(f'{block} {n} cores, frames {sizes}: {what} against offered', 'Offered (Mpps)', yt)
            for k, lab, r1, r2, cm in blocks:
                add(ch, ws, cm['offered_mpps'], cm[key], r1, r2, lab, k)
            ws.add_chart(ch, f'{L(len(LADDER_TABLE) + 2)}{2 + 26 * (3 * [2, 4, 8].index(n) + j)}')
    return dict(points=pts, ladder=m)


def build_e3(wb):
    rr = runs('E3')
    if not rr:
        return []
    ws = wb.create_sheet('E3 NAT drops')
    for x in rr:
        x['label'] = label(x['case']) + ('' if kind_n(x['case'])[0] == 'rss' else
                                         (', skip' if x['skip'] == 'yes' else ', no skip'))
        x['drop_pct'] = 100 * (x['app_drops'] or 0) / x['nic_rx'] if x.get('nic_rx') else 0
    cols = [('Case', 'label', None), ('Unmapped share of destinations', 'miss_rate', '0.0000'),
            ('Dropped % of packets', 'drop_pct', '0.000'), ('Offered', 'offered_mpps', '0.00'),
            ('Forwarded', 'forwarded_mpps', '0.00'), ('NAT drops', 'app_drops', '#,##0'), ('Skipped', 'tx_skips', '#,##0'),
            ('Refused', 'refused_whole_run', '#,##0'), ('Stranded', 'stranded', '#,##0'),
            ('Flow reorders %', 'flow_reorder_pct', '0.0000'), ('>= 3 back', 'flow_reorders3', '#,##0'),
            ('Max back', 'flow_max_back', '#,##0')]
    r = 1
    cell(ws, r, 1, 'E3: NAT drops (a share of the destinations unmapped) at 0.9 x the E1 max, with and without the '
                   'slot skip', bold=True)
    r += 2
    for n in (2, 4):
        groups = []
        for k, skip in (('swsq', 'yes'), ('swsq', 'no'), ('musq', 'yes'), ('musq', 'no'), ('rss', None)):
            rows = sorted((x for x in rr if x['case'] == f'{k}{n}' and (skip is None or x['skip'] == skip)),
                          key=lambda x: x['miss_rate'])
            if rows:
                cm, r1, r2 = table(ws, r, cols, rows)
                groups.append((k, rows[0]['label'], r1, r2, cm, skip))
                r = r2 + 2
        for j, (key, yt) in enumerate((('flow_reorder_pct', 'Flow reorders (% of responses)'),
                                        ('stranded', 'Stranded at the end (packets)'))):
            ch = chart(f'E3 {n} cores: {yt.split(" (")[0].lower()} against the dropped share', 'Dropped (% of packets)',
                       yt, logx=True)
            for k, lab, r1, r2, cm, skip in groups:
                add(ch, ws, cm['drop_pct'], cm[key], r1, r2, lab, k, dash='dash' if skip == 'no' else None)
                if skip == 'no':
                    ch.series[-1].marker.symbol = 'triangle' if k == 'swsq' else 'x'
            ws.add_chart(ch, f'{L(len(cols) + 2)}{2 + 26 * (2 * [2, 4].index(n) + j)}')
    return rr


STRAY = 2
N_DASH = {2: None, 4: 'dash', 8: 'sysDot'}
MPL_DASH = {2: '-', 4: '--', 8: ':'}
XL_MARK_N = {('swsq', 2): 'circle', ('swsq', 4): 'triangle', ('swsq', 8): 'star',
             ('musq', 2): 'square', ('musq', 4): 'diamond', ('musq', 8): 'x'}
MPL_MARK_N = {('swsq', 2): 'o', ('swsq', 4): '^', ('swsq', 8): '*', ('musq', 2): 's', ('musq', 4): 'D', ('musq', 8): 'X'}
CASES = [f'{k}{n}' for n in (2, 4, 8) for k in ('swsq', 'musq', 'rss')]


def dut_clean(r):
    """Nothing refused, lost or stranded at the DUT (its own counters; the order and the requester ignored)."""
    return (r['refused_whole_run'] or 0) == 0 and (r['rx_lost_whole_run'] or 0) <= STRAY and abs(r['stranded'] or 0) <= STRAY


def dut_bound(rr, case):
    """Highest rate the DUT forwards without loss, the order ignored: below the lowest offered rate from which every
    tested run fails at the DUT. Runs that fail below it are listed as isolated."""
    rr = sorted((r for r in rr if r['case'] == case and not r.get('miss_rate')), key=lambda r: r['offered_mpps'])
    if not rr:
        return {}
    onset = next((i for i in range(len(rr)) if not any(dut_clean(x) for x in rr[i:])), None)
    below = rr if onset is None else rr[:onset]
    ok = [r for r in below if dut_clean(r)]
    iso = [r for r in below if not dut_clean(r)]
    if onset is None:
        top = rr[-1]
        how = ('not reached: the generator' if 'GEN' in str(top['limit']) else 'not reached: highest rate tested')
        nxt = None
    else:
        f = rr[onset]
        nxt = f['offered_mpps']
        how = 'TX refused' if f['refused_whole_run'] else 'RX lost' if (f['rx_lost_whole_run'] or 0) > STRAY else 'stranded'
    miss = [r['offered_mpps'] for r in rr if dut_clean(r) and (r['req_rx_missed'] or 0) > 0]
    best = max(ok, key=lambda r: r['forwarded_mpps']) if ok else None
    return dict(dut_max=best['forwarded_mpps'] if best else None, dut_cpu=best['cpu_avg'] if best else None,
                dut_cyc=best['cyc_per_pkt'] if best else None, dut_next=nxt, dut_how=how,
                dut_iso=', '.join(f"{r['offered_mpps']:.2f} ({r['limit']})" for r in iso) or '-',
                req_miss_from=min(miss) if miss else None, dut_reached=onset is not None)


THRU_COLS = [('Case', 'label', None), ('Frames', 'sizes', None),
             ('Lossless max, Mpps', 'max_mpps', '0.00'), ('Search complete', 'search_complete', None),
             ('Next rate failed on', 'first_fail_limit', None), ('Flow reorders per million at the max', 'reorder_ppm_at_max', '0'),
             ('CPU busy % at the max', 'cpu_avg', '0.0'), ('Busy cycles per packet at the max', 'cyc_per_pkt', '0'),
             ('Busiest core share', 'rx_share_max', '0.000'),
             ('DUT lossless max, order ignored, Mpps', 'dut_max', '0.00'), ('Bounded by', 'dut_how', None),
             ('First DUT-failing rate, Mpps', 'dut_next', '0.00'), ('CPU busy % there', 'dut_cpu', '0.0'),
             ('Isolated DUT failures below (offered Mpps)', 'dut_iso', None),
             ('Requester misses responses from, Mpps', 'req_miss_from', '0.00')]


def build_throughput(wb):
    ws = wb.create_sheet('Throughput', 1)
    r = 1
    out = {}
    for block, sizes in (('E1', 'fixed'), ('E2', 'real')):
        pts = {p['case']: p for p in points(block)}
        rr = runs(block)
        rows = []
        for c in CASES:
            if c not in pts:
                continue
            row = dict(pts[c])
            row['label'] = label(c)
            row.update(dut_bound(rr, c))
            rows.append(row)
        if not rows:
            continue
        cm, r1, r2 = table(ws, r, THRU_COLS, rows,
                           f'{block}: trace frames {sizes}. Lossless = nothing refused, lost or stranded at the DUT, nothing lost '
                           'at the requester, generator on target; DUT lossless = the DUT\'s own counters only, the requester '
                           'ignored, from the search\'s single runs. Order is measured, not a criterion')
        out[block] = rows
        if block == 'E1':
            from openpyxl.chart import BarChart
            ch = BarChart()
            ch.type = 'col'
            ch.title = 'E1 trace 128 B: lossless max and the DUT\'s own lossless max'
            ch.y_axis.title = 'Mpps'
            ch.width, ch.height = 24, 12
            ch.legend.position = 'b'
            for ax in (ch.x_axis, ch.y_axis):
                ax.delete = False
            ch.y_axis.scaling.min = 0
            for key, color in (('max_mpps', '2A78D6'), ('dut_max', 'A9C9F0')):
                s = Series(Reference(ws, min_col=cm[key], min_row=r1, max_row=r2), title=dict(THRU_COLS_T)[key])
                s.graphicalProperties = GraphicalProperties(solidFill=color)
                ch.series.append(s)
            ch.set_categories(Reference(ws, min_col=cm['label'], min_row=r1, max_row=r2))
            ws.add_chart(ch, f'{L(len(THRU_COLS) + 2)}2')
        r = r2 + 3
    return out


THRU_COLS_T = [(k, h) for h, k, _ in THRU_COLS]
ORDER_COLS = [('Case', 'label', None), ('Frames', 'sizes', None), ('Target, Mpps', 'target_mpps', '0.00'),
              ('Offered, Mpps', 'offered_mpps', '0.00'), ('Flow reorders per million responses', 'ppm', '0.0'),
              ('Flow reorders', 'flow_reorders', '#,##0'), ('>= 3 back', 'flow_reorders3', '#,##0'),
              ('Flow max back', 'flow_max_back', '#,##0'), ('CPU busy %', 'cpu_avg', '0.0'), ('Runs', 'n', '0')]


def order_rows(block):
    """Runs with nothing lost at the DUT or the requester and no NAT drops: the reorders that remain."""
    rr = [r for r in runs(block) if dut_clean(r) and not r['req_lost'] and not r.get('miss_rate') and r['resp_matched']]
    for r in rr:
        r['ppm'] = 1e6 * r['flow_reorders'] / r['resp_matched']
    m = mean_by(rr, ['case', 'sizes', 'target_mpps'], ['offered_mpps', 'ppm', 'flow_reorders', 'flow_reorders3',
                                                        'flow_max_back', 'cpu_avg'])
    for x in m:
        x['label'] = label(x['case'])
        x['flow_max_back'] = max(r['flow_max_back'] for r in rr if r['case'] == x['case'] and
                                 r['target_mpps'] == x['target_mpps'])
    return sorted(m, key=lambda x: (kind_n(x['case'])[1], x['case'], x['offered_mpps']))


def build_order(wb):
    ws = wb.create_sheet('Order vs rate', 2)
    cell(ws, 1, 1, 'Flow reorders in runs where nothing was lost (DUT clean, requester lost nothing, no NAT drops), by '
                   'offered rate; the mean of the runs at each target. RSS: 0 at every rate (not on the log charts).',
         bold=True)
    r = 3
    blocks = {}
    for block in ('E1', 'E2'):
        for x in order_rows(block):
            blocks.setdefault((block, x['case']), []).append(x)
    pos = {}
    for (block, case), rows in blocks.items():
        cm, r1, r2 = table(ws, r, ORDER_COLS, rows, f'{block} {label(case)}')
        pos[(block, case)] = (cm, r1, r2)
        r = r2 + 3
    ch = chart('E1 trace 128 B: flow reorders without any loss, against the offered rate', 'Offered (Mpps)',
               'Flow reorders per million responses (log)', logy=True)
    for n in (2, 4, 8):
        for k in ('swsq', 'musq'):
            if ('E1', f'{k}{n}') in pos:
                cm, r1, r2 = pos[('E1', f'{k}{n}')]
                add(ch, ws, cm['offered_mpps'], cm['ppm'], r1, r2, label(f'{k}{n}'), k, dash=N_DASH[n])
                ch.series[-1].marker.symbol = XL_MARK_N[(k, n)]
    ws.add_chart(ch, f'{L(len(ORDER_COLS) + 2)}2')
    ch = chart('4 cores: 128 B frames (E1) against the trace\'s sizes (E2)', 'Offered (Mpps)',
               'Flow reorders per million responses (log)', logy=True)
    for k, sym in (('swsq', ('triangle', 'circle')), ('musq', ('diamond', 'square'))):
        for (block, dash), s in zip((('E1', None), ('E2', 'dash')), sym):
            if (block, f'{k}4') in pos:
                cm, r1, r2 = pos[(block, f'{k}4')]
                add(ch, ws, cm['offered_mpps'], cm['ppm'], r1, r2,
                    f"{label(f'{k}4')}, {'128 B' if block == 'E1' else 'trace sizes'}", k, dash=dash)
                ch.series[-1].marker.symbol = s
    ws.add_chart(ch, f'{L(len(ORDER_COLS) + 2)}28')
    return blocks


def plot(e1, e3, thru, order):
    import matplotlib.gridspec as gridspec
    fig = plt.figure(figsize=(20, 15))
    gs = gridspec.GridSpec(3, 3, figure=fig, hspace=0.42, wspace=0.22, top=0.94, bottom=0.05, left=0.05, right=0.98)
    col = {k: '#' + v for k, v in COLOR.items()}

    def style(ax, title, xl, yl):
        ax.set_title(title, loc='left', fontsize=11, fontweight='bold')
        ax.set_xlabel(xl)
        ax.set_ylabel(yl)
        ax.grid(True, color='#E1E0D9', lw=0.8)
        ax.set_axisbelow(True)
        for sp in ('top', 'right'):
            ax.spines[sp].set_visible(False)

    # A: throughput
    ax = fig.add_subplot(gs[0, 0:2])
    rows = {x['case']: x for x in (thru or {}).get('E1', [])}
    xs, w = 0, 0.38
    ticks, tl = [], []
    for n in (2, 4, 8):
        for k in ('swsq', 'musq', 'rss'):
            x = rows.get(f'{k}{n}')
            if not x:
                continue
            ll = x['max_mpps']
            dut = ll if n == 2 else x.get('dut_max')
            ax.bar(xs - w / 2, ll, w, color=col[k], edgecolor='white', linewidth=1.5)
            ax.bar(xs + w / 2, dut or 0, w, color=col[k], alpha=0.35, hatch='//', edgecolor=col[k], linewidth=1)
            ax.text(xs - w / 2, ll + 0.6, f'{ll:g}', ha='center', fontsize=8.5)
            if dut:
                pre = '' if n == 2 or x.get('dut_reached') else '\u2265'
                ax.text(xs + w / 2, dut + 0.6, f'{pre}{dut:.1f}' if n != 2 else f'{dut:g}', ha='center', fontsize=8.5)
            ppm = x.get('reorder_ppm_at_max')
            if isinstance(ppm, (int, float)):
                ax.text(xs, -6.2, f'{ppm / 1e4:.2f} %' if ppm else '0', ha='center', fontsize=8.5, color='#1B2333')
            ticks.append(xs)
            tl.append(f'{LABEL[k]}\n{n} cores')
            xs += 1
        xs += 0.6
    ax.text(-0.75, -6.2, 'reordered\nat the max', ha='right', va='center', fontsize=8.5, color='#4A5568')
    ax.set_xticks(ticks)
    ax.set_xticklabels(tl, fontsize=9)
    from matplotlib.patches import Patch
    ax.legend(handles=[Patch(color='#555555', label='lossless: nothing refused, lost or stranded, requester included'),
                       Patch(facecolor='#55555559', hatch='//', edgecolor='#555555',
                             label='DUT lossless, the requester ignored (2 cores: the same search)')],
              fontsize=9, loc='upper left', frameon=False)
    ax.axhline(33, color='#898781', lw=1, ls='--')
    ax.text((ticks[2] + ticks[3]) / 2, 34, 'requester RX limit\nwith the trace, ~33', fontsize=8.5, color='#4A5568',
            ha='center', va='bottom')
    style(ax, 'A. E1, MAWI trace at 128 B through NIC decap + NAT: max throughput', '', 'Mpps')
    ax.set_ylim(-9, 58)
    ax.axhline(0, color='#898781', lw=0.8)
    ax.set_yticks(range(0, 60, 10))
    ax.tick_params(axis='x', pad=14)

    # B: order vs rate
    ax = fig.add_subplot(gs[0, 2])
    for n in (2, 4, 8):
        for k in ('swsq', 'musq'):
            rr = [x for x in (order or {}).get(('E1', f'{k}{n}'), []) if x['ppm'] > 0]
            if rr:
                ax.plot([x['offered_mpps'] for x in rr], [x['ppm'] for x in rr], color=col[k],
                        ls=MPL_DASH[n], marker=MPL_MARK_N[(k, n)], ms=6, lw=1.6, label=label(f'{k}{n}'))
    ax.set_yscale('log')
    ax.text(0.98, 0.03, 'RSS: 0 at every rate. stride, mu_sq: 0 at 2 Mpps', transform=ax.transAxes, ha='right',
            fontsize=8.5, color='#4A5568')
    ax.legend(fontsize=8.5, frameon=False, loc='upper left')
    style(ax, 'B. Flow reorders with nothing lost (E1)', 'Offered (Mpps)', 'Flow reorders per million responses')

    # C-E: 2-core overload ladder
    lad = (e1 or {}).get('ladder', [])
    for j, (key, yl, t) in enumerate((('forwarded_mpps', 'Forwarded (Mpps)', 'C. 2 cores under overload: forwarded'),
                                       ('flow_reorder_pct', 'Flow reorders (% of responses)', 'D. ... flow order'),
                                       ('stranded', 'Stranded at the end (packets)', 'E. ... stranded'))):
        ax = fig.add_subplot(gs[1, j])
        for k in ('swsq', 'musq', 'rss'):
            rr = sorted((x for x in lad if x['case'] == f'{k}2'), key=lambda x: x['frac'])
            if rr:
                ax.plot([x['offered_mpps'] for x in rr], [x.get(key) or 0 for x in rr], marker=MPL_MARK[k], ms=6,
                        color=col[k], lw=1.6, label=label(f'{k}2'))
        if j == 0:
            ax.legend(fontsize=9, frameon=False)
        ax.set_ylim(bottom=0)
        style(ax, t, 'Offered (Mpps), 0.9-1.5 x each case\'s max', yl)

    # F-H: NAT drops
    for j, (n, key, yl, t) in enumerate(((2, 'flow_reorder_pct', 'Flow reorders (% of responses)', 'F. NAT drops, 2 cores'),
                                         (4, 'flow_reorder_pct', 'Flow reorders (% of responses)', 'G. NAT drops, 4 cores'),
                                         (2, 'stranded', 'Stranded at the end (packets)', 'H. NAT drops, 2 cores: stranded'))):
        ax = fig.add_subplot(gs[2, j])
        for k, skip, mk in (('swsq', 'yes', 'o'), ('swsq', 'no', '^'), ('musq', 'yes', 's'), ('musq', 'no', 'X'),
                            ('rss', None, 'D')):
            rr = sorted((x for x in (e3 or []) if x['case'] == f'{k}{n}' and (skip is None or x['skip'] == skip)),
                        key=lambda x: x['drop_pct'])
            if rr:
                ax.plot([x['drop_pct'] for x in rr], [x.get(key) or 0 for x in rr], marker=mk, ms=6, color=col[k],
                        ls='--' if skip == 'no' else '-', lw=1.6,
                        label=f"{LABEL[k]}{'' if skip is None else (', slot skip' if skip == 'yes' else ', no skip')}")
        ax.set_xscale('log')
        ax.set_ylim(bottom=0)
        if j == 2:
            ax.legend(fontsize=8.5, frameon=False, loc='upper left')
        style(ax, t, 'Dropped by NAT (% of packets)' + (', at 0.9 x the max' if n == 2 else ', at 3.15 / 4.73 Mpps'), yl)
    fig.suptitle('stride sw-sq, mu_sq and RSS on the MAWI trace, ESP steering shim decapsulated by the DUT NIC, '
                 'static NAT (2026-11-07)', fontsize=13, x=0.05, y=0.985, ha='left')
    fig.savefig(PNG, dpi=100)


SUMMARY = [
    'stride sw-sq, mu_sq and RSS on a real trace (MAWI samplepoint-F 2026-10-01, 50 M IPv4 TCP/UDP packets, 9.78 M '
    'flows) behind the DUT NIC\'s ESP decrypt + decap, with static NAT (docs/results/trace-nat-2026-11-07/README.md, '
    'finding 36 in docs/musq-investigation.md).',
    'The requester\'s NIC encrypts every packet with one SA only so that its sequence number drives the DUT\'s round '
    'robin; the DUT\'s NIC removes it after the steering. One ring per case (1xN). -O3, 1 packet per WQE, NAT on '
    '655,653 destinations, requester 8 lcores, 7 s runs.',
    'Lossless: nothing refused or lost at the DUT, nothing stranded, nothing lost at the requester (LOST = its NIC missed '
    'responses: its RX limit with the trace, about 33 Mpps at 128 B), offered >= 98 % of the target (GEN). Order is '
    'measured per flow at the requester and reported, not a criterion: stride and mu_sq reorder at every rate above a '
    'few Mpps without any loss; RSS never.',
    'Correction 2026-11-08: the harness as run counted only the reorders >= 3 back as "Flow reorders" (a row-name '
    'prefix match) and failed runs above ten of those per million (ORDER). harness/recount.py re-read every raw '
    'requester log, removed ORDER from the verdicts and replayed the searches; the as-run files are kept '
    '(runs-*-as-run.csv, points-*-as-run.csv). The 4- and 8-lane searches had gone down on ORDER and never probed the '
    'loss edge: their lossless max is the highest rate their descending ladder passed (one run, search incomplete).',
    'Sheets: Throughput (lossless max and the DUT\'s own lossless max), Order vs rate, E1 fixed / E2 real (searches and '
    '0.9-1.5 x ladders), E3 NAT drops, Runs (every run).',
]


def main():
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    ws.column_dimensions['A'].width = 140
    for i, t in enumerate(SUMMARY, 1):
        cell(ws, i, 1, t, wrap=True)
    e1 = build_points_ladder(wb, 'E1', 'fixed')
    build_points_ladder(wb, 'E2', 'real')
    e3 = build_e3(wb)
    thru = build_throughput(wb)
    order = build_order(wb)
    allr = []
    for b in ('smoke', 'E1', 'E2', 'E3'):
        allr += runs(b)
    if allr:
        table(wb.create_sheet('Runs'), 1, RUN_COLS, allr, f'All {len(allr)} runs')
    wb.save(OUT)
    plot(e1, e3, thru, order)
    print(f'wrote {OUT} ({wb.sheetnames}) and {PNG}')
    for b, rows in thru.items():
        for x in rows:
            print(f"{b} {x['label']:16s} lossless {x['max_mpps']:6.2f} ({x['first_fail_limit']}) | DUT {x.get('dut_max') or 0:6.2f} "
                  f"{x.get('dut_how')} next {x.get('dut_next')} iso {x.get('dut_iso')} | req miss from {x.get('req_miss_from')}")


if __name__ == '__main__':
    main()
