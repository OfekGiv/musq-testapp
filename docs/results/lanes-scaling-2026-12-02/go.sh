#!/bin/sh
# the run of 2026-12-02, from the user's "go with m,w,l and i" (16:33); no run starts after 18:55
cd "$(dirname "$0")" && exec python3 harness/lanes.py run --blocks M,W,L,I --until 18:55 --fw-reset
