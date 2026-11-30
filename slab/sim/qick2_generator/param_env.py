"""Parametric envelopes from candidate B's gain ramps (no envelope memory).

A pulse is a gapless chain of pulse starts (SR = 1, RAMPS = 1), all with outsel 1 (carrier
only, x = round(32767 c, 17); or, on a baseband channel, x = 1.0) and the same frequency
and phase, each a linear gain ramp from knot k to knot k + 1:
    segment k: start S_k, dur N_k = S_{k+1} - S_k, gain g_k, grate = ceil((g_{k+1} - g_k) R / N_k)
so that floor((g_k R + grate n) / R) runs monotonically from g_k (n = 0) to g_{k+1} at
n = N_k (the next segment's first sample) and never passes it (gen_model.ramp_rate_landing).

    python param_env.py model          chain properties against gen_model (no simulator)
    python param_env.py spectra        leakage of N-segment envelopes against the sampled shapes
    python param_env.py rtl WORKDIR    the same chains through cand_gen.sv in xsim (full, bb)

Printed output is quoted in slab/notes/qick2-generator.md, section 11.
"""
import os, sys, subprocess
import numpy as np
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import gen_model as gm
import numerics as m

L, R = 16, gm.R
FS = 9.58464e9                       # DAC samples per second (16 x 599.04 MHz)
GMAX = 32767


# ---------------------------------------------------------------- chains
def pwl_gains(knots_t, knots_g):
    """Integer gain sequence the hardware plays for knots (sample times, gains), and the
    segment list [(start, dur, g, grate)]."""
    segs, out = [], []
    for k in range(len(knots_t) - 1):
        a, b = int(knots_t[k]), int(knots_t[k + 1])
        g0, g1 = int(knots_g[k]), int(knots_g[k + 1])
        n = b - a
        gr = gm.ramp_rate_landing(g0, g1, n)
        segs.append((a, n, g0, gr))
        out.extend((g0 * R + gr * np.arange(n, dtype=object)) // R)
    return np.array(out, dtype=np.int64), segs


def knots_for(shape, nsamp, nseg, place="uniform"):
    """Knots of an nseg-segment interpolant of shape(u), u in [0, 1] over nsamp samples.
    place = 'uniform' or 'curv' (density ~ |f''|^(1/2), the L-inf optimal spacing)."""
    if place == "uniform":
        u = np.linspace(0, 1, nseg + 1)
    else:
        uu = np.linspace(0, 1, 4001)
        f = shape(uu)
        d2 = np.abs(np.gradient(np.gradient(f, uu), uu)) ** 0.5 + 1e-3 * np.abs(f).max()
        c = np.concatenate([[0], np.cumsum((d2[1:] + d2[:-1]) / 2)]); c /= c[-1]
        u = np.interp(np.linspace(0, 1, nseg + 1), c, uu)
    t = np.round(u * nsamp).astype(int)
    t = np.unique(t)
    return t, np.round(GMAX * shape(t / nsamp)).astype(int)


def gauss(nsig=4):
    s = 1.0 / nsig
    base = np.exp(-0.5 * (0.5 / s) ** 2)
    return lambda u: np.clip((np.exp(-0.5 * ((u - 0.5) / s) ** 2) - base) / (1 - base), 0, 1)


def cosine(u):
    return 0.5 * (1 - np.cos(2 * np.pi * u))


def one_per_clock(st, kt, kg):
    """Drop interior knots whose segment would start in the same clock as the previous
    start (the generator takes one start per clock); the end knot is kept, and the end entry
    must also fall in a later clock than the last segment start."""
    kt, kg = list(kt), list(kg)
    ot, og = [kt[0]], [kg[0]]
    for t, g in zip(kt[1:], kg[1:]):
        if (st + t) // L > (st + ot[-1]) // L:
            ot.append(t); og.append(g)
    if ot[-1] != kt[-1]:
        ot[-1], og[-1] = kt[-1], kg[-1]
    return ot, og


def chain_entries(start, knots_t, knots_g, pinc, phase, outsel=1, dc=0, hold=0):
    """gen_model pulses (k, sub, p) for one chain starting at absolute sample start."""
    _, segs = pwl_gains(knots_t, knots_g)
    out = []
    for a, n, g0, gr in segs:
        s = start + a
        out.append((s // L, s % L, dict(pinc=pinc, phase=phase, gain=g0, grate=gr, frate=0,
                                        dc=dc, addr=0, dur=n, outsel=outsel, hold=hold, toframe=0)))
    # one more 1-sample entry holding the last knot (the chain's end value; 0 for a pulse)
    s = start + int(knots_t[-1])
    out.append((s // L, s % L, dict(pinc=pinc, phase=phase, gain=int(knots_g[-1]), grate=0,
                                    frate=0, dc=dc, addr=0, dur=1, outsel=outsel, hold=hold,
                                    toframe=0)))
    return out


