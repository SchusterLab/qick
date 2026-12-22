"""Transparent waveform compiler for QICK II envelopes (prototype).

The user gives a point-by-point complex envelope, as for add_envelope today: at the DAC rate,
or at any rate plus that rate. compile_envelope() turns it into consecutive segments of
hardware primitives played back to back as one pulse. Every segment starts on a G clock
(16 samples), so there is at most one start per clock. The QICK II carrier phase follows
absolute time, so a segment's phase field is set to continue the carrier exactly.

Primitives (exact integer models; see the note slab/notes/qick2-envelopes.md section 9):

  polar(a, p)   outsel 1 (carrier only, no memory) times a gain polynomial of order a, with a
                phase polynomial of order p relative to the carrier:
                  a = 0: constant gain (a constant segment)
                  a = 1: linear gain ramp (grate; RAMPS, built)
                  a = 2: quadratic gain ramp (gacc; GORD = 2, built)
                  p = 0: phase field only;  p = 1: + frequency offset (pinc);
                  p = 2: + frequency ramp (frate; RAMPS, built)
                Gain and phase follow gen_model.py exactly (gain floored, as in the RTL;
                ramp_round=True models the proposed change to rounding).
  mem(R, interp, p)
                values stored at FS/R (R = 1, 2, 4, 8, 16), interpolated to the DAC rate with
                integer weights, then the same product. The interpolators are B-splines:
                linear (2 taps), cubic (4 taps), quintic (6, off by default); the library
                stores the least-squares coefficients, not samples of the pulse. "catmull"
                (4 taps through raw samples, off by default) is kept for comparison.
                p > 0 stores the envelope after removing a phase polynomial, which the
                carrier puts back (a chirp inside the envelope array becomes slow).
                R > 1 is proposed hardware (note, option 2).
  shape(kind)   a walk through a 1024-point, 18-bit unit table, with linear interpolation
                between table points: a Gaussian over +-4 sigma (with its derivative on Q for
                DRAG) or a cosine edge. Proposed hardware (note, option 3b).
The proposed sources hand the product 18-bit I and Q (2 bits below the 16-bit LSB).

The tolerance is checked against the user's array, not against a quantised copy:
max |E - Z| <= tol_lsb, where E is the effective complex envelope (gain x source / 2^15,
rotated by the segment's phase) and Z = 32767 z, both in 16-bit LSB of full scale. The
default is 1 LSB, or 1.5 for integer arrays (they are up to half an LSB off themselves).
Optionally, error energy <= tol_rms_db relative to the pulse energy. The result is then
checked a second time at the DAC output, with the generator's carrier and rounding. On a
window of every segment it is also checked against gen_model.pulse_samples itself.

When the tolerance cannot be met within max_words and max_segments, it raises CompileError
and gives the reason. It never degrades a waveform silently.

  python3 wavecomp.py cases     realistic pulses, a typical mix, ablations of the primitives (cases | mix | all)
"""
import os
import sys
from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, "..", "qick2_generator"))
import gen_model as gm      # noqa: E402
import numerics as nm       # noqa: E402

G_HZ = 537.6e6
L = 16                      # samples per G clock
FS = L * G_HZ               # 8.6016 GS/s
FSC = 32767.0               # full scale, LSB16
M32, M48, M56 = (1 << 32) - 1, (1 << 48) - 1, (1 << 56) - 1
TWOPI = 2 * np.pi
WORD = 16                   # complex samples per envelope word
FB = 22                     # fractional bits of the unit-table walk
NT = 1024                   # unit table points
SF = 2                      # extra fraction bits of the source stage's I, Q (18-bit bus)
SRC1 = 32767 << SF
RATES = (16, 8, 4, 2, 1)
DEG = {"linear": 1, "cubic": 3, "quintic": 5}     # B-spline degree (taps = degree + 1)
WB = 17                     # fraction bits of the interpolation weights
EVERY = {"a0", "a1", "a2", "p0", "p1", "p2", "R1", "R2", "R4", "R8", "R16", "linear", "cubic",
         "quintic", "catmull", "demod1", "demod2", "gauss", "cos"}
DEFAULT = EVERY - {"quintic", "catmull"}


class CompileError(Exception):
    pass


# ------------------------------------------------------------------ unit tables (18-bit)
def _tables():
    u = -4.0 + 8.0 * np.arange(NT + 1) / NT
    tg = np.round(SRC1 * np.exp(-u * u / 2)).astype(np.int64)
    td = np.round(SRC1 * (-u * np.exp(-u * u / 2)) / np.exp(-0.5)).astype(np.int64)
    v = np.arange(NT + 1) / NT
    tc = np.round(SRC1 * (1 - np.cos(np.pi * v)) / 2).astype(np.int64)
    return tg, td, tc


TG, TD, TC = _tables()


# ------------------------------------------------------------------ integer primitive models
def tri(n):
    return n * (n - 1) // 2


def phase_rel(n, phi, dpinc, frate):
    """Phase of the segment relative to the carrier, 2^-32 turn, for local samples n (int64).
    Equal to gen_model.phase_at(segment) - phase_at(carrier) when the segment's phase field is
    phase_c + phi - dpinc * i0."""
    th = (phi + dpinc * n) & M32
    if frate:
        f = frate & M48
        t = tri(n) & M48
        fh, fl = f >> 24, f & ((1 << 24) - 1)
        prod = ((((fh * t) & ((1 << 24) - 1)) << 24) + fl * t) & M48
        th = (th + (prod >> 16)) & M32
    return th


def gain_poly(n, g, grate, d2, rnd=False):
    """Gain per sample: order 1 (d2 = 0) as RAMPS, order 2 as GORD = 2 (56-bit wrap), floored
    as in the RTL; rnd adds half an LSB to the accumulator's start (proposed)."""
    if d2 == 0:
        v = (g << 16) + grate * n + ((1 << 15) if rnd else 0)
        return np.clip(v >> 16, -32768, 32767)
    v = (g << 32) + ((grate * n) << 16) + d2 * tri(n) + ((1 << 31) if rnd else 0)
    v = v & M56
    v = v - ((v >> 55) << 56)
    return np.clip(v >> 32, -32768, 32767)


def d2_from_gacc(gacc):
    return gm.gacc_d2(gacc)


def gacc_quant(d2):
    """Nearest d2 = m 2^e with |m| < 2^22 (the 28-bit gacc field); returns (gacc, d2q)."""
    if d2 == 0:
        return 0, 0
    e = max(0, int(np.ceil(np.log2(abs(d2) / (2 ** 22 - 1)))))
    m = int(round(d2 / 2 ** e))
    while abs(m) >= 2 ** 22:
        e += 1
        m = int(round(d2 / 2 ** e))
    if e > 31:
        return None, None
    return (e << 23) | (m & 0x7FFFFF), m << e


