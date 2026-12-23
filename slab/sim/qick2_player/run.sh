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

# 1. 320 model runs in four build configurations (SPC PW F S OVERLAP_OK RF GW SW L KE
#    PIPE FIFO DQ DLEAD LW LMIN CNOTICE): pipeline 12, descriptor queue 4 and minimum
#    block length 6 (the RTL's); entry lead 16, 14, 20, 16; decision lead 24, 20, 26, 24;
#    command notice 24, 18, 30, 24; FIFO 32, 16, 8, 32; lookup widths 4, 2, 0, 4. One
#    start command per cycle (the RTL's command port); in about 30% of the runs every
#    start is time-stamped and sent 0..cnotice+3 cycles ahead (short notice is late at
#    arrival).
( cd "$REPO/slab/verify/qick2-player" && lake build player > /dev/null &&
  nice lake exe player export 80 101 "$W/r1.json" 4 8 2 4 0 3 10 8 3 16 12 32 4 24 4 6 24 &&
  nice lake exe player export 80 102 "$W/r2.json" 3 6 3 3 1 0 10 5 2 14 12 16 4 20 2 6 18 &&
  nice lake exe player export 80 103 "$W/r3.json" 1 5 1 1 0 2 10 10 1 20 12 8 4 26 0 6 30 &&
  nice lake exe player export 80 104 "$W/r4.json" 16 32 2 4 0 16 16 32 3 16 12 32 4 24 4 6 24 )
# 2. the worked examples (RB with a pulse every clock, active reset, nested sweep, chirps)
"$PY" "$HERE/examples.py" "$W/ex.json"
# 3. replay; then again with every untimed start command sent up to 9 cycles early
"$PY" "$HERE/replay.py" "$W/replay" "$W"/r[1-4].json "$W/ex.json"
"$PY" "$HERE/replay.py" --early=9 "$W/replay_early" "$W"/r[1-4].json "$W/ex.json"
# 3b. start-queue depth: 8, 12 and 16 starts queued at once; with QICK2_PLAYER_CMDQ=16 all
#     play; with the default 8 the 12 and 16 cases must lose commands (CMD_LOST)
"$PY" "$HERE/examples.py" --deep 8,12,16 "$W/deep.json"
if [ "${QICK2_PLAYER_CMDQ:-8}" -ge 16 ]; then
  "$PY" "$HERE/replay.py" "$W/replay_deep" "$W/deep.json"
else
  "$PY" "$HERE/replay.py" "$W/replay_deep" "$W/deep.json" && { echo "deep queue: no command lost at CMDQ 8"; exit 1; } || true
fi
# 3c. the build with fewer LUTs (SLIM = 1, slab/notes/qick2-slim-player.md): the same cases; the
#     cases without ramps on SLIM = 1, CHIRP = 0; default and SLIM side by side with block words
#     written at run time and starts up to 2^30 cycles late; then the default
#     and the SLIM build with the whole generator (DAC words, clock crossing, ramps)
QICK2_PLAYER_SLIM=1 "$PY" "$HERE/replay.py" "$W/slim" "$W"/r[1-4].json "$W/ex.json"
QICK2_PLAYER_SLIM=1 "$PY" "$HERE/replay.py" --early=9 "$W/slim_early" "$W"/r[1-4].json "$W/ex.json"
"$PY" "$HERE/noramps.py" "$W/nr.json" "$W"/r[1-4].json "$W/ex.json"
QICK2_PLAYER_SLIM=1 QICK2_PLAYER_CHIRP=0 "$PY" "$HERE/replay.py" "$W/slim_c0" "$W/nr.json"
QICK2_PLAYER_SLIM=1 QICK2_PLAYER_CHIRP=0 "$PY" "$HERE/replay.py" --early=9 "$W/slim_c0_early" "$W/nr.json"
"$PY" "$HERE/replay.py" --lock "$W/lock" "$W"/r[1-4].json "$W/ex.json"
"$PY" "$HERE/integ_check.py" "$W/integ"
QICK2_PLAYER_SLIM=1 "$PY" "$HERE/integ_check.py" "$W/integ_slim"
# 4. the player's records into candidate B: DAC samples against emulator + bit model
#    (fails to elaborate since cand_gen_core took the ev_* ports; 3c's integ_check covers it)
"$PY" "$HERE/gen_check.py" "$W/gen"
# 5. (optional, ~80 min) mutants: python mutants.py "$W/mut" "$W"/r[1-4].json "$W/ex.json"
#    (MUTANTS=slim: those of the SLIM build only, in lockstep with the unchanged default)
