#!/usr/bin/env python3
"""M12, 2026-11-25: the elastic layout's run-time steps under changing traffic, 5 runs a scenario, on the paper's
build (MUSQ_BUILD=o3el: prom-dpdk elastic-layout da25c743db, musq-testapp a4115cf).

The scenarios of finding 58 (scripted steps, ../../elastic-dyn-2026-11-24/harness/dyn.py) and of finding 59 (the
policy, ../../elastic-policy-2026-11-24/harness/pol.py), both imported unchanged, plus three directions that were
never run under changing traffic (t in s from the first packet; A = 1.1.1.1 -> group 0, B = 1.1.1.2 -> group 1 by
the NIC's hash; each one SA of 256 connections):

  cl     cores leave under load. Group 0 on 4 cores, group 1 off. A 30, 20 at 3, 10 at 7.
         5: 4 > 2 cores (20 Mpps on 2), 9: 2 > 1 core (10 Mpps on 1).
         Expected: nothing lost or reordered in the whole run; the two core steps; ring 0 in step at the end.
  back   a flow goes and comes back. Group 0 on 4 cores, group 1 off. A 18 + B 18 (both on ring 0), both 10 at 8.
         2: group 1 on 4 cores, 3: B's bucket to group 1, 5: ring 0 relearns, 9: B's bucket back to group 0
         (a ring A feeds), 11: group 1 off.
         Expected: nothing lost in the whole run; no reorder while each flow has its own ring (6-9 s); the first
         move starts ring 1 in step (4 of 4), the relearn brings ring 0 into step (4 of 4), the second move goes to
         a fed ring; group 1 ends with 0 cores. Order after the return is measured, not judged.
  mload  a move into a loaded ring. Both groups on 4 cores. A 20 on ring 0, B 10 on ring 1; A 26 at 2.
         4: B's bucket to group 0 (ring 0 then carries 36 Mpps, the shared-ring load of mig).
         Expected: nothing lost in the whole run; no reorder before the move (0-4 s); B on ring 1 before the move
         (20-40 % of what the DUT forwards, the rate split), on ring 0 after it (< 1 % on group 1); the move goes
         to a fed ring. Order after the move is measured, not judged.

Cases musq2x4 and swsq2x4s (stride), DUT and requester options as in findings 58/59 (dyn.py, pol.py).
The run order is rep-major: run 1 of every scenario on both cases, then run 2, ... so that a campaign cut short
still has every scenario.

  m12.py plan | dry | preflight | sqn | smoke | run | rerun | reanalyze
"""
import argparse
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO = '/homes/ofekdg/musq-testapp'
sys.path.insert(0, os.path.join(REPO, 'docs/results/elastic-dyn-2026-11-24/harness'))
sys.path.insert(0, os.path.join(REPO, 'docs/results/elastic-policy-2026-11-24/harness'))
import dyn as D  # noqa: E402

scripted_check, scripted_extra = D.check, D.dut_extra
import pol as P  # noqa: E402  (adds the policy scenarios to D.SCEN; overrides D.check and D.dut_extra)

policy_check, policy_extra = P.check, P.dut_extra
X = D.X
X.ROOT = D.ROOT = P.ROOT = ROOT
X.RAW = os.path.join(ROOT, 'raw')
X.STATE = os.path.join(ROOT, 'state.json')
X.RESETS = os.path.join(ROOT, 'fw-resets.log')
A, B = X.FLOW_IPS

