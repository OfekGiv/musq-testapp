#!/usr/bin/env python3
"""The PMD's overload guard of the placement by SN (devarg mu_sq_sn_guard), 2026-12-01.

  guard.py plan | dry | preflight | smoke | run [--blocks D,O,M] [--until HH:MM] [--fw-reset]

Finding 71's cases (the same app: responder_loop, MUSQ_BUILD=o3sn, one flow, burst 32; the PMD reads the SN and
places by it), each with the guard on (the PMD's default) and off (--devargs mu_sq_sn_guard=0):
  musq1x2 / musq1x2off   one mu_sq group of 2 lanes
  swsq1x2 / swsq1x2off   the same on a software-shared SQ (stride)
Blocks:
  D  a disturbance at a load the group carries: both lane cores stop polling for 1 ms every 2 s
     (--test-stall-us 1000 --test-stall-every-ms 2000), at fixed rates at and below the maxima; 2 runs a point
  O  a load above the maximum: 1.05, 1.1, 1.2 and 1.35 times it, 2 runs a point
  M  the strict maxima with the guard on, against finding 71's without it (the guard must cost nothing)
D and O are fixed-rate runs that are not judged on loss (loss is what they provoke): recorded are what the group
forwards, second by second, and the order. A run with any response out of order fails everywhere.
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
C.ROOT = K.ROOT = ROOT
C.RESETS = os.path.join(ROOT, 'fw-resets.log')
O.RAW = K.RAW = RAW = os.path.join(ROOT, 'raw')
O.STATE = os.path.join(ROOT, 'state.json')
O.RUNS = os.path.join(ROOT, 'runs.csv')
O.LOG = S.LOG = os.path.join(ROOT, 'guard.log')
K.POINTS = os.path.join(ROOT, 'points.csv')
log = K.log

BUILD = 'o3sn'
PMD_ORDER = ' --sn-recovery pmd --sn-source pmd'
STALL = ' --test-stall-us 1000 --test-stall-every-ms 2000'
BASE = {'musq1x2': 'musq1x2p', 'swsq1x2': 'swsq1x2p'}
K.C_LABEL.update({'musq1x2': 'mu_sq 1x2, guard on', 'musq1x2off': 'mu_sq 1x2, guard off',
                  'swsq1x2': 'sw-sq 1x2, guard on', 'swsq1x2off': 'sw-sq 1x2, guard off'})
_mk = K.mk


def mk(name, work, rate, burst=32, block='S', stall=False):
    off = name.endswith('off')
    c = _mk(BASE[name[:-3] if off else name], work, rate, burst, block)
    c = dict(c, id=f'{name}_{work}_b{burst}', case=name, build=BUILD)
    tb = f' --tx-burst {burst}'
    assert c['dut'].count(tb) == 1 and '--elastic' not in c['dut'] and '--sn-recovery' not in c['dut']
    c['dut'] = c['dut'].replace(tb, tb + PMD_ORDER + (STALL if stall else ''))
    if off:
        dv = '--devargs mu_sq_comp_n=128'
        assert c['dut'].count(dv) == 1
        c['dut'] = c['dut'].replace(dv, dv + ',mu_sq_sn_guard=0')
    c['design'] += '-pmd' + ('-noguard' if off else '-guard')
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

# finding 71's maxima (burst 32, the guard not built yet)
MAX = {('musq1x2', 'w0'): 40.0, ('musq1x2', 'nat'): 26.0, ('musq1x2', 'lb'): 34.0,
       ('swsq1x2', 'w0'): 33.25, ('swsq1x2', 'nat'): 22.75, ('swsq1x2', 'lb'): 28.75}
PAIRS = [('musq1x2', 'musq1x2off'), ('swsq1x2', 'swsq1x2off')]


def d_points():
    """(case, work, rate): the disturbance at the maximum and below it."""
    out = []
    for on, off in PAIRS:
        for w, f in (('w0', 1.0), ('w0', 0.9), ('nat', 1.0)):
            r = S.snap(MAX[(on, w)] * f, S.resolution(MAX[(on, w)] * f))
            out += [(on, w, r), (off, w, r)]
    return out


def o_points():
    """(case, work, rate): above the maximum."""
    out = []
    for on, off in PAIRS:
        for w, fs in (('w0', (1.05, 1.1, 1.2, 1.35)), ('nat', (1.2,))):
            for f in fs:
                r = S.snap(MAX[(on, w)] * f, S.resolution(MAX[(on, w)] * f))
                out += [(on, w, r), (off, w, r)]
    return out


def m_points():
    return [(n, w) for w in ('nat', 'w0', 'lb') for n, _ in PAIRS]


def forms():
    out = [mk(n, w, r, 32, 'D', stall=True) for n, w, r in d_points()]
    out += [mk(n, w, r, 32, 'O') for n, w, r in o_points()]
    return out + [mk(n, w, 6, 32, 'M') for n, w in m_points()]


def dry():
    bad, seen = 0, set()
    for c in forms():
        key = (c['id'], ' --test-stall-us' in c['dut'])
        if key in seen:
            continue
        seen.add(key)
        d = C.on(None, f'cd {REPO} && {S.dut_cmd(c, "/dev/null")} --dry-run')
        q = C.on(C.REQ, c['req'] + ' --dry-run')
        for who, cmd, res in (('DUT', S.dut_cmd(c, '<csv>'), d), ('requester', c['req'], q)):
            bad += res.returncode != 0
            print(f"===== {c['id']}{' (stall)' if key[1] else ''} {who}: rc {res.returncode}\n$ {cmd}")
            print((res.stdout + res.stderr).strip()[-700:])
    print(f'dry runs failed: {bad} of {2 * len(seen)}')
    return bad


_preflight = K.preflight


def preflight():
    probs = [p for p in _preflight() if 'o3el' not in p]
    for b in ('build-ppw1-o3sn',):
        p = os.path.join(REPO, b, 'musq-testapp')
        newer = (C.on(None, f'find {REPO}/src -newer {p} -name "*.[ch]pp" | head -1').stdout.strip()
                 if os.path.exists(p) else 'it is not built')
        if newer:
            probs.append(f'danger51: {b} is stale ({newer})')
            log('preflight: ' + probs[-1])
    return probs


K.preflight = preflight


def plan(per_run=14.5):
    d, o, m = d_points(), o_points(), m_points()
    runs = 6 + 2 * len(d) + 2 * len(o) + 11 * len(m)
    print(f'smoke 6 runs; D {len(d)} points x 2 runs; O {len(o)} points x 2 runs; M {len(m)} strict searches of about '
          f'8 runs with 3 counter / sampled runs each: about {runs} runs, {runs * per_run / 60:.0f} min')
    for blk, pts in (('D (1 ms stall every 2 s)', d), ('O (above the maximum)', o)):
        print(f'block {blk}:')
        for n, w, r in pts:
            print(f'  {n:11s} {w:4s} {r:6.2f} Mpps')
    print('block M: ' + ', '.join(f'{n} {w}' for n, w in m))


def fixed(block, pts, stall):
    for n, w, r in pts:
        c = mk(n, w, r, 32, block, stall=stall)
        for rep in (1, 2):
            if O.DEADLINE[0] and __import__('time').time() > O.DEADLINE[0]:
                raise C.Deadline('deadline')
            run_at(c, r, f"{block}_{c['id']}_r{r:g}_{rep}", 0, phase='main', rep=rep, perf=None)


def smoke():
    failed = []
    orig = O.pf_prepare()
    tests = [('musq1x2', 'w0'), ('musq1x2off', 'w0'), ('swsq1x2', 'nat'), ('swsq1x2off', 'w0'), ('musq1x2', 'lb'),
             ('swsq1x2', 'w0')]
    for name, work in tests:
        c = mk(name, work, 6, 32, block='smoke')
        tag = f"smoke_{c['id']}"
        row = run_at(c, 6, tag, 0, phase='smoke', evset='A')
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
        want = 'overload guard off' if name.endswith('off') else 'overload guard on'
        if 'SN recovery in the PMD' not in text or want not in text:
            bad.append(f'the DUT log does not say "{want}"')
        cores, _, _, _ = S.per_core(os.path.join(RAW, f'dut_{tag}.csv'))
        cnt = {k: sum(int(v.get(k, 0)) for v in cores.values())
               for k in ('sn_gap_slots', 'sn_late', 'sn_foreign', 'sn_rebase', 'sn_skip_short', 'sn_guard')}
        if cnt['sn_late'] or cnt['sn_foreign'] or cnt['sn_rebase'] or cnt['sn_guard'] or cnt['sn_gap_slots'] > 5000:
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


def block_M():
    for n, w in m_points():
        K.strict(n, w, 32, MAX[(n, w)])


K.BLOCKS.clear()
K.BLOCKS['D'] = lambda: fixed('D', d_points(), True)
K.BLOCKS['O'] = lambda: fixed('O', o_points(), False)
K.BLOCKS['M'] = block_M
K.smoke, K.dry, K.plan = smoke, dry, plan

if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'run' and '--blocks' not in sys.argv:
        sys.argv += ['--blocks', 'D,O,M']
    K.main()
