#!/usr/bin/env python3
"""Workbook and plots of the R1 throughput test: ../../r1-throughput-2026-11-21.xlsx (Summary, Points, Pass counts,
Overload, Slot budget, Runs, Charts; values only, native charts) and ../plot.png (maxima), ../plot-detail.png
(overload) and ../plot-slots.png (where the ring's slots went under overload, R1 on)."""
import csv
import os
import re
from collections import defaultdict
from statistics import mean

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart import BarChart, Reference, ScatterChart, Series  # noqa: E402
from openpyxl.chart.marker import Marker  # noqa: E402
from openpyxl.styles import Alignment, Font, PatternFill  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
XLSX = os.path.join(os.path.dirname(ROOT), 'r1-throughput-2026-11-21.xlsx')
CASES = [('musq2x2', 'mu_sq 2x2', '1F5FAF'), ('swsq2x2s', 'stride 2x2', 'E07B1A')]
WORKS = ['fixed:0', 'fixed:100']
R1S = ['off', 'on']
# a unique marker per line: (case, r1) -> excel symbol, matplotlib marker
MARK = {('musq2x2', 'off'): ('circle', 'o'), ('musq2x2', 'on'): ('square', 's'),
        ('swsq2x2s', 'off'): ('triangle', '^'), ('swsq2x2s', 'on'): ('diamond', 'D')}
HEAD = PatternFill('solid', fgColor='E8E8E4')
# slot budget lines: (case, series) -> excel symbol, matplotlib marker
SMARK = {('musq2x2', 'posted'): ('circle', 'o'), ('musq2x2', 'empty'): ('square', 's'),
         ('swsq2x2s', 'posted'): ('triangle', '^'), ('swsq2x2s', 'empty'): ('diamond', 'D'), ('ref', 'offered'): ('x', 'x')}
BUDGET = [('wire', 'Offered on the wire'), ('nic_drop', 'NIC RX dropped (out of buffer)'), ('app_rx', 'App RX'),
          ('posted', 'Packets posted'), ('empty', 'Empty slots posted'), ('freed', 'Freed by R1 (no room)'),
          ('short', 'Short skip calls'), ('slots', 'Slots posted (packets + empty)')]


def rows(name):
    p = os.path.join(ROOT, name)
    return list(csv.DictReader(open(p))) if os.path.exists(p) else []


