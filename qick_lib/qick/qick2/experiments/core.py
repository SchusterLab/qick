"""The small language experiments are written in: a ``Setup`` (names for what is connected), ``Pulse``, and ``Program`` (what happens, in order).

Base units are us, MHz and degrees; write ``20*ns`` or ``5*GHz`` for others. Gains are fractions of full scale, -1 to 1.
A program becomes the description qick.qick2.seq compiles (``Program.description()``), the same one agents and labdev use."""
import copy
import difflib
import json
import os
import re
import threading

import numpy as np

us, ns, ms = 1.0, 1e-3, 1e3
MHz, GHz, kHz = 1.0, 1e3, 1e-3


class ProgramError(ValueError):
    """What is wrong with a program, and what to do about it. Raised before anything plays."""


def pick(name, have, what):
    """have[name], or an error that lists what there is."""
    if name in have:
        return have[name]
    near = difflib.get_close_matches(str(name), [str(x) for x in have], 1)
    raise ProgramError('no %s %r%s. There is: %s' % (what, name, ', did you mean %r?' % near[0] if near else '', ', '.join(map(str, have)) or 'none yet'))


# ------------------------------------------------------------------------------------------------ swept values
class Swept:
    """k * (a sweep's value) + c. Arithmetic with numbers only: a sweep is a straight line in hardware."""
    __array_ufunc__ = None                                                       # numpy numbers leave the arithmetic to this class

    def __init__(self, sweep, k=1.0, c=0.0):
        self.sweep, self.k, self.c = sweep, float(k), float(c)

    def _number(self, x):
        if isinstance(x, Swept):
            raise ProgramError('a swept value takes + - * / with plain numbers only; for anything else take the values one by one with p.scan(...)')
        return float(x)

    def __add__(self, x):
        if isinstance(x, Swept) and x.sweep is self.sweep:
            return Swept(self.sweep, self.k + x.k, self.c + x.c)
        return Swept(self.sweep, self.k, self.c + self._number(x))

    def __mul__(self, x):
        x = self._number(x)
        return Swept(self.sweep, self.k * x, self.c * x)

    def __neg__(self):
        return self * -1

    def __sub__(self, x):
        return self + -x

    def __rsub__(self, x):
        return -self + x

    def __truediv__(self, x):
        return self * (1 / self._number(x))

    __radd__, __rmul__ = __add__, __mul__
    __hash__ = object.__hash__

    def __bool__(self):
        raise ProgramError('a swept value cannot decide an if: the program is built once for the whole sweep. p.scan(...) gives ordinary numbers')

    __float__ = __int__ = __index__ = __iter__ = __lt__ = __gt__ = __le__ = __ge__ = lambda self, *a: self.__bool__()

    @property
    def ends(self):
        return self.k * self.sweep.start + self.c, self.k * self.sweep.stop + self.c

    def __repr__(self):
        return '%g..%g' % self.ends


class Sweep(Swept):
    def __init__(self, name, start, stop, points, inner=False):       # inner None: made by sweep(), not yet in a program
        super().__init__(self)
        self.name, self.start, self.stop, self.points, self.inner = name, float(start), float(stop), int(points), inner

    @property
    def values(self):
        return np.linspace(self.start, self.stop, self.points)


def sweep(start, stop, points, name='x'):
    """A swept value for a program in one line; the first one used is the outer one."""
    if int(points) < 2:
        raise ProgramError('a sweep needs 2 points or more')
    return Sweep(name, start, stop, points, inner=None)


def ends(x):
    return x.ends if isinstance(x, Swept) else (float(x), float(x))


# ------------------------------------------------------------------------------------------------ pulses
SHAPES = {'gauss': {'sigma', 'nsigma', 'drag'}, 'flat_top': {'length', 'sigma', 'nsigma', 'drag'}, 'const': {'length'}, 'chirp': {'length', 'span', 'taper'},
          'shaped': {'length', 'amp', 'env_phase'}}
NEEDS = {'gauss': ('sigma',), 'flat_top': ('length', 'sigma'), 'const': ('length',), 'chirp': ('length', 'span'), 'shaped': ('length', 'amp')}
COMMON = {'gain', 'freq', 'phase'}


class Pulse:
    """A pulse's shape and strength; it does not change. ``but(gain=0.1)`` gives a copy with something else."""

    def __init__(self, shape, name=None, **k):
        pick(shape, SHAPES, 'pulse shape')
        if k.get('flat') is not None:
            if shape != 'flat_top' or k.get('length') is not None or k.get('sigma') is None or min(ends(k['flat'])) < 0:
                raise ProgramError('flat= is the flat part of a flat_top, 0 or more, instead of length=; sigma= says how long the ramps are')
            k['length'] = k['flat'] + k['sigma'] * (k.get('nsigma') or 4)
        k.pop('flat', None)
        bad = set(k) - SHAPES[shape] - COMMON
        if bad:
            raise ProgramError('a %s pulse has no %s. It takes: %s' % (shape, ', '.join(sorted(bad)), ', '.join(sorted(SHAPES[shape] | COMMON))))
        miss = [x for x in NEEDS[shape] if k.get(x) is None]
        if miss:
            raise ProgramError('a %s pulse needs %s' % (shape, ' and '.join(miss)))
        for x in ('sigma', 'nsigma', 'drag', 'span', 'taper'):
            if isinstance(k.get(x), Swept):
                raise ProgramError('%s changes the shape, which is loaded before the program runs: use p.scan(...) for it, not p.sweep(...)' % x)
        for x in ('sigma', 'length'):
            low = min(ends(k[x])) if k.get(x) is not None else 1
            if low < 0 or low == 0 and not (x == 'length' and shape == 'const'):
                raise ProgramError('%s of a pulse is %r: it must be more than 0 us' % (x, k[x]))
            if x in k and x == 'sigma' and k[x] > 5:
                raise ProgramError('sigma = %g us: times are in us, write %g*ns for nanoseconds' % (k[x], k[x]))
        if k.get('gain') is not None and max(map(abs, ends(k['gain']))) > 1:
            raise ProgramError('gain %r: it is a fraction of full scale, -1 to 1' % (k['gain'],))
        self.shape, self.name, self.k, self.line = shape, name, {a: b for a, b in k.items() if b is not None}, None

    def __getattr__(self, a):
        if a.startswith('__') or a in ('k', 'line', 'shape', 'name'):
            raise AttributeError(a)
        if a in self.k:
            return self.k[a]
        if a == 'flat' and self.shape == 'flat_top':
            return self.length - self.sigma * (self.nsigma or 4)
        if a in SHAPES[self.shape] | COMMON:
            return None
        raise AttributeError('a %s pulse has no %r' % (self.shape, a))

    def but(self, **k):
        have = dict(self.k)
        if 'flat' in k:
            have.pop('length', None)
        p = Pulse(self.shape, self.name, **dict(have, **k))
        p.line = self.line
        return p

    def __call__(self, **change):
        """q1.pi() is q1.play('pi')."""
        if self.line is None:
            raise ProgramError('this pulse belongs to no line: q1.play(pulse)')
        return self.line.play(self.name if self.name and self.line.pulses.get(self.name) is self else self, **change)      # by name: as it is calibrated when the program runs

    def cycles(self, g):
        """Length in clock cycles, as the compiler makes it (g: cycles per us)."""
        if self.shape == 'gauss':
            return max(2, 2 * int(round(self.sigma * (self.nsigma or 4) * g / 2)))
        return None if isinstance(self.length, Swept) else max(1, int(round(self.length * g)))

    def to_dict(self):
        return dict(shape=self.shape, **self.k)

    def __repr__(self):
        return '%s(%s)' % (self.shape, ', '.join('%s=%s' % (a, '%g' % b if isinstance(b, (int, float)) else b) for a, b in self.k.items()))


def gauss(sigma, gain=None, drag=None, **k):
    """A Gaussian, 4 sigma long (nsigma=). drag: a time, e.g. -0.5*ns."""
    return Pulse('gauss', sigma=sigma, gain=gain, drag=drag, **k)


def flat_top(length=None, sigma=None, gain=None, drag=None, **k):
    """Constant, with Gaussian ramps of 2 sigma each inside ``length``; or ``flat=``, the flat part alone (0: only the ramps). drag: on the ramps."""
    return Pulse('flat_top', length=length, sigma=sigma, gain=gain, drag=drag, **k)


def const(length, gain=None, **k):
    """A rectangle."""
    return Pulse('const', length=length, gain=gain, **k)


def shaped(length, samples, gain=None, **k):
    """Any shape: complex samples, stretched over ``length`` and read by straight lines between them. Its largest |sample| becomes ``gain``."""
    z = np.asarray(samples, complex)
    top = np.abs(z).max()
    if z.ndim != 1 or len(z) < 2 or not top > 0:
        raise ProgramError('shaped(length, samples): 2 samples or more, not all 0')
    ph = np.unwrap(np.angle(z))
    return Pulse('shaped', length=length, amp=(np.abs(z) / top).tolist(), gain=gain, **({'env_phase': ph.tolist()} if np.ptp(ph) > 1e-9 or abs(ph[0]) > 1e-9 else {}), **k)


