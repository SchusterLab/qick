"""Representative QICK II programs for the emulator benchmarks, tests and example.

Each builder returns a ``qick.qick2.emu.system.System`` ready to run, and the number of
cycles to run it for. Times are player cycles (599.04 MHz, 16 samples per cycle).

* ``dense``: a fixed chain, a pulse on every clock (one block of L entries linked to
  itself), four kinds of pulse with virtual-Z frame increments.
* ``rb_reset``: randomized-benchmarking-like shots with active reset, no conductor: a
  reset measurement, a lookup on its result bit (pi pulse and measure again, or go on),
  n gates on consecutive clocks, a final measurement, a counted loop over shots. A drive
  tone and a readout stand-in with the same block structure branch on the same bit; the
  result comes from a toy qubit (:class:`ToyQubit`) through the measurement hook.
* ``sweep2d``: amplitude x frequency sweep (gain slot stepped by the block's repeats,
  frequency slot by a counted loop), averaged by an outer loop, a readout window in
  every repetition: nd x nf x navg repetitions, no commands after the start.
* ``ramsey2d``: as ``sweep2d`` with the inner sweep a delay (a time-offset slot).
* ``idle``: pulses separated by long waits (``wait`` cycles each).
"""
from __future__ import annotations

import os
import random
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "qick_lib"))

from qick.qick2.player_emu import Cfg, Tables, Slot, Stop, Fixed, Lookup, Loop, Cmd  # noqa: E402
from qick.qick2.emu.system import System  # noqa: E402

F0 = 0x1234_5678
Q = 1 << 30                 # 90 degrees of a 32-bit phase word


def dense(ncyc=100_000, L=16, backend="auto", macro=True):
    cfg = Cfg()
    tb = Tables(cfg)
    ps = [tb.pulse(freq=F0 + 1000 * k, phase=k * Q, gain=8000 + k, env=k, dur=16, frame=0,
                   inc=(k % 2) * Q, when="before") for k in range(4)]
    tb.block([(ps[i % 4], i) for i in range(L)], length=L, next=Fixed(0))
    s = System(backend=backend, macro=macro)
    s.tone("q", tb)
    s.send(0, "q", Cmd.start(0))
    return s, ncyc


class ToyQubit:
    """Toy two-level qubit for the measurement hook. Between measurements it follows the
    drive: each pi pulse flips it; a run of RB gates leaves it in its initial state with
    probability 1/2 + 1/2 (1 - eps)^n, else flipped. A measurement reports the state with
    readout error ``e_ro`` and projects it on the reported value; after the last
    measurement of a shot the qubit thermalises (excited with ``p_th``)."""

    def __init__(self, drive="q", pi_pulse=0, gate_pulses=(), eps=0.002, e_ro=0.02, p_th=0.1,
                 final_pulse=None):
        self.drive, self.pi = drive, pi_pulse
        self.is_gate = np.zeros(max(list(gate_pulses) + [pi_pulse]) + 1, dtype=bool)
        self.is_gate[list(gate_pulses)] = True
        self.eps, self.e_ro, self.p_th, self.final = eps, e_ro, p_th, final_pulse
        self.s = 0
        self.t_last = 0

    def measure(self, w, ctx):
        rng = ctx.rng
        ps = ctx.pulses(self.drive, self.t_last, w.t)["pulse"]
        self.s ^= int((ps == self.pi).sum()) & 1
        ng = int(self.is_gate[ps].sum()) if len(ps) else 0
        if ng:
            if rng.random() > 0.5 + 0.5 * (1 - self.eps) ** ng:
                self.s ^= 1
        self.t_last = w.t
        bit = self.s ^ (rng.random() < self.e_ro)
        self.s = int(bit)
        if self.final is not None and w.pulse == self.final and rng.random() < self.p_th:
            self.s = 1
        I = (1.0 if bit else -1.0) + 0.3 * rng.standard_normal()
        return I, 0.3 * rng.standard_normal(), bool(bit)


