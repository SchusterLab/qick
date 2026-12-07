"""Lab: board state, read side (slab/notes/board-state.md).

What the library can say about the configuration registers of the board's peripherals: a registry of
devices, single-register reads that always say where a value came from, a dump of everything, and a diff
of two dumps. QickSoc exposes it as board_devices(), reg_get(), state_dump(), state_diff(), init_writes()
and clock_chip_read_ids(); every one takes and returns plain data, so it works through the Pyro proxy.

Nothing in this module writes a device register. The reads select a daughter card on the card-select
GPIO, as every existing card access does, and leave it deselected.

Classes used throughout (plain strings, so dumps pickle and serialise to JSON):

readback (what a read of the register can return)
    'live'     the device's current value, read from the device
    'hw_copy'  a register (FPGA or chip) that holds the last value written, not the state downstream
    'shadow'   a software shadow: what this process last wrote; the device itself cannot be read
    'none'     not read (no read-back, or reading it would change something)
effect (what a write to the register would do; this module never writes)
    'harmless', 'outputs' (levels, power enables, filters, gates, converter output settings),
    'clocks' (clock chips, tile PLLs, data rates), 'resets_state' (soft resets, calibration)
provenance (where a returned value came from)
    'hardware' read now from the device or the FPGA register
    'shadow'   from the software shadow (see 'last_write')
    'cache'    from a library cache; 'live' holds a fresh read and 'agrees' whether the two match
    'unknown'  no value; 'reason' says why
"""
import glob
import hashlib
import logging
import os
import threading
import time
from collections import OrderedDict
from contextlib import contextmanager, ExitStack

logger = logging.getLogger(__name__)

SCHEMA = 1

READBACK = ('live', 'hw_copy', 'shadow', 'none')
EFFECT = ('harmless', 'outputs', 'clocks', 'resets_state')
PROVENANCE = ('hardware', 'shadow', 'cache', 'unknown')


# ---------------------------------------------------------------------------------------------------
# locks

class BusLock:
    """A re-entrant lock for one physical bus, which also knows whether the calling thread holds it."""

    def __init__(self, name):
        self.name = name
        self._lock = threading.RLock()
        self._owner = None
        self._depth = 0
        self.acquisitions = 0

    def __enter__(self):
        self._lock.acquire()
        self._owner = threading.get_ident()
        self._depth += 1
        self.acquisitions += 1
        return self

    def __exit__(self, *exc):
        self._depth -= 1
        if self._depth == 0:
            self._owner = None
        self._lock.release()
        return False

    def held(self):
        return self._owner == threading.get_ident()


class BusLocks:
    """One lock per physical bus. hold() takes several in a fixed order, so two callers cannot deadlock.

    rfdc        the RF data converter's driver (xrfdc calls)
    clock_spi   the clock chips' SPI (Linux spidev behind the clock board's bridge)
    card_bus    the RF board's daughter-card SPI together with the card-select GPIO
    attn_bus    the RF board's step-attenuator SPI (its latch is gated by the card select)
    bias_bus    the RF board's bias-DAC SPI
    """
    ORDER = ('rfdc', 'clock_spi', 'card_bus', 'attn_bus', 'bias_bus')

    def __init__(self):
        self.locks = OrderedDict((n, BusLock(n)) for n in self.ORDER)

    def __getitem__(self, name):
        return self.locks[name]

    @contextmanager
    def hold(self, *names):
        for n in names:
            if n not in self.locks:
                raise KeyError("no bus lock %r (buses: %s)" % (n, list(self.locks)))
        with ExitStack() as stack:
            for n in self.ORDER:
                if n in names:
                    stack.enter_context(self.locks[n])
            yield


# ---------------------------------------------------------------------------------------------------
# items

def _spec(addr=None, access='rw', readback='live', effect='harmless', note=None):
    d = {'addr': addr, 'access': access, 'readback': readback, 'effect': effect}
    if note:
        d['note'] = note
    return d


def _item(spec, value, provenance, **extra):
    d = {'value': value, 'provenance': provenance, 'readback': spec['readback'], 'effect': spec['effect']}
    d.update(extra)
    return d


def _unknown(spec, reason, **extra):
    return _item(spec, None, 'unknown', reason=reason, **extra)


def _plain(v, depth=0):
    """Plain Python data (dict, list, int, float, str, bool, None) from what xrfdc and numpy return."""
    if depth > 8:
        return repr(v)
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, (bytes, bytearray)):
        return bytes(v).hex()
    if hasattr(v, 'keys'):
        try:
            return {str(k): _plain(v[k], depth + 1) for k in v.keys()}
        except Exception:
            pass
    if hasattr(v, 'item') and not hasattr(v, '__len__'):
        try:
            return _plain(v.item(), depth + 1)
        except Exception:
            pass
    if isinstance(v, (list, tuple)):
        return [_plain(x, depth + 1) for x in v]
    try:
        return [_plain(x, depth + 1) for x in list(v)]
    except Exception:
        pass
    try:
        return int(v)
    except Exception:
        return repr(v)


def _words_sha(words):
    return hashlib.sha256("\n".join("0x%06X" % (int(w),) for w in words).encode()).hexdigest()


# ---------------------------------------------------------------------------------------------------
# devices

class _Device:
    """One device: name, part, generic bus path, register specs, and how to read them."""
    kind = ''
    part = ''

    def __init__(self, state, name, bus, present=True, absent_reason=None):
        self.state = state
        self.name = name
        self.bus = bus
        self.present = present
        self.absent_reason = absent_reason

    def regs(self):
        return OrderedDict()

    def describe(self):
        d = {'kind': self.kind, 'part': self.part, 'bus': dict(self.bus), 'present': self.present,
             'registers': {k: dict(v) for k, v in self.regs().items()}}
        if not self.present:
            d['reason'] = self.absent_reason
        return d

    def find(self, name_or_address):
        regs = self.regs()
        if isinstance(name_or_address, str):
            if name_or_address in regs:
                return name_or_address
            try:
                name_or_address = int(name_or_address, 0)
            except ValueError:
                raise KeyError("%s has no register %r (registers: %s)" % (self.name, name_or_address, list(regs)))
        for k, s in regs.items():
            if s['addr'] == name_or_address and s['access'] != 'derived':
                return k
        raise KeyError("%s has no register at address %r" % (self.name, name_or_address))

    def read(self, reg):
        return self.read_many([reg])[reg]

    def read_all(self):
        return self.read_many(list(self.regs()))

    def read_many(self, regs):
        specs = self.regs()
        if not self.present:
            return {r: _unknown(specs[r], self.absent_reason) for r in regs}
        out = OrderedDict()
        for r in regs:
            try:
                out[r] = self._read(r, specs[r], out)
            except Exception as e:
                out[r] = _unknown(specs[r], 'read failed: %s: %s' % (type(e).__name__, e))
        return out

    def _read(self, reg, spec, done):
        raise NotImplementedError


