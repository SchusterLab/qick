"""QICK box (ZCU216 + RF board v2) support for the board tests: read the box, set up a test path, put it back.

Used by box_session.py (start / end of a session on a box) and by the tests that can run through a
real cryostat path (``--board box --path fridge``: t04, t06, t10).

Rules this module keeps (README, "First session on a QICK box with cold chips"):

* **The bias outputs are never written.** The eight DAC11001 setpoints are only read (DAC_DATA_REG), and
  the bias output switch (``bias_gpio``, DAC_BIAS_SWEN) is never touched. ``RFQickSoc216V1`` is never
  constructed, because its constructor writes 0 V to every bias DAC and enables the switch.
* Every chip is reached through the library's own driver classes (``qick.drivers.hardware``), created
  without their constructors (which write defaults) and with the attributes the constructors would set.
  Every transaction is logged.
* Settings are applied in a reducing order first (RF-ADC attenuator up, amplifiers off, RF Out
  attenuators up), then filters, then the increasing steps, so no intermediate state drives harder than
  the final one.
* The drive at the fridge input is capped: every program a test runs through the fridge must declare its
  gains, and the harness refuses a program above the cap (``Board.gain_cap``).

Nothing here has run on a box. The register protocols are the library's (0.2.450, identical in this
fork); the offline tests run this code against a byte-level fake of the cards (bt_fake.FakeBox).
"""
import contextlib
import glob
import json
import math
import os
import time
import types

import numpy as np

import bt_harness as H

CARD_KINDS = {'dac': {1: 'DC Out', 3: 'RF Out', 6: 'Balun Out'},
              'adc': {0: 'DC In or empty', 2: 'RF In', 5: 'Balun In'}}
EXPANDER_CS = {'dac': 4, 'adc': 2}          # filter_spi slave select of the card's MCP23S08
BOARD_ID = {'dac': 0, 'adc': 4}             # brd_sel_gpio: DAC cards 0-3, ADC cards 4-7
NCH = {'dac': 4, 'adc': 2}
ATT_MAX = 31.75
DSA_MAX = 27
BIAS_LSB = 20.0 / 2 ** 20
ADMV8818_ID = 0x8818
ADC_OVER = 0x0C000000 | 0x00FF0000         # over-voltage, over-range, sub-ADC over/under range


class PathUnfit(Exception):
    """The fridge path cannot give a valid measurement (compressed, too weak, no clean frequency)."""


def rfout_rail_bit(ch):
    """Expander pin of the 5 V rail of RF Out chain ch: RFOUT5V0_EN((ch+1)%2), shared by ch and ch^2."""
    return (ch + 1) % 2


def rfin_amp_bit(ch):
    return ch                     # RFIN5V0CH<ch>_EN


def gen_location(cfg, g):
    """(slot, chain) of generator g: DAC tile = DAC slot, block = chain (rfboard.py _rfb_config)."""
    t, b = [int(x) for x in cfg['gens'][g]['dac']]
    return t, b


def ro_location(cfg, r):
    """(slot, chain) of readout r: ADC tile 1/2 blocks 0-3 -> ADC slot 2*(tile-1)+block//2, chain block%2."""
    t, b = [int(x) for x in cfg['readouts'][r]['adc']]
    if t not in (1, 2):
        raise H.Abort('readout %d is on ADC tile %d: the RF board only serves tiles 1 and 2' % (r, t))
    return 2 * (t - 1) + b // 2, b % 2


def decode_filter(sw, filt):
    """WR0_SW / WR0_FILTER -> library steps (hpf, lpf): step = (band-1)*16 + state, None = bypass."""
    hb, lb = (sw >> 3) & 7, sw & 7
    hs, ls = filt >> 4, filt & 15
    return {'hpf': None if hb == 0 else (hb - 1) * 16 + hs, 'lpf': None if lb == 0 else (lb - 1) * 16 + ls}


def encode_filter(hpf, lpf):
    """The registers FilterADMV8818.set_filter_raw writes (None or -1 = bypass)."""
    def part(step):
        if step is None or step < 0:
            return 0, 0
        if step > 63:
            raise H.Abort('filter step %d out of 0-63' % step)
        return 1 + step // 16, step % 16
    hb, hs = part(hpf)
    lb, ls = part(lpf)
    return 0xC0 + (hb << 3) + lb, (hs << 4) + ls


def parse_filter(text):
    """'keep', 'bypass' or 'H,L' (steps, -1 = bypass) -> None (keep) or (sw, filter)."""
    if text in (None, '', 'keep'):
        return None
    if text == 'bypass':
        return encode_filter(None, None)
    h, l = [int(x) for x in text.split(',')]
    return encode_filter(h, l)


# ------------------------------------------------------------------------------------------------ chips

_HW = []


def hardware():
    """qick.drivers.hardware (the library's chip drivers). On a PC without pynq (dry runs, offline tests)
    the same source file is executed with its two board-only imports stubbed for the duration of the
    exec, so the byte protocols tested offline are the library's own; nothing stays stubbed afterwards."""
    if _HW:
        return _HW[0]
    try:
        from qick.drivers import hardware as hw
    except ImportError:
        import importlib.util
        import sys
        import qick
        path = os.path.join(os.path.dirname(qick.__file__), 'drivers', 'hardware.py')
        stubs = {'qick.ip': types.ModuleType('qick.ip'),
                 'qick.ipq_pynq_utils': types.ModuleType('qick.ipq_pynq_utils'),
                 'qick.ipq_pynq_utils.ipq_pynq_utils': types.ModuleType('qick.ipq_pynq_utils.ipq_pynq_utils')}
        stubs['qick.ip'].SocIP = object
        stubs['qick.ipq_pynq_utils.ipq_pynq_utils'].clock_models = None
        saved = {k: sys.modules.get(k) for k in stubs}
        try:
            sys.modules.update(stubs)
            spec = importlib.util.spec_from_file_location('bt_offline_hardware', path)
            hw = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(hw)
        finally:
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v
    _HW.append(hw)
    return hw


