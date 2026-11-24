#!/usr/bin/env python3
"""Workbook and plots of stage S3 on the NIC (a group turns from its ring to RSS and back), 2026-11-23:
docs/results/elastic-s3-2026-11-23.xlsx, plot.png and plot-detail.png. Plain values, native charts on those cells.
Reads runs-SMOKE.csv, runs-K.csv, runs-S.csv, runs-T.csv, runs-R.csv (s3.py)."""
import csv
import os
import re
from collections import defaultdict

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart import BarChart, LineChart, Reference  # noqa: E402
from openpyxl.chart.marker import Marker  # noqa: E402
from openpyxl.styles import Alignment, Font, PatternFill  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
XLSX = os.path.join(os.path.dirname(ROOT), 'elastic-s3-2026-11-23.xlsx')
HEAD = PatternFill('solid', fgColor='E8E8E4')
ENGINE = {'musq2x2': 'mu_sq 2 x 2', 'musq2x4': 'mu_sq 2 x 4', 'swsq2x4s': 'sw-sq 2 x 4 (stride)'}
VNAME = {'ring': 'rings only', 'prov': 'rings, RSS provisioned (--el-rss)', 'swf': 'switch, fast gate',
         'sws': 'switch, strict gate', 'rss': 'RSS mode, both groups', 'hdr': 'no decryption (ESP to the lane)',
         'mac': 'NIC decrypts and strips, SN + SPI in the MAC'}
GATE = {'swf': 'fast', 'sws': 'strict'}
CASES = ('musq2x4', 'swsq2x4s')
# series of the switch charts: (case, variant) -> (Excel symbol, matplotlib marker, colour, dash)
SER = {('musq2x4', 'swf'): ('circle', 'o', '1F5FAF', '-'), ('musq2x4', 'sws'): ('triangle', '^', '7FB0E0', '--'),
       ('swsq2x4s', 'swf'): ('square', 's', 'E07B00', '-'), ('swsq2x4s', 'sws'): ('diamond', 'D', 'F4B66A', '--')}
PH = ('before', 'to_rss', 'in_rss', 'to_ring', 'after')
PH_NAME = {'before': 'before (3 s)', 'to_rss': 'the second of ring -> RSS', 'in_rss': 'in RSS mode (3 s)',
           'to_ring': 'the second of RSS -> ring', 'after': 'after (3 s)'}
F56 = {'hdr': '125.5 (2 runs, mean)', 'mac': '137.3 and 152.4'}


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


def fl(v):
    return float(v) if v not in ('', None) else None


def mean(xs):
    xs = [float(x) for x in xs if x not in ('', None)]
    return sum(xs) / len(xs) if xs else ''


def isum(rows, k):
    return sum(int(float(r[k])) for r in rows if r.get(k) not in ('', None))


def per_run(rows, k, fmt='{:.1f}'):
    return ' / '.join(fmt.format(float(r[k])) if r.get(k) not in ('', None) else '-' for r in rows)


def ints(rows, k):
    return ' / '.join(str(int(float(r[k]))) if r.get(k) not in ('', None) else '-' for r in rows)


def series(r, k):
    return [int(x) for x in r[k].split('/') if x != ''] if r.get(k) else []


def what(r):
    return 'pass' if r['pass'] == 'True' and r['ok'] == 'True' else f"FAIL {r['limit']} {r['why']}".strip()


def own_why(r):
    """The run's own criteria that failed, without the requester's matching (a limit of the requester's receive
    side at 40 Mpps and above, shown in a column of its own)."""
    return '; '.join(w for w in r['why'].split('; ') if w and not w.startswith('the requester matched'))


def n_of(rows, f):
    return f'{sum(1 for x in rows if f(x))} of {len(rows)}'


def base(x):
    return x['pass'] == 'True'


def own(x):
    return not own_why(x)


def took_all(x):
    return x.get('matched_pct') not in ('', None) and float(x['matched_pct']) >= 99.9


def rtt(rows, k):
    """RTT only where the requester took every response: elsewhere it is the wait in the requester's own RX queue."""
    return per_run(rows, k, '{:.0f}') if all(took_all(x) for x in rows) else 'not valid'


