#!/usr/bin/env python3
"""Names what the perf c2c reports of block P show: which memory the HITM loads hit and which instruction did it.

For each raw/c2c_P_c2c_<case>_1.txt (perf c2c report --stdio -d lcl --double-cl): every entry of the "Shared Cache
Line Distribution Pareto" is one (cache line, offset, instruction) with its share of that line's HITM loads. The
entries are summed per instruction (symbol+offset, disassembled from the PMD library the DUT loaded) and per target:

  the four hot lines of struct mlx5_sw_sq (tail, head, lock, comp_head: consecutive lines, found as the two adjacent
  double lines with the most HITM loads from the TX functions), the done bitmap and the WQE ring (the other lines
  the TX burst touches, told apart by the instruction), the RX completion entries the NIC wrote (rxq_cq_process_v),
  the TX completion entries, and the rest.

A sample is a load whose data came from a line modified elsewhere (a locked instruction's load counts). perf samples
loads above 30 cycles, so the counts are shares, not totals; stores that hit such lines are not sampled as HITM.

  c2c_lines.py [--print]   -> lines.csv (per case and target), lines-code.csv (per case and instruction),
                              profile.csv (the TX functions' cycles a send pass by instruction class, from the
                              perf record / annotate reports; the lane cores run at the TSC's 2.395 GHz, so perf's
                              cycles are the app's cycles)
"""
import csv
import glob
import os
import re
import subprocess
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RAW = os.path.join(ROOT, 'raw')
SO = '/homes/ofekdg/dpdk-eval/prom-o3el-ppw1/lib/x86_64-linux-gnu/dpdk/pmds-26.0/librte_net_mlx5.so.26.0'
HEAD = re.compile(r'^\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(0x[0-9a-f]+)\s*$')
ENTRY = re.compile(r'^\s+([\d.]+)%\s+([\d.]+)%\s+([\d.]+)%\s+([\d.]+)%\s+([\d.]+)%\s+(0x[0-9a-f]+)\s+\d+\s+\d+\s+'
                   r'(0x[0-9a-f]+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+\[(.)\]\s+(\S+)\s+(\S+)\s+(\S+)\s+\d+\s*$')
STRUCT = {0x00: 'tail', 0x40: 'head', 0x80: 'lock', 0xc0: 'comp_head'}
_syms, _dis = {}, {}


def symbols():
    if not _syms:
        out = subprocess.run(['nm', SO], capture_output=True, text=True).stdout
        for ln in out.splitlines():
            p = ln.split()
            if len(p) == 3:
                _syms[p[2]] = int(p[0], 16)
    return _syms


def insn(where):
    """symbol+offset -> the instruction there, from the library on disk."""
    if where in _dis:
        return _dis[where]
    m = re.match(r'(\w+)\+(\d+)$', where)
    text = ''
    if m and m[1] in symbols():
        a = symbols()[m[1]] + int(m[2])
        out = subprocess.run(['objdump', '-d', '--no-show-raw-insn', f'--start-address={a:#x}',
                              f'--stop-address={a + 16:#x}', SO], capture_output=True, text=True).stdout
        for ln in out.splitlines():
            mm = re.match(rf'\s*{a:x}:\s+(.*)$', ln)
            if mm:
                text = re.sub(r'\s+', ' ', mm[1]).strip()
                break
    _dis[where] = text
    return text


def parse(path):
    """[(line address, line HITM loads, [(offset, hitm, stores, code, symbol, object, cycles)])]"""
    out, cur = [], None
    inside = False
    for ln in open(path, errors='replace'):
        if 'Shared Cache Line Distribution Pareto' in ln:
            inside = True
            continue
        if inside and 'Global Shared Cache Line Event' in ln:
            break
        if not inside:
            continue
        h = HEAD.match(ln)
        if h:
            cur = (int(h[7], 16), int(h[3]), [])
            out.append(cur)
            stores = int(h[4]) + int(h[5])
            cur[2].append(('stores', stores))
            continue
        e = ENTRY.match(ln)
        if e and cur:
            st = dict(cur[2][:1]).get('stores', 0)
            cur[2].append((int(e[6], 16), float(e[2]) * cur[1] / 100, (float(e[3]) + float(e[4])) * st / 100, e[16],
                           e[14], e[15], int(e[9])))
    return [(a, n, [x for x in ent if x[0] != 'stores']) for a, n, ent in out]


def kind(text):
    if text.startswith('lock xadd'):
        return 'lock xadd'
    if text.startswith('lock or'):
        return 'lock or'
    if text.startswith('lock and'):
        return 'lock and'
    if text.startswith('xchg'):
        return 'xchg'
    if text.startswith('lock '):
        return 'lock ' + text.split()[1]
    return 'load' if text else '?'


