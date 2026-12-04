# QICK II tone player in SystemVerilog (proposal section 8, step 2)

Status: 2026-11-30, seventh round: timed slot writes flagged when late (rule 20), three
ramp ends (coherent, the lab head's rule, is the default), a CHIRP build option, and
integration beside the tProc. **Timing met at 599.04 MHz, placed and routed out of
context: WNS +0.015 ns, WHS +0.031 ns** (CHIRP = 1; 9,444 LUT, 10,859 FF, 21 DSP48E2,
12.5 BRAM tiles, 0 URAM). Three runs; the first missed by 73 ps and was fixed in the RTL
(the dispatcher's record payload moved to a LUT-RAM FIFO, and three smaller fixes).
Section "Seventh round". The sixth version (expander and dispatcher, rule 19) had
routed WNS +0.030 ns; earlier versions below. Branch `lab/qick2-player`, from `lab/qick2-design`,
with `lab/qick2-generator` merged in.

| What | Where |
|---|---|
| Player RTL (one tone) | `firmware/ip/qick2_player_v1/src/qick2_player.sv` |
| Replay bench, word layouts, replay driver | `slab/sim/qick2_player/{tb_replay.sv,layout.py,replay.py}` |
| Worked examples as replay cases (from the emulator) | `slab/sim/qick2_player/examples.py` |
| Player into candidate B, DAC samples compared | `slab/sim/qick2_player/gen_check.py` (bench: `tb_replay.sv` with `-d GEN`) |
| Mutants (does the replay catch bugs?) | `slab/sim/qick2_player/mutants.py` |
| Everything in order | `slab/sim/qick2_player/run.sh WORK_DIR` |
| Model export with fixed build parameters | `lake exe player export N SEED FILE SPC PW F S OVERLAP_OK RF GW SW L DLEAD TLEAD LW LMIN` |
| Out-of-context script | `slab/sim/qick2_player/ooc.tcl` |

The rules are those of `qick2-player-model.md` (the Lean model `QickPlayer/Model.lean`).
The RTL follows the model cycle for cycle: same phases in the same order, same records,
same flags, same first-fault latch.

## Results

Third version (2026-11-29):

| Check | Runs | Outcome |
|---|---|---|
| Lean model with the two new rules (time-offset lead, bus validity since entry) and the lookup width; proofs rebuilt | `lake build`; search 20000 draws | 0 failures (numbers in the model note) |
| Replay of Lean-model runs | 320 random runs in 4 configurations, lookup widths 4, 2, 0, 4 | all identical |
| Worked examples | 15 cases (new: `ex_stream_wait`, the schedule stream queue filling behind a waiting entry) | all identical |
| All cases, commands 2 and 7 cycles ahead | 334 + 334 before the new example; the 15 examples again after it | all identical (21,778 records, 17,440 starts) |
| Mutants | 17 (new for the counters, the stream, the time-offset lead, the read-ahead) | 17 of 17 caught (1 to 327 failing cases). 16 were caught on the full set; the stream-queue mutant was caught only by `ex_stream_wait`, which was added for it |
| Player records into candidate B | 2 sequences | 768 of 768 samples bit-exact, offset now 41 cycles (P_OUT 6 -> 16) |
| Out-of-context synthesis at 599.04 MHz | 1 | **WNS -2.323 ns after synthesis**, 4102 failing endpoints. The block table was built from flip-flops, not LUT RAM. Stopped before placement (below) |

The four configurations (SPC, PW, RF, GW, SW, F, S, L, overlap allowed, D_LEAD, LW):
(4, 8, 3, 10, 8, 2, 4, 3, no, 3, 4), (3, 6, 0, 10, 5, 3, 3, 2, yes, 3, 2),
(1, 5, 2, 10, 10, 1, 1, 1, no, 5, 0), (16, 32, 16, 16, 32, 2, 4, 3, no, 3, 4). Small widths
reach every wrap; SPC = 3 and F = S = 3 exercise the "taken mod N" rules with
non-powers of two; the last is the emulator's default configuration. Every export uses
the RTL's time-offset lead (tlead = 4).

**Visible timing in this version**:
- command notice: 2 cycles, unchanged;
- decision lead: D_LEAD = 3, unchanged (5.0 ns at 599 MHz; at the pins, a bus write in
  cycle D - 3 reaches the start record at D + 16);
- **new: time-offset lead tlead = 4.** An entry with a time-offset slot starts no
  earlier than 4 cycles after its iteration was entered.
- **new: a lookup bit counts if written since the iteration was entered** (not since
  its scheduled start). This differs only for an iteration that is already late.
- P_OUT = 16: the multipliers are pipelined. Not model-visible.

Run time: about 3 minutes per 334-case replay and about 35 minutes for the mutants,
niced, on the loaded machine.

### Second version (superseded numbers, kept for the record)

| Check | Runs | Outcome |
|---|---|---|
| Replay of Lean-model runs, record for record and flag for flag | 320 random runs in 4 build configurations (11,546 records, 7,293 pulse starts, 577 lookup decisions of which 42 late and 125 stale; every record kind occurs) | all identical |
| Worked examples | 14 cases | all identical (10,097 starts) |
| Commands 2 and 7 cycles ahead | 334 + 334 | all identical |
| Mutants | 13 | all 13 caught |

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

(Second version below. In the third: pulse table 2-cycle BRAM read, sources resolved at
t+3, products MP = 5 stages each, frame stage FS = 15, outputs at t + 16, adapter
offset to the DAC word 41. See "Control stage, third version".)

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
- **Schedule read ahead.** Two read ports, addressed from registers with entries k and
  k+1 of the current iteration; the next cycle uses one or the other as k advanced or
  not. Entries 0 and 1 of a block come from copies in its block word, which covers the
  two cycles after an entry, so a block can be entered and its first entry started in
  the same cycle (rule: "entering a block and starting its first entry happen in the
  same cycle"). Each entry word carries a copy of its pulse's time-offset field.
- **One schedule entry per clock, sustained**: the RB example starts 10,000 pulses on
  10,000 consecutive cycles with no flag, through 5 block iterations; the dense model runs
  (one in ten, chained by fixed links and lookups on bits written every cycle) start a
  pulse on every cycle.
- **Flags lag by 6 cycles** (they are latched in the frame stage, where overlap is known);
  the readable state (`st_*`) is the control stage's, current.

### No table is read and used in one cycle

The first version kept the lookup chain (bus bits -> target table -> block table -> first
entry -> its time-offset slot -> start time -> start) combinational in one cycle through
asynchronous tables, about 20-30 logic levels. This version follows the model's
decision lead (rule 5, `dlead`) and reads every table in one cycle into a register, the
address taken from registers:

| Stage | What | Logic levels (estimate, LUT6 + carry) |
|---|---|---|
| decision, cycle D - 3 (control stage) | bus bits: validity (write cycle >= iteration start, 48-bit compare) and 16:1 select; target address tbase + x (8-bit add) and the short-table check, into a register | ~6 (in parallel with the rest of the control stage) |
| D - 2 | target table (256 x 9, distributed RAM) into a register | ~3 |
| D - 1 | block table at the target's index into a register (the target's word, with copies of its first two entries) | ~3 |
| D (control stage) | boundary taken, word entered from the register; first entry from the copy | see below |
| successors | in the cycle a block is entered: block table at its fixed / loop-body and loop-exit index (two ports from phase A's word, two from the command head's), registered, the pair kept by the entry | ~6-7 (2-level word select from registers, field select, RAM, port select) |
| commands | block words of the first two queued commands, read while they wait | ~3 |
| schedule | ports at start + k and start + k + 1 (12-bit adds) | ~2 + RAM |
| pulse table | addressed by the stage-1 token | RAM only |

D_LEAD = 3 is the smallest lead with this: result bits to target address, target table,
block table, each one stage. `D_LEAD` is a parameter (>= 3; the replay also runs 5).
Deeper memories (e.g. block RAM with its output register at 599 MHz) add one cycle each.

**Remaining critical path: the control stage's own arithmetic**, not a table: the
boundary test (base + len <= t, 48-bit), the word select, the slot snapshot
(base + three level sums, 32-bit), the time-offset select, start time base + dt + offset
(48-bit, three operands) and its compare with t: ~12-16 levels in one cycle (estimate).
It is the model's rule that a slot written in cycle t moves a start in cycle t. Ways
down, none built: precomputed "end due" and "all read" flags and an elapsed-time counter
in place of the 48-bit adds; incremental level sums; or a lead for slot writes as for
results.

### Rules where the RTL had to choose (beyond the model)

1. **Start commands carry a time.** A command (block b, time T) may arrive before T; it
   waits in a queue of `CMDQ` (8) entries and is due from cycle T. A command arriving
   after its time is due at arrival. A due command that is not started in the cycle it
   becomes due is late in that cycle (the model's *queued* record); one that starts later
   than T is late when it starts (*cmd* record). With commands arriving at their own
   cycle this is the model exactly. **A command must reach the player at least 2
   cycles before its time** (its block word is read while it waits); a later one starts
   late (flagged). The model's commands have time = arrival cycle, so the bench sends
   each 2 (or 7) cycles ahead and the RTL exports have no start before cycle 2.
   Commands must be sent in time order; one per cycle.
2. **A full queue drops the newest command** and sets `fl_cmd_lost` (the model's queue is
   unbounded; the model note asked for a flagged fault).
3. **Several commands due in one cycle and not started** (possible only when several were
   queued ahead for the same time) give one trace record with the first one's block (the
   first in arrival order) and a count; the late flag and the first fault are as in the
   model. `replay.py` compares them in this form (the first queued record and
   `MORE_QUEUED n`).
4. **Widths.** Time `TW` bits (48), counters and repeat counts `CNTW` (16), block length
   `LENW` (24), entry time `DTW` (16); the model's numbers are unbounded. Index fields
   (slot, frame, level, bus bit) have fixed widths and are taken mod S, F, L as in the
   model. Immediate gain and duration have their own widths (16).
5. **Reset** clears the player (state, queue, bus validity, slots, counters, frames,
   flags) and not the tables, steps or depths.

## Commands sent ahead

`replay.py` presents every start command 2 cycles before its time by default (the RTL's
command lead), `--early=7` up to 7 cycles before it (in order, one per cycle), with its
time stamp, as a conductor would. Both give all 334 cases identical to the model.

## Mutants

`mutants.py` replays the 334 cases against thirteen one-line bugs: lookup validity
window shifted by one; no overrun comparator; no queued comparator; slot snapshot without
this cycle's slot writes; n^2/2 for n(n-1)/2 in the ramp end; frame write applied after
the cycle's pulse; late compared on 8 bits of time (caught only by the directed case
`ex_late_256`, added in the first version: random runs have no lone lateness by a
multiple of 256); loop count off by one; and, new with the read-ahead: lookup decided
one cycle late; boundary taken before the target word is fetched; schedule port k+1 not
used after an advance; time-offset copy ignored; loop test read ahead without the
block's own level clear. All thirteen were caught, with 1 to 221 failing cases each. Two were caught by the bench's assertion rather than by a record: the loop-count mutant (329) and the read-ahead loop-test mutant (113). That assertion stops the run when a word read ahead is not the successor actually taken, and it stops the whole configuration's simulation.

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
3. **The model could not export runs with durations from 32-bit slots** (`tri` by unary
   recursion overflowed the stack). Fixed: a `@[csimp]` lemma (`tri_eq_triFast`, proved)
   makes compiled code use n(n-1)/2; the proofs keep the recursive definition. The wide
   configuration now runs SW = 32.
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

## Control stage, third version: relative counters and candidates

The coordinator asked for no stage deeper than about 6 logic levels. The second
version's control stage did 48-bit time arithmetic in its loop (base + len <= t, the
slot snapshot sum, S = base + dt + offset <= t, the lookup condition, the bus validity
compares). This version keeps no absolute time in any decision:

- **Relative counters.** `r_r = D - t - 1` counts down; its sign means "the end is due".
  `el_r = t - base` and `elB_r = t - T` (the queue head) count up. `rel_r[i] = el - snap[i]`
  is set when the snapshot is ready. All are RW bits signed: 35 at the defaults, so they
  wrap after 2^34 cycles of one stall. An entry is due when `el - dt >= 0`, or
  `rel[toff] - dt >= 0` with a time offset: one subtract and a sign. Absolute base and
  end are kept only for the records, as accumulators beside the loop. S is summed in the
  record pipeline.
- **Candidates from registers.** The three possible entries of a cycle are a repeat (R),
  phase A's successor (A) and the command head (B). For each, the first-entry start,
  underrun flags, lookup decision, next-cycle counters and loop test are computed from
  registers in parallel. The cycle's decisions only choose among them.
- **Current entry in a register** (`ec_r`), with its underrun flags. The next entry comes
  from the block word's four copies (head0-3) or from the schedule stream.
- **Schedule and pulse table in block RAM with output registers** (2-cycle reads). The
  stream reads entries 4.. from the cycle after entry, into a 4-entry queue; entry j is
  in `s_q2` by cycle went + j - 1, just in time for one start per cycle. A simulation
  assertion stops the run if an entry is not there.
- **Slot snapshot in 2 pipeline stages** after the entry (sbase + acc0 + acc1, then
  + acc2 + acc3). It is ready in the third cycle; `rel` follows in the fourth. Hence the
  model's new rule 16 (tlead = 4). Tokens resolve their slot sources 3 cycles after their
  start, when `snap_r` belongs to their iteration (proved in the comment: a later entry
  updates it 3 cycles after that entry).
- **Bus validity** is one "written since entered" bit per bus bit, cleared on entry.
  Hence the model change in rule 5 (bits valid since `went`).
- **Lookup width `LW`** (0, 2 or 4) sizes the bits, count and target-count fields of the
  block word. LW = 0 removes the target table, the lookup pipeline and the TW read port.
  A lookup block then stops the chain; the model has the same rule.