def _bspline(d, x):
    """Uniform B-spline of degree d, support [0, d + 1)."""
    if d == 0:
        return ((x >= 0) & (x < 1)).astype(float)
    return (x * _bspline(d - 1, x) + (d + 1 - x) * _bspline(d - 1, x - 1)) / d


@lru_cache(None)
def weights(R, kind):
    """Integer weights W[r, tap] (WB fraction bits, each row sums to 2^WB): output kR + r is
    sum_tap W[r, tap] S[k + tap]."""
    t = np.arange(R) / R
    if kind == "catmull":
        w = np.stack([(-t ** 3 + 2 * t ** 2 - t) / 2, (3 * t ** 3 - 5 * t ** 2 + 2) / 2,
                      (-3 * t ** 3 + 4 * t ** 2 + t) / 2, (t ** 3 - t ** 2) / 2], axis=1)
    else:
        d = DEG[kind]
        w = np.stack([_bspline(d, t + d - k) for k in range(d + 1)], axis=1)
    W = np.round(w * 2 ** WB).astype(np.int64)
    W[np.arange(R), np.argmax(w, axis=1)] += (1 << WB) - W.sum(axis=1)
    return W


def interp(S, R, kind, nout):
    """Stored values S (int64) to nout = K R outputs with SF extra fraction bits."""
    if R == 1:
        return S[:nout] << SF
    W, K = weights(R, kind), nout // R
    acc = sum(S[k:k + K, None] * W[None, :, k] for k in range(W.shape[1]))
    y = (acc + (1 << (WB - SF - 1))) >> (WB - SF)
    return np.clip(y, -32768 << SF, SRC1).reshape(-1)


BLK = 64


@lru_cache(256)
def _ls_factor(R, kind, K):
    """Block-tridiagonal elimination of the least-squares normal equations for K intervals."""
    w = weights(R, kind) / 2.0 ** WB
    d = w.shape[1] - 1
    n = K + d
    g = w.T @ w
    band = np.zeros((d + 1, n))                      # band[o, i] = A[i, i + o]
    for a in range(d + 1):
        for b in range(a, d + 1):
            band[b - a, a:a + K] += g[a, b]
    def block(i0, i1, j0, j1):
        i, j = np.arange(i0, i1)[:, None], np.arange(j0, j1)[None, :]
        o, m = np.abs(i - j), np.minimum(i, j)
        return np.where(o <= d, band[np.minimum(o, d), m], 0.0)
    edges = [min(x, n) for x in range(0, n + BLK, BLK)]
    if edges[-1] == edges[-2]:
        edges.pop()
    inv, up = [], []
    for q in range(len(edges) - 1):
        D = block(edges[q], edges[q + 1], edges[q], edges[q + 1])
        if q:
            D = D - up[-1].T @ inv[-1] @ up[-1]
        inv.append(np.linalg.inv(D))
        if q + 2 < len(edges):
            up.append(block(edges[q], edges[q + 1], edges[q + 1], edges[q + 2]))
    return edges, inv, up


def ls_fit(z, R, kind):
    """Stored values (complex, unrounded) whose interpolation is the least-squares fit to z.
    Only samples inside the segment count, so a step at the pulse's edge costs nothing."""
    K = len(z) // R
    w = weights(R, kind) / 2.0 ** WB
    m = z.reshape(K, R) @ w
    r = np.zeros(K + w.shape[1] - 1, complex)
    for a in range(w.shape[1]):
        r[a:a + K] += m[:, a]
    e, inv, up = _ls_factor(R, kind, K)
    y = [r[e[q]:e[q + 1]].copy() for q in range(len(inv))]
    for q in range(1, len(inv)):
        y[q] -= up[q - 1].T @ (inv[q - 1] @ y[q - 1])
    x = [None] * len(inv)
    x[-1] = inv[-1] @ y[-1]
    for q in range(len(inv) - 2, -1, -1):
        x[q] = inv[q] @ (y[q] - up[q] @ x[q + 1])
    return np.concatenate(x)


def table_walk(T, pos):
    i = pos >> FB
    f = pos & ((1 << FB) - 1)
    return T[i] + (((T[i + 1] - T[i]) * f + (1 << (FB - 1))) >> FB)


# ------------------------------------------------------------------ segments
@dataclass
class Seg:
    kind: str                  # "polar", "mem", "shape"
    n0: int                    # first sample (multiple of 16)
    n: int                     # samples
    prm: dict = field(default_factory=dict)
    words: int = 0
    forced: bool = False

    def label(self):
        p = self.prm
        if self.kind == "polar":
            a = {0: "const", 1: "ramp1", 2: "ramp2"}[p["a"]]
            return a + ("" if p["p"] == 0 else ["", "+df", "+frate"][p["p"]])
        if self.kind == "mem":
            return f"mem R{p['R']} {p['interp']}" + ("" if p["p"] == 0 else f" demod{p['p']}")
        return "shape " + p["shape"]

    def source(self, rnd=False):
        """(I, Q, g, theta_rel) per sample, integers; I, Q carry SF extra fraction bits."""
        n = np.arange(self.n, dtype=np.int64)
        p = self.prm
        th = phase_rel(n, p.get("phi", 0), p.get("dpinc", 0), p.get("frate", 0))
        if self.kind == "polar":
            g = gain_poly(n, p["g"], p.get("grate", 0), p.get("d2", 0), rnd and p["a"] > 0)
            return np.full(self.n, SRC1, np.int64), np.zeros(self.n, np.int64), g, th
        if self.kind == "mem":
            I = interp(p["S"].real.astype(np.int64), p["R"], p["interp"], self.n)
            Q = interp(p["S"].imag.astype(np.int64), p["R"], p["interp"], self.n)
            return I, Q, np.full(self.n, p["g"], np.int64), th
        pos = p["P0"] + p["step"] * n
        if p["shape"] == "gauss":
            I = table_walk(TG, pos)
            Q = (p["qs"] * table_walk(TD, pos) + (1 << 14)) >> 15
        else:
            I = table_walk(TC, pos)
            Q = np.zeros(self.n, np.int64)
        return I, Q, np.full(self.n, p["g"], np.int64), th


def effective(seg, rnd=False):
    I, Q, g, th = seg.source(rnd)
    return g * (I + 1j * Q) / (32768.0 * 2 ** SF) * np.exp(1j * TWOPI * th / 2.0 ** 32)


