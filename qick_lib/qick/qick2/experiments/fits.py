"""Fits that answer with names: ``f = r.fit('cosine')``, then ``f.half_period``, ``f.err.half_period``, ``f.ok``."""
import numpy as np


class Values(dict):
    def __getattr__(self, a):
        if a in self:
            return self[a]
        raise AttributeError('no %r here; there is: %s' % (a, ', '.join(self)))


def _freq(x, y):
    d, n = y - np.mean(y), 8 * len(x)
    s = np.abs(np.fft.rfft(d * np.hanning(len(d)), n))
    f = np.fft.rfftfreq(n, (x[-1] - x[0]) / (len(x) - 1))
    k = max(1, int(np.argmax(s[1:])) + 1)
    return f[k]


def _start(model, x, y, fixed, lin):
    """Start values: the non-linear ones given, the linear ones by least squares."""
    a = np.column_stack([f(x, *fixed) for f in lin])
    return np.linalg.lstsq(a, y, rcond=None)[0]


def _cos(x, y):
    f = _freq(x, y)
    c, s, o = _start(None, x, y, (), [lambda x: np.cos(2 * np.pi * f * x), lambda x: np.sin(2 * np.pi * f * x), lambda x: np.ones_like(x)])
    return f, np.hypot(c, s), np.degrees(np.arctan2(-s, c)), o


def _peak(x, y):
    o = np.median(y)
    k = int(np.argmax(np.abs(y - o)))
    w = np.sum(np.abs(y - o) > abs(y[k] - o) / 2) * abs(x[1] - x[0])
    return x[k], max(w, abs(x[1] - x[0])), y[k] - o, o


MODELS = {  # name: (function, parameter names, start values, formula)
    'cosine': (lambda x, freq, amp, phase, offset: offset + amp * np.cos(2 * np.pi * freq * x + np.radians(phase)), 'freq amp phase offset', _cos,
               'offset + amp cos(2 pi freq x + phase)'),
    'ramsey': (lambda x, freq, amp, phase, offset, tau: offset + amp * np.exp(-x / abs(tau)) * np.cos(2 * np.pi * freq * x + np.radians(phase)), 'freq amp phase offset tau',
               lambda x, y: _cos(x, y) + (np.ptp(x) / 2,), 'offset + amp exp(-x/tau) cos(2 pi freq x + phase)'),
    'decay': (lambda x, amp, tau, offset: offset + amp * np.exp(-x / abs(tau)), 'amp tau offset', lambda x, y: (y[0] - y[-1], np.ptp(x) / 3, y[-1]), 'offset + amp exp(-x/tau)'),
    'lorentzian': (lambda x, center, width, amp, offset: offset + amp / (1 + (2 * (x - center) / width) ** 2), 'center width amp offset', _peak,
                   'offset + amp / (1 + (2 (x - center)/width)^2)'),
    'parabola': (lambda x, center, curve, height: height + curve * (x - center) ** 2, 'center curve height',
                 lambda x, y: (lambda p: (-p[1] / (2 * p[0]), p[0], p[2] - p[1] ** 2 / (4 * p[0])))(np.polyfit(x, y, 2)), 'height + curve (x - center)^2'),
    'line': (lambda x, slope, offset: slope * x + offset, 'slope offset', lambda x, y: np.polyfit(x, y, 1), 'slope x + offset'),
    'power': (lambda x, amp, p, offset: offset + amp * np.abs(p) ** x, 'amp p offset', lambda x, y: (y[0] - 0.5, np.exp(-1 / (np.ptp(x) / 2)), 0.5), 'offset + amp p^x'),
}


