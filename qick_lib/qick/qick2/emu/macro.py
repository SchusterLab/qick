"""Closed-form loops: iterations that repeat exactly, apart from affine slot steps.

The engine's state splits into a *control* part (block, iteration, every pending time,
the emitter's descriptors, the FIFO's records, the horizon delay line, the lookup
decision, the loop counters) and a *data* part (slot values and snapshots, frames). Data
reaches control only through slots used as a duration or a time offset (``dur``, ``toff``)
and through result-bus bits. So if

1. at two block boundaries c0 < c1 (P = c1 - c0) the control state is the same up to the
   time shift P (every time relative to the clock), with the iteration index and the loop
   counters allowed to advance by fixed amounts d_it, d_l (a level that was cleared in
   between must not advance),
2. every slot snapshot held at c1 equals the one at c0 plus Delta = sum_l step(., l) d_l
   (mod 2^sw), and Delta is 0 for every slot used as a duration or time offset,
3. no input arrived in (c0, c1], no command or timed slot write is pending, every
   result-bus write is older than c0 (so every lookup reads the same invalid bits),
4. the busy end (where earlier pulses end) is the same relative to the clock when the
   period starts a pulse, and the last emitted start likewise when it emits,

then the next period does exactly what this one did, shifted by P, with every snapshot
shifted by Delta; by induction so do the next M periods, as long as no counter reaches its
limit (iteration count of the running block, count of every loop on an advancing level),
no input arrives and the run does not end. This module checks 1-4 at every boundary,
bounds M by those limits, and replaces the M periods by a :class:`Chunk`: the template
(the period's records) plus closed forms for every field:

* times: + m P (t, scheduled time, boundary and decision times), + m P SPC (t_abs, the
  previous pulses' end);
* slot-sourced fields: the period-0 snapshot + m Delta, mod 2^sw, then the field's own
  reduction (frequency mod 2^pw, rates mod 2^(pw+rf), gain rate signed);
* frames: the frame at each start is the frame at the chunk's start plus the running sum
  of the increments (increment before/after and the ramp end q, which depends on t_abs);
  in closed form when every increment is affine in m, else by a vectorised running sum.

All arithmetic is exact (numpy uint64 wraps modulo 2^64, and every reduction is modulo a
power of two that divides 2^64; configurations wider than 64 bits are not accelerated).
The differential tests compare every record of the expanded chunks with the reference.
"""
from __future__ import annotations

from typing import List, Optional

import numpy as np

from ..player_emu import Lookup, Loop
from .records import EV_FIELDS, _dtype

INF = 1 << 62
U = np.uint64


def _u(x):
    return np.asarray(x, dtype=np.uint64)


