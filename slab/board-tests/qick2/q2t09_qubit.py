#!/usr/bin/env python3
"""Q2T09 qubit calibration chain in one board session: rspec -> (qspec) -> rabi -> t1 -> ramsey.

Each step is a q2t06_sweep sweep (same program, checks, emulator rule and fits, run by import), and
each fit feeds the next step:

  rspec   readout frequency --freq-r +- --rspec-span / 2 (at most 15 rows: one readout template
          each). A significant Lorentzian (on |z|, else on the principal axis) moves the readout
          frequency to its centre; otherwise the given one is kept and the result says so.
  qspec   (only with --qspec) drive frequency --freq-q +- --qspec-span / 2 at --qspec-amp. A
          significant line moves the drive frequency to its centre.
  rabi    drive amplitude 0 .. --rabi-max (default: --max-amp, else 0.05). The pi amplitude is half
          the fitted period. The chain stops here (FAIL) unless that fit is significant and the pi
          amplitude lies inside the scanned range, or --pi-amp is given (which then wins over the
          fit; both are recorded).
  t1      wait 0 .. 5 x --t1-guess-us after a pi pulse.
  ramsey  wait 0 .. 3 x --t2-guess-us between two pi/2 pulses (pi amplitude / 2), the second's
          phase advanced at --detune (default: 5 fringes over the waits). The fringe frequency is
          searched near --detune only; the result gives T2* and both qubit-frequency candidates
          f_drive +/- (f_fringe - detune).

The shot period is at least 5 x --t1-guess-us of relaxation after the longest shot of each step
(--period-us raises it further). Shots per row: --reps-<step> (round-robin repetitions, one shot
each; defaults below), so each step's time is rows x reps x period (printed before the step).
The drive pulse is --sigma-ns/--flat-ns or --len-q-ns as in q2t06, at most the drive tone's
envelope memory (1.9 us on g1). Rows: rspec <= 15, the others <= 48 (the sweep program's limit).

Per step the result has q2t06's checks and measurements prefixed with the step name, its rows
(<step>_x, _I, _Q, _signal in the .npz), its fit and a plot; 'chain' lists what every step used
and what it fed forward. The emulator self-check follows q2t06's --emulate (auto: skipped for
the long T1 and Ramsey shots). Limits, cards and zones as q2t06_sweep and q2t01_tone.
"""
import argparse
import sys

import numpy as np

import q2_harness as Q
import q2t06_sweep as S6

STEPS = ('rspec', 'qspec', 'rabi', 't1', 'ramsey')
MAX_ROWS = dict(rspec=15, qspec=48, rabi=48, t1=48, ramsey=48)
REPS = dict(rspec=200, qspec=200, rabi=500, t1=500, ramsey=500)
ROWS = dict(rspec=15, qspec=41, rabi=41, t1=31, ramsey=48)
# q2t06 options that the chain sets per step
SET_PER_STEP = ('exp', 'start', 'stop', 'steps', 'values', 'reps', 'shots', 'program')


def add_args(p):
    S6.add_args(p)
    for a in p._actions:
        if a.dest in SET_PER_STEP:
            a.help = argparse.SUPPRESS
    p.set_defaults(period_us=None, detune=None)
    p.add_argument('--sequence', nargs='+', default=None, choices=STEPS,
                   help='steps in order (default: rspec rabi t1 ramsey; rspec qspec rabi t1 ramsey with --qspec)')
    p.add_argument('--qspec', action='store_true', help='add qubit spectroscopy after rspec')
    p.add_argument('--rspec-span', type=float, default=3.0, help='MHz (default %(default)s)')
    p.add_argument('--qspec-span', type=float, default=20.0, help='MHz (default %(default)s)')
    p.add_argument('--qspec-amp', type=float, default=None, help='qspec drive amplitude (default --amp-q)')
    p.add_argument('--rabi-max', type=float, default=None, help='largest Rabi amplitude (default: --max-amp, else 0.05)')
    p.add_argument('--pi-amp', type=float, default=None,
                   help='pi amplitude to use for t1 and ramsey whatever the Rabi fit says (recorded)')
    p.add_argument('--t1-guess-us', type=float, default=250.0, help='T1 guess: waits to 5x, relaxation 5x')
    p.add_argument('--t2-guess-us', type=float, default=40.0, help='T2* guess: Ramsey waits to 3x')
    for s in STEPS:
        p.add_argument('--rows-%s' % s, type=int, default=ROWS[s], help='%s rows (default %d, at most %d)'
                       % (s, ROWS[s], MAX_ROWS[s]))
        p.add_argument('--reps-%s' % s, type=int, default=REPS[s], help='%s shots per row (default %d)' % (s, REPS[s]))


