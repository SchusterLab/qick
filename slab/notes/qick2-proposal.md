# QICK II sequencer: proposal (draft 2)

Status: 2026-11-29. Replaces the architecture section of `qick2-sequencer.md` (draft 1)
after reading Sandia's Octet (arXiv:2207.14357, 2305.02311, 2104.00759), FIREQ
(arXiv:2608.29399), the Zurich Instruments command table, the Qblox Q1 sequencer, and the
lab's generator study (`qick2-generator.md` on `lab/qick2-generator`). Nothing here is
built except the generator. Formats and sizes are first drafts, to be fixed by the model
and a simulation, not by this note.

## In one paragraph

Every tone has its own **player**: a small machine with a pulse table, a stored schedule
and a few phase registers, that plays against one absolute clock with no processor in the
loop, a pulse on any clock cycle. A DAC carries one tone or several, chosen when the
firmware is built. Simple feedback (play this or that according to a measurement) is a
table lookup inside the player. A processor (the **conductor**) exists only for what a
table cannot express, and is programmed in C. Everything that does not happen at its
scheduled time sets a sticky flag that records the first fault. The rules are a small
formal model; the emulator and the firmware are both tested against it.

## 1. Tones, channels, kinds

- The unit is a **tone**: one carrier with its own player. Nothing in the design knows
  what a qubit is.
- A **channel** is a DAC and the sum of 1..K tones. K and the channel's **kind** are
  build parameters, set per channel in the configurator:
  - *full-band*: any frequency in the DAC's range, sample computed at the DAC rate;
  - *band-limited*: computed at a lower rate around a set centre, the converter's mixer
    and interpolation doing the rest (cheap; most qubit drives);
  - *multi-tone*: K tones summed (shared feedlines, multiplexed readout drive).
- All kinds take the same table and schedule formats and obey the same timing rules; the
  board description tells the compiler each channel's bandwidth, K and memory depths.

## 2. The player

Three tables per tone, after Octet's three-level structure and the command tables of
Zurich Instruments and FIREQ, but addressed by time and not padded:

| Table | One entry holds | Draft size |
|---|---|---|
| **Pulse table** | frequency (or a parameter slot), phase, gain, envelope address, envelope length and stretch, duration in DAC samples, flat-top hold, which frame to apply, frame increment | ~128 bits, 256 to 4096 entries |
| **Schedule** | pulse index, start time relative to the block's start (clock cycles plus a sub-clock offset in DAC samples) | 32 bits, tens of thousands of entries in UltraRAM |
| **Block table** | a block = a run of schedule entries with a length; then: repeat count, and the next block, either fixed or looked up from result bits | ~64 bits, 256 to 1024 entries |

- **Time.** Each schedule entry carries its own time. Channels are independent: no
  filler entries, no global timeline (FIREQ's shared trigger list and Octet's padding are
  what this avoids). A block is started at an absolute time by a command or by the block
  before it.
- **Rate.** The player reads one schedule entry per clock, so a tone can start a pulse on
  any clock cycle, sustained. Duration is counted in DAC samples (104 ps on the ZCU216),
  and the start has a sub-clock offset; the new generator computes every sample from
  absolute time, which is what makes both possible (to be shown in simulation).
- **Phase.** phase = frequency x absolute time + frame + pulse phase. No accumulator, no
  reset grid. The compiler chooses frequency words so that related tones (a drive and its
  readout, sidebands) are exact; with the integer clock plan this is integer arithmetic.
- **Frames** (from Octet): F persistent phase registers per tone (build parameter,
  default 2). A pulse entry may add an increment to a frame, before or after it plays, and
  names the frame it uses. Virtual-Z gates and Stark-shift corrections are frame
  increments. Without feedback the compiler could fold these into pulse phases; with
  feedback the phase history depends on run-time results, so the registers are needed.
- **Parameter slots:** S registers per tone (default 4) that a pulse entry can name in
  place of its frequency, phase, gain or a time offset. A sweep changes a slot, not the
  tables.
- **Branch in the player** (generalising Octet's trick of OR-ing the result into the gate
  number): a block's "next" may be a small lookup on up to 4 bits of the **result bus**,
  giving up to 16 targets. Active reset, and conditional gates on a few results, need no
  processor. The decision is taken at a fixed time; if a needed result is not valid by
  then, a flag is set.
- **Loops:** a repeat count per block and a chain of blocks; nesting and anything
  data-dependent beyond the lookup belongs to the conductor.
- **Flags**, sticky, per tone: *late* (entry not started at its time), *overlap* (entry
  starts while another plays, if the build forbids it), *stale result* (branch without a
  valid result), *underrun* (ran past loaded data), *clipped* (sum of tones or gain
  saturated). The first fault's time and entry are latched. Octet and FIREQ state no
  behaviour here; Qblox has an underflow flag; none records when.
