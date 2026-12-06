# QICK II images as the instrument for the small-gain floor and zero crossings

Started 2026-12-05. The stock-firmware side of this campaign (the floor seen on a ZCU216 with the
RF board, UPSTREAM-LOG B9, IDEAS F7; library decoder mode, the stock datapath audit, an output
stage for the lab's standard image) is on `lab/dac-zero-crossing`, note
`slab/notes/dac-zero-crossing.md`, which holds the hypotheses. This note covers what the QICK II
images add: the digital side of our own datapath, the per-channel output options, the RF-DAC
run-time settings as our images set them, and board script `q2t07_floor.py`.

The hypotheses, by the labels used below (definitions in the other note):
- **H1** mid-scale (MSB) current-cell mismatch: a step at every zero crossing;
- **H2** decoder segment boundaries: steps at other major carries as well;
- **H3** a digital cause in the stock generator's rounding or truncation that QICK II does not share;
- **H4** an RF-DAC datapath option (mixer, interpolation, inverse sinc, data handling of the two
  bits below the converter's 14);
- **H5** coupling or leakage that is not the DAC (another tone, the receiver, the ADC side).

## 1. The digital side, from the bit models (no board)

`slab/sim/qick2_dacopt/symmetry.py` runs every rounding and saturation stage between a tone's
parameters and the DAC word, from the models that the RTL benches hold bit-exact. Measured
(2026-12-05, 2e6 random inputs per stage; DC in output LSB):

| stage | DC offset | f(-v) != -f(v) | f(0) |
|---|---|---|---|
| generator product x = round(c I - s Q, 17) | -0.0004 | 8e-6 of inputs, by 1 | 0 |
| generator gain y = round(x g, 15) | +0.0002 | 3e-5, by 1 | 0 |
| full-rate multi-tone block, tone gain round(tg wg, 15) | +0.0001 | 2e-5, by 1 | 0 |
| band-limited block S, x (round 15) | +0.0002 | 3e-5, by 1 | 0 |
| half-band stages (round 17) | -0.0001 | 1e-5, by 1 | 0 |
| channel sum, saturated to -32768..32767 | 0 inside the range | only at -32768 (no +32768) | 0 |
| DAC word if the RF-DAC drops the two low bits (floor) | **-1.50** | **75 %**, by up to 4 | 0 |
| DAC word with the new `round14` option (ties to even) | 0.0000 | 0 | 0 |

- Every rounding stage of ours is round-half-up ((v + 2^(k-1)) >> k). It is odd-symmetric except
  on exact ties (P = 2^-k), so its DC offset and sign asymmetry are below 1e-3 LSB. No change is
  needed and none was made.
- Gain 0 gives exactly 0 for any envelope and phase, and envelope 0 gives exactly 0 at any gain
  (checked on 1e5 random cases).
- The carrier table is exactly odd under a half turn: c, s at theta + pi equal -c, -s for every
  phase. It is not mirror-symmetric at -theta (80 % of phases differ by 1 LSB), which does not
  matter for the sign of the output.
- A CW tone through the generator at gains 1 to 64 has a fundamental within 0.3 codes of the
  exact value at fs/4, at fs/8 and at an incommensurate frequency.
- **So no digital stage of QICK II makes a floor.** The reported floor of 0.0023 of full scale is
  75 codes of the 16-bit word.
- **The one sign asymmetry left is the 16-to-14-bit step.** PG269 gives a 14-bit converter on a
  16-bit word and does not say whether the two low bits are dropped or rounded.
  - If dropped (floor), every word carries -1.5 codes (-3/8 of a converter step) of DC.
  - At gains below 4 codes, the fundamental is then off by up to 1.4 codes.
  - That is a factor of 50 short of the reported floor. It is a candidate only for a floor of
    about one converter step.
- The `round14` option removes this asymmetry in the fabric. It rounds to the RF-DAC's 14 bits,
  ties to even, which makes it odd-symmetric without the amplitude bias that ties away from zero
  give (+0.66 codes on a tone).
  - It is default off; when on, the DAC word changes. q2t07 part `raw` reads which of the two
    readings is true (square waves of 0/1, 0/2, 0/3, 0/4 codes).

## 2. Per-channel output options (`q2_dacopt`, configuration `channels[].output_options`)

These sit in the channel's sum stage (`q2_sum` OPT = 1), after the tone sum and before the DAC
port. They are host registers applied together at an APPLY write.
- **Off** is the default after reset, or with all-zero registers applied. The output is then bit for
  bit that of the plain sum, with the same latency, checked by the bench against an OPT = 0
  instance on the same words. An image built without the field has the old stage unchanged.
- **Every channel kind** (RF Out or DC Out card) has the same options.

The options:
- **DC offset:** signed 16-bit, added to every sample before the saturation (clip flag as usual).
  - On an RF Out channel (AC-coupled) it moves a small signal away from mid-scale without
    appearing at the output.
  - On a DC-coupled channel (DC Out card, the bias line) it appears at the output: it is not a fix
    there (section 5).
- **Dither:** per lane a xorshift32 generator, r uniform on 0..2^(K+1)-1, K = 0..10.

  | shape | d | range | mean | PSD (per sample) |
  |---|---|---|---|---|
  | white | r - 2^K | -2^K .. 2^K - 1 | -1/2 | s^2 |
  | high-pass | r[n] - r[n-1] | +-(2^(K+1) - 1) | 0 | 4 s^2 sin^2(pi f / fs) |
  | low-pass | r[n] + r[n-1] - (2^(K+1) - 1) | +-(2^(K+1) - 1) | 0 | 4 s^2 cos^2(pi f / fs) |

  - s^2 = (4^(K+1) - 1) / 12 is the variance of r.
  - Noise added in band: white dither of K = 6 (+-64 codes) is s = 37 codes = -59 dBFS over
    fs / 2 = 4.3 GHz, a density of about -155 dBFS/Hz. That is comparable to the RF-DAC's own
    noise floor; K = 4 is 12 dB lower.
  - The high-pass shape moves the power toward fs/2. That suits zone-1 tones well below fs/2 (at
    1 GHz it is 3 dB below white, at 0.5 GHz 9 dB). A zone-2 band near fs/2 wants the low-pass shape.
  - Seeded at APPLY from SEED; the sequence is reproducible.
- **Raw codes**, played in place of the tones (no offset, dither or rounding):
  - a constant;
  - a square wave between codes A and B, half period 1, 2, 4, 8 samples or any multiple of 16;
  - a slow ramp: from A toward B, STEP codes every N G clocks (N from 2 to 2^24, about 3.7 ns to 31 ms), holding
    at the end or bouncing between A and B.
  - A constant or a ramp's end holds as long as the settings stay: long holds.
- **round14**, as in section 1.

The pieces:
- RTL: `firmware/qick2/hdl/q2_dacopt.sv` and `q2_sum.sv` (OPT).
- Model: `qick.qick2.dacopt`.
- Bench: `slab/sim/qick2_dacopt/check.py`. All passed (RESULT ok), including:
  - 39 segments: offset with saturation at both ends, an offset plus dither beyond 16 bits, every
    dither shape and amplitude edge;
  - square waves of every half-period kind, three ramps and a hold, round14 near zero and at both
    clip ends;
  - writes without APPLY, register read-back;
  - dither statistics over 67k samples (mean, variance, lag-1 correlation -0.5 / 0 / +0.5).
- Mutants: `mutants.py`, 19 (lane order, first-sample reset, dither bias, 16-bit od, ramp
  overshoot, down clamp, square and ramp periods, the ramp's two-clock minimum, mask of the next
  r, r a clock late, zero seed, clip in raw mode, low-pass constant, round14 tie, saturation and
  constant with and without dither, bounce).
- Library:
  - `Qick2Core.dac_options(ch, mode=..., dither=K, shape=..., offset=..., codes=(A, B), half=...,
    step=..., clocks=..., bounce=..., round14=...)` applies the settings and reads them back;
  - `dac_options(ch)` turns everything off;
  - `dac_options_read`, `has_dac_options`.
- Description: `channels[].output_options` (region, address, register map, `dac_bits` 14,
  `codes_per_dac_step` 4, `dither_k_max` 10).
- Cost: about 3.8k LUT and 2.0k FF per channel, met at 537.6 MHz out of context (section 6).

## 3. RF-DAC run-time settings, ours against the stock image

`qick.qick2.rfdc_dac` provides `read(rf, dac)` for every setting below, `set_decoder(rf, dac,
"snr" | "linearity")` and `set_invsinc`. Sources: PG269 (v2.2 PDF; v2.6 web pages), DS926
rev 1.14, the embeddedsw rfdc driver, PYNQ `xrfdc`. A research agent read the sources;
**unverified** marks what they do not state.

| setting | our images (q2cfg rfdc_props) | stock tProc v2 RF-board image, DACs 00-03 |
|---|---|---|
| interpolation | 1 | 1 (tiles 1-3: 4) |
| mixer | coarse, bypass, C2R | the same |
| datapath mode | 4 (DUC bypass) at this rate | the same |
| decoder (`C_DAC_Decoder_Mode`) | IP default (0; meaning **unverified**, probably max SNR) | the same |
| inverse sinc | IP default (off) | the same |
| output current | IP default (VOP 20 mA) | the same |
| Nyquist zone | set at run time by the library per tone (`dac_zone`) | the same, by the library |

- **Decoder:**
  - The driver (`XRFdc_SetDecoderMode`, PG269 v2.2 Appendix C, Table 79) defines the two modes:
    1 = maximum SNR, the non-randomized decoder; 2 = maximum linearity, the randomized decoder.
    It writes the decoder control and decoder clock registers, with no zone or rate condition.
  - PG269 (Analog Settings) says only that the decoder "can be optimized for low
    signal-to-noise ratio or for high linearity".
  - DS926 Table 6 (ZU4xDR, 20 mA, typical) compares "low noise" and "high linearity" modes. That
    these are the decoder modes is our reading (**unverified**).
    - High linearity: NSD 6 dB worse (-158.4 against -164.4 dBm/Hz), HD2 -87.5 against
      -71.8 dBc, SFDR at 3.5 GHz 77.7 against 71.8 dBc.
  - No document describes the circuit or says anything about mid-scale or small signals.
- **Nyquist zone 2** sets the MIX_MODE bit (mix-mode).
- **Inverse sinc:** 1 is the first-zone filter (gain up to about 2.4 dB: back the input off), 2 is the
  mix-mode filter (Gen 3).
- **There is no DAC-side dither or calibration in the RFDC** (the ADC has both); the randomized
  decoder is the only randomization.
- **Transfer function** (PG269, RF-DAC analog outputs): code 0 gives equal currents in the two
  outputs, so a digital DC offset is a differential DC current.
  - DS926 gives no DNL, INL or offset specification, and no specification at mid-scale.
- **Not done here:**
  - a configuration field applying the decoder mode at load;
  - VOP and current-mode setters (DAC_AVTT must be 3.0 V for VOP; 20/32 mA mode excludes VOP).

## 4. Board script `q2t07_floor.py`

The script runs on any image with an averager. Today that is P-sweep; T has one as well.
- **Parts that need no new fabric:** transfer, phase, freq, zone, decoder, dsa.
- **Parts that need output options:** options, raw, dc. These need build U
  (`configs/s3-bf1-chip-n35-mtbl6-avg-opt.toml`); otherwise they are skipped with a note.

How a curve is measured:
- One curve is the tone under test on a log grid of gain words of both signs, 0 included, read by
  the readout window and averaged per row by the conductor program `s3_sweep` (kind
  `readout_gain`), with all rows round robin.
- The fit is A(g) = k g + s k sign(g) + c. Here s, the sign-dependent step, is in codes, with a
  standard error from `--batches`.
- Tone phases are set exactly through a complex envelope (0, 90, 180, 270 deg).
- Default attenuations meet the cold-sample limits.

How the measurement is kept from making a floor:
- **The previous shot:** a long period, plus the gain-0 row and a Python-timed **held** row (no
  start at all). These are interleaved with the strong rows and would show a tail.
- **Overlap:** only the tone under test plays (the channel's other tone has gain 0 and no start),
  and the window lies inside its pulse.
- **A second tone at the same frequency:** none is started.
- **The ADC side:**
  - the gain-0 and held rows measure the receiver at that frequency;
  - part `dsa` changes the ADC step attenuator: a DAC-side s keeps its ratio to k, an ADC-side
    floor does not.

### Predictions

| measurement | H1 MSB cell | H2 segments | H3 stock digital | H4 RFDC datapath | H5 coupling / ADC |
|---|---|---|---|---|---|
| s at small gain, QICK II image | s != 0, the same at every gain | s != 0 | **s = 0** (the digital side is clean, section 1) | depends on the setting | c != 0, s = 0 |
| s against tone phase | follows the phase (constant in the tone's frame) | follows | - | follows | does not follow (fixed in the receiver's frame) |
| s at fs/4, fs/8 against an incommensurate f | differs (code 0 hit every half cycle against rarely) | differs | - | none | none |
| zone 1 / 2 (NRZ / mix-mode) | s scales with the zone's response like the signal | likewise | - | may change | changes with frequency plan, not with zone |
| decoder max linearity | s shrinks (randomized cells) | s shrinks | - | - | unchanged |
| ADC attenuation +6 dB | s / k unchanged | unchanged | - | unchanged | s / k changes |
| DC offset 64 codes, FS/4 | s -> 0 for amplitudes below the offset | s moves to the carry crossed | - | - | unchanged |
| dither K 4 to 8 | s shrinks as 1 / dither amplitude, noise rises | shrinks | - | - | unchanged |
| round14 | unchanged unless the low bits matter | unchanged | - | removes a floor of about 1 converter step if the RF-DAC drops the bits | unchanged |
| raw square -4/0 against 0/4 and -68/64 against -64/60 | the pair across 0 differs from equal steps elsewhere by the mismatch | steps at 8192, 16384 differ too | - | - | equal |
| raw 0/1, 0/2, 0/3 codes | - | - | - | 0 / 0 / 0: dropped; 0 / 1 / 1 steps: rounded; 0.25 / 0.5 / 0.75: used | - |

### What a fix costs

| fix | cost |
|---|---|
| decoder mode (one register per DAC) | about 6 dB more noise density (DS926 Table 6) |
| DC offset (RF Out only) | headroom of the offset |
| dither | noise as above, and fabric for the options (section 6) |
| round14 | none beyond the options; it fixes only an RF-DAC low-bit asymmetry |
| more attenuation after the DAC, at higher gain (the null fix) | none in fabric; costs DAC headroom for strong pulses, and the floor scales with the attenuation, so it shrinks relative to the signal only if the floor is fixed in codes |

## 5. DC-coupled outputs (bias line, DC Out card)

Part `dc` of q2t07 plays on the first channel on a DC Out card. Our images have the bias on
DAC 10.
- **Slow ramps through mid-scale both ways:** -64 to +64 and back, 1 code per 2^14 G (about
  30 us). These show a step, a glitch, hysteresis or direction dependence.
- **Holds at small levels:** -8..+8 codes around 0, and around the carries at 4096, 8192, 16384 and
  -16384 for comparison.
- **A triangle** of +-256 codes.
- **A sign-flip square wave** of +-4 codes with a long half period, for settling after a sign change.

Readback:
- None of our images has a DC In card on an ADC (the BF1 images have RF In on tiles 0, 2, 3), so
  `--dc-source external`: the script plays and records the schedule (host times, settings) for an
  external instrument (a DMM or scope on the bias output).
- A qubit's flux response is the other readback; it needs a sweep the script does not do yet.
- `--dc-source CAPTURE` is accepted for an image with a DC In card.

On a DC-coupled output an offset is not harmless. It moves the bias, so it is not a fix there.
What a fix there would be:
- dither (high- or low-pass shaped out of the flux line's band; the line's filter removes it);
- the randomized decoder;
- a static bias, so that the working point avoids mid-scale, with the offset removed by the
  analogue chain (a summing stage) or accepted and compensated in the bias value.

## 6. Cost and the next build

- **Cost** (`slab/sim/qick2_dacopt/run_ooc.sh`: one two-tone channel's sum stage, out of context,
  1.860 ns): 451 LUT / 1569 FF without the options, 4290 LUT / 3524 FF with them (first
  restructured version), so **about 3.8k LUT and 2.0k FF per channel** (16 xorshift32
  generators, 16 lanes of offset and dither adders, the round14 stage, the raw-code
  multiplexers). Two channels: about 7.7k LUT on image T's 133.5k (31 % of the device).
- **Build U missed timing** (UID 0x2D766A84; 2026-12-05). After the implementation run the G
  clock had WNS -0.070 ns over 120 endpoints, and the post-route polish rounds left -0.007 ns
  over 22. R +0.073 ns, AXI +0.251 ns. Not delivered. All failing endpoints, from the
  checkpoints (`get_timing_paths -slack_lesser_than 0`):

  | where | endpoints after implementation | after polish | path |
  |---|---|---|---|
  | channel sum stages (`u_sum0`, `u_sum1`) | 78 | 8 | `s_r` to `dout`: the round14 output stage (a subtraction, then compares on its result) |
  | output options (`u_dopt0`, `u_dopt1`) | 23 | 4 | ramp step `stp`/`v` to `v`; dither `r` to `od` |
  | players (`u_player0..2`) | 16 | 10 | `pr.endp` to `busy` CE; `chX` to `xs` (86 % route) |
  | generator 2, system | 3 | 0 | |

  So it was the option path, as expected, but mostly the sum stage's round14 rather than
  `q2_dacopt` itself. The player paths are the lab player's known near-critical ones (+0.053 ns
  out of context, T met with them): they got worse with 7.7k more LUT nearby, and nothing in
  them was changed.
- **The structural fix (U2)** keeps behaviour bit for bit and the DAC latency unchanged; no lead
  had to move:
  - round14 without arithmetic. q = floor(s / 4) - tie only clears q's odd bit, so the output is
    {s[15:3], s[2] & |s[1:0], 00}, saturated when s >= 32768 or s <= -32764: two compares on
    s and a multiplexer, the same depth as the plain saturation;
  - the dither term of each lane is registered a clock ahead from the next xorshift state
    (lane 0's neighbour is lane 15 of the current clock), so `od` = constant + one register: one
    adder;
  - the ramp's next value toward either end, and v = end, are registered every clock, and a
    step takes the right one. That needs at least two G clocks between steps, so **a ramp step
    now takes at least 2 G clocks** (HALF 0 and 1 play as 2; `encode` refuses clocks < 2). This
    is the only behaviour change: 3.7 ns per step is still far faster than any slow ramp needs.
  - Bench bit-exact (39 segments, three new: the -32764 clip edge, HALF 0 and 1 written
    directly); the mutants include the two-clock minimum. Out-of-context timing of the new stage
    runs first in the U2 job, under the lock.
- **Build U2** (`configs/s3-bf1-chip-n35-mtbl6-avg-opt.toml`) is T plus the options on both
  channels plus the readout block's envelope at 4096 words. It is queued behind the stock
  builds.
- `cfg_hash` of T is unchanged by the new field (left out at false).
