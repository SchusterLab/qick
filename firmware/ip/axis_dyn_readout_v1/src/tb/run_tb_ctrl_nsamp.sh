#!/usr/bin/env bash
# ctrl_dyn_ro_v1 + fifo: word lengths, including nsamp <= 2 (xsim).
# Usage: run_tb_ctrl_nsamp.sh WORK_DIR [REF]
#   Runs tb_ctrl_nsamp.sv (tests "short" and "long") on this tree's ctrl_dyn_ro_v1.sv.
#   With REF (a git ref, e.g. the commit before the fix), the same two tests also run on
#   REF's ctrl_dyn_ro_v1.sv and the per-clock output traces of the "long" test (all
#   nsamp >= 3) are compared: they must be identical.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; SRC="$(cd "$HERE/.." && pwd)"; REPO="$(cd "$SRC/../../../.." && pwd)"
W="$1"; REF="${2:-}"; VSH="${VIVADO_SHELL:-/opt/xilinx/vivado-shell}"
P=firmware/ip/axis_dyn_readout_v1/src/ctrl_dyn_ro_v1.sv

build_run () {   # $1 = dir, $2 = ctrl source
    local D="$1"; mkdir -p "$D"
    cp "$2" "$D/ctrl_dyn_ro_v1.sv"
    cp "$SRC/fifo/fifo.vhd" "$SRC/fifo/bram_simple_dp.vhd" "$HERE/tb_ctrl_nsamp.sv" "$D/"
    "$VSH" bash -c "cd '$D' && xvhdl bram_simple_dp.vhd fifo.vhd > xvhdl.log 2>&1 \
        && xvlog -sv ctrl_dyn_ro_v1.sv tb_ctrl_nsamp.sv > xvlog.log 2>&1 \
        && xelab tb_ctrl_nsamp -timescale 1ns/1ps -s snap > xelab.log 2>&1 \
        && xsim snap -R -testplusarg TEST=short > short.log 2>&1 \
        && xsim snap -R -testplusarg TEST=long -testplusarg TRACE=long.trace > long.log 2>&1" \
        || { grep -h ERROR "$D"/*.log | head; return 1; }
    for t in short long; do echo "--- $t"; grep -E "^ERROR|^TEST|^RESULT" "$D/$t.log" | head -8; done
}

echo "=== this tree: $P"
build_run "$W/dut" "$REPO/$P"
ok=0; grep -q "RESULT PASS" "$W/dut/short.log" && grep -q "RESULT PASS" "$W/dut/long.log" || ok=1

if [ -n "$REF" ]; then
    echo "=== $REF: $P"
    git -C "$REPO" show "$REF:$P" > "$W/ref_ctrl.sv"
    build_run "$W/ref" "$W/ref_ctrl.sv" || true
    if cmp -s "$W/dut/long.trace" "$W/ref/long.trace"; then
        echo "TRACE long: identical, $(wc -l < "$W/dut/long.trace") clocks of dds_ctrl and outsel"
    else
        echo "TRACE long: DIFFERENT"; ok=1
    fi
fi
exit $ok
