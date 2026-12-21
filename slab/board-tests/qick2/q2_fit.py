"""Least-squares fits for the swept experiments (q2t06_sweep, q2t09_qubit). numpy only: the board
runs Python 3.8 without scipy.

Every model here is linear in some parameters (offset, amplitudes) and nonlinear in one or two
(centre and width, frequency, decay time). For each trial of the nonlinear ones the linear ones
are solved exactly (variable projection), so the search is a grid over the nonlinear ones only,
refined by Nelder-Mead. For a frequency that grid is the least-squares periodogram: the FFT's
answer for evenly spaced rows, and also right for uneven rows and with a free offset, and it
does not pick a harmonic (a cosine at 3 f does not fit a cosine at f). The Ramsey search is held
to a band around the artificial detuning. Errors come from the curvature of chi2 in the nonlinear
parameters with the linear ones profiled out.

Significance: dchi2 = (SS_const - SS_fit) / sigma^2, the improvement of the fit over the best
constant, with the per-row noise sigma = max(residual scatter of the fit, the noise given by the
caller, e.g. from the averaged trace). A fit is 'significant' when dchi2 >= DCHI2_MIN and its
parameters are inside what the sweep can determine (centre inside the rows, width resolved, pi
amplitude inside the scanned range, ...). With noise only and the noise taken from the residuals,
dchi2 has a heavy tail at few rows (the free frequency or centre finds the best noise feature, and
few degrees of freedom underestimate sigma): over 300 noise-only trials per model at 15, 21 and 48
rows its 99.9th percentile was 11 (T1) to 46 (Rabi in length, 15 rows). DCHI2_MIN is above that
(slab/tests/test_qick2_top.py checks the false-positive rate). A clean signal of contrast C over noise
sigma on N rows gives dchi2 of about N (C / sigma)^2 / 8.

Every fit returns a dict (JSON-safe except the '_model' callable): kind, ok, significant, dchi2,
sigma, n, params {name: [value, error]}, reason, summary (one line). It never raises on bad data:
NaN rows are dropped, too few rows or a constant gives ok False with the reason.
"""
import numpy as np

DCHI2_MIN = 50.0


def _clean(x, y):
    x = np.asarray(x, dtype=float).ravel()
    y = np.asarray(y, dtype=float).ravel()
    n = min(len(x), len(y))
    x, y = x[:n], y[:n]
    good = np.isfinite(x) & np.isfinite(y)
    x, y = x[good], y[good]
    o = np.argsort(x, kind='mergesort')
    return x[o], y[o]


def _solve(A, y):
    """Linear least squares: (coefficients, residual sum of squares)."""
    try:
        c = np.linalg.lstsq(A, y, rcond=None)[0]
    except Exception:
        return None, np.inf
    r = y - A.dot(c)
    ss = float(np.dot(r, r))
    return c, (ss if np.isfinite(ss) else np.inf)


def _nelder_mead(f, x0, scale, lo, hi, iters=300, tol=1e-10):
    """Minimise f over a box (points clipped into [lo, hi])."""
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    clip = lambda p: np.minimum(np.maximum(p, lo), hi)
    n = len(x0)
    pts = [clip(np.asarray(x0, float))]
    for i in range(n):
        p = np.array(pts[0], dtype=float)
        p[i] += scale[i]
        if p[i] > hi[i]:
            p[i] = pts[0][i] - scale[i]
        pts.append(clip(p))
    vals = [f(p) for p in pts]
    for _ in range(iters):
        o = np.argsort(vals)
        pts = [pts[k] for k in o]
        vals = [vals[k] for k in o]
        if abs(vals[-1] - vals[0]) <= tol * (abs(vals[0]) + 1e-300):
            break
        cen = np.mean(pts[:-1], axis=0)
        xr = clip(cen + (cen - pts[-1]))
        fr = f(xr)
        if fr < vals[0]:
            xe = clip(cen + 2 * (cen - pts[-1]))
            fe = f(xe)
            pts[-1], vals[-1] = (xe, fe) if fe < fr else (xr, fr)
        elif fr < vals[-2]:
            pts[-1], vals[-1] = xr, fr
        else:
            xc = clip(cen + 0.5 * (pts[-1] - cen))
            fc = f(xc)
            if fc < vals[-1]:
                pts[-1], vals[-1] = xc, fc
            else:
                for k in range(1, len(pts)):
                    pts[k] = clip(pts[0] + 0.5 * (pts[k] - pts[0]))
                    vals[k] = f(pts[k])
    k = int(np.argmin(vals))
    return pts[k], vals[k]


