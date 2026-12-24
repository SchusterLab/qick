"""QICK II use-case checks in the system emulator (qick.qick2.emu, the model of the player
with readout stand-ins and the result bus). Each check builds tables for one use case, runs
it, and checks the flags, the timing and what was played. Numbers in ns assume the first
fridge image's clock, G = 537.6 MHz (1.860 ns per cycle, 16 DAC samples per cycle).

    python usecases.py [name ...]        # default: all

What this emulates is the player model with the result bus wired from the readouts to every
player (the proposal's section 4). The images built so far do not wire it: a readout's bit
reaches the players only through the conductor (see slab/notes/qick2-usecases.md).
"""
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "qick_lib"))

from qick.qick2.player_emu import Cfg, Cmd, Fixed, Lookup, Loop, Slot, Tables  # noqa: E402
from qick.qick2.emu import System                                             # noqa: E402

G_NS = 1000.0 / 537.6
F0 = 0x1000_0000
Q = 1 << 30                     # 90 degrees
LAT = 24                        # readout stand-in: result-bus bit valid 24 cycles after the window
RESULTS = []


def ns(c):
    return c * G_NS


def report(name, ok, **kv):
    RESULTS.append((name, ok, kv))
    print(("PASS " if ok else "FAIL ") + name + ": " + ", ".join("%s=%s" % (k, v) for k, v in kv.items()))


def faults(res, names):
    return {n: str(res[n].first) for n in names if res[n].first is not None}


# ------------------------------------------------------------------------------------- 1
def qec_cycle(rounds=1000, na=4, nd=5, wcyc=161):
    """Repetition-code-like syndrome cycle: na ancilla tones, nd data tones, na readouts.
    Each round: ancilla x90; data 'CZ' pulses (flux stand-ins on the data tones); ancilla
    x90; measure every ancilla (window wcyc cycles = 300 ns); each ancilla's own player
    branches on its own bit to a reset pi or an idle block of the same length (fixed round
    period); every channel loops the round. Checks: no flag on any channel, a reset pulse in
    exactly the rounds whose bit was 1, a constant round period, and the latency from a
    window's last sample to the conditional pulse."""
    c = Cfg()
    GATE, MEAS, RST, IDLE = 0, 1, 2, 3
    LG = 40                                  # gate layer: x90, two CZ slots, x90 (cycles)
    LM = wcyc + LAT + c.dlead + 2            # window, result latency, decision lead
    LR = 12                                  # reset pi (11 cycles) or idle
    period = LG + LM + LR
    names = []
    s = System(seed=5)
    for a in range(na):
        t = Tables(c)
        x90 = t.pulse(freq=F0 + a * 4096, gain=12000, env=0, dur=176)          # 11 cycles
        pi = t.pulse(freq=F0 + a * 4096, gain=24000, env=0, dur=176)
        t.block([(x90, 0), (x90, LG - 12)], length=LG, next=Fixed(MEAS))
        t.block([], length=LM, next=Lookup((a,), (IDLE, RST)))
        t.block([(pi, 0)], length=LR, next=Loop(0, rounds, GATE, None))
        t.block([], length=LR, next=Loop(0, rounds, GATE, None))
        s.tone("anc%d" % a, t)
        r = Tables(c)
        w = r.pulse(freq=0x0800_0000, gain=1, env=a, dur=16 * wcyc)            # env = bus bit
        r.block([], length=LG, next=Fixed(MEAS))
        r.block([(w, 0)], length=LM, next=Lookup((a,), (IDLE, RST)))
        r.block([], length=LR, next=Loop(0, rounds, GATE, None))
        r.block([], length=LR, next=Loop(0, rounds, GATE, None))
        s.readout("ro%d" % a, r, latency=LAT)
        names += ["anc%d" % a, "ro%d" % a]
    for d in range(nd):
        t = Tables(c)
        cz = t.pulse(freq=0, gain=8000, env=0, dur=224)                          # 14-cycle flux pulse
        t.block([(cz, 12), (cz, 26)], length=LG, next=Fixed(1))
        t.block([], length=LM + LR, next=Loop(0, rounds, 0, None))
        s.tone("data%d" % d, t)
        names.append("data%d" % d)

    def model(w, ctx):
        return int(ctx.rng.random() < 0.3)
    s.measure_with(model)
    for n in names:
        s.send(0, n, Cmd.start(0))
    t0 = time.time()
    res = s.run(rounds * period + 2000)
    secs = time.time() - t0
    meas = res.measurements
    ok = not res.any_fault()
    bad = 0
    lat = set()
    for a in range(na):
        bits = [m.bit for m in meas if m.window.ch == "ro%d" % a]
        lasts = [m.window.last for m in meas if m.window.ch == "ro%d" % a]
        p = res["anc%d" % a].pulses()
        pis = p[p["pulse"] == 1]["t"]
        # round k's reset slot starts at the round's measurement block end
        starts = set(int(x) for x in pis)
        for k, (b, last) in enumerate(zip(bits, lasts)):
            t_cond = last + 1 + (LM - wcyc)          # window starts at the block start
            has = any(abs(t - t_cond) <= 2 for t in starts)
            bad += int(has != bool(b))
            if b:
                lat.add(min(abs(t - last) for t in starts))
        if len(bits) != rounds:
            ok = False
    ok = ok and bad == 0
    report("qec_cycle", ok, ancillas=na, data=nd, rounds=rounds, windows=len(meas),
           round_period="%d cyc = %.0f ns" % (period, ns(period)), wrong_resets=bad,
           window_end_to_cond_pulse="%s cyc = %.0f ns" % (sorted(lat), ns(min(lat)) if lat else 0),
           faults=faults(res, names) or "none", emu_s=round(secs, 1))


