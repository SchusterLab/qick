#!/usr/bin/env python3
"""Q2T29 several qubits at the same time, each with its own sequences: randomized benchmarking, T1, Ramsey and echo, over and over.

For images with [player] stream and [conductor] stream. One player can play a qubit's gates and its readout pulse
(firmware/qick2/setups/bf1-four-chips.toml: 4 chips x 3 qubits), or the readout pulse has a tone of its own (bf5.toml). --lanes FILE (JSON): {"lanes": [{...}, ..]}, one entry per qubit:
  name, tone, readout                      which player and which readout of the image
  read_tone                                the player of the readout pulse, if it is another one (default: the image's only tone named for
                                           the readout; without one, the lane's tone)
  f_q (MHz), pi_amp, sigma_ns, drag_ns     the pi pulse: Gaussian of 4 sigma; the 90 degree gates have half its amplitude,
                                          or half_amp if the lane has it (q2t30_cal's step fine)
  f_r (MHz), amp_r, read_us, woff_ns, window_ns       readout pulse, and the window after the pulse's start
  t1_us, t2_us, t2e_us                     rough values: they set the delays, the sequence lengths and the wait between shots
  optional: gap_ns (RB: a rest after every gate), half_only (true: RB from 90 degree gates alone, a 180 is two of them), pi_phase_deg (added to the 180 degree gates' phase:
            a line that saturates turns them against the 90 degree ones), rb_max (Cliffords), dac_att [dB, dB], dac_filter, adc_att (dB), adc_filter

Every shot all lanes play, each a sequence drawn from its own list, and all sequences end at one common time, when all qubits are read together.
A sequence is a stream in the PL memory (one record per gate with the time to the next one and an added phase), so the player's tables
hold only six gates and the readout pulse, and lanes with different experiments do not know of each other. The order of every lane's list is random and independent
of the others': what one qubit does to another averages over all combinations.

Rows of a lane: g and e (references, --ref-weight shots each per pass), T1, Ramsey (the last pulse's phase advances by --cycles turns per T2*), echo, and RB with
--seqs random sequences per length. The results are cut into slices of --slice-min minutes; every slice gives T1, T2*, the frequency, T2 echo and the
error per Clifford of every qubit, so this follows them in time. Frequency: qubit - drive, from the Ramsey fringe (range: below the planted turn rate).

Checked: all sequences read back from the memory and multiplied out (RB must give the identity); every window's time and tag, every player's
number of pulses and every flag in every run. A run with a fault is not used and fails the test. Tones that share a DAC: the sum of their largest amplitudes must stay
within the limit. Dry run: some shots on the image's emulator, pulse by pulse; all shots on simulated qubits, whose planted values must
come back. --dry-fault swap (two lanes' sequences exchanged) | delay (one lane's delays 30 % longer) must be seen.
"""
import json
import sys
import time

import numpy as np

import q2_harness as Q
import q2_levels as LV
import q2_qubit as QQ
import q2_shots as S1
import q2t21_rb as RB

GATES = RB.GATES
NEED = ('name', 'tone', 'readout', 'f_q', 'pi_amp', 'sigma_ns', 'f_r', 'amp_r', 'read_us', 'woff_ns', 'window_ns', 't1_us', 't2_us', 't2e_us')
HEAD = 4096                                  # G cycles from opening a stream to its first segment
TAIL = 40                                    # from the end of a sequence to the readout: the player's closing block (8) and room for the next start
SEG = 60000                                  # longest grid segment
X180, X90 = GATES.index('x180'), GATES.index('x90')


def add_args(p):
    p.add_argument('--lanes', required=True, help='the qubits: a JSON file, or the JSON text itself')
    p.add_argument('--only', nargs='+', default=None, metavar='NAME', help='only these lanes')
    p.add_argument('--exp', nargs='+', default=['t1', 'ramsey', 'echo', 'rb'], choices=['t1', 'ramsey', 'echo', 'rb'])
    p.add_argument('--points', type=int, nargs=4, default=[12, 24, 10, 7], metavar=('T1', 'RAMSEY', 'ECHO', 'RB'))
    p.add_argument('--cycles', type=float, default=2.0, help='turns of the last Ramsey pulse per T2*')
    p.add_argument('--seqs', type=int, default=20, help='random sequences per RB length')
    p.add_argument('--ref-weight', type=int, default=3)
    p.add_argument('--relax-us', type=float, default=None, help='from a readout to the next shot\'s earliest pulse (default 5 x the longest T1)')
    p.add_argument('--shots-run', type=int, default=1000)
    p.add_argument('--lists', type=int, default=4, help='different random orders, played in turn')
    p.add_argument('--max-min', type=float, default=10.0, help='take no new run after this many minutes')
    p.add_argument('--slice-min', type=float, default=5.0)
    p.add_argument('--runs', type=int, default=None, help='stop after this many runs (dry run: default 24)')
    p.add_argument('--lead', type=int, default=40000, help='G cycles the commands of a shot are ahead')
    p.add_argument('--program', default=None, help='the conductor program (default: s3_lanes.hex of the bundle, or built here)')
    p.add_argument('--zone', type=int, default=None, choices=[1, 2])
    p.add_argument('--seed', type=int, default=29)
    p.add_argument('--emulate', type=int, default=4, help='dry run: shots on the emulator')
    p.add_argument('--fake-gate-error', type=float, default=5e-4)
    p.add_argument('--fake-sep', type=float, default=4.0, help='dry run: distance of the readout clouds in sigma')
    p.add_argument('--dry-fault', default=None, choices=['swap', 'delay'])