def analyse(path):
    lines = parse(path)
    total = sum(n for _, n, _ in lines) or 1
    tx = lambda e: e[4].startswith(('mlx5_tx_burst', 'mlx5_tx_handle_completion', 'mlx5_tx_sw'))  # noqa: E731
    # struct mlx5_sw_sq's hot lines: the two adjacent double lines with the most HITM loads from the TX functions
    txh = {a: sum(e[1] for e in ent if tx(e)) for a, _, ent in lines}
    best = max(((txh.get(a, 0) + txh.get(a + 0x80, 0), a) for a in txh if a + 0x80 in txh), default=(0, None))
    base = best[1] if best[0] >= 0.02 * total else None
    target, code = defaultdict(lambda: [0.0, 0.0, set()]), defaultdict(lambda: [0.0, 0.0, set(), 0.0])
    for a, _, ent in lines:
        for off, hitm, stores, where, sym, obj, cyc in ent:
            text = insn(where) if 'mlx5' in obj else ''
            k = kind(text)
            if base is not None and a in (base, base + 0x80):
                t = 'sw-sq ' + STRUCT[(a - base) + (off & 0x40)]
            elif sym == 'rxq_cq_process_v' or sym.startswith(('mlx5_rx_burst', 'rxq_')):
                t = 'RX completion entries and packets the NIC wrote'
            elif tx(sym and (0, 0, 0, 0, sym)):
                if k in ('lock or', 'lock and'):
                    t = 'sw-sq done bitmap'
                elif sym.startswith('mlx5_tx_handle_completion'):
                    t = 'TX completion entries the NIC wrote'
                else:
                    t = 'TX burst: other lines (WQE ring, doorbell records, queue state)'
            elif 'mlx5' in obj:
                t = 'PMD, other'
            else:
                t = f'outside the PMD ({obj})'
            target[t][0] += hitm
            target[t][1] += stores
            target[t][2].add(a + (off & 0x40))
            c = code[(t, where, text)]
            c[0] += hitm
            c[1] += stores
            c[2].add(a + (off & 0x40))
            c[3] += hitm * cyc
    return total, target, code


