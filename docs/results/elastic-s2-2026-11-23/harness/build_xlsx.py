#!/usr/bin/env python3
"""Workbook and plots of the S2 campaign (s2.py): docs/results/elastic-s2-2026-11-23.xlsx, plot.png,
plot-detail.png. Measured numbers as plain values; native Excel charts on those cells; every line has its own
marker. Reads runs-K.csv, runs-M.csv, runs-O.csv, runs-SMOKE.csv and the raw requester logs and DUT CSVs."""
import csv
import os
import sys
from collections import defaultdict
from statistics import mean

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart import BarChart, Reference, ScatterChart, Series  # noqa: E402
from openpyxl.chart.marker import Marker  # noqa: E402
from openpyxl.styles import Alignment, Font, PatternFill  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RAW = os.path.join(ROOT, 'raw')
XLSX = os.path.join(os.path.dirname(ROOT), 'elastic-s2-2026-11-23.xlsx')
sys.argv = [sys.argv[0], 'plan']
sys.path.insert(0, HERE)
import s2  # noqa: E402

HEAD = PatternFill('solid', fgColor='E8E8E4')
ENGINE = {'musq2x4': 'mu_sq', 'swsq2x4s': 'stride', 'musq2x2': 'mu_sq', 'swsq2x2s': 'stride'}
VNAME = {'st': 'own ring from the start', 'sh': 'shared ring, no move', 'mvf': 'move, fast gate',
         'mvs': 'move, strict gate', 'mvs4': 'move, strict gate, hold 1000 us, rxd 4096'}
VARS = ('st', 'sh', 'mvf', 'mvs', 'mvs4')
LNAME = {'lf': 'fast gate', 'ls100': 'strict, hold 100 us', 'ls300': 'strict, hold 300 us',
         'ls1000': 'strict, hold 1000 us', 'ls1000r': 'strict, hold 1000 us, rxd 4096',
         'ls300n': 'strict, hold 300 us, drain pad off', 'ls300z': 'strict, hold 300 us, drain pad 0'}
PHASE = {'shared': 'seconds 2-3 (both SAs on ring 0)', 'move': 'second 5 (the move)',
         'after': 'seconds 7-8 (B moved, ring 0 not aligned)', 'align': 'second 9 (the align step)',
         'end': 'seconds 11-13 (every step done)'}
# series: (variant, SA) -> (Excel symbol, matplotlib marker, colour)
MARK = {('mvf', 'a'): ('circle', 'o', '1F5FAF'), ('mvf', 'b'): ('square', 's', 'E07B00'),
        ('mvs', 'a'): ('triangle', '^', '2E8B8B'), ('mvs', 'b'): ('diamond', 'D', 'B5523B'),
        ('mvs4', 'a'): ('x', 'x', '0B3C5D'), ('mvs4', 'b'): ('star', '*', '7A3E9D'),
        ('sh', 'a'): ('plus', '+', '7F7F7F'), ('sh', 'b'): ('dash', '_', 'A0A0A0'),
        ('st', 'a'): ('dot', '.', '4C9F70'), ('st', 'b'): ('auto', 'v', '9FCF4C')}


def n(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def rows(name):
    p = os.path.join(ROOT, name)
    return list(csv.DictReader(open(p))) if os.path.exists(p) else []


def cell(ws, r, c, v, bold=False, fmt=None, fill=None, wrap=False):
    x = ws.cell(row=r, column=c, value=v)
    if bold:
        x.font = Font(bold=True)
    if fmt and isinstance(v, (int, float)):
        x.number_format = fmt
    if fill:
        x.fill = fill
    if wrap:
        x.alignment = Alignment(wrap_text=True, vertical='top')
    return x


def table(ws, r0, hdr, data, fmts=None, widths=None):
    for c, h in enumerate(hdr, 1):
        cell(ws, r0, c, h, bold=True, fill=HEAD, wrap=True)
    ws.row_dimensions[r0].height = 45
    for i, row in enumerate(data, 1):
        for c, v in enumerate(row, 1):
            cell(ws, r0 + i, c, v, fmt=fmts[c - 1] if fmts else None)
    for c, w in enumerate(widths or [], 1):
        ws.column_dimensions[get_column_letter(c)].width = w
    return r0 + len(data)


def title(ws, r, text, cols=14, height=30):
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=cols)
    cell(ws, r, 1, text, bold=True, wrap=True)
    ws.row_dimensions[r].height = height


def rng(vals, fmt='{:.0f}'):
    v = [x for x in vals if x is not None]
    if not v:
        return ''
    lo, hi = min(v), max(v)
    return fmt.format(lo) if fmt.format(lo) == fmt.format(hi) else f'{fmt.format(lo)}-{fmt.format(hi)}'


def ppm(reord, rx):
    return 1e6 * reord / rx if rx else None


L_HDR = ['Engine', 'Rate (Mpps)', 'Variant', 'Runs', 'Runs OK', 'New ring: lanes in step (of 4)', 'New lanes held (us)',
         'Old ring reported its drain (runs)', "Out of order in the move's second (packets, each run)",
         'mean', 'Furthest back (SNs, max)', "RX missed in the move's seconds (each run)", 'mean',
         "Out of order outside the move's second (max)", 'Stranded at the end (max)',
         'Old ring drained after the update (us)', 'Empty slots posted for the drain (each run)',
         "Old ring's lanes at equal offsets at the end (runs)"]
