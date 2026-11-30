# QICK II readout: baseline and candidate designs

Status: design study, 2026-11-29. A bit-exact model, RTL in simulation and out-of-context
implementation of one block. Nothing here is in a firmware build or on a board. Branch
`lab/qick2-readout` (from `lab/qick2-player`).

The lab head's question: redesign the readout (down-conversion, filtering, integration)
from scratch, with today's blocks as the baseline to beat. The generator redesign
(`qick2-generator.md`) is the method. The reason now: today's dynamic readout uses 157
DSP48E2 and the polyphase readout 221, and a next-generation part with about half the
ZCU216's DSPs and more channels cannot carry that.

**Short answer.** 78 % of today's dynamic readout is its decimating FIR, and the
integrated result does not need it. A sum over a window is already a low-pass filter.
Filtering and decimating before the sum only smooths the window's edges and adds
stopband rejection. The new readout mixes at the full ADC rate with an absolute-time LO
(the generator's sine tables), sums the 8 lanes of each clock, applies an optional
complex weight per clock and accumulates. With weights it uses **23 DSP**; today's
dynamic readout plus the weighted buffer use 161. Through the converter's own
mixer and decimation (one complex sample per clock) it uses **11 DSP per tone**, so eight
multiplexed tones take 88 DSP against the polyphase readout's 221. The result bit is out
**12 clocks (39 ns)** after the window's last input word. Today the result reaches the
tProc about 0.3 us after the window (estimate). One RTL block covers both kinds. It is
bit-exact to the model in xsim and meets timing out of context at 307.2 MHz (synthesis
+1.19 ns; routed +0.95 ns). The cost is that a boxcar window rejects far-off
interferers less than today's FIR (-40 to -67 dB against -70 to -100 dB). Tapered
weights recover that (section 7).

How each number is known: **measured** = from a Vivado report or a simulation run here;
**model** = computed by the Python model; **est** = estimated, not measured.

## 1. Baseline: today's readouts

### 1.1 Resources (lab build 2026-11-27, routed checkpoint, `report_utilization -hierarchical`, measured)

| Instance | LUT | FF | RAMB36 | DSP | DSP used for |
|---|---|---|---|---|---|
| `axis_dyn_readout_v1` (each of 2) | 6131 | 11830 | 16 | **157** | |
| of which `fir_i` (FIR Compiler, 120 taps, /8, I and Q) | 4307 | 7748 | 0 | 122 | 60 multiply-adds per path (symmetric taps) x 2 paths, +2 |
| of which mixer products (`down_conversion_i` itself) | 730 | 1321 | 0 | 16 | 8 lanes x (x cos, x sin) |
| of which 8 DDS Compiler cores | 8 x 74 | 8 x 211 | 16 | 16 | 2 per core (phase-to-sine correction), 2 RAMB36 each |
| of which `ctrl_i` | 450 | 983 | 0 | 3 | pinc x sample counter (32 x 32, low half) |
| `axis_pfb_readout_v4` (8 outputs of a 64-channel PFB) | 11818 | 23123 | 16 | **221** | |
| of which 8 polyphase FIRs | 1685 | 3954 | 0 | 128 | 16 per FIR |
| of which SSR FFT 8 x 64 | 6377 | 8428 | 0 | 21 | |
| of which 8 output fine mixers (`ddsprod`) | 8 x 154 | 8 x 484 | 16 | 72 | per output: DDS 2, phase 3, complex product 4 |
| `axis_avg_buffer` (each of 10) | 852 | 1317 | 43 | 0 | |
| `axis_weighted_buffer` (lab builds) | | | | 4 | complex weight: four `dsp_macro` A*B+C (read from `matched_filter.vhd`) |

- The two dynamic readouts and the PFB readout use 535 DSPs. With the generators (1509)
  that is all but 5 of the build's 2049 DSPs.
- The polyphase readout and its 8 outputs are configured by the PS over AXI, not from
  the tProc (`readout-limits.md` section 2).

### 1.2 What today's dynamic readout computes (read from the RTL and core settings; model `numerics_ro.today`)

    x (16 bit, 8 per clock) -> x * (cos + j sin) of 8 DDS -> floor((p + 2^15)/2^16)
         -> FIR 120 taps, decimation 8, I and Q, output = accumulator >> 19, rounded
         -> 16-bit I, Q at 307.2 MS/s -> sum over the window (avg.sv)

- **Passband and stopband** (from `fir.coe`, model): -1 dB at 103 MHz, -3 dB at 111 MHz,
  -68 dB or better from 153.6 MHz on.
- **Sign:** the mixer multiplies by exp(+j theta), so the result is the conjugate of the
  usual demodulation (a tone at phase phi reads -phi).
- **Gain:** the product keeps half scale (as the v6 generator's does), and the FIR's DC
  gain is 0.516 (sum of taps 270382 / 2^19). A full-scale tone uses about 1/8 of the
  16-bit decimated range. Today's I + jQ = 0.000504 x conj(new result) for the same window
  (model, table 3 of `numerics_output.txt`).
- **Effective window:** each decimated sample spans 120 input samples. A window of N
  outputs weights 8N + 119 input samples, with soft edges (48 ns more than nominal).
- **Latency, last sample of the window to the result in the tProc** (est): FIR core
  latency 67 cycles (`fir_compiler_0.xci`), about 8 more cycles in the mixer and buffer,
  then two asynchronous crossings, 70-90 ns (`readout-limits.md` section 5). In total
  about 0.3 us, with about 10 ns of jitter.

### 1.3 Why the FIR is not needed for an integrated result

Sum a decimating FIR's outputs over a window. The result is a full-rate weighted sum of
the mixed samples, with weight boxcar(window) convolved with h. That is the same
demodulation as summing the full-rate mixed samples, except for the soft edges. So the
120-tap FIR buys three things:
- a decimated stream for traces and for slow weights;
- the soft window edges;
- stopband rejection of interferers more than 150 MHz from the tone.
The first is cheap to get otherwise; the other two are a property of the window, which
weights can provide (section 7).

## 2. Requirements (the lab head's, from the campaign brief)

1. No qubit types. Readout kinds are build options: single tone full band; several tones
   on one ADC (4 to 8); optionally a raw or trace capture.
2. Phase = f x t_abs + frame, coherent with the generators, with no phase resets.
3. A window is a timed record. A late or overlapping window sets a sticky flag, and the
   first fault is latched.
4. Integrated I/Q per window, optional integration weights, and a thresholded bit with a
   small, known, fixed latency.
5. Far fewer multipliers than today: readout is slower and less latency-critical than
   drive.

| Criterion | Today | Target |
|---|---|---|
| DSP, single tone full band, with weights | 157 + 4 | <= 40 |
| DSP per tone, multiplexed | 221 / 8 outputs = 28 (PFB) | <= 15 |
| Phase | sample counter, reset on a 28-cycle grid | absolute time, no reset |
| Window timing | trigger through a 2-flop synchroniser; lost triggers silent (B14) | timed record, flags, first fault |
| Window resolution | 1 clock (3.26 ns) | 1 sample (0.41 ns) |
| Gap between windows | 4 clocks (13 ns), more for quantisation | 0 |
| Last sample to result bit | ~0.3 us (est) | <= 50 ns, fixed |
| Result | 32-bit sums, wrap above 65537 samples | no wrap within the longest window |

## 3. Candidates

All take the same window record and the same rule for the LO phase:
theta(n) = pinc x n + phase (mod 2^32), with n the absolute sample index. Each LO
sample is computed from absolute time with no accumulator and no reset; the LO is the
generator's quarter-wave table plus Taylor term (`numerics.cand_rtl_carrier`, reused
unchanged).

### Candidate A: full-rate mix, lane sum, weights per clock, accumulate (built)

    8 real samples/clock -> x_k * (c_k - j s_k)       16 DSP (2 per lane)
                         -> sum of the 8 lanes, rounded to 2^-11     (adder tree, LUTs)
                         -> y(T) * w(T), rounded to 2^-15            4 DSP (2 cascaded per part)
                         -> accumulate (48 bit); I - thr alongside   (LUTs)
    LO: Phi = pinc * (8T) + phase every clock (3 DSP); lane k: Phi + k pinc; table + Taylor

- **DSP:** 16 + 3 + 4 = **23**, or 19 without weights.
- **Memory:** 8 RAMB18 for the carrier tables (one per lane, both ports), plus 1 RAMB36
  for 1024 clocks of complex weights (3.3 us).
- **Window:** any start sample (lane masks on the first and last clock) and any length
  from 1 sample. Weights have clock resolution (8 samples, 3.26 ns).
- The per-clock sum y(T) is a down-converted sample at 307.2 MS/s (an 8-sample
  boxcar). It is the trace output.

### Candidate B: the converter's mixer and decimation, residual mix in the fabric (built: same RTL, L = 1 or 2, complex)

    RF-DC: NCO at a fixed centre, decimation D -> 1 (D = 8) or 2 (D = 4) complex samples/clock
    per tone: x * (c - j s)  4 DSP per lane  -> sum -> weights 4 DSP -> accumulate; phase 3 DSP

- **DSP:** per tone 4 + 3 + 4 = **11** at one sample per clock, 7 without weights.
- **Memory:** 1 RAMB18 per tone for the carrier, plus the weight memory.
- **Band:** about +-123 MHz around the NCO at D = 8 (80 % of the output Nyquist band;
  to be taken from PG269 for the chosen filter), +-245 MHz at D = 4. Multiplexed
  tones must lie inside it.
- **Phase:** the absolute-time rule holds only if the NCO is coherent with fabric time
  (section 9). This is the one dependency on the board.

### Candidate C: a DDC in the fabric (estimated, not built)

    coarse mix by a multiple of fs/16 (lane constants, shift-add) -> 3 half-band stages
    (shift-add coefficients, /8) -> fine mix at 1 sample/clock (4 DSP) -> as B

- **Resources (est):** 11 DSP per tone, like B, plus about 6-10 k LUT for the coarse
  mixer and an 80 dB half-band chain at 8 lanes.
- **Latency (est):** the half-band chain adds 20-40 clocks (65-130 ns).
- **Multiplexed tones:** tones in different coarse bins each need their own chain.
- **When it pays:** only if the converter's DDC is not available (for example, if the
  same ADC must also give a full-band trace). Otherwise B does the same thing in hard
  logic.

