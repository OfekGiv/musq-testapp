#!/usr/bin/env python3
"""Offline re-judge of the old sweeps under one verdict (action item C3), from the per-second DUT logs.

  rejudge_all.py            writes runs.csv (one row per run) and groups.csv (one row per case) next to this file

For every run of the campaigns below that kept its DUT log (raw/dut_<tag>.csv, from 2026-10-31 on), two uniform
verdicts are computed from the log alone, whatever rule the campaign used:
  S (steady)  the windows where the offered rate is at least 98 % of its top (the first and last dropped when there
              are 4 or more) show no TX refusal (core tx_drops), no RX miss (port rx_missed, rx_nombuf) and no NIC
              buffer discard (summary nic_discards); the offered rate reaches 98 % of the target (else GEN: the
              generator, not the DUT, stopped the run).
  W (whole)   S, and over the whole run, start of traffic included, nothing refused and at most STRAY frames missed
              or discarded.
A case's maximum under a verdict is the highest target rate at which every run of the case passes; the campaign's
own verdict (its `pass` column) is aggregated the same way, so the difference between the columns is the effect of
the rule alone. The maxima are not the published numbers: those also depend on each search's stopping rule.
"""
import csv
import glob
import os
import re
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.normpath(os.path.join(HERE, '..', '..', 'results'))
CAMPAIGNS = {  # campaign directory: the findings it fed
    'queue-limits-2026-10-31': '22', 'rss2-vs-musq2x2-2026-11-01': '24-26', 'musq2x2-work-2026-11-02': '27-33',
    'nf-transit-2026-11-05': '34', 'swsq-stride-2026-11-06': '35', 'trace-nat-2026-11-07': '36',
    'elephant-sweep-2026-11-10': '37', 'heavy3-nat-2026-11-10': '37', 'heavy1-nat-2026-11-13': '38',
    'heavy1-nat-2x4-2026-11-14': '39', 'flows-nat-2026-11-14': '40', 'trace2sa-nat-2026-11-14': '41',
    'lb-flows-2026-11-14': '42', 'nat-fill-2026-11-15': '43', 'frame-size-2026-11-15': '44',
    'swsq-lock-2026-11-16': '45', 'swsq-lockfix-2026-11-16': '46',
}
SKIP_FILE = re.compile(r'before|as-run|aborted|calib|smoke|probe')
SKIP_PHASE = re.compile(r'^(smoke|probe|calib|ab)')
KEYS = ['test', 'block', 'case', 'pair', 'flows', 'nf', 'work', 'work_ns', 'knob', 'frame', 'sizes', 'miss_rate',
        'skip', 'kind', 'G', 'N', 'stride', 'txmode', 'burst', 'comp_n', 'per_src', 'duration']
STRAY = 2


def read_log(path):
    """Per-window deltas and final totals of the metrics the verdicts need."""
    win = defaultdict(lambda: defaultdict(int))
    final = defaultdict(int)
    with open(path) as f:
        for x in csv.reader(f):
            if len(x) != 11 or x[0] == 'timestamp_s':
                continue
            scope, metric = x[5], x[7]
            key = {('summary', 'offered_pps'): 'off', ('summary', 'nic_discards'): 'disc',
                   ('port', 'rx_missed'): 'miss', ('port', 'rx_nombuf'): 'miss',
                   ('core', 'tx_drops'): 'ref'}.get((scope, metric))
            if not key:
                continue
            if x[4] == '1':
                final[key] += int(float(x[8]))
            else:
                w = int(x[1])
                win[w][key] += int(float(x[9]))
                win[w]['secs'] = float(x[3])
    return win, final


