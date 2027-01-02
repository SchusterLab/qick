"""The templates. Each is a program of a few lines, what to show, and an analysis that proposes values for the setup. To make your own, copy the
nearest one and change it: everything here uses only what ``from qick.qick2.experiments import *`` gives."""
import numpy as np

from .core import ProgramError, flat_top, us
from .fits import Resonance
from .results import Experiment, experiment

GE = ['g', 'e']


def _spread(p, n):
    """The statistical error of a fraction p found in n shots."""
    return float(np.sqrt(max(p * (1 - p), 1 / n) / n))


def two_clouds(g, e, bins=300):
    """Two Gaussians of one width, shared by both sets of shots (I of each), each set with its own mixture: (centre of g, centre of e, sigma, share of e in
    the first set, in the second). So a qubit that is not always in g at rest, or a pi pulse that misses, does not shift the centres."""
    lo, hi = np.percentile(np.concatenate([g, e]), [0.05, 99.95])
    h = np.array([np.histogram(np.clip(x, lo, hi), bins, (lo, hi))[0] for x in (g, e)], float)
    x = lo + (np.arange(bins) + 0.5) * (hi - lo) / bins
    m, w = np.array([np.median(g), np.median(e)]), np.array([0.1, 0.9])
    s = max(min(np.diff(np.percentile(y, [16, 84]))[0] / 2 for y in (g, e)), (hi - lo) / bins)
    for _ in range(3000):
        a, b = (np.exp(-(x - c) ** 2 / (2 * s ** 2)) for c in m)
        p = w[:, None] * b / np.maximum((1 - w[:, None]) * a + w[:, None] * b, 1e-300)      # that a shot in this bin is from e's cloud
        n1, n0 = (h * p).sum(0), (h * (1 - p)).sum(0)
        new = np.array([(n0 * x).sum() / max(n0.sum(), 1e-9), (n1 * x).sum() / max(n1.sum(), 1e-9)])
        s = max(np.sqrt(((n0 * (x - new[0]) ** 2).sum() + (n1 * (x - new[1]) ** 2).sum()) / h.sum()), (hi - lo) / bins / 4)
        w, old, m = (h * p).sum(1) / h.sum(1), m, new
        if np.abs(new - old).max() < 1e-6 * s:
            break
    return m[0], m[1], s, w[0], w[1]


# ------------------------------------------------------------------------------------------------ finding things
@experiment(show='amplitude', unit=dict(frequency='MHz'))
def resonator(p, q, span=5.0, points=101, excited=False, readout=None):
    """Readout resonator: signal against the readout frequency. readout: for one of the qubit's named readouts."""
    c = q.reads(readout)['freq']
    f = p.sweep('frequency', c - span / 2, c + span / 2, points)
    if excited:
        q.pi()
    p.sync()
    q.measure(readout=readout, freq=f)


@resonator.analysis
def _(r):
    r.fit('resonance')
    r.propose('readout.freq', r.fit.center)


@experiment(show='amplitude', unit=dict(frequency='MHz'), curves=True)
def readout_frequency(p, q, span=3.0, points=61, readout=None):
    """The resonator with the qubit in g and in e: proposes the readout frequency at which the two signals are furthest apart. Needs a pi pulse."""
    state = p.scan('state', GE)
    c = q.reads(readout)['freq']
    f = p.sweep('frequency', c - span / 2, c + span / 2, points)
    if state == 'e':
        q.pi()
    p.sync()
    q.measure(readout=readout, freq=f)


@readout_frequency.analysis
def _(r):
    g, e = Resonance(r.x, r.iq[0]), Resonance(r.x, r.iq[1])
    r.fit._last = e if g.ok else g                                               # not to be trusted if one of them is not
    r.fit._last.y = np.abs(r.iq)
    x = np.linspace(r.x[0], r.x[-1], 2001)
    apart = np.abs(g.signal(x) - e.signal(x))
    r.propose('readout.freq', float(x[np.argmax(apart)]))
    return dict(f_g=g.center, f_g_err=g.err.center, f_e=e.center, f_e_err=e.err.center, width=g.width, width_err=g.err.width)