# --- RF data converter -----------------------------------------------------------------------------

# xrfdc block properties, as PYNQ's binding names them. A name the installed binding lacks is reported as
# unknown ('no getter'), not left out.
_DAC_BLOCK = [
    ('MixerSettings', 'rw', 'outputs', None),
    ('QMCSettings', 'rw', 'outputs', None),
    ('CoarseDelaySettings', 'rw', 'outputs', None),
    ('NyquistZone', 'rw', 'outputs', None),
    ('DecoderMode', 'rw', 'outputs', None),
    ('OutputCurr', 'rw', 'outputs', 'uA; writable only on VOP images'),
    ('InvSincFIR', 'rw', 'outputs', None),
    ('IMRPassMode', 'rw', 'outputs', None),
    ('InterpolationFactor', 'rw', 'clocks', None),
    ('DataPathMode', 'rw', 'clocks', None),
    ('FabWrVldWords', 'rw', 'clocks', None),
    ('EnabledInterrupts', 'rw', 'harmless', None),
    ('BlockStatus', 'ro', 'harmless', None),
]
_ADC_BLOCK = [
    ('MixerSettings', 'rw', 'outputs', None),
    ('QMCSettings', 'rw', 'outputs', None),
    ('CoarseDelaySettings', 'rw', 'outputs', None),
    ('NyquistZone', 'rw', 'outputs', None),
    ('DSA', 'rw', 'outputs', 'built-in step attenuator (Gen 3)'),
    ('Dither', 'rw', 'outputs', None),
    ('CalibrationMode', 'rw', 'resets_state', None),
    ('CalFreeze', 'rw', 'resets_state', None),
    ('ThresholdSettings', 'rw', 'harmless', None),
    ('DecimationFactor', 'rw', 'clocks', None),
    ('FabRdVldWords', 'rw', 'clocks', None),
    ('EnabledInterrupts', 'rw', 'harmless', None),
    ('BlockStatus', 'ro', 'harmless', None),
]
_TILE = [
    ('PLLConfig', 'rw', 'clocks', None),
    ('PLLLockStatus', 'ro', 'harmless', '2 = locked'),
    ('ClockSource', 'ro', 'harmless', None),
    ('FabClkOutDiv', 'rw', 'clocks', None),
]
# library caches of converter settings: cache key -> (block property, field or None)
_CACHED = OrderedDict([
    ('nqz', ('NyquistZone', None)),
    ('mixer_freq', ('MixerSettings', 'Freq')),
    ('mixer_scale', ('MixerSettings', 'FineMixerScale')),
    ('output_curr', ('OutputCurr', None)),
    ('decoder_mode', ('DecoderMode', None)),
])
MIXER_FREQ_TOL = 1e-6     # MHz; the cache holds the requested frequency, the converter the NCO's


class _RfdcBlock(_Device):
    part = 'RF data converter block (xrfdc)'

    def __init__(self, state, rf, tiletype, blockname):
        self.rf, self.tiletype, self.blockname = rf, tiletype, blockname
        self.kind = 'rfdc_' + tiletype
        iTile, iBlock = rf[tiletype + 's'][blockname]['index']
        super().__init__(state, 'rfdc.%s.%s' % (tiletype, blockname),
                         {'bus': 'RFDC AXI-Lite through the xrfdc driver', 'tile': iTile, 'block': iBlock})

    def regs(self):
        regs = OrderedDict()
        for name, access, effect, note in (_DAC_BLOCK if self.tiletype == 'dac' else _ADC_BLOCK):
            regs[name] = _spec(None, access, 'live', effect, note)
        if self.tiletype == 'adc':
            regs['CalCoefficients'] = _spec(None, 'rw', 'none', 'resets_state',
                                            "not read here: whether the driver's coefficient getter writes a "
                                            "coefficient-select register is unverified; get_adc_cal() reads them")
        for key, (prop, field) in _CACHED.items():
            if key == 'output_curr' and self.tiletype != 'dac':
                continue
            if key == 'decoder_mode' and self.tiletype != 'dac':
                continue
            regs['cached:' + key] = _spec(None, 'derived', 'live', 'harmless',
                                          "the library's cache (RFDC.settings_cache), checked against %s%s"
                                          % (prop, '[%r]' % field if field else ''))
        return regs

    def _blk(self):
        return self.rf._get_block(self.tiletype, self.blockname)

    def _live(self, prop):
        with self.state.locks.hold('rfdc'):
            return getattr(self._blk(), prop)

    def _read(self, reg, spec, done):
        if reg == 'CalCoefficients':
            return _unknown(spec, spec['note'])
        if reg.startswith('cached:'):
            return self._cached(reg[len('cached:'):], spec, done)
        try:
            v = self._live(reg)
        except AttributeError as e:
            return _unknown(spec, 'the installed xrfdc binding has no getter for %s (%s)' % (reg, e))
        return _item(spec, _plain(v), 'hardware')

    def _cached(self, key, spec, done):
        cache = self.rf.settings_cache[self.tiletype][self.blockname]
        if key not in cache:
            return _unknown(spec, 'nothing cached yet (the library has not read or set it)')
        cached = _plain(cache[key])
        prop, field = _CACHED[key]
        prev = done.get(prop)
        try:
            if prev is not None and prev['provenance'] == 'hardware':
                live = prev['value']
            else:
                live = _plain(self._live(prop))
            if field is not None:
                live = live[field]
            live = self._convert(key, live)
        except Exception as e:
            return _item(spec, cached, 'cache', live=None, agrees=None,
                         reason='live read failed: %s: %s' % (type(e).__name__, e))
        if key == 'mixer_freq':
            agrees = abs(float(live) - float(cached)) <= MIXER_FREQ_TOL
        else:
            agrees = live == cached
        out = _item(spec, cached, 'cache', live=live, agrees=agrees)
        if not agrees:
            out['stale'] = True
            out['note'] = 'the cache disagrees with the converter; the library would use the cached value'
        return out

    def _convert(self, key, live):
        if key == 'output_curr':
            # the cache holds mA, rounded as RFDC.get_dac_curr() does
            if self.rf['ip_type'] == self.rf.XRFDC_GEN3:
                return self.rf._round_dac_curr(live) / 1000.0
            return float(live)
        if key == 'decoder_mode':
            return {v: k for k, v in self.rf.DAC_DECODER_MODES.items()}.get(live, live)
        return live


