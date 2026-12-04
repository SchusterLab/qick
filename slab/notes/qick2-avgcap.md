# QICK II capture: raw burst, decimated stream, firmware averaging, analysis stage

Status: design note with sizes, 2026-12-03. Stage 1 (section 12) built as two blocks,
simulated against bit-exact models and implemented out of context, 2026-12-04; not yet in
an image, nothing run on a board. Branch `lab/qick2-avgcap` (from `main`). Tracks IDEAS A31.

How each number is known: **measured** = from a Vivado report or a simulation run in this
lab; **read** = from source code, a build's hardware description or a public document;
**model** = computed by the scripts in `slab/sim/qick2_avgcap/` (`sizing.py`,
`decim_filter.py`); **est** = an estimate, not checked by any of these.

The lab head's request (12-03): today's capture is very short and cannot stream, so the
duty cycle is poor; stream to DRAM "or something" so that a whole experiment, with
averaging, can be taken. Design example: the emission of a single photon in time versus
a parameter, with per-parameter and round-robin averaging, "at fully duty-cycle without
having to run the parameter sweep in software reloading the program each time". Later
inputs from him (12-03, through the coordinator):

- Reducing data before the network is fine: almost all experiments average.
- For true raw traces "probably 1s is enough".
- No qubit readout needs the full ADC rate: "about the fastest we might need is perhaps
  100MS/s or so".
- Keep full-rate sampling "for o-scope like applications".
- A streaming-analysis mode: take data at the full rate, analyse in real time, store the
  accumulated result, "for example some kind of fft power spectrum type analysis".
- Check the design against the niche of SMuRF-style resonator-multiplexer readout (section 10).

## Short answer

One front end per ADC feeds four paths:

1. **Raw burst** at the full ADC rate (16-bit real samples, 4.30 GB/s at N = 35). 4096 words
   is 15.2 us today. **UltraRAM** gives 15.2 us per 2 URAM: 122 us costs 16 URAM, 244 us
   costs 32. **PL DDR4** gives up to 4 GiB, which is 1.0 s at 2150.4 MS/s or 0.90 s at
   2396.16 MS/s. The write takes 40-45 % of the DDR4's peak rate.
