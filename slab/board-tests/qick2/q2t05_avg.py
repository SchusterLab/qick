#!/usr/bin/env python3
"""Q2T05 averaged trace against a parameter (image with an averager, q2_avg): on-chip averaging.

The conductor runs s3_avg.hex (firmware/qick2/sw/s3_avg.c, in the image directory) with its
parameter block: --rows readout-pulse amplitudes from --amp-min to --amp-max (the swept
parameter), one shot per amplitude in turn, the whole sweep repeated --reps times (round robin).
Every shot's window (readout template 1, trace on, --window-ns from --woff-ns after the pulse's
start) is an averaged window with tag = row; the averager sums its trace by (row, time bin). Each
repetition also runs one feedback round around its sweep (a first window to bit 1, the averaged
windows, a last window to bit 0); the conductor writes the result word to MARK.

Checks: conductor DONE; per row exactly --reps complete windows; averager counters: accepted =
rows x reps, nothing late, beyond the rows or off; no SAT_IN / SAT_ACC / LEN / ABORT; result FIFO
holds only the 2 x reps feedback results (RMODE skips the averaged ones); no readout fault in the
system flags; the image's emulator (qick.qick2.top_emu, same program) predicts the same per-row
counts. Reported: the mean trace per row (complex, per bin) and |mean| against the amplitude
(on a feedline it follows the amplitude; compare with q2t04's observe-mode I, Q).
Limits, card settings and cabling as q2t01_tone.
"""
import os
import sys
import time

import numpy as np

import q2_harness as Q
from q2t01_tone import filt


def add_args(p):
    p.add_argument('--channel', type=int, default=None, help='channel index (default 0; required with several drive channels)')
    p.add_argument('--tone', default=None, help="tone of the readout pulse, name or index (default: the image's only readout tone, else the last tone of the channel)")
    p.add_argument('--program', default=None)
    p.add_argument('--freq-r', type=float, default=None, help='readout tone, MHz')
    p.add_argument('--amp-min', type=float, default=0.005)
    p.add_argument('--amp-max', type=float, default=Q.DEFAULT_AMP)
    p.add_argument('--rows', type=int, default=8, help='parameter values (rows), 1 .. 16')
    p.add_argument('--reps', type=int, default=32, help='round-robin repetitions of the sweep, 1 .. 255')
    p.add_argument('--dur-r-ns', type=float, default=2000.0, help='readout pulse length')
    p.add_argument('--woff-ns', type=float, default=600.0, help='window start after the readout pulse start')
    p.add_argument('--window-ns', type=float, default=1000.0, help='window (trace) length')
    p.add_argument('--presum', type=int, default=4, help='trace samples (R clocks) per bin, 1 .. 16')
    p.add_argument('--shift', type=int, default=None, help='right shift before rounding (default log2(presum) + 8)')
    p.add_argument('--period-us', type=float, default=5.0)
    p.add_argument('--emu-timeout-s', type=float, default=60.0,
                   help='time limit of the emulator comparison (it runs the program instruction by instruction: '
                        'long periods and many reps take minutes); 0: skip it. The measured data are saved first')
    p.add_argument('--dac-att', type=float, nargs=2, default=[20.0, 20.0], metavar=('ATT1', 'ATT2'))
    p.add_argument('--adc-att', type=float, default=20.0)
    p.add_argument('--dac-filter', default='bypass')
    p.add_argument('--adc-filter', default='bypass')
    p.add_argument('--zone', type=int, default=None, choices=[1, 2],
                   help='DAC Nyquist zone (default: 2 if a tone is above fs/2, else 1)')


