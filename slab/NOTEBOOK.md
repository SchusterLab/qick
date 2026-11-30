# Notebook

Running log for the lab fork. Newest entry first. Record dead ends as well as
results, and say where each number came from.

## 2026-11-30: emulator: vectorised measurement and batched feedback shots (branch `lab/qick2-emulator`)

The coordinator's follow-on: sweeps of 10^6 windows in seconds, and feedback runs not
dominated by the Python callback. Note: `slab/notes/qick2-emulator.md`.

- `measure_all(W, ctx)`: every window of a run without feedback as one structured array
  (record fields, last cycle, bit, valid-from, slot snapshot). Loop indices come from
  index slots (a slot stepped by 1 at a level). 10^6 windows: 5 s (measured, load
  about 150; per window in Python: 31 s).
- `run_shots(n, until)`: independent shots, up to 1024 at once in C, one model call per
  round. Seeding rule: shot k of seed S draws from the stream of seed (S, k), a
  counter-based hash stream (or `default_rng((S, k))`), so a shot is identical to its
  one-shot run. 10^5 RB shots with active reset: 14 s (measured, load about 150),
  about the bit-stream speed; the callback is no longer the cost.
- Differential: batched vs one-shot on random feedback systems (`diff.py shots`), and
  `measure_all` vs per window, all backends: 0 differing (counts in the note).
- Bugs found by the shots differential: the one-shot C lockstep path numbered windows in
  measurement order, the Python one in creation order (C now numbers at creation); and
  feedback (lockstep) runs did not measure a window started before `until` that ends at
  or after it, while runs without feedback did (both lockstep loops now measure it).
- Dead ends: a numpy Generator per shot cost 0.6 s per 10^4 shots and fresh C engines
  per shot 0.5 s; replaced by counter-based streams and engines reset in place.

## 2026-11-29: fast emulator of the QICK II sequencer (branch `lab/qick2-emulator`)

The lab head's requirement: a fast emulator that simulates the processor faithfully and
efficiently. Built on `lab/qick2-player` with `lab/qick2-bias` merged (conflicts only in
the three log files, resolved by keeping both sides). Note: `slab/notes/qick2-emulator.md`.

- Package `qick.qick2.emu`: event-driven tone-player engine (pure Python and a C99 core
  through ctypes, compiled on first use; Python chosen automatically when no compiler),
  closed-form loop iterations (exact, mod 2^64 arithmetic), a system layer (tones,
  readout stand-ins with fixed result latency, result-bus feedback in lockstep in C,
  measurement hook, bias stand-in), bit-exact generator samples.
- Timing description `qick_lib/qick/qick2/qick2_timing.json` with `qick.qick2.timing`,
  a generated SV package, and a test that the RTL, reference, driver and bias defaults
  agree with it (they do).
- Differential tests, all 0 differing (measured): 100,000 Lean-generated programs, 10,000
  long random programs (103 M cycles), the 300 RTL-replayed traces and 36 examples,
  directed cases for every fault kind.
- Speeds (measured, loaded machine, one core): 10^5 RB shots with active reset and 100
  gates in 10 to 20 s (C, reference about 20 min, estimated from its rate); a 10^9-cycle
  2D sweep in 1 to 18 s; 1 s waits in microseconds; reference 6,000 to 470,000 cycles/s.
- Dead ends and bugs found while building:
  - closed-form bound on the iteration index one too large (phase D reads it one cycle
    after the closing boundary), found by the long random set; fixed.
  - C lockstep driven from Python was slower than pure Python (ctypes call per cycle);
    the lockstep loop moved into C.
  - C core first kept slot snapshots in malloc'd blocks and the FIFO as a shifted array:
    replaced by a ring buffer with inline snapshots (speed-up not measured separately).

## 2026-11-29: tone player: slot-late flag, third ramp end, CHIRP option, beside the tProc (branch `lab/qick2-player`)

The coordinator's direction (his rule choices; the lab head can overrule them): flag a
slot write too late for its iteration; a three-way ramp end if it costs no DSP; DSP as a
build parameter; integration beside the tProc as the first conductor; kE lower only if
the margin holds. No full-design build: the generator's in-design timing comes first,
and builds run one at a time.

- Rule 20. The coordinator's implicit definition ("the next iteration start of the block
  using that slot") flags writes sent early on purpose, and it cannot tell which pass a
  write is for. So the deadline is explicit: `slotAt s v T`, applied at T - kE. It is
  late (flagged at arrival, applied at once) if T < arrival + kE or if a write of the
  slot is already held. The untimed write stays and is never late.
- Checks:
  - model, spec, proofs;
  - search with 6 seeds x 5000 x 2: 0 failures, 11,108 late timed writes, all flagged;
  - emulator and tests (21);
  - RTL replay: 353 cases identical;
  - mutants: 36 of 37 caught.
- Dead ends:
  - The search RNG had a fixed seed, so repeated runs drew the same programs. Seeds are
    now an argument.
  - `Spec.idealS` compared pulses after a chain fault (1 in 3,000 draws). It was a
    spec bug, now fixed.
  - Mutant "arrival due now not queued" was caught only by chance in the old traces;
    a directed example now catches it.
- Third ramp end (continuous at the starting frequency) on the existing products;
  CHIRP parameter.
- The lab head's rule for the phase after a chirp: "what the phase would have been if
  the starting frequency had been running the whole time, i.e. sin(w0 (t - t0))".
  - It is the coherent ramp end, which is the default everywhere (the driver now
    forwards `frate`/`grate`/`rampEnd`).
  - Proved: `coherent_keeps_frame`, `chirp_start_phase`. Emulator test.
  - `chirp_check.py`, through the player RTL and the generator branch's core with
    ramps: a later w0 pulse equals an uninterrupted w0 tone in 64/64 samples. The DAC
    matches the bit model in 70/70 words for all settings. The two frame-moving ends
    differ in 64/64 samples.
  - The chirp starts at the coherent w0 phase in every setting.
- Integration:
  - `qick2_player_axi`: AXI-Lite tables and flags; the tProc's wave port 0 as its
    command port, conf bit 15 marking player commands, today's words passed through;
  - `make_bd.py --sg-b --player`;
  - `qick.qick2.player_drv`;
  - bench `integ_check.py`, tProc port -> player -> `sg_b_top`: 2 cases x 24 pulses,
    60/60 DAC words equal, flags and first fault read back as the emulator, with this
    tree's generator and the generator branch's latest; D = 4, T_OFF = 20.
- Dead ends, bench:
  - xsim ran for 12 minutes without output: a hang in the bench. The AXI-Lite tasks
    waited for the slave's one-cycle bvalid/rvalid after it had already passed. The
    tasks now sample it at the accepting edge. A watchdog and progress lines were
    added.
  - The passed word was first placed where it collided with a pulse's wave word:
    dropped and flagged *wave lost*, as designed.

## 2026-11-29: tone player, expander and dispatcher: timing met at 599.04 MHz (branch `lab/qick2-player`)

The coordinator's direction (his rule choices; the lab head can overrule them): split
the player into an expander with no absolute time in its decisions and a dispatcher
that starts resolved records on time; every notice "K cycles ahead"; then a fourth
synthesis pass and one full run with a relaxed gate; then the chirp ramp-end change.

- Built: model rule 19 (Lean Model, Spec, Proofs, Break, Gen, Main; emulator; tests)
  and the RTL rewritten on one clock. Leads (cycles / ns): kE 16 / 26.7, K = dlead =
  cnotice 24 / 40.1, word read 8 / 13.3, pipeline 12 / 20.0, lmin 6 / 10.0, lookup
  block >= 8 / 13.3. Minimum gap after a branch 0; fixed chains gapless. Feedback, bit
  to DAC word: 64 cycles / 106.8 ns (fifth version 53 / 88.5).
