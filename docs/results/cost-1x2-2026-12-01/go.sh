#!/bin/sh
# The smoke, then the campaign if the smoke passed (user's "go without the controls" 2026-12-01 09:43); no run after 12:23.
cd /homes/ofekdg/musq-testapp/docs/results/cost-1x2-2026-12-01/harness
taskset -c 1,3,5,7 python3 cost.py smoke --fw-reset --until 12:23 || exit 3
taskset -c 1,3,5,7 python3 cost.py run --fw-reset --until 12:23
