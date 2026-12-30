#!/usr/bin/env python3
"""Q2T03 the conductor: a C program plays two tones together, waits for a result, branches on it.

Step-2 image. Loads the conductor program (--program, a .hex from firmware/qick2/sw/build.sh; default
s2_test.hex in the image directory), checks the RAM read-back, runs it with MODE = the two tones'
blocks, gives it a result (bit 0 = --result) and checks: DONE, two marks, four commands pushed, and in a
raw capture armed --pre-ns before the second mark's time the tone the result chose (result 1: the first
tone; 0: the last): detected coherently over its --pulses train against the noise before the start
(>= 6 standard errors, as q2t01_tone), and the other tone, at the same offset, not detected or >= 20 dB
weaker. Limits, card settings, zones and cabling as q2t01_tone.
"""
import os
import sys
import time

import numpy as np

import q2_harness as Q
from q2t01_tone import filt


def add_args(p):
    p.add_argument('--program', default=None)
    p.add_argument('--channel', type=int, default=None, help='0, the channel the program is built for (required with several drive channels)')
    p.add_argument('--result', type=int, default=1, choices=[0, 1])
    p.add_argument('--freq1', type=float, default=None)
    p.add_argument('--freq2', type=float, default=None)
    p.add_argument('--amp', type=float, default=Q.DEFAULT_AMP, help='amplitude, fraction of full scale (default %(default)s)')
    p.add_argument('--dac-att', type=float, nargs=2, default=[20.0, 20.0], metavar=('ATT1', 'ATT2'))
    p.add_argument('--adc-att', type=float, default=20.0)
    p.add_argument('--dac-filter', default='bypass')
    p.add_argument('--adc-filter', default='bypass')
    p.add_argument('--pulses', type=int, default=None, help='1024-sample pulses per start, integrated (default: as many as the capture holds, at most %d)' % Q.MAX_PULSES)
    p.add_argument('--zone', type=int, default=None, choices=[1, 2], help='DAC Nyquist zone (default from the frequencies)')
    p.add_argument('--pre-ns', type=float, default=1000.0, help='capture starts this long before the second start')


def body(board, args, res):
    from qick.qick2 import player_drv as drv, top
    q2, d = board.q2, board.desc
    if d.get('conductor') is None:
        raise Q.Skip('this image has no conductor')
    board.need_capture()
    ch = Q.fixed_channel(board, args)
    if args.freq1 is None or args.freq2 is None:
        if not board.fake:
            raise Q.Abort('--freq1 and --freq2 are required on a board (MHz)')
        args.freq1, args.freq2 = 700.0, 1100.0
    prog = args.program or os.path.join(args.image_dir, 's2_test.hex')
    words = top.read_hex(prog)
    res.measure('program words', len(words))
    tones = [ch['tones'][0], ch['tones'][-1]]
    board.will_drive([d['tones'][i] for i in tones])
    cap = d['captures'][0]
    if args.pulses is None:
        args.pulses = Q.default_pulses(board, cap, args.pre_ns)
    res.measure('pulses integrated (1024 samples each)', args.pulses)
    fs_adc = d['clocks']['adc_fs_MSps']
    board.set_dac_card(0, args.dac_att[0], args.dac_att[1], filt(args.dac_filter))
    board.set_adc_card(0, args.adc_att, filt(args.adc_filter))
    board.dac_zone(0, [args.freq1, args.freq2], args.zone)
    env = np.full(1024, 32767, dtype=np.int64)
    blocks = []
    for tn, fr in zip(tones, (args.freq1, args.freq2)):
        q2.load_envelope(tn, env, np.zeros_like(env))
        tb, b = drv.compile_pulses([dict(t=0, freq=Q.pulse_freq_word(board, tn, fr), gain=board.gain_word(args.amp), env=0, dur=1024)],
                                   reps=args.pulses, length=64)
        q2.load_tables(tn, tb)
        blocks.append(b)
    q2.cond_load(words, verify=True)
    res.check('program read back from the conductor RAM', True, len(words), len(words))
    lead = int(0.1 * d['clocks']['G_MHz'] * 1e6) >> 10          # 0.1 s, in units of 1024 G cycles
    q2.cond_run(mode=blocks[0] | (blocks[1] << 8) | (lead << 16))
    t1 = time.time()
    while q2.cond_status()['nmark'] < 1 and time.time() - t1 < 1:
        pass
    st1 = q2.cond_status()
    res.check('first mark', st1['nmark'] >= 1, st1['nmark'], '>= 1')
    time.sleep(0.15)                                  # the first start (0.1 s ahead) has played
    chosen = tones[0] if args.result else tones[1]
    f_chosen = args.freq1 if args.result else args.freq2
    f_other = args.freq2 if args.result else args.freq1
    if board.fake:
        board.window.inject([(Q.alias_mhz(f_chosen, fs_adc), 300.0)])
    q2.cond_result(args.result)
    t1 = time.time()
    while q2.cond_status()['nmark'] < 2 and time.time() - t1 < 1:
        pass
    st = q2.cond_status()
    # the second start: the second mark (system time, low 32 bits), 0.1 s after the result
    now = q2.time()
    t2 = (now & ~0xFFFFFFFF) | st['mark']
    if t2 < now - (1 << 31):
        t2 += 1 << 32
    from q2t01_tone import capture_window, detect
    n_on = 1024 * args.pulses
    n, pre_g = capture_window(board, cap, n_on, args.pre_ns)
    if t2 - pre_g > now + 2000 or board.fake:
        q2.capture_arm(cap['index'], t2 - pre_g, n)
        board.check_ahead(t2 - pre_g, 'the capture start (%d G before the second start)' % pre_g)
        x, t0c = q2.capture_read(cap['index'], n, timeout=1.0)
        res.store('capture', x)
        r1 = detect(board, res, 'chosen tone', x, t0c, t2, f_chosen, n_on)
        r2 = detect(board, res, 'other tone', x, t0c, t2, f_other, n_on, at=r1['at'])
        res.check('the chosen tone plays after the result (>= %g standard errors)' % Q.DETECT_SIGMA, r1['detected'],
                  round(r1['n_sigma'], 1), '>= %g' % Q.DETECT_SIGMA)
        Q.detect_hint(res, r1, args.amp, args.pulses, board.limits['max_gain'], 'the chosen tone')
        res.check('the other tone does not (not detected, or >= 20 dB weaker)',
                  not r2['detected'] or r2['amp'] <= r1['amp'] / 10, [round(r1['amp'], 2), round(r2['amp'], 2)],
                  '< %g standard errors or ratio >= 20 dB' % Q.DETECT_SIGMA, 'LSB')
    else:
        res.check('second start still ahead when read', False, t2 - now, '> 2000 + pre', 'G cycles')
    t1 = time.time()
    while not q2.cond_status()['done'] and time.time() - t1 < 1:
        pass
    st = q2.cond_status()
    res.measure('conductor status', st)
    res.check('DONE', st['done'], st['done'], True)
    res.check('two marks', st['nmark'] == 2, st['nmark'], 2)
    res.check('four commands pushed', st['npush'] == 4, st['npush'], 4)


if __name__ == '__main__':
    sys.exit(Q.main('q2t03_conductor', __doc__, add_args, body))