- Checks: `player search 3000` 0 failures, incl. new "no flag-free run differs from the
  intended schedule" (1666 + 374 flag-free runs, 0 differing); (c) searched, no longer
  proved (`every_cycle` was about the old machine). Replay 346 cases identical (also with
  commands 9 early); gen_seq bit-exact; 16 emulator tests pass.
- Synthesis only (xczu49dr-2, measured): s1 -1.445, s2 -0.237, s3 -0.556 (two self-made
  regressions: dur - 1 in front of a multiplier, the fifth version's lesson again; a
  block-RAM output written straight into LUT RAM), s4 +0.074 ns (decisions of phases A
  and B registered a cycle ahead, legal by rule 18; short-notice flag merged a stage
  later in the same cycle's order).
- Place and route of s4, once, niced, alone (phys_opt with replication): -0.132 after
  placement, -0.050 after phys_opt, **-0.014 ns after routing** (5 endpoints, one path:
  arriving command's time minus kE + 1 into the queue slot, 49-bit subtract, not a
  recurrence). 9,418 LUT, 11,208 FF, 13 DSP, 12.5 BRAM tiles. 594 MHz as placed.
- Chirp `toFrame` now continuous at the FINAL frequency (q = floor(frate tri(dur)/R) -
  dF (t_abs + dur)); model, emulator (new rf = 16 down-chirp test), RTL (two more
  products); traces re-exported; replay identical.
- That path fixed (x formed at the input register), then the final RTL (with the chirp)
  placed and routed once more: **WNS +0.030 ns, WHS +0.030 ns, 0 failing endpoints at
  599.04 MHz**; 9,185 LUT, 11,205 FF, 21 DSP (+8 for the chirp products), 12.5 BRAM
  tiles. Post-synthesis +0.071 ns.
- New searched property (Main `searchMisc`): every late start is preceded by a late
  fault of another record at an earlier cycle (9186 late starts, 0 not preceded); it
  settles the 8-bit late-compare mutant as observationally equivalent (argument in the
  RTL note). The compare is kept: it is the spec's definition and the only check of a
  dispatcher that starts late without a gap.
- Mutants (final RTL, about 90 min niced): 32 of 33 caught after retargeting five that hit dead or
  check-only logic (or did not compile) and adding `ex_cmd_clears_counters` for the loop-counter
  clear; the 33rd (8-bit late compare) is observationally equivalent by the searched property.
- Dead end: the first mutant run (on the s3 commit) was stopped after 10 of 32 to run
  the place and route alone; the run on the final RTL replaces it.

## 2026-11-29: tone player, half-rate control; three synthesis-only runs (branch `lab/qick2-player`)

The coordinator's direction (his rule choices; the lab head can overrule them): the
control at half rate, two schedule entries per slow cycle, one clock domain or a
phase-locked half clock, at most one block boundary per slow cycle, leads in fast cycles,
close the uncaught notice mutant; up to three synthesis-only runs, one full run only with
0.3 ns to spare.

- Built: model rule 18 and time-stamped commands (`startAt`, notice 6, `short` record at
  arrival when less) in Lean (Model, Spec, Proofs, Break, Gen, Main) and the emulator;
  RTL rewritten on `clk2` (phase-locked half clock; argued over a clock enable in the RTL
  note) with a fast-clock serialiser. New Lean theorems `startCmd_rdy`,
  `short_at_arrival`, `pair_notice` (6 suffices for either parity; 5 does not).
- Leads (fast cycles / ns): decision 8 / 13.4, notice 6 / 10.0, minimum block (fixed,
  loop) 6 / 10.0, time-offset 6 / 10.0, iteration >= 2 / 3.3. Feedback: bit to DAC 53
  cycles / 88.5 ns (was 48 / 80.1); gen_check offset 45 (was 41).
- Replay: 345 cases identical (93 runs with `startAt`, 106 short records, 268 events two
  cycles apart); gen_seq bit-exact; 15 emulator tests pass; `player search 20000` 0
  failures.
- Synthesis only (xczu49dr-2, measured): h1 -1.515 / h2 -1.198 / h3 -0.964 ns on clk2;
  h3 22,207 LUT, 13,023 FF, 13 DSP, 26 BRAM tiles, serialiser +0.330 ns, fast clock
  -0.061 ns (a ramp DSP path). Gate not met, so no full run. Dead end noted: the
  pair's event decision is 15 LUT levels; next would be to decide it a pair ahead.
- Mutants: 25 of 26 caught (about 1.5 h, niced). Not caught: "odd-cycle decision's lead
  counted from the even cycle" (`dlc` D_LEAD - 2 instead of - 1). Equivalent, by
  argument not proof: the end is always decision + 8, so of the same parity, and for an
  odd decision the odd readiness (dlc <= 1) is reached in the same pair either way.

## 2026-11-29: tone player, one-port tables and fixed notice; three synthesis-only runs (branch `lab/qick2-player`)

The coordinator's direction after the 2.3 ns miss (his rule choice; the lab head can
overrule it): one registered read port per table, a minimum block length so successors
are fetched during the block, lookup reads after the decision with whatever lead that
needs, shallow registered decisions; synthesis-only iterations (up to three) gated on
<= 7 logic levels before one full run.

- **Model**: rule 17 (`Cfg.lmin` = 4: a fixed or loop link is taken no earlier than lmin
  cycles after the last iteration was entered; shorter is late), dlead default 7.
  Proofs: the dense-chain theorem now needs fixed blocks at least lmin long and carries
  "went = base". `player search 20000`: 0 failures. Emulator: the same rule; the table
  builder refuses short fixed/loop blocks. Tests 13 pass (new: minimum block length).
- **RTL**: four one-port BRAM tables; block-table port shared by fixed slots and
  command-word reads into a store by id; registered cnt+1; parallel sums; the
  entry-time decision taken a cycle later (hence D_LEAD 7, not 6). Leads: command
  notice 5 (8.3 ns), D_LEAD 7 (11.7 ns), L_MIN 4 (6.7 ns), slot wait 4 (6.7 ns).
- **Checks**: replay 336 cases identical at command lead 5 and 9; mutants 21 of 22 caught; not caught: "command started before
  its word is read" (no case has a word still unread at the command's time; a bound on
  block-table port steals against the 5-cycle notice is open);
  candidate B bit-exact (gen_seq).
- **Synthesis only** (measured, post-synthesis): s1 7.9k LUT, WNS -1.73 ns, 14 levels
  (successor loop test through the counters); s2 8.2k LUT, -1.06 ns, 11 (ramp product
  out of the DSP registers fixed); s3 8.5k LUT, 7.1k FF, 14 DSP, 12 BRAM tiles, 0 URAM,
  **-0.86 ns, 12 levels** (35-bit slack and elapsed-time sums behind the "entered"
  select; 48-bit command compares against t). Over the 7-level gate after three
  iterations, so no place and route. Reports stay in the scratch directory (they carry
  the hostname).
- **Dead end**: 6-level paths already miss by ~0.6 ns at this stage, so reaching 7 levels
  would not close 599 MHz by itself. View recorded in the RTL note: run the control
  stage at half the generator clock with two entries per cycle.

## 2026-11-29: tone player, control counters, lookup width, first out-of-context run (branch `lab/qick2-player`)

The coordinator asked for two things: control arithmetic no deeper than about 6 levels,
and a lookup-width parameter. Then one out-of-context run.

