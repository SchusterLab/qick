"""Bit-level numerical comparison: today's axis_signal_gen_v6 arithmetic against
the candidate QICK II carrier and output stage.  numpy only.

Run:  python numerics.py            (prints the tables quoted in slab/notes/qick2-generator.md)

Models (all integer arithmetic, Python >> floors like a two's-complement bit slice):
  v6 DDS      : round((2**15-1)*cos/sin(theta)) from the exact 32-bit phase.  This is an
                idealised Xilinx DDS Compiler (configured 96 dB SFDR, 16-bit output);
                the real core is slightly worse, so v6 numbers are optimistic.
  v6 product  : (c*I - s*Q) >> 16            signal_gen.v:347-356  ([31:16])
  v6 gain     : (x*g) >> 15, 16 bits         signal_gen.v:373-376  ([30 -: 16])
  v6 'dds'    : DDS real output straight into the gain stage (outsel=dds)
  cand carrier: quarter-wave table, 2**Q entries of B_T bits, first-order Taylor term
                delta*S0 computed with only the top bits of delta and S0 (a small LUT
                multiplier), quadrant folding; returns cos and sin.
  cand output : round(g*(I*c - Q*s)) to 16 bits, full scale reachable.
  DAC         : keeps the top 14 of 16 bits (floor).
"""
import numpy as np

TWO32 = 1 << 32
rng = np.random.default_rng(1)

# ---------------------------------------------------------------- v6 model
def v6_dds(theta):
    ph = theta.astype(np.float64) * 2 * np.pi / TWO32
    return (np.round(32767 * np.cos(ph)).astype(np.int64),
            np.round(32767 * np.sin(ph)).astype(np.int64))

def wrap16(x):
    return ((x + 32768) % 65536) - 32768

def v6_product(theta, I, Q, g):
    c, s = v6_dds(theta)
    p = (c * I - s * Q) >> 16
    return wrap16((p * g) >> 15)

def v6_dds_path(theta, g):
    c, _ = v6_dds(theta)
    return wrap16((c * g) >> 15)

# ---------------------------------------------------------- candidate model
def cand_carrier(theta, Q=10, BT=18, BD=8, BS=8):
    """cos, sin of a 32-bit phase, scaled to 2**(BT-1)-1.
    Q: quarter-wave address bits (table has 2**Q entries); BT: table width;
    BD, BS: bits of delta and of the neighbour value used in the Taylor product."""
    A = (1 << (BT - 1)) - 1
    quad = (theta >> 30) & 3
    r = theta & ((1 << 30) - 1)                 # phase within the quadrant
    idx = r >> (30 - Q)
    frac = r & ((1 << (30 - Q)) - 1)            # residual phase, 30-Q bits
    tab = np.round(A * np.sin(np.arange((1 << Q) + 1) * (np.pi / 2) / (1 << Q))).astype(np.int64)
    s0 = tab[idx]
    c0 = tab[(1 << Q) - idx]                     # cos(x) = sin(pi/2 - x), second port
    # delta in radians = frac * (pi/2) / 2**30 ; keep BD bits of frac
    fd = frac >> (30 - Q - BD)                  # 0 .. 2**BD-1
    # correction = delta * value ; use BS top bits of the neighbour value
    sh = BT - 1 - BS
    k = np.pi / 2 / (1 << Q) / (1 << BD)        # radians per fd step
    # integer LUT multiplier: (fd * (v>>sh)) scaled by k * 2**sh, rounded (constant folds into a ROM)
    corr_s = np.round(fd * (c0 >> sh) * k * (1 << sh)).astype(np.int64)
    corr_c = np.round(fd * (s0 >> sh) * k * (1 << sh)).astype(np.int64)
    s1 = s0 + corr_s
    c1 = c0 - corr_c
    # quadrant folding
    cos = np.select([quad == 0, quad == 1, quad == 2, quad == 3], [c1, -s1, -c1, s1])
    sin = np.select([quad == 0, quad == 1, quad == 2, quad == 3], [s1, c1, -s1, -c1])
    return cos, sin, A

def cand_output(theta, I, Q, g, **kw):
    """g: 16-bit gain, full scale 32767 = 1.0.  I, Q: 16-bit envelope, 32767 = 1.0."""
    c, s, A = cand_carrier(theta, **kw)
    x = c * I - s * Q                           # exact (DSP, 48-bit accumulator)
    # scale so that I=g=32767 and c=A give 32767; one rounding at the end
    num = x * g
    den = A * 32767
    y = (2 * num + den) // (2 * den)            # round half up
    return np.clip(y, -32768, 32767)

# ---------------------------------------------------------------- metrics
def dac14(y):
    return (y >> 2) << 2                        # DAC keeps the top 14 bits

