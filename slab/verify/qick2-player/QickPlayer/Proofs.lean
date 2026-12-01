/-
Proofs about the cycle model (Model.lean). No sorry, no native_decide.
-/
import QickPlayer.Model

namespace QickPlayer

/-! ## Flags and first-fault latch summarize exactly the faults in the log -/

def flagsOf (fs : List Fault) : Flags := ({} : Flags).addAll fs

theorem addAll_append (fl : Flags) (a b : List Fault) :
    fl.addAll (a ++ b) = (fl.addAll a).addAll b := by
  simp [Flags.addAll, List.foldl_append]

theorem addAll_late (fl : Flags) (fs : List Fault) :
    (fl.addAll fs).late = (fl.late || fs.any (·.kind == .late)) := by
  induction fs generalizing fl with
  | nil => simp [Flags.addAll]
  | cons f fs ih =>
    simp only [Flags.addAll, List.foldl_cons] at *
    rw [ih]; cases f with | mk k _ _ _ => cases k <;> simp [Flags.set] <;> cases fl.late <;> simp

theorem addAll_overlap (fl : Flags) (fs : List Fault) :
    (fl.addAll fs).overlap = (fl.overlap || fs.any (·.kind == .overlap)) := by
  induction fs generalizing fl with
  | nil => simp [Flags.addAll]
  | cons f fs ih =>
    simp only [Flags.addAll, List.foldl_cons] at *
    rw [ih]; cases f with | mk k _ _ _ => cases k <;> simp [Flags.set] <;> cases fl.overlap <;> simp

theorem addAll_stale (fl : Flags) (fs : List Fault) :
    (fl.addAll fs).stale = (fl.stale || fs.any (·.kind == .stale)) := by
  induction fs generalizing fl with
  | nil => simp [Flags.addAll]
  | cons f fs ih =>
    simp only [Flags.addAll, List.foldl_cons] at *
    rw [ih]; cases f with | mk k _ _ _ => cases k <;> simp [Flags.set] <;> cases fl.stale <;> simp

theorem addAll_underrun (fl : Flags) (fs : List Fault) :
    (fl.addAll fs).underrun = (fl.underrun || fs.any (·.kind == .underrun)) := by
  induction fs generalizing fl with
  | nil => simp [Flags.addAll]
  | cons f fs ih =>
    simp only [Flags.addAll, List.foldl_cons] at *
    rw [ih]; cases f with | mk k _ _ _ => cases k <;> simp [Flags.set] <;> cases fl.underrun <;> simp

/-- The bookkeeping invariant. -/
def Book (c : Cfg) (s : St) : Prop :=
  s.flags = flagsOf (allFaults c s.log) ∧ s.first = (allFaults c s.log).head?

theorem book_init (c : Cfg) : Book c (St.init c) := by
  simp [Book, St.init, flagsOf, allFaults, Flags.addAll]

theorem book_step (c : Cfg) (v : View) (s : St) (i : Inp) (h : Book c s) :
    Book c (step c v s i) := by
  obtain ⟨h1, h2⟩ := h
  simp only [step, note, Book, allFaults, List.flatMap_append, flagsOf] at *
  refine ⟨?_, ?_⟩
  · rw [h1, addAll_append]
  · rw [h2, List.head?_append]

theorem book_foldl (c : Cfg) (v : View) (is : List Inp) (s : St) (h : Book c s) :
    Book c (is.foldl (step c v) s) := by
  induction is generalizing s with
  | nil => exact h
  | cons i is ih => exact ih _ (book_step c v s i h)

theorem book_run (c : Cfg) (tb : Tables) (is : List Inp) : Book c (run c tb is) :=
  book_foldl c _ is _ (book_init c)

/-- (b), bookkeeping: each sticky flag is set exactly when the log holds a
fault of its kind, and the latch holds the first fault of the log. -/
theorem flags_iff (c : Cfg) (tb : Tables) (is : List Inp) :
    let s := run c tb is
    (s.flags.late = true ↔ ∃ f ∈ allFaults c s.log, f.kind = .late) ∧
    (s.flags.overlap = true ↔ ∃ f ∈ allFaults c s.log, f.kind = .overlap) ∧
    (s.flags.stale = true ↔ ∃ f ∈ allFaults c s.log, f.kind = .stale) ∧
    (s.flags.underrun = true ↔ ∃ f ∈ allFaults c s.log, f.kind = .underrun) ∧
    s.first = (allFaults c s.log).head? := by
  obtain ⟨h1, h2⟩ := book_run c tb is
  refine ⟨?_, ?_, ?_, ?_, h2⟩ <;> rw [h1] <;>
    simp [flagsOf, addAll_late, addAll_overlap, addAll_stale, addAll_underrun]

