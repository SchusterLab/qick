# QICK II: deterministic Stark phases on many mode frames

Status: 2026-12-21. Design and emulation; no RTL. The lab head (2026-12-21): "Another thing
that's important to get right are propagating phase updates in response to deterministic
stark shifts. This happens a lot in the multimode sample where every sideband performs a
partial Z gate on every mode and subsequent pulses need to account for that deterministic
phase."

Model: `qick_lib/qick/qick2/phase_engine.py`. Check: `slab/sim/usecases/phasetrack.py`
(passes). Context: `qick2-usecases.md` (use case U18, gap G16 below).

## 1. The requirement

- M modes (10-20), each with a phase frame. Modes are driven through sidebands on one tone,
  or from several tones or DACs.
- **Every** pulse (sideband, qubit gate, readout drive) adds a calibrated vector of M phase
  increments, a partial Z on every mode, to all M frames. A later pulse that addresses
  mode m adds frame m to its phase.
- Some increments depend on the pulse's duration (a Stark shift times a swept length), so
  increment = constant + rate x duration.
- The accumulated phase must be right under branching (feedback, active reset, repeat
  until success), loops with run-time counts and random sequences.
- Pulses run back to back at 2 G (3.7 ns): the pulse after the next must see an update.

Today: 2 frames per tone, one frame increment per pulse entry, frames local to a tone.

### When compile-time tracking is enough

The compiler can fold every accumulated phase into each pulse's phase field exactly when,
for every pulse that reads a mode frame, the set of earlier pulses in the group is fixed
when the tables are written. That holds when all of these are true:
- there is no lookup branch whose arms impart different net vectors on a mode read later
  (arms with equal net vectors are fine);
- every loop count is fixed, and the phase a pulse sees is affine in the loop counters.
  Slot steps can then carry it, but that needs a slot per (pulse, mode) pair: 4 slots per
  tone do not stretch to M = 12;
- there are no random choices (PRNG, `qick2-randseq.md`) and no blocks started by the
  conductor at times or in orders decided at run time;
- every table entry used at several points sees the same accumulated phase at each use.
  Otherwise each use needs its own entry, from 256.

Active reset, repeat until success, conditional sidebands and random benchmarking all
break the first or third condition. The check below shows the size of the error: tracking
along the "every measurement gave 0" path gets **587 of 600** frame reads wrong in a run
where 38 of 78 measurements gave 1.

## 2. Options

