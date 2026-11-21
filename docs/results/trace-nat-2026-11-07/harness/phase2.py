#!/usr/bin/env python3
"""Phase 2 smoke: the MAWI trace through stride, mu_sq and RSS behind the NIC decap, with NAT.

Requester (danger50): --tx-trace /dev/shm/musq-trace/mawi-20261001.trc (50 M IPv4 TCP/UDP packets
of 9.78 M flows, MAWI samplepoint-F 2026-10-01 14:00), each flow on one lcore in trace order with
its own sequence; the NIC encrypts everything with one SA (--esp-sa port); responses RSS-hashed
on the 5-tuple, the order checked per flow (rows "Flow reorders").
DUT (danger51): --esp-decap nic (esp_rr, or esp_rss for RSS), --nf nat built from the trace's
destinations (--nf-pop-file), --swap l2l3 (the default).

  phase2.py [--rate 2] [--cases musq,swsq,rss] [--sizes fixed|real] [--miss-rate 0 --miss drop]
"""
import argparse
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import phase0 as P  # noqa: E402

C = P.C
POP = os.path.join(P.ROOT, 'trace', 'mawi-20261001.dst')
TRC = '/dev/shm/musq-trace/mawi-20261001.trc'
DUT = {
    'musq': '--lcores 20,22 --doca-mode esp_rr --pkts-per-wqe 1 --rxd 1024 --txd 8192 --devargs mu_sq_comp_n=128',
    'swsq': '--lcores 20,22 --doca-mode esp_rr --sw-sq 2 --sw-sq-stride --pkts-per-wqe 1 --rxd 1024 --txd 8192 '
            '--devargs mu_sq_comp_n=128',
    'rss': '--lcores 20,22 --doca-mode esp_rss --musq-group 0 --pkts-per-wqe 1 --rxd 1024 --txd 8192',
    # diagnostic: the esp_rr STEER path on one queue (nothing to reorder: a gap is a loss)
    'rr1': '--lcores 20 --doca-mode esp_rr --musq-group 0 --pkts-per-wqe 1 --rxd 1024 --txd 8192',
}
REQ_EXTRA = ['']
NF = f' --esp-decap nic --nf nat --nf-pop-file {POP} --work fixed:0'
REQ = (f'cd {P.REPO} && scripts/run.sh --role requester --lcores 2,4,6,8,10,12,14,16 --doca-mode none --musq-group 0 '
       f'--traffic esp --esp-encap hw --esp-sa port --frame-size 128 --tx-trace {TRC} --trace-sizes {{sizes}} '
       '--warmup 1 --duration 6 --rxd 8192 --rx-burst 512 --tx-burst 512 --rps {rps}{extra}')
EXTRA = [None]
ROWS = ('Req sent', 'Resp matched', 'Resp unmatched', 'Req lost', 'Flow reorders', 'Flow reorders >= 3',
        'Flow max back', 'Flow gap pkts', 'Non-response RX')


def rows(text, names, maxes=()):
    out = {}
    for name in names:
        rr = [ln for ln in text.splitlines() if '|' in ln and ln.split('|')[0].strip() == name]
        if not rr:
            continue
        vals = [int(re.match(r'\s*([\d,]+)', c)[1].replace(',', '')) for c in rr[-1].split('|')[1:]
                if re.match(r'\s*[\d,]+', c)]
        out[name] = max(vals) if name in maxes else sum(vals)
    return out


