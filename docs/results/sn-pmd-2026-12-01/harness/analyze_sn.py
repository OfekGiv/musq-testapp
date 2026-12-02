#!/usr/bin/env python3
"""The app's placement by SN against the PMD's: analysis.json and the tables of the README.

  analyze_sn.py [--print]

Uses finding 68's analysis (cost-1x2-2026-12-01/harness/analyze.py) on this campaign's files: the strict maxima,
the cycles a packet a core (TSC rate / packets a second a core), and the stage split from perf record at each
maximum. The PMD's placement functions (mlx5_mu_sn_*, mlx5_tx_burst_mu_sn) count as TX. The split of the TX
functions by instruction class is not made here: it rests on the instruction addresses of the o3el library.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO = '/homes/ofekdg/musq-testapp'
sys.path.insert(0, os.path.join(REPO, 'docs/results/cost-1x2-2026-12-01/harness'))
_argv, sys.argv = sys.argv, [sys.argv[0]]
import analyze as A  # noqa: E402
sys.argv = _argv

A.ROOT, A.RAW = ROOT, os.path.join(ROOT, 'raw')
A.C_LABEL.update({'musq1x2': 'mu_sq 1x2, the app places', 'musq1x2pmd': 'mu_sq 1x2, the PMD places',
                  'swsq1x2': 'sw-sq 1x2, the app places', 'swsq1x2pmd': 'sw-sq 1x2, the PMD places',
                  'musq1x2sn': 'mu_sq 1x2, the app places, o3sn build'})
_stage_of = A.stage_of


def stage_of(dso, sym):
    if 'mlx5' in dso and sym.startswith('mlx5_mu_sn'):
        return 'TX'
    return _stage_of(dso, sym)


A.stage_of = stage_of
STAGES = A.STAGES
PAIRS = [('mu_sq 1x2', 'musq1x2', 'musq1x2pmd'), ('sw-sq 1x2', 'swsq1x2', 'swsq1x2pmd')]
F68 = {('rss1', 'w0'): 31.5, ('rss1', 'nat'): 16.1, ('rss1', 'lb'): 23.25, ('musq1x2', 'w0'): 35.5,
       ('musq1x2', 'nat'): 23.5, ('musq1x2', 'lb'): 30.5, ('swsq1x2', 'w0'): 29.25, ('swsq1x2', 'nat'): 20.75,
       ('swsq1x2', 'lb'): 25.75}


def analyse():
    res = A.analyse()
    by = {(r['case'], r['work']): r for r in res['points']}
    for r in res['points']:
        r['finding68'] = F68.get((r['case'], r['work']))
        for k in ('tx_done bitmap', 'tx_tail claim', 'tx_doorbell lock', 'tx_loads of the shared words',
                  'tx_completion pass', 'tx_rest of the TX burst', 'c2c'):
            r.pop(k, None)
    pairs = []
    for label, app, pmd in PAIRS:
        for w in ('w0', 'nat', 'lb'):
            a, p, rss = by.get((app, w)), by.get((pmd, w)), by.get(('rss1', w))
            if not (a and p):
                continue
            row = dict(design=label, work=w, work_label=A.W_LABEL[w], app_mpps=a['max_mpps'], pmd_mpps=p['max_mpps'],
                       gain_pct=100 * (p['max_mpps'] / a['max_mpps'] - 1), app_cyc=a['cyc_core'], pmd_cyc=p['cyc_core'],
                       d_cyc=p['cyc_core'] - a['cyc_core'], app_busy=a['busy'], pmd_busy=p['busy'],
                       app_fail=a['first_fail'], pmd_fail=p['first_fail'], app_order=a['order'], pmd_order=p['order'],
                       rss_mpps=rss['max_mpps'] if rss else None, rss_cyc=rss['cyc_core'] if rss else None)
            if rss:
                row['app_over_rss'] = a['max_mpps'] / rss['max_mpps']
                row['pmd_over_rss'] = p['max_mpps'] / rss['max_mpps']
                row['app_minus_rss_cyc'] = a['cyc_core'] - rss['cyc_core']
                row['pmd_minus_rss_cyc'] = p['cyc_core'] - rss['cyc_core']
            for k in STAGES:
                if f'st_{k}' in a and f'st_{k}' in p:
                    row[f'app_{k}'], row[f'pmd_{k}'] = a[f'st_{k}'], p[f'st_{k}']
                    row[f'd_{k}'] = p[f'st_{k}'] - a[f'st_{k}']
            pairs.append(row)
    res['pairs'] = pairs
    ctl, ref = by.get(('musq1x2sn', 'nat')), by.get(('musq1x2', 'nat'))
    res['build_control'] = (dict(o3el=ref['max_mpps'], o3sn=ctl['max_mpps'], o3el_cyc=ref['cyc_core'],
                                 o3sn_cyc=ctl['cyc_core']) if ctl and ref else None)
    json.dump(res, open(os.path.join(ROOT, 'analysis.json'), 'w'), indent=1)
    return res


def main():
    res = analyse()
    print(f"analysis.json: {len(res['points'])} maxima, {res['runs']} runs")
    if '--print' not in sys.argv:
        return
    f = lambda v, n=1: '-' if v is None else f'{v:.{n}f}'  # noqa: E731
    for r in res['points']:
        print(f"{r['label']:38s} {r['work_label']:8s} {r['max_mpps']:6.2f} (f68 {f(r['finding68'], 2)}) /core "
              f"{r['mpps_per_core']:6.2f} cyc {r['cyc_core']:6.1f} busy {r['busy']:5.1f} fails {r['first_fail']:5s} | "
              + ' '.join(f"{k} {f(r.get(f'st_{k}'))}" for k in STAGES) + f" | {r['order']}")
    print()
    for r in res['pairs']:
        print(f"{r['design']:10s} {r['work_label']:8s} app {r['app_mpps']:6.2f} pmd {r['pmd_mpps']:6.2f} "
              f"({r['gain_pct']:+.1f} %) cyc {r['app_cyc']:.1f} -> {r['pmd_cyc']:.1f} ({r['d_cyc']:+.1f}) | "
              + ' '.join(f"{k} {f(r.get(f'd_{k}'))}" for k in STAGES)
              + f" | over RSS {f(r.get('app_over_rss'), 2)} -> {f(r.get('pmd_over_rss'), 2)}, cyc over RSS "
                f"{f(r.get('app_minus_rss_cyc'))} -> {f(r.get('pmd_minus_rss_cyc'))}")
    print('build control (NAT):', res['build_control'])


if __name__ == '__main__':
    main()
