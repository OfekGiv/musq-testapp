#!/usr/bin/env python3
"""analysis.json from runs.csv, points.csv and hist.csv of the waiting-lock campaign (2026-12-02); prints the tables.

A pair is one width (2, 4, 8 queues on the ring) on the two locks: `try` (swsq1xN: today's try-lock, the holder
re-checks after its unlock) and `wait` (swsqw1xN: the ticket lock every queue waits on before it posts again; a
completion pass that found it taken is made under the queue's next doorbell turn: comp_busy_frac is the share of the
passes that were put off so, comp_held_stop their count over the whole run). The
maxima (blocks M, W) and the ladders (L, I) are read as finding 74's analysis reads them (its functions are imported):
the passing runs of the search at the maximum give the rates, the CPU, the cycles and the RTT, the two counter runs
the counters; a ladder point is the mean of its two runs.

mu_sq and RSS were not run here: their rows are finding 74's analysis.json (mu_sq 1x8 with the pools of finding 75).

Block H, the lock's histograms (builds with MLX5_SW_SQ_LOCK_STATS): bucket 0 counts 0 cycles, bucket b the cycles in
[2^(b-1), 2^b), the last bucket is open. A percentile is given as its bucket's upper bound; the mean takes 0.75 x 2^b
for a bucket. db_hold: cycles the doorbell path holds the lock; comp_hold: the completion pass; db_wait: cycles a
queue waited for its turn (waiting lock only, counted only when it had to wait); lag: cycles from a slot's publish to
the doorbell that announced it (every 61st slot).
"""
import csv
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RES = os.path.dirname(ROOT)
sys.path.insert(0, os.path.join(RES, 'lanes-scaling-2026-12-02', 'harness'))
import analyze_lanes as A  # noqa: E402

NS = (2, 4, 8)
LOCKS = (('try', 'swsq', 'try-lock'), ('wait', 'swsqw', 'waiting lock'))
CASES = [(f'{pre}1x{n}', f'sw-sq 1x{n}, {lab}', lock, n) for n in NS for lock, pre, lab in LOCKS]
A.CASES[:] = [(c, lab, lock, n) for c, lab, lock, n in CASES]
A.CORES.clear()
A.CORES.update({c: n for c, _, _, n in CASES})
A.LABEL.clear()
A.LABEL.update({c: lab for c, lab, _, _ in CASES})
EXTRA = ['claims_per_s', 'comp_calls_per_claim', 'sw_refused', 'sw_nops', 'db_rechecks', 'db_rings_stop',
         'db_busy_stop', 'comp_held_stop']
A.MEANS = A.MEANS + [k for k in EXTRA if k not in A.MEANS]
WORKS = A.WORKS
REF = os.path.join(RES, 'lanes-scaling-2026-12-02', 'analysis.json')
HIST_N = 24
HISTS = ('db_hold', 'comp_hold', 'db_wait', 'lag')
num = A.num


def hist_stats(counts):
    """Count, the upper bounds of the buckets of p50 / p90 / p99 / the last one used, and a mean estimate."""
    total = sum(counts)
    if not total:
        return dict(count=0, p50=None, p90=None, p99=None, max=None, mean=None)
    ub = lambda b: 0 if b == 0 else 2 ** b                                   # noqa: E731
    mid = lambda b: 0 if b == 0 else 0.75 * 2 ** b                            # noqa: E731

    def pct(p):
        acc = 0
        for b, v in enumerate(counts):
            acc += v
            if acc >= p * total:
                return ub(b)
        return ub(len(counts) - 1)
    return dict(count=total, p50=pct(0.5), p90=pct(0.9), p99=pct(0.99),
                max=ub(max(b for b, v in enumerate(counts) if v)),
                mean=sum(v * mid(b) for b, v in enumerate(counts)) / total)


def pair_of(by, key_try, key_wait):
    t, w = by.get(key_try), by.get(key_wait)
    return (t, w) if t and w else (None, None)


def diff(a, b):
    return None if a is None or b is None else a - b


