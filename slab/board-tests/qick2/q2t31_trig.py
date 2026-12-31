#!/usr/bin/env python3
"""Q2T31 trigger outputs for a scope: every pin held high in turn, then pulses at a fixed period, with a DAC pulse at the same time if asked.

For an image with [[triggers]] (slab/notes/qick2-triggers.md). Nothing connected to the board can be seen from here: the test reads back what the
image drives, the scope on the connector says the rest.

  levels   each pin of --out in turn is held high for --dwell-s, the others low: which pin is which on the connector, the level, the load.
  pulses   for --seconds, every --period-us: the pins --pins high for --length-ns. With --tone and --freq a DAC pulse of --dac-ns starts at the same
           player time, so the scope shows the offset between the pin and the RF pulse directly (dac_minus_pin_ns in the description), and the
           jitter between them. Player and tone repeat on their own: no register access moves an edge.

Pass criteria: the levels read back are the ones asked for, one pin at a time; the players start in time, and still run without a flag at the end.
Before running it: know what is connected to the PMOD pins. No DAC plays unless --tone names one.
"""
import sys
import time

import numpy as np

import q2_harness as Q


def add_args(p):
    p.add_argument('--trig', default=None, help='trigger output (default: the first)')
    p.add_argument('--steps', nargs='+', default=['levels', 'pulses'], choices=['levels', 'pulses'])
    p.add_argument('--pins', nargs='+', default=None, help='pins, names or positions (default: all of the output)')
    p.add_argument('--dwell-s', type=float, default=5.0, help='each pin held high this long (default %(default)s)')
    p.add_argument('--seconds', type=float, default=60.0, help='pulses for this long (default %(default)s)')
    p.add_argument('--period-us', type=float, default=10.0)
    p.add_argument('--length-ns', type=float, default=200.0, help='length of the trigger pulses')
    p.add_argument('--tone', default=None, help='tone that plays a pulse at the same time (default: none)')
    p.add_argument('--freq', type=float, default=None, help='its frequency, MHz')
    p.add_argument('--amp', type=float, default=Q.DEFAULT_AMP, help='its amplitude, fraction of full scale (default %(default)s)')
    p.add_argument('--dac-ns', type=float, default=100.0, help='its length')


def body(board, args, res):
    from qick.qick2 import player_drv as drv, trig
    from qick.qick2.player_emu import Fixed
    q2, d = board.q2, board.desc
    outs = trig.triggers(d)
    if not outs:
        raise Q.Skip('this image has no trigger outputs ([[triggers]] in its configuration)')
    t = q2.trigger(args.trig or outs[0]['name'])
    pins = [int(p) if p.isdigit() else p for p in args.pins] if args.pins else None
    m = trig.mask(t, pins)
    names = [p for k, p in enumerate(t['pins']) if m >> k & 1]
    if args.tone is not None and args.freq is None:
        raise Q.Abort('--tone needs --freq')
    tone = Q.find_tone(d, args.tone) if args.tone is not None else None
    board.will_drive([tone] if tone else [])
    res.measure('trigger output', '%s: %s' % (t['name'], ', '.join(names)))
    wait = 0.0 if board.fake else 1.0
    idle = {p: int(p in t.get('invert', [])) for p in t['pins']}
    dwell = args.dwell_s * wait

    if 'levels' in args.steps:
        ok = q2.trigger_levels(t['name']) == idle
        for p in names:
            print('  %s high' % p, flush=True)
            q2.trigger_force(t['name'], t['pins'], [p])
            time.sleep(dwell)
            ok &= q2.trigger_levels(t['name']) == {x: idle[x] ^ int(x == p) for x in t['pins']}
        q2.trigger_force(t['name'])
        ok &= q2.trigger_levels(t['name']) == idle
        res.check('one pin at a time reads back high, all idle before and after', bool(ok), ok, True)

    if 'pulses' in args.steps:
        g = d['clocks']['G_MHz']
        period, n = int(round(args.period_us * g)), max(1, int(round(args.length_ns * g / 1000)))
        if not 64 <= period <= 60000 or n >= period:
            raise Q.Abort('the period must be %.2f to %.0f us and longer than the pulse' % (64 / g, 60000 / g))
        tb = trig.tables([(0, n, m)], cfg=q2.player_cfg(t['name']), length=period)
        tb.blocks[0].next = Fixed(0)                                    # for ever: until the player is held
        players = [t['name']]
        q2.load_tables(t['name'], tb)
        if tone:
            words = int(round(args.dac_ns * g / 1000))
            if not 1 <= words <= Q.env_samples(board, tone['index']) // 16 or words >= period:
                raise Q.Abort('--dac-ns: 1 to %d cycles of %.3f ns, less than the period' % (Q.env_samples(board, tone['index']) // 16, 1000 / g))
            env = np.full(16 * words, 32767, dtype=np.int64)
            q2.load_envelope(tone['index'], env, np.zeros_like(env))
            tt, _ = drv.compile_pulses([dict(t=0, freq=Q.pulse_freq_word(board, tone['index'], args.freq), gain=board.gain_word(args.amp), env=0,
                                             dur=16 * words)], cfg=q2.player_cfg(tone['index']), length=period)
            tt.blocks[0].next = Fixed(0)
            board.set_nyquist(tone['channel'], 2 if args.freq > d['clocks']['dac_fs_MSps'] / 2 else 1)
            q2.load_tables(tone['index'], tt)
            players.append(tone['index'])
        q2.clear_flags()
        at = board.ahead(24, 'the first pulse')
        for p in players:
            q2.start_at(p, 0, at)
        board.check_ahead(at, 'the first pulse')
        res.measure('period', round(period / g, 5), 'us')
        res.measure('trigger pulse', round(1000 * n / g, 2), 'ns')
        print('  pulses on %s for %g s%s' % (', '.join(names), args.seconds, ', with tone %s' % tone['name'] if tone else ''), flush=True)
        time.sleep(args.seconds * wait)
        if not board.fake:
            for p in players:
                s = q2.player(p).snapshot()
                bad = [k for k in ('late', 'overlap', 'stale', 'underrun', 'cmd_lost', 'wave_lost') if s[k]]
                res.check('player %s: still running, no flag' % p, s['running'] and not bad, bad or s['running'], True)
        for p in players:
            q2.player(p).hold(True)
        res.check('pins idle at the end', q2.trigger_levels(t['name']) == idle, q2.trigger_levels(t['name']), idle)


if __name__ == '__main__':
    sys.exit(Q.main('q2t31_trig', __doc__, add_args, body))
