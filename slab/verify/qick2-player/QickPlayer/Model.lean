/-
QICK II: cycle model of ONE tone player, its view of the result bus, and its
sticky flags. Spec: slab/notes/qick2-proposal.md (draft 2), section 2; the
rules chosen where that note leaves them open are listed in
slab/notes/qick2-player-model.md ("Rules chosen").

Time is counted in player clock cycles t = 0, 1, 2, ... from reset. A cycle
has SPC DAC samples; the absolute sample index of a start is t*SPC + sub.

The player is two stages (sixth version, 2026-11-29):

* the EXPANDER runs `kE` cycles ahead of time. Its SEQUENCER enters the block
  iteration whose scheduled start is B at cycle B - kE (never earlier; later is
  late), takes the slot snapshot, steps the loop counters and decides lookups; it
  hands each iteration with entries to its EMITTER, which turns the entries into
  fully resolved pulse records (absolute start time S = B + dt + time offset, every
  field from the snapshot), one per cycle, without looking at the time;
* the DISPATCHER keeps the records in a FIFO and starts the head when S has come;
  frames, the start phase and overlap are its business. A record emitted at cycle
  t is in the FIFO from t + pipe.

One cycle t, in this order:
  0. inputs of cycle t: result-bus writes (valid from t), slot-base writes, frame
     writes, start commands (queued with their time T and the cycle their block
     word is read, t + cnotice - kE);
  A. boundary: if t + kE >= base + len of the current iteration (for a lookup,
     also dlead - kE cycles after its decision; for a fixed or loop next, lmin
     cycles after the iteration was entered), and the emitter has room: the next
     iteration, or the block's next (stop / fixed / the looked-up target / counted
     loop), scheduled at base + len;
  B. command: if idle and a command is queued, its block word is read and
     t + kE >= its time T: start its block at T;
  D. decision: in the last iteration of a block whose next is a lookup, at
     t = base + len - dlead (or at once, and late, if that is past): read the
     result bits valid by t (written in [entered, t]); stale if any is not;
  C. emit: the oldest iteration handed over at least 2 cycles ago with entries
     left emits its next entry (one per cycle), if the FIFO has room;
  P. dispatch: the FIFO head, once in the FIFO, starts at t if S <= t (late if
     S < t); with no record in the FIFO, a record was due if the expander's
     horizon (pipe cycles ago) is at or before t: late (a "gap").
At most one block is entered per cycle (in A or in B), and no boundary or
command start in the cycle after another (rule 18).

Every timing comparison is recorded in the log with its scheduled and
actual times; `Rec.faults` says which records are faults, and the flags and
the first-fault latch are updated from exactly those records.
-/
namespace QickPlayer

/-- Build parameters (field widths are parameters of the table formats; the
model needs only those that change behaviour). -/
structure Cfg where
  /-- DAC samples per clock cycle. -/
  spc       : Nat := 4
  /-- Width of frequency, phase and frame words (bits). -/
  pw        : Nat := 16
  /-- Frame registers per tone (F). Frame index is taken mod F. -/
  nFrames   : Nat := 2
  /-- Parameter slots per tone (S). Slot index is taken mod S. -/
  nSlots    : Nat := 4
  /-- Build option: two pulses of one tone may overlap (sum) without a flag. -/
  overlapOK : Bool := false
  /-- Fractional bits of the ramp rates (frequency and gain). -/
  rf        : Nat := 0
  /-- Gain word width (the gain rate is a signed (gw+rf)-bit word). -/
  gw        : Nat := 16
  /-- Slot word width. -/
  sw        : Nat := 32
  /-- Loop levels (L): counters that step slots. Level index is taken mod L. -/
  nLevels   : Nat := 3
  /-- Entry lead: the sequencer enters an iteration whose scheduled start is B at cycle
  B - kE. A slot write is seen by the iterations entered after it, i.e. those that start
  kE or more cycles later. -/
  kE        : Nat := 16
  /-- Pipeline: a record emitted at cycle t is in the dispatcher's FIFO from t + pipe
  (at least 1). -/
  pipe      : Nat := 12
  /-- FIFO depth: records emitted and not yet started (or dropped); the emitter emits
  only while fewer are outstanding. -/
  fifo      : Nat := 32
  /-- Iterations handed to the emitter and not yet finished (as the sequencer sees them,
  two cycles late): a boundary or a start waits while this many are outstanding. -/
  dq        : Nat := 4
  /-- Decision lead (the lookahead K): a block's lookup is decided `dlead` cycles before
  its scheduled end, from result bits valid by then; the target is read in the
  following dlead - kE cycles. -/
  dlead     : Nat := 24
  /-- Lookup width: result bits a lookup reads (at most 4; 0 = no lookups). -/
  lw        : Nat := 4
  /-- Minimum block length: the last iteration of a block whose next is fixed or a loop
  ends no earlier than `lmin` cycles after it was entered (its successor's word is
  fetched in that time). -/
  lmin      : Nat := 6
  /-- Command notice: a start command must arrive at least `cnotice` cycles before its
  time (its block word is read in the first cnotice - kE of them); with less it is late
  at its arrival and starts no earlier than arrival + cnotice - kE + kE. -/
  cnotice   : Nat := 24
