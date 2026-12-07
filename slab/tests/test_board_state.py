"""Board state, read side (slab/notes/board-state.md): registry, reg_get, state_dump, state_diff,
init_writes, software shadows and bus locks, against stand-ins for pynq, xrfdc and xrfclk and a fake
QICK box (two DAC cards, two ADC cards, eight bias DACs).

The fake buses refuse every chip write unless the test is constructing the board, and check that the
right bus lock is held for every transfer after construction. The fake converter blocks refuse every
property write. So a read path that writes anything fails the test.
"""
import json
import pickle
import sys
import threading
import types

import pytest

import qick  # noqa: F401  (the package imports as on a PC first)


# ---------------------------------------------------------------------------------------------------
# module stand-ins (as in test_dac_decoder.py)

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
    try:
        import cffi  # noqa: F401  (the vendored clock-board utilities import it)
    except ImportError:
        monkeypatch.setitem(sys.modules, 'cffi', types.SimpleNamespace(FFI=None))
    for name in [n for n in sys.modules if n.startswith(('qick.', 'pynq', 'xrfdc', 'xrfclk'))]:
        del sys.modules[name]
    for name, mod in (('pynq', pynq), ('pynq.overlay', overlay), ('pynq.buffer', buffer), ('xrfdc', xrfdc),
                      ('xrfclk', xrfclk), ('qick.board_utils', bu)):
        sys.modules[name] = mod
    import qick.qick as qq
    import qick.rfboard  # noqa: F401
    qq._xrfclk = xrfclk
    qq._bu = bu
    yield qq
    for name in [n for n in sys.modules if n.startswith(('qick', 'pynq', 'xrfdc', 'xrfclk'))]:
        del sys.modules[name]
    sys.modules.update(saved)
    import qick as _q
    for n, m in saved.items():
        if n.startswith('qick.') and n.count('.') == 1:
            setattr(_q, n.split('.')[1], m)


# ---------------------------------------------------------------------------------------------------
# the fake QICK box

class World:
    """Shared state of the fake buses: which card is selected, whether writes are allowed, what was sent."""

    def __init__(self):
        self.allow_writes = True
        self.brd_sel = 0
        self.sent = []               # (bus, slot or None, ch_en, bytes)
        self.lock_check = None       # callable(bus) -> bool, set after construction

    def slot(self):
        return self.brd_sel & 0x7 if self.brd_sel & 0x8 else None

    def write(self, what):
        if not self.allow_writes:
            raise AssertionError('unexpected write: %s' % (what,))


class Mcp:
    def __init__(self, card_id):
        self.regs = {r: 0 for r in range(11)}
        self.regs[0] = 0xFF
        self.card_id = card_id

    def frame(self, world, data):
        op, reg, val = data
        if op & 1:
            v = self.regs[reg]
            if reg == 0x09:
                v = (self.card_id << 4) | (self.regs[0x0A] & 0x0F)
            return bytes([0, 0, v])
        world.write(('MCP23S08', reg, val))
        self.regs[reg] = val
        if reg == 0x09:
            self.regs[0x0A] = val
        return bytes(3)


class Admv:
    def __init__(self):
        self.regs = {0x000: 0, 0x001: 0, 0x003: 0x01, 0x004: 0x12, 0x005: 0x34, 0x020: 0, 0x021: 0}

    def frame(self, world, data):
        addr = ((data[0] & 0x7F) << 8) | data[1]
        if data[0] & 0x80:
            return bytes([0, 0, self.regs.get(addr, 0)])
        world.write(('ADMV8818', addr, data[2]))
        self.regs[addr] = data[2]
        return bytes(3)


class Lmh:
    def __init__(self):
        self.regs = {0: 0x03, 1: 0x00, 2: 0x20, 4: 0x8C, 5: 0x45}

    def frame(self, world, data):
        if data[0] & 0x80:
            return bytes([0xFF, self.regs.get(data[0] & 0x7F, 0)])
        world.write(('LMH6401', data[0], data[1]))
        self.regs[data[0]] = data[1]
        return bytes(2)


class Dac11001:
    def __init__(self):
        # power-on state (data sheet): CONFIG1 0x004C80, code 0
        self.regs = {1: 0, 2: 0x004C80, 3: 0, 5: 0x1, 6: 0}
        self.latched = None

    def frame(self, world, data):
        cmd = data[3]
        val = int.from_bytes(data[:3], 'little')
        if cmd & 0x80:
            self.latched = cmd & 0x7F
            return bytes(4)
        addr = cmd & 0x7F
        if addr == 0 and val == 0:          # the read's second frame: a NOP that clocks the data out
            v = self.regs.get(self.latched, 0)
            return v.to_bytes(3, 'little') + bytes(1)
        world.write(('DAC11001', addr, val))
        self.regs[addr] = val
        return bytes(4)