@experiment(unit=dict(frequency='MHz'))
def spectroscopy(p, q, span=20.0, points=101, length=10 * us, gain=0.01, center=None, before=None, after=None):
    """Qubit line: a long weak pulse, its frequency swept. Another transition: center=3420, before=q.pi(), after=q.pi()."""
    c = center or q.freq
    f = p.sweep('frequency', c - span / 2, c + span / 2, points)
    p.add(before)
    p.sync()
    q.play(flat_top(length, sigma=0.02, gain=gain), freq=f)
    p.sync()
    p.add(after)
    p.sync()
    q.measure()


@spectroscopy.analysis
def _(r):
    r.fit('lorentzian')
    if r.settings.center is None:
        r.propose('freq', r.fit.center)


# ------------------------------------------------------------------------------------------------ pulses
@experiment
def rabi(p, q, top=None, points=41, pulse='pi', before=None, after=None):
    """Excitation against the gain of a pulse. For the pi pulse it proposes the half pi pulse's gain too, in the ratio they had. The next transition up: rabi(q, pulse='pi_ef', before=q.pi(), after=q.pi())."""
    g = p.sweep('gain', 0, top or min(1.0, 2.5 * (q.pulse(pulse).gain or 0.1)), points)
    p.add(before)
    p.sync()
    q.play(pulse, gain=g)
    p.sync()
    p.add(after)
    p.sync()
    q.measure()


@rabi.analysis
def _(r):
    f, name = r.fit('cosine'), r.settings.pulse
    first = (-f.phase % 180) / 360 / f.freq                                      # where the first turning point is. Not half the period: a line that saturates
    if first < 0.25 / f.freq:                                                    # turns the qubit less and less per gain
        first += 0.5 / f.freq
    new = first * (0.5 if name == 'half' else 1)
    half, old = r.line.pulses.get('half'), r.line.pulses[name].gain if name in r.line.pulses else None
    if name == 'pi' and half is not None and half.gain and old:                  # the half pi pulse goes with it, in the ratio they had
        r.propose('half.gain', new * half.gain / old)
    r.propose(name + '.gain', new)
    return dict(first_maximum=first)


@experiment(unit=dict(length='us'))
def rabi_length(p, q, top=1 * us, points=51, gain=0.05, sigma=0.005, freq=None):
    """Excitation against the length of a flat-topped pulse."""
    t = p.sweep('length', 4 * sigma + 0.01, top, points)
    q.play(flat_top(t, sigma=sigma, gain=gain), freq=freq or q.freq)
    p.sync()
    q.measure()


@rabi_length.analysis
def _(r):
    f = r.fit('ramsey')
    return dict(rabi_MHz=f.freq)


@experiment
def fine_gain(p, q, pulses=8, points=31, pulse='pi'):
    """The gain of the pi pulse, from many of them in a row: an error adds up. ``pulses`` is even."""
    if pulses % 2:
        raise ProgramError('fine_gain: an even number of pulses')
    g0 = q.pulse(pulse).gain
    g = p.sweep('gain', g0 * (1 - 0.5 / pulses), g0 * (1 + 0.5 / pulses), points)
    for _ in range(pulses):
        q.play(pulse, gain=g)
    p.sync()
    q.measure()


@fine_gain.analysis
def _(r):
    r.fit('parabola')
    r.propose(r.settings.pulse + '.gain', r.fit.center)


@experiment(unit=dict(drag='us'))
def drag(p, q, values=None, pairs=None, pulse='pi'):
    """DRAG: pairs of pi and -pi, whose remaining error is smallest at the right value. Without a value to start from it looks wide, with 2 pairs; once the pulse
    has one, close to it with 8: so run and apply it twice."""
    s, have = q.pulse(pulse).sigma, q.pulse(pulse).drag
    pairs = pairs or (8 if have else 2)
    if values is None:                                                           # the error comes back after about 0.6 sigma / pairs: less than one such period
        values = (have or -0.05 * s) + np.linspace(-0.24, 0.24, 21) * s / pairs
    d = p.scan('drag', values)
    for _ in range(pairs):
        q.play(pulse, drag=d)
        q.play(pulse, drag=d, phase=180)
    p.sync()
    q.measure()


@drag.analysis
def _(r):
    f, y = r.fit('valley'), r.signal
    if not r.unchanged:                                                          # without levels nobody knows which way is excited: the turning point nearest the middle
        up = r.fit('valley', r.x, -y)
        if abs(f.center - np.mean(r.x)) <= abs(up.center - np.mean(r.x)):
            r.fit('valley')
    r.propose(r.settings.pulse + '.drag', r.fit.center)


