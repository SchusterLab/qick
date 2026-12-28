"""Three levels g, e, f behind a readout that shows two clouds: the analysis shared by the --ef-freq options of q2t21_rb and
q2t22_reset.

Tails. A row ends with one of these pulse sequences before its readout (ge, ef: pi pulses between those levels). f is taken to
lie in the e cloud (the f row, "ge ef", shows whether it does), so the g cloud holds the level that the tail moved to g:
    none: g     ge: e     ef ge: f     ge ef ge: f (g and e swapped on the way: their difference shows the error of the ef pulse)
1 - (weight of the e cloud) of these rows are the populations g, e and f. A readout that shows g as e without changing the state
("misread", probability u) makes their sum 1 - u, whatever the populations are.
"""
from math import erf, sqrt

import numpy as np

TAILS = {'none': (), 'ge': ('ge',), 'ef ge': ('ef', 'ge'), 'ge ef ge': ('ge', 'ef', 'ge'), 'ge ef': ('ge', 'ef'), 'fh ef ge': ('fh', 'ef', 'ge')}
PAIR = dict(ge=(0, 1), ef=(1, 2), fh=(2, 3))     # the levels that a pi pulse swaps


def excited_weight(x, mu, sd):
    """Weight (0 .. 1) of the second Gaussian in ``x`` (centres and widths known), by maximum likelihood, and its error
    (at 0 or 1: where the likelihood has dropped by one standard error's worth)."""
    a, b = (np.exp(-0.5 * ((x - m) / s) ** 2) / s for m, s in zip(mu, sd))
    d = b - a
    mix = lambda w: np.maximum(a + w * d, 1e-300)              # noqa: E731

    def bisect(up):                                            # where ``up`` turns false
        lo, hi = 0.0, 1.0
        for _ in range(50):
            w = (lo + hi) / 2
            lo, hi = (w, hi) if up(w) else (lo, w)
        return (lo + hi) / 2
    w = bisect(lambda w: np.sum(d / mix(w)) > 0)
    if 1e-6 < w < 1 - 1e-6:
        return w, float(1 / np.sqrt(np.sum((d / mix(w)) ** 2)))
    top = np.sum(np.log(mix(w)))
    e = bisect(lambda e: top - np.sum(np.log(mix(abs(round(w) - e)))) < 0.5)
    return float(round(w)), e


def populations(w, dw):
    """From the e weights (and errors) of the rows none, ge, ef ge[, ge ef ge]: dict g, e, f (sum 1), total (1 - misread), their
    errors d.., and x, the error of the ef pulse (0 without the fourth row)."""
    q, dq = 1 - np.asarray(w, float), np.asarray(dw, float)
    x, dx = 0.0, 0.0
    if len(q) > 3 and abs(q[0] - q[1]) > 0.1:                  # third row: f (1 - x) + e x, fourth: f (1 - x) + g x
        x = (q[3] - q[2]) / (q[0] - q[1])
        dx = np.hypot(dq[3], dq[2]) / abs(q[0] - q[1])
    return dict(raw(q[:3], dq[:3], x), x=x, dx=dx)


def raw(q, dq, x):
    x = min(max(x, 0.0), 0.5)                                  # a pulse error cannot be negative
    f = (q[2] - x * q[1]) / (1 - x)
    df = np.hypot(dq[2], x * dq[1]) / (1 - x)
    s = q[0] + q[1] + f
    v = np.array([q[0], q[1], f]) / s
    d = np.array([dq[0], dq[1], df])
    out = dict(total=s, dtotal=float(np.sqrt((d ** 2).sum())))
    for k, n in enumerate('gef'):
        out[n] = float(v[k])
        out['d' + n] = float(np.sqrt(((np.eye(3)[k] - v[k]) ** 2 * d ** 2).sum()) / s)
    p = np.array([1, -1, 0]) - (v[0] - v[1])                   # g - e
    out.update(pol=float(v[0] - v[1]), dpol=float(np.sqrt((p ** 2 * d ** 2).sum()) / s))
    return out


