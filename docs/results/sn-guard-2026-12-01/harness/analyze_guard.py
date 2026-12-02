#!/usr/bin/env python3
"""The PMD's overload guard on the NIC: analysis.json and the tables of the README.

  analyze_guard.py [--print]

Blocks D (1 ms stalls every 2 s) and O (above the maximum): per run what the DUT forwarded over the whole run and
second by second (its log's TX rate), the order, the PMD's counters. Block M: finding 68's analysis of the strict
maxima with the guard on, beside finding 71's without it.
"""
import csv
import json
import os
import re
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO = '/homes/ofekdg/musq-testapp'
sys.path.insert(0, os.path.join(REPO, 'docs/results/cost-1x2-2026-12-01/harness'))
_argv, sys.argv = sys.argv, [sys.argv[0]]
import analyze as A  # noqa: E402
sys.argv = _argv

A.ROOT, A.RAW = ROOT, os.path.join(ROOT, 'raw')
A.hot_loads = lambda: set()
LABEL = {'musq1x2': 'mu_sq 1x2, guard on', 'musq1x2off': 'mu_sq 1x2, guard off', 'swsq1x2': 'sw-sq 1x2, guard on',
         'swsq1x2off': 'sw-sq 1x2, guard off'}
A.C_LABEL.update(LABEL)
_stage_of = A.stage_of
A.stage_of = lambda dso, sym: 'TX' if 'mlx5' in dso and sym.startswith('mlx5_mu_sn') else _stage_of(dso, sym)
# finding 71: the same cases without the guard (it did not exist): Mpps, cycles a packet a core, counters a packet
F71 = {('musq1x2', 'w0'): dict(mpps=40.0, cyc=119.8, lock_ld=0.000, rfo_hitm=0.306, hitm_ld=0.001),
       ('musq1x2', 'nat'): dict(mpps=26.0, cyc=184.2, lock_ld=0.000, rfo_hitm=0.310, hitm_ld=0.001),
       ('musq1x2', 'lb'): dict(mpps=34.0, cyc=140.9, lock_ld=0.000, rfo_hitm=0.308, hitm_ld=0.001),
       ('swsq1x2', 'w0'): dict(mpps=33.25, cyc=144.1, lock_ld=0.210, rfo_hitm=0.288, hitm_ld=0.099),
       ('swsq1x2', 'nat'): dict(mpps=22.75, cyc=210.5, lock_ld=0.214, rfo_hitm=0.293, hitm_ld=0.089),
       ('swsq1x2', 'lb'): dict(mpps=28.75, cyc=166.6, lock_ld=0.211, rfo_hitm=0.293, hitm_ld=0.095)}
# (the app prints "SN guard trips" and "SN align pad slots" only with its own guard and loop: the rounds' pads are
# "Slots skipped" less "SN gap slots", and the number of rounds is not in the logs of this run)
KEYS = ['SN gap slots', 'SN late dropped', 'SN foreign dropped', 'SN rebases', 'SN skip short', 'Slots skipped',
        'TX drops']


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def dut_log(tag):
    """The per-second RX and TX rate of the port and the last value of the counters, from the DUT's log."""
    rx, tx, last = [], [], {}
    path = os.path.join(ROOT, 'raw', f'dut_{tag}.log')
    if not os.path.exists(path):
        return rx, tx, last
    for ln in open(path, errors='replace'):
        m = re.match(r'(RX|TX) pps\s+\|\s+([\d,]+)\s+\(run avg', ln)
        if m:
            (rx if m[1] == 'RX' else tx).append(int(m[2].replace(',', '')) / 1e6)
        for k in KEYS:
            if ln.startswith(k + ' ') or ln.startswith(k + '|'):
                v = re.findall(r'\|\s*([\d,]+)', ln)
                if len(v) >= 2:  # the per-core table: one column a lane
                    last[k] = sum(int(x.replace(',', '')) for x in v)
    return rx, tx, last


