#!/usr/bin/env python3
"""Q2T03 the conductor: a C program plays two tones together, waits for a result, branches on it.

Step-2 image. Loads the conductor program (--program, a .hex from firmware/qick2/sw/build.sh; default
s2_test.hex in the image directory), checks the RAM read-back, runs it with MODE = the two tones'
blocks, gives it a result (bit 0 = --result) and checks: DONE, two marks, four commands pushed, and in a
raw capture armed at the second mark's time the tone the result chose (result 1: the first tone; 0: the
last). Limits, card settings and cabling as q2t01_tone.
"""
import os
import sys
import time

import numpy as np

import q2_harness as Q
from q2t01_tone import filt


def add_args(p):
    p.add_argument('--program', default=None)
    p.add_argument('--result', type=int, default=1, choices=[0, 1])
    p.add_argument('--freq1', type=float, default=None)
    p.add_argument('--freq2', type=float, default=None)
    p.add_argument('--amp', type=float, default=0.02)
    p.add_argument('--dac-att', type=float, nargs=2, default=[20.0, 20.0], metavar=('ATT1', 'ATT2'))
    p.add_argument('--adc-att', type=float, default=20.0)
    p.add_argument('--dac-filter', default='bypass')
    p.add_argument('--adc-filter', default='bypass')


def body(board, args, res):
    from qick.qick2 import player_drv as drv, top
    q2, d = board.q2, board.desc
    if d.get('conductor') is None:
        raise Q.Skip('this image has no conductor')
    if args.freq1 is None or args.freq2 is None:
        if not board.fake:
            raise Q.Abort('--freq1 and --freq2 are required on a board (MHz)')
        args.freq1, args.freq2 = 700.0, 1100.0
    prog = args.program or os.path.join(args.image_dir, 's2_test.hex')
    words = top.read_hex(prog)
    res.measure('program words', len(words))
    ch = d['channels'][0]
    tones = [ch['tones'][0], ch['tones'][-1]]
    cap = d['captures'][0]
    fs_adc = d['clocks']['adc_fs_MSps']
    board.set_dac_card(0, args.dac_att[0], args.dac_att[1], filt(args.dac_filter))
    board.set_adc_card(0, args.adc_att, filt(args.adc_filter))
    board.set_nyquist(0, 1)
    env = np.full(1024, 32767, dtype=np.int64)
    blocks = []
    for tn, fr in zip(tones, (args.freq1, args.freq2)):
        q2.load_envelope(tn, env, np.zeros_like(env))
        tb, b = drv.compile_pulses([dict(t=0, freq=Q.pulse_freq_word(board, tn, fr), gain=board.gain_word(args.amp), env=0, dur=1024)],
                                   reps=12, length=64)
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
    if t2 > now + 2000 or board.fake:
        q2.capture_arm(cap['index'], t2, cap['words'])
        x, _ = q2.capture_read(cap['index'], cap['words'], timeout=1.0)
        res.store('capture', x)
        f, s = Q.spectrum(x, fs_adc)
        _, a1, _, snr1 = Q.peak_near(f, s, Q.alias_mhz(f_chosen, fs_adc), 2.0)
        _, a2, _, _ = Q.peak_near(f, s, Q.alias_mhz(f_other, fs_adc), 2.0)
        res.check('the chosen tone plays after the result', snr1 >= 10, round(snr1, 1), '>= 10', 'dB')
        res.check('the other tone does not', a2 <= a1 / 10, [a1, a2], 'ratio >= 20 dB', 'LSB')
    else:
        res.check('second start still ahead when read', False, t2 - now, '> 2000', 'G cycles')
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
