#!/usr/bin/env python3
"""All designs compared, order first, then throughput (2026-11-25).

Question: at equal cores, which designs keep every connection's packet order (below the maximum and under overload),
and what does each carry without loss, with synthetic and with real work, on few heavy flows, on tunnels of many
connections and on the MAWI trace?

Cases (DUT danger51, MUSQ_BUILD=o3el, 1 packet per WQE, main lcore 18, the configuration of record of
docs/paper/method.md (a)):
  rss8     8 cores 14,16,20-30, plain RSS on the 5-tuple (--doca-mode none)                     plain UDP
  rssi8    the same 8 cores, RSS on the inner flows behind the NIC's decryption (esp_rss)         ESP
  dist7    the best distributor (--dist-self 32), master lcore 12 + 7 workers 14,16,20-28       plain UDP
  dist8    the same, master 12 + 8 workers 14,16,20-30 (behind the decryption on the trace)      plain / ESP
  musq2x4  2 mu_sq groups x 4 lanes, the elastic loop with recovery on (--elastic-start 4,4)     ESP
  swsq2x4  the same layout on the PMD's software-shared SQ, stride placement                      ESP
Requester (danger50): 8 lcores 2-16 (the trace: 14, 2-28), NIC ESP (--esp-encap hw) where the case takes ESP;
sources A and B (one SA each; A in group 0, B in group 1; on rss8 on different cores, chosen by `pick`).

Mixes:  H  2 heavy flows: per SA one connection (sport 1025 -> dport 12345, destination 2.2.2.2)
        T  2 tunnels: per SA 256 connections (sport 1025-1280)
        R  the MAWI trace over 2 SAs (split and pair of trace2sa-nat-2026-11-14), sizes fixed at 162 B on the wire
Works:  w0 none | w1 1 us fixed | wb bimodal 0/10 us at 5 % | we exponential, mean 1 us (H, T: the requester's
        --service-time, whole microseconds, DUT --work header) | nat | lb (H, T: --work header; R: --work fixed:0)

Load: per (mix, work) block, a step-up ladder per case from 0.6 x its expected maximum by about 8 % of it (snapped
to 0.1-4 Mpps), the cases interleaved, 2 runs a rate, until both runs at a rate fail (or the generator falls short);
a case that fails both at its start steps down; then 2 runs half a step below the first failing rate; one rerun of
an isolated failure; then the overload points 1.25 and 1.5 x the first failing rate, 2 runs each (order under
overload).
Verdict (steady 1 s windows at >= 98 % of the top offered rate, first and last dropped): nothing refused at TX,
nothing missed at RX, no NIC buffer discard (> 2 stray frames), offered >= 98 % of the target (else GEN). Order is
measured, not a gate: the requester's per-connection check (rows "Flow reorders", ...) on every matched response.

  ocmp.py plan | dry | preflight | pick | smoke | run [--until HH:MM] [--blocks H-w0,R-w0] [--fw-reset]
"""
import argparse
import csv
import json
import os
import re
import subprocess
import sys
import time
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RAW = os.path.join(ROOT, 'raw')
REPO = '/homes/ofekdg/musq-testapp'
TN = os.path.join(REPO, 'docs/results/trace-nat-2026-11-07/harness')
sys.path.insert(0, TN)
_argv, sys.argv = sys.argv, [sys.argv[0]]
import campaign as T  # noqa: E402  (trace-nat: C helpers, ssh mux)
sys.argv = _argv

C = T.C
C.ROOT = ROOT
C.RESETS = os.path.join(ROOT, 'fw-resets.log')
P = T.P
STATE = os.path.join(ROOT, 'state.json')
RUNS = os.path.join(ROOT, 'runs.csv')
LOG = os.path.join(ROOT, 'ocmp.log')
STRAY = 2
STRAY_PLAIN_NF = 10  # plain mode: stray frames reach the NF (agreed 2026-11-13); NAT and LB count them as misses
DST = '2.2.2.2'
NAT8 = os.path.join(REPO, 'docs/results/heavy1-nat-2026-11-13/nat-table.dst')
TN_DIR = os.path.join(REPO, 'docs/results/trace-nat-2026-11-07')
TPOP = os.path.join(TN_DIR, 'trace', 'mawi-20261001.dst')
TRC = '/dev/shm/musq-trace/mawi-20261001.trc'
T2SA = json.load(open(os.path.join(REPO, 'docs/results/trace2sa-nat-2026-11-14/state.json')))
REQ_MPRQ = ' --devargs mprq_en=1,rxqs_min_mprq=1'

APP = 'MUSQ_BUILD=o3el scripts/run.sh --stats-interval 1 --stats-csv {csv} --main-lcore 18 '
L8, L7 = '14,16,20,22,24,26,28,30', '14,16,20,22,24,26,28'
DUT_CPUS = [12, 14, 16, 18, 20, 22, 24, 26, 28, 30]
PROBE = f' --hash-probe 1.1.1.1+12:{DST}'
ELASTIC = (' --buckets 64 --elastic --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300 --esp-decap nic '
           '--sn-source mac --elastic-start 4,4')
RING = (f'--lcores {L8} --doca-mode esp_rr --musq-groups 2 --group-hash src --pkts-per-wqe 1 --rxd 1024 --txd 16384 '
        '--devargs mu_sq_comp_n=128')