- **Envelopes:** stored samples with interpolation (the generator study's cubic x4 is
  near exact). Octet's additions-only splines for amplitude and frequency are attractive
  for long shaped pulses and chirps; kept as a later option on a channel kind, with wrap
  and saturation specified, not in the first version.

### 2a. Ramps and generated sweeps (added 2026-11-29 at the lab head's request)

Chirps and parametrically generated sweeps are wanted for spin qubits, atoms and
superconducting qubits alike. They are two different things and both belong in the player.

- **Ramps inside a pulse.** A pulse entry may give a rate for frequency and for gain
  (later: a curvature, which makes chained entries a spline, as in Octet). The player
  advances the value by additions once per clock; no multiplier per parameter.
  - A frequency ramp's phase is defined from the pulse's start: phi0 + f0 tau +
    (rate/2) tau^2. It depends on the pulse's start time and nothing earlier, so the
    phase rule keeps its form.
  - At the end of a ramped pulse the entry says which of two things happens: the tone
    returns to frequency x absolute time (phase-coherent), or the accumulated phase is
    added to a frame (phase-continuous).
  - Cost in the generator (the within-clock part of the quadratic term on 16 lanes) is
    to be measured; ramps may be a property of a channel kind.
  - With the carrier at zero the same mechanism gives voltage ramps on a baseband
    channel.
- **Sweeps generated in the player.** A parameter slot may have a step per loop level:
  value = base + sum over levels of step x that level's counter, updated by addition when
  a block repeats. A slot can stand for a frequency, phase, gain, ramp rate, duration or
  a time offset. Nested sweeps (delay against frequency, say) then run with no processor
  and no reloading, and the tables stay a few entries long. This is the tProc v2 library's
  sweep model (a parameter affine in loop counters) moved into the player.
  - A swept time offset moves every later entry of the block; the late and overlap flags
    apply as usual.

### 2b. From the spin-qubit study (added 2026-11-29; `qick2-spin-needs.md` on `lab/qick2-spin`)

- **Mixing matrix (virtual gates).** Between players and DACs, an optional build-time
  block: each DAC's sample is a weighted sum of several players' samples, aligned to the
  sample, saturating, with a clipped flag. Coefficients are registers. A multi-tone
  channel is the special case of one DAC and weights of one. Size (which players reach
  which DACs) is a configurator choice, since a full matrix at the DAC rate is costly.
- **Predistortion per DAC, after the mixing**, as an optional block on a channel (a short
  filter for bias-tee and line response), so stored waveforms need not be pre-corrected.
- **Sample resolution for start and length is a requirement**, not an option to be
  costed: 10 ns exchange pulses are tuned in steps of one DAC sample.
- **Baseband channel kind:** carrier at zero, holds its last value between pulses, ramps
  with a stated accumulator width so that a long ramp ends exactly on its target.
- **Slots stepped through a stored list** as well as linearly, for calibrated,
  non-uniform sweeps.
- **Bias DACs as players** on the same time base (see the bias study).

## 3. Readout players

The same machine with capture windows instead of pulses.

- Window entries: start, length, weights or boxcar, threshold, which result bit to drive.
- Each result is a record: I, Q, time stamp, window number; the thresholded bit goes on
  the result bus with a "valid from" time.
- Flags: window dropped, overlap, buffer overflow, result overwritten before it was read.
- A window may also request a trace (full-rate samples) into shared trace memory.

## 3a. Bias players (slow precision DACs) (added 2026-11-29; agreed by the lab head for current and future hardware)

Study: `qick2-bias-realtime.md` on `lab/qick2-bias`.

- The slow, high-resolution bias DACs are channels of the sequencer, not software-set
  sources. A **bias player** in the fabric owns their serial bus: a fixed time slot per
  DAC (deterministic update grid), a value register per DAC that ramps by addition in its
  slot, timed set and ramp entries on the absolute time base, values stepped per loop
  level, start by command or trigger.
- A frame is sent only when a value changes, so a static bias causes no bus activity.
- Safety: clip window and slew limit per DAC, settable only from Linux; on stop, abort,
  restart or firmware load every output holds its value; nothing steps to zero. Linux
  and the player hand the bus over only between slots; a write behind the player's back
  sets a flag.
- Flags: late update, value clipped, slew limit hit, bus conflict.
- On today's box: 12 us grid per DAC (83 kHz), ramps to about 20 V/ms (set by the board's
  3 kHz output filter, an estimate). On future hardware the same player with one bus per
  DAC and a common update strobe; the board description states the grid and limits.

