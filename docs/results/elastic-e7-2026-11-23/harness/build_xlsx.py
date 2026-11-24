#!/usr/bin/env python3
"""Workbook and plot of experiment E7 (the ESP SN and SPI in the destination MAC address), 2026-11-23:
docs/results/elastic-e7-2026-11-23.xlsx and plot.png. Plain values, a native chart on those cells.
Reads runs-SMOKE.csv, runs-C.csv, runs-M.csv (e7.py), and for reference the lane-strip and move runs of experiment
E6 (../elastic-e6-2026-11-23/runs-C.csv, runs-M.csv, the same evening)."""
import csv
import os
from collections import defaultdict

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart import BarChart, Reference  # noqa: E402
from openpyxl.styles import Alignment, Font, PatternFill  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
XLSX = os.path.join(os.path.dirname(ROOT), 'elastic-e7-2026-11-23.xlsx')
E6 = os.path.join(os.path.dirname(ROOT), 'elastic-e6-2026-11-23')
HEAD = PatternFill('solid', fgColor='E8E8E4')
VNAME = {'hdr': 'no decryption (ESP to the lane as sent)', 'mac': 'NIC decrypts and strips, SN + SPI in the MAC',
         'meta': 'NIC decrypts and strips, SN in the metadata', 'app': 'NIC decrypts, the lane strips (E6)',
         'macv': 'SN + SPI in the MAC, no decryption (compared with the header)',
         'macvk': 'SN + SPI in the MAC, NIC decrypts, ESP stays (compared with the header)',
         'mv_mac': 'the move, NIC decrypts and strips, SN + SPI in the MAC', 'mv_hdr': 'the move, no decryption (E6)'}
VCOL = {'hdr': '8A8A86', 'mac': '2A9D5C', 'meta': 'C8553D', 'app': '2F6FB7'}
ENGINE = {'musq2x2': 'mu_sq 2 x 2', 'swsq2x2s': 'sw-sq 2 x 2 (stride)', 'musq2x4': 'mu_sq 2 x 4',
          'swsq2x4s': 'sw-sq 2 x 4 (stride)'}
C_VARS = ('hdr', 'mac', 'meta', 'app')   # app: experiment E6's runs


def rows_of(name, root=ROOT):
    path = os.path.join(root, name)
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


def num(v, nd=2):
    try:
        return round(float(v), nd)
    except (TypeError, ValueError):
        return v


def mean(xs):
    xs = [float(x) for x in xs if x not in ('', None)]
    return sum(xs) / len(xs) if xs else ''


def isum(rows, k):
    return sum(int(float(r[k])) for r in rows if r.get(k) not in ('', None))


def table(ws, r0, title, hdr, data):
    ws.cell(row=r0, column=1, value=title).font = Font(bold=True, size=12)
    for c, h in enumerate(hdr, 1):
        x = ws.cell(row=r0 + 1, column=c, value=h)
        x.font, x.fill, x.alignment = Font(bold=True), HEAD, Alignment(wrap_text=True, vertical='top')
    for i, row in enumerate(data, 2):
        for c, v in enumerate(row, 1):
            ws.cell(row=r0 + i, column=c, value=v)
    return r0 + 1 + len(data)


smoke, runs_c, runs_m = (rows_of(n) for n in ('runs-SMOKE.csv', 'runs-C.csv', 'runs-M.csv'))
e6_c = [x for x in rows_of('runs-C.csv', E6) if x['variant'] == 'app']
e6_m = [x for x in rows_of('runs-M.csv', E6) if x['variant'] == 'mv_hdr']
wb = Workbook()
ws = wb.active
ws.title = 'Summary'
ws.merge_cells('A1:L1')
ws['A1'] = ("Experiment E7, 2026-11-23: the NIC copies the ESP SN and 16 bits of the SPI into the packet's destination "
            'MAC address, then decrypts and strips ESP; the lane reads them there (--sn-source mac). danger51 = DUT, '
            'esp_rr, two NIC-ESP SAs, 162 B on the wire (128 B wrapped), 1 packet per WQE, work 0 ns, every variant '
            'with --elastic and --sn-recovery on. Rows marked E6 are the runs of experiment E6, 25-40 minutes '
            'earlier on the same build. Every number is measured; nothing here is a formula.')
ws['A1'].alignment = Alignment(wrap_text=True, vertical='top')
ws['A1'].font = Font(bold=True)
ws.row_dimensions[1].height = 62
for c, w in enumerate([30, 40, 14, 14, 14, 14, 16, 16, 16, 16, 16, 40], 1):
    ws.column_dimensions[get_column_letter(c)].width = w


