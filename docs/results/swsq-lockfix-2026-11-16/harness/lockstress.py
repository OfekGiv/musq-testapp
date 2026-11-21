#!/usr/bin/env python3
"""RERUN with the missed-doorbell fix in the PMD (prom-dpdk MLX5_SW_SQ_DB_RECHECK, pmd/fix.patch), 2026-11-16:
the same blocks and settings as ../../swsq-lock-2026-11-16 (harness copied), L4 at that campaign's rates,
plus the re-check ring count per run from the PMD's release log.

Stress the software-shared SQ's lock (PMD --sw-sq, stride placement): plan
/csl/ofek.givony/.claude/plans/can-we-think-of-curious-gem.md (approved 2026-11-15).

The lock: one try-lock word per shared SQ (sq->lock, prom-dpdk mlx5_tx.h:917-974 doorbell, mlx5_tx.c:324-383
completion pass). Every send pass of every queue tries it twice; a loser counts sw_db_busy / sw_comp_busy and leaves,
nothing re-scans on unlock, so a doorbell skipped while the lock is held waits for the next publish of any queue (a
stranded packet when traffic stops).

Common setup: 8 DUT worker lcores 14,16,20,22,24,26,28,30, main 18, -O3, 1 packet per WQE, esp_rr with
--group-hash src, NIC decap, --work header (0 us), 128 B at the application (162 B ESP on the wire), --rxd 2048,
--txd 4096 slots per lane, mu_sq_comp_n=128; one SA per group from 8 requester lcores (sources picked by `pick` from
the DUT's --hash-probe). mu_sq at the same layout is the lock-free control.

Blocks:
  L1  contenders per lock at 8 cores: swsq4x2s swsq2x4s swsq1x8s swsq1x8c musq4x2 musq2x4 musq1x8; fixed 8/16/24/32
      Mpps (all cases at one rate, then the next), then a strict search per case
  L2  lock attempts/s: swsq1x8s and musq1x8, --tx-mode immediate vs accumulate at 4/8/16/24 Mpps; strict max of
      swsq1x8s immediate with bursts of 8 and 64, musq1x8 immediate 8
  L3  completion granularity: swsq1x8s immediate, mu_sq_comp_n 16 / 128 / 1024: 16 Mpps fixed + strict max
  L4  missed doorbells: swsq1x8s imm 8, swsq1x8s acc, swsq4x2s acc, swsq1x8c imm 8; 20 short runs each (1 s + 3 s) at
      70 % of the matching strict max, a fresh DUT every run
  L5  latency: swsq1x8s imm, swsq4x2s imm, musq1x8 imm (--db-wqes 0); 0.5 / 2 / 8 Mpps x 2

Pass: steady windows without TX refusals, RX misses or NIC receive-buffer discards, offered >= 98 % of the target.
Strict search: resolution 0.5 (0.25 below 20, 0.1 below 8), ladder 4 x, bisect, 3 passing runs confirm, one rerun
of an isolated failure.

  lockstress.py preflight | dry | pick | smoke | L1 | L2 | L3 | L4 | L5 | all   [--fw-reset]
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
STATE = os.path.join(ROOT, 'state.json')
STRAY = 2
DST = '2.2.2.2'
NREQ = 8
LCORES = [14, 16, 20, 22, 24, 26, 28, 30]
MAIN = 18
APP = f'MUSQ_BUILD=o3 scripts/run.sh --stats-interval 1 --stats-csv {{csv}} --main-lcore {MAIN} '
PROBE = f' --hash-probe 1.1.1.1+32:{DST}'
CAP = 110
REQ = (f'cd {REPO} && scripts/run.sh --role requester --lcores {{lcores}} --doca-mode none --musq-group 0 {{traffic}} '
       '--rxd 8192 --rx-burst 512 --tx-burst 512 --txd 4096 --devargs mprq_en=1,rxqs_min_mprq=1 '
       '--warmup 1 --duration {dur} --rps {rps}')
FLOW_ROWS = ('Flow reorders', 'Flow reorders >= 3', 'Flow max back', 'Flow gap pkts')


class Case:
    """kind swsq | musq; G groups x N lanes; stride (swsq); tx-mode; burst (rx = tx); comp_n; db_wqes (musq)."""

    def __init__(self, kind, G, N, stride=True, txmode='accumulate', burst=None, comp_n=128, dbw=128):
        self.kind, self.G, self.N, self.stride, self.txmode = kind, G, N, stride, txmode
        self.burst, self.comp_n, self.dbw = burst, comp_n, dbw

    @property
    def name(self):
        s = f'{self.kind}{self.G}x{self.N}'
        if self.kind == 'swsq':
            s += 's' if self.stride else 'c'
        s += '-imm' if self.txmode == 'immediate' else '-acc'
        if self.burst:
            s += str(self.burst)
        if self.comp_n != 128:
            s += f'-cn{self.comp_n}'
        if self.kind == 'musq' and self.dbw != 128:
            s += f'-db{self.dbw}'
        return s

    def dut(self, csvp):
        a = [f"--lcores {','.join(map(str, LCORES))} --doca-mode esp_rr --musq-groups {self.G}"
             + (' --group-hash src' if self.G > 1 else '')]  # one group: no hash pipe to place by source
        if self.kind == 'swsq':
            a.append(f'--sw-sq {self.N}' + (' --sw-sq-stride' if self.stride else ''))
        a.append(f'--txd {4096 * self.N} --rxd 2048 --devargs mu_sq_comp_n={self.comp_n}')
        if self.kind == 'musq':
            a.append(f'--db-wqes {self.dbw}')
        a.append('--esp-decap nic' + (PROBE if self.G > 1 else '') + ' --work header --pkts-per-wqe 1')
        if self.txmode != 'accumulate':
            a.append(f'--tx-mode {self.txmode}')
        if self.burst:
            a.append(f'--rx-burst {self.burst} --tx-burst {self.burst}')
        return APP.format(csv=csvp) + ' '.join(a)


SW1x8S = Case('swsq', 1, 8)
L1_CASES = [Case('swsq', 4, 2), Case('swsq', 2, 4), SW1x8S, Case('swsq', 1, 8, stride=False),
            Case('musq', 4, 2), Case('musq', 2, 4), Case('musq', 1, 8)]
L1_RATES = [8, 16, 24, 32]
# Strict-search starts: the 2x cases near finding 44's 67 at 128 B (2 rings); 4 rings above; 1 ring at about the
# single-ring TX of findings 25/31/39 (42.75 mu_sq alone, sw-sq 1x4 34.8 at -O2).
L1_START = {'swsq4x2s-acc': 80, 'swsq2x4s-acc': 66, 'swsq1x8s-acc': 34, 'swsq1x8c-acc': 34,
            'musq4x2-acc': 80, 'musq2x4-acc': 66, 'musq1x8-acc': 38}
IMM8 = Case('swsq', 1, 8, txmode='immediate', burst=8)
IMM64 = Case('swsq', 1, 8, txmode='immediate', burst=64)
MU_IMM8 = Case('musq', 1, 8, txmode='immediate', burst=8)
L2_FIXED = [Case('swsq', 1, 8, txmode='immediate'), SW1x8S, Case('musq', 1, 8, txmode='immediate'),
            Case('musq', 1, 8)]
L2_RATES = [4, 8, 16, 24]
L2_STRICT = [IMM8, IMM64, MU_IMM8]
L3_CASES = [Case('swsq', 1, 8, txmode='immediate', burst=64, comp_n=cn) for cn in (16, 128, 1024)]
L4_CASES = [(IMM8, IMM8), (SW1x8S, SW1x8S), (Case('swsq', 4, 2), Case('swsq', 4, 2)),
            (Case('swsq', 1, 8, stride=False, txmode='immediate', burst=8), IMM8)]  # (case, whose max sets the rate)
L4_REPS = 20
L5_CASES = [Case('swsq', 1, 8, txmode='immediate'), Case('swsq', 4, 2, txmode='immediate'),
            Case('musq', 1, 8, txmode='immediate', dbw=0)]
L5_RATES = [0.5, 2, 8]
SW = ('sw_claims', 'sw_db_rings', 'sw_db_busy', 'sw_comp_calls', 'sw_comp_busy', 'sw_refused', 'sw_nops')
RTT = ('rtt_samples', 'rtt_min', 'rtt_mean', 'rtt_p50', 'rtt_p90', 'rtt_p99', 'rtt_p99.9', 'rtt_p99.99', 'rtt_max')
COLS = (['time', 'block', 'case', 'kind', 'G', 'N', 'stride', 'txmode', 'burst', 'comp_n', 'target_mpps', 'phase',
         'tag', 'duration', 'pass', 'limit', 'whole_run_limit', 'clean', 'steady_windows', 'steady_rx_missed',
         'steady_nic_discards', 'steady_refused', 'offered_mpps', 'forwarded_mpps', 'tx_phy_mpps',
         'refused_whole_run', 'rx_lost_whole_run', 'stranded', 'in_flight_now', 'cpu_avg', 'cpu_max', 'cyc_per_pkt',
         'avg_rx_burst', 'cpu_per_core', 'rx_per_core_mpps', 'final_rx_per_core', 'group_shares', 'lane_shares',
         'placement_ok', 'decap_root', 'decap_ok', 'nic_rx', 'nic_tx', 'nic_rx_discards']
        + [f'{k}_per_s' for k in SW] + [f'final_{k}' for k in SW]
        + ['silent_per_s', 'db_attempts_per_s', 'db_busy_frac', 'comp_attempts_per_s', 'comp_busy_frac',
           'lock_attempts_per_pkt', 'req_sent', 'resp_matched', 'req_lost', 'flow_reorders', 'flow_max_back',
           'sn_reorders', 'db_rechecks', 'pmd_fixed'] + list(RTT))
PCOLS = ['point', 'block', 'case', 'start_mpps', 'max_mpps', 'generator_bound', 'first_fail_mpps', 'first_fail_limit',
         'confirm_runs', 'isolated_failures', 'runs', 'forwarded_mpps', 'cpu_per_core', 'cpu_max', 'db_busy_frac',
         'comp_busy_frac', 'lock_attempts_per_pkt', 'avg_rx_burst', 'tags_at_max']


def log(msg):
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with open(os.path.join(ROOT, 'lockstress.log'), 'a') as f:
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


def sources(G):
    """One source per group, in group order, from `pick` (the DUT's hash probe with --group-hash src)."""
    s = state().get('sources', {}).get(str(G))
    if not s:
        raise C.BlockStop(f'no sources picked for G={G}: run `pick` first')
    return s


def req_cmd(case, rate, dur=7, srcs=None):
    srcs = srcs or sources(case.G)
    traffic = (f'--traffic esp --esp-encap hw --src-ips {",".join(srcs)} --frame-size 162 --dst-ip {DST} '
               '--sport 1025 --dport 12345')
    return REQ.format(lcores=','.join(str(2 + 2 * i) for i in range(NREQ)), traffic=traffic, dur=dur,
                      rps=max(1, round(rate * 1e6 / NREQ)))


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
    return dict(steady_windows=len(plat),
                steady_rx_missed=sum(win[w].get(('port', 'port0', 'rx_missed'), 0) for w in plat),
                steady_nic_discards=sum(win[w].get(('summary', 'port0', 'nic_discards'), 0) for w in plat),
                steady_refused=sum(v for w in plat for (sc, _, m), v in win[w].items()
                                   if sc == 'core' and m == 'tx_drops'))


def verdict(st, offered, rate):
    fails = []
    if st['steady_refused']:
        fails.append('TX')
    if st['steady_rx_missed'] or st['steady_nic_discards']:
        fails.append('RX')
    if offered < 0.98 * rate:
        fails.append('GEN')
    return fails


def placement(case, rxc):
    allrx = sum(rxc) or 1
    g = [rxc[i * case.N:(i + 1) * case.N] for i in range(case.G)]
    gs = [sum(x) / allrx for x in g]
    lanes = [[x / (sum(gg) or 1) for x in gg] for gg in g]
    ok = all(abs(x - 1 / case.G) <= 0.02 for x in gs) and all(abs(x - 1 / case.N) <= 0.02 for ll in lanes for x in ll)
    return '/'.join(f'{x:.3f}' for x in gs), ' | '.join('/'.join(f'{x:.3f}' for x in ll) for ll in lanes), ok


def flow_rows(text):
    out = {}
    for name in FLOW_ROWS:
        rr = [ln for ln in text.splitlines() if '|' in ln and ln.split('|')[0].strip() == name]
        if rr:
            vals = [int(re.match(r'\s*([\d,]+)', c)[1].replace(',', '')) for c in rr[-1].split('|')[1:]
                    if re.match(r'\s*[\d,]+', c)]
            out[name] = max(vals) if name == 'Flow max back' else sum(vals)
    return out


def start_dut(case, dlog, csvp):
    who = C.busy_hosts()
    if who:
        raise C.Fatal('another instance is running, not starting: ' + who)
    C.sqn_guard({'G': case.G})
    if not C.fw_healthy():
        raise C.FwError(f'the NIC firmware is in error before {os.path.basename(dlog)}')
    with open(dlog, 'w') as f:
        dut = subprocess.Popen(case.dut(csvp), shell=True, cwd=REPO, stdin=subprocess.DEVNULL, stdout=f,
                               stderr=subprocess.STDOUT)
    t = time.time()
    while open(dlog, errors='replace').read().count('entering main loop') < len(LCORES):
        if dut.poll() is not None or time.time() - t > 180:
            C.stop(dut)
            if not C.fw_healthy():
                raise C.FwError(f'DUT not ready and the NIC firmware in error, see {dlog}')
            raise C.BlockStop(f'DUT not ready, see {dlog}')
        time.sleep(0.2)
    C.note_sqns(dlog)
    return dut


def run_one(block, case, rate, tag, phase, dur=7):
    dlog, qlog, csvp = (os.path.join(RAW, f'{p}_{tag}.{e}') for p, e in (('dut', 'log'), ('req', 'log'), ('dut', 'csv')))
    C.sh(f'sudo -n rm -f {csvp}')
    dut = start_dut(case, dlog, csvp)
    try:
        time.sleep(1)
        s0d, _ = C.eth_both()
        with open(qlog, 'w') as f:
            reqp = subprocess.Popen(['ssh', '-o', 'BatchMode=yes'] + T.SSH_MUX + [C.REQ, req_cmd(case, rate, dur)],
                                    stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
        t = time.time()
        while C.eth()['rx_packets_phy'] - s0d['rx_packets_phy'] < min(1e6, rate * 1e6):
            if reqp.poll() is not None or time.time() - t > 120:
                raise C.BlockStop(f'{tag}: no traffic, see {qlog}')
            time.sleep(0.5)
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
    qtext = open(qlog, errors='replace').read()
    q = C.parse_requester(qlog)
    fl = flow_rows(qtext)
    cnt = P.counters(dtext)
    rxc = [fin['core'][i].get('rx_packets', 0) for i in fin['ids']]
    gshares, lshares, place_ok = placement(case, rxc)
    nic_rx = s1d['rx_packets_phy'] - s0d['rx_packets_phy']
    nic_tx = s1d['tx_packets_phy'] - s0d['tx_packets_phy']
    disc = sum(s1d.get(k, 0) - s0d.get(k, 0) for k in s1d if 'discard' in k)
    decap_root = cnt.get('esp_decap_root', 0)
    rx_lost = min(nic_rx, decap_root) - tot('rx_packets')
    st = steady(csvp)
    fails = verdict(st, r['offered_mpps'], rate)
    whole = []
    if r['refused_whole_run']:
        whole.append('TX')
    if rx_lost > STRAY:
        whole.append('RX')
    row = dict(time=time.strftime('%F %T'), block=block, case=case.name, kind=case.kind, G=case.G, N=case.N,
               stride=case.stride if case.kind == 'swsq' else '', txmode=case.txmode, burst=case.burst or 32,
               comp_n=case.comp_n, target_mpps=rate, phase=phase, tag=tag, duration=dur, **{'pass': not fails},
               limit='+'.join(fails), whole_run_limit='+'.join(whole), clean=not fails and not whole, **st,
               offered_mpps=r['offered_mpps'], forwarded_mpps=r['forwarded_mpps'], tx_phy_mpps=r['tx_phy_mpps'],
               refused_whole_run=r['refused_whole_run'], rx_lost_whole_run=rx_lost, stranded=fin['stranded'],
               in_flight_now=C.in_flight_now(dlog) if hasattr(C, 'in_flight_now') else '',
               cpu_avg=r['cpu_avg'], cpu_max=r['cpu_max'], cyc_per_pkt=r['cyc_per_pkt'],
               avg_rx_burst=r['avg_rx_burst'], cpu_per_core=r['cpu_per_core'], rx_per_core_mpps=r['rx_per_core_mpps'],
               final_rx_per_core='/'.join(map(str, rxc)), group_shares=gshares, lane_shares=lshares,
               placement_ok=place_ok, decap_root=decap_root, decap_ok=cnt.get('esp_decap_ok', 0), nic_rx=nic_rx,
               nic_tx=nic_tx, nic_rx_discards=disc,
               req_sent=q.get('req_sent', 0), resp_matched=q.get('resp_matched', 0), req_lost=q.get('req_lost', 0),
               flow_reorders=fl.get('Flow reorders', 0), flow_max_back=fl.get('Flow max back', 0),
               sn_reorders=q.get('sn_reorders', 0))
    for k in SW:
        row[f'{k}_per_s'] = r.get(f'{k}_per_s', 0)
        row[f'final_{k}'] = r.get(f'final_{k}', 0)
    for k in RTT:
        row[k] = q.get(k)
    rech = [int(x) for x in re.findall(r'sw-sq: (\d+) doorbell rings by the re-check', dtext)]
    row['db_rechecks'] = sum(rech)
    row['pmd_fixed'] = bool(rech)
    row.update(silent_per_s=0, db_attempts_per_s=0, db_busy_frac=0, comp_attempts_per_s=0, comp_busy_frac=0,
               lock_attempts_per_pkt=0)  # mu_sq: no software lock
    if case.kind == 'swsq':
        claims, rings, dbb = row['sw_claims_per_s'], row['sw_db_rings_per_s'], row['sw_db_busy_per_s']
        calls, cb = row['sw_comp_calls_per_s'], row['sw_comp_busy_per_s']
        # With the fix db_rings also counts the re-check's rings, so a queue's first doorbell attempts are its
        # claims (one publish each): busy / claims, which equals the old busy / (rings + busy + silent) exactly
        # without the fix. silent is then a lower bound.
        silent = max(0.0, claims - rings - dbb)
        fwd = r['forwarded_mpps'] * 1e6
        row.update(silent_per_s=silent, db_attempts_per_s=claims,
                   db_busy_frac=dbb / claims if claims else 0,
                   comp_attempts_per_s=calls + cb, comp_busy_frac=cb / (calls + cb) if calls + cb else 0,
                   lock_attempts_per_pkt=(claims + calls + cb) / fwd if fwd else 0)
    log(f"{block:5s} {case.name:22s} {rate:6.2f} {phase:13s} -> {'PASS' if not fails else 'FAIL ' + row['limit']:10s} "
        f"whole {'+'.join(whole) or '-':6s} off {r['offered_mpps']:6.2f} fwd {r['forwarded_mpps']:6.2f} | refused "
        f"{r['refused_whole_run']} rxlost {rx_lost} disc {disc} stranded {fin['stranded']} | cpu {r['cpu_per_core']} "
        f"burst {r['avg_rx_burst']:.1f}"
        + (f" | db busy {row['db_busy_frac']:.3f} comp busy {row['comp_busy_frac']:.3f} att/pkt "
           f"{row['lock_attempts_per_pkt']:.3f}" if case.kind == 'swsq' else '')
        + (f" | groups {gshares} lanes {lshares}{'' if place_ok else ' PLACEMENT OFF'}")
        + (f" | rtt p50 {row['rtt_p50']} p99.9 {row['rtt_p99.9']} max {row['rtt_max']}" if row.get('rtt_p50') else ''))
    return row


def append(path, cols, row):
    new = not os.path.exists(path)
    with open(path, 'a', newline='') as f:
        w = csv.DictWriter(f, cols, extrasaction='ignore')
        if new:
            w.writeheader()
        w.writerow({k: round(v, 5) if isinstance(v, float) else v for k, v in row.items()})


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


_cache = {}


def run_cached(block, case, rate, tag, phase, dur=7):
    if not _cache:
        _cache.update({r['tag']: r for r in rows_of(RUNS)})
    if tag in _cache:
        row = dict(_cache[tag])
        row['pass'] = row['pass'] == 'True'
        row['clean'] = row['clean'] == 'True'
        return row
    row = attempt(lambda: run_one(block, case, rate, tag, phase, dur))
    append(RUNS, COLS, row)
    _cache[tag] = {k: str(v) for k, v in row.items()}
    time.sleep(2)
    return row


def resolution(rate):
    return 0.5 if rate >= 20 else 0.25 if rate >= 8 else 0.1


def snap(rate, res):
    return round(math.floor(rate / res + 1e-9) * res, 2)


def gen_only(row):
    return set(str(row['limit']).split('+')) - {''} == {'GEN'}


def point(block, case, start):
    """Strict search (as frame-size-2026-11-15 frames.py point()); returns the maximum."""
    pid = case.name
    done = next((p for p in rows_of(POINTS) if p['point'] == pid), None)
    if done:
        return float(done['max_mpps'])
    log(f'{block} point {pid}: start {start} Mpps')
    seq = defaultdict(int)
    results = defaultdict(list)
    isolated = []

    def one(rate, phase):
        seq[rate] += 1
        row = run_cached(block, case, rate, f'{block}_{pid}_r{rate:g}_{seq[rate]}', phase)
        results[rate].append(row)
        return row

    def at(rate, phase):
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

    rate = snap(start, resolution(start))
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
    mean = lambda k: sum(float(r[k] or 0) for r in ok) / len(ok)  # noqa: E731
    cores = [sum(x) / len(x) for x in zip(*([float(v) for v in str(r['cpu_per_core']).split('/')] for r in ok))]
    p = dict(point=pid, block=block, case=pid, start_mpps=start, max_mpps=lo, generator_bound=gen, first_fail_mpps=hi,
             first_fail_limit=fails_hi[0]['limit'] if fails_hi else '', confirm_runs=len(ok),
             isolated_failures=' '.join(isolated), runs=sum(map(len, results.values())),
             forwarded_mpps=mean('forwarded_mpps'), cpu_per_core='/'.join(f'{x:.1f}' for x in cores),
             cpu_max=max(float(r['cpu_max']) for r in ok), db_busy_frac=mean('db_busy_frac'),
             comp_busy_frac=mean('comp_busy_frac'), lock_attempts_per_pkt=mean('lock_attempts_per_pkt'),
             avg_rx_burst=mean('avg_rx_burst'), tags_at_max=' '.join(r['tag'] for r in ok))
    append(POINTS, PCOLS, p)
    log(f"{block} point {pid}: max lossless {lo:g} Mpps{' (generator-bound)' if gen else ''}, first fail {hi:g} "
        f"({p['first_fail_limit']}), cpu {p['cpu_per_core']}, db busy {p['db_busy_frac']:.3f}, comp busy "
        f"{p['comp_busy_frac']:.3f}, {p['runs']} runs{', isolated ' + p['isolated_failures'] if isolated else ''}")
    return lo


def maxima():
    return {p['point']: float(p['max_mpps']) for p in rows_of(POINTS)}


# ---------------------------------------------------------------- blocks

def block_L1():
    for rate in L1_RATES:
        for c in L1_CASES:
            run_cached('L1', c, rate, f'L1_{c.name}_r{rate:g}', 'fixed')
    for c in L1_CASES:
        point('L1', c, L1_START[c.name])


def block_L2():
    for rate in L2_RATES:
        for c in L2_FIXED:
            run_cached('L2', c, rate, f'L2_{c.name}_r{rate:g}', 'fixed')
    mx = maxima()
    for c in L2_STRICT:
        point('L2', c, mx.get('swsq1x8s-acc', 34) if c.kind == 'swsq' else mx.get('musq1x8-acc', 38))


def block_L3():
    mx = maxima()
    for c in L3_CASES:
        run_cached('L3', c, 16, f'L3_{c.name}_r16', 'fixed')
    for c in L3_CASES:
        point('L3', c, mx.get(IMM64.name, mx.get('swsq1x8s-acc', 34)))


def block_L4():
    # The rates of swsq-lock-2026-11-16's L4 (70 % of its maxima), for a like-for-like A/B.
    rates = {'swsq1x8s-imm8': 29.0, 'swsq1x8s-acc': 29.0, 'swsq4x2s-acc': 35.0, 'swsq1x8c-imm8': 29.0}
    log('L4 rates: ' + ', '.join(f'{k} {v:g}' for k, v in rates.items()))
    for rep in range(1, L4_REPS + 1):
        for c, _ in L4_CASES:
            run_cached('L4', c, rates[c.name], f'L4_{c.name}_{rep}', 'repeat', dur=3)


def block_L5():
    for rep in (1, 2):
        for rate in L5_RATES:
            for c in L5_CASES:
                run_cached('L5', c, rate, f'L5_{c.name}_r{rate:g}_{rep}', 'latency')


# ---------------------------------------------------------------- setup and checks

def preflight():
    probs = C.host_problems(None, 'danger51', LCORES + [MAIN], True)
    probs += C.host_problems(C.REQ, 'danger50', [2 + 2 * i for i in range(NREQ)], False)
    who = C.busy_hosts()
    if who:
        probs.append('running: ' + who.replace('\n', ' | '))
    if 'no work to do' not in C.on(None, f'ninja -C {REPO}/build-ppw1-o3 -n').stdout:
        probs.append('danger51: build-ppw1-o3 is stale')
    if 'no work to do' not in C.on(C.REQ, f'ninja -C {REPO}/build-esphw -n').stdout:
        probs.append('danger50: build-esphw is stale')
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


def all_cases():
    seen = {}
    for c in L1_CASES + L2_FIXED + L2_STRICT + L3_CASES + [x for x, _ in L4_CASES] + L5_CASES:
        seen.setdefault(c.name, c)
    return list(seen.values())


def dry():
    fake = {1: ['1.1.1.1'], 2: ['1.1.1.1', '1.1.1.2'], 4: ['1.1.1.1', '1.1.1.2', '1.1.1.3', '1.1.1.4']}
    for c in all_cases():
        d = C.on(None, f'cd {REPO} && {c.dut("/dev/null")} --dry-run')
        print(f'===== {c.name} DUT: rc {d.returncode}\n$ {c.dut("<csv>")}')
        print(d.stdout + d.stderr)
    for G in (1, 2, 4):
        cmd = req_cmd(Case('swsq', G, 8 // G), 8, srcs=fake[G])
        q = C.on(C.REQ, cmd + ' --dry-run')
        print(f'===== requester G={G} (sources from pick; placeholders here): rc {q.returncode}\n$ {cmd}')
        print(q.stdout + q.stderr)


def pick():
    """One DUT start per G in (4, 2), no traffic: the hash probe of 1.1.1.1..32 with --group-hash src; the lowest
    address landing in each group is that group's source."""
    out = {'1': ['1.1.1.1']}
    for G in (4, 2):
        case = Case('swsq', G, 8 // G)
        tag = f'pick_G{G}'
        dlog, csvp = os.path.join(RAW, f'dut_{tag}.log'), os.path.join(RAW, f'dut_{tag}.csv')
        dut = attempt(lambda: start_dut(case, dlog, csvp))
        C.stop(dut)
        groups = re.findall(r'hash probe: (\S+) -> \S+ lands in group (\d+)', open(dlog, errors='replace').read())
        first = {}
        for ip, g in groups:
            first.setdefault(int(g), ip)
        if sorted(first) != list(range(G)):
            raise C.BlockStop(f'pick G={G}: the probe covers groups {sorted(first)} only, see {dlog}')
        out[str(G)] = [first[g] for g in range(G)]
        log(f'pick G={G}: sources {out[str(G)]} (groups 0..{G - 1})')
    set_state(sources=out)


def smoke():
    for c in L1_CASES + [IMM8]:
        row = run_cached('smoke', c, 3.0, f'smoke_{c.name}', 'smoke')
        bad = []
        if row['decap_root'] in (0, '0'):
            bad.append('no decap')
        if not row['clean'] or int(row['stranded']):
            bad.append(f"loss: {row['limit']} / {row['whole_run_limit']}, stranded {row['stranded']}")
        if not row['placement_ok'] or row['placement_ok'] == 'False':
            bad.append(f"placement groups {row['group_shares']} lanes {row['lane_shares']}")
        if int(row['flow_reorders']) or int(row['sn_reorders'] or 0):
            bad.append(f"reorders {row['flow_reorders']} / SN {row['sn_reorders']}")
        if int(row['req_sent']) == 0 or int(row['req_sent']) - int(row['resp_matched']) > max(
                2000, int(row['req_sent']) // 10000):
            bad.append(f"requester sent {row['req_sent']} matched {row['resp_matched']}")
        if c.kind == 'swsq' and str(row.get('pmd_fixed')) != 'True':
            bad.append('the DUT log has no re-check line: not the fixed PMD?')
        if c.kind == 'swsq':
            cl, rg, bz = (float(row[f'final_sw_{k}']) for k in ('claims', 'db_rings', 'db_busy'))
            # with the fix: claims + re-check rings = rings + busy + silent
            if cl <= 0 or rg <= 0 or cl + float(row.get('db_rechecks') or 0) < rg + bz:
                bad.append(f'sw counters claims {cl} rings {rg} busy {bz}')
        if bad:
            raise C.BlockStop(f'smoke {c.name}: ' + '; '.join(bad))
    log('smoke done')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('what', choices=['preflight', 'dry', 'pick', 'smoke', 'L1', 'L2', 'L3', 'L4', 'L5', 'all'])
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
    steps = {'pick': [pick], 'smoke': [smoke], 'L1': [block_L1], 'L2': [block_L2], 'L3': [block_L3],
             'L4': [block_L4], 'L5': [block_L5],
             'all': [pick, smoke, block_L1, block_L2, block_L3, block_L4, block_L5]}[a.what]
    try:
        for fn in steps:
            if fn is pick and state().get('sources'):
                log(f"pick: already done, sources {state()['sources']}")
                continue
            fn()
        log(f'{a.what} done')
    except (C.Fatal, C.BlockStop) as e:
        log(f'STOP: {e}')
        raise SystemExit(2)


if __name__ == '__main__':
    main()
