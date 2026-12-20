/-
PROVE: properties of the model for all input sequences (no `sorry`, no
`native_decide`).

* `no_loss`: with the pause on, no push is ever lost, for every queue
  configuration with `thr + lag ≤ cap`. Instances: upstream (`today`), the
  lab fix as synthesised (`designXpm`, any FIFO_GUARD, depth ≥ 8) and the
  lab fix on the behavioural FIFO (`designSim`).
* `flag_sound`: with the sticky flag (lab fix), a lost push always leaves the
  flag set until the next core reset, with or without the pause.
* `no_early`: no entry is dispatched before its time.
The bound `thr + lag ≤ cap` is tight: `Break.lean` has a counterexample one
past it.
-/
import TprocQueue.Model

namespace TprocQueue

theorem push_len (c : Cfg) (s : St) (en : Bool) :
    (push c s en).q.length ≤ s.q.length + 1 := by
  unfold push; split
  · split <;> simp
  · simp

theorem pop_len (q0 : List Entry) (now : Nat) (s : St) :
    (pop q0 now s).q.length ≤ s.q.length := by
  unfold pop; split
  · split
    · simp [List.length_tail]
    · simp
  · simp

theorem pop_lost (q0 : List Entry) (now : Nat) (s : St) :
    (pop q0 now s).lost = s.lost := by
  unfold pop; split
  · split <;> rfl
  · rfl

theorem pop_flag (q0 : List Entry) (now : Nat) (s : St) :
    (pop q0 now s).flag = s.flag := by
  unfold pop; split
  · split <;> rfl
  · rfl

theorem pop_early (q0 : List Entry) (now : Nat) (s : St) :
    (pop q0 now s).early = s.early := by
  unfold pop; split
  · rename_i e _
    split
    · have : ¬ now ≤ e.time := by omega
      simp [this]
    · rfl
  · rfl

theorem push_early (c : Cfg) (s : St) (en : Bool) :
    (push c s en).early = s.early := by
  unfold push; split
  · split <;> rfl
  · rfl

theorem push_lost_zero (c : Cfg) (s : St) (en : Bool) (h : s.lost = 0)
    (hen : en = true → s.q.length < c.cap) : (push c s en).lost = 0 := by
  unfold push; split
  · split
    · simpa using h
    · rename_i hlt; exact absurd (hen rfl) hlt
  · exact h

/-- The invariant: no loss so far, and the count rose by at most one per
cycle over the pause pipeline. -/
def Inv (c : Cfg) (s : St) : Prop :=
  s.lost = 0 ∧ ∀ k, k < c.lag → s.q.length ≤ s.hist k + k + 1

theorem inv_init (c : Cfg) : Inv c St.init := by
  refine ⟨rfl, ?_⟩; intro k _; simp [St.init]

/-- When the core is enabled the queue has room. -/
theorem room (c : Cfg) (s : St) (hp : c.noPause = false) (hb : c.thr + c.lag ≤ c.cap)
    (hi : Inv c s) (hen : pause c s = false) : s.q.length < c.cap := by
  simp [pause, hp, seen] at hen
  by_cases hl : c.lag = 0
  · simp [hl] at hen; omega
  · simp [hl] at hen
    have := hi.2 (c.lag - 1) (by omega)
    omega

theorem inv_step (c : Cfg) (s : St) (i : Inp) (hp : c.noPause = false)
    (hb : c.thr + c.lag ≤ c.cap) (hi : Inv c s) : Inv c (step c s i) := by
  unfold step
  split
  · refine ⟨rfl, ?_⟩; intro k _; simp
  · simp only
    have hlen := Nat.le_trans (pop_len s.q s.now (push c s (!pause c s)))
      (push_len c s (!pause c s))
    refine ⟨?_, ?_⟩
    · rw [pop_lost]
      apply push_lost_zero _ _ _ hi.1
      intro h; exact room c s hp hb hi (by simpa using h)
    · intro k hk
      cases k with
      | zero => simp; omega
      | succ k =>
        simp
        have := hi.2 k (by omega)
        omega

theorem inv_run (c : Cfg) (hp : c.noPause = false) (hb : c.thr + c.lag ≤ c.cap) :
    ∀ (is : List Inp) (s : St), Inv c s → Inv c (is.foldl (step c) s)
  | [], _, h => h
  | i :: is, s, h => inv_run c hp hb is _ (inv_step c s i hp hb h)

