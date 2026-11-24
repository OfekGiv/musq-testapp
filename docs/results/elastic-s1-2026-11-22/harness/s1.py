#!/usr/bin/env python3
"""Stage S1 of the elastic plan on the NIC, 2026-11-22: lanes as objects, several lanes on one core, hand-overs,
and a group of 4 lanes against a group of 8.

Questions:
  1. What does the elastic loop cost with the fixed layout (every lane on its own core), against responder_loop in
     the same binary?
  2. What does a group carry on fewer cores than lanes: 1 and 2 cores on a ring of 4 lanes, 1, 2 and 4 cores on a
     ring of 8? (Finding 49 measured one core's TX side only; here the core also polls the L RX queues.)
  3. Are lanes handed from core to core under load without loss, out of order or stranded packets, and how long
     does a hand-over take?
  4. Finding 49's open point: does one core on 8 lanes fail because of the lanes or because of a 524 K-mbuf pool?

Cases (finding 35's harness, ../../swsq-stride-2026-11-06/harness/campaign.py, imported): musq2x2 and swsq2x2s (two
rings of 2 lanes, two NIC-ESP SAs), musq1x4 and swsq1x4s (one ring of 4 lanes, one SA), musq1x8 and swsq1x8s (one
ring of 8 lanes, one SA); DUT lcores 20,22,24,26 (8 lanes: 14,16,20,...,30), main 18, MUSQ_BUILD=o3,
--pkts-per-wqe 1 --rxd 1024, --txd 8192 (2x2), 16384 (1x4) or 32768 (1x8), --devargs mu_sq_comp_n=128 (mu_sq also
--db-wqes 128), esp_rr, the ESP header kept to the app, work fixed:0; 8 requester lcores, --frame-size 162 on the
wire.

Variants (knob v), appended to the DUT command; a trailing r adds
--sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300:
  resp   nothing: responder_loop, the fixed layout
  el     --elastic                              (every lane on its own core)
  el1    --elastic --elastic-start 1            el2, el4   the same with 2 and 4 cores
  up     --elastic --elastic-start 1 --reconf 2:0=2,4:0=4                    (1x4: 1 -> 2 -> 4 cores)
  ud     --elastic --elastic-start 1 --reconf 1.5:0=2,2.5:0=4,3.5:0=2,4.5:0=1,5.5:0=4   (1x4: up, down, up)
  up8    --elastic --elastic-start 1 --reconf 1.5:0=2,3:0=4,4.5:0=8          (1x8: 1 -> 2 -> 4 -> 8 cores)
  g2     --elastic --elastic-start 1 --reconf 2:0=2,2.5:1=2,4:0=1,4.5:1=1,5.5:0=2,5.5:1=2   (2x2: both groups)
The --reconf times count from the first packet; the requester sends for 1 s of warm-up and 7 s.

Blocks, 2 runs each, a fresh DUT every run:
  S   static cost: 2x2 at 58.95 Mpps and 1x4 at 30 Mpps: resp, el, respr, elr; 1x8 at 30 Mpps: resp, el
  F   fewer cores, a step-up per (case, cores): from 12 Mpps by 4 until both runs at a rate fail, at most 40:
      1x4 on 1 and 2 cores, 1x8 on 1, 2 and 4 cores
  H   hand-overs: 1x4 at 12 Mpps: up, ud, upr, udr; 2x2 at 20 Mpps: g2, g2r; 1x8 at 12 Mpps: up8, up8r
  P   the pool: musq1x8 on one core at 16 Mpps with --pool-size 524287 (the F block has it with the group's own
      131,071-mbuf pool)

  s1.py dry | plan | preflight | smoke | run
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

FRAME = 162
R1 = ' --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300'
EL = ' --elastic'
VARIANT = {
    'resp': '', 'el': EL, 'el1': EL + ' --elastic-start 1', 'el2': EL + ' --elastic-start 2',
    'el4': EL + ' --elastic-start 4',
    'up': EL + ' --elastic-start 1 --reconf 2:0=2,4:0=4',
    'ud': EL + ' --elastic-start 1 --reconf 1.5:0=2,2.5:0=4,3.5:0=2,4.5:0=1,5.5:0=4',
    'up8': EL + ' --elastic-start 1 --reconf 1.5:0=2,3:0=4,4.5:0=8',
    'g2': EL + ' --elastic-start 1 --reconf 2:0=2,2.5:1=2,4:0=1,4.5:1=1,5.5:0=2,5.5:1=2',
}
# lanes the schedule hands over: 1 -> 2 moves L/2 lanes, 2 -> 4 moves 2 of 4, and back the same; with 8 lanes every
# doubling moves 4
EXPECT = {'up': 2 + 2, 'ud': 2 + 2 + 2 + 2 + 3, 'up8': 4 + 4 + 4, 'g2': 1 + 1 + 1 + 1 + 1 + 1}
REPS = (1, 2)
# block F: the step-up of each (case, cores)
F_CONFIGS = [(case, v) for case, vs in (('musq1x4', ('el1', 'el2')), ('swsq1x4s', ('el1', 'el2')),
                                        ('musq1x8', ('el1', 'el2', 'el4')), ('swsq1x8s', ('el1', 'el2', 'el4')))
             for v in vs]
F_START, F_STEP, F_CAP = 12.0, 4.0, 40.0
# block P: finding 49's pool (--txd 32768 per lane x 8 lanes gave 524,287 mbufs) on the elastic loop's one core
P_RUNS = [('musq1x8', 'el1', 16.0, 524287)]
LANE = ('rx_packets', 'tx_packets', 'tx_drops', 'tx_skips', 'sn_gap_slots', 'sn_late', 'sn_foreign', 'sn_rebase',
        'sn_skip_short', 'sn_guard', 'sn_guard_slots', 'sn_idle_pad')
EXTRA_COLS = ['variant', 'recovery', 'verdict', 'verdict_limit', 'steady_windows', 'steady_refused', 'steady_rx_missed',
              'steady_nic_discards', 'handovers', 'handovers_failed', 'handover_min_us', 'handover_mean_us',
              'handover_p50_us', 'handover_max_us', 'cores_at_end', 'steps_logged', 'lanes_owned_end',
              'rx_share_per_core'] + [f'tot_{k}' for k in LANE]
COLS = EXTRA_COLS + X.COLS


def base_of(v):
    return v[:-1] if v.endswith('r') and v[:-1] in VARIANT else v


def variant_opts(v):
    b = base_of(v)
    return VARIANT[b] + (R1 if b != v else '')


_dut_cmd = X.dut_cmd
X.dut_cmd = lambda c, csv_path, work='fixed:0', knob=None: _dut_cmd(c, csv_path, work, knob) + variant_opts(
    (knob or {}).get('v', 'resp'))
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
    """Whole-run totals of the lane counters (exact metric names), each core's RX total and its lanes at the end."""
    tot, rx, owned = defaultdict(int), {}, {}
    with open(csv_path) as f:
        for x in csv.reader(f):
            if len(x) != 11 or x[4] != '1' or x[5] != 'core':
                continue
            if x[7] in LANE:
                tot[x[7]] += int(x[8])
            if x[7] == 'rx_packets':
                rx[x[6]] = int(x[8])
            if x[7] == 'lanes_owned':
                owned[x[6]] = int(x[8])
    return tot, rx, owned


