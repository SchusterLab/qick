#!/usr/bin/env bash
# Loop-lead simulation of the tProc v2: for each shot of an AveragerProgramV2, how many t_clk before its time the
# core pushes the readout config at the top of the body (PUSH ... lead=), and when it leaves the port (OUT).
# On time, OUT = entry + 4. Usage: run.sh WORK_DIR [stock|lab] [NAME:FINAL_DELAY_US:T_RO_US ...]
# "stock" simulates upstream/main's qick_processor (git archive), "lab" this checkout's (with the late flag).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../.." && pwd)"
W="$1"; V="${2:-lab}"; shift 2 || true
CASES=("$@")
[ ${#CASES[@]} -gt 0 ] || CASES=(fd0:0:0 fd005:0.05:0 fd01:0.1:0 fd1:1:0 ro05:0:0.5)
VSH="${VIVADO_SHELL:-/opt/xilinx/vivado-shell}"
mkdir -p "$W/src"
L=firmware/ip/qick_processor/src
if [ "$V" = stock ]; then
    git -C "$REPO" archive upstream/main "$L" | tar -x -C "$W/src" --strip-components=4
    DEF=""
else
    cp "$REPO/$L"/*.sv "$REPO/$L"/*.svh "$REPO/$L"/*.v "$REPO/$L"/axi_slv_qproc.vhd "$W/src/"
    DEF="-d LAB"
fi
rm -f "$W/src/axis_qick_processor.sv"
cp "$HERE/tb.sv" "$W/"
cat > "$W/compile.sh" <<EOS
set -e
cd "\$(dirname "\$0")"
xvlog -sv --relax $DEF -i src src/_qproc_ips.sv src/qproc_*.sv src/qcore_*.sv src/qick_processor.sv tb.sv \
   src/qcore_mem.v src/qproc_mem_ctrl.v src/mem_rw.v src/data_mem_ctrl.v src/axis_read.v src/axis_write.v \
   "\$XILINX_VIVADO/data/verilog/src/glbl.v" > xvlog.log 2>&1 || { grep -E "ERROR" xvlog.log | head; exit 1; }
xvhdl src/axi_slv_qproc.vhd > xvhdl.log 2>&1 || { grep ERROR xvhdl.log | head; exit 1; }
xelab --relax tb glbl -L xpm -L unisims_ver -L unimacro_ver -timescale 1ps/1ps -override_timeunit -override_timeprecision -s snap > xelab.log 2>&1 || { grep ERROR xelab.log | head; exit 1; }
EOS
"$VSH" bash "$W/compile.sh"
for c in "${CASES[@]}"; do
    IFS=: read -r name fd tro <<< "$c"
    d="$W/$name"; mkdir -p "$d"
    PYTHONPATH="$REPO/qick_lib" "$REPO/.venv/bin/python" "$HERE/make_prog.py" "$d" "$fd" "$tro" > "$d/make_prog.log" 2>&1
    "$VSH" bash -c "cd '$d' && xsim snap -R --xsimdir '$W/xsim.dir' -testplusarg RUN_NS=14000 > sim.log 2>&1"
    echo "== $name (final_delay $fd us, entry at $tro us)"; grep -E "PUSH|OUT|LATEFLAG" "$d/sim.log"
done
