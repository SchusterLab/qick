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

theorem book_init (c : Cfg) : Book c St.init := by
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
      ∃ r ∈ l, (∃ e, r = .pulse e ∧ e.t ≠ e.sched) ∨ (∃ b s t, r = .bound b s t ∧ t ≠ s) ∨
               (∃ b s t, r = .cmd b s t ∧ t ≠ s) ∨ (∃ b s t, r = .overrun b s t) ∨
               (∃ b s t, r = .queued b s t) ∨ (∃ b s t, r = .short b s t) ∨
               (∃ b s t ok, r = .decide b s t ok ∧ t + c.dlead ≠ s) := by
  simp only [allFaults, List.mem_flatMap]
  constructor
  · rintro ⟨f, ⟨r, hr, hf⟩, hk⟩
    refine ⟨r, hr, ?_⟩
    cases r <;> simp [Rec.faults] at hf <;> grind
  · rintro ⟨r, hr, h⟩
    rcases h with ⟨e, rfl, he⟩ | ⟨b, s, t, rfl, he⟩ | ⟨b, s, t, rfl, he⟩ | ⟨b, s, t, rfl⟩ |
      ⟨b, s, t, rfl⟩ | ⟨b, s, t, rfl⟩ | ⟨b, s, t, ok, rfl, he⟩
    · exact ⟨⟨.late, e.t, e.blk, some e.addr⟩, ⟨_, hr, by simp [Rec.faults, he]⟩, rfl⟩
    · exact ⟨⟨.late, t, b, none⟩, ⟨_, hr, by simp [Rec.faults, he]⟩, rfl⟩
    · exact ⟨⟨.late, t, b, none⟩, ⟨_, hr, by simp [Rec.faults, he]⟩, rfl⟩
    · exact ⟨⟨.late, t, b, none⟩, ⟨_, hr, by simp [Rec.faults]⟩, rfl⟩
    · exact ⟨⟨.late, t, b, none⟩, ⟨_, hr, by simp [Rec.faults]⟩, rfl⟩
    · exact ⟨⟨.late, t, b, none⟩, ⟨_, hr, by simp [Rec.faults]⟩, rfl⟩
    · exact ⟨⟨.late, t, b, none⟩, ⟨_, hr, by simp [Rec.faults, he]⟩, rfl⟩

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
  generalize List.foldl (step c tb.view) St.init is = s
  induction js generalizing s with
  | nil => exact ⟨[], by simp⟩
  | cons j js ih =>
    obtain ⟨m, hm⟩ := ih (step c tb.view s j)
    refine ⟨(cstep c tb.view s.core j).2 ++ m, ?_⟩
    rw [List.foldl_cons, hm]
    simp [step, note, List.append_assoc]

/-! ## Cycle counter and the records of each phase -/

theorem applyCmd_t (c : Cfg) (s : Core) (m : Cmd) : (applyCmd c s m).t = s.t := by
  cases m <;> rfl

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
  rw [hc, hb]

@[simp] theorem bump_t (c : Cfg) (v : View) (s : Core) (l : Nat) : (bump c v s l).t = s.t := rfl
@[simp] theorem clear_t (s : Core) (l : Nat) : (clear s l).t = s.t := rfl
@[simp] theorem bump_mode (c : Cfg) (v : View) (s : Core) (l : Nat) : (bump c v s l).mode = s.mode := rfl
@[simp] theorem clear_mode (s : Core) (l : Nat) : (clear s l).mode = s.mode := rfl
@[simp] theorem bump_busy (c : Cfg) (v : View) (s : Core) (l : Nat) : (bump c v s l).busy = s.busy := rfl
@[simp] theorem clear_busy (s : Core) (l : Nat) : (clear s l).busy = s.busy := rfl

@[simp] theorem lvlStep_t (c : Cfg) (v : View) (s : Core) (o) : (lvlStep c v s o).t = s.t := by
  cases o <;> rfl
@[simp] theorem lvlReset_t (c : Cfg) (s : Core) (o) : (lvlReset c s o).t = s.t := by
  cases o <;> rfl
@[simp] theorem lvlStep_busy (c : Cfg) (v : View) (s : Core) (o) : (lvlStep c v s o).busy = s.busy := by
  cases o <;> rfl
@[simp] theorem lvlReset_busy (c : Cfg) (s : Core) (o) : (lvlReset c s o).busy = s.busy := by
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
    · split <;> rfl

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

