"""Driver of the DAC output stage (qick.drivers.dac_zc) on the full stage and on the dither-only stage.

The dither-only stage (firmware/hdl/dac_zc.v on feat/dac-dither-stage) has the full stage's register addresses;
bits [31:24] of INFO (0x104) list the features it lacks (0x07: offset, raw codes and sign mode, dither shapes other
than RPDF). Offline: a fake register file stands in for each stage.
"""
import sys
import types

import pytest

import qick  # noqa: F401

ZC_ID = 0x5A430001


class FakeStage:
    """Register file of one stage: the full one keeps every register, the dither-only one only CTRL bits
    [1], [2], [11:8] and SEED (the others read 0), as the RTL does."""
    def __init__(self, minimal):
        self.minimal = minimal
        self.r = {}
        self.writes = []

    def write(self, a, v):
        self.writes.append((a, v))
        if a in (0x100, 0x104) or (a & 0x1f) == 0x18:
            return
        if self.minimal:
            if (a & 0x1f) == 0x00:
                v &= 0x00000F06
            elif (a & 0x1f) != 0x14:
                return
        self.r[a] = v

    def read(self, a):
        if a == 0x100:
            return ZC_ID
        if a == 0x104:
            return (0x07 << 24 if self.minimal else 0) | (0 << 16) | (16 << 8) | 4
        return self.r.get(a, 0)


# stand-ins for pynq, xrfdc and xrfclk (as in the lab branch's slab/tests/test_dac_zc.py)
@pytest.fixture
def qq():
    saved = {n: m for n, m in sys.modules.items() if n.startswith(('qick', 'pynq', 'xrfdc', 'xrfclk'))}

    class DefaultIP:
        def __init__(self, description):
            self.mmio = description['_mmio']
    overlay = types.ModuleType('pynq.overlay')
    overlay.Overlay = type('Overlay', (), {})
    overlay.DefaultIP = DefaultIP
    buffer = types.ModuleType('pynq.buffer')
    buffer.allocate = None
    pynq = types.ModuleType('pynq')
    pynq.overlay, pynq.buffer = overlay, buffer
    xrfdc = types.ModuleType('xrfdc')
    xrfdc.RFdc = type('RFdc', (), {})
    xrfdc.EVNT_SRC_IMMEDIATE = 0
    xrfdc.MIXER_TYPE_FINE = 2
    xrfclk = types.ModuleType('xrfclk')
    bu = types.ModuleType('qick.board_utils')
    bu.read_dac_avtt = bu.set_dac_avtt = None
    for name in [n for n in sys.modules if n.startswith(('qick.', 'pynq', 'xrfdc', 'xrfclk'))]:
        del sys.modules[name]
    for name, mod in (('pynq', pynq), ('pynq.overlay', overlay), ('pynq.buffer', buffer), ('xrfdc', xrfdc),
                      ('xrfclk', xrfclk), ('qick.board_utils', bu)):
        sys.modules[name] = mod
    import qick.qick as qq
    yield qq
    for name in [n for n in sys.modules if n.startswith(('qick', 'pynq', 'xrfdc', 'xrfclk'))]:
        del sys.modules[name]
    sys.modules.update(saved)
    import qick as _q
    for n, m in saved.items():
        if n.startswith('qick.') and n.count('.') == 1:
            setattr(_q, n.split('.')[1], m)


def stage(qq, minimal):
    desc = {'type': 'xilinx.com:module_ref:dac_zc:1.0', 'fullpath': 'dac_zc_0',
            'parameters': {'TILE': '0', 'LANES': '16'}, '_mmio': FakeStage(minimal)}
    return qq.DacZc(desc)


class Gen:
    def __init__(self, dac):
        self.cfg = {'dac': dac}

    def __getitem__(self, k):
        return self.cfg[k]


class FakeMeta:
    def trace_forward(self, block, port, goal):
        return ('usp_rf_data_converter_0', 's0%s_axis' % port[1], 'usp_rf_data_converter')


def make_soc(qq, minimal):
    soc = type('FakeSoc', (dict,), {})()
    soc['rf'] = {'dacs': {b: {} for b in ('00', '01', '02', '03')}}
    soc.gens = [Gen(b) for b in ('00', '01', '02', '03')]
    soc['gens'] = [g.cfg for g in soc.gens]
    soc.metadata = FakeMeta()
    zc = stage(qq, minimal)
    zc.configure_connections(soc)
    soc.ip_dict = {'dac_zc_0': {'driver': qq.DacZc}}
    soc._get_block = lambda k: zc
    for n in ('_map_dac_zc', '_zc', '_dac_blockname', 'set_dac_zc', 'get_dac_zc', 'dac_zc_off', '_gen_index',
              'dac_coupling', 'dac_is_dc_coupled', 'dac_dither_targets', 'set_dac_dither', '_apply_dac_dither'):
        setattr(soc, n, types.MethodType(getattr(qq.QickSoc, n), soc))
    soc._map_dac_zc()
    soc.DAC_DITHER_BITS = qq.QickSoc.DAC_DITHER_BITS
    soc.DAC_DITHER_DEFAULT = qq.QickSoc.DAC_DITHER_DEFAULT
    return soc, zc


