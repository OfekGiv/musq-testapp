#!/usr/bin/env python3
"""What the software-shared SQ's synchronisation costs, and where the cycles go (2026-11-30).

Every earlier comparison found sw-sq "equal" to mu_sq where the ring's TX limits and 21-37 busy cycles a packet
dearer where the cores limit, without ever showing the mechanism. This campaign isolates the cost three ways
(differences at matched settings, a fit over the TX burst size, hardware counters) on the existing o3el build;
nothing in src/ or in a PMD tree changes.

Blocks (DUT danger51, MUSQ_BUILD=o3el, 1 packet per WQE, accumulate mode, lanes 14,16,20-30, main lcore 18):
  C  calibration without the NIC: linecost (what one contended locked operation costs on this CPU)
  Z  idle baselines: each design up without traffic, perf stat (the counter rates of empty polls)
  K  one 8-queue sw-sq SQ in claims mode, --doca-mode none --steer-src (source i -> queue i); the requester sends
     from k = 1, 2, 4, 8 sources, so k sharers are active on the same SQ; control: plain SQs, same steering.
     TX bursts 8, 16, 32, 64; 3 Mpps per active core (every k) and 8 (k <= 4).
  N  one ring of N = 2, 4, 8 behind the NIC's SN round robin (esp_rr, one SA, NIC decap): sw-sq stride, sw-sq
     claims, mu_sq without --db-wqes; mu_sq --db-wqes 128 at burst 32; the same bursts and per-core rates.
     Two bridge cases at N = 4, burst 32: stride and mu_sq in the configuration of record (elastic loop, recovery,
     SN in the MAC).
  P  sampled runs at six points: perf c2c (which cache lines) and perf record (which instructions); not in the
     cycle tables.
  T  strict maxima in the configuration of record where the cores limit: 2x2 and 2x4, NAT and a 100 ns spin,
     mu_sq without --db-wqes against sw-sq stride; mu_sq --db-wqes 128 at 2x2 NAT and 2x4 spin.

A fixed-rate run is valid when nothing is refused at TX, nothing missed at RX and the generator offered >= 98 %;
an invalid run is repeated once. perf stat counts on the active lane CPUs for 4 s inside the steady part.

  sync.py plan | dry | preflight | smoke | run [--blocks C,Z,K,N,P,T] [--until HH:MM] [--fw-reset]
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
POINTS = os.path.join(ROOT, 'points-T.csv')
LOG = os.path.join(ROOT, 'sync.log')
STRAY = 2
DST = '2.2.2.2'
ESP = 34  # the ESP bytes the requester's NIC adds on the wire
NAT8 = os.path.join(REPO, 'docs/results/heavy1-nat-2026-11-13/nat-table.dst')
REQ_MPRQ = ' --devargs mprq_en=1,rxqs_min_mprq=1'

APP = 'MUSQ_BUILD=o3el scripts/run.sh --stats-interval 1 --stats-csv {csv} --main-lcore 18 '
CPUS = {2: [20, 22], 4: [20, 22, 24, 26], 8: [14, 16, 20, 22, 24, 26, 28, 30]}
DUT_CPUS = CPUS[8] + [18]
REQ_LCORES = [2, 4, 6, 8, 10, 12, 14, 16]
SRC8 = ','.join(f'1.1.1.{i}' for i in range(1, 9))
BURSTS = (8, 16, 32, 64)
RATES = (3, 8)        # Mpps per active core
REPS = 2
KS = (1, 2, 4, 8)     # block K: active sharers
NS = (2, 4, 8)        # block N: queues on the ring
EVENTS = ('mem_load_l3_hit_retired.xsnp_fwd', 'ocr.demand_rfo.l3_hit.snoop_hitm',
          'ocr.demand_data_rd.l3_hit.snoop_hitm', 'mem_inst_retired.lock_loads', 'machine_clears.memory_ordering',
          'instructions', 'cycles')
EV_KEY = {'mem_load_l3_hit_retired.xsnp_fwd': 'hitm_ld', 'ocr.demand_rfo.l3_hit.snoop_hitm': 'hitm_rfo',
          'ocr.demand_data_rd.l3_hit.snoop_hitm': 'hitm_rd', 'mem_inst_retired.lock_loads': 'lock_ld',
          'machine_clears.memory_ordering': 'mclear', 'instructions': 'ins', 'cycles': 'cyc'}
PERF_S = 4
REQ = (f'cd {REPO} && scripts/run.sh --role requester --lcores {{lcores}} --doca-mode none --musq-group 0 {{traffic}} '
       '--rxd 8192 --rx-burst 512 --tx-burst 512 --warmup 1 --duration 7 --rps {rps}')
REQ_ROWS = ('Req sent', 'Resp matched', 'Resp unmatched', 'Req lost', 'Non-response RX', 'RX missed', 'Flow reorders',
            'Flow reorders >= 3', 'Flow max back', 'Flow gap pkts')
RTT_ROWS = {'p50 us': 'rtt_p50', 'p99 us': 'rtt_p99', 'p99.9 us': 'rtt_p999', 'Max us': 'rtt_max'}
SW = ('sw_claims', 'sw_claims_short', 'sw_refused', 'sw_nops', 'sw_db_rings', 'sw_db_busy', 'sw_comp_calls',
      'sw_comp_busy', 'sw_freed')
CORE_M = ('rx_packets', 'tx_packets', 'tx_drops', 'tx_doorbells', 'rx_bursts', 'cycles_used', 'cycles_wasted',
          'work_cycles', 'nf_cycles', 'sn_late') + SW
RE_END = re.compile(r'elastic: group (\d) at the end: (\d+) core\(s\)')
RE_ERR = re.compile(r'elastic: .*(step skipped|refused|not aligned|failed: [1-9])')
COLS = (['time', 'block', 'id', 'design', 'layout', 'n', 'k', 'burst', 'rate_core', 'work', 'target_mpps', 'phase',
         'rep', 'tag', 'perf', 'pass', 'limit', 'whole_run_limit', 'steady_windows', 'steady_rx_missed',
         'steady_refused', 'steady_nic_discards', 'steady_sn_late', 'perf_start_lost', 'offered_mpps', 'forwarded_mpps',
         'steady_nic_tx_mpps', 'refused_whole_run', 'rx_lost_whole_run', 'stranded', 'active_cores', 'cpu_per_core',
         'rx_per_core_mpps', 'cyc_pkt', 'cyc_pkt_max', 'cyc_pkt_mean_cores', 'cyc_per_core', 'work_cyc_pkt',
         'nf_cyc_pkt', 'pkts_per_rx_burst', 'tx_doorbells_per_pkt', 'pkts_per_claim', 'claims_per_s',
         'db_rings_per_claim', 'db_busy_frac', 'comp_calls_per_claim', 'comp_busy_frac', 'claims_short', 'sw_refused',
         'sw_nops', 'perf_s', 'perf_running_min', 'hitm_ld_pkt', 'hitm_rfo_pkt', 'hitm_rd_pkt', 'lock_ld_pkt',
         'mclear_pkt', 'ins_pkt', 'hitm_ld_per_s', 'hitm_rfo_per_s', 'hitm_rd_per_s', 'lock_ld_per_s', 'mclear_per_s',
         'ins_per_s', 'cyc_per_s', 'perf_per_cpu', 'final_rx_per_core', 'group_shares', 'cores_end', 'elastic_errors',
         'nf_miss', 'decap_root', 'decap_ok', 'nic_rx', 'nic_tx', 'req_sent', 'resp_matched', 'matched_pct',
         'req_lost', 'non_response', 'flow_reorders', 'flow_max_back'] + list(RTT_ROWS.values()))
POINT_COLS = ['point', 'layout', 'work', 'design', 'max_mpps', 'first_fail_mpps', 'first_fail_limit', 'forwarded_mpps',
              'cpu_per_core', 'cyc_pkt', 'cyc_pkt_max', 'work_cyc_pkt', 'nf_cyc_pkt', 'hitm_ld_pkt', 'hitm_rfo_pkt',
              'hitm_rd_pkt', 'lock_ld_pkt', 'db_busy_frac', 'comp_busy_frac', 'resolution', 'start_mpps', 'runs']
DEADLINE = [None]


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


# ── the cases ──────────────────────────────────────────────────────────────

def lc(cpus):
    return ','.join(map(str, cpus))


def case_K(design, k, b, r):
    """Block K: 8 queues, source i steered to queue i; k sources send. design: sw (one sw-sq SQ, claims) | plain."""
    q = (f'--doca-mode none --sw-sq 8 --steer-src {SRC8} --pkts-per-wqe 1 --rxd 1024 --txd 32768 '
         '--devargs mu_sq_comp_n=128' if design == 'sw' else
         f'--doca-mode none --musq-group 0 --steer-src {SRC8} --pkts-per-wqe 1 --rxd 1024 --txd 4096')
    return dict(block='K', id=f'K_{design}_k{k}_b{b}_r{r}', design='swsq-claims' if design == 'sw' else 'plain',
                layout='1x8 claims' if design == 'sw' else '8 SQs', n=8, k=k, burst=b, rate_core=r, work='header',
                rate=k * r, ready=8, groups=1 if design == 'sw' else 0, esp=False, active=CPUS[8][:k],
                dut=f'--lcores {lc(CPUS[8])} {q} --rx-burst {b} --tx-burst {b} --work header',
                req=REQ.format(lcores=lc(REQ_LCORES[:k]), rps=round(r * 1e6),
                               traffic=f'--traffic udp --frame-size 128 --dst-ip {DST} --sport 1025 --dport 12345'))


N_DESIGN = {'stride': ('swsq-stride', '--sw-sq {n} --sw-sq-stride'), 'claims': ('swsq-claims', '--sw-sq {n}'),
            'musq': ('musq', ''), 'musqdb': ('musq-db128', '--db-wqes 128')}
REC = ' --elastic --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300 --sn-source mac --elastic-start {n}'


def req_esp(srcs, rate):
    """The template's 16 source ports, so that the requester's RSS spreads the responses over its lcores. (The first
    version sent one connection per SA: all responses came back to one requester lcore, which takes about 8.4 Mpps;
    the smoke stopped on 70 % matched at 12 Mpps. Changed with the user's OK, 2026-11-30 19:40. The DUT's steering
    does not look at the ports.)"""
    return REQ.format(lcores=lc(REQ_LCORES), rps=round(rate * 1e6 / len(REQ_LCORES)),
                      traffic=(f"--traffic esp --esp-encap hw --src-ips {','.join(srcs)} --frame-size {128 + ESP} "
                               f'--dst-ip {DST} --sport 1025-1040 --dport 12345 --rx-steer rss' + REQ_MPRQ))


def case_N(design, n, b, r, rec=False):
    """Block N: one ring of n queues behind the NIC's SN round robin, one SA; rec = the configuration of record."""
    name, opt = N_DESIGN[design]
    return dict(block='N', id=f"N_{design}{'rec' if rec else ''}_n{n}_b{b}_r{r}", design=name + ('-rec' if rec else ''),
                layout=f'1x{n}', n=n, k=n, burst=b, rate_core=r, work='header', rate=n * r, ready=n, groups=1,
                esp=True, active=CPUS[n], elastic=rec,
                dut=(f'--lcores {lc(CPUS[n])} --doca-mode esp_rr --musq-groups 1 --pkts-per-wqe 1 --rxd 1024 '
                     f'--txd {4096 * n} --devargs mu_sq_comp_n=128 --esp-decap nic {opt.format(n=n)} --rx-burst {b} '
                     f'--tx-burst {b}' + (REC.format(n=n) if rec else '') + ' --work header').replace('  ', ' '),
                req=req_esp(['1.1.1.1'], n * r))


