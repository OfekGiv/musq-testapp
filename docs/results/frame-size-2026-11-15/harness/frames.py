#!/usr/bin/env python3
"""Max lossless throughput against the frame size: RSS2, MUSQ2x2, SWSQ2x2 stride (2026-11-15).

Cases (DUT danger51, -O3, 1 packet per WQE, main lcore 18, no NF, --work header with a 0 us service time: the
responder marks every response so the requester can match it and check order; the header read is in the first cache
line, which the swap touches anyway). The options are those of lb-flows-2026-11-14 / nat-fill-2026-11-15 (findings
40-43):
  rss2     20,22: plain RSS, plain UDP
  musq2x2  20,22 | 24,26, esp_rr, 2 groups, --group-hash src, --txd 8192 --rxd 4096, --db-wqes 128, --esp-decap nic
  swsq2x2  the same, --sw-sq 2 --sw-sq-stride (no --db-wqes)

Traffic (requester danger50, 8 lcores 2..16): 2 flows, sources 1.1.1.1 (group 0, rss2 core 0) and 1.1.1.7 (group 1,
rss2 core 1) as picked for lb-flows' f2, sport 1025 -> 2.2.2.2:12345, 4 lcores per source, the rate even over the
lcores. rss2 gets plain UDP of F bytes (on the wire incl. FCS); the 2x cases the same packet inside ESP with one SA
per source, encrypted by the requester's NIC: F + 34 B on the wire (F a multiple of 4), F again after the DUT's NIC
decap. The requester gets --txd 4096 and MPRQ at every size (finding 29: without them its TX stops at 53-55 Mpps at
256 B).

Pass: nothing refused at TX and nothing missed at RX in the steady windows, offered >= 98 % of the target (else
GEN). Strict search per (case, frame), frames in increasing order, the three cases in turn at each frame: start
rate START, resolution 0.5 at >= 20 Mpps / 0.25 at >= 8 / 0.1, ladder step 4 x resolution (up until a fail, or
down until a pass), bisect to the resolution, confirm the max with 3 passing runs. A failed run (other than a
generator-only one) is rerun once; if the rerun passes, the rate passes and the failure is reported as isolated.
A point whose first failing rate failed only on GEN is generator-bound (its max is a lower bound).

  frames.py preflight | dry | smoke [--fw-reset] | main [--fw-reset] [--frames 64,128,...]
"""
import argparse
import csv
import json
import math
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
import campaign as T  # noqa: E402  (trace-nat: C helpers, ethtool without sudo, ssh mux)
sys.argv = _argv

C = T.C
C.ROOT = ROOT
C.RESETS = os.path.join(ROOT, 'fw-resets.log')
P = T.P
RUNS = os.path.join(ROOT, 'runs.csv')
POINTS = os.path.join(ROOT, 'points.csv')
STRAY = 2
DST = '2.2.2.2'
SRCS = ['1.1.1.1', '1.1.1.7']  # lb-flows-2026-11-14 state.json sets.f2: groups 0/1, rss2 cores 0/1
NREQ = 8
ESP_EXTRA = 34  # esp_hw_lengths: wire = plain + 34 for a plain frame that is a multiple of 4
FRAMES = [64, 128, 192, 256, 384, 512, 1024, 1484]  # at the application; 1484 + 34 = 1518, the requester's maximum
APP = 'MUSQ_BUILD=o3 scripts/run.sh --stats-interval 1 --stats-csv {csv} --main-lcore 18 '
PROBE = f' --hash-probe 1.1.1.1+12:{DST}'
L22 = '20,22,24,26'
G = ' --doca-mode esp_rr --musq-groups 2 --group-hash src'
CASES = {
    'rss2': dict(n=2, groups=0, dut='--lcores 20,22 --doca-mode none --musq-group 0 --txd 4096 --rx-burst 64 '
                                    '--tx-burst 64 --rxd 1024'),
    'musq2x2': dict(n=4, groups=2, dut=f'--lcores {L22}{G} --txd 8192 --rxd 4096 --devargs mu_sq_comp_n=128 '
                                       '--db-wqes 128 --esp-decap nic' + PROBE),
    'swsq2x2': dict(n=4, groups=2, dut=f'--lcores {L22}{G} --sw-sq 2 --sw-sq-stride --txd 8192 --rxd 4096 '
                                       '--devargs mu_sq_comp_n=128 --esp-decap nic' + PROBE),
}
DUT_TAIL = ' --work header --pkts-per-wqe 1'
# Start rates: at 64/128 B the last known 0-ns maxima (finding 35: RSS2 65.5, MUSQ2x2 74, SWSQ2x2 73); from 192 B
# the expected generator / PCIe ceiling (finding 29: 55 at 256 B; docs/throughput.md: 27.5 GB/s of TX payload).
START = {64: dict(rss2=65.5, musq2x2=74, swsq2x2=73), 128: dict(rss2=65.5, musq2x2=74, swsq2x2=73),
         192: dict(rss2=60, musq2x2=60, swsq2x2=60), 256: dict(rss2=54, musq2x2=54, swsq2x2=54),
         384: dict(rss2=50, musq2x2=50, swsq2x2=50), 512: dict(rss2=48, musq2x2=48, swsq2x2=48),
         1024: dict(rss2=25, musq2x2=25, swsq2x2=25), 1484: dict(rss2=17, musq2x2=17, swsq2x2=17)}