/-- What the faults are, stated on the records (unfolding `Rec.faults`). -/
theorem late_fault_iff (c : Cfg) (l : List Rec) :
    (∃ f ∈ allFaults c l, f.kind = .late) ↔
      ∃ r ∈ l, (∃ e, r = .pulse e ∧ e.t ≠ e.sched) ∨ (∃ b s t, r = .bound b s t ∧ t + c.kE ≠ s) ∨
               (∃ b s t, r = .cmd b s t ∧ t + c.kE ≠ s) ∨ (∃ b a S t, r = .order b a S t) ∨
               (∃ b s t, r = .queued b s t) ∨ (∃ b s t, r = .short b s t) ∨
               (∃ b s t ok, r = .decide b s t ok ∧ t + c.dlead ≠ s) ∨ (∃ b s t, r = .gap b s t) ∨
               (∃ i t, r = .slotLate i t) := by
  simp only [allFaults, List.mem_flatMap]
  constructor
  · rintro ⟨f, ⟨r, hr, hf⟩, hk⟩
    refine ⟨r, hr, ?_⟩
    cases r <;> simp [Rec.faults] at hf <;> grind
  · rintro ⟨r, hr, h⟩
    rcases h with ⟨e, rfl, he⟩ | ⟨b, s, t, rfl, he⟩ | ⟨b, s, t, rfl, he⟩ | ⟨b, a, S, t, rfl⟩ |
      ⟨b, s, t, rfl⟩ | ⟨b, s, t, rfl⟩ | ⟨b, s, t, ok, rfl, he⟩ | ⟨b, s, t, rfl⟩ | ⟨b, t, rfl⟩
    · exact ⟨⟨.late, e.t, e.blk, some e.addr⟩, ⟨_, hr, by simp [Rec.faults, he]⟩, rfl⟩
    · exact ⟨⟨.late, t, b, none⟩, ⟨_, hr, by simp [Rec.faults, he]⟩, rfl⟩
    · exact ⟨⟨.late, t, b, none⟩, ⟨_, hr, by simp [Rec.faults, he]⟩, rfl⟩
    · exact ⟨⟨.late, t, b, some a⟩, ⟨_, hr, by simp [Rec.faults]⟩, rfl⟩
    · exact ⟨⟨.late, t, b, none⟩, ⟨_, hr, by simp [Rec.faults]⟩, rfl⟩
    · exact ⟨⟨.late, t, b, none⟩, ⟨_, hr, by simp [Rec.faults]⟩, rfl⟩
    · exact ⟨⟨.late, t, b, none⟩, ⟨_, hr, by simp [Rec.faults, he]⟩, rfl⟩
    · exact ⟨⟨.late, t, b, none⟩, ⟨_, hr, by simp [Rec.faults]⟩, rfl⟩
    · exact ⟨⟨.late, t, b, none⟩, ⟨_, hr, by simp [Rec.faults]⟩, rfl⟩

theorem stale_fault_iff (c : Cfg) (l : List Rec) :
    (∃ f ∈ allFaults c l, f.kind = .stale) ↔ ∃ b s t, Rec.decide b s t false ∈ l := by
  simp only [allFaults, List.mem_flatMap]
  constructor
  · rintro ⟨f, ⟨r, hr, hf⟩, hk⟩
    cases r with
    | decide b s t ok => cases ok
                         · exact ⟨b, s, t, hr⟩
                         · simp [Rec.faults] at hf; grind
    | _ => simp [Rec.faults] at hf <;> grind
  · rintro ⟨b, s, t, hr⟩
    exact ⟨⟨.stale, t, b, none⟩, ⟨_, hr, by simp [Rec.faults]⟩, rfl⟩

theorem underrun_fault_iff (c : Cfg) (l : List Rec) :
    (∃ f ∈ allFaults c l, f.kind = .underrun) ↔ ∃ w i t b, Rec.miss w i t b ∈ l := by
  simp only [allFaults, List.mem_flatMap]
  constructor
  · rintro ⟨f, ⟨r, hr, hf⟩, hk⟩
    cases r with
    | miss w i t b => exact ⟨w, i, t, b, hr⟩
    | _ => simp [Rec.faults] at hf <;> grind
  · rintro ⟨w, i, t, b, hr⟩
    exact ⟨⟨.underrun, t, b, if w = .entry then some i else none⟩, ⟨_, hr, by simp [Rec.faults]⟩, rfl⟩

theorem overlap_fault_iff (c : Cfg) (l : List Rec) :
    (∃ f ∈ allFaults c l, f.kind = .overlap) ↔
      c.overlapOK = false ∧ ∃ e, Rec.pulse e ∈ l ∧ e.tAbs < e.prevEnd := by
  simp only [allFaults, List.mem_flatMap]
  constructor
  · rintro ⟨f, ⟨r, hr, hf⟩, hk⟩
    cases r with
    | pulse e => simp [Rec.faults] at hf; grind
    | _ => simp [Rec.faults] at hf <;> grind
  · rintro ⟨ho, e, hr, he⟩
    exact ⟨⟨.overlap, e.t, e.blk, some e.addr⟩, ⟨_, hr, by simp [Rec.faults, he, ho]⟩, rfl⟩

/-! ## Determinism -/

/-- (a) The player reads the tables only through their loaded part. -/
theorem run_view (c : Cfg) (t1 t2 : Tables) (h : t1.view = t2.view) (is : List Inp) :
    run c t1 is = run c t2 is := by
  simp [run, h]

/-- Tables that agree on their loaded entries (and slot steps) give the same view. -/
theorem view_eq (t1 t2 : Tables) (hp : t1.nP = t2.nP) (hs : t1.nS = t2.nS) (hb : t1.nB = t2.nB)
    (ep : ∀ i < t1.nP, t1.pulses i = t2.pulses i) (es : ∀ i < t1.nS, t1.sched i = t2.sched i)
    (eb : ∀ i < t1.nB, t1.blocks i = t2.blocks i) (est : t1.steps = t2.steps) :
    t1.view = t2.view := by
  simp only [Tables.view, View.mk.injEq]
  refine ⟨funext fun i => ?_, funext fun i => ?_, funext fun i => ?_, est⟩
  · by_cases h : i < t1.nP <;> simp [h, ← hp, ep]
  · by_cases h : i < t1.nS <;> simp [h, ← hs, es]
  · by_cases h : i < t1.nB <;> simp [h, ← hb, eb]

