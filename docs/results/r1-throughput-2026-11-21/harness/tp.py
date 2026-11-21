#!/usr/bin/env python3
"""Throughput with the drop-recovery mechanism (--sn-recovery, R1 eager), 2026-11-21.

Question: what does R1 cost at the maximum, and what does it change under overload, for mu_sq and stride sw-sq?

Cases (finding 35's harness, ../../swsq-stride-2026-11-06/harness/campaign.py, imported): musq2x2 and swsq2x2s, two
rings of 2 lanes, DUT lcores 20,22,24,26, main 18, MUSQ_BUILD=o3, --pkts-per-wqe 1 --rxd 1024 --txd 8192
--devargs mu_sq_comp_n=128 (mu_sq also --db-wqes 128), esp_rr --musq-groups 2 with the ESP header kept to the app
(R1 reads the SN); two NIC-ESP SAs from 1.1.1.1 and 1.1.1.2 (checked to land in different groups), 8 requester
lcores 2-16, --frame-size 162 on the wire (128 B at the application). Work fixed:0 (the rings limit) and fixed:100
(the cores limit). Each with R1 off and on (knob r1, which finding 35's dut_args ignore; dut_cmd is wrapped here).

Per point: a strict search (finding 35's strict(): start at finding 35's max, ladder 4 x resolution, bisect,
3 of 3 confirm), then the overload ladder 0.9 1.0 1.05 1.1 1.2 1.35 1.5 x the point's own max, 2 runs each
(rates above the generator's 110 Mpps skipped). A fresh DUT every run.

Verdict (the test-request template's defaults, not finding 35's whole-run rule): a run fails on TX refusals, RX
misses or NIC buffer discards in the steady 1 s windows (offered >= 98 % of the top, first and last dropped), or on
GEN (offered < 98 % of the target). Order, stranded and whole-run losses are recorded, not gates. In the strict
search a failed run is rerun once ("isolated failure: report it, rerun once"); the failed row stays in the CSV.

  tp.py dry | preflight | smoke | run
"""
import argparse
import csv
import os
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO = '/homes/ofekdg/musq-testapp'
sys.path.insert(0, os.path.join(REPO, 'docs/results/swsq-stride-2026-11-06/harness'))
import campaign as X  # noqa: E402

X.ROOT = ROOT
X.RAW = os.path.join(ROOT, 'raw')
X.STATE = os.path.join(ROOT, 'state.json')
X.RESETS = os.path.join(ROOT, 'fw-resets.log')

CASES = ['musq2x2', 'swsq2x2s']
WORKS = ['fixed:0', 'fixed:100']
R1S = ['off', 'on']
FRAME = 162
START = {('musq2x2', 'fixed:0'): 74.0, ('swsq2x2s', 'fixed:0'): 73.0,
         ('musq2x2', 'fixed:100'): 22.5, ('swsq2x2s', 'fixed:100'): 21.25}  # finding 35's maxima
LADDER = [0.9, 1.0, 1.05, 1.1, 1.2, 1.35, 1.5]
GEN_CAP = 110.0
LANE = ('rx_packets', 'tx_packets', 'tx_drops', 'tx_skips', 'skip_fail', 'sn_gap_slots', 'sn_late', 'sn_foreign',
        'sn_rebase', 'sn_skip_short')
EXTRA_COLS = ['verdict', 'verdict_limit', 'steady_windows', 'steady_refused', 'steady_rx_missed', 'steady_nic_discards',
              'isolated_rerun', 'r1', 'nic_rx_multicast', 'nic_tx_multicast'] + [f'tot_{k}' for k in LANE]
COLS = EXTRA_COLS + X.COLS
IN_STRICT = [False]

_dut_cmd = X.dut_cmd
X.dut_cmd = lambda c, csv_path, work='fixed:0', knob=None: _dut_cmd(c, csv_path, work, knob) + (
    ' --sn-recovery on' if (knob or {}).get('r1') == 'on' else '')
X.COLS = COLS  # strict() and fixed() write runs-<block>.csv with these columns


