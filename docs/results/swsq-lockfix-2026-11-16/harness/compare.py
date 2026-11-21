#!/usr/bin/env python3
"""Before / after the missed-doorbell fix: swsq-lock-2026-11-16 (PMD as it was) against swsq-lockfix-2026-11-16
(MLX5_SW_SQ_DB_RECHECK). Writes docs/results/swsq-lock-before-after-2026-11-16.xlsx (values only, native charts,
a unique marker per line) and compare.png in the fix campaign's directory.
"""
import importlib.util
import os
import sys
from collections import defaultdict

import matplotlib

matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from openpyxl import Workbook  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RES = os.path.dirname(ROOT)
BEFORE = os.path.join(RES, 'swsq-lock-2026-11-16')
OUT = os.path.join(RES, 'swsq-lock-before-after-2026-11-16.xlsx')
PNG = os.path.join(ROOT, 'compare.png')


def load_builder(root):
    spec = importlib.util.spec_from_file_location(f'bx_{os.path.basename(root)}', os.path.join(root, 'harness',
                                                                                              'build_xlsx.py'))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


X = load_builder(ROOT)
B = X.B


def campaign(root):
    X.ROOT = root
    runs = [r for r in X.rows_of('runs.csv') if r['block'] != 'smoke']
    for r in runs:
        r.update(X.busiest(r['tag']))
    pts = {p['point']: p for p in X.rows_of('points.csv')}
    return runs, pts


def l4(runs):
    out = {}
    for case in sorted({r['case'] for r in runs if r['block'] == 'L4'}):
        rr = [r for r in runs if r['block'] == 'L4' and r['case'] == case]
        clean = [r for r in rr if X.truth(r['clean'])]
        k = [r['stranded'] for r in clean if (r['stranded'] or 0) > 0]
        p, lo, hi = X.wilson(len(k), len(clean))
        out[case] = dict(runs=len(rr), clean=len(clean), stranding=len(k), p=p, lo=lo, hi=hi,
                         counts=' '.join(map(str, sorted(k))),
                         db_busy=sum(r['db_busy_frac'] for r in rr) / len(rr),
                         cpu=sum(r.get('busiest_cpu') or 0 for r in rr) / len(rr),
                         rechecks=sum(r.get('db_rechecks') or 0 for r in rr) / len(rr))
    return out


def stranding_by_mode(runs):
    out = {}
    for mode in ('accumulate', 'immediate'):
        for kind in ('stride', 'claims'):
            cl = [r for r in runs if r['kind'] == 'swsq' and r['txmode'] == mode and X.truth(r['clean'])
                  and X.truth(r['stride']) == (kind == 'stride')]
            out[(mode, kind)] = (sum(1 for r in cl if (r['stranded'] or 0) > 0), len(cl))
    mu = [r for r in runs if r['kind'] == 'musq' and X.truth(r['clean'])]
    out[('mu_sq', '')] = (sum(1 for r in mu if (r['stranded'] or 0) > 0), len(mu))
    return out


def fixed(runs, block, case, rate):
    return next((r for r in runs if r['block'] == block and r['case'] == case and r['phase'] == 'fixed'
                 and r['target_mpps'] == rate), None)


