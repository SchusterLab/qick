"""Whole-system emulation on one time base: N tone players, readout stand-ins, the result
bus, a measurement hook and a bias stand-in.

Time is the player clock (cycles of the generator clock, 599.04 MHz in the ZCU216 build),
counted from the players' common reset.

* **Tone** (:meth:`System.tone`): one tone player with its tables (``player_emu.Tables``).
* **Readout stand-in** (:meth:`System.readout`): the same player machine; each pulse it
  starts is a capture *window* (start ``tAbs``, ``dur`` samples, frequency and phase as
  resolved by the player). The window's result (I, Q, bit) comes from the measurement
  model and its bit is written on the result bus, valid from the window's last cycle +
  ``latency`` (a fixed latency, as the readout design states). The result-bus bit is
  ``bit_of(window)`` (default: the pulse's ``env`` field, read as the window's tag).
  This is the interface the readout block (``lab/qick2-readout``) will fill: a window
  record in, (I, Q, bit) at a fixed latency out.
* **Measurement model**: a callable ``model(window, ctx) -> bit`` or ``(I, Q, bit)``, or an
  object with ``measure(window, ctx)``; ``ctx.pulses(name, t0, t1)`` gives the pulses a
  channel started in [t0, t1), so a qubit model can follow the drive. ``BitStream``
  supplies fixed bits. A model gets ``rng`` (``numpy.random.Generator`` seeded from
  ``System(seed=...)``): runs are deterministic given the seed.
* **Conductor stand-in**: commands and result-bus writes at fixed cycles
  (:meth:`System.send`, :meth:`System.bits`), as the tProc or an RV32 core would send.
* **Bias stand-in** (:meth:`System.bias`): ``qick.qick2.bias_emu`` (the bias player's
  reference model, already event driven) run on its own clock and mapped onto this time
  base by a clock ratio.

Feedback: if some tone's or readout's tables look up a result-bus bit, the system runs in
lockstep (every engine advanced to each event in time order, results delivered as they
come). Otherwise every engine runs on its own (and may use closed-form loops) and the
measurement model is called afterwards, window by window in time order, with the same
arguments and the same random stream: the same results either way.
"""
from __future__ import annotations

import heapq
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from ..player_emu import Cmd, Inp, Lookup, Tables, Ev, Flags, Fault, Player as RefPlayer
from . import backend as _backend
from .records import ChannelResult, EV_FIELDS, _dtype, _rows_to_array, as_records

INF = 1 << 62


@dataclass(frozen=True)
class Window:
    """A capture window of a readout stand-in."""
    ch: str
    n: int          # window number on this readout
    t: int          # start cycle
    tAbs: int       # start sample
    dur: int        # samples
    last: int       # cycle of the last sample
    bit: int        # result-bus bit
    freq: int
    phase: int
    pulse: int      # pulse-table index (which kind of window)
    valid_at: int   # cycle from which the result bit is valid


@dataclass
class Measurement:
    window: Window
    I: Optional[float]
    Q: Optional[float]
    bit: bool


class BitStream:
    """Measurement model that returns supplied bits in window order (then ``default``)."""

    def __init__(self, bits: Sequence[int], default: int = 0):
        self.bits = list(bits)
        self.i = 0
        self.default = default

    def measure(self, w: Window, ctx) -> Tuple[None, None, bool]:
        b = self.bits[self.i] if self.i < len(self.bits) else self.default
        self.i += 1
        return None, None, bool(b)


class _Ctx:
    def __init__(self, sysm: "System"):
        self.sys = sysm
        self.rng = sysm.rng

    def pulses(self, name: str, t0: int = 0, t1: int = INF) -> List[tuple]:
        """Pulse records of channel ``name`` started in [t0, t1), as far as the emulation
        has reached: a numpy structured array, one int64 field per ``player_emu.Ev``
        field (``t``, ``pulse``, ``freq``, ...), in start order."""
        return self.sys._pulses_between(name, t0, t1)


class _Chan:
    def __init__(self, name, tables, kind, **kw):
        self.name = name
        self.tables = tables
        self.kind = kind
        self.kw = kw
        self.inputs: Dict[int, Inp] = {}
        self.engine = None


