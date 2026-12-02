#!/bin/sh
cd /homes/ofekdg/musq-testapp/docs/results/flows2x4-2026-11-27/harness
taskset -c 1,3,5,7 python3 fx.py smoke --fw-reset --until 14:20 || exit 2
python3 -c "import json,sys; f=json.load(open('../state.json')).get('smoke_failed'); print('smoke failed:', f); sys.exit(1 if f else 0)" || exit 3
taskset -c 1,3,5,7 python3 fx.py run --fw-reset --until 14:20