def table(ws, r0, title, hdr, data):
    ws.cell(row=r0, column=1, value=title).font = Font(bold=True, size=12)
    for c, h in enumerate(hdr, 1):
        x = ws.cell(row=r0 + 1, column=c, value=h)
        x.font, x.fill, x.alignment = Font(bold=True), HEAD, Alignment(wrap_text=True, vertical='top')
    for i, row in enumerate(data, 2):
        for c, v in enumerate(row, 1):
            ws.cell(row=r0 + i, column=c, value=v)
    return r0 + 1 + len(data)


def shares(r, lanes=4):
    """Own-queue RX of a run as the share of each core in its group (per cent), group by group."""
    own = [int(x) for x in r['rss_rx_per_core'].split('/')] if r.get('rss_rx_per_core') else []
    out = []
    for g in range(0, len(own), lanes):
        grp = own[g:g + lanes]
        if sum(grp):
            out.append([100.0 * x / sum(grp) for x in grp])
    return out


smoke, runs_k, runs_s, runs_t, runs_r = (rows_of(f'runs-{b}.csv') for b in ('SMOKE', 'K', 'S', 'T', 'R'))
wb = Workbook()
ws = wb.active
ws.title = 'Summary'
ws.merge_cells('A1:N1')
ws['A1'] = ('Stage S3 of the elastic layout, 2026-11-23: a group turns from its shared TX ring to RSS over its cores\' '
            'own queues and back while traffic flows (--el-rss, --reconf rss= / ring=). danger51 = DUT, esp_rr, two '
            'NIC-ESP SAs (one per group, 16 five-tuples each, sent by 4 requester lcores each), 162 B on the wire '
            '(128 B wrapped), 1 packet per WQE; the NIC strips ESP and the rings read the SN from the destination MAC. '
            'The requester checks the order of each (lcore, source port) sequence from the request ids of the '
            'responses. Every number is measured; nothing here is a formula.')
ws['A1'].alignment = Alignment(wrap_text=True, vertical='top')
ws['A1'].font = Font(bold=True)
ws.row_dimensions[1].height = 78
for c, w in enumerate([24, 30, 12, 14, 16, 16, 16, 16, 16, 16, 16, 16, 16, 40], 1):
    ws.column_dimensions[get_column_letter(c)].width = w

# 1. smoke
data = []
for x in smoke:
    v = x['variant']
    sw = v in GATE
    data.append([ENGINE.get(x['case'], x['case']), VNAME.get(v, v), num(x['forwarded_mpps']),
                 int(x['rx_lost_whole_run']), int(x['refused_whole_run']), num(x['matched_pct'], 3),
                 f"{int(float(x['flow_reorders'] or 0))} (max back {int(float(x['flow_max_back'] or 0))})",
                 f"{num(x['to_rss_nic_us'], 1)} / {num(x['to_rss_drain_us'], 1)}" if sw else '',
                 f"{int(float(x['to_ring_lanes']))} of 4, held {num(x['to_ring_held_us'], 1)}" if sw else '',
                 num(x['to_ring_own_us'], 1) if sw else '', x['modes_end'], x['end_in_step'], int(x['stranded']), what(x)])
r = table(ws, 3, '1. Smoke, 8 Mpps (4 per SA), --work header',
          ['Case', 'Variant', 'Forwarded (Mpps)', 'RX lost, whole run', 'TX refused, whole run',
           'Requester matched (% of sent)', 'Flow reorders', 'To RSS: NIC update / ring drained (us)',
           'To the ring: lanes in step, held (us)', 'To the ring: own queues empty after (us)',
           'Mode per group at the end', 'Rings in step at the end', 'Stranded', 'Verdict'], data)

# 2. provisioning
grp = defaultdict(list)
for x in runs_k:
    grp[(x['case'], x['variant'])].append(x)
