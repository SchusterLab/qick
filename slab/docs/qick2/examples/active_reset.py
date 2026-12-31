"""Active reset: read the qubit, flip it if it was excited, twice; then measure."""
import numpy as np

from common import measure
from measurements import COMMON, QUBIT, READOUT, gate


def main():
    # 1. where g and e are in the IQ plane
    g, e = [(d["i"] + 1j * d["q"])[0] for d in measure([dict(COMMON, seq=s) for s in ([], [gate("pi", 0.08)])], QUBIT)]
    # 2. turn the plane (with the readout pulse's phase) so that e - g points along +I: then one threshold on I decides
    turn = -np.degrees(np.angle(e - g))
    threshold = ((g + e) / 2 * np.exp(1j * np.radians(turn))).real
    # 3. prepare e, reset, measure. The reset's pulse is started by the conductor only when the window's bit is 1
    reset = dict(threshold=float(threshold), phase=float(turn), rounds=2, pi=gate("reset_pi", 0.08))
    d = measure([dict(ro=READOUT, reps=300, relax=5, shots=True, reset=reset, seq=[gate("prepare", 0.08), dict(type="reset")])], QUBIT)[0]
    excited = lambda z: float(np.mean(((z - g) * np.conj(e - g)).real / abs(e - g) ** 2 > 0.5))         # noqa: E731
    reads = (d["shots_reset_i"] + 1j * d["shots_reset_q"]) / np.exp(1j * np.radians(turn))
    out = dict(first=excited(reads[:, 0]), second=excited(reads[:, 1]), after=excited(d["si"] + 1j * d["sq"]))
    print("excited: %(first).2f at the first read, %(second).2f at the second, %(after).2f in the final measurement" % out)
    return out


if __name__ == "__main__":
    main()