def steady(csv_path):
    """The template's steady windows (as ../../swsq-lockfix-2026-11-16/harness/lockstress.py steady())."""
    win, secs = defaultdict(dict), {}
    with open(csv_path) as f:
        for x in csv.reader(f):
            if len(x) != 11 or x[4] != '0':
                continue
            w = int(x[1])
            secs[w] = float(x[3])
            win[w][(x[5], x[6], x[7])] = int(x[9])
    off = {w: win[w].get(('summary', 'port0', 'offered_pps'), 0) / secs[w] for w in win}
    top = max(off.values()) if off else 0
    plat = [w for w in sorted(win) if top and off[w] >= 0.98 * top]
    plat = plat[1:-1] if len(plat) >= 4 else plat
    return dict(steady_windows=len(plat),
                steady_rx_missed=sum(win[w].get(('port', 'port0', 'rx_missed'), 0) for w in plat),
                steady_nic_discards=sum(win[w].get(('summary', 'port0', 'nic_discards'), 0) for w in plat),
                steady_refused=sum(v for w in plat for (sc, _, m), v in win[w].items()
                                   if sc == 'core' and m == 'tx_drops'))


def finals(csv_path):
    tot, mc = defaultdict(int), {'rx_multicast_packets': 0, 'tx_multicast_packets': 0}
    with open(csv_path) as f:
        for x in csv.reader(f):
            if len(x) != 11 or x[4] != '1':
                continue
            if x[5] == 'core' and x[7] in LANE:
                tot[x[7]] += int(x[8])
            elif x[5] == 'xstat' and x[7] in mc:
                mc[x[7]] = int(x[8])
    return tot, mc


_run_one = X.run_one


def run_one(block, name, target, tag, **kw):
    row = _run_one(block, name, target, tag, **kw)
    ccsv = os.path.join(X.RAW, f'dut_{tag}.csv')
    st = steady(ccsv)
    fails = []
    if st['steady_refused']:
        fails.append('TX')
    if st['steady_rx_missed'] or st['steady_nic_discards']:
        fails.append('RX')
    if row['offered_mpps'] < 0.98 * target:
        fails.append('GEN')
    tot, mc = finals(ccsv)
    row.update(st, verdict=not fails, verdict_limit='+'.join(fails), r1=(kw.get('knob') or {}).get('r1', 'off'),
               nic_rx_multicast=mc['rx_multicast_packets'], nic_tx_multicast=mc['tx_multicast_packets'],
               isolated_rerun='', **{f'tot_{k}': tot.get(k, 0) for k in LANE})
    row['finding35_pass'], row['finding35_limit'] = row['pass'], row['limit']
    row['pass'] = not fails  # strict() searches on the template's verdict
    X.log(f"    {tag}: template verdict {'PASS' if not fails else 'FAIL ' + row['verdict_limit']} (steady refused "
          f"{st['steady_refused']}, missed {st['steady_rx_missed']}, discards {st['steady_nic_discards']}) | finding 35 "
          f"rule {row['finding35_limit'] or 'pass'} | R1 gap {tot.get('sn_gap_slots', 0)} skips {tot.get('tx_skips', 0)} "
          f"late {tot.get('sn_late', 0)} foreign {tot.get('sn_foreign', 0)}")
    if fails and IN_STRICT[0] and not tag.endswith('b'):
        # isolated failure: keep the failed row, rerun once; the rerun's row stands for the rate
        row['phase'] = 'failed-then-rerun'
        X.append(os.path.join(ROOT, f'runs-{block}.csv'), COLS, row)
        X.log(f'    {tag}: failed, rerun once')
        again = run_one(block, name, target, tag + 'b', **kw)
        again['isolated_rerun'] = 'rerun of ' + tag
        return again
    return row


X.run_one = run_one
COLS += ['finding35_pass', 'finding35_limit']
X.COLS = COLS


def knob(r1):
    return {'r1': r1}


def points():
    for work in WORKS:
        for case in CASES:
            for r1 in R1S:
                yield case, work, r1


