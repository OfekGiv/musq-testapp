#!/usr/bin/env python3
"""Experiment E2 of the elastic plan, 2026-11-21: one core driving a whole mu_sq ring of L lanes.

Question: what does a core pay per packet for posting to 2, 4 or 8 lanes itself, and where does it stop? The
elastic layout keeps a ring's L lanes fixed and lets 1..L cores serve them, so one core on L lanes is its smallest
step. Finding 11 measured L = 2 (97-100 cycles a packet at 24 Mpps, 256 B, -O2).

Cases, all on DUT lcore 20, main 18, MUSQ_BUILD=o3, --pkts-per-wqe 1 --rxd 1024, work fixed:0:
  musq1c2 / musq1c4 / musq1c8   --doca-mode esp_rr --musq-groups 1 --tx-lanes L --txd 4096*L
                                --devargs mu_sq_comp_n=128 --db-wqes 128: one RX queue, the core deals the packets
                                to its L TX queues in turn (README "One core, two lanes", the application's way)
  rss1                          --doca-mode none --musq-group 0 --txd 8192 --rx-burst 64 --tx-burst 64: one plain
                                core, the reference (plain UDP, as the template's rule for rss)
The elastic loop will also poll L RX queues; this binary cannot (one RX queue per lcore in a DOCA mode), so E2
measures the TX side of a multi-lane core only.

Traffic: the mu_sq cases get one NIC-ESP SA from 1.1.1.1 (8 requester lcores share it), --frame-size 162 on the
wire, ESP kept to the app; rss1 gets plain UDP at 128 B.

Load: step-up from 12 Mpps by 2, two runs a rate, until both runs at a rate fail, cap 40. A fresh DUT every run.
Verdict: the template's defaults (TX refusals, RX misses, NIC discards in the steady windows; GEN).

  e2.py dry | plan | preflight | smoke | run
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

LANES = (2, 4, 8)
START, STEP, CAP = 12.0, 2.0, 40.0
EXTRA_COLS = ['lanes', 'verdict', 'verdict_limit', 'steady_windows', 'steady_refused', 'steady_rx_missed',
              'steady_nic_discards']
COLS = EXTRA_COLS + X.COLS


def one_core(kind, lanes):
    """A case of one worker lcore, in the shape campaign.mk() gives."""
    musq = kind == 'musq'
    return dict(name=f'musq1c{lanes}' if musq else 'rss1', kind=kind, G=1 if musq else 0, N=lanes, n=1, lcores=[20],
                main=18, plain=not musq, steer=False, ips=[X.FLOW_IPS[0]], rtt=False, doca=musq,
                traffic='hw' if musq else 'udp', order='report' if musq else 'none',
                build='build-ppw1-o3' if musq else 'build-nodoca-ppw1-o3', txd=4096 * lanes if musq else 8192,
                burst=None if musq else 64, tx_mode=None, probe=0, tx_lanes=lanes if musq else 0)


for _c in [one_core('musq', n) for n in LANES] + [one_core('rss', 1)]:
    X.CASES[_c['name']] = _c
CASES = [f'musq1c{n}' for n in LANES] + ['rss1']

_dut_cmd = X.dut_cmd
X.dut_cmd = lambda c, csv_path, work='fixed:0', knob=None: _dut_cmd(c, csv_path, work, knob) + (
    f" --tx-lanes {c['tx_lanes']}" if c.get('tx_lanes') else '')
X.COLS = COLS


def frame_of(case):
    return 162 if X.CASES[case]['doca'] else 128


def steady(csv_path):
    """The template's steady windows: offered >= 98 % of the top, first and last dropped."""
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


_run_one = X.run_one


def run_one(block, name, target, tag, **kw):
    row = _run_one(block, name, target, tag, **kw)
    st = steady(os.path.join(X.RAW, f'dut_{tag}.csv'))
    fails = []
    if st['steady_refused']:
        fails.append('TX')
    if st['steady_rx_missed'] or st['steady_nic_discards']:
        fails.append('RX')
    if row['offered_mpps'] < 0.98 * target:
        fails.append('GEN')
    row.update(st, verdict=not fails, verdict_limit='+'.join(fails), lanes=X.CASES[name].get('tx_lanes') or 1)
    X.log(f"    {tag}: forwarded {row['forwarded_mpps']:.2f} of {row['offered_mpps']:.2f} Mpps, "
          f"{'PASS' if not fails else 'FAIL ' + row['verdict_limit']}, CPU {row['cpu_max']:.0f} %, "
          f"{row['cyc_per_pkt']:.0f} cycles a packet, reorders {row['sn_reorders']}, stranded {row['stranded']}")
    return row


