#!/usr/bin/env bash
# Full dac_zc stage (feat/dac-zc-stage) against the minimal dither-only stage (this tree), side by side.
# Usage: run.sh WORK_DIR [FULL_REF]   (FULL_REF: git ref holding the full stage, default feat/dac-zc-stage)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; REPO="$(cd "$HERE/../../.." && pwd)"
W="$1"; REF="${2:-feat/dac-zc-stage}"; VSH="${VIVADO_SHELL:-/opt/xilinx/vivado-shell}"
mkdir -p "$W"
git -C "$REPO" show "$REF:firmware/hdl/dac_zc.v" | sed 's/\bdac_zc_ch\b/dac_zc_ch_full/g; s/\bmodule dac_zc\b/module dac_zc_full/' > "$W/dac_zc_full.v"
cp "$REPO/firmware/hdl/dac_zc.v" "$W/dac_zc_min.v"; cp "$HERE/tb.sv" "$W/"
"$VSH" bash -c "cd '$W' && xvlog dac_zc_full.v dac_zc_min.v > xvlog.log 2>&1 && xvlog -sv tb.sv >> xvlog.log 2>&1 && xelab tb -s snap -timescale 1ps/1ps > xelab.log 2>&1 && xsim snap -R > sim.log 2>&1" \
   || { grep -h ERROR "$W"/*.log | head; exit 1; }
grep -E "PHASE|changed|CHANGED|^ID|^INFO|read-back|MISMATCH|TOTAL|RESULT" "$W/sim.log"
grep -q "RESULT PASS" "$W/sim.log"