def n(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def r1_of(knob):
    return 'on' if 'r1=on' in (knob or '') else 'off'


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


def load():
    pts = {}
    for p in rows('points-TP.csv'):
        pts[(p['case'], p['work'], r1_of(p['knob']))] = p
    lad = defaultdict(list)
    for r in rows('runs-TPL.csv'):
        m = re.search(r'_x([\d.]+)_(\d+)$', r['tag'])
        if m:
            lad[(r['case'], r['work'], r1_of(r['knob']), float(m[1]))].append(r)
    strict = rows('runs-TP.csv')
    return pts, lad, strict


def steady_rates(tag):
    """Mean per-second rates (M/s) over the steady windows of one run's DUT CSV: windows with the wire rate >= 98 %
    of the run's top window, the first and last of them dropped (the template's steady rule)."""
    p = os.path.join(ROOT, 'raw', f'dut_{tag}.csv')
    if not os.path.exists(p):
        return None
    a, ws = defaultdict(lambda: defaultdict(float)), {}
    core = {'rx_packets': 'app_rx', 'tx_packets': 'posted', 'tx_skips': 'empty', 'tx_drops': 'freed',
            'sn_skip_short': 'short', 'sn_rebase': 'rebase'}
    xst = {'rx_phy_packets': 'wire', 'rx_out_of_buffer': 'nic_drop'}
    for r in csv.DictReader(open(p)):
        if r['is_final'] == '1':
            continue
        w = int(r['window_index'])
        ws[w] = n(r['window_s'])
        if r['scope'] == 'core' and r['metric'] in core:
            a[w][core[r['metric']]] += n(r['delta'])
        elif r['scope'] == 'xstat' and r['metric'] in xst:
            a[w][xst[r['metric']]] += n(r['rate']) * ws[w]
    top = max((a[w]['wire'] / ws[w] for w in a if ws[w]), default=0)
    st = [w for w in sorted(a) if ws[w] and a[w]['wire'] / ws[w] >= 0.98 * top][1:-1]
    if not st:
        return None
    out = {k: mean(a[w][k] / ws[w] for w in st) / 1e6 for k in ('wire', 'nic_drop', 'app_rx', 'posted', 'empty',
                                                                   'freed', 'short')}
    out['slots'] = out['posted'] + out['empty']
    out['rebase'] = sum(a[w]['rebase'] for w in a)
    return out


def budget_agg(lad):
    out = {}
    for k, rr in lad.items():
        xs = [x for x in (steady_rates(r['tag']) for r in rr) if x]
        if xs:
            out[k] = {key: mean(x[key] for x in xs) for key in xs[0]}
            out[k]['runs'] = len(xs)
    return out


def pass_counts(strict, lad):
    """Per (case, work, R1, target): runs, template passes, passes with 0 reorders, whole-run clean (finding 35)."""
    d = defaultdict(list)
    for r in strict + [r for rr in lad.values() for r in rr]:
        d[(r['case'], r['work'], r1_of(r['knob']), round(n(r['target_mpps']), 2))].append(r)
    out = {}
    for k, rr in d.items():
        out[k] = dict(runs=len(rr), tp=sum(r['verdict'] == 'True' for r in rr),
                      ordered=sum(r['verdict'] == 'True' and n(r['sn_reorders']) == 0 for r in rr),
                      whole=sum(r.get('finding35_pass') == 'True' for r in rr))
    return out


def overload_agg(lad):
    out = {}
    for k, rr in lad.items():
        out[k] = dict(
            runs=len(rr), target=mean(n(r['target_mpps']) for r in rr), offered=mean(n(r['offered_mpps']) for r in rr),
            fwd=mean(n(r['forwarded_mpps']) for r in rr),
            ppm=mean(1e4 * n(r['sn_reorder_pct']) for r in rr), back=max(n(r['sn_max_back']) for r in rr),
            stranded=max(n(r['stranded']) for r in rr), refused=mean(n(r['refused_whole_run']) for r in rr),
            rxlost=mean(n(r['rx_lost_whole_run']) for r in rr), gap=mean(n(r.get('tot_sn_gap_slots')) for r in rr),
            skips=mean(n(r.get('tot_tx_skips')) for r in rr), short=mean(n(r.get('tot_sn_skip_short')) for r in rr),
            late=max(n(r.get('tot_sn_late')) for r in rr), cpu=mean(n(r['cpu_avg']) for r in rr),
            cyc=mean(n(r['cyc_per_pkt']) for r in rr),
            verdict=f"{sum(r.get('verdict') == 'True' for r in rr)}/{len(rr)}")
    return out


def build(pts, lad, strict):
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    cell(ws, 1, 1, 'R1 (--sn-recovery) throughput, 2026-11-21: 2 rings x 2 lanes (4 DUT cores), 2 NIC-ESP SAs, 162 B on '
                   'the wire, ESP kept to the app. Strict max = steady 1 s windows without TX refusals, RX misses or NIC '
                   'discards, offered >= 98 % (template verdict); cost = max(R1 on) / max(R1 off) - 1.', bold=True,
         wrap=True)
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=14)
    ws.row_dimensions[1].height = 40
    hdr = ['Case', 'Work', 'Max R1 off (Mpps)', 'Max R1 on (Mpps)', 'Cost', 'Busy cyc/pkt off', 'Busy cyc/pkt on',
           'CPU % off', 'CPU % on', 'First fail off', 'First fail on', 'Runs off', 'Runs on', 'Generator-bound']
    data = []
    for case, label, _ in CASES:
        for work in WORKS:
            a, b = pts.get((case, work, 'off')), pts.get((case, work, 'on'))
            if not a and not b:
                continue
            ma, mb = n(a['max_mpps']) if a else None, n(b['max_mpps']) if b else None
            data.append([label, work, ma, mb, (mb / ma - 1) if ma and mb else None,
                         n(a['cyc_per_pkt']) if a else None, n(b['cyc_per_pkt']) if b else None,
                         n(a['cpu_avg']) if a else None, n(b['cpu_avg']) if b else None,
                         f"{a['first_fail_mpps']} {a['first_fail_limit']}" if a else '',
                         f"{b['first_fail_mpps']} {b['first_fail_limit']}" if b else '',
                         int(n(a['runs'])) if a else None, int(n(b['runs'])) if b else None,
                         ' '.join(x for x, p in (('off', a), ('on', b)) if p and p['generator_bound'] == 'True')])
    table(ws, 3, hdr, data, [None, None, '0.00', '0.00', '0.0%', '0', '0', '0.0', '0.0', None, None, '0', '0', None],
          [11, 9, 9, 9, 7, 9, 9, 7, 7, 14, 14, 6, 6, 9])

    ws2 = wb.create_sheet('Points')
    keys = list(next(iter(pts.values())).keys()) if pts else []
    table(ws2, 1, keys, [[p[k] for k in keys] for p in pts.values()])

    pc = pass_counts(strict, lad)
    wp = wb.create_sheet('Pass counts')
    cell(wp, 1, 1, 'Every run at each offered rate, strict search and overload ladder together. Template pass = the '
                   'verdict that set the maxima; in order = template pass with 0 reorders at the requester; whole run '
                   '= finding 35 rule (no TX refusal or RX loss in the whole run, and 0 reorders).', bold=True, wrap=True)
    wp.merge_cells(start_row=1, start_column=1, end_row=1, end_column=8)
    wp.row_dimensions[1].height = 40
    data = []
    for (case, work, r1, t), c in sorted(pc.items()):
        data.append([dict((x, l) for x, l, _ in CASES)[case], work, r1, t, c['runs'], c['tp'], c['ordered'], c['whole']])
    table(wp, 3, ['Case', 'Work', 'R1', 'Offered target (Mpps)', 'Runs', 'Template pass', 'Pass in order',
                  'Whole run clean'], data, [None, None, None, '0.00', '0', '0', '0', '0'], [11, 9, 5, 10, 6, 9, 9, 9])

    ov = overload_agg(lad)
    bg = budget_agg(lad)
    wsb = wb.create_sheet('Slot budget')
    cell(wsb, 1, 1, 'Where the ring\'s slots went: mean per-second rates (M/s) over the steady windows of the overload '
                    'ladder runs, mean of the runs. Under R1 every SN takes a slot: packets posted + empty slots = '
                    'offered, unless the ring cannot post empty slots that fast.', bold=True, wrap=True)
    wsb.merge_cells(start_row=1, start_column=1, end_row=1, end_column=14)
    wsb.row_dimensions[1].height = 40
    data = []
    for (case, work, r1, f), b in sorted(bg.items()):
        data.append([dict((x, l) for x, l, _ in CASES)[case], work, r1, f] + [b[k] for k, _ in BUDGET] +
                    [b['rebase'], b['runs']])
    table(wsb, 3, ['Case', 'Work', 'R1', 'x max'] + [t for _, t in BUDGET] + ['SN rebases (sum)', 'Runs'], data,
          [None, None, None, '0.00'] + ['0.00'] * len(BUDGET) + ['0', '0'], [11, 9, 5, 6] + [11] * len(BUDGET) + [8, 5])

    ws3 = wb.create_sheet('Overload')
    hdr = ['Case', 'Work', 'R1', 'x max', 'Target Mpps', 'Offered Mpps', 'Forwarded Mpps', 'Reorders ppm',
           'SN max back', 'Stranded (max)', 'TX refused', 'RX lost', 'SN gap slots', 'Slots skipped', 'Skip short',
           'Late (max)', 'CPU %', 'Busy cyc/pkt', 'Template pass', 'Runs']
    data = []
    for (case, work, r1, f), s in sorted(ov.items()):
        label = dict((c, l) for c, l, _ in CASES)[case]
        data.append([label, work, r1, f, s['target'], s['offered'], s['fwd'], s['ppm'], s['back'], s['stranded'],
                     s['refused'], s['rxlost'], s['gap'], s['skips'], s['short'], s['late'], s['cpu'], s['cyc'],
                     s['verdict'], s['runs']])
    table(ws3, 1, hdr, data, [None, None, None, '0.00', '0.00', '0.00', '0.00', '#,##0', '#,##0', '#,##0', '#,##0',
                              '#,##0', '#,##0', '#,##0', '#,##0', '#,##0', '0.0', '0', None, '0'])

    ws4 = wb.create_sheet('Runs')
    allr = strict + [r for k in sorted(lad) for r in lad[k]]
    keys = list(allr[0].keys()) if allr else []
    table(ws4, 1, keys, [[r.get(k) for k in keys] for r in allr])

    # charts: data blocks on a Charts sheet
    wc = wb.create_sheet('Charts')
    cell(wc, 1, 1, 'Max lossless Mpps', bold=True, fill=HEAD)
    cell(wc, 1, 2, 'R1 off', bold=True, fill=HEAD)
    cell(wc, 1, 3, 'R1 on', bold=True, fill=HEAD)
    r = 2
    for case, label, _ in CASES:
        for work in WORKS:
            cell(wc, r, 1, f'{label} {work}')
            for c, r1 in enumerate(R1S, 2):
                p = pts.get((case, work, r1))
                cell(wc, r, c, n(p['max_mpps']) if p else None)
            r += 1
    ch = BarChart()
    ch.type = 'col'
    ch.title = 'Strict max: R1 off vs on'
    ch.y_axis.title = 'max lossless Mpps'
    ch.x_axis.title = 'case, work'
    ch.height, ch.width = 8, 16
    ch.add_data(Reference(wc, min_col=2, max_col=3, min_row=1, max_row=r - 1), titles_from_data=True)
    ch.set_categories(Reference(wc, min_col=1, min_row=2, max_row=r - 1))
    for s, color in zip(ch.series, ('9AA7B5', '2E4A6B')):
        s.graphicalProperties.solidFill = color
    wc.add_chart(ch, 'H1')
    row0 = r + 2
    metrics = [('fwd', 'Forwarded Mpps'), ('ppm', 'Reorders ppm (requester ESP SN)'), ('stranded', 'Stranded (max)')]
    anchor_row = 18
    for work in WORKS:
        for key, title in metrics:
            # block: x factor in col A, one y column per (case, r1)
            factors = sorted({f for (c, w, r1, f) in ov if w == work})
            if not factors:
                continue
            cell(wc, row0, 1, f'{title}, {work}: x max', bold=True, fill=HEAD)
            series = [(case, r1) for case, _, _ in CASES for r1 in R1S]
            for j, (case, r1) in enumerate(series, 2):
                cell(wc, row0, j, f"{dict((c, l) for c, l, _ in CASES)[case]} R1 {r1}", bold=True, fill=HEAD)
            for i, f in enumerate(factors, row0 + 1):
                cell(wc, i, 1, f)
                for j, (case, r1) in enumerate(series, 2):
                    s = ov.get((case, work, r1, f))
                    cell(wc, i, j, round(s[key], 3) if s else None)
            sc = ScatterChart()
            sc.title = f'{title}, {work}'
            sc.style = 13
            sc.x_axis.title = 'offered, x the point\'s own max'
            sc.y_axis.title = title
            sc.height, sc.width = 8, 16
            xs = Reference(wc, min_col=1, min_row=row0 + 1, max_row=row0 + len(factors))
            for j, (case, r1) in enumerate(series, 2):
                ys = Reference(wc, min_col=j, min_row=row0, max_row=row0 + len(factors))
                s = Series(ys, xs, title_from_data=True)
                color = dict((c, col) for c, _, col in CASES)[case]
                s.marker = Marker(symbol=MARK[(case, r1)][0], size=7)
                s.marker.graphicalProperties.solidFill = color
                s.marker.graphicalProperties.line.solidFill = color
                s.graphicalProperties.line.solidFill = color
                s.graphicalProperties.line.width = 20000
                if r1 == 'off':
                    s.graphicalProperties.line.dashStyle = 'dash'
                sc.series.append(s)
            wc.add_chart(sc, f'H{anchor_row}')
            anchor_row += 17
            row0 += len(factors) + 3
    # slot budget charts (R1 on): packets posted and empty slots against the offered rate
    for work in WORKS:
        cell(wc, row0, 1, f'Slot budget, {work}, R1 on', bold=True, fill=HEAD)
        sc = ScatterChart()
        sc.title = f'Slots under overload with R1 on, {work}'
        sc.style = 13
        sc.x_axis.title = 'offered Mpps (wire)'
        sc.y_axis.title = 'M slots/s'
        sc.height, sc.width = 8, 16
        r = row0 + 1
        allx = []
        for case, label, color in CASES:
            fs = sorted(f for (c, w, r1, f) in bg if c == case and w == work and r1 == 'on')
            if not fs:
                continue
            cell(wc, r, 1, f'{label}: offered', bold=True, fill=HEAD)
            cell(wc, r, 2, f'{label} packets posted', bold=True, fill=HEAD)
            cell(wc, r, 3, f'{label} empty slots', bold=True, fill=HEAD)
            for i, f in enumerate(fs, r + 1):
                b = bg[(case, work, 'on', f)]
                cell(wc, i, 1, round(b['wire'], 3))
                cell(wc, i, 2, round(b['posted'], 3))
                cell(wc, i, 3, round(b['empty'], 3))
                allx.append(b['wire'])
            xs = Reference(wc, min_col=1, min_row=r + 1, max_row=r + len(fs))
            for col, kind in ((2, 'posted'), (3, 'empty')):
                s_ = Series(Reference(wc, min_col=col, min_row=r, max_row=r + len(fs)), xs, title_from_data=True)
                s_.marker = Marker(symbol=SMARK[(case, kind)][0], size=7)
                s_.marker.graphicalProperties.solidFill = color
                s_.marker.graphicalProperties.line.solidFill = color
                s_.graphicalProperties.line.solidFill = color
                s_.graphicalProperties.line.width = 20000
                if kind == 'empty':
                    s_.graphicalProperties.line.dashStyle = 'dash'
                sc.series.append(s_)
            r += len(fs) + 2
        if allx:
            cell(wc, r, 1, 'offered', bold=True, fill=HEAD)
            cell(wc, r, 2, 'offered (one slot per SN)', bold=True, fill=HEAD)
            for i, x in enumerate((min(allx), max(allx)), r + 1):
                cell(wc, i, 1, round(x, 3))
                cell(wc, i, 2, round(x, 3))
            s_ = Series(Reference(wc, min_col=2, min_row=r, max_row=r + 2), Reference(wc, min_col=1, min_row=r + 1,
                                                                                    max_row=r + 2), title_from_data=True)
            s_.marker = Marker(symbol=SMARK[('ref', 'offered')][0], size=7)
            s_.marker.graphicalProperties.line.solidFill = '7F7F7F'
            s_.graphicalProperties.line.solidFill = '7F7F7F'
            s_.graphicalProperties.line.dashStyle = 'sysDot'
            sc.series.append(s_)
            r += 4
        wc.add_chart(sc, f'H{anchor_row}')
        anchor_row += 17
        row0 = r + 1
    wb.save(XLSX)
    return ov, bg


