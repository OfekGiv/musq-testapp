#!/usr/bin/env python3
"""The tables of the 1x2 cost comparison (2026-12-01): points.csv, runs.csv and the perf reports -> analysis.json.

For every strict maximum (case, work, burst, prefetcher setting):
- Mpps, Mpps a core, busy cycles a packet (the mean of the three confirming runs), the counters a packet;
- the cost split: perf record's share of the lane CPUs' cycles per stage, times the cycles a core spends a packet at
  that rate (TSC rate / packets a second a core, so idle polls are in the RX stage when the cores are not full):
    RX        the PMD's receive functions (rxq_*, mlx5_rx_*)
    TX        the PMD's send functions (mlx5_tx_*, rte_pmd_mlx5_tx_*)
    NF        the network function: the app's NF code and the hash library's lookup it calls (the app's own
              nf_cycles counter is kept beside it as a check)
    app       the rest of the test application: the loop, the header swap, the SN placement of the recovery
    other     everything else (the PMD's trace check, mempool)
- inside the TX burst function the instruction classes of finding 66: the done bitmap (lock or / lock and), the tail
  claim (lock xadd), the doorbell lock (xchg), the loads of the shared words (the addresses perf c2c named there);
  the completion function is one class.

Block B (fixed rates, plain loop): the fit cycles/pkt = a + c x send passes a packet over the bursts; the passes a
packet are the sw-sq claims a packet of the stride case at the same burst and rate (from its raw stats CSV).

  analyze.py [--print]
"""
import csv
import glob
import json
import os
import re
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RAW = os.path.join(ROOT, 'raw')
REPO = '/homes/ofekdg/musq-testapp'
sys.path.insert(0, os.path.join(REPO, 'docs/results/swsq-sync-2026-11-30/harness'))
_argv, sys.argv = sys.argv, [sys.argv[0]]
import c2c_lines as L  # noqa: E402  (finding 66: instruction kinds, the symbol table of the PMD library)
import sync as S  # noqa: E402
sys.argv = _argv

TSC = 2.395e9
CNT = ['rfo_hitm', 'pf_hitm', 'gave_m_inv', 'lock_ld', 'rd_hitm', 'hitm_ld', 'gave_m_shared']
STAGES = ['RX', 'app', 'NF', 'TX', 'other']
TXC = ['done bitmap', 'tail claim', 'doorbell lock', 'loads of the shared words', 'completion pass', 'rest of the TX burst']
C_LABEL = {'rss1': 'RSS, 1 core', 'musq1x2': 'mu_sq 1x2', 'musq1x2db': 'mu_sq 1x2, --db-wqes 128',
           'swsq1x2': 'sw-sq 1x2 (stride)', 'musq1x2p': 'mu_sq 1x2, plain loop',
           'swsq1x2p': 'sw-sq 1x2 stride, plain loop', 'swsq1x2cp': 'sw-sq 1x2 claims, plain loop'}
W_LABEL = {'w0': 'no work', 'nat': 'NAT', 'lb': 'LB'}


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


def hot_loads():
    """The loads of sw-sq's shared words, by address in the PMD library (finding 66's perf c2c)."""
    out = set()
    for r in rows_of(os.path.join(REPO, 'docs/results/swsq-sync-2026-11-30/lines-code.csv')):
        m = re.match(r'(\w+)\+(\d+)$', r['code'])
        if m and r['target'].startswith('sw-sq ') and L.kind(r['instruction']) == 'load' and m[1] in L.symbols():
            out.add(L.symbols()[m[1]] + int(m[2]))
    return out


def stage_of(dso, sym):
    if 'mlx5' in dso:
        if sym.startswith(('rxq_', 'mlx5_rx')):
            return 'RX'
        if sym.startswith(('mlx5_tx', 'rte_pmd_mlx5_tx')):
            return 'TX'
        return 'other'
    # the network function: the app's own NF code and what it calls (the hash library's lookup, its key compare)
    if ('run_nat' in sym or 'run_lb' in sym or 'maglev' in sym.lower() or sym.startswith(('nf_', 'rte_hash'))
            or any(x in dso for x in ('librte_hash', 'librte_fib', 'librte_lpm', 'librte_rcu'))
            or ('libc' in dso and sym.startswith('__mem'))):
        return 'NF'
    if 'musq-testapp' in dso:
        return 'app'
    return 'other'