def vp_fit(x, y, cols, grids, lo, hi, sigma_row=None):
    """Variable-projection fit. cols(theta, x) -> design matrix (rows x k, first column ones);
    grids: one 1-D array per nonlinear parameter (searched as a Cartesian grid); lo, hi: their
    bounds. Returns dict theta, theta_err, coef, ss, ss0, sigma, dchi2, dof, or None."""
    n = len(x)
    ss0 = float(np.sum((y - y.mean()) ** 2))

    def ss_of(th):
        try:
            A = cols(th, x)
        except (FloatingPointError, OverflowError, ValueError):
            return np.inf
        if not np.all(np.isfinite(A)):
            return np.inf
        return _solve(A, y)[1]

    mesh = np.meshgrid(*grids, indexing='ij')
    cands = np.stack([m.ravel() for m in mesh], axis=1)
    sss = np.array([ss_of(th) for th in cands])
    if not np.any(np.isfinite(sss)):
        return None
    best = cands[int(np.argmin(sss))]
    steps = [(g[1] - g[0]) if len(g) > 1 else max(abs(g[0]) * 0.1, 1e-12) for g in grids]
    # log-spaced grids: a relative step
    scale = []
    for g, b in zip(grids, best):
        if len(g) > 2 and g[0] > 0 and np.allclose(np.diff(np.log(g)), np.log(g[1] / g[0]), rtol=1e-6):
            scale.append(b * (g[1] / g[0] - 1))
        else:
            scale.append(steps[len(scale)])
    th, ss = _nelder_mead(ss_of, best, scale, lo, hi)
    A = cols(th, x)
    coef, ss = _solve(A, y)
    if coef is None:
        return None
    k = A.shape[1] + len(th)
    dof = max(n - k, 1)
    sig2 = ss / dof
    if sigma_row is not None and np.isfinite(sigma_row) and sigma_row > 0:
        sig2 = max(sig2, float(sigma_row) ** 2)
    if not sig2 > 0:
        sig2 = max(1e-30, 1e-12 * ss0 / max(n, 1))
    # curvature of chi2 = ss / sig2 in theta (linear parameters profiled out): cov = 2 H^-1
    m = len(th)
    h = np.array([max(abs(s) * 0.05, 1e-9 * max(abs(t), 1.0)) for s, t in zip(scale, th)])
    H = np.zeros((m, m))
    f0 = ss_of(th)
    for i in range(m):
        for j in range(i, m):
            ei, ej = np.zeros(m), np.zeros(m)
            ei[i], ej[j] = h[i], h[j]
            if i == j:
                d2 = (ss_of(th + ei) - 2 * f0 + ss_of(th - ei)) / h[i] ** 2
            else:
                d2 = (ss_of(th + ei + ej) - ss_of(th + ei - ej) - ss_of(th - ei + ej) + ss_of(th - ei - ej)) \
                    / (4 * h[i] * h[j])
            H[i, j] = H[j, i] = d2 / sig2
    err = np.full(m, np.nan)
    try:
        if np.all(np.isfinite(H)):
            C = 2 * np.linalg.inv(H)
            d = np.diag(C)
            err = np.where(d > 0, np.sqrt(np.abs(d)), np.nan)
    except np.linalg.LinAlgError:
        pass
    return dict(theta=np.asarray(th, float), theta_err=err, coef=coef, ss=ss, ss0=ss0, sigma=float(np.sqrt(sig2)),
                dchi2=float((ss0 - ss) / sig2), dof=dof)


def _result(kind, n, reason='', **kw):
    d = dict(kind=kind, ok=False, significant=False, dchi2=None, sigma=None, n=int(n), params={}, reason=reason,
             summary='%s: no fit (%s)' % (kind, reason))
    d.update(kw)
    return d


def _pre(kind, x, y, nmin):
    x, y = _clean(x, y)
    if len(x) < nmin:
        return x, y, _result(kind, len(x), 'only %d usable rows (need %d)' % (len(x), nmin))
    if np.ptp(x) <= 0:
        return x, y, _result(kind, len(x), 'the rows all have the same x')
    if not np.ptp(y) > 0:
        return x, y, _result(kind, len(x), 'the signal is constant')
    return x, y, None


def _finish(kind, x, fit, params, model, checks, fmt_main):
    """Common end: significance (dchi2 and the parameter checks), summary line."""
    d = _result(kind, len(x))
    d.update(ok=True, dchi2=round(fit['dchi2'], 2), sigma=float(fit['sigma']), params=params, _model=model)
    bad = [why for good, why in checks if not good]
    if fit['dchi2'] < DCHI2_MIN:
        d['reason'] = 'dchi2 %.1f < %.0f over a constant' % (fit['dchi2'], DCHI2_MIN)
    elif bad:
        d['reason'] = '; '.join(bad)
    else:
        d['significant'] = True
    if d['significant']:
        d['summary'] = '%s: %s (significant, dchi2 %.0f)' % (kind, fmt_main, fit['dchi2'])
    else:
        d['summary'] = '%s: no significant fit (%s; best %s)' % (kind, d['reason'], fmt_main)
    return d


def _pm(v, e, unit='', digits=None):
    if digits is None:
        ref = e if (e is not None and np.isfinite(e) and e > 0) else abs(v) * 1e-3
        digits = int(max(0, min(9, 1 - np.floor(np.log10(ref))))) if ref > 0 else 3
    es = ('%.*f' % (digits, e)) if (e is not None and np.isfinite(e)) else '?'
    return '%.*f +- %s%s' % (digits, v, es, (' ' + unit) if unit else '')


