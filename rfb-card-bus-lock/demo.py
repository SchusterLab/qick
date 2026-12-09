"""Demo: on the ZCU216 RF board, a daughter-card access is "select the card, then talk SPI to it"
(BoardSelection.enable_context). Nothing serialises that between threads, so a second thread can
select another card (or deselect) while the first is in the middle of its transfers.

Usage:  python demo.py /path/to/qick/checkout

Runs offline on a PC. What is stubbed (nothing else):
  - modules pynq, pynq.overlay, pynq.buffer, xrfdc, xrfclk, cffi: empty stand-ins, only so that
    qick.rfboard can be imported off the board; none of them is called;
  - qick.board_utils.pmbus: stand-in, because it loads libi2c.so at import;
  - the RF board's daughter-card bus: CardBus models brd_sel_gpio (which card is selected) and the
    SPI controllers behind it, records every SPI transfer with the card selected at that moment, and
    answers MCP23S08 GPIO reads from a per-card latch.
  - timing: to make the interleaving deterministic instead of depending on the scheduler, thread A
    pauses inside its first SPI transfer (up to 0.3 s) to give thread B the chance to run. Real
    threads (e.g. the Pyro4 server's worker threads, which serve concurrent clients) interleave
    the same way, only less predictably.
The code exercised is the real code of the checkout: BoardSelection, GpioMCP23S08, SwitchControl,
DacRfCard216/DacRfChain216, AdcRfCard216/AdcRfChain216 and their attenuator/filter drivers
(qick/rfboard.py, qick/drivers/hardware.py).
Thread A: enable_rf on an RF Out card in DAC slot 0. Thread B: enable_rf on an RF In card in ADC
slot 5. Each should talk only to its own card.
Prints BUG (exit 1) or OK (exit 0).
"""
import os
import sys
import threading
import types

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
    def __init__(self):
        self.sel = None
        self.olat = {}
        self.log = []                  # (thread, bus, selected card, ch_en, bytes)
        self.hook = None

    def write(self, val, mask):        # brd_sel_gpio.channel1.write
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
                if bus.hook:
                    bus.hook()
                sel = bus.sel
                bus.log.append((threading.current_thread().name, name, sel, ch_en, bytes(msg)))
                if name == 'filter' and ch_en in (2, 4) and sel is not None:
                    if msg[:2] == b'\x40\x09':
                        bus.olat[sel] = msg[2]
                    elif msg[:2] == b'\x41\x09':
                        return bytes([0, 0, bus.olat.get(sel, 0)])
                return bytes(len(msg))
        return Spi()


bus = CardBus()
soc = types.SimpleNamespace(board_sel=rfboard.BoardSelection(types.SimpleNamespace(channel1=bus)),
                            filter_spi=bus.spi('filter'), attn_spi=bus.spi('attn'))


def make_card(cls, slot, ch_en):
    with soc.board_sel.enable_context(slot):
        gpio = rfboard.GpioMCP23S08(soc.filter_spi, ch_en=ch_en, dev_addr=0, iodir=0xf0)
        return cls(slot % 4, soc, gpio)


out_card = make_card(rfboard.DacRfCard216, 0, 4)     # DAC slot 0
in_card = make_card(rfboard.AdcRfCard216, 5, 2)      # ADC slot 5
bus.log.clear()

a_in, b_done = threading.Event(), threading.Event()


def hook():
    if threading.current_thread().name == 'A' and not a_in.is_set():
        a_in.set()
        b_done.wait(0.3)               # give thread B its chance while A is mid-access


bus.hook = hook


def run_a():
    out_card.chains[0].enable_rf(5, 5)


def run_b():
    a_in.wait(1)
    in_card.chains[1].enable_rf(7)
    b_done.set()


ta, tb = threading.Thread(target=run_a, name='A'), threading.Thread(target=run_b, name='B')
ta.start(); tb.start(); ta.join(5); tb.join(5)

failures = []
want = {'A': 0, 'B': 5}
print("\nSPI transfers in order (thread, bus, card selected at that moment, bytes):")
for th, b, sel, ch, m in bus.log:
    bad = sel != want[th]
    print("   %s  %-6s card %-4s %s %s" % (th, b, sel, m.hex(), '<-- not this thread\'s card' if bad else ''))
wrong = [(th, b, sel) for th, b, sel, ch, m in bus.log if sel != want[th]]
if wrong:
    failures.append("%d of %d transfers went out with another card (or none) selected"
                    % (len(wrong), len(bus.log)))
if bus.sel is not None:
    failures.append("a card was left selected")

print()
if failures:
    print("VERDICT: BUG - " + "; ".join(failures))
    sys.exit(1)
print("VERDICT: OK - every transfer of each thread went to its own card")
