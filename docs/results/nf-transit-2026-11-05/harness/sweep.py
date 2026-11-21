#!/usr/bin/env python3
"""Real network functions against mu_sq, the software-shared SQ, RSS and the software distributor
at 128 B: the highest offered rate forwarded with nothing lost, per NF (finding 34).

Traffic ("transit NF on the outer header"): the requester's NIC encrypts ESP for 2 SAs, one per
mu_sq group (FLOW_IPS), each SA fed by 4 requester lcores with the NIC numbering its packets in
wire order. Every packet's outer destination is drawn from a population of POP addresses with
Zipf popularity (s = ZIPF), so the NFs see many flows while each SA keeps one SN stream; the
NIC's group hash takes the outer source only (--group-hash src), so an SA stays in its group.

NFs (--nf, src/nf.cpp): none (the baseline), nat (static 1:1 destination NAT, rte_hash), lb
(Maglev), l3fwd (rte_fib DIR24_8, ~540 K routes), stats (per-flow counters, rte_hash of 2 M
flows), billing (per-subscriber accounting, rte_fib of 1 M subscriber prefixes).

Cases, counted in worker cores (the distributor's master excluded, CLAUDE.md):
  musq2x2, musq2x4      2 mu_sq groups x 2 / 4 lanes (4 / 8 cores)
  swsq2x2s, swsq2x4s    the PMD's software-shared SQ, stride placement, same layouts
  rss4, rss8            plain RSS on the IPv4 pair over 4 / 8 cores: an SA spreads over all
                        queues, so its order is NOT kept; reorders are reported, not a failure
  rss2o                 2 cores, RSS on the source only (--rss-hash src): one SA per core, order
                        kept, the order-keeping RSS reference
  dist4, dist8          the best distributor (one master with --dist-self, finding 20) and 4 / 8
                        workers; one RX queue, so the order is kept

Pass: nothing refused and nothing lost at RX over the whole run (start of traffic included),
offered >= 98 % of the target, and where the case keeps order, no response out of order.
Aborts (a configuration error, not a capacity limit): an "NF check: ... FAIL" line, a missing
"group hash: outer IPv4 src only" line in a DOCA case, flows not in different groups, foreign
SPIs at the requester, or for rss2o a core without its share.

Search per NF point: start below a rate predicted from the case's none point and the NF's
calibrated cost, step 4 resolution steps, bisect, confirm 3 runs (as ../../musq2x2-work-2026-11-02).

  sweep.py --case musq2x2 --dry-run       # checks and commands, no traffic
  sweep.py --case musq2x2                 # every NF point not yet done
  sweep.py --case musq2x2 --nf none,nat   # some points only
  sweep.py --ab                           # --nf none against the binaries before the NF code
  sweep.py --gen                          # can the requester offer 80-100 Mpps with Zipf?
  sweep.py --smoke                        # every case x NF once at 5 Mpps, with all the checks
  sweep.py --calib                        # NF cost per packet on rss2o, for the start rates
  sweep.py --report                       # workbook and PNGs
"""
import argparse
import csv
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
RAW = os.path.join(ROOT, 'raw')
DUT = 'danger51'
REQ = 'danger50'
IFACE = 'enp23s0f1np1'
PCI = '0000:17:00.1'
FRAME = 128
COUNTERS = ('rx_packets_phy', 'tx_packets_phy', 'rx_discards_phy', 'rx_prio0_buf_discard', 'rx_out_of_buffer')
NFS = ['none', 'nat', 'lb', 'l3fwd', 'stats', 'billing']
POP, SEED, ZIPF = 1048576, 1, 0.99
REQ_MAC = 'f4:20:4d:24:4d:27'  # danger50's port; checked at start
FLOW_IPS = ('1.1.1.1', '1.1.1.2')  # one SA per group; checked to hash to different groups and RSS queues
DST_IP = '2.2.2.2'  # only the template's; every packet gets a population address
REQ_LCORES = [2, 4, 6, 8, 10, 12, 14, 16]
APP = 'MUSQ_BUILD=o3 scripts/run.sh --stats-interval 1 --stats-csv {csv} --main-lcore {main} '
REQ_BASE = (f"cd {REPO} && scripts/run.sh --role requester --lcores {','.join(map(str, REQ_LCORES))} --doca-mode none "
            f"--musq-group 0 --rxd 8192 --rx-burst 512 --tx-burst 512 --frame-size {{frame}} --warmup 1 --duration 7 "
            f"--traffic esp --esp-encap hw --src-ips {','.join(FLOW_IPS)} --dst-ip {DST_IP} ")
REQ_APP = REQ_BASE + f'--dst-pop {POP} --dst-seed {SEED} --dst-zipf {ZIPF} --rps {{rps}}'
RSS2O_OK = True  # rss2o steers each SA to its own core with --steer-src (rte_flow on the source)
L8 = [14, 16, 20, 22, 24, 26, 28, 30]
L4 = [20, 22, 24, 26]


def nf_args(nf):
    pop = f'--dst-pop {POP} --dst-seed {SEED}'
    if nf == 'none':
        return pop
    if nf == 'l3fwd':
        return f'--nf l3fwd --swap l3 --nf-nh-mac {REQ_MAC} {pop}'
    return f'--nf {nf} {pop}'


