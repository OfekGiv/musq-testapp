#!/usr/bin/env python3
"""MUSQ2x2, MUSQ2x4, MUSQ2x8 and RSS2 at 128 B: the highest offered rate forwarded with nothing
lost, against the mock per-packet work (--work fixed:<ns>), 0 to 200 ns in steps of 10.

  musq2x2  as in finding 24 (case musq2x2_t8k of ../../rss2-vs-musq2x2-2026-11-01): 2 mu_sq
           groups x 2 lanes, 4 cores on 2 shared SQs, --txd 8192, 1 packet per WQE; ESP from
           the requester's NIC, 2 flows, one per group, one SA per flow
  musq2x4  the same with 4 lanes per group: 8 cores, --txd 16384 (4096 per lane as in musq2x2)
  musq2x8  the same with 8 lanes per group: 16 cores (all of NUMA node 0, main lcore 31 on node
           1), --txd 32768
  rss2     as in finding 24 (case rss2) but with the same --txd 8192: 2 cores, one RX queue
           and one SQ each, plain RSS, 1 packet per WQE, bursts of 64; UDP over 1024 source ports
  swsq2x2  MUSQ2x2's layout and traffic on the PMD's software-shared SQ (--sw-sq 2, devarg
           sw_sq_log_grp_size=1, finding 31): 2 groups x 2 queues on 2 plain SQs, slots claimed in
           burst order; no order check (a round-robinned flow is reordered within a burst by design)
  swsq2x2s the same with fixed-stride placement (--sw-sq-stride): queue i's k-th slot is k*N+i,
           mu_sq's placement, the order kept and checked as for MUSQ2x2
  swsq2x4, swsq2x4s, swsq2x8, swsq2x8s
           the same with 4 and 8 queues per shared SQ (8 and 16 cores, --txd 16384 and 32768), the
           cores and rings of musq2x4 and musq2x8

Every run: a fresh DUT on danger51 (this host), a paced requester on danger50 (8 lcores, 7 s
of traffic), NIC phy counters read on both hosts around the run.

Pass: nothing refused and nothing lost at RX over the whole run, start of traffic included
(plus TX refused and RX lost at most 0.01 % over the full-rate windows), offered at least 98 %
of the target, and for musq2x2 no response out of order (the requester's ESP SN check).

Search per work point: start just below a rate predicted from the previous point, step up
4 resolution steps while passing (down while failing), bisect to the resolution, then
require 3 passing runs at the reported rate (one resolution step lower otherwise).
Resolution 0.5 Mpps from 40 Mpps on, 0.25 from 20, 0.1 below.

  sweep.py --case rss2 --dry-run    # checks and the commands, no traffic
  sweep.py --case rss2              # every work point not yet done, then the workbook
  sweep.py --case rss2 --work 50,60 # some points only
  sweep.py --report                 # only rebuild the workbook and the PNG
  sweep.py --case rss2 --frame 256 --work 0   # another frame size: its own runs/points files

At other frame sizes than 128 B the requester also gets MPRQ (REQ_MPRQ): without it, at 256 B
its TX stops at 52.95 Mpps (runs-rss2-256B-req-no-mprq.csv), below what RSS2's cores carry.

Finished work points (points-<case>.csv) are skipped, so a stopped sweep continues where it
stopped; a point stopped half way is searched again. Refuses to start next to any
musq-testapp or testpmd, on a stale binary, with the NIC firmware in error (finding 27), or on a
host whose setup was lost at a reboot (--skip-host-check overrides only the last).

The firmware asserts when a mu_sq SQ number reaches 0x8000 (finding 27), and every DUT start takes
the next block of SQ numbers. The sweep reads each start's SQ numbers from the DUT log and stops
before a start could reach 0x8000; with --fw-reset it resets the firmware instead (devlink reload
fw_activate, then the port is brought up again with pause off and its IRQs on the odd CPUs), and
also when the firmware is in error before or after a run, which is then made again.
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
FRAME = 128  # requested size (--frame); the NIC's ESP encapsulation makes MUSQ2x2's 126 B on the wire
COUNTERS = ('rx_packets_phy', 'tx_packets_phy', 'rx_discards_phy', 'rx_prio0_buf_discard', 'rx_out_of_buffer')
WORK = list(range(0, 201, 10))  # ns of mock work per packet
FLOW_IPS = ('1.1.1.1', '1.1.1.2')  # MUSQ2x2: one per group; checked to hash to different groups
DST_IP = '2.2.2.2'
REQ_LCORES = [2, 4, 6, 8, 10, 12, 14, 16]
APP = 'MUSQ_BUILD=o3 scripts/run.sh --stats-interval 1 --stats-csv {csv} --main-lcore {main} '
# The requester of finding 24: the deep RX ring and 512-packet bursts because one lcore per
# flow receives the whole flow (RSS on an IP pair) under MUSQ2x2.
REQ_APP = (f"cd {REPO} && scripts/run.sh --role requester --lcores {','.join(map(str, REQ_LCORES))} --doca-mode none "
           f"--musq-group 0 --rxd 8192 --rx-burst 512 --tx-burst 512 --frame-size {{frame}} --warmup 1 --duration 7 ")
# Requester RX with multi-packet RX queues, for frames above 128 B: without them its NIC cannot
# write every echo into memory while reading the TX data at full rate (docs/throughput.md,
# "Receiving the full echo stream"), and its TX stalls.
REQ_MPRQ = ' --devargs mprq_en=1,rxqs_min_mprq=1'


def musq_case(lanes, lcores, main, txd, start0, cost0_ns, tag):
    """2 mu_sq groups of `lanes` lanes, one per flow, as finding 24's MUSQ2x2."""
    n = 2 * lanes
    return dict(
        label=f'MUSQ2x{lanes}: 2 mu_sq groups x {lanes} lanes, {n} cores, 2 shared SQs, --txd {txd}, 1 packet per WQE, '
              'ESP, 2 flows',
        short=f'MUSQ2x{lanes} ({n} cores, 2 shared SQs)', lcores=lcores, main=main, order_check=True, probe=True,
        build='build-ppw1-o3', req_build='build-esphw', tag=tag, start0=start0, cost0_ns=cost0_ns,
        dut=APP + f"--lcores {','.join(map(str, lcores))} --doca-mode esp_rr --musq-groups 2 --pkts-per-wqe 1 --rxd 1024 "
                  f'--txd {txd} --devargs mu_sq_comp_n=128 --db-wqes 128 '
                  f'--hash-probe {FLOW_IPS[0]}+{len(FLOW_IPS)}:{DST_IP} ' + '--work fixed:{work}',
        req=REQ_APP + f"--traffic esp --esp-encap hw --src-ips {','.join(FLOW_IPS)} --dst-ip {DST_IP} --rps {{rps}}")


