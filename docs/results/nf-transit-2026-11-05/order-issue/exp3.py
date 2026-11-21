import sys
sys.path.insert(0, '/homes/ofekdg/musq-testapp/docs/results/nf-transit-2026-11-05/harness')
import sweep as S
S.RAW = S.ROOT = '/tmp/claude-54657/-homes-ofekdg-musq-testapp/75105061-3aea-47af-9471-fb8c44f4fe4a/scratchpad/reord'
for c in ('musq2x2', 'rss2o'):
    S.CASES[c]['dut'] = S.CASES[c]['dut'].replace('{nf_args}', '--reply-src 2.2.2.2 {nf_args}')
    S.CASES[c]['order'] = 'report'
S.sqn['reset'] = True
S.init_sqns()
for case, nf, rate in (('musq2x2', 'nat', 40.0), ('rss2o', 'nat', 22.0), ('musq2x2', 'none', 70.0)):
    row = S.attempt(lambda: S.run_one(case, nf, rate, 'exp', f'reply_{case}_{nf}_r{rate:g}'))
    print(f"RESULT {case} {nf} {rate}: pass-loss {not (set(row['limit'].split('+')) & {'TX','RX','DROP','GEN'})} limit {row['limit']} "
          f"fwd {row['forwarded_mpps']:.2f} reorders {row['sn_reorders']} ({row['sn_reorder_pct']:.4f}%) gaps {row['sn_gap_pkts']}", flush=True)
