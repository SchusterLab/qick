"""Does RB on the player's random walk (uniform over the four X/2 axes, optional random virtual
Z) measure the gate error? Ideal recovery from the seed (what the hardware would load), noisy
gates (over-rotation eps, or depolarizing p), P(0) averaged over seeds, fit A p^m + 1/2, compared
with 1 - F_avg of the gate error (Clifford-twirl prediction r = (1 - p) / 2)."""
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', 'qick_lib'))
from qick.qick2 import randseq as R  # noqa: E402


def p0(seed, m, eps, rinc):
    axes, frame = R.walk(seed, m, 2, rinc)
    g, ph, th, phi = R.recovery(R.walk_unitary(axes), frame, 8000)
    u = R.walk_unitary(axes, math.pi / 2 * (1 + eps))
    u = R.rot(2 * math.pi * ((frame + ph) % R.TURN) / R.TURN, th) @ u
    return abs(u[0, 0]) ** 2


def main(eps=0.01, rinc=2, K=40, ms=(1, 10, 30, 100, 300, 1000, 3000)):
    ys = [np.mean([p0(1000 * m + k + 1, m, eps, rinc) for k in range(K)]) for m in ms]
    ms_a, y = np.array(ms, float), np.array(ys) - 0.5
    good = y > 0.02
    slope, icpt = np.polyfit(ms_a[good], np.log(y[good]), 1)
    p = math.exp(slope)
    delta = math.pi / 2 * eps
    r_pred = 2 / 3 * math.sin(delta / 2) ** 2
    print('eps %.3f rinc %d K %d' % (eps, rinc, K))
    for m, v in zip(ms, ys):
        print('  m %5d  P0 %.4f' % (m, v))
    print('  fit p %.7f  r = (1-p)/2 = %.3e   predicted 1-F_avg = %.3e  (ratio %.2f)'
          % (p, (1 - p) / 2, r_pred, (1 - p) / 2 / r_pred))


if __name__ == '__main__':
    main(rinc=0)
    main(rinc=2)
