"""Event-driven tone-player engine, pure Python (the fallback of the fast emulator).

The rules are those of the reference emulator ``qick.qick2.player_emu`` (itself replayed
record for record against the Lean model): the same phases in the same order, the same
records and faults. Two things differ, neither observable:

* **Quiet cycles are skipped.** After each cycle, :meth:`Engine.next_event` computes the
  first later cycle at which any phase could act (a boundary, a command, a decision, an
  emission, a dispatch, a dropped record, a gap, a held slot write, a queued command),
  assuming no input arrives before it. Every condition of every phase is monotone in time
  while nothing acts, so the first cycle where it holds is computed directly. In the
  skipped cycles the only state that moves is the horizon delay line and the list of
  finished iterations; :meth:`Engine.skip_to` updates both. The proof sketch is in
  ``slab/notes/qick2-emulator.md``; the differential tests check it on every run.
* **Records are tuples.** A pulse record is ``("pulse", fields)`` with the 18 fields of
  ``player_emu.Ev`` in order; :func:`to_ref_log` converts a log to the reference form.

Loop iterations that repeat exactly are handled by :mod:`qick.qick2.emu.macro`, which
reads and writes the state through :meth:`Engine.state` / :meth:`Engine.load`.
"""
from __future__ import annotations

from collections import deque

import numpy as np
from typing import List, Optional

from ..player_emu import Cfg, Tables, Slot, Stop, Fixed, Lookup, Loop, Ev, Fault, Flags

INF = 1 << 62
EV_FIELDS = ("t", "sched", "sub", "blk", "addr", "pulse", "freq", "phase", "gain", "env", "dur",
             "frate", "grate", "q", "frame", "ph0", "tAbs", "prevEnd")
FAULT_KINDS = ("late", "overlap", "stale", "underrun")


def src(s):
    """(is_slot, value) of a pulse field."""
    return (True, s.i) if isinstance(s, Slot) else (False, s)


class CPulse:
    """A pulse-table entry with its sources pre-decoded."""
    __slots__ = ("idx", "freq", "phase", "gain", "env", "dur", "frame", "inc", "when", "toff",
                 "frate", "grate", "rampEnd", "p")

    def __init__(self, idx, p, cfg):
        self.idx = idx
        self.p = p
        self.freq, self.phase, self.gain = src(p.freq), src(p.phase), src(p.gain)
        self.env = p.env
        self.dur, self.inc, self.frate, self.grate = src(p.dur), src(p.inc), src(p.frate), src(p.grate)
        self.frame = p.frame % cfg.nFrames
        self.when = {"none": 0, "before": 1, "after": 2}[p.when]
        self.toff = None if p.toff is None else p.toff % cfg.nSlots
        self.rampEnd = {"coherent": 0, "toFrame": 1, "toFrameStart": 2}[p.rampEnd]


def to_ref_log(log):
    """A log of this engine (records and macro chunks) in the reference form."""
    out = []
    for r in iter_log(log):
        out.append(("pulse", Ev(*r[1])) if r[0] == "pulse" else r)
    return out


def iter_log(log):
    for r in log:
        if type(r) is tuple:
            yield r
        else:                       # a macro chunk
            yield from r.records()


