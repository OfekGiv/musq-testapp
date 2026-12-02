#!/usr/bin/env python3
"""Workbook and plots of M12, 2026-11-25: docs/results/elastic-m12-2026-11-25.xlsx, plot.png (mu_sq, run 1 of
each scenario), plot-detail.png (sw-sq), plot-repeat.png (the spread over the 5 runs), and data.json (what the
results page draws). Plain values, native charts on those cells. The helpers are those of findings 58 and 59
(../../elastic-dyn-2026-11-24/harness/build_xlsx.py, ../../elastic-policy-2026-11-24/harness/build_xlsx.py).
Reads runs-SMOKE.csv, runs-M.csv and runs-X.csv (m12.py), and for the comparison finding 58's runs-D.csv and
finding 59's runs-R.csv (the policy's final code, the one this campaign ran). Every point is one measurement window
(about 1 s) of the DUT or the requester, placed at its centre on the schedule's clock (t = 0 at the first packet)."""
import ast
import csv
import json
import os
import re
import statistics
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
RESULTS = os.path.dirname(ROOT)
XLSX = os.path.join(RESULTS, 'elastic-m12-2026-11-25.xlsx')
F58 = os.path.join(RESULTS, 'elastic-dyn-2026-11-24', 'runs-D.csv')
F59 = os.path.join(RESULTS, 'elastic-policy-2026-11-24', 'runs-R.csv')
HEAD = PatternFill('solid', fgColor='E8E8E4')
ENGINE = {'musq2x4': 'mu_sq 2 x 4', 'swsq2x4s': 'sw-sq 2 x 4 (stride)'}
SCN = {'cj': 'a core joins a loaded group (scripted)',
       'cjl': 'a core joins an overloaded group (scripted)',
       'mig': 'a second flow joins, shares the ring, migrates (scripted)',
       'rssf': 'one flow outgrows its ring, to RSS, fast gate (scripted)',
       'rsss': 'one flow outgrows its ring, to RSS, strict gate (scripted)',
       'cl': 'NEW: cores leave under load (scripted)',
       'back': 'NEW: a flow migrates and comes back, its group goes off (scripted)',
       'mload': 'NEW: a flow moves into a loaded ring (scripted)',
       'pcj': 'a core joins a loaded group (policy)',
       'pcjl': 'a core joins an overloaded group (policy)',
       'pmig': 'a second flow joins, shares the ring, migrates (policy)',
       'prss': 'one flow outgrows its ring, to RSS (policy)',
       'pcalm': 'calm: nothing to do (policy)'}
ORDER = tuple(SCN)
POLICY = ('pcj', 'pcjl', 'pmig', 'prss', 'pcalm')
TWO = ('mig', 'pmig', 'back', 'mload')
SCRIPTED_OF = {'pcj': 'cj', 'pcjl': 'cjl', 'pmig': 'mig', 'prss': 'rssf'}
# rate steps and scripted steps (dotted lines in the plots)
EVENTS = {'cj': [(3, 'A 16'), (5, '1>2 cores'), (7, 'A 30'), (9, '2>4 cores'), (11, 'A 38')],
          'cjl': [(3, 'A 28'), (6, '1>2 cores'), (8, 'align')],
          'mig': [(3, 'B joins'), (6, 'g1 on'), (7, 'B moves'), (9, 'relearn'), (11, 'A,B 30')],
          'rssf': [(3, 'A 55'), (5, 'to RSS'), (9, 'A 30'), (11, 'to ring')],
          'rsss': [(3, 'A 55'), (5, 'to RSS'), (9, 'A 30'), (11, 'to ring')],
          'cl': [(3, 'A 20'), (5, '4>2 cores'), (7, 'A 10'), (9, '2>1 core')],
          'back': [(2, 'g1 on'), (3, 'B to g1'), (5, 'relearn'), (8, 'A,B 10'), (9, 'B back'), (11, 'g1 off')],
          'mload': [(2, 'A 26'), (4, 'B into g0')],
          'pcj': [(3, 'A 16'), (7, 'A 30'), (11, 'A 38')], 'pcjl': [(3, 'A 28')],
          'pmig': [(3, 'B joins'), (11, 'A,B 30')], 'prss': [(3, 'A 55'), (9, 'A 30')], 'pcalm': [(2, 'A 30')]}
