# QICK II: one image per board

Status: 2026-12-23. The PL memory has been measured (`qick2-ddr-bench.md`) and the streaming hardware
exists as RTL (`qick2-stream-rtl.md`); the numbers below are corrected to both. The rest is design and
emulation. The lab head (2026-12-21): "We shouldn't have to
change the firmware for each experiment". Rule used here: one image per board. An experiment is a
program plus data; RISC-V programs, tables, waveforms and streams are data. A block goes in only if
many experiments need it.

Model: `qick_lib/qick/qick2/stream.py`. Checks: `slab/sim/usecases/streaming.py` (6/6 pass).
Labels: **measured**, **emulated**, **est**. G = 537.6 MHz (1.860 ns).

## Short answer

- Streaming pulse records from board memory, on top of today's tables, removes the sequence-length
  limit. It replaces both the random-entry generator and the phase group.
- 16 channels each play 1e5 random gates at one per 3.7 ns, 1 byte per gate (emulated).
- **Bandwidth limit: 6.0 GB/s from the PL memory (measured, with writes going on)**, for all channels
  together. 16 channels underrun at one pulse per 1.9 ns with 1-byte records and below 11 ns with
  4-byte records (emulated); with 8-byte records plan on 22 ns or slower.
- Of 24 use cases, 11 pass, 11 pass with a stated limit and 2 fail (section 4).
- **It does not fit with 16 channels as designed.** The estimate is 93 % LUT, and the reference
  build already misses timing at 77 %. Either 12 full-rate channels (est 73 %), or the player and
  generator must shrink by about 23 % per channel.

## 1. The architecture

| Mechanism | In? | Reason |
|---|---|---|
| Tables, loops, lookups, slots, conductor (as built) | yes | sweeps, short sequences, branches |
| **Sequence streaming** (section 2) | yes | U3-U7, U14, U18, U24, any compiled circuit |
| **Readout bits wired to every player** | yes | U8-U11, U14, U18, U22; today they reach players only through the conductor |
| **8 phase frames per tone** (now 2), with "set" as well as "add" | yes | virtual Z on several qubits or modes after a branch |
| Phase group (`qick2-phasetrack.md`) | **no** | streamed phases plus frame updates in the branch arms give the same phases (check `frames`) |
| Random entry select (`qick2-randseq.md`) | **no** | streaming covers it at 1 byte per gate |
| Constant segments | yes | flat pulses of any length, no memory |
| Interpolated envelopes, rate 1-16 per pulse (cubic) | yes | 4-16 times less memory |
| Hardware gain and frequency ramps | **no** | about 9.5k LUT per channel (est), 36 % of the device for 16. Ramps and chirps become interpolated envelopes |
| Sample-exact starts | **no** | about 4k LUT per channel (est). Sub-clock edges become up to 16 stored variants of an edge |
| Result logic (parity, majority over readout bits), two thresholds per readout | yes | U9, U17; under 1k LUT (est) |
| DMA of result bits, records and raw capture to PS memory | yes | U3, U9, U20, U22 |
| Two ADCs with 8 decimated tones each, two with a full-band readout | yes | U9, U17 |

**Why the phase group drops out.** Every phase that does not depend on a measurement can be computed
before the run and carried in the record. Only a branch changes it, by a known vector. Each arm
applies that vector with zero-gain entries, one frame per G cycle (8 frames: 15 ns). Every tone
sees every readout bit, so each tone updates its own frames; no tone needs another's.

**Phase and clocks.** The converter phase changes with every bitstream load. With one image loaded once
per power-up, it is calibrated once. The image must meet timing at the fastest clock any setup uses.

## 2. Streaming

A block-table entry can be a **stream block**. Its length and entries come from memory instead of
the schedule table; its repeat count and its next block work as for any other block. Each iteration
plays one *segment*: an 8-byte header (pulse count, length, format) and its records.

