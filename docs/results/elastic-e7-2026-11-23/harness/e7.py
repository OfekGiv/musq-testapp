#!/usr/bin/env python3
"""Experiment E7 of the elastic plan, 2026-11-23: the ESP SN and SPI carried in the packet's destination MAC address.

Why: a ring behind the NIC's decryption needs the SN and the SPI that the NIC's decap removes. The carriers so far:
the packet metadata (finding 50: 34 cycles a packet, no SPI), the flow mark (refused by DOCA Flow 3.3), a strip of
ESP by the lane (finding 55: 43-45 cycles a packet, more than the lanes have near their limit). Here the NIC's root
pipe copies the SN into the destination MAC address's low 32 bits and the SPI's low 16 bits above them (pipelines
SDK of the elastic copy, DOCA_PIPELINES_SN_MAC), then decrypts and strips ESP as before. Both are then in the
packet's first cache line, and nothing in the completion differs per packet. The lane reads them, writes the port's
own address back and places by them (--sn-source mac, src/sn_mac.hpp, the elastic loop).

Questions:
  1. Does DOCA Flow accept a MAC address as the destination of a copy, and do the SN and the SPI bits arrive in
     it, in which bytes?
  2. What does this carrier cost a lane, against no decryption and against the metadata?
  3. Do the steps of stage S2 (a bucket moves to a new ring under the strict gate, then the old ring is aligned)
     work behind the NIC's decap with it?

Cases (finding 35's harness, ../../swsq-stride-2026-11-06/harness/campaign.py, imported), MUSQ_BUILD=o3el,
--doca-mode esp_rr, --pkts-per-wqe 1 --rxd 1024 --devargs mu_sq_comp_n=128 (mu_sq also --db-wqes 128), two NIC-ESP
SAs from 1.1.1.1 and 1.1.1.2 (4 requester lcores each), --frame-size 162 on the wire (128 B wrapped).
  musq2x2, swsq2x2s   two rings of 2 lanes, DUT lcores 20-26, --txd 8192          (block C)
  musq2x4, swsq2x4s   two rings of 4 lanes, DUT lcores 14,16,20,...,30, --txd 16384 (block M)

Variants (knob v), appended to the DUT command; all with --elastic --sn-recovery on --sn-guard-ms 10
--sn-idle-pad-us 300:
  hdr     no decryption: the ESP packet reaches the lane as the requester's NIC sent it
  macv    --sn-source mac, no decryption: the lane compares what the address carries with the ESP header (smoke)
  macvk   --esp-decap keep --sn-source mac: the same through the decrypt chain's root pipe (smoke)
  mac     --esp-decap nic --sn-source mac: the NIC decrypts and strips, the lane reads the address
  meta    --esp-decap nic --sn-source meta: the SN in the metadata (finding 50)
  mv_mac  --buckets 64 --elastic-start 4,off --reconf 4:1=4,5:ip1.1.1.2=1,9:relearn=0 --el-gate strict (S2's mvs)
          with --esp-decap nic --sn-source mac and --work header
The smoke's first form finds the layout of the six bytes (--sn-mac-layout); the later forms and the run use it.

--work fixed:0 except where --work header is named: only there the DUT marks the packet as a response, which the
requester needs to match it (a packet the NIC stripped has the request header where the DUT looks for it).

Blocks, 2 runs each, a fresh DUT every run:
  C   the cost: hdr, mac, meta on musq2x2 and swsq2x2s at 40 and 58.95 Mpps, 7 s
  M   the steps: mv_mac on musq2x4 and swsq2x4s at 20 Mpps (10 per SA), 14 s (finding 55's mv_hdr runs are the
      reference)

  e7.py dry | plan | preflight | smoke | run
"""

import argparse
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
BUILDS = ('build-ppw1-o3el',)
SDK_A = os.path.join(EVAL, 'build-prom-o3el-ppw1/doca_pipelines_sdk/libdoca_pipelines_meta_rr.a')

FRAME = 162
B_SRC = X.FLOW_IPS[1]
R1 = ' --sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300'
EL = ' --elastic' + R1
T_ON, T_MOVE, T_ALIGN, M_DUR = 4, 5, 9, 14
MOVE = (' --buckets 64' + EL + f' --elastic-start 4,off --reconf {T_ON}:1=4,{T_MOVE}:ip{B_SRC}=1,{T_ALIGN}:relearn=0'
        ' --el-gate strict')