class FakeSpi:
    """Stands in for qick.drivers.hardware.spi."""

    def __init__(self, world, name, devices, lock_name):
        self.world, self.name, self.devices, self.lock_name = world, name, devices, lock_name
        self.SPI_SSR = 0
        self.configs = []

    def config(self, **kw):
        self.world.write(('SPICR', self.name))
        self.configs.append(kw)

    def en_level(self, nch=4, chlist=[0], en_l="high"):
        from qick.drivers.hardware import spi
        return spi.en_level(self, nch, chlist, en_l)

    def send_receive_m(self, data, ch_en, cs_t="pulse"):
        w = self.world
        if w.lock_check is not None:
            assert w.lock_check(self.lock_name), 'transfer on %s without its lock' % self.name
        slot = w.slot()
        w.sent.append((self.name, slot, ch_en, bytes(data)))
        dev = self.devices(slot, ch_en, data)
        if dev is None:
            # nothing answers: MISO floats high; a write into nothing is still a write
            if not self._is_read(data):
                w.write((self.name, slot, ch_en, bytes(data)))
            return bytes([0xFF] * len(data))
        return dev.frame(w, bytes(data))

    def _is_read(self, data):
        return self.name == 'filter' and len(data) == 3 and data[0] in (0x41,)


class Atten:
    def frame(self, world, data):
        world.write(('PE43705', data))
        return bytes(2)


class FakeGpioChannel:
    def __init__(self, ip):
        self.ip = ip

    def write(self, val, mask):
        self.ip.on_write(val, mask)


class FakeGpioIp:
    def __init__(self, world, name, allowed=False):
        self.world, self.name, self.allowed = world, name, allowed
        self.data = {0x0: 0, 0x8: 0}
        self.channel1 = FakeGpioChannel(self)

    def on_write(self, val, mask):
        if not self.allowed:
            self.world.write((self.name, val))
        self.data[0] = (self.data[0] & ~mask) | (val & mask)
        if self.name == 'brd_sel':
            self.world.brd_sel = self.data[0]
            self.world.sent.append(('brd_sel', None, None, bytes([self.data[0]])))
        else:
            self.world.sent.append((self.name, None, None, bytes([self.data[0]])))

    def read(self, off):
        return self.data.get(off, 0)


class FakeBlock:
    """xrfdc block properties; every property write fails."""
    FROZEN = False

    def __init__(self, **props):
        for k, v in props.items():
            object.__setattr__(self, k, v)

    def __setattr__(self, k, v):
        if FakeBlock.FROZEN:
            raise AssertionError('unexpected converter write: %s = %r' % (k, v))
        object.__setattr__(self, k, v)


def dac_block(nqz=1, freq=1000.0):
    return FakeBlock(MixerSettings={'Freq': freq, 'MixerType': 2, 'FineMixerScale': 0, 'PhaseOffset': 0.0},
                     QMCSettings={'EnableGain': 0, 'OffsetCorrectionFactor': 0}, CoarseDelaySettings={'CoarseDelay': 0},
                     NyquistZone=nqz, DecoderMode=1, OutputCurr=20000, InvSincFIR=0, IMRPassMode=0,
                     InterpolationFactor=1, DataPathMode=4, FabWrVldWords=8, EnabledInterrupts=0,
                     BlockStatus={'IsEnabled': 1})


def adc_block():
    # no 'Dither' property: an older binding without that getter
    return FakeBlock(MixerSettings={'Freq': 0.0, 'MixerType': 2, 'FineMixerScale': 0}, QMCSettings={},
                     CoarseDelaySettings={}, NyquistZone=1, DSA={'Attenuation': 3.0}, CalibrationMode=2,
                     CalFreeze={'FreezeCalibration': 0}, ThresholdSettings={'ThresholdMode': [0, 0]},
                     DecimationFactor=8, FabRdVldWords=8, EnabledInterrupts=0, BlockStatus={'IsEnabled': 1})


class FakeTile:
    def __init__(self, blocks):
        self.blocks = blocks
        object.__setattr__(self, 'PLLConfig', {'RefClkDivider': 1, 'FeedbackDivider': 40, 'OutputDivider': 1,
                                               'SampleRate': 9.8304})
        self.PLLLockStatus = 2
        self.ClockSource = 1
        self.FabClkOutDiv = 2
        self.started = 0

    def StartUp(self):
        self.started += 1


