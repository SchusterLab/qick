/-
Cycle-level model of one tProc v2 dispatcher queue (trigger, data or wave:
they share the same push and pause logic) and of the core pause it drives.

One `step` is one core clock (c_clk) cycle. RTL references are to
`firmware/ip/qick_processor/src/` on `main` (lab fix included); "upstream"
means the same lines before commit bad1a662.

What is modelled
* The push register `c_fifo_*_push_r` with its entry (`c_fifo_time_in_r`,
  `c_fifo_data_in_r`): loaded only while `core_en`, so a push presented
  while the core is paused is held, not dropped
  (qproc_dispatcher.sv:188-205).
* The push into the FIFO, `push_s = push_r & core_en`
  (qproc_dispatcher.sv:177-185); a push into a full FIFO is ignored
  (XPM `full`, _qproc_ips.sv:551 and 675; behavioural FIFO
  `do_push`, _qproc_ips.sv:762).
* The core enable: `core_en = C_RUN & ~(pause & ~TPROC_CFG[11])`
  (qproc_ctrl.sv:198-200, 214-216), where the pause is
  - upstream: `some_fifo_full`, combinational from the FIFO full flags
    (qproc_dispatcher.sv:115-118, 130);
  - lab fix: a register of the OR of the almost-full flags
    (qproc_dispatcher.sv:122-129), each from XPM `prog_full`
    (_qproc_ips.sv:554-555), itself a register of a registered pointer
    difference (xpm_fifo.sv:848-869 in Vivado 2024.1).
  Both are "count `lag` cycles ago is at least `thr`".
* The sticky lost-push flag (qproc_dispatcher.sv:135-142), cleared by
  `core_rst`.
* The dispatcher pop: head entry leaves when the time is past its time stamp
  (qproc_dispatcher.sv:263-273, `time_abs_r > t_fifo_trig_time`).
* A core reset (C_RST_RUN, qproc_ctrl.sv:186-191): flushes the FIFO
  (`flush_i = core_rst`, qproc_dispatcher.sv:252), clears the sticky flag,
  resets the time, and does NOT touch `push_r` (reset only by `c_rst_ni`,
  qproc_dispatcher.sv:189-194).

Abstractions (each is a modelling assumption; see slab/notes/lean-pilot.md)
* The core is an arbitrary producer: in each enabled cycle it may or may not
  issue one push with an arbitrary absolute time. At most one push per
  cycle per queue (one `port_we`, one address).
* Counts are the write-side view (write pointer minus synchronised read
  pointer). The read pointer's CDC lag only makes that count larger, and
  the safety argument only needs "the count rises by at most 1 per cycle",
  so pops are modelled as visible at once, one per cycle at most
  (RTL: one per 3 t_clk, i.e. 1.5 c_clk, plus 2-stage CDC).
* Time is counted in c_clk cycles (RTL: t_clk ticks, 2 per c_clk).
* The reset wait states (C_RST_RUN, C_RST_RUN_WAIT) are one cycle in which
  the core is not enabled.
* Other queues can only add pause cycles; one queue is enough for loss.
-/
namespace TprocQueue

/-- Static configuration of the queue and its pause. -/
structure Cfg where
  /-- Entries the FIFO accepts before `full`: 2^FIFO_DEPTH - 1 (XPM async,
  RAM words seen from the write side). -/
  cap     : Nat
  /-- Pause when the write-side count `lag` cycles ago was at least `thr`. -/
  thr     : Nat
  /-- Cycles from the count to the pause at `core_en`. -/
  lag     : Nat
  /-- TPROC_CFG[11] = 1: do not pause (qproc_ctrl.sv:214). -/
  noPause : Bool
  /-- The sticky lost-push flag exists (lab fix only). -/
  flags   : Bool
deriving Repr, DecidableEq

/-- Upstream: pause on the combinational full flag, no lost-push flag. -/
def today (cap : Nat) (noPause : Bool := false) : Cfg :=
  ⟨cap, cap, 0, noPause, false⟩

/-- `GUARD` as computed from `FIFO_GUARD` (qproc_dispatcher.sv:100). -/
def guardOf (g : Nat) : Nat := if 0 < g ∧ g < 5 then 5 else g

/-- Lab fix as synthesised (XPM FIFO, `READ_MODE "fwft"`), FIFO depth
2^aw. `PROG_FULL_THRESH = 2^aw - GUARD` (_qproc_ips.sv:555) and XPM
compares the RAM word count with `PROG_FULL_THRESH - 2` in fwft mode
(`PF_THRESH_ADJ`, xpm_fifo.sv:197). Lag 2: `diff_pntr_pf_q` register,
`prog_full_i` register (xpm_fifo.sv:851-869); then `some_fifo_afull_r`
(qproc_dispatcher.sv:125-127) makes the pause visible 3 cycles after the
push, i.e. it reflects the count of 2 cycles before. `FIFO_GUARD = 0`
selects upstream behaviour (qproc_dispatcher.sv:129-130). -/
def designXpm (aw g : Nat) (noPause : Bool := false) : Cfg :=
  if guardOf g = 0 then { today (2 ^ aw - 1) noPause with flags := true }
  else ⟨2 ^ aw - 1, 2 ^ aw - guardOf g - 2, 2, noPause, true⟩

