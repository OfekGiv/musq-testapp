#!/usr/bin/env python3
"""Workbook of the real-traffic test (the MAWI trace over 2 SAs): docs/results/trace2sa-nat-2026-11-14.xlsx, plot.png and
plot-detail.png.

From runs.csv (flows.py). Measured numbers only, as plain values (no LibreOffice on the hosts); native Excel charts on
the tables' cells, every line with its own marker symbol (CLAUDE.md), the same in the PNGs. Pass/fail per rate uses
runs 1 and 2; a rerun of an isolated failure (run 3) is listed apart. Per test: a bar chart of the maxima (value on the
bar, busiest core in the category label) and line charts of forwarded, lost, busiest-core load and CPU against offered.
"""
import csv
import os
import sys
from collections import defaultdict

import matplotlib

matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, '..', 'trace-nat-2026-11-07', 'harness'))
import build_xlsx as B  # noqa: E402  (table, chart, add, cell helpers, colours, markers)

OUT = os.path.join(os.path.dirname(ROOT), 'trace2sa-nat-2026-11-14.xlsx')
PNG = os.path.join(ROOT, 'plot.png')                # the maxima of both tests
PNG_DETAIL = os.path.join(ROOT, 'plot-detail.png')  # forwarded, lost, busiest core load and CPU, per test
TESTS = {'trace2sa': 'Real traffic (MAWI trace, 2 SAs)'}
CASES = ['rss2', 'musq2x4', 'swsq2x4']
KIND = {'rss2': 'rss', 'musq2x4': 'musq', 'swsq2x4': 'swsq'}
LABEL = {'rss2': 'RSS2 (2 cores)', 'musq2x4': 'MUSQ2x4 (8 cores, 2 groups x 4 lanes)',
         'swsq2x4': 'SWSQ2x4 stride (8 cores, 2 groups x 4 lanes)'}
SHORT = {'rss2': 'RSS2', 'musq2x4': 'MUSQ2x4', 'swsq2x4': 'SWSQ2x4 stride'}
MARK = {c: B.MPL_MARK[KIND[c]] for c in CASES}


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
                        busiest_nf_cyc=mean('busiest_nf_cyc'), busiest_burst=mean('busiest_burst'),
                        clock_ghz=mean('clock_ghz'), cpu_per_core=rr[-1]['cpu_per_core'],
                        rx_per_core_mpps=rr[-1]['rx_per_core_mpps'], group_shares=rr[-1]['group_shares'] or '-',
                        lane_shares=rr[-1]['lane_shares'] or '-', req_lost=mean('req_lost'),
                        req_rx_missed=mean('req_rx_missed'), bad_syndrome=sum(float(x['bad_syndrome'] or 0) for x in rr),
                        nf_miss=sum(float(x['nf_miss'] or 0) for x in rr),
                        **order_of(rr)))
    return out