RATE_STEPS = {'pcj': [3, 7, 11], 'pcjl': [3], 'pmig': [3, 11], 'prss': [3, 9], 'pcalm': [2]}
PHASES = {
    'cj': [('S', 0, 3, 'A 10, 1 core'), ('S', 3, 5, 'A 16, 1 core'), ('E', 5, 'step: 1 > 2 cores (A 16)'),
           ('S', 6, 7, 'A 16, 2 cores'), ('S', 7, 9, 'A 30, 2 cores'), ('E', 9, 'step: 2 > 4 cores (A 30)'),
           ('S', 10, 11, 'A 30, 4 cores'), ('S', 11, 99, 'A 38, 4 cores')],
    'cjl': [('S', 0, 3, 'A 10, 1 core'), ('S', 3, 6, 'A 28, 1 core: overload'), ('E', 6, 'step: 1 > 2 cores'),
            ('S', 7, 8, 'A 28, 2 cores'), ('E', 8, 'step: align'), ('S', 9, 99, 'A 28, 2 cores, aligned')],
    'mig': [('S', 0, 3, 'A 18 alone'), ('S', 3, 6, 'A 18 + B 18 on ring 0'), ('E', 6, 'step: group 1 on'),
            ('E', 7, 'step: B moves to ring 1'), ('S', 8, 9, 'B on ring 1, ring 0 by fill count'),
            ('E', 9, 'step: ring 0 relearns'), ('S', 10, 11, 'both rings in step'), ('S', 11, 99, 'A 30 + B 30')],
    'rssf': [('S', 0, 3, 'A 30 on the ring'), ('S', 3, 5, 'A 55 on the ring: overload'), ('E', 5, 'step: to RSS'),
             ('S', 6, 9, 'A 55 in RSS mode'), ('S', 9, 11, 'A 30 in RSS mode'), ('E', 11, 'step: to the ring'),
             ('S', 12, 99, 'A 30 on the ring')],
    'cl': [('S', 0, 3, 'A 30, 4 cores'), ('S', 3, 5, 'A 20, 4 cores'), ('E', 5, 'step: 4 > 2 cores (A 20)'),
           ('S', 6, 7, 'A 20, 2 cores'), ('S', 7, 9, 'A 10, 2 cores'), ('E', 9, 'step: 2 > 1 core (A 10)'),
           ('S', 10, 99, 'A 10, 1 core')],
    'back': [('S', 0, 2, 'A 18 + B 18 on ring 0'), ('E', 2, 'step: group 1 on'), ('E', 3, 'step: B moves to ring 1'),
             ('S', 4, 5, 'B on ring 1, ring 0 by fill count'), ('E', 5, 'step: ring 0 relearns'),
             ('S', 6, 8, 'each flow on its own ring'), ('S', 8, 9, 'both 10, own rings'),
             ('E', 9, 'step: B back to ring 0'), ('S', 10, 11, 'both on ring 0'), ('E', 11, 'step: group 1 off'),
             ('S', 12, 99, 'both on ring 0, group 1 off')],
    'mload': [('S', 0, 2, 'A 20 on ring 0, B 10 on ring 1'), ('S', 2, 4, 'A 26 + B 10, own rings'),
              ('E', 4, 'step: B moves into ring 0'), ('S', 5, 99, 'A 26 + B 10, both on ring 0')],
    'pcj': [('S', 0, 3, 'A 10, 1 core'), ('E', 3, 'A to 16 (the step)'), ('S', 4, 7, 'A 16'),
            ('E', 7, 'A to 30 (the step)'), ('S', 8, 11, 'A 30'), ('S', 11, 99, 'A 38')],
    'pcjl': [('S', 0, 3, 'A 10, 1 core'), ('E', 3, 'A to 28 (the step)'), ('S', 4, 99, 'A 28')],
    'pmig': [('S', 0, 3, 'A 18 alone'), ('S', 3, 11, 'A 18 + B 18 on ring 0'), ('E', 11, 'both to 30 (the step)'),
             ('S', 12, 99, 'A 30 + B 30')],
    'prss': [('S', 0, 3, 'A 30 on the ring'), ('E', 3, 'A to 55 (the step)'), ('S', 4, 9, 'A 55'),
             ('S', 9, 99, 'A 30')],
    'pcalm': [('S', 0, 2, 'A 20'), ('S', 2, 99, 'A 30')]}
