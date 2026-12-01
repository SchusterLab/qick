/-
    lake exe player search [N [SEED]]   -- random search of properties (b), (c), (d), overlap
    lake exe player overlap N [SEED]    -- the overlap search alone
    lake exe player export N SEED FILE  -- N random runs with the model's results (JSON)
    lake exe player export N SEED FILE SPC PW F S OVERLAP_OK RF GW SW L KE PIPE FIFO DQ DLEAD LW LMIN CNOTICE
                                        -- the same with fixed build parameters and at most
                                        -- one start command per cycle (RTL replay)
-/
import QickPlayer.Gen
import QickPlayer.Overlap
open QickPlayer QickPlayer.Gen QickPlayer.Spec QickPlayer.Overlap

def pulsesOf (s : St) : List Ev := pulses s.log

/-- (b): compare the cycle model with the intended schedule. -/
def searchB (n : Nat) (fault : Bool) : IO Unit := do
  let mut okRuns := 0
  let mut faultRuns := 0
  let mut skipped := 0
  let mut kindAgree := 0
  let mut fails := 0
  let mut maxDelay := 0
  let mut maxEarly := 0
  let mut clean := 0
  let mut cleanFails := 0
  let mut slotRuns := 0
  let mut slotUnflagged := 0
  let mut timedRuns := 0
  for _ in [0:n] do
    let k ← randCase fault
    let s := k.run
    if k.inps.any (fun i => i.cmds.any (fun m => match m with | .slotAt _ _ _ => true | _ => false)) then
      timedRuns := timedRuns + 1
    -- rule 20: a late timed slot write always puts a slotLate record
    if let some a := (Hist.mk k.inps).slotFault k.c then
      slotRuns := slotRuns + 1
      if !s.log.any (fun r => match r with | .slotLate _ t => t = a | _ => false) then
        slotUnflagged := slotUnflagged + 1
    let ncyc := k.inps.length
    -- the converse: a run with no flag plays exactly the intended schedule
    if !s.flags.any then
      match idealS k.c k.tables.view k.inps with
      | .ok evs endT =>
        if endT + 2 ≤ ncyc then
          clean := clean + 1
          if pulsesOf s != evs then cleanFails := cleanFails + 1
      | .fault kd evs at_ =>
        if at_ + 50 ≤ ncyc then
          clean := clean + 1; cleanFails := cleanFails + 1
          if cleanFails ≤ 3 then IO.println s!"  FAIL (flag-free run, intended fault {repr kd} at {at_})"
        else if (pulsesOf s).take evs.length != evs then cleanFails := cleanFails + 1
      | .long => pure ()
    match idealS k.c k.tables.view k.inps with
    | .ok evs endT =>
      if endT + 2 ≤ ncyc then
        okRuns := okRuns + 1
        if s.flags.any || s.first.isSome || pulsesOf s != evs then
          fails := fails + 1
          if fails ≤ 3 then IO.println s!"  FAIL (fault-free schedule): flags {repr s.flags}"
      else skipped := skipped + 1
    | .fault kd evs at_ =>
      if at_ + 50 ≤ ncyc then
        faultRuns := faultRuns + 1
        let pre := (pulsesOf s).take evs.length
        if !s.flags.any || pre != evs then
          fails := fails + 1
          if fails ≤ 3 then IO.println s!"  FAIL (faulty schedule {repr kd} at {at_}): flags {repr s.flags}"
          if fails ≤ 1 then IO.FS.writeFile "fail.json" (k.json "fail")
        if (s.first.map (·.kind)) == some kd then kindAgree := kindAgree + 1
        if let some f := s.first then
          maxDelay := max maxDelay (f.t - at_)
          maxEarly := max maxEarly (at_ - f.t)
      else skipped := skipped + 1
    | .long => skipped := skipped + 1
  fails := fails + cleanFails + slotUnflagged
  IO.println s!"(b) {if fault then "fault-injecting" else "clean-biased"} tables: {n} draws; \
    {okRuns} fault-free schedules (no flag, pulses identical), {faultRuns} faulty schedules (flag set, \
    pulses identical up to the fault; first fault kind agrees in {kindAgree}; first flag at most \
    {maxDelay} cycles after and at most {maxEarly} before the intended fault's time), {skipped} skipped \
    (did not finish within the horizon); failures {fails}. Flag-free runs compared with the \
    intended schedule: {clean}, differing {cleanFails}. Runs with timed slot writes: {timedRuns}; \
    with a late one: {slotRuns}, without a slotLate record at its arrival: {slotUnflagged}"

