#!/usr/bin/env python3
"""Q2T22 active reset of a qubit with the decision in the drive player: 1 to 10 rounds, from g and from e.

For images with [player] bits (g1-bfg1-branch; slab/notes/qick2-bits.md). A round is a readout pulse and a window; the
window's bit (I >= threshold: the qubit is in e) goes straight to the drive player, whose running block ends in a decision on
it: pi pulse or none. The conductor (sw/s3_rounds.c) starts blocks and windows at fixed times and never reads a result.

  calibrate  shots prepared in g and in e with one readout: the template phase that puts e - g on +I, then the threshold where
             two Gaussians fitted to both histograms are equal. Assignment errors and separation are reported.
  reset      rows in random order in every pass: prepared in g or e; no round, or 1 .. --rounds rounds; each with the reset on and
             off (off: the same readouts at the same times, without the decision). Then the final single-shot readout.

The conditional pulse starts at the larger of the window's end + --latency-g (the image needs 54 G = 100 ns, measured) and the
readout pulse's end + --ringdown-ns (the resonator must empty before the pi pulse). Both times are printed.
A run (at most 1000 results) must have no late, stale, underrun or lost flag, every window at its time, every bit equal to
I >= threshold, and exactly as many drive pulses as preparations plus 1-bits in rounds with the reset on: that shows that every
decision went the way its own measurement says. Else it is not used and the test fails.

Result per row, for the final readout: the fraction of shots above the threshold, and the excited fraction: the weight of
the e Gaussian in a two-Gaussian fit with the calibrated centres and widths (free of the overlap of the two; a decay
inside the window still counts partly as g). Errors: counting statistics.
Pass: from e, one round leaves less than half of what is left without reset; from g, no number of rounds leaves
more than without reset.

Amplitudes: no limit unless --max-amp (both tones) or --max-amp-r (readout) sets one. Dry run: a simulated qubit (T1, thermal population, pi
error, noisy readout) follows the decisions of the tables; the emulator runs the conductor program and the tables on some of
those results and must play the same pulses. The planted fraction must come back. --dry-fault inverted (threshold) | missing (the
conditional pulse) | ways (the two ways of the decision swapped in the player) | forget (--history without its memory).

--ef-freq F (MHz): what limits the reset? Instead of the rows above, every readout of every shot is kept, in these rows:
  populations  no reset, pulses before one readout: none, ge, ef ge, ge ef ge give g, e and f at rest (q2_levels.py), and
               their sum shows misreads; ge ef prepares f: where its cloud lies.
  off          --rounds readouts and the last one, from g and from e, no pulses: transitions that the readout drives, and whether
               a wrong answer repeats (f does, a misread does not).
  ge           the reset above, from g, e and f.
  ge+ef        after a 1, pi ge and then pi ef: e goes to g, f to e, and the next round takes it to g.
  ge+ef+fh     with --fh-freq: also pi fh; levels above f that no pulse moves stay behind otherwise (h: the third excited state).
  ge after 0   with --history: after a 1 that follows a 0 only pi ge, else all pulses. All pulses in a row take a g that was read as e
               to the highest level, and it needs a round per level to come back; after a 0 such a misread (or a fresh e) is likelier
               than f. The player remembers the last bit by the block it is in; no conductor code.
Each with the threshold moved towards e by every --thr-sigma (standard deviations of the clouds): a higher one flips g less
often, and what it leaves in e the next round finds. The fit is the likelihood of every pattern of bits: populations at
rest, misreads, transitions per readout pulse up and down, pulse errors. Printed: the reset's leftover split into these, and
the leftover for every kind, threshold and number of rounds. --ef-amp: pi amplitude at F (default --pi-amp / sqrt 2). The
--fake-shelf, -misread, -up, -down, -cond-error and -ef-error of the dry run plant each mechanism; they must come back.
"""
import sys
import time

import numpy as np

import q2_fit as F
import q2_harness as Q
import q2_levels as LV
import q2_qubit as QQ
import q2_shots as S1
from q2_levels import excited_weight

FINAL = 15                                   # result bit of the final readout (no decision reads it)
MOST = 10                                    # rounds


