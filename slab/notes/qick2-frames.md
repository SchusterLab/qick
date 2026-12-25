# QICK II: phase frames with rates, one to eight per channel

Status: 2026-12-25. Option `[player] frames = true` (player parameters `FRAMES`, `NFRAMES`; needs `slim`), off by default.
With eight frames it has run on a board (`g1-bfg1-branch`, q2t19). Other counts are simulated only.
Labels: **simulated**, **synthesis**, **routed** (tool results), **est**.

## How many frames

The lab head's decision (2026-12-25): the number is a build setting per channel, 3 unless set, up to 8 for a multimode channel.

```toml
[player]
slim = true
frames = true
frame_count = 3        # every channel that does not say otherwise; 3 is the default

[[channels]]
name = "storage"
dac = "13"
frame_count = 8        # 1 to 8, for each tone of this channel
```

- The count is in the image's description (`tones[].player.params.NFRAMES`; an image with `FRAMES` and without it has eight):
  `q2.frame_count(tone)`, `q2.player_cfg(tone)`. Conductor programs: `Q2_FRAME_COUNTS` and `Q2_HAS_FRAME(tone, k)` in `q2_build.h`.
- **Numbering does not depend on the count**: frame k is index k, its rate is prepared value 8 + k.
- **Frames a channel does not have** (k at or above its count) are refused with an error that names the channel and its
  count: by the table builder (`Tables.pulse`, `frame_load`), the loader (also for tables compiled for another channel), `cmd_frame` and
  `cmd_prepare` when given the channel's `player_cfg`, the emulator (tables and commands), and the C compiler when `q2_frame` or
  `q2_frame_prepare` get constants.
- What reaches the hardware all the same does not touch another frame. A pulse in a missing frame plays with frame value 0 (plus its
  own `before` increment) and updates nothing; its load flag still loads the frames that exist. A command for a missing
  frame or rate is ignored. Both set the sticky flag **`unsupported`** (snapshot FLAGS bit 7; cleared by the player's reset). A
  prepared value written with the tables is ignored without the flag, as the player is then in reset. Readback gives 0.

## What a tone gets

- **Up to eight frames** B0..B7 (32-bit, 2^-32 turns) instead of two. A pulse reads one of them, as before.
- **Rates**, one per frame: every frame turns by its rate each G cycle, also while nothing plays.
- **Prepared values**: two registers per frame, its value and its rate. A pulse with the *load* flag replaces all
  frames and all rates by them in one cycle. They are written while the shot before still plays.
- **Set as well as add**: a pulse can end with `B = inc` (`when="set"`) instead of `B += inc`.
- **Updates without a pulse**: an entry of duration 0 changes its frame and plays nothing. It costs one G
  cycle in the schedule, may start inside another pulse and raises no overlap flag.
- **Readback**: a snapshot (`SNAP`) also holds the frames.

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
| Tables | `Tables(q2.player_cfg(tone))`; `tb.pulse(..., frame=k, inc=.., when="none"/"before"/"after"/"set", load=True, dur=0)`; `tb.fpre[k]`, `tb.frate[k]`: prepared values loaded with the tables |
| PS | `player_drv.cmd_prepare(k, v)`: k: a frame, 8 + k: its rate; `cmd_frame(k, v)`: at once |
| Conductor | `q2_frame_prepare(tone, k, v)`, `q2_frame_prepare(tone, Q2_RATE(k), v)`, `q2_frame(tone, k, v)` (`sw/s3_frames.c`) |
| Readback | `q2.player(tone).snapshot()["frames"]`, as of player time `["frames_t"]` |

Limits:
- One entry updates one frame, and a player starts one entry per G cycle: a vector of n frames takes n cycles
  (1.86 ns each). A pulse updates its own frame itself.
- The older 12-mode example (`slab/sim/usecases/phasetrack.py`: 12 frames, a term in the pulse's duration,
  updates every 2 G) does not fit: at most eight frames, and no duration term.
- Nothing flags a prepared vector that was only half written when the load came. The conductor must finish it in
  time; `s3_frames.c` shows the order.

## Checks (simulated)

| Check | Result |
|---|---|
| RTL against the emulator, random tables with loads, sets, rates and updates (`frames_cases.py`, `replay.py`) | 1, 2, 3, 4 and 8 frames, 80 cases each (with fewer than eight, half of them also name frames that do not exist): all equal; the frames of every third cycle compared too |
| The same with streams, one to three channels (`slab/sim/qick2_stream/bench.py --frames`) | 1, 2, 3, 4 and 8 frames, and none; three channels with 3, 8 and 1 frames, or 4, 3 and 2; two with 3 and 8 that branch: 9 suites pass |
| Mutants of the frame logic (`MUTANTS=frames mutants.py`) | 20 of 20 caught, six of them about frames that do not exist (aliased, read as the last one, not reported, ...) |
| The phase-tracking trains of `phasetrain.py` in these players (`frames_ledger.py`): ordered, random (streamed), with a branch; 2800 sidebands per shot, 7 modes and the qubit, new preload, rates and offset per shot | worst error **0.0035 deg** against the floating-point ledger; readback 0.0036 deg. Limit 0.01 |
| Two short trains of those on the RTL | equal to the emulator, record for record |
| Full core with conductor, stream and generators (`run_core.py`, case `frames`) | one tone pair with 3 frames and a tone with 8, and two tones with 8: DAC words, commands, flags and readback equal |

The error comes from rounding each update and rate to 32 bits (8e-8 deg per step).

## Cost

Player with streaming and its channel, routed out of context at 537.6 MHz (`xczu49dr`, 1.860 ns):

| | LUT | FF | RAMB36 | Setup | Hold |
|---|---|---|---|---|---|
| Two frames (`qick2-stream-rtl.md`) | 5700 | 11941 | 15.5 | +0.118 ns | +0.007 ns |
| Eight frames, rates, prepared values | 6666 | 14116 | 15.5 | +0.104 ns | +0.014 ns |
| Difference per tone | **+966** | +2175 | 0 | | |

Sixteen tones: +15.5k LUT (3.6 % of the device). That was before the count could be set.

The count, same player and target, synthesis only (measured, one tone):

| Frames | LUT | FF | LUT less than eight | 16 tones |
|---|---|---|---|---|
| 8, RTL before `frame_count` | 6480 | 13887 | | |
| 8 | 6290 | 13910 | | |
| 4 | 5880 | 12849 | 410 | 6.6k |
| **3** | **5784** | **12585** | **506** | **8.1k** |
| 2 | 5673 | 12319 | 617 | 9.9k |
| 1 | 5556 | 12055 | 734 | 11.7k |
| no ledger (two plain frames) | 5477 | 11743 | 813 | 13.0k |

Against the RTL before the change, three frames save 696 LUT per tone (11.1k for sixteen).