def maxima(summ):
    out = []
    for case in CASES:
        pts = [s for s in summ if s['case'] == case]
        ok = [s for s in pts if s['passed'] == s['runs']]
        best = max(ok, key=lambda s: s['target_mpps']) if ok else None
        above = [s for s in pts if best is None or s['target_mpps'] > best['target_mpps']]
        nxt = min(above, key=lambda s: s['target_mpps']) if above else None
        top = max(pts, key=lambda s: s['forwarded_mpps']) if pts else None
        m = dict(case=case, label=LABEL[case], max_mpps=best['target_mpps'] if best else None,
                 fwd_at_max=best['forwarded_mpps'] if best else None,
                 busiest_core_at_max=best['busiest_core_mpps'] if best else None,
                 share_at_max=best['busiest_core_share'] if best else None,
                 cpu_at_max=best['busiest_cpu'] if best else None,
                 cyc_at_max=best['busiest_cyc_per_pkt'] if best else None,
                 burst_at_max=best['busiest_burst'] if best else None,
                 ppm_at_max=best['flow_reorder_ppm'] if best else None,
                 next_mpps=nxt['target_mpps'] if nxt else None, next_limit=nxt['limits'] if nxt else '',
                 next_passed=f"{nxt['passed']}/{nxt['runs']}" if nxt else '',
                 next_fwd=nxt['forwarded_mpps'] if nxt else None,
                 top_fwd=top['forwarded_mpps'] if top else None, top_at=top['target_mpps'] if top else None)
        m['gen'] = bool(nxt and 'GEN' in str(nxt['limits']))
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
            ('Busiest core: NF cycles per packet', 'busiest_nf_cyc', '0'),
            ('Busiest core: mean RX burst', 'busiest_burst', '0.0'), ('Clock, GHz', 'clock_ghz', '0.00'),
            ('CPU busy % per core (last run)', 'cpu_per_core', None),
            ('RX per core, Mpps (last run)', 'rx_per_core_mpps', None), ('Group shares', 'group_shares', None),
            ('Lane shares per group', 'lane_shares', None),
            ('Requester lost (mean)', 'req_lost', '#,##0'), ('Requester RX missed (mean)', 'req_rx_missed', '#,##0'),
            ('Bad syndromes', 'bad_syndrome', '0'), ('NF misses', 'nf_miss', '0'),
            ('Flow reorders per million responses (runs without whole-run loss)', 'flow_reorder_ppm', '#,##0'),
            ('Runs the order is from', 'order_runs', '0'),
            ('Flow reorders 3 or more back (mean)', 'flow_reorders3', '#,##0'), ('Flow max back', 'flow_max_back', '#,##0')]
MAX_COLS = [('Case', 'label', None), ('Bar label', 'bar_label', None),
            ('Highest rate, both runs pass, Mpps', 'max_mpps', '0.0'),
            ('Forwarded there', 'fwd_at_max', '0.00'), ('Busiest core there, Mpps', 'busiest_core_at_max', '0.00'),
            ('Busiest core share', 'share_at_max', '0.000'), ('Busiest core CPU %', 'cpu_at_max', '0.0'),
            ('Busiest core cycles per packet', 'cyc_at_max', '0'), ('Busiest core RX burst', 'burst_at_max', '0.0'),
            ('Flow reorders per million there', 'ppm_at_max', '#,##0'),
            ('Next rate', 'next_mpps', '0.0'), ('Passed there', 'next_passed', None),
            ('What failed there', 'next_limit', None), ('Forwarded there (mean), Mpps', 'next_fwd', '0.00'),
            ('Most forwarded in any point, Mpps', 'top_fwd', '0.00'), ('at target', 'top_at', '0.0')]
VIEWS = (('forwarded_mpps', 'Forwarded (Mpps)'), ('steady_lost_pct', 'Lost in steady windows (% of offered)'),
         ('busiest_core_mpps', 'Busiest core, Mpps received'), ('busiest_cpu', 'Busiest core, CPU busy %'),
         ('flow_reorder_ppm', 'Flow reorders per million responses'))


