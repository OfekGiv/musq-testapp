#!/usr/bin/env python3
"""Tables, workbook and plots of the mu_sq ownership-transfer campaign (2026-11-30): analysis.json,
docs/results/musq-ownership-2026-11-30.xlsx, plot.png (transfers and cycles a packet per prefetcher setting, the
maxima) and plot-detail.png (who starts the transfers, ring size). Plain values, native charts, a unique marker per
line. Reads runs.csv and points-T.csv (own.py).

Per point (case, prefetcher setting): the mean of its valid runs. The two runs of a point count different events
(sets A and B of own.py); cycles a packet and the demand transfers come from both."""
import csv
import json
import os
import sys
from collections import defaultdict

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart import BarChart, Reference, Series  # noqa: E402
from openpyxl.styles import Font, PatternFill  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RESULTS = os.path.dirname(ROOT)
XLSX = os.path.join(RESULTS, 'musq-ownership-2026-11-30.xlsx')
HEAD = PatternFill('solid', fgColor='E8E8E4')
COLORS = ['2563eb', 'ea7a1e', '0e9aa7', '7c3aed', 'c2410c', '15803d', 'be185d', '525252']
HATCH = ['', '//', 'xx', '..', '\\\\', '--', '++', 'oo']
SETTINGS = ['0x0', '0x1', '0x2', '0x3', '0x4', '0x8', '0xf']
S_LABEL = {'0x0': 'all on', '0x1': 'L2 streamer off', '0x2': 'L2 adjacent off', '0x3': 'both L2 off',
           '0x4': 'L1 next line off',
           '0x8': 'L1 IP stride off', '0xf': 'all off'}
CASES = ['musq_n2_r3', 'musq_n2_r8', 'musq_n4_r3', 'musq_n4_r8', 'musq_n8_r3', 'plain2_r3', 'plain2_r8']
C_LABEL = {'musq_n2_r3': 'mu_sq 1x2, 3 Mpps a core', 'musq_n2_r8': 'mu_sq 1x2, 8 Mpps a core',
           'musq_n4_r3': 'mu_sq 1x4, 3 Mpps a core', 'musq_n4_r8': 'mu_sq 1x4, 8 Mpps a core',
           'musq_n8_r3': 'mu_sq 1x8, 3 Mpps a core', 'plain2_r3': 'plain SQs, 3 Mpps a core',
           'plain2_r8': 'plain SQs, 8 Mpps a core'}
T_LABEL = {'musq2x2': 'mu_sq 2x2, NAT', 'musq2x4': 'mu_sq 2x4, 100 ns spin', 'rss2': 'RSS 2 cores, NAT'}
CNT = ['rfo_hitm', 'pf_hitm', 'pf_l2_rfo_hitm', 'gave_m_inv', 'gave_m_shared', 'l2_rfo', 'l2_rfo_miss']
NUM = ['cyc_pkt', 'cyc_pkt_max', 'pkts_per_rx_burst', 'forwarded_mpps', 'rtt_p50', 'rtt_p99', 'matched_pct',
       'flow_reorders'] + [f'{k}_pkt' for k in CNT]


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def rows_of(path):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


def mean(v):
    v = [x for x in v if x is not None]
    return sum(v) / len(v) if v else None


