"""Using the QICK II emulator: build a program with the driver, run it, read the flags, get
the DAC samples of one pulse, close a feedback loop against a toy qubit, measure a sweep's
windows all at once, and run 10^4 feedback shots in batches.

    python example.py

Runs in a few seconds with the C core, under a minute on the pure-Python engine
(chosen automatically when no C compiler is found; QICK_EMU_BACKEND=py forces it).
"""
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "qick_lib"))
sys.path.insert(0, HERE)

from qick.qick2 import player_drv as drv                       # noqa: E402
from qick.qick2.player_emu import Cmd, Tables, Lookup, Fixed, Loop  # noqa: E402
from qick.qick2.emu import System, backend                    # noqa: E402

F = 0x1000_0000          # 1/16 of the clock per sample: 37.44 MHz at 599.04 MHz

# ---------------------------------------------------------------- 1. a program, run, flags
tb, blk = drv.compile_pulses([
    dict(t=0, freq=F, gain=20000, env=0, dur=32),               # two clocks
    dict(t=2, freq=F, phase=0x4000_0000, gain=20000, env=2, dur=16),
    dict(t=4, sub=5, freq=2 * F, gain=10000, env=4, dur=40,      # starts 5 samples into clock 4
         frate=1 << 28),                                        # with a frequency ramp
], reps=3, length=8)
s = System()
s.tone("q", tb)
s.send(0, "q", Cmd.start(blk))
res = s.run(200)
q = res["q"]
print("backend:", "C core" if backend.available()["c"][0] else "pure Python")
print("pulses:", q.npulses, " flags:", q.flags, " first fault:", q.first)
p = q.pulses()
print("starts (cycle, abs. sample, pulse):", [tuple(int(v) for v in x) for x in zip(p["t"], p["tAbs"], p["pulse"])][:5], "...")

# a mistake the player flags: the same block with an overlap (pulse 0 now 3 clocks long)
tb2, blk2 = drv.compile_pulses([dict(t=0, freq=F, gain=20000, env=0, dur=48),
                                dict(t=2, freq=F, gain=20000, env=2, dur=16)], length=4)
s2 = System()
s2.tone("q", tb2)
s2.send(0, "q", Cmd.start(blk2))
r2 = s2.run(100)["q"]
print("overlapping program: flags", r2.flags, " first fault", r2.first)

# ---------------------------------------------------------------- 2. samples of one pulse
env = np.zeros((16, 16, 2), dtype=np.int64)
env[:, :, 0] = 30000                                            # flat envelope, I only
t0 = int(p["t"][2])                                             # the chirped pulse
y = q.samples(env, t0, t0 + 4)                                  # 4 clocks = 64 samples
print("chirp samples:", y[5:15], "... (bit-exact generator model, int16)")

# ---------------------------------------------------------------- 3. feedback, toy qubit
# Active reset: measure, play a pi pulse when the result is 1, repeat until 0; then a
# few gates and a final measurement. The readout stand-in is a second player whose
# pulses are acquisition windows; a window's result bit is valid `latency` cycles after
# its last sample and the drive's lookup branches on it.
from qick.qick2.player_emu import Cfg  # noqa: E402


class ToyQubit:
    """Ground (0) or excited (1); a pi pulse flips it; each measurement reads it with 2 %
    error; a random thermal excitation of 30 % before each shot."""

    def __init__(self):
        self.s = None
        self.t_last = 0

    def measure(self, w, ctx):
        if self.s is None:                                       # new shot
            self.s = int(ctx.rng.random() < 0.3)
        pis = ctx.pulses("q", self.t_last, w.t)                   # drive pulses since last time
        self.s ^= int((pis["pulse"] == 0).sum()) & 1
        self.t_last = w.t
        out = self.s ^ int(ctx.rng.random() < 0.02)
        if w.bit == 1:
            self.s = None
        return out


c = Cfg()
LM = 64
d = Tables(c)
pi = d.pulse(freq=F, gain=30000, env=0, dur=32)
x2 = d.pulse(freq=F, gain=15000, env=0, dur=16)
d.block([], length=LM, next=Lookup((0,), (2, 1)))                # 0: measure; bit 0 -> 2, 1 -> 1
d.block([(pi, 0)], length=6, next=Fixed(0))                     # 1: pi, measure again
d.block([(x2, 0), (x2, 1)], length=6, next=Fixed(3))            # 2: gates
d.block([], length=LM, next=Loop(0, 1000, 0, None))            # 3: final measurement, next shot
ro = Tables(c)
w_reset = ro.pulse(freq=F, gain=1, env=0, dur=256)              # env = the window's result bit
w_final = ro.pulse(freq=F, gain=1, env=1, dur=256)
ro.block([(w_reset, 0)], length=LM, next=Lookup((0,), (2, 1)))
ro.block([], length=6, next=Fixed(0))
ro.block([], length=6, next=Fixed(3))
ro.block([(w_final, 0)], length=LM, next=Loop(0, 1000, 0, None))
s3 = System(seed=1)
s3.tone("q", d)
s3.readout("r", ro)                                             # latency: qick2_timing.json
s3.measure_with(ToyQubit())
s3.send(0, "q", Cmd.start(0))
s3.send(0, "r", Cmd.start(0))
r3 = s3.run(1000 * (3 * LM + 40) + 4000)
m = r3.measurements
final = [x.bit for x in m if x.window.bit == 1]
resets = [x for x in m if x.window.bit == 0]
first = [x.bit for i, x in enumerate(m) if x.window.bit == 0 and (i == 0 or m[i - 1].window.bit == 1)]
print(f"1000 shots: {len(resets)} reset measurements, {int((r3['q'].pulses()['pulse'] == 0).sum())} "
      f"pi pulses; excited fraction: first measurement {np.mean(first):.3f}, final {np.mean(final):.3f}; "
      f"faults: {r3.any_fault()}")

# ---------------------------------------------------------------- 4. vectorised measurement
# Without feedback, the model can take every window at once: measure_all(W, ctx) gets a
# structured array (start, length, frequency, phase, gain, pulse, ..., and the slot
# snapshot each window was resolved with) and returns arrays. With index slots (slot l
# stepped by 1 at loop level l) the slots are the loop indices of each window.
import programs as P  # noqa: E402
s4, n4 = P.sweep2d(nd=100, nf=100, navg=10, rep=100)
s4.measure_with(P.SweepModel())
r4 = s4.run(n4)
W = r4.windows
mean_I = np.zeros((10, 100, 100))
mean_I[W["slots"][:, 2], W["slots"][:, 1], W["slots"][:, 0]] = r4.I
print(f"sweep: {len(W)} windows; mean I over averages at (f 50, g 0..4):",
      np.round(mean_I.mean(axis=0)[50, :5], 3))

# ---------------------------------------------------------------- 5. batched shots
# Independent shots of one program (reset loop + 100 gates + final measurement), 10^4 of
# them advanced together; the model is called once per round with arrays over the shots.
# Shot k draws from the stream of System(seed=(seed, k)): the same as running it alone.
nshots = 10_000 if backend.available()["c"][0] else 300     # pure Python: shot by shot
s5, n5 = P.rb_shot(n_gates=100)
r5 = s5.run_shots(nshots, n5)
fin = r5.windows["env"] == 1
print(f"{nshots} batched shots: {len(r5.windows)} windows, final excited fraction "
      f"{r5.bits[fin].mean():.3f}, any fault: {bool(r5.flags.any())}")
