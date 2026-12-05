"""
Register encoding of the lab zero-crossing stage dac_zc (hdl/dac_zc.v in
firmware/projects/slab_tprocv2_216). No hardware access: the driver (qick.drivers.dac_zc) and the
offline board-test fakes share it.
"""

ZC_ID = 0x5A430001
DITHER_SHAPES = {'rpdf': 0, 'tpdf': 1, 'tpdf_hp': 2, 'tpdf_lp': 3}
RAW_MODES = {'off': 0, 'const': 1, 'square': 2, 'triangle': 3, 'sign': 4}
REG = {'ctrl': 0x00, 'offset': 0x04, 'raw': 0x08, 'period': 0x0C, 'step': 0x10, 'seed': 0x14, 'update': 0x18}
CH_STRIDE = 0x20
MAX_DITHER_BITS = 12


def _s16(v):
    v &= 0xffff
    return v - 0x10000 if v & 0x8000 else v


def zc_encode(offset=0, dither_bits=0, dither_shape='tpdf', dither_gate=False, raw='off', c0=0, c1=0,
              period=1, step=0.0, seed=0, raw_gate=False):
    """Register values (dict name -> uint32) for one channel.

    offset       DC offset added to every sample, signed, in 16-bit DAC-word units (the RF-DAC keeps
                 the top 14 bits, so 4 units are one DAC code); 0 turns the offset off
    dither_bits  k, 0..12: dither amplitude; 0 turns dither off. RPDF spans +/-(2^k - 1),
                 the triangular shapes +/-(2^k - 1) as well, peaked at 0
    dither_shape 'rpdf' (white, uniform), 'tpdf' (white, triangular), 'tpdf_hp' (triangular,
                 first difference: no power at DC, most near fs/2), 'tpdf_lp' (no power at fs/2)
    dither_gate  True: dither only while the generator plays a pulse (its tvalid); offset is
                 always on
    raw          'off' (generator samples), 'const' (C0), 'square' (C0 for `period` clocks, C1 for
                 `period` clocks), 'triangle' (C0 up to C1 and back at `step` per clock; needs C0 < C1),
                 'sign' (C1 where the generator's sample is >= 0, C0 where it is < 0: a two-level pattern
                 at the generator's frequency and phase; reads the DAC levels C0, C1 with an RF readout)
    raw_gate     True: the raw or sign mode acts only during pulses (the generator's tvalid), the
                 generator's samples pass otherwise
    c0, c1       raw codes, signed 16-bit DAC words
    period       square half-period, fabric clocks (1 .. 2^24-1)
    step         triangle slope, 16-bit DAC-word units per fabric clock (resolution 2^-17)
    seed         dither seed (32 bits); the same seed gives the same dither sequence after an update
    """
    if dither_shape not in DITHER_SHAPES:
        raise RuntimeError("dither_shape must be one of %s" % list(DITHER_SHAPES))
    if raw is None or raw is False:
        raw = 'off'
    if raw not in RAW_MODES:
        raise RuntimeError("raw must be one of %s" % list(RAW_MODES))
    for name, v in (('offset', offset), ('c0', c0), ('c1', c1)):
        if not -32768 <= int(v) <= 32767 or int(v) != v:
            raise RuntimeError("%s must be an integer in -32768..32767, got %r" % (name, v))
    if not 0 <= int(dither_bits) <= MAX_DITHER_BITS:
        raise RuntimeError("dither_bits must be 0..%d" % MAX_DITHER_BITS)
    if not 1 <= int(period) < 2**24:
        raise RuntimeError("period must be 1..2^24-1 clocks")
    stepreg = int(round(step * 2 * 65536))
    if not 0 <= stepreg < 2**31:
        raise RuntimeError("step must be >= 0 and < 16384 per clock")
    if raw == 'triangle' and not c0 < c1:
        raise RuntimeError("triangle needs c0 < c1")
    ctrl = (int(offset != 0) | (int(dither_bits > 0) << 1) | (int(bool(dither_gate)) << 2)
            | (DITHER_SHAPES[dither_shape] << 4) | (int(dither_bits) << 8)
            | ((RAW_MODES[raw] & 3) << 12) | (int(raw == 'sign') << 14) | (int(bool(raw_gate)) << 15))
    return {'ctrl': ctrl, 'offset': int(offset) & 0xffff,
            'raw': (int(c0) & 0xffff) | ((int(c1) & 0xffff) << 16),
            'period': int(period), 'step': stepreg, 'seed': int(seed) & 0xffffffff}


def zc_decode(regs):
    """Inverse of zc_encode, from register values."""
    ctrl = regs['ctrl']
    shapes = {v: k for k, v in DITHER_SHAPES.items()}
    raws = {v: k for k, v in RAW_MODES.items()}
    k = (ctrl >> 8) & 0xf
    return {'offset': _s16(regs['offset']) if ctrl & 1 else 0,
            'dither_bits': min(k, MAX_DITHER_BITS) if ctrl & 2 else 0,
            'dither_shape': shapes[(ctrl >> 4) & 3],
            'dither_gate': bool(ctrl & 4),
            'raw': 'sign' if ctrl & (1 << 14) else raws[(ctrl >> 12) & 3],
            'raw_gate': bool(ctrl & (1 << 15)),
            'c0': _s16(regs['raw']), 'c1': _s16(regs['raw'] >> 16),
            'period': max(1, regs['period'] & 0xffffff),
            'step': regs['step'] / (2 * 65536),
            'seed': regs['seed']}
