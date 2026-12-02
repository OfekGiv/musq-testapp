#!/usr/bin/env python3
"""The tables of the sw-sq synchronisation campaign, from runs.csv, points-T.csv and linecost.csv -> analysis.json.

Per point (the mean of its valid runs): busy cycles a packet over the active cores (packet-weighted), the send passes
a packet, and the perf counters a packet and a pass. A send pass is one rte_eth_tx_burst call = one sw-sq claim; the
plain and mu_sq cases run the same app loop, so they take the passes a packet of the sw-sq case at the same point.

Three estimates of what the sharing costs:
  1. the difference of cycles a packet at matched settings (sw-sq - its control);
  2. the fit cycles/pkt = a + c x passes/pkt over the bursts: c = cycles a send pass, a = cycles a packet;
     block K: code path = c(sw-sq, 1 sharer) - c(plain, 1), contention(k) = [c(sw-sq, k) - c(plain, k)] - code path;
     block N: c(sw-sq, N) - c(mu_sq, N);
  3. the cache-line transfers a pass that perf counted (RFO and data-read requests answered HITM by another core),
     sw-sq - control, times what linecost measured for one transfer on this CPU.

  analyze.py [--print]
"""
import csv
import json
import os
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RUNS = os.path.join(ROOT, 'runs.csv')
POINTS = os.path.join(ROOT, 'points-T.csv')
LINECOST = os.path.join(ROOT, 'linecost.csv')
OUT = os.path.join(ROOT, 'analysis.json')
NUM = ('cyc_pkt', 'cyc_pkt_max', 'cyc_pkt_mean_cores', 'pkts_per_rx_burst', 'pkts_per_claim', 'db_rings_per_claim',
       'db_busy_frac', 'comp_calls_per_claim', 'comp_busy_frac', 'hitm_ld_pkt', 'hitm_rfo_pkt', 'hitm_rd_pkt',
       'lock_ld_pkt', 'mclear_pkt', 'ins_pkt', 'offered_mpps', 'forwarded_mpps', 'rtt_p50', 'rtt_p99', 'rtt_max',
       'matched_pct', 'flow_reorders', 'work_cyc_pkt', 'nf_cyc_pkt', 'tx_doorbells_per_pkt')
CNT = ('hitm_ld', 'hitm_rfo', 'hitm_rd', 'lock_ld', 'mclear')


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def rows_of(path):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


def points():
    """id -> the mean of the valid counted runs of a K or N point, with the run counts."""
    by = defaultdict(list)
    for r in rows_of(RUNS):
        if r['block'] in ('K', 'N') and r['phase'] in ('main', 'rerun'):
            by[r['id']].append(r)
    out = {}
    for pid, rr in by.items():
        ok = [r for r in rr if r['pass'] == 'True' and r['perf'] == 'stat']
        p = dict(id=pid, block=rr[0]['block'], design=rr[0]['design'], n=int(rr[0]['n']), k=int(rr[0]['k']),
                 burst=int(rr[0]['burst']), rate_core=float(rr[0]['rate_core']), runs=len(rr), valid=len(ok),
                 flagged=sum(1 for r in ok if r.get('perf_start_lost')),
                 invalid='; '.join(sorted({r['limit'] for r in rr if r['pass'] != 'True'})),
                 whole_run='; '.join(sorted({r['whole_run_limit'] for r in ok if r['whole_run_limit']})),
                 cpu_per_core=ok[0]['cpu_per_core'] if ok else '')
        for k in NUM:
            v = [num(r[k]) for r in ok if num(r[k]) is not None]
            p[k] = sum(v) / len(v) if v else None
        v = [num(r['cyc_pkt']) for r in ok]
        p['cyc_pkt_spread'] = max(v) - min(v) if len(v) > 1 else None
        out[pid] = p
    return out