### Candidate D: precomputed weight x LO per sample (estimated, not built)

The software stores c(n) = w(n) exp(-j 2 pi f n) for a window. The block computes the
sum of x(n) c(n) (2 DSP per lane), then one rotation by exp(-j(f t0 + frame)) per window
(3-4 DSP, or a sequential CORDIC).

- **Resources (est):** 16 + 4 DSP. No LO tables and no per-clock weight multipliers.
- **Memory (est):** 8 RAMB36 per 1024-clock waveform per (frequency, weight) pair.
- **Gain over A:** weights at sample resolution.
- **Losses against A:** frequency limited to stored waveforms; the rotation adds 4-5
  clocks to the bit latency, or about 20 with a CORDIC.
- **Verdict:** a variant of A if sample-resolution weights are ever needed.

### Comparison

| | Today (dyn + weighted buffer) | Today PFB, 8 outputs | A (built) | B, 8 tones (built) | C (est) | D (est) |
|---|---|---|---|---|---|---|
| DSP | 161 | 221 | **23** (19 boxcar) | **88** (11/tone; 56 boxcar) | 11/tone | 20 |
| LUT | 6.1 k + buffer | 11.8 k | 4.9 k (synth) | 10.4 k (synth) | +6-10 k | ~4 k |
| FF | 11.8 k | 23.1 k | 5.4 k (synth) | 12.1 k (synth) | | |
| BRAM tiles | 16 | 16 | 5 | 12 | | 8 per waveform |
| Band | full, 1 tone, +-100 MHz output | 64 channels of 19.2 MHz over 1.2 GHz | full, 1 tone | +-123 MHz (D = 8) | full | full |
| Window resolution | 1 clock | 1 PFB sample (26 ns) | 1 sample | 1 sample (3.26 ns at D = 8) | 1 clock | 1 sample |
| Last word to bit | ~0.3 us (est) | ~0.3 us (est) | 12 clk = 39 ns | 10 clk = 33 ns + converter DDC | +20-40 clk | +4-20 clk |
| Far interferer (>150 MHz), 1 us boxcar | -97 to -128 dB | PFB stopband | -53 to -67 dB (weights: -85 to -160) | DDC stopband | chain stopband | as A |
| Phase from absolute time | no (counter + reset grid) | no | yes, in the fabric | yes, if the NCO is synchronised | yes | yes |

