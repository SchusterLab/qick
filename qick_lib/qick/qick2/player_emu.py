"""Emulator of one QICK II tone player (pure Python).

Same rules as the Lean model in ``slab/verify/qick2-player`` (``QickPlayer/Model.lean``),
cycle for cycle; ``slab/tests/test_qick2_player.py`` replays runs exported from the model
and checks every record. The rules, and the choices made where the proposal left them
open, are in ``slab/notes/qick2-player-model.md``.

One player: a pulse table, a schedule, a block table, frame registers, parameter slots
stepped per loop level, the player's view of the result bus, and sticky flags (late,
overlap, stale result, underrun) with the first fault latched. Two stages: an expander
that runs ``kE`` cycles ahead of time and turns the tables into resolved pulse records,
and a dispatcher that starts each record from a FIFO when its time has come. The generator is
abstracted: each pulse start is one :class:`Ev` record (cycle, sub-clock offset,
frequency, phase, gain, ramp rates, duration); :meth:`Ev.phase_at` and friends give the
values at each sample.

Small example::

    from qick.qick2.player_emu import Cfg, Tables, Player, Slot, Fixed, Inp, Cmd
    tb = Tables(Cfg())
    x90 = tb.pulse(freq=1000, gain=5000, dur=16)
    b0 = tb.block([(x90, 0), (x90, 1)], length=2, reps=10)
    res = Player(tb).run(60, {0: Inp(cmds=[Cmd.start(b0)])})   # starts at cnotice = 24
    assert not res.flags.any() and [e.t for e in res.pulses] == list(range(24, 44))
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Dict, List, Optional, Sequence, Tuple, Union

__all__ = [
    "Cfg", "Slot", "Pulse", "Entry", "Block", "Stop", "Fixed", "Lookup", "Loop",
    "Tables", "Cmd", "Inp", "Ev", "Fault", "Flags", "Result", "Player", "tri", "to_signed",
    "tables_from_json", "inputs_from_json", "cfg_from_json", "played", "owner", "Bounds",
    "static_check",
]


# ----------------------------------------------------------------------------- parameters

@dataclass(frozen=True)
class Cfg:
    """Build parameters. Field widths that do not change behaviour are not here."""
    spc: int = 16          # DAC samples per clock cycle
    pw: int = 32           # frequency / phase / frame word width (bits)
    nFrames: int = 2       # frame registers per tone; frame index taken mod this (ledger: 1 to 8, and not taken mod: checked)
    nSlots: int = 4        # parameter slots per tone; slot index taken mod this
    overlapOK: bool = False  # kept for old traces; must be False: an overlap is an error (the
                             # lab head, 2026-11-30), the newer pulse wins, nothing is summed
    rf: int = 16           # fractional bits of the ramp rates
    gw: int = 16           # gain width (the gain rate is a signed (gw+rf)-bit word)
    sw: int = 32           # slot word width
    nLevels: int = 3       # loop levels that step slots; level index taken mod this
    kE: int = 16           # entry lead: an iteration starting at B is entered at B - kE
                           # (slot writes are seen by iterations entered after them)
    pipe: int = 12         # a record emitted at t is in the dispatcher's FIFO from t + pipe
    fifo: int = 32         # FIFO depth (records emitted and not yet started or dropped)
    dq: int = 4            # iterations outstanding at the emitter (seen two cycles late)
                           # before a boundary or start waits
    dlead: int = 24        # decision lead (the lookahead K): a lookup is decided dlead cycles
                           # before the block's scheduled end, from result bits valid by
                           # then; its target is read in the next dlead - kE cycles
    lw: int = 4            # lookup width: result bits a lookup reads (0..4)
    ledger: bool = False   # frames with rates, preload and updates without a pulse (Tables.frame_load, Pulse.load; the
                           # RTL's FRM = 1, slab/notes/qick2-frames.md)
    frame_check: bool = True     # (ledger) a frame index at or above nFrames is an error here. False: do what the hardware
                                 # does: it reads 0, changes nothing and sets a flag (Player.no_frame; 'unsupported' in an image)
    channel: str = field(default="", compare=False)      # whose tables these are, for error messages
    lmin: int = 6          # minimum block length: a fixed or loop link is taken no earlier
                           # than lmin cycles after the last iteration was entered
    cnotice: int = 24      # a start command must arrive at least cnotice cycles before its
                           # time (else late at arrival); its block word is read in the
                           # first cnotice - kE cycles

    @property
    def mask(self) -> int:
        return 1 << self.pw

    @property
    def emask(self) -> int:
        return 1 << (self.pw + self.rf)

    @property
    def smask(self) -> int:
        return 1 << self.sw


RATE = 8                   # prepared value RATE + k is the rate of frame k, whatever the number of frames


def check_frame(n: int, k: int, channel: str = "", what: str = "frame") -> None:
    """ValueError unless a channel with ``n`` phase frames (frame ledger) has frame ``k``."""
    if not 0 <= k < n:
        raise ValueError(f"{what} {k}: {'channel ' + channel if channel else 'this channel'} has {n} phase frame{'s' * (n > 1)} "
                         f"(0{'..%d' % (n - 1) if n > 1 else ''}); the image's frame_count sets the number (up to 8)")


def tri(n: int) -> int:
    """n(n-1)/2."""
    return n * (n - 1) // 2


def to_signed(w: int, v: int) -> int:
    """Two's-complement reading of a w-bit word (as the model's ``toSigned``)."""
    v %= 1 << w
    return v if v < (1 << w) // 2 else v - (1 << w)


# ----------------------------------------------------------------------------- tables

@dataclass(frozen=True)
class Slot:
    """A pulse field taken from parameter slot ``i``."""
    i: int


Src = Union[int, Slot]


def _get(snap: Sequence[int], nS: int, src: Src) -> int:
    return snap[src.i % nS] if isinstance(src, Slot) else src


@dataclass
class Pulse:
    """Pulse-table entry. Any of freq, phase, gain, dur, inc, frate, grate may be a Slot."""
    freq: Src = 0
    phase: Src = 0
    gain: Src = 0
    env: int = 0
    dur: Src = 1            # DAC samples
    frame: int = 0
    inc: Src = 0
    when: str = "none"      # 'none' | 'before' | 'after' (frame increment) | 'set' (after the pulse, frame = inc)
    toff: Optional[int] = None  # slot holding a start-time offset in cycles
    frate: Src = 0          # frequency rate per sample, rf fractional bits, mod 2^(pw+rf)
    grate: Src = 0          # gain rate per sample, rf fractional bits, signed (gw+rf) bits
    rampEnd: str = "coherent"  # 'coherent' | 'toFrame' (final freq) | 'toFrameStart' (start freq)
    load: bool = False      # (Cfg.ledger) first replace all frames and rates by the prepared ones


@dataclass(frozen=True)
class Entry:
    pulse: int
    dt: int        # cycles from the block iteration's start
    sub: int = 0   # sub-clock offset in samples


@dataclass(frozen=True)
class Stop:
    pass


@dataclass(frozen=True)
class Fixed:
    b: int


@dataclass(frozen=True)
class Lookup:
    """Next block from up to 4 result bits: index bit j = bit ``bits[j]``; ``tgt[index]``
    is a block or None (stop)."""
    bits: Tuple[int, ...]
    tgt: Tuple[Optional[int], ...]


@dataclass(frozen=True)
class Loop:
    """Counted loop on level ``lvl``: while counter+1 < count, step it and go to ``body``;
    then reset it and go to ``exit`` (None = stop)."""
    lvl: int
    count: int
    body: int
    exit: Optional[int] = None


Next = Union[Stop, Fixed, Lookup, Loop]


@dataclass
class Block:
    start: int
    n: int
    len: int
    reps: int = 1
    lvl: Optional[int] = None
    next: Next = field(default_factory=Stop)


class Tables:
    """Pulse table, schedule, block table and slot steps, with a small builder API.

    ``nP``, ``nS``, ``nB`` are the loaded depths (default: everything added); reads past
    them are underruns.
    """

    def __init__(self, cfg: Cfg = Cfg()):
        self.cfg = cfg
        self.pulses: List[Pulse] = []
        self.sched: List[Entry] = []
        self.blocks: List[Block] = []
        self.steps: Dict[Tuple[int, int], int] = {}
        self.nP: Optional[int] = None
        self.nS: Optional[int] = None
        self.nB: Optional[int] = None
        self.fpre: List[int] = [0] * cfg.nFrames      # prepared frames and rates (Cfg.ledger)
        self.frate: List[int] = [0] * cfg.nFrames

    def frame_load(self, preload: Sequence[int], rates: Sequence[int] = ()) -> None:
        """The values a pulse with ``load`` gives every frame, and the rates (phase words per clock cycle)."""
        c = self.cfg
        if not c.ledger:
            raise ValueError("prepared frames need Cfg(ledger=True)")
        check_frame(c.nFrames, max(len(preload), len(rates), 1) - 1, c.channel, "prepared frame")
        self.fpre = [int(x) % c.mask for x in preload] + [0] * (c.nFrames - len(preload))
        self.frate = [int(x) % c.mask for x in rates] + [0] * (c.nFrames - len(rates))

    # builder
    def pulse(self, **kw) -> int:
        """Add a pulse-table entry; returns its index."""
        p = Pulse(**kw)
        if self.cfg.ledger and self.cfg.frame_check:
            check_frame(self.cfg.nFrames, p.frame, self.cfg.channel, "pulse in frame")
        self.pulses.append(p)
        return len(self.pulses) - 1

    def block(self, entries: Sequence[Tuple], length: int, reps: int = 1,
              lvl: Optional[int] = None, next: Next = Stop()) -> int:
        """Add a block of schedule entries ``(pulse, dt[, sub])``; returns its index.

        Checks what the model would flag in any run: times strictly increasing, the last
        start inside the block, length at least 2 (one boundary per two cycles), and at
        least lmin when the next is a
        fixed or loop link (the player fetches the successor during the block), and at
        least dlead - kE when it is a lookup (decided when the last iteration is entered at
        the latest)."""
        es = [Entry(*e) for e in entries]
        for a, b in zip(es, es[1:]):
            if b.dt <= a.dt:
                raise ValueError("schedule times must strictly increase within a block")
        if length < 2 or (es and es[-1].dt >= length):
            raise ValueError("block length must be >= 2 and exceed the last entry's dt")
        if isinstance(next, (Fixed, Loop)) and length < self.cfg.lmin:
            raise ValueError(f"a block with a fixed or loop next must be at least lmin = "
                             f"{self.cfg.lmin} cycles long (merge short blocks)")
        if isinstance(next, Lookup) and self.cfg.lw and length + self.cfg.kE < self.cfg.dlead:
            raise ValueError(f"a block with a lookup next must be at least dlead - kE = "
                             f"{self.cfg.dlead - self.cfg.kE} cycles long (decided in time)")
        start = len(self.sched)
        self.sched.extend(es)
        self.blocks.append(Block(start, len(es), length, reps, lvl, next))
        return len(self.blocks) - 1

    def step(self, slot: int, level: int, value: int) -> None:
        """Slot ``slot`` adds ``value`` (mod 2^sw) each time level ``level`` steps."""
        self.steps[(slot, level)] = value % self.cfg.smask

    # reads (loaded part only)
    def _depth(self, d, lst):
        return len(lst) if d is None else d

    def get_pulse(self, i):
        return self.pulses[i] if i < self._depth(self.nP, self.pulses) else None

    def get_entry(self, i):
        return self.sched[i] if i < self._depth(self.nS, self.sched) else None

    def get_block(self, i):
        return self.blocks[i] if i < self._depth(self.nB, self.blocks) else None

    def get_step(self, i, j):
        return self.steps.get((i, j), 0)


# ----------------------------------------------------------------------------- inputs

@dataclass(frozen=True)
class Cmd:
    kind: str   # 'start' | 'startAt' | 'slot' | 'slotAt' | 'frame' | 'prepare'
    a: int
    b: int = 0
    c: int = 0

    @staticmethod
    def start(block: int) -> "Cmd":
        """Start ``block`` as soon as the notice allows: at this cycle + ``Cfg.cnotice``."""
        return Cmd("start", block)

    @staticmethod
    def start_at(block: int, time: int) -> "Cmd":
        """Start ``block`` at cycle ``time``, sent now (at least ``Cfg.cnotice`` ahead)."""
        return Cmd("startAt", block, time)

    @staticmethod
    def slot(s: int, v: int) -> "Cmd":
        """Write slot s's base."""
        return Cmd("slot", s, v)

    @staticmethod
    def slot_at(s: int, v: int, time: int) -> "Cmd":
        """Write slot s's base for the iterations that start at or after ``time``
        (rule 20): held and applied at ``time - kE``. Late (a slotLate record and the
        late flag) if it arrives after ``time - kE`` (it is then applied at arrival) or
        while an earlier timed write of the same slot is still held (it replaces it)."""
        return Cmd("slotAt", s, v, time)

    @staticmethod
    def frame(f: int, v: int) -> "Cmd":
        return Cmd("frame", f, v)

    @staticmethod
    def prepare(k: int, v: int) -> "Cmd":
        """(``Cfg.ledger``) Prepared value for the next load: frame k, or for k >= 8 the rate of frame
        k - 8 (for every nFrames)."""
        return Cmd("prepare", k, v)