class RefEngine:
    """The reference emulator behind the engine interface (stepped every cycle)."""
    backend = "ref"

    def __init__(self, tables: Tables):
        self.p = RefPlayer(tables)
        self.cfg = tables.cfg
        self.p.reset()

    @property
    def t(self):
        return self.p.t

    @property
    def log(self):
        return self.p.log

    def next_event(self):
        return self.p.t

    def pulse_count(self):
        return sum(1 for r in self.p.log if r[0] == "pulse")

    def skip_to(self, c):
        while self.p.t < c:
            self.p.step(None)

    def step(self, inp=None):
        return self.p.step(inp)

    def run_until(self, until, inputs=None):
        inputs = inputs or {}
        while self.p.t < until:
            self.p.step(inputs.get(self.p.t))

    @property
    def flags(self):
        f = self.p.flags
        return [f.late, f.overlap, f.stale, f.underrun]

    @property
    def first(self):
        return self.p.first


def make_engine(tables: Tables, backend: str = "auto", macro: bool = True):
    if backend == "ref":
        return RefEngine(tables)
    return _backend.engine(tables, backend=backend, macro=macro)


class System:
    """See the module docstring."""

    def __init__(self, backend: str = "auto", macro: bool = True, seed: int = 0):
        self.backend = backend
        self.macro = macro
        self.seed = seed
        self.chans: Dict[str, _Chan] = {}
        self.bus_writes: Dict[int, List[Tuple[int, bool]]] = {}
        self.model = None
        self.biases = []

    # ------------------------------------------------------------------ building
    def tone(self, name: str, tables: Tables) -> str:
        self.chans[name] = _Chan(name, tables, "tone")
        return name

    def readout(self, name: str, tables: Tables, latency: Optional[int] = None,
                bit_of: Optional[Callable[[tuple], int]] = None) -> str:
        from ..timing import timing
        if latency is None:
            latency = timing()["readout_standin"]["result_latency_cycles"]
        if latency < 1:
            raise ValueError("a result needs at least one cycle after its window")
        self.chans[name] = _Chan(name, tables, "readout", latency=latency,
                                 bit_of=bit_of or (lambda ev: ev[9]), bit_of_default=bit_of is None)
        return name

    def measure_with(self, model):
        """The measurement model (see the module docstring)."""
        self.model = model

    def send(self, t: int, name: str, *cmds: Cmd):
        """Commands arriving at channel ``name`` in cycle t."""
        self.chans[name].inputs.setdefault(t, Inp()).cmds.extend(cmds)

    def bits(self, t: int, writes: Sequence[Tuple[int, bool]]):
        """Result-bus writes valid from cycle t, seen by every player (a conductor's)."""
        self.bus_writes.setdefault(t, []).extend((int(b), bool(v)) for b, v in writes)

    def bias(self, name: str, events: Sequence[tuple], until: int, ratio: Fraction,
             cfg=None, g0: int = 10, dac_codes=None):
        """Bias stand-in: ``qick.qick2.bias_emu.Player(cfg, g0, dac_codes).run(events,
        until)`` on the bias clock; its updates are reported in player cycles,
        ``floor(bias_clock * ratio)`` (ratio = player clock / bias clock)."""
        self.biases.append((name, events, until, Fraction(ratio), cfg, g0, dac_codes))

    # ------------------------------------------------------------------ running
    def _feedback(self) -> bool:
        for ch in self.chans.values():
            for b in ch.tables.blocks:
                if isinstance(b.next, Lookup) and ch.tables.cfg.lw:
                    return True
        return False

    def run(self, until: int, keep: bool = True) -> "SysResult":
        """Run every channel from reset to cycle ``until`` (exclusive).

        ``keep=False`` (feedback runs only) drops the records as the run goes: flags, the
        first fault, pulse counts and every measurement are kept, and the measurement
        model sees the pulses since the previous measurement. For runs too long to keep
        every record (e.g. 10^5 shots of a long sequence)."""
        self.rng = np.random.default_rng(self.seed)
        self.ctx = _Ctx(self)
        self.results: List[Measurement] = []
        self.lockstep = self._feedback() and any(c.kind == "readout" for c in self.chans.values())
        self.keep = keep or not self.lockstep
        for ch in self.chans.values():
            # closed-form loops only without feedback (results arrive as inputs)
            ch.engine = make_engine(ch.tables, self.backend, self.macro and not self.lockstep)
            ch.buf = _PulseBuf()
            ch._all = None
            ch.nwin = 0
            ch.npulse_dropped = 0
        if self.lockstep:
            if all(getattr(c.engine, "backend", "") == "c" for c in self.chans.values()):
                self._run_lockstep_c(until)
            else:
                self._run_lockstep_py(until)
        else:
            self._run_independent(until)
        return SysResult(self, until)

    def _inputs_for(self, ch: _Chan, extra=None) -> Dict[int, Inp]:
        ins = {t: Inp(list(i.cmds), list(i.bus)) for t, i in ch.inputs.items()}
        for t, ws in self.bus_writes.items():
            ins.setdefault(t, Inp()).bus.extend(ws)
        for t, ws in (extra or {}).items():
            ins.setdefault(t, Inp()).bus.extend(ws)
        return ins

    def _run_independent(self, until):
        for ch in self.chans.values():
            ch.engine.run_until(until, self._inputs_for(ch))
        # measurement afterwards, in the lockstep order: last cycle, start, channel, number
        parts = []
        for ci, ch in enumerate(self.chans.values()):
            if ch.kind != "readout":
                continue
            a = ChannelResult(ch.name, ch.tables.cfg, ch.engine).pulses()
            ch._all = a
            if not len(a):
                continue
            spc = ch.tables.cfg.spc
            last = (a["tAbs"] + np.maximum(a["dur"], 1) - 1) // spc
            parts.append((ci, ch, a, last))
        if not parts:
            return
        ci_all = np.concatenate([np.full(len(a), ci) for ci, _, a, _ in parts])
        n_all = np.concatenate([np.arange(len(a)) for _, _, a, _ in parts])
        last_all = np.concatenate([l for _, _, _, l in parts])
        t_all = np.concatenate([a["t"] for _, _, a, _ in parts])
        order = np.lexsort((n_all, ci_all, t_all, last_all))
        byci = {ci: (ch, a, last) for ci, ch, a, last in parts}
        rows = {ci: a.view(np.int64).reshape(len(a), -1) if a.dtype.fields and
                all(a.dtype[f] == np.int64 for f in a.dtype.names) else None
                for ci, _, a, _ in parts}
        for ci, n in zip(ci_all[order].tolist(), n_all[order].tolist()):
            ch, a, last = byci[ci]
            r = rows[ci]
            ev = tuple(r[n].tolist()) if r is not None else tuple(int(a[f][n]) for f in EV_FIELDS)
            self._measure(self._window(ch, n, ev))

    def _window(self, ch, n, ev) -> Window:
        spc = ch.tables.cfg.spc
        last = (ev[16] + max(ev[10], 1) - 1) // spc
        return Window(ch.name, n, ev[0], ev[16], ev[10], last, ch.kw["bit_of"](ev),
                      ev[6], ev[7], ev[5], last + ch.kw["latency"])

    def _measure(self, w: Window) -> Measurement:
        m = self.model
        if m is None:
            I, Q, bit = None, None, False
        else:
            f = m.measure if hasattr(m, "measure") else m
            r = f(w, self.ctx)
            if isinstance(r, tuple):
                I, Q, bit = r
            else:
                I, Q, bit = None, None, r
        res = Measurement(w, I, Q, bool(bit))
        self.results.append(res)
        return res

    def _run_lockstep_py(self, until):
        chans = list(self.chans.values())
        ins = {ch.name: self._inputs_for(ch) for ch in chans}
        times = {ch.name: sorted(ins[ch.name]) for ch in chans}
        ptr = {ch.name: 0 for ch in chans}
        meas: List[Tuple[int, int, Window]] = []      # heap (last cycle, seq, window)
        deliv: Dict[int, List[Tuple[int, bool]]] = {}  # bus writes from results
        seq = 0
        while True:
            tn = INF
            for ch in chans:
                ti = times[ch.name][ptr[ch.name]] if ptr[ch.name] < len(times[ch.name]) else INF
                tn = min(tn, ti, ch.engine.next_event())
            if meas:
                tn = min(tn, meas[0][0])
            if deliv:
                tn = min(tn, min(deliv))
            if tn >= until:
                break
            bus = deliv.pop(tn, None)
            for ch in chans:
                e = ch.engine
                name = ch.name
                inp = None
                if ptr[name] < len(times[name]) and times[name][ptr[name]] == tn:
                    inp = ins[name][tn]
                    ptr[name] += 1
                if bus:
                    inp = Inp(list(inp.cmds), list(inp.bus) + bus) if inp else Inp(bus=list(bus))
                if inp is None and e.next_event() > tn:
                    continue
                e.skip_to(tn)
                rs = e.step(inp)
                pul = [r[1] if type(r[1]) is tuple else _ev_tuple(r[1]) for r in rs if r[0] == "pulse"]
                if pul:
                    ch.buf.add_rows(pul)
                    if ch.kind == "readout":
                        for ev in pul:
                            w = self._window(ch, ch.nwin, ev)
                            ch.nwin += 1
                            heapq.heappush(meas, (w.last, seq, w))
                            seq += 1
                if not self.keep and len(e.log) > 4096:
                    del e.log[:]
            measured = False
            while meas and meas[0][0] <= tn:
                _, _, w = heapq.heappop(meas)
                res = self._measure(w)
                deliv.setdefault(w.valid_at, []).append((w.bit, res.bit))
                measured = True
            if measured and not self.keep:
                for ch in chans:
                    ch.buf.new_generation()
        for ch in chans:
            if ch.engine.t < until:
                ch.engine.skip_to(until)
            if not self.keep:
                del ch.engine.log[:]

    def _run_lockstep_c(self, until):
        import ctypes
        from . import engine_c as EC
        lib = EC._load()
        chans = list(self.chans.values())
        s = lib.sys_new(len(chans))
        keep_rows = []
        for i, ch in enumerate(chans):
            rows, n = ch.engine.input_rows(self._inputs_for(ch))
            keep_rows.append(rows)
            lib.sys_set(s, i, ch.engine.h, EC._p(rows), n, 1 if ch.kind == "readout" else 0,
                        ch.kw.get("latency", 0))
        out = np.zeros(8, dtype=np.int64)
        pout = EC._p(out)
        fast_bits = (isinstance(self.model, BitStream) and
                     all(c.kw.get("bit_of_default", True) for c in chans))
        if fast_bits:          # measured inside the C loop, no call back per window
            bits = np.array(self.model.bits[self.model.i:], dtype=np.int64)
            keep_rows.append(bits)
            lib.sys_bits(s, EC._p(bits), len(bits), int(self.model.default))
        # the measurement model's view of the drive (ctx.pulses), fetched only when asked:
        # keep=True: every pulse so far (fetched incrementally into the channel's buffer);
        # keep=False: the C logs hold the records of the last two measurement intervals
        bound = [0] * len(chans)
        cursor = [0] * len(chans)
        idx = {ch.name: j for j, ch in enumerate(chans)}

        def fetch(name):
            j = idx[name]
            cj = chans[j]
            if self.keep:
                a, cursor[j] = cj.engine.pulses_from(cursor[j])
                cj.buf.add_array(a)
            else:
                a, _ = cj.engine.pulses_from(0)
                cj.buf.parts, cj.buf.old = ([a] if len(a) else []), []
        self._fetch = fetch
        try:
            while lib.sys_run(s, until, pout):
                i, k, last, valid = (int(x) for x in out[:4])
                ch = chans[i]
                r = np.ctypeslib.as_array(lib.sys_window(s, k), shape=(EC.RW,)).tolist()
                ev = tuple(r[1:19])
                w = Window(ch.name, ch.nwin, ev[0], ev[16], ev[10], last, ch.kw["bit_of"](ev),
                           ev[6], ev[7], ev[5], valid)
                ch.nwin += 1
                res = self._measure(w)
                lib.sys_deliver(s, valid, int(w.bit), 1 if res.bit else 0)
                if not self.keep:
                    for j, cj in enumerate(chans):
                        lib.emu_log_drop(cj.engine.h, bound[j])
                        bound[j] = cj.engine.nlog()
            if fast_bits:
                nres = lib.sys_nres(s)
                if nres:
                    res = np.ctypeslib.as_array(lib.sys_res(s), shape=(nres, 5)).copy()
                    wins = np.ctypeslib.as_array(lib.sys_window(s, 0), shape=(lib_nwin(res), EC.RW))
                    for k, i, last, valid, b in res.tolist():
                        ch = chans[i]
                        ev = wins[k, 1:19].tolist()
                        w = Window(ch.name, ch.nwin, ev[0], ev[16], ev[10], last, ev[9],
                                   ev[6], ev[7], ev[5], valid)
                        ch.nwin += 1
                        self.results.append(Measurement(w, None, None, bool(b)))
                    self.model.i += nres
            for j, cj in enumerate(chans):
                cj.engine._check()
                if not self.keep:
                    lib.emu_log_clear(cj.engine.h)
        finally:
            self._fetch = None
            lib.sys_free(s)

    def _pulses_between(self, name, t0, t1):
        ch = self.chans[name]
        if self.lockstep:
            if getattr(self, "_fetch", None):
                self._fetch(name)
            return ch.buf.query(t0, t1)
        if getattr(ch, "_all", None) is None:
            ch._all = ChannelResult(name, ch.tables.cfg, ch.engine).pulses()
        a = ch._all
        lo, hi = np.searchsorted(a["t"], [t0, t1])
        return a[lo:hi]


