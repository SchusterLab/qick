"""Word layouts of qick2_player's table write ports (firmware/ip/qick2_player_v1/src/
qick2_player.sv: pulse_t, entry_t, block_t, target_t), and the loader that turns a model
case (the JSON of ``lake exe player export``) into table images.

Fields are listed least significant first, the reverse of the SystemVerilog typedefs.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Widths:
    spc: int
    pw: int
    rf: int
    gw: int
    sw: int
    TW: int = 48
    PAW: int = 8
    SAW: int = 12
    BAW: int = 8
    TAW: int = 8
    BIW: int = 4
    DTW: int = 16
    LENW: int = 24
    CNTW: int = 16
    GIMW: int = 16
    DIMW: int = 16
    EW: int = 16
    SIW: int = 3
    FIW: int = 2
    LIW: int = 2
    LW: int = 4          # lookup width (0, 2 or 4 result bits)
    HN: int = 8          # schedule entries copied into a block word

    @property
    def LWX(self):
        return max(1, self.LW)

    @property
    def NBW(self):
        return 3 if self.LW > 2 else (2 if self.LW > 0 else 1)

    @property
    def TAWX(self):
        return self.TAW if self.LW > 0 else 1

    @property
    def SUBW(self):
        return max(1, (self.spc - 1).bit_length())


def pack(fields):
    """fields: (value, width) least significant first."""
    w, pos = 0, 0
    for v, n in fields:
        if v < 0 or v >= (1 << n):
            raise ValueError(f"value {v} does not fit {n} bits")
        w |= v << pos
        pos += n
    return w, pos


def _src(d, n, W):
    if "slot" in d:
        if d["slot"] >= (1 << W.SIW):
            raise ValueError("slot index too wide")
        return [(d["slot"], n), (1, 1)]
    return [(d["imm"], n), (0, 1)]


WHEN = {"none": 0, "before": 1, "after": 2}


def pulse_word(p, W):
    f = []
    f += _src(p["freq"], W.pw, W)
    f += _src(p["phase"], W.pw, W)
    f += _src(p["gain"], W.GIMW, W)
    f += [(p["env"], W.EW)]
    f += _src(p["dur"], W.DIMW, W)
    f += [(p["frame"], W.FIW)]
    f += _src(p["inc"], W.pw, W)
    f += [(WHEN[p["when"]], 2)]
    f += [(0 if p["toff"] is None else p["toff"], W.SIW), (0 if p["toff"] is None else 1, 1)]
    f += _src(p["frate"], W.pw + W.rf, W)
    f += _src(p["grate"], W.gw + W.rf, W)
    f += [(1 if p["rampEnd"] == "toFrame" else 0, 1)]
    return pack(f)[0]


def entry_fields(e, W, pulses):
    """An entry word carries a copy of its pulse's time-offset field (none if the pulse
    is not loaded: the player then reports an underrun before using it)."""
    p = pulses[e["pulse"]] if e["pulse"] < len(pulses) else {"toff": None}
    toff = p["toff"]
    if toff is not None and toff >= (1 << W.SIW):
        raise ValueError("slot index too wide")
    return [(e["sub"], W.SUBW), (e["dt"], W.DTW),
            (0 if toff is None else toff, W.SIW), (0 if toff is None else 1, 1), (e["pulse"], W.PAW)]


def entry_word(e, W, pulses):
    return pack(entry_fields(e, W, pulses))[0]


def block_word(b, heads, tbase, W, pulses):
    """heads: copies of the block's first HN schedule entries."""
    nx = b["next"]
    kind, fixed, loop, look = 0, 0, (0, 0, 0, 1, 0), (0, 0, 0, 0)
    if "fixed" in nx:
        kind, fixed = 1, nx["fixed"]
    elif "loop" in nx:
        l, n, body, ex = nx["loop"]
        kind, loop = 3, (l, n, body, 1 if ex is None else 0, 0 if ex is None else ex)
    elif "bits" in nx:
        bits = nx["bits"][:W.LW]
        if len(nx["tgt"]) > (1 << W.LW):
            raise ValueError("more lookup targets than the lookup width reaches")
        bw = 0
        for j, x in enumerate(bits):
            if x >= (1 << W.BIW):
                raise ValueError("bus bit index too wide")
            bw |= x << (j * W.BIW)
        kind, look = 2, (len(bits), bw, tbase, len(nx["tgt"]))
    f = [(b["start"], W.SAW), (b["n"], W.SAW + 1), (b["len"], W.LENW), (b["reps"], W.CNTW),
         (0 if b["lvl"] is None else b["lvl"], W.LIW), (0 if b["lvl"] is None else 1, 1),
         (kind, 2), (fixed, W.BAW),
         (loop[0], W.LIW), (loop[1], W.CNTW), (loop[2], W.BAW), (loop[3], 1), (loop[4], W.BAW),
         (look[0], W.NBW), (look[1], W.LWX * W.BIW), (look[2], W.TAWX), (look[3], W.LW + 1)]
    for h in heads[:W.HN]:
        f += entry_fields(h, W, pulses)
    return pack(f)[0]


