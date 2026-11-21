#!/usr/bin/env python3
"""RSS2 against MUSQ2x2 at 128 B: forwarded rate against offered rate.

  RSS2     2 cores, one RX queue and one SQ each, plain RSS, UDP traffic
  MUSQ2x2  2 mu_sq groups of 2 lanes: 4 cores on 2 shared SQs. The NIC's hash pipe
           picks the group, the ESP sequence number the lane. ESP traffic, 2 flows:
           one SA per group, 4 requester lcores per flow

MUSQ2x2 runs 1 packet per WQE. RSS2 runs what --rss-pkts-per-wqe says: 1 (the default)
or 32 (multi-packet WQEs), each with its own runs and its own chart line. Every run: a fresh DUT on danger51 (this host), a paced
requester on danger50 (8 lcores, 7 s of traffic), NIC phy counters read on both hosts
around the run. A run passes when TX refused and RX lost are each at most 0.01 %, the
offered rate reaches 98 % of the target and, for MUSQ2x2, no response came back out of
order (the requester's ESP SN check).

  sweep.py --dry-run                                  # checks and commands, no traffic
  sweep.py                                            # the whole ladder, then the workbook
  sweep.py --rss-pkts-per-wqe 32 --cases rss2         # RSS2 with multi-packet WQEs
  sweep.py --cases musq2x2 --rates 80,84,88 --reps 3  # more runs around a limit
  sweep.py --report                                   # only rebuild the workbook

Finished points are skipped, so a stopped sweep continues where it stopped. Refuses to
start next to any musq-testapp or testpmd, on a stale binary, or on a host whose setup
was lost at a reboot (--skip-host-check overrides only the last).
"""
import argparse
import csv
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
RUNS = os.path.join(ROOT, 'runs.csv')
LANE_EPOCH = os.path.join(ROOT, 'lane-epoch')  # not in git: up to 200 MB per run
DUT = 'danger51'
REQ = 'danger50'
IFACE = 'enp23s0f1np1'
PCI = '0000:17:00.1'
FRAME = 128  # requested size; the NIC's ESP encapsulation makes it 126 B on the wire
COUNTERS = ('rx_packets_phy', 'tx_packets_phy', 'rx_discards_phy', 'rx_prio0_buf_discard', 'rx_out_of_buffer')
RATES = [20, 30, 40, 50, 55, 60, 65, 70, 75, 80, 85, 90, 95, 100]  # offered, Mpps
FLOW_IPS = ('1.1.1.1', '1.1.1.2')  # MUSQ2x2's flows; checked to hash to different groups
DST_IP = '2.2.2.2'
REQ_LCORES = [2, 4, 6, 8, 10, 12, 14, 16]
APP = 'MUSQ_BUILD=o3 scripts/run.sh --stats-interval 1 --stats-csv {csv} --main-lcore 18 '
# Each lane's ring and CQ position every 100 us, for the 15 to 20 s a DUT lives.
LE = '--lane-epoch-us 100 --lane-epoch-max 250000 --lane-epoch-out {le} '
PROBE_IPS = '1.1.1.1,1.1.1.2,1.1.1.3,1.1.1.4'  # stands in for the probed flows when only checking a command
# The same generator settings for both layouts. The deep RX ring and 512-packet bursts
# are for MUSQ2x2, where one lcore per flow receives the whole flow (RSS on an IP pair).
REQ_APP = (f"cd {REPO} && scripts/run.sh --role requester --lcores {','.join(map(str, REQ_LCORES))} --doca-mode none "
           f"--musq-group 0 --rxd 8192 --rx-burst 512 --tx-burst 512 --frame-size {FRAME} --warmup 1 --duration 7 ")


def rss_case(ppw):
    wqe = '1 packet per WQE' if ppw == 1 else 'multi-packet WQEs'
    return dict(label=f'RSS2: 2 cores, 2 SQs, UDP, {wqe}', workers=2, sqs=2, traffic='UDP', order_check=False,
                build='build-nodoca-ppw1-o3' if ppw == 1 else 'build-nodoca-o3', req_build='build-nodoca',
                dut=APP + f'--lcores 20,22 --doca-mode none --musq-group 0 --pkts-per-wqe {ppw} --rxd 1024 --txd 1024 '
                          '--rx-burst 64 --tx-burst 64',
                req='--traffic udp --sport 1025-2048')


