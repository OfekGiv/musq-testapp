#!/usr/bin/env python3
"""Build the debug objects annotate_attr.py reads: the PMD's three send-path files compiled with their own commands
from the o3sn build directory plus -g, into the directory given (nothing is installed, the build directory is not
written to). Usage: annotate_dbg.py <output directory>"""
import json, os, shlex, subprocess, sys
BUILD = '/homes/ofekdg/dpdk-eval/build-prom-o3sn-ppw1'
out_dir = os.path.abspath(sys.argv[1]); os.makedirs(out_dir, exist_ok=True)
for e in json.load(open(BUILD + '/compile_commands.json')):
    n = os.path.basename(e['file'])
    if n in ('mlx5_tx.c', 'mlx5_tx_empw.c', 'mlx5_tx_nompw.c') and '/net/mlx5/' in e['file']:
        a, cmd, skip = shlex.split(e['command']), [], 0
        for x in a:
            if skip: skip -= 1; continue
            if x == '-MD': continue
            if x in ('-MQ', '-MF', '-o'): skip = 1; continue
            cmd.append(x)
        cmd[1:1] = ['-g', '-w']
        cmd += ['-o', f'{out_dir}/{n}.o']
        r = subprocess.run(cmd, cwd=BUILD, capture_output=True, text=True)
        print(n, 'ok' if r.returncode == 0 else r.stderr[-400:])
