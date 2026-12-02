#!/usr/bin/env python3
"""Workbook and plots of the 16-core comparison (2026-11-26): docs/results/el16-2026-11-26.xlsx and, in the campaign
directory, plot.png (the maximum per mix and work), plot-detail.png (order: reorders per million matched responses,
at or below each case's maximum and under overload), plot-load.png (forwarded and reorders against offered load),
plot-cores.png (the elastic cases' cores at the end against offered load) and plot-late.png (late drops on the
trace). Plain values, native charts on those cells; a unique marker per line. Reads runs.csv (e16.py).

Per (block, case):
  max lossless   the highest target rate at which every run passed the steady rule (TX, RX, NIC discards, GEN);
                 the rule agreed for the night, which ocmp.py applied
  max in order   the highest target rate at which every run passed and no connection was reordered
  max whole-run  the highest target rate at which every run also lost nothing over the whole run (start-up included)
  max strict     the highest target rate at which every ladder run at it and at every lower rate passed (a failure
                 below the maximum, also one a rerun repeated, ends it there)
  late-dropped   packets the rings' SN-indexed placement dropped as arriving after their slot (DUT row "SN late
                 dropped"), in % of the packets the NIC received; the steady rule counts them here (LATE)
  cores          the elastic cases' cores per group at the end of a run (the policy grows a loaded group 1 > 2 > 4)
  start-up lost  lost + refused + dropped late over the whole run, i.e. mostly before the policy's cores arrived
  gen-bound      the case stopped because the generator fell short while the DUT lost nothing: the maximum is ">="
  order <= max   the runs at rates up to the maximum that passed the steady rule (the elastic cases lose at the start
                 of every fast run by design, so the whole-run-clean runs would leave few)
  order over     the runs above the maximum (the failing ladder rates, the refine below it if it failed, and the
                 overload points 1.25 and 1.5 x the first failing rate)
"""
import csv
import os
import sys
from collections import defaultdict

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.chart import BarChart, Reference, ScatterChart, Series  # noqa: E402
from openpyxl.chart.marker import Marker  # noqa: E402
from openpyxl.styles import Font, PatternFill  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RESULTS = os.path.dirname(ROOT)
sys.path.insert(0, HERE)
_argv, sys.argv = sys.argv, [sys.argv[0]]
import e16 as O  # noqa: E402
sys.argv = _argv

XLSX = os.path.join(RESULTS, 'el16-2026-11-26.xlsx')
HEAD = PatternFill('solid', fgColor='E8E8E4')
LABEL = {'musq4x4': 'mu_sq 4x4 elastic', 'swsq4x4': 'sw-sq 4x4 elastic', 'rss16': 'RSS 16',
         'rssi16': 'RSS 16 inner (decap)'}
COLOR = {'musq4x4': '#2563eb', 'swsq4x4': '#ea7a1a', 'rss16': '#0e9aa7', 'rssi16': '#55c7cf'}
MPL_MK = {'musq4x4': 'o', 'swsq4x4': 's', 'rss16': 'D', 'rssi16': 'P'}
XL_MK = {'musq4x4': 'circle', 'swsq4x4': 'square', 'rss16': 'diamond', 'rssi16': 'triangle'}
SHORT = {'nat': 'NAT', 'lb': 'LB'}
WORK_MK = {'w0': 'circle', 'nat': 'square', 'lb': 'triangle', 'wb': 'diamond', 'we': 'x', 'w1': 'star'}
LADDER = ('main', 'down', 'refine', 'rerun')


def num(x, f=float):
    try:
        return f(x)
    except (TypeError, ValueError):
        return None


def load():
    rows = [r for r in csv.DictReader(open(O.RUNS)) if r['phase'] in LADDER + ('over',)]
    for r in rows:
        r['rate'] = float(r['target_mpps'])
        r['ok'] = r['pass'] == 'True'
        r['clean'] = r['ok'] and not r['whole_run_limit']
        for k in ('flow_reorders', 'flow_reorders3', 'flow_max_back', 'resp_matched', 'req_sent', 'flow_gaps'):
            r[k] = num(r[k], int) or 0
        for k in ('offered_mpps', 'forwarded_mpps', 'matched_pct', 'cyc_per_pkt', 'work_cyc_per_pkt', 'rtt_p50',
                  'rtt_p99', 'cpu_max'):
            r[k] = num(r[k])
        late, nrx = num(r['sn_late_dropped'], int), num(r['nic_rx'], int)
        r['late_pct'] = 100 * late / nrx if late is not None and nrx else None
        r['cores_used'] = num(r.get('cores_used'), int)
        r['lost_whole'] = sum(num(r.get(k), int) or 0 for k in ('rx_lost_whole_run', 'refused_whole_run',
                                                                  'sn_late_dropped'))
    by = defaultdict(list)
    for r in rows:
        by[(r['block'], r['case'])].append(r)
    return by


