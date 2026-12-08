"""Demo: DacRfCard216.disable_all() (ZCU216 RF board, "RF Out" daughter card) uses the RF In card's
net names, so it raises KeyError and switches nothing off.

Usage:  python demo.py /path/to/qick/checkout

Runs offline on a PC. What is stubbed (nothing else):
  - modules pynq, pynq.overlay, pynq.buffer, xrfdc, xrfclk, cffi: empty stand-ins, only so that
    qick.rfboard can be imported off the board; none of them is called;
  - qick.board_utils.pmbus: stand-in, because it loads libi2c.so at import;
  - the RF board's daughter-card bus: CardBus models brd_sel_gpio (which card is selected) and the
    SPI controller behind it; it records every SPI transfer together with the card selected at that
    moment, and keeps the output latch of each card's MCP23S08 GPIO expander.
The QICK code exercised is the real code of the checkout: BoardSelection, GpioMCP23S08, SwitchControl,
DacRfCard216 / DacRfChain216 (with their attenuator and filter drivers) from qick/rfboard.py and
qick/drivers/hardware.py.
Prints BUG (exit 1) or OK (exit 0).
"""
import os
import sys
import types
import traceback

CHECKOUT = os.path.abspath(sys.argv[1])
sys.path.insert(0, os.path.join(CHECKOUT, 'qick_lib'))


def install_stubs():
    class DefaultIP:
        def __init__(self, description):
            pass
    overlay = types.ModuleType('pynq.overlay')
    overlay.Overlay = type('Overlay', (), {})
    overlay.DefaultIP = DefaultIP
    buffer = types.ModuleType('pynq.buffer')
    buffer.allocate = None
    pynq = types.ModuleType('pynq')
    pynq.overlay, pynq.buffer = overlay, buffer
    xrfdc = types.ModuleType('xrfdc')
    xrfdc.RFdc = type('RFdc', (), {})
    cffi = types.ModuleType('cffi')
    cffi.FFI = None
    pmbus = types.ModuleType('qick.board_utils.pmbus')
    pmbus.pmbus_set_vout = None
    for name, mod in (('pynq', pynq), ('pynq.overlay', overlay), ('pynq.buffer', buffer),
                      ('xrfdc', xrfdc), ('xrfclk', types.ModuleType('xrfclk')), ('cffi', cffi),
                      ('qick.board_utils.pmbus', pmbus)):
        sys.modules[name] = mod


install_stubs()
import qick  # noqa: E402
print("qick from:", qick.__file__)
assert qick.__file__.startswith(CHECKOUT), "imported the wrong qick"
from qick import rfboard  # noqa: E402


class CardBus:
    """brd_sel_gpio.channel1 plus the SPI buses behind it. Records (bus, selected card, ch_en, bytes)."""
    def __init__(self):
        self.sel = None          # selected card, None when no card is enabled
        self.olat = {}           # card -> MCP23S08 GPIO register as last written
        self.log = []

    def write(self, val, mask):  # brd_sel_gpio.channel1.write
        self.sel = (val & 7) if val & 8 else None

    def spi(self, name):
        bus = self

        class Spi:
            SPI_SSR = 0xff

            def config(self, **kw):
                pass

            def en_level(self, nch=4, chlist=[0], en_l="high"):
                v = sum(1 << c for c in chlist)
                return v if en_l == "high" else ((1 << nch) - 1) & ~v

            def send_receive_m(self, msg, ch_en, cs_t=""):
                bus.log.append((name, bus.sel, ch_en, bytes(msg)))
                if name == 'filter' and ch_en in (2, 4) and bus.sel is not None:
                    if msg[:2] == b'\x40\x09':          # MCP23S08 write to its GPIO register
                        bus.olat[bus.sel] = msg[2]
                    elif msg[:2] == b'\x41\x09':        # read of it (set_bits reads, modifies, writes)
                        return bytes([0, 0, bus.olat.get(bus.sel, 0)])
                return bytes(len(msg))
        return Spi()


bus = CardBus()
soc = types.SimpleNamespace(board_sel=rfboard.BoardSelection(types.SimpleNamespace(channel1=bus)),
                            filter_spi=bus.spi('filter'), attn_spi=bus.spi('attn'))
SLOT = 1    # RF Out card in DAC slot 1
with soc.board_sel.enable_context(SLOT):     # as RFQickSoc216V1Mixin._rfb_config does at detection
    gpio = rfboard.GpioMCP23S08(soc.filter_spi, ch_en=4, dev_addr=0, iodir=0xf0)
    card = rfboard.DacRfCard216(SLOT, soc, gpio)

card.chains[0].enable_rf(10, 10)     # uses RFOUT5V0_EN1
card.chains[1].enable_rf(10, 10)     # uses RFOUT5V0_EN0
print("after enable_rf on two channels: expander output bits = 0b{:08b}".format(bus.olat[SLOT]))
on_before = bus.olat[SLOT] & 0b11

failures = []
n = len(bus.log)
print("card.disable_all() ...")
try:
    card.disable_all()
    print("   returned")
except Exception as e:
    tb = traceback.extract_tb(e.__traceback__)[-1]
    print("   raised %s: %s\n   at %s:%d  %s" % (type(e).__name__, e,
          os.path.relpath(tb.filename, CHECKOUT), tb.lineno, tb.line))
    failures.append("disable_all raised %s %s" % (type(e).__name__, e))

writes = [(sel, m.hex()) for (b, sel, ch, m) in bus.log[n:] if b == 'filter']
print("   expander SPI transfers during disable_all (selected card, bytes):", writes)
print("   expander output bits now = 0b{:08b}".format(bus.olat[SLOT]))
if on_before != 0b11:
    failures.append("test set-up: supplies were not on before disable_all")
if bus.olat[SLOT] & 0b11:
    failures.append("RF Out 5 V supplies still on (bits 0b{:02b})".format(bus.olat[SLOT] & 0b11))
if any(sel != SLOT for sel, _ in writes):
    failures.append("expander written with another card (or none) selected")
if bus.sel is not None:
    failures.append("card left selected")

print()
if failures:
    print("VERDICT: BUG - " + "; ".join(failures))
    sys.exit(1)
print("VERDICT: OK - disable_all switched both RF Out 5 V supplies off, with the card selected")
