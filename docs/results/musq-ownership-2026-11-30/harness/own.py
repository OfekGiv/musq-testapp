#!/usr/bin/env python3
"""mu_sq's ownership transfers: are they the hardware prefetchers, which one, and what do they cost (2026-11-30).

Finding 66 saw, as a side result, that a mu_sq lane asks for ownership of a line "modified in another core" 0.27-0.34
times a packet with 2 and 4 lanes, never with 8 lanes or with plain SQs. The lanes' slots are neighbouring 64-byte
lines of one ring, so the suspect is a hardware prefetcher that takes the neighbour's slot. This campaign switches
the four prefetchers of the lane CPUs (MSR 0x1A4) and counts.

Blocks (DUT danger51, MUSQ_BUILD=o3el, 1 packet per WQE, burst 32, mu_sq without --db-wqes, plain responder loop
in Z-P; nothing in src/ or in a PMD tree changes):
  Z  mu_sq 1x4 up without traffic under each prefetcher setting, both event sets
  H  under each setting: mu_sq 1x2 and 1x4 at 3 and 8 Mpps a core, mu_sq 1x8 at 3, two plain SQs at 3 and 8;
     two runs a point, one per event set
  G  default setting: mu_sq 1x2 on a ring of 2048 and of 32768 slots (H has 8192), 3 and 8 Mpps a core
  P  perf c2c and perf record at mu_sq 1x2 and 1x4 (8 Mpps a core) and 1x8 (3), default; 1x2 again under the fix
  T  strict maxima under the default, the fix and all-off: mu_sq 2x2 through NAT and 2x4 with the 100 ns spin in
     the configuration of record (finding 66's lines), RSS on 2 cores through NAT as the control

Settings (MSR 0x1A4 bits 0-3, 1 = off): 0x0 all on (the default), 0x1 L2 streamer off, 0x2 L2 adjacent line off,
0x4 L1 next line off, 0x8 L1 IP stride off, 0xf all off. "The fix" is decided from block H: the single prefetcher
whose switch-off brings mu_sq 1x2's transfers at 8 Mpps a core under a quarter of the default's (the lowest if
several do); if none does but all-off does, the fix is all-off; if nothing does, P's last point and T are skipped.

perf stat counts on the active lane CPUs from before the first packet until after the last (no start under traffic:
finding 66's stall), and the counts are divided by the packets those cores received in the whole run.

  own.py plan | dry | preflight | smoke | run [--blocks Z,H,G,P,T] [--until HH:MM] [--fw-reset] | restore
"""
import argparse
import csv
import json
import os
import signal
import subprocess
import sys
import time
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RAW = os.path.join(ROOT, 'raw')
REPO = '/homes/ofekdg/musq-testapp'
sys.path.insert(0, os.path.join(REPO, 'docs/results/swsq-sync-2026-11-30/harness'))
_argv, sys.argv = sys.argv, [sys.argv[0]]
import sync as S  # noqa: E402  (finding 66's harness: the cases, the parsers, the C helpers)
sys.argv = _argv

C, T, P = S.C, S.T, S.P
C.ROOT = ROOT
C.RESETS = os.path.join(ROOT, 'fw-resets.log')
STATE = os.path.join(ROOT, 'state.json')
RUNS = os.path.join(ROOT, 'runs.csv')
POINTS = os.path.join(ROOT, 'points-T.csv')
LOG = os.path.join(ROOT, 'own.log')
S.LOG = LOG  # what the imported harness logs (its preflight) goes to this campaign's log
MSR = os.path.join(HERE, 'msr.py')
STRAY = 2
LANES = S.CPUS[8]
SETTINGS = [(0x0, 'all on'), (0x1, 'L2 streamer off'), (0x2, 'L2 adjacent line off'), (0x4, 'L1 next line off'),
            (0x8, 'L1 IP stride off'), (0xf, 'all off')]
LABEL = dict(SETTINGS)
LABEL[0x3] = 'both L2 off'  # added during the run with the user's OK (22:33), block X
HITM = 0x10003C0000  # offcore response: served from L3 with a HITM snoop (another core held the line modified)
EVSETS = {
    'A': [('rfo_hitm', 'ocr.demand_rfo.l3_hit.snoop_hitm'),
          ('pf_hitm', f'cpu/event=0xbb,umask=0x1,offcore_rsp={HITM | 0x470:#x},name=pf_hitm/'),
          ('gave_m_inv', 'core_snoop_response.i_fwd_m'), ('gave_m_shared', 'core_snoop_response.s_fwd_m'),
          ('p_ins', 'instructions'), ('p_cyc', 'cycles')],
    'B': [('rfo_hitm', 'ocr.demand_rfo.l3_hit.snoop_hitm'),
          ('pf_l2_rfo_hitm', f'cpu/event=0xbb,umask=0x1,offcore_rsp={HITM | 0x20:#x},name=pf_l2_rfo_hitm/'),
          ('l2_rfo', 'l2_rqsts.all_rfo'), ('l2_rfo_miss', 'l2_rqsts.rfo_miss'), ('p_ins', 'instructions'),
          ('p_cyc', 'cycles')],
}
# p_ins / p_cyc: perf's counts of all instructions and cycles of the CPUs (idle polls included). The first version
# called them ins / cyc, and 'cyc_pkt' then overwrote the app's busy cycles a packet in runs with perf (seen in the
# smoke's log lines, fixed 22:09 before block H; the 7 smoke rows were recomputed from their raw CSVs).
KEYS = ['rfo_hitm', 'pf_hitm', 'gave_m_inv', 'gave_m_shared', 'pf_l2_rfo_hitm', 'l2_rfo', 'l2_rfo_miss', 'p_ins',
        'p_cyc']
