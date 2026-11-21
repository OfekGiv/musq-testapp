#!/usr/bin/env python3
"""1 heavy flow through the DUT as NAT, 4 lanes per group: MUSQ2x4 and SWSQ2x4 (2026-11-14).

The 2026-11-13 test (docs/results/heavy1-nat-2026-11-13, finding 38) with the cases of findings 30 and 33's 2x4
layout. Traffic: the requester (danger50, 6 lcores, all on the one flow) sends one 5-tuple inside ESP, encrypted by
its NIC with one SA for all 6 lcores (--esp-encap hw --src-ips 1.1.1.1), source 1.1.1.1, destination 2.2.2.2, UDP
1025 -> 12345, 128 B at the application = 162 B on the wire; the DUT's NIC decap (--esp-decap nic) leaves 128 B.
The DUT runs static NAT (--nf nat, nat-table.dst: 2.2.2.2 -> 10.0.0.1 plus fillers) and sends every packet back.

Cases, -O3, 1 packet per WQE, main lcore 18:
  rss2     plain UDP (128 B on the wire, --traffic udp --rx-steer none), plain RSS over 2 cores (20,22)
For the 2x4 cases, lcores 14,16,20,22 (group 0) and 24,26,28,30 (group 1), --rxd 2048 (as requested):
  musq2x4  esp_rr, 2 mu_sq groups x 4 lanes; the NIC's group hash puts the one SA in one group, whose 4 lanes share
           it by SN; the other group's 4 cores idle
  swsq2x4  the same with the PMD's software-shared SQ in stride placement
--txd 16384 = 4096 descriptors per lane, as the 2x2 cases' 8192 and findings 30/33's 2x4 cases (user, 2026-11-14).

Pass (throughput): nothing refused at TX and nothing missed at RX in the steady windows (offered >= 98 % of the
top, first and last dropped), offered >= 98 % of the target (else GEN). The whole run's losses (start of traffic
included), stranded packets (app TX - NIC TX) and the requester's own losses (LOST) are recorded apart. Order
is not measured: after the decap the responses carry no SN.

  heavy1.py preflight
  heavy1.py dry                         --dry-run of every DUT and requester command line
  heavy1.py smoke [--fw-reset]          go/no-go at 3 Mpps, checks the placement
  heavy1.py main [--fw-reset]           18/20/22 Mpps x 2 runs, then +2 Mpps per case from 24 until both runs
                                        fail (cap 50), then one rerun of each isolated failure
"""
import argparse
import csv
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RAW = os.path.join(ROOT, 'raw')
REPO = '/homes/ofekdg/musq-testapp'
TN = os.path.join(REPO, 'docs/results/trace-nat-2026-11-07/harness')
sys.path.insert(0, TN)
_argv, sys.argv = sys.argv, [sys.argv[0]]
import campaign as T  # noqa: E402  (trace-nat: C helpers, ethtool without sudo, ssh mux)
sys.argv = _argv

