"""Random gate sequences played by the tone player itself (host side of the player's PRNG).

The player draws random bits for pulses whose entry asks for them (``rph``, ``rinc``; see
player_emu "random gates"), so a block of a few X/2 pulses repeated ``reps`` times plays a
random walk over {+X/2, +Y/2, -X/2, -Y/2} (and random virtual Z by quarter turns) at one gate
per pulse length, with nothing streamed. Software that knows the seed replays the walk
(``walk``), finds the unitary and loads one recovery pulse (an XY-axis rotation that takes the
final Bloch vector back to |0>) into two slots before the shot. This module has:

* ``rb_tables``: the blocks of one sequence of m gates (body x reps, tail with the recovery);
* ``walk`` / ``walk_unitary``: the gate axes of a seed's sequence and their product;
* ``recovery``: the recovery pulse (gain word, phase word) for a final unitary and frame;
* ``unitary_of_pulses``: the qubit as an ideal SU(2) driven by the emulated pulse list
  (angle from gain, axis from frame + phase), for checking the player end to end;
* ``clifford_tables``: the 24-element Clifford group with a next-element table per gate axis
  (what a conductor program tracks instead of matrices; see sw/rb_track.c).

Conventions (the emulator's): a pulse of phase word ph0 and frame fb rotates the qubit by
angle theta = (pi/2) gain / g90 about the axis at azimuth 2 pi (fb + ph0) / 2^32 in the frame
of the carrier; a frame increment by a quarter turn is a virtual Z.
"""
import math

import numpy as np

from .player_emu import Fixed, Slot, Stop, Tables, rand_draws, seed_state, xorshift32, rand_split

Q = 1 << 30                 # a quarter turn in 32-bit phase words
TURN = 1 << 32
I2 = np.eye(2, dtype=complex)
SX = np.array([[0, 1], [1, 0]], dtype=complex)
SY = np.array([[0, -1j], [1j, 0]], dtype=complex)
SZ = np.array([[1, 0], [0, -1]], dtype=complex)


def rot(phi, theta):
    """exp(-i theta/2 (cos phi X + sin phi Y))."""
    return math.cos(theta / 2) * I2 - 1j * math.sin(theta / 2) * (math.cos(phi) * SX + math.sin(phi) * SY)


def bloch(u):
    """Bloch vector of u|0>."""
    a, b = u[0, 0], u[1, 0]
    return np.array([2 * (np.conj(a) * b).real, 2 * (np.conj(a) * b).imag, abs(a) ** 2 - abs(b) ** 2])


def rb_tables(m, freq, g90, dur=32, rph=2, rinc=0, phase0=0, cfg=None, body=3):
    """Tables for one sequence of m random X/2 gates (m >= 1) and its recovery: the body block
    (``body`` gates back to back, one per len_g(dur) cycles) repeated m // body times, then the
    tail (the m % body remaining gates and the recovery pulse, gain from slot 0 and phase from
    slot 1). Returns (tables, first block, gate cycles)."""
    tb = Tables(cfg) if cfg is not None else Tables()
    gc = (dur + 15) // 16
    when = "before" if rinc else "none"
    g = tb.pulse(freq=freq, phase=phase0, gain=g90, dur=dur, rph=rph, rinc=rinc, when=when)
    rec = tb.pulse(freq=freq, phase=Slot(1), gain=Slot(0), dur=dur)
    reps, tail = divmod(m, body)
    if body * gc < tb.cfg.lmin:
        raise ValueError("a body of %d gates of %d cycles is shorter than lmin" % (body, gc))
    tail_blk = tb.block([(g, gc * k) for k in range(tail)] + [(rec, gc * tail)], length=gc * (tail + 1), next=Stop())
    first = tail_blk
    if reps:
        first = tb.block([(g, gc * k) for k in range(body)], length=gc * body, reps=reps, next=Fixed(tail_blk))
    return tb, first, gc


def walk(seed, m, rph=2, rinc=0, phase0=0, frame0=0):
    """The axis words (frame + phase, mod 2^32) of a seed's m gates, the final frame and the
    draws, as the player plays them (one draw per gate)."""
    frame, axes = frame0 % TURN, []
    x = seed_state(seed)
    for _ in range(m):
        x = xorshift32(x)
        r, ri = rand_split(x, rph, rinc)
        if rinc:
            frame = (frame + (ri << (32 - rinc))) % TURN
        axes.append((frame + phase0 + ((r << (32 - rph)) if rph else 0)) % TURN)
    return axes, frame


def walk_unitary(axes, theta=math.pi / 2):
    u = I2.copy()
    for a in axes:
        u = rot(2 * math.pi * a / TURN, theta) @ u
    return u


def recovery(u, frame, g90):
    """(gain word, phase word, theta, phi) of the XY rotation that takes u|0> to |0>, played
    with the frame ``frame`` (the player adds it to the phase word)."""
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
