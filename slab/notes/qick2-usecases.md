# QICK II: use cases against the architecture

Status: 2026-12-21. A review, not a design. The lab head (2026-12-21): "I guess RB is one
particular special case, and perhaps we can add firmware to support it, but I'd like to be
able to do close to arbitrary sequencing across all the channels. I think we should
brainstorm use cases and make sure this architecture can actually do all of them. For
example it should be able to run QEC protocols, simultaneous 1/2 qubit gate calibrations,
it should be able to do anything we've tried before (but of course those were limited by our
current firmware) at the full gate rate that we are capable of. I really hope we can design
systems that operate at <10ns clock cycles (spin qubits already do depending on how you
count things)."

**See also `qick2-one-image.md`**: the same use cases judged on one fixed image with streamed
sequences. It closes G3 and G16 without the options listed here.

Sources: `qick2-proposal.md`, `qick2-properties.md`, `qick2-prior-art.md`,
`qick2-sequencer.md`, `qick2-player-model.md`, `qick2-player-rtl.md`,
`qick2-conductor-cores.md`, `qick2-readout.md`, `qick2-avgcap.md`, `qick2-bias-realtime.md`,
`qick2-top.md`, `qick2-emulator.md`; the emulator checks in `slab/sim/usecases/usecases.py`
(this branch); the lab's measurement code (experiment kinds only, read-only). Per-player
random sequencing for RB is designed separately (`qick2-randseq.md`, `lab/qick2-randseq`).