def analyse():
    runs = rows_of(os.path.join(ROOT, 'runs.csv'))
    by = defaultdict(list)
    for r in runs:
        if r['block'] in ('H', 'G') and r['phase'] in ('main', 'rerun'):
            by[(r['block'], r['id'], r['pf'])].append(r)
    pts = {}
    for (blk, cid, pf), rr in by.items():
        ok = [r for r in rr if r['pass'] == 'True']
        p = dict(block=blk, id=cid, pf=pf, setting=S_LABEL[pf], runs=len(rr), valid=len(ok),
                 invalid='; '.join(sorted({r['limit'] for r in rr if r['pass'] != 'True'})),
                 n=int(rr[0]['n']), rate_core=num(rr[0]['rate_core']), txd=num(rr[0]['txd']),
                 cpu_per_core=ok[0]['cpu_per_core'] if ok else '')
        for k in NUM:
            p[k] = mean([num(r[k]) for r in ok])
        pts[(blk, cid, pf)] = p
    H = []
    for cid in CASES:
        base = pts.get(('H', cid, '0x0'))
        for pf in SETTINGS:
            p = pts.get(('H', cid, pf))
            if not p:
                continue
            row = dict(p, case=C_LABEL[cid])
            if base and base['cyc_pkt'] is not None and p['cyc_pkt'] is not None:
                row['cyc_delta'] = p['cyc_pkt'] - base['cyc_pkt']
            # all transfers of modified lines towards these cores: demand + prefetch requests answered HITM
            if p['rfo_hitm_pkt'] is not None and p['pf_hitm_pkt'] is not None:
                row['asked_pkt'] = p['rfo_hitm_pkt'] + p['pf_hitm_pkt']
            H.append(row)
    G = []
    for (blk, cid, pf), p in sorted(pts.items(), key=lambda x: (x[1]['rate_core'], x[1]['txd'] or 0)):
        if blk == 'G' or (blk == 'H' and cid in ('musq_n2_r3', 'musq_n2_r8') and pf == '0x0'):
            G.append(dict(p, case=f"mu_sq 1x2, {p['rate_core']:g} Mpps a core", ring_slots=p['txd']))
    idle = []
    for r in runs:
        if r['block'] == 'Z':
            idle.append(dict(setting=S_LABEL[r['pf']], pf=r['pf'], evset=r['evset'],
                             **{f'{k}_per_s': num(r.get(f'{k}_per_s')) for k in CNT}))
    T = []
    tp = {(p['case'], p['pf']): p for p in rows_of(os.path.join(ROOT, 'points-T.csv'))}
    for case in ('musq2x2', 'musq2x4', 'rss2'):
        base = tp.get((case, '0x0'))
        for pf in SETTINGS:
            p = tp.get((case, pf))
            if not p:
                continue
            row = dict(case=T_LABEL[case], case_id=case, pf=pf, setting=S_LABEL[pf], max_mpps=num(p['max_mpps']),
                       first_fail=p['first_fail_limit'], cyc_pkt=num(p['cyc_pkt']), cyc_pkt_max=num(p['cyc_pkt_max']),
                       cpu_per_core=p['cpu_per_core'], rfo_hitm_pkt=num(p['rfo_hitm_pkt']),
                       pf_hitm_pkt=num(p['pf_hitm_pkt']), gave_m_inv_pkt=num(p['gave_m_inv_pkt']),
                       gave_m_shared_pkt=num(p['gave_m_shared_pkt']), runs=num(p['runs']))
            if base:
                row['ratio'] = num(p['max_mpps']) / num(base['max_mpps'])
                row['cyc_delta'] = num(p['cyc_pkt']) - num(base['cyc_pkt'])
            T.append(row)
    try:
        fix = json.load(open(os.path.join(ROOT, 'state.json'))).get('fix')
    except (OSError, ValueError):
        fix = None
    res = dict(H=H, G=G, idle=idle, T=T, fix=None if fix is None else hex(fix),
               runs=len(runs), valid=sum(r['pass'] == 'True' for r in runs))
    json.dump(res, open(os.path.join(ROOT, 'analysis.json'), 'w'), indent=1)
    return res, runs


def cell(v):
    return round(v, 4) if isinstance(v, float) else v


def sheet(wb, name, cols, rows, note=None, widths=None):
    ws = wb.create_sheet(name)
    r0 = 1
    for ln in note or []:
        ws.cell(row=r0, column=1, value=ln)
        r0 += 1
    r0 += 1 if note else 0
    for j, (key, title) in enumerate(cols, 1):
        c = ws.cell(row=r0, column=j, value=title)
        c.font, c.fill = Font(bold=True), HEAD
        ws.column_dimensions[get_column_letter(j)].width = (widths or {}).get(key, max(11, min(30, len(title) + 2)))
    for i, r in enumerate(rows, r0 + 1):
        for j, (key, _) in enumerate(cols, 1):
            ws.cell(row=i, column=j, value=cell(r.get(key)))
    ws.freeze_panes = ws.cell(row=r0 + 1, column=1)
    return ws, r0 + 1, r0 + len(rows)


def pivot(wb, name, title, ytitle, rows, cats, series, key):
    """A table categories x series on its own sheet with a clustered bar chart. rows: {(cat, series): value}."""
    ws = wb.create_sheet(name)
    ws.cell(row=1, column=1, value=title).font = Font(bold=True)
    ws.cell(row=3, column=1, value=key).font = Font(bold=True)
    ws.column_dimensions['A'].width = 30
    for j, s in enumerate(series, 2):
        ws.cell(row=3, column=j, value=s).font = Font(bold=True)
        ws.column_dimensions[get_column_letter(j)].width = 18
    for i, c in enumerate(cats, 4):
        ws.cell(row=i, column=1, value=c)
        for j, s in enumerate(series, 2):
            ws.cell(row=i, column=j, value=cell(rows.get((c, s))))
    ch = BarChart()
    ch.type, ch.title, ch.height, ch.width = 'col', title, 9.5, 20
    ch.y_axis.title = ytitle
    ch.x_axis.delete = ch.y_axis.delete = False
    for j, _ in enumerate(series, 2):
        s = Series(Reference(ws, min_col=j, min_row=4, max_row=3 + len(cats)), title=ws.cell(row=3, column=j).value)
        s.graphicalProperties.solidFill = COLORS[(j - 2) % len(COLORS)]
        ch.series.append(s)
    ch.set_categories(Reference(ws, min_col=1, min_row=4, max_row=3 + len(cats)))
    ws.add_chart(ch, ws.cell(row=6 + len(cats), column=1).coordinate)


