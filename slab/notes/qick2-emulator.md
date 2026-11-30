# QICK II fast emulator

Branch `lab/qick2-emulator` (from `lab/qick2-player`, with `lab/qick2-bias` merged).
Package `qick.qick2.emu`; scripts in `slab/sim/qick2_emulator/`; tests
`slab/tests/test_qick2_emulator.py` and `slab/tests/test_qick2_timing.py`.

The lab head's requirement: "a fast emulator capable of simulating the processor
faithfully and efficiently". Faithful here means: the same records, flags and first fault
as the reference emulator (`qick.qick2.player_emu`), which is replayed record for record
against the Lean model and the RTL. Every shortcut below is exact, and every one is
checked by differential tests on every record.

## What it does

```python
from qick.qick2.emu import System
s = System(seed=1)
s.tone("q", tables)                 # player_emu.Tables, e.g. from player_drv.compile_pulses
s.readout("r", ro_tables)           # readout stand-in: its pulses are capture windows
s.measure_with(model)               # model(window, ctx) -> bit or (I, Q, bit)
s.send(0, "q", Cmd.start(0)); s.send(0, "r", Cmd.start(0))
res = s.run(n_cycles)               # keep=False: drop records as it goes (long feedback runs)
res["q"].flags, res["q"].first, res["q"].pulses(), res["q"].samples(env, t0, t1)
res.measurements                    # windows with I, Q, bit, in window order
res.windows, res.bits, res.I        # the same as arrays

s.measure_with(model_with_measure_all)        # no feedback: every window at once
s.measure_with(model_with_measure_round)      # feedback, batched:
shots = s.run_shots(100_000, cycles_per_shot) # one model call per round over all shots
```

`slab/sim/qick2_emulator/example.py` shows all of it: a program built with the driver,
its flags, an overlapping program and its first fault, the samples of a chirped pulse,
1000 shots of active reset against a toy qubit, a 10^5-window sweep measured at once,
and 10^4 batched feedback shots.

* **Event level (default).** Every pulse start with all 18 fields of `player_emu.Ev`
  (start cycle, scheduled cycle, sample offset, block, address, pulse, frequency, phase,
  gain, envelope, duration, ramp rates, ramp-end report, frame, phase offset, absolute
  sample, previous end), every block boundary, command start, lookup decision, underrun,
  out-of-order entry, FIFO gap, late slot write; the four flags and the first fault;
  slot and frame state. N tone players, readout stand-ins, the result bus and the bias
  stand-in share one time base (player cycles from the common reset).
* **Sample level (on request).** `ChannelResult.samples(env, t0, t1)` returns int16 DAC
  samples, bit-exact to the generator candidate's model (`gen_model.py` on
  `lab/qick2-generator`, build options SR and RAMPS; carrier as
  `numerics.cand_rtl_carrier`), vectorised with numpy. Output select, DC offset and hold
  are arguments (the player does not carry them); `latency=` shifts by the generator's
  pipeline latency (`qick2_timing.json`).
* **Measurement hook.** A callable or object gets each window (`Window`: channel, number,
  start cycle and sample, duration, last cycle, result-bus bit, frequency, phase, pulse)
  and `ctx` (`ctx.rng`, a numpy Generator seeded from `System(seed)`; `ctx.pulses(name,
  t0, t1)`, the pulses a channel started so far, as a structured array). The bit is on
  the result bus from `last + latency`. `BitStream(bits)` supplies fixed bits; with the C
  core it is applied inside the C loop. Runs are deterministic given the seed (tested).
* **Vectorised measurement, no feedback.** A model with `measure_all(W, ctx)` gets every
  window of the run as one structured array (`emu.system.window_dtype`): channel index,
  window number, last cycle, result-bus bit, valid-from cycle, the 18 fields of the
  window's pulse record (start, sample start, length, frequency, phase, gain, pulse,
  block, address, ...) and `slots`, the slot snapshot the window was resolved with. It
  returns bits or (I, Q, bits) arrays. Loop indices: a slot stepped by 1 at loop level
  l (and not written) is that level's loop counter, so a readout with index slots
  (`ro.step(l, l, 1)`) gives every window its sweep coordinates (tested, also across
  closed-form chunks, where the slots follow in closed form too). `ctx.random(size)` and
  `ctx.normal(size)` draw from the run's counter-based stream. The windows are in the
  order the per-window path measures them (last cycle, start, channel, number).