Labels: **measured** (bench, board or routed build, cited), **emulated** (this note's checks,
the player model with readout stand-ins), **est** (estimate), **req** (a requirement figure
typical of the field or of the lab's practice; not a measurement).

## 1. The architecture being judged (numbers)

G = 537.6 MHz in the first fridge image (1.860 ns), 16 DAC samples per G cycle.

| Element | Value | Where |
|---|---|---|
| Players | one per tone; a record per G cycle, pulse start on any cycle | proposal 2; P1 proved in the model |
| Pulse start granularity | 1 G (1.86 ns) in the built images: the generator (SR = 0) ignores `sub` and rounds a duration up to whole G | `player_drv.compile_pulses` doc; generator note |
| Tables per player | pulse 256, schedule 4096, block 256, lookup targets 256 | `qick2_player_axi.sv` PAW/SAW/BAW/TAW |
| Slots / frames / loop levels | 4 / 2 / 3 per tone; slots stepped per loop level | player model |
| Block length minimum | 2 G; 6 G with a fixed or loop next (lmin); 8 G with a lookup next (dlead - kE) | `player_emu.Tables.block` |
| Branch in the player | lookup on up to 4 of the 16 result-bus bits, 16 targets, decided dlead = 24 G (45 ns) before the block's end | player model |
| Start-command queue / record FIFO | 8 (16 in build T) / 32 | `qick2-top.md` "Queue depths" |
| Envelope memory | 1024 words (16384 samples, 1.9 us at 8.6 GS/s) per drive tone in g1; up to 4096 words, 8 URAM per tone, 80 URAM on the device | `qick2-top.md` "Envelope memory" |
| Readout | full-band or converter-decimated, one window record per clock per tone, last sample to bit 20-40 ns (RTL) plus converter latency | `qick2-readout.md` 5.3 |
| Result bus to players | **in the model and emulator: every readout bit reaches every player with a stated valid time. In the built images: not wired.** A player's bus bits are written only by a command (op 6) on the command bus; readout bits go to the conductor's result word | `qick2_player_axi.sv` (no readout port), `qick2-top.md` "Readout (step 3)" |
| Conductor | RISC-Q RV32IM at G/2 (268.8 MHz), 16 KB, helper registers; decisions 15-38 ns on the core bench; measured feedback loop 201 G (G clock) / 234 G (G/2) = 374-435 ns window end to conditional pulse, minimum est 165-224 G | `qick2-conductor-cores.md`; `qick2-top.md` "Conductor clock" |
| Readout records to the host | FIFO (1024 deep) read by the PS over AXI-Lite, est 0.2-0.5 us per 32-bit read | `qick2-avgcap.md` 6 |
| Device budget | x16 reference build: 77 % LUT, WNS -0.167 ns inside a player (command fan-out removed, congestion left); one tone with player and generator about 16.6k LUT; player alone 9.1k (CMDQ 8) to 11.1k LUT (CMDQ 16) | lab notebook 12-21; `qick2-top.md` |
| Phase across loads | changes per bitstream download (no multi-tile sync); stable within a load | `qick2-phase.md` (MTS designed, not built) |

## 2. Use cases and their requirements

Axes: **rate** = shortest pulse spacing per channel needed; **gran** = time resolution;
**len** = pulses per sequence (per channel); **ch** = channels at once; **lat** = window end
to dependent pulse (L = same channel, X = another channel); **data/gate** = what varies per
gate (none, sweep, random, computed); **wave** = unique waveform per channel; **out** =
results leaving the board; **coord** = cross-channel coordination; **sync** = phase/time
alignment across converters (MTS). All req unless cited.

| # | Use case | rate | gran | len | ch | lat | data/gate | wave | out | coord | sync |
|---|---|---|---|---|---|---|---|---|---|---|---|
| U1 | Parallel 1Q calibration (spec, Rabi, Ramsey, echo, DRAG, AllXY, leakage, T1) | 10-40 ns | 1 G | 1-100 | all | none | sweep per channel, independent | <0.2 us | averages | none | no |
| U2 | Simultaneous 2Q calibration (CZ flux, CR, iSWAP, parametric/sideband, chevrons) | 10-100 ns | 1 sample (flux) | 1-100 | pairs on all couplers | none | 2-D sweeps across 2-3 channels | flux 50-500 ns unique, predistorted | averages | fixed timing between channels | yes for CR/phase |
| U3 | RB, interleaved, simultaneous RB | gate rate (4-40 ns) | 1 G | 10^4-10^5 gates | all | none | random per gate | 1-2 shapes | per-shot bits | independent | no |
| U4 | XEB, cycle benchmarking, layer fidelity | gate rate | 1 G | 10^2-10^4 layers | all | none | random 1Q per layer, fixed 2Q layers | few | per-shot bits | layer-synchronous | yes |
| U5 | GST, long germs | gate rate | 1 G | germ^k, 10^3-10^4 | 1-2 | none | stored germs | few | counts | pairs | no |
| U6 | Pauli twirling / randomized compiling | gate rate | 1 G | as circuit | all | none | random Pauli frame per layer | few | bits | layer-synchronous | yes |
| U7 | Dynamical decoupling (CPMG, XY-n, UR) | 4-20 ns | 1 G | 10^4+ | all | none | phase pattern, swept tau | 1 shape | averages | none | no |
| U8 | Active reset, heralding, repeated readout | after readout | 1 G | short | all | L 50-300 ns | conditional | - | bits | per channel | no |
| U9 | QEC syndrome cycles (repetition, surface code): mid-circuit measurement, conditional reset and leakage reduction on every ancilla, every round | gate rate | 1 G | 10^3-10^6 rounds | all | L < 200 ns per ancilla; decoder X < 1-10 us | conditional per ancilla | few | **every bit every round** (16 ancillas / 0.5-1 us = 16-32 Mbit/s) | all channels round-synchronous | yes |
| U10 | Pauli frame tracking, logical operations with decoder in the loop (lattice surgery, magic-state injection) | gate rate | 1 G | long | all | X 1-10 us from a decoder | computed (decoder output) | few | bits | global branch | yes |
| U11 | Feed-forward, teleportation, measurement-based state prep, entanglement swapping | gate rate | 1 G | short | 2-16 | X 50-300 ns | conditional on another channel | few | bits | cross-channel | yes |
| U12 | Adaptive / Bayesian phase estimation, adaptive calibration on-board | per shot | 1 G | short | 1-16 | 1-100 us | computed phase/frequency per shot | few | estimates | none | no |
| U13 | Continuous / weak measurement feedback (stabilised Rabi, quantum-state tracking) | continuous | <10 ns | continuous | 1-4 | < 100 ns from demod stream to drive | computed continuously | - | traces | per channel | no |
| U14 | Bosonic codes (SNAP, ECD, GRAPE, conditional displacements) | 1-10 ns | 1 sample | 10-100 unique pulses | 2-4 per mode | L 0.5-2 us (error correction rounds) | computed/stored per pulse | **1-10 us unique per channel** | bits | mode + transmon | yes |
| U15 | Flux predistortion, crosstalk compensation | per sample | 1 sample | - | all flux | none | matrix and IIR/FIR, static | - | - | all flux DACs | yes |
| U16 | Spin qubits: exchange pulses, baseband ramps, virtual-gate matrix, RF reflectometry | **sub-10 ns gate cycle** | **1 DAC sample** (0.1 ns) | 10^3-10^5 | 4-16 gates + 2-4 sensors | L 1-10 us (charge sensing) | swept/stored | ramps | bits/averages | virtual gates (matrix) | time-aligned |
| U17 | Multiplexed readout, many qubits per feedline, mid-circuit discrimination (2-3 states) | - | - | - | 4-8 tones per ADC | L as U8/U9 | 2 bits per window (leakage) | readout shapes | records/bits | per feedline | no |
| U18 | Frame tracking across many sidebands (parametric couplers, multi-photon, Stark shifts) | gate rate | 1 G | long | per tone 2-8 frames | none | frame increments | few | - | phase-coherent across tones | yes |
| U19 | Chirps, adiabatic passage, swept-frequency spectroscopy in sequence | 1 G | 1 G | short | all | none | ramps | ramp params | averages | none | no |
| U20 | Readout traces, photon emission, time-resolved measurements | - | 1 sample | - | 1-8 ADC | none | sweep | - | **traces/averaged bins (GB/s into DDR)** | none | no |
| U21 | Floquet / parametric drives with long continuous pulses | continuous | 1 G | ms | 1-4 | none | sweep | constant/flat-top | averages | phase-locked tones | yes |
| U22 | Restless / fast-repetition measurements (no relaxation wait) | shot rate us | 1 G | 10^6 shots | all | L (reset) | none | - | per-shot bits | none | no |
| U23 | Closed-loop on-board calibration (Rabi amplitude, frequency tracking, drift correction) | per shot | 1 G | short | all | ms | computed slots | few | estimates | none | no |
| U24 | Sweeps with 10^3-10^5 points in one run, no reloads | per shot | 1 G | short | all | none | sweep (nested, non-uniform lists) | few | averaged tables | none | no |

The lab's own measurement code (read-only survey) has used, besides U1/U2/U7/U8/U22: AC-Stark
and ZZ characterisation, leakage and multi-level (ladder) spectroscopy, Rabi and parity,
spin locking, Floquet drives, pulse trains, repeated and heralded readout, readout trace and
weight optimisation, photon-number measurement, single-photon emission and shaped
conversion pulses through a sideband (with emission tomography), dual-rail CZ pulses, GST,
chevrons, fast-flux spectroscopy and Ramsey, phase-reset checks, reset characterisation,
restless Rabi, four-wave-mixing spectroscopy, weak-measurement SNR and trajectories. All fall
under the rows above (U1, U2, U5, U8, U12, U13, U14, U17-U22).

## 3. Verdicts (the architecture of section 1)

S = supported; S* = supported in the model, not in the built images; L = supported with a
stated limit; N = not supported.

| # | Verdict | Reason (emulated checks in section 4) |
|---|---|---|
| U1 | **S** | Slots stepped per loop level give nested sweeps per player with no conductor (`ramsey16`: 16 tones, independent delay and phase steps, 16 000 windows, no flag, every delay and phase exact). |
| U2 | **L** | Fixed timing across channels is free (one time base); 2-D sweeps per channel S. Limits: flux pulses at 1-sample resolution (G5), predistortion and crosstalk matrix not built (G13), phase across reloads (G10). |
| U3 | **L** | Rate S from tables (`random_seq_tables`: 4096 gates back to back, no flag), length limited to the schedule (4096) per player; 10^4-10^5 random gates need G3 (per-player random source, `qick2-randseq.md`, or schedule streaming). |
| U4 | **L** | As U3; layers synchronous across channels because all start at absolute times; random 1Q per layer needs G3. |
| U5 | **S** | Germ blocks repeated with loop counts; long germs cost schedule entries once. |
| U6 | **L** | A random Pauli frame per layer is a random frame increment or phase: needs G3. |
| U7 | **S** | `dd_xy4`: 10^4 pi pulses at 2 G (3.7 ns) spacing, phases 0/90 alternating, no flag; swept tau is a slot time offset. |
| U8 | **S\*** | Model: `qec_cycle` resets in exactly the rounds with bit 1, window end to conditional pulse 51 G (95 ns). Built images: conductor path, 201-234 G (374-435 ns) measured (G1). |
| U9 | **L / S\*** | Model: `qec_cycle` 4 ancillas + 5 data tones, 1000 rounds of 489 ns, every reset correct, all channels in lockstep, no flag. Limits: readout bits to players not wired (G1); every bit every round off the board (16-32 Mbit/s; today est ~10^6 records/s board-wide by AXI-Lite) (G6); leakage needs 2-bit results (G9); logic beyond 4 bits per decision goes through the conductor (G2). |
| U10 | **L** | Decoder decisions enter as result-bus bits written by the conductor with a valid time, players branch at a fixed time (proposal 4). The decoder itself (PL, PS or external) and its interface are not designed (G7). |
| U11 | **S\*** | `feedforward`: a readout on one channel conditions a pulse on another player; minimum gap 47 G (87 ns) = readout latency 24 + dlead 24; below it the stale flag fires. Built images: conductor path only (G1). |
| U12 | **S** | Conductor computes, writes slots with timed slot writes (rule 20); fixed point on RV32IM, soft float slow (P12 deadlines to the PS for heavier work). |
| U13 | **N** | No path from the readout's stream to a generator parameter at fixed short latency; windows give one result each (G14). |
| U14 | **L** | Unique 1-10 us waveforms exceed 1.9-7.6 us per tone and URAM allows 8 tones at 4096 words (G4); conditional rounds as U8/U9. |
| U15 | **N (built) / design** | Mixing matrix and per-DAC predistortion are in the proposal (2b), not built (G13). |
| U16 | **L** | Rate: a pulse per 1.86 ns S. Sample-resolution start and length required (proposal 2b) but the built generator is whole-G (G5). Baseband hold: static-bias kind est only. Virtual gates G13. Charge-sensing readout = U17 with long windows: S. |
| U17 | **L** | Multi-tone readout kinds built (6 readouts per ADC in build tests); one threshold bit per window (G9). |
| U18 | **L** | 2 frames per tone; more sidebands need more tones (16.6k LUT each) or more frames (G11). Multimode Stark phases (every pulse a partial Z on every mode, under branching) need G16 (`qick2-phasetrack.md`). |
| U19 | **S** | Chirps with phase-continuity modes built and measured on a qubit (lab notebook 12-21). |
| U20 | **L** | Raw burst URAM 15 us per 2 URAM; DDR4 streaming designed, 10.67 GB/s peak (`qick2-avgcap.md`), not all built. |
| U21 | **S** | Constant/flat-top modes, phase from absolute time. |
| U22 | **S\*** | Same as U8 (needs G1 for in-player reset at full shot rate). |
| U23 | **S** | Conductor with slots; heavier fits via PS deadlines. |
| U24 | **S** | Loop levels and slot steps; non-uniform lists are proposal 2b ("slots stepped through a stored list"), not built: L for non-uniform. |
| - | **All channels at once** | `all_tones_every_cycle`: 16 tones each start a pulse every cycle for 10^5 cycles, no flag (model). On the device the limit is fit and timing: the x16 build misses by 0.167 ns at 77 % LUT (G12). |

## 4. Emulator checks (`slab/sim/usecases/usecases.py`, all pass)

Run: `python slab/sim/usecases/usecases.py` (C core: under 3 s in all). The emulator is the
player model with readout stand-ins whose bit is on the result bus 24 G after the window's
last sample (`readout_standin.result_latency_cycles`, an estimate from the readout design).

| Check | What it builds | Result |
|---|---|---|
| `qec_cycle` | 4 ancilla tones, 5 data tones, 4 readouts; per round: x90, two flux-like pulses on every data tone, x90, measure every ancilla (300 ns window), each ancilla's player branches on its own bit to a reset pi or an equal-length idle; 1000 rounds | round 263 G = 489 ns; 4000 windows; resets in exactly the rounds with bit 1 (0 wrong); window end to conditional pulse 51 G = 95 ns; no flag on any of 13 channels |
| `feedforward` | readout on channel A, lookup on tone B, gap from A's window end to B's conditional slot scanned 40-55 G | correct from 47 G (87 ns) on; stale flag below (decision lead 24 + readout latency 24) |
| `ramsey16` | 16 tones, independent Ramsey sweeps (delay step k+1 G, phase step per point), 16 readouts, 100 points x 10 averages | 16 000 windows; every delay and phase exact; no flag. A first version whose delay ran past the block was flagged late: the flags do their job |
| `dd_xy4` | 10^4 pi pulses, 2 G spacing, XY-4 phases, one block of 4 repeated 2500 times | 10^4 pulses, all spacings 2 G (3.7 ns), phases alternate, no flag |
| `sweep_in_long_seq` | 1000-gate sequence (2 G per gate), gate 500's gain and gate 700's phase swept on two loop levels, 50 x 20 sequences | 10^6 pulses; every swept value exact; 1000 schedule entries; no flag |
| `all_tones_every_cycle` | 16 tones, a pulse every G cycle each, 10^5 cycles | >= 99 976 pulses per tone (the first 24 cycles are the lead), no flag |
| `random_seq_tables` | a random 10^4-gate sequence as one block | needs 10^4 schedule entries (4096 in the RTL); 4096 gates play back to back, no flag |

Not emulated here: the conductor's own latency (measured on the bench, section 1), converter
and generator pipelines (not in the model), cross-channel fan-out in the device (a build
question, G1/G12).

## 5. Gaps and what would close them

Risk words: low = additive, off the critical path; medium = touches a timing-critical block
or needs verification against the model; high = changes the player's pipeline or the
device fit. No effort estimates.

| Gap | Affects | Change | Risk, cost in the full-board build |
|---|---|---|---|
| **G1 Readout bits not on the players' result bus** (feedback only through the conductor, 374-435 ns instead of ~90 ns) | U8, U9, U11, U22 | Distribute readout bits with their valid time to the players: a registered tree (fixed extra latency, counted into the readout latency); each player already selects 4 of 16 bus bits | medium: 16 bits plus valid times to every player is fan-out of the kind that broke x16 timing; with pipeline registers it is a latency cost, not a timing cost. LUT small (est < 1k per player for the valid-time compare already in the player) |
| **G2 Decision logic limited to a 4-bit lookup per player** | U9 (parity, majority, syndrome to correction across many ancillas), U10, U17 | A small "result logic" block: programmable truth tables (LUT RAM) over result bits producing derived bits (parity, majority, syndrome to action) at a fixed latency of a few cycles, written back to the bus; heavier logic stays on the conductor | low: off the players; a few hundred LUT (est) |
| **G3 Sequence length per player = schedule (4096)**; random or unique long sequences | U3, U4, U6, compiled circuits | (a) per-player random source as a parameter source (`qick2-randseq.md`); (b) schedule refill from DDR as a ring with an underrun flag (proposal open point); (c) larger schedule in URAM | (a) low-medium, tens of LUT per player; (b) medium (DMA, flags); (c) URAM is shared with envelopes (80 total) |
| **G4 Envelope memory 1.9-7.6 us per tone, URAM-bound** | U14, long shaped pulses, many calibrated pulse shapes | interpolated envelopes (the generator study's cubic x4 is near exact: 4x memory), splines (proposal 2), envelope streaming from PL DDR4 for band-limited tones (10.67 GB/s peak: a few band-limited tones, not full-band) | interpolation: medium (generator change); streaming: medium-high (DMA, underrun flag, arbitration with capture) |
| **G5 Starts and durations on whole G (1.86 ns)** in the built generator | U2 (flux), U14, U16 | generator SR option (sub-clock start, sample-exact length), required by proposal 2b for spin qubits | medium: generator timing, to be measured; the player already carries `sub` |
| **G6 Results off the board** (AXI-Lite reads; est ~10^6 records/s total) | U9 (every bit every round), U3/U22 per-shot bits, U20 | packed result-bit stream and record DMA into PS or PL DDR; the decimated/raw capture paths of `qick2-avgcap.md` | low-medium: AXI DMA exists as IP; PS memory bandwidth ample |
| **G7 Decoder interface** | U10, U9 with real-time decoding | specify: syndrome bits stream to a decoder (PL block, PS core with deadline, or external over a fast link); the decision returns as result-bus bits with a valid time; a missed deadline is a flag (P12) | low to specify; the decoder itself is a project |
| **G8 Unequal branch lengths desynchronise channels** | U9-U11 at scale | today: compiler pads branches to equal length (as in `qec_cycle`); option: a "rejoin at absolute time" link (next block at a stated absolute time, late flag if passed) | low (compiler) / medium (player link) |
| **G9 One threshold bit per window** | U9 leakage, U17 | two thresholds or a small 3-state classifier per window, two bus bits | low: comparators after the readout's I/Q |
| **G10 Phase changes per bitstream load** | U2, U4, U6, U9, U18 | MTS on the tiles in use (`qick2-phase.md`) | medium: clocking and SYSREF on the board |
| **G11 Two frames per tone** | U18 | more frames (parameter) | low: registers and a wider frame index |
| **G12 Fit and timing with all channels** (x16: 77 % LUT, -0.167 ns in a player) | every "all channels" row | a leaner player per channel kind (CMDQ 8, fewer targets where no feedback), floorplan per player, then the features above priced against it | high: decides what fits at all |
| **G13 Mixing matrix and predistortion** | U2, U15, U16 | proposal 2b blocks (build options) | medium: DSP per sample at DAC rate; configurator chooses reach |
| **G14 Continuous-measurement feedback** | U13 | a stream-feedback block: decimated I/Q into a slot value (gain/phase/frequency) at a fixed latency | medium; niche, needs a decision on scope |
| **G15 Shortest branching cycle 8 G and decision lead 24 G** | U8-U11 latency, "<10 ns" | late-binding conditional entries: an entry whose pulse index or gain is chosen from a bus bit at dispatch, not at the block's end (Octet's OR-into-gate trick; RISC-Q paper's branchless conditional). Decision lead would fall to the dispatcher's pipeline instead of 24 G | high: the player's dispatcher is where x16 fails timing |
| **G16 Deterministic Stark phases on many mode frames** (every pulse imparts a partial Z on every mode; reference M = 8; must hold under branching) | U18, multimode, U9 | a phase group per set of tones: M frames, a constant vector per pulse entry, a rate per frame, per-shot preload and offset, after the dispatchers (`qick2-phasetrack.md`; emulated: 2800-pulse trains, random order, feedback and repeat-until-success) | low-medium: outside the sequencer; est 1.3k LUT, 4 RAMB36, no DSP for M = 8 (1.8k, 6 for M = 12) |

## 6. "Below 10 ns": what the cycle is, and what it would take

| Meaning of "clock cycle" | Now | Below 10 ns? | What it takes |
|---|---|---|---|
| Pulse start granularity | 1 G = 1.86 ns (built); 1 sample = 0.116 ns in the player model | yes | sample-exact starts and lengths: G5 |
| Shortest spacing between pulses on one channel, sustained | 1 G record rate (proved in the model); 2-G pulses back to back emulated (`dd_xy4`); on the board, 2-G pulses back to back not yet measured | yes | - (keep it while adding features; measure on the board) |
| Gates back to back for 10^5 gates | 2 G per gate from tables, up to 4096 entries | yes, up to the schedule | G3 |
| A branch (data-dependent next block) | block >= 8 G (15 ns), decided 24 G (45 ns) before its end | **no** (15 ns) | G15 late binding inside a block; or 4-gate blocks with 16 targets as now |
| Readout window end to dependent pulse | model 47-51 G (87-95 ns) plus converter and generator pipelines (not measured); built 201-234 G (374-435 ns) | no (physics: ADC and DAC pipelines alone are tens of ns) | G1, then G15; converter latencies are the floor and should be measured |
| A computed decision on the conductor | 3.7 ns per instruction at G/2; 15-38 ns per decision with helper registers (bench) | per instruction yes, per decision no | conductor at G (1.86 ns, routed OOC at 604 MHz with 12 ps margin); the result-logic block (G2) for fixed-latency logic |

So the per-channel pulse rate is already below 10 ns, and stays there for any length once
G3 is closed. The "cycle" that is not below 10 ns is the decision cycle. G1 and G15 are what
change it, and both cost timing in the player.

## 7. Decisions for the lab head

1. **Wire readout results to the players (G1)** in the images, accepting a few cycles of
   fixed distribution latency, instead of conductor-only feedback.
2. **Late-binding conditional entries (G15)**: worth a change to the player's dispatcher,
   the timing-critical block, to bring the branch decision from 24 G to a few cycles?
3. **Where the QEC decoder lives** (PL block, PS with deadlines, external) and whether every
   round's bits must leave the board (G6, G7).
4. **Long unique waveforms (G4)**: interpolation only, or streaming from DDR for some channel
   kinds; which experiments (bosonic, optimal control) set the size.
5. **Channel count against per-player features (G12)**: a leaner player for drive-only
   channels so 16 full-rate DACs fit, with feedback features only where needed?
6. **Sample-resolution timing (G5)** on every channel or only on baseband/flux kinds.
7. **Continuous-measurement feedback (G14)**: in scope or not.

## Files

- `slab/sim/usecases/usecases.py`: the seven checks (`python usecases.py [name ...]`).
- Found while doing this: `slab/sim/qick2_emulator/example.py` stops at its "overlapping
  program" demo because `compile_pulses` now refuses overlaps statically (it should pass
  `check=False` there); not changed here.
