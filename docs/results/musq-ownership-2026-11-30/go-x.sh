#!/bin/sh
# Block X (both L2 prefetchers off, user's OK 22:33) once the agreed blocks have finished; no run starts after 23:26.
while kill -0 167750 2>/dev/null; do sleep 5; done
cd /homes/ofekdg/musq-testapp/docs/results/musq-ownership-2026-11-30/harness
taskset -c 1,3,5,7 python3 own.py run --blocks X --fw-reset --until 23:26