T_WORK = {'nat': f' --nf nat --nf-pop-file {NAT8} --work header', 'spin': ' --work fixed:100'}
T_SRCS = ['1.1.1.1', '1.1.1.7']  # groups 0 and 1 by the source hash (findings 63, 65)
T_REC = (' --hash-probe 1.1.1.1+16:2.2.2.2 --buckets 64 --elastic --sn-recovery on --sn-guard-ms 10 '
         '--sn-idle-pad-us 300 --esp-decap nic --sn-source mac --elastic-start {n},{n}')
# The known maxima the searches start from: findings 43 (2x2 NAT), 65 (2x4 NAT), 35 (the 100 ns spin).
T_POINTS = [('2x2', 'nat', 'musq', 58), ('2x2', 'nat', 'stride', 52), ('2x2', 'nat', 'musqdb', 58),
            ('2x2', 'spin', 'musq', 22.5), ('2x2', 'spin', 'stride', 21.25),
            ('2x4', 'spin', 'musq', 44.5), ('2x4', 'spin', 'stride', 41), ('2x4', 'spin', 'musqdb', 44.5),
            ('2x4', 'nat', 'musq', 72), ('2x4', 'nat', 'stride', 72)]


def case_T(layout, work, design, rate):
    n = int(layout[2])
    name, opt = N_DESIGN[design]
    return dict(block='T', id=f'T_{layout}_{work}_{design}', design=name, layout=layout, n=n, k=n, burst=32,
                rate_core=round(rate / (2 * n), 3), work=work, rate=rate, ready=2 * n, groups=2, esp=True,
                active=CPUS[2 * n], elastic=True,
                dut=(f'--lcores {lc(CPUS[2 * n])} --musq-groups 2 --doca-mode esp_rr --group-hash src --pkts-per-wqe 1 '
                     f'--rxd 1024 --txd {4096 * n} --devargs mu_sq_comp_n=128 {opt.format(n=n)}'.rstrip()
                     + T_REC.format(n=n) + T_WORK[work]),
                req=req_esp(T_SRCS, rate))


