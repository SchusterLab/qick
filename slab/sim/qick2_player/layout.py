"""The replay benches' vector files, from model cases (the JSON of ``lake exe player
export``). The word layouts are in qick_lib/qick/qick2/player_layout.py.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "qick_lib"))
from qick.qick2.player_layout import (  # noqa: E402,F401
    Widths, pack, pulse_word, entry_word, entry_fields, block_word, target_word)


def case_vectors(case, W, nslots, nlevels, nframes, early=0):
    """Lines of the bench's vector file for one case. A start command carries its time:
    the model's ``start`` at cycle t has time t + cnotice and is presented up to ``early``
    cycles before t (in time order, one per cycle), as a conductor may send it; the run
    must not change. A ``startAt`` command (time given, arriving now) is presented in its
    own cycle with its time."""
    cn = case["cfg"]["cnotice"]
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
    for i, b in enumerate(case["blocks"]):
        out.append(f"b {i} {block_word(b, tbase[i], W):x}")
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
        tw = None
        for c in cmds:                     # last write wins within a cycle
            if c[0] == "start":
                starts += 1
                if starts > 1:
                    raise ValueError("more than one start command in a cycle")
                p = max(prev + 1, t - early)
                prev = p
                out.append(f"c {p} {c[1]} {t + cn}")
            elif c[0] == "startAt":
                starts += 1
                if starts > 1 or t <= prev:
                    raise ValueError("more than one start command in a cycle")
                prev = t
                out.append(f"c {t} {c[1]} {c[2]}")
            elif c[0] == "slot":
                if tw is not None:
                    raise ValueError("an untimed slot write after a timed one in a cycle")
                sl[c[1] % nslots] = c[2] & sw_mask
            elif c[0] == "slotAt":
                if tw is not None:
                    raise ValueError("more than one timed slot write in a cycle")
                tw = (c[1] % nslots, c[2] & sw_mask, c[3])
            elif c[0] == "frame":
                fr[c[1] % nframes] = c[2] & pw_mask
        for b, v in bus:
            if b >= (1 << W.BIW):
                raise ValueError("bus bit index too wide")
            bs[b] = 1 if v else 0
        out += [f"w {t} {i} {v}" for i, v in sl.items()]
        if tw is not None:
            out.append(f"W {t} {tw[0]} {tw[1]} {tw[2]}")
        out += [f"f {t} {i} {v}" for i, v in fr.items()]
        out += [f"r {t} {i} {v}" for i, v in bs.items()]
    # start commands for the RTL only (not in the model: one the RTL must drop, queue full)
    used = {int(l.split()[1]) for l in out if l.startswith("c ")}
    for p, b, tm in case.get("rtlOnly", []):
        if p in used:
            raise ValueError("an RTL-only start command in a cycle with another")
        out.append(f"c {p} {b} {tm}")
    out.append("run")
    return out