@dataclass
class Inp:
    cmds: List[Cmd] = field(default_factory=list)
    bus: List[Tuple[int, bool]] = field(default_factory=list)  # (bit, value), valid from this cycle


# ----------------------------------------------------------------------------- output

@dataclass(frozen=True)
class Ev:
    """A pulse start as handed to the generator, with its timing check."""
    t: int
    sched: int
    sub: int
    blk: int
    addr: int
    pulse: int
    freq: int
    phase: int
    gain: int
    env: int
    dur: int
    frate: int
    grate: int
    q: int
    frame: int
    ph0: int
    tAbs: int
    prevEnd: int

    def phase_at(self, cfg: Cfg, n: int) -> int:
        """Phase word at sample n of the pulse (n = 0 at its start)."""
        R = 1 << cfg.rf
        return ((self.phase * R + self.freq * R * n + self.frate * tri(n)) % cfg.emask) // R

    def freq_at(self, cfg: Cfg, n: int) -> int:
        R = 1 << cfg.rf
        return ((self.freq * R + self.frate * n) % cfg.emask) // R

    def gain_at(self, cfg: Cfg, n: int) -> int:
        R = 1 << cfg.rf
        return (self.gain * R + self.grate * n) // R

    def samples(self, cfg: Cfg):
        """numpy arrays (phase, freq, gain) over the pulse's dur samples."""
        import numpy as np
        n = range(self.dur)
        return (np.array([self.phase_at(cfg, k) for k in n], dtype=object),
                np.array([self.freq_at(cfg, k) for k in n], dtype=object),
                np.array([self.gain_at(cfg, k) for k in n], dtype=object))


