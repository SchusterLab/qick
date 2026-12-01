#!/usr/bin/env bash
# Timing limits of the averaging buffer's capture FSMs (avg.sv, buffer.sv). Usage: run.sh WORK_DIR [OFFS_PS ...]
# The Vivado container sees only /home/slab, /opt/xilinx and /tmp, e.g.
#   slab/sim/readout_limits/run.sh /tmp/rolim 1000 0 200
# OFFS_PS: offset of the tProc clock edges against the readout clock (default 1000).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../.." && pwd)"
W="$(mkdir -p "$1" && cd "$1" && pwd)"; shift
cp "$REPO/firmware/ip/axis_avg_buffer/src/avg.sv" "$REPO/firmware/ip/axis_avg_buffer/src/buffer.sv" "$HERE/tb.sv" "$W/"
cat > "$W/sim.sh" <<'EOS'
cd "$(dirname "$0")"
xvlog -sv tb.sv avg.sv buffer.sv > xvlog.log 2>&1 || { grep ERROR xvlog.log; exit 1; }
for o in "$@"; do
  xelab tb -generic_top OFFS=$o -timescale 1ps/1ps -override_timeunit -override_timeprecision -s t$o > xelab$o.log 2>&1 || { grep ERROR xelab$o.log; exit 1; }
  xsim t$o -R > out_$o.txt 2>&1
  echo "OFFS=$o: $(grep -c . out_$o.txt) lines in out_$o.txt"
done
EOS
[ $# -eq 0 ] && set -- 1000
"${VIVADO_SHELL:-/opt/xilinx/vivado-shell}" bash "$W/sim.sh" "$@"
