# QICK II: eight phase frames per tone

Status: 2026-12-24. Option `[player] frames = true` (player parameter `FRAMES`; needs `slim`), off by default.
Labels: **simulated**, **routed** (tool result), **est**. Not yet run on a board.

## What a tone gets

- **Eight frames** B0..B7 (32-bit, 2^-32 turns) instead of two. A pulse reads one of them, as before.
- **Rates** r0..r7: every frame turns by its rate each G cycle, also while nothing plays.
- **Prepared values**: sixteen registers, one frame and one rate each. A pulse with the *load* flag replaces all
  frames and all rates by them in one cycle. They are written while the shot before still plays.
- **Set as well as add**: a pulse can end with `B = inc` (`when="set"`) instead of `B += inc`.
- **Updates without a pulse**: an entry of duration 0 changes its frame and plays nothing. It costs one G
  cycle in the schedule, may start inside another pulse and raises no overlap flag.
- **Readback**: a snapshot (`SNAP`) also holds the eight frames.

The increment can come from the pulse table, a slot, or a stream record (FULL64, override 3). The updates in a branch arm
are ordinary entries of that arm.

## The rule, per G cycle

    B(t+1) = (set ? 0 : load ? prepared : command ? its value : B(t)) + rate(or the loaded rate) + increment of this pulse

- A pulse at `t` reads B(t) (or the prepared value with *load*, or the value a command writes in the same cycle);
  `when="before"` adds the increment first.
- A prepared value written in the cycle of a load, or earlier, is used by it.
- Reset clears rates and frames; prepared values stay, like tables. Without a load the rates are 0, and frames 0
  and 1 act as in images without this option.

## Using it

| Where | How |
|---|---|
| Tables | `Tables(q2.player_cfg())`; `tb.pulse(..., frame=k, inc=.., when="none"/"before"/"after"/"set", load=True, dur=0)`; `tb.fpre[k]`, `tb.frate[k]`: prepared values loaded with the tables |
| PS | `player_drv.cmd_prepare(k, v)`: k = 0..7 a frame, 8..15 a rate; `cmd_frame(k, v)`: at once |
| Conductor | `q2_frame_prepare(tone, k, v)`, `q2_frame_prepare(tone, Q2_RATE(k), v)`, `q2_frame(tone, k, v)` (`sw/s3_frames.c`) |
| Readback | `q2.player(tone).snapshot()["frames"]`, as of player time `["frames_t"]` |

Limits:
- One entry updates one frame, and a player starts one entry per G cycle: a vector of n frames takes n cycles
  (1.86 ns each). A pulse updates its own frame itself.
- The older 12-mode example (`slab/sim/usecases/phasetrack.py`: 12 frames, a term in the pulse's duration,
  updates every 2 G) does not fit: eight frames, and no duration term.
- Nothing flags a prepared vector that was only half written when the load came. The conductor must finish it in
  time; `s3_frames.c` shows the order.

## Checks (simulated)

| Check | Result |
|---|---|
| RTL against the emulator, random tables with loads, sets, rates and updates (`frames_cases.py`, `replay.py`) | 260 cases equal; the frames of every third cycle compared too |
| The same with streams, one to three channels (`slab/sim/qick2_stream/bench.py --frames`) | 8 suites pass |
| Mutants of the frame logic (`MUTANTS=frames mutants.py`) | 14 of 14 caught |
| The phase-tracking trains of `phasetrain.py` in these players (`frames_ledger.py`): ordered, random (streamed), with a branch; 2800 sidebands per shot, 7 modes and the qubit, new preload, rates and offset per shot | worst error **0.0035 deg** against the floating-point ledger; readback 0.0036 deg. Limit 0.01 |
| Two short trains of those on the RTL | equal to the emulator, record for record |
| Full core with conductor, stream and generators (`run_core.py`, case `frames`) | DAC words and readback equal |

The error comes from rounding each update and rate to 32 bits (8e-8 deg per step).

## Cost

Player with streaming and its channel, routed out of context at 537.6 MHz (`xczu49dr`, 1.860 ns):

| | LUT | FF | RAMB36 | Setup | Hold |
|---|---|---|---|---|---|
| Two frames (`qick2-stream-rtl.md`) | 5700 | 11941 | 15.5 | +0.118 ns | +0.007 ns |
| Eight frames, rates, prepared values | 6666 | 14116 | 15.5 | +0.104 ns | +0.014 ns |
| Difference per tone | **+966** | +2175 | 0 | | |

Sixteen tones: +15.5k LUT (3.6 % of the device).