def test_feature_mask(qq):
    from qick.dac_zc_regs import zc_features
    assert zc_features(0) == {'offset': True, 'raw': True, 'dither_shapes': True}
    assert zc_features(0x07 << 24 | 0x1004) == {'offset': False, 'raw': False, 'dither_shapes': False}
    assert stage(qq, True).dither_only and not stage(qq, False).dither_only
    assert stage(qq, True).cfg['nch'] == 4


def test_minimal_dither_as_the_library_sets_it(qq):
    # what QickSoc.set_dac_dither() writes by default: 9 bits, RPDF, gated
    blk = stage(qq, True)
    got = blk.set(0, dither_bits=9, dither_shape='rpdf', dither_gate=True, seed=7)
    assert got['dither_bits'] == 9 and got['dither_shape'] == 'rpdf' and got['dither_gate'] and got['seed'] == 7
    assert got['offset'] == 0 and got['raw'] == 'off'
    # only CTRL, SEED and UPDATE are written
    assert sorted({a for a, _ in blk.mmio.writes}) == [0x00, 0x14, 0x18]
    assert blk.mmio.r[0x00] == (1 << 1) | (1 << 2) | (9 << 8)
    # every width of the board-verified sweep
    for k in range(0, 13):
        assert blk.set(1, dither_bits=k, dither_shape='rpdf')['dither_bits'] == k
    # off: back to bypass
    assert blk.off(0)['dither_bits'] == 0 and blk.mmio.r[0x00] == 0


@pytest.mark.parametrize("kw,what", [
    (dict(offset=4), 'no DC offset'),
    (dict(raw='const', c0=100), 'no raw codes'),
    (dict(raw='square', c0=0, c1=100), 'no raw codes'),
    (dict(raw='triangle', c0=0, c1=100, step=1.0), 'no raw codes'),
    (dict(raw='sign', c0=-100, c1=100), 'no raw codes'),
    (dict(c0=5), 'no raw codes'),
    (dict(raw_gate=True), 'no raw codes'),
    (dict(dither_bits=9, dither_shape='tpdf'), "only dither shape is 'rpdf'"),
    (dict(dither_bits=9, dither_shape='tpdf_hp'), "only dither shape is 'rpdf'"),
    (dict(dither_bits=9), "only dither shape is 'rpdf'"),     # zc_encode's default shape is 'tpdf'
])
def test_minimal_refuses(qq, kw, what):
    blk = stage(qq, True)
    with pytest.raises(RuntimeError, match="dither-only stage.*" + what):
        blk.set(0, **kw)
    assert blk.mmio.writes == []     # nothing written


def test_full_stage_unchanged(qq):
    blk = stage(qq, False)
    got = blk.set(0, offset=4, dither_bits=9, dither_shape='tpdf', raw='const', c0=100)
    assert got['offset'] == 4 and got['dither_shape'] == 'tpdf' and got['raw'] == 'const' and got['c0'] == 100
    assert sorted({a for a, _ in blk.mmio.writes}) == [0x00, 0x04, 0x08, 0x0C, 0x10, 0x14, 0x18]


def test_soc_reports_and_dithers_on_minimal(qq):
    soc, zc = make_soc(qq, True)
    # soccfg says what the stage has (printed by the soccfg description as "dither only")
    assert soc['gens'][0]['zc']['features'] == {'offset': False, 'raw': False, 'dither_shapes': False}
    # QickSoc(dac_dither=True): gated RPDF k=9 on every stage DAC, as on the full stage
    soc._dac_dither_req = True
    soc._apply_dac_dither()
    for g in range(4):
        st = soc.get_dac_zc(g)
        assert (st['dither_bits'], st['dither_shape'], st['dither_gate'], st['offset']) == (9, 'rpdf', True, 0)
    assert soc.set_dac_dither(1, bits=11)[1]['dither_bits'] == 11
    with pytest.raises(RuntimeError, match='dither-only'):
        soc.set_dac_dither(1, shape='tpdf')
    with pytest.raises(RuntimeError, match='no DC offset'):
        soc.set_dac_zc(0, offset=-4)
    soc.dac_zc_off()
    assert all(soc.get_dac_zc(g)['dither_bits'] == 0 for g in range(4))


def test_soc_full_stage_features(qq):
    soc, _ = make_soc(qq, False)
    assert soc['gens'][2]['zc']['features'] == {'offset': True, 'raw': True, 'dither_shapes': True}
    assert soc.set_dac_zc(1, offset=-4)['offset'] == -4


def test_description_line(qq):
    from qick.qick_asm import dac_zc_text
    soc, _ = make_soc(qq, True)
    assert dac_zc_text(soc['gens'][0]['zc']) == \
        "DAC output stage dac_zc_0 channel 0 (dither only: gated uniform dither, no offset or test codes)"
    soc, _ = make_soc(qq, False)
    assert dac_zc_text(soc['gens'][0]['zc']).endswith("(dither, offset, test codes)")
    # soccfg from an image of before the feature mask (no 'features'): the full stage
    assert dac_zc_text({'block': 'dac_zc_0', 'ch': 1}).endswith("(dither, offset, test codes)")
