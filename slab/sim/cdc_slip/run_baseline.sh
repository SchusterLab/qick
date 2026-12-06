#!/bin/bash
# usage: run_baseline.sh WORKDIR  (Vivado 2024.1 xsim; real XPM library)
# Baseline: the real xpm_fifo_async of axis_cdcsync_v1 at 28:39, 56 phases; one latency per phase (RTL sim has no route skew).
set -e
W=$1; mkdir -p $W; cd $W
H=$(cd "$(dirname "$0")" 2>/dev/null; pwd)
S=/home/projects/slab-qick-zc
xvlog -sv --define NOOP $S/slab/sim/cdc_slip/ts.svh $S/firmware/hdl/fifo_dc_axi_xpm.sv $S/slab/sim/cdc_slip/tb_cdc_slip.sv > xvlog.log
xvlog $XILINX_VIVADO/data/verilog/src/glbl.v >> xvlog.log
xelab -L xpm -debug off tb_cdc_slip glbl -s snap > xelab.log
for k in $(seq 0 55); do
  ph=$(( k * 1669360 / 56 ))
  xsim snap -R -testplusarg phase=$ph 2>&1 | grep "^W " >> lat.txt || true
done
echo done
