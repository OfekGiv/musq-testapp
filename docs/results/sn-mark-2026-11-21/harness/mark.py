#!/usr/bin/env python3
"""The ESP SN in the flow mark, and what the metadata path's 34 cycles are made of, 2026-11-21.

Follow-up of finding 50 (../../elastic-e1-e5-2026-11-21): --sn-source meta works behind the NIC decap but costs a
mu_sq lane 34 busy cycles a packet. Two questions:
  1. Where do they go? Variants that add the path's parts one at a time (--test-meta): the NIC's copy of the whole
     SN into the packet metadata alone (RX CQE compression is lost), then the mbuf metadata field registered (the
     PMD writes it, and the port takes the metadata TX routine), then the lane reading it.
  2. Is the flow mark a cheaper carrier? --sn-source mark: the SDK copies the SN's low 24 bits into the mark
     (DOCA_PIPELINES_SN_MARK), which the mlx5 PMD decodes into mbuf.hash.fdir.hi, in the mbuf's first cache line,
     with no metadata field and no change of the TX routine. DOCA Flow 3.3 has no mark in its public metadata
     struct; the copy names the library's internal field "meta.mark". Whether that builds at all is the first
     thing the smoke finds out.

Cases: finding 47's musq2x2 and swsq2x2s (../../swsq-stride-2026-11-06/harness/campaign.py, imported),
MUSQ_BUILD=o3el, DUT lcores 20,22,24,26, main 18, --pkts-per-wqe 1 --rxd 1024 --txd 8192
--devargs mu_sq_comp_n=128 (mu_sq also --db-wqes 128), esp_rr --musq-groups 2; two NIC-ESP SAs from 1.1.1.1 and
1.1.1.2, 8 requester lcores, --frame-size 162 on the wire, work fixed:0.

Variants (knob v), appended to the DUT command:
  hdr      --sn-recovery on                               copy   --sn-recovery on --test-meta copy
  reg      --sn-recovery on --test-meta register          meta   --sn-recovery on --sn-source meta
  mark     --sn-recovery on --sn-source mark              dc_mark  --esp-decap nic --sn-recovery on --sn-source mark
  *_loss   the same with --test-rx-loss every:10000
The mark's byte order is read from the smoke and --sn-meta-order swap is added to every later mark variant when it
is swapped.

Blocks, 2 runs each, a fresh DUT every run:
  K    8 Mpps, both designs: mark, mark_loss, dc_mark, dc_mark_loss
  C   40 Mpps, both designs (every variant below saturation): hdr, copy, reg, meta, mark
  C59 58.95 Mpps, mu_sq (finding 50's rate): hdr, copy, reg, meta, mark

  mark.py dry | plan | preflight | smoke | run | breakdown

What ran (2026-11-21): the smoke stopped at its first step. doca_flow_pipe_create refuses the root pipe with the
copy into "meta.mark" ("Operation not supported", 3 of 3 starts), so no mark variant can run and block K did not.
Agreed with the user after that: `breakdown` = blocks C and C59 without the mark variant (hdr, copy, reg, meta),
after one `reg` run at 8 Mpps as its smoke.
"""
import argparse
import csv
import os
import re
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO = '/homes/ofekdg/musq-testapp'
sys.path.insert(0, os.path.join(REPO, 'docs/results/swsq-stride-2026-11-06/harness'))
import campaign as X  # noqa: E402

X.ROOT = ROOT
X.RAW = os.path.join(ROOT, 'raw')
X.STATE = os.path.join(ROOT, 'state.json')
X.RESETS = os.path.join(ROOT, 'fw-resets.log')
X.APP = X.APP.replace('MUSQ_BUILD=o3 ', 'MUSQ_BUILD=o3el ')
BUILDS = ('build-ppw1-o3el', 'build-nodoca-ppw1-o3el')

CASES = ['musq2x2', 'swsq2x2s']
FRAME = 162
LOSS = ' --test-rx-loss every:10000'
K_RATE, C_RATE, C59_RATE = 8.0, 40.0, 58.95
K_VARIANTS = ['mark', 'mark_loss', 'dc_mark', 'dc_mark_loss']
C_VARIANTS = ['hdr', 'copy', 'reg', 'meta', 'mark']
REPS = (1, 2)
LANE = ('rx_packets', 'tx_packets', 'tx_drops', 'tx_skips', 'skip_fail', 'sn_gap_slots', 'sn_late', 'sn_foreign',
        'sn_rebase', 'sn_skip_short', 'sn_meta_none', 'sn_meta_ok', 'sn_meta_swapped', 'sn_meta_bad', 'test_rx_lost')
