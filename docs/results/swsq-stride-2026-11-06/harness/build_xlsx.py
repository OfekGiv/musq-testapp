#!/usr/bin/env python3
"""Workbook of the stride characterization: docs/results/swsq-stride-2026-11-06.xlsx.

From the campaign's runs-<block>.csv and points-<block>.csv (and, for reference lines, the 0 ns and
fixed-work points of ../../musq2x2-work-2026-11-02). Measured numbers only, as plain values (no
LibreOffice on the hosts to recalculate formulas); native Excel scatter charts on the tables' cells,
every line in a chart with its own marker symbol (CLAUDE.md)."""
import csv
import os
from collections import defaultdict

from openpyxl import Workbook
from openpyxl.chart import Reference, ScatterChart, Series
from openpyxl.chart.axis import ChartLines
from openpyxl.chart.marker import Marker
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.drawing.line import LineProperties
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter as L

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RESULTS = os.path.dirname(ROOT)
RAW = os.path.join(ROOT, 'raw')
OUT = os.path.join(RESULTS, 'swsq-stride-2026-11-06.xlsx')
PREV = os.path.join(RESULTS, 'musq2x2-work-2026-11-02')
F = 'Arial'
HEAD = PatternFill('solid', fgColor='E8E8E4')
GRID, AXIS = 'E1E0D9', '898781'
HZ = 2.4e9
# one marker per line within each chart; stride, mu_sq, claims and RSS keep their colour throughout
MARKERS = ['circle', 'square', 'diamond', 'triangle', 'x', 'star', 'plus', 'dash', 'dot']
COLOR = {'swsq': 'C2185B', 'musq': '2A78D6', 'claims': 'B8860B', 'rss': 'D95926'}


def load(path):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


def num(v):
    if v in ('', None):
        return None
    if isinstance(v, (int, float)):
        return v  # already parsed (mean_by gets parsed rows): int() would truncate a float
    for t in (int, float):
        try:
            return t(v)
        except ValueError:
            pass
    return {'True': 'yes', 'False': 'no'}.get(v, v)


def kind(case):
    c = case.split('_')[-1]
    return next(k for k in ('swsq', 'musq', 'claims', 'rss') if c.startswith(k))


def short(case):
    c = case.split('_')[-1]
    k = kind(case)
    if k == 'rss':
        return f'RSS{c[3:]}'
    g, n = c[len(k):].rstrip('s').split('x')
    name = {'swsq': 'stride', 'musq': 'mu_sq', 'claims': 'claims'}[k]
    return f'{name} {g}x{n}'


def cell(ws, r, c, v, bold=False, fmt=None, size=10, wrap=False, fill=None):
    x = ws.cell(row=r, column=c, value=v)
    x.font = Font(name=F, bold=bold, size=size)
    if fmt:
        x.number_format = fmt
    if wrap:
        x.alignment = Alignment(wrap_text=True, vertical='top')
    if fill:
        x.fill = fill
    return x


def table(ws, r0, cols, rows, title=None):
    """cols: (header, key, number format). Returns {key: column}, first data row, last data row."""
    if title:
        cell(ws, r0, 1, title, bold=True, size=12)
        r0 += 1
    for j, (h, _, _) in enumerate(cols, 1):
        cell(ws, r0, j, h, bold=True, wrap=True, fill=HEAD)
        ws.column_dimensions[L(j)].width = max(ws.column_dimensions[L(j)].width or 0, 13)
    ws.row_dimensions[r0].height = 45
    for i, row in enumerate(rows, 1):
        for j, (_, k, fmt) in enumerate(cols, 1):
            cell(ws, r0 + i, j, row.get(k), fmt=fmt)
    return {k: j for j, (_, k, _) in enumerate(cols, 1)}, r0 + 1, r0 + len(rows)


def chart(title, xt, yt, xmin=None, xmax=None, ymin=0, ymax=None, logx=False):
    ch = ScatterChart()
    ch.title = title
    ch.style = 13
    ch.scatterStyle = 'lineMarker'
    ch.width, ch.height = 24, 13
    ch.legend.position = 'b'
    ch.x_axis.title, ch.y_axis.title = xt, yt
    for ax, lo, hi in ((ch.x_axis, xmin, xmax), (ch.y_axis, ymin, ymax)):
        if lo is not None:
            ax.scaling.min = lo
        if hi is not None:
            ax.scaling.max = hi
        ax.delete = False
        ax.tickLblPos = 'low'
        ax.majorGridlines = ChartLines(spPr=GraphicalProperties(ln=LineProperties(solidFill=GRID, w=9525)))
        ax.graphicalProperties = GraphicalProperties(ln=LineProperties(solidFill=AXIS, w=9525))
    if logx:
        ch.x_axis.scaling.logBase = 10
    return ch


def add(ch, ws, xcol, ycol, r1, r2, label, i, color, dash=None):
    s = Series(Reference(ws, min_col=ycol, min_row=r1, max_row=r2), Reference(ws, min_col=xcol, min_row=r1, max_row=r2),
               title=label)
    s.smooth = False
    s.graphicalProperties = GraphicalProperties(ln=LineProperties(solidFill=color, w=19050, prstDash=dash))
    s.marker = Marker(symbol=MARKERS[i % len(MARKERS)], size=8)
    s.marker.graphicalProperties = GraphicalProperties(solidFill=color, ln=LineProperties(solidFill=color))
    ch.series.append(s)


def grouped(ws, r0, cols, groups, title):
    """groups: [(label, colour, rows)]; one table block per group (for one chart line each).
    Returns the column map and [(label, colour, r1, r2)]."""
    if title:
        cell(ws, r0, 1, title, bold=True, size=12)
        r0 += 1
    out = []
    colmap = None
    r = r0
    for lab, color, rows in groups:
        if not rows:
            continue
        colmap, r1, r2 = table(ws, r, cols, rows)
        out.append((lab, color, r1, r2))
        r = r2 + 2
    return colmap, out, r