def spectrum_metrics(y, k):
    """Coherent tone at bin k of len(y). Returns amplitude (fraction of FS), DC (LSB16),
    SFDR dBc, SINAD dB."""
    n = len(y)
    Y = np.fft.rfft(y.astype(np.float64)) / (n / 2)
    P = np.abs(Y) ** 2
    sig = P[k]
    other = P.copy(); other[k] = 0; other[0] = 0
    sfdr = 10 * np.log10(sig / other.max())
    sinad = 10 * np.log10(sig / other.sum())
    return np.sqrt(sig) / 32768, y.mean(), sfdr, sinad

def carrier_error():
    th = rng.integers(0, TWO32, 2_000_000, dtype=np.int64)
    ph = th * 2 * np.pi / TWO32
    rows = []
    for name, kw in [("cand BRAM18 Q=10 BT=18 BD=8 BS=8", dict(Q=10, BT=18, BD=8, BS=8)),
                     ("cand BRAM18 Q=10 BT=18 BD=6 BS=6", dict(Q=10, BT=18, BD=6, BS=6)),
                     ("cand LUTROM Q=8  BT=18 BD=10 BS=10", dict(Q=8, BT=18, BD=10, BS=10)),
                     ("cand Q=10, no Taylor (BD=0)", dict(Q=10, BT=18, BD=0, BS=8))]:
        c, s, A = cand_carrier(th, **kw)
        e = np.maximum(np.abs(c / A - np.cos(ph)), np.abs(s / A - np.sin(ph)))
        rows.append((name, e.max() * 32768, np.sqrt((e ** 2).mean()) * 32768))
    c, s = v6_dds(th)
    e = np.maximum(np.abs(c / 32767 - np.cos(ph)), np.abs(s / 32767 - np.sin(ph)))
    rows.append(("v6 DDS (idealised, rounded 16 bit)", e.max() * 32768, np.sqrt((e ** 2).mean()) * 32768))
    return rows

