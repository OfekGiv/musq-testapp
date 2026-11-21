#!/usr/bin/env python3
"""Workbook and plots of the frame-size campaign (frames.py): docs/results/frame-size-2026-11-15.xlsx,
plot.png (max lossless Mpps against the frame size) and plot-detail.png (Gbit/s, busiest core CPU and cycles).

From points.csv and runs.csv (block main) plus the raw DUT CSVs for the busiest core. Measured numbers only, as plain
values (no LibreOffice on the hosts); native Excel scatter charts on the tables' cells, every line with its own marker
symbol (CLAUDE.md), the same in the PNGs. A generator-bound maximum (the first failing rate failed only because the
generator offered < 98 % of the target) is a lower bound: ">=" in the tables, a hollow marker in the PNGs.
"""
import csv
import os
import sys
from collections import defaultdict

import matplotlib

matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import FixedLocator, NullLocator  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart.marker import Marker  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RES = os.path.dirname(ROOT)
sys.path.insert(0, os.path.join(RES, 'trace-nat-2026-11-07', 'harness'))
import build_xlsx as B  # noqa: E402  (cell, table, chart helpers)
sys.path.insert(0, os.path.join(RES, 'lb-flows-2026-11-14', 'harness'))

OUT = os.path.join(RES, 'frame-size-2026-11-15.xlsx')
PNG = os.path.join(ROOT, 'plot.png')
PNG_DETAIL = os.path.join(ROOT, 'plot-detail.png')
CASES = ['rss2', 'musq2x2', 'swsq2x2']
COLOR = {'rss2': '1BAF7A', 'musq2x2': '2A78D6', 'swsq2x2': 'EB6834', 'gen_udp': '898781', 'gen_esp': '5F5E5A'}
XL_MARK = {'rss2': 'diamond', 'musq2x2': 'square', 'swsq2x2': 'circle', 'gen_udp': 'triangle', 'gen_esp': 'x'}
MPL_MARK = {'rss2': 'D', 'musq2x2': 's', 'swsq2x2': 'o', 'gen_udp': '^', 'gen_esp': 'X'}
SHORT = {'rss2': 'RSS2', 'musq2x2': 'MUSQ2x2', 'swsq2x2': 'SWSQ2x2 stride', 'gen_udp': 'Generator, UDP (at GEN)',
         'gen_esp': 'Generator, ESP (at GEN)'}
LABEL = {'rss2': 'RSS2 (2 cores, plain UDP)', 'musq2x2': 'MUSQ2x2 (4 cores, 2 groups x 2 lanes, ESP)',
         'swsq2x2': 'SWSQ2x2 stride (4 cores, 2 groups x 2 lanes, ESP)',
         'gen_udp': 'generator offered, UDP, where it fell short', 'gen_esp': 'generator offered, ESP, where it fell short'}


def rows_of(name):
    p = os.path.join(ROOT, name)
    if not os.path.exists(p):
        return []
    with open(p) as f:
        return [{k: B.num(v) for k, v in r.items()} for r in csv.DictReader(f)]


def busiest_core(tag):
    """Over the verdict's steady windows: the busiest core's (most RX) busy %, busy cycles per packet and clock."""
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
    cores = {i for w in win for s, i in win[w] if s == 'core'}
    get = lambda c, m: sum(win[w][('core', c)].get(m, 0) for w in plat)  # noqa: E731
    c = max(sorted(cores), key=lambda i: get(i, 'rx_packets'))  # sorted: equal lanes tie, keep it reproducible
    rx = get(c, 'rx_packets') or 1
    used, wasted = get(c, 'cycles_used'), get(c, 'cycles_wasted')
    return dict(busiest_cpu=100 * used / ((used + wasted) or 1), busiest_cyc_per_pkt=used / rx,
                busiest_burst=rx / (get(c, 'rx_bursts') or 1))


def mean(xs):
    xs = list(xs)
    return sum(xs) / len(xs) if xs else None


