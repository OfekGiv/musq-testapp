#!/usr/bin/env python3
"""The same app on RSS, on a mu_sq group and on a sw-sq group, 2026-12-01.

  sameapp.py plan | dry | preflight | smoke | run [--blocks M,F] [--until HH:MM] [--fw-reset]

The user: "a real comparison of the same app, one time for RSS, one time for musq1x2 and one time for swsq1x2. The
application doesnt need to know which pmd is used", and no elastic loop in the app any more. So every case runs the
same source, the same loop (responder_loop), the same PMD library (MUSQ_BUILD=o3sn) and the same loop options; only
the NIC's steering and the PMD's Tx queue layout differ:
  rss1      RSS, 1 core: --doca-mode none --musq-group 0
  musq1x2   one mu_sq group of 2 lanes on 2 cores: --doca-mode esp_rr --musq-groups 1, the PMD keeps the order
            (--sn-recovery pmd --sn-source pmd = devargs mu_sq_sn=1,mu_sq_sn_mac=1)
  swsq1x2   the same on a software-shared SQ: --sw-sq 2 --sw-sq-stride
One flow (finding 68's traffic). Work: w0 (--work header, 0 us), nat, lb. Blocks:
  M  the main points: burst 32, the three works (9 strict searches)
  F  further: bursts 8 and 64, no work and NAT (12 strict searches)
Strict maxima (3 of 3); at each maximum two counter runs and one perf record run. A run with any response out of
order fails.
"""
import os
import sys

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
O.LOG = S.LOG = os.path.join(ROOT, 'sameapp.log')
K.POINTS = os.path.join(ROOT, 'points.csv')
log = K.log

BUILD = 'o3sn'
PMD_ORDER = ' --sn-recovery pmd --sn-source pmd'
# name: the case of cost.py it is built from (the plain responder loop for all three)
BASE = {'rss1': 'rss1', 'musq1x2': 'musq1x2p', 'swsq1x2': 'swsq1x2p'}
CASES = ['rss1', 'musq1x2', 'swsq1x2']
K.C_LABEL.update({'rss1': 'RSS, 1 core', 'musq1x2': 'mu_sq 1x2', 'swsq1x2': 'sw-sq 1x2 (stride)'})
_mk = K.mk


def mk(name, work, rate, burst=32, block='S'):
    c = _mk(BASE[name], work, rate, burst, block)
    c = dict(c, id=f'{name}_{work}_b{burst}', case=name, build=BUILD)
    assert '--elastic' not in c['dut'] and '--sn-recovery' not in c['dut']
    if name != 'rss1':
        # the ring keeps the flow's order in the PMD; the app's loop and its options are those of rss1
        tb = f' --tx-burst {burst}'
        assert c['dut'].count(tb) == 1
        c['dut'] = c['dut'].replace(tb, tb + PMD_ORDER)
        c['design'] += '-pmd'
    return c


K.mk = mk
_dut_cmd = S.dut_cmd


def dut_cmd(c, csvp):
    cmd = _dut_cmd(c, csvp)
    assert 'MUSQ_BUILD=o3el ' in cmd
    return cmd.replace('MUSQ_BUILD=o3el ', f"MUSQ_BUILD={c.get('build', BUILD)} ")


S.dut_cmd = dut_cmd
_run_at = K.run_at


def run_at(c, rate, tag, pf, **kw):
    """Order is a gate: a run that passed on loss with any response out of order fails on ORDER."""
    row = _run_at(c, rate, tag, pf, **kw)
    if row['pass_'] and int(float(row.get('flow_reorders') or 0)) > 0 and kw.get('perf') not in ('record', 'c2c'):
        row = dict(row, pass_=False, limit='ORDER')
    return row


K.run_at = run_at

