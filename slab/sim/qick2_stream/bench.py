"""Streaming hardware against the emulator (tb_stream.sv; slab/notes/qick2-stream-rtl.md).

    python bench.py WORKDIR SUITE [--n=CHANNELS] [--stall=0|1|2] [--seed=S] [--cases=K] [--gates=G] [--keep] [--again] [--frames[=COUNT,..]]

Suites:
  rb       G random gates (GRID8) at one per 2 G on every channel, then a recovery pulse; must be clean
  mixed    random programs: every format, mixed per segment, repeats, loops, slot-swept pulses, time
           offsets, frames and gain/phase/increment overrides, segments of 6 cycles and of no pulses
  branch   a stream, a decision, arms with their own streams behind heads of tables, long and short
  starve   mixed programs, and streams of 2 bytes per cycle, while the memory stands still for a while, and
           streams opened too late: late data must be flagged, and must still come
  reopen   streams opened again while their data is still arriving
  stop     streams whose last segment stops the tone, started again by commands: as by the conductor
  bad      programs with faults of their own (missing pulses, times out of order, a word that is no header)
Every record of every player is compared with the emulator run on the cycles at which the RTL's
headers and records became visible, and the flags and first faults with its flags. ``rb`` and long
heads must also be without any fault.
"""
import os
import re
import shutil
import subprocess
import sys
from multiprocessing import Pool

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO, "qick_lib"))
sys.path.insert(0, os.path.join(HERE, "..", "qick2_player"))
from layout import Widths, case_vectors                                              # noqa: E402
from qick.qick2.player_emu import Cfg, Cmd, Fixed, Inp, Lookup, Loop, Slot, Stop, Tables    # noqa: E402
from qick.qick2.player_layout import tables_dict                                     # noqa: E402
from qick.qick2.stream import (FULL64, GRID8, MAGIC, REST, SHORT32, StreamPlayer, TraceReader, decode, segment)   # noqa: E402

VSH = os.environ.get("VIVADO_SHELL", "/opt/xilinx/vivado-shell")
RTL = [os.path.join(REPO, "firmware", d) for d in ("ip/qick2_player_v1/src/qick2_player.sv",
                                                   "qick2/hdl/q2_stream_ch.sv", "qick2/hdl/q2_stream_rd.sv")]
SRC = os.environ.get("QICK2_STREAM_RTL")             # a directory with other copies (mutants.py)
FRM = any(a.split("=")[0] == "--frames" for a in sys.argv)    # players with the frame ledger (FRM = 1): eight frames, or
NFL = [int(x) for a in sys.argv if a.startswith("--frames=") for x in a[9:].split(",")] or [8]      # these counts, channel by channel
KIND = ("late", "overlap", "stale", "underrun")


def nframes(c):
    return NFL[c % len(NFL)]


def cfg(c):
    return Cfg(nFrames=nframes(c), ledger=True, channel=str(c)) if FRM else Cfg()


class Chan:
    """One channel of a case: tables, streams, stream blocks, opens, inputs."""

    def __init__(self, tb, streams, stream, opens, inputs, clean=False):
        self.tb, self.streams, self.stream, self.opens, self.inputs, self.clean = tb, streams, set(stream), opens, inputs, clean
        self.short = False                            # must flag
        self.wait = 8000                              # the longest the player may wait for a header or record. The
        # model follows the arrival times of the RTL, so data that never comes looks like data that is late:
        # only this limit tells them apart. (A word of a bad stream: no limit.)


def grid(seq, step, nseg):
    return b"".join(segment(GRID8, step * len(s), s, step) for s in np.array_split(seq, nseg))


