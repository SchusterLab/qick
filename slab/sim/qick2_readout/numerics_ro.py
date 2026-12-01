"""Numerics of the QICK II readout (ro_model.py) against an ideal float demodulator and
against today's dynamic readout (axis_dyn_readout_v1 + axis_avg_buffer). numpy only.

Run:  python numerics_ro.py      (prints the tables quoted in slab/notes/qick2-readout.md;
                                   output kept in numerics_output.txt)

Today's chain, modelled from its RTL and core settings (not bit-exact: two Xilinx cores):
  DDS      round(32767 cos), round(32767 sin) of the 32-bit phase (idealised DDS Compiler,
           96 dB SFDR configured)            down_conversion.v: dds_compiler_0
  product  floor((x * dds + 2^15) / 2^16), I = x cos, Q = x sin   (down_conversion.v:206-213)
           i.e. x * exp(+j theta): today's result is the conjugate of the usual one
  FIR      120 symmetric taps (fir.coe), decimation 8, output = MSBs of the 35-bit
           accumulator (>> 19), rounded to nearest (fir_compiler_0.xci)
  average  sum of the window's decimated samples (avg.sv)
"""
import os
import re
import sys

import numpy as np

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import ro_model as rm  # noqa: E402

FS = 2457.6e6           # ADC rate of today's ZCU216 lab build
FCLK = FS / 8
rng = np.random.default_rng(5)
FIR = np.array([int(v) for v in re.findall(
    r'-?\d+', open(os.path.join(here, '../../../firmware/ip/axis_dyn_readout_v1/src/fir.coe')).read().split('CoefData')[1])],
    dtype=np.int64)


# ------------------------------------------------------------------ today's chain
def today(x, n0, pinc, phase, nout, dphase=0):
    """x: real samples (1-D) starting at absolute sample n0; window = nout decimated
    outputs whose last tap ends inside x. Returns the averaged I + jQ (complex int)."""
    n = n0 + np.arange(len(x), dtype=np.int64)
    th = ((pinc * (n & 0xFFFFFFFF) + phase) & 0xFFFFFFFF) * (2 * np.pi / 2**32)
    c = np.round(32767 * np.cos(th)).astype(np.int64)
    s = np.round(32767 * np.sin(th)).astype(np.int64)
    vI = (x * c + 2**15) >> 16
    vQ = (x * s + 2**15) >> 16
    out = []
    for comp in (vI, vQ):
        acc = np.convolve(comp, FIR)[len(FIR) - 1:len(x)]       # full overlap only
        acc = acc[dphase::8][:nout]
        q = acc / 2**19
        r = np.where(np.abs(q - np.trunc(q)) == 0.5, np.trunc(q), np.round(q)).astype(np.int64)
        out.append(r)
    return complex(out[0].sum(), out[1].sum())


def today_window_weights(nout):
    """Weight each input sample gets in today's averaged result (FIR x boxcar), in units
    of the DC gain: w(n) = sum over the window's outputs m of h[8m + 119 - n]."""
    w = np.zeros(8 * nout + len(FIR))
    for m in range(nout):
        w[8 * m:8 * m + len(FIR)] += FIR[::-1]
    return w / FIR.sum()


# ------------------------------------------------------------------ helpers
def tone(nsamp, f_over_fs, amp, ph, n0=0, cplx=False):
    n = n0 + np.arange(nsamp)
    if cplx:
        return amp * np.exp(1j * (2 * np.pi * f_over_fs * n + ph))
    return amp * np.cos(2 * np.pi * f_over_fs * n + ph)


def quant(v):
    return np.clip(np.round(v), -32768, 32767).astype(np.int64)


def words(xs, L, cplx):
    if cplx:
        return np.stack([quant(xs.real), quant(xs.imag)], axis=-1).reshape(-1, L, 2)
    return quant(xs).reshape(-1, L)