def mean_by(rows, keys, vals):
    acc = defaultdict(lambda: defaultdict(list))
    for r in rows:
        k = tuple(r[x] for x in keys)
        for v in vals:
            x = num(r.get(v))
            if isinstance(x, (int, float)):
                acc[k][v].append(x)
    out = []
    for k, d in acc.items():
        row = dict(zip(keys, k))
        row.update({v: sum(d[v]) / len(d[v]) for v in vals if d[v]})
        row['n'] = max((len(d[v]) for v in vals), default=0)
        out.append(row)
    return out


def runs(block):
    return [{k: num(v) for k, v in r.items()} for r in load(os.path.join(ROOT, f'runs-{block}.csv'))]


def points(block):
    return [{k: num(v) for k, v in r.items()} for r in load(os.path.join(ROOT, f'points-{block}.csv'))]


RUN_COLS = [('Case', 'case', None), ('Work', 'work', None), ('Knob', 'knob', None), ('Frame, B', 'frame', '0'),
            ('Target, Mpps', 'target_mpps', '0.00'), ('Per source, Mpps', 'per_src', None), ('Pass', 'pass', None),
            ('What failed', 'limit', None), ('Offered, Mpps', 'offered_mpps', '0.00'),
            ('Forwarded, Mpps', 'forwarded_mpps', '0.00'), ('TX refused % (full-rate windows)', 'tx_refused_pct', '0.000'),
            ('RX lost % (full-rate windows)', 'rx_lost_pct', '0.000'), ('Refused, whole run', 'refused_whole_run', '#,##0'),
            ('RX lost, whole run', 'rx_lost_whole_run', '#,##0'), ('Stranded at exit (app TX - NIC TX)', 'stranded', '#,##0'),
            ('CPU busy % avg', 'cpu_avg', '0.0'), ('Busy cycles per packet', 'cyc_per_pkt', '0'),
            ('Forwarded per core, Mpps', 'tx_per_core_mpps', None), ('Refused per core (windows)', 'refused_per_core', None),
            ('Final TX per core', 'final_tx_per_core', None), ('Final drops per core', 'final_drops_per_core', None),
            ('SQ in flight at exit', 'in_flight_now', None), ('Refused claims /s', 'sw_refused_per_s', '#,##0'),
            ('Doorbells rung /s', 'sw_db_rings_per_s', '#,##0'), ('Doorbell lock busy /s', 'sw_db_busy_per_s', '#,##0'),
            ('Completion passes /s', 'sw_comp_calls_per_s', '#,##0'),
            ('Completion lock busy /s', 'sw_comp_busy_per_s', '#,##0'), ('ESP SN reorders', 'sn_reorders', '#,##0'),
            ('Reordered %', 'sn_reorder_pct', '0.000'), ('Requester RX missed', 'req_rx_missed', '#,##0'),
            ('RTT p50, us', 'rtt_p50', '0'), ('RTT p99, us', 'rtt_p99', '0'), ('RTT p99.9, us', 'rtt_p99.9', '0'),
            ('RTT max, us', 'rtt_max', '0'), ('Matched %', 'matched_pct', '0.00'), ('Stream verdict', 'stream_verdict', None),
            ('Tag', 'tag', None)]
POINT_TABLE = [('Case', 'label', None), ('Work', 'work', None), ('Knob', 'knob', None), ('Frame, B', 'frame', '0'),
               ('Max loss-free, Mpps (3 of 3 pass)', 'max_mpps', '0.00'), ('Generator-bound', 'generator_bound', None),
               ('Forwarded, Mpps', 'forwarded_mpps', '0.00'), ('CPU busy % avg', 'cpu_avg', '0.0'),
               ('CPU busy % per core', 'cpu_per_core', None), ('Busy cycles per packet', 'cyc_per_pkt', '0'),
               ('Work spin, cycles per packet', 'work_cyc_per_pkt', '0'), ('Core ns per packet', 'core_ns_per_pkt', '0.0'),
               ('Doorbell lock busy fraction', 'sw_db_busy_frac', '0.000'),
               ('Completion lock busy fraction', 'sw_comp_busy_frac', '0.000'),
               ('Next rate, failed, Mpps', 'first_fail_mpps', '0.00'), ('What failed there', 'first_fail_limit', None),
               ('Runs', 'runs', '0')]


def build_summary(wb):
    ws = wb.active
    ws.title = 'Summary'
    ws.column_dimensions['A'].width = 150
    lines = [
        ('Software-shared SQ in stride placement (--sw-sq N --sw-sq-stride), characterized as the PMD is, '
         'against mu_sq in the same layout and RSS at equal cores (finding 35)', True),
        ('danger51 ConnectX-9 0000:17:00.1 (DUT), danger50 requester; 1 packet per WQE, --rxd 1024, mu_sq_comp_n=128, '
         'MUSQ_BUILD=o3; harness/campaign.py; method and tables in README.md beside this workbook.', False),
        ('Strict pass rule: nothing refused and nothing lost at RX over the whole run (up to 2 non-test frames), offered '
         '>= 98 % of the target, no ESP SN reorder for stride and mu_sq with one flow per group; 3 of 3 runs at the max.',
         False),
        ('Fixed-rate sheets (A1, A1b, A2, B2, B3, D1, D2 screen) record what happened; they do not pass or fail.', False),
        ('Stranded = packets the app\'s TX queues accepted minus packets the NIC sent, over the DUT\'s life: posted '
         'but never announced to the NIC (a held ring, or a missed doorbell at the end of traffic).', False),
    ]
    for i, (t, b) in enumerate(lines, 1):
        cell(ws, i, 1, t, bold=b, size=12 if b else 10, wrap=True)
    k = [r for blk in ('K0', 'K1') for r in (points(blk) if blk == 'K0' else runs(blk))]
    r = len(lines) + 2
    cell(ws, r, 1, 'Controls: K0 (strict) and K1 (3 runs at K0\'s max, after everything else)', bold=True)
    for x in k:
        r += 1
        if 'point' in x:
            cell(ws, r, 1, f"K0 swsq2x2s at 0 ns: {x['max_mpps']} Mpps loss-free ({x['runs']} runs; findings 32-33: 74)")
        else:
            cell(ws, r, 1, f"K1 {x['tag']}: {'pass' if x['pass'] == 'yes' else 'FAIL ' + str(x['limit'])}, forwarded "
                           f"{x['forwarded_mpps']} Mpps")
    ex = os.path.join(ROOT, 'existing-summary.txt')
    if os.path.exists(ex):
        r += 2
        cell(ws, r, 1, 'From the runs already made (harness/analyze_existing.py, no traffic)', bold=True)
        for ln in open(ex).read().splitlines():
            r += 1
            cell(ws, r, 1, ln)


