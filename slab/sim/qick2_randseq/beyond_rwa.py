"""Is a phase-shifted X/2 a Y/2 for short pulses? A transmon (3 levels, f01 = 1924.17 MHz,
anharmonicity -200 MHz; or 2 levels) driven in the lab frame, no rotating-wave approximation, by
the DAC samples the player emulator produces (player_emu Ev.samples: per-sample phase word and
gain, y[n] = env[n] cos(2 pi phase[n] / 2^32) gain / 32768, 8601.6 MS/s, held for one sample).

For each gate length: calibrate X/2 (drive scale and the two free virtual-Z corrections before
and after) at one start cycle; play the same pulse with its phase word + a quarter turn and
score it as Y/2 with the same corrections (what a phase-only Y/2 is); calibrate the best Y/2
(scale, phase and corrections free). Also: the calibrated X/2 played at the other 15 start
cycles of a 16-cycle period (the carrier-envelope phase changes by 0.579 turn per G cycle), as
the same table entry would be in a random sequence.

  python beyond_rwa.py
"""
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', 'qick_lib'))
from qick.qick2.player_emu import Player, Inp, Cmd, Cfg, Tables  # noqa: E402

FS = 8601.6e-3            # GS/s (G = 537.6 MHz x 16)
F01 = 1.9241674           # GHz
ALPHA = -0.200            # GHz
DT = 1.0 / FS             # ns per sample
GAIN = 16000
CFG = Cfg()
FREQ = int(round(F01 / FS * 2 ** 32))
FD = FREQ * FS / 2 ** 32  # the carrier the word actually gives (GHz)


