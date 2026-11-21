#!/usr/bin/env python3
"""Workbook of the LB tests (1, 2, 3, 5 flows and the MAWI trace over 2 SAs): docs/results/lb-flows-2026-11-14.xlsx,
plot.png and plot-detail.png.

From runs.csv (lbflows.py). Measured numbers only, as plain values (no LibreOffice on the hosts); native Excel charts on
the tables' cells, every line with its own marker symbol (CLAUDE.md), the same in the PNGs. Pass/fail per rate uses
runs 1 and 2; a rerun of an isolated failure (run 3) is listed apart. Per test: a bar chart of the maxima (value on the
bar, busiest core in the category label) and line charts of forwarded, lost, busiest-core load and CPU against offered;
the trace adds flow reorders per million (runs without whole-run loss only, the template default).
"""
import csv
import os
import sys
from collections import defaultdict

import matplotlib

matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart.marker import Marker  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, '..', 'trace-nat-2026-11-07', 'harness'))
import build_xlsx as B  # noqa: E402  (table, chart, cell helpers)

OUT = os.path.join(os.path.dirname(ROOT), 'lb-flows-2026-11-14.xlsx')
PNG = os.path.join(ROOT, 'plot.png')                # the maxima, one panel per test
PNG_DETAIL = os.path.join(ROOT, 'plot-detail.png')  # forwarded, lost, busiest core load and CPU (+ order), per test
TESTS = {'f1': '1 flow', 'f2': '2 flows', 'f3': '3 flows', 'f5': '5 flows', 'trace': 'Real traffic (MAWI, 2 SAs)'}
CASES = ['rss2', 'musq2x2', 'swsq2x2', 'musq2x4', 'swsq2x4']
COLOR = {'rss2': '1BAF7A', 'musq2x2': '2A78D6', 'musq2x4': '163F73', 'swsq2x2': 'EB6834', 'swsq2x4': '9C3A12'}
XL_MARK = {'rss2': 'diamond', 'musq2x2': 'square', 'musq2x4': 'triangle', 'swsq2x2': 'circle', 'swsq2x4': 'x'}
MPL_MARK = {'rss2': 'D', 'musq2x2': 's', 'musq2x4': '^', 'swsq2x2': 'o', 'swsq2x4': 'X'}
DASH = {'rss2': None, 'musq2x2': None, 'swsq2x2': None, 'musq2x4': 'dash', 'swsq2x4': 'dash'}
LABEL = {'rss2': 'RSS2 (2 cores)', 'musq2x2': 'MUSQ2x2 (4 cores, 2 groups x 2 lanes)',
         'swsq2x2': 'SWSQ2x2 stride (4 cores, 2 groups x 2 lanes)',
         'musq2x4': 'MUSQ2x4 (8 cores, 2 groups x 4 lanes)', 'swsq2x4': 'SWSQ2x4 stride (8 cores, 2 groups x 4 lanes)'}
SHORT = {'rss2': 'RSS2', 'musq2x2': 'MUSQ2x2', 'swsq2x2': 'SWSQ2x2 stride', 'musq2x4': 'MUSQ2x4',
         'swsq2x4': 'SWSQ2x4 stride'}
TICK = {'rss2': 'RSS2\n2 cores', 'musq2x2': 'MUSQ2x2\n4 cores', 'swsq2x2': 'SWSQ2x2\n4 cores',
        'musq2x4': 'MUSQ2x4\n8 cores', 'swsq2x4': 'SWSQ2x4\n8 cores'}


def busiest_core(tag):
    """From the run's DUT CSV, over the same steady windows as the verdict: the busiest core's (most RX) busy cycles
    per packet, NF cycles per packet, mean RX burst and clock (runs.csv's cyc_per_pkt is a mean over all cores)."""
    win, secs = defaultdict(lambda: defaultdict(dict)), {}
    with open(os.path.join(ROOT, 'raw', f'dut_{tag}.csv')) as f:
        for x in csv.reader(f):
            if len(x) != 11 or x[4] != '0':
                continue
            w = int(x[1])
            secs[w] = float(x[3])
            win[w][(x[5], x[6])][x[7]] = int(x[9])
    off = {w: win[w][('summary', 'port0')].get('offered_pps', 0) / secs[w] for w in win}
    top = max(off.values())
    plat = [w for w in sorted(win) if off[w] >= 0.98 * top]
    plat = plat[1:-1] if len(plat) >= 4 else plat
    T = sum(secs[w] for w in plat)
    cores = {i for w in win for s, i in win[w] if s == 'core'}
    get = lambda c, m: sum(win[w][('core', c)].get(m, 0) for w in plat)  # noqa: E731
    c = max(cores, key=lambda i: get(i, 'rx_packets'))
    rx = get(c, 'rx_packets') or 1
    return dict(busiest_cyc_per_pkt=get(c, 'cycles_used') / rx, busiest_nf_cyc=get(c, 'nf_cycles') / (get(c, 'nf_pkts') or 1),
                busiest_burst=rx / (get(c, 'rx_bursts') or 1),
                clock_ghz=(get(c, 'cycles_used') + get(c, 'cycles_wasted')) / T / 1e9)


