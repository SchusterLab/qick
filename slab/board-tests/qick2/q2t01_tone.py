#!/usr/bin/env python3
"""Q2T01 one tone out through the RF Out card and back through the fridge feedline into a raw capture.

Step-1 image. Plays one tone of a channel (default the channel's last tone, the readout tone) as a
continuous train of pulses (--pulses x 1024 samples), starting at a system time; a raw capture on
--capture starts at the same system time. Checks: the tone appears in the capture's spectrum at the
frequency the ADC sees it (the alias of --freq at the ADC rate, +/- 2 MHz) at least 10 dB above the
median floor; the channel's clip flag stays clear. Measures: amplitude (ADC LSB), the delay from the
start time to the tone's onset in the capture (DAC pipeline + cables + fridge + ADC pipeline, in ns).

Cold-sample limits (q2_harness.SAFE): amplitude <= 0.05 of full scale, RF Out card attenuation
att1 + att2 >= 30 dB, RF In card attenuation >= 10 dB. Card attenuators and filters are always set
from the arguments. Cabling: the box's DAC port of the channel to the fridge input line, the fridge
output line to the ADC port of the capture (as the BF1 box is wired).
"""
import sys

import numpy as np

import q2_harness as Q


def add_args(p):
    p.add_argument('--channel', type=int, default=0)
    p.add_argument('--tone', default=None, help='tone name or index (default: the channel\'s last tone)')
    p.add_argument('--capture', type=int, default=0)
    p.add_argument('--freq', type=float, default=None, help='tone frequency, MHz (required on a board)')
    p.add_argument('--amp', type=float, default=0.02, help='amplitude, fraction of full scale (default 0.02)')
    p.add_argument('--dac-att', type=float, nargs=2, default=[20.0, 20.0], metavar=('ATT1', 'ATT2'))
    p.add_argument('--adc-att', type=float, default=20.0)
    p.add_argument('--dac-filter', default='bypass', help="'bypass' or 'FC,BW' in MHz (band-pass)")
    p.add_argument('--adc-filter', default='bypass', help="'bypass' or 'FC,BW' in MHz (band-pass)")
    p.add_argument('--pulses', type=int, default=12, help='1024-sample pulses back to back (12: 1.28 us)')


def filt(s):
    return 'bypass' if s == 'bypass' else tuple(float(x) for x in s.split(','))


def play_tone(board, tone, f_mhz, amp, npulse, t_start):
    """Envelope (flat, full scale) and tables for a pulse train; start at t_start (system time)."""
    from qick.qick2 import player_drv as drv
    q2 = board.q2
    env = np.full(1024, 32767, dtype=np.int64)
    q2.load_envelope(tone, env, np.zeros_like(env))
    tb, b = drv.compile_pulses([dict(t=0, freq=Q.pulse_freq_word(board, tone, f_mhz), gain=board.gain_word(amp), env=0, dur=1024)],
                               reps=npulse, length=64)
    q2.load_tables(tone, tb)
    q2.start_at(tone, b, t_start)


def body(board, args, res):
    q2, d = board.q2, board.desc
    if args.freq is None:
        if not board.fake:
            raise Q.Abort('--freq is required on a board (the tone frequency in MHz)')
        args.freq = 1000.0
    ch = d['channels'][args.channel]
    tone = args.tone if args.tone is not None else ch['tones'][-1]
    tone = q2.tone(int(tone) if str(tone).isdigit() else tone)['index']
    cap = d['captures'][args.capture]
    fs_dac, fs_adc = d['clocks']['dac_fs_MSps'], d['clocks']['adc_fs_MSps']
    if not 0 < args.freq < fs_dac / 2:
        raise Q.Abort('--freq must be in the first Nyquist zone of the DAC: 0 .. %.1f MHz' % (fs_dac / 2))
    board.set_dac_card(args.channel, args.dac_att[0], args.dac_att[1], filt(args.dac_filter))
    board.set_adc_card(args.capture, args.adc_att, filt(args.adc_filter))
    board.set_nyquist(args.channel, 1)
    q2.clear_flags()
    f_seen = Q.alias_mhz(args.freq, fs_adc)
    if board.fake:
        board.window.inject([(f_seen, 300.0)])
    t = q2.time() + 60000                       # 100 us ahead: loading is done by then
    play_tone(board, tone, args.freq, args.amp, args.pulses, t)
    n = min(cap['words'], Q.SAFE['max_cap_words'])
    q2.capture_arm(cap['index'], t, n)
    x, t0 = q2.capture_read(cap['index'], n)
    res.store('capture', x)
    f, s = Q.spectrum(x, fs_adc)
    fp, amp, floor, snr = Q.peak_near(f, s, f_seen, 2.0)
    res.measure('tone frequency at the DAC', args.freq, 'MHz')
    res.measure('expected at the ADC (alias)', f_seen, 'MHz')
    res.measure('peak amplitude', amp, 'ADC LSB')
    res.within('peak frequency', fp, f_seen, 2.0, 'MHz')
    res.check('peak above the median floor by >= 10 dB', snr >= 10, round(snr, 1), '>= 10', 'dB')
    # onset: first sample where the narrow-band envelope passes half its plateau
    ts = np.arange(len(x)) / fs_adc
    z = np.convolve(x * np.exp(-2j * np.pi * f_seen * ts), np.ones(64) / 64, mode='same')
    m = np.abs(z)
    if m.max() > 0:
        k = int(np.argmax(m >= 0.5 * np.median(m[m >= 0.8 * m.max()])))
        delay_ns = (t0 - t) / d['clocks']['G_MHz'] * 1e3 + k / fs_adc * 1e3
        res.measure('start time to onset in the capture', delay_ns, 'ns')
    fl = q2.flags()
    res.check('channel clip flag clear', not fl.get('clip%d' % args.channel, False), fl, 'clear')
    res.plot(lambda ax: (ax.semilogy(f, s + 1e-3), ax.axvline(f_seen, color='r', ls=':'),
                         ax.set_xlabel('MHz'), ax.set_ylabel('LSB')))


if __name__ == '__main__':
    sys.exit(Q.main('q2t01_tone', __doc__, add_args, body))