| Format | Bytes | Fields |
|---|---|---|
| GRID8 | 1 | pulse index on a fixed step; 255 = no pulse |
| SHORT32 | 4 | pulse index, time since the previous pulse (8 bits), phase (16 bits, 0.005 deg) |
| FULL64 | 8 | pulse index, start (16 bits), sub-clock offset, one 32-bit override: phase; gain and phase; or frame increment |

Frequency, envelope, length and frame come from the pulse table (256 entries), so slot sweeps also
work on streamed pulses. The format can change per segment.

Per channel: a 16 KB ring in on-chip memory, filled in 1 KB bursts; an unpacker (one record per G
cycle); small header and record queues. A 16-entry table of stream addresses is written by the
conductor or the PS, so each shot can play a new sequence.

### Bandwidth needed (GB/s)

| Pulse spacing | 1 channel: 1 / 4 / 8 B | 16 channels: 1 / 4 / 8 B |
|---|---|---|
| 3.7 ns (2 G) | 0.27 / 1.08 / 2.15 | 4.3 / **17.2** / **34.4** |
| 10 ns | 0.10 / 0.40 / 0.80 | 1.6 / **6.4** / **12.8** |
| 20 ns | 0.05 / 0.20 / 0.40 | 0.8 / 3.2 / **6.4** |
| 55 ns | 0.02 / 0.07 / 0.15 | 0.3 / 1.2 / 2.3 |

Bold: more than the PL memory sustains.

### Bandwidth available

| Memory | Peak | Sustained | Basis |
|---|---|---|---|
| PL DDR4, 32 bit, 2666 MT/s | 10.67 GB/s | **6.0 GB/s with writes going on** | **measured** on a board (`qick2-ddr-bench.md`): 6.0 GB/s ran clean, 6.3 GB/s underran twice |
| PS DDR4, 64 bit, 2400 MT/s | 19.2 GB/s | 12.0 GB/s modelled | width and rate from a public listing [2]. A published test on a similar board measured at most 13.7 GB/s over several fabric ports, and about 75 % of peak at best [3]. Shared with Linux |

- **The PS memory has not been measured.**
- PL memory, **measured**: 1.0 to 1.2 us latency under load, 3.1 us longest wait. The model's settings
  now give these. Before the measurement it assumed 0.5 us latency.
- Refresh stops the memory for 350 ns every 7.8 us (8 Gb parts) [4]; the model uses 400 ns.
- The PS figures (2 us latency, another master for 5 us per 100 us) are still assumptions.
- **Streams go in the PL memory, captures in the PS memory.** One raw ADC capture is 4.3 GB/s;
  together with 16 channels of RB it would exceed the PL memory.
- **Ring depth.** The longest wait measured is 3.1 us: 6.7 KB at the highest single-channel rate,
  2.15 GB/s. 16 KB is enough, also for the 4.5 us waits of the harder RTL simulation.
- **Before a shot.** Filling 16 rings takes 42 us; 2 KB each, enough to start, takes about 5 us. Short
  sequences repeated faster than that belong in the tables.

### Underruns

A record or header that arrives too late sets a sticky underrun flag, with the first fault's time
and record number. A pulse that starts late also sets the late flag. No pulse is dropped or moved
silently. The conductor should start a shot only when every ring reports ready.

### Loops, branches and feedback

| Case | What happens |
|---|---|
| Loop over shots | the head block of each shot reopens the stream while the qubit relaxes |
| Short conditional pulse, then the same continuation (reset, correction) | arms come from the tables; the stream just waits. **No refill, no flush** |
| Arms with different phases afterwards | frame updates in the arm (above) |
| Arms with different long continuations | each arm starts with entries from the tables (its *head*) while its own stream is fetched |
| Repeat until success | the repeated part is a table block |

