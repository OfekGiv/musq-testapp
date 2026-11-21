#!/usr/bin/env python3
"""cmp.png for the campaign README: block CMP's ladders (stride vs mu_sq vs RSS), 3 rows (forwarded,
stranded at the end, share of responses out of order) by one column per (layout, work). Every line has
its own marker (CLAUDE.md); the strict max of each case is drawn as a vertical tick on the x axis of
the forwarded plot."""
import os
import sys

import matplotlib

matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_xlsx import CMP_LABEL, CMP_SETS, CMP_WORKS, ROOT, cmp_data, cmp_style  # noqa: E402


def main():
    pts, allr, ladder, summ, _ = cmp_data()
    cols = [(layout, names, work, wl) for layout, names in CMP_SETS for work, wl in CMP_WORKS
            if any(x['work'] == work and x['case'] in names for x in ladder)]
    if not cols:
        print('no CMP ladder data yet')
        return
    fig, axes = plt.subplots(3, len(cols), figsize=(4.6 * len(cols), 10.5), squeeze=False)
    for j, (layout, names, work, wl) in enumerate(cols):
        for i, (key, yl) in enumerate((('forwarded_mpps', 'Forwarded (Mpps)'),
                                       ('stranded', 'Stranded at the end (packets)'),
                                       ('sn_reorder_pct', 'Out of order (% of responses)'))):
            ax = axes[i][j]
            for n in names:
                if key == 'sn_reorder_pct' and n == 'rss2':
                    continue
                rows = sorted((x for x in ladder if x['case'] == n and x['work'] == work), key=lambda x: x['frac'])
                if not rows:
                    continue
                _, m, col, dashed = cmp_style(n)
                ax.plot([x['offered_mpps'] for x in rows], [x.get(key) or 0 for x in rows], marker=m, ms=5,
                        color='#' + col, ls='--' if dashed else '-', lw=1.4, label=CMP_LABEL[n])
                p = pts.get((n, work))
                if key == 'forwarded_mpps' and p:
                    ax.axvline(p['max_mpps'], color='#' + col, lw=0.8, ls=':', alpha=0.8)
            if key == 'forwarded_mpps':
                lo, hi = ax.get_xlim()
                ax.plot([0, hi], [0, hi], color='#999999', lw=0.6, ls=':')
                ax.set_xlim(lo, hi)
            ax.set_ylim(bottom=0)
            ax.grid(True, color='#E1E0D9', lw=0.6)
            ax.set_xlabel('Offered (Mpps)')
            if j == 0:
                ax.set_ylabel(yl)
            if i == 0:
                ax.set_title(f'{layout}, work {wl}')
                ax.legend(fontsize=7, loc='upper left')
    fig.suptitle('Stride sw-sq vs mu_sq vs RSS, 128 B: forwarded, stranded and order from 0.9x to 1.5x each '
                 "case's loss-free max (dotted verticals)", fontsize=10)
    fig.tight_layout()
    out = os.path.join(ROOT, 'cmp.png')
    fig.savefig(out, dpi=110)
    print(f'wrote {out}')


if __name__ == '__main__':
    main()