class _RfdcTile(_Device):
    part = 'RF data converter tile (xrfdc)'

    def __init__(self, state, rf, tiletype, iTile):
        self.rf, self.tiletype, self.iTile = rf, tiletype, iTile
        self.kind = 'rfdc_%stile' % tiletype
        super().__init__(state, 'rfdc.%stile.%d' % (tiletype, iTile),
                         {'bus': 'RFDC AXI-Lite through the xrfdc driver', 'tile': iTile})

    def regs(self):
        regs = OrderedDict((n, _spec(None, a, 'live', e, note)) for n, a, e, note in _TILE)
        regs['TileState'] = _spec(None, 'ro', 'live', 'harmless', 'from IPStatus')
        regs['cached:fs'] = _spec(None, 'derived', 'live', 'harmless',
                                  "the sample rate in the config (soccfg), read once at construction, "
                                  "checked against PLLConfig")
        return regs

    def _read(self, reg, spec, done):
        if reg == 'TileState':
            with self.state.locks.hold('rfdc'):
                st = self.rf.IPStatus
            return _item(spec, _plain(st[self.tiletype.upper() + 'TileStatus'][self.iTile]['TileState']), 'hardware')
        if reg == 'cached:fs':
            tilecfg = self.rf['tiles'][self.tiletype][self.iTile]
            if 'fs' not in tilecfg:
                return _unknown(spec, 'no sample rate in the config')
            cached = tilecfg['fs']
            prev = done.get('PLLConfig')
            try:
                pll = prev['value'] if prev is not None and prev['provenance'] == 'hardware' else _plain(self._live('PLLConfig'))
                live = tilecfg['f_ref'] * pll['FeedbackDivider'] / (pll['RefClkDivider'] * pll['OutputDivider'])
            except Exception as e:
                return _item(spec, cached, 'cache', live=None, agrees=None,
                             reason='live read failed: %s: %s' % (type(e).__name__, e))
            agrees = abs(live - cached) <= 1e-6
            out = _item(spec, cached, 'cache', live=live, agrees=agrees)
            if not agrees:
                out['stale'] = True
            return out
        try:
            v = self._live(reg)
        except AttributeError as e:
            return _unknown(spec, 'the installed xrfdc binding has no getter for %s (%s)' % (reg, e))
        return _item(spec, _plain(v), 'hardware')

    def _live(self, prop):
        with self.state.locks.hold('rfdc'):
            return getattr(self.rf._get_tile(self.tiletype, self.iTile), prop)


# --- FPGA GPIO blocks ------------------------------------------------------------------------------

class _AxiGpio(_Device):
    """An AXI GPIO block: channel data registers at 0x0 and 0x8, read with single MMIO reads."""
    kind = 'axi_gpio'
    part = 'AXI GPIO'

    def __init__(self, state, name, fullpath, channels, lock=None):
        # channels: list of (register name, offset, readback, effect, access, note)
        self.fullpath, self.channels, self.lock = fullpath, channels, lock
        super().__init__(state, name, {'bus': 'FPGA AXI-Lite', 'block': fullpath})

    def regs(self):
        return OrderedDict((n, _spec(off, acc, rb, eff, note)) for n, off, rb, eff, acc, note in self.channels)

    def _read(self, reg, spec, done):
        ip = self.state.soc._get_block(self.fullpath)
        if self.lock:
            with self.state.locks.hold(self.lock):
                v = ip.read(spec['addr'])
        else:
            v = ip.read(spec['addr'])
        return _item(spec, int(v), 'hardware')


# AXI GPIO data registers of an all-outputs channel: read back as the output register (hw_copy;
# PG144 behaviour, not checked on a board).
_GPIO_BLOCKS = [
    ('fpga.rfb_gate', 'rfb_gate_gpio', None,
     [('ch1_data', 0x0, 'hw_copy', 'outputs', 'rw', 'bit 0 software enable, bit 1 presence bypass'),
      ('ch2_data', 0x8, 'live', 'harmless', 'ro', 'status: bit 0 present, 1 FANFAILn, 2 OVERTEMPn, 3 outputs enabled')]),
    ('fpga.fw_uid', 'fw_uid_gpio', None,
     [('ch1_data', 0x0, 'live', 'harmless', 'ro', 'USR_ACCESS firmware UID'),
      ('ch2_data', 0x8, 'live', 'harmless', 'ro', 'bit 0 DATAVALID')]),
    ('fpga.clk104_mux', 'clk104_gpio', None,
     [('ch1_data', 0x0, 'hw_copy', 'clocks', 'rw',
       'CLK104_CLK_SPI_MUX_SEL[1:0]; the library never writes it; its effect is unverified')]),
    ('fpga.brd_sel', 'rfb_control/brd_sel_gpio', 'card_bus',
     [('ch1_data', 0x0, 'hw_copy', 'harmless', 'rw', 'daughter-card select: bits 2:0 card, bit 3 enable')]),
    ('rfb.bias_switch', 'rfb_control/bias_gpio', 'bias_bus',
     [('ch1_data', 0x0, 'hw_copy', 'outputs', 'rw', 'DAC_BIAS_SWEN: 1 connects all eight bias outputs')]),
]


# --- clock chips (software shadow only) ------------------------------------------------------------

class _ClockShadow(_Device):
    kind = 'clock_chip'

    def __init__(self, state, name, part):
        self.part = part
        super().__init__(state, name, {'bus': 'clock SPI (Linux spidev, through the clock board bridge)',
                                       'note': 'hardware read-back not implemented; see clock_chip_read_ids()'})

    def regs(self):
        return OrderedDict([('program', _spec(None, 'wo', 'shadow', 'clocks',
                                              'register file and words last written by this process'))])

    def _read(self, reg, spec, done):
        rec = self.state.clock_shadow.get(self.name)
        if rec is None:
            return _unknown(spec, 'unknown since start: this process has not programmed the clock chips (the '
                                  'library programs them only when a converter PLL is unlocked or it is asked to)')
        return _item(spec, dict(rec), 'shadow', last_write={'when': rec['when'], 'by': rec['by']})


# --- carrier board ---------------------------------------------------------------------------------