/-- Never early, one start per cycle, on every random run. -/
def searchMisc (n : Nat) : IO Unit := do
  let mut fails := 0
  let mut lateStarts := 0
  let mut unprec := 0
  for i in [0:n] do
    let k ← randCase (i % 2 = 0)
    let ps := pulsesOf k.run
    let ts := ps.map (·.t)
    if !(ps.all fun e => e.sched ≤ e.t) || ts != ts.mergeSort (· < ·) || ts.eraseDups.length != ts.length then
      fails := fails + 1
    -- a late start is always preceded by a late fault of the expander or the dispatcher
    -- (a record other than a start) at an earlier cycle: the late bit is already set and
    -- the first fault already latched when the late start happens
    let early := (k.run.log.filter fun r => match r with | .pulse _ => false | _ => true).flatMap
      (Rec.faults k.c) |>.filter (·.kind = .late)
    for e in ps do
      if e.t ≠ e.sched then
        lateStarts := lateStarts + 1
        if !(early.any fun f => f.t < e.t) then unprec := unprec + 1
  IO.println s!"never early, at most one start per cycle, starts in order: {n} runs; failures {fails}"
  IO.println s!"late starts preceded by an earlier late fault of another record: {lateStarts} late starts, \
    {unprec} not preceded"

/-- (c): dense programs: every block packed (n = len, dt = 0..len-1), linked in a
cycle by fixed links and lookups whose bits are written every cycle. -/
def denseCase (ncyc : Nat) (cfg? : Option Cfg := none) (t0 : Nat := 0) : IO Case := do
  let c ← match cfg? with | some c => pure c | none => do pure { (← randCfg) with overlapOK := false }
  let nB ← rnd 1 3
  let nP ← rnd 1 3
  let mut ps := #[]
  for _ in [0:nP] do
    let p ← randPulse c false
    ps := ps.push { p with dur := .imm (← rnd 1 c.spc), toff := none }
  let mut es : Array Entry := #[]
  let mut bs : Array Block := #[]
  for i in [0:nB] do
    let fx ← if c.lw = 0 then pure true else chance 50
    -- a lookup block is at least dlead - kE cycles long (decided on time)
    -- a fixed block at least lmin (its successor is fetched in time)
    -- and every block at least 2 (one boundary per two cycles)
    let L ← if fx then rnd (max 2 c.lmin) (max 2 c.lmin + 4)
            else rnd (max 2 (c.dlead - c.kE)) (max 2 (c.dlead - c.kE) + 4)
    let start := es.size
    for j in [0:L] do es := es.push ⟨← rnd 0 (nP - 1), j, 0⟩
    let next ← if fx then pure (Next.fixed ((i + 1) % nB)) else do
      let kb ← rnd 1 (min 2 c.lw)
      let mut bits := []
      for _ in [0:kb] do bits := (← rnd 0 3) :: bits
      let mut tgt := []
      for _ in [0:2 ^ kb] do tgt := some (← rnd 0 (nB - 1)) :: tgt
      pure (Next.lookup bits tgt)
    bs := bs.push ⟨start, L, L, ← rnd 0 3, some (i % 3), next⟩
  let mut inps := #[]
  for t in [0:ncyc] do
    let mut bus := []
    for j in [0:4] do bus := (j, ← chance 50) :: bus
    let (c1, f1, v1, c2, s2, v2) := (← chance 3, ← rnd 0 2, ← rnd 0 255, ← chance 3, ← rnd 0 4, ← rnd 0 255)
    let cmds : List Cmd := (if t = t0 then [.start 0] else []) ++
      (if c1 then [.frame f1 v1] else []) ++ (if c2 then [.slot s2 v2] else [])
    inps := inps.push ({ cmds, bus } : Inp)
  return ⟨c, ps.toList, es.toList, bs.toList, nP, es.size, nB, inps.toList, ← randSteps c⟩

