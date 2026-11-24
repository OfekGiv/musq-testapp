#!/usr/bin/env python3
"""Experiments E5 and E1 of the elastic plan, 2026-11-21: the pipelines SDK copy of the o3el variant.

E5, the ESP SN behind the NIC decap. The SDK copies all 32 SN bits into pkt_meta (DOCA_PIPELINES_SN_META), the
app registers the mbuf flow-metadata field and reads the SN there (--sn-source meta).
  1. Does the value reach the mbuf, on every packet, and in which byte order?
  2. Does --sn-recovery then work behind --esp-decap nic?
  3. What does it cost (RX CQE compression is given up, the metadata field is copied, the port's TX routine changes)?

E1, re-pointing steering under traffic. The group hash gets 64 buckets, each pointing to its group through a
one-entry BASIC pipe (--buckets 64); --test-retarget moves one flow's bucket to the other group and back.
  4. Does an in-place update of a BASIC entry's forward work while traffic flows, how long does it take, and is
     any packet lost?

Cases: finding 47's musq2x2 and swsq2x2s (../../swsq-stride-2026-11-06/harness/campaign.py, imported), run with
MUSQ_BUILD=o3el. DUT lcores 20,22,24,26, main 18, --pkts-per-wqe 1 --rxd 1024 --txd 8192
--devargs mu_sq_comp_n=128 (mu_sq also --db-wqes 128), esp_rr --musq-groups 2; two NIC-ESP SAs from 1.1.1.1 and
1.1.1.2, 8 requester lcores, --frame-size 162 on the wire, work fixed:0.

Variants (knob v), appended to the DUT command:
  off        nothing                                      hdr       --sn-recovery on
  meta       --sn-recovery on --sn-source meta            dc_off    --esp-decap nic
  dc_meta    --esp-decap nic --sn-recovery on --sn-source meta
  *_loss     the same with --test-rx-loss every:10000
  bk         --buckets 64                                 bk<ms>    --buckets 64 --test-retarget 1.1.1.1:<ms>
  bkm, bkm<ms>  the same with --bucket-update miss (the bucket's pipe has no entry, its miss forward is re-pointed)
The metadata's byte order is read from the smoke (rows "SN meta ok" / "SN meta swapped") and --sn-meta-order swap
is added to every later meta variant when it is swapped.

Blocks, 2 runs each, a fresh DUT every run:
  M  8 Mpps, both designs: hdr_loss, meta, meta_loss, dc_meta, dc_meta_loss
  A  58.95 Mpps (0.9 x finding 47's 0 ns maximum, below saturation), both designs: off, hdr, meta, dc_off, dc_meta
  R  10 Mpps, musq2x2: off, then for each update method that passed the smoke (entry: bk.., miss: bkm..):
     no moves, and a move every 1000, 100, 10 and 2 ms

Changes after the first smoke of 2026-11-21 17:52 (it failed on both parts; agreed with the user before the rerun):
  - the app reads a packet without the metadata flag as SN 0 (the mlx5 PMD does not flag a zero value: each SA's
    first packet came without it and was dropped as foreign); the smoke now allows one such packet per SA;
  - the in-place entry update failed with "Memory allocation failure" on a bucket pipe made for one entry: the
    pipe is now made for 4, and a second method (--bucket-update miss) is tried beside it.

  e15.py dry | plan | preflight | smoke | run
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
BUCKETS = 64
RETARGET_SRC = X.FLOW_IPS[0]
M_RATE, A_RATE, R_RATE = 8.0, 58.95, 10.0
M_VARIANTS = ['hdr_loss', 'meta', 'meta_loss', 'dc_meta', 'dc_meta_loss']
A_VARIANTS = ['off', 'hdr', 'meta', 'dc_off', 'dc_meta']
R_PERIODS = ['', '1000', '100', '10', '2']


def r_variants():
    """off, then every update method that passed the smoke."""
    return ['off'] + [f'{m}{p}' for m in X.state().get('bucket_methods', []) for p in R_PERIODS]


REPS = (1, 2)
LANE = ('rx_packets', 'tx_packets', 'tx_drops', 'tx_skips', 'skip_fail', 'sn_gap_slots', 'sn_late', 'sn_foreign',
        'sn_rebase', 'sn_skip_short', 'sn_meta_none', 'sn_meta_ok', 'sn_meta_swapped', 'sn_meta_bad', 'test_rx_lost')
EXTRA_COLS = ['variant', 'verdict', 'verdict_limit', 'steady_windows', 'steady_refused', 'steady_rx_missed',
              'steady_nic_discards', 'meta_order', 'retarget_ms', 'retarget_updates', 'retarget_failed',
              'retarget_min_us', 'retarget_mean_us', 'retarget_p50_us', 'retarget_p99_us', 'retarget_max_us',
              'rx_share_per_core'] + [f'tot_{k}' for k in LANE]
COLS = EXTRA_COLS + X.COLS


def order_opt():
    return ' --sn-meta-order swap' if X.state().get('meta_order') == 'swap' else ''


def variant_opts(v):
    if v.startswith('bk'):
        miss = v.startswith('bkm')
        ms = v[3:] if miss else v[2:]
        return (f' --buckets {BUCKETS}' + (' --bucket-update miss' if miss else '') +
                (f' --test-retarget {RETARGET_SRC}:{ms}' if ms else ''))
    loss = LOSS if v.endswith('_loss') else ''
    base = v[:-5] if loss else v
    return {'off': '', 'hdr': ' --sn-recovery on', 'meta': ' --sn-recovery on --sn-source meta' + order_opt(),
            'dc_off': ' --esp-decap nic',
            'dc_meta': ' --esp-decap nic --sn-recovery on --sn-source meta' + order_opt()}[base] + loss


_dut_cmd = X.dut_cmd
X.dut_cmd = lambda c, csv_path, work='fixed:0', knob=None: _dut_cmd(c, csv_path, work, knob) + variant_opts(
    (knob or {}).get('v', 'off'))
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
    """Whole-run totals of the lane counters (exact metric names) and each core's RX total."""
    tot, rx = defaultdict(int), {}
    with open(csv_path) as f:
        for x in csv.reader(f):
            if len(x) != 11 or x[4] != '1' or x[5] != 'core':
                continue
            if x[7] in LANE:
                tot[x[7]] += int(x[8])
            if x[7] == 'rx_packets':
                rx[x[6]] = int(x[8])
    return tot, rx