def window_series(tag):
    """Forwarded and offered Mpps per 1 s window of one run, from its DUT stats CSV."""
    out = defaultdict(dict)
    path = os.path.join(RAW, f'dut_{tag}.csv')
    if not os.path.exists(path):
        return []
    with open(path) as f:
        for x in csv.reader(f):
            if len(x) == 11 and x[4] == '0' and x[5] == 'summary' and x[7] in ('tx_pps', 'offered_pps'):
                out[int(x[1])][x[7]] = float(x[10]) / 1e6
                out[int(x[1])]['t'] = float(x[2])
    rows = [dict(t=v['t'], fwd=v.get('tx_pps', 0), off=v.get('offered_pps', 0)) for _, v in sorted(out.items())]
    first = next((i for i, v in enumerate(rows) if v['off'] > 0.01), 0)
    t0 = rows[first]['t'] if rows else 0
    return [dict(t=v['t'] - t0, fwd=v['fwd'], off=v['off']) for v in rows[max(0, first - 1):]]


def build_A(wb):
    a1, a1b, a2 = runs('A1'), runs('A1b'), runs('A2') + runs('S-A2')
    if not (a1 or a1b or a2):
        return
    ws = wb.create_sheet('A imbalance')
    r = 1
    if a1:
        _, _, r = table(ws, r, RUN_COLS, a1, 'A1: one queue idle (1 ring x 2 cores, plain mode, --steer-src, NIC ESP, '
                                            '--rps-per-src r,0)')
        r += 2
    if a1b:
        cols = [('Case', 'case', None), ('Phase 1 offered, Mpps', 'p1_offered_mpps', '0.00'),
                ('Phase 1 forwarded, Mpps', 'p1_forwarded_mpps', '0.00'), ('Phase 2 offered, Mpps', 'p2_offered_mpps', '0.00'),
                ('Phase 2 forwarded, Mpps', 'p2_forwarded_mpps', '0.00')] + RUN_COLS[8:]
        _, _, r = table(ws, r, cols, a1b, 'A1b: queue 1 idle for 3 s, then both queues loaded (one DUT, two requester '
                                          'runs)')
        r += 2
        # the per-window time series of the first stride and mu_sq run
        ser = []
        for case in ('p_swsq1x2s', 'p_musq1x2'):
            tag = next((x['tag'] for x in a1b if x['case'] == case), None)
            if tag:
                ser.append((short(case), COLOR[kind(case)], window_series(tag)))
        cm, blocks, r = grouped(ws, r, [('Seconds since traffic started', 't', '0.0'), ('Forwarded, Mpps', 'fwd', '0.00'),
                                        ('Offered, Mpps', 'off', '0.00')],
                                [(lab, col, rows) for lab, col, rows in ser], 'A1b per 1 s window (first run of each)')
        if blocks:
            ch = chart('A1b: forwarded per 1 s window while queue 1 is idle, then loaded', 'Seconds since traffic started',
                       'Mpps', xmin=0)
            for i, (lab, col, r1, r2) in enumerate(blocks):
                add(ch, ws, cm['t'], cm['fwd'], r1, r2, f'{lab} forwarded', 2 * i, col)
                add(ch, ws, cm['t'], cm['off'], r1, r2, f'{lab} offered', 2 * i + 1, col, dash='dash')
            ws.add_chart(ch, f'{L(10)}{r - 30 if r > 30 else 1}')
        r += 2
    if a2:
        for x in a2:
            ps = str(x.get('per_src') or '').split('/')
            if len(ps) == 2:
                x['ratio'] = float(ps[1]) / float(ps[0])
                x['ra'] = float(ps[0])
        m = mean_by([x for x in a2 if 'ratio' in x], ['case', 'ra', 'ratio'],
                    ['offered_mpps', 'forwarded_mpps', 'tx_refused_pct', 'stranded'])
        for x in m:
            x['label'] = short(x['case'])
        groups = []
        for ra in sorted({x['ra'] for x in m}):
            for case in ('p_swsq1x2s', 'p_musq1x2', 'p_claims1x2', 'p_rss2'):
                rows = sorted((x for x in m if x['case'] == case and x['ra'] == ra), key=lambda x: x['ratio'])
                groups.append((f'{short(case)}, queue 0 at {ra:g} Mpps', COLOR[kind(case)], rows))
        cm, blocks, r = grouped(ws, r, [('Case', 'label', None), ('Queue 0, Mpps', 'ra', '0'),
                                        ('Queue 1 / queue 0', 'ratio', '0.00'), ('Offered, Mpps', 'offered_mpps', '0.00'),
                                        ('Forwarded, Mpps', 'forwarded_mpps', '0.00'),
                                        ('TX refused %', 'tx_refused_pct', '0.00'), ('Stranded', 'stranded', '#,##0'),
                                        ('Runs', 'n', '0')], groups, 'A2: forwarded against the load ratio of the two '
                                                                     'queues (mean of the runs)')
        for ra in sorted({x['ra'] for x in m}):
            ch = chart(f'A2: forwarded with queue 0 at {ra:g} Mpps and queue 1 at a fraction of it',
                       'Queue 1 load / queue 0 load', 'Forwarded (Mpps)', xmin=0, xmax=1)
            for i, (lab, col, r1, r2) in enumerate(b for b in blocks if f'at {ra:g} Mpps' in b[0]):
                add(ch, ws, cm['ratio'], cm['forwarded_mpps'], r1, r2, lab.split(',')[0], i, col)
            ws.add_chart(ch, f'{L(12)}{r + 1}')
            r += 28
        r += 2
        _, _, r = table(ws, r, RUN_COLS, a2, 'A2 runs')


