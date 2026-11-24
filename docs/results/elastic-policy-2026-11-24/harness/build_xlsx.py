#!/usr/bin/env python3
"""Workbook and plots of the S4 policy campaign, 2026-11-24: docs/results/elastic-policy-2026-11-24.xlsx, plot.png
(mu_sq) and plot-detail.png (sw-sq). Plain values, native charts on those cells. The helpers are those of finding
58's builder (../../elastic-dyn-2026-11-24/harness/build_xlsx.py); its runs are the scripted comparison.
Reads runs-SMOKE.csv and runs-D.csv (dyn.py). Every point is one measurement window (about 1 s) of the DUT or the
requester, placed at its centre on the schedule's clock (t = 0 at the first packet; dyn.py's align)."""
import ast
import csv
import os
import re
from collections import defaultdict

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart import Reference, ScatterChart, Series  # noqa: E402
from openpyxl.chart.marker import Marker  # noqa: E402
from openpyxl.styles import Alignment, Font, PatternFill  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
XLSX = os.path.join(os.path.dirname(ROOT), 'elastic-policy-2026-11-24.xlsx')
DYN = os.path.join(os.path.dirname(ROOT), 'elastic-dyn-2026-11-24')
HEAD = PatternFill('solid', fgColor='E8E8E4')
ENGINE = {'musq2x4': 'mu_sq 2 x 4', 'swsq2x4s': 'sw-sq 2 x 4 (stride)'}
SCN = {'pcj': 'a core joins a loaded group',
       'pcjl': 'a core joins an overloaded group',
       'pmig': 'a second flow joins, shares the ring, migrates',
       'prss': 'one flow outgrows its ring, falls back to RSS',
       'pcalm': 'calm: nothing to do'}
ORDER = ('pcj', 'pcjl', 'pmig', 'prss', 'pcalm')
SCRIPTED = {'pcj': 'cj', 'pcjl': 'cjl', 'pmig': 'mig', 'prss': 'rssf'}  # finding 58's runs of the same timeline
RATE_STEPS = {'pcj': [(3, 'A 16'), (7, 'A 30'), (11, 'A 38')], 'pcjl': [(3, 'A 28')],
              'pmig': [(3, 'B joins'), (11, 'A,B 30')], 'prss': [(3, 'A 55'), (9, 'A 30')], 'pcalm': [(2, 'A 30')]}
EVENTS = RATE_STEPS
PHASES = {'pcj': [('S', 0, 3, 'A 10, 1 core'), ('E', 3, 'A to 16 (the step)'), ('S', 4, 7, 'A 16'),
                  ('E', 7, 'A to 30 (the step)'), ('S', 8, 11, 'A 30'), ('S', 11, 99, 'A 38')],
          'pcjl': [('S', 0, 3, 'A 10, 1 core'), ('E', 3, 'A to 28 (the step)'), ('S', 4, 99, 'A 28')],
          'pmig': [('S', 0, 3, 'A 18 alone'), ('S', 3, 11, 'A 18 + B 18 on ring 0'), ('E', 11, 'both to 30 (the step)'),
                   ('S', 12, 99, 'A 30 + B 30')],
          'prss': [('S', 0, 3, 'A 30 on the ring'), ('E', 3, 'A to 55 (the step)'), ('S', 4, 9, 'A 55'),
                   ('S', 9, 99, 'A 30')],
          'pcalm': [('S', 0, 2, 'A 20'), ('S', 2, 99, 'A 30')]}
# the rate panel: (key, label, matplotlib marker, Excel symbol, colour, dash)
RATE_LINES = [('sent0', 'A sent (requester)', 'o', 'circle', '#2F6FB7', '--'),
              ('sent1', 'B sent (requester)', 's', 'square', '#E07B00', '--'),
              ('ring0', 'forwarded by ring 0', '^', 'triangle', '#1F5FAF', '-'),
              ('ring1', 'forwarded by ring 1', 'D', 'diamond', '#C8553D', '-'),
              ('own0', 'forwarded by RSS (group 0)', 'v', 'x', '#2AA198', '-'),
              ('drop', 'lost + refused at the DUT', 'X', 'star', '#55534E', ':')]


def rows_of(name):
    path = os.path.join(ROOT, name)
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


def wins(r, k):
    """A run's windows (start, end, counts); a window shorter than half a second (the first one, clipped at the
    first packet, or the last partial one) is left out: its rate is not meaningful."""
    return [w for w in ast.literal_eval(r.get(k) or '[]') if w[1] - w[0] >= 0.5]


