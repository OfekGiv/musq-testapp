#!/usr/bin/env python3
"""Where is the ESP receive ceiling of 4 mu_sq rings? (2026-11-27)

Finding 63: 4 rings with 4 SAs (4 heavy flows, 128 B, 162 B ESP on the wire) forward at most 69.0-69.2 Mpps, with NIC
receive-buffer discards and cores 41-50 % busy, whatever the work; 2 SAs behind the same decryption carry >= 80 over
inner RSS (finding 61) and 4 rings without decryption 105 (finding 25). Each mu_sq case below takes one stage out of
the NIC's chain; rssi4 is RSS on the inner flows behind the decryption with the 4 SAs (also finding 63's RSS 4 on the
same ESP traffic).

Cases (DUT danger51, MUSQ_BUILD=o3el, 1 packet per WQE, 4 groups x 4 lanes on 0,2..30, main 31, all on 4 cores from
the start, no policy):
  mac    finding 63's musq4x4: decrypt + SN/SPI copy into the MAC + decap + hash + 64 buckets + SN round robin
  nosn   the same without --sn-recovery (no copy into the MAC; lanes place by fill count)
  keep   --esp-decap keep: decrypt, no decap pipe, no copy into the MAC (SN from the header, recovery on)
  none   --esp-decap none: no decryption at all (SN from the header of the encrypted packet, recovery on)
  rssi4  RSS on the inner flows over 4 cores 0,2,4,6 behind decrypt + decap (esp_rss); rssi16 replaces it if its
         smoke puts two flows on one core
Requester (danger50): finding 63's H4 lines: 8 lcores 2-16, sources 1.1.1.3/.7/.1/.2 (groups 0-3), one SA a
source, NIC-encrypted ESP, sport 1025 -> 12345, 2.2.2.2.
Works: w0 (no NF, --work fixed:0) for the mu_sq cases; lb (Maglev, --work header) for rssi4.

Load: per case a ladder 60, 64, 68 ... by 4 Mpps, 2 runs a rate, until both runs at a rate fail or the generator
falls short; 2 runs half a step below the first failing rate; one rerun of an isolated failure; no overload points.
Verdict: steady 1 s windows: nothing refused at TX, nothing missed at RX, no NIC buffer discard, no late drop (> 2
stray each), offered >= 98 % of the target (else GEN).

  ec.py plan | dry | preflight | smoke | run [--until HH:MM] [--blocks ...] [--fw-reset]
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
LOG = os.path.join(ROOT, 'ec.log')
STRAY = 2
STRAY_PLAIN_NF = 10  # plain mode: stray frames reach the NF (agreed 2026-11-13); NAT and LB count them as misses
DST = '2.2.2.2'
ESP = 34             # the ESP bytes the requester's NIC adds on the wire
NAT8 = os.path.join(REPO, 'docs/results/heavy1-nat-2026-11-13/nat-table.dst')
TN_DIR = os.path.join(REPO, 'docs/results/trace-nat-2026-11-07')
TPOP = os.path.join(TN_DIR, 'trace', 'mawi-20261001.dst')
TRC = '/dev/shm/musq-trace/mawi-20261001.trc'
SPLIT4 = 'CDAADBACCBDDBC'  # the 14 trace lcores (shares in trace2sa-nat-2026-11-14/state.json) over 4 SAs
REQ_MPRQ = ' --devargs mprq_en=1,rxqs_min_mprq=1'

APP = 'MUSQ_BUILD=o3el scripts/run.sh --stats-interval 1 --stats-csv {csv} --main-lcore {main} '
L16 = ','.join(str(c) for c in range(0, 32, 2))
L8 = '14,16,20,22,24,26,28,30'
DUT_CPUS = list(range(0, 32, 2)) + [31]
PROBE = f' --hash-probe 1.1.1.1+16:{DST}'
ELASTIC = (' --buckets 64 --elastic --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300 --esp-decap nic '
           '--sn-source mac')
RING = '--doca-mode esp_rr --group-hash src --pkts-per-wqe 1 --rxd 1024 --txd 16384 --devargs mu_sq_comp_n=128'
RSS = '--musq-group 0 --pkts-per-wqe 1 --rxd 1024 --txd 4096 --rx-burst 64 --tx-burst 64'
MU = f'--lcores {L16} --musq-groups 4 {RING} --db-wqes 128' + PROBE + ' --buckets 64 --elastic --elastic-start 4,4,4,4'
REC = ' --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300'
CASES = {
    'mac': dict(design='musq', ready=16, groups=4, main=31, plain=None, decap='nic',
                esp=MU + REC + ' --esp-decap nic --sn-source mac',
                label='mu_sq 4x4: decrypt + SN copy to the MAC + decap (finding 63)'),
    'nosn': dict(design='musq', ready=16, groups=4, main=31, plain=None, decap='nic', esp=MU + ' --esp-decap nic',
                 label='mu_sq 4x4: decrypt + decap, no SN copy (no recovery)'),
    'keep': dict(design='musq', ready=16, groups=4, main=31, plain=None, decap='keep',
                 esp=MU + REC + ' --esp-decap keep', label='mu_sq 4x4: decrypt only (no decap, no SN copy)'),
    'none': dict(design='musq', ready=16, groups=4, main=31, plain=None, decap='none',
                 esp=MU + REC + ' --esp-decap none', label='mu_sq 4x4: no decryption'),
    'rssi4': dict(design='rss', ready=4, groups=0, main=31, plain=None, decap='nic',
                  esp=f'--lcores 0,2,4,6 --doca-mode esp_rss {RSS} --esp-decap nic',
                  label='RSS on the inner flows, 4 cores, behind decrypt + decap'),
    'rssi16': dict(design='rss', ready=16, groups=0, main=31, plain=None, decap='nic',
                   esp=f'--lcores {L16} --doca-mode esp_rss {RSS} --esp-decap nic',
                   label='RSS on the inner flows, 16 cores, behind decrypt + decap'),
}
MIXES = {
    'H4': dict(label='4 heavy flows, 128 B', flows=4, frame=128, lcores=8,
               srcs=['1.1.1.3', '1.1.1.7', '1.1.1.1', '1.1.1.2']),
}
GROUP_OF = {4: {'1.1.1.3': 0, '1.1.1.7': 1, '1.1.1.1': 2, '1.1.1.2': 3}}
WORKS = {
    'w0': dict(label='no NF, no work'),
    'lb': dict(nf='lb', label='LB (Maglev)'),
}
EXPECT = {('H4', 'w0'): dict(mac=69, none=69, keep=69, nosn=69), ('H4', 'lb'): dict(rssi4=69)}
LADDER = (60, 4)     # start, step (Mpps) for every case
BLOCKS = ['H4-w0', 'H4-lb']
CASE_ORDER = ['mac', 'none', 'keep', 'nosn', 'rssi4']
REQ = (f'cd {REPO} && scripts/run.sh --role requester --lcores {{lcores}} --doca-mode none --musq-group 0 {{traffic}} '
       '--rxd 8192 --rx-burst 512 --tx-burst 512 --warmup 1 --duration 7 --rps {rps}')
REQ_ROWS = ('Req sent', 'Resp matched', 'Resp unmatched', 'Req lost', 'Non-response RX', 'RX missed', 'Flow reorders',
            'Flow reorders >= 3', 'Flow max back', 'Flow gap pkts')
RTT_ROWS = {'p50 us': 'rtt_p50', 'p99 us': 'rtt_p99', 'p99.9 us': 'rtt_p999', 'Max us': 'rtt_max'}
DUT_ROWS = {'Ring retries': 'ring_retries', 'SN gap slots': 'sn_gap_slots', 'SN guard trips': 'sn_guard_trips',
            'SN guard slots': 'sn_guard_slots', 'SN late dropped': 'sn_late_dropped', 'SN skip short': 'sn_skip_short',
            'SN shared-ring trips': 'sn_shared_trips', 'SN other-SA packets': 'sn_other_sa',
            'SN foreign dropped': 'sn_foreign', 'SN idle pad slots': 'sn_idle_pad'}
RE_END = re.compile(r'elastic: group (\d) at the end: (\d+) core\(s\)')
RE_POL = re.compile(r'elastic policy: ([\d.]+) s: group (\d) (.*?): (\d+) -> (\d+) cores')
RE_POL_ANY = re.compile(r'elastic policy: ([\d.]+) s: group (\d) ')
RE_ERR = re.compile(r'elastic: .*(step skipped|refused|not aligned|failed: [1-9])')
COLS = (['time', 'block', 'mix', 'work', 'case', 'design', 'form', 'sources', 'target_mpps', 'phase', 'rep', 'tag',
         'pass', 'limit', 'whole_run_limit', 'steady_windows', 'steady_rx_missed', 'steady_refused',
         'steady_nic_discards', 'steady_sn_late', 'offered_mpps', 'forwarded_mpps', 'tx_phy_mpps',
         'steady_nic_tx_mpps', 'refused_whole_run', 'rx_lost_whole_run', 'stranded', 'cpu_avg', 'cpu_max',
         'cyc_per_pkt', 'work_cyc_per_pkt', 'cpu_per_core', 'rx_per_core_mpps', 'tx_per_core_mpps',
         'final_rx_per_core', 'busiest_core_share', 'group_shares', 'core_shares', 'placement_ok', 'cores_end',
         'cores_used', 'pol_decisions', 'pol_steps', 'elastic_errors', 'nf_miss', 'nf_ns', 'decap_root', 'decap_ok',
         'bad_syndrome', 'nic_rx', 'nic_tx', 'req_sent', 'resp_matched', 'matched_pct', 'req_lost', 'req_rx_missed',
         'non_response', 'flow_reorders', 'flow_reorders3', 'flow_max_back', 'flow_gaps', 'flow_reorder_ppm']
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
    sub = state().get('rssi', 'rssi4')
    return [sub if n == 'rssi4' else n for n in CASE_ORDER if n in EXPECT.get((mix, work), {})]


def expect(mix, work, name):
    return EXPECT[(mix, work)]['rssi4' if name.startswith('rssi') else name]


def form(name, mix):
    c = CASES[name]
    if mix == 'R':
        return 'esp'
    return 'plain' if c['plain'] else 'esp'


def sources(mix):
    return list(MIXES[mix]['srcs'])


def dut_cmd(name, mix, work, csvp):
    c = CASES[name]
    w = WORKS[work]
    pop = TPOP if mix == 'R' else NAT8
    wk = ' --work header' if 'nf' in w else ' --work fixed:0'
    nf = f" --nf {w['nf']} --nf-pop-file {pop}" if 'nf' in w else ''
    return APP.format(csv=csvp, main=c['main']) + c[form(name, mix)] + nf + wk


def lcores(mix):
    return ','.join(str(2 + 2 * i) for i in range(MIXES[mix]['lcores']))


def traffic(name, mix, work, srcs=None):
    s = srcs or sources(mix)
    m = MIXES[mix]
    if mix == 'R':
        ips = ','.join(s['ABCD'.index(x)] for x in SPLIT4)
        return (f"--traffic esp --esp-encap hw --esp-sa lcore --src-ips {ips} --frame-size {m['frame'] + ESP} "
                f'--tx-trace {TRC} --trace-sizes fixed')
    if form(name, mix) == 'plain':
        per = m['lcores'] // len(s)
        ips = ','.join(ip for ip in s for _ in range(per))
        return (f"--traffic udp --rx-steer rss --src-ips {ips} --frame-size {m['frame']} --dst-ip {DST} --sport 1025 "
                '--dport 12345')
    return (f"--traffic esp --esp-encap hw --src-ips {','.join(s)} --frame-size {m['frame'] + ESP} --dst-ip {DST} "
            '--sport 1025 --dport 12345 --rx-steer rss' + REQ_MPRQ)


def req_cmd(name, mix, work, rate, srcs=None):
    return REQ.format(lcores=lcores(mix), traffic=traffic(name, mix, work, srcs),
                      rps=round(rate * 1e6 / MIXES[mix]['lcores']))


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


def elastic_parse(text):
    ends = {int(g): int(n) for g, n in RE_END.findall(text)}
    if not ends:  # without --sn-recovery the DUT prints only the summary line
        m = re.findall(r'cores per group at the end: ([\d,]+)', text)
        if m:
            ends = dict(enumerate(int(x) for x in m[-1].split(',')))
    cores_end = '/'.join(str(ends[g]) for g in sorted(ends)) if ends else ''
    steps = [f'g{g} {a}>{b}@{float(t):.2f}' for t, g, _, a, b in RE_POL.findall(text)]
    return dict(cores_end=cores_end, cores_used=sum(ends.values()) if ends else '',
                pol_decisions=len(RE_POL_ANY.findall(text)) if ends else '', pol_steps='; '.join(steps),
                elastic_errors=len(RE_ERR.findall(text)))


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
    late = sum(v for w in plat for (sc, _, m), v in win[w].items() if sc == 'core' and m == 'sn_late')
    return dict(steady_windows=len(plat), steady_rx_missed=missed, steady_refused=refused, steady_nic_discards=disc,
                steady_sn_late=late)


def placement(c, rxc, mix):
    """Heavy flows: rss16's n busiest cores 1/n +- 3 % each; the rings' n fed groups 1/n +- 3 % each and the other
    groups nothing. The trace: every group (or nothing checked for rssi16) 20-30 % (the SAs carry 23-27 %)."""
    allrx = sum(rxc) or 1
    n = MIXES[mix]['flows']
    if not c['groups']:
        sh = sorted((x / allrx for x in rxc), reverse=True)
        ok = True if mix == 'R' else all(abs(x - 1 / n) <= 0.03 for x in sh[:n])
        return '', '/'.join(f'{x:.3f}' for x in sh[:n + 1]), ok
    per = len(rxc) // c['groups']
    gs = [sum(rxc[i * per:(i + 1) * per]) / allrx for i in range(c['groups'])]
    if mix == 'R':
        ok = all(0.20 <= x <= 0.30 for x in gs)
    else:
        fed = sorted(gs, reverse=True)
        ok = all(abs(x - 1 / n) <= 0.03 for x in fed[:n]) and all(x <= 0.001 for x in fed[n:])
    return '/'.join(f'{x:.3f}' for x in gs), '', ok


# ── one run ────────────────────────────────────────────────────────────────

DEADLINE = [None]


def run_one(block, mix, work, name, rate, tag, phase='main', rep=1, srcs=None):
    if DEADLINE[0] and time.time() > DEADLINE[0]:
        raise C.Deadline('deadline reached')
    c = CASES[name]
    srcs = srcs or sources(mix)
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
    allrx = sum(rxc) or 1
    gshares, cshares, place_ok = placement(c, rxc, mix)
    nic_rx = s1d['rx_packets_phy'] - s0d['rx_packets_phy']
    nic_tx = s1d['tx_packets_phy'] - s0d['tx_packets_phy']
    esp = form(name, mix) == 'esp'
    decap_root = cnt.get('esp_decap_root', 0)
    port_rx = sum(rxc)
    stranded = sum(fin['core'][i].get('tx_packets', 0) for i in fin['ids']) - fin['phy_tx']
    rx_lost = (min(nic_rx, decap_root) if decap_root else nic_rx) - port_rx
    st = steady(csvp)
    dp = dut_parse(dtext)
    late = dp['sn_late_dropped'] or 0
    fails = []
    if st['steady_refused']:
        fails.append('TX')
    if st['steady_rx_missed'] or st['steady_nic_discards'] > STRAY:
        fails.append('RX')
    if st['steady_sn_late'] > STRAY:
        fails.append('LATE')
    if r['offered_mpps'] < 0.98 * rate:
        fails.append('GEN')
    whole = []
    if r['refused_whole_run']:
        whole.append('TX')
    if rx_lost > STRAY:
        whole.append('RX')
    if late > STRAY:
        whole.append('LATE')
    if (abs(stranded) if esp else stranded) > STRAY:
        whole.append('DROP')
    matched = q.get('Resp matched', 0)
    el = elastic_parse(dtext) if c['groups'] else {}
    row = dict(time=time.strftime('%F %T'), block=block, mix=mix, work=work, case=name, design=c['design'],
               form=form(name, mix), sources=','.join(srcs), target_mpps=rate, phase=phase, rep=rep, tag=tag,
               pass_=not fails, limit='+'.join(fails), whole_run_limit='+'.join(whole), **st,
               offered_mpps=r['offered_mpps'], forwarded_mpps=r['forwarded_mpps'], tx_phy_mpps=r['tx_phy_mpps'],
               steady_nic_tx_mpps=(b['tx_packets_phy'] - a['tx_packets_phy']) / (b['t'] - a['t']) / 1e6,
               refused_whole_run=r['refused_whole_run'], rx_lost_whole_run=rx_lost, stranded=stranded,
               cpu_avg=r['cpu_avg'], cpu_max=r['cpu_max'], cyc_per_pkt=r['cyc_per_pkt'],
               work_cyc_per_pkt=r['work_cyc_per_pkt'], cpu_per_core=r['cpu_per_core'],
               rx_per_core_mpps=r['rx_per_core_mpps'], tx_per_core_mpps=r['tx_per_core_mpps'],
               final_rx_per_core='/'.join(map(str, rxc)), busiest_core_share=max(rxc) / allrx, group_shares=gshares,
               core_shares=cshares, placement_ok=place_ok, **el, nf_miss=tot('nf_miss'), nf_ns=nf_ns(dtext),
               decap_root=decap_root, decap_ok=cnt.get('esp_decap_ok', 0),
               bad_syndrome=decap_root - cnt.get('esp_decap_ok', 0), nic_rx=nic_rx, nic_tx=nic_tx,
               req_sent=q.get('Req sent', 0), resp_matched=matched,
               matched_pct=100.0 * matched / q['Req sent'] if q.get('Req sent') else 0, req_lost=q.get('Req lost', 0),
               req_rx_missed=q.get('RX missed', 0), non_response=q.get('Non-response RX', 0),
               flow_reorders=q.get('Flow reorders', 0), flow_reorders3=q.get('Flow reorders >= 3', 0),
               flow_max_back=q.get('Flow max back', 0), flow_gaps=q.get('Flow gap pkts', 0),
               flow_reorder_ppm=1e6 * q.get('Flow reorders', 0) / matched if matched else 0,
               **{k: q.get(k) for k in RTT_ROWS.values()}, **dp)
    row['pass'] = row.pop('pass_')
    log(f"{block:7s} {name:8s} {rate:6.2f} #{rep} {phase:5s} -> {'PASS' if not fails else 'FAIL ' + row['limit']:10s} "
        f"whole-run {'+'.join(whole) or '-':8s} off {r['offered_mpps']:6.2f} fwd {r['forwarded_mpps']:6.2f} "
        f"| refused {r['refused_whole_run']} rxlost {rx_lost} late {late} (steady {st['steady_sn_late']}) stranded "
        f"{stranded} | cpu {r['cpu_per_core']} | busiest {row['busiest_core_share']:.3f}"
        f"{', groups ' + gshares if gshares else ', cores ' + cshares}"
        f"{', cores at the end ' + el['cores_end'] + ' (' + (el['pol_steps'] or 'no step') + ')' if el else ''}"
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
    """The trace in danger50's /dev/shm against the 11-07 statistics and destination list."""
    out = TRC[:-4]
    want = json.load(open(os.path.join(TN_DIR, 'trace', 'mawi-20261001.json')))
    got = json.loads(C.on(C.REQ, f'cat {out}.json').stdout or '{}')
    keys = ('read', 'kept', 'flows', 'destinations')
    if any(got.get(k) != want.get(k) for k in keys):
        raise C.Fatal(f'the trace differs from 11-07: {[(k, got.get(k), want.get(k)) for k in keys]}')
    if C.on(C.REQ, f'md5sum < {out}.dst').stdout.split()[0] != C.on(None, f'md5sum < {TPOP}').stdout.split()[0]:
        raise C.Fatal('the destination list differs from the NAT table in the repo')
    log(f'trace: matches 11-07 ({", ".join(f"{k} {got[k]}" for k in keys)})')


