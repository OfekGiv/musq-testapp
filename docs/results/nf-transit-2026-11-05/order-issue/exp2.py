import csv, sys
sys.path.insert(0, '/homes/ofekdg/musq-testapp/docs/results/nf-transit-2026-11-05/harness')
import sweep as S
S.RAW = S.ROOT = '/tmp/claude-54657/-homes-ofekdg-musq-testapp/75105061-3aea-47af-9471-fb8c44f4fe4a/scratchpad/reord'
REPO = S.REPO
S.CASES['rss2o']['dut'] = S.CASES['rss2o']['dut'].replace('--rss-hash src ', '--rss-hash src --rx-sn-check ')
def req(lcores, extra):
    return (f"cd {REPO} && scripts/run.sh --role requester --lcores {lcores} --doca-mode none --musq-group 0 --rxd 8192 "
            f"--rx-burst 512 --tx-burst 512 --frame-size {{frame}} --warmup 1 --duration 7 --traffic esp --esp-encap hw "
            f"--src-ips 1.1.1.1,1.1.1.2 --dst-ip 2.2.2.2 {extra}")
def dut_sn(tag):
    tot = {}
    for x in csv.reader(open(f'{S.RAW}/dut_{tag}.csv')):
        if len(x) == 11 and x[4] == '1' and x[5] == 'core' and x[7] in ('rx_sn_reorder', 'rx_sn_checked'):
            tot[(x[6], x[7])] = int(x[8])
    return tot
S.init_sqns()
exps = [
    ('f1_fixed_dst', req('2,4,6,8,10,12,14,16', '--rps 625000')),
    ('f2_8lc_pop1M', req('2,4,6,8,10,12,14,16', '--dst-pop 1048576 --dst-seed 1 --dst-zipf 0.99 --rps 625000')),
    ('f3_2lc_pop1M', req('2,4', '--dst-pop 1048576 --dst-seed 1 --dst-zipf 0.99 --rps 2500000')),
]
for tag, r in exps:
    row = S.run_one('rss2o', 'none', 5.0, 'exp', tag, r)
    print(f"RESULT {tag}: requester reorders {row['sn_reorders']} ({row['sn_reorder_pct']:.3f}%) | DUT on arrival {dut_sn(tag)}", flush=True)
