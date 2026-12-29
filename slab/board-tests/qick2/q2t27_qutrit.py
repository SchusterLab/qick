#!/usr/bin/env python3
"""Q2T27 randomized benchmarking of a qutrit (g, e, f), with streamed pulses and phase frames.

For images with [player] stream and frames and [conductor] stream. Every one of the 216 qutrit Cliffords is at most six half pulses (90 degrees)
between g and e or between e and f, and a diagonal gate that only shifts the phases of later pulses (q2_qutrit.py). Two table entries are
enough: the half pulse ge on phase frame 0 and the half pulse ef on frame 1. The PS computes every sequence before the run. In the memory each pulse is one
record of 8 bytes: which pulse, when, and by how much its frame turns first. The conductor (s3_rbstream) starts one stream per shot.

A pulse shifts the other transition's frequency while it plays, and its own by what is left of the DRAG and detuning. These four phases per half
pulse, --light-shift GE_ON_GE GE_ON_EF EF_ON_GE EF_ON_EF (degrees), are put into the frames.
  --tune NAME [NAME ..]   (ge_ge ge_ef ef_ge ef_ef amp_ge amp_ef) finds them, and the two amplitudes, together: the best value of one depends on the others. The same
                          sequences of --tune-m Cliffords are played at the present point and with values changed alone and in pairs. The error per Clifford is a quadratic
                          form in the deviations, r = r0 + u H u, and H follows from the group alone (computed, not fitted), so the fit has only the position of the
                          maximum of P(g) and its height. --tune-span 1 takes each value so far that P(g) - 1/3 halves.
  without --tune          every length of --lengths: P(g) = B + A p^m; error per Clifford (1 - p) 2 / 3 and per half pulse.

The readout tells g from the rest. Each sequence is read three times, after no pulse, after pi ge and after pi ef, pi ge: the populations of g, e and f
(q2_levels.py; pi pulses are two half pulses), corrected for the error of the ef pulse with a fourth reference row. All three end at 1/3 if nothing leaves the qutrit and
decay and heating are weak; what the pulses leak into h shows as a sum below that of the references.

Before playing the memory is read back and decoded; every sequence is multiplied out again as 3 x 3 matrices and must bring g back to g. Runs with a late, stale, underrun or lost
flag or a missing pulse are not used and fail the test. Amplitudes: no limit unless --max-amp (both tones) or --max-amp-r (readout) sets one.
Dry run: conductor, memory and tables on the image's emulator for one shot of every row, whose pulses and phases must be those in the memory; all shots then play on a simulated
three-level system (T1 of e and f, dephasing, --fake-shift, --fake-amp errors, noisy readout). --dry-fault frame | recovery | missing changes the sequences.
"""
import sys
import time

import numpy as np

import q2_fit as F
import q2_harness as Q
import q2_levels as LV
import q2_qubit as QQ
import q2_qutrit as QT
import q2_shots as S1
import q2t21_rb as RB

NAMES = ('ge_ge', 'ge_ef', 'ef_ge', 'ef_ef')
AMPS = ('amp_ge', 'amp_ef')
TAIL = {'none': (), 'ge': (0, 0), 'ef ge': (1, 1, 0, 0), 'ge ef ge': (0, 0, 1, 1, 0, 0)}
TURN = 2 ** 32 / (2 * np.pi)
EDGE = 16                                       # G cycles before a segment's first pulse


