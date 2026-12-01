"""Random tone-player programs for differential tests of the fast emulator.

A port of the Lean model's generator (``slab/verify/qick2-player/QickPlayer/Gen.lean``:
``randCfg``, ``randPulse``, ``randTables``, ``randInputs``, ``randSteps``) with the same
distributions, plus a *long* mode that the fast emulator's shortcuts need: more
repetitions, counted loops, long blocks and waits, and runs thousands of cycles long, so
that idle stretches are skipped and repeating iterations are taken in closed form. The
Lean generator itself is used through its export (``lake exe player export``) by
``diff.py``; this one exists because the model's exports are short (60 to 150 cycles).

``case(seed, fault, long)`` returns (tables, inputs, ncycles).
"""
from __future__ import annotations

import random
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "qick_lib"))

from qick.qick2.player_emu import (Cfg, Tables, Pulse, Entry, Block, Slot, Stop, Fixed,  # noqa: E402
                                   Lookup, Loop, Inp, Cmd)


class R:
    def __init__(self, seed):
        self.r = random.Random(seed)

    def rnd(self, lo, hi):
        return self.r.randint(lo, hi) if hi >= lo else lo

    def chance(self, pct):
        return self.r.randrange(100) < pct


def rand_cfg(g: R, default=False) -> Cfg:
    if default:
        return Cfg(overlapOK=g.chance(25), lw=g.rnd(0, 4))
    pipe = g.rnd(1, 6)
    kE = pipe + g.rnd(2, 4)
    return Cfg(spc=g.rnd(1, 4), pw=g.rnd(3, 8), nFrames=g.rnd(1, 3), nSlots=g.rnd(1, 4),
               overlapOK=g.chance(25), rf=g.rnd(0, 3), gw=g.rnd(4, 10), sw=g.rnd(3, 10),
               nLevels=g.rnd(1, 3), kE=kE, pipe=pipe, fifo=pipe + g.rnd(2, 8), dq=g.rnd(3, 5),
               dlead=kE + g.rnd(1, 6), cnotice=kE + g.rnd(0, 6), lw=g.rnd(0, 4), lmin=g.rnd(0, 5))


def rand_src(g, hi, slot_pct=25):
    if g.chance(slot_pct):
        return Slot(g.rnd(0, 5))
    return g.rnd(0, hi)


def rand_pulse(g, c: Cfg, fault: bool, long: bool) -> Pulse:
    w = g.rnd(0, 2)
    long_dur = g.chance(20)
    d1 = g.rnd(1, 3 * c.spc)
    d2 = g.rnd(1, c.spc)
    has_t = g.chance(15)
    ts = g.rnd(0, 4)
    ramp = g.chance(30)
    fr = rand_src(g, c.emask - 1)
    gr = rand_src(g, (1 << (c.gw + c.rf)) - 1)
    to_f, to_f0 = g.chance(50), g.chance(50)
    dslot = g.chance(10)
    dsl = g.rnd(0, 4)
    return Pulse(freq=rand_src(g, c.mask - 1), phase=rand_src(g, c.mask - 1), gain=rand_src(g, 1000),
                 env=g.rnd(0, 7),
                 dur=Slot(dsl) if dslot else (d1 if (fault or long) and long_dur else d2),
                 frate=fr if ramp else 0, grate=gr if ramp else 0,
                 rampEnd=("toFrameStart" if to_f0 else "toFrame") if to_f else "coherent",
                 frame=g.rnd(0, 2), inc=rand_src(g, c.mask - 1),
                 when=("none", "before", "after")[w], toff=ts if has_t else None)