- **Datapath:** the three wide products have MP = 5 register stages each. The frame
  stage was reduced to one add per output: f0 + (incb + inca + q), f0 + incb, and
  f0 + (ft + incb + ph0). The faults other than overlap are found one stage earlier.

## Out-of-context run (2026-11-29, one run, measured)

Vivado 2024.1, xczu49dr-ffvf1760-2-e, clk 1.669 ns (599.04 MHz). One thread, niced, on a
loaded machine (load about 73 on 64 cores). Inputs had an input delay of 0.2 ns.
Configuration, the "typical drive tone": SPC 16, PW 32, RF 16, GW 16, SW 32, F 2, S 4,
L 3, LW 4, D_LEAD 3, TW 48. Depths: 256 pulses, 4096 schedule entries, 256 blocks, 256
lookup targets, 16 bus bits, 8 queued commands. Synthesis took 26 minutes.

| post-synthesis (measured) | value | estimate before the run |
|---|---|---|
| LUT | **137,132** (136,174 logic, 958 memory) | ~13k (7.6k block table + control + datapath) |
| FF | **76,588** | ~7k |
| DSP | 14 | 12-14 |
| Block RAM | 14 tiles (4 RAMB36 + 20 RAMB18): pulse table and schedule | 8 RAMB36 |
| URAM | 0 | 0 |
| WNS | **-2.323 ns**, TNS -2870 ns, 4102 failing endpoints of 153,288 | > 0 |

1. **The block table was not mapped to LUT RAM.** `bmem` is an array of a packed
   struct with seven read ports. Vivado built it from 256 x 273 = 69,888 flip-flops and
   wide multiplexers ("Potential runtime issue for 3D-RAM or RAM from record/structs").
   That accounts for about 70k FF and most of the 137k LUT. Fix: declare it
   `logic [BWW-1:0] bmem [256]` and cast on read, or instantiate one RAM256X1D column per
   port with a macro. Not run.
2. **The worst path is the decision chain, not arithmetic** (13 LUT levels, -2.32 ns,
   unplaced estimate):
   - condC_r -> phase A's successor-is-missing flag -> entA / "still running after A";
   - -> `popped` (phase B waits for A);
   - -> `ent`;
   - -> `goC` (phase C waits for "no entry") -> `take`;
   - -> stream queue count -> queue write enable.

   The 1000 worst endpoints have 8-14 levels. The counters did their job: no 48-bit
   compare or add appears on the reported paths. The phase order A -> B -> C is still
   evaluated in series in one cycle.
3. The run was **stopped after synthesis, at the start of opt_design**. The result is a
   miss, and placing 137k LUT of register-file multiplexers would have taken hours on
   one thread without saying anything about the intended design. No further run without
   checking back.

What I would change next, in order:
1. The block table as a plain-vector LUT RAM (above). Then confirm the ~7.6k LUT estimate.
2. **Cut the serial phase chain:**
   - register A's outcome flags one cycle ahead (`A_stop`, `A_bm` and `runA` depend
     only on registers, except `fireA`);
   - compute `goC`, `take` and the queue's push/pop for "no entry" and for each candidate,
     and select by `ent` last;
   - give the stream queue a one-hot count;
   - keep `popped` = idle & due & word-ready as a registered prediction where possible.
   The target is ~6 levels: decisions as ANDs of registered flags feeding final muxes.
3. Then one more out-of-context run. The next deepest items, by estimate: the 16:1
   bus-bit selects, the queue's 48-bit due compares from `t_now + 1`, and the frame
   stage's 32-bit adds.

## Seventh round: slot-late flag, third ramp end, CHIRP option, integration (2026-11-29)

The coordinator's direction (his rule choices; the lab head can overrule them): flag a
slot write that arrives too late for the iteration it was meant for; a three-way ramp
end only if it costs no DSP; DSP use as a build parameter; the player beside the tProc.

**Timed slot writes (model rule 20).** Ports `tslot_valid`, `tslot_idx`, `tslot_data`,
`tslot_time` (T: the first iteration start that must see the value). On arrival
xs = T - t_now - KE.

- xs <= 0: the write is late. It is applied now, a `slotLate` record is made, and the
  sticky `fl_slot_late` flag is set. A held write of that slot is cleared.
- xs > 0: the write is held. Each slot holds one write, with a down-counter of xs - 1
  and a "due next cycle" bit. It is applied at T - KE, after that cycle's untimed
  writes (the model's order).
- A second timed write of a slot that already holds one is also late. It replaces the
  held one.
- The late record joins the fault merge one stage before the short-notice record. The
  first-fault latch carries `ff_slot` (the fault was a slot write; the block field then
  holds the slot).
- Untimed `slot_we` writes are unchanged.

Cost: per slot, a 32-bit value, a TW-bit counter and two bits; one TW-bit subtract on
arrival. Estimate, from the code: about 4 x (32 + 48 + 2) FF, about 250 LUT. The
measured at synthesis: see the table below (+745 LUT and +418 FF against last round's RTL, including the third ramp end).

**Ramp end, three ways.** `ramp_end` is 2 bits in the pulse word (PWW + 1): 0 coherent,
1 continuous at the final frequency, 2 continuous at the starting frequency. The
existing products serve all three, q = (frate tri(dur) >> RF) - (bit 0 ? f-shift
product : 0), with the mux after the multiplier. **Measured at synthesis: 21 DSP, as
before.**

**The lab head's phase rule after a chirp** (2026-11-29): "the phase should be what the
phase would have been if the starting frequency had been running the whole time, i.e.
sin(w0 (t - t0))". That is the `coherent` ramp end (encoding 0), the default in the
model, the emulator, the driver and the table word (a zeroed field is coherent).
`chirp_check.py WORK GEN_ROOT` states it literally:

- The program: a pulse at w0, a chirp w0 -> w1 (165 samples, ending inside a clock), a
  later pulse at w0, then a pulse at w1. The reference is one uninterrupted w0 tone from
  the same start.
- The path: player RTL -> the generator branch's `cand_gen_core` (SR = 1, RAMPS = 1;
  bench `tb_replay.sv -d GENR`, records mapped field for field) -> DAC words, compared
  with that branch's bit model `gen_model.py`.

Results (measured, xsim 2024.1):

| Ramp end | Records vs emulator | DAC words vs bit model | Later w0 pulse vs uninterrupted w0 tone (bit model and RTL) | Frame after the chirp |
|---|---|---|---|---|
| coherent (default) | match | 70/70, 0 samples differ | **identical, 64/64 samples** | unchanged |
| toFrame | match | 70/70, 0 | 64 of 64 differ | moved by q = 0xa693e80b |
| toFrameStart | match | 70/70, 0 | 64 of 64 differ | moved by q = 0x210803c2 |
| (reference) | match | 70/70, 0 | - | - |

During the chirp, in all three settings, the first sample has exactly the coherent w0
phase, w0 t_abs + frame + phase, and its sample equals the reference's. After n samples
the phase leads the w0 tone by floor(frate tri(n) / R), for all 165 samples. The ramp-end
setting changes only the frame left for later pulses, never the chirp.

**CHIRP build parameter.** `CHIRP = 0` ties frate, grate and ramp_end to 0 at the
table read and forces the ramp products' inputs to 0, so synthesis removes the
frequency and gain ramp multipliers, the ramp-end products and their pipeline
registers. Pulse table words keep their width: the fields are ignored (synthesis trims
the unused table bits, one RAMB18 fewer).

**Out-of-context synthesis** (xczu49dr-2, 599.04 MHz, synthesis only, no place and route;
measured 2026-11-30, niced, one run at a time):

| Build | WNS (synthesis) | LUT | FF | DSP48E2 | BRAM tiles |
|---|---|---|---|---|---|
| Last round's RTL (reference, `c4a394fa`) | +0.071 ns | 9,777 | 10,835 | 21 | 12.5 |
| This round, CHIRP = 1 (slot-late, three ramp ends) | +0.046 ns | 10,522 | 11,253 | **21** | 12.5 |
| This round, CHIRP = 0 | +0.071 ns | 9,528 | 10,248 | **3** | 11.5 |
| This round, CHIRP = 1, KE = 14 | +0.013 ns | 10,401 | 11,261 | 21 | 12.5 |

What the numbers show:

- **Three-way ramp end: no extra DSP** (21 = 21).
- **The slot-late logic and the 2-bit ramp end** cost 745 LUT and 418 FF, and 25 ps of
  synthesis slack. The worst path is the dispatcher's record-valid fan-out
  (Rv -> R[0].S clock enable, 4 levels), not the new logic.
- **Chirp off** drops 18 DSP, 994 LUT, 1,005 FF and one RAMB18. That is more than the
  estimated "about 13 DSP": the 13 of the fifth and sixth versions already included the
  ramp products of the old two-way ramp end. The 3 DSP left are the start-phase product
  f x t_abs. What falls away: the frequency and gain ramp products (frate x sub,
  tri(sub+1), sub x grate), the ramp-end products (frate x tri(dur), frate x dur,
  dF x (t_abs + dur)), their pipeline registers, and the pulse-table bits of frate,
  grate and ramp end.
- **CHIRP = 0 replay:** the chirp-free cases (frate = grate = 0, from the r8 traces and
  the examples) replay identically against the model's expectation: see "Checks".
- **kE = 14 is not adopted.** It holds timing at synthesis only by +0.013 ns. The worst
  path is the sequencer's rA -> bF decision (7 levels, two CARRY8), which kE moves.
  Last round, routing cost 41 ps against synthesis (+0.071 -> +0.030), so 14 would
  most likely fail after routing. **kE stays 16** (26.7 ns of slot-write and entry
  lead). This is a synthesis-level judgement; kE = 14 was not placed and routed.
- **Placed and routed (2026-11-30), CHIRP = 1, measured.** Out of context, niced, one
  run at a time, started only when no other Vivado job was using CPU. Same flow as last
  round (phys_opt AggressiveExplore after placement and after routing).

  | Run | RTL | Synthesis | Placed | After phys_opt | **Routed** | Routed WHS |
  |---|---|---|---|---|---|---|
  | 1 | as committed in 7d5b533c..f64c1a8f | +0.046 | +0.007 | +0.007 | **-0.073** (122 endpoints) | +0.028 |
  | 2 | fixes a-d below | -0.075 | stopped after synthesis | | | |
  | 3 | fixes a, b, c, e (final) | +0.007 | -0.054 | -0.006 (2) | **+0.015** (0 failing) | +0.031 |

  Final routed resources: **9,444 LUT** (1,365 as memory), **10,859 FF**, **21 DSP48E2**,
  12.5 BRAM tiles, 0 URAM. Last round's routed build had 9,185 LUT and 11,205 FF.

  Run 1 missed in four groups. The fixes are equivalent RTL; replay is identical after
  each.
  - (a) Block RAM -> 48-bit successor add `D_succ_r` (7 levels). `S_r` had become the
    RAM's output register, so the add started at the RAM. Fix: the successor's length
    in its own fabric register, `Slen_r` (dont_touch).
  - (b) The hold counter of rule 20: `th_c <= xs - 1` put a second 48-bit chain after
    the arrival's subtract. Fix: count one higher, `th_c <= xs`, last cycle at
    `th_c == 2`.
  - (c) The slot-index fan-out (`e5.sid`, fan-out 124) into the slot-sourced fields of
    the entry pipeline. Fix: `max_fanout` on `e5`.
  - (d) The dispatcher's record enables (`Rv[0]` fan-out 357, enable fan-out 333 per
    record). `max_fanout` on `Rv` made synthesis restructure the enable into 5 levels
    (run 2, -0.075 at synthesis), so it was withdrawn.
  - (e) **The real fix for (d):** records leave the dispatcher in arrival order, so
    their payload (everything but the start time S) now goes into its own LUT-RAM FIFO,
    `pbuf`, depth 2 FIFO. Every good arrival writes it, every start reads it. The 4
    record registers and the FIFO RAM keep S only (synthesis trims the rest). That
    removed about 1,000 FF and the wide enables.

  Run 3's worst routed path is the command queue's 49-bit countdown `cq_x` (8 levels).
  This round did not change it. If a later change costs margin, the next fix is a
  split counter: low 16 bits, and a high part stepped by a registered "low is zero"
  flag.
- Replay of the final RTL: 358 cases (r8 traces and the examples), 22,157 records,
  identical. New examples `ex_slot_at_kE1`/`kE2` (a timed write held one and two
  cycles) catch the "held write applied a cycle late" mutant directly; before, only
  the random traces caught it.

**Integration.** `qick2-player-integration.md`: the wrapper `qick2_player_axi`, the
block-design option, the driver, and the bench of tProc port, player and generator
(matched sample for sample, flags read back, with this tree's generator and the
generator branch's latest; T_OFF = 20 measured).

**Checks** (measured):

| Check | Result |
|---|---|
| Lean `lake build` | proofs build, no sorry |
| `player search 5000 SEED`, SEED 1..6 | 0 failures; 11,108 late timed writes, all flagged at arrival (model note, rule 20) |
| Replay: r8 traces (seeds 101-104, 80 runs each, with timed writes and the third ramp end) and the examples | 353 cases, 22,065 records, 16,374 starts: identical; again with commands 9 early: identical |
| New examples | `ex_slot_at_*` (kE ahead, early, 1 late, over a held write, mixed with untimed), `ex_chirp_start_freq`, `ex_queued_notice15/16/17` |
| Emulator tests | 22 pass |
| CHIRP = 0 (final RTL): replay of the chirp-free cases (frate = grate = 0) of the r8 traces and the examples | 184 cases, 16,587 records, 13,650 starts: identical |
| Final RTL (after the routing fixes): replay of r8 traces and the examples | 358 cases, 22,157 records: identical |
| Final RTL: `chirp_check.py` (the lab head's rule, through the generator branch's core) and `integ_check.py` (tProc port -> wrapper -> player -> `sg_b_top`) | as before: all DAC words equal; the later w0 pulse identical to the uninterrupted tone (coherent); integ_seq and integ_late 60/60 words, flags and counts agree |
| Mutants | 37: 36 caught. The miss is "late compare on 8 bits of time", equivalent as before. Four are new: a timed write 1 cycle late not flagged, a write over a held one not flagged, a held write applied a cycle late, toFrameStart as toFrame. "An arrival due now not recorded as queued" was caught by the earlier random traces (4 cases) but not by the new ones. A directed example, `ex_queued_notice16` (a start with exactly kE of notice while a block runs), now catches it |

## Sixth version: expander and dispatcher (2026-11-29)

The coordinator's direction after the fifth version (his rule choices, recorded as such;
the lab head can overrule them): stop deciding everything in step with absolute time.
Two stages: an EXPANDER with no absolute time in its decisions, running ahead as far as
a FIFO allows, and a trivial DISPATCHER at the full clock; every notice becomes "K cycles
before the affected block's start"; synthesis-only passes (up to three), one full run
only with +0.2 ns and at most 6 levels.