"Far interferer" is the worst case over a lobe, from `numerics_output.txt` tables 4 and 6.

## 4. Recommendation

1. **One block, `qick2_readout_v1`, with the kind as a build parameter (configurator
   choice):**
   - *Full band* = candidate A (L = 8 real lanes, K = 1): 23 DSP, 7x fewer than today. It
     needs nothing from the converter (decimation 1, mixer bypassed, as today), so
     absolute-time phase holds by construction. This is the first block to put on a board.
   - *Converter DDC* = candidate B (L = 1 or 2 complex lanes, K tones): 11 DSP per tone.
     It suits multiplexed readout, and single-tone readout whenever the band is known
     (most resonators). Use it after the NCO synchronisation (section 9) has been shown
     on the board.
2. **Window shaping by weights, not by a FIR.** Use a boxcar for maximum SNR and tapered
   weights when interferers matter. A 52 ns cosine ramp costs 0.17 dB of SNR on a 1 us
   window and gives -80 dB at 50 MHz; Hann costs 1.76 dB. The 8-sample lane sum leaves
   the window's response repeating every 307.2 MHz. An optional CIC-2 lane combiner
   (adders only, est. +0.6 k LUT) adds 20-35 dB there.
3. **Not recommended:** C (a soft copy of a hard block, with long latency); D (unless
   sample-resolution weights are needed); keeping the FIR (122 DSP for edge smoothing
   and stopband that weights provide).
