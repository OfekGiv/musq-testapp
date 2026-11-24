#!/usr/bin/env python3
"""Experiment E4 of the elastic plan, 2026-11-23: ordinary TX queues beside a shared ring on one port.

The RSS fallback (stage S3) needs a core to have a plain TX queue of its own next to the lanes of its group. The
mlx5 PMD of the elastic copy (/homes/ofekdg/dpdk-eval/src-elastic, MUSQ_BUILD=o3el) got devarg sq_grp_txqs=K for
that: the groups (mu_sq or the software-shared SQ) take the first K TX queues, every queue after them is an SQ of
its own. The same change gives every TX completion queue outside a mu_sq group a doorbell record of its own; before
it they all used the first record, TX queue 0's SQ record with them, so every core that consumed TX completions
wrote one cache line.

Questions:
  1. Does a port with one group and two ordinary SQs start and forward on every queue: beside a software-shared SQ,
     and beside a mu_sq group (the firmware question)?
  2. Does the group carry beside the ordinary SQs what it carries alone?
  3. Does a core with an ordinary SQ beside a group cost what it costs on a port of ordinary SQs only?
  4. What does the doorbell-record change do to plain RSS (the old PMD against the new one)?
  5. Control: do the grouped layouts of the earlier findings run the same on the new PMD?

Cases (finding 35's harness, ../../swsq-stride-2026-11-06/harness/campaign.py, imported). All --doca-mode none with
--steer-src: one NIC-ESP SA (one source address) per DUT queue, so every queue has its own flow and its own rate.
DUT lcores 20,22[,24,26], main 18, --pkts-per-wqe 1 --rxd 1024 --txd 8192, work fixed:0, 128 B.
  p_rss2, p_rss4      ordinary SQs only, as in finding 35: one SEND WQE per packet (txq_mpw_en=0), bursts of 64
  p_rss4 +burst=32+mpw=1
                      ordinary SQs only, as the ordinary SQs of a mixed port run: the port's TX routine is the
                      groups' (Enhanced MPW), bursts of 32
  p_swsq1x2s          one software-shared SQ of 2 lanes (stride), alone
  p_musq1x2           one mu_sq group of 2 lanes, alone
  p_swsq1x2s+2        the same group on lcores 20,22 and --plain-lcores 2: lcores 24,26 with an ordinary SQ each
  p_musq1x2+2         the same for mu_sq

Knobs:
  pmd=o3     the build of the shared prom-dpdk tree (the old doorbell layout); default MUSQ_BUILD=o3el
  mpw=1      --devargs txq_mpw_en=1 (ordinary SQs only)
  plain=R    the run's target is the first two queues' total; the last two queues get R Mpps each
  first=R    the run's target is the last two queues' total; the first two queues get R Mpps each

Blocks, a fresh DUT every run:
  K   control: swsq2x2s and musq2x2 of finding 35 (esp_rr, two rings of 2 lanes, one SA a ring) at 58.95 Mpps, the
      rate of the controls of findings 51 and 52, on pmd=o3 and on o3el, 2 runs each: same verdict and the same
      busy cycles a packet on both
  D   the doorbell records: strict search of p_rss2 and p_rss4 on pmd=o3 and on o3el
  G   the group's limit: strict search of p_swsq1x2s and p_musq1x2 (alone) and of p_swsq1x2s+2 and p_musq1x2+2
      with plain=10 (the lanes are searched, each ordinary SQ carries 10 Mpps)
  P   the ordinary SQ's cost: first=10 and the last two queues at 16, 20, 24 and 26 Mpps each, 2 runs: p_rss4
      +burst=32+mpw=1 (all four ordinary), p_swsq1x2s+2 and p_musq1x2+2 (the first two are the group's lanes)

  e4.py dry | plan | preflight | smoke | run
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
EVAL = '/homes/ofekdg/dpdk-eval'
sys.path.insert(0, os.path.join(REPO, 'docs/results/swsq-stride-2026-11-06/harness'))
import campaign as X  # noqa: E402

X.ROOT = ROOT
X.RAW = os.path.join(ROOT, 'raw')
X.STATE = os.path.join(ROOT, 'state.json')
X.RESETS = os.path.join(ROOT, 'fw-resets.log')
X.APP = X.APP.replace('MUSQ_BUILD=o3 ', 'MUSQ_BUILD=o3el ')
BUILDS = ('build-nodoca-ppw1-o3el', 'build-nodoca-ppw1-o3', 'build-ppw1-o3el', 'build-ppw1-o3')
NEW_PMD = os.path.join(EVAL, 'prom-o3el-ppw1/lib/x86_64-linux-gnu/dpdk/pmds-26.0/librte_net_mlx5.so.26.0')


def mixed(kind):
    """One group of 2 lanes on the first two lcores, an ordinary SQ on each of the next two."""
    c = dict(X.mk(kind, 1, 2, plain=True))
    c.update(name=c['name'] + '+2', n=4, lcores=X.LCORES[4], ips=[f'1.1.1.{k + 1}' for k in range(4)], plain_lcores=2)
    return c


for _kind in ('swsq', 'musq'):
    _c = mixed(_kind)
    X.CASES[_c['name']] = _c

ALONE = ('p_swsq1x2s', 'p_musq1x2')
MIXED = ('p_swsq1x2s+2', 'p_musq1x2+2')
P4E = {'burst': 32, 'mpw': 1}                      # ordinary SQs only, as they run on a mixed port
D_POINTS = (('p_rss2', 65.0), ('p_rss4', 92.0))    # finding 35: rss2 65.5 (UDP), p_rss4 92.0
G_START = {'p_swsq1x2s': 40.0, 'p_musq1x2': 44.0, 'p_swsq1x2s+2': 40.0, 'p_musq1x2+2': 44.0}
PLAIN_RATE = 10.0                                  # block G: each ordinary SQ beside the group
FIRST_RATE = 10.0                                  # block P: each of the first two queues
P_RATES = (16.0, 20.0, 24.0, 26.0)                 # block P: each of the last two queues
REPS = (1, 2)
K_CASES = ('swsq2x2s', 'musq2x2')
K_RATE = 58.95
SMOKE_RATE = 8.0

_dut_cmd = X.dut_cmd


def dut_cmd(c, csv_path, work='fixed:0', knob=None):
    k = knob or {}
    cmd = _dut_cmd(c, csv_path, work, knob)
    if c.get('plain_lcores'):
        cmd += f" --plain-lcores {c['plain_lcores']}"
    if k.get('mpw'):
        cmd += ' --devargs txq_mpw_en=1'
    if k.get('pmd') == 'o3':
        cmd = cmd.replace('MUSQ_BUILD=o3el ', 'MUSQ_BUILD=o3 ')
    return cmd


X.dut_cmd = dut_cmd

_start_sqns = X.start_sqns
RE_PLAIN_SQ = re.compile(r'TX queue (\d+): an ordinary SQ beside the group\(s\), SQN (0x[0-9a-f]+)')


def start_sqns(log_path):
    """The SQN guard counts the ordinary SQs behind the group too: they are created after it."""
    text = open(log_path, errors='replace').read()
    return _start_sqns(log_path) + [int(x, 16) for _, x in RE_PLAIN_SQ.findall(text)]


X.start_sqns = start_sqns


def per_src_of(target, knob):
    """Mpps per source (= per DUT queue) of a run with the plain= or first= knob, else None (an even split)."""
    k = knob or {}
    if 'plain' in k:
        return [target / 2, target / 2, float(k['plain']), float(k['plain'])]
    if 'first' in k:
        return [float(k['first']), float(k['first']), target / 2, target / 2]
    return None


def per_core(csv_path):
    """Per core over the steady 1 s windows, as the base harness picks them: RX Mpps, busy %, busy cycles a
    packet, mean RX burst."""
    win, secs = defaultdict(lambda: defaultdict(dict)), {}
    with open(csv_path) as f:
        for x in csv.reader(f):
            if len(x) != 11 or x[4] != '0':
                continue
            w = int(x[1])
            secs[w] = float(x[3])
            win[w][(x[5], x[6])][x[7]] = int(x[9])
    off = {w: win[w][('summary', 'port0')].get('offered_pps', 0) / secs[w] for w in win}
    top = max(off.values()) if off else 0
    plat = [w for w in sorted(win) if top and off[w] >= 0.98 * top]
    plat = plat[1:-1] if len(plat) >= 4 else plat
    T = sum(secs[w] for w in plat) or 1
    cores = sorted({i for w in win for s, i in win[w] if s == 'core'}, key=lambda i: int(re.sub(r'\D', '', i) or 0))
    out = []
    for c in cores:
        g = lambda m: sum(win[w][('core', c)].get(m, 0) for w in plat)  # noqa: E731
        u, a, n, b = g('cycles_used'), g('cycles_wasted'), g('rx_packets'), g('rx_bursts')
        out.append(dict(rx=n / T / 1e6, busy=100 * u / (u + a) if u + a else 0, cyc=u / n if n else 0,
                        burst=n / b if b else 0))
    return out


EXTRA_COLS = ['ok', 'why', 'pmd', 'plain_sqs', 'tx_mode', 'cyc_per_core', 'burst_per_core', 'cyc_first2', 'cyc_last2',
              'busy_first2', 'busy_last2', 'rx_first2_mpps', 'rx_last2_mpps']
X.COLS = EXTRA_COLS + X.COLS
_run_one = X.run_one


def run_one(block, name, target, tag, **kw):
    knob = kw.get('knob') or {}
    c = X.CASES[name]
    ps = per_src_of(target, knob)
    if ps is not None:
        kw['per_src'] = ps
    row = _run_one(block, name, target, tag, **kw)
    text = open(os.path.join(X.RAW, f'dut_{tag}.log'), errors='replace').read()
    pc = per_core(os.path.join(X.RAW, f'dut_{tag}.csv'))
    mean = lambda xs: sum(xs) / len(xs) if xs else 0  # noqa: E731
    m = re.search(r'TX burst mode: (.*)', text)
    ex = dict(pmd=knob.get('pmd', 'o3el'), plain_sqs=len(RE_PLAIN_SQ.findall(text)), tx_mode=m.group(1).strip() if m else '',
              cyc_per_core='/'.join(f"{p['cyc']:.1f}" for p in pc), burst_per_core='/'.join(f"{p['burst']:.1f}" for p in pc),
              cyc_first2=mean([p['cyc'] for p in pc[:2]]), cyc_last2=mean([p['cyc'] for p in pc[2:]]),
              busy_first2=mean([p['busy'] for p in pc[:2]]), busy_last2=mean([p['busy'] for p in pc[2:]]),
              rx_first2_mpps=sum(p['rx'] for p in pc[:2]), rx_last2_mpps=sum(p['rx'] for p in pc[2:]))
    row.update(ex)
    why = []
    want = c.get('plain_lcores', 0)
    if ex['plain_sqs'] != want:
        why.append(f"the DUT names {ex['plain_sqs']} ordinary SQ(s) beside the group, not {want}")
    if want and not re.search(r'Tx queues 2\.\.3 are ordinary SQs', text):
        why.append('no PMD line for the ordinary SQs')
    if knob.get('mpw') and 'MPW' not in ex['tx_mode'].replace('No MPW', ''):
        why.append(f"TX burst mode '{ex['tx_mode']}', not a multi-packet one")
    rx, tx = row['final_rx_per_core'].split('/'), row['final_tx_per_core'].split('/')
    if len(rx) != c['n'] or any(int(x) == 0 for x in rx):  # every lcore has one queue in these cases
        why.append(f"a core received nothing: {row['final_rx_per_core']}")
    row['ok'], row['why'] = not why, '; '.join(why)
    X.log(f"    {tag}: {'ok' if not why else 'NOT OK: ' + row['why']}; per core RX {row['rx_per_core_mpps']} Mpps, busy "
          f"{row['cpu_per_core']} %, cycles a packet {ex['cyc_per_core']}; whole run RX {'/'.join(rx)} TX {'/'.join(tx)}; "
          f"'{ex['tx_mode']}'")
    if why and block != 'SMOKE':
        raise X.BlockStop(f'{tag}: {row["why"]}')
    return row


X.run_one = run_one


def plan():
    """(block, method, case, knob, rate): rate is the strict search's start or the fixed target."""
    out = []
    for pmd in ('o3', 'o3el'):
        for case in K_CASES:
            out.append(('K', 'fixed', case, {'pmd': pmd} if pmd == 'o3' else None, K_RATE))
    for pmd in ('o3', 'o3el'):
        for case, start in D_POINTS:
            out.append(('D', 'strict', case, {'pmd': pmd} if pmd == 'o3' else None, start))
    for case in ALONE:
        out.append(('G', 'strict', case, None, G_START[case]))
    for case in MIXED:
        out.append(('G', 'strict', case, {'plain': PLAIN_RATE}, G_START[case]))
    for q in P_RATES:
        out.append(('P', 'fixed', 'p_rss4', dict(P4E, first=FIRST_RATE), 2 * q))
        for case in MIXED:
            out.append(('P', 'fixed', case, {'first': FIRST_RATE}, 2 * q))
    return out


