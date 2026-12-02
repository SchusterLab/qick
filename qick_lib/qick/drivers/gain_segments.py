"""Compiler side of the candidate-B generator's gain ramps (cand_gen_core.sv with RAMPS).

A parametric envelope is a chain of pulse starts, one per segment, each playing outsel 1
(carrier only) or a stored envelope with a gain that is a polynomial in the sample index:

    GORD 1:  gain(n) = sat16(floor((g 2^16 + grate n) / 2^16))
    GORD 2:  gain(n) = sat16(v >> 32),  v = (g 2^32 + grate 2^16 n + d2 tri(n)) mod 2^56 (signed),
             tri(n) = n (n - 1) / 2,  d2 = gm 2^ge  (gacc field = {ge[4:0], gm[22:0] signed})

This module turns a polynomial segment into those integers so that the segment ends exactly
on its target (the next segment's first sample), plays chains bit-exactly as the hardware
does (forward differences: v += D1, D1 += d2), packs pulse-table words, and builds chains for
Gaussian, cosine and flat-top-edge envelopes within a segment budget, reporting the error.

Exact landing (both orders): with d2 fixed (rounded first), grate = ceil((g1 2^F - g0 2^F
- d2 tri(N)) / (N 2^(F-16))). Then v(N) lies in [g1 2^F, g1 2^F + 2^(F-16) N), so the
gain at sample N is g1 for every segment length N <= 2^16 (F = 16 for order 1, 32 for 2).

Reference: slab/notes/qick2-generator.md section 11 (lab fork).
"""
from fractions import Fraction
import math

import numpy as np

F2 = 32                  # fractional bits of the order-2 accumulator
GA2 = 56                 # its width (wraps)
MAX_N = 1 << 16          # longest segment with exact landing
GM_BITS, GE_BITS = 23, 5


