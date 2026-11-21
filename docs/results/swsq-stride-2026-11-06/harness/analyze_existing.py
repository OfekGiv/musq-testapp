#!/usr/bin/env python3
"""Free analysis of the runs already made (no traffic): ../../musq2x2-work-2026-11-02 and
../../nf-transit-2026-11-05.

  B1     drops against ESP SN reorders per run: does a run reorder without a drop, and how much
         does one drop cost the order (mu_sq and stride; claims has no order check)
  SW     the software-shared SQ's counters per run at its plateau: doorbells rung and found busy,
         completion passes run and found busy, refused claims, NOP slots, per packet and as the
         lock-busy fractions, against the offered rate
  STR    packets stranded at the end of a run: what the app's TX queues accepted minus what the
         NIC sent (final rows of the DUT's stats CSV), per case

Writes existing-runs.csv (one row per run) and existing-summary.txt in the campaign directory.
"""
import csv
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from campaign import RESULTS, ROOT, SW, final_totals, parse_app  # noqa: E402

SOURCES = [('musq2x2-work-2026-11-02', 'runs-*.csv'), ('nf-transit-2026-11-05', 'runs-*.csv')]
CASES = ('musq2x2', 'swsq2x2', 'swsq2x2s', 'musq2x4', 'swsq2x4', 'swsq2x4s', 'musq2x8', 'swsq2x8', 'swsq2x8s', 'rss2',
         'rss2o', 'rss4', 'rss8', 'dist4', 'dist8')
COLS = ['campaign', 'case', 'work_or_nf', 'target_mpps', 'pass', 'limit', 'offered_mpps', 'forwarded_mpps',
        'refused_whole_run', 'rx_lost_whole_run', 'drops', 'sn_reorders', 'sn_reorder_pct', 'class', 'stranded',
        'pkts_per_db', 'db_busy_frac', 'comp_busy_frac', 'refused_claims_per_s', 'nops_per_s', 'tag']


def runs():
    import glob
    for camp, pat in SOURCES:
        for path in sorted(glob.glob(os.path.join(RESULTS, camp, pat))):
            with open(path) as f:
                for r in csv.DictReader(f):
                    if r.get('case') in CASES:
                        yield camp, r


