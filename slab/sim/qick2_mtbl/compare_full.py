"""The band-limited block (mtbl_model.py, bench-checked bit-exact against q2_mtbl_top) against the
full-rate block (mtone_model.py, bench-checked against q2_mtone_top), word for word with the same
table, envelope and absolute time.

    python compare_full.py

1. Tone error: a long flat pulse of 6 tones spanning SPAN MHz; in the pulse interior, the DFT of
   both outputs at each tone frequency (Blackman-Harris window): the band-limited block's error
   |B - A| / |A| in dBc, its amplitude ratio in dB and phase difference in degrees.
2. Passband: two tones at f_c -+ delta (delta swept to the band edge and past it): the same
   numbers per delta.
3. Spurs: the largest component of each output's spectrum away from the tones (dBc against the
   tone), and of the difference B - A (images and interpolation error together).
4. Edges: over how many samples at the start and end of the pulse B differs from A by more than
   twice the largest per-sample difference of the interior.
"""
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import mtbl_model as bm  # noqa: E402
import mtone_model as mm  # noqa: E402

FS = 8601.6                       # DAC MS/s (clocks.N = 35)
N = 4
K = 420
P0, DUR = 10, 360                 # push clock and length (clocks) of the pulse
D, T0 = 30, 12345
SKIP = 24                         # clocks skipped at each end of the pulse for the interior


def fw(mhz):
    return int(round(mhz / FS * 2 ** 32)) & bm.M32


def run(freqs, gains, phases=None, env_iq=(32767, 0), wgain=32767, wphase=0x1234_5678, env=None, dur=None, NE=N):
    nt = len(freqs)
    tab = bm.Table(nt, 1)
    for k in range(nt):
        tab.pinc[0][k] = fw(freqs[k])
        tab.phase[0][k] = (phases[k] if phases else (0x9E37_79B9 * (k + 1))) & bm.M32
        tab.gain[0][k] = gains[k]
    if env is None:
        env = np.zeros((1 << NE, 16, 2), dtype=np.int64)
        env[:, :, 0], env[:, :, 1] = env_iq
    dur = dur or DUR
    w = dict(pinc=0, phase=wphase, addr=0, gain=wgain, nsamp=dur, outsel=0, stdy=1, mode=0, phrst=0)
    words = [(P0, w), (P0 + dur + 20, dict(w, outsel=3, nsamp=1))]
    A = mm.expected(words, tab, nt, K, env, NE, 0, D, T0).sum(axis=0)
    A = np.clip(A, -32768, 32767).reshape(-1)
    B = bm.expected(words, tab, K, env, NE, D, T0).reshape(-1)
    o = mm.starts(words, D)[0]
    return tab, A, B, o


def bh(n):
    a = [0.35875, 0.48829, 0.14128, 0.01168]
    x = 2 * np.pi * np.arange(n) / (n - 1)
    return a[0] - a[1] * np.cos(x) + a[2] * np.cos(2 * x) - a[3] * np.cos(3 * x)


def tone_dft(y, n0, f_word):
    n = np.arange(len(y))
    wdw = bh(len(y))
    ph = np.exp(-2j * np.pi * ((f_word * (n0 + n)) % 2 ** 32) / 2 ** 32)
    return 2 * np.sum(y * wdw * ph) / np.sum(wdw)


def interior(A, B, o):
    a, b = 16 * (o + SKIP), 16 * (o + DUR - SKIP)
    return A[a:b].astype(float), B[a:b].astype(float), 16 * (o + T0) + 16 * SKIP


def tone_errors(freqs, gains, **kw):
    tab, A, B, o = run(freqs, gains, **kw)
    a, b, n0 = interior(A, B, o)
    rows = []
    for k in range(len(freqs)):
        ca, cb = tone_dft(a, n0, tab.pinc[0][k]), tone_dft(b, n0, tab.pinc[0][k])
        rows.append((freqs[k], abs(ca), 20 * np.log10(abs(cb - ca) / abs(ca)), 20 * np.log10(abs(cb) / abs(ca)),
                     np.degrees(np.angle(cb / ca))))
    return rows, (tab, A, B, o)


def spurs(y, freqs, guard_mhz=12.0):
    """Largest spectral component away from the tones, dBc of the largest tone."""
    n = len(y)
    Y = np.abs(np.fft.rfft(y * bh(n)))
    f = np.fft.rfftfreq(n, 1 / FS)
    mask = np.ones(len(f), bool)
    fa = [((x + FS / 2) % FS) - FS / 2 for x in freqs]
    for x in fa:
        x = abs(x)
        mask &= np.abs(f - x) > guard_mhz
    ref = Y[~mask].max()
    i = np.argmax(np.where(mask, Y, 0))
    return 20 * np.log10(Y[i] / ref), f[i]