def prev_points(case):
    return [{k: num(v) for k, v in x.items()} for x in load(os.path.join(PREV, f'points-{case}.csv'))]


def build_A3(wb):
    pts = points('A3') + points('S-A3')
    if not pts:
        return
    ws = wb.create_sheet('A3 variable work')
    for p in pts:
        p['label'] = short(p['case'])
        p['work_ns_measured'] = p['work_cyc_per_pkt'] / HZ * 1e9 if isinstance(p.get('work_cyc_per_pkt'), (int, float)) else None
    cols = POINT_TABLE + [('Work as measured, ns per packet', 'work_ns_measured', '0.0')]
    groups = []
    for case in ('swsq2x2s', 'musq2x2', 'rss2'):
        rows = sorted((p for p in pts if p['case'] == case), key=lambda p: p['work_ns_measured'] or 0)
        groups.append((f'{short(case)}, variable work', COLOR[kind(case)], rows))
    for case in ('swsq2x2s', 'musq2x2', 'rss2'):
        rows = []
        for p in prev_points(case):
            rows.append(dict(label=short(case), work=f"fixed:{p['work_ns']}", max_mpps=p['max_mpps'],
                             forwarded_mpps=p['forwarded_mpps'], cpu_avg=p['cpu_avg'], cyc_per_pkt=p['cyc_per_pkt'],
                             work_cyc_per_pkt=p['work_cyc_per_pkt'],
                             work_ns_measured=(p['work_cyc_per_pkt'] or 0) / HZ * 1e9))
        groups.append((f'{short(case)}, fixed work (findings 27-32)', COLOR[kind(case)], rows))
    cm, blocks, r = grouped(ws, 1, cols, groups, 'A3: max loss-free throughput with variable work (exp, bimodal) and '
                                                 'with fixed work, against the work as measured')
    ch = chart('A3: max loss-free throughput against the mean work per packet as measured, 2x2 layouts and RSS2',
               'Work per packet as measured (ns)', 'Max loss-free (Mpps)', xmin=0)
    for i, (lab, col, r1, r2) in enumerate(blocks):
        add(ch, ws, cm['work_ns_measured'], cm['max_mpps'], r1, r2, lab, i, col,
            dash='dash' if 'fixed' in lab else None)
    ws.add_chart(ch, f'{L(len(cols) + 2)}2')


def build_B(wb):
    b2 = runs('B2') + runs('S-B2')
    b3 = runs('B3')
    if not (b2 or b3):
        return
    ws = wb.create_sheet('B order')
    r = 1
    if b2:
        for x in b2:
            x['label'] = short(x['case']) + ('' if x['work'] == 'fixed:0' else f", {x['work']}")
            x['drops'] = (x.get('refused_whole_run') or 0) + max(0, x.get('rx_lost_whole_run') or 0)
            x['cls'] = f"drops {'>0' if x['drops'] > 2 else '0'}, reorders {'>0' if x.get('sn_reorders') else '0'}"
        groups = []
        for lab in sorted({x['label'] for x in b2}):
            rows = sorted((x for x in b2 if x['label'] == lab), key=lambda x: x['offered_mpps'] or 0)
            groups.append((lab, COLOR[kind(rows[0]['case'])], rows))
        cols = [('Case', 'label', None), ('Target, Mpps', 'target_mpps', '0.00'), ('Offered, Mpps', 'offered_mpps', '0.00'),
                ('Forwarded, Mpps', 'forwarded_mpps', '0.00'), ('Drops, whole run', 'drops', '#,##0'),
                ('Stranded', 'stranded', '#,##0'), ('Reordered %', 'sn_reorder_pct', '0.000'),
                ('ESP SN max back', 'sn_max_back', '#,##0'), ('Class', 'cls', None), ('Tag', 'tag', None)]
        cm, blocks, r = grouped(ws, r, cols, groups, 'B2: order at fixed offered rates around the strict max')
        ch = chart('B2: share of responses out of order against the offered rate', 'Offered (Mpps)', 'Reordered (%)')
        ch2 = chart('B2: packets dropped over the whole run against the offered rate', 'Offered (Mpps)',
                    'Drops (refused + RX lost)')
        for i, (lab, col, r1, r2) in enumerate(blocks):
            add(ch, ws, cm['offered_mpps'], cm['sn_reorder_pct'], r1, r2, lab, i, col)
            add(ch2, ws, cm['offered_mpps'], cm['drops'], r1, r2, lab, i, col)
        ws.add_chart(ch, f'{L(12)}2')
        ws.add_chart(ch2, f'{L(12)}30')
        r = max(r, 58) + 2
    if b3:
        cols = [('Case', 'case', None), ('Work', 'work', None), ('Load predicted', 'stream_load_pred', '0.00'),
                ('Offered, Mpps', 'offered_mpps', '0.00'), ('Forwarded, Mpps', 'forwarded_mpps', '0.00'),
                ('Verdict', 'stream_verdict', None), ('In order', 'stream_in_order', '#,##0'),
                ('Reordered', 'stream_reordered', '#,##0'), ('Missing', 'stream_missing', '#,##0'),
                ('Duplicates', 'stream_dups', '#,##0'), ('Corrupted', 'stream_corrupted', '#,##0'),
                ('Reorder extent max', 'stream_ext_max', '#,##0'), ('Reorder extent mean', 'stream_ext_mean', '0.00'),
                ('DUT refused, whole run', 'refused_whole_run', '#,##0'), ('DUT RX lost, whole run', 'rx_lost_whole_run', '#,##0'),
                ('Stranded', 'stranded', '#,##0'), ('CPU busy %', 'cpu_avg', '0.0'), ('Tag', 'tag', None)]
        table(ws, r, cols, b3, 'B3: one flow (one software-ESP SA from one requester lcore) sent as a file and compared '
                               '(stream_compare.py), 1 ring x 2 cores, load set with --work')


