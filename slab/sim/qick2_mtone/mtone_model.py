"""Bit-exact model of q2_mtone_top (firmware/qick2/hdl/q2_mtone_top.sv), the multi-tone block.

A wave word (the player's 160-bit word: pinc, phase, envelope address, gain, nsamp, outsel,
mode, stdysel, phrst) selects tone set s = pinc mod NS. Tone k of the word is a generator pulse
(slab/sim/qick2_generator/gen_model.py, no ramps, no sample resolution: whole clocks) with
    pinc_k  = T.pinc[s][k]
    phase_k = (T.phase[s][k] + word.phase) mod 2^32
    gain_k  = sat16((T.gain[s][k] * word.gain + 2^14) >> 15)        (signed 16 x 16)
and the word's envelope address, length (nsamp clocks), outsel and hold (= not stdysel).
Words play with v6's issue rule: a word starts when it is in the FIFO and the previous word has
played its nsamp clocks; with mode = 0 the output is idle (0, or the last sample with hold) when
the FIFO is empty. Each tone is its own output word per clock; the DAC channel's sum stage
(q2_sum) adds them with the channel's other tones and saturates there.

Tone table words (stream index w): w = ((s << KW) | k) << 2 | f, KW = max(1, ceil(log2 NT)),
f = 0 pinc, 1 phase, 2 gain (low 16 bits), 3 unused.
"""
import copy
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "qick2_generator"))
import gen_model as gm  # noqa: E402

M32 = (1 << 32) - 1
D_MT = 4          # clocks the table read and the gain product (3 DSP stages) add before the generator cores


def kw(nt):
    return max(1, (nt - 1).bit_length())


class Table:
    def __init__(self, nt, ns):
        self.nt, self.ns = nt, ns
        self.pinc = [[0] * nt for _ in range(ns)]
        self.phase = [[0] * nt for _ in range(ns)]
        self.gain = [[0] * nt for _ in range(ns)]

    def copy(self):
        return copy.deepcopy(self)

    def words(self, sets=None):
        """[(first stream word index, values)] writing every tone of the given sets."""
        out = []
        K = kw(self.nt)
        for s in (range(self.ns) if sets is None else sets):
            vals = []
            for k in range(1 << K):
                if k < self.nt:
                    vals += [self.pinc[s][k], self.phase[s][k], self.gain[s][k] & 0xFFFF, 0]
                else:
                    vals += [0, 0, 0, 0]
            out.append(((s << K) << 2, vals))
        return out


def sat16(v):
    return max(-32768, min(32767, int(v)))


def tone_gain(tg, wg):
    return sat16((tg * wg + 16384) >> 15)


def set_of(w, ns):
    return w["pinc"] & (ns - 1) if ns > 1 else 0


def tone_word(w, tab, k):
    """The generator word that plays tone k of word w (what the bench gives its reference)."""
    s = set_of(w, tab.ns)
    t = dict(w)
    t["pinc"] = tab.pinc[s][k]
    t["phase"] = (tab.phase[s][k] + w["phase"]) & M32
    t["gain"] = tone_gain(tab.gain[s][k], w["gain"])
    return t


def word160(w):
    return ((w["pinc"] & M32) | ((w["phase"] & M32) << 32) | ((w["addr"] & 0xFFFF) << 64) |
            ((w["gain"] & 0xFFFF) << 96) | ((w["nsamp"] & 0xFFFF) << 128) | ((w["outsel"] & 3) << 144) |
            ((w["mode"] & 1) << 146) | ((w["stdy"] & 1) << 147) | ((w["phrst"] & 1) << 148))


def gen_pulse(t, N):
    return dict(pinc=t["pinc"], phase=t["phase"], gain=t["gain"], grate=0, frate=0, dc=0,
                addr=t["addr"] % (1 << N), dur=(t["nsamp"] or 65536) * 16, outsel=t["outsel"],
                hold=1 - t["stdy"], toframe=0)


def starts(words_at, D):
    """Output clock of each word's first sample: max(push + D, previous start + its nsamp)."""
    out, prev = [], None
    for c, w in words_at:
        o = c + D if prev is None else max(c + D, prev[0] + (prev[1] or 65536))
        out.append(o)
        prev = (o, w["nsamp"])
    return out


def expected(words_at, tab, NT, K, env, N, half, D, T0):
    """(NT, K, 16) samples: clock c, lane j is absolute sample 16 (c + T0) + j."""
    O = starts(words_at, D)
    y = np.zeros((NT, K, 16), dtype=np.int64)
    for k in range(NT):
        pulses = [(o, 0, gen_pulse(tone_word(w, tab, k), N)) for o, (_, w) in zip(O, words_at)]
        yk, _ = gm.expected(pulses, K, env, N, {"HALF": half}, T0=T0)
        y[k] = yk
    return y


def fit_origin(w0, tab, env, N, half, row, c0, tcnt, lmax=160):
    """T0 for which tone 0 of the first word, starting at output clock c0, gives `row`: the time
    base of a word is the issue-side counter `tcnt` some fixed number of clocks Lz before its
    first output clock; Lz is searched in 0..lmax."""
    p = gen_pulse(tone_word(w0, tab, 0), N)
    for lz in range(lmax):
        if c0 - lz not in tcnt:
            continue
        T0 = tcnt[c0 - lz] // 16 - c0
        v = gm.pulse_samples(p, 16 * (c0 + T0), np.arange(16), env, N, {"HALF": half})
        if list(v) == [int(x) for x in row]:
            return T0
    return None