NEW = {
    'cl': dict(ips=(A,), start='4,off', gate='strict', reconf='5:0=2,9:0=1',
               steps=((0, (30,)), (3, (20,)), (7, (10,))), T=12),
    'back': dict(ips=(A, B), start='4,off', gate='strict', reconf=f'2:1=4,3:ip{B}=1,5:relearn=0,9:ip{B}=0,11:1=0',
                 steps=((0, (18, 18)), (8, (10, 10))), T=14),
    'mload': dict(ips=(A, B), start='4,4', gate='strict', reconf=f'4:ip{B}=0',
                  steps=((0, (20, 10)), (2, (26, 10))), T=8),
}
D.SCEN.update(NEW)
SCRIPTED = ('cj', 'cjl', 'mig', 'rssf', 'rsss', 'cl', 'back', 'mload')
POLICY = P.ORDER   # pcj, pcjl, pmig, prss, pcalm
ORDER = SCRIPTED + POLICY
REPS = (1, 2, 3, 4, 5)
CASES = D.CASES
SMOKE = [('cl', c) for c in CASES] + [('back', c) for c in CASES] + [('mload', c) for c in CASES] + \
        [('pcj', 'musq2x4')]
D.ORDER, D.REPS = ORDER, REPS


def plan():
    return [(sc, case, rep) for rep in REPS for sc in ORDER for case in CASES]


D.plan = plan


def dut_extra(sc):
    return policy_extra(sc) if sc in POLICY else scripted_extra(sc)


D.dut_extra = dut_extra


def new_check(sc, row, ev, dwl, rwl, text, fin):
    """dyn.check's common part (step errors, steps in the log, the requester's rate steps, stranded), then the
    new scenario's own criteria (the docstring)."""
    why = scripted_check(sc, row, ev, dwl, rwl, text, fin)
    s = D.SCEN[sc]
    T, nf = s['T'], len(s['ips'])
    lost = lambda a, b: D.inside(dwl, a, b, ('lost',))  # noqa: E731
    ref = lambda a, b: D.inside(dwl, a, b, ('ref0', 'ref1'))  # noqa: E731
    fwd = lambda a, b, g: D.inside(dwl, a, b, (f'fwd{g}',))  # noqa: E731
    reord = lambda a, b: D.inside(rwl, a, b, [f'flow_reorders{x}' for x in range(nf)])  # noqa: E731
    sent = lambda a, b: D.inside(rwl, a, b, [f'req_sent{x}' for x in range(nf)])  # noqa: E731
    got = lambda a, b: D.inside(rwl, a, b, [f'resp_matched{x}' for x in range(nf)])  # noqa: E731

    def clean(a, b, what, order=True):
        if not sent(a, b):
            why.append(f'{what} (s {a}-{b}): no requester window lies wholly inside')
        if lost(a, b) > X.STRAY or ref(a, b) > 0:
            why.append(f'{what} (s {a}-{b}): RX lost {lost(a, b):.0f}, refused {ref(a, b):.0f}')
        if order and reord(a, b) > 0:
            why.append(f'{what} (s {a}-{b}): {reord(a, b):.0f} flow reorders')
        if sent(a, b) and got(a, b) < 0.999 * sent(a, b):
            why.append(f'{what} (s {a}-{b}): the requester matched {100 * got(a, b) / sent(a, b):.2f} % of what it sent')

    ends = {int(m[0]): m for m in D.RE_END.findall(text)}
    in_step = lambda g: g in ends and ends[g][3] == ends[g][4] and ends[g][6] == 'equal'  # noqa: E731
    cores = [(e['g'], e['frm'], e['to']) for e in ev if e['kind'] == 'cores']
    moves = [e for e in ev if e['kind'] == 'move']
    fed = lambda e: e['new_ring'].startswith('already fed')  # noqa: E731
    if sc == 'cl':
        clean(0, T, 'whole run')
        if cores != [(0, 4, 2), (0, 2, 1)]:
            why.append(f'core steps {cores}')
        if not in_step(0):
            why.append('ring 0 not in step at the end')
    elif sc == 'back':
        clean(0, T, 'whole run', order=False)
        if reord(6, 9):
            why.append(f'each flow on its own ring (s 6-9): {reord(6, 9):.0f} flow reorders')
        if cores != [(1, 0, 4), (1, 4, 0)]:
            why.append(f'core steps {cores}')
        if len(moves) != 2 or (moves[0]['frm'], moves[0]['to']) != (0, 1) or moves[0]['in_step'] != '4/4':
            why.append(f"the first move: {[(m['frm'], m['to'], m['new_ring']) for m in moves]}")
        elif (moves[1]['frm'], moves[1]['to']) != (1, 0) or not fed(moves[1]):
            why.append(f"the move back: {moves[1]['frm']} -> {moves[1]['to']}, new ring {moves[1]['new_ring']}")
        if not any(e['kind'] == 'align' and e['relearn'] and e['in_step'] == '4/4' for e in ev):
            why.append('ring 0 did not relearn into step 4 of 4')
        if 1 not in ends or ends[1][1] != '0':
            why.append(f"group 1 at the end: {ends[1][1] if 1 in ends else '?'} core(s)")
    elif sc == 'mload':
        clean(0, T, 'whole run', order=False)
        if reord(0, 4):
            why.append(f'before the move (s 0-4): {reord(0, 4):.0f} flow reorders')
        f0, f1 = fwd(0, 4, 0), fwd(0, 4, 1)
        if not f0 + f1 or not 0.2 <= f1 / (f0 + f1) <= 0.4:
            why.append(f'before the move: group 1 forwarded {f1:.0f} of {f0 + f1:.0f}')
        g0, g1 = fwd(5, T, 0), fwd(5, T, 1)
        if not g0 + g1 or g1 / (g0 + g1) >= 0.01:
            why.append(f'after the move: group 1 forwarded {g1:.0f} of {g0 + g1:.0f}')
        if len(moves) != 1 or (moves[0]['frm'], moves[0]['to']) != (1, 0) or not fed(moves[0]):
            why.append(f"the move: {[(m['frm'], m['to'], m['new_ring']) for m in moves]}")
    return why


