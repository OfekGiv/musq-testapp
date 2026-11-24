#!/usr/bin/env python3
"""Which RX losses of a campaign fall on the machine-check poll's grid?

The kernel's machine-check poll timer (check_interval 300 s) fires every 327.68 s on a HZ=1000 kernel, on every
CPU at the same instant, counted from about 7 s after boot. This lists every 1 s window of every run in a
campaign's raw/ directory that missed packets at RX, with its distance from the grid, and every grid point that
fell inside a run.

  comb.py <campaign raw dir> [boot time 'YYYY-MM-DD HH:MM:SS' (uptime -s on the DUT), default: this boot]
"""
import collections
import csv
import glob
import os
import subprocess
import sys
import time

P = 327.68      # the 300 s timer on the timer wheel's 32.768 s level
LEAD = 7.0      # the first poll after boot (measured: grid points at boot + 7.0 s + n * P, within 1 s)

raw = sys.argv[1]
boot_s = sys.argv[2] if len(sys.argv) > 2 else subprocess.check_output(['uptime', '-s']).decode().strip()
T0 = time.mktime(time.strptime(boot_s, '%Y-%m-%d %H:%M:%S')) + LEAD
runs = []
for f in sorted(glob.glob(os.path.join(raw, 'dut_*.csv'))):
    tag = os.path.basename(f)[4:-4]
    win, ts = collections.defaultdict(dict), {}
    for x in csv.reader(open(f)):
        if len(x) != 11 or x[4] != '0':
            continue
        w = int(x[1])
        ts[w] = int(x[0])
        if x[5] in ('summary', 'port') or x[7] == 'tx_drops':
            win[w][(x[5], x[6], x[7])] = int(x[9])
    act = [w for w in sorted(win) if win[w].get(('summary', 'port0', 'offered_pps'), 0) > 1000]
    if act:
        runs.append((tag, ts[act[0]] - 1, ts[act[-1]], win, ts, act))
print('window end  run                           second  RX missed   TX refused  from the grid (s)')
for tag, a, b, win, ts, act in runs:
    for w in act:
        m = win[w].get(('port', 'port0', 'rx_missed'), 0)
        if m:
            drops = sum(v for (s, _, k), v in win[w].items() if s == 'core' and k == 'tx_drops')
            ph = (ts[w] - T0) % P
            ph = ph if ph < P / 2 else ph - P
            print(f"{time.strftime('%H:%M:%S', time.localtime(ts[w]))}    {tag:28s}  {w - act[0]:5d}  {m:9d}  {drops:11d}  "
                  f"{ph:+7.1f}{'   <- on the grid' if -1.5 <= ph <= 1.5 else ''}")
print('\ngrid points inside a run:')
k = int((min(r[1] for r in runs) - T0) // P)
while T0 + k * P <= max(r[2] for r in runs):
    t = T0 + k * P
    for tag, a, b, win, ts, act in runs:
        if a + 1.5 <= t <= b - 0.5:
            near = [w for w in act if ts[w] - 2 <= t <= ts[w] + 1]
            m = sum(win[w].get(('port', 'port0', 'rx_missed'), 0) for w in near)
            off = max(win[w].get(('summary', 'port0', 'offered_pps'), 0) for w in near) / 1e6 if near else 0
            print(f"{time.strftime('%H:%M:%S', time.localtime(t))}  {tag:28s} offered {off:5.1f} M/s  RX missed {m}")
    k += 1