def swsq_case(stride, lanes=2, lcores=(20, 22, 24, 26), main=18, txd=8192):
    """MUSQ2x<lanes>'s layout on the PMD's software-shared SQ (finding 31), claims or stride placement."""
    s = ' --sw-sq-stride' if stride else ''
    n = 2 * lanes
    name = f"SWSQ2x{lanes}{'S' if stride else ''}"
    return dict(
        label=f"{name}: 2 software-shared SQs x {lanes} queues ({'fixed-stride' if stride else 'claimed'} "
              f'placement), {n} cores, --txd {txd}, 1 packet per WQE, ESP, 2 flows',
        short=f"{name} ({n} cores, 2 shared SQs, {'stride' if stride else 'claims'})",
        lcores=list(lcores), main=main, order_check=stride, probe=True, build='build-ppw1-o3', req_build='build-esphw',
        tag=f"{name.lower()}_",
        # finding 31: 2 cores on one shared SQ forward 39-41 Mpps at 99-110 cycles (41-46 ns) per packet
        start0=74.0, cost0_ns=42.0,
        dut=APP + f"--lcores {','.join(map(str, lcores))} --doca-mode esp_rr --musq-groups 2 --sw-sq {lanes}{s} "
                  f'--pkts-per-wqe 1 --rxd 1024 --txd {txd} --devargs mu_sq_comp_n=128 '
                  f'--hash-probe {FLOW_IPS[0]}+{len(FLOW_IPS)}:{DST_IP} ' + '--work fixed:{work}',
        req=REQ_APP + f"--traffic esp --esp-encap hw --src-ips {','.join(FLOW_IPS)} --dst-ip {DST_IP} --rps {{rps}}")


