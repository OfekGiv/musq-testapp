#!/usr/bin/env python3
"""nf-transit.png: per worker-core count, the max dropless throughput per NF (bars, one hatch and
colour per design) and the same against the NF's measured cost per packet (each design its own
marker)."""
import csv
import os

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402

from sweep import CASES, CORE_GROUPS, NFS, ROOT  # noqa: E402

OUT = os.path.join(ROOT, 'nf-transit.png')
STYLE = {'musq2x2': ('o', '#2a78d6', ''), 'musq2x4': ('o', '#2a78d6', ''),
         'swsq2x2s': ('^', '#1baf7a', '//'), 'swsq2x4s': ('^', '#1baf7a', '//'),
         'rss4': ('s', '#eb6834', '..'), 'rss8': ('s', '#eb6834', '..'),
         'dist4': ('D', '#6250d6', 'xx'), 'dist8': ('D', '#6250d6', 'xx'),
         'rss2o': ('X', '#898781', '--')}
LABEL = {'none': 'none', 'nat': 'NAT', 'lb': 'LB', 'l3fwd': 'L3fwd', 'stats': 'stats', 'billing': 'billing'}


def load(case):
    p = os.path.join(ROOT, f'points-{case}.csv')
    if not os.path.exists(p):
        return {}
    with open(p) as f:
        return {r['nf']: r for r in csv.DictReader(f)}


def main():
    plt.rcParams.update({'font.size': 11})
    fig, axes = plt.subplots(len(CORE_GROUPS), 2, figsize=(16, 5.2 * len(CORE_GROUPS)), squeeze=False)
    for i, (title, cases) in enumerate(CORE_GROUPS):
        ax, sx = axes[i]
        w = 0.8 / len(cases)
        for j, c in enumerate(cases):
            pts = load(c)
            mk, col, hatch = STYLE[c]
            xs = [k + (j - (len(cases) - 1) / 2) * w for k in range(len(NFS))]
            ys = [float(pts[nf]['max_mpps']) if nf in pts else 0 for nf in NFS]
            ax.bar(xs, ys, w * 0.92, color=col, hatch=hatch, edgecolor='white', label=CASES[c]['short'])
            nx = [float(pts[nf]['nf_ns_per_pkt']) for nf in NFS if nf in pts and nf != 'none']
            ny = [float(pts[nf]['max_mpps']) for nf in NFS if nf in pts and nf != 'none']
            if nx:
                sx.plot(nx, ny, mk, color=col, ms=9, label=CASES[c]['short'], linestyle='none')
                for nf in NFS:
                    if nf in pts and nf != 'none':
                        sx.annotate(LABEL[nf], (float(pts[nf]['nf_ns_per_pkt']), float(pts[nf]['max_mpps'])),
                                    textcoords='offset points', xytext=(5, 3), fontsize=8, color='#555')
        ax.set_xticks(range(len(NFS)))
        ax.set_xticklabels([LABEL[n] for n in NFS])
        ax.set_ylabel('Max dropless throughput, Mpps')
        ax.set_title(f'{title}: max per NF', loc='left', fontweight='bold')
        ax.grid(axis='y', color='#e3e2dc')
        ax.set_axisbelow(True)
        ax.legend(fontsize=9, frameon=False, ncol=2)
        sx.set_xlabel('NF time per packet as measured, ns')
        sx.set_ylabel('Max dropless throughput, Mpps')
        sx.set_title(f'{title}: against the NF\'s cost', loc='left', fontweight='bold')
        sx.grid(color='#e3e2dc')
        sx.set_axisbelow(True)
        sx.legend(fontsize=9, frameon=False)
        for a in (ax, sx):
            for s in ('top', 'right'):
                a.spines[s].set_visible(False)
    fig.suptitle('Real NFs at 128 B, Zipf over 1 M destinations, 2 ESP SAs: mu_sq, software-shared SQ, RSS, distributor',
                 x=0.01, ha='left', fontsize=12)
    fig.tight_layout(rect=(0, 0, 1, 0.97))
    fig.savefig(OUT, dpi=130)
    print('wrote', OUT)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
