#!/usr/bin/env python3
"""analysis.json from runs.csv and points.csv of the lanes-scaling campaign (2026-12-02); prints the tables.

The maxima (blocks M, W): the passing runs of the search at the maximum give the rates, the CPU, the cycles and the
RTT; the two counter runs at the maximum the counters. The ladders (blocks L, I): the two runs of a point.
Synchronisation = sw-sq minus mu_sq at the same width, work and load: in busy cycles a packet a core (the app's own
accounting: cycles of the passes that carried packets / packets) and, times the packets a send pass, a send pass.
With 1 us of work every pass carries packets, so the busy share is 100 % at any rate near the maximum and the busy
cycles a packet are only the clock over the rate: there the capacity is read from the overloaded runs of the search
(what the full cores forwarded), table "saturated".

The pools (finding 75): mu_sq 1x8 ran with the pools the app derives, 8 x 65,535 mbufs, and those, not the lanes,
held its ring at 34 Mpps. Where the same command line was measured with `--pool-size 16383` (8 x 16,383, sw-sq
1x8's amount in all; docs/results/lanes8-pool-2026-12-02) that point is the one of record here and the first one
is kept beside it (`first_run`). A point that still has the large pools is marked `large_pools`."""
import csv
import glob
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TSC = 2395.0            # cycles a microsecond on danger51
NS = (2, 4, 8)
CASES = [('rss1', 'RSS, 1 core', 'rss', 1)] + [(f'{d}1x{n}', f'{lab} 1x{n}', d, n)
                                               for d, lab in (('musq', 'mu_sq'), ('swsq', 'sw-sq')) for n in NS]
CORES = {c: n for c, _, _, n in CASES}
LABEL = {c: lab for c, lab, _, _ in CASES}
WORKS = [('w0', 'no work'), ('nat', 'NAT'), ('w1', '1 us of work')]
W_LABEL = dict(WORKS)
RTT = ['rtt_min', 'rtt_mean', 'rtt_p50', 'rtt_p90', 'rtt_p99', 'rtt_p999', 'rtt_p9999', 'rtt_max']
CNT = ['lock_ld', 'hitm_ld', 'rfo_hitm', 'rd_hitm', 'pf_hitm', 'gave_m_inv', 'gave_m_shared']
MEANS = (['offered_mpps', 'forwarded_mpps', 'cyc_pkt', 'cyc_pkt_max', 'work_cyc_pkt', 'nf_cyc_pkt', 'pkts_per_rx_burst',
          'pkts_per_claim', 'db_rings_per_claim', 'db_busy_frac', 'comp_busy_frac', 'tx_doorbells_per_pkt',
          'matched_pct'] + RTT[:-1])
POOL_DIR = os.path.join(os.path.dirname(ROOT), 'lanes8-pool-2026-12-02')
POOL_CASE = {'musq1x8': 'musq1x8_t32k_p16k'}    # this campaign's case -> the same command line with --pool-size 16383
LARGE_POOLS = 300000    # mbufs in all; 262 K sent at the full rate (finding 33), 524 K did not (findings 33, 75)


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def mean(rows, k):
    v = [num(r.get(k)) for r in rows]
    v = [x for x in v if x is not None]
    return sum(v) / len(v) if v else None


def spread(rows, k='cyc_pkt'):
    v = [num(r.get(k)) for r in rows]
    v = [x for x in v if x is not None]
    return max(v) - min(v) if len(v) > 1 else None


def cpu(rows):
    per = [[float(x) for x in r['cpu_per_core'].split('/')] for r in rows if r.get('cpu_per_core')]
    if not per:
        return None, None, None
    core = [sum(x) / len(x) for x in zip(*per)]
    return core, sum(core) / len(core), max(core)


def summary(rows):
    """What a set of runs of one point shows."""
    core, busy, busy_max = cpu(rows)
    out = {k: mean(rows, k) for k in MEANS}
    out.update(cpu_per_core=core, busy=busy, busy_max=busy_max, runs=len(rows),
               rtt_max=max((num(r.get('rtt_max')) or 0 for r in rows), default=None),
               reorders=sum(int(num(r.get('flow_reorders')) or 0) for r in rows),
               sn_gap_slots=sum(int(num(r.get('sn_gap_slots')) or 0) for r in rows),
               sn_late=sum(int(num(r.get('sn_late')) or 0) for r in rows),
               sn_rebase=sum(int(num(r.get('sn_rebase')) or 0) for r in rows))
    if out['cyc_pkt'] is not None:
        out['own_cyc'] = out['cyc_pkt'] - (out['work_cyc_pkt'] or 0) - (out['nf_cyc_pkt'] or 0)
    return out