def rand_tables(g, c: Cfg, fault: bool, long: bool) -> Tables:
    tb = Tables(c)
    nP = g.rnd(1, 4)
    for _ in range(nP):
        tb.pulses.append(rand_pulse(g, c, fault, long))
    nB = g.rnd(1, 4 if not long else 5)
    for i in range(nB):
        n = g.rnd(0, 4 if not long else 6)
        start = len(tb.sched)
        dt = g.rnd(0, 2)
        for _ in range(n):
            pi = nP if fault and g.chance(5) else g.rnd(0, nP - 1)
            tb.sched.append(Entry(pi, dt, g.rnd(0, c.spc - 1)))
            dt += 0 if fault and g.chance(10) else g.rnd(1, 3)
        if fault and g.chance(10):
            ln = g.rnd(0, dt + 1)
        else:
            ln = dt + g.rnd(0, 3)
            if long and g.chance(20):
                ln = dt + g.rnd(0, 2000)          # a wait
        if ln < 2 and not fault:
            ln = 2
        reps = g.rnd(0, 3) if not long or g.chance(40) else g.rnd(0, 60)

        def fwd(lo):
            if lo >= nB:
                return None
            if fault and g.chance(10):
                return g.rnd(0, nB)
            if g.chance(30):
                return None
            return g.rnd(lo, nB - 1)

        r = g.rnd(0, 2)
        lvl = g.rnd(0, 3) if g.chance(40) else None
        if g.chance(20 if not long else 35):
            r = 3
        if r == 2 and c.lw == 0:
            r = 1
        if r == 3:
            body = g.rnd(0, nB - 1) if fault else g.rnd(0, i)
            cnt = g.rnd(0, 3) if not long or g.chance(30) else g.rnd(0, 40)
            nxt = Loop(g.rnd(0, 3), cnt, body, fwd(i + 1))
        elif r == 0:
            nxt = Stop()
        elif r == 1:
            b = fwd(i + 1)
            nxt = Fixed(b) if b is not None else Stop()
        else:
            k = g.rnd(1, min(2, c.lw))
            bits = tuple(g.rnd(0, 3) for _ in range(k))[::-1]
            m = (1 << k) - 1 if fault and g.chance(10) else 1 << k
            nxt = Lookup(bits, tuple(fwd(i + 1) for _ in range(m))[::-1])
        tb.blocks.append(Block(start, n, ln, reps, lvl, nxt))
    tb.nP = nP
    tb.nS = len(tb.sched) - 1 if fault and tb.sched and g.chance(10) else len(tb.sched)
    tb.nB = nB - 1 if fault and g.chance(5) else nB
    for i in range(c.nSlots):
        for j in range(c.nLevels):
            big, x, y = g.chance(50), g.rnd(0, c.smask - 1), g.rnd(0, 3)
            tb.steps[(i, j)] = x if big else y
    return tb


def rand_inputs(g, nB, fault, act, ncyc, c: Cfg, use_at, long, one_start=False):
    out = {}
    last_T = 0
    t0 = g.rnd(0, 4)
    t1 = g.rnd(15, act)
    second = g.chance(40)
    timed = g.chance(50)
    nS = max(c.nSlots, 1)
    held = [0] * nS
    any_held = [False] * nS
    quiet_after = act if not long else g.rnd(act, ncyc)
    burst = long and g.chance(30)            # a burst of inputs late in the run

    def mk(b, t):
        nonlocal last_T
        if use_at:
            lo = 0 if g.chance(25) else c.cnotice
            T = max(last_T + 1, t + g.rnd(lo, c.cnotice + 3))
            last_T = T
            return Cmd.start_at(b, T)
        return Cmd.start(b)

    for t in range(ncyc):
        active = t < act or (burst and quiet_after <= t < quiet_after + 30)
        if not active:
            continue
        cmds, bus = [], []
        if g.chance(6):
            cmds.append(Cmd.slot(g.rnd(0, 4), g.rnd(0, 12)))
        if timed and g.chance(8):
            i = g.rnd(0, 4)
            j = i % nS
            lo = 0 if fault and g.chance(25) else c.kE
            T = t + g.rnd(lo, c.kE + 25)
            if fault or not any_held[j] or held[j] < t:
                cmds.append(Cmd.slot_at(i, g.rnd(0, 12), T))
                held[j] = T - c.kE
                any_held[j] = True
        if g.chance(4):
            cmds.append(Cmd.frame(g.rnd(0, 2), g.rnd(0, 255)))
        if t == t0:
            cmds.append(mk(0, t))
        if second and t == t1:
            cmds.append(mk(g.rnd(0, nB - 1), t))
        if fault and g.chance(2):
            b = g.rnd(0, nB)
            if not (one_start and any(m.kind in ("start", "startAt") for m in cmds)):
                cmds.append(mk(b, t))
        for j in range(4):
            if g.chance(15 if fault else 35):
                bus.append((j, g.chance(50)))
        if cmds or bus:
            out[t] = Inp(cmds, bus)
    return out


def case(seed: int, fault: bool, long: bool = False):
    g = R(seed)
    c = rand_cfg(g, default=long and g.chance(30))
    tb = rand_tables(g, c, fault, long)
    use_at = g.chance(30)
    ncyc = g.rnd(60, 400) if not long else g.rnd(500, 20000)
    act = 60 if not long else g.rnd(30, 200)
    ins = rand_inputs(g, len(tb.blocks), fault, act, ncyc, c, use_at, long)
    return tb, ins, ncyc
