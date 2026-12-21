# Random gate sequences played by the player (RB at 4 ns per gate, all channels)

Status 2026-12-21: design, emulator implementation and emulation done (branch
`lab/qick2-randseq`); RTL not changed yet.

## Requirement (the lab head, 2026-12-21)

- "In the sequencer for RB we should be able to play at least 10k gates and probably more
  like 1e5 gates. we could stream things into the sequencer from the riscV core but we
  shouldn't have limitations on that, it's sort of the point of the rebuild"
- "it should be able to keep up at 4ns pulses"
- "And if it sends each gate right ahead of time it's mostly a slower version of our existing
  architecture. One could also recalculate the return pulse and then not need the table"
- "And remember we should be able to do rb on all channels simultaneously"
- "We should be able to figure most of this out in emulation etc"

So: 1e5+ random gates per sequence, one gate per 2 G clocks (32 DAC samples, 3.7 ns at the
g1 images' 8.6 GS/s), on every tone at once, with no per-gate traffic from the conductor or
the PS, and the recovery pulse computed rather than looked up.

## What the player does today

- It starts one record per G clock from its tables, and the generator plays 2-clock pulses
  back to back (slab/tests/test_qick2_player.py `test_rb_pulse_every_clock`). So the rate
  is there. What limits a sequence is where it comes from:
- Preloaded: the schedule has 4096 entries for all blocks together, so a random sequence
  stored as one block is at most ~4000 gates, fewer over many sequences.
- Pushed by the conductor: a push is a staged word plus the push register write (on the
  order of ten conductor clocks with the gate choice, i.e. ~40 ns per gate on G/2). That is
  10x short of 4 ns, and it is the old architecture again (Dave, above).

## Options

**A. A per-player PRNG on the lookup bits.** Each block ends with a lookup on 4 random bits.
A block with a lookup next must be >= dlead - kE = 8 G long, so with 2 G gates each lookup
chooses among 16 fixed 4-gate words: 1 random bit per gate where the 4-axis walk needs 2, and
only 16 of the 256 four-gate words reachable. The random bits must be on the result bus
D_LEAD = 24 G before the block's end, which puts new logic in the sequencer's decision path:
the x16 build's worst path is already in the sequencer (u_player11 aF_r_reg -> rAhz_r_reg,
-0.167 ns). Less randomness, more timing risk. Rejected.

**B. A per-player PRNG as a pulse-field source (recommended).** A pulse-table entry may ask
for random bits: `rph` bits added to its phase (as a multiple of 2^32 / 2^rph) and `rinc`
bits added to its frame increment (a random virtual Z). With rph = 2, one X/2 pulse in a
repeating block becomes a random gate from {+X/2, +Y/2, -X/2, -Y/2}, which generates the
24-element Clifford group; rinc = 2 adds a random quarter-turn virtual Z per gate. A body
block of 3 such pulses (6 G = lmin, so a fixed link after it is legal) repeated up to 65535
times (CNTW = 16) gives 196605 gates back to back, then a tail block with the remaining 0..2
gates and the recovery pulse (gain and phase from slots 0 and 1). Four schedule entries per
tone, no lookups, nothing streamed; every tone has its own generator and seed, so all
channels run independent sequences at once. The logic is in the emitter, not the sequencer.

**C. Wider lookups or more targets.** LW is 4 and the target table is read in
D_LEAD - KE cycles; widening grows the sequencer's decision logic, the timing-critical part.
Rejected.

**D. Per-gate streaming (a gate-index FIFO fed by the conductor or DMA).** Possible, but it is
the "slower version of our existing architecture" for this use, and the traffic grows with
every channel. Not needed for RB with B; kept in mind for arbitrary (non-random) long
sequences.

**E. A hardware Clifford tracker per player (optional addition to B).** 5 flip-flops and a
24 x 4 next table follow the Clifford a player has played; a 24-entry table gives the
recovery's gain and phase. Zero software, fresh seed every shot. Only for Clifford gate
sets. Not needed now (software is fast enough unless every shot needs a new 1e5-gate
sequence on 16 channels; see the budget below).

## Recovery: computed from the seed

The PS (or the conductor) runs the same generator from the seed, multiplies the gates and
loads one recovery pulse: the XY-axis rotation that takes the final Bloch vector n back to
|0> (axis n x z, angle acos n_z; a final Z rotation does not matter before a Z measurement).
That is two numbers, written as slot values before the shot's start command, so the gate
set does not have to be Clifford and no Clifford table is needed (qick.qick2.randseq
`walk`, `walk_unitary`, `recovery`). For a Clifford gate set the conductor can track the
Clifford instead of matrices (`clifford_tables`, firmware/qick2/sw/rb_track.c).

Budget, measured in the top_emu RV32 model (RISC-Q CPI, conductor on G/2 = 268.8 MHz):
rb_track.c replays the xorshift and tracks the Clifford in **25.0 conductor clocks per gate
(93 ns)**, matching the Python model for every channel. So 1e4 gates x 1 channel = 0.93 ms,
1e5 x 1 = 9.3 ms, 1e5 x 16 = 149 ms. RB repeats each sequence for hundreds of shots, so the
recovery is computed once per sequence: the PS can precompute every seed's recovery before
the run, or the conductor between sequences. Only "a new 1e5-gate sequence on 16 channels
every 4.5 ms shot" exceeds the conductor (then option E, or the PS).

## Semantics (emulator, player_emu "random gates")

