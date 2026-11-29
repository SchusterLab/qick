# QICK II tone player in SystemVerilog (proposal section 8, step 2)

Status: 2026-11-29. Simulation only (xsim 2024.1). No synthesis or implementation was
run. Branch `lab/qick2-player`, from `lab/qick2-design`, with `lab/qick2-generator`
merged in.

| What | Where |
|---|---|
| Player RTL (one tone) | `firmware/ip/qick2_player_v1/src/qick2_player.sv` |
| Replay bench, word layouts, replay driver | `slab/sim/qick2_player/{tb_replay.sv,layout.py,replay.py}` |
| Worked examples as replay cases (from the emulator) | `slab/sim/qick2_player/examples.py` |
| Player into candidate B, DAC samples compared | `slab/sim/qick2_player/gen_check.py` (bench: `tb_replay.sv` with `-d GEN`) |
| Mutants (does the replay catch bugs?) | `slab/sim/qick2_player/mutants.py` |
| Everything in order | `slab/sim/qick2_player/run.sh WORK_DIR` |
| Model export with fixed build parameters | `lake exe player export N SEED FILE SPC PW F S OVERLAP_OK RF GW SW L` |

The rules are those of `qick2-player-model.md` (the Lean model `QickPlayer/Model.lean`).
The RTL follows the model cycle for cycle: same phases in the same order, same records,
same flags, same first-fault latch.

## Results

| Check | Runs | Outcome |
|---|---|---|
| Replay of Lean-model runs, record for record and flag for flag | 320 random runs in 4 build configurations (13,751 records, 7,875 pulse starts, 160 runs with a flag; every record kind occurs) | all identical |
| Worked examples (expected log from the emulator) | 11 cases: RB-like sequence with a pulse on every clock for 10,000 cycles; active reset by lookup (ground, excited, result too late); nested delay x frequency sweep and a swept offset past the block end; chirp with rf = 0 and with rf = 16 plus a gain ramp; overrun and queued command flagged when due; an entry late by exactly 256 cycles | all identical (10,093 starts) |
| The 330 cases (before the 256 case was added), every start command sent up to 7 cycles ahead with its time | 330 | all identical |
| Mutants (one-line bugs in the RTL) | 8 | 7 caught by the random runs; the 8th (8-bit late compare) only by a directed case, added |
| Player records into candidate B's datapath | 2 short sequences | back-to-back sequence: all 768 samples of 48 clocks bit-exact; sub-clock pulse: 48 samples differ, as expected (see "Generator") |

The four configurations (SPC, PW, RF, GW, SW, F, S, L, overlap allowed):
(4, 8, 3, 10, 8, 2, 4, 3, no), (3, 6, 0, 10, 5, 3, 3, 2, yes), (1, 5, 2, 10, 10, 1, 1, 1, no),
(16, 32, 16, 16, 12, 2, 4, 3, no). Small widths reach every wrap; SPC = 3 and F = S = 3
exercise the "taken mod N" rules with non-powers of two; the last is the emulator's
default configuration except SW (see "Model and RTL differences", 3). The worked
examples run in the default configuration (SW = 32) and in rf = 0.

Run time: about 2.5 minutes for the 330-case replay, niced, on the loaded machine (most
of it elaboration of six configurations).

## Design

### Interface