def error_budget(cfg, nwin=300, weights=False, amp=(1000, 30000), sigma=3.0):
    """Model against the float reference on the same quantised input (tone + Gaussian
    noise of sigma LSB). Returns the error split into a part proportional to the signal
    (complex ratio model/reference - 1: gain and phase) and the rest, in result LSB, with
    the rounding prediction sqrt(clocks/12) per component (twice that with weights)."""
    L = cfg.L
    ratio, add, pred = [], [], []
    wmem = [0] * (1 << cfg.NW)
    if weights:   # a smooth complex weight of modulus ~0.7..1 so the result stays large
        k = np.arange(1 << cfg.NW)
        wv = 32767 * (0.85 + 0.15 * np.cos(k / 37.0)) * np.exp(1j * k / 23.0)
        wmem = [int(round(v.real)) & 0xFFFF | ((int(round(v.imag)) & 0xFFFF) << 16) for v in wv]
    for _ in range(nwin):
        nclk = int(rng.integers(4, 400))
        nm1 = nclk * L - 1 - int(rng.integers(0, L))
        pinc = int(rng.integers(0, 1 << 32))
        rec = dict(sub=0, nm1=nm1, pinc=pinc, phase=int(rng.integers(0, 1 << 32)),
                   wen=int(weights), waddr=int(rng.integers(0, 1 << cfg.NW)))
        T0 = int(rng.integers(0, 1 << 40))
        f = pinc / 2**32 + rng.normal(0, 2e-4)
        a = rng.uniform(*amp) * (0.7 if cfg.CPLX else 1)
        xs = tone(nclk * L, f, a, rng.uniform(0, 2 * np.pi), n0=L * T0, cplx=bool(cfg.CPLX))
        xs = xs + rng.normal(0, sigma, xs.shape) + (1j * rng.normal(0, sigma, xs.shape) if cfg.CPLX else 0)
        xw = words(xs, L, cfg.CPLX)
        I, Q, _ = rm.integrate(xw, T0, rec, wmem, cfg)
        ref = rm.ideal(xw, T0, rec, wmem, cfg)
        ratio.append(complex(I, Q) / ref)
        # the same window with the tone removed: what is left is rounding
        pred.append(np.sqrt(nclk / 12 * (2 if weights else 1)))
    ratio = np.array(ratio)
    g = np.abs(ratio) - 1
    ph = np.angle(ratio)
    return dict(gain_mean=float(g.mean()), gain_std=float(g.std()), gain_max=float(np.abs(g).max()),
                ph_mean=float(ph.mean()), ph_std=float(ph.std()), ph_max=float(np.abs(ph).max()))


def additive_budget(cfg, nwin=300, weights=False):
    """Noise-only input: model - reference, in result LSB per component, against the
    rounding prediction sqrt(clocks/12) (weights: sqrt(clocks/12 (|w|^2 + 1)))."""
    L = cfg.L
    wmem = [0] * (1 << cfg.NW)
    if weights:
        wv = rng.integers(-32768, 32768, (1 << cfg.NW, 2))
        wmem = [int(a & 0xFFFF) | (int(b & 0xFFFF) << 16) for a, b in wv]
    e, p = [], []
    for _ in range(nwin):
        nclk = int(rng.integers(4, 400))
        rec = dict(sub=0, nm1=nclk * L - 1, pinc=int(rng.integers(0, 1 << 32)),
                   phase=int(rng.integers(0, 1 << 32)), wen=int(weights),
                   waddr=int(rng.integers(0, 1 << cfg.NW)))
        T0 = int(rng.integers(0, 1 << 40))
        xs = rng.normal(0, 25, nclk * L) + (1j * rng.normal(0, 25, nclk * L) if cfg.CPLX else 0)
        xw = words(xs, L, cfg.CPLX)
        I, Q, _ = rm.integrate(xw, T0, rec, wmem, cfg)
        ref = rm.ideal(xw, T0, rec, wmem, cfg)
        e += [I - ref.real, Q - ref.imag]
        p.append(nclk)
    e = np.array(e)
    ncl = np.repeat(np.array(p), 2)
    w2 = (2 / 3) if weights else 0.0          # mean |w|^2 of uniform random 16-bit weights
    z = e / np.sqrt(ncl / 12 * (1 + w2))
    return dict(rms_norm=float(np.sqrt((z ** 2).mean())), bias=float(e.mean()), max=float(np.abs(e).max()))