COLS = (['time', 'block', 'id', 'pf', 'pf_label', 'design', 'layout', 'n', 'rate_core', 'txd', 'work', 'target_mpps',
         'phase', 'rep', 'tag', 'evset', 'perf', 'pass', 'limit', 'whole_run_limit', 'steady_windows',
         'steady_rx_missed', 'steady_refused', 'steady_nic_discards', 'steady_sn_late', 'offered_mpps',
         'forwarded_mpps', 'refused_whole_run', 'rx_lost_whole_run', 'stranded', 'active_cores', 'cpu_per_core',
         'rx_per_core_mpps', 'cyc_pkt', 'cyc_pkt_max', 'cyc_per_core', 'work_cyc_pkt', 'nf_cyc_pkt',
         'pkts_per_rx_burst', 'perf_s', 'perf_running_min', 'perf_pkts'] + [f'{k}_pkt' for k in KEYS]
        + [f'{k}_per_s' for k in KEYS]
        + ['perf_per_cpu', 'final_rx_per_core', 'group_shares', 'cores_end', 'elastic_errors', 'nf_miss', 'decap_root',
           'decap_ok', 'req_sent', 'resp_matched', 'matched_pct', 'flow_reorders', 'rtt_p50', 'rtt_p99', 'rtt_max'])
POINT_COLS = ['point', 'case', 'pf', 'pf_label', 'max_mpps', 'first_fail_mpps', 'first_fail_limit', 'forwarded_mpps',
              'cpu_per_core', 'cyc_pkt', 'cyc_pkt_max', 'work_cyc_pkt', 'nf_cyc_pkt', 'rfo_hitm_pkt', 'pf_hitm_pkt',
              'gave_m_inv_pkt', 'gave_m_shared_pkt', 'resolution', 'start_mpps', 'runs']
DEADLINE = [None]


class Stop(Exception):
    pass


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


# ── the prefetcher switches ────────────────────────────────────────────────

def pf_read():
    r = C.sh(f'sudo -n python3 {MSR} read {S.lc(LANES)}')
    if r.returncode:
        raise C.Fatal('cannot read MSR 0x1A4: ' + (r.stderr.strip() or r.stdout.strip())[-200:])
    return {int(a): int(b, 16) for a, b in (ln.split() for ln in r.stdout.strip().splitlines())}


def pf_prepare():
    """Load the msr module and remember what the lane CPUs hold (once: a later start keeps the first record)."""
    if C.sh('test -e /dev/cpu/20/msr').returncode and C.sh('sudo -n modprobe msr').returncode:
        raise C.Fatal('modprobe msr failed')
    now = pf_read()
    if 'pf_orig' not in state():
        set_state(pf_orig={str(k): v for k, v in now.items()})
        log('MSR 0x1A4 on the lane CPUs before the run: ' + ', '.join(f'{c}: {v:#x}' for c, v in sorted(now.items())))
    return now


def pf_set(value):
    r = C.sh(f'sudo -n python3 {MSR} write {value:#x} {S.lc(LANES)}')
    got = pf_read() if not r.returncode else {}
    if r.returncode or any((v & 0xf) != value for v in got.values()):
        raise C.Fatal(f'MSR 0x1A4 was not set to {value:#x}: {got or r.stderr.strip()[-200:]}')
    set_state(pf_now=value)


def pf_restore():
    orig = state().get('pf_orig')
    if not orig:
        return
    for c, v in orig.items():
        C.sh(f'sudo -n python3 {MSR} write {int(v) & 0xf:#x} {c}')
    got = pf_read()
    ok = all((got[int(c)] & 0xf) == (int(v) & 0xf) for c, v in orig.items())
    set_state(pf_now=None if ok else 'NOT RESTORED')
    log('MSR 0x1A4 restored on the lane CPUs: ' + ', '.join(f'{c}: {v:#x}' for c, v in sorted(got.items()))
        + ('' if ok else '  << DIFFERS FROM THE START'))