data, k_chart = [], []
for case in CASES:
    ref = mean(x['cyc_per_pkt'] for x in grp.get((case, 'ring'), []))
    line = [ENGINE[case]]
    for v in ('ring', 'prov'):
        rows = grp.get((case, v), [])
        if not rows:
            line.append(None)
            continue
        cyc = mean(x['cyc_per_pkt'] for x in rows)
        line.append(round(cyc, 1))
        data.append([ENGINE[case], VNAME[v], num(rows[0]['target_mpps']), n_of(rows, base), n_of(rows, own),
                     n_of(rows, took_all), num(mean(x['forwarded_mpps'] for x in rows)),
                     round(cyc, 1), per_run(rows, 'cyc_per_pkt'), round(cyc - ref, 1) if ref != '' else '',
                     num(mean(x['cpu_avg'] for x in rows), 1), per_run(rows, 'avg_rx_burst', '{:.2f}'),
                     per_run(rows, 'matched_pct'), isum(rows, 'flow_reorders'),
                     f"{isum(rows, 'tot_sn_late')} / {isum(rows, 'tot_sn_foreign')}",
                     '/'.join(x['end_in_step'] for x in rows)])
    k_chart.append(line)
r = table(ws, r + 3, '2. Block K: does provisioning alone cost the rings anything? (40 Mpps, --work header, 7 s)',
          ['Case', 'Variant', 'Offered (Mpps)', 'Base verdict (nothing refused or lost, rate reached)',
           'Own criteria (rings in step, no late packet)', 'Requester took >= 99.9 % of the responses',
           'Forwarded (Mpps)', 'Busy cycles a packet (mean)', 'The runs', 'Against rings only', 'CPU busy (%)',
           'Packets an RX burst, the runs', 'Requester matched (% of sent), the runs',
           'Flow reorders among the matched', 'Lanes: late / foreign packets', 'Rings in step at the end'], data)

# 3. the switches, one line per case, gate and rate
grp = defaultdict(list)
for x in runs_s:
    grp[(x['case'], x['variant'], float(x['target_mpps']))].append(x)
keys = sorted(grp, key=lambda k: (k[2], CASES.index(k[0]), k[1]))
data = []
for case, v, rate in keys:
    rows = grp[(case, v, rate)]
    data.append([ENGINE[case], GATE[v], rate, n_of(rows, base), n_of(rows, own),
                 per_run(rows, 'to_rss_nic_us'), per_run(rows, 'to_rss_own_us'), per_run(rows, 'to_rss_drain_us'),
                 per_run(rows, 'to_ring_nic_us'), ' / '.join(f"{int(float(x['to_ring_lanes'] or 0))} of 4" for x in rows),
                 per_run(rows, 'to_ring_held_us'), per_run(rows, 'to_ring_own_us'), ints(rows, 'to_ring_pad'),
                 ' / '.join(x['modes_end'] for x in rows), ' ; '.join(own_why(x) for x in rows if own_why(x))])
r = table(ws, r + 3, '3. Block S: the two switches of group 0, ring -> RSS at 4 s and RSS -> ring at 9 s (one value '
          'per run; times in microseconds)',
          ['Case', 'Gate', 'Offered (Mpps), both groups', 'Base verdict',
           'Switch criteria (both steps done, ring drained, lanes in step, queues released, order with the strict gate)',
           'To RSS: NIC update',
           'To RSS: own queues taken, after (+) or before (-) the update', 'To RSS: ring drained, after the update',
           'To the ring: NIC update', 'To the ring: lanes in step', 'To the ring: lanes held',
           'To the ring: own queues empty, after the update', 'To the ring: empty slots posted',
           'Mode per group at the end', 'Switch criteria not met because'], data)

# 4. what a switch costs the traffic
data, sw_chart = [], []
for case, v, rate in keys:
    rows = grp[(case, v, rate)]
    data.append([ENGINE[case], GATE[v], rate, ints(rows, 'to_rss_flow_reord'), ints(rows, 'to_ring_flow_reord'),
                 ints(rows, 'before_flow_reord') + ' ; ' + ints(rows, 'in_rss_flow_reord') + ' ; ' + ints(rows, 'after_flow_reord'),
                 ints(rows, 'flow_max_back'), ints(rows, 'rx_lost_whole_run'), ints(rows, 'refused_whole_run'),
                 ints(rows, 'to_rss_rx_missed') + ' ; ' + ints(rows, 'to_ring_rx_missed'),
                 per_run(rows, 'matched_pct', '{:.2f}'), ints(rows, 'req_rx_missed'),
                 ' / '.join(f"{float(x['before_fwd_mpps']):.2f} > {float(x['in_rss_fwd_mpps']):.2f} > "
                            f"{float(x['after_fwd_mpps']):.2f}" for x in rows),
                 per_run(rows, 'rss_share_max')])
    sw_chart.append([f'{ENGINE[case]}, {GATE[v]}, {rate:g} Mpps',
                     mean(x['to_rss_flow_reord'] for x in rows), mean(x['to_ring_flow_reord'] for x in rows)])