def add_args(p):
    QQ.add_common(p, period_us=4500.0)
    for a in p._actions:
        if a.dest in ('reps', 'presum', 'shift', 'emulate', 'emulate_max_cycles'):
            a.help = '(not used)'
    S1.add_args(p, 8.0)
    p.add_argument('--drag-ns', type=float, default=0.0, help='DRAG of the pi pulse: Q = this x dI/dt')
    p.add_argument('--rounds', type=int, default=4, help='up to this many reset rounds (1 .. %d)' % MOST)
    p.add_argument('--history', action='store_true', help='with --ef-freq: also the reset that gives only the ge pulse after a 1 that follows a 0')
    p.add_argument('--shots', type=int, default=2000, help='shots per row')
    p.add_argument('--shots-cal', type=int, default=2000, help='calibration: shots per state')
    p.add_argument('--latency-g', type=int, default=60, help='conditional pulse this many G cycles after the end of the window, or later')
    p.add_argument('--ringdown-ns', type=float, default=400.0, help='conditional pulse this long after the end of the readout pulse, or later')
    p.add_argument('--seed', type=int, default=22)
    p.add_argument('--ef-freq', type=float, default=None, help='e-f frequency, MHz: find what limits the reset')
    p.add_argument('--ef-amp', type=float, default=None, help='amplitude of the ef pi pulse (default --pi-amp / sqrt 2)')
    p.add_argument('--fh-freq', type=float, default=None, help='with --ef-freq: f-h frequency, MHz: a third pulse, and a fourth level in the analysis')
    p.add_argument('--fh-amp', type=float, default=None, help='amplitude of the fh pi pulse (default --ef-amp); q2t24_ef measures it')
    p.add_argument('--hi-freq', type=float, default=None, help='with --fh-freq: frequency from h to the next level (i), MHz; q2t24_ef measures it, q2t25_until uses it')
    p.add_argument('--hi-amp', type=float, default=None, help='amplitude of that pi pulse (default --fh-amp x 0.9)')
    p.add_argument('--thr-sigma', type=float, nargs='+', default=[0.0, 0.5], help='with --ef-freq: thresholds, moved towards e by this many standard deviations')
    p.add_argument('--t1-us', type=float, default=250.0, help='T1, for the fit of --ef-freq')
    p.add_argument('--tf-us', type=float, default=None, help='lifetime of f (default T1 / 2)')
    p.add_argument('--fake-f-shift', type=float, nargs=2, default=[0.0, 0.0], help='dry run: the f cloud lies this far from the e cloud (along g to e, across), standard deviations')
    p.add_argument('--fake-h', type=float, default=0.0, help='h (third excited state) population at rest')
    p.add_argument('--fake-shelf', type=float, default=0.0, help='f population at rest')
    p.add_argument('--fake-misread', type=float, default=0.0, help='g read as e without a change of state')
    p.add_argument('--fake-up', type=float, default=0.0, help='g -> e in one readout pulse')
    p.add_argument('--fake-down', type=float, default=0.0, help='e -> g in one readout pulse')
    p.add_argument('--fake-cond-error', type=float, default=0.0, help='error of the conditional ge pulse, on top of --fake-pi-error')
    p.add_argument('--fake-ef-error', type=float, default=0.01)
    p.add_argument('--fake-t1-us', type=float, default=250.0)
    p.add_argument('--fake-thermal', type=float, default=0.1)
    p.add_argument('--fake-pi-error', type=float, default=0.01)
    p.add_argument('--fake-separation', type=float, default=4.0, help='dry run: centres of g and e apart, in standard deviations')
    p.add_argument('--dry-fault', default=None, choices=['inverted', 'missing', 'ways', 'forget'])


def even(x):
    return 2 * int(np.ceil(x / 2))


TAILS = list(LV.TAILS)                       # a row's 'prep' is an index into these: none, ge, then those with ef pulses
POLICY = ((), ('ge',), ('ge', 'ef'), ('ge', 'ef', 'fh'))         # a row's 'on': the pulses after a 1
HISTORY = 4                                  # 'on': ge alone after a 1 that follows a 0; else all pulses


def policy(on, fh):
    """(pulses after a 1, pulses after a 1 that follows a 0)."""
    a = POLICY[on] if on < HISTORY else POLICY[3 if fh else 2]
    return a, ('ge',) if on == HISTORY else a


def drive_tables(board, st, rounds, decide, rspace, drag, fault=None, ef=None, fh=None, history=False):
    """Pulse 0: pi, 1: pi ef. Block k - 1 (k = 1 .. rounds): the decision with k rounds to go; then its two ways; with ef (frequency
    word, amplitude) the same for ge+ef; then the preparations. ``first``: {on: first block}, ``prep``: {prep: block}.
    ``history``: two chains of decisions, one after a 1 (and at the start), the other (``rounds`` blocks further) after a 0: the
    player remembers the last bit by the block it is in."""
    from qick.qick2.player_emu import Fixed, Lookup, Stop, Tables
    e = QQ.drag_env(st.args.sigma_ns, st.fs, drag)
    st.check_drive_len(len(e), 'the pi pulse')
    if np.abs(e.imag).max() > 32767:
        raise Q.Abort('--drag-ns: the quadrature part is beyond full scale')
    board.q2.load_envelope(st.t_drv['index'], np.round(e.real).astype(int), np.round(e.imag).astype(int))
    tb = Tables(board.q2.player_cfg(st.t_drv['index']))
    tb.pulse(freq=st.fw_q, gain=board.gain_word(st.pi_amp), env=0, dur=len(e))
    n = len(e) // 16
    if ef:
        tb.pulse(freq=ef[0], gain=board.gain_word(ef[1]), env=0, dur=len(e))
    if fh:
        tb.pulse(freq=fh[0], gain=board.gain_word(fh[1]), env=0, dur=len(e))
    tb.first, tb.prep = {}, {}
    seq = lambda names: [(('ge', 'ef', 'fh').index(x), i * (n + 2)) for i, x in enumerate(names)]                      # noqa: E731
    for on in (1, 2, 3) if fh else (1, 2) if ef else (1,):
        b = tb.first[on] = len(tb.blocks)
        for k in range(rounds):
            idle, flip = b + rounds + 2 * k, b + rounds + 2 * k + 1
            tb.block([], length=decide, next=Lookup((k,), (flip, idle) if fault == 'ways' else (idle, flip)))
        for k in range(rounds):
            nx = Fixed(b + k - 1) if k else Stop()
            tb.block([], length=rspace - decide, next=nx)
            tb.block([] if fault == 'missing' else seq(POLICY[on]), length=rspace - decide, next=nx)
    if history:
        b = tb.first[HISTORY] = len(tb.blocks)
        for c in (0, 1):
            for k in range(rounds):
                tb.block([], length=decide, next=Lookup((k,), (b + 2 * rounds + 3 * k, b + 2 * rounds + 3 * k + 1 + c)))
        full, one = policy(HISTORY, fh)
        for k in range(rounds):
            on_, off = (Fixed(b + k - 1), Fixed(b + rounds + k - 1)) if k else (Stop(), Stop())
            tb.block([], length=rspace - decide, next=off)
            tb.block(seq(full), length=rspace - decide, next=on_)
            tb.block(seq(full if fault == 'forget' else one), length=rspace - decide, next=on_)
    for i, names in enumerate(LV.TAILS.values()):
        if i == 1 or ef and i and ('fh' not in names or fh):                             # all end at the same time
            tb.prep[i] = tb.block([(x, t + (3 - len(names)) * (n + 2) * bool(ef)) for x, t in seq(names)], length=(3 if ef else 1) * (n + 2))
    return tb