def doca_case(kind, lanes, lcores, txd):
    sw = kind == 'swsq'
    name = f"{'SWSQ' if sw else 'MUSQ'}2x{lanes}{'S' if sw else ''}"
    extra = f'--sw-sq {lanes} --sw-sq-stride ' if sw else '--db-wqes 128 '
    return dict(
        label=f"{name}: {'2 software-shared SQs (stride)' if sw else '2 mu_sq groups'} x {lanes} lanes, "
              f'{2 * lanes} cores, --txd {txd}, 1 packet per WQE',
        short=f'{name} ({2 * lanes} cores)', lcores=lcores, ready=len(lcores), workers=len(lcores), main=18,
        order='enforce', doca=True, build='build-ppw1-o3', start0=74.0, cost0_ns=42.0, rss_src=False,
        dut=APP + f"--lcores {','.join(map(str, lcores))} --doca-mode esp_rr --musq-groups 2 --group-hash src {extra}"
                  f'--pkts-per-wqe 1 --rxd 1024 --txd {txd} --devargs mu_sq_comp_n=128 '
                  f'--hash-probe {FLOW_IPS[0]}+{len(FLOW_IPS)}:{DST_IP} ' + '{nf_args}')


def rss_case(lcores, src_only):
    n = len(lcores)
    return dict(
        label=f"RSS{n}{'o' if src_only else ''}: {n} cores, one RX queue and one SQ each, "
              f"{'each SA steered to its own core (--steer-src), order kept' if src_only else 'RSS on the IPv4 pair (an SA spreads, order not kept)'}"
              ', --txd 8192, 1 packet per WQE',
        short=f"RSS{n} ({n} cores, one per flow)" if src_only else f'RSS{n} spread ({n} cores, order not kept)',
        lcores=lcores,
        ready=n, workers=n, main=18, order='enforce' if src_only else 'report', doca=False,
        build='build-nodoca-ppw1-o3', start0=40.0 if src_only else 74.0, cost0_ns=33.0, rss_src=src_only,
        dut=APP + f"--lcores {','.join(map(str, lcores))} --doca-mode none --musq-group 0 --pkts-per-wqe 1 --rxd 1024 "
                  f"--txd 8192 --rx-burst 64 --tx-burst 64 {'--steer-src ' + ','.join(FLOW_IPS) + ' ' if src_only else ''}"
                  + '{nf_args}')


def dist_case(master, workers):
    n = len(workers)
    return dict(
        label=f'DIST{n}: the best distributor, 1 master (lcore {master}, --dist-self 32) + {n} workers, one RX queue',
        short=f'DIST{n} (1 master + {n} workers)', lcores=workers, ready=n + 1, workers=n, main=18, order='enforce',
        doca=False, build='build-nodoca-o3', start0=34.0, cost0_ns=35.0, rss_src=False, wall=34.5,
        dut=APP + f"--masters {master} --lcores {','.join(map(str, workers))} --doca-mode none --musq-group 0 "
                  '--txd 1024 --rxd 1024 --rx-burst 64 --tx-burst 64 --dist-chunk 32 --dist-self 32 {nf_args}')


CASES = {
    'musq2x2': doca_case('musq', 2, L4, 8192),
    'musq2x4': doca_case('musq', 4, L8, 16384),
    'swsq2x2s': doca_case('swsq', 2, L4, 8192),
    'swsq2x4s': doca_case('swsq', 4, L8, 16384),
    'rss4': rss_case(L4, False),
    'rss8': rss_case(L8, False),
    'rss2o': rss_case([20, 22], True),
    'dist4': dist_case(16, L4),
    'dist8': dist_case(12, L8),
}
# Per-flow parallelism (the user, 2026-11-05): RSS gives a flow one core, so the RSS baseline is
# rss2o, 2 cores for the 2 flows, in both groups; rss4/rss8 (each SA spread over all cores, order
# lost) are kept as an aside only.
CASE_ORDER = ['musq2x2', 'swsq2x2s', 'dist4', 'musq2x4', 'swsq2x4s', 'dist8', 'rss2o', 'rss4', 'rss8']
CORE_GROUPS = [('4 worker cores (RSS: 2, one per flow)', ['musq2x2', 'swsq2x2s', 'dist4', 'rss2o']),
               ('8 worker cores (RSS: 2, one per flow)', ['musq2x4', 'swsq2x4s', 'dist8', 'rss2o'])]
COLS = ['time', 'case', 'nf', 'target_mpps', 'phase', 'tag', 'pass', 'limit', 'offered_mpps', 'delivered_mpps',
        'forwarded_mpps', 'tx_phy_mpps', 'tx_refused_pct', 'rx_lost_pct', 'nic_discard_mpps', 'rx_missed_mpps', 'cpu_avg',
        'cpu_max', 'cyc_per_pkt', 'nf_ns_per_pkt', 'nf_miss', 'avg_rx_burst', 'windows', 'refused_whole_run',
        'rx_lost_whole_run', 'cpu_per_core', 'rx_per_core_mpps', 'tx_per_core_mpps', 'refused_per_core', 'rx_share_max',
        'sn_reorders', 'sn_reorder_pct', 'sn_max_back', 'sn_gap_pkts', 'spi_foreign', 'req_rx_missed', 'd50_tx_total',
        'd51_rx_total', 'd51_tx_total', 'd50_rx_total', 'link_loss_to_dut', 'link_loss_to_req', 'steady_d51_tx_mpps',
        'steady_d50_rx_mpps', 'steady_d51_discard_mpps', 'binary']
POINT_COLS = ['case', 'nf', 'max_mpps', 'forwarded_mpps', 'forwarded_min', 'forwarded_max', 'offered_mpps', 'cpu_avg',
              'cpu_max', 'cpu_per_core', 'cyc_per_pkt', 'nf_ns_per_pkt', 'core_ns_per_pkt', 'rx_share_max',
              'sn_reorder_pct', 'refused_whole_run', 'first_fail_mpps', 'first_fail_limit', 'first_fail_refused_pct',
              'first_fail_lost_pct', 'first_fail_forwarded_mpps', 'first_fail_cpu_avg', 'resolution', 'start_mpps',
              'runs', 'passing_runs_at_max']
REQ_ROWS = {'ESP SN reorders': 'sn_reorders', 'ESP SN max back': 'sn_max_back', 'ESP SN gap pkts': 'sn_gap_pkts',
            'ESP foreign SPI': 'spi_foreign', 'RX missed': 'req_rx_missed', 'Req lost': 'req_lost'}