* **Batched feedback shots.** `System.run_shots(nshots, until, batch=1024)` runs
  independent shots of the whole system (each from reset, same tables and inputs), up
  to `batch` at once in C. A *round* advances every running shot to its next window
  (lockstep within the shot, exactly as `run`); the model's `measure_round(W, ctx)`
  gets one row per such shot (`shot` and `round` fields added) and returns arrays; each
  bit goes back to its shot at `last + latency`. `ctx.pulses(name)` gives the records of
  every shot since its previous window (with a `shot` field), `ctx.pulse_counts(name)`
  how often each row's shot started each pulse since then (counted in C).
  **Seeding rule:** shot k of `System(seed=S)` draws only from its own stream, the
  stream of `System(seed=(S, k))`: `ctx.random(where)` / `ctx.normal(where)` give one
  number per row from a counter-based stream (draw i of shot k is a fixed hash, the
  splitmix64 finaliser, of (S, k, i): vectorised, no generator objects), and
  `ctx.rng_of(k)` is `numpy.random.default_rng((S, k))`, the `ctx.rng` of that one-shot
  run. So shot k's windows, bits, I/Q, flags, first fault and pulse count equal those of
  `System(seed=(S, k)).run(until)` with the equivalent per-window model, whatever the
  batch size or shot count (tested). Records are not kept (flags, first faults, counts
  and every window are). Without the C core each shot runs through `run` (same results).
* **Readout stand-in.** A player whose pulses are windows; the result bit's bus index is
  `bit_of(window)` (default: the pulse's `env` field); the latency is fixed
  (`readout_standin.result_latency_cycles` = 24, an estimate from the readout design
  draft). The interface the readout block on `lab/qick2-readout` should fill: a window
  record in; (I, Q, bit) out at a fixed latency.
* **Bias stand-in.** `System.bias(...)` runs `qick.qick2.bias_emu` (the bias player's
  reference model, already event driven) on its own clock and maps its updates onto the
  player time base by the clock ratio.
* **Conductor stand-in.** Commands and result-bus writes at fixed cycles
  (`System.send`, `System.bits`). The conductor itself is not emulated (see Limits).

## Design

Three layers, each exact.

1. **Event-driven engine** (`engine_py.py`, and the same in C, `_core.c`). The phases of
   the reference (inputs, boundary, command, decision, emission, dispatch) in the same
   order, on the same state. After each cycle, `next_event()` computes the first later
   cycle at which any phase can act, assuming no input arrives first: a boundary
   (`D - kE`, the dq limit, the decision and `lmin` conditions), a pending command, a
   decision (`D - dlead`), an emission (descriptor available, FIFO not full), a
   dispatch (head arrived and due), a dropped missing-pulse token, a gap (horizon delay
   line), a held timed slot write. Each condition is monotone in time while nothing
   acts, so its first true cycle is computed in closed form. The cycles in between change
   only the horizon delay line and the list of finished iterations, which `skip_to()`
   updates. Idle costs nothing: a 1 s wait is one step.
2. **Closed-form loops** (`macro.py`). The state splits into control (block, iteration,
   every pending time, descriptors, FIFO tokens, horizon line, decision, counters) and
   data (slot values and snapshots, frames). Data reaches control only through slots
   used as a duration or time offset and through result-bus bits. At each block boundary
   the control state, with every time taken relative to the clock, is compared with
   earlier boundaries. If two boundaries c0 < c1 have the same key, the iteration index
   and loop counters advance by fixed amounts, every snapshot advances by Delta = sum
   step x d_l with Delta = 0 for control slots, no input came in between, nothing is
   pending, every bus write is older than c0, and the busy end and last start are the
   same relative to the clock, then each later period repeats this one shifted by P =
   c1 - c0 (proof: induction on the period; the phases are functions of the state, and
   the state at c0 + mP is the state at c0 shifted by mP and mDelta). The number of
   periods M is bounded by the end of the run, the next input, the iteration count of
   the running block (`(reps - 2 - it1) // d_it`, because phase D reads the iteration
   index one cycle after the closing boundary) and every advancing loop's count. A
   `Chunk` holds the period's records and the closed forms: times + mP (+ mP x spc for
   sample times), slot fields + m Delta mod 2^sw then each field's reduction, frames by
   the running sum of increments (closed form when every increment is affine in m, else
   a vectorised cumulative sum). Arithmetic is numpy uint64, exact modulo powers of two
   up to 2^64; wider configurations are not accelerated. Chunks are expanded only over a
   requested window.
