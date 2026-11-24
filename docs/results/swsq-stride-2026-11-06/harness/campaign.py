#!/usr/bin/env python3
"""One-night characterization of the PMD's software-shared SQ in stride placement
(--sw-sq N --sw-sq-stride: queue i's k-th packet in slot k*N+i), measured as the PMD is,
against mu_sq in the same layout and RSS at equal cores (finding 35).

Tiers, run in this order by `campaign.py plan --hours 12`; every block resumes from its CSVs:
  smoke  every command form once at low rate, with checks; the stream test's requester rate
  K0     control: swsq2x2s strict at 0 ns, must give 74 +- 1 Mpps (findings 32-33)
  A1     idle queue: 1 ring x 2 cores, plain mode, --steer-src, NIC ESP 2 SAs, --rps-per-src r,0
  A1b    stall then recover: one DUT, requester (r,0) for 3 s then (r,r) for 7 s
  A2     rate ratio rB/rA at rA = 16 Mpps
  A3     variable work (exp, bimodal) on 2x2, strict
  B2     order at rate: fixed ladder 50-120 % of the strict max, 2x2 at 0 ns
  B3     stream test (--tx-file/--rx-record, stream_compare.py), 1x2, load set by --work
  C1     scaling at 0 ns, strict: 1x2 4x2 1x4 1x8 RSS4 RSS8, then 1x16 4x4 RSS16
  D1     RTT against load: --work header, --tx-mode immediate, software ESP / UDP
  C2     frames 98-1518 B on 1x2, strict
  D2     knobs: screen at saturation, strict for the top 3, baselines at the best shared knob
  K1     drift control: 3 runs at K0's max
  S      stretch: A3 +2 specs, B2 at 50 ns, A2 at rA = 8
  CMP    (2026-11-07, not in the plan) stride vs mu_sq vs RSS at 2x2 and 2x4, 0 and 100 ns: strict
         max, then a ladder 0.9-1.5x of each case's max (forwarded, stranded, ESP SN order); RSS at
         equal cores with one NIC-ESP SA per core (--steer-src), plus RSS2 UDP

  campaign.py dry-run                 # every command form, checked with the app's --dry-run
  campaign.py smoke                   # the smoke runs only
  campaign.py block A1 [--fw-reset]   # one block
  campaign.py plan --hours 12 --fw-reset
  campaign.py block CMP --fw-reset
Strict pass rule (as ../../musq2x2-work-2026-11-02): nothing refused or lost at RX over the whole
run, start of traffic included; offered >= 98 % of the target; for stride and mu_sq with one flow
per group, no ESP SN reorder at the requester. A failure that is only GEN marks the point
generator-bound. Fixed-rate blocks record, they do not pass or fail.
"""
import argparse
import csv
import glob
import json
import math
import os
import re
import socket
import subprocess
import sys
import threading
import time
from collections import defaultdict

REPO = '/homes/ofekdg/musq-testapp'
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RESULTS = os.path.dirname(ROOT)
RAW = os.path.join(ROOT, 'raw')
STATE = os.path.join(ROOT, 'state.json')
DUT = 'danger51'
REQ = 'danger50'
IFACE = 'enp23s0f1np1'
PCI = '0000:17:00.1'
PCIS = ('0000:17:00.0', '0000:17:00.1')
COUNTERS = ('rx_packets_phy', 'tx_packets_phy', 'rx_discards_phy', 'rx_prio0_buf_discard', 'rx_out_of_buffer')
FLOW_IPS = ('1.1.1.1', '1.1.1.2')
DST_IP = '2.2.2.2'
REQ_LCORES = [2, 4, 6, 8, 10, 12, 14, 16]
APP = 'MUSQ_BUILD=o3 scripts/run.sh --stats-interval 1 --stats-csv {csv} --main-lcore {main} '
REQ_MPRQ = ' --devargs mprq_en=1,rxqs_min_mprq=1'
SHM = '/dev/shm/musq-file'
STREAM_CHUNKS = 32000000  # 184 B each at 256 B frames: 5.9 GB
L2, L4 = [20, 22], [20, 22, 24, 26]
L8 = [14, 16, 20, 22, 24, 26, 28, 30]
L16 = list(range(0, 31, 2))
LCORES = {2: L2, 4: L4, 8: L8, 16: L16}
SW = ('sw_claims', 'sw_claims_short', 'sw_refused', 'sw_nops', 'sw_db_rings', 'sw_db_busy', 'sw_comp_calls',
      'sw_comp_busy', 'sw_freed')
REQ_ROWS = {'ESP SN reorders': 'sn_reorders', 'ESP SN max back': 'sn_max_back', 'ESP SN gap pkts': 'sn_gap_pkts',
            'ESP foreign SPI': 'spi_foreign', 'RX missed': 'req_rx_missed', 'Req lost': 'req_lost'}
RTT_ROWS = ['Samples', 'Min us', 'Mean us', 'p50 us', 'p90 us', 'p99 us', 'p99.9 us', 'p99.99 us', 'Max us']
RTT_COUNTERS = ['Req sent', 'Resp matched', 'Resp unmatched', 'Non-response RX']
SQN_LIMIT, SQN_STEP = 0x8000, 0x80
STRAY = 2  # frames per run the NIC may count at RX that are not test traffic
RESETS = os.path.join(ROOT, 'fw-resets.log')
sqn = {'max': None, 'last': None, 'step': SQN_STEP, 'reset': False}
DEADLINE = [None]
SHELLS = {'bash', 'sh', 'zsh', 'tmux', 'tmux: server', 'tmux: client', 'htop', 'top', 'sshd', 'sftp-server', 'less',
          'vim', 'vi', 'screen', 'SCREEN', 'ssh-agent', 'sleep', 'tail', 'watch', 'man'}

COLS = ['time', 'block', 'case', 'work', 'knob', 'frame', 'target_mpps', 'per_src', 'phase', 'tag', 'pass', 'limit',
        'offered_mpps', 'delivered_mpps', 'forwarded_mpps', 'tx_phy_mpps', 'tx_refused_pct', 'rx_lost_pct',
        'nic_discard_mpps', 'rx_missed_mpps', 'cpu_avg', 'cpu_max', 'cyc_per_pkt', 'work_cyc_per_pkt', 'avg_rx_burst',
        'windows', 'refused_whole_run', 'rx_lost_whole_run', 'cpu_per_core', 'rx_per_core_mpps', 'tx_per_core_mpps',
        'refused_per_core', 'final_rx_per_core', 'final_tx_per_core', 'final_drops_per_core', 'final_app_tx',
        'final_phy_tx', 'stranded', 'in_flight_now'] + [f'{k}_per_s' for k in SW] + [f'final_{k}' for k in SW] + [
        'sn_reorders', 'sn_reorder_pct', 'sn_max_back', 'sn_gap_pkts', 'spi_foreign', 'req_rx_missed', 'req_lost',
        'req_sent', 'resp_matched', 'resp_unmatched', 'matched_pct', 'rtt_samples', 'rtt_min', 'rtt_mean', 'rtt_p50',
        'rtt_p90', 'rtt_p99', 'rtt_p99.9', 'rtt_p99.99', 'rtt_max', 'rtt_valid', 'phases',
        'p1_offered_mpps', 'p1_forwarded_mpps', 'p2_offered_mpps', 'p2_forwarded_mpps', 'stream_verdict',
        'stream_in_order', 'stream_reordered', 'stream_gaps', 'stream_dups', 'stream_corrupted', 'stream_missing',
        'stream_ext_max', 'stream_ext_mean', 'stream_req_tx_refused', 'stream_load_pred', 'd50_tx_total',
        'd51_rx_total', 'd51_tx_total', 'd50_rx_total', 'link_loss_to_dut', 'link_loss_to_req', 'steady_d51_tx_mpps',
        'steady_d50_rx_mpps', 'steady_d51_discard_mpps', 'sqn_top']
POINT_COLS = ['point', 'block', 'case', 'work', 'knob', 'frame', 'max_mpps', 'generator_bound', 'forwarded_mpps',
              'forwarded_min', 'forwarded_max', 'offered_mpps', 'cpu_avg', 'cpu_max', 'cpu_per_core', 'cyc_per_pkt',
              'work_cyc_per_pkt', 'core_ns_per_pkt', 'sn_reorder_pct', 'sw_db_busy_frac', 'sw_comp_busy_frac',
              'first_fail_mpps', 'first_fail_limit', 'first_fail_refused_pct', 'first_fail_lost_pct',
              'first_fail_forwarded_mpps', 'first_fail_cpu_avg', 'resolution', 'start_mpps', 'runs',
              'passing_runs_at_max']


# ── cases ──────────────────────────────────────────────────────────────────

def lc(lst):
    return ','.join(map(str, lst))