def build_C1(wb):
    pts = points('C1')
    if not pts:
        return
    ws = wb.create_sheet('C1 scaling')
    for p in pts:
        c = p['case']
        p['label'] = short(c)
        k = kind(c)
        if k == 'rss':
            p['cores'], p['rings'] = int(c[3:]), 0
        else:
            g, n = c[len(k):].rstrip('s').split('x')
            p['rings'], p['cores'] = int(g), int(g) * int(n)
        p['per_core'] = p['max_mpps'] / p['cores']
    prev = []
    for case in ('swsq2x2s', 'swsq2x4s', 'swsq2x8s', 'musq2x2', 'musq2x4', 'musq2x8'):
        p0 = next((x for x in prev_points(case) if x['work_ns'] == 0), None)
        if p0:
            n = int(case[-2] if case.endswith('s') else case[-1])
            prev.append(dict(case=case, label=short(case) + ' (findings 32-33)', rings=2, cores=2 * n,
                             max_mpps=p0['max_mpps'], forwarded_mpps=p0['forwarded_mpps'], cpu_avg=p0['cpu_avg'],
                             per_core=p0['max_mpps'] / (2 * n), first_fail_limit=p0['first_fail_limit']))
    cols = [('Case', 'label', None), ('Rings', 'rings', '0'), ('Cores', 'cores', '0')] + POINT_TABLE[4:] + [
        ('Per core, Mpps', 'per_core', '0.00')]
    groups = []
    for k, rings in (('swsq', 1), ('musq', 1), ('swsq', 2), ('musq', 2), ('swsq', 4), ('musq', 4)):
        src = prev if rings == 2 else pts
        rows = sorted((p for p in src if kind(p['case']) == k and p['rings'] == rings), key=lambda p: p['cores'])
        groups.append((f"{'stride' if k == 'swsq' else 'mu_sq'}, {rings} ring{'s' if rings > 1 else ''}", COLOR[k], rows))
    groups.append(('RSS', COLOR['rss'], sorted((p for p in pts if kind(p['case']) == 'rss'), key=lambda p: p['cores'])))
    cm, blocks, r = grouped(ws, 1, cols, groups, 'C1: max loss-free throughput at 0 ns against cores, per number of '
                                                 'rings (shared SQs)')
    ch = chart('C1: max loss-free throughput at 0 ns, 128 B, against forwarding cores', 'Forwarding cores',
               'Max loss-free (Mpps)', xmin=0, xmax=17)
    for i, (lab, col, r1, r2) in enumerate(blocks):
        add(ch, ws, cm['cores'], cm['max_mpps'], r1, r2, lab, i, col, dash='dash' if '4 rings' in lab else None)
    ws.add_chart(ch, f'{L(len(cols) + 2)}2')


def build_C2(wb):
    pts = points('C2')
    if not pts:
        return
    ws = wb.create_sheet('C2 frames')
    for p in pts:
        p['label'] = short(p['case'])
        wire = p['frame'] if kind(p['case']) == 'rss' else p['frame'] - 2
        p['gbps'] = p['max_mpps'] * (wire + 20) * 8 / 1000
    cols = POINT_TABLE + [('Gbit/s on the wire (frame + 20 B)', 'gbps', '0.0')]
    groups = [(short(c), COLOR[kind(c)], sorted((p for p in pts if p['case'] == c), key=lambda p: p['frame']))
              for c in ('swsq1x2s', 'musq1x2', 'rss2')]
    cm, blocks, r = grouped(ws, 1, cols, groups, 'C2: max loss-free throughput at 0 ns against the frame size, 1 ring x '
                                                 '2 cores and RSS2')
    ch = chart('C2: max loss-free throughput against the frame size', 'Frame (B)', 'Max loss-free (Mpps)', xmin=0,
               xmax=1600)
    ch2 = chart('C2: the same in Gbit/s on the wire', 'Frame (B)', 'Gbit/s', xmin=0, xmax=1600)
    for i, (lab, col, r1, r2) in enumerate(blocks):
        add(ch, ws, cm['frame'], cm['max_mpps'], r1, r2, lab, i, col)
        add(ch2, ws, cm['frame'], cm['gbps'], r1, r2, lab, i, col)
    ws.add_chart(ch, f'{L(len(cols) + 2)}2')
    ws.add_chart(ch2, f'{L(len(cols) + 2)}30')