VARIANT = {
    'hdr': EL,
    'macv': EL + ' --sn-source mac',
    'macvk': EL + ' --esp-decap keep --sn-source mac',
    'mac': EL + ' --esp-decap nic --sn-source mac',
    'meta': EL + ' --esp-decap nic --sn-source meta',
    'mv_mac': MOVE + ' --esp-decap nic --sn-source mac',
}
MACS = ('macv', 'macvk', 'mac', 'mv_mac')    # the SN in the address
CHECKED = ('macv', 'macvk')                  # with the ESP header on: compared
C_VARS = ('hdr', 'mac', 'meta')
M_VARS = ('mv_mac',)
C_CASES = ('musq2x2', 'swsq2x2s')
M_CASES = ('musq2x4', 'swsq2x4s')
C_RATES = (40.0, 58.95)
M_RATE = 20.0
SMOKE_RATE = 8.0
REPS = (1, 2)
PLAIN = ('mac', 'mv_mac')            # the NIC strips ESP: with --work header the requester matches
MOVES = ('mv_mac',)
LANE = ('rx_packets', 'tx_packets', 'tx_drops', 'tx_skips', 'sn_mac_checked', 'sn_mac_ok0', 'sn_mac_ok1', 'sn_mac_ok2',
        'sn_mac_ok3', 'sn_mac_spi_ok', 'sn_gap_slots', 'sn_late',
        'sn_foreign', 'sn_rebase', 'sn_skip_short', 'sn_guard', 'sn_idle_pad', 'sn_other_sa', 'sn_shared',
        'sn_align_pad', 'sn_drain_pad', 'sn_meta_none', 'sn_meta_ok', 'sn_meta_bad')
EXTRA_COLS = (['variant', 'ok', 'why', 'layout', 'layout_found', 'first_packet', 'nic_line', 'move_gate', 'move_nic_us', 'move_lanes', 'move_held_us',
               'move_old', 'align_lanes', 'align_pad', 'end_g0', 'end_g1', 'end_in_step'] + [f'tot_{k}' for k in LANE])
X.COLS = EXTRA_COLS + X.COLS

_dut_cmd = X.dut_cmd


def dut_cmd(c, csv_path, work='fixed:0', knob=None):
    k = knob or {}
    cmd = _dut_cmd(c, csv_path, work, knob) + VARIANT[k.get('v', 'hdr')]
    if k.get('v') in MACS and k.get('layout'):  # the layout the smoke found, when it is not the default
        cmd += f" --sn-mac-layout {k['layout']}"
    return cmd


X.dut_cmd = dut_cmd

# The base harness sends for 7 s; the steps of block M need 14.
RUN_S = [7]
_req_cmd = X.req_cmd


def req_cmd(c, target, frame=128, ips=None, per_src=None, dur=7, stream_tag=None):
    return _req_cmd(c, target, frame, ips, per_src, RUN_S[0], stream_tag)


X.req_cmd = req_cmd

RE_NIC = re.compile(r'DOCA esp(?: decap|_rr): the ESP SN.*')
RE_FIRST = re.compile(r'--sn-source mac, first ESP packet: (destination MAC \S+, header SPI \S+ SN \S+)')
RE_MOVE = re.compile(r'elastic: bucket \d+: group 0 -> 1 \((\w+) gate\), NIC update ([\d.]+) us, step ([\d.]+) us; '
                     r'new ring: (.*?); old ring: (.*)')
RE_RING = re.compile(r'(\d+) of (\d+) lanes in step at offset (-?\d+) \((\d+) reported.*?\), (\d+) empty slot\(s\), '
                     r'held ([\d.]+) us')
RE_ALIGN = re.compile(r'elastic: group 0 aligned after learning its SA again: (\d+) of (\d+) lanes in step at offset '
                      r'(-?\d+) \((\d+) reported\), (\d+) empty slot\(s\), in ([\d.]+) us')
RE_END = re.compile(r'elastic: group (\d) at the end: (\d+) core\(s\), (\d+) bucket\(s\), (\d+) of (\d+) lanes place by '
                    r'SN, offsets (\S+) \((equal|not equal)\), positions (\S+)')


def work_of(v):
    return 'header' if v == 'mv_mac' else 'fixed:0'


def layout():
    """The layout of the address's bytes that the smoke found (0 until then)."""
    return int(X.state().get('mac_layout', 0))


def knob_of(v):
    k = {'v': v}
    if v in MACS and layout():
        k['layout'] = layout()
    return k


