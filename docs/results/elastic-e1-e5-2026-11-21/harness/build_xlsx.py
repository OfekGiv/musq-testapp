#!/usr/bin/env python3
"""Workbook and plots of experiments E5 and E1: ../../elastic-e1-e5-2026-11-21.xlsx (Summary, SN metadata, Cost,
Re-point, Runs, Charts; values only, native charts), ../plot.png (busy cycles a packet of each variant) and
../plot-detail.png (the update times of the two re-point methods)."""
import csv
import os
from collections import defaultdict
from statistics import mean

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart import BarChart, Reference  # noqa: E402
from openpyxl.chart.label import DataLabelList  # noqa: E402
from openpyxl.styles import Alignment, Font, PatternFill  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
XLSX = os.path.join(os.path.dirname(ROOT), 'elastic-e1-e5-2026-11-21.xlsx')
CASES = [('musq2x2', 'mu_sq 2x2', '1F5FAF'), ('swsq2x2s', 'stride 2x2', 'E07B1A')]
VNAME = {'off': 'recovery off', 'hdr': 'R1, SN from the header', 'meta': 'R1, SN from the metadata',
         'dc_off': 'NIC decap, recovery off', 'dc_meta': 'NIC decap, R1, SN from the metadata',
         'hdr_loss': 'R1 header, 1 in 10^4 lost', 'meta_loss': 'R1 metadata, 1 in 10^4 lost',
         'dc_meta_loss': 'NIC decap, R1 metadata, 1 in 10^4 lost'}
M_ORDER = ['hdr_loss', 'meta', 'meta_loss', 'dc_meta', 'dc_meta_loss']
A_ORDER = ['off', 'hdr', 'meta', 'dc_off', 'dc_meta']
A_BASE = {'hdr': 'off', 'meta': 'hdr', 'dc_meta': 'dc_off'}  # what each variant's cost is measured against
HEAD = PatternFill('solid', fgColor='E8E8E4')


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


def by(block):
    d = defaultdict(list)
    for r in rows(f'runs-{block}.csv'):
        d[(r['case'], r['variant'])].append(r)
    return d


def bk_name(v):
    miss = v.startswith('bkm')
    ms = v[3:] if miss else v[2:]
    return ('miss forward' if miss else 'entry update') + (f', every {ms} ms' if ms else ', no moves')


def m_rows(m):
    out = []
    for case, cname, _ in CASES:
        for v in M_ORDER:
            for r in m.get((case, v), []):
                rx = n(r['tot_rx_packets'])
                out.append([cname, VNAME[v], rx, n(r['tot_sn_meta_ok']), n(r['tot_sn_meta_swapped']),
                            n(r['tot_sn_meta_bad']), n(r['tot_sn_meta_none']), n(r['tot_test_rx_lost']),
                            n(r['tot_tx_skips']), n(r['tot_sn_gap_slots']), n(r['tot_sn_late']), n(r['tot_sn_foreign']),
                            n(r['stranded']), n(r['sn_reorders']), n(r['rx_lost_whole_run']), r['verdict'], r['tag']])
    return out


def a_agg(a):
    out = {}
    for k, rr in a.items():
        out[k] = dict(fwd=mean(n(r['forwarded_mpps']) for r in rr), cyc=mean(n(r['cyc_per_pkt']) for r in rr),
                      cyc_runs=', '.join(f"{n(r['cyc_per_pkt']):.1f}" for r in rr), cpu=mean(n(r['cpu_avg']) for r in rr),
                      reorders=max(n(r['sn_reorders']) for r in rr), stranded=max(n(r['stranded']) for r in rr),
                      verdict=f"{sum(r['verdict'] == 'True' for r in rr)}/{len(rr)}",
                      skips=max(n(r['tot_tx_skips']) for r in rr), rxlost=max(n(r['rx_lost_whole_run']) for r in rr))
    return out


