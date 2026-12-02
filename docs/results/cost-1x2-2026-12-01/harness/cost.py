#!/usr/bin/env python3
"""What a packet costs on mu_sq 1x2, sw-sq 1x2 and RSS on 1 core, where the cores are the limit (2026-12-01).

One flow. RSS gives it one core; mu_sq and sw-sq give it one ring of two lanes on two cores. Findings 66 and 67
measured sw-sq's synchronisation and mu_sq's ownership transfers piece by piece; this campaign puts the three designs
side by side at their maxima, without work and through real network functions, with every instrument used there.

Cases (DUT danger51, MUSQ_BUILD=o3el, 1 packet per WQE, accumulate mode, --rxd 1024, main lcore 18):
  rss1       RSS, 1 core (20), plain UDP
  musq1x2    mu_sq, 1 ring x 2 lanes (20,22), configuration of record (elastic loop, recovery, SN in the MAC,
             NIC decap), without --db-wqes
  musq1x2db  the same with --db-wqes 128
  swsq1x2    sw-sq stride, 1 SQ x 2 queues (20,22), configuration of record
  musq1x2p / swsq1x2p / swsq1x2cp   mu_sq, sw-sq stride, sw-sq claims in the plain responder loop (claims cannot run
             with recovery)
  sw2k1 / sw2k2   one sw-sq SQ of 2 queues, claims, plain UDP steered by source: one queue fed (one core on the
             sw-sq send path with nobody to share with) and both fed
  plain2k2   two plain SQs, both fed (rss1 is the one-core plain SQ)
Works: w0 (--work header with 0 us: no synthetic work), nat, lb (--nf, the 8-destination table of findings 38-66).

Blocks:
  Z  idle baselines of the counters
  S  strict maxima (3 of 3), burst 32, all prefetchers on: the four main cases x w0, nat, lb; the three plain-loop
     cases and the three controls x w0, nat; rss1 at burst 64 x w0, nat, lb; rss1, musq1x2, swsq1x2 at burst 8 x w0,
     nat. At each maximum: two counter runs (the two event sets) and one perf record run; perf c2c for the main
     cases at w0 and nat.
  X  the maxima of rss1, musq1x2, swsq1x2 x w0, nat with both L2 prefetchers off (MSR 0x1A4 = 0x3, finding 67)
  B  fixed rates in the plain loop: rss1, musq1x2p, swsq1x2p, swsq1x2cp at bursts 8, 16, 32, 64 and 3 and 8 Mpps a
     core, two runs a point (one per event set): the cost of a send pass, as finding 66's block N

The searches run without perf. perf stat counts over the whole run (started before the traffic); perf record and
perf c2c sample 3 s inside it, and those runs are not judged.

  cost.py plan | dry | preflight | smoke | run [--blocks Z,S,X,B] [--until HH:MM] [--fw-reset] | restore
"""
import argparse
import os
import signal
import sys
import time
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO = '/homes/ofekdg/musq-testapp'
sys.path.insert(0, os.path.join(REPO, 'docs/results/musq-ownership-2026-11-30/harness'))
_argv, sys.argv = sys.argv, [sys.argv[0]]
import own as O  # noqa: E402  (finding 67's harness: one run, perf over the whole run, the MSR switch)
sys.argv = _argv