**Fallback to tables, not prefetch of both arms.** Prefetching both needs a second ring per channel
and still covers only two arms. Emulated head length that always covered the refill, with the measured
memory: **5.7 us (3072 cycles) on 1 channel, 7.6 us (4096 cycles) with 16 branching together** (5.7 us
for both before the measurement). At 3.7 ns per pulse the 16-channel head is 2048 of the 4096 schedule
entries. So two different arms fill the table at full rate, with no room for anything else; five fit
at 10 ns. A shorter head raises the underrun flag; it never plays a wrong pulse silently.

The branch decision itself is unchanged: 24 G (45 ns) before the block's end, on up to 4 bits.

## 3. Emulation (`python slab/sim/usecases/streaming.py`)

The unchanged player model runs in lockstep with the ring, unpacker and shared memory.

| Check | Result |
|---|---|
| `rb1`: 1e5 random gates at 3.7 ns, then a recovery pulse | every gate and time exact, no flag; ring never below 14.2 of 16.4 kB |
| `rb16`: the same on 16 channels, independent sequences, 4.3 GB/s | 16/16 exact, no flag; ring never below 13.5 kB |
| `train`: 7 modes, 2800 pulses per shot at 55.8 ns, new random order every shot, phases from the software ledger | 16800 pulses exact, phase error under 1e-7 deg |
| `branch`: stream, readout, two arms with different streams | correct with a 5.7 us head (1 channel) or 7.6 us (16); the underrun flag fires with short heads |
| `frames`: streamed train with 10 branches per shot, conditional sideband, unequal arms, idle rates; a qubit tone reads its own frame at the end | 12353 pulses, phase error under 1e-6 deg on both tones; without the frame updates 9545 are wrong |
| `limit`: 16 channels, 9.3 ms, 3 seeds | table below |

Fastest spacing that 16 channels sustain, all at once:

| Format | PL memory (as measured) | PL at 75 % | PS memory |
|---|---|---|---|
| 1 B | 3.7 ns (fails at 1.9) | 3.7 ns | 1.9 ns |
| 4 B | 11.2 ns (fails at 9.3) | 9.3 ns | 7.4 ns |
| 8 B | 20.5 ns (fails at 18.6) | 18.6 ns | 13.0 ns |

- The 8-byte PL figure needs 6.3 GB/s, a rate at which the board underran twice. **Plan on 22.3 ns
  (5.7 GB/s).**
- The full player model at 1 B per 1.9 ns flags after 93 us of play; the fast model used for this
  table says 114 us.
- Fewer channels go faster in proportion: 8-byte records at 3.7 ns run on two channels.

Not modelled here: clock crossings and RTL timing (both in `qick2-stream-rtl.md`), and the real
controller's scheduling.

## 4. Use cases on this one image

Numbers as in `qick2-usecases.md`. No build options. Channel count is 12 or 16 (section 5).

