"""Library-only zero-crossing controls (slab/notes/dac-zero-crossing.md): RF-DAC decoder mode,
QMC offset and settings read-back on RFDC and QickSoc, against a stand-in xrfdc block.

qick.qick needs pynq, xrfdc and xrfclk, so these tests give it stand-ins.
"""
import sys
import types

import pytest

import qick  # noqa: F401  (the package imports as on a PC first)


class FakeDacBlock:
    """Properties as PYNQ's xrfdc exposes them for a DAC block."""

    def __init__(self):
        self.DecoderMode = 1
        self.NyquistZone = 1
        self.InvSincFIR = 0
        self.DataPathMode = 4
        self.InterpolationFactor = 1
        self.IMRPassMode = 0
        self.OutputCurr = 20000
        self._qmc = {'EnablePhase': 0, 'EnableGain': 0, 'GainCorrectionFactor': 0.0,
                     'PhaseCorrectionFactor': 0.0, 'OffsetCorrectionFactor': 0, 'EventSource': 2}
        self.MixerSettings = {'Freq': 0.0, 'MixerType': 1}
        self.qmc_writes = []

    @property
    def QMCSettings(self):
        return dict(self._qmc)

    @QMCSettings.setter
    def QMCSettings(self, v):
        self.qmc_writes.append(dict(v))
        self._qmc = dict(v)


@pytest.fixture
def qq(monkeypatch):
    saved = {n: m for n, m in sys.modules.items() if n.startswith(('qick', 'pynq', 'xrfdc', 'xrfclk'))}
    overlay = types.ModuleType('pynq.overlay')
    overlay.Overlay = type('Overlay', (), {})
    overlay.DefaultIP = type('DefaultIP', (), {})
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


def make_rf(qq, blocks):
    rf = object.__new__(qq.RFDC)
    rf._cfg = {'dacs': {b: {'index': [int(b[0]), int(b[1])]} for b in blocks}, 'dac_power': '20mA'}
    rf.settings_cache = {'dac': {b: {} for b in blocks}, 'adc': {}}
    rf._blocks = blocks
    rf._get_block = lambda t, b: rf._blocks[b]
    rf.logger = types.SimpleNamespace(info=lambda *a: None)
    return rf


def test_decoder_mode_set_and_read_back(qq):
    blocks = {'00': FakeDacBlock(), '01': FakeDacBlock()}
    rf = make_rf(qq, blocks)
    assert rf.get_dac_decoder_mode('00') == 'snr'
    assert rf.set_dac_decoder_mode('00', 'linearity') == 'linearity'
    assert blocks['00'].DecoderMode == 2 and blocks['01'].DecoderMode == 1
    assert rf.set_dac_decoder_mode('00', 1) == 'snr'
    with pytest.raises(RuntimeError):
        rf.set_dac_decoder_mode('00', 'max')
    with pytest.raises(RuntimeError):
        rf.set_dac_decoder_mode('00', 3)


def test_decoder_mode_write_that_does_not_stick_raises(qq):
    class Stuck(FakeDacBlock):
        @property
        def DecoderMode(self):
            return 1

        @DecoderMode.setter
        def DecoderMode(self, v):
            pass
    rf = make_rf(qq, {'00': Stuck()})
    with pytest.raises(RuntimeError):
        rf.set_dac_decoder_mode('00', 'linearity')


def test_qmc_offset_keeps_other_settings_and_is_immediate(qq):
    blk = FakeDacBlock()
    blk._qmc['GainCorrectionFactor'] = 1.25
    rf = make_rf(qq, {'00': blk})
    assert rf.set_dac_qmc_offset('00', -100) == -100
    w = blk.qmc_writes[-1]
    assert w['OffsetCorrectionFactor'] == -100 and w['EventSource'] == 0 and w['GainCorrectionFactor'] == 1.25
    with pytest.raises(RuntimeError):
        rf.set_dac_qmc_offset('00', 2048)


def test_settings_read_back(qq):
    rf = make_rf(qq, {'00': FakeDacBlock()})
    s = rf.get_dac_settings('00')
    assert s['decoder_mode'] == 'snr' and s['DataPathMode'] == 4 and s['dac_power'] == '20mA'
    assert s['QMCSettings']['OffsetCorrectionFactor'] == 0


class FakeSoc(dict):
    pass


def make_soc(qq, blocks):
    soc = FakeSoc()
    soc.rf = make_rf(qq, blocks)
    soc['rf'] = soc.rf._cfg
    soc['gens'] = [{'dac': b} for b in sorted(blocks)]
    soc._dac_blockname = types.MethodType(qq.QickSoc._dac_blockname, soc)
    return soc


def test_soc_init_default_leaves_firmware_setting(qq):
    blocks = {'00': FakeDacBlock(), '10': FakeDacBlock()}
    blocks['10'].DecoderMode = 2
    soc = make_soc(qq, blocks)
    qq.QickSoc._init_dac_decoder_modes(soc, None)
    assert [b.DecoderMode for b in blocks.values()] == [1, 2]
    assert soc['rf']['dacs']['00']['decoder_mode'] == 'snr'
    assert soc['rf']['dacs']['10']['decoder_mode'] == 'linearity'


def test_soc_init_all_and_dict(qq):
    blocks = {'00': FakeDacBlock(), '10': FakeDacBlock()}
    soc = make_soc(qq, blocks)
    qq.QickSoc._init_dac_decoder_modes(soc, 'linearity')
    assert [b.DecoderMode for b in blocks.values()] == [2, 2]
    soc = make_soc(qq, blocks)
    qq.QickSoc._init_dac_decoder_modes(soc, {1: 'snr'})       # generator 1 is DAC 10
    assert blocks['10'].DecoderMode == 1 and blocks['00'].DecoderMode == 2
    assert qq.QickSoc.set_dac_decoder_mode(soc, '00', 'snr') == 'snr'
    assert soc['rf']['dacs']['00']['decoder_mode'] == 'snr'


def test_soc_init_old_xrfdc_without_decoder_property(qq):
    class Old(FakeDacBlock):
        def __getattribute__(self, name):
            if name == 'DecoderMode':
                raise AttributeError(name)
            return object.__getattribute__(self, name)
    soc = make_soc(qq, {'00': Old()})
    qq.QickSoc._init_dac_decoder_modes(soc, None)
    assert soc['rf']['dacs']['00']['decoder_mode'] is None
    with pytest.raises(Exception):
        qq.QickSoc._init_dac_decoder_modes(soc, 'linearity')