def add_args(p):
    QQ.add_common(p, period_us=1500.0)
    for a in p._actions:
        if a.dest in ('reps', 'presum', 'shift', 'emulate', 'emulate_max_cycles'):
            a.help = '(not used)'
    S1.add_args(p, 8.0)
    p.add_argument('--ef-freq', type=float, default=None, help='e-f frequency, MHz (required on a board)')
    p.add_argument('--ef-amp', type=float, default=None, help='amplitude of the ef pi pulse (default --pi-amp / sqrt 2)')
    p.add_argument('--ge-half', type=float, default=None, help='amplitude of the ge half pulse (default --pi-amp / 2)')
    p.add_argument('--ef-half', type=float, default=None, help='amplitude of the ef half pulse (default --ef-amp / 2)')
    p.add_argument('--drag-ns', type=float, default=0.0, help='DRAG of the ge pulse: Q = this x dI/dt')
    p.add_argument('--ef-drag-ns', type=float, default=0.0)
    p.add_argument('--gate-ns', type=float, default=None, help='length of a half pulse (default 4 sigma); the next one starts right after it')
    p.add_argument('--light-shift', type=float, nargs=4, default=[0.0] * 4, metavar=('GE_GE', 'GE_EF', 'EF_GE', 'EF_EF'), help='degrees per half pulse')
    p.add_argument('--lengths', type=int, nargs='+', default=[1, 4, 10, 20, 40, 70, 120, 200, 320], help='Cliffords')
    p.add_argument('--seqs', type=int, default=60, help='random sequences per length')
    p.add_argument('--shots', type=int, default=600, help='shots per row')
    p.add_argument('--tune', nargs='+', default=[], choices=NAMES + AMPS)
    p.add_argument('--tune-span', type=float, default=1.0, help='size of the steps')
    p.add_argument('--tune-m', type=int, default=50, help='Cliffords')
    p.add_argument('--seed', type=int, default=27)
    p.add_argument('--head', type=int, default=4096, help='G cycles between opening a sequence and its first pulse')
    p.add_argument('--t1-us', type=float, default=None, help='T1 of e (required on a board)')
    p.add_argument('--tf-us', type=float, default=None, help='lifetime of f (default T1 / 2)')
    p.add_argument('--t2-us', type=float, default=None, help='T2 between g and e (required on a board)')
    p.add_argument('--fake-shift', type=float, nargs=4, default=[0.0, 0.0, 0.0, 0.0], help='dry run: the light shifts of the simulated qutrit, degrees')
    p.add_argument('--fake-amp', type=float, nargs=2, default=[1.0, 1.0], help='dry run: angle of the half pulses / 90 degrees')
    p.add_argument('--fake-thermal', type=float, nargs=2, default=[0.05, 0.01], help='dry run: e and f at rest')
    p.add_argument('--dry-fault', default=None, choices=['frame', 'recovery', 'missing'])


def design(n):
    """Points for a quadratic form in n variables: the middle (three times), each alone, each pair on one side of both and on opposite sides."""
    e, out = np.eye(n), [np.zeros(n)] * 3
    for i in range(n):
        out += [e[i], -e[i]]
        for j in range(i):
            out += [(e[i] + e[j]) * 0.7, (e[i] - e[j]) * -0.7]
    return out


def curvature(group, names, rng):
    """H of the error per Clifford, r = v H v, for deviations v of the settings (degrees per half pulse; percent of
    the amplitude), without decoherence. A phase that is corrected too much acts as a shift of the other sign."""
    from types import SimpleNamespace
    seqs, m = [group.play(group.sequence(rng, 12), np.zeros((2, 2))) for _ in range(400)], 12
    H, e = np.zeros((len(names),) * 2), 1.5 * np.eye(len(names))

    def error(v):
        d = dict(zip(names, v))
        a = SimpleNamespace(fake_shift=[-d.get(k, 0.0) for k in NAMES], fake_amp=[1 + d.get(k, 0.0) / 100 for k in AMPS], fake_thermal=(1e-9, 1e-12), t1_us=1e9, tf_us=1e9, t2_us=1e9)
        return -np.log(1.5 * (FakeQutrit(a, 0.1, [(1.0, 1.0)], 0).run(seqs)[:, 0].mean() - 1 / 3)) / (1.5 * m)
    for i in range(len(names)):
        H[i, i] = error(e[i]) / 1.5 ** 2
        for j in range(i):
            H[i, j] = H[j, i] = (error(e[i] + e[j]) - error(e[i] - e[j])) / (4 * 1.5 ** 2)
    return H


