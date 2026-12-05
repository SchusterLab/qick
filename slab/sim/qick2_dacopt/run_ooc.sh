#!/usr/bin/env bash
# run_ooc.sh WORKDIR [PERIOD] [OPTS]: the sum stage of a two-tone channel at the G clock (default
# 1.860 ns = 537.6 MHz) with OPT 0 and OPT 1; the difference is the options' cost. Wrap in the
# shared lock, niced.
set -e
W=$1; PER=${2:-1.860}; OPTS=${3:-"0 1"}
H=$(cd "$(dirname "$0")" && pwd); HDL=$H/../../../firmware/qick2/hdl
for OPT in $OPTS; do
  D=$W/opt$OPT; mkdir -p $D
  cp $HDL/q2_dacopt.sv $HDL/q2_sum.sv $H/ooc_top.sv $H/ooc.tcl $D/
  /opt/xilinx/vivado-shell bash -c "cd $D && vivado -mode batch -nojournal -log ooc.log -source ooc.tcl -tclargs $D $PER 2 $OPT" > $D/run.out 2>&1
  grep OOC_DONE $D/ooc.log || true
done
