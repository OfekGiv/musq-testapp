#!/usr/bin/env python3
"""Stage S3 of the elastic plan on the NIC, 2026-11-23: a group turns from its ring to RSS and back while traffic
flows (the RSS fallback).

Built for it: a gate per group in the NIC's steering (pipelines SDK of the elastic copy, DOCA_PIPELINES_RSS_QUEUES)
that sends the group's flows to its ring's round robin or to RSS over the group's lcores' own RX queues; an ordinary
TX queue of its own for every lcore behind the groups' queues (PMD devarg sq_grp_txqs, finding 54); the elastic
loop serving that queue pair (--el-rss) and the two switch steps (--reconf <t>:rss=<g>, <t>:ring=<g>). The NIC
strips ESP in both modes and the rings get their SN from the destination MAC (finding 56). The requester checks
the order of every flow from the request ids of the responses (new: "Flow reorders").

Questions:
  1. Do the two switches work under traffic, on mu_sq and on the software-shared SQ: the NIC update, what is lost,
     and is the ring in step from its first slot after the way back?
  2. Fast gate against strict gate: is a flow's order kept across each switch, and what does the hold cost?
  3. What does a group carry in RSS mode, and how do its flows spread over its cores?
  4. Does provisioning alone (the gates in the NIC, the idle queues) cost the rings anything?
  R. Finding 56's unsettled point: mu_sq 2 x 2 at 58.95 Mpps with the SN in the MAC gave 137.3 and 152.4 cycles.

Cases (finding 35's harness, ../../swsq-stride-2026-11-06/harness/campaign.py, imported), MUSQ_BUILD=o3el,
--doca-mode esp_rr, --pkts-per-wqe 1 --rxd 1024 --devargs mu_sq_comp_n=128 (mu_sq also --db-wqes 128), two NIC-ESP
SAs from 1.1.1.1 and 1.1.1.2, one per group (4 requester lcores each, 16 source ports each: 64 flows a group),
--frame-size 162 on the wire (128 B wrapped).
  musq2x4, swsq2x4s   two rings of 4 lanes, DUT lcores 14,16,20,...,30, --txd 16384   (blocks K, S, T)
  musq2x2             two rings of 2 lanes, DUT lcores 20-26, --txd 8192              (block R)

Variants (knob v), appended to the DUT command. All but hdr have
--elastic --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300 --esp-decap nic --sn-source mac:
  ring   nothing more: the rings as in finding 56
  prov   --el-rss: the gates and the lcores' own queues are there, no switch
  swf    --reconf 4:rss=0,9:ring=0 --el-gate fast: group 0 turns to RSS at 4 s and back at 9 s; group 1 stays
  sws    the same with --el-gate strict
  rss    --reconf 0.5:rss=0,0.5:rss=1 --el-gate strict: both groups in RSS mode from half a second on
  hdr    block R only: --elastic --sn-recovery on ..., no decryption (finding 56's reference)
  mac    block R only: = ring
--work header in blocks K, S, T (the DUT marks the responses, so the requester matches them and checks each
flow's order); --work fixed:0 in block R, as in finding 56. The --reconf times count from the first packet.

Blocks, 2 runs each unless said, a fresh DUT every run:
  K   provisioning: ring and prov on both cases at 40 Mpps, 7 s
  S   the switches: swf and sws on both cases at 20 and 50 Mpps, 14 s
  T   RSS mode: rss on both cases at 20, 50 and 70 Mpps, 7 s
  R   finding 56's point again: hdr and mac on musq2x2 at 58.95 Mpps, 4 runs each, 7 s

  s3.py dry | plan | preflight | smoke | run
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
R1 = ' --elastic --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300'
MAC = R1 + ' --esp-decap nic --sn-source mac'
T_RSS, T_RING, S_DUR = 4, 9, 14
SWITCH = f' --reconf {T_RSS}:rss=0,{T_RING}:ring=0'
VARIANT = {
    'ring': MAC,
    'prov': MAC + ' --el-rss',
    'swf': MAC + SWITCH + ' --el-gate fast',
    'sws': MAC + SWITCH + ' --el-gate strict',
    'rss': MAC + ' --reconf 0.5:rss=0,0.5:rss=1 --el-gate strict',
    'hdr': R1,
    'mac': MAC,
}
SWITCHES = ('swf', 'sws')
RSS_VARS = ('prov', 'swf', 'sws', 'rss')      # the lcores' own queues are there
CASES = ('musq2x4', 'swsq2x4s')
K_RATE, S_RATES, T_RATES, R_RATE = 40.0, (20.0, 50.0), (20.0, 50.0, 70.0), 58.95
SMOKE_RATE = 8.0
REPS = (1, 2)
R_REPS = (1, 2, 3, 4)
# Phases of a switch run, as 1 s windows. The requester's window w (from 1, after its warm-up second) is seconds
# w .. w + 1 of its sending and the DUT's steps count from the first packet, so a step at T s falls in the
# requester's window T; the DUT's own windows are up to a second off that grid (window T or T + 1).
PHASES = {                   # name: (requester windows, DUT windows)
    'before': ((1, 2, 3), (1, 2, 3)),
    'to_rss': ((T_RSS,), (T_RSS, T_RSS + 1)),
    'in_rss': ((6, 7, 8), (6, 7, 8)),
    'to_ring': ((T_RING,), (T_RING, T_RING + 1)),
    'after': ((11, 12, 13), (11, 12, 13)),
}
LANE = ('rx_packets', 'tx_packets', 'tx_drops', 'tx_skips', 'el_rss_rx', 'sn_gap_slots', 'sn_late', 'sn_foreign',
        'sn_rebase', 'sn_skip_short', 'sn_guard', 'sn_idle_pad', 'sn_other_sa', 'sn_shared', 'sn_align_pad',
        'sn_drain_pad')
EXTRA_COLS = (['variant', 'ok', 'why', 'gates', 'own_sqs', 'to_rss_gate', 'to_rss_nic_us', 'to_rss_step_us',
               'to_rss_own_us', 'to_rss_ring', 'to_rss_drain_us', 'to_ring_nic_us', 'to_ring_step_us',
               'to_ring_lanes', 'to_ring_reported', 'to_ring_pad', 'to_ring_held_us', 'to_ring_own',
               'to_ring_own_us', 'switches', 'modes_end', 'end_g0', 'end_g1', 'end_in_step',
               'flow_reorders', 'flow_gaps', 'flow_max_back', 'flow_reord_series', 'flow_gap_series',
               'missed_series', 'refused_series', 'rss_rx_series', 'rss_rx_per_core', 'rss_share_max']
              + [f'{p}_{k}' for p in PHASES for k in ('flow_reord', 'flow_gaps', 'rx_missed', 'refused', 'fwd_mpps')]
              + [f'tot_{k}' for k in LANE])
X.COLS = EXTRA_COLS + X.COLS

_dut_cmd = X.dut_cmd


def dut_cmd(c, csv_path, work='fixed:0', knob=None):
    return _dut_cmd(c, csv_path, work, knob) + VARIANT[(knob or {}).get('v', 'ring')]


X.dut_cmd = dut_cmd

_start_sqns = X.start_sqns
RE_OWN_SQ = re.compile(r'TX queue \d+: an ordinary SQ beside the group\(s\), SQN (0x[0-9a-f]+)')


def start_sqns(log_path):
    """The SQN guard counts the lcores' own SQs too: they are created after the groups'."""
    text = open(log_path, errors='replace').read()
    return _start_sqns(log_path) + [int(x, 16) for x in RE_OWN_SQ.findall(text)]


X.start_sqns = start_sqns

RUN_S = [7]
_req_cmd = X.req_cmd


def req_cmd(c, target, frame=128, ips=None, per_src=None, dur=7, stream_tag=None):
    return _req_cmd(c, target, frame, ips, per_src, RUN_S[0], stream_tag)


X.req_cmd = req_cmd

RE_TO_RSS = re.compile(r'elastic: group 0: ring -> RSS \((\w+) gate\), NIC update ([\d.]+) us, step ([\d.]+) us; own '
                       r'queues taken ([\d.-]+) us (\w+) the update; ring: (.*?); (\d+) hand-over')
RE_TO_RING = re.compile(r'elastic: group 0: RSS -> ring \((\w+) gate\), NIC update ([\d.]+) us, step ([\d.]+) us; ring: '
                        r'(\d+) of (\d+) lanes in step at offset (-?\d+) \((\d+) reported.*?\), (\d+) empty slot\(s\), '
                        r'held ([\d.]+) us; own queues: (.*?); (\d+) hand-over')
RE_SW = re.compile(r'elastic: (\d+) switch\(es\) to RSS, (\d+) to the ring, (\d+) failed or skipped; mode per group at '
                   r'the end: (\S+)')
RE_END = re.compile(r'elastic: group (\d) at the end: (\d+) core\(s\), (\d+) bucket\(s\), (\d+) of (\d+) lanes place by '
                    r'SN, offsets (\S+) \((equal|not equal)\), positions (\S+)')
RE_DELTA = re.compile(r'\(\+([\d,]+)\)')


def work_of(v):
    return 'fixed:0' if v in ('hdr', 'mac') else 'header'


def dur_of(v):
    return S_DUR if v in SWITCHES else 7


def dut_windows(csv_path):
    """Per 1 s window of the DUT's CSV, from the first with traffic: seconds, forwarded, TX refused, RX missed +
    NIC discards, and what each core received on its own queue."""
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
        if not out and d.get(('summary', 'port0', 'offered_pps'), 0) < 1000:
            continue
        cores = sorted({i for (sc, i, _m) in d if sc == 'core'}, key=lambda i: int(re.sub(r'\D', '', i) or 0))
        out.append(dict(secs=secs[w], fwd=sum(v for (sc, _, m), v in d.items() if sc == 'core' and m == 'tx_packets'),
                        refused=sum(v for (sc, _, m), v in d.items() if sc == 'core' and m == 'tx_drops'),
                        missed=d.get(('port', 'port0', 'rx_missed'), 0) + d.get(('summary', 'port0', 'nic_discards'), 0),
                        own=[d.get(('core', c, 'el_rss_rx'), 0) for c in cores]))
    return out


def req_windows(log_path):
    """The requester's per-core tables, one per 1 s window after its warm-up: flow reorders and flow gap packets."""
    out, cur = [], None
    for ln in open(log_path, errors='replace'):
        if ln.startswith('=== Per-core'):
            cur = {}
            out.append(cur)
            continue
        if cur is None:
            continue
        head, _, rest = ln.partition('|')
        key = {'Flow reorders': 'reord', 'Flow gap pkts': 'gaps'}.get(head.strip())
        if key:
            cur[key] = sum(int(m.group(1).replace(',', '')) for m in RE_DELTA.finditer(rest))
    return [w for w in out if 'reord' in w]