class BoxIO:
    """The RF board's control buses on a loaded image (stock rfbv2 image, or a lab image with the gate open).

    Creating it configures the three AXI Quad SPI blocks as RFQickSoc216V1 does (bit order, clock phase)
    and sets every slave select high; nothing reaches a chip until a method below is called."""

    def __init__(self, soc, log=None):
        self.hw = hardware()
        self.soc = soc
        self.log = log if log is not None else []
        blk = getattr(soc, 'rfb_control', soc)
        self.brd_sel = blk.brd_sel_gpio
        self.attn_spi = blk.attn_spi
        self.filter_spi = blk.filter_spi
        self.bias_spi = blk.bias_spi
        self.attn_spi.config(lsb='lsb')
        self.filter_spi.config(lsb='msb')
        self.bias_spi.config(lsb='msb', cpha='invert')
        for s in (self.attn_spi, self.filter_spi, self.bias_spi):
            s.SPI_SSR = 0xff
        self.written = {}            # what this session wrote to write-only chips (attenuators)

    def _note(self, **kw):
        self.log.append(kw)

    @staticmethod
    def _bare(cls, **attrs):
        o = cls.__new__(cls)
        o.__dict__.update(attrs)
        return o

    @contextlib.contextmanager
    def selected(self, side, slot):
        ch = self.brd_sel.channel1
        ch.write((1 << 3) + BOARD_ID[side] + slot, 0xf)
        try:
            yield
        finally:
            ch.write(0, 0xf)

    # --- MCP23S08 expander (card ID, amplifier and rail switches)
    def _expander(self, side):
        return self._bare(self.hw.GpioMCP23S08, dev_addr=0, spi=self.filter_spi, ch_en=EXPANDER_CS[side],
                          cs_t='', outputs=[0, 1, 2, 3])

    def read_card(self, side, slot):
        e = self._expander(side)
        with self.selected(side, slot):
            gpio = e.read_reg('GPIO_REG')
            iodir = e.read_reg('IODIR_REG')
        cid = gpio >> 4
        kind = CARD_KINDS[side].get(cid, 'empty or unknown (ID %d)' % cid)
        self._note(op='read_card', side=side, slot=slot, gpio=gpio, iodir=iodir)
        return {'id': cid, 'kind': kind, 'gpio': gpio, 'iodir': iodir, 'outputs': gpio & 0xF}

    def set_pin(self, side, slot, bit, val):
        """Read-modify-write of one expander output (as GpioMCP23S08.set_bits), then read back."""
        e = self._expander(side)
        with self.selected(side, slot):
            reg = e.read_reg('GPIO_REG')
            iodir = e.read_reg('IODIR_REG')
            if (iodir >> bit) & 1:
                raise H.Abort('%s slot %d expander pin %d is an input (IODIR 0x%02X): the card was not '
                              'initialised by the library; refusing to drive it' % (side, slot, bit, iodir))
            new = (reg | (1 << bit)) if val else (reg & ~(1 << bit) & 0xFF)
            if new != reg:
                e.write_reg('GPIO_REG', new)
            back = e.read_reg('GPIO_REG')
        self._note(op='set_pin', side=side, slot=slot, bit=bit, val=int(val), before=reg, after=back)
        if ((back >> bit) & 1) != int(bool(val)):
            raise H.Abort('%s slot %d expander pin %d reads %d after writing %d'
                          % (side, slot, bit, (back >> bit) & 1, int(val)))
        return (reg >> bit) & 1

    # --- ADMV8818 filter
    def _filter(self, ch):
        return self._bare(self.hw.FilterADMV8818, spi=self.filter_spi, ch_en=ch, cs_t='')

    def read_filter(self, side, slot, ch):
        f = self._filter(ch)
        with self.selected(side, slot):
            pid = f.read_reg('PRODUCT_ID_L') | (f.read_reg('PRODUCT_ID_H') << 8)
            sw = f.read_reg('WR0_SW')
            filt = f.read_reg('WR0_FILTER')
        d = {'product_id': '0x%04X' % pid, 'valid': pid == ADMV8818_ID, 'sw': sw, 'filter': filt}
        d.update(decode_filter(sw, filt))
        self._note(op='read_filter', side=side, slot=slot, ch=ch, **d)
        return d

    def write_filter(self, side, slot, ch, sw, filt):
        f = self._filter(ch)
        with self.selected(side, slot):
            f.write_reg(reg='ADI_SPI_CONFIG_A', value=0x3C)        # SDO on, as the library does at start
            f.write_reg(reg='WR0_SW', value=sw)
            f.write_reg(reg='WR0_FILTER', value=filt)
        got = self.read_filter(side, slot, ch)
        self._note(op='write_filter', side=side, slot=slot, ch=ch, sw=sw, filter=filt)
        if (got['sw'], got['filter']) != (sw, filt):
            raise H.Abort('filter %s slot %d chain %d reads 0x%02X/0x%02X after writing 0x%02X/0x%02X'
                          % (side, slot, ch, got['sw'], got['filter'], sw, filt))

    # --- PE43705 attenuators (write only)
    def set_att(self, side, slot, ch, stage, db):
        addr = 2 * ch + stage if side == 'dac' else ch
        a = self._bare(self.hw.AttenuatorPE43705, address=addr, spi=self.attn_spi,
                       ch_en=self.attn_spi.en_level(1, [0], 'high'), cs_t='pulse')
        with self.selected(side, slot):
            got = a.set_att(db)
        self.written[(side, slot, ch, stage)] = got
        self._note(op='set_att', side=side, slot=slot, ch=ch, stage=stage, db=got)
        return got

    # --- DAC11001 bias setpoints: read only
    def read_bias(self, i):
        b = self._bare(self.hw.BiasDAC11001, spi=self.bias_spi, ch_en=i, cs_t='')
        reg = b.read_reg('DAC_DATA_REG')
        v = b._reg2volt(reg)
        self._note(op='read_bias', ch=i, reg=reg, volts=v)
        return v

    # --- RF-ADC step attenuator
    def dsa_get(self, adc):
        return float(self.soc.rf.get_adc_attenuator(adc))

    def dsa_set(self, adc, db):
        self.soc.rf.set_adc_attenuator(adc, db)
        got = self.dsa_get(adc)
        self._note(op='dsa_set', adc=adc, db=db, read=got)
        if abs(got - round(db)) > 0.01:
            raise H.Abort('RF-ADC %s attenuator reads %s dB after setting %s dB' % (adc, got, db))
        return got


def adc_flags(soc, adc):
    """The RF-ADC interrupt word of block adc (read only; what QickSoc.clear_interrupts reads)."""
    if hasattr(soc, 'fake_adc_flags'):
        return int(soc.fake_adc_flags(adc))
    import xrfdc
    tile, block = soc['rf']['adcs'][adc]['index']
    arr = xrfdc._ffi.new("unsigned int [1]")
    st = xrfdc._lib.XRFdc_GetIntrStatus(soc.rf._instance, xrfdc._lib.XRFDC_ADC_TILE, tile, block, arr)
    if st != 0:
        raise RuntimeError('XRFdc_GetIntrStatus failed (%d)' % st)
    return int(arr[0])


def clear_flags(soc):
    soc.clear_interrupts(error_on_interrupt=False, error_on_persist=False, warn=False)


# ------------------------------------------------------------------------------------------------ state


