# QICK II: deterministic Stark phases on many mode frames

Status: 2026-12-21. Design and emulation; no RTL. The lab head (2026-12-21): "Another thing
that's important to get right are propagating phase updates in response to deterministic
stark shifts. This happens a lot in the multimode sample where every sideband performs a
partial Z gate on every mode and subsequent pulses need to account for that deterministic
phase."

Revised the same day to the needs of the multimode measurement code (section 6): reference size
M = 8, a rate per frame, preload, offset and readback; the duration term is now an option.

**Later the same day:** `qick2-one-image.md` recommends *not* building the phase group. Streamed
phases plus 8 frames per tone, updated in the branch arms, give the same phases. This note stays as
the reference for the ledger rule.

Model: `qick_lib/qick/qick2/phase_engine.py`. Checks (both pass): `slab/sim/usecases/phasetrain.py`
(realistic trains) and `phasetrack.py` (branching, back-to-back pulses, several tones). Context: `qick2-usecases.md` (use case U18, gap G16 below).

## 1. The requirement

- M frames, reference size **M = 8**: usually 2-4 modes in a job, 7 calibrated, and one frame for
  the qubit. M is a parameter; M = 12 is costed too.
- All sidebands are on one tone, which picks a frame and a frequency per pulse. The qubit tone
  reads a frame of the same group after the train.
- **Every** pulse adds a calibrated vector to all frames: one constant per (waveform, frame),
  hundredths of a degree to several degrees, both signs, not symmetric. The entry of the pulsed
  mode itself is allowed and is 0 unless calibrated.
- Every frame also runs at its own rate all the time, gaps included (idle phase, synthetic
  detuning). The rate can change from shot to shot (disorder ensembles).
- Per shot: preload, and a software offset on chosen reads. For checks: readback and an offline
  predictor.
- Correct under branching (feedback, active reset, repeat until success), run-time loop counts
  and random orders.
- Trains: 200-400 cycles of 2-4 pulses, 800-1600 pulses per shot, one per 55-75 ns (30-40 G).
  The design also holds at 2 G (3.7 ns): the next pulse sees the update.

Today: 2 frames per tone, one frame increment per pulse entry, frames local to a tone.

### When compile-time tracking is enough

The compiler can fold every accumulated phase into each pulse's phase field exactly when,
for every pulse that reads a mode frame, the set of earlier pulses in the group is fixed
when the tables are written. That holds when all of these are true:
- there is no lookup branch whose arms impart different net vectors on a mode read later
  (arms with equal net vectors are fine);
- every loop count is fixed, and the phase a pulse sees is affine in the loop counters.
  Slot steps can then carry it, but that needs a slot per (pulse, mode) pair: 4 slots per
  tone do not stretch to M = 8;
- there are no random choices (PRNG, `qick2-randseq.md`) and no blocks started by the
  conductor at times or in orders decided at run time;
- every table entry used at several points sees the same accumulated phase at each use.
  Otherwise each use needs its own entry, from 256.

A repeating train of fixed order needs no new hardware: each pulse of the cycle gets a constant
phase step per cycle. That needs a slot per pulse of the cycle (4 per tone), or the order
written out in the schedule. The hardware ledger is for long orders that do not repeat,
branches inside or before the train, and rates that differ per shot.

Active reset, repeat until success, conditional sidebands and random benchmarking all
break the first or third condition. `phasetrack.py` shows the size of the error: tracking
along the "every measurement gave 0" path gets **587 of 600** frame reads wrong in a run
where 38 of 78 measurements gave 1.

## 2. Options

