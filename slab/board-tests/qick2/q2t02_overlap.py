#!/usr/bin/env python3
"""Q2T02 two tones of one channel at the same time (drive and readout overlapping: the AC-Stark case).

Step-1 image. The channel's first tone at --freq1 and its last tone at --freq2 start at the same
system time and play together (summed in the fabric, q2_sum); a raw capture covers them. Checks: both
tones in the spectrum at their ADC aliases (+/- 2 MHz, >= 10 dB above the floor); the clip flag clear
(the sum stays within full scale at these amplitudes). Then the same with one tone only, to show the
other tone's peak is gone (it is the sum of two players, not one tone leaking).

Limits, settings and cabling as q2t01_tone (each amplitude <= 0.05 of full scale).
"""
import sys

import q2_harness as Q
from q2t01_tone import filt, play_tone


def add_args(p):
    p.add_argument('--channel', type=int, default=0)
    p.add_argument('--capture', type=int, default=0)
    p.add_argument('--freq1', type=float, default=None, help='first tone (drive), MHz')
    p.add_argument('--freq2', type=float, default=None, help='last tone (readout), MHz')
    p.add_argument('--amp', type=float, default=0.02)
    p.add_argument('--dac-att', type=float, nargs=2, default=[20.0, 20.0], metavar=('ATT1', 'ATT2'))
    p.add_argument('--adc-att', type=float, default=20.0)
    p.add_argument('--dac-filter', default='bypass')
    p.add_argument('--adc-filter', default='bypass')
    p.add_argument('--pulses', type=int, default=12)


def run(board, tones, freqs, args, cap):
    q2, d = board.q2, board.desc
    fs_adc = d['clocks']['adc_fs_MSps']
    if board.fake:
        board.window.inject([(Q.alias_mhz(f, fs_adc), 300.0) for f in freqs])
    t = q2.time() + 120000
    for tn, f in zip(tones, freqs):
        play_tone(board, tn, f, args.amp, args.pulses, t)
    n = min(cap['words'], Q.SAFE['max_cap_words'])
    q2.capture_arm(cap['index'], t, n)
    x, _ = q2.capture_read(cap['index'], n)
    return Q.spectrum(x, fs_adc), x


def body(board, args, res):
    q2, d = board.q2, board.desc
    if args.freq1 is None or args.freq2 is None:
        if not board.fake:
            raise Q.Abort('--freq1 and --freq2 are required on a board (MHz)')
        args.freq1, args.freq2 = 700.0, 1100.0
    ch = d['channels'][args.channel]
    if len(ch['tones']) < 2:
        raise Q.Skip('channel %s has one tone' % ch['name'])
    tones = [ch['tones'][0], ch['tones'][-1]]
    cap = d['captures'][args.capture]
    fs_adc = d['clocks']['adc_fs_MSps']
    board.set_dac_card(args.channel, args.dac_att[0], args.dac_att[1], filt(args.dac_filter))
    board.set_adc_card(args.capture, args.adc_att, filt(args.adc_filter))
    board.set_nyquist(args.channel, 1)
    q2.clear_flags()
    (f, s), x = run(board, tones, [args.freq1, args.freq2], args, cap)
    res.store('capture_both', x)
    for name, fr in (('tone 1', args.freq1), ('tone 2', args.freq2)):
        fa = Q.alias_mhz(fr, fs_adc)
        fp, amp, floor, snr = Q.peak_near(f, s, fa, 2.0)
        res.measure('%s amplitude, both playing' % name, amp, 'ADC LSB')
        res.within('%s peak frequency, both playing' % name, fp, fa, 2.0, 'MHz')
        res.check('%s >= 10 dB above the floor, both playing' % name, snr >= 10, round(snr, 1), '>= 10', 'dB')
    fl = q2.flags()
    res.check('clip flag clear', not fl.get('clip%d' % args.channel, False), fl, 'clear')
    # tone 2 alone: tone 1's peak must drop
    (f2, s2), x2 = run(board, tones[1:], [args.freq2], args, cap)
    res.store('capture_tone2_only', x2)
    fa1 = Q.alias_mhz(args.freq1, fs_adc)
    _, a_with, _, _ = Q.peak_near(f, s, fa1, 2.0)
    _, a_without, _, _ = Q.peak_near(f2, s2, fa1, 2.0)
    res.check('tone 1 peak drops by >= 10 dB when only tone 2 plays',
              a_without <= a_with / 10 ** 0.5, [a_with, a_without], 'ratio >= 10 dB', 'LSB')


if __name__ == '__main__':
    sys.exit(Q.main('q2t02_overlap', __doc__, add_args, body))
