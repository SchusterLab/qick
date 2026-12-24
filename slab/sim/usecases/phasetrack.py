"""Deterministic Stark phases on M mode frames, under branching: emulator check of the
phase-group design (slab/notes/qick2-phasetrack.md, model qick.qick2.phase_engine).

A multimode-like program runs in the system emulator (players with lookups, a readout
stand-in, a counted loop and a repeat-until-success loop whose count depends on results):
- block A: a qubit x90, then a sideband to every one of M = 12 modes, back to back (2 G);
- block B: a sideband to one mode whose length is swept shot by shot (slot), so its Stark
  phase is (rate x length), read with its own increment applied first ("before");
- block MEAS: a readout window (its drive imparts a Stark phase too); on bit 1 a conditional
  sideband + x90 and measure again (repeat until 0, a variable count), on bit 0 a closing
  block, then the next shot (40 shots).
Every pulse adds a calibrated vector of 12 phase increments (constant + rate x duration) to
all modes. Case "1tone": all sidebands and gates on one tone. Case "3tone": sidebands to
modes 0-5 on tone A, 6-11 on tone B (interleaved one cycle apart, and starting together on
some cycles), qubit gates on tone Q, readout drive in the group as well.

Checks: (1) the emulated pulse list (every tone, after the players' branches) equals the
intended circuit replayed independently in Python from the measured bits; (2) the frame each
pulse reads, from the phase-group model on the emulated start events, equals the exact phase
computed gate by gate from the intended circuit (sum of every earlier pulse's increment);
(3) no player flag. Exit 0 if every check passes.
"""
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "qick_lib"))

from qick.qick2.player_emu import Cfg, Cmd, Fixed, Lookup, Loop, Slot, Tables   # noqa: E402
from qick.qick2.emu import System                                              # noqa: E402
from qick.qick2.phase_engine import Entry, PhaseGroup                          # noqa: E402

M = 12
SHOTS = 40
F0 = 0x1000_0000
LAT = 24
W32 = (1 << 32) - 1
A_, B_, MEAS, COND, DONE = 0, 1, 2, 3, 4
LA, LM, LC, LD = 30, 64, 8, 8
DUR0, DSTEP = 32, 16                  # swept sideband: 32 + 16 s samples
LB = (DUR0 + DSTEP * (SHOTS - 1)) // 16 + 4
LEN = {A_: LA, B_: LB, MEAS: LM, COND: LC, DONE: LD}
NEXT = {A_: Fixed(B_), B_: Fixed(MEAS), MEAS: Lookup((0,), (DONE, COND)), COND: Fixed(MEAS),
        DONE: Loop(0, SHOTS, A_, None)}


def spec(case):
    """Per channel: pulses [(name, dur or 'slot', read mode or None, before)] and blocks
    {block: [(pulse name, dt)]}."""
    sb = lambda m: ("sb%d" % m, 32, m, False)                                    # noqa: E731
    if case == "1tone":
        pulses = {"T": [("x90", 32, None, False)] + [sb(m) for m in range(M)]
                  + [("sbv", "slot", 3, True), ("sbc", 32, 5, False)]}
        blocks = {"T": {A_: [("x90", 0)] + [("sb%d" % m, 2 + 2 * m) for m in range(M)],
                        B_: [("sbv", 0)],
                        MEAS: [],
                        COND: [("sbc", 0), ("x90", 2)],
                        DONE: [("sb1", 0), ("sb2", 2), ("x90", 4)]}}
    else:
        pulses = {"A": [sb(m) for m in range(6)] + [("sbv", "slot", 3, True), ("sbc", 32, 5, False)],
                  "B": [sb(m) for m in range(6, 12)] + [("sbf", 48, 8, True)],
                  "Q": [("x90", 32, None, False)]}
        blocks = {"A": {A_: [("sb%d" % m, 2 * m) for m in range(6)], B_: [("sbv", 0)], MEAS: [],
                        COND: [("sbc", 0)], DONE: [("sb1", 1)]},
                  "B": {A_: [("sb%d" % m, 1 + 2 * (m - 6)) for m in range(6, 12)], B_: [("sbf", 0)],
                        MEAS: [], COND: [], DONE: [("sb7", 0)]},
                  "Q": {A_: [("x90", 0), ("x90", 14)], B_: [], MEAS: [], COND: [("x90", 2)],
                        DONE: [("x90", 2)]}}
    pulses["R"] = [("win", 256, None, False)]
    blocks["R"] = {A_: [], B_: [], MEAS: [("win", 0)], COND: [], DONE: []}
    return pulses, blocks