def lo_spur(npts=1 << 16, trials=6):
    """Largest spectral line of the LO error exp_model - exp_exact, dBc (one tone)."""
    worst = -300
    for _ in range(trials):
        k = int(rng.integers(1, npts // 2)) | 1
        pinc = k * (2**32 // npts)
        th = (pinc * np.arange(npts, dtype=np.int64) + int(rng.integers(0, 1 << 32))) & 0xFFFFFFFF
        c, s = rm.carrier(th)
        e = (c - 1j * s) / rm.LO_AMP - np.exp(-1j * th * 2 * np.pi / 2**32)
        E = np.abs(np.fft.fft(e)) / npts
        worst = max(worst, 20 * np.log10(E.max()))
    return worst


def response(nsamp, delta_over_fs, fir=False, ngrid=64):
    """Worst-case |response| (relative to an on-frequency tone) of a boxcar window of nsamp
    samples to a tone at offset delta, maximised over the offset within +-1/(2 T) (the
    sinc's lobe) so that it does not depend on where the nulls fall."""
    worst = 0
    for d in delta_over_fs + (np.arange(ngrid) / ngrid - 0.5) / nsamp:
        if not fir:
            n = np.arange(nsamp)
            r = abs(np.exp(2j * np.pi * d * n).sum()) / nsamp
        else:
            nout = nsamp // 8
            w = today_window_weights(nout)
            n = np.arange(len(w))
            r = abs((w * np.exp(2j * np.pi * d * n)).sum()) / w.sum()
        worst = max(worst, r)
    return 20 * np.log10(max(worst, 1e-15))


def main():
    out = []
    p = out.append
    p("QICK II readout numerics (ro_model.py), against an ideal float demodulator and today's chain\n")
    p("1. Error budget: model against the float reference (exact exp(-j theta), no rounding)")
    p("   on the same quantised input; 300 random windows of 4..400 clocks per row, random")
    p("   frequency, phase and start time.")
    p("   (a) proportional part, tone of 1000..30000 LSB + noise: model / reference - 1")
    for name, cfg, w in [("A  L=8 real, boxcar", rm.Cfg(L=8, CPLX=0), False),
                         ("A  L=8 real, weights", rm.Cfg(L=8, CPLX=0), True),
                         ("B  L=1 complex, boxcar", rm.Cfg(L=1, CPLX=1), False),
                         ("B  L=1 complex, weights", rm.Cfg(L=1, CPLX=1), True)]:
        r = error_budget(cfg, weights=w)
        p(f"   {name:26s} gain {r['gain_mean'] * 1e6:+6.2f} ppm (std {r['gain_std'] * 1e6:5.2f}, max {r['gain_max'] * 1e6:5.2f}),"
          f" phase {r['ph_mean'] * 1e6:+6.2f} urad (std {r['ph_std'] * 1e6:5.2f}, max {r['ph_max'] * 1e6:5.2f})")
    p("   (b) additive part, noise-only input (25 LSB rms): error / rounding prediction")
    p("       sqrt(clocks/12) per component (with weights: sqrt(clocks/12 (1 + |w|^2)))")
    for name, cfg, w in [("A  L=8 real, boxcar", rm.Cfg(L=8, CPLX=0), False),
                         ("A  L=8 real, weights", rm.Cfg(L=8, CPLX=0), True),
                         ("B  L=1 complex, boxcar", rm.Cfg(L=1, CPLX=1), False),
                         ("B  L=1 complex, weights", rm.Cfg(L=1, CPLX=1), True)]:
        r = additive_budget(cfg, weights=w)
        p(f"   {name:26s} rms / prediction {r['rms_norm']:.3f}, mean {r['bias']:+.3f} LSB, max {r['max']:.1f} LSB")
    p("   For scale: one result LSB is 1/64 of an ADC LSB x sample; the ADC's own noise")
    p("   (about 25 LSB rms per sample on this ADC, NSD near -150 dBFS/Hz, an estimate)")
    p("   gives sqrt(N/2) x 25 x 64 per component, e.g. 6.3e4 result LSB for a 1 us window.")
    p(f"\n2. LO error spectrum (table + Taylor, 18 bit): largest line {lo_spur():.1f} dBc")

    # today's gain and phase convention
    p("\n3. Today's chain against the model, a tone near the LO frequency, 1 us window")
    L = 8
    cfg = rm.Cfg(L=8, CPLX=0, W=0)
    nclk = 307
    pinc = int(0.0812 * 2**32)
    T0 = 1000
    ratios = []
    for k in range(8):
        ph = rng.uniform(0, 2 * np.pi)
        dlt = rng.uniform(-2e-4, 2e-4)
        xs = tone(nclk * L + 400, pinc / 2**32 + dlt, 20000, ph, n0=L * T0)
        xw = words(xs[:nclk * L], L, 0)
        rec = dict(sub=0, nm1=nclk * L - 1, pinc=pinc, phase=0, wen=0, waddr=0)
        I, Q, _ = rm.integrate(xw, T0, rec, [0], cfg)
        # today's: nclk outputs whose taps span the window +- 60 samples (centred like ours)
        xx = np.r_[quant(tone(60, pinc / 2**32 + dlt, 20000, ph, n0=L * T0 - 60)), quant(xs)]
        td = today(xx, L * T0 - 60, pinc, 0, nclk)
        ratios.append(np.conj(td) / complex(I, Q))
    ratios = np.array(ratios)
    p(f"   today / conj(model): |ratio| {np.abs(ratios).mean():.6f} (spread {np.abs(ratios).std():.1e}),"
      f" phase {np.degrees(np.angle(ratios)).mean():+.3f} deg (spread {np.degrees(np.angle(ratios)).std():.3f})")
    p(f"   i.e. today's I + jQ = {np.abs(ratios).mean():.6f} x conj(model) for the same window;"
      f" model gain 64 x A/2 per sample, today's {64 * np.abs(ratios).mean():.4f} x A/2 per sample")
    w = today_window_weights(nclk)
    p(f"   today's effective window: {len(w)} input samples for {8 * nclk} nominal (FIR span"
      f" 119 samples = {119 / FS * 1e9:.1f} ns added, half on each side)")

    p("\n4. Rejection of a tone at offset delta from the window frequency (boxcar window,")
    p("   worst case over +-1/(2T) around delta), dB; today = window x FIR at 2457.6 MS/s")
    p("   offset (MHz)     " + "".join(f"{d:>9.0f}" for d in [3, 10, 30, 100, 150, 300, 600, 1000]))
    for T, nsamp in [("100 ns", 246), ("1 us", 2458)]:
        a = [response(nsamp, d * 1e6 / FS) for d in [3, 10, 30, 100, 150, 300, 600, 1000]]
        b = [response(nsamp // 8 * 8, d * 1e6 / FS, fir=True) for d in [3, 10, 30, 100, 150, 300, 600, 1000]]
        p(f"   {T:6s} model      " + "".join(f"{v:9.1f}" for v in a))
        p(f"   {T:6s} today      " + "".join(f"{v:9.1f}" for v in b))
    p("   The image of a real input (at 2 f from the window frequency f) is rejected as a")
    p("   tone at offset 2f: e.g. f = 50 MHz -> row 100; f = 500 MHz -> 1000 MHz.")

    p("\n5. Weights shape the window (candidate B, 307.2 MS/s complex, 1 us): neighbour tone")
    p("   at offset delta, worst case over +-1/(2T), dB")
    nsamp = 307
    offs = [5, 10, 20, 50]
    hann_edge = 16                      # 52 ns cosine ramps at both ends
    wv = np.ones(nsamp)
    r = 0.5 - 0.5 * np.cos(np.pi * np.arange(hann_edge) / hann_edge)
    wv[:hann_edge] = r; wv[-hann_edge:] = r[::-1]
    for name, ww in [("boxcar", np.ones(nsamp)), ("52 ns cosine ramps", wv), ("Hann", np.hanning(nsamp))]:
        vals = []
        for d in offs:
            worst = 0
            for dd in d * 1e6 / FCLK + (np.arange(64) / 64 - 0.5) / nsamp:
                worst = max(worst, abs((ww * np.exp(2j * np.pi * dd * np.arange(nsamp))).sum()) / ww.sum())
            vals.append(20 * np.log10(worst))
        p(f"   {name:20s}" + "".join(f"  {d:>3d} MHz {v:7.1f}" for d, v in zip(offs, vals)))

    p("\n6. Candidate A with weights: one weight per clock (8 samples), so the window's")
    p("   response repeats every 307.2 MHz, attenuated only by the 8-sample sum (nulls at")
    p("   multiples of 307.2 MHz). 1 us window, worst case over +-1/(2T), dB. The CIC-2 row")
    p("   is an option (not built): the lane sum replaced by a 16-sample triangle (lanes of")
    p("   this and the previous clock, integer weights 1..8, adders only)")
    offs = [10, 50, 150, 290, 302, 312, 600, 609, 1000]
    nclk = 307
    hw = np.hanning(nclk)
    for name, ww, cic in [("boxcar", np.ones(nclk), 1), ("Hann weights", hw, 1), ("Hann + CIC-2", hw, 2)]:
        vals = []
        for d in offs:
            worst = 0
            for dd in d * 1e6 / FS + (np.arange(48) / 48 - 0.5) / (8 * nclk):
                lane = np.exp(2j * np.pi * dd * np.arange(8)).sum() / 8
                clk = (ww * np.exp(2j * np.pi * dd * 8 * np.arange(nclk))).sum() / ww.sum()
                worst = max(worst, abs(clk) * abs(lane) ** cic)
            vals.append(20 * np.log10(worst))
        p(f"   {name:14s}" + "".join(f" {d:>5d}:{v:6.1f}" for d, v in zip(offs, vals)))
    txt = "\n".join(out)
    print(txt)
    with open(os.path.join(here, "numerics_output.txt"), "w") as f:
        f.write(txt + "\n")


if __name__ == "__main__":
    main()
