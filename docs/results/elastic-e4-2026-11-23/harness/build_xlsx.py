#!/usr/bin/env python3
"""Workbook and plots of experiment E4 (ordinary TX queues beside a shared ring), 2026-11-23:
docs/results/elastic-e4-2026-11-23.xlsx, plot.png, plot-detail.png. Plain values, native charts on those cells.
Reads runs-SMOKE.csv, runs-K.csv, runs-D.csv, points-D.csv, runs-G.csv, points-G.csv, runs-P.csv (e4.py)."""
import csv
import os
from collections import defaultdict

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart import BarChart, LineChart, Reference, Series  # noqa: E402
from openpyxl.chart.marker import Marker  # noqa: E402
from openpyxl.styles import Alignment, Font, PatternFill  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
XLSX = os.path.join(os.path.dirname(ROOT), 'elastic-e4-2026-11-23.xlsx')
HEAD = PatternFill('solid', fgColor='E8E8E4')
AQUA, BLUE, ORANGE, GREY = '2AA7A0', '2F6FB7', 'E08A2B', '8A8A86'
NAME = {'p_rss2': '2 ordinary SQs', 'p_rss4': '4 ordinary SQs', 'p_swsq1x2s': 'sw-sq group of 2, alone',
        'p_musq1x2': 'mu_sq group of 2, alone', 'p_swsq1x2s+2': 'sw-sq group of 2 + 2 ordinary SQs',
        'p_musq1x2+2': 'mu_sq group of 2 + 2 ordinary SQs', 'swsq2x2s': 'sw-sq 2 x 2 (esp_rr)',
        'musq2x2': 'mu_sq 2 x 2 (esp_rr)'}


def rows_of(name):
    path = os.path.join(ROOT, name)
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


def pmd_of(r):
    return 'old (o3)' if 'pmd=o3' in r.get('knob', '') else 'new (o3el)'


def table(ws, r0, title, hdr, data):
    ws.cell(row=r0, column=1, value=title).font = Font(bold=True, size=12)
    for c, h in enumerate(hdr, 1):
        x = ws.cell(row=r0 + 1, column=c, value=h)
        x.font, x.fill, x.alignment = Font(bold=True), HEAD, Alignment(wrap_text=True, vertical='top')
    for i, row in enumerate(data, 2):
        for c, v in enumerate(row, 1):
            ws.cell(row=r0 + i, column=c, value=v)
    return r0 + 1, r0 + 1 + len(data)   # header row, last data row


smoke, runs_k, runs_d, pts_d, runs_g, pts_g, runs_p = (rows_of(n) for n in (
    'runs-SMOKE.csv', 'runs-K.csv', 'runs-D.csv', 'points-D.csv', 'runs-G.csv', 'points-G.csv', 'runs-P.csv'))

wb = Workbook()
ws = wb.active
ws.title = 'Summary'
ws.merge_cells('A1:L1')
ws['A1'] = ('Experiment E4, 2026-11-23: ordinary TX queues beside a shared ring on one port (PMD devarg sq_grp_txqs, '
            'app --plain-lcores), and a doorbell record of its own for every TX completion queue. danger51 = DUT, '
            '--doca-mode none with one NIC-ESP flow steered to each queue (block K: esp_rr), 128 B, 1 packet per WQE in '
            'the groups, work 0 ns. Every number is measured; nothing here is a formula.')
ws['A1'].alignment = Alignment(wrap_text=True, vertical='top')
ws['A1'].font = Font(bold=True)
ws.row_dimensions[1].height = 62
for c, w in enumerate([36, 14, 16, 14, 14, 16, 16, 30, 12, 12, 12, 34], 1):
    ws.column_dimensions[get_column_letter(c)].width = w

# 1. smoke
data = []
for r in smoke:
    data.append([NAME.get(r['case'], r['case']) + (' (rerun)' if r['tag'].endswith('_rerun') else ''), pmd_of(r),
                 r['tx_mode'], num(r['offered_mpps']), num(r['forwarded_mpps']), int(r['rx_lost_whole_run']),
                 int(r['refused_whole_run']), r['final_rx_per_core'],
                 'yes' if r['final_rx_per_core'] == r['final_tx_per_core'] else 'NO', int(r['stranded']),
                 int(r['sn_reorders']), 'pass' if r['pass'] == 'True' and r['ok'] == 'True' else f"FAIL {r['limit']} {r['why']}"])
