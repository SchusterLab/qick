"""Random gate sequences played by the tone player itself (host side of the player's PRNG).

A schedule entry with ``rsel = k`` plays one pulse, drawn by the player's generator, from an
aligned group of 2^k consecutive pulse-table entries (player_emu "random gates"). Each entry of
the group is a complete pulse, calibrated on its own: +X/2, -X/2, +Y/2, -Y/2 need not be phase
copies of one another (they are not the same gate beyond the rotating-wave approximation, or
with IQ imbalance, two-photon or sideband drives: slab/notes/qick2-randseq.md). A body block of
a few random entries repeated ``reps`` times plays a random walk over the group at one gate per
pulse length, nothing streamed; software that knows the seed replays the walk with the actual
entries' unitaries and loads one recovery pulse into two slots before the shot.

* ``gate_group``: the four X/2-type entries (or 16, with a quarter-turn virtual Z each), from
  per-entry gains and phases (so one can be deliberately off);
* ``rb_tables``: the blocks of one sequence of m gates (body x reps, tail with the recovery);
* ``walk``: the group offsets of a seed's m gates;
* ``sequence_unitary``: the ideal qubit's unitary for those entries as defined (gain, phase,
  frame increment), and the final frame;
* ``recovery``: the recovery pulse (gain word, phase word) for a final unitary and frame;
* ``unitary_of_pulses``: the same model driven by an emulated pulse list (player_emu Ev);
* ``clifford_tables``: the 24 Cliffords with a next-element table per X/2 axis (what a
  conductor program tracks for a nominal group; sw/rb_track.c).

Model (the emulator's conventions): a pulse of gain g, phase word ph0 and frame fb rotates the
qubit by (pi/2) g / g90 about the axis at azimuth 2 pi (fb + ph0) / 2^32 in the carrier's frame;
a frame increment by a quarter turn is a virtual Z. This is the rotating-wave picture; the
note's transmon check measures where it stops holding for short pulses.
"""
import math

import numpy as np

from .player_emu import Fixed, Slot, Stop, Tables, seed_state, xorshift32

Q = 1 << 30                 # a quarter turn in 32-bit phase words
TURN = 1 << 32
I2 = np.eye(2, dtype=complex)
SX = np.array([[0, 1], [1, 0]], dtype=complex)
SY = np.array([[0, -1j], [1j, 0]], dtype=complex)


def rot(phi, theta):
    """exp(-i theta/2 (cos phi X + sin phi Y))."""
    return math.cos(theta / 2) * I2 - 1j * math.sin(theta / 2) * (math.cos(phi) * SX + math.sin(phi) * SY)


def bloch(u):
    """Bloch vector of u|0>."""
    a, b = u[0, 0], u[1, 0]
    return np.array([2 * (np.conj(a) * b).real, 2 * (np.conj(a) * b).imag, abs(a) ** 2 - abs(b) ** 2])


def gate_group(freq, g90, dur=32, gains=None, phases=None, virtual_z=False):
    """Pulse definitions (dicts for Tables.pulse) of a random group: entry k = the X/2-type gate
    about axis k * 90 deg (+X/2, +Y/2, -X/2, -Y/2), each with its own gain (``gains``, default
    g90 for all) and phase word (``phases``, default k quarter turns). With ``virtual_z``, 16
    entries: entry k = axis k & 3 after a frame increment of (k >> 2) quarter turns (when =
    'before'), i.e. a random virtual Z then a random X/2-type gate."""
    gains = list(gains) if gains is not None else [g90] * 4
    phases = list(phases) if phases is not None else [k * Q for k in range(4)]
    out = []
    for k in range(16 if virtual_z else 4):
        a = k & 3
        d = dict(freq=freq, phase=phases[a] % TURN, gain=gains[a], dur=dur)
        if virtual_z:
            d.update(inc=(k >> 2) * Q, when="before")
        out.append(d)
    return out