| # | Use case | Uses | Verdict |
|---|---|---|---|
| U1 | Parallel 1Q calibration | tables, slots | **pass** |
| U2 | Simultaneous 2Q calibration | tables, slots, interpolated flux pulses | **limit**: sub-clock edges as stored variants; crosstalk and predistortion compiled into the waveforms |
| U3 | RB, simultaneous RB | GRID8 | **pass**: 16 channels at 3.7 ns; 4 GiB holds about 2600 different 16 x 1e5 sets |
| U4 | XEB, cycle benchmarking | GRID8, SHORT32 | **limit**: at 3.7 ns gates must come from 255 table entries; an arbitrary phase per gate on 16 channels needs 11.2 ns |
| U5 | GST | tables | **pass** |
| U6 | Pauli twirling, randomized compiling | streams | **limit**: as U4 |
| U7 | Dynamical decoupling | tables | **pass** |
| U8 | Active reset, repeated readout | readout bits to players | **pass** |
| U9 | QEC cycles | bits, result logic, result DMA, frames | **limit**: 16 result bits on the bus, 4 per decision or a derived bit; number of qubits set by channels and readout tones |
| U10 | Decoder in the loop | conductor writes decision bits | **limit**: only decoders that run in time on the conductor or PS. No hardware decoder |
| U11 | Feed-forward, teleportation | bits, frames | **pass**: 87 ns from window end in the model, converters not included |
| U12 | Adaptive estimation | conductor, slots | **pass** |
| U13 | Continuous-measurement feedback | - | **FAIL**: no path from the readout stream to a drive parameter |
| U14 | Bosonic codes, optimal control | interpolated envelopes, bits, frames | **limit**: unique waveforms per channel up to 1.9 us at full bandwidth, about 4 us at 100 MHz, about 8 us at 50 MHz (est) |
| U15 | Predistortion, crosstalk compensation | - | **FAIL** in real time. Compiled into waveforms it works where the sequence is known; tails that outlast a pulse are not corrected across branches |
| U16 | Spin qubits | constants, interpolated ramps, streams | **limit**: 16 variants per edge for sample resolution; one ramp up to 30 us; virtual gates compiled |
| U17 | Multiplexed readout | multi-tone envelope on one DAC, 8 tones per ADC | **limit**: two multiplexed ADCs; one tone's amplitude or frequency changes only by a new envelope |
| U18 | Many sideband frames, Stark phases | FULL64 phases, 8 frames | **limit**: 8 frames per tone; a conditional arm needs 1 G per updated frame and its own table entry per branch point (about 100) |
| U19 | Chirps, adiabatic passage | interpolated complex envelopes | **limit**: one envelope per sweep rate; about 15 us at up to +-150 MHz (est) |
| U20 | Traces, photon emission | DMA, averager | **limit**: two raw ADC streams at once, not eight |
| U21 | Floquet, long drives | constant segments | **pass** |
| U22 | Restless, fast repetition | bits, result DMA | **pass** |
| U23 | On-board closed-loop calibration | conductor | **pass** |
| U24 | Large sweeps | slots, streams (gain and phase lists) | **pass**; non-uniform frequency or length lists by conductor slot writes |

**What fails, plainly:**
1. Continuous-measurement feedback (U13).
2. Real-time predistortion and crosstalk matrices (U15).
3. Inside passing rows: a hardware-speed QEC decoder; unique wideband waveforms longer than 1.9 us;
   raw capture on more than two ADCs; arbitrary phases on all 16 channels at the full gate rate;
   more than two different long continuations after a branch at the full gate rate.
4. The decision cycle stays above 10 ns. Streaming does not change it.

## 5. Cost (est; ZU49DR: 425k LUT, 851k FF, 1080 RAMB36, 80 URAM, 4272 DSP)

| | LUT | RAMB36 | URAM | DSP |
|---|---|---|---|---|
| x16 reference build (measured, WNS -0.167 ns) | 327k (77 %) | 415 (38 %) | 72 (90 %) | 914 (21 %) |
| Streaming, 16 channels (reader, ring, unpacker, override) | +14.4k | - | +16 | - |
| PL memory controller, arbiter, distribution | +16.5k | +26 | - | - |
| Readout bits to players, result logic, second threshold | +2.2k | - | - | - |
| 8 frames per tone with set | +2.4k | - | - | - |
| Constant segments | +0.8k | - | - | - |
| Cubic interpolation on 16 tones | +12.8k | - | - | +2048 |
| Envelopes: 1024 words in block RAM on every tone | - | +200 | -72 | - |
| Readouts: two of the four become 8-tone | +11.3k | +14 | - | +130 |
| Capture, averager, result DMA | +6k | +24 | +16 | +4 |
| **Total, 16 channels** | **393k (93 %)** | 679 (63 %) | 32 (40 %) | 3096 (72 %) |
| **Total, 12 channels** | **312k (73 %)** | 527 (49 %) | 28 (35 %) | 2368 (55 %) |