def profile(tag, hot):
    """perf record of one run: {stage: share of all sampled cycles}, the TX classes, and the top symbols."""
    path = os.path.join(RAW, f'rec_{tag}.txt')
    if not os.path.exists(path):
        return None
    sym, stage = {}, defaultdict(float)
    for ln in open(path, errors='replace'):
        m = re.match(r'\s+([\d.]+)%\s+(\S+)\s+\[\.\]\s+(.+?)\s+-\s+-\s*$', ln) or \
            re.match(r'\s+([\d.]+)%\s+(\S+)\s+\[\.\]\s+(\S.*?)\s*$', ln)
        if m:
            sym[(m[2], m[3])] = float(m[1])
            stage[stage_of(m[2], m[3])] += float(m[1])
    tot = sum(stage.values())
    cls = defaultdict(float)
    for (dso, s), share in sym.items():
        if stage_of(dso, s) != 'TX':
            continue
        if s.startswith('mlx5_tx_handle_completion'):
            cls['completion pass'] += share
            continue
        f = os.path.join(RAW, f'rec_{tag}.{s}.txt')
        if not s.startswith('mlx5_tx_burst') or not os.path.exists(f):
            cls['rest of the TX burst'] += share
            continue
        seen = 0.0
        for ln in open(f, errors='replace'):
            m = re.match(r'\s+([\d.]+)\s+:\s+([0-9a-f]+):\s+(.*)$', ln)
            if not m:
                continue
            pct, addr, text = float(m[1]) * share / 100, int(m[2], 16), re.sub(r'\s+', ' ', m[3]).strip()
            k = L.kind(text)
            c = ('done bitmap' if k in ('lock or', 'lock and') else 'tail claim' if k == 'lock xadd' else
                 'doorbell lock' if k == 'xchg' else 'loads of the shared words' if addr in hot else
                 'rest of the TX burst')
            cls[c] += pct
            seen += pct
        cls['rest of the TX burst'] += max(0.0, share - seen)
    top = sorted(((v, f'{s} [{d}]') for (d, s), v in sym.items()), reverse=True)[:12]
    return dict(stage={k: v / tot * 100 for k, v in stage.items()} if tot else {},
                tx={k: v / tot * 100 for k, v in cls.items()} if tot else {}, top=top, listed=tot)


def code_targets():
    """Instruction (symbol+offset) -> the sw-sq word it reads, from finding 66's perf c2c (the PMD is the same)."""
    out = {}
    for r in rows_of(os.path.join(REPO, 'docs/results/swsq-sync-2026-11-30/lines-code.csv')):
        if r['target'].startswith('sw-sq ') and r['target'] != 'sw-sq done bitmap':
            out[r['code']] = r['target']
    return out


def c2c(tag, known):
    """perf c2c of one run: the HITM load samples by what they hit, named by the instruction (these reports are per
    64-byte line, so the struct's lines are told apart by the code that reads them)."""
    path = os.path.join(RAW, f'c2c_{tag}.txt')
    if not os.path.exists(path):
        return None
    tot, tg = 0.0, defaultdict(float)
    for _, _, ent in L.parse(path):
        for off, hitm, stores, where, sym, obj, cyc in ent:
            if where in known:
                t = known[where]
            elif 'mlx5' in obj and L.kind(L.insn(where)) in ('lock or', 'lock and'):
                t = 'sw-sq done bitmap'
            elif sym.startswith(('rxq_', 'mlx5_rx')):
                t = 'RX completion entries and packets the NIC wrote'
            elif sym.startswith('mlx5_tx_handle_completion'):
                t = 'TX completion entries the NIC wrote'
            elif sym.startswith('mlx5_tx'):
                t = 'TX burst, other lines'
            elif 'musq-testapp' in obj:
                t = 'the app'
            else:
                t = 'other'
            tg[t] += hitm
            tot += hitm
    return dict(samples=round(tot), targets={t: round(100 * h / tot, 2) for t, h in sorted(tg.items(), key=lambda x: -x[1])}
                if tot else {})