def fit(xy):
    """Least squares y = a + c x. Returns a, c, R^2, n."""
    xy = [(x, y) for x, y in xy if x is not None and y is not None]
    n = len(xy)
    if n < 3:
        return None
    mx, my = sum(x for x, _ in xy) / n, sum(y for _, y in xy) / n
    sxx = sum((x - mx) ** 2 for x, _ in xy)
    sxy = sum((x - mx) * (y - my) for x, y in xy)
    c = sxy / sxx
    a = my - c * mx
    ss = sum((y - my) ** 2 for _, y in xy)
    res = sum((y - a - c * x) ** 2 for x, y in xy)
    return dict(a=a, c=c, r2=1 - res / ss if ss else 1.0, n=n)


def linecost():
    """(cores, think) -> {op: shared - private median cycles}, and the private medians."""
    out = defaultdict(dict)
    for r in rows_of(LINECOST):
        op, where = r['op'].rsplit('_', 1)
        out[(r['cores'], int(r['think_cycles']))][(op, where)] = float(r['median_cycles'])
    res = {}
    for key, d in out.items():
        e = d.get(('empty', 'none'), 0)
        res[f'{key[0]}, think {key[1]}'] = {
            op: dict(private=d[(op, 'private')] - e if (op, 'private') in d else None,
                     shared=d[(op, 'shared')] - e if (op, 'shared') in d else None,
                     transfer=(d[(op, 'shared')] - d[(op, 'private')]
                               if (op, 'shared') in d and (op, 'private') in d else None))
            for op in ('xadd', 'or', 'ttas', 'store', 'load')}
    return res


def transfer_cost(lc, cores):
    """What one transfer costs: the mean of xadd and load, shared - private, at this many cores (think 20000)."""
    name = {1: '1 core', 2: '2 cores', 4: '4 cores', 8: '8 cores'}.get(cores)
    d = lc.get(f'{name}, think 20000') if name else None
    if not d:
        return None
    v = [d[op]['transfer'] for op in ('xadd', 'or', 'load') if d[op]['transfer'] is not None]
    return sum(v) / len(v) if v else None


def passes(pts, block, key, b, r):
    """Send passes a packet at a point: 1 / the packets a claim of the sw-sq cases there."""
    ids = ([f'K_sw_k{key}_b{b}_r{r}'] if block == 'K' else
           [f'N_stride_n{key}_b{b}_r{r}', f'N_claims_n{key}_b{b}_r{r}'])
    v = [pts[i]['pkts_per_claim'] for i in ids if i in pts and pts[i]['pkts_per_claim']]
    return len(v) / sum(v) if v else None


def per_pass(p, x):
    return {c: (p[f'{c}_pkt'] / x if p.get(f'{c}_pkt') is not None and x else None) for c in CNT}


