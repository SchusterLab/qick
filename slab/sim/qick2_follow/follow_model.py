"""Exact model of one loop of q2_follow (firmware/qick2/hdl/q2_follow.sv): integers in, integers out.

run(cfg, x) takes the trace samples of one window (I or Q, 27 bits signed) and returns the updates, one every D samples:
[(sample index, y, slot value, fired, state)], and the number of fires. cosine() is the table both use."""
import math


def cosine():
    return [round(65536 * math.cos(2 * math.pi * (i + 0.5) / 1024)) for i in range(1024)]


COS = cosine()
ZM = 1 << 46
DEFAULT = dict(mix=0, k=6, d=26, pinc=0, p0=0, y0=0, sp=0, thh=(1 << 27) - 1, thl=-(1 << 27), kp=0, ki=0, sh=0, u0=0,
               lo=-(1 << 31), hi=(1 << 31) - 1, hold=0, low=0)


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
        fire = seen and hc == 0 and (y <= c["thl"] if c["low"] else y >= c["thh"])
        state = 1 if y >= c["thh"] else 0 if y <= c["thl"] else state
        if n == c["d"]:
            z, u = law(c, z, y)
            out.append((i, y, u, int(pend or fire), state))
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