def load():
    with open(os.path.join(ROOT, 'runs.csv')) as f:
        rows = [{k: B.num(v) for k, v in r.items()} for r in csv.DictReader(f)]
    rows = [r for r in rows if r['block'] == 'main']
    for r in rows:
        r.update({k: round(v, 3) for k, v in busiest_core(r['tag']).items()})
    return rows


def per_core(s):
    return [float(x) for x in str(s).split('/') if x not in ('', 'None')]


def passed(x):
    return x['pass'] in (True, 'yes')


def order_of(rr):
    """Order from the runs without any whole-run loss only (the template's default, E. "Order from"): a run that
    stranded or lost packets reorders for the rest of the run (finding 35), which is a different effect."""
    clean = [x for x in rr if not x['whole_run_limit']]
    if not clean:
        return dict(flow_reorder_ppm=None, flow_max_back=None, flow_reorders3=None, order_runs=0)
    n = len(clean)
    return dict(flow_reorder_ppm=sum(float(x['flow_reorder_ppm'] or 0) for x in clean) / n,
                flow_max_back=max(float(x['flow_max_back'] or 0) for x in clean),
                flow_reorders3=sum(float(x['flow_reorders3'] or 0) for x in clean) / n, order_runs=n)


def summarise(rows):
    acc, rerun = defaultdict(list), {}
    for r in rows:
        if r['rep'] == 3:
            rerun[(r['case'], r['target_mpps'])] = r
        else:
            acc[(r['case'], r['target_mpps'])].append(r)
    out = []
    for (case, t), rr in sorted(acc.items(), key=lambda kv: (CASES.index(kv[0][0]), kv[0][1])):
        n = len(rr)
        mean = lambda k: sum(float(x[k] or 0) for x in rr) / n  # noqa: E731
        cpu = [max(per_core(x['cpu_per_core']) or [0]) for x in rr]
        load_ = [max(per_core(x['rx_per_core_mpps']) or [0]) for x in rr]
        steady_pkts = sum(float(x['offered_mpps']) * 1e6 * float(x['steady_windows'] or 0) for x in rr)
        r3 = rerun.get((case, t))
        out.append(dict(case=case, label=LABEL[case], target_mpps=t, runs=n, passed=sum(1 for x in rr if passed(x)),
                        limits=', '.join(sorted({str(x['limit']) for x in rr if x['limit']})) or '-',
                        rerun='-' if r3 is None else ('pass' if passed(r3) else f"fail {r3['limit']}"),
                        whole_run=', '.join(sorted({str(x['whole_run_limit']) for x in rr if x['whole_run_limit']})) or '-',
                        offered_mpps=mean('offered_mpps'), forwarded_mpps=mean('forwarded_mpps'),
                        steady_nic_tx_mpps=mean('steady_nic_tx_mpps'),
                        steady_lost_pct=100 * sum(float(x['steady_rx_missed'] or 0) + float(x['steady_refused'] or 0)
                                                  for x in rr) / max(1.0, steady_pkts),
                        steady_rx_missed=mean('steady_rx_missed'), steady_refused=mean('steady_refused'),
                        stranded=mean('stranded'), rx_lost_whole_run=mean('rx_lost_whole_run'),
                        busiest_core_mpps=sum(load_) / n, busiest_core_share=mean('busiest_core_share'),
                        busiest_cpu=sum(cpu) / n, busiest_cyc_per_pkt=mean('busiest_cyc_per_pkt'),
                        busiest_nf_cyc=mean('busiest_nf_cyc'), nf_ns=mean('nf_ns'), busiest_burst=mean('busiest_burst'),
                        clock_ghz=mean('clock_ghz'), cpu_per_core=rr[-1]['cpu_per_core'],
                        rx_per_core_mpps=rr[-1]['rx_per_core_mpps'], group_shares=rr[-1]['group_shares'] or '-',
                        lane_shares=rr[-1]['lane_shares'] or '-', req_lost=mean('req_lost'),
                        req_rx_missed=mean('req_rx_missed'), bad_syndrome=sum(float(x['bad_syndrome'] or 0) for x in rr),
                        nf_miss=sum(float(x['nf_miss'] or 0) for x in rr),
                        # generator-bound: the generator fell short and the DUT lost nothing (no TX, no RX) in any run
                        gen_only=any('GEN' in str(x['limit']) for x in rr)
                        and not any({'TX', 'RX'} & set(str(x['limit']).split('+')) for x in rr),
                        **order_of(rr)))
    return out