Measured since (`qick2-stream-rtl.md`): streaming +13.3k LUT and 65 RAMB36 instead of the UltraRAM; controller and
distribution +16.0k LUT, 25.5 RAMB36. Eight frames with rates and prepared values: +966 LUT per tone, 15.5k for 16
(`qick2-frames.md`), not the 2.4k of the table, which had no rates and no prepared values.

The other increments are code-level estimates, uncertain by perhaps 30 %, not synthesis. The channel cost (18.5k
LUT for player and generator) is the reference build's total less its other blocks.

**What has to give:**
- **LUT is the limit.** Reaching 75 % with 16 channels means removing 74k LUT: about 4.7k of the
  20.4k per channel.
- **12 full-rate channels** gets there without a redesign. Whether 73 % meets timing is unknown.
- **A leaner player** is the way back to 16. It measured 11.4k LUT in a routed design. Streaming and
  the dropped ramps make some of its features candidates to cut. No saving has been measured yet.
- **Envelope memory moves from UltraRAM to block RAM, and drops from 4096 to 1024 words** on nine
  channels. Interpolation makes up for it, except at full bandwidth. The other seven gain (512 now).
- **Timing risk: medium to high.** The stream header feeds the block length into the sequencer, where
  the reference build fails. The rest sits outside it.

## 6. Decisions for the lab head

1. **12 full-rate channels now, or 16 after slimming the player?** Recommended: slim the player first
   and synthesise it with the stream block; fall back to 12 if it stays above about 7k LUT.
2. **Accept the two failures** (continuous feedback, real-time predistortion)? Recommended: yes.
   Predistortion is the one more setups could come to need.
3. **Drop the phase group, the random generator and hardware ramps** in favour of streaming, 8 frames
   and interpolation? Recommended: yes. This reverses the recommendation in `qick2-phasetrack.md`.
4. **Envelopes at 1024 words per channel** with interpolation: enough for the optimal-control pulses?
5. **Readout mix**: two 8-tone ADCs and two full-band ones, or another split? It is fixed in the image.

**Decided 2026-12-23:** decision 2, yes, both left out for now. Decision 5, one qubit per ADC for now:
four ADCs with one single-tone readout each, no 8-tone readouts. That removes the 8-tone line of the
cost table (11.3k LUT, 14 RAMB36, 130 DSP), so the totals become about 382k LUT (90 %) for 16 channels
and 301k (71 %) for 12, before slimming the player; 75 % with 16 channels then needs about 4k LUT less
per channel. U17 (multiplexed readout) is not supported by this image, and the number of qubits read
at once (U9) is limited to four. Decision 1: slimming has started on `lab/qick2-slim-player`.

Done since: the PL memory measurement (`qick2-ddr-bench.md`), the slim player and generator
(`qick2-slim-player.md`), the streaming RTL (`qick2-stream-rtl.md`, ran on a board), stream addresses from the
conductor (same note), 8 frames with set, rates and prepared values (`qick2-frames.md`), readout bits to every
player with the result logic (`qick2-bits.md`). Next: constant segments, interpolation.

## Sources

1. [A Benchmarking Platform for DDR4 Memory Performance in Data-Center-Class FPGAs](https://arxiv.org/abs/2501.15582)
   (read; best case, mixed sequential traffic).
2. [ZCU216 kit listing](https://makerselectronics.com/product/zynq-ultrascale-rfsoc-zcu216-evaluation-kit/)
   (from a search summary, not checked against the board).
3. [Unexpected Diversity: Quantitative Memory Analysis for Zynq UltraScale+ Systems](https://pure.manchester.ac.uk/ws/files/137731499/FPT19_paper_14.pdf)
   (read; ZCU102).
4. [Understanding and Mitigating Refresh Overheads in High-Density DDR4 DRAM Systems](https://people.ece.cornell.edu/martinez/doc/isca13-mukundan.pdf)
   (values from a search summary).