# The default --cases; --rss-pkts-per-wqe 32 turns rss2 into rss2_w32. musq2x2 (--txd 2048) stays
# selectable, its small ring refuses at the start of traffic from 60 Mpps on and loses the order.
LAYOUTS = ('rss2', 'musq2x2_t8k')


RING0 = 50  # Mpps offered to ring 0 in the ri_* runs: one ring alone forwards about 46


def uneven_flows(a, b):
    return ('--traffic esp --esp-encap hw --src-ips '
            f"{','.join([FLOW_IPS[0]] * a + [FLOW_IPS[1]] * b)} --dst-ip {DST_IP}")


two_rings = dict(
    workers=4, sqs=2, traffic='ESP', order_check=True, probe=True, build='build-ppw1-o3', req_build='build-esphw',
    dut=APP + LE + '--lcores 20,22,24,26 --doca-mode esp_rr --musq-groups 2 --pkts-per-wqe 1 --rxd 1024 --txd 8192 '
                   f'--devargs mu_sq_comp_n=128 --db-wqes 128 --hash-probe {FLOW_IPS[0]}+{len(FLOW_IPS)}:{DST_IP}')
ESP_2FLOWS = f"--traffic esp --esp-encap hw --src-ips {','.join(FLOW_IPS)} --dst-ip {DST_IP}"
ESP_FLOWS = f'--traffic esp --esp-encap hw --src-ips {{ips}} --dst-ip {DST_IP}'  # one address per group, from the probe
PLAIN_DUT = (APP + '--lcores 20,22 --doca-mode none --musq-group 0 --pkts-per-wqe 1 --rxd 1024 --txd 1024 '
             '--rx-burst 64 --tx-burst 64')
