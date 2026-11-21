#!/usr/bin/env python3
"""Workbook from runs.csv: docs/results/rss2-vs-musq2x2-128B-2026-11-01.xlsx.
Measured numbers are plain values (no LibreOffice on the hosts to recalculate
formulas); the charts are native Excel charts on the Table sheet's cells, every
line with its own marker symbol."""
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

from sweep import CASES, FRAME, RUNS

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(os.path.dirname(HERE)), 'rss2-vs-musq2x2-128B-2026-11-01.xlsx')
RI_CSV = os.path.join(os.path.dirname(HERE), 'ring-interaction.csv')
DB_BATCH = (16, 512)  # the ri_2x2_db<n> cases; ri_2x2 itself runs 128
DB_STYLE = {16: ('diamond', '7A5BD6'), 512: ('x', 'C98500')}  # chart 1 already uses circle, square, triangle
# case -> marker, colour
STYLE = {'rss2': ('circle', '2A78D6'), 'rss2_w32': ('triangle', '199E70'), 'musq2x2': ('square', 'D95926'),
         'musq2x2_t8k': ('diamond', 'C98500')}
REF_MARKER = 'plus'
LCORES = (20, 22, 24, 26)  # the per-core columns; other lcores show in the column of all cores
# case -> marker, colour for the chart of what limits two rings
LE_STYLE = {'le_musq1x2': ('triangle', '199E70'), 'le_musq2x2': ('square', 'D95926'),
            'le_musq4x2': ('diamond', 'C98500'), 'le_plain4': ('circle', '2A78D6'),
            'le_musq2x2_t16k': ('star', '7A5BD6'), 'le_musq2x4': ('x', '9C3D14')}
# (case, lcore) -> marker, colour for the per-core CPU chart
CORE_STYLE = {('rss2', 20): ('circle', '2A78D6'), ('rss2', 22): ('triangle', '7FB2EA'),
              ('rss2_w32', 20): ('dash', '199E70'), ('rss2_w32', 22): ('plus', '6CC5A5'),
              ('musq2x2_t8k', 20): ('square', 'D95926'), ('musq2x2_t8k', 22): ('diamond', 'E8935F'),
              ('musq2x2_t8k', 24): ('x', '9C3D14'), ('musq2x2_t8k', 26): ('star', 'C98500')}
F = 'Arial'
HEAD = PatternFill('solid', fgColor='E8E8E4')
GRID = 'E1E0D9'
AXIS = '898781'
TABLE_COLS = [('Offered target Mpps', 'target', '0.0'), ('Runs', 'n', '0'), ('Offered at the port Mpps', 'offered', '0.00'),
              ('Delivered to the RX queues Mpps', 'delivered', '0.00'), ('Forwarded Mpps', 'fwd', '0.00'),
              ('Forwarded min', 'fmin', '0.00'), ('Forwarded max', 'fmax', '0.00'),
              ('On the wire (NIC counter) Mpps', 'wire', '0.00'), ('TX refused %', 'refused', '0.000'),
              ('RX lost %', 'lost', '0.000'), ('CPU busy % (average over cores)', 'cpu', '0.0'),
              ('CPU busy %, busiest core', 'cpumax', '0.0'),
              *((f'CPU busy %, lcore {lc}', f'cpu{lc}', '0.0') for lc in LCORES), ('Busy cycles/pkt', 'cyc', '0'), ('Avg RX burst', 'burst', '0.0'),
              ('TX refused, whole run incl. start-up (sum)', 'refused_run', '#,##0'), ('ESP SN reorders (sum)', 'reorders', '#,##0'), ('ESP SN gap pkts (sum)', 'gaps', '#,##0'),
              ('Requester RX missed (mean)', 'req_missed', '#,##0'), ('RX Mpps per core (last run)', 'per_core', None), ('TX Mpps per core (last run)', 'tx_core', None), ('CPU busy % per core, all, lcore order', 'cpu_cores', None),
              ('Runs passing', 'npass', '0'), ('What failed', 'limit', None)]
COL_OFFERED, COL_FWD, COL_CPU = 3, 5, 11