def schedule(rng):
    """A schedule of chains: flat-top with linear edges (3 entries), Gaussian and cosine
    pulses with 2-16 uniform or curvature-placed segments, a chain of very short segments
    (1-5 samples, crossing clock boundaries), negative and full-scale knots."""
    chains, c = [], 4 * L
    def add(kt, kg, **kw):
        nonlocal c
        p = dict(pinc=int(rng.integers(0, 1 << 32)), phase=int(rng.integers(0, 1 << 32)))
        p.update(kw)
        st = c + int(rng.integers(0, L))
        kt, kg = one_per_clock(st, kt, kg)
        chains.append((st, np.array(kt), np.array(kg), p))
        c = (st + int(kt[-1])) // L * L + 3 * L
    # flat-top, linear edges: 0 -> A over 24 samples, hold 150, A -> 0 over 24 (3 entries + end)
    add([0, 24, 174, 198], [0, 30000, 30000, 0])
    add([0, 7, 300, 307], [0, -32768, -32768, 0])
    for shape, nm in ((gauss(), "gauss"), (cosine, "cos")):
        for nseg in (2, 4, 8, 16):
            for place in ("uniform", "curv"):
                kt, kg = knots_for(shape, int(rng.integers(96, 384)), nseg, place)
                add(kt, kg)
    # short segments: 1..5 samples each, random knots (one start per clock: lengths chosen
    # so that consecutive starts fall in different clocks)
    st = c + 13; kt = [0]; t = st
    while len(kt) < 25:
        n = int(rng.integers(1, 6))
        if (t + n) // L == t // L:
            n = L - t % L + int(rng.integers(0, 3))
        t += n; kt.append(t - st)
    kg = [0] + [int(rng.integers(-32768, 32768)) for _ in range(len(kt) - 2)] + [0]
    p = dict(pinc=int(rng.integers(0, 1 << 32)), phase=int(rng.integers(0, 1 << 32)))
    chains.append((st, np.array(kt), np.array(kg), p)); c = (st + kt[-1]) // L * L + 3 * L
    return chains, c // L + 4


def build(chains):
    pulses = []
    for st, kt, kg, p in chains:
        pulses += chain_entries(st, kt, kg, p["pinc"], p["phase"])
    pulses.sort(key=lambda e: (e[0], e[1]))
    ks = [e[0] for e in pulses]
    assert len(ks) == len(set(ks)), "two starts in one clock"
    return pulses


def reference(chains, K, bb):
    """Independent closed form: one carrier from absolute time (as a single long pulse) times
    the piecewise-linear integer gain; zero outside the chains (the chain ends on gain 0)."""
    y = np.zeros(K * L, dtype=np.int64)
    for st, kt, kg, p in chains:
        g, _ = pwl_gains(kt, kg)
        g = np.concatenate([g, [kg[-1]]])
        i = st + np.arange(len(g))
        if bb:
            x = np.full(len(g), 32768, dtype=np.int64)
        else:
            th = ((p["pinc"] * i.astype(object) + p["phase"]) % (1 << 32)).astype(np.int64)
            cc, _ = m.cand_rtl_carrier(th)
            x = (cc.astype(np.int64) * 32767 + 65536) >> 17
        y[i] = np.clip(((x * g + 16384) >> 15), -32768, 32767)
    return y.reshape(K, L)


