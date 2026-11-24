#!/usr/bin/env python3
"""Stage S2 of the elastic plan on the NIC, 2026-11-23: a bucket of the NIC's group hash moves to a new group while
traffic flows, and the rings are brought into step again.

Questions:
  1. A flow (an SA) that shares a ring with another is moved to a group that was off. Does the new ring start in
     step from its first packet, what is lost and reordered across the move, and how long are the new lanes held?
  2. Fast gate against strict gate: what does waiting for the old ring cost and gain (order of the moved flow
     across the move, packets lost while the new lanes are held), at --rxd 1024 and 4096?
  3. The ring the flow left: after the align step, is it in SN order again, with what it was overloaded by gone?
     (The user's rule: a ring is realigned only once it is back to normal load.)
  4. After all steps, do both rings carry what two rings carry when each SA has its own from the start?

Cases (finding 35's harness, ../../swsq-stride-2026-11-06/harness/campaign.py, imported): musq2x4 and swsq2x4s, two
groups of 4 lanes, DUT lcores 14,16,20,...,30, main 18, MUSQ_BUILD=o3el (the pipelines SDK with hash buckets),
--pkts-per-wqe 1 --rxd 1024 --txd 16384 --devargs mu_sq_comp_n=128 (mu_sq also --db-wqes 128), esp_rr, the ESP
header kept to the app, work fixed:0. Two NIC-ESP SAs, A from 1.1.1.1 and B from 1.1.1.2 (4 requester lcores each,
half the rate each), --frame-size 162 on the wire, 1 s of warm-up and 14 s.

Variants (knob v), appended to the DUT command. All have
--buckets 64 --elastic --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300:
  st     --elastic-start 4                    both groups on from the start, each SA in its own ring: the reference
  sh     --elastic-start 4,off                group 1 off: both SAs share ring 0 for the whole run
  mvf    --elastic-start 4,off --reconf 4:1=4,5:ip1.1.1.2=1,9:relearn=0 --el-gate fast
         at 4 s group 1's cores come on, at 5 s B's bucket moves to group 1, at 9 s ring 0 learns A again and aligns
  mvs    the same with --el-gate strict
  mvs4   the same with --el-gate strict --el-hold-us 1000 --rxd 4096
  k      block K only, on MUSQ_BUILD=o3 without buckets: --elastic --sn-recovery on ... (finding 51's "elr")
The --reconf times count from the first packet.

Blocks, 2 runs each, a fresh DUT every run:
  K   regression of the plain path: musq2x2 and swsq2x2s, variant k, at 58.95 Mpps (finding 51: 124.8 and 146.6
      busy cycles a packet)
  M   the steps below the ring's limit: st, sh, mvf, mvs, mvs4 at 20 Mpps (10 per SA)
  O   the steps from an overloaded ring: st, sh, mvf, mvs, mvs4 at 50 Mpps (25 per SA; one ring carries 42-46)

Follow-up, block L (the same day): the order of a moved flow ACROSS the move, which blocks M and O cannot show
(the moved SA shares its ring before the move and is out of order there already). One SA alone, A from 1.1.1.1 on
all 8 requester lcores, in SN order on ring 0; at 2 s group 1 comes on, at 4 s the SA's bucket moves to group 1.
Warm-up 1 s and 8 s. Variants:
  lf       --elastic-start 4,off --reconf 2:1=4,4:ip1.1.1.1=1 --el-gate fast
  ls100    the same with --el-gate strict --el-hold-us 100       ls300, ls1000: holds of 300 and 1000 us
  ls1000r  strict, --el-hold-us 1000 --rxd 4096
  L   lf, ls100, ls300, ls1000, ls1000r on musq2x4 and swsq2x4s at 10 and 30 Mpps, 2 runs each

Second follow-up, blocks L2 and O2 (the same day), after a change in src/: a marked lane rings a doorbell the PMD
held back at once, and one that has gone idle posts empty slots until the NIC has completed what it had posted
(--el-drain-pad, on by default), so the ring a flow left reports its drain.
  L2  block L again with the new binary: lf, ls300, ls1000, and ls300n = ls300 with --el-drain-pad off (the
      control: the doorbell at the mark without the padding), on both cases at 10 and 30 Mpps, 2 runs each
  O2  the old ring still fed (nothing should change): mvf and mvs4 of block O at 50 Mpps, 2 runs each

Blocks L2 and O2 ran on the first version of that change (each lane padded by itself, 32 slots at a time once it
was idle; --el-drain-pad on|off). It left the old ring's lanes at different offsets and could leave one lane of a
software-shared SQ padding alone. Blocks L3 and O3 are the same runs on the second version: every marked lane
posts the same --el-drain-pad N slots (128) behind its mark.
  L3  lf, ls300, ls1000, and ls300z = ls300 with --el-drain-pad 0, on both cases at 10 and 30 Mpps, 2 runs each
  O3  mvf and mvs4 of block O at 50 Mpps, 2 runs each
The L2 / O2 command lines no longer parse (ls300n had --el-drain-pad off): `dry` leaves them out.

  s2.py dry | plan | preflight | smoke | run | smoke-l | run-l | smoke-l2 | run-l2 | smoke-l3 | run-l3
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
BUILDS = ('build-ppw1-o3el', 'build-nodoca-ppw1-o3el', 'build-ppw1-o3', 'build-nodoca-ppw1-o3')

FRAME = 162
DUR = 14
B_SRC = X.FLOW_IPS[1]
R1 = ' --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300'
BK = ' --buckets 64 --elastic' + R1
T_ON, T_MOVE, T_ALIGN = 4, 5, 9
MOVE = f' --elastic-start 4,off --reconf {T_ON}:1=4,{T_MOVE}:ip{B_SRC}=1,{T_ALIGN}:relearn=0'
VARIANT = {
    'st': BK + ' --elastic-start 4',
    'sh': BK + ' --elastic-start 4,off',
    'mvf': BK + MOVE + ' --el-gate fast',
    'mvs': BK + MOVE + ' --el-gate strict',
    'mvs4': BK + MOVE + ' --el-gate strict --el-hold-us 1000 --rxd 4096',
    'k': ' --elastic' + R1,
}
A_SRC = X.FLOW_IPS[0]
L_ON, L_MOVE, L_DUR = 2, 4, 8
LONE = f' --elastic-start 4,off --reconf {L_ON}:1=4,{L_MOVE}:ip{A_SRC}=1'
VARIANT.update({
    'lf': BK + LONE + ' --el-gate fast',
    'ls100': BK + LONE + ' --el-gate strict --el-hold-us 100',
    'ls300': BK + LONE + ' --el-gate strict --el-hold-us 300',
    'ls1000': BK + LONE + ' --el-gate strict --el-hold-us 1000',
    'ls1000r': BK + LONE + ' --el-gate strict --el-hold-us 1000 --rxd 4096',
})
VARIANT['ls300n'] = VARIANT['ls300'] + ' --el-drain-pad off'
L_VARS = ('lf', 'ls100', 'ls300', 'ls1000', 'ls1000r')      # block L
L2_VARS = ('lf', 'ls300', 'ls1000', 'ls300n')                # block L2
O2_VARS = ('mvf', 'mvs4')                                    # block O2
VARIANT['ls300z'] = VARIANT['ls300'] + ' --el-drain-pad 0'
L3_VARS = ('lf', 'ls300', 'ls1000', 'ls300z')                # block L3
LONES = L_VARS + ('ls300n', 'ls300z')
L_RATES = (10.0, 30.0)
MOVES = ('mvf', 'mvs', 'mvs4')
REPS = (1, 2)
CASES = ('musq2x4', 'swsq2x4s')
K_CASES = ('musq2x2', 'swsq2x2s')
K_RATE = 58.95
RATES = {'M': 20.0, 'O': 50.0}
# Phases, as 1 s windows. The requester's table w (from 1, after its warm-up second) is seconds w .. w + 1 of its
# sending, and the DUT's steps count from the first packet, so a step at T s falls in the requester's window T. The
# DUT's own windows are up to a second off that grid: its window w (0 = the one traffic starts in) may hold second
# w or w + 1, so a step's DUT-side effects are looked for in windows T and T + 1.
PHASES = {                  # name: (requester windows, DUT windows)
    'shared': ((2, 3), (2, 3)),                 # both SAs on ring 0 (mv*, sh); group 1 comes on at 4 s: no effect
    'move': ((T_MOVE,), (T_MOVE, T_MOVE + 1)),  # the move
    'after': ((7, 8), (7, 8)),                  # B on ring 1; ring 0 still places by fill count
    'align': ((T_ALIGN,), (T_ALIGN, T_ALIGN + 1)),
    'end': ((11, 12, 13), (11, 12, 13)),        # every step done
}
# Block L: the one SA is on ring 0 in seconds 1-3 (group 1 comes on at 2 s: no effect), moves in second 4, and is
# on ring 1 from then on.
L_PHASES = {
    'shared': ((1, 2, 3), (1, 2, 3)),
    'move': ((L_MOVE,), (L_MOVE, L_MOVE + 1)),
    'after': ((5, 6, 7), (6, 7)),
    'align': ((), ()),
    'end': ((), ()),
}
LANE = ('rx_packets', 'tx_packets', 'tx_drops', 'tx_skips', 'sn_gap_slots', 'sn_late', 'sn_foreign', 'sn_rebase',
        'sn_skip_short', 'sn_guard', 'sn_guard_slots', 'sn_idle_pad', 'sn_other_sa', 'sn_shared', 'sn_align_pad',
        'sn_drain_pad')
EXTRA_COLS = (['variant', 'ok', 'why', 'on_handovers', 'move_gate', 'move_nic_us', 'move_step_us', 'move_lanes',
               'move_reported', 'move_off', 'move_pad', 'move_held_us', 'move_old', 'move_drain_us', 'align_lanes',
               'align_reported', 'align_off', 'align_pad', 'align_us', 'end_g0', 'end_g1', 'end_g0_by_sn',
               'end_g1_by_sn', 'end_offsets_equal'] +
              [f'{p}_{k}' for p in ('shared', 'move', 'after', 'align', 'end')
               for k in ('reord_a', 'reord_b', 'rx_a', 'rx_b', 'refused', 'rx_missed', 'fwd_mpps')] +
              ['req_windows', 'reord_a_series', 'reord_b_series', 'refused_series', 'missed_series', 'gap_series'] +
              [f'tot_{k}' for k in LANE])
COLS = EXTRA_COLS + X.COLS

_dut_cmd = X.dut_cmd


def dut_cmd(c, csv_path, work='fixed:0', knob=None):
    v = (knob or {}).get('v', 'st')
    cmd = _dut_cmd(c, csv_path, work, knob) + VARIANT[v]
    return cmd.replace('MUSQ_BUILD=o3el ', 'MUSQ_BUILD=o3 ') if v == 'k' else cmd


X.dut_cmd = dut_cmd
X.COLS = COLS

# The base harness sends for 7 s; the steps need 14. Its requester command is built here with this run's length.
RUN_S = [DUR]
_req_cmd = X.req_cmd


ONE_SA = [False]  # block L: the requester sends one SA, from A_SRC on all its lcores


def req_cmd(c, target, frame=128, ips=None, per_src=None, dur=7, stream_tag=None):
    return _req_cmd(c, target, frame, A_SRC if ONE_SA[0] else ips, per_src, RUN_S[0], stream_tag)


X.req_cmd = req_cmd

RE_ON = re.compile(r'elastic: group 1: 0 -> 4 cores, (\d+) lane\(s\) handed over')
RE_MOVE = re.compile(r'elastic: bucket \d+: group 0 -> 1 \((\w+) gate\), NIC update ([\d.]+) us, step ([\d.]+) us; '
                     r'new ring: (.*?); old ring: (.*)')
RE_RING = re.compile(r'(\d+) of (\d+) lanes in step at offset (-?\d+) \((\d+) reported.*?\), (\d+) empty slot\(s\), '
                     r'held ([\d.]+) us')
RE_ALIGN = re.compile(r'elastic: group 0 aligned after learning its SA again: (\d+) of (\d+) lanes in step at offset '
                      r'(-?\d+) \((\d+) reported\), (\d+) empty slot\(s\), in ([\d.]+) us')
RE_END = re.compile(r'elastic: group (\d) at the end: (\d+) core\(s\), (\d+) bucket\(s\), (\d+) of (\d+) lanes place by '
                    r'SN, offsets (\S+) \((equal|not equal)\), positions (\S+)')
RE_DELTA = re.compile(r'\(\+([\d,]+)\)')


def dut_windows(csv_path):
    """Per 1 s window of the DUT's CSV, from the first with traffic: offered, forwarded (TX packets), TX refused
    (the cores' tx_drops), RX missed + NIC discards. (Until 2026-11-23 14:00 a single stray frame counted as the
    start: the campaign's run M_musq2x4_mvf_20_1 was recorded with its DUT seconds 4 early; build_xlsx.py counts
    the phases again from the raw files.)"""
    win, secs = defaultdict(dict), {}
    with open(csv_path) as f:
        for x in csv.reader(f):
            if len(x) != 11 or x[4] != '0':
                continue
            w = int(x[1])
            secs[w] = float(x[3])
            win[w][(x[5], x[6], x[7])] = int(x[9])
    out = []
    for w in sorted(win):
        d = win[w]
        rx = d.get(('summary', 'port0', 'offered_pps'), 0)
        if not out and rx < 1000:  # a stray frame before the traffic is not its start
            continue
        out.append(dict(secs=secs[w], offered=rx,
                        fwd=sum(v for (sc, _, m), v in d.items() if sc == 'core' and m == 'tx_packets'),
                        refused=sum(v for (sc, _, m), v in d.items() if sc == 'core' and m == 'tx_drops'),
                        missed=d.get(('port', 'port0', 'rx_missed'), 0) + d.get(('summary', 'port0', 'nic_discards'), 0)))
    return out


def finals(csv_path):
    tot = defaultdict(int)
    with open(csv_path) as f:
        for x in csv.reader(f):
            if len(x) == 11 and x[4] == '1' and x[5] == 'core' and x[7] in LANE:
                tot[x[7]] += int(x[8])
    return tot


def req_windows(log_path):
    """The requester's per-core tables, one per 1 s window after its warm-up: per window the ESP SN reorders, the
    SN gaps and the responses received of each SA (the first half of the lcores sends and receives SA A, the second
    SA B)."""
    out, cur = [], None
    for ln in open(log_path, errors='replace'):
        if ln.startswith('=== Per-core'):
            cur = {}
            out.append(cur)
            continue
        if cur is None:
            continue
        head, _, rest = ln.partition('|')
        key = {'ESP SN reorders': 'reord', 'ESP SN gap pkts': 'gap', 'RX pkts (+win)': 'rx'}.get(head.strip())
        if not key:
            continue
        cells = rest.rstrip('\n').split('|')
        if key == 'rx':
            vals = [int(re.sub(r'[^\d]', '', c) or 0) for c in cells]
        else:
            vals = [int(m.group(1).replace(',', '')) if (m := RE_DELTA.search(c)) else 0 for c in cells]
        h = len(vals) // 2
        cur[key + '_a'], cur[key + '_b'] = sum(vals[:h]), sum(vals[h:])
    return [w for w in out if 'reord_a' in w]


def phase(rq, dw, name, phases=None):
    """Sums over a phase's requester windows and DUT windows."""
    rw, dws = (phases or PHASES)[name]
    r = [rq[w - 1] for w in rw if 0 < w <= len(rq)]
    d = [dw[w] for w in dws if w < len(dw)]
    secs = sum(x['secs'] for x in d) or 1
    return dict(reord_a=sum(x.get('reord_a', 0) for x in r), reord_b=sum(x.get('reord_b', 0) for x in r),
                rx_a=sum(x.get('rx_a', 0) for x in r), rx_b=sum(x.get('rx_b', 0) for x in r),
                refused=sum(x['refused'] for x in d), rx_missed=sum(x['missed'] for x in d),
                fwd_mpps=sum(x['fwd'] for x in d) / secs / 1e6)