def _f(v):
    return None if v is None or not np.isfinite(v) else float(v)


def _steps(x):
    dx = np.diff(np.unique(x))
    return float(np.median(dx)) if len(dx) else 1.0


# ---------------------------------------------------------------------- models
def lorentzian(x, y, sigma_row=None, kind='lorentzian', unit=''):
    """y = c + A / (1 + (2 (x - x0) / w)^2): a peak (A > 0) or a dip (A < 0). Params center, fwhm,
    amplitude, offset."""
    x, y, bad = _pre(kind, x, y, 5)
    if bad:
        return bad
    span, st = float(np.ptp(x)), _steps(x)
    cols = lambda th, xx: np.stack([np.ones_like(xx), 1.0 / (1.0 + (2 * (xx - th[0]) / th[1]) ** 2)], axis=1)
    g0 = np.linspace(x[0], x[-1], max(4 * len(x), 41))
    g1 = np.geomspace(0.5 * st, 2.0 * span, 30)
    fit = vp_fit(x, y, cols, [g0, g1], [x[0] - 0.1 * span, 0.25 * st], [x[-1] + 0.1 * span, 4 * span], sigma_row)
    if fit is None:
        return _result(kind, len(x), 'no finite model')
    (x0, w), (ex0, ew) = fit['theta'], fit['theta_err']
    c, A = fit['coef']
    near = int(np.sum(np.abs(x - x0) <= max(w, st) * 0.75))
    params = dict(center=[float(x0), _f(ex0)], fwhm=[float(abs(w)), _f(ew)], amplitude=[float(A), None],
                  offset=[float(c), None])
    model = lambda xx: cols(fit['theta'], np.asarray(xx, float)).dot(fit['coef'])
    checks = [(x[0] <= x0 <= x[-1], 'centre outside the rows'),
              (w >= 0.7 * st, 'width %.3g below the row step %.3g (unresolved: one row?)' % (w, st)),
              (near >= 2, 'fewer than two rows on the line'),
              (w <= 1.5 * span, 'width %.3g wider than the sweep' % w)]
    main = '%s, center %s, fwhm %s' % ('dip' if A < 0 else 'peak', _pm(x0, ex0, unit), _pm(abs(w), ew, unit))
    d = _finish(kind, x, fit, params, model, checks, main)
    d['shape'] = 'dip' if A < 0 else 'peak'
    return d


def _freq_grid(x, fmin=None, fmax=None, n=None):
    span = float(np.ptp(x))
    st = _steps(x)
    fmin = 0.25 / span if fmin is None else fmin
    fmax = 0.5 / st if fmax is None else fmax
    if fmax <= fmin:
        fmax = fmin * 2
    n = n or int(min(4000, max(200, 16 * span * (fmax - fmin))))
    return np.linspace(fmin, fmax, n)


def rabi_amp(x, y, sigma_row=None, kind='rabi'):
    """Rabi against amplitude: y = c + a cos(2 pi f x) (phase fixed: no rotation at amplitude 0).
    pi amplitude = 1 / (2 f) (half the period)."""
    x, y, bad = _pre(kind, x, y, 5)
    if bad:
        return bad
    cols = lambda th, xx: np.stack([np.ones_like(xx), np.cos(2 * np.pi * th[0] * xx)], axis=1)
    g = _freq_grid(x, fmin=0.25 / max(abs(x[-1]), 1e-30))
    fit = vp_fit(x, y, cols, [g], [g[0] * 0.5], [g[-1] * 1.2], sigma_row)
    if fit is None:
        return _result(kind, len(x), 'no finite model')
    f, ef = float(fit['theta'][0]), fit['theta_err'][0]
    pi, epi = 0.5 / f, (0.5 * ef / f ** 2 if np.isfinite(ef) else np.nan)
    c, a = fit['coef']
    params = dict(pi_amplitude=[pi, _f(epi)], frequency=[f, _f(ef)], contrast=[float(2 * a), None],
                  offset=[float(c), None])
    model = lambda xx: cols(fit['theta'], np.asarray(xx, float)).dot(fit['coef'])
    npts = int(np.sum(x <= pi))
    checks = [(pi <= x[-1], 'pi amplitude %.4g beyond the scanned range (to %.4g)' % (pi, x[-1])),
              (npts >= 3, 'fewer than 3 rows up to the pi amplitude (undersampled)')]
    return _finish(kind, x, fit, params, model, checks, 'pi amplitude %s' % _pm(pi, epi))


