"""Off-board tests for the RF-board output gate (lab firmware with rfb_gate_gpio).

Lab RF-board images from standard-r31 on keep every RF-board connector output
high-impedance until software sets rfb_gate_gpio channel 1 bit 0.
RFQickSocMixin sets it before configuring the cards; on firmware without the
gate (stock images, older lab images) nothing is read or written.

qick.rfboard needs pynq, xrfclk and xrfdc, so these tests give it stand-ins and
build only the mixin's own part of the constructor (the QickSoc base is replaced).

Run:  .venv/bin/python -m pytest slab/tests
"""
import importlib
import logging
import sys
import types

import pytest

import qick  # before the stand-ins, so the package imports as on a PC


class FakeGpio:
    """axi_gpio register file: channel 1 data at 0x0, channel 2 data at 0x8."""
    def __init__(self, status_if_enabled=0x9, status_if_off=0x1):
        self.regs = {0x0: 0}
        self.on, self.off = status_if_enabled, status_if_off
        self.writes = []
        self.reads = []

    def write(self, offset, value):
        self.writes.append((offset, value))
        self.regs[offset] = value

    def read(self, offset):
        self.reads.append(offset)
        if offset == 0x8:
            return self.on if self.regs[0x0] & 1 else self.off
        return self.regs.get(offset, 0)


@pytest.fixture
def rfboard(monkeypatch):
    overlay = types.ModuleType('pynq.overlay')
    overlay.Overlay = type('Overlay', (), {})
    overlay.DefaultIP = type('DefaultIP', (), {'__init__': lambda self, description: None})
    buffer = types.ModuleType('pynq.buffer')
    buffer.allocate = None
    pynq = types.ModuleType('pynq')
    pynq.overlay, pynq.buffer = overlay, buffer
    xrfdc = types.ModuleType('xrfdc')
    xrfdc.RFdc = type('RFdc', (), {'__init__': lambda self, description: None})
    xrfclk = types.ModuleType('xrfclk')
    # board_utils loads libi2c.so at import; the mixin does not use it
    board_utils = types.ModuleType('qick.board_utils')
    board_utils.read_dac_avtt = board_utils.set_dac_avtt = board_utils.check_dac_avtt_control = None
    # the clock-chip utilities need cffi and spidev; drivers.hardware only names clock_models
    ipq_pkg = types.ModuleType('qick.ipq_pynq_utils')
    ipq = types.ModuleType('qick.ipq_pynq_utils.ipq_pynq_utils')
    ipq.clock_models = None
    ipq_pkg.ipq_pynq_utils = ipq
    monkeypatch.setitem(sys.modules, 'qick.ipq_pynq_utils', ipq_pkg)
    monkeypatch.setitem(sys.modules, 'qick.ipq_pynq_utils.ipq_pynq_utils', ipq)
    for name, mod in (('pynq', pynq), ('pynq.overlay', overlay), ('pynq.buffer', buffer),
                      ('xrfdc', xrfdc), ('xrfclk', xrfclk), ('qick.board_utils', board_utils)):
        monkeypatch.setitem(sys.modules, name, mod)
    # import qick.rfboard afresh against the stand-ins, and put every qick module (and the package's
    # attributes, which `import qick.x.y as z` follows) back afterwards, for the other tests
    before = {n for n in sys.modules if n == 'qick' or n.startswith('qick.')}
    for attr in ('qick', 'rfboard', 'streamer', 'drivers', 'ip', 'board_utils', 'ipq_pynq_utils'):
        # restored on teardown, or removed if it was not there before
        monkeypatch.setattr(qick, attr, getattr(qick, attr, None), raising=False)
    for name in [n for n in before if n != 'qick' and n not in ('qick.board_utils', 'qick.ipq_pynq_utils',
                                                               'qick.ipq_pynq_utils.ipq_pynq_utils')]:
        if name.split('.')[1] in ('qick', 'rfboard', 'streamer', 'drivers', 'ip'):
            monkeypatch.delitem(sys.modules, name)
    yield importlib.import_module('qick.rfboard')
    for name in [n for n in sys.modules if n.startswith('qick.') and n not in before]:
        del sys.modules[name]


def make_soc(rfboard, gpio, **kwargs):
    """The mixin's constructor on a stand-in base: records the order of gate and card configuration."""
    events = []

    class Base:
        def __init__(self, bitfile=None, clk_output=None, **kw):
            self.ip_dict = {'rfb_gate_gpio': {}} if gpio is not None else {}
            if gpio is not None:
                self.rfb_gate_gpio = gpio

    class Soc(rfboard.RFQickSocMixin, Base):
        def _rfb_config(self):
            events.append(('rfb_config', None if gpio is None else gpio.regs[0x0]))

    return Soc(bitfile='x.bit', **kwargs), events


def test_gate_opened_before_cards(rfboard):
    gpio = FakeGpio()
    soc, events = make_soc(rfboard, gpio)
    assert gpio.writes == [(0x0, 1)]          # software enable only; bypass (bit 1) left clear
    assert events == [('rfb_config', 1)]      # cards configured after the gate was opened
    assert soc.rfb_gate_status == 0x9


def test_gate_without_rf_board_warns(rfboard, caplog):
    gpio = FakeGpio(status_if_enabled=0x0, status_if_off=0x0)
    with caplog.at_level(logging.WARNING, logger='qick.rfboard'):
        soc, _ = make_soc(rfboard, gpio)
    assert soc.rfb_gate_status == 0x0
    assert 'no RF board detected' in caplog.text


def test_gate_left_alone_when_asked(rfboard):
    gpio = FakeGpio()
    soc, events = make_soc(rfboard, gpio, rfb_gate=False)
    assert gpio.writes == []
    assert soc.rfb_gate_status == 0x1
    assert events == [('rfb_config', 0)]


@pytest.mark.parametrize('rfb_gate', [True, False])
def test_firmware_without_gate_untouched(rfboard, rfb_gate):
    # stock images (qick_216_rfbv2 etc.) and lab images before r31 have no rfb_gate_gpio
    soc, events = make_soc(rfboard, None, rfb_gate=rfb_gate)
    assert soc.rfb_gate_status is None
    assert not hasattr(soc, 'rfb_gate_gpio')
    assert events == [('rfb_config', None)]