# RSS2's two settings are separate cases so that their runs never count as each other's
# finished points in runs.csv.
CASES = {
    'rss2': rss_case(1),
    'rss2_w32': rss_case(32),
    'musq2x2': dict(
        label='MUSQ2x2: 4 cores, 2 shared SQs, ESP, 2 flows, 1 packet per WQE', workers=4, sqs=2, traffic='ESP', order_check=True,
        probe=True,
        build='build-ppw1-o3', req_build='build-esphw',
        dut=APP + '--lcores 20,22,24,26 --doca-mode esp_rr --musq-groups 2 --pkts-per-wqe 1 --rxd 1024 --txd 2048 '
                  f'--devargs mu_sq_comp_n=128 --db-wqes 128 --hash-probe {FLOW_IPS[0]}+{len(FLOW_IPS)}:{DST_IP}',
        req=ESP_2FLOWS),
    # The same with a larger ring: a lane stall the ring can absorb causes no refusal, and
    # one refusal puts a lane a row out of step for the rest of the run.
    'musq2x2_t8k': dict(
        label='MUSQ2x2, --txd 8192: 4 cores, 2 shared SQs, ESP, 2 flows, 1 packet per WQE', workers=4, sqs=2, traffic='ESP',
        order_check=True, probe=True, build='build-ppw1-o3', req_build='build-esphw',
        dut=APP + '--lcores 20,22,24,26 --doca-mode esp_rr --musq-groups 2 --pkts-per-wqe 1 --rxd 1024 --txd 8192 '
                  f'--devargs mu_sq_comp_n=128 --db-wqes 128 --hash-probe {FLOW_IPS[0]}+{len(FLOW_IPS)}:{DST_IP}',
        req=ESP_2FLOWS),
    # Where do reorders come from? The same generator, one suspect removed at a time.
    # Plain RSS: nothing in the DUT can reorder a flow, one queue and one core per flow.
    # FLOW_IPS collide on queue 0 under RSS's own hash, 1.1.1.1 and 1.1.1.3 do not.
    'ctl_plain': dict(
        label='Control: plain RSS, no steering pipeline, no mu_sq, both flows on queue 0 (RSS collision), ESP', workers=2, sqs=2,
        traffic='ESP', order_check=True, build='build-nodoca-ppw1-o3', req_build='build-esphw', dut=PLAIN_DUT, req=ESP_2FLOWS),
    'ctl_plain2q': dict(
        label='Control: plain RSS, no steering pipeline, no mu_sq, one queue per flow, ESP', workers=2, sqs=2,
        traffic='ESP', order_check=True, build='build-nodoca-ppw1-o3', req_build='build-esphw', dut=PLAIN_DUT,
        req=f'--traffic esp --esp-encap hw --src-ips 1.1.1.1,1.1.1.3 --dst-ip {DST_IP}'),
    # The steering pipeline (root, hash pipe, STEER) without mu_sq: one queue per group.
    'ctl_steer': dict(
        label='Control: steering pipeline, no mu_sq, 2 cores, ESP, 2 flows', workers=2, sqs=2, traffic='ESP',
        order_check=True, probe=True, build='build-ppw1-o3', req_build='build-esphw',
        dut=APP + '--lcores 20,22 --doca-mode esp_rr --musq-group 0 --musq-groups 2 --pkts-per-wqe 1 --rxd 1024 --txd 1024 '
                  f'--rx-burst 64 --tx-burst 64 --hash-probe {FLOW_IPS[0]}+{len(FLOW_IPS)}:{DST_IP}',
        req=ESP_2FLOWS),
    # One mu_sq ring alone: one flow at the per-flow rate where MUSQ2x2 starts to reorder.
    'ctl_musq1x2': dict(
        label='Control: mu_sq 1 group x 2 lanes, 2 cores, ESP, 1 flow', workers=2, sqs=1, traffic='ESP',
        order_check=True, build='build-ppw1-o3', req_build='build-esphw',
        dut=APP + '--lcores 20,22 --doca-mode esp_rr --pkts-per-wqe 1 --rxd 1024 --txd 2048 '
                  '--devargs mu_sq_comp_n=128 --db-wqes 128',
        req=f'--traffic esp --esp-encap hw --src-ips {FLOW_IPS[0]} --dst-ip {DST_IP}'),
    # What limits two rings? Rings 1, 2 and 4 and plain SQs, each with the lane-epoch log in
    # lane-epoch/. Only a DOCA build sees the PMD's lane status, so the plain SQs run behind the
    # steering pipeline with mu_sq off: one flow per SQ, one SEND WQE per packet.
    'le_musq1x2': dict(
        label='1 ring: mu_sq 1 group x 2 lanes, --txd 8192, 2 cores, 1 flow', workers=2, sqs=1, traffic='ESP',
        order_check=True, build='build-ppw1-o3', req_build='build-esphw',
        dut=APP + LE + '--lcores 20,22 --doca-mode esp_rr --pkts-per-wqe 1 --rxd 1024 --txd 8192 '
                       '--devargs mu_sq_comp_n=128 --db-wqes 128',
        req=f'--traffic esp --esp-encap hw --src-ips {FLOW_IPS[0]} --dst-ip {DST_IP}'),
    'le_musq2x2': dict(
        label='2 rings: mu_sq 2 groups x 2 lanes, --txd 8192, 4 cores, 2 flows', workers=4, sqs=2, traffic='ESP',
        order_check=True, probe=True, build='build-ppw1-o3', req_build='build-esphw',
        dut=APP + LE + '--lcores 20,22,24,26 --doca-mode esp_rr --musq-groups 2 --pkts-per-wqe 1 --rxd 1024 --txd 8192 '
                       f'--devargs mu_sq_comp_n=128 --db-wqes 128 --hash-probe {FLOW_IPS[0]}+{len(FLOW_IPS)}:{DST_IP}',
        req=ESP_2FLOWS),
    'le_musq4x2': dict(
        label='4 rings: mu_sq 4 groups x 2 lanes, --txd 8192, 8 cores, 4 flows', workers=8, sqs=4, traffic='ESP',
        order_check=True, flows=4, build='build-ppw1-o3', req_build='build-esphw',
        dut=APP + LE + '--lcores 14,16,20,22,24,26,28,30 --doca-mode esp_rr --musq-groups 4 --pkts-per-wqe 1 --rxd 1024 '
                       f'--txd 8192 --devargs mu_sq_comp_n=128 --db-wqes 128 --hash-probe {FLOW_IPS[0]}+32:{DST_IP}',
        req=ESP_FLOWS),
    'le_plain4': dict(
        label='4 plain SQs: no mu_sq, --txd 8192, 4 cores, 4 flows', workers=4, sqs=4, traffic='ESP',
        order_check=True, flows=4, build='build-ppw1-o3', req_build='build-esphw',
        dut=APP + LE + '--lcores 20,22,24,26 --doca-mode esp_rr --musq-group 0 --musq-groups 4 --pkts-per-wqe 1 --rxd 1024 '
                       f'--txd 8192 --hash-probe {FLOW_IPS[0]}+32:{DST_IP}',
        req=ESP_FLOWS),
    # Does a larger ring, or more lanes per ring, move the two rings' limit?
    'le_musq2x2_t16k': dict(
        label='2 rings: mu_sq 2 groups x 2 lanes, --txd 16384, 4 cores, 2 flows', workers=4, sqs=2, traffic='ESP',
        order_check=True, probe=True, build='build-ppw1-o3', req_build='build-esphw',
        dut=APP + LE + '--lcores 20,22,24,26 --doca-mode esp_rr --musq-groups 2 --pkts-per-wqe 1 --rxd 1024 --txd 16384 '
                       f'--devargs mu_sq_comp_n=128 --db-wqes 128 --hash-probe {FLOW_IPS[0]}+{len(FLOW_IPS)}:{DST_IP}',
        req=ESP_2FLOWS),
    'le_musq2x4': dict(
        label='2 rings: mu_sq 2 groups x 4 lanes, --txd 16384, 8 cores, 2 flows', workers=8, sqs=2, traffic='ESP',
        order_check=True, probe=True, build='build-ppw1-o3', req_build='build-esphw',
        dut=APP + LE + '--lcores 14,16,20,22,24,26,28,30 --doca-mode esp_rr --musq-groups 2 --pkts-per-wqe 1 --rxd 1024 '
                       f'--txd 16384 --devargs mu_sq_comp_n=128 --db-wqes 128 --hash-probe {FLOW_IPS[0]}+{len(FLOW_IPS)}:{DST_IP}',
        req=ESP_2FLOWS),
    # Why does a second ring slow the first? Two rings with the traffic shared unevenly: an
    # address repeated in --src-ips puts more requester lcores, so more traffic, on that flow.
    'le_2r_1flow': dict(two_rings, label='2 rings, ring 1 idle: 1 flow, --txd 8192, 4 cores',
                        req=f'--traffic esp --esp-encap hw --src-ips {FLOW_IPS[0]} --dst-ip {DST_IP}'),
    'le_2r_71': dict(two_rings, label='2 rings, traffic 7:1, --txd 8192, 4 cores', req=uneven_flows(7, 1)),
    'le_2r_62': dict(two_rings, label='2 rings, traffic 6:2, --txd 8192, 4 cores', req=uneven_flows(3, 1)),
    'le_2r_53': dict(two_rings, label='2 rings, traffic 5:3, --txd 8192, 4 cores', req=uneven_flows(5, 3)),
    # What ring 1 costs ring 0, finely: ring 0 always offered RING0 Mpps, above its limit, ring 1 the
    # target minus RING0 (--rps-per-src: each flow its own rate).
    'ri_2x2': dict(two_rings, label=f'2 rings, ring 0 offered {RING0} Mpps, ring 1 the rest, --txd 8192, 4 cores',
                   ring0=RING0, req=f'--traffic esp --esp-encap hw --src-ips {FLOW_IPS[0]},{FLOW_IPS[1]} --dst-ip {DST_IP} '
                                    f'--rps-per-src {RING0 * 1000000},{{ring1}}'),
}
# The same with another doorbell batch: does the cost follow how long a ring waits for its slower lane?
for _db in (16, 512):
    CASES[f'ri_2x2_db{_db}'] = dict(CASES['ri_2x2'], label=f"{CASES['ri_2x2']['label']}, --db-wqes {_db}",
                                    dut=two_rings['dut'].replace('--db-wqes 128', f'--db-wqes {_db}'))