def nflows(r):
    return 2 if r['scenario'] in ('mig', 'pmig') else 1


def rtt_bound(v, f, q):
    b = sorted((int(k.split('_')[1]), x) for k, x in v.items() if k.startswith(f'rtt{f}_'))
    n = sum(x for _k, x in b)
    if n < 1:
        return None
    acc = 0
    for k, x in b:
        acc += x
        if acc >= q * n:
            return float(1 << k)
    return float(1 << b[-1][0])


def rate_lines(r):
    """{key: [(t, Mpps)]}: the requester's sent rate per flow, the DUT's forwarded rate per ring and by RSS, and
    what the DUT lost or refused, one point per window."""
    dw, rw = wins(r, 'win_dut'), wins(r, 'win_req')
    out = defaultdict(list)
    for a, b, v in rw:
        for f in range(nflows(r)):
            out[f'sent{f}'].append(((a + b) / 2, v.get(f'req_sent{f}', 0) / (b - a) / 1e6))
    for a, b, v in dw:
        t, L = (a + b) / 2, (b - a) * 1e6
        out['ring0'].append((t, max(0, v.get('fwd0', 0) - v.get('own0', 0)) / L))
        out['ring1'].append((t, v.get('fwd1', 0) / L))
        out['own0'].append((t, v.get('own0', 0) / L))
        out['drop'].append((t, (v.get('lost', 0) + v.get('ref0', 0) + v.get('ref1', 0)) / L))
    return {k: p for k, p in out.items() if any(y > 0.005 for _t, y in p)}


def flow_lines(r, what):
    """Per flow, one point per requester window: 'p99' = the RTT p99 bound (us), 'reord' = flow reorders."""
    out = {}
    for f in range(nflows(r)):
        pts = []
        for a, b, v in wins(r, 'win_req'):
            y = rtt_bound(v, f, 0.99) if what == 'p99' else v.get(f'flow_reorders{f}', 0)
            if y is not None:
                pts.append(((a + b) / 2, y))
        out[f] = pts
    return out


def traffic_end(r):
    return max((b for _a, b, v in wins(r, 'win_req') if any(k.startswith('req_sent') and x for k, x in v.items())),
               default=99.0)


def pick(wl, ph, end, dut):
    if ph[0] == 'S':
        hi = min(ph[2], end)
        return [w for w in wl if w[0] >= ph[1] - 0.05 and w[1] <= hi + 0.05]
    t = ph[1]
    if dut:
        return [w for w in wl if w[0] < t + 1 and w[1] > t]
    return [w for w in wl if t <= (w[0] + w[1]) / 2 < t + 1]


def phase_stats(r, ph):
    end = traffic_end(r)
    dw, rw = pick(wins(r, 'win_dut'), ph, end, True), pick(wins(r, 'win_req'), ph, end, False)
    T_d, T_r = sum(b - a for a, b, _v in dw), sum(b - a for a, b, _v in rw)
    sd = lambda k: sum(v.get(k, 0) for _a, _b, v in dw)  # noqa: E731
    sr = lambda k: sum(v.get(k, 0) for _a, _b, v in rw)  # noqa: E731
    nf = nflows(r)
    p99 = [[rtt_bound(v, f, 0.99) for _a, _b, v in rw] for f in range(nf)]
    mx = [[rtt_bound(v, f, 1.0) for _a, _b, v in rw] for f in range(nf)]
    top = lambda xs: max([x for x in xs if x is not None], default=None)  # noqa: E731
    used, idle = sd('used0'), sd('idle0')
    return dict(n=len(dw), sent=sum(sr(f'req_sent{f}') for f in range(nf)) / T_r / 1e6 if T_r else None,
                fwd=(sd('fwd0') + sd('fwd1')) / T_d / 1e6 if T_d else None,
                own=sd('own0') / T_d / 1e6 if T_d else None,
                drop=(sd('lost') + sd('ref0') + sd('ref1')) if dw else None,
                reordA=sr('flow_reorders0') if rw else None, reordB=sr('flow_reorders1') if rw and nf > 1 else None,
                p99A=top(p99[0]), p99B=top(p99[1]) if nf > 1 else None, maxA=top(mx[0]),
                busy0=100 * used / (used + idle) if used + idle else None)


