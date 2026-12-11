#!/usr/bin/env bash
# Stale push across a core reset, checked in xsim on the real sources.
# Usage: run.sh WORK_DIR [N] [ABORT_NS]
# Program: slab/sim/fifo_overflow/make_prog.py with N readouts, 1 us spacing,
# so the core pauses on nearly full queues; the first run is stopped after
# ABORT_NS, then started again (PROC_STOP, PROC_START). WORK_DIR must be
# visible inside the Vivado container (e.g. under /home/slab or /tmp).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../../.." && pwd)"
FO="$REPO/slab/sim/fifo_overflow"
W="$1"; N="${2:-500}"; ABORT="${3:-30000}"
VSH="${VIVADO_SHELL:-/opt/xilinx/vivado-shell}"
PY="${PYTHON:-$REPO/.venv/bin/python}"
S="$REPO/firmware/ip/qick_processor/src"
mkdir -p "$W/src" "$W/run"
cp "$S"/*.sv "$S"/*.svh "$S"/*.v "$S"/axi_slv_qproc.vhd "$W/src/"
rm -f "$W/src/axis_qick_processor.sv"
cp "$HERE/tb_stale.sv" "$W/tb.sv"
cat > "$W/compile.sh" <<'EOS'
set -e
cd "$(dirname "$0")"
xvlog -sv --relax -i src src/_qproc_ips.sv src/qproc_*.sv src/qcore_*.sv src/qick_processor.sv tb.sv \
   src/qcore_mem.v src/qproc_mem_ctrl.v src/mem_rw.v src/data_mem_ctrl.v src/axis_read.v src/axis_write.v \
   "$XILINX_VIVADO/data/verilog/src/glbl.v" > xvlog.log 2>&1 || { grep -E "ERROR" xvlog.log | head; exit 1; }
xvhdl src/axi_slv_qproc.vhd > xvhdl.log 2>&1 || { grep ERROR xvhdl.log | head; exit 1; }
xelab --relax tb glbl -L xpm -L unisims_ver -L unimacro_ver -timescale 1ps/1ps -override_timeunit -override_timeprecision -s snap > xelab.log 2>&1 || { grep ERROR xelab.log | head; exit 1; }
EOS
"$VSH" bash "$W/compile.sh"
"$PY" "$FO/make_prog.py" "$W/run" "$N" 1 1 0 > "$W/run/make_prog.log"
cat > "$W/run/sim.sh" <<EOS
cd "$W/run" && xsim snap -R --xsimdir "$W/xsim.dir" -testplusarg CFG=0 -testplusarg RESTART=1 -testplusarg ABORT_NS=$ABORT -testplusarg RUN_NS=20000 > sim.log 2>&1
EOS
"$VSH" bash "$W/run/sim.sh" || true
grep -E "HELD|STALE|RESULT|ERROR|Fatal" "$W/run/sim.log"
