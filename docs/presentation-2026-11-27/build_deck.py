#!/usr/bin/env python3
"""The 2026-11-27 overview deck for the supervisor: MUSQ's elastic design, its setup, its tests and the
comparisons. Plain slides (white, Calibri), native tables and bar charts, diagrams from plain shapes, the timelines
as pictures (figures/, from build_figures.py), speaker notes with the sources. Writes musq-overview-2026-11-27.pptx
and, as a check (there is no LibreOffice here), preview/slide-NN.png drawn from the same element list with
overflow and overlap warnings.

Needs python-pptx (installed into the session scratchpad: PYTHONPATH=<scratchpad>/pylib)."""
import os
import sys

from PIL import ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
FIG = os.path.join(HERE, 'figures')
OUT = os.path.join(HERE, 'musq-overview-2026-11-27.pptx')
PREV = os.path.join(HERE, 'preview')
W, H = 13.333, 7.5
BODY_BOTTOM = 6.85      # content must end above the source line
INK, MUTED, LINE = '1A1A1A', '6B6B6B', 'BFBFBF'
MU, SW, RSS, GREY, LIGHT = '2563EB', 'EA7A1E', '0E9AA7', 'D9D9D9', 'F2F2F2'
LANE = ['DCE7FB', 'FCE5D0', 'D5F0EE', 'E9DDF7']   # four lane tints

# ── the element model: every slide is a list of elements, drawn by both backends ──────────────────────────────

SLIDES = []


class S:
    def __init__(self, title, notes='', source='', kind='content'):
        self.title, self.notes, self.source, self.kind, self.el = title, notes, source, kind, []
        SLIDES.append(self)

    def text(self, x, y, w, h, paras, size=18, color=INK, bold=False, bullets=False, align='l', after=6,
             anchor='t', name=None):
        """paras: list of str, or of (str, dict) for a paragraph with its own options (bold, size, color, level)."""
        self.el.append(dict(k='text', x=x, y=y, w=w, h=h, paras=paras, size=size, color=color, bold=bold,
                            bullets=bullets, align=align, after=after, anchor=anchor, name=name))

    def box(self, x, y, w, h, label='', fill=LIGHT, line='7F7F7F', size=14, bold=False, color=INK, dash=False,
            round_=True, align='c', anchor='m'):
        self.el.append(dict(k='box', x=x, y=y, w=w, h=h, label=label, fill=fill, line=line, size=size, bold=bold,
                            color=color, dash=dash, round_=round_, align=align, anchor=anchor))

    def arrow(self, x1, y1, x2, y2, color='595959', width=2.0):
        self.el.append(dict(k='arrow', x1=x1, y1=y1, x2=x2, y2=y2, color=color, width=width))

    def pic(self, path, x, y, w):
        from PIL import Image
        iw, ih = Image.open(path).size
        self.el.append(dict(k='pic', path=path, x=x, y=y, w=w, h=w * ih / iw))

    def table(self, x, y, cols, rows, size=15, header=True, bold_first_col=False, name=None):
        self.el.append(dict(k='table', x=x, y=y, cols=cols, rows=rows, size=size, header=header,
                            bold_first_col=bold_first_col, name=name))

    def chart(self, x, y, w, h, cats, series, title='', number='0', vmax=None, point_colors=None, legend=True):
        """series: list of (name, values, hex colour)."""
        self.el.append(dict(k='chart', x=x, y=y, w=w, h=h, cats=cats, series=series, title=title, number=number,
                            vmax=vmax, point_colors=point_colors, legend=legend))


def standard(s):
    """Title and source line positions for a content slide."""
    return dict(title=(0.6, 0.35, 12.1, 0.85), source=(0.6, 6.98, 12.1, 0.36))


# ── the slides ───────────────────────────────────────────────────────────────────────────────────────────────────