def verdict(v, rate, row):
    """What must hold for the steps to count as working; everything else is recorded."""
    why = []
    stray = X.STRAY
    if int(row['stranded'] or 0) > 0 or int(row['stranded'] or 0) < -stray:
        why.append(f"stranded {row['stranded']}")
    if v == 'k':
        if not row['base_pass']:
            why.append(row['limit'])
        return why
    if v in LONES:
        if row['end_offsets_equal'] != 'yes':
            why.append('lanes not in step at the end')
        if row['on_handovers'] != 4:
            why.append(f"group 1 came on with {row['on_handovers']} hand-overs")
        if row['move_lanes'] != 4:
            why.append(f"the new ring started with {row['move_lanes']} of 4 lanes in step")
        # the SA is in order and nothing is lost outside the move's own seconds
        for p in ('shared', 'after'):
            for k in ('reord_a', 'reord_b', 'refused', 'rx_missed'):
                if row[f'{p}_{k}']:
                    why.append(f"{'before' if p == 'shared' else 'after'} the move: {k} {row[f'{p}_{k}']}")
        return why
    if row['end_offsets_equal'] != 'yes' and v != 'sh':
        why.append('lanes not in step at the end')
    if v in MOVES:
        if row['on_handovers'] != 4:
            why.append(f"group 1 came on with {row['on_handovers']} hand-overs")
        if row['move_lanes'] != 4:
            why.append(f"the new ring started with {row['move_lanes']} of 4 lanes in step")
        if row['align_lanes'] != 4:
            why.append(f"ring 0 aligned with {row['align_lanes']} of 4 lanes")
    if v != 'sh':
        # every step done (st: the whole run): in order, nothing refused or lost
        for k in ('reord_a', 'reord_b', 'refused', 'rx_missed'):
            if row[f'end_{k}']:
                why.append(f"end phase: {k} {row[f'end_{k}']}")
    if v in MOVES and rate <= RATES['M']:
        # below the ring's limit nothing may be lost outside the move's own window
        for p in ('shared', 'after', 'align'):
            if row[f'{p}_refused'] or row[f'{p}_rx_missed']:
                why.append(f"{p} phase: refused {row[f'{p}_refused']}, RX missed {row[f'{p}_rx_missed']}")
    if v == 'st' and (int(row['rx_lost_whole_run']) > stray or int(row['refused_whole_run'])):
        why.append(f"whole run: RX lost {row['rx_lost_whole_run']}, refused {row['refused_whole_run']}")
    return why


