#!/usr/bin/env bash
# run.sh WORKDIR: bench of the DDR4 benchmark generator (tb_ddrb.sv), xsim 2024.1, about a minute
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
W=$(mkdir -p "$1" && cd "$1" && pwd)
VSH=${VIVADO_SHELL:-/opt/xilinx/vivado-shell}
cp $HERE/../hdl/ddrb_gen.sv $HERE/../hdl/ddrb_pat.svh $HERE/tb_ddrb.sv $W/   # (the tool container sees the work directory)
$VSH bash -c "cd $W && xvlog -sv ddrb_gen.sv tb_ddrb.sv > xvlog.log && xelab -debug off tb_ddrb -s ddrb > xelab.log && xsim ddrb -R > xsim.log" || { grep -h ERROR $W/*.log; exit 2; }
grep -E "^(ok|BAD|RESULT|     reader)" $W/xsim.log
grep -q "^RESULT ok" $W/xsim.log