def tone_table():
    n = 1 << 16
    k = 4099                                    # coherent, odd -> every phase step distinct mod n
    pinc = k * (TWO32 // n)
    t = np.arange(n, dtype=np.int64)
    rows = []
    phase0 = 0x1234567                          # arbitrary start phase
    th = (pinc * t + phase0) % TWO32
    for gfrac in [1.0, 0.1, 0.01, 0.001]:
        g = int(gfrac * 32767)
        I = np.full(n, 32767, dtype=np.int64); Qe = np.zeros(n, dtype=np.int64)
        for name, y in [("v6 const (outsel=dds)", v6_dds_path(th, g)),
                        ("v6 arb (outsel=product)", v6_product(th, I, Qe, g)),
                        ("candidate (cand_gen.sv)", cand_rtl_output(th, I, Qe, g))]:
            a, dc, sfdr, sinad = spectrum_metrics(dac14(y), k)
            rows.append((gfrac, name, a, dc, sfdr, sinad))
    return rows

def dc_offset_table():
    """Mean of (output - exact result) for random phases and envelopes: the bias that the
    floors add, in 16-bit LSB of the DAC word (before the DAC drops 2 bits)."""
    n = 1 << 20
    th = rng.integers(0, TWO32, n, dtype=np.int64)
    I = rng.integers(-23170, 23171, n, dtype=np.int64)   # |I + jQ| <= full scale
    Q = rng.integers(-23170, 23171, n, dtype=np.int64)
    ph = th * 2 * np.pi / TWO32
    rows = []
    for gfrac in [1.0, 0.1, 0.01]:
        g = int(gfrac * 32767)
        exact = (np.cos(ph) * I - np.sin(ph) * Q) * g / 32767        # candidate full scale
        a = (v6_product(th, I, Q, g) - exact / 2).mean()              # v6 product is half scale
        b = (v6_dds_path(th, g) - np.cos(ph) * g).mean()
        c = (cand_rtl_output(th, I, Q, g) - exact).mean()
        rows.append((gfrac, a, b, c))
    return rows

# ---------------------------------------------- envelope interpolation study
def gauss_drag(fs, sigma, nsig=4, alpha=0.5, pad=0):
    """DRAG Gaussian sampled at fs (GS/s); sigma in ns; pad extra samples each side
    (the analytic pulse continued, as the compiler would store). max |I| = 1."""
    L = nsig * sigma
    n = int(round(L * fs))
    t = (np.arange(-pad, n + pad) - n / 2) / fs
    I = np.exp(-t ** 2 / (2 * sigma ** 2))
    Q = alpha * (-t / sigma) * I                # scaled derivative, |Q|max ~ 0.3
    return t, I + 1j * Q

def interp(xs, R, kind):
    """Rebuild len(xs)*R samples from slow samples xs (one per R fast samples)."""
    n = len(xs)
    xp = np.concatenate([[xs[0]], xs, [xs[-1], xs[-1]]])
    out = np.empty(n * R, dtype=complex)
    for r in range(R):
        u = r / R
        if kind == "hold":
            out[r::R] = xs
        elif kind == "linear":
            out[r::R] = (1 - u) * xp[1:n + 1] + u * xp[2:n + 2]
        elif kind == "cubic":                   # Catmull-Rom
            p0, p1, p2, p3 = xp[0:n], xp[1:n + 1], xp[2:n + 2], xp[3:n + 3]
            out[r::R] = 0.5 * ((2 * p1) + (-p0 + p2) * u + (2 * p0 - 5 * p1 + 4 * p2 - p3) * u ** 2
                               + (-p0 + 3 * p1 - 3 * p2 + p3) * u ** 3)
    return out

def interp_table(fs=9.58464):
    rows = []
    for sigma in [4.0, 10.0]:
        for R in [4, 8, 16]:
            pad = 2 * R
            t, env = gauss_drag(fs, sigma, pad=pad)
            slow = env[::R]                     # one stored sample per R output samples
            for kind in ["hold", "linear", "cubic"]:
                rec = interp(slow, R, kind)[:len(env)]
                err = np.abs(rec - env)[pad:-pad].max()
                rows.append((sigma, R, kind, err * 8192))   # in 14-bit LSB (FS = 8192)
    return rows

# ------------------------------------------- RTL-exact candidate (cand_gen.sv)
RTL_A = (1 << 17) - 2
RTL_TAB = np.round(RTL_A * np.sin((np.arange(1024) + 0.5) * (np.pi / 2) / 1024)).astype(np.int64)
RTL_DK = np.round(np.arange(-128, 128) * np.pi).astype(np.int64)     # index d+128

def cand_rtl_carrier(theta):
    """cos, sin exactly as cand_gen.sv computes them (18-bit signed, scale 2^17-2)."""
    theta = np.asarray(theta, dtype=np.int64)
    q = (theta >> 30) & 3
    idx = (theta >> 20) & 1023
    fd = (theta >> 12) & 255
    s0 = RTL_TAB[idx]; c0 = RTL_TAB[1023 - idx]
    dk = RTL_DK[fd]                              # fd-128 offset already in the table index
    cs = dk * (c0 >> 9); cc = dk * (s0 >> 9)
    s1 = s0 + ((cs + 512) >> 10)
    c1 = c0 - ((cc + 512) >> 10)
    cos = np.select([q == 0, q == 1, q == 2, q == 3], [c1, -s1, -c1, s1])
    sin = np.select([q == 0, q == 1, q == 2, q == 3], [s1, c1, -s1, -c1])
    return cos, sin

def cand_rtl_output(theta, I, Q, g, dc=0):
    c, s = cand_rtl_carrier(theta)
    x = (c * I - s * Q + 65536) >> 17
    y = ((x * g + 16384) >> 15) + dc
    return np.clip(y, -32768, 32767)

if __name__ == "__main__":
    print("Carrier error, 2e6 random 32-bit phases (16-bit LSB of full scale)")
    th = rng.integers(0, TWO32, 2_000_000, dtype=np.int64)
    c, s = cand_rtl_carrier(th); ph = th * 2 * np.pi / TWO32
    e = np.maximum(np.abs(c / RTL_A - np.cos(ph)), np.abs(s / RTL_A - np.sin(ph))) * 32768
    print(f"  {'cand_gen.sv (Q=10, midpoint table, dk*top8)':40s} max {e.max():6.2f}  rms {np.sqrt((e**2).mean()):5.2f}")
    for name, emax, erms in carrier_error():
        print(f"  {name:40s} max {emax:6.2f}  rms {erms:5.2f}")
    print("\nCW tone through the output stage and a 14-bit DAC, 65536-point coherent FFT")
    print("  gain   path                       amplitude(FS)  DC(LSB16)  SFDR dBc  SINAD dB")
    for g, name, a, dc, sfdr, sinad in tone_table():
        print(f"  {g:<6} {name:26s} {a:10.5f}  {dc:9.2f}  {sfdr:8.1f}  {sinad:8.1f}")
    print("\nMean output for a zero-mean random drive (bias added by rounding), 16-bit LSB")
    print("  gain   v6 product  v6 dds  candidate")
    for g, a, b, c in dc_offset_table():
        print(f"  {g:<6} {a:10.2f}  {b:6.2f}  {c:9.2f}")
    print("\nEnvelope interpolation: DRAG Gaussian (4 sigma, |Q|max ~0.3), max error in 14-bit LSB")
    print("  sigma(ns)  R   kind    max err")
    for sigma, R, kind, e in interp_table():
        print(f"  {sigma:6.1f}  {R:3d}  {kind:7s} {e:8.1f}")