/-- (a) Causality: running more cycles only appends to the log; the record of
the first n cycles depends on the first n inputs only. -/
theorem log_prefix (c : Cfg) (tb : Tables) (is js : List Inp) :
    ∃ more, (run c tb (is ++ js)).log = (run c tb is).log ++ more := by
  simp only [run, List.foldl_append]
  generalize List.foldl (step c tb.view) (St.init c) is = s
  induction js generalizing s with
  | nil => exact ⟨[], by simp⟩
  | cons j js ih =>
    obtain ⟨m, hm⟩ := ih (step c tb.view s j)
    refine ⟨(cstep c tb.view s.core j).2 ++ m, ?_⟩
    rw [List.foldl_cons, hm]
    simp [step, note, List.append_assoc]

/-! ## Cycle counter and the records of each phase -/

theorem applyCmd_t (c : Cfg) (s : Core) (m : Cmd) : (applyCmd c s m).t = s.t := by
  cases m <;> simp only [applyCmd] <;> (try split) <;> rfl

theorem applySlots_t (c : Cfg) (s : Core) : (applySlots c s).t = s.t := by
  simp only [applySlots]
  generalize List.range c.nSlots = l
  induction l generalizing s with
  | nil => rfl
  | cons i l ih => rw [List.foldl_cons, ih]; split <;> (try split) <;> rfl

theorem applyInp_t (c : Cfg) (s : Core) (i : Inp) : (applyInp c s i).t = s.t := by
  simp only [applyInp]
  have hb : ∀ (l : List (Nat × Bool)) (s : Core), (l.foldl applyBus s).t = s.t := by
    intro l; induction l with
    | nil => intro s; rfl
    | cons w l ih => intro s; rw [List.foldl_cons, ih]; rfl
  have hc : ∀ (l : List Cmd) (s : Core), (l.foldl (applyCmd c) s).t = s.t := by
    intro l; induction l with
    | nil => intro s; rfl
    | cons w l ih => intro s; rw [List.foldl_cons, ih, applyCmd_t]
  rw [applySlots_t, hc, hb]

@[simp] theorem bump_t (c : Cfg) (v : View) (s : Core) (l : Nat) : (bump c v s l).t = s.t := rfl
@[simp] theorem clear_t (s : Core) (l : Nat) : (clear s l).t = s.t := rfl
@[simp] theorem lvlStep_t (c : Cfg) (v : View) (s : Core) (o) : (lvlStep c v s o).t = s.t := by
  cases o <;> rfl
@[simp] theorem lvlReset_t (c : Cfg) (s : Core) (o) : (lvlReset c s o).t = s.t := by
  cases o <;> rfl
@[simp] theorem enter_t (c : Cfg) (v : View) (s : Core) (b B : Nat) : (enter c v s b B).1.t = s.t := by
  unfold enter; split <;> rfl
@[simp] theorem target_t (c : Cfg) (v : View) (s : Core) (b D : Nat) (tg) :
    (target c v s b D tg).1.t = s.t := by
  unfold target; split <;> simp

theorem afterLast_t (c : Cfg) (v : View) (s : Core) (r : Run) (D : Nat) :
    (afterLast c v s r D).1.t = s.t := by
  unfold afterLast; split
  · rfl
  · simp
  · split <;> simp
  · split <;> simp

theorem phaseA_t (c : Cfg) (v : View) (s : Core) : (phaseA c v s).1.t = s.t := by
  unfold phaseA
  split
  · rfl
  · split
    · split
      · simp
      · simp [afterLast_t]
    · rfl

theorem startCmd_t (c : Cfg) (v : View) (s : Core) : (startCmd c v s).1.t = s.t := by
  unfold startCmd; split
  · split
    · simp
    · rfl
  · rfl

theorem phaseB_t (c : Cfg) (v : View) (s : Core) : (phaseB c v s).1.t = s.t := by
  simp only [phaseB]; exact startCmd_t ..

theorem phaseD_t (c : Cfg) (s : Core) : (phaseD c s).1.t = s.t := by
  unfold phaseD; split
  · rfl
  · split
    · split
      · rfl
      · split <;> rfl
    · rfl

theorem emit_t (c : Cfg) (v : View) (s : Core) (d : Desc) : (emit c v s d).1.t = s.t := by
  unfold emit; dsimp only; split
  · rfl
  · split
    · rfl
    · rfl

theorem phaseC_t (c : Cfg) (v : View) (s : Core) : (phaseC c v s).1.t = s.t := by
  unfold phaseC; split
  · split
    · rw [emit_t]
    · rfl
  · rfl

theorem startPulse_t (c : Cfg) (s : Core) (tk : Tok) (e : Entry) (p : Pulse) :
    (startPulse c s tk e p).1.t = s.t := rfl

theorem phaseP_t (c : Cfg) (s : Core) : (phaseP c s).1.t = s.t := by
  unfold phaseP; dsimp only
  split
  · split
    · split
      · split
        · rw [startPulse_t]
        · rfl
      · rfl
    · split
      · split <;> rfl
      · rfl
  · split
    · split <;> rfl
    · rfl

/-! No phase of the expander makes a pulse record; the dispatcher makes at most one. -/

theorem pulses_cons_nil (r : Rec) (l : List Rec) (h : r.ev? = none) : pulses (r :: l) = pulses l := by
  simp [pulses, h]

