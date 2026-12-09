#!/usr/bin/env bash
# Runs tb_mf_scale.sv (Vivado xsim) on this tree's matched_filter.vhd with ROUND/FULL_SCALE =
# 0/0, 1/0, 0/1 and 1/1, and, if REF is given, on the matched_filter.vhd of git revision REF
# (default scaling only); then compares the part T traces of the default builds.
#
#   run_mf_scale.sh WORKDIR [REF]       e.g. run_mf_scale.sh /tmp/mf upstream/main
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

prep() {   # $1 = dir with matched_filter.vhd
   local d="$1"
   cp "$HERE/tb_mf_scale.sv" "$SRC/synchronizer_n.vhd" "$SRC/fifo/bram_dp.vhd" "$SRC/data_writer.vhd" "$d/"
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
xvlog -sv tb_mf_scale.sv > xvlog.log 2>&1 || { grep ERROR xvlog.log; exit 1; }
for g in 0_0 1_0 0_1 1_1; do
   r=\${g%_*}; f=\${g#*_}
   xelab --relax tb $LIBS -generic_top MF_ROUND=\$r -generic_top MF_FULL_SCALE=\$f -s snap_\$g > xelab_\$g.log 2>&1 || { grep ERROR xelab_\$g.log; exit 1; }
   mkdir -p \$g; (cd \$g && xsim snap_\$g --xsimdir ../xsim.dir -R > sim.log 2>&1 || true)
   grep -E '^(ERROR|ROUND|CHECK|RESULT|PASS|FAIL)' \$g/sim.log
done"

if [ -n "$REF" ]; then
   mkdir -p "$W/ref"; git -C "$SRC" show "$REF:./matched_filter.vhd" > "$W/ref/matched_filter.vhd"; prep "$W/ref"
   echo "== matched_filter.vhd of $REF"
   run "$W/ref" "$COMPILE
xvlog -sv -d UPSTREAM tb_mf_scale.sv > xvlog.log 2>&1 || { grep ERROR xvlog.log; exit 1; }
xelab --relax tb $LIBS -s snap > xelab.log 2>&1 || { grep ERROR xelab.log; exit 1; }
mkdir -p 0_0; (cd 0_0 && xsim snap --xsimdir ../xsim.dir -R > sim.log 2>&1 || true)
grep -E '^(ERROR|ROUND|CHECK|RESULT|PASS|FAIL)' 0_0/sim.log"
   echo "== part T (random weights, triggers, continuous and strobed valid), every clock, default build of this tree against $REF"
   if cmp -s "$W/this/0_0/trace_t.txt" "$W/ref/0_0/trace_t.txt"; then
      echo "IDENTICAL ($(wc -l < "$W/this/0_0/trace_t.txt") clocks)"
   else
      echo "DIFFERENT"; diff "$W/this/0_0/trace_t.txt" "$W/ref/0_0/trace_t.txt" | head; exit 1
   fi
fi
