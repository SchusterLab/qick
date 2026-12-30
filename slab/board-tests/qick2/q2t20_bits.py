#!/usr/bin/env python3
"""Q2T20 branches on readout results without the conductor: direct bits, second threshold, derived bits, latency.

For images with [player] bits = true (g1-bfg1-branch; slab/notes/qick2-bits.md). Every round plays three readout
pulses with random levels and a window on each; the drive tone runs a block that ends in a decision on their
bits and plays 1, 2, .. pulses to show which way it went. The conductor (s3_bits.hex) only starts blocks and windows and
never reads a result. The PS reads every window's I from the readout's FIFO and works out what each decision
should have been.

  calibrate  one run; the two thresholds are set to the 1/3 and 2/3 points of the measured I. So the test
             needs no cable: with one the bits follow the levels, without one they follow the noise.
  scan       for each kind of decision (the last window's bit; that and its second bit; the parity of three
             windows; majority, any and all of three) the decision moves in steps of 2 G from too early to late,
             --rounds rounds each. Pass: too early raises the stale flag; from the first clean step on every later step is
             clean too, and the drive played exactly the number of pulses the measured I values ask for. The first
             clean step is the feedback latency: from the end of the last window to the start of the
             conditional pulse, both in system time. It must equal the emulator's within --latency-tol.

System time counts at the fabric: the DAC's and ADC's own delays come on top (cable and converters: see
q2t08 and slab/notes/qick2-bits.md). Amplitude --amp for the readout, --play-amp (0.001) for the drive. Limits as q2t01.
Dry run: the program runs on the image's emulator with planted I values; --dry-fault shows that the checks catch
result bits that are off (off), a second threshold that is ignored (second), and 10 G more latency (slow).
"""
import sys

import numpy as np

import q2_harness as Q
import q2t01_tone as T1
from q2t17_stream import setup_env
from q2t18_condstream import need, run_program, xorshift

KINDS = ['last window', 'last window, both thresholds', 'parity of three', 'majority, any, all of three']
BITS = [(2,), (2, 10), (12,), (13, 14, 15)]
NW = 3


def add_args(p):
    p.add_argument('--rounds', type=int, default=300, help='rounds per step (at most 340: the result FIFO)')
    p.add_argument('--steps', type=int, default=16)
    p.add_argument('--freq-r', type=float, default=None, help='readout tone, MHz (required on a board)')
    p.add_argument('--freq-q', type=float, default=1000.0, help='drive tone, MHz (only counts matter)')
    p.add_argument('--amp', type=float, default=Q.DEFAULT_AMP, help='readout: largest level, fraction of full scale')
    p.add_argument('--play-amp', type=float, default=0.001)
    p.add_argument('--window-ns', type=float, default=300.0)
    p.add_argument('--woff-ns', type=float, default=400.0, help='window start after its pulse starts (cable, converters)')
    p.add_argument('--pulse-ns', type=float, default=700.0)
    p.add_argument('--drive-tone', default=None, help="default: the tone named 'drive', else the first of the only drive channel; required with several drive channels")
    p.add_argument('--read-tone', default=None, help='default: the only readout tone, or the last tone of the only channel')
    p.add_argument('--readout', default=None, help='name or index (default: the only one, or the one with the name of the readout tone)')
    p.add_argument('--latency-tol', type=int, default=2, help='G cycles (2: which half of a readout clock the window ends in)')
    p.add_argument('--zone', type=int, default=None, choices=[1, 2])
    p.add_argument('--dac-att', type=float, nargs=2, default=[20.0, 20.0], metavar=('ATT1', 'ATT2'))
    p.add_argument('--adc-att', type=float, default=20.0)
    p.add_argument('--dac-filter', default='bypass')
    p.add_argument('--adc-filter', default='bypass')
    p.add_argument('--seed', type=int, default=20)
    p.add_argument('--dry-rounds', type=int, default=12)
    p.add_argument('--dry-fault', default=None, choices=['off', 'second', 'slow'])


def outcome(kind, c):
    """The decision's index from the classes (thresholds passed: 0, 1, 2) of one round's windows."""
    b = [int(x > 0) for x in c]
    if kind == 0:
        return b[2]
    if kind == 1:
        return b[2] | int(c[2] > 1) << 1
    if kind == 2:
        return sum(b) & 1
    return int(sum(b) >= 2) | int(any(x > 1 for x in c)) << 1 | int(sum(b) == 3) << 2


class Planted:
    """Dry run: I of a window from its level and noise."""

    def __init__(self, par, seed):
        self.rng, x, self.lv = np.random.default_rng(seed), par[3], []
        for _ in range(par[0] * NW):
            x = xorshift(x)
            self.lv.append(par[13 + (x >> 7 & 3)])

    def __call__(self, w):
        I = int(self.lv[w.seq] * 1000 + self.rng.normal(0, 6e5))
        return I, 0, 0


