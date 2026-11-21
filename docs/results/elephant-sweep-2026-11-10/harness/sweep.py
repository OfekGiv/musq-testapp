#!/usr/bin/env python3
"""Elephant-share sweep: RSS, mu_sq and stride sw-sq against how much of the load the heaviest flow carries.

Traffic: the MAWI trace (docs/results/trace-nat-2026-11-07) mixed with K elephant flows carrying a share E of
all packets (make_mix.py), replayed by the requester (danger50, 8 lcores, --tx-trace, each lcore paced at its
share of the trace: --trace-pace proportional), all of it ESP-encrypted by its NIC with one SA so that the SN
drives the DUT's round robin. The DUT's NIC decrypts and strips the shim (--esp-decap nic); the app runs static
NAT (--nf nat, the trace's destinations plus the elephants') and sends every packet back. The requester checks
each flow's order; the elephants' separately (rows "Heavy ...").

Cases at equal cores, -O3, 1 packet per WQE, one ring (one SA):
  rssN   esp_rss: RSS on the decapped IPv4 + TCP/UDP header, bursts of 64
  musqN  mu_sq, N lanes (--db-wqes 128)
  swsqN  the PMD's software-shared SQ, stride placement (--sw-sq N --sw-sq-stride)
N = 2 (cores 20,22) and 4 (20-26). Points: E = 0, 0.05, 0.10, 0.20, 0.35, 0.50 with K = 1; 0.75 and 1.0 with K = 2.

Per point a strict search (ladder in 4 x resolution steps, bisect, confirm 3 of 3 at the max). A run passes when
nothing is missed at RX and nothing refused at TX in the steady windows and the offered rate is >= 98 % of the
target (else GEN: one requester lcore sends at most ~17 Mpps, so an elephant caps the total). Whole-run losses,
stranded packets, the requester's own losses (LOST: its RX limit, ~33 Mpps with the trace) and the order are
recorded, not gated.

  sweep.py preflight
  sweep.py traces                  make the mixed traces on danger50 (/dev/shm/musq-trace/mix-e<E>-k<K>.trc)
  sweep.py smoke [--fw-reset]      2 Mpps, E = 0.5: pacing, matching, order, decap, NAT on every case
  sweep.py run [--fw-reset] [--n 2,4] [--points e0,e0.05,...]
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
sys.path.insert(0, os.path.join(REPO, 'docs/results/heavy3-nat-2026-11-10/harness'))
_argv, sys.argv = sys.argv, [sys.argv[0]]
import heavy3 as H  # noqa: E402  (trace-nat helpers via heavy3: C, steady(), req mux, preflight)
sys.argv = _argv

T = H.T
C = H.C
P = H.P
C.ROOT = ROOT
C.RESETS = os.path.join(ROOT, 'fw-resets.log')
H.ROOT = ROOT  # heavy3.log() writes to ROOT/heavy3.log; we use our own log below
NAT = os.path.join(ROOT, 'nat-table.dst')
SHM = '/dev/shm/musq-trace'
BASE = f'{SHM}/mawi-20261001.trc'
LC = {2: '20,22', 4: '20,22,24,26'}
APP = 'MUSQ_BUILD=o3 scripts/run.sh --stats-interval 1 --stats-csv {csv} --main-lcore 18 '
COMMON = f' --esp-decap nic --nf nat --nf-pop-file {NAT} --work fixed:0 --pkts-per-wqe 1 --rxd 1024'
REQ_LCORES = [2, 4, 6, 8, 10, 12, 14, 16]
H.REQ_LCORES = REQ_LCORES  # heavy3.preflight checks these CPUs' governor on danger50
REQ = (f'cd {REPO} && scripts/run.sh --role requester --lcores {",".join(map(str, REQ_LCORES))} --doca-mode none '
       '--musq-group 0 --traffic esp --esp-encap hw --esp-sa port --frame-size 128 --tx-trace {trc} '
       '--trace-sizes {sizes} --warmup 1 --duration 7 --rxd 8192 --rx-burst 512 --tx-burst 512 --rps {rps}')
REQ_ROWS = ('Req sent', 'Resp matched', 'Req lost', 'RX missed', 'Flow reorders', 'Flow reorders >= 3', 'Flow max back',
            'Flow gap pkts', 'Heavy responses', 'Heavy reorders', 'Heavy max back', 'Heavy gap pkts')
MAXES = ('Flow max back', 'Heavy max back')
POINTS = [(0.0, 1), (0.05, 1), (0.10, 1), (0.20, 1), (0.35, 1), (0.50, 1), (0.75, 2), (1.0, 2)]
# Where each case's search starts at E = 0 (finding 36, 128 B) and how its max is expected to move with E.
START0 = {'rss2': 21.75, 'musq2': 20.75, 'swsq2': 19.25, 'rss4': 33.0, 'musq4': 32.0, 'swsq4': 33.0}
COLS = ['time', 'case', 'share', 'heavy', 'sizes', 'target_mpps', 'phase', 'tag', 'pass', 'limit', 'whole_run_limit',
        'req_limit', 'steady_windows', 'steady_rx_missed', 'steady_refused', 'offered_mpps', 'forwarded_mpps',
        'steady_nic_tx_mpps', 'refused_whole_run', 'rx_lost_whole_run', 'stranded', 'cpu_avg', 'cpu_max', 'cyc_per_pkt',
        'cpu_per_core', 'rx_per_core_mpps', 'final_rx_per_core', 'busiest_core_share', 'nf_miss', 'bad_syndrome',
        'non_esp', 'req_sent', 'resp_matched', 'req_lost', 'req_rx_missed', 'flow_reorders', 'flow_reorders3',
        'flow_max_back', 'flow_gaps', 'flow_reorder_ppm', 'heavy_resp', 'heavy_reorders', 'heavy_max_back',
        'heavy_gaps', 'heavy_reorder_ppm', 'bg_reorder_ppm']
POINT_COLS = ['point', 'case', 'share', 'heavy', 'heaviest_flow_share', 'sizes', 'max_mpps', 'generator_bound',
              'search_complete', 'forwarded_mpps', 'cpu_avg', 'cpu_max', 'busiest_core_share', 'first_fail_mpps',
              'first_fail_limit', 'resolution', 'start_mpps', 'runs', 'passing_runs_at_max', 'flow_reorder_ppm',
              'heavy_reorder_ppm', 'bg_reorder_ppm']


def log(msg):
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with open(os.path.join(ROOT, 'sweep.log'), 'a') as f:
        f.write(line + '\n')


def trc_name(e, k):
    return f'{SHM}/mix-e{e:g}-k{k}.trc'


def case(name):
    kind, n = re.match(r'(swsq|musq|rss)(\d+)', name).groups()
    n = int(n)
    if kind == 'swsq':
        dut = f'--lcores {LC[n]} --doca-mode esp_rr --sw-sq {n} --sw-sq-stride --txd {4096 * n} --devargs mu_sq_comp_n=128'
    elif kind == 'musq':
        dut = f'--lcores {LC[n]} --doca-mode esp_rr --txd {4096 * n} --devargs mu_sq_comp_n=128 --db-wqes 128'
    else:
        dut = f'--lcores {LC[n]} --doca-mode esp_rss --musq-group 0 --txd 8192 --rx-burst 64 --tx-burst 64'
    return dict(name=name, kind=kind, n=n, dut=dut)


def req_rows(text):
    out = {}
    for name in REQ_ROWS:
        rr = [ln for ln in text.splitlines() if '|' in ln and ln.split('|')[0].strip() == name]
        if rr:
            vals = [int(re.match(r'\s*([\d,]+)', c)[1].replace(',', '')) for c in rr[-1].split('|')[1:]
                    if re.match(r'\s*[\d,]+', c)]
            out[name] = max(vals) if name in MAXES else sum(vals)
    return out


def run_one(name, e, k, rate, tag, sizes='fixed'):
    c = case(name)
    trc = trc_name(e, k)
    dlog, qlog, csvp = (os.path.join(RAW, f'{p}_{tag}.{x}') for p, x in (('dut', 'log'), ('req', 'log'), ('dut', 'csv')))
    C.sh(f'sudo -n rm -f {csvp}')
    who = C.busy_hosts()
    if who:
        raise C.Fatal('another instance is running, not starting: ' + who)
    C.sqn_guard({'G': 1})
    if not C.fw_healthy():
        raise C.FwError(f'the NIC firmware is in error before {tag}')
    cmd = APP.format(csv=csvp) + c['dut'] + COMMON
    with open(dlog, 'w') as f:
        dut = subprocess.Popen(cmd, shell=True, cwd=REPO, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
    try:
        t0 = time.time()
        while open(dlog, errors='replace').read().count('entering main loop') < c['n']:
            if dut.poll() is not None or time.time() - t0 > 180:
                if not C.fw_healthy():
                    raise C.FwError(f'{tag}: DUT not ready and the NIC firmware in error, see {dlog}')
                raise C.BlockStop(f'{tag}: DUT not ready, see {dlog}')
            time.sleep(0.2)
        C.note_sqns(dlog)
        time.sleep(1)
        s0d, _ = C.eth_both()
        with open(qlog, 'w') as f:
            reqp = subprocess.Popen(['ssh', '-o', 'BatchMode=yes'] + T.SSH_MUX +
                                    [C.REQ, REQ.format(trc=trc, sizes=sizes, rps=round(rate * 1e6 / len(REQ_LCORES)))],
                                    stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
        t0 = time.time()
        while C.eth()['rx_packets_phy'] - s0d['rx_packets_phy'] < min(1e6, rate * 1e6):
            if reqp.poll() is not None or time.time() - t0 > 120:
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
    tot = lambda key: sum(fin['core'][i].get(key, 0) for i in fin['ids'])  # noqa: E731
    dtext = open(dlog, errors='replace').read()
    q = req_rows(open(qlog, errors='replace').read())
    cnt = P.counters(dtext)
    rxc = [fin['core'][i].get('rx_packets', 0) for i in fin['ids']]
    nic_rx = s1d['rx_packets_phy'] - s0d['rx_packets_phy']
    root = cnt.get('esp_decap_root', 0)
    st = H.steady(csvp)
    fails = []
    if st['steady_refused']:
        fails.append('TX')
    if st['steady_rx_missed']:
        fails.append('RX')
    if r['offered_mpps'] < 0.98 * rate:
        fails.append('GEN')
    rx_lost = min(nic_rx, root) - tot('rx_packets')
    whole = []
    if r['refused_whole_run']:
        whole.append('TX')
    if rx_lost > H.STRAY:
        whole.append('RX')
    if abs(fin['stranded']) > H.STRAY:
        whole.append('DROP')
    m = q.get('Resp matched', 0)
    hr = q.get('Heavy responses', 0)
    ppm = lambda n, d: 1e6 * n / d if d else 0  # noqa: E731
    row = dict(time=time.strftime('%F %T'), case=name, share=e, heavy=k, sizes=sizes, target_mpps=rate, tag=tag,
               pass_=not fails, limit='+'.join(fails), whole_run_limit='+'.join(whole),
               req_limit='LOST' if q.get('Req lost', 0) and not fails and not whole else '', **st,
               offered_mpps=r['offered_mpps'], forwarded_mpps=r['forwarded_mpps'],
               steady_nic_tx_mpps=(b['tx_packets_phy'] - a['tx_packets_phy']) / (b['t'] - a['t']) / 1e6,
               refused_whole_run=r['refused_whole_run'], rx_lost_whole_run=rx_lost, stranded=fin['stranded'],
               cpu_avg=r['cpu_avg'], cpu_max=r['cpu_max'], cyc_per_pkt=r['cyc_per_pkt'], cpu_per_core=r['cpu_per_core'],
               rx_per_core_mpps=r['rx_per_core_mpps'], final_rx_per_core='/'.join(map(str, rxc)),
               busiest_core_share=max(rxc) / (sum(rxc) or 1), nf_miss=tot('nf_miss'),
               bad_syndrome=root - cnt.get('esp_decap_ok', 0), non_esp=nic_rx - root, req_sent=q.get('Req sent', 0),
               resp_matched=m, req_lost=q.get('Req lost', 0), req_rx_missed=q.get('RX missed', 0),
               flow_reorders=q.get('Flow reorders', 0), flow_reorders3=q.get('Flow reorders >= 3', 0),
               flow_max_back=q.get('Flow max back', 0), flow_gaps=q.get('Flow gap pkts', 0),
               flow_reorder_ppm=ppm(q.get('Flow reorders', 0), m), heavy_resp=hr,
               heavy_reorders=q.get('Heavy reorders', 0), heavy_max_back=q.get('Heavy max back', 0),
               heavy_gaps=q.get('Heavy gap pkts', 0), heavy_reorder_ppm=ppm(q.get('Heavy reorders', 0), hr),
               bg_reorder_ppm=ppm(q.get('Flow reorders', 0) - q.get('Heavy reorders', 0), m - hr))
    row['pass'] = row.pop('pass_')
    log(f"{name:6s} E {e:<4g} K {k} {sizes:5s} {rate:6.2f} -> {'PASS' if not fails else 'FAIL ' + row['limit']:9s} "
        f"{row['req_limit']:4s} whole {row['whole_run_limit'] or '-':7s} off {r['offered_mpps']:6.2f} fwd "
        f"{r['forwarded_mpps']:6.2f} | rx/core {r['rx_per_core_mpps']} cpu {r['cpu_per_core']} | stranded "
        f"{fin['stranded']} | reorders {row['flow_reorder_ppm']:.0f} ppm (heavy {row['heavy_reorder_ppm']:.0f}, "
        f"background {row['bg_reorder_ppm']:.0f}), max back {row['flow_max_back']} | req lost {row['req_lost']} "
        f"| nf miss {row['nf_miss']} bad syndrome {row['bad_syndrome']}")
    return row


def append(path, cols, row):
    new = not os.path.exists(path)
    with open(path, 'a', newline='') as f:
        w = csv.DictWriter(f, cols, extrasaction='ignore')
        if new:
            w.writeheader()
        w.writerow({x: round(v, 4) if isinstance(v, float) else v for x, v in row.items()})


def rows_of(path):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


def resolution(rate):
    return 0.5 if rate >= 20 else 0.25 if rate >= 8 else 0.1


def snap(rate, res):
    return round(math.floor(rate / res + 1e-9) * res, 2)


def strict(name, e, k, start, sizes='fixed'):
    """campaign.strict of the trace campaign, with this sweep's run_one; resumes from points.csv / runs.csv."""
    pid = f'{name}|e{e:g}|k{k}|{sizes}'
    pts = {r['point']: r for r in rows_of(os.path.join(ROOT, 'points.csv'))}
    if pid in pts:
        return pts[pid]
    runs_path = os.path.join(ROOT, 'runs.csv')
    res = resolution(start)
    start = snap(start, res)
    step = 4 * res
    results = defaultdict(list)
    seq = defaultdict(int)
    base = f'{name}_e{e:g}_k{k}_{sizes}_r'
    for r in rows_of(runs_path):
        if r['tag'].startswith(base):
            seq[round(float(r['target_mpps']), 2)] += 1

    def at(rate, phase):
        rate = round(rate, 2)
        seq[rate] += 1
        tag = f'{base}{rate:g}_{seq[rate]}'
        row = H.attempt(lambda: run_one(name, e, k, rate, tag, sizes))
        row['phase'] = phase
        append(runs_path, COLS, row)
        time.sleep(2)
        results[rate].append(row)
        return row['pass']

    log(f'point {pid}: start {start} Mpps')
    lo = hi = None
    rate = start
    if at(rate, 'ladder'):
        lo = rate
        while hi is None:
            rate = round(rate + step, 2)
            if rate > 60:
                hi = rate
                break
            if at(rate, 'ladder'):
                lo = rate
            else:
                hi = rate
    else:
        hi = rate
        while lo is None:
            rate = round(rate - step, 2)
            if rate <= 0:
                raise C.BlockStop(f'{pid}: fails at every rate')
            if at(rate, 'ladder'):
                lo = rate
            else:
                hi = rate
    while hi - lo > res + 1e-9:
        mid = snap((lo + hi) / 2, res)
        if mid <= lo or mid >= hi:
            break
        if at(mid, 'bisect'):
            lo = mid
        else:
            hi = mid
    while True:
        while len(results[lo]) < 3 and all(r['pass'] for r in results[lo]):
            at(lo, 'confirm')
        if all(r['pass'] for r in results[lo]):
            break
        hi = lo
        lo = round(lo - res, 2)
        if lo <= 0:
            raise C.BlockStop(f'{pid}: confirm stepped down to 0')
    ok = results[lo]
    fail = next((r for r in results.get(hi, []) if not r['pass']), None)
    mean = lambda key: sum(float(r[key]) for r in ok) / len(ok)  # noqa: E731
    info = json.load(open(os.path.join(ROOT, 'traces', f'mix-e{e:g}-k{k}.json')))
    p = dict(point=pid, case=name, share=e, heavy=k, heaviest_flow_share=info['heaviest_flow_share'], sizes=sizes,
             max_mpps=lo, generator_bound=bool(fail and 'GEN' in fail['limit']), search_complete=True,
             forwarded_mpps=mean('forwarded_mpps'), cpu_avg=mean('cpu_avg'), cpu_max=mean('cpu_max'),
             busiest_core_share=mean('busiest_core_share'), first_fail_mpps=hi,
             first_fail_limit=fail['limit'] if fail else '', resolution=res, start_mpps=start,
             runs=sum(len(v) for v in results.values()), passing_runs_at_max=len(ok),
             flow_reorder_ppm=mean('flow_reorder_ppm'), heavy_reorder_ppm=mean('heavy_reorder_ppm'),
             bg_reorder_ppm=mean('bg_reorder_ppm'))
    append(os.path.join(ROOT, 'points.csv'), POINT_COLS, p)
    log(f"point {pid} done: max {lo:g} Mpps (cpu max {p['cpu_max']:.1f} %, busiest core share "
        f"{p['busiest_core_share']:.3f}), {hi:g} fails {p['first_fail_limit']}, {p['runs']} runs, reorders "
        f"{p['flow_reorder_ppm']:.0f} ppm (heavy {p['heavy_reorder_ppm']:.0f})")
    return p