def counters(rows):
    out = {}
    for k in CNT:
        # a counter is in one event set or in both; a run of the other set leaves the cell empty
        v = [num(r.get(f'{k}_pkt')) for r in rows if r.get('evset')]
        v = [x for x in v if x is not None]
        out[k] = sum(v) / len(v) if v else None
    return out


def load(root):
    rp, pp = os.path.join(root, 'runs.csv'), os.path.join(root, 'points.csv')
    return (list(csv.DictReader(open(rp))) if os.path.exists(rp) else [],
            list(csv.DictReader(open(pp))) if os.path.exists(pp) else [])


def pools_of(root, rid):
    """The pools the DUT made in a run of this id, from its log: (pools, mbufs a pool)."""
    for f in sorted(glob.glob(os.path.join(root, 'raw', f'dut_*{rid}*.log'))):
        got = [int(x) for x in re.findall(r'mempool \S+: (\d+) mbufs', open(f, errors='replace').read())]
        if got:
            return len(got), got[0]
    return None, None


def point(case, work, pr, runs, rid, root):
    """A maximum: the passing runs of the search at it, its counter runs, the overloaded runs of the search."""
    mx = float(pr['max_mpps'])
    mine = [r for r in runs if r['id'] == rid and r['block'] in ('S', 'M', 'W')]
    ok = [r for r in mine if r['phase'] in ('ladder', 'bisect', 'confirm') and r['pass'] == 'True'
          and abs(float(r['target_mpps']) - mx) < 1e-6]
    cnt = [r for r in mine if r['phase'] == 'counters']
    n = CORES[case]
    p = dict(case=case, label=LABEL[case], design=next(d for c, _, d, _ in CASES if c == case), cores=n, work=work,
             work_label=W_LABEL[work], max_mpps=mx, mpps_per_core=mx / n, first_fail_mpps=num(pr['first_fail_mpps']),
             first_fail=pr['first_fail_limit'], resolution=num(pr['resolution']), search_runs=int(float(pr['runs'])),
             cyc_core_tsc=TSC * n / mx, **summary(ok), **{f'{k}_pkt': v for k, v in counters(cnt).items()},
             counter_runs_lossless=sum(1 for r in cnt if r['pass'] == 'True'), counter_runs=len(cnt))
    p['limited_by'] = limited(p)
    # the overloaded runs of the search that failed on RX loss alone: what the full cores forwarded
    p['over'] = sorted((dict(offered=float(r['target_mpps']), forwarded=num(r['forwarded_mpps']),
                             cyc_pkt=num(r['cyc_pkt']), gaps=num(r.get('sn_gap_slots')),
                             pkts_per_claim=num(r.get('pkts_per_claim')))
                        for r in mine if r['phase'] in ('ladder', 'bisect') and r['pass'] != 'True'
                        and r['limit'] == 'RX'), key=lambda x: x['offered'])
    if p['over']:
        p['sat_mpps'] = max(o['forwarded'] for o in p['over'])
        p['sat_cyc_pkt'] = min(o['cyc_pkt'] for o in p['over'])
    ppc = p.get('pkts_per_claim')
    if ppc:
        p['lock_ld_pass'] = (p['lock_ld_pkt'] or 0) * ppc
        p['hitm_ld_pass'] = (p['hitm_ld_pkt'] or 0) * ppc
    pools, mbufs = pools_of(root, rid)
    if pools:
        p.update(pools=pools, pool_mbufs=mbufs, mbufs_in_all=pools * mbufs, pools_label=f'{pools} x {mbufs:,}',
                 large_pools=pools * mbufs > LARGE_POOLS)
    return p


def limited(p):
    f = p.get('first_fail') or ''
    full = (p.get('busy') or 0) >= 97
    if 'TX' in f:
        return "the ring's TX" + (' (cores full too)' if full else '')
    if 'RX' in f:
        return 'the cores' if full else 'RX loss, cores not full'
    return f or '-'


