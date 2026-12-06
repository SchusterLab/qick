"""Per-channel DAC output options of the QICK II images (q2_dacopt + q2_sum OPT = 1): DC offset,
dither and raw-code test patterns, for diagnosing the RF-DAC at small signals
(slab/notes/dac-small-gain-floor.md).

Register encoding (`encode`), the bit-exact model of the G-side outputs (`Model`), and the
dither's statistics (`dither_stats`). The RTL is firmware/qick2/hdl/q2_dacopt.sv; the bench
slab/sim/qick2_dacopt/ checks it against this model.
"""
import math

import numpy as np

L = 16
ID = 0x51324F50
REG = dict(ID=0x00, CTRL=0x04, OFFSET=0x08, RAW=0x0C, HALF=0x10, SEED=0x14, APPLY=0x18, STATUS=0x1C,
           STEP=0x20)
MODES = {"tones": 0, "const": 1, "square": 2, "ramp": 3}
DAC_CODE = 4          # 16-bit codes per RF-DAC step (the RF-DAC converts 14 bits, PG269)
SHAPES = {"white": 0, "highpass": 1, "lowpass": 2}
K_MAX = 10
GOLD = 0x9E3779B9
M32 = 0xFFFFFFFF


def _s16(v):
    v &= 0xFFFF
    return v - 0x10000 if v & 0x8000 else v


def check_half(half):
    """A square wave's half period in DAC samples: 1, 2, 4, 8 or a multiple of 16 (< 2^24)."""
    half = int(half)
    if half in (1, 2, 4, 8) or (half >= 16 and half % 16 == 0 and half < (1 << 24)):
        return half
    raise ValueError("half period %r samples: 1, 2, 4, 8 or a multiple of 16 below 2^24" % half)


def encode(mode="tones", dither=None, shape="white", offset=0, codes=(0, 0), half=16, seed=0,
           step=1, clocks=1, bounce=False, round14=False):
    """Register values {name: word} (APPLY not included). dither: None/False (off) or K (amplitude
    2^K LSB, 0..10); offset, codes: signed 16-bit DAC codes. Ramp (mode "ramp"): from codes[0]
    toward codes[1], `step` codes every `clocks` (>= 2) G clocks, then hold (or bounce between them).
    round14: the tone sum (with offset and dither) rounded to a multiple of 4 codes in the fabric,
    ties to even, within +-32764 (the RF-DAC's 14 bits; not for raw codes)."""
    if mode not in MODES:
        raise ValueError("mode %r: one of %s" % (mode, ", ".join(MODES)))
    if shape not in SHAPES:
        raise ValueError("dither shape %r: one of %s" % (shape, ", ".join(SHAPES)))
    for v, what in ((offset, "offset"), (codes[0], "code A"), (codes[1], "code B")):
        if not -32768 <= int(v) <= 32767:
            raise ValueError("%s %r: a signed 16-bit DAC code" % (what, v))
    den = dither is not None and dither is not False
    k = int(dither) if den else 0
    if den and not 0 <= k <= K_MAX:
        raise ValueError("dither K %r: 0..%d (amplitude 2^K LSB)" % (dither, K_MAX))
    if mode == "ramp":
        if not (1 <= int(step) <= 0xFFFF and 2 <= int(clocks) < (1 << 24)):
            raise ValueError("ramp: step 1..65535 codes, clocks 2..2^24-1 G clocks per step")
        half = int(clocks)
    else:
        half = check_half(half) if mode == "square" else int(half) & 0xFFFFFF
    ctrl = MODES[mode] | (int(den) << 2) | (SHAPES[shape] << 3) | (int(bool(bounce)) << 5) | (int(bool(round14)) << 6) | (k << 8)
    return dict(CTRL=ctrl, OFFSET=int(offset) & 0xFFFF,
                RAW=(int(codes[0]) & 0xFFFF) | ((int(codes[1]) & 0xFFFF) << 16),
                HALF=half, SEED=int(seed) & M32, STEP=int(step) & 0xFFFF if mode == "ramp" else 0)


def decode(regs):
    """The settings a register set means (as the G side takes them)."""
    c = regs.get("CTRL", 0)
    mode = c & 3
    shape = (c >> 3) & 3
    return dict(mode={0: "tones", 1: "const", 2: "square", 3: "ramp"}[mode],
                bounce=bool(c & 32), round14=bool(c & 64), step=(regs.get("STEP", 0) & 0xFFFF) or 1,
                dither=min((c >> 8) & 15, K_MAX) if c & 4 else None,
                shape={0: "white", 1: "highpass", 2: "lowpass", 3: "white"}[shape],
                offset=_s16(regs.get("OFFSET", 0)),
                codes=(_s16(regs.get("RAW", 0)), _s16(regs.get("RAW", 0) >> 16)),
                half=regs.get("HALF", 0) & 0xFFFFFF, seed=regs.get("SEED", 0) & M32)


def xs32(v):
    v ^= (v << 13) & M32
    v ^= v >> 17
    v ^= (v << 5) & M32
    return v & M32


def seeds(seed):
    out = []
    for j in range(L):
        c = (GOLD * (j + 1)) & M32
        s = (seed ^ c) & M32
        out.append(s if s else c)
    return out