CASES = {
    'musq2x2': dict(
        label='MUSQ2x2: 2 mu_sq groups x 2 lanes, 4 cores, 2 shared SQs, --txd 8192, 1 packet per WQE, ESP, 2 flows',
        short='MUSQ2x2 (4 cores, 2 shared SQs)', lcores=[20, 22, 24, 26], main=18, order_check=True, probe=True,
        build='build-ppw1-o3', req_build='build-esphw', tag='',
        # first try at 0 ns: finding 24 passed 75 three times; per-packet time of a core apart from
        # the work for the first prediction: finding 24's cores ran 80 % busy at 18.75 Mpps each
        start0=74.0, cost0_ns=43.0,
        dut=APP + '--lcores 20,22,24,26 --doca-mode esp_rr --musq-groups 2 --pkts-per-wqe 1 --rxd 1024 --txd 8192 '
                  f'--devargs mu_sq_comp_n=128 --db-wqes 128 --hash-probe {FLOW_IPS[0]}+{len(FLOW_IPS)}:{DST_IP} '
                  '--work fixed:{work}',
        req=REQ_APP + f"--traffic esp --esp-encap hw --src-ips {','.join(FLOW_IPS)} --dst-ip {DST_IP} --rps {{rps}}"),
    'rss2': dict(
        label='RSS2: 2 cores, one RX queue and one SQ each, plain RSS, --txd 8192, 1 packet per WQE, UDP',
        short='RSS2 (2 cores, 2 SQs)', lcores=[20, 22], main=18, order_check=False, probe=False,
        build='build-nodoca-ppw1-o3', req_build='build-nodoca', tag='rss2_',
        # finding 24: 60 Mpps with the cores 96 % busy (30 Mpps each, 32 ns per packet at 100 %)
        start0=58.0, cost0_ns=32.0,
        dut=APP + '--lcores 20,22 --doca-mode none --musq-group 0 --pkts-per-wqe 1 --rxd 1024 --txd 8192 '
                  '--rx-burst 64 --tx-burst 64 --work fixed:{work}',
        req=REQ_APP + '--traffic udp --sport 1025-2048 --rps {rps}'),
    # 4096 descriptors per lane as in musq2x2 (finding 24: 1024 per lane breaks the order at the
    # start of traffic); the first try at 0 ns as musq2x2's, the shared SQs being the same two
    'musq2x4': musq_case(4, [14, 16, 20, 22, 24, 26, 28, 30], 18, 16384, 74.0, 43.0, 'musq2x4_'),
    # every CPU of NUMA node 0 (the NIC's) forwards; the main lcore only prints the stats
    'musq2x8': musq_case(8, list(range(0, 31, 2)), 31, 32768, 74.0, 43.0, 'musq2x8_'),
    'swsq2x2': swsq_case(False),
    'swsq2x2s': swsq_case(True),
    # the cores and rings of musq2x4 and musq2x8
    'swsq2x4': swsq_case(False, 4, [14, 16, 20, 22, 24, 26, 28, 30], 18, 16384),
    'swsq2x4s': swsq_case(True, 4, [14, 16, 20, 22, 24, 26, 28, 30], 18, 16384),
    'swsq2x8': swsq_case(False, 8, list(range(0, 31, 2)), 31, 32768),
    'swsq2x8s': swsq_case(True, 8, list(range(0, 31, 2)), 31, 32768),
}
CASE_ORDER = ['musq2x2', 'swsq2x2', 'swsq2x2s', 'musq2x4', 'swsq2x4', 'swsq2x4s', 'musq2x8', 'swsq2x8', 'swsq2x8s',
              'rss2']  # workbook and plot order
# The charts: one per queues-per-SQ, the cases of that size (RSS2 with the smallest), so every
# line in a chart has its own marker and the mu_sq / software comparison is side by side.
SIZE_GROUPS = [('2 queues per shared SQ (and RSS2)', ['musq2x2', 'swsq2x2', 'swsq2x2s', 'rss2']),
               ('4 queues per shared SQ', ['musq2x4', 'swsq2x4', 'swsq2x4s']),
               ('8 queues per shared SQ', ['musq2x8', 'swsq2x8', 'swsq2x8s'])]
COLS = ['time', 'case', 'work_ns', 'target_mpps', 'phase', 'tag', 'pass', 'limit', 'offered_mpps', 'delivered_mpps',
        'forwarded_mpps', 'tx_phy_mpps', 'tx_refused_pct', 'rx_lost_pct', 'nic_discard_mpps', 'rx_missed_mpps', 'cpu_avg',
        'cpu_max', 'cyc_per_pkt', 'work_cyc_per_pkt', 'avg_rx_burst', 'windows', 'refused_whole_run', 'rx_lost_whole_run',
        'cpu_per_core', 'rx_per_core_mpps', 'tx_per_core_mpps', 'refused_per_core', 'sn_reorders', 'sn_max_back',
        'sn_gap_pkts', 'spi_foreign', 'req_rx_missed', 'req_lost', 'd50_tx_total', 'd51_rx_total', 'd51_tx_total',
        'd50_rx_total', 'link_loss_to_dut', 'link_loss_to_req', 'steady_d51_tx_mpps', 'steady_d50_rx_mpps',
        'steady_d51_discard_mpps']
POINT_COLS = ['case', 'work_ns', 'max_mpps', 'forwarded_mpps', 'forwarded_min', 'forwarded_max', 'offered_mpps', 'cpu_avg',
              'cpu_max', 'cpu_per_core', 'cyc_per_pkt', 'work_cyc_per_pkt', 'core_ns_per_pkt', 'other_ns_per_pkt',
              'refused_whole_run', 'first_fail_mpps', 'first_fail_limit', 'first_fail_refused_pct',
              'first_fail_lost_pct', 'first_fail_forwarded_mpps', 'first_fail_cpu_avg', 'resolution', 'start_mpps',
              'runs', 'passing_runs_at_max']
REQ_ROWS = {'ESP SN reorders': 'sn_reorders', 'ESP SN max back': 'sn_max_back', 'ESP SN gap pkts': 'sn_gap_pkts',
            'ESP foreign SPI': 'spi_foreign', 'RX missed': 'req_rx_missed', 'Req lost': 'req_lost'}


def frame_sfx():
    """128 B, the campaign's frame size, keeps the original file names and tags."""
    return '' if FRAME == 128 else f'-{FRAME}B'


def runs_csv(case):
    return os.path.join(ROOT, f'runs-{case}{frame_sfx()}.csv')


def points_csv(case):
    return os.path.join(ROOT, f'points-{case}{frame_sfx()}.csv')