EXTRA_COLS = ['variant', 'verdict', 'verdict_limit', 'steady_windows', 'steady_refused', 'steady_rx_missed',
              'steady_nic_discards', 'mark_order', 'meta_field_offset'] + [f'tot_{k}' for k in LANE]
COLS = EXTRA_COLS + X.COLS


def order_opt():
    return ' --sn-meta-order swap' if X.state().get('mark_order') == 'swap' else ''


def variant_opts(v):
    loss = LOSS if v.endswith('_loss') else ''
    base = v[:-5] if loss else v
    r1 = ' --sn-recovery on'
    return {'hdr': r1, 'copy': r1 + ' --test-meta copy', 'reg': r1 + ' --test-meta register',
            'meta': r1 + ' --sn-source meta', 'mark': r1 + ' --sn-source mark' + order_opt(),
            'dc_mark': ' --esp-decap nic' + r1 + ' --sn-source mark' + order_opt()}[base] + loss


_dut_cmd = X.dut_cmd
X.dut_cmd = lambda c, csv_path, work='fixed:0', knob=None: _dut_cmd(c, csv_path, work, knob) + variant_opts(
    (knob or {}).get('v', 'hdr'))
X.COLS = COLS


def steady(csv_path):
    """The template's steady windows: offered >= 98 % of the top, first and last dropped."""
    win, secs = defaultdict(dict), {}
    with open(csv_path) as f:
        for x in csv.reader(f):
            if len(x) != 11 or x[4] != '0':
                continue
            w = int(x[1])
            secs[w] = float(x[3])
            win[w][(x[5], x[6], x[7])] = int(x[9])
    off = {w: win[w].get(('summary', 'port0', 'offered_pps'), 0) / secs[w] for w in win}
    top = max(off.values()) if off else 0
    plat = [w for w in sorted(win) if top and off[w] >= 0.98 * top]
    plat = plat[1:-1] if len(plat) >= 4 else plat
    return dict(steady_windows=len(plat),
                steady_rx_missed=sum(win[w].get(('port', 'port0', 'rx_missed'), 0) for w in plat),
                steady_nic_discards=sum(win[w].get(('summary', 'port0', 'nic_discards'), 0) for w in plat),
                steady_refused=sum(v for w in plat for (sc, _, m), v in win[w].items()
                                   if sc == 'core' and m == 'tx_drops'))


def finals(csv_path):
    """Whole-run totals of the lane counters, parsed by exact metric name."""
    tot = defaultdict(int)
    with open(csv_path) as f:
        for x in csv.reader(f):
            if len(x) == 11 and x[4] == '1' and x[5] == 'core' and x[7] in LANE:
                tot[x[7]] += int(x[8])
    return tot


FIELD = re.compile(r'flow-metadata field registered at offset (\d+) of the mbuf')

_run_one = X.run_one


def run_one(block, name, target, tag, **kw):
    row = _run_one(block, name, target, tag, **kw)
    ccsv = os.path.join(X.RAW, f'dut_{tag}.csv')
    st = steady(ccsv)
    fails = []
    if st['steady_refused']:
        fails.append('TX')
    if st['steady_rx_missed'] or st['steady_nic_discards']:
        fails.append('RX')
    if row['offered_mpps'] < 0.98 * target:
        fails.append('GEN')
    tot = finals(ccsv)
    v = (kw.get('knob') or {}).get('v', 'hdr')
    m = FIELD.search(open(os.path.join(X.RAW, f'dut_{tag}.log'), errors='replace').read())
    row.update(st, verdict=not fails, verdict_limit='+'.join(fails), variant=v,
               mark_order=X.state().get('mark_order', '') if 'mark' in v else '',
               meta_field_offset=int(m[1]) if m else '', **{f'tot_{k}': tot.get(k, 0) for k in LANE})
    extra = ''
    if 'mark' in v or v.startswith('meta'):
        extra = (f" | ok {tot.get('sn_meta_ok', 0)} swapped {tot.get('sn_meta_swapped', 0)} bad "
                 f"{tot.get('sn_meta_bad', 0)} without the flag {tot.get('sn_meta_none', 0)}")
    if v.endswith('_loss'):
        extra += f" | injected {tot.get('test_rx_lost', 0)} skipped {tot.get('tx_skips', 0)}"
    if m:
        extra += f' | metadata field at mbuf offset {m[1]}'
    X.log(f"    {tag}: forwarded {row['forwarded_mpps']:.2f} of {row['offered_mpps']:.2f} Mpps, "
          f"{'PASS' if not fails else 'FAIL ' + row['verdict_limit']}, CPU {row['cpu_avg']:.1f} %, "
          f"{row['cyc_per_pkt']:.1f} cyc/pkt, reorders {row['sn_reorders']}, stranded {row['stranded']}, skips "
          f"{tot.get('tx_skips', 0)}, late {tot.get('sn_late', 0)}, foreign {tot.get('sn_foreign', 0)}{extra}")
    return row


