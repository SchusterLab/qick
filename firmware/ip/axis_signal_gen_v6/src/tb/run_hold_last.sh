#!/usr/bin/env bash
# Runs tb_hold_last.sv (Vivado xsim) on this tree's signal_gen.v and, if REF is given, on the
# signal_gen.v of git revision REF as well, then compares the parts of the output that must
# not change (every valid word, every idle cycle with stdysel = "zero").
#
#   run_hold_last.sh WORKDIR [REF]       e.g. run_hold_last.sh /tmp/hl upstream/main
#
# Needs xvlog/xelab/xsim on PATH, or VIVADO_SHELL set to a wrapper that provides them.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$HERE/.."
W="${1:?work dir}"; REF="${2:-}"
mkdir -p "$W"

run_one() {   # $1 = dir with signal_gen.v
   local d="$1"
   cp "$SRC/ctrl_sg_v6.sv" "$SRC/latency_reg.v" "$HERE/tb_hold_last.sv" "$d/"
   cat > "$d/sim.sh" <<'EOS'
set -e
cd "$(dirname "$0")"
xvlog -sv latency_reg.v signal_gen.v ctrl_sg_v6.sv tb_hold_last.sv > xvlog.log 2>&1 || { grep -E "ERROR" xvlog.log; exit 1; }
xelab -debug off tb -s snap > xelab.log 2>&1 || { grep -E "ERROR" xelab.log; exit 1; }
xsim snap -R > sim.log 2>&1 || true
grep -E "^(ERROR|RESULT|PASS|FAIL)" sim.log
EOS
   if command -v xvlog > /dev/null; then bash "$d/sim.sh"; else "${VIVADO_SHELL:?xvlog not on PATH and VIVADO_SHELL not set}" bash "$d/sim.sh"; fi
}

mkdir -p "$W/this"
cp "$SRC/signal_gen.v" "$W/this/"
echo "== signal_gen.v of this tree"
run_one "$W/this"

if [ -n "$REF" ]; then
   mkdir -p "$W/ref"
   git -C "$SRC" show "$REF:./signal_gen.v" > "$W/ref/signal_gen.v"
   echo "== signal_gen.v of $REF"
   run_one "$W/ref"
   echo "== valid words and stdysel=zero idle cycles, this tree against $REF"
   if cmp -s "$W/this/trace_valid.txt" "$W/ref/trace_valid.txt"; then
      echo "IDENTICAL ($(wc -l < "$W/this/trace_valid.txt") lines)"
   else
      echo "DIFFERENT"; diff "$W/this/trace_valid.txt" "$W/ref/trace_valid.txt" | head; exit 1
   fi
fi
