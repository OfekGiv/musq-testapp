#!/usr/bin/env python3
"""The SN read on the PMD's Rx side (--sn-source pmd, devarg mu_sq_sn_mac; step 3 of the recovery in the PMD),
2026-12-01.

  snrx.py plan | dry | preflight | smoke | run [--until HH:MM] [--fw-reset]

One flow, burst 32, as findings 68 and 69 (finding 68's harness, cost.py, runs every case). Cases:
  rss1         RSS, 1 core (o3el): the day's reference, the plain responder loop
  musq1x2pmd   mu_sq 1x2, step 1: the elastic loop copies the SN into the mbuf, the PMD places (o3sn)
  musq1x2rxe   mu_sq 1x2, the elastic loop, the PMD reads the SN and places
  musq1x2rx    mu_sq 1x2, the plain responder loop (the one RSS runs), the PMD reads the SN and places
  swsq1x2pmd   sw-sq 1x2 stride, step 1
  swsq1x2rx    sw-sq 1x2 stride, the plain responder loop, the PMD reads and places
Work: w0 (--work header, 0 us), nat, lb. Strict maxima (3 of 3); at each maximum two counter runs and one perf
record run. A run with any response out of order fails.
"""
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO = '/homes/ofekdg/musq-testapp'
sys.path.insert(0, os.path.join(REPO, 'docs/results/cost-1x2-2026-12-01/harness'))
_argv, sys.argv = sys.argv, [sys.argv[0]]
import cost as K  # noqa: E402  (finding 68's harness)
sys.argv = _argv

O, S, C = K.O, K.S, K.C
# everything goes to this campaign
C.ROOT = K.ROOT = ROOT
C.RESETS = os.path.join(ROOT, 'fw-resets.log')
O.RAW = K.RAW = RAW = os.path.join(ROOT, 'raw')
O.STATE = os.path.join(ROOT, 'state.json')
O.RUNS = os.path.join(ROOT, 'runs.csv')
O.LOG = S.LOG = os.path.join(ROOT, 'snrx.log')
K.POINTS = os.path.join(ROOT, 'points.csv')
log = K.log

APP_REC = ' --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300'
# name: (the case of cost.py it is built from, how)
VARIANT = {'musq1x2pmd': ('musq1x2', 'pmd'), 'swsq1x2pmd': ('swsq1x2', 'pmd'), 'musq1x2rxe': ('musq1x2', 'rxe'),
           'musq1x2rx': ('musq1x2p', 'rx'), 'swsq1x2rx': ('swsq1x2p', 'rx')}
K.C_LABEL.update({'musq1x2pmd': 'mu_sq 1x2, elastic loop, the app copies the SN',
                  'swsq1x2pmd': 'sw-sq 1x2, elastic loop, the app copies the SN',
                  'musq1x2rxe': 'mu_sq 1x2, elastic loop, the PMD reads the SN',
                  'musq1x2rx': 'mu_sq 1x2, plain loop, the PMD reads the SN',
                  'swsq1x2rx': 'sw-sq 1x2, plain loop, the PMD reads the SN'})
_mk = K.mk


def mk(name, work, rate, burst=32, block='S'):
    if name not in VARIANT:
        return _mk(name, work, rate, burst, block)
    base, mode = VARIANT[name]
    c = _mk(base, work, rate, burst, block)
    c = dict(c, id=f'{name}_{work}_b{burst}', case=name, build='o3sn')
    if mode in ('pmd', 'rxe'):
        assert APP_REC in c['dut'] and ' --sn-source mac' in c['dut']
        c['dut'] = c['dut'].replace(APP_REC, ' --sn-recovery pmd')
        c['design'] = c['design'].replace('-rec', '-pmd')
        if mode == 'rxe':
            c['dut'] = c['dut'].replace(' --sn-source mac', ' --sn-source pmd')
            c['design'] += '-rxe'
    else:
        # the plain responder loop: nothing of the SN in the app's options but who does it
        tb = f' --tx-burst {burst}'
        assert c['dut'].count(tb) == 1 and '--elastic' not in c['dut'] and '--sn-recovery' not in c['dut']
        c['dut'] = c['dut'].replace(tb, tb + ' --sn-recovery pmd --sn-source pmd')
        c['design'] += '-pmdrx'
    return c