class Plan:
    """Rows, sequences, their records in the memory, the list of shots."""
    add_list, write = RB.Plan.add_list, RB.Plan.write

    def __init__(self, args, g, step, results, fault=None):
        self.group, self.step = QT.Group(), step
        rng, frng = np.random.default_rng(args.seed), np.random.default_rng(args.seed + 1)
        base = dict(shift=np.radians(args.light_shift).reshape(2, 2), amp=0)
        self.scales = [(1.0, 1.0)]                             # amplitudes: pairs of table entries
        self.sets = []
        if args.tune:
            self.H = curvature(self.group, args.tune, np.random.default_rng(args.seed + 3))
            self.span = args.tune_span * np.sqrt(np.log(2) / (1.5 * args.tune_m * np.diag(self.H)))
        for u in design(len(args.tune)) if args.tune else []:
            s, c = dict(base, name='tune', shift=base['shift'].copy(), point=u * self.span), [1.0, 1.0]
            for n, x in zip(args.tune, s['point']):
                if n in NAMES:
                    s['shift'][NAMES.index(n) // 2, NAMES.index(n) % 2] += np.radians(x)
                else:
                    c[AMPS.index(n)] += float(x) / 100
            if tuple(c) not in self.scales:
                self.scales.append(tuple(c))
            s['amp'] = self.scales.index(tuple(c))
            self.sets.append(s)
        ms = [args.tune_m] if args.tune else args.lengths
        tails = ('none',) if args.tune else ('none', 'ge', 'ef ge')
        self.sets = self.sets or [dict(base, name='')]
        self.rows = [dict(set=0, m=0, ref=r, tail=t) for r, t in (('g', 'none'), ('e', 'ge'), ('ef ge', 'ef ge'), ('ge ef ge', 'ge ef ge'))]
        self.rows += [dict(set=k, m=m, ref=None, tail=t) for k in range(len(self.sets)) for m in ms for t in tails]
        random = {m: [self.group.sequence(rng, m) for _ in range(args.seqs)] for m in ms}          # the same ones in every set and for every tail
        self.image, self.kb, self.words, self.D, self.ngate, self.block, self.nsegs = [], 0, [], [], [], [], []
        for r in self.rows:
            s = self.sets[r['set']]
            seqs = [np.array([], int)] if r['ref'] else random[r['m']]
            r.update(first=len(self.words), n=len(seqs))
            for x in seqs:
                ts, ph = self.group.play(x, s['shift'])
                end = ph[-1] if len(ph) else 0.0
                ts, ph = np.append(ts, TAIL[r['tail']]).astype(int), np.append(ph, np.full(len(TAIL[r['tail']]), end))
                w = np.round(ph * TURN).astype(np.int64)
                inc, last = np.zeros(len(w), np.int64), [0, 0]
                for k, (t, v) in enumerate(zip(ts, w)):
                    inc[k], last[t] = v - last[t], v
                idx, inc = ts + 2 * s['amp'], inc % 2 ** 32
                if fault and not r['ref'] and r['m'] > 1:
                    k = int(frng.integers(1, len(idx) - len(TAIL[r['tail']])))
                    if fault == 'frame':
                        inc[k] = (inc[k] + 2 ** 30) % 2 ** 32
                    elif fault == 'recovery':
                        inc[-1 - len(TAIL[r['tail']])] += 2 ** 29
                    else:
                        idx, inc = np.delete(idx, k), np.delete(inc, k)
                data, length = self.encode(idx, inc)
                nseg = length[1]
                if nseg not in self.nsegs:
                    self.nsegs.append(nseg)
                self.words.append((self.kb, len(data)))
                self.D.append((args.head + length[0] + 1) & ~1)
                self.ngate.append(len(idx))
                self.block.append(3 * self.nsegs.index(nseg))
                self.image.append(data + bytes(-len(data) % 1024))
                self.kb += len(self.image[-1]) // 1024
        nr = len(self.rows)
        per_run = min(results, 1000) // nr * nr
        if not per_run:
            raise Q.Abort('%d rows: more than a run holds' % nr)
        order = np.concatenate([rng.permutation(nr) for _ in range(args.shots)])
        npass = np.repeat(np.arange(args.shots), nr)
        self.shot_row = order
        self.shot_seq = np.array([self.rows[r]['first'] + i % self.rows[r]['n'] for r, i in zip(order, npass)])
        self.runs = [np.arange(a, min(a + per_run, len(order))) for a in range(0, len(order), per_run)]
        self.lists = [self.add_list(self.shot_seq[r]) for r in self.runs]
        self.emu_list = self.add_list([r['first'] for r in self.rows])

    def encode(self, idx, inc):
        """FULL64 records, one per pulse, a pulse every ``step`` cycles: (bytes, (cycles, segments))."""
        from qick.qick2 import stream as S
        per = 60000 // self.step
        parts, out = [slice(a, a + per) for a in range(0, max(len(idx), 1), per)], b''
        for p in parts:
            i = idx[p]
            out += S.segment(S.FULL64, max(len(i), 1) * self.step, [(int(a), k * self.step, 0, 3, int(v)) for k, (a, v) in enumerate(zip(i, inc[p]))])
        n = max(len(idx), 1) * self.step
        return out, (n, len(parts))

    def decode(self, q):
        """Sequence q as it is in the memory: (table entry, frame phase in radians) of its pulses; frames start at 0."""
        kb, n = self.words[q]
        p, d, out = 0, self.back[kb * 1024:kb * 1024 + n], []
        while p < len(d):
            h = int.from_bytes(d[p:p + 8], 'little') & 0xFFFF
            out.append(np.frombuffer(d, '<u8', h, p + 8))
            p += 8 + 8 * h
        w = np.concatenate(out) if out else np.zeros(0, '<u8')
        i, turn, ph = (w & np.uint64(255)).astype(int), (w >> np.uint64(32)).astype(np.int64), np.zeros(len(w))
        for f in (0, 1):
            k = i % 2 == f
            ph[k] = np.cumsum(turn[k]) % 2 ** 32
        return i, ph / TURN


class FakeQutrit:
    """Three levels as a density matrix: half pulses with an angle error and light shifts, decay e -> g and f -> e, heating to the populations at rest, dephasing."""

    def __init__(self, args, dt_us, scales, seed):
        self.rng, self.a, self.shift = np.random.default_rng(seed), args, np.radians(args.fake_shift).reshape(2, 2)
        e, f = args.fake_thermal
        g, r1, r2 = 1 - e - f, 1 / args.t1_us, 1 / (args.tf_us or args.t1_us / 2)
        self.rest = np.array([g, e, f])
        up1, up2 = r1 * e / g, r2 * f / e
        M = np.array([[-up1, r1, 0], [up1, -r1 - up2, r2], [0, up2, -r2]]) * dt_us
        self.M = np.eye(3) + M + M @ M / 2
        out = -np.diag(M)
        ph = max(1 / args.t2_us - 0.5 * r1, 0) * dt_us                                            # pure dephasing: grows with the square of the levels' distance
        k = np.arange(3)
        self.off = np.exp(-(out[:, None] + out[None, :]) / 2 - ph * (k[:, None] - k[None, :]) ** 2)
        self.scales = scales

    def run(self, seqs):
        """Populations g, e, f after each of these (entries, phases)."""
        N = max(len(i) for i, _ in seqs)
        rho = np.zeros((len(seqs), 3, 3), complex)
        rho[:] = np.diag(self.rest)
        acc = np.zeros((len(seqs), 2))
        I, P = np.full((len(seqs), N), -1), np.zeros((len(seqs), N))
        for n, (i, p) in enumerate(seqs):
            I[n, :len(i)], P[n, :len(p)] = i, p
        di = np.arange(3)
        for k in range(N):
            for i in np.unique(I[:, k]):
                if i < 0:
                    continue
                n, t = np.nonzero(I[:, k] == i)[0], i % 2
                th = np.pi / 2 * self.a.fake_amp[t] * self.scales[i // 2][t]
                x = P[n, k] - acc[n, t]
                U = np.zeros((len(n), 3, 3), complex)
                U[:, di, di] = 1
                U[:, t, t] = U[:, t + 1, t + 1] = np.cos(th / 2)
                U[:, t, t + 1], U[:, t + 1, t] = -1j * np.sin(th / 2) * np.exp(-1j * x), -1j * np.sin(th / 2) * np.exp(1j * x)
                r = U @ rho[n] @ np.conj(U.transpose(0, 2, 1))
                p = np.einsum('nkk->nk', r).real @ self.M.T
                r = r * self.off
                r[:, di, di] = p
                rho[n] = r
                acc[n] += self.shift[t]
        return np.einsum('nkk->nk', rho).real


def tables(board, st, args, plan, env):
    """Table entries 2 a + t: the half pulse on transition t with the amplitudes of plan.scales[a]. Blocks as in q2t21."""
    from qick.qick2.player_emu import Fixed, Tables
    tb, mem = Tables(board.q2.player_cfg(st.t_drv['index'])), [env(args.drag_ns), env(args.ef_drag_ns)]
    n = len(mem[0])
    amp = (args.ge_half or args.pi_amp / 2, args.ef_half or (args.ef_amp or args.pi_amp / np.sqrt(2)) / 2)
    for s in plan.scales:
        for t in (0, 1):
            tb.pulse(freq=(st.fw_q, board.q2.freq_word(args.ef_freq))[t], phase=0, gain=board.gain_word(amp[t] * s[t]), env=t * n // 16, dur=n, frame=t, when='before', inc=0)
    e = np.concatenate(mem)
    st.check_drive_len(len(e), 'the pulse envelopes')
    board.q2.load_envelope(st.t_drv['index'], np.round(e.real).astype(int), np.round(e.imag).astype(int))
    stream, opens = [], {}
    for k, m in enumerate(plan.nsegs):
        opens[3 * k] = 0
        stream.append(3 * k + 1)
        tb.block([], length=args.head, next=Fixed(3 * k + 1))
        tb.block([], length=8, reps=m, next=Fixed(3 * k + 2))
        tb.block([], length=8)
    return tb, stream, opens, amp


def emulate(board, st, args, res, plan, words, drive, read, par):
    """One shot of every row on the image's emulator: the pulses and their phases must be those in the memory."""
    from qick.qick2 import top_emu
    tb, stream, opens = drive
    seqs = [r['first'] for r in plan.rows]
    n, relax = len(seqs), 2 * ((st.woff + st.nr // 16 + par[2] + 3000) // 2)
    em = top_emu.Q2Emu(board.desc)
    em.stream_memory(lambda off, k: plan.back[off:off + k])
    em.tables(st.t_drv['index'], (tb.cfg, tb), stream=stream, opens=opens)
    em.tables(st.t_read['index'], (read.cfg, read))
    em.template(st.ro['name'], 0, 0, 0, st.nsamp - 1)
    em.measure_with(lambda w: (0, 0, 0))
    r = em.run_conductor(words, params=[n, relax, par[2], plan.emu_list] + par[4:], until=sum(plan.D[q] + relax for q in seqs) + par[2] + 12000, max_instr=30_000_000)
    same = lambda i: (tb.pulses[i].freq, tb.pulses[i].gain, tb.pulses[i].env)       # noqa: E731
    T, want, wins, fr = r.marks[0], [], [], [0.0, 0.0]
    for q in seqs:
        i, ph = plan.decode(q)
        want += [(T + args.head + k * plan.step, same(a), (fr[a % 2] + p) % (2 * np.pi)) for k, (a, p) in enumerate(zip(i, ph))]
        for t in (0, 1):                                     # the frames go on from shot to shot
            if (i % 2 == t).any():
                fr[t] += ph[i % 2 == t][-1]
        wins.append(T + plan.D[q] + st.woff)
        T += plan.D[q] + relax
    tr, off = r.tones[st.t_drv['name']], board.desc['timing']['player_time_offset']
    got = [(e.t + tr.t0 - off, (e.freq, e.gain, e.env), (e.phase - e.freq * 16 * e.t) % 2 ** 32 / TURN) for e in tr.pulses]
    ok = [x[:2] for x in got] == [x[:2] for x in want]
    res.check('emulator: one shot of each of %d rows plays the pulses in the memory, at their times' % n, ok, len(got), len(want))
    if ok:
        d = np.array([a[2] - b[2] for a, b in zip(got, want)])
        t = np.array([a[1][0] != tb.pulses[0].freq for a in got]).astype(int)
        dev = max(float(np.abs(np.angle(np.exp(1j * (d[t == k] - d[t == k][0])))).max()) for k in (0, 1))        # each frame has some start
        res.check('emulator: with their phases', dev < 1e-6, '%.1e' % dev, 'rad')
    res.check('emulator: every window at its time', [w.T for w in r.windows] == wins and r.marks[-1] == S1.END | n, len(r.windows), n)
    res.check('emulator: no late, stale, underrun or overlap flag', not any(any(f.values()) for f in r.flags.values()), r.flags, 'none')


def limit(args, group, ns):
    """Error per Clifford of a qutrit that only waits: first order in the time, averaged over all states (T1 of e and f, dephasing)."""
    t, r1, r2 = ns / 1e3 * group.pulses, 1 / args.t1_us, 1 / (args.tf_us or args.t1_us / 2)
    ph = max(1 / args.t2_us - 0.5 * r1, 0)
    off = [(r1 / 2 + ph), (r2 / 2 + 4 * ph), ((r1 + r2) / 2 + ph)]
    return t * (r1 + r2 + 2 * sum(off)) / 12                       # 1 - F = (d^2 - sum of the diagonal of the channel) / (d (d + 1)), d = 3


def analyse(args, res, plan, row, seq, z, ns):
    ref = {r['ref']: i for i, r in enumerate(plan.rows) if r['ref']}
    zg, ze = z[row == ref['g']], z[row == ref['e']]
    ax = np.conj(ze.mean() - zg.mean()) / abs(ze.mean() - zg.mean())
    x = (z * ax).real
    h = F.gauss2_hist(x[row == ref['g']], x[row == ref['e']])
    if not res.check('the clouds of g and e are at least 2 sigma apart', h['ok'] and h['significant'], h['summary'], '>= 2'):
        return None
    q = {k: v[0] for k, v in h['params'].items()}
    cl = (q['mu_g'], q['mu_e']), (q['sigma_g'], q['sigma_e'])
    w = {i: LV.excited_weight(x[row == i], *cl) for i in range(len(plan.rows)) if (row == i).any()}
    if args.tune:
        k = [i for i, r in enumerate(plan.rows) if not r['ref']]
        u = [plan.sets[plan.rows[i]['set']]['point'] for i in k]
        y, dy = 1 - np.array([w[i][0] for i in k]), np.array([w[i][1] for i in k])
        L, m = np.linalg.cholesky(plan.H).T, args.tune_m
        model = lambda v: 1 / 3 + v[0] * np.exp(-1.5 * m * (((u - v[1:]) @ L.T) ** 2).sum(axis=1))        # noqa: E731
        u, far = np.array(u), 3 * plan.span
        v, C, chi2 = LV.least_squares(lambda v: (model(v) - y) / dy, [max(y.max() - 1 / 3, 0.05)] + [0.0] * len(far), [0.01, *-far], [0.7, *far], 100)
        err = np.sqrt(np.diag(C))[1:]
        for a, b, c, t in zip(u, y, dy, model(v)):
            print('    %s: P(g) %.3f(%.0f), fit %.3f' % (' '.join('%s %+.1f' % (n, x) for n, x in zip(args.tune, a)), b, 1000 * c, t))
        res.store('tune_points', u)
        res.store('tune_P_g', np.array([y, dy]))
        out = {}
        for n, b, e in zip(args.tune, v[1:], err):
            w_ = (args.light_shift[NAMES.index(n)] + b, e, 'deg') if n in NAMES else (1 + b / 100, e / 100, 'x the amplitude')
            out[n] = (float(w_[0]), float(w_[1]))
            print('  RESULT %s = %.4f +- %.4f %s' % (n, *w_))
            res.measure('%s: best value' % n, list(out[n]), w_[2])
        now = float(v[1:] @ plan.H @ v[1:])
        print('  RESULT the present settings cost %.1e per Clifford; what the errors of the new ones leave: %.1e; chi2 %.1f' % (now, np.trace(plan.H @ C[1:, 1:]), chi2 / max(len(y) - len(v), 1)))
        res.measure('error per Clifford from the present settings, and from the uncertainty of the new ones', [now, float(np.trace(plan.H @ C[1:, 1:]))])
        res.check('the computed curvature describes the points', chi2 / max(len(y) - len(v), 1) < 3, round(chi2 / max(len(y) - len(v), 1), 2), 'chi2 per dof < 3')
        res.check('the maximum is inside the range', (np.abs(v[1:]) < 1.5 * plan.span).all(), [round(float(b), 2) for b in v[1:] / plan.span], 'within 1.5 steps; else start again from it')
        return out
    rest = LV.populations(*zip(*(w[ref[t]] for t in ('g', 'e', 'ef ge', 'ge ef ge'))))
    show = lambda p: 'g %.3f(%.0f) e %.3f(%.0f) f %.3f(%.0f), sum %.3f(%.0f)' % tuple(b for n in ('g', 'e', 'f', 'total') for b in (p[n], 1000 * p['d' + n]))    # noqa: E731
    print('  at rest: %s; ef pulse error %.3f(%.0f)' % (show(rest), rest['x'], 1000 * rest['dx']))
    res.measure('populations at rest', rest)
    ms, ps = sorted({r['m'] for r in plan.rows if not r['ref']}), []
    for m in ms:
        a = np.array([w[next(i for i, r in enumerate(plan.rows) if not r['ref'] and (r['m'], r['tail']) == (m, t))] for t in ('none', 'ge', 'ef ge')])
        ps.append(LV.raw(1 - a[:, 0], a[:, 1], rest['x']))
        print('    %4d Cliffords: %s' % (m, show(ps[-1])))
    # the spread between sequences counts, not only the shots'
    y, dy = np.array([p['g'] * p['total'] for p in ps]), []
    for m, p in zip(ms, ps):
        sel = row == next(i for i, r in enumerate(plan.rows) if not r['ref'] and (r['m'], r['tail']) == (m, 'none'))
        u, inv = np.unique(seq[sel], return_inverse=True)
        means = np.bincount(inv, (x[sel] - cl[0][0]) / (cl[0][1] - cl[0][0])) / np.bincount(inv)
        dy.append(max(p['dg'], means.std(ddof=1) / np.sqrt(len(u))) if len(u) > 2 else p['dg'])
    f = RB.fit_decay(ms, y, dy)
    r, dr = (1 - f['p']) * 2 / 3, f['dp'] * 2 / 3
    lim, n = limit(args, plan.group, ns), plan.group.pulses
    print('  RESULT qutrit: error per Clifford %.3e +- %.1e, per half pulse %.3e +- %.1e (%.2f of %.1f ns per Clifford); coherence limit %.3e per Clifford; chi2 %.1f' % (r, dr, r / n, dr / n, n, ns, lim, f['chi2']))
    out = dict(r=r, dr=dr, per_pulse=r / n, limit=lim, fit={k: f[k] for k in ('p', 'dp', 'A', 'dA', 'B', 'dB', 'start', 'chi2')}, m=ms, populations=ps, rest=rest)
    res.measure('qutrit benchmarking', out)
    res.check('the decay is resolved', dr < r / 3 and f['dB'] < 0.2, '%.2e +- %.1e' % (r, dr), 'to better than 1/3; else longer sequences')
    res.check('a single exponential describes it', f['chi2'] < 4, round(f['chi2'], 2), 'chi2 per dof < 4', required=False)
    res.check('the end is near 1/3', abs(f['B'] - 1 / 3) < 0.12 + 3 * f['dB'], round(f['B'], 3), '1/3 +- 0.12', required=False)

    def draw(axs):
        for k, c in zip('gef', ('C0', 'C1', 'C2')):
            axs.errorbar(ms, [p[k] for p in ps], [p['d' + k] for p in ps], fmt='o-', color=c, label=k)
        axs.set_xscale('log')
        axs.set_xlabel('qutrit Cliffords')
        axs.set_ylabel('population')
        axs.legend()
    res.plot(draw)
    return out


def body(board, args, res):
    from qick.qick2 import player_drv as drv, stream_drv
    q2, d = board.q2, board.desc
    if not d.get('stream') or not (d.get('conductor') or {}).get('stream'):
        raise Q.Skip('this image has no streams from the conductor ([player] stream, [conductor] stream)')
    if None in (args.t1_us, args.t2_us, args.ef_freq):
        if not board.fake:
            raise Q.Abort('--t1-us, --t2-us and --ef-freq are required on a board')
        args.t1_us, args.t2_us, args.ef_freq = args.t1_us or 220.0, args.t2_us or 70.0, args.ef_freq or 1800.0
    if not args.tune and len(set(args.lengths)) < 4:
        raise Q.Abort('--lengths: at least four different ones')
    S1.readout_limit(board, args)
    st = QQ.Setup(board, args, res, need_avg=False)
    if drv.frame_count(d, st.t_drv['index']) < 2 or not d['tones'][st.t_drv['index']]['player']['params'].get('FRAMES'):
        raise Q.Skip('this image has no phase frames on the drive tone ([player] frames)')
    words = S1.program(board, args, res, 's3_rbstream')
    st.nsamp = 8 * int(round(args.window_ns * st.fs_adc / 8000.0))
    gate_ns = args.gate_ns or 4 * args.sigma_ns
    env = lambda dr: QQ.drag_env(args.sigma_ns, st.fs, dr, gate_ns / args.sigma_ns / 2)          # noqa: E731
    n = len(env(0.0))
    step, ns = n // 16, n / st.fs
    lead, relax, t0 = 4000, 2 * int(round(args.period_us * 1000 * st.g / 2)), time.time()
    if relax < st.woff + st.nr // 16 + lead + 2000:
        raise Q.Abort('--period-us is too short for the readout')
    plan = Plan(args, st.g, step, st.ro.get('results', 1024), args.dry_fault if board.fake else None)
    if 2 * len(plan.scales) > 200 or len(plan.nsegs) > 20:
        raise Q.Abort('too many amplitudes or too long sequences')
    secs = float(sum(plan.D[q] + relax for q in plan.shot_seq)) / (st.g * 1e9)
    print('  %d sequences in %.1f MB (%.1f s); %d rows, %d shots in %d runs, about %.0f s of play' % (len(plan.words), plan.kb / 1024, time.time() - t0, len(plan.rows), len(plan.shot_seq), len(plan.runs), secs))
    mem = stream_drv.Streams(q2, mem=stream_drv.FakeMem() if board.fake else None)
    mem.wait_memory()
    t1 = time.time()
    res.check('the memory reads back as written', plan.write(mem.mem, d['stream']['mem_bytes']), '%d KB' % plan.kb, 'equal')
    print('  written and read back in %.1f s (%.2f MB/s each way on average)' % (time.time() - t1, 2 * plan.kb / 1024 / max(time.time() - t1, 1e-3)))
    seqs = [plan.decode(q) for q in range(len(plan.words))]
    wrong = 0
    for r in plan.rows:                                       # as matrices, with the light shifts that the phases were made for
        if r['ref']:
            continue
        k, m = len(TAIL[r['tail']]), plan.sets[r['set']]['shift']
        for q in range(r['first'], r['first'] + r['n']):
            i, ph = seqs[q]
            t = i[:len(i) - k] % 2
            acc = np.cumsum(np.vstack([np.zeros(2), m[t]]), axis=0)[np.arange(len(t)), t]
            wrong += abs(QT.product(t, ph[:len(t)] - acc)[0, 0]) ** 2 < 1 - 1e-6
    res.check('every sequence in the memory brings g back to g', wrong == 0, wrong, 0)
    print('  memory written and checked after %.0f s' % (time.time() - t0))
    tb, stream, opens, amp = tables(board, st, args, plan, env)
    res.measure('half pulses: amplitude ge, ef; length', [amp[0], amp[1], '%.1f ns' % ns])
    read = S1.readout_tables(board, st)
    q2.ro_template(st.ro['index'], 0, st.pinc, 0, st.nsamp)
    q2.ro_skip_averaged_results(st.ro['index'], False)
    S1.clean_start(board, res, st.ro['index'])
    par = [0, relax, lead, 0, st.t_drv['index'], st.t_read['index'], st.ro['target'], 0, st.woff, 0]
    run = S1.Runner(board, args, res, st, words, [(st.t_drv['index'], tb, stream, opens), (st.t_read['index'], read, (), None)])
    if board.fake:
        emulate(board, st, args, res, plan, words, (tb, stream, opens), read, par)
        fq = FakeQutrit(args, ns / 1e3, plan.scales, args.seed + 2)
        pe = 1 - fq.run(seqs)[:, 0]
    used, z, D, npulse = [], [], np.array(plan.D), np.array(plan.ngate)
    for k, idx in enumerate(plan.runs):
        if run.out_of_time():
            res.note('stopped after %d of %d runs: --max-min %.1f' % (k, len(plan.runs), args.max_min))
            break
        q = plan.shot_seq[idx]
        start = np.concatenate([[0], np.cumsum(D[q][:-1] + relax)]) + D[q]
        rp = dict(tag=[0x8000 | i for i in range(len(idx))], t=start - start[0], seconds=float(start[-1] + relax) / (st.g * 1e9), drive=lambda rr, q=q: int(npulse[q].sum()),
                  read=len(idx), tail=float(D[q[-1]] + lead) / (st.g * 1e9))
        p, name = [len(idx), relax, lead, plan.lists[k]] + par[4:], 'run %d of %d' % (k + 1, len(plan.runs))
        if board.fake:
            y = S1.fake_blobs(fq.rng, (fq.rng.random(len(idx)) < pe[q]).astype(float))
            rr = [dict(tag=t, A=int(a) // 2, I=v.real, Q=v.imag, late=0, overlap=0) for t, a, v in zip(rp['tag'], start, y)]
            snap = {st.t_drv['index']: dict(pulses=sum(len(seqs[j][0]) for j in q)), st.t_read['index']: dict(pulses=len(idx))}
            rr = run.judge(p, rp, name, S1.END | len(idx), rr, snap, [])
        else:
            rr = run.play(p, rp, name)
        if rr is not None:
            used.append(idx)
            z += [complex(r['I'], r['Q']) for r in rr]
        if k % 5 == 0 or k == len(plan.runs) - 1:
            print('  %s, %.0f s' % (name, time.time() - run.t0))
    if not board.fake:
        s = mem.status()
        res.check('no memory read error', not s['read_error'] and not s['bad_header'], s, 'none')
    run.finish()
    if not used:
        res.note('no run without a fault: nothing to analyse')
        return
    used, z = np.concatenate(used), np.array(z)
    for a, b in (('row', plan.shot_row[used]), ('sequence', plan.shot_seq[used]), ('I', z.real), ('Q', z.imag)):
        res.store('shot_' + a, b)
    res.measure('rows', plan.rows)
    out = analyse(args, res, plan, plan.shot_row[used], plan.shot_seq[used], z, ns)
    if board.fake and out:
        if args.tune:
            for n, (v, dv) in out.items():
                want = args.fake_shift[NAMES.index(n)] if n in NAMES else 1 / args.fake_amp[n == 'amp_ef']
                res.check('planted: %s comes back' % n, abs(v - want) < 4 * dv, '%.3f +- %.3f' % (v, dv), round(want, 4))
        elif np.allclose(args.fake_shift, args.light_shift) and args.fake_amp == [1.0, 1.0]:
            res.check('planted: only decoherence, so the coherence limit comes back', abs(out['r'] - out['limit']) < 4 * out['dr'] + 0.05 * out['limit'], '%.2e +- %.1e' % (out['r'], out['dr']), '%.2e' % out['limit'])


if __name__ == '__main__':
    sys.exit(Q.main('q2t27_qutrit', __doc__, add_args, body))
