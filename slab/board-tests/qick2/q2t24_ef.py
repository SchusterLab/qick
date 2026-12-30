#!/usr/bin/env python3
"""Q2T24 frequency and amplitude of the e-f pi pulse, or with --fh-freq of the f-h pi pulse.

For images with [player] bits (single shots run like q2t22_reset's, sw/s3_rounds.c). A row: pi ge, N times the ef pulse (Gaussian,
--sigma-ns) with one amplitude and one frequency, pi ge, readout. The last pulse takes what is left in e to g, so the readout's e cloud
holds what the ef pulses moved to f (f is taken to lie in the e cloud). Rows: N = 1 over a wide range of amplitudes; N = --many over a
narrow one, and over frequencies within --span-mhz: N pulses in a row show an error of one about N times larger.
All rows are fitted together: weight of the e cloud = offset + contrast x P(f), P(f) from the two-level equation for the pulses as played.
Results: pi amplitude and frequency with errors, and the error of one pulse with the values given on the command line.
q2t22_reset and q2t23_readout take them as --ef-amp and --ef-freq.

--fh-freq F [--fh-amp A]: the same for f-h, with the ef pulse of --ef-freq and --ef-amp: pi ge, pi ef, N times fh, pi ef, pi ge.

--hi-freq F [--hi-amp A]: the same one level higher (h to i), with the pulses of --ef-freq and --fh-freq before and after. This line moves with
the charge on the island and has two values at any time (even and odd): the fit takes two lines, --hi-freq +- a split that it finds too.

Start from --ef-freq (within about --span-mhz) and --ef-amp (default --pi-amp / sqrt 2, within 30 %). The frequency comes out sharp (below
0.1 MHz) when the start amplitude is within 10 %: else run it again with the result; the test says so. Dry run: a simulated e-f line at
--fake-ef-df MHz and --fake-ef-scale x the start amplitude; both must come back.
"""
import sys
import time

import numpy as np

import q2_harness as Q
import q2_levels as LV
import q2_qubit as QQ
import q2_shots as S1
import q2t22_reset as RS


def add_args(p):
    RS.add_args(p)
    p.set_defaults(shots=600, period_us=1500.0)
    p.add_argument('--many', type=int, default=5, help='pulses in a row, odd')
    p.add_argument('--span-mhz', type=float, default=1.5, help='frequencies within this of --ef-freq')
    p.add_argument('--fake-ef-df', type=float, default=0.3)
    p.add_argument('--fake-ef-scale', type=float, default=1.08)
    p.add_argument('--fake-split', type=float, default=1.5, help='with --hi-freq: planted half distance of the two lines, MHz')


def rows_of(args, f, a):
    r = [(1, a * x, f) for x in np.linspace(0.4, 1.6, 9)] + [(args.many, a * x, f) for x in np.linspace(0.8, 1.2, 9)]
    return r + [(args.many, a, f + x) for x in np.linspace(-args.span_mhz, args.span_mhz, 9)]