3. **System** (`system.py`). Without feedback (no lookup in any table, or no readout),
   each engine runs on its own with closed-form loops and the measurement model is
   called afterwards, window by window in (last cycle, start, channel, number) order.
   With feedback, every engine is advanced to each event in time order (lockstep); a
   window's result is computed when its last cycle is reached and delivered to every
   engine's bus at `last + latency`. The lockstep loop runs in C (`sys_run`) and returns
   to Python once per window, or never with a `BitStream`. Closed-form loops are off in
   lockstep (results are inputs). Batched shots (`bat_*` in `_core.c`) hold one such
   lockstep system per shot; engines are reset from a never-run prototype between
   batches (buffers kept), and a round is one C call that brings every shot to its next
   window and returns the rows, one call that delivers the bits.
4. **Window slots.** Readout engines keep the slot snapshot of every pulse start (C and
   Python); closed-form chunks give theirs as template + m Delta, the same rule as their
   slot-sourced fields. Kept in order with the records, so `pulse_slots()` lines up with
   `pulses()`.

The C core is a straight transcription of the Python engine (same state, same names),
with the FIFO as a ring buffer and slot snapshots inline. The macro layer works on both
(the C state is exported and imported at boundaries).

## Implementation choice and installation

* **C through ctypes, compiled on first use; pure Python always there.** The core is one
  C99 file (`qick_lib/qick/qick2/emu/_core.c`, shipped as package data). On first use
  it is compiled with `cc`/`gcc`/`clang`, or the setuptools compiler (MSVC on Windows),
  into a per-user cache (`$QICK_EMU_CACHE`, else `~/.cache/qick-emu`, or
  `%LOCALAPPDATA%\qick-emu`), named by a hash of the source and platform. If that fails,
  or the configuration needs more than 64-bit arithmetic, the pure-Python engine is used
  (identical records). `backend.available()` says which; `QICK_EMU_BACKEND=py|c` forces.
* Why: no build step at install (`pip install` of the pure-Python wheel works on Linux,
  macOS and Windows; checked here with a wheel built from this branch, in a fresh venv,
  with and without a compiler on PATH); no binary wheels to maintain; C rather than
  numba/Cython because the engine is branchy scalar code over small state (numba's JIT
  start-up and its dependency weigh more than a 900-line C file), and the reference
  structure maps one to one, which keeps the differential argument simple. A Rust or C
  extension module would be a little faster per call but needs a build toolchain at
  install or per-platform wheels.
* Only numpy is required.

## Timing description

`qick_lib/qick/qick2/qick2_timing.json`, read by `qick.qick2.timing`:

* player build parameters (spc, widths, slots, frames, levels, lw, chirp), leads (kE 16,
  pipe 12, FIFO 32, dq 4, dlead 24, cnotice 24, lmin 6), table widths (TW, PAW, ...),
  RTL parameter names; derived minimum block lengths;
* integration offsets (T_OFF 20, issue delay 4, P_OUT 15);
* generator latencies (from `gen_model.LATENCY`, `lab/qick2-generator`);
* the readout stand-in's result latency (24 cycles, estimate);
* the bias player's grid (`bias_emu.Cfg` defaults).

`timing.player_cfg()` gives the `player_emu.Cfg`; `timing.widths()` the driver's
`Widths`; `slab/sim/qick2_emulator/gen_timing.py` writes `qick2_timing_pkg.sv` (an SV
package with every parameter). `slab/tests/test_qick2_timing.py` checks the RTL defaults
of `qick2_player.sv` (parameters and localparams), `player_emu.Cfg()`,
`player_drv.default_cfg()` and `WIDTHS`, `bias_emu.Cfg()`, the generated package and the
emulator's readout latency against the file. All agree today.