def load(path):
    with open(path) as f:
        return list(csv.DictReader(f))


def agg(rows):
    by = defaultdict(lambda: defaultdict(list))
    for r in rows:
        by[r['case']][float(r['target_mpps'])].append(r)
    out = {}
    for case, pts in by.items():
        lst = []
        for t in sorted(pts):
            rs = pts[t]
            m = lambda k: sum(float(r[k]) for r in rs) / len(rs)  # noqa: E731
            opt = lambda k: sum(int(r[k]) for r in rs) if rs[0][k] != '' else '-'  # noqa: E731
            lim = sorted({x for r in rs for x in r['limit'].split('+') if x})
            # per core, mean over the runs at this rate
            core_cpu = [sum(c) / len(c) for c in zip(*([float(x) for x in r['cpu_per_core'].split('/')] for r in rs))]
            by_lcore = dict(zip(sorted(map(int, re.search(r'--lcores (\S+)', CASES[case]['dut'])[1].split(','))), core_cpu))
            lst.append(dict(target=t, n=len(rs), offered=m('offered_mpps'), delivered=m('delivered_mpps'), fwd=m('forwarded_mpps'),
                            fmin=min(float(r['forwarded_mpps']) for r in rs), fmax=max(float(r['forwarded_mpps']) for r in rs),
                            wire=m('tx_phy_mpps'), refused=m('tx_refused_pct'), lost=m('rx_lost_pct'), cpu=m('cpu_avg'),
                            cpumax=max(float(r['cpu_max']) for r in rs),
                            **{f'cpu{lc}': by_lcore.get(lc) for lc in LCORES},
                            cpu_cores=' / '.join(f'{c:.1f}' for c in core_cpu), cyc=m('cyc_per_pkt'), burst=m('avg_rx_burst'),
                            refused_run=sum(int(r['refused_whole_run']) for r in rs), reorders=opt('sn_reorders'), gaps=opt('sn_gap_pkts'), req_missed=m('req_rx_missed'),
                            per_core=rs[-1]['rx_per_core_mpps'], tx_core=rs[-1]['tx_per_core_mpps'], passed=all(r['pass'] == 'True' for r in rs),
                            npass=sum(r['pass'] == 'True' for r in rs), limit='+'.join(lim) or '-'))
        out[case] = lst
    return out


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


def build_table(wb, data, top):
    ws = wb.create_sheet('Table')
    cell(ws, 1, 1, 'One row per offered rate: means over the runs at that rate', bold=True, size=12)
    r = 3
    refs = {}
    for case in (c for c in CASES if c in data):
        cell(ws, r, 1, CASES[case]['label'], bold=True)
        r += 1
        for c, (h, _, _) in enumerate(TABLE_COLS, 1):
            cell(ws, r, c, h, bold=True, wrap=True, fill=HEAD)
        ws.row_dimensions[r].height = 54
        r += 1
        first = r
        for p in data[case]:
            for c, (_, k, f) in enumerate(TABLE_COLS, 1):
                cell(ws, r, c, p[k], fmt=f)
            r += 1
        refs[case] = (first, r - 1)
        r += 1
    cell(ws, r, 1, 'Reference: forwarded = offered', bold=True)
    r += 1
    cell(ws, r, COL_OFFERED, 'Offered Mpps', bold=True, wrap=True, fill=HEAD)
    cell(ws, r, COL_FWD, 'Forwarded Mpps', bold=True, wrap=True, fill=HEAD)
    r += 1
    first = r
    for v in (0, top):
        cell(ws, r, COL_OFFERED, v, fmt='0')
        cell(ws, r, COL_FWD, v, fmt='0')
        r += 1
    refs['_ref'] = (first, r - 1)
    for c in range(1, len(TABLE_COLS) + 1):
        ws.column_dimensions[L(c)].width = 13
    keys = [k for _, k, _ in TABLE_COLS]
    ws.column_dimensions[L(keys.index('per_core') + 1)].width = 26
    ws.column_dimensions[L(keys.index('tx_core') + 1)].width = 26
    ws.column_dimensions[L(keys.index('cpu_cores') + 1)].width = 34
    ws.freeze_panes = 'A3'
    return ws, refs


