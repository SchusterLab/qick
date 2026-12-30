#!/usr/bin/env python3
"""Q2T25 reset by reading until the qubit is clearly in g.

For images with [player] bits (the second threshold; slab/notes/qick2-bits.md). The conductor (sw/s3_until.c) looks at every window:
  I below --g-sigma (standard deviations above the centre of g): clearly g. The rounds end, the experiment can start.
  I above --e-sigma: excited. Pulses, then the next round.
  between: not clear. A pulse would excite a g, so only the next round.
--confirm-freq F [--confirm-amp A]: a clear g must be confirmed by one readout at another frequency that excites the qubit less; that one ends
the rounds (I below --confirm-sigma there), or the rounds go on. Its axis is turned from e towards f by --confirm-turn degrees, because f may lie nearer
to g than e does (q2t23_readout shows where). The readouts after the reset are the usual ones, which see f.
--gentle-for check: that readout does not confirm, it is the one after the reset: it adds less of its own excitation. What the reset left must come
out the same with both. --gentle-for confirm check: both.
The pulses take turns, because one readout does not say which excited state it was, and a readout can lift g by several levels at once:
  ge;  ef ge (with --ef-freq);  fh ef ge (with --fh-freq);  hi fh ef ge (with --hi-freq, h to the next level).  --random: drawn instead of in turn (the first one is always ge).
A shot gives up after --max-rounds. No pulse follows an accepted g: its error is what the readout still does after (and late in) the window.

Rows, in random order in every pass: at rest without any reset; the reset from rest, after pi ge, after pi ge + ef (f), and after pi ge
+ ef + fh (h). Every shot ends with --checks readouts that decide nothing. For every --g-sigma:
  rounds       mean, 95 % of the shots, and how many gave up.
  e cloud      in each check, from a fit with the calibrated clouds; the first one also without the shots that gave up (an experiment can
               mark and drop them). The checks themselves excite the qubit:
  left         what the reset left at the start of the first check: the first check less the lift within itself, which comes from the step
               to the second check (assumed even over the readout pulse).
The run is not used unless every window is at the time and with the tag that the results so far ask for, every pulse is counted, every bit is
I >= threshold and no player was late. Pass: no bad run; the reset leaves less than a quarter of what is excited at rest.
Dry run: a ladder of five levels; --fake-jump: chance per readout pulse that g goes up, to e, f, h or i (45, 33, 15, 7 %). The emulator runs the
conductor program on some of those results and must do the same. The planted leftover must come back. --dry-fault early (pulses before the
decision can be known) | order (the conductor takes turns where the plan draws).
"""
import copy
import sys
import time

import numpy as np

import q2_fit as F
import q2_harness as Q
import q2_levels as LV
import q2_qubit as QQ
import q2_shots as S1
import q2t22_reset as RS

PULSES = (('ge',), ('ef', 'ge'), ('fh', 'ef', 'ge'), ('hi', 'fh', 'ef', 'ge'))
PREPS = ((), ('ge',), ('ge', 'ef'), ('ge', 'ef', 'fh'))


def add_args(p):
    RS.add_args(p)
    p.set_defaults(shots=2000, period_us=1500.0, latency_g=260)
    for a in p._actions:
        if a.dest == 'dry_fault':
            a.choices = ['early', 'order']
    p.add_argument('--g-sigma', type=float, nargs='+', default=[0.0, 1.0], help='clearly g: I below this many standard deviations above the centre of g')
    p.add_argument('--e-sigma', type=float, default=None, help='excited: I above this many (default: 0.5 beyond the middle between the clouds)')
    p.add_argument('--max-rounds', type=int, default=25)
    p.add_argument('--checks', type=int, default=3, help='readouts after the reset')
    p.add_argument('--confirm-freq', type=float, default=None, help='frequency of a gentler readout that must confirm a clear g, MHz')
    p.add_argument('--confirm-amp', type=float, default=None, help='its amplitude (default --amp-r)')
    p.add_argument('--gentle-for', nargs='+', choices=['confirm', 'check'], default=['confirm'], help='what the readout of --confirm-freq is used for')
    p.add_argument('--confirm-sigma', type=float, default=0.5, help='confirmed: below this many standard deviations above the centre of g there')
    p.add_argument('--confirm-turn', type=float, default=0.0, help='its axis turned from e towards f, degrees')
    p.add_argument('--random', action='store_true', help='draw the pulses')
    p.add_argument('--fake-jump', type=float, default=0.02)