S, C = O.S, O.C
# everything the imported harness writes goes to this campaign
C.ROOT = ROOT
C.RESETS = os.path.join(ROOT, 'fw-resets.log')
O.RAW = RAW = os.path.join(ROOT, 'raw')
O.STATE = os.path.join(ROOT, 'state.json')
O.RUNS = os.path.join(ROOT, 'runs.csv')
O.LOG = S.LOG = os.path.join(ROOT, 'cost.log')
POINTS = os.path.join(ROOT, 'points.csv')
HITM = O.HITM
O.EVSETS = {
    'A': [('rfo_hitm', 'ocr.demand_rfo.l3_hit.snoop_hitm'),
          ('pf_hitm', f'cpu/event=0xbb,umask=0x1,offcore_rsp={HITM | 0x470:#x},name=pf_hitm/'),
          ('gave_m_inv', 'core_snoop_response.i_fwd_m'), ('lock_ld', 'mem_inst_retired.lock_loads'),
          ('p_ins', 'instructions'), ('p_cyc', 'cycles')],
    'B': [('rfo_hitm', 'ocr.demand_rfo.l3_hit.snoop_hitm'),
          ('rd_hitm', f'cpu/event=0xbb,umask=0x1,offcore_rsp={HITM | 0x1:#x},name=rd_hitm/'),
          ('hitm_ld', 'mem_load_l3_hit_retired.xsnp_fwd'), ('gave_m_shared', 'core_snoop_response.s_fwd_m'),
          ('p_ins', 'instructions'), ('p_cyc', 'cycles')],
}
O.KEYS = KEYS = ['rfo_hitm', 'pf_hitm', 'gave_m_inv', 'lock_ld', 'rd_hitm', 'hitm_ld', 'gave_m_shared', 'p_ins',
                 'p_cyc']
i0 = O.COLS.index('perf_pkts') + 1
i1 = O.COLS.index('perf_per_cpu')
O.COLS = O.COLS[:i0] + [f'{k}_pkt' for k in KEYS] + [f'{k}_per_s' for k in KEYS] + O.COLS[i1:]
O.COLS.insert(O.COLS.index('txd'), 'burst')
CNT = KEYS[:7]
POINT_COLS = (['point', 'case', 'work', 'burst', 'pf', 'cores', 'max_mpps', 'mpps_per_core', 'first_fail_mpps',
               'first_fail_limit', 'forwarded_mpps', 'cpu_per_core', 'cyc_pkt', 'cyc_pkt_max', 'work_cyc_pkt',
               'nf_cyc_pkt', 'pkts_per_rx_burst', 'flow_reorders', 'rtt_p50', 'rtt_p99']
              + [f'{k}_pkt' for k in CNT] + ['resolution', 'start_mpps', 'runs'])
L1, L2 = [20], [20, 22]
SRC = ['1.1.1.1', '1.1.1.2']
WORK = {'w0': ' --work header', 'nat': f' --nf nat --nf-pop-file {S.NAT8} --work header',
        'lb': f' --nf lb --nf-pop-file {S.NAT8} --work header'}
W_LABEL = {'w0': 'no work', 'nat': 'NAT', 'lb': 'LB'}
BURSTS = (8, 16, 32, 64)
log, state, set_state = O.log, O.state, O.set_state


# ── the cases ──────────────────────────────────────────────────────────────

def req_udp(srcs, rate):
    """Plain UDP from the given sources (8 requester lcores, the sources spread evenly), 16 ports each."""
    per = len(S.REQ_LCORES) // len(srcs)
    ips = ','.join(ip for ip in srcs for _ in range(per))
    return S.REQ.format(lcores=S.lc(S.REQ_LCORES), rps=round(rate * 1e6 / len(S.REQ_LCORES)),
                        traffic=(f'--traffic udp --rx-steer rss --src-ips {ips} --frame-size 128 --dst-ip {S.DST} '
                                 '--sport 1025-1040 --dport 12345'))


RING = {'musq1x2': ('musq', True), 'musq1x2db': ('musqdb', True), 'swsq1x2': ('stride', True),
        'musq1x2p': ('musq', False), 'swsq1x2p': ('stride', False), 'swsq1x2cp': ('claims', False)}
C_LABEL = {'rss1': 'RSS, 1 core', 'musq1x2': 'mu_sq 1x2', 'musq1x2db': 'mu_sq 1x2, --db-wqes 128',
           'swsq1x2': 'sw-sq 1x2 (stride)', 'musq1x2p': 'mu_sq 1x2, plain loop',
           'swsq1x2p': 'sw-sq 1x2 stride, plain loop', 'swsq1x2cp': 'sw-sq 1x2 claims, plain loop',
           'sw2k1': 'sw-sq SQ of 2, one queue fed (1 core)', 'sw2k2': 'sw-sq SQ of 2, both fed (claims)',
           'plain2k2': 'two plain SQs, both fed'}
CORES = {'rss1': 1, 'sw2k1': 1}


