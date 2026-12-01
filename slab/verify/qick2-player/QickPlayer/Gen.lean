/-
Random tables and inputs for the search, and JSON export of runs for the
Python emulator's replay test.
-/
import QickPlayer.Spec
import QickPlayer.Overlap

namespace QickPlayer.Gen
open QickPlayer

def rnd (lo hi : Nat) : IO Nat := IO.rand lo hi
def chance (pct : Nat) : IO Bool := do return (← rnd 0 99) < pct

/-- A run to search or replay: build parameters, table lists, inputs. -/
structure Case where
  c   : Cfg
  ps  : List Pulse
  es  : List Entry
  bs  : List Block
  /-- Loaded depths (may be below the list lengths: reads past them are
  underruns). -/
  nP  : Nat
  nS  : Nat
  nB  : Nat
  inps : List Inp
  /-- steps[slot][level] -/
  steps : List (List Nat) := []

def Case.tables (k : Case) : Tables :=
  ⟨fun i => k.ps.getD i default, k.nP, fun i => k.es.getD i default, k.nS,
   fun i => k.bs.getD i default, k.nB, fun i j => (k.steps.getD i []).getD j 0⟩

def Case.run (k : Case) : St := QickPlayer.run k.c k.tables k.inps

def randSrc (fault : Bool) (hi : Nat) : IO Src := do
  if fault && (← chance 25) then return .slot (← rnd 0 5) else return .imm (← rnd 0 hi)

def randPulse (c : Cfg) (fault : Bool) : IO Pulse := do
  let w ← rnd 0 2
  let longDur ← chance 20
  let d1 ← rnd 1 (3 * c.spc)
  let d2 ← rnd 1 c.spc
  let hasT ← chance 15
  let ts ← rnd 0 4
  let ramp ← chance 30
  let fr ← randSrc true (c.emask - 1)
  let gr ← randSrc true (2 ^ (c.gw + c.rf) - 1)
  let toF ← chance 50
  let toF0 ← chance 50
  let dslot ← chance 10
  let dsl ← rnd 0 4
  return {
    freq := ← randSrc true (c.mask - 1)
    phase := ← randSrc true (c.mask - 1)
    gain := ← randSrc true 1000
    env := ← rnd 0 7
    dur := if dslot then .slot dsl else .imm (if fault && longDur then d1 else d2)
    frate := if ramp then fr else .imm 0
    grate := if ramp then gr else .imm 0
    rampEnd := if toF then (if toF0 then .toFrameStart else .toFrame) else .coherent
    frame := ← rnd 0 2
    inc := ← randSrc true (c.mask - 1)
    when := if w = 0 then .none else if w = 1 then .before else .after
    toff := if hasT then some ts else none }

/-- Tables. `fault`: allow table faults (non-increasing times, entries past
the block length, unloaded indices, short lookups, backward links). -/
def randTables (c : Cfg) (fault : Bool) : IO (List Pulse × List Entry × List Block × Nat × Nat × Nat) := do
  let nP ← rnd 1 4
  let mut ps := #[]
  for _ in [0:nP] do ps := ps.push (← randPulse c fault)
  let nB ← rnd 1 4
  let mut es : Array Entry := #[]
  let mut bs : Array Block := #[]
  for i in [0:nB] do
    let n ← rnd 0 4
    let start := es.size
    let mut dt := ← rnd 0 2
    for _ in [0:n] do
      let pi ← if fault && (← chance 5) then pure nP else rnd 0 (nP - 1)
      es := es.push ⟨pi, dt, ← rnd 0 (c.spc - 1)⟩
      let gap ← if fault && (← chance 10) then pure 0 else rnd 1 3
      dt := dt + gap
    -- dt is now (last dt + gap): an iteration needs len > last dt
    let len ← if fault && (← chance 10) then rnd 0 (dt + 1) else do pure (dt + (← rnd 0 3))
    -- one boundary per two cycles: clean tables have iterations of at least 2 cycles
    let len := if len < 2 && !fault then 2 else len
    let reps ← rnd 0 3
    let fwd (lo : Nat) : IO (Option Nat) := do
      if lo ≥ nB then return none
      if fault && (← chance 10) then return some (← rnd 0 (nB))  -- back links, unloaded
      if (← chance 30) then return none
      return some (← rnd lo (nB - 1))
    let r ← rnd 0 2
    let lvl ← if (← chance 40) then pure (some (← rnd 0 3)) else pure none
    let r ← if (← chance 20) then pure 3 else pure r
    let r := if r = 2 && c.lw = 0 then 1 else r          -- no lookups without result bits
    let next ← if r = 3 then do
        let body ← if fault then rnd 0 (nB - 1) else rnd 0 i
        pure (Next.loop (← rnd 0 3) (← rnd 0 3) body (← fwd (i + 1)))
      else if r = 0 then pure Next.stop
      else if r = 1 then do
        match ← fwd (i + 1) with
        | some b => pure (Next.fixed b)
        | none => pure Next.stop
      else do
        let k ← rnd 1 (min 2 c.lw)
        let mut bits := []
        for _ in [0:k] do bits := (← rnd 0 3) :: bits
        let m := if fault && (← chance 10) then 2 ^ k - 1 else 2 ^ k
        let mut tgt := []
        for _ in [0:m] do tgt := (← fwd (i + 1)) :: tgt
        pure (Next.lookup bits tgt)
    bs := bs.push ⟨start, n, len, reps, lvl, next⟩
  let nS := if fault && es.size > 0 && (← chance 10) then es.size - 1 else es.size
  let nBl := if fault && (← chance 5) then nB - 1 else nB
  return (ps.toList, es.toList, bs.toList, nP, nS, nBl)