def build_slides():
    # 1 title
    s = S('MUSQ: the elastic design and results', kind='title', notes=(
        'mu_sq ("MUSQ", "PROM") is the NIC feature: one hardware send queue (SQ) shared by several cores, each core '
        'owning a lane (every N-th slot); the NIC sends the slots in ring order, so order is kept across cores. '
        'sw-sq is the same scheme done in the driver (software baseline). Results in docs/musq-investigation.md, '
        'findings 47-64.'))
    s.text(0.9, 3.55, 11.5, 0.6, ['Progress update, 27 November 2026'], size=22, color=MUTED)
    s.text(0.9, 4.25, 11.5, 1.2, ['One hardware send queue shared by several cores; the NIC keeps the packet order. '
                                  'New: the elastic design, which changes the cores, groups and mode while traffic '
                                  'runs.'], size=18, color=INK)

    # 2 bottom line
    s = S('The bottom line', source='Findings 60-64', notes=(
        'Per core: finding 61 (8 cores, 2 heavy flows, H mix): mu_sq 68 against RSS 64 / 35 / 52 (none / NAT / LB) '
        'and 12 / 7.5 / 7.25 against 3.38 / 1.95 / 1.85 with bimodal / exponential / 1 us work. Per flow: finding '
        '63. 4 flows: findings 62-64. Order: finding 61 (1,144 runs at or below their maximum). Elastic: finding 60 '
        '(M12, 5 runs a scenario). Trace: findings 61 and 62 (late drops 0.001 % at 2 Mpps, 9.9 % at 32 with 4 '
        'SAs, 13-25 % at 32-64 with 2 SAs).'))
    s.table(0.6, 1.45, [4.3, 7.8], [
        ['Situation', 'Result'],
        ['A few heavy flows (one tunnel each) that need more than one core', 'mu_sq wins: per flow 2.0x RSS with NAT, '
         '1.4x with LB; per core 1.3-1.9x on 8 cores'],
        ['Heavy work per packet (about 1 us), 2 heavy flows', 'mu_sq wins: 3.5-3.9x RSS on 8 cores'],
        ['Many connections inside the tunnels', 'RSS is as good or better: it spreads the connections'],
        ['4 heavy flows', 'RSS slightly ahead (72 vs 68 Mpps): a NIC limit, not the cores'],
        ['Packet order', 'No design reorders a connection below its maximum'],
        ['Elastic design: a controller on the main core + 3 steps', 'All steps work, scripted and decided by the '
         'controller: 65 of 65 mu_sq runs, nothing lost or reordered by the steps'],
        ['Real traffic (MAWI trace)', 'Open problem: the rings drop packets as "late" at every rate'],
    ], size=16)

    # 3 mu_sq recap
    s = S('mu_sq in one slide', source='Findings 9, 24-25 (mu_sq); 31-35 (sw-sq)', notes=(
        'The NIC steers SN s to lane s mod N (round robin on the ESP sequence number). Each lane writes into its own '
        'slots of the shared ring; the NIC sends the ring in slot order. sw-sq (--sw-sq N --sw-sq-stride) is the '
        'same layout in the mlx5 driver: N TX queues on one plain hardware SQ, a done bitmap and a try-locked '
        'sender.'))
    s.box(0.6, 2.25, 1.9, 1.1, 'One flow\nSN 0, 1, 2, 3, ...', fill='FFFFFF', size=15)
    s.arrow(2.5, 2.8, 3.0, 2.8)
    s.box(3.0, 2.25, 1.9, 1.1, 'NIC\nround robin:\nSN mod 4', fill=GREY, size=15)
    for i in range(4):
        y = 1.55 + i * 0.68
        s.arrow(4.9, 2.8, 5.45, y + 0.27)
        s.box(5.45, y, 1.55, 0.54, f'core {i} = lane {i}', fill=LANE[i], size=14)
        s.arrow(7.0, y + 0.27, 7.55, 2.8)
    s.text(7.55, 1.6, 5.2, 0.45, ['One shared send queue (ring), slots in SN order:'], size=14, color=MUTED)
    for j in range(8):
        s.box(7.55 + j * 0.64, 2.52, 0.6, 0.56, f'SN {j}', fill=LANE[j % 4], size=13, round_=False)
    s.text(7.55, 3.15, 5.2, 0.45, ['The NIC sends the slots in order: the flow leaves in order'], size=14,
           color=MUTED)
    s.text(0.6, 4.35, 12.1, 2.4, [
        'One heavy flow is spread over 4 cores (lanes).',
        'Each core writes only into its own slots of one shared send queue (the ring).',
        'The NIC sends the slots in order, so the flow stays in order with no ordering work in software.',
        'sw-sq: the same idea done in the driver software (the cores share one normal send queue). It is our '
        'software baseline.'], size=18, bullets=True)

    # 4 groups and lanes
    s = S('Setup: groups and lanes', source='Findings 30, 51, 52', notes=(
        '--musq-groups G, 4 lanes a group (mu_sq_log_grp_size=2), --buckets 64 (the NIC hash on the outer IPv4 '
        'source, --group-hash src, into 64 buckets; each bucket points to a group; a bucket is re-pointed in 2-3 us '
        'under traffic, finding 50). Finding 51: one core on a 4-lane ring 20 Mpps in order, two cores 40 (the '
        "ring's limit 42-46), 8 lanes worse at every point at 0 ns of work. One mempool per group."))
    s.box(0.6, 2.35, 1.6, 1.0, 'Flows\n(one tunnel each)', fill='FFFFFF', size=14)
    s.arrow(2.2, 2.85, 2.55, 2.85)
    s.box(2.55, 2.1, 1.95, 1.5, 'NIC:\nhash of the source IP\n-> 64 buckets\n-> group', fill=GREY, size=14)
    for g, y in ((0, 1.5), (1, 3.25)):
        s.arrow(4.5, 2.85, 4.85, y + 0.75)
        s.box(4.85, y, 2.85, 1.5, '', fill='FFFFFF', line='7F7F7F')
        s.text(4.95, y + 0.05, 2.7, 0.4, [f'Group {g} = one ring'], size=14, bold=True)
        for i in range(4):
            s.box(5.0 + i * 0.66, y + 0.5, 0.6, 0.5, f'lane {i}', fill=LANE[i], size=11, round_=False)
        s.text(4.95, y + 1.03, 2.7, 0.42, ['served by 1, 2 or 4 cores'], size=12, color=MUTED)
    s.text(4.85, 4.8, 2.85, 0.4, ['... up to G groups'], size=13, color=MUTED)
    s.table(0.6, 5.35, [3.3, 1.9, 2.0], [['One 4-lane ring, no work', '1 core', '2 cores'],
                                         ['Mpps in order', '20', '40 (ring limit 42-46)']], size=14)
    s.text(8.1, 1.45, 4.6, 5.3, [
        'A group = one shared ring with 4 lanes.',
        'The NIC picks the group: a hash of the source IP selects one of 64 buckets; each bucket points to a group.',
        'The lane count is fixed when the ring is created. What changes while running is how many cores serve the '
        'lanes: 1, 2 or 4.',
        'Why 4 lanes: 2 cores already bring a ring near its limit; 8 lanes were worse at every point we measured '
        '(without work).'],
        size=17, bullets=True)

    # 5 the NIC strip
    s = S('Setup: the NIC strips ESP and saves the SN', source='Findings 55, 56, 64', notes=(
        '--esp-decap nic --sn-source mac. The root pipe copies the SN and the SPI low 16 bits into the destination '
        'MAC before decrypt and decap; the lane reads them (about 9 cycles a packet), writes the port MAC back and '
        'places the packet by SN. The alternatives cost more: SN in metadata 34 cycles (finding 50), the core '
        'stripping ESP 43-45 cycles (finding 55). Steps 1-4 run in the NIC. Finding 64: step 3 together with the '
        'steering is the 69 Mpps limit of 4 rings.'))
    s.pic(os.path.join(FIG, 'esp-strip-scheme.png'), 1.85, 1.3, 9.6)

    # 6 own queues for the fallback
    s = S('Setup: own queues for the RSS fallback', source='Findings 54, 57', notes=(
        '--el-rss: every worker lcore gets one more RX queue and an ordinary TX queue behind the groups\' queues '
        '(PMD devarg sq_grp_txqs); the NIC gets a gate per group in front of its round robin, with an RSS pipe '
        'over the group\'s own queues (DOCA_PIPELINES_RSS_QUEUES). Provisioning costs mu_sq +1.9 busy cycles a '
        'packet at 40 Mpps (261.3 -> 263.2). No extra core. --plain-lcores (finding 54) is a different feature: '
        'cores outside the groups with plain SQs.'))
    s.box(0.6, 2.4, 1.6, 1.0, "The group's\nflows", fill='FFFFFF', size=14)
    s.arrow(2.2, 2.9, 2.6, 2.9)
    s.box(2.6, 2.3, 1.75, 1.2, 'NIC gate\n(one per group)', fill=GREY, size=14)
    s.arrow(4.35, 2.6, 4.85, 1.95)
    s.arrow(4.35, 3.2, 4.85, 3.85)
    s.box(4.85, 1.45, 2.8, 1.0, 'Mode 1: the ring\n(order by SN)', fill=LANE[0], size=14)
    s.box(4.85, 3.35, 2.8, 1.0, "Mode 2: RSS over the\ncores' own queues", fill=LANE[2], size=14)
    s.arrow(7.65, 1.95, 8.1, 2.5)
    s.arrow(7.65, 3.85, 8.1, 3.3)
    s.box(8.1, 1.45, 4.6, 2.9, '', fill='FFFFFF')
    s.text(8.2, 1.5, 4.4, 2.8, [("The group's cores (1, 2 or 4)", dict(bold=True)), 'Each core has:',
                                ('its lane of the ring', dict(level=1)),
                                ('its own receive queue', dict(level=1)),
                                ('its own normal send queue', dict(level=1))], size=15)
    s.text(0.6, 4.75, 12.1, 2.0, [
        'With the RSS fallback on, each core of a group also gets its own receive queue and its own normal send queue.',
        'A gate in the NIC (one per group) sends the group\'s flows either to the ring or to RSS over those queues.',
        'No extra core: the same cores serve both modes. Cost while unused: about 2 cycles per packet.'],
        size=17, bullets=True)

    # 7 start
    s = S('Setup: how a run starts', source='Findings 62 (1 core a group + the controller), 63 (4 cores from the start)',
          notes=('Finding 62: --elastic-start 1,1,1,1 --el-policy; the policy waits cool_s = 0.5 s after a core step '
                 '(src/elastic_policy.hpp:59), so the 2nd core comes after a median 0.10 s and the 4th at 0.64 s; '
                 'at the 2-flow rates each run lost 1.8-23.6 M packets in its first 0.6 s, and at 68-70 Mpps the '
                 'start-up refusals tripped the guard and reordered 31-75 % of the matched responses. Finding 63: '
                 '--elastic-start 4,4 (2 groups x 4 lanes, 2 heavy flows) lossless over the whole run up to 72; '
                 'the 1-core column is finding 62\'s 4 groups x 4 lanes with the same 2 flows.'))
    s.table(0.6, 1.5, [4.6, 3.75, 3.75], [
        ['', 'Start on 1 core a group; the controller adds cores', 'Start with 4 cores a group'],
        ['2nd core / 4th core arrive after', '0.10 s / 0.64 s', 'already there'],
        ['Packets lost at the start (2 heavy flows)', '1.8 to 24 million a run', 'none, up to 72 Mpps'],
        ['Order at 68-70 Mpps', 'lost for the rest of the run', 'kept'],
        ['Cores in use (2 heavy flows, 4 groups)', '10 of 16 (4 + 4 + 1 + 1)', '16 of 16'],
    ], size=16)
    s.text(0.6, 4.3, 12.1, 1.8, [
        'The controller waits 0.5 s after each core step, so a group needs 0.6 s to reach 4 cores.',
        'To try: jump straight to the needed core count, or wait less between steps.'], size=18, bullets=True)

    # 8 recovery
    s = S('The base layer: recovery', source='Findings 47, 47b', notes=(
        '--sn-recovery on (R1): each lane posts a packet at (SN - base) >> log2(N); a gap becomes empty slots '
        '(rte_pmd_mlx5_tx_skip), a late packet is freed. Guard (--sn-guard-ms 10): after short skips keep '
        'recurring, the lane places by fill count (order lost until realigned). Idle pad (--sn-idle-pad-us 300): '
        'an idle lane posts empty slots up to the group frontier, so nothing stays stuck (0 in 36 runs). Table: '
        'finding 47b, mu_sq, rings limit (0 ns of work), forwarded Mpps.'))
    s.text(0.6, 1.45, 7.6, 0.45, ['Ring slots of a 4-lane group:'], size=15, color=MUTED)
    for j in range(8):
        lost = j == 5
        s.box(0.6 + j * 0.92, 1.95, 0.86, 0.7, 'empty' if lost else f'SN {j}', fill='FFFFFF' if lost else LANE[j % 4],
              dash=lost, size=14, round_=False)
        s.text(0.6 + j * 0.92, 2.68, 0.86, 0.35, [f'lane {j % 4}'], size=11, color=MUTED, align='c')
    s.text(0.6, 3.05, 7.6, 0.75, ['SN 5 was lost: its slot stays empty, the NIC skips it, SN 4 and SN 6 still leave '
                                  'in order.'], size=15)
    s.text(8.5, 1.45, 4.2, 3.3, [
        'Each core puts a packet in the slot its SN gives it, not in its next free slot.',
        'Guard: under overload, go back to the next free slot (no collapse).',
        'Idle pad: an idle core fills its empty slots, so nothing gets stuck.'], size=16, bullets=True)
    s.table(0.6, 4.2, [3.7, 2.3, 2.9, 2.9], [
        ['Ring overloaded: forwarded Mpps', 'Recovery off', 'Slots by SN only', 'Slots by SN + guard'],
        ['Offered 1.05 x the limit', '62.8', '39.5', '66.0'],
        ['Offered 1.2 x the limit', '69.2', '0.02 (collapse)', '64.9'],
    ], size=15)
    s.text(0.6, 5.75, 12.1, 1.0, ['Without the guard every lost packet still takes a slot and the ring collapses. '
                                  'Cost of recovery where the cores are the limit: 4-5 %.'], size=15, color=MUTED)

    # 9 the controller
    s = S('The controller: one policy on the main core', source='Findings 51, 57, 59, 60, 62; src/elastic.cpp',
          notes=('The policy (--el-policy) runs in monitor_loop on the main lcore (el_policy_tick, every 100 ms), a '
                 'core of its own that processes no packets (--main-lcore must not be in --lcores). It calls the '
                 'same steps a scripted --reconf calls (ElPolEnv: el_set_cores, el_move, el_align, el_to_rss, '
                 'el_to_ring). A lane changes core by RELEASE then ACQUIRE through one mailbox word per worker, '
                 'written only by the main lcore and read once per loop pass; each command is acknowledged. A move '
                 'arms the new ring, re-points the bucket in the NIC and marks the old ring; a switch turns the '
                 'group\'s gate. Tested: finding 59 (20 runs, 19 then 20 of 20 after two refinements), finding 60 '
                 '(25 of 25 expected decisions per engine, none when calm), finding 62 (every elastic run, 574 core '
                 'steps). The main lcore waits with rte_delay_ms, which spins: it shows 100 % busy though its work is '
                 'tiny.'))
    s.box(0.6, 1.55, 2.7, 2.6, '', fill=LIGHT)
    s.text(0.7, 1.6, 2.5, 2.5, [('NIC', dict(bold=True)), 'bucket -> group', 'gate: ring or RSS',
                                'counts packets per bucket and drops at receive'], size=15)
    s.box(5.3, 2.05, 2.75, 1.6, 'Main core\n\nthe controller,\nevery 100 ms', fill=GREY, size=16)
    s.box(10.05, 1.55, 2.65, 2.6, '', fill=LIGHT)
    s.text(10.15, 1.6, 2.45, 2.5, [('Worker cores', dict(bold=True)), 'process packets',
                                   'count packets, bursts, refusals', 'read 1 mailbox word per loop pass'], size=15)
    s.arrow(3.3, 2.45, 5.3, 2.45)
    s.text(3.3, 1.75, 2.0, 0.7, ['packets per bucket, drops at receive'], size=12, color=MUTED, align='c')
    s.arrow(5.3, 3.25, 3.3, 3.25)
    s.text(3.3, 3.32, 2.0, 0.75, ['move a bucket, turn the gate (a few us)'], size=12, color=MUTED, align='c')
    s.arrow(10.05, 2.45, 8.05, 2.45)
    s.text(8.05, 1.85, 2.0, 0.6, ['load counters'], size=12, color=MUTED, align='c')
    s.arrow(8.05, 3.25, 10.05, 3.25)
    s.text(8.05, 3.32, 2.0, 0.75, ['"take lane 2", "release lane 2" (1-12 us)'], size=12, color=MUTED,
           align='c')
    s.text(0.6, 4.45, 12.1, 2.35, [
        'A separate main core runs the controller; it processes no packets. The workers only read one word per loop '
        'pass, so the packet path stays as it was (at most 2.6 cycles a packet).',
        'It calls three steps: add cores (step 1), move a tunnel to another group (step 2), fall back to RSS (step '
        '3). A script can call the same steps.',
        'Implemented and tested on the NIC: it decides within 0.1-0.3 s, made the right decisions in 25 of 25 runs '
        'and none when calm, and ran in every elastic run since (findings 59, 60, 62).'], size=16, bullets=True)

    # 10 the controller's rules
    s = S("The controller's rules", source='Findings 59, 62; src/elastic_policy.hpp', notes=(
        'ElPolicy in src/elastic_policy.hpp. Per window and group it gets packets received, sent, refused by the '
        'ring, lost at RX, RX bursts and full ones, guard trips, a sample of the ring lanes\' flows (one packet a '
        'burst, a 256-bin hash histogram), and the NIC\'s per-bucket counters (refreshed every 0.5 s by the PMD, so '
        'averaged over 1.5-3 s). Thresholds: burst_hot 16 packets, full_hot 25 %, loss_hot 0.1 %, ref_hot 0.2 %, '
        'hot_windows 2, cool_s 0.5, cool_big_s 1.0, core_mpps 15, rss_gain 1.2, confirm_s 1, keep_gain 1.05, quiet_s '
        '1, back-off 10 s doubling. Only growth (stage S4 of the plan). Start-up: finding 62, 1-core start, the 4th '
        'core after 0.64 s, up to 24 M packets lost a run.'))
    s.table(0.6, 1.4, [5.6, 6.5], [
        ['What it sees in a group', 'What it does'],
        ['Cores busy: RX bursts of 16+ packets, 25 % of bursts full, or packets lost at receive',
         'Step 1: add cores, 1 -> 2 -> 4'],
        ['Ring full: the ring refuses packets, and it carries 2 or more tunnels',
         'Step 2: move one tunnel to a free group, with enough cores for its rate (15 Mpps a core)'],
        ['Ring full with a single tunnel', 'Step 3: switch the group to RSS, if RSS should carry 1.2x more; check '
         'after 1 s and undo if it did not help'],
        ['Quiet for 1 s after an overload or a move', 'Realign the ring (back to SN order)'],
    ], size=16)
    s.text(0.6, 4.4, 12.1, 0.8, ['A decision needs 2 busy windows in a row (1 if packets are lost). After adding '
                                 'cores a group waits 0.5 s, after a move or a switch 1 s.'], size=16)
    s.text(0.6, 5.25, 12.1, 0.45, [('Not in the controller yet', dict(bold=True))], size=17)
    s.text(0.6, 5.7, 12.1, 1.1, [
        'Only growth: it never removes cores, moves a tunnel back, or leaves RSS when the load falls.',
        'It reacts to load; it cannot anticipate it. Starting on 1 core a group is slow (0.6 s to reach 4 cores).'],
        size=16, bullets=True)

    # the mailbox
    s = S('How the main core talks to a worker: a mailbox', source='Finding 51; src/elastic.hpp, '
          'src/elastic.cpp (elastic_loop)', notes=(
        'ElMailbox (src/elastic.hpp): two 64-bit words on cache lines of their own, cmd (written only by the main '
        'lcore) and ack (written only by the worker). A command word is [sequence:40][op:8][lane:16]; the sequence '
        'makes every word new, so "cmd != last seen" is the worker\'s test. One command in flight per worker; the '
        'worker acknowledges by storing the same word into ack (release / acquire ordering, so the old owner\'s '
        'last write to the lane comes before the new owner\'s first read). Ops: ACQUIRE, RELEASE, ARM, SET_OFF, '
        'NAT, RELEARN, MARK. A loop pass of elastic_loop: load cmd, act if new, then the next lane in turn: '
        'rte_eth_rx_burst up to --rx-burst (32), process, send. Finding 51: 264 hand-overs under load, 1.2-2.2 us '
        'each (p50), nothing lost or reordered; the elastic loop costs at most 2.6 cycles a packet.'))
    for y, lab in ((1.45, 'Main core'), (2.55, 'Worker A\n(gives up lane 2)'), (3.65, 'Worker B\n(takes lane 2)')):
        s.box(0.6, y, 12.1, 0.95, '', fill='F7F7F7', line='E6E6E6', round_=False)
        s.text(0.7, y + 0.1, 2.1, 0.8, [lab], size=14, bold=True, anchor='m')
    s.box(2.9, 1.57, 2.3, 0.72, '1. write "release lane 2" into A\'s mailbox', fill=GREY, size=12)
    s.box(4.6, 2.67, 2.6, 0.72, '2. next loop pass: send what lane 2 holds, drop it, answer', fill=LANE[0],
          size=12)
    s.box(6.6, 1.57, 2.3, 0.72, '3. answer seen: write "take lane 2" into B\'s mailbox', fill=GREY, size=12)
    s.box(8.3, 3.77, 2.6, 0.72, '4. next loop pass: add lane 2 to its lanes, answer', fill=LANE[2], size=12)
    s.box(10.6, 1.57, 2.0, 0.72, '5. answer seen: done (1-12 us)', fill=GREY, size=12)
    s.arrow(5.0, 2.29, 5.3, 2.67)
    s.arrow(6.9, 2.67, 7.1, 2.29)
    s.arrow(8.7, 2.29, 9.0, 3.77)
    s.arrow(10.6, 3.77, 10.9, 2.29)
    s.text(2.9, 3.8, 5.3, 0.65, ['Between 2 and 4 nobody reads lane 2: its packets wait in its receive queue, so '
                                 'nothing is lost or reordered.'], size=12, color=MUTED)
    s.text(0.6, 4.68, 12.1, 2.17, [
        'Each worker has one mailbox: a command word only the main core writes, and an answer word only the worker '
        'writes. One command at a time.',
        'A loop pass is one turn of the worker\'s loop: read the command word, then take up to 32 packets from its '
        'next lane, process and send them. A command waits at most one pass.',
        'The same mailbox carries the other commands: realign a ring, prepare a new ring before a move, watch the '
        'ring a tunnel left.',
        'Cost on the packet path: one memory read per pass, no locks.'], size=15, bullets=True, after=4)

    # 9 core addition
    s = S('Step 1: adding cores', source='Findings 51, 58, 59, 60 (figure: finding 60, mu_sq 2x4, run 1)', notes=(
        'A lane is handed between cores with RELEASE then ACQUIRE through a mailbox word the main lcore writes: '
        '1.2-2.2 us in finding 51 (264 hand-overs), 4-12 us under changing traffic (finding 58). The policy '
        '(--el-policy) looks every 100 ms at packets per RX burst, full bursts and RX loss. Finding 59, mu_sq, a '
        'core joins an overloaded group: 0.39 and 1.37 M lost with the policy, 46.0 M with the steps scripted '
        'seconds late. Finding 60: cores leave a loaded group in 3.3-6.4 us with nothing lost or reordered.'))
    s.pic(os.path.join(FIG, 'core-addition.png'), 0.5, 1.4, 7.7)
    s.text(0.6, 5.45, 7.6, 1.3, ['At 3 s flow A jumps from 10 to 28 Mpps. The controller adds a second core at once and '
                                 'two more 0.5 s later; after that nothing is lost.'], size=15, color=MUTED)
    s.text(8.45, 1.45, 4.3, 5.3, [
        'A lane moves from one core to another in 1-12 us; nothing is lost or reordered.',
        'The controller adds a core 0.1-0.3 s after the load rises.',
        'Group overloaded: 0.4-1.4 million packets lost with the controller, 46 million when the step comes seconds '
        'late.',
        'Cores can also leave under load (3-6 us, nothing lost); for now only by script.'], size=17, bullets=True)

    # 10 migration
    s = S('Step 2: moving a tunnel to another group', source='Findings 50, 52, 58, 60 (figure: finding 60, run 1)',
          notes=('The NIC re-points the flow\'s bucket (2-3 us, finding 50; 4.4-6.4 us NIC update in finding 60). '
                 'The new ring is armed first, so its lanes are in SN order from the first slot (24 of 24 moves, '
                 'finding 52). The old ring drains in 40-102 us at 20 Mpps, 523-540 us when overloaded. A ring two '
                 'SAs share places by fill count (21 % out of order, 70 % overloaded); the align step brings it back '
                 'to 0. Finding 60 adds: a flow moving back into a fed ring and a move into a loaded ring, 0 lost, '
                 '0 reordered.'))
    s.pic(os.path.join(FIG, 'migration.png'), 0.5, 1.4, 7.7)
    s.text(0.6, 5.45, 7.6, 1.3, ['At 3 s flow B joins flow A on ring 0. At 6-7 s group 1 is turned on and B moves '
                                 'there; each ring then carries one flow. At 11 s both flows go to 30 Mpps.'],
           size=15, color=MUTED)
    s.text(8.45, 1.45, 4.3, 5.3, [
        'The controller moves a tunnel when its ring is full and carries 2 or more tunnels (the figure: a '
        'scripted move).',
        'The NIC points the tunnel\'s bucket at another group in a few us; the new ring is in order from its first '
        'packet (24 of 24 moves).',
        'Nothing is lost; the old ring empties in 40-100 us and is then realigned (25-75 % out of order back to '
        '0).'], size=16, bullets=True)

    # 11 RSS fallback
    s = S('Step 3: falling back to RSS and back', source='Findings 57, 58, 60 (figure: finding 60, run 1, fast gate)',
          notes=('One SA carrying 256 connections at 55 Mpps; its ring forwards 43.3-44.4. In RSS mode the NIC '
                 'spreads the connections over the group\'s own queues: all 55. The gate update takes 4-7 us in the '
                 'NIC. Fast gate: the cores take their own queues before the gate turns: 0 lost, about 15,000 '
                 'reordered once. Strict gate: after the ring reports its drain: 0 reordered, about 16,000 lost once. '
                 'Back to the ring: 0 lost, 0 reordered. The policy switched in 0.1-0.3 s (finding 59).'))
    s.pic(os.path.join(FIG, 'rss-fallback.png'), 0.5, 1.4, 7.7)
    s.text(0.6, 5.45, 7.6, 1.3, ['At 3 s flow A rises to 55 Mpps; its ring carries only about 44 and the rest is '
                                 'lost. At 5 s the group switches to RSS, which carries all 55. At 11 s it goes '
                                 'back to the ring.'], size=15, color=MUTED)
    s.text(8.45, 1.45, 4.3, 5.3, [
        'When one tunnel needs more than its ring can carry (here 55 vs 44 Mpps), the controller switches the '
        'group to RSS in 0.1-0.3 s (the figure: a scripted switch).',
        'RSS spreads the tunnel\'s connections over the cores; it needs many connections inside the tunnel.',
        'The switch takes 4-7 us in the NIC. Fast gate: nothing lost, ~15,000 packets reordered once. Strict gate: '
        'order kept, ~16,000 lost once.',
        'Back to the ring: nothing lost or reordered; for now only by script.'], size=16, bullets=True)

    # what was tested how
    s = S('What was tested, and how', source='Findings 51, 52, 57-60, 62', notes=(
        'Scripted = the step is taken at a fixed time by --reconf. Decided by the controller = --el-policy took the '
        'step itself. Finding 62 used the controller in every elastic run (about 595 runs, 574 core steps, every '
        'group starting on 1 core). Moving a tunnel into a loaded ring and back, cores leaving, and leaving RSS are '
        'scripted only: the controller only grows.'))
    s.table(0.6, 1.45, [4.7, 3.4, 4.0], [
        ['Step', 'Scripted', 'Decided by the controller'],
        ['Add cores', 'findings 51, 58, 60', 'findings 59, 60, and all runs of 62'],
        ['Move a tunnel to a free group', 'findings 52, 58, 60', 'findings 59, 60'],
        ['Fall back to RSS', 'findings 57, 58, 60', 'findings 59, 60'],
        ['Realign a ring after overload or a move', 'findings 52, 58', 'findings 59, 60'],
        ['No decision when nothing is wrong', '-', 'findings 59, 60'],
        ['Remove cores under load', 'finding 60', 'not in the controller yet'],
        ['Move a tunnel back, or into a loaded ring', 'finding 60', 'not in the controller yet'],
        ['Leave RSS when the load falls', 'findings 57, 58', 'not in the controller yet'],
    ], size=15)
    s.text(0.6, 6.15, 12.1, 0.65, ['The steps were built and tested first by script (findings 51-58); the '
                                   'controller came next (finding 59) and has run since.'], size=15, color=MUTED)

    # 12 all together
    s = S('All steps together: 5 runs of every scenario', source='Finding 60 (M12), 130 runs', notes=(
        'Scenarios of findings 58 (scripted) and 59 (policy), 5 runs each, plus cl (cores leave), back (a flow '
        'returns, its group goes off) and mload (a move into a loaded ring). sw-sq misses: cj 0 of 5 because '
        'sw-sq cores carry less than the planned rates; 3 isolated misses each met on the rerun. Times are medians '
        'of the 5 runs.'))
    s.table(0.6, 1.45, [5.1, 3.5, 3.5], [
        ['', 'mu_sq (2 groups x 4 lanes)', 'sw-sq (2 groups x 4 lanes)'],
        ['Runs that met their criteria', '65 of 65', '57 of 65'],
        ['Cores leave under load (4 > 2 > 1)', '4 us; 0 lost, 0 reordered', '4-5 us; the same'],
        ['A flow moves back into a ring in use', '0 lost, 0 reordered', 'the same'],
        ['A flow moves into a loaded ring', '0 lost, 0 reordered', 'the same'],
        ['Switch to RSS, fast gate', '0 lost, ~15,000 reordered', 'the same'],
        ['Switch to RSS, strict gate', '~16,000 lost, 0 reordered', 'the same'],
        ['Controller: right decisions, none when calm', '25 of 25', '25 of 25'],
    ], size=16)
    s.text(0.6, 5.95, 12.1, 0.8, ['sw-sq missed its core-join runs: its cores carry less than the test rates.'],
           size=16, color=MUTED)

    # 13 mu_sq vs sw-sq
    s = S('mu_sq compared with sw-sq', source='Findings 51, 60, 62', notes=(
        'Finding 62 (16 cores, 4 groups x 4 lanes, elastic): equal maxima everywhere; at 128 B sw-sq\'s busiest '
        'core is 6-12 points busier at the same maximum (2 flows, NAT: 88 against 77 %). Finding 51: one core on a '
        '4-lane ring 20 (mu_sq) and 16 (stride) Mpps in order, two cores 40 and 36. RTT: finding 62, 1024 B, 4 '
        'flows, p50 115 against 62 us; mu_sq rings the doorbell once per 128 packets (--db-wqes 128), which '
        'finding 18 already showed is a latency tax.'))
    s.table(0.6, 1.45, [5.6, 3.25, 3.25], [
        ['', 'mu_sq', 'sw-sq'],
        ['Maximum, 16 cores (2 or 4 heavy flows)', 'equal (64-70 Mpps)', 'equal (64-70 Mpps)'],
        ['One core on a 4-lane ring, in order', '20 Mpps', '16 Mpps'],
        ['Two cores on a 4-lane ring, in order', '40 Mpps', '36 Mpps'],
        ['Busiest core at the same maximum', '77 %', '88 %'],
        ['Elastic runs that met their criteria', '65 of 65', '57 of 65'],
        ['Latency at 1024 B (median)', '115 us', '62 us'],
    ], size=16)
    s.text(0.6, 5.3, 12.1, 1.5, [
        'Same throughput; mu_sq needs fewer CPU cycles per packet.',
        'sw-sq has lower latency with our current mu_sq setting (one doorbell per 128 packets).'], size=17,
        bullets=True)

    # 14 vs RSS, 8 cores, 2 heavy flows: the lossless maxima
    s = S('Compared with RSS: 8 cores, 2 heavy flows', source='Finding 61 (8 cores, H mix); 62 (16 cores)', notes=(
        'Finding 61, 8 cores, 2 heavy flows (2 SAs, 1 connection each), maximum without loss under the steady rule: '
        'mu_sq 2x4 68 / 68 / 68, sw-sq 2x4 72 / 68 / 68, RSS 8 64 / 35 / 52 (no work / NAT / LB); with bimodal '
        '0/10 us, exponential 1 us and 1 us fixed work: mu_sq 12 / 7.5 / 7.25, sw-sq 12.5 / 7.5 / 7.25, RSS 3.38 / '
        '1.95 / 1.85. RSS 8 receives on 2 of its 8 cores (one per flow). Many connections (2 SAs x 256): RSS equal '
        'or better (13 / 7.5 / 7.25 against mu_sq 12 / 7.5 / 7.25 with us work; without work RSS was limited by the '
        'generator at 64-68). Finding 62, 16 cores: rings 64 in order against RSS 16 at 36 (NAT) / 52 (LB), on 10 '
        'cores.'))
    s.chart(0.6, 1.4, 6.7, 3.75, ['no work', 'NAT', 'LB'],
            [('mu_sq 2x4', [68, 68, 68], MU), ('sw-sq 2x4', [72, 68, 68], SW), ('RSS (8 cores)', [64, 35, 52], RSS)],
            title='Light work: max Mpps without loss', number='General', vmax=80)
    s.chart(7.5, 1.4, 5.2, 3.75, ['0 or 10 us', '1 us avg.', '1 us'],
            [('mu_sq 2x4', [12, 7.5, 7.25], MU), ('sw-sq 2x4', [12.5, 7.5, 7.25], SW),
             ('RSS (8 cores)', [3.38, 1.95, 1.85], RSS)],
            title='About 1 us of work: max Mpps without loss', number='General', vmax=14)
    s.text(0.6, 5.3, 12.1, 1.55, [
        'RSS gives each flow one core, so only 2 of its 8 cores work. The rings spread each flow over 4 cores.',
        'Light work: the rings carry 68-72 Mpps, RSS 35-64. About 1 us of work: 7-12.5 against 2-3.4, 3.5-3.9 '
        'times more.',
        'mu_sq and sw-sq are within one step of each other. With many connections in the tunnels, RSS is as good '
        'or better.'], size=15, bullets=True, after=4)

    # 15 per flow: MUSQ 2x4 / SWSQ 2x4 against RSS 2, 1 and 2 heavy flows (finding 65, the elastic build)
    s = S('Per flow: mu_sq 2x4 and sw-sq 2x4 vs RSS 2', source='Finding 65 (elastic build, '
          '2026-11-27); 63 (4 flows)', notes=(
        'Finding 65: mu_sq 2x4 and sw-sq 2x4 (each flow gets one group of 4 lanes = 4 cores) against RSS 2 (each flow '
        'one core), 128 B, one connection a flow, NAT and LB, the elastic build with every group on 4 cores from the '
        'start. Maxima without loss: 1 flow NAT 44 / 40 / 17, 1 flow LB 42 / 42 / 25, 2 flows NAT 72 / 72 / 36, 2 '
        'flows LB 72 / 72 / 52 (mu_sq / sw-sq / RSS 2); per flow = max / flows. One ring stops on TX at 44-46, two at '
        '76; sw-sq\'s cores fill first with one flow through NAT (99 % busy at 40). RSS 2 through LB with one flow: '
        '25, possibly 26 (the deadline cut the second run at 26). No reorders at or below any maximum. Findings 38-43 '
        '(the older build) agree within a step. 4 flows (finding 63): mu_sq 4x4 68 against RSS 4 72 / >= 76.'))
    s.chart(0.6, 1.4, 7.6, 5.35, ['1 flow, NAT', '1 flow, LB', '2 flows, NAT', '2 flows, LB'],
            [('mu_sq 2x4', [44, 42, 36, 36], MU), ('sw-sq 2x4', [40, 42, 36, 36], SW),
             ('RSS 2 (1 core a flow)', [17, 25, 18, 26], RSS)],
            title='Mpps per flow, no loss', number='General', vmax=50)
    s.text(8.45, 1.45, 4.3, 5.3, [
        'Per flow = what one flow can get: the rings give it a group of 4 cores, RSS one core.',
        'One heavy flow: 44 Mpps on mu_sq against 17 on an RSS core with NAT (2.6x), 42 against 25 with LB (1.7x).',
        'Two flows: 2.0x with NAT, 1.4x with LB; two rings share about 72-76 Mpps of sending.',
        'sw-sq equals mu_sq, except one flow with NAT (40), where its cores fill first.',
        '4 flows (mu_sq 4x4 vs RSS 4): 17 against 18-19 a flow, a NIC limit (next slide).'], size=15, bullets=True,
        after=5)

    # 16 the strip ceiling
    s = S('Why 4 flows lose: the NIC\'s ESP strip', source='Finding 64', notes=(
        '4 groups x 4 lanes, 4 SAs, 128 B (162 B ESP), no NF. mac: finding 63\'s setup; nosn: --esp-decap nic '
        'without the SN copy into the MAC; keep: --esp-decap keep (decrypt, no strip); none: no decryption; rssi4: '
        'esp_rss on 4 cores with LB, the same decrypt / syndrome / decap pipes. mac and nosn stop on NIC receive '
        'buffer discards (forward 69.0-69.4); keep and none on TX refusals at 88 (85.4-85.8 forwarded); rssi4 on '
        'its cores (97 % busy) and the generator. Which part of the steering after the strip costs is open.'))
    s.chart(0.6, 1.4, 7.4, 5.35, ['our setup', 'no SN copy', 'no strip', 'no decryption', 'RSS, same strip'],
            [('Max Mpps without loss', [68, 68, 86, 86, 90], MU)], title='4 rings, 4 tunnels: max Mpps without loss',
            vmax=100, point_colors=[MU, MU, '7FA7F0', '7FA7F0', RSS], legend=False)
    s.text(8.3, 1.45, 4.4, 5.3, [
        '4 rings stop at 69 Mpps with drops in the NIC; the cores are only 41-50 % busy.',
        'Without the strip the same rings carry 86 (then their send side is the limit).',
        'RSS through the same strip carries 90: the strip is slow only together with mu_sq\'s steering.',
        'Ways out: the cores strip ESP (43-45 cycles a packet), or change the NIC pipeline.'], size=16, bullets=True)

    # 17 limits
    s = S('Limits and open problems', source='Findings 52, 61-64', notes=(
        'Trace: findings 61 (2 SAs: 11 % at 28 Mpps sw-sq, 13 % at 32, 25 % at 64 mu_sq) and 62 (4 SAs: 9.9 % at '
        '32 down to 0.001 % at 2 Mpps); the drops are spread evenly over the lanes with each SA in one group; the '
        'cause is open (M7 in docs/action-items.md). Shared ring: finding 52.'))
    s.table(0.6, 1.45, [2.9, 5.0, 4.2], [
        ['Problem', 'What we know', 'Next step'],
        ['Real traffic (MAWI trace)', 'The rings drop packets as late at every rate: 0.001 % at 2 Mpps, 10-25 % at '
         '28-64 Mpps', 'Find the cause: record the order in which each lane receives'],
        ['4 heavy flows', 'The NIC strip + steering caps 4 rings at 69 Mpps', 'Test the cores stripping ESP; or '
         'change the NIC pipeline'],
        ['Start-up', 'Starting on 1 core loses up to 24 M packets a run', 'Jump straight to the needed cores'],
        ['Two tunnels on one ring', '21 % out of order (70 % when overloaded)', 'Keep one tunnel per ring; move '
         'flows apart'],
        ['Per core', 'RSS is always ahead per core', 'Present mu_sq per flow, for flows that need more than a core'],
    ], size=15)

    # 18 next
    s = S('Next steps', source='docs/action-items.md', notes=(
        'M4 = the scaling and baseline sweep, M7 = real traffic, in docs/action-items.md. The NIC pipeline change '
        '(steer before the strip) is work in prom-dpdk\'s pipelines SDK.'))
    s.table(0.6, 1.45, [5.0, 2.2, 4.9], [
        ['Step', 'Effort', 'What it answers'],
        ['The cores strip ESP, 4 groups (--esp-decap app)', '20 min test', 'Does mu_sq beat RSS per flow with 4 '
         'flows? (expected about 21.5 vs 18 Mpps with NAT)'],
        ['Sweet-spot sweep: 1-16 cores, few vs many flows, 0-1 us work', '1-2 nights', 'Exactly where mu_sq wins'],
        ['Cause of the late drops on real traffic', '1 night', 'Can the rings carry real traffic without loss?'],
        ['Faster start (jump to the needed cores)', 'code + 1 test', 'Removes the start-up loss'],
        ['NIC pipeline: steer before the strip', 'SDK work', 'Lifts the 69 Mpps limit for 3-4 busy rings'],
        ['Paper', 'NSDI \'28 (spring)', ''],
    ], size=15)