def req_totals(log_path):
    """The requester's last table: the flow rows' totals over its lcores."""
    tot = {}
    for ln in open(log_path, errors='replace'):
        head, _, rest = ln.partition('|')
        key = {'Flow reorders': 'flow_reorders', 'Flow gap pkts': 'flow_gaps', 'Flow max back': 'flow_max_back'}.get(head.strip())
        if key:
            vals = [int(re.sub(r'[^\d]', '', c.split('(')[0]) or 0) for c in rest.rstrip('\n').split('|')]
            tot[key] = max(vals) if key == 'flow_max_back' else sum(vals)
    return tot


def finals(csv_path):
    fin = X.final_totals(csv_path)
    return {k: sum(fin['core'][i].get(k, 0) for i in fin['ids']) for k in LANE}, fin


_run_one = X.run_one


def run_one(block, name, target, tag, **kw):
    v = (kw.get('knob') or {}).get('v', 'ring')
    RUN_S[0] = dur_of(v)
    row = _run_one(block, name, target, tag, **kw)
    text = open(os.path.join(X.RAW, f'dut_{tag}.log'), errors='replace').read()
    ccsv = os.path.join(X.RAW, f'dut_{tag}.csv')
    qlog = os.path.join(X.RAW, f'req_{tag}.log')
    tot, fin = finals(ccsv)
    lanes = X.CASES[name]['N']
    ex = dict.fromkeys(EXTRA_COLS, '')
    ex['variant'] = v
    ex.update({f'tot_{k}': tot[k] for k in LANE})
    ex['gates'] = 'yes' if 'a gate per group' in text else 'no'
    ex['own_sqs'] = len(re.findall(r'an ordinary SQ beside the group\(s\)', text))
    why = []
    if v in RSS_VARS:
        if ex['gates'] != 'yes':
            why.append("no line of the pipeline for the gates")
        if ex['own_sqs'] != 2 * lanes:
            why.append(f"{ex['own_sqs']} ordinary SQs behind the groups, not {2 * lanes}")
    m = RE_TO_RSS.search(text)
    if m:
        ring = m.group(6)
        d = re.search(r'drained ([\d.]+) us', ring)
        ex.update(to_rss_gate=m.group(1), to_rss_nic_us=float(m.group(2)), to_rss_step_us=float(m.group(3)),
                  to_rss_own_us=float(m.group(4)) * (1 if m.group(5) == 'after' else -1), to_rss_ring=ring,
                  to_rss_drain_us=float(d.group(1)) if d and not ring.startswith('not') else '')
    m = RE_TO_RING.search(text)
    if m:
        own = m.group(10)
        d = re.search(r'empty ([\d.]+) us', own)
        ex.update(to_ring_nic_us=float(m.group(2)), to_ring_step_us=float(m.group(3)), to_ring_lanes=int(m.group(4)),
                  to_ring_reported=int(m.group(7)), to_ring_pad=int(m.group(8)), to_ring_held_us=float(m.group(9)),
                  to_ring_own=own, to_ring_own_us=float(d.group(1)) if d and not own.startswith('not') else '')
    m = RE_SW.search(text)
    if m:
        ex.update(switches=f'{m.group(1)}/{m.group(2)}/{m.group(3)}', modes_end=m.group(4))
    ends = RE_END.findall(text)
    for g, _cores, _bk, by_sn, n, offs, eq, _pos in ends:
        ex[f'end_g{g}'] = f'{by_sn}/{n} by SN, offsets {offs} ({eq})'
    ex['end_in_step'] = 'yes' if len(ends) == 2 and all(e[3] == e[4] and e[6] == 'equal' for e in ends) else 'no'
    dw, rq = dut_windows(ccsv), req_windows(qlog)
    ex.update(req_totals(qlog))
    ex['flow_reord_series'] = '/'.join(str(w['reord']) for w in rq)
    ex['flow_gap_series'] = '/'.join(str(w.get('gaps', 0)) for w in rq)
    ex['missed_series'] = '/'.join(str(w['missed']) for w in dw)
    ex['refused_series'] = '/'.join(str(w['refused']) for w in dw)
    ex['rss_rx_series'] = '/'.join(str(sum(w['own'])) for w in dw)
    own = [fin['core'][i].get('el_rss_rx', 0) for i in fin['ids']]
    ex['rss_rx_per_core'] = '/'.join(str(x) for x in own)
    grp0 = own[:lanes]
    ex['rss_share_max'] = round(100.0 * max(grp0) / sum(grp0), 1) if sum(grp0) else ''
    if v in SWITCHES:
        for p, (rw, dws) in PHASES.items():
            r = [rq[w - 1] for w in rw if 0 < w <= len(rq)]
            d = [dw[w] for w in dws if w < len(dw)]
            secs = sum(x['secs'] for x in d) or 1
            ex[f'{p}_flow_reord'] = sum(x['reord'] for x in r)
            ex[f'{p}_flow_gaps'] = sum(x.get('gaps', 0) for x in r)
            ex[f'{p}_rx_missed'] = sum(x['missed'] for x in d)
            ex[f'{p}_refused'] = sum(x['refused'] for x in d)
            ex[f'{p}_fwd_mpps'] = sum(x['fwd'] for x in d) / secs / 1e6
    # the run's own criteria
    if v in SWITCHES:
        if ex['to_rss_nic_us'] == '' or ex['to_ring_nic_us'] == '':
            why.append('a switch step is not in the log')
        else:
            if ex['to_rss_drain_us'] == '':
                why.append(f"to RSS: the ring {ex['to_rss_ring']}")
            if ex['to_ring_lanes'] != lanes:
                why.append(f"to the ring: {ex['to_ring_lanes']} of {lanes} lanes in step")
            if ex['to_ring_own_us'] == '':
                why.append(f"to the ring: own queues {ex['to_ring_own']}")
        if ex['modes_end'] != 'ring,ring' or ex['switches'] != '1/1/0':
            why.append(f"switches {ex['switches']}, modes at the end {ex['modes_end']}")
        if not sum(grp0) or min(grp0) == 0:
            why.append(f"RSS mode: group 0's cores received {ex['rss_rx_per_core']} on their own queues")
        if v == 'sws' and (ex.get('flow_reorders') or 0):
            why.append(f"strict gate: {ex['flow_reorders']} flow reorders ({ex['flow_reord_series']})")
    if v == 'rss':
        if ex['modes_end'] != 'RSS,RSS' or ex['switches'] != '2/0/0':
            why.append(f"switches {ex['switches']}, modes at the end {ex['modes_end']}")
        if min(own) == 0:
            why.append(f"RSS mode: the cores received {ex['rss_rx_per_core']} on their own queues")
    if v != 'rss' and ex['end_in_step'] != 'yes':
        why.append(f"at the end: {ex['end_g0']}; {ex['end_g1']}")
    if v in ('ring', 'prov', 'mac', 'hdr') and (tot['sn_late'] or tot['sn_foreign'] > X.STRAY):
        why.append(f"lanes: {tot['sn_late']} late, {tot['sn_foreign']} foreign packets")
    if kw.get('work') == 'header' and (row.get('matched_pct') in ('', None) or row['matched_pct'] < 99.9):
        why.append(f"the requester matched {row.get('matched_pct')} % of what it sent")
    row.update(ex)
    row['ok'], row['why'] = not why, '; '.join(why)
    extra = ''
    if kw.get('work') == 'header':
        extra += (f" | matched {row['matched_pct']:.3f} %, flow reorders {ex.get('flow_reorders', '')} (max back "
                  f"{ex.get('flow_max_back', '')}), gaps {ex.get('flow_gaps', '')}")
    if v in SWITCHES:
        extra += (f" | to RSS ({ex['to_rss_gate']}): NIC {ex['to_rss_nic_us']} us, own queues {ex['to_rss_own_us']} us, "
                  f"ring {ex['to_rss_ring']} | to ring: {ex['to_ring_lanes']} of {lanes} in step, held "
                  f"{ex['to_ring_held_us']} us, own queues {ex['to_ring_own']} | reorders a second "
                  f"{ex['flow_reord_series']} | RX missed a second {ex['missed_series']} | on own queues a second "
                  f"{ex['rss_rx_series']}")
    if v in ('rss',) + SWITCHES:
        extra += f" | own-queue RX per core {ex['rss_rx_per_core']} (busiest of group 0: {ex['rss_share_max']} %)"
    X.log(f"    {tag}: {'ok' if not why else 'NOT OK: ' + row['why']}; {row['cyc_per_pkt']:.1f} cyc/pkt, cpu "
          f"{row['cpu_per_core']}; end {ex['end_g0']}; {ex['end_g1']}{extra}")
    return row


