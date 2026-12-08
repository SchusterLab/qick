"""Demo: BiasAD5781.set_volt() raises TypeError, so the ZCU111 RF board classes
(RFQickSoc111V1, RFQickSoc111V2) cannot finish their RF-board set-up.

Usage:  python demo.py /path/to/qick/checkout

Runs offline on a PC. What is stubbed (nothing else):
  - modules pynq, pynq.overlay, pynq.buffer, xrfdc, xrfclk, cffi: empty stand-ins, only so
    that qick.qick / qick.rfboard can be imported off the board; none of them is called;
  - qick.board_utils.pmbus: stand-in, because it loads libi2c.so at import;
  - the SPI controllers: FakeSpi records every transfer and returns zero bytes
    (or, for an AD5781 read-back, the register address the chip would echo).
The QICK code exercised is the real code of the checkout given:
BiasAD5781 (qick/drivers/hardware.py) and RFQickSoc111V1._rfb_config (qick/rfboard.py).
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
from qick.drivers import hardware  # noqa: E402


class FakeSpi:
    """AXI Quad SPI stand-in: records transfers. An AD5781 read returns the address in the top bits."""
    SPI_SSR = 0xff

    def __init__(self, name):
        self.name = name
        self.log = []
        self._rd_addr = None

    def config(self, **kw):
        pass

    def en_level(self, nch=4, chlist=[0], en_l="high"):
        v = sum(1 << c for c in chlist)
        return v if en_l == "high" else ((1 << nch) - 1) & ~v

    def send_receive_m(self, msg, ch_en, cs_t=""):
        self.log.append((ch_en, bytes(msg)))
        if self.name == 'dac_bias' and len(msg) == 3:
            if msg[0] & 0x80:                      # AD5781 read command: remember the address
                self._rd_addr = (msg[0] >> 4) & 0x7
            elif self._rd_addr is not None:        # the following dummy frame clocks it out
                addr, self._rd_addr = self._rd_addr, None
                return bytes([addr << 4, 0, 0])
        return bytes(len(msg))


failures = []

# 1. The bias DAC driver on its own: its constructor sets 0 V through set_volt().
print("\n1. BiasAD5781(spi, ch_en=0)  (the constructor calls set_volt(0))")
spi = FakeSpi('dac_bias')
try:
    dac = hardware.BiasAD5781(spi, ch_en=0)
    print("   constructed; SPI frames sent:", [m.hex() for _, m in spi.log])
    v = dac.set_volt(1.5)
    print("   set_volt(1.5) returned %.6f V; frame sent %s" % (v, spi.log[-1][1].hex()))
    if abs(v - 1.5) > 20 / 2**18:
        failures.append("set_volt(1.5) returned %r" % v)
except Exception as e:
    tb = traceback.extract_tb(e.__traceback__)[-1]
    print("   raised %s: %s\n   at %s:%d  %s" % (type(e).__name__, e,
          os.path.relpath(tb.filename, CHECKOUT), tb.lineno, tb.line))
    failures.append("BiasAD5781 constructor raised %s" % type(e).__name__)

# 2. The ZCU111 RF board set-up that every RFQickSoc111V1/V2 runs in its constructor.
print("\n2. RFQickSoc111V1._rfb_config()  (called by RFQickSocMixin.__init__)")
soc = types.SimpleNamespace(attn_spi=FakeSpi('attn'), psf_spi=FakeSpi('psf'),
                            lo_spi=FakeSpi('lo'), dac_bias_spi=FakeSpi('dac_bias'),
                            gens=[], avg_bufs=[])   # no generators/readouts to link: not the subject here
for meth in ('_rfb_config', '_init_switches', '_init_lo'):
    setattr(soc, meth, types.MethodType(getattr(rfboard.RFQickSoc111V1, meth), soc))
try:
    soc._rfb_config()
    print("   completed: %d bias channels, %d ADC chains, %d DAC chains"
          % (len(soc.biases), len(soc.adc_chains), len(soc.dac_chains)))
except Exception as e:
    tb = traceback.extract_tb(e.__traceback__)[-1]
    print("   raised %s: %s\n   at %s:%d  %s" % (type(e).__name__, e,
          os.path.relpath(tb.filename, CHECKOUT), tb.lineno, tb.line))
    failures.append("RFQickSoc111V1 RF-board set-up raised %s" % type(e).__name__)

print()
if failures:
    print("VERDICT: BUG - " + "; ".join(failures))
    sys.exit(1)
print("VERDICT: OK - BiasAD5781 sets voltages and the ZCU111 RF board set-up completes")
