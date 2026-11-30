"""Segment order 1 / 2 / 3 for parametric envelopes (section 11.6 of qick2-generator.md).

Order p: per segment the gain is a polynomial of degree p in the sample index n, played by
forward differences (additions only): v += d1; d1 += d2; d2 += d3 (p = 3), all integers in
units of 2^-F of a 16-bit gain LSB. The compiler's rule for exact landing generalises the
linear one: round d2, d3 to integers, then
    d1 = ceil((g1 2^F - v0 - sum_{m>=2} d_m C(N, m)) / N)
so v(N) lies in [g1 2^F, g1 2^F + N) and floor(v(N) / 2^F) = g1 for N <= 2^F.

    python param_order.py         prints the tables quoted in the note

Interpolants: order 1 linear through the knots; order 2 the parabola through both knots and
the midpoint (C0); order 3 cubic Hermite with the shape's derivatives at the knots (C1).
Knots uniform, or placed with density |f^(p+1)|^(1/(p+1)) ('opt').
"""
import numpy as np
from math import comb, factorial

FS = 9.58464e9
A = 32767
LSB14 = 4.0 / A                     # one 14-bit LSB (4 LSB16) in full scale
NFFT = 1 << 18


def gauss(nsig=4):
    s = 1.0 / nsig; base = np.exp(-0.5 * (0.5 / s) ** 2)
    f = lambda u: (np.exp(-0.5 * ((u - 0.5) / s) ** 2) - base) / (1 - base)
    df = lambda u: -(u - 0.5) / s ** 2 * np.exp(-0.5 * ((u - 0.5) / s) ** 2) / (1 - base)
    return f, df


def cosine_edge():
    return (lambda u: 0.5 * (1 - np.cos(np.pi * u)), lambda u: 0.5 * np.pi * np.sin(np.pi * u))


def knots(f, ns, nseg, order, place):
    if place == "uniform" or nseg == 1:
        u = np.linspace(0, 1, nseg + 1)
    else:
        uu = np.linspace(0, 1, 8001); y = f(uu)
        for _ in range(order + 1):
            y = np.gradient(y, uu)
        d = np.abs(y) ** (1.0 / (order + 1)); d += 0.02 * d.max()
        c = np.concatenate([[0], np.cumsum((d[1:] + d[:-1]) / 2)]); c /= c[-1]
        u = np.interp(np.linspace(0, 1, nseg + 1), c, uu)
    t = np.unique(np.round(u * ns).astype(int))
    return t


def interp(f, df, ns, t, order, deriv=False):
    """Float interpolant on samples 0..ns (and, with deriv, its derivative per sample: the
    order p-1 polynomial a DRAG quadrature accumulator would play)."""
    n = np.arange(ns + 1); out = np.zeros(ns + 1); dout = np.zeros(ns + 1)
    for a, b in zip(t[:-1], t[1:]):
        x = n[a:b + 1] - a; h = b - a
        ya, yb = A * f(a / ns), A * f(b / ns)
        if order == 1:
            out[a:b + 1] = ya + (yb - ya) * x / h; dout[a:b + 1] = (yb - ya) / h
        elif order == 2:
            ym = A * f((a + b) / 2 / ns)
            cf = np.polyfit(np.array([0, h / 2, h]) / h, [ya, ym, yb], 2)
            out[a:b + 1] = np.polyval(cf, x / h); dout[a:b + 1] = np.polyval(np.polyder(cf), x / h) / h
        else:
            ma, mb = A * df(a / ns) * h / ns, A * df(b / ns) * h / ns   # dy/ds over the segment
            s = x / h
            out[a:b + 1] = ((2*s**3 - 3*s**2 + 1) * ya + (s**3 - 2*s**2 + s) * ma
                            + (-2*s**3 + 3*s**2) * yb + (s**3 - s**2) * mb)
            dout[a:b + 1] = ((6*s**2 - 6*s) * ya + (3*s**2 - 4*s + 1) * ma
                             + (-6*s**2 + 6*s) * yb + (3*s**2 - 2*s) * mb) / h
    return (out, dout) if deriv else out


def seg_poly(f, df, ns, a, b, order):
    """Ascending coefficients of the segment polynomial in s = (n - a) / (b - a)."""
    h = b - a; ya, yb = A * f(a / ns), A * f(b / ns)
    if order == 1:
        return [ya, yb - ya]
    if order == 2:
        ym = A * f((a + b) / 2 / ns)
        return [ya, -3 * ya + 4 * ym - yb, 2 * ya - 4 * ym + 2 * yb]
    ma, mb = A * df(a / ns) * h / ns, A * df(b / ns) * h / ns
    return [ya, ma, 3 * (yb - ya) - 2 * ma - mb, 2 * (ya - yb) + ma + mb]