class Engine:
    """One tone player, event driven. ``step(inp)`` runs cycle ``t`` (with that cycle's
    inputs, a ``player_emu.Inp`` or None); ``next_event()`` is the first cycle that must be
    stepped if no input comes; ``skip_to(c)`` jumps there."""

    backend = "py"

    def __init__(self, tables: Tables):
        self.tb = tables
        c = self.cfg = tables.cfg
        self._kE, self._pipe, self._fifo, self._dq = c.kE, c.pipe, c.fifo, c.dq
        self._dlead, self._lw, self._lmin, self._cn = c.dlead, c.lw, c.lmin, c.cnotice
        self._mask, self._emask, self._smask, self._spc, self._rf = c.mask, c.emask, c.smask, c.spc, c.rf
        self._nS, self._nL, self._nF = c.nSlots, c.nLevels, c.nFrames
        self._gwm = 1 << (c.gw + c.rf)
        nP = tables._depth(tables.nP, tables.pulses)
        nSd = tables._depth(tables.nS, tables.sched)
        nB = tables._depth(tables.nB, tables.blocks)
        self.cpulses = [CPulse(i, tables.pulses[i], c) for i in range(min(nP, len(tables.pulses)))]
        self.nP = nP
        self.sched = tables.sched[:nSd]
        self.nSd = nSd
        self.blocks = tables.blocks[:nB]
        self.nB = nB
        self.steps = [[tables.get_step(i, j) for j in range(c.nLevels)] for i in range(c.nSlots)]
        self.track = False          # macro layer: record each pulse's snapshot
        self.wtrack = False         # keep every pulse's slot snapshot (windows)
        self.ws = []
        self.reset()

    # ------------------------------------------------------------------ state
    def reset(self):
        c = self.cfg
        self.t = 0
        self.mode = None            # [b, blk, base, it]
        self.pend = deque()         # (T, b, rd)
        self.ev = None
        self.base = [0] * c.nSlots
        self.spend = {}
        self.cnt = [0] * c.nLevels
        self.nclr = [0] * c.nLevels  # clears per level (macro layer)
        self.snap = [0] * c.nSlots
        self.frames = [0] * c.nFrames
        self.bus = {}
        self.busy = 0
        self.dec = None
        self.went = 0
        self.desc = deque()         # [b, base, dend, start, n, k, avail, snap]
        self.fins = []
        self.fifo = deque()         # [arr, S, blk, addr, entry, cpulse, snap]
        self.lastS = None
        self.hz = deque([None] * c.pipe)
        self.flags = [False, False, False, False]
        self.first = None
        self.log = []
        self.snaps = []             # per pulse record when tracking (macro layer)
        self.nemit = 0
        self.npulse = 0
        self.last_input = -1

    # ------------------------------------------------------------------ helpers
    def _slots(self):
        b, st, cnt, m = self.base, self.steps, self.cnt, self._smask
        return [(b[i] + sum(s * k for s, k in zip(st[i], cnt))) % m for i in range(self._nS)]

    def _get_block(self, b):
        return self.blocks[b] if 0 <= b < self.nB and b < len(self.blocks) else None

    def _desc_seen(self, t):
        n = len(self.desc)
        for f in self.fins:
            if t < f + 2:
                n += 1
        return n

    def _hand_over(self, b, blk, base, t):
        if blk.n:
            self.desc.append([b, base, base + blk.len, blk.start, blk.n, 0, t + 2, self.snap])

    def _enter(self, b, base, t, rs):
        blk = self._get_block(b)
        if blk is None:
            self.mode = None
            rs.append(("miss", "block", b, t, b))
            return
        self.mode = [b, blk, base, 0]
        self.snap = self._slots()
        self.dec = None
        self.went = t
        self._hand_over(b, blk, base, t)

    def _target(self, b, D, tg, t, rs):
        if tg is None:
            self.mode = None
            rs.append(("miss", "target", b, t, b))
        elif tg[1] is None:
            self.mode = None
        else:
            self._enter(tg[1], D, t, rs)

    def _clear(self, l):
        self.cnt[l] = 0
        self.nclr[l] += 1

    # ------------------------------------------------------------------ one cycle
    def step(self, inp=None) -> list:
        t = self.t
        kE = self._kE
        rs = []
        if inp is not None and (inp.cmds or inp.bus):
            self.last_input = t
            self._inputs(inp, t, rs)
        if self.spend:
            for j in sorted(self.spend):
                w = self.spend[j]
                if w[1] <= t + kE:
                    self.base[j] = w[0]
                    del self.spend[j]
        # A: boundary
        r = self.mode
        if r is not None and r[2] + r[1].len <= t + kE and self._ready(r, t):
            self._phase_a(r, t, rs)
        # B: command
        if self.pend:
            if self.mode is None:
                T, b, rd = self.pend[0]
                if (T <= t + kE and rd <= t and (self.ev is None or self.ev + 1 != t)
                        and self._desc_seen(t) < self._dq):
                    self.pend.popleft()
                    self.ev = t
                    self.cnt = [0] * self._nL
                    rs.append(("cmd", b, T, t))
                    self._enter(b, T, t, rs)
            for T, b, _ in self.pend:
                if T == t + kE:
                    rs.append(("queued", b, T, t))
        # D: decision
        r = self.mode
        if r is not None and self.dec is None and type(r[1].next) is Lookup and self._lw:
            blk = r[1]
            if r[3] + 1 >= blk.reps:
                D = r[2] + blk.len
                if D <= t + self._dlead:
                    bits = list(blk.next.bits)[:min(self._lw, 4)]
                    v, ok, went, bus = 0, True, self.went, self.bus
                    for j in reversed(bits):
                        w = bus.get(j)
                        if w is not None and went <= w[1]:
                            v = (1 if w[0] else 0) + 2 * v
                        else:
                            v, ok = 2 * v, False
                    self.dec = (v, t)
                    rs.append(("decide", r[0], D, t, ok))
        # C: emit
        if self.desc and len(self.fifo) < self._fifo:
            d = self.desc[0]
            if d[6] <= t:
                self._emit(d, t, rs)
        # horizon
        if self.desc:
            h = (self.desc[0][1], self.desc[0][0])
        elif self.mode is not None:
            h = (self.mode[2] + self.mode[1].len, self.mode[0])
        elif self.pend:
            h = (self.pend[0][0], self.pend[0][1])
        else:
            h = None
        # P: dispatch
        fifo = self.fifo
        if fifo:
            if any(tk[4] is None for tk in fifo):
                kept = deque(tk for tk in fifo if not (tk[4] is None and tk[0] <= t))
                if len(kept) != len(fifo):
                    self.fifo = fifo = kept
        if fifo and fifo[0][0] <= t:
            if fifo[0][1] <= t:
                self._start(fifo.popleft(), t, rs)
        elif self._pipe:
            h0 = self.hz[0]
            if h0 is not None and h0[0] <= t:
                rs.append(("gap", h0[1], h0[0], t))
        if self._pipe:
            self.hz.popleft()
            self.hz.append(h)
        if self.fins:
            self.fins = [f for f in self.fins if t + 1 < f + 2]
        if rs:
            self._faults(rs)
            self.log.extend(rs)
        self.t = t + 1
        return rs

    def _inputs(self, inp, t, rs):
        c = self.cfg
        kE, nS = self._kE, self._nS
        for cm in inp.cmds:
            if cm.kind == "startAt" and cm.b < t + self._cn:
                rs.append(("short", cm.a, cm.b, t))
        held = set(self.spend)
        for cm in inp.cmds:
            if cm.kind == "slotAt":
                j = cm.a % nS
                if cm.c < t + kE or j in held:
                    rs.append(("slotLate", j, t))
                if cm.c >= t + kE:
                    held.add(j)
                else:
                    held.discard(j)
        for bit, val in inp.bus:
            self.bus[bit] = (bool(val), t)
        for cm in inp.cmds:
            k = cm.kind
            if k == "start":
                self.pend.append((t + self._cn, cm.a, t + (self._cn - kE)))
            elif k == "startAt":
                self.pend.append((cm.b, cm.a, t + (self._cn - kE)))
            elif k == "slot":
                self.base[cm.a % nS] = cm.b % self._smask
            elif k == "slotAt":
                j = cm.a % nS
                if cm.c < t + kE:
                    self.base[j] = cm.b % self._smask
                    self.spend.pop(j, None)
                else:
                    self.spend[j] = (cm.b % self._smask, cm.c)
            elif k == "frame":
                self.frames[cm.a % self._nF] = cm.b % self._mask
            else:
                raise ValueError(k)

    def _ready(self, r, t):
        if self.ev is not None and self.ev + 1 == t:
            return False
        if self._desc_seen(t) >= self._dq:
            return False
        blk = r[1]
        if r[3] + 1 < blk.reps:
            return True
        nx = type(blk.next)
        if nx is Lookup and self._lw != 0:
            return self.dec is not None and self.dec[1] + self._dlead <= t + self._kE
        if nx is Fixed or nx is Loop:
            return self.went + self._lmin <= t
        return True

    def _phase_a(self, r, t, rs):
        b, blk, base, it = r
        D = base + blk.len
        rs.append(("bound", b, D, t))
        self.ev = t
        nL = self._nL
        if it + 1 < blk.reps:
            if blk.lvl is not None:
                self.cnt[blk.lvl % nL] += 1
            self.mode = [b, blk, D, it + 1]
            self.snap = self._slots()
            self.dec = None
            self.went = t
            self._hand_over(b, blk, D, t)
            return
        if blk.lvl is not None:
            self._clear(blk.lvl % nL)
        nx = blk.next
        tn = type(nx)
        if tn is Stop:
            self.mode = None
        elif tn is Fixed:
            self._enter(nx.b, D, t, rs)
        elif tn is Lookup:
            if self._lw == 0:
                self.mode = None
                return
            x = self.dec[0] if self.dec is not None else 0
            tg = ("some", nx.tgt[x]) if x < len(nx.tgt) else None
            self._target(b, D, tg, t, rs)
        elif tn is Loop:
            l = nx.lvl % nL
            if self.cnt[l] + 1 < nx.count:
                self.cnt[l] += 1
                self._enter(nx.body, D, t, rs)
            else:
                self._clear(l)
                self._target(b, D, ("some", nx.exit), t, rs)
        else:
            raise TypeError(nx)

    def _emit(self, d, t, rs):
        a = d[3] + d[5]
        d[5] += 1
        if d[5] >= d[4]:
            self.desc.popleft()
            self.fins.append(t)
        self.nemit += 1
        snap = d[7]
        if a >= self.nSd or a >= len(self.sched):
            self.fifo.append([t + self._pipe, 0, d[0], a, None, None, snap])
            rs.append(("miss", "entry", a, t, d[0]))
            return
        e = self.sched[a]
        if e.pulse >= self.nP or e.pulse >= len(self.cpulses):
            self.fifo.append([t + self._pipe, 0, d[0], a, None, None, snap])
            rs.append(("miss", "pulse", e.pulse, t, d[0]))
            return
        p = self.cpulses[e.pulse]
        toff = 0 if p.toff is None else snap[p.toff]
        S = d[1] + e.dt + toff
        self.fifo.append([t + self._pipe, S, d[0], a, e, p, snap])
        bad = (self.lastS is not None and S <= self.lastS) or d[2] <= S
        self.lastS = S
        if bad:
            rs.append(("order", d[0], a, S, t))

    def _start(self, tk, t, rs):
        _, S, blk, addr, e, p, snap = tk
        mask, emask, rf = self._mask, self._emask, self._rf
        fi = p.frame
        s = p.inc
        inc = snap[s[1] % self._nS] if s[0] else s[1]
        f0 = self.frames[fi]
        fb = (f0 + inc) % mask if p.when == 1 else f0
        fa = (fb + inc) % mask if p.when == 2 else fb
        s = p.dur
        dur = snap[s[1] % self._nS] if s[0] else s[1]
        s = p.frate
        frate = (snap[s[1] % self._nS] if s[0] else s[1]) % emask
        sub = e.sub % self._spc
        tAbs = t * self._spc + sub
        re = p.rampEnd
        if re:
            qa = (frate * (dur * (dur - 1) // 2) % emask) >> rf
            if re == 1:
                dF = (frate * dur % emask) >> rf
                q = (qa - dF * (tAbs + dur)) % mask
            else:
                q = qa % mask
        else:
            q = 0
        s = p.freq
        fr = (snap[s[1] % self._nS] if s[0] else s[1]) % mask
        s = p.phase
        ph0 = snap[s[1] % self._nS] if s[0] else s[1]
        s = p.gain
        gain = snap[s[1] % self._nS] if s[0] else s[1]
        s = p.grate
        gr = (snap[s[1] % self._nS] if s[0] else s[1]) % self._gwm
        if gr >= self._gwm >> 1:
            gr -= self._gwm
        rs.append(("pulse", (t, S, sub, blk, addr, p.idx, fr, (fr * tAbs + fb + ph0) % mask, gain,
                             p.env, dur, frate, gr, q, fb, ph0, tAbs, self.busy)))
        if self.track:
            self.snaps.append(snap)
        if self.wtrack:
            self.ws.append(snap)
        self.npulse += 1
        self.frames[fi] = (fa + q) % mask
        end = tAbs + dur
        if end > self.busy:
            self.busy = end

    def _faults(self, rs):
        fl = self.flags
        kE = self._kE
        for r in rs:
            k = r[0]
            fs = None
            if k == "pulse":
                e = r[1]
                if e[0] != e[1]:
                    fs = [Fault("late", e[0], e[3], e[4])]
                if e[16] < e[17] and not self.cfg.overlapOK:
                    fs = (fs or []) + [Fault("overlap", e[0], e[3], e[4])]
            elif k == "bound" or k == "cmd":
                if r[3] + kE != r[2]:
                    fs = [Fault("late", r[3], r[1], None)]
            elif k == "slotLate":
                fs = [Fault("late", r[2], r[1], None)]
            elif k == "queued" or k == "short" or k == "gap":
                fs = [Fault("late", r[3], r[1], None)]
            elif k == "order":
                fs = [Fault("late", r[4], r[1], r[2])]
            elif k == "decide":
                if r[3] + self._dlead != r[2]:
                    fs = [Fault("late", r[3], r[1], None)]
                if not r[4]:
                    fs = (fs or []) + [Fault("stale", r[3], r[1], None)]
            elif k == "miss":
                fs = [Fault("underrun", r[3], r[4], r[2] if r[1] == "entry" else None)]
            if fs:
                for f in fs:
                    fl[FAULT_KINDS.index(f.kind)] = True
                    if self.first is None:
                        self.first = f

    # ------------------------------------------------------------------ events
    def _dq_time(self, t0):
        """First cycle >= t0 at which fewer than dq iterations are outstanding as seen."""
        k = self._dq - len(self.desc)
        if k <= 0:
            return INF
        fins = self.fins
        if len(fins) < k:
            return t0
        return max(t0, fins[-k] + 2)

    def next_event(self) -> int:
        """The first cycle >= t at which a step does anything, if no input comes first."""
        t0 = self.t
        kE = self._kE
        c = INF
        for v, T in self.spend.values():
            c = min(c, max(t0, T - kE))
        r = self.mode
        if r is not None:
            b, blk, base, it = r
            D = base + blk.len
            ca = max(t0, D - kE, self._dq_time(t0))
            nx = type(blk.next)
            if it + 1 < blk.reps:
                pass
            elif nx is Lookup and self._lw:
                if self.dec is None:
                    ca = INF
                    c = min(c, max(t0, D - self._dlead))     # phase D
                else:
                    ca = max(ca, self.dec[1] + self._dlead - kE)
            elif nx is Fixed or nx is Loop:
                ca = max(ca, self.went + self._lmin)
            if ca < INF and self.ev is not None and ca == self.ev + 1:
                ca += 1
            c = min(c, ca)
        if self.pend:
            if r is None:
                T, b, rd = self.pend[0]
                cb = max(t0, T - kE, rd, self._dq_time(t0))
                if cb < INF and self.ev is not None and cb == self.ev + 1:
                    cb += 1
                c = min(c, cb)
            for T, b, _ in self.pend:
                if T - kE >= t0:
                    c = min(c, T - kE)
        if self.desc and len(self.fifo) < self._fifo:
            c = min(c, max(t0, self.desc[0][6]))
        fifo = self.fifo
        arr_head = INF
        if fifo:
            for tk in fifo:
                if tk[4] is None:
                    c = min(c, max(t0, tk[0]))
            h = fifo[0]
            arr_head = h[0]
            if h[4] is not None:
                c = min(c, max(t0, h[0], h[1]))
        if self._pipe and c > t0:
            lim = min(c, arr_head)           # gaps only while the head has not arrived
            hz = self.hz
            for i in range(self._pipe):
                ci = t0 + i
                if ci >= lim:
                    break
                h = hz[i]
                if h is not None and h[0] <= ci:
                    c = ci
                    break
            else:
                H = self._horizon()
                if H is not None:
                    cg = max(t0 + self._pipe, H[0])
                    if cg < lim:
                        c = min(c, cg)
        return c

    def _horizon(self):
        if self.desc:
            return (self.desc[0][1], self.desc[0][0])
        if self.mode is not None:
            return (self.mode[2] + self.mode[1].len, self.mode[0])
        if self.pend:
            return (self.pend[0][0], self.pend[0][1])
        return None

    def skip_to(self, c: int):
        """Jump over quiet cycles to cycle c (c <= next_event())."""
        k = c - self.t
        if k <= 0:
            return
        if self._pipe:
            H = self._horizon()
            if k >= self._pipe:
                self.hz = deque([H] * self._pipe)
            else:
                for _ in range(k):
                    self.hz.popleft()
                    self.hz.append(H)
        if self.fins:
            self.fins = [f for f in self.fins if f >= c - 1]
        self.t = c

    def run_until(self, until: int, inputs=None):
        """Run from the present cycle to ``until`` (exclusive) with inputs {cycle: Inp}."""
        times = sorted(k for k in (inputs or {}) if k >= self.t)
        ii = 0
        while True:
            ti = times[ii] if ii < len(times) else INF
            c = self.next_event()
            if ti <= c:
                c = ti
            if c >= until:
                self.skip_to(until)
                return
            self.skip_to(c)
            if c == ti:
                self.step(inputs[ti])
                ii += 1
            else:
                self.step(None)

    # ------------------------------------------------------------------ results
    def flags_obj(self):
        return Flags(*self.flags)

    def pulse_count(self):
        return self.npulse

    # ------------------------------------------------------------------ for the macro layer
    def state(self):
        return self

    def load(self, s):
        pass

    def nlog(self):
        return len(self.log)

    def log_slice(self, a, b):
        return self.log[a:b]

    def append_chunk(self, ch):
        self.log.append(ch)

    def set_track(self, on):
        self.track = on

    def set_wtrack(self, on):
        self.wtrack = on

    def ws_array(self):
        """(pulses, nSlots) int64: the slot snapshot of every pulse start so far."""
        return np.array(self.ws, dtype=np.int64).reshape(len(self.ws), self.cfg.nSlots)

    def nsnaps(self):
        return len(self.snaps)

    def snaps_slice(self, a, b):
        return self.snaps[a:b]

    def clear_snaps(self):
        self.snaps = []
