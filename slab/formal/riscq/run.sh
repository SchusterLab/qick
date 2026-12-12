#!/bin/bash
# Run riscv-formal checks for one variant. Usage: run.sh RISCV_FORMAL_DIR raw|aln JOBS [check ...]
# (no check names = all). Needs sby/yosys/bitwuzla on PATH (OSS CAD Suite environment).
set -e
RF=$(cd "$1" && pwd); V=$2; J=$3; shift 3
cd "$RF/cores/riscq_$V/checks"
T0=$(date +%s)
nice -n 10 make -k -j"$J" "$@" > make.log 2>&1 || true
echo "wall $(( $(date +%s) - T0 )) s" >> make.log
for s in */status; do printf '%-22s %s\n' "${s%/status}" "$(cat $s)"; done | tee summary.txt