**Structure** (one clock, `clk` = 599.04 MHz; model cycle t handled in clock cycle t+1):

- *Sequencer* (expander, phases A and B): enters the iteration whose scheduled start is
  B at cycle B - kE. Its only view of time is rA = end - kE - t, a 28-bit saturating
  down-counter with "due" and "zero" registered a cycle ahead; each candidate next
  iteration (repeat, successor, queue head) has its rA, end and last flag prepared a cycle
  ahead, so entering is a choice between registers. Recurrences closed in one cycle:
  rA (decrement), the running end D (one add, prepared ahead), loop counters and slot
  accumulators (increment / add, prepared ahead), the next block address.
- *Command queue* (8 slots): each slot keeps x = T - kE - t exactly (49 bits, decrement)
  and a saturated copy for the head's candidate; the arrival's x = cmd_time - t_now is
  formed at the input register, so short-notice and due tests are compares with
  constants.
- *Phase D* (lookup decision), one cycle later: reads the result bits when rA = DK - 1,
  then the target table (LUT RAM), then the target's block word.
- *Emitter*: a queue of 4 iteration descriptors; one record per cycle; 12-stage
  pipeline (schedule read 2, pulse read 2, time offset and start time 2, sources
  resolved from an 8-iteration slot snapshot ring, arrival compares) into the FIFO;
  emits while fewer than FIFO = 32 records are outstanding (credit).
- *Dispatcher*: 4 register slots, each with "S <= t" and "S <= t + 1" prepared ahead,
  behind them a 32-deep LUT-RAM FIFO; pops the head when S <= t (late if S < t).
  Underrun: the expander's *horizon* (the earliest start it could still emit: the head
  descriptor's base, the iteration just handed over, the running block's end, or the
  queue head's time) travels PIPE cycles behind it; no record at the head while the
  horizon says one was due is a *gap*, late at that cycle. Choice of "horizon" over
  explicit gap records: it needs no extra records (the FIFO holds pulses only) and it
  covers the case where nothing is emitted at all (a command not yet started, a long
  block with no entries), which a "next due" field on records cannot.
- *Faults*: each source's faults of model cycle t delayed to stage 14, then the
  first-fault latch one stage later (flags and first fault at t + 16; start records at
  t + 15, unchanged for the generator).

**Leads** (model `Cfg`; cycles, ns at 599.04 MHz):

| Item | Cycles | ns |
|---|---|---|
| Entry lead kE (expander ahead of the start) | 16 | 26.7 |
| **Lookahead K** = decision lead dlead = command notice cnotice | **24** | **40.1** |
| Command word read (cnotice - kE) | 8 | 13.3 |
| Pipeline (emission to FIFO) | 12 | 20.0 |
| Minimum block length for fixed / loop links (lmin) | 6 | 10.0 |
| Minimum lookup block length (dlead - kE) | 8 | 13.3 |
| Slot write seen by iterations starting | >= 16 later | 26.7 |

A result bit, command or slot write later than its lead: a late bit is a stale fault at
the decision; a short-notice command a *short* record (late) at arrival, never started
early; a late untimed slot write goes to the next iteration, not flagged (rule 19: a slot
base is a value, not an event with a deadline). Since rule 20 a timed write
(`slotAt`, with its deadline) is flagged when late: section "Seventh round". **Minimum gap after a
branch: 0** (a lookup block of at least 8 cycles with its bits by end - 24); fixed chains
are gapless and unlimited (searched, model note (c)). **Feedback cost** result bit to
the first conditional DAC word: 24 + 40 = 64 cycles, 106.8 ns (gen_check offset 40,
model cycle to DAC word).

**Checks** (on the final RTL):

| Check | Outcome |
|---|---|
| Lean: `lake build`; `player search 3000` incl. the new "no flag-free run differs from the intended schedule" | 0 failures (model note) |
| Replay: 320 model runs (4 configurations, K = 20..30, FIFO 8..32, LW 0/2/4) and 27 examples | 347 cases, 22,391 records, 16,746 starts: identical (final RTL); again with every untimed command 9 cycles early: identical |
| Candidate B driven by the player | gen_seq bit-exact (offset 40); gen_sub 48 samples differ (sub-clock start, as before) |
| Emulator tests | 15 pass |
| Mutants | 33 (all new for this structure, one for the new ramp-end rule): 32 of 33 caught on the final RTL. Five were first aimed at logic the registered decisions had made dead or check-only (boundary readiness `lrdy`, `dueA_r`, `rd_n`) or did not compile (`efin` used before its declaration); retargeted to `gAn`, `aFn`, `rdHn` (and the declaration moved) and rerun: all caught ("iteration entered one cycle early" also trips the self-check of the registered decision). "Start command does not clear the loop counters" was not caught by the 346 cases; a new example `ex_cmd_clears_counters` (a chain that stops inside a counted loop, then a second start) catches it. "Missing pulse not detected" is caught by the replay failing to parse the RTL's output (X values), not by a record difference. Not caught: "late compare on 8 bits of time", observationally equivalent (below) |

**The uncaught mutant "late compare on 8 bits of time"** (`pr.late` compares S and t on
their low 8 bits, so a start 256k cycles late would not set the late bit). Settled as
observationally equivalent, by a searched property, not a proof: in every run of `player
search 3000`, every late start (9186) is preceded, at a strictly earlier cycle, by a late
fault of another record (`late starts preceded by an earlier late fault of another
record: 0 not preceded`). So when a late start happens the sticky late bit is already
set and the first-fault latch already holds an earlier fault; the start record itself
(cycle, scheduled cycle, every field) does not depend on `pr.late`, and there is no late
count. Why it holds (argument): a record due at S that starts at t > S was not at the FIFO head
at cycle S. Either an earlier record held the head, and that one was late too (take the
first late record), or the FIFO was empty at S with the record not yet arrived; then the
expander's horizon, which the dispatcher sees PIPE cycles late, was at most S (the
record was not yet emitted, and its S is at or after the horizon), so a gap is flagged
at S at the latest, before t. The search confirms it, including the upstream causes
(late boundary, late or queued command, order) that come earlier still. **Keep the compare:** it is the fault specification's definition of a late
start (`Rec.faults`, used by `flags_iff`), it costs one 48-bit compare, and it is the
only check that would catch a dispatcher bug that starts a record late without a gap.
The mutant stays in the list, reported as not caught and why.

**Synthesis only** (measured, post-synthesis, xczu49dr-ffvf1760-2-e, one clock at
1.669 ns, default parameters):

| Run | LUT | FF | DSP | BRAM tiles | WNS (ns) | Failing endpoints | Worst path |
|---|---|---|---|---|---|---|---|
| s1 | 9,610 | 11,074 | 13 | 13 | -1.445 | 3414 | 11: command-queue "queued now" priority loop -> first fault |
| s2 | 9,861 | 11,438 | 13 | 13 | **-0.237** | 79 | 8: queue slot x -> head candidate (8:1 mux + saturation) |
| s3 | 10,028 | 10,578 | 14 | 12.5 | -0.556 | 139 | 8: ramp product input (dur - 1 before the multiplier) |
| s4 | 9,952 | 10,654 | 13 | 12.5 | **+0.074** | 0 | 4: FIFO register slots (shift enables, fanout) |