def body(board, args, res):
    from qick.qick2 import player_drv as drv, top, top_emu
    from qick.qick2.player_emu import Slot
    q2, d = board.q2, board.desc
    Q.need_image(board)
    ros = [t for t in d['tones'] if Q.is_readout_tone(d, t)]
    if args.tone is None and args.channel is None and len(ros) == 1:
        args.tone = ros[0]['name']
    ch, t_read = Q.pick_channel(d, args.channel, args.tone)
    if args.freq_r is None:
        if not board.fake:
            raise Q.Abort('--freq-r is required on a board (MHz)')
        args.freq_r = 900.0
    if not (1 <= args.rows <= 16 and 1 <= args.reps <= 255 and 1 <= args.presum <= 16):
        raise Q.Abort('--rows 1..16, --reps 1..255, --presum 1..16')
    g = d['clocks']['G_MHz'] / 1000.0                 # G cycles per ns
    board.will_drive([t_read])
    av = d['averagers'][0]
    ro = d['readouts'][av['readout']]
    prog = args.program or os.path.join(args.image_dir, 's3_avg.hex')
    words = top.read_hex(prog)
    board.set_dac_card(ch['index'], args.dac_att[0], args.dac_att[1], filt(args.dac_filter))
    board.set_ro_card(ro['index'], args.adc_att, filt(args.adc_filter))
    board.dac_zone(ch['index'], [args.freq_r], args.zone)
    amps = np.linspace(args.amp_min, args.amp_max, args.rows)
    gains = [board.gain_word(a) for a in amps]
    fbg = board.gain_word(args.amp_max)
    nr, args.woff_ns, args.window_ns = Q.fit_readout(board, t_read['index'], args.dur_r_ns, args.woff_ns,
                                                     args.window_ns, res)
    q2.load_envelope(t_read['index'], np.full(nr, 32767, dtype=np.int64), np.zeros(nr, dtype=np.int64))
    tr = drv.compile_pulses([dict(t=0, freq=Q.pulse_freq_word(board, t_read['index'], args.freq_r), gain=Slot(0), env=0, dur=nr)], reps=1,
                            length=nr // 16 + 8)
    q2.load_tables(t_read['index'], tr[0])
    fs_adc = d['clocks']['adc_fs_MSps']
    # whole R clocks (8 samples), a whole number of bins; windows start on even G times (n0 multiple of 8)
    nclk = int(round(args.window_ns * fs_adc / 1000.0)) // 8
    nbins = max(1, nclk // args.presum)
    nsamp = 8 * nbins * args.presum
    if nbins * args.rows > av['entries']:
        raise Q.Abort('rows x bins = %d > %d table entries' % (nbins * args.rows, av['entries']))
    shift = args.shift if args.shift is not None else int(np.ceil(np.log2(args.presum))) + 8
    pinc = q2.ro_word_for(q2.freq_word(args.freq_r))   # exactly the frequency the generator plays (any zone)
    never = (1 << 47) - 1
    q2.ro_template(ro['index'], 0, pinc, 0, nsamp, thr=never)              # feedback window (observe)
    q2.ro_template(ro['index'], 1, pinc, 0, nsamp, thr=never, trace=True)  # averaged window
    woff = 2 * (int(round(args.woff_ns * g)) // 2)
    period = 2 * (int(round(args.period_us * 1000 * g)) // 2)
    if woff + nsamp // 4 + 200 > period:
        raise Q.Abort('the shot (window end) does not fit in --period-us')
    params = [0] * 16
    params[:args.rows] = gains
    params += [period, woff, fbg]
    q2.avg_configure(av['name'], nbins, args.rows, presum=args.presum, shift=shift, clear=True)
    q2.ro_skip_averaged_results(ro['index'], True)
    q2.cond_load(words, verify=True)
    q2.cond_params(params)
    res.measure('averager', dict(nbins=nbins, rows=args.rows, presum=args.presum, shift=shift, nsamp=nsamp,
                                 bin_ns=args.presum * 8 / fs_adc * 1000))
    res.measure('program parameters (G cycles)', dict(woff=woff, period=period, gains=gains, fbg=fbg))
    q2.clear_flags()
    q2.ro_results(ro['index'])                        # empty the FIFO
    mode = tr[1] | (args.rows << 8) | (args.reps << 16) | ((t_read['index'] + 1) << 24) | (1 << 31)
    q2.cond_run(mode=mode)
    t1 = time.time()
    while not q2.cond_status()['done'] and time.time() - t1 < 2 + args.reps * (args.rows + 2) * args.period_us * 1e-6:
        pass
    if board.fake:                                    # the fake conductor does not run programs
        for r in range(args.reps):
            q2.ro_window(ro['index'], 0, 1000, 0, top.TAG_BIT | 1)
            for p in range(args.rows):
                q2.ro_avg_window(ro['index'], 1, 1000, p)
            q2.ro_window(ro['index'], 0, 1000, 0, top.TAG_LAST)
    st = q2.cond_status()
    cnt, mean, rows = q2.avg_rows(av['name'])
    ctr = q2.avg_counters(av['name'])
    ast = q2.avg_status(av['name'])
    rr = q2.ro_results(ro['index'])
    fl = q2.flags()
    q2.ro_skip_averaged_results(ro['index'], False)
    res.store('mean_I', mean.real)
    res.store('mean_Q', mean.imag)
    res.store('amplitude', amps)
    res.measure('per-row counts', cnt.tolist())
    res.measure('counters', ctr)
    res.measure('|mean| per row (averaged over bins)', [float(np.abs(m).mean()) for m in mean])
    res.measure('last result word (MARK)', st['mark'])
    res.check('conductor DONE', st['done'] or board.fake, st['done'], True)
    res.check('every row has --reps complete windows', (cnt == args.reps).all(), cnt.tolist(), args.reps)
    res.check('averager: accepted = rows x reps, nothing late, beyond the rows or off',
              ctr['accepted'] == args.rows * args.reps and ctr['late'] == 0 and ctr['row'] == 0 and ctr['off'] == 0,
              {k: ctr[k] for k in ('accepted', 'late', 'row', 'off')}, args.rows * args.reps)
    res.check('averager: no saturation, length or abort flag',
              not (ast['sat_in'] or ast['sat_acc'] or ast['length'] or ast['abort']), ast, 'clear')
    res.check('FIFO holds only the feedback results (RMODE)', len(rr) == 2 * args.reps, len(rr), 2 * args.reps)
    res.check('system flags clear', not any(fl.values()), fl, 'all False')
    # the measured data first (BF1, U2: a 4 us readout at 20 us period ran the comparison for minutes
    # and the traces were lost when it was interrupted)
    saved = Q.checkpoint(res, args.out)
    res.measure('measured data saved before the emulator comparison', saved)

    def predict():
        em = top_emu.Q2Emu(d)
        em.tables(t_read['index'], (q2.player_cfg(t_read['index']), tr))
        em.template(ro['name'], 0, pinc, 0, nsamp - 1, thr=never)
        em.template(ro['name'], 1, pinc, 0, nsamp - 1, thr=never, trace=1)
        em.averager(ro['name'], nbins, args.rows, args.presum, shift)
        em.measure_with(lambda w: 0)
        pr = em.run_aligned(words, mode, 1000, params=params)
        return [int(c) for c in pr.avg.get(ro['name'], {}).get('count', [])]

    if args.emu_timeout_s <= 0:
        res.note('emulator comparison skipped (--emu-timeout-s 0)')
        return
    t_e = time.time()
    pc = Q.run_limited(predict, args.emu_timeout_s)
    res.measure('emulator comparison time', round(time.time() - t_e, 1), 's')
    if pc is None:
        res.note('emulator comparison stopped after --emu-timeout-s %g s (the board results stand; raise the limit '
                 'to compare)' % args.emu_timeout_s)
        return
    res.check('emulator predicts the same per-row counts', list(pc) == cnt.tolist(), list(pc), cnt.tolist())


if __name__ == '__main__':
    sys.exit(Q.main('q2t05_avg', __doc__, add_args, body))
