# QICK II envelope capacity

The lab head, 2026-12-21: "Also the 1.9us seems very small for the whole board, though if we have
parametric envelopes perhaps it might be ok. How much do we have in the current firmware".

This note answers that question and lays out four ways to get more envelope time from the memory
the full-board target already has. Script: `slab/sim/qick2_envelopes/env_capacity.py`
(`capacity`, `const`, `interp`, `stretch`, `stream`). Everything below is from that model and from
the existing generator notes (`qick2-generator.md` §4.3 and §11); nothing here is measured on a
board. No RTL is changed.

## Answers from the lab head (2026-12-21)

- "I think our normal lab build has full rate generators". So the comparison that matters per
  DAC is the lab's full-rate `axis_signal_gen_v6` builds: 16k-64k samples at 9.58 GS/s, which is
  1.7-6.8 µs per DAC. A 4096-word QICK II tone holds 65536 samples (7.62 µs at 8.6 GS/s), which
  matches the largest of those. The g1 drive's 1024 words (16384 samples, 1.9 µs) matches the
  smallest.
- Option 1: "1. we already do this typically". Stock `const`-style pulses read no memory, so
  QICK II must have constant segments too. **Required, not optional.**
- Option 2: "2. could work perhaps".
- Option 3: "3. probably a good idea for most things".
- Option 4: "4. probably painful but I guess could be ok for slow parametric stuff, but perhaps
  then could just be done on the risc core in software". DDR streaming is dropped; slow
  parametric waveforms come from the conductor writing gain, phase and frequency in software
  (section 5).

## 1. How much there is

Clocks at N = 35: G = 537.6 MHz, DAC 8.6016 GS/s, 16 samples per G clock. An envelope word holds
16 complex 16-bit samples (512 bits).

**Today, per tone** (one stored complex sample per R DAC samples; R = 1 is what QICK II does now):

| Memory | R = 1 | R = 4 | R = 8 | R = 16 |
|---|---|---|---|---|
| 512 words (8 RAMB36) | 0.95 µs | 3.8 µs | 7.6 µs | 15.2 µs |
| 1024 words (8 URAM; the g1 image's drive) | 1.90 µs | 7.6 µs | 15.2 µs | 30.5 µs |
| 4096 words (8 URAM) | 7.62 µs | 30.5 µs | 61.0 µs | 121.9 µs |

**Whole board.**

| | Envelope time |
|---|---|
| Lab full-rate builds (`axis_signal_gen_v6`, 16k-64k samples) | 1.7-6.8 µs per DAC |
| Stock image on the test board: DAC 00-03 full speed (6.8 / 1.7 / 3.4 / 1.7 µs) + ten int4 generators (19-38 µs each) | about 260 µs |
| QICK II g1 image (one drive, one readout tone) | drive 1.9 µs, readout 7.6 µs |
| QICK II x16-ref (9 × 4096-word URAM tones + 7 × 512-word block-RAM tones), R = 1 | 75.2 µs |
| the same memory played at R = 4 / 8 / 16 | 301 / 602 / 1204 µs |

(Earlier messages said "about 67 µs" for x16-ref; that used 9.58 GS/s. At N = 35 it is 75 µs.)

**Why QICK II has less than stock.** Stock's int4 generators store one complex sample per fabric
clock (430 MS/s) and interpolate by 4 in a FIR; the RF-DC interpolates further. QICK II stores
every DAC sample (8.6 GS/s), 20 times more samples per microsecond.

**Why the full-board build cannot simply add memory.** x16-ref already uses 72 of the 80 URAM
(90 %); envelope memory is 8 URAM per tone whatever the depth up to 4096 words, because the word
is 512 bits wide. Block RAM is at 38 %, LUTs at 77 % (and timing fails by 0.167 ns inside a
player), DSP at 21 %. So whatever is added should spend DSP and a little block RAM, not LUTs.

**Two things worth knowing now.**
- The g1 image's 1.9 µs is a configuration choice, not the architecture: its 1024-word drive
  memory already occupies 8 URAM, the same as 4096 words. Setting `envelope_words = 4096` on the
  drive gives 7.6 µs for no extra resource (one rebuild).
- The readout's flat envelope is stored sample by sample (`rows.py` `_load`: full-scale samples of
  the readout length). A 5 µs readout takes 2688 of the 4096 words (66 %); a 10 µs readout does not
  fit at all. Section 2 removes this.

