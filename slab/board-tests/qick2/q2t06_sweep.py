#!/usr/bin/env python3
"""Q2T06 swept experiments in real time (image with an averager): spectroscopy, Rabi, T1, Ramsey.

The conductor runs s3_sweep.hex (firmware/qick2/sw/s3_sweep.c, in the image directory; host side
qick.qick2.sweep) with its parameter block: the shots are timed by the fabric, not by Python, one
every --period-us. Each shot: the drive pulse(s) on the channel's first tone, then the readout
pulse on its last tone, then an averaged window (trace on) whose trace the averager (q2_avg) adds
to the row's. --exp says what the rows change (the same experiments as the measurement side's
Python-timed q2x_exp.py, whose argument names this follows):

  rspec    readout frequency, MHz (no drive)               resonator spectroscopy
  qspec    drive frequency, MHz                            qubit spectroscopy
  rabi     drive amplitude (fraction of full scale)        Rabi
  rabilen  drive length, ns (flat envelope)                Rabi against length
  t1       wait between the drive's end and the readout, us
  ramsey   wait between two pulses of --amp-q / 2, us; the second pulse's phase advanced by
           2 pi --detune (MHz) x (pulse length + wait)
  roamp    readout amplitude (fraction of full scale)      readout trace against amplitude

Rows from --start --stop --steps (or --values). Each row gets --shots shots in a row, the rows are
played in order, the whole sweep is repeated --reps times (round robin, so slow drifts spread
over the rows evenly). Frequencies are RF frequencies in any Nyquist zone (--zone as q2t01);
every readout word is matched to the generator word it demodulates (Qick2Core.ro_word_for /
matched_freq_words), so the readout phase does not drift between rows. The drive pulse has
Gaussian edges of --sigma-ns (2 sigma each side) and a flat middle of --flat-ns; --sigma-ns 0
gives a flat pulse of --len-q-ns.

Checks: conductor DONE and the number of shots it reports; per row exactly shots x reps complete
windows; averager counters: accepted = rows x shots x reps, nothing late, beyond the rows or off; no
SAT_IN / SAT_ACC / LEN / ABORT; neither player late or with a lost command; no system flag; the
image's emulator (qick.qick2.top_emu, same program and parameter block) predicts the same per-row
counts. Reported: per row the mean I, Q over the window and the signal on the principal axis of
the rows' points (the measurement side's analysis), the mean trace per row (complex, per bin), and
the shot rate. Limits, card settings, zones and cabling as q2t01_tone.
"""
import os
import sys
import time

import numpy as np

import q2_fit as F
import q2_harness as Q
from q2t01_tone import filt

EXPS = {'rspec': 'readout_freq', 'qspec': 'drive_freq', 'rabi': 'gain', 'rabilen': 'length', 't1': 'delay',
        'ramsey': 'ramsey', 'roamp': 'readout_gain'}


