"""What does the qick `spi` driver write to the slave-select register at start, and what do the devices see?

Usage:  python demo.py /path/to/qick/checkout

This item is a COMMENT correction, not a bug fix: the code writes SPI_SSR = 0 at start under the comment
"De-assert slave select", but SPISSR is active low (PG153), so 0 drives every select line low. The value is
nevertheless the right idle level for the attenuator buses (select = PE43705 latch enable, idle low, pulsed
high), and the classes on active-low buses write 0xff before their first transfer. The demo records the
register writes made by the real driver classes and prints them, so the behaviour can be compared between
checkouts; it should be identical on upstream and on the fix branch. It also prints the comment above the
write in the checkout. The verdict is OK on both: there is no bug to show.

Runs offline. The real classes from <checkout>/qick_lib/qick/drivers/hardware.py are used unmodified
(spi, AttenuatorPE43705, GpioMCP23S08).
What is stubbed:
  - pynq.overlay.DefaultIP (stores the register map from the IP description) and empty pynq.buffer, xrfdc,
    xrfclk, cffi modules so the qick modules import on a PC;
  - the AXI Quad SPI register map: writes are logged; SPISSR resets to all ones; SPISR.RX_Empty and
    IPISR.DTR_Empty read 1 (transfer finished, nothing received).
"""
import os
import sys
import types

if len(sys.argv) != 2:
    sys.exit(__doc__)
checkout = os.path.abspath(sys.argv[1])
sys.path.insert(0, os.path.join(checkout, 'qick_lib'))

class DefaultIP:
    def __init__(self, description):
        self.register_map = description['_regmap']

overlay = types.ModuleType('pynq.overlay'); overlay.DefaultIP = DefaultIP; overlay.Overlay = object
buffer = types.ModuleType('pynq.buffer'); buffer.allocate = None
pynq = types.ModuleType('pynq'); pynq.overlay, pynq.buffer = overlay, buffer
for name, mod in (('pynq', pynq), ('pynq.overlay', overlay), ('pynq.buffer', buffer)):
    sys.modules[name] = mod
for name in ('xrfdc', 'xrfclk', 'cffi'):
    m = types.ModuleType(name); m.FFI = None; m.RFdc = object
    sys.modules[name] = m

import qick
print("qick from:", qick.__file__)
import qick.drivers.hardware as hw


class FakeRegMap:
    def __init__(self, nss):
        object.__setattr__(self, 'log', [])
        object.__setattr__(self, 'nss', nss)
        object.__setattr__(self, 'ssr', (1 << nss) - 1)     # SPISSR reset value: all ones

    def __setattr__(self, name, v):
        v = int(v)
        if name == 'SRR' and v == 0xA:
            object.__setattr__(self, 'ssr', (1 << self.nss) - 1)
        if name == 'SPI_SSR':
            object.__setattr__(self, 'ssr', v)
        if name in ('SPI_SSR', 'SPI_DTR'):
            self.log.append((name, v))

    def __getattr__(self, name):
        rm = self

        class Fields:
            def __getattr__(self, f):
                return {'Selected_Slave': rm.ssr, 'DTR_Empty': 1, 'RX_Empty': 1}.get(f, 0)

            def __setattr__(self, f, v):
                pass
        return Fields()


def make_spi(nss, bits):
    regs = FakeRegMap(nss)
    desc = {'type': 'xilinx.com:ip:axi_quad_spi:3.2', 'fullpath': 'demo_spi',
            'parameters': {'C_NUM_TRANSFER_BITS': str(bits)}, '_regmap': regs}
    spi = hw.spi(desc)
    spi.config(lsb="lsb")
    return spi, regs


def fmt(log):
    return ' '.join('SSR=%#x' % v if n == 'SPI_SSR' else 'DTR=%#x' % v for n, v in log)

# comment above the write, as it stands in this checkout
src = open(hw.__file__).read().splitlines()
i = next(k for k, l in enumerate(src) if l.strip() == 'self.SPI_SSR = 0')
j = i
while src[j - 1].strip().startswith('#'):
    j -= 1
print("comment in this checkout:")
for l in src[j:i + 1]:
    print("    " + l.strip())

spi, regs = make_spi(1, 16)
print("attenuator bus, spi() constructor:           ", fmt(regs.log))
n = len(regs.log)
hw.AttenuatorPE43705(spi, ch=3, nch=1, le=[0])       # writes 31.75 dB at construction
print("AttenuatorPE43705 write (cs_t='pulse'):      ", fmt(regs.log[n:]))
att = list(regs.log)

spi, regs = make_spi(4, 8)
n = len(regs.log)
hw.GpioMCP23S08(spi, ch_en=4, dev_addr=0, iodir=0xf0)
first = regs.log[n:]
print("expander bus, GpioMCP23S08 set-up (first 6):", fmt(first[:6]))

ok_att = att[0] == ('SPI_SSR', 0) and [v for n, v in att[1:] if n == 'SPI_SSR'] == [1, 0]
ok_exp = first and first[0] == ('SPI_SSR', 0xff)
print("attenuator: idle select low, latch pulse 0->1->0 around the word:", ok_att)
print("expander:   every select set high before the first word:         ", bool(ok_exp))
if ok_att and ok_exp:
    print("VERDICT: OK (no behaviour change; comment only) - select idles at 0 and each device bus is driven correctly")
    sys.exit(0)
print("VERDICT: BUG - slave-select sequence differs from the one described")
sys.exit(1)