def rabi_len(x, y, sigma_row=None, kind='rabilen', unit='ns'):
    """Rabi against length: y = c + a cos(2 pi f x) + b sin(2 pi f x). pi length = 1 / (2 f)."""
    x, y, bad = _pre(kind, x, y, 6)
    if bad:
        return bad
    cols = lambda th, xx: np.stack([np.ones_like(xx), np.cos(2 * np.pi * th[0] * xx),
                                    np.sin(2 * np.pi * th[0] * xx)], axis=1)
    g = _freq_grid(x)
    fit = vp_fit(x, y, cols, [g], [g[0] * 0.5], [g[-1] * 1.2], sigma_row)
    if fit is None:
        return _result(kind, len(x), 'no finite model')
    f, ef = float(fit['theta'][0]), fit['theta_err'][0]
    pi, epi = 0.5 / f, (0.5 * ef / f ** 2 if np.isfinite(ef) else np.nan)
    c, a, b = fit['coef']
    params = dict(pi_length=[pi, _f(epi)], frequency=[f, _f(ef)], contrast=[float(2 * np.hypot(a, b)), None],
                  phase=[float(np.arctan2(-b, a)), None], offset=[float(c), None])
    model = lambda xx: cols(fit['theta'], np.asarray(xx, float)).dot(fit['coef'])
    checks = [(pi <= x[-1], 'pi length beyond the scanned range'),
              (1.0 / f >= 2.5 * _steps(x), 'period under 2.5 rows (undersampled)')]
    return _finish(kind, x, fit, params, model, checks, 'pi length %s' % _pm(pi, epi, unit))


def exp_decay(x, y, sigma_row=None, kind='t1', unit='us'):
    """y = c + a exp(-x / T). Params T, amplitude, offset."""
    x, y, bad = _pre(kind, x, y, 4)
    if bad:
        return bad
    span, st = float(np.ptp(x)), _steps(x)
    cols = lambda th, xx: np.stack([np.ones_like(xx), np.exp(-(xx - x[0]) / th[0])], axis=1)
    g = np.geomspace(0.3 * st, 10 * span, 80)
    fit = vp_fit(x, y, cols, [g], [0.1 * st], [100 * span], sigma_row)
    if fit is None:
        return _result(kind, len(x), 'no finite model')
    T, eT = float(fit['theta'][0]), fit['theta_err'][0]
    c, a = fit['coef']
    params = dict(T=[T, _f(eT)], amplitude=[float(a), None], offset=[float(c), None])
    model = lambda xx: cols(fit['theta'], np.asarray(xx, float)).dot(fit['coef'])
    checks = [(T >= st, 'decay %.3g shorter than the row step %.3g' % (T, st)),
              (T <= 3 * span, 'decay %.3g longer than 3x the sweep (%.3g): extend the waits' % (T, span))]
    return _finish(kind, x, fit, params, model, checks, 'T %s' % _pm(T, eT, unit))


def rb_decay(m, y, sigma_row=None, kind='rb'):
    """Randomized benchmarking: y = B + A p^m (m: Cliffords per sequence, y: P(ground) per sequence,
    several sequences per m). Params p, A, B; error per Clifford r = (1 - p) / 2 (one qubit) is the
    caller's. Significant when dchi2 >= DCHI2_MIN, 0 < p < 1 and the decay is resolved inside the
    lengths ((1 - p) x max m >= 0.05)."""
    x, y, bad = _pre(kind, m, y, 4)
    if bad:
        return bad
    mmax = float(np.max(x))
    cols = lambda th, xx: np.stack([np.ones_like(xx), np.power(th[0], xx)], axis=1)   # noqa: E731
    g = 1.0 - np.geomspace(1e-6, 0.6, 90)
    fit = vp_fit(x, y, cols, [g[::-1]], [0.3], [1.0 - 1e-9], sigma_row)
    if fit is None:
        return _result(kind, len(x), 'no finite model')
    p, ep = float(fit['theta'][0]), fit['theta_err'][0]
    B, A = fit['coef']
    params = dict(p=[p, _f(ep)], A=[float(A), None], B=[float(B), None],
                  r_clifford=[(1 - p) / 2, None if ep is None or not np.isfinite(ep) else float(ep) / 2])
    model = lambda xx: cols(fit['theta'], np.asarray(xx, float)).dot(fit['coef'])   # noqa: E731
    checks = [(0 < p < 1, 'p %.6f outside (0, 1)' % p),
              ((1 - p) * mmax >= 0.05, 'decay not resolved: (1 - p) x max m = %.3g < 0.05 (longer sequences)'
               % ((1 - p) * mmax)),
              (A > 0, 'amplitude %.3g not positive (P(ground) should fall with m)' % A)]
    return _finish(kind, x, fit, params, model, checks, 'p %s, r per Clifford %s' % (
        _pm(p, ep, digits=5), _pm((1 - p) / 2, None if ep is None else ep / 2, digits=5)))


