#!/usr/bin/env python3
"""Workbook from points-<case>.csv and runs-<case>.csv:
docs/results/musq2x2-vs-rss2-work-128B-2026-11-02.xlsx. Other frame sizes (sweep.py --frame,
points-<case>-<n>B.csv) get a sheet against the 128 B point at the same work. Measured numbers are plain values (no
LibreOffice on the hosts to recalculate formulas); the charts are native Excel charts on the
Table sheet's cells, every line in a chart with its own marker symbol (one per case throughout)."""
import argparse
import csv
import math
import os
import re
from collections import defaultdict

from openpyxl import Workbook
from openpyxl.chart import Reference, ScatterChart, Series
from openpyxl.chart.axis import ChartLines
from openpyxl.chart.marker import Marker
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.drawing.line import LineProperties
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter as L

from sweep import CASE_ORDER, CASES, FRAME, RAW, ROOT, SIZE_GROUPS, WORK, points_csv, runs_csv, rx_lost_whole_run

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(os.path.dirname(HERE)), 'musq2x2-vs-rss2-work-128B-2026-11-02.xlsx')
SPIN = os.path.join(os.path.dirname(HERE), 'spin-cost.csv')  # spin_cost.c: what each --work fixed:<ns> really spins
F = 'Arial'
HEAD = PatternFill('solid', fgColor='E8E8E4')
GRID = 'E1E0D9'
AXIS = '898781'
GREY = '898781'
STYLE = {'musq2x2': ('circle', '2A78D6'), 'musq2x4': ('triangle', '1A9E77'), 'musq2x8': ('diamond', '7D4FB8'),
         'swsq2x2': ('star', 'B8860B'), 'swsq2x2s': ('plus', 'C2185B'),
         'swsq2x4': ('x', '8C6D1F'), 'swsq2x4s': ('dash', '00838F'), 'swsq2x8': ('dot', '5D4037'), 'swsq2x8s': ('triangle', '6D6E00'),
         'rss2': ('square', 'D95926')}  # case -> marker, colour, in every chart
# bytes on the wire: ESP from the requester's NIC, UDP as sent
WIRE = {c: FRAME if c.startswith('rss') else FRAME - 2 for c in CASES}
MUSQ = [c for c in CASE_ORDER if c != 'rss2']  # the shared-SQ cases, each against RSS2
# (header, key, number format); the charts read the columns by key
TABLE_COLS = [('Work per packet, ns (--work fixed:<ns>)', 'work_ns', '0'),
              ('Spin per packet as measured, ns (spin-cost.csv)', 'spin_ns', '0.0'),
              ('Max dropless throughput, Mpps (offered, 3 of 3 runs pass)', 'max_mpps', '0.00'),
              ('Highest rate tried whose full-rate windows lost nothing (start of traffic excluded; a lower bound), Mpps',
               'steady_ok_mpps', '0.00'),
              ('Forwarded there, Mpps (mean of the 3)', 'forwarded_mpps', '0.00'), ('Forwarded min', 'forwarded_min', '0.00'),
              ('Forwarded max', 'forwarded_max', '0.00'), ('Per core, Mpps', 'per_core', '0.00'),
              ('Gbit/s on the wire (frame + 20 B overhead)', 'gbps', '0.0'),
              ('CPU busy %, average over the cores', 'cpu_avg', '0.0'), ('CPU busy %, busiest core', 'cpu_max', '0.0'),
              ('CPU busy % per core, lcore order', 'cpu_per_core', None),
              ('Busy cycles per packet (TSC)', 'cyc_per_pkt', '0'), ('Of which work spin, cycles', 'work_cyc_per_pkt', '0'),
              ('Core time per packet, ns (cores / forwarded)', 'core_ns_per_pkt', '0.0'),
              ('Of it apart from the measured spin, ns', 'other_ns_per_pkt', '0.0'),
              ('TX refused over the whole runs, start-up included (sum of the 3)', 'refused_whole_run', '#,##0'),
              ('Next rate tried, failed, Mpps', 'first_fail_mpps', '0.00'), ('What failed there', 'first_fail_limit', None),
              ('TX refused there, whole run incl. start-up', 'ff_refused_run', '#,##0'),
              ('RX lost there, whole run incl. start-up', 'ff_lost_run', '#,##0'),
              ('TX refused % there', 'first_fail_refused_pct', '0.000'), ('RX lost % there', 'first_fail_lost_pct', '0.000'),
              ('Forwarded there, Mpps', 'first_fail_forwarded_mpps', '0.00'), ('CPU busy % there', 'first_fail_cpu_avg', '0.0'),
              ('Search resolution, Mpps', 'resolution', '0.00'), ('Runs in the search', 'runs', '0')]
