#!/usr/bin/env bash
# build.sh BUILD_DIR: prepare and build the DDR4 benchmark image (8 threads, nice, one Vivado job)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; B=$1
VSH=${VIVADO_SHELL:-/opt/xilinx/vivado-shell}
a=$(free -g | awk '/^Mem/{print $7}'); [ "$a" -ge 40 ] || { echo "only ${a} GB available"; exit 3; }
rm -rf "$B"; mkdir -p "$B"
U=$(python3 "$HERE/prepare.py" "$B")
cd "$B"
CMD="vivado -mode batch -nojournal -source build.tcl -tclargs $U 8"
echo "nice -n 15 $VSH $CMD" > command.txt
nice -n 15 $VSH $CMD > build.log 2>&1 || true
grep "^STAMP\|^BUILD\|^ERROR\|^CRITICAL" build.log
