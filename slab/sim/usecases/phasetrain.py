"""Sideband trains with a hardware phase ledger: emulator check of the phase group at a
realistic size (slab/notes/qick2-phasetrack.md). All calibration numbers are made up.

7 modes, all sidebands on one tone, 400 cycles of 7 pulses (2800 per shot), 30 G (55.8 ns) per
pulse; a qubit tone whose first pulse loads the group and whose last pulse reads the qubit frame
(frame 7) plus a software offset; a rate on every frame; preload, rates and offset differ from
shot to shot. Cases:
  ordered   the cycle is one block of 7 pulses, repeated 400 times;
  random    2800 sidebands in random order (one block);
  branch    200 cycles, a readout, a conditional sideband on bit 1 (that path is 41 G longer,
            so the idle phase differs as well), 200 more cycles.

The emulator plays the program through the players' own loops and lookups. The group model
turns the starts into phases. Both are compared with a software ledger written from the rule
alone, in floating-point degrees, on the circuit replayed from the measured bits:
    phase[j] += rate[j] * (time since the last pulse);  play at phase[mode];
    phase[j] += c[pulse][j] for every j.
"""
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "qick_lib"))

from qick.qick2.player_emu import Cfg, Cmd, Fixed, Lookup, Loop, Tables        # noqa: E402
from qick.qick2.emu import System                                              # noqa: E402
from qick.qick2.phase_engine import Entry, Load, PhaseGroup, degrees, rate_word, word  # noqa: E402

G_HZ = 537.6e6
NM, QF, M = 7, 7, 8
CYC, SLOT, DUR = 400, 30, 26 * 16             # pulse 26 G in a 30 G slot
LAT = 24
SHOTS = 6
WIN = 256
TOL = 0.02                                    # degrees