X.run_one = run_one


def plan():
    out = []
    for v in K_VARIANTS:
        for case in CASES:
            out.append(('K', case, v, K_RATE))
    for v in C_VARIANTS:
        for case in CASES:
            out.append(('C', case, v, C_RATE))
    for v in C_VARIANTS:
        out.append(('C59', 'musq2x2', v, C59_RATE))
    return out


NO_MARK = [False]  # breakdown: the mark variants are left out (the pipeline with the mark copy does not build)


def block(which):
    def run():
        if not NO_MARK[0] and 'mark_order' not in X.state():
            raise X.BlockStop('the smoke has not set the mark byte order (state.json): run the smoke first')
        for rep in REPS:
            for blk, case, v, rate in plan():
                if NO_MARK[0] and 'mark' in v:
                    continue
                if blk == which:
                    X.fixed(blk, case, rate, f'{blk}_{case}_{v}_{rep}', work='fixed:0', knob={'v': v}, frame=FRAME)
    return run


def smoke():
    """One mark run per design at 8 Mpps with the ESP header still on. The DUT starting at all shows that the
    pipeline with the copy into the mark builds. Then: every packet's mark equals the low 24 bits of the header's
    SN in one byte order (of 24-bit values 1 in 256 is its own byte swap), which is recorded; in order, nothing
    stranded, no slot skipped, nothing dropped as foreign or late. A run told the wrong order is repeated."""
    bad = []
    for case in CASES:
        for attempt in ('', '_b'):
            tag = f'SMOKE_{case}_mark{attempt}'
            if tag in X.done_tags('SMOKE'):
                continue
            used = X.state().get('mark_order', 'host')
            row = X.fixed('SMOKE', case, K_RATE, tag, work='fixed:0', knob={'v': 'mark'}, frame=FRAME)
            ok, sw, bd, none = (int(row[f'tot_sn_meta_{k}']) for k in ('ok', 'swapped', 'bad', 'none'))
            rx = int(row['tot_rx_packets'])
            why, order = [], None
            # without the flag: the packets whose 24 SN bits are 0 (1 in 2^24 of each SA's packets, and its first)
            if rx == 0 or bd or none > len(X.FLOW_IPS) * (2 + rx // (1 << 24)):
                why.append(f'mark wrong on {bd}, missing on {none} of {rx} packets')
            elif abs(ok + sw - rx) > 16 or min(ok, sw) * 100 > max(ok, sw):
                why.append(f'mark ok {ok} + swapped {sw} of {rx} packets: not one byte order for all')
            else:
                order = 'swap' if sw > ok else 'host'
                X.set_state(mark_order=order)
            if order is not None and order != used:
                X.log(f'SMOKE {case} mark{attempt}: the mark holds the SN in {order} order ({ok} ok, {sw} swapped); '
                      f'this run was told {used}, running it again')
                continue
            if order is not None and (not row['verdict'] or int(row['sn_reorders'] or 0) or
                                      int(row['stranded'] or 0) > 0 or int(row['tot_tx_skips']) or
                                      int(row['tot_sn_foreign']) or int(row['tot_sn_late'])):
                why.append(f"verdict {row['verdict_limit'] or 'pass'}, reorders {row['sn_reorders']}, stranded "
                           f"{row['stranded']}, slots skipped {row['tot_tx_skips']}, foreign {row['tot_sn_foreign']}, "
                           f"late {row['tot_sn_late']}")
            X.log(f"SMOKE {case} mark{attempt}: {'PASS, byte order ' + order if not why else 'FAIL ' + '; '.join(why)}")
            if why:
                bad.append(case)
            break
    return bad


def dry():
    bad, seen = 0, set()
    for blk, case, v, rate in plan():
        if (case, v) in seen:
            continue
        seen.add((case, v))
        cmd = X.dut_cmd(X.CASES[case], os.devnull, 'fixed:0', {'v': v})
        r = X.on(None, f'cd {REPO} && {cmd} --dry-run')
        ok = r.returncode == 0 and 'error' not in (r.stdout + r.stderr).lower()
        bad += not ok
        print(f"{'ok ' if ok else 'BAD'} {case} {v}: ...{variant_opts(v)}")
        for ln in r.stdout.splitlines():
            if 'sn_source=' in ln or 'test_meta=' in ln or 'esp_decap=' in ln:
                print('      ' + ln.strip()[:200])
        if not ok:
            print('    ' + (r.stderr.strip() or r.stdout.strip())[-400:])
    print('base: ' + _dut_cmd(X.CASES['musq2x2'], '<csv>', 'fixed:0', None))
    for rate in (K_RATE, C_RATE, C59_RATE):
        cmd = X.req_cmd(X.CASES['musq2x2'], rate, FRAME, ','.join(X.FLOW_IPS))
        r = X.on(X.REQ, cmd + ' --dry-run')
        bad += r.returncode != 0
        print(f"{'ok ' if r.returncode == 0 else 'BAD'} {X.REQ} requester at {rate:g} Mpps")
    runs = plan()
    print(f'{len(runs) * len(REPS)} runs: ' + ', '.join(
        f"{b} {sum(1 for x in runs if x[0] == b) * len(REPS)}" for b in ('K', 'C', 'C59')))
    return bad


def preflight():
    probs = [p for p in X.setup_problems() if 'build-ppw1-o3 ' not in p and 'build-nodoca-ppw1-o3 ' not in p]
    for b in BUILDS:
        if 'no work to do' not in X.on(None, f'ninja -C {REPO}/{b} -n').stdout:
            probs.append(f'{b} is stale: scripts/build_prom_o3.sh o3el-ppw1')
    probs += X.host_problems(None, X.DUT, [18, 20, 22, 24, 26], True) + \
        X.host_problems(X.REQ, X.REQ, [0] + X.REQ_LCORES, False)
    for p in probs:
        print('problem: ' + p)
    return probs


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', choices=['dry', 'plan', 'preflight', 'smoke', 'run', 'breakdown'])
    a = ap.parse_args()
    os.makedirs(X.RAW, exist_ok=True)
    if a.mode == 'plan':
        for rep in REPS:
            for blk, case, v, rate in plan():
                print(f'{blk:3s} {case:9s} {v:13s} {rate:6.2f} Mpps  run {rep}')
        return 0
    if a.mode == 'dry':
        return 1 if dry() else 0
    if preflight():
        return 1
    if a.mode == 'preflight':
        return 0
    X.sqn['reset'] = True  # gated (X.reset_allowed): only when the SQN guard needs it, no VF, michlpd idle
    X.init_sqns()
    X.log(f"mark {a.mode}: highest SQN since boot/reset {X.sqn['max'] and hex(X.sqn['max'])}")
    try:
        if a.mode == 'smoke':
            return 1 if smoke() else 0
        if a.mode == 'breakdown':
            NO_MARK[0] = True
            tag = 'SMOKE_musq2x2_reg'
            if tag not in X.done_tags('SMOKE'):
                row = X.fixed('SMOKE', 'musq2x2', K_RATE, tag, work='fixed:0', knob={'v': 'reg'}, frame=FRAME)
                bad = not row['verdict'] or int(row['sn_reorders'] or 0) or int(row['stranded'] or 0) > 0 or \
                    int(row['tot_tx_skips'])
                X.log(f"SMOKE musq2x2 reg: {'FAIL' if bad else 'PASS'}")
                if bad:
                    return 1
            return X.run_blocks(['C', 'C59'])
        return X.run_blocks(['K', 'C', 'C59'])
    except (X.BlockStop, X.Fatal) as e:
        X.log(f'STOPPED: {e}')
        return 2


for _b in ('K', 'C', 'C59'):
    X.BLOCKS[_b] = block(_b)

if __name__ == '__main__':
    sys.exit(main())