h, r = table(ws, 3, '1. Smoke: every form once at 2-4 Mpps a queue',
             ['Form', 'PMD', 'TX routine', 'Offered (Mpps)', 'Forwarded (Mpps)', 'RX lost, whole run',
              'TX refused, whole run', 'Received per core, whole run', 'Each core sent what it received', 'Stranded',
              'ESP SN reorders', 'Verdict'], data)

# 2. control
grp = defaultdict(list)
for x in runs_k:
    grp[(x['case'], pmd_of(x))].append(x)
data = [[NAME.get(c, c), p, f"{sum(x['pass'] == 'True' for x in v)} of {len(v)}", num(mean(x['forwarded_mpps'] for x in v)),
         num(mean(x['cyc_per_pkt'] for x in v), 1), num(mean(x['cpu_avg'] for x in v), 1),
         sum(int(x['sn_reorders']) for x in v), sum(int(x['stranded']) for x in v)] for (c, p), v in grp.items()]
h, r = table(ws, r + 3, '2. Control: the grouped layouts of finding 35 on both PMDs, 58.95 Mpps offered',
             ['Case', 'PMD', 'Runs passing', 'Forwarded (Mpps)', 'Busy cycles a packet', 'CPU busy (%)',
              'ESP SN reorders', 'Stranded'], data)

# 3. doorbell records
data = []
for p in pts_d:
    data.append([NAME.get(p['case'], p['case']), pmd_of(p), num(p['max_mpps']), num(p['first_fail_mpps']),
                 p['first_fail_limit'], num(p['cyc_per_pkt'], 1), num(p['cpu_max'], 1), p['cpu_per_core'], int(p['runs'])])
data.sort(key=lambda x: (x[0], x[1] != 'old (o3)'))
h3, r = table(ws, r + 3, '3. Plain RSS on the old and the new doorbell layout: strict search (1 WQE per packet, bursts of 64)',
              ['Case', 'PMD', 'Max loss-free (Mpps)', 'First failing rate', 'It fails on', 'Busy cycles a packet at max',
               'Busiest core (%)', 'CPU busy per core (%)', 'Runs'], data)
r3 = r

# 4. the group's limit
data = []
for p in pts_g:
    at = [x for x in runs_g if x['case'] == p['case'] and x['pass'] == 'True' and
          abs(float(x['target_mpps']) - float(p['max_mpps'])) < 1e-6]
    mixed = p['case'].endswith('+2')
    data.append(['sw-sq (stride)' if 'swsq' in p['case'] else 'mu_sq',
                 'beside 2 ordinary SQs at 10 Mpps each' if mixed else 'alone', num(p['max_mpps']),
                 num(float(p['max_mpps']) / 2), num(p['first_fail_mpps']), p['first_fail_limit'],
                 num(mean(x['cyc_first2'] for x in at), 1), num(mean(x['busy_first2'] for x in at), 1),
                 num(mean(x['cyc_last2'] for x in at), 1) if mixed else '', num(mean(x['busy_last2'] for x in at), 1) if mixed else '',
                 sum(int(x['stranded']) for x in at), int(p['runs'])])
data.sort(key=lambda x: (x[0], x[1] != 'alone'))
h4, r = table(ws, r + 3, "4. The group's limit, alone and beside ordinary SQs: strict search of the two lanes' total",
              ['Engine', 'Port', "Max loss-free, the group's 2 lanes (Mpps)", 'Per lane (Mpps)', 'First failing rate',
               'It fails on', 'Lane cores: busy cycles a packet', 'Lane cores: busy (%)',
               'Ordinary cores: busy cycles a packet', 'Ordinary cores: busy (%)', 'Stranded (runs at max)', 'Runs'], data)
r4 = r

# 5. the ordinary SQ's cost
LAY = {'p_rss4': 'ordinary SQs only', 'p_swsq1x2s+2': 'beside a sw-sq group', 'p_musq1x2+2': 'beside a mu_sq group'}
grp = defaultdict(list)
for x in runs_p:
    grp[(float(x['target_mpps']) / 2, x['case'])].append(x)
data = []
for (q, case), v in sorted(grp.items(), key=lambda kv: (kv[0][0], list(LAY).index(kv[0][1]))):
    data.append([q, LAY[case], f"{sum(x['pass'] == 'True' for x in v)} of {len(v)}",
                 '/'.join(sorted({x['limit'] for x in v if x['limit']})), num(mean(x['rx_last2_mpps'] for x in v)),
                 num(mean(x['cyc_last2'] for x in v), 1), num(mean(x['busy_last2'] for x in v), 1),
                 num(mean(x['cyc_first2'] for x in v), 1), num(mean(x['busy_first2'] for x in v), 1),
                 sum(int(x['stranded']) for x in v)])