theorem phaseD_recs (c : Cfg) (s : Core) : pulses (phaseD c s).2 = [] := by
  unfold phaseD; split
  · rfl
  · split
    · split
      · rfl
      · split <;> rfl
    · rfl

theorem phaseC_t (c : Cfg) (v : View) (s : Core) : (phaseC c v s).1.t = s.t := by
  unfold phaseC
  split
  · rfl
  · split
    · dsimp only
      split
      · rfl
      · split
        · rfl
        · split
          · simp [startPulse]
          · rfl
    · rfl

theorem enter_recs (c : Cfg) (v : View) (s : Core) (b B : Nat) : pulses (enter c v s b B).2 = [] := by
  unfold enter; split <;> rfl

theorem target_recs (c : Cfg) (v : View) (s : Core) (b D : Nat) (tg) : pulses (target c v s b D tg).2 = [] := by
  unfold target; split <;> first | rfl | exact enter_recs ..

theorem pulses_cons_nil (r : Rec) (l : List Rec) (h : r.ev? = none) : pulses (r :: l) = pulses l := by
  simp [pulses, h]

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
    · split <;> rfl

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

/-- What a pulse start record satisfies when it is made at cycle t. -/
def GoodPulse (c : Cfg) (t : Nat) (e : Ev) : Prop :=
  e.t = t ∧ e.sched ≤ t ∧ e.tAbs = t * c.spc + e.sub ∧
  e.phase = (e.freq * e.tAbs + e.frame + e.ph0) % c.mask

theorem phaseC_recs (c : Cfg) (v : View) (s : Core) :
    pulses (phaseC c v s).2 = [] ∨ ∃ e, pulses (phaseC c v s).2 = [e] ∧ GoodPulse c s.t e := by
  unfold phaseC
  split
  · left; rfl
  · split
    · dsimp only
      split
      · left; rfl
      · split
        · left; rfl
        · split
          · rename_i hS
            right; refine ⟨_, rfl, ?_⟩
            simp only [GoodPulse]
            exact ⟨trivial, hS.1, trivial, trivial⟩
          · left; rfl
    · left; rfl

theorem cstep_t (c : Cfg) (v : View) (s : Core) (i : Inp) : (cstep c v s i).1.t = s.t + 1 := by
  simp only [cstep]
  rw [phaseC_t, phaseD_t, phaseB_t, phaseA_t, applyInp_t]

theorem shorts_recs (c : Cfg) (t : Nat) (i : Inp) : pulses (shorts c t i) = [] := by
  unfold shorts pulses
  rw [List.filterMap_filterMap, List.filterMap_eq_nil_iff]
  intro m _
  cases m <;> simp only [Option.bind] <;> (try split) <;> (try rfl) <;>
    (rename_i h; split at h <;> simp at h <;> subst h <;> rfl)

theorem cstep_recs (c : Cfg) (v : View) (s : Core) (i : Inp) :
    pulses (cstep c v s i).2 = [] ∨ ∃ e, pulses (cstep c v s i).2 = [e] ∧ GoodPulse c s.t e := by
  have hs := shorts_recs c s.t i
  simp only [pulses] at hs
  simp only [cstep, pulses, List.filterMap_append, hs, List.nil_append]
  have ha := phaseA_recs c v (applyInp c s i)
  have hb := phaseB_recs c v (phaseA c v (applyInp c s i)).1
  have hd := phaseD_recs c (phaseB c v (phaseA c v (applyInp c s i)).1).1
  have hc := phaseC_recs c v (phaseD c (phaseB c v (phaseA c v (applyInp c s i)).1).1).1
  rw [phaseD_t, phaseB_t, phaseA_t, applyInp_t] at hc
  simp only [pulses] at ha hb hc hd
  rw [ha, hb, hd]
  simpa using hc

/-- Timing invariant over the log. -/
def Tim (c : Cfg) (s : St) : Prop :=
  (∀ e ∈ pulses s.log, GoodPulse c e.t e ∧ e.t < s.core.t) ∧
  (pulses s.log).Pairwise (fun a b => a.t < b.t)