def finals(csv_path):
    """The lanes' counters at the end of the run, summed over the cores."""
    fin = X.final_totals(csv_path)
    return {k: sum(fin['core'][i].get(k, 0) for i in fin['ids']) for k in LANE}


_run_one = X.run_one


def run_one(block, name, target, tag, **kw):
    v = (kw.get('knob') or {}).get('v', 'hdr')
    RUN_S[0] = M_DUR if v in MOVES else 7
    row = _run_one(block, name, target, tag, **kw)
    text = open(os.path.join(X.RAW, f'dut_{tag}.log'), errors='replace').read()
    tot = finals(os.path.join(X.RAW, f'dut_{tag}.csv'))
    ex = dict.fromkeys(EXTRA_COLS, '')
    ex['variant'] = v
    m = RE_NIC.search(text)
    ex['nic_line'] = m.group(0)[:120] if m else ''
    ex['layout'] = (kw.get('knob') or {}).get('layout', 0) if v in MACS else ''
    ex['first_packet'] = ' | '.join(sorted(set(RE_FIRST.findall(text))))[:300]
    ex.update({f'tot_{k}': tot[k] for k in LANE})
    why = []
    lanes = X.CASES[name]['N']
    if v in MOVES:
        m = RE_MOVE.search(text)
        if m:
            ex.update(move_gate=m.group(1), move_nic_us=float(m.group(2)), move_old=m.group(5).strip())
            r = RE_RING.search(m.group(4))
            if r:
                ex.update(move_lanes=int(r.group(1)), move_held_us=float(r.group(6)))
        if ex['move_lanes'] != lanes:
            why.append(f"the move: {ex['move_lanes'] or 0} of {lanes} lanes of the new ring in step")
        m = RE_ALIGN.search(text)
        if m:
            ex.update(align_lanes=int(m.group(1)), align_pad=int(m.group(5)))
        if ex['align_lanes'] != lanes:
            why.append(f"the align step: {ex['align_lanes'] or 0} of {lanes} lanes of ring 0 in step")
    ends = RE_END.findall(text)
    for g, _cores, _bk, by_sn, n, offs, eq, _pos in ends:
        ex[f'end_g{g}'] = f'{by_sn}/{n} by SN, offsets {offs} ({eq})'
    ex['end_in_step'] = 'yes' if len(ends) == 2 and all(e[3] == e[4] and e[6] == 'equal' for e in ends) else 'no'
    if ex['end_in_step'] != 'yes':
        why.append(f"at the end: {ex['end_g0']}; {ex['end_g1']}")
    if v in MACS and 'MAC address' not in ex['nic_line']:
        why.append("no line of the pipeline for the copy into the MAC address")
    if v in CHECKED:
        n = tot['sn_mac_checked']
        right = [k for k in range(4) if n and tot[f'sn_mac_ok{k}'] == n]
        ex['layout_found'] = right[0] if len(right) == 1 else ''
        if n != tot['rx_packets'] or len(right) != 1:
            why.append(f"address against header: {n} of {tot['rx_packets']} compared, right per layout "
                       + '/'.join(str(tot[f'sn_mac_ok{k}']) for k in range(4)))
        elif right[0] != ex['layout']:
            why.append(f"the SN is in layout {right[0]}, this run read layout {ex['layout']}")
        elif tot['sn_mac_spi_ok'] != n:
            why.append(f"the SPI bits are right in {tot['sn_mac_spi_ok']} of {n} packets")
    if kw.get('work') == 'header' and v in PLAIN and (row.get('matched_pct') in ('', None) or row['matched_pct'] < 99.9):
        why.append(f"the requester matched {row.get('matched_pct')} % of what it sent")
    if v not in MOVES and (tot['sn_late'] or tot['sn_foreign'] > X.STRAY):
        why.append(f"lanes: {tot['sn_late']} late, {tot['sn_foreign']} foreign packets")
    row.update(ex)
    row['ok'], row['why'] = not why, '; '.join(why)
    extra = ''
    if v in CHECKED:
        extra += (f" | address against header: {tot['sn_mac_checked']} compared, right per layout "
                  + '/'.join(str(tot[f'sn_mac_ok{k}']) for k in range(4)) + f", SPI bits {tot['sn_mac_spi_ok']}; "
                  + ex['first_packet'])
    if kw.get('work') == 'header' and row.get('matched_pct') not in ('', None):
        extra += f" | requester matched {row['matched_pct']:.3f} % of {row.get('req_sent')}"
    if v in MOVES:
        extra += (f" | move ({ex['move_gate']}): {ex['move_lanes']} of {lanes} in step, held {ex['move_held_us']} us, "
                  f"old ring {ex['move_old']}; align {ex['align_lanes']} of {lanes}")
    X.log(f"    {tag}: {'ok' if not why else 'NOT OK: ' + row['why']}; {row['cyc_per_pkt']:.1f} cyc/pkt, cpu "
          f"{row['cpu_per_core']}; gaps {tot['sn_gap_slots']}, late {tot['sn_late']}, foreign {tot['sn_foreign']}, "
          f"guard {tot['sn_guard']}; end {ex['end_g0']}; {ex['end_g1']}{extra}")
    return row