# where a search starts: finding 70's maxima at burst 32, estimates from findings 68 and 70 at bursts 8 and 64
START = {('rss1', 'w0', 32): 31.5, ('rss1', 'nat', 32): 16.5, ('rss1', 'lb', 32): 23.5,
         ('musq1x2', 'w0', 32): 40.0, ('musq1x2', 'nat', 32): 26.0, ('musq1x2', 'lb', 32): 33.75,
         ('swsq1x2', 'w0', 32): 33.25, ('swsq1x2', 'nat', 32): 22.5, ('swsq1x2', 'lb', 32): 28.75,
         ('rss1', 'w0', 8): 20.75, ('rss1', 'nat', 8): 11.5, ('musq1x2', 'w0', 8): 28.0, ('musq1x2', 'nat', 8): 19.5,
         ('swsq1x2', 'w0', 8): 19.0, ('swsq1x2', 'nat', 8): 14.5,
         ('rss1', 'w0', 64): 33.75, ('rss1', 'nat', 64): 17.3, ('musq1x2', 'w0', 64): 41.0, ('musq1x2', 'nat', 64): 27.0,
         ('swsq1x2', 'w0', 64): 35.0, ('swsq1x2', 'nat', 64): 23.5}


def points(block):
    if block == 'M':
        return [(n, w, 32) for w in ('nat', 'w0', 'lb') for n in CASES]
    return [(n, w, b) for b in (8, 64) for w in ('nat', 'w0') for n in CASES]


def forms():
    return [mk(n, w, 6, b) for blk in 'MF' for n, w, b in points(blk)]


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


_preflight = K.preflight


def preflight():
    """The imported preflight, with the two builds this campaign runs in place of the o3el ones it names."""
    probs = [p for p in _preflight() if 'o3el' not in p]
    for b in ('build-ppw1-o3sn', 'build-nodoca-ppw1-o3sn'):
        p = os.path.join(REPO, b, 'musq-testapp')
        newer = (C.on(None, f'find {REPO}/src -newer {p} -name "*.[ch]pp" | head -1').stdout.strip()
                 if os.path.exists(p) else 'it is not built')
        if newer:
            probs.append(f'danger51: {b} is stale ({newer})')
            log('preflight: ' + probs[-1])
    return probs


K.preflight = preflight


def plan(per_run=14.5):
    tot = 9
    print('smoke 9 runs')
    for blk in 'MF':
        pts = points(blk)
        runs = len(pts) * 11
        tot += runs
        print(f'block {blk}: {len(pts)} strict searches of about 8 runs with 3 counter / sampled runs each: about '
              f'{runs} runs, {runs * per_run / 60:.0f} min')
        for n, w, b in pts:
            print(f'  {n:8s} {w:4s} burst {b:2d} from {START[(n, w, b)]:.2f} Mpps')
    print(f'in all about {tot} runs, {tot * per_run / 60:.0f} min')


def smoke():
    failed = []
    orig = O.pf_prepare()
    tests = [('rss1', 'w0', 32), ('rss1', 'nat', 64), ('rss1', 'lb', 8),
             ('musq1x2', 'w0', 32), ('musq1x2', 'nat', 8), ('musq1x2', 'lb', 64),
             ('swsq1x2', 'w0', 32), ('swsq1x2', 'nat', 64), ('swsq1x2', 'lb', 8)]
    for name, work, burst in tests:
        rate = 3 if name == 'rss1' else 6
        c = mk(name, work, rate, burst, block='smoke')
        tag = f"smoke_{c['id']}"
        row = run_at(c, rate, tag, 0, phase='smoke', evset='A')
        bad = []
        text = open(os.path.join(RAW, f'dut_{tag}.log'), errors='replace').read()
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
        if 'elastic loop' in text:
            bad.append('the case runs the elastic loop')
        if name != 'rss1':
            if 'SN recovery in the PMD' not in text or 'takes from the destination MAC' not in text:
                bad.append('the DUT log does not say that the PMD reads the SN and places by it')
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


def block(b):
    for n, w, burst in points(b):
        K.strict(n, w, burst, START[(n, w, burst)])


K.BLOCKS.clear()
K.BLOCKS['M'] = lambda: block('M')
K.BLOCKS['F'] = lambda: block('F')
K.smoke, K.dry, K.plan = smoke, dry, plan

if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'run' and '--blocks' not in sys.argv:
        sys.argv += ['--blocks', 'M,F']
    K.main()
