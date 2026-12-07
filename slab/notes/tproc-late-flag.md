# tProc v2: late-dispatch flag (model first)

Requirement (Dave): any pulse that is not delivered at its scheduled time
must raise a flag. Timing should be deterministic except for explicit
feedback, and even then the timing should be deterministic.

Branch `lab/tproc-late-flag`, from `origin/lab/lean-pilot`. The Lean model
from the pilot is in `slab/verify/tproc-queue/`. `origin/lab/box-firmware`
was not merged: it changes no tProc source.

## What "on time" means

An entry with time stamp T is on time when the dispatcher decides to pop it
on the comparator that was registered from `time_abs_r = T + 1`. That is the
first cycle in which `time_abs_r > T` when the counter counts once per cycle.
The port output then changes in the cycle in which `time_abs = T + L`.

**L = 4 t_clk for trigger, data and wave ports alike.** It was derived from
the RTL as one register each for `time_abs_r`, the comparator and the port
output, plus the pop cycle. It was confirmed in xsim: entries at T = 10, 12,
14 and 40 change their port output at time_abs 14, 16, 18 and 44.

Two further numbers came out of the same runs:
- **Lead.** An entry whose `port_we` is presented in t_clk cycle k is on time
  only if T ≥ k + 10. The first core-clock register, the XPM write and the
  CDC read side take 12 t_clk to the FIFO output.
- **Pop rate.** A port pops at most once per 3 t_clk.

## Ways an entry is late

These were found by random search on the upstream rules (`lake exe
latesearch search`, plausible). Each is shrunk and kept as a `decide`-checked
example in `TprocQueue/LateBreak.lean`, and each is checked on the lab rules
with the flag set.

| # | Mechanism | Draws (median) | Shrunk |
|---|---|---|---|
| 1 | Pushed less than 10 t_clk before its time | 6 | 1 push, T = its port_we cycle |
| 2 | Two entries on one port closer than 3 t_clk | 12 | 2 consecutive pushes, T 10 and 12 |
| 3 | Queued behind a later-timed entry (FIFO is push order) | (hand-built, same search) | T 20 then 12 |
| 4 | Core paused (here by another queue): its pushes come later than the program's timing assumed | 16 | 1 push, 1 pause cycle |
| 5 | Time stopped (`time_en` low) when the entry is due | 35 | stop in t_clk 12-13 |
| 6 | Time jumped over T+1 (time update) | 32 | +2 at the start |
| 7 | Wave port held off by `m_axis_tready` when due | 35 | tready low in t_clk 12-13 |
| 8 | Core restart: the stale push (pilot finding) enters the next program | 16 | reset after the first push |
| 9 | **Double dispatch** (upstream trigger and data ports) | — | time_en falls 1 cycle after a pop |

The search ran in two passes:
- Any program: mechanisms 1-3 come first.
- A clean program (entries 10 ahead, in time order, at least 4 apart): the
  search finds nothing in steady time, then exactly one environment feature
  is switched on per search.

Two mechanisms are not covered by the flag:
- **8, the stale push.** The old entry's time stamp is usually ahead of the
  restarted clock, so it leaves "on time" in the new frame and the flag does
  not see it. In xsim the stale run read REG9 = 0x009 within 20 us. The fix is
  still to clear `push_r` on core reset (not done here).
- **9, double dispatch.** This is a new upstream bug: the trigger/data FIFO
  read enable is `time_en_r`. A pop followed by `time_en` low leaves the
  entry at the head, and it is popped again when time runs. Reproduced in
  xsim: a data port gave two tvalid pulses for one entry. The lab change ties
  that read enable to 1, which is safe because a pop already requires
  `time_en_r`; wave ports were already safe. With the fix there is one
  dispatch and no flag.

## RTL change

All of it is in `firmware/ip/qick_processor/`:
- **Comparator.** One shared register `time_abs_m1_r <= time_abs_i - 1`, beside
  the existing `time_abs_r`. Per port, one registered equality
  `eq_r <= (time_abs_m1_r == head time)`, computed from the same head and the
  same stage as the existing `>` comparator.
- **Flag rule.** `late = pop & ~eq_r`.
- **Sticky flags** in t_clk: one per queue type, plus the first late
  dispatch {valid, type, port}. They are cleared by `core_rst`, brought into
  t_clk through two registers.
