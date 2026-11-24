#!/usr/bin/env python3
"""Dynamic traffic against the elastic layout, 2026-11-24: flows start, grow and join while the DUT's groups take
cores, move a flow to another ring, and fall back to RSS. The DUT's steps are scripted (--reconf) at fixed times
on the requester's rate schedule (--rps-steps); the automatic policy (stage S4) is not built.

A flow here is one SA (one source address, one ESP sequence-number stream from the requester's NIC). Inside it
the requester cycles 256 source ports, so after the DUT's NIC strips ESP an RSS hash can spread it over cores (an
IPsec tunnel carrying many connections). The requester checks the order of every (lcore, port) sequence.

Scenarios (one DUT start and one timeline per run; t in seconds from the first packet):
  q     check: flow A at 20 Mpps, at 1 s group 0 turns to RSS (fast gate), at 2 s A goes to 55 Mpps. Does RSS
        mode carry 55 Mpps on group 0's 4 cores, and does the requester take every response? (The D3 rate.)
  cj    a core joins a loaded group, ahead of overload. Group 0 starts with 1 core on its 4 lanes, group 1 off.
        A: 10 Mpps, 16 at 3 s; group 0 -> 2 cores at 5 s; A 30 at 7 s; group 0 -> 4 cores at 9 s; A 38 at 11 s.
  cjl   a core joins an overloaded group. Group 0 with 1 core; A: 10 Mpps, 28 at 3 s (beyond one core);
        group 0 -> 2 cores at 6 s; group 0 aligned at 8 s.
  mig   a second flow joins, shares the ring, migrates. Group 0 with 4 cores, group 1 off. A 18 Mpps; B joins at
        3 s with 18 (both on ring 0); group 1 on at 6 s; B's bucket to group 1 at 7 s; ring 0 relearns A and
        aligns at 9 s; A and B 30 each at 11 s.
  rssf  one flow outgrows its ring and falls back to RSS. Group 0 with 4 cores, group 1 off. A 30 Mpps, 55 at 3 s
        (beyond one ring); group 0 to RSS at 5 s (fast gate); A 30 at 9 s; group 0 back to its ring at 11 s.
  rsss  the same with the strict gate.

Cases (finding 35's harness, ../../swsq-stride-2026-11-06/harness/campaign.py, imported): musq2x4 and swsq2x4s,
two groups of 4 lanes, DUT lcores 14,16,20,...,30, main 18, MUSQ_BUILD=o3el, --pkts-per-wqe 1 --rxd 1024
--txd 16384 --devargs mu_sq_comp_n=128 (mu_sq also --db-wqes 128), esp_rr, --work header, and for every scenario
  --buckets 64 --elastic --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300 --esp-decap nic --sn-source mac
  --el-rss --el-hold-us 1000 --elastic-start <start> --el-gate <gate> --reconf <steps>
Requester: 8 lcores, NIC ESP (--esp-sa lcore), --src-ips A or A,B (consecutive lcores share an address and its SA),
--sport 1025-1280, --rx-steer rss (each address's responses spread over its lcores by the ports, so every
response is taken), --rps-steps, 162 B on the wire, --warmup 1, --stats-csv (fetched from danger50).

  dyn.py dry | plan | preflight | smoke | run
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
BUILDS = ('build-ppw1-o3el',)

FRAME = 162
A, B = X.FLOW_IPS
CASES = ('musq2x4', 'swsq2x4s')
LANES = 4
SPORTS = '1025-1280'
BASE = (' --buckets 64 --elastic --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300 --esp-decap nic '
        '--sn-source mac --el-rss --el-hold-us 1000')
SCEN = {
    'q': dict(ips=(A,), start='4,off', gate='fast', reconf='1:rss=0', steps=((0, (20,)), (2, (55,))), T=9),
    'cj': dict(ips=(A,), start='1,off', gate='strict', reconf='5:0=2,9:0=4',
               steps=((0, (10,)), (3, (16,)), (7, (30,)), (11, (38,))), T=14),
    'cjl': dict(ips=(A,), start='1,off', gate='strict', reconf='6:0=2,8:align=0', steps=((0, (10,)), (3, (28,))),
                T=11),
    'mig': dict(ips=(A, B), start='4,off', gate='strict', reconf=f'6:1=4,7:ip{B}=1,9:relearn=0',
                steps=((0, (18, 0)), (3, (18, 18)), (11, (30, 30))), T=14),
    'rssf': dict(ips=(A,), start='4,off', gate='fast', reconf='5:rss=0,11:ring=0',
                 steps=((0, (30,)), (3, (55,)), (9, (30,))), T=14),
    'rsss': dict(ips=(A,), start='4,off', gate='strict', reconf='5:rss=0,11:ring=0',
                 steps=((0, (30,)), (3, (55,)), (9, (30,))), T=14),
}
ORDER = ('cj', 'cjl', 'mig', 'rssf', 'rsss')
REPS = (1, 2)
SMOKE = ('q', 'cj', 'mig', 'rssf')
CUR = [None]   # the scenario of the run in progress (for req_cmd)


def peak(sc):
    return max(sum(r) for _t, r in SCEN[sc]['steps'])


def steps_arg(sc):
    return '/'.join(f"{t:g}:" + ','.join(f'{r:g}e6' for r in rates) for t, rates in SCEN[sc]['steps'])


def dut_extra(sc):
    s = SCEN[sc]
    return BASE + f" --elastic-start {s['start']} --el-gate {s['gate']} --reconf {s['reconf']}"


_dut_cmd = X.dut_cmd


def dut_cmd(c, csv_path, work='header', knob=None):
    return _dut_cmd(c, csv_path, work, knob) + dut_extra((knob or {})['sc'])


X.dut_cmd = dut_cmd
_req_cmd = X.req_cmd


def req_csv(tag):
    return f'/tmp/musq-dyn-req-{tag}.csv'


def req_cmd(c, target, frame=128, ips=None, per_src=None, dur=7, stream_tag=None):
    sc = CUR[0]
    s = SCEN[sc]
    cmd = _req_cmd(c, peak(sc), frame, ','.join(s['ips']), None, s['T'] - 1, stream_tag)
    return cmd + f' --rx-steer rss --sport {SPORTS} --rps-steps "{steps_arg(sc)}" --stats-csv {req_csv(stream_tag)}'


X.req_cmd = req_cmd

_start_sqns = X.start_sqns
RE_OWN_SQ = re.compile(r'TX queue \d+: an ordinary SQ beside the group\(s\), SQN (0x[0-9a-f]+)')


def start_sqns(log_path):
    """The SQN guard counts the lcores' own SQs too: they are created after the groups'."""
    text = open(log_path, errors='replace').read()
    return _start_sqns(log_path) + [int(x, 16) for x in RE_OWN_SQ.findall(text)]


X.start_sqns = start_sqns

# ── the DUT's step lines (src/elastic.cpp keeps their wording for the harnesses) ──
RE_CORES = re.compile(r'elastic: group (\d): (\d+) -> (\d+) cores, (\d+) lane\(s\) handed over in ([\d.]+) us '
                      r'\(longest hand-over ([\d.]+) us\)')
RE_MOVE = re.compile(r'elastic: bucket (\d+): group (\d) -> (\d) \((\w+) gate\), NIC update ([\d.]+) us, step ([\d.]+) us; '
                     r'new ring: (.*?); old ring: (.*)')
RE_ALIGN = re.compile(r'elastic: group (\d) aligned( after learning its SA again)?: (\d+) of (\d+) lanes in step at '
                      r'offset (-?\d+) \((\d+) reported\), (\d+) empty slot\(s\), in ([\d.]+) us')
RE_TO_RSS = re.compile(r'elastic: group (\d): ring -> RSS \((\w+) gate\), NIC update ([\d.]+) us, step ([\d.]+) us; own '
                       r'queues taken ([\d.-]+) us (\w+) the update; ring: (.*?); (\d+) hand-over')
RE_TO_RING = re.compile(r'elastic: group (\d): RSS -> ring \((\w+) gate\), NIC update ([\d.]+) us, step ([\d.]+) us; ring: '
                        r'(\d+) of (\d+) lanes in step at offset (-?\d+) \((\d+) reported.*?\), (\d+) empty slot\(s\), '
                        r'held ([\d.]+) us; own queues: (.*?); (\d+) hand-over')
RE_END = re.compile(r'elastic: group (\d) at the end: (\d+) core\(s\), (\d+) bucket\(s\), (\d+) of (\d+) lanes place by '
                    r'SN, offsets (\S+) \((equal|not equal)\)')
RE_MODES = re.compile(r'mode per group at the end: (\S+)')
RE_ERR = re.compile(r'elastic: .*(step skipped|refused|not aligned|failed: [1-9])')
RE_RSTEP = re.compile(r'requester: rate step (\d+) at ([\d.]+) s')


def steps_of(text):
    """The DUT's step lines, in order, as short records."""
    ev = []
    for m in RE_CORES.finditer(text):
        ev.append(dict(kind='cores', g=int(m[1]), frm=int(m[2]), to=int(m[3]), lanes=int(m[4]), us=float(m[5]),
                       longest_us=float(m[6])))
    for m in RE_MOVE.finditer(text):
        ring = re.search(r'(\d+) of (\d+) lanes in step', m[7])
        ev.append(dict(kind='move', bucket=int(m[1]), frm=int(m[2]), to=int(m[3]), gate=m[4], nic_us=float(m[5]),
                       step_us=float(m[6]), new_ring=m[7], old_ring=m[8].strip(),
                       in_step=f'{ring[1]}/{ring[2]}' if ring else ''))
    for m in RE_ALIGN.finditer(text):
        ev.append(dict(kind='align', g=int(m[1]), relearn=bool(m[2]), in_step=f'{m[3]}/{m[4]}', pad=int(m[7]),
                       us=float(m[8])))
    for m in RE_TO_RSS.finditer(text):
        d = re.search(r'drained ([\d.]+) us', m[7])
        ev.append(dict(kind='to_rss', g=int(m[1]), gate=m[2], nic_us=float(m[3]), step_us=float(m[4]),
                       own_us=float(m[5]) * (1 if m[6] == 'after' else -1), ring=m[7],
                       drain_us=float(d[1]) if d and not m[7].startswith('not') else None))
    for m in RE_TO_RING.finditer(text):
        e = re.search(r'empty ([\d.]+) us', m[11])
        ev.append(dict(kind='to_ring', g=int(m[1]), gate=m[2], nic_us=float(m[3]), step_us=float(m[4]),
                       in_step=f'{m[5]}/{m[6]}', pad=int(m[9]), held_us=float(m[10]), own=m[11],
                       own_us=float(e[1]) if e and not m[11].startswith('not') else None))
    return ev