def make_soc(qq, world, board_reset=True, fpga=None):
    """A fake RFQickSoc216V1, not yet configured. The chips on the RF board live in the world and survive a
    new soc (a library restart); the FPGA GPIO blocks are new (their registers reset, as after a bitstream
    load) unless fpga gives the previous soc's (a reconnect without a download)."""
    from qick import rfboard
    rf = object.__new__(qq.RFDC)
    dblocks = {'00': dac_block(), '01': dac_block(nqz=2)}
    ablocks = {'20': adc_block()}
    rf._cfg = {'ip_type': 2, 'dac_power': '20mA',
               'dacs': {'00': {'index': [0, 0]}, '01': {'index': [0, 1]}},
               'adcs': {'20': {'index': [2, 0]}},
               'tiles': {'dac': {0: {'f_ref': 245.76, 'fs': 9830.4}}, 'adc': {2: {'f_ref': 245.76, 'fs': 9830.4}}}}
    rf.settings_cache = {'dac': {'00': {}, '01': {}}, 'adc': {'20': {}}}
    rf.dac_tiles = [FakeTile([dblocks['00'], dblocks['01']])]
    rf.adc_tiles = [None, None, FakeTile([ablocks['20']])]
    rf.IPStatus = {'DACTileStatus': [{'TileState': 15}], 'ADCTileStatus': [{}, {}, {'TileState': 15}]}
    rf.logger = types.SimpleNamespace(info=lambda *a: None)

    # daughter cards: slot 0 RF Out (ID 3), slot 1 DC Out (ID 1), slot 4 RF In (ID 2), slot 5 DC In (ID 0)
    if not hasattr(world, 'cards'):
        world.cards = {0: {4: Mcp(3), 0: Admv(), 1: Admv(), 2: Admv(), 3: Admv()},
                       1: {4: Mcp(1)},
                       4: {2: Mcp(2), 0: Admv(), 1: Admv()},
                       5: {2: Mcp(0), 0: Lmh(), 1: Lmh()}}
        world.biases = {i: Dac11001() for i in range(8)}
    cards, biases = world.cards, world.biases
    attn = Atten()

    filter_spi = FakeSpi(world, 'filter', lambda slot, ch, d: cards.get(slot, {}).get(ch), 'card_bus')
    attn_spi = FakeSpi(world, 'attn', lambda slot, ch, d: attn, 'attn_bus')
    bias_spi = FakeSpi(world, 'bias', lambda slot, ch, d: biases.get(ch), 'bias_bus')
    if fpga is None:
        brd_sel_gpio = FakeGpioIp(world, 'brd_sel', allowed=True)
        bias_gpio = FakeGpioIp(world, 'bias_gpio')
        gate = FakeGpioIp(world, 'rfb_gate_gpio')
        gate.data[0x8] = 0xF
        uid = FakeGpioIp(world, 'fw_uid_gpio')
        uid.data = {0x0: 0x12345678, 0x8: 1}
    else:
        brd_sel_gpio, bias_gpio, gate, uid = fpga

    soc = object.__new__(rfboard.RFQickSoc216V1)
    soc._board_reset_req = board_reset
    soc._cfg = {'board': 'ZCU216', 'sw_version': 'test', 'fw_timestamp': 'test', 'extra_description': []}
    soc['rf'] = rf._cfg
    soc.rf = rf
    soc._bstate = qq.board_state.BoardState(soc)
    soc.rfb_control = types.SimpleNamespace(brd_sel_gpio=brd_sel_gpio, attn_spi=attn_spi, filter_spi=filter_spi,
                                            bias_spi=bias_spi, bias_gpio=bias_gpio)
    blocks = {'rfb_gate_gpio': gate, 'fw_uid_gpio': uid, 'rfb_control/brd_sel_gpio': brd_sel_gpio,
              'rfb_control/bias_gpio': bias_gpio}
    soc.ip_dict = {k: {} for k in blocks}
    soc._get_block = lambda path: blocks[path]
    soc.gens, soc.avg_bufs = [], []
    soc.biases, soc.dac_chains, soc.adc_chains = [], [], []
    soc.clear_interrupts = lambda **kw: None
    soc.fake = types.SimpleNamespace(dblocks=dblocks, ablocks=ablocks, gate=gate, bias_gpio=bias_gpio,
                                     fpga=(brd_sel_gpio, bias_gpio, gate, uid))
    return soc


