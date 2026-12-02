#!/usr/bin/env python3
"""One flow on RSS (1 core) and on one ring of 2, 4 and 8 lanes, mu_sq and sw-sq, 2026-12-02.

  lanes.py plan | dry | preflight | smoke | run [--blocks M,W,L,I] [--until HH:MM] [--fw-reset]

The user: "Lets now compare RSS1, {MUSQ1x2,MUSQ1x4,MUSQ1x8},{SWSQ1x2,SWSQ1x4,SWSQ1x8}. I expect the synchronization
cost to rise as more cores operate together. I am interested in max lossless throughput, latency, per cpu usage".

Finding 71's comparison (the same app: responder_loop, MUSQ_BUILD=o3sn, the PMD reads the SN and places by it, its
overload guard on) with the ring 2, 4 and 8 lanes wide:
  rss1                 RSS, 1 core (20): --doca-mode none --musq-group 0
  musq1x2 / 1x4 / 1x8  one mu_sq group of N lanes on N cores: --doca-mode esp_rr --musq-groups 1
  swsq1x2 / 1x4 / 1x8  the same on a software-shared SQ: --sw-sq N --sw-sq-stride
One flow (one SA, 16 connections), 128 B at the application, burst 32, accumulate mode. Work: w0 (--work header,
0 us) and nat. Blocks:
  M  strict maxima (3 of 3), the 7 cases x w0, nat; at each maximum two counter runs (perf stat over the whole run)
     and one perf record run
  W  strict maxima with 1 us of work a packet (w1: the requester's --service-time fixed:1000, which the DUT's
     --work header honours): the only work at which the cores, not the ring's TX, limit at 8 lanes. Resolution
     about 1 % of the rate
  L  the load ladder: every case at 3, 6, 12 and 24 Mpps in all, w0, two runs a point (one per counter set): latency
     and CPU against the load, and the cost of a packet at equal load a core (3 Mpps a core = rss1 at 3, 1x2 at 6,
     1x4 at 12, 1x8 at 24)
  I  the same ladder with --tx-mode immediate on the DUT (a send pass per RX burst instead of per 32 packets);
     only with --blocks ...,I
A run with any response out of order fails.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO = '/homes/ofekdg/musq-testapp'
sys.path.insert(0, os.path.join(REPO, 'docs/results/cost-1x2-2026-12-01/harness'))
_argv, sys.argv = sys.argv, [sys.argv[0]]
import cost as K  # noqa: E402  (finding 68's harness: one run, the strict search, the counters at the maximum)
sys.argv = _argv

O, S, C = K.O, K.S, K.C
# everything goes to this campaign
C.ROOT = K.ROOT = ROOT
C.RESETS = os.path.join(ROOT, 'fw-resets.log')
O.RAW = K.RAW = RAW = os.path.join(ROOT, 'raw')
O.STATE = os.path.join(ROOT, 'state.json')
O.RUNS = os.path.join(ROOT, 'runs.csv')
O.LOG = S.LOG = os.path.join(ROOT, 'lanes.log')
K.POINTS = os.path.join(ROOT, 'points.csv')
log = K.log

BUILD = 'o3sn'
PMD_ORDER = ' --sn-recovery pmd --sn-source pmd'
NS = (2, 4, 8)
RING = {f'{d}1x{n}': (d, n) for d in ('musq', 'swsq') for n in NS}
SYNC_DESIGN = {'musq': 'musq', 'swsq': 'stride'}       # the names of finding 66's harness
CASES = ['rss1'] + [f'{d}1x{n}' for d in ('musq', 'swsq') for n in NS]
WORKS = ('w0', 'nat')
K.WORK['w1'] = K.WORK['w0']                             # the request carries the time: 1 us
K.W_LABEL['w1'] = '1 us of work'
SERVICE = {'w1': ' --service-time fixed:1000'}
US_CYCLES = 2395                                        # the TSC rate of danger51, cycles a microsecond
LADDER = (3, 6, 12, 24)                                 # Mpps in all
K.C_LABEL.update({'rss1': 'RSS, 1 core', **{f'musq1x{n}': f'mu_sq 1x{n}' for n in NS},
                  **{f'swsq1x{n}': f'sw-sq 1x{n} (stride)' for n in NS}})
K.CORES.update({name: n for name, (_, n) in RING.items()})
_mk = K.mk


def cores_of(name):
    return RING[name][1] if name in RING else 1


def mk(name, work, rate, burst=32, block='M', immediate=False):
    """The case `name` with the work `work` at `rate` Mpps in all."""
    c = mk_base(name, work, rate, burst, block)
    c['req'] += SERVICE.get(work, '')
    if immediate:
        c['dut'] += ' --tx-mode immediate'
        c['design'] += '-imm'
    return c


def mk_base(name, work, rate, burst, block):
    if name == 'rss1':
        return dict(_mk('rss1', work, rate, burst, block), build=BUILD)
    d, n = RING[name]
    c = S.case_N(SYNC_DESIGN[d], n, burst, rate / n)
    tail, tb = ' --work header', f' --tx-burst {burst}'
    assert c['dut'].endswith(tail) and c['dut'].count(tb) == 1
    assert '--elastic' not in c['dut'] and '--sn-recovery' not in c['dut']
    # the ring keeps the flow's order in the PMD; the app's loop and its options are those of rss1
    dut = c['dut'][:-len(tail)].replace(tb, tb + PMD_ORDER) + K.WORK[work]
    return dict(c, block=block, id=f'{name}_{work}_b{burst}', case=name, work=work, burst=burst, rate=rate,
                rate_core=round(rate / n, 3), n=n, k=n, layout=f'1x{n}', txd=4096 * n, dut=dut,
                design=c['design'] + '-pmd', build=BUILD)


K.mk = mk
_dut_cmd = S.dut_cmd


def dut_cmd(c, csvp):
    cmd = _dut_cmd(c, csvp)
    assert 'MUSQ_BUILD=o3el ' in cmd
    return cmd.replace('MUSQ_BUILD=o3el ', f"MUSQ_BUILD={c.get('build', BUILD)} ")


S.dut_cmd = dut_cmd
_resolution = S.resolution


def resolution(rate):
    """The imported steps from 6 Mpps up (0.5 at >= 40, 0.25 at >= 20, 0.1); about 1 % of the rate below, for the
    maxima with 1 us of work (about 0.95 Mpps a core)."""
    return _resolution(rate) if rate >= 6 else 0.05 if rate >= 3 else 0.02 if rate >= 1.5 else 0.01


S.resolution = resolution

# more of each run in runs.csv: the whole RTT table, the PMD's order counters, the shared SQ's counters
RTT_MORE = {'Min us': 'rtt_min', 'Mean us': 'rtt_mean', 'p90 us': 'rtt_p90', 'p99.9 us': 'rtt_p999',
            'p99.99 us': 'rtt_p9999'}
S.RTT_ROWS.update(RTT_MORE)
SN_COLS = ['sn_gap_slots', 'sn_late', 'sn_foreign', 'sn_rebase', 'sn_skip_short']
S.CORE_M = tuple(S.CORE_M) + tuple(k for k in SN_COLS if k not in S.CORE_M)
SW_COLS = ['pkts_per_claim', 'claims_per_s', 'db_rings_per_claim', 'db_busy_frac', 'comp_calls_per_claim',
           'comp_busy_frac', 'tx_doorbells_per_pkt', 'sw_refused', 'sw_nops']
O.COLS = O.COLS + list(RTT_MORE.values()) + SN_COLS + SW_COLS
_run_one = O.run_one


def run_one(c, rate, tag, pf, **kw):
    """One run of the imported harness, with the columns above. Order is a gate: a judged run that passed on loss
    with any response out of order fails on ORDER."""
    row = _run_one(c, rate, tag, pf, **kw)
    if kw.get('idle'):
        return row
    q = S.req_parse(open(os.path.join(RAW, f'req_{tag}.log'), errors='replace').read())
    cores, secs, _, _ = S.per_core(os.path.join(RAW, f'dut_{tag}.csv'))
    m = S.measures(c, cores, secs, None)
    row.update({k: q.get(k) for k in RTT_MORE.values()})
    row.update({k: sum(v.get(k, 0) for v in cores.values()) for k in SN_COLS})
    row.update({k: m[k] for k in SW_COLS})
    if row['pass'] and int(float(row.get('flow_reorders') or 0)) > 0 and kw.get('perf') not in ('record', 'c2c'):
        row['pass'], row['limit'] = False, 'ORDER'
    return row


O.run_one = run_one

# where a search starts: finding 71's maxima at 2 lanes; at 4 and 8 lanes the one ring's TX is expected to limit
# (findings 39, 45: about 42 Mpps, a mu_sq ring of 8 lanes about 34). Only the number of ladder steps depends on it.
START = {('rss1', 'w0'): 31.5, ('rss1', 'nat'): 16.4,
         ('musq1x2', 'w0'): 40.0, ('musq1x2', 'nat'): 26.0, ('swsq1x2', 'w0'): 33.25, ('swsq1x2', 'nat'): 22.75,
         ('musq1x4', 'w0'): 42.0, ('musq1x4', 'nat'): 42.0, ('swsq1x4', 'w0'): 42.0, ('swsq1x4', 'nat'): 42.0,
         ('musq1x8', 'w0'): 34.0, ('musq1x8', 'nat'): 34.0, ('swsq1x8', 'w0'): 41.0, ('swsq1x8', 'nat'): 41.0,
         # 1 us of work: 2395 cycles + the packet's own 76 / 120 / 144 (finding 71), a little below full cores
         ('rss1', 'w1'): 0.95, ('musq1x2', 'w1'): 1.86, ('musq1x4', 'w1'): 3.7, ('musq1x8', 'w1'): 7.4,
         ('swsq1x2', 'w1'): 1.84, ('swsq1x4', 'w1'): 3.65, ('swsq1x8', 'w1'): 7.3}


def m_points():
    return [(n, w) for w in WORKS for n in CASES]


def w_points():
    return [(n, 'w1') for n in CASES]


def l_cases(immediate=False):
    """All cases at one rate, then the next rate."""
    blk, sfx = ('I', '_imm') if immediate else ('L', '')
    return [dict(mk(n, 'w0', r, 32, blk, immediate), id=f'{n}_w0_r{r}{sfx}') for r in LADDER for n in CASES]


def forms():
    return ([mk(n, w, START[(n, w)], 32) for n, w in m_points() + w_points()]
            + [c for c in l_cases(True) if c['rate'] == LADDER[0]])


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
    if not probs:
        log('preflight (o3sn): both hosts ready')
    return probs


K.preflight = preflight


def plan(per_run=15.5):
    tot = len(smoke_tests())
    print(f'smoke {tot} runs')
    for blk, pts in (('M', m_points()), ('W', w_points())):
        runs = len(pts) * 11
        tot += runs
        print(f'block {blk}: {len(pts)} strict searches of about 8 runs with 3 counter / sampled runs each: about '
              f'{runs} runs, {runs * per_run / 60:.0f} min')
        for n, w in pts:
            print(f'  {n:8s} {w:4s} from {START[(n, w)]:.2f} Mpps, resolution {S.resolution(START[(n, w)]):g}')
    runs = 2 * len(l_cases())
    tot += runs
    print(f"block L: {len(CASES)} cases at {', '.join(map(str, LADDER))} Mpps, no work, 2 runs a point: {runs} runs, "
          f'{runs * per_run / 60:.0f} min')
    print(f'in all about {tot} runs, {tot * per_run / 60:.0f} min at {per_run} s a run')
    print(f'block I (only when asked for): the ladder with --tx-mode immediate, {runs} runs, '
          f'{runs * per_run / 60:.0f} min more')


def smoke_tests():
    return [(n, 'w0') for n in CASES] + [('musq1x8', 'nat'), ('swsq1x4', 'nat'), ('rss1', 'w1'), ('swsq1x8', 'w1')]


def smoke():
    """Every case at 2 Mpps a core (rss1 at 3), stopping at the first failure."""
    failed = []
    orig = O.pf_prepare()
    for name, work in smoke_tests():
        n = cores_of(name)
        rate = 0.5 * n if work == 'w1' else 3 if name == 'rss1' else 2 * n
        c = mk(name, work, rate, 32, block='smoke')
        tag = f"smoke_{c['id']}"
        row = K.run_at(c, rate, tag, 0, phase='smoke', evset='A')
        bad = []
        text = open(os.path.join(RAW, f'dut_{tag}.log'), errors='replace').read()
        if row['limit'] or (row['whole_run_limit'] and not c['esp']):
            bad.append(f"not lossless or out of order: steady {row['limit'] or '-'}, whole run "
                       f"{row['whole_run_limit'] or '-'}")
        if int(float(row['active_cores'])) != n:
            bad.append(f"{row['active_cores']} cores received, {n} expected ({row['final_rx_per_core']})")
        share = [int(x) for x in row['final_rx_per_core'].split('/')]
        if n > 1 and max(share) - min(share) > 0.01 * (sum(share) / n):
            bad.append(f"the lanes' shares differ by more than 1 %: {row['final_rx_per_core']}")
        if float(row['perf_running_min'] or 0) < 99.9:
            bad.append(f"perf counted {row['perf_running_min']} % of the time")
        sent, got = int(float(row['req_sent'] or 0)), int(float(row['resp_matched'] or 0))
        if sent == 0 or sent - got > max(2000, sent // 10000):
            bad.append(f'requester sent {sent}, matched {got}')
        if int(float(row['flow_reorders'] or 0)):
            bad.append(f"{row['flow_reorders']} responses out of order")
        if row.get('rtt_p50') in (None, '') or row.get('rtt_p999') in (None, ''):
            bad.append('no RTT table in the requester log')
        if work == 'nat' and (int(float(row['nf_miss'] or 0)) > (0 if c['esp'] else 10)
                             or float(row['nf_cyc_pkt'] or 0) <= 0):
            bad.append(f"NF: {row['nf_miss']} misses, {row['nf_cyc_pkt']} cycles a packet")
        if work == 'w1' and not 0.97 * US_CYCLES < float(row['work_cyc_pkt'] or 0) < 1.03 * US_CYCLES:
            bad.append(f"the work is {row['work_cyc_pkt']} cycles a packet, {US_CYCLES} (1 us) expected")
        if 'elastic loop' in text:
            bad.append('the case runs the elastic loop')
        if name != 'rss1':
            if 'SN recovery in the PMD' not in text or 'takes from the destination MAC' not in text:
                bad.append('the DUT log does not say that the PMD reads the SN and places by it')
            cnt = {k: int(float(row[k] or 0)) for k in SN_COLS}
            if cnt['sn_late'] or cnt['sn_foreign'] or cnt['sn_rebase'] or cnt['sn_gap_slots'] > 5000:
                bad.append(f'the PMD counts {cnt}')
            log(f'   the PMD counts {cnt}')
            if name.startswith('swsq') and not float(row['pkts_per_claim'] or 0):
                bad.append('no shared-SQ counters in the DUT CSV')
        if bad:
            failed.append(tag)
            log(f"SMOKE FAIL {tag}: {'; '.join(bad)}")
            break
        log(f"smoke {tag}: OK (RTT p50 {row['rtt_p50']} / p99 {row['rtt_p99']} us, cpu {row['cpu_per_core']})")
    O.pf_restore()
    back = O.pf_read()
    if any((back[c] & 0xf) != (orig[c] & 0xf) for c in orig):
        failed.append('MSR 0x1A4 not restored')
    K.set_state(smoke_failed=failed)
    log(f'smoke done: {len(failed)} failed {failed}')
    return failed


def block_M():
    for n, w in m_points():
        K.strict(n, w, 32, START[(n, w)])


def block_W():
    for n, w in w_points():
        K.strict(n, w, 32, START[(n, w)])


def block_L(immediate=False):
    for c in l_cases(immediate):
        for rep, ev in enumerate('AB', 1):
            tag = f"{c['block']}_{c['id']}_{ev}"
            row = K.run_at(c, c['rate'], tag, 0, phase='fixed', rep=rep, evset=ev)
            if not row['pass_']:
                again = K.run_at(c, c['rate'], tag + 'x', 0, phase='rerun', rep=rep, evset=ev)
                log(f"{tag}: invalid ({row['limit']}), the rerun "
                    f"{'is valid' if again['pass_'] else 'is invalid too (' + str(again['limit']) + ')'}")


K.BLOCKS.clear()
K.BLOCKS['M'] = block_M
K.BLOCKS['W'] = block_W
K.BLOCKS['L'] = block_L
K.BLOCKS['I'] = lambda: block_L(True)
K.smoke, K.dry, K.plan = smoke, dry, plan

if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'run' and '--blocks' not in sys.argv:
        sys.argv += ['--blocks', 'M,W,L']
    K.main()