def searchC (n ncyc : Nat) : IO Unit := do
  let mut fails := 0
  for _ in [0:n] do
    let k ← denseCase ncyc
    let s := k.run
    if s.flags.any || (pulsesOf s).map (·.t) != List.range' k.c.cnotice (ncyc - k.c.cnotice) then
      fails := fails + 1
      if fails ≤ 2 then
        IO.println s!"  FAIL (c): {repr k.c}; first {repr s.first}; blocks {repr k.bs}"
        IO.println s!"  log near the fault: {repr ((s.log.filter fun r => match r with | .pulse _ => false | _ => true).take 12)}"
  IO.println s!"(c) dense programs: {n} runs of {ncyc} cycles, a pulse due every cycle; \
    runs without a start on every cycle or with a flag: {fails}"

/-- (d): change everything about one pulse except its frame fields; no other
pulse's start, frame or phase changes. Change one pulse's frame increment;
no pulse on another frame changes. -/
def perturb (p : Pulse) (c : Cfg) : IO Pulse := do
  let d ← rnd 1 (3 * c.spc)
  let fr ← rnd 0 (c.emask - 1)
  let keep := p.rampEnd ≠ .coherent
  return { p with freq := .imm (← rnd 0 (c.mask - 1)), phase := .imm (← rnd 0 (c.mask - 1)),
                  gain := .imm (← rnd 0 1000), env := ← rnd 0 7,
                  dur := if keep then p.dur else .imm d,
                  grate := .imm (← rnd 0 (2 ^ (c.gw + c.rf) - 1)),
                  frate := if keep then p.frate else .imm fr }

def searchD (n : Nat) : IO Unit := do
  let mut fails := 0
  let mut compared := 0
  for i in [0:n] do
    let k ← randCase (i % 2 = 0)
    if k.ps.isEmpty then continue
    let q ← rnd 0 (k.ps.length - 1)
    let pq := k.ps.getD q default
    let fq := pq.frame % k.c.nFrames
    -- phase at every sample of the pulse
    let key (e : Ev) := (e.t, e.addr, e.frame, (List.range (e.dur + 1)).map (e.phaseAt k.c))
    let a := pulsesOf k.run
    -- 1. other fields of pulse q
    let k1 := { k with ps := k.ps.set q (← perturb pq k.c) }
    let b := pulsesOf k1.run
    let formula (c : Cfg) (e : Ev) := e.phase == (e.freq * e.tAbs + e.frame + e.ph0) % c.mask
    if (a.filter (·.pulse ≠ q)).map key != (b.filter (·.pulse ≠ q)).map key
       || !(b.all (formula k.c)) || a.map (·.frame) != b.map (·.frame) then fails := fails + 1
    -- 2. frame increment of pulse q
    let k2 := { k with ps := k.ps.set q { pq with inc := .imm (← rnd 0 (k.c.mask - 1)) } }
    let d := pulsesOf k2.run
    let other (c : Cfg) (e : Ev) := e.pulse < k.nP && (k.ps.getD e.pulse default).frame % c.nFrames ≠ fq
    if (a.filter (other k.c)).map key != (d.filter (other k.c)).map key then fails := fails + 1
    compared := compared + a.length
  IO.println s!"(d) phase: {n} runs ({compared} pulses), each with two perturbations; failures {fails}"

