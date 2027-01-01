#!/usr/bin/env python3
"""Writes qick_lib/qick/qick2/experiments/reference.md from the code's own descriptions.    qick2_reference.py [--check]"""
import inspect
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', '..', 'qick_lib'))
from qick.qick2 import experiments as ex                                          # noqa: E402
from qick.qick2.experiments import core, fits, library, results, runners, times   # noqa: E402

OUT = os.path.join(HERE, '..', '..', 'qick_lib', 'qick', 'qick2', 'experiments', 'reference.md')


def doc(x):
    return re.sub(r'\s*\n\s*', ' ', (inspect.getdoc(x) or '').strip()).replace('|', '\\|').replace('``', '`')


def sig(f):
    s = re.sub(r' at 0x[0-9a-f]+', '', str(inspect.signature(f)))
    return re.sub(r'^\((self|cls)(, )?', '(', s)


def entry(name, f):
    return '- `%s`: %s' % (name, doc(f) or '(no description)')


def methods(c, before, skip=()):
    out = []
    for n, f in vars(c).items():
        if n.startswith('_') or n in skip:
            continue
        if isinstance(f, property):
            out.append(entry('%s.%s' % (before, n), f.fget))
        elif isinstance(f, (classmethod, staticmethod)):
            out.append(entry('%s.%s%s' % (c.__name__, n, sig(f.__func__)), f.__func__))
        elif inspect.isfunction(f):
            out.append(entry('%s.%s%s' % (before, n, sig(f)), f))
    return [x for x in out if not x.endswith('(no description)')]


def page():
    o = ['# QICK II experiments: reference', '', 'Generated from the code by `slab/tools/qick2_reference.py`; do not edit. How to use it: [README.md](README.md), [AGENTS.md](AGENTS.md), [guide.md](guide.md).',
         '', '`ex` is `qick.qick2.experiments`, `p` a program, `q1` a qubit, `s4` another line, `r` a result. Times are in us, frequencies in MHz, phases in degrees, gains fractions of full scale.', '', '## Templates', '',
         'Each gives an experiment: `.draw()`, `.times()`, `.simulate()`, `.run()`. All take `relax=`, the time between shots.', '']
    for n, f in vars(library).items():
        if isinstance(f, results.Experiment) and not n.startswith('_'):
            o.append(entry('ex.%s%s' % (n, sig(f)), f.f))
    o += ['', '## Pulses', '']
    common = ', '.join('`%s`' % x for x in sorted(core.COMMON))
    o += [entry('ex.%s%s' % (n, sig(getattr(ex, n))), getattr(ex, n)) for n in ('gauss', 'flat_top', 'const', 'shaped')]
    o += ['', 'Settings of each shape, also when a pulse is played (all take %s):' % common, '']
    o += ['- `%s`: %s' % (n, ', '.join('`%s`' % x for x in sorted(v - core.COMMON)) or 'nothing more') for n, v in core.SHAPES.items()]
    o += ['', '## Lines and qubits', ''] + methods(core.Line, 's4', ('to_dict', 'set_pulse', 'pulse')) + methods(core.Qubit, 'q1', ('to_dict',))
    o += ['', 'Readout settings: %s.' % ', '.join('`%s`' % x for x in sorted(core.READOUT)), '', '## A program in one line', ''] + methods(core.Chain, '(..)')
    o += ['', '## A program in a `with` block', ''] + [entry('ex.sweep%s' % sig(ex.sweep), ex.sweep)] + methods(core.Program, 'p', ('now', 'description', 'plan', 'warn', 'at_once'))
    o += ['', '## Experiments', '', '- `@ex.experiment(show=.., shots=.., keep_shots=.., unit=..)`: makes an experiment of a function `f(p, q, ..)`. `@f.analysis` adds what to make of the result.', '']
    o += methods(results.Ready, 'e', ('programs',)) + ['', '`show=` is one of:', ''] + ['- `%s`: %s' % x for x in results.SHOW.items()]
    o += ['', '## Results', ''] + [doc(results.Result), ''] + methods(results.Result, 'r') + [entry('ex.load%s' % sig(ex.load), ex.load)]
    o += ['', '## The timetable', '', doc(times.Times), '', '## Fits', '', doc(fits.Fit), '', '## Setup', '', doc(core.Setup), ''] + methods(core.Setup, 'setup')
    o += ['', '## Where programs run', ''] + [entry('ex.%s%s' % (c.__name__, sig(c)), c) for c in (runners.Simulator, runners.Labdev, runners.Board)]
    return '\n'.join(o) + '\n'


if __name__ == '__main__':
    new = page()
    if '--check' in sys.argv:
        sys.exit(0 if open(OUT).read() == new else 'reference.md is not what the code says: run slab/tools/qick2_reference.py')
    open(OUT, 'w').write(new)