def main():
    out = []
    for camp, r in runs():
        ccsv = os.path.join(RESULTS, camp, 'raw', f"dut_{r['tag']}.csv")
        row = dict(campaign=camp, case=r['case'], work_or_nf=r.get('work_ns', r.get('nf', '')),
                   target_mpps=r['target_mpps'], pass_=r['pass'], limit=r['limit'], offered_mpps=r['offered_mpps'],
                   forwarded_mpps=r['forwarded_mpps'], refused_whole_run=int(float(r['refused_whole_run'] or 0)),
                   rx_lost_whole_run=int(float(r['rx_lost_whole_run'] or 0)),
                   sn_reorders=int(float(r.get('sn_reorders') or 0)), tag=r['tag'])
        row['pass'] = row.pop('pass_')
        row['drops'] = row['refused_whole_run'] + max(0, row['rx_lost_whole_run'])
        d50 = float(r.get('d50_rx_total') or 0)
        row['sn_reorder_pct'] = 100 * row['sn_reorders'] / d50 if d50 else ''
        row['class'] = f"drops {'>0' if row['drops'] else '0'}, reorders {'>0' if row['sn_reorders'] else '0'}"
        if os.path.exists(ccsv):
            try:
                fin = final_totals(ccsv)
                row['stranded'] = fin['stranded']
                if r['case'].startswith('swsq'):
                    p = parse_app(ccsv)
                    rings = p['sw_db_rings_per_s'] + p['sw_db_busy_per_s']
                    comps = p['sw_comp_calls_per_s'] + p['sw_comp_busy_per_s']
                    row['pkts_per_db'] = p['forwarded_mpps'] * 1e6 / p['sw_db_rings_per_s'] if p['sw_db_rings_per_s'] else ''
                    row['db_busy_frac'] = p['sw_db_busy_per_s'] / rings if rings else ''
                    row['comp_busy_frac'] = p['sw_comp_busy_per_s'] / comps if comps else ''
                    row['refused_claims_per_s'] = p['sw_refused_per_s']
                    row['nops_per_s'] = p['sw_nops_per_s']
            except (OSError, ValueError, KeyError, ZeroDivisionError) as e:
                row['stranded'] = f'error: {e}'
        out.append(row)
    path = os.path.join(ROOT, 'existing-runs.csv')
    with open(path, 'w', newline='') as f:
        w = csv.DictWriter(f, COLS, extrasaction='ignore')
        w.writeheader()
        for row in out:
            w.writerow({k: round(v, 5) if isinstance(v, float) else v for k, v in row.items()})
    lines = [f'{len(out)} runs from {", ".join(c for c, _ in SOURCES)}', '']
    lines.append('B1: runs by (drops over the whole run, ESP SN reorders), cases with an order check')
    by = defaultdict(lambda: defaultdict(int))
    for row in out:
        if row['case'] in ('musq2x2', 'swsq2x2s', 'musq2x4', 'swsq2x4s', 'musq2x8', 'swsq2x8s', 'rss2o', 'dist4',
                           'dist8'):
            by[row['case']][row['class']] += 1
    for case in sorted(by):
        lines.append(f'  {case:9s} ' + ', '.join(f'{k}: {v}' for k, v in sorted(by[case].items())))
    anomalies = [r for r in out if r['class'] == 'drops 0, reorders >0' and r['case'] in by]
    lines.append(f'  reorders without a drop: {len(anomalies)} runs' +
                 (' (' + ', '.join(r['tag'] for r in anomalies[:8]) + ')' if anomalies else ''))
    for case in ('swsq2x2s', 'musq2x2'):
        fl = [r for r in out if r['case'] == case and r['drops'] and r['sn_reorders']]
        if fl:
            pct = sorted(float(r['sn_reorder_pct']) for r in fl if r['sn_reorder_pct'] != '')
            few = [r for r in fl if r['drops'] <= 100]
            lines.append(f'  {case}: {len(fl)} runs with drops and reorders; reordered share median '
                         f'{pct[len(pct) // 2]:.1f} % (range {pct[0]:.2f}-{pct[-1]:.1f} %); {len(few)} of them lost '
                         f'<= 100 packets, median share {sorted(float(r["sn_reorder_pct"]) for r in few)[len(few) // 2] if few else 0:.1f} %')
    lines += ['', 'STR: packets stranded at the end of the run (app TX accepted - NIC TX), per case']
    st = defaultdict(list)
    for row in out:
        if isinstance(row.get('stranded'), int):
            st[row['case']].append(row['stranded'])
    for case in sorted(st):
        v = st[case]
        nz = [x for x in v if x]
        lines.append(f'  {case:9s} {len(v):5d} runs, {len(nz):4d} with stranded != 0' +
                     (f', max {max(nz)}, min {min(nz)}' if nz else ''))
    lines += ['', 'SW: software-shared SQ counters at the plateau (mean over runs per case, passing runs)']
    for case in ('swsq2x2', 'swsq2x2s', 'swsq2x4', 'swsq2x4s', 'swsq2x8', 'swsq2x8s'):
        v = [r for r in out if r['case'] == case and r.get('db_busy_frac') not in (None, '') and r['pass'] == 'True']
        if v:
            m = lambda k: sum(float(r[k]) for r in v) / len(v)  # noqa: E731
            lines.append(f'  {case:9s} {len(v):4d} runs: {m("pkts_per_db"):7.1f} packets per doorbell, doorbell lock '
                         f'busy {100 * m("db_busy_frac"):5.1f} %, completion lock busy {100 * m("comp_busy_frac"):5.1f} %, '
                         f'refused claims {m("refused_claims_per_s"):.0f}/s, NOP slots {m("nops_per_s"):.0f}/s')
    text = '\n'.join(lines) + '\n'
    open(os.path.join(ROOT, 'existing-summary.txt'), 'w').write(text)
    print(text)


if __name__ == '__main__':
    main()
