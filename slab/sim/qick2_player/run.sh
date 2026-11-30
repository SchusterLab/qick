#!/usr/bin/env bash
# QICK II tone player RTL: replay against the Lean model and the emulator, then the
# player driving candidate B's datapath. Usage: run.sh WORK_DIR
# WORK_DIR must be visible inside the Vivado container (on the lab machine: /tmp or
# /home/slab). Needs the Lean toolchain (elan) for the export and the repository's .venv
# (numpy) for the emulator and the generator model. Simulation only (xsim), niced.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../.." && pwd)"
W="$(mkdir -p "$1" && cd "$1" && pwd)"
PY="${PYTHON:-$REPO/.venv/bin/python}"
export PATH="$HOME/.elan/bin:$PATH"

# 1. 320 model runs in four build configurations (SPC PW F S OVERLAP_OK RF GW SW L
#    DLEAD TLEAD LW LMIN), one start command per cycle (the RTL's command port) and none
#    before cycle 6 (the RTL's command notice); in about 30% of the runs every start is
#    time-stamped and sent 0..9 cycles ahead (short notice is late at arrival).
#    Time-offset lead and minimum block length 6 (the RTL's); decision lead 8, 10 in the
#    third; lookup widths 4, 2, 0, 4.
( cd "$REPO/slab/verify/qick2-player" && lake build player > /dev/null &&
  nice lake exe player export 80 101 "$W/r1.json" 4 8 2 4 0 3 10 8 3 8 6 4 6 &&
  nice lake exe player export 80 102 "$W/r2.json" 3 6 3 3 1 0 10 5 2 8 6 2 6 &&
  nice lake exe player export 80 103 "$W/r3.json" 1 5 1 1 0 2 10 10 1 10 6 0 6 &&
  nice lake exe player export 80 104 "$W/r4.json" 16 32 2 4 0 16 16 32 3 8 6 4 6 )
# 2. the worked examples (RB with a pulse every clock, active reset, nested sweep, chirps)
"$PY" "$HERE/examples.py" "$W/ex.json"
# 3. replay, commands sent 6 cycles ahead (the RTL's notice) and 9 cycles ahead
"$PY" "$HERE/replay.py" "$W/replay" "$W"/r[1-4].json "$W/ex.json"
"$PY" "$HERE/replay.py" --early=9 "$W/replay_early" "$W"/r[1-4].json "$W/ex.json"
# 4. the player's records into candidate B: DAC samples against emulator + bit model
"$PY" "$HERE/gen_check.py" "$W/gen"
# 5. (optional, ~30 min) mutants: python mutants.py "$W/mut" "$W"/r[1-4].json "$W/ex.json"
