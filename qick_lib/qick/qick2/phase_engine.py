"""Reference model of a QICK II *phase group*: mode frames updated by every pulse and by time.

A phase group is a build-time set of tones that share M frames (reference size M = 8: seven
modes and one qubit frame). It is a hardware version of the software ledger
    play the pulse at phase[mode];  then phase[j] += c[j, pulse] for every j
with, in addition, a rate per frame that runs all the time (idle phase). It sits after the
players' dispatchers, in the wave-word path to the generators, so it sees the pulses that were
really started, in true order, whatever branches, loops or random choices produced them.

Rule, per G cycle t (the RTL is pipelined: everything is later by one constant):

- An entry may ``load``: before anything else in its cycle, bank B and rates w are replaced by
  the prepared (shadow) values. Every shot then starts from known frames; the preload and the
  rates can differ from shot to shot.
- A pulse that reads frame m plays with B[m], plus the software offset O[m] if its entry says
  ``offset``. O is not part of the ledger: it is added to that read only.
- B[k] <- B[k] + w[k] + sum over the pulses started in this cycle of C[tone][row][k].
  C is one signed vector per pulse-table entry (per waveform), including the entry of the
  pulsed mode itself (the diagonal, 0 unless calibrated). Pulses that start in the same cycle
  do not see each other's increments.

The rate is an addition in every cycle, not a product rate x time at the read: it holds in gaps
and during pulses, whatever their lengths, and needs no multiplier.

Build option ``R``: an increment proportional to the pulse's duration (samples). Off by default.
``before`` (a pulse sees its own increment) is only useful with R: without it the increment is a
constant that belongs in the pulse's phase field.

Units: unsigned ``width``-bit fractions of a turn; w per G cycle.
"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np


def word(deg: float, width: int = 32) -> int:
    """Degrees (either sign) to the nearest phase word."""
    return int(round(deg / 360.0 * (1 << width))) & ((1 << width) - 1)


def degrees(w: int, width: int = 32) -> float:
    """Phase word to degrees in [-180, 180)."""
    half = 1 << (width - 1)
    return (((int(w) + half) & ((1 << width) - 1)) - half) * 360.0 / (1 << width)


def rate_word(hz: float, g_hz: float, width: int = 32) -> int:
    """A frame rate in Hz to the increment per G cycle (step g_hz / 2^width)."""
    return int(round(hz / g_hz * (1 << width))) & ((1 << width) - 1)


@dataclass
class Entry:
    """What a pulse-table entry does to the group: ``row`` of C (default: the pulse index), the
    frame it reads (None: none), and the flags."""
    row: Optional[int] = None
    read: Optional[int] = None
    before: bool = False
    offset: bool = False
    load: bool = False


@dataclass
class Load:
    """Prepared values taken by one load: preload, rates, and the read offsets of that shot."""
    bank: Sequence[int]
    rate: Sequence[int]
    offset: Sequence[int]


@dataclass
class PhaseGroup:
    M: int = 8
    width: int = 32
    C: Dict[str, np.ndarray] = field(default_factory=dict)        # tone -> (rows, M) int
    R: Dict[str, np.ndarray] = field(default_factory=dict)        # tone -> (rows, M) int, option
    entries: Dict[str, Dict[int, Entry]] = field(default_factory=dict)

    def tone(self, name: str, C: np.ndarray, R: Optional[np.ndarray] = None,
             entries: Optional[Dict[int, Entry]] = None):
        C = np.asarray(C, dtype=object)
        if C.ndim != 2 or C.shape[1] != self.M:
            raise ValueError("C must be (rows, M)")
        self.C[name] = C
        self.R[name] = None if R is None else np.asarray(R, dtype=object)
        self.entries[name] = dict(entries or {})

    def inc(self, tone: str, pulse: int, dur: int) -> List[int]:
        e = self.entries[tone].get(pulse, Entry())
        row = pulse if e.row is None else e.row
        c, r = self.C[tone][row], self.R[tone]
        return [(int(c[k]) + (int(r[row][k]) * int(dur) if r is not None else 0)) & ((1 << self.width) - 1)
                for k in range(self.M)]

    def resolve(self, events: Sequence[Tuple[int, str, int, int]], loads: Sequence[Load] = (),
                snap: Optional[int] = None):
        """The offline predictor. events: (start cycle, tone, pulse index, duration in samples),
        in any order; ``loads``: the prepared values, the k-th taken by the k-th load.
        Returns (frames, bank): frames[i] = what event i adds to its phase (None: reads none);
        bank = the frames at cycle ``snap`` (default: one cycle after the last start), which is
        what a hardware snapshot taken there reads back."""
        mask = (1 << self.width) - 1
        rng = range(self.M)
        order = sorted(range(len(events)), key=lambda i: (events[i][0], events[i][1]))
        B, w, O = [0] * self.M, [0] * self.M, [0] * self.M
        out: List[Optional[int]] = [None] * len(events)
        now, k, nload = (events[order[0]][0] if order else 0), 0, 0
        while k < len(order) and (snap is None or events[order[k]][0] < snap):
            t = events[order[k]][0]
            B = [(B[m] + w[m] * (t - now)) & mask for m in rng]       # w added in every cycle
            now = t
            same = []
            while k < len(order) and events[order[k]][0] == t:
                same.append(order[k])
                k += 1
            ents = {i: self.entries[events[i][1]].get(events[i][2], Entry()) for i in same}
            if any(e.load for e in ents.values()):
                if nload >= len(loads):
                    raise ValueError("load %d at cycle %d has no prepared values" % (nload, t))
                ld = loads[nload]
                nload += 1
                B, w, O = [int(x) & mask for x in ld.bank], [int(x) for x in ld.rate], list(ld.offset)
            S = [0] * self.M
            for i in same:
                inc, e = self.inc(*events[i][1:]), ents[i]
                if e.read is not None:
                    out[i] = (B[e.read] + (inc[e.read] if e.before else 0)
                              + (int(O[e.read]) if e.offset else 0)) & mask
                S = [S[m] + inc[m] for m in rng]
            B = [(B[m] + S[m]) & mask for m in rng]
        end = now + 1 if snap is None else snap
        return out, [(B[m] + w[m] * (end - now)) & mask for m in rng]


def cost_estimate(M: int = 8, updaters: int = 1, readers: int = 2, width: int = 32,
                  rows: int = 256, dur_rates: bool = False) -> dict:
    """Primitive counts for one group (an estimate, not synthesis). ``updaters``: tones whose
    pulses add vectors; ``readers``: tones that read a frame (a tone may be both)."""
    v = M * width
    bram = rows > 64
    mux = -(-M // 4)                                       # LUT6 per bit of an M:1 mux
    lut = (v                                               # B += S'
           + v * updaters                                  # S' = w + sum of the vectors
           + v                                             # load mux
           + readers * (2 * width * mux + 2 * width)       # select B and O, add both to the phase
           + 100)                                          # registers, control
    ram = -(-v // 72) if bram else 0
    if not bram:
        lut += updaters * 8 * -(-v // 7)                   # RAM64M8: 7 bits x 64 per 8 LUTs
    ff = (6 * v                                            # B, w, shadow B and w, O, snapshot
          + updaters * 2 * v + readers * 4 * width + 200)
    return dict(LUT=lut, FF=ff, RAMB36=updaters * ram * (2 if dur_rates else 1),
                DSP=updaters * M if dur_rates else 0)