def main():
    trows, crows = [], []
    for path in sorted(glob.glob(os.path.join(RAW, 'c2c_P_c2c_*_1.txt'))):
        case = re.search(r'c2c_P_c2c_(.*)_1\.txt$', path)[1]
        total, target, code = analyse(path)
        for t, (h, s, ls) in sorted(target.items(), key=lambda x: -x[1][0]):
            trows.append(dict(case=case, target=t, hitm_samples=round(h, 1), share_pct=round(100 * h / total, 2),
                              store_samples=round(s, 1), lines=len(ls)))
        for (t, where, text), (h, s, ls, cy) in sorted(code.items(), key=lambda x: -x[1][0]):
            if h >= 0.005 * total or s >= 20:
                crows.append(dict(case=case, target=t, code=where, instruction=text, hitm_samples=round(h, 1),
                                  share_pct=round(100 * h / total, 2), store_samples=round(s, 1), lines=len(ls),
                                  hitm_load_cycles=round(cy / h) if h else ''))
        if '--print' in sys.argv:
            print(f'\n== {case}: {total} HITM load samples')
            for r in trows:
                if r['case'] == case:
                    print(f"  {r['share_pct']:6.2f} %  {r['hitm_samples']:8.1f}  on {r['lines']:5d} lines  {r['target']}")
            for r in [x for x in crows if x['case'] == case][:16]:
                print(f"     {r['share_pct']:6.2f} %  {r['code']:38s} {r['instruction'][:44]:44s} {r['target'][:34]:34s}"
                      f" {r['hitm_load_cycles']} cyc")
    for name, rows in (('lines.csv', trows), ('lines-code.csv', crows)):
        with open(os.path.join(ROOT, name), 'w', newline='') as f:
            w = csv.DictWriter(f, list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
    print(f'{len(trows)} target rows, {len(crows)} instruction rows')


# ── the cycle profiles of block P (perf record -e cycles:ppu, perf annotate) ───────────────────────────────────────

PROFILE_CASES = ['K_plain_k8_b32_r3', 'N_musq_n8_b32_r3', 'K_sw_k8_b32_r3', 'N_claims_n8_b32_r3',
                 'N_stride_n8_b32_r3', 'N_stride_n4_b32_r8']
# The instruction listing of perf annotate was cut at 6000 lines: mlx5_tx_burst_none[_empw] is whole in every case,
# mlx5_tx_handle_completion (the completion pass, with the first try-lock of a send pass) is not, so it stays one class.
CLASSES = ['done bitmap (lock or / lock and)', 'tail claim (lock xadd)', 'doorbell lock: take and release (xchg)',
           'loads of lock, head, comp_head, tail', 'completion pass (whole function)', 'rest of the TX burst']


def profile(case):
    """The TX functions' share of the lane CPUs' cycles and its split by instruction class, in per cent of all
    cycles sampled on those CPUs (user space; the CPUs poll, so idle polls are in the total)."""
    sym = {}
    for ln in open(os.path.join(RAW, f'rec_P_record_{case}_1.txt'), errors='replace'):
        m = re.match(r'\s+([\d.]+)%\s+(\S+)\s+\[\.\]\s+(\S+)', ln)
        if m:
            sym[m[3]] = float(m[1])
    # the plain loads that perf c2c saw hit the shared struct lines, by address in the library
    hot = set()
    for r in csv.DictReader(open(os.path.join(ROOT, 'lines-code.csv'))):
        m = re.match(r'(\w+)\+(\d+)$', r['code'])
        if m and r['target'].startswith('sw-sq ') and kind(r['instruction']) == 'load' and m[1] in symbols():
            hot.add(symbols()[m[1]] + int(m[2]))
    cls = defaultdict(float)
    cur = None
    for ln in open(os.path.join(RAW, f'rec_P_record_{case}_1.annotate.txt'), errors='replace'):
        if 'Source code & Disassembly of' in ln:
            cur = None
            continue
        m = re.match(r'\s+:\s+\d*\s*[0-9a-f]+ <(.+)>:\s*$', ln)
        if m:
            cur = m[1]
            continue
        m = re.match(r'\s+([\d.]+)\s+:\s+([0-9a-f]+):\s+(.*)$', ln)
        if not m or not cur or not cur.startswith('mlx5_tx_burst') or cur not in sym:
            continue
        pct, addr, text = float(m[1]) * sym[cur] / 100, int(m[2], 16), re.sub(r'\s+', ' ', m[3]).strip()
        k = kind(text)
        if k in ('lock or', 'lock and'):
            c = CLASSES[0]
        elif k == 'lock xadd':
            c = CLASSES[1]
        elif k == 'xchg':
            c = CLASSES[2]
        elif addr in hot:
            c = CLASSES[3]
        else:
            c = CLASSES[5]
        cls[c] += pct
    cls[CLASSES[4]] = sum(v for k, v in sym.items() if k.startswith('mlx5_tx_handle_completion'))
    tx = sum(v for k, v in sym.items() if k.startswith('mlx5_tx'))
    return tx, cls, sym


def profiles():
    import json
    A = json.load(open(os.path.join(ROOT, 'analysis.json')))
    runs = list(csv.DictReader(open(os.path.join(ROOT, 'runs.csv'))))
    rows = []
    for case in PROFILE_CASES:
        tx, cls, sym = profile(case)
        # the counted runs of the same point: the lane CPUs' cycles a second and their packets a second
        rr = [r for r in runs if r['id'] == case and r['pass'] == 'True' and r['perf'] == 'stat']
        cyc_s = sum(float(r['cyc_per_s']) for r in rr) / len(rr)
        pps = sum(float(r['forwarded_mpps']) for r in rr) / len(rr) * 1e6
        ppc = sum(float(r['pkts_per_claim'] or 0) for r in rr) / len(rr)
        if not ppc:
            twin = A['points'].get(case.replace('K_plain', 'K_sw').replace('N_musq', 'N_stride'), {})
            ppc = twin.get('pkts_per_claim') or 0
        per_pkt = lambda pct: pct / 100 * cyc_s / pps  # noqa: E731
        row = dict(case=case, tx_share_pct=round(tx, 2), tx_core_cycles_pkt=round(per_pkt(tx), 1),
                   tx_core_cycles_pass=round(per_pkt(tx) * ppc), pkts_per_pass=round(ppc, 1),
                   rx_share_pct=round(sum(v for k, v in sym.items() if k.startswith(('rxq_', 'mlx5_rx'))), 2),
                   app_share_pct=round(sum(v for k, v in sym.items() if k.startswith(('responder_loop', 'tx_send'))), 2))
        for c in CLASSES:
            row[c] = round(per_pkt(cls.get(c, 0)) * ppc)
        rows.append(row)
    with open(os.path.join(ROOT, 'profile.csv'), 'w', newline='') as f:
        w = csv.DictWriter(f, list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    if '--print' in sys.argv:
        print('\nTX functions: share of the lane CPUs\' cycles, core cycles a packet and a send pass, and the pass split')
        for r in rows:
            print(f"  {r['case']:20s} {r['tx_share_pct']:5.2f} %  {r['tx_core_cycles_pkt']:6.1f} /pkt  "
                  f"{r['tx_core_cycles_pass']:5d} /pass | " + ' | '.join(f'{r[c]:4d}' for c in CLASSES))
        print('  columns: ' + ' | '.join(CLASSES))
    return rows


if __name__ == '__main__':
    main()
    profiles()