| | (a) per-tone bank + update table + broadcast | (b) shared phase accumulator, all tones | (b') **phase group** (recommended) | (c) conductor tracking | (d) rate-based frames |
|---|---|---|---|---|---|
| What | each tone holds M frames; each pulse entry points at an M-vector in a phase-update table; increments broadcast to other tones' banks for modes driven elsewhere | one block holds the M frames; every tone sends its starts; every tone reads from it | (b) restricted to a build-time set of tones that share modes; placed after the dispatchers, in the wave-word path | the conductor knows each branch outcome and writes frames with timed writes | frame = rate x time + increments |
| Correct under branching | locally yes (records in order). Across tones only if broadcasts are merged in start-time order, i.e. the same machine as (b') duplicated per tone | yes: it sees starts in true time order | yes, by construction: it sees what the players actually started | yes if every branch goes through the conductor | only for continuous drifts; does not express "this pulse imparted this" |
| Next pulse sees the update | yes in the tone; across tones needs the time-ordered merge | next cycle | **next cycle**, in the tone and across tones of the group | no: 390 ns per pushed command (board); M = 12 writes per correction = 4.7 us | - |
| Cost | (b') x N per tone, plus broadcast wiring | one adder tree with 16 inputs per lane, and vectors routed from every tone to one place: the congestion that already fails x16 | per group: section 4 | software only, but the rate falls short of one vector per 3.7 ns per tone by about 100x | one multiplier per read |
| Verdict | dominated by (b') | only if one group must span all 16 tones | **use** | only for slow, rare corrections | as an option inside (b') for drifts; the duration term covers Stark shifts during pulses |

### Why (b') and where it sits

- The players' dispatchers already start pulses in true time order, including late
  ones, which are flagged.
- The phase group taps each tone's start event: tone, pulse index, duration, mode read,
  before/after. It does this between the player and the generator, as sideband (tuser)
  bits on the wave word. It adds the frame to the start phase before the generator.
- The players' sequencers (expander, lookups, emitter) are **untouched**. The x16 build
  fails timing in the sequencer (`u_player11`), and this block stays out of it.
- Branches, loops of any count, PRNG choices and conductor-started blocks all reach the
  group as the pulses they produced, so there is nothing to track in software.

## 3. Rule (as modelled; `phase_engine.py`)

- Bank B: M frames, 32-bit turn fractions.
- In cycle t, each pulse e that a tone of the group starts reports (tone, pulse p,
  duration d in samples). Its increment is
  `inc_e[k] = C[tone][p][k] + R[tone][p][k] x d` (mod 2^32). C is the constant table; R is
  the optional rate table, per DAC sample.
- A pulse that reads mode m gets `B_t[m]` (every earlier start in the group), plus its
  own `inc_e[m]` if its entry says "before". Pulses starting in the same cycle on different
  tones do not see each other's increments; while they overlap, the calibration states what
  each imparts.
- `B_{t+1} = B_t + sum of the cycle's inc_e`.
- In RTL the whole block runs a constant few cycles behind the dispatchers (table read,
  rate multiply, adder tree). The generators' wave words wait the same constant, which each
  tone's time offset (`T_OFF`) absorbs. Only the loop `B <= B + S` must close in one cycle:
  M parallel 2-input 32-bit adds, with S summed in the previous stage. That is easy at
  537.6 MHz.
- The pulse entry needs a mode index (5 bits) and a before/after bit. The C/R row defaults
  to the pulse index, so there is no new pointer field. The 240-bit wave word passes them
  as tuser bits; the generator ignores them.

Additions the design needs (not yet modelled):
- a **set/zero** entry flag that loads the bank from a row instead of adding, so every shot
  starts from known frames;
- **phase-only entries**: zero-gain entries that do not drive the generator but impart R x d.
  These cover state-dependent shifts in a known branch, e.g. chi x idle time in the arm
  taken after a measured 1.

## 4. Cost (est, `phase_engine.cost_estimate`; XCZU49DR: 425k LUT, 851k FF, 1080 RAMB36, 4272 DSP)

| Group | LUT | FF | RAMB36 (C + R tables, 256 rows) | DSP (rates) |
|---|---|---|---|---|
| M = 12, 1 tone | 544 | 1.2k | 9 (6 without rates) | 12 |
| M = 12, 3 tones | 1.6k | 2.9k | 27 (18) | 36 |
| M = 20, 3 tones | 2.6k | 4.7k | 42 (27) | 60 |
| 16 single-tone groups, M = 12 | 8.7k (2.0 %) | 19.5k (2.3 %) | 144 (13 %) | 192 (4.5 %) |

- These are primitive counts, not synthesis. Treat them as lower bounds on LUT:
  - adder-tree LUT grows with N - 1 per lane;
  - a group spanning many tones adds routing that the table does not count.
- With 64 rows instead of 256, the tables fit LUT RAM (about 500 LUT per tone) and need no
  block RAM.
- None of it is in the sequencer. The risk is in fit, not in the failing path.

## 5. Emulation (`python slab/sim/usecases/phasetrack.py`, all pass)

Program: 40 shots, M = 12 modes. Each shot:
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

Not checked: RTL (none yet); the set/zero and phase-only entries; a PRNG-driven sequence.
The latter is covered by the same argument, since the group sees started pulses.

## 6. Lab practice

- The lab's multimode measurement code is not on this machine (its experiment repository is
  used on the setup's own PC), so I could not read how phases and update counts were handled.
- The RISC-Q calibration library vendored in another project has multimode calibrations
  (swap length, chi from Ramsey) with no Stark-phase bookkeeping.
- M and the number of updates per sequence should come from the multimode group's code
  before RTL. With 12-20 modes and every pulse imparting, the update rate is one M-vector
  per pulse on each tone of the group.

## 7. Decisions for the lab head

1. **Phase groups as a build option** (tones x modes per group), with the group block after
   the dispatchers. Recommended over per-tone banks with broadcast, and over one global
   accumulator.
2. **The rate term** (DSP per mode per tone) for duration-dependent Stark phases. The
   alternative is precomputing them per swept length, which branching and random lengths
   break.
3. **Table depth**: 256 rows in block RAM (13 % of RAMB36 for 16 groups), or 64 rows in LUT
   RAM.
4. **Who provides M and the calibration format**: the multimode group's code, to be read
   before RTL.