X.run_one = run_one


def plan():
    out = []
    for rate in C_RATES:
        for v in C_VARS:
            for case in C_CASES:
                out.append(('C', case, v, rate))
    for v in M_VARS:
        for case in M_CASES:
            out.append(('M', case, v, M_RATE))
    return out


def block(which):
    def run():
        for rep in REPS:
            for blk, case, v, rate in plan():
                if blk == which:
                    X.fixed(blk, case, rate, f'{blk}_{case}_{v}_{rate:g}_{rep}', work=work_of(v), knob=knob_of(v),
                            frame=FRAME)
    return run


SMOKE_FORMS = (('musq2x2', 'macv', 'fixed:0'), ('musq2x2', 'macvk', 'fixed:0'), ('musq2x2', 'mac', 'header'),
               ('swsq2x2s', 'mac', 'header'), ('musq2x2', 'mac', 'fixed:0'), ('musq2x4', 'mv_mac', 'header'))


def smoke():
    """Six forms at 8 Mpps (4 per SA). Pass, all forms: the pipeline is built with the copy into the address; the
    base verdict (nothing refused, nothing lost, the offered rate reached); nothing refused or lost in the whole
    run; no lane with a late or a foreign packet; both rings in step at the end; nothing stranded. macv, macvk
    (the ESP header still on): every packet compared, exactly one layout of the six bytes reads every SN right, the
    two other bytes are 16 bits of the SPI in every packet, and no ESP SN reorder at the requester. If the first
    form finds another layout than 0 it is kept (state.json) and the form runs again with it. mac with --work
    header: the requester matches at least 99.9 % of what it sent, which needs the port's address written back
    and the packet whole. mv_mac: the move takes all 4 lanes of the new ring in step, the align step all 4 of
    ring 0. The first form that fails stops the smoke. A rerun of one form: E7_SMOKE_ONLY=<index>
    E7_SMOKE_SUFFIX=_rerun."""
    only, suffix = os.environ.get('E7_SMOKE_ONLY'), os.environ.get('E7_SMOKE_SUFFIX', '')
    for i, (case, v, work) in enumerate(SMOKE_FORMS):
        if only and only != str(i):
            continue
        row = None
        for attempt in (0, 1):
            tag = f"SMOKE_{i}_{case}_{v}_{X.label(work)}{'_l' + str(layout()) if layout() else ''}{suffix}"
            if tag in X.done_tags('SMOKE'):
                row = None
                break
            row = X.fixed('SMOKE', case, SMOKE_RATE, tag, work=work, knob=knob_of(v), frame=FRAME)
            found = row.get('layout_found')
            if i == 0 and attempt == 0 and found not in ('', None) and int(found) != layout():
                X.set_state(mac_layout=int(found))
                X.log(f'SMOKE: the SN is in layout {found} of the address; running the form again with it')
                continue
            break
        if row is None:
            continue
        why = [row['why']] if not row['ok'] else []
        if not row['pass']:
            why.append(f"base verdict {row['limit']}")
        if int(row['refused_whole_run']) or int(row['rx_lost_whole_run']) > X.STRAY:
            why.append(f"whole run: refused {row['refused_whole_run']}, RX lost {row['rx_lost_whole_run']}")
        if int(row['stranded']):
            why.append(f"stranded {row['stranded']}")
        if v in CHECKED and int(row['sn_reorders']):
            why.append(f"{row['sn_reorders']} ESP SN reorders")
        X.log(f"SMOKE {case} {v} ({work}): {'PASS' if not why else 'FAIL ' + '; '.join(why)}")
        if why:
            return [f'{case} {v}']
    return []


