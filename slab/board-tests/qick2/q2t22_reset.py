#!/usr/bin/env python3
"""Q2T22 active reset of a qubit with the decision in the drive player: 1 to 4 rounds, from g and from e.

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

Amplitudes: --max-amp for both tones, --max-amp-r (0.22) for the readout. Dry run: a simulated qubit (T1, thermal population, pi
error, noisy readout) follows the decisions of the tables; the emulator runs the conductor program and the tables on some of
those results and must play the same pulses. The planted fraction must come back. --dry-fault inverted (threshold) | missing (the
conditional pulse) | ways (the two ways of the decision swapped in the player).
"""
import sys
import time

import numpy as np

import q2_fit as F
import q2_harness as Q
import q2_qubit as QQ
import q2_shots as S1

FINAL = 4                                    # result bit of the final readout (no decision reads it)


def add_args(p):
    QQ.add_common(p, period_us=4500.0)
    for a in p._actions:
        if a.dest in ('reps', 'presum', 'shift', 'emulate', 'emulate_max_cycles'):
            a.help = '(not used)'
    S1.add_args(p, 8.0)
    p.add_argument('--drag-ns', type=float, default=0.0, help='DRAG of the pi pulse: Q = this x dI/dt')
    p.add_argument('--rounds', type=int, default=4, help='up to this many reset rounds (1 .. 4)')
    p.add_argument('--shots', type=int, default=2000, help='shots per row')
    p.add_argument('--shots-cal', type=int, default=2000, help='calibration: shots per state')
    p.add_argument('--latency-g', type=int, default=60, help='conditional pulse this many G cycles after the end of the window, or later')
    p.add_argument('--ringdown-ns', type=float, default=400.0, help='conditional pulse this long after the end of the readout pulse, or later')
    p.add_argument('--seed', type=int, default=22)
    p.add_argument('--fake-t1-us', type=float, default=250.0)
    p.add_argument('--fake-thermal', type=float, default=0.1)
    p.add_argument('--fake-pi-error', type=float, default=0.01)
    p.add_argument('--fake-separation', type=float, default=4.0, help='dry run: centres of g and e apart, in standard deviations')
    p.add_argument('--dry-fault', default=None, choices=['inverted', 'missing', 'ways'])


def even(x):
    return 2 * int(np.ceil(x / 2))


def row_word(r):
    return r['prep'] | r['on'] << 1 | r['rounds'] << 4


def drive_tables(board, st, rounds, decide, rspace, drag, fault=None):
    """Pulse 0: pi. Block k - 1 (k = 1 .. rounds): the decision with k rounds to go; then its two ways and the preparation."""
    from qick.qick2.player_emu import Fixed, Lookup, Stop, Tables
    e = QQ.drag_env(st.args.sigma_ns, st.fs, drag)
    st.check_drive_len(len(e), 'the pi pulse')
    if np.abs(e.imag).max() > 32767:
        raise Q.Abort('--drag-ns: the quadrature part is beyond full scale')
    board.q2.load_envelope(st.t_drv['index'], np.round(e.real).astype(int), np.round(e.imag).astype(int))
    tb = Tables(board.q2.player_cfg())
    tb.pulse(freq=st.fw_q, gain=board.gain_word(st.pi_amp), env=0, dur=len(e))
    n = len(e) // 16
    for k in range(rounds):
        idle, flip = rounds + 2 * k, rounds + 2 * k + 1
        tb.block([], length=decide, next=Lookup((k,), (flip, idle) if fault == 'ways' else (idle, flip)))
    for k in range(rounds):
        nx = Fixed(k - 1) if k else Stop()
        tb.block([], length=rspace - decide, next=nx)
        tb.block([] if fault == 'missing' else [(0, 0)], length=rspace - decide, next=nx)
    tb.block([(0, 0)], length=n)
    return tb


def follow(tb, block, bits):
    """The tables' own answer: start times (from the start of ``block``) of the drive pulses, for these result bits."""
    from qick.qick2.player_emu import Fixed, Lookup
    t, out = 0, []
    while True:
        b = tb.blocks[block]
        out += [t + e.dt for e in tb.sched[b.start:b.start + b.n]]
        t += b.len
        if isinstance(b.next, Fixed):
            block = b.next.b
        elif isinstance(b.next, Lookup):
            block = b.next.tgt[sum(int(bits[i]) << j for j, i in enumerate(b.next.bits))]
        else:
            return out


