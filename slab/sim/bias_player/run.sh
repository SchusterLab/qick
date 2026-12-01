#!/usr/bin/env bash
# Simulation of qick2_bias_player (firmware/ip/qick2_bias_player_v1) with eight DAC11001A
# models, against the reference model qick.qick2.bias_emu.  xsim only: no synthesis.
# Usage: run.sh WORK_DIR [CASE ...]        (cases: `cases.py list`; default all)
# On the lab machine the Vivado container sees /home/slab, /opt/xilinx and /tmp, so WORK_DIR
# must be under one of those; the sources are copied there.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../.." && pwd)"
W="$(mkdir -p "$1" && cd "$1" && pwd)"; shift
VSH="${VIVADO_SHELL:-/opt/xilinx/vivado-shell}"
PY="${PYTHON:-$REPO/.venv/bin/python}"   # needs numpy (imports qick)
cp "$REPO/firmware/ip/qick2_bias_player_v1/src/qick2_bias_player.sv" "$HERE/dac11001a_model.sv" "$HERE/tb.sv" "$W/"
cat > "$W/compile.sh" <<'EOS'
set -e
cd "$(dirname "$0")"
xvlog -sv qick2_bias_player.sv dac11001a_model.sv tb.sv > xvlog.log 2>&1 || { grep -E "ERROR" xvlog.log | head; exit 1; }
for nb in 1 8; do
  xelab tb -generic_top "NB=$nb" -timescale 1ps/1ps -override_timeunit -override_timeprecision -s snap$nb \
      > xelab$nb.log 2>&1 || { grep ERROR xelab$nb.log | head; exit 1; }
done
EOS
"$VSH" bash "$W/compile.sh"

CASES=("$@")
[ ${#CASES[@]} -gt 0 ] || mapfile -t CASES < <("$PY" "$HERE/cases.py" list | cut -d' ' -f1)
cat > "$W/sim.sh" <<'EOS'
cd "$1" && xsim "snap$2" -R --xsimdir "$3/xsim.dir" -testplusarg SCRIPT=script.txt > sim.log 2>&1
EOS
fail=0
for c in "${CASES[@]}"; do
    d="$W/cases/$c"; rm -rf "$d"; mkdir -p "$d"
    "$PY" "$HERE/cases.py" gen "$c" "$d"
    "$VSH" bash "$W/sim.sh" "$d" "$(cat "$d/nb")" "$W" || true
    grep -E "^ERROR|Fatal" "$d/sim.log" && fail=1
    "$PY" "$HERE/cases.py" check "$c" "$d" || fail=1
done
exit $fail
