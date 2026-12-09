#!/usr/bin/env bash
# rfb_out_gate with the unisim OBUFT model (tb_rfb_out_gate.sv, xsim).
# Usage: run_tb_rfb_out_gate.sh WORK_DIR      Exit status 0 on PASS.
# xvlog/xelab/xsim run through VIVADO_SHELL (default /opt/xilinx/vivado-shell), at low priority;
# WORK_DIR must be visible inside that wrapper. Simulation only.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
W="${1:?work dir}"; VSH="${VIVADO_SHELL:-/opt/xilinx/vivado-shell}"
mkdir -p "$W"; W="$(cd "$W" && pwd)"
cp "$HERE/tb_rfb_out_gate.sv" "$HERE/../rfb_out_gate.v" "$W/"
nice -n 19 "$VSH" bash -c "cd '$W' \
    && xvlog -sv rfb_out_gate.v tb_rfb_out_gate.sv \"\$XILINX_VIVADO/data/verilog/src/glbl.v\" > xvlog.log 2>&1 \
    && xelab tb glbl -L unisims_ver -s snap > xelab.log 2>&1 \
    && xsim snap -R > sim.log 2>&1" || { grep -h ERROR "$W"/*.log | head; exit 1; }
grep -E "^(RESULT|PASS|FAIL)" "$W/sim.log"
grep -q "^PASS" "$W/sim.log"
