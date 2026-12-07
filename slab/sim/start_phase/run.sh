#!/usr/bin/env bash
# Start-phase latency bench (2026-12-07): does the pulse-to-window latency depend on where time zero falls in the
# 28-t_clk common period of the clocks, and does TIME_SYNC_PERIOD freeze it per load?
# tProc (lab RTL) -> wave port 0 -> fifo_dc_axi_xpm (as axis_cdcsync_v1, t_clk 430.08 -> gen 599.04 MHz) and trigger
# port 10 -> synchronizer_n N=2 (as the avg/weighted buffer, adc 307.2 MHz). Clocks phase-locked, exact in fs.
# Four sets of gen/adc clock phases ("loads"); for TIME_SYNC 28 the reset release is stepped over 28 t_clk, for
# TIME_SYNC 0 the PROC_START time. Prints, per load and mode, the latency averaged over the 28 pulse tick phases for
# each position z (trigger t_clk residue). Usage: run.sh WORK_DIR [PARALLEL]
# Note: parallel xsim runs must not share one snapshot directory (they mix up their plusargs); each run gets a copy.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; REPO="$(cd "$HERE/../../.." && pwd)"
W="$1"; NP="${2:-6}"; VSH="${VIVADO_SHELL:-/opt/xilinx/vivado-shell}"
mkdir -p "$W/src"
L=firmware/ip/qick_processor/src
cp "$REPO/$L"/*.sv "$REPO/$L"/*.svh "$REPO/$L"/*.v "$REPO/$L"/axi_slv_qproc.vhd "$W/src/"; rm -f "$W/src/axis_qick_processor.sv"
cp "$REPO/firmware/hdl/fifo_dc_axi_xpm.sv" "$REPO/firmware/ip/axis_avg_buffer/src/synchronizer_n.vhd" "$W/src/"
cp "$HERE/tb.sv" "$W/"
cat > "$W/compile.sh" <<'EOS'
set -e
cd "$(dirname "$0")"
for TSP in 28 0; do
xvlog -sv --relax -d LAB -d TSP=$TSP -i src src/_qproc_ips.sv src/qproc_*.sv src/qcore_*.sv src/qick_processor.sv src/fifo_dc_axi_xpm.sv tb.sv \
   src/qcore_mem.v src/qproc_mem_ctrl.v src/mem_rw.v src/data_mem_ctrl.v src/axis_read.v src/axis_write.v \
   "$XILINX_VIVADO/data/verilog/src/glbl.v" > xvlog$TSP.log 2>&1 || { grep ERROR xvlog$TSP.log | head; exit 1; }
xvhdl src/axi_slv_qproc.vhd src/synchronizer_n.vhd > xvhdl.log 2>&1 || { grep ERROR xvhdl.log | head; exit 1; }
xelab --relax tb glbl -L xpm -L unisims_ver -L unimacro_ver -timescale 1fs/1fs -override_timeunit -override_timeprecision -s snap$TSP > xelab$TSP.log 2>&1 || { grep ERROR xelab$TSP.log | head; exit 1; }
done
EOS
"$VSH" bash "$W/compile.sh"
PYTHONPATH="$REPO/qick_lib" "$REPO/.venv/bin/python" "$HERE/make_prog.py" "$W/prog"
T=2325180; PH=("300000 700000" "1111111 2222222" "1500000 150000" "777777 3000000")
for l in 0 1 2 3; do read -r g a <<< "${PH[$l]}"
 for ts in 28 0; do for j in $(seq 0 27); do
  r="$W/runs/ts${ts}_l${l}_j$j"; mkdir -p "$r"; cp "$W"/prog/*.mem "$r/"; rm -rf "$r/xsim.dir"; cp -r "$W/xsim.dir" "$r/xsim.dir"
  if [ $ts = 28 ]; then args="-testplusarg REL=$((j*T + T/3))"; else args="-testplusarg PHP=$((j*T + T/3)) -testplusarg SD=$((j*T))"; fi
  echo "cd $r && xsim snap$ts -R --xsimdir $r/xsim.dir -testplusarg PHG=$g -testplusarg PHA=$a $args > sim.log 2>&1"
 done; done; done > "$W/cmds.txt"
"$VSH" bash -c "xargs -P $NP -I{} bash -c '{}' < '$W/cmds.txt'"
cd "$W" && "$REPO/.venv/bin/python" "$HERE/analyze.py"