def build(rows):
    per = {t: summarise([r for r in rows if r['test'] == t]) for t in TESTS}
    mxs = {t: maxima(per[t]) for t in TESTS}
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    ws.column_dimensions['A'].width = 140
    for i, t in enumerate([
        'Real traffic through the DUT as NAT: the MAWI trace of finding 36 split over 2 SAs (one per group), RSS2 '
        '(2 cores, esp_rss), MUSQ2x4 and SWSQ2x4 stride (8 cores, --group-hash src) '
        '(docs/results/trace2sa-nat-2026-11-14/README.md).',
        'Requester: 14 lcores, --trace-pace proportional, --tx-trace (50 M packets, 9.78 M flows, 655,653 destinations) '
        'with --esp-sa lcore --src-ips: each lcore sends from source A or B (one NIC SA each, 7 lcores per SA, split for '
        'equal shares) instead of the trace\'s source; destinations, ports, protocols are the trace\'s. 162 B on the wire, '
        '128 B after the DUT NIC decap. DUT: NAT on the trace\'s destinations, --work fixed:0, -O3, 1 packet per WQE. '
        'rss2 --doca-mode esp_rss on 20,22; musq2x4 / swsq2x4 on 14,16,20,22 | 24,26,28,30, --group-hash src, '
        '--txd 16384 --rxd 2048.',
        'Pass (throughput): nothing missed at RX and nothing refused at TX in the steady windows, offered >= 98 % of the '
        'target; both runs at a rate must pass. Schedule: by 4 Mpps (rss2 from 12, the 2x4 cases from 24) until both '
        'runs fail, then 2 runs 2 Mpps below the first failing rate. Order: each flow\'s own sequence, counted by the '
        'requester (recorded, not a gate).'], 1):
        B.cell(ws, i, 1, t, wrap=True)
    for test, name in TESTS.items():
        if not per[test]:
            continue
        ws = wb.create_sheet(f'{test} max')
        cm, r1, r2 = B.table(ws, 1, MAX_COLS, mxs[test], f'{name}: where each case stops (2 runs per rate)')
        bar_chart(ws, cm, r1, r2, name)
        ws = wb.create_sheet(f'{test} throughput')
        r, blocks = 1, []
        for case in CASES:
            pts = [s for s in per[test] if s['case'] == case]
            if pts:
                cmp_, a1, a2 = B.table(ws, r, SUM_COLS, pts, f'{name}: {LABEL[case]}')
                blocks.append((case, cmp_, a1, a2))
                r = a2 + 3
        for j, (key, yt) in enumerate(VIEWS):
            ch = B.chart(f'{name}, NAT: {yt.lower()} against offered', 'Offered (Mpps)', yt)
            for case, cmp_, a1, a2 in blocks:
                B.add(ch, ws, cmp_['offered_mpps'], cmp_[key], a1, a2, SHORT[case], KIND[case])
            ws.add_chart(ch, f'{B.L(len(SUM_COLS) + 2)}{2 + 26 * j}')
    allr = sorted(rows, key=lambda x: (x['test'], CASES.index(x['case']), x['target_mpps'], x['rep']))
    if rows:
        B.table(wb.create_sheet('Runs'), 1, [(k, k, None) for k in rows[0].keys()], allr, f'All {len(allr)} runs')
    wb.save(OUT)
    plot(per)
    plot_max(mxs)
    print(f'wrote {OUT}, {PNG} and {PNG_DETAIL}')
    for t in TESTS:
        for m in mxs[t]:
            print(t, {k: m[k] for k in ('case', 'max_mpps', 'busiest_core_at_max', 'share_at_max', 'cpu_at_max',
                                         'cyc_at_max', 'burst_at_max', 'next_mpps', 'next_limit', 'next_fwd')})


def bar_chart(ws, cm, r1, r2, name):
    from openpyxl.chart import BarChart
    from openpyxl.chart.label import DataLabelList
    from openpyxl.chart.series import DataPoint
    ch = BarChart()
    ch.type = 'col'
    ch.title = f'Max throughput, {name} through NAT (highest rate where both runs lose nothing)'
    ch.y_axis.title = 'Mpps'
    ch.width, ch.height = 20, 11
    ch.legend = None
    ch.gapWidth = 80
    for ax in (ch.x_axis, ch.y_axis):
        ax.delete = False
    ch.y_axis.scaling.min = 0
    ch.y_axis.majorGridlines = B.ChartLines(spPr=B.GraphicalProperties(ln=B.LineProperties(solidFill=B.GRID, w=9525)))
    s = B.Series(B.Reference(ws, min_col=cm['max_mpps'], min_row=r1, max_row=r2), title='Max lossless, Mpps')
    for i, case in enumerate(CASES):
        pt = DataPoint(idx=i)
        pt.graphicalProperties = B.GraphicalProperties(solidFill=B.COLOR[KIND[case]])
        s.dPt.append(pt)
    s.dLbls = DataLabelList(showVal=True, showSerName=False, showCatName=False, showLegendKey=False)
    ch.series.append(s)
    ch.set_categories(B.Reference(ws, min_col=cm['bar_label'], min_row=r1, max_row=r2))
    ws.add_chart(ch, f'{B.L(len(MAX_COLS) + 2)}2')