def analyse():
    pts = points()
    lc = linecost()
    rates = sorted({p['rate_core'] for p in pts.values()})
    bursts = sorted({p['burst'] for p in pts.values()})
    res = dict(points=pts, linecost=lc, K=[], N=[], fits=[], K_split=[], N_split=[], idle=[], T=[], bridge=[])
    g = lambda r: f'{r:g}'  # noqa: E731
    # block K
    for r in rates:
        for k in (1, 2, 4, 8):
            xy = {'sw': [], 'plain': []}
            for b in bursts:
                sw, pl = pts.get(f'K_sw_k{k}_b{b}_r{g(r)}'), pts.get(f'K_plain_k{k}_b{b}_r{g(r)}')
                if not sw or not pl or sw['cyc_pkt'] is None or pl['cyc_pkt'] is None:
                    continue
                x = passes(pts, 'K', k, b, g(r))
                xy['sw'].append((x, sw['cyc_pkt']))
                xy['plain'].append((x, pl['cyc_pkt']))
                d = sw['cyc_pkt'] - pl['cyc_pkt']
                sp, pp = per_pass(sw, x), per_pass(pl, x)
                res['K'].append(dict(rate_core=r, k=k, burst=b, pkts_per_pass=1 / x if x else None,
                                     plain=pl['cyc_pkt'], sw=sw['cyc_pkt'], delta_pkt=d,
                                     delta_pass=d / x if x else None, sw_max=sw['cyc_pkt_max'],
                                     plain_max=pl['cyc_pkt_max'], db_busy=sw['db_busy_frac'],
                                     comp_busy=sw['comp_busy_frac'], rx_burst=sw['pkts_per_rx_burst'],
                                     **{f'sw_{c}_pass': sp[c] for c in CNT}, **{f'plain_{c}_pass': pp[c] for c in CNT},
                                     sw_rtt_p50=sw['rtt_p50'], plain_rtt_p50=pl['rtt_p50'], sw_rtt_p99=sw['rtt_p99'],
                                     plain_rtt_p99=pl['rtt_p99'], sw_valid=sw['valid'], plain_valid=pl['valid']))
            for d in ('sw', 'plain'):
                f = fit(xy[d])
                if f:
                    res['fits'].append(dict(block='K', design='swsq-claims' if d == 'sw' else 'plain', key=k,
                                            rate_core=r, **f))
    fk = {(f['design'], f['key'], f['rate_core']): f for f in res['fits'] if f['block'] == 'K'}
    for r in rates:
        base = (fk.get(('swsq-claims', 1, r)), fk.get(('plain', 1, r)))
        for k in (1, 2, 4, 8):
            s, p = fk.get(('swsq-claims', k, r)), fk.get(('plain', k, r))
            if not s or not p:
                continue
            code = base[0]['c'] - base[1]['c'] if all(base) else None
            row = [x for x in res['K'] if x['rate_core'] == r and x['k'] == k and x['burst'] == 32]
            tr = None
            if row and row[0]['sw_hitm_rfo_pass'] is not None:
                tr = (row[0]['sw_hitm_rfo_pass'] + row[0]['sw_hitm_rd_pass']
                      - row[0]['plain_hitm_rfo_pass'] - row[0]['plain_hitm_rd_pass'])
            cost = transfer_cost(lc, max(2, k))
            res['K_split'].append(dict(rate_core=r, k=k, c_sw=s['c'], c_plain=p['c'], a_sw=s['a'], a_plain=p['a'],
                                       r2_sw=s['r2'], r2_plain=p['r2'], pass_extra=s['c'] - p['c'],
                                       code_path=code, contention=(s['c'] - p['c'] - code) if code is not None else None,
                                       pkt_extra=s['a'] - p['a'], transfers_pass_b32=tr, transfer_cycles=cost,
                                       predicted=tr * cost if tr is not None and cost else None))
    # block N
    for r in rates:
        for n in (2, 4, 8):
            xy = defaultdict(list)
            for b in bursts:
                c = {d: pts.get(f'N_{d}_n{n}_b{b}_r{g(r)}') for d in ('stride', 'claims', 'musq', 'musqdb')}
                if not c['musq'] or c['musq']['cyc_pkt'] is None:
                    continue
                x = passes(pts, 'N', n, b, g(r))
                row = dict(rate_core=r, n=n, burst=b, pkts_per_pass=1 / x if x else None)
                mp = per_pass(c['musq'], x)
                for d, p in c.items():
                    if not p or p['cyc_pkt'] is None:
                        continue
                    xy[d].append((x, p['cyc_pkt']))
                    pp = per_pass(p, x)
                    row.update({d: p['cyc_pkt'], f'{d}_max': p['cyc_pkt_max'], f'{d}_valid': p['valid'],
                                f'{d}_rtt_p50': p['rtt_p50'], f'{d}_rtt_p99': p['rtt_p99'],
                                f'{d}_db_busy': p['db_busy_frac'], f'{d}_comp_busy': p['comp_busy_frac'],
                                f'{d}_reorders': p['flow_reorders'], **{f'{d}_{k}_pass': pp[k] for k in CNT}})
                    if d != 'musq':
                        row[f'{d}_delta_pkt'] = p['cyc_pkt'] - c['musq']['cyc_pkt']
                        row[f'{d}_delta_pass'] = (p['cyc_pkt'] - c['musq']['cyc_pkt']) / x if x else None
                        if pp['hitm_rfo'] is not None and mp['hitm_rfo'] is not None:
                            row[f'{d}_transfers_pass'] = (pp['hitm_rfo'] + pp['hitm_rd'] - mp['hitm_rfo'] - mp['hitm_rd'])
                res['N'].append(row)
            for d, v in xy.items():
                f = fit(v)
                if f:
                    res['fits'].append(dict(block='N', design=d, key=n, rate_core=r, **f))
    fn = {(f['design'], f['key'], f['rate_core']): f for f in res['fits'] if f['block'] == 'N'}
    for r in rates:
        for n in (2, 4, 8):
            m = fn.get(('musq', n, r))
            for d in ('stride', 'claims'):
                s = fn.get((d, n, r))
                if not s or not m:
                    continue
                row = [x for x in res['N'] if x['rate_core'] == r and x['n'] == n and x['burst'] == 32]
                tr = row[0].get(f'{d}_transfers_pass') if row else None
                cost = transfer_cost(lc, n)
                res['N_split'].append(dict(rate_core=r, n=n, design=d, c_sw=s['c'], c_musq=m['c'], a_sw=s['a'],
                                           a_musq=m['a'], r2_sw=s['r2'], r2_musq=m['r2'], pass_extra=s['c'] - m['c'],
                                           pkt_extra=s['a'] - m['a'], transfers_pass_b32=tr, transfer_cycles=cost,
                                           predicted=tr * cost if tr is not None and cost else None))
    # the bridge cases: the configuration of record against the plain loop at N = 4, burst 32
    for r in rates:
        row = dict(rate_core=r)
        for d in ('stride', 'musq', 'striderec', 'musqrec'):
            p = pts.get(f'N_{d}_n4_b32_r{g(r)}')
            row[d] = p['cyc_pkt'] if p else None
        if all(row[d] is not None for d in ('stride', 'musq', 'striderec', 'musqrec')):
            row.update(delta_plain_loop=row['stride'] - row['musq'], delta_record=row['striderec'] - row['musqrec'])
            res['bridge'].append(row)
    # idle baselines and the strict maxima
    for r in rows_of(RUNS):
        if r['block'] == 'Z':
            res['idle'].append(dict(id=r['id'], design=r['design'], **{f'{c}_per_s': num(r[f'{c}_per_s']) for c in CNT},
                                    ins_per_s=num(r['ins_per_s']), cyc_per_s=num(r['cyc_per_s'])))
    tp = {(p['layout'], p['work'], p['design']): p for p in rows_of(POINTS)}
    for lay in ('2x2', '2x4'):
        for w in ('nat', 'spin'):
            m, s, mdb = (tp.get((lay, w, d)) for d in ('musq', 'swsq-stride', 'musq-db128'))
            if not m and not s:
                continue
            cores = 2 * int(lay[2])
            row = dict(layout=lay, work=w, cores=cores)
            for name, p in (('musq', m), ('stride', s), ('musqdb', mdb)):
                if p:
                    row.update({f'{name}_max': num(p['max_mpps']), f'{name}_cyc': num(p['cyc_pkt']),
                                f'{name}_cyc_max': num(p['cyc_pkt_max']), f'{name}_cpu': p['cpu_per_core'],
                                f'{name}_fail': p['first_fail_limit'], f'{name}_work_cyc': num(p['work_cyc_pkt']),
                                f'{name}_nf_cyc': num(p['nf_cyc_pkt']), f'{name}_hitm_rfo': num(p['hitm_rfo_pkt']),
                                f'{name}_hitm_rd': num(p['hitm_rd_pkt']), f'{name}_lock_ld': num(p['lock_ld_pkt']),
                                f'{name}_per_core': num(p['max_mpps']) / cores})
            if m and s:
                row['ratio'] = num(s['max_mpps']) / num(m['max_mpps'])
                row['delta_cyc'] = num(s['cyc_pkt']) - num(m['cyc_pkt'])
            res['T'].append(row)
    return res


