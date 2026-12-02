#!/usr/bin/env python3
"""Workbook and plots of the sw-sq synchronisation campaign (2026-11-30): docs/results/swsq-sync-2026-11-30.xlsx and,
in the campaign directory, plot.png (the extra cycles a packet against the sharers and the burst) and plot-detail.png
(the fits, the counters, the strict maxima). Plain values, native charts on those cells, a unique marker per line.
Reads analysis.json (analyze.py), runs.csv, points-T.csv, linecost.csv and lines.csv (c2c_lines.py)."""
import csv
import json
import os
import subprocess
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart import BarChart, LineChart, Reference, ScatterChart, Series  # noqa: E402
from openpyxl.chart.marker import Marker  # noqa: E402
from openpyxl.styles import Font, PatternFill  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RESULTS = os.path.dirname(ROOT)
XLSX = os.path.join(RESULTS, 'swsq-sync-2026-11-30.xlsx')
HEAD = PatternFill('solid', fgColor='E8E8E4')
XL_MK = ['circle', 'square', 'triangle', 'diamond', 'x', 'star', 'plus', 'dash']
MPL_MK = ['o', 's', '^', 'D', 'x', '*', '+', 'v', 'P', 'h', '<', '>']
COLORS = ['2563eb', 'ea7a1e', '0e9aa7', '7c3aed', 'c2410c', '15803d', 'be185d', '525252']
C_DESIGN = {'musq': '#2563eb', 'stride': '#ea7a1e', 'claims': '#7c3aed', 'plain': '#0e9aa7', 'sw': '#7c3aed',
            'musqdb': '#15803d'}
L_DESIGN = {'musq': 'mu_sq', 'stride': 'sw-sq stride', 'claims': 'sw-sq claims', 'plain': 'plain SQs',
            'sw': 'sw-sq claims', 'musqdb': 'mu_sq, --db-wqes 128'}


def rows_of(path):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


def cell(v):
    if isinstance(v, float):
        return round(v, 4)
    return v


def sheet(wb, name, cols, rows, widths=None, note=None):
    """A table at the top of a new sheet; returns the sheet, its first data row and its last."""
    ws = wb.create_sheet(name)
    r0 = 1
    if note:
        for ln in note:
            ws.cell(row=r0, column=1, value=ln)
            r0 += 1
        r0 += 1
    for j, (key, title) in enumerate(cols, 1):
        c = ws.cell(row=r0, column=j, value=title)
        c.font = Font(bold=True)
        c.fill = HEAD
        ws.column_dimensions[get_column_letter(j)].width = (widths or {}).get(key, max(11, min(34, len(title) + 2)))
    for i, r in enumerate(rows, r0 + 1):
        for j, (key, _) in enumerate(cols, 1):
            ws.cell(row=i, column=j, value=cell(r.get(key)))
    ws.freeze_panes = ws.cell(row=r0 + 1, column=1)
    return ws, r0 + 1, r0 + len(rows)


def style(series, i, line=True):
    series.marker = Marker(symbol=XL_MK[i % len(XL_MK)], size=7)
    series.marker.graphicalProperties.solidFill = COLORS[i % len(COLORS)]
    series.marker.graphicalProperties.line.solidFill = COLORS[i % len(COLORS)]
    series.graphicalProperties.line.solidFill = COLORS[i % len(COLORS)]
    if not line:
        series.graphicalProperties.line.noFill = True
    series.smooth = False


def pivot(wb, name, title, xs, xname, series, note=None):
    """A small table x | series... on its own sheet with a line chart on it. series: [(label, [y per x])]."""
    ws = wb.create_sheet(name)
    r0 = 1
    for ln in note or []:
        ws.cell(row=r0, column=1, value=ln)
        r0 += 1
    r0 += 1 if note else 0
    ws.cell(row=r0, column=1, value=xname).font = Font(bold=True)
    for j, (label, _) in enumerate(series, 2):
        ws.cell(row=r0, column=j, value=label).font = Font(bold=True)
        ws.column_dimensions[get_column_letter(j)].width = max(12, len(label) + 2)
    for i, x in enumerate(xs, r0 + 1):
        ws.cell(row=i, column=1, value=x)
        for j, (_, ys) in enumerate(series, 2):
            ws.cell(row=i, column=j, value=cell(ys[i - r0 - 1]))
    ch = LineChart()
    ch.title, ch.height, ch.width = title, 9, 17
    ch.y_axis.title, ch.x_axis.title = title.split(':')[0], xname
    ch.x_axis.delete = ch.y_axis.delete = False
    for j, _ in enumerate(series, 2):
        s = Series(Reference(ws, min_col=j, min_row=r0 + 1, max_row=r0 + len(xs)),
                   title=ws.cell(row=r0, column=j).value)
        style(s, j - 2)
        ch.series.append(s)
    ch.set_categories(Reference(ws, min_col=1, min_row=r0 + 1, max_row=r0 + len(xs)))
    ws.add_chart(ch, ws.cell(row=r0 + len(xs) + 2, column=1).coordinate)
    return ws