def mk(kind, G, N, plain=False, steer=True, rtt=False, stream=False, txd=None, order=None):
    """kind: swsq (stride), claims, musq, rss (N = cores, G unused). plain: --doca-mode none
    (with --steer-src one SA per core, 1.1.1.1..n, unless steer=False). rtt: --work header runs;
    stream: the --tx-file runs (one software-ESP flow from one requester lcore). order overrides
    the strict rule's ORDER check ('enforce' / 'report' / 'none')."""
    n = N if kind == 'rss' else G * N
    pre = 'rtt_' if rtt else 's_' if stream else ''
    if plain:
        pre += 'p_' if steer else 'pr_'
    if kind == 'rss':
        name = f'{pre}rss{n}'
    else:
        name = f"{pre}{kind}{G}x{N}{'s' if kind == 'swsq' else ''}"
    doca = not plain and kind != 'rss'
    if rtt:
        traffic = 'esp_sw' if doca else 'udp_rtt'
    elif stream:
        traffic = 'stream'
    elif plain:
        traffic = 'hw2'
    else:
        traffic = 'udp' if kind == 'rss' else 'hw'
    if order is None:
        order = 'none'
        if traffic in ('hw', 'hw2', 'esp_sw', 'stream'):
            order = 'enforce' if traffic == 'hw' and kind in ('swsq', 'musq') else 'report'
    return dict(
        name=name, kind=kind, G=G, N=N, n=n, lcores=LCORES[n], main=31 if n == 16 else 18, plain=plain or kind == 'rss',
        steer=plain and steer, ips=[f'1.1.1.{k + 1}' for k in range(n)] if plain and steer else list(FLOW_IPS),
        rtt=rtt, doca=doca, traffic=traffic, order=order,
        build='build-ppw1-o3' if doca else 'build-nodoca-ppw1-o3',
        txd=txd or (8192 if kind == 'rss' or plain else min(4096 * N, 32768)),
        burst=64 if kind == 'rss' else None, tx_mode='immediate' if rtt else None,
        probe=(2 if G == 2 else 32 if G == 4 else 0) if doca and traffic == 'hw' else 0)


CASES = {}
for _c in [mk('swsq', 2, 2), mk('musq', 2, 2), mk('rss', 0, 2),
           mk('swsq', 1, 2, plain=True), mk('claims', 1, 2, plain=True), mk('musq', 1, 2, plain=True),
           mk('rss', 0, 2, plain=True),
           mk('swsq', 1, 2), mk('musq', 1, 2), mk('swsq', 4, 2), mk('musq', 4, 2), mk('swsq', 1, 4), mk('musq', 1, 4),
           mk('swsq', 1, 8), mk('musq', 1, 8), mk('rss', 0, 4), mk('rss', 0, 8), mk('swsq', 1, 16),
           mk('musq', 1, 16), mk('swsq', 4, 4), mk('musq', 4, 4), mk('rss', 0, 16),
           mk('swsq', 1, 2, rtt=True), mk('musq', 1, 2, rtt=True), mk('rss', 0, 2, rtt=True),
           mk('swsq', 1, 2, plain=True, steer=False, rtt=True),
           mk('swsq', 1, 2, stream=True), mk('musq', 1, 2, stream=True), mk('claims', 1, 2, stream=True),
           mk('rss', 0, 2, stream=True),
           # block CMP: 2 rings x 4 cores, and RSS at equal cores with one NIC-ESP SA per core
           mk('swsq', 2, 4), mk('musq', 2, 4), mk('rss', 0, 4, plain=True, order='enforce'),
           mk('rss', 0, 8, plain=True, order='enforce')]:
    CASES[_c['name']] = _c


def dut_args(c, work='fixed:0', knob=None):
    k = knob or {}
    a = [f"--lcores {lc(c['lcores'])}"]
    if c['doca']:
        a.append(f"--doca-mode esp_rr --musq-groups {c['G']}")
    else:
        a.append('--doca-mode none')
        if c['steer']:
            a.append(f"--steer-src {','.join(c['ips'])}")
    if c['kind'] == 'swsq':
        a.append(f"--sw-sq {c['N']} --sw-sq-stride")
    elif c['kind'] == 'claims':
        a.append(f"--sw-sq {c['N']}")
    elif c['kind'] == 'musq' and not c['doca']:
        a.append(f"--musq-group {c['N']}")
    elif c['kind'] == 'rss':
        a.append('--musq-group 0')
    a.append(f"--pkts-per-wqe 1 --rxd 1024 --txd {k.get('txd', c['txd'])}")
    if c['kind'] != 'rss':
        dv = f"mu_sq_comp_n={k.get('comp_n', 128)}"
        if 'inflight' in k:
            dv += f",sw_sq_inflight={k['inflight']}"
        a.append(f'--devargs {dv}')
    if c['kind'] == 'musq' and not c['rtt']:
        a.append('--db-wqes 128')
    burst = k.get('burst', c['burst'])
    if burst:
        a.append(f'--rx-burst {burst} --tx-burst {burst}')
    mode = k.get('tx_mode', c['tx_mode'])
    if mode:
        a.append(f'--tx-mode {mode}')
    if 'pool' in k:
        a.append(f"--pool-size {k['pool']}")
    if c['probe']:
        a.append(f'--hash-probe {FLOW_IPS[0]}+{c["probe"]}:{DST_IP}')
    a.append(f'--work {work}')
    return ' '.join(a)


def dut_cmd(c, csv_path, work='fixed:0', knob=None):
    return APP.format(csv=csv_path, main=c['main']) + dut_args(c, work, knob)


def req_cmd(c, target, frame=128, ips=None, per_src=None, dur=7, stream_tag=None):
    n = len(REQ_LCORES)
    rps = round(target * 1e6 / n)
    base = f"cd {REPO} && scripts/run.sh --role requester --lcores {lc(REQ_LCORES)} --doca-mode none --musq-group 0 "
    t = c['traffic']
    if t in ('hw', 'hw2', 'udp'):
        base += f'--rxd 8192 --rx-burst 512 --tx-burst 512 --frame-size {frame} --warmup 1 --duration {dur} '
        if t == 'udp':
            s = base + f'--traffic udp --sport 1025-2048 --rps {rps}'
        else:
            s = base + f'--traffic esp --esp-encap hw --src-ips {ips} --dst-ip {DST_IP} --rps {rps}'
            if per_src:
                s += ' --rps-per-src ' + ','.join(str(round(x * 1e6)) for x in per_src)
        if frame != 128 and frame > 128:
            s += REQ_MPRQ
        return s
    if t == 'esp_sw':
        return base + f'--frame-size {frame} --warmup 1 --duration {dur} --traffic esp --esp-encap sw --rps {rps} ' \
                      '--service-time fixed:0'
    if t == 'udp_rtt':
        return base + f'--frame-size {frame} --warmup 1 --duration {dur} --traffic udp --rps {rps} --service-time fixed:0'
    if t == 'stream':
        return (f'cd {REPO} && scripts/run.sh --role requester --lcores 2 --doca-mode none --musq-group 0 --traffic esp '
                f'--frame-size 256 --rps {round(target * 1e6)} --duration 8 --rxd 8192 --txd 4096 --rx-burst 512 '
                f'--tx-burst 512 --tx-file {SHM}/in.bin --rx-record {SHM}/run_{stream_tag}')
    raise ValueError(t)


def label(s):
    return re.sub(r'[^A-Za-z0-9.]+', '-', str(s)).strip('-')


def knob_label(k):
    return '+'.join(f'{a}={b}' for a, b in sorted((k or {}).items())) or 'default'


# ── host access, safety ────────────────────────────────────────────────────

def sh(cmd, **kw):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True, **kw)


def on(host, cmd, timeout=None):
    argv = ['sh', '-c', cmd] if host is None else ['ssh', '-o', 'BatchMode=yes', host, cmd]
    return subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=timeout)


def log(msg):
    line = time.strftime('%H:%M:%S ') + msg
    print(line, flush=True)
    with open(os.path.join(ROOT, 'sweep.log'), 'a') as f:
        f.write(line + '\n')


class Fatal(RuntimeError):
    """Stops the whole plan: another instance running, host problems, the firmware."""


class BlockStop(RuntimeError):
    """Stops this block; the plan goes on with the next."""


class StartFailed(RuntimeError):
    pass


class FwError(RuntimeError):
    pass


class Deadline(RuntimeError):
    pass


def eth(host=None):
    pat = '|'.join(COUNTERS)
    inner = f'date +%s.%N; ethtool -S {IFACE} | grep -E "^ +({pat}):"; date +%s.%N'
    r = on(host, f"sudo -n sh -c '{inner}'")
    lines = r.stdout.split('\n')
    t0, out = float(lines[0]), {}
    for ln in lines[1:]:
        m = re.match(r'\s*(\w+):\s*(\d+)', ln)
        if m:
            out[m[1]] = int(m[2])
        elif ln.strip():
            out['t'] = (t0 + float(ln)) / 2
    return out


def eth_both():
    res = {}
    th = [threading.Thread(target=lambda h=h: res.__setitem__(h or 'dut', eth(h))) for h in (None, REQ)]
    [t.start() for t in th]
    [t.join() for t in th]
    return res['dut'], res[REQ]


def busy_hosts():
    pat = 'pgrep -a -x "musq-testapp.*|dpdk-testpmd"'
    return (on(None, pat).stdout + on(REQ, pat).stdout).strip()


def fw_healthy():
    r = on(None, f'sudo -n devlink health diagnose pci/{PCI} reporter fw')
    return re.search(r'Syndrome:\s*0\b', r.stdout) is not None


def start_sqns(log_path):
    text = open(log_path, errors='replace').read()
    nums = [int(x, 16) for r in re.findall(r'MUSQ: mu_sq group \d+: .*SQN (0x[0-9a-f]+)\.\.(0x[0-9a-f]+)', text) for x in r]
    nums += [int(x, 16) for x in re.findall(r'MUSQ: software-shared SQ group \d+: .*on SQN (0x[0-9a-f]+)', text)]
    nums += [int(x, 16) for x in re.findall(r'Tx queues \d+\.\.\d+ share SQN (0x[0-9a-f]+)', text)]
    return nums


