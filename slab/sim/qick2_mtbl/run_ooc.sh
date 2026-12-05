#!/usr/bin/env bash
# run_ooc.sh WORKDIR NT NS N [PERIOD]: copies the sources and runs ooc.tcl (pipeline options as the
# step-3 configurations: PIPE_IN 1, PIPE_PH 1, PIPE_DSP 2, PIPE_OUT 1). Wrap in the shared lock, niced.
set -e
W=$1; NT=$2; NS=$3; N=$4; PER=${5:-1.860}
H=$(cd "$(dirname "$0")" && pwd); FW=$H/../../../firmware
mkdir -p "$W"
cp $FW/ip/axis_signal_gen_v6/src/{synchronizer_n.vhd,data_writer.vhd} $FW/ip/axis_sg_b_v1/src/{cand_gen_pkg.sv,cand_gen_core.sv} \
   $FW/qick2/hdl/{q2_mtbl_top.sv,q2_hb2x.sv,q2_mtbl_coef.svh} $FW/hdl/{fifo_xpm.sv,fifo_dc_axi_xpm.sv} $H/ooc.tcl "$W"/
/opt/xilinx/vivado-shell bash -c "cd $W && vivado -mode batch -nojournal -log ooc.log -source ooc.tcl -tclargs $W $PER $NT $NS $N 1 1 2 1"