def plot_slots(bg):
    fig, axes = plt.subplots(1, len(WORKS), figsize=(13, 4.6))
    for wi, work in enumerate(WORKS):
        ax = axes[wi]
        allx = []
        for case, label, color in CASES:
            fs = sorted(f for (c, w, r1, f) in bg if c == case and w == work and r1 == 'on')
            if not fs:
                continue
            bs = [bg[(case, work, 'on', f)] for f in fs]
            xs = [b['wire'] for b in bs]
            allx += xs
            ax.plot(xs, [b['posted'] for b in bs], marker=SMARK[(case, 'posted')][1], color='#' + color, linestyle='-',
                    label=f'{label}: packets posted')
            ax.plot(xs, [b['empty'] for b in bs], marker=SMARK[(case, 'empty')][1], color='#' + color, linestyle='--',
                    label=f'{label}: empty slots')
        if allx:
            lo, hi = min(allx), max(allx)
            ax.plot([lo, hi], [lo, hi], marker=SMARK[('ref', 'offered')][1], color='#7F7F7F', linestyle=':',
                    label='offered = one slot per SN')
        ax.set_title(f'R1 on, {work}', fontsize=10)
        ax.set_xlabel('offered Mpps (wire)', fontsize=8)
        ax.set_ylabel('M slots/s (steady windows)', fontsize=8)
        ax.grid(alpha=0.3)
        ax.legend(fontsize=7)
    fig.suptitle('Where the ring\'s slots went under overload (overload ladder, 2 runs per point, means)', fontsize=11)
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot-slots.png'), dpi=120)


