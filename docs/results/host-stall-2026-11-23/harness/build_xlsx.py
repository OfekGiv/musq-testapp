#!/usr/bin/env python3
"""Workbook of the host-stall investigation: docs/results/host-stall-2026-11-23.xlsx. Plain values, a native chart.
Reads raw/comb-elastic-s2.txt (comb.py's output), raw/p_<cpu>.out (stallprobe), raw/mcp.out."""
import os
import re

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Font, PatternFill

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RAW = os.path.join(ROOT, 'raw')
XLSX = os.path.join(os.path.dirname(ROOT), 'host-stall-2026-11-23.xlsx')
HEAD = PatternFill('solid', fgColor='E8E8E4')


def table(ws, r0, hdr, data, widths=None):
    for c, h in enumerate(hdr, 1):
        x = ws.cell(row=r0, column=c, value=h)
        x.font, x.fill, x.alignment = Font(bold=True), HEAD, Alignment(wrap_text=True, vertical='top')
    for i, row in enumerate(data, 1):
        for c, v in enumerate(row, 1):
            ws.cell(row=r0 + i, column=c, value=v)
    for c, w in enumerate(widths or [], 1):
        ws.column_dimensions[chr(64 + c)].width = w
    return r0 + len(data)


text = open(os.path.join(RAW, 'comb-elastic-s2.txt')).read()
loss, grid = [], []
part = 0
for ln in text.splitlines():
    if ln.startswith('grid points inside'):
        part = 1
        continue
    f = ln.split()
    if part == 0 and len(f) >= 6 and re.match(r'\d\d:\d\d:\d\d', f[0]):
        loss.append([f[0], f[1], int(f[2]), int(f[3]), int(f[4]), float(f[5]), 'yes' if 'on the grid' in ln else 'no'])
    elif part == 1 and len(f) >= 7:
        grid.append([f[0], f[1], 'stride' if 'swsq' in f[1] else 'mu_sq', float(f[3]), int(f[-1])])

gaps = []   # (cpu, time, us)
for cpu in (1, 20, 26, 30, 31):
    for ln in open(os.path.join(RAW, f'p_{cpu}.out')):
        m = re.match(r'cpu (\d+) (\d\d:\d\d:\d\d\.\d+) gap ([\d.]+) us', ln)
        if m:
            gaps.append((int(m.group(1)), m.group(2), float(m.group(3))))
points = ['17:27:38.03', '17:33:05.71']
wb = Workbook()
ws = wb.active
ws.title = 'Summary'
ws.merge_cells('A1:H1')
ws['A1'] = ('A machine-check poll stalls every core of danger51 for 0.2-0.45 ms every 327.68 s (2026-11-23). Top: the '
            'grid points that fell inside a run of the elastic-s2 campaign. Below: a passive probe (a loop on the TSC, '
            'pinned to one core each) across two grid points.')
ws['A1'].alignment = Alignment(wrap_text=True, vertical='top')
ws['A1'].font = Font(bold=True)
ws.row_dimensions[1].height = 48
r = table(ws, 3, ['Grid point', 'Run in traffic then', 'Engine', 'Offered (Mpps)', 'RX missed in that second'], grid,
          [14, 30, 10, 12, 14, 14, 14, 14]) + 3
hdr = ['Core'] + [f'Stall at {p} (us)' for p in points] + ['Other gaps above 100 us in 400 s']
rows = []
for cpu in (1, 20, 26, 30, 31):
    at = [next((g[2] for g in gaps if g[0] == cpu and g[1].startswith(p[:10]) and g[2] > 100), 0) for p in points]
    other = sum(1 for g in gaps if g[0] == cpu and g[2] > 100 and not any(g[1].startswith(p[:10]) for p in points))
    rows.append([f'CPU {cpu}' + (' (isolated, a lane core)' if cpu in (20, 26, 30) else ' (housekeeping)')] + at + [other])
r0 = r
r = table(ws, r, hdr, rows)
bar = BarChart()
bar.title, bar.style, bar.height, bar.width = 'How long each core was stalled at the two grid points', 10, 9, 18
bar.y_axis.title = 'Microseconds'
bar.x_axis.delete = bar.y_axis.delete = False
bar.add_data(Reference(ws, min_col=2, max_col=3, min_row=r0, max_row=r), titles_from_data=True)
bar.set_categories(Reference(ws, min_col=1, min_row=r0 + 1, max_row=r))
ws.add_chart(bar, f'A{r + 3}')

# after the poll was turned off, and danger50 before and after
def longest(path):
    v = [float(m.group(1)) for ln in open(path) if (m := re.match(r'cpu \d+ \S+ gap ([\d.]+) us', ln))]
    return max(v) if v else 0


rows = []
for cpu in (20, 26, 30):
    on_ = max(g[2] for g in gaps if g[0] == cpu)
    rows.append(['danger51', f'CPU {cpu} (lane core)', on_, longest(os.path.join(RAW, 'after-danger51', f'p_{cpu}.out'))])
for cpu in (4, 10, 14):
    rows.append(['danger50', f'CPU {cpu} (requester lcore)', longest(os.path.join(RAW, 'danger50', f'sb_{cpu}.out')),
                 longest(os.path.join(RAW, 'danger50', f'sa_{cpu}.out'))])
r = ws.max_row + 22
ws.cell(row=r, column=1, value='The fix: check_interval 0 on both hosts. Longest gap a core saw across a grid point with '
                               'the poll on, and across two former grid points with it off (640-700 s).').font = Font(bold=True)
r0 = r + 1
r = table(ws, r0, ['Host', 'Core', 'Poll on: longest gap (us)', 'Poll off: longest gap (us)'], rows)
bar = BarChart()
bar.title, bar.style, bar.height, bar.width = 'Longest stall of a core, poll on and off', 10, 9, 18
bar.y_axis.title = 'Microseconds'
bar.x_axis.delete = bar.y_axis.delete = False
bar.add_data(Reference(ws, min_col=3, max_col=4, min_row=r0, max_row=r), titles_from_data=True)
bar.set_categories(Reference(ws, min_col=2, min_row=r0 + 1, max_row=r))
ws.add_chart(bar, f'F{r0}')

w = wb.create_sheet('Loss windows')
table(w, 1, ['Window end', 'Run', 'Second of the run', 'RX missed', 'TX refused', 'From the grid (s)', 'On the grid'], loss,
      [12, 30, 10, 12, 12, 12, 10])
w = wb.create_sheet('Probe')
table(w, 1, ['Core', 'Time', 'Gap (us)'], [list(g) for g in gaps], [8, 18, 10])
w = wb.create_sheet('MCP counter')
prev, rows = None, []
for ln in open(os.path.join(RAW, 'mcp.out')):
    f = ln.split()
    if len(f) == 4 and f[1] != prev:
        rows.append([f[0], int(f[1]), int(f[2]), int(f[3])])
        prev = f[1]
table(w, 1, ['Time', 'MCP, CPU 0', 'CPU 20', 'CPU 30'], rows, [16, 12, 10, 10])
wb.save(XLSX)
print('wrote', XLSX, len(grid), 'grid points,', len(loss), 'loss windows,', len(gaps), 'gaps')
