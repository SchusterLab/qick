# DAC zero crossing and the small-gain floor (F7, UPSTREAM-LOG B9)

Branch `lab/dac-zero-crossing`. This note covers the stock tProc v2 firmware and library, not QICK II.
The aim is a fix that reaches users quickly, first without a firmware rebuild.

## The problem

On an RF-board ZCU216, the full-speed generators' output (tile 0, DACs 00 to 03) is about 75
gain-register units too large at gain registers 1 to about 40. That is about 0.0023 of full scale. The
excess follows the pulse's phase and sign, and gain 0 gives nothing (B9). T06 measured this with the
decoder in its default mode.

The lab head asked for both AC and DC waveforms. The RF Out cards (tile 0, DAC slot 0) carry the AC
case. The DC case is any DC-coupled output, such as a generator on the DC Out card in DAC slot 1, which
is tile 1 with the `axis_sg_int4_v2` generators.

## What the digital path does (audit)

| Block | Rounding | DC at small gain | Odd symmetry (phase +180) | Gain 0 | Source |
|---|---|---|---|---|---|
| `axis_signal_gen_v6` (tile 0) | product `(c*I - s*Q)[31:16]` and gain `(x*g)[30:15]` both floored | -0.50 LSB16 at every non-zero gain (floor) | broken by up to 2 LSB16 at small gain and 26 at full scale. The cause is the DDS's phase dithering (`C_NOISE_SHAPING 1`), not the arithmetic | exactly 0 | xsim with the real DDS Compiler model, bit-exact, below |
| `axis_sg_b_v1` (generator 0 of the -sgb images) | round half up | about 0 | exact | exactly 0 | xsim, below |
| `axis_register_slice_nb` B=256 N=6 (tile 0) | none: a 6-clock delay, tvalid/tready forced to 1 | - | - | - | code |
| `axis_sg_int4_v2` (tiles 1-3) | interpolation FIR rounds symmetrically; products and gain floored | about -0.5 LSB16 expected (floor), not simulated | not simulated | 0 | code reading only |
| `axis_sg_mixmux8_v1` (tiles 1-3) | gain floored `[30-:16]`, sum shifted by `qsel` with truncation | floor bias as above | not simulated | 0 | code reading only |
| RF-DAC input | 16-bit word, MSB-aligned; the DAC uses 14 bits (PG269). PG269 does not say whether the 2 LSBs are truncated or rounded; first board data say **truncated (floor)**, see the code-domain model below | at most 1 code = 4 LSB16 | - | - | PG269; board data |

The xsim bench is `slab/sim/dac_zero_crossing/run_small_gain.py`, with output in
`small_gain_output.txt`. It covers 1824 pulses: gains 0 to 64, negatives, 100 to 32766; phases 0, 90,
180 and 270; fs/4, fs/8 and 600 MHz; outsel dds and product. In v6, 0 of 933,888 samples differ from
the RTL arithmetic recomputed from the dumped DDS outputs.

Fundamental error at gains 1 to 40:

| Generator, outsel | Worst error, 16-bit | With the 14-bit step, either truncation or rounding |
|---|---|---|
| v6, dds | -0.58 LSB16 | about -2.3 LSB16 |
| v6, product | -0.57 LSB16 | about -2.3 LSB16 |
| B, dds | +0.35 LSB16 | about 1.5 LSB16 |
| B, product | -0.59 LSB16 | about 1.5 LSB16 |

**Verdict: the floor is not digital.** The whole digital path is off by at most about 2 units, while
the measured floor is 75. One gain-register unit equals one LSB16 for a const pulse in v6.

## Hypotheses and what each predicts

F is the fitted sign-dependent step in gain-register units. T12 fits it as y = k (g + F sign g) + c.
Under H1 the DAC output is x + d/2 sign(x). That puts 2d/pi on the fundamental of a tone of any
amplitude, so F = 2d/pi and d is about 118 LSB16 (about 30 DAC codes) for F = 75.