def maxima(summ):
    out = []
    for case in CASES:
        pts = [s for s in summ if s['case'] == case]
        if not pts:
            continue
        ok = [s for s in pts if s['passed'] == s['runs']]
        best = max(ok, key=lambda s: s['target_mpps']) if ok else None
        above = [s for s in pts if best is None or s['target_mpps'] > best['target_mpps']]
        nxt = min(above, key=lambda s: s['target_mpps']) if above else None
        top = max(pts, key=lambda s: s['forwarded_mpps'])
        g = lambda k: best[k] if best else None  # noqa: E731
        m = dict(case=case, label=LABEL[case], max_mpps=g('target_mpps'), fwd_at_max=g('forwarded_mpps'),
                 busiest_core_at_max=g('busiest_core_mpps'), share_at_max=g('busiest_core_share'),
                 cpu_at_max=g('busiest_cpu'), cyc_at_max=g('busiest_cyc_per_pkt'), nf_cyc_at_max=g('busiest_nf_cyc'),
                 burst_at_max=g('busiest_burst'), ppm_at_max=g('flow_reorder_ppm'),
                 next_mpps=nxt['target_mpps'] if nxt else None, next_limit=nxt['limits'] if nxt else '',
                 next_passed=f"{nxt['passed']}/{nxt['runs']}" if nxt else '',
                 next_fwd=nxt['forwarded_mpps'] if nxt else None,
                 top_fwd=top['forwarded_mpps'], top_at=top['target_mpps'])
        m['gen'] = bool(nxt and nxt['gen_only'])
        m['bar_label'] = (f"{SHORT[case]}: busiest core {m['busiest_core_at_max']:.1f} Mpps, {m['cpu_at_max']:.0f} %"
                          f"{' (at least: the generator stopped it)' if m['gen'] else ''}" if best else SHORT[case])
        out.append(m)
    return out


SUM_COLS = [('Case', 'label', None), ('Target, Mpps', 'target_mpps', '0.0'), ('Runs', 'runs', '0'),
            ('Passed (steady)', 'passed', '0'), ('What failed (steady)', 'limits', None),
            ('Rerun (isolated failure)', 'rerun', None),
            ('Whole run (start, stranded)', 'whole_run', None), ('Offered, Mpps', 'offered_mpps', '0.00'),
            ('Forwarded, Mpps', 'forwarded_mpps', '0.00'), ('NIC TX steady, Mpps', 'steady_nic_tx_mpps', '0.00'),
            ('Lost in steady windows (RX missed + TX refused), %', 'steady_lost_pct', '0.000'),
            ('RX missed in steady windows', 'steady_rx_missed', '#,##0'),
            ('Refused in steady windows', 'steady_refused', '#,##0'),
            ('RX lost, whole run', 'rx_lost_whole_run', '#,##0'), ('Stranded at the end', 'stranded', '#,##0'),
            ('Busiest core, Mpps', 'busiest_core_mpps', '0.00'), ('Busiest core share', 'busiest_core_share', '0.000'),
            ('Busiest core CPU busy %', 'busiest_cpu', '0.0'),
            ('Busiest core: busy cycles per packet', 'busiest_cyc_per_pkt', '0'),
            ('Busiest core: NF (LB) cycles per packet', 'busiest_nf_cyc', '0'), ('NF ns per packet', 'nf_ns', '0.0'),
            ('Busiest core: mean RX burst', 'busiest_burst', '0.0'), ('Clock, GHz', 'clock_ghz', '0.00'),
            ('CPU busy % per core (last run)', 'cpu_per_core', None),
            ('RX per core, Mpps (last run)', 'rx_per_core_mpps', None), ('Group shares', 'group_shares', None),
            ('Lane shares per group', 'lane_shares', None),
            ('Requester lost (mean)', 'req_lost', '#,##0'), ('Requester RX missed (mean)', 'req_rx_missed', '#,##0'),
            ('Bad syndromes', 'bad_syndrome', '0'), ('NF misses', 'nf_miss', '0')]