def damped_cos(x, y, sigma_row=None, f_center=None, f_halfwidth=None, kind='ramsey', unit='us'):
    """y = c + exp(-x / T2) (a cos 2 pi f x + b sin 2 pi f x). The frequency is searched in
    [f_center - f_halfwidth, f_center + f_halfwidth] (default: 0 .. the rows' Nyquist frequency).
    Params frequency (1/unit: MHz for us), T2, contrast, offset."""
    x, y, bad = _pre(kind, x, y, 7)
    if bad:
        return bad
    span, st = float(np.ptp(x)), _steps(x)
    x0 = x[0]
    fnyq = 0.5 / st
    if f_center is not None and f_center > 0:
        hw = f_halfwidth if f_halfwidth else max(0.75 * f_center, 3.0 / span)
        fmin, fmax = max(0.25 / span, f_center - hw), min(fnyq, f_center + hw)
    else:
        fmin, fmax = 0.25 / span, fnyq
    if fmax <= fmin:
        fmin, fmax = 0.25 / span, fnyq

    def cols(th, xx):
        e = np.exp(-(xx - x0) / th[1])
        w = 2 * np.pi * th[0] * (xx - x0)
        return np.stack([np.ones_like(xx), e * np.cos(w), e * np.sin(w)], axis=1)
    gf = _freq_grid(x, fmin, fmax, n=int(min(600, max(80, 12 * span * (fmax - fmin)))))
    gt = np.geomspace(max(st, span / 20.0), 10 * span, 16)
    fit = vp_fit(x, y, cols, [gf, gt], [fmin, 0.5 * st], [fmax, 100 * span], sigma_row)
    if fit is None:
        return _result(kind, len(x), 'no finite model')
    (f, T2), (ef, eT2) = fit['theta'], fit['theta_err']
    c, a, b = fit['coef']
    params = dict(frequency=[float(f), _f(ef)], T2=[float(T2), _f(eT2)], contrast=[float(2 * np.hypot(a, b)), None],
                  offset=[float(c), None])
    model = lambda xx: cols(fit['theta'], np.asarray(xx, float)).dot(fit['coef'])
    edge = (gf[-1] - gf[0]) * 0.01
    checks = [(fmin + edge < f < fmax - edge or f_center is None, 'frequency at the edge of the search band'),
              (T2 >= 1.0 / max(f, 1e-30) * 0.5, 'decays within half a fringe'),
              (T2 >= st, 'T2 shorter than the row step')]
    main = 'frequency %s MHz, T2* %s' % (_pm(f, ef), _pm(T2, eT2, unit))
    d = _finish(kind, x, fit, params, model, checks, main)
    d['search_band'] = [float(fmin), float(fmax)]
    return d


def ramsey(x_us, y, detune_mhz, freq_q_mhz=None, sigma_row=None):
    """Ramsey fit near the artificial detuning, with the qubit frequency it implies: the fringe
    frequency f is |detune -/+ (f_q - f_drive)|, so f_q = f_drive +/- (f - detune) (both
    candidates reported; the sign depends on the phase convention, check with a second detuning)."""
    d = damped_cos(x_us, y, sigma_row=sigma_row, f_center=detune_mhz if detune_mhz else None)
    if d.get('ok') and freq_q_mhz is not None:
        f, ef = d['params']['frequency']
        off = f - abs(detune_mhz or 0.0)
        d['qubit_freq_candidates_MHz'] = [float(freq_q_mhz + off), float(freq_q_mhz - off)]
        d['qubit_freq_error_MHz'] = ef
        d['summary'] += '; f_q = %.4f or %.4f MHz' % (freq_q_mhz + off, freq_q_mhz - off)
    return d


def cos_phase(x_deg, y, sigma_row=None, free_period=True, kind='phase', period0=360.0):
    """y = c + A cos(2 pi x / P - phi0) against a phase x in degrees (a virtual-Z or pulse-phase sweep).
    The fringe's phase phi0 (degrees, -180..180: where it peaks) and contrast 2|A| from the fit with
    the period fixed at period0; with free_period also the period searched near period0 (0.5 .. 2 x),
    which must come out as period0 (the frame / phase word has the scale it claims). Params phase,
    contrast, offset, and period (free fit)."""
    x, y, bad = _pre(kind, x_deg, y, 5)
    if bad:
        return bad
    n = len(x)
    w0 = 2 * np.pi / period0
    A = np.stack([np.ones_like(x), np.cos(w0 * x), np.sin(w0 * x)], axis=1)
    coef, ss = _solve(A, y)
    if coef is None:
        return _result(kind, n, 'singular')
    ss0 = float(np.sum((y - y.mean()) ** 2))
    dof = max(n - 3, 1)
    sig2 = ss / dof
    if sigma_row is not None and np.isfinite(sigma_row) and sigma_row > 0:
        sig2 = max(sig2, float(sigma_row) ** 2)
    sig2 = max(sig2, 1e-30)
    cov = sig2 * np.linalg.inv(A.T.dot(A))
    c, a, b = coef
    amp = float(np.hypot(a, b))
    phi = float(np.degrees(np.arctan2(b, a)))
    # error of atan2(b, a): (a db - b da) / (a^2 + b^2)
    J = np.array([0.0, -b, a]) / max(amp ** 2, 1e-30)
    ephi = float(np.degrees(np.sqrt(max(J.dot(cov).dot(J), 0.0))))
    Ja = np.array([0.0, a, b]) / max(amp, 1e-30)
    eamp = float(np.sqrt(max(Ja.dot(cov).dot(Ja), 0.0)))
    params = dict(phase=[phi, ephi], contrast=[2 * amp, 2 * eamp], offset=[float(c), float(np.sqrt(cov[0, 0]))])
    fit = dict(dchi2=float((ss0 - ss) / sig2), sigma=float(np.sqrt(sig2)))
    model = lambda xx: np.stack([np.ones_like(np.asarray(xx, float)), np.cos(w0 * np.asarray(xx, float)),   # noqa: E731
                                 np.sin(w0 * np.asarray(xx, float))], axis=1).dot(coef)
    checks = [(np.ptp(x) >= 0.9 * period0, 'the phases span less than a period')]
    if free_period:
        cols = lambda th, xx: np.stack([np.ones_like(xx), np.cos(2 * np.pi * xx / th[0]),   # noqa: E731
                                        np.sin(2 * np.pi * xx / th[0])], axis=1)
        g = np.geomspace(0.5 * period0, 2.0 * period0, 120)
        vf = vp_fit(x, y, cols, [g], [0.4 * period0], [2.5 * period0], sigma_row)
        if vf is not None:
            params['period'] = [float(vf['theta'][0]), _f(vf['theta_err'][0])]
    d = _finish(kind, x, fit, params, model, checks, 'phase %s deg, contrast %s%s' % (
        _pm(phi, ephi), _pm(2 * amp, 2 * eamp),
        (', period %s deg' % _pm(*params['period'])) if 'period' in params and params['period'][1] else ''))
    return d


