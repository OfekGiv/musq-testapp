#!/usr/bin/env python3
"""The overload guard and the idle pad of --sn-recovery on the NIC, 2026-11-21.

Questions:
 1. Where the rings limit (0 ns), does --sn-guard-ms remove R1's collapse under overload (finding 47)?
 2. Where the cores limit (100 ns), does the guard stay quiet, and does --sn-idle-pad-us (R2) leave nothing
    stranded after an overload run, where R1 alone left up to 38 packets?
 3. Did the day's code change (snrec.hpp signatures, SnRec on its own cache lines) move the paths that should not
    have changed: recovery off, and recovery on without the two new options?

Cases: finding 47's, unchanged (../../swsq-stride-2026-11-06/harness/campaign.py, imported): musq2x2 and swsq2x2s,
two rings of 2 lanes, DUT lcores 20,22,24,26, main 18, MUSQ_BUILD=o3, --pkts-per-wqe 1 --rxd 1024 --txd 8192
--devargs mu_sq_comp_n=128 (mu_sq also --db-wqes 128), esp_rr --musq-groups 2, the ESP header kept to the app;
two NIC-ESP SAs from 1.1.1.1 and 1.1.1.2, 8 requester lcores, --frame-size 162 on the wire.

Variants (knob v):
  off    recovery off
  bare   --sn-recovery on                                   (finding 47's R1)
  new    --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300

Blocks, fixed rates, 2 runs each, a fresh DUT every run:
  G0  work fixed:0, base 65.5 Mpps (finding 47's 0 ns maximum of both designs):
        new  at 0.9 1.0 1.05 1.1 1.2 1.5 x the base
        off, bare at 0.9 1.05 1.2 x (the controls: bare must still collapse, off must not)
  C1  work fixed:100, base = finding 47's R1-on maximum (mu_sq 21.5, stride 20.25):
        bare, new at 1.0 1.2 1.5 x the base
        off at finding 47's R1-off maximum (22.5 / 21.25), for its cycles a packet

Verdict: the test-request template's defaults are recorded per run (TX refusals, RX misses, NIC discards in the
steady 1 s windows; GEN). No run is gated: overload runs fail them by design. What the write-up judges is in the
README.

  guard.py dry | preflight | smoke | run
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
FRAME = 162
GUARD_MS, PAD_US = 10, 300
VARIANT = {'off': '', 'bare': ' --sn-recovery on',
           'new': f' --sn-recovery on --sn-guard-ms {GUARD_MS} --sn-idle-pad-us {PAD_US}'}
G0_BASE = 65.5
G0 = {'new': [0.9, 1.0, 1.05, 1.1, 1.2, 1.5], 'off': [0.9, 1.05, 1.2], 'bare': [0.9, 1.05, 1.2]}
C1_BASE = {'musq2x2': 21.5, 'swsq2x2s': 20.25}       # finding 47, R1 on, 100 ns
C1_OFF = {'musq2x2': 22.5, 'swsq2x2s': 21.25}        # finding 47, R1 off, 100 ns
C1 = [1.0, 1.2, 1.5]
REPS = (1, 2)
LANE = ('rx_packets', 'tx_packets', 'tx_drops', 'tx_skips', 'skip_fail', 'sn_gap_slots', 'sn_late', 'sn_foreign',
        'sn_rebase', 'sn_skip_short', 'sn_guard', 'sn_guard_slots', 'sn_idle_pad')
EXTRA_COLS = ['variant', 'factor', 'verdict', 'verdict_limit', 'steady_windows', 'steady_refused', 'steady_rx_missed',
              'steady_nic_discards', 'nic_rx_multicast', 'nic_tx_multicast'] + [f'tot_{k}' for k in LANE]
COLS = EXTRA_COLS + X.COLS

_dut_cmd = X.dut_cmd
X.dut_cmd = lambda c, csv_path, work='fixed:0', knob=None: _dut_cmd(c, csv_path, work, knob) + VARIANT[
    (knob or {}).get('v', 'off')]
X.COLS = COLS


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


def finals(csv_path):
    """Whole-run totals of the lane counters, parsed by exact metric name."""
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
    k = kw.get('knob') or {}
    row.update(st, verdict=not fails, verdict_limit='+'.join(fails), variant=k.get('v', 'off'), factor=k.get('x', ''),
               nic_rx_multicast=mc['rx_multicast_packets'], nic_tx_multicast=mc['tx_multicast_packets'],
               **{f'tot_{m}': tot.get(m, 0) for m in LANE})
    X.log(f"    {tag}: forwarded {row['forwarded_mpps']:.2f} of {row['offered_mpps']:.2f} Mpps, template verdict "
          f"{'PASS' if not fails else 'FAIL ' + row['verdict_limit']} | reorders {row['sn_reorders']} stranded "
          f"{row['stranded']} | skips {tot.get('tx_skips', 0)} short {tot.get('sn_skip_short', 0)} guard trips "
          f"{tot.get('sn_guard', 0)} guard slots {tot.get('sn_guard_slots', 0)} idle pad {tot.get('sn_idle_pad', 0)}")
    return row


X.run_one = run_one


def plan():
    """Every run as (block, case, work, variant, factor, rate). All cases at one rate, then the next."""
    out = []
    for f in sorted({x for v in G0.values() for x in v}):
        for case in CASES:
            for v in ('off', 'bare', 'new'):
                if f in G0[v]:
                    out.append(('G0', case, 'fixed:0', v, f, round(G0_BASE * f, 2)))
    for case in CASES:
        out.append(('C1', case, 'fixed:100', 'off', 1.0, C1_OFF[case]))
    for f in C1:
        for case in CASES:
            for v in ('bare', 'new'):
                out.append(('C1', case, 'fixed:100', v, f, round(C1_BASE[case] * f, 2)))
    return out


def block(which):
    def run():
        for rep in REPS:
            for blk, case, work, v, f, rate in plan():
                if blk != which:
                    continue
                X.fixed(blk, case, rate, f'{blk}_{case}_{v}_x{f:g}_{rep}', work=work, knob={'v': v, 'x': f}, frame=FRAME)
    return run


def smoke():
    """One run per design with the two new options, 0 ns, 40 Mpps: the template verdict passes, in order, nothing
    stranded, and every recovery counter is 0 (no skips, no guard trip, no pad)."""
    bad = []
    for case in CASES:
        tag = f'SMOKE_{case}_new'
        if tag in X.done_tags('SMOKE'):
            continue
        row = X.fixed('SMOKE', case, 40.0, tag, work='fixed:0', knob={'v': 'new', 'x': 0}, frame=FRAME)
        why = []
        if not row['verdict']:
            why.append(row['verdict_limit'])
        if int(row['sn_reorders'] or 0):
            why.append(f"reorders {row['sn_reorders']}")
        if int(row['stranded'] or 0) > 0 or int(row['stranded'] or 0) < -X.STRAY:
            why.append(f"stranded {row['stranded']}")
        for m in ('tx_skips', 'sn_gap_slots', 'sn_late', 'sn_foreign', 'sn_rebase', 'sn_skip_short', 'sn_guard',
                  'sn_guard_slots', 'sn_idle_pad'):
            if row[f'tot_{m}']:
                why.append(f"{m} {row[f'tot_{m}']}")
        X.log(f"SMOKE {case}: {'PASS' if not why else 'FAIL ' + '; '.join(why)}")
        if why:
            bad.append(case)
    return bad


def dry():
    """The DUT command of every case and variant with --dry-run, and the requester's. MUSQ_BIN in the environment
    is passed on to scripts/run.sh (to dry-run a binary other than the variant's own)."""
    bad, seen = 0, set()
    for blk, case, work, v, f, rate in plan():
        if (case, work, v) in seen:
            continue
        seen.add((case, work, v))
        cmd = X.dut_cmd(X.CASES[case], os.devnull, work, {'v': v})
        r = X.on(None, f'cd {REPO} && {cmd} --dry-run')
        ok = r.returncode == 0 and 'error' not in (r.stdout + r.stderr).lower()
        bad += not ok
        lines = [ln.strip() for ln in r.stdout.splitlines() if 'sn_recovery=' in ln or 'sn_guard=' in ln]
        print(f"{'ok ' if ok else 'BAD'} {case} {work} {v}: {cmd}")
        for ln in lines or ['(recovery off)']:
            print('      ' + ln)
        if not ok:
            print('    ' + (r.stderr.strip() or r.stdout.strip())[-400:])
    cmd = X.req_cmd(X.CASES['musq2x2'], G0_BASE, FRAME, ','.join(X.FLOW_IPS))
    r = X.on(X.REQ, cmd + ' --dry-run')
    bad += r.returncode != 0
    print(f"{'ok ' if r.returncode == 0 else 'BAD'} {X.REQ} requester (at {G0_BASE} Mpps): {cmd}")
    for ln in r.stdout.splitlines():
        if 'esp_encap' in ln or 'rps/lcore' in ln:
            print('      ' + ln.strip())
    runs = plan()
    print(f'{len(runs) * len(REPS)} runs: ' + ', '.join(
        f"{b} {sum(1 for x in runs if x[0] == b) * len(REPS)}" for b in ('G0', 'C1')))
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
    ap.add_argument('mode', choices=['dry', 'plan', 'preflight', 'smoke', 'run'])
    a = ap.parse_args()
    os.makedirs(X.RAW, exist_ok=True)
    if a.mode == 'plan':
        for rep in REPS:
            for blk, case, work, v, f, rate in plan():
                print(f'{blk} {case:9s} {work:9s} {v:4s} x{f:<4g} {rate:6.2f} Mpps  run {rep}')
        return 0
    if a.mode == 'dry':
        return 1 if dry() else 0
    if preflight():
        return 1
    if a.mode == 'preflight':
        return 0
    X.sqn['reset'] = True  # gated (X.reset_allowed): only when the SQN guard needs it, no VF, michlpd idle
    X.init_sqns()
    X.log(f"guard {a.mode}: highest SQN since boot/reset {X.sqn['max'] and hex(X.sqn['max'])}")
    try:
        if a.mode == 'smoke':
            return 1 if smoke() else 0
        X.run_blocks(['G0', 'C1'])
    except (X.BlockStop, X.Fatal) as e:
        X.log(f'STOPPED: {e}')
        return 2
    return 0


X.BLOCKS['G0'] = block('G0')
X.BLOCKS['C1'] = block('C1')

if __name__ == '__main__':
    sys.exit(main())
