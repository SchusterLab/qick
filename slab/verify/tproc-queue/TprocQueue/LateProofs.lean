/-
PROVE (late flag): for every input sequence (any arrivals, any time_en /
time steps / tready, any core resets), on the lab rules:

* `flag_iff`  (a) and (b): the sticky late flag is set exactly when some
  entry dispatched since the last reset was not on time. So every dispatch
  is on time or the flag is set by the cycle it happens (a), and the flag is
  never set when all are on time (b).
* `no_dup`: with the lab FIFO read enable (and on wave ports in any case)
  each dispatch is followed by exactly one FIFO advance: no entry is
  dispatched twice. Upstream trigger/data ports fail this (LateBreak.lean).
* `composite_c` (c): in the core + dispatcher model, every accepted entry is
  in flight, in the FIFO, or has left it; nothing leaves without a dispatch;
  every dispatch is on time or the late flag is set; every push that was not
  accepted set the lost-push flag.

The single assumption about the RTL beyond the rules quoted in Late.lean is
the fwft FIFO behaviour: `empty` low and `data_o` valid in the same cycle,
and an advance only on `rd_en` with the FIFO not empty. The latencies (L = 4,
arrival 10 t_clk after the write) are not used by the proofs; they matter
only for the vector replay, which checks them.
-/
import TprocQueue.Late

namespace TprocQueue.Late

def RInv (c : RCfg) (s : RSt) : Prop :=
  s.tm1 = s.tr - 1 ∧
  s.gt = decide (headT s.cmpE < s.cmpT) ∧
  s.eq = decide (s.cmpT - 1 = headT s.cmpE) ∧
  (s.emptyR = false → s.popR2 = false → s.vis ≠ [] ∧ s.vis.head? = s.cmpE) ∧
  (s.popR = true → s.vis ≠ []) ∧
  (c.wave = true → s.popR = true → s.tenR = true) ∧
  (c.flagOn = true → (s.flag = true ↔ ∃ d ∈ s.sent, ¬ OnTime d)) ∧
  s.adv + (if s.popR then 1 else 0) ≤ s.sent.length ∧
  ((c.rdFix = true ∨ c.wave = true) → s.adv + (if s.popR then 1 else 0) = s.sent.length)

theorem rinv_init (c : RCfg) : RInv c RSt.init := by
  refine ⟨by decide, by decide, by decide, ?_, ?_, ?_, ?_, ?_, ?_⟩ <;> simp [RSt.init]

theorem pop_spec {c : RCfg} {s : RSt} {i : RInp} (h : popNow c s i = true) :
    s.emptyR = false ∧ s.popR = false ∧ s.popR2 = false ∧ s.gt = true ∧
    (c.wave = true → i.ten = true) := by
  unfold popNow at h
  cases hw : c.wave <;> simp_all

theorem rinv_reset (c : RCfg) (s : RSt) (h : RInv c s) : RInv c (rreset s) := by
  obtain ⟨h1, h2, h3, -, -, -, -, -, -⟩ := h
  refine ⟨h1, h2, h3, ?_, ?_, ?_, ?_, ?_, ?_⟩ <;> simp [rreset]