## 2. Option 1: constant segments with no memory

**What.** A pulse-table field `src` with value "constant" makes the player send the wave word with
outsel 1 (carrier only) instead of outsel 0 (carrier × envelope). The generator already implements
outsel 1 and reads nothing from the envelope memory for it (`qick2-generator.md` §11.5, RTL checked
bit-exact with random memory contents). Today the player hard-wires outsel 0
(`qick2_player_axi.sv`, wave word `w[145:144]`).

**Equivalence (model, `env_capacity.py const`).** In the generator's bit model, outsel 0 with a
stored (32767, 0) envelope gives x = round(c·32767, 17), and outsel 1 gives the same formula.
Checked on 200 random pulses (frequency, phase, gain, start time): **0 of 12800 samples differ**,
with the outsel 1 pulses reading a memory filled with random words. So a library can replace any
flat stored stretch by a constant segment and the DAC samples do not change by one bit.

**What it frees.** Readout pulses (all of the readout memory except shaped edges, and no length
limit from memory: a wave word plays up to 65535 clocks = 122 µs, and longer as chained words),
flat-top plateaus (a flat-top becomes rise from memory, constant plateau, fall from memory: three
back-to-back starts, phase-continuous because the carrier follows absolute time), and CW.

**Cost.** Two bits in the pulse-table entry (240-bit entries sit in 4 RAMB36, 288 bits wide: free)
and two wires into the wave word. Under 50 LUT per player, nothing in the generator, nothing in the
sequencer. Risk: very low. 16 tones: under 1 k LUT.

**Checks.** `player_emu.Pulse` gets `src`; the emulator's sample model treats "constant" as
envelope = 32767 (bit-exact, shown above); the replay bench (`slab/sim/qick2_player/tb_replay.sv`)
compares the wave words; one board test plays a flat-top both ways and compares ADC loopback.

## 3. Option 2: interpolated playback, rate chosen per pulse

**What.** Between the envelope read and the product, an interpolator turns one stored sample per R
DAC samples into 16 samples per clock. R ∈ {1, 4, 8, 16} is a per-pulse field, so a short sharp
pulse still plays at full rate and a long smooth one at R = 16 from the same memory.

**Quality (model, `env_capacity.py interp`).** Stored at FS/R, 16 bits, 0.9 of full scale; error
against the shape sampled at the DAC rate. Max error in LSB16 / rms error relative to the pulse /
worst error beyond the stored rate's Nyquist band, relative to the envelope's spectral peak
(this is where the images land: at k·FS/R from the carrier, i.e. 537.6 MHz apart at R = 16,
1075 MHz at R = 8, 2150 MHz at R = 4). Methods: sample repetition (what RISC-Q and QubiC do),
linear, Catmull-Rom cubic (4 taps), Nyquist windowed-sinc polyphase with 8 taps per phase.

DRAG Gaussian, 8σ long, β = 0.5 ns:

| σ | R | hold | linear | cubic | polyphase 8 |
|---|---|---|---|---|---|
| 2 ns | 4 | 3108 / −22 / −30 | 196 / −47 / −55 | **10 / −72 / −74** | 10 / −70 / −72 |
| | 8 | 7151 / −15 / −24 | 785 / −35 / −43 | 88 / −52 / −53 | **10 / −68 / −69** |
| | 16 | 14484 / −9 / −18 | 2891 / −23 / −30 | 1046 / −31 / −33 | 215 / −43 / −44 |
| 4 ns | 4 | 1558 / −28 / −37 | 50 / −59 / −68 | **7 / −84 / −92** | 9 / −73 / −76 |
| | 8 | 3624 / −21 / −32 | 195 / −47 / −57 | **9 / −72 / −75** | 11 / −70 / −72 |
| | 16 | 7546 / −15 / −25 | 729 / −35 / −45 | 88 / −53 / −55 | **11 / −69 / −69** |
| 10 ns | 4 | 624 / −36 / −46 | 9 / −75 / −85 | **5 / −87 / −103** | 10 / −75 / −80 |
| | 8 | 1455 / −29 / −40 | 32 / −63 / −75 | **8 / −83 / −97** | 9 / −73 / −76 |
| | 16 | 3111 / −23 / −34 | 126 / −51 / −62 | **7 / −78 / −82** | 11 / −71 / −72 |
| 20 ns | 16 | 1558 / −29 / −41 | 32 / −63 / −75 | **7 / −85 / −98** | 9 / −73 / −75 |