def mk(name, work, rate, burst=32, block='S'):
    """The case `name` with the work `work` at `rate` Mpps in all."""
    cores = CORES.get(name, 2)
    base = dict(block=block, id=f'{name}_{work}_b{burst}', case=name, work=work, burst=burst, rate=rate,
                rate_core=round(rate / cores, 3), n=cores, k=cores)
    if name in RING:
        design, rec = RING[name]
        c = S.case_N(design, 2, burst, rate / 2, rec=rec)
        assert c['dut'].endswith(' --work header')
        return dict(c, **base, layout='1x2', txd=8192, dut=c['dut'][:-len(' --work header')] + WORK[work])
    common = f'--pkts-per-wqe 1 --rxd 1024 --rx-burst {burst} --tx-burst {burst}' + WORK[work]
    if name == 'rss1':
        return dict(base, design='rss', layout='1 core', ready=1, groups=0, esp=False, active=L1, txd=4096,
                    dut=f'--lcores {S.lc(L1)} --doca-mode none --musq-group 0 --txd 4096 {common}',
                    req=req_udp(SRC[:1], rate))
    fed = 1 if name == 'sw2k1' else 2
    q = ('--sw-sq 2 --txd 8192 --devargs mu_sq_comp_n=128' if name.startswith('sw2') else '--musq-group 0 --txd 4096')
    return dict(base, design='swsq-claims' if name.startswith('sw2') else 'plain', layout=f'{fed} of 2 fed', ready=2,
                groups=1 if name.startswith('sw2') else 0, esp=False, active=L2[:fed],
                txd=8192 if name.startswith('sw2') else 4096,
                dut=f"--lcores {S.lc(L2)} --doca-mode none {q} --steer-src {','.join(SRC)} {common}",
                req=req_udp(SRC[:fed], rate))


# (case, work, burst): the rate a search starts from. Known maxima where there are any (findings 54, 65, 66, 67),
# estimates from the per-core cycles elsewhere; only the number of ladder steps depends on them.
MAIN = ['rss1', 'musq1x2', 'musq1x2db', 'swsq1x2']
START = {('rss1', 'w0'): 30, ('rss1', 'nat'): 17.7, ('rss1', 'lb'): 25,
         ('musq1x2', 'w0'): 40, ('musq1x2', 'nat'): 24.5, ('musq1x2', 'lb'): 34,
         ('musq1x2db', 'w0'): 40, ('musq1x2db', 'nat'): 25, ('musq1x2db', 'lb'): 34,
         ('swsq1x2', 'w0'): 34, ('swsq1x2', 'nat'): 21.5, ('swsq1x2', 'lb'): 29,
         ('musq1x2p', 'w0'): 42, ('musq1x2p', 'nat'): 26, ('swsq1x2p', 'w0'): 36, ('swsq1x2p', 'nat'): 23,
         ('swsq1x2cp', 'w0'): 36, ('swsq1x2cp', 'nat'): 23,
         ('sw2k1', 'w0'): 24, ('sw2k1', 'nat'): 15.5, ('sw2k2', 'w0'): 36, ('sw2k2', 'nat'): 23,
         ('plain2k2', 'w0'): 58, ('plain2k2', 'nat'): 35}
B8 = {('rss1', 'w0'): 27, ('rss1', 'nat'): 16.5, ('musq1x2', 'w0'): 34, ('musq1x2', 'nat'): 22,
      ('swsq1x2', 'w0'): 24, ('swsq1x2', 'nat'): 17}


def s_points():
    """(case, work, burst, start, c2c) in the order they run: the main comparison first."""
    pts = [(n, w, 32, START[(n, w)], n != 'musq1x2db' and w in ('w0', 'nat')) for w in ('w0', 'nat', 'lb') for n in MAIN]
    # The controls sw2k1, sw2k2, plain2k2 were left out at the user's "go without the controls" (2026-12-01).
    pts += [(n, w, 32, START[(n, w)], False) for w in ('w0', 'nat') for n in ('musq1x2p', 'swsq1x2p', 'swsq1x2cp')]
    pts += [(n, w, 8, B8[(n, w)], False) for w in ('w0', 'nat') for n in ('rss1', 'musq1x2', 'swsq1x2')]
    pts += [('rss1', w, 64, START[('rss1', w)], False) for w in ('w0', 'nat', 'lb')]
    return pts


