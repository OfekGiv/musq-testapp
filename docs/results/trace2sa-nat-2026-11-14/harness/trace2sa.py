#!/usr/bin/env python3
"""Real traffic split over 2 SAs, one per group: RSS2, MUSQ2x4 and SWSQ2x4 through NAT (2026-11-14).

The MAWI trace of finding 36 (docs/results/trace-nat-2026-11-07: 50 M IPv4 TCP/UDP packets, 9.78 M flows, 655,653
destinations), rebuilt into danger50's /dev/shm by `prep`. The requester (8 lcores, --trace-pace proportional: each
lcore at its share of the trace's packets) replays it with the NIC's ESP, one SA per source address
(--esp-sa lcore --src-ips: the new requester mode of 2026-11-14): each lcore sends its flows from its --src-ips
address A or B instead of the trace's source, so SA A and SA B each carry their lcores' flows whole, with an unbroken
SN stream. The 8 lcores are split 4/4 between A and B so that the two SAs carry the most equal shares of the trace.
The destinations, ports, protocols and TCP flags stay the trace's. Frames 162 B on the wire (--trace-sizes fixed),
128 B after the DUT's NIC decap. Each flow carries its own sequence, checked per flow on return ("Flow reorders").

Cases, -O3, 1 packet per WQE, main lcore 18; NAT on the trace's destinations (--nf-pop-file), --work fixed:0 (the trace
requester matches requests too, and header work would write into TCP packets):
  rss2     esp_rss on 20,22: the NIC decaps, RSS on the inner header (the trace cannot be replayed as plain packets)
  musq2x4  esp_rr, 2 groups x 4 lanes on 14,16,20,22 | 24,26,28,30, --group-hash src: SA A in group 0, SA B in group 1
  swsq2x4  the same with the PMD's software-shared SQ in stride placement

Pass (throughput): nothing refused at TX and nothing missed at RX in the steady windows, offered >= 98 % of the target
(else GEN). The requester's own losses (its receive side misses responses above ~33 Mpps with this trace, finding 36)
and the order counts are recorded, not gated. Schedule: by 4 Mpps (rss2 from 12, the 2x4 cases from 24), all cases at one rate, until both runs of a
case fail (or GEN, or the cap); then 2 runs 2 Mpps below the first failing rate; one rerun of each isolated failure.

  trace2sa.py prep                 rebuild the trace on danger50, check it against 11-07's, choose the lcore split
  trace2sa.py preflight | dry [--bin B] | smoke [--fw-reset] | main [--fw-reset]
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
TN_DIR = os.path.join(REPO, 'docs/results/trace-nat-2026-11-07')
POP = os.path.join(TN_DIR, 'trace', 'mawi-20261001.dst')
TRC = '/dev/shm/musq-trace/mawi-20261001.trc'
STATE = os.path.join(ROOT, 'state.json')
RUNS = os.path.join(ROOT, 'runs.csv')
STRAY = 2
# Plain mode (rss2): no DOCA pipeline drops non-test frames, so the few the NIC receives reach the NAT as misses and
# the kernel's own frames add to NIC TX (finding 38). Agreed 2026-11-13, carried over: up to STRAY_PLAIN_NF NF misses
# pass the plain smoke, and a negative app TX - NIC TX is kernel frames, not packets stuck in the DUT.
STRAY_PLAIN_NF = 10
DST = '2.2.2.2'
APP = 'MUSQ_BUILD=o3 scripts/run.sh --stats-interval 1 --stats-csv {csv} --main-lcore 18 '
NF = f' --nf nat --nf-pop-file {POP} --work fixed:0 --pkts-per-wqe 1'
PROBE = f' --hash-probe 1.1.1.1+8:{DST}'
LC8 = '14,16,20,22,24,26,28,30'
CASES = {
    'rss2': dict(n=2, groups=0, esp=True,
                 dut='--lcores 20,22 --doca-mode esp_rss --musq-group 0 --txd 4096 --rx-burst 64 --tx-burst 64 '
                     '--rxd 1024 --esp-decap nic' + NF),
    'musq2x4': dict(n=8, groups=2, esp=True,
                    dut=f'--lcores {LC8} --doca-mode esp_rr --musq-groups 2 --group-hash src --txd 16384 --rxd 2048 '
                        '--devargs mu_sq_comp_n=128 --db-wqes 128 --esp-decap nic' + NF + PROBE),
    'swsq2x4': dict(n=8, groups=2, esp=True,
                    dut=f'--lcores {LC8} --doca-mode esp_rr --musq-groups 2 --group-hash src --sw-sq 4 --sw-sq-stride '
                        '--txd 16384 --rxd 2048 --devargs mu_sq_comp_n=128 --esp-decap nic' + NF + PROBE),
}
TEST = 'trace2sa'
REQ_LCORES = [2, 4, 6, 8, 10, 12, 14, 16, 18, 20, 22, 24, 26, 28]
REQ = (f'cd {REPO} && scripts/run.sh --role requester --lcores {",".join(map(str, REQ_LCORES))} --doca-mode none '
       f'--musq-group 0 --traffic esp --esp-encap hw --esp-sa lcore --src-ips {{ips}} --frame-size 162 '
       f'--tx-trace {TRC} --trace-sizes fixed '
       '--rxd 8192 --rx-burst 512 --tx-burst 512 --warmup 1 --duration 7 --rps {rps}')
REQ_ROWS = ('Req sent', 'Resp matched', 'Resp unmatched', 'Req lost', 'Non-response RX', 'RX missed', 'Flow reorders',
            'Flow reorders >= 3', 'Flow max back', 'Flow gap pkts')
COLS = ['time', 'test', 'block', 'case', 'pair', 'ips', 'target_mpps', 'rep', 'tag', 'pass', 'limit', 'whole_run_limit',
        'req_limit', 'steady_windows', 'steady_rx_missed', 'steady_refused', 'offered_mpps',
        'forwarded_mpps', 'tx_phy_mpps', 'steady_nic_tx_mpps', 'refused_whole_run', 'rx_lost_whole_run', 'stranded',
        'cpu_avg', 'cpu_max', 'cyc_per_pkt', 'cpu_per_core', 'rx_per_core_mpps', 'tx_per_core_mpps',
        'final_rx_per_core', 'busiest_core_share', 'group_shares', 'lane_shares', 'groups', 'placement_ok', 'nf_miss',
        'decap_root', 'decap_ok', 'bad_syndrome', 'nic_rx', 'nic_tx', 'req_sent', 'resp_matched', 'req_lost',
        'req_rx_missed', 'non_response', 'flow_reorders', 'flow_reorders3', 'flow_max_back', 'flow_gaps',
        'flow_reorder_ppm']


def log(msg):
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with open(os.path.join(ROOT, 'trace2sa.log'), 'a') as f:
        f.write(line + '\n')


def req_rows(text):
    out = {}
    for name in REQ_ROWS:
        rr = [ln for ln in text.splitlines() if '|' in ln and ln.split('|')[0].strip() == name]
        if rr:
            vals = [int(re.match(r'\s*([\d,]+)', c)[1].replace(',', '')) for c in rr[-1].split('|')[1:]
                    if re.match(r'\s*[\d,]+', c)]
            out[name] = max(vals) if name == 'Flow max back' else sum(vals)
    return out


def probe_groups(text):
    return {ip: int(g) for ip, g in re.findall(r'hash probe: (\S+) -> \S+ lands in group (\d+)', text)}


def state():
    try:
        return json.load(open(STATE))
    except (OSError, ValueError):
        return {}


def set_state(**kw):
    s = state()
    s.update(kw)
    json.dump(s, open(STATE, 'w'), indent=1)


def dut_cmd(name, csvp):
    return APP.format(csv=csvp) + CASES[name]['dut']


def src_list(pair):
    """One address per lcore: lcore i sends from A or B as prep's split says (the trace's flows are dealt to lcores by
    flow id mod 8; the split gives the two SAs the most equal shares of the trace's packets)."""
    split = state().get('split') or 'AB' * (len(REQ_LCORES) // 2)
    return ','.join(pair[0] if x == 'A' else pair[1] for x in split)


def req_cmd(name, rate, pair, binary=''):
    # --rps per lcore; --trace-pace proportional (default) gives each lcore rps x 8 x its share of the trace.
    cmd = REQ.format(ips=src_list(pair), rps=round(rate * 1e6 / len(REQ_LCORES)))
    return cmd.replace('scripts/run.sh', f'MUSQ_BIN={binary} scripts/run.sh') if binary else cmd


def steady(csv_path):
    """Losses in the steady windows (offered >= 98 % of the top, first and last dropped, as parse_app)."""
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
    """rss2: where RSS hashes the trace (finding 36: 52.9 % on the busier of 2 cores), at most 56 %. 2x4: the two SAs in
    different groups within 50 +- 3 % (prep's split), each group's 4 lanes within 25 +- 2 % of the group."""
    allrx = sum(rxc) or 1
    if not c['groups']:
        return '', '', max(rxc) / allrx <= 0.56
    per = len(rxc) // c['groups']
    g = [rxc[i * per:(i + 1) * per] for i in range(c['groups'])]
    gs = [sum(x) / allrx for x in g]
    lanes = [[x / (sum(gg) or 1) for x in gg] for gg in g]
    ok = all(abs(x - 1 / c['groups']) <= 0.03 for x in gs) and \
        all(abs(x - 1 / per) <= 0.02 for ll in lanes for x in ll)
    return ('/'.join(f'{x:.3f}' for x in gs), ' | '.join('/'.join(f'{x:.3f}' for x in ll) for ll in lanes), ok)


def run_one(block, name, rate, pair, tag, rep=1):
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
            reqp = subprocess.Popen(['ssh', '-o', 'BatchMode=yes'] + T.SSH_MUX +
                                    [C.REQ, req_cmd(name, rate, pair)],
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
    row = dict(time=time.strftime('%F %T'), test=TEST, block=block, case=name, pair=','.join(pair), ips=src_list(pair),
               target_mpps=rate,
               rep=rep, tag=tag, pass_=not fails, limit='+'.join(fails), whole_run_limit='+'.join(whole),
               req_limit=req_limit, **st, offered_mpps=r['offered_mpps'],
               forwarded_mpps=r['forwarded_mpps'], tx_phy_mpps=r['tx_phy_mpps'],
               steady_nic_tx_mpps=(b['tx_packets_phy'] - a['tx_packets_phy']) / (b['t'] - a['t']) / 1e6,
               refused_whole_run=r['refused_whole_run'], rx_lost_whole_run=rx_lost, stranded=fin['stranded'],
               cpu_avg=r['cpu_avg'], cpu_max=r['cpu_max'], cyc_per_pkt=r['cyc_per_pkt'], cpu_per_core=r['cpu_per_core'],
               rx_per_core_mpps=r['rx_per_core_mpps'], tx_per_core_mpps=r['tx_per_core_mpps'],
               final_rx_per_core='/'.join(map(str, rxc)), busiest_core_share=max(rxc) / allrx, group_shares=gshares,
               lane_shares=lshares, groups=','.join(f'{ip}:{groups[ip]}' for ip in pair if ip in groups),
               placement_ok=place_ok, nf_miss=tot('nf_miss'), decap_root=decap_root, decap_ok=cnt.get('esp_decap_ok', 0),
               bad_syndrome=decap_root - cnt.get('esp_decap_ok', 0), nic_rx=nic_rx, nic_tx=nic_tx,
               req_sent=q.get('Req sent', 0), resp_matched=q.get('Resp matched', 0), req_lost=q.get('Req lost', 0),
               req_rx_missed=q.get('RX missed', 0), non_response=q.get('Non-response RX', 0),
               flow_reorders=q.get('Flow reorders', 0), flow_reorders3=q.get('Flow reorders >= 3', 0),
               flow_max_back=q.get('Flow max back', 0), flow_gaps=q.get('Flow gap pkts', 0),
               flow_reorder_ppm=1e6 * q.get('Flow reorders', 0) / q['Resp matched'] if q.get('Resp matched') else 0)
    row['pass'] = row.pop('pass_')
    log(f"{block:5s} {name:8s} {rate:6.2f} #{rep} -> {'PASS' if not fails else 'FAIL ' + row['limit']:10s} "
        f"{req_limit:4s} whole-run {'+'.join(whole) or '-':8s} off {r['offered_mpps']:6.2f} fwd {r['forwarded_mpps']:6.2f} "
        f"nicTX {row['steady_nic_tx_mpps']:6.2f} | refused {r['refused_whole_run']} rxlost {rx_lost} stranded "
        f"{fin['stranded']} | cpu {r['cpu_per_core']} | rx/core {r['rx_per_core_mpps']} (busiest "
        f"{row['busiest_core_share']:.3f}{', groups ' + gshares + ', lanes ' + lshares if gshares else ''}"
        f"{'' if place_ok else ', PLACEMENT OFF'}) | nf miss {row['nf_miss']} bad syndrome {row['bad_syndrome']} "
        f"| req sent {row['req_sent']} matched {row['resp_matched']} lost {row['req_lost']} rxmiss {row['req_rx_missed']} "
        f"| flow reorders {row['flow_reorders']} ({row['flow_reorder_ppm']:.0f} ppm), max back {row['flow_max_back']}")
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
    if C.on(C.REQ, f'test -s {TRC}').returncode:
        probs.append(f'danger50: {TRC} missing (run prep)')
    probs += C.host_problems(C.REQ, 'danger50', REQ_LCORES, False)
    who = C.busy_hosts()
    if who:
        probs.append('running: ' + who.replace('\n', ' | '))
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


def dry(pair=('1.1.1.3', '1.1.1.2'), binary=''):
    for name in CASES:
        d = C.on(None, f'cd {REPO} && {dut_cmd(name, "/dev/null")} --dry-run')
        q = C.on(C.REQ, req_cmd(name, 40, pair, binary) + ' --dry-run')
        for who, res in (('DUT', d), ('requester', q)):
            print(f'===== {name} {who}: rc {res.returncode}')
            print(res.stdout + res.stderr)


SHARES_PY = """import numpy as np, json, sys
d = np.fromfile(sys.argv[1], dtype=np.dtype([('a', 'u1', 16), ('f', '<u4')]), offset=32)
c = np.bincount(d['f'] % int(sys.argv[2]), minlength=int(sys.argv[2]))
print(json.dumps((c / c.sum()).tolist()))
"""


def prep():
    """Rebuild the 11-07 trace into danger50's /dev/shm, check it against the stored stats and destination list, and
    choose the 4/4 lcore split (flow id mod 8, as load_trace deals them) closest to 50 % of the packets."""
    conv = f'{TN_DIR}/harness/trace_convert.py'
    out = TRC[:-4]
    if C.on(C.REQ, f'test -s {TRC}').returncode:
        log('prep: rebuilding the trace on danger50 (MAWI samplepoint-F 2026-10-01 14:00, first 50 M IPv4 TCP/UDP)')
        t0 = time.time()
        r = C.on(C.REQ, f'mkdir -p /dev/shm/musq-trace && curl -s http://mawi.wide.ad.jp/mawi/samplepoint-F/2026/'
                        f'202610011400.pcap.gz | gzip -dc | python3 {conv} --out {out} --max 50000000 '
                        f'> /dev/shm/musq-trace/convert.log 2>&1; tail -2 /dev/shm/musq-trace/convert.log')
        log(f'prep: trace built in {time.time() - t0:.0f} s: {r.stdout.strip()[-200:]}')
    want = json.load(open(f'{TN_DIR}/trace/mawi-20261001.json'))
    got = json.loads(C.on(C.REQ, f'cat {out}.json').stdout or '{}')
    keys = ('read', 'kept', 'flows', 'destinations')
    if any(got.get(k) != want.get(k) for k in keys):
        raise C.Fatal(f'prep: the rebuilt trace differs from 11-07: {[(k, got.get(k), want.get(k)) for k in keys]}')
    if C.on(C.REQ, f'md5sum < {out}.dst').stdout.split()[0] != C.on(None, f'md5sum < {POP}').stdout.split()[0]:
        raise C.Fatal('prep: the rebuilt destination list differs from the NAT table in the repo')
    n = len(REQ_LCORES)
    r = subprocess.run(['ssh', '-o', 'BatchMode=yes'] + T.SSH_MUX + [C.REQ, f'python3 - {TRC} {n}'], input=SHARES_PY,
                       capture_output=True, text=True)
    shares = json.loads(r.stdout)
    import itertools
    best = min((c for c in itertools.combinations(range(n), n // 2) if 0 in c),
               key=lambda c: abs(sum(shares[i] for i in c) - 0.5))
    split = ''.join('A' if i in best else 'B' for i in range(n))
    a_share = sum(shares[i] for i in best)
    set_state(split=split, lcore_shares=shares, a_share=a_share)
    log(f'prep: trace matches 11-07 ({", ".join(f"{k} {got[k]}" for k in keys)}); lcore shares '
        f'{[round(x, 4) for x in shares]}; split {split}: SA A {a_share:.4f}, SA B {1 - a_share:.4f}')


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
    log(f"smoke {name}: decap {row['decap_ok']}/{row['decap_root']}, NF misses {row['nf_miss']}, matched "
        f"{row['resp_matched']} of {row['req_sent']}, rx/core {row['final_rx_per_core']}"
        f"{' (groups ' + row['group_shares'] + ', lanes ' + row['lane_shares'] + ', ' + row['groups'] + ')' if c['groups'] else ''}"
        f", flow reorders {row['flow_reorders']}")


def smoke():
    """3 Mpps. First the pair: a musq2x4 probe run (--group-hash src --hash-probe 1.1.1.1+8) gives the group of each
    candidate source; A and B are the lowest addresses in group 0 and group 1. Then the 3 cases with the go/no-go
    checks (2x4: groups 50 +- 3 %, lanes 25 +- 2 %)."""
    if not state().get('split'):
        raise C.Fatal('run prep first (no lcore split)')
    pair = state().get('pair')
    if not pair:
        row, dtext = attempt(lambda: run_one('probe', 'musq2x4', 3.0, ('1.1.1.3', '1.1.1.2'), 'probe_musq2x4'))
        append(row)
        g = probe_groups(dtext)
        by = {}
        for ip, gg in sorted(g.items(), key=lambda kv: [int(x) for x in kv[0].split('.')]):
            by.setdefault(gg, []).append(ip)
        if len(by) < 2:
            raise C.BlockStop(f'--group-hash src puts 1.1.1.1-8 in one group: {g}')
        pair = [by[0][0], by[1][0]]
        set_state(pair=pair, groups=g)
        log(f'pair {pair} (groups 0/1 under --group-hash src): {g}')
    for name in CASES:
        row, _ = attempt(lambda: run_one('smoke', name, 3.0, tuple(pair), f'smoke_{name}'))
        append(row)
        check(row, name)
    log(f'smoke done, pair {pair}, split {state()["split"]}')


def run_at(name, rate, rep):
    tag = f'main_{name}_r{rate:g}_{rep}'
    prev = done(tag)
    if prev:
        return dict(prev, pass_=prev['pass'] == 'True', limit=prev['limit'])
    row, _ = attempt(lambda: run_one('main', name, rate, tuple(state()['pair']), tag, rep))
    append(row)
    time.sleep(2)
    return dict(row, pass_=row['pass'])


def stops(rows):
    return all(not r['pass_'] for r in rows) or any('GEN' in str(r['limit']) for r in rows)


START = {'rss2': 12, 'musq2x4': 24, 'swsq2x4': 24}  # the 2x4 cases passed 24 in every test so far


def main_block(start=12, step=4, cap=100):
    res = {name: {} for name in CASES}
    active, first_fail = list(CASES), {}
    rate = start
    while active and rate <= cap:
        for rep in (1, 2):
            for name in [x for x in active if rate >= START[x]]:
                res[name].setdefault(rate, []).append(run_at(name, rate, rep))
        for name in [x for x in active if rate >= START[x]]:
            if stops(res[name][rate]):
                gen = any('GEN' in str(r['limit']) for r in res[name][rate])
                log(f'{name}: stops at {rate:g} Mpps '
                    f'({", ".join(str(r["limit"]) or "pass" for r in res[name][rate])}){" - generator-bound" if gen else ""}')
                if not gen:
                    first_fail[name] = rate
                active.remove(name)
        rate += step
    for name in active:
        log(f'{name}: lossless up to the cap {cap} Mpps')
    # Refine: 2 runs 2 Mpps below each case's first failing rate (DUT failures only, not GEN).
    for name, fr in first_fail.items():
        x = fr - step // 2
        if x > 0 and x not in res[name]:
            res[name][x] = [run_at(name, x, rep) for rep in (1, 2)]
            log(f"{name}: refine at {x:g} Mpps: {', '.join(str(r['limit']) or 'pass' for r in res[name][x])}")
    # An isolated failure: a failed run below the highest rate where both runs pass. Report it, rerun once.
    for name in CASES:
        both = [x for x, rr in res[name].items() if all(r['pass_'] for r in rr)]
        best = max(both) if both else None
        for x, rr in sorted(res[name].items()):
            if best is not None and x < best and any(not r['pass_'] for r in rr):
                r3 = run_at(name, x, 3)
                log(f"{name}: isolated failure at {x:g} Mpps ({', '.join(str(r['limit']) or 'pass' for r in rr)}), "
                    f"rerun {'passes' if r3['pass_'] else 'fails ' + str(r3['limit'])}")
        log(f'{name}: max lossless {best} Mpps')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('what', choices=['prep', 'preflight', 'dry', 'smoke', 'main'])
    ap.add_argument('--fw-reset', action='store_true')
    ap.add_argument('--bin', default='', help='dry: the requester binary on danger50 (MUSQ_BIN)')
    a = ap.parse_args()
    os.makedirs(RAW, exist_ok=True)
    if a.what == 'preflight':
        sys.exit(1 if preflight() else 0)
    if a.what == 'dry':
        return dry(binary=a.bin)
    try:
        if a.what == 'prep':
            return prep()
        if preflight():
            raise SystemExit('preflight failed, nothing started')
        C.sqn['reset'] = a.fw_reset
        C.init_sqns()
        log(f"{a.what} start: SQN max {C.sqn['max'] and hex(C.sqn['max'])}, firmware reset "
            f"{'allowed (gated)' if a.fw_reset else 'not allowed'}")
        smoke() if a.what == 'smoke' else main_block()
    except (C.Fatal, C.BlockStop) as e:
        log(f'STOP: {e}')
        raise SystemExit(2)


if __name__ == '__main__':
    main()
