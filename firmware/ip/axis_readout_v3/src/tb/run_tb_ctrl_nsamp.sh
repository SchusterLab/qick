#!/usr/bin/env bash
# ctrl.sv of axis_readout_v2 and axis_readout_v3 + the IP's fifo: word lengths, including
# nsamp <= 2 (xsim).
# Usage: run_tb_ctrl_nsamp.sh WORK_DIR [REF]
#   Runs tb_ctrl_nsamp.sv (tests "short" and "long") on this tree's ctrl.sv of both IPs.
#   With REF (a git ref, e.g. the commit before the fix), the same two tests also run on
#   REF's ctrl.sv and the per-clock output traces of the "long" test (all nsamp >= 3) are
#   compared: they must be identical.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; REPO="$(cd "$HERE/../../../../.." && pwd)"
W="$1"; REF="${2:-}"; VSH="${VIVADO_SHELL:-/opt/xilinx/vivado-shell}"

build_run () {   # $1 = dir, $2 = ctrl source, $3 = IP dir, $4 = extra xvlog args
    local D="$1"; mkdir -p "$D"
    cp "$2" "$D/ctrl.sv"
    cp "$3/src/fifo/fifo.vhd" "$3/src/fifo/bram_simple_dp.vhd" "$HERE/tb_ctrl_nsamp.sv" "$D/"
    "$VSH" bash -c "cd '$D' && xvhdl bram_simple_dp.vhd fifo.vhd > xvhdl.log 2>&1 \
        && xvlog -sv $4 ctrl.sv tb_ctrl_nsamp.sv > xvlog.log 2>&1 \
        && xelab tb_ctrl_nsamp -timescale 1ns/1ps -s snap > xelab.log 2>&1 \
        && xsim snap -R -testplusarg TEST=short > short.log 2>&1 \
        && xsim snap -R -testplusarg TEST=long -testplusarg TRACE=long.trace > long.log 2>&1" \
        || { grep -h ERROR "$D"/*.log | head; return 1; }
    for t in short long; do echo "--- $t"; grep -E "^ERROR|^TEST|^RESULT" "$D/$t.log" | head -8; done
}

ok=0
for ip in axis_readout_v2 axis_readout_v3; do
    P=firmware/ip/$ip/src/ctrl.sv
    def=""; [ "$ip" = axis_readout_v3 ] && def="-d RO_V3"
    echo "=== this tree: $P"
    build_run "$W/$ip/dut" "$REPO/$P" "$REPO/firmware/ip/$ip" "$def" || ok=1
    { grep -q "RESULT PASS" "$W/$ip/dut/short.log" && grep -q "RESULT PASS" "$W/$ip/dut/long.log"; } || ok=1
    if [ -n "$REF" ]; then
        echo "=== $REF: $P"
        git -C "$REPO" show "$REF:$P" > "$W/$ip/ref_ctrl.sv"
        build_run "$W/$ip/ref" "$W/$ip/ref_ctrl.sv" "$REPO/firmware/ip/$ip" "$def" || true
        if cmp -s "$W/$ip/dut/long.trace" "$W/$ip/ref/long.trace"; then
            echo "TRACE long: identical, $(wc -l < "$W/$ip/dut/long.trace") clocks of dds_ctrl, outsel, en"
        else
            echo "TRACE long: DIFFERENT"; ok=1
        fi
    fi
done
exit $ok
