#!/usr/bin/env bash
# t0-reset simulation of the tProc v2 (lab sources, with the late flag): the library's phase resets at T0 for
# phase_ref='t0' channels, then the shots. Prints every push into wave ports 0 and 4 (entry time, t_clk at the push,
# lead = entry - push) and the late flag; fails if any entry has a lead below 10 or the late flag is set.
# Usage: run.sh WORK_DIR [NAME:ROS ...]   e.g. run.sh /tmp/w n1:0 n3:1,2,0
# Reproduce the bug of 2026-12-07 (T0 = 28 cycles, before the fix; library refuses it now, so this needs the old
# T0 forced): T0=28 run.sh WORK_DIR old:0  -> leads -33/-39, late flag on port 0. The make_prog step then fails to
# compile on a fixed library, which is the regression check on the library side.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../.." && pwd)"
W="$1"; shift || true
CASES=("$@")
[ ${#CASES[@]} -gt 0 ] || CASES=(n1:0 n2:1,0 n3:1,2,0)
VSH="${VIVADO_SHELL:-/opt/xilinx/vivado-shell}"
mkdir -p "$W/src"
L=firmware/ip/qick_processor/src
cp "$REPO/$L"/*.sv "$REPO/$L"/*.svh "$REPO/$L"/*.v "$REPO/$L"/axi_slv_qproc.vhd "$W/src/"
rm -f "$W/src/axis_qick_processor.sv"
cp "$HERE/tb.sv" "$W/"
cat > "$W/compile.sh" <<EOS
set -e
cd "\$(dirname "\$0")"
xvlog -sv --relax -d LAB -i src src/_qproc_ips.sv src/qproc_*.sv src/qcore_*.sv src/qick_processor.sv tb.sv \
   src/qcore_mem.v src/qproc_mem_ctrl.v src/mem_rw.v src/data_mem_ctrl.v src/axis_read.v src/axis_write.v \
   "\$XILINX_VIVADO/data/verilog/src/glbl.v" > xvlog.log 2>&1 || { grep -E "ERROR" xvlog.log | head; exit 1; }
xvhdl src/axi_slv_qproc.vhd > xvhdl.log 2>&1 || { grep ERROR xvhdl.log | head; exit 1; }
xelab --relax tb glbl -L xpm -L unisims_ver -L unimacro_ver -timescale 1ps/1ps -override_timeunit -override_timeprecision -s snap > xelab.log 2>&1 || { grep ERROR xelab.log | head; exit 1; }
EOS
"$VSH" bash "$W/compile.sh"
fail=0
for c in "${CASES[@]}"; do
    IFS=: read -r name ros <<< "$c"
    d="$W/$name"; mkdir -p "$d"
    PYTHONPATH="$REPO/qick_lib" "$REPO/.venv/bin/python" "$HERE/make_prog.py" "$d" "$ros" 3 > "$d/make_prog.log" 2>&1 \
        || { echo "== $name (readouts $ros): does not compile"; tail -3 "$d/make_prog.log"; fail=1; continue; }
    "$VSH" bash -c "cd '$d' && xsim snap -R --xsimdir '$W/xsim.dir' -testplusarg RUN_NS=9000 > sim.log 2>&1"
    echo "== $name (readouts $ros)"; grep -E "PUSH|LATEFLAG|END" "$d/sim.log"
    if grep -q LATEFLAG "$d/sim.log" || grep -E "PUSH" "$d/sim.log" | awk -F'lead=' '$2 < 10 {bad=1} END {exit !bad}'; then
        echo "   FAIL: late"; fail=1
    else
        echo "   PASS: every entry pushed at least 10 t_clk ahead, no late flag"
    fi
done
exit $fail