L_FMT = [None, '0', None, '0', '0', None, None, '0', None, '#,##0.0', '#,##0', None, '#,##0.0', '#,##0', '0', None, None,
         '0']


def old_equal(r):
    """The old ring's (group 0's) lanes ended at one offset."""
    offs = str(r.get('end_g0', '')).partition('offsets ')[2].split('/')
    return len(offs) > 1 and len(set(offs)) == 1


def lone_reord(r):
    return (n(r['move_reord_a']) or 0) + (n(r['move_reord_b']) or 0)


def lone_rows(R, blk='L'):
    data = []
    for rate in s2.L_RATES:
        for case in s2.CASES:
            for v in s2.LONES:
                rr = [r for r in R.get((blk, case, v), []) if n(r['target_mpps']) == rate]
                if not rr:
                    continue
                reo = [lone_reord(r) for r in rr]
                mis = [n(r['move_rx_missed']) or 0 for r in rr]
                out = max((n(r[f'{p}_reord_{sa}']) or 0) for r in rr for p in ('shared', 'after') for sa in ('a', 'b'))
                pads = [n(r.get('tot_sn_drain_pad')) for r in rr]
                data.append([ENGINE[case], rate, LNAME[v], len(rr), sum(r['ok'] == 'True' for r in rr),
                             rng([n(r['move_lanes']) for r in rr]), rng([n(r['move_held_us']) for r in rr]),
                             sum(n(r['move_drain_us']) is not None for r in rr),
                             ' / '.join(f'{x:,.0f}' for x in reo), mean(reo), max(n(r['sn_max_back']) or 0 for r in rr),
                             ' / '.join(f'{x:,.0f}' for x in mis), mean(mis), out,
                             max(abs(n(r['stranded']) or 0) for r in rr), rng([n(r['move_drain_us']) for r in rr]),
                             ' / '.join(f'{x:,.0f}' for x in pads if x is not None), sum(old_equal(r) for r in rr)])
    return data


def recount(r):
    """The phases of a recorded run again, from its raw files with s2.py's present window code (one run was
    recorded with its DUT seconds counted from a stray frame), and its verdict on them. Returns the recorded
    verdict's change, if any."""
    if r['variant'] == 'k':
        return None
    ql, dc = os.path.join(RAW, f"req_{r['tag']}.log"), os.path.join(RAW, f"dut_{r['tag']}.csv")
    if not (os.path.exists(ql) and os.path.exists(dc)):
        return None
    rq, dw = s2.req_windows(ql), s2.dut_windows(dc)
    changed = []
    for p in s2.PHASES:
        for k, val in s2.phase(rq, dw, p, s2.L_PHASES if r['variant'] in s2.LONES else None).items():
            old = n(r.get(f'{p}_{k}'))
            if old is None or abs(old - val) > 1e-3 * max(1.0, abs(val)):
                changed.append(f'{p}_{k}')
            r[f'{p}_{k}'] = val
    row = dict(r)
    for k in ('on_handovers', 'move_lanes', 'align_lanes'):
        row[k] = int(n(r[k])) if n(r.get(k)) is not None else 0
    row['base_pass'] = r.get('pass') == 'True'
    why = s2.verdict(r['variant'], n(r['target_mpps']), row)
    was = r['ok']
    r['ok'], r['why'] = str(not why), '; '.join(why)
    return (r['tag'], changed, was, r['ok']) if changed or was != r['ok'] else None


def load():
    R = defaultdict(list)   # (block, case, variant) -> rows
    for blk in ('K', 'M', 'O', 'L', 'L2', 'O2', 'L3', 'O3', 'SMOKE', 'SMOKEL', 'SMOKE2', 'SMOKE3'):
        for r in rows(f'runs-{blk}.csv'):
            ch = recount(r)
            if ch:
                print(f'recounted {ch[0]}: {len(ch[1])} phase value(s) differ from the recorded row; verdict {ch[2]} -> {ch[3]}')
            R[(blk, r['case'], r['variant'])].append(r)
    return R


def seconds(tag):
    """Per second of a run: the requester's reorders and received packets per SA, the DUT's refused and missed."""
    ql, dc = os.path.join(RAW, f'req_{tag}.log'), os.path.join(RAW, f'dut_{tag}.csv')
    if not (os.path.exists(ql) and os.path.exists(dc)):
        return []
    rq, dw = s2.req_windows(ql), s2.dut_windows(dc)
    out = []
    for i, w in enumerate(rq, 1):
        d = dw[i] if i < len(dw) else {}
        out.append(dict(sec=i, reord_a=w.get('reord_a', 0), reord_b=w.get('reord_b', 0), rx_a=w.get('rx_a', 0),
                        rx_b=w.get('rx_b', 0), refused=d.get('refused', 0), missed=d.get('missed', 0),
                        fwd=d.get('fwd', 0) / d['secs'] / 1e6 if d else None))
    return out


STEP_HDR = ['Engine', 'Rate (Mpps)', 'Variant', 'Runs', 'Runs OK', 'New ring: lanes in step (of 4)',
            'New lanes held (us)', 'NIC update (us)', 'Old ring drained after (us)', 'Old ring not drained in the hold (runs)',
            "RX missed in the move's seconds (max)", "TX refused in the move's seconds (max)",
            'Empty slots posted by the new ring (max)', 'Ring 0 aligned: lanes (of 4)', 'Empty slots posted by ring 0 (max)',
            'Align step (us)', 'Both rings in step at the end (runs)', 'Stranded at the end (max)']