def least_squares(fun, x0, lo, hi, steps=60):
    """Bounded Levenberg fit of residuals fun(x). x, covariance, chi2."""
    x, lo, hi = np.array(x0, float), np.array(lo, float), np.array(hi, float)
    r, lam = fun(x), 1e-3
    for _ in range(steps):
        h = np.maximum(np.abs(x), 1e-3 * (hi - lo)) * 1e-4
        h = np.where(x + h > hi, -h, h)
        J = np.stack([(fun(x + np.eye(len(x))[i] * h[i]) - r) / h[i] for i in range(len(x))], axis=1)
        A, gain = J.T @ J, 0.0
        for _ in range(12):
            n = np.clip(x - np.linalg.pinv(A + lam * np.diag(np.diag(A) + 1e-30)) @ (J.T @ r), lo, hi)
            q = fun(n)
            if q @ q < r @ r:
                gain, x, r, lam = r @ r - q @ q, n, q, lam / 10
                break
            lam *= 10
        if gain < 1e-6:
            break
    return x, np.linalg.pinv(A), float(r @ r)


# ------------------------------------------------------------------------------------------------ rounds of readout and reset
PARAMS = ('e', 'f', 'misread', 'g_to_e', 'e_to_g', 'pi_error', 'pi_error_reset', 'ef_error', 'h', 'fh_error')     # the last two: four levels
TEXT = dict(e='e at rest', f='f at rest', misread='g read as e, state unchanged', g_to_e='g -> e in one readout pulse', e_to_g='e -> g in one readout pulse',
            pi_error='error of the ge pulse, preparation', pi_error_reset='error of the ge pulse, after a decision', ef_error='error of the ef pulse', h='h at rest', fh_error='error of the fh pulse')


def step(rate, t):
    """exp(rate matrix x t) for small rates."""
    B = np.eye(len(rate)) + rate * (t / 16) + rate @ rate * (t * t / 512)
    for _ in range(4):
        B = B @ B
    return B


