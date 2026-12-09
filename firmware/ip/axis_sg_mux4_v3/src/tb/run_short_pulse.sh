#!/usr/bin/env bash
# Runs tb_short_pulse.sv (Vivado xsim) on the ctrl.sv (with its latency_reg.v) of each of
# axis_sg_mux4_v1 axis_sg_mux4_v2 axis_sg_mux4_v3 in this tree and, if REF is given, on the files of git revision REF as well; then
# runs part B alone (pulses of 3 clocks or more) on both and compares the traces.
#
#   run_short_pulse.sh WORKDIR [REF]       e.g. run_short_pulse.sh /tmp/sp upstream/main
#
# Needs xvlog/xelab/xsim on PATH, or VIVADO_SHELL set to a wrapper that provides them.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
IPS="$HERE/../../.."
W="${1:?work dir}"; REF="${2:-}"
mkdir -p "$W"

run_one() {   # $1 = dir with ctrl.sv and latency_reg.v
   local d="$1"
   cp "$HERE/tb_short_pulse.sv" "$d/"
   cat > "$d/sim.sh" <<'EOS'
set -e
cd "$(dirname "$0")"
xvlog -sv latency_reg.v ctrl.sv tb_short_pulse.sv > xvlog.log 2>&1 || { grep -E "ERROR" xvlog.log; exit 1; }
xelab -debug off tb -s snap > xelab.log 2>&1 || { grep -E "ERROR" xelab.log; exit 1; }
xsim snap -R > sim.log 2>&1 || true
grep -E "^(ERROR|PART|RESULT|PASS|FAIL)" sim.log
mkdir -p b && cd b && xsim snap --xsimdir ../xsim.dir -R -testplusarg ONLY_B > sim.log 2>&1 || true
grep -E "^(RESULT|PASS|FAIL)" sim.log | sed 's/^/part B alone: /'
EOS
   if command -v xvlog > /dev/null; then bash "$d/sim.sh"; else "${VIVADO_SHELL:?xvlog not on PATH and VIVADO_SHELL not set}" bash "$d/sim.sh"; fi
}

status=0
for ip in axis_sg_mux4_v1 axis_sg_mux4_v2 axis_sg_mux4_v3; do
   mkdir -p "$W/$ip/this"; cp "$IPS/$ip/src/ctrl.sv" "$IPS/$ip/src/latency_reg.v" "$W/$ip/this/"
   echo "== $ip ctrl.sv of this tree"; run_one "$W/$ip/this"
   if [ -n "$REF" ]; then
      mkdir -p "$W/$ip/ref"
      git -C "$IPS/$ip/src" show "$REF:./ctrl.sv" > "$W/$ip/ref/ctrl.sv"
      git -C "$IPS/$ip/src" show "$REF:./latency_reg.v" > "$W/$ip/ref/latency_reg.v"
      echo "== $ip ctrl.sv of $REF"; run_one "$W/$ip/ref"
      echo "== $ip part B (3 clocks or more), every clock, this tree against $REF"
      if cmp -s "$W/$ip/this/b/trace_b.txt" "$W/$ip/ref/b/trace_b.txt"; then
         echo "IDENTICAL ($(wc -l < "$W/$ip/this/b/trace_b.txt") clocks)"
      else
         echo "DIFFERENT"; diff "$W/$ip/this/b/trace_b.txt" "$W/$ip/ref/b/trace_b.txt" | head; status=1
      fi
   fi
done
exit $status