deriving Repr, DecidableEq

def Cfg.mask (c : Cfg) : Nat := 2 ^ c.pw
/-- Extended phase/frequency word: pw integer bits and rf fractional bits. -/
def Cfg.emask (c : Cfg) : Nat := 2 ^ (c.pw + c.rf)
def Cfg.smask (c : Cfg) : Nat := 2 ^ c.sw

/-- Two's-complement reading of a w-bit word. -/
def toSigned (w v : Nat) : Int :=
  let v := v % 2 ^ w
  if v < 2 ^ w / 2 then (v : Int) else (v : Int) - 2 ^ w

/-- n(n-1)/2, as the ramp's additions build it. -/
def tri : Nat → Nat
  | 0 => 0
  | n + 1 => tri n + n

/-- The closed form, used by compiled code (`tri_eq_triFast`): the unary
recursion overflows the stack for durations taken from wide slots. -/
def triFast (n : Nat) : Nat := n * (n - 1) / 2

theorem two_tri (n : Nat) : 2 * tri n = n * (n - 1) := by
  induction n with
  | zero => rfl
  | succ n ih =>
    simp only [tri, Nat.mul_add, ih, Nat.add_sub_cancel]
    cases n with
    | zero => rfl
    | succ m => simp only [Nat.add_sub_cancel]; grind

@[csimp] theorem tri_eq_triFast : @tri = @triFast := by
  funext n; unfold triFast; rw [← two_tri n, Nat.mul_div_cancel_left _ (by decide)]

/-- A pulse field: an immediate value or a parameter slot. -/
inductive Src where
  | imm  (v : Nat)
  | slot (s : Nat)
deriving Repr, DecidableEq, Inhabited

/-- When a pulse adds its increment to its frame. -/
inductive IncWhen where
  | none | before | after
deriving Repr, DecidableEq, Inhabited

/-- End of a ramped pulse: the tone returns to freq x t_abs (coherent); or the pulse's
frame moves so that a later pulse on it continues the chirp's phase, at the chirp's
final frequency (toFrame) or at its starting frequency (toFrameStart). -/
inductive RampEnd where
  | coherent | toFrame | toFrameStart
deriving Repr, DecidableEq, Inhabited

structure Pulse where
  freq  : Src := .imm 0
  phase : Src := .imm 0
  gain  : Src := .imm 0
  /-- Envelope address (passed to the generator unchanged). -/
  env   : Nat := 0
  /-- Duration in DAC samples (envelope length x stretch + flat-top hold). -/
  dur   : Src := .imm 1
  /-- Frame the pulse uses. -/
  frame : Nat := 0
  /-- Frame increment, and when it is applied. -/
  inc   : Src := .imm 0
  when  : IncWhen := .none
  /-- Slot holding a start-time offset in cycles, added to the entry's time. -/
  toff  : Option Nat := none
  /-- Ramp rates: frequency (per sample, rf fractional bits, mod 2^(pw+rf))
  and gain (per sample, rf fractional bits, signed (gw+rf)-bit). -/
  frate : Src := .imm 0
  grate : Src := .imm 0
  rampEnd : RampEnd := .coherent
deriving Repr, DecidableEq, Inhabited

/-- A schedule entry. -/
structure Entry where
  pulse : Nat
  /-- Start time relative to the block iteration's start, in cycles. -/
  dt    : Nat
  /-- Sub-clock offset in DAC samples (0 .. SPC-1; taken mod SPC). -/
  sub   : Nat := 0
deriving Repr, DecidableEq, Inhabited

/-- What follows a block's last iteration. `lookup bits tgt`: up to 4
result-bus bits (bit j of the index is `bits[j]`), `tgt[index]` is the next
block or `none` = stop. -/
inductive Next where
  | stop
  | fixed  (b : Nat)
  | lookup (bits : List Nat) (tgt : List (Option Nat))
  /-- A counted loop on level `lvl`: if the level's counter + 1 < count, step
  it and go to `body`; otherwise reset it and go to `exit` (none = stop). -/
  | loop (lvl count body : Nat) (exit : Option Nat)
deriving Repr, DecidableEq, Inhabited

structure Block where
  /-- First schedule address and number of entries. -/
  start : Nat
  n     : Nat
  /-- Length of one iteration in cycles. -/
  len   : Nat
  /-- Number of iterations (0 behaves as 1). -/
  reps  : Nat := 1
  /-- Loop level stepped by this block's repeats (reset after the last). -/
  lvl   : Option Nat := none
  next  : Next := .stop
deriving Repr, DecidableEq, Inhabited