## 4. Result bus and conductor

- **Result bus:** a set of bits with valid times, visible to every player. Readout
  players drive some; the conductor drives others.
- **Conductor:** a plain RV32IM core with memory-mapped registers behind a C header
  (`qick2.h`): start block b of tone k at time T; write a slot; read a result record;
  set a result-bus bit valid from time T; wait until T; mailbox to the R5 cores and Linux.
  Standard clang or gcc, no custom instructions (as RISC-Q does).
- The conductor is needed only when the logic is more than a lookup: adaptive
  experiments, decoding, arithmetic on results. It then publishes its decision as
  result-bus bits, and the players branch on them at a scheduled time. Its speed sets how
  soon a computed decision can take effect, never how fast pulses can be played.
- **How many:** one by default; the count is a build parameter. Because fast branches
  are in the players, the one-core-per-qubit question stops being a throughput question
  and becomes "how many independent computations must run at once".
- **Which core:** an established, permissively licensed, already verified core, kept
  behind the header so that it can be swapped (RISC-Q's is a candidate; its maximum clock
  is its attraction). The core's speed on this fabric is to be measured before choosing.

## 5. What the user writes

1. **A declarative sequence** in Python: channels, pulses, what plays when (after,
   with, at), what is measured, what is swept, conditions on results. It compiles to
   tables and blocks, and to a generated conductor program only if needed.
2. **C for the conductor** when the logic is not a sequence.
3. **Raw tables** as the escape hatch.

The stored form of a program is a versioned sequence description in physical units; the
compiler resolves it against a board description (channels, kinds, clocks, depths).

## 6. What is promised to last

The sequence description; the C header's functions and their meaning; the rules (time,
players, result bus, flags) as a Lean model. Table formats, register maps, channel counts,
clock rates and memory sizes are not promised: they are read from the board description.

## 7. What each source contributed, and what is different

| From | Taken | Not taken |
|---|---|---|
| Sandia Octet | three-level tables; branch by result lookup; absolute-time phase; frame registers; splines (later) | fixed 256-bit words; padding every channel; serial loading through one path; undefined late behaviour; user-managed frequency consistency |
| Zurich Instruments | a command table whose entry bundles waveform, phase, amplitude, oscillator; incremental phase | a separate sequencer program that must issue every entry |
| Qblox | per-channel sequencer; run-time flags; "duration alone sets wall time" | a classical core per channel feeding a queue that can underflow |
| FIREQ | wide pulse entries indexed by a play list; duration in DAC samples | one shared trigger timeline; dropped coincident triggers; fixed frequency; no feedback |
| RISC-Q (Maryland) | RISC-V with the standard C toolchain and a header | a processor issuing every pulse; silent late and dropped pulses |
| QubiC (LBNL) | result distribution to the pulse logic | channels fixed per qubit |
| QICK (Fermilab) | generators' and readouts' structure as the baseline; the board and software ecosystem | one processor pushing every pulse |

Not found elsewhere in combination: a flag with time and place for every timing fault; C
with a standard toolchain for the slow path only; a formal model that emulator and
firmware are replayed against; channel kinds chosen in a configurator.

## 8. Path on the ZCU216 (firmware that can be used at each step)

1. **Rules model and emulator.** Lean model of one tone player, the result bus and the
   flags; a Python emulator tested against it. No hardware.
2. **Player in simulation** driving the new generator (`axis_sg_b_v1`); replay against
   the model; a long randomized-benchmarking-with-reset sequence as the throughput test.
3. **Player beside tProc v2 in a lab image, with the tProc as the first conductor.** The
   tProc starts blocks at times and reads flags; existing programs keep working, and a
   channel given a player can be driven at full rate from today's library. First
   board-usable result.
4. **Readout player and result bus**; active reset without the processor.
   In parallel, small and independent: **the bias player** on today's box (simulation,
   then a lab image), with the library changed to hold bias values at start.
5. **RISC-V conductor and `qick2.h`**; the tProc becomes optional.
6. **Declarative front end**, grown from the lab's standard experiments.
7. Channel kinds (band-limited, multi-tone) and the configurator.

Implications for the next hardware generation are tracked in the generator note's
scaling section and in the hardware review.

## 9. Open points

- Pulse entry width against per-play overrides (how much goes in slots).
- Whether two pulses of one tone may overlap (sum) or must not (flag).
- Depth of the result lookup (4 bits proposed) and the timing rule for "valid".
- Streaming refill of schedules for very long experiments (with an underrun flag), or
  only stored schedules at first.
- Sub-clock start: cost in the generator, to be measured.
- The conductor core.