def emulated_samples(nsamp, start_cycle, phase_word):
    """The drive samples of one Hann-envelope pulse as the player emulator plays it."""
    tb = Tables()
    p = tb.pulse(freq=FREQ, phase=phase_word, gain=GAIN, env=0, dur=nsamp)
    b = tb.block([(p, 0)], length=(nsamp + 15) // 16)
    res = Player(tb).run(start_cycle + (nsamp + 15) // 16 + 4, {0: Inp(cmds=[Cmd.start_at(b, start_cycle)])})
    (ev,) = res.pulses
    ph, _, g = ev.samples(CFG)
    n = np.arange(nsamp)
    env = np.round(32767 * np.sin(np.pi * (n + 0.5) / nsamp) ** 2) / 32767
    denv = (np.pi / nsamp) * np.sin(2 * np.pi * (n + 0.5) / nsamp) / DT        # d env / dt, 1/ns
    th = 2 * np.pi * np.array([int(v) for v in ph], float) / 2 ** 32
    gg = np.array([int(v) for v in g], float) / 32768
    # y = Re[(env + j beta denv) e^{j th}] gain/32768 = env cos th - beta denv sin th (DRAG on Q)
    return ev.tAbs, env * np.cos(th) * gg, -denv * np.sin(th) * gg


def propagate(y, scale, levels):
    """Lab-frame propagator over the samples (zero-order hold), returned in the frame rotating
    at the carrier referenced to absolute time 0 (the player's coherent phase)."""
    w = 2 * np.pi * np.array([0, F01, 2 * F01 + ALPHA][:levels])
    a = np.diag(np.sqrt(np.arange(1, levels)), 1)
    X = a + a.T
    Hs = np.diag(w)[None] + scale * y[:, None, None] * X[None]
    ev, V = np.linalg.eigh(Hs)
    Us = V @ (np.exp(-1j * ev * DT)[:, :, None] * np.conj(np.transpose(V, (0, 2, 1))))
    U = np.eye(levels, dtype=complex)
    for u in Us:
        U = u @ U
    return U


def to_frame(U, t0, t1, levels):
    wf = 2 * np.pi * FD * np.arange(levels)
    return np.diag(np.exp(1j * wf * t1)) @ U @ np.diag(np.exp(-1j * wf * t0))


def rz(t):
    return np.diag([1, np.exp(1j * t)])


def rxy(phi, theta=np.pi / 2):
    return (math.cos(theta / 2) * np.eye(2) - 1j * math.sin(theta / 2) *
            np.array([[0, math.cos(phi) - 1j * math.sin(phi)], [math.cos(phi) + 1j * math.sin(phi), 0]]))


def fid(Uq, V):
    """Average gate fidelity in the qubit subspace (Uq: the 2x2 block, may leak)."""
    return (abs(np.trace(V.conj().T @ Uq)) ** 2 + np.trace(Uq.conj().T @ Uq).real) / 6


class Gate:
    def __init__(self, nsamp, levels):
        self.n, self.levels, self.cache = nsamp, levels, {}

    def Uq(self, scale, start_cycle, phase_word, beta=0.0):
        key = (start_cycle, phase_word)
        if key not in self.cache:
            self.cache[key] = emulated_samples(self.n, start_cycle, phase_word)
        tabs, yi, yq = self.cache[key]
        U = propagate(yi + beta * yq, scale, self.levels)
        Uf = to_frame(U, tabs * DT, (tabs + self.n) * DT, self.levels)
        return Uf[:2, :2]


class _Res:
    def __init__(self, x, fun):
        self.x, self.fun = x, fun


def minimize(f, x0, steps, iters=3000, tol=1e-13):
    """Nelder-Mead (numpy only)."""
    n = len(x0)
    pts = [np.array(x0, float)] + [np.array(x0, float) + np.eye(n)[i] * steps[i] for i in range(n)]
    vals = [f(p) for p in pts]
    for _ in range(iters):
        o = np.argsort(vals)
        pts, vals = [pts[i] for i in o], [vals[i] for i in o]
        if abs(vals[-1] - vals[0]) < tol:
            break
        c = np.mean(pts[:-1], axis=0)
        xr = c + (c - pts[-1]); fr = f(xr)
        if fr < vals[0]:
            xe = c + 2 * (c - pts[-1]); fe = f(xe)
            pts[-1], vals[-1] = (xe, fe) if fe < fr else (xr, fr)
        elif fr < vals[-2]:
            pts[-1], vals[-1] = xr, fr
        else:
            xc = c + 0.5 * (pts[-1] - c); fc = f(xc)
            if fc < vals[-1]:
                pts[-1], vals[-1] = xc, fc
            else:
                pts = [pts[0]] + [pts[0] + 0.5 * (p - pts[0]) for p in pts[1:]]
                vals = [vals[0]] + [f(p) for p in pts[1:]]
    i = int(np.argmin(vals))
    return _Res(pts[i], vals[i])


def calibrate(gate, target, start, phase_free, scale0, phase_word=0):
    def cost(x):
        s, a, b, beta = x[0], x[1], x[2], x[3]
        pw = int(round(x[4] / (2 * np.pi) * 2 ** 32)) % 2 ** 32 if phase_free else phase_word
        return 1 - fid(rz(b) @ gate.Uq(s, start, pw, beta) @ rz(a), target)
    best = None
    for a0 in (0.0, 1.0, -1.0):
        x0 = [scale0, a0, -a0, 0.0 if gate.levels == 2 else -0.5 / (2 * np.pi * ALPHA)] + \
             ([phase_word / 2 ** 32 * 2 * np.pi] if phase_free else [])
        r = minimize(cost, x0, [0.05 * scale0, 0.3, 0.3, 0.2] + ([0.3] if phase_free else []), iters=6000)
        if best is None or r.fun < best.fun:
            best = r
    return best


def main():
    start = 1000
    print('f01 %.4f GHz, alpha %.0f MHz, carrier %.6f GHz, %.1f MS/s; Hann envelopes' % (F01, ALPHA * 1e3, FD, FS * 1e3))
    print('%-6s %-7s %10s %10s %10s %10s %12s' % ('levels', 'T (ns)', '1-F X/2', '1-F Yshift', '1-F Ybest',
                                                    'shift-best', 'X/2 other starts (worst extra)'))
    for levels in (2, 3):
        for nsamp in (32, 64, 176, 352):
            T = nsamp * DT
            g = Gate(nsamp, levels)
            # area of the Hann envelope: mean 0.5; theta = scale * GAIN/32768 * 0.5 * T  (RWA: Omega/2 * T ...)
            s0 = (np.pi / 2) / (0.5 * T * GAIN / 32768)
            X = rxy(0.0)
            rx = calibrate(g, X, start, False, s0)
            s, a, b, beta = rx.x[:4]
            # which sign of phase is +Y in this frame: the RWA convention, from the long pulse below
            out = {}
            for sgn in (1, -1):
                Y = rxy(sgn * np.pi / 2)
                Ush = g.Uq(s, start, 1 << 30, beta)
                fsh = fid(rz(b) @ Ush @ rz(a), Y)
                out[sgn] = (fsh, Y)
            sgn = max(out, key=lambda k: out[k][0])
            fsh, Y = out[sgn]
            ry = calibrate(g, Y, start, True, s, phase_word=1 << 30)
            spread = [1 - fid(rz(b) @ g.Uq(s, start + k, 0, beta) @ rz(a), X) - rx.fun for k in range(16)]
            print('%-6d %-7.2f %10.2e %10.2e %10.2e %10.2e %12.2e' % (levels, T, rx.fun, 1 - fsh, ry.fun,
                                                                   (1 - fsh) - ry.fun, max(spread)))


if __name__ == '__main__':
    main()
