#!/usr/bin/env python3
"""Why one mu_sq ring of 8 lanes sends 34 Mpps where 4 lanes send 43.5: the lanes, the ring's depth or the mbuf
pools? 2026-12-02, after finding 74.

  pool8.py plan | dry | preflight | smoke | run [--until HH:MM] [--fw-reset]

Finding 74's mu_sq 1x8 ran `--txd 32768` (4096 slots a lane). Under the plain loop the app gives every lcore a pool
of its own, sized from --txd as if the lcore could hold the whole ring (bringup.cpp pool_size_for): 8 pools of
65,535 mbufs, 524 K in all, where mu_sq 1x4 has 4 x 32,767 and sw-sq 1x8 one pool of 131,071. Finding 33 saw a
262 K pool slow the NIC's sending from a shared SQ. Findings 16 and 18 measured an 8-lane ring of 8192 slots (so 8
pools of 16,383) at 41.5-42.5 Mpps.

The cases are finding 74's musq1x8 and swsq1x8 command lines, no work, with only --txd and --pool-size changed:
  musq1x8_t32k          --txd 32768, pools as derived (8 x 65,535)            finding 74's point again
  musq1x8_t32k_p16k     --txd 32768 --pool-size 16383 (8 x 16,383)            the deep ring with small pools
  musq1x8_t8k           --txd 8192, pools as derived (8 x 16,383)             the shallow ring (findings 16, 18)
  musq1x8_t8k_p64k      --txd 8192 --pool-size 65535 (8 x 65,535)             the shallow ring with large pools
  swsq1x8_t32k          --txd 32768, pool as derived (1 x 131,071)            finding 74's point again
  swsq1x8_t32k_p512k    --txd 32768 --pool-size 524287 (1 x 524,287)          sw-sq with mu_sq's amount of mbufs
Block D: the strict maximum (3 of 3) of each. No counter or sampled runs. A run with any response out of order
fails; a run whose DUT log does not show the pools above stops the campaign.

Block E (asked for later the same evening, `--blocks E`): finding 74's chart has mu_sq 1x8 through NAT and with
1 us of work a packet only with the large pools. The same searches with musq1x8_t32k_p16k (finding 74's command
line and `--pool-size 16383`), and the two counter runs finding 74 has at every maximum, also at this case's no-work
maximum of block D. No sampled runs. `analyze_lanes.py` of finding 74 takes these points in place of its own.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO = '/homes/ofekdg/musq-testapp'
sys.path.insert(0, os.path.join(REPO, 'docs/results/lanes-scaling-2026-12-02/harness'))
_argv, sys.argv = sys.argv, [sys.argv[0]]
import lanes as L  # noqa: E402  (finding 74's harness: the cases, the smoke's checks, the order gate)
sys.argv = _argv

K, O, S, C = L.K, L.O, L.S, L.C
# everything goes to this campaign
C.ROOT = K.ROOT = ROOT
C.RESETS = os.path.join(ROOT, 'fw-resets.log')
O.RAW = K.RAW = L.RAW = RAW = os.path.join(ROOT, 'raw')
O.STATE = os.path.join(ROOT, 'state.json')
O.RUNS = os.path.join(ROOT, 'runs.csv')
O.LOG = S.LOG = os.path.join(ROOT, 'pool8.log')
K.POINTS = os.path.join(ROOT, 'points.csv')
log = K.log

# case: (finding 74's case, --txd, --pool-size or None, pools, mbufs a pool, where the search starts, label)
SPEC = {
    'musq1x8_t32k': ('musq1x8', 32768, None, 8, 65535, 34.0, 'mu_sq 1x8, ring 32768, pools 8 x 65,535 (derived)'),
    'musq1x8_t32k_p16k': ('musq1x8', 32768, 16383, 8, 16383, 42.0, 'mu_sq 1x8, ring 32768, pools 8 x 16,383'),
    'musq1x8_t8k': ('musq1x8', 8192, None, 8, 16383, 42.0, 'mu_sq 1x8, ring 8192, pools 8 x 16,383 (derived)'),
    'musq1x8_t8k_p64k': ('musq1x8', 8192, 65535, 8, 65535, 34.0, 'mu_sq 1x8, ring 8192, pools 8 x 65,535'),
    'swsq1x8_t32k': ('swsq1x8', 32768, None, 1, 131071, 41.0, 'sw-sq 1x8, ring 32768, pool 131,071 (derived)'),
    'swsq1x8_t32k_p512k': ('swsq1x8', 32768, 524287, 1, 524287, 41.0, 'sw-sq 1x8, ring 32768, pool 524,287'),
}
CASES = list(SPEC)
K.C_LABEL.update({n: s[6] for n, s in SPEC.items()})
K.CORES.update({n: 8 for n in SPEC})
_mk = L.mk


def mk(name, work, rate, burst=32, block='D', immediate=False):
    base, txd, pool, pools, mbufs, _, _ = SPEC[name]
    c = _mk(base, work, rate, burst, block, immediate)
    old = ' --txd 32768'
    assert c['dut'].count(old) == 1 and '--pool-size' not in c['dut']
    dut = c['dut'].replace(old, f' --txd {txd}' + (f' --pool-size {pool}' if pool else ''))
    return dict(c, id=f'{name}_{work}_b{burst}', case=name, txd=txd, dut=dut, pools=pools, pool_mbufs=mbufs,
                pool_opt=pool or 0)


K.mk = L.mk = mk
L.cores_of = lambda name: 8
L.smoke_tests = lambda: [(n, 'w0') for n in CASES]

O.COLS = O.COLS + ['pools', 'pool_mbufs', 'pool_opt']
_run_one = O.run_one


def run_one(c, rate, tag, pf, **kw):
    """Finding 74's run with the pools the DUT made; pools other than the case's stop everything."""
    row = _run_one(c, rate, tag, pf, **kw)
    text = open(os.path.join(RAW, f'dut_{tag}.log'), errors='replace').read()
    got = [int(x) for x in re.findall(r'mempool \S+: (\d+) mbufs', text)]
    if 'pools' in c and (len(got) != c['pools'] or set(got) != {c['pool_mbufs']}):
        raise C.Fatal(f"{tag}: the DUT made pools {got}, {c['pools']} x {c['pool_mbufs']} expected")
    row.update(pools=len(got), pool_mbufs=got[0] if got else '', pool_opt=c.get('pool_opt', ''))
    return row


O.run_one = run_one
_run_at = K.run_at


SKIP = {'counters', 'sampled'}


def run_at(c, rate, tag, pf, **kw):
    """Block D: no counter and no sampled run at a maximum, the question is the rate. Block E: the counter runs."""
    if kw.get('phase') in SKIP:
        return {}
    return _run_at(c, rate, tag, pf, **kw)


K.run_at = run_at


# block E: (case, work, where the search starts): sw-sq 1x8's NAT maximum and finding 74's 1 us maximum of mu_sq 1x8
E_CASE = 'musq1x8_t32k_p16k'
E_POINTS = [(E_CASE, 'nat', 41.0), (E_CASE, 'w1', 7.4)]
ONLY_E = '--blocks' in sys.argv and sys.argv[sys.argv.index('--blocks') + 1] == 'E'
if ONLY_E:
    L.smoke_tests = lambda: [(n, w) for n, w, _ in E_POINTS]


def forms():
    if ONLY_E:
        return [mk(n, w, st, 32) for n, w, st in E_POINTS]
    return [mk(n, 'w0', SPEC[n][5], 32) for n in CASES]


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


def plan(per_run=15.5):
    if ONLY_E:
        print(f'smoke: {len(E_POINTS)} runs ({E_CASE} through NAT at 16 Mpps, with 1 us of work at 4)')
        for n, w, st in E_POINTS:
            print(f'  {n:20s} {K.W_LABEL[w]:13s} from {st:g} Mpps, resolution {S.resolution(st):g}')
        runs = len(E_POINTS) * (7 + 2) + 2 + len(E_POINTS)
        print(f'block E: {len(E_POINTS)} strict searches of about 7 runs, 2 counter runs at each maximum and 2 at the '
              f'no-work maximum of block D: with the smoke about {runs} runs, {runs * per_run / 60:.0f} min at '
              f'{per_run} s a run')
        return
    print(f'smoke: {len(CASES)} runs (every case at 16 Mpps)')
    for n in CASES:
        st = SPEC[n][5]
        print(f'  {n:20s} {K.C_LABEL[n]:52s} from {st:g} Mpps, resolution {S.resolution(st):g}')
    runs = len(CASES) * 7 + len(CASES)
    print(f'block D: {len(CASES)} strict searches of about 7 runs: with the smoke about {runs} runs, '
          f'{runs * per_run / 60:.0f} min at {per_run} s a run')


def block_D():
    for n in CASES:
        K.strict(n, 'w0', 32, SPEC[n][5])


def block_E():
    global SKIP
    SKIP = {'sampled'}
    try:
        for n, w, st in E_POINTS:
            K.strict(n, w, 32, st)
        # the no-work maximum of block D: its two counter runs, as strict() makes them
        pt = next((r for r in K.rows_of(K.POINTS) if r['case'] == E_CASE and r['work'] == 'w0'), None)
        if not pt:
            raise C.BlockStop(f'{E_CASE} has no no-work point: block D first')
        mx = float(pt['max_mpps'])
        c = mk(E_CASE, 'w0', mx, 32, 'S')
        for ev in 'AB':
            K.run_at(c, mx, f'S_{E_CASE}_w0_b32_pf0_r{mx:g}_perf{ev}', 0, phase='counters', rep=0, evset=ev)
    finally:
        SKIP = {'counters', 'sampled'}


K.BLOCKS.clear()
K.BLOCKS['D'] = block_D
K.BLOCKS['E'] = block_E
K.smoke, K.dry, K.plan = L.smoke, dry, plan

if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'run' and '--blocks' not in sys.argv:
        sys.argv += ['--blocks', 'D']
    K.main()