h5, r = table(ws, r + 3, "5. An ordinary SQ's core on a port of ordinary SQs and beside a group "
              '(queues 0-1 at 10 Mpps each, queues 2-3 at the rate in column A; multi-packet WQEs, bursts of 32)',
              ['Mpps per ordinary queue (2-3)', 'Port', 'Runs passing', 'Fails on', 'Received on queues 2-3 (Mpps)',
               'Queues 2-3: busy cycles a packet', 'Queues 2-3: busy (%)', 'Queues 0-1: busy cycles a packet',
               'Queues 0-1: busy (%)', 'Stranded'], data)
r5 = r

# chart data, in their own sheet as plain values
cd = wb.create_sheet('Charts')
cd['A1'] = "The group's max, alone and beside ordinary SQs (Mpps on its 2 lanes)"
cd.append(['Engine', 'alone', 'beside 2 ordinary SQs'])
g = {(('swsq' in p['case']), p['case'].endswith('+2')): float(p['max_mpps']) for p in pts_g}
for sw, name in ((True, 'sw-sq (stride)'), (False, 'mu_sq')):
    cd.append([name, g.get((sw, False)), g.get((sw, True))])
bar = BarChart()
bar.title, bar.style, bar.height, bar.width = "The group's max loss-free rate (Mpps, 2 lanes)", 10, 8.5, 15
bar.y_axis.title, bar.x_axis.delete, bar.y_axis.delete = 'Mpps', False, False
bar.add_data(Reference(cd, min_col=2, max_col=3, min_row=2, max_row=4), titles_from_data=True)
bar.set_categories(Reference(cd, min_col=1, min_row=3, max_row=4))
for s, col in zip(bar.series, (GREY, BLUE)):
    s.graphicalProperties.solidFill = col
cd.add_chart(bar, 'F1')

cd['A7'] = "Busy cycles a packet of an ordinary SQ's core (queues 2-3)"
cd.append(['Mpps per queue'] + list(LAY.values()))
qs = sorted({q for q, _ in grp})
for q in qs:
    cd.append([q] + [mean(x['cyc_last2'] for x in grp.get((q, c), [])) for c in LAY])
line = LineChart()
line.title, line.style, line.height, line.width = "An ordinary SQ's core: busy cycles a packet", 10, 8.5, 15
line.y_axis.title, line.x_axis.title = 'Cycles a packet', 'Mpps per ordinary queue'
line.x_axis.delete = line.y_axis.delete = False
for k, (col, sym) in enumerate(((AQUA, 'circle'), (ORANGE, 'triangle'), (BLUE, 'square'))):
    s = Series(Reference(cd, min_col=2 + k, min_row=8, max_row=8 + len(qs)), title_from_data=True)
    s.marker = Marker(symbol=sym, size=8)
    s.marker.graphicalProperties.solidFill = col
    s.graphicalProperties.line.solidFill = col
    line.series.append(s)
line.set_categories(Reference(cd, min_col=1, min_row=9, max_row=8 + len(qs)))
cd.add_chart(line, 'F19')

r0 = 10 + len(qs)
cd.cell(row=r0, column=1, value='Plain RSS, max loss-free rate (Mpps) and busy cycles a packet at it')
cd.cell(row=r0 + 1, column=1, value='Case')
for c, t in enumerate(('old PMD: max', 'new PMD: max', 'old PMD: cycles', 'new PMD: cycles'), 2):
    cd.cell(row=r0 + 1, column=c, value=t)
d = {(p['case'], pmd_of(p)): p for p in pts_d}
cases_d = [c for c in ('p_rss2', 'p_rss4') if any(k[0] == c for k in d)]
for i, c in enumerate(cases_d):
    o, n = d.get((c, 'old (o3)')), d.get((c, 'new (o3el)'))
    for col, v in enumerate([NAME[c], o and float(o['max_mpps']), n and float(n['max_mpps']),
                             o and float(o['cyc_per_pkt']), n and float(n['cyc_per_pkt'])], 1):
        cd.cell(row=r0 + 2 + i, column=col, value=v)
for k, (title, c0) in enumerate((('Plain RSS: max loss-free rate (Mpps)', 2), ('Plain RSS: busy cycles a packet at the max', 4))):
    b = BarChart()
    b.title, b.style, b.height, b.width = title, 10, 8.5, 12
    b.x_axis.delete = b.y_axis.delete = False
    b.add_data(Reference(cd, min_col=c0, max_col=c0 + 1, min_row=r0 + 1, max_row=r0 + 1 + len(cases_d)), titles_from_data=True)
    b.set_categories(Reference(cd, min_col=1, min_row=r0 + 2, max_row=r0 + 1 + len(cases_d)))
    for s, col in zip(b.series, (GREY, AQUA)):
        s.graphicalProperties.solidFill = col
    cd.add_chart(b, f"{'F' if k == 0 else 'N'}37")