CAP = 110
REQ = (f'cd {REPO} && scripts/run.sh --role requester --lcores {{lcores}} --doca-mode none --musq-group 0 {{traffic}} '
       '--rxd 8192 --rx-burst 512 --tx-burst 512 --txd 4096 --devargs mprq_en=1,rxqs_min_mprq=1 '
       '--warmup 1 --duration 7 --rps {rps}')
REQ_ROWS = ('Req sent', 'Resp matched', 'Resp unmatched', 'Req lost', 'Non-response RX', 'RX missed', 'Flow reorders',
            'Flow reorders >= 3', 'Flow max back', 'Flow gap pkts')
COLS = ['time', 'block', 'case', 'frame', 'wire_frame', 'target_mpps', 'phase', 'tag', 'pass', 'limit',
        'whole_run_limit', 'req_limit', 'steady_windows', 'steady_rx_missed', 'steady_nic_discards', 'steady_refused',
        'offered_mpps',
        'forwarded_mpps', 'tx_phy_mpps', 'steady_nic_tx_mpps', 'refused_whole_run', 'rx_lost_whole_run', 'stranded',
        'cpu_avg', 'cpu_max', 'cyc_per_pkt', 'cpu_per_core', 'rx_per_core_mpps', 'tx_per_core_mpps',
        'final_rx_per_core', 'busiest_core_share', 'group_shares', 'lane_shares', 'placement_ok', 'decap_root',
        'decap_ok', 'bad_syndrome', 'nic_rx', 'nic_tx', 'nic_rx_discards', 'req_sent', 'resp_matched', 'req_lost',
        'req_rx_missed', 'non_response', 'flow_reorders', 'flow_reorders3', 'flow_max_back', 'flow_gaps',
        'flow_reorder_ppm']
PCOLS = ['point', 'case', 'frame', 'wire_frame', 'start_mpps', 'max_mpps', 'generator_bound', 'first_fail_mpps',
         'first_fail_limit', 'confirm_runs', 'isolated_failures', 'runs', 'forwarded_mpps', 'offered_mpps',
         'gbps_app', 'gbps_wire_in', 'cpu_per_core', 'cpu_max', 'busiest_core_share', 'flow_reorder_ppm',
         'tags_at_max']


def log(msg):
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with open(os.path.join(ROOT, 'frames.log'), 'a') as f:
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


def esp(name):
    return name != 'rss2'


def wire(name, frame):
    return frame + ESP_EXTRA if esp(name) else frame


def dut_cmd(name, csvp):
    return APP.format(csv=csvp) + CASES[name]['dut'] + DUT_TAIL


def lcores():
    return ','.join(str(2 + 2 * i) for i in range(NREQ))