def analyse():
    runs = list(csv.DictReader(open(os.path.join(ROOT, 'runs.csv'))))
    fixed = []
    for r in runs:
        if r['block'] not in ('D', 'O'):
            continue
        case = r['id'].split('_')[0]
        rx, tx, last = dut_log(r['tag'])
        off, fwd = num(r['offered_mpps']) or 0, num(r['forwarded_mpps']) or 0
        sent, got = num(r.get('req_sent')) or 0, num(r.get('resp_matched')) or 0
        rate = num(r['target_mpps'])
        # the seconds in which the load was there (the port received at least half the rate), the first left out
        live = [i for i in range(min(len(rx), len(tx))) if rx[i] >= 0.5 * rate][1:-1]  # nor the last, which is cut
        series = [round(tx[i], 2) for i in live]
        late, foreign = last.get('SN late dropped', 0), last.get('SN foreign dropped', 0)
        fixed.append(dict(block=r['block'], case=case, label=LABEL[case], guard='off' if case.endswith('off') else 'on',
                          design='mu_sq' if case.startswith('musq') else 'sw-sq', work=r['work'],
                          work_label=A.W_LABEL[r['work']], rate=rate, rep=int(float(r['rep'] or 0)),
                          tag=r['tag'], offered=off, forwarded_steady=fwd,
                          matched_pct=100 * got / sent if sent else None, reorders=int(num(r['flow_reorders']) or 0),
                          tx_series=series, tx_min=min(series) if series else None,
                          tx_mean=sum(series) / len(series) if series else None,
                          pad_slots=last.get('Slots skipped', 0) - last.get('SN gap slots', 0),
                          gap_slots=last.get('SN gap slots', 0), late=late, rebases=last.get('SN rebases', 0),
                          skip_short=last.get('SN skip short', 0), tx_drops=last.get('TX drops', 0),
                          cpu=r['cpu_per_core'], stranded=int(num(r.get('stranded')) or 0) - late - foreign))
    # one row a point: the two runs side by side
    pts = defaultdict(list)
    for f in fixed:
        pts[(f['block'], f['design'], f['work'], f['rate'], f['guard'])].append(f)
    table = []
    for (blk, des, w, rate, g), rr in sorted(pts.items(), key=lambda x: (x[0][0], x[0][1], x[0][2] != 'w0', x[0][3], x[0][4] != 'on')):
        table.append(dict(block=blk, design=des, work=w, work_label=A.W_LABEL[w], rate=rate, guard=g, runs=len(rr),
                          forwarded=[round(x['tx_mean'], 2) if x['tx_mean'] is not None else None for x in rr],
                          matched_pct=[None if x['matched_pct'] is None else round(x['matched_pct'], 1) for x in rr],
                          tx_min=[x['tx_min'] for x in rr], reorders=[x['reorders'] for x in rr],
                          late=[x['late'] for x in rr], rebases=[x['rebases'] for x in rr],
                          gap_slots=[x['gap_slots'] for x in rr], pad_slots=[x['pad_slots'] for x in rr],
                          tx_drops=[x['tx_drops'] for x in rr], stranded=[x['stranded'] for x in rr],
                          cpu=[x['cpu'] for x in rr], series=[x['tx_series'] for x in rr]))
    res = dict(fixed=fixed, table=table, runs=len(runs), points=[], maxima=[])
    if os.path.exists(os.path.join(ROOT, 'points.csv')):
        m = A.analyse()
        res['points'] = m['points']
        for p in m['points']:
            f = F71.get((p['case'], p['work']))
            if not f:
                continue
            res['maxima'].append(dict(case=p['case'], label=LABEL[p['case']], work=p['work'], work_label=p['work_label'],
                                      mpps=p['max_mpps'], mpps_f71=f['mpps'], cyc=p['cyc_core'], cyc_f71=f['cyc'],
                                      busy=p['busy'], fails=p['first_fail'], order=p['order'],
                                      lock_ld=p.get('lock_ld_pkt'), lock_ld_f71=f['lock_ld'], rfo_hitm=p.get('rfo_hitm_pkt'),
                                      rfo_hitm_f71=f['rfo_hitm'], hitm_ld=p.get('hitm_ld_pkt'), hitm_ld_f71=f['hitm_ld'],
                                      **{f'st_{k}': p.get(f'st_{k}') for k in A.STAGES}))
    json.dump(res, open(os.path.join(ROOT, 'analysis.json'), 'w'), indent=1)
    return res


def main():
    res = analyse()
    print(f"analysis.json: {len(res['fixed'])} fixed-rate runs, {len(res['maxima'])} maxima, {res['runs']} runs")
    if '--print' not in sys.argv:
        return
    for t in res['table']:
        print(f"{t['block']} {t['design']:6s} {t['work_label']:8s} {t['rate']:6.2f} guard {t['guard']:3s} | TX mean "
              f"{t['forwarded']} lowest second {t['tx_min']} | matched % {t['matched_pct']} | reorders {t['reorders']} | "
              f"late {t['late']} rebases {t['rebases']} pads {t['pad_slots']} gaps {t['gap_slots']} stranded {t['stranded']}")
        if t['block'] == 'D' and t['rate'] >= 33:
            print(f"      second by second: {t['series'][0]}")
    f = lambda v, n=1: '-' if v is None else f'{v:.{n}f}'  # noqa: E731
    for m in res['maxima']:
        print(f"M {m['label']:22s} {m['work_label']:8s} {m['mpps']:6.2f} (f71 {m['mpps_f71']:.2f}) cyc {m['cyc']:.1f} "
              f"(f71 {m['cyc_f71']:.1f}) busy {m['busy']:.1f} {m['fails']} | lock_ld {f(m['lock_ld'], 3)} "
              f"(f71 {m['lock_ld_f71']:.3f}) rfo_hitm {f(m['rfo_hitm'], 3)} (f71 {m['rfo_hitm_f71']:.3f}) hitm_ld "
              f"{f(m['hitm_ld'], 3)} (f71 {m['hitm_ld_f71']:.3f}) | {m['order']}")


if __name__ == '__main__':
    main()