def dry():
    """--dry-run of every DUT form and of the requester forms. E7_DRY_BUILD=dev runs the DUT forms on the O2 build
    (build-ppw1): the same option parser, before the o3el variant is rebuilt."""
    dev = os.environ.get('E7_DRY_BUILD') == 'dev'
    bad, seen = 0, set()
    forms = [(case, v, work_of(v)) for _b, case, v, _r in plan()] + list(SMOKE_FORMS)
    for case, v, work in forms:
        if (case, v, work) in seen:
            continue
        seen.add((case, v, work))
        cmd = X.dut_cmd(X.CASES[case], os.devnull, work, knob_of(v))
        show = cmd
        if dev:
            cmd = cmd.replace('MUSQ_BUILD=o3el ', '')
        r = X.on(None, f'cd {REPO} && {cmd} --dry-run')
        ok = r.returncode == 0 and 'error' not in (r.stdout + r.stderr).lower()
        bad += not ok
        print(f"{'ok ' if ok else 'BAD'} {case} {v}:\n      {show}")
        for ln in r.stdout.splitlines():
            if re.search(r'esp_decap=|sn_source=', ln):
                print('        ' + ln.strip()[:200])
        if not ok:
            print('    ' + (r.stderr.strip() or r.stdout.strip())[-400:])
    for case, rate, dur in ((C_CASES[0], C_RATES[0], 7), (C_CASES[0], C_RATES[1], 7), (M_CASES[0], M_RATE, M_DUR)):
        RUN_S[0] = dur
        cmd = X.req_cmd(X.CASES[case], rate, FRAME, ','.join(X.FLOW_IPS))
        r = X.on(X.REQ, cmd + ' --dry-run')
        bad += r.returncode != 0
        print(f"{'ok ' if r.returncode == 0 else 'BAD'} {X.REQ} requester, {case} at {rate:g} Mpps:\n      {cmd}")
    n = defaultdict(int)
    for b, *_ in plan():
        n[b] += len(REPS)
    print('runs: ' + ', '.join(f'{b} {n[b]}' for b in ('C', 'M')) + f', smoke {len(SMOKE_FORMS)}')
    return bad


def preflight():
    probs = X.setup_problems()
    digest = f'cd {REPO} && LC_ALL=C sh -c "md5sum src/* scripts/run.sh"'
    if X.on(None, digest).stdout == X.on(X.REQ, digest).stdout:
        probs = [p for p in probs if 'has other sources' not in p]
    # only the o3el DOCA build runs here: the base harness's own list of builds does not apply
    probs = [p for p in probs if 'is stale' not in p]
    probs += X.host_problems(None, X.DUT, sorted({18} | set(X.L8)), True) + \
        X.host_problems(X.REQ, X.REQ, [0] + X.REQ_LCORES, False)
    srcs = [os.path.join(REPO, 'src', f) for f in os.listdir(os.path.join(REPO, 'src'))] + [SDK_A]
    newest = max(os.path.getmtime(f) for f in srcs)
    for b in BUILDS:
        exe = os.path.join(REPO, b, 'musq-testapp')
        if not os.path.exists(exe) or os.path.getmtime(exe) < newest:
            probs.append(f'{b} is older than src/ or the pipelines SDK: scripts/build_prom_o3.sh o3el-ppw1')
    # the SDK is linked into the app statically (a thin archive in the build tree): look in the binary
    exe = os.path.join(REPO, BUILDS[0], 'musq-testapp')
    if X.sh(f'grep -a -c "DOCA_PIPELINES_SN_MAC" {exe}').stdout.strip() in ('', '0'):
        probs.append(f'{BUILDS[0]} has no SN-in-MAC copy in its pipelines SDK: rebuild it')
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
                print(f'{blk} {case:9s} {v:7s} {rate:6.2f} Mpps  --work {work_of(v):8s} run {rep}')
        return 0
    if a.mode == 'dry':
        return 1 if dry() else 0
    if preflight():
        return 1
    if a.mode == 'preflight':
        return 0
    X.sqn['reset'] = True  # gated (X.reset_allowed): only when the SQN guard needs it, no VF, michlpd idle
    X.init_sqns()
    X.log(f"e7 {a.mode}: highest SQN since boot/reset {X.sqn['max'] and hex(X.sqn['max'])}")
    try:
        if a.mode == 'smoke':
            return 1 if smoke() else 0
        return X.run_blocks(['C', 'M'])
    except (X.BlockStop, X.Fatal) as e:
        X.log(f'STOPPED: {e}')
        return 2


for _b in ('C', 'M'):
    X.BLOCKS[_b] = block(_b)

if __name__ == '__main__':
    sys.exit(main())