- Generator: xorshift32 (Marsaglia 13/17/5), 32-bit state, period 2^32 - 1. Seed 0 gives
  0x9E3779B9 (the state must not be 0). Chosen because software replays it in 6 operations
  per draw.
- Draw: a pulse whose entry has rph or rinc nonzero steps the state once when the emitter
  hands its record to the FIFO; r = the low rph bits, r' = the next rinc bits. In a
  fault-free run that is once per played drawing pulse, in schedule order. Pulses without
  random fields do not step it. Missing entries or pulses draw nothing.
- phase: ph0 += r << (32 - rph); frame increment: inc += r' << (32 - rinc) (rinc needs
  when = before or after). The pulse record (Ev) carries the drawn state (`rnd`).
- Seed: command OP_SEED (= 7, `player_drv.cmd_seed`, `Cmd.seed`) writes the state for
  records emitted after its arrival. Send it before the shot's start command (the start's
  first record is emitted at least cnotice - kE = 8 cycles later).

## Register / ABI changes

- Pulse table word: + rph (3 bits) and rinc (3 bits) at the top: PWW 241 -> 247 (if the
  pulse table maps to four 512 x 72 BRAM36s, 288 bits, no new BRAM: to check in the build). Until the RTL has them,
  `player_layout.pulse_word` refuses rph / rinc (a table with them cannot be loaded).
- Command op 7 = seed (data = state). Today's RTL ignores op 7.
- Optional: the state readable on the player's AXI port (debug, and a check that the
  hardware and software are at the same point after a run).

## RTL sketch (not built)

- Where: the emitter. The pulse fields are known after the pulse RAM read (E3/E4 in
  qick2_player.sv). At E4, `draw = valid && !missing && (rph || rinc)`; the state register
  steps when draw (one record per cycle at most, in order, as the emulator's rule). The
  drawn value rides the record to E6; at E6 -> E7 the top 4 bits of ph0 and of inc get the
  r, r' additions (4-bit adders, mod 2^32: no carry beyond bit 31). E7 must then stay a
  flip-flop stage for those fields (not an SRL). The FIFO width does not change (ph0 and inc
  are already in the record).
- The seed command: a write of the state register from the command decoder (the path the
  slot writes take), applied at arrival.
- Cost per player: 32 FF (state) + the xorshift next-state (each output bit an XOR of up to
  8 state bits: ~32-48 LUT6, with the seed load mux folded in ~50-70) + ~8 LUT of adders +
  6 BRAM bits per pulse. About 80 LUT and 40 FF per player, ~1.3 k LUT for 16 players (0.3 %
  of the ZU49DR). No fan-out between players, nothing in the sequencer (where the x16
  build's worst path is).

## Equivalence plan

1. Lean model (slab/verify/qick2-player, QickPlayer/Model.lean): add the state and the draw
   rule; export traces with random pulses; the emulator replays them exactly (as
   test_replay_lean_traces does today).
2. RTL bench (slab/sim/qick2_player tb_replay): random-pulse tables, record for record
   against the emulator, including a seed command and missing entries.
3. top_emu: the conductor seeds and starts N tones; board test q2t15_rb (another agent is
   writing it) gets a rate-only part at 2 G per gate, then RB on q1.

## Emulation results (2026-12-21, player_emu with the PRNG source)

- `slab/sim/qick2_randseq/rb_emulate.py 1e5 1 2`: 100000 random X/2 gates at 2 G each plus
  the recovery: no flag, a gate start every 2 cycles, every axis equal to the seed's walk,
  P(0) of the ideal qubit driven by the emulated pulses after recovery 1.000000000 (before:
  0.500), axis counts [24999, 25006, 25159, 24836] (chi2 2.1, 3 dof), shot 372.0 us,
  emulator 1.9 s.
- `rb_emulate.py 1e5 16 2`: 16 players, independent seeds: all pass, worst P(0) after
  recovery 1.000000000, axis counts over 1.6 M gates chi2 1.7, emulator 30.9 s.
- `rb_walk_check.py`: does RB on this random walk measure the gate error? Over-rotation 1 %
  (delta = 0.0157 rad), 40 seeds per length, m up to 3000: fitted r = (1-p)/2 = 3.99e-5
  (no virtual Z) and 4.28e-5 (random virtual Z) against the Clifford-twirl prediction
  1 - F_avg = 4.11e-5 (ratios 0.97 and 1.04, within the seed scatter).
- `rb_track_cost.py`: conductor 25.0 clocks per gate (above).
- Tests: slab/tests/test_qick2_randseq.py (draw rule, virtual Z, reseeding, builder checks,
  seed command word, the RTL encoding refused, Clifford table, RB with recovery for
  m = 1, 2, 3, 1000, 3001, two players); every existing qick2 test passes.

## Open questions for the lab head

1. Gate set: is {+-X/2, +-Y/2} with random quarter-turn virtual Z enough, or should each
   player have a small random-parameter table (e.g. 16 entries of gain, phase, increment)
   so the random gate can be anything (X, X/2, identity, non-Clifford sets, interleaving)?
   The table costs ~1 kbit of LUTRAM per player.
2. Recovery: software (PS precompute; conductor 9.3 ms per 1e5-gate channel) as designed,
   or also the hardware Clifford tracker (E) for a fresh sequence every shot?
3. Simultaneous RB: independent seeds per channel (crosstalk shows as extra decay), or also
   a mode with the same seed on several channels?
4. Physics vs. stress: 1e5 gates at 3.7 ns is 372 us, longer than q1's T1 (~300 us); RB
   lengths that fit coherence are ~1e3-1e4. 1e5 is the rate and endurance test.
