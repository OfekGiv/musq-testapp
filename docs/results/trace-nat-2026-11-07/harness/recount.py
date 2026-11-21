#!/usr/bin/env python3
"""Re-derive the campaign's CSVs from the raw requester logs (2026-11-08).

campaign.py as run matched report rows by prefix, so 'Flow reorders' took the 'Flow reorders >= 3' row: every
flow_reorders value (and the ORDER verdict, more than ten per million) counted only the reorders 3 or more back.
This script:
  - keeps the files as run (runs-<B>-as-run.csv, points-<B>-as-run.csv),
  - re-reads each run's raw/req_<tag>.log with an exact row match: flow_reorders, flow_reorders3, flow_max_back,
    flow_gaps, flow_reorder_pct and the new flow_reorder_ppm,
  - makes order a measured value, not a verdict: limit = the as-run limit without ORDER (TX, RX, DROP, GEN, LOST),
    limit_as_run keeps the original, order_10ppm says whether the corrected count is above ten per million,
  - replays each strict search (campaign.strict) on the recorded runs with the new verdicts. Where the replay asks for
    a rate that was never run (the 4- and 8-lane searches went down on ORDER and never probed the loss edge), it stops:
    max_mpps is then the highest rate it had passed, search_complete = False."""
import csv
import os
import re
import shutil
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RAW = os.path.join(ROOT, 'raw')
sys.path.insert(0, HERE)


def req_rows(text, names):
    out = {}
    for name in names:
        rr = [ln for ln in text.splitlines() if '|' in ln and ln.split('|')[0].strip() == name]
        if not rr:
            continue
        vals = [int(re.match(r'\s*([\d,]+)', c)[1].replace(',', '')) for c in rr[-1].split('|')[1:]
                if re.match(r'\s*[\d,]+', c)]
        out[name] = max(vals) if name == 'Flow max back' else sum(vals)
    return out


def resolution(rate):
    return 0.5 if rate >= 40 else 0.25 if rate >= 20 else 0.1


def snap(rate, res):
    import math
    return round(math.floor(rate / res + 1e-9) * res, 2)


def replay(runs, start):
    """campaign.strict() on recorded runs; at(rate) consumes them in recorded order."""
    pool = defaultdict(list)
    for r in runs:
        pool[round(float(r['target_mpps']), 2)].append(r)
    used = defaultdict(int)
    results = defaultdict(list)

    class Missing(Exception):
        pass

    def at(rate):
        rate = round(rate, 2)
        if used[rate] >= len(pool[rate]):
            raise Missing(rate)
        r = pool[rate][used[rate]]
        used[rate] += 1
        results[rate].append(r)
        return r['pass'] == 'True'

    res = resolution(start)
    start = snap(start, res)
    step = 4 * res
    lo = hi = None
    complete = True
    try:
        rate = start
        if at(rate):
            lo = rate
            while hi is None:
                rate = round(rate + step, 2)
                if at(rate):
                    lo = rate
                else:
                    hi = rate
        else:
            hi = rate
            while lo is None:
                rate = round(rate - step, 2)
                if at(rate):
                    lo = rate
                else:
                    hi = rate
        while hi - lo > res + 1e-9:
            mid = snap((lo + hi) / 2, res)
            if mid <= lo or mid >= hi:
                break
            if at(mid):
                lo = mid
            else:
                hi = mid
        while True:
            while len(results[lo]) < 3 and all(r['pass'] == 'True' for r in results[lo]):
                at(lo)
            if all(r['pass'] == 'True' for r in results[lo]):
                break
            hi = lo
            lo = round(lo - res, 2)
    except Missing:
        complete = False
    return lo, hi, complete, results, res, start