@dataclass(frozen=True)
class Fault:
    kind: str   # 'late' | 'overlap' | 'stale' | 'underrun'
    t: int
    blk: int
    addr: Optional[int]


@dataclass
class Flags:
    late: bool = False
    overlap: bool = False
    stale: bool = False
    underrun: bool = False

    def any(self) -> bool:
        return self.late or self.overlap or self.stale or self.underrun


def rec_faults(cfg: Cfg, r: tuple) -> List[Fault]:
    """The model's ``Rec.faults``: which records are faults."""
    k = r[0]
    if k == "pulse":
        e: Ev = r[1]
        out = []
        if e.t != e.sched:
            out.append(Fault("late", e.t, e.blk, e.addr))
        if e.tAbs < e.prevEnd and not cfg.overlapOK and not (cfg.ledger and e.dur == 0):   # (dur 0: no pulse)
            out.append(Fault("overlap", e.t, e.blk, e.addr))
        return out
    if k in ("bound", "cmd"):
        _, b, s, t = r
        return [Fault("late", t, b, None)] if t + cfg.kE != s else []
    if k == "slotLate":
        _, i, t = r
        return [Fault("late", t, i, None)]
    if k in ("queued", "short", "gap"):
        _, b, s, t = r
        return [Fault("late", t, b, None)]
    if k == "order":
        _, b, a, S, t = r
        return [Fault("late", t, b, a)]
    if k == "decide":
        _, b, s, t, ok = r
        out = [] if t + cfg.dlead == s else [Fault("late", t, b, None)]
        return out + ([] if ok else [Fault("stale", t, b, None)])
    if k == "miss":
        _, w, i, t, b = r
        return [Fault("underrun", t, b, i if w == "entry" else None)]
    raise ValueError(k)