def add_args(p):
    p.add_argument('--program', default=None, help='default: s3_sweep.hex in the image directory')
    p.add_argument('--exp', default='rabi', choices=sorted(EXPS))
    p.add_argument('--start', type=float, default=None)
    p.add_argument('--stop', type=float, default=None)
    p.add_argument('--steps', type=int, default=21)
    p.add_argument('--values', type=float, nargs='+', default=None, help='the rows (units: see --exp)')
    p.add_argument('--shots', type=int, default=1, help='shots per row in a row')
    p.add_argument('--reps', type=int, default=100, help='round-robin repetitions of the sweep')
    p.add_argument('--drive-tone', default=None, help="drive tone by name (as in the description, e.g. 'q.drive'); default channel 0's first tone")
    p.add_argument('--read-tone', default=None, help="readout tone by name; default channel 0's last tone")
    p.add_argument('--freq-q', type=float, default=None, help='drive frequency, MHz')
    p.add_argument('--freq-r', type=float, default=None, help='readout frequency, MHz')
    p.add_argument('--amp-q', type=float, default=0.01, help='drive amplitude (Ramsey: each pulse --amp-q / 2)')
    p.add_argument('--sigma-ns', type=float, default=0.0, help='Gaussian sigma of the drive edges (0: flat pulse)')
    p.add_argument('--flat-ns', type=float, default=0.0, help='flat part between the Gaussian edges')
    p.add_argument('--len-q-ns', type=float, default=40.0, help='flat drive length when --sigma-ns is 0')
    p.add_argument('--gap-ns', type=float, default=10.0, help='readout start after the drive end')
    p.add_argument('--detune', type=float, default=0.0, help='ramsey: artificial detuning, MHz')
    p.add_argument('--amp-r', type=float, default=Q.DEFAULT_AMP, help='readout amplitude (default %(default)s)')
    p.add_argument('--read-us', type=float, default=2.0, help='readout pulse length')
    p.add_argument('--woff-ns', type=float, default=600.0, help='window start after the readout pulse start')
    p.add_argument('--window-ns', type=float, default=1000.0, help='window (trace) length')
    p.add_argument('--presum', type=int, default=4, help='trace samples (R clocks) per bin, 1 .. 16')
    p.add_argument('--shift', type=int, default=None, help='right shift before rounding (default log2(presum) + 8)')
    p.add_argument('--period-us', type=float, default=500.0, help='shot period (relaxation)')
    p.add_argument('--dac-att', type=float, nargs=2, default=[20.0, 20.0], metavar=('ATT1', 'ATT2'))
    p.add_argument('--adc-att', type=float, default=20.0)
    p.add_argument('--dac-filter', default='bypass')
    p.add_argument('--adc-filter', default='bypass')
    p.add_argument('--emulate', default='auto', choices=['auto', 'on', 'off'],
                   help='check the per-row counts against the image emulator (auto: only when one repetition '
                        'is at most --emulate-max-cycles G cycles; the emulator is slow on the board)')
    p.add_argument('--emulate-max-cycles', type=float, default=1.5e6)
    p.add_argument('--zone', type=int, default=None, choices=[1, 2],
                   help='DAC Nyquist zone (default: 2 if a tone is above fs/2, else 1)')


def drive_envelope(args, g_per_ns):
    """(samples, length in DAC samples): Gaussian edges (2 sigma each) around a flat part, or flat."""
    if args.sigma_ns <= 0:
        n = max(16, 16 * int(round(args.len_q_ns * g_per_ns)))
        return np.full(n, 32767, dtype=np.int64), n
    sig = args.sigma_ns * g_per_ns * 16
    nedge = int(round(2 * sig / 16.0)) * 16
    nflat = int(round(args.flat_ns * g_per_ns)) * 16
    x = np.arange(nedge)
    rise = np.exp(-0.5 * ((x - nedge) / sig) ** 2)
    env = np.round(32767 * np.concatenate([rise, np.ones(nflat), rise[::-1]])).astype(np.int64)
    return env, len(env)


def fake_qubit(board, args, g_per_ns):
    """Dry run: the planted qubit, fixed at the first sweep of the session from the given
    frequencies (so a calibration chain that moves them still sees the same qubit): resonator
    0.35 MHz above --freq-r (kappa 0.6 MHz, dispersive shift 0.5 MHz), qubit 20 kHz above
    --freq-q, pi amplitude 0.6 x the amplitude limit for the drive pulse given, T1 200 us,
    T2* 40 us. Readout signal about 40 LSB against the fake averager's noise."""
    fq = getattr(board, 'fake_qubit', None)
    if fq is None:
        env, _ = drive_envelope(args, g_per_ns)
        area = float(np.sum(env)) / 32767 / (16 * g_per_ns)
        fq = board.fake_qubit = dict(f_r=args.freq_r + 0.35, kappa=0.6, chi=0.5, f_q=args.freq_q + 0.02, width=1.0,
                                     pi_area=0.6 * board.limits['max_gain'] * area, T1=200.0, T2=40.0, A=40.0,
                                     amp_r=args.amp_r)
    return fq