- **Model** (two new rules, plus `lw`):
  - an entry with a time-offset slot starts no earlier than tlead = 4 cycles after its
    iteration is entered;
  - a lookup bit counts if written since the iteration was entered (it was: since its
    scheduled start; this differs only for a late iteration);
  - `lw` (0..4) is the lookup width; with lw = 0 a lookup stops the chain.
  The proofs were rebuilt. The search (20000 draws) has 0 failures.
- **Emulator and tests.** The emulator follows the model; traces were re-exported. A new
  test covers the time-offset lead. The sweep test's minimum delay is now 3.
- **RTL changes:**
  - relative counters (`r = D - t - 1`, `el = t - base`, `rel = el - snap`) and per-candidate
    precomputation;
  - block RAM for the schedule (streamed, 4 entry copies in the block word) and the pulse
    table;
  - slot snapshot in 2 stages;
  - pipelined products (P_OUT 16);
  - `LW` parameter.
- **Replay and mutants.** The replay of 320 runs at LW 4/2/0 plus 15 examples, with
  commands 2 and 7 ahead, is all identical. All 17 mutants were caught. The
  stream-queue mutant needed a new example, `ex_stream_wait`; random runs never fill the
  queue.
- **Generator check:** 768/768 bit-exact, offset 41.
- **Out-of-context run (measured, after synthesis only):** 137k LUT, 77k FF, 14 DSP,
  14 BRAM tiles, 0 URAM; **WNS -2.323 ns.**
  - The block table (an array of structs) was built from 70k FF, not LUT RAM.
  - The worst path is the serial phase chain A -> B -> C into the stream queue (13 LUT
    levels), not arithmetic.
  - Stopped at opt_design. Placing that would take hours and measure the wrong design.
- **Next:** the block table as a plain vector; flatten the phase chain into registered
  flags and final muxes. Then rerun.
- The run used `scratchpad/ooc`, which the generator agent had used before. Its
  `vivado.log` there was overwritten; its `.rpt` files are intact.

## 2026-11-29: tone player, fixed decision lead and registered tables (branch `lab/qick2-player`)

The coordinator chose this (the lab head can overrule it). A lookup is now decided
`dlead` cycles before the block's scheduled end. It uses result bits written in
[iteration start, decision]. If any bit is missing, stale is set at the decision; if the
decision itself is late, late is set. Fixed links are unchanged.

- **Model.** The decision is a new phase D, with `ready` for the boundary. `tri` gets a
  compiled closed form through a proved `@[csimp]` lemma, so exports with 32-bit slots
  now run. Changed files: Model, Spec, Proofs, Break (new examples) and Gen/Main (random
  dlead from 1 to 4; RTL exports have no start command before cycle 2).
- **Search.** 20000 draws with 0 failures (numbers in the model note).
- **Emulator and tests.** Both follow the model; the trace file was re-exported. The
  active-reset test now expects the decision at 37, and a test was added for the edge
  case (written at 37 counts, at 38 is stale).
- **RTL.** D_LEAD = 3, the smallest value that reads each table in its own stage:
  result bits to target address, then the target table, then the block table. No table
  is read and used in one cycle:
  - entry words carry a copy of the pulse's time offset;
  - block words carry copies of their first two entries;
  - the schedule has two read ports;
  - successors are read when a block is entered;
  - the queued command words are read ahead.
  A command must arrive 2 cycles before its time.
- **Replay.** 334 cases (four configurations, including D_LEAD = 5 and SW = 32), with
  commands 2 and 7 cycles ahead: all identical. The generator check is unchanged
  (768/768 bit-exact). 13 of 13 mutants were caught.
- **Cost.** 3 cycles (5.0 ns at 599 MHz) from result valid to the conditional pulse.
- **Logic depth (estimates, not measured).** The table stages are about 3 levels each
  and the successor reads about 6-7. The critical path is now the control stage's 48-bit
  time arithmetic, about 12-16 levels.
- **Resources.** The block table now needs 7 read ports, about 5.9k LUT in distributed
  RAM.

## 2026-11-29: QICK II tone player in SystemVerilog, simulation (branch `lab/qick2-player`)

