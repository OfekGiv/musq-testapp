#!/usr/bin/env python3
"""Slide figure: how the NIC strips ESP and carries the SN in the destination MAC (--esp-decap nic --sn-source mac).

Writes esp-strip-scheme.png / .svg / .pdf next to this script. 16:9, every box labelled (no meaning by colour only).
Field sizes are those of the measured traffic: 128 B frames, 162 B with ESP (AES-GCM, 8 B IV, 16 B ICV, no padding).
"""
import os

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Circle  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))

C = dict(eth='#dbe4ee', ip='#b9cfe8', esp='#f6c89f', enc='#5f5f5f', plain='#bfe3c0', mac='#d9c6f2', ghost='#ffffff',
         edge='#333333', ink='#1a1a1a', muted='#777777', arrow='#6b3fa0', nic='#f3f3f0')
H = 5.2          # box height
X0 = 19.0        # first field
# (key, label, width, bytes)
FIELDS = [('dst', 'dst MAC', 9.5, 6), ('src', 'src MAC\n+ type', 7.0, 8), ('ip', 'IPv4', 7.5, 20),
          ('spi', 'SPI', 4.6, 4), ('sn', 'SN', 4.6, 4), ('iv', 'IV', 4.6, 8), ('pay', 'UDP + payload', 21.0, 94),
          ('tr', 'pad len\nnext hdr', 5.6, 2), ('icv', 'ICV', 5.6, 16)]
POS = {}
x = X0
for k, _, w, _ in FIELDS:
    POS[k] = (x, w)
    x += w
X_END = x


def box(ax, k, y, label, fc, hatch=None, tc=None, ghost=False, size=11, bold=False, at=None):
    x, w = (at, POS[k][1]) if at is not None else POS[k]
    p = FancyBboxPatch((x + 0.12, y), w - 0.24, H, boxstyle='round,pad=0,rounding_size=0.5',
                       fc=C['ghost'] if ghost else fc, ec=C['muted'] if ghost else C['edge'],
                       lw=1.0 if ghost else 1.2, ls=(0, (3, 2)) if ghost else '-', hatch=hatch)
    ax.add_patch(p)
    ax.text(x + w / 2, y + H / 2, label, ha='center', va='center', fontsize=size,
            color=C['muted'] if ghost else (tc or C['ink']), fontweight='bold' if bold else 'normal', linespacing=1.05)
    if ghost:
        for a, b in (((x + 1.0, y + 1.0), (x + w - 1.0, y + H - 1.0)), ((x + 1.0, y + H - 1.0), (x + w - 1.0, y + 1.0))):
            ax.plot([a[0], b[0]], [a[1], b[1]], color='#b5b5b5', lw=1.0)


def num(ax, x, y, n):
    ax.add_patch(Circle((x, y), 1.25, fc=C['arrow'], ec='none', zorder=5))
    ax.text(x, y, str(n), ha='center', va='center', fontsize=11, color='white', fontweight='bold', zorder=6)


def row_label(ax, y, title, sub):
    ax.text(1.0, y + H / 2 + 1.0, title, ha='left', va='center', fontsize=13, fontweight='bold', color=C['ink'])
    ax.text(1.0, y + H / 2 - 1.4, sub, ha='left', va='center', fontsize=10.5, color=C['muted'])


def size_ticks(ax, y, keys):
    for k in keys:
        x, w = POS[k]
        b = dict(FIELDS_BY[k])['bytes']
        ax.text(x + w / 2, y - 0.9, f'{b} B', ha='center', va='center', fontsize=8.5, color=C['muted'])


FIELDS_BY = {k: {'bytes': b} for k, _, _, b in FIELDS}


def arrow(ax, p0, p1, rad=0.0, color=None, lw=1.8, style='-|>'):
    ax.add_patch(FancyArrowPatch(p0, p1, connectionstyle=f'arc3,rad={rad}', arrowstyle=style, mutation_scale=16,
                                 color=color or C['arrow'], lw=lw, zorder=4))