| Part of T12 | H1 static step at mid-scale (decoder mode, current-cell switch at code 0) | H2 glitch at each crossing (switching energy) | H3 digital | H4 decoder-related (subset of H1/H2) | H5 ADC side | H6 analog after the DAC (RF Out card) | X artefact (leak, previous shot, other generator) |
|---|---|---|---|---|---|---|---|
| refs (no pulse, gain 0, pulse after the window) | clean | clean | clean | clean | clean | clean | **not clean** |
| transfer | F about 75, constant over gains 1 to 64 | F constant over gain | F < 2 | - | F about 75 | F about 75 | F shows in c, not in F |
| decoder (linearity mode) | F changes, probably drops: the max-linearity decoder randomizes the current cells | F changes | F the same | **F drops** below 1/3 | F the same | F the same | - |
| freq: fs/8, fs/4 at 45 deg, incommensurate | F/F_inc = sampled-sign shape: 1.03 at fs/8, 1.11 at fs/4 and 45 deg, 0.785 at fs/4 and phase 0 (half the samples exactly on code 0) | F grows with the crossing rate: fs/4 over fs/8 = 2 | constant | as H1 or H2 | constant | slowly varying | - |
| phase 0/45/90/135 | same F | same F | same | - | same | same | - |
| adc (RF-ADC attenuator +6 dB) | F the same in gain units | the same | the same | - | **F changes** | the same | - |
| atten (RF Out attenuator, box) | the same | the same | the same | - | the same if the ADC level is kept | **F changes** | - |
| qmc (QMC offset) | F drops if QMC acts on the bypassed datapath and the offset exceeds the amplitude | F drops if QMC acts | the same | - | the same | the same | - |
| offset (zc stage) | F about 0 for amplitudes below the offset: no crossing | F about 0 | the same | - | the same | the same | - |
| dither (zc stage) | **F drops**: dither smooths the step | **F rises**: more crossings | the same | - | the same | the same | - |
| square (zc raw, plus and minus c, against the same square around 2048) | crossing square too large by d; the square away from 0 is linear | excess grows with the square's frequency, not with c | none | - | none | none | - |
| nqz (zone 2) | F the same in gain units | different, since the glitch spectrum is not the signal's | the same | - | - | - | - |
| harm: HD3 against amplitude | HD3 about constant in absolute units (2d/3pi), log-log slope about 0 | about constant | none | - | depends on the ADC level | slope 3 for a polynomial | - |
| imd: IM3 against amplitude | slope about 0 | about 0 | none | - | ADC level | slope 3 | - |
| dc: sine, steps, ramps, settling | steps show a jump of d at 0 that is the same in both ramp directions; settling the same | steps clean; spikes at each crossing; slower settling when the step crosses 0 | none | - | - | - | - |

T12 prints one verdict line for each of these hypotheses. In the offline tests, the fake board's three
causes each give their own verdicts:
- static step (scenario `good`): H1 consistent, H2 contradicted;
- glitch (scenario `glitch`): H1 contradicted, H2 consistent;
- ADC side (scenario `adcside`): H5 yes.

## Code-domain model (after the first board data)

The first measurements (generator 0, v6, stock lab image, phase-0/180 difference relative to a large
tone, in Nyquist zone 2) rule out the constant-excess model y = k(g + F sign g) + c that T12 started
from. The excess has an in-phase and a quadrature part at a fixed angle, is the same at gain registers
1 to 4, changes first between 4 and 5, and decays with amplitude until it is gone by about 1000. The
measured points are not in this repository.

**The RF-DAC truncates.** `code_model.py sim` plays the gain registers through the bit-exact v6 (real
DDS Compiler model) and dumps every sample. Dropping the two low bits by truncation, registers 1 to 4
produce only codes -1 and 0, and their code streams are identical (code -1 exactly where the DDS sample
is negative; the DDS phase dither cannot change that, since floor(dds g / 2^15) < 0 exactly when
dds < 0). Register 5 is the first to add codes (-2 and +1), and each further 4 registers add one pair.
With rounding, registers 1 and 2 would give only code 0 (no tone at all) and the first change would be
at 3. The data match truncation, so the RF-DAC floors the two low bits. That is the point PG269 leaves
open.

**The model.** Each 14-bit code c becomes the analog level 4c + rho e(c) (16-bit units): e is a static
error table near mid-scale and rho one complex factor for the whole table, the error current arriving
with its own delay. Fitted to the board data:

| Model | Fit |
|---|---|
| Ideal DAC | far off |
| A window of W codes below zero with error delta, plus an impulse +-a at each mid-scale crossing (static + dynamic) | poor: a fixed impulse per crossing gives an amplitude-independent quadrature, but the measured quadrature decays with the in-phase part |
| A general real table e(c), plus the crossing impulse | poor, for the same reason |
| **A real table e(c), c = -32..31, times one rotation rho** | **within about 2 noise sigma at every register from 1 to 128** |
| Code 0 alone, or code 0 plus a window, times rho | poor to fair: the error extends over about +-12 codes |

The table is dominated by code 0 (its level sits well above the line through its neighbours), on top
of a step of the codes within about +-12 of mid-scale. The step between levels -1 and 0 and the width
of the region are well determined. Single entries beyond +-2 are not, because codes enter the data in
pairs and the fit regularizes the table; T12 part `pairs` measures them one by one. If rho is a pure
delay, the angle changes by a few degrees over a 5 % frequency span, as observed. The angle at low
frequency (where a delay would vanish) cannot be measured in the RF Out zone-2 setup, so the split
between a static error and a delayed one rests on the model.

**Superseded by the carry scan (per-bit model).** A scan of single code transitions (a tone of 2 units
on offsets 4m, so the DAC toggles between codes m-1 and m only) shows the error at every binary carry
of the low bits, growing with the number of bits that flip and saturating near 7-8 bits, always at
about the same angle; transitions next to a carry show nothing. The table near code 0 above was the
mid-scale carry (all 14 bits flip) seen through tones centred on 0. The model is now per bit: each DAC
input bit j has a complex weight error dw_j at the tone frequency (static mis-weight plus skew), and
the error at the fundamental is sum_j dw_j times bit j's fundamental (`code_model.py`: `bits14`,
`env_codes`, `bit_features`, `fit_bits`, `demo-bits` with synthetic weights). Fitted to the carry scan
alone, it predicts the tone-on-offset sets and the stock small-gain sets without refitting, to a few
units at small amplitude; it misses an extra quadrature at large amplitude (see the open item). A
toggle model (an error at each sample where bits change, signed by the direction of the code step)
fits the carry scan equally well but fails the other sets by a factor of ten, so the data prefer the
per-bit weight form. At one frequency a signed per-bit toggle term is indistinguishable from a complex
weight; mix mode (every cell switching every half clock) would separate them.

Model predictions (not measurements): uniform dither of full width about 1024 (the stage's RPDF with
k = 9) removes the floor at small amplitudes and leaves a few units up to amplitude 256, at a noise of
about 4 units rms per quadrature in a 1 us window; width 64 is too narrow (worse at middle amplitudes).
An offset helps only if the tone's code range [B - A, B + A] / 4 avoids deep carries: offsets are in
16-bit units and the carries are in 14-bit codes (offset 256 is code 64, itself a 6-bit carry). A
digital pre-correction from the fitted weights (a per-bit gain and a one-sample-delayed tap for the
quadrature) needs iterating because the correction changes the low bits, and is limited by the 4-unit
code step; it is exact at one frequency and degrades by about 2.5 % of the error per 50 MHz.

**Measured on a board after the predictions** (numbers not in the repository): uniform dither of full
width 1024, played through the full-rate envelope, removes the floor at every small amplitude tested,
with no visible noise cost on a fridge readout line; width 256 leaves part of it at amplitude 256 and
width 64 fails, both as predicted. With the DAC in mix mode (Nyquist zone 2) the floor stays, with the
same in-phase part and a smaller angle: a static weight and skew, not data-dependent switching. The
per-bit patterns 0|2^k and 0|2^k-1 confirm that the low bits are light and lag, all eight together by
about the mid-scale carry's error. Refitted on the carry scan plus the patterns, the per-bit model
predicts tones placed between carries without refitting (a few units), but it cannot fit the patterns
at codes 256-512 and the large-amplitude stock points together: the extra quadrature of about 1 degree
at amplitudes 256-1024 (relative to the reference tone) is not a linear per-bit effect. It stays open
below.

**Closed (2026-12-06): not the DAC.** On a board, the same DAC codes with 10 dB less power between
RF Out and RF In (ADC-side attenuation moved the other way, same level at the ADC) remove the extra
angle at 256-512, while the small-amplitude part (64, 128) stays as a DAC effect should. The tone sits on
a readout resonator, so the angle is the sample's own power dependence. The text below is kept as
written before.