Flat-top with cosine edges, plateau 200 ns:

| Edge | R | linear | cubic |
|---|---|---|---|
| 10 ns | 4 / 8 / 16 | 39 / 154 / 557 LSB16 | 12 / 48 / 207 LSB16 |
| 40 ns | 4 / 8 / 16 | 3 / 10 / 39 | 1 / 4 / 13 |

The floor of about 8-10 LSB16 is the 16-bit rounding of stored and output samples.

Rule of thumb (model):
- Sample repetition is wrong by percents of full scale; never use it for shaped pulses.
- Linear is good for σ ≥ 10 ns at R ≤ 8 and for σ ≥ 20 ns at R = 16 (≤ 32 LSB16, images ≤ −74 dBc).
- Cubic is within the 16-bit floor for σ ≥ 4 ns at R ≤ 8 and σ ≥ 10 ns at R = 16.
- 8-tap polyphase is the only one good at σ = 2-4 ns and R = 16, at twice cubic's multipliers.
- For a drive, images at 537.6 MHz from the carrier (R = 16) can fall on a neighbouring qubit;
  a spec of ≤ −60 dBc there means: R = 16 only for σ ≥ 10 ns (cubic) or σ ≥ 4 ns (polyphase 8).

**Stock's int4 interpolator, for comparison (model from its coefficient vector, not measured).**
`axis_sg_int4_v2/src/fir_0/fir_0.xci` lists 21 taps (6, 0, −4, −3, 5, 6, −6, −13, 7, 44, 64, 44,
7, −13, −6, 6, 5, −3, −4, 0, 6). Its four polyphase branches sum to 36, 34, 44 and 34: the four
output phases have gains that differ by up to ±13 %. Modelled, that puts images at multiples of
the 430 MHz envelope rate at about −22 to −25 dBc and leaves the envelope 15-19 dB (rms) from
the intended shape, whatever the pulse. This is consistent with the library's known FIR
workarounds (overshoot → `MAXV_SCALE = 0.9`, the zero-gain pulse after flat-tops), but it is a
reading of the coefficient file, not a measurement: check it on a board (loopback capture of an
int4 Gaussian) before reporting it upstream.

**Better weights (added 2026-12-21).** The cubic in these tables passes through raw samples. The
same 4 taps with B-spline weights and fitted coefficients do much better; see section 9, which
supersedes the cubic numbers and the rules of thumb here.

**Cost per tone (estimates; §4.3 measured the linear ×4 LUT version at about 1.7 k LUT).**

| | LUT | FF | DSP | RAMB36 |
|---|---|---|---|---|
| linear, in DSP slices (a + (b − a)·w per lane and component) | ~0.6 k (lane select, history, control) | ~1.5 k | 32 | 0 |
| linear, shift-add in LUTs | ~2 k | ~1.5 k | 0 | 0 |
| cubic, in DSP | ~0.8 k | ~2.5 k | 128 | 0 |
| cubic, in LUTs | ~9 k | ~4 k | 0 | 0 |
| polyphase 8, in DSP (mirrored phases share coefficients through the pre-adder) | ~1 k | ~4 k | ~128-256 | 0 |

16 tones: linear in DSP 512 DSP (total 1424, 33 %); cubic in DSP 2048 DSP (total 2960, 69 %).
The LUT version of either is not affordable on x16-ref (77 % LUT already).

**Placement and timing.** In the generator, after the envelope memory's output register and before
the complex product; DSP cascades with a register per stage. Nothing in the player's sequencer
(where x16-ref's worst path is). It adds a fixed latency (about 4-6 G clocks for cubic: two stored
samples of look-ahead plus the DSP pipeline), the same for every rate so the DAC latency stays one
number per tone; the configurator already equalises generator latencies (`schema.py` generator
pipeline options). Risk: low to moderate, the main risk being congestion near the URAM columns
on a 77 %-LUT chip, not the logic itself.

**Memory side.** A 512-bit word holds 16 stored samples, so at rate R the read address advances
every R clocks (one word per 16 clocks at R = 16), a 16:1 lane select (32 bits wide) picks the
16/R stored samples each clock needs, and a 4-sample history register feeds the cubic taps. The memory layout and the PS loading path stay as they are.

## 4. Option 3: parametric envelopes

Two ways, with very different costs on the full-board chip.