def x_points():
    return [(n, w, 32, START[(n, w)], False) for w in ('w0', 'nat') for n in ('rss1', 'musq1x2', 'swsq1x2')]


def b_cases():
    out = []
    for r in (3, 8):
        for b in BURSTS:
            for n in ('rss1', 'musq1x2p', 'swsq1x2p', 'swsq1x2cp'):
                c = mk(n, 'w0', r * CORES.get(n, 2), b, block='B')
                out.append(dict(c, id=f'{n}_b{b}_r{r}'))
    return out


def z_cases():
    return [dict(mk(n, 'w0', 6, block='Z'), id=f'Z_{n}') for n in ('rss1', 'musq1x2', 'swsq1x2')]


# ── the strict search and what is measured at the maximum ──────────────────

def rows_of(path):
    return O.rows_of(path)


def run_at(c, rate, tag, pf, **kw):
    """One run, or its row if it is already in runs.csv. (The imported harness's own run_at and append default to
    its own files, so they are not used.)"""
    prev = next((r for r in rows_of(O.RUNS) if r['tag'] == tag), None)
    if prev:
        return dict(prev, pass_=prev['pass'] == 'True')
    row = O.attempt(lambda: O.run_one(c, rate, tag, pf, **kw))
    row['burst'] = c['burst']
    O.append(row, O.RUNS, O.COLS)
    time.sleep(1)
    return dict(row, pass_=row['pass'])