def bars(ws, anchor, title, ytitle, cat_col, val_cols, r0, r1, stacked=False):
    ch = BarChart()
    ch.type, ch.title, ch.height, ch.width = 'col', title, 9, 17
    ch.y_axis.title = ytitle
    ch.x_axis.delete = ch.y_axis.delete = False
    if stacked:
        ch.grouping, ch.overlap = 'stacked', 100
    for i, col in enumerate(val_cols):
        s = Series(Reference(ws, min_col=col, min_row=r0, max_row=r1), title=ws.cell(row=r0 - 1, column=col).value)
        s.graphicalProperties.solidFill = COLORS[i % len(COLORS)]
        ch.series.append(s)
    ch.set_categories(Reference(ws, min_col=cat_col, min_row=r0, max_row=r1))
    ws.add_chart(ch, anchor)


def get(rows, **kw):
    return [r for r in rows if all(r.get(k) == v for k, v in kw.items())]


def one(rows, key, **kw):
    r = get(rows, **kw)
    return r[0].get(key) if r else None


def main():
    subprocess.run([sys.executable, os.path.join(HERE, 'analyze.py')], check=True)
    A = json.load(open(os.path.join(ROOT, 'analysis.json')))
    K, N, T = A['K'], A['N'], A['T']
    rates = sorted({r['rate_core'] for r in K + N})
    bursts = sorted({r['burst'] for r in K + N})
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    ws.column_dimensions['A'].width = 120
    lines = ['sw-sq synchronisation cost, 2026-11-30 (docs/results/swsq-sync-2026-11-30, finding 66)',
             'DUT danger51, MUSQ_BUILD=o3el, 128 B, 1 packet per WQE, accumulate mode. Cycles are the app\'s busy TSC '
             'cycles a packet, packet-weighted over the cores that received.',
             'K: one sw-sq SQ of 8 queues (claims), k of them fed, against plain SQs with the same steering.',
             'N: one ring of N queues behind the NIC\'s SN round robin: sw-sq stride and claims against mu_sq without '
             '--db-wqes.',
             'T: strict maxima (3 of 3) in the configuration of record where the cores limit.',
             'A send pass is one rte_eth_tx_burst call = one sw-sq claim. Fit: cycles/pkt = a + c x passes/pkt.',
             'Counters are perf stat on the active lane CPUs for 4 s of the steady part (counting, not sampling).',
             'Sheets: K, N (points), K split, N split (the fits per send pass), T, Bridge, Idle, Linecost, Lines '
             '(perf c2c), the chart sheets, Runs.']
    for i, ln in enumerate(lines, 1):
        ws.cell(row=i, column=1, value=ln)
    ws['A1'].font = Font(bold=True, size=12)
    row = len(lines) + 2

    def block(title, heads, data):
        nonlocal row
        ws.cell(row=row, column=1, value=title).font = Font(bold=True)
        row += 1
        for j, h in enumerate(heads, 2):
            c = ws.cell(row=row, column=j, value=h)
            c.font, c.fill = Font(bold=True), HEAD
            ws.column_dimensions[get_column_letter(j)].width = 22
        for d in data:
            row += 1
            for j, v in enumerate(d, 2):
                ws.cell(row=row, column=j, value=cell(v))
        row += 2

    block('Cycles a send pass, sw-sq stride over mu_sq on one ring (fit)',
          ['Mpps a core', 'queues on the ring', 'cycles a pass', 'line transfers a pass', 'transfers x cycles'],
          [(x['rate_core'], x['n'], x['pass_extra'], x['transfers_pass_b32'], x['predicted'])
           for x in A['N_split'] if x['design'] == 'stride'])
    block('Cycles a send pass, sw-sq claims over plain SQs (fit)',
          ['Mpps a core', 'active sharers', 'cycles a pass', 'with one sharer', 'added by sharing'],
          [(x['rate_core'], x['k'], x['pass_extra'], x['code_path'], x['contention']) for x in A['K_split']])
    block('Cycles a packet at burst 32, stride - mu_sq',
          ['Mpps a core', 'queues on the ring', 'cycles a packet'],
          [(x['rate_core'], x['n'], x.get('stride_delta_pkt')) for x in N if x['burst'] == 32])
    block('Strict maxima where the cores limit (configuration of record), Mpps',
          ['layout', 'work', 'mu_sq', 'sw-sq stride', 'stride / mu_sq', 'mu_sq --db-wqes 128',
           'cycles a packet, stride - mu_sq'],
          [(x['layout'], 'NAT' if x['work'] == 'nat' else '100 ns spin', x.get('musq_max'), x.get('stride_max'),
            x.get('ratio'), x.get('musqdb_max'), x.get('delta_cyc')) for x in T])

    kc = [('rate_core', 'Mpps a core'), ('k', 'active sharers'), ('burst', 'burst'), ('pkts_per_pass', 'pkts / pass'),
          ('plain', 'plain cyc/pkt'), ('sw', 'sw-sq cyc/pkt'), ('delta_pkt', 'sw - plain, a pkt'),
          ('delta_pass', 'sw - plain, a pass'), ('plain_max', 'plain busiest core'), ('sw_max', 'sw-sq busiest core'),
          ('sw_hitm_rfo_pass', 'sw RFO HITM / pass'), ('sw_hitm_rd_pass', 'sw read HITM / pass'),
          ('sw_hitm_ld_pass', 'sw HITM loads / pass'), ('sw_lock_ld_pass', 'sw locked loads / pass'),
          ('sw_mclear_pass', 'sw mem-order clears / pass'), ('plain_hitm_rfo_pass', 'plain RFO HITM / pass'),
          ('plain_hitm_rd_pass', 'plain read HITM / pass'), ('plain_hitm_ld_pass', 'plain HITM loads / pass'),
          ('plain_lock_ld_pass', 'plain locked loads / pass'), ('db_busy', 'doorbell lock busy'),
          ('comp_busy', 'completion lock busy'), ('rx_burst', 'pkts / RX burst'), ('sw_rtt_p50', 'sw RTT p50 us'),
          ('plain_rtt_p50', 'plain RTT p50 us'), ('sw_rtt_p99', 'sw RTT p99 us'), ('plain_rtt_p99', 'plain RTT p99 us'),
          ('sw_valid', 'sw valid runs'), ('plain_valid', 'plain valid runs')]
    sheet(wb, 'K', kc, K)
    nc = [('rate_core', 'Mpps a core'), ('n', 'queues on the ring'), ('burst', 'burst'),
          ('pkts_per_pass', 'pkts / pass'), ('musq', 'mu_sq cyc/pkt'), ('musqdb', 'mu_sq db128 cyc/pkt'),
          ('stride', 'stride cyc/pkt'), ('claims', 'claims cyc/pkt'), ('stride_delta_pkt', 'stride - mu_sq, a pkt'),
          ('claims_delta_pkt', 'claims - mu_sq, a pkt'), ('musqdb_delta_pkt', 'db128 - mu_sq, a pkt'),
          ('stride_delta_pass', 'stride - mu_sq, a pass'), ('claims_delta_pass', 'claims - mu_sq, a pass'),
          ('musq_max', 'mu_sq busiest core'), ('stride_max', 'stride busiest core'),
          ('claims_max', 'claims busiest core')]
    for d in ('stride', 'claims', 'musq'):
        nc += [(f'{d}_hitm_rfo_pass', f'{d} RFO HITM / pass'), (f'{d}_hitm_rd_pass', f'{d} read HITM / pass'),
               (f'{d}_hitm_ld_pass', f'{d} HITM loads / pass'), (f'{d}_lock_ld_pass', f'{d} locked loads / pass'),
               (f'{d}_mclear_pass', f'{d} mem-order clears / pass')]
    nc += [('stride_transfers_pass', 'stride transfers / pass over mu_sq'),
           ('claims_transfers_pass', 'claims transfers / pass over mu_sq'), ('stride_db_busy', 'stride doorbell busy'),
           ('stride_comp_busy', 'stride completion busy'), ('claims_db_busy', 'claims doorbell busy'),
           ('claims_comp_busy', 'claims completion busy'), ('musq_rtt_p50', 'mu_sq RTT p50 us'),
           ('stride_rtt_p50', 'stride RTT p50 us'), ('claims_rtt_p50', 'claims RTT p50 us'),
           ('musq_rtt_p99', 'mu_sq RTT p99 us'), ('stride_rtt_p99', 'stride RTT p99 us'),
           ('claims_rtt_p99', 'claims RTT p99 us'), ('stride_reorders', 'stride flow reorders'),
           ('claims_reorders', 'claims flow reorders'), ('musq_reorders', 'mu_sq flow reorders'),
           ('musq_valid', 'mu_sq valid runs'), ('stride_valid', 'stride valid runs'),
           ('claims_valid', 'claims valid runs')]
    sheet(wb, 'N', nc, N)
    ksc = [('rate_core', 'Mpps a core'), ('k', 'active sharers'), ('a_plain', 'plain: cycles a pkt (a)'),
           ('a_sw', 'sw-sq: cycles a pkt (a)'), ('pkt_extra', 'sw - plain, a pkt (a)'),
           ('c_plain', 'plain: cycles a pass (c)'), ('c_sw', 'sw-sq: cycles a pass (c)'),
           ('pass_extra', 'sw - plain, a pass'), ('code_path', 'of it: 1 sharer (code path)'),
           ('contention', 'of it: sharing'), ('r2_plain', 'R2 plain'), ('r2_sw', 'R2 sw-sq'),
           ('transfers_pass_b32', 'line transfers / pass over plain (burst 32)'),
           ('transfer_cycles', 'cycles a transfer (linecost)'), ('predicted', 'transfers x cycles')]
    wsk, k0, k1 = sheet(wb, 'K split', ksc, A['K_split'])
    nsc = [('rate_core', 'Mpps a core'), ('n', 'queues on the ring'), ('design', 'sw-sq placement'),
           ('a_musq', 'mu_sq: cycles a pkt (a)'), ('a_sw', 'sw-sq: cycles a pkt (a)'),
           ('pkt_extra', 'sw - mu_sq, a pkt (a)'), ('c_musq', 'mu_sq: cycles a pass (c)'),
           ('c_sw', 'sw-sq: cycles a pass (c)'), ('pass_extra', 'sw - mu_sq, a pass'), ('r2_musq', 'R2 mu_sq'),
           ('r2_sw', 'R2 sw-sq'), ('transfers_pass_b32', 'line transfers / pass over mu_sq (burst 32)'),
           ('transfer_cycles', 'cycles a transfer (linecost)'), ('predicted', 'transfers x cycles')]
    sheet(wb, 'N split', nsc, A['N_split'])
    tc = [('layout', 'layout'), ('work', 'work'), ('cores', 'cores'), ('musq_max', 'mu_sq max Mpps'),
          ('stride_max', 'sw-sq stride max Mpps'), ('ratio', 'stride / mu_sq'), ('musqdb_max', 'mu_sq db128 max Mpps'),
          ('musq_per_core', 'mu_sq Mpps a core'), ('stride_per_core', 'stride Mpps a core'),
          ('musq_cyc', 'mu_sq cyc/pkt at max'), ('stride_cyc', 'stride cyc/pkt at max'),
          ('delta_cyc', 'stride - mu_sq cyc/pkt'), ('musq_work_cyc', 'mu_sq work cyc/pkt'),
          ('stride_work_cyc', 'stride work cyc/pkt'), ('musq_nf_cyc', 'mu_sq NF cyc/pkt'),
          ('stride_nf_cyc', 'stride NF cyc/pkt'), ('musq_cpu', 'mu_sq busy % per core'),
          ('stride_cpu', 'stride busy % per core'), ('musq_fail', 'mu_sq: what fails above'),
          ('stride_fail', 'stride: what fails above'), ('musq_hitm_rfo', 'mu_sq RFO HITM / pkt'),
          ('stride_hitm_rfo', 'stride RFO HITM / pkt'), ('musq_hitm_rd', 'mu_sq read HITM / pkt'),
          ('stride_hitm_rd', 'stride read HITM / pkt'), ('musq_lock_ld', 'mu_sq locked loads / pkt'),
          ('stride_lock_ld', 'stride locked loads / pkt')]
    for r in T:
        r['case'] = f"{r['layout']} {'NAT' if r['work'] == 'nat' else '100 ns spin'}"
    wst, t0, t1 = sheet(wb, 'T', [('case', 'case')] + tc, T, widths={'musq_cpu': 44, 'stride_cpu': 44})
    if T:
        bars(wst, wst.cell(row=t1 + 2, column=1).coordinate, 'Strict maximum where the cores limit', 'Mpps', 1, [5, 6],
             t0, t1)
    sheet(wb, 'Bridge', [('rate_core', 'Mpps a core'), ('musq', 'mu_sq, plain loop'), ('stride', 'stride, plain loop'),
                         ('delta_plain_loop', 'stride - mu_sq'), ('musqrec', 'mu_sq, of record'),
                         ('striderec', 'stride, of record'), ('delta_record', 'stride - mu_sq, of record')],
          A['bridge'], note=['1 x 4, burst 32: cycles a packet in the plain responder loop and in the configuration '
                             'of record (elastic loop, recovery, SN in the MAC).'])
    sheet(wb, 'Idle', [('id', 'case'), ('design', 'design'), ('hitm_ld_per_s', 'HITM loads / s'),
                       ('hitm_rfo_per_s', 'RFO HITM / s'), ('hitm_rd_per_s', 'read HITM / s'),
                       ('lock_ld_per_s', 'locked loads / s'), ('mclear_per_s', 'mem-order clears / s'),
                       ('ins_per_s', 'instructions / s'), ('cyc_per_s', 'cycles / s')], A['idle'],
          note=['Each design up without traffic: the counters of 8 polling lane CPUs together, per second.'])
    lc = rows_of(os.path.join(ROOT, 'linecost.csv'))
    for r in lc:
        for k in ('think_cycles', 'ops_per_core', 'median_cycles', 'mean_cycles', 'p10_cycles', 'p90_cycles'):
            r[k] = float(r[k])
    sheet(wb, 'Linecost', [(k, k.replace('_', ' ')) for k in (lc[0].keys() if lc else [])], lc,
          note=['One operation after about <think> cycles of private work; TSC cycles including the measurement '
                '(the "empty" rows). private = a line only this thread touches, shared = one line for all threads.'])
    ln = rows_of(os.path.join(ROOT, 'lines.csv'))
    for r in ln:
        for k in r:
            try:
                r[k] = float(r[k])
            except ValueError:
                pass
    sheet(wb, 'Lines', [(k, k.replace('_', ' ')) for k in (ln[0].keys() if ln else [])], ln,
          widths={'target': 62, 'case': 22},
          note=['perf c2c at burst 32 (block P): the HITM load samples by what they hit. A sample is a load whose data '
                'came from a line modified elsewhere; lines hit by locked instructions and plain stores are '
                'under-represented (their transfer is paid by the RFO, which perf c2c does not sample as HITM).'])
    lcode = rows_of(os.path.join(ROOT, 'lines-code.csv'))
    for r in lcode:
        for k in ('hitm_samples', 'share_pct', 'store_samples', 'lines', 'hitm_load_cycles'):
            try:
                r[k] = float(r[k])
            except ValueError:
                pass
    sheet(wb, 'Lines code', [(k, k.replace('_', ' ')) for k in (lcode[0].keys() if lcode else [])], lcode,
          widths={'target': 62, 'case': 22, 'code': 36, 'instruction': 44},
          note=['The same samples by instruction (symbol+offset in librte_net_mlx5.so, disassembled).'])
    prof = rows_of(os.path.join(ROOT, 'profile.csv'))
    for r in prof:
        for k in r:
            try:
                r[k] = float(r[k])
            except ValueError:
                pass
    wsp, p0, p1 = sheet(wb, 'Profile', [(k, k.replace('_', ' ')) for k in (prof[0].keys() if prof else [])], prof,
                        widths={'case': 22},
                        note=['perf record -e cycles:ppu on the lane CPUs (block P), burst 32: the TX functions\' share '
                              'of all cycles, their cycles a packet and a send pass, and the pass split by instruction '
                              'class (cycles a send pass). The completion function\'s listing was cut by the report '
                              'limit, so it is one class.'])
    if prof:
        bars(wsp, wsp.cell(row=p1 + 2, column=1).coordinate, 'TX functions: cycles a send pass by instruction class',
             'cycles a send pass', 1, list(range(8, 8 + 6)), p0, p1, stacked=True)

    # chart sheets
    for r in rates:
        ks = sorted({x['k'] for x in get(K, rate_core=r)})
        pivot(wb, f'K delta r{r:g}', f'sw-sq - plain, cycles a packet: {r:g} Mpps a core', ks, 'active sharers',
              [(f'burst {b}', [one(K, 'delta_pkt', rate_core=r, k=k, burst=b) for k in ks]) for b in bursts])
        pivot(wb, f'K pass r{r:g}', f'sw-sq - plain, cycles a send pass: {r:g} Mpps a core', ks, 'active sharers',
              [(f'burst {b}', [one(K, 'delta_pass', rate_core=r, k=k, burst=b) for k in ks]) for b in bursts])
        ns = sorted({x['n'] for x in get(N, rate_core=r)})
        for d in ('stride', 'claims'):
            pivot(wb, f'N {d} r{r:g}', f'sw-sq {d} - mu_sq, cycles a packet: {r:g} Mpps a core', ns,
                  'queues on the ring', [(f'burst {b}', [one(N, f'{d}_delta_pkt', rate_core=r, n=n, burst=b)
                                                         for n in ns]) for b in bursts])
        pivot(wb, f'N transfers r{r:g}', f'Line transfers a send pass over mu_sq: {r:g} Mpps a core', ns,
              'queues on the ring',
              [(f'{d}, burst {b}', [one(N, f'{d}_transfers_pass', rate_core=r, n=n, burst=b) for n in ns])
               for d in ('stride', 'claims') for b in (8, 32)])
    if A['K_split']:
        bars(wsk, wsk.cell(row=k1 + 2, column=1).coordinate, 'sw-sq over plain SQs, cycles a send pass (K)',
             'cycles a pass', 2, [9, 10], k0, k1, stacked=True)

    ws = wb.create_sheet('Runs')
    runs = rows_of(os.path.join(ROOT, 'runs.csv'))
    if runs:
        heads = list(runs[0].keys())
        for j, h in enumerate(heads, 1):
            ws.cell(row=1, column=j, value=h).font = Font(bold=True)
        for i, r in enumerate(runs, 2):
            for j, h in enumerate(heads, 1):
                v = r[h]
                try:
                    v = float(v) if v not in ('', 'True', 'False') and h not in ('time', 'tag', 'id') else v
                except ValueError:
                    pass
                ws.cell(row=i, column=j, value=v)
        ws.freeze_panes = 'A2'
    wb.save(XLSX)
    print(XLSX)
    plots(A, rates, bursts)