def line_crossing(x, y1, y2, sigma1=None, sigma2=None, kind='crossing'):
    """Straight lines through two signals against the same x (e.g. the DRAG pair against beta) and where
    they cross: x* = (a2 - a1) / (b1 - b2), its error from the fits' covariances. Significant when the
    slopes differ by >= 5 standard errors and x* lies inside the rows. Params crossing, slope_diff, and
    each line's intercept and slope."""
    x = np.asarray(x, float)
    y1, y2 = np.asarray(y1, float), np.asarray(y2, float)
    good = np.isfinite(x) & np.isfinite(y1) & np.isfinite(y2)
    x, y1, y2 = x[good], y1[good], y2[good]
    n = len(x)
    if n < 4 or np.ptp(x) <= 0:
        return _result(kind, n, 'need 4 rows over a range of x')
    A = np.stack([np.ones_like(x), x], axis=1)
    out = []
    for y, s in ((y1, sigma1), (y2, sigma2)):
        coef, ss = _solve(A, y)
        sig2 = ss / max(n - 2, 1)
        if s is not None and np.isfinite(s) and s > 0:
            sig2 = max(sig2, float(s) ** 2)
        out.append((coef, max(sig2, 1e-30) * np.linalg.inv(A.T.dot(A)), sig2))
    (c1, C1, s1), (c2, C2, s2) = out
    db = c1[1] - c2[1]
    edb = float(np.sqrt(C1[1, 1] + C2[1, 1]))
    xs = (c2[0] - c1[0]) / db if db != 0 else np.nan
    # x* = (a2 - a1) / (b1 - b2): gradient in (a1, b1) and (a2, b2)
    g1 = np.array([-1.0 / db, -xs / db]) if db != 0 else np.array([np.nan, np.nan])
    g2 = np.array([1.0 / db, xs / db]) if db != 0 else np.array([np.nan, np.nan])
    exs = float(np.sqrt(max(g1.dot(C1).dot(g1) + g2.dot(C2).dot(g2), 0.0))) if db != 0 else np.nan
    d = _result(kind, n)
    params = dict(crossing=[_f(xs), _f(exs)], slope_diff=[float(db), edb], intercept1=[float(c1[0]), None],
                  slope1=[float(c1[1]), None], intercept2=[float(c2[0]), None], slope2=[float(c2[1]), None])
    bad = []
    if not abs(db) >= 5 * edb:
        bad.append('slopes differ by %.1f standard errors (< 5)' % (abs(db) / edb if edb > 0 else 0))
    if not (np.isfinite(xs) and x.min() <= xs <= x.max()):
        bad.append('crossing %s outside the rows (%.4g .. %.4g)' % (_f(xs), x.min(), x.max()))
    d.update(ok=True, params=params, sigma=float(np.sqrt(max(s1, s2))), significant=not bad, reason='; '.join(bad),
             _model=(lambda xx, c=c1: c[0] + c[1] * np.asarray(xx, float),
                     lambda xx, c=c2: c[0] + c[1] * np.asarray(xx, float)))
    main = 'crossing at %s' % _pm(xs, exs) if np.isfinite(xs) else 'parallel lines'
    d['summary'] = '%s: %s%s' % (kind, main, ' (significant)' if not bad else ' (not significant: %s)' % d['reason'])
    return d