def step_rows(R, blocks=('M', 'O')):
    data = []
    for blk in blocks:
        for case in s2.CASES:
            for v in s2.MOVES:
                rr = R.get((blk, case, v), [])
                if not rr:
                    continue
                drains = [n(r['move_drain_us']) for r in rr]
                data.append([ENGINE[case], s2.RATES[blk[0]], VNAME[v], len(rr), sum(r['ok'] == 'True' for r in rr),
                             rng([n(r['move_lanes']) for r in rr]), rng([n(r['move_held_us']) for r in rr]),
                             rng([n(r['move_nic_us']) for r in rr], '{:.1f}'), rng(drains),
                             sum(d is None for d in drains), max(n(r['move_rx_missed']) or 0 for r in rr),
                             max(n(r['move_refused']) or 0 for r in rr), max(n(r['move_pad']) or 0 for r in rr),
                             rng([n(r['align_lanes']) for r in rr]), max(n(r['align_pad']) or 0 for r in rr),
                             rng([n(r['align_us']) for r in rr]), sum(r['end_offsets_equal'] == 'yes' for r in rr),
                             max(abs(n(r['stranded']) or 0) for r in rr)])
    return data


ORDER_HDR = ['Engine', 'Rate (Mpps)', 'Variant', 'SA'] + [f'Reordered per million received, {PHASE[p]}' for p in PHASE]


def order_rows(R):
    data = []
    for blk in ('M', 'O'):
        for case in s2.CASES:
            for v in VARS:
                rr = R.get((blk, case, v), [])
                if not rr:
                    continue
                for sa in ('a', 'b'):
                    row = [ENGINE[case], s2.RATES[blk], VNAME[v], sa.upper()]
                    for p in PHASE:
                        row.append(ppm(sum(n(r[f'{p}_reord_{sa}']) or 0 for r in rr), sum(n(r[f'{p}_rx_{sa}']) or 0 for r in rr)))
                    data.append(row)
    return data


LOAD_HDR = ['Engine', 'Rate (Mpps)', 'Variant'] + [f'Forwarded (Mpps), {PHASE[p]}' for p in ('shared', 'after', 'end')] + \
           [f'TX refused per second, {PHASE[p]}' for p in ('shared', 'after', 'end')] + \
           [f'RX missed per second, {PHASE[p]}' for p in ('shared', 'after', 'end')]


def load_rows(R):
    data = []
    secs = {'shared': 2, 'after': 2, 'end': 3}
    for blk in ('M', 'O'):
        for case in s2.CASES:
            for v in VARS:
                rr = R.get((blk, case, v), [])
                if not rr:
                    continue
                row = [ENGINE[case], s2.RATES[blk], VNAME[v]]
                row += [mean(n(r[f'{p}_fwd_mpps']) or 0 for r in rr) for p in secs]
                row += [mean((n(r[f'{p}_refused']) or 0) / secs[p] for r in rr) for p in secs]
                row += [mean((n(r[f'{p}_rx_missed']) or 0) / secs[p] for r in rr) for p in secs]
                data.append(row)
    return data


K_REF = {'musq2x2': 124.8, 'swsq2x2s': 146.6}


def k_rows(R):
    data = []
    for case in s2.K_CASES:
        rr = R.get(('K', case, 'k'), [])
        if rr:
            cyc = [n(r['cyc_per_pkt']) for r in rr]
            data.append([ENGINE[case] + ' 2x2', s2.K_RATE, len(rr), sum(r['ok'] == 'True' for r in rr),
                         mean(n(r['forwarded_mpps']) for r in rr), mean(cyc), max(cyc) - min(cyc), K_REF[case],
                         mean(cyc) - K_REF[case], max(n(r['sn_reorders']) or 0 for r in rr)])
    return data


def line_chart(ws, name, xcol, groups, anchor, ytitle):
    """groups: [(label, colour, symbol, ycol, first_row, last_row)] over the sheet's own cells."""
    ch = ScatterChart()
    ch.title, ch.style, ch.height, ch.width = name, 13, 9.5, 18
    ch.x_axis.title, ch.y_axis.title = 'Second of the run', ytitle
    ch.x_axis.delete = ch.y_axis.delete = False
    for label, color, sym, ycol, r0, r1 in groups:
        s = Series(Reference(ws, min_col=ycol, min_row=r0, max_row=r1), Reference(ws, min_col=xcol, min_row=r0, max_row=r1),
                   title=label)
        s.marker = Marker(symbol=sym, size=8)
        s.marker.graphicalProperties.solidFill = color
        s.marker.graphicalProperties.line.solidFill = color
        s.graphicalProperties.line.solidFill = color
        s.graphicalProperties.line.width = 19050
        ch.series.append(s)
    ws.add_chart(ch, anchor)


