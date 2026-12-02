#!/usr/bin/env python3
"""Map perf-annotate samples of the mlx5 send routines to source lines (through debug objects built from the same
source with the same flags) and print them side by side for several cases.

Offline, reads raw/rec_*_record.<function>.txt only. Usage: annotate_attr.py <function> <case:work:burst> ...
(e.g. mlx5_tx_burst_none_empw swsq1x2:nat:32 musq1x2:nat:32); annotate_byfn.py sums the same by inlined function.

The debug objects ($MUSQ_DBG, default ./dbg): compile mlx5_tx.c, mlx5_tx_empw.c and mlx5_tx_nompw.c with their
commands from /homes/ofekdg/dpdk-eval/build-prom-o3sn-ppw1/compile_commands.json plus -g, run from that build
directory, into $MUSQ_DBG/<file>.o. check() compares every recorded instruction with the object's (0 mismatches on
2026-12-02: the functions have the sizes of the library the profiles were recorded with)."""
import json, re, subprocess, sys, os, collections
RAW = '/homes/ofekdg/musq-testapp/docs/results/same-app-2026-12-01/raw'
AN = json.load(open(RAW + '/../analysis.json'))
DBG = os.environ.get('MUSQ_DBG', os.path.dirname(os.path.abspath(__file__)) + '/dbg')
OBJ = {'mlx5_tx_burst_none_empw': 'mlx5_tx_empw.c.o', 'mlx5_tx_burst_none': 'mlx5_tx_nompw.c.o',
       'mlx5_tx_handle_completion': 'mlx5_tx.c.o'}
LINE = re.compile(r'^\s*([0-9.]+)\s+:\s+([0-9a-f]+):\s+(.*)$')

def point(case, work, burst):
    for p in AN['points']:
        if p['case'] == case and p['work'] == work and p['burst'] == burst:
            return p
    raise KeyError((case, work, burst))

def tag(p):
    return f"S_{p['case']}_{p['work']}_b{p['burst']}_pf0_r{p['max_mpps']:g}_record"

def shares(p):
    out = {}
    for l in open(f"{RAW}/rec_{tag(p)}.txt"):
        m = re.match(r'^\s*([0-9.]+)%\s+(\S+)\s+\[\.\]\s+(.*?)\s+-\s+-\s*$', l)
        if m:
            out[m.group(3).strip()] = float(m.group(1))
    return out

def annotate(p, fn):
    """offset -> (percent of the function, instruction text), and the sample count"""
    path = f"{RAW}/rec_{tag(p)}.{fn}.txt"
    out, start, n = {}, None, 0
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return out, 0
    for l in open(path):
        if n == 0:
            m = re.search(r'\((\d+) samples', l)
            if m: n = int(m.group(1))
        m = re.search(r'([0-9a-f]{8,}) <' + fn + '>:', l)
        if m and start is None:
            start = int(m.group(1), 16)
        m = LINE.match(l)
        if m and start is not None:
            out[int(m.group(2), 16) - start] = (float(m.group(1)), m.group(3).strip())
    return out, n

_sym = {}
def obj_sym(fn):
    if fn not in _sym:
        o = f"{DBG}/{OBJ[fn]}"
        for l in subprocess.run(['objdump', '-t', o], capture_output=True, text=True).stdout.splitlines():
            f = l.split()
            if f and f[-1] == fn and ' F ' in l:
                _sym[fn] = (o, f[3], int(f[0], 16))
    return _sym[fn]

_chain = {}
def chains(fn, offs):
    """offset -> [(function, file:line), ...] innermost first"""
    o, sec, base = obj_sym(fn)
    need = [x for x in offs if (fn, x) not in _chain]
    if need:
        r = subprocess.run(['addr2line', '-e', o, '-j', sec, '-a', '-i', '-f'] + [hex(base + x) for x in need],
                           capture_output=True, text=True).stdout.splitlines()
        cur = None
        i = 0
        while i < len(r):
            if r[i].startswith('0x'):
                cur = int(r[i], 16) - base
                _chain[(fn, cur)] = []
                i += 1
                continue
            f = r[i]; loc = r[i + 1] if i + 1 < len(r) else '?'
            loc = re.sub(r' \(discriminator \d+\)', '', loc)
            loc = os.path.basename(loc.split(':')[0]) + ':' + loc.split(':')[-1]
            _chain[(fn, cur)].append((f, loc))
            i += 2
    return {x: _chain[(fn, x)] for x in offs}

def check(fn, ann):
    """the recorded disassembly against the debug object's, by offset and mnemonic"""
    o, sec, base = obj_sym(fn)
    d = subprocess.run(['objdump', '-d', '--no-show-raw-insn', f'--disassemble={fn}', o],
                       capture_output=True, text=True).stdout
    mine = {}
    for l in d.splitlines():
        m = re.match(r'^\s*([0-9a-f]+):\s+(\S+)', l)
        if m:
            mine[int(m.group(1), 16) - base] = m.group(2)
    bad = [x for x, (_, t) in ann.items() if mine.get(x) != t.split()[0]]
    return len(ann), len(bad), bad[:5]

if __name__ == '__main__':
    fn = sys.argv[1]
    cases = [c.split(':') for c in sys.argv[2:]]          # case:work:burst
    cols = []
    for c, w, b in cases:
        p = point(c, w, int(b)); sh = shares(p).get(fn, 0.0); a, n = annotate(p, fn)
        cols.append((p, sh, a, n))
        print(f"# {c} {w} b{b}: max {p['max_mpps']} Mpps, {p['cyc_core']:.1f} cyc/pkt/core, {fn} {sh:.2f} % = "
              f"{sh / 100 * p['cyc_core']:.1f} cyc/pkt, {n} samples; check {check(fn, a) if a else '-'}")
    offs = sorted(set().union(*[set(a) for _, _, a, _ in cols]))
    ch = chains(fn, offs)
    thr = float(os.environ.get('THR', '0.15'))
    for x in offs:
        cyc = [(a[x][0] / 100 * sh / 100 * p['cyc_core']) if x in a else 0.0 for p, sh, a, _ in cols]
        if max(cyc) < thr:
            continue
        txt = next(a[x][1] for _, _, a, _ in cols if x in a)
        c = ch[x]
        inner = f"{c[0][0]} {c[0][1]}" if c else '?'
        outer = ' < '.join(f"{f}:{l.split(':')[-1]}" for f, l in c[1:3])
        print(f"{x:5x} " + ' '.join(f"{v:6.2f}" for v in cyc) + f"  {txt[:38]:38s} {inner}  << {outer}")
