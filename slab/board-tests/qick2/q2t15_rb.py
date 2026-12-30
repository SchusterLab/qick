#!/usr/bin/env python3
"""Q2T15 single-qubit randomized benchmarking: long streams of short drive pulses back to back.

Native gates X90, -X90, Y90, -Y90 (amplitude --half-amp, default --pi-amp / 2) and X180, Y180
(--pi-amp), all the Gaussian of --sigma-ns (+-2 sigma), --pulse-gap-ns apart (default 0: each pulse
starts on the clock the previous one ends). The 24 Cliffords are their shortest products (11/6 = 1.83
gates on average; the identity is no pulse). Each row is one random sequence of m Cliffords and the
recovery; the reference rows 'g' (no drive) and 'e' (the pi pulse) turn its readout
point into a population, and P(ground) = B + A p^m is fitted over all sequences (q2_fit.rb_decay):
p, the error per Clifford r = (1 - p) / 2 and per native gate (r / 1.83). A wrong spacing, a phase
error, a dropped or late pulse, or an amplitude that depends on what came before shows as a faster
decay or a P(ground) that does not start near 1.

Recovery (--recovery): 'rotation' (default) is the inverse of the sequence's net SU(2) rotation played
as one pulse: theta about an axis at phi in the XY plane (gain theta / pi x --pi-amp, phase phi), the
virtual Z that completes the inverse left out (nothing follows before the readout). The PS computes it
from quaternions in floating point (mode A: a pulse-table entry per sequence); the conductor in fixed
point (Q14 quaternions of the 24 Cliffords, a 20-step vectoring CORDIC at start, then two timed slot
writes and one start per shot; the host's bit-exact copy is recovery_words, checked in the emulator).
'clifford' plays the recovery Clifford from the table (standard RB, for comparison).

Mode B, the main one (conductor program s3_rbseq.c, host side ClifSweep here): the drive tone holds
24 blocks, one per Clifford, and the conductor draws each sequence itself (xorshift32 from the row's
seed, a 24 x 24 product table for the running product, the inverse table for the recovery) and
starts one Clifford block per Clifford, back to back, paced against the player's start queue. No
table holds a sequence, so its length has no table limit: the default lengths go to 55000 Cliffords
(about 1e5 gates, 8 ms). The next shot starts --period-us after the readout, whatever the length.
The host repeats the draws (the conductor's PRNG and Clifford tracking, checked to return every
sequence to the ground state) for the dry run's simulation, the time plan and the emulator, which
checks that the conductor starts exactly the host's blocks and writes the host's recovery words.
All channels at once (--drive-tones a,b,...; default the drive tone alone, up to 16): every tone
plays its own random sequence with its own seed, product and recovery, the conductor pushing for the
tone whose next start is earliest; an averaged window on every readout with an averager (unless
--one-readout). The fit and the dry run's planted qubit use the first tone. The conductor's cost per
push grows with the tone count (the emulator prints it): per-tone streaming from the RISC-V does not
scale to all channels, a finding for the player-side sequencing.
  rate     the short-gate requirement (--gate-ns, default 4 ns; --rate-only runs just this). The drive
           plays flat --gate-ns pulses at --rate-amp (near zero: only flags and timing count). Three
           rates: (1) the player from its own tables (one block of --rate-gates back to back: the
           player model, and on a board the player's flags: one record per G cycle); (2) the conductor
           pushing one start per gate (the old architecture's feed; a measurement only); (3) one start
           per Clifford. (2) and (3) are measured results plus a 'REQUIREMENT' check that is reported
           (info), not failed: the gap to 4 ns is a firmware finding.
  pace     how fast the conductor streams Clifford starts. The emulator gives its push cost per start,
           whether it keeps up with the Clifford blocks at --pulse-gap-ns, and else the smallest gap at
           which it does; on a board a sequence of --pace-cliffords is played at that gap and, when the
           drive player reports a late start, at gaps found by bisection down to the smallest with none.
           If the conductor cannot keep up with back-to-back gates the test says so with the measured
           rate (a firmware finding): the requested gap is not widened to hide it.
  rbseq    RB at --pulse-gap-ns; when pace found late starts there (--paced auto), again at the
           smallest gap without them ('rbseq paced'), so a valid RB number comes with the finding.
  irbseq   as rbseq with X180 after every Clifford: r_X180 = 1/2 (1 - p_irbseq / p_rbseq).
Mode A, a short cross-check (s3_rows.c, qick.qick2.rows.RowSweep): every sequence is one drive block
of native gates (one schedule entry per pulse), so the player's tables bound it: a pulse must start
below 2^DTW G cycles of its block (m <= 512 at 80 ns gates), and the sequences are packed into as
many table loads as 2^SAW schedule entries, 2^PAW pulses, 2^BAW blocks and 48 rows need.
  rb       each gate its own pulse-table entry with its phase (0, 90, 180, 270 deg);
  rbframe  every pulse an X pulse whose frame increment (before it) takes frame 0 to the gate's
           phase: the phase comes from the frame register, accumulated through the sequence;
  irb      rb with X180 after every Clifford.
When both are run, rbseq's p is compared with rb's and rbframe's with rb's.

Checks per run as q2t06 (DONE, MARK, per-row counts, averager counters and flags, player flags:
late, overlap, stale, underrun, lost commands; the emulator), limits and cards as q2t01. On a board the
emulator runs on the ARM (about 70k instructions a minute): it emulates rows of at most
--board-emulate-starts starts with a cap of 10 x (200 per start + 5000) instructions, prints the count,
and the pace part bisects on the board instead of in the emulator. Dry run: q2_qubit's planted
transmon (T1/T2 during and between pulses, the planted 3 % pi-amplitude error and 5 kHz detuning).
When rbseq and rb both run, rbseq is refitted over rb's lengths for the comparison (the streamed
lengths reach 1e3..1e5 Cliffords, where a slow second process bends a single exponential).
"""
import math
import sys

import numpy as np

import q2_fit as F
import q2_harness as Q
import q2_qubit as QQ

PARTS = ('rate', 'pace', 'rbseq', 'irbseq', 'rb', 'rbframe', 'irb')
SEQ_ROWS = 32                       # s3_rbseq.c
QUAT0 = 216 + 4 * SEQ_ROWS          # s3_rbseq.c: the 24 Q14 quaternions, then RMODE RBLK RLEN PIGAIN
NT0, TONES0, ROS0 = 214, 396, 412   # s3_rbseq.c: NT, NRO; drive tones; readout targets
MAXT, MAXRO = 16, 4


def tone_seed(seed, t):
    """s3_rbseq.c: tone t's seed for a row's SEED."""
    s_ = seed if t == 0 else (seed ^ (t * 0x9E3779B9)) & 0xFFFFFFFF
    return s_ or 1
ROWS_CAP = 48

# ---------------------------------------------------------------------------------------------- Cliffords
_X = np.array([[0, 1], [1, 0]], complex)
_Y = np.array([[0, -1j], [1j, 0]], complex)
_I = np.eye(2, dtype=complex)

# native gates: name -> (phase in degrees, rotation in degrees)
GATES = {'X90': (0, 90), 'Y90': (90, 90), '-X90': (180, 90), '-Y90': (270, 90), 'X180': (0, 180), 'Y180': (90, 180)}


def rot(phase_deg, angle_deg):
    ph, th = np.radians(phase_deg), np.radians(angle_deg)
    n = np.cos(ph) * _X + np.sin(ph) * _Y
    return np.cos(th / 2) * _I - 1j * np.sin(th / 2) * n


def _key(U):
    """A unitary up to its global phase, as a hashable key."""
    k = int(np.argmax(np.abs(U.ravel()) > 1e-6))
    v = U.ravel() * np.exp(-1j * np.angle(U.ravel()[k]))
    return tuple(np.round(v.real, 6)) + tuple(np.round(v.imag, 6))


def clifford_table():
    """The 24 single-qubit Cliffords as shortest native-gate words: list of (unitary, [gate names]),
    the identity first; and a dict key -> index."""
    names = list(GATES)
    U = {n: rot(*GATES[n]) for n in names}
    found = {_key(_I): (_I, [])}
    frontier = [(_I, [])]
    while len(found) < 24:
        nxt = []
        for V, w in frontier:
            for n in names:
                W = U[n] @ V                                   # gate applied after the word
                k = _key(W)
                if k not in found:
                    found[k] = (W, w + [n])
                    nxt.append((W, w + [n]))
        if not nxt:
            raise RuntimeError('the native gates do not generate the Clifford group')
        frontier = nxt
    table = sorted(found.values(), key=lambda e: (len(e[1]), e[1]))
    index = {_key(V): i for i, (V, _) in enumerate(table)}
    return table, index


def sequence(rng, m, table, index, interleave=None, recovery='clifford'):
    """m random Cliffords (and the interleaved gate after each), then the recovery: the Clifford that
    undoes it, or (recovery 'rotation') one ('R', phase, angle) pulse, the inverse of the net rotation.
    Returns the list of native gate names and the number of Cliffords."""
    gates, V = [], _I
    for _ in range(m):
        c = int(rng.integers(len(table)))
        Uc, w = table[c]
        gates += w
        V = Uc @ V
        if interleave is not None:
            gates.append(interleave)
            V = rot(*GATES[interleave]) @ V
    if recovery == 'rotation':
        th, ph, _ = xy_rotation(qconj(quat(V)))
        if th > 1e-6:
            gates.append(('R', ph, th))
        return gates
    rec = index[_key(V.conj().T)]
    Ur, w = table[rec]
    gates += w
    if _key(Ur @ V) != _key(_I):
        raise RuntimeError('recovery Clifford does not undo the sequence')
    return gates


def ideal_ground(gates):
    """P(ground) of the ideal sequence (1 when the recovery is right): the self-check."""
    V = _I
    for g in gates:
        V = rot(*(GATES[g] if isinstance(g, str) else g[1:])) @ V
    return float(abs(V[0, 0]) ** 2)