def fake_response(board, args, kind, amp_q, env, g_per_ns):
    """Dry run: the planted qubit's per-row readout point (complex, LSB) for this sweep."""
    fq = fake_qubit(board, args, g_per_ns)
    v = np.asarray(args.values, dtype=float)
    ones = np.ones_like(v)
    area = float(np.sum(env)) / 32767 / (16 * g_per_ns)          # drive pulse area, fraction x ns
    dur_us = len(env) / (16 * g_per_ns) / 1000.0
    lor = lambda d, w: 1.0 / (1.0 + (2 * d / w) ** 2)
    w_q = max(fq['width'], 0.9 / max(dur_us, 1e-6))
    det = args.freq_q - fq['f_q']
    rot = lambda a, ar: np.sin(0.5 * np.pi * a * ar / fq['pi_area']) ** 2
    f_r, amp_r, pe = args.freq_r * ones, args.amp_r * ones, 0 * ones
    if kind == 'readout_freq':
        f_r = v
    elif kind == 'readout_gain':
        amp_r = v
    elif kind == 'drive_freq':
        pe = rot(amp_q, area) * lor(v - fq['f_q'], w_q)
    elif kind == 'gain':
        pe = rot(v, area) * lor(det, w_q)
    elif kind == 'length':
        pe = rot(amp_q, v) * lor(det, w_q)
    elif kind == 'delay':
        pe = rot(amp_q, area) * lor(det, w_q) * np.exp(-v / fq['T1'])
    elif kind == 'ramsey':
        f_obs = abs(args.detune - det) if args.detune else abs(det)
        pe = rot(amp_q, area) * 0.5 * (1 - np.cos(2 * np.pi * f_obs * v) * np.exp(-v / fq['T2']))
    s = lambda f0: 1 - 0.8 * (fq['kappa'] / 2) / (fq['kappa'] / 2 + 1j * (f_r - f0))
    z = (1 - pe) * s(fq['f_r']) + pe * s(fq['f_r'] - fq['chi'])
    return fq['A'] * (amp_r / fq['amp_r']) * np.exp(0.7j) * z


def pick_tones(d, drive, read):
    """(drive tone, readout tone) descriptions: by name, else channel 0's first and last tones."""
    by = dict((t['name'], t) for t in d['tones'])
    ch = d['channels'][0]
    out = []
    for name, dflt in ((drive, ch['tones'][0]), (read, ch['tones'][-1])):
        if name is None:
            out.append(d['tones'][dflt])
        elif name in by:
            out.append(by[name])
        else:
            raise Q.Abort('tone %r is not in this image (tones: %s)' % (name, ', '.join(sorted(by))))
    return out