def target_word(t, W):
    return pack([(0 if t is None else t, W.BAW), (1 if t is None else 0, 1)])[0]


def case_vectors(case, W, nslots, nlevels, nframes, early=6):
    """Lines of the bench's vector file for one case. ``early``: present each start
    command (the model's ``start``: its time, notice assumed) up to this many cycles
    before its time (in time order, one per cycle), as a conductor would; the run must
    not change. A ``startAt`` command (time given, arriving now) is presented in its own
    cycle with its time."""
    out = [f"case {case['name']} {case['ncycles']}"]
    for i, p in enumerate(case["pulses"]):
        out.append(f"p {i} {pulse_word(p, W):x}")
    for i, e in enumerate(case["sched"]):
        out.append(f"s {i} {entry_word(e, W, case['pulses']):x}")
    tg, tbase = [], []
    for b in case["blocks"]:
        tbase.append(len(tg))
        if "bits" in b["next"]:
            tg.extend(b["next"]["tgt"])
    zero = {"pulse": 0, "dt": 0, "sub": 0}
    for i, b in enumerate(case["blocks"]):
        heads = [case["sched"][a] if a < len(case["sched"]) else zero
                 for a in range(b["start"], b["start"] + W.HN)]
        out.append(f"b {i} {block_word(b, heads, tbase[i], W, case['pulses']):x}")
    for i, t in enumerate(tg):
        out.append(f"g {i} {target_word(t, W):x}")
    steps = case.get("steps", [])
    for i in range(nslots):
        for j in range(nlevels):
            v = steps[i][j] if i < len(steps) and j < len(steps[i]) else 0
            out.append(f"k {i} {j} {v}")
    out.append(f"d {case['nP']} {case['nS']} {case['nB']}")
    pw_mask, sw_mask = (1 << W.pw) - 1, (1 << W.sw) - 1
    prev = -1
    for t, cmds, bus in case["inputs"]:
        starts = 0
        sl, fr, bs = {}, {}, {}
        for c in cmds:                     # last write wins within a cycle
            if c[0] == "start":
                starts += 1
                if starts > 1:
                    raise ValueError("more than one start command in a cycle")
                p = max(prev + 1, t - early)
                prev = p
                out.append(f"c {p} {c[1]} {t}")
            elif c[0] == "startAt":
                starts += 1
                if starts > 1 or t <= prev:
                    raise ValueError("more than one start command in a cycle")
                prev = t
                out.append(f"c {t} {c[1]} {c[2]}")
            elif c[0] == "slot":
                sl[c[1] % nslots] = c[2] & sw_mask
            elif c[0] == "frame":
                fr[c[1] % nframes] = c[2] & pw_mask
        for b, v in bus:
            if b >= (1 << W.BIW):
                raise ValueError("bus bit index too wide")
            bs[b] = 1 if v else 0
        out += [f"w {t} {i} {v}" for i, v in sl.items()]
        out += [f"f {t} {i} {v}" for i, v in fr.items()]
        out += [f"r {t} {i} {v}" for i, v in bs.items()]
    out.append("run")
    return out
