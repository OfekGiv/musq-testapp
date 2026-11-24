#!/usr/bin/env python3
"""Stage S4 on the NIC, 2026-11-24: the policy takes the steps itself (--el-policy) under the dynamic traffic of
finding 58 (the same requester rate schedules and starting layouts; no --reconf).

Scenarios (t in seconds from the first packet; A = 1.1.1.1, B = 1.1.1.2, each one SA of 256 connections):
  (The policy stamps its decisions up to 0.1 s early, see E3: the windows below start 0.15 s before the step.)
  pcj    group 0 on 1 core, group 1 off. A 10, 16 at 3, 30 at 7, 38 at 11 Mpps.
         Expected: 1 > 2 cores within 0.5 s of 3 s, 2 > 4 within 0.5 s of 7 s, nothing else.
  pcjl   the same start. A 10, 28 at 3 (beyond one core).
         Expected: 1 > 2 cores within 0.3 s of 3 s; nothing lost from 4 s on.
  pmig   group 0 on 4 cores, group 1 off. A 18; B joins at 3 with 18 (both on ring 0); both 30 at 11.
         Expected: nothing before 11 s (36 Mpps fit the ring); within 0.5 s of 11 s group 1 comes on and one flow
         moves there; ring 0 relearns 1-2.5 s later; nothing lost from 12 s on.
  prss   group 0 on 4 cores, group 1 off. A 30, 55 at 3 (beyond the ring), 30 at 9.
         Expected: to RSS within 0.5 s of 3 s, kept at the check, never back (growth only); nothing lost from 4 s on.
  pcalm  group 0 on 4 cores, group 1 off. A 20, 30 at 2 Mpps, 8 s (well within 4 cores and the ring).
         Expected: no decision at all.
The rest as finding 58's harness (../../elastic-dyn-2026-11-24/harness/dyn.py, imported): musq2x4 and swsq2x4s, the
same DUT options with --el-gate fast (finding 58: the better gate for leaving an overloaded ring) and --el-policy
instead of --elastic-start ... --reconf; requester --rps-steps, --rx-steer rss, --sport 1025-1280, 162 B.

Block R (the same day, after finding 59): the same 20 runs with the policy's two refinements (a move decided on its
first hot window takes all of the new group's cores; the port's RX loss is charged only to saturated groups):
  pol.py smoke2 (DYN_SMOKE_SUFFIX=_r) | run2 (block R, runs-R.csv)

  pol.py dry | plan | preflight | smoke | run | reanalyze | smoke2 | run2
"""
import argparse
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO = '/homes/ofekdg/musq-testapp'
sys.path.insert(0, os.path.join(REPO, 'docs/results/elastic-dyn-2026-11-24/harness'))
import dyn as D  # noqa: E402

X = D.X
X.ROOT = D.ROOT = ROOT
X.RAW = os.path.join(ROOT, 'raw')
X.STATE = os.path.join(ROOT, 'state.json')
X.RESETS = os.path.join(ROOT, 'fw-resets.log')
A, B = X.FLOW_IPS

D.SCEN.update({
    'pcj': dict(ips=(A,), start='1,off', steps=((0, (10,)), (3, (16,)), (7, (30,)), (11, (38,))), T=14),
    'pcjl': dict(ips=(A,), start='1,off', steps=((0, (10,)), (3, (28,))), T=11),
    'pmig': dict(ips=(A, B), start='4,off', steps=((0, (18, 0)), (3, (18, 18)), (11, (30, 30))), T=14),
    'prss': dict(ips=(A,), start='4,off', steps=((0, (30,)), (3, (55,)), (9, (30,))), T=14),
    'pcalm': dict(ips=(A,), start='4,off', steps=((0, (20,)), (2, (30,))), T=8),
})
for _s in D.SCEN.values():
    _s.setdefault('gate', 'fast')
    _s.setdefault('reconf', '')
ORDER = ('pcj', 'pcjl', 'pmig', 'prss', 'pcalm')
SMOKE = ('pcalm', 'pcj', 'pmig', 'prss')
D.ORDER, D.SMOKE = ORDER, SMOKE
POLICY = ' --el-policy'


def dut_extra(sc):
    return D.BASE + f" --elastic-start {D.SCEN[sc]['start']} --el-gate fast" + POLICY


D.dut_extra = dut_extra

RE_DEC = re.compile(r'elastic policy: ([\d.]+) s: group (\d) (.*?) \(rx ([\d.]+), sent ([\d.]+), refused ([\d.]+), lost '
                    r'([\d.]+) Mpps, ([\d.]+) pkts a burst, (\d+) % full\): (.*)')
RE_SUM = re.compile(r'elastic policy: (\d+) decision\(s\), (\d+) switch\(es\) to RSS undone')


def decisions(text):
    """The policy's decision lines of a DUT log (the DUT's step lines are in the row's events, dyn.steps_of)."""
    return [dict(t=float(m[1]), g=int(m[2]), why=m[3], rx=float(m[4]), sent=float(m[5]), refused=float(m[6]),
                 lost=float(m[7]), burst=float(m[8]), full=int(m[9]), act=m[10].strip())
            for m in RE_DEC.finditer(text)]


# The policy's clock starts when the main lcore first sees a packet (its 100 ms tick), up to 0.1 s after the
# requester's zero: a decision is stamped up to 0.1 s early. The earliest accepted time of a decision on the step at
# 3 s is therefore 2.85 s (E3), and so on.
E3 = 2.85