def note_sqns(log_path):
    """The SQ numbers of a start; a start that logs none (RSS) counts as +0x20."""
    nums = start_sqns(log_path)
    if not nums:
        if sqn['max'] is not None:
            sqn['max'] += 0x20
            sqn['last'] = sqn['max']
        return None
    top = max(nums)
    if sqn['last'] is not None and 0 < top - sqn['last'] <= 0x400:
        sqn['step'] = max(sqn['step'], top - sqn['last'])
    sqn['last'] = top
    sqn['max'] = max(top, sqn['max'] or 0)
    return top


def init_sqns():
    """Every DUT log of any campaign since the boot or the last firmware reset."""
    since = float(re.search(r'^btime (\d+)', open('/proc/stat').read(), re.M)[1])
    for path in glob.glob(os.path.join(RESULTS, '*', 'fw-resets.log')):
        since = max([since] + [float(ln.split()[0]) for ln in open(path) if ln.strip()])
    logs = sorted((os.path.getmtime(f), f) for f in glob.glob(os.path.join(RESULTS, '*', 'raw', '**', 'dut_*.log'),
                                                              recursive=True) if os.path.getmtime(f) > since)
    for _, f in logs:
        note_sqns(f)


def reset_allowed():
    for host in (None, REQ):
        for p in PCIS:
            v = on(host, f'cat /sys/bus/pci/devices/{p}/sriov_numvfs').stdout.strip()
            if v not in ('', '0'):
                return f"{host or DUT}: {p} has {v} VF(s)"
    for host in (None, REQ):
        procs = on(host, 'ps -u michlpd -o comm= 2>/dev/null').stdout.split('\n')
        other = sorted({p.strip() for p in procs if p.strip() and p.strip() not in SHELLS})
        if other:
            return f"{host or DUT}: michlpd runs {','.join(other)}"
    return None


def fw_reset():
    why = reset_allowed()
    if why:
        raise BlockStop(f'a firmware reset is needed (SQN {sqn["max"]:#x}) but not allowed now: {why}')
    log(f"NIC firmware reset: highest SQ number {sqn['max']:#x}, {sqn['step']:#x} per start")
    r = on(None, f'sudo -n devlink dev reload pci/{PCI} action fw_activate')
    if r.returncode:
        raise Fatal(f'devlink reload failed: {r.stderr.strip() or r.stdout.strip()}')
    with open(RESETS, 'a') as f:
        f.write(f"{time.time():.0f} {time.strftime('%F %T')} highest SQN {sqn['max']:#x}\n")
    t = time.time()
    while on(None, f'ip link show {IFACE}').returncode:
        if time.time() - t > 180:
            raise Fatal(f'{IFACE} did not come back after the firmware reset')
        time.sleep(1)
    time.sleep(5)
    odd = ','.join(map(str, range(1, 32, 2)))
    on(None, f'sudo -n ip link set {IFACE} up; sudo -n ethtool -A {IFACE} rx off tx off; '
             f'for f in /proc/irq/*/smp_affinity_list; do echo {odd} | sudo -n tee $f >/dev/null 2>&1; done')
    t = time.time()
    while 'LOWER_UP' not in on(None, f'ip link show {IFACE}').stdout:
        if time.time() - t > 120:
            raise Fatal(f'{IFACE} has no link after the firmware reset')
        time.sleep(1)
    time.sleep(5)
    pause = re.findall(r'^(?:RX|TX):\s+(\w+)', on(None, f'sudo -n ethtool -a {IFACE}').stdout, re.M)
    if not fw_healthy() or pause != ['off', 'off']:
        raise Fatal(f"after the firmware reset: firmware healthy {fw_healthy()}, pause rx/tx {'/'.join(pause)}")
    sqn.update(max=None, last=None, step=SQN_STEP)
    log('NIC firmware reset done: firmware healthy, link up, pause off, IRQs on the odd CPUs')


def sqn_guard(c):
    step = max(sqn['step'], 0x100 if c['G'] == 4 else 0)
    if sqn['max'] is None or sqn['max'] + 3 * step < SQN_LIMIT:
        return
    if not sqn['reset']:
        raise Fatal(f"SQ numbers up to {sqn['max']:#x} since the last reset; the next start could reach "
                    f'{SQN_LIMIT:#x} (finding 27): rerun with --fw-reset')
    fw_reset()


def child_pid(root):
    for p in sh("pgrep -x 'musq-testapp.*'").stdout.split():
        q = int(p)
        while q > 1:
            if q == root:
                return int(p)
            try:
                q = int(re.search(r'PPid:\s*(\d+)', open(f'/proc/{q}/status').read())[1])
            except (OSError, TypeError):
                break
    return None


def stop(proc):
    for sig in ('INT', 'INT', 'KILL'):
        pid = child_pid(proc.pid)
        if pid:
            sh(f'sudo -n kill -s {sig} {pid}')
        else:
            proc.send_signal(2)
        try:
            proc.wait(timeout=180)
            return
        except subprocess.TimeoutExpired:
            pass


def host_problems(host, name, cpus, dut):
    out = []
    pages = '/sys/devices/system/node/node0/hugepages/hugepages-1048576kB/nr_hugepages'
    if on(host, f'cat {pages}').stdout.strip() in ('', '0'):
        out.append(f'{name}: no 1 GB hugepages')
    if on(host, 'mountpoint -q /mnt/huge-1G').returncode:
        out.append(f'{name}: /mnt/huge-1G is not mounted')
    pause = re.findall(r'^(?:RX|TX):\s+(\w+)', on(host, f'sudo -n ethtool -a {IFACE}').stdout, re.M)
    if pause != ['off', 'off']:
        out.append(f"{name}: pause frames not off (rx/tx {'/'.join(pause) or 'unknown'})")
    paths = ' '.join(f'/sys/devices/system/cpu/cpu{c}/cpufreq/scaling_governor' for c in cpus)
    bad = [c for c, g in zip(cpus, on(host, f'cat {paths}').stdout.split()) if g != 'performance']
    if bad:
        out.append(f"{name}: governor is not performance on CPUs {','.join(map(str, bad))}")
    if on(host, 'cat /proc/sys/kernel/numa_balancing').stdout.strip() != '0':
        out.append(f'{name}: kernel.numa_balancing is on')
    # finding 53 (2026-11-23): the poll stalls every core for 0.2-0.6 ms every 327.68 s
    if on(host, 'cat /sys/devices/system/machinecheck/machinecheck0/check_interval').stdout.strip() not in ('', '0'):
        out.append(f'{name}: the machine-check poll is on (scripts/setup_hugepages_pause.sh turns it off)')
    for p in PCIS:
        vfs = on(host, f'cat /sys/bus/pci/devices/{p}/sriov_numvfs').stdout.strip()
        if vfs not in ('', '0'):
            out.append(f'{name}: {p} has {vfs} VF(s), set up by another test')
    if dut:
        even = on(host, 'for i in $(grep mlx5 /proc/interrupts | cut -d: -f1); do cat /proc/irq/$i/smp_affinity_list; '
                        'done').stdout.split()
        lane = {str(x) for x in L16}
        if any(set(e.replace('-', ',').split(',')) & lane for e in even):
            out.append(f'{name}: mlx5 IRQs on even (lane) CPUs')
    return out


# ── parsing ────────────────────────────────────────────────────────────────

def final_totals(csv_path):
    core = defaultdict(dict)
    other = {}
    with open(csv_path) as f:
        for x in csv.reader(f):
            if len(x) != 11 or x[4] != '1':
                continue
            if x[5] == 'core':
                core[x[6]][x[7]] = int(x[8])
            else:
                other[(x[5], x[7])] = int(x[8])
    ids = sorted(core, key=lambda i: int(re.sub(r'\D', '', i) or 0))
    out = dict(ids=ids, core=core,
               app_tx=sum(core[i].get('tx_packets', 0) for i in ids),
               phy_tx=other.get(('xstat', 'tx_phy_packets'), 0),
               offered=other.get(('summary', 'offered_pps'), 0), rx=other.get(('summary', 'rx_pps'), 0))
    out['stranded'] = out['app_tx'] - out['phy_tx']
    for k in SW:
        out[k] = sum(core[i].get(k, 0) for i in ids)
    return out