def run(case, rate, sizes, miss, miss_rate, decap='nic'):
    tag = f"p2_{case}_{sizes}_m{miss}{miss_rate:g}_d{decap}_r{rate:g}"
    dlog, qlog, csv = (os.path.join(P.RAW, f'{p}_{tag}.{e}') for p, e in (('dut', 'log'), ('req', 'log'), ('dut', 'csv')))
    who = C.busy_hosts()
    if who:
        raise SystemExit('another instance is running, not starting: ' + who)
    C.sqn_guard({'G': 1})
    if not C.fw_healthy():
        raise SystemExit('the NIC firmware is in error')
    cmd = P.APP.format(csv=csv) + DUT[case] + NF + (f' --nf-miss {miss} --nf-miss-rate {miss_rate:g}' if miss_rate else '')
    if decap == 'none':
        cmd = cmd.replace(' --esp-decap nic', ' --esp-decap none')
    if EXTRA[0]:
        cmd = cmd.replace('--devargs mu_sq_comp_n=128', '--devargs mu_sq_comp_n=128' + EXTRA[0]['devargs']) + EXTRA[0]['args']
        tag += EXTRA[0]['tag']
        dlog, qlog, csv = (os.path.join(P.RAW, f'{p}_{tag}.{e}') for p, e in (('dut', 'log'), ('req', 'log'), ('dut', 'csv')))
        cmd = cmd.replace(cmd.split('--stats-csv ')[1].split(' ')[0], csv)
    with open(dlog, 'w') as f:
        dut = subprocess.Popen(cmd, shell=True, cwd=P.REPO, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
    try:
        t = time.time()
        while open(dlog, errors='replace').read().count('entering main loop') < (1 if case == 'rr1' else 2):
            if dut.poll() is not None or time.time() - t > 180:
                P.log(f'{tag}: DUT not ready, tail of {dlog}:')
                print(''.join(open(dlog, errors='replace').readlines()[-25:]))
                return None
            time.sleep(0.2)
        C.note_sqns(dlog)
        time.sleep(1)
        s0 = C.eth()
        with open(qlog, 'w') as f:
            rc = subprocess.run(['ssh', '-o', 'BatchMode=yes', C.REQ, REQ.format(rps=round(rate * 1e6 / 8), sizes=sizes, extra=REQ_EXTRA[0])],
                                stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT).returncode
        time.sleep(1.5)
        s1 = C.eth()
    finally:
        C.stop(dut)
    qtext = open(qlog, errors='replace').read()
    q = rows(qtext, ROWS, maxes=('Flow max back',))
    dtext = open(dlog, errors='replace').read()
    fin = C.final_totals(csv)
    tot = lambda k: sum(fin['core'][i].get(k, 0) for i in fin['ids'])  # noqa: E731
    cnt = P.counters(dtext)
    P.log(f"{tag}: rc {rc} | requester sent {q.get('Req sent')} matched {q.get('Resp matched')} lost "
          f"{q.get('Req lost')} non-resp {q.get('Non-response RX')} | flow reorders {q.get('Flow reorders')} "
          f"(>=3: {q.get('Flow reorders >= 3')}, max back {q.get('Flow max back')}) gaps {q.get('Flow gap pkts')} | "
          f"DUT rx {tot('rx_packets')} tx {tot('tx_packets')} nf misses {tot('nf_miss')} app drops {tot('app_drops')} "
          f"skipped {tot('tx_skips')} refused {tot('tx_drops')} stranded {fin['stranded']} rx/core "
          f"{'/'.join(str(fin['core'][i].get('rx_packets', 0)) for i in fin['ids'])} | NIC rx "
          f"{s1['rx_packets_phy'] - s0['rx_packets_phy']} tx {s1['tx_packets_phy'] - s0['tx_packets_phy']} | DOCA "
          f"bad syndrome {cnt.get('esp_decap_root', 0) - cnt.get('esp_decap_ok', 0)}")
    for ln in dtext.splitlines():
        if re.search(r'NF check|nf nat|nf: \d+ destinations|ERR|FAIL', ln) and 'errors' not in ln:
            P.log(f'  dut: {ln.strip()[:220]}')
    for ln in qtext.splitlines():
        if re.search(r'tx-trace|RX RSS|ERR|trace gap|trace unanswered|NAT-T', ln):
            P.log(f'  req: {ln.strip()[:220]}')
    return q


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--rate', type=float, default=2.0)
    ap.add_argument('--cases', default='musq,swsq,rss')
    ap.add_argument('--sizes', default='fixed')
    ap.add_argument('--miss', default='pass')
    ap.add_argument('--miss-rate', type=float, default=0.0)
    ap.add_argument('--fw-reset', action='store_true')
    ap.add_argument('--decap', default='nic')
    ap.add_argument('--devargs-extra', default='', help='appended to the DUT devargs, e.g. ,rxq_cqe_comp_en=0')
    ap.add_argument('--dut-extra', default='', help='appended to the DUT command line')
    ap.add_argument('--req-extra', default='', help='appended to the requester command line')
    a = ap.parse_args()
    os.makedirs(P.RAW, exist_ok=True)
    if a.devargs_extra or a.dut_extra:
        EXTRA[0] = dict(devargs=a.devargs_extra, args=(' ' + a.dut_extra) if a.dut_extra else '',
                        tag='_x' + re.sub(r'[^A-Za-z0-9]+', '', a.devargs_extra + a.dut_extra)[:40])
    REQ_EXTRA[0] = (' ' + a.req_extra) if a.req_extra else ''
    C.sqn['reset'] = a.fw_reset
    C.init_sqns()
    P.log(f"phase2 start: SQN max {C.sqn['max'] and hex(C.sqn['max'])}, cases {a.cases}, {a.rate:g} Mpps, sizes "
          f"{a.sizes}, miss {a.miss} {a.miss_rate:g}")
    for case in a.cases.split(','):
        run(case, a.rate, a.sizes, a.miss, a.miss_rate, a.decap)


if __name__ == '__main__':
    main()
