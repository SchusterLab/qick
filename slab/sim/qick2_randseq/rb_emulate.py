"""RB played by the tone players themselves (player_emu with the PRNG source): m gates of
2 G cycles (32 DAC samples, 3.7 ns at 8.6 GS/s) back to back on each of N players, each with
its own seed, recovery computed from the seed beforehand and loaded into two slots. Checks
per player: no flag; one gate start every 2 cycles; every gate's axis equals the seed's walk;
the ideal qubit driven by the emulated pulse list ends in |0>; the axes are uniform.

  python rb_emulate.py [m] [N] [rinc]
"""
import math
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', 'qick_lib'))
from qick.qick2.player_emu import Player, Inp, Cmd, Cfg  # noqa: E402
from qick.qick2 import randseq as R  # noqa: E402

G_MHZ = 537.6


def one(m, seed, rinc, g90=8000, f=0x12345678):
    cfg = Cfg()
    tb, b0, gc = R.rb_tables(m, f, g90, rph=2, rinc=rinc)
    axes, frame = R.walk(seed, m, 2, rinc)
    gain, ph, th, phi = R.recovery(R.walk_unitary(axes), frame, g90)
    t0 = time.time()
    res = Player(tb).run(cfg.cnotice + gc * (m + 1) + 4,
                         {0: Inp(cmds=[Cmd.seed(seed), Cmd.slot(0, gain), Cmd.slot(1, ph), Cmd.start(b0)])})
    wall = time.time() - t0
    evs = res.pulses
    C = cfg.cnotice
    out = dict(
        flags=res.flags.any() or res.first is not None,
        n=len(evs),
        times=[e.t for e in evs] == [C + gc * k for k in range(m + 1)],
        axes=[(e.frame + e.ph0) % R.TURN for e in evs[:m]] == axes,
        p0=abs(R.unitary_of_pulses(evs, g90)[0, 0]) ** 2,
        p0_before=abs(R.walk_unitary(axes)[0, 0]) ** 2,
        hist=np.bincount([a >> 30 for a in axes], minlength=4),
        wall=wall, shot_us=gc * (m + 1) / G_MHZ)
    return out


def main(m=100000, N=1, rinc=2):
    print('RB in the players: m %d gates x %d players, 2 G per gate, rinc %d' % (m, N, rinc))
    tot, worst, ok = 0.0, 1.0, True
    hist = np.zeros(4, int)
    for ch in range(N):
        r = one(m, 0xC0FFEE + 7919 * ch, rinc)
        tot += r['wall']
        worst = min(worst, r['p0'])
        hist += r['hist']
        good = not r['flags'] and r['times'] and r['axes'] and r['n'] == m + 1 and r['p0'] > 1 - 1e-6
        ok &= good
        print('  player %2d: flags %s, starts every 2 cycles %s, axes = seed walk %s, P0 before recovery %.3f, '
              'after %.9f, %.1f s' % (ch, r['flags'], r['times'], r['axes'], r['p0_before'], r['p0'], r['wall']))
    n = hist.sum()
    chi2 = float(((hist - n / 4) ** 2 / (n / 4)).sum())
    print('  axis counts (0, 90, 180, 270 deg): %s, chi2 %.1f (3 dof)' % (hist.tolist(), chi2))
    print('  shot (gates + recovery): %.1f us; emulator %.1f s for %d gates; all checks %s; worst P0 %.9f'
          % (r['shot_us'], tot, m * N, 'PASS' if ok else 'FAIL', worst))
    return ok


if __name__ == '__main__':
    a = sys.argv[1:]
    ok = main(int(float(a[0])) if a else 100000, int(a[1]) if len(a) > 1 else 1, int(a[2]) if len(a) > 2 else 2)
    sys.exit(0 if ok else 1)
