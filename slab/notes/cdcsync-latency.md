# B29: one-clock pulse slip in the tProc-to-generator crossing

Branches: `feat/cdcsync-fixed-latency` (the fix on top of `upstream/main`, the upstream pull request
candidate), `lab/zc-cdcsync` (that branch merged into the lab image line `lab/dac-zero-crossing`,
plus lab build constraints). Benches: `slab/sim/cdc_slip/`. UPSTREAM-LOG entry: B29.

## Symptom

In some program starts a full-speed generator on DAC tile 0 plays every other pulse one fabric
clock (1.669 ns at 599.04 MHz) late. It alternates strictly from pulse to pulse, and the state does
not change for the rest of the program. Other starts are clean. With plain DDS pulses the slip only
moves the envelope by 1.7 ns, which is easy to miss. With the carrier inside the envelope (a
full-rate envelope), the carrier phase jumps by 360 x f x 1.669 ns on alternate pulses.

## Mechanism

The tProc time comparison runs on the tProc timing clock (clk_dac2, 430.08 MHz). Ports 0-3 cross
to the tile-0 generators (clk_dac0, 599.04 MHz) through `axis_cdcsync_v1_0`. That block is one
`xpm_fifo_async` shared by all four ports: same-tick writes are merged into one word, and the
read side takes a word when all outputs are ready.

The read side learns of a write from the Gray-coded write pointer, through two synchroniser stages.
Each write changes one pointer bit: bit 0 on every other write, bit 1 on every fourth, and so on.
Each bit has its own route to its synchroniser. The design declares the two clocks asynchronous,
so only XPM's bus-skew limit bounds the difference between those routes, and that limit is about
one clock.

The clocks are locked to each other (28 tProc clocks = 39 generator clocks), so a pulse at a given
tick always meets the read clock at the same phase. Suppose a read edge falls between the arrival
of bit 0 and the arrival of the other bits. Then the words that change bit 0 are seen one read
clock earlier or later than the words that change the other bits. The latency then depends on how
many words went through the FIFO before, and that alternates when every pulse is one word.

Which phase a program gets depends on where its time origin falls in the 28-tick common period
relative to the clocks.
- Upstream images have no `TIME_SYNC_PERIOD`, so the phase changes from start to start.
- Lab images align time zero to the period (`TIME_SYNC_PERIOD = 28`), so the phase is fixed until
  the tile clocks restart.

A pulse on generator 1, 2 or 3 also advances the shared pointer, so it changes the parity of the
next pulse on generator 0.

### Scope in the standard design

| Path | Crossing | Affected |
|---|---|---|
| tProc ports 0-3 -> tile-0 generators (`sg_translator_0..3`, clk_dac0) | `axis_cdcsync_v1_0`, N = 4 | yes |
| tProc port 4 -> `axis_tmux_v1_0` -> dynamic readout configurations (`sg_translator_16..18`, clk_adc2 307.2 MHz) | `axis_cdcsync_v1_2`, N = 3 | yes: same class (configuration takes effect one readout clock early or late) |
| tProc ports 5-15 -> generators on tiles 1-3 | none: clk_dac2 is the tProc timing clock | no |
| tProc triggers -> readout buffers (`trig_*_o`) | single-bit synchroniser in the buffer | no alternation. Phase-dependent by at most one clock, constant within a start. |

## Reproduction in simulation

`slab/sim/cdc_slip/run_fix.sh` runs the real clock ratio (exact 28:39 or 28:20, femtosecond time
base) at 28 phases of the read clock. Each phase gets:
- 40 writes at one slot of the period;
- 56 writes over all slots;
- 20 adjacent-tick pairs on two ports;
- a back-pressure burst.

`check.py` gives the verdicts.

RTL simulation of the real `xpm_fifo_async` has no route delays. With equal delays the latency is
one value per phase. It moves by up to one clock with the phase, which is the tick-to-clock
rounding. `fifo_skew_model.sv` is the same FIFO with a separate delay on Gray bit 0. It reproduces
the slip:

| Model (generator path, 599.04 MHz) | Phases where pulses alternate |
|---|---|
| stock, equal delays (`xpm`) | 0 / 28 |
| stock, bit 0 0.5 ns earlier than the other bits (`skew`) | 9 / 28 |
| stock, 1.6 ns skew | 27 / 28 |
| stock, 0.5 ns skew, a dummy write to another port between pulses (`EXTRA=-testplusarg dummy`) | 0 / 28 |