2. **Decimated complex stream.** A full-rate mix (the readout's absolute-time LO) is
   followed by a CIC of order 5 decimating by 8 and a 96-tap FIR decimating by 3. That
   gives **89.6 MS/s (N = 35) or 99.84 MS/s (N = 39)**: passband +-0.4 fs_out, droop 1.3 dB,
   alias rejection 76 dB (model, floating point). The stream is 358-399 MB/s at 16-bit
   I/Q. **1 s of it is 358-399 MB** (4 B per sample) or 717-799 MB (8 B per sample), so
   the 4 GiB DDR4 holds 5-12 s. Off the board, 1 GbE carries about a quarter of one
   stream at 4 B per sample (est).
3. **Firmware accumulation** into a table addressed by (parameter index p, time bin).
   Each bin holds sums of I, Q and I^2+Q^2, with optional extra moments. The table is in
   URAM or block RAM when it fits. When it does not, it is in DDR4: whole shots are
   accumulated on chip and merged into DDR4 row by row; the merge is never one access
   per bin. Zero dead time holds at the stream's rate (one bin per 3 R clocks at most),
   by a rate argument (section 3.6).
4. **Analysis stage** between front end and accumulator, behind one stream-in/bins-out
   interface. The first instance is an averaged power spectrum. A spectrum of the
   decimated band at full duty is cheap: 16-25 DSP for N = 1024-65536 (est). A spectrum
   of the full ADC band at full duty costs 70-106 DSP plus a large LUT count (est).

**Worked example 1** (single-photon emission, sizing model): 2 us trace, 11.16 ns bins,
1000 points, 1e5 shots per point, 5 us per shot. That is 180 bins per shot and 180,000
table entries. The table is 3.6 MB, which is DDR4 (88 URAM would be needed on chip). The
run is 500 s at full duty. Merge traffic is at most 1.44 GB/s even with every shot on a
new point, against 6.4-8 GB/s available (est). With 100 points, the table fits in 10 URAM.

**Corrections to the working design** (section 11):
- The ZCU216's PL DDR4, as the stock board preset builds it, is **32-bit at 2666 MT/s:
  10.67 GB/s peak** (read, a lab build's hardware description), not the 19-21 GB/s that
  `readout-limits.md` assumed.
- The readout's per-clock boxcar is a poor decimation filter for short bins.
- Late windows have to be excluded from the sums.
- The parameter index can ride in bits the window word already has free. In the end it
  can come from a player slot, so the sweep needs no conductor at all.

---

## 1. Requirements and worked examples

### 1.1 What the board gives (facts used everywhere below)

| Fact | Value | How known |
|---|---|---|
| ADC rate, today's images | 2150.4 MS/s (N = 35, build K) or 2396.16 MS/s (N = 39); 8 real 16-bit samples per R clock | read: the delivered N = 35 description file; `qick2-top.md` |
| R clock (readout, capture) | 268.8 MHz (N = 35), 299.52 MHz (N = 39); G = 2 R | read: description file |
| ZU49DR memories | 80 URAM288 (4096 x 72 bit = 36 KiB each, 2.81 MiB), 1080 RAMB36 (4.75 MiB), 4272 DSP48E2, 425,280 LUT | read: utilisation report of build K |
| Used by today's N = 35 image | 76.1k LUT, 88 block-RAM tiles (54 RAMB36 + 68 RAMB18), 24 URAM, 180 DSP | measured (build K utilisation) |
| Planned 1-chip BF1 image | about 160k LUT, 199 RAMB36, 8-56 URAM, 646 DSP | est (`qick2-top.md`, `q2.py estimate`) |
| PL DDR4 controller | stock board preset `ddr4_sdram_c0`: data width **32 bit**, components MT40A1G8WE-075E (x8, 8 Gb), clamshell, 750 ps (**2666 MT/s**), AXI 256 bit, AXI address 32 bit (**4 GiB**) | read: `C0.DDR4_*` parameters in the `.hwh` of the lab tProc v2 build of 2026-11-26 |
| DDR4 user clock | 333.27 MHz (2666 MT/s / 8) | measured: same build's timing summary (`mmcm_clkout0` 3.001 ns) |
| DDR4 peak | 32 bit x 2666 MT/s = 10.67 GB/s = AXI 256 bit x 333.27 MHz | arithmetic |
| DDR4 sustained, sequential bursts | 75-85 % of peak (8-9 GB/s) | est (not measured) |
| DDR4 sustained, read-modify-write in long rows | 60-75 % of peak (6.4-8 GB/s) | est (not measured) |
| DDR4 controller cost | about 25.5 RAMB36 | read: a contributed firmware README in `ext/` (not measured here); LUTs est 10-15k |
| PS to host | 1 GbE, about 100 MB/s payload | est |

**Not verified:**
- whether the board populates more than the 4 GiB the stock design addresses;
- DDR4 efficiency for our access pattern (needs a board test);
- the number of SFP28 cages, and whether a PL 10/25 GbE MAC fits the shell;
- PS mmio read rates from the PL DDR4 (the library docstring says clearing 4 GB takes
  4-5 s, about 1 GB/s for writes);
- the RF-ADC's hard decimation factors and filter rejection (PG269, not read here).

### 1.2 Data rate along the chain, per ADC (model, `sizing.py`)

| Point | N = 35 | N = 39 |
|---|---|---|
| ADC words (8 x 16 bit per R clock) | 2150.4 MS/s, 4.30 GB/s | 2396.16 MS/s, 4.79 GB/s |
| After the full-rate mix and 8-lane CIC (one complex per R clock, internal) | 268.8 MS/s | 299.52 MS/s |
| After the 3:1 FIR: decimated complex stream | **89.6 MS/s**, 11.16 ns; 358 MB/s at 16-bit I/Q, 717 MB/s at 32-bit | **99.84 MS/s**, 10.02 ns; 399 / 799 MB/s |
| Other integer ratios (power-of-two friendly) | /16: 134.4 MS/s; /32: 67.2 MS/s; /48: 44.8 MS/s | /16: 149.76; /32: 74.88; /48: 49.92 MS/s |
| Accumulator input | one bin per M stream samples during windows: 89.6 / M MS/s | 99.84 / M MS/s |
| Table merges to DDR4 | 2 x row bytes per merge: <= 1.44 GB/s in example 1 | same order |
| Host link | about 0.1 GB/s (1 GbE, est) | same |

Decimation 24 (= 8 lanes x 3 clocks) is the one ratio that lands near 100 MS/s on both
plans. It is the default top rate; 48 and 96 are the next steps. A power of two (32,
67-75 MS/s) is also cheap: a 4:1 FIR instead of 3:1.

### 1.3 Example 1: single-photon emission versus a parameter

Assumed numbers (the lab head to replace them, section 9):
- trace: 2 us;
- bins: 11.16 ns (M = 1 at 89.6 MS/s);
- points: 1000;
- shots: 1e5 per point (1e4-1e6 considered);
- shot period: 5 us (2 us window, 3 us to reset and prepare).

| Quantity | Value (model) |
|---|---|
| Bins per shot | 180 (N = 35), 200 (N = 39) |
| Entries | 180,000 |
| Accumulator growth (I, Q rounded to 18 bit before squaring) | I, Q: 18 + 17 = 35 bit at 1e5 shots (38 at 1e6); I^2+Q^2: 37 + 17 = 54 bit (57 at 1e6) |
| Table | on chip 3.24 MB (88 URAM, more than the device); DDR4 3.6 MB: **DDR4** |
| Run | 1e8 shots, 500 s at 5 us per shot; duty of the capture 40 %, of the firmware 100 % |
| Stream into the averager | 89.6 MS/s during the window |
| DDR4 merge traffic, every shot on a new point (worst case) | 1.44 GB/s, against 6.4-8 GB/s available (est) |
| The same data as single-shot traces | 72 GB: not storable; averaging is the only way |
| Variant: 100 points | 18,000 entries, 0.32 MB: **10 URAM on chip** |
| Variant: 3.72 ns bins (per-clock boxcar, 268.8 MS/s) | 538 bins, 9.7 MB, merge 4.3 GB/s: DDR4 only, near its limit; poor alias rejection (section 2.2) |

For a single photon the mean field <a> can vanish, so the useful sums are I^2+Q^2 per
bin (the photon flux plus the amplifier noise) and, for g2, higher moments (section 3.3).
Amplifier noise dominates I^2+Q^2, so a reference ("emitter off") must be one of the
parameter points. Interleaved round-robin with the others, gain drift cancels.

### 1.4 Example 2: time-resolved readout trace averaging

Resonator response versus qubit state and readout frequency, for integration weights and
for diagnosing readout. Assumed:
- trace: 3 us, 11.16 ns bins;
- points: 2 states x 51 frequencies = 102;
- shots: 1e4 per point;
- shot period: 10 us (with active reset).

| Quantity | Value (model) |
|---|---|
| Bins, entries | 269 per shot, 27,438 |
| Growth | I, Q 32 bit; I^2+Q^2 51 bit |
| Table | 0.49 MB = **14 URAM** (or 108 RAMB36): on chip |
| Run | 1.02e6 shots, 10 s |
| Merge if DDR4 were used | 1.08 GB/s worst case |

The sweep of the readout frequency needs one readout frequency per point. Today's readout
has 16 templates (section 5).

### 1.5 Example 3: single-shot IQ records for a whole sweep

One integrated (I, Q) per window: 1000 points x 1e4 shots x 2 windows (herald and
readout) = 2e7 records. A 16-byte record (I and Q as 32 bit, p, flags and time) makes
**320 MB**, written at 6.4 MB/s at 5 us per shot. That fits the DDR4 many times over,
streams to the host live over 1 GbE, and is 3.2 s to drain after the run. Today the
readout puts each result into a 1024-deep FIFO that the PS reads 32 bits at a time
through AXI-Lite (seven reads per record). That is likely too slow at this rate (est;
measure on a board) and overflows with a sticky LOST flag.

### 1.6 Raw and decimated "1 second" against the DDR4

| Store | 1 s is | 4 GiB holds |
|---|---|---|
| Raw ADC, N = 35 | 4.30 GB | 0.999 s |
| Raw ADC, N = 39 | 4.79 GB | 0.896 s |
| Decimated, 16-bit I/Q, N = 35 / 39 | 358 / 399 MB | 12.0 / 10.8 s |
| Decimated, 32-bit I/Q | 717 / 799 MB | 6.0 / 5.4 s |
| Example 1 as averages | 3.6 MB table, any length of run | |

So "1 s raw" just fits for one ADC at N = 35 and is 0.9 s at N = 39. One second of the
decimated stream fits for 5-12 channels' worth.

---

## 2. Front end: one per ADC, shared by all paths

    ADC words (8 x 16 bit / R) --+--> raw burst writer (URAM or DDR4)              path 1
                                 |
                                 +--> mix: 8 lanes x LO(abs. time)   16 + 3 DSP
                                        -> CIC order 5, /8 (adders)  ~5-6k LUT (est)
                                        -> FIR 96 taps, /3            ~32 DSP (symmetric, est)
                                        -> round to 16/18 bit, saturate flag
                                        = decimated complex stream (89.6 / 99.84 MS/s)
                                              |-> single-shot / continuous writer   path 2
                                              |-> accumulator (p, bin)             path 3
                                              '-> analysis stage -> accumulator    path 4

### 2.1 The mix

The LO is the generator's absolute-time carrier: theta(n) = pinc n + phase mod 2^32, as in
the QICK II readout, with no reset. A stream is therefore phase-coherent with every
generator at any shot time. This is what makes averaging <a> over shots coherent with no
phase resets, whatever the shot period. The readout's mixer cannot be shared: it runs only
inside windows, with each window's frequency. The stream has its own LO (one frequency
register, or the frequency of the window that opened it).

### 2.2 Filter choice: why not the readout's per-clock boxcar

The readout's lane sum y(T) is an 8-sample boxcar, one complex sample per R clock. It is
the natural trace for integration, but a weak decimation filter:

- Its sidelobes reach -13 dB. Everything near multiples of 268.8 MHz folds into the band
  (model: a CIC of order 1 followed by any FIR leaves only -16 dB alias rejection,
  `decim_filter.py`).
- A real input mixed to baseband also carries the sum term at -2 f_IF. For a 3.72 ns bin
  at f_IF = 100 MHz the boxcar passes it at about -10 dB, and at 300 MHz at about -20 dB
  (model). Mean-field averages lose it, because its phase advances with the shot time.
  Power sums keep it as a bias proportional to the signal power.
- For white noise the boxcar is not worse than an ideal filter of the same output rate:
  its noise bandwidth is exactly one bin. The problem is coherent tones (the other readout
  tones, drive leakage, the -2 f term) and non-white noise.

The model's results for a CIC (order K, /8) followed by a Kaiser FIR (/3), passband
+-0.4 fs_out = +-35.8 MHz, alias band |f| >= 0.6 fs_out (floating point; quantisation
not modelled):

| CIC order | FIR taps | Droop | Alias rejection |
|---|---|---|---|
| 1 (the readout's boxcar) | 24-60 | 0.4-1.8 dB | -16 dB |
| 3 | 60 | 0.85 dB | -40 dB |
| 4 | 96 | 1.0 dB | -61 dB |
| **5** | **96** | **1.3 dB** | **-76 dB** |
| 6 | 96 | 1.5 dB | -90 dB |
| 5 (passband +-0.3 fs_out) | 72 | 0.7 dB | -76 dB |

Above order 3, the CIC's own aliases near multiples of 268.8 MHz set the limit, which the
FIR (periodic at 268.8 MHz) cannot remove. A 96-tap FIR at the 268.8 MS/s input, decimating
by 3, is 96 x 2 x 89.6 / 268.8 = 64 multipliers, or 32 DSP with coefficient symmetry (est).
The droop can be compensated in the FIR coefficients (not done here). The CIC on 8 parallel
lanes is five cascaded 8-sample moving sums in parallel form: adders only, about 5-6k LUT
(est).

**Alternatives.**
- The RF-ADC's own mixer and decimation (the readout note's candidate B): no DSP for the
  first /8, and the converter's filters (rejection per PG269, not checked here). But the
  ADC then delivers only the decimated band, so the same ADC can no longer give the
  full-rate raw burst. Kept as a build option for ADCs that never need path 1.
- A fabric DDC with proper polyphase filters (the readout note's candidate C, estimated
  there).

**Bins.** A bin is M decimated samples: 11.16 ns x M at N = 35, 10.02 ns x M at N = 39.
The per-clock 3.72 ns trace remains available as a build option, with the caveats above.
Bins near 1 ns would need partial lane sums (two samples), 8 times the accumulator rate,
and a proper filter at that rate. That is outside the lab head's 100 MS/s figure, so it is
not designed here.

**The full-rate raw path** taps the ADC words before the mix: no filter, no loss.

---

## 3. Path 3: accumulation by (parameter, time bin)

### 3.1 What arrives with each window

A window that is to be averaged carries:
- the start time T (already in the window word);
- the parameter index p (up to 20 bits);
- the table number (2 bits);
- the number of bins Nb, or a table default;
- an accumulate/skip bit.

**Room in today's command word** (read: `q2_ro.sv`, `qick2.h`). A WINDOW word uses:
- [167] (player command bit);
- [166:164] op;
- [163:152] template;
- [79:32] T;
- [31:16] tag and [1:0] sub.

Bits **[151:80] (72 bits) and [15:2] (14 bits) are free**. The conductor's staged word
covers all 168 bits (`q2_push` writes them; [127:96] is written as 0 today), and the
command bus carries all 168 to `q2_ro`. So p fits with no bus change; `q2_window` gains
one argument.

**Where p must travel.** p must travel with the window through the readout's record queue
to its trace or stream output. A parallel FIFO kept beside the readout would fall out of
step when a window is dropped, because a dropped window produces no output. The readout's
pipeline already carries the 16-bit tag beside the trace (`cxd`, `CW = 20`). Widening it
to carry a sidecar of about 24 bits is a small RTL change in `qick2_ro_tone.sv` (est
under 100 FF and a few LUT-RAM bits in the 4-deep queue).

**Stage 1 without a readout change.** Use the tag as p: tag[14:0], with tag[15] = 0.
Windows with tag[15] = 0 never deliver a result word to the conductor. A program that
mixes averaging windows with feedback windows would put averaging bits into the pending
result word, so stage 1 forbids that mix and stage 2 removes the restriction.

**Late, overlapping and dropped windows.**
- A late or overlapping window still runs, but later than asked. Its bins are shifted in
  time, so it **must not be accumulated**. The accumulator skips it, counts it in a
  per-table counter, and sets a sticky flag.
- A dropped window produces nothing and is not counted.

The per-row shot count (section 3.4) therefore says exactly what each mean contains.

### 3.2 Address formation

Each table has a base address, a row length Nb (bins) and a row count Np. A window's row
address is base + p x Nb, computed once per window (one DSP, or a shift-add over a few
clocks; there is time). Bins then increment the address. A 2-D parameter is flattened by
the program (p = p1 + P1 x p2). If p >= Np, the window is skipped and a sticky "row out of
range" flag is set, with the first bad p latched.

### 3.3 Moments: which are cheap

Per bin, from the bin sum S = I + jQ, rounded to 18 bits after a programmable shift
(saturation flag):

| Moment | Use | Multipliers at one bin per 3 clocks | Field bits (2^24 shots) |
|---|---|---|---|
| sum I, sum Q | <a>, coherent trace | 0 | 2 x 42 |
| sum (I^2+Q^2) | <a+a> + noise: photon flux | 2 squares (1 DSP time-shared over 3 clocks) | 61 |
| sum I^2, Q^2, IQ separately | full 2x2 covariance; <a^2> (squeezing) | 3 (1-2 DSP shared) | 3 x 61 |
| sum (I^2+Q^2)^2 | fourth moment, g2(0) by the moments method (with the reference point's moments) | 1 more square of a 37-bit value, rounded to 27 bit: 2-4 DSP | 78-86 |
| two inputs at one time: S_a* S_b | cross power; HBT-type g2 with two amplifier chains | 3-4 DSP | 2 x 61 |
| two inputs: abs(S_a)^2 abs(S_b)^2 | cross intensity correlation | 1-2 DSP | 80 |
| one input, two times, lags 0..K-1: S(t)* S(t+k) | g1(t1, t2) near the diagonal | K complex products per bin: 3K DSP (shared by 3) | K x 2 x 61; memory and bandwidth K times larger |

- **Cheap:** first moments, power, covariance, the fourth moment, and equal-time
  two-input products. Each is a few DSP and one wider field.
- **Not cheap:** two-time maps. A full g1(t1, t2) is Nb^2 entries per point. Even
  lag-limited, the table and the merge traffic grow K-fold (K = 16 over 180 bins and 100
  points is 288k entries x 15 B = 4.3 MB, more than the free on-chip memory; with 10
  points it is 0.43 MB). So two-time maps go on chip only, sized by Np x Nb x K; for many
  points, DDR4 merge traffic rules them out.

Two inputs from two ADCs must be on the same sample grid. Two channels in one tile are;
across tiles, multi-tile synchronisation is needed (not in today's images).

Coherent averages <a> rely on absolute-time phase, as noted in section 2.1. If the
emitter's phase is set by a QICK drive, every shot's photon has the same phase relative
to the stream's LO.

### 3.4 Table entry, growth and saturation

| Where | Entry | Notes |
|---|---|---|
| On chip | I 40, Q 40, P 64 = 144 bit = 2 URAM wide (4096 entries per 2 URAM) or 4 RAMB36 per 1024 | 40 bit = 18 + 22: 4.2e6 shots before a full-scale coherent signal could saturate I |
| DDR4 | I 48, Q 48, P 64 = 160 bit, packed 8 entries per 5 AXI beats of 256 bit | 2^24 shots for full-scale I; P never in practice (2^27) |
| Per row (both) | shot count n_p (32 bit), skipped count, sequence number, overflow bit | header word of the row |

- Accumulators **saturate**. They never wrap.
- A saturated entry sets the row's overflow bit and a table-level sticky flag, and the
  first saturating (row, bin) is latched.
- Saturation of the 18-bit input (before squaring) has its own sticky flag. It means the
  shift is wrong for the signal level.

Realistic growth is far smaller than worst case: with noise sigma ~2^8 LSB, I grows as
sigma x sqrt(n).

### 3.5 On-chip pipeline and the same-address hazard

    bin sum (M stream samples) -> round/shift/sat -> moments (DSP) ->
        RMW: read table[a] (URAM latency 3-4) -> add (saturating) -> write table[a]

- The pipeline latency is about L = 6-8 R clocks (est).
- A read-after-write hazard on one address occurs only when a row is short enough that
  the same bin comes round again within L clocks. That happens when the next window on
  the same row starts within L clocks of this one's same bin: a row of very few bins, back
  to back, which is common for integrated-only averaging with Nb = 1.
- It is resolved by **forwarding**: compare the read address with the L addresses in
  flight and take the newest pending sum. L comparators on about 17 bits and a 144-bit
  L:1 mux come to roughly 700 LUT (est). The pipeline never stalls.
- At the decimated rate (one bin per 3 clocks), the hazard window is L/3 bins, and a
  bin's RMW can take 3 clocks. Forwarding is then needed only for Nb <= 2, and a single
  port pair can also serve host reads (section 6).

### 3.6 Zero dead time: the argument

- **Input.** One readout tone's windows never share a clock (readout rule), so the
  accumulator receives at most one bin per M stream samples, that is at most one bin per
  3 R clocks.
- **On-chip table.** One read and one write per bin, with forwarding: throughput is one
  bin per R clock, which is at least 3 times the input. No stall exists in the design.
  So every bin of every accumulated window is added; the only windows not added are the
  late, overlapping, dropped or out-of-range ones, and each is counted.
- **DDR4 table** (section 3.7). The shot accumulator is the on-chip pipeline above,
  writing into one of B shot buffers. A buffer is merged into DDR4 when its row changes.
  Zero dead time needs two things:
  - average merge traffic, 2 x Nb x E / (time between row changes) <= available DDR4
    rate. E is the entry size: 20 bytes for the 160-bit entry.
  - B shot buffers that cover the merge latency. The merge of one row takes
    2 x Nb x E / R_ddr plus about 0.2-1 us of DDR4 latency and refresh (est); for
    example 1 that is 7.2 kB at about 7 GB/s, about 1 us plus latency. Meanwhile the
    next row's shot fills another buffer, taking at least its window length (2 us). So
    B = 3 suffices for windows of 1 us and longer, and B = 4 is chosen for margin.
- **Minimum dead time when the rate condition fails.** In round-robin by shot, with long
  rows and short shots, the merge falls behind. A shot then finds no free buffer and is
  skipped and counted, never blocked. The table header reports it. The bound follows:
  shot period >= 2 x Nb x E / R_ddr (example 1: >= 1 us at 7 GB/s, est).

### 3.7 DDR4 tables: whole shots on chip, merged row by row

The working design's "burst per shot" read-modify-write, with a prefetch on each window,
has to win a DDR4 latency race on every shot. The merge-after-shot scheme does not:

1. **Shot buffers.** A window's bins accumulate into a free on-chip buffer, which is
   written rather than added on the first shot, so it needs no clearing.
2. **Coalescing.** If the next window has the same row and table, it keeps adding into
   the same buffer (up to 2^k shots, so a shot buffer needs only k bits of headroom). In
   per-parameter order with n shots per visit, DDR4 traffic falls by n.
3. **Merge.** When the row changes (or the coalesce limit or the end of a round is
   reached), the merge engine reads the DDR4 row (one long burst of Nb x 20 bytes), adds
   the buffer and the count, and writes it back. The row's sequence number is made odd
   before the write and even after (section 6).
4. **Late binding (option).** The destination row is chosen when the merge starts, not
   when the shot starts. A bit measured after the trace can therefore choose the row:
   post-selection or heralding with no conductor round trip. The cost is one more field
   (a result-bus bit index) in the window word.

Shot buffers: 4 x 1024 bins x 112 bit (I 28, Q 28, P 56 with 10 bits of coalescing) =
16 RAMB36 (est).

The DDR4 path is a shell change:
- the DDR4 controller IP and its clock pins in `shell_n.tcl`;
- a SmartConnect shared by the merge engine, the single-shot writer, the raw writer and
  the PS (through an HPM port, as upstream maps it at 0x5_0000_0000);
- asynchronous FIFOs between R and the DDR4 user clock.

### 3.8 Per-parameter and round-robin order are loop orders

The table does not care about order. Each window names its row. The same table ends up
holding:
- **per-parameter** order: `for p: for shot in n: window(p)`;
- **round-robin by shot**: `for shot: for p: window(p)`;
- **round-robin by visit** (the practical middle): `for round: for p: n_visit x window(p)`.

Rounds are just the outer loop. The firmware never needs software to average rounds,
because the table accumulates across them and the count per row normalises any
interrupted run. Only the DDR4 rate condition (section 3.6) prefers longer visits.

---

## 4. Paths 1 and 2: raw burst and decimated stream to memory

### 4.1 Raw burst (o-scope)

| Store | Length | Cost | Write rate |
|---|---|---|---|
| Today | 4096 words = 32,768 samples = 15.2 us (N = 35) | 16 RAMB36 equivalent | 4.30 GB/s into BRAM |
| URAM | 15.2 us per 2 URAM; 16 URAM = 122 us; 32 URAM = 244 us (N = 35; 109 / 219 us at N = 39) | 2 URAM per 4096 words (128 of 144 bits used) | on chip, no limit |
| DDR4 | up to 4 GiB = 1.0 s (N = 35), 0.90 s (N = 39) | shared DDR4 path | 4.30-4.79 GB/s = 40-45 % of peak: one ADC at a time; two ADCs would need 80-90 % of peak, not sustainable (est) |

- Pre-trigger: the URAM version runs as a ring, so samples before the trigger are kept
  (a register sets how many).
- Triggers: a time (as today), a window command, or a threshold on the stream.
- Burst sequences: K bursts of L words at given times fill consecutive regions, each with
  its start time recorded.

### 4.2 Decimated single shots and continuous streaming

- **Writer.** A DDR4 ring buffer of records. Each record is either:
  - {p, window number, start time, flags, Nb bins of 16-bit or 32-bit I/Q}, or
  - for integrated results, {p, n, time, I, Q, bit}, 16 bytes.
  The host moves a read pointer. Overrun is a sticky flag with the first lost record
  number, never a silent wrap.
- **Rates.** 358-399 MB/s for the stream at full duty (16-bit I/Q), much less at real
  duty cycles. The writer takes 3-8 % of the DDR4.
- **Continuous to the host.** The link (est 100 MB/s on 1 GbE) carries:
  - 25 MS/s of 16-bit complex samples: 28 % of the N = 35 stream, 25 % at N = 39;
  - or 6 M integrated records per second.
  Example 3 (6.4 MB/s) streams live. A full-duty trace stream does not; it needs
  reduction (paths 3 and 4) or a 10/25 GbE MAC in the PL (not in any QICK design, not
  sized here).

Upstream's `axis_buffer_ddr` already writes the decimated stream of one readout to this
DDR4 (credit: it is the existence proof for the controller, the address map and the
library access). What it lacks for this use:
- one record per arming, so not one per window;
- no parameter index or time stamp;
- no averaging;
- one channel at a time through a switch;
- silent loss under back-pressure (UPSTREAM-LOG B18);
- not used by `acquire`.

Upstream's `axis_avg_buffer` sums each window into one value per trigger and keeps a short
decimated trace per round. Its photon mode counts threshold crossings (credit: the only
in-firmware photon statistic today). Averaging of traces happens in software, one program
run per round (`readout-limits.md` section 6). `mr_buffer_et` keeps 8192 full-rate
samples (3.3 us) once per arming.

---

## 5. Path 4: analysis stage, first instance an averaged power spectrum

### 5.1 Interface (any analysis)

    in:  stream lanes (real or complex), valid, frame start (a window or a free-running
         frame counter), p, table, time
    out: B result lanes per clock: {bin k, moment vector (one or more fields), frame index,
         p, table, last}

The accumulator treats k as its bin and p as its row. A spectrum, a histogram or a bank of
matched filters all land in the same (p, k) table with the same counts, flags, snapshot
and host API. The stage declares B (results per clock) and its moment fields. The
accumulator builds B banks.

Obvious next instances, not designed here:
- an **IQ density**: a 2-D histogram of the integrated (I, Q) per p, which gives
  single-shot statistics without storing shots;
- **correlation at lags**: autocorrelation of the stream at K lags, or a cross-correlation
  of two inputs;
- a **bank of boxcar or matched filters**: several weight sets per window, giving several
  integrated values per shot. A threshold/photon counter, like upstream's edge counter,
  is the simplest of these.

### 5.2 Spectrum variants compared (est; DSP model in `sizing.py`: radix-2^2 pipelined FFT, 3 DSP per complex multiplier)

Common to all variants:
- **Window.** Hann (noise bandwidth 1.5 bins) from a coefficient ROM. A polyphase front
  end (T taps per branch) instead of a window gives sharper bins for 8T more multipliers
  per lane group (T = 4: about 32 DSP in (a)).
- **Output.** X(k) rounded to 18 bits after a per-stage shift schedule set by software
  (block-floating-point is an option), with a saturation flag. |X|^2 is 37 bits.
- **Accumulator.** 64 bits per bin.
- **Options.** A complex average (sum of X) is meaningful only for signals phase-locked
  to absolute time; the frame start is known in absolute samples, so the per-bin rotation
  is a known factor. The cross-spectrum X Y* of two inputs is 3-4 DSP per lane plus a
  second FFT.

| | (a) Full ADC band, full duty | (b) Full band, burst then transform | (c) Decimated band, full duty |
|---|---|---|---|
| Input | 8 real samples per R clock (2150.4 MS/s) | burst of K frames into URAM at full rate, then transformed at 2 real samples per clock | 89.6 / 99.84 MS/s complex (1 per 3 R clocks) |
| FFT | real N, as N/2 complex with 4 parallel lanes + real split | real N as N/2 complex, 1 lane | complex N, 1 lane (used 1/3 of the time) |
| Bins per clock to the accumulator | 4 | 1 | 1/3 |
| Duty cycle | 1 | <= 2/8 = 25 % with two buffers (20 % with one) | 1 (with 50 % overlap: 2/3 of the lane) |
| Bin spacing / Hann RBW, N = 1024 | 2.1 MHz / 3.15 MHz | same as (a) | 87.5 kHz / 131 kHz |
| N = 65536 | 32.8 kHz / 49.2 kHz | same | 1.37 kHz / 2.05 kHz |
| Band | 0-1075 MHz (whole Nyquist zone) | same | +-35.8 MHz usable (filter passband) around the LO |
| DSP, N = 1024 / 65536 | ~70 / ~106 | ~18 / ~26 | ~16 / ~25 |
| Memory, N = 65536 (delay lines + accumulator) | 4.6 Mb, ~16 URAM | ~16 URAM + the burst buffer | 9.1 Mb, ~31 URAM (est; fewer with 16-bit data) |
| LUT | 15-30k (est: 4-lane data paths, reorder) | 3-6k | 3-6k |
| 50 % overlap | doubles the FFT (and DSP) | free (recompute from the buffer, at duty cost) | free (lane has 3x headroom) |
| Frames per second | fs/N: 2.1 M (N = 1024) to 32.8 k (65536) | 1/4 of (a) | fs_out/N |
| 64-bit accumulator full (worst case, 37-bit power) | after 64 s (N = 1024) to 4090 s (65536) | longer | longer |
| Table per parameter point | N/2 bins x 8 B: 256 kB at N = 65536 | same | N x 8 B |

What (a) costs in DDR4: 4 bins per clock x 8 B x 2 for RMW is 17 GB/s, impossible in
DDR4. A full-rate spectrum must accumulate on chip per point and merge on point change.
That fits the shot-buffer scheme with the frame (not the shot) as the unit.

Upstream's polyphase readouts (`axis_pfb_readout_v2`-`v4`: 64 channels at the full rate,
8 lanes, a super-sample-rate 8x64 FFT, selected channels to 4 outputs) and the 4-lane
256-channel analysis and synthesis banks (`axis_pfba_pr_4x256_v1`, `axis_pfbs_pr_4x256_v1`)
are the existing full-rate transforms in this tree (credit). They are channelisers for
multiplexed readout, not accumulating spectrum analysers. The PFB readout costs 221 DSP
(measured, `qick2-readout.md` 1.1), which bounds what (a) costs with a polyphase front end.

**Recommendation.** Build (c) first: cheap, full duty, kHz resolution, sharing the
decimated front end and the accumulator. Build (a) only if a measurement needs the whole
1 GHz band at full duty. (b) covers wideband looks at quarter duty for the price of (c).

---

## 6. Readout to the host

**Snapshot semantics.**
- Each row has a header {count n_p, skipped, sequence s, overflow}. The writer makes s odd
  before it touches a row and even after (a sequence lock).
- The host reads s, the row and s again. If they are equal and even, the row is
  consistent. Otherwise it reads the row again.
- Rows may differ in count (round-robin interrupted mid-round). Each row's mean is
  sum / n_p, so partial results are valid while the run goes on.
- A whole-table consistent snapshot is taken at a round boundary: the conductor pauses
  windows (or the library waits for a MARK), and the merge engine reports "drained".

**On-chip tables.**
- At the decimated rate the table's two ports are busy at most 1 clock in 3, so host reads
  interleave without stalling the accumulator. (At the per-clock 268.8 MS/s option they
  would contend; then the host reads only between windows.)
- AXI-Lite at 100 MHz reads 32 bits at a time. PS mmio is probably 0.2-0.5 us per read
  (est), which reads a 0.5 MB table in 0.03-0.06 s. A burst AXI or DMA path is the
  upgrade if that matters.

**DDR4 tables and records.**
- PS reads through the HPM port (as upstream: numpy on the mmio array; est 0.1-1 GB/s).
- Or an AXI DMA from PL DDR4 into PS memory at several GB/s (est).
- Then 1 GbE to the host: example 1's 3.6 MB table in about 0.04 s, example 3's 320 MB in
  3.2 s.

**Python API sketch** (program level, QICK II library; names provisional):

```python
prog = Q2Program(soc)                       # QICK II program builder
amp  = prog.axis("amp", np.linspace(0, 0.05, 1000))     # becomes a player slot sweep
ref  = prog.axis_point("amp", "off")                     # reference point, interleaved
cap  = prog.avg_capture("ro0",
         trace_us=2.0, bin_ns=11.16,                     # rounded to M stream samples
         axes=[amp], moments=("mean", "power"),          # or "cov", "power2", "cross"
         table="auto")                                   # "chip" / "ddr4" / "auto" (by size)
with prog.shot(order="round_robin", visits=10, rounds=100):   # or order="per_point"
    prog.pulse("drive", gain=amp)                        # gain from the swept slot
    cap.window(t=prog.t_end("drive"))                    # p = index of amp, by the compiler
res = soc.run(prog, live=True)       # returns at once; firmware runs the whole sweep
while not res.done:
    m = res.fetch(cap)               # row-consistent snapshot
    plot(m.t, m.power.mean(axis=0))  # ndarray (points, bins); m.n = shots per point
final = res.fetch(cap)               # .mean (complex), .power, .n, .skipped, .flags
```

- `order` and `visits` choose the loop nest (section 3.8); `rounds` is the outer loop.
- The firmware sums across rounds. Software never re-runs a program per round.
- `fetch` returns means and counts; the raw sums are kept for exact recombination.
- Single shots: `cap = prog.shot_records("ro0", integrated=True)`, then
  `res.stream(cap)` yields numpy blocks as the ring fills.
- Raw: `soc.raw_burst("adc20", us=100, at=t)`.
- Spectrum: `prog.avg_spectrum("ro0", n=4096, band="decimated", axes=[...])`.

---

## 7. Can a 1000-point sweep run today without reloads? (QICK II as built)

**The drive side: yes, for linear sweeps.** (Read: `qick2-player-model.md` rules 8-9,
`qick2_player.sv` parameters as built: NS = 4 slots, NL = 3 loop levels, CNTW = 16-bit
counts, 256 pulses, 4096 schedule entries, 256 blocks.)
- A slot holds base + the sum over loop levels of counter x step, and a pulse's frequency,
  phase, gain, duration, frame increment or start-time offset can come from a slot.
- A nest of blocks with counted loops on three levels (shots, points, rounds; up to 65,535
  each) plays a whole linear sweep of frequency, amplitude or delay from one start
  command, with no conductor and no reload.
- Per-parameter versus round-robin order is which level is inner.
- The delay from a slot is in whole G cycles (1.86 ns at N = 35). Sub-clock offsets are in
  the schedule entry, not in a slot.

**What limits it today:**
1. **Windows need the conductor.** The readout has no player: each window is one command
   word. The conductor must push one window per shot, at times computed in the same
   T0 + i x P form as the player's block lengths (`s3_reset.c` does this for 8 rounds).
   A push is 7 stores; on RISC-Q at G/2 it is roughly 60-100 ns (est from the measured
   per-instruction clocks in `qick2-conductor-cores.md`). That is fine for shots of 1 us
   or longer. The readout queue is 4 deep and a push into a full queue drops the window
   (flagged), so the conductor paces itself on TIME.
2. **No place for the parameter index** in the window, and **no averaging block.** Today
   each window gives one record into a 1024-deep FIFO read 32 bits at a time by the PS.
   Traces have no memory at all (`tr_*` is unconnected in `q2_ro`). The raw capture is
   4096 words, one per arming.
3. **Readout frequency per point:** 16 templates. A sweep of the readout frequency needs
   either more templates (1024 templates at about 160 bits is about 5 RAMB36, est) or the
   frequency word in the window command (32 of the free bits).
4. **Non-linear sweeps** (a list of 1000 values) need the conductor to write a slot per
   point (`slotAt`, one push per point per player), with the values in its RAM. Its RAM is
   16 KB, but the PS-writable parameter block is 64 words. A 1000-word list needs a larger
   PS-writable data region, or per-player value tables (slot = table[loop counter], about
   1 RAMB36 per player, est).

**So:**
- A 1000-point linear sweep of drive frequency, amplitude or delay with averaging is
  expressible now on the drive side.
- The conductor can issue its windows.
- What is missing is the capture itself: a parameter index in the window and the
  accumulator.

**To add, in order:**
- the accumulator, with p from the tag (stage 1);
- the p sidecar in the window word, more templates or the frequency in the window word,
  and a larger PS-writable conductor data region (stage 2);
- per-player value tables for list sweeps;
- a **readout player**: the existing player RTL whose records become window records:
  - its frequency becomes pinc (the DAC rate is 4 x the ADC rate, so the ADC pinc is
    4 x the player's word, exact mod 2^32);
  - its start time and sub/4 become the window start;
  - its duration becomes the length;
  - its envelope address becomes the weight address;
  - its gain field becomes p, so **the parameter index is a slot**, stepped by the same
    loop counters as the drive.

  The whole sweep then runs from one start command with no conductor in the per-shot path.
  The open point is lead time: the readout needs a window 19 R clocks (38 G) before its
  start, and the player's entry lead is KE = 16 G. So that player needs KE >= 40 G, or the
  readout a shorter lead (design item, not sized).

---

## 8. Resources, timing, build plan, verification

### 8.1 Resources (all est unless marked)

| Block | DSP | LUT | RAM | Clock |
|---|---|---|---|---|
| Decimating front end (mix 16 + LO 3 + CIC5 + FIR96/3 ~32) | ~51 | 8-12k | 8 RAMB18 (LO tables, as the readout) | R |
| Raw burst, URAM | 0 | ~1k | 2 URAM per 15.2 us | R |
| Accumulator, I/Q/P, on chip | 1-3 | 3-5k | 2 URAM per 4096 entries (or 4 RAMB36 per 1024) | R |
| + covariance / fourth moment / two-input cross | +2-4 each | +0.5k each | wider entry | R |
| Shot buffers + merge engine (DDR4 tables) | 0 | 4-6k | 16 RAMB36 + 4-8 RAMB36 FIFOs | R, DDR4 user clock |
| DDR4 controller (shell) | 0 | 10-15k | ~25.5 RAMB36 (read, contributed README) | 333.27 MHz (measured, tProc build) |
| Single-shot / raw writer to DDR4 | 0 | 2-3k | 4 RAMB36 | R, DDR4 |
| Spectrum (c), N = 4096 | ~19 | 3-6k | 2 URAM + table | R |
| Spectrum (a), N = 4096 | ~82 | 15-30k | 1 URAM + table | R |

A one-chip image with:
- the front end;
- a 32-URAM on-chip table (65,536 entries);
- a 16-URAM raw burst (122 us);
- spectrum (c)

adds roughly 75 DSP, 20-25k LUT and 50 URAM (est). Today's image uses 24 URAM. With
4096-word envelopes on three tones that is 74 of 80 URAM: tight. With the readout tone's
envelope in block RAM (`qick2-top.md`), there is room. The URAM column is also where the
envelope memories sit, so the floorplan must share it.

### 8.2 Timing (est)

- Everything new runs in R (268.8 or 299.52 MHz), not in G. This holds for:
  - 64-bit saturating adders with one register stage;
  - URAM with READ_LATENCY 3-4 and registered cascades;
  - DSPs fully pipelined;
  - a CIC in parallel form, with one register per adder stage.

  This is in line with what the readout already meets in R (routed +0.95 ns at
  307.2 MHz out of context, measured).
- The DDR4 path runs at the controller's 333.27 MHz with 256-bit data, as upstream's
  buffer does.
- Risks:
  - the 4-lane FFT of variant (a) (wide reorder memories and LUT-heavy butterflies);
  - routing from R logic to the URAM column, shared with the G-domain envelopes;
  - the forwarding compare on a deep URAM cascade (pipeline it; it costs latency only).

### 8.3 Staged build plan

0. **Model first.** A bit-exact Python model of the averager (`avg_model.py`: shift,
   round, saturate, moments, saturating sums, skip rules, counts, sequence lock), and its
   addition to `qick.qick2.top_emu`, so programs and the API can be written before any RTL.
1. **Smallest useful step, into the one-chip BF1 image.**
   - `q2_avg`: an on-chip averager on the readout's existing trace output (y(T), one
     complex value per R clock), with a pre-sum of M clocks (M = 3: 11.16 ns bins).
   - p = tag[14:0]; moments I, Q, I^2+Q^2; late or overlapping windows skipped and
     counted.
   - 16-32 URAM (32k-65k entries), per-row counts and sequence lock, AXI-Lite read.
   - The raw capture moved to URAM at 16 URAM (122 us).

   This needs no readout change, no shell change and 1-3 DSP. The caveat is the boxcar
   filter (section 2.2): fine for noise-limited power and mean traces of a tone at the
   window frequency, not for scenes with strong nearby tones. It already runs examples 1b
   and 2 at full duty.
2. **Proper front end and the window word.**
   - The decimating front end (CIC5 + FIR) feeding the averager.
   - The p/table sidecar in the window word and the readout's queue.
   - More templates or the frequency in the window word.
   - The `q2_window_avg` helper; a larger PS-writable conductor region.
3. **DDR4.**
   - Shell change.
   - Shot buffers and merge (example 1 at 1000 points).
   - Single-shot record ring (example 3).
   - Raw burst to DDR4 (1 s).
   - PS access and an optional DMA.
4. **Analysis stage and extras.**
   - Spectrum (c).
   - Extended moments.
   - Late binding of the row (post-selection).
   - Per-player value tables; the readout player.
   - Spectrum (a) or (b) if asked for.

### 8.4 Verification, in the lab's style

- **Bit-exact model** (`slab/sim/qick2_avgcap/avg_model.py`), with properties to check:
  - AV1: each bin of each accepted window is added exactly once to row p;
  - AV2: late, overlapping, dropped and out-of-range windows add nothing, and each is
    counted once;
  - AV3: sums equal the model's integer sums, including saturation, which sets the flags
    exactly when the model saturates;
  - AV4: the pipeline never stalls for any input of at most one bin per clock (a
    "ready" that is constant 1, asserted in the bench);
  - AV5: a host read that sees an even, unchanged sequence number returns a row equal to
    the model's row at some instant;
  - AV6: the DDR4 mode's table equals the on-chip mode's for the same input stream;
  - AV7: the FIR and CIC output equals the model's integer filter, sample for sample.
- **xsim replay** (`check_rtl.py` pattern):
  - random window streams: lengths 1..Nb, back to back on the same row and on alternating
    rows, rows of 1 and 2 bins (the hazard cases), late windows injected, p beyond Np,
    full-scale inputs that saturate;
  - table dumps compared with the model;
  - the end-to-end bench of `run_core.py`, DAC looped to ADC, with the emulator's averager
    model.
- **Mutants.** Each must be caught by at least one case:
  - forwarding removed;
  - forwarding taking the older pending value;
  - bin address off by one;
  - first-shot write turned into an add of stale data;
  - saturation turned into wrap;
  - late window accumulated;
  - count updated before the data (sequence lock broken);
  - the pre-sum not reset at a window start;
  - p x Nb truncated.
- **Lean (optional, A14):** pipelined read-modify-write with forwarding equals sequential
  read-modify-write for every address sequence. A small model, a clean proof target.
- **Board.**
  - DDR4 efficiency measured for the merge pattern, which replaces the 60-75 % estimate.
  - A loopback run: a known coherent pulse plus noise at many points. Compare the
    firmware averages with the same data averaged from single-shot records.

---

## 9. Open questions for the lab head (numbers only he can give)

1. Trace length and bin width for the photon experiments. Are 10-11 ns bins (the 100 MS/s
   figure) enough, or are 3.7 ns bins ever needed (with the filter caveat)?
2. Points, shots per point and shot period for the real experiments; whether 2-D sweeps
   are common, and their sizes.
3. Which moments: <a> and <a+a> only, or also the fourth moment (g2 by moments), the
   covariance (squeezing), two-input cross terms (two amplifier chains), or two-time maps
   (and over how many lags)?
4. One input or two? If two, are they on one ADC tile?
5. Per-shot records: which experiments need them, beyond 1 s of raw or decimated data?
6. Heralding or post-selection: should a later result bit choose the row (late binding)?
7. Is a PL DDR4 controller in the QICK II shell acceptable? It means a shell change,
   about 25 RAMB36 and 10-15k LUT, and a clock and I/O bank.
8. Is 1 GbE enough to the host, or is a 10/25 GbE PL link wanted (not sized)?
9. Which spectrum: the decimated band at kHz resolution (cheap), or the whole 1 GHz band
   at full duty (about 100 DSP plus the LUTs)?
10. URAM priority: averaging tables and raw bursts against 4096-word envelopes.

---

## 10. Use case: SMuRF-style resonator-multiplexer readout

Read for features only, from the public papers (arXiv 1805.08363, 1809.03689, 2208.02198
(abstract only), 2406.13156) and the public pysmurf documentation (table of contents).
No code was read or copied. Licence found: pysmurf's `LICENSE.txt` is a BSD-style licence
with a U.S. Department of Energy notice. The papers carry arXiv's non-exclusive
distribution licence. Items marked (unverified) were not found in what was read.

| Feature (source) | What it is | Covered by the four paths + a channeliser + a per-tone loop? | To add |
|---|---|---|---|
| Bandwidth and tones (1809.03689) | 4-8 GHz, split into 500 MHz bands. Each band is complex baseband at 614.4 MS/s. Goal 4000 channels in 4 GHz, i.e. 512 tones per 500 MHz band; 528-channel demonstration, 426 tracked | No. QICK II has one player and generator per tone | A multi-tone synthesis bank (the QICK II "multi-tone channel kind", designed but not built; upstream's `axis_pfbs_pr_4x256_v1` is a start). Hundreds of tones per DAC |
| Channeliser (1809.03689) | Analysis bank: 128 overlapping 9.6 MHz sub-bands, 5 MHz usable each, up to 4 tones per sub-band, second-stage mix to baseband, time-multiplexed | Partly. The analysis stage (path 4) is the right slot, and upstream's analysis banks exist, but path 4 accumulates; it does not output per-tone streams | Per-tone outputs in time-multiplexed form, 512 per band |
| RFSoC port (2406.13156) | ZCU208 prototype, also aimed at ZCU216 and RFSoC 4x2. DAC 6.144 GS/s, ADC 4.9152 GS/s, 500 MHz used per converter. Decimation by 8, analysis bank, tracking, synthesis bank, interpolation by 10. Eight contiguous 500 MHz bands = 4 GHz. About 34 % DSP, 69 % BRAM | The same device family, so it shows the resources fit | (Tones per board and data rates not stated: unverified) |
| Per-tone tracking loop (1805.08363, 1809.03689) | Per tone: error = Im[eta (I, Q)], roughly the frequency error. Feedback moves the tone's NCO frequency to keep it on resonance. Bandwidth "multi-kHz". A feed-forward model of the flux-ramp response (3 harmonics) is tracked | No. QICK II feedback is per-shot result bits into player lookups and the conductor; there is no continuous per-tone frequency loop | A tracking stage, time-multiplexed over tones: error, gain, NCO update into the synthesis bank; loop latency through both banks sets the bandwidth |
| Flux-ramp modulation and demodulation (1809.03689, 2406.13156) | Sawtooth flux ramp from a 50 MHz DAC. Reset 4-30 kHz (20-80 kHz in the RFSoC paper), 3-6 flux quanta per ramp: carrier about 13 kHz and up. Demodulation by the arctan of the tracked first harmonic; phase proportional to flux | Ramp: yes, a DAC channel or tone at 0 Hz with a gain ramp or table; the bias DACs are too slow. Demodulation: no | Per-tone harmonic tracker and arctan (CORDIC), time-multiplexed |
| Data path (1809.03689) | 10 Gb/s Ethernet from the FPGA with reliable UDP streaming; demodulated phase per channel reported at 600 kHz in the noise test. Downsampled to DAQ through a downsampler and filter (pysmurf API names; rates unverified) | Path 2's structure (records, ring, host pointer) fits, but as one stream, not hundreds | **Continuous many-channel streaming at kHz rates**: a time-multiplexed decimating filter over channels, a time-stamped packetiser. 4000 channels x 4 kHz x 4 B = 64 MB/s, at the 1 GbE limit; 600 kHz per channel needs PL DDR4 or 10/25 GbE |
| Tuning (1809.03689; pysmurf `find_freq`, `setup_notches`, `eta_scan`, `track_and_check`) | Coarse single-tone sweep in 100 kHz steps over the band (find phase jumps). Fine sweep in 2 kHz steps over +-300 kHz; f_r at minimum amplitude; eta from points at +-10 kHz. Assign tones; ramp on; find the carrier by minimising the tracked error; quality cuts | Yes. These are parameter sweeps with averaging (path 3 with p = frequency index), from player slot sweeps, with no reloads | Nothing beyond stages 1-2, for one tone at a time. Many tones at once need the multi-tone bank |
| Noise spectra per channel (pysmurf workflow) | Power spectral densities of the demodulated timestreams | Yes in principle: path 4 on a channel stream | Feeding path 4 from the channeliser's outputs |
| Detector (TES) bias (1809.03689) | 32 slow bias DACs | Partly: the RF board's DAC11001 bias DACs and the QICK II bias player | Count and range not compared |

**Verdict.** The four-path capture serves the tuning and diagnostic half of this niche
(sweeps, spectra, raw looks) as designed. The operating mode is different: hundreds of
continuously tracked tones per band, flux-ramp demodulation per tone, and continuous
many-channel streaming. It needs four blocks QICK II does not have:
- a multi-tone synthesis bank;
- an analysis channeliser with per-tone outputs;
- a time-multiplexed per-tone tracking and demodulation engine;
- a many-channel decimating streamer with a faster link.

The RFSoC port shows such a design fits a device of this family. Matching it is a
project of its own, not an extension of this capture.

---

## 11. What changed from the working design

1. **DDR4 bandwidth.** The PL DDR4 is 32-bit, 10.67 GB/s peak (read from a lab build's
   `.hwh`; user clock measured), half the 19-21 GB/s assumed in `readout-limits.md`
   section 6. That note should be corrected (lab note, not an upstream bug).
2. **No DDR4 read-modify-write per bin, and no prefetch per window.** Shots accumulate on
   chip into shot buffers that coalesce same-row shots, then merge row by row. Traffic is
   2 x Nb x E per row change. Zero dead time holds under a stated rate condition; past it,
   shots are skipped and counted, never stalled.
3. **Front end.** Reusing the readout's per-clock boxcar gives -13 to -16 dB alias
   rejection and passes the -2 f_IF sum term in short bins. With the lab head's 100 MS/s
   ceiling, a CIC5 + 96-tap FIR to 89.6 / 99.84 MS/s gives about 76 dB (model). The boxcar
   stays as the cheap stage-1 source.
4. **Late and overlapping windows** run shifted in time and would corrupt the sums: they
   are skipped and counted.
5. **Same-address hazard:** only for rows shorter than the pipeline. It is handled by
   forwarding (no stalls). At one bin per 3 clocks it is nearly moot, and it frees the
   ports for host reads.
6. **Parameter index:** the window word already has 72 + 14 free bits; stage 1 can use the
   tag. In the end it is a player slot (a readout player), so per-parameter and
   round-robin orders are loop nests in the tables and the conductor leaves the per-shot
   path.
7. **Cheap moments:** I, Q, I^2+Q^2, the covariance, the fourth moment and equal-time
   two-input products. Not cheap: two-time maps (on chip only, lag-limited).
8. **Per-row counts and a sequence lock** give snapshot semantics, and make interrupted
   round-robin runs usable. Late binding of the row gives post-selection for free with
   shot buffers.
9. **Reference point:** the "off" point belongs in the parameter axis, interleaved, for
   noise subtraction in power moments.

## 12. Interface for the top: stage 1 (`q2_avg` averager, `q2_rawcap` raw burst)

Stage 1 of section 8.3 is built and verified as two standalone blocks on
`lab/qick2-avgcap` (simulation and out-of-context implementation; not yet in an image, not
on a board):

- `firmware/qick2/hdl/q2_avg.sv`: the on-chip averager on the readout's trace output.
- `firmware/qick2/hdl/q2_rawcap.sv`: the raw ADC burst in UltraRAM, a drop-in for
  `q2_capture` (lab/qick2-top).

Models, benches and mutants are in `slab/sim/qick2_avgcap/`. Neither block touches the
readout, `q2_ro.sv` or the generator. This section is what the integration and the library
need.

### 12.1 `q2_avg`: ports, clocks, parameters

Ports:

| Port | Domain | Meaning |
|---|---|---|
| `aclk`, `aresetn`, `s_*` | AXI | the lab's AXI-Lite slave, 16-bit addresses, as `q2_capture` (`s_awaddr`, `s_awvalid`, `s_awready`, `s_wdata`, `s_wstrb`, `s_wvalid`, `s_wready`, `s_bresp`, `s_bvalid`, `s_bready`, `s_araddr`, `s_arvalid`, `s_arready`, `s_rdata`, `s_rresp`, `s_rvalid`, `s_rready`) |
| `rclk`, `rresetn` | R | the readout's R clock (299.52 MHz at N = 39, 268.8 MHz at N = 35) and its reset |
| `tr_valid`, `tr_first`, `tr_last`, `tr_tag[15:0]`, `tr_i[26:0]`, `tr_q[26:0]` | R | the trace of `qick2_readout` (one complex y(T) per R clock of a window with trace = 1) |
| `ev_dec[1:0]` | R | the readout's decision event (0 on time, 1 late, 2 overlap), K = 1 |

It has no other outputs. Everything except the AXI registers runs in R. The two domains are
crossed inside: toggles through 2-flop synchronisers, data quasi-static (configuration is
written while disabled, read addresses are held until the read is done). Constraints: the
ones `gen.py` already emits for every AXI-to-R block (`set_max_delay -datapath_only`
5 ns AXI to R, 10 ns R to AXI) cover it; no multicycle or false path is needed.

Parameters (module default; the build value recommended for the one-chip image):

| Parameter | Default | Build | Meaning |
|---|---|---|---|
| `AW` | 15 | 15 or 16 | table entries 2^AW, 144 bit each (16 or 32 URAM) |
| `RB` | 12 | 12 | rows up to 2^RB (66-bit headers in block RAM) |
| `MEM` | `"ultra"` | `"ultra"` | table memory (`"block"` for a small table) |
| `MEMH` | `"block"` | `"block"` | header memory |
| `RL` | 4 | 4 | read latency of both memories (R clocks) |
| `EVD` | 22 | 22 | R clocks from `ev_dec` to `tr_first` (`qick2_ro_tone`: DLO - 1 + LY, L = 8 real) |
| `AI`, `AP` | 40, 64 | 40, 64 | I/Q and power sum widths (narrower only in the bench) |

### 12.2 Where it attaches

In `firmware/qick2/hdl/q2_ro.sv` the readout instance `u_ro` (`qick2_readout`, K = 1,
L = 8, CPLX = 0) leaves these outputs open:

```
.tr_valid(), .tr_first(), .tr_last(), .tr_tag(), .tr_i(), .tr_q(),
.ev_dec(), ...
```

Bring `tr_valid`, `tr_first`, `tr_last`, `tr_tag`, `tr_i`, `tr_q` and `ev_dec` (K = 1: 2 bits)
out of `q2_ro` as R-domain outputs (or instantiate `q2_avg` inside `q2_ro`), and connect them
one to one, with `rclk`/`rresetn` the readout's. No register stage may be added on only some
of them: `ev_dec` and the trace must keep their relative timing, or `EVD` changes. The
bench drives `ev_dec` exactly `EVD` clocks before `tr_first`; the integrated simulation
(`run_core.py`) must confirm EVD = 22 once, for example with one deliberately late window
that must show up in the late counter and nowhere in the table.

### 12.3 What the conductor supplies: the row and the window start

The averager has no command input of its own. Everything comes with the readout window
that the conductor (or, later, a readout player) already pushes:

```c
q2_window(ro, tpl, T, sub, p);      /* sw/qick2.h: tag = p, bits [31:16] of the data word */
```

- **Row (parameter index).** tag[14:0] = p, 0 .. NROWS - 1, in any order (per-parameter
  or round robin). tag[15] must be 0: a window with tag[15] = 1 is ignored by the
  averager and counted "ignored", so feedback windows are never averaged. p >= NROWS is
  counted "row" and adds nothing.
- **Window start.** The window's own start, T (G time) and sub: first ADC sample
  n0 = 4 T + sub (`q2_ro.sv`). Bin 0 begins at the window's first trace sample; bin b
  covers trace samples b M .. b M + M - 1, so bin b starts 2 b M G clocks after the
  window's first R clock (M = 3: 11.14 ns bins at 299.52 MHz, 11.16 ns at 268.8 MHz).
  To line bins up across shots, start every averaged window at the same phase of its
  shot (same T offset, same sub, even T); that is a rule for the program, not checked by
  the block.
- **Template.** Averaged windows use a template with trace = 1 (TCTL[17]); only those
  produce trace samples. The window gives one trace sample per R clock it covers: N/8 for
  N samples starting on an R-clock boundary (n0 a multiple of 8), one more otherwise (est
  from `q2_ro.sv`'s rule "sample n is in R clock n/8"; the integrated simulation should
  confirm it). Choose NBINS x M equal to that count. Fewer samples close the row as `bad`
  (seq + 1, no count); more set LEN and the extra bins are dropped.
- **Feedback caveat.** The result-word collector in `q2_core` writes every window's bit
  to bit tag[3:0] of the next result word, whatever tag[15] is. An averaged window
  between the feedback windows of one result word overwrites bit p[3:0] of it. Do not
  interleave averaged windows inside a feedback round (or give the collector a mask; not
  done).
- **Late windows.** A window that the readout starts late or overlapping (ev_dec != 0)
  is skipped and counted "late": issue windows at least 19 R clocks ahead (readout rule).

The free bits [151:80] and [15:2] of the window word stay free; stage 2 moves p there
(section 3.1) and frees the tag.

### 12.4 `q2_avg` register map (one 64 KB region; suggested region 192 + r for readout r)

| Offset | Name | Access | Bits |
|---|---|---|---|
| 0x00 | CTRL | rw | [0] enable: the four configuration registers are taken when it rises |
| 0x04 | CMD | w | [0] clear table, headers, counters, flags (waits for the current window); [1] clear counters and flags only |
| 0x08 | STATUS | r | [0] running, [1] clear busy, [2] read busy, [3] configuration valid, [4] SAT_IN, [5] SAT_ACC, [6] LEN, [7] ABORT |
| 0x0C | INFO | r | [7:0] AW, [15:8] RB, [19:16] RL, [20] UltraRAM, [31:24] version (1) |
| 0x10 | NBINS | rw | bins per row, 1 .. 2^AW (reset 0: invalid until written) |
| 0x14 | NROWS | rw | rows, 1 .. 2^RB, NBINS x NROWS <= 2^AW (reset 0) |
| 0x18 | PRESUM | rw | M, trace samples per bin, 1 .. 16 (reset 1) |
| 0x1C | SHIFT | rw | right shift before rounding to 18 bits, 0 .. 15 (reset 0) |
| 0x20 | RADDR | rw | [AW-1:0] index, [29:28] space (0 entry, 1 row header, 2 status block); a write starts the read |
| 0x24-0x38 | RDATA0-5 | r | the six words below; a read waits until the data is there |

The table and headers come up as zero after configuration of the FPGA (xpm init); clear
(CMD = 1) before each experiment anyway. Configure only while CTRL = 0: the registers
cross to R as quasi-static data when enable rises.

RDATA by space:

- entry `p * NBINS + b`: I (64-bit sign-extended, two words), Q (same), P (64 bit);
- header of row p: count, seq, {bad, ovf}, 0, 0, 0;
- status index 0: accepted, late, row (p out of range), off, ignored, flags {fs_valid, ABORT,
  LEN, SAT_ACC, SAT_IN}; index 1: first saturating row, bin.

Per bin, v = sat18(round(sum of M samples >> SHIFT)) for I and Q; the entry adds vI, vQ and
vI^2 + vQ^2. The host's mean is I / count / M x 2^SHIFT in trace units. A row's count goes up
once per complete window; seq goes up at bin 0 and at the last bin, so it is odd while a
window writes the row. A window that wrote only part of a row (short window, or broken by
the next `tr_first`) closes the row with seq + 1 and sets `bad`. "off" counts windows that
arrived while disabled, clearing, with an invalid configuration, or right after a broken
window.

Choosing SHIFT: y(T) is up to about 2^25 per sample for a full-scale tone; v must fit 18
bits, so SHIFT >= log2(M) + 8 keeps a full-scale input from SAT_IN (est from the lane-sum
bound RO12 of `qick2-readout.md`). Smaller SHIFT keeps more resolution for small signals;
SAT_IN tells when it was too small. With 40-bit I and Q, 2^22 windows of full-scale v fit
before SAT_ACC.

### 12.5 How the host reads rows

A row is consistent when read between two equal, even sequence numbers: read the header,
the NBINS entries, the header again (the RTL commits each header one clock after its data).
This works while windows keep arriving; at M = 1 with gap-free windows the host read waits
for a gap in the bin stream. Each RDATA read crosses to R and back (est 100-200 ns per
6-word read plus the AXI interconnect). A 1000-bin row is 7 AXI accesses per bin: several
ms over AXI-Lite (stage 3 adds PS/DMA access).

```python
class Q2Avg:
    CTRL, CMD, STATUS, INFO, NBINS, NROWS, PRESUM, SHIFT, RADDR, RDATA = (
        0x00, 0x04, 0x08, 0x0C, 0x10, 0x14, 0x18, 0x1C, 0x20, 0x24)

    def __init__(self, mmio):            # mmio: read(off), write(off, v) on the region
        self.m = mmio

    def configure(self, nbins, nrows, presum=3, shift=10, clear=True):
        self.m.write(self.CTRL, 0)
        for r, v in ((self.NBINS, nbins), (self.NROWS, nrows), (self.PRESUM, presum),
                     (self.SHIFT, shift)):
            self.m.write(r, v)
        if clear:
            self.m.write(self.CMD, 1)
            while self.m.read(self.STATUS) & 2:
                pass
        self.m.write(self.CTRL, 1)
        assert self.m.read(self.STATUS) & 8, "configuration rejected"
        self.nb, self.presum, self.shift = nbins, presum, shift

    def _read6(self, space, index):
        self.m.write(self.RADDR, (space << 28) | index)
        return [self.m.read(self.RDATA + 4 * k) for k in range(6)]

    def row(self, p, tries=10):
        """(count, I, Q, P, flags) of row p, consistent while windows keep arriving."""
        for _ in range(tries):
            h1 = self._read6(1, p)
            if h1[1] & 1:
                continue                    # a window is writing the row
            ent = [self._read6(0, p * self.nb + b) for b in range(self.nb)]
            if self._read6(1, p)[:3] == h1[:3]:
                s64 = lambda lo, hi: ((hi << 32 | lo) ^ (1 << 63)) - (1 << 63)
                I = [s64(e[0], e[1]) for e in ent]
                Q = [s64(e[2], e[3]) for e in ent]
                P = [e[5] << 32 | e[4] for e in ent]
                return h1[0], I, Q, P, h1[2]
        raise TimeoutError(f"row {p} kept changing")

    def counters(self):
        acc, late, row, off, ign, fl = self._read6(2, 0)
        return dict(accepted=acc, late=late, row=row, off=off, ignored=ign, flags=fl)
```

The bit-exact model `avg_model.py` is what `qick.qick2.top_emu` should use for the
emulator side (it takes the same configuration and the same window stream).

### 12.6 Description-file fields (q2cfg)

One entry per averager in a new `averagers` list, next to `captures` and `readouts`:

```
averagers: [{ name: "avg0", readout: 0, region: 192, type: "q2_avg",
              AW: 16, RB: 12, mem: "ultra", RL: 4, evd: 22, version: 1,
              entries: 65536, rows_max: 4096 }]
```

`gen.py` would emit `q2_avg #(.AW(16), .RB(12), .MEM("ultra"), .RL(4), .EVD(22)) u_avg{k}`
on `u_ro{k}`'s trace outputs, add `qick2/hdl/q2_avg.sv` to the core sources, and add the
region to `q2_axil_split`. The driver reads INFO and checks it against the description.

### 12.7 `q2_rawcap`: the raw burst in UltraRAM

Not a parameter change of `q2_capture` after all (as first written here), for two reasons
found while building it: UltraRAM has one clock, and `q2_capture` reads its memory directly
in the AXI clock (`independent_clock`); and its 64 KB data region holds only 4096 words.
So `q2_rawcap` is `q2_capture` with:

- the memory in R (`common_clock`, `MEMORY_PRIMITIVE` ultra, `WRITE_MODE_B` read_first,
  read latency RL);
- host reads of the memory crossed to R and back (a toggle each way; the word is held
  quasi-static), est 70 ns per 32-bit read at 100 MHz AXI, before the interconnect;
- a PAGE register (0x20): the data region shows words PAGE x 4096 .. + 4095;
- INFO [27:24] RL, [28] UltraRAM, [31:29] version 1 (all 0 in `q2_capture`, so the
  library can tell them apart);
- the start compare fixed (below).

Ports are those of `q2_capture`, one for one (`s_*` registers, `m_*` data region, `rclk`,
`rresetn`, `gclk`, `g_redge`, `t_now_g`, `x[127:0]`), so `gen.py` swaps the module name and
parameters:

```
q2_rawcap #(.L(8), .AW(15), .MEM("ultra"), .RL(4)) u_cap{i} (...same connections...);
```

and keeps the `*tg2_reg*` multicycle constraint (same cell names). Parameters: `L` = 8,
`AW` = 15 (default; 32,768 words = 109 us at 299.52 MHz, 122 us at 268.8 MHz, 16 URAM;
AW = 16 doubles it on 32 URAM), `MEM` = "ultra" (or "block" for AW <= 12), `RL` = 4.

Registers: 0x00-0x1C exactly as `q2_capture` (CTRL arm/abort, START, LEN = words - 1,
STATUS {late, done, writing, armed}, INFO, T0), plus 0x20 PAGE. Description: the
`captures` entry gains `type: "q2_rawcap"`, `words: 32768`, `mem: "ultra"`, `RL: 4`. Library
change in `top.py` (`capture_read`): read page by page,

```python
for pg in range((n + 4095) // 4096):
    r.write(0x20, pg)                                   # PAGE
    k = min(4096, n - 4096 * pg) * 4                    # 32-bit reads in this page
    words += [d.read(4 * j) for j in range(k)]
```

**Start time.** `q2_capture`'s comment says the capture starts at the first R clock whose
G time is >= START, but its compare sees the time two G clocks late, so it starts one R
clock later: T0 = START + 2 or START + 3 (measured in this bench, with the same code before
the fix). T0 is still reported right, so software that uses T0 is not misled; software that
assumes T0 = START is off by 3.3-6.7 ns. `q2_rawcap` compares with START - 2 and gives
T0 = START or START + 1 (the first R clock at or after START). The same one-line fix
applies to `q2_capture` (lab code on lab/qick2-top, not upstream).

Not done (section 4.1 wishes): pre-trigger ring, triggers other than a time, burst
sequences.

### 12.8 Resources and timing (measured, out of context)

Vivado 2024.1, xczu49dr-ffvf1760-2-e, out of context: synthesis, place, route, physical
optimisation; R = 3.339 ns (299.52 MHz), G = 1.6695 ns, AXI 10 ns; the AXI domain
asynchronous to R and G (in the image `gen.py`'s max-delay constraints time those
crossings). Scripts kept outside the repository (an `ooc.tcl` of 25 lines: read the file,
`synth_design -mode out_of_context`, the clocks, `opt/place/phys_opt/route/phys_opt`).

| Block, parameters | WNS (setup) | WHS | LUT | FF | DSP | URAM | Block RAM |
|---|---|---|---|---|---|---|---|
| `q2_avg`, AW = 16, RB = 12, RL = 4, ultra/block | +0.370 ns (R) | +0.042 ns | 2229 | 3312 | 4 | 32 | 7 RAMB36 + 1 RAMB18 (headers) |
| `q2_rawcap`, L = 8, AW = 15, RL = 4, ultra | +0.886 ns (G input path; R: +0.975 ns) | +0.039 ns | 231 | 858 | 0 | 16 | 0 |

The worst `q2_avg` path is the forwarding select into the saturating adder (`hit` to the
write data, 9 logic levels); it is the first place to add a stage if the image's placement
is worse than out of context. In the one-chip image, with the averager at AW = 16 and the
raw burst at AW = 15, the two take 48 of the device's 80 URAM; with today's image's 24 URAM
that is 72 (est: the image's envelopes may move to block RAM, `qick2-top.md`). AW = 15 for
the averager saves 16.

### 12.9 Verification

- `check_rtl.py` (q2_avg against `avg_model.py`), three configurations (block RAM with
  RL = 2, EVD = 5; URAM with RL = 4, EVD = 22; full widths 40/64 with RL = 3): per
  configuration 1156 accepted windows, 10 late, 15 out of range, 30 off, 7 ignored, five
  full table/header/status dumps and the consistent in-run row reads (4-7 consistent,
  14-15 retried) all equal to the model; SAT_IN, SAT_ACC (narrow widths), LEN and ABORT
  all exercised. Measured 2026-12-04.
- `check_raw.py` (q2_rawcap against `raw_model.py`), three configurations (URAM AW = 13
  RL = 4, two pages; block RAM AW = 12 RL = 2; URAM AW = 13 RL = 3): 15 captures each
  (full, short over long, late, abort while waiting, abort while writing, one word,
  random), 13,025-21,217 words read through the data region and compared; T0 and STATUS
  checked against the model. All match.
- Mutants (`mutants.py`): q2_avg **19 of 19** caught, q2_rawcap **10 of 10** caught (final
  sources, 2026-12-04). Two q2_avg mutants survived the first run and were bench gaps, not
  equivalent mutants:
  - "P sum wraps instead of saturating": the saturation phase gave each entry 20 ops of
    about 2^35, short of 2^40 in the narrow bench width. It now runs row 1 until P must
    saturate when AP <= 41.
  - "pre-sum not cleared at a first sample": the bench did see it, but the pre-sum
    register had no initial value, so the mutant's log held X and the compare crashed
    instead of reporting a mismatch. The registers now start at zero (as the FPGA does),
    unreadable logs count as a mismatch, and the mutant shows as a carried-over partial
    bin (137 differences).
- Not covered by a mutant yet (from the list in 8.4): "first-shot write turned into an add
  of stale data" (no such path: the table is cleared, the bench compares after clears) and
  "count updated before the data" (the header is committed one clock after its data; a
  mutant that commits it earlier is not in the list).
- Not done: the integrated simulation in `run_core.py` (EVD = 22 against the real
  readout), the emulator model in `qick.qick2.top_emu`, a build in the image, a board run.

## Files

| File | What |
|---|---|
| `slab/sim/qick2_avgcap/sizing.py` | every rate, size and growth number in this note (stdlib only) |
| `slab/sim/qick2_avgcap/decim_filter.py` | CIC + FIR decimation options: droop and alias rejection (numpy) |
| `firmware/qick2/hdl/q2_avg.sv` | stage-1 averager (section 12) |
| `slab/sim/qick2_avgcap/avg_model.py` | its bit-exact model |
| `slab/sim/qick2_avgcap/tb_avg.sv`, `check_rtl.py` | xsim bench against the model (`python check_rtl.py WORKDIR`) |
| `firmware/qick2/hdl/q2_rawcap.sv` | raw ADC burst in UltraRAM (section 12.7) |
| `slab/sim/qick2_avgcap/raw_model.py` | its model |
| `slab/sim/qick2_avgcap/tb_raw.sv`, `check_raw.py` | xsim bench against the model (`python check_raw.py WORKDIR`) |
| `slab/sim/qick2_avgcap/mutants.py` | mutant runs (`python mutants.py WORKDIR avg`, `... raw`) |