def a_rows(ag):
    out = []
    for case, cname, _ in CASES:
        for v in A_ORDER:
            x = ag.get((case, v))
            if not x:
                continue
            b = ag.get((case, A_BASE.get(v)))
            out.append([cname, VNAME[v], x['fwd'], x['cpu'], x['cyc'], x['cyc_runs'],
                        VNAME[A_BASE[v]] if b else None, x['cyc'] - b['cyc'] if b else None,
                        x['cyc'] / b['cyc'] - 1 if b else None, x['reorders'], x['stranded'], x['skips'], x['rxlost'],
                        x['verdict']])
    return out


def r_rows(rb):
    out = []
    vs = sorted({k[1] for k in rb}, key=lambda v: (v != 'off', v.startswith('bkm'), -int(v.lstrip('bkm') or 10 ** 9)
                                                    if v != 'off' else 0))
    for v in vs:
        for r in rb[('musq2x2', v)]:
            out.append(['recovery off, no buckets' if v == 'off' else bk_name(v), n(r['retarget_updates']),
                        n(r['retarget_failed']), n(r['retarget_min_us']), n(r['retarget_p50_us']), n(r['retarget_mean_us']),
                        n(r['retarget_p99_us']), n(r['retarget_max_us']), n(r['rx_lost_whole_run']),
                        n(r['d51_rx_total']), r['rx_share_per_core'], n(r['forwarded_mpps']), n(r['refused_whole_run']),
                        n(r['stranded']), r['verdict'], r['tag']])
    return out


