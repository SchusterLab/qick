# Random gate sequences played by the player (RB at 4 ns per gate, all channels)

Status 2026-12-21: design, emulator implementation and emulation done (branch
`lab/qick2-randseq`); RTL not changed yet. Second version: the random source selects a whole
pulse-table entry (first version: random phase bits, dropped; see "Why not phase bits").

## Requirement (the lab head, 2026-12-21)

- "In the sequencer for RB we should be able to play at least 10k gates and probably more
  like 1e5 gates. we could stream things into the sequencer from the riscV core but we
  shouldn't have limitations on that, it's sort of the point of the rebuild"
- "it should be able to keep up at 4ns pulses"
- "And if it sends each gate right ahead of time it's mostly a slower version of our existing
  architecture. One could also recalculate the return pulse and then not need the table"
- "And remember we should be able to do rb on all channels simultaneously"
- "We should be able to figure most of this out in emulation etc"
- "it's not clear to me that it is always ok to just change the phase for the different X/Y /2
  gates"

So: 1e5+ random gates per sequence, one gate per 2 G clocks (32 DAC samples, 3.7 ns at the
g1 images' 8.6 GS/s), on every tone at once, with no per-gate traffic from the conductor or
the PS, the recovery pulse computed rather than looked up, and each random gate a pulse
calibrated in its own right.

## What the player does today

- It starts one record per G clock from its tables, and the generator plays 2-clock pulses
  back to back (slab/tests/test_qick2_player.py `test_rb_pulse_every_clock`). So the rate
  is there. What limits a sequence is where it comes from:
- Preloaded: the schedule has 4096 entries for all blocks together, so a random sequence
  stored as one block is at most ~4000 gates, fewer over many sequences.
- Pushed by the conductor: a push is a staged word plus the push register write (on the
  order of ten conductor clocks with the gate choice, i.e. ~40 ns per gate on G/2). That is
  10x short of 4 ns, and it is the old architecture again (Dave, above).

## Why not phase bits

A phase shift of the drive equals a rotation of the qubit's frame (so a phase-shifted X/2 is a
Y/2) only in the rotating-wave picture of a narrowband, linear, single-photon drive. It fails
or needs care for:
- short, strong pulses: 4 ns at 1.92 GHz is ~7 carrier cycles, and the counter-rotating terms
  depend on the absolute carrier phase (quantified below: small for our case);
- analog IQ-mixer imbalance or LO leakage (the image does not rotate with the phase);
- nonlinear or wideband chains, filter dispersion;
- two-photon drives (the axis moves by 2 phi), sideband, Raman or parametric drives (the
  phase goes to a difference frequency), baseband flux or spin pulses (no carrier);
- calibrations where +X/2 and -X/2 are tuned separately (they often are).

So the random source picks an entry, and every entry of the group is a full pulse: gain,
phase, envelope, duration, frame increment, ramps. A phase-copy group is still one possible
group; the hardware does not assume it.

## Options

**A. A per-player PRNG on the lookup bits.** Each block ends with a lookup on 4 random bits.
A block with a lookup next must be >= dlead - kE = 8 G long, so with 2 G gates each lookup
chooses among 16 fixed 4-gate words: 1 random bit per gate where a 4-entry walk needs 2, and
only 16 of the 256 four-gate words reachable. The random bits must be on the result bus
D_LEAD = 24 G before the block's end, which puts new logic in the sequencer's decision path:
the x16 build's worst path is already in the sequencer (u_player11 aF_r_reg -> rAhz_r_reg,
-0.167 ns). Less randomness, more timing risk. Rejected.

**B. A per-player PRNG selecting the pulse entry (recommended).** A schedule entry may say
`rsel = k` (k = 1..4): its pulse index p is a multiple of 2^k and it plays pulse
p | (state & (2^k - 1)), one of an aligned group of 2, 4, 8 or 16 consecutive pulse-table
entries; the state steps once when the entry is read. With a group of four (+X/2, +Y/2,
-X/2, -Y/2, each calibrated on its own) the walk generates the 24-element Clifford group;
a group of 16 (each axis after a frame increment of 0..3 quarter turns) adds a random
virtual Z per gate. A body block of 3 random entries (6 G = lmin, so a fixed link after it
is legal) repeated up to 65535 times (CNTW = 16) gives 196605 gates back to back, then a
tail block with the remaining 0..2 random entries and the recovery pulse (gain and phase
from slots 0 and 1). Four schedule entries per tone, no lookups, nothing streamed; every tone
has its own generator and seed, so all channels run independent sequences at once. The logic
is in the emitter, not the sequencer.