def check_model():
    rng = np.random.default_rng(5)
    chains, K = schedule(rng)
    pulses = build(chains)
    env = rng.integers(-32768, 32768, (1 << 12, L, 2))          # never used by outsel 1
    nseg = len(pulses)
    print(f"{len(chains)} chains, {nseg} pulse starts, {K} clocks")
    for bb in (0, 1):
        cfg = dict(SR=1, RAMPS=1, BB=bb, HALF=0)
        y, _ = gm.expected(pulses, K, env, 12, cfg)
        y0, _ = gm.expected(pulses, K, np.zeros_like(env), 12, cfg)
        ref = reference(chains, K, bb)
        land = 0; nk = 0
        for st, kt, kg, p in chains:
            g, _ = pwl_gains(kt, kg)
            g = np.concatenate([g, [kg[-1]]])
            nk += len(kt); land += int(all(g[t] == v for t, v in zip(kt, kg)))
            assert (np.diff(np.sign(np.diff(g))) != 0).sum() <= 2 * len(kt)
        print(f"  {'bb ' if bb else 'carrier'}: model = closed form (one carrier from absolute time "
              f"x piecewise-linear gain): {bool((y == ref).all())}; independent of envelope "
              f"memory: {bool((y == y0).all())}; chains landing exactly on every knot: "
              f"{land}/{len(chains)} ({nk} knots)")
    return chains, pulses, K


# ---------------------------------------------------------------- spectra
def spec(x, nfft):
    X = np.abs(np.fft.rfft(x, nfft))
    return X