/-- With the pause on and `thr + lag ≤ cap`, no push is ever lost. -/
theorem no_loss (c : Cfg) (hp : c.noPause = false) (hb : c.thr + c.lag ≤ c.cap)
    (is : List Inp) : (run c is).lost = 0 :=
  (inv_run c hp hb is _ (inv_init c)).1

/-- Upstream with the pause on (TPROC_CFG[11] = 0) never loses a push. -/
theorem today_no_loss (cap : Nat) (is : List Inp) : (run (today cap) is).lost = 0 :=
  no_loss _ rfl (by simp [today]) is

theorem guardOf_ge (g : Nat) (h : guardOf g ≠ 0) : 5 ≤ guardOf g := by
  unfold guardOf at *
  by_cases hc : 0 < g ∧ g < 5
  · simp [hc]
  · simp [hc] at h ⊢; omega

/-- The lab fix as synthesised loses nothing, for every FIFO_GUARD and
every FIFO depth of at least 8. Its condition is `2^aw - G - 2 + 2 ≤
2^aw - 1`, i.e. G ≥ 1 (or the threshold clipped at 0, which pauses always). -/
theorem designXpm_no_loss (aw g : Nat) (haw : 3 ≤ aw) (is : List Inp) :
    (run (designXpm aw g) is).lost = 0 := by
  have h8 : 8 ≤ 2 ^ aw := by
    have := Nat.pow_le_pow_right (show 0 < 2 by decide) haw
    simpa using this
  apply no_loss
  · unfold designXpm; split <;> rfl
  · unfold designXpm; split
    · simp [today]
    · rename_i hg; have := guardOf_ge g hg; simp only
      generalize guardOf g = G at *; omega

/-- The behavioural FIFO needs G ≥ 2; the clamp to 5 gives it. -/
theorem designSim_no_loss (aw g : Nat) (haw : 3 ≤ aw) (is : List Inp) :
    (run (designSim aw g) is).lost = 0 := by
  have h8 : 8 ≤ 2 ^ aw := by
    have := Nat.pow_le_pow_right (show 0 < 2 by decide) haw
    simpa using this
  apply no_loss
  · unfold designSim; split <;> rfl
  · unfold designSim; split
    · simp [today]
    · rename_i hg; have := guardOf_ge g hg; simp only
      generalize guardOf g = G at *; omega

/-! The sticky flag. -/

theorem flag_step (c : Cfg) (hf : c.flags = true) (s : St) (i : Inp)
    (h : s.lost = 0 ∨ s.flag = true) :
    (step c s i).lost = 0 ∨ (step c s i).flag = true := by
  unfold step
  split
  · left; rfl
  · simp only
    rw [pop_lost, pop_flag]
    unfold push; split
    · split
      · simpa using h
      · right; simp [hf]
    · exact h

/-- With the lab fix's flag, a lost push is never silent (until the next
core reset clears both the flag and the program). Holds with TPROC_CFG[11]
either way. -/
theorem flag_sound (c : Cfg) (hf : c.flags = true) (is : List Inp) :
    noSilentLoss (run c is) = true := by
  suffices ∀ (is : List Inp) (s : St), (s.lost = 0 ∨ s.flag = true) →
      ((is.foldl (step c) s).lost = 0 ∨ (is.foldl (step c) s).flag = true) by
    have := this is St.init (Or.inl rfl)
    unfold noSilentLoss; simp only [run]; rcases this with h | h <;> simp [h]
  intro is
  induction is with
  | nil => intro s h; exact h
  | cons i is ih => intro s h; exact ih _ (flag_step c hf s i h)

/-! No dispatch before its time. -/

theorem early_step (c : Cfg) (s : St) (i : Inp) (h : s.early = 0) :
    (step c s i).early = 0 := by
  unfold step
  split
  · simpa using h
  · simp only; rw [pop_early, push_early]; exact h

theorem no_early (c : Cfg) (is : List Inp) : noEarly (run c is) = true := by
  suffices ∀ (is : List Inp) (s : St), s.early = 0 → (is.foldl (step c) s).early = 0 by
    have := this is St.init rfl
    unfold noEarly; simp only [run]; simp [this]
  intro is
  induction is with
  | nil => intro s h; exact h
  | cons i is ih => intro s h; exact ih _ (early_step c s i h)

end TprocQueue
