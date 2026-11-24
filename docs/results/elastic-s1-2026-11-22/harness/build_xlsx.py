#!/usr/bin/env python3
"""Workbook and plots of the S1 test (s1.py): ../../elastic-s1-2026-11-22.xlsx (Summary, Static, Fewer cores,
Hand-overs, Pool, Runs, Charts; values only, native charts), ../plot.png (what a group forwards on fewer cores than
lanes) and ../plot-detail.png (the group's busy cycles a packet, the static cost, the hand-over times).

One figure is derived here from the raw per-run CSVs and is not in the harness's rows: the group's busy cycles a
packet = the busy cycles of all its cores / the packets they received, over the run's steady windows. The harness's
cyc_per_pkt is the mean of the cores' own figures, which counts a parked core as 0."""
import csv
import os
from collections import defaultdict
from statistics import mean

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart import BarChart, Reference, ScatterChart, Series  # noqa: E402
from openpyxl.chart.label import DataLabelList  # noqa: E402
from openpyxl.chart.marker import Marker  # noqa: E402
from openpyxl.styles import Alignment, Font, PatternFill  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RAW = os.path.join(ROOT, 'raw')
XLSX = os.path.join(os.path.dirname(ROOT), 'elastic-s1-2026-11-22.xlsx')
HEAD = PatternFill('solid', fgColor='E8E8E4')
ENGINE = {'musq': 'mu_sq', 'swsq': 'stride'}
CASE = {'musq2x2': ('musq', 2, 2), 'swsq2x2s': ('swsq', 2, 2), 'musq1x4': ('musq', 1, 4), 'swsq1x4s': ('swsq', 1, 4),
        'musq1x8': ('musq', 1, 8), 'swsq1x8s': ('swsq', 1, 8)}
CORES = {'el1': 1, 'el2': 2, 'el4': 4}
EXPECT = {'up': 4, 'ud': 11, 'up8': 12, 'g2': 6}
VNAME = {'resp': 'responder_loop', 'el': 'elastic loop', 'up': '1 -> 2 -> 4 cores', 'ud': '1 -> 2 -> 4 -> 2 -> 1 -> 4 cores',
         'up8': '1 -> 2 -> 4 -> 8 cores', 'g2': 'both groups 1 -> 2 -> 1 -> 2 cores'}
# block F's lines: (lanes, cores) -> excel symbol, matplotlib marker, dash; one chart per engine, so unique in it
MARK = {(4, 1): ('circle', 'o', '-'), (4, 2): ('square', 's', '-'), (8, 1): ('triangle', '^', '--'),
        (8, 2): ('diamond', 'D', '--'), (8, 4): ('x', 'x', '--')}
SHADE = {'musq': {(4, 1): '7FB0E0', (4, 2): '1F5FAF', (8, 1): '9CC7C7', (8, 2): '2E8B8B', (8, 4): '0B3C5D'},
         'swsq': {(4, 1): 'F3B26B', (4, 2): 'E07B1A', (8, 1): 'D9A0A0', (8, 2): 'B5523B', (8, 4): '7A2E12'}}
DASH = {'--': 'dash', '-': 'solid'}


def rows(name):
    p = os.path.join(ROOT, name)
    return list(csv.DictReader(open(p))) if os.path.exists(p) else []


def n(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def cell(ws, r, c, v, bold=False, fmt=None, fill=None, wrap=False):
    x = ws.cell(row=r, column=c, value=v)
    x.font = Font(bold=bold, size=10)
    if fmt:
        x.number_format = fmt
    if fill:
        x.fill = fill
    x.alignment = Alignment(wrap_text=wrap, vertical='top')
    return x


def table(ws, r0, hdr, data, fmts=None, widths=None):
    for c, h in enumerate(hdr, 1):
        cell(ws, r0, c, h, bold=True, fill=HEAD, wrap=True)
    for i, row in enumerate(data, r0 + 1):
        for c, v in enumerate(row, 1):
            cell(ws, i, c, v, fmt=(fmts[c - 1] if fmts else None))
    if widths:
        for c, w in enumerate(widths, 1):
            ws.column_dimensions[ws.cell(row=r0, column=c).column_letter].width = w
    return r0 + len(data)


def title(ws, r, text, cols=14, height=30):
    cell(ws, r, 1, text, bold=True, wrap=True)
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=cols)
    ws.row_dimensions[r].height = height