def read_state(io, adcs, bias=True):
    """Everything readable on the box: card IDs and expander outputs, every RF filter's registers, the
    bias setpoints (read only), the RF-ADC attenuators of `adcs`."""
    st = {'cards': {'dac': {}, 'adc': {}}, 'filters': {}, 'dsa': {}, 'bias_V': None,
          'note': 'attenuators (PE43705) and the bias switch cannot be read'}
    for side in ('dac', 'adc'):
        for slot in range(4):
            c = io.read_card(side, slot)
            st['cards'][side][str(slot)] = c
            if c['kind'] in ('RF Out', 'RF In'):
                for ch in range(NCH[side]):
                    st['filters']['%s %d %d' % (side, slot, ch)] = io.read_filter(side, slot, ch)
    if bias:
        st['bias_V'] = [io.read_bias(i) for i in range(8)]
    for adc in adcs:
        st['dsa'][adc] = io.dsa_get(adc)
    return st


def nonzero_biases(state):
    return [(i, v) for i, v in enumerate(state.get('bias_V') or []) if abs(v) > 1.5 * BIAS_LSB]


def card_kind(state, side, slot):
    return state['cards'][side][str(slot)]['kind']


def safe_before_load(io, state, res=None):
    """Before a lab image is loaded on a box: every RF In amplifier off, every RF Out attenuator to
    31.75 dB. (A load leaves the RF-ADC attenuator at 0 dB, where an RF In amplifier alone overdrives the
    ADC; the RF Out attenuators limit what any output transient can send into the fridge.)"""
    done = []
    for slot in range(4):
        if card_kind(state, 'adc', slot) == 'RF In':
            for ch in range(2):
                was = io.set_pin('adc', slot, rfin_amp_bit(ch), 0)
                done.append('RF In slot %d chain %d amplifier off (was %s)' % (slot, ch, 'on' if was else 'off'))
        if card_kind(state, 'dac', slot) == 'RF Out':
            for ch in range(4):
                for stage in (0, 1):
                    io.set_att('dac', slot, ch, stage, ATT_MAX)
            done.append('RF Out slot %d: all 8 attenuators 31.75 dB' % slot)
    if res is not None:
        for d in done:
            res.note('safe before load: ' + d)
    return done


def restore_readable(io, target, adcs, res=None, label='restored'):
    """Bring every readable setting back to `target` (a read_state record): RF-ADC attenuators to 27 dB
    first, then filters, RF Out rails, RF In amplifiers, then the RF-ADC attenuators to their values.
    Attenuators cannot be read; they stay as they are (31.75 dB after a test). Bias is never touched."""
    for adc in adcs:
        io.dsa_set(adc, DSA_MAX)
    for key, f in target['filters'].items():
        side, slot, ch = key.split()
        if not f['valid']:
            continue
        cur = io.read_filter(side, int(slot), int(ch))
        if (cur['sw'], cur['filter']) != (f['sw'], f['filter']):
            io.write_filter(side, int(slot), int(ch), f['sw'], f['filter'])
    for side in ('dac', 'adc'):
        for slot in range(4):
            c = target['cards'][side][str(slot)]
            if c['kind'] not in ('RF Out', 'RF In'):
                continue
            for bit in (0, 1):
                io.set_pin(side, slot, bit, (c['outputs'] >> bit) & 1)
    for adc in adcs:
        if adc in target['dsa']:
            io.dsa_set(adc, target['dsa'][adc])
    now = read_state(io, adcs, bias=False)
    diffs = compare_states(target, now)
    if res is not None:
        res.check('box %s (readable settings: filters, amplifier and rail pins, RF-ADC attenuators)' % label,
                  not diffs, diffs or 'identical', 'identical')
    return now, diffs


def compare_states(a, b):
    out = []
    for side in ('dac', 'adc'):
        for slot in range(4):
            x, y = a['cards'][side][str(slot)], b['cards'][side][str(slot)]
            if x['id'] != y['id']:
                out.append('%s slot %d card ID %s -> %s' % (side, slot, x['id'], y['id']))
            elif x['outputs'] != y['outputs']:
                out.append('%s slot %d expander outputs 0x%X -> 0x%X' % (side, slot, x['outputs'], y['outputs']))
    for k, f in a['filters'].items():
        g = b['filters'].get(k)
        if f['valid'] and g is not None and (f['sw'], f['filter']) != (g['sw'], g['filter']):
            out.append('filter %s 0x%02X/0x%02X -> 0x%02X/0x%02X' % (k, f['sw'], f['filter'], g['sw'], g['filter']))
    for adc, v in a['dsa'].items():
        if adc in b['dsa'] and abs(b['dsa'][adc] - v) > 0.01:
            out.append('RF-ADC %s attenuator %s -> %s dB' % (adc, v, b['dsa'][adc]))
    return out


# ------------------------------------------------------------------------------------------------ session files


def session_files(out_dir, kind='start'):
    return sorted(glob.glob(os.path.join(out_dir, 'box_%s_*.json' % kind)))


def load_start(args):
    path = getattr(args, 'box_start', None)
    if not path:
        files = session_files(args.out, 'start')
        if not files:
            return None, None
        path = files[-1]
    with open(path) as f:
        return json.load(f), path


def guard_box(board, args, res):
    """Called by the harness after the UID check: on a box, a start record must exist (box_session.py
    start reads the box and makes it safe before the first lab image is loaded)."""
    try:
        g = board.gate_status()
    except Exception:
        return
    res.firmware['rfb_presence'] = g
    if not g['present']:
        return
    rec, path = load_start(args)
    if rec is None:
        raise H.Abort('the RF-board presence lines are high (a QICK box; on a bare ZCU216 that would be a fault, '
                      'which t05 tests) and there is no box_session start record in %s: on a box, run '
                      'box_session.py start on the stock image before any lab image is loaded. Nothing was '
                      'driven.' % args.out)
    res.firmware['box_start_record'] = os.path.basename(path)
    nz = nonzero_biases(rec['before'])
    if nz and not rec.get('allow_nonzero_bias'):
        raise H.Abort('the start record shows nonzero bias setpoints %s and was not acknowledged' % nz)


# ------------------------------------------------------------------------------------------------ arguments


