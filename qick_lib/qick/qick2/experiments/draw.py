"""Pictures of programs (what the compiler makes, not what was meant) and of results. Needs matplotlib."""
import numpy as np

from .core import Swept

COLORS = ['#2a78d6', '#d9572b', '#2f9e6e', '#8a5bd1', '#c98a00', '#c2417f', '#4b7f8c', '#7a7a7a']


def _pyplot():
    try:
        import matplotlib.pyplot as plt
    except ImportError:
        raise ImportError('pictures need matplotlib: pip install matplotlib') from None
    return plt


def _squeeze(busy, keep):
    """Time on paper: pauses longer than ``keep`` are cut to it. Gives (function, [(where, how long), ..])."""
    xs, ys, cuts, end, y = [], [], [], None, 0.0
    for a, b in sorted(busy):
        if end is None:
            xs, ys, end = [a], [0.0], a
        if a > end:
            gap = a - end
            if gap > 1.5 * keep:
                cuts.append((y + keep / 2, gap))
                y += keep
            else:
                y += gap
            xs.append(a)
            ys.append(y)
            end = a
        if b > end:
            y += b - end
            end = b
            xs.append(b)
            ys.append(y)
    return (lambda t: np.interp(t, xs, ys)), cuts


def _labels(p):
    """What the pulses of a train are called: their lines."""
    out, n = {}, 0
    for d in p.items:
        for x in [d]:
            if x['kind'] == 'train':
                name = x['name'] if not n else '%s%d' % (x['name'], n + 1)
                out.update({'%s.%d' % (name, k): u for k, u in enumerate(x['uniq'])})
                n += 1
    return out