# ------------------------------------------------------------------------------------- 2
def feedforward(scan=range(40, 56)):
    """A readout of qubit A conditions a pulse on tone B (another player): teleportation-style
    feed-forward. For each gap between A's window end and B's conditional slot, does B decide
    in time (no stale flag) and play the pulse exactly when A's bit is 1?"""
    c = Cfg()
    W = 64
    rows = []
    for gap in scan:
        LM = W + gap
        s = System(seed=3)
        b = Tables(c)
        x = b.pulse(freq=F0, gain=20000, env=0, dur=32)
        b.block([], length=LM, next=Lookup((0,), (2, 1)))
        b.block([(x, 0)], length=8, next=Loop(0, 200, 0, None))
        b.block([], length=8, next=Loop(0, 200, 0, None))
        s.tone("B", b)
        a = Tables(c)
        w = a.pulse(freq=0x0800_0000, gain=1, env=0, dur=16 * W)
        a.block([(w, 0)], length=LM, next=Fixed(1))
        a.block([], length=8, next=Loop(0, 200, 0, None))
        s.readout("A", a, latency=LAT)
        s.measure_with(lambda w_, ctx: int(ctx.rng.random() < 0.5))
        s.send(0, "B", Cmd.start(0))
        s.send(0, "A", Cmd.start(0))
        res = s.run(200 * (LM + 8) + 500)
        bits = [m.bit for m in res.measurements]
        nx = int((res["B"].pulses()["pulse"] == 0).sum())
        rows.append((gap, res["B"].flags.stale, nx == sum(bits)))
    good = [g for g, st, eq in rows if not st and eq]
    gmin = min(good) if good else None
    ok = gmin is not None and all((not st and eq) for g, st, eq in rows if g >= gmin)
    report("feedforward", ok, scan="%d..%d cyc" % (scan[0], scan[-1]),
           min_gap_window_end_to_pulse="%s cyc = %.0f ns" % (gmin, ns(gmin) if gmin else 0),
           expected="latency %d + dlead %d = %d" % (LAT, c.dlead, LAT + c.dlead),
           below_min="stale flag set" if gmin and any(st for g, st, eq in rows if g < gmin) else "-")