/-- Faulty schedules where the model's first fault differs in kind from the
intended schedule's first fault: print a few, and count by pair. -/
def kinds (n : Nat) : IO Unit := do
  IO.setRandSeed 20261129
  let mut shown := 0
  for i in [0:n] do
    let k ← randCase (i % 2 = 1)
    let s := k.run
    match idealS k.c k.tables.view k.inps with
    | .fault kd _ at_ =>
      if at_ + 50 ≤ k.inps.length && (s.first.map (·.kind)) != some kd && shown < 12 then
        shown := shown + 1
        IO.println s!"intended {repr kd} at {at_}; model first {repr s.first}"
        if s.first.isNone then IO.println (k.json "x")
    | _ => pure ()

/-- Overlap search: make most programs pass the static check. Time offsets from slots are
removed and durations made immediate and at most the room before the next entry (for a
block's last entry: the block's end plus a random spill of up to two cycles); one pulse in
five gets one to SPC samples more than its room (an overlap the static check should see). -/
def fitCase (k : Case) : IO Case := do
  let c := k.c
  let tb := k.tables
  let mut room : Array Nat := Array.replicate k.ps.length 1000000
  for b in k.bs do
    let es := ents tb b
    let sp ← rnd 0 (2 * c.spc)
    for j in [0:es.length] do
      let e := es.getD j default
      let st := e.dt * c.spc + e.sub % c.spc
      let nx := match es[j+1]? with
        | some e' => e'.dt * c.spc + e'.sub % c.spc
        | none => b.len * c.spc + sp
      if e.pulse < room.size then room := room.set! e.pulse (min room[e.pulse]! (nx - st))
  let mut ps := #[]
  for i in [0:k.ps.length] do
    let p := k.ps.getD i default
    let r := room[i]!
    let d ← if (← chance 20) then do pure (r + (← rnd 1 c.spc)) else do pure (min r (← rnd 1 (3 * c.spc)))
    ps := ps.push { p with dur := .imm d, toff := none }
  return { k with ps := ps.toList }

/-- Samples each pulse drives under `owner`, counted sample by sample (pulses keyed by
their first sample, which is unique: starts strictly increase). -/
def ownedCounts (ps : List Ev) : List Nat := Id.run do
  let hi := ps.foldl (fun m e => max m (e.tAbs + e.dur)) 0
  let mut cnt : Array Nat := Array.replicate ps.length 0
  let keys := ps.map (·.tAbs)
  for n in [0:hi] do
    if let some (e, _) := owner ps n then
      match keys.idxOf? e.tAbs with
      | some j => cnt := cnt.set! j (cnt[j]! + 1)
      | none => pure ()
  return cnt.toList

def searchO (n : Nat) : IO Unit := do
  let mut runs := 0
  let mut cutRuns := 0
  let mut flagCut := 0        -- flag set <-> some pulse cut: disagreements
  let mut ownerRuns := 0
  let mut ownerFails := 0     -- owner (sample by sample) disagrees with played
  let mut acc := 0
  let mut accLook := 0        -- accepted runs that took a lookup
  let mut accOvl := 0         -- accepted runs with the overlap flag
  let mut accOvlNoLate := 0   -- ... and no late fault: a failure
  let mut accOvlLateFirst := 0
  let mut rej := 0
  let mut rejOvl := 0
  for i in [0:n] do
    let c := { (← randCfg) with overlapOK := false }
    let k0 ← randCase (i % 4 = 3) 60 400 (some c)
    let k ← if i % 4 = 3 then pure k0 else fitCase k0
    let s := k.run
    let ps := pulsesOf s
    runs := runs + 1
    let cut := played ps != ps.map (·.dur)
    if cut then cutRuns := cutRuns + 1
    if s.flags.overlap != cut then
      flagCut := flagCut + 1
      if flagCut ≤ 2 then IO.println s!"  FAIL flag/cut: flag {s.flags.overlap}, cut {cut}"
    if i % 4 = 0 then
      ownerRuns := ownerRuns + 1
      if ownedCounts ps != played ps then ownerFails := ownerFails + 1
    if staticOK k.c (Bnd.full k.c) k.tables then
      acc := acc + 1
      if s.log.any (fun r => match r with | .decide _ _ _ _ => true | _ => false) then accLook := accLook + 1
      if s.flags.overlap then
        accOvl := accOvl + 1
        if !s.flags.late then
          accOvlNoLate := accOvlNoLate + 1
          if accOvlNoLate ≤ 1 then IO.FS.writeFile "fail_overlap.json" (k.json "fail")
        else
          if (s.first.map (·.kind)) == some .late then accOvlLateFirst := accOvlLateFirst + 1
          -- the first late fault is no later than the first overlap fault
          let fs := allFaults k.c s.log
          let tO := (fs.filter (·.kind == .overlap)).map (·.t) |>.foldl min 1000000000
          let tL := (fs.filter (·.kind == .late)).map (·.t) |>.foldl min 1000000000
          if tO < tL then
            accOvlNoLate := accOvlNoLate + 1
            if accOvlNoLate ≤ 1 then IO.FS.writeFile "fail_overlap.json" (k.json "fail")
    else
      rej := rej + 1
      if s.flags.overlap then rejOvl := rejOvl + 1
  IO.println s!"overlap: {runs} runs, {cutRuns} with a pulse cut short; flag set <-> some pulse cut: \
    {flagCut} disagreements; sample-by-sample owner vs played: {ownerRuns} runs, {ownerFails} disagreements"
  IO.println s!"overlap, static check: {acc} accepted ({accLook} took a lookup), {accOvl} of them with \
    the overlap flag ({accOvlLateFirst} with late as the first fault), {accOvlNoLate} with the flag \
    and no late fault at or before the first overlap (failures); {rej} rejected, {rejOvl} of them flagged at run time"

