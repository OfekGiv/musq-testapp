#!/usr/bin/env python3
"""sw-sq stride with a waiting doorbell lock against today's try-lock: one ring of 2, 4 and 8 lanes, 2026-12-02.

  wait.py plan | dry | preflight | smoke | run [--blocks M,W,L,I,H] [--until HH:MM] [--fw-reset]

The user: "I want to test two new versions of sw solutions. One is similar to swsq stride, but this one waits on the
doorbell lock. It continues posting new WQEs only after submitting the previous with their doorbell. [...] Lets start
with the first version". Agreed: a queue waits for the lock, rings every written slot up to the first one a neighbour
has not written yet, unlocks and goes on (it does not wait for its neighbours' slots); measured as finding 74's lanes
scaling, with today's stride measured again the same day.

Cases (finding 74's sw-sq command lines; only the PMD library differs):
  swsq1x2 / 1x4 / 1x8    today's code: try-lock, a loser leaves its slots to the holder, which re-checks after its
                         unlock (MUSQ_BUILD=o3sn, MLX5_SW_SQ_LOCK 0)
  swsqw1x2 / 1x4 / 1x8   the waiting lock: every queue takes a ticket, waits its turn and rings before it posts again
                         (MUSQ_BUILD=o3snlk2, MLX5_SW_SQ_LOCK 2). The completion pass only tries the lock; one that
                         found it taken is made by the same queue under its next doorbell turn
                         (MLX5_SW_SQ_COMP_OWED, the user's choice of 20:55 after the first smoke: with the pass only
                         trying, 8 queues in immediate mode completed once per 256 bursts and claims were refused;
                         that smoke is in smoke1-runs.csv and raw/smoke1/)
One flow (one SA, 16 connections), 128 B at the application, burst 32, the plain responder loop, the PMD reads the SN
and places by it (--sn-recovery pmd --sn-source pmd). Blocks, as finding 74's:
  M  strict maxima (3 of 3), no work and NAT; at each maximum two counter runs and one perf record run
  W  strict maxima with 1 us of work a packet
  L  the load ladder 3, 6, 12, 24 Mpps in all, no work, two runs a point
  I  the same ladder with --tx-mode immediate on the DUT (a send pass per RX burst)
  H  the ladder once more, accumulate and immediate, on the builds with the lock's histograms (o3snlk0s, o3snlk2s:
     cycles the lock is held, cycles waited for it, cycles from a slot's publish to its doorbell); one run a point,
     not for maxima (two rdtsc a pass)
A run with any response out of order fails. A run whose DUT log names another lock than its case's, or other mbuf
pools than finding 74's, stops the campaign.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO = '/homes/ofekdg/musq-testapp'
EVAL = '/homes/ofekdg/dpdk-eval'
sys.path.insert(0, os.path.join(REPO, 'docs/results/lanes-scaling-2026-12-02/harness'))
_argv, sys.argv = sys.argv, [sys.argv[0]]
import lanes as L  # noqa: E402  (finding 74's harness: the cases, the blocks, the smoke's checks, the order gate)
sys.argv = _argv

K, O, S, C = L.K, L.O, L.S, L.C
# everything goes to this campaign
C.ROOT = K.ROOT = ROOT
C.RESETS = os.path.join(ROOT, 'fw-resets.log')
O.RAW = K.RAW = L.RAW = RAW = os.path.join(ROOT, 'raw')
O.STATE = os.path.join(ROOT, 'state.json')
O.RUNS = os.path.join(ROOT, 'runs.csv')
O.LOG = S.LOG = os.path.join(ROOT, 'wait.log')
K.POINTS = os.path.join(ROOT, 'points.csv')
HIST = os.path.join(ROOT, 'hist.csv')
log = K.log

NS = (2, 4, 8)
BASE = {f'swsqw1x{n}': f'swsq1x{n}' for n in NS}            # the waiting lock runs finding 74's sw-sq line
CASES = [c for n in NS for c in (f'swsq1x{n}', f'swsqw1x{n}')]
# (build, build with the histograms, the PMD's name of the lock, MLX5_SW_SQ_LOCK)
BUILD = {'try': ('o3sn', 'o3snlk0s', 'ttas + re-check', 0),
         'wait': ('o3snlk2', 'o3snlk2s', 'ticket (waiting), the holder completes', 2)}
POOL = {2: 32767, 4: 65535, 8: 131071}                      # the group's one pool, as finding 74 ran it
HIST_N = 24
HIST_NAMES = ('db_hold', 'comp_hold', 'db_wait', 'lag')
K.C_LABEL.update({**{f'swsq1x{n}': f'sw-sq 1x{n}, try-lock' for n in NS},
                  **{f'swsqw1x{n}': f'sw-sq 1x{n}, waiting lock' for n in NS}})
K.CORES.update({f'swsqw1x{n}': n for n in NS})
L.CASES = CASES
# where a search starts: finding 74's maxima of sw-sq stride, for both locks
for n, (w0, nat, w1) in {2: (33.5, 22.75, 1.84), 4: (43.5, 43.5, 3.65), 8: (41.0, 41.0, 7.3)}.items():
    for name in (f'swsq1x{n}', f'swsqw1x{n}'):
        L.START.update({(name, 'w0'): w0, (name, 'nat'): nat, (name, 'w1'): w1})
_mk = L.mk


def parts(name):
    """A smoke test's name may carry a mode: <case>@imm, <case>@hist, <case>@hist-imm."""
    case, _, mode = name.partition('@')
    return case, 'imm' in mode, 'hist' in mode