# ------------------------------------------------------------------------------------- 3
def ramsey16(ntones=16, nd=100, navg=10, rep=1800):
    """Independent Ramsey sweeps on 16 tones at once, each with its own delay step (k+1 cycles)
    and its own detuning phase step, read by 16 readouts, no conductor and no feedback."""
    c = Cfg()
    s = System(seed=1)
    names = []
    for k in range(ntones):
        t = Tables(c)
        a = t.pulse(freq=F0 + k * 65536, gain=9000, env=0, dur=16)
        b = t.pulse(freq=F0 + k * 65536, gain=9000, env=0, dur=16, phase=Slot(1), toff=0)
        t.block([(a, 0), (b, 1)], length=rep, reps=nd, lvl=0, next=Loop(1, navg, 0, None))
        t.step(0, 0, k + 1)                        # delay +k+1 cycles per point
        t.step(1, 0, (k + 1) * 0x0100_0000)        # phase advance per point (artificial detuning)
        s.tone("q%d" % k, t)
        r = Tables(c)
        w = r.pulse(freq=0x0800_0000, gain=1, env=k, dur=16 * 64)
        r.block([(w, rep - 100)], length=rep, reps=nd, lvl=0, next=Loop(1, navg, 0, None))
        s.readout("r%d" % k, r)
        names += ["q%d" % k, "r%d" % k]
    for k in range(ntones):
        s.send(0, "q%d" % k, Cmd.slot(0, 0), Cmd.slot(1, 0), Cmd.start(0))
        s.send(0, "r%d" % k, Cmd.start(0))
    t0 = time.time()
    res = s.run(24 + nd * navg * rep + 200)
    secs = time.time() - t0
    ok = not res.any_fault()
    worst = 0
    for k in range(ntones):
        p = res["q%d" % k].pulses()
        ta = p[p["pulse"] == 0]["t"].astype(np.int64)
        tb = p[p["pulse"] == 1]["t"].astype(np.int64)
        ph = p[p["pulse"] == 1]["ph0"].astype(np.int64)
        if len(ta) != nd * navg or len(tb) != nd * navg:
            ok = False
            continue
        i = np.tile(np.arange(nd), navg)
        dd = (tb - ta) - (1 + (k + 1) * i)
        dp = (ph - (k + 1) * 0x0100_0000 * i) % (1 << 32)
        worst = max(worst, int(np.abs(dd).max()))
        ok = ok and not dd.any() and not dp.any()
    report("ramsey16", ok, tones=ntones, points=nd, averages=navg, windows=len(res.windows) if res.windows is not None else "-",
           delay_error_cyc=worst, faults=faults(res, names) or "none", emu_s=round(secs, 2))