def parse_app(csv_path):
    win = defaultdict(lambda: defaultdict(dict))
    secs = {}
    with open(csv_path) as f:
        for x in csv.reader(f):
            if len(x) != 11 or x[4] != '0':
                continue
            w = int(x[1])
            secs[w] = float(x[3])
            win[w][(x[5], x[6])][x[7]] = int(x[9])
    off = {w: win[w][('summary', 'port0')].get('offered_pps', 0) / secs[w] for w in win}
    top = max(off.values()) if off else 0
    plat = [w for w in sorted(win) if top and off[w] >= 0.98 * top]
    plat = plat[1:-1] if len(plat) >= 4 else plat
    T = sum(secs[w] for w in plat) or 1
    get = lambda s, i, m: sum(win[w][(s, i)].get(m, 0) for w in plat)  # noqa: E731
    lcores = sorted({i for w in win for s, i in win[w] if s == 'core'}, key=lambda i: int(re.sub(r'\D', '', i) or 0))
    offered, rx, tx = (get('summary', 'port0', k) for k in ('offered_pps', 'rx_pps', 'tx_pps'))
    refused = sum(get('core', c, 'tx_drops') for c in lcores)
    busy, cyc = [], []
    pkts = bursts = wcyc = 0
    for c in lcores:
        u, a, n = get('core', c, 'cycles_used'), get('core', c, 'cycles_wasted'), get('core', c, 'rx_packets')
        busy.append(100 * u / (u + a) if u + a else 0)
        cyc.append(u / n if n else 0)
        pkts += n
        bursts += get('core', c, 'rx_bursts')
        wcyc += get('core', c, 'work_cycles')
    rxc = [get('core', c, 'rx_packets') for c in lcores]
    fin = final_totals(csv_path)
    out = dict(offered_mpps=offered / T / 1e6, delivered_mpps=rx / T / 1e6, forwarded_mpps=tx / T / 1e6,
               tx_phy_mpps=get('xstat', 'port0', 'tx_phy_packets') / T / 1e6, refused=refused / rx if rx else 1,
               lost=max(0, offered - rx) / offered if offered else 1,
               nic_discard_mpps=get('summary', 'port0', 'nic_discards') / T / 1e6,
               rx_missed_mpps=get('port', 'port0', 'rx_missed') / T / 1e6, cpu_avg=sum(busy) / len(busy) if busy else 0,
               cpu_max=max(busy) if busy else 0, cyc_per_pkt=sum(cyc) / len(cyc) if cyc else 0,
               work_cyc_per_pkt=wcyc / pkts if pkts else 0, avg_rx_burst=pkts / bursts if bursts else 0,
               windows=len(plat), cpu_per_core='/'.join(f'{b:.1f}' for b in busy),
               rx_per_core_mpps='/'.join(f'{n / T / 1e6:.2f}' for n in rxc),
               tx_per_core_mpps='/'.join(f"{get('core', c, 'tx_packets') / T / 1e6:.2f}" for c in lcores),
               refused_per_core='/'.join(str(get('core', c, 'tx_drops')) for c in lcores),
               refused_whole_run=sum(fin['core'][i].get('tx_drops', 0) for i in fin['ids']),
               rx_lost_whole_run=fin['offered'] - fin['rx'],
               final_rx_per_core='/'.join(str(fin['core'][i].get('rx_packets', 0)) for i in fin['ids']),
               final_tx_per_core='/'.join(str(fin['core'][i].get('tx_packets', 0)) for i in fin['ids']),
               final_drops_per_core='/'.join(str(fin['core'][i].get('tx_drops', 0)) for i in fin['ids']),
               final_app_tx=fin['app_tx'], final_phy_tx=fin['phy_tx'], stranded=fin['stranded'])
    for k in SW:
        out[f'{k}_per_s'] = sum(get('core', c, k) for c in lcores) / T
        out[f'final_{k}'] = fin[k]
    return out


def parse_requester(log_path):
    last = {}
    lines = open(log_path, errors='replace').read().splitlines()
    for ln in lines:
        head, _, rest = ln.partition('|')
        key = REQ_ROWS.get(head.strip())
        if key:
            last[key] = [int(re.match(r'\s*([\d,]*)', c)[1].replace(',', '') or 0) for c in rest.split('|')]
    out = {k: sum(v) for k, v in last.items()}
    if 'sn_max_back' in last:
        out['sn_max_back'] = max(last['sn_max_back'])
    starts = [i for i, ln in enumerate(lines) if ln.startswith('=== RTT since measurement start')]
    if starts:
        for ln in lines[starts[-1]:starts[-1] + 16]:
            cells = [c.strip() for c in ln.split('|')]
            if cells and cells[0] in RTT_ROWS and len(cells) > 1:
                v = cells[1]
                key = 'rtt_' + cells[0].replace(' us', '').lower()
                out[key] = None if v == '-' else float(v.replace(',', ''))
    for name in RTT_COUNTERS:
        rows = [ln for ln in lines if ln.startswith(name + ' ')]
        if rows:
            cells = [c.strip() for c in rows[-1].split('|')][1:]
            out[name.lower().replace(' ', '_').replace('-', '_')] = sum(
                int(re.match(r'[\d,]+', c).group().replace(',', '')) for c in cells if re.match(r'[\d,]+', c))
    if out.get('req_sent'):
        out['matched_pct'] = 100.0 * (out.get('resp_matched') or 0) / out['req_sent']
    return out


def in_flight_now(log_path):
    rows = [ln for ln in open(log_path, errors='replace') if ln.startswith('SQ in flight now')]
    return ' / '.join(c.strip() for c in rows[-1].split('|')[1:] if c.strip() not in ('', '-')) if rows else ''


def check_flows_hash_apart(log_path, ips):
    group = dict(re.findall(r'hash probe: (\S+) -> \S+ lands in group (\d+)', open(log_path, errors='replace').read()))
    found = [group.get(ip) for ip in ips]
    if None in found or len(set(found)) != len(found):
        raise BlockStop(f'the flows {ips} do not land in different groups ({found}), see {log_path}')


def pick_flows(log_path, groups):
    first = {}
    for ip, g in re.findall(r'hash probe: (\S+) -> \S+ lands in group (\d+)', open(log_path, errors='replace').read()):
        first.setdefault(int(g), ip)
    if len(first) != groups:
        raise BlockStop(f'the probe found flows for {len(first)} of {groups} groups, see {log_path}')
    return ','.join(first[g] for g in range(groups))


# ── one run ────────────────────────────────────────────────────────────────

def check_deadline():
    if DEADLINE[0] and time.time() > DEADLINE[0]:
        raise Deadline('deadline reached')