**3a. Gain-ramp polynomials** (designed in `qick2-generator.md` §11). Piecewise-linear gain ramps
are built (RAMPS = 1) and checked bit-exact in RTL; quadratic (recommended there) would add about
3.5 k LUT per channel, the DRAG quadrature as its own ramp another 2.6 k LUT and 16 DSP. Each
segment is a pulse start (a Gaussian of 8 quadratic segments is 9 table entries and 9 schedule
entries per use) and at most one segment per clock. On 16 tones that is about 100 k LUT: it does
not fit x16-ref. It stays the right tool for flux and baseband ramps and slow edges on the few
channels that need them.

**3b. Time-stretched unit shapes (new here).** Each tone keeps a small table of unit shapes, for
example a 1024-point Gaussian over ±4σ for I and its derivative for Q (DRAG), a cosine edge, an
erf edge. A pulse names a shape and a 24-bit step (table points per stored sample, computed by the
library from the duration); a phase accumulator walks the table with linear interpolation between
table points, and the Q table is scaled per pulse by β/σ (16 bits). The result is the stored-rate
stream that Option 2's interpolator expects, so any σ comes from one table with no envelope memory.

Model (`env_capacity.py stretch`), DRAG Gaussian, β = 0.5 ns, max error LSB16 / rms dB / images dBc:

| σ | R = 4 cubic | R = 8 cubic | R = 16 cubic | R = 16 linear |
|---|---|---|---|---|
| 2 ns | 10 / −72 / −74 | 88 / −52 / −53 | 1051 / −31 / −33 | 2902 / −23 / −30 |
| 4 ns | 9 / −82 / −93 | 9 / −72 / −75 | 90 / −52 / −55 | 784 / −35 / −45 |
| 10 ns | 8 / −84 / −103 | 9 / −82 / −98 | 9 / −77 / −81 | 127 / −51 / −63 |
| 20 ns | 8 / −86 / −105 | 9 / −84 / −103 | 10 / −82 / −97 | 32 / −63 / −75 |
| 100 ns | 8 / −87 / −106 | 9 / −86 / −103 | 10 / −85 / −104 | 9 / −84 / −99 |

The table walk adds nothing measurable beyond the interpolator: the numbers equal Option 2's with
stored samples. So with 3b the shape families a gate set uses cost no envelope memory at any length,
and the memory is left for arbitrary shapes.

Cost per tone (estimate): the table reads scale with stored samples per clock (16/R): at R = 4, 4
samples per clock, each needing two table points, so 4 copies of a dual-port RAMB36 (1024 × 32
bits complex: 1 tile each), 8 DSP for the between-point interpolation and 4 for the Q scale, a
32-bit accumulator and control (~0.4 k LUT, ~0.8 k FF). About 4 RAMB36, 12 DSP, 0.4 k LUT per tone;
16 tones: 64 RAMB36 (+6 %), 192 DSP (+4.5 %), ~6 k LUT (+1.5 %). Deeper tables (several shapes,
4096 points) cost 4 tiles per copy. Not available at R = 1 (16 samples per clock would need 16
copies); short pulses at full rate stay in memory.

Pulse-table fields: shape (2-3 bits), step (24 bits), Q scale (16 bits). If a pulse's duration
comes from a slot, the step must too (the player cannot divide): a second slot, or a reciprocal
table (deferred).

## 5. Option 4: streaming from DDR (dropped; slow waveforms from the conductor instead)

**Replacement.** The conductor (the RISC-V core) writes the gain, phase or frequency of a playing
tone, or pushes a start with new values, while the hardware holds or ramps between writes. On the
board a pushed start costs about 390 ns of conductor time (measured 2026-12-20; the emulator says
190 ns). Taking that as the cost of one update:

| Channels updated | Update interval per channel | Updates per second per channel |
|---|---|---|
| 1 | 0.39 µs | 2.6 M |
| 4 | 1.6 µs | 640 k |
| 16 | 6.2 µs | 160 k |

If each update holds a value, a channel follows waveforms up to about half the update rate:
1.3 MHz on one channel, 80 kHz each on 16 channels. If each update starts a linear gain ramp
(RAMPS, already built and bit-exact), the output is piecewise-linear between updates, which is far
smoother. For example, a 100 µs flux or amplitude ramp in 256 linear pieces needs one update every
0.39 µs: one channel at full conductor load, or 16 channels with 16 pieces each. This covers slow
flux ramps, adiabatic sweeps, slow chirps and feedback-driven updates with intervals in the
microseconds. It does not cover shaped gates (tens of ns); those come from memory and unit shapes.
The conductor is also what sequences gates, so its time spent on waveforms is taken from that.
The cost per update is to be measured as a slot write rather than a full start; it may be lower.