# ── text measuring (DejaVu, scaled to Calibri's narrower widths; conservative) ────────────────────────────────

FONTS = '/usr/share/matplotlib/mpl-data/fonts/ttf/'
_fc = {}


def font(pt, bold):
    k = (round(pt * 10), bold)
    if k not in _fc:
        _fc[k] = ImageFont.truetype(FONTS + ('DejaVuSans-Bold.ttf' if bold else 'DejaVuSans.ttf'), k[0])
    return _fc[k]


def width_in(txt, pt, bold):
    return font(pt, bold).getlength(txt) / 10 / 72 * 0.9


def wrap(txt, pt, bold, w):
    lines = []
    for raw in txt.split('\n'):
        cur = ''
        for word in raw.split(' '):
            cand = (cur + ' ' + word).strip()
            if width_in(cand, pt, bold) <= w or not cur:
                cur = cand
            else:
                lines.append(cur)
                cur = word
        lines.append(cur)
    return lines


def para_list(e):
    out = []
    for p in e['paras']:
        if isinstance(p, tuple):
            out.append((p[0], dict(p[1])))
        else:
            out.append((p, {}))
    return out


def text_height(e, ml=0.1, mr=0.1):
    hgt = 0.1
    for t, o in para_list(e):
        pt = o.get('size', e['size'])
        ind = 0.3 * (o.get('level', 0) + (1 if e['bullets'] or o.get('level') else 0))
        n = len(wrap(t, pt, o.get('bold', e['bold']), e['w'] - ml - mr - ind))
        hgt += n * pt * 1.2 / 72 + e['after'] / 72
    return hgt


