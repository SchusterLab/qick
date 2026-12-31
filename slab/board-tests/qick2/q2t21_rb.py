#!/usr/bin/env python3
"""Q2T21 single-qubit randomized benchmarking with streamed gate sequences and single-shot readout.

For images with [player] stream and [conductor] stream (g1-bfg1-branch). The PS computes every sequence before the run and
writes it to the PL memory, one byte per gate; the drive player reads it from there at a fixed gate rate. The conductor
(sw/s3_rbstream.c) only takes the next sequence from a list for every shot, so the length of a sequence and the gate rate
do not depend on it.

Gates: X180 Y180 X90 Y90 -X90 -Y90, each its own pulse-table entry. Default: the Gaussian of --sigma-ns, --pi-amp (half
of it for the 90 degree gates), phase 0 or 90 deg (+180 for the negative ones), --drag-ns. --gate NAME AMP PHASE_DEG DRAG_NS
sets one gate on its own (names x180 y180 x90 y90 mx90 my90; mx90 and my90 follow x90 and y90 unless given): X
and Y need not have the same amplitude. A Clifford is its shortest product of these (1.83 gates on average, the identity
none). The recovery is the exact inverse Clifford: the group is computed with integer matrices.

One gate takes --gate-ns (default 4 sigma), then --spacing-ns (0: back to back). --idle-ns A B ..: the same benchmark again
with that much idle time after every gate, interleaved with the first one. The error that grows with the idle time is
decoherence, and what is left at zero time is the error of the pulses.

Every shot: a sequence, then the readout; the next one --period-us later. A pass has one shot of every length of every set and
one of each reference, g (no gate) and e (X180), in random order. Pass i plays sequence i mod --seqs of each length, so
with --shots = --seqs every shot has its own sequence.

Before playing, the memory is read back and every sequence is decoded and multiplied out again: it must give the identity.
A run (at most 1000 shots) with any late, overlap, stale, underrun or lost flag, a missing pulse or a window at another time is
not used, and the test fails.

Result: survival P = B + A p^m per set, fitted with the errors of the sequence means; error per Clifford (1 - p) / 2 and
per gate; the coherence limit of a gate, 1/2 - exp(-t/T1)/6 - exp(-t/T2)/3, for --t1-us and --t2-us (and --t2e-us, the echo
T2: a slowly drifting frequency makes T2* too pessimistic for RB), and the difference.

Amplitudes: no limit unless --max-amp (both tones) or --max-amp-r (readout) sets one. Dry run: the conductor program, the tables and the
memory run on the image's emulator for one shot per length, whose pulses must be those decoded from the memory; all
shots then play on a simulated qubit (T1, T2, --fake-gate-error per gate, noisy readout) driven by the decoded pulses, and the
planted error must come back. --dry-fault swap | recovery | missing changes the sequences in the memory.

--ef-freq F (MHz): RB with all three levels. A curve that ends below 1/2 says that the qubit leaves g and e. Then every length is
read three times, after no pulse, after pi ge and after pi ef, pi ge: these give the populations g, e and f (q2_levels.py). Four
reference rows (also pi ge, pi ef, pi ge) and one prepared in f give the populations at rest, the ef pulse's error and where f lies.
Fits: g - e = A p^m, which ends at 0 whatever leaks, so the gate error does not depend on the asymptote; f = f_end + (f_start - f_end) q^m:
leakage per Clifford L1 = (1 - q) f_end. The error of a gate is (1 - p) / 2 + L1 / 2 per Clifford, divided over its gates. With
--idle-ns, L1 of the sets separates leakage per gate (the pulses) from leakage per time (heating from e to f). It is compared with the
heating that the f population at rest asks for: a rate e -> f of f / (e Tf). --ef-amp: pi amplitude at F (default --pi-amp / sqrt 2).
Choose about 7 --lengths: the time grows with 3 x lengths x sets. --fake-shelf, -misread, -leak (per gate, from e), -ef-error plant them.
"""
import sys
import time

import numpy as np

import q2_fit as F
import q2_harness as Q
import q2_levels as LV
import q2_qubit as QQ
import q2_shots as S1

GATES = ('x180', 'y180', 'x90', 'y90', 'mx90', 'my90')
EF = len(GATES)                              # its own table entry: pi pulse between e and f (--ef-freq)
NONE = 254                                   # padding of a sequence table (never written to the memory)


def add_args(p):
    QQ.add_common(p, period_us=4500.0)
    for a in p._actions:
        if a.dest in ('reps', 'presum', 'shift', 'emulate', 'emulate_max_cycles'):
            a.help = '(not used)'
    S1.add_args(p, 8.0)
    p.add_argument('--gate-ns', type=float, default=None, help='length of every gate pulse (default 4 sigma)')
    p.add_argument('--spacing-ns', type=float, default=0.0, help='from the end of a gate to the next (0: back to back)')
    p.add_argument('--drag-ns', type=float, default=0.0, help='DRAG of every gate: Q = this x dI/dt')
    p.add_argument('--gate', nargs=4, action='append', default=[], metavar=('NAME', 'AMP', 'PHASE_DEG', 'DRAG_NS'))
    p.add_argument('--lengths', type=int, nargs='+', default=[1, 10, 30, 60, 100, 200, 350, 600, 1000, 1600, 2500], help='Cliffords')
    p.add_argument('--idle-ns', type=float, nargs='*', default=[], help='idle time after every gate, one more RB set for each')
    p.add_argument('--seqs', type=int, default=400, help='random sequences per length')
    p.add_argument('--shots', type=int, default=2000, help='shots per length')
    p.add_argument('--seed', type=int, default=21)
    p.add_argument('--head', type=int, default=4096, help='G cycles between opening a sequence and its first gate')
    p.add_argument('--t1-us', type=float, default=None, help='T1 for the coherence limit (required on a board)')
    p.add_argument('--t2-us', type=float, default=None, help='T2 (Ramsey) for the coherence limit (required on a board)')
    p.add_argument('--t2e-us', type=float, default=None, help='T2 (echo), if known')
    p.add_argument('--survival-min', type=float, default=0.85, help='survival at length 0 of the fit, at least')
    p.add_argument('--fake-gate-error', type=float, default=1e-3, help='dry run: planted error per gate, on top of T1 and T2')
    p.add_argument('--fake-y-gain', type=float, default=1.0, help='dry run: strength of the qubit\'s Y drive relative to X')
    p.add_argument('--ef-freq', type=float, default=None, help='e-f frequency, MHz: measure g, e and f')
    p.add_argument('--ef-amp', type=float, default=None, help='amplitude of the ef pi pulse (default --pi-amp / sqrt 2)')
    p.add_argument('--tf-us', type=float, default=None, help='lifetime of f, for the expected heating (default T1 / 2)')
    p.add_argument('--fake-shelf', type=float, default=0.0, help='f population at rest, held there by heating from e')
    p.add_argument('--fake-thermal', type=float, default=0.05, help='e population at rest')
    p.add_argument('--fake-leak', type=float, default=0.0, help='from e to f in every gate')
    p.add_argument('--fake-misread', type=float, default=0.0, help='g read as e without a change of state')
    p.add_argument('--fake-ef-error', type=float, default=0.01)
    p.add_argument('--dry-fault', default=None, choices=['swap', 'recovery', 'missing'])