def add_path_args(p):
    g = p.add_argument_group('QICK box and cryostat path (README, "Through the fridge"); defaults come from '
                             'the site file')
    g.add_argument('--board', choices=['bare', 'box'], default='bare',
                   help='bare ZCU216 (default) or QICK box; --path fridge needs box')
    g.add_argument('--path', choices=['loopback', 'fridge'], default='loopback',
                   help='loopback cable (default) or an RF Out -> fridge feedline -> RF In path')
    g.add_argument('--site', default=None,
                   help='site file (default: $BOARD_TEST_SITE, else site.json beside the scripts; '
                        'site.template.json shows the fields)')
    g.add_argument('--feedline', default=None, help='feedline of the site file to test through (default: the '
                                                    "site file's default_feedline)")
    g.add_argument('--box-start', default=None, help='box_session start record (default: newest in --out)')
    g.add_argument('--drive-gain', type=float, default=0.1,
                   help='highest generator gain the path set-up tries (default 0.1); the compression check '
                        'also drives twice this, and steps down until the chain is linear')
    g.add_argument('--max-chip-dbm', type=float, default=None,
                   help='hard cap on the estimated power at the chip, dBm (default: the level at the operating '
                        'point, gain_max of the site file at its RF Out attenuation)')
    g.add_argument('--above-operating-point', action='store_true',
                   help='allow settings that drive harder than the operating point of the site file (a cap '
                        'above it, a higher gain, less RF Out or RF In attenuation)')
    g.add_argument('--allow-band', action='store_true',
                   help='allow test tones or their images inside the excluded bands of the site file')
    g.add_argument('--rfout-att', default=None, help='RF Out attenuators of the driven chains, dB (default: operating point)')
    g.add_argument('--rfin-att', type=float, default=None, help='RF In attenuator, dB (default: operating point)')
    g.add_argument('--dsa', type=int, default=None, help='RF-ADC attenuator, dB (default: operating point)')
    g.add_argument('--dsa-min', type=int, default=None,
                   help='lowest RF-ADC attenuator the SNR search may use (default: --dsa, so no search; it changes '
                        'only the level at the ADC, whose over-range flags are checked)')
    g.add_argument('--rfin-filter', default='keep', help="RF In filter: keep (default), bypass, or 'HPF,LPF' steps")
    g.add_argument('--rfout-filter', default='keep', help="RF Out filter: keep (default), bypass, or 'HPF,LPF'")
    g.add_argument('--fridge-freq', type=float, default=None, help='test frequency, MHz (skips the sweep)')
    g.add_argument('--sweep', default=None, help='frequency sweep FMIN,FMAX,N in MHz (default: the site '
                                                 "file's sweep_MHz)")
    g.add_argument('--snr-min-db', type=float, default=20.0, help='per-shot SNR the setup aims for')


# ------------------------------------------------------------------------------------------------ site file

SITE_REQUIRED = ('stock_bit', 'server_unit', 'feedlines', 'default_feedline', 'level', 'operating_point',
                 'compression_gain', 'exclude_MHz', 'sweep_MHz')
SITE_FRIDGE = SITE_REQUIRED[2:]                 # what the fridge tests need (box_session needs the first two)


def site_path(args=None):
    p = getattr(args, 'site', None) if args is not None else None
    return p or os.environ.get('BOARD_TEST_SITE') or os.path.join(H.HERE, 'site.json')


def _placeholders(x, where=''):
    if isinstance(x, str):
        return [where] if x.startswith('<') else []
    if x is None:
        return [where]
    if isinstance(x, dict):
        return [p for k, v in x.items() if not k.startswith('_') for p in _placeholders(v, where + '.' + k)]
    if isinstance(x, list):
        return [p for i, v in enumerate(x) for p in _placeholders(v, '%s[%d]' % (where, i))]
    return []


def load_site(args=None, need=SITE_FRIDGE):
    """The site file: everything specific to one box and cryostat (names, paths, the channel map, the level
    calibration, the operating point, the bands to keep clear). It is git-ignored; the repository has only
    site.template.json."""
    path = site_path(args)
    if not os.path.exists(path):
        raise H.Abort('no site file at %s: copy site.template.json to site.json beside the scripts (or give '
                      '--site) and fill it in from the measurement side. It is git-ignored; never commit it.'
                      % path)
    with open(path) as f:
        site = json.load(f)
    missing = [k for k in need if k not in site]
    holes = [p for k in need if k in site for p in _placeholders(site[k], k)]
    holes = [h for h in holes if not h.startswith('level.fridge_input_to_chip_dB')
             and '.chip' not in h and not h.endswith('.note')]
    if missing or holes:
        raise H.Abort('site file %s is not filled in: %s' % (path, ', '.join(missing + holes)))
    site['_path'] = path
    return site


def feedline(site, cfg, name):
    """(name, generator, readout) of a feedline, from the converters the site file names for it."""
    fl = site['feedlines'].get(name)
    if fl is None:
        raise H.Abort('feedline %r is not in the site file (%s)' % (name, ', '.join(sorted(site['feedlines']))))
    gens = [i for i, g in enumerate(cfg['gens']) if g['dac'] == str(fl['dac'])]
    ros = [i for i, r in enumerate(cfg['readouts']) if r['adc'] == str(fl['adc'])]
    if not gens or not ros:
        raise H.Abort('feedline %s (DAC %s -> ADC %s) is not reachable with this image: its generators are on '
                      'DACs %s and its readouts on ADCs %s' % (name, fl['dac'], fl['adc'],
                                                              [g['dac'] for g in cfg['gens']],
                                                              [r['adc'] for r in cfg['readouts']]))
    return name, gens[0], ros[0]


def fridge_channels(board, args, attrs=('gen', 'ro')):
    """On --path fridge, fill the test's generator and readout arguments left at None from the feedline;
    a generator or readout given explicitly must still belong to it."""
    if getattr(args, 'path', 'loopback') != 'fridge':
        return None
    site = load_site(args)
    name, g, r = feedline(site, board.cfg, args.feedline or site['default_feedline'])
    ga, ra = attrs
    for attr, val in ((ga, g), (ra, r)):
        if getattr(args, attr) is None:
            setattr(args, attr, val)
    board.res.measure('feedline', {'name': name, 'gen': g, 'readout': r, 'dac': board.cfg['gens'][g]['dac'],
                                   'adc': board.cfg['readouts'][r]['adc']})
    if getattr(args, ra) != r:
        raise H.Abort('readout %d is not on feedline %s (its readout is %d, ADC %s)'
                      % (getattr(args, ra), name, r, board.cfg['readouts'][r]['adc']))
    return name, g, r


def operating_defaults(args, site):
    """Fill the card arguments left at None from the site file's operating point, and refuse settings that
    drive harder than it unless --above-operating-point."""
    op = site['operating_point']
    if args.rfout_att is None:
        args.rfout_att = '%g,%g' % tuple(op['rfout_att_dB'])
    if args.rfin_att is None:
        args.rfin_att = float(op['rfin_att_dB'])
    if args.dsa is None:
        args.dsa = int(op['adc_dsa_dB'])
    if args.dsa_min is None:
        args.dsa_min = args.dsa
    if args.sweep is None:
        args.sweep = '%g,%g,%d' % tuple(site['sweep_MHz'])
    a = [float(x) for x in args.rfout_att.split(',')]
    if len(a) != 2 or not all(0 <= x <= ATT_MAX for x in a):
        raise H.Abort('--rfout-att must be two values 0-31.75 dB')
    above = []
    if sum(a) < sum(op['rfout_att_dB']) - 1e-9:
        above.append('RF Out attenuation %s dB < %s dB' % (args.rfout_att, op['rfout_att_dB']))
    if args.rfin_att < op['rfin_att_dB']:
        above.append('RF In attenuation %g dB < %g dB' % (args.rfin_att, op['rfin_att_dB']))
    if args.drive_gain * 2 > op['gain_max'] + 1e-12:
        above.append('drive gain %g (x2 for the step) > %g' % (args.drive_gain, op['gain_max']))
    if above and not args.above_operating_point:
        raise H.Abort('above the operating point of the site file (%s): give --above-operating-point to do '
                      'this deliberately' % '; '.join(above))
    return above


