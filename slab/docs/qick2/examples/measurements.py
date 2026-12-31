"""Rabi, T1 and Ramsey as sequence descriptions, on a simulated qubit whose numbers we know."""
import numpy as np

from common import measure

QUBIT = dict(f_q=3563.6, f_r=750.4, pi_amp=0.08, t1=40.0, t2=20.0, noise=0.05)      # MHz, MHz, gain, us, us

# The readout: a 1.8 us pulse at 750.1 MHz; the window opens 0.2 us after it starts and lasts 1.5 us.
READOUT = dict(gen="readout.tone", ch="ro0", freq=750.1, gain=0.05, length=1.5, pulse_length=1.8, trig_offset=0.2, phase=0)


def gate(name, gain, phase=0):
    """A Gaussian pulse on the qubit: sigma 35 ns."""
    return dict(type="pulse", name=name, gen="qubit.drive", style="gauss", sigma=0.035, freq=3563.6, gain=gain, phase=phase)


def sweep(a, b):
    return dict(sweep=[a, b])


COMMON = dict(ro=READOUT, reps=200, relax=5)
DETUNING = 0.5                                                                      # MHz: the second Ramsey pulse's phase turns this fast

ground = dict(COMMON, seq=[])
excited = dict(COMMON, seq=[gate("pi", 0.08)])
rabi = dict(COMMON, seq=[gate("pi", sweep(0, 0.24))], steps=61, x=["pulse", "pi", "gain"])
t1 = dict(COMMON, seq=[gate("pi", 0.08), dict(type="delay", t=sweep(0, 120), tag="wait")], steps=41, x=["time", "wait"])
ramsey = dict(COMMON, seq=[gate("a", 0.04), dict(type="delay", t=sweep(0, 20), tag="wait"), gate("b", 0.04, phase=sweep(0, 360 * DETUNING * 20))],
              steps=81, x=["time", "wait"])


def fit(x, y, shape, grid):
    """The value v of the grid for which offset + height * shape(x, v) is closest to y."""
    def error(v):
        a = np.column_stack([np.ones(len(x)), *np.atleast_2d(shape(x, v))])
        return np.sum((y - a @ np.linalg.lstsq(a, y, rcond=None)[0]) ** 2)
    return float(grid[np.argmin([error(v) for v in grid])])


def main():
    g, e, *data = measure([ground, excited, rabi, t1, ramsey], QUBIT)
    g, e = [(d["i"] + 1j * d["q"])[0] for d in (g, e)]
    r, d, f = [(k["x"], (((k["i"] + 1j * k["q"]) - g) * np.conj(e - g)).real / abs(e - g) ** 2) for k in data]      # excited fraction
    out = dict(pi_gain=fit(*r, lambda x, v: np.cos(np.pi * x / v), np.linspace(0.06, 0.1, 401)),
               t1_us=fit(*d, lambda x, v: np.exp(-x / v), np.linspace(15, 100, 851)),
               ramsey_MHz=fit(*f, lambda x, v: np.exp(-x / 20) * np.array([np.cos(2 * np.pi * v * x), np.sin(2 * np.pi * v * x)]), np.linspace(0.2, 0.8, 1201)))
    print("pi pulse at gain %(pi_gain).4f (planted 0.0800), T1 %(t1_us).1f us (40.0), Ramsey fringe %(ramsey_MHz).3f MHz (0.500)" % out)
    return out


if __name__ == "__main__":
    main()
