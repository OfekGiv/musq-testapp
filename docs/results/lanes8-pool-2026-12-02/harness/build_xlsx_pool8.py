#!/usr/bin/env python3
"""Workbook docs/results/lanes8-pool-2026-12-02.xlsx, analysis.json and plot.png from runs.csv and points.csv of the
8-lane pool campaign. Plain values, a native bar chart on them."""
import csv
import json
import os

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart import BarChart, Reference  # noqa: E402
from openpyxl.chart.label import DataLabelList  # noqa: E402
from openpyxl.styles import Font, PatternFill  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
XLSX = os.path.join(os.path.dirname(ROOT), 'lanes8-pool-2026-12-02.xlsx')
HEAD = PatternFill('solid', fgColor='E8EEF7')
# case, label, design, ring, pools, mbufs a pool, how the pool was set, colour, hatch
CASES = [('musq1x8_t32k', 'mu_sq 1x8, ring 32768, 8 x 65,535', 'mu_sq', 32768, 8, 65535, 'derived', '1e3a8a', '//'),
         ('musq1x8_t32k_p16k', 'mu_sq 1x8, ring 32768, 8 x 16,383', 'mu_sq', 32768, 8, 16383, '--pool-size', '93c5fd', '//'),
         ('musq1x8_t8k', 'mu_sq 1x8, ring 8192, 8 x 16,383', 'mu_sq', 8192, 8, 16383, 'derived', '93c5fd', ''),
         ('musq1x8_t8k_p64k', 'mu_sq 1x8, ring 8192, 8 x 65,535', 'mu_sq', 8192, 8, 65535, '--pool-size', '1e3a8a', ''),
         ('swsq1x8_t32k', 'sw-sq 1x8, ring 32768, 1 x 131,071', 'sw-sq', 32768, 1, 131071, 'derived', 'fdba74', 'xx'),
         ('swsq1x8_t32k_p512k', 'sw-sq 1x8, ring 32768, 1 x 524,287', 'sw-sq', 32768, 1, 524287, '--pool-size', '9a3412', 'xx')]
E_CASE = 'musq1x8_t32k_p16k'
E_WORK = {'nat': 'NAT', 'w1': '1 us of work a packet'}


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def mean(rows, k):
    v = [num(r.get(k)) for r in rows]
    v = [x for x in v if x is not None]
    return sum(v) / len(v) if v else None