4. **Next experiments, in order:**
   1. done here: the model, the bench (bit-exact, 5 configurations) and out-of-context
      timing;
   2. place A beside the dynamic readout in the lab build and compare both on loopback
      tones (gain 0.000504, conjugate, image, the effective window);
   3. on the board, set the RF-DC NCO with a SYSREF-aligned reset and check that B's
      phase holds across power-ups and frequency changes;
   4. join the readout player (proposal section 3) and the result bus.

## 5. The built block (`firmware/ip/qick2_readout_v1/src/`)

| File | What |
|---|---|
| `qick2_ro_tone.sv` | one tone: record queue, decision, phase, L lanes (LO + products), lane sum, weights, accumulators, threshold, trace, flags |
| `qick2_readout.sv` | K tones on one input (generate), ports concatenated |
| `qick2_ro_pkg.sv` | carrier tables as functions (generated by `slab/sim/qick2_readout/gen_pkg.py`; identical to the generator's) |

Parameters: L (1, 2, 4, 8), CPLX (0 real, 1 complex), W (weights built), NW (weight
memory 2^NW clocks), QD (record queue), K (tones).

### 5.1 Window record (one per clock per tone)

| Field | Bits | Meaning |
|---|---|---|
| S | 48 | clock of the window's first input word (t_now units) |
| sub | 3 | first lane (sample within the clock) |
| nm1 | 24 | length - 1, in samples (1 .. 2^24; no zero-length encoding) |
| pinc, phase | 32, 32 | frequency word per input sample; phase (frame + pulse phase, resolved by the player) |
| wen, waddr | 1, NW | weights on; first weight address |
| thr | 48 | threshold: bit = (I >= thr) |
| tag | 16 | echoed in the result and on the result bus (window number or result-bus bit) |
| trace | 1 | emit y(T) for every clock of the window |

### 5.2 Rules (`ro_model.py`, RTL identical)

- **Sample index:** the input word on the port while t_now = T holds samples n = L T + k.
- **Arithmetic** (model docstring has the full definition):
  - LO: theta(n) = pinc n + phase (mod 2^32), cos and sin 18-bit;
  - lane sum: y(T) = round(sum_k x (c - j s), 2^-11);
  - weights: z = round(y w, 2^-15), or z = y when wen = 0 (an exact weight of 1);
  - result: I + jQ = sum of z (48 bit); bit = (I >= thr).
  - For a tone A cos(2 pi f n + phi) at the window frequency, I + jQ is about
    64 (A/2) N exp(j(phi - phase)). Rotation for a discriminating axis goes into the
    window's phase or weights, so the threshold needs no multiplier.
- **Decision:** the control decides for input word T at clock T - 16 (DLO). A record must
  arrive at least 17 clocks (55 ns) before its S to start on time.
- **Faults:**
  - *late*: the head's S has passed and S > the previous window's last clock;
  - *overlap*: S <= the previous window's last clock;
  - *dropped*: the queue (QD = 4) is full.
  - A late or overlapping window still runs, with its full length, at the first free
    clock, and its phase is still from absolute time. The result record says so.
  - The flags are sticky; the first fault's kind, clock and tag are latched.
- **Back to back:** a window may start in the clock after the previous one ends: zero
  gap. Two windows of one tone may not share a clock (that is an overlap).
- **Outputs:**
  - result record {tag, seq (windows started), A (actual start clock), I, Q, bit, late,
    overlap}, valid in one clock;
  - result-bus bit {bit, tag} in the same clock;
  - trace y(T) for windows with trace = 1.

### 5.3 Latency (pipeline count, checked on the RTL by the bench; 1 clock = 3.255 ns at 307.2 MHz, 3.339 ns at 299.52 MHz)

| Configuration | Last input word to result and bit | ns at 307.2 / 299.52 MHz | Trace y(T) |
|---|---|---|---|
| A (L = 8 real), weights built | 12 | 39.1 / 40.1 | T + 7 |
| A, boxcar only (W = 0) | 8 | 26.0 / 26.7 | T + 7 |
| B (L = 1 complex), weights | 10 | 32.6 / 33.4 | T + 5 |
| B, boxcar only | 6 | 19.5 / 20.0 | T + 5 |
| B (L = 2 complex), weights | 11 | 35.8 / 36.7 | T + 6 |

- These count from the window's last word at the block's input port. The converter
  adds its own latency before that (ADC pipeline; in B also the decimation filters;
  PG269 latency tables, not measured here).
- The result-bus bit can feed a player's lookup directly. In the tone player the
  lookahead is 24 clocks at 599 MHz (40 ns), so a branch on a readout result costs
  39 + 40 ns plus the generator and the converters.

## 6. Measured: bench, mutants, out-of-context runs

**Bit-exact bench** (`slab/sim/qick2_readout/check_rtl.py`, xsim 2024.1, `tb_ro.sv`):
records in sections (a window at each lane; lengths 1..24 and long ones of up to 2405
samples; back-to-back chains; a one-clock window on every clock; weights and thresholds;
traces; late, overlap and dropped records). Random inputs: noise, tones at the windows'
frequencies, 1 % full-scale extremes. Random weights, including full scale. t_now starts
above 2^32 and L T wraps 2^32 during the run. Every result record, result-bus bit,
trace sample and fault event, and the final flags and first fault, compared clock for
clock:

| Config | Windows | Results | Trace samples | Faults (late, overlap, dropped) | Outcome |
|---|---|---|---|---|---|
| A (L8 real, W) | 231 | 231 | 70 | 6, 4, 3 | all identical |
| A0 (L8 real, boxcar) | 231 | 231 | 71 | 6, 4, 3 | all identical |
| B (L1 complex, W) | 224 | 224 | 67 | 6, 4, 3 | all identical |
| B0 (L1 complex, boxcar) | 224 | 224 | 69 | 6, 4, 3 | all identical |
| B2 (L2 complex, W) | 225 | 225 | 100 | 6, 4, 3 | all identical |

**Mutants** (`mutants.py`, 13 one-line edits of `qick2_ro_tone.sv`, configs A and B):
- First campaign (measured): 11 of 13 caught. The two misses:
  - *weight address one clock late*: not equivalent. Run by hand, the RTL logs X
    values, and `check_rtl.py` crashed on parsing them instead of reporting a
    mismatch, so `mutants.py` counted no MISMATCH. Fixed: any X or Z digit in the log,
    or any exception during the check, now fails the check.
  - *threshold compare strict* (bit = I > thr instead of I >= thr): differs only when
    I = thr exactly, which random thresholds never hit. Added: a model pre-pass sets
    thr = I for a third of the threshold windows and thr = I + 1 for another third. The
    bench prints how many windows sit on the threshold.
- After both fixes all five configurations are still bit-exact (measured). Rerun of the
  13 mutants on A and B: **13 of 13 caught** (measured). In A and B the bench
  has 14 windows with thr = I and 13 with thr = I + 1.

**Out-of-context** (measured; Vivado 2024.1, xczu49dr-ffvf1760-2-e, one clock at 3.255 ns =
307.2 MHz, inputs and outputs 0.2 ns from registers, niced, one thread; `ooc.tcl`):

| Run | LUT | FF | DSP | BRAM tiles | WNS | Worst path |
|---|---|---|---|---|---|---|
| A (K = 1, L = 8 real, W = 1), synthesis | 4876 | 5444 | 23 | 5 (8 RAMB18 + 1 RAMB36) | **+1.191 ns** | record queue write enable from the decision (7 levels, 3 CARRY8) |
| B (K = 8, L = 1 complex, W = 1), synthesis | 10408 | 12112 | 88 | 12 (8 RAMB18 + 8 RAMB36) | **+1.223 ns** | the same path in tone 0 |
| A (K = 1, L = 8 real, W = 1), placed and routed (phys_opt before and after routing) | 4750 | 5445 | 23 | 5 | **+0.954 ns**, WHS +0.025 ns | the same queue path, 6 levels (3 CARRY8), 2.10 ns, 68 % routing |

- DSPs are as estimated: 16 products, 3 for the phase, 4 for the weights per tone (A).
  B uses 4 + 3 + 4 per tone.
- **299.52 MHz (integer clock plan):** the period is 3.339 ns, 84 ps longer than here,
  and nothing in the block depends on the clock ratio. It meets timing a fortiori
  (inferred from the 307.2 MHz runs; no run at 299.52 MHz).

## 7. Numerics (`numerics_ro.py`, output `numerics_output.txt`, model)

**Against an ideal float demodulator** (exact exp(-j theta), no rounding, the same
quantised input), 300 random windows per row:
- **Proportional error:**
  - gain: mean +0.03 to +0.35 ppm (std 0.3 ppm with a boxcar);
  - phase: +3.0 urad systematic, std 0.4 urad.
  - The 3 urad comes from the carrier's residual-phase index (the lower edge of each
    2^12-phase step, not its centre). The generator uses the same carrier, so the offset
    cancels in a generator-to-readout loopback.