| | (a) per-tone bank + update table + broadcast | (b) shared phase accumulator, all tones | (b') **phase group** (recommended) | (c) conductor tracking | (d) rate-based frames |
|---|---|---|---|---|---|
| What | each tone holds M frames; each pulse entry points at an M-vector in a phase-update table; increments broadcast to other tones' banks for modes driven elsewhere | one block holds the M frames; every tone sends its starts; every tone reads from it | (b) restricted to a build-time set of tones that share modes; placed after the dispatchers, in the wave-word path | the conductor knows each branch outcome and writes frames with timed writes | frame = rate x time + increments |
| Correct under branching | locally yes (records in order). Across tones only if broadcasts are merged in start-time order, i.e. the same machine as (b') duplicated per tone | yes: it sees starts in true time order | yes, by construction: it sees what the players actually started | yes if every branch goes through the conductor | only for continuous drifts; does not express "this pulse imparted this" |
| Next pulse sees the update | yes in the tone; across tones needs the time-ordered merge | next cycle | **next cycle**, in the tone and across tones of the group | no: 390 ns per pushed command (board); M = 8 writes per correction = 3.1 us | - |
| Cost | (b') x N per tone, plus broadcast wiring | one adder tree with 16 inputs per lane, and vectors routed from every tone to one place: the congestion that already fails x16 | per group: section 4 | software only, but the rate falls short of one vector per 3.7 ns per tone by about 100x | one multiplier per read |
| Verdict | dominated by (b') | only if one group must span all 16 tones | **use** | only for slow, rare corrections | included in (b'), as an addition per cycle instead of a multiplier |

### Why (b') and where it sits

- The players' dispatchers already start pulses in true time order, including late
  ones, which are flagged.
- The phase group taps each tone's start event: tone, pulse index, frame read, flags. It does this between the player and the generator, as sideband (tuser)
  bits on the wave word. It adds the frame to the start phase before the generator.
- The players' sequencers (expander, lookups, emitter) are **untouched**. The x16 build
  fails timing in the sequencer (`u_player11`), and this block stays out of it.
- Branches, loops of any count, PRNG choices and conductor-started blocks all reach the
  group as the pulses they produced, so there is nothing to track in software.

## 3. Rule (as modelled; `phase_engine.py`)

State: bank B (M frames, 32-bit turns), rates w (M, 32-bit turns per G cycle), offsets O (M).
In every cycle t:

1. If a started entry has the **load** flag: B, w and O take the values prepared in shadow
   registers. The first pulse of a shot carries the flag, so the load is on the pulse grid and
   needs no conductor timing.
2. A pulse that **reads** frame m plays with `B[m]`, plus `O[m]` if its entry has the **offset**
   flag. O is not part of the ledger; it touches that read only.
3. `B[k] <= B[k] + w[k] + sum of C[tone][row][k]` over the pulses started in this cycle.

This is the software ledger rule (play at `phase[mode]`, then `phase[j] += c[j, pulse]`) with
the diagonal allowed. Pulses that start in the same cycle do not see each other's increments.

**Idle rate without a multiplier.** The rate is added in every cycle, like a phase accumulator,
instead of forming rate x time when a frame is read. It therefore holds in gaps and during
pulses of any length, and it needs no time stamp per frame.
- `w + sum of C` is formed one stage earlier, so the loop `B <= (load ? P : B) + S'` stays a
  2-input 32-bit add per frame.
- Cost: one 32-bit add and two registers (active, shadow) per frame: 256 LUT and 512 FF for
  M = 8, no DSP.
- Step 0.125 Hz (537.6 MHz / 2^32); the rounding error stays below 0.03 degree over 1 ms.

**Per-shot values.** The conductor writes the shadow registers during the previous shot: 24 words
(B, w, O for M = 8), about 9 us at the measured 390 ns per pushed command. If nothing is
written, the load repeats the previous values. The RTL needs a flag for a load that arrives in
the middle of a write.

**Fock-dependent phases.** If the state is known when the program is written, an entry can point at
another row of C. What remains goes into the software offset.

**Qubit tone.** Any tone of the group can read any frame, with or without adding vectors itself.
A tone that only reads needs no table.

**Readback.** A snapshot of the bank at a chosen cycle, read over AXI. `PhaseGroup.resolve` is the
offline predictor: from a list of starts (emulated, or logged) it returns every phase played
and the bank at the snapshot, bit for bit what the RTL must give.

**Latency.** The block runs a constant few cycles behind the dispatchers. The wave words wait the
same constant, which each tone's time offset (`T_OFF`) absorbs.

**Pulse entry.** Frame index (3 bits for M = 8, 4 for 12), and read, offset and load flags. The row
of C defaults to the pulse index.

### The duration term: a build option, off

The first version had increment = constant + rate x duration. The multimode calibrations hold
one constant per waveform and no length dependence, and the idle rate now covers phase that
grows with time. The term costs M DSPs and doubles the tables per updating tone. It is only
needed when a sideband's length changes at run time, over more lengths than there are free rows,
and its Stark phase matters after a branch. A swept length in the usual case is a table row per
length, or a row rewritten between points. The model keeps the term (`R`) and the "before" flag
that goes with it.

## 4. Cost (est, `phase_engine.cost_estimate`; XCZU49DR: 425k LUT, 851k FF, 1080 RAMB36, 4272 DSP)

| Group (rates, preload, offset, snapshot included) | LUT | FF | RAMB36 (256 rows) | DSP |
|---|---|---|---|---|
| **M = 8**, one tone adds, two read (sidebands + qubit) | 1.3k (0.3 %) | 2.5k (0.3 %) | 4 | 0 |
| M = 12, same | 1.8k | 3.5k | 6 | 0 |
| M = 8, three tones add and read | 2.0k | 3.7k | 12 | 0 |
| M = 12, three tones add and read | 2.8k | 5.2k | 18 | 0 |
| Duration term, per adding tone | - | - | + 4 (M = 8), + 6 (M = 12) | + 8, + 12 |

- With 64 rows the tables fit LUT RAM: M = 8 is 1.5k LUT, M = 12 is 2.2k LUT, no block RAM.
- These are primitive counts, not synthesis. Treat the LUT figures as lower bounds: a group over
  many tones adds routing that is not counted.
- None of it is in the sequencer. The risk is in fit, not in the failing path.

## 5. Emulation (all pass)

### Realistic trains (`python slab/sim/usecases/phasetrain.py`)

M = 8: seven modes with all sidebands on one tone, and the qubit frame. One pulse per 30 G
(55.8 ns), 2800 per shot, six shots per case. The qubit tone's first pulse loads the group; its
last pulse reads the qubit frame plus a software offset. Vectors are 0.01-6 degrees with both
signs and a non-zero diagonal; rates are up to +-50 kHz. Preload, rates and offset differ from
shot to shot. All numbers are made up.

| Case | Pulses | Phases compared | Worst difference | Bank readback, worst |
|---|---|---|---|---|
| ordered: 7-pulse cycle x 400 | 16812 | 16806 | 0.0035 deg | 0.0031 deg |
| random order, 2800 pulses | 16812 | 16806 | 0.0034 deg | 0.0034 deg |
| 200 cycles, readout, conditional sideband on 1 (that path is 41 G longer), 200 cycles | 16822 | 16810 | 0.0035 deg | 0.0031 deg |

- The reference is the ledger rule in floating-point degrees, on the circuit replayed from the
  measured bits. The started pulses match that circuit exactly, and no flags are set. The
  remaining difference is mostly the rounding of the rate word (limit 0.02 deg).
- Ledgers with one error are caught: no idle rate, no diagonal and transposed matrix each put
  more than 98 % of the reads off; no preload, all of them; no software offset, exactly the six
  reads that use it.
- A compile-time ledger that assumes bit 0 is off by up to 3 degrees on 5604 of 16806 reads.
- The random order is the same in all six shots: it fills 2800 of the 4096 schedule entries. A
  new order per shot needs the generated sequences of `qick2-randseq.md`, not tested here.

### Branching and back-to-back pulses (`python slab/sim/usecases/phasetrack.py`)

M = 12, with the duration term switched on. Program: 40 shots, M = 12 modes. Each shot:
- block A: x90, then a sideband to each of the 12 modes, back to back at 2 G;
- block B: a sideband whose length is swept shot by shot (slot; rate x length) and read
  "before";
- measure (the readout drive is in the group too). On 1: a conditional sideband and x90,
  then measure again (repeat until success, 0-5 times per shot, mean 0.95). On 0: a closing
  block, then the next shot.

C and R are random calibrated vectors (32-bit; rates up to 2^20 per sample).

| Case | Pulses | Pulses reading a mode frame | Pulse list = intended circuit | Frames = exact | Flags |
|---|---|---|---|---|---|
| 1 tone (sidebands, gates on one tone; readout) | 834 | 638 | yes | 638 / 638 | none |
| 3 tones (sidebands 0-5 on A, 6-11 on B one cycle apart, gates on Q, readout) | 914 | 678 | yes | 678 / 678 | none |

What is checked:
- **The pulse list.** The emulated pulse list (after the players' lookups on the measured
  bits) equals the program replayed independently in Python from the same bits.
- **The frames.** Each frame the group model gives equals the phase computed gate by gate
  on that circuit: the sum of every earlier pulse's increment. The two implementations are
  written separately.
- **Cross-tone cases.** In the 3-tone case, 520 reads come one cycle after another tone's
  pulse, and 80 start in the same cycle as another tone's pulse.

The check has teeth:
- **Mutants** of the exact model are each caught by hundreds of reads:
  - dropping the rate term: 638 / 677 reads differ;
  - updates three cycles late, which is too slow for 2-G back-to-back: 520 / 480 reads differ;
  - ignoring "before": 40 / 80 reads differ.
- **Compile-time tracking** along the all-zero path gets 587 of 600 reads wrong.

Not checked: RTL (none yet); the shadow-register writes and their timing; PRNG-driven sequences.
The emulator produces the starts, and the group model is applied to them afterwards.

## 6. Lab practice

From the owner of the multimode measurement code:

- The software ledger keeps a phase per mode. A pulse plays at `phase[mode]`, then every other
  mode gets `c[j, pulse]`. The matrix is constant per waveform. The diagonal is skipped in one
  ledger and used in another.
- Idle phase is separate, rate x time, and is also used for synthetic detuning.
- Repeating orders are handled with a constant phase step per cycle. Other orders are
  precomputed in Python.
- The final qubit pulse gets a correction computed from the whole train, per prepared Fock state.
- Trains have no branches inside today. Active reset comes before the ledger starts, and
  parity-dependent pulses come after it on the qubit tone.
- Two-mode encodings keep a ledger per pair. One group covers this: rows with zeros for the other
  pairs.

So today's repeating trains do not need the hardware. It adds random and non-repeating orders at
full depth, branches inside a train, and per-shot disorder with phase-sensitive readout.

## 7. Decisions for the lab head

1. **Phase groups as a build option** (tones x frames per group), with the block after the
   dispatchers. Recommended: one group of M = 8 with the sideband and qubit tones.
2. **M = 8 or 12.** 8 covers the seven calibrated modes and the qubit frame, with none spare. 12
   costs about 0.5k LUT and 2 RAMB36 more.
3. **Duration term**: recommended off.
4. **Table depth**: 256 rows in block RAM, or 64 in LUT RAM. Recommended: 256, matching the pulse
   table.