ORDER_COLS = [('Flow reorders per million responses (runs without whole-run loss)', 'flow_reorder_ppm', '#,##0'),
              ('Runs the order is from', 'order_runs', '0'),
              ('Flow reorders 3 or more back (mean)', 'flow_reorders3', '#,##0'), ('Flow max back', 'flow_max_back', '#,##0')]
MAX_COLS = [('Case', 'label', None), ('Bar label', 'bar_label', None),
            ('Highest rate, both runs pass, Mpps', 'max_mpps', '0.0'),
            ('Forwarded there', 'fwd_at_max', '0.00'), ('Busiest core there, Mpps', 'busiest_core_at_max', '0.00'),
            ('Busiest core share', 'share_at_max', '0.000'), ('Busiest core CPU %', 'cpu_at_max', '0.0'),
            ('Busiest core cycles per packet', 'cyc_at_max', '0'), ('Busiest core LB cycles per packet', 'nf_cyc_at_max', '0'),
            ('Busiest core RX burst', 'burst_at_max', '0.0'),
            ('Next rate', 'next_mpps', '0.0'), ('Passed there', 'next_passed', None),
            ('What failed there', 'next_limit', None), ('Forwarded there (mean), Mpps', 'next_fwd', '0.00'),
            ('Most forwarded in any point, Mpps', 'top_fwd', '0.00'), ('at target', 'top_at', '0.0')]
VIEWS = (('forwarded_mpps', 'Forwarded (Mpps)'), ('steady_lost_pct', 'Lost in steady windows (% of offered)'),
         ('busiest_core_mpps', 'Busiest core, Mpps received'), ('busiest_cpu', 'Busiest core, CPU busy %'))
ORDER_VIEW = ('flow_reorder_ppm', 'Reorders per million (clean runs)')


def add(ch, ws, xcol, ycol, r1, r2, case):
    s = B.Series(B.Reference(ws, min_col=ycol, min_row=r1, max_row=r2),
                 B.Reference(ws, min_col=xcol, min_row=r1, max_row=r2), title=SHORT[case])
    s.smooth = False
    s.graphicalProperties = B.GraphicalProperties(ln=B.LineProperties(solidFill=COLOR[case], w=19050,
                                                                      prstDash=DASH[case]))
    s.marker = Marker(symbol=XL_MARK[case], size=8)
    s.marker.graphicalProperties = B.GraphicalProperties(solidFill=COLOR[case],
                                                         ln=B.LineProperties(solidFill=COLOR[case]))
    ch.series.append(s)