- **Additive error:** the per-clock rounding, unbiased (mean within 0.2 result LSB). Its
  rms is 0.97-1.03 x the prediction sqrt(clocks/12) per component.
  - One result LSB is 1/64 of an ADC LSB x sample.
  - For scale, the ADC's own noise (about 25 LSB rms per sample, est.) gives 6.3e4 result
    LSB rms per component for a 1 us window.
  - A 1 us window has about 2.2 x 10^2 result LSB of rounding error, 50 dB below the
    ADC noise.
- **LO:** the largest line of the LO error is -105 dBc.

**Against today's chain** (in-band tone, 1 us): today = 0.000504 x conj(new). The
phase agrees to 0.14 degrees rms, which is the 16-bit rounding of today's decimated
samples.

**Rejection of a tone at offset delta** (worst case over a sinc lobe, dB). For real
input, the image at 2f is a tone at offset 2f.

| Offset (MHz) | 10 | 30 | 100 | 150 | 300 | 600 | 1000 |
|---|---|---|---|---|---|---|---|
| 100 ns, new (boxcar) | -3.9 | -17.9 | -29.5 | -33.1 | -39.2 | -44.7 | -47.5 |
| 100 ns, today | -3.6 | -18.3 | -28.3 | -69.9 | -80.9 | -82.3 | -99.6 |
| 1 us, new (boxcar) | -29.5 | -39.3 | -49.9 | -53.4 | -59.3 | -64.6 | -67.4 |
| 1 us, today | -29.7 | -39.7 | -48.9 | -96.9 | -101.5 | -102.2 | -128.3 |
| 1 us, new, Hann weights (A) | -68.5 | | | -161.8 | -108.7 (290) / -87.7 (302) | -111.0 / -94.0 (609) | -144.5 |
| 1 us, new, Hann + CIC-2 option | -68.5 | | | -165.4 | -132.9 / -123.1 | -142.5 / -134.0 | -165.0 |