class _DacAvtt(_Device):
    kind = 'board_rail'
    part = 'DAC_AVTT rail (power monitor and GPIO-expander select)'

    def regs(self):
        return OrderedDict([
            ('rail_voltage', _spec(None, 'ro', 'live', 'harmless', 'power monitor through the kernel hwmon driver')),
            ('select_line', _spec(3, 'rw', 'none', 'outputs',
                                  "not read: the library's only GPIO-line read (read_gpio) switches the line to "
                                  "input, which would release the rail select")),
        ])

    def _read(self, reg, spec, done):
        if reg == 'select_line':
            return _unknown(spec, spec['note'])
        from .board_utils import read_dac_avtt
        return _item(spec, float(read_dac_avtt()), 'hardware', note='volts')


# --- RF board (ZCU216 QICK box) --------------------------------------------------------------------

def _card_bus_path(slot, chip_select):
    return {'bus': 'daughter-card SPI (filter_spi)', 'card_select': slot, 'chip_select': chip_select}


class _CardDevice(_Device):
    """A chip on a daughter card: reads hold the card-bus lock and select the card for the transfer."""
    regmap = ()          # (name, access, effect, read?, note)

    def __init__(self, state, name, slot, drv, present=True, absent_reason=None):
        self.slot, self.drv = slot, drv
        super().__init__(state, name, _card_bus_path(slot, getattr(drv, 'ch_en', None)), present, absent_reason)

    def regs(self):
        regs = OrderedDict()
        for name, access, effect, readable, note in self.regmap:
            addr = type(self.drv).REGS[name] if self.drv is not None and name in getattr(type(self.drv), 'REGS', {}) else None
            regs[name] = _spec(addr, access, 'live' if readable else 'none', effect, note)
        regs.update(self.derived())
        return regs

    def derived(self):
        return OrderedDict()

    def read_many(self, regs):
        if not self.present:
            return super().read_many(regs)
        soc = self.state.soc
        with self.state.locks.hold('card_bus'):
            with soc.board_sel.enable_context(self.slot):
                return super().read_many(regs)

    def _read(self, reg, spec, done):
        if spec['access'] == 'derived':
            return self.decode(reg, spec, done)
        if spec['readback'] == 'none':
            return _unknown(spec, spec.get('note') or 'not read')
        v = int(self.drv.read_reg(reg))
        done[reg] = _item(spec, v, 'hardware')
        return done[reg]

    def _need(self, regs, done):
        specs = self.regs()
        out = {}
        for r in regs:
            if r not in done:
                done[r] = self._read(r, specs[r], done)
            if done[r]['provenance'] != 'hardware':
                raise RuntimeError('%s not read' % r)
            out[r] = done[r]['value']
        return out


_MCP_REGMAP = (
    ('IODIR_REG', 'rw', 'outputs', True, 'pin directions (1 = input)'),
    ('IPOL_REG', 'rw', 'harmless', True, None),
    ('GPINTEN_REG', 'rw', 'harmless', True, None),
    ('DEFVAL_REG', 'rw', 'harmless', True, None),
    ('INTCON_REG', 'rw', 'harmless', True, None),
    ('IOCON_REG', 'rw', 'outputs', True, 'addressing mode: a change can make the chip stop answering'),
    ('GPPU_REG', 'rw', 'outputs', True, None),
    ('INTF_REG', 'ro', 'harmless', True, None),
    ('INTCAP_REG', 'ro', 'harmless', False, 'not read: reading it clears a pending interrupt (interrupts are unused)'),
    ('GPIO_REG', 'rw', 'outputs', True, 'pin levels; upper nibble is the card ID'),
    ('OLAT_REG', 'rw', 'outputs', True, 'output latch: the power enables as written'),
)


class _CardGpio(_CardDevice):
    kind = 'gpio_expander'
    part = 'MCP23S08'
    regmap = _MCP_REGMAP

    def __init__(self, state, slot, card, drv, absent_reason=None):
        self.card = card
        present = card is not None
        super().__init__(state, 'rfb.card%d' % slot, slot, drv, present,
                         absent_reason or 'no recognised card in slot %d (ID read at construction)' % slot)
        if card is not None:
            self.bus['card_type'] = getattr(card, 'NAME', type(card).__name__)

    def derived(self):
        return OrderedDict([
            ('decoded:card_id', _spec(None, 'derived', 'live', 'harmless', 'GPIO_REG >> 4')),
            ('decoded:power', _spec(None, 'derived', 'live', 'outputs', 'named power nets from OLAT_REG')),
        ])

    def decode(self, reg, spec, done):
        if reg == 'decoded:card_id':
            v = self._need(['GPIO_REG'], done)['GPIO_REG']
            return _item(spec, v >> 4, 'hardware')
        olat = self._need(['OLAT_REG'], done)['OLAT_REG']
        nets = {}
        sc = getattr(self.card, 'switch_control', None)
        for net, (iDev, iBit) in sorted(getattr(sc, 'net2port', {}).items()):
            # bit = output index, as GpioMCP23S08.set_bits() writes it (every library call after construction).
            # SwitchControl.add_MCP() writes its construction defaults in the reverse bit order; see
            # slab/notes/board-state.md.
            nets[net] = (olat >> iBit) & 1
        return _item(spec, nets, 'hardware', note='bit = output index, the order set_bits() uses')


_ADMV_REGMAP = (
    ('ADI_SPI_CONFIG_A', 'rw', 'resets_state', True, 'soft reset and SDO enable bits'),
    ('ADI_SPI_CONFIG_B', 'rw', 'harmless', True, None),
    ('CHIPTYPE', 'ro', 'harmless', True, None),
    ('PRODUCT_ID_L', 'ro', 'harmless', True, None),
    ('PRODUCT_ID_H', 'ro', 'harmless', True, None),
    ('WR0_SW', 'rw', 'outputs', True, 'band switches'),
    ('WR0_FILTER', 'rw', 'outputs', True, 'filter states'),
)


def decode_admv8818(sw, filt):
    """Inverse of FilterADMV8818.set_filter_raw(): {'hpf': step, 'lpf': step}, -1 = bypass; None when the
    switch word is not one set_filter_raw() writes."""
    if sw & 0xC0 != 0xC0:
        return None
    hpf_band, lpf_band = (sw >> 3) & 0x7, sw & 0x7
    hpf_state, lpf_state = (filt >> 4) & 0xF, filt & 0xF
    if hpf_band > 4 or lpf_band > 4:
        return None
    hpf = -1 if hpf_band == 0 else (hpf_band - 1) * 16 + hpf_state
    lpf = -1 if lpf_band == 0 else (lpf_band - 1) * 16 + lpf_state
    return {'hpf': hpf, 'lpf': lpf}