## Fix

`fifo_dc_fixlat` (in `axis_cdcsync_v1/src/`, written from the board finding on
`lab/cdcsync-latency` and taken over here) replaces `xpm_fifo_async` in `cdcsync`.
- A word becomes visible on the read side when one toggle wire changes. The wire flips once per
  write and goes through one synchroniser, so every word takes the same path.
- The Gray pointer still crosses. It only bounds how many words may be read, and it recovers words
  whose toggle was not seen (catch-up after `CATCHUP` = 3 idle read clocks).

Added here:
- `TGL_GAP` (IP parameter, default 1). The readout crossing has a read clock slower than the write
  clock, so two writes on adjacent ticks toggle twice within one read period and cancel. Both
  words, the first one included, then waited for the catch-up path, 2.5 read clocks late, in
  24 of 28 phases. `TGL_GAP` spaces the toggles at least that many write clocks apart, so such
  words are announced at times fixed by their ticks. The stock RF-board design now sets
  `TGL_GAP 2` on `axis_cdcsync_v1_2`. The generator crossing keeps 1, because its read clock is
  faster than the write clock and every toggle is seen.
- IP metadata: parameter, checksums, coreRevision 12.
- Constraints (lab build, `slab_tprocv2_216/cdcsync_fixlat.tcl`, implementation only):
  - `set_bus_skew` of 0.8 ns on {toggle, Gray write pointer} -> first synchroniser stage;
  - 1.5 ns on the read pointer back;
  - `set_max_delay -datapath_only` as well, though it ranks below the design's
    `set_clock_groups -asynchronous`, which is why the bus skew carries the requirement.

  Without a bound, a pointer bit routed more than one read clock after the toggle sends its words
  to the catch-up path. The latency then depends on the pointer value again. Simulated with the
  pointer 3.3 ns late, every phase alternates by 3 to 4 clocks.

| Fixed crossing (`fixlat`) | Result |
|---|---|
| generator path, 0.5 ns pointer skew | 0 / 28 alternate, pairs and back-pressure clean |
| generator path, pointer 3.3 ns after the toggle (constraint violated) | 28 / 28 alternate |
| readout path, `TGL_GAP` 1 | first word of adjacent-tick pairs delayed in 24 / 28 phases |
| readout path, `TGL_GAP` 2 | clean |

Randomised two-clock test (scratch bench, scoreboard):
- random write and read enables;
- write faster and slower than read, at the design's ratios and non-rational ones;
- `TGL_GAP` 1-3;
- four skew sets.

Nothing is lost, duplicated or reordered, and the FIFO drains completely.

### Simultaneous starts on several generators

Same-tick writes to several tile-0 generators are one FIFO word, so they leave together. Writes on
adjacent ticks are 2.33 ns apart. That is longer than the 1.67 ns read clock, so every toggle is
seen and no word takes the catch-up path while the skew bound holds. In the bench, the first word
of a pair leaves with the single-word latency at all phases.

## Latency change users see

From write edge to the read edge that presents the word, in simulation without route skew:

| Path | Stock (`xpm_fifo_async`) | Fixed | Change |
|---|---|---|---|
| tile-0 generators (599.04 MHz) | 8.80-9.77 clocks (14.7-16.3 ns) | 7.52-8.48 clocks (12.6-14.2 ns) | 1.28 clocks, 2.1 ns earlier |
| readout configuration (307.2 MHz) | 7.46-8.43 clocks | 6.79-7.75 clocks | 0.67 clocks, 2.2 ns earlier |

The range in each row is the tick-to-clock rounding over phases. Averaged over the 28 phases the
generator path is 9.29 clocks stock and 8.00 fixed (bench re-run 2026-12-06, same result).

**Not seen on a board.** The prediction was that tile-0 pulses would move about 2 ns earlier
relative to triggers, to tiles 1-3 and to readout windows. On a board, the lab image with the stock
crossing and the lab image with the fix were measured with the same script, one load each: DDS
pulse middle minus readout window start, averaged over the 28 tick phases. The difference was a small fraction of
the prediction. What was checked:
- The two images differ only in this crossing and in the DAC stage (`dac_zc`). The stage replaces a
  6-register slice with 6 registers, which the stage bench checks (output = input 6 clocks later).
  The hwh files show no other parameter or connection difference.
