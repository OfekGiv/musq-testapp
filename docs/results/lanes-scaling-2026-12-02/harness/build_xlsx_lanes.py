#!/usr/bin/env python3
"""Workbook docs/results/lanes-scaling-2026-12-02.xlsx, plot.png and plot-detail.png from analyze_lanes.py's
analysis.json. Plain values, native charts on them, a unique marker per line."""
import csv
import json
import os
import subprocess
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart import BarChart, LineChart, Reference  # noqa: E402
from openpyxl.chart.marker import DataPoint, Marker  # noqa: E402
from openpyxl.styles import Font, PatternFill  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
XLSX = os.path.join(os.path.dirname(ROOT), 'lanes-scaling-2026-12-02.xlsx')
HEAD = PatternFill('solid', fgColor='E8EEF7')
# case, label, colour, hatch, matplotlib marker, Excel marker
CASES = [('rss1', 'RSS, 1 core', '0e9aa7', '', 'o', 'circle'),
         ('musq1x2', 'mu_sq 1x2', '93c5fd', '//', 's', 'square'),
         ('musq1x4', 'mu_sq 1x4', '2563eb', '//', 'D', 'diamond'),
         ('musq1x8', 'mu_sq 1x8', '1e3a8a', '//', '*', 'star'),
         ('swsq1x2', 'sw-sq 1x2', 'fdba74', 'xx', '^', 'triangle'),
         ('swsq1x4', 'sw-sq 1x4', 'ea7a1e', 'xx', 'x', 'x'),
         ('swsq1x8', 'sw-sq 1x8', '9a3412', 'xx', 'P', 'plus')]
DESIGNS = [('rss', 'RSS', '0e9aa7', 'o', 'circle'), ('musq', 'mu_sq', '2563eb', 's', 'square'),
           ('swsq', 'sw-sq', 'ea7a1e', '^', 'triangle')]
WORKS = [('w0', 'no work'), ('nat', 'NAT'), ('w1', '1 us of work')]
NS = (2, 4, 8)
MODES = [('accumulate', 'accumulate (32-packet send passes)'), ('immediate', 'immediate (a send pass per RX burst)')]


def table(ws, row, title, heads, data, width=15, first=30):
    ws.cell(row=row, column=1, value=title).font = Font(bold=True)
    row += 1
    for j, h in enumerate(heads, 1):
        c = ws.cell(row=row, column=j, value=h)
        c.font, c.fill = Font(bold=True), HEAD
        if ws.column_dimensions[get_column_letter(j)].width in (None, 13):
            ws.column_dimensions[get_column_letter(j)].width = first if j == 1 else width
    r0 = row + 1
    for d in data:
        row += 1
        for j, v in enumerate(d, 1):
            if isinstance(v, (list, tuple)):
                v = ' / '.join(f'{x:.0f}' for x in v)
            ws.cell(row=row, column=j, value=round(v, 3) if isinstance(v, float) else v)
    return r0, max(row, r0), row + 2


def style(chart, styles, line=True):
    for s, (col, sym) in zip(chart.series, styles):
        if line:
            s.marker = Marker(symbol=sym, size=8)
            s.marker.graphicalProperties.solidFill = col
            s.marker.graphicalProperties.line.solidFill = col
            s.graphicalProperties.line.solidFill = col
            s.smooth = False
        else:
            s.graphicalProperties.solidFill = col


def chart(ws, kind, title, ytitle, xtitle, r0, r1, c0, c1, styles, anchor, h=9, w=17):
    """Columns c0..c1 (headers in row r0 - 1) against the categories of column 1."""
    ch = LineChart() if kind == 'line' else BarChart()
    if kind == 'bar':
        ch.type = 'col'
    ch.title, ch.y_axis.title, ch.x_axis.title = title, ytitle, xtitle
    ch.add_data(Reference(ws, min_col=c0, max_col=c1, min_row=r0 - 1, max_row=r1), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=r0, max_row=r1))
    style(ch, styles, kind == 'line')
    ch.height, ch.width = h, w
    ch.x_axis.delete = ch.y_axis.delete = False
    ws.add_chart(ch, anchor)
    return ch


