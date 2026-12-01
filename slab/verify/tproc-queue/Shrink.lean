/-
Random search with plausible's own driver, for the shrunk counterexamples.
Not part of the library build (each check that finds a counterexample is an
error). Run:   lake env lean Shrink.lean
Then: lake env lean Check.lean   (axioms of the theorems: no sorryAx, no
Lean.ofReduceBool, i.e. no sorry and no native_decide).

Output on 2026-11-28 (Lean 4.36.0, plausible v4.36.0), abbreviated:
1. np := true, xs := 19 random cycles, "(0 shrinks)": with TPROC_CFG[11]
   quantified first, plausible did not shrink the list at all.
2. TPROC_CFG[11] fixed to 1: xs := [(true, 9), (true, 0) x 8], 27 shrinks
   (Break.lean `cexToday`).
3. noStale: xs := [(true, (0, false)), (true, (0, true)), (false, (0, false))],
   8 shrinks (Break.lean `cexStale`).
4. one past the guard bound (cap 7, thr 7, lag 1): 9 cycles, 27 shrinks.
5. lab fix, depth 16, guard 5, TPROC_CFG[11] = 1: noSilentLoss holds
   (unable to find a counterexample); noLoss fails with 17 cycles, 109 shrinks.
-/
import TprocQueue.Model
import Plausible
open TprocQueue Plausible

def nr (xs : List (Bool × Nat)) : List Inp := xs.map fun x => ⟨x.1, x.2, false⟩

#eval Testable.check (∀ np : Bool, ∀ xs : List (Bool × Nat),
  noSilentLoss (run (today 7 np) (nr xs)) = true) (cfg := {randomSeed := some 1})
#eval Testable.check (∀ xs : List (Bool × Nat),
  noSilentLoss (run (today 7 true) (nr xs)) = true) (cfg := {randomSeed := some 1})
#eval Testable.check (∀ xs : List (Bool × Nat × Bool),
  noStale (run (today 7) (xs.map toInp)) = true) (cfg := {randomSeed := some 2})
#eval Testable.check (∀ xs : List (Bool × Nat),
  noLoss (run ⟨7, 7, 1, false, true⟩ (nr xs)) = true) (cfg := {randomSeed := some 1})
#eval Testable.check (∀ xs : List (Bool × Nat),
  noSilentLoss (run (designXpm 4 5 true) (nr xs)) = true) (cfg := {randomSeed := some 1})
#eval Testable.check (∀ xs : List (Bool × Nat),
  noLoss (run (designXpm 4 5 true) (nr xs)) = true) (cfg := {randomSeed := some 1})