class _Filter(_CardDevice):
    kind = 'filter'
    part = 'ADMV8818'
    regmap = _ADMV_REGMAP

    def derived(self):
        return OrderedDict([('decoded:filter', _spec(None, 'derived', 'live', 'outputs',
                                                     'hpf/lpf steps (-1 bypass), as rfb_set_*_filter_raw() takes them'))])

    def decode(self, reg, spec, done):
        v = self._need(['WR0_SW', 'WR0_FILTER'], done)
        d = decode_admv8818(v['WR0_SW'], v['WR0_FILTER'])
        if d is None:
            return _unknown(spec, 'switch word 0x%02X is not one the library writes' % v['WR0_SW'])
        return _item(spec, d, 'hardware')


_LMH_REGMAP = (
    ('REVID_REG', 'ro', 'harmless', True, None),
    ('PRODID_REG', 'ro', 'harmless', True, None),
    ('GAIN_REG', 'rw', 'outputs', True, 'bits 5:0 attenuation from 26 dB, bit 6 power down'),
    ('TGAIN_REG', 'rw', 'outputs', True, 'thermal feedback gain'),
    ('TFREQ_REG', 'rw', 'outputs', True, 'thermal feedback frequency'),
)


class _Vga(_CardDevice):
    kind = 'vga'
    part = 'LMH6401'
    regmap = _LMH_REGMAP

    def derived(self):
        return OrderedDict([('decoded:gain_db', _spec(None, 'derived', 'live', 'outputs', '26 - GAIN_REG[5:0]'))])

    def decode(self, reg, spec, done):
        g = self._need(['GAIN_REG'], done)['GAIN_REG']
        return _item(spec, 26 - (g & 0x3F), 'hardware', power_down=bool(g & 0x40))


class _Attenuator(_Device):
    kind = 'step_attenuator'
    part = 'PE43705'

    def __init__(self, state, name, chain, drv):
        self.chain, self.drv = chain, drv
        super().__init__(state, name, {'bus': 'attenuator SPI (attn_spi)', 'card_select': chain.card_num,
                                       'address': drv.address,
                                       'note': 'the latch line is gated by the card select (inferred from the '
                                               'addressing; board wiring unverified)'})

    def regs(self):
        return OrderedDict([('ATT', _spec(self.drv.address, 'wo', 'shadow', 'outputs',
                                          'attenuation word, 0.25 dB steps; no read-back in the chip or the wiring'))])

    def _read(self, reg, spec, done):
        last = getattr(self.drv, '_lab_last', {}).get('ATT')
        if last is None:
            return _unknown(spec, 'unknown since start: not written by this process')
        lw = dict(last)
        lw['card_selected'] = lw.get('selected_slot') == self.chain.card_num
        if not lw['card_selected']:
            return _unknown(spec, 'the last write by this process (%s) was sent while card %d was not selected; '
                                  'whether it reached the chip depends on the board wiring (unverified)'
                                  % (lw['by'], self.chain.card_num), last_write=lw)
        return _item(spec, lw['value'], 'shadow', last_write=lw,
                     note='last written by this process; not read from the device')


_DAC11001_REGMAP = (
    ('DAC_DATA_REG', 'rw', 'outputs', True, 'setpoint (not a measured output)'),
    ('CONFIG1_REG', 'rw', 'outputs', True, None),
    ('DAC_CLEAR_DATA_REG', 'rw', 'outputs', True, None),
    ('TRIGGER_REG', 'action', 'resets_state', False, 'not read: action register'),
    ('STATUS_REG', 'ro', 'harmless', True, None),
    ('CONFIG2_REG', 'rw', 'outputs', True, None),
)


class _Bias(_Device):
    kind = 'bias_dac'
    part = 'DAC11001'

    def __init__(self, state, i, drv):
        self.drv = drv
        super().__init__(state, 'rfb.bias%d' % i, {'bus': 'bias SPI (bias_spi)', 'chip_select': drv.ch_en})

    def regs(self):
        regs = OrderedDict()
        for name, access, effect, readable, note in _DAC11001_REGMAP:
            regs[name] = _spec(type(self.drv).REGS[name], access, 'live' if readable else 'none', effect, note)
        regs['decoded:setpoint_v'] = _spec(None, 'derived', 'live', 'outputs',
                                           'DAC_DATA_REG in volts; with the bias switch off the output is disconnected')
        return regs

    def read_many(self, regs):
        with self.state.locks.hold('bias_bus'):
            return super().read_many(regs)

    def _read(self, reg, spec, done):
        if spec['access'] == 'derived':
            d = done.get('DAC_DATA_REG')
            if d is None or d['provenance'] != 'hardware':
                d = done['DAC_DATA_REG'] = self._read('DAC_DATA_REG', self.regs()['DAC_DATA_REG'], done)
            return _item(spec, self.drv._reg2volt(d['value']), 'hardware')
        if spec['readback'] == 'none':
            return _unknown(spec, spec['note'])
        v = int(self.drv.read_reg(reg))
        done[reg] = _item(spec, v, 'hardware')
        return done[reg]


# ---------------------------------------------------------------------------------------------------
# the state object

_EFFECT_OF = {}      # (driver class name, register) -> effect, for the construction record
for _cls, _rm in (('GpioMCP23S08', _MCP_REGMAP), ('FilterADMV8818', _ADMV_REGMAP), ('GainLMH6401', _LMH_REGMAP),
                  ('BiasDAC11001', _DAC11001_REGMAP)):
    for _row in _rm:
        _EFFECT_OF[(_cls, _row[0])] = _row[2]
_EFFECT_OF[('AttenuatorPE43705', 'ATT')] = 'outputs'


