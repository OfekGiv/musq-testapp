"""order-issue.png: where an SA loses its order when its outer destination varies (2026-11-05)."""
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch

INK, SOFT, BLUE, ORANGE, AQUA, RED = '#1B2333', '#4A5568', '#2a78d6', '#eb6834', '#1baf7a', '#c0392b'
plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 11})
fig = plt.figure(figsize=(16, 11))

ax = fig.add_axes([0.02, 0.50, 0.96, 0.48]); ax.set_xlim(0, 100); ax.set_ylim(0, 50); ax.axis('off')
ax.text(0, 49.5, 'Where an SA loses its order', fontsize=15, fontweight='bold', color=INK, va='top')
ax.text(0, 46.0, 'One SA = one ESP sequence-number stream, numbered by the requester NIC in wire order. '
        'Its packets differ only in their outer destination (Zipf over 1 M addresses).', fontsize=11, color=SOFT, va='top')
def box(x, y, w, h, title, sub, fc='#F5F4EF', ec=INK):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle='round,pad=0.3,rounding_size=1.2', fc=fc, ec=ec, lw=1.6))
    ax.text(x + w / 2, y + h - 2.2, title, ha='center', va='top', fontsize=11.5, fontweight='bold', color=INK)
    ax.text(x + w / 2, y + h - 6.0, sub, ha='center', va='top', fontsize=9.5, color=SOFT, linespacing=1.35)
def arrow(x1, y1, x2, y2):
    ax.add_patch(FancyArrowPatch((x1, y1), (x2, y2), arrowstyle='-|>', mutation_scale=16, lw=1.8, color=INK))
Y, H = 15, 16
box(0, Y, 13, H, 'Requester cores', '4 per SA\nsend plain UDP')
box(17, Y, 15, H, 'Requester NIC', 'ESP encrypt\nSN assigned per SA\negress steering')
box(37, Y, 15, H, 'DUT NIC', 'steering to RX queues:\nDOCA pipeline (mu_sq,\nsoftware SQ) or rte_flow')
box(56.5, Y, 15, H, 'DUT software', 'mu_sq lanes,\nsoftware SQ, RSS core,\ndistributor', fc='#EAF1FB', ec=BLUE)
box(76, Y, 11, H, 'NICs back', 'DUT TX, wire,\nrequester RX')
box(90, Y, 10, H, 'Requester', 'SN order\ncheck')
for x1, x2 in ((13, 17), (32, 37), (52, 56.5), (71.5, 76), (87, 90)):
    arrow(x1 + 0.4, Y + H / 2, x2 - 0.4, Y + H / 2)
ax.text(34.5, Y + H / 2 + 1.6, 'wire', ha='center', fontsize=9, color=SOFT)
ax.add_patch(FancyBboxPatch((16, 2.6), 37.2, 9.6, boxstyle='round,pad=0.3,rounding_size=1', fc='#FDECEA', ec=RED, lw=1.4, ls='--'))
ax.text(34.6, 10.4, 'SA order lost here when the outer destination varies', ha='center', fontsize=11, color=RED, fontweight='bold')
ax.text(34.6, 6.2, 'Fixed destination: 0 reordered. Varied: grows with the rate (below).\n'
        'Before any DUT software; the DOCA steering path loses more than rte_flow.', ha='center', fontsize=9.5,
        color=INK, va='center', linespacing=1.35)
for x, lab, txt, ha, dx in ((54.2, 'A', 'DUT check on arrival (--rx-sn-check)', 'left', 2.4),
                            (95, 'B', 'requester check', 'right', -2.4)):
    ax.add_patch(plt.Circle((x, Y + H + 4.0), 1.6, color=BLUE))
    ax.text(x, Y + H + 4.0, lab, ha='center', va='center', color='white', fontweight='bold', fontsize=10.5)
    ax.text(x + dx, Y + H + 4.0, txt, ha=ha, va='center', fontsize=9.5, color=BLUE)
ax.text(56.5, 7.4, 'A fixed reply source (--reply-src) keeps one address pair on the way\n'
        'back. RSS2 at B then matches the arrival count at A (1.6 % vs 1.8 %\n'
        'at 40 Mpps): the DUT software adds no reordering.', ha='left', fontsize=9.5, color=SOFT, va='center',
        linespacing=1.35)

