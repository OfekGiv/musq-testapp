#!/bin/sh
# The campaign after the smoke passed (user's "go" 2026-12-01 13:00); no run starts after 14:22.
cd /homes/ofekdg/musq-testapp/docs/results/sn-pmd-2026-12-01/harness
exec taskset -c 1,3,5,7 python3 snpmd.py run --fw-reset --until 14:22