class BoardState:
    """Per-QickSoc board-state bookkeeping: bus locks, the construction record, the software shadows and
    the device registry. Created first thing in QickSoc.__init__."""

    def __init__(self, soc):
        self.soc = soc
        self.locks = BusLocks()
        self.constructing = True
        self.started = time.time()
        self._init = []                 # construction writes, in order
        self._capture = None            # (label, list) while capture() is active
        self.clock_shadow = {}          # 'clk.lmk' / 'clk.lmx' -> record
        self.start_summary = None       # what the RF-board start did (RFQickSoc216V1Mixin, board_reset)

    # --- recording ---------------------------------------------------------------------------------

    def _sinks(self):
        out = []
        if self.constructing:
            out.append(self._init)
        if self._capture is not None:
            out.append(self._capture[1])
        return out

    def _by(self):
        if self._capture is not None:
            return self._capture[0]
        return 'construction' if self.constructing else 'library call'

    @contextmanager
    def capture(self, label):
        """Collect the writes made inside the block (chip writes and note_init entries). Yields a list that is
        filled, when the block ends, with the writes in init_writes() format."""
        raw = []
        prev = self._capture
        self._capture = (label, raw)
        out = []
        try:
            yield out
        finally:
            self._capture = prev
            out.extend(self._format(raw))

    def note_init(self, device, register, value, effect, note=None):
        """Record a write made while the board object is being constructed, or inside capture()."""
        sinks = self._sinks()
        if not sinks:
            return
        e = {'device': device, 'register': register, 'value': _plain(value), 'effect': effect, 'when': time.time()}
        if note:
            e['note'] = note
        for sink in sinks:
            sink.append(e)

    def attach_buses(self, *buses):
        """Have the RF-board drivers on these SPI buses report their chip writes here."""
        for b in buses:
            b._lab_observer = self.on_chip_write

    def on_chip_write(self, drv, reg, value):
        """Called by a chip driver after each register write (qick.drivers.hardware._note_write)."""
        sel = getattr(getattr(self.soc, 'board_sel', None), 'selected', None) if 'board_sel' in vars(self.soc) else None
        rec = {'value': _plain(value), 'when': time.time(), 'selected_slot': sel, 'by': self._by()}
        if type(drv).__name__ == 'AttenuatorPE43705':
            rec['value'] = value * drv.dbStep
            rec['step'] = int(value)
        if not hasattr(drv, '_lab_last'):
            drv._lab_last = {}
        drv._lab_last[reg] = rec
        for sink in self._sinks():
            sink.append({'drv': drv, 'register': reg, 'value': _plain(value), 'when': rec['when'],
                         'selected_slot': sel})

    def clock_snapshot(self, xmod, chips):
        """Copy the register words xrfclk is about to write (after it read its register files, before the
        library patches them). chips: {chip key: frequency key}."""
        snap = {}
        for chip, freq in chips.items():
            try:
                snap[chip] = (freq, [int(w) for w in xmod._Config[chip][freq]])
            except Exception as e:
                snap[chip] = (freq, None, '%s: %s' % (type(e).__name__, e))
        return snap

    def note_clock_write(self, xmod, snap):
        """Record, as a software shadow, the words xrfclk was asked to write to each clock chip."""
        now = time.time()
        by = 'construction' if self.constructing else 'set_all_clks'
        for chip, entry in snap.items():
            freq, before = entry[0], entry[1]
            name = 'clk.lmk' if chip.startswith('lmk') else 'clk.lmx'
            rec = {'chip': chip, 'freq_key': freq, 'when': now, 'by': by}
            try:
                after = [int(w) for w in xmod._Config[chip][freq]]
            except Exception as e:
                after = None
                rec['error'] = '%s: %s' % (type(e).__name__, e)
            if after is not None:
                rec['n_words'] = len(after)
                rec['words_sha256'] = _words_sha(after)
                if before is not None:
                    rec['file_words_sha256'] = _words_sha(before)
                    rec['modified'] = [{'index': i, 'file': '0x%06X' % b, 'written': '0x%06X' % a}
                                       for i, (b, a) in enumerate(zip(before, after)) if a != b]
                if chip.startswith('lmk048'):
                    rec['readback_setup'] = lmk_readback_setup(after)
            rec.update(_tics_file(xmod, chip, freq))
            devs = getattr(xmod, 'lmk_devices' if name == 'clk.lmk' else 'lmx_devices', None)
            if isinstance(devs, (list, tuple)):
                rec['devices_found'] = len(devs)
            self.clock_shadow[name] = rec
            self.note_init(name, 'program', {'chip': chip, 'freq_key': freq, 'words_sha256': rec.get('words_sha256'),
                                             'modified': rec.get('modified')}, 'clocks')

    def finish_construction(self):
        """End of QickSoc construction: stop recording construction writes and log one summary line."""
        if not self.constructing:
            return
        rec = None
        try:
            rec = self.soc._cfg.get('dac_dither')
        except Exception:
            pass
        if rec:
            for g, v in sorted(rec.get('gens', {}).items()):
                if v.get('dither'):
                    self.note_init('fpga.dac_zc.gen%d' % int(g), 'dither', {'bits': rec.get('bits')}, 'outputs',
                                   note=v.get('why'))
        self.constructing = False
        writes = self.init_writes()
        by = {}
        for w in writes:
            by[w['effect']] = by.get(w['effect'], 0) + 1
        desel = sum(1 for w in writes if w.get('card_selected') is False)
        logger.info("board state: construction wrote %d items (%s)%s; soc.init_writes() lists them%s"
                    % (len(writes), ", ".join("%d %s" % (n, k) for k, n in sorted(by.items())) or "none",
                       "; %d attenuator writes were sent with their card not selected" % desel if desel else "",
                       "; RF board: %s" % self.start_summary if self.start_summary else ""))

    def init_writes(self):
        return self._format(self._init)

    def _format(self, entries):
        names = self._names()
        out = []
        for i, e in enumerate(entries):
            if 'drv' not in e:
                d = {k: v for k, v in e.items()}
            else:
                drv = e['drv']
                cls = type(drv).__name__
                name, slot = names.get(id(drv), (None, None))
                if name is None:
                    sel = e['selected_slot']
                    if cls == 'GpioMCP23S08' and sel is not None:
                        name, slot = 'rfb.card%d' % sel, sel
                    else:
                        name = '%s (chip select %r)' % (cls, getattr(drv, 'ch_en', None))
                d = {'device': name, 'register': e['register'], 'value': e['value'],
                     'effect': _EFFECT_OF.get((cls, e['register']), 'outputs'), 'when': e['when']}
                if cls == 'AttenuatorPE43705':
                    d['value'] = e['value'] * drv.dbStep
                    d['note'] = 'dB'
                if cls == 'BiasDAC11001' and e['register'] == 'DAC_DATA_REG':
                    d['note'] = '%.6f V' % drv._reg2volt(e['value'])
                if slot is not None:
                    d['card_selected'] = (e['selected_slot'] == slot)
                    if not d['card_selected']:
                        d['note'] = (d.get('note', '') + '; ' if d.get('note') else '') + \
                            'sent while card %d was not selected' % slot
            d['seq'] = i
            out.append(d)
        return out

    def _names(self):
        """id(driver) -> (device name, card slot or None)."""
        soc = self.soc
        names = {}
        for i, b in enumerate(getattr(soc, 'biases', []) or []):
            names[id(b)] = ('rfb.bias%d' % i, None)
        for slot, card in self._cards():
            if card is None:
                continue
            devs = getattr(getattr(card, 'switch_control', None), 'devs', [])
            if devs:
                names[id(devs[0])] = ('rfb.card%d' % slot, slot)
            for chain in getattr(card, 'chains', []):
                if not hasattr(chain, 'global_ch'):
                    continue
                side = 'dac' if slot < 4 else 'adc'
                base = 'rfb.%s%d' % (side, chain.global_ch)
                if hasattr(chain, 'filter'):
                    names[id(chain.filter)] = (base + '.filter', chain.card_num)
                if hasattr(chain, 'gain'):
                    names[id(chain.gain)] = (base + '.vga', chain.card_num)
                attn = getattr(chain, 'attn', [])
                for j, a in enumerate(attn):
                    names[id(a)] = (base + ('.attn%d' % (j + 1) if len(attn) > 1 else '.attn'), chain.card_num)
        return names

    def _cards(self):
        soc = self.soc
        if 'dac_cards' not in vars(soc):
            return []
        return [(s, c) for s, c in enumerate(soc.dac_cards)] + [(s + 4, c) for s, c in enumerate(soc.adc_cards)]

    # --- registry ----------------------------------------------------------------------------------

    def devices(self):
        soc = self.soc
        devs = []
        rf = vars(soc).get('rf')
        if rf is not None:
            for tiletype in ('dac', 'adc'):
                for iTile in rf['tiles'][tiletype]:
                    devs.append(_RfdcTile(self, rf, tiletype, iTile))
                for b in rf[tiletype + 's']:
                    devs.append(_RfdcBlock(self, rf, tiletype, b))
            devs.append(_ClockShadow(self, 'clk.lmk', 'LMK04828 (jitter cleaner)'))
            devs.append(_ClockShadow(self, 'clk.lmx', 'LMX2594 (RF synthesizers; one shadow, xrfclk writes '
                                                      'the same words to each)'))
            try:
                board = soc['board']
            except Exception:
                board = None
            if board in ('ZCU208', 'ZCU216'):
                devs.append(_DacAvtt(self, 'board.dac_avtt', {'bus': 'carrier I2C (kernel drivers)'}))
        try:
            ip_dict = soc.ip_dict
        except Exception:
            ip_dict = {}
        for name, path, lock, channels in _GPIO_BLOCKS:
            if path in ip_dict:
                devs.append(_AxiGpio(self, name, path, channels, lock))
        for i, b in enumerate(vars(soc).get('biases', []) or []):
            if type(b).__name__ == 'BiasDAC11001':
                devs.append(_Bias(self, i, b))
        for slot, card in self._cards():
            gpio = None
            if card is not None:
                devs_ = getattr(getattr(card, 'switch_control', None), 'devs', [])
                gpio = devs_[0] if devs_ else None
            devs.append(_CardGpio(self, slot, card, gpio))
            if card is None:
                continue
            side = 'dac' if slot < 4 else 'adc'
            for chain in getattr(card, 'chains', []):
                if not hasattr(chain, 'global_ch'):
                    continue
                base = 'rfb.%s%d' % (side, chain.global_ch)
                attn = getattr(chain, 'attn', [])
                for j, a in enumerate(attn):
                    devs.append(_Attenuator(self, base + ('.attn%d' % (j + 1) if len(attn) > 1 else '.attn'), chain, a))
                if hasattr(chain, 'filter'):
                    devs.append(_Filter(self, base + '.filter', chain.card_num, chain.filter))
                if hasattr(chain, 'gain'):
                    devs.append(_Vga(self, base + '.vga', chain.card_num, chain.gain))
        return devs

    def _device(self, name):
        for d in self.devices():
            if d.name == name:
                return d
        raise KeyError("no device %r; devices: %s" % (name, [d.name for d in self.devices()]))

    def registry(self):
        return OrderedDict((d.name, d.describe()) for d in self.devices())

    def reg_get(self, device, name_or_address):
        d = self._device(device)
        reg = d.find(name_or_address)
        out = d.read(reg)
        out = dict(out)
        out['device'] = device
        out['register'] = reg
        return out

    def dump(self, devices=None):
        soc = self.soc
        sel = None
        if devices is not None:
            sel = [devices] if isinstance(devices, str) else list(devices)
        out = OrderedDict()
        out['schema'] = SCHEMA
        out['time'] = time.time()
        info = {}
        for k in ('board', 'sw_version', 'fw_timestamp'):
            try:
                info[k] = soc[k]
            except Exception:
                info[k] = None
        out['library'] = info
        out['devices'] = OrderedDict()
        for d in self.devices():
            if sel is not None and not any(d.name == s or d.name.startswith(s) for s in sel):
                continue
            entry = d.describe()
            del entry['registers']
            try:
                entry['registers'] = dict(d.read_all())
            except Exception as e:
                entry['registers'] = {r: _unknown(s, 'read failed: %s: %s' % (type(e).__name__, e))
                                      for r, s in d.regs().items()}
            out['devices'][d.name] = entry
        out['init_writes'] = self.init_writes()
        return out

    # --- opt-in bench test -------------------------------------------------------------------------

    def clock_chip_read_ids(self):
        """See QickSoc.clock_chip_read_ids()."""
        out = {'done': False, 'chip': 'LMK04828'}
        soc = self.soc
        try:
            if 'clk104_gpio' in soc.ip_dict:
                out['clk104_mux'] = int(soc._get_block('clk104_gpio').read(0x0))
        except Exception as e:
            out['clk104_mux'] = 'unreadable: %s' % (e,)
        dev = _find_spidev('lmk04828')
        if dev is None:
            out['reason'] = 'no SPI device with an lmk04828 compatible string under /sys/bus/spi/devices'
            return out
        bus, cs = dev
        path = '/dev/spidev%d.%d' % (bus, cs)
        out['spidev'] = path
        if not os.path.exists(path):
            out['reason'] = ('%s does not exist: the spidev driver is not bound to the clock chip, and this method '
                             'does not bind drivers (xrfclk binds it when it programs the clocks)' % path)
            return out
        from .ipq_pynq_utils.ipq_pynq_utils.spidev import SpiDev
        regs = []
        with self.locks.hold('clock_spi'):
            fd = os.open(path, os.O_RDWR)
            try:
                spi = SpiDev.__new__(SpiDev)
                spi.fd = fd
                for addr, expect in LMK_ID_REGS:
                    tx = [0x80 | ((addr >> 8) & 0x1F), addr & 0xFF, 0x00]
                    rx = list(spi.xfer(tx))
                    regs.append({'addr': '0x%03X' % addr, 'tx': ['0x%02X' % b for b in tx],
                                 'rx': ['0x%02X' % b for b in rx], 'value': rx[2], 'expected': expect,
                                 'match': None if expect is None else rx[2] == expect})
            finally:
                os.close(fd)
        out['done'] = True
        out['registers'] = regs
        vals = [r['value'] for r in regs]
        checked = [r['match'] for r in regs if r['match'] is not None]
        if checked and all(checked):
            out['verdict'] = 'read-back works on this path: the ID registers match the datasheet defaults'
        elif all(v == 0xFF for v in vals) or all(v == 0x00 for v in vals):
            out['verdict'] = ('inconclusive: every byte read 0x%02X, which is what an undriven or unconnected '
                              'read-back line gives; see slab/notes/board-state.md' % vals[0])
        else:
            out['verdict'] = 'inconclusive: some ID registers do not match; see slab/notes/board-state.md'
        if self.clock_shadow.get('clk.lmk', {}).get('readback_setup'):
            out['readback_setup_written'] = self.clock_shadow['clk.lmk']['readback_setup']
        return out