def plots(pts, ov):
    fig, ax = plt.subplots(figsize=(9, 4.2))
    labels, off, on = [], [], []
    for case, label, _ in CASES:
        for work in WORKS:
            labels.append(f'{label}\n{work}')
            off.append(n(pts.get((case, work, 'off'), {}).get('max_mpps')))
            on.append(n(pts.get((case, work, 'on'), {}).get('max_mpps')))
    x = range(len(labels))
    b1 = ax.bar([i - 0.2 for i in x], off, 0.4, label='R1 off', color='#9AA7B5', edgecolor='black', linewidth=0.5)
    b2 = ax.bar([i + 0.2 for i in x], on, 0.4, label='R1 on', color='#2E4A6B', hatch='//', edgecolor='black',
                linewidth=0.5)
    for bars in (b1, b2):
        for b in bars:
            ax.annotate(f'{b.get_height():g}', (b.get_x() + b.get_width() / 2, b.get_height()), ha='center',
                        va='bottom', fontsize=8)
    ax.set_xticks(list(x))
    ax.set_xticklabels(labels, fontsize=8)
    ax.set_ylabel('max lossless Mpps')
    ax.set_title('Strict max with and without --sn-recovery (2 rings x 2 lanes, 162 B)', fontsize=10)
    ax.legend(fontsize=8)
    ax.grid(axis='y', alpha=0.3)
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot.png'), dpi=130)

    metrics = [('fwd', 'Forwarded Mpps'), ('ppm', 'Reorders (ppm)'), ('stranded', 'Stranded (max)')]
    fig, axes = plt.subplots(len(WORKS), len(metrics), figsize=(15, 8))
    for wi, work in enumerate(WORKS):
        for mi, (key, title) in enumerate(metrics):
            ax = axes[wi][mi]
            for case, label, color in CASES:
                for r1 in R1S:
                    fs = sorted(f for (c, w, r, f) in ov if c == case and w == work and r == r1)
                    if not fs:
                        continue
                    ys = [ov[(case, work, r1, f)][key] for f in fs]
                    ax.plot(fs, ys, marker=MARK[(case, r1)][1], color='#' + color, linestyle='-' if r1 == 'on' else '--',
                            label=f'{label} R1 {r1}')
            ax.set_title(f'{title}, {work}', fontsize=10)
            ax.set_xlabel("offered, x the point's own max", fontsize=8)
            ax.grid(alpha=0.3)
            if key == 'ppm':
                ax.set_yscale('symlog', linthresh=10)
    axes[0][0].legend(fontsize=8)
    fig.suptitle('Overload ladder with and without --sn-recovery (2 runs per point, means; stranded = max)', fontsize=11)
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot-detail.png'), dpi=120)