_run_one = X.run_one


def run_one(block, name, target, tag, **kw):
    v = (kw.get('knob') or {}).get('v', 'st')
    RUN_S[0] = 7 if v == 'k' else L_DUR if v in LONES else DUR
    ONE_SA[0] = v in LONES
    row = _run_one(block, name, target, tag, **kw)
    row['base_pass'] = row.get('pass')
    ccsv = os.path.join(X.RAW, f'dut_{tag}.csv')
    text = open(os.path.join(X.RAW, f'dut_{tag}.log'), errors='replace').read()
    ex = dict.fromkeys(EXTRA_COLS, '')
    ex['variant'] = v
    m = RE_ON.search(text)
    ex['on_handovers'] = int(m.group(1)) if m else 0
    m = RE_MOVE.search(text)
    if m:
        ex.update(move_gate=m.group(1), move_nic_us=float(m.group(2)), move_step_us=float(m.group(3)))
        r = RE_RING.search(m.group(4))
        if r:
            ex.update(move_lanes=int(r.group(1)), move_off=int(r.group(3)), move_reported=int(r.group(4)),
                      move_pad=int(r.group(5)), move_held_us=float(r.group(6)))
        else:
            ex.update(move_lanes=0)
        old = m.group(5).strip()
        ex['move_old'] = old
        d = re.search(r'drained ([\d.]+) us', old)
        ex['move_drain_us'] = float(d.group(1)) if d and not old.startswith('not') else ''
    m = RE_ALIGN.search(text)
    if m:
        ex.update(align_lanes=int(m.group(1)), align_off=int(m.group(3)), align_reported=int(m.group(4)),
                  align_pad=int(m.group(5)), align_us=float(m.group(6)))
    equal = []
    for g, _cores, _bk, by_sn, lanes, offs, eq, _pos in RE_END.findall(text):
        ex[f'end_g{g}'] = f'{by_sn}/{lanes} by SN, offsets {offs}'
        ex[f'end_g{g}_by_sn'] = int(by_sn)
        equal.append(eq == 'equal' and by_sn == lanes)
    ex['end_offsets_equal'] = 'yes' if equal and all(equal) else 'no'
    dw = dut_windows(ccsv)
    rq = req_windows(os.path.join(X.RAW, f'req_{tag}.log'))
    for p in PHASES:
        if v == 'k':
            continue
        for k, val in phase(rq, dw, p, L_PHASES if v in LONES else None).items():
            ex[f'{p}_{k}'] = val
    ex['gap_series'] = '/'.join(str(w.get('gap_a', 0) + w.get('gap_b', 0)) for w in rq)
    ex['req_windows'] = len(rq)
    ex['reord_a_series'] = '/'.join(str(w.get('reord_a', 0)) for w in rq)
    ex['reord_b_series'] = '/'.join(str(w.get('reord_b', 0)) for w in rq)
    ex['refused_series'] = '/'.join(str(w['refused']) for w in dw)
    ex['missed_series'] = '/'.join(str(w['missed']) for w in dw)
    tot = finals(ccsv)
    ex.update({f'tot_{k}': tot.get(k, 0) for k in LANE})
    row.update(ex)
    why = verdict(v, target, row)
    row['ok'], row['why'] = not why, '; '.join(why)
    extra = ''
    if v in MOVES:
        extra = (f" | move ({ex['move_gate']}): {ex['move_lanes']} of 4 lanes in step, held {ex['move_held_us']} us, "
                 f"NIC {ex['move_nic_us']} us, old ring {ex['move_old']}; the move's window: reorders A {ex['move_reord_a']} "
                 f"B {ex['move_reord_b']}, RX missed {ex['move_rx_missed']}, refused {ex['move_refused']}; ring 0 "
                 f"aligned {ex['align_lanes']} of 4, {ex['align_pad']} empty slots")
    if v in LONES:
        extra = (f" | move ({ex['move_gate']}): {ex['move_lanes']} of 4 lanes in step, held {ex['move_held_us']} us, "
                 f"NIC {ex['move_nic_us']} us, old ring {ex['move_old']}; the move's second: reorders "
                 f"{ex['move_reord_a'] + ex['move_reord_b']}, max back {row.get('sn_max_back', '')}, RX missed "
                 f"{ex['move_rx_missed']}, refused {ex['move_refused']}, drain pad slots {tot.get('sn_drain_pad', 0)} "
                 f"| reorders a second "
                 f"{'/'.join(str(int(a) + int(b)) for a, b in zip(ex['reord_a_series'].split('/'), ex['reord_b_series'].split('/')))}"
                 f" | SN gaps a second {ex['gap_series']} | end: {ex['end_g0']}; {ex['end_g1']}")
    elif v != 'k':
        extra += (f" | reorders A {ex['reord_a_series']} B {ex['reord_b_series']} | end: {ex['end_g0']}; {ex['end_g1']}")
    X.log(f"    {tag}: {'OK' if not why else 'NOT OK: ' + row['why']}, forwarded {row['forwarded_mpps']:.2f} of "
          f"{row['offered_mpps']:.2f} Mpps, {row['cyc_per_pkt']:.1f} cyc/pkt, stranded {row['stranded']}{extra}")
    return row