def block_tp():
    pts = {}
    for case, work, r1 in points():
        IN_STRICT[0] = True
        try:
            pts[(case, work, r1)] = X.strict('TP', case, START[(case, work)], work=work, knob=knob(r1), frame=FRAME)
        finally:
            IN_STRICT[0] = False
    for rep in (1, 2):
        for case, work, r1 in points():
            m = float(pts[(case, work, r1)]['max_mpps'])
            for f in LADDER:
                rate = round(m * f, 2)
                if rate > GEN_CAP:
                    continue
                X.fixed('TPL', case, rate, f"TPL_{case}_{X.label(work)}_r1{r1}_x{f:g}_{rep}", work=work,
                        knob=knob(r1), frame=FRAME)


def smoke():
    """One run per design with R1 on, 0 ns, 40 Mpps: no loss, no reorder, nothing stranded, R1 idle."""
    bad = []
    for case in CASES:
        tag = f'SMOKE_{case}_r1on'
        if tag in X.done_tags('SMOKE'):
            continue
        row = X.fixed('SMOKE', case, 40.0, tag, work='fixed:0', knob=knob('on'), frame=FRAME)
        why = []
        if not row['verdict']:
            why.append(row['verdict_limit'])
        if int(row['sn_reorders'] or 0):
            why.append(f"reorders {row['sn_reorders']}")
        if int(row['stranded'] or 0) > 0 or int(row['stranded'] or 0) < -X.STRAY:
            why.append(f"stranded {row['stranded']}")
        for k in ('sn_gap_slots', 'sn_late', 'sn_foreign', 'sn_rebase'):
            if row[f'tot_{k}']:
                why.append(f"{k} {row[f'tot_{k}']}")
        X.log(f"SMOKE {case}: {'PASS' if not why else 'FAIL ' + '; '.join(why)}")
        if why:
            bad.append(case)
    return bad


def dry():
    bad = 0
    for case, work, r1 in points():
        cmd = X.dut_cmd(X.CASES[case], os.devnull, work, knob(r1))
        r = X.on(None, f'cd {REPO} && {cmd} --dry-run')
        ok = r.returncode == 0 and 'error' not in (r.stdout + r.stderr).lower()
        bad += not ok
        line = next((ln for ln in r.stdout.splitlines() if 'sn_recovery=' in ln), '(sn_recovery off)').strip()
        print(f"{'ok ' if ok else 'BAD'} {case} {work} r1 {r1}: {cmd}\n      {line}")
        if not ok:
            print('    ' + (r.stderr.strip() or r.stdout.strip())[-400:])
    cmd = X.req_cmd(X.CASES['musq2x2'], 74.0, FRAME, ','.join(X.FLOW_IPS))
    r = X.on(X.REQ, cmd + ' --dry-run')
    bad += r.returncode != 0
    print(f"{'ok ' if r.returncode == 0 else 'BAD'} {X.REQ} requester: {cmd}")
    for ln in r.stdout.splitlines():
        if 'esp_encap' in ln or 'rps/lcore' in ln:
            print('      ' + ln.strip())
    return bad


def preflight():
    probs = [p for p in X.setup_problems() if 'build-nodoca-ppw1-o3' not in p]
    probs += X.host_problems(None, X.DUT, [18, 20, 22, 24, 26], True) + \
        X.host_problems(X.REQ, X.REQ, [0] + X.REQ_LCORES, False)
    for p in probs:
        print('problem: ' + p)
    return probs


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', choices=['dry', 'preflight', 'smoke', 'run'])
    a = ap.parse_args()
    os.makedirs(X.RAW, exist_ok=True)
    if a.mode == 'dry':
        return 1 if dry() else 0
    if preflight():
        return 1
    if a.mode == 'preflight':
        return 0
    X.sqn['reset'] = True  # gated (X.reset_allowed): only when the SQN guard needs it, no VF, michlpd idle
    X.init_sqns()
    X.log(f"tp {a.mode}: highest SQN since boot/reset {X.sqn['max'] and hex(X.sqn['max'])}")
    try:
        if a.mode == 'smoke':
            return 1 if smoke() else 0
        X.run_blocks(['TP'])
    except (X.BlockStop, X.Fatal) as e:
        X.log(f'STOPPED: {e}')
        return 2
    return 0


X.BLOCKS['TP'] = block_tp

if __name__ == '__main__':
    sys.exit(main())
