"""RB played by the tone players themselves (player_emu with random pulse-entry select): m gates
of 2 G cycles (32 DAC samples, 3.7 ns at 8.6 GS/s) back to back on each of N players, each with
its own seed, the gate drawn from a group of separately defined pulse entries (+X/2, +Y/2,
-X/2, -Y/2, optionally x 4 virtual Z), recovery computed from the seed with the entries' own
unitaries and loaded into two slots. Checks per player: no flag; one gate start every 2 cycles;
every gate is the entry the seed's walk names; the ideal qubit driven by the emulated pulse list
ends in |0>; the entries are drawn uniformly.

  python rb_emulate.py [m] [N] [group]      group: separate | separate16 | mismatch
    separate    four entries, each with its own gain and phase (small calibration differences)
    separate16  the same x 4 quarter-turn virtual Z (16 entries)
    mismatch    -X/2 deliberately 1 % stronger than +X/2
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
G90 = 8000
F = 0x12345678


def group_of(kind):
    if kind == 'mismatch':
        return R.gate_group(F, G90, gains=[G90, G90, round(G90 * 1.01), G90])
    gains = [G90, G90 + 3, G90 - 2, G90 + 1]                 # separately calibrated entries
    phases = [0, R.Q + 2 ** 20, 2 * R.Q - 3 * 2 ** 19, 3 * R.Q + 2 ** 18]
    return R.gate_group(F, G90, gains=gains, phases=phases, virtual_z=kind == 'separate16')


def one(m, seed, group):
    cfg = Cfg()
    rsel = len(group).bit_length() - 1
    tb, b0, gc = R.rb_tables(m, group, F)
    idx = R.walk(seed, m, rsel)
    u, frame = R.sequence_unitary(group, idx, G90)
    gain, ph, th, phi = R.recovery(u, frame, G90)
    # what a recovery computed as if the entries were phase copies of +X/2 would give
    nominal = R.gate_group(F, G90, virtual_z=len(group) == 16)
    un, fn = R.sequence_unitary(nominal, idx, G90)
    gn, pn, _, _ = R.recovery(un, fn, G90)
    t0 = time.time()
    res = Player(tb).run(cfg.cnotice + gc * (m + 1) + 4,
                         {0: Inp(cmds=[Cmd.seed(seed), Cmd.slot(0, gain), Cmd.slot(1, ph), Cmd.start(b0)])})
    wall = time.time() - t0
    evs = res.pulses
    C = cfg.cnotice
    ue = R.unitary_of_pulses(evs[:m], G90)
    rec_nom = R.rot(2 * math.pi * ((evs[m].frame + pn) % R.TURN) / R.TURN, (math.pi / 2) * gn / G90)
    return dict(
        flags=res.flags.any() or res.first is not None, n=len(evs),
        times=[e.t for e in evs] == [C + gc * k for k in range(m + 1)],
        entries=[e.pulse for e in evs[:m]] == idx,
        p0=abs(R.unitary_of_pulses(evs, G90)[0, 0]) ** 2,
        p0_before=abs(ue[0, 0]) ** 2,
        p0_nominal=abs((rec_nom @ ue)[0, 0]) ** 2,
        hist=np.bincount(idx, minlength=len(group)), wall=wall, shot_us=gc * (m + 1) / G_MHZ)


def main(m=100000, N=1, kind='separate'):
    group = group_of(kind)
    print('RB in the players: m %d gates x %d players, 2 G per gate, group %s (%d entries)'
          % (m, N, kind, len(group)))
    tot, worst, ok = 0.0, 1.0, True
    hist = np.zeros(len(group), int)
    nom = []
    for ch in range(N):
        r = one(m, 0xC0FFEE + 7919 * ch, group)
        tot += r['wall']
        worst = min(worst, r['p0'])
        hist += r['hist']
        nom.append(r['p0_nominal'])
        good = not r['flags'] and r['times'] and r['entries'] and r['n'] == m + 1 and r['p0'] > 1 - 1e-6
        ok &= good
        print('  player %2d: flags %s, starts every 2 cycles %s, entries = seed walk %s, P0 before recovery %.3f, '
              'after %.9f (recovery from phase-copy entries: %.4f), %.1f s'
              % (ch, r['flags'], r['times'], r['entries'], r['p0_before'], r['p0'], r['p0_nominal'], r['wall']))
    n = hist.sum()
    chi2 = float(((hist - n / len(hist)) ** 2 / (n / len(hist))).sum())
    print('  entry counts: %s, chi2 %.1f (%d dof)' % (hist.tolist(), chi2, len(hist) - 1))
    print('  shot (gates + recovery): %.1f us; emulator %.1f s for %d gates; all checks %s; worst P0 %.9f; '
          'mean P0 with a phase-copy recovery %.4f' % (r['shot_us'], tot, m * N, 'PASS' if ok else 'FAIL', worst,
                                                       float(np.mean(nom))))
    return ok


if __name__ == '__main__':
    a = sys.argv[1:]
    ok = main(int(float(a[0])) if a else 100000, int(a[1]) if len(a) > 1 else 1, a[2] if len(a) > 2 else 'separate')
    sys.exit(0 if ok else 1)
