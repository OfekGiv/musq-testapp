#!/usr/bin/env python3
"""The same app on RSS, mu_sq 1x2 and sw-sq 1x2: analysis.json and the tables of the README.

  analyze_same.py [--print]

Finding 68's analysis (cost-1x2-2026-12-01/harness/analyze.py) on this campaign's files: the strict maxima, the
cycles a packet a core (TSC rate / packets a second a core), the stage split from perf record at each maximum and
the split of the TX functions by instruction kind. The PMD's own order functions count as TX (mlx5_mu_sn_*,
mlx5_tx_burst_mu_sn) and as RX (mlx5_rx_burst_mu_sn). The loads of sw-sq's shared words are not separated: finding
66's list of them is by address in the o3el library.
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
A.hot_loads = lambda: set()
LABEL = {'rss1': 'RSS, 1 core', 'musq1x2': 'mu_sq 1x2', 'swsq1x2': 'sw-sq 1x2 (stride)'}
A.C_LABEL.update(LABEL)
_stage_of = A.stage_of


def stage_of(dso, sym):
    if 'mlx5' in dso and sym.startswith('mlx5_mu_sn'):
        return 'TX'
    return _stage_of(dso, sym)


A.stage_of = stage_of
STAGES = A.STAGES
CASES = ['rss1', 'musq1x2', 'swsq1x2']
CNT = ['lock_ld', 'rfo_hitm', 'pf_hitm', 'hitm_ld', 'gave_m_inv']
TXC = ['done bitmap', 'tail claim', 'doorbell lock', 'completion pass', 'rest of the TX burst']
# what the same cases gave earlier today: finding 70 (the same loop and PMD), and finding 68's RSS
F70 = {('rss1', 'w0', 32): 31.5, ('rss1', 'nat', 32): 16.5, ('rss1', 'lb', 32): 23.5,
       ('musq1x2', 'w0', 32): 40.0, ('musq1x2', 'nat', 32): 26.0, ('musq1x2', 'lb', 32): 33.75,
       ('swsq1x2', 'w0', 32): 33.25, ('swsq1x2', 'nat', 32): 22.5, ('swsq1x2', 'lb', 32): 28.75}


def fn_cost(p, *names):
    """Cycles a packet a core in the functions whose names start with one of `names`."""
    tot = 0.0
    for share, f in p.get('top') or []:
        if f.split('(')[0].split(' [')[0].strip().startswith(names):
            tot += share / 100 * p['cyc_core']
    return tot


def analyse():
    res = A.analyse()
    by = {(r['case'], r['work'], r['burst']): r for r in res['points']}
    for r in res['points']:
        r['finding70'] = F70.get((r['case'], r['work'], r['burst']))
        r['loop_cyc'] = fn_cost(r, 'responder_loop') if r.get('top') else None
        r['sn_rx_cyc'] = fn_cost(r, 'mlx5_rx_burst_mu_sn') if r.get('top') else None
        r['sn_tx_cyc'] = fn_cost(r, 'mlx5_tx_burst_mu_sn', 'mlx5_mu_sn', 'mlx5_tx_mu_skip') if r.get('top') else None
        r['tx_loads of the shared words'] = None
        r.pop('c2c', None)
    rows = []
    for b in (32, 8, 64):
        for w in ('w0', 'nat', 'lb'):
            r, m, s = (by.get((n, w, b)) for n in CASES)
            if not (r and m and s):
                continue
            row = dict(burst=b, work=w, work_label=A.W_LABEL[w], rss=r['max_mpps'], musq=m['max_mpps'],
                       swsq=s['max_mpps'], musq_over_rss=m['max_mpps'] / r['max_mpps'],
                       swsq_over_rss=s['max_mpps'] / r['max_mpps'], swsq_over_musq=s['max_mpps'] / m['max_mpps'],
                       musq_core_over_rss=m['mpps_per_core'] / r['mpps_per_core'],
                       swsq_core_over_rss=s['mpps_per_core'] / r['mpps_per_core'],
                       rss_cyc=r['cyc_core'], musq_cyc=m['cyc_core'], swsq_cyc=s['cyc_core'],
                       musq_minus_rss=m['cyc_core'] - r['cyc_core'], swsq_minus_musq=s['cyc_core'] - m['cyc_core'],
                       rss_busy=r['busy'], musq_busy=m['busy'], swsq_busy=s['busy'],
                       rss_fail=r['first_fail'], musq_fail=m['first_fail'], swsq_fail=s['first_fail'],
                       rss_order=r['order'], musq_order=m['order'], swsq_order=s['order'],
                       rss_loop=r['loop_cyc'], musq_loop=m['loop_cyc'], swsq_loop=s['loop_cyc'])
            for k in STAGES:
                if all(x.get(f'st_{k}') is not None for x in (r, m, s)):
                    row[f'rss_{k}'], row[f'musq_{k}'], row[f'swsq_{k}'] = r[f'st_{k}'], m[f'st_{k}'], s[f'st_{k}']
                    row[f'ring_{k}'] = m[f'st_{k}'] - r[f'st_{k}']
                    row[f'sync_{k}'] = s[f'st_{k}'] - m[f'st_{k}']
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
    for r in sorted(res['points'], key=lambda r: (r['burst'] != 32, r['burst'], ['w0', 'nat', 'lb'].index(r['work']),
                                                   CASES.index(r['case']))):
        print(f"b{r['burst']:<2d} {r['work_label']:8s} {r['label']:20s} {r['max_mpps']:6.2f} (f70 {f(r['finding70'], 2)}) "
              f"/core {r['mpps_per_core']:6.2f} cyc {r['cyc_core']:6.1f} busy {r['busy']:5.1f} {r['first_fail']:3s} | "
              + ' '.join(f"{k} {f(r.get(f'st_{k}'))}" for k in STAGES)
              + f" | loop {f(r['loop_cyc'])} snrx {f(r['sn_rx_cyc'])} sntx {f(r['sn_tx_cyc'])} | "
              + ' '.join(f"{k[:10]} {f(r.get('tx_' + k))}" for k in TXC) + ' | '
              + ' '.join(f"{k} {f(r.get(k + '_pkt'), 3)}" for k in CNT) + f" | {r['order']}")
    print()
    for r in res['table']:
        print(f"b{r['burst']:<2d} {r['work_label']:8s} rss {r['rss']:6.2f} musq {r['musq']:6.2f} swsq {r['swsq']:6.2f} | "
              f"mu/rss {r['musq_over_rss']:.2f} (core {r['musq_core_over_rss']:.2f}) sw/rss {r['swsq_over_rss']:.2f} "
              f"sw/mu {r['swsq_over_musq']:.3f} | cyc {r['rss_cyc']:.1f} {r['musq_cyc']:.1f} {r['swsq_cyc']:.1f} | "
              f"mu-rss {r['musq_minus_rss']:+.1f} (" + ' '.join(f"{k} {f(r.get('ring_' + k))}" for k in STAGES[:4])
              + f") sw-mu {r['swsq_minus_musq']:+.1f} (" + ' '.join(f"{k} {f(r.get('sync_' + k))}" for k in STAGES[:4])
              + f") | loop {f(r['rss_loop'])} {f(r['musq_loop'])} {f(r['swsq_loop'])} | fails {r['rss_fail']} "
                f"{r['musq_fail']} {r['swsq_fail']}")


if __name__ == '__main__':
    main()
