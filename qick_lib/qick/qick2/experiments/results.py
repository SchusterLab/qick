"""Experiments: a program with what to show while it runs and how to read the answer, and the results they give.

    @experiment(show='population')
    def rabi(p, q, top=0.2, points=41):
        g = p.sweep('gain', 0, top, points)
        q.play('pi', gain=g)
        q.measure()

    @rabi.analysis
    def _(r):
        r.fit('cosine')
        r.propose('pi.gain', r.fit.half_period)

    e = rabi(setup.q1, top=0.15)      # nothing runs yet
    e.draw(); e.simulate(); r = e.run(shots=2000)
    r.x, r.population, r.fit.half_period; r.plot(); r.apply()"""
import copy
import datetime
import functools
import inspect
import itertools
import json
import os
import sys

import numpy as np

from .core import ends, pick, Line, Program, ProgramError, Pulse, Readout, Setup, _Lower, _say
from .fits import Fit, Resonance, Values, number
from .runners import Simulator

SHOW = {'population': 'excited population (needs the readout levels)', 'projected': 'along the direction in which the points differ most', 'amplitude': '|I + iQ|',
        'phase': 'phase, its straight line removed (degrees)', 'quadratures': 'I and Q', 'shots': 'single shots in the I, Q plane'}


class Experiment:
    """Made by @experiment. Called with a qubit and settings, it gives a ``Ready`` one."""

    def __init__(self, f, show='auto', shots=1000, keep_shots=False, unit=None, curves=False):
        functools.update_wrapper(self, f)
        if show != 'auto' and show not in SHOW:
            raise ProgramError('show=%r: one of %s' % (show, ', '.join(SHOW)))
        self.f, self.show, self.shots, self.keep_shots, self.unit, self.analyse = f, show, shots, keep_shots, unit or {}, None
        self.curves = curves                                                     # two axes are drawn as curves, not as a map
        p = list(inspect.signature(f).parameters)
        self.__signature__ = inspect.signature(f).replace(parameters=list(inspect.signature(f).parameters.values())[1:])
        if not p:
            raise ProgramError('%s(p, q, ...): the first argument is the program' % f.__name__)

    def analysis(self, f):
        """Decorator: what to make of the result. It may return more values (a dict); ``NAME_err`` is the error of NAME."""
        self.analyse = f
        return f

    def __call__(self, *a, **k):
        relax = k.pop('relax', None)
        b = self.__signature__.bind(*a, **k)
        b.apply_defaults()
        return Ready(self, b, relax)


def experiment(f=None, **k):
    return Experiment(f) if f is not None else lambda f: Experiment(f, **k)


def _differs(sent, now):
    """The first differences between the programs of a run and ours, as text; how many shots there were does not matter."""
    found = []

    def look(a, b, path):
        if isinstance(a, dict) and isinstance(b, dict):
            for k in dict.fromkeys([*a, *b]):
                if path or k not in ('reps', 'rounds', 'shots', 'relax'):
                    look(a.get(k), b.get(k), path + [str(k)])
        elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
            for k, (x, y) in enumerate(zip(a, b)):
                look(x, y, path + [str(k)])
        elif not (a == b or isinstance(a, (int, float)) and isinstance(b, (int, float)) and abs(a - b) <= 1e-9 * max(abs(a), abs(b))):
            short = lambda z: z if isinstance(z, (int, float, str, type(None))) else '(..)'      # noqa: E731
            found.append('%s was %s, is %s' % ('.'.join(path), short(a), short(b)))
    for a, b in zip(sent or [], json.loads(json.dumps(now))):
        look(a, b, [])
    return ', '.join(list(dict.fromkeys(found))[:3])