def case_Z(c):
    return dict(c, block='Z', id='Z_' + c['id'], rate=0, rate_core=0, idle=True)


def k_cases():
    out = []
    for r in RATES:
        for b in BURSTS:
            for k in KS:
                if r == 8 and k == 8:
                    continue  # 64 Mpps is beyond one ring
                out += [case_K('sw', k, b, r), case_K('plain', k, b, r)]
    return out


def n_cases():
    out = []
    for r in RATES:
        for b in BURSTS:
            for n in NS:
                if r == 8 and n == 8:
                    continue
                out += [case_N(d, n, b, r) for d in ('stride', 'claims', 'musq')]
                if b == 32:
                    out.append(case_N('musqdb', n, b, r))
                    if n == 4:
                        out += [case_N('stride', n, b, r, rec=True), case_N('musq', n, b, r, rec=True)]
    return out


def z_cases():
    return [case_Z(c) for c in (case_K('sw', 8, 32, 3), case_K('plain', 8, 32, 3), case_N('stride', 8, 32, 3),
                                case_N('claims', 8, 32, 3), case_N('musq', 8, 32, 3))]


def p_cases():
    pts = [case_K('sw', 8, 32, 3), case_K('plain', 8, 32, 3), case_N('stride', 8, 32, 3), case_N('claims', 8, 32, 3),
           case_N('musq', 8, 32, 3), case_N('stride', 4, 32, 8)]
    return [dict(c, block='P', id=f"P_{mode}_{c['id']}", perf=mode) for c in pts for mode in ('c2c', 'record')]


def dut_cmd(c, csvp):
    return APP.format(csv=csvp) + c['dut']


# ── parsing ────────────────────────────────────────────────────────────────

def cells_int(row):
    return [int(m[1].replace(',', '')) for m in (re.match(r'\s*([\d,]+)', x) for x in row.split('|')[1:]) if m]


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
            cells = [x.strip() for x in ln.split('|')]
            if cells and cells[0] in RTT_ROWS and len(cells) > 1:
                out[RTT_ROWS[cells[0]]] = None if cells[1] == '-' else float(cells[1].replace(',', ''))
    return out


def windows(csv_path):
    win, secs, tend = defaultdict(lambda: defaultdict(dict)), {}, {}
    with open(csv_path) as f:
        for x in csv.reader(f):
            if len(x) != 11 or x[4] != '0':
                continue
            w = int(x[1])
            secs[w] = float(x[3])
            tend[w] = float(x[0])
            win[w][(x[5], x[6])][x[7]] = int(x[9])
    off = {w: win[w][('summary', 'port0')].get('offered_pps', 0) / secs[w] for w in win}
    top = max(off.values()) if off else 0
    plat = [w for w in sorted(win) if top and off[w] >= 0.98 * top]
    plat = plat[1:-1] if len(plat) >= 4 else plat
    return win, secs, plat, tend


def per_core(csv_path):
    """The steady windows' per-core sums: {cpu: {metric: count}}, their length in seconds, the verdict counters and
    the steady windows that missed packets at RX as (start, end, packets), in the clock of the CSV (whole seconds)."""
    win, secs, plat, tend = windows(csv_path)
    ids = sorted({i for w in win for s, i in win[w] if s == 'core'}, key=lambda i: int(re.sub(r'\D', '', i) or 0))
    out = {int(re.sub(r'\D', '', i)): {m: sum(win[w][('core', i)].get(m, 0) for w in plat) for m in CORE_M}
           for i in ids}
    st = dict(steady_windows=len(plat),
              steady_rx_missed=sum(win[w][('port', 'port0')].get('rx_missed', 0) for w in plat),
              steady_refused=sum(v['tx_drops'] for v in out.values()),
              steady_nic_discards=sum(win[w][('summary', 'port0')].get('nic_discards', 0) for w in plat),
              steady_sn_late=sum(v['sn_late'] for v in out.values()))
    missed_at = [(tend[w] - secs[w], tend[w], win[w][('port', 'port0')].get('rx_missed', 0)) for w in plat
                 if win[w][('port', 'port0')].get('rx_missed', 0)]
    return out, sum(secs[w] for w in plat) or 1, st, missed_at