def main():
    subprocess.run([sys.executable, os.path.join(HERE, 'analyze_lanes.py')], check=True, stdout=subprocess.DEVNULL)
    A = json.load(open(os.path.join(ROOT, 'analysis.json')))
    P, SM, L, SL = A['points'], A['sync_max'], A['ladder'], A['sync_ladder']
    by = {(p['case'], p['work']): p for p in P}
    lby = {(r['mode'], r['case'], r['rate']): r for r in L}
    works = [(w, lab) for w, lab in WORKS if any(p['work'] == w for p in P)]
    modes = [(m, lab) for m, lab in MODES if any(r['mode'] == m for r in L)]
    cstyle = [(c[2], c[5]) for c in CASES]
    dstyle = [(d[2], d[4]) for d in DESIGNS]
    get = lambda c, w, k: (by.get((c, w)) or {}).get(k)  # noqa: E731
    fixed = [p for p in P if p.get('first_run')]            # measured again with small pools (finding 75)
    large = [p for p in P if p.get('large_pools')]          # still with the pools that slow the NIC's sending
    pale = lambda c, w: bool(get(c, w, 'large_pools'))  # noqa: E731

    def pale_bars(ch, ws_list):
        """The bars of points that still have the large pools: a pale fill in the native chart."""
        for si, c in enumerate(CASES):
            for j, (w, _) in enumerate(ws_list):
                if pale(c[0], w):
                    pt = DataPoint(idx=j)
                    pt.graphicalProperties.solidFill = 'C7D2FE'
                    pt.graphicalProperties.line.solidFill = c[2]
                    ch.series[si].dPt.append(pt)

    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    lines = ['One flow on RSS (1 core) and on one ring of 2, 4 and 8 lanes, mu_sq and sw-sq, 2026-12-02 '
             '(docs/results/lanes-scaling-2026-12-02, finding 74)',
             'The same app in all seven cases (responder_loop, MUSQ_BUILD=o3sn; the PMD reads the SN and places by it, '
             'its overload guard on). 128 B, 1 packet per WQE, bursts of 32, accumulate mode. One flow = one SA: the '
             'NIC deals its packets to the N lanes in turn.',
             f"Strict maxima (3 of 3). A run with any response out of order fails: {A['order']['out_of_order']} of the "
             f"{A['order']['judged_runs']} judged runs were. Busy cycles a packet = the cycles of the passes that "
             'carried packets / packets, without the work and the NF. With 1 us of work every pass carries packets (100 % busy '
             'at any rate near the maximum): there the cost is read from what the overloaded cores forwarded (sheet Sync '
             'cost).',
             'mbuf pools (finding 75): mu_sq 1x8 first ran with the pools the app derives, 8 x 65,535 mbufs, and those, not '
             'the lanes, held its ring at 34 Mpps. ' + (
                 'Measured with --pool-size 16383 (8 x 16,383, the amount sw-sq 1x8 has; '
                 'docs/results/lanes8-pool-2026-12-02): ' + ', '.join(f"{p['work_label']} {p['max_mpps']:g}" for p in fixed)
                 + '. ' if fixed else '') + (
                 'Still with the large pools, marked * and pale in the charts: ' + ', '.join(p['work_label'] for p in large)
                 + '.' if large else 'No point has the large pools any more.')]
    for i, ln in enumerate(lines, 1):
        ws.cell(row=i, column=1, value=ln)
    ws['A1'].font = Font(bold=True, size=12)
    heads = ['work'] + [c[1] for c in CASES]
    main_w = [x for x in works if x[0] != 'w1']
    r0, r1, nxt = table(ws, 5, 'Strict maximum, Mpps', heads,
                        [(lab,) + tuple(get(c[0], w, 'max_mpps') for c in CASES) for w, lab in works])
    if main_w:
        pale_bars(chart(ws, 'bar', 'Strict maximum, one flow', 'Mpps', '', r0, r0 + len(main_w) - 1, 2, 8, cstyle, 'K5',
                        w=20), main_w)
    if any(w == 'w1' for w, _ in works):
        pale_bars(chart(ws, 'bar', 'Strict maximum with 1 us of work a packet', 'Mpps', '', r1, r1, 2, 8, cstyle, 'K24',
                        w=20), [x for x in works if x[0] == 'w1'])
    _, _, nxt = table(ws, nxt, 'mbuf pools of the point (pools x mbufs a pool, from the DUT log)', heads,
                      [(lab,) + tuple(get(c[0], w, 'pools_label') for c in CASES) for w, lab in works])
    _, _, nxt = table(ws, nxt, 'mbufs in all', heads,
                      [(lab,) + tuple(get(c[0], w, 'mbufs_in_all') for c in CASES) for w, lab in works])
    if fixed or large:
        _, _, nxt = table(ws, nxt, 'mu_sq 1x8 and its pools (finding 75)',
                          ['work', 'pools of the point above', 'Mpps', 'stops on', 'first run: pools', 'Mpps', 'stops on',
                           'state'],
                          [(p['work_label'], p['pools_label'], p['max_mpps'], p['limited_by'],
                            (p.get('first_run') or {}).get('pools_label'), (p.get('first_run') or {}).get('max_mpps'),
                            (p.get('first_run') or {}).get('limited_by'),
                            f"measured again with --pool-size 16383 ({p['source']})" if p.get('first_run')
                            else 'the large pools, not measured again' if p.get('large_pools') else '')
                           for p in P if p['case'] == 'musq1x8'], width=22)
    _, _, nxt = table(ws, nxt, 'The same a core, Mpps', heads,
                      [(lab,) + tuple(get(c[0], w, 'mpps_per_core') for c in CASES) for w, lab in works])
    _, _, nxt = table(ws, nxt, 'Times the one RSS core, a flow', heads,
                      [(lab,) + tuple(get(c[0], w, 'over_rss') for c in CASES) for w, lab in works])
    _, _, nxt = table(ws, nxt, 'What stops the next step', heads,
                      [(lab,) + tuple(get(c[0], w, 'limited_by') for c in CASES) for w, lab in works])
    _, _, nxt = table(ws, nxt, 'CPU busy a core at the maximum, % (mean of the cores)', heads,
                      [(lab,) + tuple(get(c[0], w, 'busy') for c in CASES) for w, lab in works])
    _, _, nxt = table(ws, nxt, 'RTT p50 at the maximum, us', heads,
                      [(lab,) + tuple(get(c[0], w, 'rtt_p50') for c in CASES) for w, lab in works])
    _, _, nxt = table(ws, nxt, 'RTT p99 at the maximum, us', heads,
                      [(lab,) + tuple(get(c[0], w, 'rtt_p99') for c in CASES) for w, lab in works])
    _, _, nxt = table(ws, nxt, 'sw-sq against mu_sq at the maxima',
                      ['work, lanes', 'mu_sq Mpps', 'sw-sq Mpps', 'sw-sq / mu_sq', 'mu_sq stops on', 'sw-sq stops on',
                       'mu_sq busy %', 'sw-sq busy %', 'busy cycles a packet: mu_sq', 'sw-sq',
                       'sw-sq - mu_sq where the cores limit both', 'packets a send pass', 'the same a send pass',
                       'locked instr. a pass', 'fetched lines a pass over mu_sq', 'doorbell lock busy',
                       'completion lock busy'],
                      [(f"{s['work_label']}, 1x{s['lanes']}", s['musq'], s['swsq'], s['ratio'], s['musq_limited'],
                        s['swsq_limited'], s['musq_busy'], s['swsq_busy'], s['musq_cyc'], s['swsq_cyc'],
                        s['d_cyc_pkt_cores'], s['pkts_per_pass'], s['d_cyc_pass_cores'], s['lock_ld_pass'],
                        s['d_hitm_pass'], s['db_busy'], s['comp_busy']) for s in SM], width=14)

    # ---- against the lanes
    wl = wb.create_sheet('Lanes')
    row = 1
    for w, lab in works:
        rows = [(1, get('rss1', w, 'max_mpps'), None, None)]
        rows += [(n, None, get(f'musq1x{n}', w, 'max_mpps'), get(f'swsq1x{n}', w, 'max_mpps')) for n in NS]
        l0, l1, nxt = table(wl, row, f'Strict maximum against the lanes, {lab}', ['lanes (cores)', 'RSS', 'mu_sq', 'sw-sq'],
                            rows, first=14)
        chart(wl, 'line', f'{lab}: Mpps against the lanes', 'Mpps', 'lanes = cores', l0, l1, 2, 4, dstyle, f'G{row}')
        row = max(nxt, row + 20)
    for w, lab in works:
        rows = [(1, get('rss1', w, 'own_cyc'), None, None)]
        rows += [(n, None, get(f'musq1x{n}', w, 'own_cyc'), get(f'swsq1x{n}', w, 'own_cyc')) for n in NS]
        l0, l1, nxt = table(wl, row, f'Busy cycles a packet a core at the maximum (without work and NF), {lab}',
                            ['lanes (cores)', 'RSS', 'mu_sq', 'sw-sq'], rows, first=14)
        chart(wl, 'line', f'{lab}: busy cycles a packet a core at the maximum', 'cycles a packet', 'lanes = cores',
              l0, l1, 2, 4, dstyle, f'G{row}')
        row = max(nxt, row + 20)

    # ---- CPU
    wc = wb.create_sheet('CPU')
    row = 1
    heads = ['work'] + [c[1] for c in CASES]
    r0, r1, nxt = table(wc, row, 'CPU busy a core at the maximum, % (mean of the cores)', heads,
                        [(lab,) + tuple(get(c[0], w, 'busy') for c in CASES) for w, lab in works])
    pale_bars(chart(wc, 'bar', 'CPU busy a core at the maximum', '% busy', '', r0, r1, 2, 8, cstyle, 'K1', w=20), works)
    _, _, nxt = table(wc, nxt, 'CPU busy of each core at the maximum, %', ['case, work', 'cores'],
                      [(f"{p['label']}, {p['work_label']}", p['cpu_per_core']) for p in P], width=60)
    row = max(nxt, 22)
    for m, mlab in modes:
        rates = sorted({r['rate'] for r in L if r['mode'] == m})
        l0, l1, nxt = table(wc, row, f'CPU busy a core against the load, no work, {mlab}', ['offered Mpps'] + [c[1] for c in CASES],
                            [(rate,) + tuple((lby.get((m, c[0], rate)) or {}).get('busy') for c in CASES) for rate in rates])
        chart(wc, 'line', f'CPU busy a core, {m}', '% busy', 'offered Mpps (one flow)', l0, l1, 2, 8, cstyle, f'K{row}', w=20)
        row = max(nxt, row + 20)
        l0, l1, nxt = table(wc, row, f'Busy cycles a packet a core against the load, no work, {mlab}',
                            ['offered Mpps'] + [c[1] for c in CASES],
                            [(rate,) + tuple((lby.get((m, c[0], rate)) or {}).get('cyc_pkt') for c in CASES) for rate in rates])
        chart(wc, 'line', f'Busy cycles a packet a core, {m}', 'cycles a packet', 'offered Mpps (one flow)', l0, l1, 2, 8,
              cstyle, f'K{row}', w=20)
        row = max(nxt, row + 20)

    # ---- latency
    wt = wb.create_sheet('Latency')
    row = 1
    _, _, nxt = table(wt, row, 'RTT at the maximum, us (requester, every matched response; the mean of the passing runs, '
                      'the highest max)',
                      ['case, work', 'max Mpps', 'min', 'mean', 'p50', 'p90', 'p99', 'p99.9', 'p99.99', 'max', 'matched %'],
                      [(f"{p['label']}, {p['work_label']}", p['max_mpps'], p['rtt_min'], p['rtt_mean'], p['rtt_p50'],
                        p['rtt_p90'], p['rtt_p99'], p['rtt_p999'], p['rtt_p9999'], p['rtt_max'], p['matched_pct'])
                       for p in P], width=12)
    row = nxt
    for m, mlab in modes:
        rates = sorted({r['rate'] for r in L if r['mode'] == m})
        for key, klab in (('rtt_p50', 'p50'), ('rtt_p99', 'p99'), ('rtt_p999', 'p99.9')):
            l0, l1, nxt = table(wt, row, f'RTT {klab} against the load, us, no work, {mlab}',
                                ['offered Mpps'] + [c[1] for c in CASES],
                                [(rate,) + tuple((lby.get((m, c[0], rate)) or {}).get(key) for c in CASES) for rate in rates])
            chart(wt, 'line', f'RTT {klab}, {m}', 'us', 'offered Mpps (one flow)', l0, l1, 2, 8, cstyle, f'M{row}', w=20)
            row = max(nxt, row + 20)

    # ---- the ladder, every point
    wd = wb.create_sheet('Ladder')
    cols = [('mode', 'TX mode'), ('label', 'case'), ('rate', 'offered Mpps'), ('rate_core', 'Mpps a core'),
            ('valid_runs', 'valid runs'), ('all_runs', 'runs'), ('limits', 'failed on'), ('forwarded_mpps', 'forwarded Mpps'),
            ('busy', 'CPU busy a core %'), ('busy_max', 'busiest core %'), ('cyc_pkt', 'busy cycles a packet'),
            ('pkts_per_rx_burst', 'packets an RX burst'), ('pkts_per_claim', 'packets a send pass (sw-sq)'),
            ('db_busy_frac', 'doorbell lock busy'), ('comp_busy_frac', 'completion lock busy'),
            ('lock_ld_pkt', 'locked instr. a packet'), ('hitm_ld_pkt', 'fetched lines (HITM loads) a packet'),
            ('rfo_hitm_pkt', 'ownership requests answered modified, a packet'), ('lock_ld_pass', 'locked instr. a pass'),
            ('hitm_ld_pass', 'fetched lines a pass'), ('rtt_min', 'RTT min us'), ('rtt_mean', 'mean'), ('rtt_p50', 'p50'),
            ('rtt_p90', 'p90'), ('rtt_p99', 'p99'), ('rtt_p999', 'p99.9'), ('rtt_p9999', 'p99.99'), ('rtt_max', 'max'),
            ('matched_pct', 'matched %'), ('reorders', 'responses out of order'), ('sn_gap_slots', 'empty slots (PMD)')]
    table(wd, 1, 'The load ladder, no work: every point (the mean of its valid runs)', [h for _, h in cols],
          [tuple(r.get(k) for k, _ in cols) for r in L], width=13, first=12)

    # ---- the synchronisation
    wy = wb.create_sheet('Sync cost')
    row = 1
    SAT = A.get('sync_sat', [])
    smx = {(s['work'], s['lanes']): s for s in SM}
    sat = {s['lanes']: s for s in SAT}
    lad = {(s['mode'], s['lanes'], s['rate']): s for s in SL}
    acc = {(s['lanes'], s['rate_core']): s for s in SL if s['mode'] == 'accumulate'}
    five = [('4b5563', 'circle'), ('ea7a1e', 'triangle'), ('2563eb', 'square'), ('15803d', 'diamond'), ('7c3aed', 'star'),
            ('be123c', 'x')]

    def sync_series(key):
        return [('ladder, 12 Mpps in all', lambda n: (lad.get(('accumulate', n, 12.0)) or {}).get(key)),
                ('ladder, 24 Mpps in all', lambda n: (lad.get(('accumulate', n, 24.0)) or {}).get(key)),
                ('1 us of work, cores full', lambda n: (sat.get(n) or {}).get(key)),
                ('at the maximum, no work (cores limit both)', lambda n: (smx.get(('w0', n)) or {}).get(key + '_cores')),
                ('at the maximum, NAT (cores limit both)', lambda n: (smx.get(('nat', n)) or {}).get(key + '_cores'))]

    for key, what in (('d_cyc_pkt', 'a packet'), ('d_cyc_pass', 'a send pass')):
        series = sync_series(key)
        l0, l1, nxt = table(wy, row, f'sw-sq minus mu_sq, busy cycles {what} a core, against the cores sharing the SQ '
                            '(accumulate mode: a send pass per about 30 packets)',
                            ['cores sharing'] + [x for x, _ in series], [(n,) + tuple(f(n) for _, f in series) for n in NS],
                            first=16, width=22)
        chart(wy, 'line', f'Synchronisation: sw-sq minus mu_sq, cycles {what}, accumulate', f'cycles {what}',
              'cores sharing the SQ', l0, l1, 2, 1 + len(series), five, f'I{row}')
        row = max(nxt, row + 20)
    rates = sorted({s['rate'] for s in SL if s['mode'] == 'immediate'})
    if rates:
        l0, l1, nxt = table(wy, row, 'Immediate mode: the cycles of a pass that carried packets, sw-sq minus mu_sq '
                            '(a send pass per RX burst)', ['cores sharing'] + [f'{r:g} Mpps in all' for r in rates],
                            [(n,) + tuple((lad.get(('immediate', n, r)) or {}).get('d_pass') for r in rates) for n in NS],
                            first=16, width=22)
        chart(wy, 'line', 'Immediate mode: sw-sq minus mu_sq, cycles of a pass with packets', 'cycles a pass',
              'cores sharing the SQ', l0, l1, 2, 1 + len(rates), five, f'I{row}')
        row = max(nxt, row + 20)
    series = [('accumulate, 12 Mpps in all', lambda n: (lad.get(('accumulate', n, 12.0)) or {}).get('db_busy')),
              ('accumulate, 24 Mpps in all', lambda n: (lad.get(('accumulate', n, 24.0)) or {}).get('db_busy')),
              ('accumulate, at the maximum, no work', lambda n: (smx.get(('w0', n)) or {}).get('db_busy')),
              ('accumulate, at the maximum, 1 us of work', lambda n: (smx.get(('w1', n)) or {}).get('db_busy')),
              ('immediate, 12 Mpps in all', lambda n: (lad.get(('immediate', n, 12.0)) or {}).get('db_busy')),
              ('immediate, 24 Mpps in all', lambda n: (lad.get(('immediate', n, 24.0)) or {}).get('db_busy'))]
    series_lock = series
    l0, l1, nxt = table(wy, row, 'sw-sq: share of the doorbell lock attempts that found the lock taken',
                        ['cores sharing'] + [x for x, _ in series], [(n,) + tuple(f(n) for _, f in series) for n in NS],
                        first=16, width=22)
    chart(wy, 'line', 'sw-sq: doorbell lock found taken', 'share of the attempts', 'cores sharing the SQ', l0, l1, 2,
          1 + len(series), five, f'I{row}')
    row = max(nxt, row + 20)
    series = [('locked instructions, 12 Mpps', lambda n: (lad.get(('accumulate', n, 12.0)) or {}).get('d_lock_pass')),
              ('locked instructions, 24 Mpps', lambda n: (lad.get(('accumulate', n, 24.0)) or {}).get('d_lock_pass')),
              ('lines fetched from another core, 12 Mpps', lambda n: (lad.get(('accumulate', n, 12.0)) or {}).get('d_hitm_pass')),
              ('lines fetched from another core, 24 Mpps', lambda n: (lad.get(('accumulate', n, 24.0)) or {}).get('d_hitm_pass'))]
    l0, l1, nxt = table(wy, row, 'sw-sq over mu_sq, a send pass, accumulate mode: what a core does on the shared words',
                        ['cores sharing'] + [x for x, _ in series], [(n,) + tuple(f(n) for _, f in series) for n in NS],
                        first=16, width=22)
    chart(wy, 'line', 'sw-sq over mu_sq: locked instructions and fetched lines a send pass', 'a send pass',
          'cores sharing the SQ', l0, l1, 2, 1 + len(series), five, f'I{row}')
    row = max(nxt, row + 20)
    for m, mlab in modes:
        rates = sorted({s['rate'] for s in SL if s['mode'] == m})
        l0, l1, nxt = table(wy, row, f'sw-sq minus mu_sq, busy cycles a packet a core, against the load, {mlab}',
                            ['offered Mpps'] + [f'1x{n}' for n in NS],
                            [(rate,) + tuple((lad.get((m, n, rate)) or {}).get('d_cyc_pkt') for n in NS) for rate in rates],
                            first=16)
        chart(wy, 'line', f'sw-sq minus mu_sq, cycles a packet, {m}', 'cycles a packet', 'offered Mpps (one flow)', l0, l1,
              2, 4, [('fdba74', 'triangle'), ('ea7a1e', 'x'), ('9a3412', 'plus')], f'I{row}')
        row = max(nxt, row + 20)
    cols = [('lanes', 'lanes'), ('offered', 'offered Mpps (the same for both)'), ('musq_fwd', 'mu_sq forwarded Mpps'),
            ('swsq_fwd', 'sw-sq forwarded Mpps'), ('musq_cyc', 'mu_sq cycles a packet a core'), ('swsq_cyc', 'sw-sq'),
            ('d_cyc_pkt', 'sw-sq - mu_sq'), ('d_pct', '% of a packet'), ('pkts_per_pass', 'packets a send pass'),
            ('d_cyc_pass', 'sw-sq - mu_sq a pass'), ('musq_best', 'mu_sq, its best overloaded run'),
            ('swsq_best', 'sw-sq, its best'), ('d_best', 'sw-sq - mu_sq, best of each'),
            ('db_busy', 'doorbell lock busy at the maximum'), ('comp_busy', 'completion lock busy at the maximum')]
    _, _, row = table(wy, row, '1 us of work, the cores full: what the overloaded cores forwarded (the runs of the search '
                      'that failed on RX loss)', [h for _, h in cols], [tuple(x.get(k) for k, _ in cols) for x in SAT],
                      first=16, width=22)
    cols = [('mode', 'TX mode'), ('lanes', 'lanes'), ('rate', 'offered Mpps'), ('rate_core', 'Mpps a core'),
            ('valid', 'valid runs (the fewer)'), ('musq_cyc', 'mu_sq busy cycles a packet'), ('swsq_cyc', 'sw-sq'),
            ('d_cyc_pkt', 'sw-sq - mu_sq'), ('d_halfrange', '+- (half the two runs\' ranges)'),
            ('pkts_per_pass', 'packets a send pass'), ('d_cyc_pass', 'sw-sq - mu_sq a send pass'),
            ('musq_rxb', 'mu_sq packets an RX burst'), ('swsq_rxb', 'sw-sq packets an RX burst'),
            ('musq_pass', 'mu_sq cycles of a pass with packets'), ('swsq_pass', 'sw-sq'), ('d_pass', 'sw-sq - mu_sq'),
            ('d_lock_pass', 'locked instr. a send pass over mu_sq'), ('d_hitm_pass', 'fetched lines a send pass over mu_sq'),
            ('db_busy', 'doorbell lock busy'), ('comp_busy', 'completion lock busy'), ('musq_busy', 'mu_sq CPU %'),
            ('swsq_busy', 'sw-sq CPU %'), ('musq_p50', 'mu_sq RTT p50'), ('swsq_p50', 'sw-sq RTT p50'),
            ('musq_p99', 'mu_sq RTT p99'), ('swsq_p99', 'sw-sq RTT p99')]
    table(wy, row, 'sw-sq minus mu_sq at every ladder point', [h for _, h in cols],
          [tuple(x.get(k) for k, _ in cols) for x in SL], first=16, width=22)

    # ---- every maximum, every run
    wm = wb.create_sheet('Maxima')
    cols = [('label', 'case'), ('work_label', 'work'), ('cores', 'cores'), ('max_mpps', 'strict maximum Mpps'),
            ('mpps_per_core', 'Mpps a core'), ('over_rss', 'times RSS, a flow'), ('core_over_rss', 'times RSS, a core'),
            ('first_fail_mpps', 'next step Mpps'), ('first_fail', 'it fails on'), ('limited_by', 'what limits'),
            ('busy', 'CPU busy a core %'), ('busy_max', 'busiest core %'), ('cpu_per_core', 'each core %'),
            ('cyc_core_tsc', 'cycles a packet a core (TSC x cores / rate)'), ('cyc_pkt', 'busy cycles a packet'),
            ('work_cyc_pkt', 'of it the work'), ('nf_cyc_pkt', 'the NF'), ('own_cyc', 'without work and NF'),
            ('pkts_per_rx_burst', 'packets an RX burst'), ('pkts_per_claim', 'packets a send pass (sw-sq)'),
            ('db_busy_frac', 'doorbell lock busy'), ('comp_busy_frac', 'completion lock busy'),
            ('lock_ld_pkt', 'locked instr. a packet'), ('hitm_ld_pkt', 'fetched lines (HITM loads) a packet'),
            ('rfo_hitm_pkt', 'ownership requests answered modified, a packet'), ('lock_ld_pass', 'locked instr. a pass'),
            ('hitm_ld_pass', 'fetched lines a pass'), ('rtt_min', 'RTT min us'), ('rtt_mean', 'mean'), ('rtt_p50', 'p50'),
            ('rtt_p90', 'p90'), ('rtt_p99', 'p99'), ('rtt_p999', 'p99.9'), ('rtt_p9999', 'p99.99'), ('rtt_max', 'max'),
            ('matched_pct', 'matched %'), ('reorders', 'responses out of order'), ('sn_gap_slots', 'empty slots (PMD)'),
            ('sn_late', 'late (PMD)'), ('sn_rebase', 'rebases (PMD)'), ('counter_runs_lossless', 'counter runs lossless'),
            ('resolution', 'resolution Mpps'), ('search_runs', 'search runs')]
    table(wm, 1, 'Every maximum', [h for _, h in cols], [tuple(p.get(k) for k, _ in cols) for p in P], width=13, first=14)
    runs = list(csv.DictReader(open(os.path.join(ROOT, 'runs.csv'))))
    wr = wb.create_sheet('Runs')
    heads = list(runs[0].keys())
    for j, h in enumerate(heads, 1):
        wr.cell(row=1, column=j, value=h).font = Font(bold=True)
    for i, r in enumerate(runs, 2):
        for j, h in enumerate(heads, 1):
            v = r[h]
            if h not in ('time', 'tag', 'id', 'pf') and v not in ('', 'True', 'False'):
                try:
                    v = float(v)
                except ValueError:
                    pass
            wr.cell(row=i, column=j, value=v)
    wr.freeze_panes = 'A2'
    wb.save(XLSX)
    print(XLSX)

    # ---- plot.png: the maxima, the CPU at them, the synchronisation against the cores
    fig, axs = plt.subplots(2, 3, figsize=(21, 11))
    ax = list(axs[0]) + list(axs[1])
    bw = 0.115
    groups = [(main_w, ax[0], 'Strict maximum, one flow, in order', 'Mpps', 'max_mpps', '{:g}'),
              ([x for x in works if x[0] == 'w1'], ax[1], 'The same with 1 us of work a packet', 'Mpps', 'max_mpps', '{:.2f}'),
              (works, ax[2], 'CPU busy a core at the maximum', '% busy (mean of the cores)', 'busy', '{:.0f}')]
    for ws_, a, title, yl, key, fmt in groups:
        for i, (n, lab, col, hatch, *_x) in enumerate(CASES):
            v = [get(n, w, key) or 0 for w, _ in ws_]
            b = a.bar([j + (i - 3) * bw for j in range(len(ws_))], v, bw, color='#' + col, hatch=hatch, edgecolor='white',
                      label=lab)
            star = [pale(n, w) for w, _ in ws_]
            for rect, st in zip(b, star):
                if st:
                    rect.set_alpha(0.35)
            a.bar_label(b, [fmt.format(y) + (' *' if st else '') for y, st in zip(v, star)], fontsize=7, rotation=90,
                        padding=2)
        a.set_xticks(range(len(ws_)), [x[1] for x in ws_])
        a.set_title(title)
        a.set_ylabel(yl)
        a.margins(y=0.14)
        a.grid(axis='y', alpha=0.3)
        note = []
        if any(p['work'] in dict(ws_) for p in fixed):
            note.append('mu_sq 1x8, ' + ', '.join(p['work_label'] for p in fixed if p['work'] in dict(ws_))
                        + f": with 8 x 16,383 mbufs, the amount sw-sq 1x8 has (finding 75)")
        if any(p['work'] in dict(ws_) for p in large):
            note.append('* pale: mu_sq 1x8 with the pools the app derives (8 x 65,535 mbufs), not measured again')
        if note:
            a.set_xlabel('\n'.join(note), fontsize=8)
    ax[0].set_ylim(0, 60)
    ax[0].legend(fontsize=8, ncol=4, loc='upper left')
    mk6 = [('4b5563', 'o'), ('ea7a1e', '^'), ('2563eb', 's'), ('15803d', 'D'), ('7c3aed', '*'), ('be123c', 'x')]

    def lines(a, series, title, yl):
        for (lab, f), (col, mk) in zip(series, mk6):
            y = [f(n) for n in NS]
            if any(v is not None for v in y):
                a.plot([str(n) for n in NS], [float('nan') if v is None else v for v in y], marker=mk, markersize=8,
                       color='#' + col, label=lab)
        a.set_title(title)
        a.set_xlabel('cores sharing the SQ')
        a.set_ylabel(yl)
        a.set_ylim(bottom=0)
        a.grid(alpha=0.3)
        a.legend(fontsize=8)

    lines(ax[3], sync_series('d_cyc_pkt'), 'Synchronisation, accumulate mode: sw-sq minus mu_sq, busy cycles a packet',
          'cycles a packet a core')
    rates = sorted({s['rate'] for s in SL if s['mode'] == 'immediate'})
    lines(ax[4], [(f'{r:g} Mpps in all', (lambda n, r=r: (lad.get(('immediate', n, r)) or {}).get('d_pass'))) for r in rates],
          'Immediate mode: sw-sq minus mu_sq, cycles of a pass that carried packets', 'cycles a pass')
    lines(ax[5], series_lock, 'sw-sq: doorbell lock found taken', 'share of the attempts')
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot.png'), dpi=110)
    plt.close(fig)

    # ---- plot-detail.png: against the load, both TX modes
    if modes:
        keys = [('rtt_p50', 'RTT p50, us', True), ('rtt_p99', 'RTT p99, us', True), ('busy', 'CPU busy a core, %', False),
                ('cyc_pkt', 'busy cycles a packet a core', True)]
        fig, ax = plt.subplots(len(modes), len(keys) + 1, figsize=(6 * (len(keys) + 1), 5.2 * len(modes)), squeeze=False)
        for i, (m, mlab) in enumerate(modes):
            rates = sorted({r['rate'] for r in L if r['mode'] == m})
            for j, (key, yl, logy) in enumerate(keys):
                a = ax[i][j]
                for n, lab, col, _h, mk, _s in CASES:
                    y = [(lby.get((m, n, rate)) or {}).get(key) for rate in rates]
                    a.plot(rates, [float('nan') if v is None else v for v in y], marker=mk, color='#' + col, label=lab)
                a.set_xscale('log', base=2)
                a.set_xticks(rates, [f'{x:g}' for x in rates])
                if logy:
                    a.set_yscale('log')
                a.set_title(f'{yl}: {m}')
                a.set_xlabel('offered Mpps (one flow)')
                a.grid(alpha=0.3, which='both')
            ax[i][0].legend(fontsize=8)
            a = ax[i][len(keys)]
            for n, (col, mk) in zip(NS, (('fdba74', '^'), ('ea7a1e', 'x'), ('9a3412', 'P'))):
                y = [(lad.get((m, n, rate)) or {}).get('d_cyc_pkt') for rate in rates]
                a.plot(rates, [float('nan') if v is None else v for v in y], marker=mk, color='#' + col, label=f'1x{n}')
            a.set_xscale('log', base=2)
            a.set_xticks(rates, [f'{x:g}' for x in rates])
            a.set_title(f'sw-sq minus mu_sq, busy cycles a packet: {m}')
            a.set_xlabel('offered Mpps (one flow)')
            a.grid(alpha=0.3, which='both')
            a.legend(fontsize=8)
        fig.tight_layout()
        fig.savefig(os.path.join(ROOT, 'plot-detail.png'), dpi=100)
        plt.close(fig)


if __name__ == '__main__':
    main()