def what(r):
    return 'pass' if r['pass'] == 'True' and r['ok'] == 'True' else f"FAIL {r['limit']} {r['why']}".strip()


# 1. the carrier, compared with the ESP header
data = []
for x in smoke:
    if x['variant'] not in ('macv', 'macvk'):
        continue
    data.append([VNAME[x['variant']], int(x['tot_sn_mac_checked']), int(x['tot_sn_mac_ok0']), int(x['tot_sn_mac_ok1']),
                 int(x['tot_sn_mac_ok2']), int(x['tot_sn_mac_ok3']), int(x['tot_sn_mac_spi_ok']), int(x['sn_reorders']),
                 x['first_packet']])
r = table(ws, 3, "1. What arrives in the destination MAC address, compared with the packet's own ESP header (mu_sq 2 x 2, 8 Mpps)",
          ['Form', 'Packets compared', 'SN right as layout 0 (bytes 2-5, big-endian)', 'as layout 1 (bytes 0-3)',
           'as layout 2 (bytes 2-5, swapped)', 'as layout 3 (bytes 0-3, swapped)', 'SPI bits right (bytes 0-1)',
           'ESP SN reorders at the requester', 'First packet of each lane: address, header SPI and SN'], data)

# 2. smoke
data = []
for x in smoke:
    v = x['variant']
    data.append([ENGINE.get(x['case'], x['case']), VNAME.get(v, v) + (', --work header' if x['work'] == 'header' else ''),
                 num(x['forwarded_mpps']), int(x['rx_lost_whole_run']), int(x['refused_whole_run']),
                 f"{int(x['tot_sn_late'])} / {int(x['tot_sn_foreign'])}",
                 num(x['matched_pct'], 3) if x['work'] == 'header' else '',
                 int(x['sn_reorders']) if v in ('hdr', 'macv', 'macvk') else '',
                 x['end_in_step'], int(x['stranded']), what(x)])
r = table(ws, r + 3, '2. Smoke, 8 Mpps (4 per SA)',
          ['Case', 'Variant', 'Forwarded (Mpps)', 'RX lost, whole run', 'TX refused, whole run',
           'Lanes: late / foreign packets', 'Requester matched (% of sent)', 'ESP SN reorders',
           'Both rings in step at the end', 'Stranded', 'Verdict'], data)

# 3. the cost
grp = defaultdict(list)
for x in runs_c + e6_c:
    grp[(x['case'], float(x['target_mpps']), x['variant'])].append(x)
data, chart, full = [], [], {}
for case in ('musq2x2', 'swsq2x2s'):
    for rate in sorted({k[1] for k in grp}):
        base = mean(x['cyc_per_pkt'] for x in grp.get((case, rate, 'hdr'), []))
        line = [f'{ENGINE[case]}, {rate:g} Mpps']
        for v in C_VARS:
            rows = grp.get((case, rate, v), [])
            if not rows:
                line.append(None)
                continue
            cyc = mean(x['cyc_per_pkt'] for x in rows)
            line.append(round(cyc, 1))
            if not all(x['pass'] == 'True' for x in rows):  # the cores were full: the value is what they had, not the need
                full[(len(chart), v)] = mean(x['forwarded_mpps'] for x in rows)
            data.append([ENGINE[case], VNAME[v], rate, f"{sum(x['pass'] == 'True' for x in rows)} of {len(rows)}",
                         '/'.join(sorted({x['limit'] for x in rows if x['limit']})), num(mean(x['forwarded_mpps'] for x in rows)),
                         round(cyc, 1), ' / '.join(f"{float(x['cyc_per_pkt']):.1f}" for x in rows),
                         round(cyc - base, 1) if base != '' else '', num(mean(x['cpu_avg'] for x in rows), 1),
                         isum(rows, 'sn_reorders') if v == 'hdr' else '',
                         f"{isum(rows, 'tot_sn_gap_slots')} / {isum(rows, 'tot_sn_late')} / {isum(rows, 'tot_sn_foreign')}"])
        chart.append(line)
r = table(ws, r + 3, '3. The cost: busy cycles a packet of the lanes (mean of the runs; the difference is to "no '
          'decryption" of this experiment)',
          ['Case', 'Variant', 'Offered (Mpps)', 'Runs passing', 'Fails on', 'Forwarded (Mpps)', 'Busy cycles a packet',
           'The runs', 'Against no decryption', 'CPU busy (%)', 'ESP SN reorders at the requester',
           'Lanes: empty slots / late / foreign'], data)

# 4. the steps
grp_m = defaultdict(list)
for x in runs_m + e6_m:
    grp_m[(x['case'], x['variant'])].append(x)