X.run_one = run_one


def tag_of(case, rate, rep):
    return f'E2_{case}_{rate:g}_{rep}'


def block_e2():
    """All cases at one rate, then the next; a case leaves once both its runs at a rate failed."""
    live = list(CASES)
    rate = START
    while live and rate <= CAP:
        for case in list(live):
            rows = []
            for rep in (1, 2):
                tag = tag_of(case, rate, rep)
                row = X.fixed('E2', case, rate, tag, work='fixed:0', frame=frame_of(case))
                if row is None:  # done in an earlier invocation
                    row = next(r for r in X.rows_of(os.path.join(ROOT, 'runs-E2.csv')) if r['tag'] == tag)
                rows.append(str(row['verdict']) == 'True')
            if not any(rows):
                X.log(f'E2 {case}: both runs at {rate:g} Mpps failed, done')
                live.remove(case)
        rate += STEP


def smoke():
    """One run per case at 8 Mpps: the template verdict passes; the mu_sq cases are in order with nothing stranded."""
    bad = []
    for case in CASES:
        tag = f'SMOKE_{case}'
        if tag in X.done_tags('SMOKE'):
            continue
        row = X.fixed('SMOKE', case, 8.0, tag, work='fixed:0', frame=frame_of(case))
        why = []
        if not row['verdict']:
            why.append(row['verdict_limit'])
        if X.CASES[case]['doca']:
            if int(row['sn_reorders'] or 0):
                why.append(f"reorders {row['sn_reorders']}")
            if int(row['stranded'] or 0) > 0 or int(row['stranded'] or 0) < -X.STRAY:
                why.append(f"stranded {row['stranded']}")
        X.log(f"SMOKE {case}: {'PASS' if not why else 'FAIL ' + '; '.join(why)}")
        if why:
            bad.append(case)
    return bad


def dry():
    bad = 0
    for case in CASES:
        c = X.CASES[case]
        cmd = X.dut_cmd(c, os.devnull, 'fixed:0', None)
        r = X.on(None, f'cd {REPO} && {cmd} --dry-run')
        ok = r.returncode == 0 and 'error' not in (r.stdout + r.stderr).lower()
        bad += not ok
        print(f"{'ok ' if ok else 'BAD'} {case}: {cmd}")
        for ln in r.stdout.splitlines():
            if 'musq_group=' in ln or 'tx_lanes' in ln or 'rx_queues' in ln:
                print('      ' + ln.strip()[:230])
        if not ok:
            print('    ' + (r.stderr.strip() or r.stdout.strip())[-400:])
        q = X.req_cmd(c, START, frame_of(case), ','.join(c['ips']))
        r = X.on(X.REQ, q + ' --dry-run')
        bad += r.returncode != 0
        print(f"{'ok ' if r.returncode == 0 else 'BAD'}   requester at {START:g} Mpps: {q}")
        for ln in r.stdout.splitlines():
            if 'esp_encap' in ln or 'rps/lcore' in ln:
                print('      ' + ln.strip()[:230])
    return bad


def preflight():
    probs = X.setup_problems()
    probs += X.host_problems(None, X.DUT, [18, 20], True) + X.host_problems(X.REQ, X.REQ, [0] + X.REQ_LCORES, False)
    for p in probs:
        print('problem: ' + p)
    return probs


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', choices=['dry', 'plan', 'preflight', 'smoke', 'run'])
    a = ap.parse_args()
    os.makedirs(X.RAW, exist_ok=True)
    if a.mode == 'plan':
        n = int((CAP - START) / STEP) + 1
        print(f'{len(CASES)} cases, rates {START:g}..{CAP:g} by {STEP:g} Mpps, 2 runs a rate: at most '
              f'{len(CASES) * n * 2} runs; a case stops once both runs at a rate fail')
        return 0
    if a.mode == 'dry':
        return 1 if dry() else 0
    if preflight():
        return 1
    if a.mode == 'preflight':
        return 0
    X.sqn['reset'] = True  # gated (X.reset_allowed): only when the SQN guard needs it, no VF, michlpd idle
    X.init_sqns()
    X.log(f"e2 {a.mode}: highest SQN since boot/reset {X.sqn['max'] and hex(X.sqn['max'])}")
    try:
        if a.mode == 'smoke':
            return 1 if smoke() else 0
        X.run_blocks(['E2'])
    except (X.BlockStop, X.Fatal) as e:
        X.log(f'STOPPED: {e}')
        return 2
    return 0


X.BLOCKS['E2'] = block_e2

if __name__ == '__main__':
    sys.exit(main())
