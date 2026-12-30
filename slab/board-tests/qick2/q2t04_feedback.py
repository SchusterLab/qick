#!/usr/bin/env python3
"""Q2T04 closed loop (step-3 image): readout, its bit to the conductor, a pulse only when the bit is 1.

The conductor runs s3_reset.hex (firmware/qick2/sw/s3_reset.c, in the image directory) with its
parameter block: every round plays a readout pulse on the readout tone (--freq-r), integrates it with
readout template 0 (--window-ns from --woff-ns after the pulse's start, threshold --thr), and plays the
drive pulse (--freq-q) TFB after the round's start only when the window's bit is 1 (active reset on a
qubit; on a bare feedline the bit just follows the threshold).

Default threshold: none (observe mode): the threshold is set out of reach (bit always 0) and the script
reports I and Q of every window, from which a threshold is chosen. With --thr the loop is closed.
Checks: every window returned a result; no late, overlapping or dropped window; no player late flag;
the conductor pushed exactly one drive start per bit 1 (NPUSH); the emulator of the image
(qick.qick2.top_emu, same description and program), fed the measured bits, pushes the same number of
words and predicts the drive pulses at the times the measured bits imply.
On an image whose readout tone is a multi-tone block (image R: six readout tones, band-limited),
--freq-r takes up to that many frequencies: the readout pulse plays them all (set 0 of the block, gain
1 / count each, so the sum keeps --amp-r) and the window integrates the first; --dur-r-ns defaults to
the longest pulse the block's envelope memory holds (at most 2000 ns).
Limits, card settings and cabling as q2t01_tone.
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
    p.add_argument('--freq-r', type=float, nargs='+', default=None,
                   help='readout tone, MHz (a multi-tone readout block: up to its count of tones; the window takes the first)')
    p.add_argument('--freq-q', type=float, default=None, help='drive tone, MHz')
    p.add_argument('--amp-r', type=float, default=Q.DEFAULT_AMP)
    p.add_argument('--amp-q', type=float, default=0.02)
    p.add_argument('--dur-r-ns', type=float, default=None,
                   help='readout pulse length (default 2000 ns, or what the readout tone\'s envelope memory holds)')
    p.add_argument('--dur-q-ns', type=float, default=40.0, help='drive pulse length')
    p.add_argument('--woff-ns', type=float, default=600.0, help='window start after the readout pulse start '
                   '(DAC and ADC latency plus the round trip through the fridge)')
    p.add_argument('--window-ns', type=float, default=1000.0)
    p.add_argument('--tfb-ns', type=float, default=None, help='drive pulse after the round start '
                   '(default: window end + 120 G cycles, conductor on G; + 198 G on G/2)')
    p.add_argument('--thr', type=int, default=None, help='threshold on I (default: observe only)')
    p.add_argument('--rounds', type=int, default=64)
    p.add_argument('--period-us', type=float, default=10.0)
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
    if d.get('conductor') is None or not d.get('readouts'):
        raise Q.Skip('this image has no conductor or no readout (a step-3 image is needed)')
    ch = Q.fixed_channel(board, args)
    if args.freq_r is None or args.freq_q is None:
        if not board.fake:
            raise Q.Abort('--freq-r and --freq-q are required on a board (MHz)')
        args.freq_r, args.freq_q = [900.0], 700.0
    if not 1 <= args.rounds <= 255:
        raise Q.Abort('--rounds: 1 .. 255')
    g = d['clocks']['G_MHz'] / 1000.0                 # G cycles per ns
    t_drive, t_read = d['tones'][ch['tones'][0]], d['tones'][ch['tones'][-1]]
    board.will_drive([t_drive, t_read])
    ro = d['readouts'][0]
    prog = args.program or os.path.join(args.image_dir, 's3_reset.hex')
    words = top.read_hex(prog)
    board.set_dac_card(0, args.dac_att[0], args.dac_att[1], filt(args.dac_filter))
    board.set_ro_card(ro['index'], args.adc_att, filt(args.adc_filter))
    board.dac_zone(0, list(args.freq_r) + [args.freq_q], args.zone)
    gr, gq = board.gain_word(args.amp_r), board.gain_word(args.amp_q)
    cap_r = Q.env_samples(board, t_read['index'])
    if args.dur_r_ns is None:
        args.dur_r_ns = min(2000.0, (cap_r // 16) / g)
    nr = int(round(args.dur_r_ns * g)) * 16
    if nr > cap_r:
        raise Q.Abort('--dur-r-ns %.0f: the readout tone\'s envelope holds %.0f ns' % (args.dur_r_ns, cap_r / 16 / g))
    fw_r = Q.pulse_freq_word(board, t_read['index'], args.freq_r)
    res.measure('readout tones (MHz)', args.freq_r)
    nq = max(16, int(round(args.dur_q_ns * g)) * 16)
    env = np.full(max(nr, nq), 32767, dtype=np.int64)
    q2.load_envelope(t_read['index'], env[:nr], np.zeros(nr, dtype=np.int64))
    q2.load_envelope(t_drive['index'], env[:nq], np.zeros(nq, dtype=np.int64))
    tr = drv.compile_pulses([dict(t=0, freq=fw_r, gain=Slot(0),
                                  env=0, dur=nr)], reps=1, length=nr // 16 + 8)
    tq = drv.compile_pulses([dict(t=0, freq=q2.freq_word(args.freq_q), gain=gq, env=0, dur=nq)], reps=1,
                            length=nq // 16 + 8)
    q2.load_tables(t_read['index'], tr[0])
    q2.load_tables(t_drive['index'], tq[0])
    fs_adc = d['clocks']['adc_fs_MSps']
    nsamp = int(round(args.window_ns * fs_adc / 1000.0))
    thr = args.thr if args.thr is not None else (1 << 47) - 1
    pinc = q2.ro_word_for(q2.freq_word(args.freq_r[0]))   # exactly the frequency the generator plays (any zone)
    q2.ro_template(ro['index'], 0, pinc, 0, nsamp, thr=thr)
    woff = int(round(args.woff_ns * g))
    # window end to drive start, in G cycles (the loop is a number of G cycles whatever the clock:
    # bit at the conductor 28 G, bit to push 53 G on G / 110 G on G/2, the player's notice):
    # 120 G on G, 198 G on G/2 (200 and 330 ns at 599.04 MHz; 223 and 368 ns at 537.6 MHz)
    fb_g = 120 if ((d.get('conductor') or {}).get('clock', 'G') == 'G') else 198
    tfb = int(round(args.tfb_ns * g)) if args.tfb_ns is not None else woff + int(round(args.window_ns * g)) + fb_g
    period = int(round(args.period_us * 1000 * g))
    if tfb + nq // 16 + 100 > period:
        raise Q.Abort('the round (TFB + drive pulse) does not fit in --period-us')
    params = [gr] * 8 + [woff, tfb, period]
    q2.cond_load(words, verify=True)
    q2.cond_params(params)
    res.measure('template 0', dict(pinc=pinc, nsamp=nsamp, thr=thr))
    res.measure('program parameters (G cycles)', dict(woff=woff, tfb=tfb, period=period))
    q2.clear_flags()
    q2.ro_results(ro['index'])                        # empty the FIFO
    mode = tq[1] | (tr[1] << 8) | (args.rounds << 16) | (1 << 31)
    if board.fake:
        board.window.ro_bits = [1, 0, 0, 1] if args.thr is not None else [0]
    q2.cond_run(mode=mode)
    t1 = time.time()
    while not q2.cond_status()['done'] and time.time() - t1 < 2 + args.rounds * args.period_us * 1e-6:
        pass
    if board.fake:                                    # the fake conductor does not run programs
        for k in range(args.rounds):
            q2.ro_window(ro['index'], 0, 1000 + k * period, 0, 0x8000 | (k << 4))
    st = q2.cond_status()
    rr = q2.ro_results(ro['index'])
    ros = q2.ro_status(ro['index'])
    fl = q2.flags()
    bits = [r['bit'] for r in rr]
    res.store('I', np.array([r['I'] for r in rr]))
    res.store('Q', np.array([r['Q'] for r in rr]))
    res.measure('bits', bits)
    res.check('conductor DONE', st['done'] or board.fake, st['done'], True)
    res.check('a result for every round', len(rr) == args.rounds, len(rr), args.rounds)
    res.check('no late, overlapping or dropped window', not (ros['late'] or ros['overlap'] or ros['dropped']),
              ros, 'none')
    res.check('system flags clear', not any(fl.values()), fl, 'all False')
    want_push = 3 * args.rounds + sum(bits)
    res.check('one drive start per bit 1', board.fake or st['npush'] == want_push, st['npush'], want_push)
    for tn in (t_read, t_drive):
        if board.fake:
            continue                                  # the fake window has no player snapshot
        snap = q2.player(tn['index']).snapshot()
        res.measure('player %s snapshot' % tn['name'], snap)
        bad = [k for k in ('late', 'overlap', 'stale', 'underrun', 'cmd_lost', 'slot_late') if snap[k]]
        res.check('player %s: no late, overlap or lost-command flag' % tn['name'], not bad, bad, 'none')
    # prediction: the image's emulator with the measured bits
    em = top_emu.Q2Emu(d)
    em.tables(t_read['index'], (q2.player_cfg(t_read['index']), tr))
    em.tables(t_drive['index'], (q2.player_cfg(t_drive['index']), tq))
    em.template(ro['name'], 0, pinc, 0, nsamp - 1, thr=thr)
    em.measure_with(lambda w: bits[w.seq] if w.seq < len(bits) else 0)
    pr = em.run_aligned(words, mode, st['mark'] if st['nmark'] else 1000, params=params)
    res.measure('emulator pushes', len(pr.pushes))
    res.check('emulator pushes as many words as the conductor', board.fake or len(pr.pushes) == st['npush'],
              len(pr.pushes), st['npush'])
    res.measure('predicted drive pulses (player time)', [e.t + pr.tones[t_drive['name']].t0
                                                          for e in pr.tones[t_drive['name']].pulses]
                if t_drive['name'] in pr.tones else [])
    res.measure('predicted flags', pr.flags)


if __name__ == '__main__':
    sys.exit(Q.main('q2t04_feedback', __doc__, add_args, body))