@pytest.fixture
def box(qq):
    """A constructed fake box: _rfb_config ran with writes allowed; afterwards every chip write fails and
    every transfer must hold its bus lock."""
    world = World()
    soc = make_soc(qq, world)
    type(soc)._rfb_config(soc)
    soc._finish_board_state()
    world.allow_writes = False
    FakeBlock.FROZEN = True
    locks = soc._bstate.locks
    world.lock_check = lambda name: locks[name].held()
    world.sent.clear()
    yield soc, world
    FakeBlock.FROZEN = False


# ---------------------------------------------------------------------------------------------------
# tests

def test_registry_lists_devices_with_classes(box):
    soc, world = box
    reg = soc.board_devices()
    names = set(reg)
    for n in ('rfdc.dac.00', 'rfdc.adc.20', 'rfdc.dactile.0', 'rfdc.adctile.2', 'clk.lmk', 'clk.lmx',
              'board.dac_avtt', 'fpga.rfb_gate', 'fpga.fw_uid', 'fpga.brd_sel', 'rfb.bias_switch',
              'rfb.bias0', 'rfb.bias7', 'rfb.card0', 'rfb.card2', 'rfb.dac0.attn1', 'rfb.dac3.attn2',
              'rfb.dac0.filter', 'rfb.adc0.attn', 'rfb.adc0.filter', 'rfb.adc2.vga', 'rfb.adc3.vga'):
        assert n in names, n
    assert 'fpga.clk104_mux' not in names            # not in this image's ip_dict
    assert reg['rfb.card2']['present'] is False and 'no recognised card' in reg['rfb.card2']['reason']
    assert reg['rfb.dac0.attn1']['registers']['ATT']['readback'] == 'shadow'
    assert reg['rfb.dac0.attn1']['bus'] == {'bus': 'attenuator SPI (attn_spi)', 'card_select': 0, 'address': 0,
                                             'note': reg['rfb.dac0.attn1']['bus']['note']}
    assert reg['rfb.dac5.filter' if 'rfb.dac5.filter' in reg else 'rfb.dac1.filter']['bus']['chip_select'] == 1
    assert reg['rfb.card0']['registers']['GPIO_REG'] == {'addr': 9, 'access': 'rw', 'readback': 'live',
                                                         'effect': 'outputs', 'note': 'pin levels; upper nibble is the card ID'}
    assert reg['rfb.bias3']['registers']['TRIGGER_REG']['readback'] == 'none'
    assert reg['clk.lmk']['registers']['program']['effect'] == 'clocks'
    assert reg['rfdc.dac.00']['registers']['cached:nqz']['access'] == 'derived'
    for d in reg.values():
        for r in d['registers'].values():
            assert r['readback'] in ('live', 'hw_copy', 'shadow', 'none')
            assert r['effect'] in ('harmless', 'outputs', 'clocks', 'resets_state')
    assert world.sent == []                          # the registry reads nothing


def test_each_provenance_class(box):
    soc, world = box
    # hardware: a filter register read through the card bus, card selected for the transfer only
    it = soc.reg_get('rfb.dac0.filter', 'ADI_SPI_CONFIG_A')
    assert it['provenance'] == 'hardware' and it['value'] == 0x3C and it['readback'] == 'live'
    assert [x for x in world.sent if x[0] == 'filter'][-1][:3] == ('filter', 0, 0) and world.slot() is None
    assert soc.reg_get('rfb.dac0.filter', 0x000)['value'] == 0x3C          # by address
    assert soc.reg_get('rfb.dac0.filter', '0x000')['register'] == 'ADI_SPI_CONFIG_A'
    # shadow: the first attenuator of card 0, written at construction with the card selected
    it = soc.reg_get('rfb.dac0.attn1', 'ATT')
    assert it['provenance'] == 'shadow' and it['value'] == 31.75
    assert it['last_write']['by'] == 'construction' and it['last_write']['card_selected'] is True
    # cache: Nyquist zone, filled by a library read, checked against a fresh read
    soc.rf.settings_cache['dac']['01']['nqz'] = 2
    it = soc.reg_get('rfdc.dac.01', 'cached:nqz')
    assert it['provenance'] == 'cache' and it['value'] == 2 and it['live'] == 2 and it['agrees'] is True
    # unknown: the clock chips were not programmed by this process
    it = soc.reg_get('clk.lmk', 'program')
    assert it['provenance'] == 'unknown' and it['value'] is None and 'since start' in it['reason']
    # hw_copy registers report hardware provenance and say what they are
    it = soc.reg_get('rfb.bias_switch', 'ch1_data')
    assert it['provenance'] == 'hardware' and it['readback'] == 'hw_copy' and it['value'] == 1


