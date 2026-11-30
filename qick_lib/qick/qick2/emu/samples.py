"""Sample-level output: the DAC samples of a tone channel, bit-exact to the generator model.

The event-level records say which pulse starts at which absolute sample with which
frequency, phase, gain, ramps, envelope address and duration. This module turns them into
the 16-bit output samples of the generator candidate (``lab/qick2-generator``,
``slab/sim/qick2_generator/gen_model.py``, build options SR and RAMPS; carrier exactly as
``numerics.cand_rtl_carrier``), vectorised with numpy:

    phase(n) = floor(((R (phase + f n) mod 2^32) + frate tri(n)) mod 2^48 / R)   (32 bits)
    gain(n)  = sat16(floor((g R + grate n) / R)),         R = 2^16, tri(n) = n (n - 1) / 2
    (c, s)   = carrier(phase(n))   (18-bit, 1024-entry quarter-wave table + linear step)
    x        = round((c I - s Q) / 2^17)          (outsel 0, the product path)
    y        = sat16(round(x gain(n) / 2^15) + dc)

where ``phase`` is the record's start phase (f t_abs + frame + phase0), I/Q the envelope
sample (word ``env + n // 16``, lane ``n % 16``). A start ends whatever is playing; idle
samples are 0 (or the last sample, with ``hold``). Samples are indexed in player sample
time (the record's t_abs); the generator's pipeline latency (``qick2_timing.json``,
generator.latency_cycles) is a constant shift, added with ``latency``.

The player does not carry the generator's per-pulse output select, DC offset and hold
bits; they are arguments here (one value for the channel, or a dict by pulse index).
"""
from __future__ import annotations

from typing import Dict, Optional, Union

import numpy as np

R = 1 << 16
M32 = (1 << 32) - 1
M48 = (1 << 48) - 1
LANES = 16

RTL_A = (1 << 17) - 2
RTL_TAB = np.round(RTL_A * np.sin((np.arange(1024) + 0.5) * (np.pi / 2) / 1024)).astype(np.int64)
RTL_DK = np.round(np.arange(-128, 128) * np.pi).astype(np.int64)


def carrier(theta: np.ndarray):
    """cos, sin of 32-bit phases as the generator RTL computes them (= numerics.cand_rtl_carrier)."""
    theta = np.asarray(theta, dtype=np.int64)
    q = (theta >> 30) & 3
    idx = (theta >> 20) & 1023
    fd = (theta >> 12) & 255
    s0 = RTL_TAB[idx]
    c0 = RTL_TAB[1023 - idx]
    dk = RTL_DK[fd]
    s1 = s0 + ((dk * (c0 >> 9) + 512) >> 10)
    c1 = c0 - ((dk * (s0 >> 9) + 512) >> 10)
    cos = np.select([q == 0, q == 1, q == 2], [c1, -s1, -c1], s1)
    sin = np.select([q == 0, q == 1, q == 2], [s1, c1, -s1], -c1)
    return cos, sin


def _per_pulse(v, pulse, default):
    if isinstance(v, dict):
        return np.array([v.get(int(p), default) for p in pulse], dtype=np.int64)
    return np.full(len(pulse), default if v is None else v, dtype=np.int64)