RETARGET = re.compile(r'test retarget: (\d+) updates of bucket \d+, (\d+) failed; update time us: min ([\d.]+) mean '
                      r'([\d.]+) p50 ([\d.]+) p99 ([\d.]+) max ([\d.]+)')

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
    tot, rx = finals(ccsv)
    v = (kw.get('knob') or {}).get('v', 'off')
    all_rx = sum(rx.values()) or 1
    shares = '/'.join(f'{100 * rx[c] / all_rx:.1f}' for c in sorted(rx, key=lambda i: int(re.sub(r'\D', '', i) or 0)))
    row.update(st, verdict=not fails, verdict_limit='+'.join(fails), variant=v, rx_share_per_core=shares,
               meta_order=X.state().get('meta_order', '') if 'meta' in v else '',
               retarget_ms=v.lstrip('bkm') if v.startswith('bk') else '', **{f'tot_{m}': tot.get(m, 0) for m in LANE})
    m = RETARGET.search(open(os.path.join(X.RAW, f'dut_{tag}.log'), errors='replace').read())
    keys = ('retarget_updates', 'retarget_failed', 'retarget_min_us', 'retarget_mean_us', 'retarget_p50_us',
            'retarget_p99_us', 'retarget_max_us')
    row.update(dict(zip(keys, (float(g) if '.' in g else int(g) for g in m.groups()))) if m else dict.fromkeys(keys, ''))
    extra = ''
    if 'meta' in v:
        extra = (f" | meta ok {tot.get('sn_meta_ok', 0)} swapped {tot.get('sn_meta_swapped', 0)} bad "
                 f"{tot.get('sn_meta_bad', 0)} missing {tot.get('sn_meta_none', 0)}")
    if v.endswith('_loss'):
        extra += f" | injected {tot.get('test_rx_lost', 0)} skipped {tot.get('tx_skips', 0)}"
    if m:
        extra += (f" | {row['retarget_updates']} updates, {row['retarget_failed']} failed, us min "
                  f"{row['retarget_min_us']} p50 {row['retarget_p50_us']} p99 {row['retarget_p99_us']} max "
                  f"{row['retarget_max_us']}")
    X.log(f"    {tag}: forwarded {row['forwarded_mpps']:.2f} of {row['offered_mpps']:.2f} Mpps, "
          f"{'PASS' if not fails else 'FAIL ' + row['verdict_limit']}, RX lost in the run {row['rx_lost_whole_run']}, "
          f"reorders {row['sn_reorders']}, stranded {row['stranded']}, {row['cyc_per_pkt']:.1f} cyc/pkt, RX share "
          f"{shares}{extra}")
    return row


