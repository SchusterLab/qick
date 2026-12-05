"""Bit-exact model of q2_mtbl_top (firmware/qick2/hdl/q2_mtbl_top.sv), the band-limited multi-tone
block: the tones of a set are made at complex baseband, two samples per clock, summed, shaped by
the envelope, interpolated by 8 (three half-band stages) and mixed to the band by one generator
core at the set's carrier f_c.

Word w selects set s = pinc mod NS (as q2_mtone, the same table and stream layout). For the word's
pulse, starting at output clock o (time base t = 16 (o + T0), the first sample's absolute index):
    tones with T.gain != 0:  f_c = (min f + max f) >> 1   (33-bit sum; f_c = f_0 if none)
    d_k   = (f_k - f_c) mod 2^32
    clock r of the pulse, lane l (pulse sample 16 r + 5 + 8 l):
       th_k  = d_k (t + 5 + 16 r + 8 l) + T.phase_k            mod 2^32
       (c, s) = quarter-wave table at th_k >> 18 (14 bits; QROM in coef.py)
       S      = round((sum_k g_k (c + j s)) / 2^15)              (g_k = T.gain_k)
       e      = envelope word (addr + r) mod 2^N, lane 5 + 8 l   (outsel 1: e = 32767)
       x      = sat16(round(e S / 2^15))                          (complex)
    and x = 0 outside the pulse's clocks (o <= clock < o + nsamp, and before the next word).
The baseband stream runs continuously; half-band stage: y[2i] = x[i],
    y[2i+1] = sat16((sum_j C_j (x[i-j] + x[i+1+j]) + 2^16) >> 17), I and Q apart.
Pulse sample 16 r + j of the core's envelope is interpolated sample 16 (o + r) + j - 5.
The core is the generator (gen_model.py) with pinc f_c, the word's phase and gain, outsel 1 -> 0,
2 and 3 as given (2: the real part of the baseband, no carrier), hold = not stdysel.

So tone k's phase at a grid sample n is f_k n + T.phase_k + word phase, the standalone rule.
"""
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "qick2_mtone"))
sys.path.insert(0, os.path.join(HERE, "..", "qick2_generator"))
import coef  # noqa: E402
import gen_model as gm  # noqa: E402
import mtone_model as mm  # noqa: E402

M32 = (1 << 32) - 1
QROM = np.array(coef.qrom(), dtype=np.int64)
HB = [odd for _, odd in coef.quantized()]          # coefficient pairs C_j per stage
Table = mm.Table
word160 = mm.word160
starts = mm.starts
set_of = mm.set_of


def s16(v):
    return np.clip(v, -32768, 32767)


def carrier(tab, s):
    f = [tab.pinc[s][k] & M32 for k in range(tab.nt)]
    act = [f[k] for k in range(tab.nt) if (tab.gain[s][k] & 0xFFFF) != 0]
    return (min(act) + max(act)) >> 1 if act else f[0]


def sincos(th):
    """(cos, sin) of 32-bit phases th (int64 array), the RTL's quarter-wave table."""
    ix = (th >> 18) & 0x3FFF

    def sn(i):
        a = np.where(i & 0x1000, (~i) & 0xFFF, i & 0xFFF)
        v = QROM[a]
        return np.where(i & 0x2000, -v, v)
    return sn((ix + 4096) & 0x3FFF), sn(ix)


def baseband(words_at, O, tab, env, N, K, T0):
    """Baseband I and Q streams (2 samples per output clock) of words played from clocks O."""
    pl = []
    for idx, (o, (_, w)) in enumerate(zip(O, words_at)):
        end = min(o + (w["nsamp"] or 65536), K, O[idx + 1] if idx + 1 < len(O) else K)
        pl.append(dict(o=o, end=end, t=(16 * (o + T0)) & M32, s=set_of(w, tab.ns), addr=w["addr"], outsel=w["outsel"]))
    return baseband_pl(pl, tab, env, N, K)


def baseband_pl(pl, tab, env, N, K):
    """Baseband streams of pulses pl: dicts with o (first output clock), end (clock after the last),
    t (absolute sample of the pulse's sample 0, mod 2^32), s (set), addr, outsel."""
    xi = np.zeros((K, 2), dtype=np.int64)
    xq = np.zeros((K, 2), dtype=np.int64)
    for p in pl:
        o, end, s, t = p["o"], min(p["end"], K), p["s"], p["t"]
        if end <= o:
            continue
        fc = carrier(tab, s)
        r = np.arange(end - o, dtype=np.int64)
        sr = np.zeros((len(r), 2), dtype=np.int64)
        si = np.zeros((len(r), 2), dtype=np.int64)
        for k in range(tab.nt):
            g = tab.gain[s][k] & 0xFFFF
            g = g - 65536 if g & 0x8000 else g
            d = (tab.pinc[s][k] - fc) & M32
            for l in range(2):
                n = ((t + 5 + 16 * r + 8 * l) & M32).astype(np.uint64)
                th = ((n * np.uint64(d)).astype(np.int64) + tab.phase[s][k]) & M32   # uint64 wraps mod 2^64
                c, sn = sincos(th)
                sr[:, l] += g * c
                si[:, l] += g * sn
        Sr = (sr + 16384) >> 15
        Si = (si + 16384) >> 15
        for l in range(2):
            a = (p["addr"] + r) % (1 << N)
            if p["outsel"] == 1:
                ei, eq = np.full(len(r), 32767), np.zeros(len(r), dtype=np.int64)
            else:
                ei = env[a, 5 + 8 * l, 0].astype(np.int64)
                eq = env[a, 5 + 8 * l, 1].astype(np.int64)
            xi[o:end, l] = s16((ei * Sr[:, l] - eq * Si[:, l] + 16384) >> 15)
            xq[o:end, l] = s16((ei * Si[:, l] + eq * Sr[:, l] + 16384) >> 15)
    return xi.reshape(-1), xq.reshape(-1)