# ------------------------------------------------------------------------------------------------ the setup
class Line:
    """Something a tone drives: a qubit transition, a storage mode, a sideband. It has a frequency and named pulses."""
    _own = ('name', 'tone', 'freq', 'T1', 'pulses')

    def __init__(self, setup, name, d):
        d = copy.deepcopy(d)
        self.setup, self.name = setup, name
        if 'tone' not in d and not (isinstance(self, Qubit) and d.get('readout')):
            raise ProgramError("%s needs 'tone', the output of the image that drives it" % name)
        self.tone, self.freq, self.T1 = d.pop('tone', None), d.pop('freq', None), d.pop('T1', None)
        self.pulses = {k: self._pulse(k, v) for k, v in d.pop('pulses', {}).items()}
        self._rest(d)

    def _pulse(self, k, v):
        if k in TAKEN or not k.isidentifier():
            raise ProgramError('a pulse cannot be called %r' % k)
        if isinstance(v, Pulse) and v.line is not None:
            v = v.but()
        v = v.to_dict() if isinstance(v, Pulse) else dict(v)
        p = Pulse(v.pop('shape', 'gauss'), k, **v)
        p.line = self
        return p

    def _rest(self, d):
        if d:
            raise ProgramError('%s: unknown setting %s' % (self.name, ', '.join(d)))

    def __getattr__(self, a):
        if a.startswith('_') or a in ('pulses', 'name', 'setup'):
            raise AttributeError(a)
        if a in self.pulses:
            return self.pulses[a]
        if a in ('sync', 'then', 'beside', 'on', 'repeat', 'draw', 'times', 'run', 'simulate', 'train'):
            raise ProgramError('%s.%s() has nothing before it: start with a pulse or a wait, %s.%s().%s(..). In a "with" block: p.%s(..)' % (self.name, a, self.name, next(iter(self.pulses), 'pi'), a, a))
        raise ProgramError('%s has no pulse %r. It has: %s' % (self.name, a, ', '.join(self.pulses) or 'none yet'))

    def set_pulse(self, name, pulse):
        self.pulses[name] = self._pulse(name, pulse)

    def pulse(self, x):
        return x if isinstance(x, Pulse) else pick(x, self.pulses, 'pulse of %s' % self.name)

    def to_dict(self):
        d = dict(tone=self.tone, freq=self.freq, T1=self.T1, pulses={k: p.to_dict() for k, p in self.pulses.items()})
        return {k: v for k, v in d.items() if v not in (None, {})}

    # what it does inside a program
    def play(self, pulse, **change):
        """Play a pulse by name, or one made on the spot; ``gain=``, ``freq=``, ``length=`` replace its own, ``phase=`` and ``detune=`` (MHz) are added to it."""
        return Chain(self).play(pulse, **change)

    def wait(self, t):
        """This line waits; the others go on. (p.wait(t) is for all of them.)"""
        return Chain(self).wait(t)

    def turn(self, angle):
        """Every later pulse of this line is turned by so many degrees more: a virtual Z, or a known drift (s4.turn(360 * drift * t))."""
        return Chain(self).turn(angle)

    def __repr__(self):
        return '<%s %s on %s, %s MHz, pulses: %s>' % (type(self).__name__, self.name, self.tone, self.freq, ', '.join(self.pulses) or 'none')


READOUT = {'tone', 'input', 'freq', 'gain', 'length', 'delay', 'phase', 'threshold', 'levels', 'pulse_length', 'ringdown', 'segments', 'weights'}
SHAPE = {'tone', 'input', 'freq', 'gain', 'length', 'delay', 'phase', 'pulse_length', 'segments', 'weights'}       # what the levels and the threshold depend on
READS = ('measure', 'until')                                                     # items that read the qubit
CHANGE = {'freq', 'gain', 'length', 'pulse_length', 'delay', 'segments', 'weights', 'threshold', 'trace'}          # what one measurement may change


def _segments(x):
    """[[length, gain, phase], ..] of a readout pulse in pieces; a piece may also be a dict."""
    if not x:
        return None
    try:
        x = [[float(v) for v in ((y['length'], y.get('gain', 1.0), y.get('phase', 0.0)) if isinstance(y, dict) else tuple(y) + (0.0,) * (3 - len(y)))] for y in x]
        if any(len(y) != 3 or y[0] <= 0 for y in x):
            raise ValueError
    except (TypeError, KeyError, ValueError):
        raise ProgramError("segments=[(length, gain, phase), ..]: times in us, gains as parts of the readout's gain, phases in degrees") from None
    return x


def _weights(x):
    """Weights as the readout takes them: {'i': [..], 'q': [..]}, integers; the signal is multiplied by (q - j i) / 65536. Also taken: complex numbers the
    signal is to be multiplied by (any scale), an integer array of the two columns i and q, and the name of a .npy file with either."""
    if x is None or x is False or isinstance(x, (list, tuple)) and not len(x):
        return None
    if isinstance(x, dict) and {'i', 'q'} <= set(x) <= {'i', 'q', 'hash', 'scale'}:
        return dict({k: v for k, v in x.items() if k == 'scale'}, i=[int(v) for v in x['i']], q=[int(v) for v in x['q']])
    a = np.load(os.path.expanduser(x)) if isinstance(x, str) else np.asarray(x)
    if a.ndim == 2 and a.shape[1] == 2 and np.all(a == np.rint(a)) and np.abs(a).max() > 1:
        return dict(i=[int(v) for v in a[:, 0]], q=[int(v) for v in a[:, 1]])
    if a.ndim != 1 or not a.size or not np.all(np.isfinite(a)) or not np.abs(a).max():
        raise ProgramError('weights: complex numbers, one per piece of the window, or integers in two columns i, q')
    a = a * 32766 / np.abs(a).max()
    return dict(i=[int(v) for v in np.rint(-np.imag(a))], q=[int(v) for v in np.rint(np.real(a))])


class Readout(dict):
    """The readout's settings: q1.readout.freq or q1.readout['freq']."""

    def __init__(self, d=(), name='readout', extra=()):
        super().__init__(d)
        bad = set(self) - READOUT - set(extra)
        if bad:
            raise ProgramError('%s: unknown setting %s. It takes: %s' % (name, ', '.join(sorted(bad)), ', '.join(sorted(READOUT | set(extra)))))
        for k in ('segments', 'weights'):
            if k in self:
                self[k] = self[k]

    def __setitem__(self, k, v):
        super().__setitem__(k, _segments(v) if k == 'segments' else _weights(v) if k == 'weights' else v)

    def __repr__(self):
        return '{%s}' % ', '.join('%s: %s' % (k, '%d values' % len(v['i']) if k == 'weights' and v else '%d pieces, %.4g us' % (len(v), sum(x[0] for x in v)) if k == 'segments' and v else repr(v)) for k, v in self.items())

    def __getattr__(self, a):
        if a.startswith('_'):
            raise AttributeError(a)
        if a in self:
            return self[a]
        if a in READOUT:
            return None                                                          # not set
        raise AttributeError('no readout setting %r. There is: %s' % (a, ', '.join(sorted(READOUT))))


class Qubit(Line):
    """A line with a readout."""

    def _rest(self, d):
        self.readout, self.readouts = Readout(d.pop('readout', {}), self.name + '.readout'), {}
        for k, v in d.pop('readouts', {}).items():
            self.set_readout(k, v)
        super()._rest(d)

    def set_readout(self, name, d):
        """Another way to read this qubit, by what is different from ``readout`` (or, with like='mid', from another one)."""
        if not str(name).isidentifier():
            raise ProgramError('a readout cannot be called %r' % (name,))
        new = Readout(d, '%s.readouts.%s' % (self.name, name), ['like'])
        old, self.readouts[name] = self.readouts.get(name), new
        try:
            self.reads(name)
        except ProgramError:
            self.readouts.pop(name) if old is None else self.readouts.update({name: old})
            raise

    def reads(self, name=None):
        """All settings of a readout: of ``readout``, or of a named one with what it takes over. Levels, threshold, phase and weights are not taken over when
        the pulse or the window is another one."""
        if name is None:
            return self.readout
        chain = []
        while name is not None:
            if name in chain:
                raise ProgramError('%s.readouts: %s are like each other in a circle' % (self.name, ', '.join(chain)))
            pick(name, self.readouts, 'readout of %s' % self.name)
            chain.append(name)
            name = self.readouts[name].get('like')
        out = Readout(self.readout)
        for n in reversed(chain):
            d = {k: v for k, v in self.readouts[n].items() if k != 'like'}
            if set(d) & SHAPE:
                for k in ('levels', 'threshold', 'phase', 'weights') + (('pulse_length', 'segments') if {'length', 'pulse_length', 'segments'} & set(d) else ()):
                    out.pop(k, None)
            out.update(Readout(d))
        return out

    def to_dict(self):
        d = dict(super().to_dict(), readout=copy.deepcopy(dict(self.readout)))
        return dict(d, readouts={k: copy.deepcopy(dict(v)) for k, v in self.readouts.items()}) if self.readouts else d

    def measure(self, name=None, readout=None, **change):
        """Read the qubit. readout='mid': with the settings of q1.readouts['mid']. ``freq=``, ``gain=`` and so on replace the calibrated ones."""
        return Chain(self).measure(name, readout, **change)

    def readout_pulse(self, length=None, gain=None, **k):
        """The readout's tone alone, as a pulse: nothing is recorded (pumping the resonator, dephasing)."""
        r = self.readout
        x = Line(self.setup, self.name + ' readout', dict(tone=r.get('tone'), freq=r.get('freq')))
        return Chain(x).play(const(length or r.get('pulse_length') or r['length'], gain=r.get('gain') if gain is None else gain), **k)

    def reset(self, rounds=1, pulses=None, name=None, readout=None, until=None, clear=None, **change):
        """Measure, and flip the qubit if it was excited. Each round its own pulses: reset(pulses=['pi', ('pi', 'pi_ef'), 'pi']).
        until=12: as often as it takes until the qubit is clearly in g, 12 times at most."""
        return Chain(self).reset(rounds, pulses, name, readout, until, clear, **change)