SUMMARY = re.compile(r'elastic: (\d+) hand-over\(s\), (\d+) failed; hand-over time us: min ([\d.]+) mean ([\d.]+) p50 '
                     r'([\d.]+) max ([\d.]+); cores per group at the end: (\S+)')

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
    tot, rx, owned = finals(ccsv)
    v = (kw.get('knob') or {}).get('v', 'resp')
    key = lambda i: int(re.sub(r'\D', '', i) or 0)  # noqa: E731
    all_rx = sum(rx.values()) or 1
    text = open(os.path.join(X.RAW, f'dut_{tag}.log'), errors='replace').read()
    m = SUMMARY.search(text)
    keys = ('handovers', 'handovers_failed', 'handover_min_us', 'handover_mean_us', 'handover_p50_us',
            'handover_max_us', 'cores_at_end')
    row.update(st, verdict=not fails, verdict_limit='+'.join(fails), variant=base_of(v), recovery=base_of(v) != v,
               rx_share_per_core='/'.join(f'{100 * rx[c] / all_rx:.1f}' for c in sorted(rx, key=key)),
               lanes_owned_end='/'.join(str(owned[c]) for c in sorted(owned, key=key)),
               steps_logged=len(re.findall(r'elastic: group \d+: \d+ -> \d+ cores', text)),
               **{f'tot_{k}': tot.get(k, 0) for k in LANE})
    row.update(dict(zip(keys, (g if not g.replace('.', '').isdigit() else float(g) if '.' in g else int(g)
                               for g in m.groups()))) if m else dict.fromkeys(keys, ''))
    extra = ''
    if m:
        extra = (f" | {row['handovers']} hand-overs, {row['handovers_failed']} failed, us p50 {row['handover_p50_us']} "
                 f"max {row['handover_max_us']}, cores at the end {row['cores_at_end']}, lanes {row['lanes_owned_end']}")
    X.log(f"    {tag}: forwarded {row['forwarded_mpps']:.2f} of {row['offered_mpps']:.2f} Mpps, "
          f"{'PASS' if not fails else 'FAIL ' + row['verdict_limit']}, CPU max {row['cpu_max']:.1f} %, "
          f"{row['cyc_per_pkt']:.1f} cyc/pkt, RX lost in the run {row['rx_lost_whole_run']}, refused "
          f"{row['refused_whole_run']}, reorders {row['sn_reorders']}, stranded {row['stranded']}, skips "
          f"{tot.get('tx_skips', 0)}, guard trips {tot.get('sn_guard', 0)}, RX share {row['rx_share_per_core']}{extra}")
    return row