def test_stale_converter_cache_is_flagged(box):
    soc, world = box
    soc.rf.settings_cache['dac']['00'].update({'nqz': 2, 'mixer_freq': 1000.0 + 1e-9, 'decoder_mode': 'snr'})
    d = soc.state_dump(['rfdc.dac.00'])['devices']['rfdc.dac.00']['registers']
    assert d['cached:nqz']['stale'] is True and d['cached:nqz']['agrees'] is False
    assert d['cached:nqz']['value'] == 2 and d['cached:nqz']['live'] == 1
    assert d['cached:mixer_freq']['agrees'] is True and 'stale' not in d['cached:mixer_freq']
    assert d['cached:decoder_mode']['agrees'] is True
    assert d['cached:mixer_scale']['provenance'] == 'unknown'      # nothing cached yet
    # the tile sample rate in the config vs the PLL
    soc.rf['tiles']['dac'][0]['fs'] = 6000.0
    t = soc.reg_get('rfdc.dactile.0', 'cached:fs')
    assert t['provenance'] == 'cache' and t['stale'] is True and abs(t['live'] - 9830.4) < 1e-9


def test_dump_marks_unreadable_items_and_is_plain(box, qq):
    soc, world = box
    qq._bu.read_dac_avtt = None                       # no power monitor in the stand-in
    dump = soc.state_dump()
    devs = dump['devices']
    # a getter the binding lacks, a register not read on purpose, an absent card, the rail select line
    assert devs['rfdc.adc.20']['registers']['Dither']['provenance'] == 'unknown'
    assert 'no getter' in devs['rfdc.adc.20']['registers']['Dither']['reason']
    assert devs['rfdc.adc.20']['registers']['CalCoefficients']['provenance'] == 'unknown'
    assert devs['rfb.card0']['registers']['INTCAP_REG']['provenance'] == 'unknown'
    assert devs['rfb.card2']['present'] is False
    assert all(i['provenance'] == 'unknown' for i in devs['rfb.card2']['registers'].values())
    assert devs['board.dac_avtt']['registers']['select_line']['provenance'] == 'unknown'
    assert 'read failed' in devs['board.dac_avtt']['registers']['rail_voltage']['reason']
    # decoded items
    assert devs['rfb.card0']['registers']['decoded:card_id']['value'] == 3
    assert devs['rfb.card0']['registers']['decoded:power'] == {**devs['rfb.card0']['registers']['decoded:power'],
                                                               'value': {'RFOUT5V0_EN0': 0, 'RFOUT5V0_EN1': 0}}
    assert devs['rfb.dac0.filter']['registers']['decoded:filter']['provenance'] == 'unknown'   # 0x00: never set
    assert devs['rfb.adc2.vga']['registers']['decoded:gain_db']['value'] == -6
    assert abs(devs['rfb.bias0']['registers']['decoded:setpoint_v']['value']) < 1e-9
    assert devs['fpga.fw_uid']['registers']['ch1_data']['value'] == 0x12345678
    # plain data: survives JSON and pickle (the Pyro proxy uses pickle)
    assert json.loads(json.dumps(dump))['schema'] == 1
    assert pickle.loads(pickle.dumps(dump)) == dump
    assert dump['init_writes'] == soc.init_writes()