# ------------------------------------------------------------------ fitting
def lsq(X, y):
    """Least squares by scaled normal equations (tall, narrow X); NaN when singular."""
    sc = np.sqrt(np.sum(X * X, axis=0))
    if not np.all(np.isfinite(sc)) or np.any(sc == 0):
        return np.full(X.shape[1], np.nan)
    A = X / sc
    try:
        return np.linalg.solve(A.T @ A, A.T @ y) / sc
    except np.linalg.LinAlgError:
        return np.full(X.shape[1], np.nan)


def _quant_phase(c, n):
    """Phase polynomial c (radians, low order first) -> (phi, dpinc, frate) integers."""
    c = list(c) + [0.0] * (3 - len(c))
    frate = int(round(c[2] * 2.0 ** 49 / TWOPI))
    dpinc = int(round(c[1] * 2.0 ** 32 / TWOPI + frate / 2.0 ** 17))
    phi = int(round(c[0] * 2.0 ** 32 / TWOPI)) & M32
    if abs(frate) >= 2 ** 47:
        return None
    return phi, dpinc & M32, frate & M48


def _signed32(x):
    return x - (1 << 32) if x >= (1 << 31) else x


def fit_phase(z, pdeg):
    """Phase polynomial for z; pdeg 0 uses the principal axis (signed real amplitude)."""
    n = np.arange(len(z))
    if pdeg == 0:
        s = np.sum(z * z)
        phi = np.angle(s) / 2 if abs(s) > 0 else 0.0
        if np.sum((z * np.exp(-1j * phi)).real) < 0:
            phi += np.pi
        return [phi]
    a = np.abs(z)
    if a.min() < 1e-3 * max(a.max(), 1e-9) or a.max() < 4:
        return None
    ph = np.unwrap(np.angle(z))
    c = np.polyfit(n, ph, pdeg, w=a)[::-1]
    return list(c)


