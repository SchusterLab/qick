#!/usr/bin/env bash
# mmcm_relock with the MMCME4_ADV simulation model (tb_mmcm_relock.sv, xsim).
# Usage: run_tb_mmcm_relock.sh WORK_DIR
#   Runs the bench twice: with the MMCM reset driven as in the upstream block designs
#   (rst_i only; expected to FAIL the two input-stop scenarios) and through mmcm_relock
#   (must PASS all three). Exit status 0 if the mmcm_relock run passes.
# xvlog/xelab/xsim run through VIVADO_SHELL (default /opt/xilinx/vivado-shell), at low priority;
# WORK_DIR must be visible inside that wrapper. Simulation only.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
W="${1:?work dir}"; VSH="${VIVADO_SHELL:-/opt/xilinx/vivado-shell}"
mkdir -p "$W"; W="$(cd "$W" && pwd)"
run () {   # $1 = name, $2 = extra xvlog options
    local D="$W/$1"; rm -rf "$D"; mkdir -p "$D"
    cp "$HERE/tb_mmcm_relock.sv" "$HERE/../mmcm_relock.v" "$D/"
    nice -n 19 "$VSH" bash -c "cd '$D' \
        && xvlog -sv $2 mmcm_relock.v tb_mmcm_relock.sv \"\$XILINX_VIVADO/data/verilog/src/glbl.v\" > xvlog.log 2>&1 \
        && xelab tb glbl -L unisims_ver -timescale 1ps/1ps -s snap > xelab.log 2>&1 \
        && xsim snap -R > sim.log 2>&1" || { grep -h ERROR "$D"/*.log | head; return 1; }
    echo "=== $1"; grep -E "^(RESULT|PASS|FAIL)" "$D/sim.log"
}
run upstream_wiring "-d UPSTREAM" || true
run mmcm_relock ""
grep -q "^PASS" "$W/mmcm_relock/sim.log" && { echo "RUN PASS"; exit 0; } || { echo "RUN FAIL"; exit 1; }