# ------------------------------------------------------------------------------------- 4
def dd(npulses=10_000, spacing=2):
    """XY-4 dynamical decoupling, 10^4 pi pulses back to back (spacing 2 cycles = 3.7 ns,
    pulses 32 samples), phases 0/90/0/90 from the pulse table, one block of four repeated."""
    c = Cfg()
    t = Tables(c)
    px = t.pulse(freq=F0, gain=20000, env=0, dur=32)
    py = t.pulse(freq=F0, gain=20000, env=0, dur=32, phase=Q)
    t.block([(px, 0), (py, spacing), (px, 2 * spacing), (py, 3 * spacing)], length=4 * spacing,
            reps=npulses // 4)
    s = System()
    s.tone("q", t)
    s.send(0, "q", Cmd.start(0))
    t0 = time.time()
    res = s.run(npulses * spacing + 200)
    secs = time.time() - t0
    p = res["q"].pulses()
    gaps = np.diff(p["t"].astype(np.int64))
    ok = (len(p) == npulses and not res.any_fault() and (gaps == spacing).all()
          and (p["pulse"] == np.tile([0, 1], npulses // 2)).all())
    report("dd_xy4", ok, pulses=len(p), spacing="%d cyc = %.1f ns" % (spacing, ns(spacing)),
           total="%.1f us" % (ns(npulses * spacing) / 1000), flags=str(res["q"].flags), emu_s=round(secs, 2))


# ------------------------------------------------------------------------------------- 5
def sweep_in_long_sequence(ngates=1000, n0=50, n1=20):
    """A 1000-gate sequence (back to back, 2 cycles each) in which gate 500's gain and gate
    700's phase are swept (two nested loop levels), 1000 sequences in all, no conductor."""
    c = Cfg()
    t = Tables(c)
    g = t.pulse(freq=F0, gain=12000, env=0, dur=32)
    sg = t.pulse(freq=F0, gain=Slot(0), env=0, dur=32)
    sp = t.pulse(freq=F0, gain=12000, env=0, dur=32, phase=Slot(1))
    ents = [((sg if k == 500 else sp if k == 700 else g), 2 * k) for k in range(ngates)]
    L = 2 * ngates + 50
    t.block(ents, length=L, reps=n0, lvl=0, next=Loop(1, n1, 0, None))
    t.step(0, 0, 500)
    t.step(1, 1, 0x0800_0000)
    s = System()
    s.tone("q", t)
    s.send(0, "q", Cmd.slot(0, 1000), Cmd.slot(1, 0), Cmd.start(0))
    t0 = time.time()
    res = s.run(24 + n0 * n1 * L + 200)
    secs = time.time() - t0
    p = res["q"].pulses()
    gains = p[p["pulse"] == 1]["gain"].astype(np.int64)
    phs = p[p["pulse"] == 2]["ph0"].astype(np.int64)
    i0 = np.tile(np.arange(n0), n1)
    i1 = np.repeat(np.arange(n1), n0)
    ok = (len(p) == ngates * n0 * n1 and not res.any_fault()
          and (gains == 1000 + 500 * i0).all() and (((phs - 0x0800_0000 * i1) % (1 << 32)) == 0).all())
    report("sweep_in_long_seq", ok, gates_per_seq=ngates, sequences=n0 * n1, pulses=len(p),
           schedule_entries_used=len(t.sched), flags=str(res["q"].flags), emu_s=round(secs, 2))


# ------------------------------------------------------------------------------------- 6
def all_tones_every_cycle(ntones=16, ncyc=100_000):
    """P1 on a full board: 16 tones each starting a pulse on every clock for 10^5 cycles."""
    c = Cfg()
    s = System()
    for k in range(ntones):
        t = Tables(c)
        ps = [t.pulse(freq=F0 + 1000 * j + k, phase=j * Q, gain=8000 + j, env=j, dur=16) for j in range(4)]
        t.block([(ps[i % 4], i) for i in range(16)], length=16, next=Fixed(0))
        s.tone("t%d" % k, t)
        s.send(0, "t%d" % k, Cmd.start(0))
    t0 = time.time()
    res = s.run(ncyc)
    secs = time.time() - t0
    n = [res["t%d" % k].npulses for k in range(ntones)]
    ok = not res.any_fault() and min(n) >= ncyc - 100
    report("all_tones_every_cycle", ok, tones=ntones, cycles=ncyc, pulses_min=min(n), emu_s=round(secs, 2))


# ------------------------------------------------------------------------------------- 7
def random_sequence_from_tables(ngates=10_000):
    """A random 10^4-gate sequence stored as one block: does it fit the schedule (4096 entries
    in the built player)? Then the largest that fits, played back to back."""
    c = Cfg()
    rng = np.random.default_rng(1)
    t = Tables(c)
    gs = [t.pulse(freq=F0, phase=ph * Q, gain=12000, env=0, dur=32) for ph in range(4)]
    seq = rng.integers(0, 4, ngates)
    t.block([(gs[g], 2 * k) for k, g in enumerate(seq)], length=2 * ngates + 2)
    fits = len(t.sched) <= 4096
    t2 = Tables(c)
    gs2 = [t2.pulse(freq=F0, phase=ph * Q, gain=12000, env=0, dur=32) for ph in range(4)]
    n = 4096
    t2.block([(gs2[g], 2 * k) for k, g in enumerate(seq[:n])], length=2 * n + 2)
    s = System()
    s.tone("q", t2)
    s.send(0, "q", Cmd.start(0))
    res = s.run(2 * n + 200)
    p = res["q"].pulses()
    ok = (not fits) and len(p) == n and not res.any_fault() and (p["pulse"] == seq[:n]).all()
    report("random_seq_tables", ok, wanted=ngates, schedule_needed=ngates, schedule_rtl=4096,
           fits=fits, longest_played=len(p), note="limit is the schedule depth, as expected")


CHECKS = dict(qec_cycle=qec_cycle, feedforward=feedforward, ramsey16=ramsey16, dd=dd,
              sweep=sweep_in_long_sequence, all_tones=all_tones_every_cycle,
              random_tables=random_sequence_from_tables)

if __name__ == "__main__":
    which = sys.argv[1:] or list(CHECKS)
    for w in which:
        CHECKS[w]()
    print("SUMMARY: %d/%d pass" % (sum(1 for r in RESULTS if r[1]), len(RESULTS)))
    sys.exit(0 if all(r[1] for r in RESULTS) else 1)