def build(case, seed=11):
    pulses, blocks = spec(case)
    c = Cfg()
    s = System(seed=seed)
    rng = np.random.default_rng(seed)
    g = PhaseGroup(M)
    calib = {}
    for ch, plist in pulses.items():
        t = Tables(c)
        idx = {}
        for name, dur, read, before in plist:
            d = Slot(2) if dur == "slot" else dur
            if ch == "R":
                idx[name] = t.pulse(freq=0x0800_0000, gain=1, env=0, dur=d)       # env 0 = bus bit 0
            else:
                idx[name] = t.pulse(freq=F0 + 4096 * len(idx), gain=12000, env=0, dur=d)
        for b in range(5):
            t.block([(idx[n], dt) for n, dt in blocks[ch][b]], length=LEN[b], next=NEXT[b])
        if any(d == "slot" for _, d, _, _ in plist):
            t.step(2, 0, DSTEP)
        Cc = rng.integers(0, 1 << 32, size=(len(plist), M), dtype=np.uint64).astype(object)
        Rr = rng.integers(0, 1 << 20, size=(len(plist), M), dtype=np.uint64).astype(object)   # turn / sample
        ents = {idx[n]: Entry(read=r, before=bf) for n, _, r, bf in plist}
        g.tone(ch, Cc, Rr, ents)
        calib[ch] = (idx, Cc, Rr, {n: (r, bf) for n, _, r, bf in plist})
        if ch == "R":
            s.readout(ch, t, latency=LAT)
        else:
            s.tone(ch, t)
    s.measure_with(lambda w, ctx: int(ctx.rng.random() < 0.4))
    for ch in pulses:
        cmds = [Cmd.slot(2, DUR0)] if any(d == "slot" for _, d, _, _ in pulses[ch]) else []
        s.send(0, ch, *cmds, Cmd.start(A_))
    return s, g, pulses, blocks, calib


def intended(blocks, bits, t0, pulses):
    """The program replayed in plain Python from the measured bits: (t, ch, name, dur)."""
    durs = {ch: {n: d for n, d, _, _ in pl} for ch, pl in pulses.items()}
    ev, t, k = [], t0, 0
    for shot in range(SHOTS):
        b = A_
        while True:
            for ch, bl in blocks.items():
                for n, dt in bl[b]:
                    d = durs[ch][n]
                    ev.append((t + dt, ch, n, DUR0 + DSTEP * shot if d == "slot" else d))
            t += LEN[b]
            if b == A_:
                b = B_
            elif b == B_:
                b = MEAS
            elif b == MEAS:
                bit = bits[k]
                k += 1
                b = COND if bit else DONE
            elif b == COND:
                b = MEAS
            else:
                break
    return ev, k


def exact_phases(ev, calib, lag=1, rates=True, before=True):
    """Gate by gate: each pulse's read frame = sum of the increments of every pulse that
    started strictly earlier (+ its own if 'before'), mod 2^32. Written independently of
    phase_engine (plain loops on the intended circuit)."""
    inc = []
    for t, ch, n, d in ev:
        idx, Cc, Rr, rd = calib[ch]
        p = idx[n]
        inc.append([(int(Cc[p][m]) + (int(Rr[p][m]) * d if rates else 0)) & W32 for m in range(M)])
    # a pulse at t sees every increment of pulses started at or before t - lag (lag 1: the rule)
    out = {}
    for i in range(len(ev)):
        r, bf = calib[ev[i][1]][3][ev[i][2]]
        if r is None:
            continue
        v = sum(inc[j][r] for j in range(len(ev)) if ev[j][0] <= ev[i][0] - lag)
        out[i] = (v + (inc[i][r] if (bf and before) else 0)) & W32
    return out


