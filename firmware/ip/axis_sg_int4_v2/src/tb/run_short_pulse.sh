#!/usr/bin/env bash
# Runs tb_short_pulse.sv (Vivado xsim) on this tree's ctrl.sv and, if REF is given, on the
# ctrl.sv of git revision REF as well; then runs part B alone (pulses of 3 clocks or more) on
# both and compares the traces.
#
#   run_short_pulse.sh WORKDIR [REF]       e.g. run_short_pulse.sh /tmp/sp upstream/main
#
# Needs xvlog/xelab/xsim on PATH, or VIVADO_SHELL set to a wrapper that provides them.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$HERE/.."
W="${1:?work dir}"; REF="${2:-}"
mkdir -p "$W"

run_one() {   # $1 = dir with ctrl.sv
   local d="$1"
   cp "$HERE/tb_short_pulse.sv" "$d/"
   cat > "$d/sim.sh" <<'EOS'
set -e
cd "$(dirname "$0")"
xvlog -sv ctrl.sv tb_short_pulse.sv > xvlog.log 2>&1 || { grep -E "ERROR" xvlog.log; exit 1; }
xelab -debug off tb -s snap > xelab.log 2>&1 || { grep -E "ERROR" xelab.log; exit 1; }
xsim snap -R > sim.log 2>&1 || true
grep -E "^(ERROR|PART|RESULT|PASS|FAIL)" sim.log
mkdir -p b && cd b && xsim snap --xsimdir ../xsim.dir -R -testplusarg ONLY_B > sim.log 2>&1 || true
grep -E "^(RESULT|PASS|FAIL)" sim.log | sed 's/^/part B alone: /'
EOS
   if command -v xvlog > /dev/null; then bash "$d/sim.sh"; else "${VIVADO_SHELL:?xvlog not on PATH and VIVADO_SHELL not set}" bash "$d/sim.sh"; fi
}

mkdir -p "$W/this"; cp "$SRC/ctrl.sv" "$W/this/"
echo "== ctrl.sv of this tree"; run_one "$W/this"
if [ -n "$REF" ]; then
   mkdir -p "$W/ref"; git -C "$SRC" show "$REF:./ctrl.sv" > "$W/ref/ctrl.sv"
   echo "== ctrl.sv of $REF"; run_one "$W/ref"
   echo "== part B (3 clocks or more), every clock, this tree against $REF"
   if cmp -s "$W/this/b/trace_b.txt" "$W/ref/b/trace_b.txt"; then
      echo "IDENTICAL ($(wc -l < "$W/this/b/trace_b.txt") clocks)"
   else
      echo "DIFFERENT"; diff "$W/this/b/trace_b.txt" "$W/ref/b/trace_b.txt" | head; exit 1
   fi
fi