PHASES['rsss'] = PHASES['rssf']
# the rate panel: (key, label, matplotlib marker, Excel symbol, colour, dash)
RATE_LINES = [('sent0', 'A sent (requester)', 'o', 'circle', '#2A78D6', '--'),
              ('sent1', 'B sent (requester)', 's', 'square', '#EB6834', '--'),
              ('ring0', 'forwarded by ring 0', '^', 'triangle', '#1F5FAF', '-'),
              ('ring1', 'forwarded by ring 1', 'D', 'diamond', '#C8553D', '-'),
              ('own0', 'forwarded by RSS (group 0)', 'v', 'x', '#1BAF7A', '-'),
              ('drop', 'lost + refused at the DUT', 'X', 'star', '#55534E', ':')]


def rows_of(path):
    path = path if os.path.isabs(path) else os.path.join(ROOT, path)
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


def wins(r, k):
    """A run's windows (start, end, counts); a window shorter than half a second (the first one, clipped at the
    first packet, or the last partial one) is left out: its rate is not meaningful."""
    return [w for w in ast.literal_eval(r.get(k) or '[]') if w[1] - w[0] >= 0.5]


def nflows(r):
    return 2 if r['scenario'] in TWO else 1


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
    top = lambda xs: max([x for x in xs if x is not None], default=None)  # noqa: E731
    used, idle = sd('used0'), sd('idle0')
    return dict(sent=sum(sr(f'req_sent{f}') for f in range(nf)) / T_r / 1e6 if T_r else None,
                fwd=(sd('fwd0') + sd('fwd1')) / T_d / 1e6 if T_d else None,
                own=sd('own0') / T_d / 1e6 if T_d else None,
                drop=(sd('lost') + sd('ref0') + sd('ref1')) if dw else None,
                reordA=sr('flow_reorders0') if rw else None, reordB=sr('flow_reorders1') if rw and nf > 1 else None,
                p99A=top(p99[0]), p99B=top(p99[1]) if nf > 1 else None,
                busy0=100 * used / (used + idle) if used + idle else None)


def table(ws, r0, title, hdr, data, note=None):
    ws.cell(row=r0, column=1, value=title).font = Font(bold=True, size=12)
    if note:
        ws.cell(row=r0 + 1, column=1, value=note).alignment = Alignment(wrap_text=False)
        r0 += 1
    for c, h in enumerate(hdr, 1):
        x = ws.cell(row=r0 + 1, column=c, value=h)
        x.font, x.fill, x.alignment = Font(bold=True), HEAD, Alignment(wrap_text=True, vertical='top')
    for i, row in enumerate(data, 2):
        for c, v in enumerate(row, 1):
            ws.cell(row=r0 + i, column=c, value=v)
    return r0 + 1 + len(data)


def spread(vals, fmt='{:.1f}'):
    """'median [min-max]' of the runs' values; one value as it is; '' when none."""
    xs = [v for v in vals if v is not None]
    if not xs:
        return ''
    if len(xs) == 1 or min(xs) == max(xs):
        return fmt.format(xs[0]) + (f' (all {len(xs)})' if len(xs) > 1 else '')
    return f'{fmt.format(statistics.median(xs))} [{fmt.format(min(xs))}-{fmt.format(max(xs))}]'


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


def step_name(e):
    k = e['kind']
    if k == 'cores':
        return f"group {e['g']}: {e['frm']} > {e['to']} cores"
    if k == 'move':
        return f"move to group {e['to']}" + (' (a fed ring)' if e['new_ring'].startswith('already fed') else ' (a new ring)')
    if k == 'align':
        return 'relearn' if e['relearn'] else 'align'
    return 'to RSS' if k == 'to_rss' else 'back to the ring'