def chip_dbm(site, args, gain):
    """Upper estimate of the power at the chip for a generator gain: the higher of the site calibrations
    (dBm at the chip at gain 1 and the reference RF Out attenuation), scaled by the gain and by the RF Out
    attenuation relative to the reference."""
    lv = site['level']
    cal = max(float(x) for x in lv['dbm_at_chip_at_gain1'])
    ref = [float(x) for x in lv['reference_rfout_att_dB']]
    a = [float(x) for x in args.rfout_att.split(',')]
    return cal + 20 * math.log10(max(abs(gain), 1e-12)) - (a[0] - ref[0]) - (a[1] - ref[1])


def gain_at_chip_dbm(site, args, dbm):
    return 10 ** ((dbm - chip_dbm(site, args, 1.0)) / 20.0)


def fridge_input_dbm(site, chip):
    """The same power at the fridge input, when the site file gives the line from the fridge input to the
    chip (attenuation, dB); None otherwise."""
    line = site['level'].get('fridge_input_to_chip_dB')
    return None if line is None or isinstance(line, str) else chip + float(line)


def compression_equiv(site, args, gain):
    """The generator gain at the reference RF Out attenuation that gives the same power."""
    lv = site['level']
    ref = [float(x) for x in lv['reference_rfout_att_dB']]
    a = [float(x) for x in args.rfout_att.split(',')]
    return gain * 10 ** (-((a[0] - ref[0]) + (a[1] - ref[1])) / 20.0)


def check_power(args, res, site):
    """Defaults from the operating point, the drive and its +6 dB step against the cap. Returns (gain,
    gain_cap)."""
    above = operating_defaults(args, site)
    op = site['operating_point']
    op_dbm = chip_dbm(site, types.SimpleNamespace(rfout_att='%g,%g' % tuple(op['rfout_att_dB'])), op['gain_max'])
    if args.max_chip_dbm is None:
        args.max_chip_dbm = op_dbm
    if args.max_chip_dbm > op_dbm + 1e-9 and not args.above_operating_point:
        raise H.Abort('--max-chip-dbm %.1f is above the operating point (%.1f dBm at the chip): give '
                      '--above-operating-point as well' % (args.max_chip_dbm, op_dbm))
    if above:
        res.note('above the operating point, by request: %s' % '; '.join(above))
    g = args.drive_gain
    if not 0 < g <= 0.45:
        raise H.Abort('--drive-gain must be in (0, 0.45]: the check also drives twice it')
    step = chip_dbm(site, args, 2 * g)
    res.measure('drive: highest gain tried', g)
    res.measure('drive: RF Out attenuators', args.rfout_att, 'dB')
    res.measure('drive: estimated power at the chip (upper bound)', chip_dbm(site, args, g), 'dBm')
    res.measure('drive: estimated power of the +6 dB step at the chip', step, 'dBm')
    res.measure('drive: cap at the chip', args.max_chip_dbm, 'dBm')
    res.measure('drive: operating point at the chip (gain_max)', op_dbm, 'dBm')
    fin = fridge_input_dbm(site, args.max_chip_dbm)
    res.measure('drive: cap at the fridge input', fin if fin is not None else
                'unknown (fridge_input_to_chip_dB not in the site file)', 'dBm' if fin is not None else '')
    if step > args.max_chip_dbm + 1e-9:
        raise H.Abort('the +6 dB compression step would reach %.1f dBm at the chip, above the cap of %.1f dBm: '
                      'lower --drive-gain or raise --max-chip-dbm deliberately' % (step, args.max_chip_dbm))
    eq = compression_equiv(site, args, 2 * g)
    if eq > site['compression_gain']:
        res.note('the +6 dB step (gain %.3g at the reference attenuation) is above the known compression point '
                 '(%.3g): the check will step the drive down' % (eq, site['compression_gain']))
    if g < 0.01:
        res.note('drive gain %.4f is below 0.01 (-40 dBFS): small-signal effects of the DAC (B9) may show' % g)
    cap = gain_at_chip_dbm(site, args, args.max_chip_dbm)
    return g, min(cap, 2 * g)


def in_bands(f, bands):
    return any(lo <= f <= hi for lo, hi in bands)


def excluded(site, cfg, gen, f):
    """Why a test tone at f (MHz) is not allowed, or None: the tone or its DAC image (fs - f, and the
    site file's image_sum_MHz - f) inside one of the site file's excluded bands."""
    bands = site['exclude_MHz']
    if in_bands(f, bands):
        return 'tone %.1f MHz inside an excluded band' % f
    sums = {float(cfg['gens'][gen]['fs'])}
    if site.get('image_sum_MHz') not in (None, '') and not isinstance(site.get('image_sum_MHz'), str):
        sums.add(float(site['image_sum_MHz']))
    for s in sorted(sums):
        if in_bands(s - f, bands):
            return 'image %.1f MHz (%.2f - %.1f) inside an excluded band' % (s - f, s, f)
    return None


# ------------------------------------------------------------------------------------------------ the fridge path


def nqz_for(cfg, g, f):
    return 2 if f > cfg['gens'][g]['fs'] / 2 else 1


def tone_program(soccfg, g, ro, f, gain, pulse_t, pulse_len, trig_t, ro_len, reps):
    from qick.asm_v2 import AveragerProgramV2
    nqz = nqz_for(soccfg, g, f)
    plan = {'kind': 'loopback', 'gen': g, 'ro': ro, 'freq': f, 'gain': gain, 'pulse_t': pulse_t,
            'trig_t': trig_t, 'ro_len': ro_len, 'shape': 'const', 'reset_gen': True,
            'segments': [(pulse_t, pulse_len, gain)]}

    class P(AveragerProgramV2):
        def _initialize(self, cfg):
            self.declare_gen(ch=g, nqz=nqz)
            self.declare_readout(ch=ro, length=ro_len)
            self.add_readoutconfig(ch=ro, name='rc', freq=f, gen_ch=g)
            self.add_pulse(ch=g, name='p', style='const', freq=f, phase=0, gain=gain, length=pulse_len)

        def _body(self, cfg):
            self.send_readoutconfig(ch=ro, name='rc', t=0)
            self.reset_phases()
            self.pulse(ch=g, name='p', t=pulse_t)
            self.trigger(ros=[ro], t=trig_t)
    return P(soccfg, reps=reps, final_delay=1.0, align=True, cfg={'plan': plan})