def host_fix(case):
    cpus = [CASES[case]['main']] + CASES[case]['lcores']
    return f"""restore the host setup with:
  scripts/setup_hugepages_pause.sh {DUT} {REQ}
  echo performance | sudo tee /sys/devices/system/cpu/cpu{{{','.join(map(str, cpus))}}}/cpufreq/scaling_governor
  ssh {REQ} 'echo performance | sudo tee /sys/devices/system/cpu/cpu{{{','.join(map(str, [0] + REQ_LCORES))}}}/cpufreq/scaling_governor'
  sudo sysctl -w kernel.numa_balancing=0"""


def sh(cmd, **kw):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True, **kw)


def on(host, cmd):
    argv = ['sh', '-c', cmd] if host is None else ['ssh', '-o', 'BatchMode=yes', host, cmd]
    return subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL)


def eth(host=None):
    pat = '|'.join(COUNTERS)
    # Timestamps inside the sudo call: sudo's own delay varies, ethtool's does not.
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
    pat = 'pgrep -a -x "musq-testapp|dpdk-testpmd"'
    return (on(None, pat).stdout + on(REQ, pat).stdout).strip()


def fw_healthy():
    """The NIC firmware's current syndrome is 0 (finding 27: it asserts when a mu_sq SQ number
    reaches 0x8000; the devlink reporter's state keeps showing old errors, diagnose does not)."""
    r = on(None, f'sudo -n devlink health diagnose pci/{PCI} reporter fw')
    return re.search(r'Syndrome:\s*0\b', r.stdout) is not None


SQN_LIMIT = 0x8000  # the first mu_sq SQ number the firmware asserts on (finding 27)
SQN_STEP = 0x80  # SQ numbers a DUT start takes at least (MUSQ2x2: 0x80, one 0x40 block per group)
RESETS = os.path.join(ROOT, 'fw-resets.log')
sqn = {'max': None, 'last': None, 'step': SQN_STEP, 'reset': False}  # since the boot or the last firmware reset


def start_sqns(log_path):
    """The SQ numbers of a DUT start, from the app's 'mu_sq group g: ... SQN a..b' lines, or the
    'software-shared SQ group g: ... on SQN a' lines of a --sw-sq start (one plain SQ per group)."""
    text = open(log_path, errors='replace').read()
    nums = [int(x, 16) for r in re.findall(r'MUSQ: mu_sq group \d+: .*SQN (0x[0-9a-f]+)\.\.(0x[0-9a-f]+)', text) for x in r]
    nums += [int(x, 16) for x in re.findall(r'MUSQ: software-shared SQ group \d+: .*on SQN (0x[0-9a-f]+)', text)]
    return nums


def note_sqns(log_path):
    nums = start_sqns(log_path)
    if not nums:
        return
    top = max(nums)
    if sqn['last'] is not None and 0 < top - sqn['last'] <= 0x400:
        sqn['step'] = max(sqn['step'], top - sqn['last'])
    sqn['last'] = top
    sqn['max'] = max(top, sqn['max'] or 0)


def init_sqns():
    """The highest mu_sq SQ number used since the boot and the last firmware reset, from the DUT
    logs written since then (none: a fresh numbering, far below the limit)."""
    since = float(re.search(r'^btime (\d+)', open('/proc/stat').read(), re.M)[1])
    if os.path.exists(RESETS):
        since = max([since] + [float(ln.split()[0]) for ln in open(RESETS) if ln.strip()])
    logs = sorted((os.path.getmtime(f), f) for f in (os.path.join(RAW, n) for n in os.listdir(RAW))
                  if f.endswith('.log') and os.path.basename(f).startswith('dut_') and os.path.getmtime(f) > since)
    for _, f in logs:
        note_sqns(f)


def fw_reset():
    """Reset the NIC firmware (finding 27) and bring the port back to the sweep's setup: up, pause
    off, its IRQs on the odd CPUs (NUMA node 1, away from the lanes)."""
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
    """Before a DUT start: stop, or reset the firmware with --fw-reset, if the next start could
    reach SQ number 0x8000."""
    if sqn['max'] is None or sqn['max'] + 3 * sqn['step'] < SQN_LIMIT:
        return
    if not sqn['reset']:
        raise RuntimeError(f"the DUT starts since the last reset used mu_sq SQ numbers up to {sqn['max']:#x} "
                           f"({sqn['step']:#x} per start); the next could reach {SQN_LIMIT:#x}, where the NIC firmware "
                           'asserts (finding 27). Reset it (sweep.py --fw-reset does) and run again')
    fw_reset()


def child_pid(root):
    for p in sh('pgrep -x musq-testapp').stdout.split():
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
    # A long wait: a second signal kills.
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
        # Other setups on these hosts put the PF into switchdev mode with a VF; then the DOCA
        # probe cannot attach it. Not ours to undo: say so and stop.
        vfs = on(host, f'cat /sys/bus/pci/devices/{PCI}/sriov_numvfs').stdout.strip()
        mode = re.search(r' mode (\w+)', on(host, f'sudo -n devlink dev eswitch show pci/{PCI}').stdout)
        if vfs not in ('', '0') or (mode and mode[1] != 'legacy'):
            out.append(f"{name}: {PCI} has {vfs} VF(s) in eswitch mode {mode[1] if mode else 'unknown'}, set up by another "
                       'test; musq-testapp needs no VFs and legacy mode. Check with whoever set it before resetting.')
    return out