/-- Table memories with their loaded depths. Contents past the loaded depth
are arbitrary (`Tables.view` hides them). -/
structure Tables where
  pulses : Nat → Pulse
  nP     : Nat
  sched  : Nat → Entry
  nS     : Nat
  blocks : Nat → Block
  nB     : Nat
  /-- Slot steps per loop level: steps slot level. -/
  steps  : Nat → Nat → Nat := fun _ _ => 0

/-- What the player may read: loaded entries only. -/
structure View where
  pulse : Nat → Option Pulse
  entry : Nat → Option Entry
  block : Nat → Option Block
  step  : Nat → Nat → Nat

def Tables.view (tb : Tables) : View :=
  ⟨fun i => if i < tb.nP then some (tb.pulses i) else none,
   fun i => if i < tb.nS then some (tb.sched i) else none,
   fun i => if i < tb.nB then some (tb.blocks i) else none, tb.steps⟩

/-- Tables from lists (loaded depth = list length). -/
def Tables.ofLists (ps : List Pulse) (es : List Entry) (bs : List Block)
    (steps : Nat → Nat → Nat := fun _ _ => 0) : Tables :=
  ⟨fun i => ps.getD i default, ps.length,
   fun i => es.getD i default, es.length,
   fun i => bs.getD i default, bs.length, steps⟩

inductive Cmd where
  /-- Start block b as soon as the notice allows: at time now + cnotice. -/
  | start (b : Nat)
  /-- Start block b at cycle T, sent now (notice T - now, see `Cfg.cnotice`). -/
  | startAt (b T : Nat)
  /-- Write slot s's base from this cycle (seen by iterations entered from now on). -/
  | slot  (s v : Nat)
  /-- Write slot s's base for the iterations that start at or after T (rule 20): held
  and applied at cycle T - kE. Late (a *slotLate* record) if it arrives after T - kE
  (then applied at arrival: the iterations entered before it miss it), or while an
  earlier timed write of the same slot is still held (it replaces that one). -/
  | slotAt (s v T : Nat)
  /-- Write frame register f at this cycle (before any pulse of the cycle). -/
  | frame (f v : Nat)
deriving Repr, DecidableEq, Inhabited

/-- Inputs of one cycle. -/
structure Inp where
  cmds : List Cmd := []
  /-- Result-bus writes (bit, value), valid from this cycle. -/
  bus  : List (Nat × Bool) := []
deriving Repr, DecidableEq, Inhabited

/-- A pulse start, as handed to the generator, with the timing it was checked
against. -/
structure Ev where
  /-- Cycle of the start and the cycle it was scheduled for. -/
  t      : Nat
  sched  : Nat
  sub    : Nat
  /-- Block, schedule address, pulse index. -/
  blk    : Nat
  addr   : Nat
  pulse  : Nat
  freq   : Nat
  phase  : Nat
  gain   : Nat
  env    : Nat
  dur    : Nat
  /-- Ramp rates as resolved: frequency (mod 2^(pw+rf)), gain (signed). -/
  frate  : Nat
  grate  : Int
  /-- Phase added to the frame at the end of the ramp (0 if coherent). -/
  q      : Nat
  /-- Frame value used (after a "before" increment), pulse phase, t_abs. -/
  frame  : Nat
  ph0    : Nat
  tAbs   : Nat
  /-- Sample at which the previous pulses of this tone end. -/
  prevEnd : Nat
deriving Repr, DecidableEq, Inhabited

/-- What was read and could not be. -/
inductive Miss where
  | block | entry | pulse | target
deriving Repr, DecidableEq, Inhabited

inductive Rec where
  | pulse  (e : Ev)
  /-- Start of an iteration of block b's successor (or of b's next iteration): b's
  iteration ends at `sched`; the boundary was taken at cycle t, due at sched - kE. -/
  | bound  (b sched t : Nat)
  /-- Start of block b by a command of time `sched`, taken at t (due at sched - kE). -/
  | cmd    (b sched t : Nat)
  /-- A start command of block b and time `sched` has not started at its due cycle
  t = sched - kE (the player was busy, or another command went first). -/
  | queued (b sched t : Nat)
  /-- A start command of block b and time `sched` arrived at t with less than
  `cnotice` cycles of notice. -/
  | short (b sched t : Nat)
  /-- The lookup of block b, whose end is scheduled at `sched`, decided at t (due at
  sched - dlead); `ok` = every bit was valid. -/
  | decide (b sched t : Nat) (ok : Bool)
  /-- A read past loaded data: what, index, cycle, current block. -/
  | miss   (what : Miss) (idx t blk : Nat)
  /-- The entry at schedule address a of block b, emitted at t, starts at S: not after
  the previous record's start, or at or after its iteration's end. -/
  | order  (b a S t : Nat)
  /-- At cycle t the FIFO had no record although one may have been due: the expander's
  horizon (the earliest start it could still emit, in block b) was `sched` <= t. -/
  | gap    (b sched t : Nat)
  /-- A timed write of slot `slot` is late at t: it arrived after its time T - kE, or
  while an earlier timed write of the slot was held (rule 20). -/
  | slotLate (slot t : Nat)