def build(rows):
    tests = [t for t in TESTS if any(r['test'] == t for r in rows)]
    per = {t: summarise([r for r in rows if r['test'] == t]) for t in tests}
    mxs = {t: maxima(per[t]) for t in tests}
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    ws.column_dimensions['A'].width = 140
    for i, t in enumerate([
        'The LB network function (stateless Maglev: --nf lb, 16 services x 64 backends from a pool of 1,024, tables of '
        '65,537 slots) with 1, 2, 3 and 5 synthetic flows and with real traffic: RSS2 (2 cores), MUSQ2x2 and SWSQ2x2 '
        'stride (4 cores), MUSQ2x4 and SWSQ2x4 stride (8 cores) (docs/results/lb-flows-2026-11-14/README.md).',
        'Synthetic: N flows = N sources (one 5-tuple each: sport 1025 -> dport 12345, destination 2.2.2.2), picked for '
        'the most even split on rss2\'s cores and on the groups (1:0, 1:1, 2:1, 3:2); 128 B at the application. rss2: '
        'plain UDP; the 2x cases: ESP, one NIC SA per source, 162 B on the wire, decrypted and stripped by the DUT NIC. '
        'Requester lcores 8, 8, 12, 10. --work header.',
        'Real traffic: the MAWI trace of finding 36 over 2 SAs (one per group) as finding 41, 14 requester lcores, '
        '--work fixed:0; rss2 uses esp_rss.',
        'DUT: -O3, 1 packet per WQE. rss2 on 20,22 (--txd 4096 --rxd 1024 --rx-burst 64 --tx-burst 64); 2x2 on 20,22 | '
        '24,26 (--txd 8192 --rxd 4096); 2x4 on 14,16,20,22 | 24,26,28,30 (--txd 16384 --rxd 2048); --group-hash src.',
        'Pass (throughput): nothing missed at RX and nothing refused at TX in the steady windows, offered >= 98 % of the '
        'target; both runs at a rate must pass. Schedule: each case from its start rate by 4 Mpps until both runs '
        'fail (a case failing both at its start steps down by 4), then 2 runs 2 Mpps below the first failing rate, '
        'one rerun of each isolated failure. Order (trace only): each flow\'s own sequence, counted by the requester, '
        'runs without whole-run loss only.'], 1):
        B.cell(ws, i, 1, t, wrap=True)
    # Overview: the maxima, tests x cases.
    ws = wb.create_sheet('Maxima')
    B.cell(ws, 1, 1, 'Highest rate where both runs pass, Mpps (">=" where the next rate was generator-bound)', bold=True)
    for j, case in enumerate(CASES, 2):
        B.cell(ws, 2, j, SHORT[case], bold=True, fill=B.HEAD)
        ws.column_dimensions[B.L(j)].width = 18
    ws.column_dimensions['A'].width = 28
    for i, t in enumerate(tests, 3):
        B.cell(ws, i, 1, TESTS[t], bold=True)
        for m in mxs[t]:
            B.cell(ws, i, 2 + CASES.index(m['case']), m['max_mpps'], fmt='0.0')
        gen = [SHORT[m['case']] for m in mxs[t] if m['gen']]
        B.cell(ws, i, 2 + len(CASES), ('>= (generator-bound): ' + ', '.join(gen)) if gen else '')
    overview_chart(ws, 3, 2 + len(tests), tests)
    for test in tests:
        name = TESTS[test]
        ws = wb.create_sheet(f'{test} max')
        cm, r1, r2 = B.table(ws, 1, MAX_COLS, mxs[test], f'{name}: where each case stops (2 runs per rate)')
        bar_chart(ws, cm, r1, r2, name, [m['case'] for m in mxs[test]])
        ws = wb.create_sheet(f'{test} throughput')
        cols = SUM_COLS + (ORDER_COLS if test == 'trace' else [])
        views = VIEWS + ((ORDER_VIEW,) if test == 'trace' else ())
        r, blocks = 1, []
        for case in CASES:
            pts = [s for s in per[test] if s['case'] == case]
            if pts:
                cmp_, a1, a2 = B.table(ws, r, cols, pts, f'{name}: {LABEL[case]}')
                blocks.append((case, cmp_, a1, a2))
                r = a2 + 3
        for j, (key, yt) in enumerate(views):
            ch = B.chart(f'{name}, LB: {yt.lower()} against offered', 'Offered (Mpps)', yt)
            for case, cmp_, a1, a2 in blocks:
                add(ch, ws, cmp_['offered_mpps'], cmp_[key], a1, a2, case)
            ws.add_chart(ch, f'{B.L(len(cols) + 2)}{2 + 26 * j}')
    allr = sorted(rows, key=lambda x: (list(TESTS).index(x['test']), CASES.index(x['case']), x['target_mpps'], x['rep']))
    if rows:
        B.table(wb.create_sheet('Runs'), 1, [(k, k, None) for k in rows[0].keys()], allr, f'All {len(allr)} runs')
    wb.save(OUT)
    plot(per, tests)
    plot_max(mxs, tests)
    print(f'wrote {OUT}, {PNG} and {PNG_DETAIL}')
    for t in tests:
        for m in mxs[t]:
            print(t, {k: m[k] for k in ('case', 'max_mpps', 'gen', 'busiest_core_at_max', 'share_at_max', 'cpu_at_max',
                                         'cyc_at_max', 'nf_cyc_at_max', 'burst_at_max', 'next_mpps', 'next_limit',
                                         'next_fwd', 'ppm_at_max')})


