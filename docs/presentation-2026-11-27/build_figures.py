#!/usr/bin/env python3
"""Slide figures for the 2026-11-27 overview deck: one-panel timelines from M12's runs (finding 60, mu_sq 2 x 4,
run 1 of a scenario), in a large-font style for slides. Writes figures/*.png. The helpers are copied from
../results/elastic-m12-2026-11-25/harness/build_xlsx.py (importing that module rewrites its workbook)."""
import ast
import csv
import os
import re
from collections import defaultdict

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
M12 = os.path.join(HERE, '..', 'results', 'elastic-m12-2026-11-25')
OUT = os.path.join(HERE, 'figures')
TWO = ('mig', 'pmig', 'back', 'mload')
RE_DEC = re.compile(r'elastic policy: ([\d.]+) s: group (\d) (.*?) \(rx ([\d.]+), sent ([\d.]+), refused ([\d.]+), lost '
                    r'([\d.]+) Mpps, ([\d.]+) pkts a burst, (\d+) % full\): (.*)')
# key: label, marker, colour, dash  (a unique marker per line)
LINES = {'sent0': ('flow A sent', 'o', '#2A78D6', '--'),
         'sent1': ('flow B sent', 's', '#EB6834', '--'),
         'ring0': ('forwarded by ring 0', '^', '#1F5FAF', '-'),
         'ring1': ('forwarded by ring 1', 'D', '#C8553D', '-'),
         'own0': ('forwarded by RSS', 'v', '#1BAF7A', '-'),
         'drop': ('lost at the DUT', 'X', '#55534E', ':')}


def wins(r, k):
    return [w for w in ast.literal_eval(r.get(k) or '[]') if w[1] - w[0] >= 0.5]


def rate_lines(r):
    nf = 2 if r['scenario'] in TWO else 1
    out = defaultdict(list)
    for a, b, v in wins(r, 'win_req'):
        for f in range(nf):
            out[f'sent{f}'].append(((a + b) / 2, v.get(f'req_sent{f}', 0) / (b - a) / 1e6))
    for a, b, v in wins(r, 'win_dut'):
        t, L = (a + b) / 2, (b - a) * 1e6
        out['ring0'].append((t, max(0, v.get('fwd0', 0) - v.get('own0', 0)) / L))
        out['ring1'].append((t, v.get('fwd1', 0) / L))
        out['own0'].append((t, v.get('own0', 0) / L))
        out['drop'].append((t, (v.get('lost', 0) + v.get('ref0', 0) + v.get('ref1', 0)) / L))
    return {k: p for k, p in out.items() if any(y > 0.005 for _t, y in p)}


def decisions(r):
    path = os.path.join(M12, 'raw', f"dut_{r['tag']}.log")
    ds = [dict(t=float(m[1]), why=m[3], act=m[10].strip())
          for m in RE_DEC.finditer(open(path, errors='replace').read())]
    return [d for d in ds if d['why'] != 'RSS checked' and not d['act'].startswith('stays')]


def run1(scenario):
    with open(os.path.join(M12, 'runs-M.csv')) as f:
        return next(r for r in csv.DictReader(f) if r['scenario'] == scenario and r['case'] == 'musq2x4'
                    and r['tag'].endswith('_1'))


def plot(scenario, events, title, out, keys, ymax, policy=False, labels=None, tmax=13.0):
    r = run1(scenario)
    L = rate_lines(r)
    plt.rcParams.update({'font.size': 15})
    fig, ax = plt.subplots(figsize=(11, 5.6))
    for k in keys:
        if k in L:
            lab, mk, col, dash = LINES[k]
            lab = (labels or {}).get(k, lab)
            ax.plot([t for t, _ in L[k]], [y for _, y in L[k]], dash, marker=mk, ms=8, lw=2.4, color=col, label=lab)
    for i, (t, lab) in enumerate(events):
        ax.axvline(t, color='#9a9890', lw=1.2, ls=':')
        ax.text(t, 1.02 + 0.09 * (i % 2), lab, transform=ax.get_xaxis_transform(), fontsize=13, color='#33322e',
                ha='center', va='bottom')
    if policy:
        for d in decisions(r):
            ax.axvline(d['t'], color='#C8553D', lw=1.6, ls='--')
            short = d['act'].split(':')[0].replace(' core(s)', ' cores')
            ax.text(max(x['t'] for x in decisions(r)) + 0.15, 0.50 - 0.1 * decisions(r).index(d), f'controller: {short}',
                    transform=ax.get_xaxis_transform(), fontsize=13, color='#C8553D', ha='left', va='top')
    ax.set_xlim(0, tmax)
    ax.set_ylim(0, ymax)
    ax.set_xlabel('Second of the run')
    ax.set_ylabel('Mpps')
    ax.grid(axis='y', color='#e4e3de', lw=0.8)
    for s in ('top', 'right'):
        ax.spines[s].set_visible(False)
    ax.legend(frameon=False, loc='upper center', fontsize=13, ncol=min(len(keys), 3),
              bbox_to_anchor=(0.5, -0.2))
    ax.set_title(title, loc='left', fontsize=16, pad=44)
    fig.tight_layout()
    fig.savefig(os.path.join(OUT, out), dpi=200, facecolor='white')
    plt.close(fig)
    print('wrote', out, r['tag'], 'ok', r['ok'])


def main():
    os.makedirs(OUT, exist_ok=True)
    plot('pcjl', [(3, 'flow A: 10 -> 28 Mpps')], 'A core joins an overloaded group (the controller decides)',
         'core-addition.png', ['sent0', 'ring0', 'drop'], 32, policy=True, tmax=9.15)
    plot('mig', [(3, 'B joins'), (6, 'group 1 on'), (7, 'B moves'), (9, 'ring 0 realigns'), (11, 'both to 30')],
         'A second flow joins, then moves to its own group', 'migration.png',
         ['sent0', 'sent1', 'ring0', 'ring1', 'drop'], 42, tmax=12.15)
    plot('rssf', [(3, 'A: 30 -> 55 Mpps'), (5, 'to RSS'), (9, 'A: 55 -> 30'), (11, 'back to the ring')],
         'One flow outgrows its ring: RSS fallback and back', 'rss-fallback.png',
         ['sent0', 'ring0', 'own0', 'drop'], 62, tmax=12.15)


if __name__ == '__main__':
    main()