# ── the cases ──────────────────────────────────────────────────────────────

def c_musq(n, r, txd=None, block='H'):
    c = S.case_N('musq', n, 32, r)
    t = txd or 4096 * n
    return dict(c, block=block, id=f"musq_n{n}_r{r}" + (f'_txd{txd}' if txd else ''), txd=t,
                dut=c['dut'].replace(f'--txd {4096 * n} ', f'--txd {t} '))


def c_plain(r, block='H'):
    c = S.case_K('plain', 2, 32, r)
    return dict(c, block=block, id=f'plain2_r{r}', txd=4096, layout='2 of 8 SQs fed')


def c_rss2(rate):
    ips = ','.join(ip for ip in S.T_SRCS for _ in range(4))
    return dict(block='T', id='T_rss2_nat', design='rss', layout='RSS 2 cores', n=2, k=2, burst=64,
                rate_core=round(rate / 2, 3), work='nat', rate=rate, ready=2, groups=0, esp=False, active=S.CPUS[2],
                txd=4096,
                dut=(f"--lcores {S.lc(S.CPUS[2])} --doca-mode none --musq-group 0 --steer-src {','.join(S.T_SRCS)} "
                     f'--pkts-per-wqe 1 --rxd 1024 --txd 4096 --rx-burst 64 --tx-burst 64 --nf nat --nf-pop-file '
                     f'{S.NAT8} --work header'),
                req=S.REQ.format(lcores=S.lc(S.REQ_LCORES), rps=round(rate * 1e6 / len(S.REQ_LCORES)),
                                 traffic=(f'--traffic udp --rx-steer rss --src-ips {ips} --frame-size 128 --dst-ip '
                                          f'{S.DST} --sport 1025-1040 --dport 12345')))


def c_T(name, rate):
    if name == 'rss2':
        return c_rss2(rate)
    lay, work = {'musq2x2': ('2x2', 'nat'), 'musq2x4': ('2x4', 'spin')}[name]
    c = S.case_T(lay, work, 'musq', rate)
    return dict(c, id=f'T_{name}_{work}', txd=4096 * c['n'])


T_CASES = [('musq2x2', 48.5), ('musq2x4', 41.0), ('rss2', 36.0)]  # the known maxima: findings 66, 66 and 65


def h_cases():
    return [c_musq(2, 3), c_musq(2, 8), c_musq(4, 3), c_musq(4, 8), c_musq(8, 3), c_plain(3), c_plain(8)]


def g_cases():
    return [c_musq(2, r, txd, 'G') for txd in (2048, 32768) for r in (3, 8)]


def p_cases():
    return [c_musq(2, 8, block='P'), c_musq(4, 8, block='P'), c_musq(8, 3, block='P')]


# ── perf ───────────────────────────────────────────────────────────────────

def perf_begin(c, evset, tag):
    """perf stat on the case's lane CPUs, started before the traffic; it counts until perf_end()."""
    out = os.path.join(RAW, f'perf_{tag}.csv')
    ev = ','.join(e for _, e in EVSETS[evset]) + ',duration_time'
    f = open(out, 'w')
    p = subprocess.Popen(['sudo', '-n', 'perf', 'stat', '-x,', '-A', '-C', S.lc(c['active']), '-e', ev],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=f)
    time.sleep(0.7)
    if p.poll() is not None:
        raise C.BlockStop(f'{tag}: perf stat did not start, see {out}')
    return p, f, out, evset


def perf_end(h):
    p, f, out, evset = h
    kids = C.sh(f'pgrep -P {p.pid} -x perf').stdout.split()
    C.sh('sudo -n kill -INT ' + ' '.join(kids or [str(p.pid)]))
    try:
        p.wait(timeout=20)
    except subprocess.TimeoutExpired:
        C.sh(f'sudo -n kill -KILL {" ".join(kids or [str(p.pid)])}')
        p.wait()
    f.close()
    name = {e.split(' ')[0] if '/' not in e else e.split('name=')[1].rstrip('/'): k for k, e in EVSETS[evset]}
    cnt, secs, running = defaultdict(dict), None, 100.0
    for ln in open(out, errors='replace'):
        x = ln.strip().split(',')
        if len(x) < 6:
            continue
        ev = x[3].split(' ')[0]
        if ev == 'duration_time':
            secs = float(x[1]) / 1e9
        elif ev in name and x[0].startswith('CPU'):
            try:
                cnt[int(x[0][3:])][name[ev]] = float(x[1])
                running = min(running, float(x[5]))
            except ValueError:
                running = 0.0
    return cnt, secs, running