@experiment(unit=dict(phase='deg'))
def pi_phase(p, q, blocks=8, points=31):
    """The phase of the pi pulse against the half pi: on a line that saturates the stronger pulse comes out turned. Each block [pi, -half, -half] adds twice the angle."""
    n = p.scan('blocks', [0, blocks])
    a = p.sweep('phase', 0, 360, points)
    q.half()
    for _ in range(n):
        q.pi()
        q.half(phase=180)
        q.half(phase=180)
    q.half(phase=a)
    p.sync()
    q.measure()


@pi_phase.analysis
def _(r):
    a, b = (r.fit('cosine', r.x, y, freq=1 / 360.0) for y in r.signal)
    turn = (b.phase - a.phase + (180 if a.amp * b.amp < 0 else 0) + 180) % 360 - 180
    angle = turn / (2 * r.settings.blocks)                                       # grows with pi.phase (simulated with a turned pi, and seen on a board)
    r.propose('pi.phase', (r.line.pi.phase or 0) - angle)
    return dict(pi_turned_deg=angle)


# ------------------------------------------------------------------------------------------------ coherence
@experiment(unit=dict(time='us'))
def t1(p, q, top=None, points=41, before=None):
    """Decay of the excited state. before: what every shot starts with, e.g. before=q.reset(2)."""
    t = p.sweep('time', 0, top or 4 * (q.T1 or 50), points)
    if before is not None:
        p.add(before)
        p.sync()
    q.pi()
    p.wait(t)
    q.measure()


@t1.analysis
def _(r):
    r.fit('decay')
    r.propose('T1', r.fit.tau)


@experiment(unit=dict(time='us'))
def ramsey(p, q, top=20 * us, points=81, detuning=0.5, before=None):
    """Two half pi pulses; the second turns with the time, which looks like a detuning (MHz). before: what every shot starts with, e.g. before=q.reset(2)."""
    t = p.sweep('time', 0, top, points)
    if before is not None:
        p.add(before)
        p.sync()
    q.half()
    p.wait(t)
    q.half(phase=360 * detuning * t)
    p.sync()
    q.measure()


@ramsey.analysis
def _(r):
    f = r.fit('ramsey')
    r.propose('freq', r.line.freq + r.settings.detuning - f.freq)
    return dict(T2_star=f.tau, T2_star_err=f.err.tau)


@experiment(unit=dict(time='us'))
def echo(p, q, top=40 * us, points=41, pulses=1, before=None):
    """Hahn echo; with more pulses CPMG. The time is the whole time between the half pi pulses. before: what every shot starts with, e.g. before=q.reset(2)."""
    t = p.sweep('time', 0, top, points)
    if before is not None:
        p.add(before)
        p.sync()
    q.half()
    for k in range(pulses):
        p.wait(t / (2 * pulses) if k == 0 else t / pulses)
        q.pi(phase=90)
    p.wait(t / (2 * pulses))
    q.half(phase=0 if pulses % 2 else 180)
    p.sync()
    q.measure()


@echo.analysis
def _(r):
    f = r.fit('decay', offset=0.5) if r.unchanged else r.fit('decay')
    return dict(T2_echo=f.tau, T2_echo_err=f.err.tau)


# ------------------------------------------------------------------------------------------------ readout and reset
@experiment(show='shots', shots=4000, keep_shots=True)
def readout_levels(p, q, readout=None, after=None):
    """Single shots after nothing and after a pi pulse: the readout's phase, threshold, levels and fidelity. Calibrate the pi pulse first (rabi): 'excited' is defined as what it makes.
    readout: for one of the qubit's named readouts. after: what always comes before it, e.g. after=q.pi_ef() when this readout looks at f instead of e."""
    if p.scan('state', GE) == 'e':
        q.pi()
    p.add(after)
    p.sync()
    q.measure(readout=readout)