s1 -> s2: the queued-command check registered and counted a cycle later; loop-condition
fetch from its registered copy (successor word a cycle later, still inside lmin 6);
first-fault latch one stage after the overlap compare; head candidate in two stages;
dispatcher flags two cycles ahead with one-hot occupancy; credit compares from the
register; descriptor "last entry" registered; phase D's record a cycle later.
s2 -> s3: arrival x at the input register; per-slot saturated x; word facts per slot;
target table in LUT RAM; phase A readiness registered; head-valid and descriptor
counts in flip-flops. Two of these regressed (s3's two worst groups): dur(dur - 1)
before the ramp multiplier (the fifth version's lesson, repeated: the product loses its
input register) and the per-slot word facts written straight from the block RAM's
output into LUT RAM. **Both were undone after s3** (the ramp as dur^2 - dur again; word
facts a cycle later from a register) and the replays rerun (identical); that RTL is
not synthesized: the three passes are used. The other s3 groups: -0.034 (7 levels:
arrival x -> short-notice compare -> first fault), +0.02 to +0.06 (4 levels, fanout of
the entry decision into the iteration registers), +0.08 (FIFO register slots). After s3
the first gate (+0.2 ns, at most 6 levels) was not met; the coordinator then allowed a
fourth pass and relaxed the gate for one full run (WNS >= -0.10 ns after synthesis, at
most 8 levels, the rest fanout or muxes).

**s4** (the coordinator's fourth pass, after the commit of s3): the s3 regressions
undone; phases A and B decide a cycle ahead. An event in cycle t forbids one in t + 1
(rule 18), so the next cycle's boundary and command decisions are formed from the next
values of their inputs assuming no event now, gated by "no event now", and registered
(`aF_r`, `bF_r`, max_fanout 48 so Vivado replicates them); each queue slot keeps "due"
and "zero" two cycles ahead. A simulation check compares the registered decisions with
the original expressions every cycle (never differed in any replay). The short-notice
flag is registered and merged into the fault stream a stage later at the first place
in the cycle's order, so no fault moves to another cycle: **no model, emulator or replay
change**. Post-synthesis +0.074 ns; the top 1000 paths have at most 9 levels (a 49-bit
subtract, 7 of them carry stages), the worst is the FIFO's register-slot enables.

**Out-of-context place and route** (one run, niced, alone; `ooc.tcl`: opt_design,
place_design, phys_opt_design -directive AggressiveExplore (replication included),
route_design, phys_opt_design again; s4 RTL, default parameters, measured):

| Stage | WNS (ns) | TNS (ns) | Failing endpoints |
|---|---|---|---|
| after synthesis | +0.074 | 0 | 0 |
| after placement | -0.132 | -3.613 | 82 |
| after phys_opt (replication) | -0.050 | -0.230 | 9 |
| **after routing + phys_opt** | **-0.014** | -0.031 | 5 |

Hold met (WHS +0.029 ns). Placed: 9,418 LUT, 11,208 FF, 13 DSP48E2, 12.5 BRAM tiles, 0
URAM. The 5 failing endpoints are one path: the arriving start command's relative time
(`i1.dx`, a register) minus (kE + 1) into the queue slot's x (`cq_x`), 49 bits, 7
CARRY8 + 1 LUT, 1.664 ns. It is not a recurrence: it is written once per arrival, and
the slot is not used for at least 4 cycles (the word read), so it can be formed at the
input register as cmd_time - t_now - (kE + 1) or given a second cycle; not done (no
further runs in this round). The design runs at 594 MHz as placed; at 599.04 MHz it
misses by 14 ps on that one path.

**Chirp ramp end changed.** `toFrame` now makes a later pulse at the chirp's *final*
frequency continuous (model rule 12). The datapath forms two more products in the
existing 2 MP stages: frate x dur (its top pw bits are dF) and dF x (t_abs + dur);
q = floor(frate tri(dur) / R) - dF (t_abs + dur). No latency change; +8 DSP48E2
(measured below; the 48 x 32 and 32 x 53 products are wider than one DSP). Replay
identical on traces re-exported from the changed model (346 cases, again with commands
9 early); gen_seq bit-exact.

**The 14 ps path fixed.** The arriving command's x = cmd_time - t_now - (kE + 1) is
formed at the input register (a second field beside cmd_time - t_now), so the queue
slot is written from a register. No fault moves: no model change.

**Second place and route** (final RTL, the coordinator's last run; niced, alone among
place-and-route jobs; same script, measured):

| Stage | WNS (ns) | Failing endpoints |
|---|---|---|
| after synthesis | +0.071 | 0 (LUT 9,777, FF 10,835, DSP 21, BRAM 12.5) |
| after placement | +0.051 | 0 |
| after phys_opt | +0.051 | 0 |
| **after routing + phys_opt** | **+0.030** (WHS +0.030) | **0** |

Placed: 9,185 LUT, 11,205 FF, 21 DSP48E2, 12.5 BRAM tiles, 0 URAM. Worst path: the
queue head pointer into the horizon register (4 levels, a mux). The committed RTL differs from the
measured one only by one declaration moved earlier in the file (`emit`, `efin`, for a
mutant), which changes no logic; the replay was rerun on it. Fmax 609 MHz as placed
(1.639 ns).

## Fifth version: half-rate control (2026-11-29)

The coordinator's direction after the fourth version (his rule choices, recorded as
such; the lab head can overrule them): one clock domain or a phase-locked half-rate
clock, no asynchronous crossing; the control handles two schedule entries per slow
cycle; at most one block boundary per slow cycle; leads restated in fast cycles; model,
emulator, proofs, replay and mutants change together; close the uncaught mutant.

**Clock.** A phase-locked clock `clk2` at half the generator clock, rising with every
other rising edge of `clk`, rather than a clock enable with multicycle constraints: a
clock enable at 599 MHz would fan out to some 7,000 control flip-flops and the 2-cycle
paths would have to be listed by hand (any path missed is either over-constrained or,
worse, a real 1-cycle path relaxed by mistake). With two clocks Vivado times every
`clk2 -> clk2` path at 3.338 ns and every crossing at one fast cycle, by itself.
Constraints used in the out-of-context script (`slab/sim/qick2_player/ooc.tcl`):

```
create_clock -name clk  -period 1.669 [get_ports clk]
create_clock -name clk2 -period 3.338 [get_ports clk2]
set_input_delay -clock clk 0.2 [get_ports -filter {DIRECTION == IN && NAME != clk && NAME != clk2}]
```

In the system: both clocks from one MMCM (CLKOUT0 at 599.04 MHz, CLKOUT1 at 299.52 MHz,
same phase), or `clk2` from a `BUFGCE_DIV` (BUFGCE_DIVIDE = 2) driven by the same MMCM
output as `clk`'s `BUFGCE`. Vivado then derives both as generated clocks of the MMCM and
times them as related: no `set_clock_groups`, no `set_false_path`, no multicycle between
them. (`rst` must be held for at least 2 fast cycles.)

**Pairs.** The pair (te, te + 1) is the two fast cycles that end at a `clk2` edge; its
parity is not fixed. Inputs of te come from a register on `clk`, those of te + 1 straight
from the ports; the pair is computed in the next slow cycle; its records and pulse
tokens are serialised to the datapath in the slow cycle after that by a 2:1 choice
between `clk2` registers into `clk` registers (`first` = a toggle on `clk2` against its
copy on `clk`), so model cycle t enters the datapath at fast cycle t + 4 and the outputs
come 4 cycles later than before (P_OUT = 20). Times are fast-cycle counts relative to te,
stepped by 2 per pair (a slow count and a phase bit). With rule 18 a pair has at most one
event; the pair's logic is: the even cycle's boundary, command and read from registers;
the odd cycle's, from registers and the even cycle's read; and, for each candidate
iteration (repeat, successor, queue head; entered at the even or at the odd cycle), its
reads, decision, overrun and next window, in parallel; then one choice.

**Memories.** All read on `clk2` with one port (block table three copies: control, even
commands, odd commands; schedule two banks, even and odd addresses; target table), the
pulse table on `clk`. A block word carries its first 8 schedule entries (HN = 8; was 4),
so the stream (two entries per slow cycle from the pair after entry) is always ahead of
the reads. Slot snapshots in two banks, chosen by an iteration-parity bit carried by
each token: a new iteration's snapshot is summed in the pair after entry while the
previous iteration's tokens are still in the datapath.

**Leads** (model `Cfg`; fast cycles, ns at 599.04 MHz):

| Lead | Fast cycles | ns | Why |
|---|---|---|---|
| Command notice CNOTICE | 6 | 10.0 | the command's word is read from its copy in its arrival pair, stored in the next, in the head register by the third pair after; arrival + 6 is in that pair or later for either parity (`pair_notice`; 5 is not) |
| Decision lead D_LEAD | 8 | 13.4 | decision in pair p; target address p+1; target out p+2 and block-table read; word in the successor register for pair p+4 |
| Minimum block length L_MIN (fixed / loop next) | 6 | 10.0 | successor read in the pair after entry, in its register two pairs later |
| Time-offset lead TL | 6 | 10.0 | the iteration's snapshot is summed in the pair after entry; a time-offset slack needs it a pair before the entry is due |
| Iteration length | >= 2 | 3.3 | rule 18 |

**Feedback cost** (result bit to the chosen pulse's first DAC word): the bit must be
written by D - 8, and the pulse's first DAC word leaves 45 fast cycles after its start
cycle (measured by `gen_check.py`; 41 before, +4 for the serialiser): 53 cycles, 88.5 ns
(fourth version 48 cycles, 80.1 ns).

**Command notice: the uncaught mutant closed.** The fourth version's "command started
before its word is read" is replaced by a rule and a structure that cannot miss: a
command's word has its own block-table copy (one per half of the pair) read in its
arrival pair at a fixed latency, so no other read can delay it. In the model a
time-stamped command (`startAt`) is queued with its earliest start arrival + 6 and never
starts before it (`startCmd_rdy`), and one that arrives with less notice makes a `short`
record, a late fault, in its arrival cycle (`short_at_arrival`): never a silent early or
late start. That 6 suffices for the RTL's word timing is `pair_notice` (proved, both
parities). The RTL checks it on every start in simulation (`word_bad`, fatal), and two
mutants (short notice not flagged; short-notice command started at its time) are caught.

**Checks** (all on the final RTL):

| Check | Outcome |
|---|---|
| Lean: `lake build` (rule 18 in Model, Spec, Proofs, Break, Gen, Main); `player search 20000` | 0 failures (numbers in the model note) |
| Replay of 320 model runs (4 configurations; 93 runs with time-stamped commands, 106 short records; 268 events two cycles apart) and 25 examples (new: pair rule, notice 0/3/5/6/9 at both parities, dense 2-cycle blocks) | 345 cases, 20,842 records, 17,170 starts: identical, commands 6 and 9 cycles ahead |
| Candidate B driven by the player | gen_seq bit-exact; gen_sub 48 samples differ (sub-clock start, as before) |
| Emulator tests | 15 pass |
| Mutants | 25 of 26 caught; the 26th (odd-cycle decision's ready count set one lower) is equivalent: a decision always lies 8 cycles before its block end (late ones extend the end), so the end has the decision's parity and only the same-parity readiness is ever read, which the change leaves at the same pair |

**Synthesis only** (measured, post-synthesis, xczu49dr-2; WNS of `clk2` against 3.338 ns):

| Run | LUT | FF | DSP | BRAM tiles | WNS clk2 | WNS clk | clk2 -> clk (serialiser) | Worst path |
|---|---|---|---|---|---|---|---|---|
| h1 | 18,076 | 12,953 | 14 | 26 | -1.515 | -0.288 | -0.153 | 17-18 levels: the even/odd event decision into the command-queue shift |
| h2 | 22,211 | 13,056 | 14 | 26 | -1.198 | -0.206 | +0.365 | 16: lookup-ready compare -> events -> choice |
| h3 | 22,207 | 13,023 | 13 | 26 | **-0.964** | -0.061 | **+0.330** | 15: the block's next-link type -> even and odd events -> candidate choice -> lookup decision |

h1 -> h2: the next queue built for "no start" and "start" and chosen last; per-candidate
windows, entries and addresses (no indexing of the chosen word); due flags registered a
pair ahead; the serialiser's slot-value path fixed by moving dur - 1. h2 -> h3: the odd
cycle's event computed as if the even had none and gated last; lookup readiness
registered; dur(dur - 1) as dur^2 - dur so the second ramp product keeps its input
register. The gate (positive slack with 0.3 ns to spare) is not met after three
iterations, so no out-of-context implementation was run. 0 URAM.

**Where the 0.96 ns is.** About 9 levels decide the pair's event (end due, next-link
type, stop or miss, queue head, the odd cycle's event, its stop) and about 6 choose among
six candidates and finish the fields that depend on the choice (the decision's target
address and miss flag, the odd token). Per level the estimate is ~0.28 ns with routing,
so 15 levels is ~4.3 ns. To close: register the event decision itself (the pair's event
known one slow cycle early: the block's end and the queue head's time are known ahead,
so "event at the even / at the odd / none" can be precomputed a pair before from the
same registered relative times, leaving only the schedule-read dependency (more entries
left) in the pair), and precompute the per-candidate decision fields. That removes
roughly the first 6 levels.

## Fourth version: one-port tables and fixed notice (2026-11-29)

The coordinator's direction after the third version's miss (a rule choice of the
coordinator, recorded as such; the lab head can overrule it): change the rules so no
cycle has to do much, rather than only recoding.

**Rules and leads** (model rule 17; `Cfg.lmin`, `Cfg.dlead`):

| Lead | Cycles | ns at 599.04 MHz | Why |
|---|---|---|---|
| Command notice | 5 | 8.3 | the command's block word is read through the block table's one port into a word store before the command is due |
| Decision lead D_LEAD | 7 | 11.7 | after the decision: target address register, target table (2-cycle read), block table (2-cycle read), into the successor register: 6; plus 1 because a decision due in the cycle an iteration is entered is taken one cycle later from the bits of that cycle |
| Minimum block length L_MIN (fixed or loop next) | 4 | 6.7 | the successor's word is read the cycle after the block is entered and is in its register 3 cycles later. Shorter: late in the model, refused by the table builder |
| Time-offset lead (slot wait) | 4 | 6.7 | unchanged (snapshot of the slots, 3 cycles) |

**Feedback cost** (result bit to the first sample of the chosen pulse): a bit must be
written by D - 7 (11.7 ns before the branch time), and the chosen pulse's first DAC word
leaves 41 cycles after its start cycle (pipeline, unchanged in meaning). From bit to
DAC: 7 + 41 = 48 cycles, 80 ns, of which 7 cycles (11.7 ns) are the decision lead the
rules expose; the third version needed 3 (5.0 ns). The command notice went from 2 to 5.

**RTL changes:**
- all four tables (pulse, schedule, block, target) are block RAM with one read port and
  a registered output; the block table's port is shared by fixed slots (the successor,
  the cycle after a block is entered; a lookup target when it arrives) and, in the
  free cycles, the oldest unread queued command, whose word goes into a store indexed by
  command id mod CMDQ (checked by id on return); a simulation assertion fires if the
  port is wanted twice;
- the queue head's word and its "read" flag are registered;
- the loop counters carry registered cnt+1 values, so the successor's loop test has no
  adder;
- accumulator sums are formed in parallel and selected after;
- the slack of the next entry is computed for every source and selected after;
- the frame stage's time compares are registered one stage early; `dur - 1` and the ramp
  product have no logic between the multiplier and its registers;
- the entry-time lookup decision is taken one cycle later (above), its record put back
  into the entry cycle's record.

**Checks** (fourth version, final RTL): Lean `lake build` with the new rule and proofs
(dense chains need L_MIN-long fixed blocks), `player search 20000` 0 failures; 13 Python
tests; replay 336 cases (320 model runs in 4 configurations with D_LEAD 7, 7, 9, 7 and
LW 4, 2, 0, 4; 16 examples, new `ex_short_fixed`) identical with commands 5 and 9 cycles
ahead; mutants 21 of 22 caught (new: minimum block length, the
word store, the snapshot slack refresh, the two entry-time decision ones). **Not caught:
"command started before its word is read"**: in no case is a command's word still
unread when the command is due, so removing the wait changes nothing. The block-table
port is taken from the command reads at most once per block entry (successor) and once
per lookup (target); with notice 5 a command tolerates one such cycle. If a word is late
the RTL waits and the start is flagged late, which the model would not do. A bound on
port steals against the notice (or a case that breaks it) is open; candidate B 51 of 51 clocks bit-exact (`gen_seq`; `gen_sub` differs
as before, sub-clock start).

**Synthesis only, xczu49dr-2, 1.669 ns, one thread, niced (measured, post-synthesis
estimates of wire delay):**

| Run | Change | LUT | FF | DSP | BRAM tiles | URAM | WNS | worst path levels |
|---|---|---|---|---|---|---|---|---|
| third version | (multi-port tables) | 137,132 | 76,588 | 14 | 14 | 0 | -2.323 | 13 |
| s1 | one-port tables, L_MIN, word store | 7,870 | 6,658 | 14 | 12 | 0 | -1.726 | 14 |
| s2 | ramp product into DSP registers; registered cnt+1 | 8,207 | 6,875 | 14 | 12 | 0 | -1.061 | 11 |
| s3 | deferred entry decision; parallel sums and slacks; early compares | 8,477 | 7,088 | 14 | 12 | 0 | **-0.859** | **12** |

s3: 2029 failing endpoints of 17,183; of the 1000 worst endpoints 771 have 5-7 levels
and 229 have 8-12. The groups still over 7 levels (counting CARRY8 as a level):
- next-entry slack `sl_r` from the slot snapshot (12: 8 LUT + 4 CARRY8): a 35-bit
  three-operand subtract behind the source select;
- `el_r` and `D_r` (11): the iteration entered (`more_r`/`condC_r` -> phase A outcome
  -> `ent`) selects which 35-48-bit sum is loaded; Vivado puts the select before the
  adder;
- the command queue's records from `t_now` (11): 48-bit due compares of the newly
  queued command and the "still queued and due" scan;
- pulse token (`tk1_base`, 9 LUT): the same `ent` / `goC` selection;
- `dpend_r` from the queue head's length (9).
The estimate of the estimate: even 6-level paths miss by about 0.6 ns at this stage
(fanout-based wire delays), so reaching 7 levels would not by itself close 599 MHz.

**No place and route was run**: the worst path is still over 7 levels after the three
allowed synthesis iterations.

**View: the player at half the generator clock, two schedule entries per cycle.** At
299.52 MHz (3.34 ns) the s3 netlist's deepest paths (12 levels, ~2.5 ns before placement)
would fit with room, and nothing in the rules changes: model time stays in generator
cycles and the player handles cycles 2n and 2n+1 in one slow cycle. What it needs:
- at most one boundary (phase A or a start) per slow cycle: implied by L_MIN >= 2 for
  links, and a rule that a start lands on an even cycle or that a start and a boundary
  are not in one slow cycle (a new rule, or a one-cycle wait flagged late);
- two schedule reads per slow cycle (entries k, k+1 from heads or the stream; the
  schedule BRAM's second port), two pulse-table reads (its second port), two tokens into
  two datapath lanes or one lane at 599 MHz fed from a 2-entry FIFO (the datapath is
  already pipelined to run at 599 MHz: only the control stage moves);
- leads counted in slow cycles: command notice and decision lead stay about the same in
  ns (5 and 7 fast cycles become 3 and 4 slow cycles; the decision gets a full 3.3 ns
  cycle for its compare), L_MIN stays 4 fast cycles.
Estimated cost: the control stage's comparisons double (two entries' due tests, about
+1-2k LUT), clock crossing is synchronous (2:1 from the same MMCM). I expect this to
close where the single-rate control stage will not without a further restructuring
(predicting the boundary one cycle ahead), and recommend it as the next step.

## Lookup width: block word and LUT estimate (estimate, not measured)

A block word is 113 bits of fields + 4 x 32 bits of entry copies + the lookup fields.
Each 256-deep distributed-RAM read port costs about 4 LUT per bit.

| LW | lookup fields | word (bits) | read ports | block table LUT |
|---|---|---|---|---|
| 4 | 5 + 8 + 16 + 3 = 32 | 273 | 7 | ~7.6k |
| 2 | 3 + 8 + 8 + 2 = 21 | 262 | 7 | ~7.3k |
| 0 | none (pruned) | 241 | 6 (no TW port, no target table) | ~5.8k |

The lookup fields are a small part of the word. The four entry copies (128 bits) and the
seven ports dominate. A shorter copy or fewer ports would save more (see below).

## Estimated resources, second version (from the code, default parameters; no synthesis)

Defaults: SPC 16, PW 32, RF 16, SW 32, F 2, S 4, L 3, TW 48, 256 pulses, 4096 schedule
entries, 256 blocks, 256 targets, 16 bus bits, 8 queued commands.

| Part | Estimate |
|---|---|
| Pulse table, 240-bit words | 256 deep: 4 RAMB36 (4096 deep: 4 URAM) |
| Schedule, 32-bit entries (with the time-offset copy), two read ports | 4096: 1 URAM or 4 RAMB36 (32k entries: 8 URAM) |
| Block table, 209 bits (two 32-bit entry copies; about 165 with the next-fields as a union), seven read ports | 256 deep in distributed RAM: ~840 LUT per port, ~5.9k LUT; or block RAM, 3 RAMB36 per two ports (~12 RAMB36) |
| Target table 9 bits | ~40 LUT (registered read) |
| Read-ahead registers: current, two successors, two command heads, target (6 block words), schedule ports | ~1.5k FF |
| Control: bus validity (16 x 48-bit compares), queue (8 x 48-bit compares), end and start comparators, slot snapshot and steps (24 32-bit adders), muxes | ~3k LUT, ~2.7k FF (bus 0.8k, queue 0.45k, slots and steps 1k, descriptor and run state 0.3k) |
| Datapath: snapshot and record pipeline, frame stage | ~1.5k FF, ~0.5k LUT |
| Products: freq x t_abs (32 low bits), dur x (dur-1) and frate x tri (48 low bits) | ~12-14 DSP48E2 (the ramp-end product is needed only for `toFrame`; it could be shared or made sequential) |
| Total per tone | ~9.5k LUT (block table in LUTs) or ~3.6k LUT + ~12 RAMB36 more, ~6k FF, ~13 DSP, 5 BRAM/URAM + block table |

The block table's ports are the price of keeping fixed links gapless with registered
reads: a block of one cycle needs its successor's word the next cycle, so the successors
of every block are fetched when it is entered, from the word just entered. Ways to
reduce them (not built): a narrower copy of the fields used in the first cycle, or a
minimum block length of 2 for blocks followed by a fixed link or loop.

For comparison, candidate B is 51 DSP, 7.2k LUT, 10 RAMB36, 8 URAM per channel.

## In-design margin, step 2: zero-latency changes (2026-12-02)

From the step-3 in-design build (one-chip image, tone-row pblocks), where the player's
failing paths were mostly wire (mean net 1.32 ns; 1-level paths with 1.5-1.8 ns of net).
Only changes that keep the cycle behaviour; KE, D_LEAD, CNOTICE, PIPE, L_MIN and P_OUT
unchanged. Plan and the latency-changing steps: `slab/notes/qick2-generator.md` §16 on
`lab/qick2-generator`.

- **rA countdown split** (paths rA_r to rA_r, rAle1_r, dlate_r, zA_r, didx_r; worst
  -0.379 ns): rA is kept as an 8-bit low part (`rAl_r`) and a high part (`rAh_r`) with
  `rAhd_r` = high - 1 and the flags "low = 0" (`rAlz_r`) and "high = 0" (`rAhz_r`)
  registered beside it, as the command queue's x. The hot loop is an 8-bit decrement; the
  high part steps on the registered "low = 0". rA <= k and rA = k (k = 1, 2, DK - 1) are
  an 8-bit compare and the two flags (`rA_le`, `rA_eq`). The saturation (top bits 10)
  is unchanged. rA_r = {rAh_r, rAl_r} still feeds the candidates' adds.
- **Replicated registers**, each an explicit copy with its own update and the
  attribute `(* keep = "true" *)`, so synthesis does not merge equivalent registers
  (Vivado merges them by default; `keep` holds the copy's net and register, and unlike
  `dont_touch` still lets phys_opt replicate or move it):

  | Original | Copies | For |
  |---|---|---|
  | bF_r (already `max_fanout = 48`) | bFa_r[NS] | the slot accumulators' and loop counters' clears |
  | ch_r | chW_r, chX_r | the head word / head x selects |
  | lk_r | lkD_r, lkA_r | the successor's D/base load; its rA/rem/last load |
  | run_r | runH_r | the horizon's select |
  | qz_r | qzb_r, qzT_r | the qb / qT selects |
  | le_r[0] | le0p_r | start_p and the payload read pointer |
  | lt_v | ltf_v | the first-fault registers |

- **Simulation self-checks added:** every copy equals its original every cycle; the split
  counter's flags agree with its parts; an exact 28-bit countdown with the original
  saturating rule (`rA_xref`) equals {rAh_r, rAl_r}, and rA <= 1, <= 2, <= DK - 1, = 1,
  = DK - 1 agree with it, every cycle (rA also counts down while idle, so every run
  checks low-part wraps with a negative high part).
- **Not done here:** the slot-write flag (i1.xs <= 0 into sbase_r, -0.417 ns). Computing it
  in the stage that forms i1 puts a 49-bit subtract and compare on the input ports; it
  goes with step 3.

**Checks** (xsim, final RTL):
- Replay, 358 cases (22,157 records): identical; again with every untimed start 9 cycles
  early: identical. No self-check fired.
- `integ_check.py` and `chirp_check.py` pass. `tb_split.sv` passes at LENW 14 (262k
  cycles, rA saturates while idle) and 24.
- `gen_check.py` does not elaborate, on the unchanged RTL as well (its bench uses ports
  that `cand_gen_core` no longer has); not changed here.
- **Mutants** (57; 20 new: 10 for the counter split, 10 for the copies; 4 retargeted).
  Run on the replay with the copy and flag self-checks removed:
  - 55 caught by the replay (54 by the records alone, before the exact-countdown check
    existed; the 55th below);
  - "rA: saturation does not hold" caught by `tb_split.sv` at LENW 14 (cycle 65541),
    not reachable in the replay's runs;
  - "late compare on 8 bits of time": not caught, observationally equivalent (above).
  - Retargeted: "iteration entered one cycle early" and "command started one cycle early"
    (their patterns were already stale before this change), "lookup decided one cycle
    late" (now `rA_le(DK - 1)`), and the loop-counter clear (now `bFa_r[0]`).
  - "rA = k ignores the high part" is caught only through the exact-countdown check
    (37 cases); without it the replay's records do not differ (the flags are read only
    while running, within 256 cycles of a load).
