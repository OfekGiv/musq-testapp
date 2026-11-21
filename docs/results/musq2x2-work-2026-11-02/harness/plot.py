#!/usr/bin/env python3
"""Max dropless throughput against the per-packet work, every case in points-<case>.csv: against
the work requested (left) and against the spin as measured (right), as a PNG for the README.
  plot.py [out.png]"""
import csv
import os
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sweep import CASE_ORDER, CASES, ROOT, SIZE_GROUPS, points_csv  # noqa: E402

out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, 'musq2x2-vs-rss2-work.png')
INK, INK2, GRID, SURF = '#0b0b0b', '#52514e', '#e4e3df', '#fcfcfb'
STYLE = {'musq2x2': ('o', '#2a78d6'), 'musq2x4': ('^', '#1a9e77'), 'musq2x8': ('D', '#7d4fb8'),
         'swsq2x2': ('*', '#b8860b'), 'swsq2x2s': ('P', '#c2185b'),
         'swsq2x4': ('X', '#8c6d1f'), 'swsq2x4s': ('h', '#00838f'), 'swsq2x8': ('p', '#5d4037'), 'swsq2x8s': ('<', '#6d6e00'),
         'rss2': ('s', '#d95926')}  # the workbook's markers and colours
# What each --work fixed:<ns> really spins (spin_cost.c): whole PAUSE + RDTSC turns of about 29 ns.
spin = {int(r['ns']): float(r['mean_ns']) for r in csv.DictReader(open(os.path.join(ROOT, 'spin-cost.csv')))}
spin[0] = 0.0  # fixed:0 does not spin
data = {}
for case in CASE_ORDER:
    if os.path.exists(points_csv(case)):
        rows = sorted(csv.DictReader(open(points_csv(case))), key=lambda r: int(r['work_ns']))
        data[case] = ([int(r['work_ns']) for r in rows], [float(r['max_mpps']) for r in rows])
plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10, 'axes.edgecolor': GRID, 'axes.labelcolor': INK2,
                     'xtick.color': INK2, 'ytick.color': INK2, 'text.color': INK})
groups = [(name, [c for c in cases if c in data]) for name, cases in SIZE_GROUPS]
groups = [(n, cs) for n, cs in groups if cs]
fig, axes = plt.subplots(len(groups), 2, figsize=(13, 4.3 * len(groups)), sharey=True, facecolor=SURF, squeeze=False)
ymax = 10 * (int(max(y for _, ys in data.values() for y in ys) / 10) + 1)
hi_w = max(w for x, _ in data.values() for w in x)
hi_s = max(spin.values())
for row, (gname, cases) in enumerate(groups):
    for ax, measured in zip(axes[row], (False, True)):
        ax.set_facecolor(SURF)
        for case in cases:
            x, y = data[case]
            marker, color = STYLE[case]
            xs = [spin[w] for w in x] if measured else x
            ax.plot(xs, y, color=color, linewidth=2, marker=marker, markersize=6, markeredgecolor=SURF, markeredgewidth=1,
                    zorder=3, label=CASES[case]['short'])
            if not measured and case == cases[0]:
                for xi, w, yi in zip(xs, x, y):
                    if w % 50 == 0:
                        ax.annotate(f'{yi:g}', (xi, yi), textcoords='offset points', xytext=(0, 8), ha='center',
                                    fontsize=8.5, color=INK2)
        hi = hi_s if measured else hi_w
        ax.set_xlim(-5, hi + 5)
        ax.set_xticks(range(0, int(hi) + 1, 20))
        ax.set_ylim(0, ymax)
        ax.set_title(f"{gname}: {'against the spin as measured (whole turns of 29 ns)' if measured else 'against the work requested'}",
                     loc='left', fontsize=10.5)
        ax.grid(color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
        for sp in ('top', 'right'):
            ax.spines[sp].set_visible(False)
        if row == len(groups) - 1:
            ax.set_xlabel('Spin per packet as measured (ns)' if measured else
                          'Synthetic work per packet requested (ns, --work fixed:<ns>)')
        if not measured:
            ax.set_ylabel('Max dropless throughput (Mpps)')
        ax.legend(loc='upper right', frameon=False, fontsize=9)
fig.suptitle('Max dropless throughput at 128 B against synthetic work: mu_sq, the software-shared SQ (claims, stride), RSS2',
             x=0.01, ha='left', fontsize=11.5)
fig.tight_layout()
fig.savefig(out, dpi=130, facecolor=SURF)
print(f'wrote {out}')