@dataclass
class Result:
    log: List[tuple]
    flags: Flags
    first: Optional[Fault]
    cfg: Cfg

    @property
    def pulses(self) -> List[Ev]:
        return [r[1] for r in self.log if r[0] == "pulse"]

    def faults(self) -> List[Fault]:
        return [f for r in self.log for f in rec_faults(self.cfg, r)]

    def played(self) -> List[int]:
        """Samples each pulse plays under the newer-wins output rule (see :func:`played`)."""
        return played(self.pulses)


# ----------------------------------------------------------------------------- the player

@dataclass
class _Run:
    b: int
    blk: Block
    base: int
    it: int


@dataclass
class _Desc:
    """An iteration handed to the emitter."""
    b: int
    base: int
    dend: int
    start: int
    n: int
    k: int
    avail: int
    snap: List[int]


@dataclass
class _Tok:
    """A record in the FIFO or on its way (ep None: a missing entry or pulse)."""
    arr: int
    S: int
    blk: int
    addr: int
    ep: Optional[Tuple[Entry, Pulse]]
    snap: List[int]


JUMP_MARGIN = 64                     # cycles before the next event from which every one is stepped


class Player:
    """One tone player. ``run(ncycles, inputs)`` from reset; ``inputs`` maps cycle -> Inp
    (or is a list with one Inp per cycle)."""

    can_jump = True                      # False in a player whose step does something every cycle

    def __init__(self, tables: Tables):
        self.tb = tables
        self.cfg = tables.cfg
        self.reset()

    def reset(self):
        c = self.cfg
        self.t = 0
        self.mode: Optional[_Run] = None   # None = idle
        self.pend: List[Tuple[int, int, int]] = []   # (time, block, cycle its word is read)
        self.ev: Optional[int] = None    # last cycle with a boundary or a command start
        self.base = [0] * c.nSlots
        self.spend: Dict[int, Tuple[int, int]] = {}   # timed slot write held: slot -> (value, T)
        self.cnt: Dict[int, int] = {}
        self.acc: Dict[Tuple[int, int], int] = {}
        self.snap = [0] * c.nSlots
        self.frames: Dict[int, int] = {}
        self.no_frame = False                         # (Cfg.frame_check = False) a frame that is not there was named
        self.rate = [0] * c.nFrames                   # active rates; prepared frames and rates
        self.fpre, self.fprw = list(self.tb.fpre), list(self.tb.frate)
        self.bus: Dict[int, Tuple[bool, int]] = {}
        self.busy = 0
        self.dec: Optional[Tuple[int, int]] = None   # current block's lookup: (index, cycle)
        self.went = 0                                 # cycle the current iteration was entered
        self.desc: List[_Desc] = []
        self.fins: List[int] = []
        self.fifo: List[_Tok] = []
        self.lastS: Optional[int] = None
        self.hz: List[Optional[Tuple[int, int]]] = [None] * c.pipe
        self.flags = Flags()
        self.first: Optional[Fault] = None
        self.log: List[tuple] = []

    # slots and loop counters
    def _slots(self) -> List[int]:
        c = self.cfg
        return [(self.base[i] + sum(self.acc.get((i, j), 0) for j in range(c.nLevels))) % c.smask
                for i in range(c.nSlots)]

    def _bump(self, l: int):
        c = self.cfg
        self.cnt[l] = self.cnt.get(l, 0) + 1
        for i in range(c.nSlots):
            self.acc[(i, l)] = (self.acc.get((i, l), 0) + self.tb.get_step(i, l)) % c.smask

    def _clear(self, l: int):
        self.cnt[l] = 0
        for i in range(self.cfg.nSlots):
            self.acc[(i, l)] = 0

    # phase 0
    def _apply(self, inp: Optional[Inp]):
        if inp is None:
            return
        c = self.cfg
        for bit, val in inp.bus:
            self.bus[bit] = (bool(val), self.t)
        for cm in inp.cmds:
            if cm.kind == "start":
                self.pend.append((self.t + c.cnotice, cm.a, self.t + (c.cnotice - c.kE)))
            elif cm.kind == "startAt":
                self.pend.append((cm.b, cm.a, self.t + (c.cnotice - c.kE)))
            elif cm.kind == "slot":
                self.base[cm.a % c.nSlots] = cm.b % c.smask
            elif cm.kind == "slotAt":
                j = cm.a % c.nSlots
                if cm.c < self.t + c.kE:
                    self.base[j] = cm.b % c.smask
                    self.spend.pop(j, None)
                else:
                    self.spend[j] = (cm.b % c.smask, cm.c)
            elif cm.kind == "frame":
                if not c.ledger:
                    self.frames[cm.a % c.nFrames] = cm.b % c.mask
                elif self._has_frame(cm.a, "command for frame"):
                    self.frames[cm.a] = cm.b % c.mask
            elif cm.kind == "prepare" and c.ledger:       # a = frame, or RATE + frame for its rate
                r = cm.a >= RATE
                if self._has_frame(cm.a - RATE * r, "command for the rate of frame" if r else "command for prepared frame"):
                    (self.fprw if r else self.fpre)[cm.a - RATE * r] = cm.b % c.mask
            else:
                raise ValueError(cm.kind)

    def _has_frame(self, k: int, what: str) -> bool:
        c = self.cfg
        if c.frame_check:
            check_frame(c.nFrames, k, c.channel, what)
        self.no_frame |= not 0 <= k < c.nFrames
        return 0 <= k < c.nFrames

    def _apply_slots(self):
        c = self.cfg
        for j in range(c.nSlots):
            w = self.spend.get(j)
            if w is not None and w[1] <= self.t + c.kE:
                self.base[j] = w[0]
                del self.spend[j]

    def _slot_lates(self, inp: Optional[Inp]) -> List[tuple]:
        c = self.cfg
        held = {j for j in self.spend}
        rs = []
        for cm in (inp.cmds if inp else []):
            if cm.kind == "slotAt":
                j = cm.a % c.nSlots
                if cm.c < self.t + c.kE or j in held:
                    rs.append(("slotLate", j, self.t))
                if cm.c >= self.t + c.kE:
                    held.add(j)
                else:
                    held.discard(j)
        return rs

    def _desc_seen(self) -> int:
        # outstanding iterations as the sequencer sees them (a finish two cycles late)
        return len(self.desc) + sum(1 for f in self.fins if self.t < f + 2)

    # entering blocks
    def _hand_over(self, b: int, blk: Block, base: int):
        if blk.n:
            self.desc.append(_Desc(b, base, base + blk.len, blk.start, blk.n, 0, self.t + 2,
                                   list(self.snap)))

    def _enter(self, b: int, base: int) -> List[tuple]:
        blk = self.tb.get_block(b)
        if blk is None:
            self.mode = None
            return [("miss", "block", b, self.t, b)]
        self.mode = _Run(b, blk, base, 0)
        self.snap = self._slots()
        self.dec = None
        self.went = self.t
        self._hand_over(b, blk, base)
        return []

    def _target(self, b: int, D: int, tg) -> List[tuple]:
        # tg: ('some', block-or-None) or None (missing target)
        if tg is None:
            self.mode = None
            return [("miss", "target", b, self.t, b)]
        if tg[1] is None:
            self.mode = None
            return []
        return self._enter(tg[1], D)

    def _read_bits(self, went: int, bits: Sequence[int]) -> Tuple[int, bool]:
        # a bit is valid if written since the iteration was entered (cycle went)
        v, ok = 0, True
        for j in reversed(list(bits)):
            w = self.bus.get(j)
            if w is not None and went <= w[1]:
                v = (1 if w[0] else 0) + 2 * v
            else:
                v, ok = 2 * v, False
        return v, ok

    def _after_last(self, r: _Run, D: int) -> List[tuple]:
        c = self.cfg
        nx = r.blk.next
        if isinstance(nx, Stop):
            self.mode = None
            return []
        if isinstance(nx, Fixed):
            return self._enter(nx.b, D)
        if isinstance(nx, Lookup):
            # decided earlier (phase D), dlead cycles ahead; no lookups without bits
            if c.lw == 0:
                self.mode = None
                return []
            x = self.dec[0] if self.dec is not None else 0
            tg = ("some", nx.tgt[x]) if x < len(nx.tgt) else None
            return self._target(r.b, D, tg)
        if isinstance(nx, Loop):
            l = nx.lvl % c.nLevels
            if self.cnt.get(l, 0) + 1 < nx.count:
                self._bump(l)
                return self._enter(nx.body, D)
            self._clear(l)
            return self._target(r.b, D, ("some", nx.exit))
        raise TypeError(nx)

    def _ev_ok(self) -> bool:
        # at most one boundary or command start per two cycles (rule 18)
        return self.ev is None or self.ev + 1 != self.t

    def _ready(self, r: _Run) -> bool:
        c = self.cfg
        if not self._ev_ok() or self._desc_seen() >= c.dq:
            return False
        if r.it + 1 < r.blk.reps:
            return True
        if isinstance(r.blk.next, Lookup) and c.lw != 0:
            # the target is read in the dlead - kE cycles after the decision
            return self.dec is not None and self.dec[1] + c.dlead <= self.t + c.kE
        if isinstance(r.blk.next, (Fixed, Loop)):
            return self.went + c.lmin <= self.t
        return True

    def _phase_a(self) -> List[tuple]:
        # the sequencer, kE cycles ahead: an iteration ending at D is left at D - kE
        r = self.mode
        c = self.cfg
        if r is None or not (r.base + r.blk.len <= self.t + c.kE and self._ready(r)):
            return []
        D = r.base + r.blk.len
        rb = ("bound", r.b, D, self.t)
        self.ev = self.t
        if r.it + 1 < r.blk.reps:
            if r.blk.lvl is not None:
                self._bump(r.blk.lvl % c.nLevels)
            self.mode = _Run(r.b, r.blk, D, r.it + 1)
            self.snap = self._slots()
            self.dec = None
            self.went = self.t
            self._hand_over(r.b, r.blk, D)
            return [rb]
        if r.blk.lvl is not None:
            self._clear(r.blk.lvl % c.nLevels)
        return [rb] + self._after_last(r, D)

    def _phase_b(self) -> List[tuple]:
        c = self.cfg
        rs = []
        if (self.mode is None and self.pend and self.pend[0][0] <= self.t + c.kE
                and self.pend[0][2] <= self.t and self._ev_ok() and self._desc_seen() < c.dq):
            T, b, _ = self.pend.pop(0)
            self.ev = self.t
            self.cnt = {}
            self.acc = {}
            rs = [("cmd", b, T, self.t)] + self._enter(b, T)
        # a command due now (time t + kE) that is still queued is late now
        return rs + [("queued", b, T, self.t) for T, b, _ in self.pend if T == self.t + c.kE]

    def _phase_d(self) -> List[tuple]:
        # the lookup decision, dlead cycles before the last iteration's scheduled end
        # (or at once, and late, if that time has passed)
        r = self.mode
        if r is None or not isinstance(r.blk.next, Lookup) or self.dec is not None:
            return []
        if r.it + 1 < r.blk.reps or self.cfg.lw == 0:
            return []
        D = r.base + r.blk.len
        if D > self.t + self.cfg.dlead:
            return []
        x, ok = self._read_bits(self.went, list(r.blk.next.bits)[:min(self.cfg.lw, 4)])
        self.dec = (x, self.t)
        return [("decide", r.b, D, self.t, ok)]

    def _phase_c(self) -> List[tuple]:
        # the emitter: one entry of the oldest iteration handed over, if the FIFO has room
        c = self.cfg
        if not self.desc:
            return []
        d = self.desc[0]
        if not (d.avail <= self.t and len(self.fifo) < c.fifo):
            return []
        a = d.start + d.k
        d.k += 1
        if d.k >= d.n:
            self.desc.pop(0)
            self.fins.append(self.t)
        tk = _Tok(self.t + c.pipe, 0, d.b, a, None, d.snap)
        self.fifo.append(tk)
        e = self.tb.get_entry(a)
        if e is None:
            return [("miss", "entry", a, self.t, d.b)]
        p = self.tb.get_pulse(e.pulse)
        if p is None:
            return [("miss", "pulse", e.pulse, self.t, d.b)]
        toff = 0 if p.toff is None else d.snap[p.toff % c.nSlots]
        S = d.base + e.dt + toff
        tk.S, tk.ep = S, (e, p)
        bad = (self.lastS is not None and S <= self.lastS) or d.dend <= S
        self.lastS = S
        return [("order", d.b, a, S, self.t)] if bad else []

    def _horizon(self) -> Optional[Tuple[int, int]]:
        if self.desc:
            return (self.desc[0].base, self.desc[0].b)
        if self.mode is not None:
            return (self.mode.base + self.mode.blk.len, self.mode.b)
        if self.pend:
            return (self.pend[0][0], self.pend[0][1])
        return None

    def _start(self, tk: _Tok) -> tuple:
        c = self.cfg
        e, p = tk.ep
        snap, nS = tk.snap, c.nSlots
        fi = p.frame if c.ledger else p.frame % c.nFrames
        there = not c.ledger or self._has_frame(fi, "pulse in frame")
        inc = _get(snap, nS, p.inc)
        if c.ledger and p.load:
            self.frames, self.rate = dict(enumerate(self.fpre)), list(self.fprw)
        f0 = self.frames.get(fi, 0)
        fb = (f0 + inc) % c.mask if p.when == "before" else f0
        fa = (fb + inc) % c.mask if p.when == "after" else inc % c.mask if p.when == "set" else fb
        dur = _get(snap, nS, p.dur)
        frate = _get(snap, nS, p.frate) % c.emask
        sub = e.sub % c.spc
        tAbs = self.t * c.spc + sub
        # toFrame: a later pulse at the chirp's final frequency freq(dur) = f0 + dF continues
        # its phase: the frame moves by floor(frate tri(dur) / R) - dF (tAbs + dur)
        dF = (frate * dur % c.emask) >> c.rf
        # toFrameStart: a later pulse at the starting frequency f0 continues it: the frame
        # moves by floor(frate tri(dur) / R)
        qa = (frate * tri(dur) % c.emask) >> c.rf
        q = ((qa - dF * (tAbs + dur)) % c.mask if p.rampEnd == "toFrame" else
             qa % c.mask if p.rampEnd == "toFrameStart" else 0)
        fr = _get(snap, nS, p.freq) % c.mask
        ph0 = _get(snap, nS, p.phase)
        ev = Ev(self.t, tk.S, sub, tk.blk, tk.addr, e.pulse, fr, (fr * tAbs + fb + ph0) % c.mask,
                _get(snap, nS, p.gain), p.env, dur, frate,
                to_signed(c.gw + c.rf, _get(snap, nS, p.grate)), q, fb, ph0, tAbs, self.busy)
        if there:
            self.frames[fi] = (fa + q) % c.mask
        self.busy = max(self.busy, tAbs + dur)
        return ("pulse", ev)

    def _phase_p(self) -> List[tuple]:
        # the dispatcher: missing entries are dropped when they reach the FIFO; the head
        # starts once in the FIFO and its time has come; with none in the FIFO, a record
        # may have been due if the expander's horizon (pipe cycles ago) has come
        t = self.t
        self.fifo = [tk for tk in self.fifo if not (tk.ep is None and tk.arr <= t)]
        if self.fifo and self.fifo[0].arr <= t:
            tk = self.fifo[0]
            if tk.S <= t:
                self.fifo.pop(0)
                return [self._start(tk)]
            return []
        h = self.hz[0] if self.hz else None
        if h is not None and h[0] <= t:
            return [("gap", h[1], h[0], t)]
        return []

    def step(self, inp: Optional[Inp] = None) -> List[tuple]:
        """One clock cycle; returns its records."""
        rs = [("short", cm.a, cm.b, self.t) for cm in (inp.cmds if inp else [])
              if cm.kind == "startAt" and cm.b < self.t + self.cfg.cnotice]
        rs += self._slot_lates(inp)
        self._apply(inp)
        self._apply_slots()
        rs += self._phase_a()
        rs += self._phase_b()
        rs += self._phase_d()
        rs += self._phase_c()
        h = self._horizon()
        rs += self._phase_p()
        if self.hz:
            self.hz = self.hz[1:] + [h]
        self.fins = [f for f in self.fins if self.t + 1 < f + 2]
        if self.cfg.ledger:                                # every frame turns at its rate, always
            for k, w in enumerate(self.rate):
                if w:
                    self.frames[k] = (self.frames.get(k, 0) + w) % self.cfg.mask
        for r in rs:
            for f in rec_faults(self.cfg, r):
                setattr(self.flags, f.kind, True)
                if self.first is None:
                    self.first = f
        self.log.extend(rs)
        self.t += 1
        return rs

    def run(self, ncycles: int, inputs: Union[Dict[int, Inp], Sequence[Inp], None] = None, jump: bool = True) -> Result:
        """Reset and run ``ncycles`` cycles. jump: pass over cycles in which nothing can happen (the result is the same)."""
        self.reset()
        get = (inputs.get if isinstance(inputs, dict)
               else (lambda t: inputs[t] if inputs is not None and t < len(inputs) else None))
        if not (jump and self.can_jump) or not (inputs is None or isinstance(inputs, dict)):
            for t in range(ncycles):
                self.step(get(t))
            return Result(self.log, self.flags, self.first, self.cfg)
        times = sorted(t for t in inputs or {} if t >= 0) + [ncycles]
        k = 0
        while self.t < ncycles:
            self.step(get(self.t))
            while times[k] < self.t and k < len(times) - 1:
                k += 1
            self.t = max(self.t, min(self._quiet_until() - JUMP_MARGIN, times[k]))
        return Result(self.log, self.flags, self.first, self.cfg)

    def _quiet_until(self) -> int:
        """The first cycle at which something can happen without a command (the current one if that is not certain): until then
        every step would leave all but the time as it is. Used by ``run`` to pass over waits."""
        c, t, f = self.cfg, self.t, self.fifo
        if self.fins or any(self.rate) or any(tk.ep is None or tk.arr > t for tk in f) or (self.desc and len(f) < c.fifo):
            return t
        h = self._horizon()
        if any(x != h for x in self.hz):
            return t
        due = [T - c.kE for _, T in self.spend.values()] + [T - c.kE for T, _, _ in self.pend] + [n for _, _, n in self.pend if n > t]
        if f:
            due.append(f[0].S)
        elif h is not None:
            due.append(h[0])
        if self.mode is not None:
            due.append(self.mode.base + self.mode.blk.len - c.kE - (c.dlead if isinstance(self.mode.blk.next, Lookup) else 0))
        return min(due) if due else 1 << 62