deriving Repr, DecidableEq, Inhabited

inductive Kind where
  | late | overlap | stale | underrun
deriving Repr, DecidableEq, Inhabited

/-- A fault: kind, cycle, block, schedule address (if an entry). -/
structure Fault where
  kind : Kind
  t    : Nat
  blk  : Nat
  addr : Option Nat
deriving Repr, DecidableEq, Inhabited

/-- THE FAULT SPEC: which records are faults. -/
def Rec.faults (c : Cfg) : Rec → List Fault
  | .pulse e =>
      (if e.t ≠ e.sched then [⟨.late, e.t, e.blk, some e.addr⟩] else []) ++
      (if e.tAbs < e.prevEnd ∧ c.overlapOK = false then [⟨.overlap, e.t, e.blk, some e.addr⟩] else [])
  | .bound b s t  => if t + c.kE ≠ s then [⟨.late, t, b, none⟩] else []
  | .cmd b s t    => if t + c.kE ≠ s then [⟨.late, t, b, none⟩] else []
  | .queued b _ t  => [⟨.late, t, b, none⟩]
  | .short b _ t   => [⟨.late, t, b, none⟩]
  | .decide b s t ok => (if t + c.dlead ≠ s then [⟨.late, t, b, none⟩] else []) ++
                        (if ok then [] else [⟨.stale, t, b, none⟩])
  | .miss w i t b => [⟨.underrun, t, b, if w = .entry then some i else none⟩]
  | .order b a _ t => [⟨.late, t, b, some a⟩]
  | .gap b _ t => [⟨.late, t, b, none⟩]
  | .slotLate i t => [⟨.late, t, i, none⟩]

structure Flags where
  late     : Bool := false
  overlap  : Bool := false
  stale    : Bool := false
  underrun : Bool := false
deriving Repr, DecidableEq, Inhabited

def Flags.set (fl : Flags) : Kind → Flags
  | .late     => { fl with late := true }
  | .overlap  => { fl with overlap := true }
  | .stale    => { fl with stale := true }
  | .underrun => { fl with underrun := true }

def Flags.addAll (fl : Flags) (fs : List Fault) : Flags :=
  fs.foldl (fun a f => a.set f.kind) fl

def Flags.any (fl : Flags) : Bool := fl.late || fl.overlap || fl.stale || fl.underrun