def points():
    runs = {r['tag']: r for r in rows_of('runs.csv') if r['block'] == 'main'}
    out = []
    for p in rows_of('points.csv'):
        tags = str(p['tags_at_max']).split()
        bc = [busiest_core(t) for t in tags]
        p.update({k: mean(b[k] for b in bc) for k in bc[0]})
        p['gen'] = p['generator_bound'] in (True, 'True', 'yes')  # B.num turns 'True' into 'yes'
        p['max_label'] = ('>= ' if p['gen'] else '') + f"{p['max_mpps']:g}"
        p['nic_tx_mpps'] = mean(runs[t]['steady_nic_tx_mpps'] for t in tags if t in runs)
        out.append(p)
    return sorted(out, key=lambda p: (CASES.index(p['case']), p['frame']))


def gen_ceiling(runs):
    """Per frame and traffic kind: the mean offered rate of the runs that failed only on GEN (the generator's ceiling
    where it was reached)."""
    out = defaultdict(list)
    for r in runs:
        if str(r['limit']) == 'GEN':
            out[(r['frame'], 'gen_esp' if r['case'] != 'rss2' else 'gen_udp')].append(r['offered_mpps'])
    return {k: mean(v) for k, v in out.items()}


SUMMARY = [
    'Max lossless throughput against the frame size: RSS2, MUSQ2x2, SWSQ2x2 stride (2026-11-15, '
    'docs/results/frame-size-2026-11-15, harness frames.py; finding 44).',
    'Frame size = at the application (incl. FCS): the same inner packet for every case. RSS2 gets it as plain UDP; '
    'MUSQ2x2 and SWSQ2x2 get it inside ESP (one SA per source, encrypted by the requester\'s NIC), 34 B more on the '
    'wire (98-1518 B), decrypted and stripped by the DUT\'s NIC (--esp-decap nic) before the app.',
    'Traffic: 2 flows, sources 1.1.1.1 (group 0, RSS2 core 0) and 1.1.1.7 (group 1, RSS2 core 1), sport 1025 -> '
    '2.2.2.2:12345, 8 requester lcores (4 per source), --txd 4096 and MPRQ on the requester, 1 s warm-up + 7 s.',
    'DUT (danger51): -O3, 1 packet per WQE, main lcore 18, no NF, --work header (0 us: the responses are marked so '
    'the requester matches them). rss2: 20,22, --doca-mode none, --txd 4096 --rxd 1024, bursts 64. musq2x2: '
    '20,22 | 24,26, esp_rr, 2 groups, --group-hash src, --txd 8192 --rxd 4096, mu_sq_comp_n=128, --db-wqes 128. '
    'swsq2x2: the same with --sw-sq 2 --sw-sq-stride.',
    'Pass: nothing refused at TX and nothing lost at RX in the steady 1 s windows (rx_missed plus the NIC\'s '
    'receive-buffer discards, rx_prio0_buf_discard_packets: RSS2 loses only there), offered >= 98 % of the target. '
    'Strict search per (case, frame): ladder by 4 x the resolution (0.5 Mpps at >= 20, 0.25 at >= 8), bisect to the '
    'resolution, the max confirmed by 3 passing runs; a failed run is rerun once and a passing rerun lets the rate '
    'pass (listed as isolated). ">=": the first failing rate failed only on GEN, so the maximum is the generator\'s, '
    'a lower bound for the DUT.',
    'Gbit/s = forwarded packets x the frame at the application (incl. FCS) x 8, without preamble and gap.',
]


def add(ch, ws, xcol, ycol, r1, r2, key):
    s = B.Series(B.Reference(ws, min_col=ycol, min_row=r1, max_row=r2),
                 B.Reference(ws, min_col=xcol, min_row=r1, max_row=r2), title=SHORT[key])
    s.smooth = False
    dash = 'dash' if key.startswith('gen') else None
    s.graphicalProperties = B.GraphicalProperties(ln=B.LineProperties(solidFill=COLOR[key], w=19050, prstDash=dash))
    s.marker = Marker(symbol=XL_MARK[key], size=8)
    s.marker.graphicalProperties = B.GraphicalProperties(solidFill=COLOR[key], ln=B.LineProperties(solidFill=COLOR[key]))
    ch.series.append(s)