def overview_chart(ws, r1, r2, tests):
    from openpyxl.chart import BarChart
    ch = BarChart()
    ch.type = 'col'
    ch.grouping = 'clustered'
    ch.title = 'LB: max throughput per test (both runs lossless)'
    ch.y_axis.title = 'Mpps'
    ch.width, ch.height = 26, 12
    ch.legend.position = 'b'
    for ax in (ch.x_axis, ch.y_axis):
        ax.delete = False
    ch.y_axis.scaling.min = 0
    ch.y_axis.majorGridlines = B.ChartLines(spPr=B.GraphicalProperties(ln=B.LineProperties(solidFill=B.GRID, w=9525)))
    for j, case in enumerate(CASES, 2):
        s = B.Series(B.Reference(ws, min_col=j, min_row=r1, max_row=r2), title=SHORT[case])
        s.graphicalProperties = B.GraphicalProperties(solidFill=COLOR[case])
        ch.series.append(s)
    ch.set_categories(B.Reference(ws, min_col=1, min_row=r1, max_row=r2))
    ws.add_chart(ch, f'A{r2 + 3}')


def bar_chart(ws, cm, r1, r2, name, cases):
    from openpyxl.chart import BarChart
    from openpyxl.chart.label import DataLabelList
    from openpyxl.chart.series import DataPoint
    ch = BarChart()
    ch.type = 'col'
    ch.title = f'Max throughput, {name} through LB (highest rate where both runs lose nothing)'
    ch.y_axis.title = 'Mpps'
    ch.width, ch.height = 24, 12
    ch.legend = None
    ch.gapWidth = 60
    for ax in (ch.x_axis, ch.y_axis):
        ax.delete = False
    ch.y_axis.scaling.min = 0
    ch.y_axis.majorGridlines = B.ChartLines(spPr=B.GraphicalProperties(ln=B.LineProperties(solidFill=B.GRID, w=9525)))
    s = B.Series(B.Reference(ws, min_col=cm['max_mpps'], min_row=r1, max_row=r2), title='Max lossless, Mpps')
    for i, case in enumerate(cases):
        pt = DataPoint(idx=i)
        pt.graphicalProperties = B.GraphicalProperties(solidFill=COLOR[case])
        s.dPt.append(pt)
    s.dLbls = DataLabelList(showVal=True, showSerName=False, showCatName=False, showLegendKey=False)
    ch.series.append(s)
    ch.set_categories(B.Reference(ws, min_col=cm['bar_label'], min_row=r1, max_row=r2))
    ws.add_chart(ch, f'{B.L(len(MAX_COLS) + 2)}2')


def plot(per, tests):
    ncol = 5 if 'trace' in tests else 4
    fig, axes = plt.subplots(len(tests), ncol, figsize=(5.4 * ncol, 4.8 * len(tests)), squeeze=False)
    for row, test in zip(axes, tests):
        summ = per[test]
        views = VIEWS + ((ORDER_VIEW,) if test == 'trace' else ())
        for ax in row[len(views):]:
            ax.axis('off')
        for ax, (key, yl) in zip(row, views):
            for c in CASES:
                pts = [s for s in summ if s['case'] == c and s[key] is not None]
                if pts:
                    ax.plot([s['offered_mpps'] for s in pts], [s[key] for s in pts], marker=MPL_MARK[c], ms=6, lw=1.6,
                            ls='--' if DASH[c] else '-', color='#' + COLOR[c], label=SHORT[c])
            if key == 'forwarded_mpps':
                lo = min((s['offered_mpps'] for s in summ), default=0)
                hi = max((s['offered_mpps'] for s in summ), default=1)
                ax.plot([lo, hi], [lo, hi], color='#898781', lw=1, ls=':', marker='|', ms=8, label='forwarded = offered')
                ax.legend(frameon=False, fontsize=8.5)
            ax.set_title(f'{TESTS[test]}: {yl}', loc='left', fontweight='bold', fontsize=10)
            ax.set_xlabel('Offered (Mpps)')
            ax.set_ylim(bottom=0)
            ax.grid(True, color='#E1E0D9')
            ax.set_axisbelow(True)
            for sp in ('top', 'right'):
                ax.spines[sp].set_visible(False)
    fig.suptitle('LB (Maglev) with 1, 2, 3, 5 flows and real traffic: RSS2, MUSQ2x2/2x4, SWSQ2x2/2x4 stride '
                 '(2026-11-14)', x=0.02, ha='left', fontsize=13)
    fig.tight_layout(rect=(0, 0, 1, 0.98))
    fig.savefig(PNG_DETAIL, dpi=80)