def table(ws, r0, title, hdr, data):
    ws.cell(row=r0, column=1, value=title).font = Font(bold=True, size=12)
    for c, h in enumerate(hdr, 1):
        x = ws.cell(row=r0 + 1, column=c, value=h)
        x.font, x.fill, x.alignment = Font(bold=True), HEAD, Alignment(wrap_text=True, vertical='top')
    for i, row in enumerate(data, 2):
        for c, v in enumerate(row, 1):
            ws.cell(row=r0 + i, column=c, value=v)
    return r0 + 1 + len(data)


def both(vals, fmt='{:.1f}'):
    if all(v is None for v in vals):
        return ''
    return ' / '.join('-' if v is None else fmt.format(v) for v in vals)


def step_text(e):
    k = e['kind']
    if k == 'cores':
        return f"group {e['g']}: {e['frm']} > {e['to']} cores, {e['lanes']} lane(s) handed over in {e['us']:.1f} us (longest {e['longest_us']:.1f})"
    if k == 'move':
        return f"bucket {e['bucket']} to group {e['to']} ({e['gate']} gate): NIC {e['nic_us']:.1f} us; new ring {e['new_ring']}; old ring {e['old_ring']}"
    if k == 'align':
        return f"group {e['g']} aligned{' after relearning its SA' if e['relearn'] else ''}: {e['in_step']} lanes in step, {e['pad']} empty slot(s), {e['us']:.1f} us"
    if k == 'to_rss':
        return (f"group {e['g']} to RSS ({e['gate']} gate): NIC {e['nic_us']:.1f} us, own queues taken {e['own_us']:+.1f} us "
                f"from the update; ring {e['ring']}")
    return (f"group {e['g']} back to its ring ({e['gate']} gate): NIC {e['nic_us']:.1f} us, {e['in_step']} lanes in step, "
            f"held {e['held_us']:.1f} us; own queues {e['own']}")



RE_DEC = re.compile(r'elastic policy: ([\d.]+) s: group (\d) (.*?) \(rx ([\d.]+), sent ([\d.]+), refused ([\d.]+), lost '
                    r'([\d.]+) Mpps, ([\d.]+) pkts a burst, (\d+) % full\): (.*)')


def decisions(r):
    path = os.path.join(ROOT, 'raw', f"dut_{r['tag']}.log")
    if not os.path.exists(path):
        return []
    return [dict(t=float(m[1]), g=int(m[2]), why=m[3], rx=float(m[4]), sent=float(m[5]), ref=float(m[6]),
                 lost=float(m[7]), burst=float(m[8]), full=int(m[9]), act=m[10].strip())
            for m in RE_DEC.finditer(open(path, errors='replace').read())]


def dyn_rows():
    path = os.path.join(DYN, 'runs-D.csv')
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


smoke, runs, runs_r = rows_of('runs-SMOKE.csv'), rows_of('runs-D.csv'), rows_of('runs-R.csv')
by = defaultdict(list)
for r in runs:
    by[(r['scenario'], r['case'])].append(r)
for k in by:
    by[k].sort(key=lambda r: r['tag'])
by_r = defaultdict(list)
for r in runs_r:
    by_r[(r['scenario'], r['case'])].append(r)
for k in by_r:
    by_r[k].sort(key=lambda r: r['tag'])
dyn_by = defaultdict(list)
for r in dyn_rows():
    dyn_by[(r['scenario'], r['case'])].append(r)

wb = Workbook()
ws = wb.active
ws.title = 'Summary'
ws.merge_cells('A1:N1')
ws['A1'] = ('Stage S4, 2026-11-24: the policy takes the steps itself (--el-policy) under the dynamic traffic of finding '
            '58: the same requester rate schedules (--rps-steps) and starting layouts, no --reconf. danger51 = DUT, two '
            'groups of 4 lanes on 8 cores, esp_rr with 64 hash buckets, the NIC strips ESP and the rings read the SN from '
            'the MAC, --el-gate fast; danger50 = requester, NIC ESP, A = 1.1.1.1 and B = 1.1.1.2 each one SA of 256 '
            'connections, 162 B. Times on the schedule\'s clock (t = 0 at the first packet); the policy stamps its '
            'decisions on its own clock, up to 0.1 s earlier. Two runs per cell, "run 1 / run 2". Every number is '
            'measured.')
ws['A1'].alignment = Alignment(wrap_text=True, vertical='top')
ws['A1'].font = Font(bold=True)
ws.row_dimensions[1].height = 92
for c, w in enumerate([34, 20, 34, 13, 13, 13, 16, 13, 13, 14, 14, 13, 12, 40], 1):
    ws.column_dimensions[get_column_letter(c)].width = w