class Chain:
    """A program in one line: every step gives back the program so far, and the next one is added to it.

        t = sweep(0, 20*us, 81)
        q1.half().wait(t).half(phase=180*t).sync().measure().run(shots=1000)

    Lines play at the same time here too: ``.sync()`` puts what follows after all that was before, on every line.

    Pulses go by their names (``.pi()``) or by ``.play(...)``; ``.then(s4)`` goes on with another line, ``.beside(s4)`` with one at the same time. A chain never changes: a beginning can be kept and
    used again (``ready = q1.reset().pi()``, then ``ready.wait(t).measure()``), and two can be added. Inside ``with Program()`` the steps go into that program."""

    def __init__(self, line, steps=(), live=None, at=None):
        self._line, self._steps = line, tuple(steps)
        self._side = bool(self._steps or live)                                   # beside(..) from here is at the same time, not after
        self._live = live or (Program._now.open[-1] if Program._now.open and not steps else None)
        self._at = at                                                            # inside "with Program()": how long that program was once this had played

    def _then(self, f, line=None):
        line = line or self._line
        if self._live is not None:
            f(self._live)
            return Chain(line, live=self._live, at=len(self._live.items))
        return Chain(line, self._steps + (f,))

    def play(self, pulse, **change):
        """A pulse of this line, by name or made on the spot; q1.pi() is short for q1.play('pi'). What can be changed: see s4.play."""
        line = self._line
        line.pulse(pulse).but(**{k: v for k, v in change.items() if k not in ('phase', 'detune')})      # what is wrong is told here, not when the program is used
        return self._then(lambda p: p.play(line, pulse, **change))

    def wait(self, t):
        """This line waits for t us (after .then(..): the line it named)."""
        line = self._line
        if min(ends(t)) < 0:
            raise ProgramError('wait(%r): a time below 0' % (t,))
        return self._then(lambda p: p.wait(t, line=line))

    def measure(self, name=None, readout=None, **change):
        """Read the qubit; the name finds it in the result, r.excited(name). readout: which of the qubit's named readouts. Put a .sync() before it."""
        line = self._line
        if not isinstance(line, Qubit):
            raise ProgramError('%s has no readout: .then(q1).measure()' % line.name)
        if self._live is not None:
            return self._live.measure(line, name, readout, **change)
        return self._then(lambda p: p.measure(line, name, readout, **change))

    def reset(self, rounds=1, pulses=None, name=None, readout=None, until=None, clear=None, **change):
        """Measure, and flip the qubit if it was excited; a sync of its drive and readout on both sides. pulses: what to play when it was, one entry per
        round, e.g. ['pi', ('pi', 'pi_ef'), 'pi'] to bring back f too. name: finds the last round's measurement in the result. readout=, threshold=: as in measure.

        until=12: read until the qubit is clearly in g, 12 times at most, which leaves less than a fixed number of rounds. A signal (I) below ``clear`` is clearly g
        (default: the middle of g, from readout_levels) and the program goes on; from there to the threshold it reads again and plays nothing; above it
        plays the round's pulses and reads again (the entries of ``pulses`` are taken in turn). Nobody knows beforehand how long that takes, so all lines are
        synced before and after, and it does not go inside p.if_ or p.behind. The result has ``rounds``, how many it took on average, and ``gave_up``, the fraction of the
        shots that were not clearly g after the last."""
        line = self._line
        if until is not None:
            if rounds != 1 or name is not None:
                raise ProgramError('reset(until=..) takes no %s' % ('rounds=: until= is the most it may take' if rounds != 1 else 'name=: what it found is in r.rounds and r.gave_up'))
            args = [pulses] if isinstance(pulses, (str, Pulse)) else ['pi'] if pulses is None else list(pulses), readout, until, clear, change
            return self._then(lambda p: p._until(line, *args))
        if clear is not None:
            raise ProgramError('clear= belongs to reset(until=..): a reset with a fixed number of rounds has only a threshold')
        each = ['pi'] * rounds if pulses is None else [pulses] if isinstance(pulses, (str, Pulse)) else list(pulses)
        if pulses is not None and rounds not in (1, len(each)):
            raise ProgramError('reset: pulses= has one entry per round; here %d for %d rounds' % (len(each), rounds))

        def f(p):
            for k, x in enumerate(each):
                p.sync(line)
                m = p.measure(line, name if k == len(each) - 1 else None, readout, **change)
                m.hidden = m.name is None
                with p.if_(m.excited):
                    for y in [x] if isinstance(x, (str, Pulse)) else x:
                        p.play(line, y)
            p.sync(line)
        return self._then(f)

    def sync(self, *lines):
        """What follows starts when everything before it has ended, on every line (or on those given)."""
        x = self._then(lambda p: p.sync(*lines))
        x._side = bool(lines)
        return x

    def turn(self, angle):
        """What this line plays from here on is turned by so many degrees more (a virtual Z)."""
        line = self._line
        return self._then(lambda p: p.turn(line, angle))

    def then(self, line=None):
        """When everything before has ended, on every line: a sync, and on with that line. q1.pi().then(s4).swap().then(q1).measure()."""
        return self.sync().beside(line or self._line)

    def beside(self, line):
        """Go on with another line that plays at the same time as what was before: both start from the last sync. (After a sync: simply goes on with that line.) Lines on one tone cannot: they take turns, and a warning says so."""
        if self._line is not None and line is not self._line and line.tone == self._line.tone and line.tone is not None and self._side:
            import warnings
            warnings.warn('%s and %s share the tone %s, which plays one pulse at a time: here %s follows %s. To play them together put one on another tone, setup.set(%r, ...); free: %s'
                          % (self._line.name, line.name, line.tone, line.name, self._line.name, line.name + '.tone', ', '.join(k for k, v in line.setup.tones.items() if not v) or 'none'), stacklevel=2)
        return Chain(line, self._steps, self._live, self._at) if self._steps or self._live else Chain(line)

    on = beside                                                                  # its first name

    def train(self, pulses, cycles, slot, phase_steps=None):
        """Pulses in turn, one per slot, the whole list ``cycles`` times (Program.train)."""
        return self._then(lambda p: p.train(pulses, cycles, slot, phase_steps))

    def repeat(self, n):
        """All of it, n times."""
        if self._live is not None:
            raise ProgramError('inside "with Program()" write a for loop')
        if isinstance(n, Swept):
            n.__bool__()
        return Chain(self._line, self._steps * int(n))

    def __add__(self, other):
        return Chain(other._line, self._steps + other._steps)

    def _into(self, p):
        for f in self._steps:
            f(p)

    def __getattr__(self, a):
        if a.startswith('_'):
            raise AttributeError(a)
        self._line.pulse(a)
        return lambda **change: self.play(a, **change)

    def program(self, relax=None):
        p = Program(self._line.setup, relax=relax)
        self._into(p)
        return p

    def experiment(self, name='program', show=None, fit=None, relax=None):
        """The same as an experiment: with what to show while it runs, and a fit."""
        from .results import Inline
        return Inline(self, name, show, fit, relax)

    def draw(self, **k):
        """A picture of what plays, a lane per tone. at=0: the first point of the sweep, 1 (default): the last."""
        return self.experiment().draw(**k)

    def times(self, at=1.0):
        """The timetable: every pulse with its start, end, gain, phase and frequency. print(...) shows it, and it is a list of dicts."""
        return self.experiment().times(at)

    def run(self, shots=1000, show=None, fit=None, relax=None, **k):
        """On the setup's board; gives a Result. fit: 'ramsey', 'decay', .. ; relax: us between shots; title: what labdev calls it."""
        return self.experiment(show=show, fit=fit, relax=relax).run(shots, **k)

    def simulate(self, shots=1000, show=None, fit=None, relax=None, **k):
        """The same with a simulated qubit, no board."""
        return self.experiment(show=show, fit=fit, relax=relax).simulate(shots, **k)

    def __str__(self):
        return str(self.program())

    __repr__ = __str__


