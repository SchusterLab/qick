# QICK II

QICK II is new firmware for the ZCU216, with its own Python library. It plays pulses, reads qubits and decides on the results in real time, as QICK does today. What changes is who does the timing: every output has its own small sequencer, so no processor has to issue pulses one by one.

This is a prototype. It runs real qubit measurements, but it does not do everything the current firmware does. [Status and plans](status.md) says what has been measured, what has only been simulated and what is missing; the newest part, digital trigger outputs, is in the design and simulated but has not run on a board.

{{svg chip}}

## The parts

| Part | What it does |
|---|---|
| **Player** | Owns one output tone. Holds the tone's pulses and their schedule, and plays them at exact times without help |
| **Generator** | Turns each pulse into samples: a carrier times an envelope, 16 samples per clock cycle |
| **Readout** | Integrates windows of ADC signal: down-conversion, weights, sum, threshold. Gives I, Q and one bit per window |
| **Trigger output** | A player that switches pins instead of making samples, for instruments outside QICK. Only in images that ask for it |
| **Conductor** | A small RISC-V processor that runs a C program: loops over shots, starts blocks and windows at given times, reads results, decides |
| **Computer** | Python on the board's own processor. Loads tables, starts the conductor, collects data. It is not involved while a run is going on |

## How it differs from the tProc

| | tProc v2 | QICK II |
|---|---|---|
| Who issues a pulse | the processor, one instruction at a time, for all channels | each tone's player, from its own tables |
| Limit on pulse rate | the processor's total output, shared by all channels | one pulse per clock cycle per tone (1.8 ns) |
| Long gate sequences | at least one instruction per pulse | a schedule entry per pulse; or streamed from the board's memory |
| Program | tProc assembly, written by the Python library | C, compiled with the standard RISC-V compiler |
| Phase | coherent from a counter that runs freely, or reset by the program | frequency × absolute time since time zero, for pulses and readouts |
| Something late | played late, without notice in the standard image | played, and marked by a flag that stays set and names the first fault |
| Two tones on one output | multiplexed generators, constant tones | up to 8 full tones, added before the DAC |
| Changing the experiment | a new program | a new program and tables; one firmware image per board |
| Digital triggers | yes | up to 64 pins in 8 outputs, simulated |
| Several boards | XCOM | not yet |

## Three ways to use it

1. **Describe a sequence.** A Python dictionary says which pulses, delays and measurements follow each other and what is swept. labdev's qubit experiments work this way and run on QICK II unchanged. Start here: [First measurement](first-measurement.md).
2. **Write tables and a C program.** Full control over blocks, branches and timing: [Examples](examples.md), [Conductor programs](conductor.md).
3. **Change the hardware.** A text file lists the outputs, tones and readouts, and a generator writes the design: [Configuration and builds](configuration.md).

Everything in 1 and 2 also runs in an emulator on an ordinary computer. It gives the time of every pulse and window, and the flags. Its conductor is somewhat faster than the real one, so a program that is just in time there can be late on a board.