- Synthesis: not run (the slot was held for the control build). That the copies
  survive is to be checked in the next synthesis by counting the copy registers
  (`get_cells -hier -filter {NAME =~ *chW_r*}` etc.).

## In-design margin, step 3: zero-latency changes on build F's player paths (2026-12-02)

Build F (G clock 599.04 MHz, no floorplan, without step 2) missed by -0.192 ns; the
player's failing groups were -0.15 to -0.19 ns. Three changes, each a separate commit and
each cycle-identical: no build parameter added, and KE, D_LEAD, CNOTICE, PIPE (12), L_MIN
and P_OUT unchanged. Nothing to re-run or re-prove in the Lean model.

- **A. Command-queue head arithmetic** (cq_hd to cq_hd, cq_hd to cq_heq/cq_hz, cq_T and
  ch_r to the horizon, ctl_r to cq_hd, i1.x1 to cq_heq):
  - hi - 2 (`cq_hm`) and the facts about hi - 1 (`cq_dz`, `cq_deq`, `cq_dgt`, `cq_dlt`)
    are computed every cycle from `cq_hd` and loaded at an arrival (from `i1.xh` and a new
    `i1.xm` = x1 - 2^(XLW+1)). A step is 2^16 cycles after the one before, so they are
    never stale when used. A step now only moves registers.
  - The arrival slot is a registered one-hot (`ctl_oh_r`) and the room `cqn_r < CMDQ` a
    registered flag (`cq_room_r`).
  - The queue head's valid, time and block (`hdV_r`, `hdT_r`, `hdB_r`) are registered a
    cycle ahead, with the arrival bypassed in. The horizon reads them instead of the
    8-way select through ch_r.
  - Cost: about 360 flip-flops (33-bit hi - 2 per slot) and one more 49-bit subtract in
    the input stage.
- **B. Ring to emitter** (ring_r to ep, e5.sid to ep, e3.sid to e4.tof, sa_r to ring_r):
  - The snapshot sum is registered (`ss_r`) before the ring write. The ring is written a
    cycle later; its first read is still later. The mutant that reads a cycle earlier
    reads X, so the margin is exactly one cycle.
  - The record's ring row is selected a stage ahead: `trow_r` in E2 for the time offset
    in E3, `rrow_r` in E4 for the sources in E5. E3 and E5 then do an NS-way read from a
    register instead of the combined 8 x NS select.
  - This is the "one more stage" without PIPE + 1: no stage is added to the record's
    path, so the FIFO arrival stays at t + PIPE and the horizon and credit are untouched.
  - Cost: 388 flip-flops (NS x SW x 3 + 4) at NS = 4, SW = 32.
- **C. sbase compare** (i1.xs to sbase_r, 255 paths):
  - `i1.xsle` (xs <= 0) is formed in the input register as the sign of tslot_time - t -
    (KE + 1): a carry chain beside the one for xs, with no compare after the register.
  - `i1.tio` is the slot one-hot. sbase_r and the held-write registers need no 49-bit
    compare or index decode.
  - Cost: about 50 LUTs and NS flip-flops.
- **Simulation self-checks added:**
  - hi - 2 and the hi - 1 flags are exact whenever a step uses them;
  - the one-hot, room and registered head equal their originals;
  - the rows read ahead equal the ring at the read;
  - xsle and tio equal their definitions.

**Checks** (xsim, after each commit):
- Replay, 358 cases (22,157 records, 16,406 starts, 245 flagged): identical.
- Again with every untimed start 9 cycles early: identical.
- `integ_check.py` and `chirp_check.py` pass.
- `tb_split.sv` passes at LENW 14 and 24. It gained two things:
  - its second command arrives with x = 2^16, so a step comes in the first cycle after
    the arrival;
  - a ninth command, sent with the queue of 8 full, must be dropped and flagged.
- **Mutants:** 77 on the final RTL; 20 new: 10 for A, 6 for B, 4 for C. The
  equality self-checks above are removed for mutant runs.
  - 69 are caught by the replay.
  - 6 are caught by `tb_split.sv`: rA saturation, as before, and five of A's
    (hi - 2 or hi - 1 = 0 not recomputed, hi - 1 = 0 not loaded, hi - 1 > XHB off by one,
    room one too many). The replay's commands are never 2^16 cycles ahead and never
    overflow the queue.
  - 1 is not caught: "late compare on 8 bits of time", the known observationally
    equivalent one.
  - 1 is not reached by any bench: "hi - 1 < -XHB never set". It needs a command kept
    in the queue 2^16 cycles past its time; only the removed self-check sees it.
  - "Source row read a cycle earlier" makes the record's sources X, and the replay stops
    on them.
- Synthesis: not run (the slot belongs to the top-level builds).

## In-design margin, step 4: the remaining player paths of build G (2026-12-02)

Build G (step 2 in) still failed on the groups below. Every replicated register is now
`(* keep = "true", dont_touch = "true" *)` (ff0568e0), except qzT_r, which feeds only the
open trace port and stays keep only. Each change below is its own commit and keeps every
cycle; no lead or parameter changed.

- **D. Accumulator reset removed** (rst_d / prst to acc_r, 212 paths in G).
  - Asked for: per-group registered copies of the clear. Done instead: the accumulators
    have no reset at all.
  - Why that is exact: they are read only while running (accS_r under aRep or aLast;
    sa_r/sb_r into the ring at a hand-over). A run starts only with a block entry (bF),
    whose copies bFa_r clear every accumulator. So the reset was never observable.
  - The replay confirms it: removing the reset copies left all 358 cases identical, as
    did clearing only level 0 or only slot 0.
  - Cost: nothing. NS x NL x SW reset inputs and the fanout of rst_d and prst into them
    are gone.
  - A sim-only reference with the old reset matches acc_r once a block entry has
    followed a reset; a run without such an entry stops the simulation.
- **E1. qz_r to q2_b.** The arrival-due-now override of the queued block and time tested
  qn = 0, where qn is the popcount of qz_r. It now tests the OR of each select's own copy
  (qzb_r for the block, qzT_r for the time). Cost: none.
- **E2. fwd_d to frm_r.** The frame write for the record's frame (fwe_d/fwd_d at r.fi) is
  selected in stage FSD - 1 into `pr.fwv`/`pr.fwd`. Stage FSD's f0 is then a 2:1 choice
  against frm_r[pr.fi], not an NF-way select of the write data before the frame add.
  - There is no reset term: f0 is used only with pr.v, which is 0 after a reset cycle.
  - Cost: PW + 1 flip-flops.
  - Sim-only check: the selection equals fwe_d/fwd_d[FSD] at pr.fi whenever pr.v.
- **Not changed:**
  - e4.tof to e5.S: one 48-bit add from registers, with no logic before it. A carry-select
    split would save about two CARRY8 for a mux and is not clearly a gain.
  - pr.endp to busy_r: a compare against the register it updates (a running maximum).
    Taking it off the cycle needs the compare a stage earlier against both busy_r and the
    record ahead, which puts it after the end-of-pulse add. Not cheap.