RSS = '--musq-group 0 --pkts-per-wqe 1 --rxd 1024 --txd 4096 --rx-burst 64 --tx-burst 64'
DIST = ('--musq-group 0 --pkts-per-wqe 1 --rxd 1024 --txd 1024 --rx-burst 64 --tx-burst 64 --dist-chunk 32 '
        '--dist-self 32')
CASES = {
    'rss8': dict(design='rss', ready=8, groups=0, cores=8, workers=8,
                 plain=f'--lcores {L8} --doca-mode none {RSS}', esp=None,
                 label='RSS, 8 cores (plain UDP, RSS on the 5-tuple)'),
    'rssi8': dict(design='rss', ready=8, groups=0, cores=8, workers=8, plain=None,
                  esp=f'--lcores {L8} --doca-mode esp_rss {RSS} --esp-decap nic',
                  label='RSS on the inner flows behind the NIC decryption, 8 cores'),
    'dist7': dict(design='dist', ready=8, groups=0, cores=8, workers=7,
                  plain=f'--masters 12 --lcores {L7} --doca-mode none {DIST}', esp=None,
                  label='best distributor, 1 master + 7 workers (8 cores)'),
    'dist8': dict(design='dist', ready=9, groups=0, cores=9, workers=8,
                  plain=f'--masters 12 --lcores {L8} --doca-mode none {DIST}',
                  esp=f'--masters 12 --lcores {L8} --doca-mode esp_rr {DIST} --esp-decap nic',
                  label='best distributor, 1 master + 8 workers (9 cores)'),
    'musq2x4': dict(design='musq', ready=8, groups=2, cores=8, workers=8, plain=None,
                    esp=RING + ' --db-wqes 128' + PROBE + ELASTIC,
                    label='mu_sq, 2 groups x 4 lanes, elastic loop, recovery on'),
    'swsq2x4': dict(design='swsq', ready=8, groups=2, cores=8, workers=8, plain=None,
                    esp=RING + ' --sw-sq 4 --sw-sq-stride' + PROBE + ELASTIC,
                    label='software-shared SQ (stride), 2 x 4, elastic loop, recovery on'),
}
MIXES = {
    'H': dict(label='2 heavy flows (2 SAs, 1 connection each)', lcores=8, sports='1025'),
    'T': dict(label='2 tunnels (2 SAs x 256 connections)', lcores=8, sports='1025-1280'),
    'R': dict(label='MAWI trace over 2 SAs', lcores=14),
}
WORKS = {
    'w0': dict(svc='fixed:0', label='no work'),
    'nat': dict(nf='nat', label='NAT'),
    'lb': dict(nf='lb', label='LB (Maglev)'),
    'wb': dict(svc='bimodal:0/10000/5', label='bimodal 0/10 us, 5 % (mean 0.5 us)'),
    'we': dict(svc='exp:1000', label='exponential, mean 1 us (0.96 after rounding to us)'),
    'w1': dict(svc='fixed:1000', label='1 us fixed'),
}
# Expected maxima (Mpps): findings 38-43 (NAT, LB, trace), 47b and 51-60 (the elastic loop), the distributor's
# master wall (~34, F20, F34), the requester's ceilings (F41: 65 on the trace) and, for the us works, the cores' work
# time (8 cores at 1 us ~ 7.6, a heavy flow on RSS ~ 1 core). Only the start rates and steps depend on them.
E8 = dict(w0=64, nat=60, lb=60, wb=14.5, we=7.6, w1=7.6)
E2 = dict(w0=34, nat=32, lb=36, wb=3.6, we=1.9, w1=1.9)
ED = dict(w0=32, nat=28, lb=30, wb=13, we=7, w1=7)
EXPECT = {}
for _w in WORKS:
    EXPECT[('H', _w)] = dict(rss8=E2[_w], dist7=ED[_w], dist8=ED[_w] + (0.5 if _w in ('wb', 'we', 'w1') else 0),
                             musq2x4=E8[_w], swsq2x4=E8[_w] - (4 if _w in ('w0', 'nat', 'lb') else 0.3))
    EXPECT[('T', _w)] = dict(rss8=E8[_w], dist7=ED[_w], dist8=ED[_w] + (0.5 if _w in ('wb', 'we', 'w1') else 0),
                             musq2x4=E8[_w], swsq2x4=E8[_w] - (4 if _w in ('w0', 'nat', 'lb') else 0.3))
    if _w in ('w0', 'nat', 'lb'):
        EXPECT[('T', _w)]['rssi8'] = E8[_w] - 4
        EXPECT[('R', _w)] = dict(rssi8=52, dist8=ED[_w], musq2x4=56, swsq2x4=52)
# The night's order: the blocks that bear on order and on mu_sq's claim first, so a short night loses the last.
BLOCKS = ['H-w0', 'R-w0', 'T-w0', 'H-nat', 'R-nat', 'T-nat', 'H-lb', 'R-lb', 'T-lb', 'H-wb', 'T-wb', 'H-we', 'T-we',
          'H-w1', 'T-w1']
