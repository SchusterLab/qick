# QICK II generator: baseline and candidate designs

Status: design study, 2026-11-29. Paper, a bit-level model, two small RTL simulations and
one out-of-context implementation of one channel's datapath. Nothing here is in a firmware
build. It fits the sequencer draft (`qick2-sequencer.md`): per-channel players issue timed
commands that reference a per-channel pulse table.

Dave's question: design the generator from scratch, use today's as the baseline, and keep
today's unless the new one is significantly better.

**Short answer.** Today's datapath is sound but it is not built to start a pulse every
cycle. Its sine tables also cost too much block RAM to put sixteen full-speed channels on a
ZCU216. A from-scratch channel computes every sample from absolute time, with no phase
accumulator (candidate B below). It starts a pulse on any clock, puts arbitrary pulses at
full scale, rounds without bias, and plays a flat-top from one command. Per full-speed
channel it uses 51 DSPs against 83, and 10 to 14 RAMB36 against 32 plus 16 to 64 for the
envelope, which moves to UltraRAM. One channel's datapath was implemented out of context at 599.04 MHz. It
used the estimated resources. After one pipeline fix it met timing out of context by only
+9 ps (§5). The control-path fix alone (candidate A) gets the pulse
rate on today's datapath at today's cost, and is the fallback.

Sources: RTL under `firmware/ip/`; hierarchical utilization and timing reported from the
routed checkpoint of the 2026-11-27 lab build (`build/slab_tprocv2_216_2026-11-27_plain-large`,
reports re-run on it today); library `qick_lib/qick/`; `slab/sim/qick2_generator/` (model,
testbenches, outputs). The RISC-Q, QubiC and Acadia comparisons come from their
repositories (paths at the end).

## 1. Baseline: today's generators

### 1.1 Datapath

**`axis_signal_gen_v6`** (full speed: 16 real samples per clock at 599.04 MHz,
DAC 9584.64 MS/s, no RF-DC mixer).

    FIFO (16 x 160 bit, FWFT) -> ctrl_sg_v6 FSM -> per-lane DDS phase and increment
          |                                         |
          |                     16 x Xilinx DDS Compiler (32-bit phase, 16-bit out, 96 dB SFDR, resync per pulse)
          |                                         |
          +-> envelope address --> 16 x 2 BRAM banks (I, Q) --+
                                                              v
                     product: (c*I - s*Q) >> 16     (signal_gen.v:347-356)
                     outsel mux: product | dds | envelope | zero   (:367-370)
                     gain: (x*g)[30:15]             (:373-376)
                     enable / stdysel: output, last sample, or zero   (:381-383)

- Carrier: 16 independent DDS cores, one per lane. At each pulse start the control block
  computes each lane's phase as `pinc*cnt_n + phase + pinc*i` and an increment
  `16*pinc`, and resyncs the DDS (`ctrl_sg_v6.sv:437-530`). `cnt_n` is the generator's own
  sample counter (+16 per clock), zeroed by a `phrst` pulse.
- Envelope: complex, 16 bits per component. It is stored "pre-split": lane i of word a
  is sample 16a+i, in 16 BRAM banks per component, all read at the same address. The
  length in samples is `16 * 2^N` (N = 10, 11, 12 in the lab build: 1.7 to 6.8 us).
- Product: only the real part, and two's-complement bit slices floor (round toward
  minus infinity), twice: once at `[31:16]` and again at `[30 -: 16]`. Envelope × DDS
  peaks at 2^30, so the product path reaches only **half of full scale**. The no-DDS
  build halves the envelope path "to match product path scaling" (`signal_gen.v:362`),
  and the library plays flat-top plateaus at half gain to match their ramps
  (`asm_v2.py:2194-2196`). Only the paths without the product reach full scale:
  `outsel="dds"` (constant pulses) and `"input"` (the envelope alone, no carrier).
- Between pulses: output enable off gives either the last sample (`stdysel` 0, the last
  lane broadcast to all 16) or zero. Periodic mode (`mode` 1) replays the current word
  until a new one arrives.

**`axis_sg_int4_v2`** (interpolated: 4 complex samples per clock at 430.08 MHz today, to
the RF-DC with ×4 interpolation and its NCO). It is the same control block with
`N_DDS = 4`, plus a 21-tap ×4 interpolating FIR (`fir_0`) on a quarter-rate complex
envelope, complex products, and complex output. Two known defects, both worked
around in the library: the FIR does not return to zero after a ramp-down, so a dummy
zero-gain pulse follows every flat-top ("workaround for FIR bug", `asm_v2.py:2253-2255`),
and FIR overshoot forces `MAXV_SCALE = 0.9` (`drivers/generator.py:303-327`).

**`axis_sg_mixmux8_v1`** (multiplexed readout drive: 8 tones, 4 complex samples per clock).
- Tone frequency, phase and gain are AXI registers. Only an 8-bit mask and a 32-bit
  length come per pulse (`ctrl.sv:1-9`).
- Eight free-running DDS banks are gated by the mask and summed. The sum is
  shift-scaled by the number of tones on (1, 2, 4 or 8; `sg_mux8.v` output mux), so each
  tone's amplitude depends on how many others are on.
- No `phrst` (the library skips muxed generators in `reset_phases()`), and phase is not
  tied to tProc time.

### 1.2 Wave word (v6 and int4: 160 bits, `ctrl_sg_v6.sv:1-15`)

| Field | Bits | Width | Meaning |
|---|---|---|---|
| freq | 31:0 | 32 | phase increment per sample (v6: fs/2^32 = 2.23 Hz at 9584.64 MS/s) |
| phase | 63:32 | 32 | phase offset |
| addr | 79:64 | 16 | envelope start word |
| gain | 111:96 | 16 | signed gain |
| nsamp | 143:128 | 16 | length in clock cycles |
| outsel | 145:144 | 2 | product, dds, envelope, zero |
| mode | 146 | 1 | one-shot, periodic |
| stdysel | 147 | 1 | hold last sample, zero |
| phrst | 148 | 1 | zero the sample counter at this pulse |

The other 43 bits are unused. Mixmux8 has a 40-bit word: mask, nsamp.

### 1.3 Minimum pulse length: why 3, and what 1 would need

The library refuses lengths under 3 clocks for every generator and for tProc-configured
readouts (`asm_v2.py:2132`, `2272`, `2382`). The two control blocks were simulated
(`slab/sim/qick2_generator/run_ctrl.sh`, outputs `ctrl_v6.txt`, `ctrl_int4.txt`):

- **v6 (`ctrl_sg_v6`)**: lengths 3, 2, 2, 2, 4, 2 play back to back with no gap. Length 2
  works. Length 1 hangs: the FSM leaves its count state only when the down-counter equals
  2 (`ctrl_sg_v6.sv:298`), so a 1 wraps through 65535 cycles. Downstream of the FSM
  everything is a fixed delay line, and the DDS resyncs on every pulse, so 2 should work
  end to end. That part was not simulated.
- **int4 (`ctrl`)**: lengths 3, 4, 3, 3 play, then a 2 hangs. Its FSM compares an up-counter
  with `nsamp - 2` (`ctrl.sv:298`), and in the first count cycle that compare still reads
  the previous word's `nsamp`, because `fifo_dout_r` is loaded one cycle late. So 3 is
  the real minimum here.
- **mixmux8**: READ, CNT0, then CNT until the counter equals nsamp (`ctrl.sv:118-128`),
  i.e. nsamp + 2 cycles per word.

The 3 is therefore the int4 limit, applied to every generator. For 1, each control block
needs a pipelined issue stage that loads the next word on the last cycle of the current
one, as Acadia's DMA does, instead of a READ state. The datapaths need no change. The
other limits are upstream: the 16-entry FIFO, and the tProc, which issues tens of
millions of pulses per second for the whole board (`qick2-sequencer.md`).

### 1.4 Latency (RTL count, v6)

From FIFO pop to the first sample on the AXI-Stream output, 29 cycles (48 ns): `en_reg`,
8 control registers, `en_la` 19, `en_la_r` 1. FIFO write-to-pop, the tProc and the RF-DC
add to that.

### 1.5 Resources (lab build 2026-11-27, routed, `report_utilization -hierarchical`)

| Instance (lab build) | LUT | FF | RAMB36 | RAMB18 | DSP |
|---|---|---|---|---|---|
| sg_v6, N = 12 (envelope 64 k samples) | 6351 | 10416 | 96 | 0 | 83 |
| sg_v6, N = 10 | 6171 | 10210 | 32 | 32 | 83 |
| of which datapath + DDS (`signal_gen_i`) | 5853 | 9342 | 32 | 0 | 83 |
| sg_int4_v2, N = 14 | 1692 | 4211 | 22 | 2 | 91 |
| sg_int4_v2, N = 13 | 1694 | 4235 | 16 | 0 | 91 |
| sg_mixmux8_v1 | 5594 | 22673 | 64 | 0 | 176 |

- **v6 DSPs**: 83 = 16 × 2 (DDS cores) + 16 × 2 (product) + 16 × 1 (gain) + 3 (phase
  multiply). **v6 BRAM**: the 16 DDS cores alone take 32 RAMB36, 2 per lane; the envelope
  takes 16 to 64 more.
- **int4** spends 91 DSPs on 4 lanes, most of them in the FIR and the complex products.
- **Whole build**: the generators (4 × v6, 11 × int4, 1 × mixmux8) use 1509 of the
  build's 2049 DSPs (35 % of the part's 4272). Their block RAM is about 510 RAMB36
  equivalents out of 951.5 used, and the build uses 88 % of the part's block RAM.
- **Sixteen full-speed v6 channels** at N = 12 would need 1536 RAMB36; the part has
  1080. Block RAM, not DSP, is what stops "every DAC at full speed" with today's block.

### 1.6 Timing at 599.04 MHz

Worst setup slack in the generator clock is +3 ps (`timing_summary.rpt`). The 2026-11-25
recipe and three post-route passes were needed. The worst paths inside `sg_v6_0` (paths
from the routed checkpoint, all within 25 ps):

- the lane offsets `pinc*i`: fanout 46 on `pinc_r2`, then a 32-bit add through 4 CARRY8,
  70 % route (+3 ps on `sg_v6_2`, +21 ps here);
- the product subtraction `a_r2 - b_r2`, done in fabric after the DSPs (+8 ps);
- the DDS accumulator input (+16 ps);
- the gain DSP to the enable/stdysel output mux (+19 ps).

int4 and mixmux8 have +87 ps and +132 ps at 430.08 MHz; at the integer plan's 299.52 MHz
they are easy.

### 1.7 Numerics (model: `slab/sim/qick2_generator/numerics.py`, output `numerics_output.txt`)

A continuous tone through each output path and a 14-bit DAC (top 14 of 16 bits),
65536-point coherent FFT. The v6 DDS is idealised (rounded exact sine), so v6 is shown
slightly better than it is.

| gain | path | amplitude (FS) | SFDR dBc | SINAD dB |
|---|---|---|---|---|
| 1.0 | v6 const (dds) | 1.000 | 104.0 | 85.9 |
| 1.0 | v6 arb (product) | **0.500** | 94.4 | **79.7** |
| 1.0 | candidate B | 1.000 | 102.1 | 85.8 |
| 0.1 | v6 arb | 0.050 | 80.7 | 60.1 |
| 0.1 | candidate B | 0.100 | 92.1 | 66.0 |
| 0.01 | v6 arb | 0.005 | 55.4 | 40.1 |
| 0.01 | candidate B | 0.010 | 65.0 | 46.1 |

- An arbitrary-envelope pulse loses 6 dB of range, and 6 dB of SINAD at any gain, to
  the half-scale product.
- The floors bias the output by −0.5 LSB16 (dds path) and −0.5 to −1.0 LSB16 (product
  path), against 0.00 for candidate B. In both cases the DAC's own truncation adds
  −1.5 LSB16, if it truncates (modelled, not checked).
- The library also truncates gains toward zero (`to_int(..., trunc=True)`,
  `asm_v2.py:2203-2208`), to avoid overflow.
- **The hardware-floor note.** `LAB_RELEASE.md` reports a floor of about 0.0023 of full
  scale (about 75 LSB16) at small gains on RF-board ZCU216s. The rounding offsets above
  are about 3 × 10⁻⁵ of full scale, two orders smaller, so they do not explain it. A
  programmable DC offset (16 adders) would cancel a DC component and would not touch
  anything at the carrier frequency. Which of the two the floor is has not been measured,
  so the DC offset is a cheap option, not a known fix.

### 1.8 Phase and resolution today

- **v6**: 32-bit frequency (2.23 Hz at 9584.64 MS/s) and 32-bit phase.
- **int4**: 32-bit at f_dds = 1720.32 MHz (0.40 Hz).
- **Phase model**: phase = frequency × the generator's own sample count + offset. The
  count is exact modulo 2^32. It counts from power-up or from the last `phrst`, not from
  tProc time.
- **Coherence between channels**, and with readouts, comes from resetting every channel on
  the same tick of the 28-cycle clock pattern (the lab's `TIME_SYNC_PERIOD` grid,
  `phase-reset-usage.md`).
- **Mixmux8 tones** have no reset at all.

## 2. RISC-Q, QubiC, Acadia

| | RISC-Q | QubiC (zcu216) | Acadia |
|---|---|---|---|
| Carrier | 1 CORDIC per clock for amp·e^{iφ(t)}, × 16 per-lane phasors (rebuilt by a shared CORDIC on a frequency change, 37 cycles) | 1 CORDIC, × 16 per-lane phasors precomputed in software and stored per frequency | RF-DC NCO only |
| Envelope | complex, × per lane (complex multiply); slow envelopes by sample repetition | complex, sample repetition ×4 (qdrv) / ×16 | stored IQ samples, 4 per clock at 200 MHz |
| Phase | f × absolute time, every cycle, no accumulator | f × free-running 27-bit counter | NCO (48-bit freq, 18-bit phase) |
| Word widths | freq, phase, amp 16 bits | freq index 9 b, phase 17 b, amp 16 b | descriptor: address, length, hold |
| Min spacing | 2 batches (timed-queue pop every 2nd cycle) | 3 clocks (processor) | 1 clock (descriptor loaded in last cycle of previous) |
| Rounding | round to nearest | truncation (`[30:15]`) | n/a |
| Resources | 97 DSP, 0 BRAM, 4.9 k LUT, 8.9 k FF per generator; 644-727 MHz OOC | not reported | not reported |
| Clock | 16 samples at ~500-555 MHz | 16 samples at 500 MHz | 4 samples at 200 MHz |

What to take from them:
- RISC-Q: absolute-time phase with no accumulator, rounding, and a DC/phase offset per
  channel.
- Acadia: gapless descriptor chaining and a "hold address" segment for flat tops.

What to avoid:
- 16-bit frequency words: 146 kHz steps at 9.58 GS/s.
- Repetition instead of interpolation (§4.3).
- Per-lane complex phasor multiplies: these are what cost RISC-Q its 97 DSPs.

## 3. QICK II generator: requirements

From the sequencer draft and Dave:

1. **A new pulse on any clock, sustained**: 1.67 ns at G = 599.04 MHz, 3.34 ns on
   interpolated channels at I = 299.52 MHz. Every pulse can change frequency, phase, gain
   and envelope.
2. **Deterministic**: fixed, published latency from command to sample, so the player can
   issue at T − latency. The generator cannot be late. What it can report is saturation
   (sticky flag) and, optionally, a pulse cut short by the next one.
3. **Phase = frequency × absolute time + phase**, from the board's one time base. No reset
   grid, no history.
   - With the integer clock plan, readout and generator frequency words of the same
     physical frequency differ by an exact factor 4 (DAC fs = 4 × ADC fs), so their phases
     agree with no reset.
   - Wrap is harmless: with integer increments, pinc × 2^32 ≡ 0 mod 2^32.
4. **Command**: one short command per pulse referencing the pulse table: `{valid,
   index[9:0]}` plus slot selects, at most one per clock. Parameter slots from the player
   apply on top of the entry:
   - phase: add (virtual Z);
   - gain: multiply, 1 DSP per channel, not per lane;
   - frequency: replace.
5. **Envelopes**:
   - per-sample complex envelope at 16 samples/clock;
   - optional interpolation of slow envelopes;
   - parametric flat-top (rise from memory, hold for n cycles, fall from memory) as one
     command;
   - constant pulses without memory.
6. **DRAG**: the complex envelope carries it. Per-pulse scaling of Q separately from I (for
   α sweeps without one envelope per α) is an option.
7. **DC offset**: per channel, or per pulse.
8. **Several tones per channel**, for multiplexed readout, each with its own per-pulse
   frequency, phase and gain, and absolute-time phase.
9. **Numerics**: full scale on every path, unbiased rounding, carrier error under 1 LSB16,
   optional output dither.
10. **One block, parameterised**: 16 real lanes at G, or 4 complex lanes at I, with the
    same table format and the same command.

### 3.1 What "significantly better" means (criteria)

| Criterion | Baseline (sg_v6 unless noted) | Target |
|---|---|---|
| Minimum pulse length / spacing | 3 cycles: 5.0 ns at 599 MHz (library; v6 hardware 2); int4 3 cycles: 7.0 ns today at 430.08 MHz, 10.0 ns at 299.52 MHz | 1 cycle (1.67 ns / 3.34 ns) |
| Sustained pulse rate | FIFO of 16, fed by the tProc; for the board, tens of M/s | 1 per clock per channel, indefinitely |
| DSP per full-speed channel | 83 | ≤ 55 |
| BRAM36 per full-speed channel (excluding envelope) | 32 | ≤ 12 |
| Envelope memory | private BRAM, 16-64 RAMB36 | UltraRAM (80 unused on the part) |
| Interpolated channel | 91 DSP (int4) | ≤ 30 |
| Timing at 599.04 MHz | +3 ps in system, after special effort | ≥ +100 ps out of context, no path near the limit by structure |
| Arbitrary pulse full scale | 0.5 | 1.0 |
| Rounding bias | −0.5 to −1.0 LSB16 | 0 |
| Phase | local counter, reset grid of 65.1 ns | absolute time, no reset |
| Flat-top | 3 waves (+1 on int4), each ≥ 3 cycles | 1 command |
| Latency | 29 cycles from FIFO pop | ≤ 29 |