KEYS = [k for _, k, _ in TABLE_COLS]
COL = {k: i + 1 for i, k in enumerate(KEYS)}


def load(path):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


def num(v):
    if v in ('', None):
        return None
    try:
        return int(v)
    except ValueError:
        try:
            return float(v)
        except ValueError:
            return v


def with_whole_run(runs):
    """Runs with the RX loss over the whole run; taken from each run's DUT stats CSV where the
    runs file has no value."""
    for r in runs:
        if r.get('rx_lost_whole_run') in ('', None):
            path = os.path.join(RAW, f"dut_{r['tag']}.csv")
            r['rx_lost_whole_run'] = rx_lost_whole_run(path) if os.path.exists(path) else 0
        r['rx_lost_whole_run'] = int(r['rx_lost_whole_run'])
    return runs


def drops_per_window(tag):
    """Packets lost at RX plus refused at TX in each 1 s window that carried traffic, from the run's
    DUT stats CSV (the runs files keep percentages to 4 decimals, too coarse for a few dozen drops)."""
    lost, refused, off = defaultdict(int), defaultdict(int), defaultdict(float)
    with open(os.path.join(RAW, f'dut_{tag}.csv')) as f:
        for x in csv.reader(f):
            if len(x) == 11 and x[4] == '0':
                w = int(x[1])
                if x[5] == 'port' and x[7] == 'rx_missed':
                    lost[w] = int(x[9])
                elif x[5] == 'core' and x[7] == 'tx_drops':
                    refused[w] += int(x[9])
                elif x[5] == 'summary' and x[7] == 'offered_pps':
                    off[w] = float(x[9])
    return [lost[w] + refused[w] for w in sorted(w for w in off if off[w] > 0)]


def failure(run):
    """What failed in a run: the pass rule's letters, and where the drops were when the
    full-rate windows show none above 0.01 % (ORDER under mu_sq, DROP for any case): at the
    start of traffic (all in its first two seconds) or through the run."""
    toks = run['limit'].split('+')
    if 'TX' not in toks and 'RX' not in toks and (int(run['refused_whole_run']) or run['rx_lost_whole_run']):
        per = drops_per_window(run['tag'])
        where = 'at the start of traffic only' if sum(per[2:]) == 0 else 'through the run, under 0.01 %'
        return f'ORDER, after drops {where}' if 'ORDER' in toks else f'DROP: drops {where}'
    return run['limit']


def spin_ns():
    """--work fixed:<ns> -> the spin's mean length in ns; 0 spins not at all (work off)."""
    out = {int(r['ns']): float(r['mean_ns']) for r in load(SPIN)}
    out[0] = 0.0
    return out


