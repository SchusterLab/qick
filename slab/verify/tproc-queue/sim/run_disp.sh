#!/usr/bin/env bash
# Dispatcher-alone xsim bench (tb_disp.sv): replays vectors from the Lean model.
# Usage: run_disp.sh WORK_DIR VECTORS [OUT]
#   WORK_DIR must be visible in the Vivado container (under /home/slab or /tmp).
#   UPSTREAM_RDEN=1: simulate the trigger/data FIFO read enable as upstream has it
#   (gated by time_en_r), to show the double dispatch it causes.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../../.." && pwd)"
W="$1"; V="$2"; OUT="${3:-$W/out.txt}"
VSH="${VIVADO_SHELL:-/opt/xilinx/vivado-shell}"
S="$REPO/firmware/ip/qick_processor/src"
mkdir -p "$W/src"
cp "$S"/_qproc_ips.sv "$S"/_qproc_defines.svh "$S"/qproc_dispatcher.sv "$W/src/"
if [ "${UPSTREAM_RDEN:-0}" = 1 ]; then
  sed -i "s/\.rd_en_i    ( 1'b1         ) ,/.rd_en_i    ( time_en_r    ) ,/" "$W/src/qproc_dispatcher.sv"
  grep -c "rd_en_i    ( time_en_r" "$W/src/qproc_dispatcher.sv" >/dev/null
fi
cp "$HERE/tb_disp.sv" "$W/tb.sv"
cp "$V" "$W/vectors.txt"
cat > "$W/sim.sh" <<'EOS'
set -e
cd "$(dirname "$0")"
xvlog -sv --relax -i src src/_qproc_ips.sv src/qproc_dispatcher.sv tb.sv \
   "$XILINX_VIVADO/data/verilog/src/glbl.v" > xvlog.log 2>&1 || { grep -E "ERROR" xvlog.log | head; exit 1; }
xelab --relax tb glbl -L xpm -L unisims_ver -timescale 1ps/1ps -override_timeunit -override_timeprecision -s snap > xelab.log 2>&1 || { grep ERROR xelab.log | head; exit 1; }
xsim snap -R > sim.log 2>&1
EOS
"$VSH" bash "$W/sim.sh"
[ "$OUT" = "$W/out.txt" ] || cp "$W/out.txt" "$OUT"
grep -cE "^RUN" "$W/out.txt" | sed 's/^/runs simulated: /'