~~Open item~~ (closed above): a wider-range term. Between registers 256 and about 3300 the arriving amplitude is flat
to 1 %, but its angle moves by about 1.5 degrees, mostly below about 768. The table model does not
produce this (it has no error that far out), and receive-chain compression does not either: that
starts at the top of the range, not at the bottom. It may be a second, wider DAC term, such as a slow
INL bow or the next segment boundary of the current-cell array. Two measurements separate a DAC
effect from a chain effect: the sign-mode pairs at wider code spacing (`--wide`, a DAC effect depends
on the codes used), and the zc offset (moving the same tone to other codes changes a DAC term but not a
chain term, which depends only on the arriving power).

**Predictions of the fitted model for the fixes** (the numbers are model output, not measurements):
- **Offset B** (zc stage): the error disappears for amplitudes below about B - 60 LSB16. When the
  amplitude is about B, the trough of the tone sits in the error region and the error is as large as or
  larger than without the offset. Far above B, the error is the stock error at that amplitude, which is
  small by then (well below 1 % above about 256). So choose B above the largest small amplitude in use
  by about 64; 128 to 256 covers registers up to about 64 to 192.
- **TPDF dither** (zc stage): 4 bits makes the middle amplitudes worse; 6 bits leaves a fraction; 8
  bits brings the error to a few units at every amplitude; 9 to 10 bits leaves a flat small gain error
  (the table averaged into a slope). The cost of 8 bits is about 100 LSB16 rms of white noise, more than
  10 dB above the DAC's own noise; gate it to pulses.
- **Changing the generator's rounding** (round to nearest, or mid-tread to 14 bits): helps only the
  very smallest registers (mid-tread to 14 bits silences amplitudes below 2 LSB16) and is the same as
  stock from about register 8 on, because a tone still crosses code -1/0 and the error region.
  Not a fix.
- **Decoder randomisation** (linearity mode): the model cannot predict a number. If the mode changes
  the table, the excess at every amplitude scales with it; part `pairs` in each mode shows it code by
  code.
- **Frequency**: flat magnitude, angle following rho.

T12 now reports the complex excess E(g) = (z(g) - z(-g)) / 2k - g (k complex, from large gains) and
prints a verdict for **H7 code table**: consistent when E is the same at registers 1 to 4, decays with
amplitude, and keeps one angle. H1 (constant step) is contradicted when E decays. The fake board has a
fourth cause, scenario `codetable` (a synthetic table and rotation), and the offline test checks that
it gives H7 consistent and H1 and H2 contradicted.

### sg_b against v6 at the smallest gains (2026-12-06)

On the standard-sgb images generator 0 is `axis_sg_b_v1`. At gain register 1 it does not produce v6's
samples: v6 floors (gain-1 samples are -1 or 0, half each, so the RF-DAC's 14-bit code is -1 half the
time), sg_b rounds (samples -1, 0, +1 a third each, so code -1 a third of the time). The -1/0 mid-scale
carry that drives the error near zero is therefore weaker, and register 1 arrives lower than on v6; from
register 4 up the duty of code -1 is close to v6's and the two agree. This is in every standard-sgb image,
not caused by the zc stage, and not a fault (sg_b is the more accurate of the two). The per-bit model with
the fitted weights, fed the bit-exact sample sequences of both generators, gives the right direction.

