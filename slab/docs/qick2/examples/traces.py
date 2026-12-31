"""A trace of the readout window, and integration weights made from two of them."""
import numpy as np

from common import measure
from measurements import QUBIT, READOUT, gate


def main():
    trace = dict(ro=READOUT, reps=400, relax=5, decimated=True)
    g, e = measure([dict(trace, seq=[]), dict(trace, seq=[gate("pi", 0.08)])], QUBIT)
    zg, ze = g["i"] + 1j * g["q"], e["i"] + 1j * e["q"]
    dt = float(g["dt"])
    # weights: the conjugate of e - g, one per bin, as int16 columns i, q (the readout multiplies by (q - j i) / 65536)
    w = np.conj(ze - zg)
    w = w / np.max(np.abs(w)) * 32000
    weights = dict(q=[int(v) for v in np.round(w.real)], i=[int(v) for v in np.round(-w.imag)])
    a, b = measure([dict(ro=dict(READOUT, weights=weights), reps=200, relax=5, seq=s) for s in ([], [gate("pi", 0.08)])], QUBIT)
    d = (b["i"] + 1j * b["q"] - a["i"] - 1j * a["q"])[0]
    out = dict(bins=len(zg), dt_ns=1e3 * dt, angle=float(np.degrees(np.angle(d))))
    print("%(bins)d bins of %(dt_ns).1f ns; with the weights e - g lies at %(angle).1f degrees, on +I" % out)
    return out


if __name__ == "__main__":
    main()
