"""Replay cases without ramps, for builds with CHIRP = 0 (and the short datapath of SLIM).

    python noramps.py OUT.json CASES.json [CASES.json ...]

Every case is first run as it is through the emulator (qick.qick2.player_emu), which must give
the case's own expected log, flags and first fault; then the frequency and gain rates are set
to 0 and the ramp end to coherent in its pulse table, and the emulator's run of that is the
expected result.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from examples import to_case, Cfg, Tables, Slot, Stop, Fixed, Lookup, Loop, Inp, Cmd, Entry, Block  # noqa: E402
from qick.qick2.player_emu import Pulse  # noqa: E402

SRC = ("freq", "phase", "gain", "dur", "inc", "frate", "grate")


def src(v):
    return Slot(v["slot"]) if "slot" in v else v["imm"]


def nxt(n):
    if "stop" in n:
        return Stop()
    if "fixed" in n:
        return Fixed(n["fixed"])
    if "bits" in n:
        return Lookup(tuple(n["bits"]), tuple(n["tgt"]))
    return Loop(*n["loop"])


def tables(c):
    k = c["cfg"]
    tb = Tables(Cfg(**k))
    tb.pulses = [Pulse(**{f: src(v) if f in SRC else v for f, v in p.items()}) for p in c["pulses"]]
    tb.sched = [Entry(e["pulse"], e["dt"], e["sub"]) for e in c["sched"]]
    tb.blocks = [Block(b["start"], b["n"], b["len"], b["reps"], b["lvl"], nxt(b["next"])) for b in c["blocks"]]
    for i, row in enumerate(c.get("steps", [])):
        for j, v in enumerate(row):
            tb.steps[(i, j)] = v
    tb.nP, tb.nS, tb.nB = c["nP"], c["nS"], c["nB"]
    return tb


def inputs(c):
    return {t: Inp(cmds=[Cmd(*m) for m in cmds], bus=[(b, bool(v)) for b, v in bus]) for t, cmds, bus in c["inputs"]}


def main():
    out, bad = [], 0
    for fn in sys.argv[2:]:
        for c in json.load(open(fn)):
            same = json.loads(json.dumps(to_case(c["name"], tables(c), inputs(c), c["ncycles"])))
            if any(same["expect"][k] != c["expect"][k] for k in ("log", "flags", "first")):
                bad += 1
                if bad <= 10:
                    print(f"{fn} {c['name']}: the emulator does not reproduce the case")
            for p in c["pulses"]:
                p["frate"], p["grate"], p["rampEnd"] = {"imm": 0}, {"imm": 0}, "coherent"
            out.append(to_case(c["name"], tables(c), inputs(c), c["ncycles"]))
    with open(sys.argv[1], "w") as f:
        json.dump(out, f)
    print(f"{len(out)} cases without ramps; {bad} not reproduced with them")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