class MacroEngine:
    """An engine with closed-form loops; same interface as the engine it wraps (the
    Python engine, or the C core, whose state is exported at boundaries)."""

    def __init__(self, e):
        self.e = e
        self.backend = e.backend + "+macro"
        self.cfg = e.cfg
        c = self.cfg
        self.ok = (c.pw + c.rf <= 64 and c.gw + c.rf <= 63 and c.sw <= 63 and c.spc < (1 << 16))
        if self.ok:
            for p in e.cpulses:
                for s in (p.freq, p.phase, p.gain, p.dur, p.inc, p.frate, p.grate):
                    if not s[0] and not (-(1 << 62) < s[1] < (1 << 62)):
                        self.ok = False
        # slots that reach control (duration, time offset)
        self.ctrl_slots = set()
        for p in e.cpulses:
            if p.dur[0]:
                self.ctrl_slots.add(p.dur[1] % c.nSlots)
            if p.toff is not None:
                self.ctrl_slots.add(p.toff)
        # loop counts per level
        self.loop_min = {}
        for b in e.blocks:
            if isinstance(b.next, Loop):
                l = b.next.lvl % c.nLevels
                self.loop_min[l] = min(self.loop_min.get(l, INF), b.next.count)
        e.set_track(self.ok)
        self.hist = {}
        self.nchunks = 0
        self.periods = 0
        # the C core's state is exported at key points: sample every `stride` boundaries,
        # more sparsely while no period is found (any two samples with equal control
        # state are a valid period, so sampling loses no exactness)
        self.cheap = e.backend == "py"
        self.stride, self.fails, self.nb = 1, 0, 0
        # C core: a chunk costs about as much as running a few thousand records; when the
        # chunks found are small, sample rarely (exactness does not depend on sampling)
        self.min_stride, self.saved = 1, 0

    # the engine interface
    @property
    def t(self):
        return self.e.t

    @property
    def log(self):
        return self.e.log

    @property
    def flags(self):
        return self.e.flags

    @property
    def first(self):
        return self.e.first

    def next_event(self):
        return self.e.next_event()

    def pulse_count(self):
        return self.e.pulse_count()

    def set_wtrack(self, on):
        self.e.set_wtrack(on)

    def ws_array(self):
        return self.e.ws_array()

    def skip_to(self, c):
        self.e.skip_to(c)

    def _reset_hist(self):
        self.hist.clear()
        self.e.clear_snaps()

    def step(self, inp=None):
        self._reset_hist()
        return self.e.step(inp)

    def run_until(self, until: int, inputs=None):
        e = self.e
        if not self.ok:
            e.run_until(until, inputs)
            return
        self._reset_hist()
        if e.backend == "c":
            import ctypes
            rows, n = e.input_rows(inputs)
            pos = ctypes.c_int64(0)
            while e.run_part(until, rows, n, pos, self.stride):
                nxt = int(rows[pos.value, 0]) if pos.value < n else INF
                self._key_point(min(nxt, until))
            e._check()
            return
        inputs = inputs or {}
        times = sorted(k for k in inputs if k >= e.t)
        ii = 0
        while True:
            ti = times[ii] if ii < len(times) else INF
            c = e.next_event()
            if ti <= c:
                c = ti
            if c >= until:
                e.skip_to(until)
                return
            e.skip_to(c)
            if c == ti:
                rs = e.step(inputs[ti])
                ii += 1
            else:
                rs = e.step(None)
            for r in rs:
                if r[0] == "bound":
                    nxt = times[ii] if ii < len(times) else INF
                    self._key_point(min(nxt, until))
                    break

    # ------------------------------------------------------------------ detection
    @staticmethod
    def _ctrl_key(s):
        t = s.t
        m = s.mode
        return (
            None if m is None else (m[0], m[2] - t),
            None if s.ev is None else s.ev - t,
            tuple(s.base),
            None if s.dec is None else (s.dec[0], s.dec[1] - t),
            s.went - t,
            tuple((d[0], d[1] - t, d[2] - t, d[3], d[4], d[5], d[6] - t) for d in s.desc),
            tuple(f - t for f in s.fins),
            tuple((tk[0] - t, None if tk[4] is None else tk[1] - t, tk[2], tk[3])
                  for tk in s.fifo),
            tuple(None if h is None else (h[0] - t, h[1]) for h in s.hz),
        )

    def _key_point(self, t_limit):
        e = self.e
        s = e.state()
        if s.pend or s.spend:
            self._reset_hist()
            return
        key = self._ctrl_key(s)
        here = dict(t=s.t, nlog=e.nlog(), nsnap=e.nsnaps(), npulse=s.npulse, nemit=s.nemit,
                    cnt=list(s.cnt), nclr=list(s.nclr), it=None if s.mode is None else s.mode[3],
                    busy=s.busy, lastS=s.lastS,
                    snaps=[list(x) for x in [s.snap] + [d[7] for d in s.desc] + [tk[6] for tk in s.fifo]],
                    last_input=s.last_input)
        old = self.hist.get(key)
        if old is not None and self._try(s, old, here, t_limit):
            self._reset_hist()
            self.stride, self.fails = self.min_stride, 0
            return
        self.fails += 1
        if not self.cheap and self.fails >= 64 and self.stride < max(1024, self.min_stride):
            self.stride *= 2
            self.fails = 0
        if len(self.hist) > 512:
            self._reset_hist()
            here["nlog"], here["nsnap"] = e.nlog(), e.nsnaps()
        self.hist[key] = here

    def _try(self, s, k0, k1, t_limit) -> bool:
        e = self.e
        c = self.cfg
        P = k1["t"] - k0["t"]
        if P <= 0 or k1["last_input"] >= k0["t"] - 1:
            return False
        if any(w[1] >= k0["t"] - 1 for w in s.bus.values()):
            return False
        nL, nS, sm = c.nLevels, c.nSlots, c.smask
        d = []
        for l in range(nL):
            dl = k1["cnt"][l] - k0["cnt"][l]
            if k1["nclr"][l] != k0["nclr"][l] and dl != 0:
                return False
            if dl < 0:
                return False
            d.append(dl)
        delta = [sum(e.steps[i][l] * d[l] for l in range(nL)) % sm for i in range(nS)]
        if any(delta[i] for i in self.ctrl_slots):
            return False
        if len(k0["snaps"]) != len(k1["snaps"]):
            return False
        for s0, s1 in zip(k0["snaps"], k1["snaps"]):
            if any((a + dd - b) % sm for a, b, dd in zip(s0, s1, delta)):
                return False
        npul = k1["npulse"] - k0["npulse"]
        nemit = k1["nemit"] - k0["nemit"]
        if npul:
            if k1["busy"] - c.spc * k1["t"] != k0["busy"] - c.spc * k0["t"]:
                return False
        elif k1["busy"] != k0["busy"]:
            return False
        if nemit:
            if (k0["lastS"] is None) != (k1["lastS"] is None):
                return False
            if k0["lastS"] is not None and k1["lastS"] - k1["t"] != k0["lastS"] - k0["t"]:
                return False
        elif k1["lastS"] != k0["lastS"]:
            return False
        d_it = 0
        if s.mode is not None:
            d_it = k1["it"] - k0["it"]
            if d_it < 0:
                return False
        # how many more periods are exact
        M = (t_limit - k1["t"]) // P
        if d_it > 0:
            # every step of a generated period must see it + 1 < reps (boundary readiness
            # and the lookup decision test it), including the step after the closing
            # boundary: the last generated period may not enter the last iteration
            M = min(M, (s.mode[1].reps - 2 - k1["it"]) // d_it)
        for l in range(nL):
            if d[l] > 0 and l in self.loop_min:
                M = min(M, (self.loop_min[l] - 1 - k1["cnt"][l]) // d[l])
        if M < 1:
            return False
        tmpl = e.log_slice(k0["nlog"], k1["nlog"])
        if any(type(x) is not tuple for x in tmpl):
            return False
        tsn = e.snaps_slice(k0["nsnap"], k1["nsnap"])
        ch = Chunk(c, e.cpulses, tmpl, tsn, P, M, delta, list(s.frames))
        self._apply(s, ch, M, P, d, d_it, delta, npul, nemit, k0, k1)
        e.load(s)
        e.append_chunk(ch)
        return True

    def _apply(self, s, ch, M, P, d, d_it, delta, npul, nemit, k0, k1):
        c = self.cfg
        sm = c.smask
        sh = M * P
        s.frames = ch.end_frames()
        s.t += sh
        if s.mode is not None:
            m = s.mode
            s.mode = [m[0], m[1], m[2] + sh, m[3] + M * d_it]
        if s.ev is not None:
            s.ev += sh
        if s.dec is not None:
            s.dec = (s.dec[0], s.dec[1] + sh)
        s.went += sh
        memo = {}

        def sn(x):
            k = id(x)
            if k not in memo:
                memo[k] = [(v + M * dd) % sm for v, dd in zip(x, delta)]
            return memo[k]

        s.snap = sn(s.snap)
        s.desc.__init__([[x[0], x[1] + sh, x[2] + sh, x[3], x[4], x[5], x[6] + sh, sn(x[7])]
                         for x in s.desc])
        s.fins = [f + sh for f in s.fins]
        s.fifo.__init__([[tk[0] + sh, tk[1] + sh if tk[4] is not None else tk[1], tk[2], tk[3],
                          tk[4], tk[5], sn(tk[6])] for tk in s.fifo])
        if nemit and s.lastS is not None:
            s.lastS += sh
        s.hz.__init__([None if h is None else (h[0] + sh, h[1]) for h in s.hz])
        if npul:
            s.busy += sh * c.spc
        for l in range(c.nLevels):
            s.cnt[l] += M * d[l]
            s.nclr[l] += M * (k1["nclr"][l] - k0["nclr"][l])
        s.npulse += M * npul
        s.nemit += M * nemit
        self.nchunks += 1
        self.periods += M
        self.saved += M * len(ch.tmpl)
        if not self.cheap and self.nchunks >= 16 and self.saved < 2000 * self.nchunks:
            self.min_stride = 4096


class Chunk:
    """M periods of a template, in closed form. Period m (1..M) is the template shifted by
    m P cycles with every snapshot shifted by m Delta."""

    BLOCK = 1 << 15         # periods per vectorised block

    def __init__(self, cfg, cpulses, tmpl, tsnaps, P, M, delta, F1):
        self.cfg = cfg
        self.P, self.M = P, M
        self.tmpl = tmpl
        self.delta = delta
        self.tp = [r for r in tmpl if r[0] == "pulse"]
        self.J = len(self.tp)
        self.npulses = M * self.J
        self.cp = [cpulses[r[1][5]] for r in self.tp]
        self.sn = tsnaps
        self.F1 = list(F1)          # frames at the start of period 1
        self._affine = self._is_affine()
        self._fcache = (1, list(F1))
        self._end = None

    # ---------------------------------------------------------------- per-pulse terms
    def _is_affine(self):
        c = self.cfg
        for p in self.cp:
            if p.when and p.inc[0] and self.delta[p.inc[1] % c.nSlots] and c.sw < c.pw:
                return False
            if p.rampEnd and p.frate[0] and self.delta[p.frate[1] % c.nSlots]:
                return False
        return True

    def _terms(self, m):
        """Arrays (len(m), J) of each field and of the frame increment, for periods m
        (uint64 array); frames not yet applied."""
        c = self.cfg
        nS = c.nSlots
        m = _u(m)
        n = len(m)
        J = self.J
        mask, emask, smask = c.mask - 1, c.emask - 1, c.smask - 1
        mask_u, emask_u, smask_u = U(mask & ((1 << 64) - 1)), U(emask & ((1 << 64) - 1)), U(smask)
        out = {k: np.empty((n, J), dtype=np.uint64) for k in
               ("t", "sched", "tAbs", "prevEnd", "freq", "ph0", "gain", "inc", "frate", "grate", "q",
                "dur")}
        Pu = U(self.P)
        spcP = U(self.P * c.spc)
        gwm = 1 << (c.gw + c.rf)
        for j, (r, p, s) in enumerate(zip(self.tp, self.cp, self.sn)):
            e = r[1]

            def val(src):
                if not src[0]:
                    return np.full(n, src[1] & ((1 << 64) - 1), dtype=np.uint64)
                i = src[1] % nS
                return (U(s[i]) + m * U(self.delta[i])) & smask_u

            out["t"][:, j] = U(e[0]) + m * Pu
            out["sched"][:, j] = U(e[1]) + m * Pu
            tAbs = U(e[16]) + m * spcP
            out["tAbs"][:, j] = tAbs
            out["prevEnd"][:, j] = U(e[17] & ((1 << 64) - 1)) + m * spcP
            dur = U(e[10] & ((1 << 64) - 1))
            out["dur"][:, j] = dur
            fr = val(p.freq) & mask_u
            out["freq"][:, j] = fr
            out["ph0"][:, j] = val(p.phase)
            out["gain"][:, j] = val(p.gain)
            inc = val(p.inc)
            out["inc"][:, j] = inc
            frate = val(p.frate) & emask_u
            out["frate"][:, j] = frate
            gr = val(p.grate) & U(gwm - 1)
            out["grate"][:, j] = gr
            if p.rampEnd:
                d = e[10]
                tri = (d * (d - 1) // 2) & ((1 << 64) - 1)
                qa = ((frate * U(tri)) & emask_u) >> U(c.rf)
                if p.rampEnd == 1:
                    dF = ((frate * dur) & emask_u) >> U(c.rf)
                    q = (qa - dF * (tAbs + dur)) & mask_u
                else:
                    q = qa & mask_u
            else:
                q = np.zeros(n, dtype=np.uint64)
            out["q"][:, j] = q
        return out

    def _incr(self, T):
        c = self.cfg
        mask_u = U((c.mask - 1) & ((1 << 64) - 1))
        n = T["q"].shape[0]
        inc_eff = np.zeros((n, self.J), dtype=np.uint64)
        for j, p in enumerate(self.cp):
            if p.when:
                inc_eff[:, j] = T["inc"][:, j]
        return (inc_eff + T["q"]) & mask_u

    def _frames_block(self, m_a, n, F):
        """Fields for periods m_a .. m_a+n-1 given the frames F at the start of m_a;
        returns (terms, frame used per pulse (n, J), frames after)."""
        c = self.cfg
        mask_u = U((c.mask - 1) & ((1 << 64) - 1))
        T = self._terms(np.arange(m_a, m_a + n, dtype=np.uint64))
        inc = self._incr(T)
        fb = np.empty((n, self.J), dtype=np.uint64)
        Fn = list(F)
        for fi in range(c.nFrames):
            cols = [j for j, p in enumerate(self.cp) if p.frame == fi]
            if not cols:
                continue
            x = inc[:, cols].reshape(-1)
            cs = np.cumsum(x, dtype=np.uint64)
            excl = np.concatenate([np.zeros(1, dtype=np.uint64), cs[:-1]])
            f0 = (U(F[fi] & ((1 << 64) - 1)) + excl) & mask_u
            f0 = f0.reshape(n, len(cols))
            for k, j in enumerate(cols):
                p = self.cp[j]
                fb[:, j] = (f0[:, k] + T["inc"][:, j]) & mask_u if p.when == 1 else f0[:, k]
            Fn[fi] = int((U(F[fi] & ((1 << 64) - 1)) + cs[-1]) & mask_u)
        return T, fb, Fn

    def _affine_coeffs(self):
        if not hasattr(self, "_ab"):
            T = self._terms(np.array([1, 2], dtype=np.uint64))
            inc = self._incr(T)
            self._ab = [(int(inc[0, j]), int(inc[1, j]) - int(inc[0, j])) for j in range(self.J)]
        return self._ab

    def _frames_at(self, m):
        """Frames at the start of period m (1 <= m <= M+1)."""
        c = self.cfg
        if self._affine:
            F = list(self.F1)
            ab = self._affine_coeffs()
            k = m - 1                       # periods 1 .. m-1
            sm_ = k * (m) // 2 - 0          # sum of m' for m' = 1 .. m-1 = (m-1) m / 2
            for fi in range(c.nFrames):
                A = B = 0
                for j, p in enumerate(self.cp):
                    if p.frame == fi:
                        a, b = ab[j]        # incr(m') = a + b (m' - 1)
                        A += a
                        B += b
                F[fi] = (F[fi] + k * A + B * (sm_ - k)) % c.mask
            return F
        m0, F = self._fcache
        if m < m0:
            m0, F = 1, list(self.F1)
        while m0 < m:
            n = min(self.BLOCK, m - m0)
            _, _, F = self._frames_block(m0, n, F)
            m0 += n
        self._fcache = (m0, F)
        return list(F)

    def end_frames(self):
        if self._end is None:
            self._end = self._frames_at(self.M + 1) if self.J else list(self.F1)
        return list(self._end)

    # ---------------------------------------------------------------- output
    def _block_arrays(self, m_a, n):
        c = self.cfg
        F = self._frames_at(m_a)
        T, fb, _ = self._frames_block(m_a, n, F)
        mask_u = U((c.mask - 1) & ((1 << 64) - 1))
        phase = (T["freq"] * T["tAbs"] + fb + T["ph0"]) & mask_u
        gwm = 1 << (c.gw + c.rf)
        cols = {}
        for k in ("t", "sched", "tAbs", "prevEnd", "freq", "dur", "frate", "q"):
            cols[k] = T[k].astype(np.int64)
        cols["phase"] = phase.astype(np.int64)
        cols["frame"] = fb.astype(np.int64)
        cols["ph0"] = T["ph0"].astype(np.int64)
        cols["gain"] = T["gain"].astype(np.int64)
        gr = T["grate"].astype(np.int64)
        cols["grate"] = np.where(gr >= gwm >> 1, gr - gwm, gr)
        for k, idx in (("sub", 2), ("blk", 3), ("addr", 4), ("pulse", 5), ("env", 9)):
            cols[k] = np.broadcast_to(np.array([r[1][idx] for r in self.tp], dtype=np.int64), (n, self.J))
        # immediates that were negative: back to their signed value
        for j, p in enumerate(self.cp):
            for k, s in (("ph0", p.phase), ("gain", p.gain)):
                if not s[0]:
                    cols[k][:, j] = s[1]
        return cols

    def pulse_array(self, t0, t1) -> Optional[np.ndarray]:
        if not self.J:
            return None
        ts = [r[1][0] for r in self.tp]
        lo = max(1, -((-(t0 - max(ts))) // self.P))
        hi = min(self.M, (t1 - 1 - min(ts)) // self.P)
        if hi < lo:
            return None
        parts = []
        m = lo
        while m <= hi:
            n = min(self.BLOCK, hi - m + 1)
            cols = self._block_arrays(m, n)
            a = np.empty(n * self.J, dtype=_dtype())
            for f in EV_FIELDS:
                a[f] = np.asarray(cols[f]).reshape(-1)
            parts.append(a)
            m += n
        a = np.concatenate(parts)
        return a[(a["t"] >= t0) & (a["t"] < t1)]

    def slot_array(self) -> np.ndarray:
        """(npulses, nSlots) int64: the slot snapshot of every pulse start of the chunk,
        in record order (period m, pulse j: template snapshot + m Delta mod 2^sw)."""
        c = self.cfg
        if not self.J:
            return np.zeros((0, c.nSlots), dtype=np.int64)
        sm = _u(c.smask)
        sn = _u([[int(v) for v in x] for x in self.sn])               # (J, nS)
        d = _u([int(v) for v in self.delta])                          # (nS,)
        m = np.arange(1, self.M + 1, dtype=np.uint64)
        out = (sn[None, :, :] + m[:, None, None] * d[None, None, :]) % sm
        return out.reshape(self.M * self.J, c.nSlots).astype(np.int64)

    def records(self):
        """Every record of the chunk, in order (exact Python ints)."""
        P = self.P
        spc = self.cfg.spc
        m = 1
        while m <= self.M:
            n = min(self.BLOCK, self.M - m + 1)
            cols = self._block_arrays(m, n) if self.J else None
            for i in range(n):
                sh = (m + i) * P
                j = 0
                for r in self.tmpl:
                    k = r[0]
                    if k == "pulse":
                        yield ("pulse", tuple(int(cols[f][i, j]) for f in EV_FIELDS))
                        j += 1
                    elif k == "bound":
                        yield (k, r[1], r[2] + sh, r[3] + sh)
                    elif k == "decide":
                        yield (k, r[1], r[2] + sh, r[3] + sh, r[4])
                    elif k == "order":
                        yield (k, r[1], r[2], r[3] + sh, r[4] + sh)
                    elif k == "gap":
                        yield (k, r[1], r[2] + sh, r[3] + sh)
                    elif k == "miss":
                        yield (k, r[1], r[2], r[3] + sh, r[4])
                    else:
                        raise AssertionError(f"record {k} in a closed-form period")
            m += n
