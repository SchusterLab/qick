# QICK II sequencer: design draft

Status: draft 1, 2026-11-29. A proposal to argue with, not a decision. Nothing here is built.
Open decisions are collected at the end.

## What it is for (Dave's requirements)

1. **Throughput.** Every DAC can be driven with pulses at under 10 ns spacing, ideally every
   clock cycle, sustained, with no reliance on idle time to catch up (RB with active reset
   is the test case).
2. **Deterministic.** Everything happens at its scheduled time, except explicit feedback.
   Anything not delivered at its scheduled time sets a sticky flag. Equal timing across
   feedback branches is the programmer's job; the flag is the check.
3. **Easy for the common case.** People writing by hand write declarative sequences of
   pulses and measurements with a small amount of feedback. That must be really easy.
   Agents write everything else.
4. **Real toolchains.** A RISC-V processor programmed in C through the standard LLVM/gcc
   toolchain, with a small header of functions for the hardware.
5. **Emulator first.** A program can be checked off-board, flags included, before it runs.
6. **Lasting.** Backwards compatibility with tProc v2 is not a constraint. The new interfaces
   should be the ones that do not have to be broken again.

## Why tProc v2 cannot get there

- One core executes one instruction per cycle (215 MHz) and personally pushes every pulse of
  every channel into a queue. Its total output is tens of millions of pulses per second for
  the whole board; sixteen DACs at 10 ns spacing need 1.6 billion.
- Programs work only when waits let the core fill the queues ahead of time.
- A pulse that reaches the head of its queue late is played late, silently (upstream), and
  queue and reset corner cases lose or duplicate entries (see `tproc-late-flag.md`,
  `lean-pilot.md`).
- Clock ratios of 7:5 and 39:14 between domains make alignment a 28-cycle pattern.

These are consequences of the processor being in the per-pulse path. A faster core moves
the limit; it does not remove it.

## Architecture

    declarative sequence (Python)          C program (optional)
              |                                   |
              v                                   v
        compiler  ----------------->  schedules + conductor program
                                           |              |
                 +-------------------------+              |
                 v                                        v
      per-channel PLAYERS  <--- timed commands ---  CONDUCTOR(s): RV32 core
      (schedule memory)    ---- results, flags -->  (C, standard toolchain)
                 |                                        |
                 v                                        v
      generators / readouts                  mailbox to R5 / Linux (deadlines)

### Players (one per output channel, one per readout)

A player owns its channel's schedule and plays it by itself, every clock cycle if asked.

- **Pulse table:** the distinct pulses of the channel (frequency, phase, gain, envelope
  address, length, mode): what the 168-bit wave word holds today.
- **Schedule:** a list of short entries (which pulse, when), grouped into segments. Compact,
  so that long sequences fit; held in UltraRAM (unused today).
- **Parameter slots:** a few registers per player (amplitude, phase, frequency, time
  offset) that a schedule entry can refer to and the conductor can write between shots.
  Sweeps change a slot, not the schedule.
- **Commands:** "play segment k starting at time T, n times". A segment can chain to the
  next, so a whole shot can run with no command at all.
- **Fast branch:** a segment may end with "continue with segment a or b according to result
  bit r". Simple active reset then needs no processor in the loop.
- **Readout players** are the same thing with capture windows instead of pulses; results go
  to result registers with a time stamp.
- **Flags, per player, sticky, with the first fault recorded:** late (an entry not
  delivered at its time), lost (a command or entry dropped), underrun (segment not loaded
  in time).

The limit on pulse spacing is then the generator, not the sequencer. Today's generators
need 3 clock cycles per pulse (5 ns full speed, about 10 ns interpolated at the integer
clock plan). "Every cycle" needs a generator change and is a separate step.

### Conductor (RISC-V)

- A plain RV32IM core in the fabric. No custom instructions: all control is memory-mapped
  registers behind a C header (`qick2.h`): start a segment at a time, write a parameter
  slot, wait until a time, read a result, send or receive a message. Standard clang/gcc
  target it unmodified. RISC-Q shows this works.
