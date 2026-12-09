#!/usr/bin/env bash
# Full dac_zc stage (feat/dac-zc-stage), the minimal dither-only stage (this tree) and the minimal stage before the
# dither fix, side by side, with a reference model of the dither.
# Usage: run.sh WORK_DIR [FULL_REF] [OLD_REF]   (FULL_REF: git ref holding the full stage, default feat/dac-zc-stage;
#        OLD_REF: the minimal stage with the odd-only dither, default e1e083af5)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; REPO="$(cd "$HERE/../../.." && pwd)"
W="$1"; REF="${2:-feat/dac-zc-stage}"; OLD="${3:-e1e083af5}"; VSH="${VIVADO_SHELL:-/opt/xilinx/vivado-shell}"
mkdir -p "$W"
git -C "$REPO" show "$REF:firmware/hdl/dac_zc.v" | sed 's/\bdac_zc_ch\b/dac_zc_ch_full/g; s/\bmodule dac_zc\b/module dac_zc_full/' > "$W/dac_zc_full.v"
git -C "$REPO" show "$OLD:firmware/hdl/dac_zc.v" | sed 's/\bdac_zc_ch\b/dac_zc_ch_old/g; s/\bmodule dac_zc\b/module dac_zc_old/' > "$W/dac_zc_old.v"
cp "$REPO/firmware/hdl/dac_zc.v" "$W/dac_zc_min.v"; cp "$HERE/tb.sv" "$W/"
"$VSH" bash -c "cd '$W' && xvlog dac_zc_full.v dac_zc_min.v dac_zc_old.v > xvlog.log 2>&1 && xvlog -sv tb.sv >> xvlog.log 2>&1 && xelab tb -s snap -timescale 1ps/1ps > xelab.log 2>&1 && xsim snap -R > sim.log 2>&1" \
   || { grep -h ERROR "$W"/*.log | head; exit 1; }
grep -E "PHASE|changed|CHANGED|^ID|^INFO|read-back|MISMATCH|DITHER|^  |values|COUNTS|BYPASS|TOTAL|RESULT" "$W/sim.log"
grep -q "RESULT PASS" "$W/sim.log"
