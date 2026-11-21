import csv, sys
sys.path.insert(0, '/homes/ofekdg/musq-testapp/docs/results/nf-transit-2026-11-05/harness')
import sweep as S
S.RAW = S.ROOT = '/tmp/claude-54657/-homes-ofekdg-musq-testapp/75105061-3aea-47af-9471-fb8c44f4fe4a/scratchpad/reord'
S.CASES['rss2o']['dut'] = S.CASES['rss2o']['dut'].replace('{nf_args}', '--reply-src 2.2.2.2 --rx-sn-check {nf_args}')
S.CASES['rss2o']['order'] = 'report'
S.sqn['reset'] = True
S.init_sqns()
def dut_sn(tag):
    tot = {}
    for x in csv.reader(open(f'{S.RAW}/dut_{tag}.csv')):
        if len(x) == 11 and x[4] == '1' and x[5] == 'core' and x[7] in ('rx_sn_reorder', 'rx_packets'):
            tot.setdefault(x[6], {})[x[7]] = int(x[8])
    return tot
for rate in (20.0, 40.0):
    tag = f'rss2_arrival_r{rate:g}'
    row = S.attempt(lambda: S.run_one('rss2o', 'none', rate, 'exp', tag))
    print(f"RESULT rss2o {rate}: {row['limit'] or 'pass'} rx/core {row['rx_per_core_mpps']} requester reorders {row['sn_reorders']} "
          f"({row['sn_reorder_pct']:.4f}%) | DUT arrival {dut_sn(tag)}", flush=True)