- `t_now`: the player's time in clock cycles, the absolute time base shared by players.
- Table write ports: one synchronous write port per table, packed words (layouts: the
  typedefs in the RTL; `layout.py` packs the same words). Slot steps per (slot, level),
  loaded depths (nP, nS, nB). Tables must not change while a block using them runs
  (the model's tables are fixed).
- Run-time inputs of a cycle: one start command (block, time), a write enable and value
  per slot base and per frame register, a write enable and value per result-bus bit.
- Outputs: the pulse-start record, one per clock at most (resolved frequency, start phase,
  frame value used, pulse phase, gain, envelope address, duration in samples, frequency
  and gain rate, the phase the ramp end gives the frame, sub-clock offset, t_abs, and for
  checking: scheduled time, block, schedule address, pulse index, end of earlier pulses);
  the sticky flags late, overlap, stale, underrun plus `fl_cmd_lost` (not in the model);
  the first fault (kind, cycle, block, schedule address when it is an entry); readable
  state (running, block, iteration, entry index, iteration start, queued commands); and a
  trace of every record of the cycle, used by the replay.

### Pipeline and the mapping of model time

```
cycle t      control stage: model cycle t, phases 0 (inputs), A (boundary), B (command),
             C (one schedule read); next state registered. Pulse-table read issued.
t+1, t+2     pulse-table read (registered output, 2 cycles); token and slot snapshot alongside
t+2 -> t+3   resolve slot sources from the snapshot taken at the iteration's start
t+3 -> t+4   products: freq x t_abs (start phase), dur x (dur - 1) (ramp end)
t+4 -> t+5   frate x tri(dur): the phase a continuous ramp end gives the frame
t+5          frame stage: frame writes of model cycle t (delayed 5 cycles), then the
             pulse's frame updates; end of earlier pulses (overlap); flags and first fault
             from the cycle's records (delayed 5 cycles) in the model's order
t+6          outputs: start record, records, flags, first fault of model cycle t
```

- **Model cycle t is the clock cycle in which `t_now = t` at the control stage.** Every
  input except frame writes is taken in that cycle, as the model's phase 0 takes it.
  Frame writes are taken with the same cycle number and applied in the frame stage before
  that cycle's pulse, which is the model's order (frames are used nowhere else).
- **Fixed lead: P_OUT = 6 cycles** from the control stage to the start record; with
  candidate B's core (24 cycles from pulse state to DAC word) and the one-cycle adapter,
  31 cycles from the control stage to the DAC word (measured in `gen_check.py`). All
  players of a build share the lead, so it is a constant offset between player time and
  DAC time; the conductor subtracts it.
- **Schedule read one entry ahead.** The schedule memory (synchronous, registered output,
  latency 1) is addressed in cycle t with the entry needed in cycle t+1 (start + k after
  cycle t). Entry 0 of a block comes from a copy in the block-table entry, so a block can
  be entered and its first entry started in the same cycle (rule: "entering a block and
  starting its first entry happen in the same cycle"). The lead between reading an entry
  and the earliest cycle it can start is therefore 1 cycle for entries 1.., 0 for entry 0.
- **One schedule entry per clock, sustained**: the RB example starts 10,000 pulses on
  10,000 consecutive cycles with no flag, through 5 block iterations; the dense model runs
  (one in ten, chained by fixed links and lookups on bits written every cycle) start a
  pulse on every cycle.
- **Flags lag by 6 cycles** (they are latched in the frame stage, where overlap is known);
  the readable state (`st_*`) is the control stage's, current.

### Why some tables are asynchronous (distributed RAM)

The model decides a lookup at the cycle the block's end is taken, from bus bits written up
to and including that cycle, and enters the target and starts its first entry in the same
cycle (proved property (c) relies on this: a dense chain through lookups starts a pulse
on every cycle). The chain bus bits -> target -> block descriptor -> first entry -> its
time-offset slot -> start time -> start is therefore combinational within one cycle,
whatever the memories. The RTL keeps that chain in small asynchronous-read tables:

- block table (one entry per block, with a copy of the block's first schedule entry,
  written by the loader),
- lookup-target table,
- a copy of each pulse's time-offset field (written together with the pulse entry).

The large tables, the schedule and the pulse values, are synchronous memories with
registered outputs. The cost of the asynchronous tables is small in LUTs (below); the
cost in clock rate is not, see "Open points: clock rate".

### Rules where the RTL had to choose (beyond the model)

1. **Start commands carry a time.** A command (block b, time T) may arrive before T; it
   waits in a queue of `CMDQ` (8) entries and is due from cycle T. A command arriving
   after its time is due at arrival. A due command that is not started in the cycle it
   becomes due is late in that cycle (the model's *queued* record); one that starts later
   than T is late when it starts (*cmd* record). With commands arriving at their own
   cycle this is the model exactly; the replay was also run with every command sent 7
   cycles early (below). Commands must be sent in time order; one per cycle.
2. **A full queue drops the newest command** and sets `fl_cmd_lost` (the model's queue is
   unbounded; the model note asked for a flagged fault).
3. **Several commands due in one cycle and not started** (possible only when several were
   queued ahead for the same time) give one trace record with the first one's block and
   a count; the late flag and the first fault are as in the model.
4. **Widths.** Time `TW` bits (48), counters and repeat counts `CNTW` (16), block length
   `LENW` (24), entry time `DTW` (16); the model's numbers are unbounded. Index fields
   (slot, frame, level, bus bit) have fixed widths and are taken mod S, F, L as in the
   model. Immediate gain and duration have their own widths (16).
5. **Reset** clears the player (state, queue, bus validity, slots, counters, frames,
   flags) and not the tables, steps or depths.

## Commands sent ahead

`replay.py --early=7` presents every start command up to 7 cycles before its time
(in order, one per cycle) with its time stamp, as a conductor would. Result: all 330
cases identical to the model (for example, in the first configuration 127 of 148
commands reached the player ahead of their time; the rest are commands in the first
cycles or behind another one).

## Mutants

`mutants.py` replays 170 cases (two random sets and the examples) against eight one-line
bugs: lookup validity window shifted by one; no overrun comparator; no queued
comparator; slot snapshot without this cycle's slot writes; n^2/2 for n(n-1)/2 in the
ramp end; frame write applied after the cycle's pulse; late compared on 8 bits of time;
loop count off by one. Seven were caught (7 to 35 failing cases each). The late compare on
8 bits of time was not: in short random runs no pulse is late by a multiple of 256 without
an earlier fault (the queued and overrun comparators flag most causes first). A directed
case was added, `ex_late_256`: the previous entry's time-offset slot pushes an entry back
exactly 256 cycles inside its block, the only fault of the run. It catches that mutant;
the RTL passes it. Lesson as in the tProc pilot: compare full-width times, and test
lateness by powers of two explicitly.

## Model and RTL differences found

No record, flag or first fault differed between the RTL and the model in the final
replay. What was found on the way:

1. **Rule 5's wording in the model note is narrower than the model.** The note says a bit
   is valid if written in [base, D] with D the scheduled end. The model reads the bus when
   the end is *taken* (`readBits` at the cycle of the boundary, which is later than D when
   the end is late), so writes in (D, t] also count. The RTL follows the model; the note is
   corrected (rule 5 now says [base, t], t the cycle the end is taken).
2. **The export needed one start command per cycle.** The model's random inputs can hold
   two start commands in one cycle (fault-injecting runs); the RTL takes one per cycle.
   `export` with build parameters drops a second start in the same cycle; the default
   export is unchanged (checked: the 300 default runs are identical to the committed traces).
3. **The model cannot export runs with durations from 32-bit slots.** `tri` is defined by
   unary recursion (for the proofs); a slot-valued duration near 2^32 overflows the Lean
   stack. The wide configuration uses SW = 12; the worked examples cover SW = 32 with
   immediate durations. A closed form `n*(n-1)/2` with a lemma would remove the limit.
4. Bench bugs (not RTL or model): string padding in `$fdisplay` of a conditional string
   (6 false failures, all "miss block" records); xsim crashed once on exit after
   `$finish` (not reproducible; the driver runs a crashed simulation once more and
   checks that each case's output is complete).

## Generator: player records into candidate B

`gen_check.py` connects the player's start records to `cand_gen_core` (candidate B's
datapath, from `axis_sg_b_v1`) through a one-cycle whole-clock adapter: a record becomes
the pulse state for ceil(dur/16) clocks from its start clock (replacing what was
playing), with phase input = frame + pulse phase, so the core's `pinc x t + phase` is
the model's start-phase rule. Envelope memory: 256 words, 3-cycle read, as in `cand_gen.sv`.

- **`gen_seq`**: pulses at clocks 0, 1, 2-3, 4, 5, 8-10 of a 12-cycle block repeated
  twice, four frequencies, five envelopes, a virtual Z (frame increment `before`) and a
  pulse on the incremented frame, a 90-degree pulse phase. Expected samples from the
  emulator's records at sample resolution through `numerics.cand_rtl_output`: **48 of 48
  clocks, 768 samples, bit-exact**, offset 31 cycles; the player's records match the
  emulator's.
- **`gen_sub`**: one pulse at sub-clock offset 5 with 40 samples. The generator plays 3
  whole clocks from the start clock with the envelope aligned to the clock: **48 samples
  differ** from the sample-resolution expectation (the whole pulse is misplaced by 5
  samples and 8 extra samples play).
- **Chirps** were not compared: candidate B has no frequency or gain ramp.

### What candidate B lacks, and estimates (from the code; nothing built)

| Need | What is missing | Change (estimate) |
|---|---|---|
| Sample-resolution start | `act` is per clock; envelope word n plays on lanes 0..15 of clock n | lane mask for the first clock (lanes >= sub) carried with the pulse state (4 bits through the 23-stage pipeline, decoded at the output mux: ~100 FF, ~40 LUT); envelope sample n must go to lane (sub + n) mod 16, so each clock needs two envelope words and a 16-lane rotate of 32-bit samples (~2.5k LUT, one more read port or a second copy of the envelope memory: +8 URAM, or interleave loading), +1-2 cycles latency |
| Sample-resolution duration | `left` counts clocks | end mask for the last clock (lanes < (sub + dur) mod 16), same cost as the start mask |
| Two pulses in one clock word | the core has one pulse state per clock | with sample resolution, the tail of one pulse and the head of the next share a clock (no overlap needed for that): a second pulse state for the shared word, i.e. a second `pinc x t + phase` (3 DSP) and per-lane select of phase, envelope and gain (~1.5k LUT); or a rule that a clock word holds one pulse per tone, which the player would then have to flag |
| Frequency ramp | phase is `pinc x (t + j) + phase` with a fixed `pinc` | phase accumulators per pulse from its own start (lane 0: two 48-bit adders per clock), the per-lane `F_k x j` term already exists (`pj`, recomputed every clock) but 16 bits wider (rf), plus `r x tri(j)` per lane (shift-adds of a 48-bit r): ~3k LUT, 0 DSP, +2 stages |
| Gain ramp | one gain per word | per-lane gain `G_k + grate x j` (shift-adds, ~1k LUT); the per-lane gain multiply exists; saturation and the *clipped* flag (~0.3k LUT) |
| Interface | the drop-in takes v6's 160-bit wave word, played back to back | an issue stage taking the player's record and the shared time (the adapter in the bench is 20 lines) |

## Estimated resources (from the code, default parameters; no synthesis)

Defaults: SPC 16, PW 32, RF 16, SW 32, F 2, S 4, L 3, TW 48, 256 pulses, 4096 schedule
entries, 256 blocks, 256 targets, 16 bus bits, 8 queued commands.

| Part | Estimate |
|---|---|
| Pulse table, 240-bit words | 256 deep: 4 RAMB36 (4096 deep: 4 URAM) |
| Schedule, 28-bit entries | 4096: 1 URAM or 4 RAMB36 (32k entries: 8 URAM) |
| Block table, 173 bits (about 130 with the next-fields as a union) | 256 deep in distributed RAM: ~700 LUT (~520) |
| Target table 9 bits, toff copy 4 bits | ~40 + ~20 LUT (4096 pulses: ~260 LUT) |
| Control: bus validity (16 x 48-bit compares), queue (8 x 48-bit compares), end and start comparators, slot snapshot and steps (24 32-bit adders), muxes | ~3k LUT, ~2.7k FF (bus 0.8k, queue 0.45k, slots and steps 1k, descriptor and run state 0.3k) |
| Datapath: snapshot and record pipeline, frame stage | ~1.5k FF, ~0.5k LUT |
| Products: freq x t_abs (32 low bits), dur x (dur-1) and frate x tri (48 low bits) | ~12-14 DSP48E2 (the ramp-end product is needed only for `toFrame`; it could be shared or made sequential) |
| Total per tone | ~4.5k LUT, ~4.5k FF, ~13 DSP, 5 BRAM/URAM |

For comparison, candidate B is 51 DSP, 7.2k LUT, 10 RAMB36, 8 URAM per channel.

## Open points

- **Clock rate.** The one-cycle chain above is long: bus-bit validity, target lookup,
  block table, first entry, time-offset slot, a 48-bit add and compare, the next state and
  the schedule address. Rough count 20-30 logic levels: far from 600 MHz (not measured;
  no synthesis was allowed). Options, each a model change to be decided:
  (a) a decision lead: a lookup is decided at D - Λ from bits valid by then, and the
  target's descriptor and first entries are fetched in Λ cycles (the result must then
  arrive Λ cycles before the branch: Λ of a few cycles is ~10 ns at 600 MHz);
  (b) keep the model's timing and hold every candidate successor (repeat, fixed, loop
  body and exit, all lookup targets) prefetched in registers, which limits how short a
  lookup block may be (2^k targets fetched during the block) and would need a flag when
  it is too short; (c) a lower player clock with several entries per cycle. Fixed links,
  loops and commands can be prefetched one cycle ahead without a model change.
- Out-of-context synthesis of the player when the build queue is free (resources and the
  critical path above).
- Command queue depth, and flag clearing other than by reset.
- `tri` in the model by closed form (difference 3).
- Sample-resolution start and duration in the generator (table above): the player already
  delivers sub-clock offset and duration in samples.

## Next steps (not built)

Mixing matrix; predistortion; readout player and the producer side of the result bus;
conductor (tProc v2 first, proposal step 3); AXI register interface for tables, depths,
flags and state; list-stepped slots (proposal 2b). Also: the generator front end for
sample resolution and ramps; the timing decision above.