# ------------------------------------------------------------------------------------------------ sequences
def seg_pulse(p, length, turns=0.0):
    from qick.qick2 import stream as S
    return S.segment(S.SHORT32, int(length), [(p, 0, int(round(turns % 1 * 2 ** 32)) & 0xFFFFFFFF)])


def seg_rest(length):
    from qick.qick2 import stream as S
    return S.segment(S.SHORT32, int(length), [])


def seg_gates(gates, step, per):
    """Gates back to back, as grid segments of at most SEG cycles."""
    from qick.qick2 import stream as S
    g = np.full(len(gates) * per, S.REST, np.uint8)
    g[::per] = gates
    n = SEG // step // per * per
    return [S.segment(S.GRID8, step * len(g[a:a + n]), g[a:a + n], step) for a in range(0, len(g), n)]


def read_back(data):
    """(pulses [(G cycles from the start, gate, turns)], length, number of segments) of a sequence in the memory."""
    from qick.qick2 import stream as S
    out, t, p, n = [], 0, 0, 0
    while p < len(data):
        h = int.from_bytes(data[p:p + 8], 'little')
        cnt, ln, fmt, step = h & 0xFFFF, h >> 16 & 0xFFFFFF, h >> 40 & 3, h >> 42 & 255
        if h >> 50 != S.MAGIC:
            raise Q.Abort('no header where one is due')
        if fmt == S.GRID8:
            g = np.frombuffer(data, np.uint8, ln // step, p + 8)
            k = np.nonzero(g != S.REST)[0]
            out += [(t + step * int(i), int(g[i]), 0.0) for i in k]
            size = len(g)
        else:
            w = np.frombuffer(data, '<u4', cnt, p + 8)
            d = np.cumsum(w >> 8 & 255)
            out += [(t + int(a), int(b & 255), float(b >> 16) / 65536) for a, b in zip(d, w)]
            size = 4 * cnt
        p += 8 + size + -size % 8
        t += ln
        n += 1
    return out, t, n


class Lane:
    """One qubit: its tables, rows and sequences."""

    def __init__(self, board, args, spec, k, group):
        miss = [x for x in NEED if x not in spec]
        if miss:
            raise Q.Abort('lane %s: missing %s' % (spec.get('name', k), ', '.join(miss)))
        self.__dict__.update({x: spec[x] for x in NEED})
        self.spec, self.k, self.drag_ns = spec, k, spec.get('drag_ns', 0.0)
        q2, d = board.q2, board.desc
        self.board, self.t, self.ro = board, q2.tone(self.tone), q2.readout(self.readout)
        self.g, self.fs = d['clocks']['G_MHz'] / 1e3, d['clocks']['dac_fs_MSps'] / 1e3
        ros = [t for t in d['tones'] if Q.is_readout_tone(d, t)]
        if spec.get('read_tone') is None and len(ros) > 1:
            raise Q.Abort('lane %s: read_tone is missing (this image has %s)' % (self.name, ', '.join(t['name'] for t in ros)))
        self.tr = q2.tone(spec['read_tone']) if spec.get('read_tone') is not None else ros[0] if ros else self.t
        self.shared = self.tr['index'] == self.t['index']                        # one player for gates and readout
        self.tones = [self.t] if self.shared else [self.t, self.tr]
        for t in self.tones:
            if t.get('multi'):
                raise Q.Abort('tone %s is a multi-tone block' % t['name'])
        fs_adc = d['clocks']['adc_fs_MSps']
        self.nsamp = 8 * int(round(self.window_ns * fs_adc / 8000.0))
        self.woff = 2 * (int(round(self.woff_ns * self.g)) // 2)
        self.env = QQ.drag_env(self.sigma_ns, self.fs, self.drag_ns)
        self.L = len(self.env) // 16                                             # a gate, G cycles
        words = self.tr['generator']['env_words']
        self.flat = min(words - self.L * self.shared, 256)                                     # the readout pulse: this flat piece over and over
        if self.flat < 16 or self.L > self.t['generator']['env_words']:
            raise Q.Abort('lane %s: gates of %d words leave no room in the envelope memory (%d)' % (self.name, self.L, words))
        self.nread = -(-int(round(self.read_us * 1e3 * self.g)) // self.flat)
        self.rlen = self.nread * self.flat
        if self.woff + self.nsamp // 4 > self.rlen + 400:
            raise Q.Abort('lane %s: the window ends after the readout pulse' % self.name)
        if np.abs(self.env.imag).max() > 32767:
            raise Q.Abort('lane %s: drag_ns is too large' % self.name)
        self.f_gen, self.pinc, _ = q2.matched_freq_words(self.f_r)
        self.plan(args, group)

    def plan(self, args, group):
        rng, g, L = np.random.default_rng([args.seed, self.k]), self.g, self.L
        us = lambda t: int(round(t * 1e3 * g))                                   # noqa: E731
        nt, nr, ne, nb = args.points
        stretch = 1.3 if args.dry_fault == 'delay' and self.board.fake and self.k == 0 else 1.0
        self.rows = [dict(exp='g', x=0.0), dict(exp='e', x=0.0)]
        seqs = [[[seg_rest(64)]], [[seg_pulse(X180, L)]]]
        if 't1' in args.exp:
            for t in np.geomspace(0.03, 3.5, nt) * self.t1_us:
                w = us(t)
                self.rows.append(dict(exp='t1', x=(w + TAIL) / g / 1e3))
                seqs.append([[seg_pulse(X180, L + int(w * stretch))]])
        self.rate = args.cycles / self.t2_us                                     # turns per us of the last pulse's phase
        if 'ramsey' in args.exp:
            for t in np.linspace(0.02, 2.5, nr) * self.t2_us:
                w = us(t)
                x = (w + L) / g / 1e3                                            # from pulse to pulse
                self.rows.append(dict(exp='ramsey', x=x))
                seqs.append([[seg_pulse(X90, L + int(w * stretch)), seg_pulse(X90, L, self.rate * x)]])
        if 'echo' in args.exp:
            for t in np.geomspace(0.05, 3.0, ne) * self.t2e_us:
                w = us(t / 2)
                self.rows.append(dict(exp='echo', x=2 * (w + L) / g / 1e3))
                w = int(w * stretch)
                seqs.append([[seg_pulse(X90, L + w), seg_pulse(X180, L + w), seg_pulse(X90, L)]])
        group = self.group = RB.halves(group) if self.spec.get('half_only') else group
        self.step, self.per = RB.grid(L + int(round(self.spec.get('gap_ns', 0.0) * g)))
        self.slot = self.step * self.per
        ng = float((group[0] != RB.NONE).sum(axis=1).mean())
        self.limit = RB.gate_error_time(self.slot / g, self.t1_us, self.t2e_us)                  # per gate, from coherence (echo)
        if 'rb' in args.exp:
            top = self.spec.get('rb_max') or min(1500, max(20, 1.5 / (ng * (self.limit + 2e-4))))
            for m in sorted(set(np.round(np.geomspace(1, top, nb)).astype(int))):
                self.rows.append(dict(exp='rb', x=float(m)))
                seqs.append([seg_gates(s, self.step, self.per) if len(s) else [seg_rest(64)] for s in RB.sequences(rng, int(m), args.seqs, group)])
        self.data = [[b''.join(s) for s in r] for r in seqs]
        self.weights = np.array([args.ref_weight if r['exp'] in 'ge' else 1 for r in self.rows])

    def place(self, base_kb):
        """Every sequence's address, length, time and pulses, from its bytes."""
        self.first, self.seqs = [], []
        kb, img = base_kb, []
        for r in self.data:
            self.first.append(len(self.seqs))
            for b in r:
                _, ln, ns = read_back(b)
                self.seqs.append(dict(kb=kb, n=len(b), D=HEAD + ln + TAIL, nseg=ns))
                img.append(b + bytes(-len(b) % 1024))
                kb += len(img[-1]) // 1024
        self.nsegs = sorted({s['nseg'] for s in self.seqs})
        self.rblock = 3 * len(self.nsegs) if self.shared else 0
        return b''.join(img), kb

    def check(self, back, group):
        """The sequences as they are in the memory; the number of RB sequences that are not the identity."""
        self.pulses, wrong = [], 0
        for i, s in enumerate(self.seqs):
            p, ln, _ = read_back(back[s['kb'] * 1024:s['kb'] * 1024 + s['n']])
            self.pulses.append(p)
            row = int(np.searchsorted(self.first, i, 'right')) - 1
            if self.rows[row]['exp'] == 'rb' and p:
                wrong += int(RB.net_clifford(np.array([[x[1] for x in p]]), group)[0] != 0)
        self.npulse = np.array([len(p) for p in self.pulses])
        return wrong

    def tables(self):
        """Per player: (tone description, tables, stream blocks, what opens them, envelope)."""
        from qick.qick2.player_emu import Fixed, Tables
        q2 = self.board.q2
        tb = Tables(q2.player_cfg(self.t['index']))
        fw = q2.freq_word(self.f_q)
        a, h, c = self.pi_amp, self.spec.get('half_amp') or self.pi_amp / 2, self.spec.get('pi_phase_deg', 0.0)
        for amp, ph in ((a, c), (a, 90 + c), (h, 0), (h, 90), (h, 180), (h, 270)):          # GATES
            tb.pulse(freq=fw, phase=QQ.turns(ph), gain=self.board.gain_word(amp), env=0, dur=len(self.env))
        flat = np.full(16 * self.flat, 32767.0)

        def readout(tb, env, frame):
            """The readout pulse: the flat piece, over and over."""
            tb.block([(tb.pulse(freq=self.f_gen, gain=self.board.gain_word(self.amp_r), env=env, dur=len(flat), frame=frame), 0)], length=self.flat, reps=self.nread)
        stream, opens = [], {}
        for k, n in enumerate(self.nsegs):
            opens[3 * k] = 0
            stream.append(3 * k + 1)
            tb.block([], length=HEAD, next=Fixed(3 * k + 1))
            tb.block([], length=8, reps=n, next=Fixed(3 * k + 2))
            tb.block([], length=8)
        if self.shared:
            readout(tb, self.L, 1)
            return [(self.t, tb, stream, opens, np.concatenate([self.env, flat]))]
        rd = Tables(q2.player_cfg(self.tr['index']))
        readout(rd, 0, 0)
        return [(self.t, tb, stream, opens, self.env), (self.tr, rd, (), None, flat)]

    def planned(self, lst):
        """The pulses each of the lane's players plays in the list's shots."""
        n = lst['seq'].shape[1]
        a, b = int(self.npulse[lst['seq'][self.k]].sum()), n * self.nread
        return [a + b] if self.shared else [a, b]


# ------------------------------------------------------------------------------------------------ simulated qubits
class FakeQubit:
    """T1, slow frequency noise (a new value every shot) and white dephasing, so that T2* and T2 echo are as given; an offset of the drive's frequency; a
    depolarizing error per gate."""

    def __init__(self, lane, args, seed, df_khz):
        self.rng, s = np.random.default_rng(seed), lane.spec
        self.t1, self.t2, self.t2e = (s.get('fake_' + k, s[k]) for k in ('t1_us', 't2_us', 't2e_us'))
        self.df = df_khz
        self.sig = np.sqrt(max(2 * (1 - self.t2 / self.t2e), 0)) / self.t2       # rad per us
        self.eps, self.g, self.lane, self.sep = args.fake_gate_error, lane.g, lane, args.fake_sep
        self.K = 48
        self.noise = normal_quantiles(self.K) * self.sig + 2 * np.pi * df_khz * 1e-3
        self.phase, self.amp = float(self.rng.uniform(0, 6.28)), 1e5 * (1 + self.rng.random())

    def excited(self, seqs):
        """P(e) of each sequence (pulse lists with times, and their ends), averaged over the noise."""
        n = max(len(p) for p, _ in seqs)
        v = np.zeros((len(seqs), self.K, 3))
        v[:, :, 2] = 1.0
        T = np.array([[x[0] for x in p] + [e] * (n + 1 - len(p)) for p, e in seqs], float) / self.g / 1e3                 # us
        G = np.array([[x[1] for x in p] + [255] * (n - len(p)) for p, _ in seqs])
        F = np.array([[x[2] for x in p] + [0.0] * (n - len(p)) for p, _ in seqs])
        for k in range(n):
            on = G[:, k] != 255
            if not on.any():
                break
            ang = np.where(np.isin(G[:, k], (0, 1)), np.pi, np.pi / 2) * on
            ph = 2 * np.pi * F[:, k] + np.array([0, np.pi / 2, 0, np.pi / 2, np.pi, 1.5 * np.pi])[np.where(on, G[:, k], 0)]
            c, s, nx, ny = np.cos(ang)[:, None], np.sin(ang)[:, None], np.cos(ph)[:, None], np.sin(ph)[:, None]
            x, y, z = v[:, :, 0], v[:, :, 1], v[:, :, 2]
            dot = (nx * x + ny * y) * (1 - c)
            w = np.stack([x * c + ny * z * s + nx * dot, y * c - nx * z * s + ny * dot, z * c + (nx * y - ny * x) * s], axis=2)
            v = w * np.where(on, 1 - 2 * self.eps, 1.0)[:, None, None]
            dt = T[:, k + 1] - T[:, k]
            a = self.noise[None, :] * dt[:, None]
            x, y, z = v[:, :, 0], v[:, :, 1], v[:, :, 2]
            d2, d1 = np.exp(-dt / self.t2e)[:, None], np.exp(-dt / self.t1)[:, None]
            v = np.stack([(x * np.cos(a) - y * np.sin(a)) * d2, (x * np.sin(a) + y * np.cos(a)) * d2, 1 - (1 - z) * d1], axis=2)
        return (1 - v[:, :, 2].mean(axis=1)) / 2

    def prepare(self):
        L, self.pe = self.lane, []
        for r in range(len(L.rows)):
            i = range(L.first[r], L.first[r] + len(L.data[r]))
            self.pe += list(self.excited([(L.pulses[j], L.seqs[j]['D'] - HEAD) for j in i]))
        self.pe = np.array(self.pe)

    def read(self, seqs):
        e = self.rng.random(len(seqs)) < self.pe[seqs]
        z = self.amp * (2 + e * self.sep * np.exp(1j * self.phase))
        return z + self.amp * (self.rng.normal(size=len(e)) + 1j * self.rng.normal(size=len(e)))


def normal_quantiles(n):
    """n equally likely values of a normal distribution."""
    from statistics import NormalDist
    return np.array([NormalDist().inv_cdf((i + 0.5) / n) for i in range(n)])


# ------------------------------------------------------------------------------------------------ analysis
def curve(lane, x, seq, exp):
    """(abscissa, mean, error) of the rows of an experiment, from the shots' normalised signal x."""
    row = np.searchsorted(lane.first, seq, 'right') - 1
    out = []
    for r, d in enumerate(lane.rows):
        s = row == r
        if d['exp'] != exp or s.sum() < 2:
            continue
        v = x[s]
        e = v.std(ddof=1) / np.sqrt(len(v))
        q, inv = np.unique(seq[s], return_inverse=True)
        if len(q) > 2:                                                           # RB: the sequences differ
            m = np.bincount(inv, v) / np.bincount(inv)
            e = max(e, m.std(ddof=1) / np.sqrt(len(q)))
        out.append((d['x'], v.mean(), max(e, 1e-4)))
    return np.array(out).T if out else None


def fitted(fun, starts, lo, hi, n):
    best = min((LV.least_squares(fun, s, lo, hi) for s in starts), key=lambda r: r[2])
    v, C, chi = best
    dof = max(n - len(v), 1)
    return v, np.sqrt(np.maximum(np.diag(C), 0) * max(chi / dof, 1.0)), chi / dof


def analyse(lane, z, seq, group):
    """T1, T2*, frequency offset, T2 echo, error per Clifford from these shots of one lane: {name: (value, error, chi2 per dof)}, and the curves."""
    row = np.searchsorted(lane.first, seq, 'right') - 1
    zg, ze = z[row == 0], z[row == 1]
    out, curves = {}, {}
    if len(zg) < 5 or len(ze) < 5:
        return out, curves
    d = ze.mean() - zg.mean()
    x = ((z - zg.mean()) * np.conj(d)).real / abs(d) ** 2                        # 0 like g, 1 like e
    sd = np.sqrt((x[row == 0].var() + x[row == 1].var()) / 2)
    out['sep'] = (1 / sd, 0.0, 0.0)
    for exp in ('t1', 'ramsey', 'echo', 'rb'):
        c = curve(lane, x, seq, exp)
        if c is None or c.shape[1] < 5:
            continue
        curves[exp], (t, y, e) = c, c
        if exp in ('t1', 'echo'):
            a, T = (1.0, lane.t1_us) if exp == 't1' else (-0.5, lane.t2e_us)
            p = (lambda v: v[3]) if exp == 'echo' else (lambda v: 1.0)
            mid = 0.0 if exp == 't1' else 0.5                                    # where it ends, within 0.05
            f = lambda v: np.append((v[0] + v[1] * np.exp(-(t / np.exp(v[2])) ** p(v)) - y) / e, (v[0] - mid) / 0.05)            # noqa: B023,E731
            lo, hi = [-0.5, min(a * 1.6, -0.01), np.log(T / 30)], [1.0, max(a * 1.6, 0.01), np.log(T * 30)]
            st = [[0.0 if exp == 't1' else 0.5, a, np.log(T * s)] for s in (0.3, 1.0, 3.0)]
            if exp == 'echo':
                lo, hi, st = lo + [0.7], hi + [3.0], [s + [1.0] for s in st]
            v, dv, chi = fitted(f, st, lo, hi, len(t) + 1)
            out[exp] = (float(np.exp(v[2])), float(np.exp(v[2]) * dv[2]), chi)
        elif exp == 'ramsey':
            r = lane.rate
            f = lambda v: (v[0] + v[1] * np.exp(-(t / np.exp(v[2])) ** v[5]) * np.cos(2 * np.pi * v[3] * t + v[4]) - y) / e       # noqa: B023,E731
            u = np.linspace(0, 2 * r, 161)
            pw = [abs(np.sum((y - y.mean()) * np.exp(-2j * np.pi * k * t))) for k in u]
            f0 = u[int(np.argmax(pw))]
            st = [[0.5, 0.45, np.log(lane.t2_us * s), f0, q, 1.3] for s in (0.5, 1.5) for q in (0.0, 0.8, -0.8)]
            v, dv, chi = fitted(f, st, [0.0, 0.0, np.log(lane.t2_us / 30), 0.0, -1.6, 0.7], [1.0, 0.9, np.log(lane.t2_us * 30), 2.2 * r, 1.6, 2.5], len(t))
            out['ramsey'] = (float(np.exp(v[2])), float(np.exp(v[2]) * dv[2]), chi)
            out['freq'] = (float((r - v[3]) * 1e3), float(dv[3] * 1e3), chi)      # kHz, qubit - drive
        else:
            m, y = t, 1 - y                                                      # survival B + A p^m, p = 1 - 2 r; B is 1/2 within 0.05
            f = lambda v: np.append((v[0] + v[1] * (1 - 2 * np.exp(v[2])) ** m - y) / e, (v[0] - 0.5) / 0.05)                     # noqa: B023,E731
            r0 = np.log(0.75 / m.max())
            v, dv, chi = fitted(f, [[0.5, 0.5, r0 + q] for q in (-1.5, 0.0, 1.5)], [0.2, 0.1, r0 - 5], [0.8, 0.8, np.log(0.3)], len(t) + 1)
            out['rb'] = (float(np.exp(v[2])), float(np.exp(v[2]) * dv[2]), chi)
            curves['rb'] = np.array([m, y, e])
    return out, curves


# ------------------------------------------------------------------------------------------------ the test
class Shots:
    """The lists of shots."""

    def __init__(self, args, lanes, relax, rng):
        self.lists = []
        for _ in range(args.lists):
            cols = []
            for L in lanes:
                rows = np.repeat(np.arange(len(L.rows)), L.weights)
                r = np.concatenate([rng.permutation(rows) for _ in range(-(-args.shots_run // len(rows)))])[:args.shots_run]
                cols.append(np.array([L.first[a] + rng.integers(len(L.data[a])) for a in r]))
            self.lists.append(self.make(lanes, np.array(cols), relax))

    @staticmethod
    def make(lanes, seq, relax):
        """seq: lanes x shots. dict(seq, gap: readout to readout, data)"""
        D = np.array([[L.seqs[q]['D'] for q in s] for L, s in zip(lanes, seq)])
        gap = (relax + D.max(axis=0) + 1) & ~1
        a = np.zeros((seq.shape[1], 1 + 2 * len(lanes)), '<u8')
        a[:, 0] = gap
        for k, L in enumerate(lanes):
            for s, q in enumerate(seq[k]):
                x = L.seqs[q]
                a[s, 1 + 2 * k] = x['kb'] | (x['n'] // 8) << 32
                a[s, 2 + 2 * k] = x['D'] | 3 * L.nsegs.index(x['nseg']) << 32
        return dict(seq=seq, gap=gap, data=a.tobytes())


def emulate(board, args, res, lanes, tabs, words, par, back, lst):
    from qick.qick2 import top_emu
    n = lst['seq'].shape[1]
    em = top_emu.Q2Emu(board.desc)
    em.stream_memory(lambda off, k: back[off:off + k])
    for L, tab in zip(lanes, tabs):
        for t, tb, stream, opens, _ in tab:
            em.tables(t['index'], (tb.cfg, tb), stream=stream, opens=opens)
        em.template(L.ro['name'], 0, 0, 0, L.nsamp - 1)
    em.measure_with(lambda w: (0, 0, 0))
    p = [n, par[1], lst['kb']] + par[3:]
    r = em.run_conductor(words, params=p, until=int(lst['gap'].sum()) + 200000, max_instr=30_000_000)
    R = r.marks[0] + np.concatenate([[0], np.cumsum(lst['gap'][1:])])
    off, good, count = board.desc['timing']['player_time_offset'], [], 0
    for k, L, (tone, tb, _, _, _) in [(k, L, x) for k, (L, tab) in enumerate(zip(lanes, tabs)) for x in tab]:
        want, gates = [], tone is L.t
        for s in range(n):
            q = lst['seq'][k, s]
            t0 = int(R[s]) - L.seqs[q]['D'] + HEAD
            if gates:
                want += [(t0 + t, i, int(round(u * 65536)) << 16) for t, i, u in L.pulses[q]]
            if L.shared or not gates:
                want += [(int(R[s]) + j * L.flat, len(tb.pulses) - 1, 0) for j in range(L.nread)]
        want = [(t, tb.pulses[i].freq, (tb.pulses[i].phase + u) % 2 ** 32, tb.pulses[i].gain, tb.pulses[i].env, tb.pulses[i].dur) for t, i, u in want]
        tr = r.tones[tone['name']]
        got = [(e.t + tr.t0 - off, e.freq, (e.phase - e.freq * 16 * e.t) % 2 ** 32, e.gain, e.env, e.dur) for e in tr.pulses]
        good.append(got == want)
        count += len(got)
        if got != want:
            j = next((j for j, (a, b) in enumerate(zip(got, want)) if a != b), min(len(got), len(want)))
            print('  lane %s, tone %s: %d pulses, %d planned; first difference at %d: %s, planned %s' % (L.name, tone['name'], len(got), len(want), j, got[j:j + 1], want[j:j + 1]))
    res.check('emulator: %d shots, every lane plays the pulses in the memory and its readout, at their times' % n, all(good), '%d pulses' % count, good)
    wins = sorted((int(R[s]) + L.woff, L.ro['name']) for L in lanes for s in range(n))
    res.check('emulator: every window at its time', sorted((w.T, w.readout) for w in r.windows) == wins, len(r.windows), len(wins))
    res.check('emulator: no late, stale, underrun or overlap flag', not any(any(f.values()) for f in r.flags.values()),
              {k: [a for a, b in f.items() if b] for k, f in r.flags.items() if any(f.values())}, 'none')
    spare = min(int(R[s] - max(L.seqs[lst['seq'][k, s]]['D'] for k, L in enumerate(lanes))) for s in range(n))
    print('  emulator: %d instructions for %d shots of %d lanes' % (r.ninstr, n, len(lanes)))
    return spare


def judge(lanes, lst, rr, snaps, flags, mark, g):
    """What is wrong with a run, as a list of texts."""
    n, why = lst['seq'].shape[1], list(flags)
    if mark != S1.END | n:
        why.append('end mark 0x%08X' % mark)
    starts = np.concatenate([[0], np.cumsum(lst['gap'][1:])])
    for k, L in enumerate(lanes):
        r = rr[k]
        for t, s, want in zip(L.tones, snaps[k], L.planned(lst)):
            bad = [x for x in S1.PLAYER_BAD if s.get(x)] + ['stream ' + x for x in ('late', 'bad_header') if (s.get('stream') or {}).get(x)]
            if bad:
                why.append('%s, tone %s: %s, first %s' % (L.name, t['name'], bad, s.get('first')))
            if s['pulses'] != want:
                why.append('%s, tone %s played %d pulses, not %d' % (L.name, t['name'], s['pulses'], want))
        if [x['tag'] for x in r] != [0x4000 | i for i in range(n)]:
            why.append('%s: %d results, %d planned, or in another order' % (L.name, len(r), n))
        elif any(2 * (x['A'] - r[0]['A']) != a for x, a in zip(r, starts)) or any(x['late'] or x['overlap'] for x in r):
            why.append('%s: windows not at their times' % L.name)
    return why


def play(q2, lanes, tabs, par, lst, secs):
    """A run on the board: (results per lane, players' counts, flags, mark)."""
    for L, tab in zip(lanes, tabs):
        S1.clear_all(q2, L.ro['index'])
        for t, tb, stream, opens, _ in tab:
            q2.load_tables(t['index'], tb, stream=stream, opens=opens)
    q2.cond_params([lst['seq'].shape[1], par[1], lst['kb']] + par[3:])
    q2.cond_run()
    rr, t1 = [[] for _ in lanes], time.time()
    while True:
        c = q2.cond_status()
        for k, L in enumerate(lanes):
            rr[k] += q2.ro_results(L.ro['index'])
        if c['done']:
            break
        if time.time() - t1 > 2 * secs + 5:
            q2.cond_stop()
            raise Q.Abort('the conductor program did not end in %.0f s' % (2 * secs + 5))
    time.sleep(0.002 + float(lst['gap'].max()) / (lanes[0].g * 1e9))
    for k, L in enumerate(lanes):
        rr[k] += q2.ro_results(L.ro['index'])
    snaps = [[q2.player(t['index']).snapshot() for t in L.tones] for L in lanes]
    flags = [f for L in lanes for f in S1.ro_faults(q2, L.ro['index'])] + [k for k, v in q2.flags().items() if v]
    return rr, snaps, flags, c['mark']


def body(board, args, res):
    from qick.qick2 import stream_drv
    q2, d = board.q2, board.desc
    if not d.get('stream') or not (d.get('conductor') or {}).get('stream'):
        raise Q.Skip('this image has no streams from the conductor ([player] stream, [conductor] stream)')
    specs = Q.read_lanes(args.lanes)
    if args.only:
        specs = [s for s in specs if s.get('name') in args.only]
    if not 1 <= len(specs) <= 16 or not 10 <= args.shots_run <= 1000:
        raise Q.Abort('1 to 16 lanes, 10 to 1000 shots per run')
    group = RB.cliffords()
    lanes = [Lane(board, args, s, k, group) for k, s in enumerate(specs)]
    if len({t['index'] for L in lanes for t in L.tones}) < sum(len(L.tones) for L in lanes):
        raise Q.Abort('two lanes on one tone')
    if len({L.ro['index'] for L in lanes}) < len(lanes):
        raise Q.Abort('two lanes on one readout')
    board.will_drive([t for L in lanes for t in L.tones])
    for c in sorted({t['channel'] for L in lanes for t in L.tones}):             # what shares a DAC
        on = [(L, t) for L in lanes for t in L.tones if t['channel'] == c]
        plays = [([L.f_q] if t is L.t else []) + ([L.f_r] if t is L.tr else []) for L, t in on]
        top = sum(max(([L.pi_amp] if t is L.t else []) + ([L.amp_r] if t is L.tr else [])) for L, t in on)
        res.measure('channel %s: sum of the largest amplitudes' % d['channels'][c]['name'], round(top, 4))
        board.gain_word(top)                                                     # Abort beyond the limit
        s = on[0][0].spec
        board.set_dac_card(c, *s.get('dac_att', [20.0, 10.0]), filt=s.get('dac_filter', 'bypass'))
        board.dac_zone(c, [f for x in plays for f in x], args.zone)
    seen = set()
    for L in lanes:
        if L.ro['adc'] not in seen:
            seen.add(L.ro['adc'])
            board.set_ro_card(L.ro['index'], L.spec.get('adc_att', 20.0), L.spec.get('adc_filter', 'bypass'))
    words = S1.program(board, args, res, 's3_lanes')
    relax_us = args.relax_us or 5 * max(L.t1_us for L in lanes)
    relax = int(round(relax_us * 1e3 * lanes[0].g))
    least = max(L.woff + L.nsamp // 4 + L.rlen for L in lanes) + args.lead + 4000
    if relax < least:
        raise Q.Abort('--relax-us: at least %.0f us for the readout and the commands' % (least / lanes[0].g / 1e3))
    img, kb = [], 0
    for L in lanes:
        b, kb = L.place(kb)
        img.append(b)
    if board.fake and args.dry_fault == 'swap':                                  # lane 0's and 1's sequences of the same kind exchanged in the memory
        a, b = lanes[0], lanes[1]
        for x, y in zip(a.seqs[2:14], b.seqs[2:14]):
            x['kb'], y['kb'], x['n'], y['n'], x['D'], y['D'] = y['kb'], x['kb'], y['n'], x['n'], y['D'], x['D']
    rng = np.random.default_rng(args.seed)
    shots = Shots(args, lanes, relax, rng)
    emu = Shots.make(lanes, np.array([[int(rng.integers(len(L.seqs))) for _ in range(args.emulate)] for L in lanes]), relax)
    for lst in shots.lists + [emu]:
        lst['kb'] = kb
        img.append(lst['data'] + bytes(-len(lst['data']) % 1024))
        kb += len(img[-1]) // 1024
    img = b''.join(img)
    if len(img) > d['stream']['mem_bytes']:
        raise Q.Abort('the sequences need %d MB' % (len(img) >> 20))
    mem = stream_drv.Streams(q2, mem=stream_drv.FakeMem() if board.fake else None)
    mem.wait_memory()
    t0, back = time.time(), []
    for a in range(0, len(img), 1 << 20):
        mem.mem.write(a, img[a:a + (1 << 20)])
        back.append(mem.mem.read(a, len(img[a:a + (1 << 20)])))
    back = b''.join(back)
    res.check('the memory reads back as written', back == img, '%d KB' % kb, 'equal')
    wrong = sum(L.check(back, group) for L in lanes)
    res.check('every benchmarking sequence in the memory multiplies out to the identity', wrong == 0, wrong, 0)
    secs = float(np.mean([x['gap'].sum() for x in shots.lists])) / (lanes[0].g * 1e9)
    print('  %d lanes, %d sequences in %.1f MB (%.0f s); a run of %d shots takes %.1f s' % (
        len(lanes), sum(len(L.seqs) for L in lanes), kb / 1024, time.time() - t0, args.shots_run, secs))
    tabs = []
    for L in lanes:
        tabs.append(L.tables())
        q2.ro_template(L.ro['index'], 0, L.pinc, 0, L.nsamp)
        q2.ro_skip_averaged_results(L.ro['index'], False)
        S1.clean_start(board, res, L.ro['index'])
        for t, tb, stream, opens, e in tabs[-1]:
            q2.load_envelope(t['index'], np.round(e.real).astype(int), np.round(e.imag).astype(int))
            q2.load_tables(t['index'], tb, stream=stream, opens=opens)           # also in a dry run: it checks the sizes
        print('    %-8s %s, %s: %.3f MHz, gate %.1f ns; read at %.3f MHz for %.1f us; %d rows, longest sequence %.0f us' % (
            L.name, ' + '.join(t['name'] for t in L.tones), L.readout, L.f_q, L.slot / L.g, L.f_r, L.nsamp / d['clocks']['adc_fs_MSps'], len(L.rows), max(s['D'] for s in L.seqs) / L.g / 1e3))
    par = [0, args.lead, 0, len(lanes)]
    for L in lanes:
        par += [L.t['index'] | L.ro['target'] << 8 | L.rblock << 16 | L.tr['index'] << 24, L.woff]
    fakes = []
    if board.fake:
        emulate(board, args, res, lanes, tabs, words, par, back, emu)
        for L in lanes:
            fakes.append(FakeQubit(L, args, [args.seed, 7, L.k], L.spec.get('fake_df_khz', 0.0)))
            fakes[-1].prepare()
    q2.cond_load(words, verify=True)
    z, seq, when, bad, start, k = [[] for _ in lanes], [[] for _ in lanes], [], [], time.time(), 0
    last = args.runs or (24 if board.fake else 10 ** 9)
    while k < last and time.time() - start < 60 * args.max_min:
        lst = shots.lists[k % len(shots.lists)]
        k += 1
        if board.fake:
            rr = [[dict(tag=0x4000 | i, A=0, I=v.real, Q=v.imag, late=0, overlap=0) for i, v in enumerate(f.read(lst['seq'][j]))] for j, f in enumerate(fakes)]
            why, now = [], k * secs
        else:
            now = time.time() - start
            rr, snaps, flags, mark = play(q2, lanes, tabs, par, lst, secs)
            why = judge(lanes, lst, rr, snaps, flags, mark, lanes[0].g)
        if why:
            bad.append(k)
            res.check('run %d: every pulse, window and result as planned, no flag' % k, False, why[:6], 'none')
            if len(bad) > 3:
                break
            continue
        when.append(now)
        for j in range(len(lanes)):
            z[j].append(np.array([complex(r['I'], r['Q']) for r in rr[j]]))
            seq[j].append(lst['seq'][j])
        if k % 20 == 1:
            print('  run %d, %.0f s' % (k, now))
    if not board.fake:
        s = mem.status()
        res.check('no memory read error', not s['read_error'] and not s['bad_header'], s, 'none')
    res.check('every run without a fault', k > 0 and not bad, '%d of %d runs bad' % (len(bad), k), 0)
    if not when:
        return
    when = np.array(when)
    piece = (when // (60 * args.slice_min)).astype(int)
    report(board, args, res, lanes, z, seq, when, piece, group, fakes)


NAMES = (('t1', 'T1 (us)'), ('ramsey', 'T2* (us)'), ('freq', 'qubit - drive (kHz)'), ('echo', 'T2 echo (us)'), ('rb', 'error per Clifford'))


def report(board, args, res, lanes, z, seq, when, piece, group, fakes):
    show = lambda v, n: '-' if n not in v else ('%.2e(%.0e)' if n == 'rb' else '%.1f(%.1f)') % v[n][:2]         # noqa: E731
    total, track = [], {}
    gates = lambda L: float((L.group[0] != RB.NONE).sum(axis=1).mean())          # noqa: E731  (per Clifford)
    for j, L in enumerate(lanes):
        zz, ss = np.concatenate(z[j]), np.concatenate(seq[j])
        v, curves = analyse(L, zz, ss, group)
        total.append((v, curves))
        res.store('%s_z' % L.name, zz.astype(np.complex64))
        res.store('%s_seq' % L.name, ss.astype(np.int32))
        for e, c in curves.items():
            res.store('%s_%s' % (L.name, e), c)
        if not v:
            continue
        lim = RB.gate_error_time(L.slot / L.g, v.get('t1', (L.t1_us,))[0], v.get('echo', (L.t2e_us,))[0]) * gates(L)
        print('  RESULT %-8s T1 %s us, T2* %s us, qubit - drive %s kHz, T2 echo %s us, error per Clifford %s (coherence: %.1e); clouds %.1f sigma apart' % (
            (L.name,) + tuple(show(v, n) for n, _ in NAMES) + (lim, v['sep'][0])))
        res.measure('lane %s' % L.name, dict(v, coherence_limit_per_clifford=lim, rows=[dict(r) for r in L.rows]))
        for n, _ in NAMES:
            t = [(when[piece == p].mean(),) + s[n][:2] for p in np.unique(piece) if (piece == p).sum() > 0
                 for s in [analyse(L, np.concatenate([a for a, q in zip(z[j], piece) if q == p]), np.concatenate([a for a, q in zip(seq[j], piece) if q == p]), group)[0]] if n in s]
            if len(t) > 1:
                track[L.name, n] = np.array(t)
                res.store('track_%s_%s' % (L.name, n), track[L.name, n])
        res.check('%s: readout tells g from e' % L.name, v['sep'][0] > 1.0, round(v['sep'][0], 2), '> 1 sigma', required=False)
        worst = max((v[n][2] for n in ('t1', 'ramsey', 'echo', 'rb') if n in v), default=0)
        res.check('%s: the models describe its curves' % L.name, worst < 4, round(worst, 1), 'chi2 per dof < 4', required=False)
    if fakes:
        for L, f, (v, _) in zip(lanes, fakes, total):
            free = RB.gate_error_time(L.slot / L.g, f.t1, f.t2e)
            want = dict(t1=f.t1, ramsey=f.t2, freq=f.df, echo=f.t2e, rb=gates(L) * (free + f.eps))
            for n, w in want.items():
                if n in v:
                    tol = 4 * v[n][1] + dict(freq=0.0, rb=0.2 * w).get(n, 0.06 * w)
                    res.check('%s: planted %s comes back' % (L.name, n), abs(v[n][0] - w) < tol, '%.4g +- %.2g' % v[n][:2], '%.4g' % w)

    def draw(ax):
        for (nm, n), t in track.items():
            if n == 't1':
                ax.errorbar(t[:, 0] / 60, t[:, 1], t[:, 2], fmt='o-', label=nm)
        ax.set_xlabel('time (min)')
        ax.set_ylabel('T1 (us)')
        ax.legend(fontsize=6)
    if track:
        res.plot(draw)


if __name__ == '__main__':
    sys.exit(Q.main('q2t29_lanes', __doc__, add_args, body))