# ── per-second series on the schedule's clock ──────────────────────────────────

def windows(path):
    """{window: (start, end, {(scope, id, metric): delta})} from a --stats-csv: the intervals, and the final row,
    whose delta is what came after the last interval (its own window index)."""
    out = {}
    with open(path) as f:
        for x in csv.reader(f):
            if len(x) != 11 or x[4] not in ('0', '1') or x[0] == 'timestamp_s' or float(x[3]) <= 0:
                continue
            w, e, ws = int(x[1]), float(x[2]), float(x[3])
            out.setdefault(w, (e - ws, e, {}))[2][(x[5], x[6], x[7])] = int(x[9])
    return out


def per_second(wins, shift, T, pick):
    """Spread each window's values (pick(dict) -> {name: value}) over the whole seconds of the schedule it covers,
    in proportion to the overlap (for the charts); shift = the window clock's time of the schedule's zero. Also
    the windows themselves on the schedule's clock, [(start, end, values)], which the criteria use: a phase is
    judged on the windows that lie wholly inside it, so nothing of an event is smeared into the second before."""
    out = [defaultdict(float) for _ in range(T)]
    wl = []
    for _w, (a, b, d) in sorted(wins.items()):
        # nothing reaches the clock's zero before it (the first packet): a window that holds it holds all its
        # packets from there on
        a, b = max(0.0, a - shift), b - shift
        if b <= a:
            continue
        vals = pick(d)
        wl.append((a, b, vals))
        for s in range(max(0, int(a)), min(T, int(b) + 1)):
            ov = min(b, s + 1) - max(a, s)
            if ov > 0:
                for k, v in vals.items():
                    out[s][k] += v * ov / (b - a)
    return out, wl