class RoundToyQubit:
    """:class:`ToyQubit` for :meth:`System.run_shots`: the same physics, one state per
    shot, vectorised over the shots of a round. Each shot starts thermal (excited with
    ``p_th``). Draws per row, in this order: the thermal start (first round only), the
    gate error (only if the row's shot played gates), the readout error."""

    def __init__(self, drive="q", pi_pulse=0, gate_pulses=(), eps=0.002, e_ro=0.02, p_th=0.1):
        self.drive, self.pi = drive, pi_pulse
        self.is_gate = np.zeros(max(list(gate_pulses) + [pi_pulse]) + 1, dtype=bool)
        self.is_gate[list(gate_pulses)] = True
        self.eps, self.e_ro, self.p_th = eps, e_ro, p_th
        self.state = {}

    def measure_round(self, W, ctx):
        shots = W["shot"]
        first = W["round"] == 0
        u = ctx.random(first)
        s = np.array([self.state.get(int(k), 0) for k in shots], dtype=np.int64)
        s = np.where(first, (u < self.p_th).astype(np.int64), s)
        # per row: pi pulses and gates its shot played since its previous window
        cnt = ctx.pulse_counts(self.drive)
        npi = cnt[:, self.pi]
        ng = cnt[:, :len(self.is_gate)] @ self.is_gate[:cnt.shape[1]].astype(np.int64)
        s ^= npi & 1
        g = ctx.random(ng > 0)
        flip = (ng > 0) & (g > 0.5 + 0.5 * (1 - self.eps) ** ng)
        s ^= flip.astype(np.int64)
        r = ctx.random()
        bit = s ^ (r < self.e_ro)
        for k, b in zip(shots.tolist(), bit.tolist()):
            self.state[k] = int(b)
        I = np.where(bit, 1.0, -1.0)
        return I, np.zeros(len(W)), bit.astype(bool)


class SweepModel:
    """A resonator stand-in for sweeps: I = a Lorentzian in the window's frequency offset
    from ``f0`` plus noise, bit = I > 0. ``measure`` per window, ``measure_all`` over
    every window at once (same distribution; the draws are in a different order)."""

    def __init__(self, f0=0x0800_0000, width=1 << 22, sigma=0.3):
        self.f0, self.w, self.sigma = f0, width, sigma

    def _I(self, freq, z):
        d = (np.asarray(freq, dtype=np.float64) - self.f0) / self.w
        return 1.0 / (1.0 + d * d) - 0.5 + self.sigma * z

    def measure(self, w, ctx):
        I = float(self._I(w.freq, ctx.normal()))
        return I, 0.0, I > 0

    def measure_all(self, W, ctx):
        I = self._I(W["freq"], ctx.normal(len(W)))
        return I, np.zeros(len(W)), I > 0


def rb_shot(n_gates=100, seed=7, backend="auto", lat=24, model=None):
    """One shot of ``rb_reset`` (reset loop, gates, final measurement) for
    :meth:`System.run_shots`; returns (system, cycles per shot)."""
    s, ncyc = rb_reset(shots=1, n_gates=n_gates, seed=seed, backend=backend, macro=False, lat=lat)
    d = s.chans["q"].tables
    gates = list(range(1, len(d.pulses)))
    s.measure_with(model or RoundToyQubit("q", 0, gates))
    return s, ncyc