def step_numbers(e):
    """The step's times (us) and its state, as a dict of named numbers."""
    k = e['kind']
    if k == 'cores':
        return {'hand-over (us)': e['us'], 'longest lane (us)': e['longest_us']}
    if k == 'move':
        d = re.search(r'drained ([\d.]+) us', e['old_ring'])
        held = re.search(r'held ([\d.]+) us', e['new_ring'])
        out = {'NIC update (us)': e['nic_us'], 'step (us)': e['step_us']}
        if d:
            out['old ring drained (us)'] = float(d[1])
        if held:
            out['new ring held (us)'] = float(held[1])
        return out
    if k == 'align':
        return {'align (us)': e['us'], 'empty slots': e['pad']}
    if k == 'to_rss':
        out = {'NIC update (us)': e['nic_us'], 'step (us)': e['step_us']}
        if e['drain_us'] is not None:
            out['ring drained (us)'] = e['drain_us']
        return out
    out = {'NIC update (us)': e['nic_us'], 'held (us)': e['held_us']}
    if e['own_us'] is not None:
        out['own queues empty (us)'] = e['own_us']
    return out


RE_DEC = re.compile(r'elastic policy: ([\d.]+) s: group (\d) (.*?) \(rx ([\d.]+), sent ([\d.]+), refused ([\d.]+), lost '
                    r'([\d.]+) Mpps, ([\d.]+) pkts a burst, (\d+) % full\): (.*)')


def decisions(r, root=ROOT):
    path = os.path.join(root, 'raw', f"dut_{r['tag']}.log")
    if not os.path.exists(path):
        return []
    return [dict(t=float(m[1]), g=int(m[2]), why=m[3], rx=float(m[4]), sent=float(m[5]), ref=float(m[6]),
                 lost=float(m[7]), burst=float(m[8]), full=int(m[9]), act=m[10].strip())
            for m in RE_DEC.finditer(open(path, errors='replace').read())]


def real_decisions(r, root=ROOT):
    return [d for d in decisions(r, root) if d['why'] != 'RSS checked' and not d['act'].startswith('stays')]


def run_loss(x):
    return int(float(x['rx_lost_whole_run'] or 0)) + int(float(x['refused_whole_run'] or 0))


def ok(x):
    return x['ok'] in ('True', True)


def run_no(x):
    return int(x['tag'].rsplit('_', 1)[1])


smoke, runs, reruns = rows_of('runs-SMOKE.csv'), rows_of('runs-M.csv'), rows_of('runs-X.csv')
by = defaultdict(list)
for r in runs:
    by[(r['scenario'], r['case'])].append(r)
for k in by:
    by[k].sort(key=run_no)
by_x = defaultdict(list)
for r in reruns:
    by_x[(r['scenario'], r['case'])].append(r)
old = defaultdict(list)   # findings 58 (scripted) and 59 (policy, block R)
for r in rows_of(F58) + rows_of(F59):
    old[(r['scenario'], r['case'])].append(r)

wb = Workbook()
ws = wb.active
ws.title = 'Summary'
ws.merge_cells('A1:N1')
ws['A1'] = ("M12, 2026-11-25: the elastic layout's run-time steps under changing traffic, 5 runs a scenario, on the "
            "paper's build (MUSQ_BUILD=o3el: prom-dpdk elastic-layout da25c743db, musq-testapp a4115cf). danger51 = "
            "DUT, two groups of 4 lanes on 8 cores, esp_rr with 64 hash buckets, the NIC strips ESP and the rings read "
            "the SN from the MAC, recovery on (guard 10 ms, idle pad 300 us); danger50 = requester, NIC ESP, A = 1.1.1.1 "
            "and B = 1.1.1.2 each one SA of 256 connections, 162 B. Scripted steps (--reconf) at fixed times, or the "
            "policy (--el-policy). Times on the schedule's clock (t = 0 at the first packet). Cells over runs: median "
            "[min-max]. Every number is measured.")
ws['A1'].alignment = Alignment(wrap_text=True, vertical='top')
ws['A1'].font = Font(bold=True)
ws.row_dimensions[1].height = 92
for c, w in enumerate([44, 20, 34, 16, 16, 16, 18, 16, 16, 16, 16, 14, 40], 1):
    ws.column_dimensions[get_column_letter(c)].width = w

