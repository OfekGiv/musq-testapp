#!/usr/bin/env python3
"""Smoke test of --sn-recovery (R1 eager, docs/drop-recovery-design.md), 2026-11-21.

Question: on real traffic, does R1 keep a ring's lanes in step through losses the lane never sees, and what does it
cost a clean run?

Cases: musq1x2 and swsq1x2s of finding 35's harness (../../swsq-stride-2026-11-06/harness/campaign.py): one ring of
2 lanes, DUT lcores 20,22, main 18, MUSQ_BUILD=o3, --pkts-per-wqe 1, --rxd 1024 --txd 8192, mu_sq_comp_n=128
(mu_sq also --db-wqes 128), esp_rr with the ESP header kept to the app (R1 reads the SN), --work fixed:0. Traffic: one
NIC-ESP SA from 1.1.1.1 over 8 requester lcores 2-16 (--esp-encap hw), 162 B on the wire = 128 B at the application,
8 Mpps (4 per lane), warm-up 1 s + 7 s; order from the requester's ESP SN check.

Variants per case, each with R1 off and on (--sn-recovery on):
  clean  no injected loss
  loss   --test-rx-loss every:10000 --test-rx-loss-lane 1 (lane 1 loses 1 packet in 10^4 before the app sees it)
  stall  --test-stall-us 2000 --test-stall-every-ms 1000 --test-stall-lane 1 (lane 1 stops polling for 2 ms a
         second: about 8,000 packets arrive at its 1,024-entry RX ring, the NIC drops the rest)
2 runs each, a fresh DUT per run: 2 cases x 6 variants x 2 = 24 runs.

Smoke checks (R1 on): clean: nothing reordered, stranded, skipped or dropped by R1; loss: 0 reorders, 0 stranded,
lane 1's SN gap slots = its injected losses (+-1), lane 0's 0, every gap skipped, no late/foreign/rebase; stall: 0
reorders, 0 stranded, NIC RX losses > 0, no foreign/rebase. R1 off: clean as above; loss and stall are the controls,
expected to reorder (recorded, finding 35's failure mode).

  smoke.py dry | preflight | run [--only <tag-prefix>] [--rerun <tag>]
"""
import argparse
import csv
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO = '/homes/ofekdg/musq-testapp'
sys.path.insert(0, os.path.join(REPO, 'docs/results/swsq-stride-2026-11-06/harness'))
import campaign as X  # noqa: E402  (finding 35's harness: cases, run_one, parsing, host and firmware guards)

X.ROOT = ROOT
X.RAW = os.path.join(ROOT, 'raw')
X.STATE = os.path.join(ROOT, 'state.json')
X.RESETS = os.path.join(ROOT, 'fw-resets.log')
RUNS = os.path.join(ROOT, 'runs.csv')

CASES = ['musq1x2', 'swsq1x2s']
RATE = 8.0
FRAME = 162
REPS = 2
INJECT = {'clean': '',
          'loss': ' --test-rx-loss every:10000 --test-rx-loss-lane 1',
          'stall': ' --test-stall-us 2000 --test-stall-every-ms 1000 --test-stall-lane 1'}
R1 = {'off': '', 'on': ' --sn-recovery on'}
EXTRA = ['']
_dut_cmd = X.dut_cmd
X.dut_cmd = lambda c, csv_path, work='fixed:0', knob=None: _dut_cmd(c, csv_path, work, knob) + EXTRA[0]

LANE = ('rx_packets', 'tx_packets', 'tx_drops', 'tx_skips', 'skip_fail', 'sn_gap_slots', 'sn_late', 'sn_foreign',
        'sn_rebase', 'test_rx_lost', 'test_stalls')
COLS = (['variant', 'r1', 'rep', 'smoke_pass', 'smoke_fails', 'reorders_ppm', 'nic_rx_multicast', 'nic_tx_multicast'] + [f'l{i}_{k}' for i in (0, 1) for k in LANE]
        + X.COLS)


def plan():
    for rep in range(1, REPS + 1):
        for case in CASES:
            for var in INJECT:
                for r1 in R1:
                    yield case, var, r1, rep, f'{case}_{var}_r1{r1}_{rep}'


def lanes(tag):
    fin = X.final_totals(os.path.join(X.RAW, f'dut_{tag}.csv'))
    return [{k: fin['core'][i].get(k, 0) for k in LANE} for i in fin['ids']]