def summarize(rs):
    at = defaultdict(list)
    for r in rs:
        if r['phase'] in LADDER:
            at[r['rate']].append(r)
    both = [x for x, rr in at.items() if all(r['ok'] for r in rr)]
    best = max(both) if both else None
    wclean = [x for x, rr in at.items() if all(r['ok'] and not r['whole_run_limit'] for r in rr)]
    strict = None
    for x in sorted(at):
        if not all(r['ok'] for r in at[x]):
            break
        strict = x
    above = [x for x in at if best is None or x > best]
    gen = bool(above) and all(any('GEN' in r['limit'] for r in at[x]) and
                              not any({'TX', 'RX'} & set(r['limit'].split('+')) for r in at[x]) for x in above[:1])
    low = [r for r in rs if r['phase'] in LADDER and best is not None and r['rate'] <= best and r['ok']]
    inorder = [x for x, rr in at.items() if all(r['ok'] and not r['flow_reorders'] for r in rr)]
    over = [r for r in rs if r['phase'] == 'over' or (r['phase'] in LADDER and (best is None or r['rate'] > best))]

    def order(xs):
        m = sum(r['resp_matched'] for r in xs)
        n = sum(r['flow_reorders'] for r in xs)
        return dict(runs=len(xs), with_reorders=sum(1 for r in xs if r['flow_reorders']), reorders=n, matched=m,
                    ppm=1e6 * n / m if m else None, max_back=max((r['flow_max_back'] for r in xs), default=None),
                    reorders3=sum(r['flow_reorders3'] for r in xs))

    top = [r for r in at.get(best, [])] if best is not None else []
    mean = lambda k: (sum(r[k] for r in top if r[k] is not None) / len(top)) if top else None  # noqa: E731
    lows = [r['late_pct'] for r in rs if r['phase'] in LADDER and best is not None and r['rate'] <= best and
            r['late_pct'] is not None]
    return dict(best=best, inorder=max(inorder) if inorder else None, strict=strict, wclean=max(wclean) if wclean else None, gen=gen, low=order(low), over=order(over), fwd=mean('forwarded_mpps'),
                matched=mean('matched_pct'), cpu=mean('cpu_max'), p50=mean('rtt_p50'), p99=mean('rtt_p99'),
                work=mean('work_cyc_per_pkt'), late=mean('late_pct') if lows else None,
                cores_end='; '.join(sorted({r.get('cores_end') or '' for r in top} - {''})),
                cores_used=mean('cores_used') if top and all(r['cores_used'] is not None for r in top) else None,
                lost_whole=mean('lost_whole'), rx_cores=max((sum(1 for x in r['final_rx_per_core'].split('/')
                                                                  if int(x) > 0) for r in top), default=None),
                late_low=(min(lows), max(lows)) if lows else None, at=at)


def head(ws, row, cols):
    for j, h in enumerate(cols, 1):
        c = ws.cell(row=row, column=j, value=h)
        c.font = Font(bold=True)
        c.fill = HEAD