def setup_problems(case):
    """What makes a run impossible or its numbers wrong, apart from the host setup."""
    c = CASES[case]
    out = []
    if socket.gethostname().split('.')[0] != DUT:
        out.append(f'run this on {DUT}')
    who = busy_hosts()
    if who:
        out.append('another instance is running: ' + who)
    if not fw_healthy():
        out.append(f'the NIC firmware is in error (devlink health diagnose pci/{PCI} reporter fw); finding 27 has the reset')
    if 'no work to do' not in on(None, f"ninja -C {REPO}/{c['build']} -n").stdout:
        out.append(f"{c['build']} is stale: ninja -C {c['build']}")
    digest = f'cd {REPO} && cat src/* scripts/run.sh | md5sum'
    if on(None, digest).stdout != on(REQ, digest).stdout:
        out.append(f'{REQ} has other sources: scripts/remote_build.sh {REQ} /opt/mellanox/dpdk dpdk/pmds-26.1')
    if 'no work to do' not in on(REQ, f"ninja -C {REPO}/{c['req_build']} -n").stdout:
        out.append(f"{REQ}:{c['req_build']} is stale: scripts/remote_build.sh {REQ} /opt/mellanox/dpdk dpdk/pmds-26.1")
    for host, cmd in ((None, f'cd {REPO} && {dut_cmd(case, WORK[-1], os.devnull)}'), (REQ, req_cmd(case, 20))):
        r = on(host, f'{cmd} --dry-run')
        if r.returncode:
            out.append(f"{host or DUT} refuses the command: {r.stderr.strip() or r.stdout.strip()}")
    return out


def dut_cmd(case, work, csv_path):
    return CASES[case]['dut'].format(csv=csv_path, work=work, main=CASES[case]['main'])


def req_cmd(case, target):
    return CASES[case]['req'].format(rps=round(target * 1e6 / len(REQ_LCORES)), frame=FRAME) + (REQ_MPRQ if FRAME != 128 else '')


def refused_whole_run(csv_path):
    """TX refusals over the whole run, start-up included: the rates below leave those out,
    and one refusal is enough to break a mu_sq flow's order for good."""
    total = defaultdict(int)
    with open(csv_path) as f:
        for x in csv.reader(f):
            if len(x) == 11 and x[4] == '1' and x[5] == 'core' and x[7] == 'tx_drops':
                total[x[6]] = int(x[8])
    return sum(total.values())


def rx_lost_whole_run(csv_path):
    """Packets offered to the port and never delivered to an RX queue, over the whole run.
    parse_app's plateau leaves out the start of traffic, where a stall overflows the RX ring
    of cores with little spare time; under mu_sq one such drop breaks a flow's order for good."""
    tot = {}
    with open(csv_path) as f:
        for x in csv.reader(f):
            if len(x) == 11 and x[4] == '1' and x[5] == 'summary' and x[7] in ('offered_pps', 'rx_pps'):
                tot[x[7]] = int(x[8])
    return tot['offered_pps'] - tot['rx_pps']


def parse_app(csv_path):
    """The DUT's 1 s windows at full rate, the first and last of them dropped."""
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
    busy, cyc, wcyc = [], [], []
    pkts = bursts = 0
    for c in lcores:
        u, a, n = get('core', c, 'cycles_used'), get('core', c, 'cycles_wasted'), get('core', c, 'rx_packets')
        busy.append(100 * u / (u + a) if u + a else 0)
        cyc.append(u / n if n else 0)
        wcyc.append(get('core', c, 'work_cycles') / n if n else 0)
        pkts += n
        bursts += get('core', c, 'rx_bursts')
    return dict(offered_mpps=offered / T / 1e6, delivered_mpps=rx / T / 1e6, forwarded_mpps=tx / T / 1e6,
                tx_phy_mpps=get('xstat', 'port0', 'tx_phy_packets') / T / 1e6, refused=refused / rx if rx else 1,
                lost=max(0, offered - rx) / offered if offered else 1,
                nic_discard_mpps=get('summary', 'port0', 'nic_discards') / T / 1e6,
                rx_missed_mpps=get('port', 'port0', 'rx_missed') / T / 1e6, cpu_avg=sum(busy) / len(busy),
                cpu_max=max(busy), cyc_per_pkt=sum(cyc) / len(cyc), work_cyc_per_pkt=sum(wcyc) / len(wcyc),
                avg_rx_burst=pkts / bursts if bursts else 0, windows=len(plat), refused_whole_run=refused_whole_run(csv_path),
                rx_lost_whole_run=rx_lost_whole_run(csv_path), cpu_per_core='/'.join(f'{b:.1f}' for b in busy),
                rx_per_core_mpps='/'.join(f"{get('core', c, 'rx_packets') / T / 1e6:.2f}" for c in lcores),
                tx_per_core_mpps='/'.join(f"{get('core', c, 'tx_packets') / T / 1e6:.2f}" for c in lcores),
                refused_per_core='/'.join(str(get('core', c, 'tx_drops')) for c in lcores))