**B'. Random phase bits on a pulse (first version).** A special case of B (a phase-copy
group), cheaper by nothing worth having: B needs no adder on the phase or the increment.
Dropped (code removed), so there is one mechanism.

**C. Wider lookups or more targets.** LW is 4 and the target table is read in
D_LEAD - KE cycles; widening grows the sequencer's decision logic, the timing-critical part.
Rejected.

**D. Per-gate streaming (a gate-index FIFO fed by the conductor or DMA).** Possible, but it is
the "slower version of our existing architecture" for this use, and the traffic grows with
every channel. Not needed for RB with B; kept in mind for arbitrary (non-random) long
sequences.

**E. A hardware Clifford tracker per player (optional addition to B).** 5 flip-flops and a
24 x 16 next table follow the Clifford a player has played, for a nominal group; a 24-entry
table gives the recovery's gain and phase. Zero software, fresh seed every shot. Only for
nominal Clifford groups (a group calibrated apart has non-Clifford errors the tracker does
not see). Not needed now.

## Recovery: computed from the seed with the entries' own unitaries

The PS (or the conductor) runs the same generator from the seed, multiplies the unitaries of
the entries the walk names (as calibrated: gain, phase, frame increment, or measured process
matrices) and loads one recovery pulse: the XY-axis rotation that takes the final Bloch vector
n back to |0> (axis n x z, angle acos n_z; a final Z rotation does not matter before a Z
measurement). Two numbers, written as slot values before the shot's start command; no
Clifford table needed (qick.qick2.randseq `walk`, `sequence_unitary`, `recovery`). For a
nominal Clifford group the conductor can track the Clifford instead of matrices
(`clifford_tables`, firmware/qick2/sw/rb_track.c).

Budget, measured in the top_emu RV32 model (RISC-Q CPI, conductor on G/2 = 268.8 MHz):
rb_track.c replays the xorshift and tracks the Clifford of a 16-entry nominal group in
**22.0 conductor clocks per gate (82 ns)**, matching the Python model (and the tracked
Clifford equals the entries' unitary) for every channel. So 1e4 gates x 1 channel = 0.82
ms, 1e5 x 1 = 8.2 ms, 1e5 x 16 = 131 ms. RB repeats each sequence for hundreds of shots, so
the recovery is computed once per sequence: the PS precomputes every seed's recovery before
the run (with matrices, so groups calibrated apart work), or the conductor between
sequences. Only "a new 1e5-gate sequence on 16 channels every 4.5 ms shot" exceeds the
conductor (then option E for nominal groups, or the PS).

## Semantics (emulator, player_emu "random gates")

- Generator: xorshift32 (Marsaglia 13/17/5), 32-bit state, period 2^32 - 1. Seed 0 gives
  0x9E3779B9 (the state must not be 0). Chosen because software replays it in 6 operations
  per draw. Uniformity: 20 seed sets of 16 x 1e5 draws give a mean chi2 of 3.03 on 3 dof;
  consecutive pairs of a 4e6 stream chi2 7.4 on 15 dof.
- Draw: a schedule entry with rsel > 0 steps the state once when the emitter reads it, and
  plays pulse (pulse | (state & (2^rsel - 1))). In a fault-free run that is once per played
  random entry, in schedule order. Other entries do not step it. A missing entry draws
  nothing; a missing drawn pulse is an underrun as for any pulse (it has drawn).
- The group must be aligned (pulse index a multiple of 2^rsel) and its pulses must share the
  time-offset field toff (the RTL copies the base pulse's toff into the entry word);
  Tables.block checks both. The record (Ev) carries the played pulse index and the drawn
  state (`rnd`).
- Seed: command OP_SEED (= 7, `player_drv.cmd_seed`, `Cmd.seed`) writes the state for
  entries read after its arrival. Send it before the shot's start command (the start's first
  entry is read at least cnotice - kE = 8 cycles later).

## Register / ABI changes

- Schedule entry word: + rsel (3 bits): SEW 32 -> 35 (PAW 8 + 1+SIW 4 + DTW 16 + SUBW 4 + 3).
  The schedule is 4096 deep; if it maps to four 4096 x 9 BRAM36s (36 bits) there is no new
  BRAM: to check in the build. The pulse word is unchanged (241 bits; the first version's
  +6 bits are gone). Until the RTL has it, `player_layout.entry_fields` refuses rsel (a table
  with random entries cannot be loaded).
- Command op 7 = seed (data = state). Today's RTL ignores op 7.
- Optional: the state readable on the player's AXI port (debug, and a check that the
  hardware and software are at the same point after a run).