data = []
for x in smoke:
    data.append([x['tag'].replace('SMOKE_musq2x4_', 'smoke '), ENGINE[x['case']], SCN.get(x['scenario'], x['scenario']),
                 'pass' if x['ok'] == 'True' else 'FAIL', x['why']])
for sc in ORDER:
    for case in ENGINE:
        for x in by.get((sc, case), []):
            data.append([f"run {x['tag'][-1]}", ENGINE[case], SCN[sc], 'pass' if x['ok'] == 'True' else 'FAIL', x['why']])
r = table(ws, 3, "1. The scenarios' expectations (run card), run by run; the smokes of the three code versions first",
          ['Run', 'Case', 'Scenario', 'Verdict', 'Not met because'], data)

data = []
for sc in ORDER:
    for case in ENGINE:
        for x in by.get((sc, case), []):
            for d in decisions(x):
                step = max([t for t, _ in RATE_STEPS[sc] if t <= d['t'] + 0.15], default=None)
                data.append([SCN[sc], ENGINE[case], f"run {x['tag'][-1]}", d['t'], d['g'], d['why'], d['act'],
                             round(d['t'] - step, 2) if step is not None else '', d['rx'], d['sent'], d['ref'],
                             d['lost'], d['burst'], d['full']])
r = table(ws, r + 3, "2. The policy's decisions (as its log gives them) and the time since the rate step before them",
          ['Scenario', 'Case', 'Run', 'Policy time (s)', 'Group', 'Seen', 'Action', 'After the rate step (s)',
           'Received (Mpps)', 'Sent', 'Refused', 'Lost at RX', 'Packets a burst', 'Full bursts (%)'], data)

data = []
for sc in ORDER:
    for case in ENGINE:
        rs = by.get((sc, case), [])
        for ph in PHASES[sc] if rs else []:
            ps = [phase_stats(x, ph) for x in rs]
            where = f"(s {ph[1]}-{ph[2] if ph[2] < 99 else 'end'})" if ph[0] == 'S' else f'(at {ph[1]} s)'
            data.append([SCN[sc], ENGINE[case], f'{ph[-1]} {where}', both([p['sent'] for p in ps]),
                         both([p['fwd'] for p in ps]), both([p['own'] for p in ps]),
                         both([p['drop'] for p in ps], '{:.0f}'), both([p['reordA'] for p in ps], '{:.0f}'),
                         both([p['reordB'] for p in ps], '{:.0f}'), both([p['p99A'] for p in ps], '{:.0f}'),
                         both([p['p99B'] for p in ps], '{:.0f}'), both([p['maxA'] for p in ps], '{:.0f}'),
                         both([p['busy0'] for p in ps])])
r = table(ws, r + 3, '3. Phase by phase (a steady phase: the windows wholly inside it; a step: the second it starts)',
          ['Scenario', 'Case', 'Phase', 'Sent (Mpps)', 'Forwarded (Mpps)', 'Of it by RSS (Mpps)',
           'Lost + refused at the DUT (packets)', 'Flow reorders A', 'Flow reorders B', 'RTT p99 A, highest window (< us)',
           'RTT p99 B, highest window (< us)', 'RTT max A (< us)', 'CPU busy, group 0 (%)'], data)


def run_loss(x):
    return int(float(x['rx_lost_whole_run'] or 0)) + int(float(x['refused_whole_run'] or 0))


data = []
for sc in ORDER:
    if sc not in SCRIPTED:
        continue
    for case in ENGINE:
        pol, scr = by.get((sc, case), []), dyn_by.get((SCRIPTED[sc], case), [])
        if not pol:
            continue
        steps_p = ['; '.join(f"{d['t']:.2f} {d['act']}" for d in decisions(x) if d['why'] != 'RSS checked') for x in pol]
        data.append([SCN[sc], ENGINE[case], both([run_loss(x) for x in pol], '{:.0f}'),
                     both([run_loss(x) for x in scr], '{:.0f}'), both([float(x['matched_pct']) for x in pol], '{:.3f}'),
                     both([float(x['matched_pct']) for x in scr], '{:.3f}'), ' | '.join(steps_p)])
r = table(ws, r + 3, "4. The policy against finding 58's scripted steps on the same timeline (whole run; the scripted steps "
          "came at fixed times, some of them after an overload by design)",
          ['Scenario', 'Case', 'Lost + refused at the DUT, policy', 'Lost + refused, scripted (finding 58)',
           'Requester matched (%), policy', 'Matched (%), scripted', "The policy's decisions"], data)