What the other branches would change to use it (not done here; their files are theirs):

* `lab/qick2-player`: `qick2_player.sv` and `qick2_player_axi.sv` import
  `qick2_timing_pkg` for the defaults of KE, D_LEAD, CNOTICE, FIFO, LW and the
  localparams PIPE, L_MIN, DQ (today literals); `player_drv.default_cfg()` and `WIDTHS`
  return `timing.player_cfg()` / `timing.widths()`; `player_emu.Cfg`'s defaults may stay
  (the test pins them). The Lean model's `Cfg` defaults are generic (spc 4, pw 16, ...),
  and `export` takes the build as arguments; nothing to change there.
* `lab/qick2-generator`: `gen_model.LATENCY` and `LAT_VS_V6` read the `generator`
  section (or the test compares them).
* `lab/qick2-readout`: write the result latency it designs into `readout_standin` (and
  rename the section when the stand-in is replaced by the block's model).
* `lab/qick2-bias`: `bias_emu.Cfg` defaults from the `bias` section.

## Differential tests

`slab/sim/qick2_emulator/diff.py` and `slab/tests/test_qick2_emulator.py`. Backends:
py, py+macro, c, c+macro; each must give the reference's records, flags and first
fault, record for record.

| set | programs | result |
|---|---|---|
| Lean model's generator, `lake exe player export`, seeds 101..120 x 5000 (also checks the reference against the model) | 100,000 | 0 differing (measured) |
| random long programs (`randprog`, loops to 60 reps, counted loops to 40, waits to 2000 cycles, runs 500..20,000 cycles), seeds 1000..5999, clean and fault-injecting | 10,000 (103 M cycles, 10.7 M records, 5.7 M starts) | 0 differing (measured) |
| Lean traces replayed through the RTL (`data/qick2_player_traces.json.gz`) | 300 | 0 differing |
| worked examples replayed through the RTL (`slab/sim/qick2_player/examples.py`) | 36 | 0 differing |
| after the last change to the C state sampling (c+macro, py+macro): random long seeds 7000..7399, Lean seed 300 x 5000 | 800 + 5000 | 0 differing (measured) |
| random short and long (quick test subset) | 420 | 0 differing |
| vectorised path: `measure_all` against the per-window path, all four backends and the reference (every window field, bits, I, `Measurement` objects); index slots equal the loop indices with closed forms on | sweeps | 0 differing |
| batched shots: random feedback systems (tone and readout from `randprog` long programs, a third of the block links turned into lookups, random readout latency), 12 shots each, `run_shots` in C with batches of 64, 5 and 1 and the per-shot fallback, against `System(seed=(S, k)).run` per shot on the C and Python engines: windows, bits, I, flags, first faults, pulse counts (`diff.py shots 200 100`) | 200 systems x 12 shots, 874,425 windows, each checked 6 ways | 0 differing (989 s) |
| batched RB shots against one-shot runs (`programs.RoundToyQubit` and its per-window twin) and a faulting batch (late command, stale lookup) | 25 + 6 shots | 0 differing |
| directed: every fault record kind (late pulse, overlap, late boundary/command, slot late, queued, short, gap, order, late decision, stale, underrun block/target/entry/pulse) | | all occur, 0 differing |

The RTL agrees with the Lean model on the traces and examples (player branch), so the
fast emulator agrees with the RTL on them. One shortcut bug was found by the long random
set while building (the closed-form bound on the iteration index was one too large:
phase D reads the index in the cycle after the closing boundary); fixed, and the case is
in the long set. The batched-shots test found a second bug, in the one-shot C lockstep
path: it numbered windows in measurement order where the Python lockstep path numbers
them in creation order (they differ when a later window ends first); the C side now
numbers them at creation. And a third: the lockstep loops (feedback runs) stopped
measuring at `until`, so a window started before `until` but ending at or after it was
measured by a run without feedback and not by a feedback run; both lockstep loops now
measure every window started before `until` (its bit arrives after the run). Rule for
all paths: every window that starts before `until` is measured.

pytest: quick subset by default (about a minute); `-m long` or `QICK_EMU_LONG=1` runs the
100,000 Lean programs and the 10,000 long random ones.

## Speeds

Measured with `bench.py` on the build machine while it was heavily loaded (load average
126 to 184 on 64 cores during the run, one core, niced): wall times are pessimistic, and
between runs they vary by up to 2x (fast backends) and 7x (reference). The table is one
run, after the last change to the code. Reference rates are for short programs (its cost
per cycle does not depend on the length); every fast run was checked identical to the
reference on the short program. The reference's full-size times are its measured rate
times the full length (estimated); everything else is measured. Real time at 599.04 MHz.

Programs (`slab/sim/qick2_emulator/programs.py`):

* **dense**: a 16-pulse block, one pulse every clock, repeated; 10^7 cycles, 10^7 pulses.
* **rb_reset**: RB-like with active reset in one long program: per shot, a measurement
  window, a lookup on its result bit (pi pulse and measure again while 1), 100 random
  gates on consecutive clocks, final measurement; toy qubit in Python, called per window;
  10^5 shots = 44.4 M cycles, about 10^7 pulses, 2.4 x 10^5 measurements.
  **rb_bits**: the same with a fixed bit stream (measured inside the C loop).
  **rb_shots**: 10^5 independent shots of the same shot program through `run_shots`
  (batches of 1024, `RoundToyQubit`, one call per round): 23.5 M cycles of shot time,
  1.0 x 10^7 pulses, 2.1 x 10^5 windows.
* **sweep2d**: gain (slot 0, level 0) x frequency (slot 1, level 1) x 100 averages, a
  pulse and a readout window per 1000-cycle repetition, index slots on the readout;
  10^6 repetitions = 10^9 cycles, 2 x 10^6 pulses, 10^6 windows measured per window in
  Python. **sweep_all**: the same measured by `measure_all` (`SweepModel`, arrays).
* **ramsey2d**: two pulses, the second's time offset stepped (a control slot, so no
  closed form across repetitions), x frequency x averages; 10^9 cycles, 2 x 10^6 pulses.