X.run_one = run_one


def plan():
    out = []
    for v in ('ring', 'prov'):
        for case in CASES:
            out.append(('K', case, v, K_RATE, REPS))
    for rate in S_RATES:
        for v in SWITCHES:
            for case in CASES:
                out.append(('S', case, v, rate, REPS))
    for rate in T_RATES:
        for case in CASES:
            out.append(('T', case, 'rss', rate, REPS))
    for v in ('hdr', 'mac'):
        out.append(('R', 'musq2x2', v, R_RATE, R_REPS))
    return out


def block(which):
    def run():
        for rep in R_REPS:
            for blk, case, v, rate, reps in plan():
                if blk == which and rep in reps:
                    X.fixed(blk, case, rate, f'{blk}_{case}_{v}_{rate:g}_{rep}', work=work_of(v), knob={'v': v},
                            frame=FRAME)
    return run


SMOKE_FORMS = (('musq2x4', 'prov'), ('musq2x4', 'sws'), ('swsq2x4s', 'swf'), ('musq2x4', 'rss'), ('swsq2x4s', 'sws'))


def smoke():
    """Five forms at 8 Mpps (4 per SA), --work header. Pass, all forms: the pipeline is built with its gates and
    the 8 own TX queues are ordinary SQs; the base verdict (nothing refused, nothing lost, the offered rate
    reached); nothing refused or lost in the whole run; the requester matches at least 99.9 % of what it sent;
    nothing stranded. prov: both rings in step at the end, no late or foreign packet. sws, swf: both switch
    steps in the log; the ring reported its drain and its lanes were released; every core of group 0 received
    on its own queue; the way back takes all 4 lanes in step and the own queues are released; both rings in
    step and in ring mode at the end; sws: no flow reorder at the requester. rss: both groups in RSS mode at
    the end, every core received on its own queue. The first form that fails stops the smoke. A rerun of one
    form: S3_SMOKE_ONLY=<index> S3_SMOKE_SUFFIX=_rerun."""
    only, suffix = os.environ.get('S3_SMOKE_ONLY'), os.environ.get('S3_SMOKE_SUFFIX', '')
    for i, (case, v) in enumerate(SMOKE_FORMS):
        if only and only != str(i):
            continue
        tag = f'SMOKE_{i}_{case}_{v}{suffix}'
        if tag in X.done_tags('SMOKE'):
            continue
        row = X.fixed('SMOKE', case, SMOKE_RATE, tag, work='header', knob={'v': v}, frame=FRAME)
        why = [row['why']] if not row['ok'] else []
        if not row['pass']:
            why.append(f"base verdict {row['limit']}")
        if int(row['refused_whole_run']) or int(row['rx_lost_whole_run']) > X.STRAY:
            why.append(f"whole run: refused {row['refused_whole_run']}, RX lost {row['rx_lost_whole_run']}")
        if int(row['stranded']):
            why.append(f"stranded {row['stranded']}")
        X.log(f"SMOKE {case} {v}: {'PASS' if not why else 'FAIL ' + '; '.join(why)}")
        if why:
            return [f'{case} {v}']
    return []


