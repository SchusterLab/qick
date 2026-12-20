/-
Inputs of the random search for late dispatches, decoded from plain lists so
that plausible can generate and shrink them.

A drawn input is `(prog, env)`:
* `prog : List (Bool × Nat)`, one per core instruction j: `(true, b)` pushes
  an entry with time `2j + lead + b` (the program's own idea of time: two
  t_clk ticks per instruction), `(false, _)` is any other instruction.
* `env : List Nat`, one code per c_clk cycle, read according to the enabled
  features: 1 time stopped (time_en low, time held) for this c_clk cycle,
  2 time jumps forward by 1 + code/10 at its start, 3 m_axis_tready low,
  4 core reset (with time reset), 5 core paused by another queue; anything
  else: time runs, tready high.
After the drawn environment the run continues for 80 steady cycles, so
every entry gets its chance to leave.
-/
import TprocQueue.Late

namespace TprocQueue.Late

structure Feat where
  lead  : Int  := 10
  stop  : Bool := false
  jump  : Bool := false
  rdy   : Bool := false
  rst   : Bool := false
  xp    : Bool := false
deriving Repr

def decodeProg (f : Feat) (p : List (Bool × Nat)) : List (Option Int) :=
  (p.zip (List.range p.length)).map fun ((w, b), j) =>
    if w then some (2 * (j : Int) + f.lead + b) else none

def decodeEnv1 (f : Feat) (code : Nat) : List Env :=
  let k := code % 10
  if f.stop && k = 1 then [⟨false, 0, true, false, false⟩, ⟨false, 0, true, false, false⟩]
  else if f.jump && k = 2 then [⟨true, 1 + (code / 10 : Nat), true, false, false⟩, Env.run]
  else if f.rdy && k = 3 then [⟨true, 1, false, false, false⟩, ⟨true, 1, false, false, false⟩]
  else if f.rst && k = 4 then [Env.run, ⟨true, 1, true, true, false⟩]
  else if f.xp && k = 5 then [⟨true, 1, true, false, true⟩, ⟨true, 1, true, false, true⟩]
  else [Env.run, Env.run]

def decodeEnv (f : Feat) (e : List Nat) : List Env :=
  (e.map (decodeEnv1 f)).flatten ++ List.replicate 160 Env.run

/-- Upstream port with a 16-deep FIFO: no flag, read enable gated by
time_en_r, pause only when full. -/
def todayCfg (wave := false) : Cfg := ⟨RCfg.today wave, 15, 15, false⟩
/-- Lab: flag, read-enable fix, FIFO_GUARD 5 at depth 16. -/
def designCfg (wave := false) : Cfg := ⟨RCfg.design wave, 15, 11, true⟩

/-- The property searched on the upstream rules: every dispatch on time and
no entry dispatched twice. -/
def goodRun (c : Cfg) (f : Feat) (x : List (Bool × Nat) × List Nat) : Bool :=
  let s := crun c (decodeProg f x.1) (decodeEnv f x.2)
  allOnTime s.r && noDup s.r

end TprocQueue.Late