class Rounds:
    """Probabilities of every pattern of bits of a row: prepare, n times (readout, decision, wait), last readout. Rates in 1/us;
    times in us: dead (readout start to window), win, tail (window end to readout end), ring (from there to the decision),
    after (the conditional pulses). mu, sd: centres and widths of the clouds; mu_f: centre of f on the same axis (default: that of e).
    With 'h' in the parameters there is a fourth level: it reads as f does, lives 2/3 as long, and the readout drives every step up and down
    the ladder in proportion to the level (in the three-level model only between g and e)."""

    def __init__(self, mu, sd, t1, tf, dead, win, tail, ring, after, mu_f=None):
        self.mu, self.sd, self.t1, self.tf, self.t = mu, sd, t1, tf, (dead, win, tail, ring, after)
        self.at = np.array([0.0, 1.0, 1.0 if mu_f is None else (mu_f - mu[0]) / (mu[1] - mu[0])])

    def rest(self, p):
        r = [p['e'], p['f']] + ([p['h']] if 'h' in p else [])
        return np.array([1 - sum(r)] + r)

    def pulses(self, names, p, reset=False):
        """The matrix of pi pulses in this order."""
        N = 4 if 'h' in p else 3
        M = np.eye(N)
        for n in names:
            x = p[n + '_error'] if n != 'ge' else p['pi_error_reset' if reset else 'pi_error']
            a, b = PAIR[n]
            m = np.eye(N)
            m[a, a] = m[b, b] = x
            m[a, b] = m[b, a] = 1 - x
            M = m @ M
        return M

    def kernels(self, p, thr):
        """(H, L, W, wait): state before the readout -> state at the decision, and the bit was 1 (H) or 0 (L); W: the e weight that
        a fit of the clouds shows, per state before the readout; the wait after a decision."""
        rest = self.rest(p)
        N, (g, e, f) = len(rest), rest[:3]
        down, dead, win, tail, ring, after = 1 / self.t1 / (1 + e / g), *self.t
        A, B = np.zeros((N, N)), np.zeros((N, N))
        read = dead + win + tail
        for M, k in ((A, 0.0), (B, 1 / read)):                 # B: during the readout pulse
            steps = [(0, 1, down * e / g + k * p['g_to_e']), (1, 0, down + k * p['e_to_g']), (1, 2, f / e / self.tf), (2, 1, 1 / self.tf)]
            if N == 4:
                u, d = k * p['g_to_e'], k * p['e_to_g']
                steps[2:] = [(1, 2, f / e / self.tf + 2 * u), (2, 1, 1 / self.tf + 2 * d), (2, 3, 1.5 * rest[3] / f / self.tf + 3 * u), (3, 2, 1.5 / self.tf + 3 * d)]
            for a, b, r in steps:
                M[b, a] += r
                M[a, a] -= r
        D, W2, T = step(B, dead), step(B, win / 2), step(A, ring) @ step(B, tail)
        at = np.append(self.at, self.at[2])
        seen = {}
        above = lambda v: 0.5 * (1 - erf((thr - (self.mu[0] + v * (self.mu[1] - self.mu[0]))) / (self.sd[0] + v * (self.sd[1] - self.sd[0])) / sqrt(2)))    # noqa: E731
        H, L, W = np.zeros((N, N)), np.zeros((N, N)), np.zeros(N)
        for a in range(N):
            for b in range(N):
                for c in range(N):
                    v, q = ((a > 0) + 2 * (b > 0) + (c > 0)) / 4, W2[b, a] * W2[c, b]
                    u = p['misread'] if a == 0 else 0.0
                    y = (at[a] + 2 * at[b] + at[c]) / 4
                    for t in (1.0, y):
                        if t not in seen:
                            seen[t] = above(t)
                    h = u * seen[1.0] + (1 - u) * seen[y]
                    H[c, a] += q * h
                    L[c, a] += q * (1 - h)
                    W[a] += q * (u + (1 - u) * v)
        return T @ H @ D, T @ L @ D, W @ D, step(A, after)

    def patterns(self, p, row, thr, ker=None):
        """row: dict(tail, policy (pulses after a 1; None: no decision), rounds[, after0: pulses after a 1 that follows a 0]). (probability of each pattern, first round = highest
        bit; e weight that the clouds of the last readout show)"""
        H, L, W, wait = ker or self.kernels(p, thr)
        q = (self.pulses(row['tail'], p) @ self.rest(p))[None]
        X = wait @ (self.pulses(row['policy'], p, True) if row['policy'] else np.eye(len(H)))
        Y = wait @ self.pulses(row['after0'], p, True) if row['policy'] and row.get('after0') else X
        for _ in range(row['rounds']):                         # histories: the last bit is the lowest of the index
            one = q @ (X @ H).T
            if len(q) > 1:
                one[::2] = q[::2] @ (Y @ H).T
            q = np.stack([q @ (wait @ L).T, one], axis=1).reshape(-1, len(H))
        return np.stack([(q @ L.T).sum(axis=1), (q @ H.T).sum(axis=1)], axis=1).ravel(), float((q @ W).sum())

    def fit(self, data, start, fixed=()):
        """data: [(row, thr, counts of the patterns)]. Maximum likelihood (scoring). {parameter: (value, error)}, chi2, degrees."""
        names = [n for n in PARAMS if n in start and n not in fixed]
        x = np.array([start[n] for n in names])
        hi = np.array([0.6 if n in ('e', 'f', 'h') else 0.4 for n in names])

        def P(x):
            p = dict(start, **dict(zip(names, x)))
            ks = {t: self.kernels(p, t) for t in {t for _, t, _ in data}}
            return np.maximum(np.concatenate([self.patterns(p, r, t, ks[t])[0] for r, t, _ in data]), 1e-9)
        n = np.concatenate([c for _, _, c in data]).astype(float)
        N = np.concatenate([np.full(len(c), np.sum(c), float) for _, _, c in data])
        ll, q, lam = -np.inf, P(x), 1e-3
        ll = float(n @ np.log(q))
        for _ in range(40):
            h = np.full(len(x), 1e-5)
            D = np.stack([(P(x + np.eye(len(x))[i] * h[i]) - q) / h[i] for i in range(len(x))], axis=1)
            info, up = (D * (N / q)[:, None]).T @ D, D.T @ (n / q)
            free, gain = ~((x <= 1e-7) & (up < 0)), 0.0        # at zero and wanting to go below: leave it there
            for _ in range(10):
                d = np.zeros(len(x))
                A = info[np.ix_(free, free)]
                d[free] = np.linalg.pinv(A + lam * np.diag(np.diag(A))) @ up[free]
                y = np.clip(x + d, 0, hi)
                r = P(y)
                l2 = float(n @ np.log(r))
                if l2 > ll:
                    gain, x, q, ll, lam = l2 - ll, y, r, l2, lam / 10
                    break
                lam *= 10
            if gain < 1e-4:
                break
        err = np.sqrt(np.diag(np.linalg.pinv(info)))
        some = N * q >= 5
        chi2 = float((((n - N * q) ** 2 / (N * q))[some]).sum())
        out = {m: (float(start[m]), 0.0) for m in fixed}
        out.update({m: (float(a), float(b)) for m, a, b in zip(names, x, err)})
        return out, chi2, int(some.sum()) - len(data) - len(names)

    def budget(self, p, policy, rounds, thr):
        """The e weight left by this reset from rest, and how much lower it is without each mechanism in turn."""
        def left(p, r=self, t=thr):
            return r.patterns(p, dict(tail=(), policy=policy, rounds=rounds), t)[1]
        all_, out = left(p), {}
        far = Rounds((self.mu[0], self.mu[1]), (1e-3 * self.sd[0], 1e-3 * self.sd[1]), self.t1, self.tf, *self.t)
        still = Rounds(self.mu, self.sd, 1e9, 1e9, *self.t)
        out['f at rest (not moved by a ge pulse)'] = all_ - left(dict(p, f=1e-9))
        if 'h' in p:
            out['h at rest'] = all_ - left(dict(p, h=1e-9))
        out['wrong decisions (overlap of the clouds)'] = all_ - left(p, far, sum(self.mu) / 2)
        out['g read as e'] = all_ - left(dict(p, misread=0.0))
        out['transitions driven by the readout'] = all_ - left(dict(p, g_to_e=0.0, e_to_g=0.0))
        out['T1 and heating'] = all_ - left(p, still)
        out['errors of the conditional pulses'] = all_ - left(dict(p, pi_error_reset=0.0, ef_error=0.0, **({'fh_error': 0.0} if 'h' in p else {})))
        return all_, out