def build():
    m, a, rb = by('M'), by('A'), by('R')
    ag = a_agg(a)
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    cell(ws, 1, 1, 'Experiments E5 and E1 of the elastic plan, 2026-11-21, MUSQ_BUILD=o3el: 2 rings x 2 lanes, 2 NIC-ESP '
                   'SAs, 162 B on the wire, 0 ns of work. E5: the NIC copies the whole ESP SN into the mbuf metadata '
                   '(--sn-source meta), also behind the NIC decap. E1: the group hash has 64 buckets and one flow\'s '
                   'bucket is moved between the two groups while traffic flows.', bold=True, wrap=True)
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=12)
    ws.row_dimensions[1].height = 54
    r = 3
    cell(ws, r, 1, 'E5, cost at 58.95 Mpps (below saturation): busy cycles a packet, the mean of 2 runs', bold=True)
    hdr = ['Case', 'Variant', 'Forwarded (Mpps)', 'CPU %', 'Busy cyc/pkt', 'The runs', 'Against', 'Cycles more',
           'Change', 'Reorders (max)', 'Stranded (max)', 'Slots skipped (max)', 'RX lost in a run (max)', 'Template verdict']
    fm = [None, None, '0.00', '0.0', '0.0', None, None, '0.0', '0.0%', '0', '0', '0', '0', None]
    r = table(ws, r + 1, hdr, a_rows(ag), fm, [12, 36, 10, 7, 9, 14, 26, 9, 8, 9, 9, 10, 10, 9]) + 2
    cell(ws, r, 1, 'E1, moving a bucket between two groups at 10 Mpps: update time in microseconds, per run', bold=True)
    hdr = ['Method and period', 'Updates', 'Failed', 'Min', 'p50', 'Mean', 'p99', 'Max', 'RX lost in the run',
           'Packets received', 'RX share per core %', 'Forwarded (Mpps)', 'TX refused', 'Stranded', 'Template verdict',
           'Tag']
    fm = [None, '0', '0', '0.0', '0.0', '0.0', '0.0', '0.0', '0', '#,##0', None, '0.00', '0', '0', None, None]
    table(ws, r + 1, hdr, r_rows(rb), fm)

    w = wb.create_sheet('SN metadata')
    hdr = ['Case', 'Variant', 'Packets received', 'Metadata = header SN', 'Equal byte-swapped', 'Neither',
           'Without the flag (SN 0)', 'Injected losses', 'Slots skipped', 'SN gap slots', 'Late dropped',
           'Foreign dropped', 'Stranded', 'Reorders', 'RX lost in the run', 'Template verdict', 'Tag']
    fm = [None, None] + ['#,##0'] * 13 + [None, None]
    table(w, 1, hdr, m_rows(m), fm, [12, 38, 13, 13, 9, 8, 9, 9, 9, 9, 8, 8, 8, 9, 9, 9, 30])
    w.freeze_panes = 'C2'

    w = wb.create_sheet('Cost')
    hdr = ['Case', 'Variant', 'Forwarded (Mpps)', 'CPU %', 'Busy cyc/pkt', 'The runs', 'Against', 'Cycles more',
           'Change', 'Reorders (max)', 'Stranded (max)', 'Slots skipped (max)', 'RX lost in a run (max)', 'Template verdict']
    fm = [None, None, '0.00', '0.0', '0.0', None, None, '0.0', '0.0%', '0', '0', '0', '0', None]
    table(w, 1, hdr, a_rows(ag), fm, [12, 36, 10, 7, 9, 14, 26, 9, 8, 9, 9, 10, 10, 9])

    w = wb.create_sheet('Re-point')
    hdr = ['Method and period', 'Updates', 'Failed', 'Min us', 'p50 us', 'Mean us', 'p99 us', 'Max us',
           'RX lost in the run', 'Packets received', 'RX share per core %', 'Forwarded (Mpps)', 'TX refused', 'Stranded',
           'Template verdict', 'Tag']
    fm = [None, '0', '0', '0.0', '0.0', '0.0', '0.0', '0.0', '0', '#,##0', None, '0.00', '0', '0', None, None]
    table(w, 1, hdr, r_rows(rb), fm, [30, 8, 7, 8, 8, 8, 8, 8, 9, 13, 22, 10, 9, 8, 9, 24])

    w = wb.create_sheet('Runs')
    keep = ['time', 'block', 'case', 'variant', 'target_mpps', 'tag', 'verdict', 'verdict_limit', 'offered_mpps',
            'forwarded_mpps', 'cpu_avg', 'cpu_max', 'cyc_per_pkt', 'refused_whole_run', 'rx_lost_whole_run', 'stranded',
            'sn_reorders', 'sn_max_back', 'rx_share_per_core', 'meta_order', 'retarget_ms', 'retarget_updates',
            'retarget_failed', 'retarget_min_us', 'retarget_mean_us', 'retarget_p50_us', 'retarget_p99_us',
            'retarget_max_us', 'tot_rx_packets', 'tot_tx_packets', 'tot_tx_drops', 'tot_tx_skips', 'tot_sn_gap_slots',
            'tot_sn_late', 'tot_sn_foreign', 'tot_sn_rebase', 'tot_sn_skip_short', 'tot_sn_meta_none', 'tot_sn_meta_ok',
            'tot_sn_meta_swapped', 'tot_sn_meta_bad', 'tot_test_rx_lost', 'd51_rx_total', 'sqn_top']
    text = {'time', 'block', 'case', 'variant', 'tag', 'verdict', 'verdict_limit', 'rx_share_per_core', 'meta_order',
            'retarget_ms', 'sqn_top'}
    allr = rows('runs-SMOKE.csv') + rows('runs-M.csv') + rows('runs-A.csv') + rows('runs-R.csv')
    table(w, 1, keep, [[x.get(k, '') if k in text else n(x.get(k)) for k in keep] for x in allr])
    w.freeze_panes = 'A2'

    # charts on their own cells
    w = wb.create_sheet('Charts')
    table(w, 1, ['Variant'] + [c[1] for c in CASES], [])
    r = 2
    for v in A_ORDER:
        cell(w, r, 1, VNAME[v])
        for c, (case, _, _) in enumerate(CASES, 2):
            cell(w, r, c, ag[(case, v)]['cyc'] if (case, v) in ag else None, fmt='0.0')
        r += 1
    bar = BarChart()
    bar.title, bar.style, bar.height, bar.width = 'Busy cycles a packet at 58.95 Mpps', 10, 10, 20
    bar.y_axis.title = 'Busy cycles a packet'
    bar.x_axis.delete = bar.y_axis.delete = False
    bar.add_data(Reference(w, min_col=2, max_col=1 + len(CASES), min_row=1, max_row=r - 1), titles_from_data=True)
    bar.set_categories(Reference(w, min_col=1, min_row=2, max_row=r - 1))
    bar.dataLabels = DataLabelList()
    bar.dataLabels.showVal = True
    w.add_chart(bar, 'F2')
    r += 2
    b0 = r
    table(w, r, ['Method and period', 'p50 us', 'p99 us', 'Max us'], [])
    r += 1
    for v in sorted({k[1] for k in rb if k[1] != 'off' and k[1].lstrip('bkm')},
                    key=lambda v: (v.startswith('bkm'), -int(v.lstrip('bkm')))):
        rr = rb[('musq2x2', v)]
        cell(w, r, 1, bk_name(v))
        for c, key in enumerate(('retarget_p50_us', 'retarget_p99_us', 'retarget_max_us'), 2):
            cell(w, r, c, (max if key.endswith('max_us') else mean)(n(x[key]) for x in rr), fmt='0.0')
        r += 1
    if r > b0 + 1:
        bar = BarChart()
        bar.title, bar.style, bar.height, bar.width = 'Time of one re-point of a bucket (log scale)', 10, 10, 20
        bar.y_axis.title = 'Microseconds'
        bar.y_axis.scaling.logBase = 10
        bar.x_axis.delete = bar.y_axis.delete = False
        bar.add_data(Reference(w, min_col=2, max_col=4, min_row=b0, max_row=r - 1), titles_from_data=True)
        bar.set_categories(Reference(w, min_col=1, min_row=b0 + 1, max_row=r - 1))
        w.add_chart(bar, 'F24')
    w.column_dimensions['A'].width = 38
    wb.save(XLSX)
    print('wrote', XLSX)
    return ag, rb


