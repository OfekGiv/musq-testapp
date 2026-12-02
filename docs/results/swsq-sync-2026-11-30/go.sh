#!/bin/sh
# The campaign after the smoke (user's "go" 2026-11-30 19:14). Restarted 20:35 for blocks N, P, T with the perf-start
# rule and block T's searches without perf (user's OK 20:26); no run starts after 21:50.
cd /homes/ofekdg/musq-testapp/docs/results/swsq-sync-2026-11-30/harness
taskset -c 1,3,5,7 python3 sync.py run --blocks N,P,T --fw-reset --until 21:50