- The readout trigger goes from the tProc straight to the buffer and never passes through the
  crossing. The readout configuration does pass through `cdcsync_v1_2`, but it only sets the
  frequency and is sent microseconds earlier. The measurement therefore does not cancel the
  change by construction.
- Routes: the bus-skew reports of the two routed designs give the toggle of the fixed FIFO a
  relative delay of 0.76-1.92 ns (min-max, slow corner). The stock Gray write pointer gets
  0.24-1.65 ns. Averaged over phases, a route delay adds to the latency directly. So the fixed
  crossing is later by an estimated 0.3-0.9 ns, not by 2 ns.

At least about 1.2 ns of the predicted change is not explained. A single load per image cannot
separate a 2 ns change from terms that are set once per load and lie outside the fabric logic:
- the RF-DAC and RF-ADC datapath latency (multi-tile sync is off);
- where the window start rounds at the trigger synchroniser (up to one readout clock, 3.26 ns),
  which depends on the phase of the readout clock against the tProc clock.

Against this explanation, the few lab loads measured so far (two images and a third with a
different generator, corrected for its 2 clocks) agree to well under a generator clock. This would need several
loads of each image, or a same-load reference: a tile-1..3 generator (no crossing) on the same
readout and trigger. Until then, quote no latency change for users. Re-measure time of flight and
trigger offsets after any change of image, as always.

Decision for the lab image: take the shift and do not pad.
- Stock latency already moves by up to one generator clock with the clock phase from one power-up
  to the next, so calibrations carry that spread anyway.
- A pad stage cannot restore stock latency exactly, because the difference is a fraction of a
  clock that depends on the phase.
- The lab image stays identical to the upstream candidate.

## What remains

- Metastability of the toggle synchroniser. The clocks are related, so write edges meet the read
  clock on a grid of 28 phases 59.6 ps apart. On a power-up where one grid point falls inside the
  synchroniser's aperture plus jitter, pulses at that tick residue mod 28 can come out one clock
  late at random.
- Sampling on the falling edge does not help: half a read clock is 14 grid steps.
- Declaring the clocks related is not valid either, because the tile PLL phases are not fixed by
  the design.
- Two ways to remove it:
  - an MMCM-shifted sampling clock calibrated at start-up;
  - releasing words by tick count instead of by sampling. `axis_cdcsync_det`
    (`make_bd.py --cdc-det`, off) does this: it aligns once from one marker bit and gives no
    per-word sampling at all. It costs 3-5 generator clocks of extra latency, and the frame
    alignment adds up to about one clock of power-up-to-power-up spread. It was simulated only.

## Stock image without a rebuild

Make the number of FIFO words per pulse even. After each tile-0 pulse, write once more to an unused
tile-0 generator (1-3), for example a zero-gain pulse, at a tick that no other tile-0 port uses.
Every real pulse then changes the same pointer bit, so the latency is the same for every pulse in a
start. It is still phase-dependent from start to start, by up to one clock. The bench confirms
this (`dummy`, 0 / 28).

Cost: one extra tProc instruction per pulse and one tile-0 generator kept free. In each program the
count of words to ports 0-3 must be even, and that includes pulses on generators 1-3.

## Board check (measurement side)

1. Reference tone inside a full-rate envelope (carrier in the envelope, so a one-clock slip turns
   the phase by 360 x f x 1.669 ns). Use several pulses per shot, single shots kept, 20 or more
   program starts. Run with an odd number and with an even number of words per shot.
   - Expected on the fixed image: one phase cluster in every start, no alternation, no fixed
     offset between segments.
   - On the stock image: some starts alternate (lag-1 correlation -1).
2. DDS pulse against a trigger, on stock and on the fixed image: the simulation predicts the tile-0
   pulse about 2 ns earlier on the fixed image. The first board comparison (one load each) did not
   show it. See "Latency change users see": repeat over several loads, with a tile-1..3
   generator as a same-load reference.
3. Readout configuration: two readout configurations on adjacent ticks followed by a readout with
   phase reset. The demodulated phase should be the same in every start.