def program(case, rng):
    """Blocks: name -> (length, repeats, {tone: [(pulse, dt)]}, next)."""
    ring = [(m, m * SLOT) for m in range(NM)]
    pre = (40, 1, {"Q": [(0, 0)]}, None)
    post = (400, 1, {"Q": [(1, 3)]}, "shot")
    if case == "ordered":
        return [pre, (NM * SLOT, CYC, {"S": ring}, None), post]
    if case == "random":
        seq = rng.integers(0, NM, NM * CYC)
        return [pre, (len(seq) * SLOT, 1, {"S": [(int(m), i * SLOT) for i, m in enumerate(seq)]}, None), post]
    half = (NM * SLOT, CYC // 2, {"S": ring}, None)
    return [pre, half, (WIN // 16 + LAT + 30, 1, {"R": [(0, 0)]}, ("bit", 4, 3)),
            (SLOT + 11, 1, {"S": [(NM, 2)]}, None), half, post]


def calibration(rng):
    """Degrees per pulse: rows = pulse entries (7 sidebands, a conditional one), columns =
    frames. 0.01 to 6 degrees, both signs, not symmetric, small non-zero diagonal."""
    c = 10 ** rng.uniform(-2, np.log10(6), (NM + 1, M)) * rng.choice([-1, 1], (NM + 1, M))
    for m in range(NM):
        c[m, m] *= 0.1
    return {"S": c, "R": 10 ** rng.uniform(-1, 1, (1, M)), "Q": np.zeros((2, M))}


def replay(prog, bits):
    """Starts (t, tone, pulse, shot) of the intended circuit, from the bits; t from 0."""
    ev, t, k = [], 0, 0
    for shot in range(SHOTS):
        b = 0
        while True:
            length, reps, tones, nxt = prog[b]
            for _ in range(reps):
                ev += [(t + dt, tn, p, shot) for tn, l_ in tones.items() for p, dt in l_]
                t += length
            if nxt == "shot":
                break
            if nxt is None:
                b += 1
            else:
                b = nxt[2] if bits[k] else nxt[1]
                k += 1
    return sorted(ev), k


READ = {("S", m): m for m in range(NM)}
READ.update({("S", NM): 4, ("Q", 1): QF})


def ledger(ev, cal, shots, idle=True, diag=True, transpose=False, preload=True, offset=True):
    """The software ledger (degrees). Returns the phases played, and the ledger one cycle
    after the last pulse."""
    ph, rate, last, out = np.zeros(M), np.zeros(M), 0, []
    for t, tn, p, shot in ev:
        dt, last = (t - last) / G_HZ, t
        if idle:
            ph = ph + 360.0 * rate * dt
        if (tn, p) == ("Q", 0):
            ph = np.array(shots[shot]["pre"]) if preload else np.zeros(M)
            rate = np.array(shots[shot]["rate"])
        r = READ.get((tn, p))
        out.append(None if r is None else
                   ph[r] + (shots[shot]["off"] if tn == "Q" and offset else 0.0))
        c = cal[tn][p].copy()
        if transpose and tn == "S" and p < NM:
            c[:NM] = cal["S"][:NM, p]
        if not diag and tn == "S" and p < NM:
            c[p] = 0
        ph = ph + c
    return out, ph + 360.0 * rate / G_HZ * (1 if idle else 0)


def err(deg_a, deg_b):
    return abs((deg_a - deg_b + 180.0) % 360.0 - 180.0)


def run(case, seed=3):
    rng = np.random.default_rng(seed)
    prog, cal = program(case, rng), calibration(rng)
    shots = [dict(pre=rng.uniform(-180, 180, M), rate=rng.uniform(-50e3, 50e3, M),   # Hz
                  off=rng.uniform(-180, 180)) for _ in range(SHOTS)]
    s = System(seed=seed)
    g = PhaseGroup(M)
    for tn in "SQR":
        t = Tables(Cfg())
        if tn == "R":
            t.pulse(freq=0x0800_0000, gain=1, env=0, dur=WIN)
        else:
            for p in range(len(cal[tn])):                   # a frequency per sideband
                t.pulse(freq=0x0A00_0000 + 0x0123_4560 * p, gain=9000, env=0, dur=DUR if tn == "S" else 160)
        for i, (length, reps, tones, nxt) in enumerate(prog):
            nx = (Fixed(i + 1) if nxt is None else Loop(0, SHOTS, 0, None) if nxt == "shot"
                  else Lookup((0,), (nxt[1], nxt[2])))
            t.block(tones.get(tn, []), length=length, reps=reps, next=nx)
        ents = {p: Entry(read=r) for (n, p), r in READ.items() if n == tn}
        if tn == "Q":
            ents = {0: Entry(load=True), 1: Entry(read=QF, offset=True)}
        g.tone(tn, [[word(x) for x in row] for row in cal[tn]], entries=ents)
        s.readout(tn, t, latency=LAT) if tn == "R" else s.tone(tn, t)
    s.measure_with(lambda w, ctx: int(ctx.rng.random() < 0.5))
    for tn in "SQR":
        s.send(0, tn, Cmd.start(0))
    res = s.run(SHOTS * sum(b[0] * b[1] for b in prog) + 500)
    bits = [int(m.bit) for m in res.measurements]
    emu = sorted((int(r["t"]), tn, int(r["pulse"]), int(r["dur"])) for tn in "SQR" for r in res[tn].pulses())
    t0 = emu[0][0]
    want, used = replay(prog, bits)
    same = [(t - t0, tn, p) for t, tn, p, _ in emu] == [e[:3] for e in want] and used == len(bits)
    loads = [Load([word(x) for x in q["pre"]], [rate_word(x, G_HZ) for x in q["rate"]],
                  [0] * QF + [word(q["off"])]) for q in shots]
    frames, bank = g.resolve(emu, loads)

    def worst(**kw):
        ph, _ = ledger(want, cal, shots, **kw)
        e = [err(degrees(f), p) for f, p in zip(frames, ph) if p is not None]
        return max(e), sum(x > TOL for x in e), len(e)
    e, nbad, n = worst()
    _, end = ledger(want, cal, shots)
    eb = max(err(degrees(b), x) for b, x in zip(bank, end))
    mut = {k: worst(**kw)[1] for k, kw in (
        ("no idle rate", dict(idle=False)), ("no diagonal", dict(diag=False)),
        ("matrix transposed", dict(transpose=True)), ("no preload", dict(preload=False)),
        ("no software offset", dict(offset=False)))}
    faults = [tn for tn in "SQR" if res[tn].first is not None]
    ok = same and not faults and nbad == 0 and eb < TOL and all(mut.values())
    print("%s %-8s %d shots, %d pulses, bits %s: starts = circuit: %s; %d reads, worst %.4f deg; "
          "bank readback worst %.4f deg; flags %s; mutants, reads off: %s"
          % ("PASS" if ok else "FAIL", case, SHOTS, len(emu), bits or "-", same, n, e, eb,
             faults or "none", mut))
    if case == "branch":                                   # what a compile-time ledger would play
        # same pulses, but the ledger assumes bit 0 everywhere (no conditional pulse, no extra gap)
        ref, _ = replay(prog, [0] * len(bits))
        a = [p for p, ev in zip(ledger(want, cal, shots)[0], want) if p is not None and ev[1:3] != ("S", NM)]
        b = [p for p in ledger(ref, cal, shots)[0] if p is not None]
        print("INFO compile-time ledger that assumes bit 0: %d of %d reads off by more than %.2f deg, worst %.0f"
              % (sum(err(x, y) > TOL for x, y in zip(a, b)), len(b), TOL, max(err(x, y) for x, y in zip(a, b))))
        ok = ok and 0 < sum(bits) < len(bits) and len(a) == len(b)
    return ok


if __name__ == "__main__":
    r = [run(c) for c in ("ordered", "random", "branch")]
    print("SUMMARY: %d/%d pass" % (sum(r), len(r)))
    sys.exit(0 if all(r) else 1)