theorem enter_recs (c : Cfg) (v : View) (s : Core) (b B : Nat) : pulses (enter c v s b B).2 = [] := by
  unfold enter; split <;> rfl

theorem target_recs (c : Cfg) (v : View) (s : Core) (b D : Nat) (tg) : pulses (target c v s b D tg).2 = [] := by
  unfold target; split <;> first | rfl | exact enter_recs ..

theorem afterLast_recs (c : Cfg) (v : View) (s : Core) (r : Run) (D : Nat) :
    pulses (afterLast c v s r D).2 = [] := by
  unfold afterLast; split
  · rfl
  · exact enter_recs ..
  · split
    · rfl
    · exact target_recs ..
  · split
    · exact enter_recs ..
    · exact target_recs ..

theorem phaseA_recs (c : Cfg) (v : View) (s : Core) : pulses (phaseA c v s).2 = [] := by
  unfold phaseA
  split
  · rfl
  · split
    · split
      · rfl
      · dsimp only; rw [pulses_cons_nil _ _ rfl]; exact afterLast_recs ..
    · rfl

theorem startCmd_recs (c : Cfg) (v : View) (s : Core) : pulses (startCmd c v s).2 = [] := by
  unfold startCmd; split
  · split
    · dsimp only; rw [pulses_cons_nil _ _ rfl]; exact enter_recs ..
    · rfl
  · rfl

theorem phaseB_recs (c : Cfg) (v : View) (s : Core) : pulses (phaseB c v s).2 = [] := by
  have h := startCmd_recs c v s
  simp only [pulses] at h
  simp [phaseB, pulses, List.filterMap_append, h, List.filterMap_map, Function.comp_def, Rec.ev?]

theorem phaseD_recs (c : Cfg) (s : Core) : pulses (phaseD c s).2 = [] := by
  unfold phaseD; split
  · rfl
  · split
    · split
      · rfl
      · split <;> rfl
    · rfl

theorem emit_recs (c : Cfg) (v : View) (s : Core) (d : Desc) : pulses (emit c v s d).2 = [] := by
  unfold emit; dsimp only; split
  · rfl
  · split
    · rfl
    · dsimp only; split <;> rfl

theorem phaseC_recs (c : Cfg) (v : View) (s : Core) : pulses (phaseC c v s).2 = [] := by
  unfold phaseC; split
  · split
    · exact emit_recs ..
    · rfl
  · rfl

/-- What a pulse start record satisfies when it is made at cycle t. -/
def GoodPulse (c : Cfg) (t : Nat) (e : Ev) : Prop :=
  e.t = t ∧ e.sched ≤ t ∧ e.tAbs = t * c.spc + e.sub ∧
  e.phase = (e.freq * e.tAbs + e.frame + e.ph0) % c.mask

theorem phaseP_recs (c : Cfg) (s : Core) :
    pulses (phaseP c s).2 = [] ∨ ∃ e, pulses (phaseP c s).2 = [e] ∧ GoodPulse c s.t e := by
  unfold phaseP; dsimp only
  split
  · split
    · split
      · split
        · rename_i hS
          right; refine ⟨_, rfl, ?_⟩
          simp only [GoodPulse]
          exact ⟨trivial, hS, trivial, trivial⟩
        · left; rfl
      · left; rfl
    · split
      · split <;> (left; rfl)
      · left; rfl
  · split
    · split <;> (left; rfl)
    · left; rfl

theorem slotLates_recs (c : Cfg) (t : Nat) (held : Nat → Bool) (ms : List Cmd) :
    pulses (slotLates c t held ms) = [] := by
  induction ms generalizing held with
  | nil => rfl
  | cons m ms ih =>
    cases m <;> simp only [slotLates] <;> try exact ih _
    rename_i i v T
    unfold pulses at ih ⊢; rw [List.filterMap_append, ih]; split <;> rfl

theorem shorts_recs (c : Cfg) (s : Core) (i : Inp) : pulses (shorts c s i) = [] := by
  unfold shorts
  have h2 := slotLates_recs c s.t (fun j => (s.spend j).isSome) i.cmds
  unfold pulses at h2 ⊢
  rw [List.filterMap_append, h2, List.append_nil]
  rw [List.filterMap_filterMap, List.filterMap_eq_nil_iff]
  intro m _
  cases m <;> simp only [Option.bind] <;> (try split) <;> (try rfl) <;>
    (rename_i h; split at h <;> simp at h <;> subst h <;> rfl)

theorem cstep_t (c : Cfg) (v : View) (s : Core) (i : Inp) : (cstep c v s i).1.t = s.t + 1 := by
  simp only [cstep]
  rw [phaseP_t, phaseC_t, phaseD_t, phaseB_t, phaseA_t, applyInp_t]

theorem cstep_recs (c : Cfg) (v : View) (s : Core) (i : Inp) :
    pulses (cstep c v s i).2 = [] ∨ ∃ e, pulses (cstep c v s i).2 = [e] ∧ GoodPulse c s.t e := by
  have hs := shorts_recs c s i
  simp only [pulses] at hs
  simp only [cstep, pulses, List.filterMap_append, hs, List.nil_append]
  have ha := phaseA_recs c v (applyInp c s i)
  have hb := phaseB_recs c v (phaseA c v (applyInp c s i)).1
  have hd := phaseD_recs c (phaseB c v (phaseA c v (applyInp c s i)).1).1
  have hc := phaseC_recs c v (phaseD c (phaseB c v (phaseA c v (applyInp c s i)).1).1).1
  have hp := phaseP_recs c (phaseC c v (phaseD c (phaseB c v (phaseA c v (applyInp c s i)).1).1).1).1
  rw [phaseC_t, phaseD_t, phaseB_t, phaseA_t, applyInp_t] at hp
  simp only [pulses] at ha hb hc hd hp
  rw [ha, hb, hd, hc]
  simpa using hp