The original streaming analysis is kept below for reference.

For long unique waveforms (optimal-control pulses, bosonic-code gates, measured predistortion
inverses), samples come from DDR through a per-channel FIFO into the same stored-rate stream.

| R | per channel | 16 channels | FIFO for 2 µs of DDR latency |
|---|---|---|---|
| 1 | 34.4 GB/s | 550 GB/s | 69 kB |
| 4 | 8.6 GB/s | 138 GB/s | 17 kB |
| 8 | 4.3 GB/s | 69 GB/s | 8.6 kB |
| 16 | 2.15 GB/s | 34 GB/s | 4.3 kB (2 RAMB36) |

At R = 1 streaming is out of the question. At R = 16 a handful of channels fit: a 64-bit DDR4-2400
interface peaks at 19.2 GB/s, and the PS-PL HP ports at about 5 GB/s each; the board's actual
DDR grade, the PL-side DDR (if fitted) and the sustained efficiency need checking. So streaming is
for a few channels with long unique waveforms, at R ≥ 8, not a general replacement for on-chip
memory. Cost per streamed channel (estimate): a DMA/datamover and FIFO, 3-5 k LUT and 2-5 RAMB36,
plus the interconnect. Risk: moderate (bandwidth guarantees, underrun handling: a dry FIFO must
flag, like the player's underrun).

## 6. Effective envelope time with each combination (x16-ref memory, no extra URAM)

| Combination | Shaped envelope time, board | Flat segments | Standard shapes (Gaussian, DRAG, cosine, erf) | Long unique waveforms |
|---|---|---|---|---|
| today | 75 µs (7.6 µs per URAM tone, 0.95 µs per block-RAM tone) | use memory | use memory | ≤ 7.6 µs per tone |
| + Option 1 (constant) | 75 µs | free, any length | use memory | ≤ 7.6 µs per tone |
| + Option 2 (per-pulse R) | 301 / 602 / 1204 µs at R = 4 / 8 / 16 | free | use memory, 4-16 × less | ≤ 30-122 µs per URAM tone |
| + Option 3b (unit shapes) | as above, all for arbitrary shapes | free | free, any length | as above |
| + conductor updates (replaces Option 4) | as above | free | free | slow parametric waveforms of any length, updates every 0.4-6 µs per channel |

## 7. Recommendation

Revised 2026-12-21 after the waveform compiler (section 9), which measures what each primitive
is worth on realistic pulses.

1. **Required, now:** constant segments (Option 1), and the g1 drive at 4096 words. Very low risk.
2. **Next, the one to build for memory:** Option 2 with a **cubic B-spline** interpolator, rates
   R = 1, 2, 4, 8, 16 per pulse, 17-bit weights and 18-bit output to the product. With constant
   segments it gives nearly all the compression there is. The hardware is the 4-tap cubic already
   costed in section 3 (128 DSP, ~0.8 k LUT per tone) with other weights; the library stores
   fitted coefficients instead of samples. Linear is not enough: 2.7 times the memory.
   On x16-ref, cubic on all 16 tones takes DSP to 69 %; cubic on drives and linear on readout
   tones (whose pulses are mostly constant) costs less.
3. **The compiler is the user interface.** `add_envelope` keeps taking point-by-point arrays; the
   user sees the report, not the primitives. Needs segment chaining in the player (section 9).
4. **Unit shapes (Option 3b): not needed for memory.** They save 1 % on the mix. What they still
   offer is changing a pulse's width at run time without recompiling. Defer until that is wanted.
5. **Ramps:** keep what is built (flux, baseband, sweeps, chirps by `frate`). They are not worth
   extending for envelope memory: quadratic gain saves 3 % (11 % at 2 LSB), rounding
   instead of flooring nothing.
6. **Slow parametric waveforms:** in conductor software (section 5), not DDR streaming.

**Pulse word and tables.** The player's pulse-table entry is 240 bits in 4 RAMB36 (288 bits
available). Option 1 adds 2 bits (src), Option 2 3 bits (rate), chaining 1 bit: 246 bits. Option 3b, if
built, adds about 43 (shape 3, step 24, Q scale 16): 289 bits, one over, so a field must shrink. The wave word to the generator grows by the same
fields (its 16-deep LUT-RAM FIFO: about +100 LUT). The randseq rework (random pulse selection)
touches the schedule entry's pulse index, not these fields.