def leak_table():
    """Per shape and length: max |error| (time, FS) and error spectrum peak relative to the
    pulse's spectral peak, worst over all frequencies, for N segments; and the level at
    offsets 100/200/300 MHz from the carrier (envelope spectrum) against the ideal shape."""
    nfft = 1 << 18
    f = np.fft.rfftfreq(nfft, 1 / FS)
    rows = []
    cases = [("gauss 4sig", gauss(), 10e-9), ("gauss 4sig", gauss(), 20e-9), ("gauss 4sig", gauss(), 40e-9),
             ("cosine", cosine, 10e-9), ("cosine", cosine, 20e-9), ("cosine", cosine, 40e-9)]
    print("shape        T(ns) N  place    max|err| FS   err-spectrum peak dBc   ideal/PWL level dBc at 100 / 200 / 300 MHz")
    for nm, shape, T in cases:
        ns = int(round(T * FS))
        ideal = np.round(GMAX * shape(np.arange(ns + 1) / ns)).astype(np.int64)
        I = spec(ideal, nfft); ref = I.max()
        lv = lambda X, fo: 20 * np.log10(X[np.argmin(np.abs(f - fo))] / ref + 1e-30)
        for nseg in (2, 4, 8, 16, 32):
            for place in ("uniform", "curv"):
                kt, kg = knots_for(shape, ns, nseg, place)
                g, _ = pwl_gains(kt, kg); g = np.concatenate([g, [kg[-1]]])
                E = spec(g - ideal, nfft); P = spec(g, nfft)
                rows.append((nm, T, nseg, place))
                feas = "" if nseg <= ns // L + 1 else "*"
                print(f"{nm:11s} {T*1e9:5.0f} {nseg:2d}{feas:1s} {place:7s}  {np.abs(g-ideal).max()/GMAX:9.2e}   "
                      f"{20*np.log10(E.max()/ref):8.1f}             "
                      + " / ".join(f"{lv(I,fo):6.1f}|{lv(P,fo):6.1f}" for fo in (100e6, 200e6, 300e6)))
    # flat-top with raised-cosine edges, edge 100 ns and 1 us, plateau 200 ns
    print("\nflat-top (plateau 200 ns), raised-cosine edges against N-segment linear edges (each edge N segments)")
    print("edge    N  place    max|err| FS   err-spectrum peak dBc   1st sidelobe region level dBc ideal|PWL (f > 2/edge)")
    for Te in (100e-9, 1e-6):
        ne = int(round(Te * FS)); npl = int(round(200e-9 * FS))
        rise = lambda u: 0.5 * (1 - np.cos(np.pi * u))
        def full(gr):
            return np.concatenate([gr, np.full(npl, gr[-1]), gr[::-1]])
        ideal_e = np.round(GMAX * rise(np.arange(ne + 1) / ne)).astype(np.int64)
        ideal = full(ideal_e); I = spec(ideal, nfft); ref = I.max()
        band = f > 2 / Te
        for nseg in (1, 2, 4, 8, 16):
            for place in ("uniform", "curv"):
                kt, kg = knots_for(rise, ne, nseg, place)
                g, _ = pwl_gains(kt, kg); g = np.concatenate([g, [kg[-1]]])
                pw = full(g); E = spec(pw - ideal, nfft); P = spec(pw, nfft)
                print(f"{Te*1e9:5.0f} {nseg:3d}  {place:7s}  {np.abs(pw-ideal).max()/GMAX:9.2e}   "
                      f"{20*np.log10(E.max()/ref):8.1f}             "
                      f"{20*np.log10(I[band].max()/ref):6.1f}|{20*np.log10(P[band].max()/ref):6.1f}")
    # DRAG: I Gaussian, Q = -beta dI/dt; piecewise-linear I gives piecewise-constant Q (what a
    # linear ramp of I implies); piecewise-quadratic I gives piecewise-linear Q (section 11.3)
    print("\nDRAG, Gaussian 4 sigma, 20 ns, beta = 0.5 ns: complex envelope error (FS) and error-spectrum peak (dBc),")
    print("for I piecewise linear / Q piecewise constant (slopes of I), and I piecewise quadratic / Q piecewise linear")
    T = 20e-9; ns = int(round(T * FS)); beta = 0.5e-9 * FS          # beta in samples
    sh = gauss(); u = np.arange(ns + 1) / ns
    Ii = GMAX * sh(u); Qi = -beta * np.gradient(Ii)
    ideal = np.round(Ii) + 1j * np.round(Qi); ref = spec(ideal.real, nfft).max()
    for nseg in (4, 8, 16, 32):
        kt = np.unique(np.round(np.linspace(0, ns, nseg + 1)).astype(int))
        # linear I through knots; Q = -beta * slope (piecewise constant)
        Il = np.interp(np.arange(ns + 1), kt, Ii[kt]); sl = np.diff(Ii[kt]) / np.diff(kt)
        Ql = -beta * sl[np.clip(np.searchsorted(kt, np.arange(ns + 1), side="right") - 1, 0, len(sl) - 1)]
        # quadratic I: per segment, the parabola through both knots and the midpoint; Q its derivative
        Iq = np.zeros(ns + 1); Qq = np.zeros(ns + 1)
        for a, b in zip(kt[:-1], kt[1:]):
            mid = (a + b) / 2; xs = np.array([a, mid, b]); ys = np.interp(xs, np.arange(ns + 1), Ii)
            ys[1] = GMAX * sh(mid / ns)
            cf = np.polyfit(xs - a, ys, 2); n = np.arange(a, b + 1) - a
            Iq[a:b + 1] = np.polyval(cf, n); Qq[a:b + 1] = -beta * np.polyval(np.polyder(cf), n)
        for nm, Iv, Qv in (("lin/const", Il, Ql), ("quad/lin", Iq, Qq)):
            z = np.round(Iv) + 1j * np.round(Qv); e = z - ideal
            E = np.abs(np.fft.fft(e, nfft))
            print(f"  N {nseg:2d} {nm:9s}: max|err| {np.abs(e).max()/GMAX:8.2e} FS, err-spectrum peak "
                  f"{20*np.log10(E.max()/ref):7.1f} dBc")


