#!/usr/bin/env bash
# run_q2sys_tz.sh WORKDIR: unit bench of q2_sys's time-zero flag copies (tb_q2sys_tz.sv), xsim 2024.1
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
W=$(mkdir -p "$1" && cd "$1" && pwd)
VSH=${VIVADO_SHELL:-/opt/xilinx/vivado-shell}
cp $HERE/../hdl/q2_sys.sv $HERE/tb_q2sys_tz.sv $W/   # (the tool container sees the work directory)
$VSH bash -c "cd $W && xvlog -sv q2_sys.sv tb_q2sys_tz.sv > xvlog.log && xelab -debug off tb_q2sys_tz -s tz > xelab.log && xsim tz -R > xsim.log"
grep -E "^(BAD|q2_sys|RESULT)" $W/xsim.log
grep -q "^RESULT ok" $W/xsim.log