**Checks, for each option.**
- Bit model (`slab/sim/qick2_generator/gen_model.py`): integer definitions of each source (constant
  = 32767; linear and cubic lane weights as fixed integers with a stated rounding; the table
  walk's accumulator), then `check_rtl.py` against `cand_gen.sv` as for the ramps.
- Emulator (`qick_lib/qick/qick2/player_emu.py`): the new pulse fields, and the sample model calls
  the same integer functions (one shared module, so the emulator stays bit-exact with the bit model
  by construction, as for the ramps).
- Player replay bench: wave words with the new fields.
- Board: ADC loopback captures against the model (flat-top both ways; a Gaussian at R = 1/4/16;
  a unit-shape DRAG), and a spectrum of the image level at k·FS/R.

## 8. Decisions for the lab head

1. Cubic interpolation on every tone of the full-board build (DSP 69 %), or on drives only?
2. Is 1 LSB of 16 bits (rms error -86 dB or better) the right default? 2 LSB (-83 dB or better)
   cuts the mix's memory by a further 43 %.
3. Unit shapes were "probably a good idea for most things"; the compiler gets the same memory
   saving without them. Is changing a pulse's width at run time worth building them for?
4. Is one conductor update per channel every 6 µs (16 channels) enough for the slow parametric
   use cases, or do some need a hardware path?
5. Does the stock int4 FIR's modelled image level (-22 to -25 dBc at multiples of 430 MHz) merit
   a board measurement and an upstream report?

## 9. The waveform compiler: point-by-point arrays in, segments out

The lab head, 2026-12-21: "That really is a small amount of memory though, many pulses actually
take longer than that though they could probably reasonably represented by the parametric ones in
many cases. I also think people will just be confused unless we do a very good job making it
transparent such that if you put in a long point by point pulse it represents it in a parametric
way".

Prototype: `slab/sim/qick2_envelopes/wavecomp.py`, tests in `test_wavecomp.py`. Model only; R > 1
and unit shapes are not built, and the player cannot yet chain segments.

**Use.** `compile_envelope(idata, qdata)` takes what `add_envelope` takes (or a complex array, or
any sample rate with `fs=`). It returns back-to-back segments, each starting on a G clock, and a
report: segments, words, compression against storing every sample, max and rms error.
- Primitives: constant, linear and quadratic gain ramps, frequency offset and ramp, memory at
  FS/R, unit shapes. `allow=` restricts them and `force=` fixes one over a time range.
- Tolerance: max |error| of the complex envelope against the user's array, default 1 LSB of 16
  bits (1.5 for integer arrays, which are themselves up to 0.5 off per axis), and optionally rms.
- If the memory or the pulse table is too small it tries trading one for the other, then raises
  an error giving the words and segments needed and where they go. It never loosens the tolerance.
- Checks: the envelope is rebuilt sample by sample with integer models; the DAC samples are
  compared with today's stored version (at most 3 LSB apart); up to three segments of each kind
  are run through `gen_model.py` over their first 256 samples. For R > 1 and unit shapes that last
  check covers only the product and phase path, since `gen_model.py` has no such sources yet.

**Results** (words of 16 samples; error in parentheses is rms relative to the pulse):

| Pulse | Every sample | 1 LSB (default) | Compression | 4 LSB | 1 LSB, 6-tap filter |
|---|---|---|---|---|---|
| Readout, 20 µs flat-top, Gaussian edges σ = 10 ns | 10752 | 6 (-103 dB) | 1800 | 10 | 8 |
| Adiabatic sweep, 10 µs, sech amplitude, ±20 MHz tanh | 5376 | 300 (-92 dB) | 18 | 218 | 300 |
| Chirp, 5 µs, envelope only (chirp by `frate`) | 2688 | 9 (-103 dB) | 300 | 5 | 7 |
| Chirp, 5 µs, 100 MHz span inside the array | 2688 | 12 (-101 dB) | 220 | 5 | 6 |
| DRAG σ = 4 ns | 18 | 4 (-92 dB) | 4.5 | 4 | 3 |
| DRAG σ = 10, 20 ns | 43, 86 | 0 (-96 dB) | no memory | 0 | 0 |
| Optimal control 20 MHz, 10 µs | 5376 | 984 (-91 dB) | 5.5 | 402 | 787 |
| Optimal control 50 MHz, 5 µs | 2688 | 674 (-91 dB) | 4.0 | 337 | 338 |
| Optimal control 100 MHz, 2 µs | 1076 | 539 (-90 dB) | 2.0 | 270 | 270 |
| Optimal control 200 MHz, 2 µs | 1076 | 1073 (-86 dB) | 1.0 | 539 | 539 |
| White noise, 1 µs (worst case) | 538 | 538 (-93 dB) | 1.0 | 538 | 538 |

The optimal-control pulses are random, with a Gaussian spectrum whose -3 dB point is the
bandwidth given, so they have content well beyond it. All fit in 11 segments or fewer.

**A typical tone's library.** Two DRAG pulses, the readout, the sweep, the chirp envelope, and
optimal-control pulses of 50 MHz (5 µs) and 100 MHz (2 µs): 42.1 µs of waveform. The choice is
ours, and the optimal-control pulses are most of the memory, so real libraries will differ.

| Primitives available (1 LSB) | Words | Segments | Waveform per 4096-word tone |
|---|---|---|---|
| Stock style: constant + every sample | 9270 (does not fit) | 11 | 19 µs |
| Built today: constant, all ramps, every sample | 3894 | 157 | 44 µs |
| **Constant + cubic B-spline memory** | **1583** | **14** | **109 µs** |
| Default: all of them | 1532 | 24 | 113 µs |
| Default without unit shapes | 1547 | 23 | 112 µs |
| Default without quadratic gain (or without any gain ramp) | 1572 | 20 | 110 µs |
| Default without the frequency ramp | 1539 | 23 | 112 µs |
| Default without R = 16 | 1637 | 36 | 105 µs |
| Default without R = 2 | 2011 | 38 | 86 µs |
| Default, linear interpolation only | 4105 | 23 | 42 µs |
| Default, cubic through raw samples (Catmull-Rom, section 3) | 2729 | 32 | 63 µs |
| Default + 6-tap quintic | 926 | 23 | 186 µs |

At 2 LSB the default set takes 867 words (199 µs per 4096-word tone) and constant + cubic
memory 975 (177 µs).

**What matters.**
- **Cubic interpolation, by far.** The weights matter as much as the tap count: B-spline weights
  with fitted coefficients need 1.8 times less memory than section 3's Catmull-Rom on the same
  multipliers. The fit also uses only samples inside the segment, so the step at a truncated
  Gaussian's edge no longer spoils it, which was the floor of 8-10 LSB in sections 3 and 4.
- **R = 2 matters more than R = 16** at 1 LSB (31 % more memory without it, against 7 %). At
  2 LSB it is the reverse (0 % and 15 %). Both come from the same hardware.
- **18-bit samples between the interpolator and the product.** Rounding to 16 bits there uses up
  most of a 1 LSB tolerance. The 27-bit multiplier port has room.
- **A 6-tap filter** saves another 40 % at 1 LSB and nothing at 2 LSB. It needs about 192 DSP
  per tone (92 % of the chip for 16 tones), so only for a few tones, if at all.
- **Unit shapes and quadratic ramps** save 1 % and 3 % (1 % and 11 % at 2 LSB). The ramps do cut memory when there is no
  interpolator (3894 words against 9270), but take 157 pulse-table entries to do it.

**What the hardware needs beyond section 3.**
- Chaining: one start plays a list of pulse-table entries back to back (a "more" bit per entry).
  The table has 256 entries per player.
- No gap when consecutive segments have different sources. A segment needs its first 4
  coefficients before its first output, so the next segment's first word must be read while the
  current one plays, even at R = 1 when the memory is read every clock. This is the main RTL
  risk and is not modelled.
- An amplitude sweep must scale the gain of every segment of the pulse, and the gain rate of
  ramps: one multiplier in the player, or the library rewrites the entries.

**Limits of the prototype.** The search is greedy, so results are not minimal (the readout takes
4 more words at 4 LSB than at 1). A Gaussian wider than ±4σ is stored rather than made from the
unit table. Compiling takes up to about 10 s for a 20 µs pulse. A pulse's end is padded to a clock.
