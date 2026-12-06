#!/usr/bin/env bash
# xsim of the axis_sg_b_v1 TZ_FREE bit. Usage: run.sh WORK_DIR
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; FW="$(cd "$HERE/../../../firmware" && pwd)"; W="$1"; mkdir -p "$W"
V6="$FW/ip/axis_signal_gen_v6/src"; B="$FW/ip/axis_sg_b_v1/src"
cp "$V6/synchronizer_n.vhd" "$V6/axi_slv_sg_v6.vhd" "$V6/data_writer.vhd" "$W/"
for f in "$FW/hdl/fifo_dc_axi_xpm.sv" "$FW/hdl/fifo_xpm.sv" "$FW/hdl/bram_dp_xpm.sv" "$B/cand_gen_pkg.sv" "$B/cand_gen_core.sv" \
         "$B/sg_b_top.sv" "$B/axis_sg_b_v1.v" "$HERE/tb_tz_free.sv"; do
    q="$W/$(basename "$f")"; cp "$f" "$q"; grep -q '`timescale' "$q" || sed -i '1i `timescale 1ns/1ps' "$q"
done
"${VIVADO_SHELL:-/opt/xilinx/vivado-shell}" bash -c "cd '$W' && xvhdl synchronizer_n.vhd axi_slv_sg_v6.vhd data_writer.vhd > xvhdl.log && \
  xvlog -sv fifo_dc_axi_xpm.sv fifo_xpm.sv bram_dp_xpm.sv cand_gen_pkg.sv cand_gen_core.sv sg_b_top.sv axis_sg_b_v1.v tb_tz_free.sv \
  \$XILINX_VIVADO/data/verilog/src/glbl.v > xvlog.log && xelab -debug off -L xpm -L unisims_ver tb_tz_free glbl -s tb > xelab.log && \
  xsim tb -R > xsim.log" || { grep -h ERROR "$W"/*.log | head; exit 1; }
grep -E "start|FAIL|RESULT" "$W/xsim.log"