/-- Inputs for `ncyc` cycles with activity in the first `act` cycles. -/
def randInputs (nB : Nat) (fault : Bool) (act ncyc : Nat) (oneStart : Bool := false)
    (useAt : Bool := false) (cnotice : Nat := 0) (kE : Nat := 0) (nSlots : Nat := 1) :
    IO (List Inp) := do
  let mut out := #[]
  -- useAt: every start is a `startAt` sent at this cycle for a time up to cnotice + 3
  -- cycles ahead (less than cnotice in about a quarter: late at arrival), times
  -- increasing as a conductor sends them
  let cmdFrom := 0
  let mk (b t last : Nat) : IO (Cmd × Nat) := do
    if useAt then
      let lo := if (← chance 25) then 0 else cnotice
      let T := max (last + 1) (t + (← rnd lo (cnotice + 3)))
      return (.startAt b T, T)
    else return (.start b, last)
  let mut lastT := 0
  let t0 ← rnd cmdFrom (cmdFrom + 4)
  let t1 ← rnd 15 act
  let second ← chance 40
  -- timed slot writes (at most one a cycle): in time and one held per slot unless
  -- `fault`; held.j = the cycle slot j's held write takes effect
  let timedOn ← chance 50
  let mut held : Array Nat := Array.replicate (max nSlots 1) 0
  let mut anyHeld : Array Bool := Array.replicate (max nSlots 1) false
  for t in [0:ncyc] do
    let mut cmds : List Cmd := []
    let mut bus : List (Nat × Bool) := []
    if t < act then
      if (← chance 6) then cmds := cmds ++ [.slot (← rnd 0 4) (← rnd 0 12)]
      if timedOn && (← chance 8) then
        let i ← rnd 0 4
        let j := i % (max nSlots 1)
        let lo := if fault && (← chance 25) then 0 else kE
        let T := t + (← rnd lo (kE + 25))
        if fault || !anyHeld[j]! || held[j]! < t then
          cmds := cmds ++ [.slotAt i (← rnd 0 12) T]
          held := held.set! j (T - kE); anyHeld := anyHeld.set! j true
      if (← chance 4) then cmds := cmds ++ [.frame (← rnd 0 2) (← rnd 0 255)]
      if t = t0 then
        let (m, l) ← mk 0 t lastT
        cmds := cmds ++ [m]; lastT := l
      if second && t = t1 then
        let (m, l) ← mk (← rnd 0 (nB - 1)) t lastT
        cmds := cmds ++ [m]; lastT := l
      if fault && t ≥ cmdFrom && (← chance 2) then
        let b ← rnd 0 nB
        -- oneStart (export for the RTL, which takes one start command per cycle):
        -- a second start in the same cycle is dropped
        if !(oneStart && cmds.any (fun c => match c with | .start _ | .startAt _ _ => true | _ => false)) then
          let (m, l) ← mk b t lastT
          cmds := cmds ++ [m]; lastT := l
      for j in [0:4] do
        if (← chance (if fault then 15 else 35)) then bus := bus ++ [(j, ← chance 50)]
    out := out.push ({ cmds, bus } : Inp)
  return out.toList