def build_D1(wb):
    d1 = runs('D1')
    if not d1:
        return
    ws = wb.create_sheet('D1 latency')
    for x in d1:
        x['mode'] = 'accumulate' if 'accumulate' in str(x.get('knob')) else 'immediate'
        x['label'] = short(x['case']) + (' plain RSS mode' if '_pr_' in x['case'] else '') + \
            ('' if x['mode'] == 'immediate' else ', accumulate')
    m = mean_by(d1, ['label', 'case', 'mode', 'target_mpps'],
                ['offered_mpps', 'forwarded_mpps', 'rtt_p50', 'rtt_p90', 'rtt_p99', 'rtt_p99.9', 'rtt_max', 'matched_pct',
                 'rx_lost_whole_run', 'refused_whole_run', 'stranded', 'sn_reorder_pct'])
    groups = []
    for lab in sorted({x['label'] for x in m}):
        rows = sorted((x for x in m if x['label'] == lab), key=lambda x: x['target_mpps'])
        groups.append((lab, COLOR[kind(rows[0]['case'])], rows))
    cols = [('Case', 'label', None), ('Target, Mpps', 'target_mpps', '0.0'), ('Offered, Mpps', 'offered_mpps', '0.00'),
            ('Forwarded, Mpps', 'forwarded_mpps', '0.00'), ('RTT p50, us', 'rtt_p50', '0.0'),
            ('RTT p90, us', 'rtt_p90', '0.0'), ('RTT p99, us', 'rtt_p99', '0.0'), ('RTT p99.9, us', 'rtt_p99.9', '0.0'),
            ('RTT max, us', 'rtt_max', '0'), ('Matched %', 'matched_pct', '0.00'),
            ('RX lost, whole run', 'rx_lost_whole_run', '#,##0'), ('Refused, whole run', 'refused_whole_run', '#,##0'),
            ('Stranded', 'stranded', '#,##0'), ('Reordered %', 'sn_reorder_pct', '0.000'), ('Runs', 'n', '0')]
    cm, blocks, r = grouped(ws, 1, cols, groups, 'D1: round-trip time against load (--work header, service 0, '
                                                 '--tx-mode immediate unless noted; mean of the runs)')
    imm = [b for b in blocks if 'accumulate' not in b[0]]
    for j, (key, t) in enumerate((('rtt_p50', 'median'), ('rtt_p99', 'p99'), ('rtt_p99.9', 'p99.9'))):
        ch = chart(f'D1: RTT {t} against the offered rate, 1 ring x 2 cores and RSS2', 'Offered (Mpps)', f'RTT {t} (us)')
        for i, (lab, col, r1, r2) in enumerate(imm):
            add(ch, ws, cm['offered_mpps'], cm[key], r1, r2, lab, i, col)
        ws.add_chart(ch, f'{L(len(cols) + 2)}{2 + 28 * j}')
    table(ws, max(r, 90) + 2, RUN_COLS, d1, 'D1 runs')


def build_D2(wb):
    d2 = runs('D2')
    if not d2:
        return
    ws = wb.create_sheet('D2 knobs')
    screen = [x for x in d2 if str(x['tag']).startswith('D2_screen_')]
    m = mean_by(screen, ['knob'], ['forwarded_mpps', 'cpu_avg', 'cyc_per_pkt', 'tx_refused_pct', 'stranded',
                                   'sw_db_busy_per_s', 'sw_db_rings_per_s'])
    for x in m:
        rings = (x.get('sw_db_rings_per_s') or 0) + (x.get('sw_db_busy_per_s') or 0)
        x['db_busy_frac'] = x.get('sw_db_busy_per_s', 0) / rings if rings else None
    m.sort(key=lambda x: -(x.get('forwarded_mpps') or 0))
    _, _, r = table(ws, 1, [('Knob (default: mu_sq_comp_n=128, txd 8192, bursts 32, accumulate, auto pool)', 'knob', None),
                            ('Forwarded at 85 Mpps offered, Mpps', 'forwarded_mpps', '0.00'),
                            ('CPU busy %', 'cpu_avg', '0.0'), ('Busy cycles per packet', 'cyc_per_pkt', '0'),
                            ('TX refused %', 'tx_refused_pct', '0.00'), ('Doorbell lock busy fraction', 'db_busy_frac', '0.000'),
                            ('Runs', 'n', '0')], m, 'D2 screen: swsq2x2s at 0 ns, 85 Mpps offered (saturated)')
    pts = points('D2')
    for p in pts:
        p['label'] = short(p['case'])
    if pts:
        table(ws, r + 2, POINT_TABLE, pts, 'D2 strict: the top 3 knobs, and mu_sq / RSS at the best shared one')


# ── block CMP: stride against mu_sq and RSS (max, stranded, order) ─────────

CMP_SETS = [('2x2', ['swsq2x2s', 'musq2x2', 'p_rss4', 'rss2']), ('2x4', ['swsq2x4s', 'musq2x4', 'p_rss8'])]
CMP_WORKS = [('fixed:0', '0 ns'), ('fixed:100', '100 ns')]
CMP_LABEL = {'swsq2x2s': 'stride 2x2', 'musq2x2': 'mu_sq 2x2', 'p_rss4': 'RSS4, 1 ESP SA per core',
             'rss2': 'RSS2 UDP (reference)', 'swsq2x4s': 'stride 2x4', 'musq2x4': 'mu_sq 2x4',
             'p_rss8': 'RSS8, 1 ESP SA per core'}
CMP_CORES = {'swsq2x2s': 4, 'musq2x2': 4, 'p_rss4': 4, 'rss2': 2, 'swsq2x4s': 8, 'musq2x4': 8, 'p_rss8': 8}
CMP_STYLE = {'swsq': ('circle', 'o'), 'musq': ('square', 's'), 'p_rss': ('diamond', 'D'), 'rss2': ('triangle', '^')}
STRAY = 2  # frames the NIC may count at RX that are not test traffic (campaign.py)


def cmp_style(case):
    """(openpyxl marker, matplotlib marker, colour, dashed): unique marker per line in every chart."""
    key = 'p_rss' if case.startswith('p_rss') else 'rss2' if case == 'rss2' else kind(case)
    return CMP_STYLE[key] + (COLOR[kind(case)], case == 'rss2')