def build(R):
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    title(ws, 1, 'S2 of the elastic layout on the NIC, 2026-11-23 (MUSQ_BUILD=o3el, 1 packet per WQE, two groups of 4 '
                 'lanes, --buckets 64 --elastic --sn-recovery on). Two NIC-ESP SAs, A and B, half the rate each, 162 B on '
                 'the wire, 0 ns of work, 14 s, 2 runs per point. Steps of the move variants, from the first packet: at '
                 '4 s group 1 comes on, at 5 s the bucket of B moves to group 1, at 9 s ring 0 learns A again and '
                 'aligns. At 50 Mpps ring 0 is overloaded while both SAs share it.', 16, 62)
    r = 3
    title(ws, r, '1. The steps', 16, 16)
    r = table(ws, r + 1, STEP_HDR, step_rows(R), [None, '0', None, '0', '0', None, None, None, None, '0', '#,##0', '#,##0',
                                                  '0', None, '0', None, '0', '0']) + 2
    title(ws, r, '2. Order: packets the requester received out of SN order, per million received, by phase (all runs '
                 'of a point together)', 16, 16)
    r = table(ws, r + 1, ORDER_HDR, order_rows(R), [None, '0', None, None] + ['#,##0.0'] * 5) + 2
    title(ws, r, '3. Load: forwarded, refused at TX and missed at RX, by phase (mean of the runs)', 16, 16)
    r = table(ws, r + 1, LOAD_HDR, load_rows(R), [None, '0', None] + ['0.00'] * 3 + ['#,##0'] * 6) + 2
    title(ws, r, '4. The plain path against finding 51 (--elastic --sn-recovery on, every lane on its own core, '
                 'MUSQ_BUILD=o3, no buckets)', 16, 16)
    table(ws, r + 1, ['Case', 'Rate (Mpps)', 'Runs', 'Runs OK', 'Forwarded (Mpps)', 'Busy cyc/pkt', 'Between the 2 runs',
                      'Finding 51', 'Difference', 'Reorders (max)'], k_rows(R),
          [None, '0.00', '0', '0', '0.00', '0.0', '0.0', '0.0', '0.0', '0'])
    lone = lone_rows(R)
    if lone:
        r = ws.max_row + 2
        title(ws, r, '5. Follow-up, block L: one SA alone and in SN order on ring 0; its bucket moves to group 1 at 4 s. '
                     'What arrives out of order across the move, by gate and hold (8 requester lcores on the one SA; '
                     'at 30 Mpps the requester receives about half of the packets, so its counts there compare the '
                     'gates but are not absolute)', 16, 44)
        r = table(ws, r + 1, L_HDR, lone, L_FMT)
    sec = 6
    for blk, oblk, what in (
            ('L2', 'O2', 'the first gate fix: a marked lane rings a held doorbell at once, and once it is idle it posts '
                         'empty slots by itself, 32 at a time, until the NIC has completed what it had posted. "drain '
                         'pad off" = the doorbell without the padding'),
            ('L3', 'O3', 'the second gate fix, the one kept: every marked lane posts the same --el-drain-pad 128 empty '
                         'slots behind its mark. "drain pad 0" = the doorbell without the padding')):
        lone2 = lone_rows(R, blk)
        if lone2:
            r = ws.max_row + 2
            title(ws, r, f'{sec}. Block {blk}: block L again after {what}', 16, 44)
            r = table(ws, r + 1, L_HDR, lone2, L_FMT)
            sec += 1
        o2 = step_rows(R, (oblk,))
        if o2:
            r = ws.max_row + 2
            title(ws, r, f'{sec}. Block {oblk}: the two-SA move at 50 Mpps again with that binary (the old ring stays '
                         'fed; compare the 50 Mpps rows of table 1). Empty slots posted for the drain, each run: '
                         + ' / '.join(str(int(n(x.get('tot_sn_drain_pad')) or 0)) for k, v in R.items() if k[0] == oblk for x in v),
                  16, 30)
            table(ws, r + 1, STEP_HDR, o2, [None, '0', None, '0', '0', None, None, None, None, '0', '#,##0', '#,##0', '0',
                                            None, '0', None, '0', '0'])
            sec += 1
    for c, w in enumerate([10, 8, 36, 7, 12, 14, 14, 14, 18, 12, 12, 16, 12, 12, 12, 12, 10, 10], 1):
        ws.column_dimensions[get_column_letter(c)].width = w

    w = wb.create_sheet('Steps')
    keep = ['block', 'case', 'variant', 'target_mpps', 'tag', 'ok', 'why', 'on_handovers', 'move_gate', 'move_nic_us',
            'move_step_us', 'move_lanes', 'move_reported', 'move_off', 'move_pad', 'move_held_us', 'move_old',
            'move_drain_us', 'move_reord_a', 'move_reord_b', 'move_rx_missed', 'move_refused', 'align_lanes',
            'align_reported', 'align_off', 'align_pad', 'align_us', 'end_g0', 'end_g1', 'end_offsets_equal', 'stranded',
            'rx_lost_whole_run', 'refused_whole_run']
    text = {'block', 'case', 'variant', 'tag', 'ok', 'why', 'move_gate', 'move_old', 'end_g0', 'end_g1', 'end_offsets_equal'}
    recorded = {b: [x for k, v in R.items() if k[0] == b for x in v] for b in ('SMOKE', 'K', 'M', 'O')}
    allr = [x for b in ('SMOKE', 'M', 'O') for x in recorded[b] if x['variant'] in s2.MOVES]
    table(w, 1, keep, [[x.get(k, '') if k in text else n(x.get(k)) for k in keep] for x in allr])
    w.freeze_panes = 'A2'

    w = wb.create_sheet('Phases')
    hdr = ['block', 'case', 'variant', 'rate', 'run tag', 'phase', 'reordered A', 'reordered B', 'received A', 'received B',
           'reordered per million A', 'per million B', 'TX refused', 'RX missed', 'forwarded Mpps']
    data = []
    for b in ('M', 'O'):
        for x in recorded[b]:
            for p in PHASE:
                ra, rb, xa, xb = (n(x[f'{p}_{k}']) or 0 for k in ('reord_a', 'reord_b', 'rx_a', 'rx_b'))
                data.append([b, x['case'], x['variant'], n(x['target_mpps']), x['tag'], PHASE[p], ra, rb, xa, xb,
                             ppm(ra, xa), ppm(rb, xb), n(x[f'{p}_refused']), n(x[f'{p}_rx_missed']), n(x[f'{p}_fwd_mpps'])])
    table(w, 1, hdr, data, [None, None, None, '0', None, None, '#,##0', '#,##0', '#,##0', '#,##0', '#,##0.0', '#,##0.0',
                            '#,##0', '#,##0', '0.00'], [6, 10, 8, 6, 26, 40, 12, 12, 12, 12, 12, 12, 12, 12, 10])
    w.freeze_panes = 'A2'

    w = wb.create_sheet('Seconds')
    hdr = ['block', 'case', 'variant', 'run tag', 'second', 'reordered A', 'reordered B', 'received A', 'received B',
           'reordered per million A', 'per million B', 'TX refused (DUT)', 'RX missed (DUT)', 'forwarded Mpps (DUT)']
    table(w, 1, hdr, [])
    r = 2
    where = {}
    for b in ('M', 'O'):
        for x in rows(f'runs-{b}.csv'):
            if x['variant'] == 'k':
                continue
            r0 = r
            for sec in seconds(x['tag']):
                for c, v in enumerate([b, x['case'], x['variant'], x['tag'], sec['sec'], sec['reord_a'], sec['reord_b'],
                                       sec['rx_a'], sec['rx_b'], ppm(sec['reord_a'], sec['rx_a']),
                                       ppm(sec['reord_b'], sec['rx_b']), sec['refused'], sec['missed'], sec['fwd']], 1):
                    cell(w, r, c, v, fmt='#,##0.0' if c in (10, 11) else '0.00' if c == 14 else '#,##0' if c > 5 else None)
                r += 1
            where[x['tag']] = (r0, r - 1)
    w.freeze_panes = 'A2'
    w.column_dimensions['D'].width = 26
    # one chart per engine and rate: the first run of each move variant, both SAs
    k = 0
    for b in ('M', 'O'):
        for case in s2.CASES:
            groups = []
            for v in ('sh',) + s2.MOVES:
                tag = f'{b}_{case}_{v}_{s2.RATES[b]:g}_1'
                if tag not in where:
                    continue
                for sa, col in (('a', 10), ('b', 11)):
                    sym, _, color = MARK[(v, sa)]
                    groups.append((f'{v} SA {sa.upper()}', color, sym, col, where[tag][0], where[tag][1]))
            if groups:
                line_chart(w, f'{ENGINE[case]}, {s2.RATES[b]:g} Mpps: reordered per million received, run 1', 5, groups,
                           f'P{2 + 20 * k}', 'Reordered per million received')
                k += 1

    if lone:
        w = wb.create_sheet('Lone flow')
        keep = ['case', 'variant', 'target_mpps', 'tag', 'ok', 'why', 'on_handovers', 'move_gate', 'move_nic_us',
                'move_step_us', 'move_lanes', 'move_reported', 'move_pad', 'move_held_us', 'move_old', 'move_drain_us',
                'move_reord_a', 'move_reord_b', 'sn_max_back', 'move_rx_missed', 'move_refused', 'shared_reord_a',
                'shared_reord_b', 'after_reord_a', 'after_reord_b', 'reord_a_series', 'reord_b_series', 'gap_series',
                'missed_series', 'end_g0', 'end_g1', 'end_offsets_equal', 'stranded', 'rx_lost_whole_run',
                'refused_whole_run', 'forwarded_mpps']
        text = {'case', 'variant', 'tag', 'ok', 'why', 'move_gate', 'move_old', 'reord_a_series', 'reord_b_series',
                'gap_series', 'missed_series', 'end_g0', 'end_g1', 'end_offsets_equal'}
        keep = keep + ['tot_sn_drain_pad', 'block']
        text = text | {'block'}
        lr = [x for k, v in R.items() if k[0] in ('L', 'L2', 'L3') for x in v]
        r = table(w, 1, keep, [[x.get(k, '') if k in text else n(x.get(k)) for k in keep] for x in lr])
        w.freeze_panes = 'A2'
        # the chart's cells: mean reorders in the move's second, a column per engine and rate, a row per variant
        r += 3
        r0 = r
        combos = [(case, rate) for rate in s2.L_RATES for case in s2.CASES]
        cell(w, r, 1, 'Out of order in the move\'s second (mean of the runs)', bold=True)
        for c, (case, rate) in enumerate(combos, 2):
            cell(w, r, c, f'{ENGINE[case]}, {rate:g} Mpps', bold=True)
        for v in s2.LONES:
            r += 1
            cell(w, r, 1, LNAME[v])
            for c, (case, rate) in enumerate(combos, 2):
                rr = [x for x in R.get(('L', case, v), []) if n(x['target_mpps']) == rate]
                cell(w, r, c, mean(lone_reord(x) for x in rr) if rr else None, fmt='#,##0.0')
        bar = BarChart()
        bar.title, bar.style, bar.height, bar.width = "A lone flow's move: packets out of order in the move's second", 10, 10, 24
        bar.y_axis.title = 'Packets (mean of the runs)'
        bar.x_axis.delete = bar.y_axis.delete = False
        bar.add_data(Reference(w, min_col=2, max_col=1 + len(combos), min_row=r0, max_row=r), titles_from_data=True)
        bar.set_categories(Reference(w, min_col=1, min_row=r0 + 1, max_row=r))
        w.add_chart(bar, f'H{r0}')

    w = wb.create_sheet('Runs')
    allr = [x for b in ('SMOKE', 'SMOKEL', 'SMOKE2', 'SMOKE3', 'K', 'M', 'O', 'L', 'L2', 'O2', 'L3', 'O3')
            for x in rows(f'runs-{b}.csv')]
    keep = [c for c in s2.COLS if any(c in x for x in allr)]
    numeric = lambda v: n(v) if n(v) is not None and '/' not in str(v) else v  # noqa: E731
    table(w, 1, keep, [[numeric(x.get(k, '')) for k in keep] for x in allr])
    w.freeze_panes = 'A2'

    w = wb.create_sheet('Charts')
    table(w, 1, ['Engine, rate, variant', 'New lanes held (us)', 'Old ring drained after (us)'], [])
    r = 1
    for row in step_rows(R):
        r += 1
        cell(w, r, 1, f'{row[0]}, {row[1]:g} Mpps, {row[2]}')
        for c, key in ((2, 'move_held_us'), (3, 'move_drain_us')):
            rr = R.get(('M' if row[1] == s2.RATES['M'] else 'O', next(k for k, e in ENGINE.items() if e == row[0] and k in s2.CASES),
                        next(k for k, name in VNAME.items() if name == row[2])), [])
            vals = [n(x[key]) for x in rr if n(x[key]) is not None]
            cell(w, r, c, mean(vals) if vals else None, fmt='0.0')
    if r > 1:
        bar = BarChart()
        bar.title, bar.style, bar.height, bar.width = 'A move: how long the new lanes are held, and the old ring\'s drain', 10, 10, 26
        bar.y_axis.title = 'Microseconds (mean of the runs)'
        bar.x_axis.delete = bar.y_axis.delete = False
        bar.add_data(Reference(w, min_col=2, max_col=3, min_row=1, max_row=r), titles_from_data=True)
        bar.set_categories(Reference(w, min_col=1, min_row=2, max_row=r))
        w.add_chart(bar, 'F2')
    w.column_dimensions['A'].width = 52
    wb.save(XLSX)
    print('wrote', XLSX)