def main():
    A, runs = analyse()
    H, G, T = A['H'], A['G'], A['T']
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    ws.column_dimensions['A'].width = 124
    lines = ['mu_sq ownership transfers, 2026-11-30 (docs/results/musq-ownership-2026-11-30, finding 67)',
             'DUT danger51, MUSQ_BUILD=o3el, 128 B, 1 packet per WQE, burst 32, mu_sq without --db-wqes. Hardware '
             'prefetchers of the lane CPUs switched by MSR 0x1A4 (bits 0-3, 1 = off).',
             'H: mu_sq on one ring of 2, 4, 8 lanes and two plain SQs at fixed rates under each setting. G: ring size. '
             'T: strict maxima (3 of 3) in the configuration of record and RSS on 2 cores.',
             'Per packet: perf stat on the active lane CPUs over the whole run, divided by the packets they received.',
             'demand = ocr.demand_rfo.l3_hit.snoop_hitm (a store had to fetch a line another core held modified); '
             'prefetch = the same answer to hardware / software prefetches; gave = core_snoop_response.i_fwd_m '
             '(this core held the line modified and gave it up).',
             f"The fix chosen by the rule of the run card: {A['fix']} "
             f"({S_LABEL.get(A['fix'], 'none')}). Runs: {A['runs']} ({A['valid']} valid)."]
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
            ws.column_dimensions[get_column_letter(j)].width = 24
        for d in data:
            row += 1
            for j, v in enumerate(d, 2):
                ws.cell(row=row, column=j, value=cell(v))
        row += 2

    block('Demand requests for ownership answered "modified in another core", a packet (block H)',
          ['case', 'prefetchers', 'demand / pkt', 'L2 ownership prefetch / pkt', 'gave modified / pkt',
           'cycles a packet', 'against all on'],
          [(r['case'], r['setting'], r['rfo_hitm_pkt'], r['pf_l2_rfo_hitm_pkt'], r['gave_m_inv_pkt'], r['cyc_pkt'],
            r.get('cyc_delta')) for r in H if r['setting'] in ('all on', 'both L2 off', 'all off')])
    block('Strict maxima where the cores limit (block T and X)',
          ['case', 'prefetchers', 'Mpps', 'against all on', 'cycles a packet', 'demand / pkt'],
          [(r['case'], r['setting'], r['max_mpps'], r.get('ratio'), r['cyc_pkt'], r['rfo_hitm_pkt']) for r in T])
    hc = [('case', 'case'), ('setting', 'prefetchers'), ('pf', 'MSR 0x1A4'), ('cyc_pkt', 'cycles a packet'),
          ('cyc_delta', 'against all on'), ('cyc_pkt_max', 'busiest core'), ('rfo_hitm_pkt', 'demand RFO HITM / pkt'),
          ('pf_hitm_pkt', 'prefetch HITM / pkt'), ('pf_l2_rfo_hitm_pkt', 'L2 RFO prefetch HITM / pkt'),
          ('asked_pkt', 'demand + prefetch / pkt'), ('gave_m_inv_pkt', 'gave modified, invalidated / pkt'),
          ('gave_m_shared_pkt', 'gave modified, kept shared / pkt'), ('l2_rfo_pkt', 'L2 RFO requests / pkt'),
          ('l2_rfo_miss_pkt', 'L2 RFO misses / pkt'), ('pkts_per_rx_burst', 'pkts / RX burst'),
          ('rtt_p50', 'RTT p50 us'), ('rtt_p99', 'RTT p99 us'), ('flow_reorders', 'flow reorders'),
          ('cpu_per_core', 'busy % per core'), ('valid', 'valid runs'), ('runs', 'runs'), ('invalid', 'invalid on')]
    sheet(wb, 'H', hc, H, widths={'case': 26, 'cpu_per_core': 40})
    gc = [('case', 'case'), ('ring_slots', 'ring slots (--txd)')] + hc[3:4] + hc[6:14] + hc[18:21]
    sheet(wb, 'G', gc, G, note=['mu_sq 1x2 under the default setting on three ring sizes.'], widths={'case': 26})
    tc = [('case', 'case'), ('setting', 'prefetchers'), ('pf', 'MSR 0x1A4'), ('max_mpps', 'strict maximum Mpps'),
          ('ratio', 'against all on'), ('cyc_pkt', 'cycles a packet at the maximum'), ('cyc_delta', 'against all on'),
          ('rfo_hitm_pkt', 'demand RFO HITM / pkt'), ('pf_hitm_pkt', 'prefetch HITM / pkt'),
          ('gave_m_inv_pkt', 'gave modified, invalidated / pkt'), ('gave_m_shared_pkt', 'gave modified, shared / pkt'),
          ('first_fail', 'one step up fails on'), ('cpu_per_core', 'busy % per core'), ('runs', 'runs')]
    sheet(wb, 'T', tc, T, widths={'case': 24, 'cpu_per_core': 44})
    sheet(wb, 'Idle', [('setting', 'prefetchers'), ('pf', 'MSR 0x1A4'), ('evset', 'event set')]
          + [(f'{k}_per_s', f'{k} / s') for k in CNT], A['idle'],
          note=['mu_sq 1x4 up without traffic: the counters of its 4 polling lane CPUs together, per second.'])
    sets = [s for s in SETTINGS if any(r['pf'] == s for r in H)]
    cases = [c for c in CASES if any(r['id'] == c for r in H)]
    val = lambda key: {(C_LABEL[r['id']], S_LABEL[r['pf']]): r.get(key) for r in H}  # noqa: E731
    pivot(wb, 'Transfers', 'Demand requests for ownership answered "modified in another core", a packet', 'a packet',
          val('rfo_hitm_pkt'), [C_LABEL[c] for c in cases], [S_LABEL[s] for s in sets], 'case')
    pivot(wb, 'Prefetch transfers', 'Prefetches answered "modified in another core", a packet', 'a packet',
          val('pf_hitm_pkt'), [C_LABEL[c] for c in cases], [S_LABEL[s] for s in sets], 'case')
    pivot(wb, 'Cycles', 'Busy cycles a packet against the default (all prefetchers on)', 'cycles a packet',
          val('cyc_delta'), [C_LABEL[c] for c in cases], [S_LABEL[s] for s in sets], 'case')
    tsets = [s for s in SETTINGS if any(r['pf'] == s for r in T)]
    tcases = [c for c in T_LABEL if any(r['case_id'] == c for r in T)]
    pivot(wb, 'Maxima', 'Strict maximum, Mpps', 'Mpps', {(r['case'], r['setting']): r['max_mpps'] for r in T},
          [T_LABEL[c] for c in tcases], [S_LABEL[s] for s in tsets], 'case')
    ws = wb.create_sheet('Runs')
    if runs:
        heads = list(runs[0].keys())
        for j, h in enumerate(heads, 1):
            ws.cell(row=1, column=j, value=h).font = Font(bold=True)
        for i, r in enumerate(runs, 2):
            for j, h in enumerate(heads, 1):
                v = r[h]
                if h not in ('time', 'tag', 'id', 'pf') and v not in ('', 'True', 'False'):
                    try:
                        v = float(v)
                    except ValueError:
                        pass
                ws.cell(row=i, column=j, value=v)
        ws.freeze_panes = 'A2'
    wb.save(XLSX)
    print(XLSX)

    def bars(ax, cats, series, value, ylabel, title, fmt='{:.2f}'):
        w = 0.8 / max(1, len(series))
        for i, s in enumerate(series):
            v = [value(c, s) or 0 for c in cats]
            j = SETTINGS.index(s)  # one colour and hatch per setting, the same in every panel
            b = ax.bar([x + (i - (len(series) - 1) / 2) * w for x in range(len(cats))], v, w, color='#' + COLORS[j],
                       hatch=HATCH[j], edgecolor='white', label=S_LABEL[s])
            if len(cats) * len(series) <= 24:
                ax.bar_label(b, [fmt.format(y) for y in v], fontsize=6.5, rotation=90, padding=2)
        ax.set_xticks(range(len(cats)))
        ax.set_ylabel(ylabel)
        ax.set_title(title)
        ax.grid(alpha=0.3, axis='y')
        ax.legend(fontsize=7)

    hv = {(r['id'], r['pf']): r for r in H}
    fig, ax = plt.subplots(1, 3, figsize=(19, 5.6))
    bars(ax[0], cases, sets, lambda c, s: (hv.get((c, s)) or {}).get('rfo_hitm_pkt'), 'a packet',
         'Stores that had to fetch a line another core held modified')
    ax[0].set_xticklabels([C_LABEL[c].replace(', ', '\n').replace(' a core', '') for c in cases], fontsize=7.5)
    bars(ax[1], cases, sets, lambda c, s: (hv.get((c, s)) or {}).get('cyc_delta'), 'busy cycles a packet',
         'Cycles a packet against all prefetchers on', '{:+.0f}')
    ax[1].set_xticklabels([C_LABEL[c].replace(', ', '\n').replace(' a core', '') for c in cases], fontsize=7.5)
    tv = {(r['case_id'], r['pf']): r for r in T}
    bars(ax[2], tcases, tsets, lambda c, s: (tv.get((c, s)) or {}).get('max_mpps'), 'strict maximum, Mpps',
         'Maxima where the cores limit', '{:g}')
    ax[2].set_xticklabels([T_LABEL[c].replace(', ', '\n') for c in tcases], fontsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot.png'), dpi=130)
    plt.close(fig)
    fig, ax = plt.subplots(1, 3, figsize=(19, 5.6))
    bars(ax[0], cases, sets, lambda c, s: (hv.get((c, s)) or {}).get('pf_hitm_pkt'), 'a packet',
         'Prefetches that took a line another core held modified')
    ax[0].set_xticklabels([C_LABEL[c].replace(', ', '\n').replace(' a core', '') for c in cases], fontsize=7.5)
    bars(ax[1], cases, sets, lambda c, s: (hv.get((c, s)) or {}).get('gave_m_inv_pkt'), 'a packet',
         'Modified lines these cores gave up')
    ax[1].set_xticklabels([C_LABEL[c].replace(', ', '\n').replace(' a core', '') for c in cases], fontsize=7.5)
    mk = ['o', 's', '^', 'D']
    for i, r in enumerate(sorted({g['rate_core'] for g in G})):
        pts = sorted((g['ring_slots'], g['rfo_hitm_pkt']) for g in G if g['rate_core'] == r and g['rfo_hitm_pkt'] is not None)
        ax[2].plot([p[0] for p in pts], [p[1] for p in pts], marker=mk[i], color='#' + COLORS[i],
                   label=f'mu_sq 1x2, {r:g} Mpps a core')
    ax[2].set_xscale('log', base=2)
    ax[2].set_xlabel('ring slots (--txd)')
    ax[2].set_ylabel('demand RFOs answered HITM, a packet')
    ax[2].set_title('Ring size (default prefetchers)')
    ax[2].set_ylim(bottom=0)
    ax[2].grid(alpha=0.3)
    ax[2].legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot-detail.png'), dpi=130)
    plt.close(fig)
    print(os.path.join(ROOT, 'plot.png'), os.path.join(ROOT, 'plot-detail.png'))
    if '--print' in sys.argv:
        f = lambda v, n=3: '-' if v is None else f'{v:.{n}f}'  # noqa: E731
        print(f"\n{'case':26s} {'prefetchers':18s} {'cyc/pkt':>8s} {'delta':>7s} {'demand':>7s} {'prefetch':>8s} "
              f"{'L2rfoPF':>8s} {'gave':>7s} {'gaveS':>7s} {'l2rfo':>7s} {'miss':>7s} valid")
        for r in H:
            print(f"{r['case']:26s} {r['setting']:18s} {f(r['cyc_pkt'], 1):>8s} {f(r.get('cyc_delta'), 1):>7s} "
                  f"{f(r['rfo_hitm_pkt']):>7s} {f(r['pf_hitm_pkt']):>8s} {f(r['pf_l2_rfo_hitm_pkt']):>8s} "
                  f"{f(r['gave_m_inv_pkt']):>7s} {f(r['gave_m_shared_pkt']):>7s} {f(r['l2_rfo_pkt']):>7s} "
                  f"{f(r['l2_rfo_miss_pkt']):>7s} {r['valid']}/{r['runs']} {r['invalid']}")
        print('\nG:', [(g['case'], g['ring_slots'], f(g['rfo_hitm_pkt']), f(g['cyc_pkt'], 1)) for g in G])
        print('\nT:')
        for r in T:
            print(f"{r['case']:24s} {r['setting']:18s} max {r['max_mpps']:5.1f} ({f(r.get('ratio'))}) cyc "
                  f"{f(r['cyc_pkt'], 1)} demand {f(r['rfo_hitm_pkt'])} prefetch {f(r['pf_hitm_pkt'])} gave "
                  f"{f(r['gave_m_inv_pkt'])} fails {r['first_fail']} cpu {r['cpu_per_core'][:23]}")


if __name__ == '__main__':
    main()
