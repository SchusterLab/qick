"""Demo: in the vendored ipq_pynq_utils, ZCU208Board.configure() switches the CLK104's ADC PLL
reference output where the DAC one is meant, so RF_PLL_DAC_REF is never enabled and
RF_PLL_ADC_REF follows the DAC request.

Usage:  python demo.py /path/to/qick/checkout

Runs offline on a PC. What is stubbed (nothing else):
  - module cffi: empty stand-in, only so that ipq_pynq_utils.spidev can be imported (no SPI is used);
    (xrfdc is simply absent: ipq_pynq_utils prints "Failed to import xrfdc ... can be ignored" and
    does not need it on this path);
  - ZCU208Board._write_registers: replaced by a recorder (no SPI device is opened);
  - ZCU208Board.__init__ is skipped (object.__new__; it opens /dev/spidev*), and the three SPI
    handles are plain strings;
  - the overlay: an object with only ip_dict['usp_rf_data_converter_0']['parameters'], the RF data
    converter parameters from which configure() derives which PLLs are needed.
The code exercised is the real code of the checkout: ZCU208Board.configure, RFDCConfig and the
CLK104 / LMK04828 register models in qick/ipq_pynq_utils/ipq_pynq_utils/.
configure() is called with download=False, so it computes the LMK/LMX register settings and writes
the LMK04828 registers (to the recorder) but programs nothing.
Prints BUG (exit 1) or OK (exit 0).
"""
import contextlib
import io
import os
import sys
import types

CHECKOUT = os.path.abspath(sys.argv[1])
sys.path.insert(0, os.path.join(CHECKOUT, 'qick_lib'))

cffi = types.ModuleType('cffi')
cffi.FFI = None
sys.modules['cffi'] = cffi

import qick  # noqa: E402
print("qick from:", qick.__file__)
assert qick.__file__.startswith(CHECKOUT), "imported the wrong qick"
from qick.ipq_pynq_utils.ipq_pynq_utils import boards  # noqa: E402


def rfdc_params(enabled):
    """RF data converter IP parameters: tiles in `enabled` on, PLL from a 245.76 MHz reference."""
    p = {}
    for typ in ('ADC', 'DAC'):
        for i in range(4):
            b = '%s%d_' % (typ, i)
            p[b + 'Enable'] = '1' if (typ, i) in enabled else '0'
            p[b + 'Refclk_Freq'] = '245.76'
            p[b + 'Clock_Source'] = str(i if typ == 'ADC' else 4 + i)
            p[b + 'PLL_Enable'] = 'true'
            p[b + 'Fabric_Freq'] = '307.2'
            p[b + 'Multi_Tile_Sync'] = 'false'
            p[b + 'Clock_Dist'] = '0'
    return p


written = []
boards.ZCU208Board._write_registers = lambda spi, regs: written.append((spi, len(regs)))
LMX = "LMX2594_REF-245M76__OUT-9830M40_10172019_I.txt"

cases = [
    ("DAC tile 2 only (needs the DAC PLL reference)", {('DAC', 2)}, False, True),
    ("ADC tile 1 only (needs the ADC PLL reference)", {('ADC', 1)}, True, False),
    ("ADC tile 1 and DAC tile 2 (needs both)", {('ADC', 1), ('DAC', 2)}, True, True),
]
failures = []
print("\n%-48s %-22s %-22s" % ("design", "RF_PLL_ADC_REF.enable", "RF_PLL_DAC_REF.enable"))
for name, enabled, want_adc, want_dac in cases:
    board = object.__new__(boards.ZCU208Board)
    board.lmk_srcfile = None
    board.spi_lmk, board.spi_dac, board.spi_adc = 'lmk', 'dac', 'adc'
    ol = types.SimpleNamespace(ip_dict={'usp_rf_data_converter_0': {'parameters': rfdc_params(enabled)}})
    with contextlib.redirect_stdout(io.StringIO()):      # configure() prints tables
        board.configure(ol, lmxdac=LMX, lmxadc=LMX, download=False)
    adc, dac = board.clk104.RF_PLL_ADC_REF.enable, board.clk104.RF_PLL_DAC_REF.enable
    ok = (adc == want_adc and dac == want_dac)
    print("%-48s %-22s %-22s %s" % (name, "%s (want %s)" % (adc, want_adc), "%s (want %s)" % (dac, want_dac),
                                    "" if ok else "<-- wrong"))
    if not ok:
        failures.append(name.split(' (')[0])

print()
if failures:
    print("VERDICT: BUG - PLL reference outputs wrong for: " + "; ".join(failures))
    sys.exit(1)
print("VERDICT: OK - each PLL reference output is enabled exactly when its PLL is used")
