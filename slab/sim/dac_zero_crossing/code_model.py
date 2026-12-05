#!/usr/bin/env python3
"""Code-domain error model of the RF-DAC around mid-scale (B9 / F7, slab/notes/dac-zero-crossing.md).

    python3 code_model.py WORKDIR sim            run xsim: exact v6 and candidate-B sample sequences
    python3 code_model.py WORKDIR codes          which 14-bit codes each gain register produces
    python3 code_model.py WORKDIR fit DATA.json  fit the models to measured points (not in the repo)
    python3 code_model.py WORKDIR demo           fit synthetic data made by the model itself
    python3 code_model.py WORKDIR demo-bits      the per-bit model on a synthetic carry scan

1. `sim` plays const pulses (outsel dds, so the gain register is the amplitude in LSB16) through
   axis_signal_gen_v6 with the real DDS Compiler model, and through axis_sg_b_v1, at phases 0 and 180,
   gain registers 0..4096, at four DAC Nyquist-zone-2 frequencies near 6.8 GHz (digital frequency
   fs - f). It saves the 16-bit output words of every pulse.
2. The RF-DAC keeps 14 of the 16 bits. PG269 does not say whether it truncates or rounds, so both are
   modelled (`trunc` is the default).
3. The model is an analog value per sample, in LSB16:

       v[n] = 4 c[n] + rho e(c[n]) + d[n]

   - c[n] is the 14-bit code.
   - e is a static error table for codes near mid-scale (real, LSB16).
   - rho is one complex factor common to the whole table: the error current reaches the output with
     its own delay (rho = 1 is a purely static error). With a free table, rho and d trade off, so
     `fit` tries both families: (table or window) + crossing term, and table x rho.
   - d[n] is a dynamic term at every mid-scale crossing (c[n-1] < 0 <= c[n] rising, the reverse
     falling): +a on rising crossings and -a on falling ones (`anti`), or +a on both (`sym`).
4. The measured quantity is reproduced as measured: the complex fundamental of the phase-0 pulse minus
   that of the phase-180 pulse, over 2, divided by the phase of the largest pulse.
5. In Nyquist zone 2 the RF image carries the conjugate phase, so the model's quadrature is negated
   there (`--zone 2`, the default).

The measured points stay out of the repository. `fit` reads them from a JSON file of the form
{"regs": [...], "i": [...], "q": [...], "sigma": s}, and `demo` uses synthetic data from the model.
"""
import json
import os
import sys

import numpy as np

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)

FS = 9584.64
# MHz, zone 2 (a span of about 5 %); set ZC_F_PHYS="f1,f2,..." to simulate the tones actually used
F_PHYS = [float(f) for f in os.environ.get("ZC_F_PHYS", "6800,6700,6900,7050").split(",")]
REGS = list(range(0, 13)) + [14, 16, 18, 20, 22, 24, 28, 32, 36, 40, 44, 48, 56, 64, 80, 96, 128, 192, 256, 384, 512,
        768, 983, 1024, 2048, 4096]
NCLK = 128


def fword(f_phys):
    fd = FS - f_phys
    return int(round(fd / FS * 2**32))


# ----------------------------------------------------------------------------------------------- xsim

def simulate(work):
    import run_small_gain as R
    R.FREQS = {"%.0f" % f: fword(f) for f in F_PHYS}
    R.PHASES = {0: 0, 180: 1 << 31}
    R.NSAMP = NCLK
    R.GAP = 16

    def stim(quick):
        return [dict(outsel="dds", freq=fn, phase=ph, gain=g) for fn in R.FREQS for ph in R.PHASES for g in REGS]
    R.stimulus = stim
    pulses = R.run(work, False)
    A, TA, B, TB, D = R.load(work)
    segA = R.runs(TA == 1)
    assert len(segA) == len(pulses), (len(segA), len(pulses))
    lat, bad, tot = R.v6_model(D, A, TA, pulses, segA)
    print("v6 bit-exact against the RTL arithmetic: latency %d, %d of %d samples differ" % (lat, bad, tot))
    # B's offset from v6, from the largest pulses
    big = [i for i, p in enumerate(pulses) if p["gain"] == max(REGS)][:4]
    dB = min(range(-10, 30), key=lambda d: sum(np.abs(B[segA[i][0] + d:segA[i][1] + d] - A[segA[i][0]:segA[i][1]]).max()
                                                for i in big))
    out = {}
    for gen, Y, off in (("v6", A, 0), ("B", B, dB)):
        for (s, e), p in zip(segA, pulses):
            y = Y[s + off + 1:e + off - 1].ravel()       # drop the edge clocks
            out["%s|%s|%d|%d" % (gen, p["freq"], p["phase"], p["gain"])] = y.astype(np.int32)
    np.savez_compressed(os.path.join(work, "sequences.npz"), **out)
    print("saved %d sequences" % len(out))