def draws(seed, n):
    """The conductor's draws: a generator of block numbers."""
    x, k = seed, 0
    while True:
        yield k
        if not seed:
            k = (k + 1) % n
            continue
        x ^= x << 13 & 0xFFFFFFFF
        x ^= x >> 17
        x ^= x << 5 & 0xFFFFFFFF
        k = (x >> 16) * n >> 16


class Judge(S1.Runner):
    """A run whose plan follows from its own results."""

    def judge(self, params, plan, name, mark, rr, snaps, faults):
        return super().judge(params, dict(plan, **plan['of'](rr)), name, mark, rr, snaps, faults)


def gentle(board, args, res):
    """Calibration of the readout that confirms: (tone's frequency word, gain word, template's pinc, phase, threshold)."""
    b = copy.copy(args)
    b.freq_r, b.amp_r = args.confirm_freq, args.confirm_amp or args.amp_r
    S1.readout_limit(board, b)
    print('  the readout that confirms: %.3f MHz, amplitude %.4f' % (b.freq_r, b.amp_r))
    t = RS.Test(board, b, Mute(res))
    t.fault = None
    RS.calibrate(t)
    if args.confirm_turn:                                                        # which way f lies, then the axis towards it
        rows, z = [dict(prep=0, on=0, rounds=0), dict(prep=1, on=0, rounds=0), dict(prep=RS.TAILS.index('ge ef'), on=0, rounds=0)], []

        def take(shots):
            o = [t.play(rows, 300, 'the readout that confirms') for _ in range(-(-shots // 300))]
            if any(x is None for x in o):
                raise Q.Abort('the calibration run had a fault')
            return [np.concatenate([x['z'][x['row'] == k] for x in o]) for k in range(3)]
        z, p0 = take(args.shots_cal), t.phase
        side = 1 if (z[2].mean() - z[0].mean()).imag >= 0 else -1
        want = np.degrees(np.angle(z[1].mean() - z[0].mean())) - side * args.confirm_turn
        for sign in (1, -1):
            t.phase = p0 + QQ.turns(sign * side * args.confirm_turn) & 0xFFFFFFFF
            t.template()
            z = take(args.shots_cal)
            left = np.degrees(np.angle(z[1].mean() - z[0].mean()))
            if abs((left - want + 180) % 360 - 180) <= 12:
                break
        res.check('the axis that confirms is turned as asked', abs((left - want + 180) % 360 - 180) <= 12, round(float(left), 1), 'within 12 deg of %.1f' % want)
        res.store('confirm_cal', np.concatenate([np.stack([v.real, v.imag, np.full(len(v), k)]) for k, v in enumerate(z)], axis=1))
    else:
        o = t.play([dict(prep=0, on=0, rounds=0), dict(prep=1, on=0, rounds=0)], 480, 'the readout that confirms')
        z = [o['z'][o['row'] == k] for k in (0, 1)]
    h = F.gauss2_hist(z[0].real, z[1].real)
    if not h['ok']:
        raise Q.Abort('the readout that confirms: %s' % h['summary'])
    p = {k: v[0] for k, v in h['params'].items()}
    thr = int(round(p['mu_g'] + args.confirm_sigma * p['sigma_g']))
    print('  RESULT the readout that confirms: %s; confirmed below %d' % (h['summary'], thr))
    res.measure('the readout that confirms', dict(freq=b.freq_r, amp=b.amp_r, mu_g=p['mu_g'], mu_e=p['mu_e'], sigma_g=p['sigma_g'], sigma_e=p['sigma_e'], thr=thr))
    return dict(tone=t.st.f_r_gen, gain=t.st.rgain, pinc=t.st.pinc, phase=t.phase, thr=thr, mu=(p['mu_g'], p['mu_e']), sd=p['sigma_g'])


class Mute:
    """Only failed checks reach the result."""

    def __init__(self, res):
        self.res = res

    def check(self, name, ok, *a, **k):
        return True if ok else self.res.check('the readout that confirms: ' + name, ok, *a, **k)

    def __getattr__(self, name):
        return lambda *a, **k: None


class Until:
    def __init__(self, t, gauss, conf=None):
        from qick.qick2.player_emu import Stop, Tables
        self.t, self.st, self.args, self.board, self.res = t, t.st, t.args, t.board, t.res
        st, a, board, g = t.st, t.args, t.board, t.st.g
        self.gauss = gauss
        env = QQ.drag_env(a.sigma_ns, st.fs, a.drag_ns)                          # loaded by q2t22's tables, for all three pulses
        n = len(env) // 16
        lines = dict(ge=(st.fw_q, st.pi_amp), ef=t.ef, fh=t.fh, hi=t.hi)
        self.names = [x for x in ('ge', 'ef', 'fh', 'hi') if lines[x]]
        tb = self.drv = Tables(board.q2.player_cfg(st.t_drv['index']))
        for x in self.names:
            tb.pulse(freq=lines[x][0], gain=board.gain_word(lines[x][1]), env=0, dur=len(env))
        blk = lambda names, m: tb.block([(self.names.index(x), (i + m - len(names)) * (n + 2)) for i, x in enumerate(names)], length=m * (n + 2), next=Stop())       # noqa: E731
        m = len(self.names)
        self.pulses = [x for x in PULSES if set(x) <= set(self.names)]
        self.first = [blk(x, len(x)) for x in self.pulses][0]                    # start at once after the decision
        self.preps = [x for x in PREPS if set(x) <= set(self.names)]
        self.prep = [blk(x, m) if x else 0 for x in self.preps]                  # end at the same time
        read_g = st.nr // 16
        self.decide = t.decide if t.fault != 'early' else RS.even(t.wend + 20)
        self.tpre = RS.even(m * (n + 2) + st.gap)
        self.rspace = RS.even(t.decide + m * (n + 2) + st.gap)
        self.conf, self.read = conf, t.read
        self.twice, self.soft = bool(conf) and 'confirm' in a.gentle_for, bool(conf) and 'check' in a.gentle_for
        if conf:
            self.rspace = max(self.rspace, RS.even(t.wend + 800))                # the next readout is sent after the decision
            self.read = Tables(board.q2.player_cfg(st.t_read['index']))
            for w, x in ((st.f_r_gen, st.rgain), (conf['tone'], conf['gain'])):
                self.read.block([(self.read.pulse(freq=w, gain=x, env=0, dur=st.nr), 0)], length=st.nr // 16, next=Stop())
        self.relax, self.lead = t.relax, t.lead
        self.words = S1.program(board, a, t.res, 's3_until')
        self.run = Judge(board, a, t.res, st, self.words, [(st.t_drv['index'], tb, (), None), (st.t_read['index'], self.read, (), None)])
        self.run.t0 = t.run.t0
        self.ctrl = board.q2.bits_config(second=True)
        self.a_frac = (st.woff + st.nsamp / 8) / read_g                          # of a readout pulse: its start to the middle of the window
        self.rng = np.random.default_rng(a.seed + 5)
        t.res.measure('one round', round(self.rspace / g, 1), 'ns')
        t.res.measure('window end to pulse', [t.decide - t.wend, round((t.decide - t.wend) / g, 1)], 'G, ns')
        self.emulated = False

    def thresholds(self, x):
        (mg, me), (sg, se) = self.gauss
        s = (sg + se) / 2
        y = self.args.e_sigma if self.args.e_sigma is not None else (me - mg) / s / 2 + 0.5
        if x > y:
            raise Q.Abort('--g-sigma %.2f is above --e-sigma %.2f' % (x, y))
        self.lo, self.hi = int(round(mg + x * s)), int(round(mg + y * s))
        self.t.thr = self.lo
        self.t.template()
        if self.conf:
            self.board.q2.ro_template(self.st.ro['index'], 1, self.conf['pinc'], self.conf['phase'], self.st.nsamp, thr=self.conf['thr'])
        self.board.q2.threshold2(self.st.ro['index'], self.hi)
        return y

    def params(self, rows, n, seed, relax):
        st, a = self.st, self.args
        w = [int(r['prep'] > 0) | int(r['on']) << 1 | self.prep[r['prep']] << 8 for r in rows]
        if self.t.fault == 'order':
            seed = 0
        return [n, relax, self.lead, st.woff, st.t_drv['index'], st.t_read['index'], st.ro['target'], 0, a.max_rounds, a.checks, self.tpre,
                self.rspace, len(rows), 0, self.decide, len(self.pulses), self.first, seed, int(self.twice) | int(self.soft) << 1, 1, 1] + [0] * 3 + w

    def follow(self, rows, n, seed, rr, relax):
        """What the results ask for: windows (shot, row, k: -1 for a round, -2 for one that confirms, else the check, tag, time), drive pulses [time], per shot
        (rounds, accepted), and how many results were used."""
        win, pul, shots, t, i, a = [], [], [], 0, 0, self.args
        gen = draws(seed, len(self.pulses))
        kick = next(gen)
        slot = len(QQ.gauss_env(a.sigma_ns, self.st.fs)) // 16 + 2
        for s in range(n):
            p = s % len(rows)
            r, R, ok, j = rows[p], t + self.tpre, None, 0
            if r['prep']:
                names, m = self.preps[r['prep']], len(self.names)
                pul += [t + (q + m - len(names)) * slot for q in range(len(names))]
            if r['on']:
                ok, now = False, False
                if not seed:                                                     # in turn: every shot starts with the first
                    gen = draws(0, len(self.pulses))
                    kick = next(gen)
                else:
                    kick = 0
                while j < a.max_rounds and not ok:
                    win.append((s, p, -1 - now, 0x8000 | 0x2000 | 1 << 9 | p << 4, R + self.st.woff))
                    if i >= len(rr):
                        return win, pul, shots, i
                    I, bit = rr[i]['I'], rr[i]['bit']
                    i, j, ok = i + 1, j + 1, not bit and (now or not self.twice)
                    was, now = now, self.twice and not now and not bit
                    if bit and not was and I >= self.hi:
                        pul += [R + self.decide + q * slot for q in range(len(self.pulses[kick]))]
                        kick = next(gen)
                    R += self.rspace
            for k in range(a.checks):
                win.append((s, p, k, 0x4000 | k << 9 | p << 4 | 4, R + self.st.woff))
                R, i = R + self.rspace, i + 1
            shots.append((j, ok))
            t = R - self.rspace + relax
        return win, pul, shots, i

    def gentle(self, k):
        """Whether a window of follow() is one of the gentler readout."""
        return k == -2 or k >= 0 and self.soft

    def play(self, rows, n, seed, name):
        plan = dict(seconds=n * (self.relax + 6 * self.rspace) / (self.st.g * 1e9))

        def of(rr):
            w, pul, _, _ = self.follow(rows, n, seed, rr, self.relax)
            t = np.array([x[4] for x in w])
            reads = len(w)
            return dict(tag=[x[3] for x in w], t=t - t[0], drive=lambda _: len(pul), read=reads)
        plan['of'] = of
        par, true = self.params(rows, n, seed, self.relax), None
        if self.board.fake:
            rr, true = self.fake(rows, n, seed)
            if not self.emulated:
                self.emulate(rows, seed)
            w, pul, _, _ = self.follow(rows, n, seed, rr, self.relax)
            rr = [dict(x, tag=y[3], A=y[4] // 2, late=0, overlap=0) for x, y in zip(rr, w)]
            snap = {self.st.t_drv['index']: dict(pulses=len(pul)), self.st.t_read['index']: dict(pulses=len(w))}
            rr = self.run.judge(par, plan, name, S1.END | n, rr, snap, [])
        else:
            rr = self.run.play(par, plan, name)
        if rr is None:
            return None
        w, _, shots, _ = self.follow(rows, n, seed, rr, self.relax)
        odd = sum(x['bit'] != int(x['I'] >= (self.conf['thr'] if self.gentle(y[2]) else self.lo)) for x, y in zip(rr, w))
        if odd:
            self.run.bad.append(name)
            self.res.check('%s: every bit is I >= threshold' % name, False, '%d of %d are not' % (odd, len(rr)), 0)
        return dict(I=np.array([x['I'] for x in rr], float), Q=np.array([x['Q'] for x in rr], float), win=np.array([x[:3] for x in w]), shots=np.array(shots, float), true=true)

    # ------------------------------------------------------------------------------------------------ dry run
    def fake(self, rows, n, seed):
        """(results, true state at the start of the first check per shot) of a ladder of five levels."""
        a, rng, f = self.args, self.rng, self.a_frac
        (mg, me), (sg, _) = self.gauss
        rest = np.cumsum([1 - a.fake_thermal - a.fake_shelf - a.fake_h, a.fake_thermal, a.fake_shelf, a.fake_h])
        pair = dict(ge=(0, 1), ef=(1, 2), fh=(2, 3), hi=(3, 4))

        def pulse(s, names):
            for x in names:
                p = pair[x]
                if s in p and rng.random() >= a.fake_pi_error:
                    s = p[1 - p.index(s)]
            return s

        def read(s, now=False):
            z, up = s, rng.random() if s == 0 and rng.random() < a.fake_jump * (0.33 if now else 1) else 9
            if up < 1:
                s = 1 + int(np.searchsorted([0.45, 0.78, 0.93], rng.random()))
                z = s if up < f else 0
            c = self.conf
            I = int(round(c['mu'][0] + (c['mu'][1] - c['mu'][0]) * (z > 0) + c['sd'] * rng.normal() if now else mg + (me - mg) * (z > 0) + sg * rng.normal()))
            return s, dict(I=I, Q=int(round(sg * rng.normal())), bit=int(I >= (c['thr'] if now else self.lo)))
        rr, true, gen = [], [], draws(seed, len(self.pulses))
        next(gen)
        for i in range(n):
            r = rows[i % len(rows)]
            s = pulse(int(np.searchsorted(rest, rng.random())), self.preps[r['prep']])
            if r['on']:
                turn, kick, now = draws(0, len(self.pulses)), 0, False
                next(turn)
                for _ in range(a.max_rounds):
                    s, x = read(s, now)
                    rr.append(x)
                    if not x['bit'] and (now or not self.twice):
                        break
                    was, now = now, self.twice and not now and not x['bit']
                    if x['bit'] and not was and x['I'] >= self.hi:
                        s = pulse(s, self.pulses[kick])
                        kick = next(gen if seed else turn)
            true.append(s)
            for _ in range(a.checks):
                s, x = read(s, self.soft)
                rr.append(x)
        return rr, np.array(true)

    def emulate(self, rows, seed):
        """A few passes on the image's emulator with planted results: pulses and windows must be those that the results ask for."""
        from qick.qick2 import top_emu
        st, d, self.emulated = self.st, self.board.desc, True
        n, relax = 3 * len(rows), RS.even(self.rspace + self.lead + 3000)
        rr, _ = self.fake(rows, n, seed)
        want_w, want_p, shots, used = self.follow(rows, n, seed, rr, relax)

        def run(par, model, until):
            em = top_emu.Q2Emu(d)
            em.tables(st.t_drv['index'], (self.drv.cfg, self.drv))
            em.tables(st.t_read['index'], (self.read.cfg, self.read))
            em.template(st.ro['name'], 0, 0, 0, st.nsamp - 1, thr=self.lo)
            if self.conf:
                em.template(st.ro['name'], 1, 0, 0, st.nsamp - 1, thr=self.conf['thr'])
            em.threshold2(st.ro['name'], self.hi)
            em.result_bits(*self.ctrl)
            em.measure_with(model)
            return em.run_conductor(self.words, params=par, until=until, max_instr=60_000_000)
        par = self.params(rows, n, seed, relax)
        g = lambda w: rr[w.seq] if w.seq < len(rr) else dict(I=0, Q=0, bit=0)                      # noqa: E731
        r = run(par, lambda w: (g(w)['I'], g(w)['Q'], g(w)['bit']), want_w[-1][4] + self.rspace + 20000)
        tr, off = r.tones[st.t_drv['name']], d['timing']['player_time_offset']
        got = [e.t + tr.t0 - off - r.marks[0] for e in tr.pulses]
        self.res.check('emulator: %d shots play the pulses that the results ask for, at their times' % n, got == want_p, len(got), len(want_p))
        self.res.check('emulator: every window at its time, with its tag', [(x.T - r.marks[0], x.tag) for x in r.windows] == [(x[4], x[3]) for x in want_w]
                       and r.marks[-1] == S1.END | n, len(r.windows), len(want_w))
        if self.conf:
            got = [e.pulse for e in r.tones[st.t_read['name']].pulses]
            self.res.check('emulator: the gentle readout where it belongs', got == [int(self.gentle(x[2])) for x in want_w] == [x.template['idx'] if 'idx' in x.template else int(x.template['thr'] == self.conf['thr']) for x in r.windows], sum(got),
                           sum(self.gentle(x[2]) for x in want_w))
        self.res.check('emulator: no late, stale, underrun or overlap flag', not any(any(f.values()) for f in r.flags.values()), r.flags, 'none')
        one, keep = [dict(prep=0, on=1)], self.decide
        for lat in range(100, 400, 4):                                   # the earliest pulse that is not late
            self.decide = RS.even(self.t.wend + lat)
            f = run(self.params(one, 1, 0, relax), lambda w: (self.hi, 0, 1) if w.seq == 0 else (0, 0, 0), self.lead + 1000 + self.tpre + 5 * self.rspace)
            if not f.flags[st.t_drv['name']]['late']:
                break
        self.decide = keep
        self.res.measure('emulator: shortest window end to pulse, through the conductor', [lat, round(lat / st.g, 1)], 'G, ns')
        self.res.check('the latency used is one the conductor can make', self.t.decide - self.t.wend >= lat, self.t.decide - self.t.wend, '>= %d G' % lat)


def body(board, args, res):
    if not board.desc.get('bits'):
        raise Q.Skip('this image has no second threshold ([player] bits)')
    if args.fh_freq and not args.ef_freq:
        raise Q.Abort('--fh-freq needs --ef-freq')
    if args.confirm_turn and not (args.confirm_freq and args.ef_freq):
        raise Q.Abort('--confirm-turn needs --confirm-freq and --ef-freq')
    if args.hi_freq and not args.fh_freq:
        raise Q.Abort('--hi-freq needs --fh-freq')
    if not 1 <= args.checks <= 15 or not 1 <= args.max_rounds <= 200:
        raise Q.Abort('--checks 1 .. 15, --max-rounds 1 .. 200')
    S1.readout_limit(board, args)
    args.rounds = 1
    fault, args.dry_fault = args.dry_fault, None
    try:
        conf = gentle(board, args, res) if args.confirm_freq else None
        t = RS.Test(board, args, res)
        t.fault = fault if board.fake else None
        gauss = RS.calibrate(t)
        t.clouds = gauss
        u = Until(t, gauss, conf)
        measure(u, t)
    finally:
        board.q2.bits_config()


def measure(u, t):
    args, res, board = t.args, t.res, t.board
    rows = [dict(prep=0, on=0)] + [dict(prep=p, on=1) for p in range(len(u.preps))]
    names = ['no reset'] + ['reset from ' + ('rest', 'e', 'f', 'h')[p] for p in range(len(u.preps))]
    res.measure('rows', names)
    n = max(1, min(700, t.st.ro.get('results', 1024) - 24) // (args.checks + 5) // len(rows)) * len(rows)
    nrun = -(-args.shots * len(rows) // n)
    rng, out = np.random.default_rng(args.seed), {}
    for x in args.g_sigma:
        y = u.thresholds(x)
        print('  clearly g below mu_g %+.2f sigma, excited above %+.2f sigma; %d runs of %d shots, about %.0f s of play' % (x, y, nrun, n, nrun * n * (u.relax + 5 * u.rspace) / (t.st.g * 1e9)))
        got = []
        for k in range(nrun):
            if u.run.out_of_time():
                res.note('stopped after %d of %d runs: --max-min %.1f' % (k, nrun, args.max_min))
                break
            o = rng.permutation(len(rows))
            seed = int(rng.integers(1, 1 << 32)) if args.random or u.t.fault == 'order' else 0
            z = u.play([rows[i] for i in o], n, seed, 'g %+.2f, run %d of %d' % (x, k + 1, nrun))
            if z is not None:
                w, sh = z['win'], z['shots']
                chk = w[:, 2] >= 0
                I = z['I'][chk].reshape(n, args.checks)
                got.append(np.concatenate([o[np.arange(n) % len(rows)][:, None], sh, I, (z['true'] > 0)[:, None] if board.fake else np.zeros((n, 1))], axis=1))
        if not got:
            res.note('no run without a fault at %+.2f sigma' % x)
            continue
        a = np.concatenate(got)
        key = 'g%+.2f' % x
        res.store('shots ' + key, a)
        for i, nm in enumerate(names):
            b = a[a[:, 0] == i]
            clouds = (u.conf['mu'], (u.conf['sd'],) * 2) if u.soft else t.clouds
            e = [LV.excited_weight(b[:, 3 + k], *clouds) for k in range(args.checks)]
            r = dict(shots=len(b), rounds=float(b[:, 1].mean()), rounds95=float(np.quantile(b[:, 1], 0.95)), gave_up=float((b[:, 2] == 0).mean()) if rows[i]['on'] else 0.0, checks=e)
            if rows[i]['on']:
                r['accepted'] = LV.excited_weight(b[b[:, 2] == 1][:, 3], *clouds)
            if args.checks > 1:
                f = u.a_frac
                r['left'] = (e[0][0] - f * (e[1][0] - e[0][0]), float(np.hypot((1 + f) * e[0][1], f * e[1][1])))
            if board.fake:
                r['true'] = float(b[:, -1].mean())
            out[key, nm] = r
            print('    %-16s rounds %.2f, 95 %% within %.0f, gave up %.4f; e cloud in the checks %s%s%s%s' % (
                nm, r['rounds'], r['rounds95'], r['gave_up'], '  '.join('%.4f+-%.4f' % v for v in e),
                '; first check without those that gave up %.4f+-%.4f' % r['accepted'] if 'accepted' in r else '', '; left %.4f+-%.4f' % r['left'] if 'left' in r else '', '; planted %.4f' % r['true'] if board.fake else ''))
    u.run.finish()
    if not out:
        return
    res.measure('per threshold and row', {'%s, %s' % k: v for k, v in out.items()})
    for x in sorted(set(k[0] for k in out)):
        off = out[x, 'no reset']['checks'][0]
        on = [out[x, m]['checks'][0] for m in names[1:]]
        mean = float(np.mean([v[0] for v in on])), float(np.sqrt(np.sum([v[1] ** 2 for v in on])) / len(on))
        lf = [out[x, m]['left'] for m in names[1:] if 'left' in out[x, m]]
        print('  RESULT %s sigma: next readout shows e in %.4f +- %.4f (no reset %.4f)%s' % (x, *mean, off[0], '; left by the reset %.4f +- %.4f' % (
            np.mean([v[0] for v in lf]), np.sqrt(np.sum([v[1] ** 2 for v in lf])) / len(lf)) if lf else ''))
        res.measure('next readout shows e, %s' % x, mean)
        res.check('%s: from every start less than a quarter of what is excited at rest' % x, all(v[0] - 3 * v[1] < off[0] / 4 for v in on), [round(v[0], 4) for v in on], '< %.4f' % (off[0] / 4))
        if board.fake and lf:
            tr = [out[x, m]['true'] for m in names[1:]]
            res.check('%s: the planted leftover comes back' % x, all(abs(a[0] - b) <= 4 * a[1] + 0.004 for a, b in zip(lf, tr)), [round(a[0], 4) for a in lf], [round(b, 4) for b in tr])

    def draw(ax):
        for (x, nm), v in out.items():
            if nm != 'no reset':
                ax.errorbar(range(1, args.checks + 1), [q[0] for q in v['checks']], [q[1] for q in v['checks']], fmt='o-', label='%s, %s' % (x, nm))
        ax.set_xlabel('readout after the reset')
        ax.set_ylabel('e cloud')
        ax.set_ylim(bottom=0)
        ax.legend(fontsize=6)
    res.plot(draw)


if __name__ == '__main__':
    sys.exit(Q.main('q2t25_until', __doc__, add_args, body))
