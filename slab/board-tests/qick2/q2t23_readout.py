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
  f           with --ef-freq f is a cloud of its own: at some readout frequencies it lies near g, and a reset does not see it. Then all of the
              above comes from three clouds in the I-Q plane and the transitions between them from the first to the second readout.
  leftover    what a reset with this readout would leave (q2_levels.py: --rounds rounds of a pi pulse and a pi ef pulse after a 1, the best
              threshold of 0 .. 1.5 standard deviations towards e), with the pulse errors --pulse-error: to rank the points, not a
              measurement (q2t22_reset measures it).
Printed: a table of the points, best first.

Amplitudes: no limit unless --max-amp (both tones) or --max-amp-r (readout) sets one. Dry run: a simulated qubit whose separation grows with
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
    p.add_argument('--woffs-ns', type=float, nargs='+', default=None, help='window starts after the start of the readout pulse, ns')
    p.add_argument('--read-extra-ns', type=float, nargs='+', default=[100.0], help='readout pulse goes on this long after the window (negative: ends before it)')
    p.add_argument('--cycles', type=int, default=2, help='the points are taken this many times over, each time in another order')
    p.add_argument('--pulse-error', type=float, default=0.01, help='for the leftover: error of the pi and of the pi ef pulse')


def points(args):
    fs, am, wi, wo = args.freqs_r or [args.freq_r], args.amps_r or [args.amp_r], args.windows_ns or [args.window_ns], args.woffs_ns or [args.woff_ns]
    if args.max_amp_r is not None and max(am) > args.max_amp_r:
        raise Q.Abort('an amplitude of --amps-r is above the readout limit --max-amp-r %.3f' % args.max_amp_r)
    return [dict(freq=f, amp=a, window=w, woff=o, extra=x) for f, a, w, o, x in itertools.product(fs, am, wi, wo, args.read_extra_ns)]


def planted(args, pt, mid):
    """Dry run: separation and transitions per readout pulse at a point. mid: the point at which --fake-separation, -up, -down hold."""
    line = lambda f: 1 / np.sqrt(1 + ((f - mid['freq']) / 1.5) ** 2)                 # noqa: E731
    n = (pt['amp'] / mid['amp']) ** 2 * line(pt['freq']) ** 2
    read = lambda q: q['woff'] + q['window'] + q['extra']                            # noqa: E731
    k = n * read(pt) / read(mid)
    return args.fake_separation * np.sqrt(n * pt['window'] / mid['window']), args.fake_up * k, args.fake_down * k


def at_point(args, pt, mid):
    a = copy.copy(args)
    a.freq_r, a.amp_r, a.window_ns, a.woff_ns = pt['freq'], pt['amp'], pt['window'], pt['woff']
    a.read_us, a.read_early_ns = (pt['woff'] + pt['window'] + pt['extra']) / 1000, max(args.read_early_ns, 50 - pt['extra'])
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


def analyse3(args, st, z1, z2, row, pop, free):
    """The same with f as a cloud of its own (rows with ef pulses); ``free``: the populations at rest are fitted too."""
    R = LV.tail_matrices([LV.TAILS[RS.TAILS[k]] for k in ROWS], args.pulse_error)
    c = LV.three_clouds(z1, z2, row, R, pop, free)
    x = (c['mu'] - c['mu'][0]) * np.exp(-1j * np.angle(c['mu'][1] - c['mu'][0])) / c['s']          # g at 0, e on the real axis
    T, dT, pop = c['T'], c['dT'], c['pop']
    down = 1 / args.t1_us / (1 + pop[1] / pop[0])
    far = [abs(x[1]), abs(x[2])]
    out = dict(ok=far[0] >= 1.5 and c['weight'].min() > 5, sep=float(far[0]), sep_f=float(far[1]), overlap=0.5 * (1 - LV.erf(far[0] / 2 / np.sqrt(2))),
               mu=(0.0, float(x[1].real)), sd=(1.0, 1.0), mu_f=float(x[2].real), f_from_e=[float((x[2] - x[1]).real), float(x[2].imag)], pop=pop,
               T=T.tolist(), dT=dT.tolist(), why='the clouds are not resolved', e=(pop[1], 0.0), f=(pop[2], 0.0))
    more = np.hypot(0.1 * out['overlap'], 0.005)   # changes inside a window lie between the clouds: up to 0.005 goes to the wrong one
    out.update(up=float(T[0, 1] + T[0, 2] - down * pop[1] / pop[0] * st['rspace_us']), dup=float(np.sqrt(dT[0, 1] ** 2 + dT[0, 2] ** 2 + more ** 2)),
               down=float(T[1, 0] - down * st['rspace_us']), ddown=float(np.hypot(dT[1, 0], more)))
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


def levels(args, st, mu, sd, mu_f=None):
    return LV.Rounds(mu, sd, args.t1_us, args.tf_us or args.t1_us / 2, st['dead'], st['win'], st['tail'], st['ring'], st['after'], mu_f)