/-- Timing invariant over the log. -/
def Tim (c : Cfg) (s : St) : Prop :=
  (∀ e ∈ pulses s.log, GoodPulse c e.t e ∧ e.t < s.core.t) ∧
  (pulses s.log).Pairwise (fun a b => a.t < b.t)

theorem tim_init (c : Cfg) : Tim c (St.init c) := by
  simp [Tim, St.init, pulses]

theorem tim_step (c : Cfg) (v : View) (s : St) (i : Inp) (h : Tim c s) : Tim c (step c v s i) := by
  obtain ⟨h1, h2⟩ := h
  have ht := cstep_t c v s.core i
  simp only [Tim, step, note]
  have hp : pulses (s.log ++ (cstep c v s.core i).2) = pulses s.log ++ pulses (cstep c v s.core i).2 := by
    simp [pulses, List.filterMap_append]
  rw [hp, ht]
  rcases cstep_recs c v s.core i with hr | ⟨e, hr, he⟩
  · rw [hr, List.append_nil]
    exact ⟨fun e he => ⟨(h1 e he).1, by have := (h1 e he).2; omega⟩, h2⟩
  · rw [hr]
    refine ⟨?_, ?_⟩
    · intro x hx
      rcases List.mem_append.1 hx with hx | hx
      · exact ⟨(h1 x hx).1, by have := (h1 x hx).2; omega⟩
      · simp at hx; subst hx
        refine ⟨?_, by rw [he.1]; omega⟩
        have := he; rw [← he.1] at this; exact this
    · rw [List.pairwise_append]
      refine ⟨h2, by simp, ?_⟩
      intro a ha b hb; simp at hb; subst hb
      rw [he.1]; exact (h1 a ha).2

theorem tim_run (c : Cfg) (tb : Tables) (is : List Inp) : Tim c (run c tb is) := by
  simp only [run]
  suffices ∀ s, Tim c s → Tim c (is.foldl (step c tb.view) s) from this _ (tim_init c)
  induction is with
  | nil => intro s h; exact h
  | cons i is ih => intro s h; exact ih _ (tim_step c _ s i h)

/-- Never early, one start per cycle at most, and (d) the phase rule: every
pulse starts at or after its scheduled cycle; start cycles strictly increase;
t_abs is the start's sample index; the phase is
(freq * t_abs + frame + pulse phase) mod 2^pw. The expander emits records ahead of
time; only the dispatcher starts them, and only once their time has come. -/
theorem pulse_rules (c : Cfg) (tb : Tables) (is : List Inp) :
    let l := pulses (run c tb is).log
    (∀ e ∈ l, e.sched ≤ e.t ∧ e.tAbs = e.t * c.spc + e.sub ∧
              e.phase = (e.freq * e.tAbs + e.frame + e.ph0) % c.mask) ∧
    l.Pairwise (fun a b => a.t < b.t) := by
  obtain ⟨h1, h2⟩ := tim_run c tb is
  exact ⟨fun e he => ⟨(h1 e he).1.2.1, (h1 e he).1.2.2.1, (h1 e he).1.2.2.2⟩, h2⟩

/-! ## Slots stepped per loop level (section 2a) -/

/-- The accumulated step of every slot at every level is step x counter. -/
def AccInv (c : Cfg) (v : View) (s : Core) : Prop :=
  ∀ i j, s.acc i j = v.step i j * s.cnt j % c.smask

theorem accInv_bump (c : Cfg) (v : View) (s : Core) (l : Nat) (h : AccInv c v s) :
    AccInv c v (bump c v s l) := by
  intro i j
  simp only [bump, upd]
  by_cases hj : j = l
  · subst hj; simp only [ite_true, h i j]
    rw [Nat.mul_succ]; simp [Nat.add_mod]
  · simp [hj, h i j]

theorem accInv_clear (c : Cfg) (v : View) (s : Core) (l : Nat) (h : AccInv c v s) :
    AccInv c v (clear s l) := by
  intro i j
  simp only [clear, upd]
  by_cases hj : j = l
  · subst hj; simp
  · simp [hj, h i j]

theorem accInv_lvlStep (c : Cfg) (v : View) (s : Core) (o) (h : AccInv c v s) :
    AccInv c v (lvlStep c v s o) := by
  cases o
  · exact h
  · exact accInv_bump c v s _ h

theorem accInv_lvlReset (c : Cfg) (v : View) (s : Core) (o) (h : AccInv c v s) :
    AccInv c v (lvlReset c s o) := by
  cases o
  · exact h
  · exact accInv_clear c v s _ h

theorem accInv_enter (c : Cfg) (v : View) (s : Core) (b B : Nat) (h : AccInv c v s) :
    AccInv c v (enter c v s b B).1 := by
  unfold enter; split <;> exact h

theorem accInv_target (c : Cfg) (v : View) (s : Core) (b D : Nat) (tg) (h : AccInv c v s) :
    AccInv c v (target c v s b D tg).1 := by
  unfold target; split
  · exact accInv_enter c v s _ _ h
  · exact h
  · exact h

