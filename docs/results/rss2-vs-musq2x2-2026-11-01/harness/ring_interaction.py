#!/usr/bin/env python3
"""How much one mu_sq ring costs the other, from the lane-epoch logs of the ri_2x2 runs.

ri_2x2 = 2 rings x 2 lanes (--musq-groups 2, --txd 8192); the requester offers ring 0 a
fixed RING0 Mpps (more than one ring forwards alone, so ring 0 stays full) and ring 1 the
rest of the target rate. Per run, over the steady window (ring 0 receiving, first and
last second dropped), from the per-lane 100 us records:

  ring0/ring1 Mpps    packets the ring's lanes posted (tx_pkts), = packets sent
  ringN full %        epochs in which the ring held at least wqe_s - 512 WQEBBs (a lane
                      frees 2 x 128 ring WQEBBs per CQE, so a full ring shows 0..511 free)
  ring1 occ           ring-1 WQEBBs posted and not yet seen completed (8192 - wqe_free),
                      mean and 99th percentile, in packets (1 WQEBB per packet)
  r / slope           per-epoch coupling of the two rings: Pearson r and the
                      least-squares slope d(ring 0 rate) / d(ring 1 rate), at 100 us and
                      at 1 ms (10 epochs summed). A slope near the across-run cost means
                      the rings take the capacity from each other instant by instant;
                      a slope near 0 means ring 0's rate does not follow ring 1's
                      short-term rate. The requester paces ring 1 evenly, so its rate
                      hardly varies inside a run (ring1_sd_*, about 0.02 Mpps at 1 ms)
                      and these two columns cannot tell the two cases apart.

Writes ring-interaction.csv next to runs.csv and prints the table.
Usage: ring_interaction.py [--cases ri_2x2,ri_2x2_db16,ri_2x2_db512] [--ring0 50]
"""
import argparse
import csv
import glob
import os
import re

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LANE_EPOCH = os.path.join(ROOT, 'lane-epoch')
OUT = os.path.join(ROOT, 'ring-interaction.csv')
COLS = ['lane', 'epoch', 't_us', 'wqe_free', 'rx_pkts', 'tx_pkts', 'tx_drops', 'busy_pct', 'doorbells', 'group']


def header(path):
    with open(path) as f:
        return dict(kv.split('=') for kv in f.readline()[1:].split())


def analyse(path, ring0_offered, rate):
    h = header(path)
    wqe_s = int(h['wqe_s'])
    df = pd.read_csv(path, skiprows=1, usecols=COLS)
    lanes = sorted(df.lane.unique())
    per = {l: df[df.lane == l].sort_values('epoch').reset_index(drop=True) for l in lanes}
    n = min(len(p) for p in per.values())
    per = {l: p.iloc[:n] for l, p in per.items()}
    t = per[0].t_us.to_numpy()
    dt = np.diff(t)
    group = {l: int(per[l].group.iloc[0]) for l in lanes}
    rings = sorted(set(group.values()))

    def ring_delta(col, g):
        return sum(np.diff(per[l][col].to_numpy()) for l in lanes if group[l] == g)

    rx0 = ring_delta('rx_pkts', rings[0])
    active = np.nonzero(rx0 > 0)[0]
    lo = np.searchsorted(t[1:], t[1:][active[0]] + 1e6)
    hi = np.searchsorted(t[1:], t[1:][active[-1]] - 1e6)
    win = slice(lo, hi)
    span = (t[1:][hi - 1] - t[1:][lo]) + dt[lo]

    tx = {g: ring_delta('tx_pkts', g)[win] for g in rings}
    rate_e = {g: tx[g] / dt[win] for g in rings}   # Mpps per epoch (packets per us)
    res = dict(file=os.path.basename(path), rate=rate, ring1_offered=round(rate - ring0_offered, 3),
               window_s=round(span / 1e6, 2))
    for g in rings:
        res[f'ring{g}_mpps'] = round(tx[g].sum() / span, 3)
        res[f'ring{g}_refused_mpps'] = round(ring_delta('tx_drops', g)[win].sum() / span, 3)
        res[f'ring{g}_db_per_us'] = round(ring_delta('doorbells', g)[win].sum() / span, 4)
        free = np.vstack([per[l].wqe_free.to_numpy()[1:][win] for l in lanes if group[l] == g])
        occ = wqe_s - free.min(axis=0)
        res[f'ring{g}_full_pct'] = round(100 * np.mean(occ >= wqe_s - 512), 2)
        res[f'ring{g}_occ_mean'] = round(float(occ.mean()), 1)
        res[f'ring{g}_occ_p99'] = round(float(np.percentile(occ, 99)), 1)
        res[f'ring{g}_busy_pct'] = round(float(np.mean([per[l].busy_pct.to_numpy()[1:][win].mean()
                                                        for l in lanes if group[l] == g])), 1)
    res['total_mpps'] = round(sum(res[f'ring{g}_mpps'] for g in rings), 3)
    if len(rings) == 2:
        for name, k in (('100us', 1), ('1ms', 10)):
            m = len(rate_e[rings[0]]) // k * k
            if m < 3 * k:
                continue
            x = rate_e[rings[1]][:m].reshape(-1, k).mean(axis=1)
            y = rate_e[rings[0]][:m].reshape(-1, k).mean(axis=1)
            if x.std() == 0 or y.std() == 0:
                res[f'r_{name}'], res[f'slope_{name}'] = '', ''
                continue
            res[f'r_{name}'] = round(float(np.corrcoef(x, y)[0, 1]), 3)
            res[f'slope_{name}'] = round(float(np.polyfit(x, y, 1)[0]), 3)
            res[f'ring1_sd_{name}'] = round(float(x.std()), 3)
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--cases', default='ri_2x2,ri_2x2_db16,ri_2x2_db512', help='comma separated')
    ap.add_argument('--ring0', type=float, default=50, help='Mpps offered to ring 0 in those cases')
    a = ap.parse_args()
    rows = []
    for case in a.cases.split(','):
        for path in glob.glob(os.path.join(LANE_EPOCH, f'lane_{case}_r*.csv')):
            m = re.search(r'_r([0-9.]+)_(\d+)\.csv$', path)
            r = dict(case=case, **analyse(path, a.ring0, float(m.group(1))))
            r['rep'] = int(m.group(2))
            rows.append(r)
    rows.sort(key=lambda r: (r['case'], r['rate'], r['rep']))
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open(OUT, 'w', newline='') as f:
        w = csv.DictWriter(f, keys)
        w.writeheader()
        w.writerows(rows)
    show = ['case', 'rate', 'rep', 'ring1_offered', 'ring0_mpps', 'ring1_mpps', 'total_mpps', 'ring0_refused_mpps',
            'ring0_full_pct', 'ring1_occ_mean', 'ring1_occ_p99', 'ring1_full_pct', 'r_100us', 'slope_100us',
            'r_1ms', 'slope_1ms']
    print(' '.join(f'{k:>10.10}' for k in show))
    for r in rows:
        print(' '.join(f'{str(r.get(k, "")):>10.10}' for k in show))
    print(f'wrote {OUT}')


if __name__ == '__main__':
    main()