r = table(ws, r + 3, '4. Block S: what each switch costs the traffic (one value per run)',
          ['Case', 'Gate', 'Offered (Mpps), both groups', 'Flow reorders in the second of ring -> RSS',
           'Flow reorders in the second of RSS -> ring', 'Flow reorders before ; in RSS mode ; after (3 s each)',
           'Furthest step back (requests)', 'RX lost at the DUT, whole run', 'TX refused, whole run',
           'RX missed + NIC discards at the DUT in the switch seconds (to RSS ; to the ring)',
           'Responses the requester took and checked (% of sent)',
           "Responses dropped at the requester's own RX queues", 'Forwarded before > in RSS mode > after (Mpps)',
           "Busiest core's share of group 0's own-queue RX (%)"], data)

# 5. RSS mode
grp_t = defaultdict(list)
for x in runs_t:
    grp_t[(x['case'], float(x['target_mpps']))].append(x)
data, t_chart = [], defaultdict(dict)
for case in CASES:
    for rate in sorted({k[1] for k in grp_t}):
        rows = grp_t.get((case, rate), [])
        if not rows:
            continue
        sh = [s for x in rows for s in shares(x)]
        cpu = [float(c) for x in rows for c in x['cpu_per_core'].split('/')]
        ms = [series(x, 'missed_series') for x in rows]
        data.append([ENGINE[case], rate, n_of(rows, base), '/'.join(sorted({x['limit'] for x in rows if x['limit']})),
                     n_of(rows, own), ' / '.join(str(sum(m[:2])) for m in ms), ' / '.join(str(sum(m[2:])) for m in ms),
                     ' / '.join(f"{float(a):.0f}, {float(b):.0f}" for a, b in
                                (re.findall(r'own queues taken ([\d.]+) us after', open(os.path.join(
                                    ROOT, 'raw', f"dut_{x['tag']}.log"), errors='replace').read()) for x in rows)),
                     num(mean(x['forwarded_mpps'] for x in rows)),
                     round(mean(x['cyc_per_pkt'] for x in rows), 1), per_run(rows, 'cyc_per_pkt'),
                     num(mean(x['cpu_avg'] for x in rows), 1), f'{min(cpu):.1f} - {max(cpu):.1f}',
                     per_run(rows, 'avg_rx_burst', '{:.2f}'),
                     f'{min(min(s) for s in sh):.1f} - {max(max(s) for s in sh):.1f}' if sh else '',
                     isum(rows, 'flow_reorders'), per_run(rows, 'matched_pct', '{:.2f}'),
                     rtt(rows, 'rtt_p50'), rtt(rows, 'rtt_p99'), ' ; '.join(own_why(x) for x in rows if own_why(x))])
        t_chart[rate][case] = round(mean(x['cyc_per_pkt'] for x in rows), 1)
r = table(ws, r + 3, '5. Block T: both groups in RSS mode from 0.5 s on (--work header, 7 s)',
          ['Case', 'Offered (Mpps), both groups', 'Base verdict', 'Fails on', 'Own criteria (both groups in RSS mode, every core receives)',
           'RX lost at the DUT up to and in the second of the two switches, the runs',
           'RX lost at the DUT in the seconds after, the runs',
           'Own queues taken after the NIC update: group 0, group 1 (us), the runs', 'Forwarded (Mpps)',
           'Busy cycles a packet (mean)', 'The runs', 'CPU busy (%)', 'CPU busy per core, lowest - highest (%)',
           'Packets an RX burst, the runs',
           "A core's share of its group's own-queue RX, lowest - highest (%)", 'Flow reorders among the matched',
           'Requester matched (% of sent)', 'RTT p50 (us), the runs', 'RTT p99 (us), the runs',
           'Own criteria not met because'], data)