def plot(R):
    fig, axes = plt.subplots(2, 2, figsize=(13, 8.4), sharex=True)
    for i, b in enumerate(('M', 'O')):
        for j, case in enumerate(s2.CASES):
            ax = axes[i][j]
            for v in ('sh', 'mvf', 'mvs'):
                tag = f'{b}_{case}_{v}_{s2.RATES[b]:g}_1'
                sec = seconds(tag)
                if not sec:
                    continue
                for sa in ('a', 'b'):
                    _, mk, color = MARK[(v, sa)]
                    ax.plot([s['sec'] for s in sec], [(ppm(s[f'reord_{sa}'], s[f'rx_{sa}']) or 0) / 1e4 for s in sec],
                            '--' if v == 'sh' else '-', marker=mk, color='#' + color, ms=6, lw=1.3,
                            label=f"{VNAME[v]}, SA {sa.upper()}")
            for t, name, y in ((s2.T_ON, 'group 1 on', 0.99), (s2.T_MOVE, 'B moves', 0.93), (s2.T_ALIGN, 'ring 0 aligns', 0.99)):
                ax.axvline(t, color='0.6', lw=0.8, ls=':')
                ax.text(t + 0.06, y, name, transform=ax.get_xaxis_transform(), fontsize=7, va='top', color='0.3')
            ax.set_ylim(-3, 100)
            ax.set_title(f'{ENGINE[case]}, {s2.RATES[b]:g} Mpps ({s2.RATES[b] / 2:g} per SA)')
            ax.grid(alpha=0.3)
            if i == 1:
                ax.set_xlabel('Second of the run (the steps count from the first packet)')
            if j == 0:
                ax.set_ylabel('Received out of SN order (%)')
            if i == 0 and j == 1:
                ax.legend(fontsize=7, loc='center right')
    fig.suptitle('Order of each SA, second by second (run 1): a shared ring, B moved to a new ring at 5 s, ring 0 '
                 'aligned at 9 s', fontsize=11)
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot.png'), dpi=130)
    plt.close(fig)
    print('wrote plot.png')

    fig, axes = plt.subplots(2, 2, figsize=(13, 9))
    ax = axes[0][0]
    data = step_rows(R)
    gate = {VNAME['mvf']: 'fast', VNAME['mvs']: 'strict', VNAME['mvs4']: 'strict,\nhold 1000,\nrxd 4096'}
    labels = [f"{d[0]}\n{d[1]:g} Mpps\n{gate[d[2]]}" for d in data]

    def mid(s):
        v = [float(x) for x in str(s).split('-') if x not in ('', None)]
        return mean(v) if v else 0
    ax.bar([k - 0.2 for k in range(len(data))], [mid(d[6]) for d in data], 0.4, color='#1F5FAF', label='new lanes held')
    ax.bar([k + 0.2 for k in range(len(data))], [mid(d[8]) for d in data], 0.4, color='#E07B00', hatch='//',
           edgecolor='white', label='old ring drained after the update')
    ax.set_xticks(range(len(data)))
    ax.set_xticklabels(labels, fontsize=6)
    ax.set_ylabel('Microseconds')
    ax.set_title('A move: the hold and the old ring\'s drain (middle of the runs\' range)')
    ax.set_ylim(0, 1.18 * max([mid(d[6]) for d in data] + [mid(d[8]) for d in data] + [1]))
    ax.legend(fontsize=8, ncol=2, loc='upper left')
    ax.grid(axis='y', alpha=0.3)
    ax = axes[0][1]
    ax.bar([k - 0.2 for k in range(len(data))], [d[10] for d in data], 0.4, color='#B5523B', label='RX missed')
    ax.bar([k + 0.2 for k in range(len(data))], [d[11] for d in data], 0.4, color='#2E8B8B', hatch='..',
           edgecolor='white', label='TX refused (ring 0, overloaded until the move)')
    ax.set_xticks(range(len(data)))
    ax.set_xticklabels(labels, fontsize=6)
    ax.set_yscale('symlog', linthresh=10)
    ax.set_ylim(0, 3e9)
    ax.set_ylabel("Packets in the move's two seconds (worst run)")
    ax.set_title("Lost in the move's two seconds")
    ax.legend(fontsize=8, loc='upper left')
    ax.grid(axis='y', alpha=0.3)
    ax = axes[1][0]
    ld = [d for d in load_rows(R) if d[1] == s2.RATES['O']]
    for k, (p, color, hatch) in enumerate((('seconds 2-3', '#9AA0A6', ''), ('seconds 7-8', '#1F5FAF', '//'),
                                           ('seconds 11-13', '#2E8B8B', '..'))):
        bars = ax.bar([x + (k - 1) * 0.27 for x in range(len(ld))], [d[3 + k] for d in ld], 0.27, color=color,
                      hatch=hatch, edgecolor='white', label=p)
        for bar_ in bars:
            ax.text(bar_.get_x() + bar_.get_width() / 2, bar_.get_height() + 0.6, f'{bar_.get_height():.1f}',
                    ha='center', va='bottom', rotation=90, fontsize=6)
    # room above the bars for their values and for the legend, which must not cover a bar
    ax.set_ylim(0, 66)
    ax.set_yticks(range(0, 51, 10))
    ax.set_xticks(range(len(ld)))
    short = {VNAME['st']: 'own rings', VNAME['sh']: 'shared,\nno move', VNAME['mvf']: 'move,\nfast', VNAME['mvs']: 'move,\nstrict',
             VNAME['mvs4']: 'move, strict\nrxd 4096'}
    ax.set_xticklabels([f"{d[0]}\n{short[d[2]]}" for d in ld], fontsize=6)
    ax.set_ylabel('Forwarded (Mpps)')
    ax.set_title('50 Mpps offered: forwarded by phase')
    ax.legend(fontsize=8, ncol=3, loc='upper center')
    ax.grid(axis='y', alpha=0.3)
    ax = axes[1][1]
    kr = k_rows(R)
    if kr:
        ax.bar([k - 0.2 for k in range(len(kr))], [d[7] for d in kr], 0.4, color='#9AA0A6', label='finding 51')
        ax.bar([k + 0.2 for k in range(len(kr))], [d[5] for d in kr], 0.4, color='#1F5FAF', hatch='//', edgecolor='white',
               label='this build')
        for k, d in enumerate(kr):
            ax.text(k + 0.2, d[5] + 1, f'{d[5]:.1f}', ha='center', fontsize=8)
            ax.text(k - 0.2, d[7] + 1, f'{d[7]:.1f}', ha='center', fontsize=8)
        ax.set_xticks(range(len(kr)))
        ax.set_xticklabels([d[0] for d in kr])
        ax.set_ylim(0, 1.2 * max(max(d[5], d[7]) for d in kr))
        ax.legend(fontsize=8, ncol=2, loc='upper center')
    ax.set_ylabel('Busy cycles a packet at 58.95 Mpps')
    ax.set_title('The plain path: elastic loop with recovery, every lane on its own core')
    ax.grid(axis='y', alpha=0.3)
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot-detail.png'), dpi=130)
    plt.close(fig)
    print('wrote plot-detail.png')