**Checks** (xsim, after each commit):
- Replay, 358 cases: identical; again with early commands: identical.
- `integ_check.py`, `chirp_check.py` and `tb_split.sv` (LENW 14 and 24) pass.
- **Mutants:** 83 on the final RTL; 6 new: D's two (accumulators not
  cleared at a block entry) and E's four. "Frame write applied after the cycle's pulse"
  was retargeted to the new f0 line.
  - 74 are caught by the replay. The two D mutants are caught through X sources, since
    the accumulators now start unset.
  - 6 are caught by `tb_split.sv`, as in step 3.
  - 1 is observationally equivalent: "late compare on 8 bits of time".
  - 2 are not reached by any bench:
    - "hi - 1 < -XHB never set";
    - "arrival due now taken as the queued block over a queued command". It needs two
      commands for one time; this corner was also unexercised before the change.
  - One E mutant (slot 0's block for an arrival due now) was too weak, because the cases'
    slot 0 held the same block. It was replaced by an inverted block, which is caught.

## Same-time commands and the accumulator reset (2026-12-02)

**Two or more start commands for one time T.**
- Defined in the Lean model (`Model.lean`):
  - `applyCmd` appends every command to `pend` in arrival order.
  - `startCmd` starts only the head of `pend`, when idle, T <= t + kE and its word is
    read.
  - `phaseB` then records `Rec.queued` for every entry still in `pend` with T = t + kE, in
    `pend` order.
- So the first command sent wins: it starts at T - kE if the player is idle. Every other
  command (and the first, if a block is still running) gives a *queued* record at
  T - kE. Each later one starts when the block before it ends, with a *cmd* record whose
  t + kE differs from T.
- Flags: `Rec.faults` maps *queued* (and *cmd* with t + kE != T) to a **late** fault
  (`late_fault_iff` in `Proofs.lean`). A command that arrives with less than cnotice of
  notice also gives a *short* record, again late (`short_at_arrival`). The overlap flag
  plays no part: the blocks run one after another, never on top of each other. The later
  block's records are late (pulse t != sched, and *order* records when its times are
  not after the last start).
- The RTL reports several queued commands of one cycle as one trace record plus a count
  (difference 3 above). Until f8f73abc it took the lowest slot index, not the first in
  arrival order. That is wrong when the due commands wrap from slot 7 to slot 0, and it
  gave 0 for a full queue of 8. Both the trace block and the first-fault block were
  wrong. Now the RTL takes the first slot of the run of due slots (the slot whose
  predecessor is not in the run), or the head when all 8 are in it.
- Cases in `examples.py`, run in the replay:
  - `ex_same_time_idle`: idle; the first starts, the second is queued;
  - `ex_same_time_busy`: one queued command plus a short-notice arrival due now, in the
    same cycle;
  - `ex_same_time_wrap`: two queued, in slots 7 and 0;
  - `ex_same_time_full`: eight queued.
  Before the fix `_wrap` and `_full` failed. The reverse order of the busy case (the
  arrival due now first, then a command queued earlier) cannot happen: a command in the
  queue arrived earlier.

**Accumulator reset (ce024907), checked further:**
- The RTL's simulation code stops the run if an accumulator is consumed before the first
  block entry since a reset, which would put an unset value into an output:
  - stepped: accS_r taken under aRep && rs_r or aLast && lb_r && !lbs_r;
  - snapshotted: sp1_v.
  This runs in every bench.
- `+ACC_POISON=1` sets the accumulators to X in every reset cycle; `=2` sets random
  values (`+ACC_SEED`).
- `replay.py --plusargs=...` passes these to xsim. `replay.py --cut=SEED` first runs each
  case cut short at a random cycle, so the reset before the full case comes while the
  player is busy.
  - The bench resets for two cycles before every case. Without `--cut`, a reset only
    lands mid-run when a case ends busy.
  - The model has no reset input, so there is no reset inside a case.
- Results, 362 cases (22,288 records), compared with the model and checked for X:
  - X with --cut: identical, no X.
  - X with --cut and early-9: identical, no X.
  - Random seeds 1, 2 and 3 with --cut: identical, no X.
  - Random seed 4 with --cut and early-9: identical, no X.
  - integ_check, chirp_check and tb_split pass with the assertion.
- Control: with the block-entry clear removed, the X run puts X into the outputs, and two
  random seeds give different outputs. So the poison reaches the outputs when the clear
  is missing.
- **Mutants:** 87 on the final RTL, on the 362 cases.
  - 79 are caught by the replay, including "arrival due now taken over a queued command"
    (now caught by `ex_same_time_busy`) and the four new ones:
    - lowest slot (the old rule);
    - run start without the wrap;
    - full queue's head not taken;
    - running out of reset, which the reset assertions stop at once.
  - 6 are caught by `tb_split.sv`.
  - 1 is equivalent (known).
  - 1 is not reached by any bench (hi - 1 < -XHB).

## In-design margin, pass H: build H's player paths within 0.1 ns (2026-12-02)

Build H (ff0568e0: steps 2 and 3, not 4) closed the G clock at -0.039 ns.
- Player paths at or below +0.1 ns: 2,009, of which 117 fail. Taken across the three
  players they form 233 groups (endpoint pairs).
- Almost all are wire: nets of 1.0-1.3 ns against 0.1-0.3 ns of logic.
- Every change below keeps every cycle: KE, D_LEAD, CNOTICE and PIPE are unchanged.
- New copies are keep + dont_touch, each with a sim-only equality check.

| Group (H) | H slack | Change | Cost | Commit |
|---|---|---|---|---|
| hm_r -> D_r / base_r | -0.038 (48) | copies of hm_r for the base/D, cb/cd and rA-group loads | 3 FF | 128b105b |
| dhp_r -> hz[H], -> e4[dend] | -0.036, -0.024 | copies of dhp_r for the emit reads and the horizon | 4 FF | 128b105b |
| fmnz_r -> R[S] | -0.024 (44) | copy for R[3]'s refill select | 1 FF | 128b105b |
| prp_r -> rp / pr, le0p_r -> prp_r | -0.020 .. -0.005, -0.035 | payload RAM in two halves, each with its own read-pointer copy | 2 x PQW FF | 128b105b |
| i1[v], i1[cv], cq_room_r -> cq_* | -0.006 .. +0.003 | per-slot copies of the arrival valid and room (each slot's write enable) | 2 x CMDQ FF | 1c489ecf |
| bF_r -> hdT_r, cq_T -> hdT_r | -0.025 (39), -0.007 | registered head: both candidates read with index copies, bF selects last | 2 x QIW FF | 1c489ecf |
| cq_lo -> cs_r | -0.017 (76) | satx's lo != 0 is !cq_lz | none | 1c489ecf |
| i1[dx] -> cq_z, -> bFa_r | -0.030, -0.026 | dx <= KE - 1 .. KE + 2 and dx < CNOTICE as sign bits in the input register | 5 carry chains of 50 bits | 2777a5e1 |
| bmemC -> wst[*], -> wq_r | -0.037 .. -0.003 (about 150) | block word read with the input register (address from cmd_blk), bqC = the RAM's output register | none (RAM register) | 0ac437b3 |
| wa -> smem (wrapper) | -0.039 | table write address copied per table | 64 FF | 0ac437b3 |
| rp[dur] -> pr[endp] | -0.015 (7 levels) | tabs + dur formed in rp[0], carried in res_t | BUW bits per product stage (SRL) | e46057b8 |
| smem -> pmem, smem -> e4[mP] | -0.038 (5) | a register (s_q3) between the schedule RAM's output register and the pulse RAM address. The stage is taken from the ep delay line (ep starts at 7), so PIPE stays 12. Also moved: the arrival-compare constants (-1), the time-offset ring read (from e3), and the emitter's entry into the first-fault pipe (fc_q from 9) | SEW + e1_t FF, one SRL stage less | a32aa7cf |
| rst_d / aF_r / bFa_r -> acc_r, qz_r -> q2_b, fwe_d / pr[fi] -> frm_r | -0.029 .. -0.002 | already in step 4 (not in H) | | ce024907, 65f19bf7 |

New replay cases:
- `ex_head_at_pop_{2,5,8,12}`: an arrival into the head slot in the cycle of a pop. The
  horizon must see it in the next cycle.
- `ex_queued_notice` with kE + 2 and kE + 3 of notice.
Together: 368 cases.

**Left, and why:**
- **cq_hd -> cq_dz / cq_dgt / cq_hm, cq_lo -> cq_lz** (-0.036 .. -0.012, 5 paths): 33-bit
  compares, recomputed from a register every cycle. They could be split over two cycles,
  but the arrival's loaded values would then need to be held for two cycles. Not done.
- **last_r / bF_r -> rAle1_r, bF_r -> rAhz_r** (-0.030, -0.016): the rA load compares the
  selected source (c <= 1). The sources change every cycle, so flags formed beside them
  would sit after their adds.
- **condC_r / cd_r[next] -> bmem** (-0.024, -0.019): the successor address mux into the
  block RAM. A register there delays the successor read; that is inside D_LEAD's budget
  and was not measured here.
- **Smaller ones**, all short arithmetic from registers: ent_r -> didx_r, xs_r -> c_cmd_r,
  k_r -> kl_r, e5[S] -> c_kind, i1[x1] -> cq_heq, i1[xh] -> cq_dlt, rrow_r -> ep[freq].
- **Outside the core:** ps_valid -> m_wave_axis_tdata (wrapper output) and g_rs -> prst.
- **cmd_time -> i1[dx]** (-0.015) is the input subtract itself. The new flag chains add
  load on cmd_time and t_now; watch it in the next build.

**Checks** (xsim, after each commit):
- Replay (362, then 366, then 368 cases) identical; early-9 identical.
- integ_check, chirp_check and tb_split pass.
- Accumulator poison (X, with --cut) on the final RTL: 368 cases identical, no X in any
  record.
- **Mutants:** 110 on the final RTL (a32aa7cf). 23 are new: 85-107 for this pass. Six
  older patterns were brought up to date with the new RTL: 2, 34, 65, 66, 67, 73.
  - 98 are caught by the replay.
  - 8 are caught by `tb_split.sv`: rA saturation; four queue-counter mutants; room one
    too many; room copies always set; satx above XHB.
  - The wrapper's waS and waB copies, stuck, are caught by integ_check.
  - 4 are not caught:
    - "late compare on 8 bits of time": observationally equivalent, as before.
    - "hi - 1 < -XHB never set": no bench reaches it, as before.
    - 85 and 86, the block-missing copies for base/D and cb/cd never set: those loads
      happen only at a missing-block entry, where the values are not used. Only the
      removed equality check sees them.

## Build J's last two paths (2026-12-03)

Build J (599.04 MHz, player 75acd21b) closed at -0.017 ns. Its only two failing endpoints
were both in one player, and both are now fixed by design. No lead or latency changed.

**didx_r -> p_1_out (-0.017).** p_1_out is the target word t_q under a name synthesis gave
it. The path was:
- didx_r (net 0.41 ns);
- a LUT4, the add cd_r.tbase + didx_r;
- the address of the target table tmem: distributed RAM, RAMD64E, fanout 40;
- the read-out mux;
- t_q.

The address is now a register, tad_r, loaded with didx_r in the decision cycle (dF) from
the same cd_r.tbase. No entry can happen in the dF cycle or the one after it, so cd_r is
the same in the read cycle. A check compares tad_r with the old address at every read.
The add moves onto didx's input path, which is not in J's failing list. Cost: TAWX
flip-flops.

**cd_r[l_lvl] -> condC_r (-0.002).** The path was:
- the level mux (cnt_r by l_lvl, two LUT5s);
- the compare c + 1 < l_count (two CARRY8s);
- condC_r.

It is now two stages:
- the first registers, per level, cnt + 1 < l_count, together with the level one-hot, the
  "level counter reads 0" case (lvl_en at l_lvl) and 1 < l_count;
- the second selects among them into condC_r.

condC_r is therefore one cycle later than before. That is the same value wherever it is
used:
- cd_r and the counters change only at an entry, so the condition is fixed from the cycle
  after an entry until the next one;
- condC_r is used only in a fetch block's last iteration (lb_r and lc_r at aLast, and the
  successor read for aSucc), and that iteration starts at least L_MIN = 6 cycles after the
  entry (gA waits for wc >= L_MIN);
- the two-stage form agrees once wc >= 3.

A sim-only check compares condC_r with the one-stage form whenever wc >= 3. Cost: 2 x NL + 2
flip-flops and NL compares of CNTW + 1 bits, in place of one mux and compare. L_MIN is a
localparam (6). If it is ever lowered, this needs looking at again; the replay would show
any difference.

