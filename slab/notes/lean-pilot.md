# Pilot: Lean model of the tProc v2 dispatcher queue

Question: would verification-guided development (the AWS Cedar method: a
small Lean model of the rules, one pure step function, properties as
propositions, random search with `plausible`, counterexamples kept as
`decide`-checked examples, proofs for the fixed design) have found the
dispatcher queue overflow we already know about
(NOTEBOOK 2026-11-25, branch `lab/tproc-overflow`)? This was a known-answer
test, to decide whether to use the method for the next sequencer.

Code: `slab/verify/tproc-queue/` (Lean 4.36.0, plausible v4.36.0).

    cd slab/verify/tproc-queue
    lake build            # model, proofs, kept counterexamples (about 45 s)
    lake exe search       # counted random search (about 10 s)
    lake env lean Shrink.lean   # plausible's own search and shrinking
    lake env lean Check.lean    # axioms of the theorems
    sim/run.sh /home/slab/tmp-lean-stale   # xsim check of finding 3 below

## Results

1. **Known bug: partly.** The model of upstream's pause logic (core
   enable from the combinational full flag) is *proved* lossless for every
   program (`today_no_loss`), which agrees with the 2026-11-25 simulation
   (600/600 with the pause on). The loss the board showed is therefore not
   in the logic the model copies; the model cannot find it, just as the
   simulation could not. What the search does find is the loss
   when TPROC_CFG[11] = 1 (do not pause), which is what the simulation showed
   with `0x800`. When the bit is drawn at random it finds it in
   every search, median 25 draws, shrunk to 9 cycles at depth 8. It
   finds nothing at the real depth (511 entries) with plausible's default
   sizes, and needs about 1100 draws with lists up to 2000 long.
2. **Lab fix: proved**, for all programs, all depths of at least 8 and
   every `FIFO_GUARD` (`designXpm_no_loss`): no push is lost while the
   pause is on. A lost push always leaves the sticky flag set until the next
   core reset, with or without the pause (`flag_sound`). No entry leaves
   before its time (`no_early`). The general theorem `no_loss` needs only
   `thr + lag ≤ cap`, and one past that bound it fails (kept examples).
3. **Guard bound tighter than stated.** With XPM (as synthesised) the
   pause reflects the count two cycles back, `prog_full` fires at
   `2^AW - G - 2` RAM words (fwft adjustment), and capacity is `2^AW - 1`.
   So G ≥ 1 suffices. On the behavioural FIFO (lag 1, threshold
   `2^AW - G`) G ≥ 2 suffices. The minimum of 5 in the RTL
   (qproc_dispatcher.sv:100) is XPM's legal range for `PROG_FULL_THRESH`
   (`PF_THRESH_MAX = depth - 5`, xpm_fifo.sv:202), not the pushes in
   flight, which are 2. The dispatcher comment and the 11-25 notebook
   ("at least 5 to cover the pushes in flight") overstate it. With
   G = 8, at most 504 of the 511 RAM words are ever used.
4. **New failure path: a stale push across a core reset.** The push
   register `c_fifo_*_push_r` and its entry are cleared only by `c_rst_ni`
   (qproc_dispatcher.sv:188-205), not by `core_rst`. If the host stops and
   restarts the core while a push is held (the core paused on a nearly full
   queue, or stopped right after issuing a push), the old program's entry is
   pushed in the first enabled cycle of the new program, into its freshly
   flushed queue, with the old absolute time stamp. Search found it
   unprompted in every search, median 10 draws, shrunk to 3 cycles. It
   affects upstream and the lab fix alike. **Confirmed in xsim on the real
   sources** (`sim/run.sh`, N = 500 at 1 us, stopped at 30 us while paused):
   the readout-trigger push held at the stop, time 120844, entered port 10's
   queue in cycle 1 of the new run at time 48. The new program's readout
   triggers then sat behind it: 0 readout-trigger edges in the first 20 us,
   against 29 pin edges. Neither the earlier debugging nor the simulation
   tests covered stop-while-paused. The likely trigger is an aborted
   acquisition (interrupt, timeout) followed by the next program: its
   readout triggers are delayed, or a spurious trigger or pulse comes first.
   A program that ended normally sits in its end loop with nothing held. Fix
   (not made here): clear the three `push_r` registers on `core_rst`.

## The model

`TprocQueue/Model.lean`: one queue, one `step` per core clock cycle. Each
rule cites the RTL line it copies. `Cfg` holds capacity, pause threshold,
pause lag, TPROC_CFG[11], and whether the flag exists. `today` is upstream
(threshold = capacity, lag 0, no flag). `designXpm`/`designSim` are the lab
fix, computed from `FIFO_GUARD` as the RTL does.