TAKEN = {x for x in dir(Chain) if not x.startswith('_')} | {'readout', 'readouts', 'reads', 'set_readout', 'pulses', 'pulse', 'set_pulse', 'to_dict', 'tone', 'freq', 'T1', 'name', 'setup'}


class Setup:
    """What is connected and how it is calibrated: ``setup.q1``, ``setup.q1.pi``. Kept as JSON; ``set`` changes a value by its path."""

    def __init__(self, image, qubits=None, lines=None, runner=None, simulated=None, path=None, offsets=None, board=None):
        self.image, self._runner, self.simulated, self.path, self._desc = image, runner, simulated or {}, path, None
        self.board = dict(board or {})                                           # where run() goes: what Labdev(..) takes, e.g. dict(setup='bf5', image='bf5-trig')
        self.offsets = dict(offsets or {})                                       # {tone: us}: a fixed delay of its cable, that no program mentions
        self.qubits = {k: Qubit(self, k, v) for k, v in (qubits or {}).items()}
        self.lines = {k: Line(self, k, v) for k, v in (lines or {}).items()}
        both = set(self.qubits) & set(self.lines)
        if both:
            raise ProgramError('two things are called %s' % ', '.join(both))

    @classmethod
    def load(cls, path, **k):
        """A setup from its file."""
        d = json.load(open(path))
        return cls(**dict({x: d[x] for x in ('image', 'qubits', 'lines', 'simulated', 'offsets', 'board') if x in d}, path=path, **k))

    @classmethod
    def demo(cls):
        """A made-up setup to try things on without a board: qubits q1 (simulated, badly calibrated) and q2, modes s4 and s5 on one tone and s7 on another."""
        swap = dict(swap=flat_top(60 * ns, sigma=5 * ns, gain=0.13))
        return cls('bf5', qubits=dict(
            q1=dict(tone='qubit.drive', freq=3563.6, T1=40.0, pulses=dict(pi=gauss(20 * ns, gain=0.11), half=gauss(20 * ns, gain=0.055)),
                    readout=dict(tone='readout.tone', input='ro0', freq=750.1, gain=0.05, length=1.5, pulse_length=1.8, delay=0.2)),
            q2=dict(tone='manipulate.m1', freq=3400.0, pulses=dict(pi=gauss(20 * ns, gain=0.1), half=gauss(20 * ns, gain=0.05)))),
            lines=dict(s4=dict(tone='coupler.a', freq=868.6, pulses=swap), s5=dict(tone='coupler.a', freq=1044.8, pulses=swap), s7=dict(tone='coupler.b', freq=1213.0, pulses=swap)),
            simulated=dict(f_q=3563.75, f_r=750.4, pi_amp=0.08, sigma_us=0.035, t1=40.0, t2=30.0, noise=0.05))

    @property
    def runner(self):
        """What run() runs on: made from ``board`` when it is first needed, or whatever was put here."""
        if self._runner is None and self.board:
            from .runners import Labdev
            self._runner = Labdev(**self.board)
        return self._runner

    @runner.setter
    def runner(self, x):
        self._runner = x

    def __repr__(self):
        return '\n'.join(['image %s%s' % (self.image, ', board %s' % self.board.get('setup') if self.board else '')] + ['%-6s %s' % (k, repr(x)[1:-1]) for k, x in {**self.qubits, **self.lines}.items()])

    def start(self, hours=2.0, note=''):
        """Reserve the board and load this setup's image. Ends by itself after ``hours``; ``finish()`` ends it and puts back what was there for the others."""
        return self._labdev().start(hours, note)

    def finish(self):
        """The image everybody else uses again, and the board free."""
        return self._labdev().finish()

    def _labdev(self):
        if not hasattr(self.runner, 'start'):
            raise ProgramError("this setup names no board: setup.board = dict(setup='bf5', image='bf5-trig', home='v2l')")
        return self.runner

    def save(self, path=None):
        """Into a file (the one it came from, unless given)."""
        path = path or self.path
        if not path:
            raise ProgramError('give the setup a file: setup.save("my-setup.json")')
        with open(path + '.new', 'w') as f:
            f.write(re.sub(r'\[[-+.,\deE\s]*\]', lambda m: ' '.join(m.group().split()), json.dumps(self.to_dict(), indent=1)))      # (numbers in one line)
        os.replace(path + '.new', path)
        self.path = path

    def to_dict(self):
        return dict(image=self.image, qubits={k: q.to_dict() for k, q in self.qubits.items()}, lines={k: q.to_dict() for k, q in self.lines.items()}, simulated=self.simulated, offsets=self.offsets, board=self.board)

    def __getattr__(self, a):
        if a.startswith('_') or a in ('qubits', 'lines'):
            raise AttributeError(a)
        return pick(a, {**self.lines, **self.qubits}, 'qubit or line')

    def add(self, name, **d):
        """A new line, or with readout= a qubit: S.add('coupler', tone='coupler.a', freq=900, pulses=dict(swap=flat_top(..))). Without tone= it can only be read."""
        if name in self.qubits or name in self.lines or hasattr(type(self), name) or not name.isidentifier():
            raise ProgramError('a line cannot be called %r: it is taken' % name)
        (self.qubits if 'readout' in d else self.lines)[name] = x = (Qubit if 'readout' in d else Line)(self, name, d)
        return x

    def set(self, path, value):
        """setup.set('q1.pi.gain', 0.081); a new pulse: setup.set('q1.pi_ef', gauss(20*ns, gain=0.1)). Returns what was there."""
        name, *rest = path.split('.')
        if rest[:1] == ['pulses']:                                               # as the file has it: q1.pulses.pi.gain
            rest = rest[1:]
        if name == 'offsets' and rest:                                           # setup.set('offsets.qubit.drive', 4*ns)
            old, self.offsets['.'.join(rest)] = self.offsets.get('.'.join(rest), 0.0), value
            return old
        line = pick(name, {**self.lines, **self.qubits}, 'qubit or line')
        if rest in (['freq'], ['T1'], ['tone']):
            old = getattr(line, rest[0])
            setattr(line, rest[0], value)
        elif rest == ['readout'] and isinstance(line, Qubit):
            old, line.readout = line.readout, Readout(value, name + '.readout')
        elif rest[0] == 'readouts' and isinstance(line, Qubit) and len(rest) in (2, 3):      # setup.set('q1.readouts.mid', {..}), ('q1.readouts.mid.threshold', 3.1)
            d = line.readouts.get(rest[1])
            old = copy.deepcopy(d) if len(rest) == 2 else line.reads(rest[1]).get(rest[2])
            if len(rest) == 3:
                if d is None:
                    raise ProgramError('%s has no readout %r yet: setup.set(%r, dict(..)) with what is different from %s.readout' % (name, rest[1], '.'.join([name] + rest[:2]), name))
                value = dict({k: v for k, v in d.items() if rest[2] not in ('weights', 'segments') or k not in ('levels', 'threshold')}, **{rest[2]: value})
            line.set_readout(rest[1], value)
        elif len(rest) == 1:
            old = line.pulses.get(rest[0])
            line.set_pulse(rest[0], value)
        elif rest[0] == 'readout' and isinstance(line, Qubit) and len(rest) == 2:
            pick(rest[1], dict.fromkeys(sorted(READOUT)), 'readout setting')
            old = line.readout.get(rest[1])
            line.readout[rest[1]] = value
            if rest[1] in ('weights', 'segments'):                                # the signal is another one: readout_levels again
                [line.readout.pop(k, None) for k in ('levels', 'threshold')]
        elif len(rest) == 2:
            p = line.pulse(rest[0])
            old = getattr(p, rest[1])
            line.set_pulse(rest[0], p.but(**{rest[1]: value}))
        else:
            raise ProgramError('no setting %r: write q1.freq, q1.pi.gain or q1.readout.threshold' % path)
        return old

    def users(self, tone):
        """Names of what hangs on a tone: ['s4', 's5'], ['q1 readout']."""
        return [k for k, x in {**self.qubits, **self.lines}.items() if x.tone == tone] + ['%s readout' % k for k, x in self.qubits.items() if x.readout.get('tone') == tone]

    @property
    def tones(self):
        """The image's tones, and what hangs on each: {'coupler.a': ['s4', 's5'], 'coupler.b': []}. ``inputs`` are its readouts."""
        return {t['name']: self.users(t['name']) for t in self.desc['tones']}

    @property
    def inputs(self):
        """The image's readouts, for readout=dict(input=..)."""
        return [r['name'] for r in self.desc['readouts']]

    @property
    def desc(self):
        """The image's description (its .q2.json)."""
        if self._desc is None:
            from .runners import image_desc
            self._desc = image_desc(self.image)
        return self._desc


# ------------------------------------------------------------------------------------------------ the program
class Excited:
    def __init__(self, m, value=True):
        self.m, self.value = m, value

    def __invert__(self):
        return Excited(self.m, not self.value)

    def __bool__(self):
        raise ProgramError('the outcome is known only on the board: write "with p.if_(m.excited):" instead of "if"')