## 4. Candidate architectures

All three take the same command and table, and all compute the lane phase the same way.

### Common front end

    cmd {idx, slots} --> pulse table (BRAM, 2 cycles) --> issue: start now, or continue
                                                         (addr++, hold, count)
    absolute time T (samples, low 32 bits)
          --> Phi = pinc*T + phase      (3 DSP, 4 stages, as ctrl_sg_v6.sv:463-491)
          --> theta_j = Phi + pinc*j    (j = 0..15; pinc*j by at most 2 pipelined adds)

- **No state carries from one cycle to the next** except the address and length counters.
  Each output word is a pure function of (entry, T, word index, envelope word). A pulse
  can therefore replace another on any clock, and a bit-exact software model is easy
  (it was done, §5).
- **The lane offsets** are today's critical path. Here they are pipelined over two
  stages, with the shift-add form chosen per lane: 3, 5, 7, 9 and 15 need one add; 11 and
  13 need two.

### Candidate A: today's datapath, new control

    issue stage (load next entry in the last cycle of the current one; no FSM READ state)
      --> v6 datapath unchanged (DDS cores resynced per pulse, product, gain)
      + fix: product taken at [30:15] with rounding (full scale), round in the gain stage
      + optional DC adder, flat-top hold counter

- **Resources**: as today, 83 DSP and 32 + envelope RAMB36 per channel.
- **Pulse rate**: one per cycle on clock boundaries, since the DDS resync already works
  per pulse.
- **Risk**: the least work, but timing stays at +3 ps and the BRAM problem stays.

### Candidate B: stateless Cartesian, own sine tables (recommended)

    theta_j --> quadrant fold --> quarter-wave sine table, 1024 x 17 bits, one RAMB18 per lane
               (port A: sin at bin midpoint, port B: cos = sin(pi/2 - x))
           --> first-order Taylor correction in LUTs: s + d*c, c - d*s
               (d = 8 bits of residual phase, times the top 8 bits of the other value)
           --> DSP1: c*I ; DSP2: PCIN - s*Q (+ rounding constant) ; round to 2^-17
           --> DSP3: x*g + rounding constant ; round to 2^-15
           --> + dc, saturate --> 16 bits per lane

- **Per full-speed channel**:
  - DSP: 16 × 3 + 3 = 51;
  - carrier: 16 RAMB18 (= 8 RAMB36), plus the 256-entry correction ROM (another 8 RAMB18,
    or about 0.6 k LUTs);
  - pulse table: 2 RAMB36 for 512 × 128 bits;
  - envelope: 8 URAM for 4096 words of 16 complex samples, 6.8 us. Using both URAM ports
    for reading would halve that to 4 URAM per channel, at the price of loading only
    while the channel is idle.
- **Interpolated channel** (4 complex lanes at 299.52 MHz): complex output needs 4
  products + 2 gains per lane, so 4 × 6 + 3 = 27 DSP and 2 RAMB36, against int4's 91 DSP.
  An interpolator is optional (§4.3), not a FIR.
- **Multiplexed channel** (K tones at 4 complex lanes): per tone the same carrier, times
  a per-pulse tone gain (2 DSP per lane), then summed. Eight tones come to
  8 × (4 × 2 + 3) = 88 DSP and 16 RAMB36, against mixmux8's 176 DSP and 64 RAMB36. Each
  tone gets per-pulse frequency, phase and gain, and absolute-time phase.
- **Carrier accuracy** (model, 2 × 10⁶ random phases): max 0.52, rms 0.17 LSB16. The
  idealised rounded DDS gives max 0.50, rms 0.35. Without the Taylor term the error is
  50 LSB16 max, so the correction is required.
- **DRAG option**: a per-pulse Q gain costs 1 more DSP per lane (I·(g_I c) − Q·(g_Q s)), so
  67 DSP per channel.

### Candidate C: polar

    envelope stored as (A signed, phi);  theta_j + phi_j --> cos only (table + Taylor, as B)
    DSP1: g*A ; DSP2: (gA)*cos ; round ; + dc

- **Resources**: 2 DSP per lane, 35 per channel, same tables as B.
- **Costs**:
  - no per-pulse scaling of the DRAG component: one envelope per α;
  - interpolating phase near amplitude zeros of a general complex envelope needs care;
  - complex output (interpolated channels) needs sin too, which gives back most of the
    saving.
- **When it pays**: only if DSPs become the binding resource, which they are not (§1.5).

### Rejected: per-lane CORDIC

16 stages × 16 lanes × 3 adders of 18 bits come to about 14 k LUTs and 15 k FFs per
channel, with 0 DSP for the carrier. Sixteen channels would take about half the part's
LUTs. RISC-Q's mixed form (one CORDIC plus per-lane phasor multiplies) costs 97 DSPs,
more than today.

### 4.1 A pulse every cycle, and sub-clock starts

- **On clock boundaries**: all three candidates, by construction of the issue stage. In
  B the context (pinc, phase, gain, dc, active) travels down the pipeline with its word,
  as v6's latency registers do today. This was simulated (§5).
- **Within the 16-sample word (start at lane k)**:
  - *Envelope shifted at compile time*: store the arbitrary pulse already delayed by k
    samples. This needs no hardware, and absolute-time phase keeps the carrier right
    automatically. It costs memory per distinct shift.
  - *Lane mask for constant and parametric pulses*: lanes below k keep the old context.
    About 50 LUTs; no memory involved.
  - *Full hardware start at any lane*: two contexts per lane in the transition word, two
    envelope reads (both URAM/BRAM ports) and a 16:1 rotation per lane and component.
    About 2-2.5 k LUTs per channel, and the second read port is lost to loading.
- **Proposal**: clock-grid starts, plus the first two options; the third only if an
  experiment needs it.

### 4.2 Between pulses and flat tops

- A pulse-table entry has `rise` (words from memory), `hold` (cycles at the last rise
  word, which the compiler makes a flat word), then the fall (the rest of the envelope).
  That is one 16-bit counter and a hold on the address increment.
- Idle output is zero, the last sample, or the DC offset.
- CW (continuous wave) is a pulse with an endless hold.

### 4.3 Slow envelopes: interpolation (model, DRAG Gaussian 4σ, max error in 14-bit LSB)

| σ | ×4 hold | ×4 linear | ×4 cubic | ×16 linear | ×16 cubic |
|---|---|---|---|---|---|
| 4 ns | 389 | 11 | 0.2 | 176 | 18 |
| 10 ns | 156 | 1.8 | 0.0 | 28 | 0.9 |

- Sample repetition (what RISC-Q and QubiC do) is wrong by percents of full scale for
  short pulses.
- **Linear ×4** costs about 1.7 k LUTs per channel, because the lane weights are fixed
  dyadic fractions (shift-adds). It is good for σ ≥ 10 ns.
- **Cubic** (Catmull-Rom) is nearly exact at ×4 and good at ×16 for σ ≥ 10 ns, but needs
  4 taps per lane and component: about 9 k LUTs, or 128 DSPs, per channel.
- **Conclusion**: linear ×4 as a build option on full-speed channels; cubic only on the
  few channels that play long shaped pulses.
- Polar envelopes interpolate a linear phase ramp (a detuning) exactly. Cartesian ones
  do not.

## 5. Feasibility check (measured)

- **Bit-exact model against RTL.**
  - `slab/sim/qick2_generator/cand_gen.sv` is candidate B for one full-speed channel:
    command input, pulse table, issue stage, phase, 16 lanes, URAM envelope, DC,
    saturation. There are no slots, flags, interpolation or flat-top hold.
  - `check_rtl.py` drives it in xsim with random tables and envelopes, and a command on
    every cycle for the first 20 cycles, then 60 % of cycles, with lengths 1 to 20.
  - It compares all 640 output words (525 active) against `numerics.cand_rtl_output`:
    **all match exactly**.
  - Latency by pipeline count: command presented in cycle 0, first word in cycle 26
    (43 ns), against v6's 29 from FIFO pop.
- **Out-of-context implementation** (Vivado 2024.1, xczu49dr-2, 599.04 MHz clock, one run,
  niced, one thread, on a loaded machine):

  | | LUT | FF | RAMB36 tiles | URAM | DSP | WNS | failing endpoints |
  |---|---|---|---|---|---|---|---|
  | post-synthesis | 6846 | 5859 | 14 | 8 | 51 | −0.121 ns | |
  | post-route (+ phys_opt) | 6685 | 6491 | 14 | 8 | 51 | **−0.132 ns** | 77 of 17002 (TNS −3.2 ns) |

  - Hold met: +43 ps.
  - **Resources are as estimated.** 14 RAMB36 tiles: 16 RAMB18 for the carrier tables,
    8 RAMB18 for the correction ROM, 2 RAMB36 for the pulse table. The 8 URAMs hold the
    envelope.
  - **Timing misses by 132 ps.** All 20 worst paths are in one place: the Taylor partial
    products, i.e. the correction ROM (in BRAM, no output register) feeding a 10 × 4 LUT
    multiplier, 5-7 logic levels in one cycle. The DSP chain, the URAM reads, the phase
    multiply and the lane adders are not among them.
  - A first run, with the rounding constant on DSP2, mapped the cascade badly (−0.70 ns
    after synthesis) and was stopped before placement. Moving the constant to DSP1 fixed
    it.
- **Third run (after this note's first version):**
  - Changes: the correction ROM moved to LUTs, and the Taylor product split into four
    10 × 2 partial products, two adds and one add, one more cycle.
  - Still bit-exact against the model: 640/640 words.
  - New latency: 27 cycles (45 ns) from command to first word.

  | | LUT | FF | RAMB36 tiles | URAM | DSP | WNS | failing endpoints |
  |---|---|---|---|---|---|---|---|
  | post-synthesis | | | | | | +0.178 ns | |
  | post-route (+ phys_opt) | 7251 | 7976 | 10 | 8 | 51 | **+0.009 ns** | 0 of 18615 |

  - Hold met: +45 ps.
  - **Timing closes, but only by 9 ps.** The worst paths:
    - the corrected-value add, `c11 = c0 − (cc + 512) >> 10` (4 CARRY8);
    - the lane phase add, `th = phi + pj` (fan-out of `phi` to 16 lanes, 3 CARRY8).
  - This is no better than today's +3 ps, and it is out of context, which is optimistic.
  - The target of ≥ +100 ps still needs more work:
    - one more stage, splitting the 18-bit correction add;
    - `phi` replicated per lane group;
    - the lane phase add done on the top 20 bits only (the model must follow).

  Each of these costs at most one cycle.
- **Fourth run (this round):**
  - Changes:
    - the correction is rounded in one stage and added in the next (`csr`, then `s11`/`c11`);
    - `Phi` is held in four copies, one per four lanes, with `dont_touch`.
  - The datapath moved into `firmware/ip/axis_sg_b_v1/src/cand_gen_core.sv`, shared by the
    feasibility RTL and the lab block. Its tables are now SystemVerilog functions
    (`cand_gen_pkg.sv`).
  - Still bit-exact: 640/640 words.
  - Latency is 28 cycles (46.7 ns) from command, against v6's 29 from FIFO pop.

  | | LUT | FF | RAMB36 tiles | URAM | DSP | WNS | failing endpoints |
  |---|---|---|---|---|---|---|---|
  | post-synthesis | | | | | | +0.178 ns | |
  | post-route (+ phys_opt) | 7239 | 8399 | 10 | 8 | 51 | **+0.169 ns** | 0 of 18734 |

  - Hold met: +43 ps. The run was niced, single-threaded, on a machine at load ~148 on 64
    cores.
  - **Target of +100 ps met, out of context.** The worst paths are now:
    - the DC add into `y`, from the 22-deep `p_dc` delay line (3 levels);
    - the lane-offset adds `pinc*j` (`pj1`, 5 levels).

    Neither is in the carrier. In-system slack is still to be measured.

## 6. Recommendation

1. **Prototype candidate B, one full-speed channel.** It is the only candidate that beats
   the baseline on every criterion in §3.1 except timing, which is not yet shown (§5):
   - pulse rate ×3;
   - 39 % fewer DSPs per channel;
   - 10-14 RAMB36 per channel against 48-96, with the envelope in UltraRAM;
   - full scale and unbiased rounding;
   - absolute-time phase.

   On the interpolated and multiplexed channels the margin is larger (27 against 91 DSPs,
   88 against 176).
2. **Cheapest decisive experiments, in order:**
   1. done here: the bit-exact model, RTL equality, and an out-of-context run of the
      datapath;
   2. done: one more stage on the correction add and replicated `phi`, rerun out of
      context: +169 ps;
   3. the same channel placed inside the lab build in place of `axis_signal_gen_v6_0`
      (written: `make_bd.py --sg-b`, §8; one implementation on the build machine, when it
      is free), to get in-system slack;
   4. a board test: the same pulses through v6 and through B into the same DAC, compared
      with the model, plus the 0.0023 floor measured with and without a DC offset.
3. **Candidate A stays the fallback.** If B fails in-system timing, the control-path change
   alone gives a pulse every cycle on today's datapath.

| Criterion | Baseline (v6 / int4 / mixmux8) | A | B | C |
|---|---|---|---|---|
| Min pulse | 3 cycles (5.0 ns; int4 7.0 ns today, 10 ns at 299.52 MHz) | 1 cycle | 1 cycle | 1 cycle |
| Sustained rate | tProc-limited | 1/clock | 1/clock | 1/clock |
| DSP, full-speed channel | 83 | 83 | 51 (67 with DRAG gain) | 35 |
| BRAM36, full-speed, excl. envelope | 32 | 32 | 8 + 2 table (+4 ROM) | same as B |
| Envelope | BRAM | BRAM | URAM | URAM |
| DSP, interpolated / 8-tone | 91 / 176 | 91 / 176 | 27 / 88 | ~16 / n.a. |
| Slack at 599 MHz | +3 ps in system | +3 ps | +169 ps OOC (4th run); with sample resolution and ramps +90 ps OOC (5th run); in system not yet | not built |
| Arbitrary pulse full scale | 0.5 | 1.0 | 1.0 | 1.0 |
| Rounding bias (LSB16) | −0.5 to −1.0 | 0 | 0 | 0 |
| Phase | local, reset grid | local | absolute | absolute |
| Flat-top | 3-4 waves | 1 command | 1 command | 1 command |
| Latency | 29 cycles from FIFO | ~29 | 28 from command (lab block: equal to v6) | ~26 |
| Per-pulse DRAG ratio | no | no | option | no |

**Where today's generators are already good enough.**
- The v6 carrier is clean: 96 dB SFDR is beyond what a 14-bit DAC shows.
- 32-bit frequency and phase are fine, and nothing here asks for more.
- The phase arithmetic is exact. Its only defect is the local time origin.
- Within one pulse v6 is correct, and its control block plays 2-cycle pulses back to
  back in simulation (the library says 3).
- Envelope sizes are adequate for qubit pulses.
- If the lab keeps four full-speed channels and is content with 5 ns spacing, v6 with
  the library minimum lowered to 2 and a rounding fix is enough. What it cannot give is
  1-cycle pulses at sixteen full-speed channels, absolute-time phase, and cheap
  interpolated and multiplexed channels.

## 7. Scaling to faster converters (estimates, not measured)

Scaling question: a DAC about 1.5 to 2 times faster, fed at a fabric clock of 500-600 MHz,
so 24 or 32 lanes per clock instead of 16.

How the costs were scaled: the measured 16-lane channel (§5) was scaled per lane. Per
lane that is 3 DSP (B) or 2 (C), one RAMB18 for the carrier table, about 350 LUT and
400 FF. Per channel there is a fixed 3 DSP (phase multiply), 2 RAMB36 (pulse table) and
the envelope memory.

| Lanes | B DSP | B with DRAG Q gain | C DSP | Carrier RAMB36 | Envelope bits/clock (URAM, one port / both ports) | B LUT (est.) |
|---|---|---|---|---|---|---|
| 16 | 51 (measured) | 67 | 35 | 8 | 512 (8 / 4) | 6.7 k (measured) |
| 24 | 75 | 99 | 51 | 12 | 768 (11 / 6) | ~9.5 k |
| 32 | 99 | 131 | 67 | 16 | 1024 (15 / 8) | ~12.5 k |

Channels per device with about 2,250 DSP slices (DSP only; readouts and the rest of the
system are not counted):

| Lanes | B, all DSPs | B, half the DSPs | C, all | C, half |
|---|---|---|---|---|
| 24 | 30 | 15 | 44 | 22 |
| 32 | 22 | 11 | 33 | 16 |

- **What does not change with the lane count:**
  - The per-lane paths stay the same length, so timing at 500-600 MHz is as in §5.
  - The lane offsets `pinc*j` still need at most two adds for j < 32 (in signed-digit
    form, a 5-bit j has at most three non-zero digits).
- **What grows:** the fan-out of `pinc` and `Phi` (registers must be replicated), and the
  envelope width.
- **At 24-32 lanes, memory binds before DSP does.** The envelope needs 11-15 URAMs per
  channel on one port, or 6-8 using both ports for reading. The carrier tables need 12-16
  RAMB36 per channel.
- **Carrier tables in LUTs** take them out of block RAM: the 256-entry table variant in
  `numerics.py` has 1.0 LSB16 max error, at roughly 250 LUT per lane.
- **C's DSP lead** grows with the lane count (one DSP per lane), but its envelope
  restrictions (§4) do not change.

### 7.1 Lower internal rate, with the converter's interpolation and mixer

The generator produces Lc complex samples per clock at the fabric rate Fc. The
converter's hard interpolator raises the rate to the DAC's, and its NCO shifts the band
to the carrier.

- **Cost.** 4 complex lanes come to about 27 DSP per channel (§4, interpolated
  channel), so DSP stops being a constraint: about 80 such channels per 2,250 DSPs before
  anything else.
- **Bandwidth.** The usable band is roughly ±0.4 × Lc × Fc around the NCO frequency
  (interpolation filter pass band about 80 % of Nyquist). For example, 4 lanes at
  600 MHz give about ±1 GHz. Pulses and per-pulse frequency changes are confined to that
  band; going outside it needs an NCO change.
- **Minimum pulse spacing.** Commands still take effect on any fabric clock (1.7-2 ns),
  so the spacing in time is unchanged. What the DAC output can follow is limited by the
  band: edges are no sharper than about 1/(2 × band). The interpolation filters add a
  fixed latency (tens of ns, to be measured) and ringing that overlaps adjacent pulses.
- **Phase model.** The output phase is the NCO phase plus the fabric phase. "Phase =
  frequency × absolute time" holds only if:
  1. the NCO accumulator is reset at a known absolute time T0 (the converter's
     synchronised NCO reset or update event);
  2. its frequency word is an exact rational of the time base (true with integer clock
     plans and a wide NCO word).

  The fabric then computes Δf × T + f_nco × T0 + phase, a per-channel constant, and the
  sum is f × T with no reset per pulse.
- **NCO frequency changes** go through a synchronised register update, not a pulse
  command, so they belong between shots or segments (as Acadia does), not every cycle.
- **The cost** is one-time synchronisation work and a band limit. The gain is DSP and
  memory: the envelope rate drops by a factor of 8-16.

### 7.2 Implications noticed while building the ZCU216 block (generic, for the next generation)

- **Keep the time base in the generator's clock.** Crossing an absolute time from the
  tProc clock to the generator clock costs 2-3 cycles of synchroniser and is only
  deterministic because the two clocks share a short repeat pattern (§8). On a device with
  more converters and clock domains, distribute one time-zero event (or one shared
  counter clock) and let every generator count samples locally. Do not send the time
  value across.
- **Wide wave words are cheap to keep.** The 160-bit v6 word maps onto B with no
  loss. The 168-bit tProc word already has unused bits (gain[31:16], addr[23:16]), which
  could carry a DC offset or a second gain without a new port.
- **Envelope memory decides the channel count.** Even at 16 lanes, the v6-compatible
  BRAM envelope (32 RAMB36 at N = 12) outweighs B's own datapath (8 RAMB18 carrier
  tables). At 24-32 lanes the envelope bus doubles, so plan URAM (or interpolated
  envelopes) per channel from the start.