X.run_one = run_one


def plan():
    """The fixed-rate runs (blocks S and H); block F is a step-up (F_CONFIGS), block P is P_RUNS."""
    out = []
    for v in ('resp', 'el', 'respr', 'elr'):
        for case in ('musq2x2', 'swsq2x2s'):
            out.append(('S', case, v, 58.95))
        for case in ('musq1x4', 'swsq1x4s'):
            out.append(('S', case, v, 30.0))
    for v in ('resp', 'el'):
        for case in ('musq1x8', 'swsq1x8s'):
            out.append(('S', case, v, 30.0))
    for v in ('up', 'ud', 'upr', 'udr'):
        for case in ('musq1x4', 'swsq1x4s'):
            out.append(('H', case, v, 12.0))
    for v in ('g2', 'g2r'):
        for case in ('musq2x2', 'swsq2x2s'):
            out.append(('H', case, v, 20.0))
    for v in ('up8', 'up8r'):
        for case in ('musq1x8', 'swsq1x8s'):
            out.append(('H', case, v, 12.0))
    return out


def block(which):
    def run():
        for rep in REPS:
            for blk, case, v, rate in plan():
                if blk == which:
                    X.fixed(blk, case, rate, f'{blk}_{case}_{v}_{rate:g}_{rep}', work='fixed:0', knob={'v': v},
                            frame=FRAME)
    return run


def passed(blk, tag, row):
    """A run's verdict: from the row just measured, or from the block's CSV when the run was done before."""
    if row is not None:
        return bool(row['verdict'])
    return any(r['tag'] == tag and r['verdict'] == 'True' for r in X.rows_of(os.path.join(ROOT, f'runs-{blk}.csv')))


def f_rates():
    out, r = [], F_START
    while r <= F_CAP:
        out.append(r)
        r += F_STEP
    return out