# ----------------------------------------------------------------------------- the overlap rule
#
# The lab head (2026-11-30): "overlapping pulses should raise an error". Two pulses of one
# tone overlap when the second's first sample is before the first's end (its last sample
# + 1); a zero gap is legal. At run time the sticky overlap flag is set (rec_faults) and the
# output is defined by NEWER WINS: a start ends whatever the tone is playing, the cut pulse
# is not resumed, nothing is summed. Before running, `static_check` rejects every overlap
# the tables allow on any branch outcome. Same definitions as QickPlayer/Overlap.lean.

def played(pulses: Sequence[Ev]) -> List[int]:
    """Samples each pulse plays, pulses in start order: until its end or the next pulse's
    first sample, whichever is first. All equal to ``dur`` exactly when no pulse was cut,
    i.e. (with overlapOK off) exactly when the overlap flag is clear."""
    out = []
    for a, b in zip(pulses, list(pulses[1:]) + [None]):
        out.append(a.dur if b is None else min(a.dur, max(0, b.tAbs - a.tAbs)))
    return out


def owner(pulses: Sequence[Ev], n: int) -> Optional[Tuple[Ev, int]]:
    """The pulse driving absolute sample ``n`` and n's index in it, or None (idle): the last
    pulse started at or before n, if n is before its end."""
    last = None
    for e in pulses:
        if e.tAbs <= n:
            last = e
    if last is not None and n < last.tAbs + last.dur:
        return last, n - last.tAbs
    return None