class StepResult:
    """q2t06's result calls for one step: names prefixed with the step, arrays as <step>_<name>."""

    def __init__(self, res, step):
        self.res, self.step = res, step

    def measure(self, name, value, unit=''):
        return self.res.measure('%s: %s' % (self.step, name), value, unit)

    def check(self, name, *a, **k):
        return self.res.check('%s: %s' % (self.step, name), *a, **k)

    def note(self, text):
        return self.res.note('%s: %s' % (self.step, text))

    def store(self, name, array):
        return self.res.store('%s_%s' % (self.step, name), array)

    def plot(self, fn):
        return self.res.plot(fn)

    def __getattr__(self, k):
        return getattr(self.res, k)


def _fmt(v):
    if isinstance(v, (list, tuple)):
        return ' or '.join(_fmt(x) for x in v)
    return '%.10g' % v if isinstance(v, float) else str(v)


def drive_ns(args):
    return (4 * args.sigma_ns + args.flat_ns) if args.sigma_ns > 0 else args.len_q_ns


def plan_step(step, args, st, limit):
    """(rows, period_us) of a step from the guesses and the state st (freq_r, freq_q, pi)."""
    n = getattr(args, 'rows_' + step)
    if not 2 <= n <= MAX_ROWS[step]:
        raise Q.Abort('--rows-%s %d: 2 .. %d' % (step, n, MAX_ROWS[step]))
    if step == 'rspec':
        rows = np.linspace(st['freq_r'] - args.rspec_span / 2, st['freq_r'] + args.rspec_span / 2, n)
        wait = 0.0
    elif step == 'qspec':
        rows = np.linspace(st['freq_q'] - args.qspec_span / 2, st['freq_q'] + args.qspec_span / 2, n)
        wait = 0.0
    elif step == 'rabi':
        rows = np.linspace(0.0, args.rabi_max if args.rabi_max is not None else limit, n)
        wait = 0.0
    elif step == 't1':
        rows = np.linspace(0.0, 5 * args.t1_guess_us, n)
        wait = rows[-1]
    else:
        rows = np.linspace(0.0, 3 * args.t2_guess_us, n)
        wait = rows[-1] + drive_ns(args) / 1000.0
    shot_us = drive_ns(args) / 1000.0 + wait + args.gap_ns / 1000.0 + args.read_us + 1.0
    period = max(args.period_us or 0.0, shot_us + 5 * args.t1_guess_us)
    return [float(v) for v in rows], period


