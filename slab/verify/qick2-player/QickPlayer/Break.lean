/-
Kernel-checked examples (`decide`): one small program per fault kind, each
with the flag it must set, and the same program made fault-free with no
flag. Each is the smallest case of a mechanism the search finds.

The build: entry lead kE = 3 (the sequencer enters an iteration 3 cycles before its
start), records in the FIFO 1 cycle after they are emitted, decision lead 5, command
notice 4 (a `start` at cycle a starts its block at a + 4, entered at a + 1).
-/
import QickPlayer.Model

namespace QickPlayer.Break
set_option maxRecDepth 8000
open QickPlayer

def c0 : Cfg := { spc := 2, pw := 4, nFrames := 1, nSlots := 1, nLevels := 1, kE := 3, pipe := 1,
                   fifo := 4, dq := 3, dlead := 5, cnotice := 4, lmin := 0 }
def R (bs : List Block) (es : List Entry) (inps : List Inp) (ps : List Pulse := [{}]) (c := c0) : St :=
  run c (Tables.ofLists ps es bs) inps
def go (bs : List Block) (es : List Entry) (inps : List Inp) (ps : List Pulse := [{}]) (c := c0) : Flags :=
  (R bs es inps ps c).flags
def starts (s : St) : List (Nat × Nat) := (pulses s.log).map fun e => (e.t, e.sched)
def idle (n : Nat) : List Inp := List.replicate n {}
def start : Inp := { cmds := [.start 0] }

/-- On time: two entries at dt 0 and 1 in a block of length 2, started at 4 and 5. -/
example : go [⟨0, 2, 2, 1, none, .stop⟩] [⟨0, 0, 0⟩, ⟨0, 1, 0⟩] (start :: idle 8) = {} := by decide
example : starts (R [⟨0, 2, 2, 1, none, .stop⟩] [⟨0, 0, 0⟩, ⟨0, 1, 0⟩] (start :: idle 8)) = [(4, 4), (5, 5)] := by
  decide

/-- Late: two entries at the same cycle (one start per clock): flagged when the second
is emitted (cycle 4, ahead of time), and it starts a cycle late. -/
example : (R [⟨0, 2, 2, 1, none, .stop⟩] [⟨0, 0, 0⟩, ⟨0, 0, 0⟩] (start :: idle 8)).first
            = some ⟨.late, 4, 0, some 1⟩ := by decide

/-- Late: an entry at or past its iteration's end, flagged when it is emitted. -/
example : (R [⟨0, 1, 2, 1, none, .fixed 0⟩] [⟨0, 2, 0⟩] (start :: idle 8)).first
            = some ⟨.late, 3, 0, some 0⟩ := by decide

/-- Late at the command's due cycle: a second start while the first chain runs (time 5,
due at 2) is flagged at 2. After the chain has ended (time 7): on time. -/
example : (R [⟨0, 1, 3, 1, none, .stop⟩] [⟨0, 0, 0⟩] (start :: start :: idle 8)).first
            = some ⟨.late, 2, 0, none⟩ := by decide
example : go [⟨0, 1, 3, 1, none, .stop⟩] [⟨0, 0, 0⟩] (start :: idle 2 ++ start :: idle 8) = {} := by decide

/-- Late at the command's due cycle when the player runs a block forever. -/
example : (R [⟨0, 1, 2, 1, none, .fixed 0⟩] [⟨0, 0, 0⟩] (start :: idle 2 ++ start :: idle 8)).first
            = some ⟨.late, 4, 0, none⟩ := by decide

/-- Overlap: a 3-sample pulse (2 samples per clock) followed on the next cycle. -/
example : (go [⟨0, 2, 2, 1, none, .stop⟩] [⟨0, 0, 0⟩, ⟨0, 1, 0⟩] (start :: idle 8)
            [{ dur := .imm 3 }]).overlap = true := by decide

/-- Stale: a lookup whose bit was never written. The block (started at 4, entered at 1)
has length 5, so the lookup is decided at 9 - 5 = 4 from bits written in [1, 4]. -/
example : (go [⟨0, 0, 5, 1, none, .lookup [0] [none, none]⟩] [] (start :: idle 10)).stale = true := by decide
-- written at 1, when the iteration was entered: valid
example : go [⟨0, 0, 5, 1, none, .lookup [0] [none, none]⟩] []
            (start :: { bus := [(0, true)] } :: idle 10) = {} := by decide
-- written after the decision, though before the block's end: stale
example : (go [⟨0, 0, 5, 1, none, .lookup [0] [none, none]⟩] []
            (start :: idle 4 ++ { bus := [(0, true)] } :: idle 6)).stale = true := by decide
-- written before the iteration was entered: stale
example : (go [⟨0, 0, 5, 1, none, .lookup [0] [none, none]⟩] []
            ({ bus := [(0, true)] } :: start :: idle 10)).stale = true := by decide