def mk(name, work, rate, burst=32, block='M', immediate=False, hist=False):
    case, imm, hst = parts(name)
    immediate, hist = immediate or imm, hist or hst
    lock = 'wait' if case in BASE else 'try'
    build, build_hist, lock_name, lock_no = BUILD[lock]
    c = _mk(BASE.get(case, case), work, rate, burst, block, immediate)
    cid = f'{case}_{work}_b{burst}' + ('_imm' if immediate else '') + ('_hist' if hist else '')
    return dict(c, id=cid, case=case, build=build_hist if hist else build, lock=lock_no, lock_name=lock_name,
                lock_stats='on' if hist else 'off', immediate=int(immediate))


K.mk = L.mk = mk
L.cores_of = lambda name: int(parts(name)[0].rsplit('x', 1)[1])
L.smoke_tests = lambda: ([(n, 'w0') for n in CASES]
                         + [('swsqw1x4', 'nat'), ('swsqw1x8', 'w1'), ('swsqw1x2@imm', 'w0'), ('swsq1x8@imm', 'w0'),
                            ('swsqw1x8@imm', 'w0'), ('swsq1x2@hist', 'w0'), ('swsqw1x2@hist', 'w0'),
                            ('swsqw1x8@hist-imm', 'w0')])

STOP_LINE = re.compile(r'Tx queue (\d+) sw-sq: (\d+) doorbell rings by the re-check after an unlock, (\d+) rings, '
                       r'(\d+) busy')
LOCK_LINE = re.compile(r'sw_sq group \d+: doorbell (.+?) \(MLX5_SW_SQ_LOCK (\d)\), lock stats (on|off)')
HELD_LINE = re.compile(r'Tx queue (\d+) sw-sq lock .+?: (\d+) completion passes made under a doorbell turn')
HIST_LINE = re.compile(r'Tx queue (\d+) sw-sq hist (\w+):((?: \d+)+)')
O.COLS = O.COLS + ['case', 'build', 'lock', 'lock_stats', 'immediate', 'pool_mbufs', 'db_rechecks', 'db_rings_stop',
                   'db_busy_stop', 'comp_held_stop']
HIST_COLS = ['tag', 'case', 'lock', 'immediate', 'target_mpps', 'pass', 'queue', 'hist'] + [f'b{i}' for i in
                                                                                             range(HIST_N)]
_run_one = O.run_one


def hists(text):
    """{(queue, name): [counts]} of the lock's histograms the PMD logs at port stop (MLX5_SW_SQ_LOCK_STATS)."""
    return {(int(q), name): [int(x) for x in counts.split()] for q, name, counts in HIST_LINE.findall(text)}


def run_one(c, rate, tag, pf, **kw):
    """Finding 74's run, with what the PMD says of its lock. Another lock than the case's, other pools than
    finding 74's or (in a histogram run) no histograms stop everything: the run would not be the case."""
    row = _run_one(c, rate, tag, pf, **kw)
    if kw.get('idle'):
        return row
    text = open(os.path.join(RAW, f'dut_{tag}.log'), errors='replace').read()
    lock = LOCK_LINE.findall(text)
    want = (c['lock_name'], str(c['lock']), c['lock_stats'])
    if len(lock) != 1 or lock[0] != want:
        raise C.Fatal(f"{tag}: the PMD's lock is {lock or 'not logged'}, {want} expected (MUSQ_BUILD={c['build']})")
    pools = [int(x) for x in re.findall(r'mempool \S+: (\d+) mbufs', text)]
    if pools != [POOL[c['n']]]:
        raise C.Fatal(f"{tag}: the DUT made pools {pools}, one of {POOL[c['n']]} expected")
    stop = STOP_LINE.findall(text)
    row.update(case=c['case'], build=c['build'], lock=c['lock'], lock_stats=c['lock_stats'],
               immediate=c['immediate'], pool_mbufs=pools[0])
    if len(stop) == c['n']:                                  # the queues' own totals, logged at port stop
        row.update(db_rechecks=sum(int(s[1]) for s in stop), db_rings_stop=sum(int(s[2]) for s in stop),
                   db_busy_stop=sum(int(s[3]) for s in stop))
    else:
        log(f"   {tag}: {len(stop)} of {c['n']} queues logged their doorbell counters at port stop")
    held = HELD_LINE.findall(text)                           # waiting lock: completion passes under a doorbell turn
    if len(held) == c['n']:
        row.update(comp_held_stop=sum(int(h[1]) for h in held))
    if c['lock_stats'] == 'on':
        h = hists(text)
        missing = [(q, name) for q in range(c['n']) for name in HIST_NAMES if len(h.get((q, name), [])) != HIST_N]
        if missing:
            raise C.Fatal(f'{tag}: no histogram of {missing[:4]} in the DUT log')
        for (q, name), counts in sorted(h.items()):
            O.append(dict(tag=tag, case=c['case'], lock=c['lock'], immediate=c['immediate'], target_mpps=rate,
                          **{'pass': row['pass'], 'queue': q, 'hist': name},
                          **{f'b{i}': v for i, v in enumerate(counts)}), HIST, HIST_COLS)
    return row


