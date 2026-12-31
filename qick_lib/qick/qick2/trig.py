"""Digital (trigger) outputs of a QICK II image ([[triggers]] in its configuration; slab/notes/qick2-triggers.md).

A trigger output is a tone player whose pulses set pins (firmware/qick2/hdl/q2_dig.sv): the pulse's gain is the pattern
(bit k: pin k of the output is high), its duration, in whole G cycles, how long; between pulses the pins are low. Blocks, loops,
slots (the pattern may be one), timed starts and branches on result bits are those of any player. Its command target is
desc['triggers'][k]['target'] (after the tones and the readouts). Needs no pynq.

    tb = trig.tables([(0, 50, [0]), (20, 100, [1])])           # (start, length, pins) in G cycles; they may overlap
    q2.load_tables('trig0', tb);  q2.start_at('trig0', 0, t)   # the pins of a pulse at t move with the DAC word of a tone's pulse at t
"""
from .player_emu import Fixed, Tables

REGS = dict(ID=0x00, INFO=0x04, INVERT=0x08, FORCE=0x0C, STATUS=0x10)      # q2_dig
DIG_ID = 0x51324447                                                        # "Q2DG"
LONGEST = 59000           # G cycles of one record (the word has 16 bits; seq.py's blocks reach 60000): longer pulses are several, back to back


def triggers(desc):
    return desc.get('triggers') or []


def find(desc, x):
    """The trigger output with this name or command target, or None."""
    for t in triggers(desc):
        if t['name'] == x or (not isinstance(x, str) and t['target'] == x):
            return t
    return None


def mask(t, pins):
    """The pattern of some pins of output ``t`` (description entry): positions (0 the first of its list) or names; None: all."""
    if pins is None:
        return (1 << len(t['pins'])) - 1
    m = 0
    for p in [pins] if isinstance(pins, (int, str)) else pins:
        if isinstance(p, str) and p in t['pins']:
            p = t['pins'].index(p)
        if isinstance(p, str) or not 0 <= p < len(t['pins']):
            raise ValueError('trigger output %s has no pin %r; it has %s (or 0..%d)' % (t['name'], p, ', '.join(t['pins']), len(t['pins']) - 1))
        m |= 1 << p
    return m


def merge(pulses):
    """Pulses (start, length, mask), in any order and overlapping, as the player's records: [(start, length, mask)] one after the other,
    a pin high while any of its pulses is. A pin that stays high from one record to the next does not glitch."""
    ev = {}
    for at, n, m in pulses:
        if n < 1:
            raise ValueError('a trigger pulse is at least one cycle long, not %r' % (n,))
        for t, s in ((at, 1), (at + n, -1)):
            for k in range(8):
                if m >> k & 1:
                    e = ev.setdefault(t, [0] * 8)
                    e[k] += s
    out, high, cur, t0 = [], [0] * 8, 0, None
    for t in sorted(ev):
        high = [a + b for a, b in zip(high, ev[t])]
        new = sum(1 << k for k in range(8) if high[k])
        if new == cur:
            continue
        if cur:
            out += [(x, min(LONGEST, t - x), cur) for x in range(t0, t, LONGEST)]
        t0, cur = t, new
    return out


def tables(pulses, cfg=None, tb=None, reps=1, length=None):
    """Player tables with one more block that plays ``pulses``: [(start, length, pins mask or list of pin positions)], G cycles."""
    from .player_drv import default_cfg
    tb = tb or Tables(cfg or default_cfg())
    m = lambda x: x if isinstance(x, int) else sum(1 << p for p in set(x))        # noqa: E731
    rec = merge([(at, n, m(p)) for at, n, p in pulses])
    if not rec:
        raise ValueError('no trigger pulse')
    ids = {}
    for at, n, x in rec:
        if (n, x) not in ids:
            ids[n, x] = tb.pulse(gain=x, dur=16 * n)
    end = max(at + n for at, n, _ in rec)
    tb.block([(ids[n, x], at) for at, n, x in rec], length=length or max(8, end if reps > 1 else rec[-1][0] + 2), reps=reps)
    return tb


def edges(records, npins=8, invert=0, start=None):
    """Pin levels from records (start, length, pattern) in time: [(time, levels)], one entry per change (the levels before the first are
    the idle ones, ``invert``)."""
    out, cur, m = [], invert, (1 << npins) - 1
    end = None
    for at, n, pat in records:
        if end is not None and at > end and cur != invert:
            out.append((end, invert))
            cur = invert
        lv = (pat & m) ^ invert
        if lv != cur:
            out.append((at, lv))
            cur = lv
        end = at + n
    if cur != invert:
        out.append((end, invert))
    return out


def records(res):
    """(start, length in G cycles, pattern) of an emulator result's pulses, in the player's time (from its t0)."""
    t0 = getattr(res, 't0', 0)
    return [(e.t + t0, max(1, -(-e.dur // 16)), e.gain & 0xFF) for e in res.pulses]
