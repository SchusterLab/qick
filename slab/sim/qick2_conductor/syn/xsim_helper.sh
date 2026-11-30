#!/usr/bin/env bash
# Run tb/tb_q2_helper.sv in Vivado's xsim (niced): xsim_helper.sh WORKDIR
# The sources are copied into WORKDIR (Vivado's shell may not see the worktree).
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
W=$1; mkdir -p $W
cp $HERE/rtl/q2_helper.sv $HERE/tb/tb_q2_helper.sv $W/
nice -n 15 /opt/xilinx/vivado-shell bash -c "cd $W && \
  xvlog -sv q2_helper.sv tb_q2_helper.sv > xvlog.log 2>&1 && \
  xelab -debug off tb_q2_helper -s tbh > xelab.log 2>&1 && \
  xsim tbh -R > xsim.log 2>&1"
grep -E "checks|PASS|FAIL|ERROR" $W/xsim.log