O.run_one = run_one


def h_cases():
    """All cases at one rate and mode, then the next."""
    return [dict(mk(n, 'w0', r, 32, 'H', imm, hist=True), id=f"{n}_w0_r{r}{'_imm' if imm else ''}_hist")
            for imm in (False, True) for r in L.LADDER for n in CASES]


def block_H():
    for c in h_cases():
        tag = f"H_{c['id']}"
        row = K.run_at(c, c['rate'], tag, 0, phase='fixed', rep=1, evset='A')
        if not row['pass_']:
            log(f"{tag}: invalid ({row['limit']}); its histograms stay in hist.csv marked as not passed")


def forms():
    return ([mk(n, w, L.START[(n, w)], 32) for n, w in L.m_points() + L.w_points()]
            + [c for c in L.l_cases(True) if c['rate'] == L.LADDER[0]]
            + [c for c in h_cases() if c['rate'] == L.LADDER[0] and not c['immediate']])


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


_preflight = L.preflight
PMD_SRC = f'{EVAL}/src-elastic/drivers/net/mlx5'


def preflight():
    """Finding 74's preflight, and the builds of this campaign: each app binary newer than src/, each PMD library
    newer than the PMD's sources."""
    probs = list(_preflight())
    for build in sorted({b for pair in BUILD.values() for b in pair[:2]}):
        app = os.path.join(REPO, f'build-ppw1-{build}', 'musq-testapp')
        lib = f'{EVAL}/prom-{build}-ppw1/lib/x86_64-linux-gnu/dpdk/pmds-26.0/librte_net_mlx5.so.26.0'
        for what, path, src, pat in (('app', app, f'{REPO}/src', '*.[ch]pp'), ('PMD', lib, PMD_SRC, '*.[ch]')):
            newer = (C.on(None, f'find {src} -maxdepth 1 -newer {path} -name "{pat}" | head -1').stdout.strip()
                     if os.path.exists(path) else 'it is not built')
            if newer:
                probs.append(f'danger51: the {what} of MUSQ_BUILD={build} is stale ({newer})')
                log('preflight: ' + probs[-1])
    if not probs:
        log(f"preflight ({', '.join(sorted({b for pair in BUILD.values() for b in pair[:2]}))}): both hosts ready")
    return probs


K.preflight = preflight


def plan(per_run=15.5):
    tot = len(L.smoke_tests())
    print(f'smoke {tot} runs')
    for blk, pts in (('M', L.m_points()), ('W', L.w_points())):
        runs = len(pts) * 11
        tot += runs
        print(f'block {blk}: {len(pts)} strict searches of about 8 runs with 3 counter / sampled runs each: about '
              f'{runs} runs, {runs * per_run / 60:.0f} min')
        for n, w in pts:
            st = L.START[(n, w)]
            print(f'  {n:9s} {w:4s} from {st:.2f} Mpps, resolution {S.resolution(st):g}')
    for blk, runs, what in (('L', 2 * len(L.l_cases()), 'no work, 2 runs a point'),
                            ('I', 2 * len(L.l_cases(True)), 'the same with --tx-mode immediate'),
                            ('H', len(h_cases()), 'histogram builds, accumulate and immediate, 1 run a point')):
        tot += runs
        print(f"block {blk}: {len(CASES)} cases at {', '.join(map(str, L.LADDER))} Mpps, {what}: {runs} runs, "
              f'{runs * per_run / 60:.0f} min')
    print(f'in all about {tot} runs, {tot * per_run / 60:.0f} min at {per_run} s a run')


K.BLOCKS['H'] = block_H
K.smoke, K.dry, K.plan = L.smoke, dry, plan

if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'run' and '--blocks' not in sys.argv:
        sys.argv += ['--blocks', 'M,W,L,I,H']
    K.main()