def test_diff_separates_changed_and_cannot_compare(box):
    soc, world = box
    a = soc.state_dump(['rfb.', 'rfdc.dac.00'])
    # change the hardware behind the library's back: a filter setting and a bias setpoint
    world.cards[0][0].regs[0x020] = 0xC9      # hpf band 1, lpf band 1
    world.cards[0][0].regs[0x021] = 0x23
    world.biases[2].regs[1] = 0x90000 << 4
    world.allow_writes = True
    FakeBlock.FROZEN = False
    soc.rfb_set_dac_rf(1, 10.0, 20.0)         # a library write: shadows change
    world.allow_writes = False
    FakeBlock.FROZEN = True
    b = soc.state_dump(['rfb.', 'rfdc.dac.00'])
    diff = soc.state_diff(a, b)
    changed = {(c['device'], c['register']) for c in diff['changed']}
    assert ('rfb.dac0.filter', 'WR0_SW') in changed and ('rfb.dac0.filter', 'WR0_FILTER') in changed
    assert ('rfb.bias2', 'DAC_DATA_REG') in changed and ('rfb.bias2', 'decoded:setpoint_v') in changed
    assert ('rfb.card0', 'OLAT_REG') in changed      # the power enable rfb_set_dac_rf turned on
    cc = {(c['device'], c['register']): c for c in diff['cannot_compare']}
    # attenuators are shadows: never counted as equal, listed with both sides
    assert cc[('rfb.dac1.attn1', 'ATT')]['a']['provenance'] == 'unknown'
    assert cc[('rfb.dac1.attn1', 'ATT')]['b'] == {'provenance': 'shadow', 'value': 10.0}
    assert cc[('rfb.dac0.attn1', 'ATT')]['a']['provenance'] == 'shadow'
    # the filter decode was unknown before (0x00 is not a word the library writes), so it cannot be compared
    assert cc[('rfb.dac0.filter', 'decoded:filter')]['b'] == {'provenance': 'hardware', 'value': {'hpf': 2, 'lpf': 3}}
    assert ('rfb.card2', 'GPIO_REG') in cc and ('rfdc.dac.00', 'CalCoefficients') not in cc
    assert diff['same'] > 50 and not diff['only_in_a'] and not diff['only_in_b']
    # the pure function gives the same, client side
    from qick.board_state import state_diff
    assert state_diff(a, b) == diff
    # a device missing on one side
    b2 = dict(b, devices={k: v for k, v in b['devices'].items() if k != 'rfb.bias7'})
    assert soc.state_diff(a, b2)['only_in_a'] == [{'device': 'rfb.bias7'}]


def test_attenuator_shadow_before_and_after_a_write(box):
    soc, world = box
    # channel 1 of the RF Out card: its construction write went out while the card was deselected
    it = soc.reg_get('rfb.dac1.attn2', 'ATT')
    assert it['provenance'] == 'unknown' and 'not selected' in it['reason']
    assert it['last_write']['value'] == 31.75 and it['last_write']['card_selected'] is False
    world.allow_writes = True
    assert soc.rfb_set_dac_rf(1, 10.0, 20.25) == (10.0, 20.25)
    world.allow_writes = False
    it = soc.reg_get('rfb.dac1.attn2', 'ATT')
    assert it['provenance'] == 'shadow' and it['value'] == 20.25
    assert it['last_write']['by'] == 'library call' and it['last_write']['card_selected'] is True
    assert it['last_write']['step'] == 81
    # what reached the bus: the attenuator frames went out with card 0 selected, under both locks
    frames = [s for s in world.sent if s[0] == 'attn']
    assert frames[-2:] == [('attn', 0, 1, bytes([40, 2])), ('attn', 0, 1, bytes([81, 3]))]
    # the ADC side: channel 0 of the RF In card was written with the card selected
    assert soc.reg_get('rfb.adc0.attn', 'ATT')['provenance'] == 'shadow'
    assert soc.reg_get('rfb.adc1.attn', 'ATT')['provenance'] == 'unknown'


def test_init_writes_contents(box):
    soc, world = box
    w = soc.init_writes()
    assert [x['seq'] for x in w] == list(range(len(w)))
    by = {}
    for x in w:
        by.setdefault((x['device'], x['register']), []).append(x)
    # bias DACs: control word, then 0 V, on all eight; then the bias switch closed
    for i in range(8):
        assert by[('rfb.bias%d' % i, 'CONFIG1_REG')][0]['value'] == 0x4E00
        assert by[('rfb.bias%d' % i, 'DAC_DATA_REG')][0]['note'] == '0.000000 V'
    assert by[('rfb.bias_switch', 'ch1_data')][0]['value'] == 1
    # card GPIO expanders: direction and default outputs, including the empty slots' expander direction
    assert by[('rfb.card0', 'IODIR_REG')][0]['value'] == 0xF0
    assert by[('rfb.card0', 'GPIO_REG')][0]['value'] == 0x00
    assert by[('rfb.card5', 'GPIO_REG')][0]['value'] == 0x0C       # DC In: PD0, PD1 defaults (see notes)
    assert ('rfb.card2', 'IODIR_REG') in by and ('rfb.card7', 'IODIR_REG') in by
    # filters: SDO enable on every RF channel
    for dev in ('rfb.dac0.filter', 'rfb.dac3.filter', 'rfb.adc0.filter', 'rfb.adc1.filter'):
        assert by[(dev, 'ADI_SPI_CONFIG_A')][0]['value'] == 0x3C
    # attenuators at 31.75 dB; only the first channel of each RF card had its card selected
    att = {x['device']: x for x in w if x['register'] == 'ATT'}
    assert set(att) == {'rfb.dac%d.attn%d' % (c, j) for c in range(4) for j in (1, 2)} | {'rfb.adc0.attn', 'rfb.adc1.attn'}
    assert all(x['value'] == 31.75 for x in att.values())
    assert {d for d, x in att.items() if x['card_selected']} == {'rfb.dac0.attn1', 'rfb.dac0.attn2', 'rfb.adc0.attn'}
    assert 'not selected' in att['rfb.dac2.attn1']['note']
    # DC In gain amplifiers at -6 dB (register value 32)
    assert by[('rfb.adc2.vga', 'GAIN_REG')][0]['value'] == 32
    # ADC tile restart (recalibration) and the interrupt clear
    assert by[('rfdc.adctile.2', 'StartUp')][0]['effect'] == 'resets_state'
    assert soc.rf.adc_tiles[2].started == 1
    assert ('rfdc', 'interrupts') in by
    assert all(x['effect'] in ('harmless', 'outputs', 'clocks', 'resets_state') for x in w)


