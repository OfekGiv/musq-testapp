#!/usr/bin/env python3
"""Phase 0 smoke: the DUT NIC decrypts the requester's ESP and strips it after the SN steering.

The requester's NIC encrypts every packet with one SA (--esp-encap hw --esp-sa port, SN in wire
order over all its lcores). The DUT's DOCA pipeline (prom-dpdk doca_pipelines_esp_decap.cpp,
--esp-decap nic) copies the SN steer bits, decrypts, checks the syndrome and removes the ESP
layer, then steers (esp_rr: SN round robin over the lanes; esp_rss: RSS on the inner 5-tuple).

The proof that the app sees the original packet: --work header finds the request header only in
a plain UDP packet (with ESP left on, the payload is ciphertext and the magic never matches); it
flips the magic, so the requester matches every response ("Resp matched" == "Req sent"). The DOCA
counters at shutdown give esp_decap_root (ESP packets in) and esp_decap_ok (good syndrome).

  phase0.py [--rate 1] [--cases musq,swsq,rss] [--fw-reset]
"""
import argparse
import importlib.util
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RAW = os.path.join(ROOT, 'raw')
REPO = '/homes/ofekdg/musq-testapp'
STRIDE = os.path.join(REPO, 'docs/results/swsq-stride-2026-11-06/harness/campaign.py')
spec = importlib.util.spec_from_file_location('campaign', STRIDE)
C = importlib.util.module_from_spec(spec)
sys.argv, _argv = [sys.argv[0]], sys.argv
spec.loader.exec_module(C)
sys.argv = _argv

APP = 'scripts/run.sh --stats-interval 1 --stats-csv {csv} --main-lcore 18 '
DUT = {
    'musq': '--lcores 20,22 --doca-mode esp_rr --pkts-per-wqe 1 --rxd 1024 --txd 8192 --devargs mu_sq_comp_n=128',
    'swsq': '--lcores 20,22 --doca-mode esp_rr --sw-sq 2 --sw-sq-stride --pkts-per-wqe 1 --rxd 1024 --txd 8192 '
            '--devargs mu_sq_comp_n=128',
    'rss': '--lcores 20,22 --doca-mode esp_rss --musq-group 0 --pkts-per-wqe 1 --rxd 1024 --txd 8192',
    'rss8': '--lcores 14,16,20,22,24,26,28,30 --doca-mode esp_rss --musq-group 0 --pkts-per-wqe 1 --rxd 1024 '
            '--txd 8192',
}
COMMON = ' --esp-decap nic --work header --tx-mode immediate'
# --ceiling: the plain forwarding wall with and without the NIC decap (0 ns work, accumulate)
CEIL = ' --work fixed:0'
REQ = (f'cd {REPO} && scripts/run.sh --role requester --lcores {{lcores}} --doca-mode none --musq-group 0 '
       '--traffic esp --esp-encap hw --esp-sa port --frame-size 128 --warmup 1 --duration 5 '
       '--service-time fixed:0 --rxd 8192 --rx-burst 512 --tx-burst 512 --rps {rps}')


def log(msg):
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with open(os.path.join(ROOT, 'phase0.log'), 'a') as f:
        f.write(line + '\n')


def counters(text):
    """The DOCA pipeline's counters as logged at shutdown: label -> packets."""
    return {k: int(v) for k, v in re.findall(r'shutdown \[(\w+)\]: pkts=(\d+)', text)}


def req_rows(text):
    out = {}
    for name in ('Req sent', 'Resp matched', 'Resp unmatched', 'Non-response RX'):
        rows = [ln for ln in text.splitlines() if '|' in ln and ln.split('|')[0].strip() == name]
        if rows:
            cells = [c.strip() for c in rows[-1].split('|')][1:]
            out[name] = sum(int(re.match(r'[\d,]+', c).group().replace(',', '')) for c in cells
                            if re.match(r'[\d,]+', c))
    return out


