#!/usr/bin/env python3
"""Q2T01 one tone out through the RF Out card and back through the fridge feedline into a raw capture.

Step-1 image. Plays one tone of a channel (default the channel's last tone, the readout tone) as a
continuous train of pulses (--pulses x 1024 DAC samples), starting at a system time chosen from the
measured register-access cost (--lead-ms overrides); a raw capture on --capture starts --pre-ns before
it. --freq may lie anywhere below the DAC rate: the DAC's Nyquist zone follows the frequency (zone 2,
mixed mode, above fs/2) unless --zone says otherwise.

Pass criteria (coherent detection, q2_harness.tone_in_capture): the capture demodulated at --freq;
the noise is measured before the start time; the tone's amplitude is the coherent mean over the pulse
train at the offset that maximises it, and must be at least 6 standard errors of that noise (stated
with its numbers in the result); the player raised no late flag; the channel's clip flag is clear.
If the start or the capture's start had passed when they reached the fabric the test stops with an
ERROR (LateError: increase --lead-ms) instead of analysing the wrong samples. Measures: amplitude (ADC
LSB), noise, the delay from the start time to the tone's onset (DAC pipeline + converters + cables +
fridge + ADC pipeline, in ns), and the spectrum (plot).

No amplitude or attenuation limits (--max-amp sets one). Card attenuators, filters and the ADC step
attenuator (--dsa-db) are always set from the arguments. Cabling: the box's DAC port of the channel to
the fridge input line, the fridge output line to the ADC port of the capture (as the BF1 box is wired).
"""
import sys

import numpy as np

import q2_harness as Q


def add_args(p):
    p.add_argument('--channel', type=int, default=None, help='channel index (default 0; required with several drive channels, there --tone will do too)')
    p.add_argument('--tone', default=None, help='tone name or index (default: the channel\'s last tone)')
    p.add_argument('--capture', type=int, default=0)
    p.add_argument('--freq', type=float, default=None, help='tone frequency, MHz (required on a board)')
    p.add_argument('--amp', type=float, default=Q.DEFAULT_AMP, help='amplitude, fraction of full scale (default %(default)s)')
    p.add_argument('--dac-att', type=float, nargs=2, default=[20.0, 20.0], metavar=('ATT1', 'ATT2'))
    p.add_argument('--adc-att', type=float, default=20.0)
    p.add_argument('--dac-filter', default='bypass', help="'bypass' or 'FC,BW' in MHz (band-pass)")
    p.add_argument('--adc-filter', default='bypass', help="'bypass' or 'FC,BW' in MHz (band-pass)")
    p.add_argument('--pulses', type=int, default=None, help='1024-sample pulses back to back, integrated (default: as many as the capture holds, at most %d)' % Q.MAX_PULSES)
    p.add_argument('--zone', type=int, default=None, choices=[1, 2],
                   help='DAC Nyquist zone (default: 2 if --freq > fs/2, else 1)')
    p.add_argument('--pre-ns', type=float, default=1000.0, help='capture starts this long before the tone (the noise reference)')


def filt(s):
    return 'bypass' if s == 'bypass' else tuple(float(x) for x in s.split(','))


def load_tone(board, tone, f_mhz, amp, npulse):
    """Envelope (flat, full scale) and tables for a train of npulse 1024-sample pulses; returns the
    block to start. Loading takes tens of ms: do it before choosing the start time."""
    from qick.qick2 import player_drv as drv
    q2 = board.q2
    env = np.full(1024, 32767, dtype=np.int64)
    q2.load_envelope(tone, env, np.zeros_like(env))
    tb, b = drv.compile_pulses([dict(t=0, freq=Q.pulse_freq_word(board, tone, f_mhz), gain=board.gain_word(amp),
                                      env=0, dur=1024)], reps=npulse, length=64)
    q2.load_tables(tone, tb)
    return b


def play_tone(board, tone, f_mhz, amp, npulse, t_start):
    """load_tone, then start at t_start (system time)."""
    board.q2.start_at(tone, load_tone(board, tone, f_mhz, amp, npulse), t_start)