def test_construction_summary_logged_once(qq, caplog):
    world = World()
    soc = make_soc(qq, world)
    type(soc)._rfb_config(soc)
    with caplog.at_level('INFO', logger='qick.board_state'):
        soc._finish_board_state()
        soc._finish_board_state()
    lines = [r.getMessage() for r in caplog.records if r.name == 'qick.board_state']
    assert len(lines) == 1 and 'construction wrote' in lines[0] and 'not selected' in lines[0]
    # after construction nothing more is recorded as a construction write
    n = len(soc.init_writes())
    soc.rfb_set_bias(0, 1.0)
    assert len(soc.init_writes()) == n


def test_locks_held_for_reads_and_existing_accessors(box):
    soc, world = box
    locks = soc._bstate.locks
    before = {n: locks[n].acquisitions for n in locks.ORDER}
    soc.state_dump()                       # the fake buses assert the lock on every transfer
    soc.rfb_get_bias(3)
    soc.reg_get('rfb.adc2.vga', 'GAIN_REG')
    after = {n: locks[n].acquisitions for n in locks.ORDER}
    for n in ('rfdc', 'card_bus', 'bias_bus'):
        assert after[n] > before[n], n
    # without the lock, a transfer fails the fake bus
    with pytest.raises(AssertionError):
        soc.biases[0].get_volt()
    # the lock serialises two threads on one bus
    order = []
    lk = locks['card_bus']

    def other():
        with soc._bus_lock('card_bus'):
            order.append('other')
    with soc._bus_lock('card_bus', 'attn_bus'):
        assert lk.held() and locks['attn_bus'].held() and not locks['bias_bus'].held()
        t = threading.Thread(target=other)
        t.start()
        t.join(0.2)
        order.append('main')
    t.join()
    assert order == ['main', 'other']


def test_no_read_path_writes(box, qq):
    soc, world = box
    qq._bu.read_dac_avtt = lambda: 2.5
    soc.state_dump()
    for dev, d in soc.board_devices().items():
        for reg in d['registers']:
            soc.reg_get(dev, reg)
    # only read frames went out on the card and bias buses, and nothing on the attenuator bus
    assert not [s for s in world.sent if s[0] == 'attn']
    for bus, slot, ch, data in world.sent:
        if bus == 'filter':
            assert (len(data) == 3 and (data[0] & 0x80 or data[0] & 1)) or (len(data) == 2 and data[0] & 0x80), data
            assert slot is not None
        elif bus == 'bias':
            assert data[3] & 0x80 or data == bytes(4), data
    assert world.slot() is None            # every card read leaves the card deselected
    assert soc.fake.bias_gpio.data[0] == 1


class FakeXrfclkModule(types.ModuleType):
    pass