@dataclass
class Bounds:
    """Inclusive bounds the compiler knows for slot values (slot index -> value). Missing
    slots: 0 .. 2^sw - 1 (nothing assumed)."""
    lo: Dict[int, int] = field(default_factory=dict)
    hi: Dict[int, int] = field(default_factory=dict)


def static_check(tb: Tables, bounds: Optional[Bounds] = None,
                 blocks: Optional[Sequence[int]] = None) -> List[str]:
    """The static overlap check (``Overlap.staticOK``): the problems found, [] = accepted.

    For each loaded block: (1) inside an iteration each entry's latest end is at or before
    the next entry's earliest start; (2) the last entry's spill past the iteration's end
    fits before the first entry of every block that may follow (another repeat, a fixed
    link, every lookup target, a loop's body and exit), or within the whole iteration of an
    empty successor; (3) no spill out of a block after which the chain may stop (a later
    start command may begin at once); (4) everything it refers to is loaded. A time offset
    or duration from a slot is taken at its bounds. Accepted tables have no overlap on any
    path through the block graph (proved in Lean: ``static_no_overlap``); at run time an
    overlap can then only follow a late fault (searched)."""
    c = tb.cfg
    bd = bounds or Bounds()
    nS = c.nSlots
    lo = lambda i: bd.lo.get(i % nS, 0)
    hi = lambda i: bd.hi.get(i % nS, c.smask - 1)
    nP = tb._depth(tb.nP, tb.pulses)
    nSd = tb._depth(tb.nS, tb.sched)
    nB = tb._depth(tb.nB, tb.blocks)

    def pulse(i):
        return tb.pulses[i] if i < len(tb.pulses) else Pulse()

    def entry(a):
        return tb.sched[a] if a < len(tb.sched) else Entry(0, 0, 0)

    def block(i):
        return tb.blocks[i] if i < len(tb.blocks) else Block(0, 0, 0)

    def ent_lo(e):
        p = pulse(e.pulse)
        return (e.dt + (0 if p.toff is None else lo(p.toff))) * c.spc + e.sub % c.spc

    def ent_hi(e):
        p = pulse(e.pulse)
        d = hi(p.dur.i) if isinstance(p.dur, Slot) else p.dur
        return (e.dt + (0 if p.toff is None else hi(p.toff))) * c.spc + e.sub % c.spc + d

    def ents(blk):
        es = [entry(blk.start + k) for k in range(blk.n)]
        return [e for e in es if pulse(e.pulse).dur != 0] if c.ledger else es      # (dur 0: no pulse)

    def spill(blk):
        es = ents(blk)
        return max(0, ent_hi(es[-1]) - blk.len * c.spc) if es else 0

    def admit(blk):
        es = ents(blk)
        return ent_lo(es[0]) if es else blk.len * c.spc

    def lkw(bits):
        return min(len(bits), min(c.lw, 4))

    def succs(b, blk):
        out = [b] if blk.reps > 1 else []
        nx = blk.next
        if isinstance(nx, Fixed):
            out.append(nx.b)
        elif isinstance(nx, Lookup):
            if c.lw:
                out += [t for t in nx.tgt[:2 ** lkw(nx.bits)] if t is not None]
        elif isinstance(nx, Loop):
            out += [nx.body] + ([] if nx.exit is None else [nx.exit])
        return out

    def may_stop(blk):
        nx = blk.next
        if isinstance(nx, Stop):
            return True
        if isinstance(nx, Fixed):
            return False
        if isinstance(nx, Lookup):
            k = 2 ** lkw(nx.bits)
            return c.lw == 0 or len(nx.tgt) < k or None in nx.tgt[:k]
        return nx.exit is None

    probs = []
    for b in (range(nB) if blocks is None else blocks):
        blk = block(b)
        es = ents(blk)
        for k, (x, y) in enumerate(zip(es, es[1:])):
            if ent_hi(x) > ent_lo(y):
                probs.append(f"block {b}: entry {k} (address {blk.start + k}) may end at sample "
                             f"{ent_hi(x)} of its iteration, after entry {k + 1} may start "
                             f"({ent_lo(y)})")
        sp = spill(blk)
        for j in succs(b, blk):
            if sp > admit(block(j)):
                probs.append(f"block {b}: its last pulse may run {sp} samples past the "
                             f"iteration's end, into block {j}, whose first pulse may start "
                             f"{admit(block(j))} samples in")
        if may_stop(blk) and sp:
            probs.append(f"block {b}: its last pulse may run {sp} samples past the iteration's "
                         f"end, and the chain may stop there (a start command may follow at once)")
        for k in range(blk.n):
            if blk.start + k >= nSd or entry(blk.start + k).pulse >= nP:
                probs.append(f"block {b}: entry {k} or its pulse is not loaded")
        for j in succs(b, blk):
            if j >= nB:
                probs.append(f"block {b}: successor {j} is not loaded")
    return probs