/-- The looked-up target starts on time, gapless: a lookup block of length 2 = dlead - kE
(decided at 1, when it is entered) and its target's entry at dt 0 starts at 6. -/
example : go [⟨0, 0, 2, 1, none, .lookup [0] [none, some 1]⟩, ⟨0, 1, 2, 1, none, .stop⟩] [⟨0, 0, 0⟩]
            (start :: { bus := [(0, true)] } :: idle 10) = {} := by decide
example : starts (R [⟨0, 0, 2, 1, none, .lookup [0] [none, some 1]⟩, ⟨0, 1, 2, 1, none, .stop⟩]
            [⟨0, 0, 0⟩] (start :: { bus := [(0, true)] } :: idle 10)) = [(6, 6)] := by decide

/-- Late, at the deadline: with decision lead 6, a lookup block of length 2 is decided
late (at 1, due at 0); its target cannot be entered before 4 (due 3), and its first
record misses its start at 6: the dispatcher's horizon check flags a gap at 6, and it
starts at 7. -/
example : (R [⟨0, 0, 2, 1, none, .lookup [0] [some 1, some 1]⟩, ⟨0, 1, 2, 1, none, .stop⟩] [⟨0, 0, 0⟩]
            (start :: { bus := [(0, true)] } :: idle 10) (c := { c0 with dlead := 6 })).log.filter
            (fun r => match r with | .gap .. => true | .pulse .. => true | _ => false)
          = [.gap 1 6 6, .pulse ⟨7, 6, 0, 1, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 14, 0⟩] := by decide

/-- Late: with a minimum block length of 4, a fixed link out of a 2-cycle block is
taken 4 cycles after the block was entered (late at 5, due 3); a 4-cycle block chains
on time. -/
example : (R [⟨0, 1, 2, 1, none, .fixed 1⟩, ⟨0, 1, 2, 1, none, .stop⟩] [⟨0, 0, 0⟩] (start :: idle 10)
            (c := { c0 with lmin := 4 })).first = some ⟨.late, 5, 0, none⟩ := by decide
example : go [⟨0, 1, 4, 1, none, .fixed 1⟩, ⟨0, 1, 4, 1, none, .stop⟩] [⟨0, 0, 0⟩] (start :: idle 12)
            (c := { c0 with lmin := 4 }) = {} := by decide

/-- Late: a boundary in the cycle after another is taken one cycle later (rule 18): a
one-cycle block repeated twice; two-cycle blocks chain on time. -/
example : (R [⟨0, 1, 1, 2, none, .stop⟩] [⟨0, 0, 0⟩] (start :: idle 8)).first
            = some ⟨.late, 3, 0, none⟩ := by decide
example : go [⟨0, 1, 2, 2, none, .stop⟩] [⟨0, 0, 0⟩] (start :: idle 8) = {} := by decide

/-- Late: a start command with an explicit time and less notice than cnotice (4) is
late at its arrival, never silently early: time 2 sent at 0 starts at 4. With 4 cycles
of notice it is on time. -/
example : (R [⟨0, 1, 2, 1, none, .stop⟩] [⟨0, 0, 0⟩] ({ cmds := [.startAt 0 2] } :: idle 10)).first
            = some ⟨.late, 0, 0, none⟩ := by decide
example : starts (R [⟨0, 1, 2, 1, none, .stop⟩] [⟨0, 0, 0⟩] ({ cmds := [.startAt 0 2] } :: idle 10))
            = [(4, 2)] := by decide
example : go [⟨0, 1, 2, 1, none, .stop⟩] [⟨0, 0, 0⟩] ({ cmds := [.startAt 0 4] } :: idle 10) = {} := by decide

/-- Slots: a write at cycle 1, when the iteration starting at 4 is entered, is seen by
it; one at cycle 2 is not. -/
example : (pulses (R [⟨0, 1, 2, 1, none, .stop⟩] [⟨0, 0, 0⟩] (start :: { cmds := [.slot 0 3] } :: idle 10)
            [{ gain := .slot 0 }]).log).map (·.gain) = [3] := by decide
example : (pulses (R [⟨0, 1, 2, 1, none, .stop⟩] [⟨0, 0, 0⟩] (start :: idle 1 ++ { cmds := [.slot 0 3] } :: idle 10)
            [{ gain := .slot 0 }]).log).map (·.gain) = [0] := by decide

/-- Underrun: a block reads past the loaded schedule. -/
example : (go [⟨0, 2, 3, 1, none, .stop⟩] [⟨0, 0, 0⟩] (start :: idle 8)).underrun = true := by decide

/-- Underrun: a link to a block that is not loaded. -/
example : (go [⟨0, 0, 2, 1, none, .fixed 5⟩] [] (start :: idle 8)).underrun = true := by decide

end QickPlayer.Break
