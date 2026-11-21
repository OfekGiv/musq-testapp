#!/usr/bin/env python3
"""Phase 1: the PMD's slot skip (rte_pmd_mlx5_tx_skip) keeps the lanes in step when the app drops.

The DUT drops every K-th packet each lcore receives (--test-drop-every K), as an NF that drops
would. With --skip-holes on each drop becomes an empty (NOP) slot at its place in the lane's
sequence; with off it is just dropped, and the lanes fall out of step (finding 35). ESP is left
on the packets here (no decap) so that the requester's ESP SN check sees the order: one SA over
all requester lcores (--esp-sa port), SN in wire order, each lcore checking that the SNs it gets
back increase (gaps, i.e. the drops, are not reorders).

  phase1.py [--every 1000] [--rates 5,20] [--cases musq,swsq]
"""
import argparse
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import phase0 as P  # noqa: E402

C = P.C
DUT = {
    'musq': '--lcores 20,22 --doca-mode esp_rr --pkts-per-wqe 1 --rxd 1024 --txd 8192 --devargs mu_sq_comp_n=128',
    'swsq': '--lcores 20,22 --doca-mode esp_rr --sw-sq 2 --sw-sq-stride --pkts-per-wqe 1 --rxd 1024 --txd 8192 '
            '--devargs mu_sq_comp_n=128',
}
REQ = (f'cd {P.REPO} && scripts/run.sh --role requester --lcores 2,4,6,8,10,12,14,16 --doca-mode none --musq-group 0 '
       '--traffic esp --esp-encap hw --esp-sa port --frame-size 128 --warmup 1 --duration 5 --rxd 8192 '
       '--rx-burst 512 --tx-burst 512 --rps {rps}')


def run(case, rate, every, skip, lane=0):
    tag = f"p1_{case}_k{every}_l{lane}_{'skip' if skip else 'noskip'}_r{rate:g}"
    dlog, qlog, csv = (os.path.join(P.RAW, f'{p}_{tag}.{e}') for p, e in (('dut', 'log'), ('req', 'log'), ('dut', 'csv')))
    who = C.busy_hosts()
    if who:
        raise SystemExit('another instance is running, not starting: ' + who)
    C.sqn_guard({'G': 1})
    if not C.fw_healthy():
        raise SystemExit('the NIC firmware is in error')
    cmd = (P.APP.format(csv=csv) + DUT[case] + f" --work fixed:0 --test-drop-every {every} "
           f"--skip-holes {'on' if skip else 'off'} --test-drop-lane {lane}")
    with open(dlog, 'w') as f:
        dut = subprocess.Popen(cmd, shell=True, cwd=P.REPO, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
    try:
        t = time.time()
        while open(dlog, errors='replace').read().count('entering main loop') < 2:
            if dut.poll() is not None or time.time() - t > 120:
                P.log(f'{tag}: DUT not ready, tail of {dlog}:')
                print(''.join(open(dlog, errors='replace').readlines()[-25:]))
                return None
            time.sleep(0.2)
        C.note_sqns(dlog)
        time.sleep(1)
        s0 = C.eth()
        with open(qlog, 'w') as f:
            rc = subprocess.run(['ssh', '-o', 'BatchMode=yes', C.REQ, REQ.format(rps=round(rate * 1e6 / 8))],
                                stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT).returncode
        time.sleep(1.5)
        s1 = C.eth()
    finally:
        C.stop(dut)
    q = C.parse_requester(qlog)
    fin = C.final_totals(csv)
    tot = lambda k: sum(fin['core'][i].get(k, 0) for i in fin['ids'])  # noqa: E731
    d51_rx = s1['rx_packets_phy'] - s0['rx_packets_phy']
    d50_rx = s1['rx_packets_phy'] - s0['rx_packets_phy']
    P.log(f"{tag}: rc {rc} | DUT rx {tot('rx_packets')} tx {tot('tx_packets')} app drops {tot('app_drops')} "
          f"skipped {tot('tx_skips')} not skipped {tot('skip_fail')} refused {tot('tx_drops')} stranded "
          f"{fin['stranded']} | NIC rx {d51_rx} tx {s1['tx_packets_phy'] - s0['tx_packets_phy']} | requester ESP SN "
          f"reorders {q.get('sn_reorders', 0)} max back {q.get('sn_max_back', 0)} gap pkts {q.get('sn_gap_pkts', 0)}")
    del d50_rx
    return q


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--every', type=int, default=1000)
    ap.add_argument('--rates', default='5,20')
    ap.add_argument('--cases', default='musq,swsq')
    ap.add_argument('--fw-reset', action='store_true')
    a = ap.parse_args()
    os.makedirs(P.RAW, exist_ok=True)
    C.sqn['reset'] = a.fw_reset
    C.init_sqns()
    P.log(f"phase1 start: SQN max {C.sqn['max'] and hex(C.sqn['max'])}, every {a.every}, rates {a.rates}")
    for rate in (float(x) for x in a.rates.split(',')):
        for case in a.cases.split(','):
            for skip in (True, False):
                run(case, rate, a.every, skip)


if __name__ == '__main__':
    main()