def group_cost(tag):
    """From the run's DUT CSV, over its steady windows (offered >= 98 % of the top, first and last dropped): the
    busy cycles of all cores / the packets they received, the cores that received any, each core's busy %."""
    path = os.path.join(RAW, f'dut_{tag}.csv')
    if not os.path.exists(path):
        return None, 0, ''
    win, secs = defaultdict(lambda: defaultdict(dict)), {}
    with open(path) as f:
        for x in csv.reader(f):
            if len(x) != 11 or x[4] != '0':
                continue
            w = int(x[1])
            secs[w] = float(x[3])
            win[w][(x[5], x[6])][x[7]] = int(x[9])
    off = {w: win[w][('summary', 'port0')].get('offered_pps', 0) / secs[w] for w in win}
    top = max(off.values()) if off else 0
    plat = [w for w in sorted(win) if top and off[w] >= 0.98 * top]
    plat = plat[1:-1] if len(plat) >= 4 else plat
    cores = sorted({i for w in win for s, i in win[w] if s == 'core'}, key=lambda i: int(''.join(filter(str.isdigit, i)) or 0))
    used = pk = active = 0
    busy = []
    for c in cores:
        u = sum(win[w][('core', c)].get('cycles_used', 0) for w in plat)
        a = sum(win[w][('core', c)].get('cycles_wasted', 0) for w in plat)
        p = sum(win[w][('core', c)].get('rx_packets', 0) for w in plat)
        used += u
        pk += p
        active += p > 0
        busy.append(100 * u / (u + a) if u + a else 0)
    return (used / pk if pk else None), active, '/'.join(f'{b:.0f}' for b in busy)


def enrich(rr):
    for r in rr:
        r['grp_cyc'], r['active'], r['busy'] = group_cost(r['tag'])
    return rr


def base_of(v):
    return v[:-1] if v.endswith('r') and v[:-1] in VNAME else v


def agg(rr):
    ok = [r for r in rr if r['verdict'] == 'True']
    gc = [r['grp_cyc'] for r in rr if r['grp_cyc']]
    cyc = [n(r['cyc_per_pkt']) for r in rr]
    # 'pass' is campaign.py's strict rule: the verdict, plus in order (the requester's ESP SN check) and nothing
    # lost or refused in the whole run. 'stranded' below 0 is stray frames on the wire, not stuck packets.
    return dict(runs=len(rr), passes=len(ok), strict=sum(r['pass'] == 'True' for r in rr),
                offered=mean(n(r['offered_mpps']) for r in rr),
                fwd=mean(n(r['forwarded_mpps']) for r in rr), cpu_max=max(n(r['cpu_max']) for r in rr),
                cpu_avg=mean(n(r['cpu_avg']) for r in rr), cyc=mean(cyc), cyc_spread=max(cyc) - min(cyc),
                grp_cyc=mean(gc) if gc else None, busy=' | '.join(r['busy'] for r in rr),
                refused=mean(n(r['tx_refused_pct']) for r in rr), rxlost=mean(n(r['rx_lost_pct']) for r in rr),
                discards=sum(n(r['steady_nic_discards']) for r in rr), missed=sum(n(r['steady_rx_missed']) for r in rr),
                limit=', '.join(sorted({r['verdict_limit'] for r in rr if r['verdict_limit']})),
                reorders=max(n(r['sn_reorders']) for r in rr), reorder_pct=max(n(r['sn_reorder_pct']) for r in rr),
                stranded=max(max(n(r['stranded']), 0) for r in rr),
                rx_run=max(n(r['rx_lost_whole_run']) for r in rr), ref_run=max(n(r['refused_whole_run']) for r in rr),
                skips=max(n(r['tot_tx_skips']) for r in rr), guard=max(n(r['tot_sn_guard']) for r in rr),
                share=' | '.join(r['rx_share_per_core'] for r in rr))


