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
  # Vivado's shell sees only some directories: stage every source into the job directory
  mkdir -p $W/src; : > $W/files2.f
  for f in $(cat $W/files.f); do b=$(basename $f); cp $f $W/src/$b; echo $W/src/$b >> $W/files2.f; done
  mv $W/files2.f $W/files.f
  : > $W/incdirs.f; k=0
  for i in "${CORE_INC[@]}"; do k=$((k+1)); mkdir -p $W/inc$k; cp -r $i/. $W/inc$k/; echo $W/inc$k >> $W/incdirs.f; done
  cp $HERE/syn/ooc.tcl $W/ooc.tcl
  cp $EXT/riscq/conductor_rtl/*.bin $W/ 2>/dev/null || true
  for f in $(cat $W/files.f); do d=$(dirname $f); cp $d/*.bin $W/ 2>/dev/null || true; done
  waited=0
  # wait while any Vivado process is using CPU (synthesis, placement, routing; checked over
  # 15 s); a Vivado left idle by another job does not block the queue
  busy() { local p a=() t0 t1
           for p in $(pgrep -f 'unwrapped/lnx64.o/vivado'); do a+=($p); done
           [ ${#a[@]} -eq 0 ] && return 1
           t0=$(for p in "${a[@]}"; do awk '{s+=$14+$15} END{print s+0}' /proc/$p/stat 2>/dev/null; done | awk '{s+=$1} END{print s+0}')
           sleep 15
           t1=$(for p in "${a[@]}"; do awk '{s+=$14+$15} END{print s+0}' /proc/$p/stat 2>/dev/null; done | awk '{s+=$1} END{print s+0}')
           [ $(( t1 - t0 )) -gt 30 ]; }
  while busy; do sleep 60; waited=$((waited+1)); done
  echo "$(date +%T) start $name (waited ${waited} min)"
  ( cd $W && nice -n 15 /opt/xilinx/vivado-shell bash -c \
      "cd $W && vivado -mode batch -nojournal -nolog -source $W/ooc.tcl -tclargs $W $top $per" > run.out 2>&1 )
  if ! grep -q "WNS" $W/timing.txt 2>/dev/null; then
    echo "$(date +%T) $name failed once, retrying"; rm -f $W/timing.txt
    ( cd $W && nice -n 15 /opt/xilinx/vivado-shell bash -c \
        "cd $W && vivado -mode batch -nojournal -nolog -source $W/ooc.tcl -tclargs $W $top $per" > run2.out 2>&1 )
  fi
  echo "$(date +%T) done $name: $(grep -A3 'WNS(ns)' $W/timing.txt 2>/dev/null | tail -1 | awk '{print "WNS",$1}')"
done < $1