X.run_one = run_one


def plan():
    out = []
    for v in M_VARIANTS:
        for case in CASES:
            out.append(('M', case, v, M_RATE))
    for v in A_VARIANTS:
        for case in CASES:
            out.append(('A', case, v, A_RATE))
    for v in r_variants():
        out.append(('R', 'musq2x2', v, R_RATE))
    return out


def block(which):
    def run():
        if which in ('M', 'A') and 'meta_order' not in X.state():
            raise X.BlockStop('the smoke has not set the metadata byte order (state.json): run the smoke first')
        for rep in REPS:
            for blk, case, v, rate in plan():
                if blk == which:
                    X.fixed(blk, case, rate, f'{blk}_{case}_{v}_{rep}', work='fixed:0', knob={'v': v}, frame=FRAME)
    return run


def smoke():
    """E5: one meta run per design at 8 Mpps with the ESP header still on: every packet carries the metadata flag
    and its field equals the header's SN in one byte order, which is recorded for the later runs; in order,
    nothing stranded, the recovery idle. E1: musq2x2 with --buckets 64 at 10 Mpps, then with a re-point every
    second: nothing lost at RX, no update failed."""
    bad = []
    for case in CASES:
        for attempt in ('', '_b'):
            tag = f'SMOKE2_{case}_meta{attempt}'
            if tag in X.done_tags('SMOKE'):
                continue
            used = X.state().get('meta_order', 'host')  # the order this run's lanes are told
            row = X.fixed('SMOKE', case, M_RATE, tag, work='fixed:0', knob={'v': 'meta'}, frame=FRAME)
            ok, sw, bd, none = (int(row[f'tot_sn_meta_{k}']) for k in ('ok', 'swapped', 'bad', 'none'))
            rx = int(row['tot_rx_packets'])
            why, order = [], None
            # one packet per SA comes without the flag: SN 0, which the PMD does not flag; the app reads it as 0
            if rx == 0 or none > len(X.FLOW_IPS) or bd:
                why.append(f'metadata missing on {none}, wrong on {bd} of {rx} packets')
            elif abs(ok + sw - rx) > 16 or min(ok, sw) * 1000 > max(ok, sw):
                why.append(f'metadata ok {ok} + swapped {sw} of {rx} packets: not one byte order for all')
            else:
                order = 'swap' if sw > ok else 'host'
                X.set_state(meta_order=order)
            if order is not None and order != used:
                # the lanes placed by byte-swapped SNs in this run: only the order is taken from it
                X.log(f'SMOKE {case} meta{attempt}: the field holds the SN in {order} order ({ok} ok, {sw} swapped); '
                      f'this run was told {used}, running it again')
                continue
            if order is not None and (not row['verdict'] or int(row['sn_reorders'] or 0) or
                                      int(row['stranded'] or 0) > 0 or int(row['tot_tx_skips']) or
                                      int(row['tot_sn_foreign'])):
                why.append(f"verdict {row['verdict_limit'] or 'pass'}, reorders {row['sn_reorders']}, stranded "
                           f"{row['stranded']}, slots skipped {row['tot_tx_skips']}, foreign {row['tot_sn_foreign']}")
            X.log(f"SMOKE {case} meta{attempt}: {'PASS, byte order ' + order if not why else 'FAIL ' + '; '.join(why)}")
            if why:
                bad.append(case)
            break
    # E1: each update method on its own: the bucket graph without moves, then a move every second
    methods = []
    for m in ('bk', 'bkm'):
        failed = []
        for v in (m, m + '1000'):
            tag = f'SMOKE2_musq2x2_{v}'
            done = [r for r in X.rows_of(os.path.join(ROOT, 'runs-SMOKE.csv')) if r['tag'] == tag]
            row = done[0] if done else X.fixed('SMOKE', 'musq2x2', R_RATE, tag, work='fixed:0', knob={'v': v}, frame=FRAME)
            why = []
            if int(row['rx_lost_whole_run']) > X.STRAY:
                why.append(f"RX lost {row['rx_lost_whole_run']}")
            if v == m and (str(row['verdict']) != 'True' or int(row['sn_reorders'] or 0)):
                why.append(f"verdict {row['verdict_limit'] or 'pass'}, reorders {row['sn_reorders']}")
            if v != m and (not int(row['retarget_updates'] or 0) or int(row['retarget_failed'] or 0)):
                why.append(f"updates {row['retarget_updates']}, failed {row['retarget_failed']}")
            X.log(f"SMOKE musq2x2 {v}: {'PASS' if not why else 'FAIL ' + '; '.join(why)}")
            failed += why
        if not failed:
            methods.append(m)
    X.set_state(bucket_methods=methods)
    X.log(f"SMOKE: update methods that work: {', '.join(methods) or 'none'}")
    if not methods:
        bad.append('no bucket update method works')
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
        print(f"{'ok ' if ok else 'BAD'} {case} {v}: {cmd}")
        for ln in r.stdout.splitlines():
            if 'sn_source=' in ln or 'buckets=' in ln or 'esp_decap=' in ln:
                print('      ' + ln.strip()[:200])
        if not ok:
            print('    ' + (r.stderr.strip() or r.stdout.strip())[-400:])
    for v in ('bk', 'bk1000', 'bkm', 'bkm2'):
        cmd = X.dut_cmd(X.CASES['musq2x2'], os.devnull, 'fixed:0', {'v': v})
        r = X.on(None, f'cd {REPO} && {cmd} --dry-run')
        ok = r.returncode == 0 and 'error' not in (r.stdout + r.stderr).lower()
        bad += not ok
        line = next((ln.strip() for ln in r.stdout.splitlines() if 'buckets=' in ln), '')
        print(f"{'ok ' if ok else 'BAD'} musq2x2 {v}: ...{variant_opts(v)}\n      {line[:200]}")
    for rate in (M_RATE, A_RATE, R_RATE):
        cmd = X.req_cmd(X.CASES['musq2x2'], rate, FRAME, ','.join(X.FLOW_IPS))
        r = X.on(X.REQ, cmd + ' --dry-run')
        bad += r.returncode != 0
        print(f"{'ok ' if r.returncode == 0 else 'BAD'} {X.REQ} requester at {rate:g} Mpps: {cmd}")
    runs = plan()
    print(f'{len(runs) * len(REPS)} runs: ' + ', '.join(
        f"{b} {sum(1 for x in runs if x[0] == b) * len(REPS)}" for b in ('M', 'A', 'R')))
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
    ap.add_argument('mode', choices=['dry', 'plan', 'preflight', 'smoke', 'run'])
    a = ap.parse_args()
    os.makedirs(X.RAW, exist_ok=True)
    if a.mode == 'plan':
        for rep in REPS:
            for blk, case, v, rate in plan():
                print(f'{blk} {case:9s} {v:13s} {rate:6.2f} Mpps  run {rep}')
        return 0
    if a.mode == 'dry':
        return 1 if dry() else 0
    if preflight():
        return 1
    if a.mode == 'preflight':
        return 0
    X.sqn['reset'] = True  # gated (X.reset_allowed): only when the SQN guard needs it, no VF, michlpd idle
    X.init_sqns()
    X.log(f"e15 {a.mode}: highest SQN since boot/reset {X.sqn['max'] and hex(X.sqn['max'])}")
    try:
        if a.mode == 'smoke':
            return 1 if smoke() else 0
        return X.run_blocks(['M', 'A', 'R'])
    except (X.BlockStop, X.Fatal) as e:
        X.log(f'STOPPED: {e}')
        return 2


for _b in ('M', 'A', 'R'):
    X.BLOCKS[_b] = block(_b)

if __name__ == '__main__':
    sys.exit(main())