def run(case):
    s, g, pulses, blocks, calib = build(case)
    t1 = time.time()
    res = s.run(SHOTS * (LA + LB + 12 * (LM + LC) + LD) + 2000)
    secs = time.time() - t1
    bits = [int(m.bit) for m in res.measurements]
    names = {ch: {v: k for k, v in calib[ch][0].items()} for ch in pulses}
    emu = []
    for ch in pulses:
        p = res[ch].pulses()
        for r in p:
            emu.append((int(r["t"]), ch, names[ch][int(r["pulse"])], int(r["dur"])))
    t0 = min(e[0] for e in emu)
    want, used = intended(blocks, bits, t0, pulses)
    same_list = sorted(emu) == sorted(want)
    # phase group on the emulated start events
    events = [(t, ch, calib[ch][0][n], d) for t, ch, n, d in emu]
    frames, _ = g.resolve(events)
    ex = exact_phases(emu, calib)
    reads = [i for i in range(len(emu)) if frames[i] is not None]
    mism = [i for i in reads if frames[i] != ex.get(i)]
    flags = {ch: str(res[ch].flags) for ch in pulses if res[ch].first is not None}
    rus = []
    k = 0
    for b in bits:                              # repeat-until-success counts per shot
        k += b
        if not b:
            rus.append(k)
            k = 0
    xcyc = sum(1 for i in reads for j in range(len(emu))
               if emu[j][0] == emu[i][0] - 1 and emu[j][1] != emu[i][1])
    same_t = sum(1 for i in range(len(emu)) for j in range(i) if emu[i][0] == emu[j][0])
    mut = {}
    for nm, kw in (("no rate term", dict(rates=False)), ("updates 3 cycles late", dict(lag=3)),
                   ("own increment ignored", dict(before=False))):
        exm = exact_phases(emu, calib, **kw)
        mut[nm] = sum(1 for i in reads if frames[i] != exm.get(i))
    ok = same_list and not mism and not flags and used == len(bits) and len(reads) > 0 and all(mut.values())
    print(("PASS " if ok else "FAIL ") + "phasetrack %s: M=%d, %d pulses (%d read a mode frame), "
          "%d windows, repeat-until-success counts per shot %s..%s (mean %.2f), pulse list = intended: %s, "
          "frames = exact: %d/%d, pulses reading 1 cycle after another tone's pulse: %d, same-cycle "
          "starts across tones: %d, flags: %s, emu %.2f s; mutants caught (reads differing): %s"
          % (case, M, len(emu), len(reads), len(bits), min(rus), max(rus), np.mean(rus), same_list,
             len(reads) - len(mism), len(reads), xcyc, same_t, flags or "none", secs, mut))
    return ok


def negative():
    """The same 1-tone program with phases tracked at compile time along the branch-free
    path (every MEAS taken as bit 0, no conditional pulses): how many frames go wrong."""
    s, g, pulses, blocks, calib = build("1tone")
    res = s.run(SHOTS * (LA + LB + 12 * (LM + LC) + LD) + 2000)
    bits = [int(m.bit) for m in res.measurements]
    names = {ch: {v: k for k, v in calib[ch][0].items()} for ch in pulses}
    emu = [(int(r["t"]), ch, names[ch][int(r["pulse"])], int(r["dur"]))
           for ch in pulses for r in res[ch].pulses()]
    t0 = min(e[0] for e in emu)
    nominal, _ = intended(blocks, [0] * len(bits), t0, pulses)
    exn = exact_phases(nominal, calib)
    ex = exact_phases(emu, calib)
    # compare in program order per (shot, block position): the k-th reading pulse of each name
    def seqs(ev, ph):
        out = {}
        for i in sorted(ph, key=lambda i: ev[i][0]):
            out.setdefault(ev[i][2], []).append(ph[i])
        return out
    a, b = seqs(emu, ex), seqs(nominal, exn)
    wrong = sum(1 for n in b for x, y in zip(a.get(n, []), b[n]) if x != y)
    total = sum(len(b[n]) for n in b)
    print("INFO compile-time tracking along the bit-0 path (actual bits had %d ones): %d of %d frame "
          "reads wrong" % (sum(bits), wrong, total))
    return wrong > 0


if __name__ == "__main__":
    ok = run("1tone") & run("3tone")
    ok &= negative()
    print("SUMMARY:", "pass" if ok else "FAIL")
    sys.exit(0 if ok else 1)
