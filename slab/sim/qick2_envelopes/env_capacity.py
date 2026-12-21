"""QICK II envelope capacity: numbers and prototypes for slab/notes/qick2-envelopes.md.

    python env_capacity.py capacity     effective envelope time per tone and per board
    python env_capacity.py const        a stored flat envelope against outsel 1 (gen_model, bit level)
    python env_capacity.py interp       interpolated playback: error and image level per method
    python env_capacity.py stream       DDR streaming bandwidth per channel and per board
    python env_capacity.py all

Everything here is a model (numpy and the generator's bit model); nothing is measured on hardware.
"""
import os, sys
import numpy as np

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, "..", "qick2_generator"))

N_G = 35
G = 15.36e6 * N_G                 # G clock, Hz (537.6 MHz at N = 35)
FS = 16 * G                       # DAC samples per second (8.6016 GS/s)
L = 16                            # samples per G clock (lanes)
FULL = 32767


# ------------------------------------------------------------------ capacity
def t_us(words, R=1):
    """Envelope time of `words` 16-sample words played at one stored sample per R DAC samples."""
    return words * L * R / FS * 1e6


def capacity():
    print("Envelope time per tone, N = %d (G %.1f MHz, DAC %.4f GS/s); one stored complex sample "
          "per R DAC samples" % (N_G, G / 1e6, FS / 1e9))
    print("%-34s %8s %8s %8s %8s" % ("memory", "R=1", "R=4", "R=8", "R=16"))
    for name, w in (("512 words (8 RAMB36)", 512), ("1024 words (8 URAM, g1 drive)", 1024),
                    ("4096 words (8 URAM)", 4096)):
        print("%-34s %7.2f %8.1f %8.1f %8.1f   us" % (name, t_us(w), t_us(w, 4), t_us(w, 8), t_us(w, 16)))
    print()
    print("Whole board, x16-ref layout (9 x 4096-word URAM tones + 7 x 512-word block-RAM tones):")
    for R in (1, 4, 8, 16):
        tot = 9 * t_us(4096, R) + 7 * t_us(512, R)
        print("  R = %2d: %8.1f us" % (R, tot))
    print("Stock on the board today (for comparison): DAC 00-03 full speed 6.8 / 1.7 / 3.4 / 1.7 us, "
          "ten int4 generators 19-38 us each, about 260 us in all")
    print()
    # what the readout's flat envelope takes today (rows.py _load: full-scale samples of ro_len)
    for ro_us in (2.0, 5.0, 10.0):
        n = int(round(ro_us * 1e-6 * FS))
        print("readout of %4.1f us stored flat: %6d samples = %5d words (of 4096: %4.1f %%)"
              % (ro_us, n, -(-n // L), 100 * (-(-n // L)) / 4096))


# ------------------------------------------------------------------ constant segments
def const():
    """outsel 0 with an envelope word of (32767, 0) against outsel 1 (no memory read):
    gen_model says x = round(c I - s Q, 17) and x = round(c 32767, 17), so they must agree."""
    import gen_model as gm
    rng = np.random.default_rng(3)
    NE = 4
    env_flat = np.zeros((1 << NE, L, 2), dtype=np.int64)
    env_flat[:, :, 0] = FULL
    env_rand = rng.integers(-32768, 32768, size=(1 << NE, L, 2))
    nbad = ntot = 0
    for trial in range(200):
        p = dict(pinc=int(rng.integers(0, 1 << 32)), phase=int(rng.integers(0, 1 << 32)),
                 gain=int(rng.integers(-32768, 32768)), grate=0, frate=0, dc=0, addr=0,
                 dur=64, outsel=0, hold=0, toframe=0)
        i0 = int(rng.integers(0, 1 << 20)) * L
        n = np.arange(64)
        a = gm.pulse_samples(p, i0, n, env_flat, NE, {})
        q = dict(p, outsel=1)
        b = gm.pulse_samples(q, i0, n, env_rand, NE, {})       # outsel 1 must not read the memory
        nbad += int(np.sum(np.array(a) != np.array(b)))
        ntot += len(n)
    print("outsel 0 with a stored flat (32767, 0) envelope against outsel 1 with random memory: "
          "%d of %d samples differ (200 random pulses: frequency, phase, gain, start time)" % (nbad, ntot))
    return nbad


# ------------------------------------------------------------------ interpolation
def drag(t, sigma, beta, t0):
    g = np.exp(-0.5 * ((t - t0) / sigma) ** 2)
    return g + 1j * beta * (-(t - t0) / sigma ** 2) * g        # Q = -beta dI/dt, beta in seconds


def flattop(t, edge, plateau, t0):
    e = np.ones_like(t)
    r = (t - t0) / edge
    e = np.where(r < 1, 0.5 * (1 - np.cos(np.pi * np.clip(r, 0, 1))), e)
    r2 = (t - t0 - edge - plateau) / edge
    e = np.where(r2 > 0, 0.5 * (1 + np.cos(np.pi * np.clip(r2, 0, 1))), e)
    return e.astype(complex)


def q16(x, amp=0.9):
    return np.round(x * amp * FULL)


def kaiser_poly(R, T, beta=6.0):
    """Windowed-sinc interpolator by R, T taps per output phase (R T + 1 taps, odd, centred): a
    Nyquist (L-th band) filter, so the stored samples pass through unchanged (the tap at 0 is 1,
    the taps at other multiples of R are 0) and only the samples between them are filtered."""
    n = np.arange(R * T + 1) - R * T / 2.0
    return np.sinc(n / R) * np.kaiser(R * T + 1, beta)


STOCK_FIR = np.array([6, 0, -4, -3, 5, 6, -6, -13, 7, 44, 64, 44, 7, -13, -6, 6, 5, -3, -4, 0, 6], float)


def upsample_fir(x, R, h):
    """Zero-stuff by R and filter with h (centred, zero phase for odd or even lengths)."""
    up = np.zeros(len(x) * R, dtype=complex)
    up[::R] = x
    y = np.convolve(up, h)
    d = (len(h) - 1) / 2.0
    k = int(round(d))
    return y[k:k + len(up)], d - k


def interp(xs, R, method):
    """Stored samples xs (one per R DAC samples) -> DAC-rate envelope; returns (y, extra delay in samples)."""
    n = len(xs)
    if method == "hold":
        return np.repeat(xs, R), 0.0
    if method == "linear":
        xi = np.arange(n * R) / R
        return np.interp(xi, np.arange(n), xs.real) + 1j * np.interp(xi, np.arange(n), xs.imag), 0.0
    if method == "cubic":                       # Catmull-Rom on the stored grid
        xp = np.concatenate([[xs[0]], xs, [xs[-1], xs[-1]]])
        out = np.zeros(n * R, dtype=complex)
        for k in range(n * R):
            i, f = divmod(k, R)
            f = f / R
            p0, p1, p2, p3 = xp[i], xp[i + 1], xp[i + 2], xp[i + 3]
            out[k] = 0.5 * ((2 * p1) + (-p0 + p2) * f + (2 * p0 - 5 * p1 + 4 * p2 - p3) * f ** 2
                            + (-p0 + 3 * p1 - 3 * p2 + p3) * f ** 3)
        return out, 0.0
    if method.startswith("poly"):
        T = int(method[4:])
        return upsample_fir(xs, R, kaiser_poly(R, T))
    if method == "stock4":
        h = STOCK_FIR / STOCK_FIR.sum() * 4
        return upsample_fir(xs, 4, h)
    raise ValueError(method)


def interp_case(shape, R, method, pad=64):
    """Max error (LSB16), rms error (dB re rms signal) and worst out-of-band error level (dBc re the
    envelope's spectral peak, beyond the stored rate's Nyquist band) for one shape."""
    dt = 1 / FS
    T = 64e-9 + shape.T + 64e-9 + pad * R * dt     # the shapes start at 64 ns; cover their end with margin
    m = int(np.ceil(T / (R * dt)))
    ts = np.arange(m) * R * dt                       # stored grid
    xs = q16(shape(ts))
    y, frac = interp(xs, R, method)
    tf = (np.arange(len(y)) + frac) * dt
    ref = q16(shape(tf))
    y = np.round(y)
    e = y - ref
    sig = np.sqrt(np.mean(np.abs(ref) ** 2))
    rms = 20 * np.log10(np.sqrt(np.mean(np.abs(e) ** 2)) / sig)
    nfft = 1 << int(np.ceil(np.log2(len(y) * 4)))
    S = np.abs(np.fft.fft(ref, nfft))
    E = np.abs(np.fft.fft(e, nfft))
    f = np.abs(np.fft.fftfreq(nfft, dt))
    oob = f > FS / R / 2
    img = 20 * np.log10(E[oob].max() / S.max()) if oob.any() else float("nan")
    return np.abs(e).max(), rms, img


def make_shapes():
    out = []
    for sig_ns in (2, 4, 10, 20):
        s = sig_ns * 1e-9
        tot = 8 * s
        f = (lambda tt, s=s, tot=tot: drag(tt, s, 0.5e-9, tot / 2 + 64e-9) * (np.abs(tt - tot / 2 - 64e-9) <= tot / 2))
        f.T = tot
        f.name = "DRAG Gauss sigma %2d ns (8 sigma, beta 0.5 ns)" % sig_ns
        out.append(f)
    for edge_ns in (10, 40):
        e = edge_ns * 1e-9
        f = (lambda tt, e=e: flattop(tt, e, 200e-9, 64e-9) * ((tt >= 64e-9) & (tt <= 64e-9 + 2 * e + 200e-9)))
        f.T = 2 * e + 200e-9
        f.name = "flat-top, cosine edges %2d ns, plateau 200 ns" % edge_ns
        out.append(f)
    return out


def interp_table():
    methods = ["hold", "linear", "cubic", "poly4", "poly8"]
    print("Interpolated playback (model): stored at FS/R, 16-bit, 0.9 FS; error against the shape sampled at FS")
    print("max |error| LSB16 / rms error dB / worst error beyond FS/(2R) in dBc")
    for sh in make_shapes():
        print(sh.name)
        for R in (4, 8, 16):
            row = []
            for mth in methods + (["stock4"] if R == 4 else []):
                mx, rms, img = interp_case(sh, R, mth)
                row.append("%s %6.1f/%6.1f/%6.1f" % (mth, mx, rms, img))
            print("  R=%2d  " % R + "  ".join(row))


# ------------------------------------------------------------------ streaming
def stream():
    print("DDR streaming of envelope samples (32 bits per complex sample), per channel:")
    for R in (1, 4, 8, 16):
        bw = FS / R * 4
        print("  R = %2d: %6.2f GB/s per channel, %6.1f GB/s for 16 channels; FIFO for 2 us of DDR latency: %6.1f kB"
              % (R, bw / 1e9, 16 * bw / 1e9, bw * 2e-6 / 1e3))


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    if what in ("capacity", "all"):
        capacity(); print()
    if what in ("const", "all"):
        const(); print()
    if what in ("stream", "all"):
        stream(); print()
    if what in ("interp", "all"):
        interp_table()


# ------------------------------------------------------------------ time-stretched unit shapes
def stretch_case(sigma, R, interp_method, npts=1024, frac_bits=24, beta=0.5e-9):
    """A DRAG Gaussian (8 sigma) made from two shared unit tables (I: exp(-x^2/2), Q: -x exp(-x^2/2),
    x over [-4, 4) in npts points, 16 bits) read at a fractional step per stored sample (frac_bits
    fractional bits) with linear interpolation between table points; the Q table is scaled per
    pulse by beta/sigma (a 16-bit factor). The stored-rate stream then goes through the DAC-rate
    interpolator. Returns max error (LSB16), rms error (dB), worst out-of-band error (dBc)."""
    xg = (np.arange(npts) - npts / 2) * 8.0 / npts
    tI = np.round(np.exp(-0.5 * xg ** 2) * FULL)
    tQ = np.round(-xg * np.exp(-0.5 * xg ** 2) * FULL)      # peak 0.607
    dt = 1 / FS
    tot = 8 * sigma
    t0 = 64e-9
    ns = int(np.ceil(tot / (R * dt)))                        # stored samples spanning the pulse
    step = int(round(npts / (tot / (R * dt)) * (1 << frac_bits)))     # table points per stored sample
    acc = 0
    xsI, xsQ = [], []
    off = int(round(t0 / (R * dt)))
    qscale = int(round(beta / sigma * 32767))               # Q = beta/sigma x unit derivative
    for k in range(off + ns + 64):
        if k < off or acc >= npts << frac_bits:
            xsI.append(0.0); xsQ.append(0.0); continue
        i, f = divmod(acc, 1 << frac_bits)
        f = f / (1 << frac_bits)
        a = tI[i] + (tI[min(i + 1, npts - 1)] - tI[i]) * f
        b = tQ[i] + (tQ[min(i + 1, npts - 1)] - tQ[i]) * f
        xsI.append(np.round(0.9 * a)); xsQ.append(np.round(0.9 * b * qscale / 32767))
        acc += step
    xs = np.array(xsI) + 1j * np.array(xsQ)
    y, frac = interp(xs, R, interp_method)
    y = np.round(y)
    # reference: the ideal DRAG pulse that the table walk represents, with the duration the integer
    # step really gives (step rounding stretches the pulse by at most 2^-frac_bits relative)
    tot_eff = npts * (1 << frac_bits) / step * R * dt
    s_eff = tot_eff / 8
    tf = (np.arange(len(y)) + frac) * dt - off * R * dt
    xx = (tf - tot_eff / 2) / s_eff
    inside = (tf >= 0) & (tf < tot_eff)
    ref = np.round(0.9 * FULL * (np.exp(-0.5 * xx ** 2) + 1j * (beta / sigma) * (-xx) * np.exp(-0.5 * xx ** 2)) * inside)
    e = y - ref
    sig = np.sqrt(np.mean(np.abs(ref) ** 2))
    rms = 20 * np.log10(np.sqrt(np.mean(np.abs(e) ** 2)) / sig)
    nfft = 1 << int(np.ceil(np.log2(len(y) * 4)))
    S = np.abs(np.fft.fft(ref, nfft)); E = np.abs(np.fft.fft(e, nfft)); f = np.abs(np.fft.fftfreq(nfft, dt))
    oob = f > FS / R / 2
    return np.abs(e).max(), rms, 20 * np.log10(E[oob].max() / S.max())


def stretch_table():
    print("Time-stretched unit shapes (one 1024-point I table and one Q table per tone, 24-bit step, linear between "
          "table points), then the DAC-rate interpolator; DRAG Gaussian 8 sigma, beta 0.5 ns")
    print("max |error| LSB16 / rms error dB / worst error beyond FS/(2R) dBc")
    for sig_ns in (2, 4, 10, 20, 100):
        row = []
        for R in (4, 8, 16):
            for mth in ("linear", "cubic"):
                mx, rms, img = stretch_case(sig_ns * 1e-9, R, mth)
                row.append("R%-2d %-6s %6.1f/%6.1f/%6.1f" % (R, mth, mx, rms, img))
        print("sigma %3d ns: " % sig_ns + "  ".join(row))


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] in ("stretch", "all"):
    stretch_table()