COLS = ['time', 'case', 'target_mpps', 'rep', 'tag', 'pass', 'limit', 'offered_mpps', 'delivered_mpps', 'forwarded_mpps',
        'tx_phy_mpps', 'tx_refused_pct', 'rx_lost_pct', 'nic_discard_mpps', 'rx_missed_mpps', 'cpu_avg', 'cpu_max',
        'cyc_per_pkt', 'avg_rx_burst', 'windows', 'refused_whole_run', 'cpu_per_core', 'rx_per_core_mpps', 'tx_per_core_mpps', 'refused_per_core', 'sn_reorders', 'sn_max_back',
        'sn_gap_pkts', 'spi_foreign', 'req_rx_missed', 'd50_tx_total', 'd51_rx_total', 'd51_tx_total', 'd50_rx_total',
        'link_loss_to_dut', 'link_loss_to_req', 'steady_d51_tx_mpps', 'steady_d50_rx_mpps', 'steady_d51_discard_mpps']
REQ_ROWS = {'ESP SN reorders': 'sn_reorders', 'ESP SN max back': 'sn_max_back', 'ESP SN gap pkts': 'sn_gap_pkts',
            'ESP foreign SPI': 'spi_foreign', 'RX missed': 'req_rx_missed'}


def dut_cpus(cases):
    """The main lcore and every forwarding lcore of these cases."""
    cpus = {18}
    for name in cases:
        cpus |= set(map(int, re.search(r'--lcores (\S+)', CASES[name]['dut'])[1].split(',')))
    return sorted(cpus)


