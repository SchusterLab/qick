#!/usr/bin/env bash
# Runs tb_pulse_length.sv (Vivado xsim) on the ctrl.sv (with its latency_reg.v) of each of
# axis_sg_mux8_v1 and axis_sg_mixmux8_v1 in this tree with EXACT_LENGTH = 1 and = 0 and, if
# REF is given, on the ctrl.sv of git revision REF (without the parameter); then compares the
# EXACT_LENGTH = 0 trace with REF's, clock for clock.
#
#   run_pulse_length.sh WORKDIR [REF]       e.g. run_pulse_length.sh /tmp/pl upstream/main
#
# Needs xvlog/xelab/xsim on PATH, or VIVADO_SHELL set to a wrapper that provides them.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
IPS="$HERE/../../.."
W="${1:?work dir}"; REF="${2:-}"
mkdir -p "$W"

run_one() {   # $1 = dir with ctrl.sv and latency_reg.v, $2 = expected EXACT, $3 = xvlog defines
   local d="$1"
   cp "$HERE/tb_pulse_length.sv" "$d/"
   cat > "$d/sim.sh" <<EOS
set -e
cd "\$(dirname "\$0")"
xvlog -sv $3 latency_reg.v ctrl.sv tb_pulse_length.sv > xvlog.log 2>&1 || { grep -E "ERROR" xvlog.log; exit 1; }
xelab -debug off tb -generic_top EXACT=$2 -s snap > xelab.log 2>&1 || { grep -E "ERROR" xelab.log; exit 1; }
xsim snap -R > sim.log 2>&1 || true
grep -E "^(ERROR|RESULT|PASS|FAIL)" sim.log
EOS
   if command -v xvlog > /dev/null; then bash "$d/sim.sh"; else "${VIVADO_SHELL:?xvlog not on PATH and VIVADO_SHELL not set}" bash "$d/sim.sh"; fi
}

status=0
for ip in axis_sg_mux8_v1 axis_sg_mixmux8_v1; do
   for e in 1 0; do
      mkdir -p "$W/$ip/this$e"; cp "$IPS/$ip/src/ctrl.sv" "$IPS/$ip/src/latency_reg.v" "$W/$ip/this$e/"
      echo "== $ip ctrl.sv of this tree, EXACT_LENGTH = $e"; run_one "$W/$ip/this$e" $e ""
      grep -q "^PASS" "$W/$ip/this$e/sim.log" || status=1
   done
   if [ -n "$REF" ]; then
      for e in 0 1; do
         mkdir -p "$W/$ip/ref$e"
         git -C "$IPS/$ip/src" show "$REF:./ctrl.sv" > "$W/$ip/ref$e/ctrl.sv"
         git -C "$IPS/$ip/src" show "$REF:./latency_reg.v" > "$W/$ip/ref$e/latency_reg.v"
         echo "== $ip ctrl.sv of $REF, checked against EXACT = $e"; run_one "$W/$ip/ref$e" $e "-d UPSTREAM"
      done
      echo "== $ip every clock, this tree with EXACT_LENGTH = 0 against $REF"
      if cmp -s "$W/$ip/this0/trace.txt" "$W/$ip/ref0/trace.txt"; then
         echo "IDENTICAL ($(wc -l < "$W/$ip/this0/trace.txt") clocks)"
      else
         echo "DIFFERENT"; diff "$W/$ip/this0/trace.txt" "$W/$ip/ref0/trace.txt" | head; status=1
      fi
   fi
done
exit $status