def body(board, args, res):
    from qick.qick2 import top_emu
    from qick.qick2.player_emu import Lookup, Slot, Tables
    q2, d = board.q2, board.desc
    words = need(board, d.get('bits'), 's3_bits.hex', 'wide decision bits ([player] bits)')
    if args.freq_r is None:
        if not board.fake:
            raise Q.Abort('--freq-r is required on a board (the readout tone in MHz)')
        args.freq_r = 1000.0
    g = d['clocks']['G_MHz'] / 1000.0
    td, tr = Q.pick_tones(d, args.drive_tone, args.read_tone)
    ro = Q.pick_readout(d, args.readout, tr['name'])
    board.will_drive([td, tr])
    rounds = args.dry_rounds if board.fake else args.rounds
    if rounds * NW > min(ro['results'], 1023):
        raise Q.Abort('--rounds %d: the result FIFO holds %d windows' % (rounds, ro['results']))
    if not board.fake:
        board.set_dac_card(tr['channel'], args.dac_att[0], args.dac_att[1], T1.filt(args.dac_filter))
        if td['channel'] != tr['channel']:
            board.set_dac_card(td['channel'], args.dac_att[0], args.dac_att[1], T1.filt(args.dac_filter))
        board.set_ro_card(ro['index'], args.adc_att, T1.filt(args.adc_filter))
    board.dac_zone(tr['channel'], [args.freq_r], args.zone)
    if td['channel'] != tr['channel']:
        board.dac_zone(td['channel'], [args.freq_q], None)
    nr, woff_ns, win_ns = Q.fit_readout(board, tr['index'], args.pulse_ns, args.woff_ns, args.window_ns, res)
    woff, win = 2 * int(round(woff_ns * g / 2)), 2 * int(round(win_ns * g / 2))        # G cycles, even
    space = max(nr // 16 + 8, win + 40)
    last = woff + (NW - 1) * space + win                                   # the last window's end
    head = last + 200                                                    # the decision block's length
    setup_env(board, tr['index'], nr)
    setup_env(board, td['index'], 1024)
    rd, dr = Tables(q2.player_cfg(tr['index'])), Tables(q2.player_cfg(td['index']))
    fr = Q.pulse_freq_word(board, tr['index'], args.freq_r)
    for i in range(NW):
        rd.pulse(freq=fr, gain=Slot(i), env=0, dur=nr)
    rd.block([(i, i * space) for i in range(NW)], length=NW * space)
    dr.pulse(freq=Q.pulse_freq_word(board, td['index'], args.freq_q), gain=board.gain_word(args.play_amp), env=0, dur=16)
    for bb in BITS:
        dr.block([], length=head, next=Lookup(bb, tuple(4 + j for j in range(1 << len(bb)))))
    for k in range(8):
        dr.block([(0, 2 * j) for j in range(k + 1)], length=24)              # way k: k + 1 pulses
    q2.load_tables(tr['index'], rd)
    q2.ro_template(ro['index'], 0, q2.ro_word_for(q2.freq_word(args.freq_r)), 0, win * 4, thr=0)
    ctrl = q2.bits_config(direct=[0, 1, 2, 8, 9, 10], second=True,
                          derived=[dict(bits=[0, 1, 2], out=12, parity=True), dict(bits=[0, 1, 2], out=13, at_least=2),
                                   dict(bits=[8, 9, 10], out=14, at_least=1), dict(bits=[0, 1, 2], out=15, at_least=3)])
    top = board.gain_word(args.amp)
    period, lead = max(NW * space, head, 1500) + 600, 1800       # the conductor needs about 1400 G per round (RTL)
    seed = int(np.random.default_rng(args.seed).integers(1, 1 << 31))
    q2.ro_results(ro['index'])

    def params(kind, dec, n, sd):
        """dec: the conditional pulse starts this many G cycles after the last window's end."""
        return [n, period, lead, sd, NW, woff, space, 0, 0, kind, 1, last + dec - head, 0, 0, top // 2, top, top // 2,
                td['index'] | tr['index'] << 8 | ro['index'] << 16, 1]

    def emulate(par, model, thr, slow=0, fault=None):
        em = top_emu.Q2Emu(d)
        em.tables(td['index'], (dr.cfg, dr))
        em.tables(tr['index'], (rd.cfg, rd))
        em.template(ro['name'], 0, 0, 0, win * 4 - 1, thr=thr[0])
        em.threshold2(ro['name'], thr[1] if fault != 'second' else thr[0])
        em.result_bits(0 if fault == 'off' else ctrl[0], ctrl[1])
        em.measure_with(lambda w: (lambda o: (o[0], o[1], int(o[0] >= thr[0])))(model(w)))
        if slow:
            f = em._player_bits
            em._player_bits = lambda *a: [(t + slow, b, v) for t, b, v in f(*a)]
        r = em.run_conductor(words, params=par, until=(par[0] + 1) * period + lead + 4000)
        return r, r.tones[td['name']]

    def run(par, thr):
        """(I of every window, drive pulses, drive's stale flag, other flags)"""
        if board.fake:
            r, t = emulate(par, Planted(par, args.seed + 1), thr, slow=10 * (args.dry_fault == 'slow'), fault=args.dry_fault)
            return [w.I for w in r.windows], len(t.pulses), t.flags.stale, [k for k in ('late', 'underrun', 'overlap') if getattr(t.flags, k)]
        q2.load_tables(td['index'], dr)                                  # also clears its flags and counts
        c = run_program(board, words, par, par[0] * period / (d['clocks']['G_MHz'] * 1e6))
        rr, s = q2.ro_results(ro['index']), q2.player(td['index']).snapshot()
        if c['mark'] != 0x80000000 | par[0] or len(rr) != par[0] * NW:
            raise Q.Abort('%d results for %d windows (end mark 0x%08X)' % (len(rr), par[0] * NW, c['mark']))
        bad = [k for k in ('late', 'underrun', 'overlap', 'cmd_lost') if s[k]] + ['window ' + k for k in ('late', 'overlap') if any(x[k] for x in rr)]
        return [x['I'] for x in rr], s['pulses'], s['stale'], bad

    I, _, _, _ = run(params(0, 150, rounds, seed), (0, 0))
    thr = [int(np.quantile(I, 1 / 3)), int(np.quantile(I, 2 / 3))]
    q2.ro_template(ro['index'], 0, q2.ro_word_for(q2.freq_word(args.freq_r)), 0, win * 4, thr=thr[0])
    q2.threshold2(ro['index'], thr[1])
    res.store('I_calibration', np.array(I))
    res.measure('calibrate: thresholds (1/3 and 2/3 of the measured I)', thr)
    res.check('calibrate: the readout gives different values', thr[1] > thr[0], thr, 'first < second')
    d0 = 44                                                              # the first step: too early for any decision
    for kind, what in enumerate(KINDS):
        lim = None                                                       # the emulator's first clean step
        for k in range(40):
            if not emulate(params(kind, d0 + 2 * k, 1, seed), Planted(params(kind, 0, 1, seed), 1), thr)[1].flags.stale:
                lim = d0 + 2 * k
                break
        rows, wrong = [], 0
        for k in range(args.steps):
            dec = d0 + 2 * k
            I, npl, stale, bad = run(params(kind, dec, rounds, seed + 17 * k + 1000 * kind), thr)
            cl = [int(x >= thr[0]) + int(x >= thr[1]) for x in I]
            ways = [outcome(kind, cl[NW * j:NW * j + NW]) for j in range(rounds)]
            want = sum(w + 1 for w in ways)
            rows.append((dec, bool(stale), int(npl), int(want), len(set(ways))))
            if bad:
                res.check('%s, %d G: no late, lost or overlapping command or window' % (what, dec), False, bad, 'none')
            wrong += not stale and npl != want
        res.store('scan_%d' % kind, np.array([[int(v) for v in x] for x in rows]))
        clean = [x[0] for x in rows if not x[1]]
        first = min(clean, default=None)
        res.check('%s: too early a decision raises the stale flag' % what, rows[0][1], rows[0][1], True)
        res.check('%s: from the first clean step on every step is clean' % what, bool(clean) and clean == [x[0] for x in rows if x[0] >= first],
                  clean, 'no gaps')
        res.check('%s: in every clean step the players went the way the measured I values say' % what, bool(clean) and not wrong,
                  '%d of %d steps wrong' % (wrong, len(clean)), 0)
        if first is not None:
            res.measure('%s: feedback latency, last window end to conditional pulse' % what, '%d G = %.0f ns (emulator %s G)' % (first, first / g, lim))
            res.check('%s: latency as the emulator' % what, lim is not None and abs(first - lim) <= args.latency_tol, first, '%s +- %d' % (lim, args.latency_tol))
            res.check('%s: every way was taken' % what, rows[-1][4] >= (2, 3, 2, 5)[kind] or rounds < 50 and rows[-1][4] > 1, rows[-1][4], '>= %d' % (2, 3, 2, 5)[kind])   # noise near a threshold can add a sixth
    res.check('no derived bit repeated before it was complete', not q2.bits_repeated(), q2.bits_repeated(), 'none')
    q2.bits_config()


if __name__ == '__main__':
    sys.exit(Q.main('q2t20_bits', __doc__, add_args, body))