def run_one(block, name, target, tag, work='fixed:0', knob=None, frame=128, per_src=None, phases=None,
            stream_load=None):
    """One DUT start, one requester run (or several phases, or a stream run), the counters of
    both ports around it. Returns the row."""
    check_deadline()
    c = CASES[name]
    dlog, qlog, ccsv = (os.path.join(RAW, f'{p}_{tag}.{e}') for p, e in (('dut', 'log'), ('req', 'log'), ('dut', 'csv')))
    sh(f'sudo -n rm -f {ccsv}')
    who = busy_hosts()
    if who:
        raise Fatal('another instance is running, not starting: ' + who)
    sqn_guard(c)
    if not fw_healthy():
        raise FwError(f'the NIC firmware is in error before {tag} (finding 27)')
    with open(dlog, 'w') as f:
        dut = subprocess.Popen(dut_cmd(c, ccsv, work, knob), shell=True, cwd=REPO, stdin=subprocess.DEVNULL, stdout=f,
                               stderr=subprocess.STDOUT)
    qlogs = []
    snaps = []
    stream_out = ''
    try:
        t = time.time()
        while open(dlog, errors='replace').read().count('entering main loop') < c['n']:
            if dut.poll() is not None or time.time() - t > 120:
                text = open(dlog, errors='replace').read()
                if dut.poll() is not None and 'DOCA pipeline init failed' in text:
                    keep = dlog[:-4] + f'.fail{time.strftime("%H%M%S")}.log'
                    os.replace(dlog, keep)
                    raise StartFailed(f'{tag}: DOCA pipeline init failed, see {keep}')
                if not fw_healthy():
                    raise FwError(f'{tag}: DUT not ready and the NIC firmware in error, see {dlog}')
                raise BlockStop(f'{tag}: DUT not ready, see {dlog}')
            time.sleep(0.1)
        top = note_sqns(dlog)
        ips = None
        if c['traffic'] == 'hw':
            if c['G'] == 1:
                ips = FLOW_IPS[0]
            elif c['G'] == 2:
                check_flows_hash_apart(dlog, FLOW_IPS)
                ips = ','.join(FLOW_IPS)
            else:
                ips = pick_flows(dlog, c['G'])
        elif c['traffic'] == 'hw2':
            ips = ','.join(c['ips'])
        time.sleep(1)
        steps = phases or [(per_src, 7)]
        s0_dut, s0_req = eth_both()
        snaps.append((s0_dut, s0_req))
        need = min(1e6, max(target, 0.05) * 1e6)
        for k, (ps, dur) in enumerate(steps):
            ql = qlog if len(steps) == 1 else qlog[:-4] + f'.p{k + 1}.log'
            qlogs.append(ql)
            cmd = req_cmd(c, sum(ps) if ps else target, frame, ips, ps, dur, stream_tag=tag)
            with open(ql, 'w') as f:
                reqp = subprocess.Popen(['ssh', '-o', 'BatchMode=yes', REQ, cmd], stdin=subprocess.DEVNULL, stdout=f,
                                        stderr=subprocess.STDOUT)
            if k == 0:
                t = time.time()
                while eth()['rx_packets_phy'] - s0_dut['rx_packets_phy'] < need:
                    if reqp.poll() is not None or time.time() - t > 60:
                        raise BlockStop(f'{tag}: no traffic, see {ql}')
                    time.sleep(0.5)
                time.sleep(2)
                a_dut, a_req = eth_both()
                time.sleep(2)
                b_dut, b_req = eth_both()
            req_rc = reqp.wait()
            if req_rc:
                raise BlockStop(f'{tag}: requester exited {req_rc}, see {ql}')
            snaps.append(eth_both())
        time.sleep(1.5)
        s1_dut, s1_req = eth_both()
        if c['traffic'] == 'stream':
            r = on(REQ, f'cd {REPO} && python3 scripts/stream_compare.py {SHM}/in.bin {SHM}/run_{tag}.w0; '
                        f'rm -f {SHM}/run_{tag}.*', timeout=900)
            stream_out = r.stdout + r.stderr
            with open(os.path.join(RAW, f'cmp_{tag}.txt'), 'w') as f:
                f.write(stream_out)
    finally:
        stop(dut)
    if not fw_healthy():
        raise FwError(f'the NIC firmware went into error during {tag}; the run is not recorded (finding 27)')
    r = parse_app(ccsv)
    q = {}
    for ql in qlogs:
        for key, v in parse_requester(ql).items():
            if isinstance(v, (int, float)) and key in q and not key.startswith('rtt_') and key != 'matched_pct':
                q[key] = q[key] + v if key != 'sn_max_back' else max(q[key], v)
            else:
                q[key] = v
    esp = c['traffic'] in ('hw', 'hw2', 'esp_sw', 'stream')
    if esp and 'sn_reorders' not in q and c['traffic'] != 'stream':
        raise BlockStop(f'{tag}: the requester reported no ESP SN check, see {qlogs[-1]}')
    if q.get('spi_foreign') and not phases:
        raise BlockStop(f"{tag}: {q['spi_foreign']} responses with a foreign SPI, see {qlogs[-1]}")
    # Up to STRAY frames the NIC counts at RX but the app never sees (MAC control and other
    # non-test frames, finding 27) are not a loss; RX is a steady-state loss only when the whole
    # run lost packets too (a mismatch inside the 1 s windows alone is window timing).
    fails = []
    lost_run = r['rx_lost_whole_run'] > STRAY
    if r['refused'] > 1e-4:
        fails.append('TX')
    if r['lost'] > 1e-4 and lost_run:
        fails.append('RX')
    if (r['refused_whole_run'] or lost_run) and not fails:
        fails.append('DROP')
    gen_target = sum(steps[-1][0]) if steps[-1][0] else target
    if c['traffic'] != 'stream' and r['offered_mpps'] < 0.98 * gen_target:
        fails.append('GEN')
    if c['order'] == 'enforce' and q.get('sn_reorders'):
        fails.append('ORDER')
    d = lambda s0, s1, k: s1[k] - s0[k]  # noqa: E731
    dt_d, dt_q = b_dut['t'] - a_dut['t'], b_req['t'] - a_req['t']
    row = dict(time=time.strftime('%F %T'), block=block, case=name, work=work, knob=knob_label(knob), frame=frame,
               target_mpps=target, per_src='/'.join(f'{x:g}' for x in per_src) if per_src else '', phase=block, tag=tag,
               limit='+'.join(fails), tx_refused_pct=100 * r['refused'], rx_lost_pct=100 * r['lost'],
               d50_tx_total=d(s0_req, s1_req, 'tx_packets_phy'), d51_rx_total=d(s0_dut, s1_dut, 'rx_packets_phy'),
               d51_tx_total=d(s0_dut, s1_dut, 'tx_packets_phy'), d50_rx_total=d(s0_req, s1_req, 'rx_packets_phy'),
               steady_d51_tx_mpps=d(a_dut, b_dut, 'tx_packets_phy') / dt_d / 1e6,
               steady_d50_rx_mpps=d(a_req, b_req, 'rx_packets_phy') / dt_q / 1e6,
               steady_d51_discard_mpps=(d(a_dut, b_dut, 'rx_prio0_buf_discard') + d(a_dut, b_dut, 'rx_discards_phy'))
               / dt_d / 1e6, in_flight_now=in_flight_now(dlog), sqn_top=hex(top) if top else '', **r)
    row.update({k: q.get(k, 0) for k in ('sn_reorders', 'sn_max_back', 'sn_gap_pkts', 'spi_foreign', 'req_rx_missed',
                                         'req_lost')})
    for k in ('req_sent', 'resp_matched', 'resp_unmatched', 'matched_pct', 'rtt_samples', 'rtt_min', 'rtt_mean',
              'rtt_p50', 'rtt_p90', 'rtt_p99', 'rtt_p99.9', 'rtt_p99.99', 'rtt_max'):
        row[k] = q.get(k, '')
    if c['traffic'] in ('esp_sw', 'udp_rtt'):
        row['rtt_valid'] = bool(q.get('matched_pct') and q['matched_pct'] >= 99.9 and r['lost'] <= 1e-4 and
                                r['refused'] <= 1e-4)
    if phases:
        row['phases'] = ';'.join(f"{'/'.join(f'{x:g}' for x in ps)}x{dur}s" for ps, dur in phases)
        for k in range(len(phases)):
            (d0, q0), (d1, q1) = snaps[k], snaps[k + 1]
            T = d1['t'] - d0['t']
            row[f'p{k + 1}_offered_mpps'] = (q1['tx_packets_phy'] - q0['tx_packets_phy']) / T / 1e6
            row[f'p{k + 1}_forwarded_mpps'] = (d1['tx_packets_phy'] - d0['tx_packets_phy']) / T / 1e6
    if c['traffic'] == 'stream':
        m = re.search(r'VERDICT:\s*(\w+)', stream_out)
        row['stream_verdict'] = m[1] if m else 'NONE'
        m = re.search(r'in order (\d+), reordered (\d+), gaps (\d+) .*?duplicates (\d+), bad index \d+, corrupted (\d+), '
                      r'missing (\d+)', stream_out)
        if m:
            (row['stream_in_order'], row['stream_reordered'], row['stream_gaps'], row['stream_dups'],
             row['stream_corrupted'], row['stream_missing']) = (int(x) for x in m.groups())
        m = re.search(r'reorder extent \(chunks\): max (\d+), mean ([\d.]+)', stream_out)
        if m:
            row['stream_ext_max'], row['stream_ext_mean'] = int(m[1]), float(m[2])
        m = re.search(r'\((\d+) refused by the requester', stream_out)
        row['stream_req_tx_refused'] = int(m[1]) if m else ''
        row['stream_load_pred'] = stream_load
    row['pass'] = not fails
    row['sn_reorder_pct'] = 100 * q.get('sn_reorders', 0) / row['d50_rx_total'] if row['d50_rx_total'] else 0
    row['link_loss_to_dut'] = row['d50_tx_total'] - row['d51_rx_total']
    row['link_loss_to_req'] = row['d51_tx_total'] - row['d50_rx_total']
    extra = ''
    if row.get('rtt_p50') not in ('', None):
        extra = f" rtt p50 {row['rtt_p50']} p99 {row['rtt_p99']} p99.9 {row['rtt_p99.9']} max {row['rtt_max']} us " \
                f"matched {row['matched_pct']:.2f}%"
    if phases:
        extra = f" phase fwd {row['p1_forwarded_mpps']:.2f} -> {row['p2_forwarded_mpps']:.2f}"
    if c['traffic'] == 'stream':
        extra = f" stream {row['stream_verdict']} reordered {row.get('stream_reordered', '?')} " \
                f"missing {row.get('stream_missing', '?')}"
    log(f"{block:4s} {name:16s} {work:16s} {knob_label(knob):14s} f{frame} {target:7.2f} -> "
        f"{'PASS' if not fails else 'FAIL ' + row['limit']:12s} off {r['offered_mpps']:6.2f} fwd {r['forwarded_mpps']:6.2f} "
        f"refused {100 * r['refused']:6.3f}% rxlost {100 * r['lost']:6.3f}% cpu {r['cpu_avg']:5.1f} cyc "
        f"{r['cyc_per_pkt']:5.0f} run: refused {r['refused_whole_run']} rxlost {r['rx_lost_whole_run']} stranded "
        f"{r['stranded']} reorders {q.get('sn_reorders', 0)} ({row['sn_reorder_pct']:.3f}%){extra}")
    return row


def attempt(fn):
    for k in range(3):
        try:
            return fn()
        except (StartFailed, FwError) as e:
            if k == 2 or (isinstance(e, FwError) and not sqn['reset']):
                raise Fatal(str(e))
            log(f'retry: {e}')
            time.sleep(5)
            if sqn['reset'] and not fw_healthy():
                fw_reset()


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


def done_tags(block):
    return {r['tag'] for r in rows_of(os.path.join(ROOT, f'runs-{block}.csv'))}


def fixed(block, name, target, tag, **kw):
    if tag in done_tags(block):
        return None
    row = attempt(lambda: run_one(block, name, target, tag, **kw))
    append(os.path.join(ROOT, f'runs-{block}.csv'), COLS, row)
    time.sleep(2)
    return row


def state():
    try:
        return json.load(open(STATE))
    except (OSError, ValueError):
        return {}


def set_state(**kw):
    s = state()
    s.update(kw)
    json.dump(s, open(STATE, 'w'), indent=1)


# ── strict search ──────────────────────────────────────────────────────────

def resolution(rate):
    return 0.5 if rate >= 40 else 0.25 if rate >= 20 else 0.1


def snap(rate, res):
    return round(math.floor(rate / res + 1e-9) * res, 2)


seq = defaultdict(int)


def point_id(block, name, work, knob, frame):
    return f'{block}|{name}|{work}|{knob_label(knob)}|{frame}'