cd.column_dimensions['A'].width = 30

# raw tables
for title, rows in (('Points', pts_d + pts_g), ('Runs', smoke + runs_k + runs_d + runs_g + runs_p)):
    sh = wb.create_sheet(title)
    if not rows:
        continue
    cols = list(rows[0].keys())
    for extra in rows:
        cols += [k for k in extra if k not in cols]
    sh.append(cols)
    for x in rows:
        sh.append([num(x.get(k, ''), 4) for k in cols])
    for c in sh[1]:
        c.font, c.fill = Font(bold=True), HEAD
wb.save(XLSX)
print('wrote', XLSX)

# plot.png: the group's max; plot-detail.png: the ordinary core's cost and the doorbell A/B
fig, ax = plt.subplots(figsize=(6.4, 4.2))
names = ['sw-sq (stride)', 'mu_sq']
al = [g.get((True, False), 0) or 0, g.get((False, False), 0) or 0]
be = [g.get((True, True), 0) or 0, g.get((False, True), 0) or 0]
xs = range(len(names))
b1 = ax.bar([x - 0.2 for x in xs], al, 0.4, label='alone', color='#' + GREY)
b2 = ax.bar([x + 0.2 for x in xs], be, 0.4, label='beside 2 ordinary SQs (10 Mpps each)', color='#' + BLUE)
for bars in (b1, b2):
    for b in bars:
        ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 0.5, f'{b.get_height():g}', ha='center', fontsize=9)
ax.set_xticks(list(xs))
ax.set_xticklabels(names)
ax.set_ylabel("Max loss-free rate of the group's 2 lanes (Mpps)")
ax.set_ylim(0, max(al + be + [1]) * 1.28)
ax.set_title('One group of 2 lanes, alone and beside ordinary SQs')
ax.legend(loc='upper center', ncol=2, fontsize=8, frameon=False)
fig.tight_layout()
fig.savefig(os.path.join(ROOT, 'plot.png'), dpi=130)

fig, axs = plt.subplots(1, 3, figsize=(15, 4.4))
ax = axs[0]
for c, col, mk in zip(LAY, ('#' + AQUA, '#' + ORANGE, '#' + BLUE), ('o', '^', 's')):
    ys = [mean(x['cyc_last2'] for x in grp.get((q, c), [])) for q in qs]
    pts = [(q, y) for q, y in zip(qs, ys) if y != '']
    if pts:
        ax.plot([p[0] for p in pts], [p[1] for p in pts], marker=mk, color=col, label=LAY[c])
ax.set_xlabel('Mpps per ordinary queue (queues 2-3)')
ax.set_ylabel('Busy cycles a packet, queues 2-3')
ax.set_title("An ordinary SQ's core")
ax.legend(fontsize=8, frameon=False)
ax.grid(alpha=0.3)
for ax, key, yl, title in ((axs[1], 'max_mpps', 'Mpps', 'Plain RSS: max loss-free rate'),
                           (axs[2], 'cyc_per_pkt', 'Cycles a packet', 'Plain RSS: busy cycles a packet at the max')):
    old = [float(d[(c, 'old (o3)')][key]) if (c, 'old (o3)') in d else 0 for c in cases_d]
    new = [float(d[(c, 'new (o3el)')][key]) if (c, 'new (o3el)') in d else 0 for c in cases_d]
    xs = range(len(cases_d))
    b1 = ax.bar([x - 0.2 for x in xs], old, 0.4, label='old PMD: one shared CQ doorbell record', color='#' + GREY)
    b2 = ax.bar([x + 0.2 for x in xs], new, 0.4, label='new PMD: a record per queue', color='#' + AQUA)
    for bars in (b1, b2):
        for b in bars:
            ax.text(b.get_x() + b.get_width() / 2, b.get_height() * 1.01, f'{b.get_height():.1f}', ha='center', fontsize=9)
    ax.set_xticks(list(xs))
    ax.set_xticklabels([NAME[c] for c in cases_d])
    ax.set_ylabel(yl)
    ax.set_ylim(0, max(old + new + [1]) * 1.3)
    ax.set_title(title)
    ax.legend(loc='upper center', fontsize=8, frameon=False)
fig.tight_layout()
fig.savefig(os.path.join(ROOT, 'plot-detail.png'), dpi=130)
print('wrote plot.png, plot-detail.png')