* **idle**: 10 pulses each followed by a 1 s wait; 6 x 10^9 cycles.

| program | reference rate (cyc/s) | reference, full size | py | py+macro | c | c+macro |
|---|---|---|---|---|---|---|
| dense 10^7 cyc | 56,000 | 3 min (est.) | 83,000 cyc/s (12 s for 10^6) | < 0.01 s | 3.3 s (3.0 M pulses/s) | < 0.01 s |
| rb_reset 10^5 shots | 38,000 | 20 min (est.) | 104,000 cyc/s (8.5 s for 2000 shots) | same (no closed form in feedback) | 24.1 s (0.42 M pulses/s) | 23.6 s |
| rb_bits 10^5 shots | 71,000 | 10 min (est.) | 99,000 cyc/s | same | 19.5 s (0.53 M pulses/s) | 16.1 s |
| rb_shots 10^5 shots | 28,000 | 14 min (est.) | 50,000 cyc/s (9.4 s for 2000 shots, shot by shot) | | **14.4 s (0.71 M pulses/s)** | |
| sweep2d 10^6 windows | 77,000 | 3.6 h (est.) | 140 s | 44 s | 31 s | 39 s |
| sweep_all 10^6 windows | 129,000 | 2.2 h (est.) | 92 s | 19 s | 5.7 s | **5.0 s** |
| ramsey2d 10^6 reps | 220,000 | 76 min (est.) | 71 s | 4.9 s | 1.7 s | 2.0 s |
| idle 10 x 1 s | 278,000 | 6 h (est.) | < 1 ms | < 1 ms | < 1 ms | < 1 ms |

Ratio to real time (simulated time / wall time), fastest backend: dense x8 (closed
form; x0.005 cycle by cycle in C), rb x0.0027 (batched shots) to x0.0046, sweep2d x0.34
with `measure_all` (x0.05 per window), ramsey2d x1.0, idle x5 x 10^4 (growing with the
wait: idle costs one step per wait). The reference runs at x0.00005 to x0.0005.

