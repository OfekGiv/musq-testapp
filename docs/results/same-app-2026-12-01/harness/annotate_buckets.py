#!/usr/bin/env python3
"""The TX side of a case at its maximum by mechanism: the recorded perf-annotate samples of the send routine and the
completion pass (annotate_attr.py maps them to source lines) summed into buckets, in cycles a packet and, with the
packets a send pass of the case's runs, in cycles a send pass.
Usage: annotate_buckets.py <case:work:burst> ...        (MUSQ_DBG as for annotate_attr.py)
       annotate_buckets.py --json                       every maximum into ../mechanisms.json (build_xlsx_same.py reads it)"""
import collections, glob, json, re, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import annotate_attr as A

ORDER = ['WQE build and slot close (per packet)', 'completion request (per slot)', 'own doorbell (no lock)',
         'sw: claim, reap', 'sw: gather the done bits (loop over the slots)', 'sw: bitmap lock-or',
         'sw: doorbell lock test (load)', 'sw: doorbell lock take (xchg)', 'sw: walk bitmap, clear bits, ring',
         'sw: doorbell unlock (xchg)', 'sw: re-check after unlock',
         'completion pass: CQE read and the rest', 'sw comp: lock test (load)', 'sw comp: lock take (xchg)',
         'sw comp: unlock (xchg)', 'sw comp: re-check after unlock (bitmap word load)']

def bucket_burst(chain, txt):
    names = [f for f, _ in chain]; inner = names[0] if names else '?'; line = chain[0][1].split(':')[-1] if chain else ''
    def has(n): return n in names
    if has('mlx5_tx_sw_doorbell_locked'): return ORDER[8]
    if has('mlx5_tx_sw_head_pending'): return ORDER[10]
    if has('mlx5_tx_sw_doorbell_try'):
        if inner == 'mlx5_tx_sw_doorbell_try' and line == '1023': return ORDER[6]
        if inner == 'mlx5_tx_sw_doorbell_try' and line == '1024': return ORDER[7]
        if inner == 'mlx5_tx_sw_doorbell_try' and line == '1032': return ORDER[9]
        return ORDER[10]
    if has('mlx5_tx_sw_publish'):
        return ORDER[5] if txt.startswith('lock or') else ORDER[4]
    if has('mlx5_tx_sw_claim') or has('mlx5_tx_sw_reap'): return ORDER[3]
    if has('mlx5_tx_sw_request_completion') or has('mlx5_tx_mu_request_completion') or has('mlx5_tx_mu_slot_done') \
       or has('mlx5_tx_request_completion'): return ORDER[1]
    if has('mlx5_doorbell_ring') or has('mlx5_tx_mu_db_value') or has('mlx5_tx_dbrec_cond_wmb') or has('mlx5_tx_dbrec'):
        return ORDER[2]
    return ORDER[0]

def bucket_comp(chain, txt):
    names = [f for f, _ in chain]; inner = names[0] if names else '?'; line = chain[0][1].split(':')[-1] if chain else ''
    if 'mlx5_tx_sw_handle_completion' not in names: return ORDER[11]
    if 'mlx5_tx_sw_head_pending' in names or 'mlx5_tx_sw_doorbell_try' in names: return ORDER[15]
    if inner == 'mlx5_tx_sw_handle_completion' and line == '344': return ORDER[12]
    if inner == 'mlx5_tx_sw_handle_completion' and line == '345': return ORDER[13]
    if inner == 'mlx5_tx_sw_handle_completion' and line == '393': return ORDER[14]
    return ORDER[11]

def pkts_per_pass(p):
    """packets a send pass: sw-sq from the PMD's claims, others the mean TX burst of the app (None if not logged)"""
    tx = cl = 0
    for f in glob.glob(f"{A.RAW}/dut_S_{p['case']}_{p['work']}_b{p['burst']}_pf0_r{p['max_mpps']:g}_[0-9].log"):
        rows = {}
        for l in open(f):
            m = re.match(r'^\s*(TX pkts|SQ claims)\s+\|(.*)$', l)
            if m:
                rows[m.group(1)] = sum(int(x.replace(',', '')) for x in re.findall(r'[\d,]+', m.group(2)) if x.strip(','))
        if 'TX pkts' in rows and rows.get('SQ claims'):
            tx += rows['TX pkts']; cl += rows['SQ claims']
    return tx / cl if cl else None