def block(which):
    def run():
        for blk, method, case, knob, rate in plan():
            if blk != which:
                continue
            if method == 'strict':
                X.strict(blk, case, rate, knob=knob)
            else:
                for rep in REPS:
                    X.fixed(blk, case, rate, f'{blk}_{case}_{X.label(X.knob_label(knob))}_r{rate:g}_{rep}', knob=knob)
    return run


SMOKE_FORMS = (('p_rss4', {'pmd': 'o3'}), ('p_rss4', None), ('p_rss4', dict(P4E, first=SMOKE_RATE / 4)),
               ('p_swsq1x2s', None), ('p_swsq1x2s+2', {'plain': SMOKE_RATE / 4}),
               ('p_musq1x2', None), ('p_musq1x2+2', {'plain': SMOKE_RATE / 4}))


def smoke():
    """Every form once: 4 Mpps a queue, or 4 on the two queues the knob leaves to the target and 2 on the two
    it names. Pass: the base verdict (nothing refused, nothing lost, the offered rate reached); every core
    received and sent back the same count over the whole run; no ESP SN reorders; a mixed port names its group
    and 2 ordinary SQs (PMD and app lines); mpw=1 runs a multi-packet TX routine; the firmware healthy. A rerun
    of one form: E4_SMOKE_ONLY=<index> E4_SMOKE_SUFFIX=_rerun."""
    bad = []
    only, suffix = os.environ.get('E4_SMOKE_ONLY'), os.environ.get('E4_SMOKE_SUFFIX', '')
    for i, (case, knob) in enumerate(SMOKE_FORMS):
        if only and only != str(i):
            continue
        tag = f'SMOKE_{i}_{case}_{X.label(X.knob_label(knob))}{suffix}'
        if tag in X.done_tags('SMOKE'):
            continue
        rate = SMOKE_RATE if per_src_of(1, knob) or X.CASES[case]['n'] == 2 else 2 * SMOKE_RATE
        row = X.fixed('SMOKE', case, rate, tag, knob=knob)
        why = [row['why']] if not row['ok'] else []
        if not row['pass']:
            why.append(f"base verdict {row['limit']}")
        if row['final_rx_per_core'] != row['final_tx_per_core']:
            why.append(f"per core RX {row['final_rx_per_core']} but TX {row['final_tx_per_core']}")
        if int(row['sn_reorders']):
            why.append(f"{row['sn_reorders']} ESP SN reorders")
        X.log(f"SMOKE {case} {X.knob_label(knob)}: {'PASS' if not why else 'FAIL ' + '; '.join(why)} "
              f"(stranded {row['stranded']})")
        if why:
            bad.append(f'{case} {X.knob_label(knob)}')
    return bad