def gauss2_hist(xg, xe, iters=200):
    """Two Gaussians with common centres and widths behind two sets of single-shot values (xg: the
    qubit prepared in g, xe: in e), each set its own mixture weight: EM on both sets together.
    Returns ok, params mu_g, mu_e, sigma_g, sigma_e, w_e_given_g (excited fraction of the g set:
    thermal + preparation), w_g_given_e (decay and pi error), threshold (where the two Gaussians
    are equal, between the centres), snr (|mu_e - mu_g| / mean sigma), and the assignment errors
    at the threshold: from the counts (err_g: g shots above, err_e: e shots below) and from the
    Gaussians alone (overlap error); fidelity = 1 - (err_g + err_e) / 2 from the counts."""
    xg, xe = np.asarray(xg, float), np.asarray(xe, float)
    xg, xe = xg[np.isfinite(xg)], xe[np.isfinite(xe)]
    if len(xg) < 20 or len(xe) < 20:
        return _result('histogram', len(xg) + len(xe), 'need at least 20 shots in each set')
    mg, me = np.median(xg), np.median(xe)
    if me == mg:
        return _result('histogram', len(xg) + len(xe), 'the two sets have the same median')
    s0 = 0.5 * (np.std(xg) + np.std(xe))
    mu = np.array([mg, me], float)
    sd = np.array([s0, s0], float)
    w = np.array([0.05, 0.9])                          # excited weight of each set
    sets = (xg, xe)
    for _ in range(iters):
        num = np.zeros(2)
        den = np.zeros(2)
        var = np.zeros(2)
        rs = []
        for k, xs in enumerate(sets):
            pg = (1 - w[k]) * np.exp(-0.5 * ((xs - mu[0]) / sd[0]) ** 2) / sd[0]
            pe = w[k] * np.exp(-0.5 * ((xs - mu[1]) / sd[1]) ** 2) / sd[1]
            r = pe / np.maximum(pg + pe, 1e-300)
            rs.append(r)
            w[k] = float(np.clip(np.mean(r), 1e-6, 1 - 1e-6))
            num += [np.sum((1 - r) * xs), np.sum(r * xs)]
            den += [np.sum(1 - r), np.sum(r)]
        mu_new = num / np.maximum(den, 1e-12)
        for k, xs in enumerate(sets):
            var += [np.sum((1 - rs[k]) * (xs - mu_new[0]) ** 2), np.sum(rs[k] * (xs - mu_new[1]) ** 2)]
        sd_new = np.sqrt(np.maximum(var / np.maximum(den, 1e-12), 1e-30))
        conv = np.allclose(mu_new, mu, rtol=0, atol=1e-6 * s0) and np.allclose(sd_new, sd, rtol=1e-6)
        mu, sd = mu_new, sd_new
        if conv:
            break
    lo, hi = sorted(mu)
    grid = np.linspace(lo, hi, 2001)
    dgauss = np.exp(-0.5 * ((grid - mu[0]) / sd[0]) ** 2) / sd[0] - np.exp(-0.5 * ((grid - mu[1]) / sd[1]) ** 2) / sd[1]
    thr = float(grid[np.argmin(np.abs(dgauss))])
    up = mu[1] > mu[0]
    from math import erf, sqrt
    tail = lambda m, s: 0.5 * (1 - erf(abs(thr - m) / (s * sqrt(2))))   # noqa: E731
    err_g = float(np.mean(xg >= thr) if up else np.mean(xg < thr))
    err_e = float(np.mean(xe < thr) if up else np.mean(xe >= thr))
    snr = float(abs(mu[1] - mu[0]) / np.mean(sd))
    d = _result('histogram', len(xg) + len(xe))
    params = dict(mu_g=[float(mu[0]), float(sd[0] / np.sqrt(max(len(xg), 1)))],
                  mu_e=[float(mu[1]), float(sd[1] / np.sqrt(max(len(xe), 1)))], sigma_g=[float(sd[0]), None],
                  sigma_e=[float(sd[1]), None], w_e_given_g=[w[0], None], w_g_given_e=[1 - w[1], None],
                  threshold=[thr, None], snr=[snr, None], err_g=[err_g, None], err_e=[err_e, None],
                  overlap_error=[float(tail(mu[0], sd[0]) + tail(mu[1], sd[1])) / 2, None],
                  fidelity=[1 - (err_g + err_e) / 2, None], e_above=[bool(up), None])
    d.update(ok=True, significant=snr >= 2.0, params=params,
             reason='' if snr >= 2.0 else 'separation %.2f sigma (< 2)' % snr,
             summary='histogram: separation %.2f sigma, threshold %.6g, fidelity %.4f (g above %.4f, e below %.4f), '
                     'excited in g %.4f' % (snr, thr, 1 - (err_g + err_e) / 2, err_g, err_e, w[0]))
    return d


