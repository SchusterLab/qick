/-
Random search, counted. For each property and generator, run `trials`
independent searches of up to 100 draws each with plausible's generators and
its size schedule (draw n of 100 has size n, as in `Testable.runSuite`), and
report how many searches found a counterexample and after how many draws.

    lake exe search
-/
import TprocQueue.Model
import Plausible
open TprocQueue Plausible

/-- Draws until the first failure, or none within `numInst` draws. -/
def firstFail {α} [Arbitrary α] (p : α → Bool) (numInst maxSize : Nat) : IO (Option Nat) := do
  for n in [0:numInst] do
    let x ← (Arbitrary.arbitrary : Gen α).run (n * maxSize / numInst)
    if !p x then return some (n + 1)
  return none

def report {α} [Arbitrary α] (name : String) (p : α → Bool)
    (trials := 200) (numInst := 100) (maxSize := 100) : IO Unit := do
  IO.setRandSeed 20261128
  let mut hits : Array Nat := #[]
  for _ in [0:trials] do
    if let some n ← firstFail p numInst maxSize then hits := hits.push n
  let sorted := hits.qsort (· < ·)
  let med := if sorted.isEmpty then "-" else toString sorted[sorted.size / 2]!
  let mn := if sorted.isEmpty then "-" else toString sorted[0]!
  IO.println s!"{name}: found in {hits.size}/{trials} searches of {numInst} draws; draws to first: min {mn}, median {med}"

/-- Generator A: plausible's default for `List (Bool × Nat × Bool)`:
`we`, time and `rst` all uniform, so a core reset in half the cycles. -/
abbrev GenA := List (Bool × Nat × Bool)
/-- Generator B: no core resets. -/
abbrev GenB := List (Bool × Nat)

def withRst (c : Cfg) (P : St → Bool) (xs : GenA) : Bool := P (run c (xs.map toInp))
def noRst (c : Cfg) (P : St → Bool) (xs : GenB) : Bool :=
  P (run c (xs.map fun x => ⟨x.1, x.2, false⟩))
/-- Today with TPROC_CFG[11] drawn too. -/
def todayAny (cap : Nat) (P : St → Bool) (x : Bool × GenA) : Bool := withRst (today cap x.1) P x.2
def todayAnyB (cap : Nat) (P : St → Bool) (x : Bool × GenB) : Bool := noRst (today cap x.1) P x.2

/-- One step past the bound of `Proofs.no_loss`: thr + lag = cap + 1. -/
def overBound (cap lag : Nat) : Cfg := ⟨cap, cap + 1 - lag, lag, false, true⟩

def main : IO Unit := do
  IO.println "-- BREAK: Today (upstream), depth 8 (cap 7), TPROC_CFG[11] drawn"
  report "A noSilentLoss" (todayAny 7 noSilentLoss)
  report "B noSilentLoss" (todayAnyB 7 noSilentLoss)
  report "A noStale     " (todayAny 7 noStale)
  IO.println "-- Today, depth 512 (cap 511, the real queue)"
  report "B noSilentLoss" (todayAnyB 511 noSilentLoss)
  report "B noSilentLoss, 2000 draws up to size 2000" (todayAnyB 511 noSilentLoss) (trials := 20) (numInst := 2000) (maxSize := 2000)
  IO.println "-- Today with the pause on (TPROC_CFG[11] = 0): expected none"
  report "A noLoss cap 7" (withRst (today 7) noLoss)
  report "B noLoss cap 7" (noRst (today 7) noLoss)
  IO.println "-- Design (lab fix, XPM), depth 16, FIFO_GUARD 5 and 8"
  report "A noSilentLoss g5, CFG[11] drawn" (fun (x : Bool × GenA) => withRst (designXpm 4 5 x.1) noSilentLoss x.2)
  report "B noLoss g5" (noRst (designXpm 4 5) noLoss)
  report "B noLoss g8" (noRst (designXpm 4 8) noLoss)
  report "A noStale g8" (withRst (designXpm 4 8) noStale)
  IO.println "-- Guard bound: one past thr + lag <= cap"
  report "B noLoss cap 7 lag 1" (noRst (overBound 7 1) noLoss)
  report "B noLoss cap 7 lag 2" (noRst (overBound 7 2) noLoss)
  report "B noLoss cap 15 lag 2" (noRst (overBound 15 2) noLoss)
