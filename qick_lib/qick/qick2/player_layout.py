"""Word layouts of qick2_player's table write ports (firmware/ip/qick2_player_v1/src/
qick2_player.sv: pulse_t, entry_t, block_t, target_t), from the emulator's table format.

Fields are listed least significant first, the reverse of the SystemVerilog typedefs.
``tables_dict`` turns ``player_emu.Tables`` into the JSON form of the model's export
(the form the replay benches load); ``table_images`` turns that into the words of each
table, the slot steps and the loaded depths.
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
    FIW: int = 2         # 4 with FRM = 1: frame index, and the load flag on top
    LIW: int = 2
    LW: int = 4          # lookup width (0, 2 or 4 result bits)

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


WHEN = {"none": 0, "before": 1, "after": 2, "set": 3}


def pulse_word(p, W):
    f = []
    f += _src(p["freq"], W.pw, W)
    f += _src(p["phase"], W.pw, W)
    f += _src(p["gain"], W.GIMW, W)
    f += [(p["env"], W.EW)]
    f += _src(p["dur"], W.DIMW, W)
    if (p.get("load") or p["when"] == "set") and W.FIW < 4:
        raise ValueError("this image has no frame ledger (player.frames): no 'set', no load")
    f += [(p["frame"] | (8 if p.get("load") else 0), W.FIW)]
    f += _src(p["inc"], W.pw, W)
    f += [(WHEN[p["when"]], 2)]
    f += [(0 if p["toff"] is None else p["toff"], W.SIW), (0 if p["toff"] is None else 1, 1)]
    f += _src(p["frate"], W.pw + W.rf, W)
    f += _src(p["grate"], W.gw + W.rf, W)
    f += [({"coherent": 0, "toFrame": 1, "toFrameStart": 2}[p["rampEnd"]], 2)]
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


def block_word(b, tbase, W):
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
    if b.get("stream") or b.get("open") is not None:        # player with STREAM = 1 (six bits on top)
        op = b.get("open")
        f += [(1 if b.get("stream") else 0, 1), (0 if op is None else 1, 1), (op or 0, 4)]
    return pack(f)[0]


def target_word(t, W):
    return pack([(0 if t is None else t, W.BAW), (1 if t is None else 0, 1)])[0]


def _jsrc(v):
    from .player_emu import Slot
    return {"slot": v.i} if isinstance(v, Slot) else {"imm": v}


def _jnext(n):
    from .player_emu import Stop, Fixed, Lookup
    if isinstance(n, Stop):
        return {"stop": True}
    if isinstance(n, Fixed):
        return {"fixed": n.b}
    if isinstance(n, Lookup):
        return {"bits": list(n.bits), "tgt": list(n.tgt)}
    return {"loop": [n.lvl, n.count, n.body, n.exit]}


def tables_dict(tb):
    """player_emu.Tables -> the tables part of a model case (JSON form)."""
    c = tb.cfg
    return {
        "pulses": [{"freq": _jsrc(p.freq), "phase": _jsrc(p.phase), "gain": _jsrc(p.gain), "env": p.env,
                    "dur": _jsrc(p.dur), "frame": p.frame, "inc": _jsrc(p.inc), "when": p.when,
                    "toff": p.toff, "frate": _jsrc(p.frate), "grate": _jsrc(p.grate),
                    "rampEnd": p.rampEnd, **({"load": True} if p.load else {})} for p in tb.pulses],
        "sched": [{"pulse": e.pulse, "dt": e.dt, "sub": e.sub} for e in tb.sched],
        "blocks": [{"start": b.start, "n": b.n, "len": b.len, "reps": b.reps, "lvl": b.lvl,
                    "next": _jnext(b.next)} for b in tb.blocks],
        "steps": [[tb.get_step(i, j) for j in range(c.nLevels)] for i in range(c.nSlots)],
        "nP": tb._depth(tb.nP, tb.pulses), "nS": tb._depth(tb.nS, tb.sched),
        "nB": tb._depth(tb.nB, tb.blocks),
    }


def table_images(case, W):
    """Words of the four tables, the slot steps and the depths of a case (JSON form):
    {"pulse": [...], "sched": [...], "block": [...], "target": [...],
     "steps": [(slot, level, value)], "depths": (nP, nS, nB)}."""
    tg, tbase = [], []
    for b in case["blocks"]:
        tbase.append(len(tg))
        if "bits" in b["next"]:
            tg.extend(b["next"]["tgt"])
    steps = case.get("steps", [])
    return {
        "pulse": [pulse_word(p, W) for p in case["pulses"]],
        "sched": [entry_word(e, W, case["pulses"]) for e in case["sched"]],
        "block": [block_word(b, tbase[i], W) for i, b in enumerate(case["blocks"])],
        "target": [target_word(t, W) for t in tg],
        "steps": [(i, j, v) for i, row in enumerate(steps) for j, v in enumerate(row)],
        "depths": (case["nP"], case["nS"], case["nB"]),
    }