def block_F():
    """Step-up, case by case: each rate twice; the first rate where both runs fail ends the (case, cores)."""
    for case, v in F_CONFIGS:
        last_ok = None
        for rate in f_rates():
            ok = 0
            for rep in REPS:
                tag = f'F_{case}_{v}_{rate:g}_{rep}'
                ok += passed('F', tag, X.fixed('F', case, rate, tag, work='fixed:0', knob={'v': v}, frame=FRAME))
            if not ok:
                break
            last_ok = rate
        X.log(f"F {case} {v}: highest rate with a passing run {last_ok and f'{last_ok:g}'} Mpps"
              f"{' (the cap)' if last_ok == f_rates()[-1] else ''}")


def block_P():
    for rep in REPS:
        for case, v, rate, pool in P_RUNS:
            X.fixed('P', case, rate, f'P_{case}_{v}_pool{pool}_{rate:g}_{rep}', work='fixed:0',
                    knob={'v': v, 'pool': pool}, frame=FRAME)


def smoke():
    """el (every lane on its own core) on musq2x2 and swsq1x4s at 8 Mpps: the template verdict passes, in order,
    nothing stranded. Then up and udr on musq1x4, up8 on musq1x8 and up8r on swsq1x8s at 8 Mpps: the same, the
    scheduled hand-overs all happened and none failed, and with recovery no slot was skipped."""
    bad = []
    # a rerun of one smoke case: S1_SMOKE_ONLY=<case>:<variant> S1_SMOKE_SUFFIX=_rerun (a tag is run once)
    only, suffix = os.environ.get('S1_SMOKE_ONLY'), os.environ.get('S1_SMOKE_SUFFIX', '')
    for case, v in (('musq2x2', 'el'), ('swsq1x4s', 'el'), ('musq1x4', 'up'), ('musq1x4', 'udr'),
                    ('musq1x8', 'up8'), ('swsq1x8s', 'up8r')):
        if only and only != f'{case}:{v}':
            continue
        tag = f'SMOKE_{case}_{v}{suffix}'
        if tag in X.done_tags('SMOKE'):
            continue
        row = X.fixed('SMOKE', case, 8.0, tag, work='fixed:0', knob={'v': v}, frame=FRAME)
        why = []
        if not row['verdict']:
            why.append(row['verdict_limit'])
        if int(row['sn_reorders'] or 0):
            why.append(f"reorders {row['sn_reorders']}")
        if int(row['stranded'] or 0) > 0 or int(row['stranded'] or 0) < -X.STRAY:
            why.append(f"stranded {row['stranded']}")
        if int(row['rx_lost_whole_run']) > X.STRAY or int(row['refused_whole_run']):
            why.append(f"RX lost {row['rx_lost_whole_run']}, refused {row['refused_whole_run']}")
        b = base_of(v)
        if b in EXPECT and (row['handovers'] != EXPECT[b] or row['handovers_failed']):
            why.append(f"hand-overs {row['handovers']} of {EXPECT[b]}, failed {row['handovers_failed']}")
        if b != v and (row['tot_tx_skips'] or row['tot_sn_guard'] or row['tot_sn_late'] or row['tot_sn_foreign']):
            why.append(f"skips {row['tot_tx_skips']}, guard {row['tot_sn_guard']}, late {row['tot_sn_late']}")
        X.log(f"SMOKE {case} {v}: {'PASS' if not why else 'FAIL ' + '; '.join(why)}")
        if why:
            bad.append(f'{case} {v}')
    return bad