data = []
for sc in ORDER:
    for case in ENGINE:
        for x in by.get((sc, case), []):
            for e in ast.literal_eval(x['events'] or '[]'):
                data.append([SCN[sc], ENGINE[case], f"run {x['tag'][-1]}", step_text(e)])
r = table(ws, r + 3, "5. The DUT's steps, as its log reports them", ['Scenario', 'Case', 'Run', 'Step'], data)

# 6. block R: the same runs with the two refinements
data = []
for sc in ORDER:
    for case in ENGINE:
        d_rows, r_rows = by.get((sc, case), []), by_r.get((sc, case), [])
        if not r_rows:
            continue
        dec = lambda xs: ' | '.join('; '.join(f"{d['t']:.2f} {d['act']}" for d in decisions(x)  # noqa: E731
                                              if d['why'] != 'RSS checked') for x in xs)
        data.append([SCN[sc], ENGINE[case], both([1.0 if x['ok'] == 'True' else 0.0 for x in d_rows], '{:.0f}'),
                     both([1.0 if x['ok'] == 'True' else 0.0 for x in r_rows], '{:.0f}'),
                     both([run_loss(x) for x in d_rows], '{:.0f}'), both([run_loss(x) for x in r_rows], '{:.0f}'),
                     dec(r_rows), ' ; '.join(x['why'] for x in r_rows if x['why'])])
r = table(ws, r + 3, '6. Block R: the same 20 runs with the two refinements (a move decided on its first hot window, or '
          'while the load rises, takes all of the new group\'s cores; the port\'s loss is charged only to saturated '
          'groups). Verdict 1 = met, 0 = not',
          ['Scenario', 'Case', 'Met, block D', 'Met, block R', 'Lost + refused, block D', 'Lost + refused, block R',
           "Block R: the policy's decisions", 'Block R: not met because'], data)

sh = wb.create_sheet('Runs')
allr = smoke + runs + runs_r
if allr:
    cols = list(allr[0].keys())
    for x in allr:
        cols += [k for k in x if k not in cols]
    sh.append(cols)
    for x in allr:
        sh.append([(x.get(k, '') or '')[:32000] for k in cols])
    for c in sh[1]:
        c.font, c.fill = Font(bold=True), HEAD

# timelines and a native chart per scenario and case (run 1), the policy's decisions as rows under them
tl = wb.create_sheet('Timelines')
tl.column_dimensions['A'].width = 36
ch_ws = wb.create_sheet('Charts')
row, pos = 1, 1
for sc in ORDER:
    for case in ENGINE:
        for x in by.get((sc, case), []):
            L = rate_lines(x)
            tl.cell(row=row, column=1, value=f"{SCN[sc]}, {ENGINE[case]}, run {x['tag'][-1]}").font = Font(bold=True)
            refs, j = [], row + 1
            for k, lab, _mk, sym, col, dash in RATE_LINES:
                if k not in L:
                    continue
                tl.cell(row=j, column=1, value=f'{lab}: t (s)')
                tl.cell(row=j + 1, column=1, value=f'{lab}: Mpps')
                for c, (t, y) in enumerate(L[k], 2):
                    tl.cell(row=j, column=c, value=round(t, 3))
                    tl.cell(row=j + 1, column=c, value=round(y, 3))
                refs.append((j, len(L[k]), lab, sym, col, dash))
                j += 2
            tl.cell(row=j, column=1, value='Policy decisions: t (s), action')
            for c, d in enumerate(decisions(x), 2):
                tl.cell(row=j, column=c, value=f"{d['t']:.2f}: {d['act']}")
            j += 1
            if x['tag'].endswith('_1'):
                ch = ScatterChart()
                ch.title = f'{SCN[sc]}: {ENGINE[case]}, run 1'
                ch.style, ch.height, ch.width = 13, 8, 22
                ch.x_axis.title, ch.y_axis.title = 'Second of the run (t = 0 at the first packet)', 'Mpps'
                ch.x_axis.delete, ch.y_axis.delete = False, False
                for rr, n, lab, sym, col, dash in refs:
                    s = Series(Reference(tl, min_col=2, max_col=1 + n, min_row=rr + 1, max_row=rr + 1),
                               Reference(tl, min_col=2, max_col=1 + n, min_row=rr, max_row=rr), title=lab)
                    s.marker = Marker(symbol=sym, size=6)
                    s.marker.graphicalProperties.solidFill = col[1:]
                    s.marker.graphicalProperties.line.solidFill = col[1:]
                    s.graphicalProperties.line.solidFill = col[1:]
                    s.graphicalProperties.line.width = 19050
                    if dash != '-':
                        s.graphicalProperties.line.dashStyle = 'dash' if dash == '--' else 'sysDot'
                    ch.series.append(s)
                ch_ws.add_chart(ch, f'A{pos}')
                pos += 17
            row = j + 2
