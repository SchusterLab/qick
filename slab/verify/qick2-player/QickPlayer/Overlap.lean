/-
The overlap rule (the lab head, 2026-11-30: "overlapping pulses should raise an error
(probably a good property for the prover)"). Statement and choices:
`slab/notes/qick2-player-model.md`, rule 6.

* The output rule, newer wins (`played`, `owner`): a pulse start ends whatever the tone
  is playing; a cut pulse is never resumed and nothing is summed.
* On the cycle model: with the overlap flag clear, every pulse plays all its samples
  (`overlap_clear_plays_all`); a pulse cut short always sets the flag
  (`cut_sets_overlap`).
* The static check (`staticOK`): on the intended schedule of every path through the
  block graph (every branch outcome, every loop count, every restart by a command, any
  delay at a boundary, any slot values within the compiler's bounds), consecutive pulses
  never overlap (`static_no_overlap`).

No sorry, no native_decide.
-/
import QickPlayer.Proofs

namespace QickPlayer.Overlap
open QickPlayer

/-! ## The output rule: newer wins -/

/-- Samples each pulse of a tone plays, pulses in start order: from its first sample
until its end or the next pulse's first sample, whichever is first. -/
def played : List Ev → List Nat
  | a :: b :: l => min a.dur (b.tAbs - a.tAbs) :: played (b :: l)
  | [a] => [a.dur]
  | [] => []

/-- The pulse that drives absolute sample n, and n's index in it: the last pulse started
at or before n, if n is before its end; `none` = the tone is idle. -/
def owner (l : List Ev) (n : Nat) : Option (Ev × Nat) :=
  match (l.filter (fun e => decide (e.tAbs ≤ n))).getLast? with
  | some e => if n < e.tAbs + e.dur then some (e, n - e.tAbs) else none
  | none => none

theorem played_full (l : List Ev)
    (h1 : l.Pairwise (fun a b => a.tAbs + a.dur ≤ b.prevEnd))
    (h2 : ∀ e ∈ l, e.prevEnd ≤ e.tAbs) : played l = l.map (·.dur) := by
  induction l with
  | nil => rfl
  | cons a t ih =>
    cases t with
    | nil => rfl
    | cons b t =>
      have hab : a.tAbs + a.dur ≤ b.prevEnd := List.rel_of_pairwise_cons h1 (by simp)
      have hb : b.prevEnd ≤ b.tAbs := h2 b (by simp)
      have ih' := ih (List.Pairwise.of_cons h1) (fun e he => h2 e (List.mem_cons_of_mem _ he))
      simp only [played, List.map_cons] at ih' ⊢
      rw [ih']
      congr 1
      omega

/-! ## `busy`: the end of the pulses started so far -/

theorem applyCmd_busy (c : Cfg) (s : Core) (m : Cmd) : (applyCmd c s m).busy = s.busy := by
  cases m <;> simp only [applyCmd] <;> (try split) <;> rfl

theorem applySlots_busy (c : Cfg) (s : Core) : (applySlots c s).busy = s.busy := by
  simp only [applySlots]
  generalize List.range c.nSlots = l
  induction l generalizing s with
  | nil => rfl
  | cons i l ih => rw [List.foldl_cons, ih]; split <;> (try split) <;> rfl

theorem applyInp_busy (c : Cfg) (s : Core) (i : Inp) : (applyInp c s i).busy = s.busy := by
  simp only [applyInp]
  have hb : ∀ (l : List (Nat × Bool)) (s : Core), (l.foldl applyBus s).busy = s.busy := by
    intro l; induction l with
    | nil => intro s; rfl
    | cons w l ih => intro s; rw [List.foldl_cons, ih]; rfl
  have hc : ∀ (l : List Cmd) (s : Core), (l.foldl (applyCmd c) s).busy = s.busy := by
    intro l; induction l with
    | nil => intro s; rfl
    | cons w l ih => intro s; rw [List.foldl_cons, ih, applyCmd_busy]
  rw [applySlots_busy, hc, hb]

@[simp] theorem bump_busy (c : Cfg) (v : View) (s : Core) (l : Nat) : (bump c v s l).busy = s.busy := rfl
@[simp] theorem clear_busy (s : Core) (l : Nat) : (clear s l).busy = s.busy := rfl
@[simp] theorem lvlStep_busy (c : Cfg) (v : View) (s : Core) (o) : (lvlStep c v s o).busy = s.busy := by
  cases o <;> rfl
@[simp] theorem lvlReset_busy (c : Cfg) (s : Core) (o) : (lvlReset c s o).busy = s.busy := by
  cases o <;> rfl
@[simp] theorem enter_busy (c : Cfg) (v : View) (s : Core) (b B : Nat) :
    (enter c v s b B).1.busy = s.busy := by
  unfold enter; split <;> rfl
@[simp] theorem target_busy (c : Cfg) (v : View) (s : Core) (b D : Nat) (tg) :
    (target c v s b D tg).1.busy = s.busy := by
  unfold target; split <;> simp

theorem afterLast_busy (c : Cfg) (v : View) (s : Core) (r : Run) (D : Nat) :
    (afterLast c v s r D).1.busy = s.busy := by
  unfold afterLast; split
  · rfl
  · simp
  · split <;> simp
  · split <;> simp

theorem phaseA_busy (c : Cfg) (v : View) (s : Core) : (phaseA c v s).1.busy = s.busy := by
  unfold phaseA
  split
  · rfl
  · split
    · split
      · simp
      · simp [afterLast_busy]
    · rfl

theorem startCmd_busy (c : Cfg) (v : View) (s : Core) : (startCmd c v s).1.busy = s.busy := by
  unfold startCmd; split
  · split
    · simp
    · rfl
  · rfl

theorem phaseB_busy (c : Cfg) (v : View) (s : Core) : (phaseB c v s).1.busy = s.busy := by
  simp only [phaseB]; exact startCmd_busy ..

theorem phaseD_busy (c : Cfg) (s : Core) : (phaseD c s).1.busy = s.busy := by
  unfold phaseD; split
  · rfl
  · split
    · split
      · rfl
      · split <;> rfl
    · rfl

theorem emit_busy (c : Cfg) (v : View) (s : Core) (d : Desc) : (emit c v s d).1.busy = s.busy := by
  unfold emit; dsimp only; split
  · rfl
  · split
    · rfl
    · rfl

theorem phaseC_busy (c : Cfg) (v : View) (s : Core) : (phaseC c v s).1.busy = s.busy := by
  unfold phaseC; split
  · split
    · rw [emit_busy]
    · rfl
  · rfl

/-- The dispatcher: no start leaves `busy` alone; a start records the old `busy` as its
`prevEnd` and extends `busy` to its own end. -/
theorem phaseP_busy (c : Cfg) (s : Core) :
    (pulses (phaseP c s).2 = [] ∧ (phaseP c s).1.busy = s.busy) ∨
    ∃ e, pulses (phaseP c s).2 = [e] ∧ e.prevEnd = s.busy ∧
      (phaseP c s).1.busy = max s.busy (e.tAbs + e.dur) := by
  unfold phaseP; dsimp only
  split
  · split
    · split
      · split
        · right; exact ⟨_, rfl, rfl, rfl⟩
        · left; exact ⟨rfl, rfl⟩
      · left; exact ⟨rfl, rfl⟩
    · split
      · split <;> (left; exact ⟨rfl, rfl⟩)
      · left; exact ⟨rfl, rfl⟩
  · split
    · split <;> (left; exact ⟨rfl, rfl⟩)
    · left; exact ⟨rfl, rfl⟩

theorem cstep_busy (c : Cfg) (v : View) (s : Core) (i : Inp) :
    (pulses (cstep c v s i).2 = [] ∧ (cstep c v s i).1.busy = s.busy) ∨
    ∃ e, pulses (cstep c v s i).2 = [e] ∧ e.prevEnd = s.busy ∧
      (cstep c v s i).1.busy = max s.busy (e.tAbs + e.dur) := by
  have hs := shorts_recs c s i
  have ha := phaseA_recs c v (applyInp c s i)
  have hb := phaseB_recs c v (phaseA c v (applyInp c s i)).1
  have hd := phaseD_recs c (phaseB c v (phaseA c v (applyInp c s i)).1).1
  have hc := phaseC_recs c v (phaseD c (phaseB c v (phaseA c v (applyInp c s i)).1).1).1
  have hp := phaseP_busy c (phaseC c v (phaseD c (phaseB c v (phaseA c v (applyInp c s i)).1).1).1).1
  have hbusy : (phaseC c v (phaseD c (phaseB c v (phaseA c v (applyInp c s i)).1).1).1).1.busy = s.busy := by
    rw [phaseC_busy, phaseD_busy, phaseB_busy, phaseA_busy, applyInp_busy]
  rw [hbusy] at hp
  simp only [pulses] at hs ha hb hd hc hp
  simp only [cstep, pulses, List.filterMap_append, hs, ha, hb, hd, hc, List.nil_append]
  exact hp

/-- Every pulse ends at or before `busy`, and the `prevEnd` of a pulse is at or after the
end of every earlier pulse. -/
def OvInv (s : St) : Prop :=
  (∀ e ∈ pulses s.log, e.tAbs + e.dur ≤ s.core.busy) ∧
  (pulses s.log).Pairwise (fun a b => a.tAbs + a.dur ≤ b.prevEnd)

theorem ovInv_init (c : Cfg) : OvInv (St.init c) := by
  simp [OvInv, St.init, pulses]

theorem ovInv_step (c : Cfg) (v : View) (s : St) (i : Inp) (h : OvInv s) : OvInv (step c v s i) := by
  obtain ⟨h1, h2⟩ := h
  simp only [OvInv, step, note]
  have hp : pulses (s.log ++ (cstep c v s.core i).2) = pulses s.log ++ pulses (cstep c v s.core i).2 := by
    simp [pulses, List.filterMap_append]
  rw [hp]
  rcases cstep_busy c v s.core i with ⟨hr, hb⟩ | ⟨e, hr, he, hb⟩
  · rw [hr, List.append_nil, hb]; exact ⟨h1, h2⟩
  · rw [hr, hb]
    refine ⟨?_, ?_⟩
    · intro x hx
      rcases List.mem_append.1 hx with hx | hx
      · have := h1 x hx; omega
      · simp at hx; subst hx; omega
    · rw [List.pairwise_append]
      refine ⟨h2, by simp, ?_⟩
      intro a ha b hb; simp at hb; subst hb
      rw [he]; exact h1 a ha

theorem ovInv_run (c : Cfg) (tb : Tables) (is : List Inp) : OvInv (run c tb is) := by
  simp only [run]
  suffices ∀ s, OvInv s → OvInv (is.foldl (step c tb.view) s) from this _ (ovInv_init c)
  induction is with
  | nil => intro s h; exact h
  | cons i is ih => intro s h; exact ih _ (ovInv_step c _ s i h)

theorem mem_pulses (e : Ev) (l : List Rec) : e ∈ pulses l ↔ Rec.pulse e ∈ l := by
  simp only [pulses, List.mem_filterMap]
  constructor
  · rintro ⟨r, hr, he⟩
    cases r <;> simp [Rec.ev?] at he
    subst he; exact hr
  · intro h; exact ⟨_, h, rfl⟩

/-- THE RUN-TIME RULE. With the overlap flag clear, every pulse the player started plays
all its samples: no start came before the end of an earlier pulse of the tone, so under
the newer-wins output rule nothing was cut. -/
theorem overlap_clear_plays_all (c : Cfg) (tb : Tables) (is : List Inp)
    (ho : c.overlapOK = false) (hf : (run c tb is).flags.overlap = false) :
    played (pulses (run c tb is).log) = (pulses (run c tb is).log).map (·.dur) := by
  obtain ⟨_, h2⟩ := ovInv_run c tb is
  refine played_full _ h2 ?_
  intro e he
  have hfl := (flags_iff c tb is).2.1
  have hov := overlap_fault_iff c (run c tb is).log
  refine Nat.le_of_not_lt (fun hlt => ?_)
  have : (run c tb is).flags.overlap = true :=
    hfl.2 (hov.2 ⟨ho, e, (mem_pulses e _).1 he, hlt⟩)
  rw [hf] at this; cases this

/-- The same, read the other way: a pulse cut short by the next start always sets the
sticky overlap flag. -/
theorem cut_sets_overlap (c : Cfg) (tb : Tables) (is : List Inp) (ho : c.overlapOK = false)
    (hcut : played (pulses (run c tb is).log) ≠ (pulses (run c tb is).log).map (·.dur)) :
    (run c tb is).flags.overlap = true := by
  cases h : (run c tb is).flags.overlap
  · exact absurd (overlap_clear_plays_all c tb is ho h) hcut
  · rfl

/-! ## The static check -/

/-- Bounds (inclusive) the compiler knows for slot values; `Bnd.full` assumes nothing
beyond the slot width. -/
structure Bnd where
  lo : Nat → Nat
  hi : Nat → Nat

def Bnd.full (c : Cfg) : Bnd := ⟨fun _ => 0, fun _ => c.smask - 1⟩

/-- A slot snapshot within the bounds. -/
def Bnd.holds (bd : Bnd) (sl : Nat → Nat) : Prop := ∀ i, bd.lo i ≤ sl i ∧ sl i ≤ bd.hi i

def srcHi (c : Cfg) (bd : Bnd) : Src → Nat
  | .imm v => v
  | .slot i => bd.hi (i % c.nSlots)

def toffLo (c : Cfg) (bd : Bnd) (p : Pulse) : Nat :=
  match p.toff with
  | none => 0
  | some i => bd.lo (i % c.nSlots)

def toffHi (c : Cfg) (bd : Bnd) (p : Pulse) : Nat :=
  match p.toff with
  | none => 0
  | some i => bd.hi (i % c.nSlots)

/-- Earliest first sample of entry e, in samples from its iteration's start. -/
def entLo (c : Cfg) (bd : Bnd) (tb : Tables) (e : Entry) : Nat :=
  (e.dt + toffLo c bd (tb.pulses e.pulse)) * c.spc + e.sub % c.spc

/-- Latest end (first sample after the pulse) of entry e, from its iteration's start. -/
def entHi (c : Cfg) (bd : Bnd) (tb : Tables) (e : Entry) : Nat :=
  (e.dt + toffHi c bd (tb.pulses e.pulse)) * c.spc + e.sub % c.spc +
    srcHi c bd (tb.pulses e.pulse).dur

def ents (tb : Tables) (b : Block) : List Entry :=
  (List.range b.n).map fun k => tb.sched (b.start + k)

/-- Within an iteration, each entry ends (at the latest) before the next begins (at the
earliest). -/
def inner (c : Cfg) (bd : Bnd) (tb : Tables) : List Entry → Bool
  | a :: b :: l => decide (entHi c bd tb a ≤ entLo c bd tb b) && inner c bd tb (b :: l)
  | _ => true

/-- How far a block's last pulse may run past the end of its iteration (0 if empty). -/
def spill (c : Cfg) (bd : Bnd) (tb : Tables) (b : Block) : Nat :=
  match (ents tb b).getLast? with
  | some e => entHi c bd tb e - b.len * c.spc
  | none => 0

/-- How far into an iteration of b an earlier pulse may run: to b's first pulse, or
through the whole iteration if b is empty. -/
def admit (c : Cfg) (bd : Bnd) (tb : Tables) (b : Block) : Nat :=
  match (ents tb b).head? with
  | some e => entLo c bd tb e
  | none => b.len * c.spc

/-- Lookup index width as the model reads it. -/
def lkW (c : Cfg) (bits : List Nat) : Nat := min bits.length (min c.lw 4)

/-- Blocks that may follow an iteration of block b (another repeat, or any branch). -/
def succs (c : Cfg) (b : Nat) (blk : Block) : List Nat :=
  (if 1 < blk.reps then [b] else []) ++
  match blk.next with
  | .stop => []
  | .fixed b' => [b']
  | .lookup bits tgt => if c.lw = 0 then [] else (tgt.take (2 ^ lkW c bits)).filterMap id
  | .loop _ _ body exit => body :: exit.toList

/-- The chain may stop after b (then only a later command starts another). -/
def mayStop (c : Cfg) (blk : Block) : Bool :=
  match blk.next with
  | .stop => true
  | .fixed _ => false
  | .lookup bits tgt =>
    c.lw = 0 || decide (tgt.length < 2 ^ lkW c bits) || (tgt.take (2 ^ lkW c bits)).contains none
  | .loop _ _ _ exit => exit.isNone

/-- Everything a block refers to is loaded (else the run has an underrun, a fault). -/
def refsOK (c : Cfg) (tb : Tables) (b : Nat) (blk : Block) : Bool :=
  (List.range blk.n).all (fun k => decide (blk.start + k < tb.nS) &&
    decide ((tb.sched (blk.start + k)).pulse < tb.nP)) &&
  (succs c b blk).all (fun j => decide (j < tb.nB))

/-- THE STATIC CHECK, per loaded block: no overlap inside an iteration; the last pulse's
spill fits before the first pulse of every possible successor (through it, if empty);
no spill out of a block after which the chain may stop. -/
def blockOK (c : Cfg) (bd : Bnd) (tb : Tables) (b : Nat) : Bool :=
  let blk := tb.blocks b
  inner c bd tb (ents tb blk) &&
  (succs c b blk).all (fun j => decide (spill c bd tb blk ≤ admit c bd tb (tb.blocks j))) &&
  (!mayStop c blk || spill c bd tb blk == 0) &&
  refsOK c tb b blk

def staticOK (c : Cfg) (bd : Bnd) (tb : Tables) : Bool :=
  (List.range tb.nB).all (blockOK c bd tb)

/-! ### The intended schedule of a path through the block graph -/

/-- One iteration: block, scheduled start (cycles), slot snapshot. -/
structure It where
  b  : Nat
  B  : Nat
  sl : Nat → Nat

/-- The pulses of an iteration on its scheduled times: (first sample, duration). -/
def itPulses (c : Cfg) (tb : Tables) (x : It) : List (Nat × Nat) :=
  (ents tb (tb.blocks x.b)).map fun e =>
    ((x.B + e.dt + toffOf c x.sl (tb.pulses e.pulse)) * c.spc + e.sub % c.spc,
     Src.get x.sl c.nSlots (tb.pulses e.pulse).dur)

/-- y may follow x: not before x's end, and either a successor of x's block, or any block
when x's chain may stop (a later command). -/
def Follows (c : Cfg) (tb : Tables) (x y : It) : Prop :=
  x.B + (tb.blocks x.b).len ≤ y.B ∧
  (y.b ∈ succs c x.b (tb.blocks x.b) ∨ mayStop c (tb.blocks x.b) = true)

def PathOK (c : Cfg) (tb : Tables) : It → List It → Prop
  | _, [] => True
  | x, y :: l => Follows c tb x y ∧ PathOK c tb y l

/-- Each pulse starts at or after F, and at or after the previous one's end. -/
def okFrom : Nat → List (Nat × Nat) → Prop
  | _, [] => True
  | F, (s, d) :: l => F ≤ s ∧ okFrom (s + d) l

def endFrom : Nat → List (Nat × Nat) → Nat
  | F, [] => F
  | _, (s, d) :: l => endFrom (s + d) l

theorem okFrom_append (F : Nat) (l m : List (Nat × Nat)) :
    okFrom F (l ++ m) ↔ okFrom F l ∧ okFrom (endFrom F l) m := by
  induction l generalizing F with
  | nil => simp [okFrom, endFrom]
  | cons x l ih =>
    obtain ⟨s, d⟩ := x
    simp only [List.cons_append, okFrom, endFrom, ih, and_assoc]

theorem toff_bounds (c : Cfg) (bd : Bnd) (sl : Nat → Nat) (h : bd.holds sl) (p : Pulse) :
    toffLo c bd p ≤ toffOf c sl p ∧ toffOf c sl p ≤ toffHi c bd p := by
  unfold toffLo toffOf toffHi
  cases p.toff with
  | none => simp
  | some i => exact h _

theorem dur_bound (c : Cfg) (bd : Bnd) (sl : Nat → Nat) (h : bd.holds sl) (d : Src) :
    Src.get sl c.nSlots d ≤ srcHi c bd d := by
  cases d with
  | imm v => exact Nat.le_refl _
  | slot i => exact (h _).2

/-- One entry's pulse lies within [entLo, entHi] of its iteration. -/
theorem ent_bounds (c : Cfg) (bd : Bnd) (tb : Tables) (sl : Nat → Nat) (h : bd.holds sl)
    (B : Nat) (e : Entry) :
    let x := ((B + e.dt + toffOf c sl (tb.pulses e.pulse)) * c.spc + e.sub % c.spc,
              Src.get sl c.nSlots (tb.pulses e.pulse).dur)
    B * c.spc + entLo c bd tb e ≤ x.1 ∧ x.1 + x.2 ≤ B * c.spc + entHi c bd tb e := by
  intro x
  obtain ⟨t1, t2⟩ := toff_bounds c bd sl h (tb.pulses e.pulse)
  have hd := dur_bound c bd sl h (tb.pulses e.pulse).dur
  have m1 := Nat.mul_le_mul_right c.spc (Nat.add_le_add_left t1 e.dt)
  have m2 := Nat.mul_le_mul_right c.spc (Nat.add_le_add_left t2 e.dt)
  have ex : (B + e.dt + toffOf c sl (tb.pulses e.pulse)) * c.spc =
      B * c.spc + (e.dt + toffOf c sl (tb.pulses e.pulse)) * c.spc := by
    rw [Nat.add_assoc, Nat.add_mul]
  simp only [x, entLo, entHi, ex]
  omega

theorem iter_ok (c : Cfg) (bd : Bnd) (tb : Tables) (sl : Nat → Nat) (h : bd.holds sl) (B : Nat) :
    ∀ (es : List Entry) (F : Nat), inner c bd tb es = true →
      (∀ e, es.head? = some e → F ≤ B * c.spc + entLo c bd tb e) →
      let ps := es.map fun e => ((B + e.dt + toffOf c sl (tb.pulses e.pulse)) * c.spc + e.sub % c.spc,
                                 Src.get sl c.nSlots (tb.pulses e.pulse).dur)
      okFrom F ps ∧ (∀ e, es.getLast? = some e → endFrom F ps ≤ B * c.spc + entHi c bd tb e) := by
  intro es
  induction es with
  | nil => intro F _ _; simp [okFrom]
  | cons a t ih =>
    intro F hin hF
    have ha := ent_bounds c bd tb sl h B a
    have hFa := hF a rfl
    cases t with
    | nil =>
      simp only [List.map_cons, List.map_nil, okFrom, endFrom, List.getLast?_singleton,
        Option.some.injEq]
      refine ⟨⟨by omega, trivial⟩, ?_⟩
      intro e he; subst he; exact ha.2
    | cons b l =>
      simp only [inner, Bool.and_eq_true, decide_eq_true_eq] at hin
      have ih' := ih (((B + a.dt + toffOf c sl (tb.pulses a.pulse)) * c.spc + a.sub % c.spc) +
                      Src.get sl c.nSlots (tb.pulses a.pulse).dur) hin.2
                    (by intro e he; simp at he; subst he; omega)
      simp only [List.map_cons, okFrom, endFrom] at ih' ⊢
      refine ⟨⟨by omega, ih'.1⟩, ?_⟩
      intro e he
      rw [List.getLast?_cons_cons] at he
      exact ih'.2 e he

theorem blockOK_parts (c : Cfg) (bd : Bnd) (tb : Tables) (b : Nat) (h : blockOK c bd tb b = true) :
    inner c bd tb (ents tb (tb.blocks b)) = true ∧
    (∀ j ∈ succs c b (tb.blocks b), spill c bd tb (tb.blocks b) ≤ admit c bd tb (tb.blocks j)) ∧
    (mayStop c (tb.blocks b) = true → spill c bd tb (tb.blocks b) = 0) := by
  simp only [blockOK, Bool.and_eq_true, List.all_eq_true, decide_eq_true_eq, Bool.or_eq_true,
    Bool.not_eq_true', beq_iff_eq] at h
  obtain ⟨⟨⟨h1, h2⟩, h3⟩, _⟩ := h
  refine ⟨h1, h2, ?_⟩
  intro hm; rcases h3 with h3 | h3
  · rw [hm] at h3; exact absurd h3 (by decide)
  · exact h3

/-- One iteration: its pulses do not overlap each other or what came before (F), and the
frontier afterwards is at most the iteration's end plus the block's spill. -/
theorem it_ok (c : Cfg) (bd : Bnd) (tb : Tables) (x : It) (hb : bd.holds x.sl)
    (hin : inner c bd tb (ents tb (tb.blocks x.b)) = true) (F : Nat)
    (hF : F ≤ x.B * c.spc + admit c bd tb (tb.blocks x.b)) :
    okFrom F (itPulses c tb x) ∧
    endFrom F (itPulses c tb x) ≤ (x.B + (tb.blocks x.b).len) * c.spc + spill c bd tb (tb.blocks x.b) := by
  have hi := iter_ok c bd tb x.sl hb x.B (ents tb (tb.blocks x.b)) F hin
  simp only [admit, spill] at hF ⊢
  rw [Nat.add_mul]
  cases hl : (ents tb (tb.blocks x.b)) with
  | nil =>
    simp only [itPulses, hl, List.map_nil, okFrom, endFrom, List.getLast?_nil, List.head?_nil] at hF ⊢
    exact ⟨trivial, by omega⟩
  | cons a t =>
    rw [hl] at hi
    have hi' := hi (by intro e he; simp at he; subst he; rw [hl] at hF; simpa using hF)
    simp only [itPulses, hl]
    refine ⟨hi'.1, ?_⟩
    cases he : (a :: t).getLast? with
    | none => simp at he
    | some e =>
      have := hi'.2 e he
      simp only; omega

/-- THE STATIC RULE. If the static check accepts the tables, then on every path through
the block graph (every branch outcome, loop count and command restart; iterations on
their scheduled times or later at boundaries; any slot snapshots within the bounds),
every pulse starts at or after the end of the one before: no two pulses overlap. -/
theorem static_no_overlap (c : Cfg) (bd : Bnd) (tb : Tables) (h : staticOK c bd tb = true) :
    ∀ (l : List It) (x : It) (F : Nat), (∀ y ∈ x :: l, y.b < tb.nB ∧ bd.holds y.sl) →
      PathOK c tb x l → F ≤ x.B * c.spc + admit c bd tb (tb.blocks x.b) →
      okFrom F ((x :: l).flatMap (itPulses c tb)) := by
  have hblk : ∀ b, b < tb.nB → blockOK c bd tb b = true := by
    intro b hb
    simp only [staticOK, List.all_eq_true, List.mem_range] at h
    exact h b hb
  intro l
  induction l with
  | nil =>
    intro x F hy _ hF
    obtain ⟨hxb, hxs⟩ := hy x (by simp)
    have := it_ok c bd tb x hxs (blockOK_parts c bd tb x.b (hblk _ hxb)).1 F hF
    simpa using this.1
  | cons y l ih =>
    intro x F hy hp hF
    obtain ⟨hxb, hxs⟩ := hy x (by simp)
    obtain ⟨p1, p2, p3⟩ := blockOK_parts c bd tb x.b (hblk _ hxb)
    have hx := it_ok c bd tb x hxs p1 F hF
    rw [List.flatMap_cons, okFrom_append]
    refine ⟨hx.1, ?_⟩
    obtain ⟨⟨hlen, hsucc⟩, hrest⟩ := hp
    apply ih y _ (fun z hz => hy z (List.mem_cons_of_mem _ hz)) hrest
    have hm := Nat.mul_le_mul_right c.spc hlen
    rcases hsucc with hs | hs
    · have := p2 _ hs; omega
    · have := p3 hs; omega

/-- From reset (nothing playing yet). -/
theorem static_no_overlap_from_reset (c : Cfg) (bd : Bnd) (tb : Tables) (h : staticOK c bd tb = true)
    (x : It) (l : List It) (hy : ∀ y ∈ x :: l, y.b < tb.nB ∧ bd.holds y.sl) (hp : PathOK c tb x l) :
    okFrom 0 ((x :: l).flatMap (itPulses c tb)) :=
  static_no_overlap c bd tb h l x 0 hy hp (Nat.zero_le _)

/-- Slot values are always below 2^sw, so `Bnd.full` holds for every snapshot the model
takes (`slotsOf` reduces mod 2^sw). -/
theorem full_holds (c : Cfg) (s : Core) : (Bnd.full c).holds (slotsOf c s) := by
  intro i
  refine ⟨Nat.zero_le _, ?_⟩
  have : slotsOf c s i < c.smask := Nat.mod_lt _ (Nat.two_pow_pos _)
  simp only [Bnd.full]; omega

end QickPlayer.Overlap