def plots(A, rates, bursts):
    K, N, T = A['K'], A['N'], A['T']
    r = rates[0]
    fig, axs = plt.subplots(2, 2, figsize=(13.5, 9.6))
    ax = [axs[0][0], axs[0][1], axs[1][1], axs[1][0]]
    ks = sorted({x['k'] for x in get(K, rate_core=r)})
    for i, b in enumerate(bursts):
        ax[0].plot(ks, [one(K, 'delta_pkt', rate_core=r, k=k, burst=b) for k in ks], marker=MPL_MK[i],
                   color='#' + COLORS[i], label=f'burst {b}')
    ax[0].set_xscale('log', base=2)
    ax[0].set_xticks(ks, [str(k) for k in ks])
    ax[0].set_xlabel('active sharers on one sw-sq SQ of 8 queues (claims)')
    ax[0].set_ylabel('cycles a packet over a plain SQ')
    ax[0].set_title(f'K: what sharing costs a packet ({r:g} Mpps a core)')
    ns = sorted({x['n'] for x in get(N, rate_core=r)})
    for i, b in enumerate(bursts):
        ax[1].plot(ns, [one(N, 'stride_delta_pkt', rate_core=r, n=n, burst=b) for n in ns], marker=MPL_MK[i],
                   color='#' + COLORS[i], label=f'burst {b}')
    ax[1].set_xscale('log', base=2)
    ax[1].set_xticks(ns, [str(n) for n in ns])
    ax[1].set_xlabel('queues on the ring (all active, NIC round robin)')
    ax[1].set_ylabel('cycles a packet over a mu_sq lane')
    ax[1].set_title(f'N: sw-sq stride against mu_sq ({r:g} Mpps a core)')
    labels = [f"{t['layout']}\n{'NAT' if t['work'] == 'nat' else '100 ns spin'}" for t in T]
    x = range(len(T))
    for i, (d, lab) in enumerate((('musq', 'mu_sq'), ('stride', 'sw-sq stride'))):
        v = [t.get(f'{d}_max') or 0 for t in T]
        bb = ax[2].bar([p + (i - 0.5) * 0.38 for p in x], v, 0.38, color=C_DESIGN[d], label=lab)
        ax[2].bar_label(bb, [f'{y:g}' for y in v], fontsize=8)
    ax[2].set_xticks(list(x), labels)
    ax[2].set_ylabel('strict maximum, Mpps')
    ax[2].set_title('T: strict maximum, configuration of record')
    prof = rows_of(os.path.join(ROOT, 'profile.csv'))
    names = {'K_plain_k8_b32_r3': 'plain SQs\n8 cores', 'N_musq_n8_b32_r3': 'mu_sq\n1x8',
             'N_stride_n8_b32_r3': 'sw-sq stride\n1x8', 'N_claims_n8_b32_r3': 'sw-sq claims\n1x8',
             'K_sw_k8_b32_r3': 'sw-sq claims\n8 of 8 fed', 'N_stride_n4_b32_r8': 'sw-sq stride\n1x4, 8 Mpps a core'}
    order = [c for c in names if any(q['case'] == c for q in prof)]
    classes = [k for k in (prof[0].keys() if prof else []) if k not in
               ('case', 'tx_share_pct', 'tx_core_cycles_pkt', 'tx_core_cycles_pass', 'pkts_per_pass', 'rx_share_pct',
                'app_share_pct')]
    hatch = ['', '//', 'xx', '..', '\\\\', '--']
    bottom = [0.0] * len(order)
    for i, cl in enumerate(reversed(classes)):
        v = [float(next(q for q in prof if q['case'] == c)[cl]) for c in order]
        ax[3].bar([names[c] for c in order], v, bottom=bottom, color='#' + COLORS[i], hatch=hatch[i], edgecolor='white',
                  label=cl)
        bottom = [b + y for b, y in zip(bottom, v)]
    for j, b in enumerate(bottom):
        ax[3].text(j, b + 25, f'{b:.0f}', ha='center', fontsize=8)
    ax[3].set_ylim(0, 1.45 * max(bottom or [1]))  # room for the legend above the bars
    ax[3].set_ylabel('cycles a send pass in the TX functions')
    ax[3].set_title('P: where a send pass spends its cycles (burst 32, perf record)')
    ax[3].tick_params(axis='x', labelsize=7.5)
    for a in ax:
        a.grid(alpha=0.3)
        a.legend(fontsize=7.5)
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot.png'), dpi=130)
    plt.close(fig)

    fig, ax = plt.subplots(2, 3, figsize=(17, 9.6))
    i = 0
    for d in ('plain', 'sw'):
        for k in ks:
            xs = [1 / x['pkts_per_pass'] for x in get(K, rate_core=r, k=k) if x['pkts_per_pass']]
            ys = [x[d] for x in get(K, rate_core=r, k=k) if x['pkts_per_pass']]
            ax[0][0].plot(xs, ys, marker=MPL_MK[i % 8], color=C_DESIGN[d], linestyle='-' if d == 'sw' else '--',
                          label=f'{L_DESIGN[d]}, {k} active')
            i += 1
    ax[0][0].set_xlabel('send passes a packet')
    ax[0][0].set_ylabel('busy cycles a packet')
    ax[0][0].set_title(f'K: cycles/pkt = a + c x passes/pkt ({r:g} Mpps a core)')
    i = 0
    for d in ('musq', 'stride', 'claims'):
        for n in ns:
            pts = [x for x in get(N, rate_core=r, n=n) if x['pkts_per_pass'] and x.get(d) is not None]
            ax[0][1].plot([1 / x['pkts_per_pass'] for x in pts], [x[d] for x in pts], marker=MPL_MK[i % 12],
                          color=C_DESIGN[d], linestyle={'musq': '--', 'stride': '-', 'claims': ':'}[d],
                          label=f'{L_DESIGN[d]}, 1x{n}')
            i += 1
    ax[0][1].set_xlabel('send passes a packet')
    ax[0][1].set_ylabel('busy cycles a packet')
    ax[0][1].set_title(f'N: the same fit on one ring ({r:g} Mpps a core)')
    sp = get(A['K_split'], rate_core=r)
    xs = [str(s['k']) for s in sp]
    code = [s['code_path'] or 0 for s in sp]
    cont = [s['contention'] or 0 for s in sp]
    ax[0][2].bar(xs, code, color='#7c3aed', label='with 1 sharer (code path)')
    ax[0][2].bar(xs, cont, bottom=code, color='#ea7a1e', label='added by sharing')
    ax[0][2].plot(xs, [s['predicted'] if s['predicted'] is not None else float('nan') for s in sp], marker='D',
                  color='black', linestyle='none', label='line transfers counted x cycles a transfer')
    ax[0][2].set_xlabel('active sharers')
    ax[0][2].set_ylabel('cycles a send pass over a plain SQ')
    ax[0][2].set_title('K: the cost of a send pass, split')
    for j, (key, lab) in enumerate((('hitm_rfo', 'RFO answered HITM'), ('hitm_rd', 'read answered HITM'))):
        ax[1][0].plot(ks, [(one(K, f'sw_{key}_pass', rate_core=r, k=k, burst=32) or 0) for k in ks],
                      marker=MPL_MK[j], color='#' + COLORS[j], label=f'sw-sq claims: {lab}')
        ax[1][0].plot(ks, [(one(K, f'plain_{key}_pass', rate_core=r, k=k, burst=32) or 0) for k in ks],
                      marker=MPL_MK[j + 2], color='#' + COLORS[j + 2], linestyle='--', label=f'plain: {lab}')
    ax[1][0].set_xscale('log', base=2)
    ax[1][0].set_xticks(ks, [str(k) for k in ks])
    ax[1][0].set_xlabel('active sharers')
    ax[1][0].set_ylabel('per send pass (burst 32)')
    ax[1][0].set_title('K: cache-line transfers perf counted')
    for j, d in enumerate(('stride', 'claims', 'musq')):
        ax[1][1].plot(ns, [((one(N, f'{d}_hitm_rfo_pass', rate_core=r, n=n, burst=32) or 0)
                            + (one(N, f'{d}_hitm_rd_pass', rate_core=r, n=n, burst=32) or 0)) for n in ns],
                      marker=MPL_MK[j], color=C_DESIGN[d], label=L_DESIGN[d])
    ax[1][1].set_xscale('log', base=2)
    ax[1][1].set_xticks(ns, [str(n) for n in ns])
    ax[1][1].set_xlabel('queues on the ring')
    ax[1][1].set_ylabel('HITM-answered requests a send pass (burst 32)')
    ax[1][1].set_title('N: cache-line transfers perf counted')
    for j, b in enumerate(bursts):
        ax[1][2].plot(ns, [one(N, 'claims_delta_pkt', rate_core=r, n=n, burst=b) for n in ns], marker=MPL_MK[j],
                      color='#' + COLORS[j], label=f'burst {b}')
    ax[1][2].set_xscale('log', base=2)
    ax[1][2].set_xticks(ns, [str(n) for n in ns])
    ax[1][2].set_xlabel('queues on the ring')
    ax[1][2].set_ylabel('cycles a packet over a mu_sq lane')
    ax[1][2].set_title(f'N: sw-sq claims against mu_sq ({r:g} Mpps a core)')
    for row in ax:
        for a in row:
            a.grid(alpha=0.3)
            a.legend(fontsize=7, loc='upper left' if a is ax[0][2] else 'best')
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot-detail.png'), dpi=130)
    plt.close(fig)
    print(os.path.join(ROOT, 'plot.png'), os.path.join(ROOT, 'plot-detail.png'))


if __name__ == '__main__':
    main()
