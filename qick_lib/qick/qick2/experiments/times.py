"""The timetable: what a program plays and when, as text and as data. It is read from the compiled program (what the tones will really do), like the picture."""
import numpy as np


class Times(list):
    """A list of dicts, one per pulse and recording window, in order of time: ``start``, ``end`` (us), ``tone``, ``line``, ``plays``, ``gain``, ``phase`` (deg),
    ``freq`` (MHz), ``when``: '' always, 'e' or 'g': only for that outcome, and ``swept``: which of gain, phase and freq change in the sweep (a * in the table). ``print(...)`` shows it as a table; ``of('s4')`` keeps one line's."""
    head = ''

    def of(self, line):
        """The rows of one line (a name or the line itself)."""
        line = getattr(line, 'name', line)
        out = Times(x for x in self if x['line'] == line)
        out.head = self.head
        return out

    def __str__(self, most=60):
        rows = [('start us', 'end us', 'tone', 'line', 'plays', 'gain', 'phase', 'MHz')]
        for x in self:
            num = lambda k, f: '' if x[k] is None else f % x[k] + ('*' if k in x['swept'] else '')                  # noqa: E731
            rows.append(('%.4f' % x['start'], '%.4f' % x['end'], x['tone'], x['line'], x['plays'] + (' if ' + x['when'] if x['when'] else ''),
                         num('gain', '%.4g'), num('phase', '%.1f'), num('freq', '%.3f')))
        cut = len(rows) - 1 > most
        shown = rows[:most - 9] + rows[-10:] if cut else rows
        w = [max(len(r[k]) for r in shown) for k in range(8)]
        out = ['  '.join(c.rjust(n) if k in (0, 1, 5, 6, 7) else c.ljust(n) for k, (c, n) in enumerate(zip(r, w))).rstrip() for r in shown]
        if cut:
            out.insert(most - 9, '   ... %d more' % (len(rows) - len(shown)))
        return '\n'.join(([self.head] if self.head else []) + out)

    __repr__ = __str__


def times(p, at=1.0):
    """The timetable of a program at one point of its sweep, 0 (first) to 1 (last; of two sweeps the second runs inside the first)."""
    plan = p.plan()
    out, n2 = _row(p, plan, at), p.sweeps[1].points if len(p.sweeps) == 2 else 1
    for x in out:
        x['swept'] = []
    for k in {0, 1, n2} if p.sweeps else ():                                     # against the first points: an end of a sweep alone can hide it (360 degrees)
        for x, y, z in zip(out, _row(p, plan, k=k), _row(p, plan, k=0)):
            x['swept'] += [f for f in ('gain', 'phase', 'freq') if y[f] is not None and z[f] is not None and abs(y[f] - z[f]) > 1e-6 and f not in x['swept']]
    if any(x['swept'] for x in out):
        out.head += '; * changes in the sweep'
    return out


def _row(p, plan, at=1.0, k=None):
    g, k = plan.c.g, int(round(at * (len(plan.rows) - 1))) if k is None else min(k, len(plan.rows) - 1)
    r, tones, read = plan.rows[k], p.setup.desc['tones'], plan.c.read['index']
    reads = [d for d in p.items if d['kind'] == 'measure']
    trains, n = {}, 0
    for d in p.items:
        if d['kind'] == 'train':
            base = d['name'] if not n else '%s%d' % (d['name'], n + 1)
            trains.update({'%s.%d' % (base, j): (u, x.name or x.shape) for j, (u, x) in enumerate(zip(d['uniq'], d['plays']))})
            n += 1

    def which(j):
        m = reads[j]['m']
        return ' ' + m.name if m.name else ' (reset)' if m.hidden else ''
    recs = {}
    for t, a, q in r['pulses'] + [(t, a, q) for _, t, rec, _ in r['decide'] for a, q in rec]:
        if q.get('dur') and t < len(tones):
            recs.setdefault(t, []).append((a, q))
    out = Times()
    for t, a, m, name, cond in r['marks']:
        if name == 'ro_until':
            line, plays = next(d['line'].name for d in p.items if d['kind'] == 'until'), 'read (until g)'
        elif name == 'ro' or name.startswith('ro_'):
            j = len(reads) - 1 if name == 'ro' else int(name.rsplit('m', 1)[1]) if name.startswith('ro_m') else 0
            line, plays = reads[j]['line'].name, 'read' + which(j)
        elif name in trains:
            line, plays = trains[name]
        else:
            line, plays = name.split('#')[0].split('.', 1) if '.' in name else ('', name)
        mine = [(b, q) for b, q in recs.get(t, []) if a <= b < a + m]
        b, q = min(mine, key=lambda x: x[0]) if mine else (None, {})
        real = (r['played'].get(name) or {}).get('freq')
        phase = r['ledger'].get((t, b), q.get('phase'))                          # (where a phase frame holds it)
        out.append(dict(start=a / g, end=(a + m) / g, tone=tones[t]['name'], line=line, plays=plays,
                        gain=max((abs(x['gain']) for _, x in mine), default=0) / 32767 * (-1 if q.get('gain', 0) < 0 else 1) if mine else None,
                        phase=None if phase is None else (round(phase / 2 ** 32 * 360, 3) % 360), freq=real if real is not None else q['freq'] / 2 ** 32 * plan.c.fs if q else None, when=cond))
    for w in [w for w in r['wins'] if w['kind'] == 'u']:
        out.append(dict(start=w['t'] / g, end=(w['t'] + w['length']) / g, tone=plan.c.adc['name'], line=next(d['line'].name for d in p.items if d['kind'] == 'until'), plays='record (until g)', gain=None, phase=None, freq=None, when=''))
    for j, w in enumerate([w for w in r['wins'] if w['kind'] != 'u'][-len(reads):]):
        out.append(dict(start=w['t'] / g, end=(w['t'] + w['length']) / g, tone=plan.c.adc['name'], line=reads[j]['line'].name, plays='record' + which(j), gain=None, phase=None, freq=None, when=''))
    for t, a, q in r['pulses']:
        if t >= len(tones):
            out.append(dict(start=a / g, end=(a + q['dur'] // 16) / g, tone=plan.c.out_name(t), line='', plays='trigger', gain=None, phase=None, freq=None, when=''))
    out.sort(key=lambda x: (round(x['start'], 6), x['tone']))
    if p.sweeps:
        n2 = p.sweeps[1].points if len(p.sweeps) == 2 else 1
        ks = [k // n2, k % n2]
        out.head = 'at %s of the sweep: %s' % ({0: 'the first point', 1: 'the last point'}.get(at, 'point %d' % k), ', '.join('%s = %.6g' % (s.name, np.atleast_1d(s.values)[i]) for s, i in zip(p.sweeps, ks)))
    if r['until']:
        out.head += (out.head and '; ') + 'every round of reset(until=..) is listed: what follows comes earlier by those that are not needed'
    if p.scans:
        out.head += (out.head and '; ') + 'scan: ' + ', '.join('%s = %s' % (a, (p._scan or {}).get(a, v[0])) for a, v in p.scans.items())
    return out