# 1. verdicts
data = []
for sc in ORDER:
    for case in ENGINE:
        rs, xs, os_ = by.get((sc, case), []), by_x.get((sc, case), []), old.get((sc, case), [])
        if not rs:
            continue
        why = sorted({re.sub(r'\d[\d,.]*', '#', w.strip()) for x in rs if not ok(x) for w in x['why'].split(';')})
        data.append([SCN[sc], ENGINE[case], f'{sum(ok(x) for x in rs)} of {len(rs)}',
                     f'{sum(ok(x) for x in xs)} of {len(xs)}' if xs else '',
                     f'{sum(ok(x) for x in os_)} of {len(os_)}' if os_ else 'new',
                     spread([run_loss(x) for x in rs], '{:.0f}'), spread([float(x['matched_pct']) for x in rs], '{:.3f}'),
                     '; '.join(why)[:900]])
r = table(ws, 3, "1. The scenarios' criteria (run card), 5 runs a cell",
          ['Scenario', 'Case', 'Met, M12', 'Met, rerun once (isolated failures)', 'Met, findings 58 / 59',
           'Lost + refused at the DUT, whole run (packets)', 'Requester matched (%)', 'Not met because (numbers as #)'],
          data)
r_smoke = r
data = [[x['tag'], ENGINE[x['case']], SCN[x['scenario']], 'pass' if ok(x) else 'FAIL', x['why']] for x in smoke]
r = table(ws, r + 3, '2. The smoke', ['Run', 'Case', 'Scenario', 'Verdict', 'Not met because'], data)

# 3. step times
data = []
for sc in ORDER:
    if sc in POLICY:
        continue
    for case in ENGINE:
        rs = by.get((sc, case), [])
        evs = [ast.literal_eval(x['events'] or '[]') for x in rs]
        if not evs:
            continue
        n = max(len(e) for e in evs)
        for i in range(n):
            es = [e[i] for e in evs if len(e) > i]
            names = sorted({step_name(e) for e in es})
            nums = defaultdict(list)
            for e in es:
                for k, v in step_numbers(e).items():
                    nums[k].append(v)
            state = sorted({e.get('in_step', '') for e in es if e.get('in_step')})
            data.append([SCN[sc], ENGINE[case], ' | '.join(names), len(es),
                         '; '.join(f'{k} {spread(v)}' for k, v in nums.items()),
                         ', '.join(state)])
r = table(ws, r + 3, "3. The scripted steps, as the DUT's log reports them (median [min-max] over the runs)",
          ['Scenario', 'Case', 'Step', 'Runs', 'Times', 'Lanes in step (new or aligned ring)'], data)

# 4. phases
data = []
for sc in ORDER:
    for case in ENGINE:
        rs = by.get((sc, case), [])
        for ph in PHASES[sc] if rs else []:
            ps = [phase_stats(x, ph) for x in rs]
            where = f"(s {ph[1]}-{ph[2] if ph[2] < 99 else 'end'})" if ph[0] == 'S' else f'(at {ph[1]} s)'
            g = lambda k, f='{:.1f}': spread([p[k] for p in ps], f)  # noqa: E731
            data.append([SCN[sc], ENGINE[case], f'{ph[-1]} {where}', g('sent'), g('fwd'), g('own'),
                         g('drop', '{:.0f}'), g('reordA', '{:.0f}'), g('reordB', '{:.0f}'), g('p99A', '{:.0f}'),
                         g('p99B', '{:.0f}'), g('busy0')])
r = table(ws, r + 3, '4. Phase by phase (a steady phase: the windows wholly inside it; a step: the second it starts); '
          'median [min-max] over the runs',
          ['Scenario', 'Case', 'Phase', 'Sent (Mpps)', 'Forwarded (Mpps)', 'Of it by RSS (Mpps)',
           'Lost + refused at the DUT (packets)', 'Flow reorders A', 'Flow reorders B',
           'RTT p99 A, highest window (< us)', 'RTT p99 B, highest window (< us)', 'CPU busy, group 0 (%)'], data)