def plot(per):
    col = {c: '#' + B.COLOR[KIND[c]] for c in CASES}
    tests = [t for t in TESTS if per[t]]
    fig, axes = plt.subplots(len(tests), 5, figsize=(27, 5.2 * len(tests)), squeeze=False)
    for row, test in zip(axes, tests):
        summ = per[test]
        for ax, (key, yl) in zip(row, VIEWS):
            for c in CASES:
                pts = [s for s in summ if s['case'] == c]
                pts = [s for s in pts if s[key] is not None]
                if pts:
                    ax.plot([s['offered_mpps'] for s in pts], [s[key] for s in pts], marker=MARK[c], ms=6, lw=1.6,
                            color=col[c], label=SHORT[c])
            if key == 'forwarded_mpps':
                lo = min((s['offered_mpps'] for s in summ), default=0)
                hi = max((s['offered_mpps'] for s in summ), default=1)
                ax.plot([lo, hi], [lo, hi], color='#898781', lw=1, ls='--', marker='|', ms=8, label='forwarded = offered')
                ax.legend(frameon=False, fontsize=9)
            ax.set_title(yl if len(tests) == 1 else f'{TESTS[test]}: {yl}', loc='left', fontweight='bold', fontsize=10.5)
            ax.set_xlabel('Offered (Mpps)')
            ax.set_ylim(bottom=0)
            ax.grid(True, color='#E1E0D9')
            ax.set_axisbelow(True)
            for sp in ('top', 'right'):
                ax.spines[sp].set_visible(False)
    fig.suptitle('Real traffic (MAWI trace, 2 SAs) through NAT: RSS2, MUSQ2x4, SWSQ2x4 stride (2026-11-14)', x=0.04, ha='left',
                 fontsize=13)
    fig.tight_layout()
    fig.savefig(PNG_DETAIL, dpi=90)


def plot_max(mxs):
    tests = [t for t in TESTS if any(m['max_mpps'] for m in mxs[t])]
    fig, axes = plt.subplots(1, len(tests), figsize=(7.5 * len(tests), 6), squeeze=False)
    top = max((m['max_mpps'] or 0) for t in tests for m in mxs[t]) or 1
    for ax, test in zip(axes[0], tests):
        mx = mxs[test]
        vals = [m['max_mpps'] or 0 for m in mx]
        base = vals[0] or 1
        ax.bar(range(len(mx)), vals, width=0.6, color=['#' + B.COLOR[KIND[c]] for c in CASES], edgecolor='white',
               linewidth=2, zorder=2)
        for i, (m, v) in enumerate(zip(mx, vals)):
            ax.text(i, v + 0.03 * top, f"{'≥ ' if m['gen'] else ''}{v:g} Mpps", ha='center', fontsize=12.5,
                    fontweight='bold', color='#1B2333')
            rel = '' if i == 0 else f'\n{v / base:.2f} x RSS2'
            if m['busiest_core_at_max'] is not None:
                gen = '\ngenerator-bound' if m['gen'] else ''
                ax.text(i, v + 0.09 * top, f"busiest core {m['busiest_core_at_max']:.1f} Mpps, {m['cpu_at_max']:.0f} %{rel}{gen}",
                        ha='center', fontsize=8.5, color='#4A5568')
        ax.set_xticks(range(len(mx)))
        ax.set_xticklabels(['RSS2\n2 cores', 'MUSQ2x4\n8 cores', 'SWSQ2x4 stride\n8 cores'], fontsize=10)
        ax.set_title(TESTS[test], loc='left', fontweight='bold')
        ax.set_ylabel('Max throughput, Mpps (both runs lossless)')
        ax.set_ylim(0, top * 1.38)
        ax.grid(True, axis='y', color='#E1E0D9', zorder=0)
        ax.set_axisbelow(True)
        for sp in ('top', 'right'):
            ax.spines[sp].set_visible(False)
    fig.suptitle('Real traffic through NAT: max throughput (2026-11-14)', x=0.06, y=0.98, ha='left',
                 fontweight='bold', fontsize=13)
    fig.text(0.06, 0.925, 'MAWI trace split over 2 SAs, 128 B at the application, 2 runs per rate, 4 Mpps steps refined '
             'to 2.', fontsize=9.5, color='#4A5568', va='top')
    fig.subplots_adjust(top=0.82)
    fig.savefig(PNG, dpi=110)


if __name__ == '__main__':
    build(load())