- It conducts: loops, sweeps, feedback decisions. It never issues individual pulses, so
  its speed sets how fast one can branch, not how fast one can pulse.
- The number of conductors is a build parameter: one for a small system, one per qubit or
  group (as RISC-Q) when independent feedback loops must run in parallel. Conductors
  exchange signals through a small network block.
- Every command carries a scheduled time. A command that arrives after its time is flagged
  by the player. Compiled C has no guaranteed cycle count; the time stamp plus the flag is
  the contract, and the emulator reports the margin.

### One time base

- One absolute time counter, in units of the base clock of the integer clock plan
  (`clock-plan.md`), shared by all players and conductors. All commands and schedule
  entries are absolute or relative to their segment's start.
- Phase is defined as frequency times absolute time (plus the pulse's phase), so phase
  coherence does not depend on history and needs no reset grid.
- Hooks for more than one board: time can be set from an external sync, and the message
  interface is board-agnostic. Multi-board is not designed here.

### Slower processing

- A mailbox to the R5 real-time cores and to Linux: request, then wait until a scheduled
  time for the reply; a late reply sets a flag. Floating point and larger algorithms live
  there. The round-trip latency is to be measured.

## What the user writes

1. **Declarative sequences (the common case).** Python: declare channels and pulses, then
   say what plays when (after, aligned with, at), what is measured, what is swept, and
   simple conditions on a result. No registers, no timing bookkeeping. This compiles
   entirely to pulse tables, schedules, slot updates and a generated conductor program;
   most programs never show the user any C. The surface for pulses, measurements and loops
   stays close to today's so that programs read familiarly.
2. **C for the conductor**, when the logic is not a sequence: custom feedback, adaptive
   experiments. Written by agents mostly.
3. **Raw schedules and registers**, as the escape hatch.

The compiler rejects what it can prove late or overlapping; the flags catch the rest.

## What has to last

The promise of stability is made on three things, and only on these:

- **The sequence description** that the declarative layer produces: a plain, versioned
  data format in physical units (seconds, hertz, channel names), resolved to exact ticks
  by the compiler for a given board. Programs stored in this form survive firmware changes.
- **The C header's functions and their meaning.** The register map behind it may change
  with every build.
- **The semantics**: the rules for time, players, commands, results and flags, written as
  a small Lean model. The emulator and the firmware are both tested against it by replay,
  as in `tproc-late-flag.md`.

Everything else is discovered, not assumed: the board description lists channels, clocks,
memory depths, minimum spacing and optional features, and programs are compiled against
it. Channel counts, clock rates and memory sizes can then change without breaking anyone.

## Emulator

- Players are data plus a few rules, so their emulation is exact and fast.
- The conductor runs on an existing RISC-V instruction simulator with a timing model of
  the core, validated against the firmware by replay.
- The emulator reports the same flags as the board, plus the margin by which each command
  met its time.

## Order of work (proposed)

1. Semantics as a Lean model, with a Python emulator of the players tested against it.
2. A player in simulation driving today's generator, replayed against the model; check
   spacing and memory use on a long RB-with-reset sequence.
3. Conductor core, header, and command path; emulator for it.
4. First image on a ZCU216 next to (not replacing) tProc v2.
5. The declarative front end, grown from the examples people actually run.

## Open decisions

- **Which RISC-V core:** RISC-Q's own, or an established open core, or ours. The header
  and the players do not depend on it.
- **Generators:** keep today's (3-cycle minimum), or redesign for a pulse every cycle.
- **Schedule entry and pulse table formats**, and how much per-play override is worth its
  memory.
- **How much feedback the players do themselves** (one result bit, or small lookup
  tables over several).
- **Conductors per build:** one by default, or one per qubit from the start.
- **Relation to the QICK collaboration:** whether and when to involve the maintainers.