X.run_one = run_one


def plan():
    out = [('K', case, 'k', K_RATE) for case in K_CASES]
    for blk in ('M', 'O'):
        for v in ('st', 'sh', 'mvf', 'mvs', 'mvs4'):
            for case in CASES:
                out.append((blk, case, v, RATES[blk]))
    for blk, vs in (('L', L_VARS), ('L2', L2_VARS), ('L3', L3_VARS)):
        for rate in L_RATES:
            for v in vs:
                for case in CASES:
                    out.append((blk, case, v, rate))
    for blk in ('O2', 'O3'):
        for v in O2_VARS:
            for case in CASES:
                out.append((blk, case, v, RATES['O']))
    return out


def block(which):
    def run():
        for rep in REPS:
            for blk, case, v, rate in plan():
                if blk == which:
                    X.fixed(blk, case, rate, f'{blk}_{case}_{v}_{rate:g}_{rep}', work='fixed:0', knob={'v': v},
                            frame=FRAME)
    return run


def smoke():
    """At 8 Mpps (4 per SA): st, mvf and mvs on musq2x4; mvs, mvs4 and mvf on swsq2x4s. Every step must be logged
    and take all 4 lanes; both rings in step at the end; the end phase in order with nothing refused or lost;
    nothing refused in the whole run, nothing lost outside the move's windows; nothing stranded. A rerun of one
    case: S2_SMOKE_ONLY=<case>:<variant> S2_SMOKE_SUFFIX=_rerun."""
    bad = []
    only, suffix = os.environ.get('S2_SMOKE_ONLY'), os.environ.get('S2_SMOKE_SUFFIX', '')
    for case, v in (('musq2x4', 'st'), ('musq2x4', 'mvf'), ('swsq2x4s', 'mvs'), ('swsq2x4s', 'mvs4'),
                    ('musq2x4', 'mvs'), ('swsq2x4s', 'mvf')):
        if only and only != f'{case}:{v}':
            continue
        tag = f'SMOKE_{case}_{v}{suffix}'
        if tag in X.done_tags('SMOKE'):
            continue
        row = X.fixed('SMOKE', case, 8.0, tag, work='fixed:0', knob={'v': v}, frame=FRAME)
        why = [row['why']] if not row['ok'] else []
        if v in MOVES and row['move_refused']:
            why.append(f"the move's windows refused {row['move_refused']} packets")
        if int(row['refused_whole_run']):
            why.append(f"refused in the whole run: {row['refused_whole_run']}")
        X.log(f"SMOKE {case} {v}: {'PASS' if not why else 'FAIL ' + '; '.join(why)}")
        if why:
            bad.append(f'{case} {v}')
    return bad