Assumptions that carry the risk:
- **Lag 2 / lag 1.** Taken from reading xpm_fifo.sv (2024.1:
  `diff_pntr_pf_q`, then `prog_full_i`) and `some_fifo_afull_r`. Not
  measured in simulation. If XPM's `prog_full` were one cycle slower,
  the XPM bound would become G ≥ 2. G = 8 still covers it.
- **The core is an arbitrary producer of at most one push per cycle per
  queue.** True of the RTL (one `port_we`, one address). It means the model
  allows programs the assembler would never emit; counterexamples were
  checked to be realisable (the stale push in xsim with a real program).
- **Write-side count with pops visible at once.** The real read pointer
  reaches the write side 2 cycles late and pops are at most 1 per 3 t_clk.
  Both only make the write-side count larger or pops fewer. The proofs use
  only "the count rises by at most 1 per cycle", so they hold either way.
  Pop timing is not modelled faithfully, so nothing here is about
  dispatch times beyond "not before its time".
- **One queue.** All queues pause the core together, so other queues can
  only add pause cycles.
- **Reset is one cycle** with the core disabled, the queue empty and time 0.
  The wait states and the `all_fifo_full` handshake are not modelled.
- Time counts c_clk cycles, not t_clk ticks.
- Not modelled: the combinational path's timing, the bitstream on the
  board, the AXI side, the data path.

## How the vector replay would be done here

Not built. The machine has Vivado 2024.1 xsim through
`/opt/xilinx/vivado-shell`, used by `slab/sim/fifo_overflow/` and by
`sim/run.sh` here. No Verilator, Yosys, SymbiYosys or cocotb is installed,
and the QickEmu emulator mentioned in upstream commit messages is not in this
tree.

- Export: a Lean `#eval` (or `lake exe`) writes each kept counterexample, and
  a few thousand random runs per configuration, as JSON lines. Each vector is
  the per-cycle inputs (`port_we`, port address and type, entry time,
  `core_rst`, TPROC_CFG[11]) plus the model's per-cycle expectations: push
  accepted, push lost, pause, flag, queue length, and the order of
  dispatched entries.
- Replay: an xsim bench that drives `qproc_dispatcher` and `qproc_ctrl`
  directly, without the core, with `c_clk`/`t_clk` as in
  `fifo_overflow/tb.sv` and FIFO_DEPTH 3 or 4 so that short vectors reach
  full. It reads the vectors with `$fscanf`, compares accept, loss, flag and
  dispatch order exactly, and compares pause cycles and dispatch times within
  the stated lags. A mismatch is either a model bug or an RTL bug, and the
  lag assumptions above are exactly what this would check first.
- Cost: about a day, mostly the bench and the clock-domain tolerances.

## Assessment

What it bought on this known-answer test:
- It did not find the board bug. That bug is not in the logic the
  model copies, and no model of the logic can find it. The model did make
  this sharp: a proof that the stock pause logic loses nothing.
- It found a real bug that nobody had looked for (finding 4), and
  pinned down the guard bound (finding 3). Both came from having to write
  down every register's reset and enable. I noticed the retained push
  register while writing the model; the search then found its consequence
  without being pointed at it.
- The proofs are short (about 150 lines) because the property is a simple
  invariant once the model has the right state.

Limits:
- The model is only as good as my reading of the RTL. Both latencies were
  read, not measured, and a model written from the RTL shares the reader's
  blind spots.
- Random search is small-scope: it worked at depth 8 to 16 and not at 512.
  The model has to be parametric in sizes for search to help.
- plausible did not shrink a list quantified after a `Bool` (0 shrinks). A
  fixed configuration per search works better.

Against the alternatives, for a new sequencer:
- **SymbiYosys** (not installed) checks the RTL itself, so there is no model
  gap. It would find finding 4 by bounded model checking at small depth.
  But the XPM FIFO is a vendor macro: it would run on the behavioural FIFO,
  which has different latency, and the two clock domains need care. It
  proves nothing until RTL exists, and proofs for all depths need induction
  hints.
- **Simulation tests** (xsim benches in `slab/sim/`) are the only check
  of the real XPM timing and of programs from the real assembler. They test
  the scenarios someone thought of.
- **Lean** is worth it at design time: write the sequencer's queue, pause,
  reset and time rules as the spec before the RTL, search them, prove the
  invariants parametrically (depth, guard, latency), and later replay its
  vectors against the RTL. It does not replace RTL formal checks or
  simulation; it adds a spec that is precise enough to search and prove.

## Effort

About 2 hours of agent time:
- 40 % reading the RTL and XPM source for the latencies;
- 20 % model and search;
- 15 % proofs (three build iterations);
- 15 % the xsim check of finding 4;
- the rest write-up.

My estimate for a person: half a day to a day if fluent in Lean, two to
three days if not.
