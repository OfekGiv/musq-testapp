#!/usr/bin/env python3
"""Workbook and plots of the dynamic-traffic campaign, 2026-11-24: docs/results/elastic-dyn-2026-11-24.xlsx,
plot.png (mu_sq) and plot-detail.png (sw-sq). Plain values, native charts on those cells.
Reads runs-SMOKE.csv and runs-D.csv (dyn.py). Every point is one measurement window (about 1 s) of the DUT or the
requester, placed at its centre on the schedule's clock (t = 0 at the first packet; dyn.py's align)."""
import ast
import csv
import os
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
XLSX = os.path.join(os.path.dirname(ROOT), 'elastic-dyn-2026-11-24.xlsx')
HEAD = PatternFill('solid', fgColor='E8E8E4')
ENGINE = {'musq2x4': 'mu_sq 2 x 4', 'swsq2x4s': 'sw-sq 2 x 4 (stride)'}
SCN = {'q': 'check: one flow of 55 Mpps in RSS mode',
       'cj': 'a core joins a loaded group (ahead of overload)',
       'cjl': 'a core joins an overloaded group',
       'mig': 'a second flow joins, shares the ring, migrates',
       'rssf': 'one flow outgrows its ring, falls back to RSS (fast gate)',
       'rsss': 'one flow outgrows its ring, falls back to RSS (strict gate)'}
ORDER = ('cj', 'cjl', 'mig', 'rssf', 'rsss')
EVENTS = {'q': [(1, 'to RSS'), (2, 'A 55')],
          'cj': [(3, 'A 16'), (5, '1>2 cores'), (7, 'A 30'), (9, '2>4 cores'), (11, 'A 38')],
          'cjl': [(3, 'A 28'), (6, '1>2 cores'), (8, 'align')],
          'mig': [(3, 'B joins'), (6, 'g1 on'), (7, 'B moves'), (9, 'relearn'), (11, 'A,B 30')],
          'rssf': [(3, 'A 55'), (5, 'to RSS'), (9, 'A 30'), (11, 'to ring')],
          'rsss': [(3, 'A 55'), (5, 'to RSS'), (9, 'A 30'), (11, 'to ring')]}
# phases of the summary. ('S', a, b, name): a steady phase, the windows (about 1 s) that lie wholly inside [a, b]
# (0.05 s of slack; b = 99 is the end of the traffic), as the run's own criteria use them: nothing of a step leaks
# in, and a DUT cell stays empty where no DUT window fits. ('E', t, name): a step, the requester's window of the
# second [t, t + 1) and the DUT windows that overlap that second (they can hold up to a second either side).
PHASES = {'q': [('S', 0, 2, 'A 20 (RSS from 1 s)'), ('S', 2, 99, 'A 55 in RSS mode')],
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
                   ('S', 12, 99, 'A 30 on the ring')]}
PHASES['rsss'] = PHASES['rssf']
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
    return 2 if r['scenario'] == 'mig' else 1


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


smoke, runs = rows_of('runs-SMOKE.csv'), rows_of('runs-D.csv')
by = defaultdict(list)
for r in runs:
    by[(r['scenario'], r['case'])].append(r)
for k in by:
    by[k].sort(key=lambda r: r['tag'])

wb = Workbook()
ws = wb.active
ws.title = 'Summary'
ws.merge_cells('A1:N1')
ws['A1'] = ('Dynamic traffic against the elastic layout, 2026-11-24: flows start, grow and join on the requester\'s '
            'rate schedule (--rps-steps) while the DUT\'s groups take cores, move a flow to another ring and fall '
            'back to RSS at scripted times (--reconf). danger51 = DUT, two groups of 4 lanes on 8 cores, esp_rr with '
            '64 hash buckets, the NIC strips ESP and the rings read the SN from the destination MAC; danger50 = '
            'requester, NIC ESP, A = 1.1.1.1 and B = 1.1.1.2 each one SA carrying 256 source ports, 162 B on the wire, '
            'every response matched and checked per (lcore, port). Times on the schedule\'s clock (t = 0 at the first '
            'packet; the traffic ends about 0.9 s before T). A steady phase counts the measurement windows (about 1 s) '
            'that lie wholly inside it, as the criteria did; an empty DUT cell means no DUT window fits. A step\'s row '
            'is the requester\'s window of that second and the DUT windows that overlap it (up to a second either '
            'side). Two runs per cell, "run 1 / run 2". Every number is measured.')
ws['A1'].alignment = Alignment(wrap_text=True, vertical='top')
ws['A1'].font = Font(bold=True)
ws.row_dimensions[1].height = 105
for c, w in enumerate([34, 20, 32, 13, 13, 13, 16, 13, 13, 14, 14, 13, 12, 40], 1):
    ws.column_dimensions[get_column_letter(c)].width = w