C = T.C
C.ROOT = ROOT  # C.log (firmware resets) writes here
C.RESETS = os.path.join(ROOT, 'fw-resets.log')
P = T.P
NAT = os.path.join(ROOT, 'nat-table.dst')
STATE = os.path.join(ROOT, 'state.json')
RUNS = os.path.join(ROOT, 'runs.csv')
STRAY = 2
# Plain mode (rss2, --doca-mode none): no DOCA pipeline drops non-test frames, so the few the NIC receives reach the
# app and miss the NAT (first smoke: 7, 3 of them on the core without the flow), and the kernel's own frames on the
# bifurcated mlx5 netdev add to NIC TX (6). Agreed 2026-11-13: up to STRAY_PLAIN_NF NF misses pass the plain smoke,
# and a negative app TX - NIC TX is kernel frames, not packets stuck in the DUT.
STRAY_PLAIN_NF = 10
SRC = '1.1.1.1'
DST = '2.2.2.2'
APP = 'MUSQ_BUILD=o3 scripts/run.sh --stats-interval 1 --stats-csv {csv} --main-lcore 18 '
# --work header: the requester matches a response only when the DUT has set RESPONSE_MAGIC in its request header,
# which only the header work mode does (with the requester's default --service-time fixed:0 it adds no busy-wait).
NF = f' --nf nat --nf-pop-file {NAT} --work header --pkts-per-wqe 1'
PROBE = f' --hash-probe 1.1.1.1+8:{DST}'
LC8 = '14,16,20,22,24,26,28,30'
CASES = {
    'rss2': dict(n=2, groups=0, esp=False,
                 dut='--lcores 20,22 --doca-mode none --musq-group 0 --txd 4096 --rx-burst 64 --tx-burst 64 '
                     '--rxd 1024' + NF),
    'musq2x4': dict(n=8, groups=2, esp=True,
                    dut=f'--lcores {LC8} --doca-mode esp_rr --musq-groups 2 --txd 16384 --rxd 2048 '
                        '--devargs mu_sq_comp_n=128 --db-wqes 128 --esp-decap nic' + NF + PROBE),
    'swsq2x4': dict(n=8, groups=2, esp=True,
                    dut=f'--lcores {LC8} --doca-mode esp_rr --musq-groups 2 --sw-sq 4 --sw-sq-stride --txd 16384 '
                        '--rxd 2048 --devargs mu_sq_comp_n=128 --esp-decap nic' + NF + PROBE),
}
REQ_LCORES = [2, 4, 6, 8, 10, 12]
REQ = (f'cd {REPO} && scripts/run.sh --role requester --lcores {",".join(map(str, REQ_LCORES))} --doca-mode none '
       f'--musq-group 0 {{traffic}} --dst-ip {DST} --sport 1025 --dport 12345 '
       '--rxd 8192 --rx-burst 512 --tx-burst 512 --warmup 1 --duration 7 --rps {rps}')
# Plain: one source address for all lcores needs --rx-steer none (--src-ips with several lcores per address is
# ESP-only). ESP: one address -> one SA and one SN counter in the NIC for all 6 lcores; 162 B on the wire leaves
# 124 B + FCS = 128 B after the DUT's decap (esp_hw_lengths), the same frame as the plain case.
TRAFFIC = {False: f'--traffic udp --rx-steer none --src-ip {SRC} --frame-size 128',
           True: f'--traffic esp --esp-encap hw --src-ips {SRC} --frame-size 162'}
REQ_ROWS = ('Req sent', 'Resp matched', 'Resp unmatched', 'Req lost', 'Non-response RX', 'RX missed')
COLS = ['time', 'block', 'case', 'target_mpps', 'rep', 'tag', 'pass', 'limit', 'whole_run_limit', 'req_limit',
        'steady_windows', 'steady_rx_missed', 'steady_refused', 'offered_mpps',
        'forwarded_mpps', 'tx_phy_mpps', 'steady_nic_tx_mpps', 'refused_whole_run', 'rx_lost_whole_run', 'stranded',
        'cpu_avg', 'cpu_max', 'cyc_per_pkt', 'cpu_per_core', 'rx_per_core_mpps', 'tx_per_core_mpps',
        'final_rx_per_core', 'busiest_core_share', 'group_shares', 'lane_shares', 'group', 'placement_ok', 'nf_miss',
        'decap_root', 'decap_ok', 'bad_syndrome', 'nic_rx', 'nic_tx', 'req_sent', 'resp_matched', 'req_lost',
        'req_rx_missed', 'non_response']


def log(msg):
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with open(os.path.join(ROOT, 'heavy1x4.log'), 'a') as f:
        f.write(line + '\n')


def req_rows(text):
    out = {}
    for name in REQ_ROWS:
        rr = [ln for ln in text.splitlines() if '|' in ln and ln.split('|')[0].strip() == name]
        if rr:
            out[name] = sum(int(re.match(r'\s*([\d,]+)', c)[1].replace(',', '')) for c in rr[-1].split('|')[1:]
                            if re.match(r'\s*[\d,]+', c))
    return out


def probe_groups(text):
    return {ip: int(g) for ip, g in re.findall(r'hash probe: (\S+) -> \S+ lands in group (\d+)', text)}


def dut_cmd(name, csvp):
    return APP.format(csv=csvp) + CASES[name]['dut']


def req_cmd(name, rate):
    return REQ.format(traffic=TRAFFIC[CASES[name]['esp']], rps=round(rate * 1e6 / len(REQ_LCORES)))