def follow(tb, block, bits):
    """The tables' own answer: (start time from the start of ``block``, pulse) of the drive pulses, for these result bits."""
    from qick.qick2.player_emu import Fixed, Lookup
    t, out = 0, []
    while True:
        b = tb.blocks[block]
        out += [(t + e.dt, e.pulse) for e in tb.sched[b.start:b.start + b.n]]
        t += b.len
        if isinstance(b.next, Fixed):
            block = b.next.b
        elif isinstance(b.next, Lookup):
            block = b.next.tgt[sum(int(bits[i]) << j for j, i in enumerate(b.next.bits))]
        else:
            return out


class FakeQubit:
    """Three levels (f only with --fake-shelf or ef pulses), measured and flipped as the tables say. ``shot``: (true state at the
    final window, I + jQ of each window)."""

    def __init__(self, args, st, tb, tpre, rspace):
        self.rng, self.a, self.tb = np.random.default_rng(args.seed + 5), args, tb
        self.tpre, self.rspace, self.woff, self.win, self.read_g = tpre, rspace, st.woff, st.nsamp // 4, st.nr // 16
        us, a = 1000 * st.g, args
        g = 1 - a.fake_thermal - a.fake_shelf - a.fake_h
        self.rest = np.cumsum([g, a.fake_thermal] + ([a.fake_shelf] if a.fake_h else []))
        down = 1 / (a.fake_t1_us * us) / (1 + a.fake_thermal / g)
        fd = 2 / (a.fake_t1_us * us)
        # per G cycle, in each state: (to the next lower, to the next higher); the second pair during a readout pulse
        self.rate = np.array([(0, down * a.fake_thermal / g), (down, fd * a.fake_shelf / max(a.fake_thermal, 1e-9)), (fd, 1.5 * fd * a.fake_h / max(a.fake_shelf, 1e-9)), (1.5 * fd, 0)])
        self.at = (0.0, 1.0) + (1.0 + complex(*a.fake_f_shift) / a.fake_separation if any(a.fake_f_shift) else 1.0,) * 2        # the clouds of g, e, f
        self.extra = np.array([(0, a.fake_up), (a.fake_down, 0), (0, 0), (0, 0)]) / self.read_g
        if a.fake_h:                              # the readout drives the whole ladder
            self.extra = np.array([(j * a.fake_down, (j + 1) * a.fake_up * (j < 3)) for j in range(4)]) / self.read_g

    def relax(self, s, t0, t1, reads=()):
        """From t0 to t1; ``reads``: starts of the readout pulses."""
        on = sum(max(0, min(t1, r + self.read_g) - max(t0, r)) for r in reads)
        lo, up = self.rate[s] * (t1 - t0) + self.extra[s] * on
        if self.rng.random() < 1 - np.exp(-lo - up):
            return s - 1 if self.rng.random() * (lo + up) < lo else s + 1
        return s

    def pulse(self, s, x, cond):
        bad = self.a.fake_ef_error if x else self.a.fake_pi_error + (self.a.fake_cond_error if cond else 0)
        return s if self.rng.random() < bad else {0: (1, 0, 2, 3), 1: (0, 2, 1, 3), 2: (0, 1, 3, 2)}[x][s]

    def shot(self, r, bit_of):
        rng, n = self.rng, r['rounds']
        s = int(np.searchsorted(self.rest, rng.random()))
        reads = [self.tpre + j * self.rspace for j in range(n + 1)]
        ev = [(p, 'pi', x) for p, x in follow(self.tb, self.tb.prep[r['prep']], {})] if r['prep'] else []
        z, bits, t = [], {}, 0
        for j in range(n + 1):
            w = reads[j] + self.woff
            ev.append((w, 'read', 0))
            if r['on'] and j < n:                      # which pulses follow depends on this window's bit
                ev.append((w + self.win, 'decide', 0))
            for te, what, x in ev:
                s, t = self.relax(s, t, te, reads), te
                if what == 'pi':
                    s = self.pulse(s, x, False)
                elif what == 'read':
                    true, end = s, self.relax(s, te, te + self.win, reads)
                    v = self.at[s]
                    if self.at[end] != self.at[s]:                            # it changed inside the window
                        v += (self.at[end] - v) * rng.random()
                    if s == 0 and rng.random() < self.a.fake_misread:
                        v = 1.0
                    s, t = end, te + self.win
                    z.append(complex(S1.fake_blobs(rng, v, self.a.fake_separation)))
                    bits[n - 1 - j if j < n else FINAL] = bit_of(z[-1])
                else:
                    k = n - 1 - j
                    chain = self.a.rounds if r['on'] == HISTORY and j and not bits[k + 1] else 0
                    for p, x in follow(self.tb, self.tb.first[r['on']] + chain + k, {i: bits.get(i, 0) for i in range(k + 1)}):
                        if p < self.rspace:            # before the next round's window
                            s, t = self.relax(s, t, reads[j] + p, reads), reads[j] + p
                            s = self.pulse(s, x, True)
            ev = []
        return true, z, bits