# ----------------------------------------------------------------------------- JSON (model export)

def cfg_from_json(d: dict) -> Cfg:
    return Cfg(**{k: d[k] for k in ("spc", "pw", "nFrames", "nSlots", "overlapOK", "rf", "gw",
                                     "sw", "nLevels", "kE", "pipe", "fifo", "dq", "dlead", "lw",
                                     "lmin", "cnotice") if k in d})


def _src(d) -> Src:
    return Slot(d["slot"]) if "slot" in d else d["imm"]


def _next(d) -> Next:
    if "stop" in d:
        return Stop()
    if "fixed" in d:
        return Fixed(d["fixed"])
    if "loop" in d:
        l, n, body, ex = d["loop"]
        return Loop(l, n, body, ex)
    return Lookup(tuple(d["bits"]), tuple(d["tgt"]))


def tables_from_json(case: dict) -> Tables:
    cfg = cfg_from_json(case["cfg"])
    tb = Tables(cfg)
    for p in case["pulses"]:
        tb.pulses.append(Pulse(freq=_src(p["freq"]), phase=_src(p["phase"]), gain=_src(p["gain"]),
                               env=p["env"], dur=_src(p["dur"]), frame=p["frame"], inc=_src(p["inc"]),
                               when=p["when"], toff=p["toff"], frate=_src(p["frate"]),
                               grate=_src(p["grate"]), rampEnd=p["rampEnd"]))
    tb.sched = [Entry(e["pulse"], e["dt"], e["sub"]) for e in case["sched"]]
    tb.blocks = [Block(b["start"], b["n"], b["len"], b["reps"], b["lvl"], _next(b["next"]))
                 for b in case["blocks"]]
    for i, row in enumerate(case.get("steps", [])):
        for j, v in enumerate(row):
            tb.steps[(i, j)] = v
    tb.nP, tb.nS, tb.nB = case["nP"], case["nS"], case["nB"]
    return tb


def inputs_from_json(case: dict) -> Dict[int, Inp]:
    out = {}
    for t, cmds, bus in case["inputs"]:
        out[t] = Inp([Cmd(c[0], *c[1:]) for c in cmds], [(b, v) for b, v in bus])
    return out