def main():
    pts, lad, strict = load()
    ov, bg = build(pts, lad, strict)
    plots(pts, ov)
    plot_slots(bg)
    print(f'wrote {XLSX}, plot.png, plot-detail.png, plot-slots.png')
    for (case, work, r1, f), b in sorted(bg.items()):
        print(f"  budget {case:9s} {work:10s} R1 {r1:3s} x{f:<4g} " + ' '.join(f"{k} {b[k]:6.2f}" for k, _ in BUDGET) +
              f" rebase {b['rebase']:.0f}")
    for (case, work, r1, t), c in sorted(pass_counts(strict, lad).items()):
        print(f"  pass {case:9s} {work:10s} R1 {r1:3s} {t:7.2f}: {c['tp']}/{c['runs']} template, {c['ordered']} in "
              f"order, {c['whole']} whole run")
    for case, label, _ in CASES:
        for work in WORKS:
            a, b = pts.get((case, work, 'off')), pts.get((case, work, 'on'))
            if a and b:
                ma, mb = n(a['max_mpps']), n(b['max_mpps'])
                print(f"{label:11s} {work:10s} max off {ma:6.2f} on {mb:6.2f} cost {100 * (mb / ma - 1):+5.1f}% | cyc "
                      f"{n(a['cyc_per_pkt']):4.0f} -> {n(b['cyc_per_pkt']):4.0f} | cpu {n(a['cpu_avg']):5.1f} -> "
                      f"{n(b['cpu_avg']):5.1f} | fail {a['first_fail_limit']} / {b['first_fail_limit']}")
    for (case, work, r1, f), s in sorted(ov.items()):
        print(f"  {case:9s} {work:10s} R1 {r1:3s} x{f:<4g} off {s['offered']:6.2f} fwd {s['fwd']:6.2f} ppm "
              f"{s['ppm']:8.0f} back {s['back']:7.0f} strand {s['stranded']:6.0f} refused {s['refused']:9.0f} rxlost "
              f"{s['rxlost']:9.0f} gap {s['gap']:9.0f} skips {s['skips']:9.0f} short {s['short']:6.0f} late "
              f"{s['late']:4.0f} cpu {s['cpu']:5.1f} pass {s['verdict']}")


if __name__ == '__main__':
    main()