def run(case, rate, decap=True, ceiling=False):
    tag = f"p0{'c' if ceiling else ''}_{case}{'' if decap else '_nodecap'}_r{rate:g}"
    dlog, qlog, csv = (os.path.join(RAW, f'{p}_{tag}.{e}') for p, e in (('dut', 'log'), ('req', 'log'), ('dut', 'csv')))
    who = C.busy_hosts()
    if who:
        raise SystemExit('another instance is running, not starting: ' + who)
    C.sqn_guard({'G': 1})
    if not C.fw_healthy():
        raise SystemExit('the NIC firmware is in error')
    if ceiling:
        cmd = APP.format(csv=csv) + DUT[case] + CEIL + (' --esp-decap nic' if decap else '')
    else:
        cmd = APP.format(csv=csv) + DUT[case] + COMMON
    log(f'{case}: DUT {cmd}')
    with open(dlog, 'w') as f:
        dut = subprocess.Popen(cmd, shell=True, cwd=REPO, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
    try:
        t = time.time()
        while open(dlog, errors='replace').read().count('entering main loop') < (8 if case == 'rss8' else 2):
            if dut.poll() is not None or time.time() - t > 120:
                log(f'{case}: DUT not ready, tail of {dlog}:')
                print(''.join(open(dlog, errors='replace').readlines()[-25:]))
                return None
            time.sleep(0.2)
        C.note_sqns(dlog)
        time.sleep(1)
        s0 = C.eth()
        lcores = '2,4,6,8,10,12,14,16' if ceiling else '2,4,6,8'
        rps = round(rate * 1e6 / len(lcores.split(',')))
        with open(qlog, 'w') as f:
            rc = subprocess.run(['ssh', '-o', 'BatchMode=yes', C.REQ, REQ.format(rps=rps, lcores=lcores)],
                                stdin=subprocess.DEVNULL,
                                stdout=f, stderr=subprocess.STDOUT).returncode
        time.sleep(1.5)
        s1 = C.eth()
    finally:
        C.stop(dut)
    text = open(dlog, errors='replace').read()
    q = req_rows(open(qlog, errors='replace').read())
    fin = C.final_totals(csv) if os.path.exists(csv) else {}
    per_core = '/'.join(str(fin['core'][i].get('rx_packets', 0)) for i in fin.get('ids', []))
    cnt = counters(text)
    if ceiling:
        r = C.parse_app(csv)
        bad = cnt.get('esp_decap_root', 0) - cnt.get('esp_decap_ok', 0)
        log(f"ceiling {case} decap {'nic' if decap else 'none'} {rate:g} Mpps: offered {r['offered_mpps']:.2f} "
            f"fwd {r['forwarded_mpps']:.2f} rxlost {100 * r['lost']:.3f}% refused {100 * r['refused']:.3f}% "
            f"cpu {r['cpu_avg']:.1f} cyc {r['cyc_per_pkt']:.0f} | whole run: rxlost {r['rx_lost_whole_run']} "
            f"refused {r['refused_whole_run']} stranded {r['stranded']} | NIC d51 rx "
            f"{s1['rx_packets_phy'] - s0['rx_packets_phy']} tx {s1['tx_packets_phy'] - s0['tx_packets_phy']} "
            f"discard {s1['rx_out_of_buffer'] - s0['rx_out_of_buffer'] + s1['rx_discards_phy'] - s0['rx_discards_phy']} "
            f"| bad syndrome {bad}")
        return r
    ok = (rc == 0 and q.get('Req sent') and abs(q.get('Resp matched', 0) - q['Req sent']) <= 8)
    log(f"{case} {rate:g} Mpps: requester rc {rc} sent {q.get('Req sent')} matched {q.get('Resp matched')} "
        f"unmatched {q.get('Resp unmatched')} non-resp {q.get('Non-response RX')} | DUT rx/core {per_core} "
        f"stranded {fin.get('stranded')} | NIC d51 rx {s1['rx_packets_phy'] - s0['rx_packets_phy']} "
        f"tx {s1['tx_packets_phy'] - s0['tx_packets_phy']} | DOCA {cnt} -> {'OK' if ok else 'CHECK'}")
    for ln in text.splitlines():
        if re.search(r'esp decap|esp_rss|pipeline ready|DOCA.*(fail|error)', ln):
            log(f'  dut: {ln.strip()[:200]}')
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--rate', type=float, default=1.0)
    ap.add_argument('--cases', default='musq,swsq,rss')
    ap.add_argument('--fw-reset', action='store_true')
    ap.add_argument('--ceiling', default='', help='rates (Mpps, comma separated) for the decap on/off wall')
    a = ap.parse_args()
    os.makedirs(RAW, exist_ok=True)
    C.sqn['reset'] = a.fw_reset
    C.init_sqns()
    log(f"phase0 start: SQN max {C.sqn['max'] and hex(C.sqn['max'])}, cases {a.cases}, {a.rate:g} Mpps")
    if a.ceiling:
        for rate in (float(x) for x in a.ceiling.split(',')):
            for case in a.cases.split(','):
                for decap in ((False, True) if not case.startswith('rss') else (True,)):
                    run(case, rate, decap=decap, ceiling=True)
        return
    for case in a.cases.split(','):
        run(case, a.rate)


if __name__ == '__main__':
    main()