def traces():
    """Make every mixed trace on danger50 (the base trace must be there) and keep the .json beside the results."""
    os.makedirs(os.path.join(ROOT, 'traces'), exist_ok=True)
    rem = os.path.join(REPO, 'docs/results/elephant-sweep-2026-11-10/harness')
    C.on(C.REQ, f'mkdir -p {rem}')
    subprocess.run(['rsync', '-a', os.path.join(HERE, 'make_mix.py'), f'{C.REQ}:{rem}/'], check=True)
    for e, k in POINTS:
        out = trc_name(e, k)
        r = C.on(C.REQ, f'test -s {out} && cat {out[:-4]}.json || python3 -I {rem}/make_mix.py --base {BASE} '
                        f'--out {out} --share {e:g} --heavy {k} >/dev/null && cat {out[:-4]}.json', timeout=1800)
        if r.returncode:
            raise C.Fatal(f'make_mix E {e:g} K {k}: {r.stderr.strip()[-400:]}')
        info = json.loads(r.stdout)
        json.dump(info, open(os.path.join(ROOT, 'traces', f'mix-e{e:g}-k{k}.json'), 'w'), indent=1)
        log(f"trace E {e:g} K {k}: {info['packets']} packets, elephants {info['elephant_shares']}, heaviest flow "
            f"{info['heaviest_flow_share']:.4f}, lcores {info['lcore_shares']}")