def perf_start_loss(st, missed_at, t0):
    """Starting perf stat stalls each lane CPU for about 130 us, which overflows a 1024-entry RX queue from about
    8 Mpps a core (block K: 4-57 packets, always in the second perf started, plain SQs and sw-sq alike). A loss of
    under 100 packets confined to that second does not invalidate a K or N run; it is recorded in perf_start_lost
    (user's OK, 2026-11-30 20:26). Returns the packets, or 0 when the loss is anything else."""
    n = st['steady_rx_missed']
    if not 0 < n < 100 or st['steady_nic_discards'] > STRAY or st['steady_refused']:
        return 0
    return n if all(a - 1.0 <= t0 <= b + 1.5 for a, b, _ in missed_at) else 0


def perf_parse(path):
    """perf stat -x, -A: {cpu: {key: count}}, the measured seconds and the lowest share of time an event counted."""
    out, secs, running = defaultdict(dict), None, 100.0
    for ln in open(path, errors='replace'):
        x = ln.strip().split(',')
        if len(x) < 6:
            continue
        ev = x[3].split(' ')[0]
        if ev == 'duration_time':
            secs = float(x[1]) / 1e9
            continue
        if ev not in EV_KEY or not x[0].startswith('CPU'):
            continue
        try:
            out[int(x[0][3:])][EV_KEY[ev]] = float(x[1])
            running = min(running, float(x[5]))
        except ValueError:
            running = 0.0
    return out, secs, running


def measures(c, cores, secs, perf):
    """Per-packet figures over the active cores (the cores that took >= 1 % of the packets)."""
    allrx = sum(v['rx_packets'] for v in cores.values()) or 1
    act = [cpu for cpu, v in cores.items() if v['rx_packets'] >= 0.01 * allrx]
    s = lambda m: sum(cores[cpu][m] for cpu in act)  # noqa: E731
    pk = s('rx_packets') or 1
    cyc = {cpu: cores[cpu]['cycles_used'] / cores[cpu]['rx_packets'] for cpu in act}
    busy = {cpu: 100 * v['cycles_used'] / ((v['cycles_used'] + v['cycles_wasted']) or 1) for cpu, v in cores.items()}
    claims = s('sw_claims')
    dbt = s('sw_db_rings') + s('sw_db_busy')
    cpt = s('sw_comp_calls') + s('sw_comp_busy')
    out = dict(active_cores=len(act), cpu_per_core='/'.join(f'{busy[cpu]:.1f}' for cpu in sorted(cores)),
               rx_per_core_mpps='/'.join(f"{cores[cpu]['rx_packets'] / secs / 1e6:.2f}" for cpu in sorted(cores)),
               cyc_pkt=s('cycles_used') / pk, cyc_pkt_max=max(cyc.values(), default=0),
               cyc_pkt_mean_cores=sum(cyc.values()) / len(cyc) if cyc else 0,
               cyc_per_core='/'.join(f'{cyc[cpu]:.1f}' for cpu in sorted(cyc)), work_cyc_pkt=s('work_cycles') / pk,
               nf_cyc_pkt=s('nf_cycles') / pk, pkts_per_rx_burst=pk / (s('rx_bursts') or 1),
               tx_doorbells_per_pkt=s('tx_doorbells') / pk, pkts_per_claim=s('tx_packets') / claims if claims else '',
               claims_per_s=claims / secs, db_rings_per_claim=s('sw_db_rings') / claims if claims else '',
               db_busy_frac=s('sw_db_busy') / dbt if dbt else '',
               comp_calls_per_claim=s('sw_comp_calls') / claims if claims else '',
               comp_busy_frac=s('sw_comp_busy') / cpt if cpt else '', claims_short=s('sw_claims_short'),
               sw_refused=s('sw_refused'), sw_nops=s('sw_nops'))
    if perf:
        pc, psecs, running = perf
        psecs = psecs or PERF_S
        pps = pk / secs  # the active cores' packets a second in the steady windows
        tot = {key: sum(pc.get(cpu, {}).get(key, 0) for cpu in (c['active'] if c.get('idle') else act))
               for key in EV_KEY.values()}
        out.update(perf_s=psecs, perf_running_min=running,
                   perf_per_cpu=';'.join(f"{cpu}:" + '/'.join(f"{pc[cpu].get(key, 0):.0f}" for key in EV_KEY.values())
                                         for cpu in sorted(pc)))
        for key in EV_KEY.values():
            out[f'{key}_per_s'] = tot[key] / psecs
            if key != 'cyc' and not c.get('idle'):
                out[f'{key}_pkt'] = tot[key] / psecs / pps
    return out


# ── one run ────────────────────────────────────────────────────────────────

def perf_start(c, tag):
    """perf on the active lane CPUs inside the steady part. stat counts (no sampling); c2c and record sample for 3 s
    into a file that is turned into text and removed after the run."""
    mode = c.get('perf', 'stat')
    cpus = lc(c['active'])
    if mode == 'stat':
        out = os.path.join(RAW, f'perf_{tag}.csv')
        cmd = f"sudo -n perf stat -x, -A -C {cpus} -e {','.join(EVENTS)},duration_time -- sleep {PERF_S} 2> {out}"
    elif mode == 'c2c':
        out = os.path.join(RAW, f'c2c_{tag}.data')
        cmd = f'sudo -n perf c2c record --all-user -C {cpus} -o {out} -- sleep 3 > {out}.log 2>&1'
    else:
        out = os.path.join(RAW, f'rec_{tag}.data')
        cmd = f'sudo -n perf record -C {cpus} -e cycles:ppu -c 400009 -o {out} -- sleep 3 > {out}.log 2>&1'
    return mode, out, subprocess.Popen(cmd, shell=True, stdin=subprocess.DEVNULL)


def perf_text(mode, out, dso_hint='mlx5'):
    """Sampled data -> text reports next to it; the data file goes."""
    txt = out[:-5] + '.txt'
    if mode == 'c2c':
        C.sh(f'sudo -n perf c2c report -i {out} --stdio -d lcl --double-cl > {txt} 2> {txt}.err; '
             f'sudo -n perf c2c report -i {out} --stdio --stats > {out[:-5]}.stats.txt 2>> {txt}.err')
    else:
        C.sh(f'sudo -n perf report -i {out} --stdio --sort dso,symbol 2> {txt}.err | head -120 > {txt}; '
             f'sudo -n perf annotate -i {out} --stdio 2>> {txt}.err | head -6000 > {out[:-5]}.annotate.txt')
    C.sh(f'sudo -n rm -f {out}')