def load():
    S = defaultdict(list)
    for r in enrich(rows('runs-S.csv')):
        S[(r['case'], r['variant'], r['recovery'] == 'True')].append(r)
    F = defaultdict(list)
    for r in enrich(rows('runs-F.csv')):
        F[(r['case'], r['variant'], n(r['target_mpps']))].append(r)
    H = defaultdict(list)
    for r in enrich(rows('runs-H.csv')):
        H[(r['case'], r['variant'], r['recovery'] == 'True')].append(r)
    P = enrich(rows('runs-P.csv'))
    return ({k: agg(v) for k, v in S.items()}, {k: agg(v) for k, v in F.items()}, H, P)


def f_lines(F):
    """[(engine, lanes, cores, case, variant, [rates])] in a fixed order."""
    out = []
    for kind in ('musq', 'swsq'):
        for L in (4, 8):
            for v, c in CORES.items():
                case = next(k for k, x in CASE.items() if x == (kind, 1, L))
                rates = sorted(k[2] for k in F if k[0] == case and k[1] == v)
                if rates:
                    out.append((kind, L, c, case, v, rates))
    return out


def f_summary(F):
    data = []
    for kind, L, c, case, v, rates in f_lines(F):
        both = [r for r in rates if F[(case, v, r)]['passes'] == F[(case, v, r)]['runs']]
        strict = [r for r in rates if F[(case, v, r)]['strict'] == F[(case, v, r)]['runs']]
        some = [r for r in rates if F[(case, v, r)]['passes']]
        fail = [r for r in rates if not F[(case, v, r)]['passes']]
        top = max(some) if some else None
        at = F.get((case, v, top)) if top else None
        data.append([ENGINE[kind], L, c, L // c, max(strict) if strict else None, max(both) if both else None, top,
                     min(fail) if fail else None, F[(case, v, min(fail))]['limit'] if fail else 'none up to the cap',
                     F[(case, v, rates[0])]['grp_cyc'], at['grp_cyc'] if at else None, at['cpu_max'] if at else None,
                     at['fwd'] if at else None])
    return data


def line_chart(ws, name, xcol, ycol, groups, anchor, ytitle, xtitle='Offered (Mpps)'):
    """groups: [(label, color, symbol, dash, first_row, last_row)] over the sheet's own cells."""
    ch = ScatterChart()
    ch.title, ch.style, ch.height, ch.width = name, 13, 9.5, 17
    ch.x_axis.title, ch.y_axis.title = xtitle, ytitle
    ch.x_axis.delete = ch.y_axis.delete = False
    for label, color, sym, dash, r0, r1 in groups:
        s = Series(Reference(ws, min_col=ycol, min_row=r0, max_row=r1), Reference(ws, min_col=xcol, min_row=r0, max_row=r1),
                   title=label)
        s.marker = Marker(symbol=sym, size=8)
        s.marker.graphicalProperties.solidFill = color
        s.marker.graphicalProperties.line.solidFill = color
        s.graphicalProperties.line.solidFill = color
        s.graphicalProperties.line.dashStyle = DASH[dash]
        s.graphicalProperties.line.width = 19050
        ch.series.append(s)
    ws.add_chart(ch, anchor)


def bar_chart(ws, name, ytitle, first_col, last_col, r0, r1, anchor, width=17):
    bar = BarChart()
    bar.title, bar.style, bar.height, bar.width = name, 10, 9.5, width
    bar.y_axis.title = ytitle
    bar.x_axis.delete = bar.y_axis.delete = False
    bar.add_data(Reference(ws, min_col=first_col, max_col=last_col, min_row=r0, max_row=r1), titles_from_data=True)
    bar.set_categories(Reference(ws, min_col=first_col - 1, min_row=r0 + 1, max_row=r1))
    bar.dataLabels = DataLabelList()
    bar.dataLabels.showVal = True
    ws.add_chart(bar, anchor)