# 5. the policy's decisions
data = []
for sc in POLICY:
    for case in ENGINE:
        rs = by.get((sc, case), [])
        if not rs:
            continue
        kinds = defaultdict(list)
        for x in rs:
            for d in real_decisions(x):
                step = max([t for t in RATE_STEPS[sc] if t <= d['t'] + 0.15], default=None)
                kinds[re.sub(r'\d+(\.\d+)?', '#', d['act'].split(':')[0])[:60]].append(
                    round(d['t'] - step, 2) if step is not None else None)
        data.append([SCN[sc], ENGINE[case], spread([len(real_decisions(x)) for x in rs], '{:.0f}'),
                     '; '.join(f'{k}: {len(v)}x, {spread(v, "{:.2f}")} s after the rate step' for k, v in kinds.items()) or 'none',
                     ' | '.join('; '.join(f"{d['t']:.2f} {d['act'][:70]}" for d in real_decisions(x)) for x in rs)[:2000]])
r = table(ws, r + 3, "5. The policy's decisions: how many a run, and when after the rate step before them",
          ['Scenario', 'Case', 'Decisions a run', 'Kinds (# = a number in the action)', 'Every run (policy time: action)'],
          data)

# 6. policy against scripted, and against findings 58 / 59
data = []
for sc in POLICY:
    if sc not in SCRIPTED_OF:
        continue
    for case in ENGINE:
        p, s = by.get((sc, case), []), by.get((SCRIPTED_OF[sc], case), [])
        if not p:
            continue
        data.append([SCN[sc], ENGINE[case], spread([run_loss(x) for x in p], '{:.0f}'),
                     spread([run_loss(x) for x in s], '{:.0f}'),
                     spread([run_loss(x) for x in old.get((sc, case), [])], '{:.0f}'),
                     spread([run_loss(x) for x in old.get((SCRIPTED_OF[sc], case), [])], '{:.0f}')])
r = table(ws, r + 3, "6. Lost + refused at the DUT over the whole run: the policy against the scripted steps of the same "
          "timeline (the scripted ones step at fixed times, some after an overload by design)",
          ['Scenario', 'Case', 'Policy, M12', 'Scripted, M12', 'Policy, finding 59 (block R)', 'Scripted, finding 58'],
          data)

# 7. every step of every run
data = []
for sc in ORDER:
    for case in ENGINE:
        for x in by.get((sc, case), []):
            for e in ast.literal_eval(x['events'] or '[]'):
                data.append([SCN[sc], ENGINE[case], f'run {run_no(x)}', step_text(e)])
r = table(ws, r + 3, "7. The DUT's steps, every run", ['Scenario', 'Case', 'Run', 'Step'], data)

sh = wb.create_sheet('Runs')
allr = smoke + runs + reruns
if allr:
    cols = list(allr[0].keys())
    for x in allr:
        cols += [k for k in x if k not in cols]
    sh.append(cols)
    for x in allr:
        sh.append([(x.get(k, '') or '')[:32000] for k in cols])
    for c in sh[1]:
        c.font, c.fill = Font(bold=True), HEAD

tl = wb.create_sheet('Timelines')
tl.column_dimensions['A'].width = 36
ch_ws = wb.create_sheet('Charts')
row, pos = 1, 1
for sc in ORDER:
    for case in ENGINE:
        for x in by.get((sc, case), []):
            L = rate_lines(x)
            tl.cell(row=row, column=1, value=f"{SCN[sc]}, {ENGINE[case]}, run {run_no(x)}").font = Font(bold=True)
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
            if sc in POLICY:
                tl.cell(row=j, column=1, value='Policy decisions: t (s), action')
                for c, d in enumerate(real_decisions(x), 2):
                    tl.cell(row=j, column=c, value=f"{d['t']:.2f}: {d['act']}")
                j += 1
            if run_no(x) == 1:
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


