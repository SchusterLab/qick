"""The C core (``_core.c``) behind the engine interface, through ctypes.

Install story: the C file ships with the package. On first use it is compiled with the
platform's C compiler (``$CC``, ``cc``, ``gcc`` or ``clang``; on Windows, MSVC through
setuptools if installed) into a per-user cache (``$QICK_EMU_CACHE``, else
``~/.cache/qick-emu`` or ``%LOCALAPPDATA%\\qick-emu``), keyed by a hash of the source, and
loaded with ctypes. No Python headers, no build step at ``pip install``, no ABI tie to the
Python version. If no compiler is found or anything fails, :func:`available` says why and
the pure-Python engine is used (identical records, slower).
"""
from __future__ import annotations

import ctypes as C
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from collections import deque
from typing import Optional, Tuple

import numpy as np

from ..player_emu import Tables, Fault, Stop, Fixed, Lookup, Loop
from .records import RowBlock, RW

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "_core.c")
_lib = None
_why = None

I_START, I_STARTAT, I_SLOT, I_SLOTAT, I_FRAME, I_BUS = range(6)
KIND = {"start": I_START, "startAt": I_STARTAT, "slot": I_SLOT, "slotAt": I_SLOTAT, "frame": I_FRAME}
FAULTS = ("late", "overlap", "stale", "underrun")
LIM = 1 << 62


def _cache_dir():
    d = os.environ.get("QICK_EMU_CACHE")
    if d:
        return d
    if sys.platform == "win32":
        return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "qick-emu")
    return os.path.join(os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")), "qick-emu")


def _libname():
    src = open(SRC, "rb").read()
    h = hashlib.sha256(src + platform.machine().encode() + sys.platform.encode()).hexdigest()[:16]
    ext = {"win32": ".dll", "darwin": ".dylib"}.get(sys.platform, ".so")
    return f"qick2emu-{h}{ext}"


def _compile(out: str) -> Optional[str]:
    """Compile _core.c into ``out``; None on success, else the reason."""
    errs = []
    tmpd = tempfile.mkdtemp(prefix="qick2emu-")
    tmp = os.path.join(tmpd, os.path.basename(out))
    try:
        if sys.platform != "win32":
            ccs = [os.environ["CC"]] if os.environ.get("CC") else []
            ccs += [c for c in ("cc", "gcc", "clang") if shutil.which(c)]
            for cc in ccs:
                cmd = [cc, "-O2", "-std=c99", "-shared", "-fPIC", "-o", tmp, SRC]
                try:
                    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
                except Exception as e:      # noqa: BLE001
                    errs.append(f"{cc}: {e}")
                    continue
                if r.returncode == 0 and os.path.exists(tmp):
                    break
                errs.append(f"{cc}: {r.stderr.strip()[:200]}")
        if not os.path.exists(tmp):
            try:            # any platform: setuptools' compiler (MSVC on Windows)
                from setuptools._distutils.ccompiler import new_compiler
                from setuptools._distutils.sysconfig import customize_compiler
                cc = new_compiler()
                customize_compiler(cc)
                objs = cc.compile([SRC], output_dir=tmpd)
                cc.link_shared_object(objs, tmp)
            except Exception as e:          # noqa: BLE001
                errs.append(f"setuptools compiler: {e}")
        if not os.path.exists(tmp):
            return "; ".join(errs) or "no C compiler found"
        os.makedirs(os.path.dirname(out), exist_ok=True)
        os.replace(tmp, out)
        return None
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)