# ------------------------------------------------------------------------------------------------ three clouds
def tail_matrices(tails, ef_error=0.0):
    """For each row's pulses: state at rest (column) -> state at the readout (row of the matrix)."""
    x = ef_error
    m = dict(ge=np.array([[0, 1, 0], [1, 0, 0], [0, 0, 1.0]]), ef=np.array([[1, 0, 0], [0, x, 1 - x], [0, 1 - x, x]]))
    out = []
    for t in tails:
        M = np.eye(3)
        for n in t:
            M = m[n] @ M
        out.append(M)
    return np.array(out)


def three_clouds(z1, z2, row, R, pop, free, iters=300, tol=1e-3):
    """g, e and f as three round clouds of one width in the I-Q plane, from shots with two readouts. z1, z2: I + jQ; row: index into R
    (tail_matrices). The first readout's weights are R[row] @ pop, the second's follow from the first state by a free 3 x 3 matrix T
    (from, to). Maximum likelihood by EM. ``free``: the populations at rest too. dict mu (3 centres), s, T, dT, pop, weight (shots
    per state in the first readout)."""
    unit = np.std(z1)
    z1, z2, n = z1 / unit, z2 / unit, len(z1)
    mu = np.linalg.lstsq(R @ pop, np.array([z1[row == k].mean() for k in range(len(R))]), rcond=None)[0]
    s, T, old = 0.5, np.full((3, 3), 0.03) + 0.91 * np.eye(3), -np.inf
    pop = np.asarray(pop, float)
    dens = lambda z: np.exp(-((z.real[:, None] - mu.real) ** 2 + (z.imag[:, None] - mu.imag) ** 2) / (2 * s * s)) / (s * s)      # noqa: E731
    for _ in range(iters):
        a, b = (R @ pop)[row] * dens(z1), dens(z2)
        q = a @ T
        tot = np.maximum((q * b).sum(axis=1), 1e-300)
        w1, w2 = a * (b @ T.T) / tot[:, None], q * b / tot[:, None]
        J = T * (a.T @ (b / tot[:, None]))                     # expected number of (from, to)
        ll = float(np.log(tot).sum())
        T = J / np.maximum(J.sum(axis=1, keepdims=True), 1e-9)
        mu = (w1.T @ z1 + w2.T @ z2) / np.maximum((w1 + w2).sum(axis=0), 1e-9)
        s = float(np.sqrt(((w1 * abs(z1[:, None] - mu) ** 2).sum() + (w2 * abs(z2[:, None] - mu) ** 2).sum()) / (4 * n)))
        if free:                                               # every row's states carried back through its pulses
            c = np.zeros(3)
            for k, M in enumerate(R):
                v = M * pop
                c += w1[row == k].sum(axis=0) @ (v / np.maximum(v.sum(axis=1, keepdims=True), 1e-12))
            pop = c / c.sum()
        if ll - old < tol:
            break
        old = ll
    weight = J.sum(axis=1)
    return dict(mu=mu * unit, s=s * unit, T=T, dT=np.sqrt(np.maximum(T * (1 - T), 1 / weight[:, None]) / weight[:, None]), pop=pop, weight=weight)