def load_seq(work):
    d = np.load(os.path.join(work, "sequences.npz"))
    return {tuple(k.split("|")[:2]) + tuple(int(x) for x in k.split("|")[2:]): d[k] for k in d.files}


def codes14(y, mode="trunc"):
    y = np.asarray(y, np.int64)
    if mode == "trunc":
        return y >> 2
    return np.clip((y + 2) >> 2, -8192, 8191)


# ----------------------------------------------------------------------------------------------- model

def theta(fname, n):
    fd = fword(float(fname)) / 2**32
    return 2 * np.pi * fd * (np.arange(n) + 16)


def fund(v, th):
    return 2 * np.mean(v * np.exp(-1j * th))


def crossings(c):
    up = np.zeros(c.size)
    dn = np.zeros(c.size)
    s = c >= 0
    up[1:] = (~s[:-1]) & s[1:]
    dn[1:] = s[:-1] & (~s[1:])
    return up, dn


class Features:
    """Per (generator, frequency): for each register, the measured-style complex response of
    the ideal codes, of a unit error on each code k, and of the crossing terms."""

    def __init__(self, seq, gen="v6", fname=None, mode="trunc", kmin=-64, kmax=63, zone=2):
        self.regs = sorted({k[3] for k in seq if k[0] == gen})
        self.fname = fname or "%.0f" % F_PHYS[0]
        self.ks = np.arange(kmin, kmax + 1)
        self.zone = zone
        rows = {}
        for r in self.regs:
            acc = None
            for ph, sgn in ((0, 1), (180, -1)):
                y = seq[(gen, self.fname, ph, r)]
                c = codes14(y, mode)
                th = theta(self.fname, c.size)
                base = fund(4.0 * c, th)
                E = np.array([fund((c == k).astype(float), th) for k in self.ks])
                up, dn = crossings(c)
                anti = fund(up - dn, th)
                sym = fund(up + dn, th)
                f = np.concatenate([[base], E, [anti, sym]]) * sgn / 2
                acc = f if acc is None else acc + f
            rows[r] = acc
        rmax = max(self.regs)
        u = np.conj(rows[rmax][0]) / abs(rows[rmax][0])
        conj = (lambda z: np.conj(z)) if zone == 2 else (lambda z: z)
        self.M = {r: conj(rows[r] * u) for r in self.regs}

    def predict(self, r, table=None, a_anti=0.0, a_sym=0.0):
        m = self.M[r]
        z = m[0]
        if table is not None:
            z = z + np.dot(m[1:1 + self.ks.size], table)
        return z + a_anti * m[-2] + a_sym * m[-1]


def window_table(ks, lo, hi, delta):
    return np.where((ks >= lo) & (ks <= hi), delta, 0.0)


def fit_linear(F, regs, z, sigma, cols):
    """Least squares in the real unknowns behind the complex feature columns cols(r) -> list of complex."""
    A = np.array([cols(r) for r in regs])
    y = np.array([z[r] - F.M[r][0] for r in regs])
    Ar = np.vstack([A.real, A.imag])
    yr = np.concatenate([y.real, y.imag])
    sol, *_ = np.linalg.lstsq(Ar, yr, rcond=None)
    res = yr - Ar @ sol
    chi2 = float(np.sum((res / sigma) ** 2))
    cov = np.linalg.pinv(Ar.T @ Ar) * sigma ** 2
    return sol, np.sqrt(np.diag(cov)), res[:len(regs)] + 1j * res[len(regs):], chi2


