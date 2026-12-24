"""Streamed sequences: emulator checks for slab/notes/qick2-one-image.md.

    python streaming.py [rb1 rb16 train branch frames limit]     # default: all

rb1, rb16  1e5 random gates at one per 2 G (3.7 ns) on 1 and 16 channels, 1 byte per gate
train      sideband trains in a new random order every shot, phases computed beforehand
branch     a streamed sequence, a readout, two arms that each continue with a different stream;
           the shortest table head that covers the refill, on 1 and 16 channels at once
frames     a streamed train interrupted by ten branches (1024 paths per shot): streamed phases
           for the path without conditional pulses, frame updates in the arms for the rest
limit      the rate at which 16 channels underrun, per record format and memory

Calibration numbers are made up. G = 537.6 MHz (1.860 ns).
"""
import os
import sys
import time
from multiprocessing import Pool

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "qick_lib"))

from qick.qick2.player_emu import Cfg, Cmd, Fixed, Inp, Lookup, Loop, Stop, Tables     # noqa: E402
from qick.qick2.phase_engine import degrees, word                                      # noqa: E402
from qick.qick2.stream import (FULL64, G_HZ, GRID8, PL, PS, SHORT32, Mem, StreamPlayer,  # noqa: E402
                               fluid, lockstep, segment)
from dataclasses import replace                                                        # noqa: E402

NS = 1e9 / G_HZ
LAT = 24                                       # readout stand-in: window end to bit, cycles


def err(a, b):
    return abs((a - b + 180.0) % 360.0 - 180.0)


def faults(ps):
    return {i: str(p.first) for i, p in enumerate(ps) if p.first is not None}


def grid(seq, step, nseg):
    return b"".join(segment(GRID8, step * len(s), s, step) for s in np.array_split(seq, nseg))


