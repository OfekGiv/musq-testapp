#!/bin/sh
# The campaign after the smoke passed (user's "Let's continue" 2026-12-02 00:01); no run starts after 01:05.
cd /homes/ofekdg/musq-testapp/docs/results/sn-guard-2026-12-01/harness
exec taskset -c 1,3,5,7 python3 guard.py run --fw-reset --until 01:05