def table(case, work, burst):
    p = A.point(case, work, burst); sh = A.shares(p); out = collections.OrderedDict((k, 0.0) for k in ORDER)
    for fn, bk in (('mlx5_tx_burst_none_empw', bucket_burst), ('mlx5_tx_burst_none', bucket_burst),
                   ('mlx5_tx_handle_completion', bucket_comp)):
        a, n = A.annotate(p, fn)
        if not a: continue
        ch = A.chains(fn, sorted(a))
        for x, (pct, txt) in a.items():
            out[bk(ch[x], txt)] += pct / 100 * sh.get(fn, 0.0) / 100 * p['cyc_core']
    out['placement by SN (mlx5_tx_burst_mu_sn)'] = sum(v for k, v in sh.items() if k in ('mlx5_tx_burst_mu_sn', 'mlx5_tx_mu_skip')) / 100 * p['cyc_core']
    return p, out, pkts_per_pass(p)

def dump():
    out = []
    for q in A.AN['points']:
        p, o, n = table(q['case'], q['work'], q['burst'])
        tx = sum(o.values())
        out.append(dict(case=p['case'], label=p['label'], work=p['work'], work_label=p['work_label'], burst=p['burst'],
                        max_mpps=p['max_mpps'], cyc_core=p['cyc_core'], pkts_per_pass=n, tx_total=tx,
                        lock_pkt=p.get('lock_ld_pkt'), hitm_ld_pkt=p.get('hitm_ld_pkt'), rfo_hitm_pkt=p.get('rfo_hitm_pkt'),
                        # a sampled run that lost its ring (mu_sq without work, before the guard) is no profile
                        usable=tx > 0.6 * (p['st_TX'] or 0) and o[ORDER[0]] > 12, st_TX=p.get('st_TX'), buckets=o))
    json.dump(dict(order=list(out[0]['buckets'].keys()), points=out),
              open(os.path.join(os.path.dirname(A.RAW), 'mechanisms.json'), 'w'), indent=1)
    for r in out:
        print(f"{r['case']:8s} {r['work']:3s} b{r['burst']:<2d} TX {r['tx_total']:6.1f} (stage {r['st_TX'] or 0:6.1f}) "
              f"pass {r['pkts_per_pass'] or 0:5.1f} usable {r['usable']}")

if __name__ == '__main__':
    if sys.argv[1:] == ['--json']:
        dump(); sys.exit(0)
    cols = [table(c, w, int(b)) for c, w, b in (x.split(':') for x in sys.argv[1:])]
    print(f"{'cycles a packet':52s}" + ''.join(f"{p['case'][:4]+'/'+p['work']+'/b'+str(p['burst']):>14s}" for p, _, _ in cols))
    for k in list(cols[0][1].keys()):
        print(f"{k:52s}" + ''.join(f"{o[k]:14.2f}" for _, o, _ in cols))
    print(f"{'TX side, total':52s}" + ''.join(f"{sum(o.values()):14.2f}" for _, o, _ in cols))
    print(f"{'max Mpps / cycles a packet a core':52s}" + ''.join(f"{str(p['max_mpps'])+' / '+format(p['cyc_core'],'.1f'):>14s}" for p, _, _ in cols))
    print(f"{'packets a send pass (PMD claims)':52s}" + ''.join(f"{(format(n,'.1f') if n else '-'):>14s}" for _, _, n in cols))
    print(f"{'locked instr / HITM loads / RFO HITM, a packet':52s}" + ''.join(
        f"{format(p.get('lock_ld_pkt') or 0,'.3f')+'/'+format(p.get('hitm_ld_pkt') or 0,'.3f')+'/'+format(p.get('rfo_hitm_pkt') or 0,'.2f'):>14s}" for p, _, _ in cols))
    if any(n for _, _, n in cols):
        print(f"\n{'cycles a send pass (x packets a pass)':52s}")
        for k in list(cols[0][1].keys()):
            if k.startswith('sw') or k.startswith('completion pass'):
                print(f"{k:52s}" + ''.join(f"{(format(o[k]*n,'.0f') if n else '-'):>14s}" for _, o, n in cols))
