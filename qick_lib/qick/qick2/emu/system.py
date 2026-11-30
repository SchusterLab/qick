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
    slots: Optional[tuple] = None   # the slot snapshot the window was resolved with
    rec: Optional[tuple] = None     # the window's pulse record (18 fields, Ev order)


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


# ---------------------------------------------------------------- counter-based random streams
# Draw i of the stream with key K is u = (mix(K ^ mix(i + G)) >> 11) / 2^53, mix the
# splitmix64 finaliser: vectorised over shots, no generator objects, and the same for a
# shot whether it runs alone or in a batch of any size.
_G = np.uint64(0x9E3779B97F4A7C15)


def _mix(x):
    x = np.asarray(x, dtype=np.uint64)
    with np.errstate(over="ignore"):
        x = (x ^ (x >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
        x = (x ^ (x >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
    return x ^ (x >> np.uint64(31))


def stream_key(seed) -> np.uint64:
    """Key of the stream of ``System(seed=seed)`` (an int or a tuple of ints)."""
    vals = seed if isinstance(seed, (tuple, list)) else (seed,)
    k = np.uint64(0x5EED)
    for v in vals:
        with np.errstate(over="ignore"):
            k = _mix(k ^ _mix(np.uint64(int(v) & 0xFFFFFFFFFFFFFFFF)))
    return np.uint64(k)


def _shot_keys(seed, shots):
    k = stream_key(seed)
    with np.errstate(over="ignore"):
        return _mix(k ^ _mix(np.asarray(shots, dtype=np.uint64)))


def _uniform(key, i):
    with np.errstate(over="ignore"):
        x = _mix(np.asarray(key, dtype=np.uint64) ^ _mix(np.asarray(i, dtype=np.uint64) + _G))
    return (x >> np.uint64(11)).astype(np.float64) * (1.0 / (1 << 53))


def _normal(key, i):
    """From draws i and i + 1 (Box-Muller)."""
    u1 = _uniform(key, i)
    u2 = _uniform(key, np.asarray(i, dtype=np.uint64) + np.uint64(1))
    return np.sqrt(-2.0 * np.log1p(-u1)) * np.cos(2 * np.pi * u2)


class _Ctx:
    def __init__(self, sysm: "System"):
        self.sys = sysm
        self.rng = sysm.rng
        self.channels = list(sysm.chans)    # channel index (windows' ``ch``) -> name
        self._key = stream_key(sysm.seed)
        self._n = 0

    def random(self, size: Optional[int] = None):
        """The next draw (or the next ``size`` draws, as an array) of this run's
        counter-based stream: draw i is a fixed hash of (seed, i) (see
        :meth:`System.run_shots`). Deterministic given the seed."""
        if size is None:
            u = float(_uniform(self._key, self._n))
            self._n += 1
            return u
        u = _uniform(self._key, self._n + np.arange(size, dtype=np.uint64))
        self._n += size
        return u

    def normal(self, size: Optional[int] = None):
        """Standard normal(s) from the same stream (two draws each)."""
        if size is None:
            z = float(_normal(self._key, self._n))
            self._n += 2
            return z
        z = _normal(self._key, self._n + 2 * np.arange(size, dtype=np.uint64))
        self._n += 2 * size
        return z

    def pulses(self, name: str, t0: int = 0, t1: int = INF) -> List[tuple]:
        """Pulse records of channel ``name`` started in [t0, t1), as far as the emulation
        has reached: a numpy structured array, one int64 field per ``player_emu.Ev``
        field (``t``, ``pulse``, ``freq``, ...), in start order."""
        return self.sys._pulses_between(name, t0, t1)


class _ShotCtx:
    """Context of a measurement round (:meth:`System.run_shots`)."""

    def __init__(self, sysm, shots):
        self.sys = sysm
        self.channels = list(sysm.chans)
        self.shots = np.asarray(shots)
        self._gens = {}
        self.nwin = [np.zeros(len(shots), dtype=np.int64) for _ in sysm.chans]
        self.W = None
        self._keys = _shot_keys(sysm.seed, self.shots)
        self._cnt = np.zeros(len(self.shots), dtype=np.uint64)

    def rng_of(self, shot: int) -> np.random.Generator:
        g = self._gens.get(shot)
        if g is None:
            g = self._gens[shot] = np.random.default_rng((self.sys.seed, int(shot)))
        return g

    def random(self, where=None) -> np.ndarray:
        """One draw per row from its shot's counter-based stream (rows where ``where`` is
        False draw nothing and get NaN)."""
        return self._draw(where, _uniform, 1)

    def normal(self, where=None) -> np.ndarray:
        """One standard normal per row (two draws of its shot's stream)."""
        return self._draw(where, _normal, 2)

    def _draw(self, where, f, step):
        loc = self._local
        out = np.full(len(loc), np.nan)
        sel = np.ones(len(loc), dtype=bool) if where is None else np.asarray(where, dtype=bool)
        li = loc[sel]
        if len(li):
            out[sel] = f(self._keys[li], self._cnt[li])
            self._cnt[li] += np.uint64(step)
        return out

    def pulses(self, name: str) -> np.ndarray:
        """Pulse records of channel ``name`` since the previous round, every shot (field
        ``shot``), shot by shot in start order."""
        if name not in self._pcache:
            i = self.channels.index(name)
            n = self._lib.bat_npulses(self._bat, i)
            a = np.zeros((n, 19), dtype=np.int64)
            if n:
                from . import engine_c as EC
                self._lib.bat_pulses(self._bat, i, EC._p(a))
            a[:, 0] = self.shots[a[:, 0]]
            self._pcache[name] = a.view(_shot_dtype()).reshape(-1)
        return self._pcache[name]

    def pulse_counts(self, name: str) -> np.ndarray:
        """(rows, pulse-table size) int64: how many times the shot of each row started
        each pulse of channel ``name`` since the previous round (cheaper than
        :meth:`pulses` when the order does not matter)."""
        i = self.channels.index(name)
        nP = len(self.sys.chans[name].tables.pulses)
        if self._bat is None:
            a = self.pulses(name)
            out = np.zeros((len(self.W), nP), dtype=np.int64)
            ok = (a["pulse"] >= 0) & (a["pulse"] < nP)
            np.add.at(out, (np.zeros(int(ok.sum()), dtype=np.int64), a["pulse"][ok]), 1)
            return out
        from . import engine_c as EC
        c = np.zeros((len(self.shots), nP), dtype=np.int64)
        self._lib.bat_counts(self._bat, i, nP, EC._p(c))
        return c[self._rowshot]

    def _round(self, W, bat, lib, chans):
        self.W = W
        self._bat, self._lib = bat, lib
        self._pcache = {}
        self._rowshot = self._local


def _shot_dtype():
    return np.dtype([("shot", np.int64)] + [(f, np.int64) for f in EV_FIELDS])


class _OneShotAdapter:
    """A round model used on one shot through System.run (the fallback of run_shots)."""

    def __init__(self, model, shot, sub):
        self.model, self.shot, self.sub = model, shot, sub
        self.prev = -1
        self.round = 0

    def measure(self, w, ctx):
        sub = self.sub
        W1 = sub._one_row(w)
        W = np.zeros(1, dtype=window_dtype(sub._nslots(), batch=True))
        for f in W1.dtype.names:
            W[f] = W1[f]
        W["shot"], W["round"] = self.shot, self.round
        sc = _OneCtx(self.sub, self.shot, W, self.prev, w.last)
        I, Q, b = _split(self.model.measure_round(W, sc), 1)
        self.prev = w.last
        self.round += 1
        return (None if I is None else I[0]), (None if Q is None else Q[0]), bool(b[0])


class _OneCtx(_ShotCtx):
    def __init__(self, sub, shot, W, prev, last):
        self.sys = sub
        self.channels = list(sub.chans)
        self.shots = np.array([shot])
        self.W = W
        self._bat = None
        self._g = sub.rng
        self.prev, self.last = prev, last
        self._local = np.zeros(1, dtype=np.int64)

    def _draw(self, where, f, step):
        c = self.sys.ctx
        if where is not None and not np.asarray(where, dtype=bool)[0]:
            return np.array([np.nan])
        v = f(c._key, c._n)
        c._n += step
        return np.array([float(v)])

    def rng_of(self, shot):
        return self._g

    def pulses(self, name):
        a = self.sys._pulses_between(name, self.prev + 1, self.last + 1)
        out = np.zeros(len(a), dtype=_shot_dtype())
        out["shot"] = self.shots[0]
        for f in EV_FIELDS:
            out[f] = a[f]
        return out


class ShotsResult:
    """Results of :meth:`System.run_shots`: ``windows`` (every window, structured,
    ``shot`` and ``round`` fields, ordered by shot then round), ``bits`` (and ``I``,
    ``Q`` if the model gave them) in the same order; per shot and channel ``flags``
    (nshots, nch, 4: late, overlap, stale, underrun), ``first`` (Fault or None) and
    ``npulses``."""

    def __init__(self, sysm, nshots):
        self.channels = list(sysm.chans)
        self.nshots = nshots
        self._parts = []
        n = len(self.channels)
        self.flags = np.zeros((nshots, n, 4), dtype=bool)
        self.first = [[None] * n for _ in range(nshots)]
        self.npulses = np.zeros((nshots, n), dtype=np.int64)
        self._nsl = sysm._nslots()

    def _add(self, W, I, Q, bits):
        self._parts.append((W, I, Q, bits))

    def _flags(self, shots, fl):
        from .engine_c import FAULTS
        for j, k in enumerate(shots):
            for i in range(len(self.channels)):
                o = fl[j, i]
                self.flags[k, i] = o[:4].astype(bool)
                if o[4]:
                    self.first[k][i] = Fault(FAULTS[int(o[5])], int(o[6]), int(o[7]),
                                             int(o[9]) if o[8] else None)
                self.npulses[k, i] = o[10]

    def _add_shot(self, k, sub, r):
        for i, name in enumerate(self.channels):
            c = r[name]
            f = c.flags
            self.flags[k, i] = [f.late, f.overlap, f.stale, f.underrun]
            self.first[k][i] = c.first
            self.npulses[k, i] = c.npulses
        ms = r.measurements
        W = np.zeros(len(ms), dtype=window_dtype(self._nsl, batch=True))
        if len(ms):
            W1 = r.windows
            for f in W1.dtype.names:
                W[f] = W1[f]
        W["shot"] = k
        W["round"] = np.arange(len(ms))
        I = [m.I for m in ms]
        Q = [m.Q for m in ms]
        self._add(W, None if all(x is None for x in I) else np.array(I),
                  None if all(x is None for x in Q) else np.array(Q),
                  np.array([m.bit for m in ms], dtype=bool))

    def _finish(self):
        if not self._parts:
            self.windows = np.zeros(0, dtype=window_dtype(self._nsl, batch=True))
            self.bits = np.zeros(0, dtype=bool)
            self.I = self.Q = np.zeros(0)
            return
        W = np.concatenate([p[0] for p in self._parts])
        bits = np.concatenate([p[3] for p in self._parts])
        hasI = all(p[1] is not None for p in self._parts)
        hasQ = all(p[2] is not None for p in self._parts)
        I = np.concatenate([np.asarray(p[1], dtype=float) for p in self._parts]) if hasI else None
        Q = np.concatenate([np.asarray(p[2], dtype=float) for p in self._parts]) if hasQ else None
        order = np.lexsort((W["round"], W["shot"]))
        self.windows, self.bits = W[order], bits[order]
        self.I = None if I is None else I[order]
        self.Q = None if Q is None else Q[order]
        self._parts = []

    def shot(self, k):
        """(windows, bits) of shot k."""
        lo, hi = np.searchsorted(self.windows["shot"], [k, k + 1])
        return self.windows[lo:hi], self.bits[lo:hi]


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
        self._np = 0

    @property
    def t(self):
        return self.p.t

    @property
    def log(self):
        return self.p.log

    def next_event(self):
        return self.p.t

    def pulse_count(self):
        return self._np

    def _st(self, inp):
        rs = self.p.step(inp)
        self._np += sum(1 for r in rs if r[0] == "pulse")
        return rs

    def skip_to(self, c):
        while self.p.t < c:
            self._st(None)

    def step(self, inp=None):
        return self._st(inp)

    def run_until(self, until, inputs=None):
        inputs = inputs or {}
        while self.p.t < until:
            self._st(inputs.get(self.p.t))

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
        """The measurement model (see the module docstring): per window ``measure(w,
        ctx)`` or a callable; all windows at once ``measure_all(W, ctx)`` (runs without
        feedback; W from :func:`window_array`); per round of a batch
        ``measure_round(W, ctx)`` (:meth:`run_shots`)."""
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
        self.warr = None            # vectorised results: (windows, I, Q, bits)
        self.wfull = None           # every window with all fields (independent runs)
        self.lockstep = self._feedback() and any(c.kind == "readout" for c in self.chans.values())
        self.keep = keep or not self.lockstep
        for ch in self.chans.values():
            # closed-form loops only without feedback (results arrive as inputs)
            ch.engine = make_engine(ch.tables, self.backend, self.macro and not self.lockstep)
            if ch.kind == "readout" and hasattr(ch.engine, "set_wtrack"):
                ch.engine.set_wtrack(True)
            ch.wpos = 0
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

    # ------------------------------------------------------------------ batches of shots
    def run_shots(self, nshots: int, until: int, batch: int = 1024,
                  backend: Optional[str] = None) -> "ShotsResult":
        """Run ``nshots`` independent shots of the system, each from reset to cycle
        ``until``, with one measurement-model call per round across the shots.

        Each shot is the whole system (every channel, its inputs) from reset; shots are
        advanced together, a *round* at a time: every running shot runs to its next
        window (lockstep within the shot, as :meth:`run`), then the model's
        ``measure_round(W, ctx)`` gets one row per such shot (``W``: :func:`window_dtype`
        with ``batch``; ``shot`` and ``round`` fields) and returns bits or (I, Q, bits);
        each bit goes back to its shot as in :meth:`run`.

        Determinism (the seeding rule): shot k of ``System(seed=S)`` draws from its own
        stream, the stream of ``System(seed=(S, k))``. ``ctx.random(where)`` and
        ``ctx.normal(where)`` give one number per row from the row's shot stream, a
        counter-based stream (draw i is a fixed hash of (S, k, i); vectorised, no
        generator objects); ``ctx.rng_of(k)`` is a numpy Generator,
        ``default_rng((S, k))``, the ``ctx.rng`` of that one-shot run (slower: one
        object per shot). A shot draws only from its own stream, in its own window
        order, so shot k gives exactly what ``System(seed=(S, k)).run(until)`` gives with
        the equivalent per-window model (``ctx.random()``, ``ctx.normal()``,
        ``ctx.rng``), whatever the batch size and the number of shots (tested).

        ``ctx.pulses(name)``: the pulse records of channel ``name`` of every shot since the
        previous round (a structured array with a ``shot`` field): for a row of shot k,
        the pulses k started in (its previous window's last cycle, this window's last
        cycle]. Records are not kept otherwise; flags, first faults and pulse counts are.

        ``batch``: shots held at once (memory); the C core is used when every channel
        fits it, else each shot runs on its own through :meth:`run` (same results)."""
        m = self.model
        if m is None or not hasattr(m, "measure_round"):
            raise ValueError("run_shots needs a model with measure_round(W, ctx)")
        be = backend or self.backend
        from . import engine_c as EC
        use_c = be in ("auto", "c") and EC.available()[0] and all(
            EC.fits(c.tables) for c in self.chans.values())
        if be == "c" and not use_c:
            raise RuntimeError("the C core is not usable for these tables")
        out = ShotsResult(self, nshots)
        if use_c:
            self._shots_c(nshots, batch, until, out)
        else:
            for k0 in range(0, nshots, batch):
                self._shots_py(list(range(k0, min(nshots, k0 + batch))), until, out,
                               be if be != "auto" else "py")
        out._finish()
        return out

    def _shots_c(self, nshots, batch, until, out):
        import ctypes as C
        from . import engine_c as EC
        lib = EC._load()
        chans = list(self.chans.values())
        n = len(chans)
        B = min(batch, nshots)
        protos = [EC.Engine(ch.tables) for ch in chans]
        for i, ch in enumerate(chans):
            if ch.kind == "readout":
                protos[i].set_wtrack(True)
        pr = (C.c_void_p * n)(*[p.h for p in protos])
        rows = []
        for i, ch in enumerate(chans):
            rows.append(protos[i].input_rows(self._inputs_for(ch)))
        bat = lib.bat_new(B, n)
        nsl = self._nslots()
        try:
            for k in range(B):
                for i, ch in enumerate(chans):
                    lib.bat_set(bat, k, i, protos[i].new_handle(), EC._p(rows[i][0]), rows[i][1],
                                1 if ch.kind == "readout" else 0, ch.kw.get("latency", 0))
            BW = 6 + 18 + 16
            buf = np.zeros((B, BW), dtype=np.int64)
            for k0 in range(0, nshots, B):
                shots = np.arange(k0, min(nshots, k0 + B))
                nb = len(shots)
                lib.bat_reset(bat, nb, pr)
                ctx = _ShotCtx(self, shots)
                rnd = 0
                while True:
                    nr = lib.bat_run(bat, until, EC._p(buf))
                    if nr == 0:
                        break
                    r = buf[:nr]
                    W = np.zeros(nr, dtype=window_dtype(nsl, batch=True))
                    W["shot"] = shots[r[:, 0]]
                    W["round"] = rnd
                    W["ch"], W["last"], W["valid_at"], W["bit"] = r[:, 1], r[:, 2], r[:, 3], r[:, 4]
                    W["n"] = r[:, 5]
                    for j, f in enumerate(EV_FIELDS):
                        W[f] = r[:, 6 + j]
                    W["slots"] = r[:, 24:24 + nsl]
                    ctx._local = r[:, 0]
                    ctx._round(W, bat, lib, chans)
                    I, Q, bits = _split(self.model.measure_round(W, ctx), nr)
                    b = bits.astype(np.int64)
                    lib.bat_deliver(bat, EC._p(b))
                    lib.bat_clear(bat)
                    out._add(W, I, Q, bits)
                    rnd += 1
                fl = np.zeros((nb, n, 11), dtype=np.int64)
                lib.bat_flags(bat, EC._p(fl))
                out._flags(shots.tolist(), fl)
                for k in range(nb):
                    for i in range(n):
                        if lib.emu_err(lib.bat_engine(bat, k, i)):
                            raise ValueError("result-bus bit index outside 0..1023")
        finally:
            lib.bat_free(bat)

    def _shots_py(self, shots, until, out, backend):
        """Fallback: each shot through :meth:`run` with the round model on one-row arrays."""
        for k in shots:
            sub = System(backend=backend, macro=self.macro, seed=(self.seed, k))
            sub.chans = {n: _Chan(c.name, c.tables, c.kind, **c.kw) for n, c in self.chans.items()}
            for n_, c in self.chans.items():
                sub.chans[n_].inputs = c.inputs
            sub.bus_writes = self.bus_writes
            sub.model = _OneShotAdapter(self.model, k, sub)
            r = sub.run(until, keep=False)
            out._add_shot(k, sub, r)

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
        W = self._window_array()
        m = self.model
        if m is not None and hasattr(m, "measure_all"):
            I, Q, bits = _split(m.measure_all(W, self.ctx), len(W))
            self.warr = (W, I, Q, bits)
            return
        chans = list(self.chans.values())
        nf = len(WIN_FIELDS)
        for r in W.tolist():            # (ch, n, last, bit, valid_at, 18 fields, slots)
            ch = chans[r[0]]
            ev = r[5:nf]
            self._measure(Window(ch.name, r[1], ev[0], ev[16], ev[10], r[2], r[3], ev[6], ev[7],
                                 ev[5], r[4], tuple(r[nf][:ch.tables.cfg.nSlots]), tuple(ev)))
        self.wfull = W

    def _window_array(self) -> np.ndarray:
        """Every window of the run (independent runs), in measurement order."""
        parts = []
        nsl = self._nslots()
        dt = window_dtype(nsl)
        nf = len(WIN_FIELDS)
        for ci, ch in enumerate(self.chans.values()):
            if ch.kind != "readout":
                continue
            cr = ChannelResult(ch.name, ch.tables.cfg, ch.engine)
            a = cr.pulses()
            ch._all = a
            n = len(a)
            if not n:
                continue
            if a.dtype != _dtype():
                raise ValueError("a window field does not fit 64 bits")
            ev = a.view(np.int64).reshape(n, 18)
            M = np.zeros((n, nf + nsl), dtype=np.int64)      # built as columns, viewed as W
            M[:, 5:nf] = ev
            M[:, 0] = ci
            M[:, 1] = np.arange(n)
            last = (ev[:, 16] + np.maximum(ev[:, 10], 1) - 1) // ch.tables.cfg.spc
            M[:, 2] = last
            M[:, 4] = last + ch.kw["latency"]
            if ch.kw.get("bit_of_default", True):
                M[:, 3] = ev[:, 9]
            else:
                M[:, 3] = [ch.kw["bit_of"](tuple(r)) for r in ev.tolist()]
            sl = cr.pulse_slots()
            if sl is not None:
                M[:, nf:nf + sl.shape[1]] = sl
            parts.append(M)
        if not parts:
            return np.zeros(0, dtype=dt)
        M = np.concatenate(parts) if len(parts) > 1 else parts[0]
        # order: last cycle, start, channel, number
        key_last, key_t = M[:, 2], M[:, 5]
        if len(parts) > 1 or (np.diff(key_last) < 0).any() or \
                ((np.diff(key_last) == 0) & (np.diff(key_t) < 0)).any():
            M = M[np.lexsort((M[:, 1], M[:, 0], key_t, key_last))]
        return M.view(dt).reshape(-1)

    def _nslots(self):
        return max([c.tables.cfg.nSlots for c in self.chans.values()] + [1])

    def _window(self, ch, n, ev, slots=None) -> Window:
        spc = ch.tables.cfg.spc
        last = (ev[16] + max(ev[10], 1) - 1) // spc
        return Window(ch.name, n, ev[0], ev[16], ev[10], last, ch.kw["bit_of"](ev),
                      ev[6], ev[7], ev[5], last + ch.kw["latency"], slots, tuple(ev))

    def _measure(self, w: Window) -> Measurement:
        m = self.model
        if m is None:
            I, Q, bit = None, None, False
        elif not hasattr(m, "measure") and not callable(m) and hasattr(m, "measure_all"):
            I, Q, b = _split(m.measure_all(self._one_row(w), self.ctx), 1)
            I, Q, bit = (None if I is None else I[0]), (None if Q is None else Q[0]), b[0]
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

    def _one_row(self, w: Window) -> np.ndarray:
        names = list(self.chans)
        W = np.zeros(1, dtype=window_dtype(self._nslots()))
        for f, v in (("ch", names.index(w.ch)), ("n", w.n), ("t", w.t), ("tAbs", w.tAbs),
                     ("dur", w.dur), ("last", w.last), ("bit", w.bit), ("freq", w.freq),
                     ("phase", w.phase), ("pulse", w.pulse), ("valid_at", w.valid_at)):
            W[f] = v
        if w.rec is not None:
            for f, v in zip(EV_FIELDS, w.rec):
                W[f] = v
        if w.slots is not None:
            W["slots"][0, :len(w.slots)] = w.slots
        return W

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
                        ws = getattr(e, "ws", None)
                        for k, ev in enumerate(pul):
                            sl = None
                            if ws is not None and e.wtrack:
                                sl = tuple(int(v) for v in ws[ch.wpos])
                                ch.wpos += 1
                            w = self._window(ch, ch.nwin, ev, sl)
                            ch.nwin += 1
                            heapq.heappush(meas, (w.last, seq, w))
                            seq += 1
                if not self.keep and len(e.log) > 4096:
                    del e.log[:]
                if ch.kind == "readout" and getattr(e, "ws", None) is not None and ch.wpos > 4096:
                    del e.ws[:ch.wpos]
                    ch.wpos = 0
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
        # windows started before until but ending at or after it are still measured (as in
        # runs without feedback); their bits arrive after the run
        while meas:
            _, _, w = heapq.heappop(meas)
            self._measure(w)
            if not self.keep:
                for ch in chans:
                    ch.buf.new_generation()
        for ch in chans:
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
                nS = ch.tables.cfg.nSlots
                sl = tuple(np.ctypeslib.as_array(lib.sys_wslots(s, k), shape=(nS,)).tolist())
                w = Window(ch.name, lib.sys_wnum(s, k), ev[0], ev[16], ev[10], last, ch.kw["bit_of"](ev),
                           ev[6], ev[7], ev[5], valid, sl, ev)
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
                        nS = ch.tables.cfg.nSlots
                        sl = tuple(np.ctypeslib.as_array(lib.sys_wslots(s, k), shape=(nS,)).tolist())
                        w = Window(ch.name, lib.sys_wnum(s, k), ev[0], ev[16], ev[10], last, ev[9],
                                   ev[6], ev[7], ev[5], valid, sl, tuple(ev))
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


WIN_FIELDS = ("ch", "n", "last", "bit", "valid_at") + EV_FIELDS


def window_dtype(nslots: int = 4, batch: bool = False) -> np.dtype:
    """Structured dtype of a window array: ``ch`` (channel index, ``ctx.channels``), ``n``
    (window number on its readout), ``last`` (cycle of the last sample), ``bit``
    (result-bus bit), ``valid_at`` (cycle the result is valid from), the 18 fields of the
    window's pulse record (``t``, ``tAbs``, ``dur``, ``freq``, ``phase``, ``gain``,
    ``pulse``, ``blk``, ``addr``, ``env``, ...) and ``slots`` (the slot snapshot it was
    resolved with, zero padded); with ``batch``, ``shot`` and ``round`` first."""
    f = [("shot", np.int64), ("round", np.int64)] if batch else []
    f += [(k, np.int64) for k in WIN_FIELDS]
    f.append(("slots", np.int64, (nslots,)))
    return np.dtype(f)


def _split(r, n):
    """A vectorised model's return value: bits, or (I, Q, bits), as arrays."""
    if isinstance(r, tuple):
        I, Q, b = r
        I = None if I is None else np.asarray(I)
        Q = None if Q is None else np.asarray(Q)
    else:
        I = Q = None
        b = r
    b = np.asarray(b).astype(bool).reshape(-1)
    if len(b) != n:
        raise ValueError(f"the model returned {len(b)} results for {n} windows")
    return I, Q, b


def _window_from_row(ch, r) -> Window:
    nS = ch.tables.cfg.nSlots
    return Window(ch.name, int(r["n"]), int(r["t"]), int(r["tAbs"]), int(r["dur"]), int(r["last"]),
                  int(r["bit"]), int(r["freq"]), int(r["phase"]), int(r["pulse"]),
                  int(r["valid_at"]), tuple(int(v) for v in r["slots"][:nS]),
                  tuple(int(r[f]) for f in EV_FIELDS))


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
        self._sys = sysm
        self._meas = None if sysm.warr is not None else sysm.results
        self.bias = {}
        for name, events, buntil, ratio, cfg, g0, codes in sysm.biases:
            from .. import bias_emu
            p = bias_emu.Player(cfg or bias_emu.Cfg(), g0=g0, dac_codes=codes).run(events, buntil)
            ups = [(int(Fraction(u[1]) * ratio),) + tuple(u) for u in p.updates]
            self.bias[name] = {"updates": ups, "flags": p.flags(), "player": p}

    def __getitem__(self, name) -> ChannelResult:
        return self.chans[name]

    @property
    def measurements(self) -> List[Measurement]:
        """Every result as a :class:`Measurement`, in window order (built on first use
        when the model was vectorised)."""
        if self._meas is None:
            W, I, Q, b = self._sys.warr
            names = list(self._sys.chans)
            self._meas = [Measurement(_window_from_row(self._sys.chans[names[int(r["ch"])]], r),
                                      None if I is None else I[i], None if Q is None else Q[i],
                                      bool(b[i])) for i, r in enumerate(W)]
        return self._meas

    @property
    def windows(self) -> np.ndarray:
        """Every window as a structured array (:func:`window_dtype`), in window order."""
        if self._sys.warr is not None:
            return self._sys.warr[0]
        if self._sys.wfull is not None:
            return self._sys.wfull
        W = np.zeros(len(self._meas), dtype=window_dtype(self._sys._nslots()))
        names = list(self._sys.chans)
        for i, m in enumerate(self._meas):
            w = m.window
            ch = self._sys.chans[w.ch]
            for f, v in (("ch", names.index(w.ch)), ("n", w.n), ("t", w.t), ("tAbs", w.tAbs),
                         ("dur", w.dur), ("last", w.last), ("bit", w.bit), ("freq", w.freq),
                         ("phase", w.phase), ("pulse", w.pulse), ("valid_at", w.valid_at)):
                W[i][f] = v
            if w.rec is not None:
                for f, v in zip(EV_FIELDS, w.rec):
                    W[i][f] = v
            if w.slots is not None:
                W["slots"][i, :len(w.slots)] = w.slots
        return W

    @property
    def I(self) -> Optional[np.ndarray]:
        """The I values in window order (None where the model gave none)."""
        if self._sys.warr is not None:
            return self._sys.warr[1]
        return np.array([np.nan if m.I is None else m.I for m in self._meas])

    @property
    def Q(self) -> Optional[np.ndarray]:
        if self._sys.warr is not None:
            return self._sys.warr[2]
        return np.array([np.nan if m.Q is None else m.Q for m in self._meas])

    @property
    def bits(self) -> np.ndarray:
        """The result bits, in window order."""
        if self._sys.warr is not None:
            return self._sys.warr[3]
        return np.array([m.bit for m in self._meas], dtype=bool)

    @property
    def flags(self) -> Dict[str, Flags]:
        return {n: c.flags for n, c in self.chans.items()}

    def any_fault(self) -> bool:
        return any(c.flags.any() for c in self.chans.values()) or any(
            any(v for k, v in b["flags"].items() if isinstance(v, bool)) for b in self.bias.values())
