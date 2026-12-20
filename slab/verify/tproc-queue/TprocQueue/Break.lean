/-
BREAK: counterexamples found by random search (`lake exe search`,
`Shrink.lean`), kept as kernel-checked examples (`decide`).
Inputs are (we, time, rst) per core cycle; see `Model.lean`.
-/
import TprocQueue.Model

namespace TprocQueue

private def p (t : Nat) : Inp := ⟨true, t, false⟩
private def idle : Inp := ⟨false, 0, false⟩
private def rst : Inp := ⟨false, 0, true⟩

/-- 1. Upstream with TPROC_CFG[11] = 1, depth 8 (cap 7): the shrunk
counterexample, 9 cycles. A push with a time far enough ahead (9) blocks
the head; the next 7 enter behind it, the 9th cycle's push meets a full
queue and is dropped, with nothing to say so. -/
def cexToday : List Inp := p 9 :: List.replicate 8 (p 0)

example : noSilentLoss (run (today 7 true) cexToday) = false := by decide
-- the same input with the pause on (TPROC_CFG[11] = 0) loses nothing
example : noLoss (run (today 7) cexToday) = true := by decide
-- the lab fix with CFG[11] = 1 still drops it, but the flag says so
example : (run (designXpm 4 5 true) (p 99 :: List.replicate 16 (p 0))).lost = 1 ∧
          (run (designXpm 4 5 true) (p 99 :: List.replicate 16 (p 0))).flag = true := by decide

/-- 1b. The same at the real depth (FIFO_DEPTH 9, cap 511): 513 cycles.
Random search with plausible's default sizes (lists up to 100) cannot reach
it; see the note. -/
def cexToday511 : List Inp := p 600 :: List.replicate 512 (p 0)

set_option maxRecDepth 100000 in
example : noSilentLoss (run (today 511 true) cexToday511) = false := by decide

/-- 2. The guard bound is tight: one past `thr + lag ≤ cap` (here the
behavioural FIFO with an unclamped FIFO_GUARD of 1: thr 7, lag 1, cap 7)
loses the push that was in flight when the pause was requested. -/
example : noLoss (run ⟨7, 7, 1, false, true⟩ cexToday) = false := by decide
-- XPM shape (lag 2), thr 6 = cap + 1 - lag
example : noLoss (run ⟨7, 6, 2, false, true⟩ cexToday) = false := by decide

/-- 3. Stale push across a core reset (found unprompted by the search, 3
cycles after shrinking): the core issues a push in its last enabled cycle,
the host resets the core, and the push register, which only `c_rst_ni`
clears (qproc_dispatcher.sv:189-198), delivers the old program's entry into
the freshly flushed queue of the next program. Upstream and the lab fix
alike. -/
def cexStale : List Inp := [p 0, rst, idle]

example : noStale (run (today 511) cexStale) = false := by decide
example : noStale (run (designXpm 9 8) cexStale) = false := by decide

/-- 3b. The likelier way in with the lab fix: the core is paused on an
almost-full queue with a push held, and the host stops and resets it (an
aborted long program). The held entry, with the old program's time stamp,
becomes the head of the next program's queue. Depth 16, FIFO_GUARD 5. -/
def cexStalePaused : List Inp :=
  p 1000 :: List.replicate 12 (p 1000) ++ [rst, idle, idle]

example : noStale (run (designXpm 4 5) cexStalePaused) = false ∧
          (run (designXpm 4 5) cexStalePaused).q.map (·.time) = [1000] := by decide

end TprocQueue
