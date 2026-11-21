import sys
sys.path.insert(0, '/homes/ofekdg/musq-testapp/docs/results/nf-transit-2026-11-05/harness')
import sweep as S
S.RAW = '/tmp/claude-54657/-homes-ofekdg-musq-testapp/75105061-3aea-47af-9471-fb8c44f4fe4a/scratchpad/reord'
S.ROOT = S.RAW
REPO = S.REPO
def req(lcores, extra):
    return (f"cd {REPO} && scripts/run.sh --role requester --lcores {lcores} --doca-mode none --musq-group 0 --rxd 8192 "
            f"--rx-burst 512 --tx-burst 512 --frame-size {{frame}} --warmup 1 --duration 7 --traffic esp --esp-encap hw "
            f"--src-ips 1.1.1.1,1.1.1.2 --dst-ip 2.2.2.2 {extra}")
S.init_sqns()
exps = [
    ('e1_8lc_pop1M', req('2,4,6,8,10,12,14,16', '--dst-pop 1048576 --dst-seed 1 --dst-zipf 0.99 --rps 625000')),
    ('e2_2lc_pop1M', req('2,4', '--dst-pop 1048576 --dst-seed 1 --dst-zipf 0.99 --rps 2500000')),
    ('e3_8lc_pop1K', req('2,4,6,8,10,12,14,16', '--dst-pop 1024 --dst-seed 1 --dst-zipf 0.99 --rps 625000')),
]
for tag, r in exps:
    row = S.run_one('rss2o', 'none', 5.0, 'exp', tag, r)
    print(f"RESULT {tag}: off {row['offered_mpps']:.2f} reorders {row['sn_reorders']} ({row['sn_reorder_pct']:.3f}%) "
          f"max back {row['sn_max_back']} gaps {row['sn_gap_pkts']} cpu/core {row['cpu_per_core']}", flush=True)
