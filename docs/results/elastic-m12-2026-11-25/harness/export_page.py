#!/usr/bin/env python3
"""The results page's data files (page/*.json, each {rows, meta}) from M12's run tables and raw logs, and from
findings 58 and 59 for the comparison. Uses build_xlsx.py's helpers (imported: it also rebuilds the workbook and
plots). Every row is a measured value or a label; meta carries this script's own text and its inputs."""
import ast
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build_xlsx as B  # noqa: E402

OUT = os.path.join(B.ROOT, 'page')
CODE = open(os.path.abspath(__file__)).read()
INV = os.path.join(B.RESULTS, '..', 'musq-investigation.md')
KIND = {sc: ('policy' if sc in B.POLICY else 'new, scripted' if sc in ('cl', 'back', 'mload') else 'scripted')
        for sc in B.ORDER}


def write(name, rows, inputs):
    meta = [{'label': 'export_page.py', 'value': CODE, 'type': 'code', 'lang': 'python'},
            {'label': 'Input', 'value': inputs}]
    with open(os.path.join(OUT, name), 'w') as f:
        json.dump({'rows': rows, 'meta': meta}, f, separators=(',', ':'))
    print(f'{name}: {len(rows)} rows')


os.makedirs(OUT, exist_ok=True)

# runs: M12, finding 58 (scripted), finding 59 block R (the policy's final code)
rows = []
for camp, src in (('M12', B.by), ('F58/F59', B.old)):
    for (sc, case), rs in src.items():
        if sc not in B.SCN:
            continue
        for x in rs:
            rows.append(dict(campaign=camp, scenario=sc, label=B.SCN[sc], kind=KIND[sc], case=case,
                             engine=B.ENGINE[case], run=B.run_no(x), met=1 if B.ok(x) else 0,
                             lost_refused=B.run_loss(x), matched_pct=round(float(x['matched_pct']), 4),
                             why=x['why'] or ''))
order = {sc: i for i, sc in enumerate(B.ORDER)}
rows.sort(key=lambda r: (r['campaign'] != 'M12', order[r['scenario']], r['case'], r['run']))
write('runs.json', rows, 'runs-M.csv (M12); ../elastic-dyn-2026-11-24/runs-D.csv (finding 58); '
      '../elastic-policy-2026-11-24/runs-R.csv (finding 59, block R)')

# timeline: every M12 run's rate lines, one point per measurement window
rows = []
for (sc, case), rs in B.by.items():
    for x in rs:
        for line, pts in B.rate_lines(x).items():
            for t, y in pts:
                rows.append(dict(scenario=sc, case=case, run=B.run_no(x), line=line, t=round(t, 3), mpps=round(y, 3)))
write('timeline.json', rows, 'runs-M.csv: win_dut (the DUT\'s windows), win_req (the requester\'s)')

# flow windows: reorders and RTT p99 per requester window and flow
rows = []
for (sc, case), rs in B.by.items():
    for x in rs:
        re_ = B.flow_lines(x, 'reord')
        p99 = {f: dict(p) for f, p in B.flow_lines(x, 'p99').items()}
        for f, pts in re_.items():
            for t, y in pts:
                rows.append(dict(scenario=sc, case=case, run=B.run_no(x), flow='AB'[f], t=round(t, 3),
                                 reorders=int(y), p99_us=p99.get(f, {}).get(t)))
write('flow.json', rows, 'runs-M.csv: win_req (flow_reorders, rtt_b<k> per requester window)')

# steps: each scripted step of each M12 run, one row per measured number
rows = []
for (sc, case), rs in B.by.items():
    if sc in B.POLICY:
        continue
    for x in rs:
        for i, e in enumerate(ast.literal_eval(x['events'] or '[]')):
            for metric, v in B.step_numbers(e).items():
                rows.append(dict(scenario=sc, case=case, run=B.run_no(x), step=i + 1, kind=e['kind'],
                                 name=B.step_name(e), metric=metric, value=round(float(v), 2),
                                 in_step=e.get('in_step', ''), text=B.step_text(e)))
write('steps.json', rows, 'runs-M.csv: events (the DUT log\'s step lines, parsed by dyn.steps_of)')

# the policy's decisions
rows = []
for (sc, case), rs in B.by.items():
    if sc not in B.POLICY:
        continue
    for x in rs:
        for d in B.real_decisions(x):
            step = max([t for t in B.RATE_STEPS[sc] if t <= d['t'] + 0.15], default=None)
            rows.append(dict(scenario=sc, case=case, run=B.run_no(x), t=round(d['t'], 2),
                             after_step_s=round(d['t'] - step, 2) if step is not None else None,
                             rate_step_s=step, action=d['act']))
write('decisions.json', rows, 'raw/dut_M_*.log: the policy\'s decision lines (elastic policy: ...)')

# events: rate steps and scripted steps per scenario
rows = [dict(scenario=sc, t=t, label=lab) for sc in B.ORDER for t, lab in B.EVENTS[sc]]
write('events.json', rows, 'the scenarios\' timelines (m12.py, dyn.py, pol.py)')

# findings 51-60: number, date and headline from docs/musq-investigation.md
rows = []
for m in re.finditer(r'^### (5[1-9]|6\d)\. (.*?) \((\d{4}-\d\d-\d\d)[^)]*\)\s*$', open(INV).read(), re.M):
    rows.append(dict(finding=int(m[1]), date=m[3], headline=m[2]))
write('findings.json', rows, 'docs/musq-investigation.md: the headings of findings 51-60')
