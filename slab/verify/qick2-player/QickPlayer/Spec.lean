/-
The intended schedule, written without the cycle machine: unfold each start
command's chain of blocks in scheduled time, as a reader of the proposal
would. Used by the random search for property (b):

* if the intended schedule has no fault, the cycle model raises no flag and
  its pulse starts are exactly the intended ones (all fields);
* if it has a fault, the cycle model raises a flag.

`ideal` stops at the first fault (what happens after a fault is the cycle
model's business, and is only required to be flagged).

Intended rules (same as Model.lean, stated on scheduled times only):
* command j (time T, block b), sent at cycle a: T >= a + cnotice (a `start`
  command has T = a + cnotice); it starts its chain at T; the previous chain must
  have ended (scheduled) at or before T;
* iteration of block b at base B: entry k starts at S = B + dt + toff (slot
  values as written at or before B - kE); starts strictly increase over the whole
  run; the last start of an iteration is before B + len and len >= 2 (one boundary per
  two cycles); a command does not start in the cycle after the previous chain's end;
* the iteration ends at B + len; then the next iteration, or the next block
  at B + len; a lookup is decided at B + len - dlead (late if that is before
  B - kE, i.e. len + kE < dlead): it reads each bit's latest write at or before then,
  which must be valid from a cycle >= B - kE; a fixed or loop link out of a block
  with len < lmin is late (its successor is fetched during the block);
* frames: a frame write at cycle T applies to pulses at S >= T; increments
  apply in start order;
* overlap: a start sample before the end of earlier pulses, unless allowed.
-/
import QickPlayer.Model

namespace QickPlayer.Spec
open QickPlayer

/-- Input history as functions of time. -/
structure Hist where
  inps : List Inp

def Hist.cmdsAt (h : Hist) (t : Nat) : List Cmd := (h.inps.getD t default).cmds

/-- Timed slot writes in time: (cycle it takes effect T - kE, slot, value), for those
sent in time (T >= arrival + kE), in arrival order. -/
def Hist.timed (c : Cfg) (h : Hist) : List (Nat × Nat × Nat) :=
  (List.range h.inps.length).flatMap fun a =>
    (h.cmdsAt a).filterMap fun
      | .slotAt i v T => if a + c.kE ≤ T then some (T - c.kE, i % c.nSlots, v % c.smask) else none
      | _ => none

/-- Slot value at time X (last write in effect at or before X): an untimed write takes
effect at arrival, a timed one at T - kE (after the untimed writes of that cycle); a
late timed write (a fault) at arrival. -/
def Hist.slotAt (c : Cfg) (h : Hist) (X : Nat) : Nat → Nat := Id.run do
  let tw := h.timed c
  let mut sl : Nat → Nat := fun _ => 0
  for t in [0:X+1] do
    for cm in h.cmdsAt t do
      match cm with
      | .slot i v => sl := upd sl (i % c.nSlots) (v % c.smask)
      | .slotAt i v T => if T < t + c.kE then sl := upd sl (i % c.nSlots) (v % c.smask)
      | _ => pure ()
    for (e, i, v) in tw do
      if e = t then sl := upd sl i v
  return sl

/-- The first cycle with a late timed slot write (rule 20): it arrives after T - kE, or
while an earlier timed write of the same slot is still held (not yet at its T - kE). -/
def Hist.slotFault (c : Cfg) (h : Hist) : Option Nat := Id.run do
  let mut held : List (Nat × Nat) := []   -- (slot, effect cycle)
  for a in [0:h.inps.length] do
    for cm in h.cmdsAt a do
      match cm with
      | .slotAt i _ T =>
        let j := i % c.nSlots
        if T < a + c.kE || held.any (fun x => x.1 = j && a ≤ x.2) then return some a
        held := (j, T - c.kE) :: held
      | _ => pure ()
  return none

/-- Latest write of a bus bit at or before D: (value, cycle). -/
def Hist.busAt (h : Hist) (bit D : Nat) : Option (Bool × Nat) := Id.run do
  let mut r : Option (Bool × Nat) := none
  for t in [0:D+1] do
    for w in (h.inps.getD t default).bus do
      if w.1 = bit then r := some (w.2, t)
  return r

/-- Start commands: arrival, time, block. -/
def Hist.starts (c : Cfg) (h : Hist) : List (Nat × Nat × Nat) :=
  (List.range h.inps.length).flatMap fun t =>
    (h.cmdsAt t).filterMap fun
      | .start b => some (t, t + c.cnotice, b)
      | .startAt b T => some (t, T, b)
      | _ => none

def Hist.frameSets (h : Hist) : List (Nat × Nat × Nat) :=
  (List.range h.inps.length).flatMap fun t =>
    (h.cmdsAt t).filterMap fun | .frame f v => some (t, f, v) | _ => none

inductive Out where
  | ok    (evs : List Ev) (endT : Nat)
  | fault (k : Kind) (evs : List Ev) (at_ : Nat)
  /-- Did not finish within the fuel. -/
  | long
deriving Repr, Inhabited

structure IS where
  evs    : List Ev
  /-- Last start, if any. -/
  lastS  : Option Nat
  busy   : Nat
  frames : Nat → Nat
  /-- Frame writes not yet applied. -/
  fsets  : List (Nat × Nat × Nat)
  /-- Loop counters and accumulated slot steps. -/
  cnt    : Nat → Nat
  acc    : Nat → Nat → Nat

def IS.bump (c : Cfg) (v : View) (s : IS) (l : Nat) : IS :=
  { s with cnt := upd s.cnt l (s.cnt l + 1),
           acc := fun i j => if j = l then (s.acc i j + v.step i j) % c.smask else s.acc i j }

def IS.clear (s : IS) (l : Nat) : IS :=
  { s with cnt := upd s.cnt l 0, acc := fun i j => if j = l then 0 else s.acc i j }

/-- Slot values at a block iteration that starts at B. -/
def snapAt (c : Cfg) (h : Hist) (s : IS) (B : Nat) (i : Nat) : Nat :=
  ((List.range c.nLevels).foldl (fun a j => a + s.acc i j) (h.slotAt c (B - c.kE) i)) % c.smask

def applyFrames (c : Cfg) (s : IS) (S : Nat) : IS :=
  let now := s.fsets.takeWhile (fun x => x.1 ≤ S)
  let rest := s.fsets.dropWhile (fun x => x.1 ≤ S)
  { s with frames := now.foldl (fun fr x => upd fr (x.2.1 % c.nFrames) (x.2.2 % c.mask)) s.frames,
           fsets := rest }

/-- One iteration's entries. Returns the new state, or a fault. -/
def entries (c : Cfg) (v : View) (h : Hist) (b : Nat) (blk : Block) (B : Nat) :
    IS → Nat → Nat → Except (Kind × Nat) IS
  | s, _, 0 => .ok s
  | s, k, fuel + 1 =>
    if blk.n ≤ k then .ok s else
    let a := blk.start + k
    match v.entry a with
    | none => .error (.underrun, B)
    | some e =>
      match v.pulse e.pulse with
      | none => .error (.underrun, B)
      | some p =>
        let snap := snapAt c h s B
        let S := B + e.dt + toffOf c snap p
        if (match s.lastS with | some l => decide (S ≤ l) | none => false) then .error (.late, S) else
        if B + blk.len ≤ S then .error (.late, S) else
        let s := applyFrames c s S
        let get := Src.get snap c.nSlots
        let fi := p.frame % c.nFrames
        let inc := get p.inc
        let f0 := s.frames fi
        let fb := if p.when = .before then (f0 + inc) % c.mask else f0
        let fa := if p.when = .after then (fb + inc) % c.mask else fb
        let dur := get p.dur
        let frate := get p.frate % c.emask
        let sub := e.sub % c.spc
        let tAbs := S * c.spc + sub
        let q := rampEndQ c p.rampEnd frate dur tAbs
        if tAbs < s.busy ∧ c.overlapOK = false then .error (.overlap, S) else
        let fr := get p.freq % c.mask
        let ph0 := get p.phase
        let ev : Ev := ⟨S, S, sub, b, a, e.pulse, fr, (fr * tAbs + fb + ph0) % c.mask, get p.gain,
                        p.env, dur, frate, toSigned (c.gw + c.rf) (get p.grate), q, fb, ph0, tAbs, s.busy⟩
        let s' : IS := { s with evs := s.evs ++ [ev], lastS := some S, busy := max s.busy (tAbs + dur),
                                frames := upd s.frames fi ((fa + q) % c.mask) }
        entries c v h b blk B s' (k + 1) fuel

