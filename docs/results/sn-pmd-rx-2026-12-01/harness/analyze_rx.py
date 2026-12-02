#!/usr/bin/env python3
"""The SN read on the PMD's Rx side: analysis.json and the tables of the README.

  analyze_rx.py [--print]

Finding 68's analysis (cost-1x2-2026-12-01/harness/analyze.py) on this campaign's files: the strict maxima, the
cycles a packet a core (TSC rate / packets a second a core) and the stage split from perf record at each maximum.
The PMD's own functions (mlx5_mu_sn_*, mlx5_tx_burst_mu_sn, mlx5_rx_burst_mu_sn) count as TX and RX.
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
LABEL = {'rss1': 'RSS, 1 core (plain loop)',
         'musq1x2pmd': 'mu_sq 1x2, elastic loop, the app copies the SN',
         'musq1x2rxe': 'mu_sq 1x2, elastic loop, the PMD reads the SN',
         'musq1x2rx': 'mu_sq 1x2, plain loop, the PMD reads the SN',
         'swsq1x2pmd': 'sw-sq 1x2, elastic loop, the app copies the SN',
         'swsq1x2rx': 'sw-sq 1x2, plain loop, the PMD reads the SN'}
A.C_LABEL.update(LABEL)
_stage_of = A.stage_of


def stage_of(dso, sym):
    if 'mlx5' in dso and sym.startswith('mlx5_mu_sn'):
        return 'TX'
    return _stage_of(dso, sym)


A.stage_of = stage_of
STAGES = A.STAGES
ORDER = ['rss1', 'musq1x2pmd', 'musq1x2rxe', 'musq1x2rx', 'swsq1x2pmd', 'swsq1x2rx']
F69 = {('rss1', 'w0'): 30.0, ('rss1', 'nat'): 16.1, ('rss1', 'lb'): 22.75, ('musq1x2pmd', 'w0'): 39.25,
       ('musq1x2pmd', 'nat'): 25.75, ('musq1x2pmd', 'lb'): 33.25, ('swsq1x2pmd', 'w0'): 30.5,
       ('swsq1x2pmd', 'nat'): 22.75, ('swsq1x2pmd', 'lb'): 28.25}


def analyse():
    res = A.analyse()
    by = {(r['case'], r['work']): r for r in res['points']}
    for r in res['points']:
        r['finding69'] = F69.get((r['case'], r['work']))
        for k in [k for k in r if k.startswith('tx_')] + ['c2c']:
            r.pop(k, None)
    rows = []
    for w in ('w0', 'nat', 'lb'):
        rss = by.get(('rss1', w))
        for n in ORDER:
            p = by.get((n, w))
            if not p:
                continue
            row = dict(case=n, label=LABEL[n], work=w, work_label=A.W_LABEL[w], mpps=p['max_mpps'],
                       mpps_core=p['mpps_per_core'], cyc=p['cyc_core'], busy=p['busy'], fails=p['first_fail'],
                       order=p['order'], finding69=p['finding69'], **{k: p.get(f'st_{k}') for k in STAGES})
            if rss and n != 'rss1':
                row['over_rss'] = p['max_mpps'] / rss['max_mpps']
                row['cyc_over_rss'] = p['cyc_core'] - rss['cyc_core']
                for k in STAGES:
                    if p.get(f'st_{k}') is not None and rss.get(f'st_{k}') is not None:
                        row[f'{k}_over_rss'] = p[f'st_{k}'] - rss[f'st_{k}']
            rows.append(row)
    res['table'] = rows
    json.dump(res, open(os.path.join(ROOT, 'analysis.json'), 'w'), indent=1)
    return res


def main():
    res = analyse()
    print(f"analysis.json: {len(res['points'])} maxima, {res['runs']} runs")
    if '--print' not in sys.argv:
        return
    f = lambda v, n=1: '-' if v is None else f'{v:.{n}f}'  # noqa: E731
    for r in res['table']:
        print(f"{r['work_label']:8s} {r['label']:46s} {r['mpps']:6.2f} (f69 {f(r['finding69'], 2)}) /core "
              f"{r['mpps_core']:6.2f} cyc {r['cyc']:6.1f} busy {r['busy']:5.1f} {r['fails']:3s} | "
              + ' '.join(f"{k} {f(r.get(k))}" for k in STAGES)
              + f" | x RSS {f(r.get('over_rss'), 2)}, over RSS: all {f(r.get('cyc_over_rss'))} "
              + ' '.join(f"{k} {f(r.get(k + '_over_rss'))}" for k in ('RX', 'app', 'TX')) + f" | {r['order']}")


if __name__ == '__main__':
    main()