def edges(A, B, o, imax):
    d = np.abs(B.astype(float) - A.astype(float))
    thr = 2 * imax
    s0, s1 = 16 * o, 16 * (o + DUR)
    bad = np.nonzero(d[s0:s1] > thr)[0]
    if len(bad) == 0:
        return 0, 0
    mid = (s1 - s0) // 2
    return int(bad[bad < mid].max() + 1) if (bad < mid).any() else 0, int((s1 - s0) - bad[bad >= mid].min()) if (bad >= mid).any() else 0


def main():
    fc = 2000.0
    span = 600.0
    freqs = [fc - span / 2 + span * k / 5 for k in range(6)]
    gains = [4000] * 6
    print(f"1. six tones {freqs[0]:.0f} .. {freqs[-1]:.0f} MHz (span {span:.0f} MHz), table gain 4000 each, "
          f"flat envelope, interior {DUR - 2 * SKIP} clocks")
    rows, (tab, A, B, o) = tone_errors(freqs, gains)
    print("   f (MHz)   |A|      error (dBc)  amplitude (dB)  phase (deg)")
    for f, amp, e, r, p in rows:
        print(f"   {f:8.1f}  {amp:7.1f}   {e:8.1f}     {r:+.4f}        {p:+.4f}")
    a, b, _ = interior(A, B, o)
    sa, fa = spurs(a, freqs)
    sb, fb_ = spurs(b, freqs)
    amp = rows[0][1]
    print(f"3. largest spur away from the tones: full-rate {sa:.1f} dBc at {fa:.1f} MHz; band-limited {sb:.1f} dBc "
          f"at {fb_:.1f} MHz")
    yd = np.abs(np.fft.rfft((b - a) * bh(len(a))))
    ya = np.abs(np.fft.rfft(a * bh(len(a))))
    print(f"   difference B - A: largest component {20 * np.log10(yd.max() / ya.max()):.1f} dBc at "
          f"{np.fft.rfftfreq(len(a), 1 / FS)[np.argmax(yd)]:.1f} MHz")
    imax = int(np.abs(b - a).max())
    e0, e1 = edges(A, B, o, imax)
    print(f"4. interior: |B - A| <= {imax} LSB per sample (tone amplitude {amp:.0f}); above twice that: the first "
          f"{e0} and the last {e1} samples of the pulse "
          f"({e0 / FS * 1e3:.1f} ns, {e1 / FS * 1e3:.1f} ns)")
    print("2. passband: tones at f_c -+ delta (f_c = 2000 MHz, gains 8000)")
    print("   delta (MHz)  error (dBc)  amplitude (dB)  phase (deg)   largest spur B (dBc)")
    for dm in (0, 50, 100, 200, 300, 350, 400, 430, 460, 500):
        r2, (tab2, A2, B2, o2) = tone_errors([fc - dm, fc + dm] if dm else [fc, fc], [8000, 8000] if dm else [8000, 0])
        a2, b2, _ = interior(A2, B2, o2)
        s2, f2 = spurs(b2, [fc - dm, fc + dm])
        worst = max(r2[: (2 if dm else 1)], key=lambda x: x[2])
        print(f"   {dm:6.0f}       {worst[2]:8.1f}     {worst[3]:+.4f}        {worst[4]:+.4f}       {s2:7.1f} at {f2:.0f} MHz")


def shaped():
    """Gaussian envelopes (sigma in ns, truncated at +-4 sigma, 64 clocks): rms of B - A over the
    whole pulse, dB below the rms of A, and the tone error from the DFT over the whole pulse."""
    fr = [1700.0 + 120 * k for k in range(6)]
    print("5. Gaussian envelope, the six tones of 1., gain 4000 each: rms(B - A) / rms(A) and the worst tone error")
    for sig in (1.0, 2.0, 4.0, 8.0, 14.0):
        n = np.arange(64 * 16)
        c = 64 * 8
        g = np.exp(-0.5 * ((n - c) / (sig * FS / 1e3)) ** 2)
        g[np.abs(n - c) > 4 * sig * FS / 1e3] = 0
        env = np.zeros((64, 16, 2), dtype=np.int64)
        env[:, :, 0] = np.round(32767 * g).reshape(64, 16)
        tab, A, B, o = run(fr, [4000] * 6, env=env, dur=64, NE=6)
        a, b = A[16 * o:16 * (o + 64)].astype(float), B[16 * o:16 * (o + 64)].astype(float)
        r = 20 * np.log10(np.sqrt(np.mean((b - a) ** 2)) / np.sqrt(np.mean(a ** 2)))
        n0 = 16 * (o + T0)
        worst = max(20 * np.log10(abs(tone_dft(b, n0, tab.pinc[0][k]) - tone_dft(a, n0, tab.pinc[0][k])) /
                                  abs(tone_dft(a, n0, tab.pinc[0][k]))) for k in range(6))
        print(f"   sigma {sig:5.1f} ns: rms difference {r:6.1f} dB, worst tone {worst:6.1f} dBc")


if __name__ == "__main__":
    main()
    shaped()