class Compiler:
    def __init__(self, Z, tol_lsb=1.0, tol_rms_db=None, allow=None, ramp_round=False):
        self.Z = Z
        self.N = len(Z)
        self.Ntot = len(Z)
        self.tol = tol_lsb
        self.E_tot = float(np.sum(np.abs(Z) ** 2)) or 1.0
        self.tol_e = None if tol_rms_db is None else 10 ** (tol_rms_db / 10) * self.E_tot
        self.allow = DEFAULT if allow is None else set(allow)
        self.rnd = ramp_round
        self.seen, self.par = {}, {}

    def ok_prim(self, name):
        return name in self.allow

    def zpad(self, a, b):
        """Z[a:b] with zeros outside the pulse."""
        out = np.zeros(b - a, complex)
        lo, hi = max(a, 0), min(b, self.N)
        if hi > lo:
            out[lo - a:hi - a] = self.Z[lo:hi]
        return out

    def check(self, seg):
        E = effective(seg, self.rnd)
        err = E - self.Z[seg.n0:seg.n0 + seg.n]
        emax = float(np.max(np.abs(err)))
        if emax > self.tol:
            return False, emax
        if self.tol_e is not None and np.sum(np.abs(err) ** 2) > self.tol_e * seg.n / self.Ntot:
            return False, emax
        return True, emax

    # --- polar
    def fit_polar(self, n0, ln, a, pdeg):
        z = self.Z[n0:n0 + ln]
        c = fit_phase(z, pdeg)
        if c is None:
            return None
        q = _quant_phase(c, ln)
        if q is None:
            return None
        phi, dpinc, frate = q
        n = np.arange(ln, dtype=np.int64)
        th = phase_rel(n, phi, dpinc, frate)
        amp = (z * np.exp(-1j * TWOPI * th / 2.0 ** 32)).real * 32768 / 32767
        if a == 0:
            cs = [float(np.mean(amp))]
        else:
            cs = list(np.polyfit(n, amp, a)[::-1])
        best = None
        if a == 0:
            g0 = cs[0]
            cands = [{"g": int(np.floor(g0)), "grate": 0, "d2": 0},
                     {"g": int(np.floor(g0)) + 1, "grate": 0, "d2": 0}]
        elif a == 1:
            grate = int(round(cs[1] * 2 ** 16))
            if abs(grate) >= 2 ** 31:
                return None
            gb = cs[0] + (0.0 if self.rnd else 0.5)
            cands = [{"g": int(np.floor(gb)) + k, "grate": grate, "d2": 0} for k in (0, 1)]
        else:
            gacc, d2 = gacc_quant(cs[2] * 2.0 ** 33)
            if gacc is None or abs(d2) * float(tri(ln)) > 2.0 ** 61:
                return None
            grate = int(round((cs[1] + d2 / 2.0 ** 33) * 2 ** 16))
            if abs(grate) >= 2 ** 31:
                return None
            gb = cs[0] + (0.0 if self.rnd else 0.5)
            cands = [{"g": int(np.floor(gb)) + k, "grate": grate, "d2": d2, "gacc": gacc}
                     for k in (0, 1)]
        for cd in cands:
            if not -32768 <= cd["g"] <= 32767:
                continue
            prm = dict(a=a, p=pdeg, phi=phi, dpinc=dpinc, frate=frate, **cd)
            seg = Seg("polar", n0, ln, prm)
            ok, e = self.check(seg)
            if best is None or e < best[1]:
                best = (seg, e, ok)
        return best

    # --- memory
    def fit_mem(self, n0, ln, R, kind, pdeg):
        n = np.arange(ln, dtype=np.int64)
        if pdeg:
            c = fit_phase(self.Z[n0:n0 + ln], pdeg)
            if c is None:
                return None
            q = _quant_phase(c, ln)
            if q is None:
                return None
            phi, dpinc, frate = q
        else:
            phi = dpinc = frate = 0
        def slow(idx):
            th = phase_rel(idx, phi, dpinc, frate)
            z = self.zpad(n0 + idx[0], n0 + idx[-1] + 1)[idx - idx[0]]
            return z * np.exp(-1j * TWOPI * th / 2.0 ** 32) * 32768 / 32767
        if R == 1:
            zs = slow(n)
        elif kind == "catmull":
            zs = slow(np.arange(-1, ln // R + 2) * R)
        else:
            zs = ls_fit(slow(n), R, kind)
        S = np.clip(np.round(zs.real), -32767, 32767) + 1j * np.clip(np.round(zs.imag), -32767, 32767)
        prm = dict(R=R, interp=kind if R > 1 else "none", p=pdeg, phi=phi, dpinc=dpinc,
                   frate=frate, g=32767, S=S)
        seg = Seg("mem", n0, ln, prm, words=-(-len(S) // WORD))
        ok, e = self.check(seg)
        return seg, e, ok

    # --- unit shapes
    def fit_gauss(self, n0, ln):
        z = self.Z[n0:n0 + ln]
        n = np.arange(ln)
        k = int(np.argmax(np.abs(z)))
        if abs(z[k]) < 16:
            return None
        phi = float(np.angle(z[k]))
        a = (z * np.exp(-1j * phi)).real
        m = a > 0.05 * a.max()
        if m.sum() < 8:
            return None
        cc = np.polyfit(n[m], np.log(a[m]), 2, w=a[m])
        if cc[0] >= 0:
            return None
        sig = np.sqrt(-1 / (2 * cc[0]))
        nc = -cc[1] / (2 * cc[0])
        A = np.exp(cc[2] - cc[1] ** 2 / (4 * cc[0]))
        for _ in range(4):                           # least squares on the samples themselves
            u = (n - nc) / sig
            f = np.exp(-u * u / 2)
            J = np.stack([f, A * f * u / sig, A * f * u * u / sig], axis=1)
            dA, dn, ds = lsq(J, a - A * f)
            if not np.isfinite(dA + dn + ds) or abs(ds) > 0.5 * sig or A + dA <= 0:
                return None
            A, nc, sig = A + dA, nc + dn, sig + ds
        u = (n - nc) / sig
        Gm = np.exp(-u * u / 2)
        Dn = -u * Gm / np.exp(-0.5)
        b = (z * np.exp(-1j * phi)).imag
        X = np.stack([Dn, Gm], axis=1) * A
        qq, eps = lsq(X, b)
        phi += eps
        if not abs(qq) < 1:
            return None
        step = int(round(NT / 8 / sig * 2 ** FB))
        P0 = int(round((-nc / sig + 4) * NT / 8 * 2 ** FB))
        pend = P0 + step * (ln - 1)
        if P0 < 0 or pend >= (NT << FB) or step <= 0:
            return None
        gq = A * 32768 / 32767
        best = None
        for g in (int(np.floor(gq)), int(np.floor(gq)) + 1):
            if g > 32767:
                continue
            prm = dict(shape="gauss", P0=P0, step=step, qs=int(round(qq * 2 ** 15)), g=g,
                       phi=int(round(phi * 2 ** 32 / TWOPI)) & M32)
            seg = Seg("shape", n0, ln, prm, words=0)
            ok, e = self.check(seg)
            if best is None or e < best[1]:
                best = (seg, e, ok)
        return best

    def fit_cos(self, n0, ln):
        z = self.Z[n0:n0 + ln]
        n = np.arange(ln)
        s = np.sum(z)
        if abs(s) == 0:
            return None
        phi = float(np.angle(s))
        a = (z * np.exp(-1j * phi)).real
        h = ln // 4                                  # a[n+h] + a[n-h] = 2 cos(wh) a[n] + const
        X = np.stack([a[h:ln - h], np.ones(ln - 2 * h)], axis=1)
        k, c0 = lsq(X, a[2 * h:] + a[:ln - 2 * h])
        if not -2 < k < 2:
            return None
        w = np.arccos(k / 2) / h
        X = np.stack([np.ones(ln), np.cos(w * n), np.sin(w * n)], axis=1)
        _, c1, c2 = lsq(X, a)
        A, psi = 2 * np.hypot(c1, c2), np.arctan2(c2, -c1)
        for _ in range(4):
            c, sn = np.cos(w * n + psi), np.sin(w * n + psi)
            J = np.stack([(1 - c) / 2, A / 2 * sn, A / 2 * sn * n], axis=1)
            dA, dp, dw = lsq(J, a - A * (1 - c) / 2)
            if not np.isfinite(dA + dp + dw):
                return None
            A, psi, w = A + dA, psi + dp, w + dw
        if A < 16 or A > 40000:
            return None
        v0, sl = (psi / np.pi) % 2, w / np.pi
        if v0 > 2 - 1e-6:
            v0 -= 2
        if v0 > 1:
            v0, sl = 2 - v0, -sl
        step = int(round(sl * NT * 2 ** FB))
        P0 = min(max(int(round(v0 * NT * 2 ** FB)), 0), (NT << FB) - 1) if -1e-6 < v0 < 1 + 1e-6 else -1
        lo, hi = min(P0, P0 + step * (ln - 1)), max(P0, P0 + step * (ln - 1))
        if lo < 0 or hi >= (NT << FB) or step == 0:
            return None
        gq = A * 32768 / 32767
        best = None
        for g in (int(np.floor(gq)), int(np.floor(gq)) + 1):
            if g > 32767:
                continue
            prm = dict(shape="cos", P0=P0, step=step, g=g,
                       phi=int(round(phi * 2 ** 32 / TWOPI)) & M32)
            seg = Seg("shape", n0, ln, prm, words=0)
            ok, e = self.check(seg)
            if best is None or e < best[1]:
                best = (seg, e, ok)
        return best

    # --- search
    def param_kinds(self):
        out = []
        for a in (0, 1, 2):
            for p in (0, 1, 2):
                if self.ok_prim(f"a{a}") and self.ok_prim(f"p{p}"):
                    out.append(("polar", a, p))
        if self.ok_prim("gauss"):
            out.append(("gauss",))
        if self.ok_prim("cos"):
            out.append(("cos",))
        return out

    def fit_param(self, kind, n0, ln):
        if kind[0] == "polar":
            r = self.fit_polar(n0, ln, kind[1], kind[2])
        elif kind[0] == "gauss":
            r = self.fit_gauss(n0, ln)
        else:
            r = self.fit_cos(n0, ln)
        return None if r is None else r[0]

    def try_param(self, kind, n0, ln):
        s = self.fit_param(kind, n0, ln)
        return s if (s is not None and self.check(s)[0]) else None

    def extend(self, seg, n_eval):
        """The longest valid prefix (whole clocks, or to the pulse end) of seg's parameters
        played over n_eval samples."""
        if seg.kind == "shape":                      # the walk must stay inside the table
            P0, st = seg.prm["P0"], seg.prm["step"]
            nmax = ((NT << FB) - 1 - P0) // st + 1 if st > 0 else P0 // (-st) + 1
            n_eval = min(n_eval, nmax)
            if n_eval < L:
                return None
        s = Seg(seg.kind, seg.n0, n_eval, seg.prm)
        err2 = np.abs(effective(s, self.rnd) - self.Z[seg.n0:seg.n0 + n_eval]) ** 2
        bad = err2 > self.tol ** 2
        if self.tol_e is not None:
            k = np.arange(1, n_eval + 1)
            bad |= np.cumsum(err2) > self.tol_e * k / self.Ntot
        nb = int(np.argmax(bad)) if bad.any() else n_eval
        if nb == n_eval and seg.n0 + n_eval == self.N:
            ln = n_eval
        else:
            ln = (nb // L) * L
        if ln < L:
            return None
        return Seg(seg.kind, seg.n0, ln, seg.prm)

    def longest(self, kind, n0):
        """Fit on windows of 1, 2, 4, ... clocks; each fit is played forward as far as it stays
        within tolerance; the longest wins. Stops after 4 windows in a row that fail."""
        rem = self.N - n0
        best, fails, c = None, 0, 1
        while True:
            W = min(c * L, rem)
            f = self.fit_param(kind, n0, W)
            s = None if f is None else self.extend(f, min(4 * W, rem))
            if s is not None and (best is None or s.n > best.n):
                best = s
            fails = fails + 1 if (s is None or s.n < W) else 0
            if W == rem or fails >= 4:
                return best
            c *= 2

    def best_param(self, n0):
        best = None
        for k in self.param_kinds():
            s = self.longest(k, n0)
            if s is not None and (best is None or s.n > best.n):
                best = s
        return best

    def mem_kinds(self):
        out = []
        for R in RATES:
            if not self.ok_prim(f"R{R}"):
                continue
            for kind in (("linear", "cubic", "quintic", "catmull") if R > 1 else ("none",)):
                if R > 1 and not self.ok_prim(kind):
                    continue
                for p in (0, 1, 2):
                    if p and not self.ok_prim(f"demod{p}"):
                        continue
                    out.append((R, kind, p))
        return out

    def longest_mem(self, n0, ln, R, kind, pdeg):
        """Longest valid prefix of [n0, n0 + ln) stored at FS/R (whole clocks, or to ln)."""
        def t(c):
            r = self.fit_mem(n0, min(c * L, ln), R, kind, pdeg)
            return r[0] if r is not None and r[2] else None
        cmax = -(-ln // L)
        c, best = 1, None
        while True:
            s = t(c)
            if s is None:
                break
            best, lo = s, c
            if c == cmax:
                return best
            c = min(2 * c, cmax)
        if best is None:
            return None
        hi = c
        while hi - lo > 1:
            mid = (lo + hi) // 2
            s = t(mid)
            if s is None:
                hi = mid
            else:
                lo, best = mid, s
        return best

    def run(self, lam=16, chunk=16384, probe=4):
        """Greedy: at each point take the segment with the most samples per cost, cost =
        memory words + lam (lam: what one more pulse-table entry is worth, in words)."""
        segs, p = [], 0
        score = lambda s: s.n / (s.words + lam)
        while p < self.N:
            par = self.best_param(p)
            if par is not None and par.n == self.N - p:
                segs.append(par)
                break
            ln = min(max(chunk, par.n if par else 0), self.N - p)
            c = [par] if par is not None else []
            for R, kind, pd in self.mem_kinds():
                if R > 1:
                    s = self.longest_mem(p, ln, R, kind, pd)
                    if s is not None:
                        c.append(s)
            # any memory segment ends where a parametric one could start; an R = 1 segment
            # also ends where a slower stored rate could
            short = max([s.n for s in c if s.kind == "mem"], default=0)
            n1, npar = ln, None
            if not c or max(map(score, c)) < 512 / lam:
                q = p + probe * L
                if short >= 16 * L:                  # nothing longer is on offer
                    n1 = short
                lim = p + n1
                while q < lim:
                    if self._probe(q):
                        npar = q - p
                        break
                    if short < 16 * L and n1 == ln and self.ok_prim("R1") and self._probe_mem(q):
                        n1 = q - p
                        lim = min(lim, p + max(short, n1))
                    q += probe * L
            if npar is not None:
                n1 = min(n1, npar)
                c = [self.fit_mem(p, npar, s.prm["R"], s.prm["interp"], s.prm["p"])
                     if s.kind == "mem" and s.n > npar else (s, 0, True) for s in c]
                c = [r[0] for r in c if r is not None and r[2]]
            if self.ok_prim("R1"):
                r = self.fit_mem(p, n1, 1, "none", 0)
                if r[2]:
                    c.append(r[0])
            if not c:
                raise CompileError(
                    f"no primitive meets {self.tol} LSB at {p / FS * 1e9:.1f} ns "
                    f"(allowed: {sorted(self.allow)})")
            best = max(c, key=score)
            if best.kind == "mem":
                best = self.cut(best, lam)
            segs.append(best)
            p += best.n
        return self.merge(segs)

    def cut(self, m, lam):
        """End memory segment m where a parametric segment starts that is worth more than m:
        a long stored segment must not swallow a plateau that costs nothing."""
        worth = lam * m.n / (m.words + lam)          # samples a table entry must cover
        step = max(4, m.n // L // 64) * L
        for q in range(m.n0 + step, m.n0 + m.n, step):
            if self.N - q < worth or not self._probe(q):
                continue
            if q not in self.par:
                self.par[q] = self.best_param(q)
            s = self.par[q]
            if s is not None and s.n > worth:
                p = m.prm
                r = self.fit_mem(m.n0, q - m.n0, p["R"], p["interp"], p["p"])
                if r is not None and r[2]:
                    return r[0]
        return m

    def _probe_mem(self, q):
        ln = min(8 * L, self.N - q)
        for R, kind, pd in self.mem_kinds():
            if R > 1 and pd == 0:
                r = self.fit_mem(q, ln, R, kind, 0)
                if r is not None and r[2]:
                    return True
        return False

    def _probe(self, q):
        if q not in self.seen:
            self.seen[q] = self._probe_param(q)
        return self.seen[q]

    def _probe_param(self, q):
        ln = min(16 * L, self.N - q)
        if ln < 16 * L:
            return False
        for k in self.param_kinds():
            if self.try_param(k, q, ln) is not None:
                return True
        return False

    def merge(self, segs):
        out = []
        for s in segs:
            if out and s.kind == "mem" and out[-1].kind == "mem" and not s.forced:
                t = out[-1]
                if (t.prm["R"], t.prm["interp"], t.prm["p"]) == (s.prm["R"], s.prm["interp"], s.prm["p"]):
                    r = self.fit_mem(t.n0, t.n + s.n, s.prm["R"], s.prm["interp"], s.prm["p"])
                    if r is not None and r[2] and r[0].words <= t.words + s.words:
                        out[-1] = r[0]
                        continue
            out.append(s)
        return out


# ------------------------------------------------------------------ verification at the DAC
def product(theta, I, Q, g):
    """nm.cand_rtl_output with SF more fraction bits on I, Q (identical when they are 0)."""
    c, s = nm.cand_rtl_carrier(theta)
    x = (c * I - s * Q + (1 << (16 + SF))) >> (17 + SF)
    return np.clip((x * g + 16384) >> 15, -32768, 32767)


def dac_samples(segs, N, pinc_c, phase_c, i0=0, rnd=False):
    """DAC samples of the compiled pulse with gen_model's arithmetic (vectorised)."""
    y = np.zeros(N, np.int64)
    for s in segs:
        I, Q, g, th = s.source(rnd)
        i = i0 + s.n0 + np.arange(s.n, dtype=np.int64)
        thc = (pinc_c * i + phase_c) & M32
        y[s.n0:s.n0 + s.n] = product((thc + th) & M32, I, Q, g)
    return y


def reference_samples(Z, pinc_c, phase_c, i0=0):
    """Today's representation: the array stored sample by sample (R = 1), gain 32767."""
    S = np.round(Z * 32768 / 32767)
    I = np.clip(S.real, -32767, 32767).astype(np.int64)
    Q = np.clip(S.imag, -32767, 32767).astype(np.int64)
    i = i0 + np.arange(len(Z), dtype=np.int64)
    return nm.cand_rtl_output((pinc_c * i + phase_c) & M32, I, Q, np.full(len(Z), 32767))


def gen_model_window(seg, pinc_c, phase_c, i0, nwin=256, rnd=False):
    """The segment's first nwin samples through gen_model.pulse_samples itself. Constant and
    ramp segments run as outsel 1 with RAMPS (GORD 2 when quadratic); memory and shape
    segments run as outsel 0 from an R = 1 memory holding the source stage's output, which
    checks the product and phase path that the proposed source stages feed."""
    nw = min(nwin, seg.n)
    I, Q, g, th = seg.source(rnd)
    p = seg.prm
    dp = _signed32(p.get("dpinc", 0))
    I, Q = I >> SF, Q >> SF                          # gen_model's memory is 16 bits
    pd = dict(pinc=(pinc_c + dp) & M32,
              phase=(phase_c + p.get("phi", 0) - dp * (i0 + seg.n0)) & M32,
              frate=p.get("frate", 0), dc=0, addr=0, outsel=0, gain=32767, grate=0, gacc=0)
    if seg.kind == "polar":
        pd.update(outsel=1, gain=p["g"], grate=p.get("grate", 0), gacc=p.get("gacc", 0))
        cfg = {"RAMPS": 1, "GORD": 2 if p["a"] == 2 else 1}
        env = np.zeros((1, L, 2), np.int64)
        NE = 0
    else:
        nwd = -(-nw // L)
        NE = int(np.ceil(np.log2(max(nwd, 1)))) if nwd > 1 else 0
        env = np.zeros((1 << NE, L, 2), np.int64)
        flatI = env[:, :, 0].reshape(-1)
        flatQ = env[:, :, 1].reshape(-1)
        flatI[:nw] = I[:nw]
        flatQ[:nw] = Q[:nw]
        env[:, :, 0] = flatI.reshape(-1, L)
        env[:, :, 1] = flatQ.reshape(-1, L)
        pd["gain"] = int(g[0])
        cfg = {"RAMPS": 1, "GORD": 1}
    got = np.array(gm.pulse_samples(pd, i0 + seg.n0, np.arange(nw), env, NE, cfg), np.int64)
    i = i0 + seg.n0 + np.arange(nw, dtype=np.int64)
    ours = product((pinc_c * i + phase_c + th[:nw]) & M32, I[:nw] << SF, Q[:nw] << SF, g[:nw])
    return np.array_equal(got, ours)


# ------------------------------------------------------------------ report and entry point
@dataclass
class Report:
    segments: list
    words: int
    words_r1: int
    max_err: float
    rms_db: float
    dac_max: int
    model_ok: bool
    duration_ns: float

    @property
    def compression(self):
        return float("inf") if self.words == 0 else self.words_r1 / self.words

    def summary(self):
        kinds = {}
        for s in self.segments:
            kinds[s.label()] = kinds.get(s.label(), 0) + 1
        k = ", ".join(f"{v}x {n}" for n, v in sorted(kinds.items(), key=lambda t: -t[1]))
        comp = "inf" if self.words == 0 else f"{self.compression:.1f}"
        return (f"{self.duration_ns / 1e3:7.2f} us  {len(self.segments):4d} seg  "
                f"{self.words:5d} words (R=1: {self.words_r1:5d}, x{comp:>5s})  "
                f"max {self.max_err:4.2f} LSB  rms {self.rms_db:6.1f} dB  "
                f"DAC max {self.dac_max} LSB  model {'ok' if self.model_ok else 'FAIL'}  [{k}]")

    def table(self):
        rows = []
        for s in self.segments:
            rows.append(f"  {s.n0 / FS * 1e9:9.2f} ns  {s.n / FS * 1e9:9.2f} ns  "
                        f"{s.words:5d} w  {s.label()}{'  (forced)' if s.forced else ''}")
        return "\n".join(rows)


def resample(z, fs_in):
    """Band-limited (FFT) resampling of z from fs_in to the DAC rate."""
    z = np.asarray(z, complex)
    n_out = int(round(len(z) * FS / fs_in))
    Zf = np.fft.fft(z)
    out = np.zeros(n_out, complex)
    h = min(len(z), n_out) // 2
    out[:h] = Zf[:h]
    out[-h:] = Zf[-h:]
    return np.fft.ifft(out) * n_out / len(z)


def compile_envelope(idata, qdata=None, fs=None, scale=None, tol_lsb=None, tol_rms_db=None,
                     max_words=4096, max_segments=256, allow=None, force=(), strict=True,
                     ramp_round=False, verify=True, pinc_c=0x2B3C1D07, phase_c=0x12345678,
                     i0=0):
    """Compile a point-by-point envelope into hardware segments.

    idata, qdata: as add_envelope (integers up to 32766), or idata complex in units of full
      scale with scale=1. fs: sample rate of the arrays (default the DAC rate).
    tol_lsb: max |error| in 16-bit LSB of full scale (default 1; 1.5 for integer arrays). tol_rms_db: optional energy criterion.
    allow: restrict primitives, names: a0 a1 a2 (gain order), p0 p1 p2 (phase order),
      R1 R4 R8 R16, linear cubic, demod1 demod2, gauss cos.
    force: [(t0_ns, t1_ns, spec)], spec a dict: {"kind": "mem", "R": 4, "interp": "linear"},
      {"kind": "polar", "a": 1, "p": 0}, {"kind": "gauss"}, {"kind": "cos"}. Times are
      rounded to G clocks. A forced segment out of tolerance raises CompileError unless
      strict=False, in which case it is flagged in the report.
    Returns a Report; raises CompileError when the tolerance cannot be met in max_words
    words and max_segments segments, with the reason."""
    if qdata is None and np.iscomplexobj(idata):
        z = np.asarray(idata, complex)
    else:
        z = np.asarray(idata, float) + 1j * (0 if qdata is None else np.asarray(qdata, float))
    if scale is None:
        scale = 1.0 if np.max(np.abs(z)) <= 1.0 else 32767.0
    if tol_lsb is None:          # an integer array is itself up to half an LSB off per axis
        tol_lsb = 1.5 if np.issubdtype(np.asarray(idata).dtype, np.integer) else 1.0
    z = z / scale
    if fs is not None and abs(fs - FS) > 1:
        z = resample(z, fs)
    if np.max(np.abs(z)) > 1.0 + 1e-9:
        raise CompileError(f"envelope exceeds full scale (max |z| = {np.max(np.abs(z)):.4f})")
    N = -(-len(z) // L) * L
    Z = np.zeros(N, complex)
    Z[:len(z)] = z * FSC
    C = Compiler(Z, tol_lsb, tol_rms_db, allow, ramp_round)

    # forced ranges first, the compiler fills the gaps
    fr = []
    for t0, t1, spec in force:
        a = int(round(t0 * 1e-9 * FS / L)) * L
        b = min(int(round(t1 * 1e-9 * FS / L)) * L, N)
        if b <= a:
            continue
        k = spec["kind"]
        if k == "mem":
            r = C.fit_mem(a, b - a, spec.get("R", 1), spec.get("interp", "linear"), spec.get("p", 0))
        elif k == "polar":
            r = C.fit_polar(a, b - a, spec.get("a", 0), spec.get("p", 0))
        elif k == "gauss":
            r = C.fit_gauss(a, b - a)
        else:
            r = C.fit_cos(a, b - a)
        if r is None:
            raise CompileError(f"forced {spec} over {t0}-{t1} ns: cannot be fitted")
        seg, e, ok = r
        seg.forced = True
        if not ok and strict:
            raise CompileError(f"forced {spec} over {t0}-{t1} ns: max error {e:.2f} LSB "
                               f"exceeds tolerance {tol_lsb} LSB (strict=False to accept)")
        fr.append(seg)
    fr.sort(key=lambda s: s.n0)
    # the trade between memory and table entries is retried if one of the two runs out
    first = None
    for lam in (16, 64, 256, 4):
        segs, p = [], 0
        for f in fr + [None]:
            end = N if f is None else f.n0
            if end > p:
                sub = Compiler(C.zpad(p, end), tol_lsb, tol_rms_db, C.allow, ramp_round)
                sub.E_tot, sub.tol_e, sub.N, sub.Ntot = C.E_tot, C.tol_e, end - p, C.N
                sub.Z = C.Z[p:end]
                for s in sub.run(lam):
                    s.n0 += p
                    segs.append(s)
            if f is not None:
                segs.append(f)
                p = f.n0 + f.n
        words = sum(s.words for s in segs)
        first = first or (segs, words)
        if words <= max_words and len(segs) <= max_segments:
            break
    else:
        segs, words = first
    # memory and segment budgets: never degrade silently
    if words > max_words or len(segs) > max_segments:
        worst = sorted([s for s in segs if s.words], key=lambda s: -s.words)[:3]
        where = "; ".join(f"{s.label()} {s.n0 / FS * 1e9:.0f}-{(s.n0 + s.n) / FS * 1e9:.0f} ns "
                          f"{s.words} words" for s in worst)
        raise CompileError(
            f"tolerance {tol_lsb} LSB needs {words} envelope words and {len(segs)} segments; "
            f"available {max_words} words, {max_segments} segments. Largest: {where}")

    # verification: envelope domain, DAC output, gen_model on a window of each segment
    E = np.zeros(N, complex)
    for s in segs:
        E[s.n0:s.n0 + s.n] = effective(s, ramp_round)
    err = E - Z
    emax = float(np.max(np.abs(err)))
    rms = 10 * np.log10(max(np.sum(np.abs(err) ** 2), 1e-30) / C.E_tot)
    bad = [s for s in segs if not s.forced and
           np.max(np.abs(err[s.n0:s.n0 + s.n])) > tol_lsb + 1e-9]
    if bad:
        raise CompileError(f"internal: segment {bad[0].label()} at {bad[0].n0} out of tolerance")
    dmax, model_ok = 0, True
    if verify:
        y = dac_samples(segs, N, pinc_c, phase_c, i0, ramp_round)
        yref = reference_samples(Z, pinc_c, phase_c, i0)
        dmax = int(np.max(np.abs(y - yref)))
        if not ramp_round:
            seen = {}
            for s in segs:
                if seen.get(s.label(), 0) >= 3:
                    continue
                seen[s.label()] = seen.get(s.label(), 0) + 1
                model_ok &= gen_model_window(s, pinc_c, phase_c, i0)
    return Report(segs, words, -(-N // WORD), emax, rms, dmax, model_ok, N / FS * 1e9)


# ------------------------------------------------------------------ realistic pulses
def t_axis(T):
    return np.arange(int(round(T * FS))) / FS


def flat_top(T, edge_sigma, amp=0.9, nsig=4):
    t = t_axis(T)
    te = nsig * edge_sigma
    a = np.ones_like(t)
    r = t < te
    a[r] = np.exp(-((t[r] - te) ** 2) / (2 * edge_sigma ** 2))
    f = t > T - te
    a[f] = np.exp(-((t[f] - (T - te)) ** 2) / (2 * edge_sigma ** 2))
    return amp * a + 0j


def drag(sigma, beta, amp=0.9, nsig=4):
    t = t_axis(2 * nsig * sigma)
    tc = nsig * sigma
    gss = np.exp(-((t - tc) ** 2) / (2 * sigma ** 2))
    return amp * (gss - 1j * beta * (t - tc) / sigma ** 2 * gss)


def hs_sweep(T, df, amp=0.9, k=10.0):
    """Adiabatic (hyperbolic secant) sweep: amplitude sech, detuning df tanh, k = beta T."""
    t = t_axis(T) - T / 2
    b = k / T
    ph = TWOPI * df / b * np.log(np.cosh(b * t))
    return amp * (1 / np.cosh(b * t)) * np.exp(1j * ph)


def smooth_random(T, bw, seed=0, amp=0.9, ramp=20e-9):
    """Band-limited random complex pulse (optimal-control-like): white noise through a Gaussian
    low-pass of -3 dB bandwidth bw, with cosine ramps at both ends."""
    rng = np.random.default_rng(seed)
    t = t_axis(T)
    x = rng.standard_normal(len(t)) + 1j * rng.standard_normal(len(t))
    f = np.fft.fftfreq(len(t), 1 / FS)
    X = np.fft.fft(x) * np.exp(-np.log(2) / 2 * (f / bw) ** 2)
    x = np.fft.ifft(X)
    w = np.ones(len(t))
    nr = int(ramp * FS)
    w[:nr] = (1 - np.cos(np.pi * np.arange(nr) / nr)) / 2
    w[-nr:] = w[:nr][::-1]
    x = x * w
    return amp * x / np.max(np.abs(x))


def cos_flat(T, edge, amp=0.9):
    t = t_axis(T)
    a = np.ones_like(t)
    r = t < edge
    a[r] = (1 - np.cos(np.pi * t[r] / edge)) / 2
    f = t > T - edge
    a[f] = (1 - np.cos(np.pi * (T - t[f]) / edge)) / 2
    return amp * a + 0j


def chirp_in_envelope(T, span, edge=20e-9, amp=0.9):
    t = t_axis(T)
    return cos_flat(T, edge, amp) * np.exp(1j * np.pi * span / T * (t - T / 2) ** 2)


def white(T, seed=1, amp=0.9):
    rng = np.random.default_rng(seed)
    n = int(round(T * FS))
    x = rng.uniform(-1, 1, n) + 1j * rng.uniform(-1, 1, n)
    return amp * x / np.max(np.abs(x))


def cases():
    return [
        ("readout 20 us, Gaussian edges s=10 ns", flat_top(20e-6, 10e-9)),
        ("adiabatic HS sweep 10 us, +-20 MHz tanh", hs_sweep(10e-6, 20e6)),
        ("chirp 5 us: envelope only (chirp by frate)", cos_flat(5e-6, 20e-9)),
        ("chirp 5 us, 100 MHz span inside the array", chirp_in_envelope(5e-6, 100e6)),
        ("DRAG s=4 ns", drag(4e-9, 0.5e-9)),
        ("DRAG s=10 ns", drag(10e-9, 0.5e-9)),
        ("DRAG s=20 ns", drag(20e-9, 0.5e-9)),
        ("optimal control 20 MHz, 10 us", smooth_random(10e-6, 20e6, 1)),
        ("optimal control 50 MHz, 5 us", smooth_random(5e-6, 50e6, 2)),
        ("optimal control 100 MHz, 2 us", smooth_random(2e-6, 100e6, 3)),
        ("optimal control 200 MHz, 2 us", smooth_random(2e-6, 200e6, 4)),
        ("white noise 1 us (worst case)", white(1e-6)),
    ]


def run_cases(tols=(1.0, 2.0)):
    for tol in tols:
        print(f"\n=== tolerance {tol} LSB16 (max |error| against the array) ===")
        for name, z in cases():
            try:
                r = compile_envelope(z, tol_lsb=tol, max_words=1 << 20, max_segments=1 << 20)
                print(f"{name:45s} {r.summary()}")
            except CompileError as e:
                print(f"{name:45s} FAILS: {e}")


MIX = [  # one tone's pulse library in a typical program: (name, envelope)
    ("DRAG s=4 ns", lambda: drag(4e-9, 0.5e-9)),
    ("DRAG s=10 ns", lambda: drag(10e-9, 0.5e-9)),
    ("readout 20 us", lambda: flat_top(20e-6, 10e-9)),
    ("adiabatic 10 us", lambda: hs_sweep(10e-6, 20e6)),
    ("chirp 5 us envelope", lambda: cos_flat(5e-6, 20e-9)),
    ("OC 50 MHz 5 us", lambda: smooth_random(5e-6, 50e6, 2)),
    ("OC 100 MHz 2 us", lambda: smooth_random(2e-6, 100e6, 3)),
]

ABLATIONS = [
    ("default set", DEFAULT, False),
    ("+ quintic (6 taps)", DEFAULT | {"quintic"}, False),
    ("+ ramps round (proposed RTL)", DEFAULT, True),
    ("- quadratic gain", DEFAULT - {"a2"}, False),
    ("- all gain ramps", DEFAULT - {"a1", "a2"}, False),
    ("- frequency ramp", DEFAULT - {"p2", "demod2"}, False),
    ("- unit shapes", DEFAULT - {"gauss", "cos"}, False),
    ("- cubic (linear only)", DEFAULT - {"cubic"}, False),
    ("cubic as Catmull-Rom, raw samples", (DEFAULT - {"cubic"}) | {"catmull"}, False),
    ("- R=16", DEFAULT - {"R16"}, False),
    ("- R=16, R=8", DEFAULT - {"R16", "R8"}, False),
    ("- R=2", DEFAULT - {"R2"}, False),
    ("const + cubic memory only", {"a0", "p0", "R1", "R2", "R4", "R8", "R16", "cubic"}, False),
    ("built today: const, ramps, R=1", {"a0", "a1", "a2", "p0", "p1", "p2", "R1"}, False),
    ("stock style: const + R=1", {"a0", "p0", "R1"}, False),
]


def run_mix(tol=1.0):
    zs = [(n, f()) for n, f in MIX]
    dur = sum(len(z) for _, z in zs) / FS
    print(f"\n=== typical mix per tone, tolerance {tol} LSB: "
          f"{', '.join(n for n, _ in zs)} ({dur * 1e6:.1f} us of waveform) ===")
    for name, allow, rnd in ABLATIONS:
        words = segs = 0
        fail = None
        for n, z in zs:
            try:
                al = None if allow is None else allow
                r = compile_envelope(z, tol_lsb=tol, allow=al, ramp_round=rnd,
                                     max_words=1 << 20, max_segments=1 << 20, verify=False)
                words += r.words
                segs += len(r.segments)
            except CompileError as e:
                fail = f"{n}: {e}"
                break
        if fail:
            print(f"{name:38s} FAILS ({fail})")
            continue
        eff = dur * 1e6 * 4096 / words if words else float("inf")
        print(f"{name:38s} {words:6d} words ({100 * words / 4096:6.1f}% of 4096)  {segs:4d} segments"
              f"  effective {eff:8.1f} us per 4096-word tone")


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "cases"
    if what in ("cases", "all"):
        run_cases()
    if what in ("mix", "all"):
        run_mix(1.0)
        run_mix(2.0)