- **Read enable.** The trigger and data FIFO read enable is tied to 1 (the
  double-dispatch fix above).
- **Parameter.** `LATE_FLAG` (default 1) on `qproc_dispatcher`,
  `qick_processor` and `axis_qick_processor`, in the IP GUI and
  component.xml. coreRevision is now 30.
- **AXI register 9.** Bits 13:11 hold the late flags {wave, data, trigger}.
  Bits 23:16 hold the first late dispatch: bit 23 valid, bits 22:21 the type
  (0 trigger, 1 data, 2 wave), bits 20:16 the port. Bits 10:8 (lost-push
  flags) and 3:0 (= 9) are unchanged.
- **Size.** 69 changed lines in the dispatcher and 15 in qick_processor.sv,
  out of 218 changed lines in total including the library and tests.
- **Library must accept.** Revision 30 in `ASM_REVISIONS`. The `LATE_FLAG`
  parameter in the tProc description turns on `late_flags`. Register 9
  bits 13:11 and 23:16 are new.

Why an equality rather than reusing the `>` comparator or a narrow
comparison:
- **"`>` was already true when the entry reached the head" is wrong in both
  directions.** An entry that reaches the head exactly at T+1 is on time but
  would be flagged. A forward time jump makes `>` rise late without having
  been true before, so it would be missed.
- **A k-bit equality misses lateness by a multiple of 2^k.**
- **The full 48-bit equality is cheap.** Against a registered `time_abs - 1`
  it needs no adder per port: an XOR/AND tree of about 16 LUT6s plus 3, two or
  three levels deep. It is registered at the same stage as the existing
  comparator and adds no logic to the pop path; the flag logic sits behind the
  pop.
- **It is exact**, and the proof below depends on that.

Out-of-context place and route of `qproc_dispatcher` alone (stock ZCU216
sizes: 20 trigger, 1 data and 16 wave ports, depth 512), 449 MHz t_clk,
Vivado 2024.1, xczu49dr. This is an estimate, not the design build:

| | WNS at 449 MHz | CLB LUTs | CLB registers |
|---|---|---|---|
| upstream dispatcher | +0.253 ns | 6610 | 8794 |
| with `LATE_FLAG` = 1 | +0.237 ns | 8207 (+1597, about 43 per port) | 8897 (+103) |

The worst path is the same in both: `time_en_r` fanning out to the wave FIFO
RAM enables, three LUT levels. It is not a late-flag path, so the flag adds
no new critical path. The LUT cost is about twice the 19 per port estimated
from the equality alone; I have not broken it down.

## What is proved (Lean, no sorry, no native_decide)

In `TprocQueue/LateProofs.lean`, for every input sequence: any arrivals, any
`time_en`, time steps and jumps, tready and core resets.
- **`flag_iff`, which is (a) and (b).** On the lab rules the sticky flag is
  set exactly when some entry dispatched since the last reset was not on
  time. Every late dispatch sets it by the cycle of the dispatch, and it is
  never set when every dispatch was on time.
- **`no_dup`.** With the lab read enable, and on wave ports in any case,
  dispatches equal FIFO advances: no entry is dispatched twice.
- **`composite_c`, which is (c).** In the core front end plus dispatcher, for
  every program and environment:
  - every accepted entry is in flight, in the FIFO or has left it;
  - nothing leaves without a dispatch;
  - every dispatch is on time or the late flag is set;
  - a push that was not accepted sets the lost-push flag.

  Together with the pilot's `designXpm_no_loss`, nothing is lost while the
  pause is on.
- **Not proved.** That every queued entry is eventually dispatched (a
  liveness statement; it needs time to run and tready to come back).

What the proofs rest on:
- **The fwft FIFO.** `empty` low and `data_o` valid in the same cycle;
  `data_o` = 0 when empty; it advances only on `rd_en` when not empty.
- **The gating `~(pop_r | pop_r2)` and `~empty_r`.** Because of it, the head
  that is popped is the head the comparators were computed from. This is the
  core of the proof, and it is why the flag can reuse the comparator stage.
- **Not used by the proofs.** The latencies (L, lead, CDC) enter only the
  vector replay, which checks them.

## xsim

Bench `sim/tb_disp.sv`: the dispatcher alone, with c_clk = t_clk / 2 aligned
and port_we driven from vectors. Run it with `sim/run_disp.sh`; check it with
`sim/compare.py`.

