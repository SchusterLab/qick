# QICK II: the properties we ask of it

Status: draft 1, 2026-11-29. This list is the proposal to the QICK collaboration; the lab's
implementation (`qick2-sequencer.md`) is meant as an existence proof that the list can be
met, not as the only way to meet it. Each property is written so that it can be checked,
and says how. Numbers marked (target) are open to negotiation.

Status column: **draft** = stated, nothing built; **model** = stated and proved or tested in
a model; **sim** = shown in simulation of firmware; **board** = shown on hardware.

## Throughput

| # | Property | How it is checked | Status |
|---|---|---|---|
| P1 | Every output channel can play a new pulse at a spacing of 10 ns or less (target; ideally every clock cycle), on all channels at once. | Simulation and board: all channels at minimum spacing, no flag | draft |
| P2 | That rate is sustained indefinitely: it does not depend on idle time between shots, and not on the length of the sequence up to the stated memory. | Long randomized-benchmarking sequence with active reset, back to back, no flag | draft |
| P3 | The limits (minimum spacing, schedule memory, pulses per segment) are stated per channel in the board description. | Read from the description; compiler refuses what exceeds them | draft |

## Timing and determinism

| # | Property | How it is checked | Status |
|---|---|---|---|
| P4 | Every pulse, capture window and trigger happens at exactly its scheduled time, or a sticky flag is set that names the kind of fault and the first channel and time. No silent late, lost or duplicated event. | Model: proved. Firmware: replay of model-generated runs | model and sim for the tProc v2 dispatcher (`tproc-late-flag.md`); draft for QICK II |
| P5 | The flags never fire when everything was on time. | Same | as P4 |
| P6 | Behaviour is a function of the program and the measured results only: the same program with the same results gives the same samples on every run and every board of the same build. | Replay; two runs compared sample for sample | draft |
| P7 | The carrier phase of a pulse depends only on its frequency, its programmed phase and its absolute scheduled time, not on what was played before. | Model; loopback measurement | draft |
| P8 | The delay from the end of a readout window to the earliest pulse that can depend on its result is a stated constant per feedback path. | Simulation; board | draft |
| P9 | Clocks of all sequencing and signal blocks are in small integer ratios, with the common period stated. | By construction; board description | draft (`clock-plan.md`) |

## Programming

| # | Property | How it is checked | Status |
|---|---|---|---|
| P10 | A sequence of pulses and measurements with sweeps and simple conditions on results is written declaratively, with no registers and no timing bookkeeping. | Example programs: the lab's standard experiments | draft |
| P11 | Arbitrary real-time logic is written in C for a standard instruction set with an unmodified open compiler, through one header. | Build of the examples with stock clang | draft |
| P12 | Slower computation (floating point, larger algorithms) is reachable by messages with deadlines; a missed deadline is a flagged fault, not a timing change. | Simulation; board | draft |

## Checking before running

| # | Property | How it is checked | Status |
|---|---|---|---|
| P13 | An emulator runs any program off-board and reports the same flags as the hardware, plus the margin by which each deadline was met. | Emulator and firmware replayed against the same model | draft |
| P14 | The rules for time, commands, results and flags exist as one small formal model; emulator and firmware are tested against it automatically. | Build fails if a proof or a replay fails | model for the tProc v2 dispatcher; draft for QICK II |
| P15 | The compiler refuses programs it can prove late, overlapping or beyond the stated limits. | Compiler tests | draft |

## Lasting

| # | Property | How it is checked | Status |
|---|---|---|---|
| P16 | A stored sequence is plain versioned data in physical units and stays valid across firmware builds and boards with enough channels. | Same stored sequence compiled for two different builds | draft |
| P17 | Programs depend on the header's functions and the board description, never on register addresses, channel counts, clock rates or memory sizes. | Two builds with different maps run the same program | draft |
| P18 | Every build identifies itself and its configuration from software. | Read back on load | sim (`box-detection.md`: build ID); not on a board |

## Signal quality (to be completed with the generator study)

| # | Property | How it is checked | Status |
|---|---|---|---|
| P19 | Output amplitude is linear down to one least-significant bit: no floor at small gain. | Board: gain sweep | open (a floor is seen today on one box) |
| P20 | A tool tells the user where images land, which inputs alias onto a readout, and which frequency ranges to avoid, for the clocks in use. | `qick.freqplan` | board description only; tool on `main` |

## Not asked for

- Backwards compatibility with tProc v2 programs. Most programs are sequences that translate
  directly; translations can be checked by comparing emulated schedules.
- Equal timing across feedback branches by construction. It is the programmer's job; P4 is
  the check.
