"""Reference model of a QICK II *phase group*: shared mode frames updated by every pulse.

A phase group is a set of tones (build parameter) that share M mode frames (M of order
10-20). Every pulse a tone of the group starts adds a calibrated vector of M phase
increments to all M frames (a sideband or qubit gate imparting a partial Z on every mode
through its deterministic Stark shift); a pulse may also *read* one mode frame, which is
added to its start phase. The block sits after the players' dispatchers, in the wave-word
path to the generators, so it sees pulses in true start order whatever branches, loops
and random choices produced them: it is correct under feedback by construction, and it
is outside the players' sequencers.

Rule (cycle model; the RTL is pipelined but equivalent, all reads and writes delayed by
one constant latency that the tones' time offsets absorb):

- ``B`` is the bank of M frames (unsigned ``width``-bit turn fractions, 2^width = 360 deg).
- In cycle t, every tone of the group that starts a pulse e reports (pulse index p, its
  duration d in DAC samples). Its increment vector is
      inc_e[k] = C[tone][p][k] + R[tone][p][k] * d            (mod 2^width)
  with C the constant table and R the optional per-sample rate table (a Stark shift that
  lasts while the pulse plays: phase proportional to a swept length).
- A pulse that reads mode m gets frame B_t[m] (the bank holding every increment of pulses
  started before t), plus its own inc_e[m] if its entry says ``before``.
  Pulses starting in the same cycle on different tones do not see each other's increments
  (they overlap in time; the calibration states what each imparts while they overlap).
- At the end of the cycle B_{t+1} = B_t + sum of the inc_e of the cycle.

A pulse that started late or was cut by an overlap still adds its programmed increment;
those cases set the player's flags.
"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np


@dataclass
class Entry:
    """What one pulse-table entry of a tone does to the group: ``row`` of the C and R
    tables (default: the pulse index), the mode it reads (None: reads none) and whether its
    own increment is applied before its read."""
    row: Optional[int] = None
    read: Optional[int] = None
    before: bool = False


@dataclass
class PhaseGroup:
    M: int
    width: int = 32
    C: Dict[str, np.ndarray] = field(default_factory=dict)        # tone -> (rows, M) int
    R: Dict[str, np.ndarray] = field(default_factory=dict)        # tone -> (rows, M) int, optional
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
        mask = (1 << self.width) - 1
        c = self.C[tone][row]
        r = self.R[tone][row] if self.R[tone] is not None else [0] * self.M
        return [(int(c[k]) + int(r[k]) * int(dur)) & mask for k in range(self.M)]

    def resolve(self, events: Sequence[Tuple[int, str, int, int]]):
        """events: (start cycle, tone, pulse index, duration in samples), any order.
        Returns (frames, bank trace): frames[i] = the mode frame event i reads (None if it
        reads none), in the order of ``events``; and the final bank."""
        mask = (1 << self.width) - 1
        order = sorted(range(len(events)), key=lambda i: (events[i][0], events[i][1]))
        B = [0] * self.M
        out: List[Optional[int]] = [None] * len(events)
        k = 0
        while k < len(order):
            t = events[order[k]][0]
            same = []
            while k < len(order) and events[order[k]][0] == t:
                same.append(order[k])
                k += 1
            S = [0] * self.M
            for i in same:
                _, tone, p, d = events[i]
                inc = self.inc(tone, p, d)
                e = self.entries[tone].get(p, Entry())
                if e.read is not None:
                    out[i] = (B[e.read] + (inc[e.read] if e.before else 0)) & mask
                for m in range(self.M):
                    S[m] += inc[m]
            B = [(B[m] + S[m]) & mask for m in range(self.M)]
        return out, B


def cost_estimate(M: int, tones: int, width: int = 32, rows: int = 256, rates: bool = True,
                  rate_bits: int = 16, lat_stages: int = 2) -> dict:
    """Resource estimate of one phase group (est, from primitive counts on UltraScale+:
    LUT6, CARRY8, RAMB36 as 512 x 72, DSP48E2), for the design note."""
    ram_bits_c = M * width
    ramb_c = -(-ram_bits_c // 72) * (-(-rows // 512))          # per tone (one read port each)
    ramb_r = (-(-(M * rate_bits) // 72) * (-(-rows // 512))) if rates else 0
    lut_loop = M * width                                        # B += S, one LUT per bit
    lut_tree = M * width * max(0, tones - 1)                    # S = sum of the tones' vectors
    mux = -(-M // 4) if M > 4 else 1                            # LUT6 per bit for an M:1 mux (approx.)
    lut_read = tones * (width * mux + 2 * width)                # read mux, own inc, add into start phase
    ff = M * width + tones * (M * width * lat_stages + 64)
    dsp = tones * M if rates else 0
    return dict(LUT=lut_loop + lut_tree + lut_read, FF=ff, RAMB36=tones * (ramb_c + ramb_r), DSP=dsp)