def points(case, runs, path=None, wire=None):
    spin = spin_ns()
    lanes = len(CASES[case]['lcores'])
    wire = wire or WIRE[case]
    out = []
    for r in load(path or points_csv(case)):
        p = {k: num(v) for k, v in r.items()}
        p['cpu_per_core'] = r['cpu_per_core'].replace('/', ' / ')
        p['first_fail_limit'] = r['first_fail_limit'] or '-'
        fail = next((x for x in runs if int(x['work_ns']) == p['work_ns'] and x['pass'] == 'False'
                     and math.isclose(float(x['target_mpps']), p['first_fail_mpps'])), None)
        if fail:
            p['first_fail_limit'] = failure(fail)
            p['ff_refused_run'] = int(fail['refused_whole_run'])
            p['ff_lost_run'] = fail['rx_lost_whole_run']
        p['per_core'] = p['forwarded_mpps'] / lanes
        steady = [float(x['target_mpps']) for x in runs if int(x['work_ns']) == p['work_ns']
                  and float(x['tx_refused_pct']) == 0 and float(x['rx_lost_pct']) == 0
                  and float(x['offered_mpps']) >= 0.98 * float(x['target_mpps'])]
        p['steady_ok_mpps'] = max(steady) if steady else None
        p['gbps'] = p['forwarded_mpps'] * (wire + 20) * 8 / 1000
        p['frame'] = wire
        p['spin_ns'] = spin[p['work_ns']]
        p['core_ns_per_pkt'] = 1000 * lanes / p['forwarded_mpps']
        p['other_ns_per_pkt'] = p['core_ns_per_pkt'] - p['spin_ns']
        out.append(p)
    return sorted(out, key=lambda p: p['work_ns'])


def cell(ws, r, c, v, bold=False, fmt=None, wrap=False, fill=None, size=10):
    x = ws.cell(row=r, column=c, value=v)
    x.font = Font(name=F, size=size, bold=bold)
    if fmt:
        x.number_format = fmt
    if wrap:
        x.alignment = Alignment(wrap_text=True, vertical='top')
    if fill:
        x.fill = fill
    return x


def build_table(wb, data):
    """One block per case; returns the sheet and each block's first and last data row."""
    ws = wb.create_sheet('Table')
    cell(ws, 1, 1, f'One row per work point and case, {FRAME} B', bold=True, size=12)
    r, refs = 3, {}
    for case, pts in data.items():
        cell(ws, r, 1, CASES[case]['label'], bold=True)
        r += 1
        for c, (h, _, _) in enumerate(TABLE_COLS, 1):
            cell(ws, r, c, h, bold=True, wrap=True, fill=HEAD)
        ws.row_dimensions[r].height = 80
        r += 1
        refs[case] = (r, r + len(pts) - 1)
        for p in pts:
            for c, (_, k, f) in enumerate(TABLE_COLS, 1):
                cell(ws, r, c, p.get(k), fmt=f)
            r += 1
        r += 1
    for c in range(1, len(TABLE_COLS) + 1):
        ws.column_dimensions[L(c)].width = 13
    ws.column_dimensions[L(COL['cpu_per_core'])].width = 26
    ws.freeze_panes = 'B3'
    return ws, refs


def style_chart(ch, title, ytitle, ymax, yunit, xmax, xtitle):
    ch.title = title
    ch.style = 2
    ch.scatterStyle = 'lineMarker'
    ch.width, ch.height = 30, 16
    ch.legend.position = 'b'
    ch.x_axis.title = xtitle
    ch.y_axis.title = ytitle
    for ax, hi, unit in ((ch.x_axis, xmax, 20), (ch.y_axis, ymax, yunit)):
        ax.scaling.min, ax.scaling.max = 0, hi
        ax.majorUnit = unit
        ax.delete = False
        ax.number_format = '0'
        ax.tickLblPos = 'low'
        ax.majorGridlines = ChartLines(spPr=GraphicalProperties(ln=LineProperties(solidFill=GRID, w=9525)))
        ax.graphicalProperties = GraphicalProperties(ln=LineProperties(solidFill=AXIS, w=9525))