/-- Build parameters: widths small enough that every wrap is reached; the timing
parameters in the relation the RTL has (kE >= pipe + 2, dlead and cnotice >= kE,
the FIFO deeper than the pipeline). -/
def randCfg : IO Cfg := do
  let pipe ← rnd 1 6
  let kE := pipe + (← rnd 2 4)
  return { spc := ← rnd 1 4, pw := ← rnd 3 8, nFrames := ← rnd 1 3, nSlots := ← rnd 1 4,
           overlapOK := ← chance 25, rf := ← rnd 0 3, gw := ← rnd 4 10, sw := ← rnd 3 10,
           nLevels := ← rnd 1 3, kE, pipe, fifo := pipe + (← rnd 2 8), dq := ← rnd 3 5,
           dlead := kE + (← rnd 1 6), cnotice := kE + (← rnd 0 6),
           lw := ← rnd 0 4, lmin := ← rnd 0 5 }

def randSteps (c : Cfg) : IO (List (List Nat)) := do
  let mut out := []
  for _ in [0:c.nSlots] do
    let mut row := []
    for _ in [0:c.nLevels] do
      let (big, x, y) := (← chance 50, ← rnd 0 (c.smask - 1), ← rnd 0 3)
      row := (if big then x else y) :: row
    out := row :: out
  return out

def randCase (fault : Bool) (act := 60) (ncyc := 400) (cfg? : Option Cfg := none)
    (oneStart := false) : IO Case := do
  let c ← match cfg? with | some c => pure c | none => randCfg
  let (ps, es, bs, nP, nS, nB) ← randTables c fault
  let useAt ← chance 30
  let inps ← randInputs bs.length fault act ncyc oneStart useAt c.cnotice c.kE c.nSlots
  return ⟨c, ps, es, bs, nP, nS, nB, inps, ← randSteps c⟩

end QickPlayer.Gen

/-! JSON (hand-written; flat and small). -/
namespace QickPlayer
open QickPlayer.Gen

def jb (b : Bool) : String := if b then "true" else "false"
def jl (l : List String) : String := "[" ++ ", ".intercalate l ++ "]"
def jo (l : List (String × String)) : String :=
  "{" ++ ", ".intercalate (l.map fun (k, v) => "\"" ++ k ++ "\": " ++ v) ++ "}"
def jn (n : Nat) : String := toString n
def jopt (o : Option Nat) : String := match o with | some n => jn n | none => "null"

def Src.json : Src → String
  | .imm v => jo [("imm", jn v)]
  | .slot s => jo [("slot", jn s)]

def IncWhen.json : IncWhen → String
  | .none => "\"none\"" | .before => "\"before\"" | .after => "\"after\""

def Pulse.json (p : Pulse) : String :=
  jo [("freq", p.freq.json), ("phase", p.phase.json), ("gain", p.gain.json), ("env", jn p.env),
      ("dur", p.dur.json), ("frame", jn p.frame), ("inc", p.inc.json), ("when", p.when.json),
      ("toff", jopt p.toff), ("frate", p.frate.json), ("grate", p.grate.json),
      ("rampEnd", match p.rampEnd with
        | .toFrame => "\"toFrame\"" | .toFrameStart => "\"toFrameStart\"" | .coherent => "\"coherent\"")]

def Entry.json (e : Entry) : String := jo [("pulse", jn e.pulse), ("dt", jn e.dt), ("sub", jn e.sub)]

def Next.json : Next → String
  | .stop => jo [("stop", "true")]
  | .fixed b => jo [("fixed", jn b)]
  | .lookup bits tgt => jo [("bits", jl (bits.map jn)), ("tgt", jl (tgt.map jopt))]
  | .loop l n body exit => jo [("loop", jl [jn l, jn n, jn body, jopt exit])]

def Block.json (b : Block) : String :=
  jo [("start", jn b.start), ("n", jn b.n), ("len", jn b.len), ("reps", jn b.reps), ("lvl", jopt b.lvl), ("next", b.next.json)]

def Cmd.json : Cmd → String
  | .start b => jl ["\"start\"", jn b]
  | .startAt b T => jl ["\"startAt\"", jn b, jn T]
  | .slot s v => jl ["\"slot\"", jn s, jn v]
  | .slotAt s v T => jl ["\"slotAt\"", jn s, jn v, jn T]
  | .frame f v => jl ["\"frame\"", jn f, jn v]