def lib_nwin(res):
    return int(res[:, 0].max()) + 1


class _PulseBuf:
    """Pulse starts of one channel as they come (lockstep), for the measurement model:
    (n, 18) int64 arrays in time order."""

    def __init__(self):
        self.parts = []
        self.old = []

    def add_rows(self, rows):
        self.parts.append(np.array(rows, dtype=np.int64).reshape(-1, 18))

    def add_array(self, a2d):
        if len(a2d):
            self.parts.append(a2d)

    def new_generation(self):
        """Keep the pulses of the last two measurement intervals only."""
        self.old = self.parts
        self.parts = []

    def query(self, t0, t1):
        ps = [p for p in self.old + self.parts if p[0, 0] < t1 and p[-1, 0] >= t0]
        if not ps:
            return as_records(np.empty((0, 18), dtype=np.int64))
        a = np.concatenate(ps) if len(ps) > 1 else ps[0]
        lo, hi = np.searchsorted(a[:, 0], [t0, t1])
        return as_records(a[lo:hi])


def _ev_tuple(ev: Ev) -> tuple:
    return (ev.t, ev.sched, ev.sub, ev.blk, ev.addr, ev.pulse, ev.freq, ev.phase, ev.gain, ev.env,
            ev.dur, ev.frate, ev.grate, ev.q, ev.frame, ev.ph0, ev.tAbs, ev.prevEnd)


