#!/bin/bash
# Run every proof task and print one line per task: name, expected, result, wall time.
# Needs sby/yosys from YosysHQ OSS CAD Suite on PATH (or OSS_CAD=<unpacked suite>).
cd "$(dirname "$0")"
[ -n "$OSS_CAD" ] && export PATH="$OSS_CAD/bin:$PATH"
./get_rtl.sh > /dev/null || exit 1
run() {   # sbyfile task expected
   local s e r
   s=$(date +%s.%N)
   sby -f "$1" "$2" > /dev/null 2>&1
   e=$(date +%s.%N)
   r=$(grep -o 'DONE ([A-Z]*' "${1%.sby}_$2/logfile.txt" | tail -1 | cut -c7-)
   printf '%-22s expect %-5s got %-8s %7.1f s  %s\n' "${1%.sby}_$2" "$3" "$r" "$(echo "$e - $s" | bc)" \
      "$([ "$r" = "$3" ] && echo ok || echo MISMATCH)"
}
run thm1.sby fix_kindstr   PASS
run thm1.sby orig_kind     FAIL
run thm1.sby orig_pdr      FAIL
run thm1.sby fix_cover     PASS
run thm1.sby fix_kind      UNKNOWN   # plain k-induction cannot close without the invariants
run thm2.sby restr_kindstr PASS
run thm2.sby free_bmc      FAIL
run thm2.sby restr_cover   PASS
# Unstrengthened unbounded engines, 30 min cap each; none closed in the pilot (see README).
[ "$1" = "--slow" ] && { run thm1.sby fix_pdr TIMEOUT; run thm1.sby fix_ric3 TIMEOUT
   run thm1.sby fix_suprove TIMEOUT; run thm2.sby restr_pdr TIMEOUT; run thm2.sby restr_kind UNKNOWN; }
exit 0