def _load():
    global _lib, _why
    if _lib is not None or _why is not None:
        return _lib
    if os.environ.get("QICK_EMU_BACKEND") == "py":
        _why = "QICK_EMU_BACKEND=py"
        return None
    name = _libname()
    paths = [os.path.join(HERE, name), os.path.join(_cache_dir(), name)]
    path = next((p for p in paths if os.path.exists(p)), None)
    if path is None:
        path = paths[1]
        why = _compile(path)
        if why:
            _why = why
            return None
    try:
        lib = C.CDLL(path)
    except OSError as e:
        _why = f"cannot load {path}: {e}"
        return None
    P = C.c_void_p
    I = C.c_int64
    pI = C.POINTER(C.c_int64)
    lib.emu_new.restype = P
    lib.emu_new.argtypes = [pI, I, pI, I, pI, I, pI, I, pI, pI]
    lib.emu_free.argtypes = [P]
    for f in ("emu_next_event", "emu_nlog", "emu_nsnaps", "emu_t", "emu_state_size", "emu_npulse"):
        getattr(lib, f).restype = I
        getattr(lib, f).argtypes = [P]
    lib.emu_skip_to.argtypes = [P, I]
    lib.emu_add_input.argtypes = [P, I, I, I, I]
    lib.emu_step.restype = C.c_int
    lib.emu_step.argtypes = [P]
    lib.emu_run.restype = C.c_int
    lib.emu_run.argtypes = [P, I, pI, I, pI, C.c_int]
    lib.emu_track.argtypes = [P, C.c_int]
    lib.emu_wtrack.argtypes = [P, C.c_int]
    lib.emu_nws.restype = I
    lib.emu_nws.argtypes = [P]
    lib.emu_ws.restype = pI
    lib.emu_ws.argtypes = [P]
    lib.emu_ws_clear.argtypes = [P]
    lib.emu_new.restype = P
    lib.sys_wslots.restype = pI
    lib.sys_wslots.argtypes = [P, I]
    lib.sys_wnum.restype = I
    lib.sys_wnum.argtypes = [P, I]
    lib.bat_new.restype = P
    lib.bat_new.argtypes = [C.c_int, C.c_int]
    lib.bat_set.argtypes = [P, C.c_int, C.c_int, P, pI, I, C.c_int, I]
    lib.bat_engine.restype = P
    lib.bat_engine.argtypes = [P, C.c_int, C.c_int]
    lib.bat_free.argtypes = [P]
    lib.bat_run.restype = I
    lib.bat_run.argtypes = [P, I, pI]
    lib.bat_deliver.argtypes = [P, pI]
    lib.bat_npulses.restype = I
    lib.bat_npulses.argtypes = [P, C.c_int]
    lib.bat_pulses.restype = I
    lib.bat_pulses.argtypes = [P, C.c_int, pI]
    lib.bat_clear.argtypes = [P]
    lib.bat_reset.argtypes = [P, C.c_int, C.POINTER(C.c_void_p)]
    lib.bat_counts.argtypes = [P, C.c_int, I, pI]
    lib.bat_flags.argtypes = [P, pI]
    lib.emu_log.restype = pI
    lib.emu_log.argtypes = [P]
    lib.emu_snaps.restype = C.POINTER(C.c_uint64)
    lib.emu_snaps.argtypes = [P]
    lib.emu_log_take.restype = C.c_void_p
    lib.emu_log_take.argtypes = [P, pI]
    lib.emu_buf_free.argtypes = [C.c_void_p]
    lib.emu_log_drop.argtypes = [P, I]
    lib.emu_pulses_from.restype = I
    lib.emu_pulses_from.argtypes = [P, I, pI, I, pI]
    for f in ("emu_log_clear", "emu_snaps_clear"):
        getattr(lib, f).argtypes = [P]
    lib.emu_err.restype = C.c_int
    lib.emu_err.argtypes = [P]
    lib.emu_flags.argtypes = [P, pI]
    lib.emu_get_state.argtypes = [P, pI]
    lib.sys_new.restype = P
    lib.sys_new.argtypes = [C.c_int]
    lib.sys_set.argtypes = [P, C.c_int, P, pI, I, C.c_int, I]
    lib.sys_free.argtypes = [P]
    lib.sys_deliver.argtypes = [P, I, I, I]
    lib.sys_window.restype = pI
    lib.sys_window.argtypes = [P, I]
    lib.sys_bits.argtypes = [P, pI, I, I]
    lib.sys_nres.restype = I
    lib.sys_nres.argtypes = [P]
    lib.sys_res.restype = pI
    lib.sys_res.argtypes = [P]
    lib.sys_run.restype = C.c_int
    lib.sys_run.argtypes = [P, I, pI]
    lib.emu_set_state.argtypes = [P, pI]
    _lib = lib
    return lib