SQN_LIMIT, SQN_STEP = 0x8000, 0x80
RESETS = os.path.join(ROOT, 'fw-resets.log')
sqn = {'max': None, 'last': None, 'step': SQN_STEP, 'reset': False}
MUSQ_BIN = {}  # --ab: binary overrides by build directory
# --order-report: order measured but not a pass criterion in any case; runs and points go to
# runs-<case>-noorder.csv / points-<case>-noorder.csv, apart from the order-enforced ones.
SFX = ''


def sh(cmd, **kw):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True, **kw)


def on(host, cmd):
    argv = ['sh', '-c', cmd] if host is None else ['ssh', '-o', 'BatchMode=yes', host, cmd]
    return subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL)


def log(msg):
    line = time.strftime('%H:%M:%S ') + msg
    print(line, flush=True)
    with open(os.path.join(ROOT, 'sweep.log'), 'a') as f:
        f.write(line + '\n')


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
    # musq-testapp.* also matches a saved old binary (the name is cut to 15 characters).
    pat = 'pgrep -a -x "musq-testapp.*|dpdk-testpmd"'
    return (on(None, pat).stdout + on(REQ, pat).stdout).strip()


def fw_healthy():
    r = on(None, f'sudo -n devlink health diagnose pci/{PCI} reporter fw')
    return re.search(r'Syndrome:\s*0\b', r.stdout) is not None


def start_sqns(log_path):
    text = open(log_path, errors='replace').read()
    nums = [int(x, 16) for r in re.findall(r'MUSQ: mu_sq group \d+: .*SQN (0x[0-9a-f]+)\.\.(0x[0-9a-f]+)', text) for x in r]
    nums += [int(x, 16) for x in re.findall(r'MUSQ: software-shared SQ group \d+: .*on SQN (0x[0-9a-f]+)', text)]
    return nums


def note_sqns(log_path):
    """The SQ numbers of a start. Starts that log none (RSS, distributor) also take SQ numbers:
    count them conservatively as one more step."""
    nums = start_sqns(log_path)
    if not nums:
        if sqn['max'] is not None:
            sqn['max'] += sqn['step']
            sqn['last'] = sqn['max']
        return
    top = max(nums)
    if sqn['last'] is not None and 0 < top - sqn['last'] <= 0x400:
        sqn['step'] = max(sqn['step'], top - sqn['last'])
    sqn['last'] = top
    sqn['max'] = max(top, sqn['max'] or 0)


def init_sqns():
    since = float(re.search(r'^btime (\d+)', open('/proc/stat').read(), re.M)[1])
    if os.path.exists(RESETS):
        since = max([since] + [float(ln.split()[0]) for ln in open(RESETS) if ln.strip()])
    dirs = [RAW, os.path.join(os.path.dirname(ROOT), 'musq2x2-work-2026-11-02', 'raw')]
    logs = sorted((os.path.getmtime(f), f) for d in dirs if os.path.isdir(d) for f in (os.path.join(d, n) for n in os.listdir(d))
                  if f.endswith('.log') and os.path.basename(f).startswith('dut_') and os.path.getmtime(f) > since)
    for _, f in logs:
        note_sqns(f)


def fw_reset():
    log(f"NIC firmware reset: highest mu_sq SQ number {sqn['max']:#x}, {sqn['step']:#x} per start")
    r = on(None, f'sudo -n devlink dev reload pci/{PCI} action fw_activate')
    if r.returncode:
        raise RuntimeError(f'devlink reload failed: {r.stderr.strip() or r.stdout.strip()}')
    with open(RESETS, 'a') as f:
        f.write(f"{time.time():.0f} {time.strftime('%F %T')} highest SQN {sqn['max']:#x}\n")
    t = time.time()
    while on(None, f'ip link show {IFACE}').returncode:
        if time.time() - t > 180:
            raise RuntimeError(f'{IFACE} did not come back after the firmware reset')
        time.sleep(1)
    time.sleep(5)
    odd = ','.join(map(str, range(1, 32, 2)))
    on(None, f'sudo -n ip link set {IFACE} up; sudo -n ethtool -A {IFACE} rx off tx off; '
             f'for f in /proc/irq/*/smp_affinity_list; do echo {odd} | sudo -n tee $f >/dev/null 2>&1; done')
    t = time.time()
    while 'LOWER_UP' not in on(None, f'ip link show {IFACE}').stdout:
        if time.time() - t > 120:
            raise RuntimeError(f'{IFACE} has no link after the firmware reset')
        time.sleep(1)
    time.sleep(5)
    pause = re.findall(r'^(?:RX|TX):\s+(\w+)', on(None, f'sudo -n ethtool -a {IFACE}').stdout, re.M)
    if not fw_healthy() or pause != ['off', 'off']:
        raise RuntimeError(f"after the firmware reset: firmware healthy {fw_healthy()}, pause rx/tx {'/'.join(pause)}")
    sqn.update(max=None, last=None, step=SQN_STEP)
    log('NIC firmware reset done: firmware healthy, link up, pause off, IRQs on the odd CPUs')


def sqn_guard():
    if sqn['max'] is None or sqn['max'] + 3 * sqn['step'] < SQN_LIMIT:
        return
    if not sqn['reset']:
        raise RuntimeError(f"the DUT starts since the last reset used mu_sq SQ numbers up to {sqn['max']:#x}; the next "
                           f'could reach {SQN_LIMIT:#x} (finding 27). Reset it (--fw-reset does) and run again')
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