class Measurement:
    def __init__(self, line, name, change, readout=None):
        self.line, self.name, self.change, self.excited, self.decides, self.hidden, self.readout = line, name, change, Excited(self), False, False, readout

    @property
    def settings(self):
        """The readout's settings, as the setup has them now; what this measurement changes is in ``change``."""
        return self.line.reads(self.readout)

    @property
    def threshold(self):
        return self.change['threshold'] if self.change.get('threshold') is not None else self.settings.get('threshold')

    @property
    def levels(self):
        """The signal in g and in e, or None: not calibrated, or this measurement is another one than what was calibrated."""
        z = self.settings.get('levels')
        return [complex(*x) for x in z] if z and not set(self.change) - {'threshold'} else None


class _Open(threading.local):
    def __init__(self):
        self.open = []


class Program:
    """What happens. Every tone keeps its own time: an item starts when the one before it on the same tone has ended, whatever the others do.
    ``p.sync()`` brings them together, ``p.wait(t)`` does that and then waits.

        with Program() as p:
            g = p.sweep('gain', 0, 0.2, 41)
            q1.play('pi', gain=g)
            p.sync()
            q1.measure()

    A qubit's drive and its readout are two tones, and lines that share a tone take turns. The last item is a measurement. Between shots the program waits ``relax`` (default: 5 T1 of the measured qubit; 5 us when it begins with a reset)."""
    _now = _Open()

    def __init__(self, setup=None, relax=None, scan=None):
        self.setup, self.relax, self.items, self.sweeps, self.scans = setup, relax, [], [], {}
        self._scan, self._if, self._last_if, self._series = scan, None, None, []
        self.setters, self.labels, self.steps = {}, {}, {}

    @classmethod
    def now(cls):
        if not cls._now.open:
            raise ProgramError('play, wait and measure belong inside "with Program() as p:" or an @experiment')
        return cls._now.open[-1]

    def __enter__(self):
        Program._now.open.append(self)
        return self

    def __exit__(self, *e):
        Program._now.open.pop()
        return False

    # -- values
    def sweep(self, name, start, stop, points):
        """A value the board steps through by itself, in equal steps: fast. At most two, the second inside the first."""
        if len(self.sweeps) == 2:
            raise ProgramError('two sweeps at most run on the board: use p.scan(...) for %r' % name)
        if int(points) < 2:
            raise ProgramError('sweep %r needs 2 points or more' % name)
        self._new_name(name)
        self.sweeps.append(Sweep(name, start, stop, points))
        return self.sweeps[-1]

    def _new_name(self, name):
        if name in self.scans or any(s.name == name for s in self.sweeps):
            raise ProgramError("two axes are called %r: give each its own name, sweep(0, 0.2, 41, 'gain')" % name)

    def scan(self, name, values, set=None, labels=None):
        """An ordinary number, one value after the other: the program is built again for each. For anything a sweep cannot do
        (loop counts, pulse shapes, uneven steps, random sequences). set: a function called with the value before its program runs (a current
        source); labels: what the axis says."""
        if self._scan is None:
            raise ProgramError('p.scan builds the program once per value, so it only works inside an @experiment')
        self.scans[name] = list(values)
        if set is not None:
            self.setters[name] = set
        if labels is not None:
            self.labels[name] = list(labels)
        return self._scan.get(name, self.scans[name][0])

    # -- items
    def _own(self, line):
        if self.setup is None:
            self.setup = line.setup
        if line.setup is not self.setup:
            raise ProgramError('%s belongs to another setup than the rest of this program' % line.name)

    def _meet(self, d):
        """Sweeps made by sweep(...) join the program where they are first used."""
        for v in d.values():
            if isinstance(v, Swept) and v.sweep not in self.sweeps and v.sweep.inner is None:
                self._new_name(v.sweep.name)
                if len(self.sweeps) == 2:
                    raise ProgramError('two sweeps at most run on the board')
                self.sweeps.append(v.sweep)
            elif isinstance(v, Pulse):
                self._meet(v.k)
            elif isinstance(v, Measurement):
                self._meet(v.change)
            elif isinstance(v, list) and v and isinstance(v[0], Pulse):
                self._meet(dict(enumerate(v)))

    def _add(self, **d):
        self._meet(d)
        if self._series and d['kind'] in ('pulse', 'measure', 'until', 'train', 'trigger', 'raw'):
            self._between()
        if self._if is not None:
            if d['kind'] not in ('pulse', 'wait', 'sync') or d['kind'] == 'wait' and d['line'] is None:
                raise ProgramError('inside p.if_ there are pulses, waits of one line (q1.wait(t)) and syncs; not: %s' % _say(d))
            d['on'] = self._if
        self.items.append(d)

    def _between(self):
        """In a series: everything so far has ended, and the gap. (Not before its first item.)"""
        x = self._series[-1]
        self.items.append(dict(kind='wait', line=None, t=x['gap']) if x['gap'] and x['any'] else dict(kind='sync', line=None, lines=()))
        x['any'] = True

    def play(self, line, pulse, **change):
        """The same as line.play(pulse, ..)."""
        self._own(line)
        p = self._made(line, pulse, change)
        self._add(kind='pulse', line=line, pulse=p, name=p.name or p.shape, made=(line, pulse, change))

    @staticmethod
    def _made(line, pulse, change):
        """The pulse as the setup has it now, with what this program changes."""
        p, change = line.pulse(pulse), dict(change)
        add, detune = change.pop('phase', None), change.pop('detune', None)
        if change:
            p = p.but(**change)
        if add is not None:
            p = p.but(phase=add + (p.phase or 0) if p.phase else add)
        if p.gain is None:
            raise ProgramError('the pulse on %s has no gain: give gain=, or calibrate it' % line.name)
        if p.freq is None:
            if line.freq is None:
                raise ProgramError('%s has no frequency: give freq=, or set %s.freq' % (line.name, line.name))
            p = p.but(freq=line.freq)
        if detune is not None:
            p = p.but(freq=p.freq + detune)
        return p

    def _renew(self):
        """Calibrated values are those of the setup when the program is compiled, not when it was written."""
        for d in self.items:
            if d['kind'] == 'pulse' and d.get('made'):
                d['pulse'] = self._made(*d['made'])
            elif d['kind'] == 'behind' and d.get('made'):
                d['pulse'] = d['pulse'].but(freq=d['line'].freq)
            elif d['kind'] == 'until':
                d['plays'] = [[self._made(*x) for x in e] for e in d['made']]
            elif d['kind'] == 'train' and d.get('made'):
                d['plays'] = [self._calibrated(*x) for x in d['made']]

    @staticmethod
    def _calibrated(line, x):
        p = line.pulse(x.name if isinstance(x, Pulse) and x.name and line.pulses.get(x.name) is x else x)
        return p.but(freq=line.freq) if p.freq is None else p

    def turn(self, line, angle):
        """What ``line`` plays from here on is turned by ``angle`` degrees more."""
        self._own(line)
        if self._if is not None:
            raise ProgramError('a turn inside p.if_ is not made: the phases are worked out before the program runs')
        self._add(kind='turn', line=line, angle=angle)

    def phase_steps(self, steps):
        """From here on every pulse of b turns a by so many degrees, {('s4', 's5'): 2.0}: what a swap does to the phase of the other modes. Also in trains."""
        for a, b in steps:
            pick(a, {**self.setup.lines, **self.setup.qubits} if self.setup else {a: 0}, 'line'), pick(b, {**self.setup.lines, **self.setup.qubits} if self.setup else {b: 0}, 'line')
        self._add(kind='steps', line=None, steps=dict(steps))

    def wait(self, t, line=None):
        """All lines: when everything so far has ended, nothing for ``t`` us. With a line (``q1.wait(t)``) only that one waits."""
        if min(ends(t)) < 0:
            raise ProgramError('wait(%r): a time below 0' % (t,))
        if line is not None:
            self._own(line)
        self._add(kind='wait', t=t, line=line)

    def sync(self, *lines):
        """What follows starts when everything so far has ended: on all lines, or on the ones given (a qubit counts with its readout)."""
        for x in lines:
            if not isinstance(x, Line):
                raise ProgramError('p.sync takes lines (q1, s4) or nothing, not %r; to wait as well: p.wait(t)' % (x,))
            self._own(x)
        self._add(kind='sync', line=None, lines=lines)

    def measure(self, line, name=None, readout=None, **change):
        """The same as q1.measure(..). Gives the measurement, whose ``.excited`` p.if_ takes."""
        m = self._reading(line, name, readout, change)
        self._add(kind='measure', line=line, m=m)
        return m

    def _reading(self, line, name, readout, change):
        self._own(line)
        if self._if is not None:
            raise ProgramError('measure after the "with" block, not inside it')
        bad = set(change) - CHANGE
        if bad:
            raise ProgramError('measure takes %s; %s belong%s to the setup (%s.readout)' % (', '.join('%s=' % x for x in sorted(CHANGE)), ', '.join(sorted(bad)), '' if len(bad) > 1 else 's', line.name))
        change.update({k: f(change[k]) for k, f in (('segments', _segments), ('weights', _weights)) if k in change})
        line.reads(readout)
        return Measurement(line, name, change, readout)

    def _until(self, line, pulses, readout, until, clear, change):
        """q1.reset(until=..)"""
        if self._if is not None:
            raise ProgramError('reset(until=..) does not go inside p.if_ or p.else_: nobody knows how long it takes')
        if sum(d['kind'] == 'behind' for d in self.items) > sum(d['kind'] == 'release' for d in self.items):
            raise ProgramError('reset(until=..) does not go inside p.behind: nobody knows how long it takes, so nothing can play behind it')
        if isinstance(until, bool) or not isinstance(until, (int, np.integer)) or not 1 <= until <= 64:
            raise ProgramError('reset(until=%r): the most rounds it may take, 1 to 64' % (until,))
        made = [[(line, y, {}) for y in ([x] if isinstance(x, (str, Pulse)) else x)] for x in pulses]
        if not made:
            raise ProgramError('reset: pulses= is empty')
        m = self._reading(line, None, readout, dict(change))
        m.decides = m.hidden = True
        d = dict(kind='until', line=line, m=m, rounds=int(until), clear=clear, made=made, plays=[[self._made(*x) for x in e] for e in made])
        if 'trace' in change or any(isinstance(v, Swept) for v in [clear, *m.change.values(), *(v for e in d['plays'] for x in e for v in x.k.values())]):
            raise ProgramError('reset(until=..) takes no trace and no sweep: p.scan(..) in an @experiment goes through values of anything in it')
        self._add(**d)

    def trigger(self, out, length, pins=None, at=0.0):
        """Raise pins of a trigger output for ``length`` us. A trigger output is a line of its own: it starts when its last one has ended, or at the last sync (``at`` us later or, below 0, earlier)."""
        self._add(kind='trigger', line=None, out=out, length=length, pins=pins, at=at)

    def train(self, pulses, cycles, slot, phase_steps=None, name='train'):
        """Pulses in turn on one tone, one per ``slot`` us, the whole list ``cycles`` times: [(s4, 'swap'), (s5, 'swap')]. Any length; the board repeats it.
        phase_steps {('s4', 's5'): deg}: what each pulse of s5 adds to the phase of every later pulse of s4. Given here they end with the
        train; p.phase_steps(..) holds for everything that follows, trains too."""
        plays, lines, pulses = [], [], list(pulses)
        for line, x in list(pulses):
            self._own(line)
            pulses[len(plays)] = (line, x.name if isinstance(x, Pulse) and x.name and line.pulses.get(x.name) is x else x)
            plays.append(self._calibrated(line, x))
            lines.append(line)
        if len({x.tone for x in lines}) != 1:
            raise ProgramError('the pulses of a train share one tone; these are on %s. Write one train per tone: they play at the same time' % ', '.join(sorted({x.tone for x in lines})))
        names = [x.name for x in lines]
        for a, b in phase_steps or {}:
            pick(a, dict.fromkeys(names), 'line in this train'), pick(b, dict.fromkeys(names), 'line in this train')
        kinds = list(dict.fromkeys((n, repr(p)) for n, p in zip(names, plays)))  # one entry per different pulse; a line may have several
        which = [kinds.index((n, repr(p))) for n, p in zip(names, plays)]
        self._add(kind='train', line=lines[0], name=name, uniq=[k[0] for k in kinds], order=which, plays=[plays[which.index(k)] for k in range(len(kinds))], cycles=cycles, slot=slot, made=[pulses[which.index(k)] for k in range(len(kinds))],
                  steps=None if phase_steps is None else dict(phase_steps))

    def add(self, x):
        """A piece of program, here: a one-line program, a pulse (q1.pi), a function of p, a list of these, or None (nothing).
        Inside "with Program()" q1.reset() plays where it is written, so there a list has functions instead: p.add([f, lambda p: q1.reset()])."""
        flat = lambda y: [v for z in y for v in flat(z)] if isinstance(y, (list, tuple)) else [] if y is None else [y]      # noqa: E731
        xs, played = flat([x]), lambda y: isinstance(y, Chain) and y._live is not None and y._at is not None                 # noqa: E731
        n = next((k for k, y in enumerate(xs) if not played(y)), len(xs))        # those at the front are where they belong, if nothing came after them
        if any(map(played, xs[n:])) or n and (xs[n - 1]._live is not self or xs[n - 1]._at != len(self.items)):
            raise ProgramError('p.add got a one-line program that has played already: inside "with Program()" and @experiment q1.reset() plays where it is written, here before '
                               'something that should come first. Write the steps one after the other, or give a function: p.add([f, lambda p: q1.reset()])')
        if isinstance(x, Chain):
            x._into(self)
        elif isinstance(x, Pulse):
            x()
        elif isinstance(x, (list, tuple)):
            for y in x:
                self.add(y)
        elif callable(x):
            x(self)
        elif x is not None:
            raise ProgramError('p.add takes a one-line program, a pulse, a function of p, a list of these or None, not %r' % (x,))

    def behind(self, line, gain, freq=None, rise=None, guard=0.0, phase=0.0):
        """with p.behind(M1, gain=0.05, freq=4990): a drive that is on for as long as the block lasts, and ``guard`` more. Syncs, waits and series in the
        block leave it out. rise: with Gaussian ramps of this sigma. The block may hold the last measurement."""
        return _Behind(self, line, gain, freq, rise, guard, phase)

    def raw(self, **item):
        """One item of the low-level description (qick.qick2.seq), as it is."""
        self._add(kind='raw', line=None, item=item)

    # -- blocks
    def series(self, gap=0.0):
        """with p.series(): one after the other in here, on whatever line: a sync before each item and at the end. gap: this much between them (us)."""
        return _Series(self, gap)

    def else_(self):
        """with p.else_(): right after p.if_(..): what plays instead, in the same place. What follows starts after the longer of the two."""
        return _Else(self)

    def if_(self, cond):
        """with p.if_(m.excited): pulses that play only when that measurement found the qubit excited; ``~m.excited``: only when not. They start when the
        outcome is known, at the earliest, and take their time either way, so nothing after them moves."""
        return _If(self, cond)

    # -- the description
    def description(self, shots=1000, rounds=1, keep_shots=False):
        """The low-level description of this program (a dict; qick.qick2.seq compiles it)."""
        return _Lower(self).desc(shots, rounds, keep_shots)

    def plan(self, shots=1):
        """Compiled for the setup's image: everything that can be refused is refused here."""
        from .. import seq
        from .runners import player_cfg
        try:
            return seq.Plan(self.setup.desc, self.description(shots), player_cfg(self.setup.desc))
        except ProgramError:
            raise
        except ValueError as e:
            raise ProgramError(str(e)) from e

    def at_once(self, plan=None):
        """Qubits that are driven while they are read, at some point of the sweep: {name: us}. Usually a forgotten sync."""
        plan, out = plan or self.plan(), {}
        q = next(d['line'] for d in self.items if d['kind'] == 'measure')
        if q.tone in (None, q.readout.get('tone')):
            return out
        t, read = plan.c.tone(q.tone)['index'], plan.c.read['index']
        for r in (plan.rows[0], plan.rows[-1]):
            a, b = ([(m[1], m[1] + m[2]) for m in r['marks'] if m[0] == i and (i == t or m[3].startswith('ro'))] for i in (t, read))
            b += [(max([w['t']] + [y[1] for y in b if y[0] <= w['t'] <= y[1]]), w['t'] + w['length']) for w in r['wins']]      # and the rest of each window, after its pulse
            n = sum(max(0, min(x[1], y[1]) - max(x[0], y[0])) for x in a for y in b)
            if n:
                out[q.name] = max(out.get(q.name, 0), n / plan.c.g)
        return out

    def warn(self, plan=None):
        import warnings
        for name, t in self.at_once(plan).items():
            warnings.warn('%s is driven during its readout for %.3g us. If that is not meant, put p.sync() (in one line: .sync()) before measure()' % (name, t), stacklevel=3)

    def draw(self, **k):
        """A picture of what plays, a lane per tone. at=0: the first point of the sweep, 1 (default): the last."""
        from .draw import draw
        self.warn()
        return draw(self, **k)

    def times(self, at=1.0):
        """The timetable: every pulse with its start, end, gain, phase and frequency, from the compiled program. at: which point of the sweep, 0 to 1."""
        from .times import times
        plan = self.plan()
        self.warn(plan)
        return times(self, at)

    def experiment(self, name='program', show=None, fit=None):
        """This program as an experiment: with what to show while it runs, and a fit."""
        from .results import Inline
        return Inline(self, name, show, fit, self.relax)

    def run(self, shots=1000, show=None, fit=None, **k):
        """On the setup's board; gives a Result."""
        return self.experiment(show=show, fit=fit).run(shots, **k)

    def simulate(self, shots=1000, show=None, fit=None, **k):
        """The same with a simulated qubit, no board."""
        return self.experiment(show=show, fit=fit).simulate(shots, **k)

    def program(self, relax=None):
        return self

    @property
    def _line(self):
        return next((d['line'] for d in reversed(self.items) if d['kind'] == 'measure'), None) or next((d['line'] for d in self.items if d.get('line')), None)

    def __str__(self):
        self._renew()
        out = []
        for s in self.sweeps:
            out.append('sweep %s: %g to %g, %d points' % (s.name, s.start, s.stop, s.points))
        for d in self.items:
            out.append(_say(d))
        return '\n'.join(out)


