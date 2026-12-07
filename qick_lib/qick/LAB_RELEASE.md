# Schuster Lab QICK releases

Versions are `<upstream>.<lab>`: `0.2.450.1` is the first lab release on
upstream 0.2.450. `<upstream>.0` means upstream plus lab changes not yet
released. Install a release with
`pip install git+https://github.com/SchusterLab/qick@slab-<version>`.
The full list of differences from upstream is `slab/CHANGES.md` in the
repository. The firmware builds that go with each release are listed in
`lab_firmware.json` next to this file (`qick.lab_release.firmware()`).

## Line 1: stock plus fixes (branch `lab/line1`, not released)

Upstream's RF-board ZCU216 standard design and library with only these fixes, each its own `feat/`
branch (a pull-request candidate): the fixed-latency tProc crossings with their constraints (B29), the
DAC output stage with dither (B9; opt-in: `QickSoc(dac_dither=True)` or `'auto'`; default-on is what we
expect to recommend to the maintainers after the line-1 board run), the tProc held-push clear (B1) and
trigger/data read enable (B2), reset before arming the buffers (B5), SPI transfer wait (B23),
`BiasAD5781.set_volt` (B28). Install the library from the same branch as the image.

## Unreleased firmware (branch `lab/zc-cdcsync`)

- B29 fix in the tProc crossings (`axis_cdcsync_v1` with `fifo_dc_fixlat`):
  on images built from this branch a tile-0 generator no longer plays every
  other pulse one fabric clock late in some program starts. Timing: simulation
  predicts tile-0 pulses (gens 0-3) about 2 ns earlier than with the stock
  crossing. The first board comparison did not show this: the lab image with
  the stock crossing and with the fix had nearly the same latency. Re-measure time of
  flight and trigger offsets after switching images, as after any image change.
  No library change. Details: `slab/notes/cdcsync-latency.md` in the
  repository.

## Unreleased library changes

- Weighted readout buffers with no weights declared: the default weights are a real gain, and processed
  data (`acquire`, `acquire_decimated`, thresholds) come back at an averaging buffer's scale and offset.
  Before, they were rotated by -90 degrees, halved, and offset by about -0.5 per sample.
  Raw reads (`get_raw()`, `soc.get_accumulated()`, `soc.get_decimated()`) are not corrected: they are
  still halved and offset by about -0.5 per sample in I and Q, which at small signals is as large as the
  signal. `prog.lab_settings()['weights']` gives the gain and offset to apply.
- `RFQickSoc216V1` opens the lab firmware's RF-board output gate (`rfb_gate=False` to skip). The gate
  status is logged and shown in the soccfg description.
- On firmware with the late flag, multi-word pulses (flat-top) no longer set it; compile-time warnings for
  entries that will certainly be dispatched late; `reset_phases()` staggers readouts sharing a port.
- With a TIME_ZERO generator (sg_b), a warning when a 'free' readout's phase is never reset.
- Compile-time warning for entries the core reaches too late after a wait. The common case is a config or
  pulse near t=0 of the shot with a `final_delay` below about 0.15 us: in every shot after the first, the
  entry goes out up to about 0.1 us late (stock tProc too, silently).
- Phase reference per channel (`declare_gen/declare_readout(phase_ref='free'|'t0')`, `PHASE_REF`,
  `DEFAULT_PHASE_REF`, `phase_refs()`).
  - The default is 'free' everywhere, so programs are unchanged.
  - 't0' (phase resets at T0, readout slot compensation) is used only where it is written.
  - A 't0' channel used before T0 is an error.
  - Fixed 2026-12-07: the library's resets at T0 (then 28 tProc cycles) went out late on the board, because the
    core reaches the first instruction about 61 cycles after the start; a program with 't0' stopped with the late
    flag. T0 is now 84 cycles (112 with three or more 't0' channels), the resets go out in time order, and the
    dispatch check counts from the program start, so an entry the core can't reach in time is reported at compile
    time (an error if the library added it).
- `QickSoc(dac_dither='rf')` is the default. At initialization, gated RPDF dither (9 bits) is turned on for
  every output that the RF board shows is AC-coupled RF (an RF Out card). DC Out and unknown outputs are
  never dithered. Programs don't change it.
  - What was set and what was skipped, and why, is logged and kept in `soccfg['dac_dither']`.
  - An output set by hand keeps its setting.
  - `'auto'` (per program, written at each load) is an opt-in.
- `AveragerProgramV2(align=None)` (the default) pads nothing. A shot with a phase reset off the grid is
  refused, with a message that `align=True` pads `initial_delay` and `final_delay`.
- `prog.lab_settings()` and `prog.describe()` list what the library decided for a program, and
  `print(prog)` includes it. `STRICT_DISPATCH = True` makes the late-dispatch warning an error.

## 0.2.450.1 (2026-11-28)

Base: upstream 0.2.450. Same library code as the earlier tag `slab-0.2.450-1`.

Library:
- tProc v2 phase-reset grid: on firmware built with `TIME_SYNC_PERIOD` above
  1, the compiler refuses phase resets that are off the period and offers
  helpers to align them. Off on firmware without the option.
- tProc v2 queue flags: on firmware with `FIFO_GUARD`, every round checks the
  sticky lost-push flags and raises `RuntimeError` if a trigger, data or wave
  queue lost an entry (`soc.check_tproc_queues()`). Off on firmware without
  the option.
- `prepare_round` resets the tProc before arming the readout buffers, so a
  trigger left high by a stopped program is not captured as a spurious first
  measurement. Applies on all firmware.
- Assembler accepts tProc revisions 28 and 29.
- Lab version number (`qick.__version__`), these notes, and the firmware
  manifest (`qick.lab_release`).

Not included: the QICK box daughter-card driver `rfbox` (branch
`lab/rf-driver`, tags `slab-rfbox-*`).

Firmware (ZCU216, stock tProc v2 standard design with lab changes; none has
RF-board control, so none fits an RF-board box):
- `slab_tprocv2_216_2026-11-25_overflow-fix`: weighted readout buffers,
  `FIFO_GUARD` 8 with lost-push flags, `TIME_SYNC_PERIOD` 28. Ran on a lab
  board.
- `slab_tprocv2_216_2026-11-26_weighted-large`: as above with 16384 program
  words and 16384-sample buffers and weights on readouts 0 and 1. Ran on a lab
  board.
- `slab_tprocv2_216_2026-11-27_plain-large`: stock averaging buffers (no
  weights), 16384 program words, 32768-sample buffers on readouts 0 and 1.
  Not run on a board.

Known on hardware, not changed by this release: on an RF-board ZCU216 the
full-speed generator's output has a floor of about 0.0023 of full scale at
small gains (under investigation); keep gains near 0.1 or above and set
power with the card attenuators.