def dry():
    bad = 0
    for mix in MIXES:
        for work in WORKS:
            for name in cases_of(mix, work) + (['rssi16'] if work == 'lb' else []):
                s = sources(mix)
                d = C.on(None, f'cd {REPO} && {dut_cmd(name, mix, work, "/dev/null")} --dry-run')
                q = C.on(C.REQ, req_cmd(name, mix, work, 30, s) + ' --dry-run')
                for who, cmd, res in (('DUT', dut_cmd(name, mix, work, '<csv>'), d),
                                      ('requester', req_cmd(name, mix, work, 30, s), q)):
                    bad += res.returncode != 0
                    print(f'===== {mix}-{work} {name} {who}: rc {res.returncode}\n$ {cmd}')
                    print((res.stdout + res.stderr).strip()[-1200:])
    print(f'dry runs failed: {bad}')
    return bad


def plan(per_run=14.0):
    total = 0
    for blk in BLOCKS:
        mix, work = blk.split('-')
        parts = []
        for name in cases_of(mix, work):
            e = expect(mix, work, name)
            s0, st = LADDER
            n = 2 * (int(round((1.05 * e - s0) / st)) + 2) + 2  # ladder to just past e, refine
            total += n
            parts.append(f'{name} {s0:g}+{st:g} (~{e:g}, ~{n} runs)')
        print(f"{blk:7s} {MIXES[mix]['label']}, {WORKS[work]['label']}: " + '; '.join(parts))
    print(f'about {total} runs, {total * per_run / 3600:.1f} h at {per_run:.0f} s a run (+ smoke, resets)')
    return total