# 6. finding 56's point again
grp_r = defaultdict(list)
for x in runs_r:
    grp_r[x['variant']].append(x)
data = []
for v in ('hdr', 'mac'):
    rows = grp_r.get(v, [])
    if not rows:
        continue
    cyc = [float(x['cyc_per_pkt']) for x in rows]
    data.append([ENGINE['musq2x2'], VNAME[v], num(rows[0]['target_mpps']),
                 n_of(rows, lambda x: what(x) == 'pass'), num(mean(x['forwarded_mpps'] for x in rows)),
                 round(mean(cyc), 1), per_run(rows, 'cyc_per_pkt'), f'{min(cyc):.1f} - {max(cyc):.1f}',
                 per_run(rows, 'cpu_avg'), F56[v], f"{isum(rows, 'tot_sn_late')} / {isum(rows, 'tot_sn_foreign')}",
                 '/'.join(x['end_in_step'] for x in rows), ' ; '.join(x['why'] for x in rows if x['why'])])
r = table(ws, r + 3, "6. Block R: finding 56's unsettled point again (mu_sq 2 x 2, 58.95 Mpps, work 0 ns, 4 runs each)",
          ['Case', 'Variant', 'Offered (Mpps)', 'Runs passing', 'Forwarded (Mpps)', 'Busy cycles a packet (mean)',
           'The runs', 'Lowest - highest', 'CPU busy (%), the runs', 'Finding 56 (E7, the same evening)',
           'Lanes: late / foreign packets', 'Rings in step at the end', 'Not OK because'], data)

# 7. the requester's receive side
grp_q = defaultdict(list)
for x in runs_k + runs_s + runs_t:
    grp_q[(x['block'], float(x['target_mpps']))].append(x)
data = []
for (blk, rate), rows in sorted(grp_q.items(), key=lambda kv: (kv[0][1], kv[0][0])):
    sent, got = isum(rows, 'req_sent'), isum(rows, 'resp_matched')
    data.append([blk, rate, len(rows), f"{100.0 * isum(rows, 'd50_rx_total') / isum(rows, 'd51_tx_total'):.4f}",
                 f"{100.0 * got / sent:.2f}", f"{min(float(x['matched_pct']) for x in rows):.2f} - "
                 f"{max(float(x['matched_pct']) for x in rows):.2f}", f"{100.0 * isum(rows, 'req_rx_missed') / sent:.2f}",
                 isum(rows, 'resp_unmatched'), 'complete' if all(took_all(x) for x in rows) else 'a sample'])
r = table(ws, r + 3, "7. The requester's receive side: with two source addresses the responses reach two of its eight "
          'lcores, which take about 10.5 Mpps each; the rest is dropped at their RX queues (rx_out_of_buffer). The '
          "DUT's verdicts do not depend on it; the order check and the RTT do.",
          ['Block', 'Offered (Mpps)', 'Runs', "DUT's sent packets that reached the requester's port (%)",
           'Requests matched (% of sent)', 'Lowest - highest run', "Dropped at the requester's RX queues (% of sent)",
           'Responses not matched to a request', 'The order check is'], data)

# ---- charts: the numbers on a sheet of their own, native charts on those cells
cd = wb.create_sheet('Charts')
cd.column_dimensions['A'].width = 34
cd['A1'] = 'Flow reorders a second across a switch run, mean of the runs (requester second 1 = its first after the warm-up)'
cd['A1'].font = Font(bold=True)
top_rate = max((k[2] for k in keys), default=None)
lines = []                                    # (label, key, [mean per second])
for rate in sorted({k[2] for k in keys}):
    for case in CASES:
        for v in ('swf', 'sws'):
            rows = grp.get((case, v, rate), [])
            ser = [series(x, 'flow_reord_series') for x in rows]
            n = min((len(s) for s in ser), default=0)
            if n:
                lines.append((f'{ENGINE[case]}, {GATE[v]} gate, {rate:g} Mpps', (case, v, rate),
                              [sum(s[i] for s in ser) / len(ser) for i in range(n)]))
