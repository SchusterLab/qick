/-
plausible's own search and shrinking for the late mechanisms (upstream
rules). Not part of the build: every check here finds a counterexample.
    lake env lean LateShrink.lean
The shrunk inputs are kept, decoded, in TprocQueue/LateBreak.lean.
-/
import TprocQueue.LateGen
import Plausible
open TprocQueue.Late Plausible

def clean (g : List Nat) : List (Bool × Nat) :=
  (g.map fun k => (true, 0) :: List.replicate (1 + k % 3) (false, 0)).flatten

-- pushed too close to (or after) its time
#eval Testable.check (∀ x : List (Bool × Nat), goodRun todayCfg {lead := 0} (x, []) = true) (cfg := {randomSeed := some 1})
-- queue order / pop rate (lead 10)
#eval Testable.check (∀ x : List (Bool × Nat), goodRun todayCfg {} (x, []) = true) (cfg := {randomSeed := some 1})
#eval Testable.check (∀ x : List (Bool × Nat), goodRun todayCfg {} (x, []) = true) (cfg := {randomSeed := some 3})
-- clean program + one feature
#eval Testable.check (∀ x : List Nat × List Nat, goodRun todayCfg {xp := true} (clean x.1, x.2) = true) (cfg := {randomSeed := some 1})
#eval Testable.check (∀ x : List Nat × List Nat, goodRun todayCfg {stop := true} (clean x.1, x.2) = true) (cfg := {randomSeed := some 1})
#eval Testable.check (∀ x : List Nat × List Nat, goodRun todayCfg {jump := true} (clean x.1, x.2) = true) (cfg := {randomSeed := some 1})
#eval Testable.check (∀ x : List Nat × List Nat, goodRun (todayCfg true) {rdy := true} (clean x.1, x.2) = true) (cfg := {randomSeed := some 1})
#eval Testable.check (∀ x : List Nat × List Nat,
  noStaleDispatch (crun todayCfg (decodeProg {} (clean x.1)) (decodeEnv {rst := true} x.2)) = true) (cfg := {randomSeed := some 1})