def host_problems(host, name, cpus, numa):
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
    if numa and on(host, 'cat /proc/sys/kernel/numa_balancing').stdout.strip() != '0':
        out.append(f'{name}: kernel.numa_balancing is on')
    if numa:
        vfs = on(host, f'cat /sys/bus/pci/devices/{PCI}/sriov_numvfs').stdout.strip()
        if vfs not in ('', '0'):
            out.append(f'{name}: {PCI} has {vfs} VF(s), set up by another test')
    return out


def all_cpus(case):
    c = CASES[case]
    extra = [int(m) for m in re.findall(r'--masters (\d+)', c['dut'])]
    return [c['main']] + extra + c['lcores']


def dut_cmd(case, nf, csv_path):
    c = CASES[case]
    cmd = c['dut'].format(csv=csv_path, main=c['main'], nf_args=nf_args(nf))
    b = MUSQ_BIN.get(c['build'])
    return f'MUSQ_BIN={b} ' + cmd if b else cmd


def req_cmd(case, target, req=None):
    return (req or REQ_APP).format(rps=round(target * 1e6 / len(REQ_LCORES)), frame=FRAME)


def setup_problems(cases):
    out = []
    if socket.gethostname().split('.')[0] != DUT:
        out.append(f'run this on {DUT}')
    who = busy_hosts()
    if who:
        out.append('another instance is running: ' + who)
    if not fw_healthy():
        out.append(f'the NIC firmware is in error (devlink health diagnose pci/{PCI} reporter fw)')
    for b in sorted({CASES[c]['build'] for c in cases}):
        if 'no work to do' not in on(None, f'ninja -C {REPO}/{b} -n').stdout:
            out.append(f'{b} is stale: ninja -C {b}')
    if any(CASES[c]['doca'] for c in cases) and 'DOCA_PIPELINES_GROUP_HASH' not in on(
            None, f'strings {REPO}/build-ppw1-o3/musq-testapp').stdout:
        out.append('build-ppw1-o3 lacks the source-only group hash (relink after the prom-dpdk SDK rebuild)')
    digest = f'cd {REPO} && cat src/* scripts/run.sh | md5sum'
    if on(None, digest).stdout != on(REQ, digest).stdout:
        out.append(f'{REQ} has other sources: scripts/remote_build.sh {REQ} /opt/mellanox/dpdk dpdk/pmds-26.1')
    if 'no work to do' not in on(REQ, f'ninja -C {REPO}/build-esphw -n').stdout:
        out.append(f'{REQ}:build-esphw is stale: scripts/remote_build.sh {REQ} /opt/mellanox/dpdk dpdk/pmds-26.1')
    mac = on(REQ, f'cat /sys/class/net/{IFACE}/address').stdout.strip()
    if mac != REQ_MAC:
        out.append(f"{REQ}'s port MAC is {mac}, not {REQ_MAC} (l3fwd's next hop)")
    for case in cases:
        for nf in NFS:
            r = on(None, f'cd {REPO} && {dut_cmd(case, nf, os.devnull)} --dry-run')
            if r.returncode:
                out.append(f"{DUT} refuses {case}/{nf}: {r.stderr.strip() or r.stdout.strip()}")
    r = on(REQ, req_cmd(cases[0], 20) + ' --dry-run')
    if r.returncode:
        out.append(f'{REQ} refuses the command: {r.stderr.strip() or r.stdout.strip()}')
    return out


def refused_whole_run(csv_path):
    total = defaultdict(int)
    with open(csv_path) as f:
        for x in csv.reader(f):
            if len(x) == 11 and x[4] == '1' and x[5] == 'core' and x[7] == 'tx_drops':
                total[x[6]] = int(x[8])
    return sum(total.values())


def rx_lost_whole_run(csv_path):
    tot = {}
    with open(csv_path) as f:
        for x in csv.reader(f):
            if len(x) == 11 and x[4] == '1' and x[5] == 'summary' and x[7] in ('offered_pps', 'rx_pps'):
                tot[x[7]] = int(x[8])
    return tot['offered_pps'] - tot['rx_pps']


def parse_app(csv_path, workers):
    """The DUT's 1 s windows at full rate, the first and last dropped. The per-core rows cover
    every loop (masters included); the CPU figures are the busiest `workers`... no: all cores."""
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
    top = max(off.values())
    plat = [w for w in sorted(win) if off[w] >= 0.98 * top]
    plat = plat[1:-1] if len(plat) >= 4 else plat
    T = sum(secs[w] for w in plat)
    get = lambda s, i, m: sum(win[w][(s, i)].get(m, 0) for w in plat)  # noqa: E731
    lcores = sorted({i for w in win for s, i in win[w] if s == 'core'}, key=lambda i: int(re.sub(r'\D', '', i) or 0))
    offered, rx, tx = (get('summary', 'port0', k) for k in ('offered_pps', 'rx_pps', 'tx_pps'))
    refused = sum(get('core', c, 'tx_drops') for c in lcores)
    busy, cyc = [], []
    pkts = bursts = nf_cyc = nf_pkts = nf_miss = 0
    hz = []
    for c in lcores:
        u, a, n = get('core', c, 'cycles_used'), get('core', c, 'cycles_wasted'), get('core', c, 'rx_packets')
        busy.append(100 * u / (u + a) if u + a else 0)
        cyc.append(u / n if n else 0)
        if u + a:
            hz.append((u + a) / T)
        pkts += n
        bursts += get('core', c, 'rx_bursts')
        nf_cyc += get('core', c, 'nf_cycles')
        nf_pkts += get('core', c, 'nf_pkts')
        nf_miss += get('core', c, 'nf_miss')
    rxc = [get('core', c, 'rx_packets') for c in lcores]
    hz_avg = sum(hz) / len(hz) if hz else 0
    return dict(offered_mpps=offered / T / 1e6, delivered_mpps=rx / T / 1e6, forwarded_mpps=tx / T / 1e6,
                tx_phy_mpps=get('xstat', 'port0', 'tx_phy_packets') / T / 1e6, refused=refused / rx if rx else 1,
                lost=max(0, offered - rx) / offered if offered else 1,
                nic_discard_mpps=get('summary', 'port0', 'nic_discards') / T / 1e6,
                rx_missed_mpps=get('port', 'port0', 'rx_missed') / T / 1e6, cpu_avg=sum(busy) / len(busy),
                cpu_max=max(busy), cyc_per_pkt=sum(cyc) / len(cyc),
                nf_ns_per_pkt=1e9 * nf_cyc / nf_pkts / hz_avg if nf_pkts and hz_avg else 0, nf_miss=nf_miss,
                avg_rx_burst=pkts / bursts if bursts else 0, windows=len(plat),
                refused_whole_run=refused_whole_run(csv_path), rx_lost_whole_run=rx_lost_whole_run(csv_path),
                cpu_per_core='/'.join(f'{b:.1f}' for b in busy),
                rx_per_core_mpps='/'.join(f'{n / T / 1e6:.2f}' for n in rxc),
                tx_per_core_mpps='/'.join(f"{get('core', c, 'tx_packets') / T / 1e6:.2f}" for c in lcores),
                refused_per_core='/'.join(str(get('core', c, 'tx_drops')) for c in lcores),
                rx_share_max=max(rxc) / sum(rxc) if sum(rxc) else 0)