theorem rinv_step (c : RCfg) (s : RSt) (i : RInp) (h : RInv c s) : RInv c (rstep c s i) := by
  obtain ⟨h1, h2, h3, h4, h5, h6, h7, h8, h9⟩ := h
  by_cases hp : popNow c s i = true
  · -- a dispatch this cycle
    obtain ⟨he, hr, hr2, hg, hwt⟩ := pop_spec hp
    obtain ⟨hne, hhd⟩ := h4 he hr2
    obtain ⟨e, rest, hv⟩ : ∃ e rest, s.vis = e :: rest := by
      cases hq : s.vis with
      | nil => exact absurd hq hne
      | cons e rest => exact ⟨e, rest, rfl⟩
    have ha : advNow c s = false := by simp [advNow, hr]
    have hc : s.cmpE = some e := by rw [← hhd, hv]; rfl
    refine ⟨?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_⟩
    · simp [rstep]
    · simp only [rstep]; try exact decide_eq_decide.mpr Iff.rfl
    · simp only [rstep, h1]; try exact decide_eq_decide.mpr ⟨fun h => h.symm, fun h => h.symm⟩
    · intro _ _; simp [rstep, ha, hv]
    · intro _; simp [rstep, ha, hv]
    · intro hw _; simp [rstep, hwt hw]
    · intro hf
      have hsent : (rstep c s i).sent = s.sent ++ [⟨e, s.cmpT, s.ti + i.dt⟩] := by
        simp [rstep, hp, hv]
      have hflag : (rstep c s i).flag = (s.flag || !s.eq) := by
        simp [rstep, hp, hf]
      rw [hflag, hsent]
      have hon : (s.eq = true) ↔ OnTime ⟨e, s.cmpT, s.ti + i.dt⟩ := by
        rw [h3, hc]; unfold OnTime headT
        constructor <;> intro hh <;> simp at hh ⊢ <;> omega
      constructor
      · intro hfl
        cases hs : s.flag
        · simp [hs] at hfl
          exact ⟨⟨e, s.cmpT, s.ti + i.dt⟩, by simp, fun ho => by simp [hon.mpr ho] at hfl⟩
        · obtain ⟨d, hd, hd2⟩ := (h7 hf).mp hs
          exact ⟨d, by simp [hd], hd2⟩
      · rintro ⟨d, hd, hd2⟩
        simp at hd
        rcases hd with hd | hd
        · simp [(h7 hf).mpr ⟨d, hd, hd2⟩]
        · subst hd
          cases heq : s.eq
          · simp
          · exact absurd (hon.mp heq) hd2
    · have : (rstep c s i).sent.length = s.sent.length + 1 := by simp [rstep, hp, hv]
      simp [rstep, ha, hp, hr] at h8 ⊢
      simp [rstep, hp, hv]; omega
    · intro hfx
      have := h9 hfx
      simp [rstep, ha, hp, hr] at this ⊢
      simp [rstep, hp, hv]; omega
  · -- no dispatch
    have hp' : popNow c s i = false := by simpa using hp
    have hsent : (rstep c s i).sent = s.sent := by
      simp only [rstep, hp']
    refine ⟨?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_⟩
    · simp [rstep]
    · simp only [rstep]; try exact decide_eq_decide.mpr Iff.rfl
    · simp only [rstep, h1]; try exact decide_eq_decide.mpr ⟨fun h => h.symm, fun h => h.symm⟩
    · intro hem hr2
      simp [rstep] at hem hr2
      have ha : advNow c s = false := by simp [advNow, hr2]
      cases hq : s.vis with
      | nil => simp [hq] at hem
      | cons e rest => simp [rstep, ha, hq]
    · intro hpr; simp [rstep, hp'] at hpr
    · intro _ hpr; simp [rstep, hp'] at hpr
    · intro hf
      rw [hsent]
      have : (rstep c s i).flag = s.flag := by simp [rstep, hp']
      rw [this]; exact h7 hf
    · rw [hsent]
      by_cases hr : s.popR = true
      · have := h8; simp [hr] at this
        simp only [rstep, hp']
        split <;> simp <;> omega
      · simp at hr
        have ha : advNow c s = false := by simp [advNow, hr]
        simp [rstep, hp', ha]; have := h8; simp [hr] at this; omega
    · intro hfx
      rw [hsent]
      by_cases hr : s.popR = true
      · have h9' := h9 hfx; simp [hr] at h9'
        have hne := h5 hr
        have ha : advNow c s = true := by
          simp [advNow, hr]
          constructor
          · rcases hfx with hfx | hfx
            · cases hw : c.wave
              · simp [hfx]
              · simp [h6 hw hr]
            · simp [h6 hfx hr]
          · cases hq : s.vis with
            | nil => exact absurd hq hne
            | cons _ _ => simp
        simp [rstep, hp', ha]; omega
      · simp at hr
        have ha : advNow c s = false := by simp [advNow, hr]
        simp [rstep, hp', ha]; have := h9 hfx; simp [hr] at this; omega

/-- (a) and (b): for any reachable read-side state (any inputs, any resets). -/
theorem flag_iff (c : RCfg) (hf : c.flagOn = true) (s : RSt) (h : RInv c s) :
    s.flag = true ↔ ∃ d ∈ s.sent, ¬ OnTime d :=
  h.2.2.2.2.2.2.1 hf

theorem no_dup (c : RCfg) (hx : c.rdFix = true ∨ c.wave = true) (s : RSt) (h : RInv c s) :
    noDup s = true := by
  have := h.2.2.2.2.2.2.2.2 hx
  unfold noDup; simp; omega

/-- Runs of the read side alone from reset, with resets anywhere. -/
theorem rinv_run (c : RCfg) (is : List (Option RInp)) :
    RInv c (is.foldl (fun s o => match o with | some i => rstep c s i | none => rreset s) RSt.init) := by
  suffices ∀ (is : List (Option RInp)) s, RInv c s →
      RInv c (is.foldl (fun s o => match o with | some i => rstep c s i | none => rreset s) s) from
    this is _ (rinv_init c)
  intro is
  induction is with
  | nil => intro s h; exact h
  | cons o is ih =>
    intro s h
    cases o with
    | some i => exact ih _ (rinv_step c s i h)
    | none => exact ih _ (rinv_reset c s h)

/-! The composite (core front end + dispatcher). -/

def CInv (c : Cfg) (s : CSt) : Prop :=
  RInv c.r s.r ∧
  (c.lostFlag = true → (s.lost = 0 ∨ s.lflag = true)) ∧
  s.acc = s.infl.length + s.r.vis.length + s.r.adv

theorem rstep_vis_len (c : RCfg) (s : RSt) (i : RInp) (h : RInv c s) :
    (rstep c s i).vis.length + (rstep c s i).adv = s.vis.length + s.adv + i.arr.toList.length := by
  by_cases ha : advNow c s = true
  · have hne : s.vis ≠ [] := by
      simp [advNow] at ha; intro hq; simp [hq] at ha
    cases hq : s.vis with
    | nil => exact absurd hq hne
    | cons e rest => simp [rstep, ha, hq]; omega
  · simp at ha; simp [rstep, ha]; omega

theorem arrival_len (cyc : Nat) (l : List (Nat × Entry)) :
    (arrival cyc l).2.length + (arrival cyc l).1.toList.length = l.length := by
  unfold arrival; split
  · split <;> simp
  · simp

theorem coreStep_inv (c : Cfg) (v : Env) (s : CSt) (h : CInv c s) : CInv c (coreStep c v s) := by
  obtain ⟨hr, hl, ha⟩ := h
  have h1 : ∀ en, CInv c (pushStage c en s) := by
    intro en
    unfold pushStage
    split
    · split
      · refine ⟨hr, hl, ?_⟩; simp; omega
      · refine ⟨hr, ?_, ha⟩; intro hf; right; simp [hf]
    · exact ⟨hr, hl, ha⟩
  have h2 : ∀ en t, CInv c t → CInv c (loadStage en t) := by
    intro en t ht
    unfold loadStage
    split
    · split <;> exact ht
    · exact ht
  exact h2 _ _ (h1 _)

theorem readStage_inv (c : Cfg) (v : Env) (s : CSt) (h : CInv c s) :
    CInv c (readStage c v s) := by
  obtain ⟨hr, hl, ha⟩ := h
  have hlen := rstep_vis_len c.r s.r ⟨(arrival s.cyc s.infl).1, v.ten, v.dt, v.rdy⟩ hr
  have hal := arrival_len s.cyc s.infl
  refine ⟨rinv_step c.r s.r _ hr, hl, ?_⟩
  simp only [readStage] at hlen ⊢; omega

theorem resetStage_inv (c : Cfg) (v : Env) (s : CSt) (h : CInv c s) :
    CInv c (resetStage v s) := by
  unfold resetStage
  split
  · exact ⟨rinv_reset c.r _ h.1, by simp, by simp [rreset]⟩
  · exact h

/-- Every step keeps the invariant: (c) holds in every reachable state. -/
theorem cinv_step (c : Cfg) (s : CSt) (v : Env) (h : CInv c s) : CInv c (cstep c s v) := by
  have h1 := readStage_inv c v s h
  have h2 : CInv c (if s.cyc % 2 = 1 then coreStep c v (readStage c v s) else readStage c v s) := by
    split
    · exact coreStep_inv c v _ h1
    · exact h1
  have h3 := resetStage_inv c v _ h2
  exact ⟨h3.1, h3.2.1, h3.2.2⟩

theorem cinv_run (c : Cfg) (prog : List (Option Int)) (env : List Env) :
    CInv c (crun c prog env) := by
  suffices ∀ (env : List Env) s, CInv c s → CInv c (env.foldl (cstep c) s) from
    this env _ ⟨rinv_init c.r, by simp [CSt.init], by simp [CSt.init, RSt.init]⟩
  intro env
  induction env with
  | nil => intro s h; exact h
  | cons v env ih => intro s h; exact ih _ (cinv_step c s v h)

/-- (c), spelled out for the lab rules. -/
theorem composite_c (c : Cfg) (hf : c.r.flagOn = true) (hl : c.lostFlag = true)
    (prog : List (Option Int)) (env : List Env) :
    let s := crun c prog env
    s.acc = s.infl.length + s.r.vis.length + s.r.adv ∧
    s.r.adv ≤ s.r.sent.length ∧
    (s.r.flag = true ↔ ∃ d ∈ s.r.sent, ¬ OnTime d) ∧
    (s.lost = 0 ∨ s.lflag = true) := by
  have h := cinv_run c prog env
  obtain ⟨hr, hl2, ha⟩ := h
  refine ⟨ha, ?_, flag_iff c.r hf _ hr, hl2 hl⟩
  have := hr.2.2.2.2.2.2.2.1
  split at this <;> omega

end TprocQueue.Late