def plot(case, out):
    scs = [sc for sc in ORDER if by.get((sc, case))]
    if not scs:
        return
    cols = 2
    rows = (len(scs) + cols - 1) // cols
    fig, axes = plt.subplots(rows, cols, figsize=(17, 3.3 * rows), squeeze=False)
    for i, sc in enumerate(scs):
        x = by[(sc, case)][0]
        ax = axes[i // cols][i % cols]
        L = rate_lines(x)
        for k, lab, mk, _sym, col, dash in RATE_LINES:
            if k in L:
                ax.plot([t for t, _y in L[k]], [y for _t, y in L[k]], dash, marker=mk, ms=5, lw=1.5, color=col, label=lab)
        ax.set_ylabel('Mpps')
        ax.set_title(SCN[sc], fontsize=10, loc='left', pad=14)
        ax.set_ylim(0, max([y for p in L.values() for _t, y in p] + [1]) * 1.45)
        for t, lab in EVENTS[sc]:
            ax.axvline(t, color='#B8B6AF', lw=0.7, ls=':')
            ax.text(t, 1.0, lab, transform=ax.get_xaxis_transform(), fontsize=7, color='#55534E', ha='center', va='bottom')
        for k, d in enumerate(real_decisions(x)):
            ax.axvline(d['t'], color='#C8553D', lw=0.9, ls='--')
            short = d['act'].split(':')[0].replace(' core(s)', 'c').replace(' moves there', '')[:28]
            ax.text(d['t'] + 0.08, 0.93 - 0.08 * (k % 3), short, transform=ax.get_xaxis_transform(), fontsize=7,
                    color='#C8553D', ha='left', va='top')
        ax.legend(fontsize=7, frameon=False, loc='upper left', ncol=3)
        ax.grid(axis='y', color='#E4E3DE', lw=0.5)
        for side in ('top', 'right'):
            ax.spines[side].set_visible(False)
        ax.set_xlim(0, 14.2)
        ax.set_xlabel('Second of the run (t = 0 at the first packet)', fontsize=8)
    for j in range(len(scs), rows * cols):
        axes[j // cols][j % cols].set_visible(False)
    fig.suptitle(f'{ENGINE[case]}: run 1 of each scenario. Dashed = sent by the requester, solid = forwarded by the DUT; '
                 "dotted = rate steps and scripted steps, dashed red = the policy's decisions", fontsize=11)
    fig.tight_layout(rect=(0, 0, 1, 0.98))
    fig.savefig(os.path.join(ROOT, out), dpi=100)
    plt.close(fig)
    print('wrote', out)


def plot_repeat(out):
    """The spread over the 5 runs: whole-run loss per scenario, and the step times."""
    fig, axes = plt.subplots(1, 2, figsize=(17, 6.5), gridspec_kw={'width_ratios': [1.25, 1]})
    ax = axes[0]
    marks = {'musq2x4': ('o', '#2A78D6'), 'swsq2x4s': ('s', '#EB6834')}
    for ci, case in enumerate(ENGINE):
        mk, col = marks[case]
        for i, sc in enumerate(ORDER):
            rs = by.get((sc, case), [])
            ys = [max(run_loss(x), 0.7) for x in rs]
            xs = [i + (ci - 0.5) * 0.3 + (k - 2) * 0.03 for k in range(len(ys))]
            ax.scatter(xs, ys, marker=mk, s=34, color=col, edgecolor='white', linewidth=0.8,
                       label=ENGINE[case] if i == 0 else None, zorder=3)
            fails = [x for x in rs if not ok(x)]
            if fails:
                ax.text(i + (ci - 0.5) * 0.3, 3e8, f'{len(fails)}x\nnot met', fontsize=6.5, color=col, ha='center')
    ax.set_yscale('log')
    ax.set_ylim(0.5, 1e9)
    ax.set_xticks(range(len(ORDER)))
    ax.set_xticklabels(ORDER, fontsize=9)
    ax.set_ylabel('Lost + refused at the DUT, whole run (packets; 0 drawn at 0.7)')
    ax.set_title('Every run: what the DUT lost or refused (the overload phases of cjl and rss* by design)', fontsize=10,
                 loc='left')
    ax.legend(fontsize=8, frameon=False, loc='center left')
    ax.grid(axis='y', color='#E4E3DE', lw=0.5)
    ax = axes[1]
    kinds = [('cores', 'hand-over (us)', 'core step: lanes handed over'),
             ('move', 'NIC update (us)', 'bucket move: NIC update'),
             ('move', 'old ring drained (us)', 'bucket move: old ring drained'),
             ('to_rss', 'NIC update (us)', 'to RSS: NIC update'),
             ('to_rss', 'ring drained (us)', 'to RSS: ring drained'),
             ('to_ring', 'held (us)', 'back to the ring: held'),
             ('align', 'align (us)', 'align / relearn')]
    for ci, case in enumerate(ENGINE):
        mk, col = marks[case]
        for i, (kind, key, _lab) in enumerate(kinds):
            ys = []
            for sc in ORDER:
                if sc in POLICY:
                    continue
                for x in by.get((sc, case), []):
                    for e in ast.literal_eval(x['events'] or '[]'):
                        if e['kind'] == kind and key in step_numbers(e):
                            ys.append(step_numbers(e)[key])
            if ys:
                xs = [i + (ci - 0.5) * 0.3 + ((k % 9) - 4) * 0.018 for k in range(len(ys))]
                ax.scatter(xs, ys, marker=mk, s=22, color=col, edgecolor='white', linewidth=0.6, zorder=3,
                           label=ENGINE[case] if i == 0 else None)
                ax.text(i + (ci - 0.5) * 0.3, max(ys) * 1.25, f'{statistics.median(ys):.1f}', fontsize=7, color='#3D3C39',
                        ha='center')
    ax.set_yscale('log')
    ax.set_xticks(range(len(kinds)))
    ax.set_xticklabels([k[2] for k in kinds], fontsize=8, rotation=25, ha='right')
    ax.set_ylabel('us (log); label = median')
    ax.set_title('The scripted steps of every run: how long each took', fontsize=10, loc='left')
    ax.legend(fontsize=8, frameon=False, loc='upper left')
    ax.grid(axis='y', color='#E4E3DE', lw=0.5)
    for a in axes:
        for side in ('top', 'right'):
            a.spines[side].set_visible(False)
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, out), dpi=100)
    plt.close(fig)
    print('wrote', out)