def check(sc, row, ev, dwl, rwl, text, fin):
    if sc in POLICY:
        return policy_check(sc, row, ev, dwl, rwl, text, fin)
    if sc in NEW:
        return new_check(sc, row, ev, dwl, rwl, text, fin)
    return scripted_check(sc, row, ev, dwl, rwl, text, fin)


D.check = check


def run(block, sc, case, tag):
    return X.fixed(block, case, float(D.peak(sc)), tag, work='header', knob={'sc': sc}, frame=D.FRAME)


def block_m():
    for sc, case, rep in plan():
        run('M', sc, case, f'M_{case}_{sc}_{rep}')


def block_x():
    """Isolated failures, once each: a failed run of a (scenario, case) cell in which at most 2 of the 5 runs
    failed. A cell that fails in most runs is a result, not an accident, and is not rerun."""
    rows = X.rows_of(os.path.join(ROOT, 'runs-M.csv'))
    cell = {}
    for r in rows:
        cell.setdefault((r['scenario'], r['case']), []).append(r)
    for (sc, case), rs in sorted(cell.items(), key=lambda kv: (ORDER.index(kv[0][0]), kv[0][1])):
        bad = [r for r in rs if r['ok'] not in ('True', True)]
        if 0 < len(bad) <= 2:
            for r in bad:
                run('X', sc, case, r['tag'].replace('M_', 'X_', 1))


X.BLOCKS['M'] = block_m
X.BLOCKS['X'] = block_x


def smoke():
    for sc, case in SMOKE:
        tag = f'SMOKE_{case}_{sc}'
        if tag in X.done_tags('SMOKE'):
            continue
        row = run('SMOKE', sc, case, tag)
        X.log(f"SMOKE {case} {sc}: {'PASS' if row['ok'] else 'FAIL ' + row['why']}")
        if not row['ok']:
            return [(sc, case)]
    return []