def series(ws, key, rows, label, marker, color, dash=None, x='work_ns'):
    first, last = rows
    s = Series(Reference(ws, min_col=COL[key], min_row=first, max_row=last),
               Reference(ws, min_col=COL[x], min_row=first, max_row=last), title=label)
    s.smooth = False
    s.graphicalProperties = GraphicalProperties(ln=LineProperties(solidFill=color, w=22000, prstDash=dash))
    s.marker = Marker(symbol=marker, size=8)
    s.marker.graphicalProperties = GraphicalProperties(solidFill=color, ln=LineProperties(solidFill=color))
    return s


def build_graph(wb, ws, refs, data):
    g = wb.create_sheet('Graph', 1)
    allp = [p for pts in data.values() for p in pts]
    req_x = f'Synthetic work per packet requested (ns, --work fixed:<ns>), {FRAME} B frames'
    spin_x = f'Spin per packet as measured (ns), {FRAME} B frames'
    xmax = 20 * math.ceil(max(p['work_ns'] for p in allp) / 20) or 20
    smax = 20 * math.ceil(max(p['spin_ns'] for p in allp) / 20) or 20
    ymax = 10 * math.ceil(max(p['max_mpps'] for p in allp) / 10 + 0.05)
    charts = [
        ('max_mpps', 'work_ns', f'Max dropless throughput against synthetic work per packet, {FRAME} B',
         'Max dropless throughput (Mpps)', ymax, 10, xmax, req_x),
        ('max_mpps', 'spin_ns', 'The same against the spin as measured (whole PAUSE + RDTSC turns of 29 ns)',
         'Max dropless throughput (Mpps)', ymax, 10, smax, spin_x),
        ('per_core', 'spin_ns', 'Per core: max dropless throughput / forwarding cores, against the spin as measured',
         'Mpps per forwarding core', 10 * math.ceil(max(p['per_core'] for p in allp) / 10 + 0.05), 5, smax, spin_x),
        ('core_ns_per_pkt', 'spin_ns', 'Core time per packet at the max (cores / forwarded), and the spin alone',
         'ns per packet per core', 20 * math.ceil(max(p['core_ns_per_pkt'] for p in allp) / 20), 20, smax, spin_x),
        ('cpu_avg', 'work_ns', 'CPU busy % of the forwarding cores at the max, average over the cores',
         'CPU busy %', 100, 10, xmax, req_x),
    ]
    # One chart per measure and per queues-per-SQ (SIZE_GROUPS), the sizes side by side in
    # columns: every line in a chart with its own marker.
    for i, (key, x, title, ytitle, ymax_, yunit, xmax_, xtitle) in enumerate(charts):
        col = 0
        for gname, cases in SIZE_GROUPS:
            present = [c for c in cases if c in refs]
            if not present:
                continue
            ch = ScatterChart()
            style_chart(ch, f'{title}: {gname}', ytitle, ymax_, yunit, xmax_, xtitle)
            for case in present:
                ch.series.append(series(ws, key, refs[case], CASES[case]['short'], *STYLE[case], x=x))
            if key == 'core_ns_per_pkt':
                ch.series.append(series(ws, 'spin_ns', refs[present[0]], 'the spin alone', 'x', GREY,
                                        dash='dash', x='spin_ns'))
            g.add_chart(ch, f'{L(1 + 19 * col)}{1 + 33 * i}')
            col += 1


def other_frames():
    """(case, frame, points, runs) for every points-<case>-<n>B.csv, all UDP or ESP as sent; the
    requester had MPRQ there (sweep.py REQ_MPRQ). Runs without it, runs-<case>-<n>B-req-no-mprq.csv,
    come with no points: they only show the generator's limit."""
    out = []
    for name in sorted(os.listdir(ROOT)):
        m = re.fullmatch(r'(points|runs)-(\w+?)-(\d+)B(-req-no-mprq)?\.csv', name)
        if not m or m[2] not in CASES or (m[1] == 'runs' and not m[4]):
            continue
        case, frame = m[2], int(m[3])
        rs = with_whole_run(load(os.path.join(ROOT, f'runs-{case}-{frame}B{m[4] or ""}.csv')))
        for x in rs:
            x['frame'], x['req_mprq'] = frame, 'no' if m[4] else 'yes'
        out.append((case, frame, [] if m[4] else points(case, rs, os.path.join(ROOT, name), frame), rs))
    return out