def plot_lone(R):
    lone = lone_rows(R)
    if not lone:
        return
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.8))
    combos = [(case, rate) for rate in s2.L_RATES for case in s2.CASES]
    style = {('musq2x4', 10.0): ('#7FB0E0', ''), ('swsq2x4s', 10.0): ('#F4B66A', '//'),
             ('musq2x4', 30.0): ('#1F5FAF', '..'), ('swsq2x4s', 30.0): ('#E07B00', 'xx')}
    for ax, col, ylabel, name in ((axes[0], 9, "Packets out of order in the move's second", 'Out of order across the move'),
                                  (axes[1], 12, "Packets missed at RX in the move's seconds", 'Lost while the new lanes are held')):
        for k, (case, rate) in enumerate(combos):
            vals = [next((d[col] for d in lone if d[0] == ENGINE[case] and d[1] == rate and d[2] == LNAME[v]), 0)
                    for v in s2.LONES]
            color, hatch = style[(case, rate)]
            bars = ax.bar([x + (k - 1.5) * 0.2 for x in range(len(s2.LONES))], vals, 0.2, color=color, hatch=hatch,
                          edgecolor='white', label=f'{ENGINE[case]}, {rate:g} Mpps')
            for bar_ in bars:
                ax.text(bar_.get_x() + bar_.get_width() / 2, bar_.get_height(), f' {bar_.get_height():,.0f}', ha='center',
                        va='bottom', rotation=90, fontsize=7)
        ax.set_xticks(range(len(s2.LONES)))
        ax.set_xticklabels([LNAME[v].replace(', hold', ',\nhold').replace(', rxd', ',\nrxd') for v in s2.LONES], fontsize=8)
        ax.set_yscale('symlog', linthresh=10)
        top = max([d[col] for d in lone] + [10])
        ax.set_ylim(0, top * 60)
        ax.set_ylabel(ylabel + ' (mean of 2 runs)')
        ax.set_title(name)
        ax.grid(axis='y', alpha=0.3)
        ax.legend(fontsize=8, ncol=2, loc='upper center')
    fig.suptitle('One SA alone on its ring, moved to a new group at 4 s', fontsize=11)
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot-move.png'), dpi=130)
    plt.close(fig)
    print('wrote plot-move.png')


