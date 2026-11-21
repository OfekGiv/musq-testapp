#!/usr/bin/env python3
"""Mix K elephant flows into the MAWI trace: a share E of all packets in K heavy 5-tuples, the rest the trace.

Input: a trace of trace_convert.py (header "MUSQTRC1", 20 B records). Output: the same format, T packets
(default: as many as the input), of which round(T * E) are the elephants' and the rest the input's first
packets in their order. The elephants' packets are spread evenly over the file and dealt round robin
among them, so each carries E / K.

Elephant j (0..K-1): UDP 198.18.1.(j+1):(40001+j) -> 198.19.1.(j+1):5001 (no NAT-T / RoCEv2 port), wire size
--wire (only used with --trace-sizes real), flow id F0 + j with F0 the input's flow count rounded up to a
multiple of --lcores, so flow % lcores = j: each elephant on its own requester lcore (the requester deals
flows by id mod lcores). The header's last field (heavy_from) = F0, so the requester counts these flows in
its "Heavy ..." rows too.

Also writes <out>.json: the shares as written, read back from the output file (packets per flow for the
elephants, the requester lcores' shares, the heaviest background flow).

  make_mix.py --base /dev/shm/musq-trace/mawi-20261001.trc --out /dev/shm/musq-trace/mix-e0.5-k1.trc --share 0.5 --heavy 1
"""
import argparse
import json
import struct

import numpy as np

FILE_HDR = struct.Struct('<8sIIQII')
REC = np.dtype([('src', 'u1', 4), ('dst', 'u1', 4), ('sport', '<u2'), ('dport', '<u2'), ('proto', 'u1'),
                ('flags', 'u1'), ('wire', '<u2'), ('flow', '<u4')])
assert REC.itemsize == 20


def read(path):
    with open(path, 'rb') as f:
        magic, ver, size, packets, flows, heavy = FILE_HDR.unpack(f.read(FILE_HDR.size))
        assert magic == b'MUSQTRC1' and size == 20, path
        recs = np.fromfile(f, dtype=REC, count=packets)
    assert len(recs) == packets, f'{path}: short file'
    return recs, flows, heavy


def elephant_dst(j):
    return f'198.19.1.{j + 1}'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--share', type=float, required=True, help='E: the elephants\' share of all packets, 0..1')
    ap.add_argument('--heavy', type=int, default=1, help='K elephants')
    ap.add_argument('--total', type=int, default=0, help='packets in the output (default: the input\'s)')
    ap.add_argument('--wire', type=int, default=1518)
    ap.add_argument('--lcores', type=int, default=8)
    a = ap.parse_args()
    assert 0 <= a.share <= 1 and 0 <= a.heavy <= a.lcores
    base, flows, _ = read(a.base)
    T = a.total or len(base)
    H = int(round(T * a.share)) if a.heavy else 0
    B = T - H
    assert B <= len(base), 'not enough background packets'
    F0 = -(-flows // a.lcores) * a.lcores
    out = np.empty(T, dtype=REC)
    heavy = np.zeros(T, dtype=bool)
    if H:
        heavy[(np.arange(H, dtype=np.int64) * T) // H] = True
    out[~heavy] = base[:B]
    if H:
        el = np.zeros(a.heavy, dtype=REC)
        for j in range(a.heavy):
            el[j]['src'] = [198, 18, 1, j + 1]
            el[j]['dst'] = [198, 19, 1, j + 1]
            el[j]['sport'] = 40001 + j
            el[j]['dport'] = 5001
            el[j]['proto'] = 17
            el[j]['wire'] = a.wire
            el[j]['flow'] = F0 + j
        out[heavy] = el[np.arange(H) % a.heavy]
    nflows = F0 + a.heavy if H else flows
    with open(a.out, 'wb') as f:
        f.write(FILE_HDR.pack(b'MUSQTRC1', 1, 20, T, nflows, F0 if H else 0))
        out.tofile(f)
    # read it back and describe what is in it
    back, bf, bh = read(a.out)
    fl = back['flow']
    per_lc = np.bincount(fl % a.lcores, minlength=a.lcores)
    el_counts = [int(np.count_nonzero(fl == F0 + j)) for j in range(a.heavy)] if H else []
    bg = fl[fl < F0] if H else fl
    top_bg = int(np.bincount(bg).max()) if len(bg) else 0
    info = dict(base=a.base, out=a.out, share=a.share, heavy=a.heavy, packets=int(T), background=int(B),
                elephant_packets=el_counts, elephant_shares=[c / T for c in el_counts], heavy_from=int(bh),
                flows=int(bf), top_background_flow_share=top_bg / T if T else 0,
                heaviest_flow_share=max([c / T for c in el_counts] + [top_bg / T if T else 0]),
                lcore_shares=[round(int(x) / T, 6) for x in per_lc],
                elephant_dsts=[elephant_dst(j) for j in range(a.heavy)] if H else [])
    with open(a.out.rsplit('.', 1)[0] + '.json', 'w') as f:
        json.dump(info, f, indent=1)
    print(json.dumps({k: v for k, v in info.items() if k not in ('base', 'out')}))


if __name__ == '__main__':
    main()