def reanalyze():
    for blk in ('SMOKE', 'M', 'X'):
        path = os.path.join(ROOT, f'runs-{blk}.csv')
        rows = X.rows_of(path)
        if not rows:
            continue
        out = []
        for r in rows:
            D.CUR[0] = r['scenario']
            X.log(f"reanalyze {r['tag']}")
            out.append(D.analyze(dict(r), r['case'], r['scenario'], r['tag']))
        os.replace(path, path + '.before-reanalyze')
        for r in out:
            X.append(path, X.COLS, r)


def builds():
    """The identity of what runs: sha256 of the binaries and libraries, the source commits."""
    lib = '/homes/ofekdg/dpdk-eval/prom-o3el-ppw1/lib/x86_64-linux-gnu'
    cmd = (f'cd {REPO} && git log -1 --format="musq-testapp %H %s" && '
           f'git -C /homes/ofekdg/prom-dpdk log -1 --format="prom-dpdk elastic-layout %H %s" elastic-layout && '
           f'sha256sum {REPO}/{D.BUILDS[0]}/musq-testapp {lib}/dpdk/pmds-26.0/librte_net_mlx5.so.26.0 '
           f'{lib}/librte_net_mlx5.so.26.0 2>/dev/null; '
           f'ethtool -i {X.IFACE} | grep -E "^(driver|firmware)"')
    req = (f'cd {REPO} && sha256sum build-esphw/musq-testapp && LC_ALL=C sh -c "cat src/* scripts/run.sh" | md5sum')
    out = X.on(None, cmd).stdout + f'{X.REQ}:\n' + X.on(X.REQ, req).stdout + 'danger51 sources: ' + \
        X.on(None, f'cd {REPO} && LC_ALL=C sh -c "cat src/* scripts/run.sh" | md5sum').stdout
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', choices=['plan', 'dry', 'preflight', 'sqn', 'smoke', 'run', 'rerun', 'reanalyze'])
    a = ap.parse_args()
    os.makedirs(X.RAW, exist_ok=True)
    if a.mode == 'plan':
        for sc in ORDER:
            s = D.SCEN[sc]
            print(f"{sc:6s} T {s['T']:2d} s  flows {','.join(s['ips']):16s} start {s['start']:6s} gate {s['gate']:6s} "
                  f"{'policy' if sc in POLICY else 'reconf ' + s['reconf']:44s} rates {D.steps_arg(sc)}")
        t = sum(D.SCEN[sc]['T'] + 20 for sc, _c, _r in plan())
        print(f'campaign: {len(plan())} runs ({len(ORDER)} scenarios x {len(CASES)} cases x {len(REPS)}), '
              f'about {t / 60:.0f} min without firmware resets; smoke: {len(SMOKE)} runs')
        return 0
    if a.mode == 'dry':
        return 1 if D.dry() else 0
    if a.mode == 'reanalyze':
        reanalyze()
        return 0
    if a.mode == 'sqn':
        X.init_sqns()
        print(f"highest SQN since the boot or the last firmware reset: {X.sqn['max'] and hex(X.sqn['max'])}; "
              f"limit {X.SQN_LIMIT:#x}, {X.SQN_STEP:#x} a start at least")
        return 0
    if D.preflight():
        return 1
    if a.mode == 'preflight':
        print(builds())
        return 0
    X.sqn['reset'] = True  # gated (X.reset_allowed): only when the SQN guard needs it, no VF, michlpd idle
    X.init_sqns()
    X.log(f"m12 {a.mode}: highest SQN since boot/reset {X.sqn['max'] and hex(X.sqn['max'])}")
    if a.mode in ('smoke', 'run'):
        with open(os.path.join(ROOT, 'builds.txt'), 'a') as f:
            f.write(f'== {a.mode}\n' + builds())
    try:
        if a.mode == 'smoke':
            return 1 if smoke() else 0
        return X.run_blocks(['X'] if a.mode == 'rerun' else ['M'])
    except (X.BlockStop, X.Fatal) as e:
        X.log(f'STOPPED: {e}')
        return 2


if __name__ == '__main__':
    sys.exit(main())