class Ready:
    """An experiment with its settings: ``draw``, ``simulate``, ``run``, ``print(...)``."""

    def __init__(self, kind, bound, relax=None):
        self.kind, self.bound, self.relax = kind, bound, relax
        self.name, self.settings = kind.__name__, dict(bound.arguments)
        self.setup = next((v.setup for v in self._lines()), None)
        if self.setup is None:
            raise ProgramError('%s: give it a qubit, e.g. %s(setup.q1)' % (self.name, self.name))
        self.line = next(self._lines())

    def _lines(self):
        for v in self.bound.arguments.values():
            for x in v if isinstance(v, (list, tuple)) else [v]:
                if isinstance(x, Line):
                    yield x

    def program(self, **scan):
        """The program at one value of each scan (the first, unless given)."""
        p = Program(self.setup, relax=self.relax, scan=scan)
        with p:
            self.kind.f(p, *self.bound.args, **self.bound.kwargs)
        return p

    def programs(self):
        """[(scan values, program), ..]: one per combination of scanned values."""
        first = self.program()
        names = list(first.scans)
        if not names:
            return [({}, first)]
        return [(dict(zip(names, v)), self.program(**dict(zip(names, v)))) for v in itertools.product(*first.scans.values())]

    def description(self, **k):
        """The low-level descriptions, one per program."""
        return [p.description(**k) for _, p in self.programs()]

    def draw(self, **k):
        """A picture of what plays (at=0..1: where in the sweep), at one value of each scan: e.draw(N=4)."""
        scan = {a: k.pop(a) for a in list(k) if a in self.program().scans}
        return self.program(**scan).draw(title=k.pop('title', self.name), unit=self.kind.unit, **k)

    def times(self, at=1.0, **scan):
        """The timetable (Program.times), at one value of each scan: e.times(N=4)."""
        return self.program(**scan).times(at)

    def seconds(self, shots=None):
        """About how long the board takes: what it plays, and the time around each of its runs (a run holds 1000 readout windows)."""
        from ..seq import EXTRA
        n = shots or self.kind.shots
        return sum(x.seconds(n) + EXTRA * x.runs(n) for x in (p.plan() for _, p in self.programs()))

    def __str__(self):
        p = self.program()
        return '%s on %s%s\n%s' % (self.name, self.line.name, ''.join('\nscan %s: %s' % (k, ', '.join(map(str, v[:12])) + (', ..' if len(v) > 12 else '')) for k, v in p.scans.items()), p)

    __repr__ = __str__

    def simulate(self, shots=None, **k):
        """The same on the emulator with a simulated qubit: no board needed. A setup calibrated on a board reads the simulated qubit with the calibration under
        simulated['readout'], made once: readout_levels(q).simulate().apply() on a copy, here done by itself."""
        if k.get('relax') is not None:
            return self._with(k.pop('relax')).simulate(shots, **k)
        self._unanswered(k.get('qubit', {}))
        on = Simulator(self.setup.image, dict({a: b for a, b in self.setup.simulated.items() if a.split(':')[0] != 'readout'}, **k.pop('qubit', {})))
        if self.setup._runner is None and not self.setup.board:                                            # the simulator is all there is: its calibration is the setup's
            return self.run(shots, on=on, **k)
        used = [d['m'] for d in self.program().items if d['kind'] == 'measure']
        q = used[-1].line
        mine, named = Readout(q.readout), {k: Readout(v, extra=['like']) for k, v in q.readouts.items()}
        try:
            for n in dict.fromkeys(m.readout for m in used):
                have_, key_ = 'readout' if n is None else 'readout:' + n, q.reads(n)
                if not (key_.get('levels') or key_.get('threshold') is not None) or self.name == 'readout_levels':
                    continue
                have = self.setup.simulated.get(have_)
                key = [key_.get(x) for x in ('freq', 'gain', 'length', 'pulse_length', 'delay', 'segments', 'weights')]
                have = have if have and (have['of'] + [None] * 7)[:7] == key else None
                if have is None:
                    from .library import readout_levels
                    q.readout.update(phase=0.0) if n is None else q.readouts[n].update(phase=0.0)
                    r = readout_levels(q, readout=n).run(300, on=on, live=False)
                    have = self.setup.simulated[have_] = dict(of=key, **{x: r.proposals['%s.%s.%s' % (q.name, 'readout' if n is None else 'readouts.' + n, x)] for x in ('phase', 'threshold', 'levels', 'clouds')})
                for to in [q.readout if n is None else q.readouts[n]]:
                    to.update({x: v for x, v in have.items() if x != 'of'})
            return self.run(shots, on=on, **k)
        finally:
            q.readout.clear()
            q.readout.update(mine)
            q.readouts.clear()
            q.readouts.update(named)

    def collect(self, run, on=None):
        """The result of a run that labdev keeps (its code or link), read and analysed again: of this experiment with the same settings. A job that was
        cancelled gives the values of the scan it had finished."""
        on, ps = on or self.setup.runner, self.programs()
        out = on.fetch(run, len(ps))
        n = next((k for k, o in enumerate(out) if o is None), len(out))
        if not n:
            raise ProgramError('run %s had finished nothing' % run)
        if n < len(ps):
            if len(ps[0][1].scans) != 1:                                         # an inner scan only ever whole
                inner = len(ps) // len(next(iter(ps[0][1].scans.values())))
                n -= n % inner
                if not n:
                    raise ProgramError('run %s had not finished one value of %s' % (run, next(iter(ps[0][1].scans))))
            else:
                inner = 1
            first = next(iter(ps[0][1].scans))
            for _, p in ps:
                p.scans[first] = p.scans[first][:n // inner]
                if first in p.labels:
                    p.labels[first] = p.labels[first][:n // inner]
        ps = ps[:n]
        low = [_Lower(p) for _, p in ps]
        now = [x.desc(self.kind.shots, 1, self.kind.keep_shots) for x in low]
        other = _differs(getattr(on, 'sent', lambda run: None)(run), now)
        if other:
            import warnings
            warnings.warn('run %s did not play what this experiment would play with the setup as it is now: %s. A phase it proposes, and populations, would be wrong: '
                          'read it with the settings and the setup of then' % (run, other), stacklevel=2)
        r = Result(self, ps, low, self.kind.shots)
        r._fill(out[:n])
        return r.analyse()

    def _says(self, p):
        """What runs, when nobody said what for: rabi on q1: gain 0 to 0.275, 41 points."""
        axes = ['%s %g to %g, %d points' % (s.name, s.start, s.stop, s.points) for s in p.sweeps] + ['%d values of %s' % (len(v), k) for k, v in p.scans.items()]
        return '%s on %s: %s' % (self.name.replace('_', ' ') if self.name != 'program' else 'QICK II program', self.line.name, '; '.join(axes) or ', '.join(dict.fromkeys(_say(d) for d in p.items if d['kind'] in ('pulse', 'train')))[:80] or 'single point')

    def _unanswered(self, qubit):
        """Say which lines the one simulated qubit takes no notice of."""
        import warnings
        q = dict(dict(f_q=3563.6, alpha=-200.0), **self.setup.simulated, **{})
        q.update(qubit)
        p, far = self.program(), {}
        for d in p.items:
            for line, x in [(d['line'], d['pulse'])] if d['kind'] in ('pulse', 'behind') else zip([d['line']] * len(d['plays']), d['plays']) if d['kind'] == 'train' else []:
                f = x.freq if x.k.get('freq') is not None else line.freq
                near = f is not None and any(min(ends(f)) - 30 < t < max(ends(f)) + 30 for t in (q['f_q'], q['f_q'] + q['alpha']))
                far.setdefault(line.name if d['kind'] != 'train' else line.tone, []).append(not near)
        names = [n for n, v in far.items() if all(v) and not n.endswith(' readout')]
        if names:
            warnings.warn('the simulator has one qubit, at %g MHz: it does not notice the pulses of %s. They are checked and take their time, but the result shows nothing of what they do'
                          % (q['f_q'], ', '.join(names)), stacklevel=3)

    def _with(self, relax):
        x = copy.copy(self)
        x.relax = relax
        return x

    def run(self, shots=None, rounds=None, live=True, on=None, keep_shots=None, title=None, relax=None):
        """Run it and analyse the result. title: what this run is for, in a few words ("T1 of q1 after the warm-up"): labdev asks that of every job and shows it in its lists. Without one it says what runs. live: show the average as it builds up (a function of a Result: call that instead). on: another runner than the setup's. relax: us between shots."""
        if relax is not None:
            return self._with(relax).run(shots, rounds, live, on, keep_shots, title)
        on = on or self.setup.runner
        if on is None:
            raise ProgramError('this setup has no board: use .simulate(), or give it one: setup.board = dict(setup=.., image=..)')
        shots = int(shots or self.kind.shots)
        keep = self.kind.keep_shots if keep_shots is None else keep_shots
        ps = self.programs()
        if rounds is None:
            rounds = 1 if not live or keep or len(ps) > 1 or len(ps[0][1].sweeps) == 2 else min(10, max(1, shots // 50))
        low = [_Lower(p) for _, p in ps]
        cfgs = [x.desc(shots, rounds, keep) for x in low]
        for (scan, p) in (ps[0], ps[-1]):                                        # refused here, in words, rather than on the board
            p.warn(p.plan())
        r = Result(self, ps, low, shots)
        show = live if callable(live) else Live() if live else None

        def on_round(k, done, n, iq):
            if show is not None:
                r._partial(k, iq, (k + done / n) / len(ps))
                show(r)
        if hasattr(on, 'title'):
            on.title = title or self._says(ps[0][1])
        setters = ps[0][1].setters
        if setters and not isinstance(on, Simulator):                            # instruments that move with a scan: one value after the other
            out, now = [], {}
            for k, (scan, _) in enumerate(ps):
                for n, f in setters.items():
                    if n not in now or now[n] != scan[n]:
                        f(scan[n])
                        now[n] = scan[n]
                out += on.run([cfgs[k]], lambda _, *a, k=k: on_round(k, *a))
            r._fill(out)
        else:
            r._fill(on.run(cfgs, on_round))
        r.analyse()
        if show is not None and hasattr(show, 'finish'):
            show.finish(r)
        return r


class Inline(Ready):
    """A program written in one line or in a ``with`` block, as an experiment."""

    def __init__(self, chain, name, show, fit, relax):
        if chain._line is None:
            raise ProgramError('the program is empty')
        k = Experiment(lambda p, q: None, show=show or 'auto')
        k.__name__ = name
        k.analyse = (lambda r: r.fit(fit) and None) if fit else None
        self.chain = chain
        super().__init__(k, k.__signature__.bind(chain._line), relax)

    def program(self, **scan):
        return self.chain.program(relax=self.relax)


class _Fitter:
    """r.fit('cosine') fits; afterwards r.fit.half_period are its values."""

    def __init__(self, r):
        self._r, self._last = r, None

    def __call__(self, model, x=None, y=None, **k):
        r = self._r
        if model == 'resonance':                                                 # of I and Q, not of what is shown
            self._last = Resonance(r.x if x is None else x, r.iq if y is None else y)
            self._last.y = np.abs(r.iq if y is None else y)
            return self._last
        y = r.signal if y is None else np.asarray(y)
        if y.ndim > 1 and x is None:
            raise ProgramError('fit takes one curve; this result has the axes %s: give x= and y=' % ', '.join(r.axes))
        self._last = Fit(model, r.x if x is None else x, y, **k)
        self._last.y = y
        return self._last

    def __bool__(self):
        return self._last is not None

    def __getattr__(self, a):
        if a.startswith('_'):
            raise AttributeError(a)
        if self._last is None:
            raise AttributeError('nothing has been fitted yet: r.fit("cosine")')
        return getattr(self._last, a)

    def __repr__(self):
        return repr(self._last) if self._last else 'no fit'


class Result:
    """What came back. ``axes`` {name: values}, ``x`` the last axis, ``iq`` complex averages in the order of the axes, ``signal`` (what ``show`` names),
    ``population``, ``shots`` if kept, ``values`` from the analysis and their errors in ``err``, ``proposals`` {setting: value} (may be empty), which ``apply()`` writes."""

    def __init__(self, ready, ps, low, shots):
        self.experiment, self.line, self.setup, self.n = ready.name, ready.line, ready.setup, shots
        self._ready, self._low, self.raw = ready, low, []
        self.settings = Values(ready.settings)                                   # what the experiment was called with: r.settings.pulse
        self.values, self.err, self.proposals, self.fit, self.time = Values(), Values(), {}, _Fitter(self), datetime.datetime.now().isoformat(timespec='seconds')
        p = ps[0][1]
        def axis(k, v):
            v = p.labels.get(k) or [x.name if isinstance(x, (Line, Pulse)) else x for x in v]
            return np.array(v) if all(isinstance(x, (int, float, complex, np.number)) for x in v) else np.array([x if isinstance(x, str) else str(x) for x in v], object)
        self._scan = {k: axis(k, v) for k, v in p.scans.items()}
        self._sweeps = {s.name: s.values for s in p.sweeps}
        self.axes = dict(self._scan, **self._sweeps)
        self._shape = tuple(len(v) for v in self._sweeps.values())
        self._trace = [d for d in p.items if d['kind'] == 'measure'][-1]['m'].change.get('trace')
        self._ps = ps
        self._levels = {id(d['m']): d['m'].levels for _, x in ps for d in x.items if d['kind'] == 'measure'}      # as they are now: an apply() later changes the setup
        self.iq = np.full((len(ps),) + self._shape, np.nan + 0j)
        self.progress, self.shots, self.measured, self._snapshot = 0.0, None, {}, self.setup.to_dict()
        final = [d for d in p.items if d['kind'] == 'measure'][-1]
        self.readout_name, self.readout = final['m'].readout, copy.deepcopy(final['m'].settings)      # the readout of the last measurement
        self.levels = [complex(*z) for z in self.readout['levels']] if self.readout.get('levels') else None
        self.unchanged = final['m'].levels is not None
        self.text = str(ready)
        self._fold()

    def _fold(self):
        s = tuple(len(v) for v in self._scan.values()) + self._shape
        self.iq = self.iq.reshape(s)

    def _partial(self, k, iq, frac):
        if self._trace:
            self.progress = frac
            return
        self.iq.reshape((-1,) + self._shape)[k] = iq.reshape(self._shape)
        self.progress = frac

    def _fill(self, out):
        self.raw = out
        if self._trace:                                                          # the last axis is the time in the window
            self._shape = (len(out[0]['x']),)
            self.axes['time'] = out[0]['x']
            self.iq = np.full(tuple(len(v) for v in self._scan.values()) + self._shape, np.nan + 0j)
        flat = self.iq.reshape((-1,) + self._shape)
        names = [[d['m'].name or ('m%d' % (j + 1) if not d['m'].hidden else None) for j, d in enumerate([d for d in p.items if d['kind'] == 'measure'])] for _, p in self._ps]
        every = [n for n in dict.fromkeys(n for x in names for n in x) if n]
        for k, d in enumerate(out):
            flat[k] = (d['i'] + 1j * d['q']).reshape(self._shape)
        if 'x' in out[0] and self._low[0].axis and self._sweeps:
            name = next(iter(self._sweeps))
            self.axes[name] = self._sweeps[name] = self._low[0].played_axis(out[0]['x'])
        if any('reads_i' in d for d in out):                                     # a measurement that one value of a scan does not have is nan there
            for n in every:
                z = [(d['reads_i'] + 1j * d['reads_q'])[x.index(n)] if n in x and 'reads_i' in d else np.full(self._shape, np.nan + 0j) for x, d in zip(names, out)]
                self.measured[n] = np.array([y.reshape(self._shape) for y in z]).reshape(self.iq.shape)
        if all('si' in d for d in out):
            s = [(d['si'] + 1j * d['sq']).reshape((-1,) + self._shape) for d in out]
            self.shots = np.moveaxis(np.array(s), 1, -1).reshape(self.iq.shape + (-1,))     # the last axis counts shots
        self.each = {}                                                           # with single shots: those of every measurement, also if there is one
        if self.shots is not None and all('shots_i' not in d for d in out) and len(every) == 1:
            self.each[every[0]] = self.shots
        if all('shots_i' in d for d in out):
            z = [np.moveaxis((d['shots_i'] + 1j * d['shots_q']).reshape((-1,) + self._shape + (d['shots_i'].shape[-1],)), 0, -2) for d in out]
            for n in every:
                if all(n in x for x in names):
                    self.each[n] = np.array([y[..., x.index(n)] for x, y in zip(names, z)]).reshape(self.iq.shape + (-1,))
        self.progress = 1.0

    def where(self, **found):
        """The average over the shots in which an earlier measurement came out as wanted: r.where(herald='g'), r.where(parity='e', herald='g').
        Needs single shots (keep_shots=True) and the threshold of the readout. Also gives the fraction that is left: (averages, fraction)."""
        keep = self._kept(found)
        n = keep.sum(-1)
        with np.errstate(invalid='ignore', divide='ignore'):
            return np.where(keep, self.shots, 0).sum(-1) / n, n / keep.shape[-1]

    def _kept(self, found):
        if not self.each:
            raise ProgramError('this needs the single shots: run(keep_shots=True), or @experiment(keep_shots=True)')
        keep = np.ones(self.shots.shape, bool)
        for name, state in found.items():
            if state not in ('g', 'e'):
                raise ProgramError("%s='g' or ='e', not %r" % (name, state))
            keep &= self._read_e(name) == (state == 'e')
        return keep

    def _read_e(self, name):
        """Which shots read e, as the board decides it: I >= threshold."""
        shots, thr = pick(name, self.each, 'measurement'), self._named(name).threshold
        if thr is None:
            raise ProgramError('%s has no threshold: run readout_levels first and apply it' % self.line.name)
        return shots.real >= thr

    def fraction(self, name=None, **found):
        """How many shots read e: (fraction, error, shots counted), of the measurement ``name`` (default: the last), among those in which others came out as
        wanted: f, err, n = r.fraction(before='g'). Needs single shots and the readout's threshold. Misread shots count too: it is what the readout says. The
        error is the statistical one, and not 0 if no shot read e."""
        keep = self._kept(found)
        y = self._read_e(list(self.each)[-1] if name is None else name) & keep
        n = keep.sum(-1)
        with np.errstate(invalid='ignore', divide='ignore'):
            f = y.sum(-1) / n
            return f, np.sqrt(np.maximum(f * (1 - f), 1 / n) / n), n

    def __getitem__(self, name):
        """The average of a named measurement, or an axis."""
        if name in self.measured:
            return self.measured[name]
        if name in self.axes:
            return self.axes[name]
        raise KeyError('%r: there is %s' % (name, ', '.join(list(self.measured) + list(self.axes))))

    @property
    def x(self):
        """The values of the last axis."""
        return list(self.axes.values())[-1] if self.axes else np.zeros(1)

    @property
    def population(self):
        """Excited fraction, from the readout levels of the setup."""
        if not self.unchanged:
            raise ProgramError('no population: %s' % ('this experiment changes the readout' if self.levels else 'run readout_levels(%s) and apply it first' % self.line.name))
        return self._pop(self.iq)

    def excited(self, name=None):
        """The excited fraction a measurement of this program found, by its name: r.excited('before'). Without a name: the last one, like ``population``."""
        if name is None or name not in self.measured and not self.measured and name in [d['m'].name for d in self._ps[0][1].items if d['kind'] == 'measure']:
            return self.population
        pick(name, self.measured, 'measurement')
        m = self._named(name)
        levels = self._levels.get(id(m))
        if levels is None:
            raise ProgramError('no population for %s: %s' % (name, 'it changes the readout' if m.settings.get('levels') else 'run readout_levels(%s%s) and apply it first' % (self.line.name, ', readout=%r' % m.readout if m.readout else '')))
        return self._pop(self.measured[name], levels)

    def _named(self, name):
        """The measurement of that name (m1, m2, .. for those without one), in the first value of a scan that has it."""
        for _, p in self._ps:
            ms = [d['m'] for d in p.items if d['kind'] == 'measure']
            for j, m in enumerate(ms):
                if name == (m.name or 'm%d' % (j + 1)):
                    return m
        raise ProgramError('no measurement %r' % name)

    def _pop(self, z, levels=None):
        g, e = levels or self.levels
        return ((z - g) * np.conj(e - g)).real / abs(e - g) ** 2

    def view(self, show):
        """The data the way ``show`` names it."""
        z = self.iq
        if show == 'auto':
            show = 'population' if self.unchanged else 'projected'
        if show == 'population' and not self.unchanged:
            show = 'projected'
        if show == 'population':
            return show, self._pop(z)
        if show == 'amplitude':
            return show, np.abs(z)
        if show == 'phase':
            return show, np.degrees(self._phase(z))
        if show == 'quadratures':
            return show, z
        ok = z[np.isfinite(z)]
        d = ok - ok.mean() if len(ok) else ok
        a = np.angle(np.sum(d ** 2)) / 2 if len(ok) else 0.0
        return 'projected', ((z - (ok.mean() if len(ok) else 0)) * np.exp(-1j * a)).real

    def _phase(self, z):
        ph = np.unwrap(np.angle(z))
        if z.ndim == 1 and len(z) > 2:
            n = np.arange(len(z))
            ph = ph - np.polyval(np.polyfit(n, ph, 1), n)
        return ph

    @property
    def signal(self):
        """The data the way ``show`` names it."""
        return self.view(self._ready.kind.show if self._ready.kind.show in ('population', 'projected', 'amplitude', 'phase') else 'auto')[1]

    def propose(self, path, value):
        """In an analysis: a new value for the setup, e.g. ('pi.gain', 0.081) for this experiment's qubit. ``apply()`` writes it."""
        if self.readout_name and path.startswith('readout.'):                    # the one that was used
            path = 'readouts.%s.%s' % (self.readout_name, path[8:])
        self.proposals[path if path.split('.')[0] in {**self.setup.qubits, **self.setup.lines} else '%s.%s' % (self.line.name, path)] = value

    def analyse(self, f=None):
        """Run the analysis (again, or another one)."""
        f = f or self._ready.kind.analyse
        self.values, self.err, self.proposals = Values(), Values(), {}
        if f is not None:
            out = f(self) or {}
            self.values.update({k: v for k, v in out.items() if not k.endswith('_err')})
            self.err.update({k[:-4]: v for k, v in out.items() if k.endswith('_err')})
        return self

    @property
    def ok(self):
        """False when the fit is not to be trusted."""
        return not self.fit or self.fit.ok

    def apply(self, anyway=False):
        """Put the proposed values into the setup (setup.save() keeps them). Refused when the fit is not to be trusted."""
        if not self.proposals:
            print('%s proposes nothing for the setup' % self.experiment)
            return self
        if not self.ok and not anyway:
            raise ProgramError('not applied: %s. Look at r.plot(); r.apply(anyway=True) does it all the same' % self.fit.why)
        for k, v in self.proposals.items():
            old = self.setup.set(k, v)
            print('%s: %s' % (k, _change(old, v)))
        return self

    def plot(self, ax=None, **k):
        """The result with its fit; gives the matplotlib axes."""
        from .draw import plot
        return plot(self, ax, **k)

    def __repr__(self):
        s = ['%s on %s, %d shots%s' % (self.experiment, self.line.name, self.n, '' if self.progress == 1 else ' (%.0f%% done)' % (100 * self.progress))]
        if self.axes:
            s.append('axes: %s' % ' x '.join('%s (%d)' % (k, len(v)) for k, v in self.axes.items()))
        elif self.progress == 1 and self.levels:
            for n in list(self.measured) or [None]:
                try:
                    s.append('%sexcited: %.3f' % (n + ': ' if n else '', float(np.ravel(self.excited(n))[0])))
                except ProgramError:
                    pass
        if self.fit:
            s.append('fit: %r' % self.fit)
        s += [number(k, v, self.err.get(k)) if self.err.get(k) else '%s = %s' % (k, _short(v)) for k, v in self.values.items()]
        s += ['apply() sets %s: %s' % (k, _change(_old(self.setup, k), v)) for k, v in self.proposals.items()]
        return '\n'.join(s)

    def save(self, folder='data'):
        """NAME.npz (axes, iq, shots, raw arrays) and NAME.json (program, setup at the time, values). Gives back the path without the ending."""
        os.makedirs(folder, exist_ok=True)
        base = os.path.join(folder, '%s_%s_%s' % (self.time.replace(':', '').replace('-', ''), self.experiment, self.line.name))
        f, n = base, 1
        while os.path.exists(f + '.npz'):
            n += 1
            f = '%s_%d' % (base, n)
        a = {'axis_' + k: np.asarray(v, float) if np.asarray(v).dtype != object else np.array([str(x) for x in v]) for k, v in self.axes.items()}
        a.update({'raw%d_%s' % (k, n): v for k, d in enumerate(self.raw) for n, v in d.items()})
        np.savez(f + '.npz', iq=self.iq, **a, **({} if self.shots is None else dict(shots=self.shots)), **{'shots_' + k: v for k, v in self.each.items()})
        with open(f + '.json', 'w') as h:
            json.dump(dict(experiment=self.experiment, qubit=self.line.name, time=self.time, shots=self.n, axes=list(self.axes), program=self.text, settings={k: str(v) for k, v in self._ready.settings.items()},
                           description=self._ready.description(shots=self.n), setup=self._snapshot, values=_json(self.values), proposals=_json(self.proposals),
                           fit=None if not self.fit else dict(model=str(self.fit.model), values=_json(self.fit.values), errors=_json(self.fit.err), ok=self.fit.ok)), h, indent=1)
        return f


def load(path):
    """A saved result as (arrays, notes): dicts of what save() wrote."""
    path = path[:-4] if path.endswith('.npz') else path
    return dict(np.load(path + '.npz')), json.load(open(path + '.json'))


def _old(setup, path):
    a, *rest = path.split('.')
    line = {**setup.lines, **setup.qubits}[a]
    if rest[0] in ('freq', 'T1', 'tone'):
        return getattr(line, rest[0])
    if rest[0] == 'readout':
        return line.readout.get(rest[1])
    if rest[0] == 'readouts':
        return line.readouts.get(rest[1]) if len(rest) == 2 else line.reads(rest[1]).get(rest[2])
    p = line.pulses.get(rest[0])
    return p if len(rest) == 1 or p is None else getattr(p, rest[1])


def _change(old, new):
    """Both with enough digits to see the difference."""
    if all(isinstance(x, (int, float, np.integer, np.floating)) for x in (old, new)) and np.isfinite(new) and new != old:
        n = max(0, 1 - int(np.floor(np.log10(abs(new - old)))))
        if n <= 9:
            return '%.*f -> %.*f (%+.2g)' % (n, old, n, new, new - old)
    return '%s -> %s' % (_short(old), _short(new))


def _short(v):
    if isinstance(v, dict) and {'i', 'q'} <= set(v):
        return '%d weights' % len(v['i'])
    if isinstance(v, (float, np.floating)):
        return '%.6g' % v
    if isinstance(v, (list, tuple, np.ndarray)) and len(v) < 5:
        return '[%s]' % ', '.join(_short(x) for x in v)
    return 'not set' if v is None else str(v)


def _json(d):
    def one(v):
        if isinstance(v, Pulse):
            return v.to_dict()
        if isinstance(v, np.ndarray):
            return v.tolist()
        if isinstance(v, np.generic):
            return v.item()
        return [one(x) for x in v] if isinstance(v, (list, tuple)) else v
    return {k: one(v) for k, v in d.items()}


class Live:
    """The preview: a figure that is drawn again after every round in a notebook, a line of text elsewhere."""

    def __init__(self):
        self.fig = self.handle = None
        try:
            from IPython import get_ipython
            self.nb = getattr(get_ipython(), 'kernel', None) is not None
        except ImportError:
            self.nb = False

    def __call__(self, r):
        if self.nb:
            from IPython.display import display
            import matplotlib.pyplot as plt
            if self.fig is None:
                self.fig, self.ax = plt.subplots(figsize=(6, 3.6))
            self.ax.clear()
            r.plot(self.ax)
            if self.handle is None:
                self.handle = display(self.fig, display_id=True)
            else:
                self.handle.update(self.fig)
        elif sys.stderr.isatty():
            sys.stderr.write('\r%s: %3.0f%%' % (r.experiment, 100 * r.progress))

    def finish(self, r):
        if self.nb:                                                              # also when nothing came while it ran
            import matplotlib.pyplot as plt
            self(r)
            plt.close(self.fig)
        elif sys.stderr.isatty():
            sys.stderr.write('\r' + ' ' * 40 + '\r')