def smoke():
    for name in ('musq2', 'swsq2', 'rss2'):
        row = H.attempt(lambda: run_one(name, 0.5, 1, 2.0, f'smoke_{name}_e0.5'))
        append(os.path.join(ROOT, 'runs-smoke.csv'), COLS, row)
        bad = []
        if row['bad_syndrome'] or row['nf_miss']:
            bad.append(f"bad syndrome {row['bad_syndrome']}, NF misses {row['nf_miss']}")
        if not row['pass'] or row['whole_run_limit']:
            bad.append(f"losses: {row['limit']} / whole run {row['whole_run_limit']}")
        if row['req_sent'] - row['resp_matched'] > max(2000, row['req_sent'] // 10000):
            bad.append(f"requester sent {row['req_sent']} matched {row['resp_matched']}")
        if row['heavy_resp'] < 0.45 * row['resp_matched']:
            bad.append(f"heavy responses {row['heavy_resp']} of {row['resp_matched']} (expected ~50 %)")
        # a few reorders arrive without any loss even at 2 Mpps (finding 36: 2-3 in 14 M); a lane skew would be % level
        if row['flow_reorder_ppm'] > 10:
            bad.append(f"{row['flow_reorders']} reorders at 2 Mpps ({row['flow_reorder_ppm']:.1f} per million)")
        if bad:
            raise C.BlockStop(f'smoke {name}: ' + '; '.join(bad))
        log(f"smoke {name}: ok, heavy responses {row['heavy_resp']} of {row['resp_matched']}")


def run(ns, points):
    pts_done = {}
    for n in ns:
        for e, k in points:
            for kind in ('rss', 'musq', 'swsq'):
                name = f'{kind}{n}'
                prev = pts_done.get(name)
                start = float(prev['max_mpps']) if prev else START0[name]
                pts_done[name] = strict(name, e, k, start)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('what', choices=['preflight', 'traces', 'smoke', 'run'])
    ap.add_argument('--fw-reset', action='store_true')
    ap.add_argument('--n', default='2,4')
    ap.add_argument('--points', default='')
    a = ap.parse_args()
    os.makedirs(RAW, exist_ok=True)
    if a.what == 'preflight':
        sys.exit(1 if H.preflight() else 0)
    if a.what == 'traces':
        traces()
        return
    if H.preflight():
        raise SystemExit('preflight failed, nothing started')
    C.sqn['reset'] = a.fw_reset
    C.init_sqns()
    log(f"{a.what} start: SQN max {C.sqn['max'] and hex(C.sqn['max'])}, firmware reset "
        f"{'allowed (gated)' if a.fw_reset else 'not allowed'}")
    pts = POINTS
    if a.points:
        want = set(a.points.split(','))
        pts = [p for p in POINTS if f'e{p[0]:g}' in want]
    try:
        smoke() if a.what == 'smoke' else run([int(x) for x in a.n.split(',')], pts)
    except (C.Fatal, C.BlockStop) as ex:
        log(f'STOP: {ex}')
        raise SystemExit(2)


if __name__ == '__main__':
    main()
