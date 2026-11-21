#!/usr/bin/env python3
import re, sys
name, rlog, qlog = sys.argv[1:4]
def reports(path):
    txt = open(path, errors='replace').read()
    parts = re.split(r'\n######## ', txt)
    return [('######## ' + p) for p in parts[1:]]
def num(s):
    return int(s.replace(',', ''))
def rows(rep, labels):
    out = []
    for line in rep.splitlines():
        for l in labels:
            if line.startswith(l):
                out.append(line.rstrip()); break
    return out
rr = reports(rlog)
best, best_pps = None, -1
for r in rr:
    m = re.search(r'^RX pps\s+\|\s+([\d,]+)', r, re.M)
    if m and 'interval' in r.splitlines()[0] and num(m.group(1)) > best_pps:
        best, best_pps = r, num(m.group(1))
final = rr[-1] if rr else ''
print(f"==== {name} ====")
print("-- responder, busiest 1 s window:")
if best:
    for l in rows(best, ['RX pps', 'TX pps', 'Offered at port', 'RX missed', 'Not forwarded', 'Shared txq', 'Posted pps', 'Shared sends', 'Pkts/send', 'Flush busy', 'Lock waits', 'Head held', 'Lock spins', 'Ring full', 'In flight', 'TX drops', 'CPU busy', 'Cycles/pkt', 'Avg RX burst', 'TX doorbells/s', 'SQ ']):
        print("   " + l)
print("-- responder, final totals:")
for l in rows(final, ['RX pkts', 'TX pkts', 'RX missed', 'Not forwarded', 'TX drops', 'Posted ', 'Shared sends', 'Flush busy', 'Lock waits', 'Head held', 'Lock spins', 'Ring full', 'Non-IPv4', 'SQ ']):
    print("   " + l)
for l in final.splitlines():
    if l.startswith('rx_mbuf_alloc') or l.startswith('rx_missed') or l.startswith('tx_errors') or l.startswith('rx_q') and 'errors' in l:
        print("   " + l.rstrip())
for l in open(rlog, errors='replace'):
    if 'leaving main loop' in l or 'shared tx queue' in l or 'mempool' in l or 'sw_sq' in l or 'shared SQ' in l or 'slot:' in l or 'TX burst mode' in l or (('error' in l.lower() or 'warning' in l.lower()) and 'errors |' not in l and 'rx_q' not in l and not l.startswith('SQ error')):
        print("   " + l.rstrip()[-150:])
qr = reports(qlog)
qf = qr[-1] if qr else ''
print("-- requester, final:")
for l in rows(qf, ['TX total', 'RX total', 'Drops (TX-RX)', 'RX missed', 'Req sent', 'Resp matched', 'Resp unmatched', 'Req lost', 'Non-response', 'ESP SN reorders', 'ESP SN max back', 'ESP SN gap', 'p50 us', 'p99 us', 'Max us']):
    print("   " + l)
for l in open(qlog, errors='replace'):
    if ('error' in l.lower() and 'errors |' not in l) or 'rx_record' in l or 'recorded' in l.lower():
        print("   " + l.rstrip()[-150:])