def _say(d, pad=''):
    k = d['kind']
    if 'on' in d:
        pad += 'if %s %s: ' % (d['on'].m.name or d['on'].m.line.name, 'excited' if d['on'].value else 'not excited')
    if k == 'pulse':
        return pad + '%s: %s %r' % (d['line'].name, d['name'], d['pulse'])
    if k == 'wait':
        return pad + '%swait %s us' % (d['line'].name + ': ' if d['line'] else '', d['t'] if isinstance(d['t'], Swept) else '%g' % d['t'])
    if k == 'measure':
        return pad + '%s: measure' % d['line'].name + (' (%s)' % d['m'].name if d['m'].name else '') + (' with readout %s' % d['m'].readout if d['m'].readout else '')
    if k == 'until':
        return pad + '%s: reset until clearly g, at most %d rounds' % (d['line'].name, d['rounds']) + (' with readout %s' % d['m'].readout if d['m'].readout else '') + (
            '' if len(d['plays']) == 1 and d['made'][0][0][1:2] == ('pi',) and len(d['made'][0]) == 1 else ', with %s' % ' | '.join(' '.join(x.name or x.shape for x in e) or 'nothing' for e in d['plays']))
    if k == 'train':
        return pad + '%s: train %s, %s times, one pulse every %s us' % (d['line'].tone, ' '.join(d['uniq'][i] for i in d['order']), d['cycles'], d['slot'])
    if k in ('either', 'else', 'end'):
        return {'either': 'either', 'else': 'or', 'end': 'end of either/or'}[k]
    if k == 'behind':
        return pad + '%s on, behind what follows: %r' % (d['line'].name, {a: d['pulse'].k[a] for a in ('gain', 'freq', 'sigma') if a in d['pulse'].k})
    if k == 'release':
        return 'off again'
    if k == 'turn':
        return pad + '%s: from here on turned by %s deg' % (d['line'].name, d['angle'] if isinstance(d['angle'], Swept) else '%g' % d['angle'])
    if k == 'steps':
        return pad + 'phase steps %s' % d['steps']
    if k == 'sync':
        return pad + 'sync' + (' ' + ', '.join(x.name for x in d['lines']) if d['lines'] else '')
    if k == 'trigger':
        return pad + 'trigger %s for %s us' % (d['out'], d['length'])
    return pad + 'raw %s' % d['item']