def style_chart(ch, title, ytitle, xmax, ymax, yunit):
    ch.title = title
    ch.style = 2
    ch.scatterStyle = 'lineMarker'
    ch.width, ch.height = 30, 16
    ch.legend.position = 'b'
    ch.x_axis.title = f'Offered at the port (Mpps), {FRAME} B frames'
    ch.y_axis.title = ytitle
    for ax, hi, unit in ((ch.x_axis, xmax, 10), (ch.y_axis, ymax, yunit)):
        ax.scaling.min, ax.scaling.max = 0, hi
        ax.majorUnit = unit
        ax.delete = False
        ax.number_format = '0'
        ax.tickLblPos = 'low'
        ax.majorGridlines = ChartLines(spPr=GraphicalProperties(ln=LineProperties(solidFill=GRID, w=9525)))
        ax.graphicalProperties = GraphicalProperties(ln=LineProperties(solidFill=AXIS, w=9525))


def series(ws, col_y, first, last, label, marker, color, col_x=COL_OFFERED):
    s = Series(Reference(ws, min_col=col_y, min_row=first, max_row=last),
               Reference(ws, min_col=col_x, min_row=first, max_row=last), title=label)
    s.smooth = False
    s.graphicalProperties = GraphicalProperties(ln=LineProperties(solidFill=color, w=22000))
    s.marker = Marker(symbol=marker, size=9)
    s.marker.graphicalProperties = GraphicalProperties(solidFill=color, ln=LineProperties(solidFill=color))
    return s


def build_graph(wb, ws, refs, data, top):
    g = wb.create_sheet('Graph', 1)
    cases = [c for c in CASES if c in data and c in STYLE]  # the controls stay out of the charts
    c1 = ScatterChart()
    style_chart(c1, 'Forwarded against offered rate: RSS2 and MUSQ2x2', 'Forwarded (Mpps)', top, top, 10)
    ref = series(ws, COL_FWD, *refs['_ref'], 'forwarded = offered (nothing lost)', REF_MARKER, 'B5B4AD')
    ref.graphicalProperties = GraphicalProperties(ln=LineProperties(solidFill='B5B4AD', w=12700, prstDash='dash'))
    c1.series.append(ref)
    for case in cases:
        c1.series.append(series(ws, COL_FWD, *refs[case], CASES[case]['label'], *STYLE[case]))
    g.add_chart(c1, 'A1')
    c2 = ScatterChart()
    style_chart(c2, 'CPU busy % of the forwarding cores at each offered rate', 'CPU busy %, average over the cores', top, 100, 10)
    for case in cases:
        c2.series.append(series(ws, COL_CPU, *refs[case], CASES[case]['label'], *STYLE[case]))
    g.add_chart(c2, 'A34')
    c3 = ScatterChart()
    style_chart(c3, 'CPU busy % of each core at each offered rate', 'CPU busy %', top, 100, 10)
    keys = [k for _, k, _ in TABLE_COLS]
    for (case, lcore), (marker, color) in CORE_STYLE.items():
        if case in refs:
            label = f"{CASES[case]['label'].split(':')[0]}, lcore {lcore}"
            c3.series.append(series(ws, keys.index(f'cpu{lcore}') + 1, *refs[case], label, marker, color))
    g.add_chart(c3, 'A67')
    le = [c for c in LE_STYLE if c in refs]
    if le:
        c4 = ScatterChart()
        style_chart(c4, 'Forwarded against offered rate: 1, 2 and 4 rings and plain SQs, one packet per WQE', 'Forwarded (Mpps)', top, top, 10)
        ref = series(ws, COL_FWD, *refs['_ref'], 'forwarded = offered (nothing lost)', REF_MARKER, 'B5B4AD')
        ref.graphicalProperties = GraphicalProperties(ln=LineProperties(solidFill='B5B4AD', w=12700, prstDash='dash'))
        c4.series.append(ref)
        for case in le:
            c4.series.append(series(ws, COL_FWD, *refs[case], CASES[case]['label'], *LE_STYLE[case]))
        g.add_chart(c4, 'A100')