def run(board, args, res):
    """One sweep (body of the script; q2t09_qubit calls it per step). Returns dict x, z (complex
    per-row means), signal (principal axis), fit (the fit used), fits (all)."""
    from qick.qick2 import sweep as SW, top
    q2, d = board.q2, board.desc
    if d.get('conductor') is None or not d.get('averagers'):
        raise Q.Skip('this image has no averager (readouts[].averager) or no conductor')
    kind = EXPS[args.exp]
    if args.freq_q is None or args.freq_r is None:
        if not board.fake:
            raise Q.Abort('--freq-q and --freq-r are required on a board (MHz)')
        args.freq_q, args.freq_r = 1500.0, 5500.0
    if args.values is None:
        dflt = dict(rspec=(args.freq_r - 2, args.freq_r + 2), qspec=(args.freq_q - 10, args.freq_q + 10),
                    rabi=(0, 0.02), rabilen=(4, 200), t1=(0, 20), ramsey=(0, 5), roamp=(0.005, 0.02))[args.exp]
        a = dflt[0] if args.start is None else args.start
        b = dflt[1] if args.stop is None else args.stop
        args.values = list(np.linspace(a, b, args.steps))
    g = d['clocks']['G_MHz'] / 1000.0                 # G cycles per ns
    fs_dac = d['clocks']['dac_fs_MSps'] / 1000.0      # DAC samples per ns
    fs_adc = d['clocks']['adc_fs_MSps']
    t_drv, t_read = pick_tones(d, args.drive_tone, args.read_tone)
    res.measure('drive tone', t_drv['name'])
    res.measure('readout tone', t_read['name'])
    av = d['averagers'][0]
    ro = d['readouts'][av['readout']]
    amp_q = args.amp_q / 2 if kind == 'ramsey' else args.amp_q
    for a_ in ([amp_q, args.amp_r] + (args.values if kind in ('gain', 'readout_gain') else [])):
        board.gain_word(a_)                           # the amplitude limit (Abort above it)
    env, dlen = drive_envelope(args, g)
    sw = SW.Sweep(q2, t_drv['index'], t_read['index'], ro['index'], av['name'])
    ro_words = None
    # (pulse word, readout word) of the readout tone; on a multi-tone block this writes tone set 0
    # (before readout_freq_rows, which writes one set per row from set 0 on)
    f_r_words = sw.readout_words(args.freq_r)
    if kind in ('gain', 'readout_gain'):
        vals = [board.gain_word(v) for v in args.values]
    elif kind == 'length':
        vals = [16 * max(1, int(round(v * g))) for v in args.values]   # whole G clocks (the generator's unit)
        env = np.full(16 * ((max(vals) + 15) // 16), 32767, dtype=np.int64)
    elif kind in ('delay', 'ramsey'):
        vals = [int(round(v * 1000 * g)) for v in args.values]
    elif kind == 'drive_freq':
        vals, _ = sw.freq_rows(args.values)
    else:
        # the readout tone: a multi-tone block (images R .. U2) plays tone sets, one per row
        try:
            vals, ro_words = sw.readout_freq_rows(args.values)
        except ValueError as e:
            raise Q.Abort(str(e))
    max_len = dlen if kind != 'length' else max(vals)
    prog = args.program or os.path.join(args.image_dir, 's3_sweep.hex')
    if not os.path.exists(prog):
        raise Q.Abort('%s not found: deliver the image with q2.py deliver (or --add-programs)' % prog)
    words = top.read_hex(prog)
    c_drv, c_read = t_drv['channel'], t_read['channel']
    board.set_dac_card(c_read, args.dac_att[0], args.dac_att[1], filt(args.dac_filter))
    if c_drv != c_read:
        board.set_dac_card(c_drv, args.dac_att[0], args.dac_att[1], filt(args.dac_filter))
    board.set_ro_card(ro['index'], args.adc_att, filt(args.adc_filter))
    fl_r = [args.freq_r] + (list(args.values) if kind == 'readout_freq' else [])
    fl_q = [args.freq_q] + (list(args.values) if kind == 'drive_freq' else [])
    if c_drv == c_read:
        board.dac_zone(c_read, fl_r + fl_q, args.zone)
    else:
        # separate DACs: each its own zone (--zone, if given, applies to the readout DAC)
        board.dac_zone(c_read, fl_r, args.zone)
        board.dac_zone(c_drv, fl_q, None)
    nr, args.woff_ns, args.window_ns = Q.fit_readout(board, t_read['index'], args.read_us * 1000, args.woff_ns,
                                                     args.window_ns, res)
    sw.load(kind, Q.pulse_freq_word(board, t_drv['index'], args.freq_q), f_r_words[0], max_len, nr,
            drive_env=env, max_wait=max(vals) if kind == 'ramsey' else 0)
    nclk = int(round(args.window_ns * fs_adc / 1000.0)) // 8
    nbins = max(1, nclk // args.presum)
    nsamp = 8 * nbins * args.presum
    period = 2 * (int(round(args.period_us * 1000 * g)) // 2)
    woff = 2 * (int(round(args.woff_ns * g)) // 2)
    dgain = 0 if kind == 'readout_freq' else board.gain_word(amp_q)
    try:
        p = sw.configure(kind, vals, nsamp, f_r_words[1], shots=args.shots, reps=args.reps, period=period,
                         woff=woff, gap=int(round(args.gap_ns * g)), dgain=dgain, dlen=dlen,
                         rgain=board.gain_word(args.amp_r), nbins=nbins, presum=args.presum, shift=args.shift,
                         detune_mhz=args.detune, ro_words=ro_words)
    except ValueError as e:
        raise Q.Abort(str(e))
    res.measure('parameter block', p)
    res.measure('averager', dict(nbins=nbins, rows=len(vals), presum=args.presum, shift=sw.shift, nsamp=nsamp,
                                 bin_ns=args.presum * 8 / fs_adc * 1000))
    q2.clear_flags()
    q2.ro_results(ro['index'])
    n = len(vals) * args.shots * args.reps
    t_begin = time.time()
    st = sw.run(words)
    secs = time.time() - t_begin
    if board.fake:                                    # the fake conductor does not run programs
        for sh in sw.plan(0):
            q2.ro_avg_window(ro['index'], sh['template'], 1000, sh['row'])
        st['mark'] = n
        board.window.plant_rows(av['name'], fake_response(board, args, kind, amp_q, env, g))   # dry run: a planted qubit
    cnt, mean, rows = sw.read()
    ctr = q2.avg_counters(av['name'])
    ast = q2.avg_status(av['name'])
    fl = q2.flags()
    z = np.array([np.mean(r_) for r_ in mean])
    c_ = z - z.mean()
    th = 0.5 * np.angle(np.sum(c_ ** 2))
    sig = (c_ * np.exp(-1j * th)).real
    res.store('x', np.array(args.values))
    res.store('I', z.real)
    res.store('Q', z.imag)
    res.store('signal', sig)
    res.store('mean_I', mean.real)
    res.store('mean_Q', mean.imag)
    res.measure('experiment', args.exp)
    res.measure('shots', n)
    res.measure('seconds (load, run, wait)', round(secs, 3), 's')
    res.measure('shot rate', round(n / max(secs, 1e-9)), 'shots/s')
    res.measure('per-row counts', cnt.tolist())
    res.measure('counters', ctr)
    res.check('conductor DONE', st['done'] or board.fake, st['done'], True)
    res.check('shots the conductor reports (last MARK)', st['mark'] == n, st['mark'], n)
    res.check('every row has shots x reps complete windows', (cnt == args.shots * args.reps).all(), cnt.tolist(),
              args.shots * args.reps)
    res.check('averager: accepted = rows x shots x reps, nothing late, beyond the rows or off',
              ctr['accepted'] == n and ctr['late'] == 0 and ctr['row'] == 0 and ctr['off'] == 0,
              {k: ctr[k] for k in ('accepted', 'late', 'row', 'off')}, n)
    res.check('averager: no saturation, length or abort flag',
              not (ast['sat_in'] or ast['sat_acc'] or ast['length'] or ast['abort']), ast, 'clear')
    if not board.fake:
        for tn in (t_drv, t_read):
            snap = q2.player(tn['index']).snapshot()
            bad = [k for k in ('late', 'overlap', 'stale', 'underrun', 'cmd_lost', 'slot_late') if snap.get(k)]
            res.check('player %s: no late, overlap or lost-command flag' % tn['name'], not bad, bad, 'none')
    res.check('system flags clear', not any(fl.values()), fl, 'all False')
    # the emulator costs about rows x the shot length in G cycles (T1 at 600 us x 31 rows: minutes on x86,
    # far longer on the board's ARM cores: BFG1, 2026-12-20)
    em_cycles = len(vals) * max(2000, sw.need + 400)
    res.measure('emulator cost (G cycles, one repetition)', em_cycles)
    if args.emulate == 'on' or (args.emulate == 'auto' and em_cycles <= args.emulate_max_cycles):
        print('  emulating one repetition (%d G cycles) ...' % em_cycles, flush=True)
        pr = sw.emulate(words, 100000, short=True)      # one shot per row; the counts scale by shots x reps
        pc = [c_ * args.shots * args.reps for c_ in pr.avg.get(ro['name'], {}).get('count', [])]
        res.check('emulator predicts the same per-row counts (one repetition, scaled)', pc == cnt.tolist(), pc,
                  cnt.tolist())
    else:
        res.note('emulator check skipped (--emulate %s, %d G cycles > %d)'
                 % (args.emulate, em_cycles, args.emulate_max_cycles))
    print('  %s: x, I, Q, signal on the principal axis (LSB, mean over the window)' % args.exp)
    for x_, zz, s_ in zip(args.values, z, sig):
        print('    %12.5f  %9.2f %9.2f  %9.2f' % (x_, zz.real, zz.imag, s_))
    fits = F.fit_experiment(args.exp, np.array(args.values), z, detune=args.detune, freq_q=args.freq_q, mean=mean)
    fit = fits['main']
    for k in ('abs', 'axis'):
        if k in fits:
            res.measure('fit %s' % k, F.jsonable(fits[k]))
    res.measure('fit', F.jsonable(fit))
    res.measure('fit summary', fit['summary'])
    if args.exp == 'rspec':
        for k in ('abs', 'axis'):
            print('  ' + fits[k]['summary'])
    print('  FIT ' + fit['summary'])
    xs = np.array(args.values, dtype=float)
    xd = np.linspace(xs.min(), xs.max(), 400) if len(xs) > 1 else xs

    def draw(ax):
        if args.exp == 'rspec':
            ax.plot(xs, np.abs(z), 'o', label='|z|')
            ax.plot(xs, sig, 's', ms=3, label='principal axis')
            for k, st in (('abs', '-'), ('axis', '--')):
                if fits[k].get('_model') is not None:
                    ax.plot(xd, fits[k]['_model'](xd), st, label='fit ' + k)
        else:
            ax.plot(xs, sig, 'o', label='signal')
            if fit.get('_model') is not None:
                ax.plot(xd, fit['_model'](xd), '-', label='fit')
        ax.set_xlabel(args.exp)
        ax.set_ylabel('signal (LSB)')
        ax.set_title(fit['summary'], fontsize=8)
        ax.legend(fontsize=7)
    res.plot(draw)
    return dict(x=xs, z=z, signal=sig, fit=fit, fits=fits)


def body(board, args, res):
    run(board, args, res)


if __name__ == '__main__':
    sys.exit(Q.main('q2t06_sweep', __doc__, add_args, body))