def cmp_data():
    """Points, ladder means per (case, work, fraction) and per-(case, work) summaries of block CMP."""
    import re
    import statistics
    pts = {(p['case'], p['work']): p for p in points('CMP')}
    allr = runs('CMP')
    for x in allr:
        x['drops'] = (x.get('refused_whole_run') or 0) + max(0, x.get('rx_lost_whole_run') or 0)
        x['clean'] = x['drops'] <= STRAY
        m = re.search(r'_x([\d.]+)_(\d+)$', str(x['tag']))
        x['frac'] = float(m[1]) if m and not str(x['tag']).startswith('CMP_ctl_') else None
    ladder = mean_by([x for x in allr if x['frac'] is not None], ['case', 'work', 'frac'],
                     ['target_mpps', 'offered_mpps', 'forwarded_mpps', 'steady_d51_tx_mpps', 'drops',
                      'refused_whole_run', 'rx_lost_whole_run', 'stranded', 'sn_reorder_pct', 'cpu_avg',
                      'cyc_per_pkt'])
    for row in ladder:
        same = [x for x in allr if x['frac'] == row['frac'] and x['case'] == row['case'] and x['work'] == row['work']]
        row['stranded_max'] = max(x.get('stranded') or 0 for x in same)
        row['sn_max_back'] = max(x.get('sn_max_back') or 0 for x in same)
        row['label'] = CMP_LABEL[row['case']]
    summ = []
    for layout, names in CMP_SETS:
        for work, wl in CMP_WORKS:
            for n in names:
                p = pts.get((n, work))
                rr = [x for x in allr if x['case'] == n and x['work'] == work and not str(x['tag']).startswith('CMP_ctl_')]
                if not p and not rr:
                    continue
                lad = {x['frac']: x for x in ladder if x['case'] == n and x['work'] == work}
                clean = [x for x in rr if x['clean']]
                dropped = [x for x in rr if not x['clean']]
                sd = [x.get('stranded') or 0 for x in dropped]
                reo = sorted(f for f, x in lad.items() if (x.get('sn_reorder_pct') or 0) > 0)
                order = n != 'rss2'
                s = dict(layout=layout, work=wl, case=n, label=CMP_LABEL[n], cores=CMP_CORES[n],
                         max_mpps=p['max_mpps'] if p else None,
                         generator_bound=p['generator_bound'] if p else None,
                         first_fail=f"{p['first_fail_mpps']} {p['first_fail_limit']}" if p else None,
                         cyc_at_max=p['cyc_per_pkt'] if p else None, strict_runs=p['runs'] if p else None,
                         sat_mpps=max((x.get('forwarded_mpps') or 0) for x in rr) if rr else None,
                         fwd_15=lad.get(1.5, {}).get('forwarded_mpps'),
                         runs=len(rr), clean_runs=len(clean),
                         clean_stranded=sum((x.get('stranded') or 0) > STRAY for x in clean),
                         clean_stranded_max=max([x.get('stranded') or 0 for x in clean], default=None),
                         drop_runs=len(dropped), drop_stranded=sum(v > STRAY for v in sd),
                         drop_stranded_median=statistics.median(sd) if sd else None,
                         drop_stranded_max=max(sd) if sd else None,
                         first_reorder_frac=(reo[0] if reo else 'none') if order else 'n/a (UDP)',
                         reo_11=lad.get(1.1, {}).get('sn_reorder_pct') if order else None,
                         reo_12=lad.get(1.2, {}).get('sn_reorder_pct') if order else None,
                         reo_15=lad.get(1.5, {}).get('sn_reorder_pct') if order else None,
                         reorder_runs=sum(1 for x in rr if (x.get('sn_reorders') or 0) > 0) if order else None,
                         reorder_clean_runs=sum(1 for x in clean if (x.get('sn_reorders') or 0) > 0) if order else None,
                         max_back=max((x.get('sn_max_back') or 0) for x in rr) if order and rr else None)
                summ.append(s)
    ctl = [x for x in allr if str(x['tag']).startswith('CMP_ctl_')]
    return pts, allr, ladder, summ, ctl


CMP_SUMMARY_COLS = [
    ('Layout', 'layout', None), ('Work', 'work', None), ('Case', 'label', None), ('Cores', 'cores', '0'),
    ('Max loss-free in order, Mpps (3 of 3 pass)', 'max_mpps', '0.00'), ('Generator-bound', 'generator_bound', None),
    ('Next rate failed: Mpps, what', 'first_fail', None), ('Busy cycles per packet at the max', 'cyc_at_max', '0'),
    ('Saturation: most forwarded in any run, Mpps', 'sat_mpps', '0.00'),
    ('Forwarded at 1.5x the max, Mpps', 'fwd_15', '0.00'), ('Runs', 'runs', '0'), ('Clean runs (drops <= 2)', 'clean_runs', '0'),
    ('Clean runs that stranded > 2', 'clean_stranded', '0'), ('Max stranded in a clean run', 'clean_stranded_max', '#,##0'),
    ('Runs with drops', 'drop_runs', '0'), ('Of those, stranded > 2', 'drop_stranded', '0'),
    ('Stranded after drops, median', 'drop_stranded_median', '#,##0'), ('Stranded after drops, max', 'drop_stranded_max', '#,##0'),
    ('First ladder fraction with reorders', 'first_reorder_frac', None), ('Reordered % at 1.1x', 'reo_11', '0.000'),
    ('Reordered % at 1.2x', 'reo_12', '0.000'), ('Reordered % at 1.5x', 'reo_15', '0.000'),
    ('Runs with reorders', 'reorder_runs', '0'), ('Clean runs with reorders', 'reorder_clean_runs', '0'),
    ('ESP SN max back (any run)', 'max_back', '#,##0')]
CMP_LADDER_COLS = [
    ('Case', 'label', None), ('Fraction of own max', 'frac', '0.00'), ('Target, Mpps', 'target_mpps', '0.00'),
    ('Offered, Mpps', 'offered_mpps', '0.00'), ('Forwarded, Mpps', 'forwarded_mpps', '0.00'),
    ('NIC TX steady, Mpps', 'steady_d51_tx_mpps', '0.00'), ('Drops, whole run', 'drops', '#,##0'),
    ('Refused, whole run', 'refused_whole_run', '#,##0'), ('RX lost, whole run', 'rx_lost_whole_run', '#,##0'),
    ('Stranded, mean', 'stranded', '#,##0'), ('Stranded, max', 'stranded_max', '#,##0'),
    ('Reordered %', 'sn_reorder_pct', '0.000'), ('ESP SN max back', 'sn_max_back', '#,##0'),
    ('CPU busy %', 'cpu_avg', '0.0'), ('Busy cycles per packet', 'cyc_per_pkt', '0'), ('Runs', 'n', '0')]