def plots(ag, rb):
    fig, ax = plt.subplots(figsize=(9.5, 5))
    width = 0.38
    for i, (case, cname, color) in enumerate(CASES):
        xs = [k + (i - 0.5) * width for k in range(len(A_ORDER))]
        vals = [ag[(case, v)]['cyc'] if (case, v) in ag else 0 for v in A_ORDER]
        bars = ax.bar(xs, vals, width, color='#' + color, label=cname)
        for b in bars:
            ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 1, f'{b.get_height():.0f}', ha='center', fontsize=8)
    ax.set_xticks(range(len(A_ORDER)))
    ax.set_xticklabels([VNAME[v].replace(', ', ',\n') for v in A_ORDER], fontsize=8)
    ax.set_ylabel('Busy cycles a packet')
    ax.set_title('The SN from the mbuf metadata: cost at 58.95 Mpps (below saturation)')
    ax.grid(axis='y', alpha=0.3)
    ax.legend()
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot.png'), dpi=130)
    plt.close(fig)

    vs = sorted({k[1] for k in rb if k[1] != 'off' and k[1].lstrip('bkm')},
                key=lambda v: (v.startswith('bkm'), -int(v.lstrip('bkm'))))
    if vs:
        fig, ax = plt.subplots(figsize=(9.5, 5))
        width = 0.27
        for i, (key, lab, col) in enumerate((('retarget_p50_us', 'p50', '#7FB0E0'), ('retarget_p99_us', 'p99', '#1F5FAF'),
                                             ('retarget_max_us', 'max', '#0B2A55'))):
            vals = [(max if key.endswith('max_us') else mean)(n(x[key]) for x in rb[('musq2x2', v)]) for v in vs]
            bars = ax.bar([k + (i - 1) * width for k in range(len(vs))], vals, width, color=col, label=lab)
            for b in bars:
                ax.text(b.get_x() + b.get_width() / 2, b.get_height() * 1.08, f'{b.get_height():.0f}', ha='center',
                        fontsize=7)
        ax.set_yscale('log')
        ax.set_xticks(range(len(vs)))
        ax.set_xticklabels([bk_name(v).replace(', ', ',\n') for v in vs], fontsize=8)
        ax.set_ylabel('Microseconds (log scale)')
        ax.set_title('Time of one re-point of a hash bucket under 10 Mpps')
        ax.grid(axis='y', alpha=0.3)
        ax.legend()
        fig.tight_layout()
        fig.savefig(os.path.join(ROOT, 'plot-detail.png'), dpi=130)
        plt.close(fig)
    print('wrote plot.png, plot-detail.png')


if __name__ == '__main__':
    plots(*build())