# ------------------------------------------------------------------------------------------------ the group, in integers
def native():
    """Rotations of the Bloch vector by the six gates, integer matrices."""
    x = np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]])
    y = np.array([[0, 0, 1], [0, 1, 0], [-1, 0, 0]])
    return [x @ x, y @ y, x, y, x.T, y.T]


def cliffords():
    """(words: 24 x 3 gate indices, NONE after the end; MUL[a, b]: a, then b; INV; GATE[g]: the Clifford that gate g is)"""
    nat, key = native(), lambda m: tuple(m.ravel())
    found, order, k = {key(np.eye(3, dtype=int)): 0}, [(np.eye(3, dtype=int), [])], 0
    while k < len(order):                                    # breadth first: shortest words
        m, w = order[k]
        k += 1
        for g, r in enumerate(nat):
            n = r @ m
            if key(n) not in found:
                found[key(n)] = len(order)
                order.append((n, w + [g]))
    mats = [m for m, _ in order]
    words = np.array([w + [NONE] * (3 - len(w)) for _, w in order], np.uint8)
    MUL = np.array([[found[key(b @ a)] for b in mats] for a in mats])
    INV = np.array([found[key(m.T)] for m in mats])
    return words, MUL, INV, np.array([found[key(r)] for r in nat])


def halves(group):
    """The Cliffords with two 90 degree gates in place of every 180."""
    words = [[k for g in w if g != NONE for k in ([g] if g > 1 else [g + 2] * 2)] for w in group[0]]
    n = max(map(len, words))
    return (np.array([w + [NONE] * (n - len(w)) for w in words], np.uint8), *group[1:])


def sequences(rng, m, n, group):
    """n random sequences of m Cliffords and the recovery, as a list of gate index arrays."""
    words, MUL, INV, _ = group
    c = rng.integers(0, 24, (n, m))
    net = np.zeros(n, int)
    for k in range(m):
        net = MUL[net, c[:, k]]
    w = words[np.concatenate([c, INV[net][:, None]], axis=1)].reshape(n, -1)
    return [r[r != NONE] for r in w]


def net_clifford(slots, group):
    """The Clifford each row of a gate table (rests and padding allowed) multiplies out to."""
    G = np.zeros(256, int)
    G[:len(GATES)] = group[3]
    net = np.zeros(len(slots), int)
    for k in range(slots.shape[1]):
        net = group[1][net, G[slots[:, k]]]
    return net


def damage(gates, fault, rng, group):
    """Dry run: the sequence with a planted fault."""
    g = np.array(gates)
    if fault == 'swap' and len(g) > 1:                       # two neighbours that do not commute
        for k in rng.permutation(len(g) - 1):
            a, b = group[3][g[k]], group[3][g[k + 1]]
            if group[1][a, b] != group[1][b, a]:
                g[[k, k + 1]] = g[[k + 1, k]]
                break
    elif fault == 'recovery' and len(g):
        g[-1] = (g[-1] + rng.integers(1, len(GATES))) % len(GATES)
    elif fault == 'missing' and len(g):
        g[rng.integers(len(g))] = 255
    return g