# ---------------------------------------------------------------- RTL
def check_rtl(work):
    chains, pulses, K = check_model()
    NT, NE, NC = 9, 12, K + 10
    assert len(pulses) <= 1 << NT
    rng = np.random.default_rng(6)
    u = lambda x, b: int(x) & ((1 << b) - 1)
    os.makedirs(work, exist_ok=True)
    with open(f"{work}/tab.hex", "w") as fh:
        for i in range(1 << NT):
            w = 0
            if i < len(pulses):
                p = pulses[i][2]
                w = (u(p["pinc"], 32) | u(p["phase"], 32) << 32 | u(p["gain"], 16) << 64 |
                     u(p["addr"], 16) << 80 | u(p["dur"], 21) << 96 | u(p["dc"], 16) << 128 |
                     p["outsel"] << 144 | p["hold"] << 146 | p["toframe"] << 147 |
                     u(p["frate"], 48) << 148 | u(p["grate"], 32) << 196)
            fh.write(f"{w:064x}\n")
    env = rng.integers(-32768, 32768, (1 << NE, L, 2))           # random: must not matter
    with open(f"{work}/env.hex", "w") as fh:
        for a in range(1 << NE):
            w = 0
            for j in range(L):
                w |= (u(env[a, j, 1], 16) << (32 * j + 16)) | (u(env[a, j, 0], 16) << (32 * j))
            fh.write(f"{w:0{L*8}x}\n")
    byc = {e[0]: (i, e[1]) for i, e in enumerate(pulses)}
    with open(f"{work}/sched.hex", "w") as fh:
        for n in range(NC):
            fh.write(f"{(1 << (NT + 4)) | (byc[n][1] << NT) | byc[n][0]:04x}\n" if n in byc else "0000\n")
    ip = os.path.normpath(f"{here}/../../../firmware/ip/axis_sg_b_v1/src")
    srcs = [f"{here}/cand_gen.sv", f"{ip}/cand_gen_core.sv", f"{ip}/cand_gen_pkg.sv", f"{here}/tb_cand_gen.sv"]
    ok = True
    for nm, bb in (("full", 0), ("bb", 1)):
        d = f"{work}/{nm}"; os.makedirs(d, exist_ok=True)
        for s in srcs + [f"{work}/tab.hex", f"{work}/env.hex", f"{work}/sched.hex"]:
            subprocess.run(["cp", s, d], check=True)
        gen = " ".join(f"-generic_top {k}={v}" for k, v in dict(SR=1, RAMPS=1, BB=bb, COMPAT_HALF=0, NC=NC).items())
        script = (f"set -e; cd {d}; xvlog -sv cand_gen_pkg.sv cand_gen_core.sv cand_gen.sv tb_cand_gen.sv > xvlog.log; "
                  f"xelab -debug off {gen} tb_cand_gen -s tb > xelab.log; xsim tb -R > xsim.log")
        subprocess.run(["/opt/xilinx/vivado-shell", "bash", "-c", script], check=True)
        got = []
        for line in open(f"{d}/dout.hex"):
            w = 0 if ("x" in line.lower() or "z" in line.lower()) else int(line, 16)
            got.append([((w >> (16 * j)) & 0xffff) for j in range(L)])
        got = np.array(got, dtype=np.int64); got = np.where(got >= 32768, got - 65536, got)
        D = gm.LATENCY[nm]
        Kc = NC + 80
        y, _ = gm.expected(pulses, Kc, np.zeros((1 << NE, L, 2), dtype=np.int64), NE, dict(SR=1, RAMPS=1, BB=bb, HALF=0), 0)
        best = None
        for T0 in range(-6, 7):
            y, _ = gm.expected(pulses, Kc, np.zeros((1 << NE, L, 2), dtype=np.int64), NE,
                               dict(SR=1, RAMPS=1, BB=bb, HALF=0), T0)
            n = min(Kc - D, len(got) - D)
            okw = int((y[:n] == got[D:D + n]).all(axis=1).sum())
            if best is None or okw > best[0]: best = (okw, T0, y, n)
        okw, T0, y, n = best
        act = int((y[:n] != 0).any(axis=1).sum())
        good = okw == n
        ok &= good
        print(f"[{nm}] RTL (envelope memory random) against the model with a zero envelope, latency {D}: "
              f"{okw}/{n} words match ({act} non-zero), T0 {T0}: {'BIT-EXACT' if good else 'MISMATCH'}")
    print("PWL CHAINS BIT-EXACT" if ok else "MISMATCH")


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "model"
    if what == "model":
        check_model()
    elif what == "spectra":
        leak_table()
    elif what == "rtl":
        check_rtl(os.path.abspath(sys.argv[2]))