def strict(block, name, start, work='fixed:0', knob=None, frame=128):
    pid = point_id(block, name, work, knob, frame)
    pts = {r['point']: r for r in rows_of(os.path.join(ROOT, f'points-{block}.csv'))}
    if pid in pts:
        return pts[pid]
    if DEADLINE[0] and time.time() > DEADLINE[0] - 300:
        raise Deadline(f'not starting {pid}: under 5 min left')
    log(f'{block} point {pid}: start {start} Mpps')
    res = resolution(start)
    start = snap(start, res)
    step = 4 * res
    results = defaultdict(list)
    base = f"{block}_{name}_{label(work)}_{label(knob_label(knob))}_f{frame}"
    runs_path = os.path.join(ROOT, f'runs-{block}.csv')
    for r in rows_of(runs_path):
        if r['tag'].startswith(base + '_r'):
            seq[(base, round(float(r['target_mpps']), 2))] += 1

    def at(rate, phase):
        rate = round(rate, 2)
        seq[(base, rate)] += 1
        tag = f'{base}_r{rate:g}_{seq[(base, rate)]}'
        row = attempt(lambda: run_one(block, name, rate, tag, work=work, knob=knob, frame=frame))
        row['phase'] = phase
        append(runs_path, COLS, row)
        time.sleep(2)
        results[rate].append(row)
        return row['pass']

    lo = hi = None
    rate = start
    if at(rate, 'ladder'):
        lo = rate
        while hi is None:
            rate = round(rate + step, 2)
            if rate > 140:
                raise BlockStop(f'{pid}: nothing fails below 140 Mpps')
            if at(rate, 'ladder'):
                lo = rate
            else:
                hi = rate
    else:
        hi = rate
        while lo is None:
            rate = round(rate - step, 2)
            if rate <= 0:
                raise BlockStop(f'{pid}: fails at every rate')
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
            raise BlockStop(f'{pid}: confirm stepped down to 0')
    ok = results[lo]
    fail = next((r for r in results[hi] if not r['pass']), None)
    mean = lambda k: sum(float(r[k]) for r in ok) / len(ok)  # noqa: E731
    fwd = mean('forwarded_mpps')
    cpu_cores = [sum(x) / len(x) for x in zip(*([float(v) for v in r['cpu_per_core'].split('/')] for r in ok))]
    dbr = mean('sw_db_rings_per_s') + mean('sw_db_busy_per_s')
    cpr = mean('sw_comp_calls_per_s') + mean('sw_comp_busy_per_s')
    p = dict(point=pid, block=block, case=name, work=work, knob=knob_label(knob), frame=frame, max_mpps=lo,
             generator_bound=bool(fail and fail['limit'] == 'GEN'), forwarded_mpps=fwd,
             forwarded_min=min(r['forwarded_mpps'] for r in ok), forwarded_max=max(r['forwarded_mpps'] for r in ok),
             offered_mpps=mean('offered_mpps'), cpu_avg=mean('cpu_avg'), cpu_max=max(r['cpu_max'] for r in ok),
             cpu_per_core='/'.join(f'{x:.1f}' for x in cpu_cores), cyc_per_pkt=mean('cyc_per_pkt'),
             work_cyc_per_pkt=mean('work_cyc_per_pkt'), core_ns_per_pkt=1000 * CASES[name]['n'] / fwd,
             sn_reorder_pct=mean('sn_reorder_pct'),
             sw_db_busy_frac=mean('sw_db_busy_per_s') / dbr if dbr else '',
             sw_comp_busy_frac=mean('sw_comp_busy_per_s') / cpr if cpr else '',
             first_fail_mpps=hi, first_fail_limit=fail['limit'] if fail else '',
             first_fail_refused_pct=fail['tx_refused_pct'] if fail else '',
             first_fail_lost_pct=fail['rx_lost_pct'] if fail else '',
             first_fail_forwarded_mpps=fail['forwarded_mpps'] if fail else '',
             first_fail_cpu_avg=fail['cpu_avg'] if fail else '', resolution=res, start_mpps=start,
             runs=sum(len(v) for v in results.values()), passing_runs_at_max=len(ok))
    append(os.path.join(ROOT, f'points-{block}.csv'), POINT_COLS, p)
    log(f"{block} point {pid} done: max {lo:g} Mpps (forwarded {fwd:.2f}, cpu {p['cpu_avg']:.1f} %), {hi:g} fails "
        f"{p['first_fail_limit']}, {p['runs']} runs")
    return p


# ── blocks ─────────────────────────────────────────────────────────────────

# Start rates from the existing strict points (../musq2x2-work-2026-11-02) and findings 16, 25, 31.
A3_WORKS = [('exp:50', 50), ('exp:100', 100), ('bimodal:0/5000/1', 50), ('bimodal:0/1000/10', 100)]
A3_START = {('swsq2x2s', 50): 31.25, ('swsq2x2s', 100): 21.25, ('musq2x2', 50): 34.0, ('musq2x2', 100): 22.5,
            ('rss2', 50): 18.5, ('rss2', 100): 11.8, ('swsq2x2s', 150): 16.2, ('musq2x2', 150): 16.9,
            ('rss2', 150): 8.3}
C1_POINTS = [('swsq1x2s', 40), ('musq1x2', 44), ('swsq4x2s', 90), ('musq4x2', 100), ('swsq1x4s', 34),
             ('musq1x4', 44), ('swsq1x8s', 30), ('musq1x8', 40), ('rss4', 100), ('rss8', 105),
             ('swsq1x16s', 25), ('musq1x16', 35), ('swsq4x4s', 100), ('musq4x4', 100), ('rss16', 105)]
C2_START = {'swsq1x2s': {98: 40, 256: 36, 512: 28, 1024: 19, 1518: 14},
            'musq1x2': {98: 42, 256: 38, 512: 29.5, 1024: 19.75, 1518: 14.5},
            'rss2': {98: 55, 256: 52, 512: 44, 1024: 22, 1518: 15}}
D2_KNOBS = [{'comp_n': 16}, {'comp_n': 32}, {'comp_n': 64}, {'comp_n': 256}, {'comp_n': 512}, {'inflight': 4096},
            {'inflight': 2048}, {'txd': 2048}, {'txd': 4096}, {'txd': 16384}, {'burst': 16}, {'burst': 64},
            {'tx_mode': 'immediate'}, {'pool': 16383}, {'pool': 65535}]
SHARED_KNOBS = {'comp_n', 'txd', 'burst', 'tx_mode'}  # also apply to mu_sq (comp_n) and RSS (the others)


def spin_ns(w):
    """What `--work fixed:<w>` really spins (finding 27, ../musq2x2-work-2026-11-02/spin-cost.csv)."""
    tab = {int(r['ns']): float(r['mean_ns']) for r in rows_of(os.path.join(RESULTS, 'musq2x2-work-2026-11-02',
                                                                          'spin-cost.csv'))}
    if w == 0:
        return 0.0
    if w in tab:
        return tab[w]
    return 22.5 + 29.2 * math.ceil((w - 10) / 29.2)


def block_smoke():
    """Every command form once, with its checks; the stream requester's rate."""
    path = os.path.join(ROOT, 'runs-smoke.csv')
    have = done_tags('smoke')
    forms = [('p_swsq1x2s', 5, dict(per_src=(2.5, 2.5))), ('p_claims1x2', 5, dict(per_src=(2.5, 2.5))),
             ('p_musq1x2', 5, dict(per_src=(2.5, 2.5))), ('p_rss2', 5, dict(per_src=(2.5, 2.5))),
             ('swsq2x2s', 5, {}), ('musq2x2', 5, {}), ('rss2', 5, {}), ('swsq1x2s', 5, {}), ('musq1x2', 5, {}),
             ('swsq4x2s', 5, {}), ('swsq1x16s', 5, {}), ('musq1x16', 5, {}), ('swsq4x4s', 5, {}), ('musq4x4', 5, {}),
             ('rss16', 5, {}), ('rtt_swsq1x2s', 1, dict(work='header')), ('rtt_musq1x2', 1, dict(work='header')),
             ('rtt_rss2', 1, dict(work='header')), ('rtt_pr_swsq1x2s', 1, dict(work='header')),
             # block CMP's new forms
             ('p_rss4', 5, {}), ('p_rss8', 5, {}), ('swsq2x4s', 5, {}), ('musq2x4', 5, {})]
    for name, rate, kw in forms:
        tag = f'smoke_{name}'
        if tag in have:
            continue
        row = attempt(lambda: run_one('smoke', name, rate, tag, **kw))
        append(path, COLS, row)
        time.sleep(2)
        c = CASES[name]
        if name.startswith('p_rss'):
            if row['stranded']:
                raise Fatal(f"smoke: RSS shows {row['stranded']} stranded packets: the stranded count is wrong")
            share = [float(x) for x in row['rx_per_core_mpps'].split('/')]
            if min(share) < 0.8 * sum(share) / len(share):
                raise Fatal(f"smoke: --steer-src did not give each SA its own core ({row['rx_per_core_mpps']})")
            if c['order'] == 'enforce' and not row['pass']:
                raise BlockStop(f"smoke: {name} failed at {rate} Mpps: {row['limit']}")
        if name in ('swsq2x4s', 'musq2x4') and not row['pass']:
            raise BlockStop(f"smoke: {name} failed at {rate} Mpps: {row['limit']}")
        if c['traffic'] in ('esp_sw', 'udp_rtt') and not row['rtt_valid']:
            log(f"smoke: {name}: RTT not valid (matched {row['matched_pct']}, lost {row['rx_lost_pct']} %)")
        elif c['traffic'] not in ('esp_sw', 'udp_rtt') and not c['plain'] and not row['pass']:
            log(f"smoke: {name} failed at 5 Mpps: {row['limit']}")
    # the stream test: the input file, then the rate one requester lcore keeps IDENTICAL (plain RSS DUT)
    r = on(REQ, f'test -s {SHM}/in.bin && stat -c %s {SHM}/in.bin')
    if r.returncode or int(r.stdout.strip() or 0) != 184 * STREAM_CHUNKS:
        log(f'stream input: writing {SHM}/in.bin ({184 * STREAM_CHUNKS / 1e9:.1f} GB) on {REQ}')
        r = on(REQ, f'mkdir -p {SHM} && head -c {184 * STREAM_CHUNKS} /dev/urandom > {SHM}/in.bin && stat -c %s '
                    f'{SHM}/in.bin', timeout=1800)
        if r.returncode:
            raise Fatal(f'stream input file: {r.stderr.strip()}')
    best = state().get('stream_rate')
    if best is None:
        # the rate one requester lcore really offers with the file and still comes back IDENTICAL
        # (it caps near 10 Mpps whatever it is asked: smoke 2026-11-07)
        best = 0
        for rate in (8, 12, 16):
            tag = f'smoke_s_rss2_r{rate}'
            row = next((x for x in rows_of(path) if x['tag'] == tag), None)
            if row is None:
                row = attempt(lambda: run_one('smoke', 's_rss2', rate, tag))
                append(path, COLS, row)
            if row['stream_verdict'] == 'IDENTICAL':
                best = max(best, math.floor(min(float(rate), float(row['offered_mpps']))))
            else:
                break
        if not best:
            raise BlockStop('stream: one requester lcore does not keep IDENTICAL even at 8 Mpps against RSS2')
        set_state(stream_rate=best)
    log(f'smoke done; stream rate {best} Mpps per requester lcore')