def build_frames(wb, data, extra):
    """Each other frame size's points beside the 128 B point at the same work."""
    ws = wb.create_sheet('Other frames')
    cell(ws, 1, 1, 'The same search at other frame sizes, beside the 128 B point at the same work', bold=True, size=12)
    cols = [('Case', 'case', None), ('Frame on the wire, B', 'frame', '0')] + TABLE_COLS
    at = next(i for i, c in enumerate(cols) if c[1] == 'max_mpps') + 1
    cols[at:at] = [('Offered there, Mpps (mean of the 3)', 'offered_mpps', '0.00')]
    r = 3
    for c, (h, _, _) in enumerate(cols, 1):
        cell(ws, r, c, h, bold=True, wrap=True, fill=HEAD)
    ws.row_dimensions[r].height = 80
    for case, frame, pts, _ in extra:
        base = {p['work_ns']: p for p in data.get(case, [])}
        for p in pts:
            for q in ([base[p['work_ns']]] if p['work_ns'] in base else []) + [p]:
                r += 1
                q = dict(q, case=case)
                for c, (_, k, f) in enumerate(cols, 1):
                    cell(ws, r, c, q.get(k), fmt=f)
    r += 2
    notes = ['Same DUT command, search and pass rule as at 128 B; only the requester\'s --frame-size differs, and above '
             '128 B the requester also runs with MPRQ (--devargs mprq_en=1,rxqs_min_mprq=1, harness/sweep.py REQ_MPRQ).',
             'GEN in "What failed": the requester could not offer the target. A run passes with at least 98 % of the target '
             'offered, so where the next step fails GEN the max is a target the generator only nearly reached: read the '
             'offered and forwarded rates, and take them as a lower bound of what the DUT carries.',
             'RSS2 at 256 B (2026-11-03): the requester\'s TX stops at 55.0 to 55.3 Mpps with MPRQ (its 8 lcores 98 % busy, '
             'TX rings of 1024 refusing about 0.34 Mpps each) and at 52.7 to 53.0 Mpps without it (Runs sheet, req_mprq '
             'no). The DUT forwarded everything offered, nothing lost or discarded over the whole run, its 2 cores 90 % '
             'busy at 79 TSC cycles per packet, as at 128 B (78).']
    for n in notes:
        cell(ws, r, 1, n)
        r += 1
    for c in range(1, len(cols) + 1):
        ws.column_dimensions[L(c)].width = 13
    ws.column_dimensions[L(3 + COL['cpu_per_core'])].width = 26
    ws.freeze_panes = 'C4'


def build_runs(wb, rows):
    ws = wb.create_sheet('Runs')
    cols = ['frame', 'req_mprq'] + [k for k in rows[0] if k not in ('frame', 'req_mprq')]
    for c, h in enumerate(cols, 1):
        cell(ws, 1, c, h, bold=True, wrap=True, fill=HEAD)
    for r, row in enumerate(rows, 2):
        for c, h in enumerate(cols, 1):
            v = row.get(h, {'frame': FRAME, 'req_mprq': 'no'}.get(h))
            cell(ws, r, c, num(v) if isinstance(v, str) else v)
    ws.row_dimensions[1].height = 42
    for c in range(1, len(cols) + 1):
        ws.column_dimensions[L(c)].width = 13
    ws.column_dimensions['A'].width = 19
    ws.freeze_panes = 'A2'