/-- Lab fix with the behavioural FIFO used when `USE_XPM_MACROS` is not
defined (_qproc_ips.sv:684-833; line 28 defines it, so this branch is
used only by a simulator or tool that drops that define): `async_afull_o`
is combinational from the write pointer register (`wr_words`,
_qproc_ips.sv:771-783), so the pause lags the count by 1 cycle; full is
`rd_gptr_r == wr_gptr_p1`, capacity 2^aw - 1 (_qproc_ips.sv:758). -/
def designSim (aw g : Nat) (noPause : Bool := false) : Cfg :=
  if guardOf g = 0 then { today (2 ^ aw - 1) noPause with flags := true }
  else ⟨2 ^ aw - 1, 2 ^ aw - guardOf g, 1, noPause, true⟩

/-- A queue entry: absolute time stamp and (ghost) the program it came
from, counted in core resets. -/
structure Entry where
  time  : Nat
  epoch : Nat
deriving Repr, DecidableEq

/-- One cycle of input: the core's `port_we` for this queue with the entry
time, or a core reset (`rst` wins). -/
structure Inp where
  we  : Bool
  t   : Nat
  rst : Bool
deriving Repr, DecidableEq

structure St where
  /-- Entries in the FIFO, head first. -/
  q     : List Entry
  /-- `hist k` = count k+1 cycles ago (the pipeline of the pause). -/
  hist  : Nat → Nat
  /-- `push_r` with its entry. -/
  pend  : Option Entry
  /-- time_abs. -/
  now   : Nat
  /-- Ghost: core resets so far. -/
  epoch : Nat
  /-- `fifo_ovf_r` for this queue type. -/
  flag  : Bool
  /-- Ghost: pushes dropped since the last core reset. -/
  lost  : Nat
  /-- Ghost: entries accepted that were issued before the last core reset. -/
  stale : Nat
  /-- Ghost: entries dispatched before their time. -/
  early : Nat
  /-- Ghost: entries dispatched. -/
  sent  : Nat

def St.init : St := ⟨[], fun _ => 0, none, 0, 0, false, 0, 0, 0, 0⟩

/-- The count the pause logic sees this cycle. -/
def seen (c : Cfg) (s : St) : Nat :=
  if c.lag = 0 then s.q.length else s.hist (c.lag - 1)

/-- Pause request reaching `core_en` (qproc_ctrl.sv:214). -/
def pause (c : Cfg) (s : St) : Bool :=
  decide (c.thr ≤ seen c s) && !c.noPause

/-- The push stage: what `push_s` does to the queue this cycle. -/
def push (c : Cfg) (s : St) (en : Bool) : St :=
  match en, s.pend with
  | true, some e =>
    if s.q.length < c.cap then
      { s with q := s.q ++ [e],
               stale := if e.epoch < s.epoch then s.stale + 1 else s.stale }
    else
      { s with lost := s.lost + 1, flag := s.flag || c.flags }
  | _, _ => s

/-- The pop stage, decided on the queue at the start of the cycle. -/
def pop (q0 : List Entry) (now : Nat) (s : St) : St :=
  match q0 with
  | e :: _ =>
    if e.time < now then
      { s with q := s.q.tail, sent := s.sent + 1,
               early := if now ≤ e.time then s.early + 1 else s.early }
    else s
  | [] => s

def step (c : Cfg) (s : St) (i : Inp) : St :=
  if i.rst then
    { s with q := [], hist := fun _ => 0, now := 0, epoch := s.epoch + 1,
             flag := false, lost := 0 }
  else
    let en := !pause c s
    let s1 := push c s en
    let s2 := pop s.q s.now s1
    { s2 with pend := if en then (if i.we then some ⟨i.t, s.epoch⟩ else none) else s.pend,
              hist := fun k => if k = 0 then s.q.length else s.hist (k - 1),
              now := s.now + 1 }

def run (c : Cfg) (is : List Inp) : St := is.foldl (step c) St.init

/-! Properties of a run. -/

/-- Nothing pushed is lost without the sticky flag. -/
def noSilentLoss (s : St) : Bool := s.lost = 0 || s.flag
/-- Nothing pushed is lost. -/
def noLoss (s : St) : Bool := s.lost = 0
/-- No entry issued by a program before a core reset enters the queue after it. -/
def noStale (s : St) : Bool := s.stale = 0
/-- No entry leaves before its time. -/
def noEarly (s : St) : Bool := s.early = 0

/-- Inputs as the random search draws them: (we, time, rst). -/
def toInp (x : Bool × Nat × Bool) : Inp := ⟨x.1, x.2.1, x.2.2⟩

end TprocQueue