**Open item: the size at register 1.** On a board the register-1 deficit of sg_b against v6 is larger than
the model predicts (registers 2 and up agree with it). The numbers are kept outside the repository.
Candidates: weights fitted on v6 sequences only, a second DAC term that the 1/3 duty excites differently,
or a sequence difference not in the bit-exact model (the dither or the generator's phase at start).

## Fixes and their costs

### Available today, library only, existing images

1. **Decoder mode.**
   - `QickSoc(..., dac_decoder_mode='linearity')` sets it for all DACs. A dict keyed by generator index
     or DAC blockname sets it per DAC. The method form is `soc.set_dac_decoder_mode(ch, 'linearity')`.
   - Read it back with `soc.get_dac_decoder_mode(ch)` or `soc['rf']['dacs'][b]['decoder_mode']`. The
     constructor's default leaves the firmware setting alone.
   - `xrfdc` writes the mode immediately (registers 0x180 and 0x184; no tile restart).
   - Cost: DS926 table 6 (ZU4xDR, 20 mA, 240 MHz, typical) gives these figures for the two modes:

     | | Low noise | High linearity |
     |---|---|---|
     | NSD | -164.4 dBm/Hz | -158.4 dBm/Hz |
     | HD2 | -71.8 | -87.5 |
     | HD3 | -78.8 | -83.1 |
     | IM3 | -83.3 | -89.3 |

     So the noise is 6 dB worse and the distortion is better. It is an inference that these column
     names mean `DecoderMode` 1 and 2.
   - Whether it removes B9 is what T12 part `decoder` (and T06) measures.
2. **Large digital amplitude and the RF Out attenuators** (QICK box).
   - Keep the generator at gain register 2000 or more, so F/A is below 4 %, and set the level with the
     card attenuators.
   - Cost: 0.25 dB attenuator steps, switching time, and the attenuators are write-only.
3. **QMC offset** (`soc.set_dac_qmc_offset(ch, n)`, -2048 to 2047). Experimental.
   - `XRFdc_SetQMCSettings` accepts a DAC offset, so the QMC offset is not ADC-only.
   - Not verified:
     - whether QMC acts in tile 0's bypass datapath (mode 4);
     - what its LSB is.
   - T12 part `qmc` answers both. If it acts, it is the offset fix with no rebuild.
4. **Dither in the envelope** (v6 `outsel='input'` with the carrier, offset and dither computed in
   software).
   - Works only on tile 0, within the envelope memory: 6.8, 1.7, 3.4 and 1.7 us on generators 0 to 3
     of the -sgb image.
   - Costs memory, a host computation per waveform, and noise as in fix 6.
5. **Zeroing small envelope values.**
   - v6's floor rounding turns sub-LSB envelope values into 0/-1 toggling. That toggling crosses zero
     and picks up the full floor.
   - Pulses whose envelope is exactly 0 outside the shape avoid it.

### Rebuild needed: the zc image (`make_bd.py --zc`)

**The transparent fix (proposed name `dac_dither`, off by default):** `QickSoc(..., dac_dither=True)`
or `soc.set_dac_dither()` turns on the stage's pulse-gated RPDF dither with `dither_bits` 9 (uniform,
full width 1022 DAC-word units) on every generator that has the stage and whose output is not
DC-coupled (`soc.dac_dither_targets()`; a DC Out card on the RF board is refused unless
`allow_dc=True`). `dac_dither=11` or `set_dac_dither(bits=11)` gives width 4094; a dict sets it per
generator; `bits=0` turns it off. It does nothing on images without the stage. Measured on a board:
the floor goes away (see above). T12 part `ditherfix` repeats that check (off, 9, 11 bits). The
remaining cost is the dither's noise, about 4 units rms per quadrature in a 1 us window at 9 bits (an
estimate), spread over the whole Nyquist band; gating keeps idle outputs quiet.

**Line-2 default: on for RF outputs (decided 2026-12-06, ideas tracker F13).**
- `QickSoc(dac_dither='rf')` is the line-2 default. At initialization it turns on gated RPDF dither (9
  bits) for every output that the RF board shows is AC-coupled RF (RF Out card).
- It never turns it on for a DC Out card or an output of unknown coupling (a bare board).
- It does not depend on the program and is not rewritten at each load.
- The log and `soccfg['dac_dither']` say which outputs got dither and why the others did not.
- An output set by hand (`set_dac_dither()`, `set_dac_zc()`, `dac_zc_off()`) is never written again by
  the library.
- `lab_settings()['dither']` reports the setting read back from the stage registers.
- Line 1 keeps it opt-in until its board run. The recommendation to the maintainers is default-on for RF.

**Per program, opt-in.** `dac_dither='auto'` stays available as an opt-in mode. The description below
is of that mode; it was the line-2 default for one day.

- What the program computes: `QickProgramV2.dac_peaks()` is the smallest peak of the pulses the program
  plays on each generator, in DAC units of 32768. It takes the minimum over sweeps, so a swept gain
  that crosses zero counts as 0. Arbitrary-envelope and flat-top pulses count at half scale (B21).
  A pulse with no known peak (raw waveform) counts as small.