def smoke_l(blk='SMOKEL'):
    """Block L (and L2, as SMOKE2) at 8 Mpps: lf on musq2x4 and ls300 on swsq2x4s. Both steps must take all 4
    lanes; both rings in step at the end; the SA in order with nothing refused or lost outside the move's seconds;
    nothing refused in the whole run; nothing stranded."""
    bad = []
    only, suffix = os.environ.get('S2_SMOKE_ONLY'), os.environ.get('S2_SMOKE_SUFFIX', '')
    for case, v in (('musq2x4', 'lf'), ('swsq2x4s', 'ls300')):
        if only and only != f'{case}:{v}':
            continue
        tag = f'{blk}_{case}_{v}{suffix}'
        if tag in X.done_tags(blk):
            continue
        row = X.fixed(blk, case, 8.0, tag, work='fixed:0', knob={'v': v}, frame=FRAME)
        why = [row['why']] if not row['ok'] else []
        if int(row['refused_whole_run']):
            why.append(f"refused in the whole run: {row['refused_whole_run']}")
        X.log(f"SMOKE {case} {v}: {'PASS' if not why else 'FAIL ' + '; '.join(why)}")
        if why:
            bad.append(f'{case} {v}')
    return bad


def dry():
    """--dry-run of every DUT form and of the requester. S2_DRY_BUILD=dev runs the DUT forms on the O2 build
    (build-ppw1): the option parser is the same source, and it lets the forms be checked before the o3 and o3el
    variants are rebuilt."""
    dev = os.environ.get('S2_DRY_BUILD') == 'dev'
    bad, seen = 0, set()
    for blk, case, v, _ in plan():
        if (case, v) in seen or v == 'ls300n':  # ls300n: block L2's control, for the first version of the binary
            continue
        seen.add((case, v))
        cmd = X.dut_cmd(X.CASES[case], os.devnull, 'fixed:0', {'v': v})
        show = cmd
        if dev:
            cmd = cmd.replace('MUSQ_BUILD=o3el ', '').replace('MUSQ_BUILD=o3 ', '')
        r = X.on(None, f'cd {REPO} && {cmd} --dry-run')
        ok = r.returncode == 0 and 'error' not in (r.stdout + r.stderr).lower()
        bad += not ok
        lines = [ln.strip() for ln in r.stdout.splitlines() if re.search(r'elastic=|el_gate=|buckets=|rxd=', ln)]
        print(f"{'ok ' if ok else 'BAD'} {case} {v}:\n      {show}")
        for ln in lines:
            print('        ' + ln[:200])
        if not ok:
            print('    ' + (r.stderr.strip() or r.stdout.strip())[-400:])
    for case, rate, one in ((CASES[0], RATES['M'], False), (CASES[0], RATES['O'], False), (K_CASES[0], K_RATE, False),
                            (CASES[0], L_RATES[0], True), (CASES[0], L_RATES[1], True)):
        RUN_S[0] = 7 if case in K_CASES else L_DUR if one else DUR
        ONE_SA[0] = one
        cmd = X.req_cmd(X.CASES[case], rate, FRAME, ','.join(X.FLOW_IPS))
        r = X.on(X.REQ, cmd + ' --dry-run')
        bad += r.returncode != 0
        print(f"{'ok ' if r.returncode == 0 else 'BAD'} {X.REQ} requester, {case} at {rate:g} Mpps:\n      {cmd}")
    n = defaultdict(int)
    for b, *_ in plan():
        n[b] += len(REPS)
    print('runs: ' + ', '.join(f'{b} {n[b]}' for b in ('K', 'M', 'O', 'L', 'L2', 'O2', 'L3', 'O3')) +
          f', total {sum(n.values())}')
    return bad