def test_clock_shadow_and_unchanged_write(qq, monkeypatch):
    world = World()
    soc = make_soc(qq, world)
    soc['refclk_freq'] = 245.76
    soc.download = lambda: None
    monkeypatch.setattr(qq.time, 'sleep', lambda s: None)
    inner = types.ModuleType('xrfclk.xrfclk')
    lmk_words = [0x000090, 0x000010] + [0x001000 + i for i in range(53)] + [0x012C22] + [0x002000 + i for i in range(24)] + [0x01471A]
    lmk_words[1] = 0x000010
    calls = []

    def read_tics():
        inner._Config = {'lmk04828': {245.76: list(lmk_words)}, 'lmx2594': {491.52: [0x700000, 0x6F0000]}}
    inner._find_devices = lambda: calls.append('find')
    inner._read_tics_output = read_tics
    inner.lmk_devices = [{}]
    inner.lmx_devices = [{}, {}]
    qq._xrfclk.xrfclk = inner
    qq._xrfclk.set_ref_clks = lambda **kw: calls.append(('set_ref_clks', kw, list(inner._Config['lmk04828'][245.76])))
    assert soc.reg_get('clk.lmx', 'program')['provenance'] == 'unknown'
    soc.set_all_clks(clk_output=True, external_clk=None)
    # what was written is what the library always wrote: the file words with word 55 patched
    kw, written = calls[-1][1], calls[-1][2]
    assert kw == {'lmk_freq': 245.76, 'lmx_freq': 491.52}
    assert written[55] == 0x012C02 and written[80] == 0x01471A
    it = soc.reg_get('clk.lmk', 'program')
    assert it['provenance'] == 'shadow' and it['value']['chip'] == 'lmk04828'
    assert it['value']['modified'] == [{'index': 55, 'file': '0x012C22', 'written': '0x012C02'}]
    assert it['value']['n_words'] == len(lmk_words) and len(it['value']['words_sha256']) == 64
    assert it['value']['words_sha256'] != it['value']['file_words_sha256']
    assert it['value']['devices_found'] == 1 and it['value']['by'] == 'construction'
    assert it['value']['readback_setup']['spi_3wire'] == 'disabled'      # word 0x000010 sets SPI_3WIRE_DIS
    lmx = soc.reg_get('clk.lmx', 'program')['value']
    assert lmx['modified'] == [] and lmx['devices_found'] == 2
    assert [x['device'] for x in soc.init_writes() if x['register'] == 'program'] == ['clk.lmk', 'clk.lmx']


def test_lmk_readback_setup_decode(qq):
    from qick.board_state import lmk_readback_setup
    # 4-wire: 3-wire disabled, CLKin_SEL1 as push-pull output muxed to SPI readback, Status_LD1 lock detect
    words = [0x000010, 0x014833 & 0xFFFF00 | 0x02, 0x014933, 0x015F0B]
    d = lmk_readback_setup(words)
    assert d == {'spi_3wire': 'disabled', 'readback_pins': ['CLKin_SEL1'], 'sdio_readback': 'push-pull'}
    assert lmk_readback_setup([0x000000, 0x015F3B])['readback_pins'] == ['Status_LD1']


def test_admv_decode_inverts_set_filter_raw(qq):
    from qick.board_state import decode_admv8818
    from qick.drivers.hardware import FilterADMV8818
    got = {}

    class F(FilterADMV8818):
        def __init__(self):
            pass

        def write_reg(self, reg, value):
            got[reg] = value
    f = F()
    for hpf, lpf in ((-1, -1), (0, 63), (17, 5), (63, -1), (-1, 40)):
        f.set_filter_raw(hpf, lpf)
        assert decode_admv8818(got['WR0_SW'], got['WR0_FILTER']) == {'hpf': hpf, 'lpf': lpf}
    assert decode_admv8818(0x00, 0x00) is None


def test_clock_id_read_does_nothing_without_a_device(box, monkeypatch):
    soc, world = box
    from qick import board_state
    monkeypatch.setattr(board_state, '_find_spidev', lambda c: None)
    out = soc.clock_chip_read_ids()
    assert out['done'] is False and 'no SPI device' in out['reason']
    monkeypatch.setattr(board_state, '_find_spidev', lambda c: (98, 7))
    out = soc.clock_chip_read_ids()
    assert out['done'] is False and 'does not bind' in out['reason']


def test_public_methods_for_the_proxy(qq):
    """Pyro4 (REQUIRE_EXPOSE = False in qick.pyro) exposes every public method of the registered QickSoc;
    names starting with '_' are not exposed. All new entry points are public and return plain data."""
    for name in ('board_devices', 'reg_get', 'state_dump', 'state_diff', 'init_writes', 'clock_chip_read_ids'):
        assert callable(getattr(qq.QickSoc, name)) and not name.startswith('_')


def test_observer_failure_does_not_change_a_write(qq):
    from qick.drivers.hardware import GainLMH6401
    sent = []

    class Bus:
        def send_receive_m(self, data, ch_en, cs_t):
            sent.append(bytes(data))
            return bytes(2)

        def _lab_observer(self, *a):
            raise RuntimeError('boom')
    g = GainLMH6401(Bus(), ch_en=0)
    assert g.set_gain(10) == 10
    assert sent == [bytes([0x02, 32]), bytes([0x02, 16])]