def host_fix(cpus):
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
    # A long wait: a second signal kills, and the lane-epoch log is written at exit.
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
        # Other setups on these hosts (korba) put the PF into switchdev mode with a VF; then
        # the DOCA probe cannot attach it. Not ours to undo: say so and stop.
        vfs = on(host, f'cat /sys/bus/pci/devices/{PCI}/sriov_numvfs').stdout.strip()
        mode = re.search(r' mode (\w+)', on(host, f'sudo -n devlink dev eswitch show pci/{PCI}').stdout)
        if vfs not in ('', '0') or (mode and mode[1] != 'legacy'):
            out.append(f"{name}: {PCI} has {vfs} VF(s) in eswitch mode {mode[1] if mode else 'unknown'}, set up by another "
                       'test; musq-testapp needs no VFs and legacy mode. Check with whoever set it before resetting: '
                       f'echo 0 | sudo tee /sys/bus/pci/devices/{PCI}/sriov_numvfs; '
                       f'sudo devlink dev eswitch set pci/{PCI} mode legacy')
    return out


def setup_problems(cases):
    """What makes a run impossible or its numbers wrong, apart from the host setup."""
    out = []
    if socket.gethostname().split('.')[0] != DUT:
        out.append(f'run this on {DUT}')
    who = busy_hosts()
    if who:
        out.append('another instance is running: ' + who)
    for b in sorted({CASES[c]['build'] for c in cases}):
        if 'no work to do' not in on(None, f'ninja -C {REPO}/{b} -n').stdout:
            out.append(f'{b} is stale: ninja -C {b}')
    digest = f'cd {REPO} && cat src/* scripts/run.sh | md5sum'
    if on(None, digest).stdout != on(REQ, digest).stdout:
        out.append(f'{REQ} has other sources: scripts/remote_build.sh {REQ} /opt/mellanox/dpdk dpdk/pmds-26.1')
    for b in sorted({CASES[c]['req_build'] for c in cases}):
        if 'no work to do' not in on(REQ, f'ninja -C {REPO}/{b} -n').stdout:
            out.append(f'{REQ}:{b} is stale: scripts/remote_build.sh {REQ} /opt/mellanox/dpdk dpdk/pmds-26.1')
    for name in cases:
        sample = RATES[0] + CASES[name].get('ring0', 0)  # a rate the case can take
        for host, cmd in ((None, f"cd {REPO} && {dut_cmd(name, '/dev/null')}"), (REQ, req_cmd(name, sample))):
            r = on(host, f'{cmd} --dry-run')
            if r.returncode:
                out.append(f"{name}: {host or DUT} refuses the command: {r.stderr.strip() or r.stdout.strip()}")
    return out


def dut_cmd(name, csv_path, le=os.devnull):
    return CASES[name]['dut'].format(csv=csv_path, le=le)