def steady(csv_path):
    """Losses in the steady windows (offered >= 98 % of the top, first and last dropped, as parse_app): NIC RX
    missed (out of buffer) and TX refused. Start-of-traffic losses fall outside them."""
    from collections import defaultdict
    win, secs = defaultdict(dict), {}
    with open(csv_path) as f:
        for x in csv.reader(f):
            if len(x) != 11 or x[4] != '0':
                continue
            w = int(x[1])
            secs[w] = float(x[3])
            win[w][(x[5], x[6], x[7])] = int(x[9])
    off = {w: win[w].get(('summary', 'port0', 'offered_pps'), 0) / secs[w] for w in win}
    top = max(off.values()) if off else 0
    plat = [w for w in sorted(win) if top and off[w] >= 0.98 * top]
    plat = plat[1:-1] if len(plat) >= 4 else plat
    missed = sum(win[w].get(('port', 'port0', 'rx_missed'), 0) for w in plat)
    refused = sum(v for w in plat for (sc, _, m), v in win[w].items() if sc == 'core' and m == 'tx_drops')
    return dict(steady_windows=len(plat), steady_rx_missed=missed, steady_refused=refused)


def placement(c, rxc):
    """The one flow on one core (rss2), or in one group whose two lanes share it evenly (2x2)."""
    allrx = sum(rxc) or 1
    if not c['groups']:
        return '', '', max(rxc) / allrx >= 0.99
    per = len(rxc) // c['groups']
    g = [rxc[i * per:(i + 1) * per] for i in range(c['groups'])]
    gs = [sum(x) / allrx for x in g]
    hot = max(range(len(g)), key=lambda i: gs[i])
    lanes = [x / (sum(g[hot]) or 1) for x in g[hot]]
    ok = gs[hot] >= 0.99 and all(abs(x - 1 / per) <= 0.02 for x in lanes)
    return '/'.join(f'{x:.3f}' for x in gs), '/'.join(f'{x:.3f}' for x in lanes), ok