def run_one(c, rate, tag, phase='main', rep=1, perf=True):
    if DEADLINE[0] and time.time() > DEADLINE[0]:
        raise C.Deadline('deadline reached')
    idle = c.get('idle', False)
    dlog, qlog, csvp = (os.path.join(RAW, f'{p}_{tag}.{e}') for p, e in (('dut', 'log'), ('req', 'log'), ('dut', 'csv')))
    C.sh(f'sudo -n rm -f {csvp}')
    who = C.busy_hosts()
    if who:
        raise C.Fatal('another instance is running, not starting: ' + who)
    C.sqn_guard({'G': max(1, c['groups'])})
    if not C.fw_healthy():
        raise C.FwError(f'the NIC firmware is in error before {tag}')
    req = c['req'] if rate == c['rate'] else req_esp(T_SRCS, rate)  # block T: the search changes the rate
    pf, perf_t0 = None, 0.0
    with open(dlog, 'w') as f:
        dut = subprocess.Popen(dut_cmd(c, csvp), shell=True, cwd=REPO, stdin=subprocess.DEVNULL, stdout=f,
                               stderr=subprocess.STDOUT)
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
        if idle:
            time.sleep(1)
            pf = perf_start(c, tag)
            pf[2].wait()
            a = b = s1d = C.eth()
            a = dict(a, t=a['t'] - 1)
        else:
            with open(qlog, 'w') as f:
                reqp = subprocess.Popen(['ssh', '-o', 'BatchMode=yes'] + T.SSH_MUX + [C.REQ, req],
                                        stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
            t = time.time()
            while C.eth()['rx_packets_phy'] - s0d['rx_packets_phy'] < min(1e6, rate * 1e6):
                if reqp.poll() is not None or time.time() - t > 120:
                    raise C.BlockStop(f'{tag}: no traffic, see {qlog}')
                time.sleep(0.5)
            time.sleep(1)
            if perf:
                perf_t0 = time.time()
                pf = perf_start(c, tag)
            time.sleep(1)
            a = C.eth()
            time.sleep(2)
            b = C.eth()
            rc = reqp.wait()
            if rc:
                raise C.BlockStop(f'{tag}: requester exited {rc}, see {qlog}')
            if pf:
                pf[2].wait()
            time.sleep(1.5)
            s1d, _ = C.eth_both()
    finally:
        C.stop(dut)
        if pf and pf[2].poll() is None:
            pf[2].wait()
    if not C.fw_healthy():
        raise C.FwError(f'the NIC firmware went into error during {tag}')
    perf_res = None
    if pf and pf[0] == 'stat':
        perf_res = perf_parse(pf[1])
    elif pf:
        perf_text(pf[0], pf[1])
    dtext = open(dlog, errors='replace').read()
    row = dict(time=time.strftime('%F %T'), block=c['block'], id=c['id'], design=c['design'], layout=c['layout'],
               n=c['n'], k=c['k'], burst=c['burst'], rate_core=c['rate_core'], work=c['work'], target_mpps=rate,
               phase=phase, rep=rep, tag=tag, perf=pf[0] if pf else '')
    if idle:
        pc, psecs, running = perf_res
        row.update(pass_=True, limit='', whole_run_limit='', perf_s=psecs, perf_running_min=running,
                   active_cores=0, **{f'{key}_per_s': sum(pc.get(cpu, {}).get(key, 0) for cpu in c['active']) / psecs
                                      for key in EV_KEY.values()})
        row['pass'] = row.pop('pass_')
        log(f"{c['id']:26s} idle: per second on {len(c['active'])} CPUs: HITM loads {row['hitm_ld_per_s']:.0f}, RFO "
            f"HITM {row['hitm_rfo_per_s']:.0f}, locked loads {row['lock_ld_per_s']:.0f}, counting "
            f'{running:.0f} % of the time')
        return row, dtext
    r = C.parse_app(csvp)
    fin = C.final_totals(csvp)
    cores, secs, st, missed_at = per_core(csvp)
    q = req_parse(open(qlog, errors='replace').read())
    cnt = P.counters(dtext)
    rxc = [fin['core'][i].get('rx_packets', 0) for i in fin['ids']]
    allrx = sum(rxc) or 1
    nic_rx = s1d['rx_packets_phy'] - s0d['rx_packets_phy']
    nic_tx = s1d['tx_packets_phy'] - s0d['tx_packets_phy']
    decap_root = cnt.get('esp_decap_root', 0)
    stranded = sum(fin['core'][i].get('tx_packets', 0) for i in fin['ids']) - fin['phy_tx']
    rx_lost = (min(nic_rx, decap_root) if c['esp'] else nic_rx) - sum(rxc)
    late = sum(fin['core'][i].get('sn_late', 0) for i in fin['ids'])
    fails = []
    if st['steady_refused']:
        fails.append('TX')
    stall = (perf_start_loss(st, missed_at, perf_t0) if c['block'] in ('K', 'N') and pf and pf[0] == 'stat' else 0)
    if (st['steady_rx_missed'] and not stall) or st['steady_nic_discards'] > STRAY:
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
    if (abs(stranded) if c['esp'] else stranded) > STRAY:
        whole.append('DROP')
    ends = {int(g): int(n) for g, n in RE_END.findall(dtext)}
    per = len(rxc) // max(1, c['groups'])
    gs = [sum(rxc[i * per:(i + 1) * per]) / allrx for i in range(max(1, c['groups']))]
    matched = q.get('Resp matched', 0)
    row.update(pass_=not fails, limit='+'.join(fails), whole_run_limit='+'.join(whole), **st,
               perf_start_lost=stall or '', offered_mpps=r['offered_mpps'], forwarded_mpps=r['forwarded_mpps'],
               steady_nic_tx_mpps=(b['tx_packets_phy'] - a['tx_packets_phy']) / (b['t'] - a['t']) / 1e6,
               refused_whole_run=r['refused_whole_run'], rx_lost_whole_run=rx_lost, stranded=stranded,
               **measures(c, cores, secs, perf_res), final_rx_per_core='/'.join(map(str, rxc)),
               group_shares='/'.join(f'{x:.3f}' for x in gs),
               cores_end='/'.join(str(ends[g]) for g in sorted(ends)), elastic_errors=len(RE_ERR.findall(dtext)),
               nf_miss=sum(fin['core'][i].get('nf_miss', 0) for i in fin['ids']), decap_root=decap_root,
               decap_ok=cnt.get('esp_decap_ok', 0), nic_rx=nic_rx, nic_tx=nic_tx, req_sent=q.get('Req sent', 0),
               resp_matched=matched, matched_pct=100.0 * matched / q['Req sent'] if q.get('Req sent') else 0,
               req_lost=q.get('Req lost', 0), non_response=q.get('Non-response RX', 0),
               flow_reorders=q.get('Flow reorders', 0), flow_max_back=q.get('Flow max back', 0),
               **{k: q.get(k) for k in RTT_ROWS.values()})
    row['pass'] = row.pop('pass_')
    hit = (f" | per pkt: HITM ld {row['hitm_ld_pkt']:.3f} rfo {row['hitm_rfo_pkt']:.3f} rd {row['hitm_rd_pkt']:.3f} "
           f"locked {row['lock_ld_pkt']:.3f}, counting {row['perf_running_min']:.0f} %" if perf_res else '')
    log(f"{c['id']:26s} {rate:6.2f} #{rep} {phase:7s} -> {'PASS' if not fails else 'FAIL ' + row['limit']:9s} whole-run "
        f"{'+'.join(whole) or '-':6s} off {r['offered_mpps']:6.2f} fwd {r['forwarded_mpps']:6.2f} | cyc/pkt "
        f"{row['cyc_pkt']:.1f} (max {row['cyc_pkt_max']:.1f}) on {row['active_cores']} cores, cpu {row['cpu_per_core']}"
        f" | pkts/claim {row['pkts_per_claim'] and round(row['pkts_per_claim'], 1)} db busy "
        f"{row['db_busy_frac'] and round(row['db_busy_frac'], 3)}{hit} | matched {row['matched_pct']:.2f} % reorders "
        f"{row['flow_reorders']}")
    return row, dtext


def append(row, path=RUNS, cols=COLS):
    new = not os.path.exists(path)
    with open(path, 'a', newline='') as f:
        w = csv.DictWriter(f, cols, extrasaction='ignore')
        if new:
            w.writeheader()
        w.writerow({k: round(v, 5) if isinstance(v, float) else v for k, v in row.items()})


def rows_of(path=RUNS):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


def done(tag):
    return next((r for r in rows_of() if r['tag'] == tag), None)


def attempt(fn):
    for k in range(3):
        try:
            return fn()
        except C.FwError as e:
            if k == 2 or not C.sqn['reset']:
                raise C.Fatal(str(e))
            log(f'retry after a firmware reset: {e}')
            C.fw_reset()


def run_at(c, rate, rep, phase='main', perf=True, tag=None):
    tag = tag or f"{c['id']}_{rep}"
    prev = done(tag)
    if prev:
        return dict(prev, pass_=prev['pass'] == 'True')
    row, _ = attempt(lambda: run_one(c, rate, tag, phase, rep, perf))
    append(row)
    time.sleep(1)
    return dict(row, pass_=row['pass'])


# ── checks ─────────────────────────────────────────────────────────────────

def preflight():
    probs = C.host_problems(None, 'danger51', DUT_CPUS, True)
    probs += C.host_problems(C.REQ, 'danger50', REQ_LCORES, False)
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
    if C.on(None, 'sudo -n perf stat -x, -C 14 -e ' + ','.join(EVENTS) + ' -- sleep 0.1').returncode:
        probs.append('danger51: perf stat does not take the event list')
    free = int(C.on(None, f"df --output=avail -BG {ROOT} | tail -1").stdout.strip().rstrip('G') or 0)
    if free < 6:
        probs.append(f'danger51: {free} GB free on the results file system (the run needs about 1)')
    for p in probs:
        log('preflight: ' + p)
    if not probs:
        log('preflight: both hosts ready')
    return probs


def all_forms():
    """One case per distinct command line shape (the rate and burst vary within a shape)."""
    forms = [case_K('sw', 2, 32, 3), case_K('plain', 2, 32, 3), case_K('sw', 8, 8, 3)]
    forms += [case_N(d, n, 32, 3) for n in NS for d in ('stride', 'claims', 'musq', 'musqdb')]
    forms += [case_N('stride', 4, 32, 3, rec=True), case_N('musq', 4, 32, 3, rec=True), case_N('stride', 8, 64, 3)]
    forms += [case_T(lay, w, d, e) for lay, w, d, e in T_POINTS]
    return forms


def dry():
    bad = 0
    for c in all_forms():
        d = C.on(None, f'cd {REPO} && {dut_cmd(c, "/dev/null")} --dry-run')
        q = C.on(C.REQ, c['req'] + ' --dry-run')
        for who, cmd, res in (('DUT', dut_cmd(c, '<csv>'), d), ('requester', c['req'], q)):
            bad += res.returncode != 0
            print(f"===== {c['id']} {who}: rc {res.returncode}\n$ {cmd}")
            print((res.stdout + res.stderr).strip()[-1100:])
    print(f'dry runs failed: {bad}')
    return bad


def plan(per_run=14.0):
    nk, nn = len(k_cases()) * REPS, len(n_cases()) * REPS
    nt = 0
    for lay, w, d, e in T_POINTS:
        res = resolution(e)
        nt += 9
        print(f'T {lay} {w:4s} {d:7s}: strict search from {e:g} Mpps, resolution {res:g}, ladder {4 * res:g}, 3 of 3')
    print(f'K: {len(k_cases())} points x {REPS} = {nk} runs (k {KS}, bursts {BURSTS}, {RATES} Mpps a core)')
    print(f'N: {len(n_cases())} points x {REPS} = {nn} runs (N {NS}, the same bursts and rates)')
    print(f'Z: {len(z_cases())} idle runs; P: {len(p_cases())} sampled runs; smoke: {len(smoke_list())} runs')
    total = nk + nn + nt + len(z_cases()) + len(p_cases()) + len(smoke_list())
    print(f'T: {len(T_POINTS)} searches, about {nt} runs')
    print(f'about {total} runs, {total * per_run / 3600:.1f} h at {per_run:.0f} s a run (+ firmware resets, block C)')
    return total


# ── smoke ──────────────────────────────────────────────────────────────────

def smoke_list():
    s = [(case_K('sw', 2, 32, 3), True), (case_K('sw', 2, 32, 3), False), (case_K('plain', 2, 32, 3), True),
         (case_K('sw', 8, 8, 3), True)]
    s += [(case_N(d, 4, 32, 3), True) for d in ('stride', 'claims', 'musq', 'musqdb')]
    s += [(case_N('stride', 8, 64, 3), True), (case_N('stride', 4, 32, 3, rec=True), True),
          (case_N('musq', 4, 32, 3, rec=True), True)]
    s += [(case_T('2x2', 'nat', 'stride', 26), True), (case_T('2x2', 'nat', 'musq', 26), True),
          (case_T('2x4', 'spin', 'stride', 20), True), (case_T('2x4', 'spin', 'musqdb', 20), True)]
    return s


def check(c, row):
    """What a smoke run must show. Returns the problems."""
    bad = []
    if row['limit'] or row['whole_run_limit']:
        bad.append(f"not lossless: steady {row['limit'] or '-'}, whole run {row['whole_run_limit'] or '-'}")
    want = c['k'] if c['block'] == 'K' else c['ready']
    if row['active_cores'] != want:
        bad.append(f"{row['active_cores']} cores received, {want} expected (rx/core {row['final_rx_per_core']})")
    if c['esp'] and (row['decap_root'] == 0 or row['decap_root'] != row['decap_ok']):
        bad.append(f"decap root {row['decap_root']} ok {row['decap_ok']}")
    if c['work'] != 'spin' and (row['req_sent'] == 0 or row['req_sent'] - row['resp_matched'] >
                                max(2000, row['req_sent'] // 10000)):
        bad.append(f"requester sent {row['req_sent']}, matched {row['resp_matched']}")
    sw = c['design'].startswith('swsq')
    if sw != bool(row['claims_per_s']):
        bad.append(f"sw-sq claims a second: {row['claims_per_s']}")
    # A claim is one send pass: a full burst, or what the --tx-drain-us timer (100 us) found in the buffer, which is
    # 1 pass in 10 at 3 Mpps a core. (The first version asked for the burst +- 5 % and stopped the first smoke run at
    # 30.0 of 32; changed with the user's OK, 2026-11-30 19:22.)
    if sw and not c.get('elastic') and not 0.75 * c['burst'] <= row['pkts_per_claim'] <= 1.001 * c['burst']:
        bad.append(f"{row['pkts_per_claim']:.1f} packets a claim, the burst is {c['burst']}")
    if c['design'].startswith(('swsq-stride', 'musq')) and c['work'] != 'spin' and row['flow_reorders']:
        bad.append(f"{row['flow_reorders']} flow reorders")
    if row['perf'] == 'stat' and row['perf_running_min'] < 99.9:
        bad.append(f"perf counted {row['perf_running_min']} % of the time (events multiplexed)")
    if c['groups'] == 2:
        sh = [float(x) for x in row['group_shares'].split('/')]
        if any(abs(x - 0.5) > 0.03 for x in sh):
            bad.append(f"group shares {row['group_shares']}")
    if c.get('elastic') and (row['elastic_errors'] or row['cores_end'] != '/'.join([str(c['n'])] * c['groups'])):
        bad.append(f"elastic: cores at the end {row['cores_end']}, errors {row['elastic_errors']}")
    return bad


def smoke():
    failed, ab = [], {}
    for c, perf in smoke_list():
        tag = f"smoke_{c['id']}{'' if perf else '_noperf'}"
        row = run_at(c, c['rate'], 1, 'smoke', perf, tag)
        if c['id'] == 'K_sw_k2_b32_r3':
            ab[perf] = float(row['cyc_pkt'])
        for k in ('active_cores', 'decap_root', 'decap_ok', 'req_sent', 'resp_matched', 'flow_reorders',
                  'elastic_errors'):
            row[k] = int(float(row[k] or 0))
        for k in ('claims_per_s', 'pkts_per_claim', 'perf_running_min'):
            row[k] = float(row.get(k) or 0)
        bad = check(c, row)
        if bad:
            failed.append(tag)
            log(f"SMOKE FAIL {tag}: {'; '.join(bad)}")
            break
        log(f'smoke {tag}: OK')
    if len(ab) == 2:
        d = 100 * (ab[True] - ab[False]) / ab[False]
        log(f'smoke: perf stat on / off: {ab[True]:.2f} / {ab[False]:.2f} cycles a packet ({d:+.2f} %)')
        if abs(d) > 1:
            failed.append('perf stat changes the cycles by more than 1 %')
    set_state(smoke_failed=failed)
    log(f'smoke done: {len(failed)} failed {failed}')
    return failed


# ── the blocks ─────────────────────────────────────────────────────────────

def block_C():
    """What one locked operation costs alone and on a line other cores write (no NIC, a few seconds)."""
    exe = os.path.join(RAW, 'linecost')
    r = C.sh(f"g++ -O2 -std=c++17 -pthread -o {exe} {os.path.join(HERE, 'linecost.cpp')}")
    if r.returncode:
        raise C.BlockStop('linecost does not compile: ' + r.stderr[-400:])
    who = C.busy_hosts()
    if who:
        raise C.Fatal('another instance is running, not starting: ' + who)
    out = os.path.join(ROOT, 'linecost.csv')
    sets = [('1 core', [20]), ('2 cores', [20, 22]), ('4 cores', CPUS[4]), ('8 cores', CPUS[8]),
            ('2 cores two sockets', [20, 21])]  # no comma: the name is a CSV field
    with open(out, 'w') as f:
        f.write('cores,cpus,op,think_cycles,ops_per_core,median_cycles,mean_cycles,p10_cycles,p90_cycles\n')
        for name, cpus in sets:
            for think in (2000, 20000):
                r = C.sh(f'{exe} {lc(cpus)} {think} 1.0')
                if r.returncode:
                    raise C.BlockStop(f'linecost failed on {cpus}: {r.stderr[-300:]}')
                for ln in r.stdout.strip().splitlines():
                    f.write(f'{name},{lc(cpus).replace(",", " ")},{ln}\n')
                    log(f'linecost {name:22s} think {think:5d}: {ln}')
    log(f'block C done: {out}')


def fixed(cases):
    """Fixed-rate points: REPS runs each, all cases at one rep then the next; an invalid run is repeated once."""
    for rep in range(1, REPS + 1):
        for c in cases:
            row = run_at(c, c['rate'], rep)
            if not row['pass_']:
                again = run_at(c, c['rate'], rep, 'rerun', tag=f"{c['id']}_{rep}x")
                log(f"{c['id']} #{rep}: invalid ({row['limit']}), the rerun "
                    f"{'is valid' if again['pass_'] else 'is invalid too (' + str(again['limit']) + ')'}")


def block_Z():
    for c in z_cases():
        run_at(c, 0, 1, 'idle')


def block_P():
    for c in p_cases():
        run_at(c, c['rate'], 1, 'sampled')


def resolution(rate):
    return 0.5 if rate >= 40 else 0.25 if rate >= 20 else 0.1


def snap(rate, res):
    return round(int(rate / res + 1e-9) * res, 2)


def strict(layout, work, design, start):
    """The highest rate at which 3 of 3 runs pass: ladder by 4 x the resolution, bisect, confirm."""
    pid = f'{layout}|{work}|{design}'
    pts = {r['point']: r for r in rows_of(POINTS)}
    if pid in pts:
        return pts[pid]
    if DEADLINE[0] and time.time() > DEADLINE[0] - 300:
        raise C.Deadline(f'not starting {pid}: under 5 min left')
    res = resolution(start)
    start = snap(start, res)
    step = 4 * res
    results = defaultdict(list)
    seq = defaultdict(int)
    base = case_T(layout, work, design, start)['id']
    for r in rows_of():
        if r['id'] == base:
            seq[round(float(r['target_mpps']), 2)] += 1
    log(f'T point {pid}: start {start:g} Mpps')

    def at(rate, phase):
        rate = round(rate, 2)
        seq[rate] += 1
        c = case_T(layout, work, design, rate)
        row = run_at(c, rate, seq[rate], phase, perf=False, tag=f'{base}_r{rate:g}_{seq[rate]}')
        results[rate].append(row)
        return row['pass_']

    lo = hi = None
    rate = start
    if at(rate, 'ladder'):
        lo = rate
        while hi is None:
            rate = round(rate + step, 2)
            if rate > 110:
                raise C.BlockStop(f'{pid}: nothing fails below 110 Mpps')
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
        while len(results[lo]) < 3 and all(r['pass_'] for r in results[lo]):
            at(lo, 'confirm')
        if all(r['pass_'] for r in results[lo]):
            break
        hi = lo
        lo = round(lo - res, 2)
        if lo <= 0:
            raise C.BlockStop(f'{pid}: confirm stepped down to 0')
    ok = results[lo]
    fail = next((r for r in results[hi] if not r['pass_']), None)
    mean = lambda k: sum(float(r[k] or 0) for r in ok) / len(ok)  # noqa: E731
    # The searches run without perf (its start stalls the lanes and would fail every run at these rates); the
    # counters come from one more run at the maximum, whose verdict is not used (user's OK, 2026-11-30 20:26).
    cnt = run_at(case_T(layout, work, design, lo), lo, 0, 'counters', True, tag=f'{base}_r{lo:g}_perf')
    cpu = [sum(x) / len(x) for x in zip(*([float(v) for v in r['cpu_per_core'].split('/')] for r in ok))]
    p = dict(point=pid, layout=layout, work=work, design=N_DESIGN[design][0], max_mpps=lo, first_fail_mpps=hi,
             first_fail_limit=fail['limit'] if fail else '', forwarded_mpps=mean('forwarded_mpps'),
             cpu_per_core='/'.join(f'{x:.1f}' for x in cpu), resolution=res, start_mpps=start,
             runs=sum(len(v) for v in results.values()),
             **{k: mean(k) for k in ('cyc_pkt', 'cyc_pkt_max', 'work_cyc_pkt', 'nf_cyc_pkt', 'db_busy_frac',
                                     'comp_busy_frac')},
             **{k: float(cnt[k] or 0) for k in ('hitm_ld_pkt', 'hitm_rfo_pkt', 'hitm_rd_pkt', 'lock_ld_pkt')})
    append(p, POINTS, POINT_COLS)
    log(f"T point {pid} done: max {lo:g} Mpps (forwarded {p['forwarded_mpps']:.2f}, cpu {p['cpu_per_core']}), {hi:g} "
        f"fails {p['first_fail_limit']}, {p['runs']} runs")
    return p


def block_T():
    for lay, w, d, e in T_POINTS:
        strict(lay, w, d, e)


BLOCKS = {'C': block_C, 'Z': block_Z, 'K': lambda: fixed(k_cases()), 'N': lambda: fixed(n_cases()), 'P': block_P,
          'T': block_T}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('what', choices=['plan', 'dry', 'preflight', 'smoke', 'run'])
    ap.add_argument('--blocks', default='C,Z,K,N,P,T')
    ap.add_argument('--until', help='HH:MM (next occurrence): no run starts after it')
    ap.add_argument('--fw-reset', action='store_true')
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
            sys.exit(3 if smoke() else 0)
        if state().get('smoke_failed'):
            raise C.Fatal(f"the smoke failed ({state()['smoke_failed']}): nothing started")
        for blk in a.blocks.split(','):
            log(f'block {blk} starts')
            BLOCKS[blk]()
            log(f'block {blk} done')
    except C.Deadline:
        log('STOP: the deadline is reached; the blocks not run are listed in the plan')
    except (C.Fatal, C.BlockStop) as e:
        log(f'STOP: {e}')
        raise SystemExit(2)


if __name__ == '__main__':
    main()
