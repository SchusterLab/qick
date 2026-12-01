# QICK II: the properties we ask of it

Status: draft 2, 2026-11-29 (readout section revised after `readout-limits.md`). This list is the proposal to the QICK collaboration; the lab's
implementation (`qick2-sequencer.md`) is meant as an existence proof that the list can be
met, not as the only way to meet it. Each property is written so that it can be checked,
and says how. Numbers marked (target) are open to negotiation.

Status column: **draft** = stated, nothing built; **model** = stated and proved or tested in
a model; **sim** = shown in simulation of firmware; **board** = shown on hardware.

## Throughput

| # | Property | How it is checked | Status |
|---|---|---|---|
| P1 | Every output channel can play a new pulse at a spacing of 10 ns or less (target; ideally every clock cycle), on all channels at once. | Simulation and board: all channels at minimum spacing, no flag | model for one tone player: a start on every clock, proved (`qick2-player-model.md`) |
| P2 | That rate is sustained indefinitely: it does not depend on idle time between shots, and not on the length of the sequence up to the stated memory. | Long randomized-benchmarking sequence with active reset, back to back, no flag | model: proved for a self-linked dense block, searched for dense chains with lookups; emulator: RB-like 10000 cycles (`qick2-player-model.md`) |
| P3 | The limits (minimum spacing, schedule memory, pulses per segment) are stated per channel in the board description. | Read from the description; compiler refuses what exceeds them | draft |

## Timing and determinism

| # | Property | How it is checked | Status |
|---|---|---|---|
| P4 | Every pulse, capture window and trigger happens at exactly its scheduled time, or a sticky flag is set that names the kind of fault and the first channel and time. No silent late, lost or duplicated event. | Model: proved. Firmware: replay of model-generated runs | model and sim for the tProc v2 dispatcher (`tproc-late-flag.md`); model for the QICK II tone player (flags proved to summarize the faults; agreement with the intended schedule searched; `qick2-player-model.md`) |
| P5 | The flags never fire when everything was on time. | Same | as P4 |
| P6 | Behaviour is a function of the program and the measured results only: the same program with the same results gives the same samples on every run and every board of the same build. | Replay; two runs compared sample for sample | model for one tone player: depends only on the loaded tables, inputs so far (proved) |
| P7 | The carrier phase of a pulse depends only on its frequency, its programmed phase and its absolute scheduled time, not on what was played before. | Model; loopback measurement | model for one tone player: start phase and ramped phase per sample proved; independence from other pulses searched |
| P8 | The delay from the end of a readout window to the earliest pulse that can depend on its result is a stated constant per feedback path. | Simulation; board | draft |
| P9 | Clocks of all sequencing and signal blocks are in small integer ratios, with the common period stated. | By construction; board description | draft (`clock-plan.md`) |
| P21 | Two pulses of one tone never overlap silently (the lab head, 2026-11-30: an overlap is an error). The compiler rejects every overlap its tables allow on any branch outcome; one reachable at run time sets a sticky per-tone overlap flag, and the output is defined: the newer pulse wins (a start ends whatever is playing), never a sum. A zero gap is legal. | Proof of the static check on every path of the block graph; proof that with the flag clear every pulse plays all its samples; search linking the two on the cycle model; replay | model for one tone player: proved and searched (`qick2-player-model.md`, "The overlap rule"); RTL flag exists, unchanged (`qick2-player-rtl.md`) |

## Readout

| # | Property | How it is checked | Status |
|---|---|---|---|
| R1 | Every capture window opens at exactly its scheduled time, with a fixed latency that does not depend on the phase of the trigger relative to the readout clock, and has exactly its programmed length, or a sticky flag is set (as P4). A trigger that arrives while a window is still open, or before the previous result has been stored, is a flagged fault, never a silently dropped, merged or shortened measurement. | Model; replay; simulation of back-to-back windows | draft |
| R2 | The minimum time between the end of one window and the start of the next on the same readout is a stated constant (target: zero, back to back, which needs two accumulators per readout), and so are the shortest window and the settling and lead times of a readout reconfiguration (frequency, phase). A reconfiguration inside an open window is a flagged fault. | Simulation; board description | draft |
| R3 | No result is ever lost or overwritten without a flag: result buffers (accumulated, decimated, raw) and the path to the host report overflow, with the count of results stored. Each readout counts its windows; a round whose stored results do not match the count fails. | Model; simulation with the host reader stalled | draft |
| R4 | The sustained rate of readouts per channel that the board can store, the rate that can leave the board to the host, and the burst the buffers hold beyond them, are stated separately in the board description; the compiler and emulator check a program against them. | Board measurement; emulator | draft |
| R5 | Results used for feedback take a path with fixed latency (P8) that does not depend on the host path's load. A feedback read that comes before its result is ready blocks until it is, or is a flagged fault; it never returns the previous result. | Simulation with the host reader stalled | draft |
| R6 | Every stored result carries the index of the window that produced it (or its time stamp), so a fault cannot shift later results onto the wrong shots. | Model; replay | draft |

### Traces (oscilloscope mode)

| # | Property | How it is checked | Status |
|---|---|---|---|
| R7 | Any capture window can be declared a trace: instead of one weighted sum it stores the down-converted samples at full time resolution (or at a stated decimation). It is an option on a measurement in the ordinary sequence, not a separate firmware or acquisition path, and can be mixed with ordinary measurements in one program. | Example: a standard experiment with one measurement switched to a trace | draft |
| R8 | Traces can be stored per shot, or averaged in real time per measurement and per point of a sweep (different experiments in one run keep separate averages). | Emulator; board | draft |
| R9 | Trace length is limited by a stated shared memory (target: at least 100 ms per channel in the board's memory, not microseconds), and trace transfer off the board by a separately stated rate; both are in the board description and checked by the compiler. Overflow is a flagged fault (R3). | Board measurement | draft |
| R10 | Every ADC channel can take traces, and all at once up to a stated total rate (about 10 GB/s of samples into memory looks reachable on a ZCU216; sixteen channels at full rate would need about 19 GB/s); a limit is a stated number, never a channel that silently cannot. | Board: all channels tracing together | draft |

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
| P15 | The compiler refuses programs it can prove late, overlapping or beyond the stated limits. | Compiler tests | overlap: static check in the emulator's compiler, proved sound in the model (P21); late and limits: draft |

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
