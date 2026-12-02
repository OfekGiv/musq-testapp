#!/usr/bin/env python3
"""Workbook docs/results/swsq-wait-2026-12-02.xlsx, plot.png and plot-detail.png from analyze_wait.py's analysis.json.
Plain values, native charts on them, a unique marker per line."""
import csv
import json
import os
import subprocess
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.styles import Font  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(os.path.dirname(ROOT), 'lanes-scaling-2026-12-02', 'harness'))
from build_xlsx_lanes import chart, table  # noqa: E402  (the table and native-chart helpers of finding 74)

XLSX = os.path.join(os.path.dirname(ROOT), 'swsq-wait-2026-12-02.xlsx')
NS = (2, 4, 8)
# case, label, colour, hatch, matplotlib marker, Excel marker: today's lock orange, the waiting lock red
CASES = [('swsq1x2', 'try-lock 1x2', 'fdba74', 'xx', '^', 'triangle'),
         ('swsqw1x2', 'waiting lock 1x2', 'fca5a5', '..', 'o', 'circle'),
         ('swsq1x4', 'try-lock 1x4', 'ea7a1e', 'xx', 'x', 'x'),
         ('swsqw1x4', 'waiting lock 1x4', 'dc2626', '..', 'D', 'diamond'),
         ('swsq1x8', 'try-lock 1x8', '9a3412', 'xx', 'P', 'plus'),
         ('swsqw1x8', 'waiting lock 1x8', '7f1d1d', '..', '*', 'star')]
LOCKS = [('try', "today's try-lock", 'ea7a1e', '^', 'triangle'), ('wait', 'waiting lock', 'b91c1c', 'o', 'circle'),
         ('musq', 'mu_sq (findings 74, 75)', '2563eb', 's', 'square')]
WORKS = [('w0', 'no work'), ('nat', 'NAT'), ('w1', '1 us of work')]
MODES = [('accumulate', 'accumulate (32-packet send passes)'), ('immediate', 'immediate (a send pass per RX burst)')]
HISTS = [('db_wait', 'cycles waited for the lock (only the walks that waited)'),
         ('db_hold', 'cycles the lock is held by a doorbell walk'),
         ('comp_hold', 'cycles the lock is held by a completion pass'),
         ('lag', "cycles from a slot's publish to its doorbell")]