def block_K0():
    p = strict('K0', 'swsq2x2s', 74.0)
    m = float(p['max_mpps'])
    set_state(k0=m)
    if not 73.0 <= m <= 75.0:
        raise Fatal(f'control K0: swsq2x2s at 0 ns gives {m:g} Mpps, not 74 +- 1: check the host before going on')


def block_K1():
    m = state().get('k0') or 74.0
    for rep in (1, 2, 3):
        fixed('K1', 'swsq2x2s', m, f'K1_swsq2x2s_r{m:g}_{rep}')
    rows = rows_of(os.path.join(ROOT, 'runs-K1.csv'))
    log(f"K1: {sum(r['pass'] == 'True' for r in rows)} of {len(rows)} runs pass at K0's {m:g} Mpps")


def block_A1(ra=16.0):
    for rep in (1, 2, 3):
        for name in ('p_swsq1x2s', 'p_claims1x2', 'p_musq1x2', 'p_rss2'):
            fixed('A1', name, ra, f'A1_{name}_r{ra:g}-0_{rep}', per_src=(ra, 0.0))


def block_A1b(ra=16.0):
    for rep in (1, 2, 3):
        for name in ('p_swsq1x2s', 'p_musq1x2'):
            fixed('A1b', name, 2 * ra, f'A1b_{name}_r{ra:g}_{rep}', phases=[((ra, 0.0), 3), ((ra, ra), 7)])


def block_A2(ra=16.0, blk='A2'):
    ratios = [1, 0.9, 0.75, 0.5, 0.25, 0.1, 0.01]
    reps = {'p_swsq1x2s': 2, 'p_musq1x2': 2, 'p_claims1x2': 1, 'p_rss2': 1}
    for rep in (1, 2):
        for x in ratios:
            for name, n in reps.items():
                if rep <= n:
                    rb = round(ra * x, 3)
                    fixed(blk, name, ra + rb, f'{blk}_{name}_ra{ra:g}_x{x:g}_{rep}', per_src=(ra, rb))


def block_A3(works=A3_WORKS, blk='A3'):
    for work, mean in works:
        for name in ('swsq2x2s', 'musq2x2', 'rss2'):
            strict(blk, name, A3_START[(name, mean)], work=work)


def block_B2(work='fixed:0', blk='B2', base=None):
    maxes = base or {'swsq2x2s': state().get('k0') or 74.0, 'musq2x2': 75.5}
    fr = [0.5, 0.7, 0.8, 0.9, 0.95, 1.0, 1.03, 1.06, 1.1, 1.2]
    for rep in (1, 2):
        for f in fr:
            for name, m in maxes.items():
                rate = round(m * f, 2)
                fixed(blk, name, rate, f'{blk}_{name}_{label(work)}_x{f:g}_{rep}', work=work)