# ---------------------------------------------------------------------------------------------- recovery rotation
# The recovery is the inverse of the sequence's net SU(2) rotation, played as one pulse: a rotation of
# theta about an axis at phi in the XY plane (gain theta / pi x --pi-amp, phase phi), followed by a
# virtual Z (gamma) that is not played: nothing follows it before the readout, and Z does not change
# P(ground). The PS computes it in floating point (quat, xy_rotation); the conductor in fixed point
# (Q14 quaternions, vectoring CORDIC: recovery_words is its bit-exact copy).

def quat(U):
    """SU(2) quaternion (w, x, y, z) of U = w I - i (x X + y Y + z Z), up to the global phase."""
    U = np.asarray(U, complex)
    U = U / np.sqrt(np.linalg.det(U))
    w = (U[0, 0] + U[1, 1]).real / 2
    z = ((U[1, 1] - U[0, 0]) / 2).imag
    x = -((U[0, 1] + U[1, 0]) / 2).imag
    y = ((U[1, 0] - U[0, 1]) / 2).real
    return np.array([w, x, y, z])

def qmul(a, b):
    w1, v1 = a[0], np.asarray(a[1:]); w2, v2 = b[0], np.asarray(b[1:])
    return np.concatenate([[w1 * w2 - v1 @ v2], w1 * v2 + w2 * v1 + np.cross(v1, v2)])

def qconj(q):
    return np.array([q[0], -q[1], -q[2], -q[3]])

def xy_rotation(q):
    """q = Rz(gamma) R_phi(theta): (theta, phi, gamma) in degrees (the pulse first, then a virtual Z)."""
    w, x, y, z = q
    th = 2 * math.atan2(math.hypot(x, y), math.hypot(w, z))
    ph = math.atan2(y, x) - math.atan2(z, w)
    ga = 2 * math.atan2(z, w)
    return math.degrees(th), math.degrees(ph) % 360, math.degrees(ga)

# fixed point, as the conductor
CORDIC_N = 20
ATAN = [int(round(math.atan(2.0 ** -i) / (2 * math.pi) * 2 ** 32)) for i in range(CORDIC_N)]

def s32(v):
    v &= 0xFFFFFFFF
    return v - (1 << 32) if v & 0x80000000 else v

def cordic(x, y):
    """Vectoring CORDIC on int32 (x, y): (atan2(y, x) as a uint32 turn fraction, K |(x, y)|)."""
    a = 0
    if x < 0:
        x, y, a = -x, -y, 0x80000000
    for i in range(CORDIC_N):
        dx, dy = y >> i, x >> i
        if y > 0:
            x, y, a = x + dx, y - dy, a + ATAN[i]
        else:
            x, y, a = x - dx, y + dy, a - ATAN[i]
    return a & 0xFFFFFFFF, x

def q14(q):
    return [int(round(v * 16384)) for v in q]

def recovery_words(qi, pigain):
    """The conductor's recovery for a product with Q14 quaternion qi: (gain word, phase word)."""
    w, x, y, z = qi
    w, x, y, z = w, -x, -y, -z                      # the inverse
    w, x, y, z = w << 14, x << 14, y << 14, z << 14
    a1, S = cordic(x, y)
    a2, C = cordic(w, z)
    h, _ = cordic(C, S)                             # theta / 2 in [0, 1/4 turn]
    gain = ((h >> 14) * pigain) >> 16
    return gain, (a1 - a2) & 0xFFFFFFFF

# ---------------------------------------------------------------------------------------------- limits
def table_limits():
    from qick.qick2.player_layout import Widths
    from qick.qick2.player_drv import WIDTHS
    W = WIDTHS if isinstance(WIDTHS, Widths) else Widths(spc=16, pw=32, rf=16, gw=16, sw=32)
    return dict(pulses=1 << W.PAW, sched=1 << W.SAW, blocks=1 << W.BAW, dt=(1 << W.DTW) - 1)


def add_args(p):
    QQ.add_common(p, reps=600)
    p.add_argument('--parts', nargs='+', default=['rate', 'pace', 'rbseq', 'irbseq', 'rb'], choices=list(PARTS),
                   help='what to run, in order (default: rate pace rbseq irbseq rb)')
    p.add_argument('--rate-only', action='store_true', help='only the rate part (--parts rate)')
    p.add_argument('--drive-tones', default=None,
                   help='mode B: comma-separated drive tones that each play their own random sequence at once (own '
                        'seed, own recovery); default the drive tone alone. The first (or --drive-tone) is the one '
                        'the dry run\'s planted qubit and the fit use')
    p.add_argument('--freq-qs', type=float, nargs='+', default=None,
                   help='drive frequency (MHz) per --drive-tones entry (default --freq-q for all)')
    p.add_argument('--one-readout', action='store_true',
                   help='mode B: an averaged window on the test readout only (default: on every readout with an '
                        'averager)')
    p.add_argument('--gate-ns', type=float, default=4.0,
                   help='rate: the required gate spacing and the short gate played (rounded to whole G clocks, '
                        'at least one; default 4 ns)')
    p.add_argument('--rate-amp', type=float, default=0.001, help='rate: drive amplitude (near zero: timing only)')
    p.add_argument('--rate-gates', type=int, default=4000, help='rate (1): gates in the table block')
    p.add_argument('--rate-cliffords', type=int, default=3000, help='rate (2), (3): Cliffords in the stream')
    p.add_argument('--seq-lengths', type=int, nargs='+',
                   default=[1, 4, 16, 64, 128, 256, 512, 3000, 20000, 55000],
                   help='rbseq / irbseq: Clifford counts (default up to 55000 Cliffords, about 1e5 gates; the '
                        'short ones resolve the decay and are compared with mode A)')
    p.add_argument('--paced', default='auto', choices=['auto', 'on', 'off'],
                   help='also run rbseq at the smallest gap the pace part found without late starts (auto: when the '
                        'requested gap had late starts)')
    p.add_argument('--pace-cliffords', type=int, default=3000, help='pace: Cliffords in the sequence of the scan')
    p.add_argument('--pace-reps', type=int, default=5, help='pace: repetitions per gap on a board')
    p.add_argument('--pace-step-g', type=int, default=2, help='pace: resolution of the gap bisection (G cycles)')
    p.add_argument('--emulate-starts', type=int, default=2500,
                   help='rbseq: emulate the longest sequence with at most this many starts (the conductor\'s pace)')
    p.add_argument('--board-emulate-starts', type=int, default=100,
                   help='on a board, emulated rows have at most this many starts (the emulator runs on the ARM, about '
                        '70k instructions a minute; its cap is 10 x %d per start + %d)' % (200, 5000))
    p.add_argument('--seq-seqs', type=int, default=3, help='rbseq / irbseq: random sequences per length (rows: 2 + lengths x this <= 32)')
    p.add_argument('--half-amp', type=float, default=None, help='amplitude of the 90 degree gates (default --pi-amp / 2)')
    p.add_argument('--pulse-gap-ns', type=float, default=0.0,
                   help='idle between consecutive gates (rounded to whole G clocks; default 0, back to back)')
    p.add_argument('--lengths', type=int, nargs='+', default=None,
                   help='Clifford counts (default: 1, 2, 4, ... as far as the tables, the rows and --max-len allow)')
    p.add_argument('--max-len', type=int, default=512, help='longest Clifford count of the default ladder')
    p.add_argument('--seqs', type=int, default=4, help='random sequences per length')
    p.add_argument('--seed', type=int, default=2026)
    p.add_argument('--recovery', default='rotation', choices=['rotation', 'clifford'],
                   help='rotation (default): the inverse of the net rotation as one pulse (gain theta/pi x --pi-amp, '
                        'phase from its axis; the conductor computes it in fixed point and writes it through slots '
                        '0 and 1); clifford: the recovery Clifford from the table (standard RB)')
    p.add_argument('--max-seconds', type=float, default=840.0,
                   help='refuse to start when the estimated shot time of all parts is above this')


def plan_lengths(args, gates_per_cliff, lim, Lg, gap):
    """(lengths, why the ladder stops): 1, 2, 4, ... up to --max-len while a sequence fits one block
    (its last pulse below 2^DTW G cycles, 10 % margin for the random words)."""
    if args.lengths:
        return sorted(set(args.lengths)), 'given (--lengths)'
    out, m, why = [], 1, '--max-len %d' % args.max_len
    while m <= args.max_len:
        if (m + 1) * gates_per_cliff * 1.1 * (Lg + gap) > lim['dt']:
            why = 'schedule entry time: a pulse of the sequence must start below 2^DTW = %d G cycles of its block' \
                  % (lim['dt'] + 1)
            break
        out.append(m)
        m *= 2
    return out, why


def pack(seqs, lim, rows_cap, n_refs=2):
    """Sequences into table loads (runs): schedule entries below 2^SAW (minus the reference pulse), rows
    within rows_cap with the references, blocks below 2^BAW. Returns a list of lists of indices."""
    budget = lim['sched'] - 1
    batches, cur, used = [], [], 0
    for k, (m, gates) in enumerate(seqs):
        n = len(gates)
        if n > budget:
            raise Q.Abort('a sequence of %d pulses does not fit the schedule table (%d)' % (n, budget))
        if cur and (used + n > budget or len(cur) + n_refs >= rows_cap or len(cur) + 2 >= lim['blocks']):
            batches.append(cur)
            cur, used = [], 0
        cur.append(k)
        used += n
    if cur:
        batches.append(cur)
    return batches


