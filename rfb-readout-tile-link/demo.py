"""Demo: RFQickSoc216V1 (ZCU216 QICK box) links a readout on ADC tile 0 to another readout's
daughter card, and fails to start when a readout is on ADC tile 3.

Usage:  python demo.py /path/to/qick/checkout

Runs offline on a PC. What is stubbed (nothing else):
  - modules pynq, pynq.overlay, pynq.buffer, xrfdc, xrfclk, cffi: empty stand-ins, only so that
    qick.rfboard can be imported off the board; none of them is called;
  - qick.board_utils.pmbus: stand-in, because it loads libi2c.so at import;
  - the SoC object: a dict with the attributes RFQickSoc216V1Mixin._rfb_config() reads (the four
    SPI/GPIO controllers, the readout list with each readout's 'adc' tile/block, an RFDC stand-in
    whose restart_adc_tile does nothing, clear_interrupts doing nothing);
  - the RF board's daughter-card bus: CardBus models brd_sel_gpio and the SPI controllers behind
    it, answers the card-ID read of each slot (RF Out cards in DAC slots 0-3, RF In cards in ADC
    slots 4-7) and records every SPI transfer with the card selected at that moment.
The QICK code exercised is the real code of the checkout: RFQickSoc216V1Mixin._rfb_config,
rfb_set_ro_rf, and the card/chain/driver classes in qick/rfboard.py and qick/drivers/hardware.py.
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
    """brd_sel_gpio.channel1 and the SPI buses behind it; each slot's MCP23S08 reads back a card ID."""
    def __init__(self, ids):
        self.sel = None
        self.ids = ids
        self.olat = {}
        self.log = []

    def write(self, val, mask):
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
                    if msg[:2] == b'\x40\x09':
                        bus.olat[bus.sel] = msg[2]
                    elif msg[:2] == b'\x41\x09':
                        return bytes([0, 0, (bus.ids.get(bus.sel, 15) << 4) | (bus.olat.get(bus.sel, 0) & 0xf)])
                return bytes(len(msg))
        return Spi()


class Soc(dict):
    pass


def make_soc(readout_adcs):
    bus = CardBus(ids={**{s: 3 for s in range(4)}, **{s: 2 for s in range(4, 8)}})
    soc = Soc()
    soc['rf'] = {'tiles': {'adc': {}}}
    soc['extra_description'] = []
    soc.brd_sel_gpio = types.SimpleNamespace(channel1=bus)
    soc.filter_spi, soc.attn_spi, soc.bias_spi = bus.spi('filter'), bus.spi('attn'), bus.spi('bias')
    soc.bias_gpio = types.SimpleNamespace(channel1=types.SimpleNamespace(write=lambda v, m: None))
    soc.biases, soc.dac_chains, soc.adc_chains, soc.gens = [], [], [], []
    soc.avg_bufs = []
    for adc in readout_adcs:
        ro = types.SimpleNamespace(readout={'adc': adc})
        soc.avg_bufs.append(ro)
    soc.rf = types.SimpleNamespace(restart_adc_tile=lambda t: None)
    soc.clear_interrupts = lambda **kw: None
    for n in ('_rfb_config', 'rfb_enable_bias', 'rfb_set_ro_rf'):
        setattr(soc, n, types.MethodType(getattr(rfboard.RFQickSoc216V1Mixin, n), soc))
    return soc, bus


def where(e):
    tb = traceback.extract_tb(e.__traceback__)[-1]
    return "%s: %s at %s:%d" % (type(e).__name__, e, os.path.relpath(tb.filename, CHECKOUT), tb.lineno)


failures = []

print("\n1. Readouts on ADC tiles 0, 2 (blocks 0) - start-up and rfb_set_ro_rf(0, 10)")
soc, bus = make_soc(['00', '20'])
soc._rfb_config()
for i, ro in enumerate(soc.avg_bufs):
    ch = ro.rfb_ch
    print("   readout %d (adc %s) -> %s" % (i, ro.readout['adc'],
          'no card' if ch is None else 'ADC card slot %d, chain %d' % (ch.card_num, ch.card_ch)))
n = len(bus.log)
try:
    soc.rfb_set_ro_rf(0, 10)
    sel = sorted({s for (b, s, c, m) in bus.log[n:]})
    print("   rfb_set_ro_rf(0, 10) returned; it talked to card slot(s) %s" % sel)
    if soc.avg_bufs[0].rfb_ch is soc.avg_bufs[1].rfb_ch:
        failures.append("readout on tile 0 drives the same card port as the readout on tile 2")
    else:
        failures.append("rfb_set_ro_rf on a tile-0 readout configured card slot(s) %s" % sel)
except RuntimeError as e:
    print("   rfb_set_ro_rf(0, 10) raised RuntimeError: %s" % e)

print("\n2. Readouts on ADC tiles 1, 2, 3 - start-up")
soc, bus = make_soc(['10', '20', '30'])
try:
    soc._rfb_config()
    for i, ro in enumerate(soc.avg_bufs):
        ch = ro.rfb_ch
        print("   readout %d (adc %s) -> %s" % (i, ro.readout['adc'],
              'no card' if ch is None else 'ADC card slot %d, chain %d' % (ch.card_num, ch.card_ch)))
except Exception as e:
    print("   _rfb_config raised " + where(e))
    failures.append("start-up raised %s for a readout on tile 3" % type(e).__name__)

print()
if failures:
    print("VERDICT: BUG - " + "; ".join(failures))
    sys.exit(1)
print("VERDICT: OK - readouts on tiles 0 and 3 are linked to no card; tiles 1 and 2 are linked as before")