def fit_window(F, regs, z, sigma, side="below", Wmax=512, dyn="anti"):
    """Best (W, delta, a) for a window of W codes below (or above) mid-scale with error delta and a
    crossing term a. Returns rows sorted by chi2."""
    out = []
    ks = F.ks
    for W in range(1, min(Wmax, ks.size // 2) + 1):
        lo, hi = (-W, -1) if side == "below" else (0, W - 1)
        tab = window_table(ks, lo, hi, 1.0)

        def cols(r, tab=tab):
            c = [np.dot(F.M[r][1:1 + ks.size], tab)]
            if dyn == "anti":
                c.append(F.M[r][-2])
            elif dyn == "sym":
                c.append(F.M[r][-1])
            return c
        sol, err, res, chi2 = fit_linear(F, regs, z, sigma, cols)
        out.append(dict(W=W, delta=sol[0], d_err=err[0], a=sol[1] if len(sol) > 1 else 0.0,
                        a_err=err[1] if len(sol) > 1 else 0.0, chi2=chi2, res=res))
    return sorted(out, key=lambda d: d["chi2"])


def fit_table(F, regs, z, sigma, kmin=-16, kmax=15, ridge=1e-2, dyn="anti"):
    """General static table e(k), kmin..kmax (e(0) = 0 as gauge), with a smoothness penalty, plus a."""
    ks = F.ks
    sel = [i for i, k in enumerate(ks) if kmin <= k <= kmax and k != 0]
    A = np.array([[F.M[r][1 + i] for i in sel] + ([F.M[r][-2]] if dyn == "anti" else []) for r in regs])
    y = np.array([z[r] - F.M[r][0] for r in regs])
    Ar = np.vstack([A.real, A.imag]) / sigma
    yr = np.concatenate([y.real, y.imag]) / sigma
    n = len(sel)
    D = np.zeros((n - 1, Ar.shape[1]))
    for i in range(n - 1):
        D[i, i], D[i, i + 1] = -1, 1
    Aa = np.vstack([Ar, np.sqrt(ridge) * D])
    ya = np.concatenate([yr, np.zeros(n - 1)])
    sol, *_ = np.linalg.lstsq(Aa, ya, rcond=None)
    res = (yr - Ar @ sol) * sigma
    return dict(ks=ks[sel], table=sol[:n], a=sol[n] if dyn == "anti" else 0.0,
                chi2=float(np.sum((res / sigma) ** 2)), res=res[:len(regs)] + 1j * res[len(regs):])


# ----------------------------------------------------------------------------------------------- reports

def report_codes(seq, mode="trunc"):
    for gen in ("v6", "B"):
        fname = "%.0f" % F_PHYS[0]
        print("\n%s at %s MHz (zone 2), 14-bit codes (%s), phase 0 / phase 180:" % (gen, fname, mode))
        for r in REGS:
            if r > 128:
                continue
            s = []
            for ph in (0, 180):
                c = codes14(seq[(gen, fname, ph, r)], mode)
                u = np.unique(c)
                s.append("%s" % (u.tolist() if u.size <= 12 else "%d..%d (%d codes)" % (u.min(), u.max(), u.size)))
            print("  reg %4d: %s  |  %s" % (r, s[0], s[1]))


def show_fit(name, F, regs, z, pred, sigma):
    print("\n%s" % name)
    print("  reg   measured (I/Q)      model (I/Q)       residual")
    for r in regs:
        p = pred(r)
        print("  %4d  %7.1f %7.1f   %7.1f %7.1f   %6.1f %6.1f" % (r, z[r].real, z[r].imag, p.real, p.imag,
                                                                 (z[r] - p).real, (z[r] - p).imag))
    chi2 = sum(abs(z[r] - pred(r)) ** 2 for r in regs) / sigma ** 2
    print("  chi2 %.1f for %d complex points (sigma %.2g)" % (chi2, len(regs), sigma))



# ----------------------------------------------------------------------------------------------- per-bit model
#
# After the carry scan: the error is at every binary carry of the low bits, growing with the number of
# bits that flip. Two forms are fitted:
#   'bits'    each of the 14 DAC input bits j has a complex weight error dw_j at the tone frequency
#             (static mis-weight plus a skew): v[n] = 4 c[n] + sum_j dw_j b_j[n]
#   'toggle'  an error at each sample where bits change, per bit j, signed by the direction of the
#             code step: v[n] = 4 c[n] + sum_j g_j |b_j[n] - b_j[n-1]| sign(c[n] - c[n-1])
# A signed per-bit toggle term (g_j (b_j[n] - b_j[n-1])) is the 'bits' form with a frequency-dependent
# dw_j, so at one frequency only these two are distinguishable.

NBITS = 14


def bits14(c):
    """Two's-complement bits of 14-bit codes: array (n, 14) of 0/1 (bit 13 the sign bit)."""
    u = np.asarray(c, np.int64) & 0x3fff
    return ((u[:, None] >> np.arange(NBITS)) & 1).astype(float)


def env_codes(A, B, fd_over_fs, n=11502, phi0=0.3, dither=None, sign=1):
    """Codes of the full-rate-envelope method: x = floor(sign A cos + B (+ dither)), code floor(x / 4)."""
    k = np.arange(n)
    x = sign * A * np.cos(2 * np.pi * fd_over_fs * k + phi0) + B
    if dither is not None:
        x = x + dither[:n]
    x = np.clip(np.floor(x), -32768, 32767).astype(np.int64)
    return x >> 2


def fund_meas(v, fd_over_fs, phi0=0.3, zone=2):
    """Complex fundamental (amplitude units) relative to a cos of phase phi0, as measured (zone 2: conj)."""
    k = np.arange(len(v))
    f = 2 * np.mean(v * np.exp(-1j * (2 * np.pi * fd_over_fs * k + phi0)))
    return np.conj(f) if zone == 2 else f


def bit_features(cp, cm, fd_over_fs, phi0=0.3, zone=2):
    """Ideal value and per-bit features of the (z+ - z-)/2 measurement for code streams cp (+A) and cm (-A).
    Returns (ideal, F_bits[14], F_toggle[14])."""
    def one(c):
        b = bits14(c)
        db = np.abs(np.diff(b, axis=0, prepend=b[:1]))
        sg = np.sign(np.diff(c, prepend=c[:1]))[:, None]
        return (fund_meas(4.0 * c, fd_over_fs, phi0, zone),
                np.array([fund_meas(b[:, j], fd_over_fs, phi0, zone) for j in range(NBITS)]),
                np.array([fund_meas(db[:, j] * sg[:, 0], fd_over_fs, phi0, zone) for j in range(NBITS)]))
    a, b = one(np.asarray(cp)), one(np.asarray(cm))
    return tuple((x - y) / 2 for x, y in zip(a, b))


def fit_bits(feats, z, sigma, kind="bits", ridge=1e-2):
    """Complex least squares for dw (kind 'bits') or g ('toggle'): z - ideal = sum_j p_j F_j.
    feats: list of (ideal, Fb, Ft); z: complex measured values. Ridge in units of sigma^2."""
    idx = 1 if kind == "bits" else 2
    A = np.array([f[idx] for f in feats])
    y = np.array([zz - f[0] for zz, f in zip(z, feats)])
    AH = A.conj().T
    p = np.linalg.solve(AH @ A + ridge * np.eye(NBITS), AH @ y)
    res = y - A @ p
    return p, res, float(np.sum(np.abs(res) ** 2) / sigma ** 2)


def predict_bits(feat, p, kind="bits"):
    return feat[0] + np.dot(feat[1 if kind == "bits" else 2], p)


def synthetic_dw():
    """Made-up per-bit errors for the demo: each of the low 8 bits (a binary segment) 9 LSB16 light and
    lagging by 50 degrees, the upper bits exact. A carry of k low bits then errs by about (k - 1) * 9,
    growing with the number of bits that flip. Not a measurement."""
    dw = np.zeros(NBITS, complex)
    dw[:8] = -9.0 * np.exp(-1j * np.radians(50))
    return dw


def main():
    work, cmd = sys.argv[1], sys.argv[2]
    if cmd == "sim":
        simulate(work)
        return
    seq = load_seq(work)
    if cmd == "codes":
        report_codes(seq, "trunc")
        report_codes(seq, "round")
        return
    if cmd == "demo-bits":
        # synthetic only: a carry scan (A = 2 on B = 4m) made by the per-bit model, fitted back
        fr = (FS - F_PHYS[0]) / FS
        dw = synthetic_dw()
        Bs = [0, 4, 8, 12, 16, 20, 32, 64, 128, 132, 256, 260, 512, 1024, 1028, 4096, 16384, -4, -256, 2048, 8192]
        feats = [bit_features(env_codes(2, B, fr), env_codes(2, B, fr, sign=-1), fr) for B in Bs]
        rng = np.random.default_rng(2)
        z = [predict_bits(f, dw) + 0.3 * complex(*rng.normal(size=2)) for f in feats]
        p, res, chi = fit_bits(feats, z, 0.3)
        print("synthetic carry scan, per-bit fit: chi2 %.1f for %d points" % (chi, len(Bs)))
        for j in range(NBITS):
            print("  bit %2d  true %7.2f %7.2f   fit %7.2f %7.2f" % (j, dw[j].real, dw[j].imag, p[j].real, p[j].imag))
        return
    if cmd == "demo":
        F = Features(seq)
        regs = [r for r in F.regs if r <= 1024]
        tab = window_table(F.ks, -8, -1, -100.0)
        z = {r: F.predict(r, tab, a_anti=20.0) + (0.3 * np.random.default_rng(1).normal() if r else 0) for r in regs}
        best = fit_window(F, regs, z, 0.5)[0]
        print("synthetic (W 8, delta -100, a 20): fitted W %d, delta %.1f, a %.1f, chi2 %.1f"
              % (best["W"], best["delta"], best["a"], best["chi2"]))
        return
    raise SystemExit("unknown command %s" % cmd)


# ----------------------------------------------------------------------------------------------- predictions

def table_model(ks, tab, rho):
    """Analog level per 14-bit code (LSB16): 4c + rho * e(c), e from (ks, tab), 0 outside."""
    lut = dict(zip(ks.tolist(), tab.tolist()))
    return lambda c: 4.0 * c + rho * np.vectorize(lambda k: lut.get(int(k), 0.0))(c)


def measured_style(level, ysrc, fname, zone=2, transform=None, rng=None, ref=None):
    """Phase-0/180 difference of the fundamental of level(codes), codes from the 16-bit sequences
    ysrc[0], ysrc[180] after transform (offset, dither, rounding). Complex, relative to ref."""
    acc = 0
    for ph, sgn in ((0, 1), (180, -1)):
        y = np.asarray(ysrc[ph], np.int64)
        y2 = transform(y, rng) if transform else y
        c = np.clip(y2, -32768, 32767) >> 2
        th = theta(fname, c.size)
        acc = acc + sgn * fund(level(c), th) / 2
    if ref is not None:
        acc = acc * np.conj(ref) / abs(ref)
    return np.conj(acc) if zone == 2 else acc


def tpdf(k):
    D = 2 ** k
    return lambda y, rng: y + rng.integers(0, D, y.size) - rng.integers(0, D, y.size)


def offset(B):
    return lambda y, rng: y + B


def sign_pattern(level, c0, c1, fname, n=2048, zone=2):
    """Fundamental of the sign-mode pattern (C1 where cos >= 0, C0 otherwise) and of its phase-180
    twin, measured-style (relative to an ideal large tone's phase), in LSB16."""
    th = theta(fname, n)
    acc = 0
    for sgn, ph in ((1, 0.0), (-1, np.pi)):
        c = np.where(np.cos(th + ph) >= 0, c1, c0)
        acc = acc + sgn * fund(level(c), th) / 2
    return np.conj(acc) if zone == 2 else acc


def fit_table_rho(F, regs, z, sigma, kmin=-32, kmax=31, ridge=1e-3, step=0.5):
    """Real table e(k), k in kmin..kmax except 0 (the gauge), times one common rotation rho.
    Grid over the angle, linear least squares with a first-difference penalty for the table."""
    sel = [i for i, k in enumerate(F.ks) if kmin <= k <= kmax and k != 0]
    n = len(sel)
    D = np.zeros((n - 1, n))
    for i in range(n - 1):
        D[i, i], D[i, i + 1] = -1, 1
    y = np.array([z[r] - F.M[r][0] for r in regs])
    yr = np.concatenate([y.real, y.imag]) / sigma
    best = None
    for phi in np.arange(-180, 180, step):
        rho = np.exp(1j * np.radians(phi))
        A = np.array([[F.M[r][1 + i] * rho for i in sel] for r in regs])
        Ar = np.vstack([A.real, A.imag]) / sigma
        sol, *_ = np.linalg.lstsq(np.vstack([Ar, np.sqrt(ridge) * D]), np.concatenate([yr, np.zeros(n - 1)]),
                                  rcond=None)
        chi = float(np.sum((yr - Ar @ sol) ** 2))
        if best is None or chi < best["chi2"]:
            tab = np.zeros(F.ks.size)
            tab[sel] = sol
            best = {"chi2": chi, "phi": float(phi), "table": tab}
    return best


def predict_rho(F, r, tab, phi):
    return F.M[r][0] + np.exp(1j * np.radians(phi)) * np.dot(F.M[r][1:1 + F.ks.size], tab)


def run_fit(F, regs, z, sigma):
    print("%d complex points, sigma %.2g" % (len(regs), sigma))
    w = fit_window(F, regs, z, sigma, side="below", Wmax=64, dyn="anti")[0]
    print("window below zero + antisymmetric crossing term: W %d, delta %.1f, a %.1f, chi2 %.0f"
          % (w["W"], w["delta"], w["a"], w["chi2"]))
    t = fit_table(F, regs, z, sigma, -32, 31, ridge=1e-3)
    print("table -32..31 + antisymmetric crossing term: a %.1f, chi2 %.0f" % (t["a"], t["chi2"]))
    b = fit_table_rho(F, regs, z, sigma)
    print("table -32..31 x common rotation: angle %.1f deg, chi2 %.0f" % (b["phi"], b["chi2"]))
    show_fit("table x rotation", F, regs, z, lambda r: predict_rho(F, r, b["table"], b["phi"]), sigma)
    print("  e(k), k = -16..15:", " ".join("%.0f" % b["table"][F.ks == k][0] for k in range(-16, 16)))
    return b


def main():
    work, cmd = sys.argv[1], sys.argv[2]
    if cmd == "sim":
        simulate(work)
        return
    seq = load_seq(work)
    if cmd == "codes":
        report_codes(seq, "trunc")
        report_codes(seq, "round")
        return
    if cmd == "fit":
        d = json.load(open(sys.argv[3]))
        z = {int(r): complex(i, q) for r, i, q in zip(d["regs"], d["i"], d["q"])}
        F = Features(seq)
        run_fit(F, sorted(r for r in z if 1 <= r <= int(d.get("rmax", 128))), z, float(d["sigma"]))
        return
    if cmd == "demo-bits":
        # synthetic only: a carry scan (A = 2 on B = 4m) made by the per-bit model, fitted back
        fr = (FS - F_PHYS[0]) / FS
        dw = synthetic_dw()
        Bs = [0, 4, 8, 12, 16, 20, 32, 64, 128, 132, 256, 260, 512, 1024, 1028, 4096, 16384, -4, -256, 2048, 8192]
        feats = [bit_features(env_codes(2, B, fr), env_codes(2, B, fr, sign=-1), fr) for B in Bs]
        rng = np.random.default_rng(2)
        z = [predict_bits(f, dw) + 0.3 * complex(*rng.normal(size=2)) for f in feats]
        p, res, chi = fit_bits(feats, z, 0.3)
        print("synthetic carry scan, per-bit fit: chi2 %.1f for %d points" % (chi, len(Bs)))
        for j in range(NBITS):
            print("  bit %2d  true %7.2f %7.2f   fit %7.2f %7.2f" % (j, dw[j].real, dw[j].imag, p[j].real, p[j].imag))
        return
    if cmd == "demo":
        # synthetic only: a made-up window table, rotated by 40 degrees, plus noise
        F = Features(seq)
        regs = [r for r in F.regs if 1 <= r <= 128]
        tab = window_table(F.ks, -10, -1, -40.0) + window_table(F.ks, 0, 0, 100.0)
        rng = np.random.default_rng(1)
        z = {r: predict_rho(F, r, tab, 40.0) + 0.5 * complex(*rng.normal(size=2)) for r in regs}
        b = run_fit(F, regs, z, 0.5)
        print("synthetic truth: angle 40, e(0) 100, e(-10..-1) -40 (gauge: fit sets e(0) = 0, so the "
              "fitted table is the truth minus 100 on the window codes)")
        return
    raise SystemExit("unknown command %s" % cmd)


if __name__ == "__main__":
    main()