def block_B3():
    R = state().get('stream_rate')
    if not R:
        raise BlockStop('B3: no stream rate (the smoke block sets it)')
    # load = R / capacity, capacity = 2 cores x 1000 / (42 ns + the spin) Mpps
    plan = []
    for target in (0.5, 0.75, 0.9, 1.05, 1.25):
        best = min(range(0, 301, 10), key=lambda w: abs(R / (2000 / (42 + spin_ns(w))) - target))
        if best not in [w for w, _ in plan]:
            plan.append((best, R / (2000 / (42 + spin_ns(best)))))
    log(f"B3: stream at {R} Mpps, work {[w for w, _ in plan]} ns, predicted load "
        f"{['%.2f' % x for _, x in plan]}")
    for w, load in plan:
        for name in ('s_swsq1x2s', 's_musq1x2'):
            fixed('B3', name, R, f'B3_{name}_w{w}', work=f'fixed:{w}', stream_load=load)
    w, load = plan[len(plan) // 2]
    fixed('B3', 's_claims1x2', R, f'B3_s_claims1x2_w{w}', work=f'fixed:{w}', stream_load=load)


def block_C1():
    for name, start in C1_POINTS:
        strict('C1', name, start)


def block_D1():
    rates = [0.1, 4, 10, 20, 30, 36]
    for rep in (1, 2):
        for rate in rates:
            for name in ('rtt_swsq1x2s', 'rtt_musq1x2', 'rtt_rss2'):
                fixed('D1', name, rate, f'D1_{name}_r{rate:g}_{rep}', work='header')
    for rate in rates:
        fixed('D1', 'rtt_pr_swsq1x2s', rate, f'D1_rtt_pr_swsq1x2s_r{rate:g}_1', work='header')
    for rep in (1, 2):
        for name in ('rtt_swsq1x2s', 'rtt_musq1x2', 'rtt_rss2'):
            fixed('D1', name, 0.1, f'D1_{name}_acc_r0.1_{rep}', work='header', knob={'tx_mode': 'accumulate'})


def block_C2():
    for frames in ((98, 256, 512), (1024, 1518)):
        for frame in frames:
            for name in ('swsq1x2s', 'musq1x2', 'rss2'):
                strict('C2', name, C2_START[name][frame], frame=frame)


def block_D2():
    target = 85.0
    for rep in (1, 2):
        for knob in [None] + D2_KNOBS:
            fixed('D2', 'swsq2x2s', target, f'D2_screen_{label(knob_label(knob))}_{rep}', knob=knob)
    rows = [r for r in rows_of(os.path.join(ROOT, 'runs-D2.csv')) if r['tag'].startswith('D2_screen_')]
    fwd = defaultdict(list)
    for r in rows:
        fwd[r['knob']].append(float(r['forwarded_mpps']))
    mean = {k: sum(v) / len(v) for k, v in fwd.items()}
    ranked = sorted((k for k in mean if k != 'default'), key=lambda k: -mean[k])
    log('D2 screen at 85 Mpps offered, forwarded: ' + ', '.join(f'{k} {mean[k]:.2f}' for k in ['default'] + ranked))
    knobs = {knob_label(k): k for k in D2_KNOBS}
    top = [knobs[k] for k in ranked[:3]]
    for k in top:
        strict('D2', 'swsq2x2s', 74.0, knob=k)
    shared = [k for k in top if set(k) <= SHARED_KNOBS]
    if not shared:
        log('D2: no shared knob among the top 3: no baselines')
        return
    best = shared[0]
    if set(best) <= {'comp_n', 'txd', 'burst', 'tx_mode'}:
        strict('D2', 'musq2x2', 75.5, knob=best)
    if set(best) <= {'txd', 'burst', 'tx_mode'}:
        strict('D2', 'rss2', 57.5, knob=best)


def block_S():
    block_A3(works=[('exp:150', 150), ('bimodal:0/2000/5', 100)], blk='S-A3')
    block_B2(work='fixed:50', blk='S-B2', base={'swsq2x2s': 31.25, 'musq2x2': 34.0})
    block_A2(ra=8.0, blk='S-A2')


# Block CMP (2026-11-07, after the night plan was stopped): stride against mu_sq and RSS on
# (1) max throughput: the strict loss-free in-order max and the most forwarded under overload,
# (2) packets stranded in the SQ when the DUT stops, (3) ESP SN order from 0.9x to 1.5x each
# case's own strict max. RSS at equal cores with one NIC-ESP SA per core (--steer-src), plus the
# RSS2 UDP reference of findings 28 and 32 (no order check). Each (layout, work) set finishes
# before the next starts.
GEN_CAP = 110.0  # Mpps the requester's NIC ESP encapsulation can offer (memory: TX ceiling 112)
CMP_FR = [0.9, 0.95, 1.0, 1.03, 1.06, 1.1, 1.2, 1.35, 1.5]
CMP_SETS = [('2x2', ['swsq2x2s', 'musq2x2', 'p_rss4', 'rss2']), ('2x4', ['swsq2x4s', 'musq2x4', 'p_rss8'])]
CMP_WORKS = ['fixed:0', 'fixed:100']
CMP_START = {('swsq2x2s', 'fixed:0'): 73.5, ('musq2x2', 'fixed:0'): 75.5, ('p_rss4', 'fixed:0'): 100.0,
             ('rss2', 'fixed:0'): 57.5, ('swsq2x4s', 'fixed:0'): 72.0, ('musq2x4', 'fixed:0'): 71.5,
             ('p_rss8', 'fixed:0'): 105.0,
             ('swsq2x2s', 'fixed:100'): 21.25, ('musq2x2', 'fixed:100'): 22.5, ('p_rss4', 'fixed:100'): 23.0,
             ('rss2', 'fixed:100'): 11.8, ('swsq2x4s', 'fixed:100'): 41.0, ('musq2x4', 'fixed:100'): 44.5,
             ('p_rss8', 'fixed:100'): 46.0}


def is_true(v):
    return v is True or str(v) == 'True'


def block_CMP():
    for layout, names in CMP_SETS:
        for work in CMP_WORKS:
            log(f'CMP set {layout} {work}: strict points')
            pts = {n: strict('CMP', n, CMP_START[(n, work)], work=work) for n in names}
            log(f'CMP set {layout} {work}: maxes ' + ', '.join(
                f"{n} {float(p['max_mpps']):g}{' (generator-bound)' if is_true(p['generator_bound']) else ''}"
                for n, p in pts.items()))
            for rep in (1, 2):
                for f in CMP_FR:
                    for n in names:
                        m = float(pts[n]['max_mpps'])
                        rate = round(m * f, 2)
                        if f > 1 and is_true(pts[n]['generator_bound']):
                            continue  # the generator cannot overload this case
                        if rate > GEN_CAP:
                            if rep == 1:
                                log(f'CMP {n} {work} x{f:g}: {rate:g} Mpps is above the generator, skipped')
                            continue
                        fixed('CMP', n, rate, f'CMP_{n}_{label(work)}_x{f:g}_{rep}', work=work)
    # closing control: stride 2x2 at its 0 ns maximum (and K0's 73.5 this morning)
    p = strict('CMP', 'swsq2x2s', CMP_START[('swsq2x2s', 'fixed:0')], work='fixed:0')
    m = float(p['max_mpps'])
    for rep in (1, 2, 3):
        fixed('CMP', 'swsq2x2s', m, f'CMP_ctl_swsq2x2s_r{m:g}_{rep}')
    rows = [r for r in rows_of(os.path.join(ROOT, 'runs-CMP.csv')) if r['tag'].startswith('CMP_ctl_')]
    log(f"CMP control: {sum(r['pass'] == 'True' for r in rows)} of {len(rows)} runs pass at {m:g} Mpps "
        f"(CMP max {m:g}, K0 {state().get('k0')})")


BLOCKS = {'smoke': block_smoke, 'K0': block_K0, 'A1': block_A1, 'A1b': block_A1b, 'A2': block_A2, 'A3': block_A3,
          'B2': block_B2, 'B3': block_B3, 'C1': block_C1, 'D1': block_D1, 'C2': block_C2, 'D2': block_D2,
          'K1': block_K1, 'S': block_S, 'CMP': block_CMP}
PLAN = ['smoke', 'K0', 'A1', 'A1b', 'A2', 'A3', 'B2', 'B3', 'C1', 'D1', 'C2', 'D2', 'S', 'K1']


# ── checks, dry run ────────────────────────────────────────────────────────

def forms():
    """One command per case and work/knob form used, for the dry run."""
    out = []
    for name, c in CASES.items():
        work = 'header' if c['rtt'] else 'fixed:0'
        out.append((name, work, None))
    out += [('swsq2x2s', w, None) for w, _ in A3_WORKS + [('exp:150', 0), ('bimodal:0/2000/5', 0)]]
    out += [('swsq2x2s', 'fixed:0', k) for k in D2_KNOBS]
    out += [('rtt_swsq1x2s', 'header', {'tx_mode': 'accumulate'})]
    out += [(n, w, None) for _, names in CMP_SETS for n in names for w in CMP_WORKS]
    return out


def setup_problems():
    out = []
    if socket.gethostname().split('.')[0] != DUT:
        out.append(f'run this on {DUT}')
    who = busy_hosts()
    if who:
        out.append('another instance is running: ' + who)
    if not fw_healthy():
        out.append(f'the NIC firmware is in error (devlink health diagnose pci/{PCI} reporter fw)')
    for b in ('build-ppw1-o3', 'build-nodoca-ppw1-o3'):
        if 'no work to do' not in on(None, f'ninja -C {REPO}/{b} -n').stdout:
            out.append(f'{b} is stale: ninja -C {b}')
    for b in ('build-esphw', 'build-nodoca'):
        if 'no work to do' not in on(REQ, f'ninja -C {REPO}/{b} -n').stdout:
            out.append(f'{REQ}:{b} is stale: scripts/remote_build.sh {REQ} /opt/mellanox/dpdk dpdk/pmds-26.1')
    digest = f'cd {REPO} && cat src/* scripts/run.sh | md5sum'
    if on(None, digest).stdout != on(REQ, digest).stdout:
        out.append(f'{REQ} has other sources: scripts/remote_build.sh {REQ} /opt/mellanox/dpdk dpdk/pmds-26.1')
    lib = '/homes/ofekdg/dpdk-eval/prom-o3-ppw1/lib/x86_64-linux-gnu/dpdk/pmds-26.0/librte_net_mlx5.so.26.0'
    newer = on(None, f'find /homes/ofekdg/prom-dpdk/drivers/net/mlx5 -newer {lib} -name "*.[ch]"').stdout.split()
    if newer:
        out.append(f'mlx5 PMD sources newer than the installed library: {newer[:3]} (scripts/build_prom_o3.sh)')
    free = int(on(None, "df -B1M --output=avail / | tail -1").stdout.strip() or 0)
    if free < 3000:
        out.append(f'{DUT}: only {free} MB free on /')
    return out


def dry_run():
    bad = 0
    seen = set()
    for name, work, knob in forms():
        c = CASES[name]
        cmd = dut_cmd(c, os.devnull, work, knob)
        if cmd in seen:
            continue
        seen.add(cmd)
        r = on(None, f'cd {REPO} && {cmd} --dry-run')
        ok = r.returncode == 0
        bad += not ok
        print(f"{'ok ' if ok else 'BAD'} {DUT} {name}: {cmd}")
        if not ok:
            print('    ' + (r.stderr.strip() or r.stdout.strip())[-400:])
    reqs = {}
    for name, c in CASES.items():
        ips = (','.join(c['ips']) if c['traffic'] == 'hw2' else ','.join(FLOW_IPS) if c['G'] == 2 else
               FLOW_IPS[0] if c['G'] == 1 else '1.1.1.1,1.1.1.2,1.1.1.3,1.1.1.4')
        key = c['traffic'] + (f"-{len(c['ips'])}" if c['traffic'] == 'hw2' else '')
        per_src = tuple(16 / len(c['ips']) for _ in c['ips']) if c['traffic'] == 'hw2' and len(c['ips']) == 2 else None
        reqs[key] = req_cmd(c, 20, 128, ips, per_src, stream_tag='dry')
    reqs['hw-frame'] = req_cmd(CASES['swsq1x2s'], 20, 1518, '1.1.1.1')
    for t, cmd in reqs.items():
        r = on(REQ, cmd + ' --dry-run')
        ok = r.returncode == 0
        bad += not ok
        print(f"{'ok ' if ok else 'BAD'} {REQ} {t}: {cmd}")
        if not ok:
            print('    ' + (r.stderr.strip() or r.stdout.strip())[-400:])
    return bad


def preflight():
    problems = setup_problems()
    cpus = sorted({18, 31} | set(L16))
    host = host_problems(None, DUT, cpus, True) + host_problems(REQ, REQ, [0] + REQ_LCORES, False)
    for p in problems + host:
        log('problem: ' + p)
    return problems + host


def run_blocks(names):
    rc = 0
    for b in names:
        if DEADLINE[0] and b != 'K1' and time.time() > DEADLINE[0]:
            log(f'block {b}: skipped, deadline')
            continue
        if b == 'K1':
            DEADLINE[0] = None  # the drift control always runs, after the deadline too
        log(f'block {b}: start')
        t = time.time()
        try:
            BLOCKS[b]()
            log(f'block {b}: done in {(time.time() - t) / 60:.1f} min')
        except Deadline as e:
            log(f'block {b}: stopped, {e}')
        except BlockStop as e:
            log(f'block {b}: STOPPED: {e}')
            rc = 1
        except Fatal as e:
            log(f'block {b}: FATAL: {e}')
            return 2
    return rc


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', choices=['dry-run', 'smoke', 'block', 'plan'])
    ap.add_argument('blocks', nargs='?', default='', help='block(s), comma separated, for mode block')
    ap.add_argument('--hours', type=float, default=12.0)
    ap.add_argument('--fw-reset', action='store_true')
    ap.add_argument('--skip-host-check', action='store_true')
    a = ap.parse_args()
    sqn['reset'] = a.fw_reset
    os.makedirs(RAW, exist_ok=True)
    if a.mode == 'dry-run':
        for p in preflight():
            print('problem: ' + p)
        return 1 if dry_run() else 0
    problems = preflight()
    if problems and not a.skip_host_check:
        return 1
    init_sqns()
    log(f"start {a.mode} {a.blocks}: highest SQN since boot/reset {sqn['max'] and hex(sqn['max'])}, firmware reset "
        f"{'allowed (gated)' if sqn['reset'] else 'off'}")
    if a.mode == 'smoke':
        return run_blocks(['smoke'])
    if a.mode == 'block':
        return run_blocks(a.blocks.split(','))
    DEADLINE[0] = time.time() + 3600 * a.hours - 600  # keep 10 min for K1
    log(f"plan: {PLAN}, deadline {time.strftime('%F %T', time.localtime(DEADLINE[0]))} (K1 after it)")
    rc = run_blocks(PLAN)
    log(f'plan finished, rc {rc}')
    return rc


if __name__ == '__main__':
    sys.exit(main())
