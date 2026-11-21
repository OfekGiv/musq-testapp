import csv, sys
sys.path.insert(0, '/homes/ofekdg/musq-testapp/docs/results/nf-transit-2026-11-05/harness')
import sweep as S
S.RAW = S.ROOT = '/tmp/claude-54657/-homes-ofekdg-musq-testapp/75105061-3aea-47af-9471-fb8c44f4fe4a/scratchpad/reord'
REPO = S.REPO
S.CASES['musq2x2']['dut'] = S.CASES['musq2x2']['dut'].replace('{nf_args}', '--reply-src 2.2.2.2 --rx-sn-check {nf_args}')
S.CASES['musq2x2']['order'] = 'report'
S.sqn['reset'] = True
S.init_sqns()
def req(srcs, extra):
    return (f"cd {REPO} && scripts/run.sh --role requester --lcores 2,4,6,8,10,12,14,16 --doca-mode none --musq-group 0 --rxd 8192 "
            f"--rx-burst 512 --tx-burst 512 --frame-size {{frame}} --warmup 1 --duration 7 --traffic esp --esp-encap hw "
            f"--src-ips {srcs} --dst-ip 2.2.2.2 {extra} --rps {{rps}}")
def dut_sn(tag):
    tot = {}
    for x in csv.reader(open(f'{S.RAW}/dut_{tag}.csv')):
        if len(x) == 11 and x[4] == '1' and x[5] == 'core' and x[7] in ('rx_sn_reorder', 'rx_packets'):
            tot.setdefault(x[6], {})[x[7]] = int(x[8])
    return tot
for tag, srcs, extra, rate in (('one_sa_pop', '1.1.1.1', '--dst-pop 1048576 --dst-seed 1 --dst-zipf 0.99', 20.0),
                               ('two_sa_pop', '1.1.1.1,1.1.1.2', '--dst-pop 1048576 --dst-seed 1 --dst-zipf 0.99', 40.0),
                               ('two_sa_fixed', '1.1.1.1,1.1.1.2', '', 40.0)):
    row = S.attempt(lambda: S.run_one('musq2x2', 'none', rate, 'exp', f'gh_{tag}', req(srcs, extra)))
    print(f"RESULT {tag} {rate}: rx/core {row['rx_per_core_mpps']} requester reorders {row['sn_reorders']} ({row['sn_reorder_pct']:.4f}%) "
          f"| DUT per lane: {dut_sn(f'gh_{tag}')}", flush=True)
