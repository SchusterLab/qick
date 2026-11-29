/-
Kernel-checked examples (`decide`): one small program per fault kind, each
with the flag it must set, and the same program made fault-free with no
flag. Each is the smallest case of a mechanism the search finds.
-/
import QickPlayer.Model

namespace QickPlayer.Break
open QickPlayer

-- decision lead 3 and no minimum block length: the examples' blocks are short
def c0 : Cfg := { spc := 2, pw := 4, nFrames := 1, nSlots := 1, nLevels := 1, dlead := 3, lmin := 0,
                   tlead := 4 }
def go (bs : List Block) (es : List Entry) (inps : List Inp) (ps : List Pulse := [{}]) : Flags :=
  (run c0 (Tables.ofLists ps es bs) inps).flags
def idle (n : Nat) : List Inp := List.replicate n {}
def start : Inp := { cmds := [.start 0] }

/-- On time: two entries at dt 0 and 1 in a block of length 2. No flag. -/
example : go [⟨0, 2, 2, 1, none, .stop⟩] [⟨0, 0, 0⟩, ⟨0, 1, 0⟩] (start :: idle 4) = {} := by decide

/-- Late: two entries at the same cycle (one read per clock). -/
example : (go [⟨0, 2, 2, 1, none, .stop⟩] [⟨0, 0, 0⟩, ⟨0, 0, 0⟩] (start :: idle 4)).late = true := by decide

/-- Late: an entry at or past the block's length delays the block's end. -/
example : (go [⟨0, 1, 1, 1, none, .fixed 0⟩] [⟨0, 1, 0⟩] (start :: idle 4)).late = true := by decide

/-- Late: a second start command while the first chain is running. -/
example : (go [⟨0, 1, 3, 1, none, .stop⟩] [⟨0, 0, 0⟩] (start :: start :: idle 6)).late = true := by decide
-- after the chain has ended: on time
example : go [⟨0, 1, 3, 1, none, .stop⟩] [⟨0, 0, 0⟩] (start :: idle 2 ++ start :: idle 6) = {} := by decide

/-- Late at the block's scheduled end, not later: an entry far past the end
(dt 50 in a block of length 2) is flagged at cycle 2, while it is still
waiting. -/
example : (run c0 (Tables.ofLists [{}] [⟨0, 50, 0⟩] [⟨0, 1, 2, 1, none, .stop⟩]) (start :: idle 4)).first
            = some ⟨.late, 2, 0, none⟩ := by decide

/-- Late at the command's time: a start command that cannot start because the
player runs a block forever is flagged in its own cycle. -/
example : (run c0 (Tables.ofLists [{}] [⟨0, 0, 0⟩] [⟨0, 1, 2, 1, none, .fixed 0⟩])
            (start :: idle 2 ++ start :: idle 3)).first = some ⟨.late, 3, 0, none⟩ := by decide

/-- Overlap: a 3-sample pulse (2 samples per clock) followed on the next cycle. -/
example : (go [⟨0, 2, 2, 1, none, .stop⟩] [⟨0, 0, 0⟩, ⟨0, 1, 0⟩] (start :: idle 4)
            [{ dur := .imm 3 }]).overlap = true := by decide

/-- Stale: a lookup whose bit was never written in the block's iteration.
The block has length 5 and the decision lead is 3, so the lookup is decided at
cycle 2. -/
example : (go [⟨0, 0, 5, 1, none, .lookup [0] [none, none]⟩] [] (start :: idle 7)).stale = true := by decide
-- written during the iteration, by the decision: valid
example : go [⟨0, 0, 5, 1, none, .lookup [0] [none, none]⟩] []
            (start :: idle 1 ++ { bus := [(0, true)] } :: idle 6) = {} := by decide
-- written after the decision (cycle 3), though before the block's end: stale
example : (go [⟨0, 0, 5, 1, none, .lookup [0] [none, none]⟩] []
            (start :: idle 2 ++ { bus := [(0, true)] } :: idle 6)).stale = true := by decide
-- written before the iteration started: stale
example : (go [⟨0, 0, 5, 1, none, .lookup [0] [none, none]⟩] []
            ({ bus := [(0, true)] } :: start :: idle 7)).stale = true := by decide

/-- Late: a lookup block shorter than the decision lead cannot be decided in
time (decided at once, flagged late at the decision). -/
example : (run c0 (Tables.ofLists [{}] [] [⟨0, 0, 2, 1, none, .lookup [0] [none, none]⟩])
            (start :: { bus := [(0, true)] } :: idle 6)).first = some ⟨.late, 0, 0, none⟩ := by decide