def derive(r, lock):
    """The lock's two shares in one meaning for both locks, from the harness's columns (db_busy_frac = busy /
    (rings + busy), comp_busy_frac = busy / (passes made + busy)).
    db_busy_pass: the doorbell lock met held, a send pass. Today's lock: attempts that found it taken (the slots
    were left to the holder; the re-check's attempts count too). Waiting lock: the share of the send passes that
    had to wait.
    comp_try_busy: the share of the completion tries at the start of a burst that found the lock taken. Today's
    lock: those passes were not made. Waiting lock: they were made under the queue's doorbell turn (the passes made
    include them, so it is busy / passes made, about)."""
    f, rpc, c = r.get('db_busy_frac'), r.get('db_rings_per_claim'), r.get('comp_busy_frac')
    r['db_busy_pass'] = f / (1 - f) * rpc if f is not None and rpc is not None and f < 1 else None
    r['comp_try_busy'] = None if c is None else min(1.0, c / (1 - c)) if lock == 'wait' and c < 1 else c
    return r


def main():
    runs, pcsv = A.load(ROOT)
    judged = [r for r in runs if r['phase'] in ('ladder', 'bisect', 'confirm', 'fixed', 'rerun')
              and r.get('lock_stats') != 'on']
    out = dict(runs=len(runs), order=dict(
        judged_runs=len(judged),
        out_of_order=sum(1 for r in judged if int(num(r.get('flow_reorders')) or 0) > 0),
        failed_on_order=sum(1 for r in judged if 'ORDER' in (r.get('limit') or '')),
        by_lock={lock: dict(judged=sum(1 for r in judged if r.get('case', '').startswith(pre + '1x')),
                            out_of_order=sum(1 for r in judged if r.get('case', '').startswith(pre + '1x')
                                             and int(num(r.get('flow_reorders')) or 0) > 0))
                 for lock, pre, _ in LOCKS}))
    ref = {}
    if os.path.exists(REF):
        for p in json.load(open(REF))['points']:
            ref[(p['case'], p['work'])] = {k: p.get(k) for k in ('label', 'max_mpps', 'mpps_per_core', 'busy',
                                                                 'own_cyc', 'rtt_p50', 'rtt_p99', 'limited_by',
                                                                 'pools_label', 'source')}
    out['reference'] = [dict(case=c, work=w, **v) for (c, w), v in sorted(ref.items())]

    # ---- the maxima
    points = [A.point(pr['case'], pr['work'], pr, runs, f"{pr['case']}_{pr['work']}_b32", ROOT) for pr in pcsv]
    for p in points:
        p['lock'] = p['design']
        derive(p, p['lock'])
        ppc = p.get('pkts_per_claim')
        if ppc and p.get('own_cyc') is not None:
            p['own_cyc_pass'] = p['own_cyc'] * ppc
    out['points'] = points
    by = {(p['case'], p['work']): p for p in points}
    pairs = []
    for w, wl in WORKS:
        for n in NS:
            t, x = pair_of(by, (f'swsq1x{n}', w), (f'swsqw1x{n}', w))
            if not t:
                continue
            mu = ref.get((f'musq1x{n}', w), {})
            d = diff(x.get('own_cyc'), t.get('own_cyc'))
            both_cores = t['limited_by'] == 'the cores' and x['limited_by'] == 'the cores' and w != 'w1'
            pairs.append(dict(
                work=w, work_label=wl, lanes=n, try_max=t['max_mpps'], wait_max=x['max_mpps'],
                ratio=x['max_mpps'] / t['max_mpps'], musq_max=mu.get('max_mpps'),
                try_limited=t['limited_by'], wait_limited=x['limited_by'], try_fail=t['first_fail'],
                wait_fail=x['first_fail'], try_busy=t['busy'], wait_busy=x['busy'], try_cyc=t.get('own_cyc'),
                wait_cyc=x.get('own_cyc'), d_cyc_pkt=d, cores_limit_both=both_cores,
                pkts_per_pass=x.get('pkts_per_claim'),
                d_cyc_pass=d * x['pkts_per_claim'] if d is not None and x.get('pkts_per_claim') else None,
                try_p50=t['rtt_p50'], wait_p50=x['rtt_p50'], try_p99=t['rtt_p99'], wait_p99=x['rtt_p99'],
                try_p999=t['rtt_p999'], wait_p999=x['rtt_p999'], try_rtt_max=t['rtt_max'], wait_rtt_max=x['rtt_max'],
                try_db_busy=t['db_busy_pass'], wait_db_waited=x['db_busy_pass'], try_comp_busy=t['comp_try_busy'],
                wait_comp_busy=x['comp_try_busy'], try_comp_pass=t.get('comp_calls_per_claim'),
                wait_comp_pass=x.get('comp_calls_per_claim'), try_refused=t.get('sw_refused'),
                wait_refused=x.get('sw_refused'),
                try_rings_per_claim=t.get('db_rings_per_claim'), wait_rings_per_claim=x.get('db_rings_per_claim'),
                try_lock_ld_pass=t.get('lock_ld_pass'), wait_lock_ld_pass=x.get('lock_ld_pass'),
                try_hitm_ld_pass=t.get('hitm_ld_pass'), wait_hitm_ld_pass=x.get('hitm_ld_pass')))
    out['pairs_max'] = pairs

    # ---- the ladders
    ladder = []
    for blk, mode in (('L', 'accumulate'), ('I', 'immediate')):
        for case, lab, lock, n in CASES:
            pre = case + '_w0_r'
            mine_all = [r for r in runs if r['block'] == blk and r['id'].startswith(pre)]
            for rate in sorted({float(r['target_mpps']) for r in mine_all}):
                mine = [r for r in mine_all if abs(float(r['target_mpps']) - rate) < 1e-6]
                ok = [r for r in mine if r['pass'] == 'True']
                use = ok or mine
                row = dict(mode=mode, case=case, label=lab, lock=lock, cores=n, rate=rate, rate_core=rate / n,
                           valid_runs=len(ok), all_runs=len(mine),
                           limits='+'.join(sorted({r['limit'] for r in mine if r['limit']})),
                           **A.summary(use), **{f'{k}_pkt': v for k, v in A.counters(use).items()})
                row['cyc_spread'] = A.spread(use)
                derive(row, lock)
                if row.get('cyc_pkt') is not None and row.get('pkts_per_rx_burst'):
                    row['pass_cyc'] = row['cyc_pkt'] * row['pkts_per_rx_burst']   # a pass that carried packets
                if row.get('pkts_per_claim'):
                    row['lock_ld_pass'] = (row['lock_ld_pkt'] or 0) * row['pkts_per_claim']
                    row['hitm_ld_pass'] = (row['hitm_ld_pkt'] or 0) * row['pkts_per_claim']
                ladder.append(row)
    out['ladder'] = ladder
    lby = {(r['mode'], r['case'], r['rate']): r for r in ladder}
    lp = []
    for mode in ('accumulate', 'immediate'):
        for n in NS:
            for rate in sorted({r['rate'] for r in ladder if r['mode'] == mode}):
                t, x = pair_of(lby, (mode, f'swsq1x{n}', rate), (mode, f'swsqw1x{n}', rate))
                if not t or t['cyc_pkt'] is None or x['cyc_pkt'] is None:
                    continue
                d = x['cyc_pkt'] - t['cyc_pkt']
                lp.append(dict(
                    mode=mode, lanes=n, rate=rate, rate_core=rate / n, try_cyc=t['cyc_pkt'], wait_cyc=x['cyc_pkt'],
                    d_cyc_pkt=d, d_halfrange=((t.get('cyc_spread') or 0) + (x.get('cyc_spread') or 0)) / 2,
                    try_ppc=t.get('pkts_per_claim'), wait_ppc=x.get('pkts_per_claim'),
                    try_pass=t.get('pass_cyc'), wait_pass=x.get('pass_cyc'),
                    d_pass=diff(x.get('pass_cyc'), t.get('pass_cyc')), try_busy=t['busy'], wait_busy=x['busy'],
                    try_p50=t['rtt_p50'], wait_p50=x['rtt_p50'], try_p99=t['rtt_p99'], wait_p99=x['rtt_p99'],
                    try_p999=t['rtt_p999'], wait_p999=x['rtt_p999'], try_rtt_max=t['rtt_max'],
                    wait_rtt_max=x['rtt_max'], try_db_busy=t['db_busy_pass'], wait_db_waited=x['db_busy_pass'],
                    try_comp_busy=t['comp_try_busy'], wait_comp_busy=x['comp_try_busy'],
                    try_comp_pass=t.get('comp_calls_per_claim'), wait_comp_pass=x.get('comp_calls_per_claim'),
                    try_refused=t.get('sw_refused'), wait_refused=x.get('sw_refused'),
                    try_lock_ld_pass=t.get('lock_ld_pass'), wait_lock_ld_pass=x.get('lock_ld_pass'),
                    try_hitm_ld_pass=t.get('hitm_ld_pass'), wait_hitm_ld_pass=x.get('hitm_ld_pass'),
                    try_valid=t['valid_runs'], wait_valid=x['valid_runs'], try_limits=t['limits'],
                    wait_limits=x['limits']))
    out['pairs_ladder'] = lp

    # ---- the lock's histograms (block H): all queues of a run added up
    hp = os.path.join(ROOT, 'hist.csv')
    hrows = list(csv.DictReader(open(hp))) if os.path.exists(hp) else []
    acc = {}
    for r in hrows:
        if not r['tag'].startswith('H_'):
            continue
        k = (r['case'], 'immediate' if r['immediate'] == '1' else 'accumulate', float(r['target_mpps']), r['hist'])
        a = acc.setdefault(k, dict(counts=[0] * HIST_N, passed=r['pass'] == 'True', queues=0))
        a['counts'] = [x + int(r[f'b{i}']) for i, x in enumerate(a['counts'])]
        a['queues'] += 1
    hist = []
    for (case, mode, rate, name), a in sorted(acc.items(), key=lambda kv: (kv[0][1], kv[0][2], kv[0][0], kv[0][3])):
        hist.append(dict(case=case, label=A.LABEL[case], lock=next(lk for c, _, lk, _ in CASES if c == case),
                         cores=A.CORES[case], mode=mode, rate=rate, hist=name, passed=a['passed'],
                         queues=a['queues'], counts=a['counts'], **hist_stats(a['counts'])))
    out['hist'] = hist
    json.dump(out, open(os.path.join(ROOT, 'analysis.json'), 'w'), indent=1)

    g = lambda v, f='{:.1f}': '-' if v is None else f.format(v)  # noqa: E731
    o = out['order']
    print(f"runs {out['runs']}, judged {o['judged_runs']}, out of order {o['out_of_order']} ({o['by_lock']})")
    print('\n== maxima')
    for p in points:
        print(f"{p['label']:26s} {p['work_label']:13s} max {p['max_mpps']:6.2f} ({p['mpps_per_core']:5.2f} a core) "
              f"next {g(p['first_fail_mpps'], '{:g}')} fails {p['first_fail']:6s} busy {g(p['busy'])} % (max "
              f"{g(p['busy_max'])}) own cyc/pkt {g(p.get('own_cyc'))} RTT p50/p99/p99.9/max "
              f"{g(p['rtt_p50'], '{:.0f}')}/{g(p['rtt_p99'], '{:.0f}')}/{g(p['rtt_p999'], '{:.0f}')}/"
              f"{g(p['rtt_max'], '{:.0f}')} us | ppc {g(p['pkts_per_claim'])} lock met held a pass "
              f"{g(p['db_busy_pass'], '{:.3f}')} comp tries busy {g(p['comp_try_busy'], '{:.3f}')} refused "
              f"{g(p.get('sw_refused'), '{:.0f}')} rings/claim {g(p.get('db_rings_per_claim'), '{:.3f}')} | lock/pass "
              f"{g(p.get('lock_ld_pass'))} hitm/pass {g(p.get('hitm_ld_pass'))} | {p['limited_by']}")
    print('\n== waiting lock against try-lock at the maxima')
    for s in pairs:
        print(f"{s['work_label']:13s} 1x{s['lanes']}: wait {s['wait_max']:6.2f} / try {s['try_max']:6.2f} = "
              f"{s['ratio']:.3f} (mu_sq {g(s['musq_max'], '{:g}')}); own cycles {g(s['wait_cyc'])} - {g(s['try_cyc'])} "
              f"= {g(s['d_cyc_pkt'])} a packet, {g(s['d_cyc_pass'], '{:.0f}')} a pass ({g(s['pkts_per_pass'])} pkts)"
              f"{'' if s['cores_limit_both'] else ' [not both core-limited]'}; busy {g(s['wait_busy'])} / "
              f"{g(s['try_busy'])} %; waited {g(s['wait_db_waited'], '{:.3f}')} / found taken "
              f"{g(s['try_db_busy'], '{:.3f}')}; comp busy {g(s['wait_comp_busy'], '{:.3f}')} / "
              f"{g(s['try_comp_busy'], '{:.3f}')}; RTT p99 {g(s['wait_p99'], '{:.0f}')} / {g(s['try_p99'], '{:.0f}')} "
              f"us; limited: {s['wait_limited']} / {s['try_limited']}")
    for mode in ('accumulate', 'immediate'):
        rows = [r for r in ladder if r['mode'] == mode]
        if not rows:
            continue
        print(f'\n== ladder, {mode}')
        for r in rows:
            print(f"{r['label']:26s} {r['rate']:5.1f} Mpps ({r['rate_core']:5.2f} a core) valid {r['valid_runs']}/"
                  f"{r['all_runs']} {r['limits']:6s} busy {g(r['busy'])} % cyc/pkt {g(r['cyc_pkt'])} RTT "
                  f"p50/p99/p99.9/max {g(r['rtt_p50'], '{:.0f}')}/{g(r['rtt_p99'], '{:.0f}')}/"
                  f"{g(r['rtt_p999'], '{:.0f}')}/{g(r['rtt_max'], '{:.0f}')} us ppc {g(r['pkts_per_claim'])} lock met "
                  f"held a pass {g(r['db_busy_pass'], '{:.3f}')} comp tries busy {g(r['comp_try_busy'], '{:.3f}')} refused "
                  f"{g(r.get('sw_refused'), '{:.0f}')} lock/pass {g(r.get('lock_ld_pass'))} hitm/pass "
                  f"{g(r.get('hitm_ld_pass'))}")
        print(f'-- waiting lock minus try-lock, {mode}')
        for s in (x for x in lp if x['mode'] == mode):
            print(f"1x{s['lanes']} {s['rate']:5.1f} Mpps ({s['rate_core']:5.2f} a core): {g(s['wait_cyc'])} - "
                  f"{g(s['try_cyc'])} = {g(s['d_cyc_pkt'])} +- {g(s['d_halfrange'])} a packet; a pass with packets "
                  f"{g(s['wait_pass'], '{:.0f}')} - {g(s['try_pass'], '{:.0f}')} = {g(s['d_pass'], '{:.0f}')}; busy "
                  f"{g(s['wait_busy'])} / {g(s['try_busy'])} %; waited {g(s['wait_db_waited'], '{:.3f}')} / found "
                  f"taken {g(s['try_db_busy'], '{:.3f}')}; RTT p50 {g(s['wait_p50'], '{:.0f}')} / "
                  f"{g(s['try_p50'], '{:.0f}')}, p99 {g(s['wait_p99'], '{:.0f}')} / {g(s['try_p99'], '{:.0f}')} us; "
                  f"valid {s['wait_valid']} / {s['try_valid']} {s['wait_limits']} / {s['try_limits']}")
    if hist:
        print('\n== the lock in cycles (block H): count, p50 / p90 / p99 / max bucket, mean')
        for h in hist:
            if not h['count']:
                continue
            print(f"{h['mode']:10s} {h['rate']:5.1f} Mpps {h['label']:26s} {h['hist']:9s} n {h['count']:10d} "
                  f"p50 {h['p50']:7d} p90 {h['p90']:7d} p99 {h['p99']:8d} max {h['max']:9d} mean {h['mean']:9.0f}"
                  f"{'' if h['passed'] else '  (run not valid)'}")


if __name__ == '__main__':
    main()