- **Compatibility flags cost nothing in the datapath.** Half-scale v6 behaviour
  (COMPAT_HALF) is one rounding constant and one shift. A next-generation family can
  keep an old-library mode in every generator for the transition at no DSP cost.

## 8. Drop-in block for the ZCU216 lab build (axis_sg_b_v1)

Files:
- `firmware/ip/axis_sg_b_v1/src/`:
  - `axis_sg_b_v1.v` (top, module reference);
  - `sg_b_top.sv` (FIFO, envelope memory, issue stage, time zero);
  - `cand_gen_core.sv` (the datapath, shared with the feasibility RTL);
  - `cand_gen_pkg.sv` (tables, generated by `slab/sim/qick2_generator/gen_tables.py`).
- Reused unchanged from `axis_signal_gen_v6`: `axi_slv_sg_v6`, `data_writer`,
  `synchronizer_n`, `hdl/fifo_xpm`, `hdl/bram_dp_xpm`.

**Ports, as the block design sees them.** They are those of `axis_signal_gen_v6`, plus
two optional ones:

| Port | Clock | What | Same as v6? |
|---|---|---|---|
| `s_axi` | `s_axi_aclk` (PS 100 MHz) | AXI-Lite: START_ADDR_REG (0), WE_REG (1) | yes, same block |
| `s0_axis` | `s0_axis_aclk` (PS) | envelope load, 32 bits {Q, I} per sample, lane = address mod 16 | yes, same `data_writer` and memory layout |
| `s1_axis` | `aclk` (DAC tile 0, 599.04 MHz) | 160-bit wave word from `sg_translator` (tProc 168-bit word: freq, phase, addr[15:0], gain[15:0], nsamp[15:0], conf) into a 16-deep FIFO | yes, same word and FIFO |
| `m_axis` | `aclk` | 16 × 16-bit samples per clock to the RF-DC | yes |
| `t_clk`, `t_time_abs` | tProc time clock (430.08 MHz) | `qick_processor_0/t_time_abs_o` (48 bits) | new |