def capture_window(board, cap, n_on_dac, pre_ns):
    """Words to capture and the pre-trigger in G cycles for a pulse train of n_on_dac DAC samples."""
    d = board.desc
    g = d['clocks']['G_MHz']
    pre_g = int(round(pre_ns * g / 1000.0))
    spw = cap['samples_per_word']
    want = int(np.ceil((pre_ns / 1000.0 + n_on_dac / d['clocks']['dac_fs_MSps'] + 2.0) * d['clocks']['adc_fs_MSps'] / spw))
    return min(cap['words'], Q.SAFE['max_cap_words'], max(want, 64)), pre_g


def detect(board, res, name, x, t_cap, t_start, f_mhz, n_on_dac, at=None):
    """tone_in_capture for a tone that starts at t_start in a capture starting at t_cap (system times);
    records the numbers; returns the dict."""
    d = board.desc
    fs_adc = d['clocks']['adc_fs_MSps']
    pre = int(round((t_start - t_cap) * fs_adc / d['clocks']['G_MHz']))
    n_on = int(round(n_on_dac * fs_adc / d['clocks']['dac_fs_MSps']))
    r = Q.tone_in_capture(x, fs_adc, f_mhz, n_on, pre, at=at)
    res.measure('%s: coherent amplitude' % name, round(r['amp'], 3), 'ADC LSB')
    res.measure('%s: noise standard error (sigma %.2f LSB over %d samples)' % (name, r['sigma'], min(n_on, len(x) - pre)),
                round(r['stderr'], 4), 'ADC LSB')
    res.measure('%s: amplitude / standard error' % name, round(r['n_sigma'], 1))
    return r


def body(board, args, res):
    q2, d = board.q2, board.desc
    board.need_capture()
    ch, tone = Q.pick_channel(d, args.channel, args.tone)
    args.channel, tone = ch['index'], tone['index']
    if args.freq is None:
        if not board.fake:
            raise Q.Abort('--freq is required on a board (the tone frequency in MHz)')
        args.freq = 1000.0
    board.will_drive([d['tones'][tone]])
    cap = d['captures'][args.capture]
    if args.pulses is None:
        args.pulses = Q.default_pulses(board, cap, args.pre_ns)
    res.measure('pulses integrated (1024 samples each)', args.pulses)
    fs_adc = d['clocks']['adc_fs_MSps']
    board.set_dac_card(args.channel, args.dac_att[0], args.dac_att[1], filt(args.dac_filter))
    board.set_adc_card(args.capture, args.adc_att, filt(args.adc_filter))
    board.dac_zone(args.channel, [args.freq], args.zone)
    q2.clear_flags()
    f_seen = Q.alias_mhz(args.freq, fs_adc)
    if board.fake:
        board.window.inject([(f_seen, 300.0)])
    b = load_tone(board, tone, args.freq, args.amp, args.pulses)
    n_on = 1024 * args.pulses
    n, pre_g = capture_window(board, cap, n_on, args.pre_ns)
    t = board.ahead(16, 'tone start')
    q2.start_at(tone, b, t)
    q2.capture_arm(cap['index'], t - pre_g, n)
    board.check_ahead(t - pre_g, 'the capture start (%d G before the tone)' % pre_g)
    x, t0 = q2.capture_read(cap['index'], n)
    res.store('capture', x)
    r = detect(board, res, 'tone', x, t0, t, args.freq, n_on)
    res.measure('tone frequency at the DAC', args.freq, 'MHz')
    res.measure('expected at the ADC (alias)', f_seen, 'MHz')
    res.check('tone detected: coherent amplitude >= %g standard errors of the noise before the start' % Q.DETECT_SIGMA,
              r['detected'], round(r['n_sigma'], 1), '>= %g' % Q.DETECT_SIGMA)
    Q.detect_hint(res, r, args.amp, args.pulses, board.limits['max_gain'])
    if r['detected']:
        res.measure('start time to onset in the capture', round(r['onset_ns'], 1), 'ns')
    if not board.fake:
        snap = q2.player(tone).snapshot()
        res.check('player: no late flag (the start reached it in time)', not snap['late'], snap['late'], False)
    f, s = Q.spectrum(x, fs_adc)
    fl = q2.flags()
    res.check('channel clip flag clear', not fl.get('clip%d' % args.channel, False), fl, 'clear')
    res.plot(lambda ax: (ax.semilogy(f, s + 1e-3), ax.axvline(f_seen, color='r', ls=':'),
                         ax.set_xlabel('MHz'), ax.set_ylabel('LSB')))


if __name__ == '__main__':
    sys.exit(Q.main('q2t01_tone', __doc__, add_args, body))