def strict(name, work, burst, start, pf=0, c2c=False):
    pid = f'{name}|{work}|b{burst}|{pf:#x}'
    pts = {r['point']: r for r in rows_of(POINTS)}
    if pid in pts:
        return pts[pid]
    if O.DEADLINE[0] and time.time() > O.DEADLINE[0] - 300:
        raise C.Deadline(f'not starting {pid}: under 5 min left')
    res = S.resolution(start)
    start = S.snap(start, res)
    step = 4 * res
    results, seq = defaultdict(list), defaultdict(int)
    base = f'S_{name}_{work}_b{burst}_pf{pf:x}'
    for r in rows_of(O.RUNS):
        if r['tag'].startswith(base + '_r') and r['phase'] in ('ladder', 'bisect', 'confirm'):
            seq[round(float(r['target_mpps']), 2)] += 1
    log(f'point {pid} ({C_LABEL[name]}, {W_LABEL[work]}): start {start:g} Mpps')
    blk = 'X' if pf else 'S'

    def at(rate, phase):
        rate = round(rate, 2)
        seq[rate] += 1
        row = run_at(mk(name, work, rate, burst, blk), rate, f'{base}_r{rate:g}_{seq[rate]}', pf, phase=phase,
                       rep=seq[rate], perf=None)
        results[rate].append(row)
        return row['pass_']

    lo = hi = None
    rate = start
    if at(rate, 'ladder'):
        lo = rate
        while hi is None:
            rate = round(rate + step, 2)
            if rate > 110:
                raise C.BlockStop(f'{pid}: nothing fails below 110 Mpps')
            if at(rate, 'ladder'):
                lo = rate
            else:
                hi = rate
    else:
        hi = rate
        while lo is None:
            rate = round(rate - step, 2)
            if rate <= 0:
                raise C.BlockStop(f'{pid}: fails at every rate')
            if at(rate, 'ladder'):
                lo = rate
            else:
                hi = rate
    while hi - lo > res + 1e-9:
        mid = S.snap((lo + hi) / 2, res)
        if mid <= lo or mid >= hi:
            break
        if at(mid, 'bisect'):
            lo = mid
        else:
            hi = mid
    while True:
        while len(results[lo]) < 3 and all(r['pass_'] for r in results[lo]):
            at(lo, 'confirm')
        if all(r['pass_'] for r in results[lo]):
            break
        hi = lo
        lo = round(lo - res, 2)
        if lo <= 0:
            raise C.BlockStop(f'{pid}: confirm stepped down to 0')
    ok = results[lo]
    fail = next((r for r in results[hi] if not r['pass_']), None)
    mean = lambda k: sum(float(r[k] or 0) for r in ok) / len(ok)  # noqa: E731
    # at the maximum: the two counter sets over the whole run, then 3 s of perf record (and perf c2c) inside it
    c = mk(name, work, lo, burst, blk)
    cnt = {}
    for ev in 'AB':
        r = run_at(c, lo, f'{base}_r{lo:g}_perf{ev}', pf, phase='counters', rep=0, evset=ev)
        cnt.update({k: float(r.get(f'{k}_pkt') or 0) for k, _ in O.EVSETS[ev][:4]})
    for mode in ['record'] + (['c2c'] if c2c else []):
        run_at(c, lo, f'{base}_r{lo:g}_{mode}', pf, phase='sampled', rep=0, perf=mode)
    cores = CORES.get(name, 2)
    cpu = [sum(x) / len(x) for x in zip(*([float(v) for v in r['cpu_per_core'].split('/')] for r in ok))]
    p = dict(point=pid, case=name, work=work, burst=burst, pf=f'{pf:#x}', cores=cores, max_mpps=lo,
             mpps_per_core=lo / cores, first_fail_mpps=hi, first_fail_limit=fail['limit'] if fail else '',
             forwarded_mpps=mean('forwarded_mpps'), cpu_per_core='/'.join(f'{x:.1f}' for x in cpu), resolution=res,
             start_mpps=start, runs=sum(len(v) for v in results.values()),
             **{k: mean(k) for k in ('cyc_pkt', 'cyc_pkt_max', 'work_cyc_pkt', 'nf_cyc_pkt', 'pkts_per_rx_burst',
                                     'flow_reorders', 'rtt_p50', 'rtt_p99')},
             **{f'{k}_pkt': cnt.get(k, '') for k in CNT})
    O.append(p, POINTS, POINT_COLS)
    log(f"point {pid} done: max {lo:g} Mpps = {lo / cores:.2f} a core (cyc/pkt {p['cyc_pkt']:.1f}, cpu "
        f"{p['cpu_per_core']}), {hi:g} fails {p['first_fail_limit']}, {p['runs']} runs; a packet: locked loads "
        f"{cnt.get('lock_ld', 0):.3f}, demand RFO HITM {cnt.get('rfo_hitm', 0):.3f}, HITM loads "
        f"{cnt.get('hitm_ld', 0):.3f}")
    return p


def block_S():
    for n, w, b, st, c2c in s_points():
        strict(n, w, b, st, 0, c2c)


def block_X():
    for n, w, b, st, _ in x_points():
        strict(n, w, b, st, 0x3)


def fixed(cases):
    for c in cases:
        for rep, ev in enumerate('AB', 1):
            tag = f"B_{c['id']}_{ev}"
            row = run_at(c, c['rate'], tag, 0, rep=rep, evset=ev)
            if not row['pass_']:
                again = run_at(c, c['rate'], tag + 'x', 0, phase='rerun', rep=rep, evset=ev)
                log(f"{tag}: invalid ({row['limit']}), the rerun "
                    f"{'is valid' if again['pass_'] else 'is invalid too (' + str(again['limit']) + ')'}")


def block_Z():
    for c in z_cases():
        for ev in 'AB':
            run_at(c, 0, f"{c['id']}_{ev}", 0, phase='idle', evset=ev, idle=True)


BLOCKS = {'Z': block_Z, 'S': block_S, 'X': block_X, 'B': lambda: fixed(b_cases())}


# ── checks ─────────────────────────────────────────────────────────────────

def forms():
    out = [mk(n, w, 6, 32) for n in C_LABEL for w in ('w0', 'nat')]
    out += [mk(n, 'lb', 6, 32) for n in MAIN] + [mk('rss1', 'w0', 6, 64), mk('swsq1x2', 'nat', 6, 8)]
    return out