def parse_requester(log_path):
    last = {}
    with open(log_path, errors='replace') as f:
        for ln in f:
            head, _, rest = ln.partition('|')
            key = REQ_ROWS.get(head.strip())
            if key:
                last[key] = [int(re.match(r'\s*([\d,]*)', c)[1].replace(',', '') or 0) for c in rest.split('|')]
    out = {k: sum(v) for k, v in last.items()}
    if 'sn_max_back' in last:
        out['sn_max_back'] = max(last['sn_max_back'])
    return out


def dut_checks(case, dlog, at_start):
    """Configuration errors in the DUT log (RuntimeError)."""
    c = CASES[case]
    text = open(dlog, errors='replace').read()
    if at_start:
        if c['doca']:
            if 'group hash: outer IPv4 src only' not in text:
                raise RuntimeError(f'{dlog}: the DOCA group hash is not on the source only')
            group = dict(re.findall(r'hash probe: (\S+) -> \S+ lands in group (\d+)', text))
            found = [group.get(ip) for ip in FLOW_IPS]
            if None in found or len(set(found)) != len(found):
                raise RuntimeError(f'the flows {FLOW_IPS} do not land in different groups ({found}), see {dlog}')
        return
    bad = re.findall(r'^NF check: .*FAIL$', text, re.M)
    if bad:
        raise RuntimeError(f'{dlog}: ' + '; '.join(bad))