# LMK04828 constant registers: (address, expected value from the vendored default register dump
# ipq_pynq_utils/data/lmk04828b_regdump_defaults.txt; None = not checked, the mask revision varies).
LMK_ID_REGS = ((0x003, 0x06), (0x004, 0xD0), (0x005, 0x5B), (0x006, None), (0x00C, 0x51), (0x00D, 0x04))


def lmk_readback_setup(words):
    """What a list of LMK04828 register words (24 bit: R/W, W1:W0, 13-bit address, 8-bit data) sets up for
    SPI read-back: 3-wire mode, which pins are muxed to 'SPI readback' as outputs, and the SDIO read-back
    type. Field positions from the vendored register map (lmk04828b_regmap.json)."""
    last = {}
    for w in words:
        last[(int(w) >> 8) & 0x1FFF] = int(w) & 0xFF
    out = {}
    if 0x000 in last:
        out['spi_3wire'] = 'disabled' if last[0x000] & 0x10 else 'enabled'
    pins = []
    for addr, pin, rdbk in ((0x148, 'CLKin_SEL0', 6), (0x149, 'CLKin_SEL1', 6), (0x14A, 'RESET', 6),
                            (0x15F, 'Status_LD1', 7), (0x16E, 'Status_LD2', 7)):
        if addr not in last:
            continue
        v = last[addr]
        mux = (v >> 3) & (0x1F if addr in (0x15F, 0x16E) else 0x7)
        typ = v & 0x7
        if mux == rdbk and typ in (3, 4, 6):
            pins.append(pin)
    out['readback_pins'] = pins
    if 0x149 in last:
        out['sdio_readback'] = 'open drain' if last[0x149] & 0x40 else 'push-pull'
    return out


