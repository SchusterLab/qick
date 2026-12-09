#!/usr/bin/env bash
# Runs tb_status.sv (Vivado xsim) on this tree's axis_avg_buffer and, if REF is given, on the
# axis_avg_buffer sources of git revision REF; then compares the memory-write traces.
#
#   run_status.sh WORKDIR [REF]       e.g. run_status.sh /tmp/st upstream/main
#
# Needs xvhdl/xvlog/xelab/xsim on PATH (with XILINX_VIVADO set), or VIVADO_SHELL set to a
# wrapper that provides them.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$HERE/.."
W="${1:?work dir}"; REF="${2:-}"
mkdir -p "$W"
FILES="synchronizer_n.vhd fifo/bram_dp.vhd fifo/bram_simple_dp.vhd fifo/fifo.vhd fifo/fifo_axi.vhd fifo/rd2axi.vhd
       data_reader.vhd axi_slv_avg_buf.vhd avg.sv buffer.sv avg_top.v buffer_top.v avg_buffer.v axis_avg_buffer.v"

run_one() {   # $1 = dir with the sources (flat)
   local d="$1"
   cp "$HERE/tb_status.sv" "$SRC/../../../hdl/fifo_dc_axi_xpm.sv" "$d/"
   cat > "$d/sim.sh" <<'EOS'
set -e
cd "$(dirname "$0")"
xvlog "$XILINX_VIVADO/data/verilog/src/glbl.v" > xvlog_glbl.log 2>&1
xvhdl --2008 synchronizer_n.vhd bram_dp.vhd bram_simple_dp.vhd fifo.vhd fifo_axi.vhd rd2axi.vhd data_reader.vhd axi_slv_avg_buf.vhd > xvhdl.log 2>&1 || { grep ERROR xvhdl.log; exit 1; }
xvlog -sv fifo_dc_axi_xpm.sv avg.sv buffer.sv avg_top.v buffer_top.v avg_buffer.v axis_avg_buffer.v tb_status.sv > xvlog.log 2>&1 || { grep ERROR xvlog.log; exit 1; }
xelab --relax -L xpm -timescale 1ns/1ps tb glbl -s snap > xelab.log 2>&1 || { grep ERROR xelab.log; exit 1; }
xsim snap -R > sim.log 2>&1 || true
grep -E "^(ERROR|STATUS|RESULT|PASS|FAIL)" sim.log
EOS
   if command -v xvlog > /dev/null; then bash "$d/sim.sh"; else "${VIVADO_SHELL:?xvlog not on PATH and VIVADO_SHELL not set}" bash "$d/sim.sh"; fi
}

mkdir -p "$W/this"; for f in $FILES; do cp "$SRC/$f" "$W/this/"; done
echo "== axis_avg_buffer of this tree"; run_one "$W/this"
if [ -n "$REF" ]; then
   mkdir -p "$W/ref"; for f in $FILES; do git -C "$SRC" show "$REF:./$f" > "$W/ref/$(basename "$f")"; done
   echo "== axis_avg_buffer of $REF"; run_one "$W/ref"
   echo "== memory writes of both buffers, every readout clock, this tree against $REF"
   if cmp -s "$W/this/trace.txt" "$W/ref/trace.txt"; then
      echo "IDENTICAL ($(wc -l < "$W/this/trace.txt") clocks, $(grep -c 'avg we 1' "$W/this/trace.txt") accumulated and $(grep -c 'buf we 1' "$W/this/trace.txt") decimated writes)"
   else
      echo "DIFFERENT"; diff "$W/this/trace.txt" "$W/ref/trace.txt" | head; exit 1
   fi
fi