def sample(c, mode, tag):
    """Block P: 3 s of perf c2c or perf record inside the steady part, turned into text; the data file goes."""
    cpus = S.lc(c['active'])
    if mode == 'c2c':
        out = os.path.join(RAW, f'c2c_{tag}.data')
        cmd = f'sudo -n perf c2c record --all-user -C {cpus} -o {out} -- sleep 3 > {out}.log 2>&1'
    else:
        out = os.path.join(RAW, f'rec_{tag}.data')
        cmd = f'sudo -n perf record -C {cpus} -e cycles:ppu -c 400009 -o {out} -- sleep 3 > {out}.log 2>&1'
    return mode, out, subprocess.Popen(cmd, shell=True, stdin=subprocess.DEVNULL)


def sample_text(mode, out):
    txt = out[:-5]
    if mode == 'c2c':
        C.sh(f'sudo -n perf c2c report -i {out} --stdio -d lcl > {txt}.txt 2> {txt}.err')
    else:
        C.sh(f'sudo -n perf report -i {out} --stdio --sort dso,symbol 2> {txt}.err | head -80 > {txt}.txt')
        for sym in ('mlx5_tx_burst_none_empw', 'mlx5_tx_handle_completion', 'mlx5_tx_burst_none'):
            C.sh(f'sudo -n perf annotate -i {out} --stdio {sym} > {txt}.{sym}.txt 2>> {txt}.err')
    C.sh(f'sudo -n rm -f {out}')


# ── one run ────────────────────────────────────────────────────────────────