**Wave word to B's command.** The issue stage reads the FIFO and follows v6's rules:
- back-to-back words;
- nsamp cycles each, any nsamp ≥ 1 (v6's control hangs at 1);
- periodic mode replays the word while the FIFO is empty;
- stdysel picks last sample or zero when idle;
- outsel: product, dds, input or zero.

Per cycle it hands the core the state (active, sample time, envelope address, pinc, phase,
gain, outsel). The pulse table of §5 is not used here: the tProc sends the parameters in
every word, as today.

**Phase reference and time.**
- The core needs a sample time. In the wrapper this is a 32-bit sample counter in the
  generator clock (+16 per cycle).
- `phrst` zeroes the counter when its word starts. This is exactly v6's rule: phase =
  phase + freq × (samples since the last phrst).
- With TIME_ZERO = 1 (set by the make_bd option), the counter is also loaded with TZ_LOAD
  when the tProc time leaves zero, i.e. at the start of each program. Without phrst, every
  pulse then has phase = freq × (time since program start) + phase: absolute-time phase.
- 32 bits of samples wrap at 0.45 s. The phase is exact anyway, because
  pinc × t mod 2^32 only needs t mod 2^32.
- The tProc's time_init and time_updt offsets are not followed.

**Clock crossing.**
- The tProc time base runs on `t_clk`, which here is clk_dac2, 430.08 MHz. The generator
  runs on clk_dac0, 599.04 MHz. The two clocks are asynchronous groups in `timing.xdc`.
- Only one event crosses, not the 48-bit time:
  - in `t_clk`, "time was 0 and is not now" toggles a flag;
  - in `aclk`, the flag goes through two ASYNC_REG flops and an edge detect;
  - the edge loads the counter.
- Delay: 2-3 generator cycles. Measured in xsim: 4.31 ns from the `t_clk` edge to the
  counter load.
- 599.04 / 430.08 = 39/28, and TIME_SYNC_PERIOD = 28 aligns time zero to the clocks'
  common period. The relative phase of the two clocks at time zero is therefore the same
  at every reset, and so is the delay. It is a fixed offset, absorbed into TZ_LOAD, or
  into the phase calibration that every channel needs anyway.
- If the clocks' relative phase lands within setup/hold of the synchroniser, the delay
  could be either of two values from one power-up to the next. Check this on the board
  (a phase step of 16 × pinc between runs). If it happens, add a delay tap.

**Latency.** With the event-driven core of §9 the block's wave-push-to-DAC-word latency
equals v6's with no extra registers (EXTRA_LAT = 0; it was 4 with the earlier core).
Since the timing fix of §10 it is 2 clocks later than v6, and the envelope is in UltraRAM
(the resource and risk lines below are from before §10).
Measured in xsim: first output word in the same cycle, and the same 169 pulse words
within 2 LSB16 as before.

**v6 against B, same commands (xsim, `slab/sim/qick2_generator/v6_vs_b/run_compare.py`).**
- What was played:
  - one envelope load through AXI-Lite and s0_axis;
  - eleven wave words: phrst, back-to-back lengths 10/2/7/5/3/2/4, negative gain, the
    dds/input/zero outsels, last-value and zero idle, periodic mode, and a 64-cycle pulse.
- The DDS Compiler in v6 is replaced by an ideal behavioural model
  (`dds_compiler_0_model.sv`: resync, latency 10, round(32767·cos/sin)). Carrier
  differences of 1 LSB are therefore B's table error, not v6's.
- Result, measured:

  | | COMPAT_HALF = 1 (v6 scale) | COMPAT_HALF = 0 (full scale) |
  |---|---|---|
  | latency difference | 0 cycles | 0 cycles |
  | pulse words (169), max \|B − v6\| | 2 LSB16 | \|B − 2·v6\| ≤ 4 |
  | mean (B − v6) | +0.93 LSB16 | |
  | idle "last value" | differs (below) | |
  | after a TIME_ZERO event, without phrst | phase differs, as intended | |

- Expected differences:
  1. **Full scale.** v6's product is (c·I − s·Q) >> 16 with c, s ≤ 32767, so at most half
     of full scale. B gives the same with COMPAT_HALF = 1 and twice that with 0.
  2. **Rounding.** v6 floors twice (product and gain), so it is biased by −0.5 to −1
     LSB16; B rounds. This is the +0.93 mean.
  3. **Carrier table.** B's quarter-wave table plus Taylor correction, against the DDS
     core: ≤ 1 LSB16 (§1.7).
  4. **Latency.** Equal (EXTRA_LAT = 0).
  5. **Phase reference.** Identical with phrst. With TIME_ZERO, pulses without phrst take
     their phase from program start, not from the last phrst.
  6. **Idle last value.** v6 holds lane 15 of the second-to-last word of the pulse
     (`signal_gen.v` latches `last_r` on `en_la` but outputs on `en_la_r`, one cycle
     later). B holds the last sample of the last word. This is a v6 bug (upstream log
     candidate).

**Resources, estimated.** About 51 DSP (B) against 83 (v6). Carrier tables are 8 RAMB18
against 32 RAMB36 for the DDS cores. The envelope memory is identical, 32 RAMB36 at
N = 12, as v6. LUT and FF are about as §5 plus the FIFO and 4 × 256 output flops. Not
yet implemented inside the build.

**Library.**
- `qick_lib/qick/drivers/generator.py`: `AxisSgB(AxisSignalGen)` binds
  `xilinx.com:module_ref:axis_sg_b_v1:1.0`. It sets N_DDS = 16 and reads COMPAT_HALF
  and TIME_ZERO into the channel config.
- `asm_v1.py` and `asm_v2.py`: the type uses the v6 pulse managers and accepts phrst.
- `slab/tests/test_sg_b_driver.py` (fake pynq): config, registers, and a program
  compiled for a v6 channel and for a B channel give identical tProc code and envelopes.

**Build (written, not run).**
- `python3 make_bd.py --sg-b` replaces `axis_signal_gen_v6_0` (DAC tile 0, channel 0)
  with `axis_sg_b_v1_0`:
  - the B sources are added to the project at the top of the block design script;
  - same connections and address (0x4001C0000);
  - `t_clk` goes on the tProc time-clock net and `t_time_abs` on
    `qick_processor_0/t_time_abs_o`;
  - CONFIG N = 12, COMPAT_HALF = 1, TIME_ZERO = 1.
- Without the flag the output is unchanged (regenerated, no diff).
- To merge into `lab/box-firmware`:
  1. take `firmware/ip/axis_sg_b_v1/`, the make_bd.py change, the driver, the asm entries
     and the test;
  2. run `python3 make_bd.py --sg-b` (on top of that branch's own presets) and build.
- No new IP needs packaging and no XDC change is needed: the clock groups already cover
  dac0/dac2/PS.
- Risks to check in the first build:
  - module-reference interface inference (AXI-Lite segment name `reg0`);
  - URAM is not used, so placement is like v6's;
  - in-system slack of the core at 599.04 MHz.

## 9. Sample resolution, ramps and baseband (build options of candidate B)

The lab head made sample-resolution start and length a requirement and asked for chirps
(proposal §2a, §2b). The player already delivers what the generator needs: a start record
with the sub-clock offset, the duration in samples, and the frequency and gain rates
(`qick2-player-rtl.md`, "Generator"). All three options below are build parameters of
`cand_gen_core.sv` and can be switched off, so the cost of each one shows.

**What was built (simulation and model).**
- `slab/sim/qick2_generator/gen_model.py` was written first. It is the sample-exact model
  of all options.
- `cand_gen_core.sv` was rewritten around it. It is now driven by events: at most one
  pulse start per clock, with the lane-0 sample time of that clock.
- Six build configurations are bit-exact in xsim (`check_rtl.py`).
- Model-level tests are in `test_gen_model.py`.
- The `axis_sg_b_v1` drop-in uses the new core with every option off. It still matches v6
  as in §8 (measured again).

### 9.1 The rules (gen_model.py)

- **Sample resolution (SR).**
  - A pulse starts at sample `sub` of its clock and lasts `dur` samples.
  - A start ends whatever is playing from that sample on. One start per clock is allowed,
    so one pulse can end and the next begin inside the same clock: back to back, no gap,
    no overlap.
  - With SR = 0, pulses start on lane 0 and play ceil(dur / 16) whole clocks, as before.
- **Ramps (RAMPS).** These follow the player model's convention exactly (R = 2^16, so
  rf = 16; phase 32 bits, frequency rate 48 bits mod 2^48, gain rate 32 bits signed):

      phase(n) = floor(((phase0 R + f R n + frate tri(n)) mod 2^48) / R),  phase0 = f t_abs + phase
      gain(n)  = sat16(floor((g R + grate n) / R)),                         tri(n) = n (n - 1) / 2

  - The convention fits the hardware with no change. The per-clock form uses additions of
    constants only, and is exact mod 2^48.
  - The one choice the generator adds is the saturation of the gain to 16 bits, which the
    player model leaves to the generator. The accumulator is 54 bits, enough for
    |g R + grate n| with n < 2^21, so nothing wraps before saturation.
  - "Return to f × t_abs" (coherent) needs nothing: the next pulse's phase is computed
    from absolute time, as always.
  - "Report accumulated phase" (toFrame): the generator outputs
    q = floor((frate tri(dur) mod 2^48) / R) at a fixed latency after the start, for the
    player to add to the pulse's frame. This is the model's q, with dur < 2^21.
- **Baseband (BB).** This is a channel kind with no carrier hardware.
  - x = I for outsel product and input; x = 1.0 for outsel dds, so the output is the gain,
    exactly; x = 0 for zero.
  - Idle samples hold the last sample. With SR this is the true last sample, in whichever
    lane it fell, not lane 15 of the last word (§8 lists v6's bug).
  - **Exact landing** is a rule for the compiler: with grate = ceil((g1 − g0) R / N), the
    gain at sample N is g1 exactly, up- or down-ramp, for any N ≤ 2^16. The proof is one
    line: g0 R + grate N lies in [g1 R, g1 R + N). Hardware rounding is not needed.

### 9.2 How the hardware does it

- **Phase with ramps.** For each pulse state, three 48-bit words in R units are kept at
  lane 0 of the clock: Φ, F (frequency) and K (the per-clock step). Each clock:
  Φ += K, K += 256·frate, F += 16·frate.

  Lane j adds j·F + tri(j)·frate. These are constants, done as shift-adds in two adder
  levels (at most four terms, arranged so that no pair needs a double negation).
- **Start values.** In the start clock, lane 0 is sample n = −sub:
  - Φ = R(f t + phase) + tri(sub+1)·frate;
  - F = R f − sub·frate;
  - G = g R − sub·grate.

  These are prepared in a 7-cycle pipeline. The only multiply is f × t, the 3 DSPs it
  always used.
- **Two pulse states.** The second state is "the pulse that starts in this clock". Each
  lane picks its state by ownership: lanes ≥ sub belong to the new pulse, the others to the
  current one. The pick is a 2:1 select feeding the lane's first adder. After the clock,
  the new state becomes the current one.
- **Envelope aligned to the start sample, cheaper than two words and a rotate.**
  - The envelope memory is split into 16 banks (bank b holds sample b of every word).
  - For a pulse starting at sub, bank b is needed by lane (b + sub) mod 16, at word
    w − [b ≥ 16 − sub]. Each bank therefore needs one read per pulse state at its own
    address, not two words.
  - The data then goes through a 16-lane rotate by sub (two 4:1 stages) per state, and a
    select by owner.
  - The two pulse states can need the same bank in one clock (the tail of one pulse and the
    head of the next), so each bank is read on both ports of its UltraRAM: port A for the
    current pulse (and the host write), port B for the new one. That is 16 URAM per channel
    instead of 8.
  - In the drop-in's BRAM layout (one memory per lane) the per-bank addresses cost
    nothing, but the second read port would need a second copy of the envelope BRAM.
- **Hold of the last sample.** A 16-lane prefix scan (two stages) fills every idle lane
  with the last active sample before it in the clock, or with the value carried from
  earlier clocks.

### 9.3 Tests (measured)

`check_rtl.py` runs one schedule of 960 clocks, in sections, through each configuration
and compares every output word and every ramp-end report with the model:

| Section | What |
|---|---|
| offsets | a pulse starting at each of the 16 lane offsets |
| step10ns | 10 ns pulses (96 samples), start stepped by one sample (16 pulses), then duration stepped by one sample, 88 to 104 |
| shared | six back-to-back chains of five pulses (each next pulse starts at the previous one's end sample, mostly inside a clock); six starts cutting a pulse short; six cases of a pulse ending at lane a and the next starting at lane b > a of the same clock |
| dense | a command on every cycle for 100 cycles, random offsets, durations 1 to 40 |
| chirp | eight pulses of 150-400 samples with random 48-bit frequency rates and gain ramps, all with ramp-end reports |
| landing | ten ramps on outsel 1 from g0 to exactly g1, then hold |

| Configuration | SR | RAMPS | BB | Words compared | Result | Latency, command to first word |
|---|---|---|---|---|---|---|
| base | 0 | 0 | 0 | 1050 | bit-exact | 30 cycles |
| half (v6 scale) | 0 | 0 | 0 | 1050 | bit-exact | 30 |
| sr | 1 | 0 | 0 | 1047 | bit-exact | 33 |
| ramps | 0 | 1 | 0 | 1048 | bit-exact, 53/53 reports | 32 |
| full | 1 | 1 | 0 | 1045 | bit-exact, 53/53 reports | 35 |
| bb | 1 | 1 | 1 | 1045 | bit-exact; 10/10 ramps land on target and hold it | 35 |

- Configurations without an option apply the model's rules for that build: whole clocks
  without SR, and ramps ignored without RAMPS. That is why the same schedule runs through
  all six.
- **Added latency:**
  - +2 cycles for the event-driven base, against 28 for the earlier stateless core;
  - +3 for SR (rotate and select are hidden in the envelope path; the hold scan costs 3);
  - +2 for RAMPS (one more prepare stage and one more lane stage);
  - +5 for both, i.e. 35 cycles = 58 ns from command to DAC word.
- Model tests (`test_gen_model.py`, measured):
  - chirp phase against the closed form φ0 + f0 τ + (rate/2) τ² with f0 = f − rate/2:
    within the floor (≤ 1 LSB of 2^-32 turn), equal to the running sum of per-sample
    frequencies, and exact in integers when the rate has no fractional part;
  - 3000 random ramps land exactly;
  - placement at every offset and duration;
  - back-to-back pulses in one clock.
- Two RTL bugs were found by the check and fixed:
  - the ramp term arrived one clock late at pulse boundaries;
  - an unsigned concatenation made the half-scale shift logical.

### 9.4 Resources and timing

**One out-of-context run, with everything on (SR = 1, RAMPS = 1, carrier), measured.** Vivado
2024.1, xczu49dr-2, 599.04 MHz, niced, one thread, load about 75 on 64 cores:

| | LUT | FF | RAMB36 tiles | URAM | DSP | WNS | failing endpoints |
|---|---|---|---|---|---|---|---|
| post-synthesis | 21257 | 26047 | 76 | 0 | 59 | +0.190 ns | |
| post-route (+ phys_opt) | **20001** | **26570** | **76** | **0** | **59** | **+0.090 ns** | 0 of 42259 |

- Hold is met (+28 ps). The +100 ps target is **missed by 10 ps**. The worst paths:
  - `s11 → pp1`: Vivado pulled the quadrant-fold registers (`cosv`, `ca`) into the DSP
    input, so the fold's negation (3 CARRY8) now feeds the DSP A port directly. A
    `dont_touch` or `keep` on `cosv` and `ca` should restore the earlier +169 ps on this
    path.
  - The envelope rotate: the per-state rotate amount fans out to 512 select bits (one
    LUT, long route, +99 ps). Replicating the rotate amount per lane group would fix it.

  Neither fix has been run: one run only.
- **The envelope went to block RAM, not UltraRAM.** That is 64 RAMB36 tiles, against 16
  URAM intended. The bank template read on the write port ("invalid write mode" for
  UltraRAM). It is fixed in `cand_gen.sv` (no-change mode) and still bit-exact in xsim,
  but not implemented. The 76 tiles are 64 envelope, 8 carrier tables (16 RAMB18) and 4
  for the 256-bit pulse table. With the fix: about 12 RAMB36 and 16 URAM (estimate).
- **DSP 59 = 51 + 8.** The 8 are the ramp-end report: 6 for frate × tri(dur) and 2 for
  dur × (dur − 1). The ramps themselves use no DSP.

**Per option (baseline measured earlier, increments estimated from the code and by
difference from the one run; marked).**

| Build | DSP | LUT | FF | Envelope memory | Slack at 599.04 MHz | Latency (command to DAC word) |
|---|---|---|---|---|---|---|
| B baseline (4th run, stateless core) | 51 | 7.2 k | 8.4 k | 8 URAM | +169 ps (measured) | 28 (measured) |
| B, event-driven core, options off | 51 (est.) | ~7.5 k (est.) | ~9.5 k (est.) | 8 URAM | ~+170 ps (est.: nothing added on the old critical paths) | 30 (measured, xsim) |
| + sample resolution | 51 (est.) | ~11.5 k (est.: second state selects ~1.2 k, two rotators ~2 k, per-bank addresses ~0.2 k, hold scan ~0.6 k) | ~15 k (est.) | 16 URAM, both ports (est.) | ~+100 ps (est., the rotate path seen in the run) | 33 (measured, xsim) |
| + ramps (= everything on) | **59** | **20.0 k** | **26.6 k** | 64 RAMB36 in this run (16 URAM after the fix, est.) | **+90 ps** (measured) | 35 (measured, xsim) |
| ramps alone, by difference | +8 | ~+8.5 k | ~+11.5 k | | | +2 |

- **Where the ramp cost goes (estimate from the code):**
  - 48-bit lane phase: 5 adders × 48 bits × 16 lanes, about 4 k LUT;
  - 54-bit lane gain: 3 adders × 54 bits × 16 lanes, about 2.6 k LUT;
  - their pipeline registers, about 9 k FF;
  - the prepare pipeline, about 1 k LUT and 2 k FF.
- **A cheaper ramp build:**
  - bound the ramp duration to 2^16 samples, which gives a 49-bit gain accumulator;
  - drop the ramp-end report and leave it to the player, which already computes it
    (−8 DSP);
  - use a 32-bit fractional phase ramp if 2^-16 of a phase step per sample² is enough.
    That would be a model change, not proposed yet.
- **Baseband (BB = 1)** removes the carrier: 32 of the 51 DSPs and the 8 carrier-table
  tiles (estimate). The bit-exact run was in xsim only.

### 9.5 For the next generation (generic)

- Sample-resolution starts cost memory ports, not arithmetic. The envelope has to be
  readable at two addresses per bank per clock. On parts with fewer UltraRAMs per
  generator, an interpolated envelope (fewer samples per clock) makes this cheap again.
- The ramp lanes are wide adders, 48-bit phase and 54-bit gain, on every lane. At 24-32
  lanes per clock they grow linearly. Gain ramps could be narrowed by bounding the
  duration of a ramp (for example 2^16 samples gives a 49-bit accumulator).
- The ramp-end report duplicates a product the player already computes
  (`qick2-player-rtl.md`: frate × tri(dur)). One of the two should go. The player is the
  natural owner, because it adds q to the frame.

## 10. In-design timing: the first full build, and the fix

**The first full build** (`lab/box-firmware` image `2026-11-29_standard-sgb`, block
from c6c10fe1, i.e. the stateless core of §5 with EXTRA_LAT = 4) missed timing on the
generator clock: RFDAC0 WNS −0.165 ns over 1198 endpoints, against +3 ps without the block.
Classified from its routed checkpoint (`get_timing_paths`, every failing endpoint, measured):

| Endpoints | Where | Path | Worst |
|---|---|---|---|
| 509 | `axis_sg_b_v1_0` | | |
| 224 | | outsel delay register → LUT (rounding-constant select) → DSP C port of `pp1` | −0.163 |
| 89 | | `th` → carrier RAMB18 address (an inverter, `1023 − x`, then 1.3-1.4 ns of route; the address register was absorbed into the RAM) | −0.165 |
| 44 | | lane phase add into `th` (`pj3`, `phi_g`) | −0.161 |
| 60 | | lane offsets `pinc*j` (`p_pinc` → `pj1`, 5 levels) | −0.124 |
| 37 | | carrier RAMB18 output → fabric (`s0`, `c0`, `c10`, no logic, 1.2 ns route) | −0.160 |
| 23 | | `y` → `dout` (saturation and idle mux) | −0.112 |
| 6 | | envelope RAMB36 output → `ia1` | −0.100 |
| 26 | | smaller groups (≤ 6 endpoints each) | |
| 662 | stock `axis_signal_gen_v6_1/2/3` | `ctrl_i` phase and `pinc` registers → per-lane phase registers, 0-5 levels, 1.2-1.5 ns of route in a ~1.6 ns path | −0.165 |
| 27 | `axis_cdcsync_v1_0`, register slices | | |

- **The v6 paths are victims.** They are v6's known near-critical paths (+3 to +21 ps
  before, §1.6), now with longer routes. Nothing in them changed; the region got crowded.
- **Why 72 RAM tiles, not 10 + 8 URAM.** The drop-in kept v6's envelope memory: 32
  `bram_dp_xpm` (16 lanes × I, Q) of 4096 × 16 bits, dual clock, i.e. 64 RAMB36. With the
  16 carrier RAMB18 (8 tiles) that is 72 (measured: `report_utilization -cells`). The
  out-of-context runs of §5 were of `cand_gen.sv`, whose envelope is in UltraRAM; the
  drop-in had never been run out of context. In a design at 94 % block RAM, those 72
  tiles went where space was: the carrier tables of a few lanes landed 50 RAMB36 rows from
  the others (RAMB18 rows 8-17 against 72 and 114-118).

**What changed (this round):**
- Envelope in UltraRAM (`sg_b_top.sv`): one `xpm_memory_sdpram` of 4096 × 512 bits
  (8 URAM288), byte-write mask per lane. UltraRAM has one clock, so host writes cross from
  the PS clock through a 16-deep asynchronous FIFO (`hdl/fifo_dc_axi_xpm.sv`, distributed
  RAM); at about 6 aclk cycles per write it cannot fill. Read: two address registers, 3 URAM
  stages, one fabric register (ENV_LAT = 6). The register map, load protocol and memory
  layout are v6's; no driver change.
- Carrier tables: an address register at the RAM (no logic in front of it) and a fabric
  register after its output register: +2 lane stages (CA = TH + 12).
- The DSP rounding constant is registered (`rk1`, maps to the C register).
- Fold registers `cosv`/`sinv` kept in fabric (`dont_touch`), so the fold's negation no longer
  feeds the DSP A port (the §9.4 path).
- SR builds: the rotate amounts are held in one copy per lane (`keep`), not one copy for 512
  select bits (the other §9.4 path; SR is off in the drop-in, so not timed here).
- Latency: +2 clocks on every configuration. Command to first word (`gen_model.LATENCY`,
  checked by `check_rtl.py`): base 32, half 32, sr 35, ramps 34, full 37, bb 37. The
  drop-in is now 2 generator clocks (3.3 ns) later than v6 from wave push to DAC word
  (`AxisSgB.LAT_VS_V6`, `cfg['latency_vs_v6']`).

**Checks (measured):**
- `check_rtl.py`, six configurations: all bit-exact against `gen_model.py` (1043-1048
  words each, 53/53 ramp-end reports), latencies as above.
- `v6_vs_b/run_compare.py` (drop-in against v6, envelope loaded through s0_axis into the
  URAM): latency difference +2 cycles; the 169 pulse words within 2 LSB16 (COMPAT_HALF 1);
  the remaining differences are the idle last-value hold (§8, item 6). The script no longer
  uses `--override_timeunit`: with it the XPM asynchronous FIFO model never leaves reset
  (`wr_rst_busy` stays high) and the envelope reads as zero.
- Out of context, `axis_sg_b_v1` itself as built in the lab design (N 12, COMPAT_HALF 1,
  TIME_ZERO 1), 599.04 MHz, niced, one thread:

  | | LUT | FF | RAMB36 tiles | URAM | DSP | WNS | WHS |
  |---|---|---|---|---|---|---|---|
  | post-synthesis | 8429 | 11485 | 9 (18 RAMB18) | 8 | 51 | +0.476 | |
  | post-place phys_opt | | | | | | +0.307 | |
  | post-route (+ phys_opt) | **8175** | **11443** | **9** | **8** | **51** | **+0.117 ns** | +0.039 |

  The 9 tiles are 16 carrier RAMB18 and 2 for the wave FIFO. Worst paths: the lane-offset
  add (`zc_f` → `f1`, fan-out to four lanes, 2 levels) and the lane phase add into `th`
  (4 levels). Worst path from or to a RAM: URAM out +0.279, URAM in +0.266, RAMB18 out
  +0.316, RAMB18 address +0.598, into a DSP +0.252.

## 11. Parametric envelopes from the gain ramps

Dave: "for the parametric baseband pulses perhaps the same logic could be used to generate
parametric envelopes". Script: `slab/sim/qick2_generator/param_env.py` (`model`, `spectra`,
`rtl`).

### 11.1 Piecewise-linear envelopes with today's options (SR + RAMPS)

A pulse is a chain of pulse starts, one per segment, all with outsel 1 (carrier only:
x = round(32767 c, 17); on a baseband channel x = 1.0) and the same frequency and phase.
Segment k starts at knot t_k, lasts N_k = t_{k+1} − t_k samples, starts at gain g_k and has
grate = ceil((g_{k+1} − g_k) R / N_k) (`gen_model.ramp_rate_landing`). Its gain runs
monotonically from g_k and reaches g_{k+1} exactly at sample N_k, which is the next
segment's first sample, so the chain is continuous with no repeated or skipped value. A
last one-sample entry carries the end knot (0 for a pulse). No new hardware is needed.

**Checked (measured).** 19 chains, 161 starts, 350 clocks: flat-tops with linear edges (3
entries plus the end entry), Gaussian and cosine pulses of 96-384 samples with 2-16 uniform
or curvature-placed segments, a chain of 24 segments of 1-5 samples crossing clock
boundaries, negative and full-scale knots.
- Model (`param_env.py model`): `gen_model` output equals an independent closed form, one
  carrier computed from absolute time times the piecewise-linear integer gain, for the
  carrier and the baseband build. So the chain is gapless, phase-coherent across segments
  (the carrier is that of a single long pulse), and lands on all 161 knots exactly. The
  output is the same with a random and with an all-zero envelope memory: nothing is read.
- RTL (measured, xsim, 11.5): bit-exact for the `full` and `bb` builds with random envelope memory.

**Limits.**
- One start per clock: consecutive segment starts must fall in different clocks. A segment
  can be 1 sample long if it straddles a clock boundary, but on average a chain has at most
  one segment per clock (16 samples, 1.67 ns). A 10 ns pulse (96 samples) gets at most 6-7
  segments, 20 ns 13, 40 ns 25.
- Entries: N segments take N + 1 pulse starts (table entries, or player words); a
  flat-top takes 4. The pulse table holds 512.
- The ramp scales whatever x is: with outsel 0 it multiplies the table envelope too (a
  table pulse with a linear gain envelope on top, e.g. a stored DRAG shape whose amplitude
  ramps).
- The ramp is real: one gain on c I − s Q. A DRAG quadrature cannot be a second ramp today.
  With outsel 0 and a constant (I, Q) = (1, β') envelope word the ratio Q/I is fixed per
  pulse, not the derivative of I. A separate Q ramp needs the per-lane Q gain (the "DRAG
  option" of §4: +1 DSP per lane) plus its own accumulator (11.3).
- With RAMPS the generator also accepts a frequency ramp per segment; a chain with frate = 0
  in every segment keeps the phase of one pulse. A chain of chirp segments is coherent only
  if each segment's phase is the ramp-end phase of the previous one (toFrame).

### 11.2 How many segments (model, `param_env.py spectra`)

Envelope spectra (DAC rate 9.58464 GS/s, 2^18-point FFT) of the hardware's integer gain
sequence against the sampled shape rounded to 16 bits. "Error peak": the peak of the
spectrum of (PWL − ideal), relative to the pulse's spectral peak, worst over all
frequencies. Max error in full scale. Uniform knots; curvature-placed knots (density
∝ |f''|^½) are 2-3 dB better and halve the max error. Measured (model), rounded:

| Shape | N = 4 | 8 | 16 | 32 |
|---|---|---|---|---|
| Gaussian 4σ, error peak | −24 dBc | −36 (−38 curv) | −48 (−51) | −60 (−62) |
| Gaussian 4σ, max error | 0.093 FS | 0.032 (0.016) | 0.0088 (0.0043) | 0.0022 (0.0012) |
| cosine (Hann), error peak | −20 (knots on a line) | −32 (−33) | −44 (−46) | −56 (−58) |
| cosine, max error | 0.105 | 0.035 (0.026) | 0.0094 (0.0064) | 0.0024 (0.0017) |

The numbers do not depend on the pulse length (10, 20, 40 ns give the same within 0.2 dB):
the error falls as 1/N², 12 dB per doubling. What the length decides is the feasible N
(one start per clock): 10 ns allows about 6, so −30 to −36 dBc; 20 ns allows 13 (about
−45); 40 ns allows 25 (about −56).

Level of the envelope spectrum at 100 / 200 / 300 MHz from the carrier (dBc, ideal | PWL),
20 ns Gaussian: ideal −36.9 / −42.9 / −49.7; N = 8 uniform −35.3 / −42.9 / −54.9; N = 16
−36.4 / −42.8 / −49.7. At these offsets the ideal pulse's own spectrum dominates once N ≥ 8.
Far out, the PWL spectrum has a floor set by its corners (1/f² decay, the error-peak level
above) where the smooth shape keeps falling: 40 ns cosine at 300 MHz is −102 dBc ideal and
−81 dBc with N = 16.

Flat-top, plateau 200 ns, raised-cosine edges against N linear segments per edge (error
peak / max error, uniform knots; modelled):

| Edge | N = 1 | 4 | 8 | 16 |
|---|---|---|---|---|
| 100 ns | −28.5 dBc / 0.105 | −41.0 / 0.035 | −53.1 / 0.0095 | −65.1 / 0.0024 |
| 1 µs | −22.5 / 0.105 | −34.0 / 0.035 | −45.9 / 0.0095 | −57.9 / 0.0024 |

Above 2/edge the PWL sidelobes are within about ±3 dB of the raised cosine's for N ≥ 8.
For readout and flux edges of 100 ns to 1 µs, 8 segments per edge (about 1 % max error)
cost 9 entries per edge; a time-domain flux requirement of 10⁻³ needs about 24.

**Rule of thumb (modelled):** error peak ≈ −12 dB · log2(N) relative to the pulse's peak (Gaussian) and
2-3 dB worse for cosine shapes; N = 8 for about −36 dBc, N = 16 for −48 dBc.

### 11.3 Second-order ramp (piecewise-quadratic gain), estimated, not built

gain(n) = floor((g R + grate n + gacc tri(n)) / R): the gain path gets the same structure the
phase path already has for frequency ramps (Φ += K, K += 256 frate per clock; lane j adds
j·F + tri(j)·frate).
- **Cost per channel (estimate from the code):** per lane a tri(j)·gacc term (shift-adds,
  3 adders of 54 bits, as `ta`/`tb`/`ts`): about 2.6 k LUT and 2.6 k FF over 16 lanes; the
  per-clock K_g state and the start-value terms (tri(sub+1) gacc, sub·gacc) in the prepare
  pipeline, about 0.5 k LUT and 1 k FF. About 3.2 k LUT, 4 k FF, 0 DSP, 0 RAM. Latency
  +0 to +1 (the term fits the stages the phase's tri(j) term uses).
- **Timing risk:** low to moderate: the same 54-bit adds as the linear gain ramp, which
  met +90 ps in the everything-on out-of-context run (§9.4).
- **Exact landing:** pick gacc (the curvature), then grate = ceil(((g1 − g0) R −
  gacc tri(N)) / N). Then g0 R + grate N + gacc tri(N) lies in [g1 R, g1 R + N), so the gain
  at sample N is g1 for N ≤ R, as for the linear rule. Monotonicity within a segment is
  the compiler's job (the vertex of the parabola must lie outside the segment).
- **Quality (model, DRAG Gaussian 4σ, 20 ns, β = 0.5 ns, complex error):** quadratic I with
  linear Q against linear I with constant Q: N = 4 −42.6 against −22.7 dBc; N = 8 −57.1
  against −34.3; N = 16 −70.8 against −46.1 (max error 8.2 × 10⁻⁴ against 1.4 × 10⁻² FS).
  Quadratic segments gain about 20 dB at the same N, so 8 segments reach what 32 linear
  ones do.
- **DRAG quadrature as a ramp:** with I piecewise quadratic, Q = −β dI/dt is piecewise
  linear: a second, linear gain accumulator for Q (about 2.6 k LUT, 3 k FF) and a per-lane
  Q gain multiply (+16 DSP: 67 per channel, the §4 DRAG option). Q follows from I's
  coefficients: the per-sample difference of I is (grate + gacc n)/R, so Q starts at
  −β grate and ramps at −β gacc (R units). The compiler derives it, not the hardware.
- **Against raised-cosine edges from the sine table:** an exact (1 − cos)/2 edge needs a
  second table read per lane (both ports of today's RAMB18 are taken: +16 RAMB18 = 8 tiles),
  its Taylor correction and lane phase adds (about 2-3 k LUT), and a multiply of the edge
  value by the gain (+16 DSP), plus a per-segment phase increment 1/(2N) that the player
  must supply. Estimate: +16 DSP, +8 tiles, about 3 k LUT, against 0 DSP / 0 RAM / 3.2 k
  LUT for the quadratic ramp, which approximates a cosine edge to −57 dBc with 8 segments.
  The quadratic ramp is the better buy unless an edge must be an exact cosine.

### 11.4 What it saves and what it adds

- **Envelope memory.** A drop-in channel holds 4096 words (6.8 µs): 8 URAM, or 64 RAMB36 in
  v6's layout. Sixteen full-speed channels would need 128 URAM (the part has 80) or 1024
  RAMB36 (the part has 1080, and the lab design already uses 94 %). Pulses made of ramps
  need none. Channels that only play flat-tops, Gaussians, cosines and (with 11.3) DRAG can
  be built with no envelope memory (a build option: the core reads the memory, but the
  output does not depend on it for outsel 1), or with a small one for the few arbitrary
  shapes.
- **Uploads.** A Gaussian of 8 segments is 9 table entries of 32 bytes, against 96-384
  samples of 4 bytes per shape and per length; the table is written once per program.
- **Real-time parameters.** Each segment entry's duration, gain and gain rate are already
  fields that the player model allows to come from slots (§3, player model rule 9):
  - plateau length: the plateau entry's duration slot, exact;
  - amplitude: every entry's gain and gain rate scale with it. The player needs a
    multiply of both by one amplitude slot per start (2 DSP per player channel; 3 with
    gacc, estimate). The rounded products land within 1 LSB of the target, not exactly.
    Exact landing under any rate rounding needs a clamp in the generator: stop the ramp at
    the target g_{k+1} (one 16-bit compare and select per lane, about 0.3 k LUT, estimate),
    and then any rate rounded away from zero lands exactly.
  - edge time: the rates scale with 1/N, which the player cannot compute per clock. Either
    keep one chain per edge time in the table (a sweep steps a table index) or add a
    reciprocal table. With the clamp, a rate stepped linearly in a sweep still lands
    exactly.
- **Player word / table.** Per segment entry: duration, start gain, gain rate (and gacc for
  11.3; the 256-bit entry has 28 bits free and the 4 RAMB36 that hold 512 × 256 bits hold
  288, so a 32-bit gacc fits without more memory), plus a "chained" start mode (start at
  the previous entry's end sample) so a chain needs no per-segment time offsets, and the
  amplitude slot above. The generator needs nothing new for 11.1.

### 11.6 Segment order: linear, quadratic or cubic

Dave asked whether cubic splines (as in Sandia's Octet) have a significant advantage over
quadratic. Script `param_order.py` (model; the hardware numbers are estimates).

**The recurrence, any order p.** Per segment the gain is a degree-p polynomial in the
sample index, played by forward differences, additions only: v += d1; d1 += d2; d2 += d3,
in integers of 2^-F gain LSB. Landing rule (generalises §9.1): round d2..dp, then
d1 = ceil((g1 2^F − v0 − Σ_{m≥2} d_m C(N, m)) / N); v(N) lies in [g1 2^F, g1 2^F + N), so
the segment ends exactly on g1 for N ≤ 2^F.

**Integer check (measured, model):** with F = 16 / 32 / 46 for p = 1 / 2 / 3, segments
of 6 to 2^16 samples: all 54 knots land exactly, and the integer sequence stays within
1.24 LSB16 of the float polynomial (1 for the floor, 0.24 knot rounding). With F = 42 the
cubic is 2.7 LSB16 off at 2^16 samples, with F = 38 15 LSB16: the fractional bits needed are
about m log2 N − log2 m! + 1 for the term of order m.

**(a) Segments needed** (uniform / optimised knots; optimised: density |f^(p+1)|^(1/(p+1));
max error in 14-bit LSB = 4 LSB16; error peak as in 11.2). The counts do not depend on the
pulse length, only on the shape, so one row covers 10, 20 and 40 ns. What the length sets
is the most segments one start per clock allows: 6-7 at 10 ns, 13 at 20 ns, 25 at 40 ns.
Measured (model):

| Shape | Order | ≤ 1 LSB14 | ≤ 4 LSB14 | ≤ −40 dBc | ≤ −60 dBc | ≤ −80 dBc |
|---|---|---|---|---|---|---|
| Gaussian 4σ | 1 | > 90 | 51-94 | 10-11 | 28-33 | 69-102 |
| | 2 | 16-20 | 10-12 | 3-4 | 7 | 14-16 |
| | 3 | 11-12 | 8 | 4 | 6 | 10 |
| cosine (Hann) | 1 | > 90 | 64-94 | 12-13 | 35-42 | 78-109 |
| | 2 | 19-23 | 12-14 | 4 | 8-9 | 16-18 |
| | 3 | 11-12 | 8 | 2 | 6 | 10-11 |
| DRAG (I Gaussian, Q = −β dI/dt, β = 0.5 ns), complex | 1 | never (≤ 120) | never | 10-15 | 30-58 (> 120 at 10 ns) | never |
| | 2 | 24-93 | 12-31 | 4-5 | 7-12 | 18-40 |
| | 3 | 11-15 | 8-9 | 4 | 6-7 | 10-12 |
| flat-top edge, raised cosine, 10-100 ns (per edge) | 1 | 58-95 | 29-47 | 3-5 | 6-15 | 18-48 |
| | 2 | 9-11 | 6-7 | 2 | 2-4 | 4-8 |
| | 3 | 6 | 4 | 1 | 1-3 | 3-5 |

- Quadratic against linear: about 4-6 times fewer segments for −60 to −80 dBc, and the only
  way to reach a 1-LSB14 envelope at all within the segment budget.
- Cubic against quadratic: 1.3-1.8 times fewer for the same target (−80 dBc: 10 against
  14-18; 1 LSB14: 11-12 against 16-23); for DRAG at 10 ns, 12 against 40 for −80 dBc.
- Within the budget of one start per clock: at 10 ns (6-7 segments) both orders 2 and 3 reach
  about −60 dBc, linear about −36. At 20 ns (13) −80 dBc needs cubic (10); quadratic needs
  14-16. At 40 ns (25) both reach −80 dBc and 1 LSB14.

**Slow ramps** (raised-cosine 0 → full scale, max error ≤ 1 LSB14, and ≤ ¼ LSB14 in
brackets): order 1 72 (144) segments, order 2 11 (16), order 3 6 (8), independent of the
ramp time. Long ramps hit the segment-length cap instead: 2^F for landing, and the mid-
segment rounding term C(N, m)/2^F. With today's F = 16, linear segments are ≤ 2^16 samples
(6.8 µs), so 1 ms needs 147 segments whatever the order. Segments of 2^20 samples need
F ≥ 20 (linear), 40 (quadratic), 58 (cubic). For ramps of 10 µs and longer a cheaper way
is to evaluate the polynomial once per clock (16 samples) and hold or linearly fill across
lanes: at 10 µs a full-scale ramp moves 0.7 LSB14 per clock. This is what Octet does: its
splines update parameters at 409.6 MHz, not per DAC sample.

**(b) Smoothness of the DRAG quadrature** (Q = −β dI/dt is one order lower):
- order 1: Q piecewise constant, a step at every knot. It never reaches 4 LSB14 within 120
  segments.
- order 2: Q piecewise linear. It is continuous only if I is C1 (a quadratic spline with
  matched slopes); the C0 parabolas used above leave small steps in Q. Hence its spread at
  10 ns (93 segments for 1 LSB14).
- order 3 (Hermite, C1): Q piecewise quadratic and continuous; with a C2 (natural) cubic
  spline Q is also C1.

The quadrature needs the per-lane Q gain (+16 DSP) and an accumulator of order p − 1 whose
coefficients the compiler derives from I's (11.3).

**(c) Hardware per channel, 16 lanes (estimates from the code's structure, not built).**
Lane j needs v + j d1 + C(j,2) d2 + C(j,3) d3 from the lane-0 state of its clock. These are
constant multiplies by shift-adds (C(j,2) ≤ 105, C(j,3) ≤ 455: up to 3 and 4 adders),
then the sum of the terms. The per-clock state update (v += 16 d1 + 120 d2 + 560 d3, ...) and
the sub-sample start terms are per channel, not per lane.

| | Order 1 (built) | Order 2 | Order 3 |
|---|---|---|---|
| F (exact landing, N ≤ 2^16, ≤ 1 LSB16 mid-segment) | 16 | 32 | 46 |
| Accumulator width | 34 (54 in today's RTL, for N < 2^21) | 50 | 64 |
| Adders per lane | 4 | 7 | 12 |
| LUT, 16 lanes (adders × width × 16) | ~2.2 k | ~5.6 k | ~12.3 k |
| FF (one register per adder level, plus state) | ~2.5 k | ~6 k | ~13 k |
| Per-channel state and start terms | ~0.3 k LUT | ~0.6 k | ~1 k |
| Pipelining at 599.04 MHz | as today (54-bit adds met +90 ps OOC) | one more adder level | 64-bit adds split into two 32-bit stages |
| Added latency against today's ramps | 0 | +1 | +2 |
| DSP | 0 | 0 | 0 |

Against the channel (drop-in 8.2 k LUT measured; everything-on 20 k measured), quadratic
adds about 3.5 k LUT over linear and cubic about 10 k. The cubic costs more than the rest of
the drop-in channel.

**(d) Pulse-table bits per segment** (start gain 16, then each difference 1 + 16 + F bits,
duration 16):

| Order | Bits | Fits the 256-bit entry with the carrier fields (pinc 32, phase 32, dc 16, flags ~8)? |
|---|---|---|
| 1 | 16 + 33 + 16 = 65 (today: gain 16, grate 32, dur 21) | yes |
| 2 | 16 + 49 + 49 + 16 = 130 | yes (218 bits) |
| 3 | 16 + 63 + 63 + 63 + 16 = 221 | no: 309 bits, a 320-bit entry (5 RAMB36 for 512 entries instead of 4) or two entries per segment |

*Correction (found while building order 2, 11.7):* the "218 bits" left out the frequency
ramp (48) and the envelope word (16). The entry has 39 free bits, not 88, so a 49 + 49-bit
order-2 segment does not fit. The order-2 build keeps today's 32-bit grate as the first
difference and stores d2 as a 28-bit mantissa-and-exponent word in the free bits. Landing
stays exact for N ≤ 2^16, because the landing rule only needs a d1 step of 2^-16 LSB, and
the entry needs no extra memory. See 11.7.

Octet's word is 4 × 40-bit coefficients plus a 40-bit duration (200 bits in a 256-bit
packet), updated per clock, with no stated landing rule. 40-bit cubic coefficients would
be enough per clock; per sample over 2^16 samples they would be off by thousands of LSB.

**(e) How the compiler gets exact integers, and why the emulator stays bit-exact.**
1. Fit the segment polynomial in s = n/N (any method: knots, Hermite slopes, spline).
2. Convert it to forward differences at n = 0 in exact rationals:
   d_m = Σ_k (a_k / N^k) m! S(k, m), with S the Stirling numbers of the second kind.
3. Scale by 2^F; round d_m for m ≥ 2 to integers; set d1 by the landing rule (integer
   ceiling division). The start value is g0 2^F with g0 the rounded knot.
4. The generator and the emulator run the same integer recurrences (additions only), so the
   emulator is bit-exact by construction, as for the linear ramp today.

The end value is exact for N ≤ 2^F. The deviation from the float polynomial is at most
1 LSB16 (floor) + ½ (knot) + Σ_m ½ C(N, m) / 2^F.

**Recommendation.** Make the order a build parameter of the gain path (ORDER = 1, 2, 3),
with **2 as the default**:
- Quadratic is where most of the gain is: 4-6 times fewer segments than linear. It makes
  −60 dBc possible at 10 ns, and −80 dBc and 1 LSB14 at 40 ns. It costs about 3.5 k LUT,
  no DSP, +1 cycle, and fits today's 256-bit entry.
- Cubic is a further 1.3-1.8 times. It matters where segments are scarce and the target is
  high: −80 dBc on 20 ns pulses, DRAG at 10 ns, a continuous DRAG quadrature. It costs
  about 10 k LUT more than linear (more than the rest of the channel), 64-bit adders split
  over two stages, +2 cycles, and a wider table entry. As a build option on the few
  channels that drive short DRAG pulses it is affordable. On sixteen channels it is about
  160 k LUT, 38 % of the part.
- Slow ramps (≥ 10 µs) should not use per-sample high-order lanes. Evaluate per clock and
  fill the lanes linearly (Octet's choice), or use the linear lanes with a wider F.

### 11.5 RTL check

`param_env.py rtl WORK` (xsim, `cand_gen.sv` with the 2026-11-30 core, SR = 1, RAMPS = 1,
envelope memory filled with random words, the 19 chains of 11.1). Measured: `full` 403/403
output words equal the model run with an all-zero envelope (283 non-zero), latency 37;
`bb` (BB = 1) 403/403 (283 non-zero), latency 37. So the RTL plays the chains bit-exactly
and reads nothing from the envelope memory for outsel 1. (In `bb` the carrier is constant,
so the time-offset search matches at every offset.)

### 11.7 Order 2 built (build parameter GORD, default 2)

Dave approved order 2 as the default ("quadratic sounds fine"); order 1 stays selectable,
order 3 is not built.

**Definition.** `cand_gen_core` parameter `GORD` = 1 or 2 (default 2), in effect only with
RAMPS (with RAMPS = 0, as in the `axis_sg_b_v1` drop-in, the order-1 code is built).
- gain(n) = sat16(v >> 32), v = (g 2^32 + grate 2^16 n + d2 tri(n)) mod 2^56, signed.
- F = 32 fractional bits; the accumulator is 56 bits and wraps.
- d1 is today's 32-bit `grate` (2^-16 LSB per sample), so an order-1 entry (gacc = 0)
  plays the same on an order-2 build while |grate n| < 2^38. Beyond that it may wrap
  instead of saturating.
- d2 = gm 2^ge comes from a 28-bit `gacc` field: gm is a 23-bit signed mantissa, ge a
  5-bit exponent, so |d2| < 2^53 in units of 2^-32 LSB per sample².
- **Pulse-table word:** `gacc` in bits [250:228] (gm) and [255:251] (ge), the bits that
  were free. An order-2 segment uses 97 bits (gain 16, grate 32, gacc 28, dur 21). The
  entry stays 256 bits with 11 free ([127:117]) and needs no extra memory. (The 130 bits of
  11.6 assumed 49-bit d1 and d2; see the correction there.)
- **Hardware, the same structure as the phase:**
  - per clock: V += KG, KG += 256 d2, D1 += 16 d2;
  - lane j: V + j D1 + tri(j) d2, by shift-adds;
  - start clock (n = −sub): V = g 2^32 − sub grate 2^16 + tri(sub+1) d2, D1 = grate 2^16 −
    sub d2, KG = 16 D1 + 120 d2, computed in the existing 7 prepare stages.
  - The lane gain takes one more add (ready at lane stage TH+1 instead of TH). That stage
    had slack before the gain multiply at CA+3, so **latency is unchanged** (measured,
    xsim: base/half 32, sr 35, ramps 34, full/bb 37, for both orders).

**Compiler** (`qick_lib/qick/drivers/gain_segments.py`):
- `poly_segment`: polynomial y(s) on [0, 1] → knot values g0, g1 (rounded) and the second
  difference d2 = 2 a2 / N² · 2^32.
- `encode_gacc`: d2 rounded to the 23-bit mantissa with the smallest exponent that fits.
- `landing_grate`: grate = ceil(((g1 − g0) 2^32 − d2q tri(N)) / (N 2^16)), with d2q the
  rounded d2. Then v(N) ∈ [g1 2^32, g1 2^32 + 2^16 N), so the gain at sample N is g1 for
  N ≤ 2^16.
- `play`: forward differences (v += D1, D1 += d2, wrap, saturate), the hardware's own
  arithmetic.
- `table_word`: packs the 256-bit word.
- `envelope_chain`: Gaussian / cosine / flat-top edge (or any f) → a chain within a
  segment budget (default one start per clock, ≥ 16 samples per segment), or the fewest
  segments meeting a max-error target. Returns the entries and an error report.

Chain errors from `envelope_chain` (model, uniform knots, against the 16-bit-rounded ideal,
segments = samples/16):

| Pulse | Order 1 | Order 2 |
|---|---|---|
| Gaussian 10 ns, 6 seg | 432 LSB14, −31 dBc | 28 LSB14, −56 dBc |
| Gaussian 20 ns, 12 seg | 125 LSB14, −43 dBc | 3.9 LSB14, −74 dBc |
| Gaussian 40 ns, 24 seg | 33 LSB14, −55 dBc | 0.74 LSB14, −90 dBc |
| raised-cosine edge 20 ns, 12 seg | 35 LSB14, −50 dBc | 0.81 LSB14, −87 dBc |

**Checks.**
- **RTL bit-exactness** (measured, xsim, `check_rtl.py`, 1300-clock schedule): all nine
  builds bit-exact to `gen_model`:
  - base, sr, half (no ramps);
  - ramps, full, bb with GORD = 2;
  - ramps1, full1, bb1 with GORD = 1;
  - each with 1343-1348 output words and 42 ramp-end reports, latency as above.
- **What the schedule covers:**
  - Random ramp entries carry a random `gacc` with any exponent, so wrap and saturation
    are exercised.
  - A new `quad` section plays seven order-2 chains (Gaussian, cosine and flat-top edges,
    96-384 samples, on outsel 1 and 0, uniform and optimised knots), plus 12 single
    segments with random curvature.
  - Order-2 landing (bb): 63/63 knots exact. Order-1 landing: 10/10.
- **Order 1 unchanged** (measured): the new RTL with GORD = 1 and today's RTL (`297efde6`)
  give byte-identical output on the same schedule (ramps, full, bb: 1380 words each).
  Synthesis is not netlist-identical: core −38 LUT, +316 FF, −60 SRL, same DSP. That is
  packing; the function is identical.
- **Off-board tests** (measured, pytest, `test_gain_segments.py`, 7 tests):
  - `play` equals the model's closed form for 400 random field sets, with wrap and
    saturation;
  - landing is exact for 300+ random segments up to N = 2^16 with random curvature;
  - the `gacc` encoding and the table layout check out;
  - chains equal the model;
  - the error budget is met.
- **Mutants** (measured, `mut_gord.py`): 54 one-line mutants of the new logic, covering
  the d2 decode, every prepare term, the state update, the lane selects and adds,
  saturation, accumulator width, gain stage and table field.
  - 51 killed:
    - 48 in the bb build;
    - `zc_d2_new` and `zc_gr_new` in the SR = 0 build, the only one that uses those lines;
    - `lane_grx_sign` in the order-1 build. In order 2 the slope word is already 56
      bits, so the sign extension exists only for order 1.
  - 3 equivalent, each shown by exhaustive search:
    - `tdd_bit7`: tri(sub+1) ≤ 120 for every sub, so bit 7 is never set;
    - `lane_sat_hi`, `lane_sat_lo`: all 2^24 values of the 24-bit `gsh` give the same
      16-bit gain.

**Out of context** (measured; `cand_gen` SR = 1, RAMPS = 1, carrier; xczu49dr-2,
599.04 MHz, one thread, niced):

| Core (`cand_gen_core`) | LUT | FF | DSP | Latency |
|---|---|---|---|---|
| today, order 1 (synth) | 21148 | 25504 | 59 | 34 / 37 |
| new, GORD = 1 (synth) | 21110 | 25820 | 59 | same |
| new, GORD = 2 (synth) | 24582 | 31502 | 59 | same |
| new, GORD = 2 (routed) | 23768 | 31487 | 59 | same |
| order 2 − order 1 (synth) | **+3472** (estimate +3.5 k) | **+5682** (estimate about +3.5 k) | 0 (estimate 0) | **0** (estimate +1) |

- Routed: design WNS −0.031 ns, WHS +0.023 ns. All 30 worst setup paths are in the bench
  wrapper's 16-bank envelope (`cand_gen.sv`, block RAM read straight into an SRL through a
  LUT, no output register). Today's order-1 build already fails there after synthesis
  (−0.037 ns). No core path is among them, so the core's setup slack is at least
  +0.014 ns.
- The drop-in's URAM envelope has its output registers (§10), so this wrapper path is not
  in the image.
- No checkpoint was kept, so the core's exact worst path is not known.

**DRAG quadrature with order 2 (not built).** I is piecewise quadratic, so Q = −β dI/dt is
piecewise linear. It would need:
1. **Slope-matched segments (compiler only).** The midpoint parabolas above are only
   C0: Q steps at every knot. A C1 quadratic spline fixes each segment's start slope to
   the previous one's end slope; the start value is fixed by continuity, which leaves the
   end value free. That needs knot placement for accuracy, but no hardware.
2. **A second, linear gain path for Q.** An order-1 accumulator with its own start value
   and slope, like today's linear lane gain: about 2.2 k LUT and 2.5 k FF (estimate),
   plus 48 table bits.
   - Only 11 bits are free, so the entry would grow to 288 bits. Four RAMB36 at 72 bits
     wide already hold 288 bits, so no extra memory; the alternative is a second entry
     per segment.
   - The generated gI and gQ can drive the existing product DSPs' I and Q inputs in place
     of the envelope words (a 2:1 mux per lane), with the final gain multiply set to
     unity. That needs 0 extra DSP, against +16 for a separate Q gain multiply
     (estimate).
   - Q's start and slope follow from I's grate and d2, so the compiler derives them, not
     the hardware.

## 12. Streaming modulation input (build parameter MOD)

Requested for a future lock block (PDH-style laser or cavity lock, A30 in `slab/IDEAS.md`
on main). The lock nudges one tone continuously, independent of the pulse table; the first
user is a frequency offset driving an acousto-optic modulator.

**Port definition** (`cand_gen_core` and `cand_gen.sv`; parameter `MOD`, default 0). All
inputs are on the core clock `clk` (the DAC fabric clock, 599.04 MHz on the ZCU216 lab
design), sampled every clock, with no valid or handshake (hold a value to keep it):

| Port | Width | Units | Effect |
|---|---|---|---|
| `mod_freq` | 32, signed | pinc units: fs / 2^32 per sample = 2.2316 Hz at fs = 9.58464 GS/s | integrated per sample into the carrier phase (phase-continuous) |
| `mod_phase` | 32, signed | 2^-32 turn (as the pulse `phase` field) | added to the carrier phase |
| `mod_amp` | 16, signed | gain LSB (full gain 32767) | gain = sat16(gain + mod_amp): clips, does not wrap |

- **Semantics** (`gen_model.py`, MOD). For the output word that an input value reaches,
  lane j:
  - phase = pulse phase + A + j·mod_freq + mod_phase (mod 2^32), where A = 16 × the sum
    of mod_freq over all earlier clocks;
  - gain = sat16(pulse gain, ramp included, + mod_amp).
- The offsets apply after the pulse-table values, before the carrier table and the gain
  multiply.
- A is a free-running 32-bit accumulator with no reset, so a held offset is a frequency
  shift and a step is phase-continuous. It wraps once per turn, like any phase.
- Idle samples (no pulse) are not modulated; a held last sample keeps its value.
- On a baseband build only mod_amp acts.
- `axis_sg_b_v1` ties the inputs to zero; exposing them on the drop-in is the top's job.
- **Latency** (measured, xsim): from a value at the `mod_*` inputs to the DAC word it
  affects, **26 clocks** on the drop-in configuration (SR = 0, RAMPS = 0). Add 1 with
  RAMPS and 3 with SR or BB: 30 with everything on. Today's lab image uses the drop-in, so
  26 there (43.4 ns). All three offsets share the same latency. The pulse latency is
  unchanged with MOD = 1.
- **How it is built:**
  - per clock, one accumulator (A += 16 mod_freq);
  - per lane group, (A + mod_phase) and the offsets;
  - per lane, j·mod_freq by shift-adds and one add, added where the lane phase was only a
    register (ph2);
  - the amplitude is a 17-bit add with saturation in the gain delay chain.
  No stage is added to the pulse pipeline.
- **Cost when on (estimate from the code):** about 2.8 k LUT and 4.0 k FF per channel,
  0 DSP, 0 RAM. The OOC route is below.
- **Off (MOD = 0):** no logic. Output is byte-identical (measured, below).

**Checks** (measured, xsim, `check_rtl.py`, 1500-clock schedule; model tests in
`test_gen_model.py`):
- **Input tied to zero:** MOD = 1 builds (full, base) give output byte-identical to the
  MOD = 0 builds.
- **Random input:** MOD = 1 on base, half, full and bb with a random stream, bit-exact to
  the model on every word (1543-1548). The stream has frequency offsets up to ±2^31, any
  phase, gain offsets including ±full scale (clipping), a new value every clock in dense
  stretches, held values elsewhere.
- **Frequency step:** a CW tone with a single step of mod_freq at input cycle n first
  changes output word n + 26 (drop-in) or n + 30 (everything on). A model run without the
  step agrees up to the word before. Across the step the carrier's sample-to-sample phase
  advance is pinc before and pinc + step after, with no other value, so the phase is
  continuous.
- **Saturation (bb):** gain 20000 + mod_amp 9000 gives 29000; + 32767 gives 32767 on every
  lane (clipped, not wrapped). The model test also covers −30000 − 32768 → −32768.

**OOC route** (measured, `cand_gen` SR=1 RAMPS=1 GORD=2 MOD=1 on xczu49dr-2, 1.669 ns):

| Core (`cand_gen_core`) | LUT | FF | DSP | RAMB |
|---|---|---|---|---|
| MOD = 0, routed | 23 768 | 31 487 | 59 | as before |
| MOD = 1, synthesis | 26 571 | 33 004 | 59 | same |
| MOD = 1, routed | 25 600 | 33 109 | 59 | same |
| MOD cost (routed) | +1 832 | +1 622 | 0 | 0 |

The cost is below the estimate (2.8 k LUT, 4.0 k FF): SRLs absorb most of the delay lines.
Routed WNS was −0.070 ns. The worst path is the bench wrapper's envelope BRAM, as without
MOD. The worst core path (−0.068 ns) was new: Vivado packed the shared mod_amp delay line
into an SRL, and its slow output drove the 17-bit add and the clip in all 16 lanes in one
clock. Fix: a per-lane register on the offset, the add in one stage and the clip in the
next (gd[GT+3]). The amplitude latency is unchanged, because the offset is taken one stage
earlier from the delay line. Re-checked bit-exact (fullz, basez, basem, fullm, bbm, halfm).

**Re-route after the fix** (measured):
- Core: 25 664 LUT, 33 542 FF, 59 DSP.
- WNS −0.150 ns. Every path below −0.011 ns is in the bench wrapper: its envelope BRAM into
  an SRL, and the core's second-port envelope address fanning out to the wrapper's 16 banks.
- The amplitude path no longer appears.
- Worst path with both ends in the core: −0.003 ns, the frequency-ramp prepare register into
  c_k (RAMPS logic, unchanged by MOD; +0.014 ns or better in the MOD = 0 route). Then the
  modulation phase path at +0.001 ns.
- So MOD is about at timing closure in the core, with no margin. If the in-design build
  misses here, the next step is one more register before c_k (prepare stage 7).

## 13. Envelope memory type (parameter ENV_MEM)

`axis_sg_b_v1`'s envelope memory is now its own module, `sg_b_envmem.sv`, with the
parameter `ENV_MEM` on `sg_b_top`:
- `"auto"` (default) chooses by depth, following the configurator's rule:
  - N ≤ 6 (≤ 64 words): LUT RAM;
  - N = 7-9 (128-512 words): block RAM;
  - N ≥ 10 (≥ 1024 words): UltraRAM.
- `"ultra"`, `"block"` or `"distributed"` force a type.
- The default build (N = 12) is unchanged: UltraRAM.

Width is 512 bits (16 samples {Q16, I16}), with byte-wide writes (4 byte enables per
lane). The read latency is the same for every type: 2 address registers, XPM
READ_LATENCY_B 3, 1 fabric register, so 6 clocks from address to data. The core's ENV_LAT
(6) and the player offsets do not change with the type.

**Checks** (measured, xsim, `slab/sim/qick2_generator/tb_envmem.sv`): rounds of random
byte-enable writes (one lane, all lanes, random bytes), each followed by a read of every
word against a reference array, then an exact-latency test (word k−1 after 5 clock edges,
word k after 6). All seven runs give 0 mismatches and latency exactly 6:

| Build | Reads checked |
|---|---|
| N = 6 distributed | 384 |
| N = 9 block | 3072 |
| N = 12 ultra | 24576 |
| N = 4 auto | 96 |
| N = 8 auto | 1536 |
| N = 11 auto | 12288 |
| N = 12 block | 24576 |

**Estimated resources** for a 512-bit word, by depth:

| Depth | Type | Resources |
|---|---|---|
| ≤ 64 words | LUT RAM | about 512/7 × ⌈depth/64⌉ ≈ 74 LUTRAM slices (RAM64M8: 7 bits × 64 per 8 LUTs, about 590 LUTs at 64 words) |
| 512 words | block RAM | 512/72 = 8 RAMB36 (7.1, rounded up; at 128-512 deep each RAMB36 is 512 × 72) |
| 1024-4096 words | UltraRAM | 8 URAM (4096 × 72 each) |

**Out of context, routed** (measured, `sg_b_envmem` alone, xczu49dr-2, 1.669 ns):

| Type | Depth | Resources | WNS | WHS |
|---|---|---|---|---|
| LUT RAM | 64 words | 1 562 LUT (1 280 as LUTRAM), 1 036 FF | +0.096 ns | +0.045 ns |
| block RAM | 512 words | 8 RAMB36, 120 LUT, 1 042 FF | +0.641 ns | +0.043 ns |
| UltraRAM | 4096 words | 8 URAM, 0 LUT, 1 048 FF | +0.240 ns | +0.043 ns |

Every read path meets 599.04 MHz. LUT RAM costs about 2.6 times the estimate (byte writes
of a 512-bit word map to narrow RAM32M16/RAM64M8 columns). The FFs in every type are the
address and output registers that keep the latency at 6.

## 14. Multi-tone readout generation: design study (not built)

**The problem.** The step-1 in-design build measured one tone (player + generator) at about
16.6 k LUT. BF1 at full scale, 3 chips × (1 drive + 6 readout tones) = 21 tones, would need
about 465 k LUT, 109 % of the device. Readout tones are flat-top pulses at fixed
frequencies that start and stop together.

**Two ways to build one block that sums N tones (N = 6-8) on one DAC from one player and
one command stream.** Both use:
- per-tone frequency, phase and gain held in tone registers;
- a per-pulse tone mask;
- one shared envelope and shared timing.

*A. Full rate, real output* (as the drive generator: 16 lanes at 599.04 MHz,
9.58 GS/s, no DAC interpolation):
- **Phase, per tone:** stateless, like candidate B: phase_k(n) = f_k t + φ_k, so every
  tone is coherent with absolute time and the readout's demodulation phase is stable.
  Per tone, one lane-0 accumulator (Φ_k += 16 f_k) and j·f_k by shift-adds per lane; no
  multiplier.
- **Carrier, per tone and lane:** cos only (real DAC), so one table port. Two tones share
  each lane's RAMB18 (both ports): 8 RAMB18 = 4 tiles per tone. The Taylor correction is
  in LUTs, as today.
- **Gain and sum:** a_k·cos_k in one DSP per tone and lane, summed in the DSP cascade
  (PCOUT → PCIN, no LUT). Then one envelope multiply per lane (shared).
- **Envelope:** the order-2 gain ramp (§11.7) makes the flat-top edges with no envelope
  memory, or use a small LUT-RAM envelope (§13).
- **Per added tone (estimate):** about 2.5 k LUT (1.5 k without the Taylor correction,
  at a cost in spur level), about 3 k FF, 16 DSP, 4 BRAM tiles, 0 URAM.
- **N = 6 block (estimate):** one player (about 8.4 k LUT: 16.6 k minus the 8.2 k drop-in
  generator), shared envelope and control (about 3 k), and 6 tones × 2.5 k: about 26 k LUT,
  112 DSP (7 per lane), 24 tiles.

*B. Interpolated complex baseband with the DAC's NCO* (the stock approach, below). The
block makes P complex samples per clock: P = 2 for 1.198 GS/s with the RF-DAC
interpolating ×8, or P = 4 for ×4. The tile's mixer moves the band to the readout
frequency.
- **Per tone and complex lane:** a phase add, cos and sin from one RAMB18 (both ports),
  Taylor correction, and complex gain a_k (c + j s) in 2 DSP. The sum is in the cascade.
- **Per added tone (estimate):** P = 2: about 0.35 k LUT, 0.6 k FF, 4 DSP, 1 tile.
  P = 4: about 0.7 k LUT, 8 DSP, 2 tiles.
- **N = 8, P = 2 (estimate):** about 8.4 k (player) + 3 k (control, envelope ramp on 2
  complex lanes, 4 DSP) + 2.8 k = about 14 k LUT, 36 DSP, 8 tiles. That is less than one
  of today's single-tone channels.
- **Bandwidth:** about ±480 MHz around the NCO at ×8 (±0.4 × 1.198 GS/s after the
  interpolation filters). Enough for a readout band of resonators within a few hundred MHz.

**What each tone loses against a full generator, in both forms:**
- start, stop and length are shared (one command starts all tones in the mask);
- the envelope is shared: same edge shape and length, a per-tone gain only;
- frequency, phase and gain are tone registers, changed by a command (N register writes)
  between pulses, not per pulse;
- no per-tone ramps or chirps;
- outsel is product only;
- the amplitude headroom is shared: the gains must satisfy Σ|a_k| ≤ full scale to avoid
  clipping (worst-case alignment), so per tone about 1/N of full scale, or accept a
  saturating sum;
- in B the tones are confined to the NCO band.

**Latency relative to the single-tone generator (estimate):**
- A: the carrier stages are the same. The systolic DSP cascade adds N−1 clocks (+5 for 6
  tones); a fabric adder tree instead adds ⌈log2 N⌉ = 3 clocks for about 1.6 k LUT. The
  envelope multiply takes the place of the gain multiply. About +3 to +7 clocks.
- B: shorter fabric pipeline (2 lanes), but the RF-DAC interpolation filters and mixer
  add tile latency: tens of ns, set by the tile configuration. It has to be measured
  once; the readout trigger offset is calibrated anyway.

**The stock mixmux approach** (`axis_sg_mixmux8_v1` / `sg_mux8.v`, on RFDAC2 in the lab
design):
- 8 tones with fixed PINC/POFF/GAIN AXI registers and a per-pulse 8-bit mask;
- N_DDS = 2 complex samples per clock into the DAC's interpolation and NCO;
- 16 DDS-compiler instances, the sum in fabric adders;
- square pulses only (no envelope edges);
- phase handled by `phase_ctrl`.

B is that architecture with three changes: the candidate-B carrier (bit-exact model,
stateless phase, Taylor-corrected table instead of DDS-compiler IPs), shaped edges from the
gain ramp, and the player's command stream instead of AXI registers for per-pulse use. (I
did not open a checkpoint for the measured mixmux8 resources; it is the natural
reference, and the step-1 build's hierarchical report would give it.)

**BF1 at full scale with these blocks (estimate):** per chip, one drive (16.6 k measured)
plus one 6-tone readout block.
- A: 16.6 + 26 = 43 k per chip, 129 k for 3 chips (30 % of the device), DSP 3 × (51 +
  112) = 489.
- B: 16.6 + about 13 k = 30 k per chip, 89 k for 3 chips (21 %), DSP 3 × (51 + 28) = 237.
- Against 465 k (109 %) with one full generator per tone.

**Proposal:** build B first. It matches how readout is used: fixed tones in a band,
common timing, flat tops with smooth edges. It is about 8 times cheaper per tone than A,
uses the stock design's proven DAC-tile configuration, and keeps the candidate-B
numerics, so the emulator stays bit-exact. A is the fallback if readout tones must sit
outside one NCO band. Not built; waiting for the decision.

## 15. Multi-tone readout generator, alternative A (built)

**Decision (lab head, through the coordinator):** build A (full rate, real output), not B.
On BF1 each chip's one DAC channel carries the drive tone (2.2-4.2 GHz) and the readout
tones (6.5-7.05 GHz) together. B needs the RF-DAC's interpolator and NCO for the whole
channel, so the full-rate drive tone could not share that DAC. Each RF-DAC on the ZCU216
has one datapath (interpolator, mixer); there is no adder after it. B stays written up in
§14 as the cheaper option for a setup with a dedicated readout DAC.

**Files**
- `firmware/ip/qick2_mtone_v1/src/mt_core.sv`: the datapath (generator clock).
- `firmware/ip/qick2_mtone_v1/src/axis_mt_v1.sv`: AXI-Lite registers, wave FIFO, issue
  stage, time zero.
- Model: `slab/sim/qick2_mtone/mt_model.py`.
- Benches: `tb_mt_core.sv` with `check_mt.py`; `tb_axis_mt.sv` with `check_axis_mt.py`.
- Mutants: `mut_mt.py`.
- Driver helpers: `qick_lib/qick/drivers/mtone.py` (register writes, edge slots, wave
  word).

**Build parameters**

| Parameter | Default | Meaning |
|---|---|---|
| `NT` | 6 | tones, 1-8 |
| `NS` | 4 | envelope slots per edge |
| `TIME_ZERO` | 1 | load the sample count at tProc time zero |
| `TZ_LOAD` | 0 | the count loaded there |

**Ports of `axis_mt_v1`** (the same as a tone generator in the QICK II top, minus the
envelope stream):
- `s_axi_*`: AXI-Lite, 10-bit address.
- `aclk`/`aresetn`: generator clock, 599.04 MHz.
- `s1_axis_tdata[159:0]`/`tvalid`/`tready`: wave words from one player.
- `m_axis_tdata[255:0]`/`tvalid`: 16 samples per clock; goes to `q2_sum` like any tone.
- `clip`: aclk, one clock per output word with a saturated sample. It goes on the top's
  flag bus like `q2_sum`'s clip.
- `t_clk`, `t_time_abs[47:0]`: tProc time, for time zero.

**Wave word** (the player's v6 layout):

| Bits | Meaning |
|---|---|
| [NT-1:0] | tone mask (the frequency field; bit k plays tone k) |
| [63:32] | common phase, added to every tone (2^-32 turn) |
| [111:96] | gain G, signed; scales the envelope |
| [143:128] | length in clocks (0 = 65536) |
| [146] | periodic |
| [148] | phrst |

Other fields are ignored, and idle output is 0. Words play back to back with v6's rules.

**Registers** (AXI clock):

| Address | Access | Name | Meaning |
|---|---|---|---|
| 0x000 | w | CTRL | [0] COMMIT: copy every staged register to the generator at once; [1] clear CLIP |
| 0x004 | r | STATUS | [0] commit pending, [1] CLIP (sticky) |
| 0x008 | r | INFO | NT, NS, 0x4D31 |
| 0x00C | rw | ETOP | flat-top value, 32767 = unity |
| 0x040 + 16k | rw | tone k | +0 FREQ (fs/2^32 per sample), +4 PHASE (2^-32 turn), +8 GAIN (signed 16) |
| 0x100 + 16s | rw | envelope slot s | +0 {LEN clocks [31:16], GAIN [15:0]}, +4 GRATE, +8 GACC |

- Envelope slots: s < NS are rise slots, NS ≤ s < 2NS are fall slots. GRATE and GACC are
  the `gain_segments` fields.
- Staged registers apply at COMMIT. Commit between pulses.
- The quasi-static crossing needs the same bus-skew constraint as `q2_ro`'s loader. That is
  for the top agent's xdc.

**Rules** (bit-exact; `mt_model.py`):
- **Phase:** for tone k, sample j of a clock whose sample count is t:
  θ = f_k (t + j) + φ_k + php (mod 2^32).
  - The count is 16 × clocks since tProc time zero (TZ_LOAD = 0), or since phrst.
  - So every tone is phase-coherent from time zero, independent of pulse starts. This is
    the same rule as the single-tone generator (phase0 = f t + phase).
  - The readout demodulates with the same frequency word from the same time zero, so the
    emulator and the readout agree on every pulse. A pulse moved by n clocks keeps its
    absolute phase (test_phase_coherent_from_time_zero).
- **Carrier:** cos_k from the candidate-B carrier (numerics.cand_rtl_carrier, cosine half).
- **Sum:** x = (Σ_mask cos_k a_k + 2^16) >> 17. There is no per-tone rounding.
- **Envelope:**
  - e(n) is a chain of order-2 gain segments (gen_model.gain_o2): rise slots, a flat at
    ETOP, then fall slots.
  - The fall starts at clock max(nclk − Lf, Lr), counted on the pulse's own nclk.
  - Segments are cut by the pulse end or by the next start. A pulse shorter than Lr + Lf
    ends during an edge.
  - eg = (e G + 2^14) >> 15.
- **Output:** y = sat16((x eg + 2^14) >> 15). A saturated word sets CLIP (sticky, cleared
  by CTRL[1]). Saturation is flagged, not silent. The channel sum in `q2_sum` has its own
  clip flag.
- **Lost against a full generator:** per-tone start, length, envelope, ramps and chirps;
  outsel. Frequency, phase and gain change by register commit, not per pulse.
  Headroom is shared: Σ|a_k| ≤ 32767 avoids clipping at G = ETOP = 32767.
- **Edge helper:** `mtone.edge_slots(nclk_edge, nseg)` builds a raised-cosine edge as
  order-2 segments with knots on clock boundaries. The rise lands within 40 LSB of ETOP.
  Error budget as in §11.7 (12 segments over 20 ns give 3.9 LSB14).

**Datapath (mt_core):**
- *Per tone:* f_k t mod 2^32 is built from three registered 17 × 17 / 15 × 17 products,
  f_l t_l + ((f_h t_l + f_l t_h) mod 2^15) 2^17 (l = low 17 bits, h = high 15). Each
  product fits one DSP with its own output register, so there is no DSP cascade in the
  path. Then the tone's phase and the pulse phase are added (7 stages in all). j f_k is held in 16 registers refreshed one
  lane per clock (it follows FREQ within 16 clocks).
- *Per tone and lane:*
  - one 32-bit add (the lane phase);
  - one RAMB18 read on both ports (the candidate-B table);
  - half the Taylor correction: only the term the cosine needs, with the quadrant choice
    made before the product;
  - the fold;
  - one DSP (cos × a_k, mask applied to a_k) in a systolic cascade: tone k works k clocks
    behind tone 0, and the sum costs no fabric.
- *Shared per lane:* e × G and x × eg (2 DSPs), saturation.
- *Envelope engine:* a `cand_gen_core` with BB, RAMPS and GORD 2 (outsel 1: its output is
  the gain). A slot sequencer issues one start per slot. This reuses the order-2 logic that
  is already verified and mutant-tested.
- *Two timing fixes found by the first OOC synthesis* (both re-verified bit-exact in all 7
  configurations and the wrapper; latency unchanged at 42):
  - The pulse-start sequencer computed nclk − (Lr + Lf), compared it, and chose the first
    slot and its length in one clock (synth WNS −0.868 ns). Now Lr + Lf is a register,
    and the length of each slot's successor (with and without a fall) is a table built
    from the committed registers, so the start does one subtract, one compare and a mux.
  - The f_k t product was one 32 × 32 multiply that Vivado cascaded through 4 DSPs
    without registers (synth WNS −0.561 ns). It is now the three registered products
    above. The tone path went from 27 to 30 stages at NT = 6 (32 at NT = 8), still shorter
    than the envelope path (37).

**Latency** (measured, xsim): 42 clocks from the core's pulse input to the output word, the
same at NT = 1, 6 and 8, because the envelope engine's path (37 stages) is longer than the
tone path (30 at NT = 6, 32 at NT = 8).
- The single-tone drop-in core (cand_gen_core, SR = RAMPS = BB = 0) takes 30 clocks for the
  same span. That figure is derived from measured latencies: the envelope engine measured
  35 from its input; RAMPS adds 2 stages and the BB hold scan adds 3.
- The wrappers have the same issue stage, so the readout block is **12 clocks (20.0 ns)
  later than a tone generator** from wave word to DAC word.
- The top compensates with the player time offset of the readout tone, or by delaying the
  drive.
- A lighter envelope engine (no hold scan, no prepare stages it does not use) could recover
  up to about 10 clocks. Not done.

**Checks** (measured, xsim):
- `check_mt.py`: 6 configurations of about 1458 output words each, all bit-exact
  including clip and dvalid:

  | Configuration | Envelope | Pulses |
  |---|---|---|
  | NT 6, edges | raised-cosine edges 8 + 8 clocks | 63 |
  | NT 6, random | random slot fields, zero-length slots, random ETOP | 61 |
  | NT 6, flat | no edges | 84 |
  | NT 6, loud | full-scale gains; 428 clipped words | 53 |
  | NT 8 | | 57 |
  | NT 1, NS 2 | | 62 |

  Every schedule has random pulses: back to back, gaps, lengths from 1 clock to longer than
  the edges, random masks, gains ±full scale, random common phases. The sample count jumps
  at random (1 % of clocks).
- `check_axis_mt.py` (the wrapper): 1154 output words bit-exact (49 clipped).
  - 43 registers read back equal.
  - INFO is correct; the commit is taken; CLIP is set and then cleared.
  - Words cover phrst, nsamp, back to back, and periodic replay.
- `test_mt_model.py`: 6 model and driver tests (edges land, phase coherence, sum and
  mask, saturation flag, short pulses, wave word).
- The checks also cover a seventh configuration, fall only (no rise slots, so pulses
  start on the flat or the fall): 1458 words bit-exact, 84 pulses. It was added for two
  mutants that the first six configurations did not kill.
- **Mutants** (`mut_mt.py`, 62 single changes to mt_core, rerun in full on the final RTL
  with the pipelined sequencer and the split multiplier). Each is compared with the golden
  output in the configurations in turn (edges, random, loud, flat, n8, fall).
  - 60 killed:

    | Configuration | Killed |
    |---|---|
    | edges | 48 |
    | random | 5 |
    | loud | 4 |
    | fall | 3 |

  - 2 equivalent, by argument (written in `mut_mt.py`):
    - seq_next_cont: a slot emitted after a pulse's last clock plays only in idle clocks,
      where the output is 0.
    - eg_gate: an idle clock has mask 0, so x = 0; the gate and the idle mask are redundant
      guards of the same zero.
  - Two first versions of the next-slot-length mutants survived and were replaced, because
    they changed don't-care entries: ln_n at nx_n = SEND (left is not read once the slot is
    SEND), and ln_f read through nx_n (the two next-slot tables differ only where nx_f is
    the flat, which is masked). The replacements change the length itself and are killed.

**Out-of-context implementation** (xczu49dr-2, 599.04 MHz, core with registered inputs,
NT 6, NS 4; measured):
- Synthesis estimate −0.138 ns: the pulse-start compare (`nclk > Lr + Lf`, 2 CARRY8)
  into the slot mux, before placement. After placement +0.042 ns.
- Routed: **WNS +0.005 ns, WHS +0.030 ns**. The worst path is the tone phase register
  (fanout 32 across the 16 lanes, 1.075 ns of net) into a lane's 32-bit phase add.
  - Fix, made after the route: each lane has its own copy of the tone phase register
    (stage 9; the shared one was a plain copy of m8, so no stage is added). Bit-exact in
    all 7 configurations and the wrapper; latency 42. Its route is queued.
- Core resources, routed:

  | | LUT | FF | RAMB18 | DSP |
  |---|---|---|---|---|
  | mt_core, NT 6 | 31066 | 43488 | 96 | 162 |
  | of which envelope engine | 5613 | 8477 | 0 | 16 |

  - Per tone, by construction: 16 RAMB18 (one per lane) and 19 DSP (16 products in the
    cascade, 3 for f t). Shared: 32 DSP (e × G and x × eg per lane) and the envelope
    engine's 16.
  - LUT and FF per tone come from the NT 1 and NT 8 syntheses, queued behind the
    one-chip control build, as is the wrapper's synthesis.

## 16. In-design margin for the generator and the player: proposal (not built)

**Source:** the step-3 in-design build of the one-chip image (tone-row pblocks): the 3000
worst setup paths with levels, net and logic delay and the clock regions of both ends.
Worst slack is −0.776 ns overall and 10554 endpoints fail. The 3000 listed paths are all at
−0.13 ns or worse; 1218 are in the players and 821 in the generators.

**What the data says**
- **Wire, not logic.** The mean net delay is 1.32 ns (players) and 1.34 ns (generators).
  Even 1-level paths carry 1.5-1.8 ns of net. Out of context, the worst paths of the
  same blocks have 0.8-1.1 ns. Many failing paths cross a clock region inside one tone pblock.
- **552.96 MHz alone does not close them.** The longer period buys 0.139 ns. Of the
  listed paths, 1087 of 1218 (player) and 737 of 821 (generator) are worse than −0.139 ns.
- So the plan below adds registers where a path has logic and wire in series, and
  replicates drivers where it is fanout. The floorplan-free control build will show how
  much of the wire is the pblocks. Its numbers should be compared before any RTL change.

**Estimate rule:** a register in a path of logic Lg and net N leaves two hops of about
(Lg + N)/2 + 0.12 ns (one more clock-to-out, setup and local route). For the observed
paths that is +0.3 to +0.5 ns of slack. It is less (0 to +0.3 ns) where the wire is a
region crossing that the new register cannot shorten. Replication of a fanout driver
gives about 0.3-0.6 ns (the observed 1.5-1.8 ns 1-level nets come down toward the
0.9 ns seen out of context).

**Generator** (`sg_b_top` with the drop-in core, SR = RAMPS = BB = 0), by register pair:

| Paths (worst, count) | RTL stage | Change | Latency |
|---|---|---|---|
| y → dout (−0.419, 71; 3 levels, net 1.68) | CA+7 saturation and the idle/hold mux into dout in one clock | saturate into a register, mux next clock | +1 |
| last_h, last_r → dout (−0.275, 66; 1 level, net 1.7) | hold value fanned out to 256 bits | one copy per lane | 0 |
| ph2 → th (−0.318, 346; 1-5 levels) | lane phase add (32-bit) | split the add: low half and carry registered, high half next clock | +1 |
| zc_f → f1 (−0.311, 191; 2-5 levels) | common frequency fanned out to 16 lanes, then the shift-add | per-lane copy of the lane inputs (frequency, phase, gain, offset, hold) | +1 |
| fd7b → dk8b, dk9 → sp0-3, s0 → sp0 (−0.271 to −0.156) | carrier Taylor term | covered by the lane-input stage if the lane's cells stay together; else one register before the 2-bit products | 0 or +1 |
| osd, pp2, c_gn, c_os → DSP inputs (−0.203 to −0.133) | wire into the DSP column | the DSP's second input register | +1 |
| pk → dact, c_act, zc_f (−0.375, −0.209, −0.193) | prepare stage control | replicate pk's control fields | 0 |
| tz_s2 → tcnt (−0.310, 28; 1 level, net 1.57) | time zero edge into the 32-bit count | register the edge; load the count one clock later with TZ_LOAD + 16, and show TZ_LOAD to the core in the clock between | 0 |
| act, lastc, FIFO count → left, FIFO read, nsamp/phase/pinc (−0.288 to −0.146) | issue stage: next word read when this one ends | copies of act and lastc per consumer group (done); a prefetch of the next word would delay a word that arrives at an empty FIFO by 1 clock, so it is not done | 0 |
| m1r → phi_lo (−0.132; 3 levels) | three-input add of the f t partial products | add the two cross terms in the stage that registers the products | 0 |

- Generator total: **+3 clocks on the lane path** (lane inputs, phase add, output), **+4
  with the DSP input register**. That is 5.0-6.7 ns later than today. The drop-in is
  already 2 clocks later than axis_signal_gen_v6 (`AxisSgB.LAT_VS_V6`, §10); it would become
  5 or 6, and the driver constant changes with it. In the QICK II top, the player's
  per-channel time offset absorbs it.
- The multi-tone block shares the carrier and output stages. The same changes cost it 0
  clocks on the tone side (7 clocks of slack under the envelope path) and +1 at the output.

**Player** (`qick2_player`, lab/qick2-player-build), by role. The player is cycle-exact to
its Lean model. Every change below either keeps that cycle behaviour (replication,
precomputed flags) or moves one of the model's Cfg leads (KE, D_LEAD, CNOTICE, PIPE).
Those are parameters of the model, so the proofs and the replay bench stay valid with the
new values.

| Paths (worst, count) | Role | Change | Cost |
|---|---|---|---|
| i1.xs → sbase_r (−0.417, 248; 5-6 levels) | slot write into the stream base | compare i1.xs ≤ 0 and the write selects one stage earlier, as flags in i1 | 0, or KE +1 if that stage has no room |
| cd_r.next → bmem address (−0.411), bmem → S_r (−0.269, no output register) | block word read | address register and the RAM's output register | D_LEAD and CNOTICE +1 or +2; check L_MIN for the successor read |
| rA_r → rA_r, rAle1_r, dlate_r, zA_r, didx_r (−0.379 to −0.273) | iteration countdown (a recurrence: no register can be added in the loop) | plain down-counter plus precomputed ≤ 2 / ≤ 1 / = DK−1 flags (some exist already) | 0 |
| i2.bwe → dOk_r, didx_r (−0.395, −0.318) | lookup decision | decide one cycle earlier | D_LEAD +1 |
| i1.dx → cq_z2, cq_z, zH_r (−0.363 to −0.243) | command time compares | compare one stage earlier | CNOTICE +1 |
| e5.S → c_kind (−0.407; 6 levels), ring_r → ep fields (−0.355) | emitter pipeline | one more emitter stage | PIPE +1 (the expander leads by KE, so no output latency) |
| fwd_d → frm_r (−0.331, 36), pr.endp → busy_r (−0.283, 51; 6 levels), cred_r → kl_r (−0.361) | dispatcher: frame phase per frequency, busy horizon, emit count (recurrences) | carry-split compare and add with a registered high-part flag; the record waits one more stage before them | P_OUT +1 (constant offset at the outputs) |
| bF_r → acc_r (−0.317, 69; 1 level, net 1.76), ch_r → hW_r, xs_r; le_r → prp_r; lk_r → D_r, rem_r, rA_r (−0.317 to −0.247) | high-fanout selects | replicate (max_fanout) | 0 |
| qz_r → q2_b, run_r → hz.H, lt_v → ff_addr (−0.324 to −0.246) | dispatcher queue and horizon | replicate or precompute | 0 |

- Player total: **+1 clock of output latency (P_OUT)**. The leads grow by 1-2 cycles each
  (KE, D_LEAD, CNOTICE: commands need 2-3 ns more notice) and PIPE by 1. L_MIN is
  unchanged if the block read keeps its cycle; to be checked against the model.
- This mapping is from register names and the RTL lines that drive them. Before building,
  each change goes through the Lean model's Cfg (for the leads) and the replay bench.

**Order proposed:** compare with the floorplan-free control build first. Replication and
precomputed flags come first (no latency, no model change). Then the generator's three
lane stages. Then the player's lead changes. 552.96 MHz remains the fallback; on its own
it closes about 10 % of the listed paths.

### 16.1 Step 2 built: the zero-latency changes (simulation only)

Generator (`cand_gen_core.sv`, `sg_b_top.sv`):
- **f t:** the two cross terms are added in the stage that registers the products
  (`m12r`), so `phi_lo` is a two-input add.
- **Pulse-end flags:** `n_end != 0` and `n_end > 16` come from registers computed from
  pk[PD-1] (`n_nz`, `n_gt16`). The valid bit has 6 copies (`n_vr`): one per lane group of
  zc_*, one for the pulse state c_*, one for z_act and zc_w.
- **Output stage:** one copy per lane of the held sample and its flag (`last_rl`,
  `last_hl`) and of the lane-active bit (`dact_o`). With SR = 0 the 16 active bits are
  equal, and synthesis would otherwise keep one register for all 256 output bits.
- **Time zero:** the edge is registered (`tze`). The count is loaded with TZ_LOAD + 16 one
  clock later. The core's time input shows TZ_LOAD in the clock between, so the core sees
  the same count in every clock, and a phase reset in the clock after the edge still wins.
- **Issue stage:** 4 copies of act and lastc (FIFO read, issue control, word registers,
  sample count).
- **Not done: the prefetch of the next wave word.** A word that arrives at an empty FIFO
  would start one clock later, so it changes word times. It is left for step 3.
- **Kept copies:** every copy is `(* keep = "true" *)`, as the rotate copies of §10.
  Vivado merges equivalent registers by default and keep stops that. Unlike dont_touch,
  it leaves phys_opt free to replicate or move them. Whether they survive is counted in the
  next synthesis (queued behind the control build).

Checks (xsim):
- `check_rtl.py`, all 15 configurations: bit-exact against the model, and output files
  byte-identical to the RTL before the change (c2015d2a).
- `v6_vs_b/run_compare.py`, COMPAT_HALF 0/1 × TIME_ZERO 0/1: output files byte-identical to
  before.
- `run_tzdiff.py` (new, `tb_tzdiff.sv`): the drop-in against the c2015d2a RTL on one
  stimulus, every output word in every clock, 200000 clocks, 0 mismatches. The stimulus has:
  - 69276 words and 8017 time-zero edges (2749 in a clock with an issue, 907 with a phase
    reset);
  - 219 resets, 185 of them in the clock after an edge;
  - a large TZ_LOAD, so the count's high bits are used.
- Multi-tone (`check_mt.py`, `check_axis_mt.py`, which use the same core): bit-exact,
  latency 42.
- Mutants (`mut_step2.py`, 29 on the changed logic): **27 killed** (13 by the model bench,
  14 by the differential bench) and **2 equivalent** by argument. The first run had 6
  survivors:
  - Two cross-term mutants: no bench reached sample counts of 2^17 or more, so the second
    cross term was always 0. The large TZ_LOAD now covers them.
  - A missing reset of tze: covered by the resets after an edge.
  - Three equivalent mutants, argued in the file. One was replaced by a stuck-copy mutant.

Player (lab/qick2-player-build, `slab/notes/qick2-player-rtl.md`, "In-design margin,
step 2"):
- The rA countdown is an 8-bit low part and a high part with registered flags.
- Copies of bF_r, ch_r, lk_r, run_r, qz_r, le_r[0] and lt_v, all marked keep.
- Replay: 358 cases, cycle-for-cycle identical. KE, D_LEAD, CNOTICE and PIPE are unchanged.
- The i1.xs → sbase_r flag is left for step 3: it would put a 49-bit compare on the inputs.

### 16.2 Step 3 built: pipeline options behind build parameters (simulation only)

Build F (conductor at G/2, without step 2) showed the generators at −0.12 to −0.13 ns.
Step 3 adds four build parameters to `cand_gen_core`, passed through `sg_b_top` and
`axis_sg_b_v1`. Each one inserts register stages that the top can turn on one at a time.
With all four at 0 (the default) the RTL is today's, and its output files are byte-identical.

| Parameter | What it registers | Clocks | F path group (slack, paths) |
|---|---|---|---|
| PIPE_OUT | the saturated sample and the hold flag, before the output mux | +1 | y → dout (−0.134, 48) |
| PIPE_PH | the phase add split in two: a low half with its carry registered, then the high half (gain delayed one clock to match) | +1 | ph2 → th (−0.125, 267) |
| PIPE_IN | a per-lane copy of the lane inputs (frequency, phase, gain, ramps, offsets, hold, MOD phase) | +1 | zc_f → f1 (−0.110, 181) |
| PIPE_DSP bit 0 | the second input register of the y multiply (x and gain) | +1 | osd → yp DSP (−0.09) |
| PIPE_DSP bit 1 | the second input register of the carrier × envelope multiply | +1 | ia1 → pp1 DSP (−0.066) |

Latency = base + PIPE_IN + PIPE_PH + PIPE_OUT + popcount(PIPE_DSP). The bases are 32
(base, half), 35 (sr), 34 (ramps), 37 (full, bb), and with MOD 26 (basem, halfm) and 30
(fullm, bbm). With everything on (1, 1, 3, 1) every configuration is 5 clocks later. The
drop-in's `latency_vs_v6` is LAT_VS_V6 (2) + EXTRA_LAT + the same count. `gen_model.py`
(`latency`, `mod_latency`, `lat_vs_v6`) and the driver follow the parameters.
`check_rtl.py` and `run_compare.py` read the setting from `GEN_PIPE`, e.g.
`GEN_PIPE="PIPE_IN=1 PIPE_DSP=3"`.

Not addressed by any option: dk9 → cp/sp (−0.113) and phi_n5 → n_phi1 (−0.083).
Build G (step 2 in) still showed ia1 → DSP input. PIPE_DSP bit 1 covers it, and build H
turns it on. On the player side, G showed the accumulator clears rst_d/prst → acc_r
(212 paths), which no step covers yet.

Kept copies (after build G): keep alone did not stop Vivado 2024.1 from removing some
copies (one last_hl and one dact_o copy in some generators). All copies now carry
`keep` and `dont_touch` (b85470c4), including the PIPE_IN per-lane copies. The
rotate copies rcl/rnl/rch/rnh (§10) that G reported missing exist only with SR != 0;
the drop-in has SR = 0, so they were never elaborated.

Checks (xsim):
- `check_rtl.py`, all 15 configurations, for each of default, PIPE_IN, PIPE_PH,
  PIPE_DSP=1, PIPE_DSP=2, PIPE_OUT and all on: bit-exact against the model, with the
  latency the model predicts.
- Default: the output files are byte-identical to 494ba58f in all 15 configurations.
  `run_tzdiff.py` against 494ba58f: 200000 clocks, 8017 time-zero edges, 205 resets,
  0 mismatches.
- `v6_vs_b/run_compare.py`, COMPAT_HALF 0/1, TIME_ZERO 1:
  - default: byte-identical to 494ba58f;
  - all on: best alignment 7 clocks (2 + 5), with the same error statistics.
- Multi-tone (`check_mt.py`, `check_axis_mt.py`, defaults): bit-exact, 42 checks, wrapper
  OK.
- Mutants (`mut_step3.py`, 32 on the new stages, run with everything on): **32 killed**.

### 16.3 The two generator groups no option covered (zero latency, simulation only)

Both are register moves, with the same values in every clock:
- **phi_n5 → n_phi1** (no ramps, −0.083 ns in F): n_phi1 = phi_n5 + 16 pinc was a
  32-bit add after the phi_n5 add. The phase and 16 pinc are now summed one stage
  earlier (`ppd4`, stage 4). That sum is added to phi_lo beside phi_n5 (`pp5`, stage 5),
  so n_phi1 is a register of pp5. The sum is the same mod 2^32.
- **dk9 → cp/sp** (−0.113 ns in F): eight 10 × 2-bit products dk · d hung off one dk
  register. Now 3 dk is formed one stage earlier, and each product is a 4-way select of
  0, dk, 2 dk, 3 dk (`dsel`). dk and 3 dk have one copy for the cos-side products and one
  for the sin side (`dk9c`/`dk3c`, `dk9s`/`dk3s`), marked keep + dont_touch.

Latency is unchanged in every setting.

Checks (xsim):
- `check_rtl.py`, all 15 configurations, default build: byte-identical to the step-3
  default.
- All options on (base, half, full, basem): byte-identical to the step-3 run.
- `run_compare.py` (COMPAT_HALF 0/1, TIME_ZERO 1): byte-identical.
- Multi-tone `check_mt.py`: all bit-exact, latency 42. `check_axis_mt.py`: wrapper OK.
- Mutants (`mut_step4.py`, 15): **15 killed**.

### 16.4 Build H's generator groups (zero latency, simulation only)

Build H (step 2 + PIPE_IN/PH/OUT = 1, PIPE_DSP = 2) closed at −0.039 ns. The generator
groups within 0.1 ns of failing, and what this step does about them:

| Group (H) | Slack, paths | Change |
|---|---|---|
| n_vr → c_g | −0.035, 31 | n_vr grows from 6 to 13 copies: c_g has its own; c_kg/c_gr/c_d2, c_w/c_s/c_rem/c_act and the rest of c_* one each; zc_g/zc_gr/zc_d2/zc_phi one per lane group beside the existing one |
| n_vr → c_w | −0.025, 11 | as above, and c_w loads n_w + 1 from a register (`n_w1`, from pk[PD-1]) |
| act_c → left | −0.018, 11 | `left` in its own block on a fifth act/lastc copy; nsamp0 − 1 precomputed (`nsamp0m`) for the periodic replay |
| q11 → sinv, c11 → sinv | −0.017, 13; −0.011, 2 | one quadrant copy per side (`q11c`, `q11s`); option FOLD_NEG adds −s11 and −c11 as registers, so the fold is a select |
| g_rs → pinc_a | −0.001, 11 | the word data registers (addr0, nsamp0, pinc_a, phase_a, gain_a, outsel_a) have no reset |
| n_vr → zc_g | +0.019, 26 | the zc_g group copies above |
| lastc_c → tcnt | −0.010, 27 | not changed (below) |
| pp2 → yp DSP | +0.005, 6 | PIPE_DSP bit 0 (+1 clock), if wanted |

Notes:
- **Copies:** all new copies are keep + dont_touch.
- **Word registers without reset:** a word's fields are used only from the clock the word
  starts: ev_v and the load happen in the same clock, and the periodic replay needs
  mode_a, which still resets. So their value before the first load after a reset is never
  seen. The differential bench, which resets after time-zero edges and in the middle of
  words, gives 0 mismatches.
- **FOLD_NEG** (default 0) costs 72 flip-flops per lane (−s12, −c12, −s11, −c11; 1152 per
  generator) and changes no output. It is an area choice, for when q11/c11 → cosv/sinv
  still fails.
- **lastc_c → tcnt:** in H the path starts at lastc_c[0], the FIFO-read copy, although the
  sample count reads copy 3. Synthesis appears to have pointed the logic at an equal copy.
  The path is 2 levels with 1.29 ns of wire. It is left until H's netlist shows which copy
  drives what.
- **Prefetch:** the next-word prefetch is still not done. The issue-stage groups are
  within 0.02 ns and the copies fix them without moving any word time.

Checks (xsim):
- `check_rtl.py`, all 15 configurations, default and FOLD_NEG = 1: byte-identical to
  fc1f652d.
- All options on with FOLD_NEG: byte-identical to the step-3 run.
- `run_tzdiff.py` against fc1f652d: 0 mismatches.
- `run_compare.py`: identical.
- Multi-tone: bit-exact, wrapper OK.
- Mutants (`mut_step5.py`): 28: 27 killed, 1 equivalent by argument (left counting down while idle, never read).

### 16.5 The f t sum regrouped (zero latency, simulation only)

**Problem.** Build L (ExtraTimingOpt) had DSP m1 → m12r as its worst generator path
(+0.006 ns): three levels and almost no wire. Synthesis put m12r = m1 + m2 (low 15 bits) in
the m2 DSP's ALU, fed m1 to it through the cascade, and left m1 in its DSP's M register. So
one clock held two ALUs: m1's pass-through ALU, then m12r's.

**PIPE_DSP does not cover this.** It registers the lane multipliers (carrier × envelope,
x × gain), not f t. A P register on m1 would add a clock to every latency.

**Change.** The three products are now registered apart in P3 (m0r, m1r, m2r: at most one
ALU after each multiply). P4 adds one cross term to the low product (`ft_a`) and the other to
the phase (`ft_b`), and P5 adds the two (`phi_n5`). Without ramps, n_phi1 is summed as
phase + 16 pinc (P3), plus the second cross term (P4), plus ft_a (P5). Every stage is one
two-input add, the stages are the same as before, and the value is the same mod 2^32.

Checks (xsim):
- `check_rtl.py`, all 15 configurations: byte-identical to 7c94e665.
- All options on: identical.
- `run_tzdiff.py` against 7c94e665 (large TZ_LOAD, so the cross terms' high time bits are
  used): 0 mismatches.
- v6 comparison: identical.
- Multi-tone: bit-exact, wrapper OK.
- Mutants (`mut_step6.py`): 11, all killed.

OOC, sg_b_top at build H's options (PIPE_IN/PH/OUT 1, PIPE_DSP 2), 599.04 MHz, routed:

| | 7c94e665 | f143fb40 |
|---|---|---|
| WNS | +0.121 (m1 DSP into m12r) | +0.205 (n_vr → zc_gn) |
| worst path ending in the f t registers | +0.252 | +0.300 |
| endpoints below 0.15 ns | 48, all m1 → m12r | 0 |
| CLB LUTs / registers | 10139 / 19563 | 10146 / 19585 |

### 16.6 Time zero from a flag (option TZ_FLAG; build M)

**Problem.** Build M's two generator failures (−0.005, −0.003 ns) run from the system time
t_now to tz_tog: a 48-bit "time is zero" compare in four LUT levels, 1.13 ns of it wire
from the time source to each generator. In the one-chip build the generators run on the
time source's clock, so the compare sits on the inter-block wire.

**Option TZ_FLAG** (default 0 = today's compare). With TZ_FLAG = 1, sg_b_top takes
`t_time_zero_i` instead of comparing the 48 bits. This is a flag the time source registers
beside the time, from its next value: zero_r <= (t_next == 0). The edges are the same, and
nothing is added to latency or the TZ_LOAD calibration. The compare moves inside the time
source, before its register, so the wire between blocks carries only one flag bit.
`axis_sg_b_v1` has the matching port `t_time_zero`, used only when TZ_FLAG = 1.

**Bench.** `tb_tzdiff.sv` now drives the flag from the bench time when TZF = 1, and ties it
to 1 when TZF = 0 (the port must then be ignored). The time sometimes leaves zero to 2^32,
a non-zero time whose low 32 bits are zero. The bench's random draws now use `$random(seed)`:
the earlier `$urandom` calls never produced the 2^32 case, and its counting lengths are now
random too (3444 edges in 200000 clocks).

Checks: `run_tzdiff.py` against 4d41967e, TZ_FLAG 0 and 1: 0 mismatches. v6 comparison:
identical. Mutants (`mut_tzflag.py`): 4, all killed.

## Open questions

- Does the RF-DC truncate or round the two bits it drops? It changes the −1.5 LSB16 DC
  term and whether output rounding to 14 bits is worth adding.
- The 0.0023 floor: DC or at the carrier? Measure before building the offset in as a fix.
- URAM at 599.04 MHz in the full design: the clock-plan note lists 600 MHz with output
  register for -2 (the data-sheet page rendered badly). The out-of-context run says only
  that it closes in isolation.
- How long and how many envelopes do real programs need? This sets URAM per channel (4
  or 8) and whether interpolation is worth building.

Sources for §2:
- RISC-Q: `/home/projects/riscq` (`docs/dsp/PulseGenerator.md`,
  `src/riscq/dsp/pulse/*.scala`, `docs/soc/QUBIC_DATAPATH_COMPARISON.md`).
- QubiC: `ext/qubic-gateware/dsp/ammod.v`, `element.sv`, `phtime.v`;
  `ext/qubic-distributed_processor/python/distproc/hwconfig.py:94`.
- Acadia: `ext/acadia/logic/src/acadia_dma.vhd`, `docs/docs/hardware.rst`.
- QubiC's CORDIC submodule is not checked out, so its rounding is unverified.