class _If:
    def __init__(self, p, cond):
        self.p, self.cond = p, cond

    def __enter__(self):
        if not isinstance(self.cond, Excited):
            raise ProgramError('p.if_ takes the outcome of a measurement: m = q1.measure(), then p.if_(m.excited) or p.if_(~m.excited)')
        if self.p._if is not None:
            raise ProgramError('p.if_ inside p.if_ is not made yet')
        if not any(d.get('m') is self.cond.m for d in self.p.items):
            raise ProgramError('p.if_ takes a measurement of this program')
        self.cond.m.decides = True
        self.p._if, self.at = self.cond, len(self.p.items)

    def __exit__(self, *e):
        self.p._if, self.p._last_if = None, (self.cond, self.at, len(self.p.items))


class _Behind:
    def __init__(self, p, line, gain, freq, rise, guard, phase):
        p._own(line)
        if freq is None and line.freq is None:
            raise ProgramError('%s has no frequency: give freq=' % line.name)
        k = dict(gain=gain, freq=line.freq if freq is None else freq, phase=phase)
        self.p, self.line, self.guard, self.follow = p, line, guard, freq is None
        self.pulse = const(1.0, **k) if rise is None else flat_top(100.0, sigma=rise, **k)

    def __enter__(self):
        if self.p._if is not None or any(d['kind'] == 'behind' and d['line'].tone == self.line.tone for d in self.p.items[-1:]):
            raise ProgramError('p.behind does not go inside p.if_')
        self.p._add(kind='behind', line=self.line, pulse=self.pulse, guard=self.guard, name='behind', made=self.follow)

    def __exit__(self, *e):
        self.p.items.append(dict(kind='release', line=None))


class _Else:
    def __init__(self, p):
        self.p = p

    def __enter__(self):
        cond, at, end = self.p._last_if or (None, 0, -1)
        if self.p._if is not None or end != len(self.p.items):
            raise ProgramError('p.else_() comes right after its "with p.if_(..):" block')
        self.p.items.append(dict(kind='else', line=None))
        self.p.items.insert(at, dict(kind='either', line=None))
        self.p._if, self.p._last_if = ~cond, None

    def __exit__(self, *e):
        self.p._if = None
        self.p.items.append(dict(kind='end', line=None))


class _Series:
    def __init__(self, p, gap):
        self.p, self.gap = p, gap

    def __enter__(self):
        self.p._series.append(dict(gap=self.gap, any=False))

    def __exit__(self, *e):
        if self.p._series.pop()['any']:
            self.p.items.append(dict(kind='sync', line=None, lines=()))