def build(pts, runs, gen):
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    ws.column_dimensions['A'].width = 140
    for i, t in enumerate(SUMMARY, 1):
        B.cell(ws, i, 1, t, wrap=True)
    frames = sorted({p['frame'] for p in pts})
    r = len(SUMMARY) + 2
    B.cell(ws, r, 1, 'Max lossless, Mpps (">=" generator-bound)', bold=True)
    B.cell(ws, r + 1, 1, 'Frame at the application, B', bold=True, fill=B.HEAD)
    for j, case in enumerate(CASES, 2):
        B.cell(ws, r + 1, j, SHORT[case], bold=True, fill=B.HEAD)
        ws.column_dimensions[B.L(j)].width = 18
    for i, fr in enumerate(frames, r + 2):
        B.cell(ws, i, 1, fr)
        for j, case in enumerate(CASES, 2):
            p = next((p for p in pts if p['case'] == case and p['frame'] == fr), None)
            B.cell(ws, i, j, p['max_label'] if p else None)
    ws.column_dimensions['A'].width = 140

    cols = [('Frame at the app, B', 'frame', None), ('Wire frame in, B', 'wire_frame', None),
            ('Max lossless, Mpps', 'max_mpps', '0.00'), ('Generator-bound', 'gen', None),
            ('Max (label)', 'max_label', None), ('First failing rate', 'first_fail_mpps', '0.00'),
            ('Its limit', 'first_fail_limit', None), ('Forwarded at the max, Mpps', 'forwarded_mpps', '0.00'),
            ('Offered, Mpps', 'offered_mpps', '0.00'), ('NIC TX steady, Mpps', 'nic_tx_mpps', '0.00'),
            ('Gbit/s (app bytes)', 'gbps_app', '0.0'), ('Gbit/s in (wire + 20 B)', 'gbps_wire_in', '0.0'),
            ('CPU per core, %', 'cpu_per_core', None), ('Busiest core CPU, %', 'busiest_cpu', '0.0'),
            ('Busiest core busy cycles / pkt', 'busiest_cyc_per_pkt', '0.0'),
            ('Busiest core RX burst', 'busiest_burst', '0.0'), ('Busiest core share', 'busiest_core_share', '0.000'),
            ('Reorders per million', 'flow_reorder_ppm', '0.0'), ('Runs', 'runs', None),
            ('Isolated failures', 'isolated_failures', None)]
    ws = wb.create_sheet('Maxima')
    pos, r0 = {}, 1
    for case in CASES:
        cp = [p for p in pts if p['case'] == case]
        if not cp:
            continue
        idx, a, b = B.table(ws, r0, cols, cp, title=LABEL[case])
        pos[case] = (idx, a, b)
        r0 = b + 3
    gk = sorted({k[1] for k in gen})
    gpos = {}
    for k in gk:
        gr = [dict(frame=fr, offered=gen[(fr, k)]) for fr in frames if (fr, k) in gen]
        idx, a, b = B.table(ws, r0, [('Frame at the app, B', 'frame', None), ('Offered at GEN, Mpps', 'offered', '0.00')],
                            gr, title=LABEL[k])
        gpos[k] = (idx, a, b)
        r0 = b + 3
    ws.column_dimensions['A'].width = 16

    def chart_on(sheet, title, ytitle, key, anchor, with_gen=False):
        ch = B.chart(title, 'Frame size at the application, B (log 2)', ytitle)
        ch.x_axis.scaling.logBase = 2
        ch.x_axis.scaling.min, ch.x_axis.scaling.max = 32, 2048
        for case, (idx, a, b) in pos.items():
            add(ch, ws, idx['frame'], idx[key], a, b, case)
        if with_gen:
            for k, (idx, a, b) in gpos.items():
                add(ch, ws, idx['frame'], idx['offered'], a, b, k)
        sheet.add_chart(ch, anchor)

    cs = wb.create_sheet('Charts')
    chart_on(cs, 'Max lossless throughput against the frame size (forwarded at the max)', 'Mpps', 'forwarded_mpps',
             'A1', with_gen=True)
    chart_on(cs, 'At the max: Gbit/s (application bytes)', 'Gbit/s', 'gbps_app', 'A26')
    chart_on(cs, 'At the max: busiest core CPU', 'busy %', 'busiest_cpu', 'A51')
    chart_on(cs, 'At the max: busiest core busy cycles per packet', 'cycles / packet', 'busiest_cyc_per_pkt', 'A76')

    ws = wb.create_sheet('Runs')
    keys = [k for k in runs[0]] if runs else []
    B.table(ws, 1, [(k, k, None) for k in keys], runs)
    wb.save(OUT)


