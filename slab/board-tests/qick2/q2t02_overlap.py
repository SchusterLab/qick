#!/usr/bin/env python3
"""Q2T02 two tones of one channel at the same time (drive and readout overlapping: the AC-Stark case).

Step-1 image. The channel's first tone at --freq1 and its last tone at --freq2 start at the same
system time and play together (summed in the fabric, q2_sum); a raw capture covers them from --pre-ns
before. Checks (coherent detection as q2t01_tone: each tone's amplitude over the pulse train against
the noise measured before the start): both tones detected (>= 6 standard errors); the clip flag clear
(the sum stays within full scale at these amplitudes). Then tone 2 alone: tone 1's amplitude, taken
at the same offset, must drop by >= 10 dB or below the detection threshold (it is the sum of two
players, not one tone leaking).

Limits, settings, zones, leads and cabling as q2t01_tone (each amplitude <= 0.05 of full scale).
"""
import sys

import q2_harness as Q
from q2t01_tone import filt, load_tone, capture_window, detect


def add_args(p):
    p.add_argument('--channel', type=int, default=None, help='channel index (default 0; required with several drive channels)')
    p.add_argument('--capture', type=int, default=0)
    p.add_argument('--freq1', type=float, default=None, help='first tone (drive), MHz')
    p.add_argument('--freq2', type=float, default=None, help='last tone (readout), MHz')
    p.add_argument('--amp', type=float, default=Q.DEFAULT_AMP, help='amplitude, fraction of full scale (default %(default)s)')
    p.add_argument('--dac-att', type=float, nargs=2, default=[20.0, 20.0], metavar=('ATT1', 'ATT2'))
    p.add_argument('--adc-att', type=float, default=20.0)
    p.add_argument('--dac-filter', default='bypass')
    p.add_argument('--adc-filter', default='bypass')
    p.add_argument('--pulses', type=int, default=None, help='1024-sample pulses back to back, integrated (default: as many as the capture holds, at most %d)' % Q.MAX_PULSES)
    p.add_argument('--zone', type=int, default=None, choices=[1, 2], help='DAC Nyquist zone (default from the frequencies)')
    p.add_argument('--pre-ns', type=float, default=1000.0, help='capture starts this long before the tones')


def run(board, tones, freqs, args, cap):
    """Load, then start the tones together at a time from the measured lead; capture from --pre-ns
    before. Returns (samples, capture start, tone start)."""
    q2, d = board.q2, board.desc
    fs_adc = d['clocks']['adc_fs_MSps']
    if board.fake:
        board.window.inject([(Q.alias_mhz(f, fs_adc), 300.0) for f in freqs])
    blocks = [load_tone(board, tn, f, args.amp, args.pulses) for tn, f in zip(tones, freqs)]
    n, pre_g = capture_window(board, cap, 1024 * args.pulses, args.pre_ns)
    t = board.ahead(8 * len(tones) + 8, 'tone start')
    for tn, b in zip(tones, blocks):
        q2.start_at(tn, b, t)
    q2.capture_arm(cap['index'], t - pre_g, n)
    board.check_ahead(t - pre_g, 'the capture start (%d G before the tones)' % pre_g)
    x, t0 = q2.capture_read(cap['index'], n)
    return x, t0, t


def body(board, args, res):
    q2, d = board.q2, board.desc
    board.need_capture()
    ch, _ = Q.pick_channel(d, args.channel, None)
    args.channel = ch['index']
    if args.freq1 is None or args.freq2 is None:
        if not board.fake:
            raise Q.Abort('--freq1 and --freq2 are required on a board (MHz)')
        args.freq1, args.freq2 = 700.0, 1100.0
    if len(ch['tones']) < 2:
        raise Q.Skip('channel %s has one tone' % ch['name'])
    tones = [ch['tones'][0], ch['tones'][-1]]
    board.will_drive([d['tones'][i] for i in tones])
    cap = d['captures'][args.capture]
    if args.pulses is None:
        args.pulses = Q.default_pulses(board, cap, args.pre_ns)
    res.measure('pulses integrated (1024 samples each)', args.pulses)
    board.set_dac_card(args.channel, args.dac_att[0], args.dac_att[1], filt(args.dac_filter))
    board.set_adc_card(args.capture, args.adc_att, filt(args.adc_filter))
    board.dac_zone(args.channel, [args.freq1, args.freq2], args.zone)
    q2.clear_flags()
    n_on = 1024 * args.pulses
    x, t0, t = run(board, tones, [args.freq1, args.freq2], args, cap)
    res.store('capture_both', x)
    r1 = None
    for name, fr in (('tone 1', args.freq1), ('tone 2', args.freq2)):
        r = detect(board, res, '%s, both playing' % name, x, t0, t, fr, n_on)
        res.check('%s detected, both playing (>= %g standard errors)' % (name, Q.DETECT_SIGMA), r['detected'],
                  round(r['n_sigma'], 1), '>= %g' % Q.DETECT_SIGMA)
        Q.detect_hint(res, r, args.amp, args.pulses, board.limits['max_gain'], name)
        r1 = r1 or r
    fl = q2.flags()
    res.check('clip flag clear', not fl.get('clip%d' % args.channel, False), fl, 'clear')
    # tone 2 alone: tone 1 must go (measured at the offset where it was)
    x2, t02, t2 = run(board, tones[1:], [args.freq2], args, cap)
    res.store('capture_tone2_only', x2)
    at = r1['at'] - int(round((t - t0) * d['clocks']['adc_fs_MSps'] / d['clocks']['G_MHz'])) \
        + int(round((t2 - t02) * d['clocks']['adc_fs_MSps'] / d['clocks']['G_MHz']))
    r_off = detect(board, res, 'tone 1, only tone 2 playing', x2, t02, t2, args.freq1, n_on, at=at)
    gone = r_off['amp'] <= r1['amp'] / 10 ** 0.5 or not r_off['detected']
    res.check('tone 1 drops by >= 10 dB or below the detection threshold when only tone 2 plays', gone,
              [round(r1['amp'], 2), round(r_off['amp'], 2), round(r_off['n_sigma'], 1)],
              'ratio >= 10 dB or < %g standard errors' % Q.DETECT_SIGMA, 'LSB, LSB, n_sigma')


if __name__ == '__main__':
    sys.exit(Q.main('q2t02_overlap', __doc__, add_args, body))
