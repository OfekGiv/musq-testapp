#!/usr/bin/env python3
"""Workbook and plot of the metadata cost breakdown: ../../sn-mark-2026-11-21.xlsx (Summary, Runs, Charts; values
only, native charts) and ../plot.png (busy cycles a packet of each step)."""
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
XLSX = os.path.join(os.path.dirname(ROOT), 'sn-mark-2026-11-21.xlsx')
ORDER = ['hdr', 'copy', 'reg', 'meta']
VNAME = {'hdr': 'R1, SN from the header', 'copy': '+ the NIC copies the SN to the metadata',
         'reg': '+ the mbuf metadata field registered', 'meta': 'R1, SN from the metadata (the lane reads it)'}
# (block, case) -> label, colour
GROUPS = [(('C', 'musq2x2'), 'mu_sq 2x2, 40 Mpps', '1F5FAF'), (('C', 'swsq2x2s'), 'stride 2x2, 40 Mpps', 'E07B1A'),
          (('C59', 'musq2x2'), 'mu_sq 2x2, 58.95 Mpps', '7FB0E0')]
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


def load():
    d = defaultdict(list)
    for blk in ('C', 'C59'):
        for r in rows(f'runs-{blk}.csv'):
            d[(blk, r['case'], r['variant'])].append(r)
    out = {}
    for k, rr in d.items():
        out[k] = dict(cyc=mean(n(r['cyc_per_pkt']) for r in rr), runs=', '.join(f"{n(r['cyc_per_pkt']):.1f}" for r in rr),
                      cpu=mean(n(r['cpu_avg']) for r in rr), fwd=mean(n(r['forwarded_mpps']) for r in rr),
                      rate=mean(n(r['target_mpps']) for r in rr), reorders=max(n(r['sn_reorders']) for r in rr),
                      stranded=max(n(r['stranded']) for r in rr), skips=max(n(r['tot_tx_skips']) for r in rr),
                      rxlost=max(n(r['rx_lost_whole_run']) for r in rr),
                      verdict=f"{sum(r['verdict'] == 'True' for r in rr)}/{len(rr)}",
                      offs=next((r['meta_field_offset'] for r in rr if r.get('meta_field_offset')), ''))
    return out


def build(d):
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    cell(ws, 1, 1, 'What the SN-in-metadata path costs, step by step, 2026-11-21 (MUSQ_BUILD=o3el): 2 rings x 2 lanes, '
                   '2 NIC-ESP SAs, 162 B on the wire, 0 ns of work, ESP kept to the app, --sn-recovery on in every '
                   'variant. Busy cycles a packet, the mean of 2 runs. The flow mark as the carrier could not be '
                   'tested: DOCA Flow 3.3 refuses the pipe with a copy into "meta.mark" (Operation not supported).',
         bold=True, wrap=True)
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=13)
    ws.row_dimensions[1].height = 54
    hdr = ['Case and rate', 'Variant', 'Forwarded (Mpps)', 'CPU %', 'Busy cyc/pkt', 'The runs', 'Over the header path',
           'Over the step before', 'Reorders (max)', 'Stranded (max)', 'Slots skipped (max)', 'RX lost in a run (max)',
           'Template verdict', 'Metadata field at mbuf offset']
    data = []
    for (blk, case), label, _ in GROUPS:
        prev = base = None
        for v in ORDER:
            x = d.get((blk, case, v))
            if not x:
                continue
            base = x['cyc'] if v == 'hdr' else base
            data.append([label, VNAME[v], x['fwd'], x['cpu'], x['cyc'], x['runs'],
                         x['cyc'] - base if base is not None and v != 'hdr' else None,
                         x['cyc'] - prev if prev is not None else None, x['reorders'], x['stranded'], x['skips'],
                         x['rxlost'], x['verdict'], x['offs']])
            prev = x['cyc']
    table(ws, 3, hdr, data, [None, None, '0.00', '0.0', '0.0', None, '0.0', '0.0', '0', '0', '0', '0', None, None],
          [22, 40, 10, 7, 9, 14, 10, 10, 9, 9, 10, 10, 9, 10])

    w = wb.create_sheet('Runs')
    keep = ['time', 'block', 'case', 'variant', 'target_mpps', 'tag', 'verdict', 'verdict_limit', 'offered_mpps',
            'forwarded_mpps', 'cpu_avg', 'cpu_max', 'cyc_per_pkt', 'avg_rx_burst', 'refused_whole_run',
            'rx_lost_whole_run', 'stranded', 'sn_reorders', 'meta_field_offset', 'tot_rx_packets', 'tot_tx_packets',
            'tot_tx_drops', 'tot_tx_skips', 'tot_sn_gap_slots', 'tot_sn_late', 'tot_sn_foreign', 'tot_sn_meta_none',
            'tot_sn_meta_ok', 'tot_sn_meta_swapped', 'tot_sn_meta_bad', 'cpu_per_core', 'sqn_top']
    text = {'time', 'block', 'case', 'variant', 'tag', 'verdict', 'verdict_limit', 'cpu_per_core', 'sqn_top',
            'meta_field_offset'}
    allr = rows('runs-SMOKE.csv') + rows('runs-C.csv') + rows('runs-C59.csv')
    table(w, 1, keep, [[x.get(k, '') if k in text else n(x.get(k)) for k in keep] for x in allr])
    w.freeze_panes = 'A2'

    w = wb.create_sheet('Charts')
    table(w, 1, ['Variant'] + [g[1] for g in GROUPS], [])
    r = 2
    for v in ORDER:
        cell(w, r, 1, VNAME[v])
        for c, (key, _, _) in enumerate(GROUPS, 2):
            x = d.get((key[0], key[1], v))
            cell(w, r, c, x['cyc'] if x else None, fmt='0.0')
        r += 1
    w.column_dimensions['A'].width = 44
    bar = BarChart()
    bar.title, bar.style, bar.height, bar.width = 'Busy cycles a packet, step by step', 10, 10, 22
    bar.y_axis.title = 'Busy cycles a packet'
    bar.x_axis.delete = bar.y_axis.delete = False
    bar.add_data(Reference(w, min_col=2, max_col=1 + len(GROUPS), min_row=1, max_row=r - 1), titles_from_data=True)
    bar.set_categories(Reference(w, min_col=1, min_row=2, max_row=r - 1))
    bar.dataLabels = DataLabelList()
    bar.dataLabels.showVal = True
    w.add_chart(bar, 'F2')
    wb.save(XLSX)
    print('wrote', XLSX)


def plot(d):
    fig, ax = plt.subplots(figsize=(10, 5))
    width = 0.27
    for i, (key, label, color) in enumerate(GROUPS):
        vals = [d[(key[0], key[1], v)]['cyc'] if (key[0], key[1], v) in d else 0 for v in ORDER]
        bars = ax.bar([k + (i - 1) * width for k in range(len(ORDER))], vals, width, color='#' + color, label=label)
        for b in bars:
            if b.get_height():
                ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 1, f'{b.get_height():.0f}', ha='center', fontsize=8)
    ax.set_xticks(range(len(ORDER)))
    ax.set_xticklabels([VNAME[v].replace(' (', '\n(').replace('+ ', '+\n', 1) if len(VNAME[v]) > 30 else VNAME[v]
                        for v in ORDER], fontsize=8)
    ax.set_ylabel('Busy cycles a packet')
    ax.set_title('The SN through the mbuf metadata: where the cycles go')
    ax.grid(axis='y', alpha=0.3)
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot.png'), dpi=130)
    plt.close(fig)
    print('wrote plot.png')


if __name__ == '__main__':
    D = load()
    build(D)
    plot(D)
