/-
Random search for late dispatches on the upstream rules, counted per
feature set, and export of replay vectors for the xsim bench.

    lake exe latesearch search
    lake exe latesearch vectors N SEED DIR   # DIR/vectors.txt, DIR/expected.txt
-/
import TprocQueue.LateGen
import Plausible
open TprocQueue.Late Plausible

def firstFail {α} [Arbitrary α] (p : α → Bool) (numInst maxSize : Nat) : IO (Option Nat) := do
  for n in [0:numInst] do
    let x ← (Arbitrary.arbitrary : Gen α).run (n * maxSize / numInst)
    if !p x then return some (n + 1)
  return none

def report {α} [Arbitrary α] (name : String) (p : α → Bool) (trials := 100) : IO Unit := do
  IO.setRandSeed 20261128
  let mut hits : Array Nat := #[]
  for _ in [0:trials] do
    if let some n ← firstFail p 100 40 then hits := hits.push n
  let sorted := hits.qsort (· < ·)
  let med := if sorted.isEmpty then "-" else toString sorted[sorted.size / 2]!
  IO.println s!"{name}: found in {hits.size}/{trials} searches of 100 draws; median draws {med}"

abbrev In := List (Bool × Nat) × List Nat

/-- A clean program: every push at time 2j + 10 (on time if pushed when
written), pushes at least two instructions apart (so at least 4 t_clk apart
in time, above the pop rate). -/
def clean (g : List Nat) : List (Bool × Nat) :=
  (g.map fun k => (true, 0) :: List.replicate (1 + k % 3) (false, 0)).flatten

def search : IO Unit := do
  IO.println "-- upstream rules; property: every dispatch on time and none twice"
  IO.println "-- any program (queue order, pop rate, time stamps too close):"
  report "lead 0, steady time  " (goodRun (todayCfg) {lead := 0} : In → Bool)
  report "lead 10, steady time " (goodRun (todayCfg) {} : In → Bool)
  IO.println "-- clean program, one environment feature at a time:"
  report "steady time (none)   " (fun (x : List Nat × List Nat) => goodRun todayCfg {} (clean x.1, x.2))
  report "other queue pauses   " (fun (x : List Nat × List Nat) => goodRun todayCfg {xp := true} (clean x.1, x.2))
  report "time stops           " (fun (x : List Nat × List Nat) => goodRun todayCfg {stop := true} (clean x.1, x.2))
  report "time jumps           " (fun (x : List Nat × List Nat) => goodRun todayCfg {jump := true} (clean x.1, x.2))
  report "tready low (wave)    " (fun (x : List Nat × List Nat) => goodRun (todayCfg true) {rdy := true} (clean x.1, x.2))
  report "core reset (start)   " (fun (x : List Nat × List Nat) => goodRun todayCfg {rst := true} (clean x.1, x.2))
  report "core reset, stale    " (fun (x : List Nat × List Nat) =>
    noStaleDispatch (crun todayCfg (decodeProg {} (clean x.1)) (decodeEnv {rst := true} x.2)))
  report "core reset, stale, lab" (fun (x : List Nat × List Nat) =>
    noStaleDispatch (crun designCfg (decodeProg {} (clean x.1)) (decodeEnv {rst := true} x.2)))
  IO.println "-- lab rules: flag set exactly when a dispatch is late (proved), and no double dispatch"
  report "lab, all features    "
    (fun (x : In) =>
      let f : Feat := {lead := 0, stop := true, jump := true, rst := true, xp := true}
      let s := crun designCfg (decodeProg f x.1) (decodeEnv f x.2)
      s.r.flag == !(allOnTime s.r) && noDup s.r)
  report "lab wave, all        "
    (fun (x : In) =>
      let f : Feat := {lead := 0, stop := true, jump := true, rst := true, xp := true, rdy := true}
      let s := crun (designCfg true) (decodeProg f x.1) (decodeEnv f x.2)
      s.r.flag == !(allOnTime s.r) && noDup s.r)

/-! Replay vectors. -/

def rnd (lo hi : Nat) : IO Nat := IO.rand lo hi

