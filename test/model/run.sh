#!/bin/sh
# Build and run the model tests (no NIC, no EAL, no root):
#   sn_model  the lane placement code of src/snrec.hpp against a mocked PMD and a model of the ring
#   el_model  the elastic layout: hand-overs and group steps (src/elastic*.hpp) with worker threads, a second time under
#             ThreadSanitizer when the compiler has it
#   policy_model  the S4 policy (src/elastic_policy.hpp) in a closed loop with a fluid model of the groups
# Usage: test/model/run.sh [prom-dpdk install prefix]
# The binaries go to a temporary directory, nothing is left in the tree.
set -e
here=$(cd "$(dirname "$0")" && pwd)
src=$(cd "$here/../../src" && pwd)
P=${1:-/homes/ofekdg/prom-dpdk/install-o2-nometa-ppw1}
export PKG_CONFIG_PATH="$P/lib/x86_64-linux-gnu/pkgconfig"
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
flags="-std=c++17 -g -Wall -Wextra -Wno-unused-function $(pkg-config --cflags libdpdk) -I $src"
# shellcheck disable=SC2086
g++ -O2 $flags "$here/sn_model.cpp" -o "$out/sn_model"
"$out/sn_model"
# shellcheck disable=SC2086
g++ -O2 $flags -pthread "$here/el_model.cpp" -o "$out/el_model"
"$out/el_model"
# shellcheck disable=SC2086
g++ -O2 $flags "$here/policy_model.cpp" -o "$out/policy_model"
"$out/policy_model"
# shellcheck disable=SC2086
if g++ -O1 $flags -pthread -fsanitize=thread "$here/el_model.cpp" -o "$out/el_model_tsan" 2>"$out/tsan.err"; then
    echo "the same under ThreadSanitizer (a quarter of the load)"
    # setarch -R: without address randomisation; this libtsan cannot map its shadow with the kernel's default
    # (vm.mmap_rnd_bits) and stops with "unexpected memory mapping"
    TSAN_OPTIONS="halt_on_error=0 exitcode=66" setarch "$(uname -m)" -R "$out/el_model_tsan" 4
else
    echo "ThreadSanitizer build not available here, skipped:"
    head -3 "$out/tsan.err"
fi