def draw(p, at=1.0, ax=None, title=None, unit=None):
    """One shot of the program, a lane per tone: the envelopes as they are played, the readout windows, and pauses cut short (their length is written).
    at: which point of the sweep, 0 to 1. A pulse that changes in the sweep shows its first shape as a thin line. Returns the axes."""
    plt = _pyplot()
    plan = p.plan()
    g, n = plan.c.g, len(plan.rows)
    first, r = plan.rows[0], plan.rows[int(round(at * (n - 1)))]
    same = len(first['marks']) == len(r['marks'])                                # the same items at both ends of the sweep
    tones, read, called = p.setup.desc['tones'], plan.c.read['index'], _labels(p)

    def label(name):
        return 'read' if name in ('ro', 'ro_rst', 'ro_until') or name.startswith('ro_m') else called.get(name) or name.split('#')[0].split('.', 1)[-1]
    lanes = []
    for t in [m[0] for m in r['marks']] + [q[0] for q in r['pulses'] if q[0] >= len(tones)]:
        if t not in lanes:
            lanes.append(t)
    lanes = [t for t in lanes if t != read] + [read]
    row = {t: len(lanes) - 1 - k for k, t in enumerate(lanes)}
    if ax is None:
        _, ax = plt.subplots(figsize=(9, 0.9 * (len(lanes) + 1) + 0.9), constrained_layout=True)
    busy = [(a / g, (a + m) / g) for _, a, m, _, _ in r['marks']] + [(w['t'] / g, (w['t'] + w['length']) / g) for w in r['wins']]
    busy += [(a / g, (a + q['dur'] // 16) / g) for t, a, q in r['pulses'] if t >= len(tones)]
    size = [b - a for a, b in busy]
    to, cuts = _squeeze(busy, 0.35 * max(min(size) * 4, sum(size) / 4))
    colors = {'read': '#555555'}
    for m in r['marks']:
        colors.setdefault(label(m[3]), COLORS[(len(colors) - 1) % len(COLORS)])
    full = {t: max([abs(q['gain']) for x in (first, r) for i, _, q in x['pulses'] if i == t and q.get('dur')] + [abs(q['gain']) for _, i, rec, _ in r['decide'] for _, q in rec if i == t] + [1])
            for t in lanes}

    def shape(x, m):
        """(us from the pulse's start, height) of a mark of row x."""
        t, a, k, _, _ = m
        recs = [(b, q) for i, b, q in x['pulses'] if i == t and a <= b < a + k and q.get('dur')]
        recs += [(b, q) for _, i, rec, _ in x['decide'] for b, q in rec if i == t and a <= b < a + k]
        xs, ys = [0.0], [0.0]
        for b, q in sorted(recs, key=lambda y: y[0]):
            e = plan.envelopes[t][16 * q['env']:16 * q['env'] + q['dur']]
            s = max(1, len(e) // 200)
            xs += list((b - a) / g + np.arange(0, len(e), s) / plan.c.fs)
            ys += list(np.abs(e[::s]) / 32767 * abs(q['gain']) / full[t])
        return np.array(xs + [k / g]), np.array(ys + [0.0])
    width = float(to(max(b for _, b in busy))) or 1.0
    texts = {}
    for k, m in enumerate(r['marks']):
        t, a, _, name, cond = m
        x, y = shape(r, m)
        c, y0 = colors[label(name)], row[t]
        ax.fill_between(to(a / g + x), y0, y0 + 0.72 * y, color=c, alpha=0.3, lw=0)
        ax.plot(to(a / g + x), y0 + 0.72 * y, color=c, lw=1.3, ls='--' if cond else '-')
        if same and t != read:
            x1, y1 = shape(first, first['marks'][k])
            if len(x1) != len(x) or not np.allclose(y1, y, atol=0.01):
                ax.plot(to(a / g + np.minimum(x1, x[-1])), y0 + 0.72 * y1, color=c, lw=0.8, ls=':')
        mid, text = float(to(a / g + x[-1] / 2)), label(name) + (' if ' + cond if cond else '')
        texts.setdefault(t, []).append((mid, text))
    for w in r['wins']:
        ax.plot(to(np.array([w['t'], w['t'] + w['length']]) / g), [row[read] - 0.12] * 2, color='#222222', lw=4, solid_capstyle='butt')
    for i, b, q in r['pulses']:
        if i >= len(tones):
            ax.fill_between(to(np.array([b, b + q['dur'] // 16]) / g), row[i], row[i] + 0.6, color='#555555', alpha=0.5, lw=0)
    legend = False
    for t, x in texts.items():
        x.sort()
        if all(b[0] - a[0] > 0.006 * width * (2 + len(a[1]) + len(b[1])) for a, b in zip(x, x[1:])):
            for mid, text in x:
                ax.text(mid, row[t] + 0.77, text, ha='center', va='bottom', fontsize=8)
        else:
            legend = True                                                        # no room on this lane: the colors are explained instead
    if legend:
        from matplotlib.patches import Patch
        ax.legend(handles=[Patch(color=c, alpha=0.6, label=x) for x, c in colors.items() if x != 'read'], fontsize=8, ncol=8, loc='upper right', bbox_to_anchor=(1, 1.22), frameon=False)
    gaps = _gaps(first['marks'], g) if same else []
    for (x, gap), other in zip(cuts, _match(cuts, _gaps(r['marks'], g), gaps)):
        ax.axvline(x, color='#999999', lw=0.8, ls=(0, (2, 3)))
        ax.text(x, len(lanes) + 0.02, _time(gap) if other is None or abs(other - gap) < 1e-3 else '%s to %s' % (_time(other), _time(gap)), ha='center', va='bottom', fontsize=8, color='#444444')
    ax.set_yticks([row[t] for t in lanes])
    ax.set_yticklabels(['%s\n(%s)' % (', '.join(u), plan.c.out_name(t)) if (u := p.setup.users(plan.c.out_name(t))) else plan.c.out_name(t) for t in lanes], fontsize=8)
    ax.set_ylim(-0.3, len(lanes) + 0.25)
    ax.set_xlim(-0.01 * width, 1.01 * width)
    keep = []
    for t in sorted({a / g for _, a, *_ in r['marks']} | {max(b for _, b in busy)}):
        if not keep or to(t) - to(keep[-1]) > 0.08 * width:
            keep.append(t)
    ax.set_xticks([float(to(t)) for t in keep])
    ax.set_xticklabels(['%.4g' % round(t, 3) for t in keep])
    ax.set_xlabel('time in the shot (us)' + (', pauses cut short' if cuts else ''))
    for s in ('top', 'right', 'left'):
        ax.spines[s].set_visible(False)
    ax.tick_params(axis='y', length=0)
    unit = dict({s.name: 'us' for d in p.items if d['kind'] == 'wait' and isinstance(d['t'], Swept) for s in [d['t'].sweep]}, **(unit or {}))
    notes = ['%s %g to %g%s' % (s.name, s.start, s.stop, ' ' + unit[s.name] if s.name in (unit or {}) else '') for s in p.sweeps] + ['%s = %s' % (k, (p._scan or {}).get(k, v[0])) for k, v in p.scans.items()]
    ax.set_title('  '.join(x for x in (title, '(%s%s)' % (', '.join(notes), '; drawn at the end of the sweep' if p.sweeps and at == 1 else '') if notes else '') if x), fontsize=10, loc='left')
    return ax


def _gaps(marks, g):
    """Pauses between items that follow each other, in order."""
    out, end = [], None
    for _, a, n, _, _ in sorted(marks, key=lambda m: m[1]):
        if end is not None:
            out.append(max(0, a - end) / g)
        end = max(end or 0, a + n)
    return out


def _match(cuts, now, first):
    """For each pause that was cut, how long it is at the first point of the sweep (None: not known)."""
    out, k = [], 0
    for _, gap in cuts:
        while k < len(now) and abs(now[k] - gap) > 0.02 * gap + 0.01:
            k += 1
        out.append(first[k] if k < len(now) and len(first) == len(now) else None)
        k += 1
    return out


def _time(us):
    return '0' if us == 0 else '%.3g us' % us if us >= 1 else '%.3g ns' % (us * 1e3)


UNITS = dict(freq=' MHz', T1=' us', T2=' us')
LABEL = dict(population='excited population', projected='signal', amplitude='|S|', phase='phase (deg)', quadratures='I, Q')


def plot(r, ax=None, show=None):
    """The result the way the experiment shows it, with its fit. Returns the axes."""
    plt = _pyplot()
    show = show or r._ready.kind.show
    if ax is None:
        _, ax = plt.subplots(figsize=(6, 3.8), constrained_layout=True)
    names, unit = list(r.axes), dict(r._ready.kind.unit)
    ref = r._low[0].axis.get('x')
    if ref and r._sweeps:
        unit.setdefault(next(iter(r._sweeps)), {'time': 'us', 'length': 'us', 'freq': 'MHz', 'phase': 'deg', 'gain': 'of full scale'}.get('time' if ref[0] == 'time' else ref[2], ''))
    lab = lambda n: '%s (%s)' % (n, unit[n]) if unit.get(n) else n                 # noqa: E731
    if show == 'shots' and r.shots is not None:
        z = r.shots.reshape(-1, r.shots.shape[-1])
        for k, s in enumerate(z[:6]):
            ax.plot(s.real[:4000], s.imag[:4000], '.', ms=2, alpha=0.35, color=COLORS[k], label='%s' % r.x[k] if len(z) > 1 else None)
        ax.set_aspect('equal')
        ax.set_xlabel('I')
        ax.set_ylabel('Q')
        if len(z) > 1:
            ax.legend(title=names[-1], markerscale=5, fontsize=8)
    else:
        show, y = r.view('auto' if show == 'shots' else show)
        x = r.x
        numbers = np.asarray(x).dtype != object
        pos = np.asarray(x, float) if numbers and not np.iscomplexobj(x) else np.arange(len(x))
        if r.axes and np.iscomplexobj(x):                                        # a scan of complex numbers: the plane
            z = np.real(y).reshape(-1, len(x)).mean(0)
            im = ax.scatter(np.real(x), np.imag(x), c=z, cmap='viridis', s=60)
            ax.figure.colorbar(im, ax=ax, label=LABEL.get(show, show))
            ax.set_aspect('equal')
            ax.set_xlabel('Re %s' % names[-1])
            ax.set_ylabel('Im %s' % names[-1])
            ax.set_title('%s on %s' % (r.experiment, r.line.name), fontsize=10, loc='left')
            return ax
        if not r.axes:
            y = np.atleast_1d(y)
            ax.plot([0], [np.real(y).ravel()[0]], 'o', color=COLORS[0])
            ax.set_xticks([])
        elif y.ndim == 1 and np.iscomplexobj(y):
            ax.plot(pos, y.real, '.-', color=COLORS[0], lw=0.8, label='I')
            ax.plot(pos, y.imag, '.-', color=COLORS[1], lw=0.8, label='Q')
            ax.legend(fontsize=8)
        elif y.ndim == 1:
            ax.plot(pos, y, 'o', ms=3.5, color=COLORS[0])
        elif y.ndim == 2 and not r._ready.kind.curves and y.shape[0] > 4 and y.shape[1] > 4 and not np.iscomplexobj(y) and numbers:
            im = ax.pcolormesh(pos, np.asarray(list(r.axes.values())[-2], float), y, shading='nearest', cmap='viridis')
            ax.figure.colorbar(im, ax=ax, label=LABEL.get(show, show))
        else:
            z = np.real(y).reshape(-1, y.shape[-1])
            keys = [str(v) for v in list(r.axes.values())[-2]] if y.ndim == 2 else [''] * len(z)
            for k, v in enumerate(z):
                ax.plot(pos if numbers else pos + 0.12 * (k - (len(z) - 1) / 2), v, 'o-' if numbers else 'o', ms=3 if numbers else 7, lw=0.8, color=COLORS[k % len(COLORS)], alpha=0.8 if len(z) < 5 else 0.35,
                        label=keys[k] if len(z) < 9 else None)
        if not numbers:
            ax.set_xticks(pos, [str(v) for v in x])
            ax.set_xlim(-0.6, len(pos) - 0.4)
        if r.axes:
            ax.set_xlabel(lab(names[-1]))
        ax.set_ylabel(lab(names[-2]) if y.ndim == 2 and ax.collections and y.shape[0] > 4 and y.shape[1] > 4 and not np.iscomplexobj(y) else LABEL.get(show, show))
        if r.fit and r.progress == 1 and y.ndim >= 1 and numbers and len(pos) > 1:
            f = r.fit._last
            if y.ndim == 1 or getattr(f, 'y', y).ndim == 1 and not ax.collections:
                xx = np.linspace(pos.min(), pos.max(), 400)
                if y.ndim > 1 and len(f.y) == len(pos):
                    ax.plot(pos, f.y, 'o', ms=6, color='#222222', label='mean')
                ax.plot(xx, f.curve(xx), '-', color=COLORS[1] if y.ndim == 1 else '#222222', lw=1.4, alpha=1 if f.ok else 0.4, label='fit')
        if y.ndim == 2 and not ax.collections and len(y) < 9:
            ax.legend(title=names[-2], fontsize=8, title_fontsize=8)
    t = '%s on %s' % (r.experiment, r.line.name)
    if r.progress < 1:
        t += ', %.0f%%' % (100 * r.progress)
    elif r.fit and not r.fit.ok:
        t += ': fit not trusted'
    elif r.values or r.proposals:
        v = dict(r.values) or {k.split('.', 1)[1]: v for k, v in r.proposals.items()}
        t += ': ' + ', '.join('%s = %s' % (k, '%.7g' % v if k.endswith('freq') else '%.3g' % v) + next((u for e, u in UNITS.items() if k.split('_')[0].split('.')[-1] == e), '') for k, v in list(v.items())[:2] if isinstance(v, (int, float, np.floating)))
    ax.set_title(t if len(t) < 70 else t.rsplit(', ', 1)[0], fontsize=10, loc='left')
    for s in ('top', 'right'):
        ax.spines[s].set_visible(False)
    return ax
