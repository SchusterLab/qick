# QICK II: prior art, design decisions elsewhere, and credit

Status: 2026-11-29, from reading the papers and code; no build was run and none of the
papers' measured numbers were reproduced. "Stated" = in the source; "inferred" = our reading.

Sources: RISC-Q paper, Liu, Lee, Deng, Clayton, Yang, Wu (Maryland), arXiv:2505.14902;
its QEC follow-up arXiv:2603.16203 (with LBNL co-authors); QubiC distributed processor,
Fruitwala et al., arXiv:2404.15260; QubiC 2.0, Xu et al., arXiv:2309.10333; the public
repositories of each.

Note on RISC-Q versions: the paper describes the original design (about 13k lines of
SpinalHDL, on the repository's older branches, no repository-level licence). The current
`main` is a rewrite (about 23k lines, MIT) whose own documents call the original "the
reference design". The two differ in the points marked below.

## What each system decided

| Question | QICK tProc v2 | QubiC | RISC-Q (paper) | RISC-Q (current main) |
|---|---|---|---|---|
| Processor | one custom core for the board | one custom core per qubit, 128-bit instructions | standard RISC-V per qubit (count is a parameter), C | RV32I(M), 6-stage, own implementation; Python kernel compiled to C |
| Channels per core | all | 3 generators (drive, readout drive, demodulation); the instruction format allows 4 | per-qubit | per-qubit: drive, readout, demodulation |
| How a pulse is timed | core pushes (time, pulse) into a timed queue per port | core halts until the clock equals the pulse time (no queue) | timed queues (credited to QICK) | start time + "fire"; one timed queue per parameter, depth 4 to 32, lead time 90-190 ns |
| Late or lost pulse | late: played late, silent; full queue: core pauses | inferred: core hangs until the counter wraps | not stated | late: right time, previous pulse's parameters, silent; full queue: dropped, silent |
| Phase model | accumulators, reset on a grid | per-frequency phasor tables | - | phase from absolute time every cycle |
| Pulse generator | DDS x envelope x gain, 16 samples per clock | CORDIC x phasors x envelope, 16 lanes | as QubiC's, cleaned up | as left, parameters applied on the same sample |
| Results between cores | n/a (one core) | register of latest results readable by every core ("fproc"), about 64 clocks after readout | network block | hub: shared result bits, counted barriers, mailboxes; about 46 ns |
| One program for many cores | n/a | yes: one program in, compiler splits it per core | - | same program on every core, alignment by explicit barriers |
| Minimum pulse spacing | 3 generator clocks (5 ns) per pulse, but core-limited overall | 3 clocks per core, straight-line code | - | 4 ns per channel; 21 ns per gate inside a loop |
| Clock | 599 / 430 / 307 / 215 MHz | 500 MHz | 500 MHz | 500 MHz |

None of the three can give every DAC a fresh pulse every 10 ns indefinitely (inferred for
QubiC and RISC-Q from program memory and loop cost; known for QICK).

## What the RISC-Q authors state as their contributions (paper, p. 1)

1. An open-source, modular generator of control systems-on-chip with a RISC-V compatible
   interface, parameterised, with peripheral integration.
2. A working system for superconducting qubits that they report surpasses the state of
   the art with much less development effort.
3. Co-design of conditional branching, calibration protocols run on the chip, and
   integration of control with error-correction decoding.

Problems they say they fix in QICK and QubiC: custom instruction sets and toolchains,
unpredictable latency of branch-based conditionals, programming in assembly, link latency.
Their branchless conditional gate is in the paper's design but not in current `main`.

## Credit map (what the sources support)

- **QICK (Fermilab, with the Schuster lab):** timed queues for pulses (RISC-Q cites QICK for
  them); the RFSoC generator and readout blocks; the RF front end; the calibration file
  format RISC-Q's current code adapts.
- **QubiC (LBNL):** one processor per qubit; the atomic pulse command carrying all
  parameters and a start time; sharing of measurement results between cores; the 16-lane
  CORDIC, phasor and envelope datapath and envelope interpolation that RISC-Q's descends
  from; one program compiled and split across cores.
- **RISC-Q (Maryland):** a standard RISC-V core with a C/LLVM toolchain for pulse control;
  generation of the whole system from parameters; integration with a decoder. In the
  current code also: the one-way pipelined core-to-signal link that lets cores sit away
  from the converters, per-parameter queues with derived lead times, phase from absolute
  time, the barrier and result hub, and the Python kernel language.
- **VexiiRiscv (SpinalHDL):** the core framework of the original RISC-Q.
- **Acadia (Yale):** a central sequencer plus the ARM processor; not in this lineage.

## Licences

QICK: MIT. RISC-Q current main: MIT; original branches: no repository licence (ask the
authors before reuse). QubiC: BSD-3-Clause with LBNL's enhancements clause. HRL clinic
project: MIT. Acadia: GPL-2.0.

## What this means for the QICK II draft

- Both per-qubit designs chose many cores for throughput, because their cores issue every
  pulse. With per-channel schedule players the throughput argument for many cores goes
  away; what remains is how many feedback decisions must be taken at the same time.
- A single program compiled for many cores is established practice (QubiC), so the number
  of conductors can be a build parameter hidden by the compiler.
- Every one of these systems is silent about late or lost pulses. The flags (properties
  P4, R1, R3) would be new.
- Phase from absolute time (RISC-Q main) is the model the draft proposes.
