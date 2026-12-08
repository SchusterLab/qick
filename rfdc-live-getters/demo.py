"""Do RFDC.get_nyquist() and RFDC.get_dac_curr() report the converter's current setting, or a stale cache?

Usage:  python demo.py /path/to/qick/checkout

Runs offline. The real RFDC methods from <checkout>/qick_lib/qick/qick.py are called unmodified
(get_nyquist, set_nyquist, get_dac_curr, set_dac_curr, _round_dac_curr, _get_block).
What is stubbed:
  - empty stand-ins for the board-only modules pynq (Overlay, DefaultIP, allocate), xrfclk, cffi and
    qick.board_utils, so that qick.qick imports on a PC;
  - xrfdc: RFdc is an empty base class, constants EVNT_SRC_IMMEDIATE and MIXER_TYPE_FINE, and
    _lib.XRFdc_GetOutputCurr / _lib.XRFdc_SetDACVOP backed by one integer (the "hardware" current, in uA);
  - the RFDC object is built with object.__new__ (no bitstream); only the attributes the four methods use are
    filled in: one Gen3 DAC block "00" in VOP mode, whose NyquistZone property reads/writes one integer.
The "hardware" is then changed behind the library's back, as another process, a direct xrfdc call or a second
RFDC object on the same board would do, and the getters are asked again. The script also counts the
converter accesses made by repeated set_nyquist()/set_dac_curr() calls with an unchanged value (as at every
program load), to show the fix does not add any.
"""
import os
import sys
import types

if len(sys.argv) != 2:
    sys.exit(__doc__)
sys.path.insert(0, os.path.join(os.path.abspath(sys.argv[1]), 'qick_lib'))

# ---- stubs for the board-only modules ---------------------------------------------------------------------
class DefaultIP:
    def __init__(self, description):
        pass
overlay = types.ModuleType('pynq.overlay'); overlay.Overlay = type('Overlay', (), {}); overlay.DefaultIP = DefaultIP
buffer = types.ModuleType('pynq.buffer'); buffer.allocate = None
pynq = types.ModuleType('pynq'); pynq.overlay, pynq.buffer = overlay, buffer
xrfdc = types.ModuleType('xrfdc')
xrfdc.RFdc = type('RFdc', (), {})
xrfdc.EVNT_SRC_IMMEDIATE = 0
xrfdc.MIXER_TYPE_FINE = 2
xrfdc._ffi = types.SimpleNamespace(new=lambda ctype: [0])
xrfdc._lib = types.SimpleNamespace()
xrfclk = types.ModuleType('xrfclk')
cffi = types.ModuleType('cffi'); cffi.FFI = None
bu = types.ModuleType('qick.board_utils'); bu.read_dac_avtt = bu.set_dac_avtt = None
for name, mod in (('pynq', pynq), ('pynq.overlay', overlay), ('pynq.buffer', buffer), ('xrfdc', xrfdc),
                  ('xrfclk', xrfclk), ('cffi', cffi), ('qick.board_utils', bu)):
    sys.modules[name] = mod

import qick
print("qick from:", qick.__file__)
import qick.qick as qq


class Hardware:
    nqz = 1
    curr_ua = 20000
    reads = 0
    writes = 0


class DacBlock:
    @property
    def NyquistZone(self):
        Hardware.reads += 1
        return Hardware.nqz

    @NyquistZone.setter
    def NyquistZone(self, v):
        Hardware.writes += 1
        Hardware.nqz = v


def get_curr(inst, tile, block, ptr):
    Hardware.reads += 1
    ptr[0] = Hardware.curr_ua


def set_vop(inst, tile, block, ua):
    Hardware.writes += 1
    Hardware.curr_ua = ua


xrfdc._lib.XRFdc_GetOutputCurr = get_curr
xrfdc._lib.XRFdc_SetDACVOP = set_vop

rf = object.__new__(qq.RFDC)
rf.REGISTERS = {}
rf._cfg = {'dacs': {'00': {'index': [0, 0]}}, 'adcs': {}, 'ip_type': qq.RFDC.XRFDC_GEN3, 'dac_power': 'VOP'}
rf.logger = types.SimpleNamespace(info=lambda *a: None, debug=lambda *a: None)
rf.settings_cache = {'dac': {'00': {}}, 'adc': {}}
rf.dac_tiles = [types.SimpleNamespace(blocks=[DacBlock()])]
rf.adc_tiles = []
rf._instance = None

stale = []

# Nyquist zone
print("get_nyquist('00')           ->", rf.get_nyquist('00'), "  (hardware: %d)" % Hardware.nqz)
Hardware.nqz = 2
print("hardware changed to nqz=2 behind the library")
got = rf.get_nyquist('00')
print("get_nyquist('00')           ->", got, "  (hardware: %d)" % Hardware.nqz)
if got != Hardware.nqz:
    stale.append('get_nyquist')

# DAC output current
print("get_dac_curr('00')          -> %.5f mA  (hardware: %d uA)" % (rf.get_dac_curr('00'), Hardware.curr_ua))
Hardware.curr_ua = 25000
print("hardware changed to 25000 uA behind the library")
got = rf.get_dac_curr('00')
expect = rf._round_dac_curr(Hardware.curr_ua) / 1000.0
print("get_dac_curr('00')          -> %.5f mA  (hardware: %.5f mA)" % (got, expect))
if got != expect:
    stale.append('get_dac_curr')

# the setters' skip-if-unchanged path: no extra converter accesses
rf.settings_cache = {'dac': {'00': {}}, 'adc': {}}
Hardware.reads = Hardware.writes = 0
for _ in range(5):
    rf.set_nyquist('00', 1)
    rf.set_dac_curr('00', 24.98125)
print("5 x set_nyquist + set_dac_curr with unchanged values, starting from an empty cache:"
      " %d converter reads, %d writes" % (Hardware.reads, Hardware.writes))

if stale:
    print("VERDICT: BUG - %s returned the cached value, not the converter's current setting" % ' and '.join(stale))
    sys.exit(1)
print("VERDICT: OK - get_nyquist and get_dac_curr return the converter's current setting")