class Test:
    def __init__(self, board, args, res, long_read=False):
        self.board, self.args, self.res = board, args, res
        self.st = st = QQ.Setup(board, args, res, need_avg=False, long_read=long_read)
        self.words = S1.program(board, args, res, 's3_rounds')
        q2, g = board.q2, st.g
        st.nsamp = 8 * int(round(args.window_ns * st.fs_adc / 8000.0))
        self.wend = st.woff + st.nsamp // 4                                    # after the readout's start, G
        read_g = st.nr // 16
        self.decide = even(max(self.wend + args.latency_g, read_g + args.ringdown_ns * g))
        pi_g = len(QQ.gauss_env(args.sigma_ns, st.fs)) // 16
        self.ef = (board.q2.freq_word(args.ef_freq), args.ef_amp or args.pi_amp / np.sqrt(2)) if args.ef_freq else None
        self.fh = (board.q2.freq_word(args.fh_freq), args.fh_amp or self.ef[1]) if args.fh_freq else None
        self.hi = (board.q2.freq_word(args.hi_freq), args.hi_amp or 0.9 * self.fh[1]) if args.hi_freq else None
        self.tpre = even((3 * (pi_g + 2) if self.ef else pi_g) + st.gap)
        self.rspace = even(self.decide + ((3 if self.fh else 2) * (pi_g + 2) if self.ef else pi_g) + st.gap)
        self.lead, self.relax = 2500, 2 * int(round(args.period_us * 1000 * g / 2))
        self.rspace = max(self.rspace, even(max(self.wend, read_g) + 8), 1000)       # the conductor needs 1000 G for a round
        if self.relax < max(self.wend, read_g) + self.lead + 2000:
            raise Q.Abort('--period-us is too short for the readout')
        self.latency = self.decide - self.wend
        res.measure('window end to conditional pulse, used', [self.latency, round(self.latency / g, 1)], 'G, ns')
        res.measure('readout pulse end to conditional pulse', round((self.decide - read_g) / g, 1), 'ns')
        res.measure('one round', round(self.rspace / g, 1), 'ns')
        getattr(res, 'say', print)('  the conditional pulse starts %d G = %.0f ns after the end of the window, %.0f ns after the readout pulse; a round takes %.0f ns' % (
            self.latency, self.latency / g, (self.decide - read_g) / g, self.rspace / g))
        self.fault = args.dry_fault if board.fake else None
        self.drv = drive_tables(board, st, args.rounds, self.decide, self.rspace, args.drag_ns, self.fault, self.ef, self.fh, args.history)
        self.plain = drive_tables(board, st, args.rounds, self.decide, self.rspace, args.drag_ns, ef=self.ef, fh=self.fh, history=args.history)       # without a planted fault
        self.read = S1.readout_tables(board, st)
        self.phase, self.thr = 0, (1 << 47) - 1
        self.template()
        self.ctrl = q2.bits_config(direct=list(range(args.rounds)))
        S1.clean_start(board, res, st.ro['index'])
        self.run = S1.Runner(board, args, res, st, self.words, [(st.t_drv['index'], self.drv, (), None), (st.t_read['index'], self.read, (), None)])
        self.fake = FakeQubit(args, st, self.drv, self.tpre, self.rspace) if board.fake else None
        self.emulated = False

    def template(self):
        self.board.q2.ro_template(self.st.ro['index'], 0, self.st.pinc, self.phase, self.st.nsamp, thr=self.thr)

    def bit(self, z):
        """Dry run: the readout's bit."""
        return int((z.real < self.thr) if self.fault == 'inverted' and self.thr < 1 << 46 else (z.real >= self.thr))

    def params(self, rows, n, relax=None):
        st = self.st
        return [n, relax or self.relax, self.lead, st.woff, st.t_drv['index'], st.t_read['index'], st.ro['target'], 0, 0, 0,
                self.tpre, self.rspace, len(rows), 0] + [0] * 10 + [self.row_word(r) for r in rows]

    def row_word(self, r):
        w = int(r['prep'] > 0) | int(r['on'] > 0) << 1 | r['rounds'] << 4
        return w | (self.drv.prep[r['prep']] << 8 if r['prep'] else 0) | (self.drv.first[r['on']] + r['rounds'] - 1 << 16 if r['on'] and r['rounds'] else 0)

    def windows(self, rows, n, relax):
        """Every window of a run: (shot, row, round, tag, time after the first shot's start)."""
        out, t = [], 0
        for s in range(n):
            p = s % len(rows)
            k = rows[p]['rounds']
            for j in range(k + 1):
                tag = (0x8000 | FINAL if j == k else 0x4000 | (k - 1 - j)) | j << 9 | p << 4
                out.append((s, p, j, tag, t + self.tpre + j * self.rspace + self.st.woff))
            t += self.tpre + k * self.rspace + relax
        return out

    def drive_pulses(self, rows, n, bits, tables):
        """How many pulses the drive plays, and when (after the first shot's start), given every window's bit."""
        out, t, i = [], 0, 0
        for s in range(n):
            r = rows[s % len(rows)]
            k = r['rounds']
            if r['prep']:
                out += [t + x for x, _ in follow(tables, tables.prep[r['prep']], {})]
            if r['on'] and k:
                out += [t + self.tpre + x for x, _ in follow(tables, tables.first[r['on']] + k - 1, {k - 1 - j: bits[i + j] for j in range(k)})]
            i += k + 1
            t += self.tpre + k * self.rspace + self.relax
        return out

    def play(self, rows, passes, name):
        """(I + jQ per window, row, round, shot), or None after a fault; in the dry run also the true final states."""
        n = passes * len(rows)
        w = self.windows(rows, n, self.relax)
        t = np.array([x[4] for x in w])
        plan = dict(tag=[x[3] for x in w], t=t - t[0], seconds=float(t[-1] + self.relax) / (self.st.g * 1e9), read=len(w) * self.st.pieces,
                    drive=lambda rr: len(self.drive_pulses(rows, n, [x['bit'] for x in rr], self.plain)))
        true = []
        if self.board.fake:
            rr = []
            for s in range(n):
                f, z, _ = self.fake.shot(rows[s % len(rows)], self.bit_turned)
                true.append(f)
                rr += [v * np.exp(-2j * np.pi * self.phase / 2 ** 32) for v in z]
            rr = [dict(tag=x[3], A=x[4] // 2, I=v.real, Q=v.imag, bit=self.bit(v), late=0, overlap=0) for x, v in zip(w, rr)]
            if not self.emulated and any(r['on'] for r in rows):
                self.emulate(rows, rr[:sum(r['rounds'] + 1 for r in rows)])
            pulses = len(self.drive_pulses(rows, n, [x['bit'] for x in rr], self.drv))
            snap = {self.st.t_drv['index']: dict(pulses=pulses), self.st.t_read['index']: dict(pulses=len(w) * self.st.pieces)}
            rr = self.run.judge([n], plan, name, S1.END | n, rr, snap, [])
        else:
            rr = self.run.play(self.params(rows, n), plan, name)
        if rr is None:
            return None
        z = np.array([complex(x['I'], x['Q']) for x in rr])
        odd = sum(x['bit'] != int(x['I'] >= self.thr) for x in rr)
        if odd:
            self.run.bad.append(name)
            self.res.check('%s: every bit is I >= threshold' % name, False, '%d of %d are not' % (odd, len(rr)), 0)
        a = np.array([x[:3] for x in w])
        return dict(z=z, shot=a[:, 0], row=a[:, 1], round=a[:, 2], true=np.array(true))

    def bit_turned(self, z):
        return self.bit(z * np.exp(-2j * np.pi * self.phase / 2 ** 32))

    def emulate(self, rows, rr):
        """One pass on the image's emulator with these results: the drive's pulses must be those the bits ask for."""
        from qick.qick2 import top_emu
        st, d, self.emulated = self.st, self.board.desc, True
        n, relax = len(rows), even(max(self.wend, st.nr // 16) + self.lead + 3000)

        def run(tb, par, model):
            em = top_emu.Q2Emu(d)
            em.tables(st.t_drv['index'], (tb.cfg, tb))
            em.tables(st.t_read['index'], (self.read.cfg, self.read))
            em.template(st.ro['name'], 0, 0, 0, st.nsamp - 1, thr=self.thr)
            em.result_bits(*self.ctrl)
            em.measure_with(model)
            until = sum(self.tpre + r['rounds'] * self.rspace + relax for r in rows) + self.lead + 5000
            return em.run_conductor(self.words, params=par, until=until, max_instr=30_000_000)
        r = run(self.drv, self.params(rows, n, relax), lambda w: (rr[w.seq]['I'], rr[w.seq]['Q'], rr[w.seq]['bit']))
        keep, self.relax = self.relax, relax
        want = self.drive_pulses(rows, n, [x['bit'] for x in rr], self.drv)
        self.relax = keep
        tr, off = r.tones[st.t_drv['name']], d['timing']['player_time_offset']
        got = [e.t + tr.t0 - off - r.marks[0] for e in tr.pulses]
        self.res.check('emulator: one shot of each of %d rows plays the pulses that the bits ask for, at their times' % n, got == want, len(got), len(want))
        w = self.windows(rows, n, relax)
        self.res.check('emulator: every window at its time, with its tag', [(x.T - r.marks[0], x.tag) for x in r.windows] == [(x[4], x[3]) for x in w]
                       and r.marks[-1] == S1.END | n, len(r.windows), len(w))
        self.res.check('emulator: no late, stale, underrun or overlap flag', not any(any(f.values()) for f in r.flags.values()), r.flags, 'none')
        if not any(r['on'] for r in rows):                              # no decision in these rows
            return
        one = [dict(prep=0, on=1, rounds=1)]
        for lat in range(40, 100, 2):                                   # the earliest decision that is not stale
            tb = drive_tables(self.board, st, 1, self.wend + lat, self.rspace + 100, 0.0)
            if not run(tb, self.params(one, 1, relax), lambda w: (0, 0, 1)).flags[st.t_drv['name']]['stale']:
                break
        self.res.measure('emulator: shortest window end to conditional pulse', [lat, round(lat / st.g, 1)], 'G, ns')
        self.res.check('the latency used is one the image can make', self.latency >= lat, self.latency, '>= %d G' % lat)


def calibrate(t):
    """Template phase and threshold from shots prepared in g and e. The Gaussians' (centres, widths)."""
    res, args = t.res, t.args
    rows = [dict(prep=0, on=0, rounds=0), dict(prep=1, on=0, rounds=0)]

    def take(shots, name):
        z = [[], []]
        left = shots
        while left > 0:
            o = t.play(rows, min(left, 480), name)
            if o is None:
                raise Q.Abort('the calibration run had a fault')
            for k in (0, 1):
                z[k].append(o['z'][o['row'] == k])
            left -= 480
        return [np.concatenate(x) for x in z]
    z = take(480, 'calibration, angle')
    angle = float(np.angle(z[1].mean() - z[0].mean()))
    for sign in (1, -1):
        t.phase = QQ.turns(np.degrees(sign * angle))
        t.template()
        z = take(args.shots_cal, 'calibration')
        left = float(np.degrees(np.angle(z[1].mean() - z[0].mean())))
        if abs(left) <= 15:
            break
    res.check('calibration: the template phase puts e - g on +I', abs(left) <= 15, round(left, 1), 'within 15 deg')
    res.store('cal_g_I', z[0].real)
    res.store('cal_e_I', z[1].real)
    h = F.gauss2_hist(z[0].real, z[1].real)
    print('  ' + h['summary'])
    res.measure('calibration: fit', F.jsonable(h))
    if not res.check('calibration: the states are at least 2 sigma apart', h['ok'] and h['significant'], h['summary'], '>= 2'):
        raise Q.Abort('no threshold: %s' % h['summary'])
    p = {k: v[0] for k, v in h['params'].items()}
    res.check('calibration: e lies above g', p['mu_e'] > p['mu_g'], None, 'mu_e > mu_g')
    t.thr = int(round(p['threshold']))
    t.template()
    print('  RESULT threshold %d; g above it %.4f, e below it %.4f; overlap error %.4f; excited fraction prepared in g %.4f, in e %.4f' % (
        t.thr, p['err_g'], p['err_e'], p['overlap_error'], p['w_e_given_g'], 1 - p['w_g_given_e']))
    res.measure('calibration: threshold', t.thr)

    def draw(ax):
        b = np.linspace(min(z[0].real.min(), z[1].real.min()), max(z[0].real.max(), z[1].real.max()), 80)
        ax.hist(z[0].real, b, alpha=0.5, label='prepared g')
        ax.hist(z[1].real, b, alpha=0.5, label='prepared e')
        ax.axvline(t.thr, color='k', ls=':')
        ax.set_xlabel('I')
        ax.legend(fontsize=7)
    res.plot(draw)
    return (p['mu_g'], p['mu_e']), (p['sigma_g'], p['sigma_e'])


def mechanisms(t, gauss):
    """--ef-freq: every bit of every round, and what the reset's leftover is made of."""
    args, res, board, st = t.args, t.res, t.board, t.st
    n, thr0 = args.rounds, t.thr
    rows = [dict(prep=p, on=0, rounds=0) for p in range(5)] + [dict(prep=p, on=0, rounds=n) for p in (0, 1)] + \
        [dict(prep=p, on=on, rounds=n) for on in (1, 2) for p in (0, 1, 4)]
    if t.fh:                                      # behind the others: their numbers stay
        rows += [dict(prep=5, on=0, rounds=0)] + [dict(prep=p, on=3, rounds=n) for p in (0, 1, 4)]
    if args.history:
        rows += [dict(prep=p, on=HISTORY, rounds=n) for p in (0, 1, 4)]
    name = lambda r: '%s, prepared %s' % (('no reset', 'reset ge', 'reset ge+ef', 'reset ge+ef+fh', 'reset ge after 0, else all')[r['on']], ('rest', 'ge', 'ef ge', 'ge ef ge', 'ge ef', 'fh ef ge')[r['prep']])   # noqa: E731
    thrs = [int(round(thr0 + x * np.mean(gauss[1]))) for x in args.thr_sigma]
    if len(set(thrs)) != len(thrs) or max(np.abs(args.thr_sigma)) > 1.5:
        raise Q.Abort('--thr-sigma: different ones, within 1.5')
    passes = min(1000, st.ro.get('results', 1024) - 24) // sum(r['rounds'] + 1 for r in rows)
    nrun = -(-args.shots // passes) * len(thrs)
    secs = nrun * passes * sum(t.tpre + r['rounds'] * t.rspace + t.relax for r in rows) / (st.g * 1e9)
    print('  %d rows at %d thresholds, %d runs of %d passes, about %.0f s of play' % (len(rows), len(thrs), nrun, passes, secs))
    rng, parts = np.random.default_rng(args.seed), []
    for k in range(nrun):
        if t.run.out_of_time():
            res.note('stopped after %d of %d runs: --max-min %.1f' % (k, nrun, args.max_min))
            break
        o, h = rng.permutation(len(rows)), k % len(thrs)
        t.thr = thrs[h]
        t.template()
        y = t.play([rows[i] for i in o], passes, 'run %d of %d' % (k + 1, nrun))
        if y is not None:
            m = len(y['z'])
            parts.append(np.stack([np.full(m, k), y['shot'], o[y['row']], y['round'], np.full(m, h), y['z'].real, y['z'].imag]))
        if k % 20 == 0 or k == nrun - 1:
            print('  run %d of %d, %.0f s' % (k + 1, nrun, time.time() - t.run.t0))
    t.run.finish()
    if not parts:
        res.note('no run without a fault: nothing to analyse')
        return
    run, shot, row, rnd, h, x, y = np.concatenate(parts, axis=1)
    for nm, v in (('run', run), ('shot', shot), ('row', row), ('round', rnd), ('threshold', h)):
        res.store('window_' + nm, v.astype(int))
    res.store('window_I', x)
    res.store('window_Q', y)
    res.measure('rows', [dict(r, name=name(r)) for r in rows])
    res.measure('thresholds', thrs)
    # the clouds again, from all windows of the run: the calibration's few shots leave an error that would pass for misreads
    on = np.array([r['on'] for r in rows])[row.astype(int)]
    c = F.gauss2_hist(x[(on > 0) & (rnd > 0) & (row != 9)], x[np.isin(row, (1, 4, 6, 8, 11)) & (rnd == 0)])
    if c['ok']:
        q = {k: v[0] for k, v in c['params'].items()}
        gauss = (q['mu_g'], q['mu_e']), (q['sigma_g'], q['sigma_e'])
        res.measure('clouds from all windows', F.jsonable(c))

    w = [LV.excited_weight(x[row == i], *gauss) for i in range(5)]
    pop = LV.populations(*zip(*w[:4]))
    print('  e cloud, one readout after: ' + ', '.join('%s %.4f+-%.4f' % (a, *b) for a, b in zip(TAILS, w)))
    print('  RESULT populations at rest: g %.4f+-%.4f, e %.4f+-%.4f, f %.4f+-%.4f; misread g as e %.4f+-%.4f; ef pulse error %.3f+-%.3f' % (
        pop['g'], pop['dg'], pop['e'], pop['de'], pop['f'], pop['df'], 1 - pop['total'], pop['dtotal'], pop['x'], pop['dx']))
    res.measure('populations at rest from the tails', pop)
    f_weight = w[4][0]
    if t.fh:
        a, da = LV.excited_weight(x[row == 13], *gauss)
        print('  RESULT h at rest: about %.4f+-%.4f (g cloud after fh ef ge, which also moves the errors of three pulses there)' % (1 - a, da))
        res.measure('g cloud after fh ef ge', [1 - a, da])
    print('  prepared f: e cloud %.4f; mean I %+.2f, Q %+.2f sigma from the prepared e' % (f_weight, *(
        (v[row == 4].mean() - v[row == 1].mean()) / np.mean(gauss[1]) for v in (x, y))))

    us = 1000 * st.g
    read = st.nr // 16
    model = LV.Rounds(*gauss, args.t1_us, args.tf_us or args.t1_us / 2, st.woff / us, st.nsamp / 4 / us, max(read - t.wend, 0) / us,
                      (t.decide - max(read, t.wend)) / us, (t.rspace - t.decide) / us)
    rule = lambda on: dict(zip(('policy', 'after0'), policy(on, t.fh))) if on else dict(policy=None)       # noqa: E731
    data = []
    for hh in range(len(thrs)):
        for i, r in enumerate(rows):
            b = (x[(row == i) & (h == hh)] >= thrs[hh]).reshape(-1, r['rounds'] + 1)
            if len(b):
                code = b @ (1 << np.arange(r['rounds'], -1, -1))
                data.append((dict(tail=LV.TAILS[TAILS[r['prep']]], **rule(r['on']), rounds=r['rounds']), thrs[hh],
                             np.bincount(code, minlength=2 << r['rounds'])))
    start = dict(e=max(pop['e'], 0.02), f=max(pop['f'], 0.02), misread=0.02, g_to_e=0.01, e_to_g=0.01, pi_error=0.01, pi_error_reset=0.01, ef_error=0.02)
    if t.fh:
        start.update(h=min(max(1 - a, 0.01), 0.1), fh_error=0.02)
    fit, chi2, dof = model.fit(data, start)
    print('  fit of every pattern of bits: chi2 %.0f for %d degrees of freedom' % (chi2, dof))
    for k, v in fit.items():
        print('    %-46s %.4f +- %.4f' % (LV.TEXT[k], *v))
    res.measure('fit', dict(fit, chi2=chi2, dof=dof))
    res.check('the fit describes the patterns of bits', chi2 < 2 * max(dof, 1), '%.0f / %d' % (chi2, dof), 'chi2 per degree < 2', required=False)
    p = {k: v[0] for k, v in fit.items()}
    left, parts = model.budget(p, ('ge',), 1, thr0)
    print('  RESULT leftover of the plain reset, one round from rest: %.4f; without each mechanism it is lower by:' % left)
    for k, v in parts.items():
        print('    %-46s %+.4f' % (k, v))
    res.measure('budget of one round from rest, plain reset', dict(parts, leftover=left))

    print('  e cloud at each readout (measured; fitted by the model)')
    table = {}
    for i, r in enumerate(rows):
        for hh in range(len(thrs)) if r['rounds'] else ():
            sel = (row == i) & (h == hh)
            v = [LV.excited_weight(x[sel & (rnd == j)], *gauss) for j in range(n + 1)]
            m = [model.patterns(p, dict(tail=LV.TAILS[TAILS[r['prep']]], **rule(r['on']), rounds=j), thrs[hh])[1] for j in range(n + 1)]
            table['%s, threshold %+.2f sigma' % (name(r), args.thr_sigma[hh])] = v
            print('    %-32s thr %+.2f  %s' % (name(r), args.thr_sigma[hh], '  '.join('%.3f(%.0f) %.3f' % (a, 1000 * b, c) for (a, b), c in zip(v, m))))
    res.measure('e cloud at each readout', table)
    best = min(((v[j][0], v[j][1], k, j) for k, v in table.items() if 'reset ge' in k and 'prepared ge,' in k for j in range(1, n + 1)))
    print('  RESULT lowest leftover from e: %.4f +- %.4f (%s, %d rounds)' % (best[0], best[1], best[2], best[3]))
    if board.fake:
        a = args
        plant = dict(e=a.fake_thermal, f=a.fake_shelf, misread=a.fake_misread, g_to_e=a.fake_up, e_to_g=a.fake_down, pi_error=a.fake_pi_error,
                     pi_error_reset=a.fake_pi_error + a.fake_cond_error, ef_error=a.fake_ef_error)
        if t.fh:
            plant.update(h=a.fake_h, fh_error=a.fake_ef_error)
        for k, v in plant.items():
            res.check('planted: %s' % LV.TEXT[k], abs(fit[k][0] - v) <= 4 * fit[k][1] + 0.003, '%.4f +- %.4f' % fit[k], round(v, 4))

    def draw(ax):
        for k, v in table.items():
            if 'prepared ge,' in k:
                ax.errorbar(range(n + 1), [q[0] for q in v], [q[1] for q in v], fmt='o-', label=k.replace(', prepared ge', ''))
        ax.set_xlabel('readouts before')
        ax.set_ylabel('e cloud, from e')
        ax.legend(fontsize=6)
    res.plot(draw)


def body(board, args, res):
    q2, d = board.q2, board.desc
    if not d.get('bits'):
        raise Q.Skip('this image has no readout bits to the players ([player] bits)')
    if args.fh_freq and not args.ef_freq:
        raise Q.Abort('--fh-freq needs --ef-freq')
    if args.history and not args.ef_freq:
        raise Q.Abort('--history needs --ef-freq')
    if not 1 <= args.rounds <= MOST or args.shots < 50:
        raise Q.Abort('--rounds 1 .. %d, --shots at least 50' % MOST)
    S1.readout_limit(board, args)
    try:
        t = Test(board, args, res, long_read=True)
        gauss = calibrate(t)
        if args.ef_freq:
            return mechanisms(t, gauss)
        rows = [dict(prep=p, on=0, rounds=0) for p in (0, 1)] + \
            [dict(prep=p, on=on, rounds=n) for n in range(1, args.rounds + 1) for on in (0, 1) for p in (0, 1)]
        res.measure('rows', rows)
        per = sum(r['rounds'] + 1 for r in rows)
        passes = min(1000, t.st.ro.get('results', 1024) - 24) // per
        nrun = -(-args.shots // passes)
        secs = nrun * passes * sum(t.tpre + r['rounds'] * t.rspace + t.relax for r in rows) / (t.st.g * 1e9)
        print('  %d rows, %d runs of %d passes, about %.0f s of play' % (len(rows), nrun, passes, secs))
        rng, x, true = np.random.default_rng(args.seed), [[] for _ in rows], [[] for _ in rows]
        for k in range(nrun):
            if t.run.out_of_time():
                res.note('stopped after %d of %d runs: --max-min %.1f' % (k, nrun, args.max_min))
                break
            o = rng.permutation(len(rows))
            y = t.play([rows[i] for i in o], passes, 'run %d of %d' % (k + 1, nrun))
            if y is not None:
                for p, i in enumerate(o):
                    last = (y['row'] == p) & (y['round'] == rows[i]['rounds'])
                    x[i].append(y['z'].real[last])
                    if board.fake:
                        true[i].append(y['true'][p::len(rows)])
            if k % 10 == 0 or k == nrun - 1:
                print('  run %d of %d, %.0f s' % (k + 1, nrun, time.time() - t.run.t0))
        t.run.finish()
        if not x[0]:
            res.note('no run without a fault: nothing to analyse')
            return
        report(t, rows, [np.concatenate(v) for v in x], gauss, [np.concatenate(v) for v in true] if board.fake else None)
    finally:
        q2.bits_config()


def report(t, rows, x, gauss, true):
    res, out = t.res, {}
    print('  final readout: fraction above the threshold, excited fraction (fit); %d shots per row' % len(x[0]))
    print('  rounds  reset   prepared in g                      prepared in e')
    for i, r in enumerate(rows):
        f = float(np.mean(x[i] >= t.thr))
        w, dw = excited_weight(x[i], *gauss)
        out[(r['rounds'], r['on'], r['prep'])] = dict(above=f, d_above=float(np.sqrt(max(f * (1 - f), 1 / len(x[i])) / len(x[i]))), excited=w, d_excited=dw)
        res.store('final_I_rounds%d_%s_%s' % (r['rounds'], 'on' if r['on'] else 'off', 'ge'[r['prep']]), x[i])
    for n, on in sorted(set(k[:2] for k in out)):
        a = ['%.4f+-%.4f  %.4f+-%.4f' % (v['above'], v['d_above'], v['excited'], v['d_excited']) for v in (out[(n, on, 0)], out[(n, on, 1)])]
        print('  %-7d %-6s  %s     %s' % (n, 'on' if on else 'off', *a))
    res.measure('final readout per (rounds, reset on, prepared in e)', {str(k): v for k, v in out.items()})
    for n in range(1, t.args.rounds + 1):
        for p in (0, 1):
            on, off = out[(n, 1, p)], out[(n, 0, p)]
            e = np.hypot(on['d_excited'], off['d_excited'])
            if p and n == 1:
                res.check('from e, one round: less than half of what is left without reset', on['excited'] + 3 * e < 0.5 * off['excited'],
                          round(on['excited'], 4), '< %.4f / 2' % off['excited'])
            elif p:
                res.check('from e, %d rounds: less than half of what is left without reset' % n, on['excited'] < 0.5 * off['excited'],
                          round(on['excited'], 4), '< %.4f / 2' % off['excited'], required=False)
            else:
                res.check('from g, %d rounds: not more than without reset' % n, on['excited'] <= off['excited'] + 4 * e + 0.01,
                          round(on['excited'], 4), '<= %.4f' % off['excited'])
    last = out[(t.args.rounds, 1, 1)]
    print('  RESULT leftover excited fraction from e: ' + ', '.join('%d rounds %.4f +- %.4f' % (n, out[(n, 1, 1)]['excited'], out[(n, 1, 1)]['d_excited'])
                                                                    for n in range(1, t.args.rounds + 1)) + '; without reset %.4f' % out[(0, 0, 1)]['excited'])
    print('  RESULT leftover excited fraction from g: ' + ', '.join('%d rounds %.4f +- %.4f' % (n, out[(n, 1, 0)]['excited'], out[(n, 1, 0)]['d_excited'])
                                                                    for n in range(1, t.args.rounds + 1)) + '; without reset %.4f' % out[(0, 0, 0)]['excited'])
    res.measure('leftover excited fraction after the last round, from e', [last['excited'], last['d_excited']])
    if true is not None:
        far = []
        for i, r in enumerate(rows):
            o = out[(r['rounds'], r['on'], r['prep'])]
            far.append((o['excited'] - true[i].mean()) / max(o['d_excited'], 1e-9))
        k = rows.index(dict(prep=1, on=1, rounds=1))
        res.measure('dry run: planted excited fraction, one round from e', [float(true[k].mean()), out[(1, 1, 1)]['excited']])
        res.check('the planted excited fractions come back in every row (4 errors, or 0.02 for decays inside the window)',
                  all(abs(f) <= 4 or abs(f) * out[(r['rounds'], r['on'], r['prep'])]['d_excited'] <= 0.02 for f, r in zip(far, rows)),
                  [round(float(f), 1) for f in far], 'within 4')

    def draw(ax):
        for p in (0, 1):
            for on in (0, 1):
                ns = [0] + list(range(1, t.args.rounds + 1))
                v = [out[(n, on if n else 0, p)] for n in ns]
                ax.errorbar(ns, [a['excited'] for a in v], [a['d_excited'] for a in v], fmt='o-' if on else 's--',
                            label='prepared %s, reset %s' % ('ge'[p], 'on' if on else 'off'))
        ax.set_xlabel('rounds')
        ax.set_ylabel('excited fraction at the final readout')
        ax.legend(fontsize=7)
    res.plot(draw)


if __name__ == '__main__':
    sys.exit(Q.main('q2t22_reset', __doc__, add_args, body))