def main():
    by = load()
    S = {k: summarize(v) for k, v in by.items()}
    blocks = [b for b in O.BLOCKS if any(k[0] == b for k in S)]
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    ws['A1'] = '16 cores: mu_sq 4x4 and sw-sq 4x4 elastic against RSS 16 (2026-11-26): ' + O.__doc__.split('\n')[2]
    ws['A1'].font = Font(bold=True)
    r0 = 3
    ws.cell(row=r0, column=1, value='1. Order: per-connection reorders (requester), runs at or below the maximum '
                                    'with nothing lost, and runs above it').font = Font(bold=True)
    cols = ['block', 'mix', 'work', 'case', 'max lossless Mpps', 'generator-bound', 'max in order Mpps', 'max strict Mpps',
            'max whole-run clean Mpps',
            'late-dropped % at max', 'late-dropped % min <= max', 'late-dropped % max <= max', 'runs <= max',
            'runs with reorders', 'reorders <= max', 'reorders per million <= max', 'max back <= max', 'runs over',
            'runs over with reorders', 'reorders per million over', 'max back over', 'matched % at max',
            'forwarded at max', 'busiest CPU % at max', 'RTT p50 us at max', 'RTT p99 us at max',
            'work cyc/pkt at max', 'cores at the end at max (per group)', 'cores used at max',
            'cores that received at max', 'start-up lost at max (whole run)']
    head(ws, r0 + 1, cols)
    i = r0 + 2
    for b in blocks:
        mix, work = b.split('-')
        for n in O.cases_of(mix, work):
            s = S.get((b, n))
            if not s:
                continue
            ll = s['late_low'] or (None, None)
            vals = [b, O.MIXES[mix]['label'], O.WORKS[work]['label'], LABEL[n], s['best'], 'yes' if s['gen'] else '',
                    s['inorder'], s['strict'], s['wclean'], s['late'], ll[0], ll[1], s['low']['runs'], s['low']['with_reorders'], s['low']['reorders'], s['low']['ppm'],
                    s['low']['max_back'], s['over']['runs'], s['over']['with_reorders'], s['over']['ppm'],
                    s['over']['max_back'], s['matched'], s['fwd'], s['cpu'], s['p50'], s['p99'], s['work'],
                    s['cores_end'], s['cores_used'], s['rx_cores'], s['lost_whole']]
            for j, v in enumerate(vals, 1):
                ws.cell(row=i, column=j, value=round(v, 4) if isinstance(v, float) else v)
            i += 1
    # 2. the maximum per case and block (rows: case, columns: block)
    r1 = i + 2
    ws.cell(row=r1, column=1, value='2. Maximum lossless Mpps (">=" where the generator was the limit)').font = \
        Font(bold=True)
    head(ws, r1 + 1, ['case'] + blocks)
    for k, n in enumerate(O.CASE_ORDER):
        ws.cell(row=r1 + 2 + k, column=1, value=LABEL[n])
        for j, b in enumerate(blocks, 2):
            s = S.get((b, n))
            if s and s['best'] is not None:
                ws.cell(row=r1 + 2 + k, column=j, value=s['best'])
    # 3. the strict maximum per case and block
    r2 = r1 + 3 + len(O.CASE_ORDER)
    ws.cell(row=r2, column=1, value='3. Maximum strict Mpps (nothing failed at or below it)').font = Font(bold=True)
    head(ws, r2 + 1, ['case'] + blocks)
    for k, n in enumerate(O.CASE_ORDER):
        ws.cell(row=r2 + 2 + k, column=1, value=LABEL[n])
        for j, b in enumerate(blocks, 2):
            s = S.get((b, n))
            if s and s['strict'] is not None:
                ws.cell(row=r2 + 2 + k, column=j, value=s['strict'])
    ws.column_dimensions['A'].width = 14
    for j in range(2, 4):
        ws.column_dimensions[get_column_letter(j)].width = 34
    ws.column_dimensions['D'].width = 20

    # Max sheet: one table per mix (rows: work, columns: case) and a bar chart on it
    wm = wb.create_sheet('Max')
    row = 1
    for mix in O.MIXES:
        names = [n for n in O.CASE_ORDER if any(S.get((f'{mix}-{w}', n)) for w in O.WORKS)]
        works = [w for w in O.WORKS if f'{mix}-{w}' in blocks]
        if not names or not works:
            continue
        wm.cell(row=row, column=1, value=O.MIXES[mix]['label']).font = Font(bold=True)
        head(wm, row + 1, ['work'] + [LABEL[n] for n in names])
        for k, w in enumerate(works):
            wm.cell(row=row + 2 + k, column=1, value=O.WORKS[w]['label'])
            for j, n in enumerate(names, 2):
                s = S.get((f'{mix}-{w}', n))
                if s and s['best'] is not None:
                    wm.cell(row=row + 2 + k, column=j, value=s['best'])
        ch = BarChart()
        ch.title = f"Max lossless Mpps: {O.MIXES[mix]['label']}"
        ch.y_axis.title = 'Mpps'
        data = Reference(wm, min_col=2, max_col=1 + len(names), min_row=row + 1, max_row=row + 1 + len(works))
        ch.add_data(data, titles_from_data=True)
        ch.set_categories(Reference(wm, min_col=1, min_row=row + 2, max_row=row + 1 + len(works)))
        ch.width, ch.height = 22, 9
        wm.add_chart(ch, f'{get_column_letter(len(names) + 3)}{row}')
        row += max(len(works) + 4, 20)

    # Load sheet: per block, forwarded and reorders per million against the offered rate, one series per case
    wl = wb.create_sheet('Load')
    row = 1
    for b in blocks:
        mix, work = b.split('-')
        names = [n for n in O.cases_of(mix, work) if (b, n) in S]
        wl.cell(row=row, column=1, value=f"{b}: {O.MIXES[mix]['label']}, {O.WORKS[work]['label']}").font = \
            Font(bold=True)
        head(wl, row + 1, ['case', 'target Mpps', 'offered Mpps', 'forwarded Mpps', 'reorders per million', 'runs',
                           'late-dropped %', 'cores used'])
        k = row + 2
        spans = {}
        for n in names:
            pts = []
            for x, rr in sorted(S[(b, n)]['at'].items()):
                m = sum(r['resp_matched'] for r in rr)
                lp = [r['late_pct'] for r in rr if r['late_pct'] is not None]
                cu = [r['cores_used'] for r in rr if r['cores_used'] is not None]
                pts.append((x, sum(r['offered_mpps'] for r in rr) / len(rr), sum(r['forwarded_mpps'] for r in rr) /
                            len(rr), 1e6 * sum(r['flow_reorders'] for r in rr) / m if m else None, len(rr),
                            sum(lp) / len(lp) if lp else None, sum(cu) / len(cu) if cu else None))
            over = [r for r in by[(b, n)] if r['phase'] == 'over']
            for x in sorted({r['rate'] for r in over}):
                rr = [r for r in over if r['rate'] == x]
                m = sum(r['resp_matched'] for r in rr)
                lp = [r['late_pct'] for r in rr if r['late_pct'] is not None]
                cu = [r['cores_used'] for r in rr if r['cores_used'] is not None]
                pts.append((x, sum(r['offered_mpps'] for r in rr) / len(rr), sum(r['forwarded_mpps'] for r in rr) /
                            len(rr), 1e6 * sum(r['flow_reorders'] for r in rr) / m if m else None, len(rr),
                            sum(lp) / len(lp) if lp else None, sum(cu) / len(cu) if cu else None))
            spans[n] = (k, k + len(pts) - 1)
            for p in pts:
                for j, v in enumerate((LABEL[n],) + p, 1):
                    wl.cell(row=k, column=j, value=round(v, 3) if isinstance(v, float) else v)
                k += 1
        for col, title, anchor in ((4, 'forwarded Mpps', 'J'), (5, 'reorders per million matched', 'U')):
            ch = ScatterChart()
            ch.title = f'{b}: {title}'
            ch.style = 13
            ch.x_axis.title = 'offered Mpps'
            ch.y_axis.title = title
            for n, (a, z) in spans.items():
                if z < a:
                    continue
                s = Series(Reference(wl, min_col=col, min_row=a, max_row=z), Reference(wl, min_col=3, min_row=a,
                                                                                       max_row=z), title=LABEL[n])
                s.marker = Marker(symbol=XL_MK[n], size=6)
                s.graphicalProperties.line.solidFill = COLOR[n][1:]
                s.marker.graphicalProperties.solidFill = COLOR[n][1:]
                ch.series.append(s)
            ch.width, ch.height = 17, 8
            wl.add_chart(ch, f'{anchor}{row}')
        row = max(k, row + 18) + 2

    # Runs sheet
    wr = wb.create_sheet('Runs')
    allrows = list(csv.DictReader(open(O.RUNS)))
    if allrows:
        head(wr, 1, list(allrows[0].keys()))
        for i2, r in enumerate(allrows, 2):
            for j, v in enumerate(r.values(), 1):
                x = num(v)
                wr.cell(row=i2, column=j, value=x if x is not None and v.strip() and not v.startswith('0x') and
                        '/' not in v else v)
    wb.save(XLSX)
    print('wrote', XLSX)
    plots(S, blocks, by)


