#!/usr/bin/env bash
# Build the Verilator bench for one core configuration: mksim.sh CONFIG OUTDIR
# (CONFIG: rq_{pred,nopred}_{mul,nomul}, ibex_small, ibex_maxperf, pico_barrel,
# pico_2cyc, pico_small). EXT defaults to the worktree's ext/ (the clones).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
EXT=${EXT:-$(cd "$HERE/../../.." && pwd)/ext}
export PATH=$HOME/.local/opt/riscq-tools/bin:$PATH
source "$HERE/cores.sh"
core_setup $1
O=$2; mkdir -p $O
D=(); for d in "${CORE_DEFS[@]}"; do D+=("+define+$d"); done
I=(); for i in "${CORE_INC[@]}"; do I+=("-I$i"); done
nice -n 10 verilator --binary -j 4 --timing -Wno-fatal -Wno-lint -Wno-style -Wno-MULTIDRIVEN \
  --top-module tb_cond -Mdir $O/obj "${D[@]}" "${I[@]}" \
  "${CORE_FILES[@]}" "$HERE/rtl/q2_helper.sv" "$HERE/rtl/cond_sys.sv" "$HERE/tb/tb_cond.sv" -o tb > $O/build.log 2>&1 \
  || { tail -30 $O/build.log; exit 1; }
cp $O/obj/tb $O/tb
