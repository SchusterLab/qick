#!/usr/bin/env bash
# run_cond_rw.sh WORKDIR: unit bench of the conductor's result word (q2_cond RW = 32 and 16),
# xsim 2024.1; builds cond_rw_test.c with sw/build.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
W=$(mkdir -p "$1" && cd "$1" && pwd)
VSH=${VIVADO_SHELL:-/opt/xilinx/vivado-shell}
bash $HERE/../sw/build.sh $W/prog $HERE/cond_rw_test.c 16
cp $HERE/../hdl/{q2_helper.sv,q2_cond.sv} $HERE/../hdl/riscq/rq_np_zicond_mulreg.v $HERE/tb_cond_rw.sv $W/
$VSH bash -c "cd $W && xvlog -sv tb_cond_rw.sv q2_helper.sv rq_np_zicond_mulreg.v q2_cond.sv > xvlog.log"
for rw in 32 16; do
  $VSH bash -c "cd $W && xelab -debug off -generic_top RW=$rw tb_cond_rw -s c$rw > xelab$rw.log && xsim c$rw -R > xsim$rw.log"
  grep -E "^(BAD|cond|RESULT)" $W/xsim$rw.log
  grep -q "^RESULT ok" $W/xsim$rw.log
done