bx = fig.add_axes([0.06, 0.07, 0.50, 0.34])
groups = ['RSS2\n5 Mpps', 'RSS2\n20 Mpps', 'RSS2\n40 Mpps', 'mu_sq 2x2\n20 Mpps (1 SA)', 'mu_sq 2x2\n40 Mpps']
var = [0.00001, 0.049, 1.81, 0.40, 6.34]   # 4/35.2M, 69.6K/140.9M, 5.10M/281.7M, 566K/140.9M, 17.86M/281.7M
fixed = [0.0, None, None, None, 0.0]       # f1_fixed_dst at 5 Mpps; gh_two_sa_fixed at 40 Mpps
xs = list(range(len(groups)))
bars = bx.bar([x + 0.18 for x in xs], var, 0.34, color=ORANGE, label='destination varies per packet')
fx = [x - 0.18 for x, f in zip(xs, fixed) if f is not None]
bx.bar(fx, [0.02] * len(fx), 0.34, color=AQUA, label='fixed destination')
for x, f in zip(xs, fixed):
    if f is not None:
        bx.text(x - 0.18, 0.15, '0', ha='center', fontsize=10, color=AQUA, fontweight='bold')
for b, v in zip(bars, var):
    bx.text(b.get_x() + b.get_width() / 2, v + 0.15, '~0' if v < 0.001 else f'{v:.2f} %', ha='center', fontsize=10, color=INK)
bx.set_xticks(xs); bx.set_xticklabels(groups, fontsize=9.5)
bx.set_ylabel('Reordered on arrival at the DUT, %\n(per core for RSS2, per lane for mu_sq)', color=SOFT)
bx.set_title('Measured at A: each SA\'s SNs as they reach the DUT, 20 Mpps per SA at 40', loc='left', fontweight='bold',
             color=INK, fontsize=11.5)
bx.set_ylim(0, 7.5); bx.grid(axis='y', color='#e3e2dc'); bx.set_axisbelow(True)
for s in ('top', 'right'):
    bx.spines[s].set_visible(False)
bx.legend(frameon=False, fontsize=9.5, loc='upper left')

cx = fig.add_axes([0.61, 0.04, 0.37, 0.40]); cx.set_xlim(0, 10); cx.set_ylim(0, 10.5); cx.axis('off')
cx.text(0, 10.3, 'What mu_sq does with reordered input', fontsize=12.5, fontweight='bold', color=INK, va='top')
def seq(y, label, sns, hi=()):
    cx.text(0, y + 0.3, label, fontsize=9.5, color=SOFT, va='center')
    for i, sn in enumerate(sns):
        c = RED if sn in hi else (BLUE if sn % 2 == 0 else ORANGE)
        cx.add_patch(FancyBboxPatch((3.6 + i * 0.75, y), 0.62, 0.62, boxstyle='round,pad=0.02,rounding_size=0.1', fc=c, ec='white'))
        cx.text(3.6 + i * 0.75 + 0.31, y + 0.31, str(sn), ha='center', va='center', color='white', fontsize=9, fontweight='bold')
cx.text(0, 9.2, 'Neighbours swapped, in different lanes: repaired', fontsize=10, color=AQUA, fontweight='bold', va='top')
seq(7.9, 'arrives', [0, 1, 3, 2, 4, 5], hi=(3, 2))
seq(7.0, 'lane 0 / lane 1', [0, 2, 4, 1, 3, 5])
seq(6.1, 'ring order sent', [0, 1, 2, 3, 4, 5])
cx.text(0, 5.2, 'Two apart, in the same lane: passed on', fontsize=10, color=RED, fontweight='bold', va='top')
seq(3.9, 'arrives', [0, 1, 4, 3, 2, 5], hi=(4, 2))
seq(3.0, 'lane 0 / lane 1', [0, 4, 2, 1, 3, 5], hi=(4, 2))
seq(2.1, 'ring order sent', [0, 1, 4, 3, 2, 5], hi=(4, 2))
cx.text(0, 1.3, 'A lane\'s k-th packet goes to slot k*N + lane. RSS2 and the distributor pass the\n'
        'arrival order on unchanged. End to end at 40 Mpps: mu_sq 8.7 %, RSS2 1.6 %.', fontsize=9.3, color=INK,
        va='top', linespacing=1.35)
fig.savefig('order-issue.png', dpi=120, facecolor='white')
print('ok')
