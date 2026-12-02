#!/bin/sh
# The campaign after the smoke passed (user's "go" 2026-12-01 19:49); no run starts after 21:16.
cd /homes/ofekdg/musq-testapp/docs/results/sn-pmd-rx-2026-12-01/harness
exec taskset -c 1,3,5,7 python3 snrx.py run --fw-reset --until 21:16