# ── the pptx backend ──────────────────────────────────────────────────────────────────────────────────────────

def write_pptx():
    from lxml import etree
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.dml.color import RGBColor
    from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION
    from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.oxml.ns import qn
    from pptx.util import Emu, Inches, Pt

    ALIGN = {'l': PP_ALIGN.LEFT, 'c': PP_ALIGN.CENTER, 'r': PP_ALIGN.RIGHT}
    ANCH = {'t': MSO_ANCHOR.TOP, 'm': MSO_ANCHOR.MIDDLE, 'b': MSO_ANCHOR.BOTTOM}
    rgb = RGBColor.from_string

    def bullet(p, level):
        pPr = p._p.get_or_add_pPr()
        ind = Emu(Inches(0.3 * (level + 1)))
        pPr.set('marL', str(int(ind)))
        pPr.set('indent', str(-int(Emu(Inches(0.28)))))
        bf = etree.SubElement(pPr, qn('a:buFont'))
        bf.set('typeface', 'Arial')
        bc = etree.SubElement(pPr, qn('a:buChar'))
        bc.set('char', '•' if level == 0 else '–')

    def fill_tf(tf, paras, size, color, bold, bullets, align, after, anchor, margins=(0.1, 0.1, 0.05, 0.05)):
        tf.word_wrap = True
        tf.margin_left, tf.margin_right, tf.margin_top, tf.margin_bottom = (Inches(m) for m in margins)
        tf.vertical_anchor = ANCH[anchor]
        first = True
        for t, o in paras:
            p = tf.paragraphs[0] if first else tf.add_paragraph()
            first = False
            p.alignment = ALIGN[o.get('align', align)]
            p.space_after = Pt(after)
            lvl = o.get('level', 0)
            if bullets or 'level' in o:
                bullet(p, lvl)
            r = p.add_run()
            r.text = t
            r.font.size = Pt(o.get('size', size))
            r.font.bold = o.get('bold', bold)
            r.font.color.rgb = rgb(o.get('color', color))
            r.font.name = 'Calibri'

    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(W), Inches(H)
    for n, s in enumerate(SLIDES, 1):
        slide = prs.slides.add_slide(prs.slide_layouts[5])          # "Title Only"
        t = slide.shapes.title
        if s.kind == 'title':
            t.left, t.top, t.width, t.height = Inches(0.9), Inches(2.3), Inches(11.5), Inches(1.15)
            tsize = 40
        else:
            t.left, t.top, t.width, t.height = (Inches(v) for v in standard(s)['title'])
            tsize = 30
        fill_tf(t.text_frame, [(s.title, {})], tsize, INK, True, False, 'l', 0, 'm', (0.05, 0.05, 0.02, 0.02))
        for e in s.el:
            k = e['k']
            if k == 'text':
                tb = slide.shapes.add_textbox(Inches(e['x']), Inches(e['y']), Inches(e['w']), Inches(e['h']))
                if e['name']:
                    tb.name = e['name']
                fill_tf(tb.text_frame, para_list(e), e['size'], e['color'], e['bold'], e['bullets'], e['align'],
                        e['after'], e['anchor'])
            elif k == 'box':
                sh = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE if e['round_'] else MSO_SHAPE.RECTANGLE,
                                            Inches(e['x']), Inches(e['y']), Inches(e['w']), Inches(e['h']))
                if e['round_']:
                    sh.adjustments[0] = 0.12
                sh.fill.solid()
                sh.fill.fore_color.rgb = rgb(e['fill'])
                sh.line.color.rgb = rgb(e['line'])
                sh.line.width = Pt(1.25)
                if e['dash']:
                    from pptx.enum.dml import MSO_LINE
                    sh.line.dash_style = MSO_LINE.DASH
                sh.shadow.inherit = False
                fill_tf(sh.text_frame, [(e['label'], {})], e['size'], e['color'], e['bold'], False, e['align'], 0,
                        e['anchor'], (0.04, 0.04, 0.02, 0.02))
            elif k == 'arrow':
                c = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(e['x1']), Inches(e['y1']),
                                               Inches(e['x2']), Inches(e['y2']))
                c.line.width = Pt(e['width'])
                c.line.color.rgb = rgb(e['color'])
                ln = c.line._get_or_add_ln()
                te = etree.SubElement(ln, qn('a:tailEnd'))
                te.set('type', 'triangle')
                te.set('w', 'med')
                te.set('len', 'med')
            elif k == 'pic':
                slide.shapes.add_picture(e['path'], Inches(e['x']), Inches(e['y']), width=Inches(e['w']))
            elif k == 'table':
                rows, cols = e['rows'], e['cols']
                gf = slide.shapes.add_table(len(rows), len(cols), Inches(e['x']), Inches(e['y']),
                                            Inches(sum(cols)), Inches(0.5 * len(rows)))
                if e['name']:
                    gf.name = e['name']
                tbl = gf.table
                tblPr = tbl._tbl.tblPr
                sid = tblPr.find(qn('a:tableStyleId'))
                sid.text = '{5940675A-B579-460E-94D1-54222C63F5DA}'      # "No Style, Table Grid": plain lines
                tblPr.set('bandRow', '0')
                tblPr.set('firstRow', '1' if e['header'] else '0')
                for i, cw in enumerate(cols):
                    tbl.columns[i].width = Inches(cw)
                for r, row in enumerate(rows):
                    tbl.rows[r].height = Inches(0.45)
                    for c, val in enumerate(row):
                        cell = tbl.cell(r, c)
                        head = e['header'] and r == 0
                        cell.fill.solid()
                        cell.fill.fore_color.rgb = rgb(LIGHT if head else 'FFFFFF')
                        fill_tf(cell.text_frame, [(str(val), {})], e['size'], INK,
                                head or (e['bold_first_col'] and c == 0), False, 'l', 0, 'm',
                                (0.08, 0.08, 0.04, 0.04))
            elif k == 'chart':
                cd = CategoryChartData()
                cd.categories = e['cats']
                for name, vals, _col in e['series']:
                    cd.add_series(name, vals)
                gf = slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(e['x']), Inches(e['y']),
                                            Inches(e['w']), Inches(e['h']), cd)
                ch = gf.chart
                ch.font.size = Pt(14)
                ch.font.name = 'Calibri'
                ch.has_title = bool(e['title'])
                if e['title']:
                    ch.chart_title.text_frame.text = e['title']
                    ch.chart_title.text_frame.paragraphs[0].runs[0].font.size = Pt(16)
                    ch.chart_title.text_frame.paragraphs[0].runs[0].font.bold = False
                ch.has_legend = e['legend'] and len(e['series']) > 1
                if ch.has_legend:
                    ch.legend.position = XL_LEGEND_POSITION.BOTTOM
                    ch.legend.include_in_layout = False
                    ch.legend.font.size = Pt(14)
                plot = ch.plots[0]
                plot.gap_width = 40 if len(e['series']) > 2 else 60
                plot.overlap = 0 if len(e['series']) > 1 else 0
                plot.has_data_labels = True
                dl = plot.data_labels
                dl.number_format = e['number']
                dl.number_format_is_linked = False
                dl.position = XL_LABEL_POSITION.OUTSIDE_END
                dl.font.size = Pt(12 if len(e['series']) > 2 else 14)
                for i, (_n, _v, col) in enumerate(e['series']):
                    ser = plot.series[i]
                    ser.format.fill.solid()
                    ser.format.fill.fore_color.rgb = rgb(col)
                    if e['point_colors'] and i == 0:
                        for j, pc in enumerate(e['point_colors']):
                            pt_ = ser.points[j]
                            pt_.format.fill.solid()
                            pt_.format.fill.fore_color.rgb = rgb(pc)
                va = ch.value_axis
                va.has_major_gridlines = True
                va.major_gridlines.format.line.color.rgb = rgb('E3E3E3')
                va.format.line.fill.background()
                va.tick_labels.font.size = Pt(13)
                va.tick_labels.font.color.rgb = rgb(MUTED)
                if e['vmax']:
                    va.maximum_scale = e['vmax']
                va.minimum_scale = 0
                ca = ch.category_axis
                ca.tick_labels.font.size = Pt(13)
                ca.format.line.color.rgb = rgb(LINE)
        if s.source:
            tb = slide.shapes.add_textbox(*(Inches(v) for v in standard(s)['source']))
            fill_tf(tb.text_frame, [('Source: ' + s.source, {})], 11, MUTED, False, False, 'l', 0, 'm')
        if s.notes:
            slide.notes_slide.notes_text_frame.text = s.notes
    prs.save(OUT)
    print('wrote', OUT)


