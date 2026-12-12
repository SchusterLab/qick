#!/bin/bash
# Sanity check that the RVFI wiring is not vacuous: plant a bug in a copy of the core and
# expect the named check to fail. Usage: mutate.sh RISCV_FORMAL_DIR
# Needs cores/riscq_$MAIN and cores/riscq_$ALT from setup.sh (defaults alnleg, altops;
# MAIN=memaln ALT=memaltops for the fixed core).
set -e
RF=$(cd "$1" && pwd)
mut() { # name sed-expression checks...   (BASE=variant to copy, default alnleg)
  local n=$1 e=$2 b=${BASE:-${MAIN:-alnleg}}; shift 2
  local d=$RF/cores/riscq_mut_$n
  rm -rf "$d"; cp -r "$RF/cores/riscq_$b" "$d"; rm -rf "$d/checks"
  sed -i "$e" "$d/rq_np_zicond_mulreg_rvfi.v"
  if cmp -s "$d/rq_np_zicond_mulreg_rvfi.v" "$RF/cores/riscq_$b/rq_np_zicond_mulreg_rvfi.v"; then echo "mutation $n did not apply"; exit 1; fi
  (cd "$d" && python3 ../../checks/genchecks.py > /dev/null)
  (cd "$d/checks" && nice -n 10 make -k -j4 "$@" > make.log 2>&1 || true
   for c in "$@"; do echo "mutant $n: $c $(cat $c/status)"; done)
}
# OR computed as XOR (the mutation the lock-step tests did not catch)
mut or_xor 's/IntAluPlugin_logic_alu_result = (pipeline_ctrl4_down_Execute_SRC1 | pipeline_ctrl4_down_Execute_SRC2);/IntAluPlugin_logic_alu_result = (pipeline_ctrl4_down_Execute_SRC1 ^ pipeline_ctrl4_down_Execute_SRC2);/' insn_or_ch0 insn_ori_ch0 &
# rs2 never takes the distance-2 forward
mut no_fwd_rs2 's/((RegFilePlugin_logic_forward_srcB_valid \&\& (pipeline_ctrl3_down_Decode_RS2 != 5.h0))/((1'"'"'b0 \&\& (pipeline_ctrl3_down_Decode_RS2 != 5'"'"'h0))/' reg_ch0 &
# ALTOPS build: the multiplier returns the wrong half of its product register
BASE=${ALT:-altops} mut altops_swap 's/MulPlugin_logic_mul_high ? {r, ~r} : {~r, r}/MulPlugin_logic_mul_high ? {~r, r} : {r, ~r}/' insn_mul_ch0 insn_mulhu_ch0 &
wait