def ring_rows(case='ri_2x2'):
    """ring-interaction.csv (ring_interaction.py, from the lane-epoch logs), one case, mean per offered rate."""
    if not os.path.exists(RI_CSV):
        return []
    by = defaultdict(list)
    for r in load(RI_CSV):
        if r.get('case', 'ri_2x2') == case:
            by[float(r['rate'])].append(r)
    out = []
    for rate in sorted(by):
        rs = by[rate]
        m = lambda k: sum(float(r[k]) for r in rs if r.get(k) not in ('', None)) / max(1, sum(r.get(k) not in ('', None) for r in rs))  # noqa: E731
        out.append(dict(rate=rate, n=len(rs), r1_off=m('ring1_offered'), r1=m('ring1_mpps'), r0=m('ring0_mpps'), total=m('total_mpps'),
                        r0_ref=m('ring0_refused_mpps'), r1_ref=m('ring1_refused_mpps'),
                        r0_min=min(float(r['ring0_mpps']) for r in rs), r0_max=max(float(r['ring0_mpps']) for r in rs),
                        occ=m('ring1_occ_mean'), occ99=m('ring1_occ_p99'), full0=m('ring0_full_pct'), full1=m('ring1_full_pct'),
                        busy0=m('ring0_busy_pct'), busy1=m('ring1_busy_pct'),
                        slope=m('slope_1ms') if any(r.get('slope_1ms') for r in rs) else None,
                        corr=m('r_1ms') if any(r.get('r_1ms') for r in rs) else None))
    base = next((p['r0'] for p in out if p['r1_off'] == 0), None)
    for p in out:
        p['cost'] = (base - p['r0']) / p['r1'] if base is not None and p['r1'] > 0 else None
    return out