def _tics_file(xmod, chip, freq):
    """Best effort: the register file xrfclk read for (chip, frequency), with its sha256."""
    d = os.path.dirname(getattr(xmod, '__file__', '') or '')
    if not d or not os.path.isdir(d):
        return {'file': None, 'file_note': 'xrfclk package directory not found'}
    keys = {('%.2f' % freq), ('%g' % freq), str(freq)}
    cands = [f for f in glob.glob(os.path.join(d, '*')) if chip in os.path.basename(f).lower()
             and any(k in os.path.basename(f) for k in keys)]
    if len(cands) != 1:
        return {'file': None, 'file_note': '%d candidate register files in the xrfclk package' % len(cands)}
    with open(cands[0], 'rb') as f:
        data = f.read()
    return {'file': os.path.basename(cands[0]), 'file_sha256': hashlib.sha256(data).hexdigest()}


def _find_spidev(compatible):
    for dev in sorted(glob.glob('/sys/bus/spi/devices/spi*.*')):
        try:
            with open(os.path.join(dev, 'of_node', 'compatible'), 'rb') as f:
                comp = f.read().decode(errors='replace')
        except OSError:
            continue
        if compatible in comp.lower():
            bus, cs = os.path.basename(dev)[3:].split('.')
            return int(bus), int(cs)
    return None


# ---------------------------------------------------------------------------------------------------
# diff (pure; usable on the client with two dumps)

def _comparable(item):
    p = item.get('provenance')
    if p == 'hardware':
        return True, item.get('value')
    if p == 'cache' and item.get('agrees') is not None:
        return True, item.get('live')
    return False, None


def state_diff(a, b):
    """Compare two state_dump() results.

    Returns {'changed': [...], 'cannot_compare': [...], 'only_in_a': [...], 'only_in_b': [...], 'same': n}.
    Only values read from hardware (or a cache's fresh read) are compared. Items that are shadows or
    unknown on either side go to 'cannot_compare' with both values and provenances: a shadow says what
    this process wrote, not what the device holds, so equal shadows are not counted as equal state.
    """
    out = {'changed': [], 'cannot_compare': [], 'only_in_a': [], 'only_in_b': [], 'same': 0}
    da, db = a.get('devices', {}), b.get('devices', {})
    for dev in sorted(set(da) | set(db)):
        if dev not in db:
            out['only_in_a'].append({'device': dev})
            continue
        if dev not in da:
            out['only_in_b'].append({'device': dev})
            continue
        if da[dev].get('present') != db[dev].get('present'):
            out['changed'].append({'device': dev, 'register': '(present)', 'a': da[dev].get('present'),
                                   'b': db[dev].get('present')})
        ra, rb = da[dev].get('registers', {}), db[dev].get('registers', {})
        for reg in sorted(set(ra) | set(rb)):
            if reg not in rb:
                out['only_in_a'].append({'device': dev, 'register': reg})
                continue
            if reg not in ra:
                out['only_in_b'].append({'device': dev, 'register': reg})
                continue
            ia, ib = ra[reg], rb[reg]
            oka, va = _comparable(ia)
            okb, vb = _comparable(ib)
            if not (oka and okb):
                why = []
                for side, it, ok in (('a', ia, oka), ('b', ib, okb)):
                    if not ok:
                        why.append('%s: %s%s' % (side, it.get('provenance'),
                                                 ' (%s)' % it['reason'] if it.get('reason') else ''))
                out['cannot_compare'].append({'device': dev, 'register': reg,
                                              'a': {'provenance': ia.get('provenance'), 'value': ia.get('value')},
                                              'b': {'provenance': ib.get('provenance'), 'value': ib.get('value')},
                                              'reason': '; '.join(why)})
            elif va == vb:
                out['same'] += 1
            else:
                out['changed'].append({'device': dev, 'register': reg, 'a': va, 'b': vb})
    return out