def _iter_pulses(engine):
    from .engine_py import iter_log
    for r in iter_log(engine.log):
        if r[0] == "pulse":
            yield r[1] if type(r[1]) is tuple else _ev_tuple(r[1])


class SysResult:
    """Results of :meth:`System.run`: ``res[name]`` is a :class:`ChannelResult`;
    ``res.measurements`` the readout results in window order; ``res.bias[name]`` the bias
    stand-in's updates in player cycles."""

    def __init__(self, sysm: System, until: int):
        self.until = until
        self.chans = {n: ChannelResult(n, c.tables.cfg, c.engine) for n, c in sysm.chans.items()}
        self.measurements = sysm.results
        self.bias = {}
        for name, events, buntil, ratio, cfg, g0, codes in sysm.biases:
            from .. import bias_emu
            p = bias_emu.Player(cfg or bias_emu.Cfg(), g0=g0, dac_codes=codes).run(events, buntil)
            ups = [(int(Fraction(u[1]) * ratio),) + tuple(u) for u in p.updates]
            self.bias[name] = {"updates": ups, "flags": p.flags(), "player": p}

    def __getitem__(self, name) -> ChannelResult:
        return self.chans[name]

    @property
    def flags(self) -> Dict[str, Flags]:
        return {n: c.flags for n, c in self.chans.items()}

    def any_fault(self) -> bool:
        return any(c.flags.any() for c in self.chans.values()) or any(
            any(v for k, v in b["flags"].items() if isinstance(v, bool)) for b in self.bias.values())
