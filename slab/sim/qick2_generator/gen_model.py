"""Sample-exact model of candidate B with the build options of cand_gen_core.sv:

  SR     sample-resolution start and duration: a pulse starts at sample sub of its clock
         and lasts dur samples; a start ends whatever is playing (one start per clock, so
         one pulse can end and the next begin inside the same clock, no gap, no overlap).
         SR = 0: pulses start on lane 0 and play whole clocks (ceil(dur / 16)).
  RAMPS  linear frequency and gain ramps from the pulse's start sample (player model
         convention, rf = 16 fractional bits, R = 2^16):
             phase(n) = floor(((phase0 R + f R n + frate tri(n)) mod 2^48) / R)
             gain(n)  = sat16(floor((g R + grate n) / R))
             phase0   = f t_abs + phase (mod 2^32),   tri(n) = n (n - 1) / 2
         and the ramp-end report q = floor((frate tri(dur) mod 2^48) / R) for pulses
         marked toFrame (the player adds it to the pulse's frame).
  GORD   order of the gain ramp with RAMPS (default 1 here; the RTL's default is 2):
         2: gain(n) = sat16(v >> 32),
            v = (g 2^32 + grate 2^16 n + d2 tri(n)) wrapped to 56-bit two's complement,
            d2 = gm 2^ge, gacc = {ge[4:0], gm[22:0] signed} (28 bits, pulse field "gacc").
         With gacc = 0 this equals order 1 while |grate n| < 2^38 (beyond, it may wrap).
  BB     baseband channel: no carrier; x = I (product, input), 1.0 (outsel dds: output =
         gain exactly), 0 (zero); idle samples hold the last sample.
  HALF   COMPAT_HALF: product path at half scale, as axis_signal_gen_v6.

Sample i (absolute, i = 16 * clock + lane) of pulse p (start S, n = i - S):
  carrier: theta = phase(n); (c, s) = numerics.cand_rtl_carrier(theta)
           outsel 0: x = round(c I - s Q, 17)  (18 with HALF);  1: x = round(c 32767, 17)
           2: x = I;  3: x = 0
  y = sat16(round(x * gain(n), 15) + dc)
Idle samples: the last active sample if that sample's pulse has hold set, else 0 (BB: hold).
"""
import numpy as np
import numerics as m

# Pipeline latency, clocks from a command at cand_gen.sv's input to its first output word,
# per build configuration (check_rtl.py measures it and compares). The core's carrier table
# has two extra registers since the in-design timing fix (address register at the RAM, fabric
# register after its output): +2 on every configuration. The envelope read latency (6 in the
# drop-in: 2 address registers, 3 URAM stages, 1 fabric register) is hidden in the pipeline.
# The axis_sg_b_v1 drop-in is LAT_VS_V6 = 2 clocks later than axis_signal_gen_v6.
LATENCY = {"base": 32, "half": 32, "sr": 35, "ramps": 34, "full": 37, "bb": 37,
           "ramps1": 34, "full1": 37, "bb1": 37}   # gain order 1 (GORD = 1): same latency
LAT_VS_V6 = 2

R = 1 << 16
M32, M48 = (1 << 32) - 1, (1 << 48) - 1
L = 16


GA2 = 56          # order-2 gain accumulator width (wraps), 32 fractional bits


def gacc_d2(gacc):
    """d2 (units 2^-32 of a gain LSB per sample^2) from the 28-bit gacc field."""
    m = gacc & 0x7FFFFF
    m -= (m >> 22) << 23
    return m << ((gacc >> 23) & 31)


def gain_o2(p, n):
    v = (p["gain"] << 32) + p["grate"] * (n << 16) + gacc_d2(p.get("gacc", 0)) * tri(n)
    v &= (1 << GA2) - 1
    v -= (v >> (GA2 - 1)) << GA2
    return sat16(v >> 32)


def tri(n):
    return n * (n - 1) // 2


def sat16(v):
    return max(-32768, min(32767, int(v)))


def phase_at(p, i, n, ramps=True):
    """Carrier phase (32 bits) of sample n of pulse p, absolute sample time i."""
    ph48 = (R * ((p["pinc"] * i + p["phase"]) & M32)) & M48
    if ramps:
        ph48 = (ph48 + p["frate"] * tri(n)) & M48
    return ph48 >> 16