wb.save(XLSX)
print('wrote', XLSX)


def plot(case, out, rows_by_sc):
    scs = [sc for sc in ORDER if rows_by_sc.get(sc)]
    if not scs:
        return
    fig, axes = plt.subplots(len(scs), 3, figsize=(17, 3.4 * len(scs)), squeeze=False,
                             gridspec_kw={'width_ratios': [2.3, 1, 1]})
    for i, sc in enumerate(scs):
        x = rows_by_sc[sc]
        L = rate_lines(x)
        ax = axes[i][0]
        for k, lab, mk, _sym, col, dash in RATE_LINES:
            if k in L:
                ax.plot([t for t, _y in L[k]], [y for _t, y in L[k]], dash, marker=mk, ms=5, lw=1.5, color=col, label=lab)
        ax.set_ylabel('Mpps')
        ax.set_title(SCN[sc], fontsize=10, loc='left', pad=14)
        ax.legend(fontsize=7, frameon=False, loc='upper left', ncol=3)
        ax.set_ylim(0, max([y for p in L.values() for _t, y in p] + [1]) * 1.4)
        for f, (mk, col, nm) in enumerate((('o', '#2F6FB7', 'A'), ('s', '#E07B00', 'B'))):
            p = flow_lines(x, 'p99').get(f)
            if p:
                axes[i][1].plot([t for t, _y in p], [y for _t, y in p], '-', marker=mk, ms=5, lw=1.3, color=col,
                                label=f'flow {nm}')
            p = flow_lines(x, 'reord').get(f)
            if p:
                axes[i][2].plot([t for t, _y in p], [max(y, 0.5) for _t, y in p], '-', marker=mk, ms=5, lw=1.3,
                                color=col, label=f'flow {nm}')
        axes[i][1].set_yscale('log', base=2)
        axes[i][1].set_ylabel('RTT p99, upper bound (us)')
        axes[i][2].set_yscale('log')
        axes[i][2].set_ylim(0.35, None)
        axes[i][2].set_ylabel('Flow reorders a window')
        axes[i][2].text(0.02, 0.9, '0 drawn at 0.5', transform=axes[i][2].transAxes, fontsize=7, color='#55534E')
        decs = [d for d in decisions(x) if d['why'] != 'RSS checked']
        for a in axes[i]:
            for t, _lab in RATE_STEPS[sc]:
                a.axvline(t, color='#B8B6AF', lw=0.7, ls=':')
            for d in decs:
                a.axvline(d['t'], color='#C8553D', lw=0.9, ls='--')
            a.grid(axis='y', color='#E4E3DE', lw=0.5)
            for side in ('top', 'right'):
                a.spines[side].set_visible(False)
            a.set_xlim(0, 14.2)
        for t, lab in RATE_STEPS[sc]:
            axes[i][0].text(t, 1.0, lab, transform=axes[i][0].get_xaxis_transform(), fontsize=7, color='#55534E',
                            ha='center', va='bottom')
        for k, d in enumerate(decs):
            short = d['act'].split(':')[0].replace(' core(s)', 'c').replace(' moves there', '')[:28]
            axes[i][0].text(d['t'] + 0.08, 0.93 - 0.08 * (k % 3), short, transform=axes[i][0].get_xaxis_transform(),
                            fontsize=7, color='#C8553D', ha='left', va='top')
        axes[i][1].legend(fontsize=7, frameon=False)
    for a in axes[-1]:
        a.set_xlabel('Second of the run (t = 0 at the first packet)')
    fig.suptitle(f'{ENGINE[case]}: the policy, run 1 of each scenario; dotted = rate steps, dashed red = the '
                 "policy's decisions", fontsize=12)
    fig.tight_layout(rect=(0, 0, 1, 0.975))
    fig.savefig(os.path.join(ROOT, out), dpi=110)
    print('wrote', out)


for case, out in (('musq2x4', 'plot.png'), ('swsq2x4s', 'plot-detail.png')):
    plot(case, out, {sc: rs[0] for (sc, c), rs in by.items() if c == case and rs})
