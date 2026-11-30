#!/usr/bin/env bash
# Run OOC jobs one at a time, niced, each only when no other Vivado process is running
# on the machine (other agents' builds go first). Usage:
#   queue.sh JOBLIST OUTROOT     JOBLIST lines: NAME CONFIG TOP PERIOD_NS
# NAME's results go to OUTROOT/NAME (timing.txt, util.txt, paths.txt).
set -uo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
EXT=${EXT:-$(cd "$HERE/../../.." && pwd)/ext}
source "$HERE/cores.sh"
OUT=$2; mkdir -p $OUT
while read -r name cfg top per; do
  [ -z "$name" ] || [ "${name:0:1}" = "#" ] && continue
  [ -f $OUT/$name/timing.txt ] && { echo "skip $name"; continue; }
  W=$OUT/$name; mkdir -p $W
  core_setup $cfg
  printf '%s\n' "${CORE_FILES[@]}" "$HERE/rtl/q2_helper.sv" "$HERE/rtl/cond_sys.sv" "$HERE/rtl/cond_top.sv" > $W/files.f
  [ "$top" != cond_top ] && printf '%s\n' "${CORE_FILES[@]}" > $W/files.f
  printf '%s\n' "${CORE_DEFS[@]}" > $W/defines.f
  printf '%s\n' "${CORE_INC[@]}" > $W/incdirs.f
  cp $EXT/riscq/conductor_rtl/*.bin $W/ 2>/dev/null || true
  for f in $(cat $W/files.f); do d=$(dirname $f); cp $d/*.bin $W/ 2>/dev/null || true; done
  waited=0
  # wait while any Vivado that is doing work runs (a resident set over 1 GB: synthesis,
  # placement or routing); idle shells left behind by other jobs do not block the queue
  busy() { for p in $(pgrep -f 'unwrapped/lnx64.o/vivado'); do
             r=$(awk '/VmRSS/{print $2}' /proc/$p/status 2>/dev/null); [ "${r:-0}" -gt 1000000 ] && return 0; done; return 1; }
  while busy; do sleep 60; waited=$((waited+1)); done
  echo "$(date +%T) start $name (waited ${waited} min)"
  ( cd $W && nice -n 15 /opt/xilinx/vivado-shell bash -c \
      "cd $W && vivado -mode batch -nojournal -nolog -source $HERE/syn/ooc.tcl -tclargs $W $top $per" > run.out 2>&1 )
  if ! grep -q "WNS" $W/timing.txt 2>/dev/null; then
    echo "$(date +%T) $name failed once, retrying"; rm -f $W/timing.txt
    ( cd $W && nice -n 15 /opt/xilinx/vivado-shell bash -c \
        "cd $W && vivado -mode batch -nojournal -nolog -source $HERE/syn/ooc.tcl -tclargs $W $top $per" > run2.out 2>&1 )
  fi
  echo "$(date +%T) done $name: $(grep -A3 'WNS(ns)' $W/timing.txt 2>/dev/null | tail -1 | awk '{print "WNS",$1}')"
done < $1