def plot(pts, gen):
    frames = sorted({p['frame'] for p in pts})

    def axis(ax, ylabel):
        ax.set_xscale('log', base=2)
        ax.xaxis.set_major_locator(FixedLocator(frames))
        ax.xaxis.set_minor_locator(NullLocator())
        ax.set_xticklabels([str(f) for f in frames])
        ax.set_xlabel('Frame size at the application, B (ESP cases: +34 B on the wire)')
        ax.set_ylabel(ylabel)
        ax.set_ylim(bottom=0)
        ax.grid(True, color='#E1E0D9', lw=0.6)
        for s in ('top', 'right'):
            ax.spines[s].set_visible(False)

    def lines(ax, key, labels=False):
        for case in CASES:
            cp = [p for p in pts if p['case'] == case]
            if not cp:
                continue
            c = '#' + COLOR[case]
            ax.plot([p['frame'] for p in cp], [p[key] for p in cp], color=c, lw=1.8, marker=MPL_MARK[case], ms=7,
                    mew=1.5, label=LABEL[case])
            for p in cp:
                if p['gen']:  # hollow: a lower bound
                    ax.plot(p['frame'], p[key], MPL_MARK[case], color=c, ms=7, mfc='white', mew=1.5, zorder=4)
                    if labels:
                        ax.annotate(f"\u2265 {p[key]:.1f}", (p['frame'], p[key]), textcoords='offset points',
                                    xytext=(10, 6), ha='left', fontsize=8, color=c)

    fig, ax = plt.subplots(figsize=(10, 6))
    lines(ax, 'forwarded_mpps', labels=True)
    for k in sorted({k[1] for k in gen}):
        fr = [f for f in frames if (f, k) in gen]
        ax.plot(fr, [gen[(f, k)] for f in fr], MPL_MARK[k], ls='--', color='#' + COLOR[k], ms=8, lw=1, mfc='none',
                mew=1.3, zorder=5, label=LABEL[k])
    axis(ax, 'Forwarded at the max lossless rate, Mpps')
    ax.set_title('Max lossless throughput against the frame size (hollow marker: generator-bound, a lower bound)',
                 fontsize=10)
    ax.legend(fontsize=8, frameon=False, loc='upper right')
    fig.tight_layout()
    fig.savefig(PNG, dpi=150)
    plt.close(fig)

    fig, axs = plt.subplots(1, 3, figsize=(17, 5.2))
    for ax, key, yl in zip(axs, ('gbps_app', 'busiest_cpu', 'busiest_cyc_per_pkt'),
                           ('Gbit/s at the max (application bytes)', 'Busiest core CPU at the max, %',
                            'Busiest core busy cycles per packet at the max')):
        lines(ax, key)
        axis(ax, yl)
    axs[0].legend(fontsize=8, frameon=False, loc='upper left')
    fig.tight_layout()
    fig.savefig(PNG_DETAIL, dpi=150)
    plt.close(fig)


def main():
    pts = points()
    runs = [r for r in rows_of('runs.csv') if r['block'] == 'main']
    gen = gen_ceiling(runs)
    build(pts, runs, gen)
    plot(pts, gen)
    print(f'{OUT}\n{PNG}\n{PNG_DETAIL}')
    for p in pts:
        print(f"{p['case']:8s} {p['frame']:5d} B  max {p['max_label']:>8s}  fwd {p['forwarded_mpps']:6.2f}  "
              f"{p['gbps_app']:6.1f} Gbit/s  busiest cpu {p['busiest_cpu']:5.1f} %  {p['busiest_cyc_per_pkt']:6.1f} cyc  "
              f"first fail {p['first_fail_mpps']:g} {p['first_fail_limit']}")


if __name__ == '__main__':
    main()