S_HDR = ['Case', 'Rate (Mpps)', 'Loop', 'Recovery', 'Runs', 'Passing', 'Forwarded (Mpps)', 'CPU % (mean)',
         'CPU % (busiest core)', 'Busy cyc/pkt', 'Elastic - responder_loop', 'Between the 2 runs (cyc)',
         'Reorders (max)', 'Stuck (max)', 'RX lost in a run (max)', 'Slots skipped (max)', 'Guard trips (max)']
S_FMT = [None, '0.00', None, None, '0', '0', '0.00', '0.0', '0.0', '0.0', '0.0', '0.0', '0', '0', '0', '0', '0']
S_W = [12, 8, 15, 9, 6, 7, 10, 8, 9, 9, 10, 9, 9, 8, 10, 9, 8]


def s_rows(S):
    data = []
    for case in CASE:
        for rec in (False, True):
            base = S.get((case, 'resp', rec))
            for v in ('resp', 'el'):
                x = S.get((case, v, rec))
                if not x:
                    continue
                data.append([case, x['offered'], VNAME[v], 'on' if rec else 'off', x['runs'], x['passes'], x['fwd'],
                             x['cpu_avg'], x['cpu_max'], x['cyc'],
                             x['cyc'] - base['cyc'] if v == 'el' and base else None, x['cyc_spread'], x['reorders'],
                             x['stranded'], x['rx_run'], x['skips'], x['guard']])
    return data


H_HDR = ['Case', 'Schedule', 'Recovery', 'Rate (Mpps)', 'Run', 'Verdict', 'Hand-overs done', 'Expected', 'Failed',
         'Time min (us)', 'mean', 'p50', 'max', 'Cores at the end', 'Lanes per core at the end', 'Reorders', 'Stuck',
         'RX lost in the run', 'TX refused in the run', 'Slots skipped', 'Guard trips', "Each core's RX share (%)"]
H_FMT = [None, None, None, '0.00', '0', None, '0', '0', '0', '0.0', '0.0', '0.0', '0.0', None, None, '0', '0', '0', '0',
         '0', '0', None]


def h_rows(H):
    data = []
    for case in CASE:
        for (c, v, rec), rr in sorted(H.items(), key=lambda kv: (kv[0][1], kv[0][2])):
            if c != case:
                continue
            for i, r in enumerate(rr, 1):
                data.append([case, VNAME.get(v, v), 'on' if rec else 'off', n(r['target_mpps']), i,
                             'pass' if r['verdict'] == 'True' else 'FAIL ' + r['verdict_limit'], n(r['handovers']),
                             EXPECT.get(v), n(r['handovers_failed']), n(r['handover_min_us']), n(r['handover_mean_us']),
                             n(r['handover_p50_us']), n(r['handover_max_us']), r['cores_at_end'], r['lanes_owned_end'],
                             n(r['sn_reorders']), n(r['stranded']), n(r['rx_lost_whole_run']), n(r['refused_whole_run']),
                             n(r['tot_tx_skips']), n(r['tot_sn_guard']), r['rx_share_per_core']])
    return data


def h_summary(H):
    """Per (case, schedule, recovery): [label, p50 (mean of runs), max (worst run), done, expected, failed]."""
    out = []
    for case in CASE:
        for (c, v, rec), rr in sorted(H.items(), key=lambda kv: (kv[0][1], kv[0][2])):
            if c != case or not rr:
                continue
            out.append([f"{case} {v}{' + recovery' if rec else ''}", mean(n(r['handover_p50_us']) for r in rr),
                        max(n(r['handover_max_us']) for r in rr), sum(n(r['handovers']) for r in rr),
                        EXPECT.get(v, 0) * len(rr), sum(n(r['handovers_failed']) for r in rr),
                        max(n(r['sn_reorders']) for r in rr), max(abs(n(r['stranded'])) for r in rr),
                        max(n(r['rx_lost_whole_run']) for r in rr),
                        f"{sum(r['verdict'] == 'True' for r in rr)}/{len(rr)}"])
    return out