def render(pulses: np.ndarray, env: np.ndarray, s0: int, s1: int,
           outsel: Union[int, Dict[int, int]] = 0, dc: Union[int, Dict[int, int]] = 0,
           hold: Union[bool, Dict[int, bool]] = False, half: bool = False,
           latency: int = 0, rf: int = 16, pw: int = 32) -> np.ndarray:
    """int16 samples s0 <= s < s1 (player sample time + 16 latency) of a channel.

    ``pulses``: structured array of pulse records (``ChannelResult.pulses()``), in start
    order; ``env``: int array (words, 16, 2) of I/Q envelope samples. The record's widths
    must be the generator's (rf = 16, pw = 32)."""
    if rf != 16 or pw != 32:
        raise ValueError("the generator model has rf = 16 and pw = 32")
    env = np.asarray(env, dtype=np.int64)
    nwords = env.shape[0]
    n_out = s1 - s0
    y = np.zeros(n_out, dtype=np.int64)
    if n_out <= 0:
        return y.astype(np.int16)
    off = LANES * latency
    st = pulses["tAbs"].astype(np.int64) + off
    dur = np.maximum(pulses["dur"].astype(np.int64), 0)
    end = st + dur
    if len(st) > 1:
        end[:-1] = np.minimum(end[:-1], st[1:])     # a start ends whatever is playing
    osel = _per_pulse(outsel, pulses["pulse"], 0)
    dcs = _per_pulse(dc, pulses["pulse"], 0)
    hld = _per_pulse(hold, pulses["pulse"], 0)
    lastv = np.zeros(len(st), dtype=np.int64)
    sel = list(np.nonzero((end > s0) & (st < s1))[0])
    j = int(np.searchsorted(st, s0, side="left")) - 1    # the last start before the window
    if j >= 0 and (not sel or j < sel[0]):
        sel.insert(0, j)
    for k in sel:
        a, b = int(st[k]), int(end[k])
        if b <= a:
            continue
        # the last sample is needed for hold even outside the window
        lo, hi = max(a, s0), min(b, s1)
        need = []
        if lo < hi:
            need.append(np.arange(lo - a, hi - a, dtype=np.int64))
        if hld[k]:
            need.append(np.array([b - 1 - a], dtype=np.int64))
        if not need:
            continue
        n = np.concatenate(need) if len(need) > 1 else need[0]
        v = _samples(pulses[k], n, env, nwords, int(osel[k]), int(dcs[k]), half)
        if lo < hi:
            y[lo - s0:hi - s0] = v[:hi - lo]
        lastv[k] = v[-1]
    # idle samples: after pulse k (until the next start), hold its last sample or 0
    if hld.any():
        for k in sel:
            if not hld[k] or end[k] <= st[k]:
                continue
            a = int(end[k])
            b = int(st[k + 1]) if k + 1 < len(st) else s1
            lo, hi = max(a, s0), min(b, s1)
            if lo < hi:
                y[lo - s0:hi - s0] = lastv[k]
    return np.clip(y, -32768, 32767).astype(np.int16)


def _samples(p, n, env, nwords, outsel, dc, half):
    n_u = n.astype(np.uint64)
    tri = (n_u * (n_u - np.uint64(1))) // np.uint64(2)
    tri[n == 0] = 0
    base = (np.uint64(int(p["phase"]) & M32) + np.uint64(int(p["freq"]) & M32) * n_u) & np.uint64(M32)
    ph48 = (np.uint64(R) * base + np.uint64(int(p["frate"]) & M48) * tri) & np.uint64(M48)
    theta = (ph48 >> np.uint64(16)).astype(np.int64)
    # gain as Ev.gain_at (the record's grate as it stands), saturated as the generator does
    grate = int(p["grate"])
    if abs(grate) * (int(n.max()) + 1) >= 1 << 62:
        g = np.array([(int(p["gain"]) * R + grate * int(k)) >> 16 for k in n], dtype=object)
        g = np.array([max(-32768, min(32767, v)) for v in g], dtype=np.int64)
    else:
        g = (int(p["gain"]) * R + grate * n) >> 16
    g = np.clip(g, -32768, 32767)
    w = (int(p["env"]) + n // LANES) % nwords
    I = env[w, n % LANES, 0]
    Q = env[w, n % LANES, 1]
    if outsel == 0:
        c, s = carrier(theta)
        x = (c * I - s * Q + (131072 if half else 65536)) >> (18 if half else 17)
    elif outsel == 1:
        c, _ = carrier(theta)
        x = (c * 32767 + 65536) >> 17
    elif outsel == 2:
        x = I
    else:
        x = np.zeros_like(n)
    return np.clip(((x * g + 16384) >> 15) + dc, -32768, 32767)