# ── smoke ────────────────────────────────────────────────────────────

SMOKE = [('H4', 'w0'), ('H4', 'lb')]


def check(row, name, mix, work):
    """A smoke run at 3 Mpps must show the setup working: decap, no NF misses, nothing lost over the whole run (late
    drops recorded), the placement, every group on its 4 cores with no failed elastic step. Returns the problems."""
    c = CASES[name]
    bad = []
    esp = row['form'] == 'esp'
    if c['decap'] == 'none' and row['decap_root']:
        bad.append(f"decap root {row['decap_root']} without a decryption")
    if c['decap'] != 'none' and (row['decap_root'] == 0 or row['bad_syndrome']):
        bad.append(f"decap root {row['decap_root']} ok {row['decap_ok']}")
    if row['nf_miss'] > (0 if esp else STRAY_PLAIN_NF):
        bad.append(f"NF misses {row['nf_miss']}")
    lim = set(row['limit'].split('+')) - {'', 'LATE'}
    wl = set(row['whole_run_limit'].split('+')) - {'', 'LATE'}
    if lim or wl:
        bad.append(f"lossless failed: steady {row['limit'] or '-'}, whole run {row['whole_run_limit'] or '-'}")
    late = int(row['sn_late_dropped'] or 0)
    # w0: nothing is matched; the requester's own count of what came back ("Non-response RX"), over the same
    # measurement window as "Req sent" (the DUT NIC's counts include the 1 s warmup)
    back = row['resp_matched'] if 'nf' in WORKS[work] else row['non_response']
    if row['req_sent'] == 0 or abs(row['req_sent'] - back - late) > max(2000, row['req_sent'] // 10000):
        bad.append(f"requester sent {row['req_sent']}, {'matched' if 'nf' in WORKS[work] else 'got back'} {back} "
                   f"(late {late})")
    if not row['placement_ok']:
        bad.append(f"placement: rx/core {row['final_rx_per_core']} (groups {row['group_shares']}, cores "
                   f"{row['core_shares']})")
    if c['groups'] and (row['cores_end'] != '/'.join(['4'] * c['groups']) or row['elastic_errors']):
        bad.append(f"elastic: cores at the end {row['cores_end']}, steps {row['pol_steps'] or '-'}, errors "
                   f"{row['elastic_errors']}")
    return bad


def smoke(mixes):
    failed = []
    for mix, work in SMOKE:
        if mix not in mixes:
            continue
        for name in cases_of(mix, work):
            tag = f'smoke_{mix}_{work}_{name}'
            prev = done(tag)
            if prev:
                continue
            row, dtext = attempt(lambda: run_one('smoke', mix, work, name, 3.0, tag, 'smoke'))
            append(row)
            bad = check(row, name, mix, work)
            if CASES[name]['groups']:
                grp = probe_groups(dtext)
                want = GROUP_OF[CASES[name]['groups']]
                if any(grp.get(ip) != g for ip, g in want.items()):
                    bad.append(f'hash probe: {grp} against the expected {want}')
            if bad and name == 'rssi4' and all(b.startswith('placement') for b in bad):
                log(f"smoke {mix}-{work} rssi4: two flows on one core ({'; '.join(bad)}), rssi16 replaces it")
                set_state(rssi='rssi16')
                row, dtext = attempt(lambda: run_one('smoke', mix, work, 'rssi16', 3.0, f'smoke_{mix}_{work}_rssi16',
                                                     'smoke'))
                append(row)
                name, bad = 'rssi16', check(row, 'rssi16', mix, work)
            if bad:
                failed.append([mix, name])
                log(f"SMOKE FAIL {mix}-{work} {name}: {'; '.join(bad)}")
            else:
                log(f"smoke {mix}-{work} {name}: OK, decap {row['decap_ok']}/{row['decap_root']}, NF "
                    f"{row['nf_ns']:.1f} ns misses {row['nf_miss']}, matched {row['resp_matched']} of "
                    f"{row['req_sent']}, late {row['sn_late_dropped'] or 0}, rx/core {row['final_rx_per_core']}, "
                    f"cores at the end {row.get('cores_end') or '-'}, reorders {row['flow_reorders']}")
    set_state(smoke_failed=failed)
    log(f'smoke done: {len(failed)} (mix, case) failed {failed}')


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
    return any('GEN' in x for x in lim) and not any(x & {'TX', 'RX', 'LATE'} for x in lim)


def block(blk, cap=100):
    mix, work = blk.split('-')
    skip = {tuple(x) for x in state().get('smoke_failed', [])}
    names = [n for n in cases_of(mix, work) if (mix, n) not in skip]
    if len(names) < len(cases_of(mix, work)):
        log(f'block {blk}: left out after a failed smoke: {[n for n in cases_of(mix, work) if n not in names]}')
    step = {n: LADDER[1] for n in names}
    start = {n: LADDER[0] for n in names}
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
    for n in names:
        log(f"{blk} {n}: max lossless {best[n]} Mpps{' (generator-bound above)' if n in gen else ''}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('what', choices=['plan', 'dry', 'preflight', 'smoke', 'run'])
    ap.add_argument('--blocks', default=','.join(BLOCKS))
    ap.add_argument('--until', help='HH:MM (next occurrence): no run starts after it')
    ap.add_argument('--fw-reset', action='store_true')
    ap.add_argument('--mixes', default='H4', help='smoke: the mixes to smoke')
    a = ap.parse_args()
    os.makedirs(RAW, exist_ok=True)
    if a.what == 'plan':
        return plan()
    if a.what == 'dry':
        sys.exit(1 if dry() else 0)
    if a.what == 'preflight':
        sys.exit(1 if preflight() else 0)
    if preflight():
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
        if a.what == 'smoke':
            smoke(a.mixes.split(','))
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