data = []
for x in smoke:
    data.append(['smoke', ENGINE[x['case']], SCN[x['scenario']], 'pass' if x['ok'] == 'True' else 'FAIL', x['why']])
for sc in ORDER:
    for case in ENGINE:
        for x in by.get((sc, case), []):
            data.append([f"run {x['tag'][-1]}", ENGINE[case], SCN[sc], 'pass' if x['ok'] == 'True' else 'FAIL', x['why']])
r = table(ws, 3, "1. The scenarios' own criteria (run card), run by run", ['Run', 'Case', 'Scenario', 'Verdict',
                                                                          'Not met because'], data)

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
r = table(ws, r + 3, '2. Phase by phase', ['Scenario', 'Case', 'Phase', 'Sent (Mpps)', 'Forwarded (Mpps)',
                                            'Of it by RSS (Mpps)', 'Lost + refused at the DUT (packets)',
                                            'Flow reorders A', 'Flow reorders B', 'RTT p99 A, highest window (< us)',
                                            'RTT p99 B, highest window (< us)', 'RTT max A (< us)',
                                            'CPU busy, group 0 (%)'], data)

data = []
for sc in ORDER:
    for case in ENGINE:
        for x in by.get((sc, case), []):
            for e in ast.literal_eval(x['events'] or '[]'):
                data.append([SCN[sc], ENGINE[case], f"run {x['tag'][-1]}", step_text(e)])
r = table(ws, r + 3, "3. The DUT's steps, as its log reports them", ['Scenario', 'Case', 'Run', 'Step'], data)

# timelines: one block per run (time row + series rows), and a native scatter chart (lines) per scenario and case
tl = wb.create_sheet('Timelines')
tl.column_dimensions['A'].width = 36
ch_ws = wb.create_sheet('Charts')
row, pos = 1, 1
for sc in ORDER:
    for case in ENGINE:
        for x in by.get((sc, case), []):
            L = rate_lines(x)
            tl.cell(row=row, column=1, value=f"{SCN[sc]}, {ENGINE[case]}, run {x['tag'][-1]}").font = Font(bold=True)
            refs = []
            j = row + 1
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
            for f, nm in ((0, 'A'), (1, 'B')):
                for what, lab in (('p99', f'RTT p99 {nm} (< us)'), ('reord', f'Flow reorders {nm}')):
                    pts = flow_lines(x, what).get(f)
                    if not pts:
                        continue
                    tl.cell(row=j, column=1, value=f'{lab}: t (s)')
                    tl.cell(row=j + 1, column=1, value=lab)
                    for c, (t, y) in enumerate(pts, 2):
                        tl.cell(row=j, column=c, value=round(t, 3))
                        tl.cell(row=j + 1, column=c, value=y)
                    j += 2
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

sh = wb.create_sheet('Runs')
allr = smoke + runs
if allr:
    cols = list(allr[0].keys())
    for x in allr:
        cols += [k for k in x if k not in cols]
    sh.append(cols)
    for x in allr:
        sh.append([(x.get(k, '') or '')[:32000] for k in cols])
    for c in sh[1]:
        c.font, c.fill = Font(bold=True), HEAD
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
                ax.plot([t for t, _y in L[k]], [y for _t, y in L[k]], dash, marker=mk, ms=5, lw=1.5, color=col,
                        label=lab)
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
        for a in axes[i]:
            for t, _lab in EVENTS[sc]:
                a.axvline(t, color='#898781', lw=0.7, ls=':')
            a.grid(axis='y', color='#E4E3DE', lw=0.5)
            for side in ('top', 'right'):
                a.spines[side].set_visible(False)
            a.set_xlim(0, 14.2)
        for t, lab in EVENTS[sc]:
            axes[i][0].text(t, 1.0, lab, transform=axes[i][0].get_xaxis_transform(), fontsize=7, color='#55534E',
                            ha='center', va='bottom')
        axes[i][1].legend(fontsize=7, frameon=False)
    for a in axes[-1]:
        a.set_xlabel('Second of the run (t = 0 at the first packet)')
    fig.suptitle(f'{ENGINE[case]}: dynamic traffic, run 1 of each scenario; one point per measurement window, '
                 'dotted lines = the steps', fontsize=12)
    fig.tight_layout(rect=(0, 0, 1, 0.975))
    fig.savefig(os.path.join(ROOT, out), dpi=110)
    print('wrote', out)


for case, out in (('musq2x4', 'plot.png'), ('swsq2x4s', 'plot-detail.png')):
    first = {sc: rs[0] for (sc, c), rs in by.items() if c == case and rs}
    plot(case, out, first)