CASE_ORDER = ['musq2x4', 'swsq2x4', 'dist7', 'dist8', 'rss8', 'rssi8']
STEPS = (0.1, 0.2, 0.25, 0.5, 1, 2, 4)
REQ = (f'cd {REPO} && scripts/run.sh --role requester --lcores {{lcores}} --doca-mode none --musq-group 0 {{traffic}} '
       '--rxd 8192 --rx-burst 512 --tx-burst 512 --warmup 1 --duration 7 --rps {rps}')
REQ_ROWS = ('Req sent', 'Resp matched', 'Resp unmatched', 'Req lost', 'Non-response RX', 'RX missed', 'Flow reorders',
            'Flow reorders >= 3', 'Flow max back', 'Flow gap pkts')
RTT_ROWS = {'p50 us': 'rtt_p50', 'p99 us': 'rtt_p99', 'p99.9 us': 'rtt_p999', 'Max us': 'rtt_max'}
DUT_ROWS = {'Ring retries': 'ring_retries', 'SN gap slots': 'sn_gap_slots', 'SN guard trips': 'sn_guard_trips',
            'SN guard slots': 'sn_guard_slots', 'SN late dropped': 'sn_late_dropped', 'SN skip short': 'sn_skip_short',
            'SN shared-ring trips': 'sn_shared_trips', 'SN other-SA packets': 'sn_other_sa',
            'SN foreign dropped': 'sn_foreign', 'SN idle pad slots': 'sn_idle_pad'}
COLS = (['time', 'block', 'mix', 'work', 'case', 'design', 'form', 'sources', 'target_mpps', 'phase', 'rep', 'tag',
         'pass', 'limit', 'whole_run_limit', 'steady_windows', 'steady_rx_missed', 'steady_refused',
         'steady_nic_discards', 'offered_mpps', 'forwarded_mpps', 'tx_phy_mpps', 'steady_nic_tx_mpps',
         'refused_whole_run', 'rx_lost_whole_run', 'stranded', 'cpu_avg', 'cpu_max', 'cyc_per_pkt', 'work_cyc_per_pkt',
         'cpu_per_core', 'rx_per_core_mpps', 'tx_per_core_mpps', 'final_rx_per_core', 'busiest_core_share',
         'group_shares', 'lane_shares', 'placement_ok', 'nf_miss', 'nf_ns', 'decap_root', 'decap_ok', 'bad_syndrome',
         'nic_rx', 'nic_tx', 'req_sent', 'resp_matched', 'matched_pct', 'req_lost', 'req_rx_missed', 'non_response',
         'flow_reorders', 'flow_reorders3', 'flow_max_back', 'flow_gaps', 'flow_reorder_ppm']
        + list(RTT_ROWS.values()) + list(DUT_ROWS.values()))


def log(msg):
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with open(LOG, 'a') as f:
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


# ── what runs ──────────────────────────────────────────────────────────────

def cases_of(mix, work):
    return [n for n in CASE_ORDER if n in EXPECT.get((mix, work), {})]


def form(name, mix):
    c = CASES[name]
    if mix == 'R':
        return 'esp'
    return 'plain' if c['plain'] else 'esp'


def pair(mix):
    if mix == 'R':
        return list(T2SA['pair'])
    return state().get('pair') or ['1.1.1.1', '1.1.1.2']


def dut_cmd(name, mix, work, csvp):
    c = CASES[name]
    w = WORKS[work]
    pop = TPOP if mix == 'R' else NAT8
    wk = ' --work fixed:0' if mix == 'R' else ' --work header'
    nf = f" --nf {w['nf']} --nf-pop-file {pop}" if 'nf' in w else ''
    return APP.format(csv=csvp) + c[form(name, mix)] + nf + wk


def lcores(mix):
    return ','.join(str(2 + 2 * i) for i in range(MIXES[mix]['lcores']))


def traffic(name, mix, work, srcs=None):
    a, b = srcs or pair(mix)
    if mix == 'R':
        ips = ','.join(a if x == 'A' else b for x in T2SA['split'])
        return (f'--traffic esp --esp-encap hw --esp-sa lcore --src-ips {ips} --frame-size 162 --tx-trace {TRC} '
                '--trace-sizes fixed')
    m = MIXES[mix]
    svc = f" --service-time {WORKS[work]['svc']}" if 'svc' in WORKS[work] else ''
    if form(name, mix) == 'plain':
        per = m['lcores'] // 2
        ips = ','.join([a] * per + [b] * per)
        return (f"--traffic udp --rx-steer rss --src-ips {ips} --frame-size 128 --dst-ip {DST} --sport {m['sports']} "
                f'--dport 12345' + svc)
    return (f"--traffic esp --esp-encap hw --src-ips {a},{b} --frame-size 162 --dst-ip {DST} --sport {m['sports']} "
            f'--dport 12345 --rx-steer rss' + REQ_MPRQ + svc)


def req_cmd(name, mix, work, rate, srcs=None):
    return REQ.format(lcores=lcores(mix), traffic=traffic(name, mix, work, srcs),
                      rps=round(rate * 1e6 / MIXES[mix]['lcores']))


def step_of(expect):
    return max([s for s in STEPS if s <= 0.08 * expect] or [STEPS[0]])


def snap(x, step):
    return round(round(x / step) * step, 2)