nsec = max((len(v) for _l, _k, v in lines), default=0)
cd.append(['Second'] + list(range(1, nsec + 1)))
row0 = cd.max_row
for label, _k, vals in lines:
    cd.append([label] + vals)
if lines:
    ch = LineChart()
    ch.title, ch.style, ch.height, ch.width = f'Flow reorders a second across a switch run, {top_rate:g} Mpps', 10, 10, 26
    ch.y_axis.title, ch.x_axis.title = 'Flow reorders a second', 'Second of the run (ring -> RSS at 4, RSS -> ring at 9)'
    ch.x_axis.delete, ch.y_axis.delete = False, False
    for i, (label, (case, v, rate), _vals) in enumerate(lines):
        if rate != top_rate:
            continue
        ref = Reference(cd, min_col=1, max_col=1 + nsec, min_row=row0 + 1 + i, max_row=row0 + 1 + i)
        ch.add_data(ref, titles_from_data=True, from_rows=True)
        s = ch.series[-1]
        sym, _mk, col, dash = SER[(case, v)]
        s.marker = Marker(symbol=sym, size=8)
        s.marker.graphicalProperties.solidFill = col
        s.marker.graphicalProperties.line.solidFill = col
        s.graphicalProperties.line.solidFill = col
        s.graphicalProperties.line.width = 19050
        if dash == '--':
            s.graphicalProperties.line.dashStyle = 'dash'
    ch.set_categories(Reference(cd, min_col=2, max_col=1 + nsec, min_row=row0, max_row=row0))
    cd.add_chart(ch, 'A' + str(cd.max_row + 3))

c2 = wb.create_sheet('Chart data')
c2.column_dimensions['A'].width = 40
c2.append(['Flow reorders in the second of each switch (mean of the runs)', 'ring -> RSS', 'RSS -> ring'])
for line in sw_chart:
    c2.append(line)
if sw_chart:
    bar = BarChart()
    bar.title, bar.style, bar.height, bar.width = 'Flow reorders in the second of each switch', 10, 10, 26
    bar.y_axis.title, bar.x_axis.delete, bar.y_axis.delete = 'Flow reorders', False, False
    bar.add_data(Reference(c2, min_col=2, max_col=3, min_row=1, max_row=1 + len(sw_chart)), titles_from_data=True)
    bar.set_categories(Reference(c2, min_col=1, min_row=2, max_row=1 + len(sw_chart)))
    for s, col in zip(bar.series, ('1F5FAF', 'E07B00')):
        s.graphicalProperties.solidFill = col
    c2.add_chart(bar, 'F2')
k0 = c2.max_row + 3
c2.cell(row=k0, column=1, value='Busy cycles a packet at 40 Mpps')
c2.cell(row=k0, column=2, value=VNAME['ring'])
c2.cell(row=k0, column=3, value=VNAME['prov'])
for i, line in enumerate(k_chart, 1):
    for c, v in enumerate(line, 1):
        c2.cell(row=k0 + i, column=c, value=v)
if k_chart:
    bar = BarChart()
    bar.title, bar.style, bar.height, bar.width = 'Busy cycles a packet at 40 Mpps: rings only against RSS provisioned', 10, 9, 18
    bar.y_axis.title, bar.x_axis.delete, bar.y_axis.delete = 'Cycles a packet', False, False
    bar.add_data(Reference(c2, min_col=2, max_col=3, min_row=k0, max_row=k0 + len(k_chart)), titles_from_data=True)
    bar.set_categories(Reference(c2, min_col=1, min_row=k0 + 1, max_row=k0 + len(k_chart)))
    for s, col in zip(bar.series, ('8A8A86', '2A9D5C')):
        s.graphicalProperties.solidFill = col
    c2.add_chart(bar, 'F24')

sh = wb.create_sheet('Runs')
allr = smoke + runs_k + runs_s + runs_t + runs_r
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

