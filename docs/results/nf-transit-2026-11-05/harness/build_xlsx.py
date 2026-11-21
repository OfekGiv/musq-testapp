#!/usr/bin/env python3
"""Workbook docs/results/nf-transit-128B-2026-11-05.xlsx from points-<case>.csv and runs-<case>.csv.
Measured numbers only, as plain values (no LibreOffice on the hosts to recalculate formulas);
native Excel charts on the Table sheet's cells: per worker-core count one clustered bar chart
(NF x design) and one scatter of the max against the NF's measured cost per packet, every line
with its own marker symbol (one per case throughout)."""
import csv
import os

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference, ScatterChart, Series
from openpyxl.chart.marker import Marker
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter as L

from sweep import CASE_ORDER, CASES, CORE_GROUPS, NFS, ROOT, COLS

OUT = os.path.join(os.path.dirname(ROOT), 'nf-transit-128B-2026-11-05.xlsx')
F = 'Arial'
HEAD = PatternFill('solid', fgColor='E8E8E4')
STYLE = {'musq2x2': ('circle', '2A78D6'), 'musq2x4': ('circle', '2A78D6'),
         'swsq2x2s': ('triangle', '1BAF7A'), 'swsq2x4s': ('triangle', '1BAF7A'),
         'rss4': ('square', 'EB6834'), 'rss8': ('square', 'EB6834'),
         'dist4': ('diamond', '6250D6'), 'dist8': ('diamond', '6250D6'),
         'rss2o': ('x', '898781')}
NF_LABEL = {'none': 'none (swap only)', 'nat': 'NAT', 'lb': 'LB (Maglev)', 'l3fwd': 'L3 fwd', 'stats': 'stats',
            'billing': 'billing'}
TABLE = [('Case', 'case', None), ('NF', 'nf', None), ('Max dropless throughput, Mpps (3 of 3 runs pass)', 'max_mpps', '0.00'),
         ('Forwarded there, Mpps (mean of 3)', 'forwarded_mpps', '0.00'), ('CPU busy %, average', 'cpu_avg', '0.0'),
         ('CPU busy %, busiest core', 'cpu_max', '0.0'), ('CPU busy % per core', 'cpu_per_core', None),
         ('Busy cycles per packet', 'cyc_per_pkt', '0'), ('NF time per packet, ns (one TSC pair per burst)', 'nf_ns_per_pkt', '0.0'),
         ('Core time per packet, ns (worker cores / forwarded)', 'core_ns_per_pkt', '0.0'),
         ('Busiest core\'s share of the packets', 'rx_share_max', '0.000'), ('ESP SN reorders, % of responses', 'sn_reorder_pct', '0.000'),
         ('Next rate tried, Mpps (failed)', 'first_fail_mpps', '0.00'), ('What failed there', 'first_fail_limit', None),
         ('Runs in the search', 'runs', '0')]


def load(path):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


def num(v):
    try:
        x = float(v)
        return int(x) if x.is_integer() and 'e' not in str(v) and '.' not in str(v) else x
    except (TypeError, ValueError):
        return v


def cell(ws, r, c, v, bold=False, fmt=None, wrap=False, fill=None):
    x = ws.cell(row=r, column=c, value=v)
    x.font = Font(name=F, size=10, bold=bold)
    if fmt:
        x.number_format = fmt
    if wrap:
        x.alignment = Alignment(wrap_text=True, vertical='top')
    if fill:
        x.fill = fill
    return x


