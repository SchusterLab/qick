#!/usr/bin/env python3
"""q2seq: measurements described by labdev's sequence description, on a QICK II image (the board side of labdev's QICK II backend).

    q2seq.py --image DIR --out DIR --cfg FILE|JSON [--dry-run]

--cfg: a description (or a list of them) as labdev's generic program takes it: JSON, a file with it, or z:<base64 of the zlib-compressed JSON>.
qick.qick2.seq compiles it (what it takes, and how it differs from a tProc image, is in its docstring); sw/s3_seq.c plays it.

--cfg-z TEXT: one description, base64 of the zlib-compressed JSON, and its arrays go to out.npz: what labdev calls, as the image's entry 'qexp'
(agreed on yap #6624). When nothing could be measured the last line on stderr is the reason.

Per description k the arrays qexp.run returns go to seq_<k>.npz, with rounds also round_i and round_q (rounds, points), each round's own average. Every run is checked: flags, each window's time and tag, each player's number
of pulses (with the reset pulses the readout's bits asked for). A run with a fault is taken again, at most twice in all; more end the job.
Lines for the caller start with 'SEQ ': 'SEQ round {json}' after each averaging round (done, rounds, the running average), 'SEQ done {json}'.

--dry-run: the tables are played pulse by pulse by the image's emulator and must be the description's; the readouts then show a simulated
qubit (--fake: JSON with f_q, f_r, pi_amp, sigma_us, t1, t2, alpha, chi, kappa, sep_noise, delay_us), so that a sweep can be fitted."""
import base64
import json
import os
import sys
import time
import zlib

import numpy as np

import q2_harness as Q
import q2_qubit as QQ
import q2_shots as S1


def add_args(p):
    p.add_argument('--cfg', default=None, help='description(s): JSON, a file, or z:<base64 of zlib>')
    p.add_argument('--cfg-z', default=None, metavar='TEXT', help='one description, compressed; the result is out.npz')
    p.add_argument('--program', default=None, help='the conductor program (default: s3_seq.hex of the bundle, or built here)')
    p.add_argument('--dac-att', type=float, nargs=2, default=(0.0, 0.0), metavar=('ATT1', 'ATT2'))
    p.add_argument('--dac-filter', default='bypass')
    p.add_argument('--adc-att', type=float, default=0.0)
    p.add_argument('--adc-filter', default='bypass')
    p.add_argument('--max-min', type=float, default=600.0, help='take no new run after this many minutes')
    p.add_argument('--fake', default='{}', help='dry run: the simulated qubit')


def read_cfg(x):
    if x.startswith('z:'):
        x = zlib.decompress(base64.b64decode(x[2:])).decode()
    elif os.path.exists(x):
        x = open(x).read()
    c = json.loads(x)
    return c if isinstance(c, list) else [c]


def say(what, d):
    print('SEQ %s %s' % (what, json.dumps(d)), flush=True)