@readout_levels.analysis
def _(r):
    turn = np.exp(-1j * np.angle(np.diff(r.iq)[0]))                              # so that excited is to the right of ground
    g, e = (r.shots * turn).real
    edges = np.sort(np.concatenate([g, e]))[::max(1, len(g) // 1000)]
    wrong = np.array([np.mean(g >= x) + np.mean(e < x) for x in edges])
    best = np.flatnonzero(wrong == wrong.min())
    thr = edges[best[len(best) // 2]]
    z = r.iq * turn
    r.propose('readout.phase', float(((r.readout.get('phase') or 0.0) + np.degrees(np.angle(turn))) % 360))
    r.propose('readout.threshold', float(thr))
    r.propose('readout.levels', [[float(v.real), float(v.imag)] for v in z])
    c0, c1, sigma, in_g, in_e = two_clouds(g, e)
    more = {}
    if c1 - c0 > 1.5 * sigma:                                                    # closer ones cannot be told apart by their shape
        r.propose('readout.clouds', [float(c0), float(c1), float(sigma)])
        more = dict(apart_sigma=(c1 - c0) / sigma, e_cloud_at_rest=in_g, e_cloud_after_pi=in_e)
    a, b = np.mean(g >= thr), np.mean(e < thr)
    da, db = _spread(a, len(g)), _spread(b, len(e))
    return dict(**more, fidelity=1 - wrong.min(), fidelity_err=np.hypot(da, db), g_read_as_e=a, g_read_as_e_err=da, e_read_as_g=b, e_read_as_g_err=db)


@experiment(show='amplitude', shots=4000, unit=dict(time='us'), curves=True)
def readout_weights(p, q, readout=None, after=None, states=('g', 'e')):
    """The signal during the window in two states: proposes weights, large where the two are far apart. Then run readout_levels, which
    they change. readout, after: as there. states: the two to tell apart, of g, e, f (f: pi and then pi_ef), e.g. ('g', 'f') where f lies between g and e."""
    if len(states) != 2 or len({*states} & {'g', 'e', 'f'}) != 2:
        raise ProgramError("states: two different ones of 'g', 'e' and 'f', not %r" % (states,))
    state = p.scan('state', list(states))
    if state in ('e', 'f'):
        q.pi()
    if state == 'f':
        q.pi_ef()
    p.add(after)
    p.sync()
    q.measure(readout=readout, trace=True)


@readout_weights.analysis
def _(r):
    w = np.conj(r.iq[1] - r.iq[0])
    w = w * 32766 / np.abs(w).max()
    r.propose('readout.weights', dict(i=np.rint(-w.imag).astype(int).tolist(), q=np.rint(w.real).astype(int).tolist()))
    return dict(gain_in_snr=float(np.sqrt(len(w) * np.sum(np.abs(w) ** 2)) / abs(np.sum(w))))      # over no weights, for noise that is the same at all times


@experiment(shots=2000)
def reset_check(p, q, rounds=1, pulses=None, readout=None, threshold=None):
    """What a reset leaves, starting in g and in e, without it and with it."""
    if p.relax is None and q.T1:
        p.relax = 5 * q.T1                                                       # so that g is g: a program that starts with a reset would go on after 5 us
    use = p.scan('reset', ['without', 'with'])
    if p.scan('start', GE) == 'e':
        q.pi()
    if use == 'with':
        q.reset(rounds, pulses, readout=readout, threshold=threshold)
    p.sync()
    q.measure()


@reset_check.analysis
def _(r):
    if r.unchanged:
        g, e = r.population[1]
        return dict(left_from_g=g, left_from_g_err=_spread(abs(g), r.n), left_from_e=e, left_from_e_err=_spread(abs(e), r.n))


# ------------------------------------------------------------------------------------------------ gates
def _cliffords():
    """The 24 single-qubit Cliffords as the shortest lists of (pulse, phase), and how they multiply."""
    def u(th, ph):
        return np.array([[np.cos(th / 2), -1j * np.exp(-1j * ph) * np.sin(th / 2)], [-1j * np.exp(1j * ph) * np.sin(th / 2), np.cos(th / 2)]])

    def key(m):
        k = np.argmax(np.abs(m.ravel()) > 0.3)
        m = m * np.exp(-1j * np.angle(m.ravel()[k]))
        return tuple(np.round(m.ravel(), 3) + 0.0)
    gates = [((n, a), u(t, np.radians(a))) for n, t in (('half', np.pi / 2), ('pi', np.pi)) for a in (0, 90, 180, 270) if not (n == 'pi' and a > 90)]
    have = {key(np.eye(2)): ([], np.eye(2))}
    ring = list(have.values())
    while len(have) < 24:
        new = []
        for seq, m in ring:
            for g, um in gates:
                k = key(um @ m)
                if k not in have:
                    have[k] = (seq + [g], um @ m)
                    new.append(have[k])
        ring = new
    return list(have.values()), have, key


CLIFFORDS, _BY_KEY, _KEY = _cliffords()


def clifford_sequence(depth, rng):
    """``depth`` random Cliffords and the one that undoes them, as [(pulse, phase), ..]."""
    out, m = [], np.eye(2)
    for k in rng.integers(0, 24, depth):
        out += CLIFFORDS[k][0]
        m = CLIFFORDS[k][1] @ m
    return out + _BY_KEY[_KEY(m.conj().T)][0]


@experiment(shots=200, unit=dict(depth='Cliffords'), curves=True)
def rb(p, q, depths=(1, 10, 25, 50, 100, 200), sequences=8, others=(), seed=1):
    """Randomized benchmarking. ``others``: qubits that run random sequences of their own at the same time; the one that is read is ``q``."""
    k = p.scan('sequence', range(sequences))
    n = p.scan('depth', depths)
    for i, x in enumerate([q, *others]):                                         # each on its own clock, so all at the same time
        for name, phase in clifford_sequence(n, np.random.default_rng([seed, k, n, i])):
            x.play(name, phase=phase)
    p.sync()
    q.measure()


@rb.analysis
def _(r):
    y = r.signal.mean(axis=0)
    f = r.fit('power', r.x, y, offset=0.5) if r.unchanged else r.fit('power', r.x, y)
    n = np.mean([len(c[0]) for c in CLIFFORDS])
    return dict(error_per_clifford=(1 - abs(f.p)) / 2, error_per_clifford_err=f.err.p / 2, error_per_pulse=(1 - abs(f.p)) / 2 / n, error_per_pulse_err=f.err.p / 2 / n)


# ------------------------------------------------------------------------------------------------ modes: swaps through a sideband or a coupler
@experiment(unit=dict(length='us', detuning='MHz'))
def chevron(p, q, line, span=2.0, top=1 * us, points=21, lengths=31, gain=None, sigma=0.005, before=None, after=None):
    """A swap: what is left in the qubit against the frequency and the length of a drive on ``line``. before, after: one-line programs, e.g. q.pi()."""
    f = p.sweep('detuning', -span / 2, span / 2, points)
    t = p.sweep('length', 4 * sigma + 0.01, top, lengths)
    p.add(before if before is not None else q.setup and _pi(q))
    p.sync()
    own = line.pulses.get('swap')
    line.play(flat_top(t, sigma=sigma, gain=gain or line.swap.gain), freq=(own and own.freq or line.freq) + f)
    p.sync()
    p.add(after)
    p.sync()
    q.measure()


@experiment(unit=dict(time='us'))
def mode_t1(p, q, top=500 * us, points=41, before=None, after=None):
    """Lifetime of a mode: ``before`` puts an excitation in, ``after`` takes it back to the qubit."""
    if before is None or after is None:
        raise ProgramError('mode_t1 needs before= and after=, e.g. before=q.pi().then(s4).swap(), after=s4.swap()')
    t = p.sweep('time', 0, top, points)
    p.add(before)
    p.wait(t)
    p.add(after)
    p.sync()
    q.measure()


@mode_t1.analysis
def _(r):
    return dict(T1=r.fit('decay').tau)


@experiment
def swap_train(p, q, lines, cycles=40, slot=None, phase_steps=None, before=None, after=None, points=None, pulse='swap'):
    """Swaps of several modes in turn, again and again: trotterized dynamics. ``lines`` share a tone; each plays its pulse 'swap' (or ``pulse``).
    phase_steps {('s4', 's5'): deg}: what a pulse of s5 adds to the phase of the later ones of s4."""
    n = p.sweep('cycles', 0, cycles, points or cycles + 1)
    p.add(before)
    p.wait(0.1)                                                                  # a train needs a moment to set its phases
    p.train([(x, pulse) for x in lines], cycles=n, slot=slot or max(x.pulse(pulse).length for x in lines) + 0.01, phase_steps=phase_steps)
    p.sync()
    p.add(after)
    p.sync()
    q.measure()


def _pi(q):
    from .core import Chain
    return Chain(q, (lambda p: p.play(q, 'pi'),))


def templates():
    """What there is: name and first line of each."""
    for k, v in ALL.items():
        print('%-16s %s' % (k, v.__doc__.strip().splitlines()[0]))


ALL = {k: v for k, v in list(globals().items()) if isinstance(v, Experiment)}
__all__ = list(ALL)