def traffic(name, frame):
    per = NREQ // len(SRCS)
    if not esp(name):
        # One address per lcore, in the same consecutive blocks the ESP form gives (--src-ips with several lcores per
        # address is ESP-only); --rx-steer rss, as the flow rules cannot share an address.
        ips = ','.join(s for s in SRCS for _ in range(per))
        return (f'--traffic udp --rx-steer rss --src-ips {ips} --frame-size {frame} --dst-ip {DST} --sport 1025 '
                '--dport 12345')
    return (f'--traffic esp --esp-encap hw --src-ips {",".join(SRCS)} --frame-size {frame + ESP_EXTRA} '
            f'--dst-ip {DST} --sport 1025 --dport 12345')


def req_cmd(name, frame, rate):
    return REQ.format(lcores=lcores(), traffic=traffic(name, frame), rps=round(rate * 1e6 / NREQ))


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
    # The NIC's receive buffer overflowing (rx_prio0_buf_discard_packets) is an RX loss too: at 64 B RSS2's two RX
    # queues stop near 66 Mpps with discards and no rx_missed (agreed 2026-11-15 after the first 4 runs).
    disc = sum(win[w].get(('summary', 'port0', 'nic_discards'), 0) for w in plat)
    refused = sum(v for w in plat for (sc, _, m), v in win[w].items() if sc == 'core' and m == 'tx_drops')
    return dict(steady_windows=len(plat), steady_rx_missed=missed, steady_nic_discards=disc, steady_refused=refused)


def verdict(st, offered, rate):
    fails = []
    if st['steady_refused']:
        fails.append('TX')
    if st['steady_rx_missed'] or st['steady_nic_discards']:
        fails.append('RX')
    if offered < 0.98 * rate:
        fails.append('GEN')
    return fails


def placement(c, rxc):
    """The busiest rss2 core or group at 50 +- 2 %, every lane within 2 % of half its group."""
    allrx = sum(rxc) or 1
    if not c['groups']:
        return '', '', abs(max(rxc) / allrx - 0.5) <= 0.02
    per = len(rxc) // c['groups']
    g = [rxc[i * per:(i + 1) * per] for i in range(c['groups'])]
    gs = [sum(x) / allrx for x in g]
    lanes = [[x / (sum(gg) or 1) for x in gg] for gg in g]
    ok = abs(max(gs) - 0.5) <= 0.02 and all(abs(x - 1 / per) <= 0.02 for ll in lanes for x in ll)
    return ('/'.join(f'{x:.3f}' for x in gs), ' | '.join('/'.join(f'{x:.3f}' for x in ll) for ll in lanes), ok)