def main():
    pts = {c: {r['nf']: r for r in load(os.path.join(ROOT, f'points-{c}.csv'))} for c in CASE_ORDER}
    wb = Workbook()
    summ = wb.active
    summ.title = 'Summary'
    cell(summ, 1, 1, 'Real network functions at 128 B: max dropless throughput, Mpps (offered, 3 of 3 runs lose nothing; '
                     'order kept where the case keeps it)', bold=True)
    cell(summ, 2, 1, 'Traffic: NIC-encrypted ESP, 2 SAs (one per mu_sq group), outer destination per packet from 1,048,576 '
                     'addresses, Zipf s = 0.99. Worker cores counted (the distributor master excluded).', wrap=False)
    r = 4
    for title, cases in CORE_GROUPS:
        cell(summ, r, 1, title, bold=True)
        r += 1
        cell(summ, r, 1, 'NF', bold=True, fill=HEAD)
        for j, c in enumerate(cases):
            cell(summ, r, 2 + j, CASES[c]['short'], bold=True, fill=HEAD, wrap=True)
        mu = cases[0]
        for j, c in enumerate(cases[1:]):
            cell(summ, r, 2 + len(cases) + j, f"{CASES[c]['short'].split(' (')[0]} / {CASES[mu]['short'].split(' (')[0]}",
                 bold=True, fill=HEAD, wrap=True)
        summ.row_dimensions[r].height = 42
        r += 1
        for nf in NFS:
            cell(summ, r, 1, NF_LABEL[nf])
            for j, c in enumerate(cases):
                p = pts[c].get(nf)
                cell(summ, r, 2 + j, float(p['max_mpps']) if p else None, fmt='0.00')
            for j, c in enumerate(cases[1:]):
                p, q = pts[c].get(nf), pts[mu].get(nf)
                cell(summ, r, 2 + len(cases) + j, float(p['max_mpps']) / float(q['max_mpps']) if p and q else None, fmt='0.00')
            r += 1
        r += 1
    summ.column_dimensions['A'].width = 18
    for j in range(2, 12):
        summ.column_dimensions[L(j)].width = 16

    # Table: one block per case, rows = NFs; the charts read it.
    tab = wb.create_sheet('Table')
    for j, (h, _, _) in enumerate(TABLE):
        cell(tab, 1, 1 + j, h, bold=True, fill=HEAD, wrap=True)
        tab.column_dimensions[L(1 + j)].width = 14
    tab.row_dimensions[1].height = 70
    where = {}
    r = 2
    for c in CASE_ORDER:
        where[c] = (r, r + len(NFS) - 1)
        for nf in NFS:
            p = pts[c].get(nf, {})
            for j, (_, k, fmt) in enumerate(TABLE):
                v = c if k == 'case' else NF_LABEL[nf] if k == 'nf' else num(p.get(k)) if p else None
                cell(tab, r, 1 + j, v, fmt=fmt)
            r += 1
    col = {k: 1 + j for j, (_, k, _) in enumerate(TABLE)}

    g = wb.create_sheet('Charts')
    for i, (title, cases) in enumerate(CORE_GROUPS):
        bar = BarChart()
        bar.type = 'col'
        bar.grouping = 'clustered'
        bar.title = f'{title}: max dropless throughput per NF'
        bar.y_axis.title = 'Mpps'
        bar.y_axis.majorGridlines = None
        for c in cases:
            r0, r1 = where[c]
            s = Series(Reference(tab, min_col=col['max_mpps'], min_row=r0, max_row=r1), title=CASES[c]['short'])
            s.graphicalProperties.solidFill = STYLE[c][1]
            bar.series.append(s)
        bar.set_categories(Reference(tab, min_col=col['nf'], min_row=where[cases[0]][0], max_row=where[cases[0]][1]))
        bar.width, bar.height = 26, 12
        g.add_chart(bar, f'A{1 + 26 * i}')
        sc = ScatterChart()
        sc.title = f'{title}: max against the NF\'s measured cost'
        sc.style = 13
        sc.x_axis.title = 'NF time per packet, ns'
        sc.y_axis.title = 'Mpps'
        for c in cases:
            r0, r1 = where[c]
            s = Series(Reference(tab, min_col=col['max_mpps'], min_row=r0, max_row=r1),
                       Reference(tab, min_col=col['nf_ns_per_pkt'], min_row=r0, max_row=r1), title=CASES[c]['short'])
            s.marker = Marker(symbol=STYLE[c][0], size=8)
            s.marker.graphicalProperties.solidFill = STYLE[c][1]
            s.marker.graphicalProperties.line.solidFill = STYLE[c][1]
            s.graphicalProperties.line.noFill = True
            sc.series.append(s)
        sc.width, sc.height = 20, 12
        g.add_chart(sc, f'Q{1 + 26 * i}')

    runs = wb.create_sheet('Runs')
    for j, k in enumerate(COLS):
        cell(runs, 1, 1 + j, k, bold=True, fill=HEAD)
    r = 2
    for c in CASE_ORDER + ['calib']:
        for row in load(os.path.join(ROOT, f'runs-{c}.csv')):
            for j, k in enumerate(COLS):
                cell(runs, r, 1 + j, num(row.get(k)))
            r += 1
    for name in ('ab', 'gen', 'smoke'):
        rows = load(os.path.join(ROOT, f'{name}.csv'))
        if not rows:
            continue
        ws = wb.create_sheet(name)
        for j, k in enumerate(COLS):
            cell(ws, 1, 1 + j, k, bold=True, fill=HEAD)
        for i, row in enumerate(rows):
            for j, k in enumerate(COLS):
                cell(ws, 2 + i, 1 + j, num(row.get(k)))
    wb.save(OUT)
    print('wrote', OUT)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