def lz_fit(a, p, sigma_row=None, kind='arp'):
    """Adiabatic passage against amplitude: p = c + A (1 - exp(-(a / a0)^2)) (Landau-Zener with the peak
    Rabi rate proportional to a). Params a0 (the amplitude scale), plateau (c + A), offset."""
    x, y, bad = _pre(kind, a, p, 5)
    if bad:
        return bad
    st = _steps(x)
    cols = lambda th, xx: np.stack([np.ones_like(xx), 1 - np.exp(-(xx / th[0]) ** 2)], axis=1)   # noqa: E731
    g = np.geomspace(max(0.3 * st, 1e-6), 2 * max(abs(x[-1]), 1e-6), 60)
    fit = vp_fit(x, y, cols, [g], [0.1 * st], [5 * max(abs(x[-1]), 1e-6)], sigma_row)
    if fit is None:
        return _result(kind, len(x), 'no finite model')
    a0, ea0 = float(fit['theta'][0]), fit['theta_err'][0]
    c, A = fit['coef']
    params = dict(a0=[a0, _f(ea0)], plateau=[float(c + A), None], offset=[float(c), None])
    model = lambda xx: cols(fit['theta'], np.asarray(xx, float)).dot(fit['coef'])   # noqa: E731
    checks = [(a0 <= 0.5 * x[-1], 'a0 %.3g: the plateau is not reached (rows to %.3g)' % (a0, x[-1]))]
    return _finish(kind, x, fit, params, model, checks, 'a0 %s, plateau %.3f' % (_pm(a0, ea0), c + A))


def readout_separation(x, z):
    """roamp: no model; the distance of each row's point from the first row's (the readout
    signal growing with amplitude). Returns ok, params with the row of the largest step."""
    x = np.asarray(x, float)
    z = np.asarray(z)
    good = np.isfinite(x) & np.isfinite(z.real) & np.isfinite(z.imag)
    if np.sum(good) < 2:
        return _result('roamp', int(np.sum(good)), 'fewer than 2 usable rows')
    sep = np.abs(z[good] - z[good][0])
    d = _result('roamp', int(np.sum(good)))
    d.update(ok=True, reason='no model fitted (readout amplitude sweep)', params=dict(
        separation_at_max=[float(sep[-1]), None], amplitude_at_max=[float(x[good][-1]), None]),
        summary='roamp: no fit; |z - z(first row)| from %.3g to %.3g LSB' % (sep.min(), sep.max()))
    return d


def trace_noise(mean, theta=0.0):
    """Noise of a row's window mean from the averaged traces (rows x bins, complex), projected on
    the axis at angle theta: the scatter of adjacent-bin differences (insensitive to a smooth
    signal shape) / sqrt(2 nbins), the median over rows. None if it cannot be judged."""
    try:
        m = np.asarray(mean)
        if m.ndim != 2 or m.shape[1] < 4:
            return None
        p = (m * np.exp(-1j * theta)).real
        s = np.std(np.diff(p, axis=1), axis=1) / np.sqrt(2.0) / np.sqrt(m.shape[1])
        s = s[np.isfinite(s)]
        return float(np.median(s)) if len(s) else None
    except Exception:
        return None


def principal_axis(z):
    """(signal on the principal axis of the rows' points, angle)."""
    z = np.asarray(z, dtype=complex)
    if not np.any(np.isfinite(z)):
        return np.full(z.shape, np.nan), 0.0
    c = z - np.nanmean(z)
    th = 0.5 * np.angle(np.nansum(c ** 2))
    return (c * np.exp(-1j * th)).real, float(th)


def fit_experiment(exp, x, z, sigma_row=None, detune=0.0, freq_q=None, mean=None):
    """The fit(s) for one q2t06 experiment. z: complex per-row means. Returns dict: 'main' (the fit
    whose result is used), plus 'abs' and 'axis' for rspec. Never raises."""
    try:
        sig, th = principal_axis(z)
        s_ax = sigma_row if sigma_row is not None else trace_noise(mean, th)
        if exp == 'rspec':
            fa = lorentzian(x, np.abs(z), s_ax, kind='rspec |z|', unit='MHz')
            fp = lorentzian(x, sig, s_ax, kind='rspec axis', unit='MHz')
            main = fa if (fa.get('significant') or not fp.get('significant')) else fp
            return dict(main=main, abs=fa, axis=fp)
        if exp == 'qspec':
            return dict(main=lorentzian(x, sig, s_ax, kind='qspec', unit='MHz'))
        if exp == 'rabi':
            return dict(main=rabi_amp(x, sig, s_ax))
        if exp == 'rabilen':
            return dict(main=rabi_len(x, sig, s_ax))
        if exp == 't1':
            return dict(main=exp_decay(x, sig, s_ax, kind='t1'))
        if exp == 'ramsey':
            return dict(main=ramsey(x, sig, detune, freq_q, s_ax))
        if exp == 'roamp':
            return dict(main=readout_separation(x, z))
        return dict(main=_result(exp, len(x), 'no fit for this experiment'))
    except Exception as e:   # a fit must never lose the measurement
        return dict(main=_result(exp, len(np.atleast_1d(x)), 'fit failed: %s: %s' % (type(e).__name__, e)))


def jsonable(fit):
    """The fit dict without its model callable (for res.measure)."""
    if isinstance(fit, dict):
        return dict((k, jsonable(v)) for k, v in fit.items() if not k.startswith('_'))
    return fit