def dry():
    """--dry-run of every DUT form and of the requester forms. E4_DRY_BUILD=dev runs the DUT forms on the O2 build
    (build-nodoca-ppw1): the same option parser, before the o3 and o3el variants are rebuilt."""
    dev = os.environ.get('E4_DRY_BUILD') == 'dev'
    bad, seen = 0, set()
    for blk, method, case, knob, rate in plan():
        key = (case, X.knob_label({k: v for k, v in (knob or {}).items() if k not in ('plain', 'first')}))
        if key in seen:
            continue
        seen.add(key)
        cmd = X.dut_cmd(X.CASES[case], os.devnull, 'fixed:0', knob)
        show = cmd
        if dev:
            cmd = cmd.replace('MUSQ_BUILD=o3el ', '').replace('MUSQ_BUILD=o3 ', '')
        r = X.on(None, f'cd {REPO} && {cmd} --dry-run')
        ok = r.returncode == 0 and 'error' not in (r.stdout + r.stderr).lower()
        bad += not ok
        print(f"{'ok ' if ok else 'BAD'} {case} {X.knob_label(knob)}:\n      {show}")
        for ln in r.stdout.splitlines():
            if re.search(r"devargs='|plain_lcores=", ln):
                print('        ' + ln.strip()[:210])
        if not ok:
            print('    ' + (r.stderr.strip() or r.stdout.strip())[-400:])
    for case, knob, rate in (('swsq2x2s', None, K_RATE), ('p_rss2', None, 65.0), ('p_rss4', None, 92.0),
                             ('p_swsq1x2s+2', {'plain': PLAIN_RATE}, 40.0),
                             ('p_rss4', dict(P4E, first=FIRST_RATE), 52.0)):
        c = X.CASES[case]
        ps = per_src_of(rate, knob)
        cmd = X.req_cmd(c, sum(ps) if ps else rate, 128, ','.join(c['ips'] if c['traffic'] == 'hw2' else X.FLOW_IPS), ps)
        r = X.on(X.REQ, cmd + ' --dry-run')
        bad += r.returncode != 0
        print(f"{'ok ' if r.returncode == 0 else 'BAD'} {X.REQ} requester, {case} {X.knob_label(knob)} at {rate:g} Mpps:"
              f"\n      {cmd}")
    n = defaultdict(int)
    for blk, method, *_ in plan():
        n[(blk, method)] += 1
    print('plan: ' + ', '.join(f"{b} {k} {'strict searches' if m == 'strict' else f'forms x {len(REPS)} runs'}"
                               for (b, m), k in sorted(n.items())) + f'; smoke {len(SMOKE_FORMS)} runs')
    return bad