def dry():
    bad = 0
    for c in forms():
        d = C.on(None, f'cd {REPO} && {S.dut_cmd(c, "/dev/null")} --dry-run')
        q = C.on(C.REQ, c['req'] + ' --dry-run')
        for who, cmd, res in (('DUT', S.dut_cmd(c, '<csv>'), d), ('requester', c['req'], q)):
            bad += res.returncode != 0
            print(f"===== {c['id']} {who}: rc {res.returncode}\n$ {cmd}")
            print((res.stdout + res.stderr).strip()[-1000:])
    print(f'dry runs failed: {bad}')
    return bad


def preflight():
    probs = S.preflight()
    for name, evs in O.EVSETS.items():
        ev = ','.join(e for _, e in evs)
        r = C.on(None, f"sudo -n perf stat -x, -A -C 14 -e '{ev}' -- sleep 0.2")
        if r.returncode or any(float(x.split(',')[5]) < 99.9 for x in r.stderr.strip().splitlines()
                               if x.count(',') >= 5 and x.split(',')[5].replace('.', '').isdigit()):
            probs.append(f'danger51: perf stat does not count event set {name} all the time')
    if '[none]' not in C.sh('cat /sys/kernel/security/lockdown').stdout:
        probs.append('danger51: kernel lockdown is on (MSR writes are refused)')
    for p in probs:
        log('preflight: ' + p)
    return probs


def plan(per_run=14.5):
    ns, nx = len(s_points()), len(x_points())
    extra = sum(3 + (1 if c else 0) for *_, c in s_points()) + 3 * nx
    nb, nz = len(b_cases()) * 2, len(z_cases()) * 2
    for n, w, b, st, c2c in s_points():
        print(f"S {C_LABEL[n]:40s} {W_LABEL[w]:8s} burst {b:2d}: from {st:g} Mpps{', perf c2c' if c2c else ''}")
    for n, w, b, st, _ in x_points():
        print(f'X {C_LABEL[n]:40s} {W_LABEL[w]:8s} burst {b:2d}: from {st:g} Mpps, both L2 prefetchers off')
    total = (ns + nx) * 8 + extra + nb + 12
    print(f'S: {ns} searches, X: {nx} searches, about 8 runs each; {extra} counter and sampled runs at the maxima')
    print(f'B: {nb} fixed-rate runs; Z: {nz} idle runs; smoke: 12 runs')
    print(f'about {total + nz} runs, {(total * per_run + nz * 9) / 3600:.1f} h at {per_run:.1f} s a run (+ firmware resets)')