def run_one(block, name, frame, rate, tag, phase):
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
            reqp = subprocess.Popen(['ssh', '-o', 'BatchMode=yes'] + T.SSH_MUX + [C.REQ, req_cmd(name, frame, rate)],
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
    gshares, lshares, place_ok = placement(c, rxc)
    nic_rx = s1d['rx_packets_phy'] - s0d['rx_packets_phy']
    nic_tx = s1d['tx_packets_phy'] - s0d['tx_packets_phy']
    disc = sum(s1d.get(k, 0) - s0d.get(k, 0) for k in s1d if 'discard' in k)
    decap_root = cnt.get('esp_decap_root', 0)
    rx_lost = (min(nic_rx, decap_root) if esp(name) else nic_rx) - tot('rx_packets')
    st = steady(csvp)
    fails = verdict(st, r['offered_mpps'], rate)
    whole = []
    if r['refused_whole_run']:
        whole.append('TX')
    if rx_lost > STRAY:
        whole.append('RX')
    if (abs(fin['stranded']) if esp(name) else fin['stranded']) > STRAY:
        whole.append('DROP')
    req_limit = 'LOST' if q.get('Req lost', 0) and not fails and not whole else ''
    row = dict(time=time.strftime('%F %T'), block=block, case=name, frame=frame, wire_frame=wire(name, frame),
               target_mpps=rate, phase=phase, tag=tag, pass_=not fails, limit='+'.join(fails),
               whole_run_limit='+'.join(whole), req_limit=req_limit, **st, offered_mpps=r['offered_mpps'],
               forwarded_mpps=r['forwarded_mpps'], tx_phy_mpps=r['tx_phy_mpps'],
               steady_nic_tx_mpps=(b['tx_packets_phy'] - a['tx_packets_phy']) / (b['t'] - a['t']) / 1e6,
               refused_whole_run=r['refused_whole_run'], rx_lost_whole_run=rx_lost, stranded=fin['stranded'],
               cpu_avg=r['cpu_avg'], cpu_max=r['cpu_max'], cyc_per_pkt=r['cyc_per_pkt'], cpu_per_core=r['cpu_per_core'],
               rx_per_core_mpps=r['rx_per_core_mpps'], tx_per_core_mpps=r['tx_per_core_mpps'],
               final_rx_per_core='/'.join(map(str, rxc)), busiest_core_share=max(rxc) / allrx, group_shares=gshares,
               lane_shares=lshares, placement_ok=place_ok, decap_root=decap_root, decap_ok=cnt.get('esp_decap_ok', 0),
               bad_syndrome=decap_root - cnt.get('esp_decap_ok', 0), nic_rx=nic_rx, nic_tx=nic_tx,
               nic_rx_discards=disc, req_sent=q.get('Req sent', 0), resp_matched=q.get('Resp matched', 0),
               req_lost=q.get('Req lost', 0), req_rx_missed=q.get('RX missed', 0),
               non_response=q.get('Non-response RX', 0), flow_reorders=q.get('Flow reorders', 0),
               flow_reorders3=q.get('Flow reorders >= 3', 0), flow_max_back=q.get('Flow max back', 0),
               flow_gaps=q.get('Flow gap pkts', 0),
               flow_reorder_ppm=1e6 * q.get('Flow reorders', 0) / q['Resp matched'] if q.get('Resp matched') else 0)
    row['pass'] = row.pop('pass_')
    log(f"{block:5s} {name:8s} {frame:4d} B {rate:6.2f} {phase:13s} -> {'PASS' if not fails else 'FAIL ' + row['limit']:10s} "
        f"{req_limit:4s} whole-run {'+'.join(whole) or '-':8s} off {r['offered_mpps']:6.2f} fwd {r['forwarded_mpps']:6.2f} "
        f"| refused {r['refused_whole_run']} rxlost {rx_lost} discards {disc} stranded {fin['stranded']} "
        f"| cpu {r['cpu_per_core']} | rx/core {r['rx_per_core_mpps']} (busiest {row['busiest_core_share']:.3f}"
        f"{', groups ' + gshares + ', lanes ' + lshares if gshares else ''}{'' if place_ok else ', PLACEMENT OFF'}) "
        f"| req sent {row['req_sent']} matched {row['resp_matched']} lost {row['req_lost']} "
        f"| reorders {row['flow_reorders']}")
    return row


def append(path, cols, row):
    new = not os.path.exists(path)
    with open(path, 'a', newline='') as f:
        w = csv.DictWriter(f, cols, extrasaction='ignore')
        if new:
            w.writeheader()
        w.writerow({k: round(v, 4) if isinstance(v, float) else v for k, v in row.items()})


def rows_of(path):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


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
    probs = C.host_problems(None, 'danger51', [18, 20, 22, 24, 26], True)
    probs += C.host_problems(C.REQ, 'danger50', [2 + 2 * i for i in range(NREQ)], False)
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


def dry(frames):
    for name in CASES:
        d = C.on(None, f'cd {REPO} && {dut_cmd(name, "/dev/null")} --dry-run')
        print(f'===== {name} DUT: rc {d.returncode}\n$ {dut_cmd(name, "<csv>")}')
        print(d.stdout + d.stderr)
        for frame in frames:
            q = C.on(C.REQ, req_cmd(name, frame, 30) + ' --dry-run')
            print(f'===== {name} {frame} B requester: rc {q.returncode}\n$ {req_cmd(name, frame, 30)}')
            print(q.stdout + q.stderr)


def check(row, name):
    bad = []
    if esp(name) and (row['decap_root'] == 0 or row['bad_syndrome']):
        bad.append(f"decap root {row['decap_root']} ok {row['decap_ok']}")
    if not row['pass'] or row['whole_run_limit']:
        bad.append(f"lossless failed: {row['limit']} / whole run {row['whole_run_limit']}")
    if row['req_sent'] == 0 or row['req_sent'] - row['resp_matched'] > max(2000, row['req_sent'] // 10000):
        bad.append(f"requester sent {row['req_sent']} matched {row['resp_matched']}")
    if not row['placement_ok']:
        bad.append(f"placement: rx/core {row['final_rx_per_core']} (groups {row['group_shares']}, lanes "
                   f"{row['lane_shares']})")
    if row['flow_reorders']:
        bad.append(f"reorders {row['flow_reorders']} at 3 Mpps")
    if bad:
        raise C.BlockStop(f'smoke {name} {row["frame"]} B: ' + '; '.join(bad))
    log(f"smoke {name} {row['frame']} B: decap {row['decap_ok']}/{row['decap_root']}, matched {row['resp_matched']} "
        f"of {row['req_sent']}, rx/core {row['final_rx_per_core']}"
        f"{' (groups ' + row['group_shares'] + ', lanes ' + row['lane_shares'] + ')' if CASES[name]['groups'] else ''}")


def smoke(frames):
    for frame in (min(frames), max(frames)):
        for name in CASES:
            tag = f'smoke_{name}_f{frame}'
            row = attempt(lambda: run_one('smoke', name, frame, 3.0, tag, 'smoke'))
            append(RUNS, COLS, row)
            check(row, name)
    log('smoke done')


def resolution(rate):
    return 0.5 if rate >= 20 else 0.25 if rate >= 8 else 0.1


def snap(rate, res):
    return round(math.floor(rate / res + 1e-9) * res, 2)


def gen_only(row):
    lim = set(str(row['limit']).split('+')) - {''}
    return lim == {'GEN'}


def point(name, frame):
    pid = f'{name}_f{frame}'
    if any(p['point'] == pid for p in rows_of(POINTS)):
        return
    cached = {r['tag']: r for r in rows_of(RUNS)}
    start = START[frame][name]
    log(f'point {pid}: start {start} Mpps')
    seq = defaultdict(int)
    results = defaultdict(list)  # rate -> rows (reruns included)
    isolated = []

    def one(rate, phase):
        seq[rate] += 1
        tag = f'main_{pid}_r{rate:g}_{seq[rate]}'
        if tag in cached:
            row = dict(cached[tag])
            row['pass'] = row['pass'] == 'True'
        else:
            row = attempt(lambda: run_one('main', name, frame, rate, tag, phase))
            append(RUNS, COLS, row)
            time.sleep(2)
        results[rate].append(row)
        return row

    def at(rate, phase):
        """One run; a failure that is not generator-only gets one rerun, and a passing rerun makes the rate pass."""
        rate = round(rate, 2)
        row = one(rate, phase)
        if row['pass']:
            return True
        if gen_only(row):
            return False
        if one(rate, phase + '-rerun')['pass']:
            isolated.append(f"{rate:g}:{row['limit']}")
            log(f'{pid}: isolated failure at {rate:g} Mpps ({row["limit"]}), the rerun passes')
            return True
        return False

    res = resolution(start)
    rate = snap(start, res)
    lo = hi = None
    if at(rate, 'ladder'):
        lo = rate
        while hi is None:
            rate = round(rate + 4 * resolution(rate), 2)
            if rate > CAP:
                raise C.BlockStop(f'{pid}: nothing fails up to {CAP} Mpps')
            if at(rate, 'ladder'):
                lo = rate
            else:
                hi = rate
    else:
        hi = rate
        while lo is None:
            rate = round(rate - 4 * resolution(rate), 2)
            if rate <= 0:
                raise C.BlockStop(f'{pid}: fails at every rate')
            if at(rate, 'ladder'):
                lo = rate
            else:
                hi = rate
    while True:
        res = resolution(lo)
        mid = snap((lo + hi) / 2, res)
        if hi - lo <= res + 1e-9 or mid <= lo or mid >= hi:
            break
        if at(mid, 'bisect'):
            lo = mid
        else:
            hi = mid
    while True:
        while sum(r['pass'] for r in results[lo]) < 3:
            if not at(lo, 'confirm'):
                break
        if sum(r['pass'] for r in results[lo]) >= 3:
            break
        hi = lo
        lo = round(lo - resolution(lo), 2)
        if lo <= 0:
            raise C.BlockStop(f'{pid}: confirm stepped down to 0')
    ok = [r for r in results[lo] if r['pass']]
    fails_hi = [r for r in results[hi] if not r['pass']]
    gen = bool(fails_hi) and all(gen_only(r) for r in fails_hi)
    mean = lambda k: sum(float(r[k]) for r in ok) / len(ok)  # noqa: E731
    fwd = mean('forwarded_mpps')
    cores = [sum(x) / len(x) for x in zip(*([float(v) for v in str(r['cpu_per_core']).split('/')] for r in ok))]
    p = dict(point=pid, case=name, frame=frame, wire_frame=wire(name, frame), start_mpps=start, max_mpps=lo,
             generator_bound=gen, first_fail_mpps=hi, first_fail_limit=fails_hi[0]['limit'] if fails_hi else '',
             confirm_runs=len(ok), isolated_failures=' '.join(isolated), runs=sum(map(len, results.values())),
             forwarded_mpps=fwd, offered_mpps=mean('offered_mpps'), gbps_app=fwd * frame * 8 / 1e3,
             gbps_wire_in=fwd * (wire(name, frame) + 20) * 8 / 1e3, cpu_per_core='/'.join(f'{x:.1f}' for x in cores),
             cpu_max=max(float(r['cpu_max']) for r in ok), busiest_core_share=mean('busiest_core_share'),
             flow_reorder_ppm=mean('flow_reorder_ppm'), tags_at_max=' '.join(r['tag'] for r in ok))
    append(POINTS, PCOLS, p)
    log(f"point {pid}: max lossless {lo:g} Mpps{' (generator-bound: a lower bound)' if gen else ''}, first fail "
        f"{hi:g} ({p['first_fail_limit']}), fwd {fwd:.2f}, {p['gbps_app']:.1f} Gbit/s, cpu {p['cpu_per_core']}, "
        f"{p['runs']} runs{', isolated ' + p['isolated_failures'] if isolated else ''}")


def main_block(frames):
    for frame in frames:
        for name in CASES:
            point(name, frame)
    log('main done')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('what', choices=['preflight', 'dry', 'smoke', 'main'])
    ap.add_argument('--fw-reset', action='store_true')
    ap.add_argument('--frames', default=','.join(map(str, FRAMES)))
    a = ap.parse_args()
    frames = sorted(int(x) for x in a.frames.split(','))
    bad = [f for f in frames if f % 4 or f < 64 or f + ESP_EXTRA > 1518 or f not in START]
    if bad:
        raise SystemExit(f'frames {bad}: need a multiple of 4 in 64..1484 with a START entry')
    os.makedirs(RAW, exist_ok=True)
    if a.what == 'preflight':
        sys.exit(1 if preflight() else 0)
    if a.what == 'dry':
        return dry(frames)
    if preflight():
        raise SystemExit('preflight failed, nothing started')
    C.sqn['reset'] = a.fw_reset
    C.init_sqns()
    log(f"{a.what} start: frames {frames}, SQN max {C.sqn['max'] and hex(C.sqn['max'])}, firmware reset "
        f"{'allowed (gated)' if a.fw_reset else 'not allowed'}")
    try:
        {'smoke': lambda: smoke(frames), 'main': lambda: main_block(frames)}[a.what]()
    except (C.Fatal, C.BlockStop) as e:
        log(f'STOP: {e}')
        raise SystemExit(2)


if __name__ == '__main__':
    main()