def plot_max(mxs, tests):
    ncol = min(3, len(tests))
    nrow = (len(tests) + ncol - 1) // ncol
    fig, axes = plt.subplots(nrow, ncol, figsize=(8.2 * ncol, 6.2 * nrow), squeeze=False)
    spare = list(axes.flat[len(tests):])
    for ax in spare[1:]:
        ax.axis('off')
    top = max((m['max_mpps'] or 0) for t in tests for m in mxs[t]) or 1
    if spare:  # overview: each case's maximum across the tests, one line per case with its own marker
        ax = spare[0]
        for case in CASES:
            pts = [(i, m) for i, t in enumerate(tests) for m in mxs[t] if m['case'] == case and m['max_mpps']]
            ax.plot([i for i, _ in pts], [m['max_mpps'] for _, m in pts], marker=MPL_MARK[case], ms=8, lw=1.8,
                    ls='--' if DASH[case] else '-', color='#' + COLOR[case], label=SHORT[case])
            for i, m in pts:
                if m['gen']:
                    ax.annotate('≥', (i, m['max_mpps']), textcoords='offset points', xytext=(9, -4), fontsize=10,
                                color='#' + COLOR[case])
        ax.set_xticks(range(len(tests)))
        ax.set_xticklabels([TESTS[t].replace(' (MAWI, 2 SAs)', '\n(MAWI)') for t in tests], fontsize=9)
        ax.set_title('All tests: max per case', loc='left', fontweight='bold')
        ax.set_ylabel('Max throughput, Mpps (both runs lossless)')
        ax.set_ylim(0, top * 1.42)
        ax.legend(frameon=False, fontsize=9, loc='upper left', ncol=2)
        ax.grid(True, color='#E1E0D9', zorder=0)
        ax.set_axisbelow(True)
        for sp in ('top', 'right'):
            ax.spines[sp].set_visible(False)
    for ax, test in zip(axes.flat, tests):
        mx = mxs[test]
        vals = [m['max_mpps'] or 0 for m in mx]
        base = vals[0] if mx and mx[0]['case'] == 'rss2' and vals[0] else None
        ax.bar(range(len(mx)), vals, width=0.62, color=['#' + COLOR[m['case']] for m in mx], edgecolor='white',
               linewidth=2, zorder=2)
        for i, (m, v) in enumerate(zip(mx, vals)):
            ax.text(i, v + 0.025 * top, f"{'≥ ' if m['gen'] else ''}{v:g}", ha='center', fontsize=12,
                    fontweight='bold', color='#1B2333')
            if m['busiest_core_at_max'] is not None:
                rel = f'\n{v / base:.2f} x RSS2' if base and m['case'] != 'rss2' else ''
                gen = '\ngen.-bound' if m['gen'] else ''
                ax.text(i, v + 0.085 * top, f"busiest core\n{m['busiest_core_at_max']:.1f} Mpps, {m['cpu_at_max']:.0f} %"
                        f"{rel}{gen}", ha='center', fontsize=7.8, color='#4A5568')
        ax.set_xticks(range(len(mx)))
        ax.set_xticklabels([TICK[m['case']] for m in mx], fontsize=9)
        ax.set_title(TESTS[test], loc='left', fontweight='bold')
        ax.set_ylabel('Max throughput, Mpps (both runs lossless)')
        ax.set_ylim(0, top * 1.42)
        ax.grid(True, axis='y', color='#E1E0D9', zorder=0)
        ax.set_axisbelow(True)
        for sp in ('top', 'right'):
            ax.spines[sp].set_visible(False)
    fig.suptitle('LB (Maglev): max throughput (2026-11-14)', x=0.04, y=0.995, ha='left', fontweight='bold',
                 fontsize=14)
    fig.text(0.04, 0.965, '128 B at the application; synthetic flows one 5-tuple each, real traffic = MAWI over 2 SAs; '
             '2 runs per rate, 4 Mpps steps refined to 2.', fontsize=9.5, color='#4A5568', va='top')
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    fig.savefig(PNG, dpi=100)


if __name__ == '__main__':
    build(load())