class FakeQubit:
    """A two-level qubit measured and flipped as the tables say. ``shot``: (true state at the final window, I + jQ of each window)."""

    def __init__(self, args, st, tb, tpre, rspace):
        self.rng, self.a, self.tb = np.random.default_rng(args.seed + 5), args, tb
        self.t1 = args.fake_t1_us * 1000 * st.g
        self.tpre, self.rspace, self.woff, self.win = tpre, rspace, st.woff, st.nsamp // 4
        self.flip = 1 - args.fake_pi_error

    def relax(self, s, t):
        """T1 towards the thermal population over t G cycles."""
        if self.rng.random() < 1 - np.exp(-t / self.t1):
            return int(self.rng.random() < self.a.fake_thermal)
        return s

    def shot(self, r, bit_of, prep_block):
        rng, n = self.rng, r['rounds']
        s = int(rng.random() < self.a.fake_thermal)
        ev = [(0, 'pi')] * len(follow(self.tb, prep_block, {})) if r['prep'] else []
        z, bits, t = [], {}, 0
        for j in range(n + 1):
            w = self.tpre + j * self.rspace + self.woff
            ev.append((w, 'read'))
            if r['on'] and j < n:                      # which pulses follow depends on this window's bit
                ev.append((w + self.win, 'decide'))
            for te, what in ev:
                s = self.relax(s, te - t)
                t = te
                if what == 'pi':
                    s = 1 - s if rng.random() < self.flip else s
                elif what == 'read':
                    true, end = s, self.relax(s, self.win)
                    v = float(s) if s == end else abs(s - rng.random())       # it changed inside the window
                    s, t = end, te + self.win
                    z.append(complex(S1.fake_blobs(rng, v, self.a.fake_separation)))
                    bits[n - 1 - j if j < n else FINAL] = bit_of(z[-1])
                else:
                    k = n - 1 - j
                    late = [p for p in follow(self.tb, k, {i: bits.get(i, 0) for i in range(k + 1)}) if p < self.rspace]
                    for p in late:                     # they start before the next round's window
                        s = self.relax(s, self.tpre + j * self.rspace + p - t)
                        t = self.tpre + j * self.rspace + p
                        s = 1 - s if rng.random() < self.flip else s
            ev = []
        return true, z, bits