# ---- plot.png: the first chart; plot-detail.png: the rest
if lines:
    rates = sorted({k[2] for _l, k, _v in lines})
    fig, axes = plt.subplots(1, len(rates), figsize=(6.2 * len(rates), 4.8), squeeze=False)
    for ax, rate in zip(axes[0], rates):
        for label, (case, v, rt), vals in lines:
            if rt != rate:
                continue
            _sym, mk, col, dash = SER[(case, v)]
            ax.plot(range(1, len(vals) + 1), vals, dash, marker=mk, ms=7, lw=1.8, color='#' + col,
                    label=f'{ENGINE[case]}, {GATE[v]} gate')
        for t, name in ((4, 'ring -> RSS'), (9, 'RSS -> ring')):
            ax.axvline(t, color='#898781', lw=0.8, ls=':')
            ax.text(t, 1.01, name, transform=ax.get_xaxis_transform(), fontsize=8, color='#55534E', va='bottom',
                    ha='center')
        took = mean(x['matched_pct'] for k in keys if k[2] == rate for x in grp[k])
        ax.set_title(f'{rate:g} Mpps over the two groups\n(the requester took and checked '
                     + ('every response)' if took >= 99.9 else f'{took:.0f} % of the responses)'), fontsize=10, pad=16)
        ax.set_xlabel('Second of the run')
        ax.set_ylabel('Flow reorders a second (mean of the runs)')
        ax.set_xticks(range(1, nsec + 1))
        ax.grid(axis='y', color='#E4E3DE', lw=0.6)
        for side in ('top', 'right'):
            ax.spines[side].set_visible(False)
        ax.legend(fontsize=8, frameon=False, loc='center right')
    fig.suptitle("Order of the flows across group 0's two switches", fontsize=12)
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot.png'), dpi=130)
    print('wrote plot.png')

if runs_s or k_chart:
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.6))
    ax = axes[0]
    names = [('to_rss_nic_us', 'to RSS: NIC update', 'o'), ('to_rss_drain_us', 'to RSS: ring drained', 's'),
             ('to_ring_held_us', 'to the ring: lanes held', '^'), ('to_ring_own_us', 'to the ring: own queues empty', 'D')]
    xs = list(range(len(keys)))
    for (k, label, mk), col in zip(names, ('#55534E', '#1F5FAF', '#E07B00', '#2A9D5C')):
        pts = [(i, fl(x[k])) for i, key in enumerate(keys) for x in grp[key] if fl(x[k]) is not None]
        ax.plot([p[0] for p in pts], [p[1] for p in pts], ls='', marker=mk, ms=7, color=col, label=label,
                markerfacecolor='none', markeredgewidth=1.6)
    ax.set_xticks(xs)
    ax.set_xticklabels([f"{ENGINE[c].split(' ')[0]}\n{GATE[v]}\n{rt:g} Mpps" for c, v, rt in keys], fontsize=8)
    ax.set_ylabel('Microseconds (one mark per run)')
    ax.set_title('The times of the two switches')
    ax.set_ylim(bottom=0)
    ax.grid(axis='y', color='#E4E3DE', lw=0.6)
    for side in ('top', 'right'):
        ax.spines[side].set_visible(False)
    ax.legend(fontsize=8, frameon=False)
    ax = axes[1]
    w = 0.36
    for j, (v, col) in enumerate((('ring', '#8A8A86'), ('prov', '#2A9D5C'))):
        ys = [line[1 + j] or 0 for line in k_chart]
        bars = ax.bar([i + (j - 0.5) * (w + 0.03) for i in range(len(k_chart))], ys, w, color=col, label=VNAME[v])
        for b in bars:
            ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 1, f'{b.get_height():.1f}', ha='center', fontsize=9)
    ax.set_xticks(range(len(k_chart)))
    ax.set_xticklabels([line[0] for line in k_chart])
    ax.set_ylabel('Busy cycles a packet (lanes)')
    ax.set_title('Provisioning alone, 40 Mpps')
    ax.set_ylim(0, max([v or 0 for line in k_chart for v in line[1:]] + [1]) * 1.25)
    for side in ('top', 'right'):
        ax.spines[side].set_visible(False)
    ax.legend(fontsize=8, frameon=False, loc='upper center', ncol=2)
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot-detail.png'), dpi=130)
    print('wrote plot-detail.png')