def search (n : Nat) (seed : Nat := 20261129) : IO Unit := do
  IO.setRandSeed seed
  searchB n false
  searchB n true
  searchMisc n
  searchC (n / 10) 1000
  searchD n
  searchO n

def exportRuns (n seed : Nat) (file : String) (cfg? : Option Cfg := none) : IO Unit := do
  IO.setRandSeed seed
  let mut out := #[]
  -- with a fixed configuration (export for the RTL): at most one start command per cycle
  let one := cfg?.isSome
  for i in [0:n] do
    let k ← if i % 10 = 9 then denseCase 150 cfg? 0
            else randCase (i % 2 = 1) 60 140 cfg? one
    out := out.push (k.json s!"rand{i}")
  IO.FS.writeFile file (jl out.toList ++ "\n")
  IO.println s!"wrote {n} runs to {file}"

def main (args : List String) : IO Unit := do
  match args with
  | ["search"] => search 2000
  | ["search", n] => search n.toNat!
  | ["search", n, seed] => search n.toNat! seed.toNat!
  | ["kinds", n] => kinds n.toNat!
  | ["overlap", n] => do IO.setRandSeed 20261130; searchO n.toNat!
  | ["overlap", n, seed] => do IO.setRandSeed seed.toNat!; searchO n.toNat!
  | ["export", n, seed, file] => exportRuns n.toNat! seed.toNat! file
  | ["export", n, seed, file, spc, pw, nF, nS, ovl, rf, gw, sw, nL, ke, pp, ff, dq, dl, lw, lm, cn] =>
    -- fixed build parameters, one start command per cycle: runs for the RTL replay
    exportRuns n.toNat! seed.toNat! file (some
      { spc := spc.toNat!, pw := pw.toNat!, nFrames := nF.toNat!, nSlots := nS.toNat!,
        overlapOK := ovl = "1", rf := rf.toNat!, gw := gw.toNat!, sw := sw.toNat!,
        nLevels := nL.toNat!, kE := ke.toNat!, pipe := pp.toNat!, fifo := ff.toNat!, dq := dq.toNat!,
        dlead := dl.toNat!, lw := lw.toNat!, lmin := lm.toNat!, cnotice := cn.toNat! })
  | _ => IO.println "usage: player search [N] | player export N SEED FILE \
      [SPC PW F S OVERLAP_OK RF GW SW L KE PIPE FIFO DQ DLEAD LW LMIN CNOTICE]"