def plots(S, blocks, by):
    # plot.png: order. One panel per block: reorders per million at <= max (filled) and over (open), per case
    n = len(blocks)
    cols = 3
    rows = (n + cols - 1) // cols
    fig, axes = plt.subplots(rows, cols, figsize=(5.2 * cols, 3.2 * rows), squeeze=False)
    floor = 0.01
    for ax, b in zip(axes.flat, blocks):
        mix, work = b.split('-')
        names = [x for x in O.cases_of(mix, work) if (b, x) in S]
        for k, x in enumerate(names):
            s = S[(b, x)]
            for off, part, fill in ((-0.15, 'low', True), (0.15, 'over', False)):
                v = s[part]['ppm']
                if v is None:
                    continue
                ax.scatter([k + off], [max(v, floor)], marker=MPL_MK[x], s=46, color=COLOR[x] if fill else 'white',
                           edgecolor=COLOR[x], linewidth=1.4, zorder=3)
                ax.annotate(f'{v:.3g}' if v else '0', (k + off, max(v, floor)), textcoords='offset points',
                            xytext=(0, 6), ha='center', fontsize=6.5)
        ax.set_yscale('log')
        ax.set_ylim(floor / 2, 1e6)
        ax.set_xticks(range(len(names)))
        ax.set_xticklabels([LABEL[x].replace(' (', '\n(') for x in names], fontsize=7)
        ax.set_title(f"{b}: {O.MIXES[mix]['label']}, {O.WORKS[work]['label']}", fontsize=8)
        ax.grid(axis='y', alpha=0.3)
        ax.set_ylabel('reorders per million', fontsize=7)
    for ax in list(axes.flat)[n:]:
        ax.axis('off')
    fig.suptitle('Per-connection order: filled = runs at or below the maximum with nothing lost; open = above it '
                 f'(0 drawn at {floor})', fontsize=9)
    fig.tight_layout(rect=(0, 0, 1, 0.97))
    fig.savefig(os.path.join(ROOT, 'plot-detail.png'), dpi=130)
    plt.close(fig)

    # plot-detail.png: maximum per mix, grouped bars per work
    mixes = [m for m in O.MIXES if any(b.startswith(m + '-') for b in blocks)]
    fig, axes = plt.subplots(1, len(mixes), figsize=(6.5 * len(mixes), 3.8), squeeze=False)
    for ax, mix in zip(axes.flat, mixes):
        works = [w for w in O.WORKS if f'{mix}-{w}' in blocks]
        names = [x for x in O.CASE_ORDER if any((f'{mix}-{w}', x) in S for w in works)]
        wdt = 0.8 / max(1, len(names))
        for k, x in enumerate(names):
            xs = [i + (k - (len(names) - 1) / 2) * wdt for i in range(len(works))]
            ys = [(S.get((f'{mix}-{w}', x)) or {}).get('best') or 0 for w in works]
            bars = ax.bar(xs, ys, wdt, color=COLOR[x], label=LABEL[x])
            for bar, xx, yy, w in zip(bars, xs, ys, works):
                s = S.get((f'{mix}-{w}', x))
                if s and s['best'] is not None:
                    late = s['late'] if s['late'] and s['late'] > 0.1 else None
                    if late:  # the steady rule passed, but the rings dropped this share as late (see README)
                        bar.set_hatch('////')
                        bar.set_edgecolor('white')
                    ax.text(xx, yy, f"{'>=' if s['gen'] else ''}{yy:g}" + (f' (late {late:.0f} %)' if late else ''),
                            ha='center', va='bottom', fontsize=6, rotation=90)
                elif s:  # measured, but no rate passed: the trace's late drops
                    ax.text(xx, 1, 'none', ha='center', va='bottom', fontsize=6, rotation=90, color=COLOR[x])
        ax.set_xticks(range(len(works)))
        ax.set_xticklabels([SHORT[w] for w in works], fontsize=7)
        ax.set_ylim(0, ax.get_ylim()[1] * 1.35)
        ax.set_ylabel('max lossless Mpps')
        ax.set_title(O.MIXES[mix]['label'], fontsize=9)
        ax.legend(fontsize=7, ncol=3, loc='upper center')
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot.png'), dpi=130)
    plt.close(fig)

    # plot-load.png: per block, forwarded against offered (top) and reorders per million against offered (below)
    fig, axes = plt.subplots(2 * rows, cols, figsize=(5.2 * cols, 2.8 * 2 * rows), squeeze=False)
    for idx, b in enumerate(blocks):
        a1, a2 = axes[2 * (idx // cols)][idx % cols], axes[2 * (idx // cols) + 1][idx % cols]
        mix, work = b.split('-')
        for x in O.cases_of(mix, work):
            rs = sorted(by.get((b, x), []), key=lambda r: r['offered_mpps'] or 0)
            if not rs:
                continue
            a1.plot([r['offered_mpps'] for r in rs], [r['forwarded_mpps'] for r in rs], MPL_MK[x], ms=3.5,
                    color=COLOR[x], label=LABEL[x])
            a2.plot([r['offered_mpps'] for r in rs],
                    [max(1e6 * r['flow_reorders'] / r['resp_matched'], floor) if r['resp_matched'] else None
                     for r in rs], MPL_MK[x], ms=3.5, color=COLOR[x])
        a1.set_title(f'{b}', fontsize=8)
        a1.set_ylabel('forwarded Mpps', fontsize=7)
        a2.set_yscale('log')
        a2.set_ylim(floor / 2, 1e6)
        a2.set_ylabel('reorders / M', fontsize=7)
        a2.set_xlabel('offered Mpps', fontsize=7)
        a1.legend(fontsize=6)
    for idx in range(n, rows * cols):
        axes[2 * (idx // cols)][idx % cols].axis('off')
        axes[2 * (idx // cols) + 1][idx % cols].axis('off')
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot-load.png'), dpi=110)
    plt.close(fig)

    # plot-late.png: the trace blocks, late-dropped % of received against offered, rings only (one line per design)
    rb = [b for b in blocks if b.startswith('R-')]
    if rb:
        fig, axes = plt.subplots(1, len(rb), figsize=(5.2 * len(rb), 3.4), squeeze=False)
        for ax, b in zip(axes.flat, rb):
            for x in ('musq4x4', 'swsq4x4'):
                rs = sorted([r for r in by.get((b, x), []) if r['late_pct'] is not None], key=lambda r: r['offered_mpps'])
                if not rs:
                    continue
                ax.plot([r['offered_mpps'] for r in rs], [r['late_pct'] for r in rs], '-' + MPL_MK[x], ms=4,
                        color=COLOR[x], label=LABEL[x])
            ax.set_title(f"{b}: {O.WORKS[b.split('-')[1]]['label']}", fontsize=8)
            ax.set_xlabel('offered Mpps', fontsize=7)
            ax.set_ylabel('dropped late, % of received', fontsize=7)
            ax.set_ylim(bottom=0)
            ax.grid(alpha=0.3)
            ax.legend(fontsize=7)
        fig.suptitle('MAWI trace over 4 SAs: packets the rings drop as late (SN-indexed placement), every run',
                     fontsize=8)
        fig.tight_layout(rect=(0, 0, 1, 0.93))
        fig.savefig(os.path.join(ROOT, 'plot-late.png'), dpi=130)
        plt.close(fig)

    # plot-cores.png: the elastic cases' cores at the end against the offered rate, one panel per block
    nb = len(blocks)
    fig, axes = plt.subplots((nb + 3) // 4, 4, figsize=(18, 3.2 * ((nb + 3) // 4)), squeeze=False)
    for ax, b in zip(axes.flat, blocks):
        for x in ('musq4x4', 'swsq4x4'):
            rs = sorted([r for r in by.get((b, x), []) if r['cores_used'] is not None], key=lambda r: r['offered_mpps'])
            if rs:
                ax.plot([r['offered_mpps'] for r in rs], [r['cores_used'] for r in rs], MPL_MK[x], ms=4, color=COLOR[x],
                        label=LABEL[x], alpha=0.8)
        ax.set_title(b, fontsize=8)
        ax.set_ylim(0, 17)
        ax.set_xlabel('offered Mpps', fontsize=7)
        ax.set_ylabel('cores at the end (of 16)', fontsize=7)
        ax.grid(alpha=0.3)
        ax.legend(fontsize=6)
    for ax in list(axes.flat)[nb:]:
        ax.axis('off')
    fig.suptitle('Elastic cases: the cores the policy gave the groups by the end of each run (4 groups x 1-4 cores; '
                 'RSS 16 always polls 16)', fontsize=9)
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    fig.savefig(os.path.join(ROOT, 'plot-cores.png'), dpi=120)
    plt.close(fig)
    print('wrote plot.png, plot-detail.png, plot-load.png, plot-late.png, plot-cores.png')


if __name__ == '__main__':
    main()