def available() -> Tuple[bool, str]:
    lib = _load()
    return (lib is not None), (_why or "")


def _imm_ok(v, lim=LIM):
    return -lim < v < lim


def fits(tables: Tables) -> bool:
    """True if every value of these tables stays exact in the C core's 64-bit words."""
    c = tables.cfg
    if not (1 <= c.pw and c.pw + c.rf <= 63 and c.gw + c.rf <= 63 and c.sw <= 32 and c.nSlots <= 16
            and c.spc < (1 << 20) and c.nFrames >= 1 and c.nSlots >= 1 and c.nLevels >= 1):
        return False
    from ..player_emu import Slot
    for p in tables.pulses:
        for s in (p.freq, p.phase, p.gain, p.inc, p.frate, p.grate):
            if not isinstance(s, Slot) and not _imm_ok(s):
                return False
        if not isinstance(p.dur, Slot) and not _imm_ok(p.dur, 1 << 31):
            return False
        if not _imm_ok(p.env):
            return False
    for e in tables.sched:
        if not (_imm_ok(e.dt, 1 << 40) and _imm_ok(e.pulse) and _imm_ok(e.sub)):
            return False
    for b in tables.blocks:
        if not (_imm_ok(b.len, 1 << 40) and _imm_ok(b.reps) and _imm_ok(b.start) and _imm_ok(b.n)):
            return False
        if isinstance(b.next, Loop) and not _imm_ok(b.next.count):
            return False
    return True


def _arr(rows, width):
    a = np.zeros((max(len(rows), 1), width), dtype=np.int64)
    for i, r in enumerate(rows):
        a[i, :len(r)] = r
    return a


class _Buf:
    """Owner of a record buffer taken from the C core (freed with it)."""

    def __init__(self, lib, ptr):
        self.lib, self.ptr = lib, ptr

    def __del__(self):
        if self.ptr:
            self.lib.emu_buf_free(self.ptr)
            self.ptr = None


def _owned(lib, ptr, n):
    """An (n, RW) array viewing a C buffer, which is freed when the array is."""
    a = np.ctypeslib.as_array(C.cast(ptr, C.POINTER(C.c_int64)), shape=(n, RW))
    holder = _Buf(lib, ptr)
    out = a.view(_OwnedArray)
    out._owner = holder
    return out


class _OwnedArray(np.ndarray):
    def __array_finalize__(self, obj):
        self._owner = getattr(obj, "_owner", None)


def _p(a):
    return a.ctypes.data_as(C.POINTER(C.c_int64))


