#!/bin/sh
cd "$(dirname "$0")" && exec python3 harness/pool8.py run --blocks E --until 20:05 --fw-reset