def tone(board, g, ro, f, gain, reps, delay_us=None, ro_len=0.5):
    """Per-shot complex values (mean over the window) of a long tone; the window sits inside the pulse
    after the path delay (or late in a 3.6 us pulse while the delay is unknown)."""
    if delay_us is None:
        prog = tone_program(board.soc, g, ro, f, gain, 0.1, 3.6, 2.6, ro_len, reps)
    else:
        prog = tone_program(board.soc, g, ro, f, gain, 0.1, delay_us + ro_len + 0.4, 0.1 + delay_us + 0.2,
                            ro_len, reps)
    d = np.asarray(board.acquire_decimated(prog)[0], dtype=float)
    if d.ndim == 2:
        d = d[None]
    z = H.iq(d)
    return z.mean(axis=1)


def snr_db(shots):
    m = shots.mean()
    s = np.sqrt(np.mean(np.abs(shots - m) ** 2))
    return float(20 * np.log10(abs(m) / s)) if s > 0 else float('inf')


def check_flags(board, adc, where):
    w = adc_flags(board.soc, adc)
    if w & ADC_OVER:
        raise PathUnfit('RF-ADC %s over range (interrupt word 0x%08X) %s: raise --rfin-att or the RF-ADC '
                        'attenuator, or lower --drive-dbm' % (adc, w, where))
    return w