K.mk = mk
_dut_cmd = S.dut_cmd


def dut_cmd(c, csvp):
    cmd = _dut_cmd(c, csvp)
    if c.get('build'):
        assert 'MUSQ_BUILD=o3el ' in cmd
        cmd = cmd.replace('MUSQ_BUILD=o3el ', f"MUSQ_BUILD={c['build']} ")
    return cmd


S.dut_cmd = dut_cmd
_run_at = K.run_at


def run_at(c, rate, tag, pf, **kw):
    """Order is a gate: a run that passed on loss with any response out of order fails on ORDER."""
    row = _run_at(c, rate, tag, pf, **kw)
    if row['pass_'] and int(float(row.get('flow_reorders') or 0)) > 0 and kw.get('perf') not in ('record', 'c2c'):
        row = dict(row, pass_=False, limit='ORDER')
    return row


K.run_at = run_at

CASES = ['rss1', 'musq1x2pmd', 'musq1x2rxe', 'musq1x2rx', 'swsq1x2pmd', 'swsq1x2rx']
WORKS = ['w0', 'nat', 'lb']
# finding 69's maxima; the cases with the PMD's read start from the step-1 case's
START = {('rss1', 'w0'): 30.0, ('rss1', 'nat'): 16.1, ('rss1', 'lb'): 22.75,
         ('musq', 'w0'): 39.25, ('musq', 'nat'): 25.75, ('musq', 'lb'): 33.25,
         ('swsq', 'w0'): 30.5, ('swsq', 'nat'): 22.75, ('swsq', 'lb'): 28.25}


def points():
    """NAT first for every case, then no work, then LB."""
    return [(n, w) for w in ('nat', 'w0', 'lb') for n in CASES]


def start_of(name, work):
    return START[(name if name == 'rss1' else name[:4], work)] * (1.04 if name.endswith('rx') else 1.0)


def forms():
    return [mk(n, w, 6, 32) for n, w in points()]


def dry():
    bad = 0
    for c in forms():
        d = C.on(None, f'cd {REPO} && {S.dut_cmd(c, "/dev/null")} --dry-run')
        q = C.on(C.REQ, c['req'] + ' --dry-run')
        for who, cmd, res in (('DUT', S.dut_cmd(c, '<csv>'), d), ('requester', c['req'], q)):
            bad += res.returncode != 0
            print(f"===== {c['id']} {who}: rc {res.returncode}\n$ {cmd}")
            print((res.stdout + res.stderr).strip()[-700:])
    print(f'dry runs failed: {bad} of {2 * len(forms())}')
    return bad


def preflight():
    probs = K.preflight()
    for b in ('build-ppw1-o3sn',):
        p = os.path.join(REPO, b, 'musq-testapp')
        if not os.path.exists(p):
            print(f'PROBLEM: {b} is not built')
            probs = (probs or 0) + 1
        else:
            newer = C.on(None, f'find {REPO}/src -newer {p} -name "*.[ch]pp" | head -1').stdout.strip()
            if newer:
                print(f'PROBLEM: {b} is older than {newer}')
                probs = (probs or 0) + 1
    return probs


def plan(per_run=14.5):
    n = len(points())
    runs = 8 + n * 11
    print(f'smoke 8 runs; {n} strict searches of about 9 runs with 3 counter / sampled runs each: about {runs} runs, '
          f'{runs * per_run / 60:.0f} min')
    for nme, w in points():
        print(f'  {nme:12s} {w:4s} from {start_of(nme, w):.2f} Mpps')


