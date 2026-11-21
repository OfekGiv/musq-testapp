#!/usr/bin/env python3
"""The NAT cells missing from nat-combined-2026-11-15.xlsx (2026-11-15).

Fills in the NAT matrix so that RSS2, the 2x2 cases and the 2x4 cases share every chart, as in the LB workbook:
  f2, f20  MUSQ2x2 and SWSQ2x2, the traffic of flows-nat-2026-11-14 (finding 40): sources 1.1.1.3 (group 0) and
           1.1.1.2 (group 1), 8 requester lcores, sport 1025 (f2) or 1025-1034 (f20), the NIC's default group hash
           as there. Its RSS2 / MUSQ2x4 / SWSQ2x4 rows stay.
  trace    MUSQ2x2 and SWSQ2x2, the traffic of trace2sa-nat-2026-11-14 (finding 41): the MAWI trace over 2 SAs
           (1.1.1.1, 1.1.1.2, split ABAAABAABBABBB over 14 lcores), --group-hash src, --work fixed:0, NAT on the
           trace's 655,653 destinations. Its RSS2 / MUSQ2x4 / SWSQ2x4 rows stay.
  f3       all five cases, again: heavy3-nat-2026-11-10 (finding 37) predates the template's traffic rule (its rss2
           took ESP, its frames were 128 B on the wire, 6 lcores, --rxd 1024), so 2x4 added alone would not compare.
           The LB campaign's f3: sources 1.1.1.1-3 (2:1 on the groups and on rss2's cores), 12 lcores,
           --group-hash src, rss2 plain UDP 128 B, the 2x cases ESP 162 B.

Cases (DUT danger51, -O3, 1 packet per WQE, main lcore 18, --nf nat): the options of lb-flows-2026-11-14, which are
those of findings 38-41:
  rss2     20,22: plain RSS (synthetic, plain UDP)
  musq2x2  20,22 | 24,26, --txd 8192 --rxd 4096, --db-wqes 128
  swsq2x2  the same, --sw-sq 2 --sw-sq-stride
  musq2x4  14,16,20,22 | 24,26,28,30, --txd 16384 --rxd 2048, --db-wqes 128
  swsq2x4  the same, --sw-sq 4 --sw-sq-stride
  The 2x cases: esp_rr, 2 groups, --esp-decap nic.

Pass (throughput): nothing refused at TX and nothing missed at RX in the steady windows, offered >= 98 % of the target
(else GEN). Schedule per test: each case from its start rate (about 2/3 of its expected maximum) by 4 Mpps, all
cases at one rate, until both runs fail (or GEN, or 100); a case whose both runs fail at its start steps down by 4
until both pass; then 2 runs 2 Mpps below the first failing rate; one rerun of each isolated failure.

  natfill.py preflight | dry | smoke T [--fw-reset] | main T [--fw-reset]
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
C.ROOT = ROOT
C.RESETS = os.path.join(ROOT, 'fw-resets.log')
P = T.P
STATE = os.path.join(ROOT, 'state.json')
RUNS = os.path.join(ROOT, 'runs.csv')
STRAY = 2
STRAY_PLAIN_NF = 10  # plain mode: stray frames reach the NF as misses (agreed 2026-11-13)
DST = '2.2.2.2'
NAT8 = os.path.join(REPO, 'docs/results/heavy1-nat-2026-11-13/nat-table.dst')  # 2.2.2.2 -> 10.0.0.1 + 7 fillers
TN_DIR = os.path.join(REPO, 'docs/results/trace-nat-2026-11-07')
TPOP = os.path.join(TN_DIR, 'trace', 'mawi-20261001.dst')
TRC = '/dev/shm/musq-trace/mawi-20261001.trc'
T2SA = json.load(open(os.path.join(REPO, 'docs/results/trace2sa-nat-2026-11-14/state.json')))
APP = 'MUSQ_BUILD=o3 scripts/run.sh --stats-interval 1 --stats-csv {csv} --main-lcore 18 '
PROBE = f' --hash-probe 1.1.1.1+12:{DST}'
L22, L24 = '20,22,24,26', '14,16,20,22,24,26,28,30'
G = ' --doca-mode esp_rr --musq-groups 2'
CASES = {
    'rss2': dict(n=2, groups=0, plain='--lcores 20,22 --doca-mode none --musq-group 0 --txd 4096 --rx-burst 64 '
                                      '--tx-burst 64 --rxd 1024'),
    'musq2x2': dict(n=4, groups=2, esp=f'--lcores {L22}{G}{{gh}} --txd 8192 --rxd 4096 --devargs mu_sq_comp_n=128 '
                                       '--db-wqes 128 --esp-decap nic' + PROBE),
    'swsq2x2': dict(n=4, groups=2, esp=f'--lcores {L22}{G}{{gh}} --sw-sq 2 --sw-sq-stride --txd 8192 --rxd 4096 '
                                       '--devargs mu_sq_comp_n=128 --esp-decap nic' + PROBE),
    'musq2x4': dict(n=8, groups=2, esp=f'--lcores {L24}{G}{{gh}} --txd 16384 --rxd 2048 --devargs mu_sq_comp_n=128 '
                                       '--db-wqes 128 --esp-decap nic' + PROBE),
    'swsq2x4': dict(n=8, groups=2, esp=f'--lcores {L24}{G}{{gh}} --sw-sq 4 --sw-sq-stride --txd 16384 --rxd 2048 '
                                       '--devargs mu_sq_comp_n=128 --esp-decap nic' + PROBE),
}
# Per test: sources (or the trace's pair), requester lcores, sports, group hash, the busiest group's (and rss2 core's)
# expected share, the cases to run and each one's start rate (about 2/3 of the maximum expected from findings 37-41).
TESTS = {
    'f2': dict(srcs=['1.1.1.3', '1.1.1.2'], lcores=8, sport='1025', gh='', heavy=0.5,
               start={'musq2x2': 36, 'swsq2x2': 32}),
    'f20': dict(srcs=['1.1.1.3', '1.1.1.2'], lcores=8, sport='1025-1034', gh='', heavy=0.5,
                start={'musq2x2': 36, 'swsq2x2': 32}),
    'f3': dict(srcs=['1.1.1.1', '1.1.1.2', '1.1.1.3'], lcores=12, sport='1025', gh=' --group-hash src', heavy=2 / 3,
               start={'rss2': 16, 'musq2x2': 28, 'swsq2x2': 24, 'musq2x4': 40, 'swsq2x4': 40}),
    'trace': dict(srcs=list(T2SA['pair']), lcores=14, sport=None, gh=' --group-hash src', heavy=0.5,
                  start={'musq2x2': 24, 'swsq2x2': 20}),
}
REQ = (f'cd {REPO} && scripts/run.sh --role requester --lcores {{lcores}} --doca-mode none --musq-group 0 {{traffic}} '
       '--rxd 8192 --rx-burst 512 --tx-burst 512 --warmup 1 --duration 7 --rps {rps}')
REQ_ROWS = ('Req sent', 'Resp matched', 'Resp unmatched', 'Req lost', 'Non-response RX', 'RX missed', 'Flow reorders',
            'Flow reorders >= 3', 'Flow max back', 'Flow gap pkts')
COLS = ['time', 'test', 'block', 'case', 'sources', 'target_mpps', 'rep', 'tag', 'pass', 'limit', 'whole_run_limit',
        'req_limit', 'steady_windows', 'steady_rx_missed', 'steady_refused', 'offered_mpps',
        'forwarded_mpps', 'tx_phy_mpps', 'steady_nic_tx_mpps', 'refused_whole_run', 'rx_lost_whole_run', 'stranded',
        'cpu_avg', 'cpu_max', 'cyc_per_pkt', 'cpu_per_core', 'rx_per_core_mpps', 'tx_per_core_mpps',
        'final_rx_per_core', 'busiest_core_share', 'group_shares', 'lane_shares', 'placement_ok', 'nf_miss', 'nf_ns',
        'decap_root', 'decap_ok', 'bad_syndrome', 'nic_rx', 'nic_tx', 'req_sent', 'resp_matched', 'req_lost',
        'req_rx_missed', 'non_response', 'flow_reorders', 'flow_reorders3', 'flow_max_back', 'flow_gaps',
        'flow_reorder_ppm']


def log(msg):
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with open(os.path.join(ROOT, 'natfill.log'), 'a') as f:
        f.write(line + '\n')


def state():
    try:
        return json.load(open(STATE))
    except (OSError, ValueError):
        return {}


def set_state(**kw):
    s = state()
    s.update(kw)
    json.dump(s, open(STATE, 'w'), indent=1)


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


def nf_ns(text):
    m = re.findall(r'NF packets \d+, misses \d+, ([\d.]+) ns/pkt', text)
    return float(m[-1]) if m else 0.0


def plain(name, test):
    return test != 'trace' and name == 'rss2'


def dut_cmd(name, test, csvp):
    c = CASES[name]
    nf = (f' --nf nat --nf-pop-file {TPOP} --work fixed:0' if test == 'trace'
          else f' --nf nat --nf-pop-file {NAT8} --work header') + ' --pkts-per-wqe 1'
    return APP.format(csv=csvp) + (c['plain'] if plain(name, test) else c['esp'].format(gh=TESTS[test]['gh'])) + nf


def lcores(test):
    return ','.join(str(2 + 2 * i) for i in range(TESTS[test]['lcores']))


def sources(test):
    return list(TESTS[test]['srcs'])


def traffic(name, test, srcs):
    nw = TESTS[test]['lcores']
    if test == 'trace':
        a, b = srcs
        ips = ','.join(a if x == 'A' else b for x in T2SA['split'])
        return (f'--traffic esp --esp-encap hw --esp-sa lcore --src-ips {ips} --frame-size 162 --tx-trace {TRC} '
                '--trace-sizes fixed')
    per = nw // len(srcs)
    sport = TESTS[test]['sport']
    if plain(name, test):
        # One address per lcore, in the same consecutive blocks the ESP form gives (--src-ips with several lcores per
        # address is ESP-only); --rx-steer rss, as the flow rules cannot share an address.
        ips = ','.join(s for s in srcs for _ in range(per))
        return (f'--traffic udp --rx-steer rss --src-ips {ips} --frame-size 128 --dst-ip {DST} --sport {sport} '
                '--dport 12345')
    return (f'--traffic esp --esp-encap hw --src-ips {",".join(srcs)} --frame-size 162 --dst-ip {DST} '
            f'--sport {sport} --dport 12345')


def req_cmd(name, test, rate, srcs):
    return REQ.format(lcores=lcores(test), traffic=traffic(name, test, srcs),
                      rps=round(rate * 1e6 / TESTS[test]['lcores']))


def steady(csv_path):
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


def placement(c, rxc, test):
    """Synthetic: the busiest core (rss2) or group within 2 % of the test's expected share, every lane within 2 % of
    an even share of its group (a group with no flow is skipped). Trace: groups 50 +- 3 %."""
    allrx = sum(rxc) or 1
    trace = test == 'trace'
    want = TESTS[test]['heavy']
    if not c['groups']:
        b = max(rxc) / allrx
        return '', '', (b <= 0.56) if trace else abs(b - want) <= 0.02
    per = len(rxc) // c['groups']
    g = [rxc[i * per:(i + 1) * per] for i in range(c['groups'])]
    gs = [sum(x) / allrx for x in g]
    lanes = [[x / (sum(gg) or 1) for x in gg] for gg in g]
    tol = 0.03 if trace else 0.02
    ok = abs(max(gs) - want) <= tol and all(abs(x - 1 / per) <= 0.02 for ll, s in zip(lanes, gs) if s > 0.01
                                            for x in ll)
    return ('/'.join(f'{x:.3f}' for x in gs), ' | '.join('/'.join(f'{x:.3f}' for x in ll) for ll in lanes), ok)


def run_one(block, test, name, rate, srcs, tag, rep=1):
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
        dut = subprocess.Popen(dut_cmd(name, test, csvp), shell=True, cwd=REPO, stdin=subprocess.DEVNULL, stdout=f,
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
            reqp = subprocess.Popen(['ssh', '-o', 'BatchMode=yes'] + T.SSH_MUX + [C.REQ, req_cmd(name, test, rate, srcs)],
                                    stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
        t = time.time()
        while C.eth()['rx_packets_phy'] - s0d['rx_packets_phy'] < min(1e6, rate * 1e6):
            if reqp.poll() is not None or time.time() - t > 120:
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
    gshares, lshares, place_ok = placement(c, rxc, test)
    nic_rx = s1d['rx_packets_phy'] - s0d['rx_packets_phy']
    nic_tx = s1d['tx_packets_phy'] - s0d['tx_packets_phy']
    esp = not plain(name, test)
    decap_root = cnt.get('esp_decap_root', 0)
    rx_lost = (min(nic_rx, decap_root) if esp else nic_rx) - tot('rx_packets')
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
    if (abs(fin['stranded']) if esp else fin['stranded']) > STRAY:
        whole.append('DROP')
    req_limit = 'LOST' if q.get('Req lost', 0) and not fails and not whole else ''
    row = dict(time=time.strftime('%F %T'), test=test, block=block, case=name, sources=','.join(srcs), target_mpps=rate,
               rep=rep, tag=tag, pass_=not fails, limit='+'.join(fails), whole_run_limit='+'.join(whole),
               req_limit=req_limit, **st, offered_mpps=r['offered_mpps'],
               forwarded_mpps=r['forwarded_mpps'], tx_phy_mpps=r['tx_phy_mpps'],
               steady_nic_tx_mpps=(b['tx_packets_phy'] - a['tx_packets_phy']) / (b['t'] - a['t']) / 1e6,
               refused_whole_run=r['refused_whole_run'], rx_lost_whole_run=rx_lost, stranded=fin['stranded'],
               cpu_avg=r['cpu_avg'], cpu_max=r['cpu_max'], cyc_per_pkt=r['cyc_per_pkt'], cpu_per_core=r['cpu_per_core'],
               rx_per_core_mpps=r['rx_per_core_mpps'], tx_per_core_mpps=r['tx_per_core_mpps'],
               final_rx_per_core='/'.join(map(str, rxc)), busiest_core_share=max(rxc) / allrx, group_shares=gshares,
               lane_shares=lshares, placement_ok=place_ok, nf_miss=tot('nf_miss'), nf_ns=nf_ns(dtext),
               decap_root=decap_root, decap_ok=cnt.get('esp_decap_ok', 0),
               bad_syndrome=decap_root - cnt.get('esp_decap_ok', 0), nic_rx=nic_rx, nic_tx=nic_tx,
               req_sent=q.get('Req sent', 0), resp_matched=q.get('Resp matched', 0), req_lost=q.get('Req lost', 0),
               req_rx_missed=q.get('RX missed', 0), non_response=q.get('Non-response RX', 0),
               flow_reorders=q.get('Flow reorders', 0), flow_reorders3=q.get('Flow reorders >= 3', 0),
               flow_max_back=q.get('Flow max back', 0), flow_gaps=q.get('Flow gap pkts', 0),
               flow_reorder_ppm=1e6 * q.get('Flow reorders', 0) / q['Resp matched'] if q.get('Resp matched') else 0)
    row['pass'] = row.pop('pass_')
    log(f"{test:5s} {block:5s} {name:8s} {rate:6.2f} #{rep} -> {'PASS' if not fails else 'FAIL ' + row['limit']:10s} "
        f"{req_limit:4s} whole-run {'+'.join(whole) or '-':8s} off {r['offered_mpps']:6.2f} fwd {r['forwarded_mpps']:6.2f} "
        f"| refused {r['refused_whole_run']} rxlost {rx_lost} stranded {fin['stranded']} | cpu {r['cpu_per_core']} "
        f"| rx/core {r['rx_per_core_mpps']} (busiest {row['busiest_core_share']:.3f}"
        f"{', groups ' + gshares + ', lanes ' + lshares if gshares else ''}{'' if place_ok else ', PLACEMENT OFF'}) "
        f"| nf {row['nf_ns']:.1f} ns, miss {row['nf_miss']} | req sent {row['req_sent']} matched {row['resp_matched']} "
        f"lost {row['req_lost']} | reorders {row['flow_reorders']}")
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


def preflight(test=None):
    """The trace file is required only for the trace test (or a bare preflight): the 2026-11-15 rebuild from MAWI ran
    at about 128 KB/s, so the synthetic tests ran while it downloaded (agreed)."""
    probs = C.host_problems(None, 'danger51', [14, 16, 18, 20, 22, 24, 26, 28, 30], True)
    probs += C.host_problems(C.REQ, 'danger50', [2 + 2 * i for i in range(14)], False)
    if test in (None, 'trace') and C.on(C.REQ, f'test -s {TRC}').returncode:
        probs.append(f'danger50: {TRC} missing (trace2sa-nat-2026-11-14/harness/trace2sa.py prep)')
    who = C.busy_hosts()
    if who:
        probs.append('running: ' + who.replace('\n', ' | '))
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
    for test, t in TESTS.items():
        srcs = sources(test)
        for name in t['start']:
            d = C.on(None, f'cd {REPO} && {dut_cmd(name, test, "/dev/null")} --dry-run')
            q = C.on(C.REQ, req_cmd(name, test, 30, srcs) + ' --dry-run')
            for who, res in (('DUT', d), ('requester', q)):
                print(f'===== {test} {name} {who}: rc {res.returncode}')
                print(res.stdout + res.stderr)


def check(row, name, test):
    c = CASES[name]
    bad = []
    esp = not plain(name, test)
    if esp and (row['decap_root'] == 0 or row['bad_syndrome']):
        bad.append(f"decap root {row['decap_root']} ok {row['decap_ok']}")
    if row['nf_miss'] > (0 if esp else STRAY_PLAIN_NF):
        bad.append(f"NF misses {row['nf_miss']}")
    if not row['pass']:
        bad.append(f"lossless failed: {row['limit']}")
    if row['req_sent'] == 0 or row['req_sent'] - row['resp_matched'] > max(2000, row['req_sent'] // 10000):
        bad.append(f"requester sent {row['req_sent']} matched {row['resp_matched']}")
    if not row['placement_ok']:
        bad.append(f"placement: rx/core {row['final_rx_per_core']} (groups {row['group_shares']}, lanes "
                   f"{row['lane_shares']})")
    if bad:
        raise C.BlockStop(f'smoke {test} {name}: ' + '; '.join(bad))
    log(f"smoke {test} {name}: decap {row['decap_ok']}/{row['decap_root']}, NF {row['nf_ns']:.1f} ns, misses "
        f"{row['nf_miss']}, matched {row['resp_matched']} of {row['req_sent']}, rx/core {row['final_rx_per_core']}"
        f"{' (groups ' + row['group_shares'] + ', lanes ' + row['lane_shares'] + ')' if c['groups'] else ''}")


def smoke(test):
    srcs = sources(test)
    for name in TESTS[test]['start']:
        row, _ = attempt(lambda: run_one('smoke', test, name, 3.0, srcs, f'smoke_{test}_{name}'))
        append(row)
        check(row, name, test)
    log(f'smoke {test} done, sources {srcs}')


def run_at(test, name, rate, rep):
    tag = f'main_{test}_{name}_r{rate:g}_{rep}'
    prev = done(tag)
    if prev:
        return dict(prev, pass_=prev['pass'] == 'True', limit=prev['limit'])
    row, _ = attempt(lambda: run_one('main', test, name, rate, sources(test), tag, rep))
    append(row)
    time.sleep(2)
    return dict(row, pass_=row['pass'])


def stops(rows):
    return all(not r['pass_'] for r in rows) or any('GEN' in str(r['limit']) for r in rows)


def gen_bound(rows):
    """Generator-bound only if the generator fell short and the DUT lost nothing in any run at the rate (no TX, no
    RX): a run that fails TX+RX+GEN is a DUT limit too and gets the refine (fixed 2026-11-14, trace swsq2x2 at 60)."""
    lim = [set(str(r['limit']).split('+')) - {''} for r in rows]
    return any('GEN' in x for x in lim) and not any(x & {'TX', 'RX'} for x in lim)


def main_block(test, step=4, cap=100):
    start = TESTS[test]['start']
    res = {name: {} for name in start}
    active, first_fail, down = list(start), {}, []
    rate = min(start.values())
    while active and rate <= cap:
        now = [x for x in active if rate >= start[x]]
        for rep in (1, 2):
            for name in now:
                res[name].setdefault(rate, []).append(run_at(test, name, rate, rep))
        for name in now:
            if stops(res[name][rate]):
                gen = gen_bound(res[name][rate])
                log(f'{test} {name}: stops at {rate:g} Mpps '
                    f'({", ".join(str(r["limit"]) or "pass" for r in res[name][rate])}){" - generator-bound" if gen else ""}')
                if not gen:
                    first_fail[name] = rate
                if rate == start[name] and not gen:
                    down.append(name)
                active.remove(name)
        rate += step
    for name in active:
        log(f'{test} {name}: lossless up to the cap {cap} Mpps')
    # A case that failed both runs at its start steps down by 4 until both pass.
    for name in down:
        x = start[name] - step
        while x > 0:
            res[name][x] = [run_at(test, name, x, rep) for rep in (1, 2)]
            if all(r['pass_'] for r in res[name][x]):
                break
            first_fail[name] = x
            x -= step
        log(f'{test} {name}: stepped down from {start[name]} to {x}')
    for name, fr in first_fail.items():
        x = fr - step // 2
        if x > 0 and x not in res[name]:
            res[name][x] = [run_at(test, name, x, rep) for rep in (1, 2)]
            log(f"{test} {name}: refine at {x:g} Mpps: {', '.join(str(r['limit']) or 'pass' for r in res[name][x])}")
    for name in start:
        both = [x for x, rr in res[name].items() if all(r['pass_'] for r in rr)]
        best = max(both) if both else None
        for x, rr in sorted(res[name].items()):
            if best is not None and x < best and any(not r['pass_'] for r in rr):
                r3 = run_at(test, name, x, 3)
                log(f"{test} {name}: isolated failure at {x:g} Mpps "
                    f"({', '.join(str(r['limit']) or 'pass' for r in rr)}), rerun {'passes' if r3['pass_'] else 'fails'}")
        log(f'{test} {name}: max lossless {best} Mpps')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('what', choices=['preflight', 'dry', 'smoke', 'main'])
    ap.add_argument('test', nargs='?', choices=list(TESTS))
    ap.add_argument('--fw-reset', action='store_true')
    a = ap.parse_args()
    os.makedirs(RAW, exist_ok=True)
    if a.what == 'preflight':
        sys.exit(1 if preflight() else 0)
    if a.what == 'dry':
        return dry()
    if a.what in ('smoke', 'main') and not a.test:
        raise SystemExit('which test')
    if preflight(a.test):
        raise SystemExit('preflight failed, nothing started')
    C.sqn['reset'] = a.fw_reset
    C.init_sqns()
    log(f"{a.what} {a.test or ''} start: SQN max {C.sqn['max'] and hex(C.sqn['max'])}, firmware reset "
        f"{'allowed (gated)' if a.fw_reset else 'not allowed'}")
    try:
        {'smoke': lambda: smoke(a.test), 'main': lambda: main_block(a.test)}[a.what]()
    except (C.Fatal, C.BlockStop) as e:
        log(f'STOP: {e}')
        raise SystemExit(2)


if __name__ == '__main__':
    main()
