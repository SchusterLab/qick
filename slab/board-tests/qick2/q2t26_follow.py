#!/usr/bin/env python3
"""Q2T26 feedback during a measurement: a loop steers a drive from the readout's own trace, and answers a jump with bits.

For images with [follow] loops (slab/notes/qick2-follow.md). The readout line itself is the thing that is controlled, so the test needs
the readout tone to come back at the ADC (a cable, or a device's readout line) and nothing else. Conductor program: s3_bits.hex, which
starts the blocks and the window of every round and reads no result.

  open     the readout tone at constant level, the loop only writes a constant: y on I and on Q gives the received amplitude and
           the phase; the window's phase is then set so that all of it is in I.
  steer    the loop writes the readout tone's own amplitude (slot 0) and holds the received amplitude at --target of the open one.
  answer   the readout tone jumps between two levels; the loop's state bit follows, and every block of the drive tone plays a pulse
           only where the bit is 1.  The other bit reports crossings, with --hold-us of rest after each.

Pass: every logged value follows from the logged y by the loop's control law, exactly (qick.qick2.follow.law); every logged state from y
by the thresholds; y settles on the target; the bit follows every jump; the drive played exactly the pulses that the logged states
ask for at the times the emulator gives; no flag. Measured: the time from a level's change to the state's change.

Amplitude --amp (readout), --play-amp (0.001) for the drive. Limits as q2t01. Dry run: the readout line is modelled as a delay with noise,
closed around the exact model of the loop; --dry-fault shows that the checks catch a loop that writes nothing (off), a value law with the wrong
sum (law) and bits that never reach the drive (bits).
"""
import sys

import numpy as np

import q2_harness as Q
import q2t01_tone as T1
from q2t17_stream import setup_env
from q2t18_condstream import need, run_program

TAG, MASK = 0x8000, 0xC00F                          # the window s3_bits plays: last of the round, bit 0
SEG = 32                                            # G per readout pulse: the tone is played in pieces, seamless


def add_args(p):
    p.add_argument('--rounds', type=int, default=20)
    p.add_argument('--freq-r', type=float, default=None, help='readout tone, MHz (required on a board)')
    p.add_argument('--freq-q', type=float, default=1000.0, help='drive tone, MHz (only counts matter)')
    p.add_argument('--amp', type=float, default=Q.DEFAULT_AMP, help='readout, fraction of full scale')
    p.add_argument('--play-amp', type=float, default=0.001)
    p.add_argument('--window-us', type=float, default=30.0)
    p.add_argument('--woff-ns', type=float, default=600.0, help='window start after its pulse starts (cable, converters, resonator)')
    p.add_argument('--every', type=int, default=32, help='samples per update')
    p.add_argument('--tau', type=int, default=6, help='the filter averages 2^tau samples (3.72 ns each)')
    p.add_argument('--target', type=float, default=0.6)
    p.add_argument('--rate', type=float, default=0.03, help='part of the error taken away per update')
    p.add_argument('--hold-us', type=float, default=1.0)
    p.add_argument('--level-us', type=float, default=3.0, help='answer: length of each level')
    p.add_argument('--loop', type=int, default=0)
    p.add_argument('--drive-tone', default=None, help="default: the tone named 'drive', else the first of the only drive channel; required with several drive channels")
    p.add_argument('--read-tone', default=None, help='default: the only readout tone, or the last tone of the only channel')
    p.add_argument('--readout', default=None, help='name or index (default: the only one, or the one with the name of the readout tone)')
    p.add_argument('--zone', type=int, default=None, choices=[1, 2])
    p.add_argument('--dac-att', type=float, nargs=2, default=[20.0, 20.0], metavar=('ATT1', 'ATT2'))
    p.add_argument('--adc-att', type=float, default=20.0)
    p.add_argument('--dac-filter', default='bypass')
    p.add_argument('--adc-filter', default='bypass')
    p.add_argument('--seed', type=int, default=26)
    p.add_argument('--dry-fault', default=None, choices=['off', 'law', 'bits'])


