#!/bin/sh
cd "$(dirname "$0")" && exec python3 harness/pool8.py run --until 19:30 --fw-reset