def check(sc, row, ev, dwl, rwl, text, fin):
    """The scenario's expectations (the docstring), on the policy's decisions and on the windows wholly inside
    each phase (dyn.inside)."""
    s = D.SCEN[sc]
    T, nf = s['T'], len(s['ips'])
    why = []
    lost = lambda a, b: D.inside(dwl, a, b, ('lost',))  # noqa: E731
    ref = lambda a, b: D.inside(dwl, a, b, ('ref0', 'ref1'))  # noqa: E731
    sent = lambda a, b: D.inside(rwl, a, b, [f'req_sent{x}' for x in range(nf)])  # noqa: E731
    got = lambda a, b: D.inside(rwl, a, b, [f'resp_matched{x}' for x in range(nf)])  # noqa: E731

    def clean(a, b, what):
        if lost(a, b) > X.STRAY or ref(a, b) > 0:
            why.append(f'{what} (s {a}-{b}): RX lost {lost(a, b):.0f}, refused {ref(a, b):.0f}')
        if sent(a, b) and got(a, b) < 0.999 * sent(a, b):
            why.append(f'{what} (s {a}-{b}): the requester matched {100 * got(a, b) / sent(a, b):.2f} %')

    errs = D.RE_ERR.findall(text)
    if errs:
        why.append('step errors: ' + ', '.join(sorted(set(errs))))
    if int(row['stranded']) > 0:
        why.append(f"stranded {row['stranded']}")
    allp = decisions(text)
    dec = [e for e in allp if e['why'] != 'RSS checked' and not e['act'].startswith('stays')]
    acts = [(round(e['t'], 2), e['g'], e['act']) for e in dec]
    first = lambda pat: next((e['t'] for e in dec if re.search(pat, e['act'])), None)  # noqa: E731
    ends = {int(m[0]): m for m in D.RE_END.findall(text)}
    in_step = lambda g: g in ends and ends[g][3] == ends[g][4] and ends[g][6] == 'equal'  # noqa: E731
    if sc == 'pcj':
        t1, t2 = first(r'^1 -> 2 cores'), first(r'^2 -> 4 cores')
        core_steps = [a for a in acts if 'cores' in a[2] and '->' in a[2]]
        if t1 is None or not E3 <= t1 <= 3.5 or t2 is None or not E3 + 4 <= t2 <= 7.5 or len(core_steps) != 2:
            why.append(f'decisions {acts}')
        if [a for a in acts if 'cores' not in a[2] and not a[2].startswith('align')]:
            why.append(f'other decisions {acts}')
    elif sc == 'pcjl':
        t1 = first(r'^1 -> 2 cores')
        if t1 is None or not E3 <= t1 <= 3.3:
            why.append(f'decisions {acts}')
        clean(4, T, 'from 4 s on')
        if [a for a in acts if 'RSS' in a[2] or 'moves' in a[2]]:
            why.append(f'other decisions {acts}')
    elif sc == 'pmig':
        if [a for a in acts if a[0] < E3 + 8]:
            why.append(f'decisions before 11 s: {acts}')
        tm = first(r'moves there')
        tr = first(r'^relearn')
        if tm is None or not E3 + 8 <= tm <= 11.5:
            why.append(f'no move within 0.5 s of 11 s: {acts}')
        if tr is None or tm is None or not tm + 1 <= tr <= tm + 2.5:
            why.append(f'no relearn 1-2.5 s after the move: {acts}')
        clean(0, 11, 'before 11 s')
        clean(12, T, 'from 12 s on')
        if not (in_step(0) and in_step(1)):
            why.append('a ring not in step at the end')
    elif sc == 'prss':
        tr = first(r'^to RSS')
        if tr is None or not E3 <= tr <= 3.5 or [a for a in acts if 'back to its ring' in a[2]]:
            why.append(f'decisions {acts}')
        if not any(e['why'] == 'RSS checked' and e['act'] == 'kept' for e in allp):
            why.append('the switch was not kept at the check')
        clean(0, 3, 'before 3 s')
        clean(4, T, 'from 4 s on')
        m = D.RE_MODES.search(text)
        if not m or m[1] != 'RSS,ring':
            why.append(f"modes at the end {m[1] if m else '?'}")
    elif sc == 'pcalm':
        if acts:
            why.append(f'decisions {acts}')
        clean(0, T, 'whole run')
    m = RE_SUM.search(text)
    if not m:
        why.append('no policy summary line')
    return why


D.check = check


X.BLOCKS['R'] = D.block('R')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', choices=['dry', 'plan', 'preflight', 'smoke', 'run', 'reanalyze', 'smoke2', 'run2'])
    a = ap.parse_args()
    os.makedirs(X.RAW, exist_ok=True)
    if a.mode == 'plan':
        for sc in ORDER:
            s = D.SCEN[sc]
            print(f"{sc:6s} T {s['T']:2d} s  flows {','.join(s['ips']):16s} start {s['start']:6s} rates {D.steps_arg(sc)}")
        print(f'campaign: {len(D.plan())} runs; smoke: {", ".join(SMOKE)} on musq2x4')
        return 0
    if a.mode == 'dry':
        return 1 if D.dry() else 0
    if a.mode == 'reanalyze':
        D.reanalyze()
        return 0
    if D.preflight():
        return 1
    if a.mode == 'preflight':
        return 0
    X.sqn['reset'] = True  # gated (X.reset_allowed): only when the SQN guard needs it, no VF, michlpd idle
    X.init_sqns()
    X.log(f"pol {a.mode}: highest SQN since boot/reset {X.sqn['max'] and hex(X.sqn['max'])}")
    try:
        if a.mode in ('smoke', 'smoke2'):
            return 1 if D.smoke() else 0
        return X.run_blocks(['R'] if a.mode == 'run2' else ['D'])
    except (X.BlockStop, X.Fatal) as e:
        X.log(f'STOPPED: {e}')
        return 2


if __name__ == '__main__':
    sys.exit(main())