- Within about 100 MHz the window decides, and the new design equals today's.
- Beyond 150 MHz today's FIR adds 40-50 dB that a boxcar does not have.
- Tapered weights more than recover it, except near multiples of 307.2 MHz, where
  clock-resolution weights repeat. There the 8-sample sum's null limits A to
  -85..-94 dB, or about -120 dB with the CIC-2 option.
- For multiplexed tones (B, 1 us): neighbour at 20 MHz -35.7 dB boxcar, -45.3 dB with
  52 ns cosine ramps, -87.3 dB Hann. At 50 MHz: -43.5, -80.5 and -111.7 dB.

## 8. Multiplexed readout: cost per extra tone

| Kind | Per extra tone (measured, synthesis) | Note |
|---|---|---|
| B, one complex sample per clock, weights | 11 DSP, ~1.3 k LUT, ~1.5 k FF, 1 RAMB18 + 1 RAMB36 | K = 8 run: 88 DSP, 10.4 k LUT |
| B, boxcar only | 7 DSP, ~0.8 k LUT (est), 1 RAMB18 | |
| B at D = 4 (2 complex samples per clock), weights | 15 DSP (est: 8 + 3 + 4), 2 RAMB18 | wider band (+-245 MHz) |
| A, full band (8 real lanes) | 23 DSP, ~4.9 k LUT, 8 RAMB18 + 1 RAMB36 | each tone has its own 8 LO lanes |

- Rule of thumb: DSP per tone = 2 x (real samples per clock) or 4 x (complex samples
  per clock), plus 3 for the phase and 4 for weights.
- Eight tones anywhere in 1.2 GHz (B at D = 2, 4 complex lanes) would cost about
  8 x 23 = 184 DSP (est), close to the PFB's 221. The PFB scales better beyond that
  band. Within +-123 MHz (D = 8), B costs 88 DSP.