def body(board, args, res):
    Q.need_image(board)
    seq = args.sequence or (['rspec', 'qspec', 'rabi', 't1', 'ramsey'] if args.qspec else ['rspec', 'rabi', 't1', 'ramsey'])
    if args.freq_q is None or args.freq_r is None:
        if not board.fake:
            raise Q.Abort('--freq-q and --freq-r are required on a board (MHz)')
        args.freq_q, args.freq_r = 1500.0, 5500.0
    limit = board.limits['scan']
    d = board.desc
    t_drv, _ = S6.pick_tones(d, args.drive_tone, args.read_tone)
    max_drive = t_drv['generator']['env_words'] / (d['clocks']['G_MHz'] / 1000.0)
    if drive_ns(args) > max_drive:
        raise Q.Abort('drive pulse %.0f ns is longer than tone %s\'s envelope memory (%.0f ns)'
                      % (drive_ns(args), t_drv['name'], max_drive))
    if args.detune is None:
        args.detune = round(5.0 / (3 * args.t2_guess_us), 6)
        res.note('--detune %.4f MHz (5 fringes over the Ramsey waits)' % args.detune)
    st = dict(freq_r=args.freq_r, freq_q=args.freq_q, pi=args.pi_amp)
    chain = []
    res.measure('sequence', seq)
    for step in seq:
        rows, period = plan_step(step, args, st, limit)
        a = argparse.Namespace(**vars(args))
        a.exp, a.values, a.start, a.stop, a.steps = step, rows, None, None, len(rows)
        a.reps, a.shots, a.period_us = getattr(args, 'reps_' + step), 1, period
        a.freq_r, a.freq_q = st['freq_r'], st['freq_q']
        if step == 'qspec':
            a.amp_q = args.qspec_amp if args.qspec_amp is not None else args.amp_q
        elif step in ('t1', 'ramsey'):
            a.amp_q = st['pi']                                  # ramsey: q2t06 plays amp_q / 2 twice
        used = dict(freq_r=a.freq_r, freq_q=a.freq_q, amp_q=a.amp_q if step != 'rspec' else 0.0, amp_r=a.amp_r,
                    rows=len(rows), range=[rows[0], rows[-1]], reps=a.reps, period_us=round(period, 3))
        if step == 'ramsey':
            used['detune'] = a.detune
        print('--- %s: %d rows %.6g .. %.6g, %d shots per row, period %.1f us: about %.0f s of shots'
              % (step, len(rows), rows[0], rows[-1], a.reps, period, len(rows) * a.reps * period * 1e-6), flush=True)
        if period > (args.period_us or 0) and args.period_us is not None:
            res.note('%s: period raised from %.1f to %.1f us (5 x T1 guess after the shot)' % (step, args.period_us, period))
        out = S6.run(board, a, StepResult(res, step))
        fit = out['fit']
        rec = dict(step=step, used=used, fit=fit['summary'], significant=bool(fit.get('significant')), fed={})
        if step == 'rspec':
            if fit.get('significant'):
                st['freq_r'] = rec['fed']['freq_r'] = fit['params']['center'][0]
            else:
                res.note('rspec: no significant resonator fit; keeping the readout frequency %.4f MHz' % st['freq_r'])
        elif step == 'qspec':
            if fit.get('significant'):
                st['freq_q'] = rec['fed']['freq_q'] = fit['params']['center'][0]
            else:
                res.note('qspec: no significant line; keeping the drive frequency %.4f MHz' % st['freq_q'])
        elif step == 'rabi':
            p_fit = fit['params']['pi_amplitude'][0] if fit.get('significant') else None
            if args.pi_amp is not None:
                st['pi'] = args.pi_amp
                if p_fit is not None and abs(p_fit - args.pi_amp) > 0.1 * args.pi_amp:
                    res.note('rabi: --pi-amp %.4f given; the fit says %.4f (using --pi-amp)' % (args.pi_amp, p_fit))
                elif p_fit is None:
                    res.note('rabi: no significant fit; using --pi-amp %.4f as given' % args.pi_amp)
            else:
                st['pi'] = p_fit
            rec['fed']['pi_amp'] = st['pi']
            if st['pi'] is not None and st['pi'] > limit and args.max_amp is not None:
                res.note('rabi: pi amplitude %.4f is above --max-amp %.3f' % (st['pi'], limit))
                st['pi'] = None
            ok = res.check('chain: a pi amplitude for the next steps (significant Rabi fit or --pi-amp)',
                           st['pi'] is not None, st['pi'], fit['summary'] if st['pi'] is None else 'a value')
            if not ok:
                rec['stopped'] = 'rabi gives no usable pi amplitude: %s' % fit.get('reason')
                chain.append(rec)
                res.note('chain stopped before %s: %s (give --pi-amp to go on regardless)'
                         % (', '.join(seq[seq.index(step) + 1:]) or 'the end', rec['stopped']))
                break
        elif step in ('t1', 'ramsey'):
            if st['pi'] is None:
                raise Q.Abort('%s needs a pi amplitude: run rabi before it or give --pi-amp' % step)
            if step == 't1' and fit.get('significant'):
                T1 = fit['params']['T'][0]
                rec['fed']['T1_us'] = T1
                if T1 > 1.2 * args.t1_guess_us:
                    res.note('t1: measured T1 %.1f us: the relaxation (5 x --t1-guess-us = %.0f us) is under 5 T1; '
                             'rerun with --t1-guess-us %.0f' % (T1, 5 * args.t1_guess_us, T1))
            if step == 'ramsey' and fit.get('significant') and fit.get('qubit_freq_candidates_MHz'):
                rec['fed']['freq_q_candidates'] = fit['qubit_freq_candidates_MHz']
                rec['fed']['T2star_us'] = fit['params']['T2'][0]
        chain.append(rec)
    res.measure('chain', chain)
    res.measure('calibration', dict(freq_r=st['freq_r'], freq_q=st['freq_q'], pi_amp=st['pi'],
                                    pi2_amp=None if st['pi'] is None else st['pi'] / 2))
    print('  CHAIN:')
    for r in chain:
        fed = ', '.join('%s %s' % (k, _fmt(v)) for k, v in sorted(r['fed'].items()))
        print('    %-7s %s%s' % (r['step'], r['fit'], ('\n            -> ' + fed) if fed else ''))
        if r.get('stopped'):
            print('    STOPPED: ' + r['stopped'])


if __name__ == '__main__':
    sys.exit(Q.main('q2t09_qubit', __doc__, add_args, body))