class Line:
    """Dry run: what the ADC sees of the readout tone, demodulated: amplitude, phase, delay (R clocks), noise."""

    def __init__(self, seed, per_lsb, turn=0.13, delay=90, noise=1e5):
        self.rng, self.k, self.turn, self.delay, self.noise = np.random.default_rng(seed), per_lsb, turn, delay, noise

    def __call__(self, gain, phase):
        """gain: the played level at each sample's time; the window's phase in turns."""
        g = np.concatenate([np.zeros(self.delay), gain])[:len(gain)]
        z = self.k * g * np.exp(2j * np.pi * (self.turn + phase))
        z = z + self.noise * (self.rng.normal(size=len(g)) + 1j * self.rng.normal(size=len(g)))
        return np.round(z.real).astype(np.int64), np.round(z.imag).astype(np.int64)


def closed(c, line_, g0, n, phase, seed):
    """The loop on the line, steering its own level: every update's value plays from then on."""
    from qick.qick2 import follow as fo
    gain = np.full(n, float(g0))
    for i in range(0, n, c['d'] + 1):                # causal: the updates up to here fix the level until the next
        line = Line(seed, **line_)
        x = line(gain, phase)[c['useq']]
        ups = [u for u in fo.run(c, [int(v) for v in x[:i + 1]])[0]]
        if ups:
            gain[ups[-1][0]:] = ups[-1][2]
    return line(gain, phase)