- Two possible savings (est):
  - the 3 phase DSPs per tone go away if the readout player supplies the start phase
    (it computes f x t_abs already);
  - Karatsuba products would save 1 of 4 in the mix and 1 of 4 in the weights.

## 9. The hard-mixer route: what is needed from the converter (generic; public Xilinx RF Data Converter documentation, PG269)

For B to keep phase = f x t_abs, total LO phase = NCO phase + fabric residual must be
an exact, known function of absolute time.

1. **NCO phase reset on a known fabric time.**
   - Reset the NCO's phase accumulator with a SYSREF-aligned update event (or a tile
     event issued by the fabric).
   - The fabric time base must take its origin from the same SYSREF edge (multi-tile
     synchronisation, MTS), so the reset lands on a known ADC-sample index.
   - Once per power-up; after that the NCO frequency stays fixed for the session.
   - A frequency change without a new synchronised reset breaks the rule, so per-window
     frequency changes go to the fabric residual only.
2. **Deterministic latency** from ADC sample to fabric word (MTS target latency), the
   same at every power-up and across tiles. The DDC's group delay tau (fixed per
   decimation and filter choice) adds a phase 2 pi (f - f_nco) tau. That is
   deterministic, and the compiler adds it to the window phase.
3. **NCO frequency on the fabric's grid.**
   - The NCO word is 48 bits; the fabric word is 32 bits at its own rate.
   - Choose NCO words whose low bits are zero, so that f_nco is a multiple of the
     fabric's frequency step and the residual word is exact.
   - Set the NCO's phase offset to zero, or include it.
   - Mixer mode: complex (I/Q) output, fine mixer with the NCO.
4. **Decimation choice.**
   - D = 8: one complex sample per 307.2 MHz clock (the built B), about +-123 MHz.
   - D = 4: two per clock, about +-245 MHz.
   - Larger D (16, 20, 24, 40 where available) gives fewer than one sample per clock and
     needs a valid strobe in the block (not built).
   - Passband fraction, stopband attenuation and latency of each choice are in PG269.
     They set the multiplexed band and the far-interferer rejection, which the
     converter's filter then provides instead of the weights.
5. **One ADC, several bands:** whether a tile can route one ADC to more than one DDC
   (multi-band modes) is device-specific. It would allow multiplexed tones in two
   separate bands on one ADC. To check per part.
6. **Scaling:** the DDC's gain (mixer and filter scaling) sets the result's full scale.
   It goes into the board description.

The same list applies to a next-generation converter: a synchronised NCO reset,
deterministic latency, a known DDC delay, and NCO words on the fabric's grid.

## 10. Trace path

- Each tone emits y(T) (27-bit I and Q) every clock of a window with trace = 1, at
  T + 7 (A) or T + 5 (B), with first, last and the tag. In A it is the 8-sample boxcar
  down-conversion at 307.2 MS/s (rejection as the "boxcar" rows above). In B it is the
  DDC's output after the residual mix.
- A raw trace (the ADC words themselves) is a tap of the input. Neither has a memory
  here: the trace memory is the shared one of the proposal (`readout-limits.md`
  section 6 gives the rates).

## 11. Properties (checkable)

| # | Property | How checked |
|---|---|---|
| RO1 | Every LO sample's phase is (pinc n + phase) mod 2^32 with n the absolute sample index; no accumulator, no reset | model definition; bench (t_now above 2^32, L T wrapping 2^32); `test_absolute_time_phase` |
| RO2 | The RTL's results, bits, traces, faults, flags and first fault equal the model's, clock for clock | `check_rtl.py`, 5 configurations |
| RO3 | Against a float demodulator: gain within 1 ppm (mean), phase offset 3 urad (constant), the rest is per-clock rounding, unbiased, sqrt(clocks/12) per component | `numerics_ro.py`; `test_against_float_reference` |
| RO4 | A window covers exactly samples L A + sub .. L A + sub + len - 1; any length 1 .. 2^24 samples; no zero-length encoding | `test_sample_resolution_windows`; bench sections lanes, lengths |
| RO5 | Back to back with zero gap; a one-clock window on every clock is sustained | bench sections chain, dense; `test_on_time_and_back_to_back` |
| RO6 | A record that arrives at least 17 clocks before S starts at S; otherwise the window is flagged late (or overlap) and runs at the first free clock, its start time in the record | bench section faults; `test_late_overlap_dropped` |
| RO7 | A record that finds the queue full is dropped and flagged; flags are sticky; the first fault's kind, clock and tag are latched, decision fault before drop within a clock | bench; `test_first_fault_latch_order` |
| RO8 | Result and bit at a fixed latency after the last word: A 12 clocks (8 boxcar), B 10 (6) | bench (model latencies checked); `test_latencies` |
| RO9 | Every result carries seq (windows started), tag, actual start, late and overlap bits | bench |
| RO10 | bit = (I >= thr) exactly, with I the 48-bit sum | `test_threshold_bit`; bench (random thresholds near I) |
| RO11 | wen = 0 is a weight of exactly 1; weights are complex 16-bit per clock | `test_weights`; bench |
| RO12 | No accumulator wraps within the longest window (2^24 samples) | bound: lane-sum magnitude < 2^25 per clock, so the sum stays below 2^47 for 2^22 clocks |
| RO13 | Generator coherence: with DAC rate = 4 x ADC rate, a generator tone read with 4 g mod 2^32 has the same result phase in every window | `test_coherent_with_generator_integer_plan` |
| RO14 | Timing at 307.2 MHz out of context with margin; 299.52 MHz follows | `ooc.tcl` runs (section 6) |

