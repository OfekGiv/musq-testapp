#!/usr/bin/env python3
"""Re-judge runs.csv from the raw DUT CSVs with frames.py's current verdict (2026-11-15: the steady windows' NIC
discards count as RX loss), and rewrite it with frames.COLS. The first 4 main runs (rss2 64 B at 65.5-71.5) were
judged without the discards; the old file is kept as runs-before-rejudge.csv."""
import csv
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
_argv, sys.argv = sys.argv, [sys.argv[0]]
import frames as F  # noqa: E402
sys.argv = _argv

old = os.path.join(F.ROOT, 'runs-before-rejudge.csv')
if not os.path.exists(old):
    shutil.copy(F.RUNS, old)
rows = list(csv.DictReader(open(old)))
out = []
for r in rows:
    st = F.steady(os.path.join(F.RAW, f"dut_{r['tag']}.csv"))
    fails = F.verdict(st, float(r['offered_mpps']), float(r['target_mpps']))
    new = dict(r, **st, limit='+'.join(fails), **{'pass': not fails})
    if (new['pass'] != (r['pass'] == 'True')) or new['limit'] != r['limit']:
        print(f"{r['tag']}: {r['pass']} {r['limit'] or '-'} -> {new['pass']} {new['limit'] or '-'} "
              f"(steady NIC discards {st['steady_nic_discards']})")
    out.append(new)
with open(F.RUNS, 'w', newline='') as f:
    w = csv.DictWriter(f, F.COLS, extrasaction='ignore')
    w.writeheader()
    w.writerows(out)
print(f'{len(out)} rows rewritten')
