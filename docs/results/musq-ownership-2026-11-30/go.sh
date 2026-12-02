#!/bin/sh
# The campaign after the smoke (user's "go" 2026-11-30 22:06; smoke 7 of 7 at 22:08; restarted 22:10 after a column
# fix in the harness); no run starts after 23:26.
cd /homes/ofekdg/musq-testapp/docs/results/musq-ownership-2026-11-30/harness
taskset -c 1,3,5,7 python3 own.py run --fw-reset --until 23:26