def table(rows, cols, fmt='{:.1f}'):
    if not rows:
        return '(no rows)'
    f = lambda v: '-' if v is None else fmt.format(v) if isinstance(v, float) else str(v)  # noqa: E731
    out = ['| ' + ' | '.join(cols) + ' |', '|' + '---|' * len(cols)]
    out += ['| ' + ' | '.join(f(r.get(c)) for c in cols) + ' |' for r in rows]
    return '\n'.join(out)


def main():
    res = analyse()
    json.dump(res, open(OUT, 'w'), indent=1)
    if '--print' not in sys.argv:
        pts = res['points'].values()
        print(f"{OUT}: {len(res['points'])} points ({sum(p['valid'] for p in pts)} valid runs of "
              f"{sum(p['runs'] for p in pts)}, {sum(p['flagged'] for p in pts)} of them with a loss at the start "
              f"of perf; points without a valid run: {[p['id'] for p in pts if not p['valid']]}), "
              f"{len(res['fits'])} fits, {len(res['T'])} strict rows")
        return
    print('## K: cycles a packet, sw-sq claims against plain SQs\n')
    print(table(res['K'], ['rate_core', 'k', 'burst', 'pkts_per_pass', 'plain', 'sw', 'delta_pkt', 'delta_pass',
                           'sw_hitm_rfo_pass', 'sw_hitm_rd_pass', 'sw_hitm_ld_pass', 'sw_lock_ld_pass',
                           'plain_hitm_rfo_pass', 'plain_hitm_rd_pass', 'db_busy', 'comp_busy'], '{:.2f}'))
    print('\n## K: the fit, per send pass\n')
    print(table(res['K_split'], ['rate_core', 'k', 'a_plain', 'a_sw', 'c_plain', 'c_sw', 'r2_sw', 'pass_extra',
                                 'code_path', 'contention', 'transfers_pass_b32', 'transfer_cycles', 'predicted']))
    print('\n## N: cycles a packet on one ring\n')
    print(table(res['N'], ['rate_core', 'n', 'burst', 'pkts_per_pass', 'musq', 'musqdb', 'stride', 'claims',
                           'stride_delta_pkt', 'claims_delta_pkt', 'stride_delta_pass', 'stride_transfers_pass',
                           'claims_transfers_pass', 'stride_lock_ld_pass', 'musq_lock_ld_pass', 'stride_db_busy',
                           'stride_comp_busy'], '{:.2f}'))
    print('\n## N: the fit, per send pass\n')
    print(table(res['N_split'], ['rate_core', 'n', 'design', 'a_musq', 'a_sw', 'c_musq', 'c_sw', 'r2_sw', 'pass_extra',
                                 'pkt_extra', 'transfers_pass_b32', 'transfer_cycles', 'predicted']))
    print('\n## Bridge (N = 4, burst 32)\n')
    print(table(res['bridge'], ['rate_core', 'musq', 'stride', 'delta_plain_loop', 'musqrec', 'striderec',
                                'delta_record']))
    print('\n## Idle\n')
    print(table(res['idle'], ['id', 'hitm_ld_per_s', 'hitm_rfo_per_s', 'hitm_rd_per_s', 'lock_ld_per_s', 'mclear_per_s'],
                '{:.0f}'))
    print('\n## T: strict maxima\n')
    print(table(res['T'], ['layout', 'work', 'musq_max', 'stride_max', 'ratio', 'musqdb_max', 'musq_cyc', 'stride_cyc',
                           'delta_cyc', 'musq_cpu', 'stride_cpu', 'musq_fail', 'stride_fail'], '{:.2f}'))
    print('\n## linecost (median cycles, measurement subtracted)\n')
    for k, d in res['linecost'].items():
        print(k, {op: (v['private'], v['shared']) for op, v in d.items()})


if __name__ == '__main__':
    main()