def align(wins, count, steps):
    """The window clock's time of the schedule's zero, from the first rate step that changes the total rate: the
    window [a, b] that holds the change at c received n = r1 (c - a) + r2 (b - c) packets, so
    c = (r2 b - r1 a - n) / (r2 - r1), and zero = c - the step's time. (The first packet would do too, but the
    first fraction of a second is not at the scheduled rate.) None when no window shows the change."""
    tot = [(t, sum(r) * 1e6) for t, r in steps]
    k = next((i for i in range(1, len(tot)) if tot[i][1] != tot[i - 1][1]), None)
    if k is None:
        return None
    (_t1, r1), (t2, r2) = tot[k - 1], tot[k]
    tol = 0.01 * max(r1, r2)
    seen_r1 = False
    for _w, (a, b, d) in sorted(wins.items()):
        if b <= a:
            continue
        n = count(d)
        rate = n / (b - a)
        if abs(rate - r1) <= tol:
            seen_r1 = True      # still at the old rate: the change is later
            continue
        if not seen_r1:
            continue
        if abs(rate - r2) <= tol:
            return a - t2       # the change fell on the window's start
        if min(r1, r2) < rate < max(r1, r2):
            c = (r2 * b - r1 * a - n) / (r2 - r1)
            if a <= c <= b:
                return c - t2
    return None