F_HDR = ['Engine', 'Lanes', 'Cores', 'Rate (Mpps)', 'Runs', 'Passing', 'Passing, in order, nothing lost in the run',
         'Offered (Mpps)', 'Forwarded (Mpps)', 'TX refused %', 'RX lost %', 'NIC discards (steady)', 'RX missed (steady)',
         'Limit of the failing runs', 'Reordered % (max)', 'Stuck at the end (max)', 'RX lost in a run (max)',
         'CPU % (busiest core)', "Group's busy cyc/pkt", "Each core's busy % (per run)", "Each core's RX share % (per run)"]
F_FMT = [None, '0', '0', '0.00', '0', '0', '0', '0.00', '0.00', '0.000', '0.000', '#,##0', '#,##0', None, '0.0', '#,##0',
         '#,##0', '0.0', '0.0', None, None]
F_W = [8, 6, 6, 8, 5, 7, 10, 9, 10, 9, 9, 10, 10, 12, 9, 9, 10, 9, 10, 40, 50]
P_HDR = ['Case', 'Pool', 'Runs', 'Passing', 'Forwarded (Mpps)', 'TX refused %', 'RX lost %', 'NIC discards (steady)',
         'Reordered % (max)', 'Stuck at the end (max)', 'CPU % (busiest core)', "Group's busy cyc/pkt",
         'Limit of the failing runs']
P_FMT = [None, None, '0', '0', '0.00', '0.000', '0.000', '#,##0', '0.0', '#,##0', '0.0', '0.0', None]


def f_rows(F):
    data = []
    for kind, L, c, case, v, rates in f_lines(F):
        for r in rates:
            x = F[(case, v, r)]
            data.append([ENGINE[kind], L, c, r, x['runs'], x['passes'], x['strict'], x['offered'], x['fwd'], x['refused'],
                         x['rxlost'], x['discards'], x['missed'], x['limit'], x['reorder_pct'], x['stranded'], x['rx_run'],
                         x['cpu_max'], x['grp_cyc'], x['busy'], x['share']])
    return data


def p_rows(F, P):
    data = []
    for label, x in (("the group's own pool (131,071 mbufs)", F.get(('musq1x8', 'el1', 16.0))),
                     ('--pool-size 524287', agg(P) if P else None)):
        if x:
            data.append(['musq1x8, 1 core, 16 Mpps', label, x['runs'], x['passes'], x['fwd'], x['refused'], x['rxlost'],
                         x['discards'], x['reorder_pct'], x['stranded'], x['cpu_max'], x['grp_cyc'], x['limit']])
    return data


