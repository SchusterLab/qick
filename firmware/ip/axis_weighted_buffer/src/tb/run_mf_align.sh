#!/usr/bin/env bash
# Runs tb_mf_align.sv (Vivado xsim) on this tree's matched_filter.vhd with ALIGN = 0 and 1,
# and, if REF is given, on the matched_filter.vhd of git revision REF; then compares the part T
# traces of ALIGN = 0 and REF.
#
#   run_mf_align.sh WORKDIR [REF]       e.g. run_mf_align.sh /tmp/mfa upstream/main
#
# dsp_macro_0: tb/dsp_macro_0_model.vhd, or set DSP_MODEL to the simulation wrapper Vivado
# generates for src/dsp_macro_0/dsp_macro_0.xci (generate_target simulation) to use Vivado's
# own model of the core.
# Needs xvhdl/xvlog/xelab/xsim on PATH, or VIVADO_SHELL set to a wrapper that provides them.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$HERE/.."
W="${1:?work dir}"; REF="${2:-}"
mkdir -p "$W"
LIBS=""
if [ -n "${DSP_MODEL:-}" ]; then
   LIBS="-L dsp_macro_v1_0_6 -L xbip_dsp48_wrapper_v3_0_6 -L xbip_pipe_v3_0_9 -L xbip_utils_v3_0_13 -L unisims_ver -L unisim"
fi

# The plain path uses this IP's buffer.sv; check that axis_avg_buffer's has the same logic.
strip() { grep -v '^\s*//' "$1" | sed 's://.*$::' | tr -d ' \t' | grep .; }
if diff <(strip "$SRC/buffer.sv") <(strip "$SRC/../../axis_avg_buffer/src/buffer.sv") > /dev/null; then
   echo "buffer.sv: same logic in axis_weighted_buffer and axis_avg_buffer"
else
   echo "buffer.sv differs between axis_weighted_buffer and axis_avg_buffer"; exit 1
fi

prep() {   # $1 = dir with matched_filter.vhd
   local d="$1"
   cp "$HERE/tb_mf_align.sv" "$SRC/buffer.sv" "$SRC/synchronizer_n.vhd" "$SRC/fifo/bram_dp.vhd" "$SRC/data_writer.vhd" "$d/"
   cp "${DSP_MODEL:-$HERE/dsp_macro_0_model.vhd}" "$d/dsp_macro_0.vhd"
}

run() {   # $1 = dir, $2 = sim script body
   printf 'set -e\ncd "$(dirname "$0")"\n%s\n' "$2" > "$1/sim.sh"
   if command -v xvlog > /dev/null; then bash "$1/sim.sh"; else "${VIVADO_SHELL:?xvlog not on PATH and VIVADO_SHELL not set}" bash "$1/sim.sh"; fi
}

COMPILE='xvhdl dsp_macro_0.vhd > xvhdl_dsp.log 2>&1 || { grep ERROR xvhdl_dsp.log; exit 1; }
xvhdl --2008 synchronizer_n.vhd bram_dp.vhd data_writer.vhd matched_filter.vhd > xvhdl.log 2>&1 || { grep ERROR xvhdl.log; exit 1; }'

mkdir -p "$W/this"; cp "$SRC/matched_filter.vhd" "$W/this/"; prep "$W/this"
echo "== matched_filter.vhd of this tree"
run "$W/this" "$COMPILE
xvlog -sv buffer.sv tb_mf_align.sv > xvlog.log 2>&1 || { grep ERROR xvlog.log; exit 1; }
for a in 0 1; do
   xelab --relax tb $LIBS -generic_top MF_ALIGN=\$a -s snap_\$a > xelab_\$a.log 2>&1 || { grep ERROR xelab_\$a.log; exit 1; }
   mkdir -p a\$a; (cd a\$a && xsim snap_\$a --xsimdir ../xsim.dir -R > sim.log 2>&1 || true)
   echo \"-- ALIGN=\$a\"
   grep -E '^(ERROR|W |K |RESULT|PASS|FAIL)' a\$a/sim.log
done"

if [ -n "$REF" ]; then
   mkdir -p "$W/ref"; git -C "$SRC" show "$REF:./matched_filter.vhd" > "$W/ref/matched_filter.vhd"; prep "$W/ref"
   echo "== matched_filter.vhd of $REF"
   run "$W/ref" "$COMPILE
xvlog -sv -d UPSTREAM buffer.sv tb_mf_align.sv > xvlog.log 2>&1 || { grep ERROR xvlog.log; exit 1; }
xelab --relax tb $LIBS -s snap > xelab.log 2>&1 || { grep ERROR xelab.log; exit 1; }
mkdir -p a0; (cd a0 && xsim snap --xsimdir ../xsim.dir -R > sim.log 2>&1 || true)
grep -E '^(ERROR|W |K |RESULT|PASS|FAIL)' a0/sim.log"
   echo "== part T (random weights, triggers, continuous and strobed valid), every clock, ALIGN = 0 of this tree against $REF"
   if cmp -s "$W/this/a0/trace_t.txt" "$W/ref/a0/trace_t.txt"; then
      echo "IDENTICAL ($(wc -l < "$W/this/a0/trace_t.txt") clocks)"
   else
      echo "DIFFERENT"; diff "$W/this/a0/trace_t.txt" "$W/ref/a0/trace_t.txt" | head; exit 1
   fi
fi