# ---------------------------------------------------------------------------------- suites
def rb(n, gates, rng, step=2):
    wait = 2500 + 1100 * n
    out = []
    for c in range(n):
        t = Tables(cfg(c))
        for g in range(4):
            t.pulse(freq=0x1000_0000 + c, phase=g << 30, gain=12000 + 7 * g + c, dur=16 * step)
        rec = t.pulse(freq=0x1000_0000 + c, phase=123456789, gain=9999, dur=16 * step)
        nseg = -(-gates * step // 60000)
        t.block([], length=wait, next=Fixed(1))
        t.block([], length=8, reps=nseg, next=Fixed(2))
        t.block([(rec, 0)], length=8)
        out.append(Chan(t, [grid(rng.integers(0, 4, gates), step, nseg)], [1], {0: 0}, {0: Inp([Cmd.start(0)])}, True))
    return out, wait + gates * step + 100


def _frame_cmd(rng, nf):
    pre, k = rng.random() < 0.7, int(rng.integers(0, nf))
    return (Cmd.prepare(k + 8 * int(rng.integers(0, 2)), int(rng.integers(0, 1 << 32))) if pre else
            Cmd.frame(k, int(rng.integers(0, 1 << 32))))


def pulses(t, rng, k=12):
    s = lambda lo, hi, p=0.2: Slot(int(rng.integers(0, 4))) if rng.random() < p else int(rng.integers(lo, hi))
    for _ in range(k):
        t.pulse(freq=s(0, 1 << 32), phase=s(0, 1 << 32), gain=s(0, 1 << 15), env=int(rng.integers(0, 512)), dur=int(rng.integers(1, 40)),
                frame=int(rng.integers(0, 2)) if t.cfg.nFrames > 1 else 0, inc=s(0, 1 << 32), when=str(rng.choice(["none", "before", "after"])),
                toff=None)
    if FRM:                                           # all of the ledger: its frames, set, load, updates without a pulse
        for p in t.pulses:
            p.frame, p.load = int(rng.integers(0, t.cfg.nFrames)), bool(rng.random() < 0.05)
            if rng.random() < 0.3:
                p.when = "set"
            if rng.random() < 0.25:
                p.dur = 0
        t.frame_load(*[[int(x) for x in rng.integers(0, 1 << 32, t.cfg.nFrames)] for _ in range(2)])
    return k


def rseg(rng, npul, dense, step=None):
    """A random segment; every pulse at least ``dense`` cycles from the one before."""
    f = int(rng.integers(0, 3))
    n = int(rng.choice([0, 1, 2, 3, 7, 8, 9, 40, int(rng.integers(1, 300))]))
    if f == GRID8:
        st = int(rng.integers(max(1, dense), max(1, dense) + 6))
        k = max(n, -(-6 // st))
        r = rng.integers(0, npul, k)
        r[rng.random(k) < rng.choice([0.0, 0.1, 0.9])] = REST
        return segment(GRID8, st * k, r, st)
    d = rng.integers(dense, dense + int(rng.choice([2, 20, 200])), n)
    d = np.minimum(d, 255)
    if n:
        d[0] = rng.integers(0, 20)
    ts = np.cumsum(d) if n else np.zeros(0, int)
    ln = max(6, (int(ts[-1]) if n else 0) + int(rng.integers(dense, dense + 30)))
    if f == SHORT32:
        return segment(SHORT32, ln, [(int(rng.integers(0, npul)), int(x), int(rng.integers(0, 1 << 32))) for x in ts])
    return segment(FULL64, ln, [(int(rng.integers(0, npul)), int(x), int(rng.integers(0, 16)), int(rng.integers(0, 4)),
                                 int(rng.integers(0, 1 << 32))) for x in ts])


def nsegs(data):
    n = p = 0
    while p < len(data):
        h = int.from_bytes(data[p:p + 8], "little")
        k, ln, f, st = h & 0xFFFF, h >> 16 & 0xFFFFFF, h >> 40 & 3, h >> 42 & 255
        b = ln // st if f == 0 else 4 * k if f == 1 else 8 * k
        p += 8 + b + -b % 8
        n += 1
    return n


def total(data):
    n = p = 0
    while p < len(data):
        h = int.from_bytes(data[p:p + 8], "little")
        k, ln, f, st = h & 0xFFFF, h >> 16 & 0xFFFFFF, h >> 40 & 3, h >> 42 & 255
        b = ln // st if f == 0 else 4 * k if f == 1 else 8 * k
        p += 8 + b + -b % 8
        n += ln
    return n


def mixed(n, rng, fast=False, bad=False):
    out, ends = [], []
    for c in range(n):
        t = Tables(cfg(c))
        k = pulses(t, rng)
        if rng.random() < 0.7:                        # time offsets by slot, small
            for p in t.pulses[::3]:
                p.toff = 3
        base = [int(rng.integers(0, 1 << 32)) for _ in range(3)] + [int(rng.integers(0, 3))]
        for i in range(3):
            t.step(i, 0, int(rng.integers(0, 1 << 32)))
            t.step(i, 1, int(rng.integers(0, 1 << 20)))
        dense = 1 if fast else int(rng.integers(1, 6))
        dense = max(dense, 5) if any(p.toff is not None for p in t.pulses) else dense
        npul = k + (3 if bad else 0)                  # bad: indices without an entry
        ns = int(rng.integers(1, 4))
        streams = []
        for _ in range(ns):
            segs = [rseg(rng, npul, dense) for _ in range(int(rng.integers(1, 25)))]
            if not bad and not streams and rng.random() < 0.4:     # starts above 2^15
                ts = np.cumsum(rng.integers(800, 1200, 38))
                segs[0] = segment(FULL64, int(ts[-1]) + 40, [(int(rng.integers(0, npul)), int(x), 0, 1, int(rng.integers(0, 1 << 32))) for x in ts])
            if bad and rng.random() < 0.3:
                i = int(rng.integers(0, len(segs)))
                segs[i] = segs[i][:16] + (0x55AA << 48).to_bytes(8, "little") + segs[i][16:]
            if bad and not streams and rng.random() < 0.4:     # only one bit of the mark is wrong, early
                segs[1:1] = [(int.from_bytes(segs[0][:8], "little") ^ 1 << int(rng.integers(50, 64))).to_bytes(8, "little") + segs[0][8:]]
            streams.append(b"".join(segs))
        shots = int(rng.integers(1, 4))
        opens, stream, T = {}, [], 0
        nb = 0
        for s in range(ns):                           # open, stream (repeats on a level or not), short table part
            wait = 3500 + 1200 * n if not bad else 5000
            opens[len(t.blocks)] = s
            t.block([(0, 3)], length=wait, next=Fixed(len(t.blocks) + 1))
            tot = nsegs(streams[s]) if not bad else int(rng.integers(1, 26))
            tot = max(1, min(tot, 25))
            a = int(rng.integers(0, tot))
            for part in ([a, tot - a] if a else [tot]):
                stream.append(len(t.blocks))
                t.block([], length=8, reps=part, lvl=1 if rng.random() < 0.5 else None, next=Fixed(len(t.blocks) + 1))
                if rng.random() < 0.4 and part == a and a:
                    t.block([(int(rng.integers(0, k)), 2), (int(rng.integers(0, k)), 9)], length=20, next=Fixed(len(t.blocks) + 1))
            T += wait + (total(streams[s]) if not bad else 20000) + 40
        t.block([(1, 5)], length=30, next=Loop(0, shots, 0, None))
        inp = {0: Inp([Cmd.start(0)] + [Cmd.slot(i, v) for i, v in enumerate(base)])}
        for _ in range(4):
            inp[int(rng.integers(1, T))] = Inp([Cmd.frame(int(rng.integers(0, 2)) % t.cfg.nFrames, int(rng.integers(0, 1 << 32)))])
        for _ in range(60 if FRM else 0):
            inp.setdefault(int(rng.integers(1, T)), Inp([_frame_cmd(rng, t.cfg.nFrames)]))
        if bad and rng.random() < 0.5:                # a start command must not name a stream block: reported
            inp[60] = Inp(inp[0].cmds[:1])            # first while nothing plays, then more behind the program
            inp[0] = Inp([Cmd.start(int(rng.choice(stream)))] + inp[0].cmds[1:])
            for _ in range(3):
                inp[int(rng.integers(100, min(T, 50000)))] = Inp([Cmd.start(int(rng.choice(stream)))])
        out.append(Chan(t, streams, stream, opens, inp))
        out[-1].wait = None if bad else 300       # runs of empty slots
        ends.append(T * shots + 300)
    return out, min(max(ends), 60000)


def dense(n, rng):
    """Records of 4 or 8 bytes at 2 bytes per cycle, so a stall empties the ring; afterwards they catch up
    with the clock, through every distance from late to in time."""
    out, wait = [], 3000 + 1100 * n
    for c in range(n):
        t = Tables(cfg(c))
        for g in range(4):
            t.pulse(freq=c + 1, phase=g << 30, gain=9000 + g, dur=int(rng.integers(1, 9)))
        segs = []
        for _ in range(4):
            f = int(rng.choice([SHORT32, FULL64]))
            k, sp = (3000, 2) if f == SHORT32 else (1500, 4)
            ts = np.cumsum(rng.integers(sp, sp + 2, k))
            pu = rng.integers(0, 4, k)
            segs.append(segment(f, int(ts[-1]) + 8, [(int(p), int(x), 0) if f == SHORT32 else (int(p), int(x), 0, 0, 0) for p, x in zip(pu, ts)]))
        t.block([], length=wait, next=Fixed(1))
        t.block([], length=8, reps=len(segs), next=Fixed(2))
        t.block([(0, 0)], length=8)
        out.append(Chan(t, [b"".join(segs)], [1], {0: 0}, {0: Inp([Cmd.start(0)])}))
    return out, wait + 60000, (int(rng.integers(wait, wait + 15000)), int(rng.integers(9000, 16000)))


def sparse(n, rng):
    """A stream opened too late, with a pulse in every third slot of 2 cycles: the unpacker gains one cycle
    per slot, so the pulses it is waited for pass from late to in time one cycle at a time."""
    out = []
    for c in range(n):
        t = Tables(cfg(c))
        for g in range(4):
            t.pulse(freq=c + 1, phase=g << 30, gain=9000 + g, dur=8)
        data = []
        for _ in range(4):
            r = rng.integers(0, 4, 2000)
            r[rng.random(2000) < 0.67] = REST
            data.append(grid(r, 2, 1))
        opens, stream = {}, []
        for i in range(12):
            opens[len(t.blocks)] = i % 4
            t.block([(0, 3)], length=int(rng.integers(500, 1500)), next=Fixed(len(t.blocks) + 1))
            stream.append(len(t.blocks))
            t.block([], length=8, reps=1, next=Fixed(len(t.blocks) + 1))
        t.block([(1, 5)], length=30)
        out.append(Chan(t, data, stream, opens, {0: Inp([Cmd.start(0)])}))
    return out, 60000


def stops(n, rng):
    """Each command starts a head that opens a stream; the stream block ends in a stop (or a loop that ends so)."""
    out, nc = [], 0
    for c in range(n):
        t = Tables(cfg(c))
        for g in range(4):
            t.pulse(freq=c + 1, phase=g << 30, gain=9000 + g, dur=16)
        data, opens, stream, cmds, T = [], {}, [], {}, 300
        for k in range(4):
            segs = [rseg(rng, 4, 16) for _ in range(int(rng.integers(1, 5)))]
            data.append(b"".join(segs))
            opens[len(t.blocks)] = k
            t.block([(0, 3)] if k & 1 else [], length=3000, next=Fixed(len(t.blocks) + 1))
            stream.append(len(t.blocks))
            t.block([], length=8, reps=len(segs), next=Stop() if k < 3 else Loop(0, 1, 6, None))
        for k in rng.permutation(8) % 4:
            cmds[T - 200] = Inp([Cmd.start_at(2 * int(k), T)])
            T += 3000 + sum(x[3] for x in decode(data[k]) if x[1] == "H") + int(rng.integers(20, 400))
        nc = max(nc, T + 500)
        out.append(Chan(t, data, stream, opens, cmds, clean=True))
    return out, nc


def reopen(n, rng):
    """A stream opened again (the same or another one) while the first is still arriving: nothing of
    the first may be played."""
    out, trials = [], 12
    for c in range(n):
        t = Tables(cfg(c))
        for g in range(8):
            t.pulse(freq=c + 1, phase=g << 29, gain=9000 + g, dur=2)
        streams = []
        for k in range(4):                            # a record in every 1st to 8th slot, and small segments
            segs = []
            for _ in range(40):
                if rng.random() < 0.3:
                    segs.append(rseg(rng, 8, 2))
                    continue
                r = rng.integers(0, 8, 160)
                r[rng.random(160) < 1 - 1 / (1 + 7 * rng.random())] = REST
                segs.append(segment(GRID8, 320, r, 2))
            streams.append(b"".join(segs))
        opens, stream = {}, []
        for i in range(trials):
            for ln in [int(rng.integers(500, 1700)) if rng.random() < 0.8 else int(rng.integers(24, 500))
                       for _ in range(int(rng.integers(1, 3)))] + [3000 + 1100 * n]:
                opens[len(t.blocks)] = int(rng.integers(0, 4))
                t.block([(0, 3)], length=ln, next=Fixed(len(t.blocks) + 1))
            stream.append(len(t.blocks))
            t.block([], length=8, reps=int(rng.integers(1, 5)), next=Fixed(len(t.blocks) + 1))
        t.block([(1, 5)], length=30)
        out.append(Chan(t, streams, stream, opens, {0: Inp([Cmd.start(0)])}))
        out[-1].wait = 300                            # runs of empty slots
    return out, min(60000, trials * (5500 + 1100 * n + 1500))


def branch(n, rng, head, gates=1500, shots=3, fmt=None, cut=False):
    """cut: the common stream is much longer than what is played, so an open drops a full ring."""
    out, wait = [], 3000 + 1200 * n
    LAT, win = 24, 100
    per = wait + 4 * gates + win + LAT + 26 + head + 200
    bits = [int(rng.random() < 0.5) for _ in range(shots)]
    bits[:2] = [0, 1]
    for c in range(n):
        t = Tables(cfg(c))
        for g in range(4):
            t.pulse(freq=c + 1, phase=g << 30, gain=9000 + g, dur=32)
        meas = t.pulse(gain=0, dur=16)
        s = [rng.integers(0, 4, gates) for _ in range(3)]
        hs = 2 if head <= 2048 else 2 * -(-head // 2048)    # the two heads must fit the block table
        h = [rng.integers(0, 4, head // hs) for _ in range(2)]
        t.block([], length=wait, next=Fixed(1))
        t.block([], length=8, reps=1, next=Fixed(2))
        t.block([(meas, 0)], length=win + LAT + 26, next=Lookup((0,), (3, 4)))
        for a in (0, 1):
            t.block([(int(g), hs * i) for i, g in enumerate(h[a])], length=head, next=Fixed(5 + a))
        t.block([], length=8, next=Fixed(7))
        t.block([], length=8, next=Fixed(7))
        t.block([], length=60, next=Loop(0, shots, 0, None))
        data = [grid(x, 2, 1) for x in s]
        if cut:
            data[0] += grid(rng.integers(0, 4, 40000), 2, 2)
        inp = {0: Inp([Cmd.start(0)])}
        T = 24
        for b in bits:                                # the bit arrives in time for the decision, wherever the shot is
            T += wait + 2 * gates
            inp[T + win] = Inp(bus=[(0, bool(b))])
            T += win + LAT + 26 + head + 2 * gates + 60
        ch = Chan(t, data, [1, 5, 6], {0: 0, 3: 1, 4: 2}, inp, clean=head >= 4096)        # longer than the longest wait of any stall setting
        ch.short = head <= 64
        out.append(ch)
    return out, T + 200


# ---------------------------------------------------------------------------------- run and compare
def case_dict(ch, name, ncyc):
    d = tables_dict(ch.tb)
    for b in ch.stream:
        d["blocks"][b]["stream"] = True
    for b, k in ch.opens.items():
        d["blocks"][b]["open"] = k
    if FRM:
        d["prepared"] = ch.tb.fpre + ch.tb.frate
    d["name"], d["ncycles"], d["cfg"] = name, ncyc, {"cnotice": 24}
    d["inputs"] = [(t, [(c.kind, c.a, c.b, c.c)[:2 + (c.kind != "start") + (c.kind == "slotAt")] for c in i.cmds], i.bus)
                   for t, i in sorted(ch.inputs.items())]
    return d


def write(work, cases, n):
    """cases: [(name, channels, cycles, (stop at, for) or None)]"""
    W = Widths(spc=16, pw=32, rf=16, gw=16, sw=32, FIW=4 if FRM else 2)
    f = open(os.path.join(work, "vec.txt"), "w")
    for i, (name, chans, ncyc, stop) in enumerate(cases):
        kb, img = 0, []
        tab = []
        for c, ch in enumerate(chans):
            for k, s in enumerate(ch.streams):
                tab.append((c, k, kb, len(s) // 8))
                img.append((kb, s))
                kb += -(-len(s) // 1024) + int(c == 0)
        raw = np.random.default_rng(i).bytes(8 * 333)
        tab.append((n, i % 16, kb, 333))
        img.append((kb, raw))
        if (kb + 3) * 32 > 1 << 18:
            raise SystemExit("memory image too large")
        with open(os.path.join(work, "mem%d.hex" % i), "w") as g:
            for a, s in img:
                g.write("@%x\n" % (a * 32))
                s = s + bytes(-len(s) % 32)
                g.write("\n".join(s[j:j + 32][::-1].hex() for j in range(0, len(s), 32)) + "\n")
        f.write("case %s %d\nmem mem%d.hex\n" % (name, ncyc, i))
        if stop:
            f.write("stop %d %d\n" % stop)
        for x in tab:
            f.write("T %d %d %d %d\n" % x)
        for c, ch in enumerate(chans):
            f.write("ch %d\n" % c)
            ln = case_vectors(case_dict(ch, name, ncyc), W, 4, 3, ch.tb.cfg.nFrames)[1:-1]
            tabs = [x for x in ln if x[0] in "psbgkdP"]
            ev = sorted((x for x in ln if x[0] not in "psbgkdP"), key=lambda x: int(x.split()[1]))
            f.write("\n".join(tabs + ev) + "\n")
        f.write("raw %d\nrun\nrawend\n" % (i % 16))
    f.close()


def simulate(work, n, stall, seed, outst=4):
    for p in RTL:
        q = os.path.join(SRC, os.path.basename(p)) if SRC else p
        shutil.copy(q, work)
    shutil.copy(os.path.join(HERE, "tb_stream.sv"), work)
    run = "xsim snap -R -testplusarg VEC=vec.txt -testplusarg OUT=out.txt -testplusarg STALL=%d -testplusarg SEED=%d > xsim.log 2>&1" % (stall, seed)
    with open(os.path.join(work, "sim.sh"), "w") as f:
        f.write("set -e\ncd %s\nxvlog -sv %s tb_stream.sv > xvlog.log 2>&1 || { grep -E 'ERROR' xvlog.log; exit 1; }\n"
                "xvlog $XILINX_VIVADO/data/verilog/src/glbl.v > /dev/null\n"
                "xelab -debug off -L xpm tb_stream glbl -generic_top N=%d -generic_top OUTST=%d %s -s snap > xelab.log 2>&1 || { grep ERROR xelab.log; exit 1; }\n"
                "%s || { tail -5 xsim.log; exit 1; }\n" % (work, " ".join(os.path.basename(p) for p in RTL), n, outst, "-generic_top FRM=1 -generic_top NFS=%d" % sum(nframes(g) << 4 * g for g in range(16)) if FRM else "", run))
    r = subprocess.run(["nice", "-n", "15", VSH, "bash", os.path.join(work, "sim.sh")], capture_output=True, text=True)
    log = open(os.path.join(work, "xsim.log")).read() if os.path.exists(os.path.join(work, "xsim.log")) else ""
    bad = [x for x in log.splitlines() if "Fatal" in x or "Error" in x]
    if r.returncode or bad:
        return "simulation: " + "; ".join(bad[:2] or [r.stdout[-600:], r.stderr[-300:]])
    return None


def good(data):
    """The part of a stream in front of the first word that should be a header and is not."""
    p = 0
    while p < len(data):
        h = int.from_bytes(data[p:p + 8], "little")
        n, ln, f, st = h & 0xFFFF, h >> 16 & 0xFFFFFF, h >> 40 & 3, h >> 42 & 255
        if h >> 50 != MAGIC or f == 3 or (f == 0 and not st):
            return data[:p]
        b = ln // st if f == 0 else 4 * n if f == 1 else 8 * n
        p += 8 + b + -b % 8
    return data


def model(ch, ncyc, hdr, rec):
    st = [good(s) for s in ch.streams]
    p = StreamPlayer(ch.tb, st, stream=ch.stream, opens=ch.opens)
    p.rd = TraceReader(st, hdr, rec)
    p.longest, dry, rw = 0, 0, 0                      # cycles in a row without a header, without a record
    for t in range(ncyc):
        p.step(ch.inputs.get(t))
        dry, rw = dry + 1 if p.dry else 0, rw + 1 if p.waited else 0
        p.longest = max(p.longest, dry, rw)
    return p


def expected(p):
    out, first = [], None
    M = 1 << 13
    for r in p.log:
        k = r[0]
        if k == "pulse":
            e = r[1]
            out.append((e.t, 5, 0, "p", e.sched, e.sub, e.blk, e.addr % M, e.pulse, e.freq, e.phase, e.gain, e.env, e.dur, e.frame, e.ph0, e.prevEnd))
        elif k == "miss" and r[1] == "entry" and r[4] in p.stream:
            hdr = any(r is x for x in p.dries)
            out.append((r[3], 1, 0, "missh", r[4]) if hdr else (r[3], 4, 0, "missr", r[2] % M, r[4]))
            if first is None:
                first = (1, int(hdr), r[3], r[2])
        elif k == "miss" and r[1] == "entry":
            out.append((r[3], 4, 1, "misse", r[2], r[4]))
        elif k == "miss" and r[1] == "pulse":
            out.append((r[3], 4, 1, "missp", r[2], r[4]))
        elif k == "miss":
            out.append((r[3], 2 if r[3] in p.cmdt else 1, 1, "miss1" if r[1] == "block" else "miss2", r[2]))
        elif k == "order":
            out.append((r[4], 4, 1, "order", r[1], r[2] % M, r[3]))
        elif k in ("bound", "cmd", "gap", "queued", "short"):
            ph = {"short": (0, 0), "bound": (1, 0), "cmd": (2, 0), "queued": (2, 2), "gap": (5, 0)}[k]
            out.append((r[3], *ph, k, r[1], r[2]))
        elif k == "slotLate":
            out.append((r[2], 0, 1, k, r[1]))
        elif k == "decide":
            out.append((r[3], 3, 0, k, r[1], r[2], int(r[4])))
        else:
            raise ValueError(r)
    return sorted(out, key=lambda x: x[:3]), first


def check(a):
    name, c, ch, ncyc, lines = a
    hdr, rec, got, F, U, rdy = {}, {}, [], None, None, []
    for w in lines:
        if w[0] == "H":
            hdr[(int(w[1]), int(w[2]))] = int(w[3])
        elif w[0] == "R":
            rec[(int(w[1]), int(w[2]))] = int(w[3])
        elif w[0] == "Y":
            rdy.append(int(w[2]))
        elif w[0] == "F":
            F = [int(x) if x.isdigit() else 0 for x in w[1:]]
        elif w[0] == "U":
            U = [int(x) if x.isdigit() or x[0] == "-" else 0 for x in w[1:]]
        else:
            t = int(w[2])
            if t < ncyc:
                got.append((t, int(w[0]), int(w[1]), w[3], *[int(x) for x in w[4:]]))
    got.sort(key=lambda x: x[:3])
    for i, x in enumerate(got):                       # the address of a stream record: 13 bits
        if x[3] == "p":
            got[i] = x[:7] + (x[7] % 8192,) + x[8:]
    p = model(ch, ncyc, hdr, rec)
    p.cmdt = {r[3] for r in p.log if r[0] == "cmd"}
    exp, first = expected(p)
    err = None
    for i, (x, y) in enumerate(zip(got, exp)):
        if x != y:
            err = "record %d: rtl %s model %s" % (i, x, y)
            break
    if err is None and len(got) != len(exp):
        err = "%d records, model %d; next %s" % (len(got), len(exp), (got if len(got) > len(exp) else exp)[min(len(got), len(exp))])
    fl, ff = p.flags, p.first
    ef = [int(fl.late), int(fl.overlap), int(fl.stale), int(fl.underrun), int(ff is not None)]
    if err is None and F[:5] != ef:
        err = "flags rtl %s model %s" % (F[:5], ef)
    if err is None and ff is not None:
        ex = [KIND.index(ff.kind), ff.t, ff.blk, int(ff.addr is not None)] + ([ff.addr % 8192] if ff.addr is not None else [])
        if F[5:5 + len(ex)] != ex:
            err = "first fault rtl %s model %s" % (F[5:], ff)
    if err is None:
        want = first or (0, 0, 0, 0)
        rn = U[4] - (U[4] - U[3]) % 8192
        if (U[0], U[0] and U[1], U[0] and U[2], U[0] and rn) != want:
            err = "stream fault rtl %s (record %d) model %s" % (U, rn, want)
    if err is None and ch.wait is not None and p.longest > ch.wait:
        err = "waits %d cycles for a header or record: lost, not late" % p.longest
    if err is None and ch.clean and any(ef[:4]):
        err = "must be clean: %s" % (ff,)
    if err is None and ch.short and not fl.underrun:
        err = "must flag an underrun"
    npul = sum(r[0] == "pulse" for r in p.log)
    from collections import Counter
    if err is None and ch.clean and ch.streams and name.startswith("rb") and npul != sum(len(s) for s in ch.want):
        err = "pulses missing"
    kinds = Counter(x[3] for x in exp if x[3] not in ("p", "bound", "cmd", "decide"))
    return name, c, err, npul, len(exp), dict(kinds), U, sum(ef[:4]) > 0


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    opt = dict((a[2:].split("=") + ["1"])[:2] for a in sys.argv[1:] if a.startswith("--"))
    work, suite = os.path.abspath(args[0]), args[1]
    n, stall, seed = int(opt.get("n", 1)), int(opt.get("stall", 1)), int(opt.get("seed", 1))
    k, gates = int(opt.get("cases", 20)), int(opt.get("gates", 100000))
    if "again" not in opt:                             # again: compare a kept run once more
        shutil.rmtree(work, ignore_errors=True)
        os.makedirs(work)
    rng = np.random.default_rng(seed)
    cases = []
    if suite == "rb":
        ch, nc = rb(n, gates, rng)
        for c in ch:
            c.want = [np.zeros(gates + 1)]
        cases.append(("rb", ch, nc, None))
    for i in range(k if suite != "rb" else 0):
        if suite in ("mixed", "bad"):
            ch, nc = mixed(n, rng, bad=suite == "bad")
            cases.append(("%s%d" % (suite, i), ch, nc, None))
        elif suite == "starve":
            if i % 3:
                ch, nc = mixed(n, rng)
                st = (int(rng.integers(2000, max(2001, nc - 4000))), int(rng.integers(8000, 50000)))
            elif i % 2:
                (ch, nc), st = sparse(n, rng), None
            else:
                ch, nc, st = dense(n, rng)
            for c in ch:
                c.wait = (st[1] if st else 0) + 8000
            cases.append(("starve%d" % i, ch, nc, st))
        elif suite == "reopen":
            ch, nc = reopen(n, rng)
            cases.append(("reopen%d" % i, ch, nc, None))
        elif suite == "stop":
            ch, nc = stops(n, rng)
            cases.append(("stop%d" % i, ch, nc, None))
        elif suite == "branch":
            head = [16, 64, 512, 1024, 2048 + 320 * (n - 1), 4096 + 320 * (n - 1)][i % 6]
            ch, nc = branch(n, rng, head, cut=bool(i // 6 % 2))
            cases.append(("branch%d_%d" % (i, head), ch, nc, None))
    write(work, cases, n)
    err = None if "again" in opt else simulate(work, n, stall, seed)
    if err:
        print("FAIL %s n=%d stall=%d seed=%d: %s" % (suite, n, stall, seed, err))
        return 1
    jobs, cur, buf, notes, ends = [], None, None, [], 0
    for ln in open(os.path.join(work, "out.txt")):
        w = ln.split()
        if w[0] == "case":
            cur, buf = w[1], [[] for _ in range(n)]
        elif w[0] == "end":
            nm, ch, nc, _ = cases[ends]
            jobs += [(nm, c, ch[c], nc, buf[c]) for c in range(n)]
            ends += 1
        elif w[0] in ("raw", "mem", "NO_END"):
            notes.append(w)
        else:
            buf[int(w[0])].append(w[1:])
    with Pool(min(4, len(jobs))) as pool:
        res = pool.map(check, jobs, 1)
    bad = [r for r in res if r[2]]
    for r in bad[:6]:
        print("  FAIL %s channel %d: %s" % r[:3])
    rawbad = [x for x in notes if x[0] == "raw" and (x[2] != "0" or x[1] != x[3])] + [x for x in notes if x[0] == "NO_END"]
    rerr = notes[-1][-1] != "0"
    from collections import Counter
    kinds = Counter()
    for r in res:
        kinds.update(r[5])
    ok = not bad and not rawbad and not rerr and ends == len(cases)
    low = min([r[6][6] for r in res if r[6]] or [0])
    print("%s %s: %d channel(s), stalls %d, seed %d: %d cases, %d channel runs, %d cycles per channel, %d pulses, %d records equal, "
          "%d runs with a fault; %s; lowest ring level %d B; %s%s" % (
              "PASS" if ok else "FAIL", suite, n, stall, seed, len(cases), len(res), sum(c[2] for c in cases), sum(r[3] for r in res),
              sum(r[4] for r in res if not r[2]), sum(r[7] for r in res), dict(kinds), low, " ".join(notes[-1]),
              "; plain-word client wrong: %s" % rawbad[:2] if rawbad else ""))
    if "keep" not in opt:
        for f in os.listdir(work):
            if f.endswith(".hex") or f in ("out.txt",):
                os.remove(os.path.join(work, f))
        shutil.rmtree(os.path.join(work, "xsim.dir"), ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