def preflight():
    probs = X.setup_problems()
    digest = f'cd {REPO} && LC_ALL=C sh -c "md5sum src/* scripts/run.sh"'
    if X.on(None, digest).stdout == X.on(X.REQ, digest).stdout:
        probs = [p for p in probs if 'has other sources' not in p]
    probs += X.host_problems(None, X.DUT, sorted({18} | set(X.L4)), True) + \
        X.host_problems(X.REQ, X.REQ, [0] + X.REQ_LCORES, False)
    src = max(os.path.getmtime(os.path.join(REPO, 'src', f)) for f in os.listdir(os.path.join(REPO, 'src')))
    for b in BUILDS:
        exe = os.path.join(REPO, b, 'musq-testapp')
        if not os.path.exists(exe) or os.path.getmtime(exe) < src:
            probs.append(f'{b} is older than src/: rebuild it')
    if X.sh(f"grep -a -c sq_grp_txqs {NEW_PMD}").stdout.strip() in ('', '0'):
        probs.append('the installed o3el PMD has no sq_grp_txqs: scripts/build_prom_o3.sh o3el-ppw1')
    for p in probs:
        print('problem: ' + p)
    return probs


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', choices=['dry', 'plan', 'preflight', 'smoke', 'run'])
    a = ap.parse_args()
    os.makedirs(X.RAW, exist_ok=True)
    if a.mode == 'plan':
        for blk, method, case, knob, rate in plan():
            ps = per_src_of(rate, knob)
            what = f'strict search from {rate:g} Mpps' if method == 'strict' else f'{rate:g} Mpps x {len(REPS)} runs'
            print(f"{blk} {case:13s} {X.knob_label(knob):24s} {what}"
                  + (f" (per queue {'/'.join(f'{x:g}' for x in ps)})" if ps else ''))
        return 0
    if a.mode == 'dry':
        return 1 if dry() else 0
    if preflight():
        return 1
    if a.mode == 'preflight':
        return 0
    X.sqn['reset'] = True  # gated (X.reset_allowed): only when the SQN guard needs it, no VF, michlpd idle
    X.init_sqns()
    X.log(f"e4 {a.mode}: highest SQN since boot/reset {X.sqn['max'] and hex(X.sqn['max'])}")
    try:
        if a.mode == 'smoke':
            return 1 if smoke() else 0
        return X.run_blocks(['K', 'D', 'G', 'P'])
    except (X.BlockStop, X.Fatal) as e:
        X.log(f'STOPPED: {e}')
        return 2


for _b in ('K', 'D', 'G', 'P'):
    X.BLOCKS[_b] = block(_b)

if __name__ == '__main__':
    sys.exit(main())