class _Lower:
    """A program's items as the description of qick.qick2.seq."""

    def __init__(self, p):
        p._renew()
        self.p, self.names, self.axis, self.seq, self.used, self.turned, self.steps = p, {}, {}, [], set(), {}, {}
        self.g = p.setup.desc['clocks']['G_MHz'] if p.setup else None

    def plain(self, x):
        """A value as the description writes it."""
        if isinstance(x, Swept):
            if x.sweep not in self.p.sweeps:
                raise ProgramError('sweep %r was made in another program' % x.sweep.name)
            return {'sweep2' if self.p.sweeps.index(x.sweep) else 'sweep': list(x.ends)}
        return float(x)

    def use(self, x, ref=None):
        """Note where a sweep is used: the axis is read back from what was played there."""
        if isinstance(x, Swept):
            v = self.plain(x)
            self.used.add(x.sweep)
            if ref and x.k and 'sweep' in v:
                rank = ['time', 'cycles', 'length', 'freq', 'gain', 'phase'].index('time' if ref[0] == 'time' else ref[2])
                if self.axis.get('rank', 9) > rank:
                    self.axis = dict(rank=rank, x=ref, k=x.k, c=x.c)
        return None if x is None else self.plain(x)

    def after(self, name, times=1, steps=None):
        """A pulse of ``name`` was played so often: the others turn."""
        for (a, b), x in (self.steps if steps is None else steps).items():
            if b == name and x:
                self.turned[a] = times * x + self.turned.get(a, 0.0)

    def pulse(self, d, **more):
        p, line = d['pulse'], d['line']
        if line.name in self.turned:
            p = p.but(phase=self.turned[line.name] + (0 if p.phase is None else p.phase))
        self.after(line.name)
        it = dict(type='pulse', gen=line.tone, style=p.shape, phase=0.0)
        base, n = '%s.%s' % (line.name, d['name']), 1
        for k, v in p.k.items():
            it[k] = v
        it = {k: (self.plain(v) if isinstance(v, Swept) else v) for k, v in it.items()}
        if 'drag' in it:
            it['drag'] = it['drag'] * 1e3                                        # us -> ns
        name = base
        while name in self.names and self.names[name] != it:
            n += 1
            name = '%s#%d' % (base, n)
        if name in self.names:
            return dict(type='pulse', same_as=name, **more)
        self.names[name] = it
        for k in ('freq', 'gain', 'length', 'phase'):
            self.use(p.k.get(k), ['pulse', name, k])
        return dict(it, name=name, **more)

    def train(self, d, n, **more):
        pulses, steps = [], self.steps if d['steps'] is None else d['steps']
        for line, p in zip(d['uniq'], d['plays']):
            if line in self.turned:
                p = p.but(phase=self.turned[line] + (0 if p.phase is None else p.phase))
            it = dict(style=p.shape, phase=0.0, **p.k) if 'phase' not in p.k else dict(style=p.shape, **p.k)
            if 'drag' in it:
                it['drag'] = it['drag'] * 1e3
            for v in p.k.values():
                self.use(v)
            pulses.append({k: self.plain(v) if isinstance(v, Swept) else v for k, v in it.items()})
        name = d['name'] if not n else '%s%d' % (d['name'], n + 1)
        for k in ('cycles', 'slot'):
            self.use(d[k], ['pulse', name, k] if k == 'cycles' else None)
        for b in d['order'] if d['steps'] is None else ():                       # what is left of the phase steps after the train
            self.after(d['uniq'][b], d['cycles'])
        matrix = [[float(steps.get((a, b), 0.0)) for b in d['uniq']] for a in d['uniq']]
        have = (next(t for t in self.p.setup.desc['tones'] if t['name'] == d['line'].tone).get('player') or {}).get('params') or {}
        if len(pulses) > (int(have.get('NFRAMES', 8)) if have.get('FRAMES') else 0):
            more['keep'] = 'table'                                               # more pulses than the tone has phase frames: worked out beforehand
        return dict(type='train', name=name, gen=d['line'].tone, pulses=pulses, order=d['order'], matrix=matrix, cycles=self.plain(d['cycles']), slot=self.plain(d['slot']), **more)

    def ro(self, m):
        """The low-level settings of a measurement, its changes as they were given (also sweeps)."""
        line, r, change = m.line, m.settings, {k: v for k, v in m.change.items() if k not in ('trace', 'threshold')}
        miss = [k for k in ('tone', 'input', 'freq', 'gain', 'length') if r.get(k) is None and change.get(k) is None]
        if miss:
            raise ProgramError("%s.readout lacks %s: setup.set('%s.readout', dict(tone=.., input=.., freq=.., gain=.., length=..)); setup.tones and setup.inputs say what there is" % (line.name, ', '.join(miss), line.name))
        d = dict(gen=r['tone'], ch=r['input'], freq=r.get('freq'), gain=r.get('gain'), length=r.get('length'), trig_offset=r.get('delay') or 0.0, pulse_length=r.get('pulse_length'),
                 phase=float(r.get('phase') or 0.0), segments=r.get('segments'), weights=r.get('weights'))
        d.update({{'delay': 'trig_offset'}.get(k, k): v for k, v in change.items()})
        if {'length', 'pulse_length'} & set(change) and 'segments' not in change:
            d['segments'] = d['segments'] if 'pulse_length' not in change else None
        if 'length' in change and 'weights' not in change or m.change.get('trace'):
            d['weights'] = None                                                  # made for another window
        if d['pulse_length'] is None:
            d['pulse_length'] = d['length']
        return {k: float(v) if k in ('length', 'trig_offset', 'pulse_length') and not isinstance(v, Swept) else v for k, v in d.items()}

    @staticmethod
    def threshold(m):
        if m.threshold is None:
            raise ProgramError('%s has no threshold, so the board cannot tell excited from not: run readout_levels(%s%s) first and apply it'
                               % (m.line.name, m.line.name, ', readout=%r' % m.readout if m.readout else ''))
        return m.threshold

    def until(self, d, own):
        m, thr, clear, name = d['m'], self.threshold(d['m']), d['clear'], d['line'].name
        if clear is None:
            if m.levels is None:
                raise ProgramError('%s: reset(until=..) has to know what is clearly g: run readout_levels(%s%s) first and apply it, or give clear= (the signal below which it is)%s'
                                   % (name, name, ', readout=%r' % m.readout if m.readout else '', ' (the levels are not those of a changed readout)' if m.settings.get('levels') else ''))
            clear = m.levels[0].real
        if clear > thr:
            raise ProgramError('%s: reset(until=..) with clear = %g above the threshold %g: below clear is clearly g, from the threshold on excited' % (name, clear, thr))
        if any(b == name and x for (_, b), x in self.steps.items()):
            raise ProgramError('%s: reset(until=..) after phase steps of %s: nobody knows how many of its pulses play. Put the reset before p.phase_steps' % (name, name))
        return dict(type='until', rounds=d['rounds'], clear=float(clear), threshold=float(thr), settle=float(m.settings.get('ringdown', 0.5)),
                    pulses=[[self.pulse(dict(line=d['line'], pulse=x, name=x.name or x.shape)) for x in e] for e in d['plays']], **own)

    def desc(self, shots, rounds, keep):
        p = self.p
        if not p.items:
            raise ProgramError('the program is empty')
        items = list(p.items)
        while len(items) > 1 and items[-1]['kind'] in ('sync', 'release'):                    # (the end of a series)
            items.pop()
        last = max([k for k, d in enumerate(items) if d['kind'] == 'measure'], default=None)
        late = items[-1] if last is None else next((d for d in items[last + 1:] if d['kind'] in ('sync', 'wait', 'until') or 'on' in d), None)
        if late is not None:
            raise ProgramError('the program must end with a measurement: nothing after the last one would be seen (here: %s)' % _say(late))
        final = items[last]
        who = {(x['line'].readout.get('tone'), x['line'].readout.get('input')) for x in p.items if x['kind'] in READS}
        if len(who) > 1 or len({x['line'].name for x in p.items if x['kind'] in READS}) > 1:
            raise ProgramError('one program reads one qubit for now (this one measures %s). Drive as many as you like, and run it once per qubit that is read'
                               % ' and '.join(sorted({x['line'].name for x in p.items if x['kind'] in READS})))
        ntrain, nm, nw, decided, base = 0, 0, 0, {}, self.ro(final['m'])
        same = lambda a, b: a is b or not isinstance(a, Swept) and not isinstance(b, Swept) and a == b      # noqa: E731
        for d in items[:last] + items[last + 1:]:                            # (what follows the last one without a sync plays beside it)
            k, on = d['kind'], {}
            if 'on' in d and k != 'sync':
                on = {'if': [decided[id(d['on'].m)], int(d['on'].value)]}
            if k == 'pulse':
                self.seq.append(self.pulse(d, **on))
            elif k == 'wait':
                nw += 1
                self.seq.append(dict(type='delay', t=self.use(d['t'], ['time', 'wait%d' % nw]), tag='wait%d' % nw, **({'gen': d['line'].tone} if d['line'] else {}), **on))
            elif k == 'measure':
                m, more = d['m'], {}
                if m.decides:
                    r, thr = m.settings, self.threshold(m)
                    decided[id(m)] = 'm%d' % nm
                    more = dict(name='m%d' % nm, threshold=float(thr), settle=float(r.get('ringdown', 0.5)))
                if m.change.get('trace'):
                    raise ProgramError('trace= is for the last measurement of a program')
                own = {a: self.use(b, ['measure', nm, a] if a in ('freq', 'gain', 'pulse_length') else None) if isinstance(b, Swept) else False if b is None else b
                       for a, b in self.ro(m).items() if a not in ('gen', 'ch') and not same(b, base[a])}
                self.seq.append(dict(type='measure', **own, **more))
                nm += 1
            elif k == 'until':
                self.seq.append(self.until(d, {a: False if b is None else b for a, b in self.ro(d['m']).items() if a not in ('gen', 'ch') and not same(b, base[a])}))
            elif k == 'train':
                self.seq.append(self.train(d, ntrain))
                ntrain += 1
            elif k == 'behind':
                it = {a: b for a, b in self.pulse(dict(d, name='behind%d' % len(self.seq))).items() if a != 'length'}
                self.seq.append(dict(type='behind', pulse=it, guard=float(d['guard'])))
            elif k == 'turn':
                self.turned[d['line'].name] = d['angle'] + self.turned.get(d['line'].name, 0.0)
            elif k == 'steps':
                self.steps = d['steps']
            elif k in ('either', 'else', 'end', 'release'):
                self.seq.append(dict(type=k))
            elif k == 'sync':
                tones = [t for x in d['lines'] for t in (x.tone, x.readout.get('tone') if isinstance(x, Qubit) else None) if t]
                self.seq.append(dict(type='sync', **(dict(gens=list(dict.fromkeys(tones))) if tones else {})))
            elif k == 'trigger':
                it = dict(type='trigger', out=d['out'], length=self.use(d['length']), at=self.use(d['at']))
                self.seq.append(dict(it, **({} if d['pins'] is None else dict(pins=d['pins']))))
            else:
                self.seq.append(dict(d['item']))
        ro = {a: self.use(b, ['pulse', 'ro', {'pulse_length': 'length'}.get(a, a)] if a in ('freq', 'gain', 'pulse_length') and a in final['m'].change else None) if isinstance(b, Swept) else b
              for a, b in base.items() if b is not None}
        idle = [s.name for s in p.sweeps if s not in self.used]
        if idle:
            raise ProgramError('sweep %s is not used by anything' % ', '.join(idle))
        line, relax = final['line'], p.relax
        if relax is None:
            if next((d['m'].decides for d in p.items if d['kind'] != 'sync' and d.get('m')), False) and next(d for d in p.items if d['kind'] != 'sync')['kind'] in READS:
                relax = 5.0
            elif line.T1:
                relax = 5.0 * line.T1
            else:
                raise ProgramError('how long between shots? %s has no T1 yet: give relax= (us), or set %s.T1' % (line.name, line.name))
        c = dict(clocks=True, ro=ro, seq=self.seq, reps=max(1, int(round(shots / rounds))), rounds=int(rounds), relax=float(relax))
        if p.setup.offsets:
            c['offsets'] = dict(p.setup.offsets)
        for s, k in zip(p.sweeps, ('steps', 'steps2')):
            c[k] = s.points
        if self.axis:
            c['x'] = self.axis['x']
        if keep or len(p.sweeps) == 2:
            c['shots'] = True
        if final['m'].change.get('trace'):
            if p.sweeps or keep:
                raise ProgramError('a trace is the average signal against time: no p.sweep and no single shots with it (p.scan is fine)')
            c['decimated'] = True
        return c

    def played_axis(self, x):
        """A sweep's own values from what was played ('x' of the result)."""
        return (np.asarray(x, float) - self.axis['c']) / self.axis['k']