theorem accInv_afterLast (c : Cfg) (v : View) (s : Core) (r : Run) (D : Nat) (h : AccInv c v s) :
    AccInv c v (afterLast c v s r D).1 := by
  unfold afterLast; split
  · exact h
  · exact accInv_enter c v s _ _ h
  · split
    · exact h
    · exact accInv_target c v s _ _ _ h
  · split
    · exact accInv_enter c v _ _ _ (accInv_bump c v s _ h)
    · exact accInv_target c v _ _ _ _ (accInv_clear c v s _ h)

theorem accInv_phaseA (c : Cfg) (v : View) (s : Core) (h : AccInv c v s) :
    AccInv c v (phaseA c v s).1 := by
  unfold phaseA
  split
  · exact h
  · split
    · split
      · exact accInv_lvlStep c v s _ h
      · exact accInv_afterLast c v _ _ _ (accInv_lvlReset c v s _ h)
    · exact h

theorem accInv_phaseB (c : Cfg) (v : View) (s : Core) (h : AccInv c v s) :
    AccInv c v (phaseB c v s).1 := by
  simp only [phaseB]; unfold startCmd; split
  · split
    · exact accInv_enter c v _ _ _ (by intro i j; simp)
    · exact h
  · exact h

theorem accInv_phaseD (c : Cfg) (v : View) (s : Core) (h : AccInv c v s) :
    AccInv c v (phaseD c s).1 := by
  unfold phaseD; split
  · exact h
  · split
    · split
      · exact h
      · split
        · exact h
        · exact h
    · exact h

theorem accInv_emit (c : Cfg) (v : View) (s : Core) (d : Desc) (h : AccInv c v s) :
    AccInv c v (emit c v s d).1 := by
  unfold emit; dsimp only; split
  · exact h
  · split
    · exact h
    · exact h

theorem accInv_phaseC (c : Cfg) (v : View) (s : Core) (h : AccInv c v s) :
    AccInv c v (phaseC c v s).1 := by
  unfold phaseC; split
  · split
    · exact accInv_emit c v _ _ h
    · exact h
  · exact h

theorem accInv_phaseP (c : Cfg) (v : View) (s : Core) (h : AccInv c v s) :
    AccInv c v (phaseP c s).1 := by
  unfold phaseP; dsimp only
  split
  · split
    · split
      · split
        · exact h
        · exact h
      · exact h
    · split
      · split <;> exact h
      · exact h
  · split
    · split <;> exact h
    · exact h

theorem accInv_applyInp (c : Cfg) (v : View) (s : Core) (i : Inp) (h : AccInv c v s) :
    AccInv c v (applyInp c s i) := by
  simp only [applyInp]
  have hb : ∀ (l : List (Nat × Bool)) (s : Core), AccInv c v s → AccInv c v (l.foldl applyBus s) := by
    intro l; induction l with
    | nil => intro s h; exact h
    | cons w l ih => intro s h; rw [List.foldl_cons]; exact ih _ h
  have hc : ∀ (l : List Cmd) (s : Core), AccInv c v s → AccInv c v (l.foldl (applyCmd c) s) := by
    intro l; induction l with
    | nil => intro s h; exact h
    | cons w l ih => intro s h; rw [List.foldl_cons]; apply ih; cases w <;> simp only [applyCmd] <;> (try split) <;> exact h
  have hl : ∀ (s : Core), AccInv c v s → AccInv c v (applySlots c s) := by
    intro s; simp only [applySlots]
    generalize List.range c.nSlots = l
    induction l generalizing s with
    | nil => exact id
    | cons j l ih => intro h; rw [List.foldl_cons]; apply ih; split <;> (try split) <;> exact h
  exact hl _ (hc _ _ (hb _ _ h))

theorem accInv_run (c : Cfg) (tb : Tables) (is : List Inp) : AccInv c tb.view (run c tb is).core := by
  simp only [run]
  suffices ∀ s : St, AccInv c tb.view s.core → AccInv c tb.view (is.foldl (step c tb.view) s).core from
    this _ (by intro i j; simp [St.init, Core.init])
  induction is with
  | nil => intro s h; exact h
  | cons i is ih =>
    intro s h; rw [List.foldl_cons]; apply ih
    simp only [step, note, cstep]
    exact accInv_phaseP c _ _ (accInv_phaseC c _ _ (accInv_phaseD c _ _ (accInv_phaseB c _ _
      (accInv_phaseA c _ _ (accInv_applyInp c _ _ i h)))))

/-- Section 2a, proved: the value of every slot, at any cycle of any run, is
base + sum over loop levels j of (step_j x counter_j mod 2^sw), mod 2^sw. -/
theorem slot_value (c : Cfg) (tb : Tables) (is : List Inp) (i : Nat) :
    let s := (run c tb is).core
    slotsOf c s i = ((List.range c.nLevels).foldl
      (fun a j => a + tb.steps i j * s.cnt j % c.smask) (s.base i)) % c.smask := by
  have h := accInv_run c tb is
  simp only [slotsOf]
  congr 2
  funext a j
  rw [h i j]; rfl

/-! ## Ramps (section 2a): the per-clock additions give the closed form -/

theorem tri_add (n m : Nat) : tri (n + m) = tri n + tri m + n * m := by
  induction m with
  | zero => simp [tri]
  | succ m ih => rw [← Nat.add_assoc, tri, ih, tri, Nat.mul_succ]; omega