plot('musq2x4', 'plot.png')
plot('swsq2x4s', 'plot-detail.png')
plot_repeat('plot-repeat.png')


def page_data():
    """What the results page draws: per scenario and case, every run's rate lines, flow reorders and RTT p99 per
    window, the steps and decisions; and per cell the verdict counts and the step numbers."""
    out = {'scenarios': [], 'cases': ENGINE}
    for sc in ORDER:
        s = {'id': sc, 'label': SCN[sc], 'events': EVENTS[sc], 'policy': sc in POLICY, 'cells': {}}
        for case in ENGINE:
            rs = by.get((sc, case), [])
            if not rs:
                continue
            cell = {'met': sum(ok(x) for x in rs), 'n': len(rs),
                    'old_met': sum(ok(x) for x in old.get((sc, case), [])), 'old_n': len(old.get((sc, case), [])),
                    'rerun_met': sum(ok(x) for x in by_x.get((sc, case), [])), 'rerun_n': len(by_x.get((sc, case), [])),
                    'why': [x['why'] for x in rs if not ok(x)], 'loss': [run_loss(x) for x in rs], 'runs': []}
            for x in rs:
                L = rate_lines(x)
                cell['runs'].append({
                    'n': run_no(x), 'ok': ok(x),
                    'lines': {k: [[round(t, 3), round(y, 3)] for t, y in p] for k, p in L.items()},
                    'reord': {str(f): [[round(t, 3), y] for t, y in p] for f, p in flow_lines(x, 'reord').items()},
                    'p99': {str(f): [[round(t, 3), y] for t, y in p] for f, p in flow_lines(x, 'p99').items()},
                    'steps': [step_text(e) for e in ast.literal_eval(x['events'] or '[]')],
                    'decisions': [[round(d['t'], 2), d['act']] for d in real_decisions(x)]})
            s['cells'][case] = cell
        out['scenarios'].append(s)
    return out


with open(os.path.join(ROOT, 'data.json'), 'w') as f:
    json.dump(page_data(), f, separators=(',', ':'))
print('wrote data.json')