- **Replay.** `lake exe latesearch vectors 400 11 DIR` produced 400 random
  runs:
  - half clean, half with stops, jumps and tready gaps;
  - 120-200 cycles each, on trigger, data and wave ports;
  - 4718 pops in all.

  The model's pop cycles and time_abs, and its late flag, **agree cycle for
  cycle with xsim in 400 of 400 runs**: 202 with a late dispatch, 198 all on
  time, and the first-late record names the right type and port in every
  late run. One cycle offset was calibrated beforehand: the 12 t_clk from
  port_we to the FIFO output, from one calibration run. An earlier batch of
  300 runs (almost all late) also agreed fully.
- **Kept cases** (`lake exe latesearch kept DIR`). Late push, pop rate and
  queue order, on all three port types, plus time stop, time jump and tready
  gave the flag on the right type. The on-time program left it clear on all
  three. 15 of 15 agree with the model.
- **Double dispatch.** With `UPSTREAM_RDEN=1` the entry is dispatched again at
  cycle 48 (flag set); with the lab sources, once.
- **Whole processor** (`slab/sim/fifo_overflow`, real program, N = 100 and
  N = 300). REG9 = 0x009: nothing late, nothing lost. The stale-push bench
  (pause, stop, restart) also reads 0x009 within 20 us, as the model
  predicts for mechanism 8.

## Library

`soc.check_tproc_queues()` (per round in `acquire`, `acquire_decimated` and
`run_rounds`) now raises on a late flag as well as on a lost push. The error
names the queue types and the first late port. It is off unless the
firmware has `LATE_FLAG` = 1 (`tprocs[0]['late_flags']`), so revision 29
lab firmware and stock firmware are unchanged. The assembler accepts
revision 30. Tests are in `slab/tests/test_queue_flags.py`.

## Testing a program off-board for late dispatch

### What emulation exists

- **QickEmu (upstream).** A Verilator build of the firmware (tProc v2,
  signal generators, readouts, PFB) with DAC/ADC models in digital loopback.
  - **Where.** It is not in `main` or `upstream/main`: it lives on the
    unmerged upstream branch `fusesoc-hog` (`emulator/`,
    `emulator/software/qick_emu.py`, harness in `firmware/rtl_lib/emulator/`).
  - **How a user runs a program.**
    - `soc = QickEmu('emulator/config/qick_emu_config.json')`, then
      `prog.acquire(soc)` or `prog.acquire_decimated(soc)`.
    - `qick_asm` detects the emulator and takes a separate path
      (`_run_emu_acquire`).
    - `QickEmu` records the AXI-Lite writes, writes pmem/dmem/wmem/sgmem files
      and runs `make verilate` plus the testbench (`run_verilator_tb`).
    - The results come back from the DAC/IQ CSV files.
  - **What it emulates.** The tProc is the same logic as the upstream
    sources, but a port: `firmware/rtl_lib/utils/qproc_dispatcher.sv` is a
    refactor with the same comparator and pop rules. Upstream's
    double-dispatch read enable (`time_en_r & pop_r`) is ported unchanged. It
    has no `FIFO_GUARD` and no lab flags.
  - **What it cannot do.** The late flag cannot come out of it, not even
    after a port of the RTL:
    - `AxiRecorder.read` records no data and `QickEmu.reg_read` is a no-op;
      the emulator does not model AXI read data at all.
    - The emulator acquire path never calls `finish_round()`, so
      `check_tproc_queues()` is not reached.
    - QickEmu has no `check_tproc_queues()` method.
  - **To make it observable:**
    - put the lab dispatcher and register-9 changes into the fusesoc copy;
    - have the harness read register 9 after the run and write it to a
      file;
    - give `QickEmu` a `check_tproc_queues()` that decodes that file with
      `qick.helpers`, and call it from `_run_emu_acquire`.

    That is a port onto an unmerged upstream branch; I did not do it.
- **No Python-level tProc emulation exists.** `qick_lib` only assembles; I
  found no instruction-level simulator of tProc v2 in the library, the
  notebooks or the lab notes.