def p_flip(env, slot, n, amp, df, amp_pi):
    """P(e to f) after n pulses, one every ``slot`` samples: env (0 .. 1 per sample), df: drive minus line in cycles per sample;
    amp_pi: the amplitude that is a pi pulse on the line."""
    step = 16
    e = env[:len(env) // step * step].reshape(-1, step).mean(axis=1)
    w = np.pi * amp / amp_pi * e / e.sum()                      # rotation per step
    d = 2 * np.pi * df * step
    tot = np.sqrt(w ** 2 + d ** 2)
    c, s = np.cos(tot / 2), np.where(tot > 0, np.sin(tot / 2) / np.where(tot > 0, tot, 1), 0.5)
    U = np.eye(2, dtype=complex)
    for ci, si, wi in zip(c, s, w):
        U = np.array([[ci - 1j * d * si, -1j * wi * si], [-1j * wi * si, ci + 1j * d * si]]) @ U
    gap = 2 * np.pi * df * (slot - len(e) * step)
    U = np.diag([np.exp(-0.5j * gap), np.exp(0.5j * gap)]) @ U
    return float(abs(np.linalg.matrix_power(U, n)[1, 0]) ** 2)


class Test(RS.Test):
    """q2t22's shots with one preparation block per row."""

    def rows24(self, todo):
        known = [x for x in (self.ef, self.fh, self.hi) if x][:-1]
        pre = tuple(range(1 + len(known)))                                      # table entries of the pulses before; after: the same, backwards
        from qick.qick2.player_emu import Stop, Tables
        st, board, a = self.st, self.board, self.args
        env = QQ.drag_env(a.sigma_ns, st.fs, 0.0)
        n, slot = len(env) // 16, len(env) // 16 + 2
        tb = Tables(board.q2.player_cfg(st.t_drv['index']))
        tb.pulse(freq=st.fw_q, gain=board.gain_word(st.pi_amp), env=0, dur=len(env))
        for x in known:
            tb.pulse(freq=x[0], gain=board.gain_word(x[1]), env=0, dur=len(env))
        total = (max(k for k, _, _ in todo) + 2 * len(pre)) * slot
        tb.first, tb.prep, idx = {}, {}, {}
        for i, (k, amp, f) in enumerate(todo):
            if (amp, f) not in idx:
                idx[amp, f] = tb.pulse(freq=board.q2.freq_word(f), gain=board.gain_word(amp), env=0, dur=len(env))
            t0 = total - (k + 2 * len(pre)) * slot                              # all rows end at the same time
            ev = [(x, t0 + j * slot) for j, x in enumerate(pre + (idx[amp, f],) * k + pre[::-1])]
            tb.prep[i + 1] = tb.block(ev, length=total + 2, next=Stop())
        self.tpre = RS.even(total + 2 + st.gap)
        self.drv = self.plain = tb
        self.run.tables[0] = (st.t_drv['index'], tb, (), None)
        self.env, self.slot = np.abs(env) / np.abs(env).max(), 16 * slot
        if self.fake:
            self.fake = Fake(self, todo)
        return [dict(prep=i + 1, on=0, rounds=0) for i in range(len(todo))]


def target(t):
    """The pulse under test: (name, frequency in MHz, amplitude) given on the command line."""
    a = t.args
    return ('hi', a.hi_freq, t.hi[1]) if t.hi else ('fh', a.fh_freq, t.fh[1]) if t.fh else ('ef', a.ef_freq, t.ef[1])


class Fake:
    def __init__(self, t, todo):
        a, self.a = t.args, t.args
        self.rng = np.random.default_rng(a.seed + 9)
        f0, a0 = target(t)[1:]
        self.p = [np.mean([p_flip(t.env, t.slot, k, amp, (f - f0 - a.fake_ef_df - x) / (1000 * t.st.fs), a0 * a.fake_ef_scale)
                           for x in ((-a.fake_split, a.fake_split) if t.hi else (0,))]) for k, amp, f in todo]
        self.pre = tuple((i, i + 1) for i in range(1 + bool(t.fh) + bool(t.hi)))

    def shot(self, r, bit_of):
        a, p, pre = self.a, self.p[r['prep'] - 1], self.pre
        s = int(np.searchsorted(np.cumsum([1 - a.fake_thermal - a.fake_shelf - a.fake_h, a.fake_thermal, a.fake_shelf]), self.rng.random()))
        swap = lambda s, x: x[1] if s == x[0] else x[0] if s == x[1] else s                      # noqa: E731
        for x in pre:
            s = swap(s, x)
        if self.rng.random() < p:                                               # the N pulses under test, as one flip
            s = swap(s, (len(pre), len(pre) + 1))
        for x in pre[::-1]:
            s = swap(s, x)
        up = s > 0
        z = complex(S1.fake_blobs(self.rng, float(up), a.fake_separation))
        return int(up), [z], {RS.FINAL: bit_of(z)}


def body(board, args, res):
    if not board.desc.get('bits'):
        raise Q.Skip('this image has no readout bits to the players ([player] bits)')
    if args.ef_freq is None:
        raise Q.Abort('--ef-freq is required (MHz)')
    if args.hi_freq and not args.fh_freq or args.fh_freq and not args.ef_freq:
        raise Q.Abort('--hi-freq needs --fh-freq')
    if args.many < 3 or args.many % 2 == 0:
        raise Q.Abort('--many: odd, at least 3')
    S1.readout_limit(board, args)
    try:
        t = Test(board, args, res, long_read=True)
        gauss = RS.calibrate(t)
        nm, args.f0, a0 = target(t)
        todo = rows_of(args, args.f0, a0)
        rows = t.rows24(todo)
        passes = min(1000, t.st.ro.get('results', 1024) - 24) // len(rows)
        nrun = -(-args.shots // passes)
        secs = nrun * passes * len(rows) * (t.tpre + t.relax) / (t.st.g * 1e9)
        print('  %d rows, %d runs of %d passes, about %.0f s of play' % (len(rows), nrun, passes, secs))
        if board.fake:
            t.emulated = False
            t.emulate(rows, [dict(I=0, Q=0, bit=0)] * len(rows))
        rng, x = np.random.default_rng(args.seed), [[] for _ in rows]
        for k in range(nrun):
            if t.run.out_of_time():
                res.note('stopped after %d of %d runs: --max-min %.1f' % (k, nrun, args.max_min))
                break
            o = rng.permutation(len(rows))
            y = t.play([rows[i] for i in o], passes, 'run %d of %d' % (k + 1, nrun))
            for p, i in enumerate(o) if y is not None else ():
                x[i].append(y['z'].real[y['row'] == p])
            if k % 10 == 0 or k == nrun - 1:
                print('  run %d of %d, %.0f s' % (k + 1, nrun, time.time() - t.run.t0))
        t.run.finish()
        if not x[0]:
            res.note('no run without a fault: nothing to analyse')
            return
        fit(t, res, args, todo, [LV.excited_weight(np.concatenate(v), *gauss) for v in x], a0)
    finally:
        board.q2.bits_config()


def fit(t, res, args, todo, wd, a0):
    w, dw = np.array(wd).T
    dw = np.maximum(dw, 0.003)
    fs = 1000 * t.st.fs

    def P(s, d, x=None):
        return np.array([np.mean([p_flip(t.env, t.slot, k, a, (f - args.f0 - d - y) / fs, a0 * s) for y in ((0,) if x is None else (-x, x))]) for k, a, f in todo])

    def linear(*v):
        """Offset and contrast by weighted least squares; residuals."""
        A = np.stack([np.ones(len(w)), P(*v)], axis=1) / dw[:, None]
        c = np.linalg.lstsq(A, w / dw, rcond=None)[0]
        return c, A @ c - w / dw
    more, grid = [(0.4,), (1.2,), (2.2,)] if t.hi else [()], []
    for s in np.linspace(0.65, 1.5, 18):
        for d in np.linspace(-args.span_mhz, args.span_mhz, 13):
            for m in more:
                c, r = linear(s, d, *m)
                grid.append((float((r ** 2).sum()) if c[1] > 0 else np.inf, s, d) + m)
    v = np.array(min(grid)[1:])
    h = np.full(len(v), 1e-3)
    for _ in range(12):
        r = linear(*v)[1]
        J = np.stack([(linear(*(v + h * e))[1] - linear(*(v - h * e))[1]) / 2e-3 for e in np.eye(len(v))], axis=1)
        step = np.linalg.lstsq(J, -r, rcond=None)[0]
        while (linear(*(v + step))[1] ** 2).sum() > (r ** 2).sum() + 1e-9 and np.abs(step).max() > 1e-7:
            step = step / 2
        v = v + step
        if np.abs(step).max() < 1e-6:
            break
    c, r = linear(*v)
    chi2, dof = float((r ** 2).sum()), len(w) - 2 - len(v)
    err = np.sqrt(np.diag(np.linalg.pinv(J.T @ J)) * max(chi2 / dof, 1))
    amp, damp, f, df = a0 * v[0], a0 * err[0], args.f0 + v[1], err[1]
    one = 1 - np.mean([p_flip(t.env, t.slot, 1, a0, -(v[1] + x) / fs, amp) for x in ((-v[2], v[2]) if t.hi else (0,))])
    print('  pulses  amplitude  frequency   e cloud          fit')
    for (k, a, fr), x, d, y in zip(todo, w, dw, c[0] + c[1] * P(*v)):
        print('  %4d    %.5f  %10.3f   %.4f+-%.4f   %.4f' % (k, a, fr, x, d, y))
    nm = target(t)[0]
    print('  RESULT %s pi pulse: frequency %.4f +- %.4f MHz, amplitude %.5f +- %.5f; contrast %.3f; chi2 %.0f / %d' % (nm, f, df, amp, damp, c[1], chi2, dof))
    print('  RESULT with the values given (%.4f MHz, %.5f) one pulse misses %.4f' % (args.f0, a0, one))
    if t.hi:
        print('  RESULT two lines, %.2f +- %.2f MHz to either side' % (abs(v[2]), err[2]))
        res.measure('split of the two lines, half', [abs(float(v[2])), float(err[2])], 'MHz')
    if abs(v[0] - 1) > 0.1 or df > 0.15:
        res.note('the start amplitude was %.0f %% off: run again with these values for a sharper frequency' % (100 * (1 / v[0] - 1)))
    res.measure(nm + ' pi pulse', dict(freq=[float(f), float(df)], amp=[float(amp), float(damp)], contrast=float(c[1]), offset=float(c[0]), chi2=chi2, dof=dof,
                                    error_with_given=one))
    res.measure('rows', [dict(pulses=k, amp=float(a), freq=float(fr), w=float(x), dw=float(d)) for (k, a, fr), x, d in zip(todo, w, dw)])
    res.check('the fit describes the rows', chi2 < 3 * dof, '%.0f / %d' % (chi2, dof), 'chi2 per degree < 3')
    res.check('the %s pulses move the state' % nm, c[1] > 0.2, round(float(c[1]), 3), '> 0.2')
    res.check('amplitude and frequency lie inside the ranges scanned', 0.7 < v[0] < 1.45 and abs(v[1]) < args.span_mhz, [round(float(x), 3) for x in v],
              'amplitude 0.7 .. 1.45 x the start, frequency within %.1f MHz' % args.span_mhz)
    if t.board.fake:
        for nm, got, e, want, most in (('amplitude', v[0], err[0], args.fake_ef_scale, 0.02 if t.hi else 0.01), ('frequency', v[1], err[1], args.fake_ef_df, 0.5)) + (
                (('split', abs(v[2]), err[2], args.fake_split, 0.5),) if t.hi else ()):
            res.check('planted: %s comes back' % nm, abs(got - want) < 4 * e and e < most, '%.4f +- %.4f' % (got, e), want)

    def draw(ax):
        y = c[0] + c[1] * P(*v)
        for i, nm in enumerate(('1 pulse, amplitude', '%d, amplitude' % args.many, '%d, frequency' % args.many)):
            s = slice(9 * i, 9 * i + 9)
            z = np.linspace(-1, 1, 9)
            ax.errorbar(z, w[s], dw[s], fmt='o', color='C%d' % i, label=nm)
            ax.plot(z, y[s], color='C%d' % i)
        ax.set_xlabel('position in the range scanned')
        ax.set_ylabel('e cloud')
        ax.legend(fontsize=6)
    res.plot(draw)


if __name__ == '__main__':
    sys.exit(Q.main('q2t24_ef', __doc__, add_args, body))