def main():
    runs, pcsv = load(ROOT)
    judged = [r for r in runs if r['phase'] in ('ladder', 'bisect', 'confirm', 'fixed', 'rerun')]
    out = dict(order=dict(judged_runs=len(judged),
                          out_of_order=sum(1 for r in judged if int(num(r.get('flow_reorders')) or 0) > 0),
                          failed_on_order=sum(1 for r in judged if 'ORDER' in (r.get('limit') or ''))),
               runs=len(runs))
    # ---- the maxima
    points = [point(pr['case'], pr['work'], pr, runs, f"{pr['case']}_{pr['work']}_b32", ROOT) for pr in pcsv]
    # ---- the same command line with pools of sw-sq 1x8's amount, where it was measured (finding 75)
    pool_runs, pool_pts = load(POOL_DIR)
    pool_judged = [r for r in pool_runs if r['phase'] in ('ladder', 'bisect', 'confirm')]
    fixed = []
    for i, p in enumerate(points):
        alt = POOL_CASE.get(p['case'])
        pr = next((x for x in pool_pts if x['case'] == alt and x['work'] == p['work']), None) if alt else None
        if not pr:
            continue
        rid = f"{alt}_{p['work']}_b32"
        q = point(p['case'], p['work'], pr, pool_runs, rid, POOL_DIR)
        q.update(source=os.path.basename(POOL_DIR), source_case=alt,
                 first_run={k: p.get(k) for k in ('max_mpps', 'mpps_per_core', 'first_fail_mpps', 'first_fail',
                                                  'limited_by', 'busy', 'busy_max', 'own_cyc', 'rtt_p50', 'rtt_p99',
                                                  'pools_label', 'mbufs_in_all', 'search_runs')})
        mine = [r for r in pool_judged if r['id'] == rid]
        fixed.append(dict(case=p['case'], work=p['work'], runs=len(mine),
                          out_of_order=sum(1 for r in mine if int(num(r.get('flow_reorders')) or 0) > 0)))
        points[i] = q
    out['pool_fixed'] = fixed
    out['points'] = points
    by = {(p['case'], p['work']): p for p in points}
    rss = {w: by.get(('rss1', w)) for w, _ in WORKS}
    for p in points:
        r = rss.get(p['work'])
        if r:
            p['over_rss'] = p['max_mpps'] / r['max_mpps']
            p['core_over_rss'] = p['mpps_per_core'] / r['mpps_per_core']
    # ---- sw-sq minus mu_sq at the maxima
    sync = []
    for w, wl in WORKS:
        for n in NS:
            mu, sw = by.get((f'musq1x{n}', w)), by.get((f'swsq1x{n}', w))
            if not (mu and sw):
                continue
            d = sw['own_cyc'] - mu['own_cyc']
            # the difference is the synchronisation only where the cores limit both and their busy share is measured
            cores = mu['limited_by'] == 'the cores' and sw['limited_by'] == 'the cores' and w != 'w1'
            dh = (None if sw.get('hitm_ld_pkt') is None or mu.get('hitm_ld_pkt') is None
                  else sw['hitm_ld_pkt'] - mu['hitm_ld_pkt'])
            sync.append(dict(work=w, work_label=wl, lanes=n, musq=mu['max_mpps'], swsq=sw['max_mpps'],
                             cores_limit_both=cores, d_cyc_pkt_cores=d if cores else None,
                             d_cyc_pass_cores=d * sw['pkts_per_claim'] if cores and sw.get('pkts_per_claim') else None,
                             d_hitm_pass=dh * sw['pkts_per_claim'] if dh is not None and sw.get('pkts_per_claim') else None,
                             ratio=sw['max_mpps'] / mu['max_mpps'], musq_limited=mu['limited_by'],
                             swsq_limited=sw['limited_by'], musq_busy=mu['busy'], swsq_busy=sw['busy'],
                             musq_cyc=mu['own_cyc'], swsq_cyc=sw['own_cyc'], d_cyc_pkt=d,
                             d_cyc_tsc=sw['cyc_core_tsc'] - mu['cyc_core_tsc'], pkts_per_pass=sw['pkts_per_claim'],
                             d_cyc_pass=d * sw['pkts_per_claim'] if sw.get('pkts_per_claim') else None,
                             lock_ld_pass=sw.get('lock_ld_pass'), hitm_ld_pass=sw.get('hitm_ld_pass'),
                             db_busy=sw['db_busy_frac'], comp_busy=sw['comp_busy_frac']))
    out['sync_max'] = sync
    # ---- saturated cores (1 us of work): sw-sq minus mu_sq from what the overloaded cores forwarded
    sat = []
    for n in NS:
        mu, sw = by.get((f'musq1x{n}', 'w1')), by.get((f'swsq1x{n}', 'w1'))
        if not (mu and sw and mu.get('over') and sw.get('over')):
            continue
        common = sorted({o['offered'] for o in mu['over']} & {o['offered'] for o in sw['over']})
        row = dict(lanes=n, musq_sat_mpps=mu['sat_mpps'], swsq_sat_mpps=sw['sat_mpps'], musq_best=mu['sat_cyc_pkt'],
                   swsq_best=sw['sat_cyc_pkt'], d_best=sw['sat_cyc_pkt'] - mu['sat_cyc_pkt'],
                   db_busy=sw['db_busy_frac'], comp_busy=sw['comp_busy_frac'])
        if common:
            m = next(o for o in mu['over'] if o['offered'] == common[0])
            x = next(o for o in sw['over'] if o['offered'] == common[0])
            row.update(offered=common[0], musq_fwd=m['forwarded'], swsq_fwd=x['forwarded'], musq_cyc=m['cyc_pkt'],
                       swsq_cyc=x['cyc_pkt'], d_cyc_pkt=x['cyc_pkt'] - m['cyc_pkt'],
                       d_pct=100 * (x['cyc_pkt'] - m['cyc_pkt']) / m['cyc_pkt'], pkts_per_pass=x['pkts_per_claim'],
                       d_cyc_pass=(x['cyc_pkt'] - m['cyc_pkt']) * x['pkts_per_claim'] if x['pkts_per_claim'] else None)
        sat.append(row)
    out['sync_sat'] = sat
    # ---- the ladders
    ladder = []
    for blk, mode in (('L', 'accumulate'), ('I', 'immediate')):
        for case, lab, design, n in CASES:
            rates = sorted({float(r['target_mpps']) for r in runs
                            if r['block'] == blk and r['id'].startswith(case + '_w0_r')})
            for rate in rates:
                mine = [r for r in runs if r['block'] == blk and r['id'].startswith(case + '_w0_r')
                        and abs(float(r['target_mpps']) - rate) < 1e-6]
                ok = [r for r in mine if r['pass'] == 'True']
                use = ok or mine
                row = dict(mode=mode, case=case, label=lab, design=design, cores=n, rate=rate, rate_core=rate / n,
                           valid_runs=len(ok), all_runs=len(mine),
                           limits='+'.join(sorted({r['limit'] for r in mine if r['limit']})),
                           **summary(use), **{f'{k}_pkt': v for k, v in counters(use).items()})
                row['cyc_spread'] = spread(use)
                if row.get('cyc_pkt') is not None and row.get('pkts_per_rx_burst'):
                    row['pass_cyc'] = row['cyc_pkt'] * row['pkts_per_rx_burst']   # a pass that carried packets
                if row.get('pkts_per_claim'):
                    row['lock_ld_pass'] = (row['lock_ld_pkt'] or 0) * row['pkts_per_claim']
                    row['hitm_ld_pass'] = (row['hitm_ld_pkt'] or 0) * row['pkts_per_claim']
                ladder.append(row)
    out['ladder'] = ladder
    lby = {(r['mode'], r['case'], r['rate']): r for r in ladder}
    sl = []
    for mode in ('accumulate', 'immediate'):
        for n in NS:
            for rate in sorted({r['rate'] for r in ladder if r['mode'] == mode}):
                mu, sw = lby.get((mode, f'musq1x{n}', rate)), lby.get((mode, f'swsq1x{n}', rate))
                if not (mu and sw) or mu['cyc_pkt'] is None or sw['cyc_pkt'] is None:
                    continue
                d = sw['cyc_pkt'] - mu['cyc_pkt']
                ppc = sw.get('pkts_per_claim')
                dl = (sw.get('lock_ld_pkt') or 0) - (mu.get('lock_ld_pkt') or 0)
                dh = (sw.get('hitm_ld_pkt') or 0) - (mu.get('hitm_ld_pkt') or 0)
                sl.append(dict(mode=mode, lanes=n, rate=rate, rate_core=rate / n, musq_cyc=mu['cyc_pkt'],
                               d_halfrange=((mu.get('cyc_spread') or 0) + (sw.get('cyc_spread') or 0)) / 2,
                               musq_rxb=mu['pkts_per_rx_burst'], swsq_rxb=sw['pkts_per_rx_burst'],
                               musq_pass=mu.get('pass_cyc'), swsq_pass=sw.get('pass_cyc'),
                               d_pass=(sw['pass_cyc'] - mu['pass_cyc']) if mu.get('pass_cyc') and sw.get('pass_cyc') else None,
                               d_lock_pkt=dl, d_hitm_pkt=dh, d_lock_pass=dl * ppc if ppc else None,
                               d_hitm_pass=dh * ppc if ppc else None,
                               swsq_cyc=sw['cyc_pkt'], d_cyc_pkt=d, pkts_per_pass=sw['pkts_per_claim'],
                               d_cyc_pass=d * sw['pkts_per_claim'] if sw.get('pkts_per_claim') else None,
                               musq_busy=mu['busy'], swsq_busy=sw['busy'], lock_ld_pass=sw.get('lock_ld_pass'),
                               hitm_ld_pass=sw.get('hitm_ld_pass'), db_busy=sw['db_busy_frac'],
                               comp_busy=sw['comp_busy_frac'], musq_p50=mu['rtt_p50'], swsq_p50=sw['rtt_p50'],
                               musq_p99=mu['rtt_p99'], swsq_p99=sw['rtt_p99'], valid=min(mu['valid_runs'], sw['valid_runs'])))
    out['sync_ladder'] = sl
    json.dump(out, open(os.path.join(ROOT, 'analysis.json'), 'w'), indent=1)

    g = lambda v, f='{:.1f}': '-' if v is None else f.format(v)  # noqa: E731
    print(f"runs {out['runs']}, judged {out['order']['judged_runs']}, out of order {out['order']['out_of_order']}")
    print('\n== maxima')
    for p in points:
        print(f"{p['label']:12s} {p['work_label']:13s} max {p['max_mpps']:6.2f} ({p['mpps_per_core']:5.2f} a core, "
              f"{g(p.get('over_rss'), '{:.2f}')} x RSS) next {g(p['first_fail_mpps'], '{:g}')} fails {p['first_fail']:6s} "
              f"busy {g(p['busy'])} % (max {g(p['busy_max'])}) own cyc/pkt {g(p.get('own_cyc'))} "
              f"RTT p50/p99/p99.9/max {g(p['rtt_p50'], '{:.0f}')}/{g(p['rtt_p99'], '{:.0f}')}/"
              f"{g(p['rtt_p999'], '{:.0f}')}/{g(p['rtt_max'], '{:.0f}')} us | lock/pkt {g(p['lock_ld_pkt'], '{:.3f}')} "
              f"hitm_ld/pkt {g(p['hitm_ld_pkt'], '{:.3f}')} ppc {g(p['pkts_per_claim'])} db busy "
              f"{g(p['db_busy_frac'], '{:.3f}')} | {p['limited_by']} | pools {p.get('pools_label', '-')}"
              + (f" (first run {p['first_run']['pools_label']}: {p['first_run']['max_mpps']:g})" if p.get('first_run')
                 else ' LARGE, not measured again' if p.get('large_pools') else ''))
    print('\n== sw-sq minus mu_sq at the maxima')
    for s in sync:
        print(f"{s['work_label']:13s} 1x{s['lanes']}: {s['swsq']:6.2f} / {s['musq']:6.2f} = {s['ratio']:.3f}; own cycles "
              f"{g(s['swsq_cyc'])} - {g(s['musq_cyc'])} = {g(s['d_cyc_pkt'])} a packet, {g(s['d_cyc_pass'], '{:.0f}')} a "
              f"pass ({g(s['pkts_per_pass'])} pkts); locked {g(s['lock_ld_pass'])} / fetched {g(s['hitm_ld_pass'])} a "
              f"pass; lock busy db {g(s['db_busy'], '{:.3f}')} comp {g(s['comp_busy'], '{:.3f}')}; busy "
              f"{g(s['swsq_busy'])} / {g(s['musq_busy'])} %")
    print('\n== saturated cores, 1 us of work: what the overloaded cores forwarded')
    for p in points:
        if p['work'] == 'w1' and p.get('over'):
            print(f"{p['label']:12s} " + '; '.join(f"{o['offered']:g} -> {o['forwarded']:.4f} Mpps, {o['cyc_pkt']:.1f} cyc"
                                                   f" (gaps {g(o['gaps'], '{:.0f}')}, ppc {g(o['pkts_per_claim'])})"
                                                   for o in p['over']))
    for s_ in sat:
        print(f"1x{s_['lanes']}: at {g(s_.get('offered'), '{:g}')} Mpps offered sw-sq {g(s_.get('swsq_cyc'))} - mu_sq "
              f"{g(s_.get('musq_cyc'))} = {g(s_.get('d_cyc_pkt'))} cycles a packet ({g(s_.get('d_pct'), '{:.2f}')} %), "
              f"{g(s_.get('d_cyc_pass'), '{:.0f}')} a pass; best of each {g(s_['swsq_best'])} - {g(s_['musq_best'])} = "
              f"{g(s_['d_best'])}; lock busy at the maximum db {g(s_['db_busy'], '{:.3f}')} comp {g(s_['comp_busy'], '{:.3f}')}")
    for mode in ('accumulate', 'immediate'):
        rows = [r for r in ladder if r['mode'] == mode]
        if not rows:
            continue
        print(f'\n== ladder, {mode}')
        for r in rows:
            print(f"{r['label']:12s} {r['rate']:5.1f} Mpps ({r['rate_core']:5.2f} a core) valid {r['valid_runs']}/"
                  f"{r['all_runs']} {r['limits']:6s} busy {g(r['busy'])} % cyc/pkt {g(r['cyc_pkt'])} RTT p50/p99/p99.9/max "
                  f"{g(r['rtt_p50'], '{:.0f}')}/{g(r['rtt_p99'], '{:.0f}')}/{g(r['rtt_p999'], '{:.0f}')}/"
                  f"{g(r['rtt_max'], '{:.0f}')} us pkts/rx burst {g(r['pkts_per_rx_burst'])} ppc {g(r['pkts_per_claim'])} "
                  f"db busy {g(r['db_busy_frac'], '{:.3f}')} lock/pkt {g(r['lock_ld_pkt'], '{:.3f}')} hitm/pkt "
                  f"{g(r['hitm_ld_pkt'], '{:.3f}')}")
        print(f'-- sw-sq minus mu_sq, {mode}')
        for s in (x for x in sl if x['mode'] == mode):
            print(f"1x{s['lanes']} {s['rate']:5.1f} Mpps ({s['rate_core']:5.2f} a core): {g(s['swsq_cyc'])} - "
                  f"{g(s['musq_cyc'])} = {g(s['d_cyc_pkt'])} +- {g(s['d_halfrange'])} a packet, "
                  f"{g(s['d_cyc_pass'], '{:.0f}')} a send pass ({g(s['pkts_per_pass'])} pkts); a pass with packets "
                  f"{g(s['swsq_pass'], '{:.0f}')} ({g(s['swsq_rxb'])} pkts) - {g(s['musq_pass'], '{:.0f}')} "
                  f"({g(s['musq_rxb'])} pkts) = {g(s['d_pass'], '{:.0f}')}; over mu_sq a send pass: locked "
                  f"{g(s['d_lock_pass'])} fetched {g(s['d_hitm_pass'])}; "
                  f"db busy {g(s['db_busy'], '{:.3f}')} comp busy {g(s['comp_busy'], '{:.3f}')}; RTT p50 "
                  f"{g(s['swsq_p50'], '{:.0f}')} / {g(s['musq_p50'], '{:.0f}')}, p99 {g(s['swsq_p99'], '{:.0f}')} / "
                  f"{g(s['musq_p99'], '{:.0f}')} us")


if __name__ == '__main__':
    main()