def build_summary(wb, data):
    ws = wb.active
    ws.title = 'Summary'
    cell(ws, 1, 1, f'mu_sq with 2 groups of 2, 4 and 8 lanes (MUSQ2x2, MUSQ2x4, MUSQ2x8), the software-shared SQ in '
                   f'the PMD (SWSQ2x2 claims, SWSQ2x2S stride) and RSS2 at {FRAME} B: max dropless throughput against '
                   'synthetic work per packet (2026-11-02 to 04)', bold=True, size=13)
    r = 2
    for case in CASE_ORDER:
        cell(ws, r, 1, CASES[case]['label'])
        r += 1
        missing = [w for w in WORK if w not in {p['work_ns'] for p in data.get(case, [])}]
        if missing:
            cell(ws, r, 1, f"{CASES[case]['short']}: not measured yet: {', '.join(map(str, missing))} ns.", bold=True)
            r += 1
    r += 1
    by = {case: {p['work_ns']: p for p in pts} for case, pts in data.items()}
    cols = [('Work per packet, ns (--work fixed:<ns>)', None, 'work_ns', '0'), ('Spin as measured, ns', None, 'spin_ns', '0.0')]
    for key, head, fmt in (('max_mpps', 'Max dropless, Mpps', '0.00'), ('per_core', 'Per core, Mpps', '0.00'),
                           ('cpu_avg', 'CPU busy %', '0.0'), ('other_ns_per_pkt', 'Core ns/pkt apart from the spin', '0.0'),
                           ('first_fail_limit', 'What failed one step up', None)):
        for case in CASE_ORDER:
            if case in by:
                cols.append((f"{head}, {case.upper()}", case, key, fmt))
        if key == 'max_mpps' and 'rss2' in by:
            cols += [(f'{m.upper()} / RSS2, max', ('ratio', m), 'ratio', '0.00') for m in MUSQ if m in by]
        if key == 'max_mpps':
            # the software-shared SQ against mu_sq of the same size
            cols += [(f"{c.upper()} / {b.upper()}, max", ('ratio', c, b), 'ratio', '0.00')
                     for _, cs in SIZE_GROUPS for b in cs[:1] for c in cs[1:] if c != 'rss2' and c in by and b in by]
    for c, (h, _, _, _) in enumerate(cols, 1):
        cell(ws, r, c, h, bold=True, wrap=True, fill=HEAD)
    ws.row_dimensions[r].height = 54
    r += 1
    spin = spin_ns()
    for w in sorted({w for pts in by.values() for w in pts}):
        for c, (_, case, key, fmt) in enumerate(cols, 1):
            if case is None:
                v = w if key == 'work_ns' else spin[w]
            elif isinstance(case, tuple):
                a, b = by.get(case[1], {}).get(w), by.get(case[2] if len(case) > 2 else 'rss2', {}).get(w)
                v = a['max_mpps'] / b['max_mpps'] if a and b else None
            else:
                v = by.get(case, {}).get(w, {}).get(key)
            cell(ws, r, c, v, fmt=fmt)
        r += 1
    r += 1
    notes = ['Max dropless throughput: the highest offered rate at which 3 of 3 runs pass, found per work point by a ladder, '
             'a bisection to the resolution (0.5 Mpps from 40 Mpps, 0.25 from 20, 0.1 below) and 3 confirming runs.',
             'Pass: nothing refused and nothing lost at RX over the whole run, start of traffic included; offered at least '
             '98 % of the target; mu_sq also no ESP SN reorder at the requester (under mu_sq any drop also breaks the order, '
             'so MUSQ2x2\'s first 197 runs, judged by the order check and the 0.01 % rule, meet the same rule: no passing run '
             'had a drop). What failed: TX = more than 0.01 % refused (send queue full), RX = more than 0.01 % lost at RX (cores '
             'behind), DROP = drops below that or only at the start of traffic, ORDER = responses out of order, GEN = '
             'generator short of the target.',
             'Cores: MUSQ2x2, MUSQ2x4 and MUSQ2x8 forward on 4, 8 and 16 cores (2 mu_sq groups of 2, 4 and 8 lanes, one '
             'core per lane, 2 shared SQs of 4096 descriptors per lane: --txd 8192, 16384, 32768), RSS2 on 2 (one RX queue '
             'and one SQ each): all have 2 send queues; per core is the max divided by the forwarding cores. MUSQ2x8 uses '
             'every CPU of the NIC\'s NUMA node (0, 2 .. 30), its main lcore 31 on the other node.',
             'Work: --work fixed:<ns>, a TSC busy spin per packet on the forwarding core, before the header swap. The spin '
             '(src/work.hpp) loops "while (rdtsc - start < cycles) pause", one turn being about 70 TSC cycles (PAUSE 38, '
             'RDTSC 27): 29 ns. So it lasts the request rounded up to whole turns, measured with the same loop on an idle core '
             '(harness/spin_cost.c, spin-cost.csv): 10 ns spins 22.5, 20 to 40 spin 51, 50 and 60 spin 80, 70 to 90 spin 109, '
             '100 to 120 spin 139, 130 to 150 spin 168, 160 to 180 spin 197, 190 and 200 spin 226.',
             'Core time per packet = cores x 1000 / forwarded Mpps: what each packet costs one core at the max if the cores '
             'are the limit; where the send queues failed first (TX) it is only an upper bound.',
             'CPU busy %: the share of a core\'s cycles in loop passes that handled at least one packet, the rest being empty '
             'polls. Busy cycles per packet (Table sheet) are TSC cycles, 2.4 GHz.',
             'Rates: the DUT\'s 1 s windows at full rate, first and last dropped. Every run, with the port counters of both '
             'hosts and the requester\'s checks, on the Runs sheet.',
             f'Frames: {FRAME} B requested. mu_sq: ESP encapsulated by the requester\'s NIC to {FRAME - 2} B on the wire, 2 '
             'flows (1.1.1.1 and 1.1.1.2 to 2.2.2.2), one per mu_sq group, one SA per flow. RSS2: UDP, source ports 1025 to '
             '2048, spread by RSS.',
             '7 s runs, a fresh DUT per run. MUSQ2x2 0 to 140 ns on 2026-11-02, 150 to 200 on 2026-11-03 after a NIC firmware '
             'reset (finding 27), RSS2 on 2026-11-03, MUSQ2x4 and MUSQ2x8 from 2026-11-04. Harness: '
             'docs/results/musq2x2-work-2026-11-02/harness/sweep.py --case <case>.']
    for n in notes:
        cell(ws, r, 1, n)
        r += 1
    r += 1
    cell(ws, r, 1, 'Commands, danger51 DUT and danger50 requester', bold=True)
    r += 1
    for case in CASE_ORDER:
        c = CASES[case]
        cell(ws, r, 1, f"{case} DUT: " + c['dut'].format(csv='<csv>', work='<ns>', main=c['main']))
        cell(ws, r + 1, 1, f"{case} requester: " + c['req'].format(rps='<target / 8>', frame=FRAME))
        r += 2
    ws.column_dimensions['A'].width = 14
    for c in range(2, len(cols) + 1):
        ws.column_dimensions[L(c)].width = 12


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--out', default=OUT)
    a = ap.parse_args()
    runs, data = [], {}
    for case in CASE_ORDER:
        rs = with_whole_run(load(runs_csv(case)))
        pts = points(case, rs)
        runs += rs
        if pts:
            data[case] = pts
    wb = Workbook()
    build_summary(wb, data)
    ws, refs = build_table(wb, data)
    build_graph(wb, ws, refs, data)
    extra = other_frames()
    if any(pts for _, _, pts, _ in extra):
        build_frames(wb, data, [e for e in extra if e[2]])
    build_runs(wb, runs + [x for *_, rs in extra for x in rs])
    wb.save(a.out)
    print(f'wrote {a.out}')


if __name__ == '__main__':
    main()