def smoke():
    failed = []
    orig = O.pf_prepare()
    tests = [('rss1', 'w0', 3, 32, 0, 'A'), ('rss1', 'nat', 3, 32, 0, 'B'), ('rss1', 'lb', 3, 64, 0, 'A'),
             ('musq1x2', 'w0', 6, 32, 0, 'A'), ('musq1x2', 'nat', 6, 32, 0, 'B'), ('musq1x2db', 'lb', 6, 32, 0, 'A'),
             ('swsq1x2', 'w0', 6, 32, 0, 'A'), ('swsq1x2', 'nat', 6, 8, 0, 'B'), ('swsq1x2', 'lb', 6, 32, 0x3, 'A'),
             ('musq1x2p', 'w0', 6, 32, 0, 'A'), ('swsq1x2p', 'nat', 6, 32, 0, 'A'), ('swsq1x2cp', 'w0', 6, 32, 0, 'A')]
    for name, work, rate, burst, pf, ev in tests:
        c = mk(name, work, rate, burst, block='smoke')
        tag = f"smoke_{c['id']}_pf{pf:x}_{ev}"
        row = run_at(c, rate, tag, pf, phase='smoke', evset=ev)
        bad = []
        if row['limit'] or (row['whole_run_limit'] and not c['esp']):
            bad.append(f"not lossless: steady {row['limit'] or '-'}, whole run {row['whole_run_limit'] or '-'}")
        if int(float(row['active_cores'])) != len(c['active']):
            bad.append(f"{row['active_cores']} cores received, {len(c['active'])} expected ({row['final_rx_per_core']})")
        if float(row['perf_running_min'] or 0) < 99.9:
            bad.append(f"perf counted {row['perf_running_min']} % of the time")
        sent, got = int(float(row['req_sent'] or 0)), int(float(row['resp_matched'] or 0))
        if sent == 0 or sent - got > max(2000, sent // 10000):
            bad.append(f'requester sent {sent}, matched {got}')
        if c['design'] in ('musq', 'musq-rec', 'musq-db128-rec', 'swsq-stride', 'swsq-stride-rec') and \
                int(float(row['flow_reorders'] or 0)):
            bad.append(f"{row['flow_reorders']} flow reorders")
        if work != 'w0' and (int(float(row['nf_miss'] or 0)) > (0 if c['esp'] else 10)
                             or float(row['nf_cyc_pkt'] or 0) <= 0):
            bad.append(f"NF: {row['nf_miss']} misses, {row['nf_cyc_pkt']} cycles a packet")
        if c.get('elastic') and (int(float(row['elastic_errors'] or 0)) or row['cores_end'] != '2'):
            bad.append(f"elastic: cores at the end {row['cores_end']}, errors {row['elastic_errors']}")
        now = O.pf_read()
        if any((v & 0xf) != pf for v in now.values()):
            bad.append(f'MSR 0x1A4 reads {now} after the run, {pf:#x} expected')
        if bad:
            failed.append(tag)
            log(f"SMOKE FAIL {tag}: {'; '.join(bad)}")
            break
        log(f'smoke {tag}: OK')
    O.pf_restore()
    back = O.pf_read()
    if any((back[c] & 0xf) != (orig[c] & 0xf) for c in orig):
        failed.append('MSR 0x1A4 not restored')
    set_state(smoke_failed=failed)
    log(f'smoke done: {len(failed)} failed {failed}')
    return failed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('what', choices=['plan', 'dry', 'preflight', 'smoke', 'run', 'restore'])
    ap.add_argument('--blocks', default='Z,S,X,B')
    ap.add_argument('--until', help='HH:MM (next occurrence): no run starts after it')
    ap.add_argument('--fw-reset', action='store_true')
    a = ap.parse_args()
    os.makedirs(RAW, exist_ok=True)
    if a.what == 'plan':
        return plan()
    if a.what == 'dry':
        sys.exit(1 if dry() else 0)
    if a.what == 'preflight':
        sys.exit(1 if preflight() else 0)
    if a.what == 'restore':
        return O.pf_restore()
    if preflight():
        raise SystemExit('preflight failed, nothing started')
    if a.until:
        hh, mm = map(int, a.until.split(':'))
        now = time.time()
        lt = time.localtime(now)
        dl = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, hh, mm, 0, 0, 0, -1))
        O.DEADLINE[0] = dl if dl > now else dl + 86400

    def on_term(signum, frame):
        raise O.Stop(f'signal {signum}')
    signal.signal(signal.SIGTERM, on_term)   # a nohup'ed run ignores SIGINT: stop it with SIGTERM
    C.sqn['reset'] = a.fw_reset
    C.init_sqns()
    log(f"{a.what} start: SQN max {C.sqn['max'] and hex(C.sqn['max'])}, firmware reset "
        f"{'allowed (gated)' if a.fw_reset else 'not allowed'}"
        f"{', no run after ' + time.strftime('%F %H:%M', time.localtime(O.DEADLINE[0])) if O.DEADLINE[0] else ''}")
    rc = 0
    try:
        if a.what == 'smoke':
            rc = 3 if smoke() else 0
        else:
            if state().get('smoke_failed'):
                raise C.Fatal(f"the smoke failed ({state()['smoke_failed']}): nothing started")
            O.pf_prepare()
            for blk in a.blocks.split(','):
                log(f'block {blk} starts')
                BLOCKS[blk]()
                log(f'block {blk} done')
    except C.Deadline:
        log('STOP: the deadline is reached; the points not run are listed in the plan')
    except (C.Fatal, C.BlockStop, O.Stop) as e:
        log(f'STOP: {e}')
        rc = 2
    finally:
        O.pf_restore()
    sys.exit(rc)


if __name__ == '__main__':
    main()