def Ev.json (e : Ev) : String :=
  jo [("t", jn e.t), ("sched", jn e.sched), ("sub", jn e.sub), ("blk", jn e.blk), ("addr", jn e.addr),
      ("pulse", jn e.pulse), ("freq", jn e.freq), ("phase", jn e.phase), ("gain", jn e.gain),
      ("env", jn e.env), ("dur", jn e.dur), ("frate", jn e.frate), ("grate", toString e.grate),
      ("q", jn e.q), ("frame", jn e.frame), ("ph0", jn e.ph0),
      ("tAbs", jn e.tAbs), ("prevEnd", jn e.prevEnd)]

def Miss.json : Miss → String
  | .block => "\"block\"" | .entry => "\"entry\"" | .pulse => "\"pulse\"" | .target => "\"target\""

def Rec.json : Rec → String
  | .pulse e => jl ["\"pulse\"", e.json]
  | .bound b s t => jl ["\"bound\"", jn b, jn s, jn t]
  | .cmd b s t => jl ["\"cmd\"", jn b, jn s, jn t]
  | .queued b s t => jl ["\"queued\"", jn b, jn s, jn t]
  | .short b s t => jl ["\"short\"", jn b, jn s, jn t]
  | .slotLate i t => jl ["\"slotLate\"", jn i, jn t]
  | .decide b s t ok => jl ["\"decide\"", jn b, jn s, jn t, jb ok]
  | .miss w i t b => jl ["\"miss\"", w.json, jn i, jn t, jn b]
  | .order b a S t => jl ["\"order\"", jn b, jn a, jn S, jn t]
  | .gap b s t => jl ["\"gap\"", jn b, jn s, jn t]

def Kind.json : Kind → String
  | .late => "\"late\"" | .overlap => "\"overlap\"" | .stale => "\"stale\"" | .underrun => "\"underrun\""

def Fault.json (f : Fault) : String :=
  jo [("kind", f.kind.json), ("t", jn f.t), ("blk", jn f.blk), ("addr", jopt f.addr)]

def Cfg.json (c : Cfg) : String :=
  jo [("spc", jn c.spc), ("pw", jn c.pw), ("nFrames", jn c.nFrames), ("nSlots", jn c.nSlots),
      ("overlapOK", jb c.overlapOK), ("rf", jn c.rf), ("gw", jn c.gw), ("sw", jn c.sw),
      ("nLevels", jn c.nLevels), ("kE", jn c.kE), ("pipe", jn c.pipe), ("fifo", jn c.fifo), ("dq", jn c.dq),
      ("dlead", jn c.dlead), ("lw", jn c.lw), ("lmin", jn c.lmin), ("cnotice", jn c.cnotice)]

end QickPlayer

namespace QickPlayer.Gen
open QickPlayer

/-- A case and the model's result. Inputs are sparse: [cycle, cmds, bus]. -/
def Case.json (k : Case) (name : String) : String :=
  let s := k.run
  let inps := (List.range k.inps.length).filterMap fun t =>
    let i := k.inps.getD t default
    if i.cmds.isEmpty && i.bus.isEmpty then none
    else some (jl [jn t, jl (i.cmds.map Cmd.json), jl (i.bus.map fun (b, v) => jl [jn b, jb v])])
  jo [("name", "\"" ++ name ++ "\""), ("cfg", k.c.json),
      ("pulses", jl (k.ps.map Pulse.json)), ("sched", jl (k.es.map Entry.json)),
      ("blocks", jl (k.bs.map Block.json)), ("steps", jl (k.steps.map fun r => jl (r.map jn))), ("nP", jn k.nP), ("nS", jn k.nS), ("nB", jn k.nB),
      ("ncycles", jn k.inps.length), ("inputs", jl inps),
      ("expect", jo [("log", jl (s.log.map Rec.json)),
        ("flags", jo [("late", jb s.flags.late), ("overlap", jb s.flags.overlap),
                      ("stale", jb s.flags.stale), ("underrun", jb s.flags.underrun)]),
        ("first", match s.first with | some f => f.json | none => "null"),
        ("played", jl ((Overlap.played (pulses s.log)).map jn)),
        ("staticOK", jb (Overlap.staticOK k.c (Overlap.Bnd.full k.c) k.tables))])]

end QickPlayer.Gen