def main():
    for block in ('E1', 'E2', 'E3'):
        rp = os.path.join(ROOT, f'runs-{block}.csv')
        keep = os.path.join(ROOT, f'runs-{block}-as-run.csv')
        if not os.path.exists(keep):
            shutil.copy(rp, keep)
        with open(keep) as f:
            rows = list(csv.DictReader(f))
            cols = list(rows[0].keys())
        for c in ('flow_reorder_ppm', 'order_10ppm', 'limit_as_run'):
            if c not in cols:
                cols.append(c)
        changed = 0
        for r in rows:
            q = req_rows(open(os.path.join(RAW, f"req_{r['tag']}.log"), errors='replace').read(),
                         ('Flow reorders', 'Flow reorders >= 3', 'Flow max back', 'Flow gap pkts', 'Resp matched'))
            m = q.get('Resp matched', 0)
            r['limit_as_run'] = r['limit']
            r['flow_reorders'] = q.get('Flow reorders', 0)
            r['flow_reorders3'] = q.get('Flow reorders >= 3', 0)
            r['flow_max_back'] = q.get('Flow max back', 0)
            r['flow_gaps'] = q.get('Flow gap pkts', 0)
            r['flow_reorder_pct'] = round(100 * r['flow_reorders'] / m, 4) if m else 0
            r['flow_reorder_ppm'] = round(1e6 * r['flow_reorders'] / m, 2) if m else 0
            r['order_10ppm'] = r['flow_reorders'] > max(10, 10 * m // 1000000)
            lim = '+'.join(x for x in r['limit'].split('+') if x and x != 'ORDER')
            changed += lim != r['limit']
            r['limit'] = lim
            r['pass'] = str(not lim)
        with open(rp, 'w', newline='') as f:
            w = csv.DictWriter(f, cols)
            w.writeheader()
            w.writerows(rows)
        print(f'{block}: {len(rows)} runs re-read, {changed} verdicts lost ORDER')
        pp = os.path.join(ROOT, f'points-{block}.csv')
        if not os.path.exists(pp):
            continue
        pkeep = os.path.join(ROOT, f'points-{block}-as-run.csv')
        if not os.path.exists(pkeep):
            shutil.copy(pp, pkeep)
        with open(pkeep) as f:
            pts = list(csv.DictReader(f))
            pcols = list(pts[0].keys())
        for c in ('search_complete', 'reorder_ppm_at_max', 'max_as_run'):
            if c not in pcols:
                pcols.append(c)
        for p in pts:
            sr = [r for r in rows if r['case'] == p['case'] and r['sizes'] == p['sizes']
                  and r['phase'] in ('ladder', 'bisect', 'confirm')]
            lo, hi, complete, results, res, start = replay(sr, float(p['start_mpps']))
            p['max_as_run'] = p['max_mpps']
            p['search_complete'] = complete
            ok = [r for r in results.get(lo, []) if r['pass'] == 'True'] if lo is not None else []
            fail = next((r for r in results.get(hi, []) if r['pass'] != 'True'), None) if hi is not None else None
            mean = lambda k: sum(float(r[k]) for r in ok) / len(ok) if ok else ''  # noqa: E731
            p.update(max_mpps=lo if lo is not None else '', first_fail_mpps=hi if hi is not None else '',
                     first_fail_limit=fail['limit'] if fail else '', forwarded_mpps=mean('forwarded_mpps'),
                     cpu_avg=mean('cpu_avg'), cyc_per_pkt=mean('cyc_per_pkt'), rx_share_max=mean('rx_share_max'),
                     passing_runs_at_max=len(ok), reorder_ppm_at_max=mean('flow_reorder_ppm'),
                     generator_bound=bool(fail and 'GEN' in fail['limit']))
            print(f"  {p['point']:18s} as run {p['max_as_run']:>6} -> lossless {lo} (next {hi} {p['first_fail_limit']}), "
                  f"complete {complete}, {len(ok)} passing runs there, reorders {p['reorder_ppm_at_max'] and round(p['reorder_ppm_at_max'])} per million")
        with open(pp, 'w', newline='') as f:
            w = csv.DictWriter(f, pcols)
            w.writeheader()
            w.writerows(pts)


if __name__ == '__main__':
    main()
