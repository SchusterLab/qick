"""Library support for the lab zero-crossing stage dac_zc (make_bd.py --zc): register encoding,
the driver against a register model, tracing generator -> stage -> RF-DAC, and QickSoc's methods,
including images without the stage. Stand-ins for pynq, xrfdc and xrfclk as in test_dac_decoder.
"""
import sys
import types

import pytest

import qick  # noqa: F401


class FakeMmio:
    """The register bank of hdl/dac_zc.v: shadow registers read back, UPDATE counted. missing=0x07 models
    the dither-only stage: INFO[31:24] = 0x07, CTRL keeps bits 0xF06, the other channel registers read 0."""

    def __init__(self, nch=4, ident=0x5A430001, missing=0):
        self.regs = {}
        self.nch = nch
        self.ident = ident
        self.missing = missing
        self.updates = []

    def read(self, off):
        if off == 0x100:
            return self.ident
        if off == 0x104:
            return self.nch | (16 << 8) | (self.missing << 24)
        if self.missing and off < 0x100 and off % 0x20 not in (0x00, 0x14):
            return 0
        return self.regs.get(off, 0)

    def write(self, off, v):
        if off % 0x20 == 0x18:
            self.updates.append(off // 0x20)
        else:
            self.regs[off] = v & 0xF06 if self.missing and off < 0x100 and off % 0x20 == 0 else v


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


def make_zc(qq, mmio=None):
    desc = {'type': 'xilinx.com:module_ref:dac_zc:1.0', 'fullpath': 'dac_zc_0',
            'parameters': {'TILE': '0', 'LANES': '16'}, '_mmio': mmio or FakeMmio()}
    return qq.DacZc(desc)


def test_encode_decode_round_trip(qq):
    from qick.dac_zc_regs import zc_encode, zc_decode
    off = zc_decode(zc_encode())
    assert off['offset'] == 0 and off['dither_bits'] == 0 and off['raw'] == 'off'
    assert zc_encode()['ctrl'] & 0x3003 == 0       # everything off: no offset, no dither, no raw
    kw = dict(offset=-6, dither_bits=5, dither_shape='tpdf_hp', dither_gate=True, raw='triangle',
              c0=-100, c1=100, period=7, step=0.25, seed=0xdeadbeef, raw_gate=False)
    r = zc_encode(**kw)
    assert r['ctrl'] == 1 | 2 | 4 | (2 << 4) | (5 << 8) | (3 << 12)
    assert r['offset'] == 0xfffa and r['raw'] == (0xff9c | (100 << 16)) and r['step'] == 32768
    assert zc_decode(r) == kw
    s = zc_encode(raw='sign', c0=-1, c1=0, raw_gate=True)
    assert s['ctrl'] >> 12 == 0b1100 and zc_decode(s)['raw'] == 'sign' and zc_decode(s)['raw_gate']


@pytest.mark.parametrize('bad', [dict(offset=40000), dict(offset=0.5), dict(dither_bits=13),
                                 dict(dither_shape='pink'), dict(raw='sine'), dict(period=0),
                                 dict(raw='triangle', c0=5, c1=5), dict(step=-1)])
def test_encode_rejects(qq, bad):
    from qick.dac_zc_regs import zc_encode
    with pytest.raises(RuntimeError):
        zc_encode(**bad)


def test_driver_set_get_off(qq):
    m = FakeMmio()
    zc = make_zc(qq, m)
    assert zc['nch'] == 4 and zc['tile'] == 0
    got = zc.set(2, offset=12, dither_bits=3)
    assert got['offset'] == 12 and got['dither_bits'] == 3 and m.updates == [2]
    assert m.regs[0x40 + 0x04] == 12 and m.regs[0x40] & 3 == 3
    assert zc.get(2) == got
    zc.off(2)
    assert m.regs[0x40] & 0x3003 == 0 and m.updates == [2, 2]


def test_driver_checks_id(qq):
    with pytest.raises(RuntimeError):
        make_zc(qq, FakeMmio(ident=0))


class FakeMeta:
    """Generator k -> dac_zc_0 s<k>_axis -> m<k>_axis -> RF-DAC s0<k>_axis."""

    def trace_forward(self, block, port, goal):
        assert block == 'dac_zc_0' and goal == ['usp_rf_data_converter']
        return ('usp_rf_data_converter_0', 's0%s_axis' % port[1], 'usp_rf_data_converter')


def test_trace_through_stage(qq):
    from qick.ip import QickMetadata
    md = object.__new__(QickMetadata)
    links = {('gen_0', 'm_axis'): [('dac_zc_0', 's1_axis')],
             ('dac_zc_0', 'm1_axis'): [('usp_rf_data_converter_0', 's01_axis')],
             ('usp_rf_data_converter_0', 's01_axis'): [('dac_zc_0', 'm1_axis')],
             ('dac_zc_0', 's1_axis'): [('gen_0', 'm_axis')]}
    md.trace_bus = lambda b, p: links.get((b, p), [])
    types_ = {'dac_zc_0': 'dac_zc', 'usp_rf_data_converter_0': 'usp_rf_data_converter', 'gen_0': 'axis_signal_gen_v6'}
    md.mod2type = lambda b: types_[b]
    assert md.trace_forward('gen_0', 'm_axis', ['usp_rf_data_converter']) == \
        ('usp_rf_data_converter_0', 's01_axis', 'usp_rf_data_converter')
    assert md.trace_back('usp_rf_data_converter_0', 's01_axis', ['axis_signal_gen_v6']) == \
        ('gen_0', 'm_axis', 'axis_signal_gen_v6')


class Gen:
    def __init__(self, dac):
        self.cfg = {'dac': dac}

    def __getitem__(self, k):
        return self.cfg[k]


class FakeSoc(dict):
    pass


def make_soc(qq, with_zc=True, missing=0):
    soc = FakeSoc()
    soc._cfg = soc
    soc['rf'] = {'dacs': {b: {} for b in ('00', '01', '02', '03', '10')}}
    soc.gens = [Gen(b) for b in ('00', '01', '02', '03', '10')]
    soc['gens'] = [g.cfg for g in soc.gens]
    soc.metadata = FakeMeta()
    zc = make_zc(qq, FakeMmio(missing=missing))
    zc.configure_connections(soc)
    soc.ip_dict = {'dac_zc_0': {'driver': qq.DacZc}} if with_zc else {}
    soc.ip_dict['other'] = {'driver': type('X', (), {})}
    soc._get_block = lambda k: zc
    for n in ('_map_dac_zc', '_zc', '_dac_blockname', 'set_dac_zc', 'get_dac_zc', 'dac_zc_off', '_gen_index',
              'dac_coupling', 'dac_is_dc_coupled', 'dac_dither_targets', 'set_dac_dither', '_apply_dac_dither',
              'program_dac_dither', '_hand', '_set_dac_zc', '_dac_zc_off', '_set_dac_dither', '_dither_skip_reason',
              'dac_dither_state'):
        setattr(soc, n, types.MethodType(getattr(qq.QickSoc, n), soc))
    soc._map_dac_zc()
    soc.DAC_DITHER_BITS = qq.QickSoc.DAC_DITHER_BITS
    soc.DAC_DITHER_DEFAULT = qq.QickSoc.DAC_DITHER_DEFAULT
    return soc, zc


def test_soc_maps_generators_and_sets(qq):
    soc, zc = make_soc(qq)
    assert soc['gens'][2]['zc'] == {'block': 'dac_zc_0', 'ch': 2,
                                    'features': {'offset': True, 'raw': True, 'dither_shapes': True}}
    assert 'zc' not in soc['gens'][4]                      # tile 1 has no stage
    assert soc.set_dac_zc(1, offset=-4)['offset'] == -4
    assert soc.get_dac_zc('01')['offset'] == -4
    with pytest.raises(RuntimeError):
        soc.set_dac_zc(4, offset=1)
    soc.dac_zc_off()
    assert soc.get_dac_zc(1)['offset'] == 0


def test_soc_without_stage(qq):
    soc, _ = make_soc(qq, with_zc=False)
    assert all('zc' not in g for g in soc['gens'])
    with pytest.raises(RuntimeError):
        soc.get_dac_zc(0)
    soc.dac_zc_off()                                       # nothing to do, no error


def test_dac_dither_switch(qq):
    """Dither switch: the default ('rf') leaves unknown-coupling outputs off; on, gated RPDF k=9 on the stage DACs; never on a DC Out card."""
    soc, zc = make_soc(qq)
    soc._dac_dither_req = None
    soc._apply_dac_dither()
    assert all(soc.get_dac_zc(g)['dither_bits'] == 0 for g in range(4))
    # generator 3 sits on a DC Out card (as if the RF board had one in DAC slot 0)
    soc.gens[3].rfb_ch = types.SimpleNamespace(card=types.SimpleNamespace(NAME='DC Out'))
    assert soc.dac_dither_targets() == [0, 1, 2]
    soc._dac_dither_req = True
    soc._apply_dac_dither()
    for g in (0, 1, 2):
        st = soc.get_dac_zc(g)
        assert (st['dither_bits'], st['dither_shape'], st['dither_gate'], st['offset']) == (9, 'rpdf', True, 0)
    assert soc.get_dac_zc(3)['dither_bits'] == 0
    with pytest.raises(RuntimeError):
        soc.set_dac_dither(3)
    assert soc.set_dac_dither(3, allow_dc=True)[3]['dither_bits'] == 9
    assert soc.set_dac_dither('01', bits=11)[1]['dither_bits'] == 11
    soc.set_dac_dither(bits=0)
    assert all(soc.get_dac_zc(g)['dither_bits'] == 0 for g in (0, 1, 2))
    with pytest.raises(RuntimeError):
        soc.set_dac_dither(4)                              # no stage on tile 1


def test_dac_dither_default_rf(qq):
    """'rf' (the lab default, ideas tracker F13): set once at init on known RF outputs; never DC or unknown; logged
    and recorded with the reason; programs don't change it; a hand setting wins."""
    soc, zc = make_soc(qq)
    soc.gens[0].rfb_ch = types.SimpleNamespace(card=types.SimpleNamespace(NAME='RF Out'))
    soc.gens[1].rfb_ch = types.SimpleNamespace(card=types.SimpleNamespace(NAME='RF Out'))
    soc.gens[3].rfb_ch = types.SimpleNamespace(card=types.SimpleNamespace(NAME='DC Out'))
    assert soc.dac_coupling(0) == 'rf' and soc.dac_coupling(3) == 'dc' and soc.dac_coupling(2) is None
    soc._dac_dither_req = None
    soc._apply_dac_dither()
    st = soc.get_dac_zc(0)
    assert (st['dither_bits'], st['dither_shape'], st['dither_gate']) == (9, 'rpdf', True)
    assert [soc.get_dac_zc(g)['dither_bits'] for g in range(4)] == [9, 9, 0, 0]
    rec = soc['dac_dither']
    assert rec['mode'] == 'rf'
    assert [rec['gens'][g]['dither'] for g in range(4)] == [True, True, False, False]
    assert 'DC Out' in rec['gens'][3]['why'] and 'unknown' in rec['gens'][2]['why']
    assert soc.dac_dither_state()[1]['dither_bits'] == 9
    # programs don't change it
    assert soc.program_dac_dither({0: (False, 20000), 1: (False, 20000)}) is None
    assert [soc.get_dac_zc(g)['dither_bits'] for g in range(4)] == [9, 9, 0, 0]
    # a hand setting is recorded as such
    soc.set_dac_dither(1, bits=0)
    assert soc['dac_dither']['gens'][1] == {'dither': None, 'why': 'set by hand'}


def test_dac_dither_auto_opt_in(qq):
    """'auto' (opt-in): nothing at init, decided per program on known RF outputs only; a hand setting is never overwritten."""
    soc, zc = make_soc(qq)
    soc.gens[0].rfb_ch = types.SimpleNamespace(card=types.SimpleNamespace(NAME='RF Out'))
    soc.gens[1].rfb_ch = types.SimpleNamespace(card=types.SimpleNamespace(NAME='RF Out'))
    soc.gens[3].rfb_ch = types.SimpleNamespace(card=types.SimpleNamespace(NAME='DC Out'))
    assert soc.dac_dither_targets(known_rf=True) == [0, 1]
    soc._dac_dither_req = 'auto'
    soc._apply_dac_dither()
    assert all(soc.get_dac_zc(g)['dither_bits'] == 0 for g in range(4))
    # a program with a small pulse on gen 0 and a large one on gen 1 (and something on unknown gen 2, DC gen 3)
    plan = {0: (True, 300), 1: (False, 16000), 2: (True, 10), 3: (True, 10)}
    assert soc.program_dac_dither(plan) == {'on': [0], 'off': [1]}
    assert [soc.get_dac_zc(g)['dither_bits'] for g in range(4)] == [9, 0, 0, 0]
    # the next program plays only on gen 1, small: gen 0 goes back to bypass
    assert soc.program_dac_dither({'1': [True, 100]}) == {'on': [1], 'off': [0]}
    assert [soc.get_dac_zc(g)['dither_bits'] for g in range(4)] == [0, 9, 0, 0]
    # gen 0 set by hand: later programs leave it alone
    soc.set_dac_dither(0, bits=11)
    assert soc.program_dac_dither(plan) == {'on': [], 'off': [1]}
    assert soc.get_dac_zc(0)['dither_bits'] == 11
    # an explicit fixed mode: applied at init, programs don't change it
    soc._dac_dither_req = False
    soc._apply_dac_dither()
    assert soc.program_dac_dither(plan) is None


def test_hand_setting_survives_init_default(qq):
    """A stage set by hand before the default is applied keeps its setting."""
    soc, zc = make_soc(qq)
    soc.gens[0].rfb_ch = types.SimpleNamespace(card=types.SimpleNamespace(NAME='RF Out'))
    soc.set_dac_zc(0, offset=-4)
    soc._dac_dither_req = None
    soc._apply_dac_dither()
    assert soc.get_dac_zc(0)['offset'] == -4 and soc.get_dac_zc(0)['dither_bits'] == 0
    assert soc['dac_dither']['gens'][0]['why'] == 'set by hand'


def test_lab_default_is_rf(qq):
    """Line 2 (lab library): dither on by default on known RF outputs only, set at initialization."""
    assert qq.QickSoc.DAC_DITHER_DEFAULT == 'rf'


def test_dither_only_stage(qq):
    """An image with the dither-only stage (INFO[31:24] = 0x07): mapped with its features, the RF dither
    default (gated 'rpdf') applies as on the full stage, and settings it lacks raise instead of being dropped."""
    soc, zc = make_soc(qq, missing=0x07)
    assert zc.dither_only
    assert soc['gens'][2]['zc']['features'] == {'offset': False, 'raw': False, 'dither_shapes': False}
    soc.gens[0].rfb_ch = types.SimpleNamespace(card=types.SimpleNamespace(NAME='RF Out'))
    soc._dac_dither_req = None
    soc._apply_dac_dither()
    st = soc.get_dac_zc(0)
    assert (st['dither_bits'], st['dither_shape'], st['dither_gate']) == (9, 'rpdf', True)
    assert st['offset'] == 0 and st['raw'] == 'off'
    for kw in ({'offset': 3}, {'raw': 'const', 'c0': 5}, {'dither_bits': 4, 'dither_shape': 'tpdf'}):
        with pytest.raises(RuntimeError, match='dither-only'):
            soc.set_dac_zc(1, **kw)
    with pytest.raises(RuntimeError, match='dither-only'):
        soc.set_dac_dither(1, bits=4, shape='tpdf')
    soc.dac_zc_off()
    assert soc.get_dac_zc(0)['dither_bits'] == 0


def test_stage_description(qq):
    from qick.qick_asm import dac_zc_text
    full = {'block': 'dac_zc_0', 'ch': 2, 'features': {'offset': True, 'raw': True, 'dither_shapes': True}}
    mini = dict(full, features={'offset': False, 'raw': False, 'dither_shapes': False})
    assert 'offset, test codes' in dac_zc_text(full)
    assert 'dither only' in dac_zc_text(mini)