def run_one(block, name, rate, tag, rep=1):
    c = CASES[name]
    dlog, qlog, csvp = (os.path.join(RAW, f'{p}_{tag}.{e}') for p, e in (('dut', 'log'), ('req', 'log'), ('dut', 'csv')))
    C.sh(f'sudo -n rm -f {csvp}')
    who = C.busy_hosts()
    if who:
        raise C.Fatal('another instance is running, not starting: ' + who)
    if c['groups']:
        C.sqn_guard({'G': c['groups']})
    if not C.fw_healthy():
        raise C.FwError(f'the NIC firmware is in error before {tag}')
    with open(dlog, 'w') as f:
        dut = subprocess.Popen(dut_cmd(name, csvp), shell=True, cwd=REPO, stdin=subprocess.DEVNULL, stdout=f,
                               stderr=subprocess.STDOUT)
    try:
        t = time.time()
        while open(dlog, errors='replace').read().count('entering main loop') < c['n']:
            if dut.poll() is not None or time.time() - t > 180:
                if not C.fw_healthy():
                    raise C.FwError(f'{tag}: DUT not ready and the NIC firmware in error, see {dlog}')
                raise C.BlockStop(f'{tag}: DUT not ready, see {dlog}')
            time.sleep(0.2)
        if c['groups']:
            C.note_sqns(dlog)
        time.sleep(1)
        s0d, s0q = C.eth_both()
        with open(qlog, 'w') as f:
            reqp = subprocess.Popen(['ssh', '-o', 'BatchMode=yes'] + T.SSH_MUX + [C.REQ, req_cmd(name, rate)],
                                    stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
        t = time.time()
        while C.eth()['rx_packets_phy'] - s0d['rx_packets_phy'] < min(1e6, rate * 1e6):
            if reqp.poll() is not None or time.time() - t > 90:
                raise C.BlockStop(f'{tag}: no traffic, see {qlog}')
            time.sleep(0.5)
        time.sleep(2)
        a = C.eth()
        time.sleep(2)
        b = C.eth()
        rc = reqp.wait()
        if rc:
            raise C.BlockStop(f'{tag}: requester exited {rc}, see {qlog}')
        time.sleep(1.5)
        s1d, s1q = C.eth_both()
    finally:
        C.stop(dut)
    if not C.fw_healthy():
        raise C.FwError(f'the NIC firmware went into error during {tag}')
    r = C.parse_app(csvp)
    fin = C.final_totals(csvp)
    tot = lambda k: sum(fin['core'][i].get(k, 0) for i in fin['ids'])  # noqa: E731
    dtext = open(dlog, errors='replace').read()
    q = req_rows(open(qlog, errors='replace').read())
    cnt = P.counters(dtext)
    rxc = [fin['core'][i].get('rx_packets', 0) for i in fin['ids']]
    allrx = sum(rxc) or 1
    groups = probe_groups(dtext)
    gshares, lshares, place_ok = placement(c, rxc)
    nic_rx = s1d['rx_packets_phy'] - s0d['rx_packets_phy']
    nic_tx = s1d['tx_packets_phy'] - s0d['tx_packets_phy']
    # ESP: the NIC also counts a few frames that are not test traffic; they never enter the decap root and the
    # pipeline drops them, so test packets lost at RX = entered the ESP root, not the app. Plain: NIC RX - app RX
    # (the strays are within STRAY).
    decap_root = cnt.get('esp_decap_root', 0)
    rx_lost = (min(nic_rx, decap_root) if c['esp'] else nic_rx) - tot('rx_packets')
    st = steady(csvp)
    fails = []
    if st['steady_refused']:
        fails.append('TX')
    if st['steady_rx_missed']:
        fails.append('RX')
    if r['offered_mpps'] < 0.98 * rate:
        fails.append('GEN')
    whole = []
    if r['refused_whole_run']:
        whole.append('TX')
    if rx_lost > STRAY:
        whole.append('RX')
    if (abs(fin['stranded']) if c['esp'] else fin['stranded']) > STRAY:
        whole.append('DROP')
    req_limit = 'LOST' if q.get('Req lost', 0) and not fails and not whole else ''
    row = dict(time=time.strftime('%F %T'), block=block, case=name, target_mpps=rate, rep=rep, tag=tag,
               pass_=not fails, limit='+'.join(fails), whole_run_limit='+'.join(whole), req_limit=req_limit,
               **st, offered_mpps=r['offered_mpps'],
               forwarded_mpps=r['forwarded_mpps'], tx_phy_mpps=r['tx_phy_mpps'],
               steady_nic_tx_mpps=(b['tx_packets_phy'] - a['tx_packets_phy']) / (b['t'] - a['t']) / 1e6,
               refused_whole_run=r['refused_whole_run'], rx_lost_whole_run=rx_lost, stranded=fin['stranded'],
               cpu_avg=r['cpu_avg'], cpu_max=r['cpu_max'], cyc_per_pkt=r['cyc_per_pkt'], cpu_per_core=r['cpu_per_core'],
               rx_per_core_mpps=r['rx_per_core_mpps'], tx_per_core_mpps=r['tx_per_core_mpps'],
               final_rx_per_core='/'.join(map(str, rxc)), busiest_core_share=max(rxc) / allrx, group_shares=gshares,
               lane_shares=lshares, group=groups.get(SRC, ''), placement_ok=place_ok, nf_miss=tot('nf_miss'),
               decap_root=decap_root, decap_ok=cnt.get('esp_decap_ok', 0),
               bad_syndrome=decap_root - cnt.get('esp_decap_ok', 0), nic_rx=nic_rx, nic_tx=nic_tx,
               req_sent=q.get('Req sent', 0), resp_matched=q.get('Resp matched', 0), req_lost=q.get('Req lost', 0),
               req_rx_missed=q.get('RX missed', 0), non_response=q.get('Non-response RX', 0))
    row['pass'] = row.pop('pass_')
    log(f"{block:5s} {name:8s} {rate:6.2f} #{rep} -> {'PASS' if not fails else 'FAIL ' + row['limit']:10s} "
        f"{req_limit:4s} whole-run {'+'.join(whole) or '-':8s} off {r['offered_mpps']:6.2f} fwd {r['forwarded_mpps']:6.2f} "
        f"nicTX {row['steady_nic_tx_mpps']:6.2f} | refused {r['refused_whole_run']} rxlost {rx_lost} stranded "
        f"{fin['stranded']} | cpu {r['cpu_per_core']} | rx/core {r['rx_per_core_mpps']} (busiest "
        f"{row['busiest_core_share']:.3f}{', groups ' + gshares + ', lanes ' + lshares if gshares else ''}"
        f"{'' if place_ok else ', PLACEMENT OFF'}) | nf miss {row['nf_miss']} bad syndrome {row['bad_syndrome']} "
        f"| req sent {row['req_sent']} matched {row['resp_matched']} lost {row['req_lost']} rxmiss {row['req_rx_missed']}")
    return row, dtext


def append(row):
    new = not os.path.exists(RUNS)
    with open(RUNS, 'a', newline='') as f:
        w = csv.DictWriter(f, COLS, extrasaction='ignore')
        if new:
            w.writeheader()
        w.writerow({k: round(v, 4) if isinstance(v, float) else v for k, v in row.items()})


def done(tag):
    if not os.path.exists(RUNS):
        return None
    with open(RUNS) as f:
        return next((r for r in csv.DictReader(f) if r['tag'] == tag), None)


def attempt(fn):
    for k in range(3):
        try:
            return fn()
        except C.FwError as e:
            if k == 2 or not C.sqn['reset']:
                raise C.Fatal(str(e))
            log(f'retry after a firmware reset: {e}')
            C.fw_reset()


def preflight():
    probs = C.host_problems(None, 'danger51', [14, 16, 18, 20, 22, 24, 26, 28, 30], True)
    probs += C.host_problems(C.REQ, 'danger50', REQ_LCORES, False)
    who = C.busy_hosts()
    if who:
        probs.append('running: ' + who.replace('\n', ' | '))
    # The requester's mlx5 PMD brings the kernel interface up itself, so only a capture on it is a problem.
    cap = C.on(C.REQ, 'pgrep -a tcpdump').stdout.strip()
    if cap:
        probs.append(f'danger50: tcpdump running: {cap}')
    for b in ('build-ppw1-o3', 'build-nodoca-ppw1-o3'):
        if 'no work to do' not in C.on(None, f'ninja -C {REPO}/{b} -n').stdout:
            probs.append(f'danger51: {b} is stale')
    for b in ('build-esphw', 'build-nodoca'):
        if 'no work to do' not in C.on(C.REQ, f'ninja -C {REPO}/{b} -n').stdout:
            probs.append(f'danger50: {b} is stale')
    digest = f'cd {REPO} && cat src/* scripts/run.sh | md5sum'
    if C.on(None, digest).stdout != C.on(C.REQ, digest).stdout:
        probs.append('danger50 has other sources than danger51')
    if not C.fw_healthy():
        probs.append('the NIC firmware is in error')
    for p in probs:
        log('preflight: ' + p)
    if not probs:
        log('preflight: both hosts ready')
    return probs


def dry():
    """--dry-run of every command line exactly as the runs use it (the DUT's with a scratch CSV path)."""
    for name in CASES:
        d = C.on(None, f'cd {REPO} && {dut_cmd(name, "/dev/null")} --dry-run')
        q = C.on(C.REQ, req_cmd(name, 20) + ' --dry-run')
        for who, res in (('DUT', d), ('requester', q)):
            print(f'===== {name} {who}: rc {res.returncode}')
            print(res.stdout + res.stderr)


def check(row, name):
    c = CASES[name]
    bad = []
    if c['esp'] and (row['decap_root'] == 0 or row['bad_syndrome']):
        bad.append(f"decap root {row['decap_root']} ok {row['decap_ok']}")
    if row['nf_miss'] > (0 if c['esp'] else STRAY_PLAIN_NF):
        bad.append(f"NF misses {row['nf_miss']}")
    if not row['pass']:
        bad.append(f"lossless failed: {row['limit']}")
    if row['req_sent'] == 0 or row['req_sent'] - row['resp_matched'] > max(2000, row['req_sent'] // 10000):
        bad.append(f"requester sent {row['req_sent']} matched {row['resp_matched']}")
    if not row['placement_ok']:
        bad.append(f"placement: rx/core {row['final_rx_per_core']} (groups {row['group_shares']}, lanes "
                   f"{row['lane_shares']})")
    if bad:
        raise C.BlockStop(f'smoke {name}: ' + '; '.join(bad))
    log(f"smoke {name}: decap {row['decap_ok']}/{row['decap_root']}, 0 NF misses, matched {row['resp_matched']} of "
        f"{row['req_sent']}, rx/core {row['final_rx_per_core']}"
        f"{' (' + SRC + ' in group ' + str(row['group']) + ', groups ' + row['group_shares'] + ', lanes ' + row['lane_shares'] + ')' if c['groups'] else ''}")


def smoke():
    """3 Mpps per case: decap with the one SA, NAT hits, all responses matched, the flow's placement."""
    for name in CASES:
        row, _ = attempt(lambda: run_one('smoke', name, 3.0, f'smoke_{name}'))
        append(row)
        check(row, name)
    log('smoke done')


def run_at(name, rate, rep):
    tag = f'main_{name}_r{rate:g}_{rep}'
    prev = done(tag)
    if prev:
        return dict(prev, pass_=prev['pass'] == 'True', limit=prev['limit'])
    row, _ = attempt(lambda: run_one('main', name, rate, tag, rep))
    append(row)
    time.sleep(2)
    return dict(row, pass_=row['pass'])


def stops(rows):
    return all(not r['pass_'] for r in rows) or any('GEN' in str(r['limit']) for r in rows)


def at_rate(names, rate, res):
    """All cases at one rate (rep 1 of each, then rep 2), as the template's default run order."""
    for rep in (1, 2):
        for name in names:
            res[name].setdefault(rate, []).append(run_at(name, rate, rep))


def main_block(cap=50):
    res = {name: {} for name in CASES}
    for rate in (18, 20, 22):
        at_rate(list(CASES), rate, res)
    # Agreed addition (user, "go with step-down"): a case whose both runs fail at 18 Mpps steps down from 17 by 1
    # until both runs at a rate pass, so that its max lossless rate is known.
    for name in CASES:
        if all(not r['pass_'] for r in res[name][18]):
            rate = 17
            while rate >= 8:
                at_rate([name], rate, res)
                if all(r['pass_'] for r in res[name][rate]):
                    log(f'{name}: step-down, both runs pass at {rate:g} Mpps')
                    break
                rate -= 1
    active = []
    for name in CASES:
        if stops(res[name][22]) or any('GEN' in str(r['limit']) for rr in res[name].values() for r in rr):
            log(f'{name}: stops at the fixed rates, no step-up')
        else:
            active.append(name)
    rate = 24
    while active and rate <= cap:
        at_rate(active, rate, res)
        for name in list(active):
            if stops(res[name][rate]):
                log(f'{name}: stops at {rate:g} Mpps ({", ".join(str(r["limit"]) or "pass" for r in res[name][rate])})')
                active.remove(name)
        rate += 2
    for name in active:
        log(f'{name}: lossless up to the cap {cap} Mpps')
    # An isolated failure: a failed run below the highest rate where both runs pass. Report it, rerun once.
    for name in CASES:
        both = [x for x, rr in res[name].items() if all(r['pass_'] for r in rr)]
        best = max(both) if both else None
        for x, rr in sorted(res[name].items()):
            if best is not None and x < best and any(not r['pass_'] for r in rr):
                r3 = run_at(name, x, 3)
                log(f"{name}: isolated failure at {x:g} Mpps ({', '.join(str(r['limit']) or 'pass' for r in rr)}), "
                    f"rerun {'passes' if r3['pass_'] else 'fails ' + str(r3['limit'])}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('what', choices=['preflight', 'dry', 'smoke', 'main'])
    ap.add_argument('--fw-reset', action='store_true')
    a = ap.parse_args()
    os.makedirs(RAW, exist_ok=True)
    if a.what == 'preflight':
        sys.exit(1 if preflight() else 0)
    if a.what == 'dry':
        return dry()
    if preflight():
        raise SystemExit('preflight failed, nothing started')
    C.sqn['reset'] = a.fw_reset
    C.init_sqns()
    log(f"{a.what} start: SQN max {C.sqn['max'] and hex(C.sqn['max'])}, firmware reset "
        f"{'allowed (gated)' if a.fw_reset else 'not allowed'}")
    try:
        smoke() if a.what == 'smoke' else main_block()
    except (C.Fatal, C.BlockStop) as e:
        log(f'STOP: {e}')
        raise SystemExit(2)


if __name__ == '__main__':
    main()