theorem tim_init (c : Cfg) : Tim c St.init := by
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
(freq * t_abs + frame + pulse phase) mod 2^pw. -/
theorem pulse_rules (c : Cfg) (tb : Tables) (is : List Inp) :
    let l := pulses (run c tb is).log
    (∀ e ∈ l, e.sched ≤ e.t ∧ e.tAbs = e.t * c.spc + e.sub ∧
              e.phase = (e.freq * e.tAbs + e.frame + e.ph0) % c.mask) ∧
    l.Pairwise (fun a b => a.t < b.t) := by
  obtain ⟨h1, h2⟩ := tim_run c tb is
  exact ⟨fun e he => ⟨(h1 e he).1.2.1, (h1 e he).1.2.2.1, (h1 e he).1.2.2.2⟩, h2⟩

/-! ## (c) A pulse on every clock cycle, indefinitely -/

/-- Close a small side goal. -/
macro "crush" : tactic => `(tactic| first | rfl | trivial | omega | (simp_all; done) | (simp_all; omega) | (simp [allFaults, Rec.faults]; omega) | (simp; omega))

/-- An input with no start command. -/
def NoStart (i : Inp) : Prop := ∀ m ∈ i.cmds, (∀ b, m ≠ .start b) ∧ ∀ b T, m ≠ .startAt b T

theorem applyInp_mode_busy (c : Cfg) (s : Core) (i : Inp) (hn : NoStart i) :
    (applyInp c s i).mode = s.mode ∧ (applyInp c s i).busy = s.busy ∧ (applyInp c s i).t = s.t ∧
    (applyInp c s i).pend = s.pend := by
  simp only [applyInp]
  have hb : ∀ (l : List (Nat × Bool)) (s : Core), (l.foldl applyBus s).mode = s.mode ∧
      (l.foldl applyBus s).busy = s.busy ∧ (l.foldl applyBus s).t = s.t ∧
      (l.foldl applyBus s).pend = s.pend := by
    intro l; induction l with
    | nil => intro s; exact ⟨rfl, rfl, rfl, rfl⟩
    | cons w l ih => intro s; rw [List.foldl_cons]; exact ih _
  have hc : ∀ (l : List Cmd), (∀ m ∈ l, (∀ b, m ≠ .start b) ∧ ∀ b T, m ≠ .startAt b T) → ∀ (s : Core),
      (l.foldl (applyCmd c) s).mode = s.mode ∧
      (l.foldl (applyCmd c) s).busy = s.busy ∧ (l.foldl (applyCmd c) s).t = s.t ∧
      (l.foldl (applyCmd c) s).pend = s.pend := by
    intro l; induction l with
    | nil => intro _ s; exact ⟨rfl, rfl, rfl, rfl⟩
    | cons w l ih =>
      intro hl s; rw [List.foldl_cons]
      obtain ⟨a, b, d, e⟩ := ih (fun m hm => hl m (List.mem_cons_of_mem _ hm)) (applyCmd c s w)
      have hw := hl w (List.mem_cons_self ..)
      refine ⟨?_, ?_, ?_, ?_⟩ <;> (cases w <;> simp_all [applyCmd])
  obtain ⟨a1, b1, c1, d1⟩ := hb i.bus s
  obtain ⟨a2, b2, c2, d2⟩ := hc i.cmds hn (i.bus.foldl applyBus s)
  exact ⟨a2.trans a1, b2.trans b1, c2.trans c1, d2.trans d1⟩

theorem applyInp_went (c : Cfg) (s : Core) (i : Inp) : (applyInp c s i).went = s.went := by
  simp only [applyInp]
  have hb : ∀ (l : List (Nat × Bool)) (s : Core), (l.foldl applyBus s).went = s.went := by
    intro l; induction l with
    | nil => intro s; rfl
    | cons w l ih => intro s; rw [List.foldl_cons, ih]; rfl
  have hc : ∀ (l : List Cmd) (s : Core), (l.foldl (applyCmd c) s).went = s.went := by
    intro l; induction l with
    | nil => intro s; rfl
    | cons w l ih => intro s; rw [List.foldl_cons, ih]; cases w <;> rfl
  rw [hc, hb]

theorem applyInp_ev (c : Cfg) (s : Core) (i : Inp) : (applyInp c s i).ev = s.ev := by
  simp only [applyInp]
  have hb : ∀ (l : List (Nat × Bool)) (s : Core), (l.foldl applyBus s).ev = s.ev := by
    intro l; induction l with
    | nil => intro s; rfl
    | cons w l ih => intro s; rw [List.foldl_cons, ih]; rfl
  have hc : ∀ (l : List Cmd) (s : Core), (l.foldl (applyCmd c) s).ev = s.ev := by
    intro l; induction l with
    | nil => intro s; rfl
    | cons w l ih => intro s; rw [List.foldl_cons, ih]; cases w <;> rfl
  rw [hc, hb]

theorem shorts_nostart (c : Cfg) (t : Nat) (i : Inp) (hn : NoStart i) : shorts c t i = [] := by
  unfold shorts
  rw [List.filterMap_eq_nil_iff]
  intro m hm
  have := hn m hm
  cases m <;> simp_all

theorem enter_pend (c : Cfg) (v : View) (s : Core) (b B : Nat) : (enter c v s b B).1.pend = s.pend := by
  unfold enter; split <;> rfl

/-- The program of (c): block b with len entries at dt = 0, 1, ..., len-1, its
next block itself (any repeat count, any loop level), pulses without a
time-offset slot and short enough not to reach into the next cycle's samples. -/
structure Dense (c : Cfg) (v : View) (b : Nat) (blk : Block) : Prop where
  hb    : v.block b = some blk
  hlen  : 0 < blk.len
  hlmin : c.lmin ≤ blk.len
  h2    : 2 ≤ blk.len
  hn    : blk.n = blk.len
  hnext : blk.next = .fixed b
  hent  : ∀ j < blk.len, ∃ e p, v.entry (blk.start + j) = some e ∧ e.dt = j ∧
            v.pulse e.pulse = some p ∧ p.toff = none ∧ ∃ d, p.dur = .imm d ∧ e.sub % c.spc + d ≤ c.spc

theorem lvlStep_pend (c : Cfg) (v : View) (s : Core) (o) : (lvlStep c v s o).pend = s.pend := by
  cases o <;> rfl
theorem lvlReset_pend (c : Cfg) (s : Core) (o) : (lvlReset c s o).pend = s.pend := by
  cases o <;> rfl

theorem dense_A (c : Cfg) (v : View) (b : Nat) (blk : Block) (hd : Dense c v b blk)
    (s : Core) (r : Run) (hm : s.mode = .run r) (hrb : r.b = b) (hrk : r.blk = blk)
    (ht : r.base + r.k = s.t) (hk : r.k ≤ blk.len) (hw : s.went = r.base)
    (he : s.ev = some r.base) :
    ∃ r', (phaseA c v s).1.mode = .run r' ∧ r'.b = b ∧ r'.blk = blk ∧ r'.base + r'.k = s.t ∧
      r'.k < blk.len ∧ (phaseA c v s).1.busy = s.busy ∧ (phaseA c v s).1.t = s.t ∧
      (phaseA c v s).1.pend = s.pend ∧ allFaults c (phaseA c v s).2 = [] ∧
      (phaseA c v s).1.went = r'.base ∧ (phaseA c v s).1.ev = some r'.base := by
  obtain ⟨r_b, r_blk, r_base, r_k, r_it, r_ov⟩ := r
  simp only at hrb hrk ht hk hw he
  subst hrb hrk
  have hl := hd.hlen
  have hlm := hd.hlmin
  have hl2 := hd.h2
  by_cases hkl : r_k = r_blk.len
  · subst hkl
    have hr : ready c s ⟨r_b, r_blk, r_base, r_blk.len, r_it, r_ov⟩ = true := by
      have hev : evOk s = true := by simp [evOk, he]; omega
      unfold ready; rw [hev, Bool.true_and]
      split <;> simp [Next.isLookup, Next.fetches, hd.hnext] <;> omega
    have hc : r_blk.n ≤ r_blk.len ∧ r_base + r_blk.len ≤ s.t ∧
        ready c s ⟨r_b, r_blk, r_base, r_blk.len, r_it, r_ov⟩ = true :=
      ⟨by rw [hd.hn]; exact Nat.le_refl _, by omega, hr⟩
    unfold phaseA
    rw [hm]
    simp only [hc, and_self, ite_true]
    split
    · refine ⟨_, rfl, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_⟩ <;> first | crush | simp [lvlStep_pend]
    · have hA : afterLast c v (lvlReset c s r_blk.lvl) ⟨r_b, r_blk, r_base, r_blk.len, r_it, r_ov⟩
            (r_base + r_blk.len) = ({ lvlReset c s r_blk.lvl with
              mode := .run ⟨r_b, r_blk, r_base + r_blk.len, 0, 0, false⟩,
              snap := slotsOf c (lvlReset c s r_blk.lvl), dec := none, went := s.t }, []) := by
        simp [afterLast, hd.hnext, enter, hd.hb]
      rw [hA]
      refine ⟨_, rfl, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_⟩ <;> first | crush | simp [lvlReset_pend]
  · have hc : ¬ (r_blk.n ≤ r_k ∧ r_base + r_blk.len ≤ s.t ∧
        ready c s ⟨r_b, r_blk, r_base, r_k, r_it, r_ov⟩ = true) := by rw [hd.hn]; omega
    have hc2 : ¬ (r_k < r_blk.n ∧ r_base + r_blk.len ≤ s.t ∧ r_ov = false) := by omega
    unfold phaseA
    rw [hm]
    simp only [hc, hc2, ite_false]
    refine ⟨_, hm, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_⟩ <;> crush

theorem dense_C (c : Cfg) (v : View) (b : Nat) (blk : Block) (hd : Dense c v b blk)
    (s : Core) (r : Run) (hm : s.mode = .run r) (hrb : r.b = b) (hrk : r.blk = blk)
    (ht : r.base + r.k = s.t) (hk : r.k < blk.len) (hbusy : s.busy ≤ s.t * c.spc) :
    (phaseC c v s).1.mode = .run { r with k := r.k + 1 } ∧
    (phaseC c v s).1.busy ≤ (s.t + 1) * c.spc ∧ (phaseC c v s).1.t = s.t ∧
    (phaseC c v s).1.pend = s.pend ∧
    allFaults c (phaseC c v s).2 = [] ∧ (pulses (phaseC c v s).2).map (·.t) = [s.t] ∧
    (phaseC c v s).1.went = s.went ∧ (phaseC c v s).1.ev = s.ev := by
  obtain ⟨e, p, he, hdt, hp, hto, d, hdd, hdur⟩ := hd.hent r.k hk
  subst hrb hrk
  have hS : r.base + e.dt + toffOf c s.snap p = s.t := by simp [toffOf, hto]; omega
  have hk' : r.k < r.blk.n := by rw [hd.hn]; exact hk
  unfold phaseC
  rw [hm]
  simp only [hk', ite_true, he, hp, hS, Nat.le_refl, hto, Option.isNone_none, Bool.true_or,
    and_self]
  simp only [startPulse, allFaults, Rec.faults, pulses, Rec.ev?, List.filterMap, List.flatMap,
    List.map, ne_eq, not_true_eq_false, ite_false, List.nil_append, hdd, Src.get]
  refine ⟨by trivial, ?_, by trivial, by trivial, ?_, by trivial, by trivial, by trivial⟩
  · have : s.t * c.spc + e.sub % c.spc + d ≤ (s.t + 1) * c.spc := by
      rw [Nat.succ_mul]; omega
    omega
  · simp; intro h; omega

theorem phaseB_run (c : Cfg) (v : View) (s : Core) (r : Run) (hm : s.mode = .run r)
    (hp : s.pend = []) : phaseB c v s = (s, []) := by
  simp only [phaseB, startCmd, hm, hp]
  simp

theorem phaseD_nolookup (c : Cfg) (s : Core) (r : Run) (hm : s.mode = .run r)
    (hn : r.blk.next.isLookup = false) : phaseD c s = (s, []) := by
  unfold phaseD; rw [hm]; dsimp only
  split
  · rename_i h _; rw [h] at hn; simp [Next.isLookup] at hn
  · rfl

theorem dense_step (c : Cfg) (v : View) (b : Nat) (blk : Block) (hd : Dense c v b blk)
    (s : Core) (r : Run) (hm : s.mode = .run r) (hrb : r.b = b) (hrk : r.blk = blk)
    (ht : r.base + r.k = s.t) (hk : r.k ≤ blk.len) (hbusy : s.busy ≤ s.t * c.spc)
    (hpe : s.pend = []) (i : Inp) (hn : NoStart i) (hw : s.went = r.base)
    (he : s.ev = some r.base) :
    ∃ r', (cstep c v s i).1.mode = .run r' ∧ r'.b = b ∧ r'.blk = blk ∧
      r'.base + r'.k = s.t + 1 ∧ r'.k ≤ blk.len ∧ (cstep c v s i).1.busy ≤ (s.t + 1) * c.spc ∧
      (cstep c v s i).1.t = s.t + 1 ∧ (cstep c v s i).1.pend = [] ∧
      allFaults c (cstep c v s i).2 = [] ∧ (pulses (cstep c v s i).2).map (·.t) = [s.t] ∧
      (cstep c v s i).1.went = r'.base ∧ (cstep c v s i).1.ev = some r'.base := by
  obtain ⟨m0, b0, t0, p0⟩ := applyInp_mode_busy c s i hn
  have hsh := shorts_nostart c s.t i hn
  obtain ⟨r1, hm1, hb1, hk1, ht1, hl1, hbu1, htt1, hp1, hf1, hw1, he1⟩ :=
    dense_A c v b blk hd (applyInp c s i) r (m0.trans hm) hrb hrk (by omega) hk
      (by rw [applyInp_went]; exact hw) (by rw [applyInp_ev]; exact he)
  have hB0 : phaseB c v (phaseA c v (applyInp c s i)).1 = ((phaseA c v (applyInp c s i)).1, []) :=
    phaseB_run c v _ r1 hm1 (by rw [hp1, p0, hpe])
  have hD : phaseD c (phaseA c v (applyInp c s i)).1 = ((phaseA c v (applyInp c s i)).1, []) :=
    phaseD_nolookup c _ r1 hm1 (by rw [hk1, hd.hnext]; rfl)
  have hB : (phaseD c (phaseB c v (phaseA c v (applyInp c s i)).1).1) =
      ((phaseA c v (applyInp c s i)).1, []) ∧
      (phaseB c v (phaseA c v (applyInp c s i)).1).2 = [] := by
    rw [hB0]; exact ⟨hD, rfl⟩
  obtain ⟨cm, cb, ct, cpe, cf, cp, cw, ce⟩ := dense_C c v b blk hd (phaseA c v (applyInp c s i)).1 r1 hm1 hb1 hk1
    (by omega) hl1 (by rw [hbu1, b0, htt1, t0]; exact hbusy)
  refine ⟨{ r1 with k := r1.k + 1 }, ?_, hb1, hk1, ?_, by simp; omega, ?_, ?_, ?_, ?_, ?_, ?_, ?_⟩
  · simp only [cstep, hB.1]; exact cm
  · simp; omega
  · simp only [cstep, hB.1]; rw [htt1, t0] at cb; exact cb
  · simp only [cstep, hB.1]; rw [ct, htt1, t0]
  · simp only [cstep, hB.1]; rw [cpe, hp1, p0, hpe]
  · simp only [cstep, hB.1, hB.2, hsh, allFaults, List.flatMap_append, List.append_nil,
      List.nil_append] at hf1 cf ⊢
    rw [hf1, cf]; rfl
  · have ha := phaseA_recs c v (applyInp c s i)
    simp only [cstep, hB.1, hB.2, hsh, pulses, List.filterMap_append, List.append_nil,
      List.nil_append] at cp ha ⊢
    rw [ha, List.nil_append, cp, htt1, t0]
  · simp only [cstep, hB.1]; rw [cw, hw1]
  · simp only [cstep, hB.1]; rw [ce, he1]

/-- (c), proved: with the dense program loaded, a start command for its block
at cycle 0, and after that any inputs without a start command (slot, frame
and result-bus writes): after 1 + n cycles a pulse has started on each of the
cycles 0 .. n, and no flag is set. (A further start command while the block
runs is, correctly, a late command.) -/
theorem every_cycle (c : Cfg) (v : View) (b : Nat) (blk : Block) (hd : Dense c v b blk)
    (js : List Inp) (hjs : ∀ i ∈ js, NoStart i) :
    ((({ cmds := [.start b] } : Inp) :: js).foldl (step c v) St.init).flags = {} ∧
    ((({ cmds := [.start b] } : Inp) :: js).foldl (step c v) St.init).first = none ∧
    (pulses ((({ cmds := [.start b] } : Inp) :: js).foldl (step c v) St.init).log).map (·.t) =
      List.range (js.length + 1) := by
  -- invariant after cycle t >= 1
  let Inv (s : St) : Prop := ∃ r, s.core.mode = .run r ∧ r.b = b ∧ r.blk = blk ∧
      r.base + r.k = s.core.t ∧ r.k ≤ blk.len ∧ s.core.busy ≤ s.core.t * c.spc ∧
      s.core.pend = [] ∧
      allFaults c s.log = [] ∧ (pulses s.log).map (·.t) = List.range s.core.t ∧
      s.core.went = r.base ∧ s.core.ev = some r.base
  have hstep : ∀ s i, NoStart i → Inv s → Inv (step c v s i) := by
    rintro s i hn ⟨r, hm, hrb, hrk, ht, hk, hbu, hpe, hf, hp, hw, he⟩
    obtain ⟨r', hm', hb', hk', ht', hl', hbu', htt', hpe', hf', hp', hw', he'⟩ :=
      dense_step c v b blk hd s.core r hm hrb hrk ht hk hbu hpe i hn hw he
    refine ⟨r', ?_, hb', hk', ?_, hl', ?_, ?_, ?_, ?_, ?_, ?_⟩ <;> simp only [step, note]
    · exact hm'
    · rw [htt']; exact ht'
    · rw [htt']; exact hbu'
    · exact hpe'
    · simp only [allFaults, List.flatMap_append] at hf hf' ⊢; rw [hf, hf']; rfl
    · rw [htt', List.range_succ, ← hp, ← hp']; simp [pulses, List.filterMap_append]
    · exact hw'
    · exact he'
  have hall : ∀ (l : List Inp), (∀ i ∈ l, NoStart i) → ∀ s, Inv s → Inv (l.foldl (step c v) s) := by
    intro l; induction l with
    | nil => intro _ s h; exact h
    | cons i l ih =>
      intro hl s h
      exact ih (fun j hj => hl j (List.mem_cons_of_mem _ hj)) _
        (hstep s i (hl i (List.mem_cons_self ..)) h)
  -- cycle 0: the command starts the block, then entry 0 starts (dense_C)
  have h0 : Inv (step c v St.init { cmds := [.start b] }) := by
    let s0 : Core := { Core.init with pend := [(0, b, 0)] }
    have hI : applyInp c Core.init { cmds := [.start b] } = s0 := rfl
    have hA : phaseA c v s0 = (s0, []) := rfl
    let s1 : Core := { s0 with pend := [], cnt := fun _ => 0, acc := fun _ _ => 0,
                               mode := .run ⟨b, blk, 0, 0, 0, false⟩,
                               snap := slotsOf c { s0 with pend := [], cnt := fun _ => 0, acc := fun _ _ => 0 },
                               ev := some 0 }
    have hB : phaseB c v s0 = (s1, [Rec.cmd b 0 0]) := by
      simp [s0, s1, phaseB, startCmd, enter, hd.hb, Core.init, evOk]
    obtain ⟨cm, cb, ct, cpe, cf, cp, cw, ce⟩ := dense_C c v b blk hd s1 ⟨b, blk, 0, 0, 0, false⟩ rfl rfl rfl
      (by simp [s1, s0, Core.init]) hd.hlen (by simp [s1, s0, Core.init])
    have hc : cstep c v Core.init { cmds := [.start b] } =
        ({ (phaseC c v s1).1 with t := (phaseC c v s1).1.t + 1 }, [Rec.cmd b 0 0] ++ (phaseC c v s1).2) := by
      have hD : phaseD c s1 = (s1, []) := phaseD_nolookup c s1 _ rfl (by simp [hd.hnext, Next.isLookup])
      have hs : shorts c Core.init.t { cmds := [.start b] } = [] := rfl
      simp only [cstep, hI, hA, hB, hD, hs, List.nil_append, List.append_nil]
    have ht1 : s1.t = 0 := rfl
    refine ⟨⟨b, blk, 0, 1, 0, false⟩, ?_, rfl, rfl, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_⟩ <;>
      simp only [step, note, St.init, hc]
    · exact cm
    · rw [ct, ht1]
    · exact hd.hlen
    · rw [ct, ht1]; rw [ht1] at cb; simpa using cb
    · rw [cpe]
    · simp only [allFaults, List.flatMap_append] at cf ⊢; rw [cf]; simp [Rec.faults]
    · have : pulses ([] ++ ([Rec.cmd b 0 0] ++ (phaseC c v s1).2)) = pulses (phaseC c v s1).2 := by
        simp only [pulses, List.nil_append, List.singleton_append]; rw [List.filterMap_cons]; rfl
      rw [this, cp, ct, ht1]; rfl
    · rw [cw]; rfl
    · rw [ce]
  obtain ⟨r, -, -, -, -, -, -, -, hf, hp, -, -⟩ := hall js hjs _ h0
  have hb := book_foldl c v js _ (book_step c v St.init { cmds := [.start b] } (book_init c))
  have htt : (js.foldl (step c v) (step c v St.init { cmds := [.start b] })).core.t = js.length + 1 := by
    have : ∀ (l : List Inp) s, (l.foldl (step c v) s).core.t = s.core.t + l.length := by
      intro l; induction l with
      | nil => intro s; rfl
      | cons i l ih =>
        intro s; rw [List.foldl_cons, ih]; simp only [step, note, cstep_t, List.length_cons]; omega
    rw [this]; simp only [step, note, cstep_t, St.init, Core.init]; omega
  simp only [List.foldl_cons]
  refine ⟨?_, ?_, ?_⟩
  · rw [hb.1, hf]; rfl
  · rw [hb.2, hf]; rfl
  · rw [hp, htt]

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
    · split
      · exact h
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

theorem accInv_phaseC (c : Cfg) (v : View) (s : Core) (h : AccInv c v s) :
    AccInv c v (phaseC c v s).1 := by
  unfold phaseC
  split
  · exact h
  · split
    · dsimp only
      split
      · exact h
      · split
        · exact h
        · split
          · exact h
          · exact h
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
    | cons w l ih => intro s h; rw [List.foldl_cons]; apply ih; cases w <;> exact h
  exact hc _ _ (hb _ _ h)

theorem accInv_run (c : Cfg) (tb : Tables) (is : List Inp) : AccInv c tb.view (run c tb is).core := by
  simp only [run]
  suffices ∀ s : St, AccInv c tb.view s.core → AccInv c tb.view (is.foldl (step c tb.view) s).core from
    this _ (by intro i j; simp [St.init, Core.init])
  induction is with
  | nil => intro s h; exact h
  | cons i is ih =>
    intro s h; rw [List.foldl_cons]; apply ih
    simp only [step, note, cstep]
    exact accInv_phaseC c _ _ (accInv_phaseD c _ _ (accInv_phaseB c _ _ (accInv_phaseA c _ _ (accInv_applyInp c _ _ i h))))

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

/-! Command notice (rule 18's companion). A `startAt` command is queued with its
earliest start, arrival + cnotice; it never starts before that (nor before its time),
and one that arrives with less notice is a late fault in its arrival cycle. -/

theorem applyCmd_startAt (c : Cfg) (s : Core) (b T : Nat) :
    (applyCmd c s (.startAt b T)).pend = s.pend ++ [(T, b, s.t + c.cnotice)] := rfl

/-- Never an early start: a start command starts only once its time and its earliest
start have come. -/
theorem startCmd_rdy (c : Cfg) (v : View) (s : Core) (T b rdy : Nat) (rest : List (Nat × Nat × Nat))
    (hp : s.pend = (T, b, rdy) :: rest) (h : (startCmd c v s).2 ≠ []) : T ≤ s.t ∧ rdy ≤ s.t := by
  cases hm : s.mode with
  | idle =>
    simp only [startCmd, hm, hp] at h
    split at h
    · rename_i hc; exact ⟨hc.1, hc.2.1⟩
    · exact absurd rfl h
  | run r => simp [startCmd, hm] at h

/-- Never a silent late start: a command arriving with less than cnotice cycles of
notice puts a short record, a late fault, in its arrival cycle's records. -/
theorem short_at_arrival (c : Cfg) (t : Nat) (i : Inp) (b T : Nat) (hm : Cmd.startAt b T ∈ i.cmds)
    (hT : T < t + c.cnotice) : Rec.short b T t ∈ shorts c t i ∧ Rec.faults c (.short b T t) ≠ [] := by
  refine ⟨?_, by simp [Rec.faults]⟩
  unfold shorts; rw [List.mem_filterMap]; exact ⟨_, hm, by simp [hT]⟩

/-- The RTL's half-rate timing: fast cycle t is in pair (t + φ) / 2 (φ the pairs' phase).
A command's block word is read in its arrival pair, stored in the next, and in the head
register from the third pair after its arrival; every start at or after arrival + 6 is
in that pair or later, for either phase. Notice 6 suffices. -/
theorem pair_notice (a t φ : Nat) (hφ : φ < 2) (ht : a + 6 ≤ t) : (a + φ) / 2 + 3 ≤ (t + φ) / 2 := by
  omega

/-- ... and 5 does not: with the even phase, arrival + 5 is in the second pair after. -/
example : ¬ ((0 + 0) / 2 + 3 ≤ (0 + 5 + 0) / 2) := by decide

end QickPlayer
