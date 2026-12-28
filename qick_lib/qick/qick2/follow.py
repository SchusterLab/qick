"""Feedback during a measurement (q2_follow, [follow] loops; slab/notes/qick2-follow.md): settings and exact model.

settings(...) turns one loop's settings into the integers of its registers, and refuses what they cannot hold.
run(cfg, x) takes the trace samples of one window (I or Q, 27 bits signed) and returns the updates, one every D samples:
[(sample index, y, slot value, fired, state)], and the number of fires: equal to firmware/qick2/hdl/q2_follow.sv bit for
bit (slab/sim/qick2_follow/follow_bench.py). cosine() is the table both use."""
import math


def cosine():
    return [round(65536 * math.cos(2 * math.pi * (i + 0.5) / 1024)) for i in range(1024)]


COS = cosine()
ZM = 1 << 46
DEFAULT = dict(mix=0, k=6, d=26, pinc=0, p0=0, y0=0, sp=0, thh=(1 << 27) - 1, thl=-(1 << 27), kp=0, ki=0, sh=0, u0=0,
               lo=-(1 << 31), hi=(1 << 31) - 1, hold=0, low=0, fire=1)


def run(cfg, x):
    c = dict(DEFAULT, **cfg)
    k, out, fires = c["k"], [], 0
    a = y = hc = n = pend = z = 0
    state, seen = 0, False                       # seen: y belongs to a filter step
    for i, s in enumerate(x):
        if i == 0:                               # the first sample only starts the loop
            a, y, hc, n, pend, z, state, seen = c["y0"] << k, c["y0"], 0, 0, 0, 0, 0, False
            continue
        cos = COS[((c["p0"] + i * c["pinc"]) & 0xFFFFFFFF) >> 22] if c["mix"] else 65536
        m = (int(s) * cos) >> 16
        fire = c["fire"] and seen and hc == 0 and (y <= c["thl"] if c["low"] else y >= c["thh"])
        state = 1 if y >= c["thh"] else 0 if y <= c["thl"] else state
        if n == c["d"]:
            z, u = law(c, z, y)
            out.append((i, y, u, int(bool(pend or fire)), state))
            n, pend = 0, 0
        else:
            n, pend = n + 1, pend or fire
        if fire:
            a, y, hc, fires = c["y0"] << k, c["y0"], c["hold"], fires + 1
        elif hc:
            hc -= 1
        else:
            y = a >> k
            a += m - y
        seen = True
    return out, fires


def law(c, z, y):
    """(new sum, slot value)"""
    e = (y - c["sp"]) >> 2
    pi = e * c["ki"]
    zc = max(-ZM, min(ZM, z + pi))
    v = c["u0"] + ((e * c["kp"] + zc) >> c["sh"])
    if (v > c["hi"] and pi > 0) or (v < c["lo"] and pi < 0):
        zc = z
    return zc, max(c["lo"], min(c["hi"], v))


FOLLOW_ID = 0x51324657
REGS = dict(ID=0x00, INFO=0x04, CTRL=0x08, DEST=0x0C, TAG=0x10, D=0x14, PINC=0x18, P0=0x1C, Y0=0x20, SP=0x24, TH_H=0x28, TH_L=0x2C,
            KP=0x30, KI=0x34, U0=0x38, LO=0x3C, HI=0x40, HOLD=0x44, LADDR=0x48, LOGY=0x4C, LOGU=0x50, LOGN=0x54, FIRES=0x58)
STEP = 0x80                                      # loop k's registers at STEP k
SIGNED = dict(y0=28, sp=28, thh=28, thl=28, kp=18, ki=18, u0=32, lo=32, hi=32)
UNSIGNED = dict(k=4, sh=5, hold=24)