def run_batch(board, args, res, st, words, part, name, seqs, idx, lim):
    """One table load: the reference rows and the sequences idx. Returns (m per sequence, P(ground), sigma_P,
    tables used)."""
    from qick.qick2.rows import Row, RowSweep, len_g
    rs = RowSweep(board.q2, st.t_drv['index'], st.t_read['index'], st.ro['index'])
    pi_b = QQ.add_pi_block(rs, st)
    e, _ = st.ref_pulse()
    a_env = rs.envs['ref_gauss'][0]
    n = len(e)
    Lg = len_g(n)
    gap = int(round(args.pulse_gap_ns * st.g))
    half = args.half_amp if args.half_amp is not None else st.pi_amp / 2
    gw = {90: board.gain_word(half), 180: board.gain_word(st.pi_amp)}
    tb = rs.dtb
    entries = {}

    def gain(ang):                                # the recovery rotation: theta / pi x --pi-amp
        return gw[ang] if ang in gw else board.gain_word(st.pi_amp * ang / 180.0)

    def entry(gname, prev_phase):
        ph, ang = GATES[gname] if isinstance(gname, str) else gname[1:]
        if part == 'rbframe':                     # an X pulse whose frame increment (before) sets the axis
            inc = (ph - prev_phase) % 360
            k = (ang, QQ.turns(inc))
            if k not in entries:
                entries[k] = tb.pulse(freq=st.fw_q, phase=0, gain=gain(ang), env=a_env, dur=n, frame=0,
                                      inc=QQ.turns(inc), when='before')
            return entries[k], ph
        k = gname if isinstance(gname, str) else (QQ.turns(ph), gain(ang))
        if k not in entries:
            entries[k] = tb.pulse(freq=st.fw_q, phase=QQ.turns(ph), gain=gain(ang), env=a_env, dur=n)
        return entries[k], ph

    rows = QQ.ref_rows(rs, st, dict(pi=pi_b), Row)
    for k in idx:
        m, gates = seqs[k]
        ents, t, prev = [], 0, 0
        for g in gates:
            i, prev = entry(g, prev)
            ents.append((i, t))
            t += Lg + gap
        if not ents:                                  # only identities: no pulse
            rows.append(Row(None, QQ.len_d(rs, pi_b, st), label='seq', m=m))
            continue
        if ents[-1][1] > lim['dt']:
            raise Q.Abort('%s: m %d: a pulse at %d G within its block (>= 2^DTW)' % (name, m, ents[-1][1]))
        b = tb.block(ents, length=t - gap if gap else t)
        rs.blocks['%s_%d' % (name, k)] = (b, None, tb.blocks[b].len)
        rows.append(Row(b, QQ.len_d(rs, b, st), label='seq', m=m))
    used = dict(pulses=len(tb.pulses), sched=len(tb.sched), blocks=len(tb.blocks))
    for kk in used:
        if used[kk] > lim[kk]:
            raise Q.Abort('%s: %d %s entries, the player holds %d' % (name, used[kk], kk, lim[kk]))
    from qick.qick2.player_emu import static_check
    probs = static_check(tb, None)
    res.check('%s: static overlap check of the tables (back-to-back pulses accepted)' % name, not probs,
              probs[:3], 'none')
    rs.load(st.f_r_gen, st.nr)
    out = QQ.run_rows(board, args, res, st, rs, rows, words, name)
    if out['P'] is None:
        raise Q.Abort('%s: no reference rows' % name)
    sel = [i for i, r in enumerate(rows) if r.label == 'seq']
    QQ.store_run(res, name.replace(' ', '_'), [0, 0] + [rows[i].info['m'] for i in sel], out)
    return (np.array([rows[i].info['m'] for i in sel], float), 1.0 - np.asarray(out['P'])[sel],
            out['sigma_P'], used, (Lg + gap) / st.g)


def run_part(board, args, res, st, words, part, table, index, lim):
    from qick.qick2.rows import len_g
    inter = 'X180' if part == 'irb' else None
    per_cliff = float(np.mean([len(w) for _, w in table])) + (1 if inter else 0)
    Lg = len_g(len(st.ref_pulse()[0]))
    gap = int(round(args.pulse_gap_ns * st.g))
    lengths, why = plan_lengths(args, per_cliff, lim, Lg, gap)
    if not lengths:
        raise Q.Abort('%s: no length fits (%s)' % (part, why))
    rng = np.random.default_rng(args.seed + PARTS.index(part))
    seqs = []
    for m in lengths:
        for _ in range(args.seqs):
            gates = sequence(rng, m, table, index, inter, args.recovery)
            pg = ideal_ground(gates)
            if abs(pg - 1) > 1e-9:
                raise Q.Abort('%s: the recovery (%s) is wrong (ideal P(ground) %.6f)' % (part, args.recovery, pg))
            seqs.append((m, gates))
    batches = pack(seqs, lim, ROWS_CAP)
    npulses = sum(len(g) for _, g in seqs)
    longest = max(len(g) for _, g in seqs)
    res.measure('%s: lengths (Cliffords per sequence), the longest limited by' % part, [lengths, why])
    res.measure('%s: sequences, pulses, longest sequence (pulses), table loads' % part,
                [len(seqs), npulses, longest, len(batches)])
    print('  %s: lengths %s (the ladder stops at: %s); %d sequences, %d pulses, longest %d pulses (%.1f us), '
          '%d table load(s)' % (part, lengths, why, len(seqs), npulses, longest, longest * (Lg + gap) / st.g / 1000,
                                 len(batches)))
    M, PG, sig, gate_ns = [], [], [], None
    for bi, idx in enumerate(batches):
        name = part if len(batches) == 1 else '%s load %d' % (part, bi + 1)
        m_, pg, sP, used, gate_ns = run_batch(board, args, res, st, words, part, name, seqs, idx, lim)
        res.measure('%s: player tables used / available (pulse entries, schedule entries, blocks)' % name,
                    {k: [used[k], lim[k]] for k in used})
        M.append(m_)
        PG.append(pg)
        if sP:
            sig.append(sP)
    m_, pg = np.concatenate(M), np.concatenate(PG)
    sP = float(np.sqrt(np.mean(np.square(sig)))) if sig else None
    res.store('%s_m' % part, m_)
    res.store('%s_Pground' % part, pg)
    return finish_fit(res, part, m_, pg, sP, per_cliff, gate_ns)


def finish_fit(res, part, m_, pg, sP, per_cliff, gate_ns):
    res.measure('%s: gate spacing (pulse start to pulse start)' % part, round(gate_ns, 3), 'ns')
    fit = F.rb_decay(m_, pg, sP, kind=part)
    res.measure('%s: fit' % part, F.jsonable(fit))
    print('  FIT ' + fit['summary'])
    res.check('%s: significant RB decay' % part, fit['significant'], fit['summary'], 'significant')
    if fit['ok']:
        p, ep = fit['params']['p']
        r, er = fit['params']['r_clifford']
        res.measure('%s: p, error per Clifford, error per native gate (%.3f gates per Clifford)' % (part, per_cliff),
                    [round(p, 6), round(r, 6), round(r / per_cliff, 6)])
        print('  %s: error per Clifford %.2e, per native gate %.2e (gate %.1f ns)' % (part, r, r / per_cliff, gate_ns))
    res.measure('%s: P(ground) at the shortest length (mean of its sequences)' % part,
                round(float(np.mean(pg[m_ == m_.min()])), 4))
    res.within('%s: P(ground) at the shortest length near 1 (no state-preparation or first-pulse error)' % part,
               float(np.mean(pg[m_ == m_.min()])), 1.0, 0.1)

    def draw(ax):
        ax.semilogx(m_, pg, 'o', ms=3, label='sequences')
        for mm in sorted(set(m_)):
            ax.plot([mm], [np.mean(pg[m_ == mm])], 'k_', ms=12)
        if fit.get('_model') is not None:
            xx = np.geomspace(max(1, m_.min()), m_.max(), 100)
            ax.semilogx(xx, fit['_model'](xx), '-')
        ax.set_xlabel('Cliffords m')
        ax.set_ylabel('P(ground)')
        ax.set_ylim(-0.05, 1.1)
        ax.set_title(fit['summary'], fontsize=8)
    res.plot(draw)
    fit['_data'] = (np.asarray(m_), np.asarray(pg), sP)          # sP: one sigma for every point
    return fit


# ---------------------------------------------------------------------------------------------- mode B: s3_rbseq
def xs32(x):
    x ^= (x << 13) & 0xFFFFFFFF
    x ^= x >> 17
    x ^= (x << 5) & 0xFFFFFFFF
    return x


def mul_tables(table, index):
    """MUL[a][b] = index of U_a U_b (b first), INV[a] = index of U_a^dagger."""
    n = len(table)
    MUL = [[index[_key(table[a][0] @ table[b][0])] for b in range(n)] for a in range(n)]
    INV = [index[_key(table[a][0].conj().T)] for a in range(n)]
    return MUL, INV


def seq_cliffords(m, seed, MUL, INV, iclif=None, recovery=True):
    """The Clifford indices s3_rbseq.c plays for a row (m, seed): its xorshift32 draws, the interleaved
    Clifford after each, then the recovery."""
    x, v, out = seed, 0, []
    for _ in range(m):
        x = xs32(x)
        c = (x * 24) >> 32
        v = MUL[c][v]
        out.append(c)
        if iclif is not None:
            v = MUL[iclif][v]
            out.append(iclif)
    if not recovery:                      # the rotation recovery: the draws and the product's index
        return out, v
    out.append(INV[v])
    return out


def pack_bytes(vals):
    vals = list(vals) + [0] * (-len(vals) % 4)
    return [vals[i] | (vals[i + 1] << 8) | (vals[i + 2] << 16) | (vals[i + 3] << 24) for i in range(0, len(vals), 4)]


