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
Vivado 2024.1, xczu49dr: see the table below. This is an estimate, not the
design build.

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