def plot_fix(R):
    """Block L against blocks L2 and L3: what the gate fix changed."""
    sets = [(lone_rows(R, 'L'), 'before the fix', '#9AA0A6', ''), (lone_rows(R, 'L2'), 'first fix (each lane by itself)',
                                                                  '#E0A040', '..'),
            (lone_rows(R, 'L3'), 'second fix (the same pad on every lane)', '#1F5FAF', '//')]
    sets = [x for x in sets if x[0]]
    if len(sets) < 2:
        return
    names = ['fast gate', 'strict, hold 300 us', 'strict, hold 1000 us']
    fig, axes = plt.subplots(1, 4, figsize=(19, 4.8))
    panels = ((9, "Packets out of order in the move's second", 'Out of order at the move, mu_sq', 'mu_sq', None, True),
              (6, 'New lanes held (us)', 'How long the new lanes are held', None, None, False),
              (11, "Packets missed at RX in the move's seconds", 'Lost in the move\'s seconds, 30 Mpps (median of 4 runs)',
               None, 30.0, True),
              (17, "Runs with the old ring's lanes at one offset (%)", 'The old ring in step at the end', None, None,
               False))

    def val(rows_, name, col, eng, rate):
        rr = [d for d in rows_ if d[2] == name and (eng is None or d[0] == eng) and (rate is None or d[1] == rate)]
        if col == 6:   # a range text: its middle
            v = [mean(float(x) for x in str(d[col]).split('-')) for d in rr if d[col] != '']
        elif col == 17:
            v = [100.0 * sum(d[col] for d in rr) / max(1, sum(d[3] for d in rr))] if rr else []
        elif col == 11:  # the runs' own values: their median (one run in 80 had a loss burst of another kind)
            runs = sorted(float(x.replace(',', '')) for d in rr for x in str(d[col]).split(' / ') if x)
            return (runs[(len(runs) - 1) // 2] + runs[len(runs) // 2]) / 2 if runs else 0
        else:
            v = [d[col] for d in rr]
        return mean(v) if v else 0

    def worst(rows_, name, eng, rate):
        rr = [d for d in rows_ if d[2] == name and (eng is None or d[0] == eng) and (rate is None or d[1] == rate)]
        return max([float(x.replace(',', '')) for d in rr for x in str(d[11]).split(' / ') if x] + [0])

    w = 0.8 / len(sets)
    for ax, (col, ylabel, name, eng, rate, log) in zip(axes, panels):
        for k, (rows_, label, color, hatch) in enumerate(sets):
            vals = [val(rows_, nm, col, eng, rate) for nm in names]
            bars = ax.bar([x + (k - (len(sets) - 1) / 2) * w for x in range(len(names))], vals, w, color=color, hatch=hatch,
                          edgecolor='white', label=label)
            for bar_, nm in zip(bars, names):
                text = f' {bar_.get_height():,.0f}'
                if col == 11 and worst(rows_, nm, eng, rate) > 2 * bar_.get_height() + 10:
                    text += f' (one run {worst(rows_, nm, eng, rate):,.0f})'
                ax.text(bar_.get_x() + bar_.get_width() / 2, bar_.get_height(), text, ha='center', va='bottom',
                        rotation=90, fontsize=7)
        ax.set_xticks(range(len(names)))
        ax.set_xticklabels([x.replace(', hold', ',\nhold') for x in names], fontsize=8)
        top = max([val(r_, nm, col, eng, rate) for r_, *_ in sets for nm in names] + [10])
        if log:
            ax.set_yscale('symlog', linthresh=10)
            ax.set_ylim(0, top * 400)
        else:
            ax.set_ylim(0, top * 1.55)
        ax.set_ylabel(ylabel + ('' if col in (11, 17) else ' (mean)'))
        ax.set_title(name, fontsize=10)
        ax.grid(axis='y', alpha=0.3)
        ax.legend(fontsize=7, loc='upper center')
    fig.suptitle("A lone flow's move before and after the gate fixes (both engines and both rates unless a panel says "
                 'otherwise)', fontsize=11)
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot-move-fix.png'), dpi=130)
    plt.close(fig)
    print('wrote plot-move-fix.png')


if __name__ == '__main__':
    R_ = load()
    build(R_)
    plot(R_)
    plot_lone(R_)
    plot_fix(R_)