def run_one(case, nf, target, phase, tag, req=None):
    c = CASES[case]
    dlog, qlog, ccsv = (os.path.join(RAW, f'{p}_{tag}.{e}') for p, e in (('dut', 'log'), ('req', 'log'), ('dut', 'csv')))
    sh(f'sudo -n rm -f {ccsv}')
    who = busy_hosts()
    if who:
        raise RuntimeError('another instance is running, not starting: ' + who)
    sqn_guard()
    if not fw_healthy():
        raise FwError(f'the NIC firmware is in error before {tag} (finding 27)')
    with open(dlog, 'w') as f:
        dut = subprocess.Popen(dut_cmd(case, nf, ccsv), shell=True, cwd=REPO, stdin=subprocess.DEVNULL, stdout=f,
                               stderr=subprocess.STDOUT)
    try:
        t = time.time()
        while open(dlog, errors='replace').read().count('entering main loop') < c['ready']:
            if dut.poll() is not None or time.time() - t > 90:
                if dut.poll() is not None and 'DOCA pipeline init failed' in open(dlog, errors='replace').read():
                    keep = dlog[:-4] + f'.fail{time.strftime("%H%M%S")}.log'
                    os.replace(dlog, keep)
                    raise StartFailed(f'{tag}: DOCA pipeline init failed, see {keep}')
                if not fw_healthy():
                    raise FwError(f'{tag}: DUT not ready and the NIC firmware in error, see {dlog}')
                raise RuntimeError(f'{tag}: DUT not ready, see {dlog}')
            time.sleep(0.1)
        note_sqns(dlog)
        dut_checks(case, dlog, True)
        time.sleep(1)
        s0_dut, s0_req = eth_both()
        with open(qlog, 'w') as f:
            reqp = subprocess.Popen(['ssh', '-o', 'BatchMode=yes', REQ, req_cmd(case, target, req)],
                                    stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
        t = time.time()
        while eth()['rx_packets_phy'] - s0_dut['rx_packets_phy'] < 1000000:
            if reqp.poll() is not None or time.time() - t > 60:
                raise RuntimeError(f'{tag}: no traffic, see {qlog}')
            time.sleep(0.5)
        time.sleep(2)
        a_dut, a_req = eth_both()
        time.sleep(3)
        b_dut, b_req = eth_both()
        req_rc = reqp.wait()
        time.sleep(1.5)
        s1_dut, s1_req = eth_both()
    finally:
        stop(dut)
    if not fw_healthy():
        raise FwError(f'the NIC firmware went into error during {tag}; the run is not recorded (finding 27)')
    if req_rc:
        raise RuntimeError(f'{tag}: requester exited {req_rc}, see {qlog}')
    dut_checks(case, dlog, False)
    r = parse_app(ccsv, c['workers'])
    q = parse_requester(qlog)
    if 'sn_reorders' not in q:
        raise RuntimeError(f'{tag}: the requester reported no ESP SN check, see {qlog}')
    if q.get('spi_foreign'):
        raise RuntimeError(f"{tag}: {q['spi_foreign']} responses with a foreign SPI at the requester (RX pinning?), see {qlog}")
    if r['nf_miss']:
        raise RuntimeError(f"{tag}: {r['nf_miss']} NF misses (traffic outside the NF's population?), see {dlog}")
    fails = []
    if r['refused'] > 1e-4:
        fails.append('TX')
    if r['lost'] > 1e-4:
        fails.append('RX')
    if (r['refused_whole_run'] or r['rx_lost_whole_run']) and not fails:
        fails.append('DROP')
    if r['offered_mpps'] < 0.98 * target:
        fails.append('GEN')
    if c['order'] == 'enforce' and q['sn_reorders']:
        fails.append('ORDER')
    d = lambda s0, s1, k: s1[k] - s0[k]  # noqa: E731
    dt_d, dt_q = b_dut['t'] - a_dut['t'], b_req['t'] - a_req['t']
    row = dict(time=time.strftime('%F %T'), case=case, nf=nf, target_mpps=target, phase=phase, tag=tag,
               windows=r['windows'], limit='+'.join(fails), tx_refused_pct=100 * r['refused'], rx_lost_pct=100 * r['lost'],
               d50_tx_total=d(s0_req, s1_req, 'tx_packets_phy'), d51_rx_total=d(s0_dut, s1_dut, 'rx_packets_phy'),
               d51_tx_total=d(s0_dut, s1_dut, 'tx_packets_phy'), d50_rx_total=d(s0_req, s1_req, 'rx_packets_phy'),
               steady_d51_tx_mpps=d(a_dut, b_dut, 'tx_packets_phy') / dt_d / 1e6,
               steady_d50_rx_mpps=d(a_req, b_req, 'rx_packets_phy') / dt_q / 1e6,
               steady_d51_discard_mpps=(d(a_dut, b_dut, 'rx_prio0_buf_discard') + d(a_dut, b_dut, 'rx_discards_phy')) / dt_d / 1e6,
               binary=MUSQ_BIN.get(c['build'], c['build']),
               **{k: r[k] for k in ('offered_mpps', 'delivered_mpps', 'forwarded_mpps', 'tx_phy_mpps', 'nic_discard_mpps',
                                    'rx_missed_mpps', 'cpu_avg', 'cpu_max', 'cyc_per_pkt', 'nf_ns_per_pkt', 'nf_miss',
                                    'avg_rx_burst', 'refused_whole_run', 'rx_lost_whole_run', 'cpu_per_core',
                                    'rx_per_core_mpps', 'tx_per_core_mpps', 'refused_per_core', 'rx_share_max')},
               **{k: q.get(k, 0) for k in ('sn_reorders', 'sn_max_back', 'sn_gap_pkts', 'spi_foreign', 'req_rx_missed')})
    row['pass'] = not fails
    row['sn_reorder_pct'] = 100 * q['sn_reorders'] / row['d50_rx_total'] if row['d50_rx_total'] else 0
    row['link_loss_to_dut'] = row['d50_tx_total'] - row['d51_rx_total']
    row['link_loss_to_req'] = row['d51_tx_total'] - row['d50_rx_total']
    log(f"{case:8s} {nf:7s} {target:6.2f} {phase:7s} -> {'PASS' if not fails else 'FAIL ' + row['limit']:12s} "
        f"off {r['offered_mpps']:6.2f} fwd {r['forwarded_mpps']:6.2f} refused {100 * r['refused']:6.3f}% "
        f"rxlost {100 * r['lost']:6.3f}% cpu {r['cpu_avg']:5.1f} cyc {r['cyc_per_pkt']:5.0f} nf {r['nf_ns_per_pkt']:5.1f}ns "
        f"cpu/core {r['cpu_per_core']} run: refused {r['refused_whole_run']} rxlost {r['rx_lost_whole_run']} "
        f"reorders {q['sn_reorders']} ({row['sn_reorder_pct']:.3f}%) gaps {q.get('sn_gap_pkts', 0)}")
    return row


def append(path, cols, row):
    new = not os.path.exists(path)
    with open(path, 'a', newline='') as f:
        w = csv.DictWriter(f, cols, extrasaction='ignore')
        if new:
            w.writeheader()
        w.writerow({k: round(v, 4) if isinstance(v, float) else v for k, v in row.items()})


class StartFailed(RuntimeError):
    pass


class FwError(RuntimeError):
    pass


def attempt(fn):
    for k in range(3):
        try:
            return fn()
        except (StartFailed, FwError) as e:
            if k == 2 or (isinstance(e, FwError) and not sqn['reset']):
                raise
            log(f'retry: {e}')
            time.sleep(5)
            if sqn['reset'] and not fw_healthy():
                fw_reset()


def resolution(rate):
    return 0.5 if rate >= 40 else 0.25 if rate >= 20 else 0.1


def snap(rate, res):
    return round(math.floor(rate / res + 1e-9) * res, 2)


def load_calib():
    path = os.path.join(ROOT, 'calib.csv')
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return {r['nf']: float(r['nf_ns_per_pkt']) for r in csv.DictReader(f)}


def predict(case, nf, done):
    """Below what the cores should carry with this NF: per-core ns per packet at the case's none
    point (if its cores were the limit, else cost0_ns), plus the NF's calibrated ns, scaled by
    the busiest core's share of the packets; never above the none point (the NIC's or the
    master's wall)."""
    c = CASES[case]
    if nf == 'none' or 'none' not in done:
        return c['start0']
    p = done['none']
    w = c['workers']
    base = c['cost0_ns']
    if float(p['cpu_avg']) >= 90:
        base = 1000 * w / float(p['forwarded_mpps'])
    share = max(float(p['rx_share_max'] or 0), 1 / w) if not case.startswith('dist') else 1 / w
    nf_ns = load_calib().get(nf, 30.0)
    return min(float(p['max_mpps']), 0.98 * 1000 / ((base + nf_ns) * share))


seq = defaultdict(int)


def search(case, nf, done):
    start = predict(case, nf, done)
    res = resolution(start)
    start = snap(start, res)
    step = 4 * res
    results = defaultdict(list)

    def at(rate, phase):
        rate = round(rate, 2)
        seq[(case, nf, rate)] += 1
        tag = f"{case}_{nf}_r{rate:g}_{seq[(case, nf, rate)]}"
        row = attempt(lambda: run_one(case, nf, rate, phase, tag))
        append(os.path.join(ROOT, f'runs-{case}{SFX}.csv'), COLS, row)
        time.sleep(2)
        results[rate].append(row)
        return row['pass']

    lo = hi = None
    rate = start
    if at(rate, 'ladder'):
        lo = rate
        while hi is None:
            rate = round(rate + step, 2)
            if rate > 100:
                raise RuntimeError('nothing fails below 100 Mpps')
            if at(rate, 'ladder'):
                lo = rate
            else:
                hi = rate
    else:
        hi = rate
        while lo is None:
            rate = round(rate - step, 2)
            if rate <= 0:
                raise RuntimeError('fails at every rate')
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
            raise RuntimeError('confirm stepped down to 0')
    ok = results[lo]
    fail = next((r for r in results[hi] if not r['pass']), None)
    mean = lambda k: sum(float(r[k]) for r in ok) / len(ok)  # noqa: E731
    fwd = mean('forwarded_mpps')
    cpu_cores = [sum(x) / len(x) for x in zip(*([float(v) for v in r['cpu_per_core'].split('/')] for r in ok))]
    return dict(case=case, nf=nf, max_mpps=lo, forwarded_mpps=fwd, forwarded_min=min(r['forwarded_mpps'] for r in ok),
                forwarded_max=max(r['forwarded_mpps'] for r in ok), offered_mpps=mean('offered_mpps'),
                cpu_avg=mean('cpu_avg'), cpu_max=max(r['cpu_max'] for r in ok),
                cpu_per_core='/'.join(f'{x:.1f}' for x in cpu_cores), cyc_per_pkt=mean('cyc_per_pkt'),
                nf_ns_per_pkt=mean('nf_ns_per_pkt'), core_ns_per_pkt=1000 * CASES[case]['workers'] / fwd,
                rx_share_max=mean('rx_share_max'), sn_reorder_pct=mean('sn_reorder_pct'),
                refused_whole_run=sum(r['refused_whole_run'] for r in ok), first_fail_mpps=hi,
                first_fail_limit=fail['limit'] if fail else '',
                first_fail_refused_pct=fail['tx_refused_pct'] if fail else '',
                first_fail_lost_pct=fail['rx_lost_pct'] if fail else '',
                first_fail_forwarded_mpps=fail['forwarded_mpps'] if fail else '',
                first_fail_cpu_avg=fail['cpu_avg'] if fail else '', resolution=res, start_mpps=start,
                runs=sum(len(v) for v in results.values()), passing_runs_at_max=len(ok))


def load_points(case):
    path = os.path.join(ROOT, f'points-{case}{SFX}.csv')
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return {r['nf']: r for r in csv.DictReader(f)}


def report():
    return max(subprocess.run([sys.executable, os.path.join(HERE, s)]).returncode for s in ('build_xlsx.py', 'plot.py'))


# ── one-off modes ──────────────────────────────────────────────────────────

# --ab: the previous campaign's traffic (2 flows, one destination) and no NF, old binary (A,
# copied before the NF code) against the new one (B), interleaved. CLAUDE.md: any change to the
# per-packet loops is A/B'd; the distributor's 0-work wall is the sensitive one.
AB_REQ_ESP = REQ_BASE + '--rps {rps}'
AB = [  # (case, rate, requester command, what is compared)
    ('musq2x2', 60.0, AB_REQ_ESP),
    ('rss2o', 50.0, AB_REQ_ESP),
    ('dist8', 45.0, AB_REQ_ESP),
]


def ab_mode():
    old = {b: f'{REPO}/{b}/musq-testapp.pre-nf' for b in ('build-ppw1-o3', 'build-nodoca-ppw1-o3', 'build-nodoca-o3')}
    path = os.path.join(ROOT, 'ab.csv')
    for rnd in range(2):
        for case, rate, req in AB:
            for label in ('A', 'B'):
                MUSQ_BIN.clear()
                if label == 'A':
                    MUSQ_BIN.update(old)
                tag = f'ab_{case}_{label}{rnd}'
                # The old binary knows neither --group-hash nor --dst-pop: plain commands.
                c = CASES[case]
                saved = c['dut']
                c['dut'] = re.sub(r'--steer-src \S+ ', '', saved.replace('--group-hash src ', '')).replace('{nf_args}', '')
                saved_doca = c['doca']
                c['doca'] = False  # no source-only hash line expected
                try:
                    row = attempt(lambda: run_one(case, 'none', rate, f'ab-{label}', tag, req))
                finally:
                    c['dut'], c['doca'] = saved, saved_doca
                append(path, COLS, row)
    MUSQ_BIN.clear()


def gen_mode():
    for rate in (80.0, 90.0, 100.0):
        row = attempt(lambda: run_one('rss8', 'none', rate, 'gen', f'gen_rss8_r{rate:g}'))
        append(os.path.join(ROOT, 'gen.csv'), COLS, row)


def smoke_mode(cases, nfs):
    for case in cases:
        for nf in nfs:
            row = attempt(lambda: run_one(case, nf, 5.0, 'smoke', f'smoke_{case}_{nf}'))
            append(os.path.join(ROOT, 'smoke.csv'), COLS, row)
            if case == 'rss2o':
                share = float(row['rx_share_max'])
                if share > 0.6:
                    raise RuntimeError(f'rss2o: one core takes {100 * share:.0f} % of the packets: --steer-src did not '
                                       'give each SA its own core')


def sat_mode(cases, nfs, rate):
    """One run per case x NF at a fixed offered rate above what most cases carry: what each
    forwards when saturated, its CPU and the NF's cost per packet (not the strict maximum)."""
    for case in cases:
        for nf in nfs:
            row = attempt(lambda: run_one(case, nf, rate, 'sat', f'sat_{case}_{nf}_r{rate:g}'))
            append(os.path.join(ROOT, 'sat.csv'), COLS, row)


def calib_mode(nfs):
    path = os.path.join(ROOT, 'calib.csv')
    have = load_calib()
    for nf in nfs:
        if nf == 'none' or nf in have:
            continue
        row = attempt(lambda: run_one('rss2o', nf, 15.0, 'calib', f'calib_{nf}'))
        append(os.path.join(ROOT, 'runs-calib.csv'), COLS, row)
        append(path, ['nf', 'nf_ns_per_pkt', 'cyc_per_pkt', 'cpu_avg'], dict(nf=nf, nf_ns_per_pkt=row['nf_ns_per_pkt'],
                                                                            cyc_per_pkt=row['cyc_per_pkt'], cpu_avg=row['cpu_avg']))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--case', default='musq2x2', help='case(s), comma separated: ' + ','.join(CASE_ORDER))
    ap.add_argument('--nf', default=','.join(NFS), help='NF points, comma separated')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--report', action='store_true')
    ap.add_argument('--ab', action='store_true')
    ap.add_argument('--gen', action='store_true')
    ap.add_argument('--smoke', action='store_true')
    ap.add_argument('--calib', action='store_true')
    ap.add_argument('--order-report', action='store_true',
                    help='order measured, not a pass criterion; results in *-noorder.csv')
    ap.add_argument('--sat', type=float, default=0, help='saturation mode: one run per case x NF at this offered Mpps')
    ap.add_argument('--skip-host-check', action='store_true')
    ap.add_argument('--fw-reset', action='store_true')
    a = ap.parse_args()
    sqn['reset'] = a.fw_reset
    global SFX
    if a.order_report:
        SFX = '-noorder'
        for c in CASES.values():
            c['order'] = 'report'
    if a.report:
        return report()
    cases = CASE_ORDER if a.case == 'all' else a.case.split(',')
    for c in cases:
        if c not in CASES:
            ap.error(f'unknown case {c}')
    nfs = a.nf.split(',')
    # rss2o needs each SA on its own core; with FLOW_IPS both land on one RSS queue under the
    # source-only hash (smoke 2026-11-05 11:31), so it waits for explicit per-source steering.
    if 'rss2o' in cases and not RSS2O_OK and not (a.calib or a.ab):
        cases = [c for c in cases if c != 'rss2o']
        print('rss2o skipped: its two SAs share one RSS queue (per-source steering pending)')
        if not cases:
            return 0
    used = sorted(set(cases) | ({'musq2x2', 'rss2o', 'dist8'} if a.ab else set()) | ({'rss8'} if a.gen else set()) |
                  ({'rss2o'} if a.calib else set()))
    problems = setup_problems(used)
    host = []
    for c in used:
        host += host_problems(None, DUT, all_cpus(c), True)
    host = sorted(set(host + host_problems(REQ, REQ, [0] + REQ_LCORES, False)))
    for p in problems + host:
        print('problem: ' + p)
    if a.dry_run:
        for c in cases:
            print(f"\n{CASES[c]['label']}")
            for nf in nfs:
                print(f"  {DUT} {nf}: {dut_cmd(c, nf, '<raw>/dut_<tag>.csv')}")
        print(f"  {REQ}: {req_cmd(cases[0], 20)}")
        return 1 if problems or host else 0
    if problems or (host and not a.skip_host_check):
        return 1
    os.makedirs(RAW, exist_ok=True)
    init_sqns()
    for c in cases:
        p = os.path.join(ROOT, f'runs-{c}{SFX}.csv')
        if os.path.exists(p):
            with open(p) as f:
                for r in csv.DictReader(f):
                    seq[(c, r['nf'], round(float(r['target_mpps']), 2))] += 1
    log(f"start: cases {cases} nfs {nfs} mode {'ab' if a.ab else 'gen' if a.gen else 'smoke' if a.smoke else 'calib' if a.calib else 'sat' if a.sat else 'sweep'}"
        f"{', order reported only' if SFX else ''}, highest mu_sq SQN {sqn['max'] and hex(sqn['max'])}, firmware reset {'on' if sqn['reset'] else 'off'}")
    rc = 0
    try:
        if a.ab:
            ab_mode()
        elif a.gen:
            gen_mode()
        elif a.smoke:
            smoke_mode(cases, nfs)
        elif a.calib:
            calib_mode(nfs)
        elif a.sat:
            sat_mode(cases, nfs, a.sat)
        else:
            for case in cases:
                done = load_points(case)
                for nf in nfs:
                    if nf in done:
                        continue
                    log(f'{case} point {nf}: start {snap(predict(case, nf, done), resolution(predict(case, nf, done)))} Mpps')
                    p = search(case, nf, done)
                    append(os.path.join(ROOT, f'points-{case}{SFX}.csv'), POINT_COLS, p)
                    done = load_points(case)
                    log(f"{case} point {nf} done: max {p['max_mpps']:g} Mpps (forwarded {p['forwarded_mpps']:.2f}, "
                        f"cpu {p['cpu_avg']:.1f} %, NF {p['nf_ns_per_pkt']:.1f} ns), {p['first_fail_mpps']:g} fails "
                        f"{p['first_fail_limit']}, {p['runs']} runs")
    except RuntimeError as e:
        log(f'ABORT: {e}')
        rc = 1
    log('done' if not rc else 'stopped')
    return rc


if __name__ == '__main__':
    sys.exit(main())