def main():
    subprocess.run([sys.executable, os.path.join(HERE, 'analyze_wait.py')], check=True, stdout=subprocess.DEVNULL)
    A = json.load(open(os.path.join(ROOT, 'analysis.json')))
    P, PM, L, PL, H = A['points'], A['pairs_max'], A['ladder'], A['pairs_ladder'], A['hist']
    by = {(p['case'], p['work']): p for p in P}
    ref = {(r['case'], r['work']): r for r in A['reference']}
    lby = {(r['mode'], r['case'], r['rate']): r for r in L}
    plby = {(s['mode'], s['lanes'], s['rate']): s for s in PL}
    hby = {(h['case'], h['mode'], h['rate'], h['hist']): h for h in H}
    works = [(w, lab) for w, lab in WORKS if any(p['work'] == w for p in P)]
    modes = [(m, lab) for m, lab in MODES if any(r['mode'] == m for r in L)]
    cstyle = [(c[2], c[5]) for c in CASES]
    lstyle = [(k[2], k[4]) for k in LOCKS]
    get = lambda c, w, k: (by.get((c, w)) or {}).get(k)  # noqa: E731
    mu = lambda n, w, k='max_mpps': (ref.get((f'musq1x{n}', w)) or {}).get(k)  # noqa: E731
    o = A['order']

    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    lines = ['sw-sq stride with a doorbell lock that every queue waits on, against today\'s try-lock: one ring of 2, 4 '
             'and 8 lanes, 2026-12-02 (docs/results/swsq-wait-2026-12-02, finding 76)',
             "Today's lock (MUSQ_BUILD=o3sn, MLX5_SW_SQ_LOCK 0): a queue that finds the lock taken leaves its slots to "
             'the holder, which re-checks after its unlock. Waiting lock (o3snlk2, MLX5_SW_SQ_LOCK 2): a queue takes a '
             'ticket, waits its turn, rings every written slot up to the first unwritten one, unlocks and only then '
             'goes on.',
             'The same app, command line and traffic for both (responder_loop, the PMD reads the SN and places by it; '
             'one flow, 128 B, burst 32); only the PMD library differs. mu_sq is quoted from findings 74 and 75, not '
             'run again.',
             f"Strict maxima (3 of 3). A run with any response out of order fails: {o['out_of_order']} of the "
             f"{o['judged_runs']} judged runs were."]
    for i, ln in enumerate(lines, 1):
        ws.cell(row=i, column=1, value=ln)
    ws['A1'].font = Font(bold=True, size=12)
    main_w = [x for x in works if x[0] != 'w1']
    heads = ['work, lanes'] + [k[1] for k in LOCKS]
    rows = [(f'{lab}, 1x{n}', get(f'swsq1x{n}', w, 'max_mpps'), get(f'swsqw1x{n}', w, 'max_mpps'), mu(n, w))
            for w, lab in main_w for n in NS]
    r0, r1, nxt = table(ws, 6, 'Strict maximum, Mpps (no work and NAT)', heads, rows, first=22)
    if rows:
        chart(ws, 'bar', 'Strict maximum, one flow, in order', 'Mpps', '', r0, r1, 2, 4, lstyle, 'K6', w=20)
    rows = [(f'{lab}, 1x{n}', get(f'swsq1x{n}', w, 'max_mpps'), get(f'swsqw1x{n}', w, 'max_mpps'), mu(n, w))
            for w, lab in works if w == 'w1' for n in NS]
    if rows:
        r0, r1, nxt = table(ws, nxt, 'Strict maximum with 1 us of work a packet, Mpps', heads, rows, first=22)
        chart(ws, 'bar', 'Strict maximum with 1 us of work a packet', 'Mpps', '', r0, r1, 2, 4, lstyle, 'K25', w=20)
    cols = [('work, lanes', lambda s: f"{s['work_label']}, 1x{s['lanes']}"), ("today's lock Mpps", 'try_max'),
            ('waiting lock Mpps', 'wait_max'), ('waiting / today', 'ratio'), ('mu_sq Mpps (quoted)', 'musq_max'),
            ("today's lock stops on", 'try_limited'), ('waiting lock stops on', 'wait_limited'),
            ("CPU busy a core %: today's", 'try_busy'), ('waiting', 'wait_busy'),
            ("busy cycles a packet: today's", 'try_cyc'), ('waiting', 'wait_cyc'), ('waiting - today', 'd_cyc_pkt'),
            ('packets a send pass', 'pkts_per_pass'), ('the same a send pass', 'd_cyc_pass'),
            ("today's: attempts that found the lock taken, a send pass", 'try_db_busy'),
            ('waiting: share of the send passes that waited', 'wait_db_waited'),
            ("completion tries that found the lock taken: today's (pass not made)", 'try_comp_busy'),
            ('waiting (made under the doorbell turn)', 'wait_comp_busy'),
            ("completion passes made, a send pass: today's", 'try_comp_pass'), ('waiting', 'wait_comp_pass'),
            ("claims refused: today's", 'try_refused'), ('waiting', 'wait_refused'),
            ("RTT p50 us: today's", 'try_p50'), ('waiting', 'wait_p50'), ("RTT p99 us: today's", 'try_p99'),
            ('waiting', 'wait_p99'), ("RTT p99.9 us: today's", 'try_p999'), ('waiting', 'wait_p999')]
    _, _, nxt = table(ws, max(nxt, 44), 'The waiting lock against today\'s lock at the maxima', [h for h, _ in cols],
                      [tuple(k(s) if callable(k) else s.get(k) for _, k in cols) for s in PM], width=14, first=22)

    # ---- against the load
    wl = wb.create_sheet('Ladder')
    row = 1
    for m, mlab in modes:
        rates = sorted({r['rate'] for r in L if r['mode'] == m})
        for key, title, yl in (('cyc_pkt', 'Busy cycles a packet a core', 'cycles a packet'),
                               ('busy', 'CPU busy a core, %', '% busy'),
                               ('db_busy_pass', "The doorbell lock met held, a send pass (today's: attempts that "
                                                'left the slots to the holder; waiting: passes that waited)',
                                'a send pass'),
                               ('pkts_per_claim', 'Packets a send pass', 'packets'),
                               ('comp_try_busy', "Completion tries that found the lock taken, share (today's: the "
                                                 'pass is not made; waiting: made under the doorbell turn)', 'share'),
                               ('comp_calls_per_claim', 'Completion passes made, a send pass', 'a send pass')):
            l0, l1, nxt = table(wl, row, f'{title}, no work, {mlab}', ['offered Mpps'] + [c[1] for c in CASES],
                                [(rate,) + tuple((lby.get((m, c[0], rate)) or {}).get(key) for c in CASES)
                                 for rate in rates])
            chart(wl, 'line', f'{title.split(",")[0].split("(")[0].strip()}, {m}', yl, 'offered Mpps (one flow)', l0, l1,
                  2, 7, cstyle, f'J{row}', w=20)
            row = max(nxt, row + 20)
    cols = [('mode', 'TX mode'), ('lanes', 'lanes'), ('rate', 'offered Mpps'), ('rate_core', 'Mpps a core'),
            ('try_valid', "valid runs: today's"), ('wait_valid', 'waiting'), ('try_limits', "failed on: today's"),
            ('wait_limits', 'waiting'), ('try_cyc', "busy cycles a packet: today's"), ('wait_cyc', 'waiting'),
            ('d_cyc_pkt', 'waiting - today'), ('d_halfrange', "+- (half the two runs' ranges)"),
            ('try_ppc', "packets a send pass: today's"), ('wait_ppc', 'waiting'),
            ('try_pass', "cycles of a pass with packets: today's"), ('wait_pass', 'waiting'), ('d_pass', 'waiting - today'),
            ('try_busy', "CPU busy %: today's"), ('wait_busy', 'waiting'),
            ('try_db_busy', "today's: attempts that found the lock taken, a send pass"),
            ('wait_db_waited', 'waiting: share of the send passes that waited'),
            ('try_comp_busy', "completion tries that found the lock taken: today's"), ('wait_comp_busy', 'waiting'),
            ('try_comp_pass', "completion passes made, a send pass: today's"), ('wait_comp_pass', 'waiting'), ('try_refused', "claims refused: today's"), ('wait_refused', 'waiting'),
            ('try_lock_ld_pass', "locked instr. a pass: today's"), ('wait_lock_ld_pass', 'waiting'),
            ('try_hitm_ld_pass', "fetched lines a pass: today's"), ('wait_hitm_ld_pass', 'waiting'),
            ('try_p50', "RTT p50 us: today's"), ('wait_p50', 'waiting'), ('try_p99', "RTT p99: today's"),
            ('wait_p99', 'waiting'), ('try_p999', "RTT p99.9: today's"), ('wait_p999', 'waiting'),
            ('try_rtt_max', "RTT max: today's"), ('wait_rtt_max', 'waiting')]
    table(wl, row, "The waiting lock against today's lock at every ladder point", [h for _, h in cols],
          [tuple(s.get(k) for k, _ in cols) for s in PL], width=14, first=12)

    # ---- the lock in cycles (block H)
    wh = wb.create_sheet('Lock')
    row = 1
    wh.cell(row=row, column=1, value='Block H: the builds that time the lock (o3snlk0s, o3snlk2s). A bucket holds the '
            'cycles in [2^(b-1), 2^b); a percentile is its bucket\'s upper bound, the mean takes 0.75 x 2^b. All queues '
            'of a run added up.')
    row += 2
    for m, mlab in modes:
        rates = sorted({h['rate'] for h in H if h['mode'] == m})
        for name, what in HISTS:
            for stat, slab in (('mean', 'mean'), ('p99', 'p99 (bucket bound)')):
                data = [(rate,) + tuple((hby.get((c[0], m, rate, name)) or {}).get(stat) for c in CASES) for rate in rates]
                if not any(v for d in data for v in d[1:]):
                    continue
                l0, l1, nxt = table(wh, row, f'{what}: {slab}, {mlab}', ['offered Mpps'] + [c[1] for c in CASES], data)
                ch = chart(wh, 'line', f'{name} {slab.split(" ")[0]}, {m}', 'cycles', 'offered Mpps (one flow)', l0, l1,
                           2, 7, cstyle, f'J{row}', w=20)
                ch.y_axis.scaling.logBase = 10
                row = max(nxt, row + 20)
    cols = [('mode', 'TX mode'), ('rate', 'offered Mpps'), ('label', 'case'), ('hist', 'histogram'), ('passed', 'run valid'),
            ('count', 'samples'), ('mean', 'mean cycles (estimate)'), ('p50', 'p50'), ('p90', 'p90'), ('p99', 'p99'),
            ('max', 'highest bucket')]
    _, _, row = table(wh, row, 'Every histogram', [h for _, h in cols] + [f'b{i}' for i in range(24)],
                      [tuple(h.get(k) for k, _ in cols) + tuple(h['counts']) for h in H], width=12, first=12)

    # ---- latency
    wt = wb.create_sheet('Latency')
    row = 1
    _, _, nxt = table(wt, row, 'RTT at the maximum, us (requester, every matched response; the mean of the passing runs, '
                      'the highest max)',
                      ['case, work', 'max Mpps', 'min', 'mean', 'p50', 'p90', 'p99', 'p99.9', 'p99.99', 'max', 'matched %'],
                      [(f"{p['label']}, {p['work_label']}", p['max_mpps'], p['rtt_min'], p['rtt_mean'], p['rtt_p50'],
                        p['rtt_p90'], p['rtt_p99'], p['rtt_p999'], p['rtt_p9999'], p['rtt_max'], p['matched_pct'])
                       for p in P], width=12)
    row = nxt
    for m, mlab in modes:
        rates = sorted({r['rate'] for r in L if r['mode'] == m})
        for key, klab in (('rtt_p50', 'p50'), ('rtt_p99', 'p99'), ('rtt_p999', 'p99.9'), ('rtt_max', 'max')):
            l0, l1, nxt = table(wt, row, f'RTT {klab} against the load, us, no work, {mlab}',
                                ['offered Mpps'] + [c[1] for c in CASES],
                                [(rate,) + tuple((lby.get((m, c[0], rate)) or {}).get(key) for c in CASES) for rate in rates])
            chart(wt, 'line', f'RTT {klab}, {m}', 'us', 'offered Mpps (one flow)', l0, l1, 2, 7, cstyle, f'M{row}', w=20)
            row = max(nxt, row + 20)

    # ---- every maximum, every ladder point, every run
    wm = wb.create_sheet('Maxima')
    cols = [('label', 'case'), ('work_label', 'work'), ('cores', 'cores'), ('max_mpps', 'strict maximum Mpps'),
            ('mpps_per_core', 'Mpps a core'), ('first_fail_mpps', 'next step Mpps'), ('first_fail', 'it fails on'),
            ('limited_by', 'what limits'), ('busy', 'CPU busy a core %'), ('busy_max', 'busiest core %'),
            ('cpu_per_core', 'each core %'), ('cyc_pkt', 'busy cycles a packet'), ('work_cyc_pkt', 'of it the work'),
            ('nf_cyc_pkt', 'the NF'), ('own_cyc', 'without work and NF'), ('pkts_per_rx_burst', 'packets an RX burst'),
            ('pkts_per_claim', 'packets a send pass'), ('db_rings_per_claim', 'doorbell rings a send pass'),
            ('db_busy_pass', 'doorbell lock met held, a send pass'), ('comp_try_busy', 'completion tries that found the lock taken'),
            ('comp_calls_per_claim', 'completion passes made, a send pass'),
            ('sw_refused', 'claims refused'), ('db_rechecks', 'rings by the re-check (whole run)'),
            ('lock_ld_pkt', 'locked instr. a packet'), ('hitm_ld_pkt', 'fetched lines (HITM loads) a packet'),
            ('rfo_hitm_pkt', 'ownership requests answered modified, a packet'), ('lock_ld_pass', 'locked instr. a pass'),
            ('hitm_ld_pass', 'fetched lines a pass'), ('rtt_min', 'RTT min us'), ('rtt_mean', 'mean'), ('rtt_p50', 'p50'),
            ('rtt_p90', 'p90'), ('rtt_p99', 'p99'), ('rtt_p999', 'p99.9'), ('rtt_p9999', 'p99.99'), ('rtt_max', 'max'),
            ('matched_pct', 'matched %'), ('reorders', 'responses out of order'), ('sn_gap_slots', 'empty slots (PMD)'),
            ('sn_late', 'late (PMD)'), ('sn_rebase', 'rebases (PMD)'), ('counter_runs_lossless', 'counter runs lossless'),
            ('resolution', 'resolution Mpps'), ('search_runs', 'search runs')]
    _, _, nxt = table(wm, 1, 'Every maximum', [h for _, h in cols], [tuple(p.get(k) for k, _ in cols) for p in P],
                      width=13, first=26)
    cols = [('mode', 'TX mode'), ('label', 'case'), ('rate', 'offered Mpps'), ('rate_core', 'Mpps a core'),
            ('valid_runs', 'valid runs'), ('all_runs', 'runs'), ('limits', 'failed on'), ('forwarded_mpps', 'forwarded Mpps'),
            ('busy', 'CPU busy a core %'), ('busy_max', 'busiest core %'), ('cyc_pkt', 'busy cycles a packet'),
            ('pkts_per_rx_burst', 'packets an RX burst'), ('pkts_per_claim', 'packets a send pass'),
            ('db_busy_pass', 'doorbell lock met held, a send pass'), ('comp_try_busy', 'completion tries that found the lock taken'),
            ('comp_calls_per_claim', 'completion passes made, a send pass'),
            ('sw_refused', 'claims refused'), ('lock_ld_pkt', 'locked instr. a packet'),
            ('hitm_ld_pkt', 'fetched lines (HITM loads) a packet'), ('lock_ld_pass', 'locked instr. a pass'),
            ('hitm_ld_pass', 'fetched lines a pass'), ('rtt_min', 'RTT min us'), ('rtt_mean', 'mean'), ('rtt_p50', 'p50'),
            ('rtt_p90', 'p90'), ('rtt_p99', 'p99'), ('rtt_p999', 'p99.9'), ('rtt_p9999', 'p99.99'), ('rtt_max', 'max'),
            ('matched_pct', 'matched %'), ('reorders', 'responses out of order'), ('sn_gap_slots', 'empty slots (PMD)')]
    table(wm, nxt, 'The load ladder, no work: every point (the mean of its valid runs)', [h for _, h in cols],
          [tuple(r.get(k) for k, _ in cols) for r in L], width=13, first=26)
    runs = list(csv.DictReader(open(os.path.join(ROOT, 'runs.csv'))))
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

    # ---- plot.png: the maxima, the CPU at them, the cost against the lanes
    fig, axs = plt.subplots(2, 3, figsize=(21, 11))
    ax = list(axs[0]) + list(axs[1])
    bw = 0.27
    for a, ws_, title, fmt in ((ax[0], main_w, 'Strict maximum, one flow, in order', '{:g}'),
                               (ax[1], [x for x in works if x[0] == 'w1'], 'The same with 1 us of work a packet', '{:.2f}')):
        xs = [(w, lab, n) for w, lab in ws_ for n in NS]
        for i, (lk, llab, col, _mk, _s) in enumerate(LOCKS):
            v = [(mu(n, w) if lk == 'musq' else get(('swsq' if lk == 'try' else 'swsqw') + f'1x{n}', w, 'max_mpps')) or 0
                 for w, _, n in xs]
            b = a.bar([j + (i - 1) * bw for j in range(len(xs))], v, bw, color='#' + col,
                      hatch={'try': 'xx', 'wait': '..', 'musq': '//'}[lk], edgecolor='white', label=llab)
            a.bar_label(b, [fmt.format(y) if y else '' for y in v], fontsize=8, rotation=90, padding=2)
        a.set_xticks(range(len(xs)), [f'{lab}\n1x{n}' for _, lab, n in xs])
        a.set_title(title)
        a.set_ylabel('Mpps')
        a.margins(y=0.3)
        a.grid(axis='y', alpha=0.3)
        a.legend(fontsize=9, loc='upper left', ncol=3)
    a = ax[2]
    xs = [(w, lab, n) for w, lab in works for n in NS]
    for i, (lk, llab, col, _mk, _s) in enumerate(LOCKS[:2]):
        v = [get(('swsq' if lk == 'try' else 'swsqw') + f'1x{n}', w, 'busy') or 0 for w, _, n in xs]
        b = a.bar([j + (i - 0.5) * 0.4 for j in range(len(xs))], v, 0.4, color='#' + col,
                  hatch={'try': 'xx', 'wait': '..'}[lk], edgecolor='white', label=llab)
        a.bar_label(b, [f'{y:.0f}' for y in v], fontsize=8, padding=2)
    a.set_xticks(range(len(xs)), [f"{'1 us' if w == 'w1' else lab}\n1x{n}" for w, lab, n in xs], fontsize=8)
    a.set_title('CPU busy a core at the maximum')
    a.set_ylabel('% busy (mean of the cores)')
    a.set_ylim(0, 122)
    a.grid(axis='y', alpha=0.3)
    a.legend(fontsize=9, loc='upper left', ncol=2)
    six = [('fdba74', '^'), ('ea7a1e', 'x'), ('9a3412', 'P'), ('fca5a5', 'o'), ('dc2626', 'D'), ('7f1d1d', '*')]

    def by_lanes(a, key, title, yl, rates=(12.0, 24.0)):
        series = [(f'{m}, {r:g} Mpps in all', m, r) for m, _ in modes for r in rates][:6]
        for (lab, m, r), (col, mk) in zip(series, six):
            y = [(plby.get((m, n, r)) or {}).get(key) for n in NS]
            if any(v is not None for v in y):
                a.plot([str(n) for n in NS], [float('nan') if v is None else v for v in y], marker=mk, markersize=8,
                       color='#' + col, label=lab)
        a.axhline(0, color='grey', lw=0.8)
        a.set_title(title)
        a.set_xlabel('cores sharing the SQ')
        a.set_ylabel(yl)
        a.grid(alpha=0.3)
        a.legend(fontsize=8)

    by_lanes(ax[3], 'd_cyc_pkt', "Waiting lock minus today's lock: busy cycles a packet a core", 'cycles a packet')
    for a, key, title, yl in ((ax[4], 'busy', 'CPU busy a core against the load, immediate mode (a send pass per RX burst)',
                               '% busy (mean of the cores)'),
                              (ax[5], 'db_busy_pass', "Immediate mode: the doorbell lock met held, a send pass\n(today's: "
                               'attempts that left their slots to the holder; waiting: passes that waited)', 'a send pass')):
        rates = sorted({r['rate'] for r in L if r['mode'] == 'immediate'})
        for (c, lab, col, _h, mk, _s) in CASES:
            y = [(lby.get(('immediate', c, rate)) or {}).get(key) for rate in rates]
            if any(v is not None for v in y):
                a.plot(rates, [float('nan') if v is None else v for v in y], marker=mk, markersize=8, color='#' + col,
                       label=lab)
        if rates:
            a.set_xscale('log', base=2)
            a.set_xticks(rates, [f'{x:g}' for x in rates])
        a.set_title(title, fontsize=10)
        a.set_xlabel('offered Mpps (one flow)')
        a.set_ylabel(yl)
        a.set_ylim(bottom=0)
        a.grid(alpha=0.3, which='both')
        a.legend(fontsize=8, ncol=2)
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, 'plot.png'), dpi=110)
    plt.close(fig)

    # ---- plot-detail.png: against the load, both TX modes; the lock's times
    if modes:
        keys = [('rtt_p50', 'RTT p50, us', True), ('rtt_p99', 'RTT p99, us', True), ('busy', 'CPU busy a core, %', False),
                ('cyc_pkt', 'busy cycles a packet a core', True), ('db_busy_pass', 'doorbell lock met held, a send pass', False)]
        hk = [('db_wait', 'mean', 'cycles waited for the lock, mean (walks that waited)'),
              ('db_hold', 'mean', 'cycles a doorbell walk holds the lock, mean')]
        ncol = len(keys) + len(hk)
        fig, ax = plt.subplots(len(modes), ncol, figsize=(5.6 * ncol, 5.2 * len(modes)), squeeze=False)
        for i, (m, _mlab) in enumerate(modes):
            rates = sorted({r['rate'] for r in L if r['mode'] == m})
            for j, (key, yl, logy) in enumerate(keys):
                a = ax[i][j]
                for n, lab, col, _h, mk, _s in CASES:
                    y = [(lby.get((m, n, rate)) or {}).get(key) for rate in rates]
                    a.plot(rates, [float('nan') if v is None else v for v in y], marker=mk, color='#' + col, label=lab)
                a.set_xscale('log', base=2)
                a.set_xticks(rates, [f'{x:g}' for x in rates])
                if logy:
                    a.set_yscale('log')
                a.set_title(f'{yl}: {m}')
                a.set_xlabel('offered Mpps (one flow)')
                a.grid(alpha=0.3, which='both')
            ax[i][0].legend(fontsize=8)
            hr = sorted({h['rate'] for h in H if h['mode'] == m})
            for j, (name, stat, title) in enumerate(hk, len(keys)):
                a = ax[i][j]
                for n, lab, col, _h, mk, _s in CASES:
                    y = [(hby.get((n, m, rate, name)) or {}).get(stat) for rate in hr]
                    if any(y):
                        a.plot(hr, [float('nan') if not v else v for v in y], marker=mk, color='#' + col, label=lab)
                if hr:
                    a.set_xscale('log', base=2)
                    a.set_xticks(hr, [f'{x:g}' for x in hr])
                    a.set_yscale('log')
                a.set_title(f'{title}: {m}', fontsize=10)
                a.set_xlabel('offered Mpps (one flow)')
                a.grid(alpha=0.3, which='both')
                a.legend(fontsize=8)
        fig.tight_layout()
        fig.savefig(os.path.join(ROOT, 'plot-detail.png'), dpi=100)
        plt.close(fig)


if __name__ == '__main__':
    main()
