"""The phase-tracking trains of phasetrain.py in the players themselves: eight frames per tone with rates and
preload ([player] frames = true, slab/notes/qick2-frames.md), no phase group.

    python frames_ledger.py [JSON]        # JSON: also write two short programs as cases for replay.py (RTL)

Same calibration numbers, circuits and reference ledger as phasetrain.py: 7 modes on the sideband tone S, the
qubit frame read by the qubit tone Q, preload, rates and an offset that differ from shot to shot (written by
commands during the shot before). A pulse changes its own frame itself; the other frames it changes follow as
entries of duration 0, one per cycle, while it plays. Each tone does this for the frames it reads.
  ordered   7-pulse cycle, repeated
  random    2800 pulses in random order, a new order each shot: streamed records with streamed increments
  branch    a readout, a conditional sideband, unequal arms
Compared with the ledger in floating-point degrees on the circuit replayed from the bits; limit 0.01 degree.
"""
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "qick2_player"))
import phasetrain as pt                                                            # noqa: E402
from streaming import LAT, readout_hook                                            # noqa: E402
from qick.qick2.phase_engine import degrees, rate_word, word                       # noqa: E402
from qick.qick2.player_emu import Cfg, Cmd, Fixed, Inp, Lookup, Loop, Slot, Tables  # noqa: E402
from qick.qick2.stream import FULL64, PL, Mem, OpenOrder, StreamPlayer, lockstep, segment   # noqa: E402

TOL = 0.01
NM, M, QF, SLOT = pt.NM, pt.M, pt.QF, pt.SLOT
WIN, HEAD = 16, 3400


def tables(prog, cal, shots, streamed):
    """Tables of S and Q for phasetrain's block list."""
    S, Q = (Tables(Cfg(nFrames=8, ledger=True)) for _ in range(2))
    pulse, upd = {}, {}
    load = [t.pulse(gain=0, dur=0, load=True) for t in (S, Q)]
    for m in range(NM + 1):
        own = 4 if m == NM else m
        pulse["S", m] = S.pulse(freq=0x0A00_0000 + 0x0123_4560 * m, gain=9000, dur=pt.DUR, frame=own, inc=word(cal["S"][m][own]), when="after")
        upd["S", m] = [S.pulse(gain=0, dur=0, frame=k, inc=word(cal["S"][m][k]), when="after") for k in range(M) if k != own]
        upd["Q", m] = [Q.pulse(gain=0, dur=0, frame=QF, inc=word(cal["S"][m][QF]), when="after")]
    meas = S.pulse(gain=1, dur=16 * WIN, frame=7, inc=word(cal["R"][0][7]), when="after")
    upd["S", "R"] = [S.pulse(gain=0, dur=0, frame=k, inc=word(cal["R"][0][k]), when="after") for k in range(7)]
    upd["Q", "R"] = [Q.pulse(gain=0, dur=0, frame=QF, inc=word(cal["R"][0][QF]), when="after")]
    last = Q.pulse(freq=77, gain=5000, dur=160, frame=QF, phase=Slot(1))         # + this shot's offset
    data = []
    for b, (length, reps, tones, nxt) in enumerate(prog):
        es, eq, nx = [], [], Fixed(b + 1)
        if nxt == "shot":
            nx = Loop(0, shots, 0, None)
        elif nxt is not None:
            nx = Lookup((0,), (nxt[1], nxt[2]))
        for tn, l_ in tones.items():
            for p, dt in l_:
                if tn == "Q" and p == 0:
                    es.append((load[0], dt))
                    eq.append((load[1], dt))
                elif tn == "Q":
                    eq.append((last, dt))
                else:
                    k = "R" if tn == "R" else p
                    es += [(meas if k == "R" else pulse["S", p], dt)] + [(u, dt + 1 + i) for i, u in enumerate(upd["S", k])]
                    eq += [(u, dt + 1 + i) for i, u in enumerate(upd["Q", k])]
        if streamed and b == 1:
            data = es
            S.block([], length=8, next=nx)
        else:
            S.block(es, length=length, reps=reps, next=nx)
        Q.block(eq, length=length, reps=reps, next=nx)
    return S, Q, meas, last, data