def build_CMP(wb):
    pts, allr, ladder, summ, ctl = cmp_data()
    if not allr:
        return
    ws = wb.create_sheet('CMP summary')
    notes = [
        'Block CMP (2026-11-07): stride sw-sq against mu_sq and RSS on max throughput, packets stranded at the end, '
        'and order at high throughput. 128 B, 1 packet per WQE, -O3; NIC ESP, one SA per ring (stride, mu_sq) or per '
        'core (RSS with --steer-src); RSS2 UDP is the reference of findings 28 and 32 (no order check).',
        'Max = strict search (nothing refused or lost over the whole run, offered >= 98 %, no ESP SN reorder; 3 of 3). '
        'Ladder = 2 runs each at 0.9-1.5x of each case\'s own max (skipped above 110 Mpps, the generator; a '
        'generator-bound max gets only <= 1.0x). Saturation = the most forwarded in any run of the case.',
        'Stranded = app TX minus NIC TX when the DUT stops, 1.5 s after the traffic. Clean run = at most 2 packets '
        'dropped over the whole run.']
    for i, t in enumerate(notes, 1):
        cell(ws, i, 1, t, wrap=True)
        ws.row_dimensions[i].height = 42
    ws.column_dimensions['A'].width = 13
    _, _, r = table(ws, len(notes) + 2, CMP_SUMMARY_COLS, summ, 'Per layout, work and case')
    if ctl:
        r += 2
        cell(ws, r, 1, 'Closing control: stride 2x2 at its 0 ns max (K0 this morning: 73.5 Mpps)', bold=True)
        for x in ctl:
            r += 1
            cell(ws, r, 1, f"{x['tag']}: {'pass' if x['pass'] == 'yes' else 'FAIL ' + str(x['limit'])}, offered "
                           f"{x['offered_mpps']} forwarded {x['forwarded_mpps']} Mpps, stranded {x['stranded']}")
    for layout, names in CMP_SETS:
        for work, wl in CMP_WORKS:
            groups = []
            for n in names:
                rows = sorted((x for x in ladder if x['case'] == n and x['work'] == work), key=lambda x: x['frac'])
                groups.append((CMP_LABEL[n], n, rows))
            if not any(g[2] for g in groups):
                continue
            ws = wb.create_sheet(f'CMP {layout} {wl}')
            cm, blocks, r = grouped(ws, 1, CMP_LADDER_COLS, [(lab, n, rows) for lab, n, rows in groups],
                                    f'CMP {layout}, work {wl}: ladder at fractions of each case\'s own strict max '
                                    '(mean of the runs; stranded and max back: max)')
            specs = [('forwarded_mpps', 'Forwarded (Mpps)', 'forwarded against offered', None),
                     ('stranded', 'Stranded at the end (packets, mean of runs)', 'packets stranded in the SQ at the end',
                      None),
                     ('sn_reorder_pct', 'Responses out of order (%)', 'share of responses out of order (ESP SN)',
                      'rss2')]
            for j, (key, yt, what, skip) in enumerate(specs):
                ch = chart(f'CMP {layout}, {wl}: {what}', 'Offered (Mpps)', yt, xmin=0)
                i = 0
                for lab, n, r1, r2 in [(b[0], b[1], b[2], b[3]) for b in blocks]:
                    if n == skip:
                        continue
                    mk_x, _, col, dashed = cmp_style(n)
                    add(ch, ws, cm['offered_mpps'], cm[key], r1, r2, lab, i, col, dash='dash' if dashed else None)
                    ch.series[-1].marker.symbol = mk_x
                    i += 1
                ws.add_chart(ch, f'{L(len(CMP_LADDER_COLS) + 2)}{2 + 28 * j}')
    ws = wb.create_sheet('CMP runs')
    table(ws, 1, [('Fraction', 'frac', '0.00')] + RUN_COLS + [('ESP SN max back', 'sn_max_back', '#,##0')], allr,
          f'All {len(allr)} runs of block CMP (strict search, ladder, control)')


def build_runs(wb):
    ws = wb.create_sheet('Runs')
    allr = []
    for blk in ('smoke', 'K0', 'A1', 'A1b', 'A2', 'A3', 'B2', 'B3', 'C1', 'D1', 'C2', 'D2', 'S-A3', 'S-B2', 'S-A2', 'K1'):
        for x in runs(blk):
            x['block'] = blk
            allr.append(x)
    table(ws, 1, [('Block', 'block', None)] + RUN_COLS, allr, f'All {len(allr)} runs')


def build_existing(wb):
    rows = [{k: num(v) for k, v in x.items()} for x in load(os.path.join(ROOT, 'existing-runs.csv'))]
    if not rows:
        return
    ws = wb.create_sheet('Existing runs')
    cols = [('Campaign', 'campaign', None), ('Case', 'case', None), ('Work ns or NF', 'work_or_nf', None),
            ('Target, Mpps', 'target_mpps', '0.00'), ('Pass', 'pass', None), ('What failed', 'limit', None),
            ('Drops, whole run', 'drops', '#,##0'), ('ESP SN reorders', 'sn_reorders', '#,##0'),
            ('Reordered %', 'sn_reorder_pct', '0.000'), ('Class', 'class', None), ('Stranded', 'stranded', '#,##0'),
            ('Packets per doorbell', 'pkts_per_db', '0.0'), ('Doorbell lock busy fraction', 'db_busy_frac', '0.000'),
            ('Completion lock busy fraction', 'comp_busy_frac', '0.000'), ('Tag', 'tag', None)]
    table(ws, 1, cols, rows, 'Runs of ../musq2x2-work-2026-11-02 and ../nf-transit-2026-11-05 re-read '
                             '(analyze_existing.py)')


def main():
    wb = Workbook()
    build_summary(wb)
    for fn in (build_CMP, build_A, build_A3, build_B, build_C1, build_C2, build_D1, build_D2, build_existing,
               build_runs):
        fn(wb)
    wb.save(OUT)
    print(f'wrote {OUT}: sheets {wb.sheetnames}')


if __name__ == '__main__':
    main()
