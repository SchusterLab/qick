#!/usr/bin/env python3
"""Q2T23 which readout to use: separation of the states against the transitions that the readout drives, over readout frequency,
amplitude and window length.

For images with [player] bits (the shots run like q2t22_reset's, sw/s3_rounds.c). Points: every combination of --freqs-r, --amps-r
and --windows-ns (MHz, amplitude, ns; default: the single values of --freq-r, --amp-r, --window-ns). The readout pulse is --read-extra-ns
longer than the window's start + length. The points are taken in random order, --cycles times over, so that a slow drift does not look
like a dependence.

Every shot has two readouts, --ringdown-ns and a decision's time apart, without a decision between them. Rows: at rest; after a pi pulse;
with --ef-freq also after pi ef and pi (what was f reads as g) and after pi and pi ef (f). At each point, from all its shots:
  separation  I and Q are projected on the line between the clouds of e and g; two Gaussians; overlap error at the best threshold.
  driven      the likelihood of every pattern of the two bits (q2_levels.py: T1 --t1-us, heating to the populations at rest, changes inside a
              window) gives the populations at rest and the error of the pi pulse (common to all points) and the transitions g to e and e to g per readout
              pulse, on top of T1 and heating. A g read as e without a change of state counts as g to e.
  f           where the f cloud lies, in standard deviations from the g and the e cloud.
  leftover    what a reset with this readout would leave (q2_levels.py: --rounds rounds of a pi pulse and a pi ef pulse after a 1, the best
              threshold of 0 .. 1.5 standard deviations towards e), with the pulse errors --pulse-error: to rank the points, not a
              measurement (q2t22_reset measures it).
Printed: a table of the points, best first.

Amplitudes: --max-amp for both tones, --max-amp-r (0.22) for the readout. Dry run: a simulated qubit whose separation grows with
amplitude x sqrt(window) and has a line in frequency, and whose readout drives transitions as amplitude^2 x length. Separation and
driven transitions must come back at every point.
"""
import copy
import itertools
import sys
import time

import numpy as np

import q2_fit as F
import q2_harness as Q
import q2_levels as LV
import q2_shots as S1
import q2t22_reset as RS

ROWS = (0, 1, 2, 4)                           # prep: at rest, ge, ef ge, ge ef
SHARED = ('e', 'f', 'pi_error')               # the same at every point


def add_args(p):
    RS.add_args(p)
    p.set_defaults(rounds=4, shots=600, ringdown_ns=400.0, period_us=1500.0)
    p.add_argument('--freqs-r', type=float, nargs='+', default=None, help='readout frequencies, MHz')
    p.add_argument('--amps-r', type=float, nargs='+', default=None, help='readout amplitudes')
    p.add_argument('--windows-ns', type=float, nargs='+', default=None, help='window lengths, ns')
    p.add_argument('--read-extra-ns', type=float, default=100.0, help='readout pulse goes on this long after the window')
    p.add_argument('--cycles', type=int, default=2, help='the points are taken this many times over, each time in another order')
    p.add_argument('--pulse-error', type=float, default=0.01, help='for the leftover: error of the pi and of the pi ef pulse')


def points(args):
    fs, am, wi = (args.freqs_r or [args.freq_r], args.amps_r or [args.amp_r], args.windows_ns or [args.window_ns])
    if max(am) > args.max_amp_r:
        raise Q.Abort('an amplitude of --amps-r is above the readout limit --max-amp-r %.3f' % args.max_amp_r)
    return [dict(freq=f, amp=a, window=w) for f, a, w in itertools.product(fs, am, wi)]


def planted(args, pt, mid):
    """Dry run: separation and transitions per readout pulse at a point. mid: the point at which --fake-separation, -up, -down hold."""
    line = lambda f: 1 / np.sqrt(1 + ((f - mid['freq']) / 1.5) ** 2)                 # noqa: E731
    n = (pt['amp'] / mid['amp']) ** 2 * line(pt['freq']) ** 2
    read = lambda q: args.woff_ns + q['window'] + args.read_extra_ns                 # noqa: E731
    k = n * read(pt) / read(mid)
    return args.fake_separation * np.sqrt(n * pt['window'] / mid['window']), args.fake_up * k, args.fake_down * k