- **The lab xsim bench of the whole qick_processor** (`slab/sim/fifo_overflow`)
  runs the real lab RTL. Programs are compiled by the library
  (`make_prog.py`, an `AveragerProgramV2`), and the bench reads register 9
  through the AXI slave after the run. The flag therefore comes out exactly
  as on the board, with no extra work. It is identical to the RTL by
  construction, apart from XPM simulation models and an always-ready
  tready.
  - **Cost.** About 1 min compile, then about 16 s per program (86 us
    simulated).
  - **Late monitor.** With `XVLOG_DEFS="-d LATE_MON"` it also prints the
    first late pops: port, entry time, `time_abs_r`.

### Demonstration (real asm_v2 programs, xsim of the lab RTL)

Each program is `ManyReadouts` (a readout config, a pulse, a readout and pin
trigger, then `delay(spacing)`), run as a tProc loop of 300 or unrolled.
Programs that the library would flag show the same message as on the board
(`tproc_late_message`).

| Program | REG9 | Library verdict |
|---|---|---|
| loop of 300, spacing 0.2 us | 0x00000009 | clean |
| unrolled 100, spacing 1 us | 0x00000009 | clean |
| loop of 300, spacing 0.1 us | 0x008a2809 | late: trigger, wave; first trigger port 10 |
| loop of 300, spacing 0.01 us | 0x00802809 | late: trigger, wave; first trigger port 0 |
| unrolled 200, spacing 0.003 us | 0x00c02809 | late: trigger, wave; first wave port 0 |

The 0.1 us loop is the case Dave described: a loop body that takes longer
than its period.
- The body is 10 instructions and takes about 24.5 core cycles, which is
  49 t_clk against a 43 t_clk period.
- The 1 us initial delay is used up after about 69 iterations. The first
  late pop is trigger port 10, entry time 3401, seen at `time_abs_r` 3406;
  after that the lag grows.
- Nothing was lost (no queue filled), so only the late flag catches it.

### A fast check without RTL (not built)

The dispatcher side is already modelled and checked against the RTL. What is
missing is the cycle at which the core pushes each entry: an
instruction-timing model of the core.
- **The core is an in-order pipeline**, nominally one instruction per c_clk.
  It is stalled by `qcore_ctrl_hazard` for:
  - register hazards;
  - jumps (a two-cycle flush);
  - wmem, port, status and random-number reads;
  - waits on time or on external flags, and the dispatcher pause.

  All of these except the waits and the pause are a fixed function of the
  instruction stream.
- **Cost.** A per-instruction cycle table plus the hazard rules is about 330
  lines of RTL to transcribe. Feeding its push times into the Lean dispatch
  rules (`Late.lean`, already replayed against the RTL) is perhaps two to
  four days of work.
- **The data-dependent parts are explicit inputs.** Feedback reads and waits
  for external flags would be supplied, as the environment is in the
  dispatcher model.
- **Validation is the same vector replay one level up.**
  - Generate random asm_v2 programs: straight-line, loops, waits, wmem
    reads.
  - Log every `port_we` (c_clk cycle, port, time) in the whole-processor
    bench.
  - Compare it with the model's predicted push cycles, then compare the
    final flags.
- **Whether it is worth it.** With the real-RTL bench at about 16 s per
  program, a model pays off only for many programs or long ones (sweeps, CI
  over every user program), or as a static bound inside the compiler.

## Library rules (2026-12-06)

Found on a board: a readout configuration at t = 0 sets the flag (rule 1: the program had just started).
Found in xsim (`slab/verify/tproc-queue/sim/run_disp.sh` with a three-word vector): the words of one
multi-word pulse (flat-top: ramp, plateau, ramp) carry the same time stamp, the port pops them 3 t_clk
apart, and the second and third set the wave flag. Their dispatch was never wrong; the stamps were.

The library (`asm_v2.py`) now:
- On firmware with `late_flags`, stamps word k of a pulse or readout configuration t + 3k. The pops
  happen at the same cycles as before (checked in xsim: stamps 40, 40, 40 and 40, 43, 46 pop at 43, 46,
  49), and no flag is set. Upstream firmware keeps upstream's equal stamps.
- Warns at compile time, for every timed entry whose time is known (first loop iteration only), when it
  is pushed less than `LATE_LEAD` = 10 t_clk before its time, or less than `PORT_GAP` = 3 t_clk after the last
  word of the previous entry on its port. Both are certainly late (for entries before the first wait, the
  push time comes from the program start: 61 t_clk to the first timed instruction, measured in
  `slab/sim/t0_reset/`; until 2026-12-07 the rule there was "at least 10 t_clk after time zero", which missed
  entries 10-70 t_clk after time zero); rules 4-7 depend on run time and stay
  with the flag. Note that all dynamic readouts are configured through one wave port.
