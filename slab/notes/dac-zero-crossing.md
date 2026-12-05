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
| RF-DAC input | 16-bit word, MSB-aligned; the DAC uses 14 bits (PG269). Truncation or rounding of the 2 LSBs is not documented | at most 1 code = 4 LSB16 | - | - | PG269 |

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
       clock.
   - All settings take effect together on a write to UPDATE.
   - Library: `soc.set_dac_zc(ch, offset=..., dither_bits=..., dither_shape=..., raw=..., c0=..., c1=...,
     period=..., step=..., seed=...)`, `soc.get_dac_zc(ch)`, `soc.dac_zc_off()`.
     `soccfg['gens'][g]['zc']` names the stage channel. Images without the stage are unchanged and the
     methods raise.
   - Costs:
     - **Offset O**: removes the floor only for amplitudes below O, since larger tones still cross
       zero. It uses O/32767 of the range. On the AC-coupled RF Out path the offset itself is blocked,
       so it costs nothing else.
     - **Dither**, estimated: TPDF of k bits has an rms of about 2^k/sqrt(6) LSB16, for example 26
       LSB16 at k = 6. Spread from 0 to 4.79 GHz, that is about -159 dBFS/Hz, a few dB above the DAC's
       own noise in max-SNR mode. The high-pass shape puts most of it near fs/2 (about 4.8 GHz) and
       little below 1 GHz. Gating it to pulses keeps idle outputs quiet.
     - Raw modes are for testing only.
   - Fabric: see the build section below.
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
5. On the zc image: `--image zc --parts offset,dither,square`.
   - `square` gives the step d directly.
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