def start_of(expect):
    st = step_of(expect)
    return max(st, round((0.6 * expect) // st * st, 2))


# ── parsing ────────────────────────────────────────────────────────────────

def cells_int(row):
    return [int(m[1].replace(',', '')) for m in (re.match(r'\s*([\d,]+)', c) for c in row.split('|')[1:]) if m]


def req_parse(text):
    lines = text.splitlines()
    out = {}
    for name in REQ_ROWS:
        rr = [ln for ln in lines if '|' in ln and ln.split('|')[0].strip() == name]
        if rr:
            vals = cells_int(rr[-1])
            out[name] = max(vals, default=0) if name == 'Flow max back' else sum(vals)
    starts = [i for i, ln in enumerate(lines) if ln.startswith('=== RTT since measurement start')]
    if starts:
        for ln in lines[starts[-1]:starts[-1] + 16]:
            cells = [c.strip() for c in ln.split('|')]
            if cells and cells[0] in RTT_ROWS and len(cells) > 1:
                out[RTT_ROWS[cells[0]]] = None if cells[1] == '-' else float(cells[1].replace(',', ''))
    return out


def dut_parse(text):
    lines = text.splitlines()
    out = {}
    for name, key in DUT_ROWS.items():
        rr = [ln for ln in lines if '|' in ln and ln.split('|')[0].strip() == name]
        out[key] = sum(cells_int(rr[-1])) if rr else ''
    return out


def nf_ns(text):
    m = re.findall(r'NF packets \d+, misses \d+, ([\d.]+) ns/pkt', text)
    return float(m[-1]) if m else 0.0


def probe_groups(text):
    return {ip: int(g) for ip, g in re.findall(r'hash probe: (\S+) -> \S+ lands in group (\d+)', text)}


def steady(csv_path):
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
    disc = sum(win[w].get(('summary', 'port0', 'nic_discards'), 0) for w in plat)
    return dict(steady_windows=len(plat), steady_rx_missed=missed, steady_refused=refused, steady_nic_discards=disc)


def placement(c, rxc, mix):
    """H: rss8's two busiest cores 50 +- 3 % each; T: rss8/rssi8's busiest core <= 20 %; the trace: recorded only.
    Groups 50 +- 3 % (H, T, R) and every lane of a group 25 +- 2 %. The distributor: one RX queue (none)."""
    allrx = sum(rxc) or 1
    if c['design'] == 'dist':
        return '', '', True
    if not c['groups']:
        sh = sorted((x / allrx for x in rxc), reverse=True)
        ok = (abs(sh[0] - 0.5) <= 0.03 and abs(sh[1] - 0.5) <= 0.03) if mix == 'H' else sh[0] <= 0.2 if mix == 'T' \
            else True
        return '', '/'.join(f'{x:.3f}' for x in sh[:3]), ok
    per = len(rxc) // c['groups']
    g = [rxc[i * per:(i + 1) * per] for i in range(c['groups'])]
    gs = [sum(x) / allrx for x in g]
    lanes = [[x / (sum(gg) or 1) for x in gg] for gg in g]
    ok = all(abs(x - 0.5) <= 0.03 for x in gs) and all(abs(x - 1 / per) <= 0.02 for ll in lanes for x in ll)
    return ('/'.join(f'{x:.3f}' for x in gs), ' | '.join('/'.join(f'{x:.3f}' for x in ll) for ll in lanes), ok)


# ── one run ────────────────────────────────────────────────────────────────

DEADLINE = [None]


def run_one(block, mix, work, name, rate, tag, phase='main', rep=1, srcs=None):
    if DEADLINE[0] and time.time() > DEADLINE[0]:
        raise C.Deadline('deadline reached')
    c = CASES[name]
    srcs = srcs or pair(mix)
    dlog, qlog, csvp = (os.path.join(RAW, f'{p}_{tag}.{e}') for p, e in (('dut', 'log'), ('req', 'log'), ('dut', 'csv')))
    C.sh(f'sudo -n rm -f {csvp}')
    who = C.busy_hosts()
    if who:
        raise C.Fatal('another instance is running, not starting: ' + who)
    C.sqn_guard({'G': max(1, c['groups'])})
    if not C.fw_healthy():
        raise C.FwError(f'the NIC firmware is in error before {tag}')
    with open(dlog, 'w') as f:
        dut = subprocess.Popen(dut_cmd(name, mix, work, csvp), shell=True, cwd=REPO, stdin=subprocess.DEVNULL,
                               stdout=f, stderr=subprocess.STDOUT)
    try:
        t = time.time()
        while open(dlog, errors='replace').read().count('entering main loop') < c['ready']:
            if dut.poll() is not None or time.time() - t > 180:
                if not C.fw_healthy():
                    raise C.FwError(f'{tag}: DUT not ready and the NIC firmware in error, see {dlog}')
                raise C.BlockStop(f'{tag}: DUT not ready, see {dlog}')
            time.sleep(0.2)
        C.note_sqns(dlog)
        time.sleep(1)
        s0d, _ = C.eth_both()
        with open(qlog, 'w') as f:
            reqp = subprocess.Popen(['ssh', '-o', 'BatchMode=yes'] + T.SSH_MUX +
                                    [C.REQ, req_cmd(name, mix, work, rate, srcs)],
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
        s1d, _ = C.eth_both()
    finally:
        C.stop(dut)
    if not C.fw_healthy():
        raise C.FwError(f'the NIC firmware went into error during {tag}')
    r = C.parse_app(csvp)
    fin = C.final_totals(csvp)
    tot = lambda k: sum(fin['core'][i].get(k, 0) for i in fin['ids'])  # noqa: E731
    dtext = open(dlog, errors='replace').read()
    q = req_parse(open(qlog, errors='replace').read())
    cnt = P.counters(dtext)
    rxc = [fin['core'][i].get('rx_packets', 0) for i in fin['ids']]
    # The distributor: the master (lcore 12) owns the NIC queues and counts the port's packets; each worker counts
    # again the packets it processed (fixed 2026-11-25 in the smoke, which had seen RX and TX twice).
    port = ['lcore12'] if c['design'] == 'dist' else fin['ids']
    work_rx = [fin['core'][i].get('rx_packets', 0) for i in fin['ids'] if i not in port] if c['design'] == 'dist' \
        else rxc
    allrx = sum(work_rx) or 1
    gshares, lshares, place_ok = placement(c, rxc, mix)
    nic_rx = s1d['rx_packets_phy'] - s0d['rx_packets_phy']
    nic_tx = s1d['tx_packets_phy'] - s0d['tx_packets_phy']
    esp = form(name, mix) == 'esp'
    decap_root = cnt.get('esp_decap_root', 0)
    port_rx = sum(fin['core'][i].get('rx_packets', 0) for i in port)
    stranded = sum(fin['core'][i].get('tx_packets', 0) for i in port) - fin['phy_tx']
    rx_lost = (min(nic_rx, decap_root) if esp else nic_rx) - port_rx
    st = steady(csvp)
    fails = []
    if st['steady_refused']:
        fails.append('TX')
    if st['steady_rx_missed'] or st['steady_nic_discards'] > STRAY:
        fails.append('RX')
    if r['offered_mpps'] < 0.98 * rate:
        fails.append('GEN')
    whole = []
    if r['refused_whole_run']:
        whole.append('TX')
    if rx_lost > STRAY:
        whole.append('RX')
    if (abs(stranded) if esp else stranded) > STRAY:
        whole.append('DROP')
    matched = q.get('Resp matched', 0)
    row = dict(time=time.strftime('%F %T'), block=block, mix=mix, work=work, case=name, design=c['design'],
               form=form(name, mix), sources=','.join(srcs), target_mpps=rate, phase=phase, rep=rep, tag=tag,
               pass_=not fails, limit='+'.join(fails), whole_run_limit='+'.join(whole), **st,
               offered_mpps=r['offered_mpps'], forwarded_mpps=r['forwarded_mpps'], tx_phy_mpps=r['tx_phy_mpps'],
               steady_nic_tx_mpps=(b['tx_packets_phy'] - a['tx_packets_phy']) / (b['t'] - a['t']) / 1e6,
               refused_whole_run=r['refused_whole_run'], rx_lost_whole_run=rx_lost, stranded=stranded,
               cpu_avg=r['cpu_avg'], cpu_max=r['cpu_max'], cyc_per_pkt=r['cyc_per_pkt'],
               work_cyc_per_pkt=r['work_cyc_per_pkt'], cpu_per_core=r['cpu_per_core'],
               rx_per_core_mpps=r['rx_per_core_mpps'], tx_per_core_mpps=r['tx_per_core_mpps'],
               final_rx_per_core='/'.join(map(str, rxc)), busiest_core_share=max(work_rx) / allrx, group_shares=gshares,
               lane_shares=lshares, placement_ok=place_ok, nf_miss=tot('nf_miss'), nf_ns=nf_ns(dtext),
               decap_root=decap_root, decap_ok=cnt.get('esp_decap_ok', 0),
               bad_syndrome=decap_root - cnt.get('esp_decap_ok', 0), nic_rx=nic_rx, nic_tx=nic_tx,
               req_sent=q.get('Req sent', 0), resp_matched=matched,
               matched_pct=100.0 * matched / q['Req sent'] if q.get('Req sent') else 0, req_lost=q.get('Req lost', 0),
               req_rx_missed=q.get('RX missed', 0), non_response=q.get('Non-response RX', 0),
               flow_reorders=q.get('Flow reorders', 0), flow_reorders3=q.get('Flow reorders >= 3', 0),
               flow_max_back=q.get('Flow max back', 0), flow_gaps=q.get('Flow gap pkts', 0),
               flow_reorder_ppm=1e6 * q.get('Flow reorders', 0) / matched if matched else 0,
               **{k: q.get(k) for k in RTT_ROWS.values()}, **dut_parse(dtext))
    row['pass'] = row.pop('pass_')
    log(f"{block:6s} {name:8s} {rate:6.2f} #{rep} {phase:5s} -> {'PASS' if not fails else 'FAIL ' + row['limit']:10s} "
        f"whole-run {'+'.join(whole) or '-':8s} off {r['offered_mpps']:6.2f} fwd {r['forwarded_mpps']:6.2f} "
        f"| refused {r['refused_whole_run']} rxlost {rx_lost} stranded {stranded} | cpu {r['cpu_per_core']} "
        f"| busiest {row['busiest_core_share']:.3f}{', groups ' + gshares + ', lanes ' + lshares if gshares else ''}"
        f"{'' if place_ok else ', PLACEMENT OFF'} | matched {row['matched_pct']:.1f} % | reorders "
        f"{row['flow_reorders']} (>=3 {row['flow_reorders3']}, back {row['flow_max_back']}) | p99 {row['rtt_p99']} us")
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


# ── checks ─────────────────────────────────────────────────────────────────

def preflight():
    probs = C.host_problems(None, 'danger51', DUT_CPUS, True)
    probs += C.host_problems(C.REQ, 'danger50', [2 + 2 * i for i in range(14)], False)
    if C.on(C.REQ, f'test -s {TRC[:-4]}.json').returncode:
        probs.append(f'danger50: {TRC} not built yet (trace2sa-nat-2026-11-14/harness/trace2sa.py prep)')
    who = C.busy_hosts()
    if who:
        probs.append('running: ' + who.replace('\n', ' | '))
    for b in ('build-ppw1-o3el', 'build-nodoca-ppw1-o3el'):
        if 'no work to do' not in C.on(None, f'ninja -C {REPO}/{b} -n').stdout:
            probs.append(f'danger51: {b} is stale')
    sdk = '/homes/ofekdg/dpdk-eval/build-prom-o3el-ppw1/doca_pipelines_sdk/libdoca_pipelines_meta_rr.a.p'
    newer = C.on(None, f'find {sdk} -newer {REPO}/build-ppw1-o3el/musq-testapp -name "*.o" | head -1').stdout.strip()
    if newer:
        probs.append(f'build-ppw1-o3el is older than the pipelines SDK ({newer})')
    for b in ('build-esphw', 'build-nodoca'):
        if 'no work to do' not in C.on(C.REQ, f'ninja -C {REPO}/{b} -n').stdout:
            probs.append(f'danger50: {b} is stale')
    digest = f'cd {REPO} && LC_ALL=C sh -c "cat src/* scripts/run.sh" | md5sum'
    if C.on(None, digest).stdout != C.on(C.REQ, digest).stdout:
        probs.append('danger50 has other sources than danger51')
    if not C.fw_healthy():
        probs.append('the NIC firmware is in error')
    for p in probs:
        log('preflight: ' + p)
    if not probs:
        log('preflight: both hosts ready')
    return probs


def trace_check():
    """The rebuilt trace against the 11-07 statistics and destination list (as trace2sa.py prep)."""
    out = TRC[:-4]
    want = json.load(open(os.path.join(TN_DIR, 'trace', 'mawi-20261001.json')))
    got = json.loads(C.on(C.REQ, f'cat {out}.json').stdout or '{}')
    keys = ('read', 'kept', 'flows', 'destinations')
    if any(got.get(k) != want.get(k) for k in keys):
        raise C.Fatal(f'the rebuilt trace differs from 11-07: {[(k, got.get(k), want.get(k)) for k in keys]}')
    if C.on(C.REQ, f'md5sum < {out}.dst').stdout.split()[0] != C.on(None, f'md5sum < {TPOP}').stdout.split()[0]:
        raise C.Fatal('the rebuilt destination list differs from the NAT table in the repo')
    log(f'trace: matches 11-07 ({", ".join(f"{k} {got[k]}" for k in keys)})')


def dry():
    srcs = ['1.1.1.1', '1.1.1.2']
    for mix in MIXES:
        for work in WORKS:
            for name in cases_of(mix, work):
                if work not in ('w0', 'nat') and mix != 'H':
                    continue  # the other forms differ only in --service-time
                d = C.on(None, f'cd {REPO} && {dut_cmd(name, mix, work, "/dev/null")} --dry-run')
                q = C.on(C.REQ, req_cmd(name, mix, work, 30, srcs) + ' --dry-run')
                for who, cmd, res in (('DUT', dut_cmd(name, mix, work, '<csv>'), d),
                                      ('requester', req_cmd(name, mix, work, 30, srcs), q)):
                    print(f'===== {mix}-{work} {name} {who}: rc {res.returncode}\n$ {cmd}')
                    print((res.stdout + res.stderr).strip()[-1500:])


def plan(per_run=16.0):
    total = 0
    for blk in BLOCKS:
        mix, work = blk.split('-')
        parts = []
        for name in cases_of(mix, work):
            e = EXPECT[(mix, work)][name]
            st, s0 = step_of(e), start_of(e)
            n = 2 * (int(round((1.05 * e - s0) / st)) + 2) + 2 + 4  # ladder to just past e, refine, 2 overload points
            total += n
            parts.append(f'{name} {s0:g}+{st:g} (~{e:g}, ~{n} runs)')
        print(f"{blk:6s} {MIXES[mix]['label']}, {WORKS[work]['label']}: " + '; '.join(parts))
    print(f'about {total} runs, {total * per_run / 3600:.1f} h at {per_run:.0f} s a run (+ pick, smoke, resets)')
    return total


# ── pick, smoke ────────────────────────────────────────────────────────────

def pick():
    """A and B for the synthetic mixes: A = 1.1.1.1 (group 0); B = the first address of group 1 (the elastic layout's
    hash, read from one musq2x4 start with the probe) that rss8 puts on another core than A (plain, sport 1025)."""
    row, dtext = attempt(lambda: run_one('pick', 'H', 'w0', 'musq2x4', 3.0, 'pick_groups', 'pick'))
    append(row)
    grp = probe_groups(dtext)
    a = '1.1.1.1'
    if grp.get(a) != 0:
        raise C.BlockStop(f'pick: {a} is in group {grp.get(a)}, not 0 ({grp})')

    def core(ip):
        r, _ = attempt(lambda: run_one('pick', 'H', 'w0', 'rss8', 3.0, f'pick_rss_{ip}', 'pick', srcs=[ip, ip]))
        append(r)
        rx = [int(x) for x in r['final_rx_per_core'].split('/')]
        return max(range(len(rx)), key=lambda i: rx[i]) if max(rx) / (sum(rx) or 1) > 0.95 else None

    ca = core(a)
    cores = {a: ca}
    for ip in sorted((x for x, g in grp.items() if g == 1), key=lambda x: int(x.split('.')[-1])):
        cores[ip] = core(ip)
        if cores[ip] is not None and cores[ip] != ca:
            set_state(pair=[a, ip], groups=grp, rss8_cores=cores)
            log(f'pick: A {a} (group 0, rss8 core {ca}), B {ip} (group 1, rss8 core {cores[ip]}); groups {grp}')
            return
    raise C.BlockStop(f'pick: no group-1 address on another rss8 core than {a}: {cores}')


SMOKE = [('H', 'w0'), ('T', 'w0'), ('R', 'w0'), ('H', 'nat'), ('H', 'lb'), ('R', 'nat'), ('R', 'lb'), ('H', 'wb')]


def check(row, name, mix, work):
    c = CASES[name]
    bad = []
    esp = row['form'] == 'esp'
    if esp and (row['decap_root'] == 0 or row['bad_syndrome']):
        bad.append(f"decap root {row['decap_root']} ok {row['decap_ok']}")
    if row['nf_miss'] > (0 if esp else STRAY_PLAIN_NF):
        bad.append(f"NF misses {row['nf_miss']}")
    if not row['pass'] or row['whole_run_limit']:
        bad.append(f"lossless failed: steady {row['limit'] or '-'}, whole run {row['whole_run_limit'] or '-'}")
    if row['req_sent'] == 0 or row['req_sent'] - row['resp_matched'] > max(2000, row['req_sent'] // 10000):
        bad.append(f"requester sent {row['req_sent']} matched {row['resp_matched']}")
    if not row['placement_ok']:
        bad.append(f"placement: rx/core {row['final_rx_per_core']} (groups {row['group_shares']}, lanes "
                   f"{row['lane_shares']})")
    if c['design'] == 'dist' and row['ring_retries']:
        bad.append(f"ring retries {row['ring_retries']}")
    if work == 'wb' and not row['work_cyc_per_pkt']:
        bad.append('no work cycles counted')
    if bad:
        raise C.BlockStop(f'smoke {mix}-{work} {name}: ' + '; '.join(bad))
    log(f"smoke {mix}-{work} {name}: OK, decap {row['decap_ok']}/{row['decap_root']}, NF {row['nf_ns']:.1f} ns "
        f"misses {row['nf_miss']}, matched {row['resp_matched']} of {row['req_sent']}, rx/core {row['final_rx_per_core']}"
        f", work {row['work_cyc_per_pkt']:.0f} cyc/pkt, reorders {row['flow_reorders']}")


def smoke(mixes='HTR'):
    if not state().get('pair'):
        raise C.Fatal('run pick first')
    if 'R' in mixes:
        trace_check()
    for mix, work in SMOKE:
        if mix not in mixes:
            continue
        rate = min(3.0, 0.5 * min(EXPECT[(mix, work)].values()))  # H-wb: rss8's two cores carry ~3.6
        for name in cases_of(mix, work):
            tag = f'smoke_{mix}_{work}_{name}'
            prev = done(tag)
            if prev and prev['pass'] == 'True' and not prev['whole_run_limit']:
                continue
            row, _ = attempt(lambda: run_one('smoke', mix, work, name, rate, tag, 'smoke'))
            append(row)
            check(row, name, mix, work)
    log('smoke done')


# ── the schedule ───────────────────────────────────────────────────────────

def run_at(blk, name, rate, rep, phase):
    mix, work = blk.split('-')
    tag = f'{blk}_{name}_r{rate:g}_{rep}'
    prev = done(tag)
    if prev:
        return dict(prev, pass_=prev['pass'] == 'True')
    row, _ = attempt(lambda: run_one(blk, mix, work, name, rate, tag, phase, rep))
    append(row)
    time.sleep(1)
    return dict(row, pass_=row['pass'])


def stops(rows):
    return all(not r['pass_'] for r in rows) or any('GEN' in str(r['limit']) for r in rows)


def gen_bound(rows):
    """Generator-bound only if the generator fell short and the DUT lost nothing in any run at the rate."""
    lim = [set(str(r['limit']).split('+')) - {''} for r in rows]
    return any('GEN' in x for x in lim) and not any(x & {'TX', 'RX'} for x in lim)


def block(blk, cap=100):
    mix, work = blk.split('-')
    names = cases_of(mix, work)
    exp = EXPECT[(mix, work)]
    step = {n: step_of(exp[n]) for n in names}
    start = {n: start_of(exp[n]) for n in names}
    res = {n: {} for n in names}
    first_fail, gen, down = {}, set(), []
    active, i = list(names), 0
    log(f"block {blk}: {MIXES[mix]['label']}, {WORKS[work]['label']}; " +
        ', '.join(f'{n} from {start[n]:g} by {step[n]:g}' for n in names))
    while active:
        rates = {n: round(start[n] + i * step[n], 2) for n in active}
        for rep in (1, 2):
            for n in active:
                if rates[n] <= cap:
                    res[n].setdefault(rates[n], []).append(run_at(blk, n, rates[n], rep, 'main'))
        for n in list(active):
            x = rates[n]
            if x > cap:
                log(f'{blk} {n}: lossless up to the cap {cap} Mpps')
                active.remove(n)
            elif stops(res[n][x]):
                g = gen_bound(res[n][x])
                log(f'{blk} {n}: stops at {x:g} Mpps ({", ".join(str(r["limit"]) or "pass" for r in res[n][x])})'
                    f'{" - generator-bound" if g else ""}')
                if g:
                    gen.add(n)
                else:
                    first_fail[n] = x
                    if i == 0:
                        down.append(n)
                active.remove(n)
        i += 1
    for n in down:
        x = round(start[n] - step[n], 2)
        while x > 0:
            res[n][x] = [run_at(blk, n, x, rep, 'down') for rep in (1, 2)]
            if all(r['pass_'] for r in res[n][x]):
                break
            first_fail[n] = x
            x = round(x - step[n], 2)
        log(f'{blk} {n}: stepped down from {start[n]:g} to {x:g}')
    for n, fr in first_fail.items():
        x = round(fr - step[n] / 2, 2)
        if x > 0 and x not in res[n]:
            res[n][x] = [run_at(blk, n, x, rep, 'refine') for rep in (1, 2)]
            log(f"{blk} {n}: refine at {x:g}: {', '.join(str(r['limit']) or 'pass' for r in res[n][x])}")
    best = {}
    for n in names:
        both = [x for x, rr in res[n].items() if all(r['pass_'] for r in rr)]
        best[n] = max(both) if both else None
        for x, rr in sorted(res[n].items()):
            if best[n] is not None and x < best[n] and any(not r['pass_'] for r in rr) and len(rr) == 2:
                r3 = run_at(blk, n, x, 3, 'rerun')
                rr.append(r3)
                log(f"{blk} {n}: isolated failure at {x:g} ({', '.join(str(r['limit']) or 'pass' for r in rr[:2])}),"
                    f" rerun {'passes' if r3['pass_'] else 'fails'}")
    for n, fr in first_fail.items():
        for k in (1.25, 1.5):
            x = snap(k * fr, step[n])
            if x in res[n]:
                continue
            res[n][x] = [run_at(blk, n, x, rep, 'over') for rep in (1, 2)]
            if gen_bound(res[n][x]) or all('GEN' in str(r['limit']) for r in res[n][x]):
                log(f'{blk} {n}: overload {x:g} is beyond the generator, no higher point')
                break
    for n in names:
        log(f"{blk} {n}: max lossless {best[n]} Mpps{' (generator-bound above)' if n in gen else ''}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('what', choices=['plan', 'dry', 'preflight', 'pick', 'smoke', 'run'])
    ap.add_argument('--blocks', default=','.join(BLOCKS))
    ap.add_argument('--until', help='HH:MM (next occurrence): no run starts after it')
    ap.add_argument('--fw-reset', action='store_true')
    ap.add_argument('--mixes', default='HTR', help='smoke: the mixes to smoke (R needs the trace)')
    a = ap.parse_args()
    os.makedirs(RAW, exist_ok=True)
    if a.what == 'plan':
        return plan()
    if a.what == 'dry':
        return dry()
    if a.what == 'preflight':
        sys.exit(1 if preflight() else 0)
    probs = preflight()
    if a.what == 'pick' or (a.what == 'smoke' and 'R' not in a.mixes):
        probs = [p for p in probs if 'not built yet' not in p]  # pick and the H/T smoke need no trace
    if probs:
        raise SystemExit('preflight failed, nothing started')
    if a.until:
        hh, mm = map(int, a.until.split(':'))
        now = time.time()
        lt = time.localtime(now)
        dl = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, hh, mm, 0, 0, 0, -1))
        DEADLINE[0] = dl if dl > now else dl + 86400
    C.sqn['reset'] = a.fw_reset
    C.init_sqns()
    log(f"{a.what} start: SQN max {C.sqn['max'] and hex(C.sqn['max'])}, firmware reset "
        f"{'allowed (gated)' if a.fw_reset else 'not allowed'}"
        f"{', no run after ' + time.strftime('%F %H:%M', time.localtime(DEADLINE[0])) if DEADLINE[0] else ''}")
    try:
        if a.what == 'pick':
            pick()
        elif a.what == 'smoke':
            smoke(a.mixes)
        else:
            for blk in a.blocks.split(','):
                try:
                    block(blk)
                except C.BlockStop as e:
                    log(f'BLOCK STOP {blk}: {e}')
                    raise
    except C.Deadline:
        log('STOP: the deadline is reached; the blocks not run are listed in the plan')
    except (C.Fatal, C.BlockStop) as e:
        log(f'STOP: {e}')
        raise SystemExit(2)


if __name__ == '__main__':
    main()