def from_records(pl, tab, env, N, K, cand_rtl_output):
    """Expected (K, 16) output for pulses pl (as baseband_pl, plus wphase, gain; outsel 0, whole
    clocks): the core's carrier f_c (t + k) + wphase on the interpolated baseband. Used by
    run_core.py with the player emulator's records and the generator's bit model."""
    xi, xq = baseband_pl(pl, tab, env, N, K)
    ui, uq = interpolate(xi), interpolate(xq)
    y = np.zeros(K * 16, dtype=np.int64)
    for p in pl:
        o, end = p["o"], min(p["end"], K)
        if end <= o:
            continue
        fc = carrier(tab, p["s"])
        kk = np.arange(16 * (end - o))
        u = 16 * o + kk - 5
        n = ((p["t"] + kk) & M32).astype(np.uint64)
        th = ((n * np.uint64(fc)).astype(np.int64) + p["wphase"]) & M32
        y[16 * o:16 * end] = cand_rtl_output(th, ui[u], uq[u], p["gain"])
    return y.reshape(K, 16)


def hb2x(x, C):
    """One half-band stage on a sample stream x (int array, zero before and after)."""
    n = len(x)
    NP = len(C)
    xp = np.concatenate([np.zeros(NP, dtype=np.int64), x, np.zeros(NP, dtype=np.int64)])
    acc = np.zeros(n, dtype=np.int64)
    for j, c in enumerate(C):
        acc += int(c) * (xp[NP - j: NP - j + n] + xp[NP + 1 + j: NP + 1 + j + n])
    y = np.empty(2 * n, dtype=np.int64)
    y[0::2] = x
    y[1::2] = s16((acc + (1 << 16)) >> 17)
    return y


def interpolate(x):
    for C in HB:
        x = hb2x(x, C)
    return x


def core_env(words_at, O, K, up_i, up_q):
    """A virtual envelope memory holding, for each pulse, its aligned words in order; returns
    (env, NE, base per pulse)."""
    lens = []
    for idx, (o, (_, w)) in enumerate(zip(O, words_at)):
        dur = w["nsamp"] or 65536
        end = min(o + dur, K, O[idx + 1] if idx + 1 < len(O) else K)
        lens.append(max(0, end - o))
    total = sum(lens) + 1
    NE = max(1, (total - 1).bit_length())
    env = np.zeros((1 << NE, 16, 2), dtype=np.int64)
    bases, b = [], 0
    for (o, _), ln in zip(zip(O, words_at), lens):
        bases.append(b)
        for r in range(ln):
            u0 = 16 * (o + r) - 5
            for j in range(16):
                u = u0 + j
                if 0 <= u < len(up_i):
                    env[b + r, j, 0] = up_i[u]
                    env[b + r, j, 1] = up_q[u]
        b += ln
    return env, NE, bases


def expected(words_at, tab, K, env, N, D, T0, parts=False):
    """(K, 16) output samples: clock c, lane j is absolute sample 16 (c + T0) + j."""
    O = starts(words_at, D)
    xi, xq = baseband(words_at, O, tab, env, N, K, T0)
    ui, uq = interpolate(xi), interpolate(xq)
    cenv, NE, bases = core_env(words_at, O, K, ui, uq)
    pulses = []
    for o, (_, w), b in zip(O, words_at, bases):
        s = set_of(w, tab.ns)
        pulses.append((o, 0, dict(pinc=carrier(tab, s), phase=w["phase"] & M32, gain=w["gain"], grate=0, frate=0,
                                  dc=0, addr=b, dur=(w["nsamp"] or 65536) * 16,
                                  outsel=0 if w["outsel"] == 1 else w["outsel"], hold=1 - w["stdy"], toframe=0)))
    y, _ = gm.expected(pulses, K, cenv, NE, {"HALF": 0}, T0=T0)
    if parts:
        return y, dict(O=O, xi=xi, xq=xq, ui=ui, uq=uq)
    return y