class Test:
    def __init__(self, board, args, res):
        self.board, self.args, self.res = board, args, res
        self.st = st = QQ.Setup(board, args, res, need_avg=False)
        self.words = S1.program(board, args, res, 's3_rounds')
        q2, g = board.q2, st.g
        st.nsamp = 8 * int(round(args.window_ns * st.fs_adc / 8000.0))
        self.wend = st.woff + st.nsamp // 4                                    # after the readout's start, G
        read_g = st.nr // 16
        self.decide = even(max(self.wend + args.latency_g, read_g + args.ringdown_ns * g))
        pi_g = len(QQ.gauss_env(args.sigma_ns, st.fs)) // 16
        self.tpre, self.rspace = even(pi_g + st.gap), even(self.decide + pi_g + st.gap)
        self.lead, self.relax = 2500, 2 * int(round(args.period_us * 1000 * g / 2))
        if self.rspace < max(self.wend, read_g) + 8 or self.rspace < 1000:
            raise Q.Abort('a round is too short: %d G' % self.rspace)
        if self.relax < max(self.wend, read_g) + self.lead + 2000:
            raise Q.Abort('--period-us is too short for the readout')
        self.latency = self.decide - self.wend
        res.measure('window end to conditional pulse, used', [self.latency, round(self.latency / g, 1)], 'G, ns')
        res.measure('readout pulse end to conditional pulse', round((self.decide - read_g) / g, 1), 'ns')
        res.measure('one round', round(self.rspace / g, 1), 'ns')
        print('  the conditional pulse starts %d G = %.0f ns after the end of the window, %.0f ns after the readout pulse; a round takes %.0f ns' % (
            self.latency, self.latency / g, (self.decide - read_g) / g, self.rspace / g))
        self.fault = args.dry_fault if board.fake else None
        self.drv = drive_tables(board, st, args.rounds, self.decide, self.rspace, args.drag_ns, self.fault)
        self.plain = drive_tables(board, st, args.rounds, self.decide, self.rspace, args.drag_ns)       # without a planted fault
        self.prep = len(self.drv.blocks) - 1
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
        return [n, relax or self.relax, self.lead, st.woff, st.t_drv['index'], st.t_read['index'], st.ro['target'], 0, self.prep, 0,
                self.tpre, self.rspace, len(rows), 0] + [0] * 10 + [row_word(r) for r in rows]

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
                out.append(t)
            if r['on'] and k:
                out += [t + self.tpre + x for x in follow(tables, k - 1, {k - 1 - j: bits[i + j] for j in range(k)})]
            i += k + 1
            t += self.tpre + k * self.rspace + self.relax
        return out

    def play(self, rows, passes, name):
        """(I + jQ per window, row, round, shot), or None after a fault; in the dry run also the true final states."""
        n = passes * len(rows)
        w = self.windows(rows, n, self.relax)
        t = np.array([x[4] for x in w])
        plan = dict(tag=[x[3] for x in w], t=t - t[0], seconds=float(t[-1] + self.relax) / (self.st.g * 1e9), read=len(w),
                    drive=lambda rr: len(self.drive_pulses(rows, n, [x['bit'] for x in rr], self.plain)))
        true = []
        if self.board.fake:
            rr = []
            for s in range(n):
                f, z, _ = self.fake.shot(rows[s % len(rows)], self.bit_turned, self.prep)
                true.append(f)
                rr += [v * np.exp(-2j * np.pi * self.phase / 2 ** 32) for v in z]
            rr = [dict(tag=x[3], A=x[4] // 2, I=v.real, Q=v.imag, bit=self.bit(v), late=0, overlap=0) for x, v in zip(w, rr)]
            if not self.emulated and any(r['on'] for r in rows):
                self.emulate(rows, rr[:sum(r['rounds'] + 1 for r in rows)])
            pulses = len(self.drive_pulses(rows, n, [x['bit'] for x in rr], self.drv))
            snap = {self.st.t_drv['index']: dict(pulses=pulses), self.st.t_read['index']: dict(pulses=len(w))}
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
        one = [dict(prep=0, on=1, rounds=1)]
        for lat in range(40, 100, 2):                                   # the earliest decision that is not stale
            tb = drive_tables(self.board, st, 1, self.wend + lat, self.rspace + 100, 0.0)
            if not run(tb, self.params(one, 1, relax), lambda w: (0, 0, 1)).flags[st.t_drv['name']]['stale']:
                break
        self.res.measure('emulator: shortest window end to conditional pulse', [lat, round(lat / st.g, 1)], 'G, ns')
        self.res.check('the latency used is one the image can make', self.latency >= lat, self.latency, '>= %d G' % lat)


def excited_weight(x, mu, sd):
    """Weight (0 .. 1) of the second Gaussian in ``x`` (centres and widths known), by maximum likelihood, and its error
    (at 0 or 1: where the likelihood has dropped by one standard error's worth)."""
    a, b = (np.exp(-0.5 * ((x - m) / s) ** 2) / s for m, s in zip(mu, sd))
    d = b - a
    mix = lambda w: np.maximum(a + w * d, 1e-300)              # noqa: E731

    def bisect(up):                                            # where ``up`` turns false
        lo, hi = 0.0, 1.0
        for _ in range(50):
            w = (lo + hi) / 2
            lo, hi = (w, hi) if up(w) else (lo, w)
        return (lo + hi) / 2
    w = bisect(lambda w: np.sum(d / mix(w)) > 0)
    if 1e-6 < w < 1 - 1e-6:
        return w, float(1 / np.sqrt(np.sum((d / mix(w)) ** 2)))
    top = np.sum(np.log(mix(w)))
    e = bisect(lambda e: top - np.sum(np.log(mix(abs(round(w) - e)))) < 0.5)
    return float(round(w)), e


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


def body(board, args, res):
    q2, d = board.q2, board.desc
    if not d.get('bits'):
        raise Q.Skip('this image has no readout bits to the players ([player] bits)')
    if not 1 <= args.rounds <= 4 or args.shots < 50:
        raise Q.Abort('--rounds 1 .. 4, --shots at least 50')
    S1.readout_limit(board, args)
    try:
        t = Test(board, args, res)
        gauss = calibrate(t)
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
