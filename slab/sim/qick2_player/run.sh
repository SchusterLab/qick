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

# 1. 320 model runs in four build configurations (SPC PW F S OVERLAP_OK RF GW SW L),
#    one start command per cycle (the RTL's command port). The wide configuration uses
#    SW = 12: the model computes tri(dur) by unary recursion, and a duration taken from a
#    32-bit slot overflows its stack. The worked examples cover SW = 32.
( cd "$REPO/slab/verify/qick2-player" && lake build player > /dev/null &&
  nice lake exe player export 80 101 "$W/r1.json" 4 8 2 4 0 3 10 8 3 &&
  nice lake exe player export 80 102 "$W/r2.json" 3 6 3 3 1 0 10 5 2 &&
  nice lake exe player export 80 103 "$W/r3.json" 1 5 1 1 0 2 10 10 1 &&
  nice lake exe player export 80 104 "$W/r4.json" 16 32 2 4 0 16 16 12 3 )
# 2. the worked examples (RB with a pulse every clock, active reset, nested sweep, chirps)
"$PY" "$HERE/examples.py" "$W/ex.json"
# 3. replay, commands on time and commands sent 7 cycles ahead
"$PY" "$HERE/replay.py" "$W/replay" "$W"/r[1-4].json "$W/ex.json"
"$PY" "$HERE/replay.py" --early=7 "$W/replay_early" "$W"/r[1-4].json "$W/ex.json"
# 4. the player's records into candidate B: DAC samples against emulator + bit model
"$PY" "$HERE/gen_check.py" "$W/gen"
# 5. (optional, ~10 min) mutants: python mutants.py "$W/mut" "$W/r1.json" "$W/r2.json" "$W/ex.json"