def body(board, args, res):
    from qick.qick2 import follow as fo, top_emu
    from qick.qick2.player_emu import Fixed, Lookup, Slot, Tables
    q2, d = board.q2, board.desc
    words = need(board, d.get('follow'), 's3_bits.hex', 'readout that steers a level by itself (follow)')
    if args.freq_r is None:
        if not board.fake:
            raise Q.Abort('--freq-r is required on a board (the readout tone in MHz)')
        args.freq_r = 1000.0
    g = d['clocks']['G_MHz'] / 1000.0
    td, tr = Q.pick_tones(d, args.drive_tone, args.read_tone)
    ro = Q.pick_readout(d, args.readout, tr['name'])
    board.will_drive([td, tr])
    if not board.fake:
        board.set_dac_card(tr['channel'], args.dac_att[0], args.dac_att[1], T1.filt(args.dac_filter))
        if td['channel'] != tr['channel']:
            board.set_dac_card(td['channel'], args.dac_att[0], args.dac_att[1], T1.filt(args.dac_filter))
        board.set_ro_card(ro['index'], args.adc_att, T1.filt(args.adc_filter))
    board.dac_zone(tr['channel'], [args.freq_r], args.zone)
    if td['channel'] != tr['channel']:
        board.dac_zone(td['channel'], [args.freq_q], None)
    woff, nr = 2 * int(round(args.woff_ns * g / 2)), int(args.window_us * 1000 * g / 2)       # G; samples (R)
    if nr * 8 >= 1 << 24:
        raise Q.Abort('--window-us %g: a window has at most 2^24 ADC samples' % args.window_us)
    if nr // args.every > d['follow']['log']:
        raise Q.Abort('%d updates per window; the log holds %d: raise --every' % (nr // args.every, d['follow']['log']))
    total = woff + 2 * nr + 400                                         # the readout tone's length, G
    setup_env(board, tr['index'], SEG * 16)
    setup_env(board, td['index'], 1024)
    cfg, dcfg, g0 = q2.player_cfg(tr['index']), q2.player_cfg(td['index']), board.gain_word(args.amp)
    word = q2.ro_word_for(q2.freq_word(args.freq_r))
    fr, fq = Q.pulse_freq_word(board, tr['index'], args.freq_r), Q.pulse_freq_word(board, td['index'], args.freq_q)
    level = max(8, int(round(args.level_us * 1000 * g / SEG)))           # pieces per level
    steady, jumps, dr = Tables(cfg), Tables(cfg), Tables(dcfg)
    steady.pulse(freq=fr, gain=Slot(0), env=0, dur=SEG * 16)
    steady.block([(0, 0)], length=SEG, reps=total // SEG + 1)
    nlev = total // (SEG * level) + 1
    levels = [(0.25, 1.0)[j % 2] for j in range(nlev)]
    for a in (0.25, 1.0):
        jumps.pulse(freq=fr, gain=int(round(g0 * a)), env=0, dur=SEG * 16)
    for j in range(nlev):
        jumps.block([(j % 2, 0)], length=SEG, reps=level, **(dict(next=Fixed(j + 1)) if j + 1 < nlev else {}))
    # the drive: a first block until the loop writes, then blocks that each decide what the next one plays. A player takes a bit only if it was
    # written since the block began, so a block spans two updates; the last one ends before the window does
    blk, SB = 4 * args.every, 1
    nb = min((2 * nr - 400) // blk - 3, 60)                              # two blocks each, with two targets: the player's target table has 256
    idle = Tables(dcfg)
    idle.pulse(freq=fq, gain=0, env=0, dur=16)
    idle.block([(0, 0)], length=64)
    dr.pulse(freq=fq, gain=board.gain_word(args.play_amp), env=0, dur=16)
    for j in range(nb):
        nx = dict(next=Lookup((SB,), (2 * j + 2, 2 * j + 3))) if j + 1 < nb else {}
        dr.block([], length=blk, **nx)
        dr.block([(0, 0)], length=blk, **nx)
    ctrl = q2.bits_config(direct=[SB], second=True)      # the state bit goes the way of a second bit
    period, lead = max(total, nlev * SEG * level) + 6000, 1800            # the last level may end after the window

    def params(n):
        return [n, period, lead, args.seed, 1, woff, 0, 0, 0, 0, 1, woff + 400, 0, g0, g0, g0, g0, td['index'] | tr['index'] << 8 | ro['index'] << 16, 0]

    def drive(c):
        return idle if c['state_bit'] is None else dr

    def emulate(n, c, read, trace=None, bits=None):
        em = top_emu.Q2Emu(d)
        em.tables(td['index'], (dcfg, drive(c)))
        em.tables(tr['index'], (cfg, read))
        em.template(ro['name'], 0, word, 0, nr * 8 - 1, trace=1)
        em.result_bits(*((0, ctrl[1]) if args.dry_fault == 'bits' and bits is None else ctrl))
        em.follow(args.loop, c)
        em.trace_with(trace)
        if bits is not None:                        # what the log says, at the emulator's times
            em._follow_run = lambda windows, R: ([], bits(windows))
        r = em.run_conductor(words, params=params(n), until=n * period + lead + 4000)
        return r

    line_ = dict(per_lsb=2e6 / g0)

    def run(n, c, read, phase=0.0, what='steady'):
        """n rounds with loop settings c: (the last round's log, the drive's pulses, flags)"""
        if board.fake:
            q2.load_tables(td['index'], drive(c))                       # the tables must fit the player's memories
            q2.load_tables(tr['index'], read)
            if what == 'steer' and args.dry_fault != 'off':
                x = closed(c, line_, g0, nr, phase, args.seed)
            else:
                t = np.arange(nr) * 2 + woff
                lv = np.array(levels)[t // (SEG * level)] if what == 'jumps' else np.ones(nr)
                x = Line(args.seed, **line_)(g0 * lv, phase)
            r = emulate(n, c, read, trace=lambda w: x)
            f = r.follow[args.loop][-1]
            u = np.array([(a[1], a[2], a[3], a[4]) for a in f['updates']], dtype=np.int64).reshape(-1, 4)
            if args.dry_fault == 'law' and what == 'steer':
                u[len(u) // 2:, 1] += 1
            log = dict(y=u[:, 0], value=u[:, 1], fired=u[:, 2], state=u[:, 3], fires=f['fires'])
            t = r.tones[td['name']]
            return log, len(t.pulses), [k for k in ('late', 'underrun', 'overlap', 'stale') if any(getattr(r.tones[z['name']].flags, k) for z in (td, tr))]
        q2.load_tables(td['index'], drive(c))       # also clears flags and counts
        q2.load_tables(tr['index'], read)
        q2.ro_template(ro['index'], 0, word, int(round(phase * 2 ** 32)) & 0xFFFFFFFF, nr * 8, trace=True)
        q2.ro_results(ro['index'])
        st = run_program(board, words, params(n), n * period / (d['clocks']['G_MHz'] * 1e6))
        w, s, z = q2.ro_results(ro['index']), q2.player(td['index']).snapshot(), q2.player(tr['index']).snapshot()
        if st['mark'] != 0x80000000 | n or len(w) != n:
            raise Q.Abort('%d results for %d windows (end mark 0x%08X)' % (len(w), n, st['mark']))
        bad = [k for k in ('late', 'underrun', 'overlap', 'stale', 'cmd_lost') if s[k] or z[k]] + ['window ' + k for k in ('late', 'overlap') if any(x[k] for x in w)]
        return q2.follow_log(args.loop), s['pulses'], bad

    def config(**kw):
        c = q2.follow_config(args.loop, ro['index'], args.every, args.tau, TAG, tag_mask=MASK, **kw)
        if board.fake:                               # the image's register block is not simulated: the settings go to the emulator
            c['readout'] = ro['name']
        return c

    nup = (nr - 1) // args.every
    const = dict(player=tr['index'], slot=0, u0=g0, lo=g0, hi=g0)
    late = slice(nup // 4, None)                     # past the filter's start

    def received(phase):
        out = []
        for quad in (False, True):
            c = config(steer=const, quad=quad)
            log, _, bad = run(2, c, steady, phase)
            res.check('open: no flags', not bad, bad, 'none')
            res.check('open: one log entry per %d samples' % args.every, len(log['y']) == nup, len(log['y']), nup)
            out.append(log['y'][late].mean())
            sd = log['y'][late].std()
        return complex(*out), sd
    z0, sd = received(0.0)
    z1, _ = received(0.25)
    sense = 1 if (z1 / z0).imag > 0 else -1          # which way the template's phase turns the trace
    phase = -sense * float(np.angle(z0)) / (2 * np.pi)
    z2, sd = received(phase)
    res.measure('open: received amplitude, phase before and after', [round(abs(z0)), round(np.angle(z0, deg=True), 1), round(np.angle(z2, deg=True), 1)])
    res.measure('open: noise of y', round(float(sd)))
    if abs(z0) < 8 * sd:
        raise Q.Abort('the readout tone does not come back (received %.0f, noise %.0f): connect the DAC to the ADC or raise --amp' % (abs(z0), sd))
    res.check('open: the phase setting turns the trace into I', abs(np.angle(z2, deg=True)) < 5, round(np.angle(z2, deg=True), 2), '< 5 deg')
    y0 = z2.real

    # ---------------------------------------------------------------- steer
    sp, per = int(round(args.target * y0)), y0 / g0  # y per unit of the slot
    for sh in range(28, 0, -1):
        ki = -int(round(args.rate * 4 * 2 ** sh / per))
        if -ki < 1 << 16:
            break
    c = config(steer=dict(player=tr['index'], slot=0, u0=g0, lo=0, hi=int(g0 * 1.02), sp=sp, kp=0, ki=ki, sh=sh), y0=int(y0))
    log, _, bad = run(args.rounds, c, steady, phase, 'steer')
    res.store('steer_y', log['y'])
    res.store('steer_value', log['value'])
    z, want = 0, []
    for y in log['y']:
        z, u = fo.law(c, z, int(y))
        want.append(u)
    n = int(np.sum(np.array(want) != log['value']))
    res.check('steer: every value follows from y by the control law', n == 0 and len(want) == nup, '%d of %d differ' % (n, len(want)), 0)
    tail = log['y'][nup // 2:]
    err = tail.mean() - sp
    res.measure('steer: target, reached', [sp, round(float(tail.mean()))])
    res.check('steer: the received amplitude settles on the target', abs(err) < 0.02 * y0 + 3 * tail.std() / np.sqrt(len(tail) / 4), round(float(err)), 'within 2 % of the open one')
    k = log['value'][nup // 2:].mean() / g0
    res.check('steer: the level played went down with it', abs(k - args.target) < 0.05, round(float(k), 3), '%g +- 0.05' % args.target)
    away = np.abs(log['y'] - sp) > 0.1 * (y0 - sp)
    res.measure('steer: time until 90 % of the step was taken', round((int(np.nonzero(away)[0].max(initial=-1)) + 2) * args.every * 2 / g / 1000, 2), 'us')
    res.check('steer: no flags', not bad, bad, 'none')

    # ---------------------------------------------------------------- answer: the state
    hi_, lo_ = int(0.7 * y0), int(0.5 * y0)
    c = config(answer=dict(high=hi_, low=lo_, state_bit=SB))
    log, npl, bad = run(args.rounds, c, jumps, phase, 'jumps')
    res.store('answer_y', log['y'])
    res.store('answer_state', log['state'])
    wrong = int(np.sum((log['y'] >= hi_) & (log['state'] == 0)) + np.sum((log['y'] <= lo_) & (log['state'] == 1)))
    res.check('answer: every state follows from y by the thresholds', not wrong, wrong, 0)
    ends = [(j + 1) * SEG * level - woff for j in range(nlev - 1)]                  # level changes, G after the window's start
    ups = (np.arange(len(log['y'])) + 1) * args.every * 2                         # each update's sample, G
    flips = [int(u) for u, a, b in zip(ups[1:], log['state'][:-1], log['state'][1:]) if a != b]
    exp = [e for e in ends if 0 < e < 2 * nr]
    dl = [f - e for f, e in zip(flips, exp)]                # (the last jump may come too late in the window)
    ok = len(flips) >= 3 and 0 <= len(exp) - len(flips) <= (exp[-1] > 2 * nr - SEG * level // 2) and all(0 < x < SEG * level // 2 for x in dl)
    res.check('answer: the state follows every jump', ok, '%d changes for %d jumps' % (len(flips), len(exp)), 'equal')
    if dl:
        res.measure('answer: from a jump at the DAC output to the state\'s change (line, demodulation, filter)', [round(x / g) for x in dl], 'ns')
    # the drive's pulses: every round has its own noise, so one more run of one round is compared
    log, npl, bad2 = run(1, c, jumps, phase, 'jumps')
    B = lambda windows: [(2 * (w.A + (j + 1) * args.every) + top_emu.FO_BIT_G, SB, int(s)) for w in windows for j, s in enumerate(log['state'])]    # noqa: E731
    t = emulate(1, c, jumps, bits=B).tones[td['name']]
    res.check('answer: the drive played a pulse in exactly the blocks after a 1', npl == len(t.pulses) and 0 < npl < nb, npl, len(t.pulses))
    res.check('answer: no flags', not bad and not bad2, bad + bad2, 'none')

    # ---------------------------------------------------------------- answer: crossings, with rest
    hold = int(args.hold_us * 1000 * g / 2)
    c = config(answer=dict(high=hi_, low=lo_, bit=0), hold=hold)
    log, _, bad = run(args.rounds, c, jumps, phase, 'jumps')
    f = np.nonzero(log['fired'])[0]
    res.store('fired', log['fired'])
    res.check('crossings: the log and the counter agree', len(f) == log['fires'] > 0, [len(f), log['fires']], 'equal')
    gap = np.diff(f).min(initial=nup) * args.every
    res.check('crossings: the loop rests after each', gap >= hold, int(gap), '>= %d samples' % hold)
    res.check('crossings: no flags', not bad, bad, 'none')
    q2.follow_off()
    q2.bits_config()


if __name__ == '__main__':
    sys.exit(Q.main('q2t26_follow', __doc__, add_args, body))