def dry():
    """--dry-run of every DUT form and of the requester. S1_DRY_BUILD=dev runs the DUT forms on the O2 build
    (build-ppw1) instead of MUSQ_BUILD=o3's: the option parser is the same source, and it lets the forms be checked
    before the o3 variants are rebuilt."""
    dev = os.environ.get('S1_DRY_BUILD') == 'dev'
    bad, seen = 0, set()
    forms = [(case, v, None) for _, case, v, _ in plan()] + [(case, v, None) for case, v in F_CONFIGS] + \
            [(case, v, pool) for case, v, _, pool in P_RUNS]
    for case, v, pool in forms:
        if (case, v, pool) in seen:
            continue
        seen.add((case, v, pool))
        cmd = X.dut_cmd(X.CASES[case], os.devnull, 'fixed:0', {'v': v, 'pool': pool} if pool else {'v': v})
        if dev:
            cmd = cmd.replace('MUSQ_BUILD=o3 ', '')
        r = X.on(None, f'cd {REPO} && {cmd} --dry-run')
        ok = r.returncode == 0 and 'error' not in (r.stdout + r.stderr).lower()
        bad += not ok
        line = next((ln.strip() for ln in r.stdout.splitlines() if 'elastic=' in ln), '(responder_loop)')
        print(f"{'ok ' if ok else 'BAD'} {case} {v}{f' pool {pool}' if pool else ''}: "
              f"...{variant_opts(v) or ' (nothing)'}\n      {line[:190]}")
        if not ok:
            print('    ' + (r.stderr.strip() or r.stdout.strip())[-400:])
    for case in ('musq2x2', 'swsq2x2s', 'musq1x4', 'swsq1x4s', 'musq1x8', 'swsq1x8s'):
        print(f'base {case}: ' + _dut_cmd(X.CASES[case], '<csv>', 'fixed:0', None))
    for case, rate in (('musq2x2', 58.95), ('musq1x4', 30.0), ('musq1x8', F_CAP)):
        c = X.CASES[case]
        cmd = X.req_cmd(c, rate, FRAME, ','.join(X.FLOW_IPS) if c['G'] == 2 else X.FLOW_IPS[0])
        r = X.on(X.REQ, cmd + ' --dry-run')
        bad += r.returncode != 0
        print(f"{'ok ' if r.returncode == 0 else 'BAD'} {X.REQ} requester, {case} at {rate:g} Mpps: {cmd}")
    runs = plan()
    n = {b: sum(1 for x in runs if x[0] == b) * len(REPS) for b in ('S', 'H')}
    print(f"fixed-rate runs: S {n['S']}, H {n['H']}, P {len(P_RUNS) * len(REPS)}; F: {len(F_CONFIGS)} step-ups of at "
          f"most {len(f_rates())} rates x {len(REPS)} runs = at most {len(F_CONFIGS) * len(f_rates()) * len(REPS)}")
    return bad


def preflight():
    probs = X.setup_problems()
    probs += X.host_problems(None, X.DUT, sorted({18} | set(X.L8) | set(X.L4)), True) + \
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
                print(f'{blk} {case:9s} {v:6s} {rate:6.2f} Mpps  run {rep}')
        for case, v in F_CONFIGS:
            print(f"F {case:9s} {v:6s} step-up {', '.join(f'{r:g}' for r in f_rates())} Mpps, {len(REPS)} runs each, "
                  'until both runs at a rate fail')
        for case, v, rate, pool in P_RUNS:
            print(f'P {case:9s} {v:6s} {rate:6.2f} Mpps  --pool-size {pool}, {len(REPS)} runs')
        return 0
    if a.mode == 'dry':
        return 1 if dry() else 0
    if preflight():
        return 1
    if a.mode == 'preflight':
        return 0
    X.sqn['reset'] = True  # gated (X.reset_allowed): only when the SQN guard needs it, no VF, michlpd idle
    X.init_sqns()
    X.log(f"s1 {a.mode}: highest SQN since boot/reset {X.sqn['max'] and hex(X.sqn['max'])}")
    try:
        if a.mode == 'smoke':
            return 1 if smoke() else 0
        return X.run_blocks(['S', 'F', 'H', 'P'])
    except (X.BlockStop, X.Fatal) as e:
        X.log(f'STOPPED: {e}')
        return 2


for _b in ('S', 'H'):
    X.BLOCKS[_b] = block(_b)
X.BLOCKS['F'] = block_F
X.BLOCKS['P'] = block_P

if __name__ == '__main__':
    sys.exit(main())