def pulse_samples(p, i0, n, env, NE, cfg):
    """Outputs of pulse p (dict) for its samples n (array), the first at absolute sample i0+n."""
    n = np.asarray(n, dtype=object)
    out = []
    nwords = 1 << NE
    for k in n:
        k = int(k)
        i = i0 + k
        if cfg.get("RAMPS") and cfg.get("GORD", 1) == 2:
            g = gain_o2(p, k)
        elif cfg.get("RAMPS"):
            g = sat16((p["gain"] * R + p["grate"] * k) >> 16)
        else:
            g = p["gain"]
        w = (p["addr"] + k // L) % nwords
        I, Q = int(env[w, k % L, 0]), int(env[w, k % L, 1])
        os_ = p["outsel"]
        if cfg.get("BB"):
            x = {0: I, 1: 32768, 2: I, 3: 0}[os_]
        else:
            th = phase_at(p, i, k, cfg.get("RAMPS"))
            c, s = m.cand_rtl_carrier(np.array([th]))
            c, s = int(c[0]), int(s[0])
            if os_ == 0:
                x = (c * I - s * Q + (131072 if cfg.get("HALF") else 65536)) >> (18 if cfg.get("HALF") else 17)
            elif os_ == 1:
                x = (c * 32767 + 65536) >> 17
            elif os_ == 2:
                x = I
            else:
                x = 0
        out.append(sat16(((x * g + 16384) >> 15) + p["dc"]))
    return out


def expected(pulses, K, env, NE, cfg, T0=0):
    """pulses: list of (k, sub, p) with strictly increasing clocks k; p a dict with pinc, phase,
    gain, grate, frate, dc, addr (envelope word), dur (samples), outsel, hold, toframe.
    Returns a (K, 16) array (clock k, lane j is absolute sample 16 (k + T0) + j) and the
    list of ramp-end reports q in start order."""
    SR = cfg.get("SR", 0)
    y = np.zeros((K, L), dtype=np.int64)
    flat = y.reshape(-1)
    starts = []
    for k, sub, p in pulses:
        st = L * k + (sub if SR else 0)
        dur = p["dur"] if SR else -(-p["dur"] // L) * L
        starts.append((st, dur, p))
    last, hold = 0, False
    nxt = 0
    for idx, (st, dur, p) in enumerate(starts):
        end = st + dur
        if idx + 1 < len(starts):
            end = min(end, starts[idx + 1][0])
        # idle before this pulse
        a = nxt
        if st > a:
            flat[a:min(st, K * L)] = last if hold else 0
        if st >= K * L:
            nxt = K * L
            break
        e = min(end, K * L)
        vals = pulse_samples(p, L * T0 + st, np.arange(e - st), env, NE, cfg)
        flat[st:e] = vals
        if vals:
            last, hold = vals[-1], (True if cfg.get("BB") else bool(p["hold"]))
        nxt = e
    if nxt < K * L:
        flat[nxt:] = last if hold else 0
    q = []
    if cfg.get("RAMPS"):
        for st, dur, p in starts:
            if p["toframe"]:
                q.append(((p["frate"] * tri(p["dur"])) & M48) >> 16)
    return y, q


# ---------------------------------------------------------------- helpers for tests
def chirp_closed_form(p, n):
    """Continuous closed form of the model's chirp phase in units of 2^-32 turns:
    phi0 + f0 tau + (rate / 2) tau^2 with tau = n samples, f0 = f - rate / 2 (the
    frequency of sample 0 is f, defined over [0, 1); the model's phase is the running
    sum of the per-sample frequencies f + rate m / R, m < n)."""
    rate = (p["frate"] - (1 << 48) if p["frate"] >= (1 << 47) else p["frate"]) / R
    return p["phase0"] + (p["pinc"] - rate / 2) * n + rate / 2 * n * n


def ramp_rate_landing(g0, g1, nsteps):
    """Gain rate (rf = 16) for a baseband ramp from g0 at n = 0 to exactly g1 at n = nsteps:
    grate = ceil((g1 - g0) R / nsteps). Then g0 R + grate nsteps lies in [g1 R, g1 R + nsteps),
    so floor(. / R) = g1 whenever nsteps <= R, up- or down-ramp."""
    return -((-(g1 - g0) * R) // nsteps)