Where the time goes (cProfile and timers around the C calls):

* Batched feedback shots: 10^4 RB shots take about 1.2 s at this load, of which the C
  rounds (engines, about 1 us per pulse in lockstep) are about 1.0 s, resets 0.1 s and the
  model's calls (13 rounds, arrays of up to 1024 rows) under 0.2 s. The Python callback no
  longer dominates: 10^5 shots run at about the speed of the bit-stream run (no callback
  at all) and faster than the per-window path (24 s; the per-window model calls cost it 5 to 8 s).
  What is left is the C engine's per-pulse cost; closed forms cannot apply in feedback.
  Before the counter-based streams and engine reuse, the same batch spent 0.6 s per 10^4
  shots creating numpy generators and 0.5 s creating engines; both are gone.
* `measure_all`: for 10^6 windows, the C engine 1.9 s, assembling the window array
  (records to columns, slot snapshots, ordering) about 2 s, the model 0.3 s. The
  per-window path spends about 25 us per window in Python (the `Window` and
  `Measurement` objects and the call).
* c+macro on short loops: closed forms of a few hundred records cost more than the C
  engine running them; after 16 chunks averaging under 2000 records each, the macro layer
  samples the C state only every 4096 boundaries (exactness does not depend on the
  sampling). On sweep2d this took c+macro from 17.6 s to 4.7 s (measured outside the
  bench at load 120).
* ramsey2d: the closed form cannot apply across repetitions (the stepped slot is a time
  offset); the event-driven C engine alone gives about real time.

## Limits

* **No analog effects.** Samples are the generator's digital outputs; no DAC, filter,
  mixer, line or qubit physics beyond what a measurement model supplies.
* **Readout and bias are stand-ins.** The readout is a player plus a fixed latency and a
  user model for (I, Q, bit); the bias is its reference model on a clock ratio.
* **The conductor is not emulated.** Commands and bus writes are given at fixed cycles.
  An RV32IM instruction-set simulator would plug into the lockstep loop as one more
  engine with `next_event()` = the cycle of its next instruction (or of the event it
  waits for) and `step()` = execute up to its next memory-mapped access; its writes
  become timed inputs of the players (they already take `startAt`/`slotAt` with a
  stated time), its reads of the result bus are answered from the delivered bits. The
  speed cost: a C ISS runs some 50 to 200 million instructions per second (estimate,
  from published simple interpreters); a conductor at a few hundred MHz that busy-polls
  would then run at about 1/2 to 1/5 of real time and dominate. Modelling its waits
  (a blocking read of a result bit, or a wait-until-time register) as events keeps the
  cost proportional to instructions actually executed between waits, which for
  shot-by-shot feedback is tens to hundreds per shot: negligible next to the players.
  In pure Python an ISS runs about 1 to 3 million instructions per second (estimate);
  usable for tests, not for long runs.
* Configurations wider than 64 bits (pw + rf > 63 etc.) run on the pure-Python engine,
  without closed-form loops.
* In feedback runs loops are not taken in closed form (the next result may change the
  path); cost is per pulse there.
* Batched shots are independent runs from reset (a shot's time base starts at 0); a
  program whose shots share state (frames, slots, time) runs as one program through
  `run` instead (per window, or with a bit stream).
* `keep=False` keeps flags, the first fault, counts and measurements; the model sees
  pulses since the previous measurement interval only.

## Checkable properties

* Identical records, flags, first fault to the reference (and the Lean model) on any
  program: `diff.py random|lean`.
* Determinism given the seed; C and Python lockstep identical; `keep=False` identical to
  `keep=True` for the measurements.
* Samples equal `gen_model.expected` (SR, RAMPS) and a sample-by-sample evaluation of
  the `Ev` formulas.
* Timing description equal to every consumer's defaults.
* Idle cost: a run's work is proportional to events, not cycles (bench `idle`).
* `measure_all` gives the per-window path's windows and results; batched shots give
  each shot what its one-shot run gives (`diff.py shots`).