STIR = {(1, 1): 1, (2, 1): 1, (2, 2): 1, (3, 1): 1, (3, 2): 3, (3, 3): 1}   # S(k, m)


def integer_play(f, df, ns, t, order, F):
    """The hardware: forward differences in integers (2^-F LSB), the compiler's rounding and
    the landing rule. Forward differences at n = 0 of sum b_k n^k are
    d_m = sum_k b_k m! S(k, m) (S: Stirling numbers of the second kind), b_k = a_k / h^k.
    Returns the integer gain sequence (floor) and whether every knot landed."""
    from fractions import Fraction
    flt = interp(f, df, ns, t, order)
    out = np.zeros(ns + 1, dtype=object); ok = True
    R = 1 << F
    for a, b in zip(t[:-1], t[1:]):
        N = int(b - a)
        ak = seg_poly(f, df, ns, a, b, order)
        g0, g1 = int(round(ak[0])), int(round(sum(ak)))
        bk = [Fraction(c) / Fraction(N) ** k for k, c in enumerate(ak)]
        d = [g0 * R] + [0] * order
        for m in range(2, order + 1):
            dm = sum(bk[k] * comb(m, 0) * factorial(m) * STIR[(k, m)]
                     for k in range(m, order + 1))
            d[m] = round(dm * R)
        rest = g1 * R - d[0] - sum(d[m] * comb(N, m) for m in range(2, order + 1))
        d[1] = -((-rest) // N)
        v = d[:]
        for n in range(N + 1):
            out[a + n] = v[0] >> F
            for m in range(order):
                v[m] += v[m + 1]
        ok &= (out[b] == g1)
    out[t[-1]] = int(round(flt[t[-1]]))
    return np.array(out, dtype=np.int64), ok


def metrics(z, ideal):
    e = z - ideal
    E = np.abs(np.fft.fft(e, NFFT)); I = np.abs(np.fft.fft(ideal, NFFT)).max()
    return np.abs(e).max() / A, 20 * np.log10(E.max() / I + 1e-30)


def min_n(make, targets, maxn=200):
    """Smallest N (uniform, opt) meeting each target; targets: list of (kind, value)."""
    res = {}
    for place in ("uniform", "opt"):
        for kind, val in targets:
            res[(place, kind, val)] = None
        for nseg in range(1, maxn + 1):
            err, lk = make(nseg, place)
            for kind, val in targets:
                if res[(place, kind, val)] is None and ((kind == "lsb" and err <= val * LSB14) or
                                                        (kind == "dbc" and lk <= val)):
                    res[(place, kind, val)] = nseg
            if all(v is not None for (pl, _, _), v in res.items() if pl == place):
                break
    return res


def fast_pulses():
    tg = [("lsb", 1), ("lsb", 4), ("dbc", -40), ("dbc", -60), ("dbc", -80)]
    print("Segments needed (uniform / optimised knots): max error <= 1 and <= 4 LSB14; error-spectrum peak <= -40/-60/-80 dBc")
    print("Feasible segments (one start per clock): 10 ns 6-7, 20 ns 13, 40 ns 25")
    for nm, (f, df) in (("Gaussian 4s", gauss()), ("cosine (Hann)", (lambda u: 0.5*(1-np.cos(2*np.pi*u)), lambda u: np.pi*np.sin(2*np.pi*u)))):
        for T in (10e-9, 20e-9, 40e-9):
            ns = int(round(T * FS)); ideal = A * f(np.arange(ns + 1) / ns)
            for order in (1, 2, 3):
                def make(nseg, place):
                    t = knots(f, ns, nseg, order, place)
                    return metrics(interp(f, df, ns, t, order), ideal)
                r = min_n(make, tg, maxn=min(ns, 120))
                row = "  ".join(f"{str(r[('uniform',k,v)]):>4s}/{str(r[('opt',k,v)]):<4s}" for k, v in tg)
                print(f"  {nm:13s} {T*1e9:3.0f} ns order {order}: {row}")
    # DRAG: complex, I = shape, Q = -beta dI/dn (the interpolant's own per-sample slope)
    print("DRAG Gaussian 4s, beta = 0.5 ns: I of order p, Q = -beta * (difference of I), order p-1")
    f, df = gauss()
    for T in (10e-9, 20e-9, 40e-9):
        ns = int(round(T * FS)); beta = 0.5e-9 * FS
        u = np.arange(ns + 1) / ns
        ideal = A * f(u) - 1j * beta * A * df(u) / ns
        for order in (1, 2, 3):
            def make(nseg, place):
                t = knots(f, ns, nseg, order, place)
                I, dI = interp(f, df, ns, t, order, deriv=True)
                return metrics(I - 1j * beta * dI, ideal)
            r = min_n(make, tg, maxn=min(ns, 120))
            row = "  ".join(f"{str(r[('uniform',k,v)]):>4s}/{str(r[('opt',k,v)]):<4s}" for k, v in tg)
            print(f"  DRAG          {T*1e9:3.0f} ns order {order}: {row}")
    # flat-top with raised-cosine edges, 10/40 ns edge, 100 ns plateau: per-edge segments
    print("Flat-top, raised-cosine edges, 100 ns plateau (segments per edge)")
    f, df = cosine_edge()
    for Te in (10e-9, 40e-9, 100e-9):
        ne = int(round(Te * FS)); npl = int(round(100e-9 * FS))
        full = lambda e: np.concatenate([e, np.full(npl, e[-1]), e[::-1]])
        ideal = full(A * f(np.arange(ne + 1) / ne))
        for order in (1, 2, 3):
            def make(nseg, place):
                t = knots(f, ne, nseg, order, place)
                return metrics(full(interp(f, df, ne, t, order)), ideal)
            r = min_n(make, tg, maxn=min(ne, 120))
            row = "  ".join(f"{str(r[('uniform',k,v)]):>4s}/{str(r[('opt',k,v)]):<4s}" for k, v in tg)
            print(f"  edge {Te*1e9:4.0f} ns    order {order}: {row}")


def slow_ramps():
    """Smooth 0 -> 1 ramps (raised cosine) of 1 us .. 1 ms: segments for max error <= 1 LSB14,
    with the segment length capped at 2^16 samples (landing rule, R = 2^16 for order 1)."""
    print("Slow raised-cosine ramp 0 -> full scale: segments for max error <= 1 LSB14 (and <= 0.25 LSB14)")
    f, df = cosine_edge()
    for T in (1e-6, 10e-6, 100e-6, 1e-3):
        ns = int(round(T * FS)); cap = -(-ns // (1 << 16))
        # the error of a degree-p interpolant on a smooth shape scales as h^(p+1): evaluate on a
        # decimated grid (the shape is smooth; the max error is that of the continuous one)
        M = 20000; u = np.linspace(0, 1, M + 1); ideal = A * f(u)
        line = []
        for order in (1, 2, 3):
            need = []
            for tol in (1.0, 0.25):
                nseg = 1
                while True:
                    tk = np.linspace(0, 1, nseg + 1)
                    # interpolant on the fine grid, as interp() with ns = M
                    tt = np.unique(np.round(tk * M).astype(int))
                    err = np.abs(interp(f, df, M, tt, order) - ideal).max() / A
                    if err <= tol * LSB14 or nseg > 4096:
                        break
                    nseg += 1 if nseg < 64 else nseg // 8
                need.append(max(nseg, cap))
            line.append(f"order {order}: {need[0]:5d} ({need[1]:5d})")
        print(f"  {T*1e6:7.0f} us ({ns:8d} samples, >= {cap:4d} segments by the 2^16 cap): " + "   ".join(line))


def integer_check():
    """Integer forward differences with the compiler's rounding: every knot lands, and the
    integer sequence stays within 1 LSB16 of the float interpolant; fractional bits used."""
    print("Integer play (forward differences, landing rule), F fractional bits:")
    f, df = gauss()
    for order, F in ((1, 16), (2, 32), (3, 46)):
        worst, allok, nk = 0.0, True, 0
        for ns, nseg in ((96, 6), (192, 12), (384, 24), (65536 * 4, 4), (65536 * 2, 3)):
            t = knots(f, ns, nseg, order, "uniform")
            z, ok = integer_play(f, df, ns, t, order, F)
            flt = interp(f, df, ns, t, order)
            worst = max(worst, np.abs(z - flt).max()); allok &= ok; nk += len(t)
        print(f"  order {order}, F = {F}: all {nk} knots land: {allok}; max |integer - float| = {worst:.2f} LSB16")


if __name__ == "__main__":
    integer_check()
    print()
    fast_pulses()
    print()
    slow_ramps()