def judge(path, target):
    win, final = read_log(path)
    if not win:
        return None
    off = {w: win[w]['off'] / win[w]['secs'] for w in win if win[w]['secs']}
    top = max(off.values()) if off else 0
    plat = [w for w in sorted(off) if top and off[w] >= 0.98 * top]
    plat = plat[1:-1] if len(plat) >= 4 else plat
    st = {k: sum(win[w][k] for w in plat) for k in ('ref', 'miss', 'disc')}
    offered = sum(off[w] for w in plat) / len(plat) / 1e6 if plat else 0
    whole = {k: final[k] if final else sum(win[w][k] for w in win) for k in ('ref', 'miss', 'disc')}
    s_fail = []
    if st['ref']:
        s_fail.append('TX')
    if st['miss'] or st['disc']:
        s_fail.append('RX')
    gen = offered < 0.98 * target
    if gen:
        s_fail.append('GEN')
    w_fail = list(s_fail)
    if whole['ref'] or whole['miss'] + whole['disc'] > STRAY:
        w_fail.append('START')
    return dict(windows=len(plat), offered_mpps=round(offered, 3), steady_refused=st['ref'], steady_missed=st['miss'],
                steady_discards=st['disc'], whole_refused=whole['ref'], whole_missed=whole['miss'],
                whole_discards=whole['disc'], S_pass=not s_fail, S_limit='+'.join(s_fail), W_pass=not w_fail,
                W_limit='+'.join(w_fail), gen_only=s_fail == ['GEN'])


def maximum(rows, col):
    """Highest target at which every run passes under `col`; how many runs there; failing targets below it."""
    by = defaultdict(list)
    for r in rows:
        by[r['target']].append(r[col])
    ok = [t for t, v in by.items() if all(v)]
    if not ok:
        return '', 0, 0
    m = max(ok)
    return m, len(by[m]), sum(1 for t, v in by.items() if t < m and not all(v))


def main():
    runs, groups = [], []
    for camp, finding in CAMPAIGNS.items():
        d = os.path.join(RES, camp)
        logs = {os.path.basename(p)[4:-4]: p for p in glob.glob(os.path.join(d, 'raw', '**', 'dut_*.csv'), recursive=True)}
        seen = set()
        for f in sorted(glob.glob(os.path.join(d, 'runs*.csv'))):
            name = os.path.basename(f)[:-4]
            if SKIP_FILE.search(name):
                continue
            for r in csv.DictReader(open(f)):
                tag = r.get('tag', '')
                if not tag or tag in seen or SKIP_PHASE.search(r.get('phase') or ''):
                    continue
                seen.add(tag)
                try:
                    target = float(r['target_mpps'])
                except (KeyError, ValueError):
                    continue
                if tag not in logs:
                    continue
                j = judge(logs[tag], target)
                if not j:
                    continue
                key = ';'.join([name] + [f'{k}={r[k]}' for k in KEYS if r.get(k) not in (None, '')])
                runs.append(dict(campaign=camp, finding=finding, group=key, tag=tag, target=target,
                                 own_pass=r.get('pass') == 'True', own_limit=r.get('limit', ''), **j))
    by = defaultdict(list)
    for r in runs:
        by[(r['campaign'], r['finding'], r['group'])].append(r)
    for (camp, finding, key), rs in sorted(by.items()):
        o, no, lo = maximum(rs, 'own_pass')
        s, ns, ls = maximum(rs, 'S_pass')
        w, nw, lw = maximum(rs, 'W_pass')
        gen = any(r['gen_only'] for r in rs if s == '' or r['target'] > s)
        groups.append(dict(campaign=camp, finding=finding, group=key, runs=len(rs), own_max=o, own_n=no,
                           S_max=s, S_n=ns, S_lower_fails=ls, W_max=w, W_n=nw, W_lower_fails=lw,
                           gen_bound_above_S=gen))
    for name, rows in (('runs.csv', runs), ('groups.csv', groups)):
        with open(os.path.join(HERE, name), 'w', newline='') as f:
            wr = csv.DictWriter(f, list(rows[0]))
            wr.writeheader()
            wr.writerows(rows)
    print(f'{len(runs)} runs in {len(groups)} cases')


if __name__ == '__main__':
    main()
