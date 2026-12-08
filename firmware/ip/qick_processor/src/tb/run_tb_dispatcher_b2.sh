#!/usr/bin/env bash
# qproc_dispatcher alone: time stopped in the cycle of a pop (tb_dispatcher_b2.sv, xsim).
# Usage: run_tb_dispatcher_b2.sh REPO_ROOT WORK_DIR [REF]
#   Simulates firmware/ip/qick_processor/src/qproc_dispatcher.sv (and _qproc_ips.sv,
#   _qproc_defines.svh) of the checkout REPO_ROOT. With REF (a git revision of REPO_ROOT,
#   e.g. upstream/main), the same bench also runs on REF's sources and the output events
#   of the scenarios without a time stop, and with a stop on the wave port, are compared
#   with this checkout's: they must be identical, cycle for cycle.
#   Exit status: 0 if REPO_ROOT's sources pass (and, with REF, the events are identical).
# xvlog/xelab/xsim run through VIVADO_SHELL (default /opt/xilinx/vivado-shell), at low priority;
# WORK_DIR must be visible inside that wrapper. Simulation only.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "${1:?repo root}" && pwd)"; W="${2:?work dir}"; REF="${3:-}"
VSH="${VIVADO_SHELL:-/opt/xilinx/vivado-shell}"
S=firmware/ip/qick_processor/src
FILES="_qproc_ips.sv _qproc_defines.svh qproc_dispatcher.sv"
mkdir -p "$W"; W="$(cd "$W" && pwd)"

build_run () {   # $1 = dir that already holds the three sources
    local D="$1"
    cp "$HERE/tb_dispatcher_b2.sv" "$D/"
    nice -n 19 "$VSH" bash -c "cd '$D' \
        && xvlog -sv --relax -i . _qproc_ips.sv qproc_dispatcher.sv tb_dispatcher_b2.sv \
             \"\$XILINX_VIVADO/data/verilog/src/glbl.v\" > xvlog.log 2>&1 \
        && xelab --relax tb glbl -L xpm -L unisims_ver -timescale 1ps/1ps -s snap > xelab.log 2>&1 \
        && xsim snap -R > sim.log 2>&1" \
        || { grep -h ERROR "$D"/*.log | head; return 1; }
    local n; n=$(grep -c "^RESULT" "$D/sim.log" || true)
    { grep "^RESULT" "$D/sim.log" || true; } | head -6
    [ "$n" -le 6 ] || echo "... ($n failing scenarios in all, see $D/sim.log)"
    grep -E "^(SUMMARY|PASS|FAIL)" "$D/sim.log"
}

rm -rf "$W/dut"; mkdir -p "$W/dut"
for f in $FILES; do cp "$REPO/$S/$f" "$W/dut/"; done
echo "=== $S/qproc_dispatcher.sv of $REPO ($(git -C "$REPO" rev-parse --short HEAD 2>/dev/null || echo 'not a git checkout'))"
build_run "$W/dut"
ok=0; grep -q "^PASS" "$W/dut/sim.log" || ok=1

if [ -n "$REF" ]; then
    rm -rf "$W/ref"; mkdir -p "$W/ref"
    for f in $FILES; do git -C "$REPO" show "$REF:$S/$f" > "$W/ref/$f"; done
    echo "=== $S/qproc_dispatcher.sv of $REF ($(git -C "$REPO" rev-parse --short "$REF"))"
    build_run "$W/ref" || true
    for kind in nostop stop_wave; do
        grep "^$kind" "$W/dut/events.txt" > "$W/dut/events_$kind.txt" || true
        grep "^$kind" "$W/ref/events.txt" > "$W/ref/events_$kind.txt" || true
        n=$(wc -l < "$W/dut/events_$kind.txt")
        if [ "$n" -gt 0 ] && cmp -s "$W/dut/events_$kind.txt" "$W/ref/events_$kind.txt"; then
            echo "EVENTS $kind: identical to $REF, cycle for cycle ($n events)"
        else
            echo "EVENTS $kind: DIFFERENT from $REF"; diff "$W/dut/events_$kind.txt" "$W/ref/events_$kind.txt" | head; ok=1
        fi
    done
fi
[ $ok = 0 ] && echo "RUN PASS" || echo "RUN FAIL"
exit $ok