def analyse():
    hot = hot_loads()
    known = code_targets()
    pts = []
    for p in rows_of(os.path.join(ROOT, 'points.csv')):
        name, work, burst, pf = p['case'], p['work'], int(p['burst']), p['pf']
        cores, mx = int(p['cores']), num(p['max_mpps'])
        base = f"S_{name}_{work}_b{burst}_pf{int(pf, 16):x}_r{mx:g}"
        per_core = TSC / (mx * 1e6 / cores)          # cycles a core has for a packet at the maximum
        row = dict(point=p['point'], case=name, label=C_LABEL.get(name, name), work=work, work_label=W_LABEL[work],
                   burst=burst, pf=pf, cores=cores, max_mpps=mx, mpps_per_core=mx / cores,
                   first_fail=p['first_fail_limit'], cpu_per_core=p['cpu_per_core'], cyc_pkt=num(p['cyc_pkt']),
                   cyc_core=per_core, busy=min(100.0, 100 * num(p['cyc_pkt']) / per_core),
                   nf_cyc_pkt=num(p['nf_cyc_pkt']), pkts_per_rx_burst=num(p['pkts_per_rx_burst']),
                   flow_reorders=num(p['flow_reorders']), rtt_p50=num(p['rtt_p50']), rtt_p99=num(p['rtt_p99']),
                   runs=num(p['runs']), **{f'{k}_pkt': num(p.get(f'{k}_pkt')) for k in CNT})
        pr = profile(base + '_record', hot)
        if pr and pr['stage']:
            st = {k: pr['stage'].get(k, 0) / 100 * per_core for k in STAGES}
            row.update({f'st_{k}': st[k] for k in STAGES})
            row.update({f'tx_{k}': pr['tx'].get(k, 0) / 100 * per_core for k in TXC})
            row['top'] = pr['top']
        cc = c2c(base + '_c2c', known)
        if cc:
            row['c2c'] = cc
        pts.append(row)
    by = {(r['case'], r['work'], r['burst'], r['pf']): r for r in pts}
    # per maximum, from its confirming runs: the share of responses out of order, and for sw-sq the packets a send pass
    runs = rows_of(os.path.join(ROOT, 'runs.csv'))
    for row in pts:
        base = f"S_{row['case']}_{row['work']}_b{row['burst']}_pf{int(row['pf'], 16):x}_r{row['max_mpps']:g}_"
        conf = [r for r in runs if r['phase'] == 'confirm' and r['pass'] == 'True' and r['tag'].startswith(base)]
        sh = [100 * num(r['flow_reorders']) / num(r['resp_matched']) for r in conf
              if num(r.get('resp_matched')) and num(r.get('flow_reorders')) is not None]
        if sh:
            row['reorder_pct_min'], row['reorder_pct_max'] = min(sh), max(sh)
        row['lost_whole_run'] = max([num(r['rx_lost_whole_run']) or 0 for r in conf] or [0])
        # order as a gate (the user's rule of 2026-12-01, applied to the recorded runs): every judged run of the
        # search that passed on loss, at any rate
        srch = f"S_{row['case']}_{row['work']}_b{row['burst']}_pf{int(row['pf'], 16):x}_"
        ok = [r for r in runs if r['tag'].startswith(srch) and r['phase'] != 'sampled' and r['pass'] == 'True']
        out = [r for r in ok if (num(r.get('flow_reorders')) or 0) > 0]
        row['runs_passed_on_loss'], row['runs_out_of_order'] = len(ok), len(out)
        row['order'] = 'in order' if not out else f'FAILS: out of order in {len(out)} of {len(ok)} runs'
        inord = sorted({num(r['target_mpps']) for r in ok} - {num(r['target_mpps']) for r in out})
        row['max_in_order'] = row['max_mpps'] if not out else None
        row['in_order_rates'] = ' '.join(f'{x:g}' for x in inord) if out else ''
        if row['case'].startswith('swsq'):
            v = []
            for r in conf:
                cores, _, _, _ = S.per_core(os.path.join(RAW, f"dut_{r['tag']}.csv"))
                claims = sum(c['sw_claims'] for c in cores.values())
                if claims:
                    v.append(sum(c['tx_packets'] for c in cores.values()) / claims)
            if v:
                row['pkts_per_pass'] = sum(v) / len(v)
    # every setting as one row a work: Mpps, busy cycles a packet (the app's count), the two differences
    SETTINGS = [('burst 32 (the main cases)', 32, '0x0', 'rss1', 'musq1x2', 'swsq1x2'),
                ('burst 8', 8, '0x0', 'rss1', 'musq1x2', 'swsq1x2'),
                ('both L2 prefetchers off', 32, '0x3', 'rss1', 'musq1x2', 'swsq1x2'),
                ('plain loop, sw-sq stride', 32, '0x0', 'rss1', 'musq1x2p', 'swsq1x2p'),
                ('plain loop, sw-sq claims', 32, '0x0', 'rss1', 'musq1x2p', 'swsq1x2cp')]
    settings = []
    for label, b, pf, rn, mn, sn in SETTINGS:
        for w in ('w0', 'nat', 'lb'):
            r, m, s = by.get((rn, w, b, pf)), by.get((mn, w, b, pf)), by.get((sn, w, b, pf))
            if not (r and m and s):
                continue
            row = dict(setting=label, work_label=W_LABEL[w], work=w, rss1=r['max_mpps'], musq=m['max_mpps'],
                       swsq=s['max_mpps'], swsq_over_musq=s['max_mpps'] / m['max_mpps'],
                       musq_over_rss=m['max_mpps'] / r['max_mpps'], swsq_over_rss=s['max_mpps'] / r['max_mpps'],
                       musq_core_over_rss=m['mpps_per_core'] / r['mpps_per_core'],
                       rss_cyc=r['cyc_pkt'], musq_cyc=m['cyc_pkt'], swsq_cyc=s['cyc_pkt'],
                       sync_cyc=s['cyc_pkt'] - m['cyc_pkt'], ring_cyc=m['cyc_pkt'] - r['cyc_pkt'],
                       rss_busy=r['busy'], musq_busy=m['busy'], swsq_busy=s['busy'],
                       musq_fail=m['first_fail'], swsq_fail=s['first_fail'], pkts_per_pass=s.get('pkts_per_pass'),
                       musq_reorder_max=m.get('reorder_pct_max'), swsq_reorder_max=s.get('reorder_pct_max'),
                       musq_order=m['order'], swsq_order=s['order'])
            if s.get('pkts_per_pass'):
                row['sync_per_pass'] = row['sync_cyc'] * s['pkts_per_pass']
            for k in STAGES:
                if all(f'st_{k}' in x for x in (r, m, s)):
                    row[f'sync_{k}'] = s[f'st_{k}'] - m[f'st_{k}']
                    row[f'ring_{k}'] = m[f'st_{k}'] - r[f'st_{k}']
            settings.append(row)
    # the comparisons at burst 32, all prefetchers on
    cmp_rows = []
    for w in ('w0', 'nat', 'lb'):
        r, m, d, s = (by.get((n, w, 32, '0x0')) for n in ('rss1', 'musq1x2', 'musq1x2db', 'swsq1x2'))
        if not (r and m and s):
            continue
        row = dict(work=w, work_label=W_LABEL[w], rss1=r['max_mpps'], musq=m['max_mpps'], swsq=s['max_mpps'],
                   musqdb=d['max_mpps'] if d else None, swsq_over_musq=s['max_mpps'] / m['max_mpps'],
                   musq_over_rss=m['max_mpps'] / r['max_mpps'], swsq_over_rss=s['max_mpps'] / r['max_mpps'],
                   musq_core_over_rss=m['mpps_per_core'] / r['mpps_per_core'],
                   swsq_core_over_rss=s['mpps_per_core'] / r['mpps_per_core'],
                   rss_cyc=r['cyc_core'], musq_cyc=m['cyc_core'], swsq_cyc=s['cyc_core'],
                   sync_cyc=s['cyc_core'] - m['cyc_core'], ring_cyc=m['cyc_core'] - r['cyc_core'],
                   sync_busy_cyc=s['cyc_pkt'] - m['cyc_pkt'], ring_busy_cyc=m['cyc_pkt'] - r['cyc_pkt'],
                   rss_busy=r['busy'], musq_busy=m['busy'], swsq_busy=s['busy'], rss_fail=r['first_fail'],
                   musq_fail=m['first_fail'], swsq_fail=s['first_fail'])
        for k in STAGES:
            if all(f'st_{k}' in x for x in (r, m, s)):
                row[f'sync_{k}'] = s[f'st_{k}'] - m[f'st_{k}']
                row[f'ring_{k}'] = m[f'st_{k}'] - r[f'st_{k}']
        cmp_rows.append(row)
    # block B: the cost of a send pass
    bpts = defaultdict(list)
    for r in runs:
        if r['block'] == 'B' and r['pass'] == 'True':
            bpts[r['id']].append(r)
    B, passes = [], {}
    for cid, rr in bpts.items():
        m = re.match(r'(\w+)_b(\d+)_r(\d+)$', cid)
        name, b, rate = m[1], int(m[2]), int(m[3])
        if name == 'swsq1x2p':
            v = []
            for r in rr:
                cores, _, _, _ = S.per_core(os.path.join(RAW, f"dut_{r['tag']}.csv"))
                claims = sum(c['sw_claims'] for c in cores.values())
                if claims:
                    v.append(sum(c['tx_packets'] for c in cores.values()) / claims)
            if v:
                passes[(b, rate)] = sum(v) / len(v)
        row = dict(id=cid, case=name, label=C_LABEL.get(name, name), burst=b, rate_core=rate, valid=len(rr),
                   cyc_pkt=sum(num(r['cyc_pkt']) for r in rr) / len(rr))
        for k in CNT:
            v = [num(r[f'{k}_pkt']) for r in rr if num(r.get(f'{k}_pkt')) is not None]
            row[f'{k}_pkt'] = sum(v) / len(v) if v else None
        B.append(row)
    fits = []
    for r in B:
        r['pkts_per_pass'] = passes.get((r['burst'], r['rate_core']))
    for name in sorted({r['case'] for r in B}):
        for rate in sorted({r['rate_core'] for r in B}):
            xy = [(1 / r['pkts_per_pass'], r['cyc_pkt']) for r in B
                  if r['case'] == name and r['rate_core'] == rate and r['pkts_per_pass']]
            f = S_fit(xy)
            if f:
                fits.append(dict(case=name, label=C_LABEL.get(name, name), rate_core=rate, **f))
    idle = [dict(id=r['id'], evset=r['evset'], **{f'{k}_per_s': num(r.get(f'{k}_per_s')) for k in CNT})
            for r in runs if r['block'] == 'Z']
    # block B as differences against mu_sq at the same burst and rate
    bb = {(r['case'], r['burst'], r['rate_core']): r for r in B}
    for r in B:
        m = bb.get(('musq1x2p', r['burst'], r['rate_core']))
        if m and r['case'] != 'musq1x2p':
            r['over_musq_cyc'] = r['cyc_pkt'] - m['cyc_pkt']
            if r.get('pkts_per_pass'):
                r['over_musq_per_pass'] = r['over_musq_cyc'] * r['pkts_per_pass']
    res = dict(points=pts, compare=cmp_rows, settings=settings, B=sorted(B, key=lambda r: (r['rate_core'], r['case'], r['burst'])),
               fits=fits, idle=idle, runs=len(runs))
    json.dump(res, open(os.path.join(ROOT, 'analysis.json'), 'w'), indent=1)
    return res