# ------------------------------------------------------------------------------------------------ the memory
def grid(slot):
    """A gate every ``slot`` G cycles: (grid step, grid places per gate). A step has 8 bits."""
    k = -(-slot // 255)
    return -(-slot // k), k


def encode(gates, step, per, nseg):
    from qick.qick2 import stream as S
    g = np.full(max(len(gates) * per, nseg), S.REST, np.uint8)
    g[0:len(gates) * per:per] = gates
    return b''.join(S.segment(S.GRID8, step * len(s), s, step) for s in np.array_split(g, nseg)), len(g)


def segments(data):
    """[(length, step, gate bytes)] of the GRID8 segments in ``data``."""
    p, out = 0, []
    while p < len(data):
        h = int.from_bytes(data[p:p + 8], 'little')
        step, ln = h >> 42 & 255, h >> 16 & 0xFFFFFF
        n = ln // step
        out.append((ln, step, np.frombuffer(data, np.uint8, n, p + 8)))
        p += 8 + n + -n % 8
    return out


class Plan:
    """Sequences, their place in the memory, and the list of shots."""

    def __init__(self, args, g, len_gate, woff, rlen, results, fault=None):
        self.group = group = cliffords()
        rng, frng = np.random.default_rng(args.seed), np.random.default_rng(args.seed + 1)
        slot = max(len_gate + int(round(args.spacing_ns * g)), len_gate)
        self.sets = []
        for idle in [0.0] + list(args.idle_ns):
            if idle < 0:
                raise Q.Abort('--idle-ns must not be negative')
            step, per = grid(slot + int(round(idle * g)))
            self.sets.append(dict(idle=idle, step=step, per=per, slot=step * per, ns=step * per / g))
        self.rows = [dict(set=0, m=0, ref='g'), dict(set=0, m=0, ref='e')] + \
            [dict(set=k, m=m, ref=None, tail=t) for k in range(len(self.sets)) for m in args.lengths
             for t in (('none', 'ge', 'ef ge') if args.ef_freq else ('none',))]
        self.rows[0]['tail'], self.rows[1]['tail'] = 'none', 'ge'
        if args.ef_freq:
            self.rows[2:2] = [dict(set=0, m=0, ref=t, tail=t) for t in ('ef ge', 'ge ef ge', 'ge ef')]
        self.image, self.kb, self.words, self.D, self.ngate, self.block = [], 0, [], [], [], []
        self.nsegs = []
        for r in self.rows:
            s = self.sets[r['set']]
            tail = np.array([EF if x == 'ef' else 0 for x in LV.TAILS[r['tail']]], int)
            seqs = [np.array([], int)] if r['ref'] else sequences(rng, r['m'], args.seqs, group)
            longest = (max(len(x) for x in seqs) + len(tail)) * s['slot']
            nseg = max(1, -(-longest // 60000))
            if nseg not in self.nsegs:
                self.nsegs.append(nseg)
            r.update(first=len(self.words), n=len(seqs))
            for x in seqs:
                if fault and not r['ref']:
                    x = damage(x, fault, frng, group)
                x = np.concatenate([x, tail]).astype(int)
                data, places = encode(x, s['step'], s['per'], nseg)
                self.words.append((self.kb, len(data)))
                self.D.append((args.head + places * s['step'] + 1) & ~1)
                self.ngate.append(len(x))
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
        self.seq_kb = self.kb
        self.lists = [self.add_list(self.shot_seq[r]) for r in self.runs]

    def add_list(self, seqs):
        """A list for the conductor: these sequences in this order. Its address, KB."""
        a = np.zeros((len(seqs), 2), '<u8')
        for k, q in enumerate(seqs):
            kb, n = self.words[q]
            a[k] = kb | n // 8 << 32, self.D[q] | self.block[q] << 32 | (0x8000 | k) << 40
        data = a.tobytes()
        self.image.append(data + bytes(-len(data) % 1024))
        kb, self.kb = self.kb, self.kb + len(self.image[-1]) // 1024
        return kb

    def write(self, mem, limit):
        """All of it to the PL memory, and back. True if it reads back the same."""
        b, same = b''.join(self.image), True
        if len(b) > limit:
            raise Q.Abort('the sequences need %d MB' % (len(b) >> 20))
        self.back = []
        for a in range(0, len(b), 1 << 20):
            mem.write(a, b[a:a + (1 << 20)])
            self.back.append(mem.read(a, len(b[a:a + (1 << 20)])))
        self.back = b''.join(self.back)
        return self.back == b

    def decode(self, r):
        """The gate places of row r's sequences as they are in the memory: (n x places table, D of each)."""
        rows = []
        for q in range(r['first'], r['first'] + r['n']):
            kb, n = self.words[q]
            rows.append(np.concatenate([s[2] for s in segments(self.back[kb * 1024:kb * 1024 + n])]))
        w = max(len(x) for x in rows)
        return np.array([np.concatenate([x, np.full(w - len(x), NONE, np.uint8)]) for x in rows])


# ------------------------------------------------------------------------------------------------ gates and qubit
def gate_settings(args):
    """{name: (amplitude, phase in degrees, DRAG in ns)}"""
    given = {}
    for name, amp, ph, dr in args.gate:
        if name not in GATES:
            raise Q.Abort('--gate %s: one of %s' % (name, ' '.join(GATES)))
        given[name] = (float(amp), float(ph), float(dr))
    out = dict(x180=(args.pi_amp, 0.0, args.drag_ns), y180=(args.pi_amp, 90.0, args.drag_ns),
               x90=(args.pi_amp / 2, 0.0, args.drag_ns), y90=(args.pi_amp / 2, 90.0, args.drag_ns))
    out.update({k: v for k, v in given.items() if k in out})
    for k in ('x90', 'y90'):
        a, ph, dr = out[k]
        out['m' + k] = given.get('m' + k, (a, ph + 180.0, dr))
    return out


def drive_tables(board, st, args, plan, gates, env):
    """Pulses 0 .. 5: the gates. Per number of segments three blocks: open the sequence and wait, play it, end."""
    from qick.qick2.player_emu import Fixed, Tables
    tb, addr, mem = Tables(board.q2.player_cfg(st.t_drv['index'])), {}, []
    for name in GATES:
        amp, ph, dr = gates[name]
        if dr not in addr:
            addr[dr] = len(mem) * len(env(dr))
            mem.append(env(dr))
        tb.pulse(freq=st.fw_q, phase=QQ.turns(ph), gain=board.gain_word(amp), env=addr[dr] // 16, dur=len(env(dr)))
    if args.ef_freq:                                         # without DRAG
        if 0.0 not in addr:
            addr[0.0] = len(mem) * len(env(0.0))
            mem.append(env(0.0))
        tb.pulse(freq=board.q2.freq_word(args.ef_freq), gain=board.gain_word(args.ef_amp or args.pi_amp / np.sqrt(2)), env=addr[0.0] // 16, dur=len(env(0.0)))
    e = np.concatenate(mem)
    st.check_drive_len(len(e), 'the gate envelopes')
    if np.abs(e.imag).max() > 32767:
        raise Q.Abort('--drag-ns: the quadrature part is beyond full scale')
    board.q2.load_envelope(st.t_drv['index'], np.round(e.real).astype(int), np.round(e.imag).astype(int))
    stream, opens = [], {}
    for k, n in enumerate(plan.nsegs):
        opens[3 * k] = 0
        stream.append(3 * k + 1)
        tb.block([], length=args.head, next=Fixed(3 * k + 1))
        tb.block([], length=8, reps=n, next=Fixed(3 * k + 2))
        tb.block([], length=8)
    return tb, stream, opens, e


def gate_error_time(t_ns, t1_us, t2_us):
    """Average error of a gate that only waits t_ns."""
    return 0.5 - np.exp(-t_ns / (1e3 * t1_us)) / 6 - np.exp(-t_ns / (1e3 * t2_us)) / 3


def clifford_p(r_gate, group):
    """p of a Clifford whose gates each have the average error r_gate."""
    n = (group[0] != NONE).sum(axis=1)
    return float(np.mean((1 - 2 * r_gate) ** n))


def gate_error(p, group):
    """The average error per gate that gives this p per Clifford."""
    lo, hi = -0.1, 0.5
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if clifford_p(mid, group) > p else (lo, mid)
    return (lo + hi) / 2


class FakeQubit:
    """Two levels (and f, only its population: --fake-shelf, --fake-leak, ef pulses) with T1, T2 and a depolarizing error per gate. A gate turns by its table entry's amplitude x the area of the
    envelope's in-phase part, about the axis of its phase. The x180 entry is taken as an exact pi pulse, and the Y drive as
    --fake-y-gain times as strong as the X drive. The quadrature part (DRAG) is taken to cancel the third level, which is not simulated."""

    def __init__(self, tb, env, args, g, t1, t2, seed):
        self.rng, self.g, self.t1, self.t2, self.eps, self.th = np.random.default_rng(seed), g, t1 * 1e3, t2 * 1e3, args.fake_gate_error, args.fake_thermal
        self.f0, self.leak, self.xef, self.tf = args.fake_shelf, args.fake_leak, args.fake_ef_error, (args.tf_us or t1 / 2) * 1e3
        area = lambda p: p.gain * np.sum(env.real[16 * p.env:16 * p.env + p.dur])       # noqa: E731
        ref = [area(tb.pulses[0]), area(tb.pulses[0]) / args.fake_y_gain]
        self.R = np.zeros((256, 3, 3))
        self.R[:] = np.eye(3)
        for i, p in enumerate(tb.pulses[:EF]):
            ph = 2 * np.pi * p.phase / 2 ** 32
            v = np.pi * area(p) * np.array([np.cos(ph) / ref[0], np.sin(ph) / ref[1], 0])
            a = np.linalg.norm(v)
            k = np.cross(np.eye(3), v / a) * -1
            self.R[i] = (np.eye(3) + np.sin(a) * k + (1 - np.cos(a)) * k @ k) * (1 - 2 * self.eps)

    def excited(self, slots, step):
        """Population of e and f after each row of a table of gate places, ``step`` G cycles each."""
        dt = step / self.g
        d1, d2, z0 = np.exp(-dt / self.t1), np.exp(-dt / self.t2), 1 - 2 * self.th / (1 - self.f0)
        heat, cool = self.f0 / self.th / self.tf * dt, dt / self.tf
        v, f = np.zeros((len(slots), 3)), np.full(len(slots), self.f0)           # v: Bloch vector x population of g and e
        v[:, 2] = z0 * (1 - f)
        for k in range(slots.shape[1]):
            on = slots[:, k] != NONE
            w = np.einsum('nij,nj->ni', self.R[slots[:, k]], v) * [d2, d2, d1]
            w[:, 2] += z0 * (1 - d1) * (1 - f)
            e = (1 - f - w[:, 2]) / 2
            up = e * (heat + self.leak * (slots[:, k] < EF)) - f * cool + (e - f) * (1 - self.xef) * (slots[:, k] == EF)
            w[:, 2] += up                                    # e loses it
            v, f = np.where(on[:, None], w, v), np.where(on, f + up, f)
        return (1 + f - v[:, 2]) / 2


# ------------------------------------------------------------------------------------------------ the analysis
def fit_decay(m, y, s):
    """Weighted fit y = B + A p^m. dict p, r (error per Clifford), A, B with errors, chi2 per degree of freedom."""
    m, y, w = np.asarray(m, float), np.asarray(y), 1 / np.asarray(s)

    def lin(p):
        q = p ** m
        X = np.stack([np.ones_like(q), q], axis=1) * w[:, None]
        c = np.linalg.lstsq(X, y * w, rcond=None)[0]
        return c, float(((X @ c - y * w) ** 2).sum())
    u = np.linspace(np.log(1e-6), np.log(0.7), 400)             # u = log(1 - p)
    for _ in range(4):
        c2 = [lin(1 - np.exp(x))[1] for x in u]
        k = int(np.argmin(c2))
        u = np.linspace(u[max(k - 1, 0)], u[min(k + 1, len(u) - 1)], 60)
    p = 1 - np.exp(u[int(np.argmin([lin(1 - np.exp(x))[1] for x in u]))])
    (B, A), chi2 = lin(p)
    J = np.stack([A * m * p ** (m - 1), p ** m, np.ones_like(m)], axis=1) * w[:, None]
    cov = np.linalg.pinv(J.T @ J)
    dof = max(len(m) - 3, 1)
    e = np.sqrt(np.diag(cov) * max(chi2 / dof, 1.0))
    s0 = np.sqrt([0, 1, 1] @ cov @ [0, 1, 1] * max(chi2 / dof, 1.0))
    return dict(p=p, dp=e[0], r=(1 - p) / 2, dr=e[0] / 2, A=A, dA=e[1], B=B, dB=e[2], start=A + B, dstart=s0, chi2=chi2 / dof)


def levels(args, res, plan, row, z, group):
    """--ef-freq: populations against length, the error of a gate and its leakage."""
    ref = {r['ref']: i for i, r in enumerate(plan.rows) if r['ref']}
    zg, ze = z[row == ref['g']], z[row == ref['e']]
    ax = np.conj(ze.mean() - zg.mean()) / abs(ze.mean() - zg.mean())
    x = z * ax
    x, y = x.real, x.imag
    h = F.gauss2_hist(x[row == ref['g']], x[row == ref['e']])
    if not res.check('the clouds of g and e are at least 2 sigma apart', h['ok'] and h['significant'], h['summary'], '>= 2'):
        return None
    q = {k: v[0] for k, v in h['params'].items()}
    cl = (q['mu_g'], q['mu_e']), (q['sigma_g'], q['sigma_e'])
    w = {i: LV.excited_weight(x[row == i], *cl) for i in range(len(plan.rows)) if (row == i).any()}
    rest = LV.populations(*zip(*(w[ref[t]] for t in ('g', 'e', 'ef ge', 'ge ef ge'))))
    show = lambda p: 'g %.3f(%.0f) e %.3f(%.0f) f %.3f(%.0f), sum %.3f(%.0f)' % tuple(          # noqa: E731
        b for n in ('g', 'e', 'f', 'total') for b in (p[n], 1000 * p['d' + n]))
    print('  at rest: %s; ef pulse error %.3f(%.0f)' % (show(rest), rest['x'], 1000 * rest['dx']))
    i = ref['ge ef']
    print('  prepared f: weight of the e cloud %.3f, mean I %+.2f, Q %+.2f sigma from the prepared e' % (
        w[i][0], *((v[row == i].mean() - v[row == ref['e']].mean()) / np.mean(cl[1]) for v in (x, y))))
    res.measure('populations at rest', rest)
    res.check('the ef pulse works', rest['x'] - 2 * rest['dx'] < 0.1, round(rest['x'], 3), 'error < 0.1; else set --ef-amp or --ef-freq', required=False)
    ng, out = float((group[0] != NONE).sum(axis=1).mean()), []
    allp = []
    for k, s in enumerate(plan.sets):
        ms = sorted({r['m'] for r in plan.rows if not r['ref'] and r['set'] == k})
        ps = []
        for m in ms:
            j = [next(i for i, r in enumerate(plan.rows) if not r['ref'] and (r['set'], r['m'], r['tail']) == (k, m, t)) for t in ('none', 'ge', 'ef ge')]
            a = np.array([w[i] for i in j])
            ps.append(LV.raw(1 - a[:, 0], a[:, 1], rest['x']))
            print('    gate %.1f ns apart, %5d Cliffords: %s' % (s['ns'], m, show(ps[-1])))
        allp += ps
        get = lambda n: np.array([p[n] for p in ps])                            # noqa: E731
        m, pol, dpol, f, df = np.array(ms, float), get('pol'), get('dpol'), get('f'), get('df')
        (A, lr), C, c1 = LV.least_squares(lambda v: (v[0] * np.exp(-2 * m * np.exp(v[1])) - pol) / dpol, [pol[0], np.log(1e-3)], [0, -14], [1.2, -1], 100)
        dA, dlr = np.sqrt(np.diag(C))
        r, dr = float(np.exp(lr)), float(np.exp(lr) * dlr)                      # (1 - p) / 2 per Clifford, p = exp(-2 r)
        # f, from the value at rest: v = its end, the rate per Clifford, the start; L1 = end x rate goes up, L2 = the rest comes back
        ff = lambda v: v[0] + (v[2] - v[0]) * np.exp(-m * v[1])                 # noqa: E731
        tc = s['ns'] * ng / 1e3
        cool = tc / (args.tf_us or args.t1_us / 2)
        # the lifetime of f is only known roughly: within a factor of 2
        (end, k_, f0), C, c2 = LV.least_squares(lambda v: np.concatenate([(ff(v) - f) / df, [(v[2] - rest['f']) / rest['df'], np.log(v[1] * (1 - v[0]) / cool) / 0.7]]),
                                                             [0.2, 1.2 * cool, rest['f']], [0, cool / 20, 0], [0.6, cool * 20, 0.6], 100)
        L1, L2, dend = end * k_, (1 - end) * k_, float(C[0, 0] ** 0.5)
        dL1, dL2 = (float((np.array(v) @ C[:2, :2] @ v) ** 0.5) for v in ([k_, end], [-k_, 1 - end]))
        rg, drg = (r + L1 / 2) / ng, float(np.hypot(dr, dL1 / 2)) / ng
        o = dict(name='gate %.1f ns apart' % s['ns'], ns=s['ns'], A=A, dA=dA, r=r, dr=dr, L1=L1, dL1=dL1, L2=L2, dL2=dL2, f_end=end, df_end=dend, rg=rg, drg=drg,
                 rg_ge=r / ng, chi2=[c1 / max(len(m) - 2, 1), c2 / max(len(m) - 1, 1)])
        o['heat'] = rest['f'] / max(rest['e'], 1e-3) * cool / 2                  # expected L1: half of g and e is in e
        o['m'], o['populations'] = ms, ps
        out.append(o)
        lim = gate_error_time(s['ns'], args.t1_us, args.t2_us)
        print('  RESULT %s: error per gate %.3e +- %.1e, of which g-e %.3e and leakage %.3e; coherence limit (T2*) %.3e; chi2 %.1f %.1f' % (
            o['name'], rg, drg, r / ng, L1 / 2 / ng, lim, *o['chi2']))
        print('    leakage per Clifford %.2e +- %.1e, back %.2e +- %.1e, f ends at %.3f(%.0f); expected from heating (f at rest): %.2e, end %.3f' % (
            L1, dL1, L2, dL2, end, 1000 * dend, o['heat'], o['heat'] / (o['heat'] + cool)))
        res.measure('%s: three levels' % o['name'], o)
        res.check('%s: the decay of g - e is resolved' % o['name'], dr < r / 3, '%.2e +- %.1e' % (r, dr), 'to better than 1/3')
        res.check('%s: exponentials describe g - e and f' % o['name'], max(o['chi2']) < 4, [round(c, 2) for c in o['chi2']], 'chi2 per dof < 4', required=False)
    tot = np.array([[p['total'], p['dtotal']] for p in allp + [rest]])
    u, du = 1 - np.average(tot[:, 0], weights=tot[:, 1] ** -2), float((tot[:, 1] ** -2).sum() ** -0.5)
    print('  RESULT 1 - sum of the three: %.4f +- %.4f (g read as e without a change of state, and pulse errors)' % (u, du))
    res.measure('1 - sum of g, e and f', [u, du])
    if len(out) > 1:                                                             # L1 per Clifford = a ng + b t
        t = np.array([o['ns'] * ng / 1e3 for o in out])
        d = np.array([o['dL1'] for o in out])
        X = np.stack([np.full(len(t), ng), t], axis=1) / d[:, None]
        C = np.linalg.pinv(X.T @ X)
        c = C @ X.T @ (np.array([o['L1'] for o in out]) / d)
        print('  RESULT leakage: per gate (pulses) %.2e +- %.1e; per us (heating) %.2e +- %.1e, expected from f at rest %.2e' % (
            c[0], C[0, 0] ** 0.5, c[1], C[1, 1] ** 0.5, out[0]['heat'] / t[0]))
        res.measure('leakage per gate, and per us', [[c[0], C[0, 0] ** 0.5], [c[1], C[1, 1] ** 0.5]])

    def draw(axs):
        for o, mk in zip(out, 'os^v'):
            for n, c in zip('gef', ('C0', 'C1', 'C2')):
                axs.errorbar(o['m'], [p[n] for p in o['populations']], [p['d' + n] for p in o['populations']], fmt=mk + '-', color=c, label='%s, %.0f ns' % (n, o['ns']))
        axs.set_xscale('log')
        axs.set_xlabel('Cliffords')
        axs.set_ylabel('population')
        axs.legend(fontsize=6)
    res.plot(draw)
    return out, u, du, rest


def analyse(args, res, plan, row, seq, z, group):
    """Survival per length, the fits and the error budget."""
    ref = {r['ref']: z[row == i] for i, r in enumerate(plan.rows) if r['ref'] in ('g', 'e')}
    zg, ze = ref['g'].mean(), ref['e'].mean()
    ax = (ze - zg) / abs(ze - zg)
    x = ((z - zg) * np.conj(ax)).real / abs(ze - zg)                # 0: as g, 1: as e
    sg = x[row == 0].std() / np.sqrt((row == 0).sum())
    snr = 1 / np.hypot(sg, x[row == 1].std() / np.sqrt((row == 1).sum()))
    res.measure('references: |e - g| in standard errors', round(float(snr), 1))
    res.check('the reference shots g and e differ', snr >= 20, round(float(snr), 1), '>= 20')
    out = []
    for k, s in enumerate(plan.sets):
        m, y, dy = [], [], []
        for i, r in enumerate(plan.rows):
            if r['ref'] or r['set'] != k or r['tail'] != 'none':
                continue
            sel = row == i
            q, inv = np.unique(seq[sel], return_inverse=True)
            n = np.bincount(inv)
            means = np.bincount(inv, 1 - x[sel]) / n
            m.append(r['m'])
            y.append(np.average(means, weights=n))
            within = np.sqrt(np.var(x[sel]) / sel.sum())
            dy.append(max(within, means.std(ddof=1) / np.sqrt(len(q))) if len(q) > 2 else within)
        f = fit_decay(m, y, dy)
        nm = 'gate %.1f ns apart' % s['ns'] + (' (%.0f ns idle)' % s['idle'] if s['idle'] else '')
        f.update(ns=s['ns'], rg=gate_error(f['p'], group), name=nm, m=m, y=y, dy=dy)
        f['drg'] = f['dr'] * f['rg'] / f['r'] if f['r'] > 0 else f['dr']
        out.append(f)
        res.store('set%d_m_survival_error' % k, np.array([m, y, dy]))
        res.measure('%s: fit' % nm, {a: f[a] for a in ('p', 'dp', 'A', 'dA', 'B', 'dB', 'start', 'dstart', 'chi2')})
        print('  survival, %s: %s' % (nm, ' '.join('%d:%.3f(%d)' % (a, b, round(c * 1000)) for a, b, c in zip(m, y, dy))))
        print('  RESULT %s: error per Clifford %.3e +- %.1e, per gate %.3e +- %.1e' % (nm, f['r'], f['dr'], f['rg'], f['drg']))
        res.check('%s: the decay is resolved' % nm, 0.2 < f['A'] < 1.5 and f['dB'] < 0.2 and 0 < f['dr'] < f['r'] / 3,
                  'A %.3f, B %.3f +- %.3f, r %.2e +- %.1e' % (f['A'], f['B'], f['dB'], f['r'], f['dr']),
                  'A 0.2 .. 1.5, B to 0.2, r to better than 1/3; else longer sequences')
        res.check('%s: survival at length 0' % nm, args.survival_min <= f['start'] <= 2 - args.survival_min, round(f['start'], 3),
                  '%.2f .. %.2f' % (args.survival_min, 2 - args.survival_min))
        res.check('%s: a single exponential describes it' % nm, f['chi2'] < 4, round(f['chi2'], 2), 'chi2 per dof < 4', required=False)
        res.check('%s: it ends at 1/2' % nm, abs(f['B'] - 0.5) < 0.1 + 3 * f['dB'], round(f['B'], 3), '0.5 +- 0.1', required=False)
        for lab, t2 in (('T2*', args.t2_us), ('T2 echo', args.t2e_us)):
            if t2 is None:
                continue
            lim = gate_error_time(s['ns'], args.t1_us, t2)
            f['limit ' + lab] = lim
            print('    coherence limit (T1 %.4g us, %s %.4g us, %.1f ns): per gate %.3e, per Clifford %.3e' % (
                args.t1_us, lab, t2, s['ns'], lim, (1 - clifford_p(lim, group)) / 2))
            print('    gate error beyond that limit: %.3e +- %.1e per gate' % (f['rg'] - lim, f['drg']))
            res.measure('%s: per gate: measured, error, coherence limit with %s, difference' % (nm, lab), [f['rg'], f['drg'], lim, f['rg'] - lim])
    if len(out) > 1:                                               # error per gate against time per gate: a straight line
        t, y, w = np.array([f['ns'] for f in out]), np.array([f['rg'] for f in out]), np.array([1 / f['drg'] for f in out])
        X = np.stack([np.ones_like(t), t], axis=1) * w[:, None]
        cov = np.linalg.pinv(X.T @ X)
        c, e = cov @ X.T @ (y * w), np.sqrt(np.diag(cov))
        print('  RESULT from the idle sets: error per gate at zero time %.3e +- %.1e; time adds %.3e +- %.1e per us' % (c[0], e[0], c[1] * 1e3, e[1] * 1e3))
        res.measure('idle sets: error per gate at zero time, and per us of time', [[c[0], e[0]], [c[1] * 1e3, e[1] * 1e3]])
        slope = (gate_error_time(1.0, args.t1_us, args.t2_us)) * 1e3
        res.measure('idle sets: per us of time expected from T1 and T2*', slope)

    def draw(axs):
        for f in out:
            h = axs.errorbar(f['m'], f['y'], f['dy'], fmt='o', label='%s: r/gate %.2e' % (f['name'], f['rg']))
            mm = np.geomspace(1, max(f['m']), 200)
            axs.plot(mm, f['B'] + f['A'] * f['p'] ** mm, color=h[0].get_color())
        axs.set_xscale('log')
        axs.set_xlabel('Cliffords')
        axs.set_ylabel('survival')
        axs.legend(fontsize=7)
    res.plot(draw)
    return out


# ------------------------------------------------------------------------------------------------ the test
def emulate(board, st, args, res, plan, words, drive, read, par):
    """One shot of every row on the image's emulator: its pulses must be those decoded from the memory."""
    from qick.qick2 import top_emu
    tb, stream, opens = drive
    seqs = [r['first'] for r in plan.rows]
    n = len(seqs)
    kb = plan.emu_list
    em = top_emu.Q2Emu(board.desc)
    em.stream_memory(lambda off, k: plan.back[off:off + k])
    em.tables(st.t_drv['index'], (tb.cfg, tb), stream=stream, opens=opens)
    em.tables(st.t_read['index'], (read.cfg, read))
    em.template(st.ro['name'], 0, 0, 0, st.nsamp - 1)
    em.measure_with(lambda w: (0, 0, 0))
    relax = 2 * ((st.woff + st.nr // 16 + par[2] + 3000) // 2)
    p = [n, relax] + par[2:3] + [kb] + par[4:]
    span = sum(plan.D[q] + relax for q in seqs)
    r = em.run_conductor(words, params=p, until=span + par[2] + 12000, max_instr=30_000_000)
    T, want, wins = r.marks[0], [], []
    for r_, q in zip(plan.rows, seqs):
        t = T + args.head
        for ln, step, g in segments(plan.back[plan.words[q][0] * 1024:plan.words[q][0] * 1024 + plan.words[q][1]]):
            want += [(t + step * k, int(g[k])) for k in np.nonzero(g != 255)[0]]
            t += ln
        wins.append(T + plan.D[q] + st.woff)
        T += plan.D[q] + relax
    tr, off = r.tones[st.t_drv['name']], board.desc['timing']['player_time_offset']
    want = [(t,) + tuple(getattr(tb.pulses[i], a) for a in ('freq', 'phase', 'gain', 'env', 'dur')) for t, i in want]
    got = [(e.t + tr.t0 - off, e.freq, (e.phase - e.freq * 16 * e.t) % 2 ** 32, e.gain, e.env, e.dur) for e in tr.pulses]
    res.check('emulator: one shot of each of %d rows plays the pulses in the memory, at their times' % n, got == want, len(got), len(want))
    res.check('emulator: every window at its time', [w.T for w in r.windows] == wins and r.marks[-1] == S1.END | n, len(r.windows), n)
    res.check('emulator: no late, stale, underrun or overlap flag', not any(any(f.values()) for f in r.flags.values()), r.flags, 'none')


def body(board, args, res):
    from qick.qick2 import stream_drv
    q2, d = board.q2, board.desc
    if not d.get('stream') or not (d.get('conductor') or {}).get('stream'):
        raise Q.Skip('this image has no streams from the conductor ([player] stream, [conductor] stream)')
    if args.t1_us is None or args.t2_us is None:
        if not board.fake:
            raise Q.Abort('--t1-us and --t2-us are required on a board (the coherence limit)')
        args.t1_us, args.t2_us = args.t1_us or 250.0, args.t2_us or 70.0
    if len(set(args.lengths)) < 4 or min(args.lengths) < 1:
        raise Q.Abort('--lengths: at least four different ones')
    if args.shots < 2 or args.seqs < 1:
        raise Q.Abort('--shots and --seqs: at least 2 and 1')
    S1.readout_limit(board, args)
    st = QQ.Setup(board, args, res, need_avg=False)
    words = S1.program(board, args, res, 's3_rbstream')
    st.nsamp = 8 * int(round(args.window_ns * st.fs_adc / 8000.0))
    gate_ns = args.gate_ns or 4 * args.sigma_ns
    trunc = gate_ns / args.sigma_ns / 2
    env = lambda dr: QQ.drag_env(args.sigma_ns, st.fs, dr, trunc)              # noqa: E731
    n = len(env(0.0))
    gates = gate_settings(args)
    res.measure('gates: amplitude, phase (deg), DRAG (ns)', gates)
    res.measure('gate pulse', '%.1f ns, Gaussian of %.1f ns; x180: amplitude x area %.5f x %.3f ns' % (
        n / st.fs, args.sigma_ns, gates['x180'][0], QQ.area_ns(env(0.0), st.fs)))
    lead, relax = 4000, 2 * int(round(args.period_us * 1000 * st.g / 2))
    if relax < st.woff + st.nr // 16 + lead + 2000:
        raise Q.Abort('--period-us is too short for the readout')
    t0 = time.time()
    plan = Plan(args, st.g, n // 16, st.woff, st.nr, st.ro.get('results', 1024), args.dry_fault if board.fake else None)
    if len(plan.nsegs) > 20:
        raise Q.Abort('too many different numbers of segments: %d' % len(plan.nsegs))
    plan.emu_list = plan.add_list([r['first'] for r in plan.rows])
    secs = float(sum(plan.D[q] + relax for q in plan.shot_seq)) / (st.g * 1e9)
    for s in plan.sets:
        res.measure('set with %.0f ns idle: a gate every' % s['idle'], round(s['ns'], 2), 'ns')
    print('  %d sequences in %.1f MB (%.1f s); %d shots in %d runs, about %.0f s of play' % (
        len(plan.words), plan.kb / 1024, time.time() - t0, len(plan.shot_seq), len(plan.runs), secs))
    mem = stream_drv.Streams(q2, mem=stream_drv.FakeMem() if board.fake else None)
    mem.wait_memory()
    res.check('the memory reads back as written', plan.write(mem.mem, d['stream']['mem_bytes']), '%d KB' % plan.kb, 'equal')
    tables = [plan.decode(r) for r in plan.rows]
    ends = [plan.group[3][0] if LV.TAILS[r['tail']].count('ge') % 2 else 0 for r in plan.rows]              # the tail is not part of the identity
    wrong = sum(int((net_clifford(t, plan.group) != e).sum()) for t, r, e in zip(tables, plan.rows, ends) if not r['ref'])
    res.check('every sequence in the memory multiplies out to the identity', wrong == 0, '%d of %d wrong' % (wrong, sum(r['n'] for r in plan.rows if not r['ref'])), 0)
    print('  memory written and checked after %.0f s' % (time.time() - t0))
    tb, stream, opens, e = drive_tables(board, st, args, plan, gates, env)
    read = S1.readout_tables(board, st)
    q2.ro_template(st.ro['index'], 0, st.pinc, 0, st.nsamp)
    q2.ro_skip_averaged_results(st.ro['index'], False)
    S1.clean_start(board, res, st.ro['index'])
    par = [0, relax, lead, 0, st.t_drv['index'], st.t_read['index'], st.ro['target'], 0, st.woff, 0]
    run = S1.Runner(board, args, res, st, words, [(st.t_drv['index'], tb, stream, opens), (st.t_read['index'], read, (), None)])
    t2 = args.t2_us
    if board.fake:
        emulate(board, st, args, res, plan, words, (tb, stream, opens), read, par)
        fq = FakeQubit(tb, e, args, st.g, args.t1_us, t2, args.seed + 2)
        pe = np.concatenate([args.fake_misread + (1 - args.fake_misread) * fq.excited(t, plan.sets[r['set']]['step']) for t, r in zip(tables, plan.rows)])
        played = np.concatenate([(t < NONE).sum(axis=1) for t in tables])
    used, z = [], []
    D, ngate = np.array(plan.D), np.array(plan.ngate)
    for k, idx in enumerate(plan.runs):
        if run.out_of_time():
            res.note('stopped after %d of %d runs: --max-min %.1f' % (k, len(plan.runs), args.max_min))
            break
        q = plan.shot_seq[idx]
        start = np.concatenate([[0], np.cumsum(D[q][:-1] + relax)]) + D[q]           # readout starts
        rp = dict(tag=[0x8000 | i for i in range(len(idx))], t=start - start[0], seconds=float(start[-1] + relax) / (st.g * 1e9),
                  drive=lambda rr, q=q: int(ngate[q].sum()), read=len(idx),
                  tail=float(D[q[-1]] + lead) / (st.g * 1e9))
        p = [len(idx), relax, lead, plan.lists[k]] + par[4:]
        name = 'run %d of %d' % (k + 1, len(plan.runs))
        if board.fake:
            y = S1.fake_blobs(fq.rng, (fq.rng.random(len(idx)) < pe[q]).astype(float))
            rr = [dict(tag=t, A=int(a) // 2, I=v.real, Q=v.imag, late=0, overlap=0) for t, a, v in zip(rp['tag'], start, y)]
            snap = {st.t_drv['index']: dict(pulses=int(played[q].sum())), st.t_read['index']: dict(pulses=len(idx))}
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
    res.store('shot_row', plan.shot_row[used])
    res.store('shot_sequence', plan.shot_seq[used])
    res.store('shot_I', z.real)
    res.store('shot_Q', z.imag)
    if args.ef_freq:
        res.measure('rows', plan.rows)
        three = levels(args, res, plan, plan.shot_row[used], z, plan.group)
        if board.fake and three:
            out, u, du, rest = three
            ng = float((plan.group[0] != NONE).sum(axis=1).mean())
            res.check('planted: f and e at rest', abs(rest['f'] - args.fake_shelf) < 4 * rest['df'] and abs(rest['e'] - args.fake_thermal) < 4 * rest['de'],
                      [round(rest['f'], 3), round(rest['e'], 3)], [args.fake_shelf, args.fake_thermal])
            res.check('planted: misread', abs(u - args.fake_misread) < 4 * du + 0.01, '%.4f +- %.4f' % (u, du), args.fake_misread)
            for f in out:
                want = 0.5 - 0.5 * (1 - 2 * args.fake_gate_error) * (1 - 2 * gate_error_time(f['ns'], args.t1_us, t2))
                leak = ng * (args.fake_leak + args.fake_shelf / args.fake_thermal * f['ns'] / 1e3 / (args.tf_us or args.t1_us / 2)) / 2
                res.check('%s: the planted error between g and e comes back' % f['name'], abs(f['rg_ge'] - want) <= 3 * f['dr'] / ng, '%.3e +- %.1e' % (f['rg_ge'], f['dr'] / ng), '%.3e' % want)
                res.check('%s: the planted leakage comes back' % f['name'], abs(f['L1'] - leak) <= 3 * f['dL1'], '%.2e +- %.1e' % (f['L1'], f['dL1']), '%.2e' % leak)
        return
    out = analyse(args, res, plan, plan.shot_row[used], plan.shot_seq[used], z, plan.group)
    if board.fake:
        for f in out:
            want = 1 - (1 - 2 * args.fake_gate_error) * (1 - 2 * gate_error_time(f['ns'], args.t1_us, t2))
            res.check('%s: the planted error per gate comes back' % f['name'], abs(f['rg'] - want / 2) <= 3 * f['drg'],
                      '%.3e +- %.1e' % (f['rg'], f['drg']), '%.3e' % (want / 2))


if __name__ == '__main__':
    sys.exit(Q.main('q2t21_rb', __doc__, add_args, body))