## 12. Open questions for the lab head

1. Does the full-band kind (A, 23 DSP, no converter dependency) stay a kind, or should
   every readout go through the converter's DDC (B, 11 DSP, needs the NCO
   synchronisation shown on a board)?
2. Should windows be boxcar or tapered by default? Tapers give 30-50 dB more rejection
   of far interferers and cost 0.2 dB of SNR for short ramps, 1.8 dB for Hann.
3. Weight resolution: is one weight per clock (3.26 ns) enough, or are sample-resolution
   weights wanted (candidate D)?
4. Phase product in the readout (3 DSP per tone) or start phase supplied by the readout
   player?
5. One threshold on I per window, with the discriminating axis set by the window's phase
   or weights. More states (qutrits) need more thresholds or a second axis: cheap
   compares, if wanted.
6. Result format: 48-bit I and Q, with tag, seq and start time. Narrower for the result
   memory?

## 13. Found in today's readout blocks

- **`axis_dyn_readout_v1/src/ctrl_dyn_ro_v1.sv:215`: a configuration with nsamp <= 2
  stalls the readout's configuration queue for 2^32 cycles (14.0 s at 307.2 MHz).**
  - Cause: `cnt` is 32 bits (line 124) and `nsamp_int` 16 bits. In the first CNT_ST cycle
    the compare still uses the previous word's nsamp, because `fifo_dout_r` loads one
    cycle late (`load_r`). From the second cycle on, cnt >= 1, so cnt == nsamp - 2 never
    holds for nsamp = 2 (0) or nsamp = 0, 1 (wrapped to 2^32 - 2, 2^32 - 1). It holds
    only when cnt wraps.
  - Effect: every later frequency, phase or phase-reset configuration of that readout is
    delayed silently.
  - Reproduction: xsim with the IP's own `fifo.vhd`: words nsamp = 2 then 10, 3, 3. The
    first word resyncs the DDS at cycle 31; no later word in 200,000 cycles.
  - The library always sends nsamp = 3 (`asm_v2.py:2377-2386`), so library users do not
    reach it. Raw users and other front ends can. The generator's control has the same
    structure, with a 16-bit counter and other limits (`qick2-generator.md` section 1.3).
- Not bugs, but worth stating upstream:
  - the readout's mixer multiplies by exp(+j theta), so results are the conjugate of the
    usual demodulation;
  - the product keeps half scale, and a full-scale tone uses about 1/8 of the 16-bit
    decimated range.

## Files

| What | Where |
|---|---|
| RTL | `firmware/ip/qick2_readout_v1/src/` |
| Model (bit-exact) | `slab/sim/qick2_readout/ro_model.py` |
| Numerics against float and today's chain | `slab/sim/qick2_readout/numerics_ro.py`, `numerics_output.txt` |
| Bench and driver | `slab/sim/qick2_readout/tb_ro.sv`, `check_rtl.py` (`python check_rtl.py /tmp/WORK [A A0 B B0 B2]`) |
| Mutants | `slab/sim/qick2_readout/mutants.py` |
| Out-of-context script | `slab/sim/qick2_readout/ooc.tcl` (`vivado -mode batch -source ooc.tcl -tclargs WORK 3.255 K L CPLX W [synth]`) |
| Table package generator | `slab/sim/qick2_readout/gen_pkg.py` |
| Tests | `slab/tests/test_qick2_readout.py` (17 tests) |