/-- Extended phase and frequency (before the mod) at sample n of a pulse. -/
def Ev.phiX (c : Cfg) (e : Ev) (n : Nat) : Nat := e.phase * 2 ^ c.rf + e.freq * 2 ^ c.rf * n + e.frate * tri n
def Ev.fX (c : Cfg) (e : Ev) (n : Nat) : Nat := e.freq * 2 ^ c.rf + e.frate * n

theorem phiX_add (c : Cfg) (e : Ev) (n m : Nat) :
    e.phiX c (n + m) = e.phiX c n + e.fX c n * m + e.frate * tri m := by
  simp only [Ev.phiX, Ev.fX, tri_add, Nat.mul_add, Nat.add_mul]
  rw [Nat.mul_assoc e.frate n m]; omega

/-- What the generator does once per clock: the extended phase and frequency
at the clock's first sample, each advanced by additions of constants. -/
def rampClock (c : Cfg) (e : Ev) : Nat → Nat × Nat
  | 0 => (e.phase * 2 ^ c.rf % c.emask, e.freq * 2 ^ c.rf % c.emask)
  | k + 1 =>
    let x := rampClock c e k
    ((x.1 + x.2 * c.spc + e.frate * tri c.spc) % c.emask, (x.2 + e.frate * c.spc) % c.emask)