def S_fit(xy):
    n = len(xy)
    if n < 3:
        return None
    mx, my = sum(x for x, _ in xy) / n, sum(y for _, y in xy) / n
    sxx = sum((x - mx) ** 2 for x, _ in xy)
    c = sum((x - mx) * (y - my) for x, y in xy) / sxx
    a = my - c * mx
    ss = sum((y - my) ** 2 for _, y in xy)
    return dict(a=a, c=c, r2=1 - sum((y - a - c * x) ** 2 for x, y in xy) / ss if ss else 1.0, n=n)


def main():
    res = analyse()
    print(f"analysis.json: {len(res['points'])} maxima, {len(res['B'])} fixed-rate points, {res['runs']} runs")
    if '--print' not in sys.argv:
        return
    f = lambda v, n=1: '-' if v is None else f'{v:.{n}f}'  # noqa: E731
    print(f"\n{'case':30s} {'work':8s} b  pf   {'Mpps':>6s} {'/core':>6s} {'cyc/pkt':>8s} {'busy':>5s} fails | "
          f"{'RX':>6s} {'app':>6s} {'NF':>6s} {'TX':>6s} {'other':>6s} | lock_ld rfo_hitm hitm_ld gave_inv")
    for r in res['points']:
        print(f"{r['label']:30s} {r['work_label']:8s} {r['burst']:2d} {r['pf']:4s} {r['max_mpps']:6.2f} "
              f"{r['mpps_per_core']:6.2f} {r['cyc_core']:8.1f} {r['busy']:5.1f} {r['first_fail']:5s} | "
              + ' '.join(f"{f(r.get(f'st_{k}')):>6s}" for k in STAGES) + ' | '
              + ' '.join(f"{f(r.get(f'{k}_pkt'), 3):>7s}" for k in ('lock_ld', 'rfo_hitm', 'hitm_ld', 'gave_m_inv')))
    print('\ncompare (burst 32, all prefetchers on):')
    for r in res['compare']:
        print(f"  {r['work_label']:8s} rss1 {r['rss1']:.2f} musq {r['musq']:.2f} swsq {r['swsq']:.2f} | swsq/musq "
              f"{r['swsq_over_musq']:.3f} musq/rss {r['musq_over_rss']:.2f} (a core {r['musq_core_over_rss']:.2f}) | "
              f"cycles a packet a core: rss {r['rss_cyc']:.1f} musq {r['musq_cyc']:.1f} swsq {r['swsq_cyc']:.1f}; "
              f"sync {r['sync_cyc']:+.1f} ring {r['ring_cyc']:+.1f}")
    print('\nsettings (busy cycles a packet, the app):')
    for r in res['settings']:
        print(f"  {r['setting']:26s} {r['work_label']:8s} rss {r['rss1']:6.2f} musq {r['musq']:6.2f} ({r['musq_fail']}) swsq "
              f"{r['swsq']:6.2f} | sw/mu {r['swsq_over_musq']:.3f} mu/rss {r['musq_over_rss']:.2f} (core "
              f"{r['musq_core_over_rss']:.2f}) | cyc {r['rss_cyc']:.1f} {r['musq_cyc']:.1f} {r['swsq_cyc']:.1f} sync "
              f"{r['sync_cyc']:+.1f} ring {r['ring_cyc']:+.1f} | busy {r['rss_busy']:.0f} {r['musq_busy']:.1f} "
              f"{r['swsq_busy']:.1f} | pkts/pass {f(r.get('pkts_per_pass'))} sync/pass {f(r.get('sync_per_pass'), 0)} | "
              f"reorder max % mu {f(r.get('musq_reorder_max'), 2)} sw {f(r.get('swsq_reorder_max'), 2)}")
    print('\nblock B, over mu_sq:')
    for r in res['B']:
        if 'over_musq_cyc' in r:
            print(f"  {r['case']:10s} b{r['burst']:<2d} {r['rate_core']} Mpps a core: {r['over_musq_cyc']:+6.1f} cyc/pkt, "
                  f"{f(r.get('over_musq_per_pass'), 0)} a pass")
    print('\nfits (block B):', [(x['case'], x['rate_core'], round(x['a'], 1), round(x['c'], 1), round(x['r2'], 3))
                               for x in res['fits']])


if __name__ == '__main__':
    main()