def multicast(tag):
    """The NIC's multicast frames over the run: not test traffic (the test is unicast); the kernel's IPv6 on the
    PF netdev after a link change. They explain RX lost and negative stranded within the 2-frame tolerance."""
    out = {'rx_multicast_packets': 0, 'tx_multicast_packets': 0}
    with open(os.path.join(X.RAW, f'dut_{tag}.csv')) as fh:
        for x in csv.reader(fh):
            if len(x) == 11 and x[4] == '1' and x[5] == 'xstat' and x[7] in out:
                out[x[7]] = int(x[8])
    return out['rx_multicast_packets'], out['tx_multicast_packets']


def strand_bad(strand):
    """stranded = app TX - NIC TX: > 0 is packets the app handed over that never left; < 0 is frames the NIC sent
    that the app did not (stray non-test frames, template E: up to 2 tolerated)."""
    return strand > 0 or strand < -X.STRAY


def checks(var, r1, row, ln):
    """The smoke's conditions for one run; [] = pass. R1-off loss/stall runs are controls: recorded, no gate."""
    f = []
    reo, strand = int(row['sn_reorders'] or 0), int(row['stranded'] or 0)
    tot = lambda k: sum(x[k] for x in ln)  # noqa: E731
    if var == 'clean':
        if reo:
            f.append(f'reorders {reo}')
        if strand_bad(strand):
            f.append(f'stranded {strand}')
        if int(row['refused_whole_run']) or int(row['rx_lost_whole_run']) > X.STRAY:
            f.append('a loss in a clean run (not the test: load too high?)')
        if r1 == 'on':
            for k in ('sn_gap_slots', 'sn_late', 'sn_foreign', 'sn_rebase', 'tx_skips', 'skip_fail'):
                if tot(k):
                    f.append(f'{k} {tot(k)}')
        return f
    if r1 == 'off':
        return f
    if reo:
        f.append(f'reorders {reo}')
    if strand_bad(strand):
        f.append(f'stranded {strand}')
    for k in ('sn_foreign', 'sn_rebase'):
        if tot(k):
            f.append(f'{k} {tot(k)}')
    if var == 'loss':
        if abs(ln[1]['sn_gap_slots'] - ln[1]['test_rx_lost']) > 1:
            f.append(f"lane 1 gap slots {ln[1]['sn_gap_slots']} != injected {ln[1]['test_rx_lost']}")
        if ln[0]['sn_gap_slots'] or ln[0]['test_rx_lost']:
            f.append(f"lane 0 gap slots {ln[0]['sn_gap_slots']}, injected {ln[0]['test_rx_lost']}")
        if tot('tx_skips') != tot('sn_gap_slots') or tot('skip_fail'):
            f.append(f"skips {tot('tx_skips')} vs gaps {tot('sn_gap_slots')}, failed {tot('skip_fail')}")
        if tot('sn_late'):
            f.append(f"late {tot('sn_late')}")
        if not tot('test_rx_lost'):
            f.append('nothing injected')
    if var == 'stall':
        if int(row['rx_lost_whole_run']) <= X.STRAY:
            f.append('no NIC RX loss: the stall did not overrun the ring')
        if ln[1]['test_stalls'] < 5:
            f.append(f"stalls {ln[1]['test_stalls']}")
    return f


def done():
    if not os.path.exists(RUNS):
        return set()
    with open(RUNS) as fh:
        return {r['tag'] for r in csv.DictReader(fh)}


def run(only, rerun=''):
    have = done()
    for case, var, r1, rep, tag in plan():
        if rerun:
            if tag != rerun:
                continue
            tag += 'b'  # the template's "isolated failure: report it, rerun once"; the failed row stays in runs.csv
        if tag in have or (only and not tag.startswith(only)):
            continue
        EXTRA[0] = INJECT[var] + R1[r1]
        row = X.attempt(lambda: X.run_one('SMOKE', case, RATE, tag, frame=FRAME))
        ln = lanes(tag)
        fails = checks(var, r1, row, ln)
        rx = int(row['d50_rx_total'] or 0)
        mrx, mtx = multicast(tag)
        out = dict(variant=var, r1=r1, rep=rep, smoke_pass=not fails, smoke_fails='; '.join(fails),
                   nic_rx_multicast=mrx, nic_tx_multicast=mtx,
                   reorders_ppm=1e6 * int(row['sn_reorders'] or 0) / rx if rx else 0, **row)
        for i, x in enumerate(ln[:2]):
            out.update({f'l{i}_{k}': v for k, v in x.items()})
        X.append(RUNS, COLS, out)
        X.log(f"  {tag}: smoke {'PASS' if not fails else 'FAIL: ' + out['smoke_fails']} | mcast rx/tx {mrx}/{mtx} | reorders "
              f"{row['sn_reorders']} ({out['reorders_ppm']:.0f} ppm) stranded {row['stranded']} | lane0 gap "
              f"{ln[0]['sn_gap_slots']} lane1 gap {ln[1]['sn_gap_slots']} injected {ln[1]['test_rx_lost']} late "
              f"{ln[0]['sn_late'] + ln[1]['sn_late']} | cyc {row['cyc_per_pkt']:.0f}")


