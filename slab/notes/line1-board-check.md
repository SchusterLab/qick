# Line 1 board check (stock plus fixes)

What a board run on a line-1 image has to show before any of its fixes is offered upstream
(`slab/README.md`, "Three firmware lines"). The image is upstream's RF-board ZCU216 standard design
with only the fixes listed in `qick_lib/qick/LAB_RELEASE.md`, "Line 1". Run every check on the line-1
image and on the true stock image (upstream's released bitstream for the same design, or a 2024.1 build
of `upstream/main` if one exists), same board, same cabling, same library apart from the fixes:
install the library from `lab/line1` for the line-1 image and from upstream for stock.

Measured numbers stay out of the repository; record them in the board-test results.

## 0. Identity

- sha256 of the `.bit` and `.hwh` against the manifest entry (`"line": 1`). Line 1 has no UID register
  (the UID is in USR_ACCESS, readable over JTAG only); the hashes identify it.
- `soc` prints the stage `dac_zc_0` on DACs 00-03 and nothing else that stock lacks.

## 1. B29, the alternating one-clock slip (crossing fix)

Same method as the original finding (UPSTREAM-LOG B29):
- Carrier inside a full-rate envelope (`outsel='input'`) on a tile-0 generator, pulse times and shot
  period whole numbers of generator clocks apart, three pulses per shot (an odd number of FIFO words).
- At least 10 program starts (reload the program between starts), and at least 3 bitstream loads or
  power cycles; 10000 shots per start.
- Shift all times by 0 to 27 tProc ticks (all residues of the 28-tick common period) in at least one
  load.
- Pass: no start shows the two equal clusters one generator clock of phase apart, alternating from
  pulse to pulse. Stock, same session: some starts do (reproduces the bug on this board).
- Also run with four pulses per shot: on stock the fixed offset of one pulse appears in affected
  starts; on line 1 nothing.
- Expected residue (from the design, not a failure): in a given load, at most one tick residue of 28
  may give a constant one-clock offset for all pulses at that residue, no alternation. Record which.
- Readout configurations (dynamic readout, 430.08 to 307.2 MHz crossing): change the readout frequency
  on alternate shots at two adjacent ticks; the readout phase of each shot must not alternate.

## 2. Latency against stock

- Time of arrival of a tile-0 generator pulse at the ADC (edge of a const pulse in a decimated trace,
  or the phase slope over frequency), all 28 tick residues, line 1 against stock.
  Expected (simulation): line 1 about 2.1 ns earlier (1.28 generator clocks) on gens 0-3; the spread
  over residues no larger than stock's spread without the slip (stock 1.1-1.65 ns).
- Same for a readout-configuration change: about 2.2 ns earlier (0.67 readout clocks).
- Generators on tiles 1-3 and the readout triggers: identical to stock within the measurement.

## 3. B9, the low-amplitude error (dither stage)

- Stage off (the default of the line-1 library): the small-gain set of T12 (gain registers 1-256 at
  phase 0 and 180) must equal stock within noise (the stage in bypass is bit-exact; this checks the
  build).
- `QickSoc(dac_dither=True)`: the floor at gain registers 1-64 is gone (below 1 unit), as on the lab
  zc image.
- Noise cost, on a quiet path (DAC to ADC through a pad, not the fridge line, where the chain's noise
  hid it): single-shot sigma with dither on and off for a gain-0 pulse and a small tone. Model: 295 LSB16
  rms over the whole Nyquist band (about -41 dBFS, -138 dBFS/Hz at 9584.64 MS/s), about 4.3 units rms
  per quadrature in a 1 us window.
- Recommendation to the maintainers (decided for line 2 on 2026-12-06, ideas tracker F13): dither on by
  default for outputs the configuration shows are AC-coupled RF (RF Out cards). Never for DC Out or
  unknown outputs. It is set once at initialization, and a hand setting always wins. Line 2 already does
  this (`dac_dither='rf'`).
- Line 1 stays opt-in until this board run. The noise number above is what the recommendation has to
  stand on.

## 4. The tProc and library fixes

- B1 (held push): stop an acquisition while the tProc is paused on a full trigger queue (as T02 A),
  then run a short program; all its readout windows arrive (stock: some runs lose the first windows).
  Line 1 has no late flag, so count windows and check their content.
- B5 (reset before arming): abort an acquisition mid-run, then `acquire` a known program; the first
  result is not a stale window (no shift by one).
- B2 (double dispatch after a time stop) needs a time stop right after a pop; it is simulated only.
- B23 (SPI wait): on a box, bias DAC writes and read-back as T11 does.
- B28 (`BiasAD5781.set_volt`): the RF-board box uses DAC11001 parts; not testable here.

## 5. Regression of ordinary programs

Same programs on stock and line 1; everything must agree within noise except the tile-0 timing shift
of section 2:
- CW and const pulses on one DAC of each tile, several frequencies and gains: amplitude and phase.
- Gaussian and flat-top pulses, `reset_phases()` and phase reproducibility across program starts.
- `acquire` and `acquire_decimated` on two readouts, frequency and gain sweeps in the tProc.
- A long run at a high shot rate (streamer), and a program that is stopped and restarted.
- The library's offline tests pass on the `lab/line1` checkout.