class Fit:
    """Values by name, their errors in ``err``, ``ok`` (the fit converged and stands out of the scatter), ``curve(x)``."""

    def __init__(self, model, x, y, sigma=None, **fixed):
        from scipy.optimize import curve_fit
        x, y = np.asarray(x, float), np.asarray(y, float)
        keep = np.isfinite(y)
        x, y = x[keep], y[keep]
        if callable(model):
            f, names, p0, self.formula = model, [n for n in fixed], list(fixed.values()), getattr(model, '__name__', 'own model')
            fixed = {}
        else:
            if model not in MODELS:
                raise ValueError('no fit %r; there is: %s, or a function of your own with start values' % (model, ', '.join(MODELS)))
            f, names, start, self.formula = MODELS[model]
            names = names.split()
            if len(x) < len(names) - len(fixed) + 1:
                raise ValueError('%d points are too few for a %s fit' % (len(x), model))
            p0 = list(np.asarray(start(x, y), float))
        free = [i for i, n in enumerate(names) if n not in fixed]

        def g(x, *p):
            q = [fixed.get(n) for n in names]
            for i, v in zip(free, p):
                q[i] = v
            return f(x, *q)
        self.model, self.ok, self.why, self.values, self.err = model, False, '', Values(), Values()
        p = [p0[i] for i in free]
        try:
            p, cov = curve_fit(g, x, y, p0=p, sigma=sigma, maxfev=20000)
            err = np.sqrt(np.diag(cov))
            left = np.std(y - g(x, *p)) * np.sqrt(len(x) / max(1, len(x) - len(p)))
            self.snr = float(np.ptp(g(x, *p)) / left) if left else np.inf
            self.ok = bool(np.all(np.isfinite(err)) and self.snr > 4)
            self.why = '' if self.ok else 'the fitted curve does not stand out of the scatter (%.1f times)' % self.snr
        except (RuntimeError, ValueError) as e:
            err, self.why, self.snr = [np.nan] * len(p), str(e).splitlines()[0], 0.0
        if model == 'lorentzian' and self.ok and abs(p[free.index(1)]) < 1.5 * np.ptp(x) / (len(x) - 1):
            self.ok, self.why = False, 'the line is narrower than the steps: scan a smaller span'
        v = dict(zip([names[i] for i in free], p))
        if self.ok and model in ('lorentzian', 'parabola') and 'center' in v and not x.min() <= v['center'] <= x.max():
            self.ok, self.why = False, 'the center is outside the scan'
        if self.ok and model in ('cosine', 'ramsey') and 'freq' in v and abs(v['freq']) * np.ptp(x) < 0.5:
            self.ok, self.why = False, 'the scan covers less than half a period'
        self._f, self._p = g, p
        for n, v in fixed.items():
            self.values[n], self.err[n] = float(v), 0.0
        for i, v, e in zip(free, p, err):
            self.values[names[i]], self.err[names[i]] = float(v), float(e)
        v, e = self.values, self.err
        if model in ('ramsey', 'decay'):
            v['tau'] = abs(v['tau'])
        if model in ('cosine', 'ramsey') and v['freq']:
            v['half_period'], e['half_period'] = 0.5 / abs(v['freq']), 0.5 * e['freq'] / v['freq'] ** 2

    def curve(self, x):
        return self._f(np.asarray(x, float), *self._p)

    def __getattr__(self, a):
        if a.startswith('_') or a == 'values':
            raise AttributeError(a)
        return getattr(self.values, a)

    def __repr__(self):
        return '%s: %s%s' % (self.formula, ', '.join(number(k, v, self.err.get(k)) for k, v in self.values.items()), '' if self.ok else '  NOT TRUSTED: ' + self.why)


def number(name, v, e=None):
    """freq = 0.5012(8)"""
    if not isinstance(v, (int, float, np.floating)) or e is None or not np.isfinite(e) or e <= 0 or not np.isfinite(v):
        return '%s = %s' % (name, '%.5g' % v if isinstance(v, (int, float, np.floating)) else v)
    d = max(0, 1 - int(np.floor(np.log10(e))))
    if d > 7:
        return '%s = %.5g +- %.1g' % (name, v, e)
    u = round(e * 10 ** d)
    return '%s = %.*f(%s)' % (name, d, v, u if d == 0 or e < 1 else '%.*f' % (d, e))