def run(case, cyc=pt.CYC, nshot=pt.SHOTS, seed=3):
    rng = np.random.default_rng(seed)
    pt.CYC, pt.SHOTS, pt.WIN = cyc, nshot, 16 * WIN
    prog = pt.program(case, rng)
    head = HEAD if case == "random" else 60
    prog[0] = (head,) + prog[0][1:]
    cal = pt.calibration(rng)
    shots = [dict(pre=rng.uniform(-180, 180, M), rate=rng.uniform(-50e3, 50e3, M), off=rng.uniform(-180, 180)) for _ in range(nshot)]
    S, Q, meas, last, recs = tables(prog, cal, nshot, case == "random")
    total = sum(b[0] * b[1] for b in prog)
    # per shot: 16 prepared values per tone and the offset, during the shot before (the first: before the start)
    T0, inp = 200, {}
    for s, q in enumerate(shots):
        at = 0 if s == 0 else T0 + (s - 1) * total + 300
        vals = [word(x) for x in q["pre"]] + [rate_word(x, pt.G_HZ) for x in q["rate"]]
        for k, v in enumerate(vals):
            inp[at + 2 * k] = {i: Inp([Cmd.prepare(k, v)]) for i in (0, 1)}
        inp.setdefault(T0 + s * total + 600, {})[1] = Inp([Cmd.slot(1, word(q["off"]))])
    inp[T0 - 40] = {0: Inp([Cmd.start_at(0, T0)]), 1: Inp([Cmd.start_at(0, T0)])}
    if case == "random":                               # a new order every shot; S streamed with the increments, Q from tables
        nseg, data, orders = 4, [], []
        n = NM * cyc
        for s in range(nshot):
            seq = rng.integers(0, NM, n) if s else np.array([p for p, _ in prog[1][2]["S"]])
            orders.append(seq)
            out = []
            for part in range(nseg):
                r = []
                for i, m in enumerate(seq[part * n // nseg:(part + 1) * n // nseg]):
                    p0 = int(m) * 8 + 1                    # pulse index: load, then per sideband itself and 7 updates
                    r += [(p0 + (j > 0) * j, i * SLOT + j, 0, 3, S.pulses[p0 + j].inc) for j in range(8)]
                out.append(segment(FULL64, n // nseg * SLOT, r))
            data.append(b"".join(out))
        S.blocks[1].reps = nseg
        S = StreamPlayer(S, data, stream=[1])
        S.opens = OpenOrder([0])
        # (Q plays the updates of shot 0's order from its tables in every shot: only its shot 0 is compared)
    else:
        S = StreamPlayer(S, [b""])
    Q = StreamPlayer(Q, [b""])
    bits, end = [], T0 + nshot * total + (nshot + 2) * 50 + 200
    keep = {t: dict(x) for t, x in inp.items()}
    lockstep([S, Q], Mem(PL, 1), end, inp, readout_hook([S, Q], meas, WIN, rng, bits))
    if case == "random":
        want = []
        for s in range(nshot):
            t = s * total
            want += [(t, "Q", 0, s)] + [(t + head + i * SLOT, "S", int(m), s) for i, m in enumerate(orders[s])]
            want.append((t + total - 400 + 3, "Q", 1, s))
        used = 0
    else:
        want, used = pt.replay(prog, bits)
    led, _ = pt.ledger(want, cal, shots)
    evS = [r[1] for r in S.log if r[0] == "pulse" and r[1].dur and r[1].pulse != meas]
    evQ = [r[1] for r in Q.log if r[0] == "pulse" and r[1].dur]
    wS = [(t, p, x) for (t, tn, p, _), x in zip(want, led) if tn == "S"]
    wQ = [(t, x) for (t, tn, p, _), x in zip(want, led) if tn == "Q" and p == 1]
    same = [(e.t - T0, (e.pulse - 1) // 8 if e.pulse < 8 * NM + 1 else NM) for e in evS] == [(t, p) for t, p, _ in wS] and used == len(bits)
    es = [pt.err(degrees((e.frame + e.ph0) % 2 ** 32), x) for e, (_, _, x) in zip(evS, wS)]
    if case == "random":                               # Q plays shot 0's order in every shot: only that shot is comparable
        evQ, wQ = evQ[:1], wQ[:1]
    eq = [pt.err(degrees((e.frame + e.ph0) % 2 ** 32), x) for e, (_, x) in zip(evQ, wQ)]
    # readback of S's eight frames at the end: the ledger at that cycle
    ph, tl = np.zeros(M), 0
    rate = np.zeros(M)
    for t, tn, p, s in want + [(end - T0, "X", 0, 0)]:
        ph, tl = ph + 360.0 * rate * (t - tl) / pt.G_HZ, t
        if (tn, p) == ("Q", 0):
            ph, rate = np.array(shots[s]["pre"]), np.array(shots[s]["rate"])
        ph = ph + (cal[tn][p] if tn in cal else 0)
    eb = max(pt.err(degrees(f), x) for f, x in zip([S.frames.get(k, 0) for k in range(M)], ph))
    faults = [str(p.first) for p in (S, Q) if p.first is not None]
    nol = sum(pt.err(degrees(e.ph0), x) > 1 for e, (_, _, x) in zip(evS, wS))
    ok = same and max(es) < TOL and len(eq) == len(wQ) > 0 and max(eq) < TOL and eb < TOL and not faults and nol > 0.8 * len(evS)
    print("%s %-8s %d shots, %d sidebands, bits %s, circuit exact: %s; worst phase error %.4f deg, qubit tone %.4f deg, "
          "readback of 8 frames %.4f deg; flags %s; without the frames %d are off by more than 1 deg"
          % ("PASS" if ok else "FAIL", case, nshot, len(evS), bits or "-", same, max(es), max(eq), eb, faults or "none", nol))
    return ok, (S, Q, keep, bits, end)


def rtl_cases(path):
    """Short versions of ordered and branch as cases for replay.py: S and Q each alone, the bits as inputs."""
    from examples import to_case
    out = []
    for case in ("ordered", "branch"):
        ok, (S, Q, inp, bits, end) = run(case, cyc=8, nshot=4)
        marks = [r[1].t for r in S.log if r[0] == "pulse" and r[1].gain == 1]
        for i, p in enumerate((S, Q)):
            ins = {t: x[i] for t, x in inp.items() if i in x}
            for t, b in zip(marks, bits):
                ins.setdefault(t + WIN + LAT, Inp()).bus.append((0, bool(b)))
            out.append(to_case("ledger_%s_%s" % (case, "SQ"[i]), p.tb, ins, end))
    json.dump(out, open(path, "w"))


if __name__ == "__main__":
    r = [run(c)[0] for c in ("ordered", "random", "branch")]
    if len(sys.argv) > 1:
        rtl_cases(sys.argv[1])
    print("SUMMARY: %d/%d pass" % (sum(r), len(r)))
    sys.exit(0 if all(r) else 1)