def bitsAt (h : Hist) (B D : Nat) : List Nat → Nat × Bool
  | [] => (0, true)
  | j :: js =>
    let (x, ok) := bitsAt h B D js
    match h.busAt j D with
    | some (val, w) => if B ≤ w then ((if val then 1 else 0) + 2 * x, ok) else (2 * x, false)
    | none => (2 * x, false)

/-- A chain from block b at base B, iteration `it`. Returns state and end time. -/
def chain (c : Cfg) (v : View) (h : Hist) : Nat → IS → Nat → Nat → Nat → Except (Option (Kind × Nat)) (IS × Nat)
  | 0, _, _, _, _ => .error none
  | fuel + 1, s, b, B, it =>
    match v.block b with
    | none => .error (some (.underrun, B))
    | some blk =>
      -- one boundary per two cycles (rule 18): an iteration shorter than 2 is late
      if blk.len < 2 then .error (some (.late, B + blk.len)) else
      match entries c v h b blk B s 0 (blk.n + 1) with
      | .error k => .error (some k)
      | .ok s =>
        let D := B + blk.len
        if it + 1 < blk.reps then
          let s := match blk.lvl with | some l => s.bump c v (l % c.nLevels) | none => s
          chain c v h fuel s b D (it + 1) else
        let s := match blk.lvl with | some l => s.clear (l % c.nLevels) | none => s
        match blk.next with
        | .stop => .ok (s, D)
        | .fixed b' =>
          -- the successor is fetched in the block's last iteration: at least lmin cycles
          if blk.len < c.lmin then .error (some (.late, D)) else
          chain c v h fuel s b' D 0
        | .lookup bits tgt =>
          if blk.len + c.kE < c.dlead then .error (some (.late, B - c.kE)) else
          let Td := D - c.dlead
          let (x, ok) := bitsAt h (B - c.kE) Td (bits.take (min c.lw 4))
          if !ok then .error (some (.stale, Td)) else
          match tgt[x]? with
          | none => .error (some (.underrun, D))
          | some none => .ok (s, D)
          | some (some b') => chain c v h fuel s b' D 0
        | .loop l n body exit =>
          if blk.len < c.lmin then .error (some (.late, D)) else
          let l := l % c.nLevels
          if s.cnt l + 1 < n then chain c v h fuel (s.bump c v l) body D 0 else
          match exit with
          | none => .ok (s.clear l, D)
          | some b' => chain c v h fuel (s.clear l) b' D 0

def ideal (c : Cfg) (v : View) (inps : List Inp) (fuel : Nat := 200) : Out := Id.run do
  let h : Hist := ⟨inps⟩
  let mut s : IS := ⟨[], none, 0, fun _ => 0, h.frameSets, fun _ => 0, fun _ _ => 0⟩
  let mut free := 0
  let mut prevEnd : Option Nat := none
  for (a, T, b) in h.starts c do
    if T < a + c.cnotice then return .fault .late s.evs a
    if T < free then return .fault .late s.evs T
    -- a start in the cycle after the previous chain's end waits a cycle (rule 18)
    if prevEnd.map (· + 1) = some T then return .fault .late s.evs T
    match chain c v h fuel { s with cnt := fun _ => 0, acc := fun _ _ => 0 } b T 0 with
    | .error none => return .long
    | .error (some (k, at_)) => return .fault k s.evs at_
    | .ok (s', e) => s := s'; free := e; prevEnd := some e
  return .ok s.evs free

/-- The intended schedule with the timed slot writes' rule: the earlier of a chain fault
and a late slot write (the pulses before it are those intended). -/
def idealS (c : Cfg) (v : View) (inps : List Inp) (fuel : Nat := 200) : Out :=
  let h : Hist := ⟨inps⟩
  match h.slotFault c, ideal c v inps fuel with
  | none, o => o
  | some a, .ok evs _ => .fault .late (evs.filter (·.t < a)) a
  -- the pulses intended up to the earlier fault; after a late slot write they need not be
  -- the cycle model's (even if a chain fault comes first: `ideal` keeps the whole of an
  -- earlier chain)
  | some a, .fault k evs at_ => if at_ ≤ a then .fault k (evs.filter (·.t < a)) at_
                                else .fault .late (evs.filter (·.t < a)) a
  | some _, .long => .long

end QickPlayer.Spec