def leftover(args, st, r):
    """1 - (weight of g) after --rounds rounds with this readout, at the best threshold (standard deviations towards e)."""
    m = levels(args, st, r['mu'], r['sd'], r.get('mu_f'))
    p = dict(e=r['e'][0], f=r['f'][0], misread=0.0, g_to_e=max(r['up'], 0.0), e_to_g=max(r['down'], 0.0), pi_error=0.0, pi_error_reset=args.pulse_error, ef_error=args.pulse_error)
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
                t = RS.Test(board, a, quiet, long_read=True)
                if abs(a.window_ns - pts[i]['window']) > 10 or abs(a.woff_ns - pts[i]['woff']) > 10:
                    raise Q.Abort('window %.0f ns, start %.0f ns do not fit the readout tone: at most %.0f, %.0f here' % (
                        pts[i]['window'], pts[i]['woff'], a.window_ns, a.woff_ns))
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
        r = dict(pt, point=i, shots=z.shape[1] // len(rows))
        if not args.ef_freq:
            r.update(analyse(args, geo[i], z[0], z[1], z[2].real.astype(int)))
        out.append(r)
    if args.ef_freq:                              # three clouds; the populations at rest from the points that resolve all of them from g
        raw = lambda i: (lambda z: (z[0], z[1], z[2].real.astype(int)))(np.concatenate(got[i], axis=1))                  # noqa: E731
        first = [(r, analyse3(args, geo[r['point']], *raw(r['point']), np.array([0.7, 0.2, 0.1]), True)) for r in out]
        rank = sorted((a for _, a in first if a['ok']), key=lambda a: -min(a['sep'], a['sep_f']))
        if rank:
            use = [a for a in rank if min(a['sep'], a['sep_f']) > 3] or rank[:1]
            pop = np.mean([a['pop'] for a in use], axis=0)
            shared = dict(g=float(pop[0]), e=float(pop[1]), f=float(pop[2]), points=len(use))
            print('  RESULT at rest: g %.4f, e %.4f, f %.4f (from %d points that resolve them)' % (*pop, len(use)))
            res.measure('populations at rest', shared)
            for r, _ in first:
                r.update(analyse3(args, geo[r['point']], *raw(r['point']), pop, False))
        else:
            for r, a in first:
                r.update(a)
    good = [r for r in out if r['ok']]
    if good and not args.ef_freq:                 # the populations at rest and the pi error do not depend on the readout
        shared = {}
        for k in SHARED:
            v, d = np.array([r[k] for r in good]).T
            w = 1 / np.maximum(d, 1e-3) ** 2
            shared[k] = float((v * w).sum() / w.sum())
        print('  RESULT from all points: at rest e %.4f; error of the pi pulse %.4f' % (shared['e'], shared['pi_error']))
        res.measure('from all points', shared)
    for r in good:
        if not args.ef_freq:
            refit(args, geo[r['point']], r, shared)
        r['left'], r['thr'] = leftover(args, geo[r['point']], r)
    for r in out:
        r.pop('data', None)
        r['pop'] = [float(x) for x in r['pop']] if 'pop' in r else None
    out.sort(key=lambda r: (not r['ok'], r.get('left', 1)))
    good = [r for r in out if r['ok']]
    print('  freq MHz    amp   window ns  start  extra | g-e, g-f (sigma) | lost from g per readout  e to g per readout | f from e (I, Q) | reset would leave (threshold)')
    for r in out:
        head = '  %9.3f  %.4f  %6.0f   %5.0f  %+5.0f ' % (r['freq'], r['amp'], r['window'], r['woff'], r['extra'])
        if not r['ok']:
            print(head + '| %.2f sigma: %s' % (r.get('sep', 0), r['why']))
            continue
        print(head + '| %5.2f  %-5s     | %+.4f+-%.4f         %+.4f+-%.4f     | %-15s | %.4f (%+.2f)' % (
            r['sep'], '%.2f' % r['sep_f'] if 'sep_f' in r else '-', r['up'], r['dup'], r['down'], r['ddown'], '%+.2f, %+.2f' % tuple(r['f_from_e']) if 'f_from_e' in r else '-', r['left'], r['thr']))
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
        if args.ef_freq:
            far = [np.hypot(r['f_from_e'][0] - args.fake_f_shift[0], r['f_from_e'][1] - args.fake_f_shift[1]) for r in good if r['sep'] > 3]
            res.check('planted: the f cloud lies where it was put', max(far) < 0.5, [round(float(x), 2) for x in far], 'within 0.5 sigma')
        far = [(r['sep'] / planted(args, r, mid)[0] - 1) for r in good if planted(args, r, mid)[0] > 2]
        res.check('planted: the separation comes back at every point', max(map(abs, far)) < 0.15, [round(float(x), 3) for x in far], 'within 0.15')
        for k, j in (('up', 1), ('down', 2)) if max(map(abs, args.fake_f_shift)) < 1 else ():      # f near g hides transitions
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

    def say(self, *a):
        pass

    def check(self, name, ok, *a, **k):
        return bool(ok) if ok and not name.startswith('emulator') else self.res.check(name, ok, *a, **k)


if __name__ == '__main__':
    sys.exit(Q.main('q2t23_readout', __doc__, add_args, body))