class Model:
    """The G-side outputs from an APPLY on: `step()` returns (od[16], raw_en, raw_w[16], rnd14) for
    clock 0, 1, ... where clock 0 is the first output register value with the new settings (the
    dither from the seeds, the square wave's first half). They reach the DAC port two G clocks
    later, as the tone sum does (q2_sum)."""

    def __init__(self, regs):
        s = decode(regs)
        self.s = s
        self.k = min(s["dither"] or 0, K_MAX)
        self.A = 1 << self.k
        self.M = 2 * self.A - 1
        self.x = seeds(s["seed"])
        self.rp = 0
        self.clock = 0
        self.cnt = 0
        self.ph = 0
        self.v = s["codes"][0]
        self.tgb = 1

    def _r(self):
        return [v & 0xFFF & self.M for v in self.x]

    def step(self):
        s, c = self.s, self.clock
        if True:
            r = self._r()
            d = []
            for j in range(L):
                rq = (0 if c == 0 else self.rp) if j == 0 else r[j - 1]
                if s["shape"] == "highpass":
                    d.append(r[j] - rq)
                elif s["shape"] == "lowpass":
                    d.append(r[j] + rq - self.M)
                else:
                    d.append(r[j] - self.A)
            if s["dither"] is None:
                d = [0] * L
            self.rp = r[L - 1]
            self.x = [xs32(v) for v in self.x]
        r14 = s["round14"] and s["mode"] == "tones"
        od = [s["offset"] + v + (2 if s["round14"] else 0) for v in d]
        hc = s["half"] >> 4
        if s["mode"] == "square":
            if hc:
                lv = [self.ph] * L
            else:
                b = {1: 0, 2: 1, 4: 2}.get(s["half"] & 15, 3)
                lv = [(j >> b) & 1 for j in range(L)]
        else:
            lv = [0] * L
        raw = [s["codes"][v] for v in lv]
        if s["mode"] == "ramp":
            raw = [self.v] * L
            per = max(2, s["half"])          # at least two G clocks per step (0 and 1 mean 2)
            if self.cnt == per - 1:
                self.cnt = 0
                b = self.tgb
                t = s["codes"][1] if b else s["codes"][0]
                if self.v == t and s["bounce"]:
                    b ^= 1
                    t = s["codes"][1] if b else s["codes"][0]
                st = s["step"]
                if self.v < t:
                    self.v = min(self.v + st, t)
                elif self.v > t:
                    self.v = max(self.v - st, t)
                self.tgb = b
            else:
                self.cnt += 1
        elif hc:
            if self.cnt == hc - 1:
                self.cnt, self.ph = 0, self.ph ^ 1
            else:
                self.cnt += 1
        self.clock += 1
        return od, s["mode"] != "tones", raw, r14


def sat16(v):
    return max(-32768, min(32767, int(v)))


def round14(s):
    """q2_sum with rnd14: s = sum + 2 (the +2 comes in od); a multiple of 4, ties to an even
    multiple (of 8), within +-32764; returns (value, clipped)."""
    q = (s >> 2) - (1 if (s & 3) == 0 and (s >> 2) & 1 else 0)
    if q > 8191:
        return 32764, True
    if q < -8191:
        return -32764, True
    return 4 * q, False


def output(tone_sum, od, raw_en, raw, rnd14=False):
    """One output word (16 samples) from the tone sum's 16 values and the options' outputs."""
    if raw_en:
        return list(raw), False
    y = [t + o for t, o in zip(tone_sum, od)]
    if rnd14:
        r = [round14(v) for v in y]
        return [v for v, _ in r], any(c for _, c in r)
    return [sat16(v) for v in y], any(v > 32767 or v < -32768 for v in y)


def dither_stats(k, shape="white", fs_MSps=None, f_MHz=None):
    """Statistics of the dither of amplitude 2^k: variance (LSB^2), mean, range, and with fs and
    f the two-sided PSD at f relative to white (the in-band noise added near a tone at f)."""
    A = 1 << k
    var_r = ((2 * A) ** 2 - 1) / 12.0
    if shape == "white":
        out = dict(var=var_r, mean=-0.5, lo=-A, hi=A - 1, gain=lambda f, fs: 1.0)
    elif shape == "highpass":
        out = dict(var=2 * var_r, mean=0.0, lo=-(2 * A - 1), hi=2 * A - 1,
                   gain=lambda f, fs: 4 * math.sin(math.pi * f / fs) ** 2)
    elif shape == "lowpass":
        out = dict(var=2 * var_r, mean=0.0, lo=-(2 * A - 1), hi=2 * A - 1,
                   gain=lambda f, fs: 4 * math.cos(math.pi * f / fs) ** 2)
    else:
        raise ValueError(shape)
    out["rms"] = math.sqrt(out["var"])
    if fs_MSps and f_MHz is not None:
        g = out["gain"](f_MHz, fs_MSps) * var_r
        # one-sided density in dBFS/Hz (full scale: a sine of amplitude 32767, power 32767^2 / 2)
        out["psd_dBFS_Hz"] = 10 * math.log10(2 * g / (fs_MSps * 1e6) / (32767.0 ** 2 / 2)) if g > 0 else -math.inf
    del out["gain"]
    return out


def sequence(regs, nclk):
    """od, raw_en, raw for clocks 0..nclk-1 after an APPLY (numpy arrays)."""
    m = Model(regs)
    od, re, rw, r4 = [], [], [], []
    for _ in range(nclk):
        a, b, c, e = m.step()
        od.append(a); re.append(b); rw.append(c); r4.append(e)
    return np.array(od), np.array(re), np.array(rw), np.array(r4)
