#!/usr/bin/env bash
# Release (-O3) builds of the prom-dpdk mlx5 PMD and the musq-testapp binaries
# linked against them, for lowest cycles per packet. The prom-dpdk tree is only
# read (out-of-tree meson builds); rerun this after changing the PMD source.
#
#   scripts/build_prom_o3.sh [variant...]     (default: all four)
#
# variant  PMD build                                   app build dirs (repo root)
#   o3       -O3, 32-packet slots, lane telemetry       build-o3, build-nodoca-o3
#   o3-ppw1  -O3, 1-packet slots (MLX5_MU_EMPW_PKTS=1)  build-ppw1-o3, build-nodoca-ppw1-o3
#   o3nt     o3 without lane telemetry                  build-o3nt, build-nodoca-o3nt
#   o3nt-ppw1                                           build-ppw1-o3nt, build-nodoca-ppw1-o3nt
#   o3lk<L>[s][t][-ppw1]  lock stress round 2 (work-plan item 2): o3 built from
#            the PRIVATE source copy $LOCK_SRC (default $EVAL_DIR/src-lock, never
#            the shared tree) with -DMLX5_SW_SQ_LOCK=<L> (0 TTAS + re-check = today's
#            code, 1 waiter flag, 2 ticket, 3 lock-free doorbell), s = lock
#            histograms (MLX5_SW_SQ_LOCK_STATS), t = stall knob devargs
#            (MLX5_SW_SQ_TEST_STALL); app dirs build[-nodoca][-ppw1]-o3lk<L>[s][t],
#            run with MUSQ_BUILD=o3lk<L>[s][t]
#   o3el[-ppw1]  the elastic layout work (plan of 2026-11-21): o3 built from the
#            PRIVATE source copy $ELASTIC_SRC (default $EVAL_DIR/src-elastic), whose
#            pipelines SDK has the full-SN metadata copy (--sn-source meta) and the
#            re-pointable hash buckets (--buckets); app dirs
#            build[-nodoca][-ppw1]-o3el, run with MUSQ_BUILD=o3el
#   o3sn-ppw1    o3el-ppw1 with placement by SN in the PMD's Tx burst compiled in
#            (-DMLX5_MU_SN=1, devarg mu_sq_sn=1, the app's --sn-recovery pmd), from
#            the same private copy; o3el itself is built without it and is the
#            driver as it was. build[-nodoca]-ppw1-o3sn, run with MUSQ_BUILD=o3sn
#   o3snlk<L>[s][t]-ppw1  o3sn-ppw1 with another doorbell lock of the software-
#            shared SQ (-DMLX5_SW_SQ_LOCK=<L>, the variants of o3lk<L> carried over
#            to the private copy $ELASTIC_SRC on 2026-12-02: 0 = o3sn's own code,
#            2 = every queue waits for the lock (ticket) and rings before it posts
#            again; s and t as for o3lk). build[-nodoca]-ppw1-o3snlk<L>[s][t], run
#            with MUSQ_BUILD=o3snlk<L>[s][t]
#
# PMD build and install: $EVAL_DIR/build-prom-<variant>, $EVAL_DIR/prom-<variant>
# (EVAL_DIR defaults to /homes/ofekdg/dpdk-eval; it must not be under /tmp: EAL
# refuses to load drivers from below a world-writable directory). Select a
# build at run time with MUSQ_BUILD, e.g. MUSQ_BUILD=o3 scripts/run.sh ...
# (no-telemetry builds have no /mlx5/txq/lane_wq and no doorbell rows).
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROM_SRC="${PROM_SRC:-/homes/ofekdg/prom-dpdk}"
EVAL_DIR="${EVAL_DIR:-/homes/ofekdg/dpdk-eval}"
variants=("$@")
[[ ${#variants[@]} -gt 0 ]] || variants=(o3 o3-ppw1 o3nt o3nt-ppw1)

dpdk_opts=(-Ddefault_library=shared -Dbuildtype=release -Denable_trace_fp=false
           -Dexamples= -Dtests=false -Denable_apps=test-pmd
           -Denable_drivers=bus/pci,bus/auxiliary,bus/vdev,common/mlx5,net/mlx5,mempool/ring)

for v in "${variants[@]}"; do
  cargs=()
  case "$v" in
    o3) ;;
    o3-ppw1) cargs=(-DMLX5_MU_EMPW_PKTS=1) ;;
    o3nt) cargs=(-DMLX5_MU_LANE_TELEMETRY=0) ;;
    o3nt-ppw1) cargs=(-DMLX5_MU_EMPW_PKTS=1 -DMLX5_MU_LANE_TELEMETRY=0) ;;
    o3lk[0-3]*)
      lk="${v#o3lk}"; lk="${lk%-ppw1}"
      [[ "$lk" =~ ^[0-3]s?t?$ ]] || { echo "unknown variant $v (o3lk<0-3>[s][t][-ppw1])" >&2; exit 1; }
      if [[ "$v" == *-ppw1 ]]; then cargs=(-DMLX5_MU_EMPW_PKTS=1); fi
      cargs+=("-DMLX5_SW_SQ_LOCK=${lk:0:1}")
      if [[ "$lk" == *s* ]]; then cargs+=(-DMLX5_SW_SQ_LOCK_STATS=1); fi
      if [[ "$lk" == *t* ]]; then cargs+=(-DMLX5_SW_SQ_TEST_STALL=1); fi
      ;;
    o3el) ;;
    o3el-ppw1) cargs=(-DMLX5_MU_EMPW_PKTS=1) ;;
    o3sn-ppw1) cargs=(-DMLX5_MU_EMPW_PKTS=1 -DMLX5_MU_SN=1) ;;
    o3snlk[0-3]*)
      lk="${v#o3snlk}"; lk="${lk%-ppw1}"
      [[ "$v" == *-ppw1 && "$lk" =~ ^[0-3]s?t?$ ]] || { echo "unknown variant $v (o3snlk<0-3>[s][t]-ppw1)" >&2; exit 1; }
      cargs=(-DMLX5_MU_EMPW_PKTS=1 -DMLX5_MU_SN=1 "-DMLX5_SW_SQ_LOCK=${lk:0:1}")
      if [[ "$lk" == *s* ]]; then cargs+=(-DMLX5_SW_SQ_LOCK_STATS=1); fi
      if [[ "$lk" == *t* ]]; then cargs+=(-DMLX5_SW_SQ_TEST_STALL=1); fi
      ;;
    *) echo "unknown variant $v" >&2; exit 1 ;;
  esac
  src="$PROM_SRC" app_sdk=()
  if [[ "$v" == o3lk* ]]; then
    src="${LOCK_SRC:-$EVAL_DIR/src-lock}"
    [[ "$src" != "/homes/ofekdg/prom-dpdk" ]] || { echo "o3lk variants build from a private copy, not $src" >&2; exit 1; }
    app_sdk=(-Ddoca_sdk_root="$src/doca_pipelines_sdk")
  elif [[ "$v" == o3el* || "$v" == o3sn* ]]; then
    src="${ELASTIC_SRC:-$EVAL_DIR/src-elastic}"
    [[ "$src" != "/homes/ofekdg/prom-dpdk" ]] || { echo "o3el / o3sn variants build from a private copy, not $src" >&2; exit 1; }
    app_sdk=(-Ddoca_sdk_root="$src/doca_pipelines_sdk")
  fi
  bdir="$EVAL_DIR/build-prom-$v" inst="$EVAL_DIR/prom-$v"
  echo "== PMD $v -> $inst"
  if [[ ! -d "$bdir" ]]; then
    meson setup "$bdir" "$src" "${dpdk_opts[@]}" -Dprefix="$inst" ${cargs:+-Dc_args="${cargs[*]}"} >/dev/null
  fi
  ninja -C "$bdir" >/dev/null
  meson install -C "$bdir" --quiet >/dev/null

  # app dirs: build[-nodoca][-ppw1]-<o3|o3nt>, the names scripts/run.sh derives
  tag="${v%-ppw1}" ppw=""
  [[ "$v" == *-ppw1 ]] && ppw="-ppw1"
  for doca in enabled disabled; do
    name="build"; [[ "$doca" == disabled ]] && name="build-nodoca"
    adir="$here/$name$ppw-$tag"
    echo "   app $adir"
    if [[ ! -d "$adir" ]]; then
      meson setup "$adir" "$here" -Dbuildtype=release -Denable_doca="$doca" \
        -Dpkg_config_path="$inst/lib/x86_64-linux-gnu/pkgconfig" \
        -Dprom_install_dir="$inst" -Dprom_build_dir="$bdir" ${app_sdk[@]+"${app_sdk[@]}"} >/dev/null
    fi
    ninja -C "$adir" >/dev/null
  done
done