def rescore():
    """Re-apply checks() to every row of runs.csv (the as-run file is kept as runs-as-run.csv once)."""
    import shutil
    keep = RUNS[:-4] + '-as-run.csv'
    if not os.path.exists(keep):
        shutil.copy(RUNS, keep)
    with open(RUNS) as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        ln = lanes(r['tag'])
        r['nic_rx_multicast'], r['nic_tx_multicast'] = multicast(r['tag'])
        fails = checks(r['variant'], r['r1'], r, ln)
        r['smoke_pass'], r['smoke_fails'] = not fails, '; '.join(fails)
        print(f"{r['tag']:28s} {'PASS' if not fails else 'FAIL: ' + r['smoke_fails']}")
    os.remove(RUNS)
    for r in rows:
        X.append(RUNS, COLS, r)


def dry():
    bad = 0
    for case in CASES:
        c = X.CASES[case]
        for var in INJECT:
            for r1 in R1:
                EXTRA[0] = INJECT[var] + R1[r1]
                cmd = X.dut_cmd(c, os.devnull)
                r = X.on(None, f'cd {REPO} && {cmd} --dry-run')
                ok = r.returncode == 0 and 'error' not in (r.stdout + r.stderr).lower()
                bad += not ok
                line = next((ln for ln in r.stdout.splitlines() if 'sn_recovery=' in ln), '').strip()
                print(f"{'ok ' if ok else 'BAD'} {case} {var} r1 {r1}: {cmd}\n      {line}")
                if not ok:
                    print('    ' + (r.stderr.strip() or r.stdout.strip())[-400:])
    cmd = X.req_cmd(X.CASES[CASES[0]], RATE, FRAME, X.FLOW_IPS[0])
    r = X.on(X.REQ, cmd + ' --dry-run')
    ok = r.returncode == 0
    bad += not ok
    print(f"{'ok ' if ok else 'BAD'} {X.REQ} requester: {cmd}")
    for ln in r.stdout.splitlines():
        if 'esp_encap' in ln or 'rps' in ln or 'frame' in ln:
            print('      ' + ln.strip())
    return bad


def preflight():
    # build-nodoca-ppw1-o3 serves finding 35's plain cases, which this smoke does not run
    probs = [p for p in X.setup_problems() if 'build-nodoca-ppw1-o3' not in p]
    probs += X.host_problems(None, X.DUT, [18, 20, 22], True) + X.host_problems(X.REQ, X.REQ, [0] + X.REQ_LCORES, False)
    for p in probs:
        print('problem: ' + p)
    return probs


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', choices=['dry', 'preflight', 'run', 'rescore'])
    ap.add_argument('--only', default='')
    ap.add_argument('--rerun', default='', help='rerun this tag once, as <tag>b')
    a = ap.parse_args()
    os.makedirs(X.RAW, exist_ok=True)
    if a.mode == 'dry':
        return 1 if dry() else 0
    if a.mode == 'preflight':
        return 1 if preflight() else 0
    if a.mode == 'rescore':
        rescore()
        return 0
    if preflight():
        return 1
    X.sqn['reset'] = True  # gated by X.reset_allowed(): only when the SQN guard needs one, no VF, michlpd idle
    X.init_sqns()
    X.log(f"smoke start: highest SQN since boot/reset {X.sqn['max'] and hex(X.sqn['max'])}")
    try:
        run(a.only, a.rerun)
    except (X.BlockStop, X.Fatal) as e:
        X.log(f'STOPPED: {e}')
        return 2
    X.log('smoke done')
    return 0


if __name__ == '__main__':
    sys.exit(main())


# Harness correction during the smoke (2026-11-21 11:33, after runs 1, 2 and 1b): the first version failed any
# nonzero stranded, which contradicts the agreed 2-stray-frame tolerance (template E): runs 1 and 1b showed -6 and -1,
# the kernel's IPv6 multicast frames on the PF netdev after the link change (tx_multicast_packets 6 and 1). Now
# stranded > 0 or < -2 fails; the NIC multicast counts are recorded. `rescore` re-applies the checks to runs.csv.
