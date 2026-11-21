#!/usr/bin/env python3
"""Convert a pcap stream (stdin, e.g. `curl URL | gzip -dc |`) into the requester's trace format.

Keeps the IPv4 TCP/UDP packets (first fragments or unfragmented) in capture order, up to --max
packets, and stops reading there (the download then ends on a broken pipe). Writes:

  <out>.trc   a 32-byte header ("MUSQTRC1", u32 version 1, u32 record size 20, u64 packets,
              u32 flows, u32 reserved), then one 20-byte record per packet, little endian:
              u32 src, u32 dst (both as on the wire, network order bytes), u16 sport, u16 dport
              (host order), u8 proto (6/17), u8 tcp flags, u16 wire length (the captured frame's
              original length + 4 B FCS), u32 flow id (0.., numbered by first appearance)
  <out>.dst   the distinct destination addresses, one dotted quad per line (the DUT's NAT table)
  <out>.json  counts, size distribution, flow size distribution, the top flows' shares

  curl -s http://mawi.wide.ad.jp/mawi/samplepoint-F/2026/202610011400.pcap.gz | gzip -dc | \\
      python3 trace_convert.py --out /dev/shm/musq-trace/mawi-20261001 --max 50000000
"""
import argparse
import collections
import json
import struct
import sys

PCAP_HDR = struct.Struct('<IHHiIII')
REC_HDR_LE = struct.Struct('<IIII')
REC_HDR_BE = struct.Struct('>IIII')
OUT = struct.Struct('<4s4sHHBBHI')
FILE_HDR = struct.Struct('<8sIIQII')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    ap.add_argument('--max', type=int, default=50_000_000)
    a = ap.parse_args()
    inp = sys.stdin.buffer
    gh = inp.read(24)
    magic = struct.unpack('<I', gh[:4])[0]
    if magic in (0xa1b2c3d4, 0xa1b23c4d):
        rec = REC_HDR_LE
        link = struct.unpack('<I', gh[20:24])[0]
    elif magic in (0xd4c3b2a1, 0x4d3cb2a1):
        rec = REC_HDR_BE
        link = struct.unpack('>I', gh[20:24])[0]
    else:
        sys.exit(f'not a pcap stream (magic {magic:#x})')
    if link != 1:
        sys.exit(f'link type {link}: only Ethernet (1) is handled')

    flows = {}
    fpkts = []
    sizes = collections.Counter()
    seen = kept = skipped_frag = 0
    by = collections.Counter()
    dsts = set()
    out = open(a.out + '.trc', 'wb')
    out.write(FILE_HDR.pack(b'MUSQTRC1', 1, OUT.size, 0, 0, 0))
    buf = []
    read = inp.read
    while kept < a.max:
        h = read(16)
        if len(h) < 16:
            break
        _, _, incl, orig = rec.unpack(h)
        d = read(incl)
        if len(d) < incl:
            break
        seen += 1
        off = 12
        et = (d[off] << 8) | d[off + 1] if len(d) > off + 1 else 0
        while et in (0x8100, 0x88a8) and len(d) >= off + 6:
            off += 4
            et = (d[off] << 8) | d[off + 1]
        if et != 0x0800:
            by['non-ipv4'] += 1
            continue
        ip = off + 2
        if len(d) < ip + 20 or (d[ip] >> 4) != 4:
            by['short-ip'] += 1
            continue
        ihl = (d[ip] & 15) * 4
        proto = d[ip + 9]
        if proto not in (6, 17):
            by['other-proto'] += 1
            continue
        frag = ((d[ip + 6] & 0x1f) << 8) | d[ip + 7]
        if frag:
            skipped_frag += 1
            continue
        l4 = ip + ihl
        if len(d) < l4 + 4:
            by['short-l4'] += 1
            continue
        src, dst = d[ip + 12:ip + 16], d[ip + 16:ip + 20]
        sport = (d[l4] << 8) | d[l4 + 1]
        dport = (d[l4 + 2] << 8) | d[l4 + 3]
        flags = d[l4 + 13] if proto == 6 and len(d) > l4 + 13 else 0
        key = (src, dst, sport, dport, proto)
        fid = flows.get(key)
        if fid is None:
            fid = len(flows)
            flows[key] = fid
            fpkts.append(0)
        fpkts[fid] += 1
        wire = min(orig + 4, 0xffff)
        sizes[wire] += 1
        dsts.add(dst)
        by['tcp' if proto == 6 else 'udp'] += 1
        buf.append(OUT.pack(src, dst, sport, dport, proto, flags, wire, fid))
        kept += 1
        if len(buf) >= 65536:
            out.write(b''.join(buf))
            buf.clear()
        if kept % 5_000_000 == 0:
            print(f'{kept} kept of {seen} read, {len(flows)} flows', file=sys.stderr, flush=True)
    out.write(b''.join(buf))
    out.seek(0)
    out.write(FILE_HDR.pack(b'MUSQTRC1', 1, OUT.size, kept, len(flows), 0))
    out.close()
    with open(a.out + '.dst', 'w') as f:
        for x in sorted(dsts):
            f.write('.'.join(str(b) for b in x) + '\n')
    fp = sorted(fpkts, reverse=True)
    tot = sum(sizes.values())
    mean = sum(k * v for k, v in sizes.items()) / tot if tot else 0
    edges = [64, 128, 256, 512, 1024, 1519, 65536]
    hist = collections.OrderedDict()
    lo = 0
    for e in edges:
        hist[f'{lo}-{e - 1}'] = sum(v for k, v in sizes.items() if lo <= k < e)
        lo = e
    info = dict(read=seen, kept=kept, flows=len(flows), destinations=len(dsts), fragments_skipped=skipped_frag,
                by=dict(by), mean_wire_bytes=mean, size_hist=hist,
                top_flow_share=[x / kept for x in fp[:10]] if kept else [],
                flows_with_1_pkt=sum(1 for x in fpkts if x == 1),
                share_top_1pct_flows=sum(fp[:max(1, len(fp) // 100)]) / kept if kept else 0)
    json.dump(info, open(a.out + '.json', 'w'), indent=1)
    print(json.dumps(info, indent=1), file=sys.stderr)


if __name__ == '__main__':
    main()