# ------------------------------------------------------------------------------------ RB
def rb(nch, gates=100000, step=2, mem=PL, quiet=False, out=None):
    rng = np.random.default_rng(nch)
    ps, seqs, wait = [], [], 22000 * (1 + nch // 8)
    for c in range(nch):
        t = Tables(Cfg())
        for g in range(4):                                # four separately calibrated gates
            t.pulse(freq=0x1000_0000 + c, phase=g << 30, gain=12000 + 7 * g + c, dur=16 * step)
        rec = t.pulse(freq=0x1000_0000 + c, phase=123456789, gain=9999, dur=16 * step)
        nseg = -(-gates * step // 60000)
        head = t.block([], length=wait, next=Fixed(1))    # opens the stream; the ring fills
        t.block([], length=8, reps=nseg, next=Fixed(2))
        t.block([(rec, 0)], length=8)
        seq = rng.integers(0, 4, gates)
        ps.append(StreamPlayer(t, [grid(seq, step, nseg)], stream=[1], opens={head: 0}))
        seqs.append(seq)
    m = Mem(mem, seed=nch)
    t0 = time.time()
    lockstep(ps, m, wait + gates * step + 200, {0: {c: Inp([Cmd.start(0)]) for c in range(nch)}})
    good = 0
    for p, seq in zip(ps, seqs):
        ev = [r[1] for r in p.log if r[0] == "pulse"]
        idx = np.array([e.pulse for e in ev])
        tt = np.array([e.t for e in ev])
        good += (len(ev) == gates + 1 and (idx[:-1] == seq).all() and idx[-1] == 4
                 and (np.diff(tt) == step).all())
    ok = good == nch and not faults(ps)
    if out is not None:
        out += sorted((("late+underrun" if p.flags.late and p.flags.underrun else p.first.kind, p.first.t - wait)
                       for p in ps if p.first is not None), key=lambda x: x[1])
    if not quiet:
        print("%s rb%d: %d gates + recovery per channel, one per %.2f ns, %d/%d channels exact, flags %s, "
              "%.2f GB/s, lowest ring level %d of 16384 bytes (%.1f us), %.0f s"
              % ("PASS" if ok else "FAIL", nch, gates, step * NS, good, nch, faults(ps) or "none",
                 nch / (step * NS), min(p.rd.low for p in ps), min(p.rd.low for p in ps) * step * NS / 1000,
                 time.time() - t0))
    return ok


# ------------------------------------------------------------------------------------ trains
NM, M, SLOT, DUR = 7, 8, 30, 26 * 16


def calibration(rng):
    c = 10 ** rng.uniform(-2, np.log10(6), (NM, M)) * rng.choice([-1, 1], (NM, M))
    return c, rng.uniform(-50e3, 50e3, M) / G_HZ * 360.0      # degrees per pulse; degrees per cycle


def train(shots=6, npulse=2800):
    rng = np.random.default_rng(11)
    c, rate = calibration(rng)
    t = Tables(Cfg())
    for m in range(NM):
        t.pulse(freq=0x0A00_0000 + 0x0123_4560 * m, gain=9000, dur=DUR)
    data, want, nseg, wait = [], [], 2, 6000
    for s in range(shots):
        seq, ph = rng.integers(0, NM, npulse), np.zeros(M)
        recs = []
        for i, m in enumerate(seq):                            # the software ledger, before the run
            recs.append((int(m), ph[m]))
            ph = ph + c[m] + rate * SLOT
        want += recs
        half = npulse // nseg
        data.append(b"".join(segment(FULL64, half * SLOT, [(m, j * SLOT, 0, 1, word(p)) for j, (m, p) in
                                                           enumerate(recs[k * half:(k + 1) * half])])
                             for k in range(nseg)))
        t.block([], length=wait, next=Fixed(2 * s + 1))
        t.block([], length=8, reps=nseg, next=Fixed(2 * s + 2) if s + 1 < shots else Stop())
    p = StreamPlayer(t, data, stream=range(1, 2 * shots, 2), opens={2 * s: s for s in range(shots)})
    lockstep([p], Mem(PL, 1), shots * (wait + npulse * SLOT) + 200, {0: {0: Inp([Cmd.start(0)])}})
    ev = [r[1] for r in p.log if r[0] == "pulse"]
    same = [e.pulse for e in ev] == [m for m, _ in want]
    worst = max(err(degrees(e.ph0), w) for e, (_, w) in zip(ev, want))
    ok = same and len(ev) == len(want) and worst < 1e-5 and not faults([p])
    print("%s train: %d shots, a new random order each, %d pulses at %.1f ns, order exact: %s, worst phase "
          "error %.1e deg, flags %s" % ("PASS" if ok else "FAIL", shots, len(ev), SLOT * NS, same, worst, faults([p]) or "none"))
    return ok


# ------------------------------------------------------------------------------------ branches
def readout_hook(ps, meas, win, rng, bits, shared=True):
    """Pulse ``meas`` of player 0 is a window; its bit reaches every player's bus LAT later."""
    def hook(t, i, rec, inputs):
        if i:
            return
        for r in rec:
            if r[0] == "pulse" and r[1].pulse == meas:
                b = int(rng.random() < 0.5)
                bits.append(b)
                d = inputs.setdefault(t + win + LAT, {})
                for k in range(len(ps)):
                    d.setdefault(k, Inp()).bus.append((0, bool(b)))
    return hook


def branch_run(nch, head, shots=6, gates=2000, mem=PL, seed=5):
    """Head: cycles of table entries at the start of each arm while its stream is fetched."""
    rng = np.random.default_rng(seed)
    win, wait = 160, 3000 + 700 * nch
    ps, exp = [], []
    for c in range(nch):
        t = Tables(Cfg())
        for g in range(4):
            t.pulse(freq=c + 1, phase=g << 30, gain=9000 + g, dur=32)
        meas = t.pulse(gain=0, dur=16)
        pi = t.pulse(freq=c + 1, gain=20000, dur=32)
        s = [rng.integers(0, 4, gates) for _ in range(3)]
        h = [rng.integers(0, 4, head // 2) for _ in range(2)]
        t.block([], length=wait, next=Fixed(1))
        t.block([], length=8, reps=1, next=Fixed(2))                                 # common stream
        t.block([(meas, 0)], length=win + LAT + 26, next=Lookup((0,), (3, 4)))
        t.block([(int(g), 2 * i) for i, g in enumerate(h[0])], length=head, next=Fixed(5))
        t.block([(pi, 0)] + [(int(g), 2 * i) for i, g in enumerate(h[1]) if i], length=head, next=Fixed(6))
        t.block([], length=8, next=Loop(0, shots, 0, None))
        t.block([], length=8, next=Loop(0, shots, 0, None))
        ps.append(StreamPlayer(t, [grid(x, 2, 1) for x in s], stream=[1, 5, 6], opens={0: 0, 3: 1, 4: 2}))
        exp.append((list(s[0]) + [meas], list(h[0]) + list(s[1]), [pi] + list(h[1][1:]) + list(s[2])))
    bits = []
    lockstep(ps, Mem(mem, seed), shots * (wait + 4 * gates + win + head + 200) + 200,
             {0: {c: Inp([Cmd.start(0)]) for c in range(nch)}}, readout_hook(ps, meas, win, rng, bits))
    ok = len(bits) == shots and 0 < sum(bits) < shots and not faults(ps)
    for p, (a, b0, b1) in zip(ps, exp):
        want = [int(x) for b in bits for x in a + (b1 if b else b0)]
        ok = ok and [r[1].pulse for r in p.log if r[0] == "pulse"] == want
    return ok, bits, faults(ps)


def _br(a):
    nch, head, seed = a
    return branch_run(nch, head, seed=seed)


def branch(heads=(128, 256, 384, 512, 768, 1024, 1536, 2048, 3072, 4096)):
    good = True
    with Pool(min(32, os.cpu_count())) as pool:
        for nch, seeds in ((1, range(5, 15)), (16, range(5, 9))):
            runs = pool.map(_br, [(nch, h, s) for h in heads for s in seeds], 1)
            k = len(seeds)
            res = {h: sum(r[0] for r in runs[i * k:(i + 1) * k]) for i, h in enumerate(heads)}
            fit = [h for h in heads if all(res[x] == k for x in heads if x >= h)]
            f = next((x for r in runs for x in r[2].values()), None)
            ok = bool(fit) and res[heads[0]] < k and f is not None and "underrun" in f
            good = good and ok
            print("%s branch: %d channel(s) branching at once, 6 shots per run, each arm continues with its own "
                  "stream; runs without a flag, of %d, by head length in cycles: %s; shortest head that always "
                  "covers the refill: %s = %.1f us; first fault with the short head: %s"
                  % ("PASS" if ok else "FAIL", nch, k, res, fit[0] if fit else None, fit[0] * NS / 1000 if fit else 0, f))
    return good


def frames(shots=8, nbr=10, npulse=140):
    """Sideband tone S (7 mode frames + spare) and qubit tone Q (one frame of its own, in Q's
    player). The arms: bit 0, 40 idle cycles; bit 1, a sideband on mode 4 and the updates."""
    rng = np.random.default_rng(21)
    c, rate = calibration(rng)
    cq, rq = c[:, 7], rate[7]                                     # effect on the qubit frame
    CM, L0, L1, win, pre = 4, 40, 70, 160, 9000
    LM = win + LAT + 26
    seq = rng.integers(0, NM, (nbr + 1, npulse))
    base = Cfg(nFrames=8)
    t, q = Tables(base), Tables(base)
    for m in range(NM):
        t.pulse(freq=0x0A00_0000 + 0x0123_4560 * m, gain=9000, dur=DUR, frame=m)
    meas = t.pulse(gain=0, dur=16)
    sets = [t.pulse(gain=0, dur=16, frame=k, inc=0, when="set") for k in range(8)]
    upd = [t.pulse(gain=0, dur=16, frame=k, inc=word(c[CM][k] + rate[k] * (L1 - L0)), when="after") for k in range(NM)]
    qset = q.pulse(gain=0, dur=16, frame=0, inc=0, when="set")
    qupd = q.pulse(gain=0, dur=16, frame=0, inc=word(cq[CM] + rq * (L1 - L0)), when="after")
    ph, recs, cond = np.zeros(M), [], []
    for k in range(nbr + 1):                                      # the ledger along the all-0 path
        r = []
        for i, m in enumerate(seq[k]):
            r.append((int(m), i * SLOT, 0, 1, word(ph[m])))
            ph = ph + c[m] + rate * SLOT
        recs.append(r)
        ph = ph + rate * LM
        cond.append(t.pulse(freq=0x0A00_0000 + 0x0123_4560 * CM, gain=9000, dur=DUR, frame=CM,
                            phase=word(ph[CM] + rate[CM] * 2)) if k < nbr else None)
        ph = ph + (rate * L0 if k < nbr else 0)
    qf = q.pulse(freq=99, gain=5000, dur=160, frame=0, phase=word(ph[7]))
    data = b"".join(segment(FULL64, npulse * SLOT, r) for r in recs)
    # blocks: 0 head; per branch k: stream, measure, arm 0, arm 1; then the last stream and the end
    seg = npulse * SLOT
    t.block([(p, i) for i, p in enumerate(sets)], length=pre, next=Fixed(1))
    q.block([(qset, 0)], length=pre, next=Fixed(1))
    for k in range(nbr):
        b = 1 + 4 * k
        t.block([], length=8, next=Fixed(b + 1))
        q.block([], length=seg, next=Fixed(b + 1))
        t.block([(meas, 0)], length=LM, next=Lookup((0,), (b + 2, b + 3)))
        q.block([], length=LM, next=Lookup((0,), (b + 2, b + 3)))
        t.block([], length=L0, next=Fixed(b + 4))
        q.block([], length=L0, next=Fixed(b + 4))
        t.block([(cond[k], 2)] + [(u, 32 + i) for i, u in enumerate(upd)], length=L1, next=Fixed(b + 4))
        q.block([(qupd, 5)], length=L1, next=Fixed(b + 4))
    e = 1 + 4 * nbr
    t.block([], length=8, next=Fixed(e + 1))
    q.block([], length=seg, next=Fixed(e + 1))
    t.block([], length=LM, next=Loop(0, shots, 0, None))
    q.block([(qf, LM - 12)], length=LM, next=Loop(0, shots, 0, None))
    S = StreamPlayer(t, [data], stream=[1 + 4 * k for k in range(nbr + 1)], opens={0: 0})
    Q = StreamPlayer(q, [], opens={})
    bits = []
    lockstep([S, Q], Mem(PL, 2), shots * (pre + (nbr + 1) * (seg + LM + L1)) + 300,
             {0: {i: Inp([Cmd.start(0)]) for i in (0, 1)}}, readout_hook([S, Q], meas, win, rng, bits))
    # independent ledger: replay the circuit from the bits, time by time
    want, wantq, nb = [], [], 0
    for s in range(shots):
        led, last, now = np.zeros(M), 0, 0

        def play(m, at):
            nonlocal led, last
            led = led + rate * (at - last)
            want.append((m, led[m]))
            led, last = led + c[m], at
        for k in range(nbr + 1):
            for m in seq[k]:
                play(int(m), now)
                now += SLOT
            now += LM
            if k < nbr:
                if bits[nb]:
                    play(CM, now + 2)
                now += L1 if bits[nb] else L0
                nb += 1
        wantq.append(led[7] + rate[7] * (now - last))
    ev = [r[1] for r in S.log if r[0] == "pulse" and r[1].gain]
    idx = {cond[k]: CM for k in range(nbr)}
    same = [idx.get(x.pulse, x.pulse) for x in ev] == [m for m, _ in want] and nb == len(bits)
    es = [err(degrees((x.ph0 + x.frame) % 2 ** 32), w) for x, (_, w) in zip(ev, want)]
    noframe = sum(err(degrees(x.ph0), w) > 0.01 for x, (_, w) in zip(ev, want))
    evq = [r[1] for r in Q.log if r[0] == "pulse" and r[1].gain]
    eq = [err(degrees((x.ph0 + x.frame) % 2 ** 32), w) for x, w in zip(evq, wantq)]
    ok = same and max(es) < 1e-3 and len(eq) == shots and max(eq) < 1e-3 and not faults([S, Q]) and noframe > 0
    print("%s frames: %d shots x %d branches (%d ones), %d sidebands, circuit exact: %s, worst phase error %.1e deg, "
          "qubit pulse on the other tone %.1e deg, flags %s; without the frame updates %d of %d phases are off"
          % ("PASS" if ok else "FAIL", shots, nbr, sum(bits), len(ev), same, max(es), max(eq),
             faults([S, Q]) or "none", noframe, len(ev)))
    return ok


# ------------------------------------------------------------------------------------ the limit
def limit(cycles=5_000_000):
    good = True
    PL75 = replace(PL, name="PL at 75 %", row=22.0)
    for mc in (PL, PL75, PS):
        sat = fluid(16, 100.0, Mem(replace(mc, hog=0), 3), cycles // 5)[2]
        nohog = fluid(16, 100.0, Mem(mc, 3), cycles // 5)[2]
        print("memory %s: saturated %.2f GB/s (%.0f %% of peak), %.2f with the other master"
              % (mc.name, sat / 1e9, 100 * sat / mc.peak, nohog / 1e9))
        for nm, size in (("GRID8", 1), ("SHORT32", 4), ("FULL64", 8)):
            row, best = [], None
            for P in range(1, 25):
                if 16 * size / P * G_HZ > mc.peak:
                    row.append("P=%d above the peak" % P)
                    continue
                rs = [fluid(16, size / P, Mem(mc, k), cycles) for k in (4, 5, 6)]
                f, low = min((r[0] for r in rs if r[0] is not None), default=None), min(r[1] for r in rs)
                if f is None:
                    best = P
                    row.append("P=%d ok (lowest %.0f B)" % (P, low))
                    break
                row.append("P=%d underrun at %.0f us" % (P, f * NS / 1000))
            good = good and best is not None
            print("  %-7s 16 channels: fastest sustained %d G = %.1f ns per pulse (%.2f GB/s); %s"
                  % (nm, best, best * NS, 16 * size / best * G_HZ / 1e9, "; ".join(row[-2:])))
    full = []                                                 # the full player model past the limit
    ok = rb(16, step=1, quiet=True, out=full)
    f = fluid(16, 1.0, Mem(PL, 16), 200000)[0]
    print("%s limit: 16 channels, GRID8, one per G from the PL memory: the full player model flags %s at %.0f us "
          "of play; the fast model says %s us" % ("PASS" if full and not ok else "FAIL", full and full[0][0],
          full[0][1] * NS / 1000 if full else 0, f and round(f * NS / 1000)))
    good = good and bool(full) and not ok
    return good


if __name__ == "__main__":
    T = dict(rb1=lambda: rb(1), rb16=lambda: rb(16), train=train, branch=branch, frames=frames, limit=limit)
    r = [T[n]() for n in (sys.argv[1:] or T)]
    print("SUMMARY: %d/%d pass" % (sum(map(bool, r)), len(r)))
    sys.exit(0 if all(r) else 1)