def req_cmd(name, target, ips=PROBE_IPS):
    ring1 = round((target - CASES[name].get('ring0', 0)) * 1e6)
    return f"{REQ_APP}{CASES[name]['req'].format(ips=ips, ring1=ring1)} --rps {round(target * 1e6 / len(REQ_LCORES))}"


def refused_whole_run(csv_path):
    """TX refusals over the whole run, start-up included: the rates below leave those out,
    and one refusal is enough to break a mu_sq flow's order for good."""
    total = defaultdict(int)
    with open(csv_path) as f:
        for x in csv.reader(f):
            if len(x) == 11 and x[4] == '1' and x[5] == 'core' and x[7] == 'tx_drops':
                total[x[6]] = int(x[8])
    return sum(total.values())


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
    lcores = sorted({i for w in win for s, i in win[w] if s == 'core'})
    offered, rx, tx = (get('summary', 'port0', k) for k in ('offered_pps', 'rx_pps', 'tx_pps'))
    refused = sum(get('core', c, 'tx_drops') for c in lcores)
    busy, cyc = [], []
    pkts = bursts = 0
    for c in lcores:
        u, a, n = get('core', c, 'cycles_used'), get('core', c, 'cycles_wasted'), get('core', c, 'rx_packets')
        busy.append(100 * u / (u + a) if u + a else 0)
        cyc.append(u / n if n else 0)
        pkts += n
        bursts += get('core', c, 'rx_bursts')
    return dict(offered_mpps=offered / T / 1e6, delivered_mpps=rx / T / 1e6, forwarded_mpps=tx / T / 1e6,
                tx_phy_mpps=get('xstat', 'port0', 'tx_phy_packets') / T / 1e6, refused=refused / rx if rx else 1,
                lost=max(0, offered - rx) / offered if offered else 1,
                nic_discard_mpps=get('summary', 'port0', 'nic_discards') / T / 1e6,
                rx_missed_mpps=get('port', 'port0', 'rx_missed') / T / 1e6, cpu_avg=sum(busy) / len(busy),
                cpu_max=max(busy), cyc_per_pkt=sum(cyc) / len(cyc), avg_rx_burst=pkts / bursts if bursts else 0,
                windows=len(plat), refused_whole_run=refused_whole_run(csv_path),
                cpu_per_core='/'.join(f'{b:.1f}' for b in busy),
                rx_per_core_mpps='/'.join(f"{get('core', c, 'rx_packets') / T / 1e6:.2f}" for c in lcores),
                tx_per_core_mpps='/'.join(f"{get('core', c, 'tx_packets') / T / 1e6:.2f}" for c in lcores),
                refused_per_core='/'.join(str(get('core', c, 'tx_drops')) for c in lcores))


def parse_requester(log_path):
    """The requester's final tables: order check per lcore (summed) and its NIC's RX missed."""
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


def pick_flows(log_path, groups):
    """One address per group, from the responder's hash probe."""
    first = {}
    for ip, g in re.findall(r'hash probe: (\S+) -> \S+ lands in group (\d+)', open(log_path, errors='replace').read()):
        first.setdefault(int(g), ip)
    if len(first) != groups:
        raise RuntimeError(f'the probe found flows for {len(first)} of {groups} groups, see {log_path}')
    return ','.join(first[g] for g in range(groups))


def log(msg):
    line = time.strftime('%H:%M:%S ') + msg
    print(line, flush=True)
    with open(os.path.join(ROOT, 'sweep.log'), 'a') as f:
        f.write(line + '\n')


class StartFailed(RuntimeError):
    """The DUT exited during the DOCA pipeline install (seen once: one of the hash pipe's entry
    completions arrived after the SDK's single 10 ms wait); the run is tried again."""


