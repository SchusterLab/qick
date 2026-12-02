"""Sample-exact model of the multi-tone readout generator (qick2_mtone_v1, mt_core.sv).

NT tones summed on one real output, 16 samples per clock, one pulse stream:

Pulse (one start per clock at most; whole clocks): start clock c0, length nclk clocks,
tone mask, gain G (signed 16), common phase php (32 bits). A start ends the pulse that is
playing. Outside pulses the output is 0.

Tone k (registers): frequency f_k, phase phi_k (32 bits), gain a_k (signed 16).
Sample j of clock c (t = the sample time of lane 0 of clock c, a 32-bit count supplied with
the clock; normally 16 x clocks since time zero):
    theta_k = (f_k (t + j) + phi_k + php) mod 2^32             phase-coherent from time zero
    cos_k   = numerics.cand_rtl_carrier(theta_k)[0]           (the candidate-B carrier)
    x       = (sum_{k in mask} cos_k a_k + 2^16) >> 17         (round half up)
Envelope (shared): a chain of order-2 gain segments (gen_model.gain_o2 per segment, local
sample index from the segment's start), whole clocks each:
    rise segments r_0..r_{NR-1}, then a flat segment at ETOP, then fall segments
    f_0..f_{NF-1}; Lr = sum of rise lengths, Lf = sum of fall lengths (clocks);
    the fall starts at clock fs = max(nclk - Lf, Lr) of the pulse; the flat fills Lr..fs.
    Segments are cut by the pulse end (a pulse shorter than Lr + Lf ends during an edge).
    eg = (e G + 2^14) >> 15                                    (17 bits signed)
Output:
    y = sat16((x eg + 2^14) >> 15); clip = some sample of the word saturated.
"""
import os, sys
import numpy as np

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(f"{here}/../qick2_generator"))
import numerics as nm                     # noqa: E402
import gen_model as gm                    # noqa: E402

L = 16
M32 = (1 << 32) - 1


def seg_list(env, nclk):
    """[(start clock, length clocks, seg dict)] of a pulse of nclk clocks (cut at nclk).
    env: dict(rise=[seg...], fall=[seg...], etop=int); seg = dict(gain, grate, gacc, len)."""
    rise, fall = env["rise"], env["fall"]
    Lr = sum(s["len"] for s in rise)
    Lf = sum(s["len"] for s in fall)
    fs = max(nclk - Lf, Lr)
    out, c = [], 0
    for s in rise:
        out.append((c, s["len"], s)); c += s["len"]
    if fs > Lr:
        out.append((Lr, fs - Lr, dict(gain=env["etop"], grate=0, gacc=0, len=fs - Lr)))
    c = fs
    for s in fall:
        out.append((c, s["len"], s)); c += s["len"]
    return [(a, n, s) for a, n, s in out if a < nclk]


def envelope(env, nclk):
    """e for the nclk * 16 samples of a pulse."""
    e = np.zeros(nclk * L, dtype=np.int64)
    for a, n, s in seg_list(env, nclk):
        b = min(a + n, nclk)
        for i in range((b - a) * L):
            e[a * L + i] = gm.gain_o2(s, i)
    return e


def cos_tab(theta):
    return nm.cand_rtl_carrier(np.asarray(theta, dtype=np.int64) & M32)[0].astype(np.int64)


def expected(pulses, K, t, tones, env):
    """pulses: list of (c0, nclk, mask, G, php), strictly increasing c0.
    t: array of K sample times (lane 0 of each clock). tones: list of dict(f, phase, gain).
    Returns y (K, 16) int64 and clip (K,) bool, indexed by the input clock."""
    y = np.zeros((K, L), dtype=np.int64)
    clip = np.zeros(K, dtype=bool)
    j = np.arange(L, dtype=np.int64)
    for idx, (c0, nclk, mask, G, php) in enumerate(pulses):
        end = c0 + nclk
        if idx + 1 < len(pulses):
            end = min(end, pulses[idx + 1][0])
        end = min(end, K)
        if end <= c0:
            continue
        e = envelope(env, nclk)            # the edges follow the pulse's own length
        for c in range(c0, end):
            S = np.zeros(L, dtype=np.int64)
            for k, tn in enumerate(tones):
                if not (mask >> k) & 1:
                    continue
                th = (int(tn["f"]) * ((int(t[c]) + j) & M32) + tn["phase"] + php) & M32
                S += cos_tab(th) * int(tn["gain"])
            x = (S + 65536) >> 17
            eg = (e[(c - c0) * L:(c - c0 + 1) * L] * int(G) + 16384) >> 15
            v = (x * eg + 16384) >> 15
            clip[c] = bool(((v > 32767) | (v < -32768)).any())
            y[c] = np.clip(v, -32768, 32767)
    return y, clip