def dry():
    """--dry-run of every DUT form and of the requester forms. S3_DRY_BUILD=dev runs the DUT forms on the O2 build
    (build-ppw1): the same option parser, before the o3el variant is rebuilt."""
    dev = os.environ.get('S3_DRY_BUILD') == 'dev'
    bad, seen = 0, set()
    forms = [(case, v) for _b, case, v, _r, _n in plan()] + list(SMOKE_FORMS)
    for case, v in forms:
        if (case, v) in seen:
            continue
        seen.add((case, v))
        cmd = X.dut_cmd(X.CASES[case], os.devnull, 'header' if (case, v) in SMOKE_FORMS else work_of(v), {'v': v})
        show = cmd
        if dev:
            cmd = cmd.replace('MUSQ_BUILD=o3el ', '')
        r = X.on(None, f'cd {REPO} && {cmd} --dry-run')
        ok = r.returncode == 0 and 'error' not in (r.stdout + r.stderr).lower()
        bad += not ok
        print(f"{'ok ' if ok else 'BAD'} {case} {v}:\n      {show}")
        for ln in r.stdout.splitlines():
            if re.search(r"devargs='|el_rss=|elastic=", ln) and 'doca probe' not in ln:
                print('        ' + ln.strip()[:200])
        if not ok:
            print('    ' + (r.stderr.strip() or r.stdout.strip())[-400:])
    for case, rate, dur in ((CASES[0], S_RATES[0], S_DUR), (CASES[0], T_RATES[-1], 7), ('musq2x2', R_RATE, 7)):
        RUN_S[0] = dur
        cmd = X.req_cmd(X.CASES[case], rate, FRAME, ','.join(X.FLOW_IPS))
        r = X.on(X.REQ, cmd + ' --dry-run')
        bad += r.returncode != 0
        print(f"{'ok ' if r.returncode == 0 else 'BAD'} {X.REQ} requester, {case} at {rate:g} Mpps:\n      {cmd}")
    n = defaultdict(int)
    for b, _c, _v, _r, reps in plan():
        n[b] += len(reps)
    print('runs: ' + ', '.join(f'{b} {n[b]}' for b in ('K', 'S', 'T', 'R')) + f', total {sum(n.values())}; smoke '
          f'{len(SMOKE_FORMS)}')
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
    elif X.sh(f'grep -a -c "DOCA_PIPELINES_RSS_QUEUES" {exe}').stdout.strip() in ('', '0'):
        probs.append(f'{BUILDS[0]} has no gates in its pipelines SDK: rebuild it')
    for p in probs:
        print('problem: ' + p)
    return probs


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', choices=['dry', 'plan', 'preflight', 'smoke', 'run'])
    a = ap.parse_args()
    os.makedirs(X.RAW, exist_ok=True)
    if a.mode == 'plan':
        for blk, case, v, rate, reps in plan():
            print(f'{blk} {case:9s} {v:5s} {rate:6.2f} Mpps  --work {work_of(v):8s} {dur_of(v):2d} s  x {len(reps)}')
        return 0
    if a.mode == 'dry':
        return 1 if dry() else 0
    if preflight():
        return 1
    if a.mode == 'preflight':
        return 0
    X.sqn['reset'] = True  # gated (X.reset_allowed): only when the SQN guard needs it, no VF, michlpd idle
    X.init_sqns()
    X.log(f"s3 {a.mode}: highest SQN since boot/reset {X.sqn['max'] and hex(X.sqn['max'])}")
    try:
        if a.mode == 'smoke':
            return 1 if smoke() else 0
        return X.run_blocks(['K', 'S', 'T', 'R'])
    except (X.BlockStop, X.Fatal) as e:
        X.log(f'STOPPED: {e}')
        return 2


for _b in ('K', 'S', 'T', 'R'):
    X.BLOCKS[_b] = block(_b)

if __name__ == '__main__':
    sys.exit(main())