class Machine:
    """What stays the same from one description to the next: the program, the runner, the cards."""

    def __init__(self, board, args, res):
        self.board, self.args, self.res = board, args, res
        self.words = S1.program(board, args, res, 's3_seq')
        self.set, self.runner, self.ro = {}, None, None

    def settings(self, plan):
        b, a = self.board, self.args
        b.will_drive([b.desc['tones'][t] for t in plan.tones])
        for c, f in plan.freqs.items():
            if c not in self.set:
                b.set_dac_card(c, *a.dac_att, filt=QQ.filt(a.dac_filter))
            zone = {b.top.nyquist_zone(x, plan.c.fs) for x in f}
            if self.set.get(c) != zone:
                b.dac_zone(c, sorted(f))
                self.set[c] = zone
        ro = plan.c.adc
        if self.ro != ro['index']:
            b.set_ro_card(ro['index'], a.adc_att, QQ.filt(a.adc_filter))
            S1.clean_start(b, self.res, ro['index'])
            self.ro = ro['index']
            from types import SimpleNamespace
            self.runner = S1.Runner(b, a, self.res, SimpleNamespace(ro=ro), self.words, [])

    def load(self, ch, passes):
        q2 = self.board.q2
        for i, (pinc, phase, n, thr, wen) in enumerate(ch.templates):
            q2.ro_template(self.ro, i, pinc, phase, n, thr=thr, weights=wen)
        q2.cond_write(4096, ch.events)
        self.runner.tables = [(t, tb, (), None) for t, tb in ch.tables.items()]

    def play(self, plan, ch, passes, what):
        """One run: complex sums per sample (passes, rows, windows), or None after a fault."""
        tags, t, count, cond, secs = ch.expected(passes)
        pulses = dict(count)

        def want(rr):
            got = dict(pulses)
            for w, tone, n, need in cond:
                got[tone] += n * (int(rr[w]['bit']) == need)
            return got
        job = dict(tag=tags, t=t, seconds=secs, pulses=want, tail=(max(r['period'] for r in ch.rows)) / (plan.c.g * 1e6) if secs < 1 else 0.01)
        n = np.array([w['n'] for r in ch.rows for w in r['wins']], float)
        if self.board.fake:
            rr = self.fake.run(plan, ch, passes, tags, t)
            rr = self.runner.judge([passes * len(ch.rows)], job, what, S1.END | passes * len(ch.rows), rr, {t: dict(pulses=k) for t, k in want(rr).items()}, [])
        else:
            self.load(ch, passes)
            rr = self.runner.play(ch.params(passes), job, what)
        if rr is None:
            return None
        half = np.array([0.5 if w['weighted'] else 1.0 for r in ch.rows for w in r['wins']])
        z = np.array([complex(r['I'], r['Q']) for r in rr]).reshape(passes, -1) / n * half     # weights: labdev's scale, 2^-16 where the readout has 2^-15
        return z.reshape(passes, len(ch.rows), -1)

    def measure(self, cfg, k, of=1):
        from qick.qick2 import seq
        b, t0 = self.board, time.time()
        try:
            plan = seq.Plan(b.desc, cfg, b.q2.player_cfg)
        except ValueError as e:                                                  # Unsupported is one
            raise Q.Abort('%s' % e)
        self.settings(plan)
        for t, e in plan.envelopes.items():
            b.q2.load_envelope(t, np.round(e.real).astype(int), np.round(e.imag).astype(int))
        if plan.c.weights and not b.fake:
            b.q2.ro_weights(plan.c.adc['index'], plan.c.weights['re'], plan.c.weights['im'])
        reps, rounds = plan.reps, plan.rounds
        print('seq %d: %d points in %d chunks, %d shots each in %d rounds, about %.1f s of play' % (k, len(plan.rows), len(plan.chunks), reps * rounds, rounds, plan.seconds(reps * rounds)))
        if b.fake:
            self.fake = Fake(self, plan)
        t1, runs, all_z = time.time(), 0, []
        for r in range(rounds):
            got = [[] for _ in plan.chunks]
            left = [reps] * len(plan.chunks)
            while any(left):
                for i, ch in enumerate(plan.chunks):
                    m = min(left[i], max(1, seq.RESULTS // ch.nwin))
                    if not m:
                        continue
                    if self.runner.out_of_time():
                        raise Q.Abort('--max-min is over')
                    z = self.play(plan, ch, m, 'seq %d' % k)
                    runs += 1
                    if z is None:
                        if len(self.runner.bad) > 2:
                            raise Q.Abort('more than two runs with a fault')
                        continue                                                 # this one again
                    got[i].append(z)
                    left[i] -= m
            all_z.append(np.concatenate([np.concatenate(x) for x in got], axis=1))
            if (rounds > 1 or of > 1) and len(plan.rows) <= 5000:
                m = np.mean([seq.mean(plan, z) for z in all_z], axis=0)
                say('round', dict(k=k, of=of, done=r + 1, rounds=rounds, x=None if plan.x is None else plan.x.tolist(), i=m.real.tolist(), q=m.imag.tolist()))
        out = seq.collect(plan, np.concatenate(all_z) if rounds > 1 else all_z[0])
        if rounds > 1:
            m = np.array([seq.mean(plan, z) for z in all_z])
            out.update(round_i=m.real, round_q=m.imag)
        f = os.path.join(self.args.out, 'out.npz' if self.args.cfg_z else 'seq_%d.npz' % k)
        os.makedirs(self.args.out, exist_ok=True)
        np.savez(f, **out)
        d = dict(k=k, file=os.path.basename(f), points=len(plan.rows), runs=runs, compile_s=round(t1 - t0, 3), run_s=round(time.time() - t1, 3), play_s=round(plan.seconds(reps * rounds), 3))
        self.res.measure('seq %d' % k, d)
        say('done', d)


# ------------------------------------------------------------------------------------------------ dry run: emulator and a simulated qubit
class Fake:
    """The chunk's program on the emulator (what it plays is compared with the plan), and a qubit behind a resonator that sees those pulses."""

    def __init__(self, m, plan):
        self.m, self.board, self.plan, self.done = m, m.board, plan, {}
        f = dict(f_q=3563.6, f_r=750.1, pi_amp=0.08, sigma_us=0.035, t1=40.0, t2=20.0, alpha=-200.0, chi=0.6, kappa=0.8, noise=0.25, delay_us=0.0, seed=1)
        f.update(json.loads(m.args.fake))
        self.f, self.rng = f, np.random.default_rng(f['seed'])
        c = plan.c
        area = float(np.sum(np.exp(-(np.arange(-2, 2, 0.01) ** 2) / 2)) * 0.01) * f['sigma_us'] * 1e3
        self.fq = dict(f_q=f['f_q'], T1=f['t1'], T2=f['t2'], alpha=f['alpha'], omega=np.pi / (f['pi_amp'] * area), thermal=0.0)
        self.sims = {t: QQ.QubitSim(self.fq, self.board.q2.player_cfg(t), c.fs / 1e3, e) for t, e in plan.envelopes.items()}

    def emulate(self, ch, bit):
        """One pass of the chunk with every deciding bit = ``bit``: the pulses of every shot (as events), checked against the plan."""
        from qick.qick2 import top_emu
        d, c = self.board.desc, self.plan.c
        em = top_emu.Q2Emu(d)
        for i, tb in ch.tables.items():
            em.tables(i, (tb.cfg, tb))
        for i, (pinc, phase, n, thr, wen) in enumerate(ch.templates):
            em.template(c.adc['name'], i, pinc, phase, n - 1, thr=thr, wen=wen)
        em.measure_with(lambda w: (0, 0, bit))
        left = np.random.default_rng(len(ch.events)).integers(0, 1 << 32, 1024)               # on a board an earlier program's words are there, not zeros
        words = list(self.m.words) + left[len(self.m.words):].tolist() + ch.events
        r = em.run_conductor(words, params=ch.params(1), until=sum(x['period'] for x in ch.rows) + 20000, max_instr=60_000_000)
        off, T, why, shots = d['timing']['player_time_offset'], r.marks[0], [], []
        plays = {**r.tones, **r.trigs}
        got = {i: [dict(T=e.t + plays[c.out_name(i)].t0 - off - T, t=e.t, tAbs=e.tAbs, freq=e.freq, phase=e.phase, gain=e.gain, env=e.env, dur=e.dur, frate=0, grate=0)
                   for e in plays[c.out_name(i)].pulses] if c.out_name(i) in plays else [] for i in ch.tables}
        want, wins, at = {i: [] for i in ch.tables}, [], 0
        for x in ch.rows:
            for i, t, p in x['pulses'] + [(i, t, p) for _, i, rec, need in x['decide'] if need == bit for t, p in rec]:
                if p['dur']:
                    want[i].append((at + t, p.get('freq', 0), x['ledger'].get((i, t), p.get('phase', 0)), p['gain'], p.get('env', 0), p['dur']))
            wins += [at + w['t'] for w in x['wins']]
            at += x['period']
        for i in ch.tables:
            have = sorted((e['T'], e['freq'], (e['phase'] - e['freq'] * 16 * e['t']) % 2 ** 32, e['gain'], e['env'], e['dur']) for e in got[i] if e['dur'])
            if have != sorted(want[i]):
                j = next((j for j, (a, b) in enumerate(zip(have, sorted(want[i]))) if a != b), min(len(have), len(want[i])))
                why.append('tone %s: %d pulses, %d planned; the first that differs: %s, planned %s' % (c.out_name(i), len(have), len(want[i]), have[j:j + 1], sorted(want[i])[j:j + 1]))
        if [w.T - T for w in r.windows] != sorted(wins):
            why.append('%d windows, %d planned, or at other times' % (len(r.windows), len(wins)))
        if [w.tag for w in r.windows] != ch.expected(1)[0]:
            why.append('tags')
        why += ['%s %s' % (k, a) for k, f in r.flags.items() for a, b in f.items() if b]
        if r.marks[-1] != S1.END | len(ch.rows):
            why.append('end mark')
        key = 'on the emulator every pulse and window is the description\'s, no flag (reset bits %d)' % bit
        if why or key not in [x['name'] for x in self.m.res.checks]:
            self.m.res.check(key, not why, why, 'none')
        off = {i: (T + d['timing']['player_time_offset'] - plays[c.out_name(i)].t0) * 16 if c.out_name(i) in plays else 0 for i in ch.tables}
        return got, off

    def signal(self, w, reads, state):
        """The window's mean per sample with the qubit in ``state``."""
        f, c = self.f, self.plan.c
        end = w['t'] + w['length']
        parts = [(min(end, p['T'] + p['dur'] / 16) - max(w['t'], p['T']), p) for p in reads]
        parts = [(n, p) for n, p in parts if n > 0]
        if len(parts) > 1:                                                       # a pulse of segments: each for its part of the window
            return sum(n * self.signal(dict(w, t=p['T'], length=0), [p], state) for n, p in parts) / sum(n for n, _ in parts)
        for p in sorted(reads, key=lambda p: -p['T']):                           # the last one before the window
            if p['T'] <= w['t'] < p['T'] + p['dur'] / 16 + 1200:
                miss = ((w['pinc'] - self.board.q2.ro_word_for(p['freq']) + 2 ** 31) % 2 ** 32 - 2 ** 31) / 2 ** 32
                fr = p['freq'] / 2 ** 32 * c.fs
                return 1000.0 * p['gain'] / 32767.0 * (1 - 0.7 / (1 + 2j * (fr - f['f_r'] + state * f['chi']) / f['kappa'])) * np.sinc(miss * w['n']) * np.exp(2j * np.pi * (p['base'] - fr * f['delay_us']))
        return 0j

    def run(self, plan, ch, passes, tags, t):
        if id(ch) not in self.done:
            self.done[id(ch)] = self.emulate(ch, 0)
            if any(r['decide'] for r in ch.rows):                                # what plays for outcome 1, marked and added
                (a, off), (b, off1) = self.done[id(ch)], self.emulate(ch, 1)
                self.done[id(ch)] = ({i: a[i] + [dict(e, t=e['t'] + (off1[i] - off[i]) // 16, one=True) for e in b[i]] for i in a}, off)
        got, off = self.done[id(ch)]
        c, f, rr = plan.c, self.f, []
        rt = c.read['index']
        rows, at = [], 0
        for r in ch.rows:                                                        # per row: its pulses (T from the shot's start) and windows
            mine = {i: [dict(e, T=e['T'] - at) for e in x if at <= e['T'] < at + r['period'] - 100] for i, x in got.items()}
            reads = [dict(e, base=((e['phase'] - e['freq'] * 16 * e['t']) % 2 ** 32) / 2 ** 32) for e in mine.get(rt, []) if not e.get('one')]
            rows.append((r, at, mine, reads))
            at += r['period']
        tones = [i for i in ch.tables if i != rt and i in plan.tones] or [rt]
        plain = [self.state_before(r, a, mine, tones, off, {}) for r, a, mine, reads in rows]
        k = 0
        for _ in range(passes):
            for (r, a, mine, reads), pe in zip(rows, plain):
                bits = {}
                for j, w in enumerate(r['wins']):
                    if j:
                        pe_j = self.state_before(r, a, mine, tones, off, bits, upto=j, last=st)
                    else:
                        pe_j = pe
                    st = int(self.rng.random() < pe_j)
                    z = self.signal(w, reads, st)
                    z += f['noise'] * 1000.0 * abs(reads[0]['gain'] if reads else 0) / 32767.0 * (self.rng.normal() + 1j * self.rng.normal()) * (0.0 if f['noise'] == 0 else 1.0)
                    if w['weighted']:                                           # a steady signal
                        z *= (plan.c.weights['re'] + 1j * plan.c.weights['im']).mean() / 32768
                    bits[j] = int(z.real * w['n'] >= w['thr'])
                    rr.append(dict(tag=tags[k], A=int(t[k]) // 2, I=int(round(z.real * w['n'])), Q=int(round(z.imag * w['n'])), bit=bits[j], late=0, overlap=0))
                    k += 1
        return rr

    def state_before(self, r, at, mine, tones, off, bits, upto=0, last=0):
        """P(e) at window ``upto``: from g at the shot's start, or from the state ``last`` the window before found."""
        t1 = r['wins'][upto]['t']
        t0 = r['wins'][upto - 1]['t'] if upto else -1
        need = [{(i, t): w for w, i, rec, n in r['decide'] if n == k for t, _ in rec} for k in (0, 1)]

        def plays(i, e):
            x = (i, e['T'])
            return x in need[1] and bits.get(need[1][x]) == 1 if e.get('one') else x not in need[0] or bits.get(need[0][x]) == 0
        ev = [dict(e, mem=self.sims[i].env) if i in self.sims else dict(e) for i in tones for e in mine.get(i, []) if t0 <= e['T'] < t1 and plays(i, e)]
        key = (id(r), upto, last, tuple(sorted((e['T'], bool(e.get('one'))) for e in ev)))
        if key not in self.__dict__.setdefault('_pe', {}):
            i = tones[0]
            sim = self.sims.get(i) or next(iter(self.sims.values()))
            self._pe[key] = sim.run(ev, (t1 + at) * 16 + off[i], start=(last, (t0 + at) * 16 + off[i]) if upto else None) if ev or upto else 0.0
        return self._pe[key]


def body(board, args, res):
    if (args.cfg is None) == (args.cfg_z is None):
        raise Q.Abort('--cfg or --cfg-z: one of them')
    cfgs = read_cfg(args.cfg if args.cfg_z is None else 'z:' + args.cfg_z)
    m = Machine(board, args, res)
    for k, cfg in enumerate(cfgs):
        m.measure(cfg, k, len(cfgs))
    if m.runner:
        m.runner.finish()


def run(argv=None, held=None):
    """One call of the entry; when it fails the last line on stderr is the reason."""
    why = ['no reason was given: see stdout']

    def told(board, args, res):
        try:
            body(board, args, res)
            why[0] = '; '.join('%s: %s' % (c['name'], c['value']) for c in res.checks if not c['ok'])
        except Exception as e:
            why[0] = '%s' % e
            raise
    code = Q.main('q2seq', __doc__, add_args, told, argv=argv, held=held)
    if code:
        print(' '.join(why[0].split()), file=sys.stderr)
    return code


if __name__ == '__main__':
    Q.main_again(run)