def at_point(args, pt, mid):
    a = copy.copy(args)
    a.freq_r, a.amp_r, a.window_ns = pt['freq'], pt['amp'], pt['window']
    a.read_us = (args.woff_ns + pt['window'] + args.read_extra_ns) / 1000
    a.rounds = 1
    if mid:
        a.fake_separation, a.fake_up, a.fake_down = planted(args, pt, mid)
    return a


def analyse(args, st, z1, z2, row):
    """One point: z1, z2 (first and second readout, I + jQ), row (index into ROWS) of every shot."""
    c = np.exp(-1j * np.angle(z1[row == 1].mean() - z1[row == 0].mean()))
    x1, x2, y1 = (z1 * c).real, (z2 * c).real, (z1 * c).imag
    h = F.gauss2_hist(x1[row == 0], x1[row == 1])
    if not h['ok']:
        return dict(ok=False, why=h['summary'])
    p = {k: v[0] for k, v in h['params'].items()}
    mu, sd = (p['mu_g'], p['mu_e']), (p['sigma_g'], p['sigma_e'])
    out = dict(ok=mu[1] > mu[0], sep=(mu[1] - mu[0]) / np.mean(sd), overlap=p['overlap_error'], w_rest=p['w_e_given_g'], w_pi=1 - p['w_g_given_e'],
               mu=mu, sd=sd, why='the clouds are not resolved')
    if out['sep'] < 1.5:
        out['ok'] = False
        return out
    if (row == 3).any():
        s = np.mean(sd)
        out['f_from_e'] = [float(x1[row == 3].mean() - x1[row == 1].mean()) / s, float(y1[row == 3].mean() - y1[row == 1].mean()) / s]
    # every pattern of the two bits, for every row: populations at rest, transitions per readout pulse up and down, pulse errors
    thr = sum(mu) / 2
    data = []
    for i, k in enumerate(ROWS[:int(row.max()) + 1]):
        code = 2 * (x1[row == i] >= thr) + (x2[row == i] >= thr)
        data.append((dict(tail=LV.TAILS[RS.TAILS[k]], policy=None, rounds=1), thr, np.bincount(code.astype(int), minlength=4)))
    out['data'] = data
    refit(args, st, out)
    return out


def refit(args, st, out, shared=None):
    """The likelihood fit of one point; ``shared``: values of SHARED, held."""
    m, data = levels(args, st, out['mu'], out['sd']), out['data']
    ef = len(data) == 4
    start = dict(e=max(out['w_rest'] * (0.7 if ef else 1), 0.02), f=0.3 * out['w_rest'] if ef else 1e-4, misread=0.0, g_to_e=0.005, e_to_g=0.005,
                 pi_error=0.01, pi_error_reset=0.0, ef_error=0.0) if shared is None else dict(
        misread=0.0, g_to_e=0.005, e_to_g=0.005, pi_error_reset=0.0, ef_error=0.0, **shared)
    fit, chi2, dof = m.fit(data, start, fixed=('misread', 'pi_error_reset', 'ef_error') + (SHARED if shared else () if ef else ('f',)))
    more = 0.1 * out['overlap']                   # centres and widths are held: where the clouds overlap, their errors count too
    out.update(up=fit['g_to_e'][0], dup=float(np.hypot(fit['g_to_e'][1], more)), down=fit['e_to_g'][0], ddown=float(np.hypot(fit['e_to_g'][1], more)), chi2=chi2, dof=dof,
               e=fit['e'], f=fit['f'], pi_error=fit['pi_error'])


def levels(args, st, mu, sd):
    return LV.Rounds(mu, sd, args.t1_us, args.tf_us or args.t1_us / 2, st['dead'], st['win'], st['tail'], st['ring'], st['after'])