def build(S, F, H, P):
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    title(ws, 1, 'S1 of the elastic layout on the NIC, 2026-11-22 (MUSQ_BUILD=o3, 1 packet per WQE): a group keeps its '
                 'lanes, the cores that serve them change. ESP from the requester NIC, one SA per ring, kept to the app; '
                 '162 B on the wire; 0 ns of work; 2 runs per point. Verdict: TX refused, RX lost or the generator short '
                 'in the steady windows. Order, stuck packets and whole-run losses are measured, not gates.', 14, 56)
    r = 3
    title(ws, r, '1. Static cost: the elastic loop with every lane on its own core against responder_loop', 14, 16)
    r = table(ws, r + 1, S_HDR, s_rows(S), S_FMT, S_W) + 2
    title(ws, r, '2. Fewer cores than lanes: step-up from 12 Mpps by 4, to at most 40 (so each maximum is known to 4 '
                 'Mpps). "In order, nothing lost" adds to the verdict: 0 reorders and no packet lost or refused in the '
                 'whole run (a loss when traffic starts leaves the lanes misaligned; this block ran without recovery).',
          14, 30)
    r = table(ws, r + 1, ['Engine', 'Lanes', 'Cores', 'Lanes per core',
                          'Highest rate, both runs pass, in order, nothing lost (Mpps)',
                          'Highest rate, both runs pass (Mpps)',
                          'Highest rate with a passing run', 'First rate where both fail', 'Its limit',
                          "Group's busy cyc/pkt at 12 Mpps", 'at the highest passing rate',
                          'Busiest core CPU % there', 'Forwarded there (Mpps)'],
              f_summary(F), [None, '0', '0', '0', '0', '0', '0', '0', None, '0.0', '0.0', '0.0', '0.00']) + 2
    title(ws, r, '3. Hand-overs under load: all runs of a schedule together', 14, 16)
    r = table(ws, r + 1, ['Case and schedule', 'Hand-over time p50 (us, mean of runs)', 'max (us, worst run)',
                          'Hand-overs done', 'Expected', 'Failed', 'Reorders (max)', 'Stuck (max)',
                          'RX lost in a run (max)', 'Template verdict'],
              h_summary(H), [None, '0.0', '0.0', '0', '0', '0', '0', '0', '0', None]) + 2
    title(ws, r, "4. Finding 49's pool question: one core on 8 mu_sq lanes at 16 Mpps", 14, 16)
    table(ws, r + 1, P_HDR, p_rows(F, P), P_FMT)
    ws.column_dimensions['A'].width = 24
    ws.column_dimensions['B'].width = 20

    w = wb.create_sheet('Static')
    table(w, 1, S_HDR, s_rows(S), S_FMT, S_W)
    w = wb.create_sheet('Fewer cores')
    table(w, 1, F_HDR, f_rows(F), F_FMT, F_W)
    w.freeze_panes = 'A2'
    w = wb.create_sheet('Hand-overs')
    table(w, 1, H_HDR, h_rows(H), H_FMT, [11, 30, 9, 7, 5, 9, 9, 8, 7, 8, 7, 7, 7, 9, 16, 8, 6, 9, 9, 8, 7, 34])
    w.freeze_panes = 'A2'
    w = wb.create_sheet('Pool')
    table(w, 1, P_HDR, p_rows(F, P), P_FMT, [26, 34, 6, 7, 10, 9, 9, 12, 9, 9, 9, 10, 14])

    w = wb.create_sheet('Runs')
    keep = ['time', 'block', 'case', 'variant', 'recovery', 'knob', 'target_mpps', 'tag', 'verdict', 'verdict_limit',
            'pass', 'limit', 'sn_reorder_pct', 'offered_mpps', 'forwarded_mpps', 'tx_refused_pct', 'rx_lost_pct', 'steady_refused', 'steady_rx_missed',
            'steady_nic_discards', 'cpu_avg', 'cpu_max', 'cyc_per_pkt', 'grp_cyc', 'avg_rx_burst', 'refused_whole_run',
            'rx_lost_whole_run', 'stranded', 'sn_reorders', 'handovers', 'handovers_failed', 'handover_min_us',
            'handover_mean_us', 'handover_p50_us', 'handover_max_us', 'cores_at_end', 'lanes_owned_end',
            'rx_share_per_core', 'cpu_per_core', 'tot_tx_skips', 'tot_sn_gap_slots', 'tot_sn_late', 'tot_sn_guard',
            'tot_sn_guard_slots', 'tot_sn_idle_pad', 'sqn_top']
    text = {'time', 'block', 'case', 'variant', 'recovery', 'knob', 'tag', 'verdict', 'verdict_limit', 'pass', 'limit',
            'cores_at_end',
            'lanes_owned_end', 'rx_share_per_core', 'cpu_per_core', 'sqn_top'}
    allr = [x for b in ('SMOKE', 'S', 'F', 'H', 'P') for x in enrich(rows(f'runs-{b}.csv'))]
    table(w, 1, keep, [[x.get(k, '') if k in text else (x.get(k) if k == 'grp_cyc' else n(x.get(k))) for k in keep]
                       for x in allr])
    w.freeze_panes = 'A2'

    w = wb.create_sheet('Charts')
    table(w, 1, ['Line', 'Offered (Mpps)', 'Forwarded (Mpps)', "Group's busy cyc/pkt", 'Passing runs'], [])
    r = 2
    groups = defaultdict(list)
    for kind, L, c, case, v, rates in f_lines(F):
        r0 = r
        for rate in rates:
            x = F[(case, v, rate)]
            cell(w, r, 1, f'{ENGINE[kind]}, {L} lanes on {c} core(s)')
            cell(w, r, 2, x['offered'], fmt='0.00')
            cell(w, r, 3, x['fwd'], fmt='0.00')
            cell(w, r, 4, x['grp_cyc'], fmt='0.0')
            cell(w, r, 5, x['passes'], fmt='0')
            r += 1
        sym, _, dash = MARK[(L, c)]
        groups[kind].append((f'{L} lanes on {c} core(s)', SHADE[kind][(L, c)], sym, dash, r0, r - 1))
    w.column_dimensions['A'].width = 30
    for i, kind in enumerate(('musq', 'swsq')):
        if groups[kind]:
            line_chart(w, f'{ENGINE[kind]}: forwarded on fewer cores than lanes', 2, 3, groups[kind], f'G{2 + 20 * i}',
                       'Forwarded (Mpps)')
            line_chart(w, f"{ENGINE[kind]}: the group's busy cycles a packet", 2, 4, groups[kind], f'R{2 + 20 * i}',
                       'Busy cycles a packet')
    r += 2
    cases = [c for c in CASE if (c, 'resp', False) in S or (c, 'el', False) in S]
    if cases:
        table(w, r, ['Case', 'responder_loop', 'elastic loop', 'responder_loop + recovery', 'elastic loop + recovery'], [])
        r0 = r
        for case in cases:
            r += 1
            cell(w, r, 1, f"{case}, {S[(case, 'resp', False)]['offered']:.2f} Mpps" if (case, 'resp', False) in S else case)
            for c, key in enumerate((('resp', False), ('el', False), ('resp', True), ('el', True)), 2):
                x = S.get((case, key[0], key[1]))
                cell(w, r, c, x['cyc'] if x else None, fmt='0.0')
        bar_chart(w, 'Static cost: busy cycles a packet', 'Busy cycles a packet', 2, 5, r0, r, 'G42', 22)
        r += 3
    hs = h_summary(H)
    if hs:
        table(w, r, ['Schedule', 'Hand-over time p50 (us)', 'max (us)'], [])
        r0 = r
        for x in hs:
            r += 1
            cell(w, r, 1, x[0])
            cell(w, r, 2, x[1], fmt='0.0')
            cell(w, r, 3, x[2], fmt='0.0')
        bar_chart(w, 'Hand-over time', 'Microseconds', 2, 3, r0, r, 'G62', 22)
    wb.save(XLSX)
    print('wrote', XLSX)


