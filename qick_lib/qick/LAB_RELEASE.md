# Schuster Lab QICK releases

Versions are `<upstream>.<lab>`: `0.2.450.1` is the first lab release on
upstream 0.2.450. `<upstream>.0` means upstream plus lab changes not yet
released. Install a release with
`pip install git+https://github.com/SchusterLab/qick@slab-<version>`.
The full list of differences from upstream is `slab/CHANGES.md` in the
repository. The firmware builds that go with each release are listed in
`lab_firmware.json` next to this file (`qick.lab_release.firmware()`).

## 0.2.450.2 (2026-12-11)

Base: upstream 0.2.450, as 0.2.450.1. **Not tagged yet:** the tag
`slab-0.2.450.2` waits for a board check of this library with its default
image; this section will be updated after that check. Install and rollback
notes: `slab/DEPLOY.md` in the repository.

Firmware (default image of this release, for QICK boxes and bare ZCU216
boards alike): `slab_tprocv2_216rfb_2026-11-29_standard-r31`, files
`slab_tprocv2_216rfb_standard.bit` (sha256
`d24e985c75fe62aded899bcad5809e77779da1997e40fb6a488767183b5fd11f`) and
`slab_tprocv2_216rfb_standard.hwh` (sha256
`632cf2697594310c5776e026b4efe954e67d9486ee230722b02751de1e308073`),
firmware UID `0x22DB0931`. `qick.lab_release.default_firmware()` returns
it. It is the stock RF-board tProc v2 design with: weighted readout buffers
on all eleven readouts, `TIME_SYNC_PERIOD` 28, 8192 program words, an output
gate on every RF-board connector pin (closed until the library opens it, and
only opened when an RF board is detected), tProc triggers 0-4 also on PMOD0,
and tProc revision 31: lost-push flags (`FIFO_GUARD` 8), held pushes cleared
on a core reset, late-dispatch flags (`LATE_FLAG` 1) and the double-dispatch
fix.
- It does **not** have the DAC dither stage: the small-gain floor of the
  full-speed generators on an RF-board ZCU216 (see 0.2.450.1 below) is still
  there. Keep gains near 0.1 or above and set power with the card
  attenuators.
- It does **not** have the start-slip fix: in some program starts a
  full-speed generator plays every other pulse one fabric clock (1.67 ns)
  late. This shows as carrier phase with full-rate envelopes, and would
  presumably show as phase with a phase reset per pulse.
- Ran on a lab ZCU216 with an RF board (2026-12-11), with this release: constructs, opens the RF-board gate, reads its UID and tProc revision; an ordinary resonator sweep (averaged and decimated) matches the stock image's shape and scale within load-to-load scatter; the queue and late flags read clean on ordinary programs; mixer words read back correct; off-grid phase resets are refused. Timing met (WNS +0.003 ns).

The library also works on firmware without these features (stock tProc v2
images such as `qick_216_rfbv2`, revision 27, and older lab images, revision
21 and up): each feature below switches on only when the loaded firmware has
it.

Library, with lab firmware that has the feature:
- **Weighted readout buffers (all lab images, including r31) with no weights
  declared:** the library now loads the weight (0, -32768), a gain of exactly
  -1/2, and `acquire`, `acquire_decimated` and thresholding map the data back
  to a plain averaging buffer's scale, sign and offset. Before (and in
  upstream), the default weight multiplied each sample by -0.5j and the
  rounding down took off a signal-dependent part of an LSB; with readout
  signals of a few LSB per sample the result's magnitude then depended on
  the signal's phase, so a resonator sweep looked scrambled and differently
  on each bitstream load. `get_raw()` and the raw decimated buffer are not
  corrected (they hold -x/2 rounded down): code that reads raw data from a
  weighted readout with default weights must apply (y + 0.25) / (-0.5) itself. Declared weights and stock images
  are unchanged.
- RF-board output gate: `RFQickSoc216V1` opens the gate (`rfb_gate_gpio`)
  before configuring the cards, and keeps its status word in
  `soc.rfb_gate_status` (0xf: board seen, outputs enabled), with a warning if
  the outputs stay off. Needed on the r31 image: an older library cannot
  reach the RF board there. `RFQickSoc216V1(rfb_gate=False)` leaves the gate
  as it is.
- **Late-dispatch check (new behaviour on r31):** every round of `acquire`,
  `acquire_decimated` and `run_rounds` raises `RuntimeError` if the tProc
  played a timed instruction after its scheduled time. Programs that used to
  run with silently late pulses now stop with this error. In simulation of
  the tProc this includes a plain shot (readout config and pulse at t=0)
  with `final_delay` 0 or 0.05 us; 0.2 us was on time. On the board the
  boundary was between 0.1 us (late) and 0.15 us (on time); programs with a
  final delay of a few microseconds or more are not affected. Also a loop whose
  body takes longer than its period. Fix the program (longer `final_delay`,
  start the shot later, space instructions out) rather than ignore it.
- Lost-push check, as in 0.2.450.1, now also on the r31 image.
- Phase resets on the 28-tick grid (`TIME_SYNC_PERIOD`), as in 0.2.450.1;
  new for boxes, which so far ran stock images: the compiler refuses a phase
  reset off the grid and offers `align=`, `round_up_to_sync_tick()` and
  `reset_phases()`.
- Assembler accepts tProc revisions 30 and 31.
- Experimental generator `axis_sg_b_v1` (driver `AxisSgB`): only on the
  `standard-sgb` images, not on the default image.

Library, upstream bug fixes (all firmware; board-tested on upstream
firmware):
- `RFDC.set_mixer_freq` gives the NCO exactly the intended word; before, it
  could be one step (fs/2**48) low, a slow phase drift against a matched
  readout. New `get_mixer_word()` and `check_mixer_word()` read the word
  back.
- `RFDC.get_nyquist()` and `get_dac_curr()` read the converter instead of a
  possibly stale cache.
- The streamer checks for buffer overrun after each transfer and uses each
  readout's own buffer size: a new `RuntimeError` where data were silently
  overwritten.
- Warnings when a readout trigger comes before the buffer has re-armed, and
  when a readout configuration lands inside an open readout window; a
  readout length of 0 samples is refused.
- QICK box (ZCU216 RF board): `DacRfCard216.disable_all()` switches the RF
  Out card's supplies off (it used the RF In card's names); readouts on ADC
  tiles 0 and 3 are no longer linked to a daughter card; a lowpass, highpass
  or bypass request through `set_filter()` no longer raises `TypeError`.
  ZCU111 RF board: `BiasAD5781.set_volt()` no longer raises.
- `set_dac_avtt()` and `control_fan()` find the ZCU208/ZCU216 port expander
  by its label instead of assuming `/dev/gpiochip2`; ZCU208 CLK104 DAC PLL
  reference enabled correctly.
- Documentation: what the weighted buffer does with weights (upstream's
  default -0.5j; the lab default is above), sweep steps rounded down, short `final_delay` makes the
  next shot's first entries late, SPI slave-select comment.
- `prepare_round` resets the tProc before arming the buffers (already in
  0.2.450.1; one copy kept).

Also new: module `qick.freqplan` (frequency planning from a saved config,
not used by anything else); `qick.lab_release.default_firmware()`.

Not included: the daughter-card bus lock, the SPI wait, the nested
card-select change, the gain-rounding option, the short-`final_delay`
warning, the box-detection module and the `rfbox` driver.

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