- What config_all() does: it calls `soc.program_dac_dither(plan)`. That writes every output known to be
  AC-coupled RF (RF Out card):
  - dither (gated RPDF, 9 bits) if the program has a pulse on it below `ZC_DITHER_BELOW` = 1024 (a
    module constant in `asm_v2`, a class attribute to override);
  - bypass otherwise, including outputs the program doesn't use.
  Nothing is left on from an earlier program. DC-coupled and unknown outputs are never touched.
- The rules, as approved:
  - The register writes happen before the tProc starts.
  - A sweep is dithered at every point or at none, so the noise never changes mid-sweep.
  - One small pulse on a generator dithers that whole program on it (the stage gates per pulse but
    cannot choose per pulse).
  - True, an int or a dict set the stages once at initialization, and programs leave them alone.
  - A program started outside the library's run path keeps the last setting.
- Tests: `slab/tests/test_dither_plan.py` and `test_dac_zc.py`.
- A later firmware version that chooses per pulse is in `slab/notes/dither-per-pulse.md`.

6. The **`dac_zc` stage** (`firmware/projects/slab_tprocv2_216/hdl/dac_zc.v`).
   - Four channels replace the four 6-stage register slices in front of DACs 00 to 03. Latency stays
     6 clocks.
   - With every register at reset, the output is the input delayed 6 clocks, bit for bit. Checked in
     xsim against a clock-level model: 268,736 samples, 0 differ.
   - Per channel:
     - a DC offset, in 16-bit units;
     - dither of 1 to 12 bits, with shape RPDF, TPDF, high-pass TPDF or low-pass TPDF. It can be on
       only during pulses (the generator's tvalid);
     - raw codes: constant, square of period 2P clocks, or triangle with a slope in 2^-17 LSB16 per
       clock;
     - sign mode: C1 where the generator's sample is >= 0 and C0 where it is < 0, so a tone becomes a
       two-level pattern between two chosen words at the tone's own frequency and phase. With the raw
       gate it acts only during pulses, so the phase-0/180 readout method works unchanged. It reads the
       level difference of any two codes at the RF frequency (T12 parts `pairs` and `square`).
   - All settings take effect together on a write to UPDATE.
   - 2026-12-06 (timing, line-1 build): the triangle's turn test moved to the candidate clock against
     precomputed limits (hi - step, lo + step), so the commit clock is a registered flag and a mux. The
     output is unchanged clock for clock: the stage bench dump is identical to the previous RTL's in
     every mode, with the 6-clock latency. The same change is on `feat/dac-zc-stage` and `lab/line1`.
   - Library: `soc.set_dac_zc(ch, offset=..., dither_bits=..., dither_shape=..., raw=..., c0=..., c1=...,
     period=..., step=..., seed=..., raw_gate=...)` with `raw='sign'` for the sign mode, `soc.get_dac_zc(ch)`, `soc.dac_zc_off()`.
     `soccfg['gens'][g]['zc']` names the stage channel. Images without the stage are unchanged and the
     methods raise.
   - Costs:
     - **Offset O**: removes the floor only for amplitudes below O, since larger tones still cross
       zero (see the model's predictions above: about O - 60 LSB16). It uses O/32767 of the range. On the AC-coupled RF Out path the offset itself is blocked,
       so it costs nothing else.
     - **Dither**, estimated: TPDF of k bits has an rms of about 2^k/sqrt(6) LSB16, for example 26
       LSB16 at k = 6. Spread from 0 to 4.79 GHz, that is about -159 dBFS/Hz, a few dB above the DAC's
       own noise in max-SNR mode. The high-pass shape puts most of it near fs/2 (about 4.8 GHz) and
       little below 1 GHz. Gating it to pulses keeps idle outputs quiet.
     - Raw modes are for testing only.
   - Fabric: out of context at 599.04 MHz on the ZU49DR, WNS +0.066 ns, WHS +0.042 ns, 11,165 LUTs,
     13,990 FFs, no BRAM or DSP (before the sign mode; the full image's timing is in
     slab/NOTEBOOK.md and the manifest).
7. **DC-coupled outputs.**
   - An offset is not a fix: there the offset is the output, and a bipolar waveform has to cross zero.
   - Options:
     - **The decoder mode**, if T12 shows H4.
     - **Predistortion**, if T12 shows H1 (a static step d). Use x' = x - (d/2) sign(x) for |x| > d/2.
       Levels between -d/2 and d/2 cannot be produced. For const pulses this is a gain correction; for
       arb envelopes, a correction of the envelope.
     - **Dither with the load's filtering.** Bias lines are heavily filtered, so dither averages to a
       linear response. The cost is noise in the line's bandwidth.
     - **Keep the RF-DAC waveform on one side of zero**, with an offset, and take the DC out with the
       20-bit DAC11001 bias output where the line sums both.
   - The zc stage is on tile 0 only. The DC Out card is on tile 1, where the samples are complex I/Q
     ahead of the RF-DAC's fine mixer. A tile-1 stage needs a complex variant: offset on I only, with
     the NCO at 0. That is a follow-up, not built.

## Run order (shortest path to a verdict first)

Defaults: `--gen 1 --ro 0`, loopback cable as for T06, `--reps 4000`. Estimate: about 1 minute per
fitted curve (33 points).

1. `t12_zero_crossing.py --image r31 --parts refs,transfer,decoder`
   - Uses an existing image, about 3 curves.
   - Answers: is the floor there (F ± sF), are the exclusions clean, and does the linearity decoder
     remove it (H4)? If it does, fix 1 is the user fix and needs no rebuild.
2. `--parts freq,phase`
   - About 7 curves.
   - H1 against H2, through the frequency ratios against the sampled-sign prediction.
3. `--parts adc` (H5). On a box, `--board box --parts atten` (H6).
4. `--parts qmc`: if the QMC offset acts on tile 0, there is an offset fix without a rebuild.
5. On the zc image: `--image zc --gen 0 --parts pairs,offset,dither,square`.
   - `pairs` gives the level difference of every adjacent code pair from -16 to +16 and of wide pairs
     (-N, N-1): the table e(c) code by code. Run it in both decoder modes.
   - `square` gives the step at code 0 directly.
   - `offset` and `dither` test fix 6 and decide H1 against H2 once more, since dither moves F in
     opposite directions under the two.
6. `--parts harm,imd,nqz`: corroboration, a few minutes.
7. DC outputs on a box: `--parts dc --dc-gen <DC Out generator> --dc-readback external`. The levels
   are read on a DMM and the ramps on a scope. Use `--dc-readback adc` only into a DC-coupled readout
   input.

`--parts quick` is steps 1 and 2 without phase, and `--parts all` is everything. Every script has
`--dry-run`. Its numbers are the fake board's model, not evidence.

## For the coordinator: upstream-relevant findings

These are not entered in UPSTREAM-LOG.md as numbered items. The coordinator decides.

- **The RF-DAC truncates the two low bits** of its 16-bit input (floor), from the board data and the
  bit-exact code sequences above. PG269 does not say so.
- **B9 (open), digital part.** Every tile-0 generator was simulated bit-exact, and the digital error at
  small gain is at most about 0.6 LSB16. If T12 confirms H1 or H4, B9 becomes a question for the
  maintainers: whether the library should expose the decoder mode (PYNQ has `DecoderMode`; QICK sets
  nothing) and document the trade-off.
- **v6 odd symmetry.** The DDS Compiler's phase dithering (`C_NOISE_SHAPING 1`) makes phase +180 differ
  from the negated waveform by up to 2 LSB16 at small gain and 26 at full scale. This is harmless, but
  worth a line in the docs.
- **v6 DC bias.** It is -0.5 LSB16 at every non-zero gain, from the floored product and gain. This is
  the same root as B10.
- **AD5781 `set_volt` is broken** in `qick_lib/qick/drivers/hardware.py`. `regval, rounded =
  self._volt2reg(volt)` unpacks an int and raises TypeError. Also, the range error formats a float
  with `%d`. Seen in code, not run.
- **Stream tracing** (`QickMetadata.trace_forward/trace_back`) stops at any block it does not know. An
  inserted pass-through block, such as this stage or a user's filter, breaks generator discovery
  unless `ip.py` is edited. A generic rule for pass-through blocks (port s<n> to m<n>) would help.