def preflight():
    probs = X.setup_problems()
    # The base harness compares `cat src/* | md5sum` of the two hosts, and the order of src/* follows each shell's
    # locale: with elastic_ctl.hpp and elastic_lane.hpp beside elastic.cpp the two orders differ. Compare the files
    # one by one, in one fixed order, before believing it.
    digest = f'cd {REPO} && LC_ALL=C sh -c "md5sum src/* scripts/run.sh"'
    if X.on(None, digest).stdout == X.on(X.REQ, digest).stdout:
        probs = [p for p in probs if 'has other sources' not in p]
    probs += X.host_problems(None, X.DUT, sorted({18} | set(X.L8)), True) + \
        X.host_problems(X.REQ, X.REQ, [0] + X.REQ_LCORES, False)
    src = max(os.path.getmtime(os.path.join(REPO, 'src', f)) for f in os.listdir(os.path.join(REPO, 'src')))
    for b in BUILDS:
        exe = os.path.join(REPO, b, 'musq-testapp')
        if not os.path.exists(exe) or os.path.getmtime(exe) < src:
            probs.append(f'{b} is older than src/: rebuild it (ninja -C {b})')
    for p in probs:
        print('problem: ' + p)
    return probs


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', choices=['dry', 'plan', 'preflight', 'smoke', 'run', 'smoke-l', 'run-l', 'smoke-l2',
                                     'run-l2', 'smoke-l3', 'run-l3'])
    a = ap.parse_args()
    os.makedirs(X.RAW, exist_ok=True)
    if a.mode == 'plan':
        for rep in REPS:
            for blk, case, v, rate in plan():
                print(f'{blk} {case:9s} {v:5s} {rate:6.2f} Mpps  run {rep}')
        return 0
    if a.mode == 'dry':
        return 1 if dry() else 0
    if preflight():
        return 1
    if a.mode == 'preflight':
        return 0
    X.sqn['reset'] = True  # gated (X.reset_allowed): only when the SQN guard needs it, no VF, michlpd idle
    X.init_sqns()
    X.log(f"s2 {a.mode}: highest SQN since boot/reset {X.sqn['max'] and hex(X.sqn['max'])}")
    try:
        if a.mode == 'smoke':
            return 1 if smoke() else 0
        if a.mode == 'smoke-l':
            return 1 if smoke_l() else 0
        if a.mode in ('smoke-l2', 'smoke-l3'):
            return 1 if smoke_l('SMOKE2' if a.mode == 'smoke-l2' else 'SMOKE3') else 0
        return X.run_blocks({'run-l': ['L'], 'run-l2': ['L2', 'O2'], 'run-l3': ['L3', 'O3']}.get(a.mode, ['K', 'M', 'O']))
    except (X.BlockStop, X.Fatal) as e:
        X.log(f'STOPPED: {e}')
        return 2


for _b in ('K', 'M', 'O', 'L', 'L2', 'O2', 'L3', 'O3'):
    X.BLOCKS[_b] = block(_b)

if __name__ == '__main__':
    sys.exit(main())