def rb_reset(shots=1000, n_gates=100, seed=7, backend="auto", macro=True, lat=24, model=None):
    cfg = Cfg()
    rng = random.Random(seed)
    LM = 64                 # measurement block: window 16 cycles + latency 24 + lookahead 24
    W = 16 * 16             # window: 16 cycles
    # drive tone
    d = Tables(cfg)
    pi = d.pulse(freq=F0, gain=30000, env=0, dur=32)
    gates = [d.pulse(freq=F0, phase=ph, gain=g, env=1, dur=16, inc=z * Q, when="before")
             for ph in (0, Q) for g in (8000, 16000) for z in range(4)]
    MEAS, PI, GO, FIN = 0, 1, 2, 3
    d.block([], length=LM, next=Lookup((0,), (GO, PI)))
    d.block([(pi, 0)], length=6, next=Fixed(MEAS))
    seq = [rng.choice(gates) for _ in range(n_gates)]
    d.block([(g, k) for k, g in enumerate(seq)], length=max(6, n_gates), next=Fixed(FIN))
    d.block([], length=LM, next=Loop(0, shots, MEAS, None))
    # readout stand-in: same structure, windows in the measurement blocks
    r = Tables(cfg)
    win_reset = r.pulse(freq=0x0800_0000, gain=1, env=0, dur=W)       # env = result bit 0
    win_final = r.pulse(freq=0x0800_0000, gain=1, env=1, dur=W)       # bit 1: to the host only
    r.block([(win_reset, 0)], length=LM, next=Lookup((0,), (GO, PI)))
    r.block([], length=6, next=Fixed(MEAS))
    r.block([], length=max(6, n_gates), next=Fixed(FIN))
    r.block([(win_final, 0)], length=LM, next=Loop(0, shots, MEAS, None))
    s = System(backend=backend, macro=macro, seed=seed)
    s.tone("q", d)
    s.readout("r", r, latency=lat)
    s.measure_with(model or ToyQubit("q", pi, gates, final_pulse=win_final))
    s.send(0, "q", Cmd.start(MEAS))
    s.send(0, "r", Cmd.start(MEAS))
    # an upper bound on the run: every shot with up to 3 resets
    ncyc = 24 + shots * (4 * (LM + 6) + max(6, n_gates) + LM) + 100
    return s, ncyc


def sweep2d(nd=100, nf=100, navg=1, rep=1000, backend="auto", macro=True):
    cfg = Cfg()
    tb = Tables(cfg)
    x = tb.pulse(freq=Slot(1), gain=Slot(0), env=0, dur=64)
    SW, AVG = 0, 1
    tb.block([(x, 0)], length=rep, reps=nd, lvl=0, next=Loop(1, nf, SW, AVG))
    tb.block([], length=6, next=Loop(2, navg, SW, None))
    tb.step(0, 0, 300)              # gain: +300 per repetition
    tb.step(1, 1, 250_000)          # frequency: +250000 per frequency point
    ro = Tables(cfg)
    w = ro.pulse(freq=0x0800_0000, gain=1, env=1, dur=512)
    ro.block([(w, 10)], length=rep, reps=nd, lvl=0, next=Loop(1, nf, SW, AVG))
    ro.block([], length=6, next=Loop(2, navg, SW, None))
    for lvl in range(3):            # index slots: slot l = the loop index of level l
        ro.step(lvl, lvl, 1)
    s = System(backend=backend, macro=macro)
    s.tone("q", tb)
    s.readout("r", ro)
    s.send(0, "q", Cmd.slot(0, 1000), Cmd.slot(1, 50_000_000), Cmd.start(SW))
    s.send(0, "r", Cmd.start(SW))
    return s, 24 + nd * nf * navg * rep + navg * 6 + 50


def ramsey2d(nd=100, nf=100, navg=1, rep=1000, backend="auto", macro=True):
    cfg = Cfg()
    tb = Tables(cfg)
    a = tb.pulse(freq=Slot(1), gain=9000, env=0, dur=16)
    b = tb.pulse(freq=Slot(1), gain=9000, env=0, dur=16, toff=0)
    SW, AVG = 0, 1
    tb.block([(a, 0), (b, 1)], length=rep, reps=nd, lvl=0, next=Loop(1, nf, SW, AVG))
    tb.block([], length=6, next=Loop(2, navg, SW, None))
    tb.step(0, 0, 3)                # delay: +3 cycles per repetition
    tb.step(1, 1, 250_000)
    s = System(backend=backend, macro=macro)
    s.tone("q", tb)
    s.send(0, "q", Cmd.slot(0, 5), Cmd.slot(1, 50_000_000), Cmd.start(SW))
    return s, 24 + nd * nf * navg * rep + navg * 6 + 50


def idle(n=10, wait=599_040, backend="auto", macro=True):
    cfg = Cfg()
    tb = Tables(cfg)
    x = tb.pulse(freq=F0, gain=10000, env=0, dur=64)
    tb.block([(x, 0)], length=wait, reps=n)
    s = System(backend=backend, macro=macro)
    s.tone("q", tb)
    s.send(0, "q", Cmd.start(0))
    return s, 24 + n * wait + 10