class FridgePath:
    """Set up the box for a test through the fridge, measure the path, and register the restore."""

    def __init__(self, board, args, res, gens, ro, ref_gen):
        self.board, self.args, self.res = board, args, res
        self.gens, self.ro, self.ref = list(gens), ro, ref_gen
        cfg = board.cfg
        self.adc = cfg['readouts'][ro]['adc']
        self.gen_loc = {g: gen_location(cfg, g) for g in self.gens}
        self.ro_loc = ro_location(cfg, ro)

    # --- set-up
    def open(self):
        b, args, res = self.board, self.args, self.res
        if args.board != 'box':
            raise H.Abort('--path fridge needs --board box')
        self.site = site = load_site(args)
        name = args.feedline or site['default_feedline']
        _, fg, fr = feedline(site, b.cfg, name)
        if self.ref != fg or self.ro != fr:
            raise H.Abort('the path is measured with generator %d -> readout %d, but feedline %s is generator %d '
                          '(DAC %s) -> readout %d (ADC %s) in the site file'
                          % (self.ref, self.ro, name, fg, b.cfg['gens'][fg]['dac'], fr, b.cfg['readouts'][fr]['adc']))
        self.feedline = name
        self.gain, cap = check_power(args, res, site)
        if args.fridge_freq is not None:
            why = self.avoid(float(args.fridge_freq), reason=True)
            if why:
                raise H.Abort('--fridge-freq %.1f MHz: %s (--allow-band to test there deliberately)'
                              % (args.fridge_freq, why))
        rec, path = load_start(args)
        if rec is None:
            raise H.Abort('no box_session start record in %s: run box_session.py start on the stock image first'
                          % args.out)
        res.firmware['box_start_record'] = os.path.basename(path)
        b.gate_control(enable=True, bypass=False)
        g = b.gate_status()
        res.check('RF-board gate open (presence lines high)', g['enabled'], g, 'enabled')
        if not g['enabled']:
            raise H.Abort('the RF-board gate did not open: presence lines %s' % g)
        b.cleanups.append(lambda: b.gate_control(enable=False))
        self.io = BoxIO(b.soc, log=[])
        self.before = read_state(self.io, [self.adc])
        res.measure('box state at test start', self.before)
        start_bias = rec['before']['bias_V']
        if [round(v / BIAS_LSB) for v in self.before['bias_V']] != [round(v / BIAS_LSB) for v in start_bias]:
            raise H.Abort('bias setpoints changed since the start record (%s -> %s): something else wrote them'
                          % (start_bias, self.before['bias_V']))
        if nonzero_biases(self.before) and not rec.get('allow_nonzero_bias'):
            raise H.Abort('nonzero bias setpoints %s' % nonzero_biases(self.before))
        for g_, (slot, ch) in self.gen_loc.items():
            if card_kind(self.before, 'dac', slot) != 'RF Out':
                raise H.Abort('generator %d is on DAC slot %d chain %d, which holds %s, not RF Out'
                              % (g_, slot, ch, card_kind(self.before, 'dac', slot)))
        slot, ch = self.ro_loc
        if card_kind(self.before, 'adc', slot) != 'RF In':
            raise H.Abort('readout %d is on ADC slot %d chain %d, which holds %s, not RF In'
                          % (self.ro, slot, ch, card_kind(self.before, 'adc', slot)))
        self.spec = self.make_spec()
        res.measure('card set-up', self.spec)
        print('\nCard set-up for this test (nothing written yet):')
        for line in self.spec['table']:
            print('   ' + line)
        b.prompt('Check the set-up above against the cabling of feedline %s: generator %d (DAC %s) RF Out -> '
                 'fridge input; fridge output -> RF In of readout %d (ADC %s). Ctrl-C aborts.'
                 % (self.feedline, self.ref, b.cfg['gens'][self.ref]['dac'], self.ro, self.adc))
        b.cleanups.append(self.restore)
        self.apply()
        b.gain_cap = cap
        b.res.measure('gain cap enforced on every program', cap)
        return self

    def make_spec(self):
        a = self.args
        att = [float(x) for x in a.rfout_att.split(',')]
        rf_out = parse_filter(a.rfout_filter)
        rf_in = parse_filter(a.rfin_filter)
        rs, rc = self.ro_loc
        dsa_line = ('RF-ADC %s attenuator: %d dB' % (self.adc, a.dsa) if a.dsa_min >= a.dsa else
                    'RF-ADC %s attenuator: %d dB, then lowered to at most %d dB only if the SNR needs it'
                    % (self.adc, a.dsa, a.dsa_min))
        table = [dsa_line,
                 'RF In slot %d chain %d: attenuator %.2f dB, amplifier on, filter %s'
                 % (rs, rc, a.rfin_att, a.rfin_filter)]
        slots = sorted(set(s for s, _ in self.gen_loc.values()))
        for s in slots:
            table.append('RF Out slot %d: all 8 attenuators 31.75 dB first' % s)
        rails = {}
        for g, (s, c) in sorted(self.gen_loc.items()):
            bit = rfout_rail_bit(c)
            rails.setdefault((s, bit), []).append(c)
            table.append('RF Out slot %d chain %d (generator %d): attenuators %.2f + %.2f dB, filter %s'
                         % (s, c, g, att[0], att[1], a.rfout_filter))
        for (s, bit), chs in sorted(rails.items()):
            table.append('RF Out slot %d rail EN%d on (also powers chain %d, left at 31.75 dB)'
                         % (s, bit, (chs[0] + 2) % 4))
        table.append('bias outputs: not touched (setpoints read only)')
        fin = fridge_input_dbm(self.site, a.max_chip_dbm)
        table.append('drive: gain at most %.4g (step %.4g) = at most %.1f dBm at the chip (cap %.1f dBm at the chip%s)'
                     % (self.gain, 2 * self.gain, chip_dbm(self.site, a, self.gain), a.max_chip_dbm,
                        ', %.1f dBm at the fridge input' % fin if fin is not None else ''))
        return {'rfout_att': att, 'rfout_filter': rf_out, 'rfin_filter': rf_in, 'rfin_att': a.rfin_att,
                'dsa': a.dsa, 'rails': [[s, b] for s, b in sorted(rails)], 'table': table}

    def apply(self):
        io, sp = self.io, self.spec
        rs, rc = self.ro_loc
        # reduce
        io.dsa_set(self.adc, DSA_MAX)
        io.set_pin('adc', rs, rfin_amp_bit(rc), 0)
        io.set_att('adc', rs, rc, 0, ATT_MAX)
        for s in sorted(set(s for s, _ in self.gen_loc.values())):
            for c in range(4):
                for stage in (0, 1):
                    io.set_att('dac', s, c, stage, ATT_MAX)
        # filters
        if sp['rfin_filter'] is not None:
            io.write_filter('adc', rs, rc, *sp['rfin_filter'])
        if sp['rfout_filter'] is not None:
            for s, c in self.gen_loc.values():
                io.write_filter('dac', s, c, *sp['rfout_filter'])
        # increase
        for s, bit in sp['rails']:
            io.set_pin('dac', s, bit, 1)
        for s, c in self.gen_loc.values():
            io.set_att('dac', s, c, 0, sp['rfout_att'][0])
            io.set_att('dac', s, c, 1, sp['rfout_att'][1])
        io.set_att('adc', rs, rc, 0, sp['rfin_att'])
        io.set_pin('adc', rs, rfin_amp_bit(rc), 1)
        clear_flags(self.board.soc)
        time.sleep(0.2)
        check_flags(self.board, self.adc, 'with the amplifier on and no drive')
        self.dsa = io.dsa_set(self.adc, sp['dsa'])
        clear_flags(self.board.soc)
        time.sleep(0.2)
        check_flags(self.board, self.adc, 'at idle after setting the RF-ADC attenuator')
        self.res.measure('box writes during set-up', len(io.log))

    def restore(self):
        """Cleanup at the end of the test: drive off (the tProc is stopped by then), amplifier off, RF Out
        attenuators of the test chains to 31.75 dB, everything readable back to the state found."""
        io = self.io
        rs, rc = self.ro_loc
        io.dsa_set(self.adc, DSA_MAX)
        io.set_pin('adc', rs, rfin_amp_bit(rc), 0)
        io.set_att('adc', rs, rc, 0, ATT_MAX)
        for s, c in self.gen_loc.values():
            io.set_att('dac', s, c, 0, ATT_MAX)
            io.set_att('dac', s, c, 1, ATT_MAX)
        restore_readable(io, self.before, [self.adc], self.res, label='back to the state found at test start')
        bias_now = [io.read_bias(i) for i in range(8)]
        self.res.check('bias setpoints unchanged', bias_now == self.before['bias_V'], bias_now,
                       self.before['bias_V'])
        self.res.measure('box transaction log (count)', len(io.log))
        self.res.raw['box_log'] = io.log[-400:]

    # --- the path
    def measure(self):
        """Frequency, delay, the highest drive at which the chain is linear, and the SNR there."""
        b, args, res = self.board, self.args, self.res
        g, ro = self.ref, self.ro
        if args.fridge_freq is not None:
            f0 = float(args.fridge_freq)
            self.flat_check(f0, required=True)
        else:
            f0 = self.choose_frequency()
        self.freq = f0
        self.delay_us = self.find_delay(f0)
        self.compression(f0)
        # SNR at the chosen drive; the RF-ADC attenuator is lowered in 6 dB steps only down to --dsa-min
        # (by default the operating point, so not at all)
        while True:
            clear_flags(b.soc)
            shots = tone(b, g, ro, f0, self.gain, 40, self.delay_us)
            check_flags(b, self.adc, 'during the SNR measurement')
            self.snr = snr_db(shots)
            if self.snr >= args.snr_min_db or self.dsa - 6 < args.dsa_min:
                break
            self.dsa = self.io.dsa_set(self.adc, self.dsa - 6)
        res.measure('path: RF-ADC attenuator used', self.dsa, 'dB')
        res.measure('path: per-shot SNR (0.5 us window)', self.snr, 'dB')
        if self.snr < args.snr_min_db:
            res.note('per-shot SNR %.1f dB is below the %.0f dB aimed for; the tests average more' %
                     (self.snr, args.snr_min_db))
        if self.snr < 10:
            raise PathUnfit('per-shot SNR %.1f dB at %.1f MHz and gain %.4g: too weak. If the RF In band-pass kept '
                            'from the measurement removes the test band, give --rfin-filter bypass (restored at '
                            'the end); else raise --drive-gain within the operating point' % (self.snr, f0, self.gain))
        self.trig_offset_us = self.delay_us - 0.05
        cd = chip_dbm(self.site, args, self.gain)
        info = {'feedline': self.feedline, 'freq_MHz': f0, 'gain': self.gain, 'gain_cap': b.gain_cap,
                'delay_us': self.delay_us, 'dsa_dB': self.dsa, 'snr_dB': self.snr, 'nqz': nqz_for(b.cfg, g, f0),
                'chip_dbm': cd, 'fridge_input_dbm': fridge_input_dbm(self.site, cd)}
        res.measure('path', info)
        return self

    def flat_check(self, f0, required=False, half=10.0, step=0.5):
        fs = np.arange(f0 - half, f0 + half + step / 2, step)
        fs = np.array([f for f in fs if not self.avoid(f, nyquist=False)])
        z = np.array([tone(self.board, self.ref, self.ro, f, self.gain, 10).mean() for f in fs])
        mag = 20 * np.log10(np.abs(z))
        ph = np.unwrap(np.angle(z))
        fit = np.polyval(np.polyfit(fs, ph, 1), fs)
        span_db = float(mag.max() - mag.min())
        resid = float(np.degrees(np.max(np.abs(ph - fit))))
        ok = span_db < 1.0 and resid < 5.0
        if required:
            self.res.measure('path: level span over %.1f +/- %g MHz' % (f0, half), span_db, 'dB')
            self.res.measure('path: phase non-linearity over %.1f +/- %g MHz' % (f0, half), resid, 'deg')
            self.res.check('path: no resonance within %g MHz of the test frequency' % half, ok,
                           [span_db, resid], '< 1 dB and < 5 deg')
            if not ok:
                raise PathUnfit('the path is not flat near %.1f MHz (%.2f dB, %.1f deg): choose another '
                                '--fridge-freq or let the sweep choose' % (f0, span_db, resid))
        return ok, span_db, resid

    def avoid(self, f, reason=False, nyquist=True):
        """True (or the reason) for a frequency the tests must not use: the tone or its DAC image in an
        excluded band of the site file (unless --allow-band), or near a DAC or ADC Nyquist edge."""
        cfg = self.board.cfg
        why = None if self.args.allow_band else excluded(self.site, cfg, self.ref, f)
        if why is None and nyquist:
            fs_dac = cfg['gens'][self.ref]['fs']
            fs_adc = cfg['readouts'][self.ro]['fs']
            near = lambda x, p, w: abs(((x + p / 2) % p) - p / 2) < w
            if near(f, fs_dac / 2, 150.0) or near(f, fs_adc / 2, 60.0):
                why = '%.1f MHz near a DAC or ADC Nyquist edge' % f
        return why if reason else why is not None

    def choose_frequency(self):
        b, res = self.board, self.res
        fmin, fmax, n = self.args.sweep.split(',')
        fs = np.linspace(float(fmin), float(fmax), int(n))
        fs = np.array([f for f in fs if not self.avoid(f)])
        res.measure('sweep: points outside the excluded bands and Nyquist edges', len(fs))
        if len(fs) < 8:
            raise H.Abort('the sweep %s MHz has only %d points clear of the excluded bands (tone and image) and '
                          'the Nyquist edges: give another --sweep' % (self.args.sweep, len(fs)))
        z = np.array([tone(b, self.ref, self.ro, f, self.gain, 10).mean() for f in fs])
        lev = 20 * np.log10(np.abs(z) + 1e-9)
        res.store('sweep_MHz', fs)
        res.store('sweep_level_dB', lev)
        res.store('sweep_phase_deg', np.degrees(np.angle(z)))
        base = np.array([np.median(lev[max(0, i - 3):i + 4]) for i in range(len(lev))])
        top = np.percentile(lev, 90)
        good = (lev >= top - 6) & (np.abs(lev - base) < 1.0)
        good &= np.r_[False, good[:-1]] & np.r_[good[1:], False]
        cands = fs[good]
        res.measure('sweep: candidate frequencies', len(cands))
        if not len(cands):
            raise PathUnfit('no flat, strong stretch in the sweep %s MHz: give --fridge-freq or another --sweep'
                            % self.args.sweep)
        order = np.argsort(np.abs(cands - np.median(cands)))
        for f in cands[order][:6]:
            ok, span_db, resid = self.flat_check(f)
            if ok:
                self.flat_check(f, required=True)

                def draw(ax, fs=fs, lev=lev, f=f):
                    ax.plot(fs, lev, '.-')
                    ax.axvline(f, color='r', label='test frequency %.1f MHz' % f)
                    ax.set_xlabel('MHz')
                    ax.set_ylabel('path level, dB (arbitrary)')
                    ax.legend()
                res.plot(draw)
                res.measure('path: chosen frequency', float(f), 'MHz')
                return float(f)
        raise PathUnfit('none of the six best sweep points is flat within 10 MHz: give --fridge-freq')

    def find_delay(self, f0):
        b = self.board
        cfg = b.cfg
        ts = 1e3 / cfg['readouts'][self.ro]['f_output']
        prog = tone_program(b.soc, self.ref, self.ro, f0, self.gain, 0.2, 0.3, 0.1, 3.0, 10)
        d = np.asarray(b.acquire_decimated(prog)[0], dtype=float)
        if d.ndim == 2:
            d = d[None]
        zm = H.iq(d).mean(axis=0)
        edge_ns = H.rising_edge(zm, ts)
        if not np.isfinite(edge_ns):
            raise PathUnfit('no pulse edge found in a 3 us window: the path delay is longer, or no signal')
        delay = (0.1 + edge_ns * 1e-3) - 0.2
        self.res.measure('path: delay generator -> readout', delay * 1e3, 'ns')
        self.res.store('delay_trace_abs', np.abs(zm))
        return float(delay)

    def compression(self, f0):
        """The highest drive, from --drive-gain down in 6 dB steps, at which -6 dB and +6 dB steps of the drive
        give -6 and +6 dB at the readout (the receive chain compresses before the card at high drive). The
        tests then use that drive; only if none passes down to gain 0.01 is the path unfit."""
        b, res = self.board, self.res
        g = self.gain
        tried = []
        while True:
            amps = {}
            clear_flags(b.soc)
            for k in (0.5, 1.0, 2.0, 1.0):
                amps.setdefault(k, []).append(abs(tone(b, self.ref, self.ro, f0, k * g, 40, self.delay_us).mean()))
            check_flags(b, self.adc, 'during the compression check')
            a = {k: float(np.mean(v)) for k, v in amps.items()}
            up = float(20 * np.log10(a[2.0] / a[1.0]))
            low = float(20 * np.log10(a[1.0] / a[0.5]))
            drift = float(20 * np.log10(amps[1.0][1] / amps[1.0][0]))
            ok = abs(up - 6.02) <= 0.3 and abs(low - 6.02) <= 0.3
            tried.append({'gain': g, 'chip_dbm': chip_dbm(self.site, self.args, g), 'up_dB': up, 'down_dB': low,
                          'drift_dB': drift, 'linear': ok})
            if ok or g / 2 < 0.01:
                break
            g = g / 2
        res.measure('path: compression search (gain, +6 dB step, -6 dB step)', tried)
        res.check('path: a drive with +/-6 dB steps linear within 0.3 dB (not compressed)', ok,
                  ['gain %.4g: %+.2f / %+.2f dB' % (t['gain'], t['up_dB'], t['down_dB']) for t in tried],
                  '6.02 +/- 0.3 dB at some gain >= 0.01')
        if not ok:
            raise PathUnfit('the receive chain is not linear at any drive from %.4g down to %.4g: raise --rfin-att '
                            'or check the room-temperature amplifiers' % (self.gain, g))
        if g != self.gain:
            res.note('compression: the drive was lowered from %.4g to %.4g (the highest that passes)'
                     % (self.gain, g))
        res.measure('path: drive used (highest linear)', g)
        res.measure('path: drive used, estimated at the chip', chip_dbm(self.site, self.args, g), 'dBm')
        self.gain = g
        b.gain_cap = min(b.gain_cap, 2 * g) if b.gain_cap else 2 * g


def maybe_fridge(board, args, res, gens, ro, ref_gen):
    """For --path fridge: set the box up and measure the path; None for a loopback cable."""
    if getattr(args, 'path', 'loopback') != 'fridge':
        return None
    fp = FridgePath(board, args, res, gens, ro, ref_gen)
    fp.open()
    return fp.measure()


def plan_gains(plan):
    """Every gain a program declares (its plan); used by the harness to enforce the drive cap."""
    out = []
    if 'gain' in plan and plan['gain'] is not None:
        out.append(abs(float(plan['gain'])))
    for seg in plan.get('segments', []):
        out.append(abs(float(seg[2])))
    if 'gains' in plan:
        out += [abs(float(x)) for x in plan['gains']]
    return out
