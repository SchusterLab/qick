"""Driver side of the multi-tone readout generator axis_mt_v1 (lab fork, QICK II).

N tones (fixed frequency, phase and gain registers) summed on one DAC, played as flat-top
pulses that share one envelope (order-2 edges, see gain_segments) and one pulse stream.
Register map, wave word and sample rule: firmware/ip/qick2_mtone_v1/src/axis_mt_v1.sv and
slab/sim/qick2_mtone/mt_model.py.
"""
import numpy as np

from . import gain_segments as gs

M32 = (1 << 32) - 1
REG_CTRL, REG_STATUS, REG_INFO, REG_ETOP = 0x000, 0x004, 0x008, 0x00C
CTRL_COMMIT, CTRL_CLEAR_CLIP = 1, 2


def tone_regs(k, freq, phase, gain):
    """(address, value) writes for tone k: freq and phase as 32-bit words (fs / 2^32 per
    sample, 2^-32 turn), gain signed 16."""
    return [(0x40 + 16 * k, int(freq) & M32), (0x44 + 16 * k, int(phase) & M32),
            (0x48 + 16 * k, int(gain) & 0xFFFF)]


def slot_regs(s, seg):
    """Writes for envelope slot s (s < NS rise, NS <= s < 2 NS fall); seg = dict(gain, grate,
    gacc, len) with len in clocks (0: unused)."""
    return [(0x100 + 16 * s, (int(seg["len"]) << 16) | (int(seg["gain"]) & 0xFFFF)),
            (0x104 + 16 * s, int(seg["grate"]) & M32), (0x108 + 16 * s, int(seg["gacc"]) & 0xFFFFFFF)]


def edge_slots(nclk_edge, nseg, amp=32767, rise=True, shape="cosine"):
    """An edge of nclk_edge clocks as nseg order-2 segments with knots on clock boundaries
    (one slot start per clock at most). shape: "cosine" (raised cosine) or a function on
    [0, 1] rising from 0 to 1. The rise lands exactly on amp at its end (set ETOP = amp)."""
    f = (lambda u: 0.5 - 0.5 * np.cos(np.pi * u)) if shape == "cosine" else shape
    g = f if rise else (lambda u: f(1 - u))
    n = 16 * nclk_edge
    kn = sorted({round(i * nclk_edge / nseg) for i in range(nseg + 1)})
    out = []
    for a, b in zip(kn[:-1], kn[1:]):
        A, B = 16 * a, 16 * b
        ya, ym, yb = amp * g(A / n), amp * g((A + B) / 2 / n), amp * g(B / n)
        e = gs.poly_segment([ya, -3 * ya + 4 * ym - yb, 2 * ya - 4 * ym + 2 * yb], B - A, 2)
        out.append(dict(gain=e["gain"], grate=e["grate"], gacc=e["gacc"], len=b - a))
    return out


def envelope_regs(rise, fall, ns, etop=32767):
    """Writes for the whole envelope: rise and fall slot lists (at most ns each), ETOP."""
    if len(rise) > ns or len(fall) > ns:
        raise ValueError("more segments than slots")
    z = dict(gain=0, grate=0, gacc=0, len=0)
    w = [(REG_ETOP, int(etop) & 0xFFFF)]
    for s, seg in enumerate(list(rise) + [z] * (ns - len(rise)) + list(fall) + [z] * (ns - len(fall))):
        w += slot_regs(s, seg)
    return w


def wave_word(mask, nclk, gain=32767, phase=0, periodic=False, phrst=False):
    """160-bit wave word for the player path: tone mask (bit k = tone k), length in clocks
    (65536 is sent as 0), gain G (signed 16, scales the envelope), common phase (2^-32 turn)."""
    if not 1 <= nclk <= 65536:
        raise ValueError("nclk out of range")
    return (int(mask) & M32 | (int(phase) & M32) << 32 | (int(gain) & 0xFFFF) << 96 |
            (nclk & 0xFFFF) << 128 | int(bool(periodic)) << 146 | int(bool(phrst)) << 148)
