"""RF-board filter: a lowpass/highpass/bypass request through a chain's set_filter() raises TypeError.

Usage: python demo.py /path/to/qick/checkout

Runs offline. Real upstream code: qick.rfboard.FilterChain.set_filter() (on an AdcRfChain216, as
reached through soc.avg_bufs[ch].rfb_ch or soc.gens[ch].rfb_ch), BoardSelection, and
qick.drivers.hardware.FilterADMV8818.set_filter(). Stubbed: pynq, xrfclk, xrfdc, cffi,
qick.board_utils (empty modules); the AXI GPIO and SPI are recorders, and the chain object is
created without running its constructor (only .soc, .card_num and .filter are set).

FilterChain.set_filter(fc=0, bw=None, ftype="lowpass") passes bw=None on to
FilterADMV8818.set_filter(), which multiplies it by 1000 before looking at ftype
(FILTER_IN_MHZ = False). The public rfb_set_*_filter() methods default bw=1.0 and are not
affected.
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
from qick.drivers.hardware import FilterADMV8818

print("qick library:", os.path.dirname(qick.__file__), "version", qick.__version__)


class Chan:
    def write(self, val, mask):
        pass

class GpioIP:
    channel1 = Chan()

class Spi:
    SPI_SSR = 0xff

class Soc:
    board_sel = rfb.BoardSelection(GpioIP())


chain = object.__new__(rfb.AdcRfChain216)
chain.soc = Soc()
chain.card_num = 4
chain.filter = FilterADMV8818(Spi(), ch=0)
writes = []
chain.filter.write_reg = lambda reg, value: writes.append((reg, value))

ok = True
for kw in [dict(fc=6.0, ftype='lowpass'), dict(fc=4.0, ftype='highpass'), dict(ftype='bypass')]:
    writes.clear()
    try:
        chain.set_filter(**kw)
        print("chain.set_filter(%s): WR0_SW=0x%02X" % (kw, dict(writes)['WR0_SW']))
    except TypeError as e:
        print("chain.set_filter(%s): TypeError: %s" % (kw, e))
        ok = False
print("VERDICT:", "OK" if ok else "BUG - set_filter() with its default bw=None raises TypeError")