def main():
    runs = list(csv.DictReader(open(os.path.join(ROOT, 'runs.csv'))))
    allpts = list(csv.DictReader(open(os.path.join(ROOT, 'points.csv'))))
    pts = {r['case']: r for r in allpts if r['work'] == 'w0'}      # block D; block E's are the other works
    judged = [r for r in runs if r['phase'] in ('ladder', 'bisect', 'confirm')]
    out = dict(runs=len(runs), judged=len(judged),
               out_of_order=sum(1 for r in runs if (num(r.get('flow_reorders')) or 0) > 0), points=[])
    for case, label, design, ring, pools, mbufs, how, col, hatch in CASES:
        p = pts.get(case)
        if not p:
            continue
        mx = float(p['max_mpps'])
        mine = [r for r in judged if r['id'] == f'{case}_w0_b32']
        ok = [r for r in mine if r['pass'] == 'True' and abs(float(r['target_mpps']) - mx) < 1e-6]
        fails = sorted((r for r in mine if r['pass'] != 'True'), key=lambda r: float(r['target_mpps']))
        cpu = [sum(x) / len(x) for x in zip(*([float(v) for v in r['cpu_per_core'].split('/')] for r in ok))]
        out['points'].append(dict(
            case=case, label=label, design=design, ring=ring, slots_a_lane=ring // 8, pools=pools, pool_mbufs=mbufs,
            mbufs_in_all=pools * mbufs, pool_set=how, max_mpps=mx, first_fail_mpps=num(p['first_fail_mpps']),
            first_fail=p['first_fail_limit'], resolution=num(p['resolution']), start_mpps=num(p['start_mpps']),
            search_runs=len(mine), busy=sum(cpu) / len(cpu), busy_max=max(cpu), cyc_pkt=mean(ok, 'cyc_pkt'),
            pkts_per_rx_burst=mean(ok, 'pkts_per_rx_burst'), rtt_p50=mean(ok, 'rtt_p50'), rtt_p99=mean(ok, 'rtt_p99'),
            rtt_p999=mean(ok, 'rtt_p999'), matched_pct=mean(ok, 'matched_pct'),
            pools_seen=sorted({(r['pools'], r['pool_mbufs']) for r in mine}),
            fails=[dict(rate=float(r['target_mpps']), limit=r['limit'], forwarded=num(r['forwarded_mpps']),
                        refused=num(r['steady_refused']), rx_missed=num(r['steady_rx_missed']),
                        nic_discards=num(r['steady_nic_discards']), late=num(r['steady_sn_late'])) for r in fails],
            sn_late=sum(int(num(r.get('sn_late')) or 0) for r in ok),
            sn_rebase=sum(int(num(r.get('sn_rebase')) or 0) for r in ok),
            db_busy=mean(ok, 'db_busy_frac'), comp_busy=mean(ok, 'comp_busy_frac')))
    # block E: the small-pool case at the other works, beside finding 74's first run of mu_sq 1x8 (large pools) and
    # its sw-sq 1x8 (read from that campaign's analysis.json: build its workbook first)
    lanes_json = os.path.join(os.path.dirname(ROOT), 'lanes-scaling-2026-12-02', 'analysis.json')
    lby = ({(p['case'], p['work']): p for p in json.load(open(lanes_json))['points']}
           if os.path.exists(lanes_json) else {})
    out['block_e'] = []
    for r in allpts:
        if r['case'] != E_CASE or r['work'] == 'w0':
            continue
        mx = float(r['max_mpps'])
        mine = [x for x in judged if x['id'] == f"{E_CASE}_{r['work']}_b32"]
        ok = [x for x in mine if x['pass'] == 'True' and abs(float(x['target_mpps']) - mx) < 1e-6]
        cpu = [sum(x) / len(x) for x in zip(*([float(v) for v in x['cpu_per_core'].split('/')] for x in ok))]
        mu = lby.get(('musq1x8', r['work'])) or {}
        first = mu.get('first_run') or (mu if mu.get('large_pools') else {})
        sw = lby.get(('swsq1x8', r['work'])) or {}
        out['block_e'].append(dict(
            work=E_WORK[r['work']], max_mpps=mx, first_fail_mpps=num(r['first_fail_mpps']),
            first_fail=r['first_fail_limit'], resolution=num(r['resolution']), search_runs=len(mine),
            busy=sum(cpu) / len(cpu), cyc_pkt=mean(ok, 'cyc_pkt'), work_cyc_pkt=mean(ok, 'work_cyc_pkt'),
            nf_cyc_pkt=mean(ok, 'nf_cyc_pkt'), rtt_p50=mean(ok, 'rtt_p50'), rtt_p99=mean(ok, 'rtt_p99'),
            rtt_p999=mean(ok, 'rtt_p999'), first_run_mpps=first.get('max_mpps'), first_run_busy=first.get('busy'),
            first_run_fails=first.get('first_fail'), swsq_mpps=sw.get('max_mpps'), swsq_busy=sw.get('busy'),
            fails=[dict(rate=float(x['target_mpps']), limit=x['limit'], forwarded=num(x['forwarded_mpps']))
                   for x in sorted(mine, key=lambda x: float(x['target_mpps'])) if x['pass'] != 'True']))
    json.dump(out, open(os.path.join(ROOT, 'analysis.json'), 'w'), indent=1)
    P = out['points']
    g = lambda v, f='{:.1f}': '-' if v is None else f.format(v)  # noqa: E731
    print(f"runs {out['runs']}, judged {out['judged']}, out of order {out['out_of_order']}")
    for e in out['block_e']:
        print(f"block E {e['work']:22s} max {e['max_mpps']:6.2f} next {g(e['first_fail_mpps'], '{:g}')} fails "
              f"{e['first_fail']:8s} busy {e['busy']:.0f} % cyc/pkt {g(e['cyc_pkt'])} RTT p50/p99 "
              f"{g(e['rtt_p50'], '{:.0f}')}/{g(e['rtt_p99'], '{:.0f}')} us, {e['search_runs']} runs | finding 74 with "
              f"the large pools {g(e['first_run_mpps'], '{:g}')}, sw-sq 1x8 {g(e['swsq_mpps'], '{:g}')}")
    for p in P:
        print(f"{p['label']:36s} max {p['max_mpps']:6.2f}  next {g(p['first_fail_mpps'], '{:g}')} fails {p['first_fail']:10s}"
              f" busy {p['busy']:.0f} % cyc/pkt {g(p['cyc_pkt'])} RTT p50/p99 {g(p['rtt_p50'], '{:.0f}')}/"
              f"{g(p['rtt_p99'], '{:.0f}')} us, {p['search_runs']} runs, pools seen {p['pools_seen']}")

    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    lines = ['What holds one mu_sq ring of 8 lanes at 34 Mpps: the lanes, the ring depth or the mbuf pools? 2026-12-02 '
             '(docs/results/lanes8-pool-2026-12-02, finding 75)',
             "Finding 74's musq1x8 and swsq1x8 command lines without work; only --txd and --pool-size differ. Strict "
             f"maxima (3 of 3), one flow, 128 B, bursts of 32. Responses out of order in {out['out_of_order']} of the "
             f"{out['runs']} runs."]
    for i, ln in enumerate(lines, 1):
        ws.cell(row=i, column=1, value=ln)
    ws['A1'].font = Font(bold=True, size=12)
    cols = [('label', 'case'), ('design', 'design'), ('ring', 'ring slots (--txd)'), ('slots_a_lane', 'slots a lane'),
            ('pools', 'pools'), ('pool_mbufs', 'mbufs a pool'), ('mbufs_in_all', 'mbufs in all'),
            ('pool_set', 'pool size from'), ('max_mpps', 'strict maximum Mpps'), ('first_fail_mpps', 'next step Mpps'),
            ('first_fail', 'it fails on'), ('busy', 'CPU busy a core %'), ('busy_max', 'busiest core %'),
            ('cyc_pkt', 'busy cycles a packet'), ('pkts_per_rx_burst', 'packets an RX burst'), ('rtt_p50', 'RTT p50 us'),
            ('rtt_p99', 'p99'), ('rtt_p999', 'p99.9'), ('matched_pct', 'matched %'), ('resolution', 'resolution Mpps'),
            ('search_runs', 'search runs')]
    r0 = 5
    for j, (_, h) in enumerate(cols, 1):
        c = ws.cell(row=r0 - 1, column=j, value=h)
        c.font, c.fill = Font(bold=True), HEAD
        ws.column_dimensions[get_column_letter(j)].width = 36 if j == 1 else 14
    for i, p in enumerate(P):
        for j, (k, _) in enumerate(cols, 1):
            v = p.get(k)
            ws.cell(row=r0 + i, column=j, value=round(v, 3) if isinstance(v, float) else v)
    if P:
        ch = BarChart()
        ch.type = 'col'
        ch.title, ch.y_axis.title = 'Strict maximum, one flow on one ring of 8', 'Mpps'
        mcol = [k for k, _ in cols].index('max_mpps') + 1
        ch.add_data(Reference(ws, min_col=mcol, min_row=r0 - 1, max_row=r0 + len(P) - 1), titles_from_data=True)
        ch.set_categories(Reference(ws, min_col=1, min_row=r0, max_row=r0 + len(P) - 1))
        ch.series[0].graphicalProperties.solidFill = '2563eb'
        ch.dataLabels = DataLabelList()
        ch.dataLabels.showVal = True
        ch.legend = None
        ch.height, ch.width = 10, 24
        ch.x_axis.delete = ch.y_axis.delete = False
        ws.add_chart(ch, f'A{r0 + len(P) + 2}')
    if out['block_e']:
        er = r0 + len(P) + 26
        ws.cell(row=er, column=1, value='Block E: mu_sq 1x8, ring 32768, pools 8 x 16,383, at the other works of finding '
                '74 (its chart takes these points)').font = Font(bold=True)
        ecols = [('work', 'work'), ('max_mpps', 'strict maximum Mpps'), ('first_fail_mpps', 'next step Mpps'),
                 ('first_fail', 'it fails on'), ('busy', 'CPU busy a core %'), ('cyc_pkt', 'busy cycles a packet'),
                 ('rtt_p50', 'RTT p50 us'), ('rtt_p99', 'p99'), ('first_run_mpps', 'finding 74, pools 8 x 65,535: Mpps'),
                 ('first_run_busy', 'its CPU busy %'), ('swsq_mpps', 'sw-sq 1x8 (1 x 131,071): Mpps'),
                 ('swsq_busy', 'its CPU busy %'), ('search_runs', 'search runs')]
        for j, (_, h) in enumerate(ecols, 1):
            c = ws.cell(row=er + 1, column=j, value=h)
            c.font, c.fill = Font(bold=True), HEAD
        for i, e in enumerate(out['block_e']):
            for j, (k, _) in enumerate(ecols, 1):
                v = e.get(k)
                ws.cell(row=er + 2 + i, column=j, value=round(v, 3) if isinstance(v, float) else v)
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

    fig, ax = plt.subplots(1, 2, figsize=(15, 5.6))
    spec = {c[0]: c for c in CASES}
    names = [p['case'] for p in P]
    xl = [f"{p['design']}\nring {p['ring']}\n{p['pools']} x {p['pool_mbufs']:,}\n= {p['mbufs_in_all'] // 1000} K mbufs" for p in P]
    for a, key, title, yl, fmt in ((ax[0], 'max_mpps', 'Strict maximum, one flow on one ring of 8 cores, no work', 'Mpps', '{:g}'),
                                   (ax[1], 'busy', 'CPU busy a core at the maximum', '% busy (mean of the cores)', '{:.0f}')):
        b = a.bar(range(len(P)), [p[key] for p in P], 0.62, color=['#' + spec[n][7] for n in names],
                  hatch=[spec[n][8] for n in names], edgecolor='white')
        a.bar_label(b, [fmt.format(p[key]) for p in P], fontsize=10, padding=2)
        a.set_xticks(range(len(P)), xl, fontsize=8)
        a.set_title(title)
        a.set_ylabel(yl)
        a.margins(y=0.12)
        a.grid(axis='y', alpha=0.3)
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot.png'), dpi=110)
    plt.close(fig)


if __name__ == '__main__':
    main()