/-- One random replay run: class, program (one entry per c_clk), env (per t_clk). -/
def genRun (ncyc : Nat) : IO (Nat × List (Option Int) × List Env) := do
  let cls ← rnd 0 2
  -- half the runs are clean programs: steady time, tready high, entries in
  -- time order at least 3 apart and at least 10 ahead (all on time)
  let clean := (← rnd 0 1) = 0
  let mut lastT : Int := -100
  let mut prog : Array (Option Int) := #[]
  let mut env : Array Env := #[]
  let mut t : Int := 0
  let mut pushes := 0
  let mut stopLeft := 0
  let mut rdyLeft := 0
  for n in [0:ncyc] do
    -- environment of t_clk cycle n
    let mut e := Env.run
    if clean then
      pure ()
    else if stopLeft > 0 then
      e := { e with ten := false, dt := 0 }; stopLeft := stopLeft - 1
    else
      let r ← rnd 0 99
      if r < 2 then
        stopLeft ← rnd 0 3
        e := { e with ten := false, dt := 0 }
      else if r < 3 then
        let j ← rnd 2 20
        e := { e with dt := j }
    if clean then
      pure ()
    else if rdyLeft > 0 then
      e := { e with rdy := false }; rdyLeft := rdyLeft - 1
    else
      let r ← rnd 0 99
      if r < 4 then
        rdyLeft ← rnd 0 5
        e := { e with rdy := false }
    env := env.push e
    -- core instruction for the c_clk cycle starting at even n
    if n % 2 = 0 then
      let r ← rnd 0 99
      if r < 30 && pushes < 12 && n + 40 < ncyc then
        let lead ← rnd 0 34
        let gap ← rnd 0 6
        let tm : Int := if clean then max (lastT + 3 + gap) (t + 10 + lead / 3) else max 0 (t + lead - 4)
        lastT := tm
        prog := prog.push (some tm)
        pushes := pushes + 1
      else prog := prog.push none
    t := t + e.dt
  return (cls, prog.toList, env.toList)

def replayCfg (cls : Nat) : Cfg := ⟨RCfg.design (cls = 2), 15, 100, true⟩

/-- Model's pops: (cycle, time_abs in that cycle), and the late flag at the end. -/
def expect (cls : Nat) (prog : List (Option Int)) (env : List Env) : List (Nat × Int) × Bool := Id.run do
  let c := replayCfg cls
  let mut s := CSt.init prog
  let mut pops : Array (Nat × Int) := #[]
  for v in env do
    let before := s.r.sent.length
    let cyc := s.cyc
    let ti := s.r.ti
    s := cstep c s v
    if s.r.sent.length > before then pops := pops.push (cyc, ti)
  return (pops.toList, s.r.flag)

def writeRuns (runs : List (Nat × List (Option Int) × List Env)) (dir : String) : IO Unit := do
  let mut vh := ""
  let mut eh := ""
  for ((cls, prog, env), k) in runs.zip (List.range runs.length) do
    let ncyc := env.length
    vh := vh ++ s!"RUN {k} {ncyc}\n"
    let progA := prog.toArray
    for (e, i) in env.zip (List.range env.length) do
      let ins := if i % 2 = 0 then progA.getD (i / 2) none else none
      let (we, tm) := match ins with | some t => (1, t) | none => (0, 0)
      vh := vh ++ s!"{if e.ten then 1 else 0} {e.dt} {if e.rdy then 1 else 0} {we} {cls} {tm} 0\n"
    let (pops, flag) := expect cls prog env
    eh := eh ++ s!"RUN {k} {cls}\n"
    for (cy, ti) in pops do eh := eh ++ s!"P {cy} {cls} {ti}\n"
    eh := eh ++ s!"END {if flag then 1 else 0}\n"
  IO.FS.writeFile (dir ++ "/vectors.txt") vh
  IO.FS.writeFile (dir ++ "/expected.txt") eh
  IO.println s!"wrote {runs.length} runs to {dir}"

def vectors (n seed : Nat) (dir : String) : IO Unit := do
  IO.setRandSeed seed
  let mut runs := #[]
  for _ in [0:n] do
    let ncyc ← rnd 120 200
    runs := runs.push (← genRun ncyc)
  writeRuns runs.toList dir

/-- The kept examples of LateBreak.lean that need no core-side events, as
replay runs: 0 on time, 1 too close, 2 pop rate, 3 queue order, 5 time stop,
6 time jump, 7 tready (wave), and 1-3 again on the data and wave ports. -/
def kept (dir : String) : IO Unit := do
  let mk (cls : Nat) (f : Feat) (p : List (Bool × Nat)) (e : List Nat) :=
    (cls, decodeProg f p, (decodeEnv f e).take 120)
  let onTime := [(true,0),(false,0),(true,0),(false,0),(true,0)]
  writeRuns [
    mk 0 {} onTime [], mk 1 {} onTime [], mk 2 {} onTime [],
    mk 0 {lead := 0} [(true, 0)] [], mk 0 {} [(true, 0), (true, 0)] [],
    mk 0 {} [(true, 10), (true, 0)] [],
    mk 0 {stop := true} [(true, 0), (false, 0)] [0,0,0,0,0,0,1],
    mk 0 {jump := true} [(true, 0), (false, 0)] [12],
    mk 2 {rdy := true} [(true, 0), (false, 0)] [0,0,0,0,0,0,3],
    mk 1 {lead := 0} [(true, 0)] [], mk 1 {} [(true, 0), (true, 0)] [], mk 1 {} [(true, 10), (true, 0)] [],
    mk 2 {lead := 0} [(true, 0)] [], mk 2 {} [(true, 0), (true, 0)] [], mk 2 {} [(true, 10), (true, 0)] []
  ] dir

def main (args : List String) : IO Unit := do
  match args with
  | ["search"] => search
  | ["vectors", n, seed, dir] => vectors n.toNat! seed.toNat! dir
  | ["kept", dir] => kept dir
  | _ => IO.println "usage: latesearch search | vectors N SEED DIR"