- `reset_phases()` on several readouts that share a port issues them one period (or 3 t_clk without a
  period) apart, instead of at one time, which made all but the first late.


## Entries after a wait, and at the top of a loop (2026-12-06)

A board run raised the late flag with `acquire()` over many shots and never with one shot per run, for a
program whose only port-4 entry is a readout config at t=0 of the body. The cause is the 10-clock lead in
every shot after the first, not the 3-clock spacing.

`AveragerProgramV2` ends each shot with `wait_auto(final_wait)` and `delay_auto(final_delay)`. The WAIT holds
the core until the end of the last readout window. The next shot's t=0 lies `final_delay - final_wait` after
that, and the core needs time to get there after the wait releases: the TIME, the counter increment, the loop
test and jump, then the push.

xsim of the whole `qick_processor` (`slab/sim/loop_lead/`, ZCU216 clocks t_clk 430.08 MHz and c_clk at half
that, a 1 us readout window, entry at t=0) gave these results:

| final_delay | push lead, shot 1 | push lead, shots 2+ (t_clk) | dispatch, shots 2+ |
|---|---|---|---|
| 0 | 363 | -41, -37, -38 | 43-47 t_clk (100-110 ns) late |
| 0.05 us | 363 | -20, -13, -17 | 26-30 t_clk late |
| 0.1 us | 363 | 2, 7, 13 | 4 t_clk late in shot 2, then on time |
| 1 us | 363 | 389-397 | on time |
| 0 (entry at 0.5 us) | 578 | 174-178 | on time |

On time means the port puts the entry out 4 t_clk after its stamp. An entry pushed L < 6 t_clk ahead leaves
about 6 - L late.

Upstream's tProc (`upstream/main`) dispatches identically, with no flag. Any program with an entry near t=0
of a loop body and a short `final_delay` therefore gets that entry up to about 0.1 us late today, in every
shot after the first. The pulses later in the shot keep their times because the reference time does not move.

Measured core cost after a release (c_clk; at 215 MHz one c_clk = 2 t_clk):
- about 8.5 to reach the next instruction;
- 1 per instruction (`wait()` and then 0, 3 or 8 register writes: pushed 17, 23 or 33 t_clk after the release);
- a loop close whose jump is taken (back to the top) about 10 in all;
- a close that falls through to an outer loop about 4.

With two inner loops, the wrap of each level is pushed 39-41, 48-53 and 62-63 t_clk after the entry's time.

The library follows this at compile time (`TimeGrid`, constants `WAIT_RELEASE_CCLK = 10`, `LOOP_JUMP_CCLK =
10`, `LOOP_EXIT_CCLK = 4`, rounded up). After a wait with a known time, every entry gets the estimate `lead =
t_entry - t_release - (f_time/f_core) x (10 + core clocks of the macros in between)`.

At the close of a loop that contains a wait, each entry at the top of the body (before its first wait) is
checked as it will be in the next iteration. The check counts the rest of the body, the jump, and the
macros before the entry. Lead below LATE_LEAD gives the compile-time warning with the estimated lateness and
the extra time needed.

The model is within 3 t_clk of xsim on the cases above, always on the late side. The fix for users is a
`final_delay` of at least about 0.15 us on this clock plan, or the first entry later in the shot.

### Warning by default, error on request

The compile-time finding stays a warning: the library never moves an instruction or raises `final_delay` to
avoid a late dispatch, because that would change the program without the user writing it.
- To make it an error, set `STRICT_DISPATCH = True` on the program class, or `qick.asm_v2.STRICT_DISPATCH =
  True` for every program. The program then does not compile, and the message gives the extra time each
  late entry needs.
- Strict and non-strict builds of a program that is on time are identical.
- `prog.lab_settings()['dispatch']` lists the computation for every program, late or not:
  - `final_delay`;
  - every lead the check computed, and its margin over `LATE_LEAD`;
  - the predicted lateness `late_est`, about 6 - lead t_clk;
  - the smallest margin at the top of a loop.
- `prog.describe()` and `print(prog)` show the same as text.