data = []
for (case, v), rows in grp_m.items():
    lanes = 4
    data.append([ENGINE.get(case, case), VNAME[v], f"{sum(x['ok'] == 'True' for x in rows)} of {len(rows)}",
                 '/'.join(f"{int(float(x['move_lanes'] or 0))} of {lanes}" for x in rows),
                 '/'.join(f"{float(x['move_held_us']):.0f}" for x in rows if x['move_held_us'] != ''),
                 '/'.join(f"{float(x['move_nic_us']):.1f}" for x in rows if x['move_nic_us'] != ''),
                 ' | '.join(x['move_old'] for x in rows),
                 '/'.join(f"{int(float(x['align_lanes'] or 0))} of {lanes}" for x in rows),
                 '/'.join(x['end_in_step'] for x in rows),
                 '/'.join(str(int(x['rx_lost_whole_run'])) for x in rows) + ' ; ' +
                 '/'.join(str(int(x['refused_whole_run'])) for x in rows),
                 '/'.join(f"{float(x['matched_pct']):.3f}" for x in rows) if v == 'mv_mac' else ''])
data.sort()
r = table(ws, r + 3, "4. Stage S2's steps: a flow's bucket moves to a new ring (strict gate) at 5 s, the ring it left is "
          'aligned at 9 s; 20 Mpps, two SAs (one value per run)',
          ['Case', 'Variant', 'Runs OK', 'The move: lanes of the new ring in step', 'New lanes held (us)',
           'NIC update (us)', 'The ring it left', 'Align step: lanes of ring 0 in step', 'Both rings in step at the end',
           'RX lost ; TX refused, whole run', 'Requester matched (% of sent)'], data)

cd = wb.create_sheet('Charts')
cd['A1'] = 'Busy cycles a packet of the lanes'
cd.append(['Case'] + [VNAME[v] for v in C_VARS])
for line in chart:
    cd.append(line)
bar = BarChart()
bar.title, bar.style, bar.height, bar.width = 'Busy cycles a packet of the lanes, by the carrier of the SN', 10, 10, 24
bar.y_axis.title, bar.x_axis.delete, bar.y_axis.delete = 'Cycles a packet', False, False
bar.add_data(Reference(cd, min_col=2, max_col=1 + len(C_VARS), min_row=2, max_row=2 + len(chart)), titles_from_data=True)
bar.set_categories(Reference(cd, min_col=1, min_row=3, max_row=2 + len(chart)))
for s, v in zip(bar.series, C_VARS):
    s.graphicalProperties.solidFill = VCOL[v]
cd.add_chart(bar, 'A9')
cd.column_dimensions['A'].width = 30

sh = wb.create_sheet('Runs')
allr = smoke + runs_c + runs_m
if allr:
    cols = list(allr[0].keys())
    for x in allr:
        cols += [k for k in x if k not in cols]
    sh.append(cols)
    for x in allr:
        sh.append([num(x.get(k, ''), 4) for k in cols])
    for c in sh[1]:
        c.font, c.fill = Font(bold=True), HEAD
wb.save(XLSX)
print('wrote', XLSX)

fig, ax = plt.subplots(figsize=(10.5, 4.8))
n = len(C_VARS)
xs = range(len(chart))
for k, v in enumerate(C_VARS):
    ys = [line[1 + k] or 0 for line in chart]
    bars = ax.bar([x + (k - (n - 1) / 2) * 0.2 for x in xs], ys, 0.2, label=VNAME[v], color='#' + VCOL[v])
    for i, b in enumerate(bars):
        if b.get_height():
            star = '*' if (i, v) in full else ''
            ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 2, f'{b.get_height():.0f}{star}', ha='center',
                    fontsize=8, fontweight='bold' if star else 'normal')
ax.set_xticks(list(xs))
ax.set_xticklabels([line[0] for line in chart])
ax.set_ylabel('Busy cycles a packet (lanes)')
top = max([v or 0 for line in chart for v in line[1:]] + [1])
ax.set_ylim(0, top * 1.32)
ax.set_title('What a lane pays for the NIC decrypting, by the carrier of the SN')
ax.legend(loc='upper center', ncol=2, fontsize=8, frameon=False)
if full:
    ax.text(0.99, 0.80, '* the cores are 100 % busy and packets are lost at RX: forwarded '
            + ' and '.join(f'{m:.1f}' for m in full.values()) + ' of 58.95 Mpps',
            transform=ax.transAxes, ha='right', fontsize=8)
fig.tight_layout()
fig.savefig(os.path.join(ROOT, 'plot.png'), dpi=130)
print('wrote plot.png')