# ── the preview backend (matplotlib), with fit and overlap checks ─────────────────────────────────────────────

def preview():
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.image as mpimg
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Rectangle

    os.makedirs(PREV, exist_ok=True)
    warn = []
    hexc = lambda h: '#' + h  # noqa: E731
    fp = matplotlib.font_manager.FontProperties

    def draw_text(ax, e, ml=0.1, mt=0.05):
        paras = para_list(e)
        need = text_height(e, ml, ml)
        y = e['y'] + mt
        if e['anchor'] == 'm':
            y = e['y'] + (e['h'] - need) / 2 + 0.05
        for t, o in paras:
            pt = o.get('size', e['size'])
            lvl = o.get('level', 0)
            ind = 0.3 * (lvl + (1 if e['bullets'] or 'level' in o else 0))
            lines = wrap(t, pt, o.get('bold', e['bold']), e['w'] - 2 * ml - ind)
            for i, ln in enumerate(lines):
                xx = e['x'] + ml + ind
                if (e['bullets'] or 'level' in o) and i == 0:
                    ax.text(xx - 0.25, y, '•' if lvl == 0 else '–', fontsize=pt, va='top', color=hexc(e['color']))
                al = o.get('align', e['align'])
                if al == 'c':
                    xx = e['x'] + e['w'] / 2
                ax.text(xx, y, ln, fontsize=pt * 0.9, va='top', ha='center' if al == 'c' else 'left',
                        color=hexc(o.get('color', e['color'])), fontweight='bold' if o.get('bold', e['bold']) else
                        'normal')
                y += pt * 1.2 / 72
            y += e['after'] / 72
        return need

    for n, s in enumerate(SLIDES, 1):
        fig = plt.figure(figsize=(W, H), dpi=80)
        ax = fig.add_axes([0, 0, 1, 1])
        ax.set_xlim(0, W)
        ax.set_ylim(H, 0)
        ax.axis('off')
        ax.add_patch(Rectangle((0, 0), W, H, fc='white', ec='#999999'))
        tb = (0.9, 2.3, 11.5, 1.15) if s.kind == 'title' else standard(s)['title']
        tsize = 40 if s.kind == 'title' else 30
        te = dict(x=tb[0], y=tb[1], w=tb[2], h=tb[3], paras=[s.title], size=tsize, color=INK, bold=True,
                  bullets=False, align='l', after=0, anchor='m')
        if text_height(te, 0.05, 0.05) > tb[3] + 0.05:
            warn.append(f'slide {n}: title wraps')
        draw_text(ax, te, 0.05)
        boxes = []
        for e in s.el:
            k = e['k']
            if k == 'text':
                need = draw_text(ax, e)
                if need > e['h'] + 0.02:
                    warn.append(f'slide {n}: text overflows by {need - e["h"]:.2f} in: {str(e["paras"][0])[:50]}')
                boxes.append((e['x'], e['y'], e['w'], max(need, 0.3), 'text'))
            elif k == 'box':
                ax.add_patch(FancyBboxPatch((e['x'], e['y']), e['w'], e['h'],
                                            boxstyle='round,pad=0,rounding_size=0.08' if e['round_'] else 'square,pad=0',
                                            fc=hexc(e['fill']), ec=hexc(e['line']), lw=1.2,
                                            ls='--' if e['dash'] else '-'))
                lines = sum((wrap(t, e['size'], e['bold'], e['w'] - 0.08) for t in [e['label']]), [])
                need = len(lines) * e['size'] * 1.2 / 72 + 0.04
                if e['label'] and need > e['h'] + 0.02:
                    warn.append(f'slide {n}: box text overflows: {e["label"][:30]!r}')
                y0 = e['y'] + (e['h'] - need) / 2 + 0.02
                for i, ln in enumerate(lines):
                    ax.text(e['x'] + e['w'] / 2, y0 + i * e['size'] * 1.2 / 72, ln, fontsize=e['size'] * 0.9,
                            ha='center', va='top', color=hexc(e['color']))
            elif k == 'arrow':
                ax.add_patch(FancyArrowPatch((e['x1'], e['y1']), (e['x2'], e['y2']), arrowstyle='-|>',
                                             mutation_scale=14, color=hexc(e['color']), lw=e['width'] * 0.8))
            elif k == 'pic':
                img = mpimg.imread(e['path'])
                ax.imshow(img, extent=(e['x'], e['x'] + e['w'], e['y'] + e['h'], e['y']), zorder=2)
                ax.set_xlim(0, W)
                ax.set_ylim(H, 0)
                boxes.append((e['x'], e['y'], e['w'], e['h'], 'pic'))
                if e['y'] + e['h'] > BODY_BOTTOM + 0.05:
                    warn.append(f'slide {n}: picture reaches {e["y"] + e["h"]:.2f} in')
            elif k == 'table':
                y = e['y']
                for r, row in enumerate(e['rows']):
                    hs = []
                    for c, val in enumerate(row):
                        bold = (e['header'] and r == 0) or (e['bold_first_col'] and c == 0)
                        hs.append(len(wrap(str(val), e['size'], bold, e['cols'][c] - 0.16)) * e['size'] * 1.2 / 72
                                  + 0.1)
                    rh = max(0.45, max(hs))
                    x = e['x']
                    for c, val in enumerate(row):
                        head = e['header'] and r == 0
                        ax.add_patch(Rectangle((x, y), e['cols'][c], rh, fc='#F2F2F2' if head else 'white',
                                               ec='black', lw=0.8))
                        bold = head or (e['bold_first_col'] and c == 0)
                        lines = wrap(str(val), e['size'], bold, e['cols'][c] - 0.16)
                        y0 = y + (rh - len(lines) * e['size'] * 1.2 / 72) / 2
                        for i, ln in enumerate(lines):
                            ax.text(x + 0.08, y0 + i * e['size'] * 1.2 / 72, ln, fontsize=e['size'] * 0.9, va='top',
                                    fontweight='bold' if bold else 'normal')
                        x += e['cols'][c]
                    y += rh
                boxes.append((e['x'], e['y'], sum(e['cols']), y - e['y'], 'table'))
                if y > BODY_BOTTOM + 0.02:
                    warn.append(f'slide {n}: table reaches {y:.2f} in (limit {BODY_BOTTOM})')
                e['_bottom'] = y
            elif k == 'chart':
                ax.add_patch(Rectangle((e['x'], e['y']), e['w'], e['h'], fc='white', ec='#dddddd'))
                ax.text(e['x'] + e['w'] / 2, e['y'] + 0.15, e['title'], ha='center', va='top', fontsize=14)
                ns = len(e['series'])
                top, bot = e['y'] + 0.8, e['y'] + e['h'] - (1.0 if ns > 1 else 0.6)
                vmax = e['vmax'] or max(max(v) for _n, v, _c in e['series']) * 1.15
                gw = (e['w'] - 0.8) / len(e['cats'])
                for j, cat in enumerate(e['cats']):
                    x0 = e['x'] + 0.6 + j * gw
                    for i, (_n, vals, col) in enumerate(e['series']):
                        bw = gw * 0.62 / ns
                        bx = x0 + gw * 0.19 + i * bw
                        col = (e['point_colors'][j] if e['point_colors'] and i == 0 else col)
                        hgt = (bot - top) * vals[j] / vmax
                        ax.add_patch(Rectangle((bx, bot - hgt), bw, hgt, fc=hexc(col)))
                        lab = (f'{vals[j]:.1f}x' if 'x' in e['number'] else f'{vals[j]:.1f}' if e['number'] == '0.0' else f'{vals[j]:g}')
                        ax.text(bx + bw / 2, bot - hgt - 0.05, lab, ha='center', va='bottom', fontsize=12)
                    ax.text(x0 + gw / 2, bot + 0.08, cat, ha='center', va='top', fontsize=11)
                    if width_in(cat, 13, False) > gw:
                        warn.append(f'slide {n}: category label wider than its slot: {cat!r}')
                if ns > 1:
                    lx = e['x'] + 1.0
                    for _n, _v, col in e['series']:
                        ax.add_patch(Rectangle((lx, e['y'] + e['h'] - 0.45), 0.2, 0.2, fc=hexc(col)))
                        ax.text(lx + 0.28, e['y'] + e['h'] - 0.47, _n, fontsize=12, va='top')
                        lx += 0.4 + width_in(_n, 14, False)
                boxes.append((e['x'], e['y'], e['w'], e['h'], 'chart'))
        if s.source:
            sb = standard(s)['source']
            ax.text(sb[0] + 0.1, sb[1] + 0.18, 'Source: ' + s.source, fontsize=10, color='#6B6B6B', va='center')
        # overlaps among text boxes, pictures, tables and charts
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a, b = boxes[i], boxes[j]
                ox = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
                oy = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
                if ox > 0.05 and oy > 0.05 and not ('text' in (a[4], b[4]) and s.n_containers_ok(a, b)):
                    warn.append(f'slide {n}: {a[4]} and {b[4]} overlap ({ox:.2f} x {oy:.2f} in)')
        for b in boxes:
            if b[0] < 0.3 or b[0] + b[2] > W - 0.3:
                warn.append(f'slide {n}: {b[4]} closer than 0.3 in to a side')
        fig.savefig(os.path.join(PREV, f'slide-{n:02d}.png'))
        plt.close(fig)
    print(f'preview: {len(SLIDES)} slides in {PREV}')
    for w_ in warn:
        print('WARN', w_)
    return warn


def _containers_ok(self, a, b):
    """A text box drawn inside a diagram box is not an overlap; text over a picture or table is."""
    return False


S.n_containers_ok = _containers_ok

if __name__ == '__main__':
    build_slides()
    what = sys.argv[1:] or ['preview', 'pptx']
    if 'preview' in what:
        preview()
    if 'pptx' in what:
        write_pptx()
