"""Results of one channel: records, pulses as arrays, flags, the first fault, samples."""
from __future__ import annotations

from typing import Iterator, List, Optional

import numpy as np

from ..player_emu import Ev, Flags, Fault

EV_FIELDS = ("t", "sched", "sub", "blk", "addr", "pulse", "freq", "phase", "gain", "env", "dur",
             "frate", "grate", "q", "frame", "ph0", "tAbs", "prevEnd")


def iter_records(log) -> Iterator[tuple]:
    """Records of an engine log in order; pulse records as ("pulse", 18-tuple). A log may
    hold reference records (``Ev`` objects) and closed-form chunks."""
    for r in log:
        if type(r) is tuple:
            if r[0] == "pulse" and type(r[1]) is not tuple:
                e = r[1]
                yield ("pulse", tuple(getattr(e, f) for f in EV_FIELDS))
            else:
                yield r
        else:
            yield from r.records()


class ChannelResult:
    def __init__(self, name: str, cfg, engine):
        self.name = name
        self.cfg = cfg
        self.engine = engine

    @property
    def flags(self) -> Flags:
        return Flags(*self.engine.flags)

    @property
    def first(self) -> Optional[Fault]:
        return self.engine.first

    def records(self) -> Iterator[tuple]:
        return iter_records(self.engine.log)

    def log(self) -> List[tuple]:
        """Every record in the reference emulator's form (``("pulse", Ev)`` for starts)."""
        return [("pulse", Ev(*r[1])) if r[0] == "pulse" else r for r in self.records()]

    def faults(self) -> List[Fault]:
        from ..player_emu import rec_faults
        return [f for r in self.log() for f in rec_faults(self.cfg, r)]

    @property
    def npulses(self) -> int:
        """Pulse starts in the run (also when the records were not kept)."""
        if hasattr(self.engine, "pulse_count"):
            return self.engine.pulse_count()
        n = 0
        for r in self.engine.log:
            if type(r) is tuple:
                n += r[0] == "pulse"
            else:
                n += r.npulses
        return n

    def pulses(self, t0: int = 0, t1: Optional[int] = None) -> np.ndarray:
        """Pulse starts with t in [t0, t1) as a numpy structured array (one int64 field
        per ``Ev`` field; object fields if a value does not fit 64 bits). Closed-form
        chunks are expanded only over the requested window."""
        t1 = (1 << 62) if t1 is None else t1
        parts = []
        rows = []
        for r in self.engine.log:
            if type(r) is tuple:
                if r[0] == "pulse":
                    e = r[1] if type(r[1]) is tuple else tuple(getattr(r[1], f) for f in EV_FIELDS)
                    if t0 <= e[0] < t1:
                        rows.append(e)
            else:
                if rows:
                    parts.append(_rows_to_array(rows))
                    rows = []
                a = r.pulse_array(t0, t1)
                if a is not None and len(a):
                    parts.append(a)
        if rows:
            parts.append(_rows_to_array(rows))
        if not parts:
            return _rows_to_array([])
        if any(p.dtype != parts[0].dtype for p in parts):
            parts = [p.astype(_dtype(object)) for p in parts]
        return np.concatenate(parts)

    def pulse_slots(self) -> Optional[np.ndarray]:
        """(npulses, nSlots) int64: the slot snapshot each pulse of :meth:`pulses` (whole
        run) was resolved with, in the same order; None if the engine did not keep them
        (only readout channels do, and not the reference backend)."""
        e = self.engine
        if not hasattr(e, "ws_array"):
            return None
        ws = e.ws_array()
        nS = self.cfg.nSlots
        parts = []
        k = 0
        rows = 0
        for r in e.log:
            if type(r) is tuple:
                rows += r[0] == "pulse"
                continue
            if hasattr(r, "slot_array"):            # closed-form chunk
                if rows:
                    parts.append(ws[k:k + rows])
                    k += rows
                    rows = 0
                parts.append(r.slot_array())
            else:
                rows += r.npulses
        if rows:
            parts.append(ws[k:k + rows])
            k += rows
        if k != len(ws):
            raise RuntimeError("slot snapshots out of step with the pulse records")
        if not parts:
            return np.zeros((0, nS), dtype=np.int64)
        return np.concatenate(parts)

    def samples(self, env, t0: int, t1: int, **kw) -> np.ndarray:
        """int16 DAC samples of this channel for clock cycles [t0, t1) (16 t0 ... 16 t1 - 1
        in player sample time), bit-exact to the generator model; ``env`` (words, 16, 2)
        I/Q envelope memory. Keywords: see :func:`qick.qick2.emu.samples.render`."""
        from .samples import render
        spc = self.cfg.spc
        return render(self.pulses(0, t1), env, spc * t0, spc * t1, rf=self.cfg.rf, pw=self.cfg.pw, **kw)


_DT = {}


def _dtype(kind=np.int64):
    d = _DT.get(kind)
    if d is None:
        d = _DT[kind] = np.dtype([(f, kind) for f in EV_FIELDS])
    return d


def as_records(a2d: np.ndarray) -> np.ndarray:
    """An (n, 18) int64 array of pulse fields as a structured array (no copy if contiguous)."""
    a = np.ascontiguousarray(a2d, dtype=np.int64)
    return a.view(_dtype()).reshape(-1)


def _rows_to_array(rows) -> np.ndarray:
    try:
        return np.array([tuple(r) for r in rows], dtype=_dtype())
    except OverflowError:
        return np.array([tuple(r) for r in rows], dtype=_dtype(object))


RW = 20                     # row width of the C core's records
_MISS = ("block", "target", "entry", "pulse")


class RowBlock:
    """Records of the C core as an (n, RW) int64 array: column 0 the kind
    (1 pulse, 2 bound, 3 cmd, 4 queued, 5 short, 6 slotLate, 7 order, 8 decide, 9 miss,
    10 gap), then the record's fields in the reference order."""

    def __init__(self, rows: np.ndarray):
        self.rows = rows

    @property
    def npulses(self) -> int:
        return int((self.rows[:, 0] == 1).sum())

    def records(self):
        for r in self.rows.tolist():
            k = r[0]
            if k == 1:
                yield ("pulse", tuple(r[1:19]))
            elif k == 2:
                yield ("bound", r[1], r[2], r[3])
            elif k == 3:
                yield ("cmd", r[1], r[2], r[3])
            elif k == 4:
                yield ("queued", r[1], r[2], r[3])
            elif k == 5:
                yield ("short", r[1], r[2], r[3])
            elif k == 6:
                yield ("slotLate", r[1], r[2])
            elif k == 7:
                yield ("order", r[1], r[2], r[3], r[4])
            elif k == 8:
                yield ("decide", r[1], r[2], r[3], bool(r[4]))
            elif k == 9:
                yield ("miss", _MISS[r[1]], r[2], r[3], r[4])
            elif k == 10:
                yield ("gap", r[1], r[2], r[3])
            else:
                raise ValueError(k)

    def pulse_array(self, t0, t1):
        r = self.rows
        sel = r[:, 0] == 1
        if t0 > 0 or t1 < (1 << 62):
            sel &= (r[:, 1] >= t0) & (r[:, 1] < t1)
        return as_records(r[sel, 1:19])