/-- Lane j of a clock (sample j of the clock's spc samples). -/
def lane (c : Cfg) (e : Ev) (x : Nat × Nat) (j : Nat) : Nat :=
  (x.1 + x.2 * j + e.frate * tri j) % c.emask / 2 ^ c.rf

theorem rampClock_eq (c : Cfg) (e : Ev) (k : Nat) :
    rampClock c e k = (e.phiX c (k * c.spc) % c.emask, e.fX c (k * c.spc) % c.emask) := by
  induction k with
  | zero => simp [rampClock, Ev.phiX, Ev.fX, tri]
  | succ k ih =>
    simp only [rampClock, ih, Prod.mk.injEq]
    rw [Nat.succ_mul, phiX_add]
    constructor
    · simp [Nat.add_mod, Nat.mul_mod]
    · simp only [Ev.fX, Nat.mul_add, ← Nat.add_assoc]
      simp [Nat.add_mod]

/-- Ramps, proved: lane j of clock k of a pulse, computed by the per-clock
additions, is the closed-form phase at sample k*spc + j. -/
theorem lane_phaseAt (c : Cfg) (e : Ev) (k j : Nat) :
    lane c e (rampClock c e k) j = e.phaseAt c (k * c.spc + j) := by
  rw [rampClock_eq]
  simp only [lane, Ev.phaseAt]
  have := phiX_add c e (k * c.spc) j
  simp only [Ev.phiX] at this
  rw [this]
  congr 1
  simp only [Ev.phiX]
  simp [Nat.add_mod, Nat.mul_mod]

/-- The same for the frequency: lane j of clock k is freq(k*spc + j). -/
theorem lane_freqAt (c : Cfg) (e : Ev) (k j : Nat) :
    ((rampClock c e k).2 + e.frate * j) % c.emask / 2 ^ c.rf = e.freqAt c (k * c.spc + j) := by
  rw [rampClock_eq]
  simp only [Ev.freqAt, Ev.fX, Nat.mul_add, ← Nat.add_assoc]
  simp [Nat.add_mod]

/-! Command notice. A start command is queued with its time T and the cycle its block
word has been read, arrival + (cnotice - kE); the sequencer enters its block no earlier
than T - kE and not before the word is there, and one that arrives with less notice
is a late fault in its arrival cycle. -/

theorem applyCmd_startAt (c : Cfg) (s : Core) (b T : Nat) :
    (applyCmd c s (.startAt b T)).pend = s.pend ++ [(T, b, s.t + (c.cnotice - c.kE))] := rfl

/-- A  command is one with time arrival + cnotice. -/
theorem applyCmd_start (c : Cfg) (s : Core) (b : Nat) :
    applyCmd c s (.start b) = applyCmd c s (.startAt b (s.t + c.cnotice)) := rfl

/-- Never an early start: a start command's block is entered only once T - kE and the
word's read have come. -/
theorem startCmd_rdy (c : Cfg) (v : View) (s : Core) (T b rdy : Nat) (rest : List (Nat × Nat × Nat))
    (hp : s.pend = (T, b, rdy) :: rest) (h : (startCmd c v s).2 ≠ []) : T ≤ s.t + c.kE ∧ rdy ≤ s.t := by
  cases hm : s.mode with
  | idle =>
    simp only [startCmd, hm, hp] at h
    split at h
    · rename_i hc; exact ⟨hc.1, hc.2.1⟩
    · exact absurd rfl h
  | run r => simp [startCmd, hm] at h

/-- Never a silent late start: a command arriving with less than cnotice cycles of
notice puts a short record, a late fault, in its arrival cycle's records. -/
theorem short_at_arrival (c : Cfg) (s : Core) (i : Inp) (b T : Nat) (hm : Cmd.startAt b T ∈ i.cmds)
    (hT : T < s.t + c.cnotice) : Rec.short b T s.t ∈ shorts c s i ∧ Rec.faults c (.short b T s.t) ≠ [] := by
  refine ⟨?_, by simp [Rec.faults]⟩
  unfold shorts; apply List.mem_append_left; rw [List.mem_filterMap]; exact ⟨_, hm, by simp [hT]⟩

/-- Never a silent late slot write (rule 20): a timed slot write arriving after its
time T - kE puts a slotLate record, a late fault, in its arrival cycle's records. -/
theorem slotLates_mem (c : Cfg) (t : Nat) (held : Nat → Bool) (ms : List Cmd) (i v T : Nat)
    (hm : Cmd.slotAt i v T ∈ ms) (hT : T < t + c.kE) :
    Rec.slotLate (i % c.nSlots) t ∈ slotLates c t held ms := by
  induction ms generalizing held with
  | nil => simp at hm
  | cons m ms ih =>
    rcases List.mem_cons.mp hm with rfl | hm'
    · simp [slotLates, hT]
    · clear hm
      cases m <;> simp only [slotLates] <;> (try exact ih _ hm')
      exact List.mem_append_right _ (ih _ hm')

theorem slot_late_at_arrival (c : Cfg) (s : Core) (inp : Inp) (i v T : Nat)
    (hm : Cmd.slotAt i v T ∈ inp.cmds) (hT : T < s.t + c.kE) :
    Rec.slotLate (i % c.nSlots) s.t ∈ shorts c s inp ∧ Rec.faults c (.slotLate (i % c.nSlots) s.t) ≠ [] := by
  refine ⟨?_, by simp [Rec.faults]⟩
  unfold shorts; exact List.mem_append_right _ (slotLates_mem c s.t _ _ i v T hm hT)

/-- A timed slot write that is held is applied exactly at T - kE: once T - kE has come,
applySlots writes the base and clears the hold. -/
theorem applySlots_due (c : Cfg) (s : Core) (i v T : Nat) (hi : i < c.nSlots)
    (hs : s.spend i = some (v, T)) (hT : T ≤ s.t + c.kE) :
    (applySlots c s).base i = v ∧ (applySlots c s).spend i = none := by
  simp only [applySlots]
  have key : ∀ (l : List Nat) (s : Core), l.Nodup → (∀ j ∈ l, j < c.nSlots) →
      (i ∈ l → s.spend i = some (v, T) ∧ T ≤ s.t + c.kE) → (i ∉ l → s.base i = v ∧ s.spend i = none) →
      (l.foldl (fun s i =>
        match s.spend i with
        | some (v, T) => if T ≤ s.t + c.kE then { s with base := upd s.base i v, spend := upd s.spend i none } else s
        | none => s) s).base i = v ∧
      (l.foldl (fun s i =>
        match s.spend i with
        | some (v, T) => if T ≤ s.t + c.kE then { s with base := upd s.base i v, spend := upd s.spend i none } else s
        | none => s) s).spend i = none := by
    intro l; induction l with
    | nil => intro s _ _ _ h2; exact h2 (by simp)
    | cons j l ih =>
      intro s hnd hl h1 h2
      rw [List.foldl_cons]
      have hnd' := (List.nodup_cons.mp hnd)
      apply ih _ hnd'.2 (fun k hk => hl k (by simp [hk]))
      · intro hil
        have hij : i ≠ j := fun h => hnd'.1 (h ▸ hil)
        have := h1 (by simp [hil])
        split
        · split
          · simp only [upd]; simp [hij, this]
          · exact this
        · exact this
      · intro hil
        by_cases hij : i = j
        · subst hij
          have := h1 (by simp)
          rw [this.1]; simp [this.2, upd]
        · have := h2 (by simp [hij, hil])
          split
          · split
            · simp only [upd]; simp [hij, this]
            · exact this
          · exact this
  exact key _ s List.nodup_range (fun j hj => List.mem_range.mp hj) (fun _ => ⟨hs, hT⟩)
    (fun h => absurd (List.mem_range.mpr hi) h)

/-- ... and with enough notice the word is there in time: arrival + (cnotice - kE) is at
most T - kE exactly when T is at least arrival + cnotice (cnotice >= kE). -/
theorem notice_enough (c : Cfg) (a T : Nat) (hk : c.kE ≤ c.cnotice) :
    a + (c.cnotice - c.kE) + c.kE ≤ T ↔ a + c.cnotice ≤ T := by omega

/-- The lab head's rule for the phase after a chirp ("what the phase would have been if the
starting frequency had been running the whole time"), the frame half: a pulse with the
coherent ramp end and no frame increment leaves its frame as it was, whatever its ramp,
so a later pulse's start phase (`pulse_rules`: f t_abs + frame + phase) is the one an
uninterrupted tone on that frame would have at t_abs. The other ramp ends move the frame
by the ramp-end report q. -/
theorem coherent_keeps_frame (c : Cfg) (s : Core) (tk : Tok) (e : Entry) (p : Pulse)
    (hr : p.rampEnd = .coherent) (hw : p.when = .none) :
    (startPulse c s tk e p).1.frames (p.frame % c.nFrames) = s.frames (p.frame % c.nFrames) % c.mask := by
  simp [startPulse, rampEndQ, hr, hw, upd]

/-- The chirp's own start phase is the coherent one: the start record's phase0 is
f t_abs + frame + phase, with no term from the ramp (the ramp's phase starts at 0 and
grows as frate tri(n) / R, n samples in). -/
theorem chirp_start_phase (c : Cfg) (s : Core) (tk : Tok) (e : Entry) (p : Pulse) (ev : Ev)
    (h : (startPulse c s tk e p).2 = [.pulse ev]) :
    ev.phase = (ev.freq * ev.tAbs + ev.frame + ev.ph0) % c.mask := by
  simp [startPulse] at h
  subst h
  rfl

end QickPlayer