def main():
    bruns, bpts = campaign(BEFORE)
    aruns, apts = campaign(ROOT)
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    ws.column_dimensions['A'].width = 140
    for i, t in enumerate([
        'SW-SQ lock stress before / after the missed-doorbell fix (2026-11-16). Before: swsq-lock-2026-11-16 '
        '(finding 45). After: swsq-lockfix-2026-11-16 (finding 46), the same harness and settings, PMD with '
        'MLX5_SW_SQ_DB_RECHECK (the lock holder re-checks the bitmap at head after each unlock; seq_cst publish and '
        'release).',
        'L4 used the same rates in both (29 / 29 / 35 / 29 Mpps). Stranded = packets the app handed to tx_burst that '
        'the NIC never sent, at the end of a clean run.'], 1):
        B.cell(ws, i, 1, t, wrap=True)

    # maxima
    ws = wb.create_sheet('Maxima')
    names = sorted(set(bpts) | set(apts), key=lambda n: (bpts.get(n, apts.get(n))['block'], n))
    mrows = [dict(case=n, block=(bpts.get(n) or apts.get(n))['block'], before=bpts.get(n, {}).get('max_mpps'),
                  after=apts.get(n, {}).get('max_mpps'), before_lim=bpts.get(n, {}).get('first_fail_limit'),
                  after_lim=apts.get(n, {}).get('first_fail_limit'), before_cpu=bpts.get(n, {}).get('cpu_max'),
                  after_cpu=apts.get(n, {}).get('cpu_max'), before_db=bpts.get(n, {}).get('db_busy_frac'),
                  after_db=apts.get(n, {}).get('db_busy_frac')) for n in names]
    B.table(ws, 1, [('Case', 'case', None), ('Block', 'block', None), ('Max before, Mpps', 'before', '0.00'),
                    ('Max after', 'after', '0.00'), ('Limit before', 'before_lim', None),
                    ('Limit after', 'after_lim', None), ('Busiest CPU before %', 'before_cpu', '0.0'),
                    ('after %', 'after_cpu', '0.0'), ('Doorbell busy before', 'before_db', '0.000'),
                    ('after', 'after_db', '0.000')], mrows)

    # cycles per packet, L1 and L2 fixed rates
    ws = wb.create_sheet('Cycles')
    crow = []
    for block, cases, rates in (('L1', ['swsq4x2s-acc', 'swsq2x4s-acc', 'swsq1x8s-acc', 'swsq1x8c-acc', 'musq1x8-acc'],
                                 [8, 16, 24, 32]),
                                ('L2', ['swsq1x8s-imm', 'swsq1x8s-acc', 'musq1x8-imm'], [4, 8, 16, 24])):
        for c in cases:
            for rate in rates:
                b, a = fixed(bruns, block, c, rate), fixed(aruns, block, c, rate)
                if b and a:
                    crow.append(dict(block=block, case=c, rate=rate, b_cyc=b.get('busiest_cyc'),
                                     a_cyc=a.get('busiest_cyc'), b_cpu=b.get('busiest_cpu'),
                                     a_cpu=a.get('busiest_cpu'), b_db=b['db_busy_frac'], a_db=a['db_busy_frac'],
                                     a_rech=a.get('db_rechecks'), b_str=b['stranded'], a_str=a['stranded']))
    idxc, ac, bc = B.table(ws, 1, [('Block', 'block', None), ('Case', 'case', None), ('Rate', 'rate', '0'),
                                   ('Busiest cyc/pkt before', 'b_cyc', '0.0'), ('after', 'a_cyc', '0.0'),
                                   ('Busiest CPU before %', 'b_cpu', '0.0'), ('after', 'a_cpu', '0.0'),
                                   ('Doorbell busy before', 'b_db', '0.000'), ('after', 'a_db', '0.000'),
                                   ('Re-check rings (after)', 'a_rech', '0'), ('Stranded before', 'b_str', None),
                                   ('after', 'a_str', None)], crow)

    # L4 stranding
    ws = wb.create_sheet('L4 stranding')
    b4, a4 = l4(bruns), l4(aruns)
    srows = []
    for i, case in enumerate(sorted(set(b4) | set(a4)), 1):
        b, a = b4.get(case, {}), a4.get(case, {})
        srows.append(dict(idx=i, case=case, b_k=b.get('stranding'), b_n=b.get('clean'), b_p=b.get('p'),
                          b_lo=b.get('lo'), b_hi=b.get('hi'), b_counts=b.get('counts'), a_k=a.get('stranding'),
                          a_n=a.get('clean'), a_p=a.get('p'), a_lo=a.get('lo'), a_hi=a.get('hi'),
                          a_counts=a.get('counts'), a_rech=a.get('rechecks'), b_cpu=b.get('cpu'), a_cpu=a.get('cpu')))
    idx4, a4r, b4r = B.table(ws, 1, [('#', 'idx', None), ('Case', 'case', None), ('Stranding before', 'b_k', None),
                                     ('of clean', 'b_n', None), ('P before', 'b_p', '0.000'), ('low', 'b_lo', '0.000'),
                                     ('high', 'b_hi', '0.000'), ('counts before', 'b_counts', None),
                                     ('Stranding after', 'a_k', None), ('of clean', 'a_n', None),
                                     ('P after', 'a_p', '0.000'), ('low', 'a_lo', '0.000'), ('high', 'a_hi', '0.000'),
                                     ('counts after', 'a_counts', None), ('Re-check rings per run', 'a_rech', '0'),
                                     ('CPU before %', 'b_cpu', '0.0'), ('CPU after %', 'a_cpu', '0.0')], srows)
    ch = B.chart('L4: P(stranded > 0 | clean run), before and after the fix (case # as in the table)', 'case #',
                 'probability')
    X.add(ch, ws, idx4['idx'], idx4['b_p'], a4r, b4r, 'before', 0)
    X.add(ch, ws, idx4['idx'], idx4['a_p'], a4r, b4r, 'after', 1)
    ch.y_axis.scaling.max = 1
    ws.add_chart(ch, 'A12')
    sb, sa = stranding_by_mode(bruns), stranding_by_mode(aruns)
    mrow = [dict(mode=f'{m} {k}'.strip(), b=f'{sb[(m, k)][0]} of {sb[(m, k)][1]}', a=f'{sa[(m, k)][0]} of {sa[(m, k)][1]}')
            for (m, k) in sb]
    B.table(ws, b4r + 30, [('Clean runs of the whole campaign', 'mode', None), ('stranding before', 'b', None),
                           ('stranding after', 'a', None)], mrow)

    # L5 latency
    ws = wb.create_sheet('L5 latency')
    lrow = []
    for c in sorted({r['case'] for r in bruns if r['block'] == 'L5'}):
        for rate in sorted({r['target_mpps'] for r in bruns if r['block'] == 'L5'}):
            bb = [r for r in bruns if r['block'] == 'L5' and r['case'] == c and r['target_mpps'] == rate]
            aa = [r for r in aruns if r['block'] == 'L5' and r['case'] == c and r['target_mpps'] == rate]
            if not bb or not aa:
                continue
            w = lambda rr, k: max(r[k] or 0 for r in rr)  # noqa: E731
            lrow.append(dict(case=c, rate=rate, b50=w(bb, 'rtt_p50'), a50=w(aa, 'rtt_p50'), b999=w(bb, 'rtt_p99.9'),
                             a999=w(aa, 'rtt_p99.9'), bmax=w(bb, 'rtt_max'), amax=w(aa, 'rtt_max')))
    B.table(ws, 1, [('Case', 'case', None), ('Rate', 'rate', '0.0'), ('p50 before', 'b50', '0'), ('after', 'a50', '0'),
                    ('p99.9 before', 'b999', '0'), ('after', 'a999', '0'), ('max before', 'bmax', '0'),
                    ('after', 'amax', '0')], lrow)
    wb.save(OUT)

    # PNG: L4 before/after, L2 cycles before/after, maxima before/after
    fig, axs = plt.subplots(1, 3, figsize=(18, 5.5))
    ax = axs[0]
    for j, (key, lab) in enumerate((('b', 'before the fix'), ('a', 'with the fix'))):
        xs = [s['idx'] + (j - 0.5) * 0.15 for s in srows if s[f'{key}_p'] is not None]
        ps = [s[f'{key}_p'] for s in srows if s[f'{key}_p'] is not None]
        lo = [s[f'{key}_p'] - s[f'{key}_lo'] for s in srows if s[f'{key}_p'] is not None]
        hi = [s[f'{key}_hi'] - s[f'{key}_p'] for s in srows if s[f'{key}_p'] is not None]
        ax.errorbar(xs, ps, yerr=[lo, hi], fmt=X.MARKS[j][1], color='#' + X.PALETTE[j], ms=7, capsize=4, ls='none',
                    label=lab)
    ax.set_xticks([s['idx'] for s in srows])
    ax.set_xticklabels([s['case'] for s in srows], fontsize=7, rotation=15)
    X.tidy(ax, '', 'P(stranded > 0 | clean run), 95 % Wilson')
    ax.set_ylim(0, 1)
    ax.legend(fontsize=8, frameon=False)
    ax.set_title('L4: missed doorbells at the end of a run (20 runs each)', fontsize=9)
    ax = axs[1]
    for j, c in enumerate(('swsq1x8s-imm', 'swsq1x8s-acc', 'musq1x8-imm')):
        rr = [x for x in crow if x['block'] == 'L2' and x['case'] == c]
        X.mpl(ax, [x['rate'] for x in rr], [x['b_cyc'] for x in rr], f'{c} before', 2 * j)
        X.mpl(ax, [x['rate'] for x in rr], [x['a_cyc'] for x in rr], f'{c} after', 2 * j + 1, ls='--')
    X.tidy(ax, 'offered, Mpps', 'busiest lane busy cycles per packet')
    ax.set_ylim(bottom=0)
    ax.legend(fontsize=7, frameon=False)
    ax.set_title('L2 (1x8): CPU cost per packet, before and after', fontsize=9)
    ax = axs[2]
    keys = [m for m in mrows if m['before'] is not None and m['after'] is not None]
    xs = range(len(keys))
    ax.plot(list(xs), [m['before'] for m in keys], X.MARKS[0][1], color='#' + X.PALETTE[0], ms=7, ls='none',
            label='before the fix')
    ax.plot(list(xs), [m['after'] for m in keys], X.MARKS[1][1], color='#' + X.PALETTE[1], ms=7, ls='none',
            label='with the fix')
    ax.set_xticks(list(xs))
    ax.set_xticklabels([m['case'] for m in keys], fontsize=6, rotation=60, ha='right')
    X.tidy(ax, '', 'max lossless, Mpps')
    ax.set_ylim(bottom=0)
    ax.legend(fontsize=8, frameon=False)
    ax.set_title('Strict maxima, before and after', fontsize=9)
    fig.tight_layout()
    fig.savefig(PNG, dpi=140)
    plt.close(fig)
    print(OUT, PNG, sep='\n')
    for m in mrows:
        print(f"{m['case']:24s} max {m['before']} -> {m['after']}  db {m['before_db']} -> {m['after_db']}  "
              f"cpu {m['before_cpu']} -> {m['after_cpu']}")
    for s in srows:
        print(f"L4 {s['case']:18s} {s['b_k']}/{s['b_n']} -> {s['a_k']}/{s['a_n']}  counts [{s['b_counts']}] -> "
              f"[{s['a_counts']}]  rechecks/run {s['a_rech']}")
    print('by mode', {f'{m} {k}': (sb[(m, k)], sa[(m, k)]) for (m, k) in sb})
    for x in crow:
        if x['block'] == 'L2':
            print(f"L2 {x['case']:14s} {x['rate']:3d}: cyc {x['b_cyc']:.0f} -> {x['a_cyc']:.0f}, cpu {x['b_cpu']:.0f} -> "
                  f"{x['a_cpu']:.0f}, db {x['b_db']:.3f} -> {x['a_db']:.3f}")
    for x in lrow:
        print(f"L5 {x['case']:16s} {x['rate']:4.1f}: p50 {x['b50']}->{x['a50']} p99.9 {x['b999']}->{x['a999']} max "
              f"{x['bmax']}->{x['amax']}")


if __name__ == '__main__':
    main()