def rb_tables(m, group, freq, dur=32, cfg=None, body=3):
    """Tables for one sequence of m random gates from ``group`` (2, 4, 8 or 16 pulse dicts) and
    its recovery: the group at pulse indices 0 .. len-1, the recovery pulse after it (gain from
    slot 0, phase from slot 1); the body block (``body`` random entries back to back, one per
    len_g(dur) cycles) repeated m // body times, then the tail (the m % body remaining random
    entries and the recovery). Returns (tables, first block, gate cycles)."""
    n = len(group)
    rsel = n.bit_length() - 1
    if n not in (2, 4, 8, 16):
        raise ValueError("a random group has 2, 4, 8 or 16 pulses")
    tb = Tables(cfg) if cfg is not None else Tables()
    gc = (dur + 15) // 16
    for d in group:
        tb.pulse(**d)
    rec = tb.pulse(freq=freq, phase=Slot(1), gain=Slot(0), dur=dur)
    reps, tail = divmod(m, body)
    if body * gc < tb.cfg.lmin:
        raise ValueError("a body of %d gates of %d cycles is shorter than lmin" % (body, gc))
    tail_blk = tb.block([(0, gc * k, 0, rsel) for k in range(tail)] + [(rec, gc * tail)],
                        length=gc * (tail + 1), next=Stop())
    first = tail_blk
    if reps:
        first = tb.block([(0, gc * k, 0, rsel) for k in range(body)], length=gc * body, reps=reps,
                         next=Fixed(tail_blk))
    return tb, first, gc


def walk(seed, m, rsel):
    """Group offsets of a seed's first m random entries (one draw each), as the player draws."""
    x, out, mask = seed_state(seed), [], (1 << rsel) - 1
    for _ in range(m):
        x = xorshift32(x)
        out.append(x & mask)
    return out


def _pulse_gate(d, frame, g90):
    inc = d.get("inc", 0)
    when = d.get("when", "none")
    fb = (frame + inc) % TURN if when == "before" else frame
    fa = (fb + inc) % TURN if when == "after" else fb
    u = rot(2 * math.pi * ((fb + d.get("phase", 0)) % TURN) / TURN, (math.pi / 2) * d["gain"] / g90)
    return u, fa


def sequence_unitary(group, idx, g90, frame0=0):
    """(unitary, final frame) of the group entries ``idx`` played in order, as defined."""
    frame = frame0 % TURN
    # the gate of entry k depends on the frame: cache per (k, frame)
    cache = {}
    u = I2.copy()
    for k in idx:
        key = (k, frame)
        if key not in cache:
            cache[key] = _pulse_gate(group[k], frame, g90)
        g, frame = cache[key]
        u = g @ u
    return u, frame


def recovery(u, frame, g90):
    """(gain word, phase word, theta, phi) of the XY rotation that takes u|0> to |0>, played
    with the frame ``frame`` (the player adds it to the phase word). A final Z rotation does not
    matter before a Z measurement."""
    n = bloch(u)
    theta = math.acos(max(-1.0, min(1.0, n[2])))
    if abs(n[0]) < 1e-12 and abs(n[1]) < 1e-12:
        phi = 0.0                                    # on a pole: any axis (theta is 0 or pi)
    else:
        phi = math.atan2(-n[0], n[1])                # axis n x z: rotates n toward +z
    gain = int(round(theta / (math.pi / 2) * g90))
    ph = (int(round(phi / (2 * math.pi) * TURN)) - frame) % TURN
    return gain, ph, theta, phi


def unitary_of_pulses(evs, g90, mask=TURN):
    """The ideal qubit's unitary for an emulated pulse list (player_emu Ev): each pulse a
    rotation by (pi/2) gain / g90 about azimuth 2 pi (frame + ph0) / 2^32."""
    u = I2.copy()
    for e in evs:
        u = rot(2 * math.pi * ((e.frame + e.ph0) % mask) / mask, (math.pi / 2) * e.gain / g90) @ u
    return u


def clifford_tables():
    """(elements, nxt): the 24 single-qubit Cliffords (2x2, global phase fixed) generated by
    the four X/2 axes, and nxt[c][k] = index of R_{k*90deg}(pi/2) @ elements[c]."""
    gens = [rot(k * math.pi / 2, math.pi / 2) for k in range(4)]

    def key(u):
        i = int(np.argmax(np.abs(u.ravel()) > 1e-9))
        v = u / (u.ravel()[i] / abs(u.ravel()[i]))
        return tuple(np.round(v.ravel(), 6))
    els, idx, todo = [I2], {key(I2): 0}, [0]
    while todo:
        c = todo.pop()
        for g in gens:
            v = g @ els[c]
            k = key(v)
            if k not in idx:
                idx[k] = len(els)
                els.append(v)
                todo.append(idx[k])
    nxt = [[idx[key(g @ els[c])] for g in gens] for c in range(len(els))]
    return els, nxt