def settings(every, k, tag, tag_mask=0xFFFF, quad=False, mix=None, y0=0, steer=None, answer=None, hold=0):
    """One loop's settings, as a dictionary for run() with the register fields added (on, tag, tag_mask, useq, steer, player,
    slot, bit, state_bit; None: not used).
    every: samples of the trace (R clocks) per update, at least 16;  k: time constant 2^k samples;
    tag, tag_mask: the loop follows windows with (tag & tag_mask) == tag;  quad: Q in place of I;
    mix: (frequency word per sample, phase word), 2^32 a turn: the trace times a cosine;  y0: the filter's start;
    steer: dict(player=index, slot=0..7, u0=, lo=, hi=, sp=0, kp=0, ki=0, sh=0): slot = u0 + (kp e + ki sum e) >> sh, held between
        lo and hi, e = (y - sp) >> 2;
    answer: dict(high=, low=, bit=None, state_bit=None, falling=False): result bit ``bit`` tells whether y crossed high (falling: low)
        since the last update, and each crossing restarts the filter at y0; ``state_bit`` is 1 from y >= high until y <= low (alone: the
        filter runs on, so it tracks a level);
    hold: samples the filter stands still after a crossing (it restarts at y0)."""
    if (steer is None) == (answer is None):
        raise ValueError("a loop needs steer or answer, one of them")
    if not 16 <= every <= 1 << 16:
        raise ValueError(f"every = {every}: 16 to 65536 samples per update")
    if not 0 <= tag & tag_mask == tag < 1 << 16 or not 0 <= tag_mask < 1 << 16:
        raise ValueError(f"tag 0x{tag:X} with mask 0x{tag_mask:X}: 16 bits, and the tag inside its mask")
    c = dict(DEFAULT, on=1, d=every - 1, k=k, y0=y0, hold=hold, tag=tag, tag_mask=tag_mask, useq=int(quad), steer=0,
             player=0, slot=0, bit=None, state_bit=None)
    if mix is not None:
        c.update(mix=1, pinc=mix[0] & 0xFFFFFFFF, p0=mix[1] & 0xFFFFFFFF)
    if steer is not None:
        st = dict(steer)
        c.update(steer=1, player=st.pop("player"), slot=st.pop("slot"), u0=st.pop("u0"), lo=st.pop("lo"), hi=st.pop("hi"))
        c.update({n: st.pop(n, 0) for n in ("sp", "kp", "ki", "sh")})
        if st:
            raise ValueError(f"steer: unknown settings {sorted(st)}")
        if not 0 <= c["slot"] < 8 or not c["lo"] <= c["u0"] <= c["hi"]:
            raise ValueError("steer: slot 0 to 7, and lo <= u0 <= hi")
    else:
        an = dict(answer)
        c.update(thh=an.pop("high"), thl=an.pop("low"), bit=an.pop("bit", None), state_bit=an.pop("state_bit", None), low=int(an.pop("falling", False)))
        if an:
            raise ValueError(f"answer: unknown settings {sorted(an)}")
        b = [x for x in (c["bit"], c["state_bit"]) if x is not None]
        if not b or len(set(b)) < len(b) or not all(0 <= x < 16 for x in b) or not c["thl"] < c["thh"]:
            raise ValueError("answer: bit and/or state_bit, different, 0 to 15; and low < high")
    c["fire"] = int(c["bit"] is not None)
    if hold and not c["fire"]:
        raise ValueError("hold: the rest after a crossing, so it needs answer with a bit")
    for n, w in SIGNED.items():
        if not -(1 << w - 1) <= c[n] < 1 << w - 1:
            raise ValueError(f"{n} = {c[n]} does not fit {w} bits signed")
    for n, w in UNSIGNED.items():
        if not 0 <= c[n] < 1 << w:
            raise ValueError(f"{n} = {c[n]} does not fit {w} bits")
    return c


def registers(c, readout):
    """[(offset in the loop's registers, value)] of settings(); CTRL, which turns the loop on, last."""
    out = [(REGS["DEST"], c["player"] | c["slot"] << 8), (REGS["TAG"], c["tag"] | c["tag_mask"] << 16)]
    out += [(REGS[r], c[n]) for r, n in (("D", "d"), ("PINC", "pinc"), ("P0", "p0"), ("Y0", "y0"), ("SP", "sp"), ("TH_H", "thh"), ("TH_L", "thl"),
                                         ("KP", "kp"), ("KI", "ki"), ("U0", "u0"), ("LO", "lo"), ("HI", "hi"), ("HOLD", "hold"))]
    f, s = c["bit"], c["state_bit"]
    ctrl = 1 | c["steer"] << 1 | int(f is not None) << 2 | int(s is not None) << 3 | c["mix"] << 4 | c["useq"] << 5 | c["low"] << 6
    ctrl |= c["k"] << 8 | (f or 0) << 12 | (s or 0) << 16 | readout << 20 | c["sh"] << 24
    return [(o, v & 0xFFFFFFFF) for o, v in out] + [(REGS["CTRL"], ctrl)]
