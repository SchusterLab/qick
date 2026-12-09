"""RF-board (ZCU216 QICK box) start-up writes.
 (a) attenuator resets sent with the daughter card deselected (nested enable_context);
 (b) GPIO expander default bits written in the opposite order to the one set_bits() uses.

Usage: python demo.py /path/to/qick/checkout

Runs offline. Real upstream code: qick.rfboard.BoardSelection, DacRfCard216, AdcRfCard216,
AdcDcCard216 and their chains, qick.drivers.hardware.AttenuatorPE43705, FilterADMV8818,
SwitchControl, GainLMH6401. Stubbed: pynq, xrfclk, xrfdc, cffi and qick.board_utils are empty
modules so the drivers import on a PC; the AXI GPIO behind BoardSelection, the SPI controllers
and the card's MCP23S08 expander are recorders. The three lines that build a card are copied from
RFQickSoc216V1Mixin (rfboard.py, "DAC daughter cards are the lower 4"):
    with self.board_sel.enable_context(board_id=card_num):
        gpio = GpioMCP23S08(...)        # here: a recorder
        card = DacRfCard216(card_num, self, gpio)

(a) For every attenuator write it records whether the card was selected (E/D bit set, SEL = card).
(b) It records the value add_MCP() writes to the expander of a DC In card (AdcDcCard216, declared
    defaults PD0=1, PD1=1) and the bit that set_bits() drives for net PD0 and PD1. The two must
    agree; which of them matches the board wiring cannot be settled without a board.
"""
import sys, os, types
import numpy as np


def stub_board_modules():
    class _Any:
        def __init__(self, *a, **k): pass
    def mod(name, **attrs):
        m = types.ModuleType(name)
        m.__dict__.update(attrs)
        m.__getattr__ = lambda attr: type(attr, (_Any,), {})
        sys.modules[name] = m
    mod('pynq'); mod('pynq.overlay', DefaultIP=_Any, Overlay=_Any)
    mod('pynq.buffer', allocate=lambda shape, dtype: np.zeros(shape, dtype=dtype))
    mod('pynq.lib'); mod('xrfclk'); mod('xrfdc'); mod('cffi')
    mod('qick.board_utils', read_dac_avtt=None, set_dac_avtt=None)

stub_board_modules()
sys.path.insert(0, os.path.join(sys.argv[1], 'qick_lib'))
import qick
import qick.rfboard as rfb

print("qick library:", os.path.dirname(qick.__file__), "version", qick.__version__)


class GpioChannel:
    """AXI GPIO channel driving the card-select lines."""
    def __init__(self):
        self.val = 0
    def write(self, val, mask):
        self.val = (self.val & ~mask) | (val & mask)

class GpioIP:
    def __init__(self):
        self.channel1 = GpioChannel()

class Spi:
    """Records each frame with the card-select state at the time it is sent."""
    def __init__(self, name, sel, log):
        self.name, self.sel, self.log = name, sel, log
        self.SPI_SSR = 0xff
    def en_level(self, nch, le, en_l):
        return le[0]
    def send_receive_m(self, msg, ch_en, cs_t):
        v = self.sel.val
        self.log.append((self.name, bytes(msg), bool(v & 8), v & 7))
        return bytes(len(msg))

class Mcp:
    """MCP23S08 on the card, configured as in the mixin (iodir=0xf0: pins 0-3 are outputs)."""
    def __init__(self):
        self.outputs = [0, 1, 2, 3]
        self.gpio_reg = 0
        self.writes = []
    def write_reg(self, reg, val):
        self.writes.append((reg, val))
        if reg == "GPIO_REG":
            self.gpio_reg = val
    def read_reg(self, reg):
        return self.gpio_reg
    set_bits = rfb.GpioMCP23S08.set_bits   # the real read-modify-write


class Soc:
    def __init__(self):
        self.gpio_ip = GpioIP()
        self.log = []
        self.board_sel = rfb.BoardSelection(self.gpio_ip)
        sel = self.gpio_ip.channel1
        self.attn_spi = Spi("attn", sel, self.log)
        self.filter_spi = Spi("filter", sel, self.log)


def build(card_cls, card_num):
    soc = Soc()
    mcp = Mcp()
    with soc.board_sel.enable_context(board_id=card_num):   # as in RFQickSoc216V1Mixin
        card = card_cls(card_num, soc, mcp)
    return soc, mcp, card


ok_a = True
print("--- (a) attenuator resets at start-up (each AttenuatorPE43705 writes 31.75 dB when created)")
for cls, card_num in [(rfb.DacRfCard216, 2), (rfb.AdcRfCard216, 5)]:
    soc, mcp, card = build(cls, card_num)
    att = [(sel, bid) for name, msg, sel, bid in soc.log if name == "attn"]
    good = sum(1 for sel, bid in att if sel and bid == card_num)
    print("%s in slot %d: %d attenuator writes, %d with the card selected, %d with no card selected"
          % (cls.__name__, card_num, len(att), good, sum(1 for sel, bid in att if not sel)))
    ok_a &= (good == len(att))
print("(a):", "OK - every attenuator write goes out with the card selected" if ok_a else
      "BUG - some attenuator writes go out after a nested enable_context() deselected the card")

print("--- (b) expander defaults on a DC In card (AdcDcCard216: PD0=1, PD1=1 declared)")
soc, mcp, card = build(rfb.AdcDcCard216, 4)
written = [v for r, v in mcp.writes if r == "GPIO_REG"][0]
iDev, bit_pd0 = card.switch_control.net2port["PD0"]
iDev, bit_pd1 = card.switch_control.net2port["PD1"]
intended = (1 << bit_pd0) | (1 << bit_pd1)
print("add_MCP writes GPIO_REG = 0x%02X; set_bits drives PD0 on bit %d and PD1 on bit %d, i.e. the declared defaults are 0x%02X in set_bits' order"
      % (written, bit_pd0, bit_pd1, intended))
mcp.gpio_reg = written
card.chains[0].disable()                       # real path: switch_control['PD0'] = 1 -> set_bits
print("after chains[0].disable() (sets PD0=1 through set_bits): GPIO_REG = 0x%02X" % mcp.gpio_reg)
ok_b = (written == intended)
print("(b):", "consistent" if ok_b else
      "UNSETTLED - add_MCP and set_bits disagree on bit order; which matches the wiring needs a board (no fix offered here)")

print("VERDICT (a):", "OK" if ok_a else "BUG")
print("VERDICT (b):", "consistent" if ok_b else "inconsistent in the library (needs a board to decide)")
