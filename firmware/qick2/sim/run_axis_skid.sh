#!/usr/bin/env bash
# run_axis_skid.sh WORKDIR: unit bench of q2_axis_skid (tb_axis_skid.sv), xsim 2024.1
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
W=$(mkdir -p "$1" && cd "$1" && pwd)
VSH=${VIVADO_SHELL:-/opt/xilinx/vivado-shell}
cp $HERE/../hdl/q2_axis_skid.sv $HERE/tb_axis_skid.sv $W/   # (the tool container sees the work directory)
$VSH bash -c "cd $W && xvlog -sv q2_axis_skid.sv tb_axis_skid.sv > xvlog.log && xelab -debug off tb_axis_skid -s skid > xelab.log && xsim skid -R > xsim.log"
grep -E "^(BAD|skid|RESULT)" $W/xsim.log
grep -q "^RESULT ok" $W/xsim.log