/-- The looked-up target starts on time, gapless: a pulse at dt 0 of the target
starts at the lookup block's end (cycle 5). -/
example : (run c0 (Tables.ofLists [{}] [⟨0, 0, 0⟩]
            [⟨0, 0, 5, 1, none, .lookup [0] [none, some 1]⟩, ⟨0, 1, 2, 1, none, .stop⟩])
            (start :: { bus := [(0, true)] } :: idle 7)).flags = {} := by decide
example : (pulses (run c0 (Tables.ofLists [{}] [⟨0, 0, 0⟩]
            [⟨0, 0, 5, 1, none, .lookup [0] [none, some 1]⟩, ⟨0, 1, 2, 1, none, .stop⟩])
            (start :: { bus := [(0, true)] } :: idle 7)).log).map (·.t) = [5] := by decide

/-- Late: an entry with a time-offset slot (value 0) at dt 0 waits tlead (4)
cycles after its iteration is entered; at dt 4 it is on time. -/
example : (run c0 (Tables.ofLists [{ toff := some 0 }] [⟨0, 0, 0⟩] [⟨0, 1, 6, 1, none, .stop⟩])
            (start :: idle 8)).first = some ⟨.late, 4, 0, some 0⟩ := by decide
example : go [⟨0, 1, 6, 1, none, .stop⟩] [⟨0, 4, 0⟩] (start :: idle 8) [{ toff := some 0 }] = {} := by decide

/-- Late: with a minimum block length of 4, a fixed link out of a 2-cycle block is
taken 4 cycles after the block was entered (late at 4, the successor's word is not
there before); a 4-cycle block chains on time. -/
example : (run { c0 with lmin := 4 } (Tables.ofLists [{}] [⟨0, 0, 0⟩]
            [⟨0, 1, 2, 1, none, .fixed 1⟩, ⟨0, 1, 2, 1, none, .stop⟩]) (start :: idle 8)).first
            = some ⟨.late, 4, 0, none⟩ := by decide
example : (run { c0 with lmin := 4 } (Tables.ofLists [{}] [⟨0, 0, 0⟩]
            [⟨0, 1, 4, 1, none, .fixed 1⟩, ⟨0, 1, 4, 1, none, .stop⟩]) (start :: idle 10)).flags
            = {} := by decide

/-- Late: a boundary in the cycle after another is taken one cycle later (rule 18): a
one-cycle block repeated twice ends its second iteration at 3, not 2; two-cycle
blocks chain on time. -/
example : (run c0 (Tables.ofLists [{}] [⟨0, 0, 0⟩] [⟨0, 1, 1, 2, none, .stop⟩]) (start :: idle 6)).first
            = some ⟨.late, 2, 0, none⟩ := by decide
example : go [⟨0, 1, 2, 2, none, .stop⟩] [⟨0, 0, 0⟩] (start :: idle 6) = {} := by decide

/-- Late: a start command with an explicit time and less notice than cnotice (6) is
late at its arrival and starts at arrival + 6; with 6 cycles of notice it is on time. -/
example : (run c0 (Tables.ofLists [{}] [⟨0, 0, 0⟩] [⟨0, 1, 2, 1, none, .stop⟩])
            ({ cmds := [.startAt 0 3] } :: idle 10)).first = some ⟨.late, 0, 0, none⟩ := by decide
example : (pulses (run c0 (Tables.ofLists [{}] [⟨0, 0, 0⟩] [⟨0, 1, 2, 1, none, .stop⟩])
            ({ cmds := [.startAt 0 3] } :: idle 10)).log).map (·.t) = [6] := by decide
example : go [⟨0, 1, 2, 1, none, .stop⟩] [⟨0, 0, 0⟩] ({ cmds := [.startAt 0 6] } :: idle 10) = {} := by decide

/-- Underrun: a block reads past the loaded schedule. -/
example : (go [⟨0, 2, 3, 1, none, .stop⟩] [⟨0, 0, 0⟩] (start :: idle 4)).underrun = true := by decide

/-- Underrun: a link to a block that is not loaded. -/
example : (go [⟨0, 0, 1, 1, none, .fixed 5⟩] [] (start :: idle 4)).underrun = true := by decide

end QickPlayer.Break