**Slen_r -> D_succ_r (build L's worst, +0.005).** The path was a 0.95 ns wire from Slen_r
into a 48-bit add, D_r + Slen_r (six CARRY8s).
- Now only the LENW low bits are added. The high part is either D_r's high part or its
  increment DhP_r, chosen by the carry; DhP_r is formed a cycle ahead.
- SlenD_r is a keep + dont_touch copy of Slen_r for this add.
- Why the value is the same: D_r is fixed from the cycle after an entry, and D_succ_r is
  used only at a successor entry, at least L_MIN cycles later.
- A sim-only check compares it with the one-add form from wc >= 3.
- It needs LENW < TW, which is checked at elaboration.
- The replay never crosses 2^LENW, so a new bench covers the carry: tb_dcarry.sv, a block
  that links to itself and whose ends cross 2^24 (40 iterations).
- Cost: TW - LENW + LENW flip-flops.

**Table write against an arrival (tb_tblrace.sv, new).**
- Setup: block 0 holds word A; word B is written in cycle w; a start command for block 0
  is at the player's port in cycle w + d.
- Rule: the command takes B when d >= 0 and A when d < 0.
- At d = 0 the arrival's read (from the cmd_blk port, since 0ac437b3) meets the write on
  the same edge of bmemC. A block RAM gives no defined word for that collision; before
  0ac437b3 the read came a cycle later and took B.
- The player now registers the write, bwy/bwd: a same-block write on the read's edge, kept
  for two cycles. In that case the stored word is the written one, which restores the
  earlier rule. Cost: 2 x BWW + 2 flip-flops and one BAW compare, after bqC, so the RAM
  output register stays.
- The bench checks d = -3..3, and a write of another block at d = 0, which must not be
  taken. It fails on the plain 0ac437b3 read, where d = 0 gives A in simulation.

**Checks:**
- Replay: 368 cases identical; early-9 identical.
- integ_check (8 ok), chirp_check and tb_split (LENW 14 and 24) pass; tb_tblrace and
  tb_dcarry pass.
- Accumulator poison on ff94b176, four runs with --cut: forced X (one of them also with
  early-9) and random values (seeds 1 and 4): all identical, no X in any record.
- Mutants 108-118, 11 new:
  - 108-113 and 118 are caught by the replay;
  - 114 and 115 (the bypass missing, and the bypass taken for any block) by tb_tblrace;
  - 116 and 117 (the carry ignored, the increment missing) by tb_dcarry.
- With their checks kept, mutants 108 and 112 stop on "two-stage loop condition
  differs". So the check works.

**Out of context** (ooc.tcl, the player alone, 599.04 MHz, AggressiveExplore physopt):

| | 75acd21b | ff94b176 |
|---|---|---|
| WNS | +0.023 (ddp -> qm DSP input) | +0.085 (e3.sid -> trow_r) |
| target read (didx_r / tad_r -> t_q) | +0.113 | +0.433 |
| into condC_r (data) | +0.075 | above +0.521 (the worst into it is now its reset) |
| into D_succ_r | +0.253 | +0.374 |
| endpoints below 0.05 / 0.1 / 0.15 ns | 2 / 44 / 416 | 0 / 8 / 336 |
| CLB LUTs / registers | 9,134 / 12,411 | 9,213 / 12,379 |

The 8 endpoints still below 0.1 ns are the time-offset and source ring rows (e3.sid ->
trow_r, e4.sid -> rrow_r: an 8-way row mux) and the chirp products' DSP inputs (rp, ddp ->
pm, qm). That is +0.085 to +0.100 out of context.


## The last OOC paths below 0.1 ns (2026-12-03)

After ff94b176, 8 endpoints were still below 0.1 ns out of context (+0.085 to +0.100).
Both changes below keep every cycle.

**e3.sid -> trow_r, e4.sid -> rrow_r (ring-row reads).**
- Each read now has a keep + dont_touch copy of the iteration's ring index per slot
  column: sidT_r[i] is loaded from e2.sid and sidR_r[i] from e3b.sid, the same values a
  cycle later. One copy then drives one column's SW-bit 8-way muxes.
- A sim-only check compares the copies with e3.sid and e4.sid.
- Cost: 2 x NS x SIDW flip-flops.

**rp.dur -> pm, ddp -> qm (adds at the chirp products' DSP inputs).**
- tdr is now the end of pulse already formed in rp[0] (endp = tabs + dur, and BUW >= XW + 1).
- dur^2 - dur is formed as dur (dur - 1), with dur - 1 registered beside rs, so ddq is a
  plain register.
- dur - 1 must stay DVW bits wide (6bccf442). At EPW + 1 bits (3fb61fae) synthesis built
  the product with one more DSP, and the OOC run of 3fb61fae ended at -0.047 ns on DSP-to-DSP
  paths of the chirp products: 230 endpoints below 0.1 ns, against 8 before.
- Modulo 2^DVW the product is the same modulo 2^(EPW+1); for dur = 0 it is 0 either way.

**Checks** (6bccf442):
- replay 368 and early-9 identical;
- integ, chirp, tb_split, tb_tblrace and tb_dcarry pass;
- accumulator poison (X, --cut) identical with no X.

**Mutants:** the full regression on this RTL has 125 mutants.
- 109 are caught by the replay.
- 8 by tb_split, 2 by tb_tblrace, 2 by tb_dcarry.
- 4 are not caught, as before: 11 (equivalent), 62 (unreached), 85 and 86 (unobservable
  copies).
- Mutants 12 and 13 (loop test) had targeted the one-stage condition, which now only
  feeds the check. They are moved to the two-stage lines and are caught.
- 8, 67, 68 and 121 follow this change.

**Out of context, 6bccf442:**
- WNS +0.014 on ddq -> qm, 49 endpoints below 0.05 ns. ddq had become a plain register in
  front of the qm product.
- Those DSP paths were never failing in a chip build, so c657644e reverts the chirp part:
  tdr and ddq are as in 9a09d900. The ring-index copies stay.
- A lesson from build M: in context the wire between blocks and RAMs dominates, and the
  OOC margin does not carry over.

## Build M's player paths, and the PIPE = 13 option (2026-12-03)

Build M (player 9a09d900, ExtraTimingOpt) missed at -0.023 ns. The players were at -0.023,
-0.022 and -0.013. The changes below are judged on M's in-context paths: levels, net delay,
fanout. All are in c657644e.

| Path (build M, in context) | Slack | What it was | Change (zero latency) |
|---|---|---|---|
| bwy2 -> wst | -0.009 | bypass select, fanout 145 (0.56 ns), then a LUT3 and 0.77 ns to the LUTRAM | with CNOTICE - KE >= 5 (WLATE, the build has 8): wst is written from wq_r a cycle later; the select feeds only wq_r, beside the RAM |
| bmemC -> wq_r, wst (through the select) | -0.005, -0.004 | phys_opt had pulled the RAM output register into fabric (psbram) for the select | as above: the RAM register can feed wq_r's select directly |
| hl_r -> c_cmd_r | -0.018 | three-operand add (xs - 4 + len) after the pop select | len - 4 stored per slot (wlm_r): a two-operand add |
| c_kind -> fc_q | -0.010 | 1.0 ns net, fanout 5 | keep + dont_touch copy c_kindF for the first-fault pipe |
| cq_room_r -> hdB_r, hdT_r | -0.009 .. -0.003 | fanout 15 (0.64 ns), then the arrival-select net (fanout 35) | keep + dont_touch copy cq_roomH_r for the head select |
| i1.cb -> cq_m | -0.010 | compare against nb_r after a 0.70 ns net | missing-block flag formed in the input register (i1.cm) |
| pmem -> ep.r.inc | -0.022, -0.015 | RAM output register, 0.93 ns to the slot-source mux (select fanout 32) | PIPE = 13 option only (below) |
| bF_r self-loop | -0.023 | 5 LUT levels and two nets of fanout 44/11 (0.56, 0.47 ns) | not changed: the start decision of the same cycle; no lead covers it |
| bmem -> SlenD_r | -0.013 | RAM without output register (0.84 ns) and 0.82 ns to the copy | not changed: a register costs the successor fetch a cycle; a loop link has none to spare at L_MIN = 6 |
| i2.bwd -> tad_r | -0.013 | bus gather (16:1) and the table-base add in one cycle | not changed: the add sits on one side of the decision/read pair; J had it on the read side (-0.017) |

**The word store, WLATE.** wst is read at least 4 cycles after an arrival, and wl_r etc.
were already written a cycle after the RAM's output register. At CNOTICE - KE = 4 (the least
allowed) the head reads the word one cycle after that, so the old structure is kept for
that case. tb_tblrace runs at CNOTICE 24 (WLATE) and 20 (not) and checks the same rule.

**PIPE = 13 (parameter, default 12; at 12 the RTL is the same, cycle for cycle).**
- **What changes in the RTL:** one more emitter stage after the pulse RAM's output register
  (pq3, with the token e4b). The ep delay line starts a stage later, so its length is
  unchanged. The arrival compares, the source-row read and the emitter's entry into the
  first-fault pipe follow.
- **What changes in the model:** Cfg.pipe = 13. A record emitted at t is in the dispatcher's
  FIFO from t + 13. No other lead changes: KE, D_LEAD, CNOTICE and L_MIN stay as they are.
  The model's relation kE >= pipe + 2 needs KE >= 15; the build has 16. The RTL checks it.
- **Effect on runs:** the same seeds, exported at pipe 12 and 13, give identical traces for
  all 88 flag-free cases. Of the 200 flagged cases, 112 differ: a late or gap recovery one
  cycle later (for example ex_short_lookup: the late pulse at 31 instead of 30).
- **Driver:** no change to programs that run without flags. The emulator / Lean Cfg used for
  flag predictions must say pipe = 13. Export:
  `lake exe player export N SEED FILE ... KE 13 ...`. For examples.py, set QICK2_PIPE=13.
- **What it buys in context (build M):** pmem -> ep.r.inc was 1.36 ns of path: the RAM
  register (0.29), a 0.93 ns net and a LUT3. With pq3 the RAM -> pq3 hop can be local, and
  pq3 -> mux -> ep is about 0.08 + 0.93 + 0.07 ns at worst, about +0.2 ns. Placing pq3
  between them shortens both.
- **What it does not touch:** the bF_r loop, bmem -> SlenD_r, the bmemC paths and
  i2 -> tad_r. Those belong to the entry / decision phases, which KE, CNOTICE, D_LEAD and
  L_MIN govern, not PIPE. A cycle for SlenD_r would need L_MIN = 7.
- **Cost:** PWW + e4_t flip-flops (OOC: 12,907 registers, against 12,473 at 12).

**Checks** (c657644e):
- replay 368 and early-9 identical at PIPE 12;
- at PIPE 13, a new export of the same cases with pipe 13 (Lean r1-r4, examples.py with
  QICK2_PIPE=13): replay 368 and early-9 identical;
- integ, chirp, tb_split, tb_tblrace (CNOTICE 24 and 20) and tb_dcarry pass;
- poison, X and random, identical with no X.

**Mutants:**
- Mutants 8, 17, 65, 95, 106 and 107 were retargeted; all are caught.
- Of the new 119-129, the replay catches all but three:
  - 119 and 124 (the bypass in each word-store structure) are caught by tb_tblrace.
  - 122 (the head-select room copy always set) was caught by no bench at first; the
    directed cases ex_full_drop_* now catch it (below).
- 125-127 (the PIPE = 13 stage) are caught by the pipe-13 replay.

**Full mutant regression on c657644e, at PIPE 12 and PIPE 13 (132 mutants).** The self-checks
are removed as before. The replay inputs are 368 cases (Lean r1-r4 and examples.py): the
pipe-12 export, and for PIPE 13 the pipe-13 export. The directed benches run on every mutant
the replay misses, at the same PIPE (tb_split, tb_tblrace and tb_dcarry now take a PIPE
generic).

| Caught by | PIPE 12 | PIPE 13 |
|---|---|---|
| replay (368 cases) | 110 | 113 |
| tb_split (LENW 14 / 24): 41, 57, 59, 60, 61, 64, 94, 97 | 8 | 8 |
| tb_tblrace (CNOTICE 24 / 20): 114, 115, 119, 124 (124 at 20 only) | 4 | 4 |
| tb_dcarry: 116, 117 | 2 | 2 |
| ex_full_drop_* (new): 122 | 1 | 1 |
| not caught | 7 | 4 |

- **Not caught at both settings:** the 4 known ones.
  - 11 is equivalent.
  - 62 is not reached.
  - 85 and 86 are copies that cannot be observed.
- **Also not caught at PIPE 12:** 125-127. These mutate the PIPE = 13 stage; at
  PIPE = 12 (EX = 0) each mutated line equals the original, so they are equivalent by
  construction.
- No new mutant is left uncaught.
- 15 mutants at PIPE 12, and 18 at PIPE 13, are caught because their output cannot be
  read (X values in a record). This is how earlier runs counted them too.

**ex_full_drop_0..8 (examples.py; mutant 122).** These are same_time's full case: a long
block runs, and eight start commands for one time T fill the queue (b1, then b2 seven times).
A ninth command, for another block, comes at the port at cycle T - kE - 4 + d, for d = 0..8.

- The model has no queue limit, so the ninth is given to the RTL only. The case carries
  `rtlOnly`, which layout.py adds to the vectors. It also carries `expectLost`: replay.py
  then requires CMD_LOST and compares everything else unchanged.
- At d = 4 the ninth is in the input register in the cycle the eight are due now (all of
  qzb_r set). There the queued record takes its block from hdB_r.
- With the room copy stuck at 1, the dropped command passes the head select's room test.
  hdB_r then takes its block, and the record reads ['queued', 3, ...] instead of
  ['queued', 1, ...].
- The correct RTL passes all 9 cases at both PIPE settings, and early-9 too. All 57
  examples replay identically at PIPE 12 and 13.
- tb_split's room mutants 64 and 94 also fail these cases.

**Out of context** (the player alone, one run each; in context is what counts):

| | 6bccf442 | c657644e, PIPE 12 | c657644e, PIPE 13 |
|---|---|---|---|
| WNS | +0.014 | +0.062 (qm DSP) | +0.039 (ddp -> qm) |
| endpoints below 0.05 / 0.1 ns | 49 / 59 | 0 / 103 | 2 / 16 |
| pmem -> ep (or pq3) | | +0.247 | +0.332 (into pq3) |
| into bF_r | | +0.188 | +0.187 |
| into tad_r | | +0.181 | +0.090 |
| into SlenD_r | | +0.220 | +0.226 |
| into c_cmd_r | | +0.448 | +0.376 |
| into hdB_r/hdT_r | | +0.169 | +0.167 |
| CLB LUTs / registers | | 9,226 / 12,473 | 9,275 / 12,907 |

## Build 14's player groups, pass N (2026-12-04)

Build 14 (player c657644e at PIPE = 13, otherwise as build O) closed at -0.032 ns with 18
failing endpoints. All 18 are in the player IP: 15 in the third player's core, 2 in the
first's (cq_due2 -> bFa_r), 1 in the second's (i2.bwe -> tad_r), and 2 in the third's AXI
wrapper (cv -> ncmd). The 100 worst paths of the report, by group (levels: logic levels
of the path; wire: route share of the data path):