def smoke():
    failed = []
    orig = O.pf_prepare()
    tests = [('rss1', 'w0', 3), ('musq1x2pmd', 'nat', 6), ('musq1x2rxe', 'w0', 6), ('musq1x2rx', 'w0', 6),
             ('musq1x2rx', 'nat', 6), ('musq1x2rx', 'lb', 6), ('swsq1x2rx', 'w0', 6), ('swsq1x2rx', 'nat', 6)]
    for name, work, rate in tests:
        c = mk(name, work, rate, 32, block='smoke')
        tag = f"smoke_{c['id']}"
        row = run_at(c, rate, tag, 0, phase='smoke', evset='A')
        bad = []
        if row['limit'] or (row['whole_run_limit'] and not c['esp']):
            bad.append(f"not lossless or out of order: steady {row['limit'] or '-'}, whole run "
                       f"{row['whole_run_limit'] or '-'}")
        if int(float(row['active_cores'])) != len(c['active']):
            bad.append(f"{row['active_cores']} cores received, {len(c['active'])} expected")
        sent, got = int(float(row['req_sent'] or 0)), int(float(row['resp_matched'] or 0))
        if sent == 0 or sent - got > max(2000, sent // 10000):
            bad.append(f'requester sent {sent}, matched {got}')
        if int(float(row['flow_reorders'] or 0)):
            bad.append(f"{row['flow_reorders']} responses out of order")
        if work != 'w0' and (int(float(row['nf_miss'] or 0)) > (0 if c['esp'] else 10)
                             or float(row['nf_cyc_pkt'] or 0) <= 0):
            bad.append(f"NF: {row['nf_miss']} misses, {row['nf_cyc_pkt']} cycles a packet")
        ends = row['cores_end']
        if name in VARIANT and c.get('elastic'):
            # The per-group line the imported harness reads the cores from is printed with the app's own recovery
            # only; the summary line every elastic run prints says the same.
            m = re.search(r'cores per group at the end: (\S+)', open(os.path.join(RAW, f'dut_{tag}.log'),
                                                                     errors='replace').read())
            ends = m[1] if m else ''
        if c.get('elastic') and (int(float(row['elastic_errors'] or 0)) or ends != '2'):
            bad.append(f"elastic: cores at the end {ends}, errors {row['elastic_errors']}")
        if name in VARIANT:
            text = open(os.path.join(RAW, f'dut_{tag}.log'), errors='replace').read()
            if 'SN recovery in the PMD' not in text:
                bad.append('the DUT log has no "SN recovery in the PMD" line')
            if VARIANT[name][1] != 'pmd' and 'takes from the destination MAC' not in text:
                bad.append('the DUT log does not say that the PMD reads the SN')
            if VARIANT[name][1] == 'rx' and 'elastic loop' in text:
                bad.append('the plain-loop case runs the elastic loop')
            cores, _, _, _ = S.per_core(os.path.join(RAW, f'dut_{tag}.csv'))
            cnt = {k: sum(int(v.get(k, 0)) for v in cores.values())
                   for k in ('sn_gap_slots', 'sn_late', 'sn_foreign', 'sn_rebase', 'sn_skip_short')}
            if cnt['sn_late'] or cnt['sn_foreign'] or cnt['sn_rebase'] or cnt['sn_gap_slots'] > 5000:
                bad.append(f'the PMD counts {cnt}')
            log(f'   the PMD counts {cnt}')
        if bad:
            failed.append(tag)
            log(f"SMOKE FAIL {tag}: {'; '.join(bad)}")
            break
        log(f'smoke {tag}: OK')
    O.pf_restore()
    back = O.pf_read()
    if any((back[c] & 0xf) != (orig[c] & 0xf) for c in orig):
        failed.append('MSR 0x1A4 not restored')
    K.set_state(smoke_failed=failed)
    log(f'smoke done: {len(failed)} failed {failed}')
    return failed


def block_P():
    for n, w in points():
        K.strict(n, w, 32, start_of(n, w))


K.BLOCKS.clear()
K.BLOCKS['P'] = block_P
K.smoke, K.dry, K.plan, K.preflight_all = smoke, dry, plan, preflight

if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'run' and '--blocks' not in sys.argv:
        sys.argv += ['--blocks', 'P']
    if len(sys.argv) > 1 and sys.argv[1] == 'preflight':
        sys.exit(1 if preflight() else 0)
    K.main()
