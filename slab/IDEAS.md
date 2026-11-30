# Dave's ideas and requests: the tracker

Every idea, wish or decision Dave has voiced, so that none is lost. Maintained by the
agents working in this repository:

- **Add** an entry the moment Dave voices something new, in his words where short.
- **Update** the status and the "where" when work moves.
- **Resurface**: when the event in the "bring up again when" column happens, raise the
  item with Dave. At the start of a session, read this file and mention what has come due.
- Material that is not public (other people's unpublished plans) is not written here; such
  items say "private notes" only.

Status: **idea** (voiced, nothing done) · **studied** (written up) · **in progress** ·
**done** · **waiting** (on a board, a person, or a decision) · **dropped**.

## Decisions waiting on Dave

| # | Decision | Context | Since |
|---|---|---|---|
| Q1 | Which RISC-V core for the conductor. 11-29: Dave agreed to decide by measurement: the same short decision routine on two or three candidates on the ZCU216 part (speed, size, clocks taken, whether timing is history-independent). Lean: RISC-Q's core as generated Verilog with predictors off; Ibex as conservative fallback; programs see only a C header and memory-mapped registers so the core stays swappable. Dave, 11-29: agrees with the lean to RISC-Q's core; "we might have to spend a bit more time on the verification side for the risc-q but if it's compatible with llvm, etc and fast and our collaborators that's definitely a plus" | `notes/qick2-sequencer.md`, `notes/qick2-prior-art.md`; measurement on `lab/qick2-conductor` | 11-28 |
| Q2 | Conductors per build: one, one per qubit, or groups. Dave: "a big architectural decision so worth thinking about"; full throughput in any reasonable scenario is critical; compilation for many cores is his worry | `notes/qick2-prior-art.md` (last section) | 11-29 |
| Q3 | tProc core clock in the integer plan: half the base clock (150 MHz, easy timing) or three quarters (225 MHz, tight) | `lab/clock-plan` | 11-28 |
| Q7 | Player structure and timing rules, my choice for Dave to confirm or overrule. Three clock-stepped versions missed 600 MHz (last: half-rate logic, 0.96 ns short, 22k LUT), so the player is being rebuilt as an expander (walks the tables ahead of time, emits resolved pulses stamped with absolute start times) feeding a per-tone queue that releases each pulse at its time. Cost: branch decisions, start commands and slot writes must arrive a lookahead K clocks early (measured: 24 clocks, 40.1 ns; minimum block 6 clocks fixed, 8 branching; result bit to first conditional DAC sample 107 ns; no gap after a branch). Result 11-29: placed and routed alone at 599.04 MHz with +30 ps, 9.2k LUT, 21 DSP. One exception to flag-everything: a slot write too late for one loop pass applies to the next without a flag, later arrivals are flagged on arrival; Kept: a pulse every clock, gapless fixed chains, flags for everything late. Alternative if reset latency matters more: slower player clock with coarser timing on branching channels | `lab/qick2-player`: `notes/qick2-player-rtl.md` | 11-29 |
| Q6 | Which hardware requests and questions to send to the QICK II designers, and when (drafted, with each marked "hardware, now" or "firmware") | private notes; `notes/qick2-hardware-review.md` Part D | 11-29 |
| Q5 | Who runs the board tests listed under "Needs a board" below | | 11-28 |

## QICK II: what it must be

| # | Idea (Dave's words where quoted) | Status | Where | Bring up again when |
|---|---|---|---|---|
| A1 | All channels sequenced at full rate: "drive all the dacs with pulses every clock cycle (or perhaps with <10ns spacing)", sustained; RB with active reset is the hard case | in progress | properties P1-P3; `lab/qick2-player`: tone player in SystemVerilog matches the Lean model in simulation (320 runs, 11 examples incl. 10,000 cycles with a pulse every clock; with the new generator 768 of 768 DAC samples bit-exact). Not synthesised; estimated 4.5k LUT per tone plus the generator | timing of the player is measured; total logic per tone against the ZCU216 (about 20k LUT per fully featured tone, estimate) |
| A2 | "any pulse that is not delivered at its scheduled time should result in a flag"; deterministic except explicit feedback | in progress | property P4; `lab/tproc-late-flag` (proved and simulated for today's tProc) | the late flag is in a bitstream; the QICK II model is written |
| A3 | Equal timing across feedback branches is the programmer's job; the sticky flag covers it | done (decided) | properties, "Not asked for" | someone proposes compiler branch equalisation |
| A4 | An efficient emulator as a first-class requirement; "if the emulator does a good job of reproducing the late-flag then a program can be tested against it". 11-29: "a fast emulator capable of simulating the processor faithfully and efficiently. I think this will be incredibly powerful in all kinds of ways" | in progress | QICK II: reference emulators exist per block and match the RTL record for record (player `qick_lib/qick/qick2/player_emu.py`, generator `gen_model.py`, bias `bias_emu.py`), Fast whole-system emulator built on `lab/qick2-emulator` (`notes/qick2-emulator.md`): 0 differences from the reference on 110,000 random programs and the RTL replay traces; 1e5 randomized-benchmarking shots with active reset in 10 to 20 s against about 20 min for the reference; idle time free; one timing file `qick2_timing.json` checked against RTL and models. Readout, bias and conductor are stand-ins. tProc v2: `notes/tproc-late-flag.md` (whole-processor simulation, 16 s per program) | the conductor core is chosen (then its instruction simulator plugs in) and the readout block exists |
| A5 | Correctness tools so agents write default-correct code | studied | properties P13-P15 | the compiler design starts |
| A6 | RISC-V so that "we can use real c compilers and llvm with some small embedded functions for controlling the dacs" | studied | `notes/qick2-sequencer.md`; RISC-Q does this | choosing the core (Q1) |
| A7 | Real-time processing: nobody wants to write assembler; options are a mini language like QUA, raw assembly (agents may be fine with it), a custom compiler, a standard instruction set with LLVM, the R5 real-time cores, message passing between the pulsing core and the ARM cores | studied | `notes/qick2-sequencer.md` (layers by deadline) | the commercial survey reports on QUA; the R5 round-trip latency is measured |
| A8 | People writing by hand write "declarative sequences with perhaps a small amount of feedback, we should make it really easy to do that. Agents will do everything else" | studied | properties P10 | the front end is designed; collect the lab's standard experiments as examples |
| A9 | Backwards compatibility is not a constraint; agents translate. "I'd like this new design to really last so that we don't have to break compatibility again" | done (decided) | properties P16-P17 | any interface is about to be frozen |
| A10 | Readout has timing constraints too: many fast readouts can overflow buffers or miss timing | studied | properties R1-R6; `notes/readout-limits.md` | readout players are designed; fixes for today's buffers (flags, window counter) are scheduled |
| A11 | Oscilloscope mode bridged into normal experiments: full-resolution traces as an option on a measurement, long, fast, separate averages per experiment; ideally all ADCs | studied | properties R7-R10; `notes/readout-limits.md` (trace section) | hardware memory and host link are known |
| A12 | Generators: "designing from scratch and using these as a baseline and if we don't beat them significantly we can just use them" | in progress | `lab/qick2-generator`: `notes/qick2-generator.md`. New generator (sample computed from absolute time): bit-exact against its model with a pulse every cycle; 51 DSP per channel against 83; meets 599 MHz alone with +169 ps; drop-in block `axis_sg_b_v1`, build option `make_bd.py --sg-b` and driver written and simulated; no bitstream yet. Options added and bit-exact in simulation: start and length at one DAC sample, pulses sharing a clock, linear chirps, baseband with exact ramp landing; with everything on 59 DSP, 20.0k LUT, +90 ps alone (plain: 51 DSP, 7.2k LUT, +169 ps). First full-design build with it on channel 0 (11-29) missed timing by 0.165 ns on the generator clock: with Block RAM 94 % full its memories are placed far from their logic; memory output registers and UltraRAM for the envelope are being added | a full-design build with the new generator meets timing; then a board comparison against the old generator |
| A13 | A new design is needed because of "central design flaws in the current tproc, it just cannot scale as designed" | done (basis) | `notes/qick2-sequencer.md` | writing to the collaboration |
| A15 | "qick should be a general system that doesn't bake in specific qubit types or architectures"; no fixed channels-per-qubit as in QubiC. People can build such firmware on top | done (principle) | to add to `notes/qick2-properties.md` and the sequencer draft | any design that groups channels by qubit; the conductor-count decision (Q2) |
| A16 | Several sequencers per DAC channel are needed in some setups (several objects on one feedline). Not by a run-time pool of sequencers mappable to any channel (Quantum Machines' way: flexible but expensive in logic and latency); by semi-custom builds of one firmware family: a configurator page where you specify components and allocate resources, submit, and get a .bit/.hwh back "within an hour". Develop "with the configuration space in mind". Also (11-29): "having multiple types of dacs with different properties and being able to mix and match with a configurator is a nice option to have" (e.g. a few full-bandwidth channels, many band-limited ones, some multi-tone) | idea | links F6; `notes/qick2-sequencer.md` | the player and generator are designed (tones per DAC as a build parameter); the survey reports on Quantum Machines |
| A17 | Is SpinalHDL important: does it make things more flexible or robust, especially if agents do most of the development? | studied (my view given 11-29; no experiment yet) | this conversation | choosing the core (Q1); starting the first QICK II block |
| A18 | Reconfigurable blocks inside the firmware for run-time semi-configuration, or recompile each time even if it takes an hour? | studied (my view given 11-29) | this conversation | build times or timing closure become the bottleneck of the configurator |
| A19 | (11-29) "chirps or parametrically generated sweeps ... useful in a number of contexts spin qubits atoms and also superconducting qubits"; "separate and I am not sure how it fits". 11-29, on what the phase should be after a chirp: "the phase should be what the phase would have been if the starting frequency had been running the whole time i.e. sin (w0 (t-t0))" | studied | `lab/qick2-design`: `notes/qick2-proposal.md` section 2a (ramps inside a pulse; slots stepped per loop level) | the player model reports; the generator cost of a frequency ramp is measured |
| A20 | (11-29) "look at the spin qick project to get an idea of their needs" | studied | `lab/qick2-spin`: `notes/qick2-spin-needs.md`; design changes in `notes/qick2-proposal.md` section 2b (mixing matrix for virtual gates, predistortion per DAC, sample-resolution timing required, baseband channel kind, list-stepped sweeps) | the player model covers these; talking to spin-qubit users |
| A21 | (11-29) Real-time control of the 20-bit DACs: "Right now we use them only as dc sources set in software but they should be rampable in real time at rates that are relevant for somethings" | in progress (Dave, 11-29: "a good plan for both current and future hw please add to plan") | `lab/qick2-bias`: `notes/qick2-bias-realtime.md`; in the plan as `notes/qick2-proposal.md` section 3a; player built and passing 17 simulation cases against its Python model (496 DAC updates exact); measured grid 16.07 us per DAC with readback (10.71 us without); three library changes (update-mode setting, SPI wait, hold bias at start) unit-tested; not synthesised, not on a board. On today's box a firmware "bias player" could update each DAC on a 12 us grid (83 kHz; one DAC alone 747 kHz), but every output has a 3 kHz filter (49.9 ohm, 1 uF), so ramps top out near 20 V/ms (estimate) and modulation near 300 Hz. Hardware requests listed for the next generation | a build slot is free to put it in a lab image; a box is free to measure the output slope; hardware comments go to the designers (Q6) |
| A22 | Conductor instruction set: "are there other optional instructions we should think about including?" . 11-29: "I'm up for trying out the ones worth considering, and I like your suggestion about the memory-mapped registers, seems elegant given the fpga architecture"; also speed-optimise the RISC-Q core if it looks good ("we shouldn't assume they fully optimized it"), and settle whether it runs at an integer or rational multiple of the generator clock | in progress | Coordinator's view 11-29: base integer + multiply-only + minimal CSRs; candidates worth measuring are branchless select (Zicond) and bit operations (Zbs, Zbb); no compressed, atomics, floating point or hardware divide; prefer memory-mapped helper registers (popcount, parity, extract, blocking wait) over new instructions so the core stays swappable. Coordinator's direction on the clock: the generator clock itself or exactly half, no rational ratio. Extensions, helper registers and speed work added to `lab/qick2-conductor` | the core comparison reports |
| A23 | Parametric envelopes: "for the parametric baseband pulses perhaps the same logic could be used to generate parametric envelopes". 11-30: "I had imagined splines but I don't know if there is a significant advantage over quadratic" (comparison of linear, quadratic and cubic segments requested) | in progress | The new generator already applies a linear gain ramp per sample with exact landing on carrier pulses, using no multipliers, so piecewise-linear envelopes are chains of table entries with no envelope memory. Asked the generator agent to confirm this bit-exact, measure how many segments a clean pulse needs, and cost a piecewise-quadratic version (DRAG quadrature then piecewise-linear). `lab/qick2-generator`: `notes/qick2-generator.md` | the generator agent reports |
| A14 | Use the Lean method (small model, random search, proofs, replay against the implementation) | in progress | `lab/lean-pilot`, `lab/tproc-late-flag`; QICK II player rules: `lab/qick2-design`: `slab/verify/qick2-player/`, `notes/qick2-player-model.md` (proved and searched; Python emulator replays 300 model runs); player RTL in simulation started on `lab/qick2-player` | the RTL replay reports; Dave reviews the 15 rule choices listed in the model note |

## QICK II: hardware (urgent: the collaboration is close to finalising it)

| # | Idea | Status | Where | Bring up again when |
|---|---|---|---|---|
| H1 | "deeply understand the current hw as well as plans for the next version so we can comment from a place of deep technical understanding" | studied | `lab/qick2-hardware`: `notes/qick2-hardware-review.md` (18 requests, 13 questions, 12 one-day measurements); private notes | before any meeting with the hardware designers; Dave decides what to send them (Q6) |
| H2 | Expansion ports "like the qwiic system" but with low-level interfaces into the FPGA, for cameras, time taggers and other things AMO people use; "pretty cheap to add a few breakouts up front". Also (11-29): "having some kind of i2c/spi breakout would be useful even if it's slow" | studied | hardware review, section C13: fast ports compatible with the Sinara EEM standard plus a slow I2C/SPI port | the designers' pin budget and I/O voltages are known |
| H3 | More DACs than ADCs are used in practice, but people expect to use all exposed hardware | idea | hardware review (channel mix) | slot and channel questions go to the designers |
| H4 | Know what the commercial systems chose and why (Quantum Machines, Zurich Instruments, Intermodulation Products, others) | studied | `lab/qick2-survey`: `notes/qick2-commercial-survey.md` | a property target is negotiated; a vendor releases new specifications |
| H5 | Hardware questions from our own findings: output floor at small gain, gain budget, aliasing and filters, self-test loopback | studied | `UPSTREAM-LOG.md` B9, B13; hardware review | someone has box time |

## QICK II: how we work with the collaboration

| # | Idea | Status | Where | Bring up again when |
|---|---|---|---|---|
| S1 | The properties list is the most important output; build our best implementation as an existence proof; they can adopt ours, use theirs, negotiate the properties, or decline | in progress | `notes/qick2-properties.md` | a property changes status; before showing them anything |
| S2 | Credit everyone involved (Maryland, Fermilab, LBNL) "if it makes everyone happy and keeps folks working together"; otherwise make sure the hardware has what we need and use our fork | studied | `notes/qick2-prior-art.md` (credit map) | drafting anything public |
| S4 | (11-29) "focus on the firmware we can build, test, and use right away, and keep tracking implications for next gen": build QICK II blocks on the ZCU216 first; note next-generation consequences as they appear | done (direction) | all `lab/qick2-*` branches; private notes for next-generation hardware | a block works on the ZCU216 (then: try it on the next-generation evaluation board, see Resources) |
| S5 | (11-29) "Bugs like that in firmware are always bad. Let's keep a list and then submit them after we are done with our campaign." Notify the maintainers of every bug found in current firmware and libraries; the new firmware is not necessarily submitted as a pull request. Sending is Dave's step | in progress | `UPSTREAM-LOG.md` (B1-B21) | the campaign is done; before that, make each entry ready to send: a minimal reproduction and, where we have one, a fix on a `feat/` branch |
| S6 | (11-29) Dave recalls someone from a national lab ("not LBL, might have been Los Alamos or Sandia") describing the schedule-player approach. Probable match: Sandia's Octet coherent-control gateware for the QSCOUT trapped-ion testbed (RFSoC; gates stored compactly in lookup tables in the logic; spline-interpolated parameters; arXiv:2207.14357, arXiv:2305.02311). Not yet read in full | idea | to add to `notes/qick2-prior-art.md`; also look at FIREQ (arXiv:2608.29399) | before the schedule player's table format is fixed |
| S3 | Keep a log for the maintainers: bugs and fixes in existing firmware, new designs and reasoning | done, ongoing | `UPSTREAM-LOG.md` | every new finding |

## Clocks and frequency planning

| # | Idea | Status | Where | Bring up again when |
|---|---|---|---|---|
| C1 | Processor and converter clocks as integer (or simple rational) multiples; several plans selectable from software so bad frequencies can be moved | in progress | `lab/clock-plan`; first build queued on `lab/box-firmware` | the build reports timing; a board test |
| C2 | Use UltraRAM for the big memories (unused today) | idea | noted in the firmware build report; first candidate: tProc program memory | Block RAM limits a build again; QICK II players |
| C3 | Library functions for bad frequency ranges, where images land, what aliases into the readout band; "wary of making the library too complex" | done | `qick.freqplan` on `main` | someone plans frequencies for a new sample or a new clock plan |

## Lab firmware and library

| # | Idea | Status | Where | Bring up again when |
|---|---|---|---|---|
| F1 | One firmware for QICK boxes and bare boards; detect the box and the cards; do "box things" only after detection | waiting (board) | `lab/box-detect`, `lab/box-firmware` | a board is free |
| F2 | Triggers must be available on a bare board; PMOD0 is a reasonable place | in progress | rebuild on `lab/box-firmware` | the build reports |
| F3 | Lab releases numbered `<upstream>.<lab>` (0.2.450.x) | done | `main`; `README.md` | each release; each upstream sync |
| F4 | Ship a description with the package, at least a change log of the firmware in use | done | `qick.lab_release` | each release |
| F5 | A main lab branch plus variants for people who customise | done | `README.md` | someone needs a variant |
| F6 | A web-form configurator: standard options, submit, it compiles; builds self-describing (ID in the firmware, description travelling with the bitstream) | idea (groundwork done: presets, build ID, `build.json`) | `lab/box-firmware` | the presets have settled and an image has run on a board |
| F7 | Chase the output floor at small gain: try the DAC linearity decoder first; if not, an always-positive offset for RF-out channels | waiting (box time) | `UPSTREAM-LOG.md` B9 | the Kiutra box or another RF-board box is free |
| F8 | If our firmware breaks nothing and fixes things, leave it on shared boxes | done (policy) | - | the next handover of a shared box |
| F9 | Fix the upstream tProc bugs found by the model (stale push, double dispatch) and add the late flag to lab images | in progress | `lab/tproc-late-flag`, `lab/box-firmware` | the builds report |

## Needs a board (nothing below has run on hardware)

- Lab RF-board image on a bare ZCU216 and on a box: gate, presence lines, build ID, default
  detection against `rfbox={'probe': True}` (F1).
- Output floor: decoder mode and DC-offset tests (F7); read back the DAC settings.
- Gain budget: noise-floor check of the unit conversion; analyser and pad measurement (H5).
- Integer clock plan: tile lock across N = 35-39, restart time, spur positions (C1); whether
  a sample-rate override leaves the tProc core in reset (`UPSTREAM-LOG.md` B11).
- Readout: streamer loop time, time per decimated round, feedback latency, trigger-phase
  sweep (A10).
- Late flag and queue fixes in a bitstream (A2, F9).
- Bias outputs (A21): output slope into the filter capacitor, today's software update
  latency, behaviour with the old update-mode setting, readback timing through the board, pin
  states during bitstream load; the library's hold-at-start change.
- New generator beside the old one on channel 0 (A12).

## Resources

- Long proofs, searches or simulations may run on Sherlock (11-28).
- Dave knows people with the next-generation evaluation board; builds can be tested there "once we are ready" (11-29). Asking them is Dave's call.