def leftover(args, st, r):
    """1 - (weight of g) after --rounds rounds with this readout, at the best threshold (standard deviations towards e)."""
    m = levels(args, st, r['mu'], r['sd'])
    p = dict(e=r['e'][0], f=r['f'][0], misread=0.0, g_to_e=r['up'], e_to_g=r['down'], pi_error=0.0, pi_error_reset=args.pulse_error, ef_error=args.pulse_error)
    X, v = m.pulses(('ge', 'ef') if args.ef_freq else ('ge',), p, True), []
    for x in np.arange(0, 1.51, 0.25):
        H, L, _, wait = m.kernels(p, sum(r['mu']) / 2 + x * np.mean(r['sd']))
        q = m.rest(p)
        for _ in range(args.rounds):
            q = wait @ (L @ q + X @ (H @ q))
        v.append((float(1 - q[0]), float(x)))
    return min(v)


def body(board, args, res):
    if not board.desc.get('bits'):
        raise Q.Skip('this image has no readout bits to the players ([player] bits)')
    if args.freq_r is None and not args.freqs_r and board.fake:
        args.freq_r = 5500.0
    if args.freq_q is None and board.fake:
        args.freq_q = 1500.0
    if (args.freq_r is None and not args.freqs_r) or args.freq_q is None:
        raise Q.Abort('--freq-q and --freq-r (or --freqs-r) are required on a board (MHz)')
    pts = points(args)
    mid = pts[len(pts) // 2] if board.fake else None
    preps = ROWS if args.ef_freq else ROWS[:2]
    rows = [dict(prep=p, on=0, rounds=1) for p in preps]
    rng, got, geo = np.random.default_rng(args.seed), [[] for _ in pts], [None] * len(pts)
    passes = min(300, -(-args.shots // args.cycles))
    print('  %d points, %d rows, %d x %d shots per row and point' % (len(pts), len(rows), args.cycles, passes))
    t0, stop, nrun, bad = time.time(), False, 0, []
    try:
        for c in range(args.cycles):
            for i in rng.permutation(len(pts)):
                if time.time() - t0 > 60 * args.max_min:
                    stop = True
                    break
                a = at_point(args, pts[i], mid)
                a.seed = args.seed + 1000 * c + int(i)
                S1.readout_limit(board, a)
                quiet = Quiet(res)
                t = RS.Test(board, a, quiet)
                if abs(a.window_ns - pts[i]['window']) > 10 or abs(a.woff_ns - args.woff_ns) > 10:
                    raise Q.Abort('window %.0f ns, start %.0f ns do not fit the readout tone: at most %.0f, %.0f here' % (
                        pts[i]['window'], args.woff_ns, a.window_ns, a.woff_ns))
                if board.fake and not nrun:                                          # one point through the emulator
                    t.emulate(rows, [dict(I=0, Q=0, bit=0)] * (2 * len(rows)))
                left = passes
                while left > 0:
                    n = min(left, 160)
                    left -= n
                    y = t.play(rows, n, 'point %d, cycle %d' % (i, c))
                    if y is None:
                        continue
                    a1, a2 = y['round'] == 0, y['round'] == 1
                    got[i].append(np.stack([y['z'][a1], y['z'][a2], y['row'][a1]]))
                nrun += t.run.nrun
                bad += t.run.bad
                us = 1000 * t.st.g
                read = t.st.nr // 16
                geo[i] = dict(rspace_us=t.rspace / us, dead=t.st.woff / us, win=t.st.nsamp / 4 / us, tail=max(read - t.wend, 0) / us,
                              ring=(t.decide - max(read, t.wend)) / us, after=(t.rspace - t.decide) / us)
            if stop:
                res.note('stopped in cycle %d of %d: --max-min %.1f' % (c + 1, args.cycles, args.max_min))
                break
    finally:
        board.q2.bits_config()
    res.check('every run without a late, stale, underrun or lost flag, every pulse counted, every window at its time', nrun > 0 and not bad,
              '%d of %d runs bad' % (len(bad), nrun), 0)
    out = []
    for i, pt in enumerate(pts):
        if not got[i]:
            continue
        z = np.concatenate(got[i], axis=1)
        for k, v in (('z1', z[0]), ('z2', z[1]), ('row', z[2].real.astype(int))):
            res.store('point%d_%s' % (i, k), v if k == 'row' else np.stack([v.real, v.imag]))
        r = dict(pt, point=i, shots=z.shape[1] // len(rows), **analyse(args, geo[i], z[0], z[1], z[2].real.astype(int)))
        out.append(r)
    good = [r for r in out if r['ok']]
    if good:                                      # the populations at rest and the pi error do not depend on the readout
        shared = {}
        for k in SHARED:
            v, d = np.array([r[k] for r in good]).T
            w = 1 / np.maximum(d, 1e-3) ** 2
            shared[k] = float((v * w).sum() / w.sum())
        print('  RESULT from all points: at rest e %.4f, f %.4f; error of the pi pulse %.4f' % tuple(shared[k] for k in SHARED))
        res.measure('from all points', shared)
    for r in good:
        refit(args, geo[r['point']], r, shared)
        r['left'], r['thr'] = leftover(args, geo[r['point']], r)
    for r in out:
        r.pop('data', None)
    out.sort(key=lambda r: (not r['ok'], r.get('left', 1)))
    good = [r for r in out if r['ok']]
    print('  freq MHz    amp   window ns | separation  overlap | g to e per readout  e to g per readout | chi2/dof | f from e (I, Q) | reset would leave (threshold)')
    for r in out:
        head = '  %9.3f  %.4f  %6.0f   ' % (r['freq'], r['amp'], r['window'])
        if not r['ok']:
            print(head + '| %.2f sigma: %s' % (r.get('sep', 0), r['why']))
            continue
        print(head + '| %.2f sigma  %.4f  | %.4f+-%.4f      %.4f+-%.4f      | %8.1f | %-15s | %.4f (%+.2f)' % (
            r['sep'], r['overlap'], r['up'], r['dup'], r['down'], r['ddown'], r['chi2'] / max(r['dof'], 1), '%+.2f, %+.2f' % tuple(r['f_from_e']) if 'f_from_e' in r else '-', r['left'], r['thr']))
    res.measure('points, best first', F.jsonable(out) if out else [])
    if not res.check('at least one point resolves the states', bool(good), len(good), '>= 1'):
        return
    b = good[0]
    print('  RESULT best: %.3f MHz, amplitude %.4f, window %.0f ns: a reset would leave %.4f' % (b['freq'], b['amp'], b['window'], b['left']))
    res.measure('best point', dict(freq_r=b['freq'], amp_r=b['amp'], window_ns=b['window'], leftover=b['left']))
    if board.fake:
        for k, v in (('e', args.fake_thermal), ('f', args.fake_shelf if args.ef_freq else None)):
            if v is not None:
                res.check('planted: population of %s at rest comes back' % k, abs(shared[k] - v) < 0.02 or not args.ef_freq, round(shared[k], 4), v)
        far = [(r['sep'] / planted(args, r, mid)[0] - 1) for r in good if planted(args, r, mid)[0] > 2]
        res.check('planted: the separation comes back at every point', max(map(abs, far)) < 0.15, [round(float(x), 3) for x in far], 'within 0.15')
        for k, j in (('up', 1), ('down', 2)):
            far = [(r[k] - planted(args, r, mid)[j]) / np.hypot(r['d' + k], 0.002) for r in good if r['sep'] > 2.5]
            res.check('planted: transitions %s come back at every point' % ('g to e' if k == 'up' else 'e to g'), max(map(abs, far)) < 4.5,
                      [round(float(x), 1) for x in far], 'within 4.5 errors')

    def draw(ax):
        for amp in sorted({r['amp'] for r in good}):
            for w in sorted({r['window'] for r in good}):
                s = sorted((r['freq'], r['left']) for r in good if r['amp'] == amp and r['window'] == w)
                ax.plot(*zip(*s), 'o-', label='%.3f, %.0f ns' % (amp, w))
        ax.set_xlabel('readout frequency (MHz)')
        ax.set_ylabel('a reset would leave')
        ax.legend(fontsize=5)
    res.plot(draw)


class Quiet:
    """A point's own setup lines are not repeated in the result; a failed check is."""

    def __init__(self, res):
        self.res = res

    def measure(self, *a, **k):
        pass

    def note(self, *a, **k):
        pass

    def check(self, name, ok, *a, **k):
        return bool(ok) if ok and not name.startswith('emulator') else self.res.check(name, ok, *a, **k)


if __name__ == '__main__':
    sys.exit(Q.main('q2t23_readout', __doc__, add_args, body))
