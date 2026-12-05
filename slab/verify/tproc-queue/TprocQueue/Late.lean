/-
Cycle-level model of the dispatch side of one tProc v2 dispatcher port, in
time-clock (t_clk) cycles, with the lab's late-dispatch flag; and a front end
(the core's push register and pause, in core-clock cycles of 2 t_clk) that
feeds it.

RTL: firmware/ip/qick_processor/src/qproc_dispatcher.sv on
`lab/tproc-late-flag` (line numbers below), XPM FIFO in fwft mode.

Read side, per port, per t_clk cycle n (state = registers during cycle n):
* `pop(n) = ten' & ~empty_r & gt_r & ~(pop_r | pop_r2) [& tready]`, where
  `ten'` is `time_en_r` for trigger and data ports and `time_en` for wave
  ports, and wave ports also need `m_axis_tready` (TRIG_DISPATCHER,
  DATA_DISPATCHER, WAVE_DISPATCHER always_comb blocks).
* `gt_r(n+1) = time_abs_r(n) > head_time(n)`, head_time = 0 when the FIFO is
  empty (`data_o = rd_empty ? 0 : dout`, _qproc_ips.sv);
  `time_abs_r(n+1) = time_abs_i(n)`.
* Lab: `time_abs_m1_r(n+1) = time_abs_i(n) - 1`,
  `eq_r(n+1) = (time_abs_m1_r(n) == head_time(n))`; a pop with `eq_r` low is
  late and sets the sticky flag.
* `empty_r(n+1) = empty(n)`, `pop_r(n+1) = pop(n)`, `pop_r2(n+1) = pop_r(n)`.
* The FIFO advances at the end of cycle n when `pop_r(n)` and its `rd_en_i`
  (upstream: `time_en_r` for all three port types; lab: 1 for trigger and
  data) and it is not empty.
* An entry made visible by the write side in cycle n (input `arr`) is in
  the FIFO from cycle n+1 (empty low, data_o valid together in fwft mode).

"On time" (`OnTime`): the pop decision for the entry was taken on the
comparator registered from time_abs_r = entry time + 1, i.e. the first
cycle in which time_abs_r > entry time when the time counter counts one per
cycle. With the counter running, the port output then changes in the cycle
in which time_abs = entry time + 4 for all three port types (L = 4; xsim,
sim/run_disp.sh, calibration runs).

Front end, per c_clk cycle j (t_clk cycles 2j, 2j+1), with the rules of
Model.lean: `push_s = push_r & core_en`; a push into a full queue is lost
(sticky lost-push flag); `push_r` loads the next program instruction while
`core_en`; `core_en = ~(count >= thr)`. An accepted push (written at the end
of t_clk cycle 2j+1) is visible to the read side from cycle 2j+10 (xsim:
port_we presented in cycles 0-1 is at the FIFO output in cycle 12).
Approximations: the write-side count is in-flight + visible entries with
pops seen at once; the core is a list of instructions, one per enabled
c_clk cycle.
-/
namespace TprocQueue.Late

structure Entry where
  time : Int
  id   : Nat
deriving Repr, DecidableEq

/-- Port and rule set. -/
structure RCfg where
  /-- Wave port: pop on `time_en` and `m_axis_tready`. -/
  wave   : Bool
  /-- Lab: the late flag exists. -/
  flagOn : Bool
  /-- Lab: trigger/data FIFO read enable is 1 instead of `time_en_r`. -/
  rdFix  : Bool
deriving Repr, DecidableEq

def RCfg.today (wave := false) : RCfg := ⟨wave, false, false⟩
def RCfg.design (wave := false) : RCfg := ⟨wave, true, true⟩

/-- Read-side inputs of one t_clk cycle. -/
structure RInp where
  /-- Entry made visible at the end of this cycle. -/
  arr : Option Entry
  /-- time_en in this cycle. -/
  ten : Bool
  /-- time_abs_i of the next cycle minus that of this one. -/
  dt  : Int
  /-- m_axis_tready (wave ports). -/
  rdy : Bool
deriving Repr, DecidableEq

/-- One dispatch: the entry, the time the comparator saw, and time_abs in the
cycle the port output changes. -/
structure Disp where
  e    : Entry
  cmpT : Int
  outT : Int
deriving Repr, DecidableEq

def OnTime (d : Disp) : Prop := d.cmpT = d.e.time + 1
instance (d : Disp) : Decidable (OnTime d) := by unfold OnTime; infer_instance

def headT : Option Entry → Int
  | some e => e.time
  | none   => 0

structure RSt where
  vis   : List Entry
  ti    : Int
  tenR  : Bool
  tr    : Int
  tm1   : Int
  gt    : Bool
  eq    : Bool
  emptyR : Bool
  popR  : Bool
  popR2 : Bool
  flag  : Bool
  /-- Ghost: head entry and time the comparators were computed from. -/
  cmpE  : Option Entry
  cmpT  : Int
  /-- Ghost: dispatches since the last reset. -/
  sent  : List Disp
  /-- Ghost: FIFO advances since the last reset. -/
  adv   : Nat
deriving Repr

/-- After reset, time stopped at 0 for a while (as the xsim bench starts). -/
def RSt.init : RSt :=
  ⟨[], 0, false, 0, -1, false, false, true, false, false, false, none, 0, [], 0⟩

def popNow (c : RCfg) (s : RSt) (i : RInp) : Bool :=
  (if c.wave then i.ten && i.rdy else s.tenR) && !s.emptyR && s.gt && !(s.popR || s.popR2)

def advNow (c : RCfg) (s : RSt) : Bool :=
  s.popR && (s.tenR || (c.rdFix && !c.wave)) && !s.vis.isEmpty

def rstep (c : RCfg) (s : RSt) (i : RInp) : RSt :=
  let p := popNow c s i
  let a := advNow c s
  let late := p && !s.eq
  let sent := match p, s.vis with
    | true, e :: _ => s.sent ++ [⟨e, s.cmpT, s.ti + i.dt⟩]
    | _, _ => s.sent
  { vis := (if a then s.vis.tail else s.vis) ++ i.arr.toList
    ti := s.ti + i.dt
    tenR := i.ten
    tr := s.ti
    tm1 := s.ti - 1
    gt := decide (headT s.vis.head? < s.tr)
    eq := decide (s.tm1 = headT s.vis.head?)
    emptyR := s.vis.isEmpty
    popR := p
    popR2 := s.popR
    flag := s.flag || (c.flagOn && late)
    cmpE := s.vis.head?
    cmpT := s.tr
    sent := sent
    adv := if a then s.adv + 1 else s.adv }

/-- Core reset with time reset (PROC_START): the FIFO is emptied, the flag
(brought into t_clk) and the per-program ghosts cleared, time_abs back to 0.
The comparator registers keep running. -/
def rreset (s : RSt) : RSt :=
  { s with vis := [], ti := 0, emptyR := true, popR := false, popR2 := false,
           flag := false, sent := [], adv := 0 }

/-! Front end and composite, for the search and for the vector replay. -/

structure Cfg where
  r   : RCfg
  cap : Nat
  thr : Nat
  /-- The lost-push flag exists. -/
  lostFlag : Bool
deriving Repr, DecidableEq

/-- Environment of one t_clk cycle. `rst` acts at the end of a c_clk cycle. -/
structure Env where
  ten : Bool
  dt  : Int
  rdy : Bool
  rst : Bool
  /-- Another queue holds the pause (core_en low) in this c_clk cycle. -/
  xp  : Bool
deriving Repr, DecidableEq

def Env.run : Env := ⟨true, 1, true, false, false⟩

structure CSt where
  r     : RSt
  cyc   : Nat
  /-- Program: one instruction per enabled c_clk cycle (a push time or none). -/
  prog  : List (Option Int)
  pushR : Option Entry
  /-- Accepted entries and the t_clk cycle in which they become visible. -/
  infl  : List (Nat × Entry)
  nextId : Nat
  epoch : Nat
  lflag : Bool
  /-- Ghosts since the last reset. -/
  lost  : Nat
  acc   : Nat
  /-- Ghost: first entry id of the current program (ids below are older). -/
  firstId : Nat
deriving Repr

def CSt.init (prog : List (Option Int)) : CSt :=
  ⟨RSt.init, 0, prog, none, [], 0, 0, false, 0, 0, 0⟩

def count (s : CSt) : Nat := s.infl.length + s.r.vis.length

/-- Push stage of a core-clock cycle (push_s into the FIFO). -/
def pushStage (c : Cfg) (en : Bool) (s : CSt) : CSt :=
  match en, s.pushR with
  | true, some e =>
    if count s < c.cap then
      { s with infl := s.infl ++ [(s.cyc + 8, e)], acc := s.acc + 1 }
    else { s with lost := s.lost + 1, lflag := s.lflag || c.lostFlag }
  | _, _ => s

/-- push_r loads the next instruction while the core is enabled. -/
def loadStage (en : Bool) (s : CSt) : CSt :=
  if en then
    match s.prog with
    | ins :: rest =>
      { s with prog := rest, pushR := ins.map (fun t => ⟨t, s.nextId⟩), nextId := s.nextId + 1 }
    | [] => { s with pushR := none }
  else s

/-- Core-clock update at the end of t_clk cycle 2j+1. -/
def coreStep (c : Cfg) (v : Env) (s : CSt) : CSt :=
  let en := decide (count s < c.thr) && !v.xp
  loadStage en (pushStage c en s)

/-- The entry (if any) that becomes visible this cycle, and what remains in
flight. Entries are accepted in order, at most one per c_clk cycle, so only
the first can be due. -/
def arrival (cyc : Nat) : List (Nat × Entry) → Option Entry × List (Nat × Entry)
  | (k, e) :: rest => if k = cyc then (some e, rest) else (none, (k, e) :: rest)
  | [] => (none, [])

/-- Read side of one t_clk cycle, with the arrival due now. -/
def readStage (c : Cfg) (v : Env) (s : CSt) : CSt :=
  let ar := arrival s.cyc s.infl
  { s with r := rstep c.r s.r ⟨ar.1, v.ten, v.dt, v.rdy⟩, infl := ar.2 }

/-- Core reset requested in this c_clk cycle (applied at its end). -/
def resetStage (v : Env) (s : CSt) : CSt :=
  if s.cyc % 2 = 1 && v.rst then
    { s with r := rreset s.r, infl := [], lflag := false, lost := 0, acc := 0,
             epoch := s.epoch + 1, firstId := s.nextId }
  else s

def cstep (c : Cfg) (s : CSt) (v : Env) : CSt :=
  let s1 := readStage c v s
  let s2 := if s.cyc % 2 = 1 then coreStep c v s1 else s1
  { resetStage v s2 with cyc := s.cyc + 1 }

def crun (c : Cfg) (prog : List (Option Int)) (env : List Env) : CSt :=
  env.foldl (cstep c) (CSt.init prog)

/-! Properties. -/

/-- Every dispatch since the last reset was on time. -/
def allOnTime (s : RSt) : Bool := s.sent.all (fun d => decide (OnTime d))
/-- No entry of an earlier program (before the last core reset) was dispatched. -/
def noStaleDispatch (s : CSt) : Bool := s.r.sent.all (fun d => decide (s.firstId ≤ d.e.id))
/-- No entry was dispatched twice: dispatches = FIFO advances (+ the one pending). -/
def noDup (s : RSt) : Bool := s.sent.length ≤ s.adv + (if s.popR then 1 else 0)

end TprocQueue.Late
