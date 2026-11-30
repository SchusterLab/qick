# QICK II tone player: rules model and emulator (proposal section 8, step 1)

Status: 2026-11-29, sixth version (expander and dispatcher, rule 19), with timed slot
writes (rule 20) and a third ramp end (rule 12). Model, proofs,
random search and emulator; the RTL replays it record for record (`qick2-player-rtl.md`).
Implements `qick2-proposal.md` draft 2 sections 2 and 2a for ONE tone player, the
player's view of the result bus, and its flags.

| What | Where |
|---|---|
| Lean 4 model (cycle by cycle) | `slab/verify/qick2-player/QickPlayer/Model.lean` |
| Intended schedule, written without the cycle machine (for the search) | `QickPlayer/Spec.lean` |
| Proofs | `QickPlayer/Proofs.lean` |
| Kernel-checked small examples, one per fault kind | `QickPlayer/Break.lean` |
| Random search and trace export | `QickPlayer/Gen.lean`, `Main.lean` (`lake exe player search N`, `lake exe player export N SEED FILE`) |
| Python emulator with a table builder | `qick_lib/qick/qick2/player_emu.py` |
| Replay of model traces and worked examples | `slab/tests/test_qick2_player.py`, `slab/tests/data/qick2_player_traces.json` |

Lean 4.36.0 (the pilot's toolchain), no dependencies: `cd slab/verify/qick2-player && lake build`
checks every proof and example (about 10 s on this machine once built). Random search
uses the toolchain's own generator, not Plausible.

## The machine

Time is counted in clock cycles t from reset; a clock has SPC DAC samples; a start's
absolute sample index is t_abs = t * SPC + sub.

**Sixth version (2026-11-29): an expander and a dispatcher** (the coordinator's
direction, recorded for the lab head, who can overrule it; rule 19). The player is two
stages. The **expander** runs `kE` cycles ahead of time: its sequencer enters the
iteration whose scheduled start is B at cycle B - kE (never earlier; later is late),
takes the slot snapshot, steps the counters, decides lookups and hands each iteration
with entries to its emitter, which turns the entries into fully resolved records
(start time S = B + dt + time offset, every field from the snapshot), one per cycle,
without looking at the time. The **dispatcher** keeps the records in a FIFO and starts
the head when S has come; frames, the start phase and overlap are its business. One
cycle, in this order:

0. **Inputs** of the cycle: result-bus writes (valid from t), slot-base writes, frame
   writes, start commands (queued with their time T and the cycle their block word is
   read, t + cnotice - kE).
A. **Boundary.** If t + kE >= base + len of the current iteration (for a lookup, also
   dlead - kE cycles after its decision; for a fixed or loop next, lmin cycles after the
   iteration was entered; no boundary or command start in cycle t - 1, rule 18; fewer
   than dq iterations outstanding at the emitter, as seen two cycles late): the next
   iteration, or the block's next (stop, fixed, the looked-up target, counted loop),
   scheduled at base + len. A *bound* record; late iff t + kE != base + len.
B. **Command.** If idle and a command is queued, its block word has been read and
   t + kE >= T: start its block at T (a *cmd* record, late iff t + kE != T). Every
   queued command due now (T = t + kE) and not started is a *queued* record (late).
D. **Decision.** In the last iteration of a block whose next is a lookup, at
   t = base + len - dlead (or at once, late, if that is past): read the result bits valid
   by t (written in [entered, t]); stale if any is not.
C. **Emit.** The oldest iteration handed over at least 2 cycles ago with entries left
   emits its next entry, if fewer than `fifo` records are outstanding: missing entry or
   pulse (underrun, the record is dropped when it reaches the FIFO); a start not after
   the previous record's, or at or after its iteration's end, is an *order* record
   (late, flagged at emission, ahead of time).
P. **Dispatch.** The FIFO head (records reach it `pipe` cycles after emission) starts at
   t if S <= t (late if S < t). With no record there, if the expander's horizon from
   `pipe` cycles earlier (the earliest start it could still emit) is at or before t: a
   *gap* record (late, the underrun of the dispatcher).

At most one block is entered per cycle (in A or in B). Nothing in A, B, D or C compares
an entry's time with the clock; the clock enters only through t + kE >= end, which the
RTL keeps as a count of cycles.

The generator is abstracted to one record per start (`Ev`): cycle, scheduled cycle,
sub-clock offset, block, schedule address, pulse index, resolved frequency, start phase,
gain, envelope address, duration, frequency rate, gain rate, ramp-end frame phase, frame
value used, pulse phase, t_abs, and where the previous pulses end. Sample n of a pulse
(n = 0 at its start), with R = 2^rf and tri(n) = n(n-1)/2:

    phase(n) = floor(((phase0 R + f R n + frate tri(n)) mod 2^(pw+rf)) / R)
    freq(n)  = floor(((f R + frate n) mod 2^(pw+rf)) / R)
    gain(n)  = floor((g R + grate n) / R)
    phase0   = (f * t_abs + frame + pulse phase) mod 2^pw

## Rules chosen (where the proposal leaves them open; each can be overruled)

1. **Scheduled times, not actual ones, carry forward.** The next iteration or block starts
   at base + len even if the block ran late; a command's block starts at the command's
   time. Lateness never becomes drift: it shows up as late flags on what follows.
2. **Late means started after its time.** An entry never starts early (proved). Entries
   in one block must have strictly increasing times (one read per clock); the second of
   two entries due in the same cycle is late.
3. **A block's end** is taken when all its entries have been read and t >= base + len.
   If the last start is at or after base + len, or len = 0, the end is late. The fault is
   flagged when it is *due*, not when it resolves: at the first cycle t >= base + len at
   which entries remain (an *overrun* record, once per iteration), and again when the end
   is finally taken. A block with no entries is a wait.
4. **Start commands** queue (unbounded in the model) and start when the player is idle.
   A command that cannot start in its own cycle (player busy, or another command first)
   is flagged late in that cycle (a *queued* record), and again when it starts. A start
   resets every loop counter. Commands are the only way to start from idle.
5. **Lookup timing and validity (decision lead).** A lookup is decided `dlead` cycles
   (a build parameter, `Cfg.dlead`; 7 in the RTL, see rule 17) before the scheduled end D = base + len
   of the block's last iteration, at t = D - dlead, or at once (and late) if the last
   iteration starts after that. A bit is valid if its latest write is valid from a cycle
   in [went, t], went the cycle the iteration was entered (its scheduled start base when
   it is on time), i.e. the result was produced during the block that waits for it and
   by the decision time; otherwise the bit reads as 0 and stale is set at
   the decision time (a *decide* record: block, D, t, valid). The target is entered at D,
   and not before t + dlead (the time the RTL needs to fetch it), so an on-time lookup
   costs no gap and fixed links are unchanged. (Changed 2026-11-29 from "decided when
   the end is taken", which needed the whole target fetch in one cycle; see
   `qick2-player-rtl.md`.) This needs no clearing of shared bus bits, so several players can
   branch on one result. Invalid bits read as 0 and set **stale**. Up to `lw` bits (the
   build's lookup width, `Cfg.lw`, 0 to 4; the RTL has 0, 2 or 4); bit j of the index is
   the j-th listed bit. A target table shorter than 2^k is an underrun. With lw = 0 there
   are no lookups: a block whose next is a lookup stops the chain. (The window was
   [base, t] until 2026-11-29; for a late iteration, which is already flagged, writes
   between base and went no longer count. The RTL keeps one "written since entered" bit
   per bus bit instead of a write time.)
6. **Overlap** is a build option (`overlapOK`). With it off, a start whose first sample is
   before the end of earlier pulses of the tone sets **overlap**; the pulse still plays.
7. **Underrun** is any read past the loaded depth: a block, a schedule entry, a pulse, a
   lookup target. A missing entry or pulse is skipped (the read takes the cycle); a missing
   block or target stops the player. Schedules are stored, not streamed (proposal 9:
   streaming is later; the flag is the same).
8. **Slots** hold base + sum over levels of acc(slot, level), mod 2^sw (unsigned; a rate
   or step that should be negative is written in two's complement). Bases are written by
   commands; steps are part of the tables. A block names at most one loop level; each
   repeat steps its counter (every slot adds its step for that level), and after the last
   repeat the counter is reset. A block's next may be a counted **loop** on a level (step
   and go to a body block, or reset and go to an exit). Level and slot indices are taken
   mod L and mod S. Slot values are taken (snapshot) when a block iteration starts; a
   write during an iteration takes effect at the next one.
9. **Slot uses.** Frequency, phase, gain, frame increment, duration, frequency and gain
   rate, and a start-time offset in whole cycles (no sub-clock part from a slot).
10. **Frames**: F registers, values mod 2^pw, index mod F. A frame write at cycle T applies
    before any pulse of cycle T. All of a pulse's frame updates (increment before or after,
    ramp end) are made when it starts, so a pulse starting on a later cycle sees them
    (this matters only for overlapping pulses).
11. **Ramps** are per sample (linear in frequency and gain), with rf fractional bits; the
    per-clock form is additions of constants (proved equal). The frequency rate is mod
    2^(pw+rf) (a down-chirp is two's complement); the gain rate is a signed (gw+rf)-bit
    word; gain is an unbounded integer in the model: saturation and the *clipped* flag
    belong to the generator and are not modelled.
12. **Ramp end.** `coherent`, **the default** (the lab head's rule, 2026-11-29: "the phase
    should be what the phase would have been if the starting frequency had been running
    the whole time, i.e. sin(w0 (t - t0))"): nothing moves; every later pulse is on
    f x t_abs + frame + phase as if the chirp had not happened, so a later pulse at the
    starting frequency w0 continues an uninterrupted w0 tone, sample for sample. The chirp
    itself starts at the coherent w0 phase and leads it by floor(frate tri(n) / R) n
    samples in. Proved: `coherent_keeps_frame`, `chirp_start_phase`; tested bit-exact in
    the emulator (`test_lab_head_phase_after_chirp`) and through the player RTL and the
    generator branch's core (`slab/sim/qick2_player/chirp_check.py`). The two settings
    below are explicit options; neither gives his behaviour for a later w0 pulse (its
    frame moves by q).
    `toFrame` (changed 2026-11-29 at the coordinator's request, recorded for the lab
    head): the frame moves so that a later pulse on it at the chirp's *final* frequency
    f1 = freq(dur) = f0 + dF, dF = floor((frate dur mod 2^(pw+rf)) / R), continues the
    chirp's phase: q = floor((frate tri(dur) mod 2^(pw+rf)) / R) - dF (t_abs + dur),
    mod 2^pw, where t_abs is the chirp's start sample. Then a pulse at f1 starting at
    sample t_abs + dur has exactly the chirp's phase(dur), for any rf (tested at rf = 0
    and rf = 16, sub-clock starts, a down-chirp). Before, q was the first term alone and
    continuity was at the *starting* frequency. Cost: q now depends on the absolute start
    time (a frequency step at time T always needs a frame jump of -(f1 - f0) T), so the
    RTL forms two more products (frate dur, then dF (t_abs + dur)) in the datapath's
    existing 2 MP stages; no latency change.
    `toFrameStart` (added 2026-11-29, the coordinator's request): the old rule kept as a
    third choice, continuity at the *starting* frequency f0: q = floor((frate tri(dur)
    mod 2^(pw+rf)) / R) mod 2^pw. A pulse at f0 starting at t_abs + dur continues the
    chirp's phase (tested at rf = 16 with a sub-clock start). In the RTL the third mode
    gates the dF (t_abs + dur) product that toFrame already forms: estimated no DSP
    beyond the 21 of the two-way build (synthesis check in `qick2-player-rtl.md`); the pulse word's ramp-end
    field is 2 bits (0 coherent, 1 toFrame, 2 toFrameStart).
13. **Flags** are sticky from reset (no clear command in the model). The first fault is
    the first in cycle order; within a cycle boundary, command, read; within one pulse,
    late before overlap. It latches kind, cycle, block and schedule address (for entry
    faults).
14. **Within a cycle** several writes to one slot, frame or bus bit: the last wins.
15. **Duration** is one number of samples (envelope length x stretch + hold, abstracted).
    The sub-clock offset of an entry is taken mod SPC.
16. **Time-offset lead.** An entry whose time offset is a slot starts no earlier than
    `tlead` cycles (`Cfg.tlead`, 4 in the RTL) after its iteration was entered, even if
    its time S has come (it is then late, flagged). The RTL sums the iteration's slot
    snapshot in those cycles. Entries without a time-offset slot are not affected, so
    dense schedules and fixed links are unchanged. A swept start needs dt + offset >=
    tlead from the iteration's start (4 cycles, 6.7 ns at 599 MHz): in a Ramsey or echo
    sweep the delayed pulse follows a first pulse, so this holds unless the first pulse
    is shorter than that. (Added 2026-11-29.)
17. **Minimum block length and one-port tables** (a rule choice of the coordinator,
    2026-11-29, which the lab head can overrule). Every table has one registered read
    port, so the player fetches what it needs ahead: a fixed or loop successor is read
    as soon as the block is entered, and the link out of the last iteration is taken
    no earlier than `lmin` cycles (`Cfg.lmin`, 4 in the RTL) after that iteration was
    entered; a shorter block with such a link is late (flagged) in the model, and the
    table builder refuses it (the compiler merges short blocks). A lookup's target and
    block word are read only after the decision, sequentially, so the decision lead is
    7 cycles (11.7 ns at 599 MHz; 6 for the reads, 1 because a decision due in the
    cycle an iteration is entered is taken in the RTL one cycle later, from the bits of
    that cycle). Stop links and repeats are not affected.
    (Superseded in the RTL numbers by rule 18: lmin 6, dlead 8.)
18. **One boundary per two cycles, and the command notice** (a rule choice of the
    coordinator, 2026-11-29, for a control running at half the generator clock with two
    schedule entries per slow cycle; the lab head can overrule it). No block boundary
    and no command start in the cycle after another (`evOk`): so every block iteration
    is at least 2 cycles long (a 1-cycle iteration, or a start in the cycle after a
    chain's end, waits a cycle and is late; the table builder refuses blocks shorter
    than 2), and a pair of cycles has at most one event. A pulse may still start on
    any cycle, sustained. A start command carries its time T (`Cmd.startAt b T`) and
    must arrive at least `cnotice` cycles ahead (6, 10.0 ns): with less, a **short**
    record (a late fault) is made in its arrival cycle and it starts no earlier than
    arrival + cnotice; never a silent early or late start (`startCmd_rdy`,
    `short_at_arrival`). `Cmd.start b` is a command sent with enough notice for cycle
    t. Leads in fast cycles: dlead 8 (13.4 ns), tlead 6 (10.0 ns), lmin 6 (10.0 ns).
    Why the numbers: `qick2-player-rtl.md`, "Fifth version". (Added 2026-11-29.)

19. **Expander and dispatcher; every notice is "kE or K ahead"** (the coordinator's
    direction, 2026-11-29, recorded for the lab head, who can overrule it). Replaces the
    time-offset lead (rule 16, gone: offsets are summed in the expander's pipeline) and
    the overrun record (rule 3's "flag when due" is now the order record at emission,
    ahead of time, and the dispatcher's gap record at the due cycle). Numbers (the RTL's,
    599.04 MHz, 1.669 ns per cycle): entry lead kE = 16 (26.7 ns); pipeline 12; FIFO 32
    records; dq 4 iterations; lookahead K = dlead = 24 (40.1 ns): a result bit must be
    written by the block's end - 24; command notice cnotice = 24 (40.1 ns): a start
    command must arrive 24 cycles before its time, else a *short* record at arrival and
    its block word is read in cnotice - kE = 8 cycles, so it never starts early; a slot
    write is seen by the iterations entered after it, i.e. those that start 16 or more
    cycles later (an untimed write; a write meant for a given iteration is a timed
    write, rule 20, and is flagged if late). lmin 6
    (10.0 ns) for fixed and loop links. A lookup block must be at least dlead - kE = 8
    cycles long (the builder refuses shorter); with that, and the bits by the end - 24,
    the target starts at the block's end: **the minimum gap after a branch is 0**, as is
    the gap in a fixed chain (unlimited; searched, see (c)).
20. **Timed slot writes; a late one is flagged** (the coordinator's rule, 2026-11-29,
    asked for by the lab head's strictness; recorded for him, who can overrule it). The
    lateness left unflagged in rule 19 was a slot write that arrives after the entry of
    the iteration it was meant for and silently applies to the next pass. "Meant for" is
    made explicit: a write `slotAt s v T` carries a deadline T, the start of the first
    iteration that must see it (a conductor knows that time: it sent the start command
    with its time). It is held and applied at cycle T - kE (the entry of an iteration
    starting at T), after the cycle's untimed writes, so iterations entered before T - kE
    keep the old value and those from T - kE on see the new one. **Late**, a *slotLate*
    record (a late fault, sticky flag *slot late* in the RTL, first fault marked as a slot
    write), if it arrives after T - kE (inside the last kE cycles before T): it is then
    applied at arrival, so the iteration starting at T misses it and the following one has
    it; or if it arrives while an earlier timed write of the same slot is still held (one
    held write per slot: the new one replaces it, so the earlier value is lost, flagged).
    The untimed `slot s v` stays (no deadline, no lateness: seen by the iterations entered
    after it). The coordinator's first wording took the deadline as "the next iteration
    start of the block using that slot"; that definition has two problems, so the explicit
    deadline replaces it: (i) it flags a write sent early on purpose (for the iteration
    after next, sent during the next one's last kE cycles), and (ii) "the block using that
    slot" needs a per-block slot-use mask and still cannot tell which pass a write was
    for. With T the conductor states the pass; the check is one compare at arrival.
    Checkable: `slot_late_at_arrival` (proved: a timed write with T < arrival + kE puts a
    slotLate record, a late fault, in its arrival cycle), `applySlots_due` (proved: a held
    write is applied when T - kE comes); searched against the intended schedule
    (`Spec.lean`: a timed write takes effect at T - kE; a late one is a fault at its
    arrival).

## Table formats as modelled (widths are parameters)

| Table | Fields | Width parameter |
|---|---|---|
| Pulse | freq, phase, gain, frame increment, duration, frequency rate, gain rate: each an immediate or a slot index; envelope address; frame index; increment when (none / before / after); time-offset slot (optional); ramp end (coherent / toFrame) | freq, phase, frame: pw; rates: pw+rf (freq), gw+rf (gain, signed); slot index: log2 S; frame index: log2 F |
| Schedule entry | pulse index, dt (cycles from the iteration start), sub (samples) | pulse index: log2 depth; dt: time field; sub: log2 SPC |
| Block | first schedule address, entry count, length (cycles), repeats, loop level (optional), next: stop / fixed block / lookup (up to 4 bit indices, 2^k targets each a block or stop) / loop (level, count, body, exit) | address and count: schedule depth; block index: block depth |
| Slot steps | step(slot, level) | sw |

Search ranges: SPC 1-4, pw 3-8, rf 0-3, gw 4-10, sw 3-10, F 1-3, S 1-4, L 1-3 (small
widths so that every wrap is reached). Emulator defaults: SPC 16, pw 32, rf 16, gw 16, sw
32, F 2, S 4, L 3.

## A finding from the search: flag when due, not when resolved

The first version flagged a late block end, or a late start command, only when the end
was taken or the command started. The agreement search passed (no failures in 40000
draws) because a run whose fault never resolves within the horizon counts as "not
finished". A diagnostic that printed runs where the model's first fault differed from
the intended one showed a run with an intended fault and *no flag at all*: an entry with
a swept time offset far past its block's end, so the player waited for it for the whole
run, with every later block silently postponed. The same hole existed for a command
queued behind an endless chain: it would never start and never be flagged. Both now
raise late when due (rules 3 and 4), two kernel-checked examples pin it, the search
reports how soon the first flag follows the intended fault (at most a few cycles), and
the emulator test checks both. The general lesson for the RTL: every deadline needs a
comparator that fires at the deadline, not only a check when the event happens.

## What is proved, searched, tested

**Proved** (Lean, no `sorry`, no `native_decide`; axioms propext, Quot.sound,
Classical.choice). The list below is the fifth version's; for the sixth see "Sixth
version" after it ((c) is searched there, not proved):

- (a) **Determinism.** `run_view`, `view_eq`: the run depends on the tables only through
  their loaded part and the slot steps; contents past the loaded depth cannot matter.
  `log_prefix`: the record of the first n cycles depends only on the first n inputs (the
  model is a function of tables, commands and result-bus history by construction; these
  say what it does not depend on).
- (b) **Flags summarize the faults exactly.** `flags_iff`: each sticky flag is set iff the
  log holds a fault of its kind, and the latch holds the first. `late_fault_iff`,
  `stale_fault_iff`, `underrun_fault_iff`, `overlap_fault_iff` state the faults on the
  records: late iff some start, block end or command was taken at a cycle other than its
  scheduled one, or some iteration overran its end, or some command could not start in
  its own cycle; stale iff some lookup had an invalid bit; underrun iff some read was past
  loaded data; overlap iff (option off and) some start was before the end of earlier
  pulses. `startCmd_rdy`: a command never starts before its time or its earliest start;
  `short_at_arrival`: a command with less than cnotice of notice is a late fault in its
  arrival cycle; `pair_notice`: in the half-rate RTL's timing a notice of 6 always
  covers the block-word read (5 does not). `pulse_rules`: no start is ever early, start cycles strictly increase (at most
  one per cycle), t_abs = t SPC + sub, and phase0 = (f t_abs + frame + phase) mod 2^pw.
- (c) **A pulse on every cycle, indefinitely.** `every_cycle`: for any block whose L
  entries are at dt = 0..L-1, length L, next = itself (any repeat count, any loop level),
  pulses without a time-offset slot and short enough not to reach the next clock, L >= 2
  (rule 18) and L >= lmin, a start
  at cycle 0 and any inputs after it without a start command (slot, frame and bus
  writes): after n+1 cycles a pulse has started on every cycle 0..n and no flag is set.
- (d) **Phase.** `pulse_rules` (start phase) and `lane_phaseAt`, `lane_freqAt`: lane j of
  clock k computed by the per-clock additions (phase += F SPC + frate tri(SPC),
  F += frate SPC) equals the closed form at sample k SPC + j. So a ramped pulse's phase at
  every sample is a function of its own start record only (freq, rate, t_abs, frame value,
  pulse phase), and the hardware form is exact.
- **`tri`**: defined by unary recursion for the proofs; compiled code uses the closed
  form n(n-1)/2 through a `@[csimp]` lemma (`tri_eq_triFast`, proved), so exports with
  durations from 32-bit slots run.
- **Slots** (`slot_value`): at any cycle of any run, each slot is base + sum over levels of
  (step x counter mod 2^sw), mod 2^sw.
- **Examples** (`Break.lean`, `decide`): on time; late by two entries in one cycle, by an
  entry past the block end, by a command while busy (and on time after the chain ends);
  overlap; stale (never written; written before the iteration; written after the
  decision but before the block's end) and valid (written during it, by the decision); a
  lookup block shorter than the lead (late at its start); the looked-up target's first
  pulse at the block's end, no gap; underrun (schedule, block); overrun flagged at the block's end while the entry still
  waits; a command behind an endless chain flagged in its own cycle.

**Sixth version (2026-11-29).** The proofs were rebuilt on the new machine (`lake build`,
no `sorry`): (a) `run_view`, `view_eq`, `log_prefix`; (b) `flags_iff` and the four
`*_fault_iff` with the new records (order, gap; no overrun); `pulse_rules` (never early,
start cycles strictly increasing, t_abs, start phase), now about the dispatcher;
`slot_value`; (d) `lane_phaseAt`, `lane_freqAt`; the notice lemmas `applyCmd_start`,
`applyCmd_startAt`, `startCmd_rdy` (a command never starts before its time - kE or
before its block word is read), `short_at_arrival`, `notice_enough`. **(c) is no
longer proved**: `every_cycle` was a proof about the old machine's read phase and was
removed; for the new machine it is searched (dense chains below). 27 kernel-checked
examples (`Break.lean`): on time, order faults, a command behind an endless chain,
overlap, stale and valid bits, a lookup target on time and a late one (a gap), lmin,
rule 18, short notice, slot writes seen and not seen, underruns.

`lake exe player search 3000` (sixth version), 0 failures in every line:

| Property | Draws | Outcome |
|---|---|---|
| (b) clean-biased tables | 3000 | 1666 fault-free (no flag, starts identical in every field), 1267 faulty (flag set, starts identical up to the fault; the first flag at most 0 cycles after the intended fault and up to 286 before it: order faults are flagged at emission, ahead of time), 67 skipped |
| (b) fault-injecting tables | 3000 | 374 fault-free, 2580 faulty (first flag at most 2 cycles after), 46 skipped |
| **new: no flag-free run differs from the intended schedule** (every run without a flag: `Spec.ideal` has no fault and the starts are identical) | 2000 + 2000 | 1115 + 231 flag-free runs, 0 differing |
| never early, one start per cycle, starts in order | 3000 | 0 failures |
| **new: a late start is always preceded by a late fault of another record** (bound, cmd, queued, short, decide, order or gap) at a strictly earlier cycle | 3000 runs, 9186 late starts | 0 not preceded |
| (c) dense chains: a pulse due every cycle, blocks linked by fixed links and lookups (bits written every cycle), lookup blocks >= dlead - kE, fixed blocks >= lmin, slot and frame writes | 300 runs x 1000 cycles | a start on every cycle, no flag, in all |
| (d) phase: change one pulse; no other pulse's start, frame or phase changes | 3000 runs, 39828 pulses | 0 failures |

Random configurations: kE = pipe + 2..4 (pipe 1..6), fifo = pipe + 2..8, dq 3..5,
dlead = kE + 1..6, cnotice = kE + 0..6, lw 0..4, lmin 0..5. Argued, not proved:
kE >= pipe + 2 gives on-time arrival in the FIFO and no false gap; a FIFO deeper than
the pipeline keeps credit stalls harmless; dq >= 3 suffices (dq = 2 was found by the
dense search to stall 2-cycle iterations; the RTL has 4).

**Earlier versions** (kept for the record). **Searched** (`lake exe player search 20000`, seed 20261129; numbers below):

| Property | Draws | Outcome |
|---|---|---|
| (b) clean-biased tables | 20000 | 11140 fault-free schedules: no flag and starts identical in every field; 8353 faulty: flag set and starts identical up to the fault, first flag at most 9 cycles after the intended fault's time (first-fault kind the same in 8205; it differs when the model sees a later-scheduled fault first, e.g. an overrun before an entry's underrun); 507 skipped (chain did not finish within 200 blocks or the horizon); 0 failures (rules 17 and 18, 2026-11-29) |
| (b) fault-injecting tables | 20000 | 2386 fault-free, 17351 faulty (first flag at most 12 cycles after; kind the same in 16264), 263 skipped; 0 failures |
| never early, one start per cycle, starts in order | 20000 runs | 0 failures |
| (c) dense chains (blocks packed dt = 0..L-1, linked by fixed links and lookups whose bits are written every cycle, lookup blocks at least dlead long, fixed blocks at least lmin long, slot and frame writes) | 2000 runs x 1000 cycles | a start on every cycle and no flag in all |
| (d) change everything about one pulse except what reaches a frame: no other pulse's start, frame value or phase at any sample changes; change one pulse's frame increment: no pulse on another frame changes | 20000 runs, 265973 pulses | 0 failures |

Random configurations draw dlead from 1 to 7, tlead from 0 to 5, lw from 0 to 4 and
lmin from 0 to 5; fixed blocks in the dense chains are at least lmin long. Run
time 5 min, niced (2026-11-29, with the time-offset lead, the lookup width and validity
since entry; rerun with the minimum block length).

- (b) compares the cycle model with `Spec.ideal`, the intended schedule unfolded in
  scheduled time without the machine: with no intended fault there must be no flag and
  the starts must be identical in every field; with one there must be a flag and identical
  starts up to it.
- The search was checked by mutation (on the first version of the model): six one-line bugs in the model (boundary off by one,
  lookup validity window, late boundary not flagged, starting a cycle early, busy end not
  a maximum, "before" increment dropped) were each found.

**Tested** (Python, `slab/tests/test_qick2_player.py`):

- Replay of 300 model runs (half clean-biased, half fault-injecting, one in ten dense):
  every record, flag and first fault identical. Two deliberate bugs in the emulator (lookup
  validity window, tri(n)) each break the replay.
- Overrun and queued command flagged when due (as above).
- RB-like: 2000 random gates with virtual Z as frame increments, one gate per clock, 5
  shots back to back: 10000 starts on 10000 consecutive cycles, no flag, every phase
  equal to f t_abs + accumulated Z + gate phase.
- Active reset with no conductor: measure block, lookup on the result bit, pi pulse and
  measure again, or go on; the result comes from the test's simulated readout. Correct
  for both initial states, branch times fixed; a result arriving after the decision sets
  stale at the decision time.
- Nested sweep, no commands between steps: Ramsey delay (time-offset slot, level 0, the
  block's repeats) inside a frequency sweep (frequency slot, level 1, a loop on the same
  block); 70 shots with the right delays and frequencies, counters back at 0. A swept
  offset that runs past the block end is flagged late.
- Chirp: with rf = 0 every sample's phase is exactly phi0 + f0 n + r n(n-1)/2 and the
  running sum of the per-sample frequencies; a `toFrame` end makes a following pulse at
  the final frequency (on a sub-clock offset) continue the phase exactly; also at rf = 16
  with a down-chirp, for two start offsets. With rf = 16 the phase is the floor
  of the continuous form and the gain ramp is linear.

## Rule 20: timed slot writes (2026-11-29)

The coordinator's rule (the lab head asked for strictness; overrulable): a slot write
that arrives too late for the iteration it was meant for is flagged. The coordinator
suggested defining "meant for" implicitly, as the next iteration start of the block
using the slot. That definition has two problems. It flags writes sent early on
purpose. It needs a per-block mask of slot uses, and even then the player cannot tell
which pass the write was meant for (the block may repeat, or another block may use the
slot first). So the deadline is carried explicitly:

- `slotAt s v T`: v is the base of slot s for the iterations that start at or after T.
  It is held and applied at T - kE, after that cycle's untimed writes. That is the last
  cycle at which the iteration starting at T still sees it, because the expander
  snapshots slots kE ahead.
- **Late** (a `slotLate slot t` record, fault kind *late*, sticky *slot late* flag and
  the first-fault latch with a "slot write" marker) when T < arrival + kE. It is then
  applied at arrival, so it takes effect from the next iteration the expander enters.
  It is also late when a timed write of the same slot is already held. The new one
  replaces it, and the older one is lost, hence the flag. One held write per slot is
  the hardware's cost: a register and a down-counter per slot.
- The untimed `slot s v` stays. It has no deadline and is never late, for programs
  that do not care which pass sees the value.

Checked:

- **Proved:** `late_fault_iff` gains the slot-late disjunct; `slot_late_at_arrival`: a
  timed write with T < arrival + kE, or one over a held write, gives a late fault in its
  arrival cycle; `applySlots_due`: a held write is applied exactly at T - kE.
- **Searched:** `player search 5000 SEED` with SEED 1-6, both table kinds, 60,000 draws.
  0 failures. Both kinds include timed writes. 11,108 fault-injecting runs had a late
  timed write, and every one has a slotLate record at its arrival (0 unflagged). 0 runs
  without a flag differ from the intended schedule under `Spec.idealS`, in which timed
  writes take effect at T - kE and late ones at arrival. The search found one fault in
  the spec, not in the model: after a chain fault, `idealS` compared pulses past the
  fault. That is fixed (evs filtered to before the fault in both branches).
- **Emulator:** the same rule. The traces were re-exported with 98 slotLate records, and
  the emulator replays them identically. Tests: in time, one cycle late, over a held
  write.
- **RTL:** replay of 353 cases, identical, including slotLate records. Four new mutants:
  a write one cycle late not flagged, a write over a held one not flagged, a held write
  applied a cycle late, toFrameStart played as toFrame.

The third ramp end (rule 12) is `toFrameStart`: continuous at the starting frequency.
The phase after the ramp continues the frame as if the ramp had not moved it:
q = floor((frate tri(dur) mod 2^(pw+rf)) / 2^rf) is subtracted.

## What the RTL player must match

- The cycle order (inputs, boundary, command, read), one schedule read per clock, and
  entering a block and starting its first entry in one cycle.
- Scheduled bases (rule 1); the late comparisons as equalities on full-width times (the
  tProc late-flag pilot's lesson: a narrow comparison misses lateness by multiples of 2^k).
- The lookup validity window (rule 5), and invalid bits read as 0.
- Slot snapshot at iteration start; accumulator update on repeat and loop; reset rules.
- The start-phase formula and the per-clock ramp additions of `rampClock` (bit-exact).
- The flags and first-fault latch from the same records, including overrun (a comparator
  at each iteration's scheduled end) and queued (a command not started in its cycle).
- Replay: export runs with `lake exe player export` and compare record by record, as the
  emulator test does. Step 2 (simulation with `axis_sg_b_v1`) adds the generator's output.

## Not modelled / open

- The command queue's depth and what a full queue does (it must be a flagged fault).
- Streaming refill of schedules.
- Gain saturation and the *clipped* flag (generator); the sum of tones in a multi-tone
  channel.
- Readout players and the producer side of the result bus (proposal step 4); here the bus
  is an input.
- Flag clearing other than by reset.
- Liveness for arbitrary programs (that a queued command eventually starts) is not proved;
  (c) covers the dense program.