def plot(S, F, H):
    lines = f_lines(F)
    if lines:
        fig, axes = plt.subplots(1, 2, figsize=(12, 4.8), sharey=True)
        for ax, kind in zip(axes, ('musq', 'swsq')):
            for k, L, c, case, v, rates in lines:
                if k != kind:
                    continue
                _, mk, dash = MARK[(L, c)]
                ax.plot([F[(case, v, r)]['offered'] for r in rates], [F[(case, v, r)]['fwd'] for r in rates], dash,
                        marker=mk, color='#' + SHADE[kind][(L, c)], label=f'{L} lanes on {c} core(s)')
                for r in rates:  # a ring around every rate where no run passed; a box where a passing run lost order
                    x = F[(case, v, r)]
                    if not x['passes']:
                        ax.plot(x['offered'], x['fwd'], 'o', ms=13, mfc='none', mec='red')
                    elif x['strict'] < x['passes']:
                        ax.plot(x['offered'], x['fwd'], 's', ms=14, mfc='none', mec='darkorange')
            ax.plot([10, 42], [10, 42], color='0.8', lw=0.8, zorder=0)
            ax.set_title(f'{ENGINE[kind]}: one ring on fewer cores than lanes')
            ax.set_xlabel('Offered (Mpps)')
            ax.grid(alpha=0.3)
            ax.legend(fontsize=8, title='red ring: both runs fail\norange box: a passing run out of order',
                      title_fontsize=7)
        axes[0].set_ylabel('Forwarded (Mpps)')
        fig.tight_layout()
        fig.savefig(os.path.join(ROOT, 'plot.png'), dpi=130)
        plt.close(fig)
        print('wrote plot.png')
    fig, axes = plt.subplots(2, 2, figsize=(13, 9))
    for ax, kind in zip(axes[0], ('musq', 'swsq')):
        for k, L, c, case, v, rates in lines:
            if k != kind:
                continue
            _, mk, dash = MARK[(L, c)]
            pts = [(F[(case, v, r)]['offered'], F[(case, v, r)]['grp_cyc']) for r in rates if F[(case, v, r)]['grp_cyc']]
            ax.plot([p[0] for p in pts], [p[1] for p in pts], dash, marker=mk, color='#' + SHADE[kind][(L, c)],
                    label=f'{L} lanes on {c} core(s)')
        ax.set_title(f"{ENGINE[kind]}: the group's busy cycles a packet")
        ax.set_xlabel('Offered (Mpps)')
        ax.set_ylabel('Busy cycles of all cores / packets')
        ax.grid(alpha=0.3)
        ax.legend(fontsize=8)
    ax = axes[1][0]
    cases = [c for c in CASE if (c, 'resp', False) in S]
    keys = [(('resp', False), 'responder_loop', '9AA0A6', ''), (('el', False), 'elastic loop', '1F5FAF', ''),
            (('resp', True), 'responder_loop + recovery', '9AA0A6', '//'), (('el', True), 'elastic + recovery', '1F5FAF', '//')]
    for i, (key, label, color, hatch) in enumerate(keys):
        vals = [S[(c, key[0], key[1])]['cyc'] if (c, key[0], key[1]) in S else 0 for c in cases]
        bars = ax.bar([k + (i - 1.5) * 0.2 for k in range(len(cases))], vals, 0.2, color='#' + color, hatch=hatch,
                      edgecolor='white', label=label)
        for b in bars:
            if b.get_height():
                ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 1, f'{b.get_height():.0f}', ha='center', fontsize=7)
    ax.set_xticks(range(len(cases)))
    ax.set_xticklabels([f"{c}\n{S[(c, 'resp', False)]['offered']:.0f} Mpps" for c in cases], fontsize=8)
    ax.set_ylabel('Busy cycles a packet')
    ax.set_title('Static cost: every lane on its own core')
    ax.grid(axis='y', alpha=0.3)
    ax.legend(fontsize=7)
    ax = axes[1][1]
    hs = h_summary(H)
    if hs:
        ax.bar([k - 0.2 for k in range(len(hs))], [x[1] for x in hs], 0.4, color='#2E8B8B', label='p50 (mean of the runs)')
        ax.bar([k + 0.2 for k in range(len(hs))], [x[2] for x in hs], 0.4, color='#B5523B', label='max (worst run)')
        ax.set_xticks(range(len(hs)))
        ax.set_xticklabels([x[0].replace(' + recovery', ' +rec') for x in hs], fontsize=7, rotation=50, ha='right')
        ax.legend(fontsize=8)
    ax.set_ylabel('Microseconds')
    ax.set_title('One hand-over: release, acknowledge, acquire, acknowledge')
    ax.grid(axis='y', alpha=0.3)
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot-detail.png'), dpi=130)
    plt.close(fig)
    print('wrote plot-detail.png')


if __name__ == '__main__':
    S_, F_, H_, P_ = load()
    build(S_, F_, H_, P_)
    plot(S_, F_, H_)