/-- A running block iteration (the sequencer's). -/
structure Run where
  b    : Nat
  blk  : Block
  base : Nat
  it   : Nat
deriving Repr, DecidableEq, Inhabited

inductive Mode where
  | idle
  | run (r : Run)
deriving Repr, DecidableEq, Inhabited

def upd {α} (f : Nat → α) (i : Nat) (v : α) : Nat → α := fun j => if j = i then v else f j

/-- An iteration handed to the emitter: block, its iteration's start and end, first
schedule address, entries, entries emitted, the cycle from which it may emit, and the
slot snapshot taken when it was entered. -/
structure Desc where
  b     : Nat
  base  : Nat
  dend  : Nat
  start : Nat
  n     : Nat
  k     : Nat
  avail : Nat
  snap  : Nat → Nat

/-- A record in the FIFO (or on its way): the cycle it is in the FIFO from, its start
time, block, schedule address, entry and pulse (`none`: a missing entry or pulse,
dropped before the FIFO), and the iteration's slot snapshot. -/
structure Tok where
  arr  : Nat
  S    : Nat
  blk  : Nat
  addr : Nat
  ep   : Option (Entry × Pulse)
  snap : Nat → Nat

structure Core where
  t      : Nat
  mode   : Mode
  /-- Queued start commands (time, block, cycle its block word is read), in order. -/
  pend   : List (Nat × Nat × Nat)
  /-- Slot bases (written by commands), loop counters, and the per-level
  accumulated steps acc slot level. -/
  base   : Nat → Nat
  /-- Timed slot write held per slot: (value, T). -/
  spend  : Nat → Option (Nat × Nat) := fun _ => none
  cnt    : Nat → Nat
  acc    : Nat → Nat → Nat
  /-- Slot values taken when the current block iteration was entered. -/
  snap   : Nat → Nat
  frames : Nat → Nat
  /-- Result bus: latest write of each bit (value, valid-from cycle). -/
  bus    : Nat → Option (Bool × Nat)
  /-- Sample at which the pulses started so far end. -/
  busy   : Nat
  /-- The current block's lookup, once decided: index and the cycle of the decision. -/
  dec    : Option (Nat × Nat) := none
  /-- The cycle the current block iteration was entered. -/
  went   : Nat := 0
  /-- The last cycle with a boundary (phase A) or a command start (phase B). -/
  ev     : Option Nat := none
  /-- Iterations handed to the emitter, oldest first, and the cycles at which
  iterations were finished recently (the sequencer sees a finish two cycles late). -/
  desc   : List Desc := []
  fins   : List Nat := []
  /-- Records emitted and not yet started or dropped, oldest first. -/
  fifo   : List Tok := []
  /-- Start time of the last record emitted. -/
  lastS  : Option Nat := none
  /-- The expander's horizon after each of the last `pipe` cycles, oldest first. -/
  hz     : List (Option (Nat × Nat)) := []

def Core.init (c : Cfg) : Core :=
  ⟨0, .idle, [], fun _ => 0, fun _ => none, fun _ => 0, fun _ _ => 0, fun _ => 0, fun _ => 0, fun _ => none, 0, none, 0,
   none, [], [], [], none, List.replicate c.pipe none⟩

/-- No boundary or command start in the previous cycle: the player takes at most one
boundary per two cycles (its control handles two cycles per clock of half the rate;
rule 18). -/
def evOk (s : Core) : Bool := decide (s.ev.map (· + 1) ≠ some s.t)

/-- Iterations outstanding at the emitter as the sequencer sees them: those handed over
and not finished, and those finished in the last two cycles. -/
def descSeen (s : Core) : Nat := s.desc.length + (s.fins.filter (fun f => s.t < f + 2)).length

/-- Player state: the core, the sticky flags with the first-fault latch, and
the log (output and timing record, oldest first). -/
structure St where
  core  : Core
  flags : Flags
  first : Option Fault
  log   : List Rec

def St.init (c : Cfg) : St := ⟨Core.init c, {}, none, []⟩

/-! Phase 0: inputs. -/

def applyCmd (c : Cfg) (s : Core) : Cmd → Core
  | .start b   => { s with pend := s.pend ++ [(s.t + c.cnotice, b, s.t + (c.cnotice - c.kE))] }
  | .startAt b T => { s with pend := s.pend ++ [(T, b, s.t + (c.cnotice - c.kE))] }
  | .slot i v  => { s with base := upd s.base (i % c.nSlots) (v % c.smask) }
  | .slotAt i v T =>
    if T < s.t + c.kE then { s with base := upd s.base (i % c.nSlots) (v % c.smask),
                                    spend := upd s.spend (i % c.nSlots) none }
    else { s with spend := upd s.spend (i % c.nSlots) (some (v % c.smask, T)) }
  | .frame f v => { s with frames := upd s.frames (f % c.nFrames) (v % c.mask) }

def applyBus (s : Core) (w : Nat × Bool) : Core :=
  { s with bus := upd s.bus w.1 (some (w.2, s.t)) }

/-- Timed slot writes held to T - kE are applied then, after the cycle's other writes. -/
def applySlots (c : Cfg) (s : Core) : Core :=
  (List.range c.nSlots).foldl (fun s i =>
    match s.spend i with
    | some (v, T) => if T ≤ s.t + c.kE then { s with base := upd s.base i v, spend := upd s.spend i none }
                     else s
    | none => s) s

def applyInp (c : Cfg) (s : Core) (i : Inp) : Core :=
  applySlots c (i.cmds.foldl (applyCmd c) (i.bus.foldl applyBus s))


/-! Slots and loop counters. -/

/-- Current slot values: base + sum of the levels' accumulated steps. -/
def slotsOf (c : Cfg) (s : Core) (i : Nat) : Nat :=
  ((List.range c.nLevels).foldl (fun a j => a + s.acc i j) (s.base i)) % c.smask

/-- Level l's counter steps: every slot adds its step for that level. -/
def bump (c : Cfg) (v : View) (s : Core) (l : Nat) : Core :=
  { s with cnt := upd s.cnt l (s.cnt l + 1),
           acc := fun i j => if j = l then (s.acc i j + v.step i j) % c.smask else s.acc i j }

/-- Level l's counter resets. -/
def clear (s : Core) (l : Nat) : Core :=
  { s with cnt := upd s.cnt l 0, acc := fun i j => if j = l then 0 else s.acc i j }

/-! Phase A/B: entering blocks. -/

/-- Hand the current iteration (entered now with snapshot `sn`) to the emitter. -/
def handOver (s : Core) (b : Nat) (blk : Block) (base : Nat) (sn : Nat → Nat) : List Desc :=
  if blk.n = 0 then s.desc else s.desc ++ [⟨b, base, base + blk.len, blk.start, blk.n, 0, s.t + 2, sn⟩]

/-- Enter iteration 0 of block b with scheduled start `base` (snapshot of the slots). -/
def enter (c : Cfg) (v : View) (s : Core) (b base : Nat) : Core × List Rec :=
  match v.block b with
  | none     => ({ s with mode := .idle }, [.miss .block b s.t b])
  | some blk =>
    let sn := slotsOf c s
    ({ s with mode := .run ⟨b, blk, base, 0⟩, snap := sn, dec := none, went := s.t,
              desc := handOver s b blk base sn }, [])

/-- Read up to 4 result bits for a decision at the current cycle t by an
iteration entered at cycle `went`. A bit is valid if its latest write is
valid from a cycle in [went, t] (for an iteration entered on time, went is its
scheduled start - kE). Invalid bits read as 0. -/
def readBits (s : Core) (base : Nat) : List Nat → Nat × Bool
  | [] => (0, true)
  | j :: js =>
    let (v, ok) := readBits s base js
    match s.bus j with
    | some (x, from_) =>
        if base ≤ from_ then ((if x then 1 else 0) + 2 * v, ok) else (2 * v, false)
    | none => (2 * v, false)

def target (c : Cfg) (v : View) (s : Core) (b D : Nat) (tg : Option (Option Nat)) : Core × List Rec :=
  match tg with
  | some (some b') => enter c v s b' D
  | some none      => ({ s with mode := .idle }, [])
  | none           => ({ s with mode := .idle }, [.miss .target b s.t b])

/-- Level stepping and reset by a block's repeats. -/
def lvlStep (c : Cfg) (v : View) (s : Core) : Option Nat → Core
  | some l => bump c v s (l % c.nLevels)
  | none => s

def lvlReset (c : Cfg) (s : Core) : Option Nat → Core
  | some l => clear s (l % c.nLevels)
  | none => s

/-- After the last iteration of r's block, at its scheduled end D. -/
def afterLast (c : Cfg) (v : View) (s : Core) (r : Run) (D : Nat) : Core × List Rec :=
  match r.blk.next with
  | .stop => ({ s with mode := .idle }, [])
  | .fixed b' => enter c v s b' D
  | .lookup _ tgt =>
    -- decided earlier (phase D), dlead cycles ahead; a build without result bits
    -- (lw = 0) has no lookups: the chain stops
    if c.lw = 0 then ({ s with mode := .idle }, [])
    else target c v s r.b D (tgt[(s.dec.map Prod.fst).getD 0]?)
  | .loop l n body exit =>
    if s.cnt (l % c.nLevels) + 1 < n then enter c v (bump c v s (l % c.nLevels)) body D
    else target c v (clear s (l % c.nLevels)) r.b D (some exit)

def Next.isLookup : Next → Bool
  | .lookup _ _ => true
  | _ => false

/-- Fixed and loop links: the successor's word is fetched when the block is entered. -/
def Next.fetches : Next → Bool
  | .fixed _ => true
  | .loop _ _ _ _ => true
  | _ => false

/-- A last iteration that ends in a lookup may end only when its target has been read,
dlead - kE cycles after its decision; one that ends in a fixed or loop link only `lmin`
cycles after it was entered (the successor is fetched in that time). -/
def ready (c : Cfg) (s : Core) (r : Run) : Bool :=
  evOk s && decide (descSeen s < c.dq) &&
  if r.it + 1 < r.blk.reps then true
  else if r.blk.next.isLookup && c.lw ≠ 0 then
    match s.dec with
    | some (_, td) => decide (td + c.dlead ≤ s.t + c.kE)
    | none => false
  else if r.blk.next.fetches then decide (s.went + c.lmin ≤ s.t)
  else true

def phaseA (c : Cfg) (v : View) (s : Core) : Core × List Rec :=
  match s.mode with
  | .idle => (s, [])
  | .run r =>
    if r.base + r.blk.len ≤ s.t + c.kE ∧ ready c s r = true then
      let rb := Rec.bound r.b (r.base + r.blk.len) s.t
      if r.it + 1 < r.blk.reps then
        let s' := lvlStep c v s r.blk.lvl
        let sn := slotsOf c s'
        let B := r.base + r.blk.len
        ({ s' with mode := .run { r with base := B, it := r.it + 1 },
                   snap := sn, dec := none, went := s'.t, ev := some s'.t,
                   desc := handOver s' r.b r.blk B sn }, [rb])
      else
        let y := afterLast c v (lvlReset c s r.blk.lvl) r (r.base + r.blk.len)
        ({ y.1 with ev := some s.t }, rb :: y.2)
    else (s, [])

/-- A start command resets every loop counter. -/
def startCmd (c : Cfg) (v : View) (s : Core) : Core × List Rec :=
  match s.mode, s.pend with
  | .idle, (T, b, rdy) :: rest =>
    if T ≤ s.t + c.kE ∧ rdy ≤ s.t ∧ evOk s = true ∧ descSeen s < c.dq then
      let y := enter c v { s with pend := rest, cnt := fun _ => 0, acc := fun _ _ => 0 } b T
      ({ y.1 with ev := some s.t }, Rec.cmd b T s.t :: y.2)
    else (s, [])
  | _, _ => (s, [])

/-- Start a queued command if idle; then every queued command due now (its time is
t + kE) and still queued is recorded as late. -/
def phaseB (c : Cfg) (v : View) (s : Core) : Core × List Rec :=
  let x := startCmd c v s
  (x.1, x.2 ++ (x.1.pend.filter (fun q => q.1 = s.t + c.kE)).map (fun q => Rec.queued q.2.1 q.1 s.t))

/-! Phase D: the lookup decision, `dlead` cycles before the last iteration's
scheduled end (or at once, and late, if that time has passed). -/

def phaseD (c : Cfg) (s : Core) : Core × List Rec :=
  match s.mode with
  | .idle => (s, [])
  | .run r =>
    match r.blk.next, s.dec with
    | .lookup bits _, none =>
      if r.it + 1 < r.blk.reps ∨ c.lw = 0 then (s, [])
      else if r.base + r.blk.len ≤ s.t + c.dlead then
        let x := readBits s s.went (bits.take (min c.lw 4))
        ({ s with dec := some (x.1, s.t) }, [.decide r.b (r.base + r.blk.len) s.t x.2])
      else (s, [])
    | _, _ => (s, [])

/-! Phase C: the emitter. -/

def toffOf (c : Cfg) (snap : Nat → Nat) (p : Pulse) : Nat :=
  match p.toff with
  | none   => 0
  | some i => snap (i % c.nSlots)

/-- Out of order: not after the previous record's start, or at or after the end of its
iteration. -/
def badOrder (last : Option Nat) (S dend : Nat) : Bool :=
  (match last with | some l => decide (S ≤ l) | none => false) || decide (dend ≤ S)

/-- Emit entry d.k of iteration d at the current cycle. -/
def emit (c : Cfg) (v : View) (s : Core) (d : Desc) : Core × List Rec :=
  let a := d.start + d.k
  let tk : Tok := ⟨s.t + c.pipe, 0, d.b, a, none, d.snap⟩
  match v.entry a with
  | none => ({ s with fifo := s.fifo ++ [tk] }, [.miss .entry a s.t d.b])
  | some e =>
    match v.pulse e.pulse with
    | none => ({ s with fifo := s.fifo ++ [tk] }, [.miss .pulse e.pulse s.t d.b])
    | some p =>
      let S := d.base + e.dt + toffOf c d.snap p
      ({ s with fifo := s.fifo ++ [{ tk with S := S, ep := some (e, p) }], lastS := some S },
       if badOrder s.lastS S d.dend then [.order d.b a S s.t] else [])

def phaseC (c : Cfg) (v : View) (s : Core) : Core × List Rec :=
  match s.desc with
  | d :: rest =>
    if d.avail ≤ s.t ∧ s.fifo.length < c.fifo then
      let d' := { d with k := d.k + 1 }
      let x := emit c v { s with desc := if d'.k < d'.n then d' :: rest else rest,
                                 fins := if d'.k < d'.n then s.fins else s.fins ++ [s.t] } d
      x
    else (s, [])
  | [] => (s, [])

/-- The expander's horizon after the cycle: no record it emits later starts before
this time (block b). -/
def horizon (s : Core) : Option (Nat × Nat) :=
  match s.desc with
  | d :: _ => some (d.base, d.b)
  | [] =>
    match s.mode with
    | .run r => some (r.base + r.blk.len, r.b)
    | .idle => s.pend.head?.map fun q => (q.1, q.2.1)

/-! Phase P: the dispatcher. -/

def Src.get (snap : Nat → Nat) (nS : Nat) : Src → Nat
  | .imm v  => v
  | .slot i => snap (i % nS)

/-- Phase added to the frame by a continuous ramp end (`toFrame`): a later pulse on the
frame at the chirp's FINAL frequency f1 = freq(dur) = f0 + dF continues the chirp's phase
(its sample at absolute sample tAbs + dur has the chirp's phase(dur)). With
phase(dur) = phase0 + f0 dur + floor(frate tri(dur) / R) and phase0 = f0 tAbs + frame + ph,
the frame must move by floor(frate tri(dur) / R) - dF (tAbs + dur), mod 2^pw. -/
def rampQ (c : Cfg) (frate dur tAbs : Nat) : Nat :=
  let dF := (frate * dur % c.emask) / 2 ^ c.rf
  ((frate * tri dur % c.emask) / 2 ^ c.rf + c.mask - dF * (tAbs + dur) % c.mask) % c.mask

/-- toFrameStart: a later pulse on the frame at the chirp's STARTING frequency f0
continues the chirp's phase: the frame moves by floor(frate tri(dur) / R), mod 2^pw. -/
def rampQ0 (c : Cfg) (frate dur : Nat) : Nat :=
  (frate * tri dur % c.emask) / 2 ^ c.rf % c.mask

def rampEndQ (c : Cfg) : RampEnd → Nat → Nat → Nat → Nat
  | .coherent, _, _, _ => 0
  | .toFrame, frate, dur, tAbs => rampQ c frate dur tAbs
  | .toFrameStart, frate, dur, _ => rampQ0 c frate dur

/-- Start record tk (entry e, pulse p) at the current cycle. All of a pulse's frame
updates (increment, ramp end) are made at its start: pulses starting on later cycles
see them. -/
def startPulse (c : Cfg) (s : Core) (tk : Tok) (e : Entry) (p : Pulse) : Core × List Rec :=
  let get := Src.get tk.snap c.nSlots
  let fi := p.frame % c.nFrames
  let inc := get p.inc
  let f0 := s.frames fi
  let fb := if p.when = .before then (f0 + inc) % c.mask else f0
  let fa := if p.when = .after then (fb + inc) % c.mask else fb
  let dur := get p.dur
  let frate := get p.frate % c.emask
  let sub := e.sub % c.spc
  let tAbs := s.t * c.spc + sub
  let q := rampEndQ c p.rampEnd frate dur tAbs
  let fr := get p.freq % c.mask
  let ph0 := get p.phase
  let ev : Ev := ⟨s.t, tk.S, sub, tk.blk, tk.addr, e.pulse, fr, (fr * tAbs + fb + ph0) % c.mask, get p.gain,
                  p.env, dur, frate, toSigned (c.gw + c.rf) (get p.grate), q, fb, ph0, tAbs, s.busy⟩
  ({ s with frames := upd s.frames fi ((fa + q) % c.mask), busy := max s.busy (tAbs + dur) }, [.pulse ev])

/-- Missing entries and pulses are dropped when they reach the FIFO. -/
def dropVoid (t : Nat) (l : List Tok) : List Tok :=
  l.filter fun tk => !(tk.ep.isNone && tk.arr ≤ t)

def phaseP (c : Cfg) (s : Core) : Core × List Rec :=
  let s := { s with fifo := dropVoid s.t s.fifo }
  let gap : Core × List Rec :=
    match s.hz.head? with
    | some (some (H, b)) => if H ≤ s.t then (s, [.gap b H s.t]) else (s, [])
    | _ => (s, [])
  match s.fifo with
  | tk :: rest =>
    if tk.arr ≤ s.t then
      match tk.ep with
      | some (e, p) =>
        if tk.S ≤ s.t then startPulse c { s with fifo := rest } tk e p else (s, [])
      | none => (s, [])
    else gap
  | [] => gap

/-- Late timed slot writes of a cycle, given the writes held before it. -/
def slotLates (c : Cfg) (t : Nat) (held : Nat → Bool) : List Cmd → List Rec
  | [] => []
  | .slotAt i _ T :: ms =>
    let j := i % c.nSlots
    (if T < t + c.kE || held j then [Rec.slotLate j t] else []) ++
      slotLates c t (upd held j (decide (t + c.kE ≤ T))) ms
  | _ :: ms => slotLates c t held ms

def shorts (c : Cfg) (s : Core) (i : Inp) : List Rec :=
  i.cmds.filterMap (fun
    | .startAt b T => if T < s.t + c.cnotice then some (Rec.short b T s.t) else none
    | _ => none) ++
  slotLates c s.t (fun j => (s.spend j).isSome) i.cmds

/-- One cycle of the core: the new core and the cycle's records. -/
def cstep (c : Cfg) (v : View) (s : Core) (i : Inp) : Core × List Rec :=
  let s0 := applyInp c s i
  let a := phaseA c v s0
  let b := phaseB c v a.1
  let e := phaseD c b.1
  let d := phaseC c v e.1
  let p := phaseP c d.1
  let t := p.1.t
  ({ p.1 with t := t + 1, hz := p.1.hz.tail ++ [horizon d.1],
              fins := p.1.fins.filter (fun f => t + 1 < f + 2) },
   shorts c s i ++ a.2 ++ b.2 ++ e.2 ++ d.2 ++ p.2)

/-- Record a cycle's records: log, flags, first fault. -/
def note (c : Cfg) (s : St) (core : Core) (rs : List Rec) : St :=
  let fs := rs.flatMap (Rec.faults c)
  ⟨core, s.flags.addAll fs, s.first.or fs.head?, s.log ++ rs⟩

def step (c : Cfg) (v : View) (s : St) (i : Inp) : St :=
  let x := cstep c v s.core i
  note c s x.1 x.2

/-- Run from reset, one input per cycle. -/
def run (c : Cfg) (tb : Tables) (is : List Inp) : St :=
  is.foldl (step c tb.view) (St.init c)

/-! Readouts of the log. -/

def Rec.ev? : Rec → Option Ev
  | .pulse e => some e
  | _ => none

def pulses (l : List Rec) : List Ev := l.filterMap Rec.ev?

def allFaults (c : Cfg) (l : List Rec) : List Fault := l.flatMap (Rec.faults c)

end QickPlayer

namespace QickPlayer

/-! What the generator plays: sample n of a pulse (n = 0 at its start). -/

def Ev.phaseAt (c : Cfg) (e : Ev) (n : Nat) : Nat :=
  ((e.phase * 2 ^ c.rf + e.freq * 2 ^ c.rf * n + e.frate * tri n) % c.emask) / 2 ^ c.rf

def Ev.freqAt (c : Cfg) (e : Ev) (n : Nat) : Nat :=
  ((e.freq * 2 ^ c.rf + e.frate * n) % c.emask) / 2 ^ c.rf

def Ev.gainAt (c : Cfg) (e : Ev) (n : Nat) : Int :=
  ((e.gain : Int) * 2 ^ c.rf + e.grate * n) / 2 ^ c.rf

end QickPlayer
