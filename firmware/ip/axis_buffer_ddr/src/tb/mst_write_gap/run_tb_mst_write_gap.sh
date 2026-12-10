#!/usr/bin/env bash
# axi_mst_write input-beat accounting bench (tb_mst_write_gap.sv, xsim).
# Usage: run_tb_mst_write_gap.sh SRC_DIR WORK_DIR
#   SRC_DIR = the axis_buffer_ddr src directory to test (the bench is taken from this script's
#   directory, so an older src can be tested with the same bench).
# xvlog/xvhdl/xelab/xsim run through VIVADO_SHELL (default /opt/xilinx/vivado-shell), at low
# priority; WORK_DIR must be visible inside that wrapper. Simulation only. Exit status 0 on PASS.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
S="${1:?axis_buffer_ddr src dir}"; W="${2:?work dir}"; VSH="${VIVADO_SHELL:-/opt/xilinx/vivado-shell}"
S="$(cd "$S" && pwd)"; rm -rf "$W"; mkdir -p "$W"; W="$(cd "$W" && pwd)"
cp "$S"/axi_mst_write.sv "$S"/synchronizer_n.vhd "$S"/fifo/*.vhd "$HERE/tb_mst_write_gap.sv" "$W/"
nice -n 19 "$VSH" bash -c "cd '$W' \
    && xvhdl bram_simple_dp.vhd bram_dp.vhd fifo.vhd rd2axi.vhd fifo_axi.vhd synchronizer_n.vhd > xvhdl.log 2>&1 \
    && xvlog -sv axi_mst_write.sv tb_mst_write_gap.sv > xvlog.log 2>&1 \
    && xelab tb -timescale 1ns/1ps -s snap > xelab.log 2>&1 \
    && xsim snap -R > sim.log 2>&1" || { grep -h ERROR "$W"/*.log | head; exit 2; }
grep -E "rate=|^RESULT|^PASS|^FAIL" "$W/sim.log"
grep -q "^PASS" "$W/sim.log"