def run_one(c, rate, tag, pf, phase='main', rep=1, evset='A', perf='stat', idle=False):
    if DEADLINE[0] and time.time() > DEADLINE[0]:
        raise C.Deadline('deadline reached')
    dlog, qlog, csvp = (os.path.join(RAW, f'{p}_{tag}.{e}') for p, e in (('dut', 'log'), ('req', 'log'), ('dut', 'csv')))
    C.sh(f'sudo -n rm -f {csvp}')
    who = C.busy_hosts()
    if who:
        raise C.Fatal('another instance is running, not starting: ' + who)
    C.sqn_guard({'G': max(1, c['groups'])})
    if not C.fw_healthy():
        raise C.FwError(f'the NIC firmware is in error before {tag}')
    if state().get('pf_now') != pf:
        pf_set(pf)
    ph = smp = None
    with open(dlog, 'w') as f:
        dut = subprocess.Popen(S.dut_cmd(c, csvp), shell=True, cwd=REPO, stdin=subprocess.DEVNULL, stdout=f,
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
        if perf == 'stat':
            ph = perf_begin(c, evset, tag)
        if idle:
            time.sleep(4)
        else:
            s0d = C.eth()
            with open(qlog, 'w') as f:
                reqp = subprocess.Popen(['ssh', '-o', 'BatchMode=yes'] + T.SSH_MUX + [C.REQ, c['req']],
                                        stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
            t = time.time()
            while C.eth()['rx_packets_phy'] - s0d['rx_packets_phy'] < min(1e6, rate * 1e6):
                if reqp.poll() is not None or time.time() - t > 120:
                    raise C.BlockStop(f'{tag}: no traffic, see {qlog}')
                time.sleep(0.5)
            if perf in ('c2c', 'record'):
                time.sleep(1.5)
                smp = sample(c, perf, tag)
            rc = reqp.wait()
            if rc:
                raise C.BlockStop(f'{tag}: requester exited {rc}, see {qlog}')
            if smp:
                smp[2].wait()
            time.sleep(1.5)
        pres = perf_end(ph) if ph else None
        ph = None
    finally:
        if ph:
            perf_end(ph)
        C.stop(dut)
    if not C.fw_healthy():
        raise C.FwError(f'the NIC firmware went into error during {tag}')
    if smp:
        sample_text(smp[0], smp[1])
    dtext = open(dlog, errors='replace').read()
    row = dict(time=time.strftime('%F %T'), block=c['block'], id=c['id'], pf=f'{pf:#x}', pf_label=LABEL[pf],
               design=c['design'], layout=c['layout'], n=c['n'], rate_core=c['rate_core'], txd=c.get('txd', ''),
               work=c['work'], target_mpps=rate, phase=phase, rep=rep, tag=tag, evset=evset if perf == 'stat' else '',
               perf=perf or '')
    if idle:
        cnt, secs, running = pres
        row.update(pass_=True, limit='', whole_run_limit='', perf_s=secs, perf_running_min=running, active_cores=0,
                   **{f'{k}_per_s': sum(cnt.get(cpu, {}).get(k, 0) for cpu in c['active']) / secs
                      for k, _ in EVSETS[evset]})
        row['pass'] = row.pop('pass_')
        log(f"{tag:34s} idle {LABEL[pf]:20s}: per second on {len(c['active'])} CPUs: " +
            ', '.join(f"{k} {row[f'{k}_per_s']:.0f}" for k, _ in EVSETS[evset][:4]) + f', counting {running:.0f} %')
        return row
    r = C.parse_app(csvp)
    fin = C.final_totals(csvp)
    cores, secs, st, _ = S.per_core(csvp)
    q = S.req_parse(open(qlog, errors='replace').read())
    cnt_doca = P.counters(dtext)
    rxc = [fin['core'][i].get('rx_packets', 0) for i in fin['ids']]
    cpu_of = {i: int(''.join(ch for ch in i if ch.isdigit())) for i in fin['ids']}
    allrx = sum(rxc) or 1
    decap_root = cnt_doca.get('esp_decap_root', 0)
    stranded = sum(fin['core'][i].get('tx_packets', 0) for i in fin['ids']) - fin['phy_tx']
    late = sum(fin['core'][i].get('sn_late', 0) for i in fin['ids'])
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
    if r['rx_lost_whole_run'] > STRAY and not c['esp']:
        whole.append('RX')
    if late > STRAY:
        whole.append('LATE')
    act = [cpu for cpu, v in cores.items() if v['rx_packets'] >= 0.01 * (sum(x['rx_packets'] for x in cores.values()) or 1)]
    s = lambda m: sum(cores[cpu][m] for cpu in act)  # noqa: E731
    pk = s('rx_packets') or 1
    cyc = {cpu: cores[cpu]['cycles_used'] / cores[cpu]['rx_packets'] for cpu in act}
    busy = {cpu: 100 * v['cycles_used'] / ((v['cycles_used'] + v['cycles_wasted']) or 1) for cpu, v in cores.items()}
    ends = {int(g): int(n) for g, n in S.RE_END.findall(dtext)}
    per = len(rxc) // max(1, c['groups'])
    gs = [sum(rxc[i * per:(i + 1) * per]) / allrx for i in range(max(1, c['groups']))]
    matched = q.get('Resp matched', 0)
    row.update(pass_=not fails, limit='+'.join(fails), whole_run_limit='+'.join(whole), **st,
               offered_mpps=r['offered_mpps'], forwarded_mpps=r['forwarded_mpps'],
               refused_whole_run=r['refused_whole_run'], rx_lost_whole_run=r['rx_lost_whole_run'], stranded=stranded,
               active_cores=len(act), cpu_per_core='/'.join(f'{busy[cpu]:.1f}' for cpu in sorted(cores)),
               rx_per_core_mpps='/'.join(f"{cores[cpu]['rx_packets'] / secs / 1e6:.2f}" for cpu in sorted(cores)),
               cyc_pkt=s('cycles_used') / pk, cyc_pkt_max=max(cyc.values(), default=0),
               cyc_per_core='/'.join(f'{cyc[cpu]:.1f}' for cpu in sorted(cyc)), work_cyc_pkt=s('work_cycles') / pk,
               nf_cyc_pkt=s('nf_cycles') / pk, pkts_per_rx_burst=pk / (s('rx_bursts') or 1),
               final_rx_per_core='/'.join(map(str, rxc)), group_shares='/'.join(f'{x:.3f}' for x in gs),
               cores_end='/'.join(str(ends[g]) for g in sorted(ends)), elastic_errors=len(S.RE_ERR.findall(dtext)),
               nf_miss=sum(fin['core'][i].get('nf_miss', 0) for i in fin['ids']), decap_root=decap_root,
               decap_ok=cnt_doca.get('esp_decap_ok', 0), req_sent=q.get('Req sent', 0), resp_matched=matched,
               matched_pct=100.0 * matched / q['Req sent'] if q.get('Req sent') else 0,
               flow_reorders=q.get('Flow reorders', 0), rtt_p50=q.get('rtt_p50'), rtt_p99=q.get('rtt_p99'),
               rtt_max=q.get('rtt_max'))
    hit = ''
    if pres:
        cnt, psecs, running = pres
        # the whole run's packets of the CPUs perf counted on
        pkts = sum(n for i, n in zip(fin['ids'], rxc) if cpu_of[i] in c['active']) or 1
        row.update(perf_s=psecs, perf_running_min=running, perf_pkts=pkts,
                   perf_per_cpu=';'.join(f'{cpu}:' + '/'.join(f'{cnt[cpu].get(k, 0):.0f}' for k, _ in EVSETS[evset])
                                         for cpu in sorted(cnt)))
        for k, _ in EVSETS[evset]:
            tot = sum(cnt.get(cpu, {}).get(k, 0) for cpu in c['active'])
            row[f'{k}_pkt'] = tot / pkts
            row[f'{k}_per_s'] = tot / psecs
        hit = ' | per pkt: ' + ' '.join(f"{k} {row[f'{k}_pkt']:.3f}" for k, _ in EVSETS[evset][:4]) + \
              f', counting {running:.0f} %'
    row['pass'] = row.pop('pass_')
    log(f"{tag:34s} {LABEL[pf]:20s} {rate:6.2f} {phase:8s} -> {'PASS' if not fails else 'FAIL ' + row['limit']:9s} "
        f"whole-run {'+'.join(whole) or '-':5s} off {r['offered_mpps']:6.2f} fwd {r['forwarded_mpps']:6.2f} | cyc/pkt "
        f"{row['cyc_pkt']:.1f} (max {row['cyc_pkt_max']:.1f}), cpu {row['cpu_per_core']}{hit} | matched "
        f"{row['matched_pct']:.1f} % reorders {row['flow_reorders']}")
    return row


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


def attempt(fn):
    for k in range(3):
        try:
            return fn()
        except C.FwError as e:
            if k == 2 or not C.sqn['reset']:
                raise C.Fatal(str(e))
            log(f'retry after a firmware reset: {e}')
            C.fw_reset()


def run_at(c, rate, tag, pf, **kw):
    prev = next((r for r in rows_of() if r['tag'] == tag), None)
    if prev:
        return dict(prev, pass_=prev['pass'] == 'True')
    row = attempt(lambda: run_one(c, rate, tag, pf, **kw))
    append(row)
    time.sleep(1)
    return dict(row, pass_=row['pass'])


# ── the blocks ─────────────────────────────────────────────────────────────

def block_Z():
    c = dict(c_musq(4, 3, block='Z'), id='Z_musq_n4')
    for pf, _ in SETTINGS:
        for ev in 'AB':
            run_at(c, 0, f'Z_musq_n4_pf{pf:x}_{ev}', pf, phase='idle', evset=ev, idle=True)


def fixed(cases, settings):
    """Two runs a point, one per event set; an invalid run is repeated once."""
    for pf in settings:
        for c in cases:
            for rep, ev in enumerate('AB', 1):
                tag = f"{c['block']}_{c['id']}_pf{pf:x}_{ev}"
                row = run_at(c, c['rate'], tag, pf, rep=rep, evset=ev)
                if not row['pass_']:
                    again = run_at(c, c['rate'], tag + 'x', pf, phase='rerun', rep=rep, evset=ev)
                    log(f"{tag}: invalid ({row['limit']}), the rerun "
                        f"{'is valid' if again['pass_'] else 'is invalid too (' + str(again['limit']) + ')'}")


def fix_setting():
    """The setting T and P use beside the default (see the module text); None when no setting removes the transfers."""
    v = defaultdict(list)
    for r in rows_of():
        if r['block'] == 'H' and r['id'] == 'musq_n2_r8' and r['pass'] == 'True' and r['rfo_hitm_pkt'] not in ('', None):
            v[int(r['pf'], 16)].append(float(r['rfo_hitm_pkt']))
    m = {pf: sum(x) / len(x) for pf, x in v.items()}
    if 0 not in m:
        raise C.Fatal('block H has no valid default run of mu_sq 1x2 at 8 Mpps a core: no fix can be chosen')
    single = sorted((m[pf], pf) for pf in (1, 2, 4, 8) if pf in m and m[pf] < 0.25 * m[0])
    fix = single[0][1] if single else (0xf if m.get(0xf, 1e9) < 0.25 * m[0] else None)
    log('mu_sq 1x2 at 8 Mpps a core, demand RFOs answered HITM a packet: ' +
        ', '.join(f'{LABEL[pf]} {x:.3f}' for pf, x in sorted(m.items())) +
        f" -> the fix is {'none' if fix is None else LABEL[fix]}")
    set_state(fix=fix)
    return fix


def block_P():
    for c in p_cases():
        for mode in ('c2c', 'record'):
            run_at(c, c['rate'], f"P_{mode}_{c['id']}_pf0", 0, phase='sampled', perf=mode)
    fix = fix_setting()
    if fix is not None:
        c = c_musq(2, 8, block='P')
        for mode in ('c2c', 'record'):
            run_at(c, c['rate'], f"P_{mode}_{c['id']}_pf{fix:x}", fix, phase='sampled', perf=mode)


def strict(name, start, pf):
    pid = f'{name}|{pf:#x}'
    pts = {r['point']: r for r in rows_of(POINTS)}
    if pid in pts:
        return pts[pid]
    if DEADLINE[0] and time.time() > DEADLINE[0] - 300:
        raise C.Deadline(f'not starting {pid}: under 5 min left')
    res = S.resolution(start)
    start = S.snap(start, res)
    step = 4 * res
    results, seq = defaultdict(list), defaultdict(int)
    base = f'T_{name}_pf{pf:x}'
    for r in rows_of():
        if r['tag'].startswith(base + '_r') and r['phase'] != 'counters':
            seq[round(float(r['target_mpps']), 2)] += 1
    log(f'T point {pid} ({LABEL[pf]}): start {start:g} Mpps')

    def at(rate, phase):
        rate = round(rate, 2)
        seq[rate] += 1
        row = run_at(c_T(name, rate), rate, f'{base}_r{rate:g}_{seq[rate]}', pf, phase=phase, rep=seq[rate], perf=None)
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
        mid = S.snap((lo + hi) / 2, res)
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
    cnt = run_at(c_T(name, lo), lo, f'{base}_r{lo:g}_perf', pf, phase='counters', rep=0, evset='A')
    cpu = [sum(x) / len(x) for x in zip(*([float(v) for v in r['cpu_per_core'].split('/')] for r in ok))]
    p = dict(point=pid, case=name, pf=f'{pf:#x}', pf_label=LABEL[pf], max_mpps=lo, first_fail_mpps=hi,
             first_fail_limit=fail['limit'] if fail else '', forwarded_mpps=mean('forwarded_mpps'),
             cpu_per_core='/'.join(f'{x:.1f}' for x in cpu), resolution=res, start_mpps=start,
             runs=sum(len(v) for v in results.values()),
             **{k: mean(k) for k in ('cyc_pkt', 'cyc_pkt_max', 'work_cyc_pkt', 'nf_cyc_pkt')},
             **{f'{k}_pkt': float(cnt.get(f'{k}_pkt') or 0) for k in ('rfo_hitm', 'pf_hitm', 'gave_m_inv',
                                                                    'gave_m_shared')})
    append(p, POINTS, POINT_COLS)
    log(f"T point {pid} done: max {lo:g} Mpps (forwarded {p['forwarded_mpps']:.2f}, cyc/pkt {p['cyc_pkt']:.1f}, cpu "
        f"{p['cpu_per_core']}), {hi:g} fails {p['first_fail_limit']}, {p['runs']} runs; at the maximum "
        f"{p['rfo_hitm_pkt']:.3f} demand RFOs answered HITM a packet")
    return p


def block_T():
    fix = state().get('fix', 'unset')
    if fix == 'unset':
        fix = fix_setting()
    if fix is None:
        log('block T skipped: no prefetcher setting removes the transfers (see block H)')
        return
    for pf in dict.fromkeys([0, fix, 0xf]):
        for name, start in T_CASES:
            strict(name, start, pf)


def block_X():
    """Added during the run (user's OK 22:33): both L2 prefetchers off, the L1 prefetchers on (0x3). Block H showed
    that no single prefetcher is the cause; this is the setting between the single switches and all-off: the idle
    baseline, H's seven points and T's three searches under it."""
    c = dict(c_musq(4, 3, block='Z'), id='Z_musq_n4')
    for ev in 'AB':
        run_at(c, 0, f'Z_musq_n4_pf3_{ev}', 0x3, phase='idle', evset=ev, idle=True)
    fixed(h_cases(), [0x3])
    for name, start in T_CASES:
        strict(name, start, 0x3)


BLOCKS = {'X': block_X, 'Z': block_Z, 'H': lambda: fixed(h_cases(), [pf for pf, _ in SETTINGS]), 'G': lambda: fixed(g_cases(), [0]),
          'P': block_P, 'T': block_T}


# ── checks ─────────────────────────────────────────────────────────────────

def forms():
    return h_cases() + g_cases() + [c_T(n, s) for n, s in T_CASES]


def dry():
    bad = 0
    for c in forms():
        d = C.on(None, f'cd {REPO} && {S.dut_cmd(c, "/dev/null")} --dry-run')
        q = C.on(C.REQ, c['req'] + ' --dry-run')
        for who, cmd, res in (('DUT', S.dut_cmd(c, '<csv>'), d), ('requester', c['req'], q)):
            bad += res.returncode != 0
            print(f"===== {c['id']} {who}: rc {res.returncode}\n$ {cmd}")
            print((res.stdout + res.stderr).strip()[-1000:])
    print(f'dry runs failed: {bad}')
    return bad


def preflight():
    probs = S.preflight()
    for name, evs in EVSETS.items():
        ev = ','.join(e for _, e in evs)
        if C.on(None, f"sudo -n perf stat -x, -C 14 -e '{ev}' -- sleep 0.1").returncode:
            probs.append(f'danger51: perf stat does not take event set {name}')
    if C.sh('modinfo msr').returncode:
        probs.append('danger51: no msr module')
    if '[none]' not in C.sh('cat /sys/kernel/security/lockdown').stdout:
        probs.append('danger51: kernel lockdown is on (MSR writes are refused)')
    for p in probs:
        log('preflight: ' + p)
    return probs


def plan(per_run=14.0):
    nh = len(h_cases()) * len(SETTINGS) * 2
    nz, ng, npp, nt = len(SETTINGS) * 2, len(g_cases()) * 2, len(p_cases()) * 2 + 2, len(T_CASES) * 3
    print(f'Z: {nz} idle runs (mu_sq 1x4, {len(SETTINGS)} settings x 2 event sets)')
    print(f'H: {len(h_cases())} points x {len(SETTINGS)} settings x 2 event sets = {nh} runs')
    print(f'G: {ng} runs; P: {npp} sampled runs; smoke: 7 runs')
    print(f'T: {nt} strict searches (3 cases x default, the fix, all off), about {nt * 10} runs with the counter runs')
    total = nh + ng + npp + nt * 10 + 7
    print(f'about {total + nz} runs, {(total * per_run + nz * 9) / 3600:.1f} h at {per_run:.0f} s a run (+ firmware resets)')


def smoke():
    """One run per shape; the MSR must read back; all-off and back to the default must work."""
    failed = []
    orig = pf_prepare()
    tests = [(c_musq(2, 3), 0, 'A'), (c_musq(2, 3), 0, 'B'), (c_plain(3), 0, 'A'), (c_musq(2, 3), 0xf, 'A'),
             (c_musq(8, 3), 0x1, 'A'), (c_T('musq2x2', 26), 0, 'A'), (c_T('rss2', 18), 0, 'A')]
    for c, pf, ev in tests:
        tag = f"smoke_{c['id']}_pf{pf:x}_{ev}"
        row = run_at(c, c['rate'], tag, pf, phase='smoke', evset=ev)
        bad = []
        if row['limit'] or (row['whole_run_limit'] and not c['esp']):
            bad.append(f"not lossless: steady {row['limit'] or '-'}, whole run {row['whole_run_limit'] or '-'}")
        want = 2 if c['id'].startswith('plain') else c['ready']
        if int(float(row['active_cores'])) != want:
            bad.append(f"{row['active_cores']} cores received, {want} expected ({row['final_rx_per_core']})")
        if float(row['perf_running_min'] or 0) < 99.9:
            bad.append(f"perf counted {row['perf_running_min']} % of the time")
        if int(float(row['req_sent'] or 0)) == 0 or int(float(row['req_sent'])) - int(float(row['resp_matched'])) > \
                max(2000, int(float(row['req_sent'])) // 10000):
            bad.append(f"requester sent {row['req_sent']}, matched {row['resp_matched']}")
        if c['esp'] and int(float(row['flow_reorders'] or 0)):
            bad.append(f"{row['flow_reorders']} flow reorders")
        if c['groups'] == 2 and any(abs(float(x) - 0.5) > 0.03 for x in row['group_shares'].split('/')):
            bad.append(f"group shares {row['group_shares']}")
        now = pf_read()
        if any((v & 0xf) != pf for v in now.values()):
            bad.append(f'MSR 0x1A4 reads {now} after the run, {pf:#x} expected')
        if bad:
            failed.append(tag)
            log(f"SMOKE FAIL {tag}: {'; '.join(bad)}")
            break
        log(f'smoke {tag}: OK')
    pf_restore()
    back = pf_read()
    if any((back[c] & 0xf) != (orig[c] & 0xf) for c in orig):
        failed.append('MSR 0x1A4 not restored')
    set_state(smoke_failed=failed)
    log(f'smoke done: {len(failed)} failed {failed}')
    return failed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('what', choices=['plan', 'dry', 'preflight', 'smoke', 'run', 'restore'])
    ap.add_argument('--blocks', default='Z,H,G,P,T')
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
    if a.what == 'restore':
        return pf_restore()
    if preflight():
        raise SystemExit('preflight failed, nothing started')
    if a.until:
        hh, mm = map(int, a.until.split(':'))
        now = time.time()
        lt = time.localtime(now)
        dl = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, hh, mm, 0, 0, 0, -1))
        DEADLINE[0] = dl if dl > now else dl + 86400

    def on_term(signum, frame):
        raise Stop(f'signal {signum}')
    signal.signal(signal.SIGTERM, on_term)   # a nohup'ed run ignores SIGINT: stop it with SIGTERM
    C.sqn['reset'] = a.fw_reset
    C.init_sqns()
    log(f"{a.what} start: SQN max {C.sqn['max'] and hex(C.sqn['max'])}, firmware reset "
        f"{'allowed (gated)' if a.fw_reset else 'not allowed'}"
        f"{', no run after ' + time.strftime('%F %H:%M', time.localtime(DEADLINE[0])) if DEADLINE[0] else ''}")
    rc = 0
    try:
        if a.what == 'smoke':
            rc = 3 if smoke() else 0
        else:
            if state().get('smoke_failed'):
                raise C.Fatal(f"the smoke failed ({state()['smoke_failed']}): nothing started")
            pf_prepare()
            for blk in a.blocks.split(','):
                log(f'block {blk} starts')
                BLOCKS[blk]()
                log(f'block {blk} done')
    except C.Deadline:
        log('STOP: the deadline is reached; the blocks not run are listed in the plan')
    except (C.Fatal, C.BlockStop, Stop) as e:
        log(f'STOP: {e}')
        rc = 2
    finally:
        pf_restore()
    sys.exit(rc)


if __name__ == '__main__':
    main()