## RTL sketch (not built)

- Where: the emitter, between the schedule read (E1, E2) and the pulse read (E3). At E2 the
  entry word is known: `draw = valid && rsel != 0`; the state register steps when draw (one
  entry per cycle at most, in order, as the emulator's rule), and the pulse address becomes
  `pulse | (state_next & mask(rsel))`. Because the group is aligned, that is an OR of up to 4
  low address bits with a 5-way mask (rsel 0..4), not an adder: 4 LUTs, about one LUT level
  in front of the pulse RAM's address register. If that level does not fit at E2, register
  the drawn bits a stage earlier: the next state can be computed one cycle ahead (it depends
  only on the state and whether the previous entry drew), so the address OR sees only
  registered inputs. The drawn state rides the record for the trace.
- The seed command: a write of the state register from the command decoder (the path the
  slot writes take), applied at arrival.
- Cost per player: 32 FF (state) + the xorshift next-state (each output bit an XOR of up to
  8 state bits: ~32-48 LUT6, with the seed load mux folded in ~50-70) + ~6 LUT (mask, OR,
  draw enable) + 3 bits per schedule entry. About 75 LUT and 35 FF per player, ~1.2 k LUT for
  16 players (0.3 % of the ZU49DR). No fan-out between players, nothing in the sequencer
  (where the x16 build's worst path is). Nothing after the pulse read changes: the record and
  FIFO widths stay as they are.

## Equivalence plan

1. Lean model (slab/verify/qick2-player, QickPlayer/Model.lean): add the state and the draw
   rule; export traces with random entries; the emulator replays them exactly (as
   test_replay_lean_traces does today).
2. RTL bench (slab/sim/qick2_player tb_replay): random-entry tables, record for record
   against the emulator, including a seed command, missing entries and missing drawn pulses.
3. top_emu: the conductor seeds and starts N tones; board test q2t15_rb (another agent is
   writing it) gets a rate-only part at 2 G per gate, then RB on q1.

## Emulation results (2026-12-21, player_emu with random entry select)

`slab/sim/qick2_randseq/rb_emulate.py M N GROUP`: 1e5 random gates at 2 G each plus the
recovery, recovery computed from the seed with the actual entries' unitaries. Every run: no
flag, a gate start every 2 cycles, every played entry the one the seed's walk names, the
ideal qubit driven by the emulated pulses back in |0> after the recovery, shot 372.0 us.

| group | players | P(0) after recovery (worst) | P(0) if the recovery assumed phase copies of +X/2 | entry chi2 | emulator |
|---|---|---|---|---|---|
| separate (4 entries, own gains and phases, small calibration differences) | 1 | 0.999999999 | 0.917 | 1.6 / 3 dof | 1.7 s |
| separate16 (x 4 virtual Z) | 1 | 1.000000000 | 0.972 | 8.8 / 15 | 1.8 s |
| mismatch (-X/2 1 % stronger) | 1 | 0.999999999 | 0.061 | 1.6 / 3 | 1.8 s |
| separate | 16 | 0.999999998 | 0.914 (mean) | 10.4 / 3 (chance: see Semantics) | 27.8 s |
| separate16 | 16 | 0.999999998 | 0.916 (mean) | 22.1 / 15 | 28.8 s |
| mismatch | 16 | 0.999999998 | 0.489 (mean) | 10.4 / 3 | 28.3 s |

So entries calibrated apart cost nothing as long as the recovery uses them; a recovery that
assumed phase copies would be wrong by the accumulated difference (P(0) 0.06 to 0.97).

`rb_walk_check.py`: RB on this walk measures the gate error: over-rotation 1 % (delta =
0.0157 rad), 40 seeds per length, m up to 3000: fitted r = (1-p)/2 = 3.99e-5 (4 entries) and
4.28e-5 (16 entries with virtual Z) against 1 - F_avg = 4.11e-5 (ratios 0.97, 1.04).

## Beyond the rotating wave: is a phase-shifted X/2 a Y/2 at 4 ns?

`beyond_rwa.py`: a transmon (f01 1924.17 MHz, anharmonicity -200 MHz; 3 levels, and 2 levels
to separate the counter-rotating terms from leakage) driven in the lab frame, no RWA, by the
DAC samples the player emulator produces (Ev.samples: per-sample phase word and gain, Hann
envelope, DRAG on the quadrature for 3 levels; zero-order hold at 8601.6 MS/s). X/2
calibrated (drive scale, DRAG, virtual Z before and after) at one start cycle; the same pulse
with the phase word + a quarter turn scored as Y/2 with the same corrections ("Yshift");
the best Y/2 (scale, DRAG, phase, corrections free); and the calibrated X/2 played at the
other 15 start cycles of a 16-cycle period (the carrier-envelope phase moves 0.579 turn per
G cycle). Infidelities (average gate fidelity in the qubit subspace):

| levels | T (ns) | X/2 | Yshift | Ybest | Yshift - Ybest | X/2 at other starts (worst extra) |
|---|---|---|---|---|---|---|
| 2 | 3.72 | 3e-14 | 1.1e-10 | 2e-14 | 1.1e-10 | 1.8e-10 |
| 2 | 7.44 | 4e-14 | 8.1e-9 | 3e-14 | 8.1e-9 | 7.9e-9 |
| 2 | 20.46 | 1e-13 | 8e-13 | 2e-14 | 8e-13 | 7e-13 |
| 2 | 40.92 | ~0 | ~0 | ~0 | ~0 | ~0 |
| 3 | 3.72 | 5.1e-3 | 5.1e-3 | 5.1e-3 | 8.1e-6 | 8.8e-6 |
| 3 | 7.44 | 2.4e-4 | 2.4e-4 | 2.4e-4 | 3.8e-8 | 2.4e-8 |
| 3 | 20.46 | 1e-10 | 7e-11 | 4e-11 | 3e-11 | ~0 |
| 3 | 40.92 | 7e-13 | 3e-12 | 8e-13 | 2e-12 | 3e-12 |

(Without DRAG the 2-level penalty at 3.72 ns was 1.7e-8 and the 3-level gates leaked 15 %.)
Reading: for an ideal linear single-photon drive by direct synthesis, the beyond-RWA penalty
of a phase-only Y/2 is ~1e-5 at 3.7 ns and ~1e-8 at 7.4 ns, far below the gate's own error
(leakage, 5e-3 and 2.4e-4); the same entry at different start cycles differs by the same
order. Phase-only is good enough for this drive down to 4 ns. The reasons to keep separate
entries are the other items under "Why not phase bits" (chains, drive types, separate
calibrations), which this model does not contain; entry select covers them at no extra cost.

## Open questions for the lab head

1. Group size: up to 16 entries per random group (4 bits). Enough, or should rsel reach 32
   or 64 (e.g. 24 Cliffords as single composite entries)? Each step adds one bit to every
   schedule entry and one address bit to the OR.
2. Recovery: software (PS precompute with matrices; conductor 8.2 ms per 1e5-gate channel for
   nominal groups) as designed, or also the hardware Clifford tracker (E)?
3. Simultaneous RB: independent seeds per channel (crosstalk shows as extra decay), or also
   a mode with the same seed on several channels?
4. Physics vs. stress: 1e5 gates at 3.7 ns is 372 us, longer than q1's T1 (~300 us); RB
   lengths that fit coherence are ~1e3-1e4. 1e5 is the rate and endurance test.