def build_ring_interaction(wb, rows):
    """Two rings x 2 lanes: ring 0 offered more than it can forward, ring 1 carries more and more."""
    pts = ring_rows()
    picks = (('le_2r_1flow', 48), ('le_2r_71', 56), ('le_2r_62', 64), ('le_2r_53', 80), ('le_musq2x2', 78))
    old = [r for c, t in picks for r in rows if r['case'] == c and float(r['target_mpps']) == t and r['rep'] == '1']
    if not pts and not old:
        return
    ws = wb.create_sheet('Ring interaction', 2)
    cell(ws, 1, 1, "Two rings x 2 lanes, --txd 8192: what ring 1's traffic costs ring 0", bold=True, size=12)
    cell(ws, 2, 1, f"Case ri_2x2: the requester offers ring 0 (source 1.1.1.1) a fixed {CASES['ri_2x2']['ring0']} Mpps, more than one "
         "ring forwards alone, so ring 0 stays full; ring 1 (source 1.1.1.2) gets the rest of the offered rate. Per-ring rates are the "
         "packets each ring's lanes posted (lane-epoch logs, ring_interaction.py), steady window, mean of the runs.")
    cols = [('Offered, both rings, Mpps', 'rate', '0'), ('Runs', 'n', '0'), ('Ring 1 offered, Mpps', 'r1_off', '0.0'),
            ('Ring 1 forwarded, Mpps', 'r1', '0.00'), ('Ring 0 forwarded, Mpps', 'r0', '0.00'),
            ('Both rings forwarded, Mpps', 'total', '0.00'), ('Ring 0 refused, Mpps', 'r0_ref', '0.00'),
            ('Ring 1 refused, Mpps', 'r1_ref', '0.00'), ('Ring 0 forwarded, min of runs', 'r0_min', '0.00'),
            ('Ring 0 forwarded, max of runs', 'r0_max', '0.00'), ('Ring 0 lost per Mpps of ring 1', 'cost', '0.00'), ('Ring 1 queue, mean packets', 'occ', '0'),
            ('Ring 1 queue, p99 packets', 'occ99', '0'), ('Ring 0 full, % of 100 us epochs', 'full0', '0.0'),
            ('Ring 1 full, % of 100 us epochs', 'full1', '0.0'), ('Ring 0 lanes CPU busy %', 'busy0', '0.0'),
            ('Ring 1 lanes CPU busy %', 'busy1', '0.0'), ('Per-ms slope d(ring 0)/d(ring 1) within a run', 'slope', '0.00'),
            ('Per-ms correlation within a run', 'corr', '0.00')]
    top = 4
    for c, (h, _, _) in enumerate(cols, 1):
        cell(ws, top, c, h, bold=True, wrap=True, fill=HEAD)
    ws.row_dimensions[top].height = 66
    for i, p in enumerate(pts, top + 1):
        for c, (_, k, f) in enumerate(cols, 1):
            cell(ws, i, c, p[k], fmt=f)
    for c in range(1, len(cols) + 1):
        ws.column_dimensions[L(c)].width = 12
    row = top + 2 + len(pts)
    keys = [k for _, k, _ in cols]
    base = next((p['r0'] for p in pts if p['r1_off'] == 0), None)
    if base is not None:
        cell(ws, row, 1, f"Ring 0 alone (ring 1 idle) forwards {base:.2f} Mpps. 'Ring 0 lost per Mpps of ring 1' = "
             "(that - ring 0 forwarded) / ring 1 forwarded: the cost falls as ring 1 carries more, so no straight line fits.", bold=True)
        row += 2
    dbs = [(db, ring_rows(f'ri_2x2_db{db}')) for db in DB_BATCH]
    dbs = [(db, p) for db, p in dbs if p]
    db_first = {}
    if dbs:
        cell(ws, row, 1, 'Doorbell batch: the same test with --db-wqes 16 and 512 (128 above), mean of the runs', bold=True)
        rates = sorted({p['rate'] for _, ps in dbs for p in ps})
        sets = sorted([(128, pts)] + dbs)
        hdr = ['Offered, both rings, Mpps'] + [f'--db-wqes {db}: {h}' for db, _ in sets
                                                for h in ('ring 1 forwarded, Mpps', 'ring 0 forwarded, Mpps', 'ring 0 lost per Mpps of ring 1')]
        for c, h in enumerate(hdr, 1):
            cell(ws, row + 1, c, h, bold=True, wrap=True, fill=HEAD)
        ws.row_dimensions[row + 1].height = 66
        for i, rate in enumerate(rates, row + 2):
            cell(ws, i, 1, rate, fmt='0')
            for j, (db, ps) in enumerate(sets):
                p = next((q for q in ps if q['rate'] == rate), None)
                for k, (key, f) in enumerate((('r1', '0.00'), ('r0', '0.00'), ('cost', '0.00'))):
                    cell(ws, i, 2 + 3 * j + k, p[key] if p else None, fmt=f)
        for j, (db, _) in enumerate(sets):
            db_first[db] = (row + 2, row + 1 + len(rates), 2 + 3 * j)
        row += 3 + len(rates)
    if old:
        cell(ws, row, 1, 'Earlier runs, the two rings fed by uneven flow counts (one run per point)', bold=True)
        hdr = ['Run', 'Offered, both rings, Mpps', 'Ring 1 forwarded, Mpps', 'Ring 0 offered, Mpps', 'Ring 0 forwarded, Mpps',
               'Ring 1 offered, Mpps', 'Forwarded, both rings, Mpps', 'TX refused %', 'CPU busy % per core']
        for c, h in enumerate(hdr, 1):
            cell(ws, row + 1, c, h, bold=True, wrap=True, fill=HEAD)
        ws.row_dimensions[row + 1].height = 54
        old_first = row + 2
        for i, r in enumerate(old, old_first):
            tx = [float(x) for x in r['tx_per_core_mpps'].split('/')]
            rx = [float(x) for x in r['rx_per_core_mpps'].split('/')]
            vals = [(r['tag'], None), (float(r['offered_mpps']), '0.00'), (tx[2] + tx[3], '0.00'), (rx[0] + rx[1], '0.00'),
                    (tx[0] + tx[1], '0.00'), (rx[2] + rx[3], '0.00'), (float(r['forwarded_mpps']), '0.00'),
                    (float(r['tx_refused_pct']), '0.000'), (r['cpu_per_core'], None)]
            for c, (v, f) in enumerate(vals, 1):
                cell(ws, i, c, v, fmt=f)
        ws.column_dimensions['A'].width = 24
    first, last = top + 1, top + len(pts)
    ch = ScatterChart()
    style_chart(ch, 'Ring 0 kept full: what it forwards as ring 1 carries more', 'Forwarded (Mpps)', 50, 90, 10)
    ch.x_axis.title = 'Ring 1 forwarded (Mpps)'
    if pts:
        x = keys.index('r1') + 1
        ch.series.append(series(ws, keys.index('r0') + 1, first, last, 'Ring 0 forwarded (ri_2x2)', 'circle', '2A78D6', x))
        ch.series.append(series(ws, keys.index('total') + 1, first, last, 'Both rings forwarded (ri_2x2)', 'square', 'D95926', x))
    if old:
        ch.series.append(series(ws, 5, old_first, old_first + len(old) - 1, 'Ring 0 forwarded, earlier uneven-flow runs',
                                'triangle', '199E70', 3))
    for db, (marker, color) in DB_STYLE.items():
        if db in db_first:
            a, b, c = db_first[db]
            ch.series.append(series(ws, c + 1, a, b, f'Ring 0 forwarded, --db-wqes {db}', marker, color, c))
    anchor = L(len(cols) + 2)
    ws.add_chart(ch, f'{anchor}{top}')
    if pts:
        c2 = ScatterChart()
        style_chart(c2, "Ring 1's queue (posted, completion not yet seen) as it carries more", 'Packets in ring 1', 50,
                    500 * math.ceil(max(p['occ99'] for p in pts) / 500), 500)
        c2.x_axis.title = 'Ring 1 forwarded (Mpps)'
        x = keys.index('r1') + 1
        c2.series.append(series(ws, keys.index('occ') + 1, first, last, 'Ring 1 queue, mean', 'diamond', '7A5BD6', x))
        c2.series.append(series(ws, keys.index('occ99') + 1, first, last, 'Ring 1 queue, 99th percentile', 'x', 'C98500', x))
        ws.add_chart(c2, f'{anchor}{top + 34}')