def main():
    fig = plt.figure(figsize=(13.333, 7.5))
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 62)
    ax.axis('off')

    ax.text(1.0, 59.0, 'ESP stripped in the NIC, sequence number carried in the MAC', fontsize=18, fontweight='bold',
            color=C['ink'], va='center')
    ax.text(1.0, 55.8, '--esp-decap nic  --sn-source mac   (requester: one SA per flow, encrypted by its NIC)',
            fontsize=11, color=C['muted'], va='center', family='monospace')

    # NIC background
    ax.add_patch(FancyBboxPatch((0.4, 10.4), 99.0, 42.6, boxstyle='round,pad=0,rounding_size=1.2', fc=C['nic'],
                                ec='#cfcfc8', lw=1.0, zorder=0))
    ax.text(98.8, 51.6, 'DUT NIC', ha='right', va='center', fontsize=11, color=C['muted'], fontweight='bold')

    # row 1: on the wire
    y1 = 43.0
    row_label(ax, y1, 'Arrives', '162 B on the wire')
    box(ax, 'dst', y1, 'dst MAC\n(port)', C['eth'])
    box(ax, 'src', y1, 'src MAC\n+ type', C['eth'])
    box(ax, 'ip', y1, 'IPv4\nproto ESP', C['ip'])
    box(ax, 'spi', y1, 'SPI', C['esp'], bold=True)
    box(ax, 'sn', y1, 'SN', C['esp'], bold=True)
    box(ax, 'iv', y1, 'IV', C['esp'])
    box(ax, 'pay', y1, 'UDP + payload\n(encrypted)', C['enc'], hatch='///', tc='white')
    box(ax, 'tr', y1, 'pad len\nnext hdr', C['enc'], hatch='///', tc='white', size=9.5)
    box(ax, 'icv', y1, 'ICV', C['esp'])
    size_ticks(ax, y1, [k for k, *_ in FIELDS])

    # row 2: after the copy and the decryption
    y2 = 31.0
    row_label(ax, y2, 'Copy, decrypt', 'SN + SPI saved first')
    box(ax, 'dst', y2, 'SPI bits | SN', C['mac'], bold=True, size=10.5)
    box(ax, 'src', y2, 'src MAC\n+ type', C['eth'])
    box(ax, 'ip', y2, 'IPv4\nproto ESP', C['ip'])
    box(ax, 'spi', y2, 'SPI', C['esp'])
    box(ax, 'sn', y2, 'SN', C['esp'])
    box(ax, 'iv', y2, 'IV', C['esp'])
    box(ax, 'pay', y2, 'UDP + payload\n(plain)', C['plain'])
    box(ax, 'tr', y2, 'pad len\nnext hdr', C['plain'], size=9.5)
    box(ax, 'icv', y2, 'ICV', C['esp'])
    # (1) copy: from SPI/SN of row 1 into the dst MAC of row 2
    xs = POS['sn'][0]
    xd = POS['dst'][0] + POS['dst'][1] / 2 + 1.5
    arrow(ax, (xs, y1 - 1.7), (xd, y2 + H + 0.2))
    num(ax, 41.4, y1 - 5.2, 1)
    ax.text(43.1, y1 - 5.2, 'copy SN + 16 SPI bits into the dst MAC', fontsize=10.5, color=C['arrow'], va='center')
    # (2) decrypt
    xp = POS['pay'][0] + POS['pay'][1] / 2
    arrow(ax, (xp, y1 - 1.7), (xp, y2 + H + 0.2))
    num(ax, xp + 2.0, y1 - 3.3, 2)
    ax.text(xp + 3.7, y1 - 3.3, 'decrypt (AES-GCM)', fontsize=10.5, color=C['arrow'], va='center')

    # row 3: after the strip
    y3 = 19.0
    row_label(ax, y3, 'Strip', '128 B, the original packet')
    box(ax, 'dst', y3, 'SPI bits | SN', C['mac'], bold=True, size=10.5)
    box(ax, 'src', y3, 'src MAC\n+ type', C['eth'])
    box(ax, 'ip', y3, 'IPv4\nproto UDP', C['ip'])
    for k in ('spi', 'sn', 'iv', 'tr', 'icv'):
        box(ax, k, y3, '', None, ghost=True)
    box(ax, 'pay', y3, 'UDP + payload\n(plain)', C['plain'])
    arrow(ax, (xp, y2 - 0.2), (xp, y3 + H + 0.2))
    num(ax, xp + 2.0, y2 - 3.0, 3)
    ax.text(xp + 3.7, y2 - 3.0, 'strip ESP header, IV, trailer, ICV (34 B)', fontsize=10.5, color=C['arrow'],
            va='center')
    for k0, k1 in (('spi', 'iv'), ('tr', 'icv')):
        xa, xb = POS[k0][0], POS[k1][0] + POS[k1][1]
        ax.text((xa + xb) / 2, y3 - 0.9, 'removed', fontsize=9, color=C['muted'], ha='center', va='center',
                style='italic')

    # (4) steering, still in the NIC
    num(ax, 28.0, 13.2, 4)
    ax.text(29.8, 13.2, 'steer:  IPv4 source -> group (ring),   SN mod 4 -> lane (RX queue)', fontsize=11.5,
            color=C['ink'], va='center')

    # row 4: on the lane (the packet as the NF sees it, compact)
    y4 = 2.4
    row_label(ax, y4, 'Lane (core)', 'restores the MAC')
    box(ax, 'dst', y4, 'dst MAC\n(port)', C['eth'])
    box(ax, 'src', y4, 'src MAC\n+ type', C['eth'])
    box(ax, 'ip', y4, 'IPv4\nproto UDP', C['ip'])
    box(ax, 'pay', y4, 'UDP + payload\n(plain)', C['plain'], at=POS['spi'][0])
    xdl = POS['dst'][0] + POS['dst'][1] / 2
    arrow(ax, (xdl, y3 - 0.2), (xdl, y4 + H + 0.2), color=C['arrow'])
    xt = POS['spi'][0] + POS['pay'][1] + 2.4
    num(ax, xt, y4 + H / 2, 5)
    ax.text(xt + 1.8, y4 + H / 2 + 1.1, 'read SN + SPI -> ring slot = SN / 4', fontsize=10.5, color=C['arrow'],
            va='center')
    ax.text(xt + 1.8, y4 + H / 2 - 1.1, "write the port's MAC back -> NF (NAT, LB)", fontsize=10.5,
            color=C['arrow'], va='center')

    for ext in ('png', 'svg', 'pdf'):
        out = os.path.join(HERE, f'esp-strip-scheme.{ext}')
        fig.savefig(out, dpi=200 if ext == 'png' else None, facecolor='white')
        print('wrote', out)


if __name__ == '__main__':
    main()