def run_one(name, target, rep):
    c = CASES[name]
    tag = f'{name}_r{target:g}_{rep}'
    dlog, qlog, ccsv = (os.path.join(RAW, f'{p}_{tag}.{e}') for p, e in (('dut', 'log'), ('req', 'log'), ('dut', 'csv')))
    le = os.path.join(LANE_EPOCH, f'lane_{tag}.csv')
    sh(f'sudo -n rm -f {ccsv} {le}')
    who = busy_hosts()
    if who:
        raise RuntimeError('another instance is running, not starting: ' + who)
    with open(dlog, 'w') as f:
        dut = subprocess.Popen(dut_cmd(name, ccsv, le), shell=True, cwd=REPO, stdin=subprocess.DEVNULL, stdout=f,
                               stderr=subprocess.STDOUT)
    try:
        t = time.time()
        while open(dlog, errors='replace').read().count('entering main loop') < c['workers']:
            if dut.poll() is not None or time.time() - t > 60:
                if dut.poll() is not None and 'DOCA pipeline init failed' in open(dlog, errors='replace').read():
                    keep = dlog[:-4] + f'.fail{time.strftime("%H%M%S")}.log'
                    os.replace(dlog, keep)
                    raise StartFailed(f'{tag}: DOCA pipeline init failed, see {keep}')
                raise RuntimeError(f'{tag}: DUT not ready, see {dlog}')
            time.sleep(0.1)
        if c.get('probe'):
            check_flows_hash_apart(dlog)
        ips = pick_flows(dlog, c['flows']) if c.get('flows') else PROBE_IPS
        time.sleep(1)
        s0_dut, s0_req = eth_both()
        with open(qlog, 'w') as f:
            req = subprocess.Popen(['ssh', '-o', 'BatchMode=yes', REQ, req_cmd(name, target, ips)],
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
    if req_rc:
        raise RuntimeError(f'{tag}: requester exited {req_rc}, see {qlog}')
    if '{le}' in c['dut'] and not os.path.exists(le):
        raise RuntimeError(f'{tag}: no lane-epoch log, see {dlog}')
    r = parse_app(ccsv)
    q = parse_requester(qlog)
    if c['order_check'] and 'sn_reorders' not in q:
        raise RuntimeError(f'{tag}: the requester reported no ESP SN check, see {qlog}')
    fails = []
    if r['refused'] > 1e-4:
        fails.append('TX')
    if r['lost'] > 1e-4:
        fails.append('RX')
    if r['offered_mpps'] < 0.98 * target:
        fails.append('GEN')
    if c['order_check'] and q['sn_reorders']:
        fails.append('ORDER')
    d = lambda s0, s1, k: s1[k] - s0[k]  # noqa: E731
    dt_d, dt_q = b_dut['t'] - a_dut['t'], b_req['t'] - a_req['t']
    row = dict(time=time.strftime('%F %T'), case=name, target_mpps=target, rep=rep, tag=tag, windows=r['windows'],
               limit='+'.join(fails), tx_refused_pct=100 * r['refused'], rx_lost_pct=100 * r['lost'],
               d50_tx_total=d(s0_req, s1_req, 'tx_packets_phy'), d51_rx_total=d(s0_dut, s1_dut, 'rx_packets_phy'),
               d51_tx_total=d(s0_dut, s1_dut, 'tx_packets_phy'), d50_rx_total=d(s0_req, s1_req, 'rx_packets_phy'),
               steady_d51_tx_mpps=d(a_dut, b_dut, 'tx_packets_phy') / dt_d / 1e6,
               steady_d50_rx_mpps=d(a_req, b_req, 'rx_packets_phy') / dt_q / 1e6,
               steady_d51_discard_mpps=(d(a_dut, b_dut, 'rx_prio0_buf_discard') + d(a_dut, b_dut, 'rx_discards_phy')) / dt_d / 1e6,
               **{k: r[k] for k in ('offered_mpps', 'delivered_mpps', 'forwarded_mpps', 'tx_phy_mpps', 'nic_discard_mpps',
                                    'rx_missed_mpps', 'cpu_avg', 'cpu_max', 'cyc_per_pkt', 'avg_rx_burst',
                                    'refused_whole_run', 'cpu_per_core', 'rx_per_core_mpps', 'tx_per_core_mpps', 'refused_per_core')},
               **q)
    row['pass'] = not fails
    row['link_loss_to_dut'] = row['d50_tx_total'] - row['d51_rx_total']
    row['link_loss_to_req'] = row['d51_tx_total'] - row['d50_rx_total']
    new = not os.path.exists(RUNS)
    with open(RUNS, 'a', newline='') as f:
        w = csv.DictWriter(f, COLS)
        if new:
            w.writeheader()
        w.writerow({k: round(v, 4) if isinstance(v, float) else v for k, v in row.items()})
    order = f" reorders {q['sn_reorders']} gaps {q['sn_gap_pkts']}" if c['order_check'] else ''
    order = f" refused(run) {r['refused_whole_run']}{order}"
    log(f"{name:8s} {target:5.1f} -> {'PASS' if not fails else 'FAIL ' + row['limit']:12s} off {r['offered_mpps']:6.2f} "
        f"fwd {r['forwarded_mpps']:6.2f} wire {r['tx_phy_mpps']:6.2f} refused {100 * r['refused']:7.3f}% "
        f"rxlost {100 * r['lost']:7.3f}% cpu {r['cpu_avg']:5.1f} cyc {r['cyc_per_pkt']:5.0f} "
        f"cpu/core {r['cpu_per_core']} rx/core {r['rx_per_core_mpps']} tx/core {r['tx_per_core_mpps']} reqmiss {q.get('req_rx_missed', 0)}{order}")


def report():
    return subprocess.run([sys.executable, os.path.join(HERE, 'build_xlsx.py')]).returncode


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    names = [c for c in CASES if c != 'rss2_w32']
    ap.add_argument('--cases', default=','.join(LAYOUTS), help='comma separated, from: ' + ','.join(names))
    ap.add_argument('--rss-pkts-per-wqe', type=int, choices=(1, 32), default=1,
                    help='RSS2: 1 packet per WQE (default) or 32, multi-packet WQEs')
    ap.add_argument('--rates', default=','.join(map(str, RATES)), help='offered rates, Mpps')
    ap.add_argument('--reps', type=int, default=1, help='runs per rate; reps already in runs.csv are skipped')
    ap.add_argument('--dry-run', action='store_true', help='run the checks and print the commands, no traffic')
    ap.add_argument('--report', action='store_true', help='only rebuild the workbook from runs.csv')
    ap.add_argument('--skip-host-check', action='store_true', help='run although the host setup looks lost')
    a = ap.parse_args()
    if a.report:
        return report()
    cases = a.cases.split(',')
    unknown = [c for c in cases if c not in names]
    if unknown:
        ap.error(f"unknown case(s) {','.join(unknown)}")
    if a.rss_pkts_per_wqe == 32:
        cases = ['rss2_w32' if c == 'rss2' else c for c in cases]
    rates = [float(x) for x in a.rates.split(',')]
    problems = setup_problems(cases)
    host = host_problems(None, DUT, dut_cpus(cases), True) + host_problems(REQ, REQ, [0] + REQ_LCORES, False)
    for p in problems + host:
        print('problem: ' + p)
    if host:
        print(host_fix(dut_cpus(cases)))
    if a.dry_run:
        for name in cases:
            print(f"\n{CASES[name]['label']}\n  {DUT}: {dut_cmd(name, '<raw>/dut_<tag>.csv', '<lane-epoch>/lane_<tag>.csv')}")
            print(f"  {REQ}: {req_cmd(name, rates[0])}")
        print(f"\n{len(rates)} rates x {len(cases)} layouts x {a.reps} rep(s), about 25 s per run")
        return 1 if problems or host else 0
    if problems or (host and not a.skip_host_check):
        return 1
    os.makedirs(RAW, exist_ok=True)
    os.makedirs(LANE_EPOCH, exist_ok=True)
    done = set()
    if os.path.exists(RUNS):
        with open(RUNS) as f:
            done = {(r['case'], float(r['target_mpps']), int(r['rep'])) for r in csv.DictReader(f)}
    rc = 0
    try:
        # Layouts in turn at each rate, so slow drift of the hosts falls on both.
        for target in rates:
            for name in cases:
                for rep in range(1, a.reps + 1):
                    if (name, target, rep) not in done:
                        for attempt in range(3):
                            try:
                                run_one(name, target, rep)
                                break
                            except StartFailed as e:
                                if attempt == 2:
                                    raise
                                log(f'retry: {e}')
                                time.sleep(5)
                        time.sleep(2)
    except RuntimeError as e:
        log(f'ABORT: {e}')
        rc = 1
    if os.path.exists(RUNS):
        rc = report() or rc
    log('done' if not rc else 'stopped')
    return rc


if __name__ == '__main__':
    sys.exit(main())