def build_runs(wb, rows):
    ws = wb.create_sheet('Runs')
    cols = [c for c in rows[0].keys() if c != 'tag']
    for c, h in enumerate(cols, 1):
        cell(ws, 1, c, h, bold=True, wrap=True, fill=HEAD)
    for r, row in enumerate(rows, 2):
        for c, h in enumerate(cols, 1):
            v = row[h]
            try:
                v = float(v) if '.' in v else int(v)
            except ValueError:
                pass
            cell(ws, r, c, v)
    ws.row_dimensions[1].height = 42
    for c in range(1, len(cols) + 1):
        ws.column_dimensions[L(c)].width = 13
    ws.column_dimensions['A'].width = 19
    ws.freeze_panes = 'A2'


def limits(pts):
    ok = 0.0
    for p in pts:   # highest rate whose runs all passed, with every lower rate passing too
        if not p['passed']:
            break
        ok = p['target']
    best = max(pts, key=lambda p: p['fwd'])
    first_fail = next((p for p in pts if not p['passed']), None)
    return ok, best, first_fail


def build_summary(wb, data):
    ws = wb.active
    ws.title = 'Summary'
    cell(ws, 1, 1, f'RSS2 against MUSQ2x2 at {FRAME} B: forwarded rate against offered rate', bold=True, size=13)
    cols = ['Layout', 'Cores', 'Hardware SQs', 'Traffic', 'Nothing lost up to, Mpps offered', 'Most forwarded, Mpps',
            'At offered, Mpps', 'Most forwarded per core, Mpps', 'CPU busy % there', 'First rate that failed, Mpps', 'What failed there',
            'CPU busy % per core there (lcores 20, 22, ..)']
    for c, h in enumerate(cols, 1):
        cell(ws, 3, c, h, bold=True, wrap=True, fill=HEAD)
    ws.row_dimensions[3].height = 54
    r = 4
    found = {}
    for case in (c for c in CASES if c in data):
        ok, best, fail = limits(data[case])
        found[case] = (ok, best['fwd'])
        vals = [(CASES[case]['label'], None), (CASES[case]['workers'], '0'), (CASES[case]['sqs'], '0'), (CASES[case]['traffic'], None),
                (ok, '0.0'), (best['fwd'], '0.00'), (best['offered'], '0.00'), (best['fwd'] / CASES[case]['workers'], '0.00'),
                (best['cpu'], '0.0'), (fail['target'] if fail else 'none', '0.0'), (fail['limit'] if fail else '-', None),
                (best['cpu_cores'], None)]
        for c, (v, f) in enumerate(vals, 1):
            cell(ws, r, c, v, fmt=f)
        r += 1
    r += 1
    for mu in ('musq2x2', 'musq2x2_t8k'):
        for case in ('rss2', 'rss2_w32'):
            if mu in found and case in found and all(found[case]):
                cell(ws, r, 1, f'{mu} / {case}', bold=True)
                cell(ws, r, 5, found[mu][0] / found[case][0], fmt='0.00')
                cell(ws, r, 6, found[mu][1] / found[case][1], fmt='0.00')
                r += 1
    r += 1
    notes = ['Pass: TX refused and RX lost each at most 0.01 %, offered at least 98 % of the target; MUSQ2x2 also no ESP SN reorder. '
             'What failed: TX refused, RX lost, GEN generator short of the target, ORDER responses out of order.',
             'CPU busy %: the share of a core\'s cycles in loop passes that handled at least one packet, the rest being empty '
             'polls (a poll-mode core never sleeps). Read for the forwarding lcores on the DUT, over the same windows as the rates.',
             'Rates: the DUT\'s 1 s windows at full rate, first and last dropped. Means over the runs at a rate; per-run rows and '
             'port counters of both hosts on the Runs sheet.',
             'TX refused % and the rates leave out the first and last full-rate windows; "TX refused, whole run" on the Table sheet '
             'includes the start of traffic. Under mu_sq one refusal puts a lane a row out of step for the rest of the run, which '
             'is what the ORDER failures of the --txd 2048 runs at 60 and 65 Mpps are.',
             'Above about 27 Mpps per flow the requester NIC drops part of the responses (ESP SN gap pkts), after the wire: the '
             'order check sees the rest, and the port counters of both hosts still agree.',
             f'Frames: UDP {FRAME} B on the wire; ESP encapsulated by the requester\'s NIC to {FRAME - 2} B on the wire.',
             'The requester matches UDP responses but cannot read the encrypted ESP ones, so RTT is not compared. '
             'Order is checked only on MUSQ2x2 (ESP sequence numbers).']
    for n in notes:
        cell(ws, r, 1, n)
        r += 1
    r += 1
    cell(ws, r, 1, 'Commands (harness/sweep.py), danger51 DUT and danger50 requester', bold=True)
    r += 1
    for case in (c for c in CASES if c in data):
        cell(ws, r, 1, f"{case} DUT: {CASES[case]['dut'].format(csv='<csv>', le='<lane-epoch csv>')}")
        cell(ws, r + 1, 1, f"{case} requester: {CASES[case]['req']}")
        r += 2
    ws.column_dimensions['A'].width = 44
    for c in range(2, len(cols) + 1):
        ws.column_dimensions[L(c)].width = 13
    ws.column_dimensions[L(len(cols))].width = 26


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--runs', default=RUNS)
    ap.add_argument('--out', default=OUT)
    a = ap.parse_args()
    rows = load(a.runs)
    data = agg(rows)
    top = 10 * math.ceil(max(p['offered'] for pts in data.values() for p in pts) / 10)
    wb = Workbook()
    build_summary(wb, data)
    ws, refs = build_table(wb, data, top)
    build_graph(wb, ws, refs, data, top)
    build_ring_interaction(wb, rows)
    build_runs(wb, rows)
    wb.save(a.out)
    print(f'wrote {a.out}')


if __name__ == '__main__':
    main()