def _ceil_div(a, b):
    return -((-a) // b)


def _sat16(v):
    return max(-32768, min(32767, int(v)))


def _round_half_away(x):
    x = Fraction(x)
    r = math.floor(abs(x) + Fraction(1, 2))
    return r if x >= 0 else -r


def tri(n):
    return n * (n - 1) // 2


# ------------------------------------------------------------------ fields
def encode_gacc(d2):
    """d2 (units of 2^-32 gain LSB per sample^2; int, float or Fraction) -> (field, d2q).
    The smallest exponent whose rounded mantissa fits 23 signed bits; d2q is the value
    the hardware will use (gm 2^ge)."""
    d2 = Fraction(d2)
    if d2 == 0:
        return 0, 0
    lim = (1 << (GM_BITS - 1)) - 1
    for e in range(1 << GE_BITS):
        m = _round_half_away(d2 / (1 << e))
        if abs(m) <= lim:
            return (e << GM_BITS) | (m & ((1 << GM_BITS) - 1)), m << e
    raise ValueError(f"d2 = {float(d2):.3g} out of range")


def decode_gacc(field):
    m = field & ((1 << GM_BITS) - 1)
    m -= (m >> (GM_BITS - 1)) << GM_BITS
    return m << ((field >> GM_BITS) & ((1 << GE_BITS) - 1))


def landing_grate(g0, g1, n, d2q=0, order=2):
    """grate (32-bit signed, 2^-16 LSB per sample) that lands on g1 at sample n."""
    if not 1 <= n <= MAX_N:
        raise ValueError(f"segment length {n} outside 1..{MAX_N}")
    if order == 1:
        if d2q:
            raise ValueError("order 1 has no curvature")
        gr = _ceil_div((g1 - g0) << 16, n)
    else:
        gr = _ceil_div(((g1 - g0) << F2) - d2q * tri(n), n << (F2 - 16))
    if not -(1 << 31) <= gr < (1 << 31):
        raise ValueError(f"grate {gr} does not fit 32 bits (slope too steep)")
    return gr


def segment(g0, g1, n, d2=0, order=2):
    """One segment from gain g0 at sample 0 to exactly g1 at sample n (the next segment's
    first sample), with second difference d2 (2^-32 LSB per sample^2) for order 2."""
    field, d2q = encode_gacc(d2) if order == 2 else (0, 0)
    return dict(gain=int(g0), grate=landing_grate(int(g0), int(g1), n, d2q, order),
                gacc=field, dur=int(n))


def poly_segment(a, n, order=2):
    """Segment for y(s) = a[0] + a[1] s + a[2] s^2 (gain LSB, s = sample / n in [0, 1]).
    Knot values are rounded; the second difference of y(k / n) is 2 a[2] / n^2."""
    a = [Fraction(x) for x in a] + [Fraction(0)] * (3 - len(a))
    g0, g1 = _round_half_away(a[0]), _round_half_away(a[0] + a[1] + a[2])
    d2 = 2 * a[2] / (n * n) * (1 << F2) if order == 2 else 0
    return segment(g0, g1, n, d2, order)


# ------------------------------------------------------------------ playback (bit-exact)
def play(entries, order=2):
    """Gain sequence of a chain of entries (each plays dur samples), as the hardware computes
    it: forward differences, no multiplications."""
    out = []
    for e in entries:
        if order == 1:
            v, d1 = e["gain"] << 16, e["grate"]
            for _ in range(e["dur"]):
                out.append(_sat16(v >> 16))
                v += d1
        else:
            v, d1, d2 = e["gain"] << F2, e["grate"] << (F2 - 16), decode_gacc(e.get("gacc", 0))
            m = (1 << GA2) - 1
            for _ in range(e["dur"]):
                w = v & m
                w -= (w >> (GA2 - 1)) << GA2
                out.append(_sat16(w >> F2))
                v += d1
                d1 += d2
    return np.array(out, dtype=np.int64)


# ------------------------------------------------------------------ pulse-table word
def table_word(e, pinc=0, phase=0, addr=0, dc=0, outsel=1, hold=0, toframe=0, frate=0):
    """256-bit pulse-table word of cand_gen.sv:
    [31:0] pinc [63:32] phase [79:64] gain [95:80] envelope word [116:96] dur [143:128] dc
    [145:144] outsel [146] hold [147] toFrame [195:148] frate [227:196] grate
    [250:228] gacc mantissa [255:251] gacc exponent; [127:117] free."""
    u = lambda x, b: int(x) & ((1 << b) - 1)
    return (u(pinc, 32) | u(phase, 32) << 32 | u(e["gain"], 16) << 64 | u(addr, 16) << 80 |
            u(e["dur"], 21) << 96 | u(dc, 16) << 128 | u(outsel, 2) << 144 | u(hold, 1) << 146 |
            u(toframe, 1) << 147 | u(frate, 48) << 148 | u(e["grate"], 32) << 196 |
            u(e.get("gacc", 0), 28) << 228)


# ------------------------------------------------------------------ envelopes
def _shape(name, nsig=4.0):
    if callable(name):
        return name
    if name == "gauss":
        s = 1.0 / nsig
        base = math.exp(-0.5 * (0.5 / s) ** 2)
        return lambda u: (np.exp(-0.5 * ((u - 0.5) / s) ** 2) - base) / (1 - base)
    if name == "cosine":
        return lambda u: 0.5 * (1 - np.cos(2 * np.pi * u))
    if name == "edge":
        return lambda u: 0.5 * (1 - np.cos(np.pi * u))
    raise ValueError(name)


def _knots(f, nsamp, nseg, order, place, min_len):
    if place == "uniform" or nseg == 1:
        u = np.linspace(0, 1, nseg + 1)
    else:
        uu = np.linspace(0, 1, 4001)
        y = f(uu)
        for _ in range(order + 1):
            y = np.gradient(y, uu)
        d = np.abs(y) ** (1.0 / (order + 1))
        d += 0.05 * d.max() + 1e-300
        c = np.concatenate([[0], np.cumsum((d[1:] + d[:-1]) / 2)])
        u = np.interp(np.linspace(0, 1, nseg + 1), c / c[-1], uu)
    t = np.round(u * nsamp).astype(int)
    t[0], t[-1] = 0, nsamp
    if nseg * min_len > nsamp:
        return None
    for i in range(1, len(t) - 1):             # at least min_len samples per segment:
        t[i] = max(t[i], t[i - 1] + min_len)   # push forward, then back from the end
    for i in range(len(t) - 2, 0, -1):
        t[i] = min(t[i], t[i + 1] - min_len)
    return t


def error_report(z, ideal):
    """Max error (16-bit and 14-bit LSB) and the peak of the error spectrum relative to the
    envelope's spectral peak (dBc)."""
    e = z - ideal
    nfft = 1 << max(16, int(math.ceil(math.log2(len(z) * 8))))
    E = np.abs(np.fft.rfft(e, nfft)).max()
    I = np.abs(np.fft.rfft(ideal, nfft)).max()
    mx = float(np.abs(e).max())
    return dict(max_err_lsb16=mx, max_err_lsb14=mx / 4,
                err_peak_dbc=float(20 * np.log10(E / I + 1e-30)))


def envelope_chain(shape, nsamp, nseg=None, max_err_lsb14=None, order=2, amp=32767,
                   place="uniform", min_len=16, nsig=4.0, end_entry=True):
    """Chain of gain segments approximating amp * f(n / nsamp), n = 0..nsamp.

    shape: "gauss" (nsig sigma wide, offset to 0 at the ends), "cosine" (Hann),
    "edge" (raised-cosine rise 0 -> 1, for flat-top edges) or a function on [0, 1].
    nseg: the segment budget. With max_err_lsb14, the fewest segments up to nseg (or up
    to nsamp / min_len) meeting that error are used. min_len 16 keeps one start per clock.
    Order 2 segments are the parabolas through both knots and the midpoint.
    Returns (entries, report). The entries play nsamp samples; with end_entry a last
    1-sample entry holds the end value (sample nsamp)."""
    f = _shape(shape, nsig)
    budget = nseg if nseg is not None else max(1, nsamp // min_len)
    n = np.arange(nsamp + 1)
    ideal = amp * f(n / nsamp)
    tries = range(1, budget + 1) if max_err_lsb14 is not None else [budget]
    best = None
    for k in tries:
        t = _knots(f, nsamp, k, order, place, min_len)
        if t is None:
            break
        ents = []
        for a, b in zip(t[:-1], t[1:]):
            N = int(b - a)
            ya, yb = amp * f(a / nsamp), amp * f(b / nsamp)
            if order == 2:
                ym = amp * f((a + b) / 2 / nsamp)
                ents.append(poly_segment([ya, -3 * ya + 4 * ym - yb, 2 * ya - 4 * ym + 2 * yb], N, 2))
            else:
                ents.append(poly_segment([ya, yb - ya], N, 1))
        gend = _round_half_away(Fraction(float(ideal[-1])))
        full = ents + [dict(gain=int(gend), grate=0, gacc=0, dur=1)]
        z = play(full, order)
        rep = error_report(z.astype(float), ideal)
        rep.update(segments=len(ents), entries=len(full) if end_entry else len(ents),
                   knots=[int(x) for x in t], order=order)
        best = (full if end_entry else ents, rep)
        if max_err_lsb14 is not None and rep["max_err_lsb14"] <= max_err_lsb14:
            break
    if best is None:
        raise ValueError("no chain fits: nsamp too short for min_len")
    return best
