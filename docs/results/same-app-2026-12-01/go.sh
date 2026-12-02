#!/bin/sh
# The campaign after the smoke passed (user's "go" 2026-12-01 20:52); no run starts after 22:15.
cd /homes/ofekdg/musq-testapp/docs/results/same-app-2026-12-01/harness
exec taskset -c 1,3,5,7 python3 sameapp.py run --fw-reset --until 22:15