def parse_requester(log_path):
    """The requester's final tables: order check, requests lost and its NIC's RX missed, per lcore summed."""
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


def check_flows_hash_apart(log_path):
    text = open(log_path, errors='replace').read()
    group = dict(re.findall(r'hash probe: (\S+) -> \S+ lands in group (\d+)', text))
    found = [group.get(ip) for ip in FLOW_IPS]
    if None in found or len(set(found)) != len(found):
        raise RuntimeError(f'the flows {FLOW_IPS} do not land in different groups ({found}), see {log_path}')


def log(msg):
    line = time.strftime('%H:%M:%S ') + msg
    print(line, flush=True)
    with open(os.path.join(ROOT, 'sweep.log'), 'a') as f:
        f.write(line + '\n')


class StartFailed(RuntimeError):
    """The DUT exited during the DOCA pipeline install; the run is tried again."""


class FwError(RuntimeError):
    """The NIC firmware is in error; with --fw-reset it is reset and the run made again."""


def run_one(case, work, target, phase, tag):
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
        dut = subprocess.Popen(dut_cmd(case, work, ccsv), shell=True, cwd=REPO, stdin=subprocess.DEVNULL, stdout=f,
                               stderr=subprocess.STDOUT)
    try:
        t = time.time()
        while open(dlog, errors='replace').read().count('entering main loop') < len(c['lcores']):
            if dut.poll() is not None or time.time() - t > 60:
                if dut.poll() is not None and 'DOCA pipeline init failed' in open(dlog, errors='replace').read():
                    keep = dlog[:-4] + f'.fail{time.strftime("%H%M%S")}.log'
                    os.replace(dlog, keep)
                    raise StartFailed(f'{tag}: DOCA pipeline init failed, see {keep}')
                if not fw_healthy():
                    raise FwError(f'{tag}: DUT not ready and the NIC firmware in error, see {dlog}')
                raise RuntimeError(f'{tag}: DUT not ready, see {dlog}')
            time.sleep(0.1)
        note_sqns(dlog)
        if c['probe']:
            check_flows_hash_apart(dlog)
        time.sleep(1)
        s0_dut, s0_req = eth_both()
        with open(qlog, 'w') as f:
            req = subprocess.Popen(['ssh', '-o', 'BatchMode=yes', REQ, req_cmd(case, target)],
                                   stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
        t = time.time()
        while eth()['rx_packets_phy'] - s0_dut['rx_packets_phy'] < 1000000:
            if req.poll() is not None or time.time() - t > 60:
                raise RuntimeError(f'{tag}: no traffic, see {qlog}')
            time.sleep(0.5)
        time.sleep(2)
        a_dut, a_req = eth_both()
        time.sleep(3)
        b_dut, b_req = eth_both()
        req_rc = req.wait()
        time.sleep(1.5)
        s1_dut, s1_req = eth_both()
    finally:
        stop(dut)
    if not fw_healthy():
        raise FwError(f'the NIC firmware went into error during {tag}; the run is not recorded (finding 27)')
    if req_rc:
        raise RuntimeError(f'{tag}: requester exited {req_rc}, see {qlog}')
    r = parse_app(ccsv)
    q = parse_requester(qlog)
    if c['order_check'] and 'sn_reorders' not in q:
        raise RuntimeError(f'{tag}: the requester reported no ESP SN check, see {qlog}')
    fails = []
    if r['refused'] > 1e-4:
        fails.append('TX')
    if r['lost'] > 1e-4:
        fails.append('RX')
    if (r['refused_whole_run'] or r['rx_lost_whole_run']) and not fails:
        fails.append('DROP')  # drops outside the full-rate windows (start of traffic) or below 0.01 %
    if r['offered_mpps'] < 0.98 * target:
        fails.append('GEN')
    if c['order_check'] and q['sn_reorders']:
        fails.append('ORDER')
    d = lambda s0, s1, k: s1[k] - s0[k]  # noqa: E731
    dt_d, dt_q = b_dut['t'] - a_dut['t'], b_req['t'] - a_req['t']
    row = dict(time=time.strftime('%F %T'), case=case, work_ns=work, target_mpps=target, phase=phase, tag=tag,
               windows=r['windows'], limit='+'.join(fails), tx_refused_pct=100 * r['refused'], rx_lost_pct=100 * r['lost'],
               d50_tx_total=d(s0_req, s1_req, 'tx_packets_phy'), d51_rx_total=d(s0_dut, s1_dut, 'rx_packets_phy'),
               d51_tx_total=d(s0_dut, s1_dut, 'tx_packets_phy'), d50_rx_total=d(s0_req, s1_req, 'rx_packets_phy'),
               steady_d51_tx_mpps=d(a_dut, b_dut, 'tx_packets_phy') / dt_d / 1e6,
               steady_d50_rx_mpps=d(a_req, b_req, 'rx_packets_phy') / dt_q / 1e6,
               steady_d51_discard_mpps=(d(a_dut, b_dut, 'rx_prio0_buf_discard') + d(a_dut, b_dut, 'rx_discards_phy')) / dt_d / 1e6,
               **{k: r[k] for k in ('offered_mpps', 'delivered_mpps', 'forwarded_mpps', 'tx_phy_mpps', 'nic_discard_mpps',
                                    'rx_missed_mpps', 'cpu_avg', 'cpu_max', 'cyc_per_pkt', 'work_cyc_per_pkt', 'avg_rx_burst',
                                    'refused_whole_run', 'rx_lost_whole_run', 'cpu_per_core', 'rx_per_core_mpps',
                                    'tx_per_core_mpps', 'refused_per_core')},
               **q)
    row['pass'] = not fails
    row['link_loss_to_dut'] = row['d50_tx_total'] - row['d51_rx_total']
    row['link_loss_to_req'] = row['d51_tx_total'] - row['d50_rx_total']
    path = runs_csv(case)
    new = not os.path.exists(path)
    with open(path, 'a', newline='') as f:
        w = csv.DictWriter(f, COLS)
        if new:
            w.writeheader()
        w.writerow({k: round(v, 4) if isinstance(v, float) else v for k, v in row.items()})
    order = f" reorders {q['sn_reorders']}" if c['order_check'] else f" req lost {q.get('req_lost', '-')}"
    log(f"{case:7s} w{work:3d}ns {target:6.2f} {phase:7s} -> {'PASS' if not fails else 'FAIL ' + row['limit']:12s} "
        f"off {r['offered_mpps']:6.2f} fwd {r['forwarded_mpps']:6.2f} refused {100 * r['refused']:7.3f}% "
        f"rxlost {100 * r['lost']:7.3f}% cpu {r['cpu_avg']:5.1f} cyc {r['cyc_per_pkt']:5.0f} (work {r['work_cyc_per_pkt']:4.0f}) "
        f"cpu/core {r['cpu_per_core']} run: refused {r['refused_whole_run']} rxlost {r['rx_lost_whole_run']}{order} "
        f"reqmiss {q.get('req_rx_missed', 0)}")
    return row


def resolution(rate):
    return 0.5 if rate >= 40 else 0.25 if rate >= 20 else 0.1


def snap(rate, res):
    return round(math.floor(rate / res + 1e-9) * res, 2)


def predict(case, work, done):
    """A rate just below what the cores should carry with this much work: the per-packet time
    apart from the work from the last point that the cores limited (at least 95 % busy; their
    failures show as drops at the start of traffic), else the case's cost0_ns; never above the
    previous point."""
    c = CASES[case]
    # Only the points at less work than this one bound it (a point redone
    # below the others must not start from the 200 ns rate: the ladder then
    # climbs in 0.4 Mpps steps and the first chance stall ends it).
    below = {w: p for w, p in done.items() if w <= work}
    if not below:
        return c['start0']
    cost = c['cost0_ns']
    for w in sorted(below):
        p = below[w]
        if float(p['cpu_avg']) >= 95:
            cost = 1000 * len(c['lcores']) / float(p['forwarded_mpps']) - w
    prev = below[max(below)]
    return min(float(prev['max_mpps']), 0.98 * 1000 * len(c['lcores']) / (cost + work))


seq = defaultdict(int)  # (case, work, target) -> runs made, for unique tags


def search(case, work, done):
    start = predict(case, work, done)
    res = resolution(start)
    start = snap(start, res)
    step = 4 * res
    results = defaultdict(list)

    def at(rate, phase):
        rate = round(rate, 2)
        seq[(case, work, rate)] += 1
        tag = f"{CASES[case]['tag']}{frame_sfx()[1:]}{'_' if frame_sfx() else ''}w{work}_r{rate:g}_{seq[(case, work, rate)]}"
        for attempt in range(3):
            try:
                row = run_one(case, work, rate, phase, tag)
                break
            except (StartFailed, FwError) as e:
                if attempt == 2 or (isinstance(e, FwError) and not sqn['reset']):
                    raise
                log(f'retry: {e}')
                time.sleep(5)
                if sqn['reset'] and not fw_healthy():
                    fw_reset()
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
    while True:  # 3 passing runs at the reported rate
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
    mean = lambda k: sum(r[k] for r in ok) / len(ok)  # noqa: E731
    fwd = mean('forwarded_mpps')
    lanes = len(CASES[case]['lcores'])
    cpu_cores = [sum(c) / len(c) for c in zip(*([float(x) for x in r['cpu_per_core'].split('/')] for r in ok))]
    return dict(case=case, work_ns=work, max_mpps=lo, forwarded_mpps=fwd, forwarded_min=min(r['forwarded_mpps'] for r in ok),
                forwarded_max=max(r['forwarded_mpps'] for r in ok), offered_mpps=mean('offered_mpps'),
                cpu_avg=mean('cpu_avg'), cpu_max=max(r['cpu_max'] for r in ok),
                cpu_per_core='/'.join(f'{c:.1f}' for c in cpu_cores), cyc_per_pkt=mean('cyc_per_pkt'),
                work_cyc_per_pkt=mean('work_cyc_per_pkt'), core_ns_per_pkt=1000 * lanes / fwd,
                other_ns_per_pkt=1000 * lanes / fwd - work, refused_whole_run=sum(r['refused_whole_run'] for r in ok),
                first_fail_mpps=hi, first_fail_limit=fail['limit'] if fail else '',
                first_fail_refused_pct=fail['tx_refused_pct'] if fail else '',
                first_fail_lost_pct=fail['rx_lost_pct'] if fail else '',
                first_fail_forwarded_mpps=fail['forwarded_mpps'] if fail else '',
                first_fail_cpu_avg=fail['cpu_avg'] if fail else '', resolution=res, start_mpps=start,
                runs=sum(len(v) for v in results.values()), passing_runs_at_max=len(ok))


def load_points(case):
    path = points_csv(case)
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return {int(r['work_ns']): r for r in csv.DictReader(f)}


def report():
    """The workbook and the README's PNG."""
    return max(subprocess.run([sys.executable, os.path.join(HERE, s)]).returncode for s in ('build_xlsx.py', 'plot.py'))


def main():
    global FRAME
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--case', choices=sorted(CASES), default='musq2x2')
    ap.add_argument('--work', default=','.join(map(str, WORK)), help='ns of work per packet, comma separated')
    ap.add_argument('--dry-run', action='store_true', help='run the checks and print the commands, no traffic')
    ap.add_argument('--report', action='store_true', help='only rebuild the workbook and the PNG')
    ap.add_argument('--skip-host-check', action='store_true', help='run although the host setup looks lost')
    ap.add_argument('--frame', type=int, default=FRAME, help='frame size on the wire incl. FCS (requester --frame-size)')
    ap.add_argument('--fw-reset', action='store_true',
                    help='reset the NIC firmware when the mu_sq SQ numbers near 0x8000 or it is in error, instead of stopping')
    a = ap.parse_args()
    FRAME = a.frame
    sqn['reset'] = a.fw_reset
    if a.report:
        return report()
    case = a.case
    works = sorted(int(x) for x in a.work.split(','))
    problems = setup_problems(case)
    host = (host_problems(None, DUT, [CASES[case]['main']] + CASES[case]['lcores'], True) +
            host_problems(REQ, REQ, [0] + REQ_LCORES, False))
    for p in problems + host:
        print('problem: ' + p)
    if host:
        print(host_fix(case))
    if a.dry_run:
        print(f"\n{CASES[case]['label']}\n  {DUT}: {dut_cmd(case, works[-1], '<raw>/dut_<tag>.csv')}\n"
              f"  {REQ}: {req_cmd(case, 20)}")
        print(f'\nwork points {works}, about 6 to 9 runs of 22 s each per point')
        return 1 if problems or host else 0
    if problems or (host and not a.skip_host_check):
        return 1
    os.makedirs(RAW, exist_ok=True)
    init_sqns()
    if os.path.exists(runs_csv(case)):
        with open(runs_csv(case)) as f:
            for r in csv.DictReader(f):
                seq[(case, int(r['work_ns']), round(float(r['target_mpps']), 2))] += 1
    cpus = [CASES[case]['main']] + CASES[case]['lcores']
    freq = sh(f"for c in {' '.join(map(str, cpus))}; do echo -n $(( $(cat /sys/devices/system/cpu/cpu$c/cpufreq/scaling_cur_freq)"
              "/1000 ))' '; done").stdout
    log(f"sweep start, case {case}, {FRAME} B, work {works}, danger51 MHz cpu {','.join(map(str, cpus))}: {freq}"
        f"highest mu_sq SQN since boot/reset {sqn['max'] and hex(sqn['max'])}, firmware reset {'on' if sqn['reset'] else 'off'}")
    done = load_points(case)
    rc = 0
    try:
        for work in works:
            if work in done:
                continue
            start = predict(case, work, done)
            log(f'{case} point {work} ns: start {snap(start, resolution(start))} Mpps')
            p = search(case, work, done)
            path = points_csv(case)
            new = not os.path.exists(path)
            with open(path, 'a', newline='') as f:
                w = csv.DictWriter(f, POINT_COLS)
                if new:
                    w.writeheader()
                w.writerow({k: round(v, 4) if isinstance(v, float) else v for k, v in p.items()})
            done = load_points(case)
            log(f"{case} point {work} ns done: max {p['max_mpps']:g} Mpps (forwarded {p['forwarded_mpps']:.2f}, "
                f"cpu {p['cpu_avg']:.1f} %), {p['first_fail_mpps']:g} fails {p['first_fail_limit']}, {p['runs']} runs")
    except RuntimeError as e:
        log(f'ABORT: {e}')
        rc = 1
    if FRAME == 128:  # the workbook and the PNG are the 128 B campaign's
        rc = report() or rc
    log('done' if not rc else 'stopped')
    return rc


if __name__ == '__main__':
    sys.exit(main())