def dut_series(path, lcores, T, steps):
    """The DUT per second of the schedule: offered, RX lost (missed + NIC discards), and per group forwarded,
    refused, own-queue RX, cycles. The DUT's clock is aligned on the schedule's first rate change (align)."""
    wins = windows(path)
    shift = align(wins, lambda d: d.get(('summary', 'port0', 'offered_pps'), 0), steps)
    if shift is None:
        raise X.BlockStop(f'{path}: the DUT\'s offered rate does not show the schedule\'s first rate step')
    grp = {f'lcore{lc}': i // LANES for i, lc in enumerate(lcores)}

    def pick(d):
        v = defaultdict(float)
        v['offered'] = d.get(('summary', 'port0', 'offered_pps'), 0)
        v['lost'] = d.get(('port', 'port0', 'rx_missed'), 0) + d.get(('summary', 'port0', 'nic_discards'), 0)
        for (sc, i, m), x in d.items():
            if sc != 'core' or i not in grp:
                continue
            g = grp[i]
            if m == 'tx_packets':
                v[f'fwd{g}'] += x
            elif m == 'tx_drops':
                v[f'ref{g}'] += x
            elif m == 'el_rss_rx':
                v[f'own{g}'] += x
            elif m == 'cycles_used':
                v[f'used{g}'] += x
            elif m == 'cycles_wasted':
                v[f'idle{g}'] += x
        return v
    ser, wl = per_second(wins, shift, T, pick)
    return ser, wl, shift


def req_series(path, T, nflows, steps):
    """The requester per second of the schedule, per flow (its address's lcores): sent, matched, flow reorders,
    flow gaps, RTT histogram (powers of two of a microsecond). Aligned like the DUT's, on what it sent."""
    wins = windows(path)
    lcs = [f'lcore{x}' for x in X.REQ_LCORES]
    shift = align(wins, lambda d: sum(v for (sc, _i, m), v in d.items() if sc == 'core' and m == 'req_sent'), steps)
    if shift is None:
        raise X.BlockStop(f'{path}: the requester\'s sent rate does not show the schedule\'s first rate step')
    per = len(lcs) // nflows
    flow = {lc: k // per for k, lc in enumerate(lcs)}

    def pick(d):
        v = defaultdict(float)
        for (sc, i, m), x in d.items():
            if sc != 'core' or i not in flow:
                continue
            f = flow[i]
            if m in ('req_sent', 'resp_matched', 'flow_reorders', 'flow_gaps'):
                v[f'{m}{f}'] += x
            elif m.startswith('rtt_b'):
                v[f'rtt{f}_{m[5:]}'] += x
        return v
    ser, wl = per_second(wins, shift, T, pick)
    return ser, wl, shift


def rtt_bound(sec, f, q):
    """The upper bound (us) of the power-of-two bucket holding quantile q of flow f's RTT in one second."""
    b = sorted((int(k.split('_')[1]), v) for k, v in sec.items() if k.startswith(f'rtt{f}_'))
    n = sum(v for _k, v in b)
    if n < 1:
        return None
    acc = 0.0
    for k, v in b:
        acc += v
        if acc >= q * n - 1e-9:
            return float(1 << k)
    return float(1 << b[-1][0])


def fetch_req_csv(tag):
    path = os.path.join(X.RAW, f'req_{tag}.csv')
    r = X.on(X.REQ, f'cat {req_csv(tag)} && sudo -n rm -f {req_csv(tag)}')
    if r.returncode != 0 or not r.stdout:
        raise X.BlockStop(f'{tag}: no requester CSV on {X.REQ} ({req_csv(tag)}): {r.stderr.strip()[:200]}')
    with open(path, 'w') as f:
        f.write(r.stdout)
    return path


# ── one run ────────────────────────────────────────────────────────────────

EXTRA_COLS = ['scenario', 'ok', 'why', 'events', 'rate_steps', 'dut_shift_s', 'req_shift_s', 'errors', 'end_g0', 'end_g1', 'modes_end',
              'series_offered', 'series_fwd0', 'series_fwd1', 'series_lost', 'series_ref0', 'series_ref1',
              'series_own0', 'series_busy0', 'series_busy1']
for _f in range(2):
    EXTRA_COLS += [f'series_sent{_f}', f'series_matched{_f}', f'series_reord{_f}', f'series_gaps{_f}',
                   f'series_p50_{_f}', f'series_p99_{_f}', f'series_max_{_f}']
EXTRA_COLS += ['own_rx_per_core', 'own_share_min', 'own_share_max', 'win_dut', 'win_req']
X.COLS = EXTRA_COLS + X.COLS
_run_one = X.run_one


def fmt_series(xs, nd=0):
    return '/'.join('' if x is None else (f'{x:.{nd}f}' if nd else str(int(round(x)))) for x in xs)


def inside(wl, a, b, keys):
    """The sum of keys over the windows that lie wholly inside [a, b] of the schedule's clock."""
    return sum(v.get(k, 0) for (x, y, v) in wl if x >= a - 1e-6 and y <= b + 1e-6 for k in keys)


def check(sc, row, ev, dwl, rwl, text, fin):
    """The scenario's own criteria, on the windows (about 1 s) that lie wholly inside each phase of the schedule's
    clock: a phase [a, b) ends where the next event starts, so an event's effect never counts against the phase
    before it."""
    s = SCEN[sc]
    T, nf = s['T'], len(s['ips'])
    why = []
    lost = lambda a, b: inside(dwl, a, b, ('lost',))  # noqa: E731
    ref = lambda a, b: inside(dwl, a, b, ('ref0', 'ref1'))  # noqa: E731
    reord = lambda a, b, f=None: inside(rwl, a, b, [f'flow_reorders{x}'  # noqa: E731
                                                    for x in (range(nf) if f is None else (f,))])
    sent = lambda a, b: inside(rwl, a, b, [f'req_sent{x}' for x in range(nf)])  # noqa: E731
    got = lambda a, b: inside(rwl, a, b, [f'resp_matched{x}' for x in range(nf)])  # noqa: E731

    def clean(a, b, what, order=True):
        if not sent(a, b):
            why.append(f'{what} (s {a}-{b}): no requester window lies wholly inside')
        if lost(a, b) > X.STRAY or ref(a, b) > 0:
            why.append(f'{what} (s {a}-{b}): RX lost {lost(a, b):.0f}, refused {ref(a, b):.0f}')
        if order and reord(a, b) > 0:
            why.append(f'{what} (s {a}-{b}): {reord(a, b):.0f} flow reorders')
        if sent(a, b) and got(a, b) < 0.999 * sent(a, b):
            why.append(f'{what} (s {a}-{b}): the requester matched {100 * got(a, b) / sent(a, b):.2f} % of what it sent')

    errs = RE_ERR.findall(text)
    if errs:
        why.append('step errors: ' + ', '.join(sorted(set(errs))))
    n_steps = len(s['reconf'].split(','))
    if len(ev) != n_steps:
        why.append(f'{len(ev)} of {n_steps} steps in the log')
    if len(RE_RSTEP.findall(open(os.path.join(X.RAW, f"req_{row['tag']}.log"), errors='replace').read())) != len(s['steps']):
        why.append('the requester did not log every rate step')
    if int(row['stranded']) > 0:   # app TX - port TX: below 0 is a frame the port sent that the app did not
        why.append(f"stranded {row['stranded']}")
    ends = {int(m[0]): m for m in RE_END.findall(text)}
    in_step = lambda g: g in ends and ends[g][3] == ends[g][4] and ends[g][6] == 'equal'  # noqa: E731
    kinds = [e['kind'] for e in ev]
    if sc == 'cj':
        clean(0, T, 'whole run')
        if [(e['frm'], e['to']) for e in ev if e['kind'] == 'cores'] != [(1, 2), (2, 4)]:
            why.append(f'core steps {kinds}')
        if not in_step(0):
            why.append('ring 0 not in step at the end')
    elif sc == 'cjl':
        clean(0, 3, 'before')
        clean(7, T, 'after the join', order=False)
        if reord(9, T):
            why.append(f'after the align (s 9-{T}): {reord(9, T):.0f} flow reorders')
        if not any(e['kind'] == 'cores' and (e['frm'], e['to']) == (1, 2) for e in ev):
            why.append('no 1 -> 2 core step')
        if not any(e['kind'] == 'align' and e['in_step'] == '4/4' for e in ev):
            why.append('the align step did not bring 4 of 4 lanes into step')
        if not in_step(0):
            why.append('ring 0 not in step at the end')
    elif sc == 'mig':
        clean(0, T, 'whole run', order=False)
        if reord(0, 3):
            why.append(f'A alone (s 0-3): {reord(0, 3):.0f} flow reorders')
        if reord(10, T):
            why.append(f'after the relearn (s 10-{T}): {reord(10, T):.0f} flow reorders')
        if reord(8, T, 1):
            why.append(f'B on its new ring (s 8-{T}): {reord(8, T, 1):.0f} flow reorders')
        mv = [e for e in ev if e['kind'] == 'move']
        if not mv or mv[0]['in_step'] != '4/4':
            why.append(f"the move: new ring {mv[0]['new_ring'] if mv else 'no line'}")
        if not any(e['kind'] == 'align' and e['relearn'] and e['in_step'] == '4/4' for e in ev):
            why.append('ring 0 did not relearn into step 4 of 4')
        if not (in_step(0) and in_step(1)):
            why.append('a ring not in step at the end')
    elif sc in ('rssf', 'rsss', 'q'):
        if sc == 'q':
            clean(3, T, 'in RSS mode at 55 Mpps')
        else:
            clean(0, 3, 'before')
            clean(6, 11, 'in RSS mode')
            clean(11, T, 'back on the ring and after')
        tr = [e for e in ev if e['kind'] == 'to_rss']
        if not tr or tr[0]['drain_us'] is None:
            why.append(f"to RSS: ring {tr[0]['ring'] if tr else 'no line'}")
        if sc != 'q':
            tg = [e for e in ev if e['kind'] == 'to_ring']
            if not tg or tg[0]['in_step'] != '4/4' or tg[0]['own_us'] is None:
                why.append(f"to the ring: {tg[0]['in_step'] + ' lanes, own queues ' + tg[0]['own'] if tg else 'no line'}")
            m = RE_MODES.search(text)
            if not m or m[1] != 'ring,ring':
                why.append(f"modes at the end {m[1] if m else '?'}")
            if not in_step(0):
                why.append('ring 0 not in step at the end')
        own = [fin['core'][i].get('el_rss_rx', 0) for i in fin['ids']][:LANES]
        if not sum(own) or min(own) < 0.15 * sum(own):
            why.append(f"own-queue RX of group 0's cores {own}")
    return why


def run_one(block, name, target, tag, **kw):
    sc = kw['knob']['sc']
    CUR[0] = sc
    row = _run_one(block, name, target, tag, **kw)
    fetch_req_csv(tag)
    return analyze(row, name, sc, tag)


def analyze(row, name, sc, tag):
    """The scenario's series and criteria from a run's raw files (the DUT's log and CSV, the requester's log and
    CSV), added to its row."""
    s = SCEN[sc]
    text = open(os.path.join(X.RAW, f'dut_{tag}.log'), errors='replace').read()
    rcsv = os.path.join(X.RAW, f'req_{tag}.csv')
    dcsv = os.path.join(X.RAW, f'dut_{tag}.csv')
    T, nf = s['T'], len(s['ips'])
    dser, dwl, shift = dut_series(dcsv, X.CASES[name]['lcores'], T, s['steps'])
    rser, rwl, rshift = req_series(rcsv, T, nf, s['steps'])
    fin = X.final_totals(dcsv)
    ev = steps_of(text)
    ex = dict.fromkeys(EXTRA_COLS, '')
    ex.update(scenario=sc, dut_shift_s=round(shift, 3), req_shift_s=round(rshift, 3), events=repr(ev),
              rate_steps=' '.join(f'{a}@{b}' for a, b in RE_RSTEP.findall(
                  open(os.path.join(X.RAW, f'req_{tag}.log'), errors='replace').read())),
              errors='; '.join(sorted(set(RE_ERR.findall(text)))))
    mpps = lambda k: [d[k] / 1e6 for d in dser]  # noqa: E731
    ex['series_offered'] = fmt_series(mpps('offered'), 2)
    for g in (0, 1):
        ex[f'series_fwd{g}'] = fmt_series(mpps(f'fwd{g}'), 2)
        ex[f'series_ref{g}'] = fmt_series([d[f'ref{g}'] for d in dser])
        busy = [100 * d[f'used{g}'] / (d[f'used{g}'] + d[f'idle{g}']) if d[f'used{g}'] + d[f'idle{g}'] else None
                for d in dser]
        ex[f'series_busy{g}'] = fmt_series(busy, 1)
    ex['series_own0'] = fmt_series(mpps('own0'), 2)
    ex['series_lost'] = fmt_series([d['lost'] for d in dser])
    for f in range(nf):
        ex[f'series_sent{f}'] = fmt_series([d[f'req_sent{f}'] / 1e6 for d in rser], 2)
        ex[f'series_matched{f}'] = fmt_series([d[f'resp_matched{f}'] / 1e6 for d in rser], 2)
        ex[f'series_reord{f}'] = fmt_series([d[f'flow_reorders{f}'] for d in rser])
        ex[f'series_gaps{f}'] = fmt_series([d[f'flow_gaps{f}'] for d in rser])
        for q, k in ((0.5, 'p50'), (0.99, 'p99'), (1.0, 'max')):
            ex[f'series_{k}_{f}'] = fmt_series([rtt_bound(d, f, q) for d in rser])
    # the measurement windows themselves on the schedule's clock (start, end, counts): what the plots and the
    # phase tables use; the per-second series above split each window over the seconds it covers
    pack = lambda wl: repr([(round(a, 3), round(b, 3), {k: int(round(v)) for k, v in vals.items() if v})  # noqa: E731
                            for a, b, vals in wl])
    ex['win_dut'], ex['win_req'] = pack(dwl), pack(rwl)
    own = [fin['core'][i].get('el_rss_rx', 0) for i in fin['ids']][:LANES]
    ex['own_rx_per_core'] = '/'.join(str(x) for x in own)
    if sum(own):
        ex['own_share_min'] = round(100 * min(own) / sum(own), 1)
        ex['own_share_max'] = round(100 * max(own) / sum(own), 1)
    why = check(sc, {**row, **ex}, ev, dwl, rwl, text, fin)
    row.update(ex)
    ends = {int(m[0]): m for m in RE_END.findall(text)}
    row['end_g0'] = '/'.join(ends[0][3:7]) if 0 in ends else ''
    row['end_g1'] = '/'.join(ends[1][3:7]) if 1 in ends else ''
    m = RE_MODES.search(text)
    row['modes_end'] = m[1] if m else ''
    row['ok'], row['why'] = not why, '; '.join(why)
    evs = '; '.join(
        f"{e['kind']}" + (f" g{e['g']} {e['frm']}->{e['to']} {e['us']:.1f}us" if e['kind'] == 'cores' else
                          f" b{e['bucket']} {e['frm']}->{e['to']} new {e['in_step']} old {e['old_ring']}" if e['kind'] == 'move' else
                          f" g{e['g']} {e['in_step']} pad {e['pad']}" if e['kind'] == 'align' else
                          f" nic {e['nic_us']}us drain {e['drain_us']}us own {e['own_us']}us" if e['kind'] == 'to_rss' else
                          f" {e['in_step']} held {e['held_us']}us own {e['own_us']}us")
        for e in ev)
    X.log(f"    {tag}: {'ok' if not why else 'NOT OK: ' + row['why']} | {evs}")
    X.log(f"      fwd g0 {ex['series_fwd0']} | g1 {ex['series_fwd1']} | lost {ex['series_lost']} | "
          f"reord A {ex['series_reord0']}" + (f" B {ex['series_reord1']}" if nf > 1 else '') +
          f" | p99 A {ex['series_p99_0']}")
    return row


X.run_one = run_one


def reanalyze():
    """Recompute every recorded run's series and criteria from its raw files (the measured columns stay as
    recorded) and rewrite runs-*.csv."""
    for blk in ('SMOKE', 'D'):
        path = os.path.join(ROOT, f'runs-{blk}.csv')
        rows = X.rows_of(path)
        if not rows:
            continue
        out = []
        for r in rows:
            sc = r['scenario']
            CUR[0] = sc
            X.log(f"reanalyze {r['tag']}")
            out.append(analyze(dict(r), r['case'], sc, r['tag']))
        os.replace(path, path + '.before-reanalyze')
        for r in out:
            X.append(path, X.COLS, r)


def plan():
    return [(sc, case, rep) for sc in ORDER for rep in REPS for case in CASES]


def block(which):
    def run():
        for sc, case, rep in plan():
            X.fixed(which, case, float(peak(sc)), f'{which}_{case}_{sc}_{rep}', work='header', knob={'sc': sc},
                    frame=FRAME)
    return run


def smoke():
    """q, cj, mig, rssf on musq2x4, one run each; the first that fails its criteria (or the base checks: stranded,
    step errors) stops the smoke. A rerun of one form: DYN_SMOKE_ONLY=<scenario> DYN_SMOKE_SUFFIX=_rerun."""
    only, suffix = os.environ.get('DYN_SMOKE_ONLY'), os.environ.get('DYN_SMOKE_SUFFIX', '')
    for sc in SMOKE:
        if only and only != sc:
            continue
        tag = f'SMOKE_musq2x4_{sc}{suffix}'
        if tag in X.done_tags('SMOKE'):
            continue
        row = X.fixed('SMOKE', 'musq2x4', float(peak(sc)), tag, work='header', knob={'sc': sc}, frame=FRAME)
        X.log(f"SMOKE musq2x4 {sc}: {'PASS' if row['ok'] else 'FAIL ' + row['why']}")
        if not row['ok']:
            return [sc]
    return []


def dry():
    """--dry-run of every DUT form (DYN_DRY_BUILD=dev: on build-ppw1, the same option parser, before the o3el
    variant is rebuilt) and of every requester form (on danger50, or DYN_DRY_REQ=<binary> locally)."""
    dev = os.environ.get('DYN_DRY_BUILD') == 'dev'
    local_req = os.environ.get('DYN_DRY_REQ')
    bad = 0
    for sc in ('q',) + ORDER:
        for case in CASES:
            cmd = X.dut_cmd(X.CASES[case], os.devnull, 'header', {'sc': sc})
            run = cmd.replace('MUSQ_BUILD=o3el ', '') if dev else cmd
            r = X.on(None, f'cd {REPO} && {run} --dry-run')
            ok = r.returncode == 0 and 'error' not in (r.stdout + r.stderr).lower()
            bad += not ok
            print(f"{'ok ' if ok else 'BAD'} DUT {case} {sc}:\n      {cmd}")
            for ln in r.stdout.splitlines():
                if re.search(r"devargs='|el_rss=|elastic=|buckets", ln) and 'doca probe' not in ln:
                    print('        ' + ln.strip()[:220])
            if not ok:
                print('    ' + (r.stderr.strip() or r.stdout.strip())[-400:])
        CUR[0] = sc
        cmd = X.req_cmd(X.CASES[CASES[0]], peak(sc), FRAME, None, None, 0, stream_tag=f'DRY_{sc}')
        if local_req:
            run = cmd.split(' && ', 1)[1].replace('scripts/run.sh', local_req)
            r = X.on(None, f'cd {REPO} && {run} --dry-run')
        else:
            r = X.on(X.REQ, cmd + ' --dry-run')
        ok = r.returncode == 0 and 'error' not in (r.stdout + r.stderr).lower()
        bad += not ok
        print(f"{'ok ' if ok else 'BAD'} requester {sc}{' (local ' + local_req + ')' if local_req else ''}:\n      {cmd}")
        for ln in r.stdout.splitlines():
            if 'rps steps' in ln or 'rx_steer' in ln:
                print('        ' + ln.strip()[:220])
        if not ok:
            print('    ' + (r.stderr.strip() or r.stdout.strip())[-400:])
    print(f'runs: {len(plan())} (5 scenarios x 2 cases x {len(REPS)}); smoke {len(SMOKE)}')
    return bad


def preflight():
    probs = X.setup_problems()
    digest = f'cd {REPO} && LC_ALL=C sh -c "md5sum src/* scripts/run.sh"'
    if X.on(None, digest).stdout == X.on(X.REQ, digest).stdout:
        probs = [p for p in probs if 'has other sources' not in p]
    probs = [p for p in probs if 'is stale' not in p]  # only the o3el DOCA build runs here
    probs += X.host_problems(None, X.DUT, sorted({18} | set(X.L8)), True) + \
        X.host_problems(X.REQ, X.REQ, [0] + X.REQ_LCORES, False)
    sdk = '/homes/ofekdg/dpdk-eval/build-prom-o3el-ppw1/doca_pipelines_sdk/libdoca_pipelines_meta_rr.a.p'
    newest = max(os.path.getmtime(os.path.join(REPO, 'src', f)) for f in os.listdir(os.path.join(REPO, 'src')))
    if os.path.isdir(sdk):
        newest = max([newest] + [os.path.getmtime(os.path.join(sdk, f)) for f in os.listdir(sdk)])
    exe = os.path.join(REPO, BUILDS[0], 'musq-testapp')
    if not os.path.exists(exe) or os.path.getmtime(exe) < newest:
        probs.append(f'{BUILDS[0]} is older than src/ or the pipelines SDK: scripts/build_prom_o3.sh o3el-ppw1')
    r = X.on(X.REQ, f'cd {REPO} && build-esphw/musq-testapp --help | grep -c rps-steps')
    if r.stdout.strip() in ('', '0'):
        probs.append(f'{X.REQ}: build-esphw has no --rps-steps: scripts/remote_build.sh {X.REQ} /opt/mellanox/dpdk dpdk/pmds-26.1')
    for p in probs:
        print('problem: ' + p)
    return probs


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', choices=['dry', 'plan', 'preflight', 'smoke', 'run', 'reanalyze'])
    a = ap.parse_args()
    os.makedirs(X.RAW, exist_ok=True)
    if a.mode == 'plan':
        for sc in ('q',) + ORDER:
            s = SCEN[sc]
            print(f"{sc:5s} T {s['T']:2d} s  flows {','.join(s['ips']):16s} start {s['start']:6s} gate {s['gate']:6s} "
                  f"reconf {s['reconf']:34s} rates {steps_arg(sc)}")
        print(f'campaign: {len(plan())} runs; smoke: {", ".join(SMOKE)} on musq2x4')
        return 0
    if a.mode == 'dry':
        return 1 if dry() else 0
    if a.mode == 'reanalyze':
        reanalyze()
        return 0
    if preflight():
        return 1
    if a.mode == 'preflight':
        return 0
    X.sqn['reset'] = True  # gated (X.reset_allowed): only when the SQN guard needs it, no VF, michlpd idle
    X.init_sqns()
    X.log(f"dyn {a.mode}: highest SQN since boot/reset {X.sqn['max'] and hex(X.sqn['max'])}")
    try:
        if a.mode == 'smoke':
            return 1 if smoke() else 0
        return X.run_blocks(['D'])
    except (X.BlockStop, X.Fatal) as e:
        X.log(f'STOPPED: {e}')
        return 2


X.BLOCKS['D'] = block('D')

if __name__ == '__main__':
    sys.exit(main())