| Group | Paths | Slack (ns) | Failing | Levels | Wire |
|---|---|---|---|---|---|
| G1 bus bits / decision -> tad_r, didx_r (incl. their CE from ent_r, cd_r.next) | 19 | -0.032 .. +0.023 | 4 | 6 (D), 2 (CE) | 54-82% |
| G2 dec_r, cq_due2 -> bF_r replicas, bFa_r (the command start decision) | 11 | -0.031 .. +0.025 | 5 | 4 | 71-81% |
| G3 aF_r replica -> fs_q[2].fb R (the fault word's synchronous reset) | 8 | -0.018 .. +0.013 | 5 | 2 | 80-81% |
| G4 wq_r.len -> wlm_r (len - 4 into the LUT RAM's data input) | 2 | -0.014 .. +0.007 | 1 | 4 (3 CARRY8) | 71-72% |
| wrapper: cv -> ncmd (command counter, cv on the carry-in) | 5 | -0.009 .. +0.022 | 2 | 5 (4 CARRY8) | 71-72% |
| rA flags: rAl_r -> rAle1_r, last_r -> rAle1_r / rAhd_r | 3 | -0.008 .. +0.025 | 1 | 2, 6 | 56-79% |
| aF_r / bFa_r -> acc_r, cnt_r R and CE (accumulator clears) | 37 | +0.004 .. +0.026 | 0 | 1-2 | 83-91% |
| single paths: cq_lo -> cq_due2, bmem -> SlenD_r, e5.S -> c_kindF, bF_r -> cd_r, t_now -> i1.dlc, cd_r.bits -> dOk_r, bF_r -> hdT_r | 7 | +0.004 .. +0.024 | 0 | 0-9 | 39-86% |
| busy_r -> busy_r CE (running maximum) | 4 | +0.026 | 0 | 6 | 64% |
| outside the player (CDC, tconv, wave output) | 4 | +0.003 .. +0.021 | 0 | 0-1 | 84-95% |

Every change below keeps every cycle at the default parameters (KE 16, D_LEAD 24,
CNOTICE 24, L_MIN 6, PIPE 12 or 13): no model, emulator or export change, nothing for the
lab head to pay. Two of them use slack the defaults already have and fall back to the old
structure where a parameter leaves none; that fallback is the old RTL, so a build with
those parameters is as before, not worse.

**A. Lookup target (G1; a6f80c6f).** The path was the bus bit (i2.bwd), the "written since
entry" select (bv_e), the 16:1 gather by cd_r.bits, didx, then tbase + didx into tad_r: 6
levels in the decision cycle, and dF as the enable of didx_r and tad_r.
- With D_LEAD - KE >= 8 (TD = 2; the default has 8) the decision cycle only registers the
  bits as of the decision, wbv_r = ws_e & bv_e (one LUT per bit). The index is gathered
  from wbv_r in the next cycle (didx_r, enable dF_r), the base added in the one after
  (tad_r, enable dF2_r); the target word is read a cycle after that and lk2_r follows dF3_r.
- Why the cycles are free: the boundary that takes the target waits for dc >= DK, i.e.
  DK - 1 cycles after the decision. The chain now has the successor word, Sstop/Stm/Sm,
  lk_r, c_succ_r and D_succ_r ready at the decision + 7, which is that boundary at DK = 8.
  cd_r cannot change before it (no repeat after a decision, no entry before the boundary).
- With DK = 6 or 7 (allowed: D_LEAD >= KE + 6) both stay in the decision cycle (TD = 0).
  The replay covers both: r1, r4 and the examples have DK = 8, r2 and r3 DK = 6. Forcing
  TD = 2 at DK = 6 fails 38 of the 160 r2/r3 cases, so the replay sees the chain's timing.
- Self-check: the index and address at the table read equal the one-cycle form's.
- Cost: NBUS + 2 flip-flops.

**B. Start decision (G2; 1f413e29).** bFn (and aFn) had the lookup decision dF inside
phase A's readiness (dec_r -> dec_e -> dF -> lrn -> gAn -> aFn -> bFn), and the queue
head's readiness as two 8:1 selects (cq_due2, cq_age) plus the arrival bypass.
- dec_e && lrn = dec_e && !dF_r && dcge_r, because dF needs !dec_e: the decision drops out.
  The two count compares are registered (dcge_r = dc + 1 >= DK, fwn_r = wc + 1 >= L_MIN).
- The head's readiness is one register per slot, cq_dr = cq_due2 && age + 1 >= CR, formed
  a cycle ahead from cq_due3 (x <= 3 now = cq_due2 of the next cycle) and the age, and read
  through its own copy of the head index (chB_r, keep + dont_touch). An arrival into the
  head slot is never ready (its word is read CR >= 4 cycles later), and while the queue
  holds a command the arrival does not go to the head slot, so the arrival bypass leaves
  bFn. In the two cycles after an arrival the slot's age is below CR - 1, so cq_due3 need
  not be exact there.
- No rst term in aFn / bFn: aF_r, bF_r and bFa_r are reset with rst_i, which covers rst.
- Self-check: gAn and the head readiness equal the old expressions every cycle.
- Cost: 3 x CMDQ + 5 flip-flops.

**C. Fault word (G3; 9c8ef1b8).** fs_q[2] was the fault word built from aF / bF in their
own cycle; synthesis mapped the "no fault: fb = 0" default to the fb registers' R pins,
driven from an aF_r replica.
- The conditions (late boundary, late command, missing block / target, missing block at a
  command) and the three candidate blocks are registered as they are (fr_*), and the word
  is built a stage later together with the slot-late and short-notice overrides. fs_q[3]
  and later are unchanged: no fault moves.
- Cost: 6 + 3 x BAW flip-flops, minus the old fs_q[2].

**D. len - 4 (G4; 8844ca05).** wlm_r (the queue word's len - 4, for c_cmd's two-operand
add) was written straight from a 26-bit subtract into the LUT RAM.
- With CNOTICE - KE >= 6 (WLM3; the default has 8) it is written a cycle after the word
  store from a register (wlq_r). It is read for c_cmd_r two cycles before the head can
  start, i.e. at arrival + CR - 3, so CR >= 6 is the bound. CR = 5 keeps the old write
  (WLATE), CR = 4 the earliest (as before).
- tb_tblrace gained a notice parameter (NT) and words of different lengths; run at
  CN = NT = 22 and 21 the command starts as soon as its word is read. A new self-check
  compares the entry's end count with the one from the stored length (hl_r, read from the
  word store). Forcing WLM3 at CN = 21 stops it at once, so the bound is tight and seen.
- Cost: LENW + 2 + QIW + 1 flip-flops.

**E. rA flag and the entries flag (7f062bcc).** Cost: 2 flip-flops.
- rAl_r -> rAle1_r (build 14, -0.008): rAle1_r's next value rA <= 2 needed an 8-bit
  compare of rAl_r (fanout 9). rAl2_r (low part <= 2) is kept beside the counter (on a
  step: low part in 1..3; on a load: c's low part <= 2), so rAle1_r's next value is one LUT
  of three registers.
- cd_r.n -> nseen_r (build 13, +0.004): hand tested cd_r.n != 0 (a 13-bit compare); nzC_r
  is loaded with cd_r from nzS_r / nzH_r, the flags the successor and command entries
  already use.
- Self-check: both equal their definitions.

**Wrapper (c41adae7).** npulse and ncmd count under their valid bit as an enable, not as
the carry-in of a 32-bit add (cv -> ncmd ran through the carry chain).

**Not changed:**
- bmem -> SlenD_r (+0.006, 0 levels: the block RAM's clock-to-out and a wire). A register
  there delays the successor word a cycle: a loop or fixed link then needs L_MIN = 7, and
  the lookup chain (which shares the port) would have to go back to TD = 0 at DK = 8 or
  take DK = 9. Cost to the user: L_MIN 6 -> 7 is a block of at least 7 cycles (11.7 ns)
  before a fixed or loop link; DK 9 is D_LEAD 25, one more cycle of result-bus lead
  (feedback 1.7 ns longer). Not built.
- aF_r / bFa_r -> acc_r, cnt_r clears (1-2 levels, 83-91% wire, +0.004 or more): the clear
  is the entry decision itself.
- last_r -> rAle1_r / rAhd_r (6 levels, +0.019): the load compares of the chosen candidate.
- e5.S -> c_kindF (6 levels: the order compare), cq_lo -> cq_due2 / cq_due3 (16-bit
  compare), busy_r (running maximum), t_now -> i1.dle / dlc (input carry chains).

**Verification** (the head, 9d0d6716; RTL as 7f062bcc):
- Replay against the emulator, 377 cases (r1-r4 and 57 examples) plus ex_miss_target:
  identical at PIPE 12 (22,924 records) and 13 (23,037), and with --early=9. Each
  intermediate commit (A; A+B; A+B+C) replayed identically at PIPE 12.
- integ_check 8 ok, chirp_check ok, tb_split (LENW 14, 24), tb_tblrace (CN 24, 20; CN = NT
  22, 21), tb_dcarry: all pass at PIPE 12 and 13.
- Mutants (153): at PIPE 12 the replay catches 132, ex_miss_target 1 more (144), the
  benches 12 (tb_split 41, 57, 59, 60, 61, 97; tb_tblrace 114, 115, 119, 124; tb_dcarry
  116, 117). Not caught: 11, 62, 85, 86 (as before), 125-127 (PIPE 13 only), and 146.
  At PIPE 13: replay 135, ex_miss_target 144, benches the same 12; not caught 11, 62, 85,
  86 and 146.
- 146 (a late command start's fault block from the running block) is not observable: a
  late cmd record always follows its queued or short record in an earlier cycle, so its
  fault word is never the first fault. 144 (a missing target's block from the successor
  index) survived the 377 cases: their missing targets are in block 0 or read an X row.
  ex_miss_target puts one in block 2 with the next lookup's rows behind it; c657644e and
  the head pass it, 144 fails it (block 1 for 2).
- Sensitivity: TD = 2 forced at DK = 6 fails 38 of the 160 r2/r3 cases; WLM3 forced at
  CR = 5 stops tb_tblrace CN = NT = 21 on the new end-count check.

**Out of context** at 1.669 ns, one run each (before c657644e, after 7f062bcc; levels,
fanout of the worst net, slack; OOC is a guide, in context is what counts):

| | PIPE 12 before | PIPE 12 after | PIPE 13 before | PIPE 13 after |
|---|---|---|---|---|
| WNS (a DSP path of the pulse math in all four) | +0.062 | +0.067 | +0.039 | +0.046 |
| endpoints below 0.05 / 0.1 ns | 0 / 103 | 0 / 53 | 2 / 16 | 1 / 23 |
| G1 into tad_r | +0.181 L5 (i2.bwe) | +0.650 L2 (didx_r) | +0.090 L6 (i2.bwd) | +0.721 L0 (CE) |
| G1 from the bus bits | +0.181 L5 (tad_r) | +0.285 L5 (dOk_r) | +0.090 L6 (tad_r) | +0.210 L5 (dOk_r) |
| G2 into bF_r | +0.188 L5 fo29 | +0.161 L3 fo17 | +0.187 L4 fo13 | +0.273 L4 fo12 |
| G2 into bFa_r | +0.142 L5 fo29 | +0.238 L3 | +0.174 L4 | +0.261 L4 |
| G2 from dec_r | +0.473 L4 | +0.568 L4 | +0.390 L4 | +0.718 L3 |
| G2 from cq_due2 / cq_dr | +0.271 L3 | +0.364 L3 | +0.174 L4 | +0.261 L4 |
| G3 into fs_q | +0.224 L2 (R, fo689) | +0.241 L3 (D, fo17) | +0.355 L2 (R) | +0.263 L1 (D) |
| G4 into wlm_r | (D from the subtract) | from wlq_r, no logic | | |
| into wlq_r | | +0.380 L4 | | +0.295 L1 |
| into rAle1_r | +0.087 L6 | +0.145 L6 | +0.113 L7 | +0.109 L6 |
| into SlenD_r (not changed) | +0.220 L0 | +0.259 L0 | +0.226 L0 | +0.211 L0 |
| CLB LUT cells / FF cells | 10,153 / 12,473 | 10,222 / 13,014 | 10,202 / 12,907 | 10,197 / 12,990 |

The former failing groups now lead from registers: tad_r takes a 2-level add (or its CE
straight from dF2_r), bF_r / bFa_r three levels from the registered count compares and
the per-slot readiness, the fault word's late / missing conditions are registered before
the word is built (its R pins are now the reset only), and wlm_r is written from a
register. The remaining worst in both OOC runs are DSP paths of the pulse arithmetic.
Build 13's cd_r.n -> nseen_r and rAhz_r -> bF_r (L5) and ws_r -> tad_r (L6) are among the
paths changed. Not changed from build 13's list: the queue's cq_hlt / cq_dlt compares
(i1 -> 16-bit compare, L4), ctl_oh_r -> cq_hd CE (fanout 167), the CDC / tconv wires.

## Open points

- (fourth version, closed in the fifth) The command notice now has dedicated table
  copies and a proved timing (section "Fifth version").
- (fifth version) Slow-clock timing: -0.96 ns after synthesis; the fix proposed above
  (event decided a pair ahead) is not built.

- **Clock rate.** Measured once: -2.32 ns after synthesis, from the serial A -> B -> C
  decision chain, with the block table mapped to flip-flops. See "Out-of-context run"
  for the fixes, not yet run.
- Command queue depth, and flag clearing other than by reset.
- Sample-resolution start and duration in the generator (table above): the player already
  delivers sub-clock offset and duration in samples.

## Next steps (not built)

Mixing matrix; predistortion; readout player and the producer side of the result bus;
conductor (tProc v2 first, proposal step 3); AXI register interface for tables, depths,
flags and state; list-stepped slots (proposal 2b). Also: the generator front end for
sample resolution and ramps; the control-stage arithmetic above.