Proposal section 8 step 2. Note: `slab/notes/qick2-player-rtl.md`. xsim only; no synthesis.
- `firmware/ip/qick2_player_v1/src/qick2_player.sv`: one tone, the model's rules cycle for
  cycle. Control stage = model cycle t; start record, all records, flags and first fault at
  t + 6. Schedule (synchronous, read one entry ahead) and pulse values (2-cycle read) are
  registered memories; block table (with a copy of each block's first entry), lookup
  targets and each pulse's time-offset field are asynchronous, because the model enters a
  looked-up block and starts its first entry in the cycle of the decision.
- Replay (`slab/sim/qick2_player/replay.py`), record for record and flag for flag:
  320 Lean-model runs in 4 build configurations (13,751 records, 7,875 starts, 160 with a
  flag) and 11 worked examples from the emulator (RB with a pulse on every clock for
  10,000 cycles, active reset, nested sweep, chirps, flagged-when-due cases): all identical.
  Same cases with every start command sent up to 7 cycles ahead with its time: all identical.
- Mutants: eight one-line bugs in the RTL, replayed on 170 cases: seven caught at once
  (7 to 35 failing cases each). The eighth, the late compare on 8 bits of time, passed
  everything: a pulse late by a multiple of 256 with no earlier fault never occurred. A
  directed example (`ex_late_256`: an entry pushed back exactly 256 cycles by the previous
  entry's time-offset slot, inside the block) now catches it; the RTL passes it.
- Differences found: none in the final replay. The model note's rule 5 said bits valid in
  [base, D]; the model (and now the RTL) read them when the end is taken, so [base, t]:
  note corrected. The export gained a mode with fixed build parameters and one start per
  cycle (default export unchanged). The model cannot export slot durations near 2^32
  (unary `tri` overflows the stack): the wide configuration uses SW = 12.
- Into candidate B (`gen_check.py`, `cand_gen_core` behind a whole-clock adapter):
  back-to-back pulses, four frequencies, a virtual Z, a phase offset: 768 of 768 samples
  bit-exact against emulator records x `numerics.cand_rtl_output`, 31 cycles from control
  stage to DAC word. A pulse at sub-clock offset 5, 40 samples: 48 samples differ, as the
  generator plays whole clocks. B has no ramps (not compared). What it needs for sample
  resolution and ramps, with estimates: the note's table.
- Estimated (from the code) ~4.5k LUT, ~4.5k FF, ~13 DSP, 5 BRAM/URAM per tone. The
  one-cycle lookup chain is long (rough 20-30 levels): the model's same-cycle lookup rule
  probably cannot run at 600 MHz; options (decision lead, prefetched successors, slower
  clock) are listed as an open point.

## 2026-11-29: QICK II tone player, rules model and emulator (branch `lab/qick2-design`)

Proposal section 8 step 1, including section 2a (ramps; slots stepped per loop level).
Write-up: `slab/notes/qick2-player-model.md`. No hardware.
- Lean 4.36 model of one tone player (`slab/verify/qick2-player/`): pulse table, schedule
  with per-entry times, blocks with repeats, loop levels and next = stop / fixed / lookup
  on up to 4 result bits / counted loop; frames; slots = base + per-level accumulated
  steps; per-sample frequency and gain ramps; sticky late / overlap / stale / underrun
  with the first fault latched. Rules the proposal leaves open are chosen and listed
  (15 of them) in the note.
- Proved (no sorry): flags exactly summarize the faults in the log; never early; at most
  one start per cycle; a dense self-linked block starts a pulse on every cycle for ever
  with no flag; the run depends only on loaded tables and inputs so far; start phase and
  every sample of a ramp, with the per-clock additions equal to the closed form; slot
  value = base + sum step x counter.
- Searched against an independent "intended schedule" (20000 draws each of clean-biased and fault-injecting tables: 16885 fault-free schedules with no flag and identical starts, 22117 faulty with a flag at most 10 cycles after the intended fault, 0 failures; 2000 dense 1000-cycle runs with a start every cycle; 270030 pulses in the phase test).
- Found by a diagnostic on the search: late block ends and late commands were flagged
  only when they resolved, so a block waiting on an entry far past its end, or a command
  behind an endless chain, was silent indefinitely. Now flagged when due.
- Python emulator `qick.qick2.player_emu` replays 300 exported model runs record for
  record; worked examples: 10000-cycle RB-like sequence with a pulse every clock, active
  reset by lookup with no conductor, nested delay x frequency sweep with no commands, chirp
  against the closed form.
## 2026-11-29: bias player built and simulated (branch `lab/qick2-bias`)

Dave approved the bias player for current and future hardware. Built for today's box in
simulation only (xsim 2024.1; no synthesis, no board): `firmware/ip/qick2_bias_player_v1/`,
model `qick.qick2.bias_emu`, bench `slab/sim/bias_player/`. Note section 7.

- Grid: 8 DAC slots of 1.339 us plus a readback slot that carries both frames of a read at
  13.44 MHz (FSDO = 0 allows 15 MHz on read): **16.07 us, 62.2 kHz per DAC**, not the 12.05 us
  of the design. Without readback 10.71 us. One bus per DAC is a parameter change (2.08 us
  with a 56-T slot, kept under the DAC's default 0.5 MHz update rate).
- 17 cases pass; DAC updates (496), registers, flags and first faults agree exactly with the
  model. Measured at the DAC models: SYNC high 111.6 ns between slots, every SPI minimum met
  (tightest: read-out SCLK high/low 37.2 ns against 33 ns). Two deliberate RTL bugs and one model bug are caught.
- Rules I had to choose: a DAC is driven only after adoption (readback or supervisor
  declaration), so reset sends nothing; reset waits for a frame in flight; stop freezes,
  program end lets ramps finish; handing the bus to Linux invalidates every DAC; grid counted
  from the player's reset, with its absolute phase readable.
- Estimated 7.3k FF, 3k LUT, 1 BRAM36 from the code (FFs dominated by per-DAC registers;
  LUTRAM would cut it). Timing at 430 MHz not tried; the 44/48-bit stages will want splitting.
- Library, three separate commits, unit-tested against a fake SPI, not run on a board:
  CONFIG1 = 0x000E00; `send_m` waits for `IPISR.DTR_Empty`; bias start-up holds the present
  code of a configured DAC (`bias_init='zero'` restores 0 V).
- Dead end: `slab/sim/bias_player/numbers.py` shadows the standard `numbers` module for any
  script run from that directory (numpy fails to import); `cases.py` drops its own directory
  from `sys.path`.

## 2026-11-29: real-time control of the 20-bit bias DACs (branch `lab/qick2-bias`)

Dave (IDEAS A21): the bias DACs are used only as DC sources set from software; they should be
rampable in real time. Desk study, no board: `slab/notes/qick2-bias-realtime.md`, arithmetic
in `slab/sim/bias_player/numbers.py`. Sources: the TI DAC11001A data sheet (SLASEL0B, read in
full), sheet 4 of the public main-board schematic (900 dpi), the public `qick_rf216_v2.hwh`,
the rfbv2 block design, and the library.

- Today: Linux drives `axi_quad_spi`, with SCLK 100 MHz / 16 = 6.25 MHz (from the hwh) and 32-bit
  frames of 5.12 us. All eight DACs share one bus through 8:1 bus switches (S0-S2); LDAC is
  grounded and CLR is a constant 1. Python latency was not measured.
- The output stage is the real limit: 49.9 ohm plus the DG469 into 1.0 uF at each SMA, a 3 kHz
  filter with tau = 53.5 us. The slope is limited by the amplifier current into 1 uF (about
  10-30 V/ms; the current was not found). Switch off, or SWEN undriven (4.7 k pull-down), grounds
  each output through about 100 ohm.
- Proposed: a bias player on the tProc timing clock. 26.88 MHz SCLK, 36-SCLK slots, 8 DAC slots
  plus 1 service slot, giving 83 kHz per DAC on a 12.05 us grid (747 kHz if one DAC gets every
  slot); ramps by addition; clip and slew limits that only Linux can set; hold on stop; a frame
  only when the code changes. Estimated cost: about 1.5k LUT, 2.5k FF, 2-4 BRAM.
- Covered: flux sweeps, slow ramps, modulation to about 300 Hz (1 kHz with calibration),
  drift feedback. Not covered: kHz-100 kHz raster lines and simultaneous updates. Those
  became ten hardware requests.
- Found: the library sets LDACMODE = 1 although LDAC is grounded (the data sheet asks for 0);
  `spi.send_m` does not wait for the frame before raising chip select. Both are in
  UPSTREAM-LOG as B22 and B23.

## 2026-11-29: QICK II proposal, draft 2 (branch `lab/qick2-design`)

`slab/notes/qick2-proposal.md`. Written after reading Sandia's Octet papers
(arXiv:2207.14357, 2305.02311, 2104.00759; gateware not public), FIREQ
(arXiv:2608.29399; firmware repository private, only .bit/.hwh public), and the
Zurich Instruments and Qblox sequencer documentation. Changes from draft 1: the
unit is a tone with its own player (no channel grouping by qubit); three tables
per tone (pulse, schedule, block); frame registers; branch by lookup on a result
bus; channel kinds as build parameters; tProc v2 as the first conductor on the
ZCU216. Nothing built.

## 2026-11-29: QICK II generator, baseline and candidates (branch `lab/qick2-generator`)

Dave asked for the generators to be designed from scratch, with today's as the baseline.
Note: [notes/qick2-generator.md](notes/qick2-generator.md). Files: `sim/qick2_generator/`.

**Baseline (measured on the 2026-11-27 routed checkpoint)**
- `sg_v6`: 83 DSP, ~6.2 k LUT, 32 RAMB36 of DDS tables plus 16-64 for the envelope.
- `int4`: 91 DSP. `mixmux8`: 176 DSP, 64 RAMB36.
- The generators use 1509 of the build's 2049 DSPs. Sixteen full-speed v6 channels would
  need more block RAM than the part has.
- Worst generator path (+3 ps): the per-lane `pinc*i` adds.

**Baseline (simulated in xsim)**
- The v6 control block plays 2-cycle pulses back to back and hangs on 1.
- The int4 block hangs on 2: its count compare reads the previous word's `nsamp`.
  That is where the library's minimum of 3 comes from.

**Baseline (model)**
- The product path reaches only half of full scale: −6 dB range and SINAD for every
  arbitrary pulse.
- Both bit-slice floors bias the output by −0.5 to −1 LSB16. That is far too small to
  explain the 0.0023 FS floor seen on RF boards.

**Candidate B** (stateless: phase from absolute time, own quarter-wave tables with a LUT
Taylor correction, 3 DSPs per lane, URAM envelope, pulse table)
- RTL matches the numpy model bit for bit over 640 words, with a new pulse on every
  cycle.
- One out-of-context run at 599.04 MHz, niced on a loaded machine: 51 DSP, 6.7 k LUT,
  14 RAMB36, 8 URAM. WNS −132 ps (77 endpoints), all in the Taylor partial-product stage;
  the fix (an extra pipeline stage) is known and was not run.
- A first run mapped the DSP cascade badly and was stopped after synthesis.
- Third run, with the correction ROM in LUTs and the Taylor product split over one more
  cycle: still bit-exact, 51 DSP, 7.3 k LUT, 8.0 k FF, 10 RAMB36, 8 URAM, WNS +9 ps,
  latency 27 cycles. Not yet the +100 ps target.
- Added an estimates-only scaling section: 24 and 32 lanes, a device with about 2,250
  DSPs, and the option of a lower rate with the converter's interpolation and NCO.

**Recommendation**: prototype B. Candidate A (today's datapath with a new issue stage)
is the fallback.

**Drop-in block for the ZCU216 (Dave: build what can be tested now)**
- Fourth OOC run, with the correction add split and `Phi` held in 4 copies: bit-exact,
  51 DSP, 7.2 k LUT, 8.4 k FF, 10 RAMB36, 8 URAM, **WNS +169 ps** (measured), latency 28.
- `firmware/ip/axis_sg_b_v1`: B behind v6's ports (AXI-Lite, s0 envelope load, s1
  160-bit wave word, m_axis). It adds the tProc time-zero event over a toggle
  synchroniser, and an output delay that makes its latency equal to v6's.
- xsim, the same envelope and 11 wave words through v6 (ideal DDS model) and through B:
  - same latency; pulse words within 2 LSB16, mean +0.93 (v6's floors);
  - exactly 2× with full scale;
  - v6's idle "last value" is the second-to-last word's sample, a v6 bug.
- `make_bd.py --sg-b` (written, not built) puts it on channel 0. Driver `AxisSgB`, asm
  entries, and `slab/tests/test_sg_b_driver.py` (passes; a program compiles identically
  for v6 and B).

## 2026-11-29: QICK II sequencer, design draft 1 (branch `lab/qick2-design`)

Dave's direction: design the best core we can, without backwards compatibility as a constraint, to last. Draft:
[notes/qick2-sequencer.md](notes/qick2-sequencer.md). Per-channel schedule players, RISC-V conductor(s) programmed in
C with the standard toolchain, one time base, sticky late/lost flags, declarative sequences as the user layer, a
Lean model as the reference for emulator and firmware. A proposal only; nothing built.
## 2026-11-29: readout chain timing limits and trace capture (branch `lab/readout-limits`)

Dave: many very fast readouts may hit buffer overflows or timing issues; and
later, what an "oscilloscope mode" would take. Reading of the RTL and library
for the stock and lab ZCU216 tProc v2 designs, plus an xsim bench of the
buffers' capture FSMs (`slab/sim/readout_limits/`, ideal clocks 430.08 /
307.2 MHz, trigger through the 2-flop synchroniser). Full write-up:
`slab/notes/readout-limits.md`. Nothing run on a board.

Simulated (`avg.sv`, `buffer.sv`):
- A trigger while a window is open is ignored: the open window keeps exactly
  L samples and its start; the second trigger leaves no entry and no flag.
- Minimum spacing of rising edges L + 4 readout cycles (decimated L + 2). At
  13.57 readout cycles for L = 10 (19 tProc cycles) every other trigger is
  lost, because the readout-clock spacing alternates 13/14: the safe rule is
  L + 5.
- Memory full: both memories wrap and overwrite from address 0, silently
  (20 windows into 16 entries; 100 samples into 64).
- Latency: window sample 0 is 3 readout cycles after the readout edge following
  the trigger's tProc edge, at all 28 phases of the common period.
- A trigger held high 100 cycles gives one window.

Read, not simulated: the streamer's overflow test precedes the DMA (an
overwrite during the transfer is missed) and uses readout 0's size for every
channel; `read_input` never checks the input port's "new" bit; readout
configurations are not checked against open windows; the feedback FIFO path is
independent of the host DMA; the DDR4 writer can drop samples under
back-pressure (broadcasters without tready). Logged as B14-B18 in
`UPSTREAM-LOG.md`.

Traces today: decimated buffer 13.3 us (ro 0, 1), 26.7 or 107 us (PFB
outputs); MR buffer 3.33 us at 2457.6 MS/s, ro 0 or 1 only; DDR4 buffer 4 GB,
one readout at a time, one record per arming. `acquire_decimated` averages
across rounds in software, one program run per round (estimated 1-3 ms on the
board, 10-30 ms through Pyro). No multi-channel streaming-to-RAM firmware
exists in this repository or on any upstream branch (searched all 19).

Estimates to measure on a board first: streamer loop time (sets the
sustained readout rate), `acquire_decimated` time per round, feedback latency,
and whether any trigger phase is metastable on a given build (sweep the
trigger time by single tProc cycles and look for a one-sample spread).

## 2026-11-28: frequency-planning module `qick.freqplan`

Dave asked for library functions that say where images land, which bands
alias into the readout band, and which frequency ranges are bad, without
making the library hard to use. Added `qick/freqplan.py` (stdlib only, works
from a saved `QickConfig`): `gen_images`, `ro_aliases`, `check_freq`,
`bad_ranges` + `describe`, `compare_plans`. Results are plain dicts; every
issue says whether it rests on exact arithmetic or an estimate. Usage and
limits in `slab/notes/freqplan.md`; 18 tests in `slab/tests/test_freqplan.py`.

The physics and default margins (±50 MHz at Nyquist edges, ±10 MHz at narrow
spurs) are those of the clock-plan study (branch `lab/clock-plan`). Checked
against `clock_plan.py` on today's plan (testbench config, tProc core set to
215.04 MHz): identical masks in 3-6 GHz and 0.05-1 GHz after allowing for two
slips found in the study script (one clock harmonic beyond `--harm-max`
counted; `aliases()` misses h - k fs for harmonics above the ADC rate). In
5-8.5 GHz `freqplan` gives 63.0 % clean against the study's 56.5 %: it checks
only the generator's own DAC tile and only images below 10 GHz.

New finding from the model: in the study's family (DAC fs = 4 x ADC fs) the
DAC image fs_dac - f lands exactly on the readout's digital frequency for
every f. It is coherent with the tone (a fixed IQ offset, like a leak), so it
is reported as `info` and not counted as bad, but the readout's analog filter
should still reject fs_dac - f.

Measured example used as a test: ADC at 2457.6 MS/s, 6950 MHz appears at
422.8 MHz, and so do 5338.0 and 7795.6 MHz.

Follow-up (quieter output): `describe()` now lists only exact-arithmetic
ranges (warning, error) and counts the estimated spur locations in one line
(`detail=True` lists them); `estimates=False` on `check_freq`/`bad_ranges`
keeps only exact issues. Clock harmonics are counted to order 5 per clock by
default (`harm_order`; 0 = the study's rule): no measurement says which are
visible, and an ideal square wave's n-th harmonic is 1/n of the fundamental.
5-8.5 GHz on the testbench config: 68.4 % clean (57.8 % with every harmonic to
3 GHz), 92.6 % ignoring estimates. The two clock-plan slips are now fixed on
`lab/clock-plan`.

## 2026-11-28: lab version numbers and release notes in the package

At Dave's request, lab releases are numbered `<upstream>.<lab>`: the first is
`0.2.450.1`, the same library code as the earlier tag `slab-0.2.450-1`. The lab
number lives in `qick_lib/qick/LAB_VERSION`, so upstream's `VERSION` stays
untouched and syncs do not conflict; `__init__.py` and `setup.py` append it
(checked: `qick.__version__` and the built wheel both read `0.2.450.1`). Dave
also asked that the library always ship with a description of the firmware it
goes with: release notes (`LAB_RELEASE.md`) and a manifest of lab firmware
builds with their sha256s (`lab_firmware.json`) are package data, read with
`qick.lab_release`; `identify(bitfile)` names the build a file came from.
Counter rule chosen: it restarts at 0 on each new upstream number (the sync
script does this), so `.0` always means unreleased. Not yet done: the firmware
itself does not carry the version (a constant register or the bitstream's
USR_ACCESS word would let the library read it from the loaded image).

Variants (Dave: a main lab version plus variants people can customise):
firmware variants are named presets of the lab design generator, on `main`;
code variants are `variant/<name>` branches that merge `main` in and label
their version `+<name>` through `qick_lib/qick/LAB_VARIANT`. Rules in
`slab/README.md`.

## 2026-11-26: first runs of the lab images on a board; larger-memory weighted build

Builds (Vivado 2024.1, same recipe as 11-25, source `main` at the tag
`slab-0.2.450-1`; the size changes were made in the build copy and are not yet
in `make_bd.py`):

- Weighted, larger memories: tProc `PMEM_AW` 14; weighted buffers 0 and 1 with
  `N_BUF` 14 and `N_WGT` 14; buffers 2-9 `N_WGT` 13. Meets timing (setup
  +0.009 ns, hold +0.010 ns), block RAM 93.75 %. Bitstream sha256 `9f3cec75...`.
- Plain buffers (`axis_avg_buffer` 1.2, `N_BUF` 15 on readouts 0 and 1,
  `PMEM_AW` 14, no weights): routed 0.062 ns short on setup (134 endpoints).
  Three polish passes on the routed checkpoint (`place_design
  -post_place_opt`, `phys_opt_design`, `route_design`, `phys_opt_design`)
  went -0.015, then -0.193 and -0.010, then +0.003 ns: meets timing (setup
  +0.003 ns, hold +0.008 ns), block RAM 88.1 %, finished 11-27 02:08.
  Bitstream sha256 `a004d9c4...`. Not run on a board. Placement-preserving
  steps (fanout optimisation, retiming, re-route) did not move the last
  0.010 ns; only another re-placement round did, so each round is a new draw.
- `N_WGT` 14 on all ten readouts (program memory 4096): fits in 94.8 % block
  RAM (my earlier estimate of over 99 % was wrong) and routed 0.028 ns short
  on setup (56 endpoints). Not polished.

Board runs, done by the measurement side on a ZCU216 that normally runs a
2024 custom image (tProc rev 21, qick 0.2.420, Pyro server from a Jupyter
cell). I did not have access to the board; these are their reported results.

1. Library tag `slab-0.2.450-1` on the board (Python 3.8.2) and client with
   the unchanged 2024 image: their reference measurements matched, and the
   board description differed only by new keys. Before this I compared the
   2024 hardware description statically against the tagged drivers (block
   versions, required parameters) and found nothing missing.
2. The 11-25 weighted image (`e20611d4...`): loaded first time by restarting
   the server with the new bitfile, 33-36 s. Default weights measured at
   -88.6 degrees from unit weights (fit +-3 degrees) with per-sample noise
   0.50 of stock, as the simulation predicts (-90 degrees, half scale). A
   single non-zero weight gave a decimated trace non-zero at that sample only.
   A program with 300 readouts per repetition and no hold lost nothing (the
   2024 image lost 14.7 % on the same program).
3. The larger-memory weighted image: sizes read back as built; 16384-sample
   traces and streams of 750 and 2000 readouts per repetition with no stale
   data.
4. Back to the 2024 image: description identical to before (0 differences).

Not checked on the board: window sum against the accumulated value on one
shot, minimum trigger spacing, the lost-push flags read directly
(`soc.check_tproc_queues()`), and the DAC outputs during a load.

Start-up differences of the newer library that were checked on the board
first and were harmless there: `libi2c.so` and `libsensors.so` load at import;
the library reads the DAC_AVTT rail and would switch it if the image's output
current mode asked for it (both images 20 mA mode, rail 2.475 V, no switch);
the reference-clock equality check. `BOARD=ZCU216` comes from the Jupyter
service's environment and is empty in a plain root shell: a service that
starts QickSoc must set it.

## 2026-11-26: weighted readout buffer simulated against a numpy model (branch `lab/weighted-buffer-sim`)

Question from the measurement side: what exactly does `axis_weighted_buffer`
v1.3 compute, so optimal-filter weights can be designed without guessing.
Simulation only, nothing on a board. Summary and usage in
`slab/notes/weighted-readout.md`; bench in `slab/sim/weighted_buffer/`.

- Bench: the whole IP in xsim (AXI-Lite registers, weight stream as
  `load_weights` sends it, both buffers, read-back streams), N_AVG 13, N_BUF
  12, N_WGT 13 and 14. The DSP macro is Xilinx's simulation model generated
  from the `.xci` (upgraded rev 3 to rev 6 in 2024.1; Automatic pipelining
  gives 4 registers A1, A2, M, P, although `matched_filter.vhd` says
  `DSP_LATENCY = 3`; the mismatch only moves which sample opens the window).
  The N_WGT 13 cases were repeated on the post-synthesis netlist (DSP48E2 and
  block RAM primitives); same results.
- Formula, bit-exact on 2304 extreme pairs and random data: with `wI` = column
  0 (lower 16 bits) and `wQ` = column 1, `y_I = (I*wQ + Q*wI) >> 16`,
  `y_Q = (Q*wQ - I*wI) >> 16`, i.e. `y = (I + jQ)(wQ - j wI) / 2**16`,
  floored. Not `x * (wI + j wQ)` as the column names suggest: the library
  default `(32766, 0)` multiplies by -j/2 (90 degree rotation), not by a real
  0.49997. To multiply by `conj(h)` load `(h.imag, h.real)`.
- Window: weight n on window sample n, exactly `length` samples, sample 0 one
  readout clock after the trigger's rising edge at the IP. Each trigger
  restarts at weight 0; past 2**N_WGT the index wraps. After the window the
  decimated buffer sees `w[length..length+2]` and then `w[0]`.
- Triggers need a spacing of at least length + 4 readout cycles; at length + 3
  or less the accumulated buffer silently skips triggers and misweights. 300
  windows at length + 4: 300 identical, correct entries. A trigger held high
  longer than length + 4 cycles restarts the weights.
- No wrap with |w| <= 32766 at full-scale I and Q; only (-32768, -32768) x
  (-32768, -32768) wraps. Floor bias -0.5 LSB per non-zero-weight sample on I
  and Q alike: -768 +- 11 at N = 1536, -4096 +- 25 at N = 8192.
- Reload and partial load at an address work. In RTL simulation they did not
  at first: xsim mis-connects the 13-bit start address to the 32-bit VHDL port
  `DW_ADDR_REG` (a load at 128 landed at 0). Synthesis connects the low bits
  (Synth 8-689) and the netlist loads correctly, so `run.sh` zero-extends the
  port in its simulation copy only.
- With gaps in tvalid the weights misalign (tvalid delayed 7 cycles, data 9).
  The lab's readouts should give continuous tvalid (not simulated).
- Not checked: hardware, DMA/driver path, trigger timing relative to the tProc,
  edge counting, the m2 port.

## 2026-11-25: lab ZCU216 build with the overflow fix meets timing; survey of upstream branches

- Built `slab_tprocv2_216` from `lab/tproc-overflow` (`bad1a662`) in Vivado
  2024.1 with place directive `EarlyBlockPlacement`, `AggressiveExplore` for
  phys-opt and route, and post-route phys-opt. Result without any manual
  step: WNS +0.003 ns, WHS +0.010 ns, 2 h 38 min for implementation. Merged
  the branch into `main`. Not yet run on a board.
- Upstream's open pull request 446 (`fusesoc-hog`) rewrites the firmware tree
  (FuseSoC cores, Hog projects, `firmware/projects` removed) and its tProc
  notes mention a revision 29 with a different meaning (a QP2 flag). Our
  library detects the lab firmware by the `FIFO_GUARD` parameter, not by the
  revision number, so the two cannot be confused, but the number will need
  changing when that branch lands.
- Upstream has no public QICK-II or Versal branch. The Harvey Mudd / HRL work
  that puts the RISC-Q core in front of QICK's generators is public at
  `github.com/juliacygong/HRL_clinic`.

## 2026-11-25: tProc v2 dispatcher queue overflow (branch `lab/tproc-overflow`)

Report: on a ZCU216 with stock tProc v2 firmware and library 0.2.450, a shot with
N = 300 readouts (`send_readoutconfig`, `pulse`, `trigger(ros=[ch], pins=[0])`,
microsecond spacing) put only about 255 readouts per repetition into the
accumulated buffer, contiguous; the next program's data were shifted too; a
`wait(0)` every 32 triggers fixed it.

Queue use per operation (tProc v2, one 512-entry queue per port, usable 511):
a `trigger` takes 2 entries (set and clear) in the queue of each trigger port
it drives, so `ros=[ch], pins=[0]` takes 2 in port 10's queue and 2 in port 0's;
a `pulse` takes 1 entry per waveform in its generator's wave queue (a pulse
built from several waveforms takes several); a `send_readoutconfig` takes 1 in
the readout's wave queue. With N = 300 the two trigger queues need 600 entries
each, the wave queues 300. 511 / 2 = 255.5 triggers is the reported count:
the trigger queue filled and everything pushed after that was dropped until
`wait_auto` let it drain.

Simulation (`slab/sim/fifo_overflow/`, xsim, qick_processor configured like the
stock design: 20 trigger, 16 wave, 1 data port, FIFO_DEPTH 9, t_clk 430.08 MHz,
core 215.04 MHz; N = 300, 2 repetitions, 2 us spacing):

| Sources | TPROC_CFG | readout triggers out | lost pushes | REG9 |
|---|---|---|---|---|
| rev 21 (stock 2024-09 design), before this change | 0 | 600 / 600 | 0 | n/a |
| this fork before this change | 0 | 600 / 600 | 0 | 0x009 |
| this fork before this change | 0x800 (no pause) | 538 / 600 | 244 trigger | 0x009 (no flags) |
| this change | 0 | 600 / 600 | 0 | 0x009 |
| this change | 0x800 (no pause) | 538 / 600 | 244 trigger | 0x109 (trigger flag); 0x009 after the next start |

With this change and the pause on, no queue was ever full (full cycles 0;
26511 before the change) and nothing was lost for N = 500 unrolled (2000
trigger pushes) and N = 2000 in a tProc loop (8000 trigger and 4000 wave
pushes, 2000 / 2000 readout triggers out); the core was paused for 44538 and
328182 core cycles and resumed each time.

The register-transfer logic pauses the core correctly whenever bit 11 of
TPROC_CFG is 0 (the library never sets it), in the rev-21 sources as well as
current ones. So the hardware loss matches a queue that does not pause the core,
but the cause of the missing pause was not reproduced in simulation. Candidates
not checked: timing of the combinational path from 37 full flags to the enable
of the whole core, or a board bitstream that differs from the sources (read
`soc['tprocs'][0]['revision']` on the board). The docstring for TPROC_CFG[11]
had the polarity backwards (1 means do not pause); `tfifo_full` is part of
`some_fifo_full`.

Change: the pause now comes from a registered almost-full flag (`FIFO_GUARD`
free entries, default 8, at least 5 to cover the pushes in flight), which also
takes the long combinational path out; sticky lost-push flags per queue type
are in register 9 and the library raises after each round when one is set.

Next program shifted: the accumulated buffer's write address is reset by the
library (`config_avg` stops the capture FSM and loads the address; `enable_buf`
starts it), not by the tProc. `prepare_round` armed the buffers before resetting
the tProc, and a stopped tProc keeps its trigger outputs and queued entries. A
program whose trigger-clear was dropped leaves the readout trigger high; the
re-armed buffer then captures one window at address 0 at once, and every later
measurement lands one address late. `slab/sim/avg_rearm/` shows it with
`avg.sv`: arm-then-reset gives 6 writes for 5 triggers, reset-then-arm gives 5.
`prepare_round` now resets the tProc first. This is inferred from the sources
and that simulation; it was not seen on hardware. The streamer also reads
`shots x reads_per_shot` entries per shot counted by the tProc, so in a run that
loses triggers it reads past the buffer's write pointer and returns old data;
the new error stops that run instead.

## 2026-11-24: bare `reset_phases()` at the top of the body (branch `lab/phrst-grid`)

- From user feedback: the common case is one call at the start of `_body`.
  `reset_phases()` now defaults to every declared generator that supports a
  reset and every declared tProc-configured readout; channels that can't be
  reset are skipped unless named. `ros` takes a list; a readout's reset is a
  copy of its only readout config with phrst set (`<config>_phrst`), or of
  the one named in the dict form.
- Firmware (read, not simulated): in `ctrl_dyn_ro_v1.sv` and `ctrl_sg_v6.sv`
  a reset zeroes a time counter `cnt_n`, and each config's phase is
  `freq * cnt_n + phase`. So configs sent later without phrst keep the reset.
- `AveragerProgramV2(align=None)` is now the default: pads the initial and
  end-of-shot delays only on firmware with a period and only if the shot or
  a subroutine has a phase reset. The reference programs for "period present,
  no resets" (`slab/tests/data/phrst_grid_golden_period.json`) were compiled
  with the library at `3684d545`, before any of this work; the existing
  no-period reference files regenerated from it identical.
- Kept the round-up of the reference time after `reset_phases()` to the next
  tick: without it a plain loop of a reset and on-grid delays drifts off the
  grid (seen in a test), and `round_up_to_sync_tick()` would stop giving
  legal times after a reset. Cost: at most one period per reset.
- 48 off-board tests pass. Not run on a board.

## 2026-11-24: helpers for phase resets on legal ticks (branch `lab/phrst-grid`)

- `reset_phases(gens=[...], ros={ch: config}, t=None)`: resets the named
  generators (built-in "phrst" waveform) and readouts (a readout config with
  `phrst=1`; a bare reset would also retune the readout) on one legal tick.
  With `t=None` that is the first tick at which the named channels are free,
  according to the library's timestamps; an explicit `t` is rounded up. The
  reference time then moves past the resets, rounded up to the grid. Without
  a period: issued at `t` and the reference moves past the resets.
- `AveragerProgramV2(..., align=True)`: initial delay and end-of-shot delay
  chosen so the loops start and every shot ends on the grid. A swept
  end-of-shot delay becomes its max value. No effect without a period.
- `delay(..., align=True)` now lengthens the delay so the reference time
  after it is on the grid (before: the delay was rounded to a multiple of the
  period, which is the same when the reference was already on the grid).
- `phase_reset_times()`: what the checker sees, also on firmware without a
  period. `TimeGrid` now always runs; without a period it only records and
  never raises, and the reference programs still compile identically.
- Usage note: `notes/phase-reset-usage.md`. The examples in it were compiled
  off-board; not run on a board.

## 2026-11-24: library schedules phase resets on legal ticks (branch `lab/phrst-grid`)

- The tProc v2 driver reads `TIME_SYNC_PERIOD` into
  `tprocs[0]['time_sync_period']`, 0 when the firmware lacks it.
- With a period above 1 the v2 compiler (`TimeGrid` in `asm_v2.py`) follows
  the reference time through the macros, modulo the period, and refuses a
  phase reset (generator pulse or readout configuration) that is not at a
  multiple of the period from time zero. The error gives the time in cycles
  and us and the nearest legal times. Nothing is moved.
- Loops: a loop that runs more than once and holds a reset must move the
  reference time by a multiple of the period per iteration. Swept delays and
  swept reset times must have start and step on the grid. `resync()`, raw
  TIME instructions other than `inc_ref` with a literal, and subroutines,
  labels and jumps (unless every change of the reference time in the program
  is a multiple of the period) make the time unknown, and a later reset is
  refused.
- Not checked: time changes made from the PC (`time_update`, `time_usr`),
  waveforms edited at run time (`write_wmem` setting the reset bit), raw
  `WPORT_WR` instructions, and periodic-mode pulses keeping a generator busy.
- Helpers: `time_sync_period_us()`, `round_up_to_sync_tick(t)`,
  `delay(..., align=True)` and `delay_auto(..., align=True)`.
- `AveragerProgramV2` with its default delays (1 us initial delay) is not on
  the grid; per-shot resets need `initial_delay=round_up_to_sync_tick(...)`
  and the final delay done with `align=True`. A reset sent once before the
  loops needs nothing else.
- Off-board tests: `slab/tests/test_phrst_grid.py`, 29 passing, on the saved
  testbench config. The reference programs for "no period, no change" were
  compiled with the library on `main` before the change. Not run on a board.

## 2026-11-25: lab ZCU216 build meets timing in Vivado 2024.1

Setup slack 0.000 ns, hold 0.000 ns, no failing endpoints, no routing errors
("All user specified timing constraints are met"). Sources: commit 91387476.
Not loaded on a board.

What it took, starting from the default run's -0.075 ns:

| Tried | Worst setup slack |
|---|---|
| Strategies Performance_Explore, ExplorePostRoutePhysOpt, ExtraTimingOpt | -0.33, -0.33, -0.10 |
| Post-route phys_opt on the default run | -0.074 |
| DONT_TOUCH on the FIFO reset registers | -0.565 |
| Four overlapping pblocks, one per converter-tile group | -0.753 |
| place_design directives: AltSpreadLogic low/medium/high, ExtraNetDelay low/high, ExtraPostPlacementOpt, WLDrivenBlockPlacement | -0.07 to -0.27 |
| place_design -directive EarlyBlockPlacement, AggressiveExplore phys_opt and route | -0.018 |
| ... then place_design -post_place_opt, route_design, phys_opt_design twice | 0.000 |

- The failing paths were never one slow piece of logic: about 900 endpoints
  across 174 kinds of path, all short by 0.05-0.075 ns, 85-95% routing delay.
- The naive floorplan pulled the tProc apart (it talks to every generator);
  its 430 MHz and core clocks then failed by 0.6-0.75 ns.
- `place_design -post_place_opt` unroutes what it moves: judge timing only
  after the following `route_design`.
- Margin is zero. Any change to the design will need the same treatment, and
  the result should be the reference for incremental implementation.
- The stock design under the same strategies reached -0.033 ns (not polished).

## 2026-11-24: first firmware builds in Vivado 2024.1

Both builds: default implementation strategy, about 3 hours each, bitstream
written, setup timing missed slightly, hold timing met.

| Design | Worst setup slack | Failing endpoints | Block RAM |
|---|---|---|---|
| Stock `qick_tprocv2_216_standard` (plus the PFB type rename) | -0.100 ns (599.04 MHz generator clock) | 568 | 81% |
| `slab_tprocv2_216` | -0.075 ns (generator and 430.08 MHz tProc clocks) | 903 | 88% |

- The failing paths in the lab build are in the full-speed generators
  (`axis_signal_gen_v6`), the `axis_cdcsync` crossings and the tProc. None are
  in the weighted buffers or the new weight-loading path.
- Whether upstream's 2023.1 build of the stock design meets timing is not
  known: the shipped bitstream comes with no timing report.
- The library's `trace_dma` finds `axi_dma_wgt` / `axis_switch_wgt` port n for
  each of the ten buffers in the lab build's `.hwh`, and reads
  `TIME_SYNC_PERIOD` = 28 and `N_WGT` = 13. Checked off-board with a stand-in
  for `pynq`; not loaded on a board.
- A first attempt hung for two hours: a run left in the "running" state by a
  failed build makes `launch_runs` start nothing. `reset_run` on every run
  that is not complete before launching.
- Next: other implementation strategies to close timing.

## 2026-11-24: readout phase against frequency (referral from the measurement project)

- Read `ctrl_sg_v6.sv`, `ctrl_dyn_ro_v1.sv`, `axis_cdcsync_v1` and the stock
  ZCU216 tProc v2 block design, and analysed stored labdev runs 306 and 314.
- Findings, evidence and proposed tests are in
  [notes/readout-phase.md](notes/readout-phase.md).
- Simulated the reset path with the real HDL in Vivado 2024.1's simulator
  (`slab/sim/reset_path/`). It reproduces the 28 and 7 offsets exactly and
  puts the reset-path part of the residual at about 15 ns of 151 ns.
- Not done: any measurement on hardware.

## 2026-11-24: phase reset made deterministic (design and first firmware change)

- Tried and dropped: a block that holds reset words until the next legal
  tick. It makes the phase repeatable but delays the reset-carrying pulse by
  0 to 65 ns, differently on each run. Dave prefers hardware that does
  nothing automatically, with software scheduling resets on legal ticks.
- Done: `TIME_SYNC_PERIOD` option in `qproc_ctrl` so time zero always falls
  on the same slot of the 28-cycle clock pattern; simulated in
  `slab/sim/time_sync/` (1 slot with the option, 28 without, 200 starts).
- Options considered for keeping clocks integer-related instead (slower
  tProc, or lower DAC and ADC rates through `dac_sample_rates` /
  `adc_sample_rates`) were set aside: they cost tProc resolution or DAC
  frequency reach. Details in `notes/readout-phase.md`.
- Vivado: the lab machine has 2024.1 only (licence cap). The stock ZCU216
  tProc v2 project creates and validates there with the 2023.1 version check
  bypassed. One block fails to synthesise (`axis_pfb_readout_v4`: its FFT
  code declares `BOOLEAN_VECTOR`, which clashes with VHDL-2008); renaming the
  type fixes that block. Full build result pending.

## 2026-11-24: fork brought up to date

- The fork (`SchusterLab/qick`) was last pushed in August 2024 and its `main`
  was 2227 commits behind upstream and 3 ahead (lab commits from January 2022).
- Merged upstream `main` at `b2abda7b` (version 0.2.450) into `main`. The tree
  was taken from upstream as is; the three old lab commits are obsolete (see
  `CHANGES.md`). No history was rewritten.
- Branch model, install instructions and the sync script are in `README.md`.
- Off-board check: `pip install -e .` in a fresh Python 3.12 venv works and
  `import qick` succeeds without `pynq` (measured here).

### Found while setting up

- `firmware/testbench/qick_testbench/soccfg.json` is stale. It was written by
  library 0.2.367, and `print(QickConfig(path))` with 0.2.450 raises
  `KeyError: 'dac_power'` in `QickConfig.description()` (measured here, after
  the expected version-mismatch warning). Not yet checked whether the
  testbench itself still runs with it.
- The repository has no tests that run without a board. The only CI test is
  `test_zcu111.yml`, which runs the demo notebooks on a self-hosted ZCU111.

### Candidate first projects (not started)

- An off-board test suite: build and compile programs against saved
  configurations for each board and compare with known-good output. This would
  let changes be checked on any machine and in ordinary CI.
- Refresh or regenerate the stale testbench configuration above.