class Engine:
    """The C core with the interface of ``engine_py.Engine``."""

    backend = "c"

    def __init__(self, tables: Tables):
        lib = _load()
        if lib is None:
            raise RuntimeError(_why)
        from .engine_py import Engine as PyEngine
        self.py = PyEngine(tables)        # decoded tables; also the state holder for macro
        self.lib = lib
        self.tb = tables
        c = self.cfg = tables.cfg
        py = self.py
        self.cpulses, self.blocks, self.steps, self.sched = py.cpulses, py.blocks, py.steps, py.sched
        cfg = np.array([c.kE, c.pipe, c.fifo, c.dq, c.dlead, c.lw, c.lmin, c.cnotice, c.spc, c.rf,
                        c.nSlots, c.nLevels, c.nFrames, int(c.overlapOK), c.pw, c.sw, c.gw], dtype=np.int64)
        pul = []
        for p in py.cpulses:
            r = []
            for s in (p.freq, p.phase, p.gain, p.dur, p.inc, p.frate, p.grate):
                r += [1 if s[0] else 0, s[1]]
            r += [p.env, p.frame, p.when, -1 if p.toff is None else p.toff, p.rampEnd]
            pul.append(r)
        ent = [(e.pulse, e.dt, e.sub) for e in py.sched]
        blk, tgt = [], []
        for b in py.blocks:
            nx = b.next
            row = [b.start, b.n, b.len, b.reps, -1 if b.lvl is None else b.lvl, 0, 0, 0, 0, 0, 0, 0,
                   0, 0, 0, 0, 0, -1]
            if isinstance(nx, Fixed):
                row[5], row[6] = 1, nx.b
            elif isinstance(nx, Lookup):
                row[5] = 2
                row[7] = len(nx.bits)
                for j, x in enumerate(list(nx.bits)[:4]):
                    row[8 + j] = x if _imm_ok(x, 1 << 31) else -1
                row[12], row[13] = len(tgt), len(nx.tgt)
                tgt += [-1 if x is None else x for x in nx.tgt]
            elif isinstance(nx, Loop):
                row[5] = 3
                row[14], row[15], row[16] = nx.lvl, nx.count, nx.body
                row[17] = -1 if nx.exit is None else nx.exit
            blk.append(row)
        self._keep = [cfg, _arr(pul, 26), _arr(ent, 3), _arr(blk, 18),
                      np.array(tgt or [0], dtype=np.int64),
                      np.array([py.steps[i][j] for i in range(c.nSlots) for j in range(c.nLevels)] or [0],
                               dtype=np.uint64).view(np.int64)]
        k = self._keep
        self._ntgt = len(tgt)
        self._counts = (len(pul), len(ent), len(blk))
        self.h = lib.emu_new(_p(k[0]), len(pul), _p(k[1]), len(ent), _p(k[2]), len(blk), _p(k[3]),
                             len(tgt), _p(k[4]), _p(k[5]))
        self._segs = []
        self.track = False

    def __del__(self):
        h = getattr(self, "h", None)
        if h:
            self.lib.emu_free(h)
            self.h = None

    # ------------------------------------------------------------------ interface
    @property
    def t(self):
        return self.lib.emu_t(self.h)

    def next_event(self):
        return self.lib.emu_next_event(self.h)

    def pulse_count(self):
        return self.lib.emu_npulse(self.h)

    def skip_to(self, c):
        self.lib.emu_skip_to(self.h, c)

    def _add(self, inp):
        if inp is None:
            return
        add = self.lib.emu_add_input
        h = self.h
        for cm in inp.cmds:
            add(h, *self._cmd_row(cm))
        for b, v in inp.bus:
            add(h, I_BUS, int(b), 1 if v else 0, 0)

    def _cmd_row(self, cm):
        k = KIND[cm.kind]
        c = self.cfg
        if k in (I_SLOT, I_SLOTAT):
            a = cm.a % c.nSlots
            v = cm.b % (1 << 64)
            v = v - (1 << 64) if v >= 1 << 63 else v
            T = cm.c if k == I_SLOTAT else 0
            if not _imm_ok(T):
                raise OverflowError("time beyond 2^62")
            return k, a, v, T
        if k == I_FRAME:
            v = cm.b % (1 << 64)
            return k, cm.a % c.nFrames, v - (1 << 64) if v >= 1 << 63 else v, 0
        if not (_imm_ok(cm.a) and _imm_ok(cm.b)):
            raise OverflowError("block or time beyond 2^62")
        return k, cm.a, cm.b, 0

    def step(self, inp=None):
        n0 = self.lib.emu_nlog(self.h)
        self._add(inp)
        self.lib.emu_step(self.h)
        return self.log_slice(n0, self.lib.emu_nlog(self.h))

    def input_rows(self, inputs):
        rows = []
        for t in sorted(inputs or {}):
            inp = inputs[t]
            for cm in inp.cmds:
                rows.append((t,) + self._cmd_row(cm))
            for b, v in inp.bus:
                rows.append((t, I_BUS, int(b), 1 if v else 0, 0))
        a = np.array(rows or [(0, 0, 0, 0, 0)], dtype=np.int64).reshape(-1, 5)
        return np.ascontiguousarray(a), len(rows)

    def run_until(self, until, inputs=None):
        rows, n = self.input_rows(inputs)
        pos = C.c_int64(0)
        self.lib.emu_run(self.h, until, _p(rows), n, C.byref(pos), 0)
        self._check()

    def run_part(self, until, rows, n, pos, nbound=1):
        """Run until the nbound-th boundary record (returns True) or ``until`` (False);
        ``pos`` is a ctypes int64 cursor into the input rows."""
        r = self.lib.emu_run(self.h, until, _p(rows), n, C.byref(pos), nbound)
        return bool(r)

    def _check(self):
        if self.lib.emu_err(self.h):
            raise ValueError("result-bus bit index outside 0..1023")

    # ------------------------------------------------------------------ log
    def nlog(self):
        return self.lib.emu_nlog(self.h)

    def pulses_from(self, k):
        """(array (n, 18) of the pulse records from record k on, next record index)."""
        out = []
        nxt = C.c_int64(k)
        while True:
            n = self.nlog() - nxt.value
            if n <= 0:
                break
            buf = np.empty((n, 18), dtype=np.int64)
            m = self.lib.emu_pulses_from(self.h, nxt.value, _p(buf), n, C.byref(nxt))
            out.append(buf[:m])
        if not out:
            return np.empty((0, 18), dtype=np.int64), k
        return (out[0] if len(out) == 1 else np.concatenate(out)), nxt.value

    def _rows(self, a, b):
        if b <= a:
            return np.zeros((0, RW), dtype=np.int64)
        p = self.lib.emu_log(self.h)
        buf = np.ctypeslib.as_array(p, shape=(self.nlog() * RW,))
        return buf[a * RW:b * RW].reshape(b - a, RW).copy()

    def log_slice(self, a, b):
        return list(RowBlock(self._rows(a, b)).records())

    def _flush(self):
        if self.nlog():
            n = C.c_int64(0)
            ptr = self.lib.emu_log_take(self.h, C.byref(n))
            self._segs.append(RowBlock(_owned(self.lib, ptr, n.value)))

    @property
    def log(self):
        self._flush()
        return self._segs

    def append_chunk(self, ch):
        self._flush()
        self._segs.append(ch)

    def set_track(self, on):
        self.track = on
        self.lib.emu_track(self.h, 1 if on else 0)

    def set_wtrack(self, on):
        self.lib.emu_wtrack(self.h, 1 if on else 0)

    def ws_array(self):
        """(pulses, nSlots) int64: the slot snapshot of every pulse start so far."""
        n, nS = self.lib.emu_nws(self.h), self.cfg.nSlots
        if not n:
            return np.zeros((0, nS), dtype=np.int64)
        return np.ctypeslib.as_array(self.lib.emu_ws(self.h), shape=(n, nS)).copy()

    def new_handle(self):
        """A fresh C engine (raw handle, from reset) on the same tables; the caller frees it."""
        k = self._keep
        a = getattr(self, "_new_args", None)
        if a is None:
            nP, nE, nB = self._counts
            a = self._new_args = (_p(k[0]), nP, _p(k[1]), nE, _p(k[2]), nB, _p(k[3]),
                                  self._ntgt, _p(k[4]), _p(k[5]))
        return self.lib.emu_new(*a)

    def nsnaps(self):
        return self.lib.emu_nsnaps(self.h)

    def snaps_slice(self, a, b):
        if b <= a:
            return []
        nS = self.cfg.nSlots
        p = self.lib.emu_snaps(self.h)
        buf = np.ctypeslib.as_array(p, shape=(self.nsnaps() * nS,))
        return [list(map(int, buf[i * nS:(i + 1) * nS])) for i in range(a, b)]

    def clear_snaps(self):
        self.lib.emu_snaps_clear(self.h)

    # ------------------------------------------------------------------ flags
    def _fl(self):
        o = np.zeros(10, dtype=np.int64)
        self.lib.emu_flags(self.h, _p(o))
        return o

    @property
    def flags(self):
        return [bool(x) for x in self._fl()[:4]]

    @property
    def first(self):
        o = self._fl()
        if not o[4]:
            return None
        return Fault(FAULTS[int(o[5])], int(o[6]), int(o[7]), int(o[9]) if o[8] else None)

    # ------------------------------------------------------------------ state
    def state(self):
        """The state as a ``engine_py.Engine`` (attributes only), for the macro layer."""
        n = self.lib.emu_state_size(self.h)
        o = np.zeros(n + 8, dtype=np.int64)
        self.lib.emu_get_state(self.h, _p(o))
        v = o.tolist()
        c = self.cfg
        nS, nL, nF = c.nSlots, c.nLevels, c.nFrames
        s = self.py
        it = iter(v)
        nx = lambda: next(it)               # noqa: E731
        u = lambda x: x % (1 << 64)         # noqa: E731
        (t, hm, mb, mbase, mit, he, ev, hd, dx, dt, went, busy, hl, lastS, npulse, nemit,
         last_input) = [nx() for _ in range(17)]
        s.t = t
        s.mode = [mb, s.blocks[mb], mbase, mit] if hm else None
        s.ev = ev if he else None
        s.dec = (dx, dt) if hd else None
        s.went, s.busy = went, busy
        s.lastS = lastS if hl else None
        s.npulse, s.nemit, s.last_input = npulse, nemit, last_input
        s.base = [u(nx()) for _ in range(nS)]
        s.cnt = [nx() for _ in range(nL)]
        s.nclr = [nx() for _ in range(nL)]
        s.snap = [u(nx()) for _ in range(nS)]
        s.frames = [u(nx()) for _ in range(nF)]
        s.spend = {}
        for j in range(nS):
            hs, val, T = nx(), u(nx()), nx()
            if hs:
                s.spend[j] = (val, T)
        s.pend = deque((nx(), nx(), nx()) for _ in range(nx()))
        s.desc = deque()
        for _ in range(nx()):
            d = [nx() for _ in range(7)]
            s.desc.append(d + [[u(nx()) for _ in range(nS)]])
        s.fins = [nx() for _ in range(nx())]
        s.fifo = deque()
        for _ in range(nx()):
            arr, S, blk, addr, ok, ei, pi = [nx() for _ in range(7)]
            snap = [u(nx()) for _ in range(nS)]
            s.fifo.append([arr, S, blk, addr, s.sched[ei] if ok else None,
                           s.cpulses[pi] if ok else None, snap])
        hz = []
        for _ in range(c.pipe):
            hs, h0, hb = nx(), nx(), nx()
            hz.append((h0, hb) if hs else None)
        s.hz = deque(hz)
        s.bus = {}
        for _ in range(nx()):
            b, val, tb = nx(), nx(), nx()
            s.bus[b] = (bool(val), tb)
        return s

    def load(self, s):
        """Write back a state taken by :meth:`state` (and changed by the macro layer)."""
        c = self.cfg
        nS = c.nSlots
        sg = lambda x: x - (1 << 64) if x >= 1 << 63 else x    # noqa: E731
        o = [s.t, int(s.mode is not None), s.mode[0] if s.mode else 0, s.mode[2] if s.mode else 0,
             s.mode[3] if s.mode else 0, int(s.ev is not None), s.ev or 0, int(s.dec is not None),
             s.dec[0] if s.dec else 0, s.dec[1] if s.dec else 0, s.went, s.busy,
             int(s.lastS is not None), s.lastS if s.lastS is not None else 0, s.npulse, s.nemit,
             s.last_input]
        o += [sg(x) for x in s.base] + list(s.cnt) + list(s.nclr) + [sg(x) for x in s.snap]
        o += [sg(x) for x in s.frames]
        for j in range(nS):
            w = s.spend.get(j)
            o += [1, sg(w[0]), w[1]] if w else [0, 0, 0]
        o.append(len(s.pend))
        for r in s.pend:
            o += list(r)
        o.append(len(s.desc))
        for d in s.desc:
            o += d[:7] + [sg(x) for x in d[7]]
        o.append(len(s.fins))
        o += s.fins
        o.append(len(s.fifo))
        sched_idx = {id(e): i for i, e in enumerate(s.sched)}
        for tk in s.fifo:
            ok = tk[4] is not None
            o += [tk[0], tk[1], tk[2], tk[3], int(ok), sched_idx[id(tk[4])] if ok else -1,
                  tk[5].idx if ok else -1] + [sg(x) for x in tk[6]]
        for h in s.hz:
            o += [0, 0, 0] if h is None else [1, h[0], h[1]]
        o.append(len(s.bus))
        for b, (val, tb) in sorted(s.bus.items()):
            o += [b, int(val), tb]
        a = np.array(o, dtype=np.int64)
        self.lib.emu_set_state(self.h, _p(a))