def make_clifsweep():
    from qick.qick2.rows import RowSweep, s32, ALIGN_BITS, len_g

    class ClifSweep(RowSweep):
        """Host side of s3_rbseq.c: 24 Clifford blocks on the drive tone, sequences drawn by the conductor."""

        PROGRAM = 's3_rbseq'

        def cliffords(self, table, index, gates_entry, Lg, gap, iclif=None):
            self.table, self.iclif = table, iclif
            self.MUL, self.INV = mul_tables(table, index)
            self.clen, self.cblk = [], []
            for c, (_, w) in enumerate(table):
                if not w:
                    self.clen.append(0)
                    self.cblk.append(0)
                    continue
                ents = [(gates_entry(g), i * (Lg + gap)) for i, g in enumerate(w)]
                L = len(w) * (Lg + gap)
                b = self.dtb.block(ents, length=L)
                self.blocks['C%d' % c] = (b, None, L)
                self.clen.append(L)
                self.cblk.append(b)

        def recovery(self, rblk, rlen, pigain):
            """The rotation recovery (s3_rbseq RMODE 1): block rblk (rlen G) is one pulse with gain from slot 0
            and phase from slot 1; the conductor writes both (slot_at) from the product's quaternion."""
            self.rmode, self.rblk, self.rlen, self.pigain = 1, rblk, rlen, pigain
            self.quat = [q14(quat(U)) for U, _ in self.table]
            self.rwords = [recovery_words(q, pigain) for q in self.quat]

        def row_starts_all(self, m, seed):
            """Every drive tone's (cliffords, starts, length) for a row (tone 0 first)."""
            return [self.row_starts(m, tone_seed(seed, t)) for t in range(1 + len(getattr(self, 'extra', [])))]

        def row_starts(self, m, seed):
            if getattr(self, 'rmode', 0):
                cl, v = seq_cliffords(m, seed, self.MUL, self.INV, self.iclif, recovery=False)
            else:
                cl, v = seq_cliffords(m, seed, self.MUL, self.INV, self.iclif), None
            st, t = [], 0
            for c in cl:
                if self.clen[c]:
                    st.append((self.cblk[c], t))
                    t += self.clen[c]
            if v is not None:
                g, ph = self.rwords[v]
                st.append((self.rblk, t, {0: g, 1: ph}))
                t += self.rlen
            return cl, st, t

        def configure(self, rows, nsamp, pinc, shots=1, reps=1, relax=4096, woff=None, rgain=0, lead=20000,
                      nbins=None, presum=1, shift=None, phase=0, align=ALIGN_BITS, gap_ro=0, pi_block=0, sq=8):
            """As RowSweep.configure, with RELAX (G cycles from a shot's readout start to the next shot's start,
            rounded up to 2^align) in place of a fixed period."""
            if len(rows) > SEQ_ROWS:
                raise ValueError('%d rows: s3_rbseq takes at most %d' % (len(rows), SEQ_ROWS))
            for r in rows:
                if r.label == 'seq':
                    allt = self.row_starts_all(r.info['m'], r.info['seed'])
                    cl, starts, tot = allt[0]
                    tot = max(a[2] for a in allt)
                    r.info.update(cliffords=cl, starts=starts, length=tot, starts_t=[a[1] for a in allt])
                    r.D = tot + gap_ro
            span = max(((r.D + 1) & ~1) for r in rows) + 2 * relax
            span = ((span + (1 << align) - 1) >> align) << align
            super().configure(rows, nsamp, pinc, shots=shots, reps=reps, period=span, woff=woff, rgain=rgain,
                              lead=lead, nbins=nbins, presum=presum, shift=shift, phase=phase, align=align)
            if relax < max(self.p[4] + nsamp // 4, len_g(self.ro_len)) + 64:
                raise ValueError('relax %d G: shorter than the readout and its window' % relax)
            self.gap_ro, self.pi_block, self.sq, self.relax = gap_ro, pi_block, sq, relax
            never = (1 << 47) - 1
            for ro_i, av in getattr(self, 'extra_ros', []):        # every other readout: an averaged window
                self.q2.ro_template(ro_i, 1, pinc, phase, nsamp, thr=never, trace=True)
                self.q2.avg_configure(av['name'], self.nbins, len(rows), presum=self.presum, shift=self.shift,
                                      clear=True)
                self.q2.ro_skip_averaged_results(ro_i, True)
            self.p = self.params(rows, shots, reps, relax, self.p[4], lead, rgain, align)
            return self.p

        def add_tone(self, other):
            """Another drive tone (a ClifSweep built the same way on that tone, its own frequency): same block
            layout, loaded and started with the first."""
            if [(b.start, b.n, b.len) for b in other.dtb.blocks] != [(b.start, b.n, b.len) for b in self.dtb.blocks]:
                raise ValueError('tone %d: block layout differs from the first tone' % other.tdrv)
            self.extra = getattr(self, 'extra', []) + [other]

        def add_readouts(self):
            """An averaged window on every other readout with an averager (s3_rbseq NRO)."""
            self.extra_ros = []
            for av in self.desc.get('averagers', []):
                if av['readout'] != self.ro and av['readout'] not in [r for r, _ in self.extra_ros]:
                    self.extra_ros.append((av['readout'], av))
            self.extra_ros = self.extra_ros[:MAXRO - 1]

        def load(self, readout_freq_word, ro_len, ro_env=None):
            super().load(readout_freq_word, ro_len, ro_env)
            for o in getattr(self, 'extra', []):
                e = o.env_samples()
                self.q2.load_envelope(o.tdrv, np.round(e.real).astype(np.int64), np.round(e.imag).astype(np.int64))
                self.q2.load_tables(o.tdrv, o.dtb)

        def read_extra(self):
            """Per-row counts of every other readout's averager."""
            out = []
            for ro_i, av in getattr(self, 'extra_ros', []):
                cnt, _, _ = self.q2.avg_rows(av['name'])
                self.q2.ro_skip_averaged_results(ro_i, False)
                out.append((self.desc['readouts'][ro_i]['name'], cnt))
            return out

        def _emu(self):
            em = super()._emu()
            for o in getattr(self, 'extra', []):
                em.tables(o.tdrv, (o.cfg, o.dtb))
            if getattr(self, 'tpl', None):
                for ro_i, av in getattr(self, 'extra_ros', []):
                    nm = self.desc['readouts'][ro_i]['name']
                    em.template(nm, 1, self.pinc, self.phase, self.nsamp - 1, thr=(1 << 47) - 1, trace=1)
                    em.averager(nm, self.nbins, len(self.rows), self.presum, self.shift)
            return em

        def params(self, rows, shots, reps, relax, woff, lead, rgain, align):
            p = [len(rows), shots, reps, relax, woff, lead, self.tdrv, self.tro, self.target, rgain, self.rtb[1],
                 align, self.gap_ro, self.pi_block, -1 if self.iclif is None else self.iclif, self.sq]
            p += self.clen + self.cblk
            p += pack_bytes([self.MUL[a][b] for a in range(24) for b in range(24)])
            p += pack_bytes(self.INV)
            p += [0] * (216 - len(p))
            for r in rows:
                if r.label == 'seq':
                    p += [r.info['m'], r.info['seed'], 0, 0]
                else:
                    p += [-2 if r.block is not None else -1, 1, r.D, 0]
            p += [0] * (QUAT0 - len(p))
            for q in getattr(self, 'quat', None) or [[0] * 4] * 24:
                p += [(q[0] & 0xFFFF) | ((q[1] & 0xFFFF) << 16), (q[2] & 0xFFFF) | ((q[3] & 0xFFFF) << 16)]
            p += [getattr(self, 'rmode', 0), getattr(self, 'rblk', 0), getattr(self, 'rlen', 0),
                  getattr(self, 'pigain', 0)]
            tones = [self.tdrv] + [o.tdrv for o in getattr(self, 'extra', [])]
            ros = [self.target] + [self.desc['readouts'][r_].get('target', len(self.desc['tones']) + r_)
                                   for r_, _ in getattr(self, 'extra_ros', [])]
            if len(tones) > MAXT:
                raise ValueError('%d drive tones: s3_rbseq takes at most %d' % (len(tones), MAXT))
            p[NT0], p[NT0 + 1] = len(tones), len(ros)
            p += tones + [0] * (MAXT - len(tones)) + ros + [0] * (MAXRO - len(ros))
            if 4 * len(p) > 2048 - 256:
                raise ValueError('parameter block of %d words: too long' % len(p))
            return [s32(x) for x in p]

        def plan(self, T0=0):
            """Every shot as s3_rbseq.c schedules it: dicts k, rep, row, shot, t_drive, t_readout, t_window,
            template (times from the first shot's start T0)."""
            nrows, shots, reps, relax, woff, al = self.p[0], self.p[1], self.p[2], self.p[3], self.p[4], self.p[11]
            am = (1 << al) - 1
            out, k, T = [], 0, T0
            for rep in range(reps):
                for p, r in enumerate(self.rows[:nrows]):
                    for s_ in range(shots):
                        Tr = T + ((r.D + 1) & ~1)
                        out.append(dict(k=k, rep=rep, row=p, shot=s_, t_drive=T, block=r.block, t_readout=Tr,
                                        t_window=Tr + woff, template=r.template))
                        T = (Tr + relax + am) & ~am
                        k += 1
            return out

        def run_seconds(self):
            pl = self.plan(0)
            return (pl[-1]['t_window'] + self.nsamp // 4) / (self.desc['clocks']['G_MHz'] * 1e6)

        def run(self, words, timeout=None):
            return super().run(words, timeout=timeout if timeout is not None else 5 + 2 * self.run_seconds())

        def emulate_rows(self, words, idx, max_instr=50_000_000):
            """The emulator on rows idx only (one repetition, a short relaxation): its Result."""
            saved = (self.p, self.rows)
            rows = [self.rows[i] for i in idx]
            try:
                self.rows = rows
                relax = max(self.p[4] + self.nsamp // 4, len_g(self.ro_len)) + 400
                self.p = self.params(rows, 1, 1, relax, self.p[4], self.p[5], self.p[9], self.p[11])
                em = self._emu()
                name = self.desc['readouts'][self.ro]['name']
                for t, w in self.tpl.items():
                    em.template(name, t, w, self.phase, self.nsamp - 1, thr=(1 << 47) - 1, trace=1)
                em.averager(name, self.nbins, len(rows), self.presum, self.shift)
                em.measure_with(lambda w: (0, 0, 0))
                end = 100000 + self.plan(0)[-1]['t_window'] + self.nsamp // 4 + 4000
                return em.run_aligned(words, 0, 100000, params=self.p, until=end, max_instr=max_instr)
            finally:
                self.p, self.rows = saved

    return ClifSweep


def seq_sweep(board, args, st, table, index, part, gap):
    """A ClifSweep with the 24 Clifford blocks at gate spacing Lg + gap (G cycles) on every drive tone of
    --drive-tones (the same layout, each at its frequency) and an averaged window on every readout with an
    averager; (rs, pi block, iclif, Lg)."""
    from qick.qick2.rows import len_g
    ClifSweep = make_clifsweep()
    iclif = index[_key(rot(*GATES['X180']))] if part.startswith('irb') else None

    def build(tone, fw):
        rs = ClifSweep(board.q2, tone['index'], st.t_read['index'], st.ro['index'])
        pi_b = QQ.add_pi_block(rs, st)
        e, _ = st.ref_pulse()
        a_env = rs.envs['ref_gauss'][0]
        n = len(e)
        Lg = len_g(n)
        half = args.half_amp if args.half_amp is not None else st.pi_amp / 2
        gw = {90: board.gain_word(half), 180: board.gain_word(st.pi_amp)}
        ent = {}

        def gates_entry(g):
            if g not in ent:
                ph, ang = GATES[g]
                ent[g] = rs.dtb.pulse(freq=fw, phase=QQ.turns(ph), gain=gw[ang], env=a_env, dur=n)
            return ent[g]
        rs.cliffords(table, index, gates_entry, Lg, gap, iclif)
        if args.recovery == 'rotation':
            from qick.qick2.player_emu import Slot
            rp = rs.dtb.pulse(freq=fw, phase=Slot(1), gain=Slot(0), env=a_env, dur=n)
            rb = rs.dtb.block([(rp, 0)], length=Lg + gap)
            rs.blocks['recovery'] = (rb, None, Lg + gap)
            rs.recovery(rb, Lg + gap, gw[180])
        return rs, pi_b, Lg

    tones = drive_tones(board, args, st)
    rs, pi_b, Lg = build(*tones[0])
    for tn, fw in tones[1:]:
        rs.add_tone(build(tn, fw)[0])
    if not args.one_readout:
        rs.add_readouts()
    return rs, pi_b, iclif, Lg


def drive_tones(board, args, st):
    """[(tone description, frequency word)] of --drive-tones, the test's drive tone first."""
    if getattr(st, 'drive_list', None) is not None:
        return st.drive_list
    names = [x for x in (args.drive_tones or '').split(',') if x] or [st.t_drv['name']]
    by = {t['name']: t for t in board.desc['tones']}
    for nm in names:
        if nm not in by:
            raise Q.Abort('--drive-tones: no tone %r (tones: %s)' % (nm, ', '.join(sorted(by))))
    if names[0] != st.t_drv['name']:
        names = [st.t_drv['name']] + [x for x in names if x != st.t_drv['name']]
    fq = args.freq_qs or [args.freq_q]
    fq = list(fq) + [fq[-1]] * (len(names) - len(fq))
    board.will_drive([by[nm] for nm in names])
    st.drive_list = [(by[nm], board.q2.freq_word(f_)) for nm, f_ in zip(names, fq)]
    if len(names) > MAXT:
        raise Q.Abort('--drive-tones: %d tones, s3_rbseq streams at most %d' % (len(names), MAXT))
    return st.drive_list


def seq_rows(rs, st, pi_b, lengths, nseq, rng, Row):
    rows = QQ.ref_rows(rs, st, dict(pi=pi_b), Row)
    for m in lengths:
        for _ in range(nseq):
            rows.append(Row(None, 0, label='seq', m=int(m), seed=int(rng.integers(1, 1 << 32))))
    return rows


def configure_seq(rs, args, st, rows, pi_b, reps, part):
    sq = st.t_drv['player'].get('start_queue', 8)
    try:
        return rs.configure(rows, st.nsamp, st.pinc, shots=1, reps=reps, relax=st.period(), woff=st.woff,
                            rgain=st.rgain, nbins=st.nbins, presum=args.presum, shift=args.shift, gap_ro=st.gap,
                            pi_block=pi_b, sq=sq)
    except ValueError as e_:
        raise Q.Abort('%s: %s' % (part, e_))


EMU_PER_START = 200        # emulator instructions per drive start (fake runs: 128..161, waits included)
EMU_FIXED = 5_000          # set-up, the readout


def emu_cap(board, rs, row_index):
    """The emulator's instruction cap for one row: on the fake 50M; on a board about 10x what a fake run
    needs (the emulator runs on the ARM there: 2M instructions took 29 min)."""
    if board is None or board.fake:
        return 50_000_000
    r = rs.rows[row_index]
    n = sum(len(x) for x in r.info.get('starts_t', [r.info.get('starts', [])]))
    return 10 * (EMU_FIXED + EMU_PER_START * n)


def emu_pace(rs, words, row_index, st, board=None):
    """Emulator on one sequence row: (drive player flags, median push spacing of the drive starts (G), median
    start spacing (G), seconds)."""
    import time as _t
    t0 = _t.time()
    cap = emu_cap(board, rs, row_index)
    pr = rs.emulate_rows(words, [row_index], max_instr=cap)
    r_ = rs.rows[row_index]
    nst = sum(len(x) for x in r_.info.get('starts_t', [r_.info.get('starts', [])]))
    print('    emulator: %d instructions (cap %d), %.1f s, %d drive starts (%.0f instructions per start)'
          % (pr.ninstr, cap, _t.time() - t0, nst, pr.ninstr / max(1, nst)), flush=True)
    pts = [(t, (w >> 32) & ((1 << 48) - 1)) for t, tg, w in pr.pushes if tg == rs.tdrv]
    dp = np.diff([t for t, _ in pts]) if len(pts) > 2 else np.array([np.nan])
    ds = np.diff([T for _, T in pts]) if len(pts) > 2 else np.array([np.nan])
    lead = [T - t for t, T in pts]
    tones = [rs.tdrv] + [o.tdrv for o in getattr(rs, 'extra', [])]
    names = {t['index']: t['name'] for t in rs.desc['tones']}
    slots_t = {tn: [((w >> 152) & 0xFFF, w & 0xFFFFFFFF) for t, tg, w in pr.pushes
                    if tg == tn and ((w >> 164) & 7) == 4] for tn in tones}          # slot_at: (slot, value)
    blocks_t = {tn: [(w >> 152) & 0xFFF for t, tg, w in pr.pushes if tg == tn and ((w >> 164) & 7) == 2]
                for tn in tones}
    flags = {}
    for tn in tones:                                   # any flag on any drive tone
        for k, v in pr.flags.get(names[tn], {}).items():
            flags[k] = bool(flags.get(k)) or bool(v)
    allp = sorted(t for t, tg, w in pr.pushes if tg in tones and ((w >> 164) & 7) == 2)
    return dict(flags=flags, push_G=float(np.median(dp)), start_G=float(np.median(ds)),
                n=len(pts), lead_min=int(min(lead)) if lead else None, secs=round(_t.time() - t0, 1),
                ninstr=pr.ninstr, slots=slots_t[rs.tdrv], blocks=blocks_t[rs.tdrv], slots_t=slots_t,
                blocks_t=blocks_t, push_all_G=float(np.median(np.diff(allp))) if len(allp) > 2 else float('nan'),
                tones=tones)


def pace_part(board, args, res, st, words, table, index):
    """How fast the conductor streams Clifford starts: the emulator's push cost, and on a board the smallest
    gate gap at which a long sequence plays with no late start (bisection on the gap)."""
    from qick.qick2.rows import Row
    rng = np.random.default_rng(args.seed + 99)
    G = st.g
    m = args.pace_cliffords
    out = {}

    def run_gap(gap, emulate):
        rs, pi_b, _, Lg = seq_sweep(board, args, st, table, index, 'pace', gap)
        short = [] if board.fake else [args.board_emulate_starts]     # the ARM emulates a short row only
        rows = seq_rows(rs, st, pi_b, [m] + short, 1, np.random.default_rng(args.seed + 99), Row)
        rs.load(st.f_r_gen, st.nr)
        configure_seq(rs, args, st, rows, pi_b, args.pace_reps, 'pace')
        r = rows[2]
        info = dict(gap=gap, starts=len(r.info['starts']), start_G=r.info['length'] / max(1, len(r.info['starts'])))
        if emulate:
            info['emu'] = emu_pace(rs, words, 3 if short else 2, st, board)
        if not board.fake:
            board.q2.clear_flags()
            sw = [rs] + list(getattr(rs, 'extra', []))
            for o in sw:
                board.q2.load_tables(o.tdrv, o.dtb)                 # clears the players' sticky flags
            rs.run(words)
            snaps = [board.q2.player(o.tdrv).snapshot() for o in sw]
            snap = snaps[0]
            info['late'] = any(bool(x.get('late')) for x in snaps)
            info['flags'] = sorted({k for x in snaps for k in ('late', 'overlap', 'stale', 'underrun', 'cmd_lost',
                                                               'slot_late', 'wave_lost') if x.get(k)})
            info['pulses'], info['cmds'] = snap.get('pulses'), snap.get('cmds')
            rs.read()
            rs.read_extra()
        return info, Lg

    g0 = int(round(args.pulse_gap_ns * G))
    i0, Lg = run_gap(g0, True)
    e0 = i0['emu']
    push_ns, start_ns = e0['push_G'] / G, i0['start_G'] / G
    keeps = not any(e0['flags'].values())
    res.measure('pace: emulator, %d Cliffords back to back (gap %d G): median conductor push spacing, mean start '
                'spacing (ns), instructions, seconds' % (m, g0), [round(push_ns, 1), round(start_ns, 1), e0['ninstr'],
                                                                 e0['secs']])
    rate = 1000.0 / push_ns if push_ns > 0 else float('nan')
    need = 1000.0 / start_ns
    nt = len(e0.get('tones', [0]))
    msg = ('emulator%s: the conductor pushes a Clifford start every %.1f ns per tone (%.2f per us); back-to-back '
           'Cliffords at gap %.1f ns need one every %.1f ns (%.2f per us): %s' % (
               ' (%d drive tones)' % nt if nt > 1 else '', push_ns, rate, g0 / G, start_ns, need,
               'it keeps up' if keeps else 'it does NOT keep up (late starts), short by a factor %.2f' % (push_ns / start_ns)))
    print('  pace: ' + msg)
    res.measure('pace: emulator verdict', msg)
    res.check('pace: emulator: the conductor keeps up with back-to-back Clifford starts at the requested gap '
              '(firmware finding when not)', keeps, e0['flags'], 'no drive player flag', required=False)
    out['emu'] = dict(push_ns=push_ns, start_ns=start_ns, keeps=keeps)
    emu_gap = g0
    if not keeps and board.fake:               # the emulator's smallest gap without a late start (a board
                                               # bisects on the board itself: the ARM emulator is slow)
        lo, hi = g0, g0 + max(2, int(np.ceil((push_ns - start_ns) * G / 1.83)) + 2)
        while any(run_gap(hi, True)[0]['emu']['flags'].values()):
            lo, hi = hi, 2 * hi
            if hi > 4096:
                break
        while hi - lo > max(1, args.pace_step_g):
            mid = (lo + hi) // 2
            if any(run_gap(mid, True)[0]['emu']['flags'].values()):
                lo = mid
            else:
                hi = mid
        emu_gap = hi
        ie, _ = run_gap(hi, False)
        res.measure('pace: emulator: smallest gate gap without a late start (G, ns), start spacing there (ns)',
                    [hi, round(hi / G, 2), round(ie['start_G'] / G, 1)])
        print('  pace: emulator: the smallest gate gap without a late start is %d G (%.1f ns): one Clifford start '
              'every %.1f ns' % (hi, hi / G, ie['start_G'] / G))
    out['emu_gap'] = emu_gap
    if board.fake:
        res.note('pace: the fake window has no player flags: the board scan is skipped in a dry run (the emulator\'s '
                 'gap stands in for it)')
        out['min_gap'] = emu_gap
        return out
    # board: the requested gap, then bisection on the gap for the smallest without a late start
    res.measure('pace: board at gap %d G: drive player flags, pulses, commands' % g0, [i0['flags'], i0['pulses'],
                                                                                     i0['cmds']])
    if not i0['late'] and not i0['flags']:
        lo_ok = g0
        print('  pace: board: no late start at gap %d G (%.1f ns between pulses)' % (g0, (Lg + g0) / G))
    else:
        lo, hi = g0, max(g0 + 2, int(2 * push_ns * G / max(1.0, np.mean([len(w) for _, w in table]))))
        while True:
            ih, _ = run_gap(hi, False)
            if not ih['late'] and not ih['flags']:
                break
            lo, hi = hi, 2 * hi
            if hi > 4096:
                raise Q.Abort('pace: late starts even with %d G between gates' % hi)
        while hi - lo > max(1, args.pace_step_g):
            mid = (lo + hi) // 2
            im, _ = run_gap(mid, False)
            if im['late'] or im['flags']:
                lo = mid
            else:
                hi = mid
        lo_ok = hi
        ib, _ = run_gap(hi, False)
        start_ok = ib['start_G'] / G
        msg = ('board: late starts at gap %d G; the smallest gap without one is %d G (+-%d): the conductor sustains a '
               'Clifford start every %.1f ns (%.2f per us), the gates back to back need one every %.1f ns (%.2f per us)'
               % (g0, hi, args.pace_step_g, start_ok, 1000 / start_ok, start_ns, need))
        print('  pace: ' + msg)
        res.measure('pace: board verdict', msg)
    res.check('pace: board: back-to-back Clifford starts at the requested gap play with no late, underrun or lost '
              'command (firmware finding when not)', not i0['late'] and not i0['flags'], i0['flags'], 'none',
              required=False)
    out['min_gap'] = lo_ok
    return out


def run_seq_part(board, args, res, st, words_seq, part, table, index, lim, gap=None, name=None):
    """Mode B: Clifford blocks started back to back by the conductor (s3_rbseq.c), any length."""
    from qick.qick2.rows import Row
    name = name or part
    if words_seq is None:
        raise Q.Abort('%s: s3_rbseq.hex is not in this image directory (deliver it with q2.py deliver --add-programs)'
                      % name)
    gap = int(round(args.pulse_gap_ns * st.g)) if gap is None else gap
    rs, pi_b, iclif, Lg = seq_sweep(board, args, st, table, index, part, gap)
    per_cliff = float(np.mean([len(w) for _, w in table])) + (1 if iclif is not None else 0)
    lengths = sorted(set(args.seq_lengths))
    nseq = args.seq_seqs
    while len(lengths) * nseq + 2 > SEQ_ROWS:
        lengths = lengths[:-1]
    why = 'given (--seq-lengths)' if lengths == sorted(set(args.seq_lengths)) else \
        'rows: s3_rbseq holds %d rows (%d sequences per length and 2 references)' % (SEQ_ROWS, nseq)
    rng = np.random.default_rng(args.seed + PARTS.index(part))
    rows = seq_rows(rs, st, pi_b, lengths, nseq, rng, Row)
    # the host's copy of the conductor's draws must undo itself
    worst = 1.0
    for r in rows[2:]:
        if args.recovery == 'rotation':
            cl, v = seq_cliffords(r.info['m'], r.info['seed'], rs.MUL, rs.INV, iclif, recovery=False)
        else:
            cl = seq_cliffords(r.info['m'], r.info['seed'], rs.MUL, rs.INV, iclif)
        V = _I
        for c in cl:
            V = table[c][0] @ V
        if args.recovery == 'rotation':          # the conductor's fixed-point pulse on the product
            if _key(V) != _key(table[v][0]):
                raise Q.Abort('%s: Clifford tracking is wrong for m %d' % (name, r.info['m']))
            g, ph = rs.rwords[v]
            V = rot(ph / 2.0 ** 32 * 360, g / rs.pigain * 180) @ V
            worst = min(worst, float(abs(V[0, 0]) ** 2))
            if worst < 1 - 1e-4:
                raise Q.Abort('%s: the fixed-point recovery rotation leaves P(ground) %.6f for m %d'
                              % (name, worst, r.info['m']))
        elif _key(V) != _key(_I):
            raise Q.Abort('%s: the recovery Clifford is wrong for m %d' % (name, r.info['m']))
    res.check('%s: host model of the conductor\'s xorshift32 draws, Clifford tracking and recovery (%s): every '
              'sequence returns to the ground state' % (name, args.recovery), True, len(rows) - 2, 'all')
    if args.recovery == 'rotation':
        res.measure('%s: recovery rotation in fixed point (Q14 quaternion, CORDIC): worst ideal P(ground)' % name,
                    round(worst, 9))
    used = dict(pulses=len(rs.dtb.pulses), sched=len(rs.dtb.sched), blocks=len(rs.dtb.blocks))
    res.measure('%s: lengths (Cliffords), why not longer' % name, [lengths, why])
    res.measure('%s: player tables used / available (pulse entries, schedule entries, blocks): fixed, any length'
                % name, {k: [used[k], lim[k]] for k in used})
    res.measure('%s: Clifford block lengths (G cycles), gate gap (G)' % name, [rs.clen, gap])
    from qick.qick2.player_emu import static_check
    probs = static_check(rs.dtb, None)
    res.check('%s: static overlap check of the Clifford blocks' % name, not probs, probs[:3], 'none')
    rs.load(st.f_r_gen, st.nr)
    configure_seq(rs, args, st, rows, pi_b, args.reps, name)
    longest = max(rows[2:], key=lambda r: r.info['length'])
    ng = sum(len(table[c][1]) for c in longest.info['cliffords'])
    print('  %s: lengths %s Cliffords (%s); longest %d gates, %d start commands, %.2f ms; %.1f ns per start '
          'on average' % (name, lengths, why, ng, len(longest.info['starts']), longest.info['length'] / st.g / 1e6,
                          longest.info['length'] / max(1, len(longest.info['starts'])) / st.g))
    res.measure('%s: longest sequence: gates, start commands, duration (us)' % name,
                [ng, len(longest.info['starts']), round(longest.info['length'] / st.g / 1000, 1)])
    if args.emulate != 'off':                 # the conductor's pace on a medium sequence (steady state)
        lim_st = args.emulate_starts if board.fake else args.board_emulate_starts
        cand = [i for i in range(2, len(rows)) if len(rows[i].info['starts']) <= lim_st]
        il = max(cand, key=lambda i: len(rows[i].info['starts'])) if cand else 2
        em = emu_pace(rs, words_seq, il, st, board)
        res.measure('%s: emulator on a %d-start sequence: push spacing, start spacing (ns), flags, seconds'
                    % (name, em['n']), [round(em['push_G'] / st.g, 1), round(em['start_G'] / st.g, 1), em['flags'],
                                        em['secs']])
        res.check('%s: emulator: the conductor keeps up (no drive player flag)' % name, not any(em['flags'].values()),
                  em['flags'], 'none', required=False)
        for ti, tn in enumerate(em['tones']):
            sts = rows[il].info['starts_t'][ti]
            want_b = [x[0] for x in sts]
            got_b = em['blocks_t'][tn]
            tname = ' (tone %d of %d)' % (ti, len(em['tones'])) if len(em['tones']) > 1 else ''
            res.check('%s: emulator: the conductor starts the blocks of the host\'s copy of its draws%s (%d starts)'
                      % (name, tname, len(want_b)), got_b == want_b,
                      None if got_b == want_b else [got_b[:12], want_b[:12]], 'equal')
            if args.recovery == 'rotation':        # the conductor's fixed-point recovery = the host's copy
                want = [(k, v & 0xFFFFFFFF) for k, v in sorted(sts[-1][2].items())]
                res.check('%s: emulator: the conductor\'s recovery slot writes (gain, phase) equal the host\'s '
                          'fixed-point copy%s' % (name, tname), em['slots_t'][tn] == want, [em['slots_t'][tn], want],
                          'equal')
        if len(em['tones']) > 1:
            res.measure('%s: emulator, %d drive tones: median push spacing over all tones (ns)'
                        % (name, len(em['tones'])), round(em['push_all_G'] / st.g, 1))
    out = run_seq_rows(board, args, res, st, rs, rows, words_seq, name)
    sel = list(range(2, len(rows)))
    m_ = np.array([rows[i].info['m'] for i in sel], float)
    pg = 1.0 - np.asarray(out['P'])[sel]
    QQ.store_run(res, name, [0, 0] + list(m_), out)
    res.store('%s_m' % name, m_)
    res.store('%s_Pground' % name, pg)
    return finish_fit(res, name, m_, pg, out['sigma_P'], per_cliff, (Lg + gap) / st.g)


def run_seq_rows(board, args, res, st, rs, rows, words, name):
    """One s3_rbseq run with run_rows' checks (configure already done)."""
    import time
    q2 = board.q2
    ro, av = st.ro, st.av
    n = rs.nshots()
    print('--- %s: %d rows x %d repetitions, relaxation %.1f us after each readout: about %.0f s of shots'
          % (name, len(rows), args.reps, rs.p[3] / st.g / 1000, rs.run_seconds()), flush=True)
    res.measure('%s: parameter block (first 16 words)' % name, rs.p[:16])
    q2.clear_flags()
    q2.ro_results(ro['index'])
    t0 = time.time()
    cs = rs.run(words)
    secs = time.time() - t0
    if board.fake:
        for sh in rs.plan(0):
            q2.ro_avg_window(ro['index'], sh['template'], 1000, sh['row'])
            for ro_i, _ in getattr(rs, 'extra_ros', []):
                q2.ro_avg_window(ro_i, sh['template'], 1000, sh['row'])
        cs['mark'] = n
        pe = QQ.simulate_rows(board, args, st, rs, rows)
        board.window.plant_rows(av['name'], QQ.fake_readout_point(QQ.fake_qubit(board, args, st), args.freq_r,
                                                                  args.amp_r, pe))
    cnt, mean, _ = rs.read()
    for nm, c_ in rs.read_extra():
        res.check('%s: readout %s also has reps complete windows in every row' % (name, nm),
                  bool((c_ == args.reps).all()), None if (c_ == args.reps).all() else c_.tolist(), args.reps)
    ctr = q2.avg_counters(av['name'])
    ast = q2.avg_status(av['name'])
    fl = q2.flags()
    z = np.array([np.mean(r_) for r_ in mean])
    res.measure('%s: seconds (load, run, wait)' % name, round(secs, 3), 's')
    res.check('%s: conductor DONE' % name, cs['done'] or board.fake, cs['done'], True)
    res.check('%s: shots the conductor reports (last MARK)' % name, cs['mark'] == n, cs['mark'], n)
    res.check('%s: every row has reps complete windows' % name, bool((cnt == args.reps).all()), cnt.tolist(),
              args.reps)
    res.check('%s: averager accepted = rows x reps, nothing late, beyond the rows or off' % name,
              ctr['accepted'] == n and ctr['late'] == 0 and ctr['row'] == 0 and ctr['off'] == 0,
              {k: ctr[k] for k in ('accepted', 'late', 'row', 'off')}, n)
    res.check('%s: averager no saturation, length or abort flag' % name,
              not (ast['sat_in'] or ast['sat_acc'] or ast['length'] or ast['abort']), ast, 'clear')
    if not board.fake:
        for tn in [t for t, _ in drive_tones(board, args, st)] + [st.t_read]:
            snap = q2.player(tn['index']).snapshot()
            bad = [k for k in ('late', 'overlap', 'stale', 'underrun', 'cmd_lost', 'slot_late', 'wave_lost')
                   if snap.get(k)]
            res.check('%s: player %s no late, overlap, underrun or lost-command flag (back-to-back starts)'
                      % (name, tn['name']), not bad, bad, 'none')
            if tn['index'] == st.t_drv['index']:
                res.measure('%s: drive player pulses and commands counted' % name, [snap.get('pulses'),
                                                                                  snap.get('cmds')])
    else:
        res.note('%s: player flags are not modelled by the fake window (checked on a board)' % name)
    res.check('%s: system flags clear' % name, not any(fl.values()), fl, 'all False')
    P, zg, ze = QQ.calibrate(z, [r.label for r in rows])
    sP = None
    if P is not None:
        s_ax = F.trace_noise(mean, float(np.angle(ze - zg)))
        sP = s_ax / abs(ze - zg) if s_ax else None
        res.measure('%s: readout contrast |z_e - z_g|' % name, round(float(abs(ze - zg)), 3), 'LSB')
    else:
        raise Q.Abort('%s: no reference rows' % name)
    return dict(z=z, P=P, sigma_P=sP)



# ---------------------------------------------------------------------------------------------- rate (4 ns gates)
def rate_gate(st, args):
    """The short gate of the rate part: (G cycles, ns). --gate-ns rounded to whole G clocks (at least one)."""
    Lg = max(1, int(round(args.gate_ns * st.g)))
    return Lg, Lg / st.g


def player_rate_emu(cfg, Lg, n):
    """The player model (qick.qick2.player_emu) playing n gates of Lg G back to back from one block: (faults,
    pulses played, G cycles per gate from the first to the last)."""
    from qick.qick2.player_emu import Tables, Player, Inp, Cmd
    tb = Tables(cfg)
    p = tb.pulse(freq=1 << 28, gain=30, env=0, dur=16 * Lg)
    b = tb.block([(p, i * Lg) for i in range(n)], length=n * Lg)
    t0 = cfg.cnotice + 8
    r = Player(tb).run(t0 + n * Lg + 64, {0: Inp(cmds=[Cmd.start_at(b, t0)])})
    ts = [e.t for e in r.pulses]
    per = (ts[-1] - ts[0]) / (len(ts) - 1) if len(ts) > 1 else float('nan')
    return r.faults(), len(ts), per


def rate_sweep(board, args, st, table, Lg, one_gate):
    """A ClifSweep whose gates are all a flat Lg-cycle pulse at --rate-amp (the qubit is not the point):
    one_gate True gives every Clifford block a single gate, so each start is one gate (the old-style
    per-gate feed); False the Clifford words (each start one Clifford)."""
    ClifSweep = make_clifsweep()
    rs = ClifSweep(board.q2, st.t_drv['index'], st.t_read['index'], st.ro['index'])
    pi_b = QQ.add_pi_block(rs, st)
    env = rs.envelope('rate_flat', np.full(16 * Lg, 30000.0))
    gw = board.gain_word(args.rate_amp)
    ent = {}

    def gates_entry(g):
        if g not in ent:
            ent[g] = rs.dtb.pulse(freq=st.fw_q, phase=QQ.turns(GATES[g][0]), gain=gw, env=env, dur=16 * Lg)
        return ent[g]
    tab = [(U, [w[0]] if w else ['X90']) for U, w in table] if one_gate else table
    rs.cliffords(tab, {_key(U): i for i, (U, _) in enumerate(table)}, gates_entry, Lg, 0)
    return rs, pi_b


def board_flags(board, st, rs, words):
    """Run rs on the board; the drive player's flags and counters."""
    board.q2.clear_flags()
    board.q2.load_tables(st.t_drv['index'], rs.dtb)            # clears the player's sticky flags
    rs.run(words)
    snap = board.q2.player(st.t_drv['index']).snapshot()
    rs.read()
    return dict(flags=[k for k in ('late', 'overlap', 'stale', 'underrun', 'cmd_lost', 'slot_late', 'wave_lost')
                       if snap.get(k)], pulses=snap.get('pulses'), cmds=snap.get('cmds'))


def rate_part(board, args, res, st, words_rows, words_seq, table, index):
    """Three gate rates against the --gate-ns requirement (default 4 ns): (1) the player from its own tables,
    (2) the conductor pushing one start per gate (the old architecture's feed), (3) one start per Clifford.
    The drive plays at --rate-amp (near zero): only flags and timing count."""
    from qick.qick2.rows import Row, RowSweep
    Lg, gate_ns = rate_gate(st, args)
    need_ns = args.gate_ns
    res.measure('rate: gate (G cycles, ns; --gate-ns %.2f rounded to whole clocks), amplitude' % args.gate_ns,
                [Lg, round(gate_ns, 3), args.rate_amp])
    print('  rate: gates of %d G (%.2f ns) against the requirement of one gate every %.2f ns' % (Lg, gate_ns, need_ns))
    out = {}
    # (1) the player from its own tables: one block, back to back
    cfg = RowSweep(board.q2, st.t_drv['index'], st.t_read['index'], st.ro['index']).dtb.cfg
    lim = table_limits()
    n = min(args.rate_gates, lim['sched'] - 2, lim['dt'] // Lg)
    for L in sorted({1, Lg}):
        faults, npl, per = player_rate_emu(cfg, L, n)
        res.measure('rate (1): player model, %d gates of %d G from one block: faults, pulses, G per gate'
                    % (n, L), [len(faults), npl, round(per, 3)])
        print('  rate (1): player model: %d gates of %d G back to back: %d pulses, one every %.3f G (%.2f ns), '
              '%d faults' % (n, L, npl, per, per / st.g, len(faults)))
        if L == Lg:
            out['player_ns'] = per / st.g
            res.check('rate (1): player model plays %d-G gates back to back from its tables, no fault' % L,
                      not faults and npl == n and abs(per - L) < 1e-9, [len(faults), npl, per], 'none, all, %d G' % L)
    if not board.fake and words_rows is not None:
        rs = RowSweep(board.q2, st.t_drv['index'], st.t_read['index'], st.ro['index'])
        pi_b = QQ.add_pi_block(rs, st)
        env = rs.envelope('rate_flat', np.full(16 * Lg, 30000.0))
        p = rs.dtb.pulse(freq=st.fw_q, phase=0, gain=board.gain_word(args.rate_amp), env=env, dur=16 * Lg)
        b = rs.dtb.block([(p, i * Lg) for i in range(n)], length=n * Lg)
        rows = QQ.ref_rows(rs, st, dict(pi=pi_b), Row) + [Row(b, QQ.len_d(rs, b, st), label='rate')]
        rs.load(st.f_r_gen, st.nr)
        QQ.run_rows(board, args, res, st, rs, rows, words_rows, 'rate (1)', reps=args.pace_reps)
        snap = board.q2.player(st.t_drv['index']).snapshot()
        bad = [k for k in ('late', 'overlap', 'stale', 'underrun', 'cmd_lost', 'slot_late', 'wave_lost') if snap.get(k)]
        res.check('rate (1): board: %d gates of %d G from the tables play with no player flag' % (n, Lg), not bad,
                  bad, 'none')
    elif board.fake:
        res.note('rate (1): the fake has no player flags: the player model stands in for the board')
    if words_seq is None:
        return out
    # (2) one start per gate, (3) one start per Clifford: the conductor's sustained rate
    rng = np.random.default_rng(args.seed + 77)
    for key, one, label in (('gate', True, '(2) one conductor start per gate'),
                            ('clifford', False, '(3) one conductor start per Clifford')):
        rs, pi_b = rate_sweep(board, args, st, table, Lg, one)
        short = [] if board.fake else [args.board_emulate_starts]     # the ARM emulates a short row only
        rows = seq_rows(rs, st, pi_b, [args.rate_cliffords] + short, 1, rng, Row)
        rs.load(st.f_r_gen, st.nr)
        configure_seq(rs, args, st, rows, pi_b, args.pace_reps, 'rate')
        r = rows[3 if short else 2]
        nst = len(r.info['starts'])
        per_start_need = r.info['length'] / max(1, nst) / st.g             # ns of gates per start
        em = emu_pace(rs, words_seq, 3 if short else 2, st, board)
        push_ns = em['push_G'] / st.g
        gate_rate_ns = push_ns / (r.info['length'] / max(1, nst) / Lg)     # sustained ns per gate
        res.measure('rate %s: emulator, %d starts: ns between pushes, gates per start, sustained ns per gate, '
                    'required ns per gate, short by (factor), flags' % (label, nst),
                    [round(push_ns, 1), round(per_start_need / gate_ns, 3), round(gate_rate_ns, 2), need_ns,
                     round(gate_rate_ns / need_ns, 1), em['flags']])
        msg = ('rate %s: the conductor sustains one start every %.1f ns = one gate every %.2f ns; the requirement '
               'is one gate every %.2f ns: %s' % (label, push_ns, gate_rate_ns, need_ns,
                                                 'met' if gate_rate_ns <= need_ns else
                                                 'NOT met, short by a factor %.1f' % (gate_rate_ns / need_ns)))
        print('  ' + msg)
        out[key + '_ns'] = gate_rate_ns
        if not board.fake:
            bf = board_flags(board, st, rs, words_seq)
            res.measure('rate %s: board: drive player flags, pulses, commands' % label,
                        [bf['flags'], bf['pulses'], bf['cmds']])
            print('  rate %s: board: %s' % (label, bf['flags'] or 'no flag'))
        res.check('REQUIREMENT %.0f ns gates: rate %s (a firmware finding, not a test failure)' % (need_ns, label),
                  gate_rate_ns <= need_ns, round(gate_rate_ns, 2), '<= %.2f ns per gate' % need_ns, required=False)
    return out


def body(board, args, res):
    QQ.need_image(board)
    st = QQ.Setup(board, args, res)
    if args.rate_only:
        args.parts = ['rate']
    seq_parts = [x for x in args.parts if x in ('rbseq', 'irbseq', 'pace', 'rate')]
    words = QQ.program(board, args, res, 's3_rows') if set(args.parts) - set(seq_parts) else None
    words_seq = None
    if seq_parts:
        try:
            words_seq = QQ.program(board, args, res, 's3_rbseq')
        except Q.Abort as e:
            res.note('mode B parts skipped: %s' % e)
            res.check('s3_rbseq.hex available for the mode B parts (%s)' % ', '.join(seq_parts), False, str(e), 'present')
            args.parts = [x for x in args.parts if x not in seq_parts or x == 'rate']
    table, index = clifford_table()
    per = np.mean([len(w) for _, w in table])
    res.measure('Cliffords: native gates per Clifford (mean, max)', [round(float(per), 4),
                                                                   max(len(w) for _, w in table)])
    lim = table_limits()
    res.measure('player table sizes (pulses, schedule entries, blocks, entry time G)', lim)
    nl = len(args.lengths) if args.lengths else int(np.log2(max(1, args.max_len))) + 1
    rows_a = nl * args.seqs + 2 * 3                       # mode A: the sequences and up to 3 loads' references
    G_s = board.desc['clocks']['G_MHz'] * 1e6
    gate_s = (len(st.ref_pulse()[0]) / 16 + args.pulse_gap_ns * st.g) / G_s
    est = 0.0
    for part in args.parts:
        if part in ('rbseq', 'irbseq'):
            k = 2.83 if part == 'irbseq' else 1.83
            nseq = sum(args.seq_seqs * m for m in args.seq_lengths)
            est += args.reps * (nseq * k * gate_s + (len(args.seq_lengths) * args.seq_seqs + 2) * st.period() / G_s)
        elif part == 'rate':
            est += 3 * args.pace_reps * (args.rate_cliffords * 2e-6 + 3 * st.period() / G_s)
        elif part == 'pace':
            est += 10 * args.pace_reps * (args.pace_cliffords * 1.83 * gate_s * 3 + 3 * st.period() / G_s)
        else:
            est += rows_a * args.reps * st.period() / G_s
    print('--- estimated shot time: about %.0f s for %s' % (est, ' '.join(args.parts)), flush=True)
    res.measure('estimated shot time', round(est, 1), 's')
    if est > args.max_seconds:
        raise Q.Abort('estimated %.0f s > --max-seconds %.0f: fewer --reps, --seq-seqs, lengths or parts'
                      % (est, args.max_seconds))
    fits, pace = {}, None
    for part in args.parts:
        if part == 'rate':
            w_rows = words if words is not None else (QQ.program(board, args, res, 's3_rows') if not board.fake
                                                       else None)
            rate_part(board, args, res, st, w_rows, words_seq, table, index)
            continue
        if part == 'pace':
            if words_seq is None:
                continue
            pace = pace_part(board, args, res, st, words_seq, table, index)
        elif part in ('rbseq', 'irbseq'):
            fits[part] = run_seq_part(board, args, res, st, words_seq, part, table, index, lim)
            g0 = int(round(args.pulse_gap_ns * st.g))
            want = args.paced == 'on' or (args.paced == 'auto' and pace is not None and pace.get('min_gap') is not None
                                          and pace['min_gap'] > g0)
            if part == 'rbseq' and want and pace and pace.get('min_gap') is not None:
                name = 'rbseq paced (gap %d G)' % pace['min_gap']
                fits['rbseq_paced'] = run_seq_part(board, args, res, st, words_seq, part, table, index, lim,
                                                   gap=pace['min_gap'], name=name)
        else:
            fits[part] = run_part(board, args, res, st, words, part, table, index, lim)

    def same_p(a, b, what):
        if a in fits and b in fits and fits[a]['ok'] and fits[b]['ok']:
            (p1, e1), (p2, e2) = fits[a]['params']['p'], fits[b]['params']['p']
            ma, mb = fits[a].get('_data'), fits[b].get('_data')
            if ma is not None and mb is not None and mb[0].max() > ma[0].max():
                # Compare over the same lengths: the streamed part also reaches 1e3..1e5 Cliffords, where a
                # slow second process (leakage, drift) bends a single exponential.
                keep = mb[0] <= ma[0].max()
                if len(set(mb[0][keep])) >= 4:
                    sub = F.rb_decay(mb[0][keep], mb[1][keep], mb[2],
                                     kind=b + ' (m <= %d)' % ma[0].max())
                    print('  FIT ' + sub['summary'])
                    res.measure('%s: fit over the lengths of %s' % (b, a), F.jsonable(sub))
                    if not sub['significant']:
                        res.note('%s: not compared with %s: no significant fit over its lengths' % (b, a))
                        return
                    p2, e2 = sub['params']['p']
            tol = 3 * np.hypot(e1 or 0, e2 or 0) if (e1 and e2) else 0.5 * (1 - min(p1, p2))
            res.within('%s: %s (p, against %s)' % (b, what, a), p2, p1, max(tol, 1e-4))
    same_p('rb', 'rbframe', 'phase from the frame register decays as the phase from the pulse table')
    same_p('rb', 'rbseq', 'Clifford blocks started by the conductor decay as one block per sequence')

    def irb(a, b):
        if a in fits and b in fits and fits[a]['significant'] and fits[b]['significant']:
            p_rb, e_rb = fits[a]['params']['p']
            p_i, e_i = fits[b]['params']['p']
            r_x = 0.5 * (1 - p_i / p_rb)
            er = 0.5 * np.hypot((e_i or 0) / p_rb, p_i * (e_rb or 0) / p_rb ** 2)
            res.measure('%s: error of X180 from interleaved RB, 1/2 (1 - p_%s / p_%s)' % (b, b, a),
                        [round(r_x, 6), round(er, 6)])
            print('  X180 error (interleaved RB, %s / %s): %.5f +- %.5f' % (b, a, r_x, er))
    irb('rb', 'irb')
    irb('rbseq', 'irbseq')

if __name__ == '__main__':
    sys.exit(Q.main('q2t15_rb', __doc__, add_args, body))
