"""A stand-in for a ZCU216 running one of the lab images, for --dry-run and the offline tests.

FakeSoc is a QickConfig built from mock/soccfg_<image>.json, so the test programs compile exactly as
they would against the board. Methods that program code calls on a QickSoc either produce simulated data
(get_decimated, get_accumulated, poll_data, get_tproc_counter, read_mem, the tProc flag register) or are
recorded in .calls; the offline tests check that every recorded name exists on the real QickSoc, so a
misspelt call cannot hide here.

The simulated physics is deliberately simple and is not evidence about the hardware: a loopback with a
fixed delay and gain, white noise, the generator B delayed by its documented 2 clocks, the output floor of
B9, the tProc flags the notes predict. Scenarios (--fake NAME, combined with '+') break one thing each so
the offline tests can check that the scripts report FAIL when they should.

For a QICK box (scenarios 'box' and 'fridge') FakeBox models the RF board's cards at the level of the SPI
bytes the library's drivers send: card IDs and expander pins (MCP23S08), filters (ADMV8818), attenuators
(PE43705), the bias DACs (DAC11001), the card-select GPIO and the bias switch. The box persists in
<out>/fake_box.json between the scripts of one dry-run session, and a lab-image FakeSoc reaches it only
while its rfb_gate is open. In 'fridge' the loopback becomes a feedline with resonators whose level
follows the card settings.
"""
import json
import math
import os
import types

import numpy as np

from qick import QickConfig
from qick.helpers import tproc_queue_overflows, tproc_queue_overflow_message, tproc_late_dispatches, \
    tproc_first_late, tproc_late_message

HERE = os.path.dirname(os.path.abspath(__file__))

LOOP_US = 0.150            # DAC -> ADC loopback, us
AMP = 6000.0               # readout units per unit gain at the ADC
NOISE = 47.0               # per I/Q component per decimated sample
FLOOR_SNR = 75.0           # B9 floor, gain-register units (decoder max SNR)
FLOOR_LIN = 4.0            # assumed floor with the max-linearity decoder (scenario 'good')
# t12 (zero crossing): the DAC as a static mid-scale step of DELTA 16-bit units between code -1 and 0,
# y = x + DELTA/2 sign(x), which puts 2*DELTA/pi on a tone's fundamental: the B9 floor. Scenario
# 'glitch' replaces it by an impulse of fixed area at every zero crossing (a floor growing with
# frequency); 'adcside' moves the floor to the ADC (it follows the ADC level, not the DAC code).
DELTA_SNR = FLOOR_SNR * math.pi / 2
DELTA_LIN = FLOOR_LIN * math.pi / 2
GLITCH = 0.08              # 'glitch': fundamental per crossing, 16-bit units per MHz of tone
# 'lowbits': the RF-DAC keeps the top 14 bits (floor) and each of its low binary bits j is off by a
# complex weight dw_j (light and lagging): v = 4 c + sum_j dw_j b_j. The error sits at every binary carry
# and grows with the number of bits that flip; for tones around 0 it plateaus while only codes -1/0
# occur (registers 1-4), changes at 5 and decays with amplitude at a fixed angle. Synthetic values
# (slab/sim/dac_zero_crossing/code_model.py fits this form).
LOWBITS_ROT_DEG = -50.0
LOWBITS_DW = [-9.0] * 8                                          # bits 0-7 each 9 units light: 72 together
FB_LATENCY_NS = 80.0

# every QickSoc method name a script reached through the recorder (checked against the real class offline)
RECORDED = set()

SCENARIOS = {
    'good': 'everything as the notes predict',
    'wrong_uid': 'the firmware UID is not the manifest\'s',
    'no_flags': 'the tProc never sets a flag',
    'stale_bug': 'a stopped program leaves a stale queue entry (no held-push fix)',
    'sgb_no_delay': 'generator B has v6\'s latency (no +2 clocks)',
    'sgb_half': 'generator B is 6 dB low',
    'box': 'a QICK box: presence lines high',
    'gate_broken': 'the RF-board gate enables without a box',
    'b11_absent': 'the tProc survives a DAC-tile rate change on r31',
    'stuck': 'the tProc never runs',
    'slow_streamer': 'the streamer overflows at 1 us',
    'fridge': 'a QICK box with RF cards as in the README, the test path through a cryostat feedline with resonators',
    'bias': 'bias output 3 is set to 0.25 V (box or fridge)',
    'compressed': 'the receive chain compresses at a lower drive than usual (fridge)',
    'notflat': 'resonances 4 MHz apart across the whole band: no clean frequency (fridge)',
    'server': 'the measurement server\'s systemd unit is active (box_session)',
    'others': 'another process using qick is running (box_session)',
    'glitch': 't12: the floor is a fixed impulse at each zero crossing (grows with frequency), not a static step',
    'adcside': 't12: the floor comes from the ADC side (follows the ADC input level), not the DAC',
    'lowbits': 't12: truncation to 14 bits plus light, lagging low binary bits (error at every carry)',
}
# scenarios combine with '+', e.g. 'fridge+sgb_no_delay'


# ------------------------------------------------------------------------------------------------ QICK box

FRIDGE_US = 0.430          # RF Out -> feedline -> RF In, us
FRIDGE_AMP = 4000.0        # readout units per unit gain at the operating point (RF Out 6+0, RF In 30, DSA 20)
KNEE = 0.35               # receive chain (room-temperature amplifiers) compresses above this gain at 6+0 dB
KNEE_COMPRESSED = 0.12    # scenario 'compressed'
KNEE_CARD = 0.004         # RF In attenuation below 28 dB: the card itself compresses
RESONATORS = [5807.3, 6012.5, 6150.2, 6333.9, 6480.1, 6702.7, 6855.0, 7040.4, 7311.8, 7802.3]
BOX_LAYOUT = {'dac': {0: 3, 1: 1, 2: 3, 3: 15}, 'adc': {0: 2, 1: 15, 2: 2, 3: 2}}   # card IDs per slot (15: empty)
ZERO_V = (1 << 19) << 4    # DAC11001 register for 0 V


class FakeBox:
    """The RF board's chips, addressed by the bytes the library's drivers send."""

    def __init__(self, flags=()):
        self.ids = {k: dict(v) for k, v in BOX_LAYOUT.items()}
        self.out = {}          # (side, slot) -> expander output nibble
        self.iodir = {}
        self.filt = {}         # (side, slot, ch) -> [config_a, sw, filter]
        self.att = {}          # (side, slot, address) -> dB
        self.bias = [ZERO_V] * 8
        self.dsa = {'20': 20.0, '22': 20.0, '10': 20.0}
        self.bias_writes = []
        self.switch_writes = []
        self.selected = None
        self._pending = None
        for side in ('dac', 'adc'):
            for slot, cid in self.ids[side].items():
                if cid == 15:
                    continue
                self.iodir[(side, slot)] = 0xF0
                # the measurement's state: RF In amplifiers on, RF Out rails on
                self.out[(side, slot)] = 0b11 if cid in (2, 3) else 0
                if cid in (2, 3):
                    n = 4 if side == 'dac' else 2
                    for ch in range(n):
                        self.filt[(side, slot, ch)] = [0x3C, 0xD0, 0xA0] if side == 'adc' else [0x3C, 0xC0, 0x00]
                        for st in ((0, 1) if side == 'dac' else (0,)):
                            self.att[(side, slot, 2 * ch + st if side == 'dac' else ch)] = 10.0
        if 'bias' in flags:
            self.bias[3] = int(round((0.25 + 10) / 20 * 2 ** 20)) << 4

    # persistence between the scripts of one dry-run session
    KEYS = ('out', 'iodir', 'filt', 'att')

    def save(self, out_dir):
        doc = {k: {repr(kk): vv for kk, vv in getattr(self, k).items()} for k in self.KEYS}
        doc.update(bias=self.bias, dsa=self.dsa, bias_writes=self.bias_writes, switch_writes=self.switch_writes)
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, 'fake_box.json'), 'w') as f:
            json.dump(doc, f)

    @classmethod
    def load(cls, out_dir, flags=()):
        b = cls(flags)
        path = os.path.join(out_dir, 'fake_box.json') if out_dir else None
        if path and os.path.exists(path):
            import ast
            with open(path) as f:
                doc = json.load(f)
            for k in cls.KEYS:
                setattr(b, k, {ast.literal_eval(kk): vv for kk, vv in doc[k].items()})
            b.bias, b.dsa = doc['bias'], doc['dsa']
            b.bias_writes, b.switch_writes = doc['bias_writes'], doc['switch_writes']
        return b

    def card(self):
        if self.selected is None:
            return None, None, 15
        side = 'dac' if self.selected < 4 else 'adc'
        slot = self.selected % 4
        return side, slot, self.ids[side][slot]


class FakeSpiIP:
    """axi_quad_spi as qick.drivers.hardware.spi uses it."""

    def __init__(self, kind, box, reach):
        self.kind, self.box, self.reach = kind, box, reach
        self.SPI_SSR = 0
        self.configs = []

    def config(self, lsb='lsb', msttran='enable', ssmode='ssr', rxfifo='rst', txfifo='rst', cpha='', cpol='high',
               mst='master', en='enable', loopback='no'):
        self.configs.append({'lsb': lsb, 'cpha': cpha})

    def en_level(self, nch=4, chlist=[0], en_l='high'):
        v = 0
        for c in chlist:
            v |= 1 << c
        return v if en_l == 'high' else (2 ** nch - 1) & ~v

    def send_receive_m(self, data, ch_en, cs_t='pulse'):
        data = bytes(data)
        if not self.reach():
            return bytes(len(data))                       # nothing reaches the box: SDO reads low
        return getattr(self, '_' + self.kind)(data, ch_en)

    def _filter(self, data, ch_en):
        b = self.box
        side, slot, cid = b.card()
        if cid == 15:
            return bytes([0xFF] * len(data))
        from bt_box import EXPANDER_CS
        if ch_en == EXPANDER_CS[side]:                    # MCP23S08: opcode, register, value
            op, reg, val = data
            if op == 0x41:
                v = {0x00: b.iodir[(side, slot)], 0x09: (cid << 4) | b.out[(side, slot)]}.get(reg, 0)
                return bytes([0, 0, v])
            if reg == 0x09:
                b.out[(side, slot)] = val & 0xF & ~b.iodir[(side, slot)]
            elif reg == 0x00:
                b.iodir[(side, slot)] = val
            return bytes(3)
        key = (side, slot, ch_en)
        if key not in b.filt:
            return bytes(len(data))
        f = b.filt[key]
        addr = ((data[0] & 0x7F) << 8) | data[1]
        if data[0] & 0x80:
            sdo = f[0] == 0x3C
            v = {0x000: f[0], 0x004: 0x18, 0x005: 0x88, 0x020: f[1], 0x021: f[2]}.get(addr, 0)
            return bytes([0, 0, v if sdo else 0])
        idx = {0x000: 0, 0x020: 1, 0x021: 2}.get(addr)
        if idx is not None:
            f[idx] = data[2]
        return bytes(3)

    def _attn(self, data, ch_en):
        b = self.box
        side, slot, cid = b.card()
        if cid in (2, 3):
            reg, address = data
            b.att[(side, slot, address)] = reg * 0.25
        return bytes(len(data))

    def _bias(self, data, ch_en):
        b = self.box
        val = int.from_bytes(data[:3], 'little')
        cmd = data[3]
        if self._pending_read is not None:
            reg, self._pending_read = self._pending_read, None
            v = b.bias[ch_en] if reg == 0x01 else 0
            out = v.to_bytes(3, 'little') + bytes(1)
        else:
            out = bytes(4)
        if cmd & 0x80:
            self._pending_read = cmd & 0x7F
        elif cmd & 0x7F:
            b.bias_writes.append([ch_en, cmd & 0x7F, val])
            if cmd & 0x7F == 0x01:
                b.bias[ch_en] = val
        return out

    _pending_read = None


class FakeChannel:
    def __init__(self, fn):
        self.fn = fn

    def write(self, val, mask):
        self.fn(val, mask)


class FakeGpioIP:
    def __init__(self, fn):
        self.channel1 = FakeChannel(fn)


def fake_rfb_control(box, reach):
    def sel(val, mask):
        box.selected = (val & 7) if (val & 8) and reach() else None

    def sw(val, mask):
        box.switch_writes.append(val)
    return types.SimpleNamespace(brd_sel_gpio=FakeGpioIP(sel), attn_spi=FakeSpiIP('attn', box, reach),
                                 filter_spi=FakeSpiIP('filter', box, reach), bias_spi=FakeSpiIP('bias', box, reach),
                                 bias_gpio=FakeGpioIP(sw))


def s21(f, flags):
    res = RESONATORS if 'notflat' not in flags else list(np.arange(5000.0, 9000.0, 4.0))
    z = 1.0 + 0j
    for fr in res:
        z *= 1 - 0.9 / (1 + 2j * (f - fr) / 1.5)
    return z * 10 ** (-(f - 6000.0) / 1000.0 / 20)


class FakeStockSoc:
    """The stock rfbv2 image as box_session sees it with download=False: no fw_uid, no gate; the RF
    board's buses reach the box directly."""

    def __init__(self, out_dir, scenario='box'):
        self.flags = set(scenario.split('+'))
        self.out_dir = out_dir
        self.box = FakeBox.load(out_dir, self.flags)
        with open(os.path.join(HERE, 'mock', 'soccfg_r31.json')) as f:
            self._cfg = json.load(f)
        self.rfb_control = fake_rfb_control(self.box, lambda: True)
        self.rf = FakeRf(self)
        self.calls = []

    def __getitem__(self, k):
        return self._cfg[k]

    def get_cfg(self):
        return self._cfg

    def clear_interrupts(self, max_attempts=5, error_on_interrupt=False, error_on_persist=True, warn=True):
        self.calls.append('clear_interrupts')
        return True

    def fake_adc_flags(self, adc):
        return 0

    def fake_save_box(self):
        self.box.save(self.out_dir)

    def fake_load(self):
        """A download of the stock image: the RF-ADC attenuators go to 0 dB."""
        for k in self.box.dsa:
            self.box.dsa[k] = 0.0


class FakeGpio:
    def __init__(self, values):
        self.values = dict(values)
        self.writes = []

    def read(self, offset):
        return self.values.get(offset, 0)

    def write(self, offset, value):
        self.writes.append((offset, value))
        self.values[offset] = value


class FakeGateGpio(FakeGpio):
    def __init__(self, present, broken=False):
        super().__init__({})
        self.present = present
        self.broken = broken
        self.ctrl = 0

    def read(self, offset):
        if offset == 0x0:
            return self.ctrl
        en = (self.ctrl & 1) and (self.present or (self.ctrl & 2) or self.broken)
        return (0b111 if self.present else 0) | (8 if en else 0)

    def write(self, offset, value):
        self.writes.append((offset, value))
        if offset == 0x0:
            self.ctrl = value & 3


class FakeTproc:
    def __init__(self, soc):
        self.soc = soc
        self.tproc_cfg = 0
        self.reg9 = 9
        self.calls = []

    @property
    def queue_flags(self):
        return self.reg9

    def stop(self):
        self.calls.append('stop')
        if self.soc._running:            # program A of t02 stopped while running
            self.soc._a_stopped = True
        self.soc._running = False

    def start(self):
        self.calls.append('start')

    def reset(self):
        self.calls.append('reset')

    def get_start_src(self):
        return 'external' if self.tproc_cfg & (1 << 10) else 'internal'


class FakeDacBlock:
    def __init__(self):
        self.DecoderMode = 1
        self.OutputCurr = 20000
        self.DataPathMode = 4
        self.InvSincFIR = 0
        self.NyquistZone = 1
        self.InterpolationFactor = 1
        self.MixerSettings = {'MixerType': 0, 'Freq': 0.0}


class FakeRf:
    def __init__(self, soc):
        self.soc = soc
        self.blocks = {}
        self.calls = []
        self.orig = {k: {t: d['fs'] for t, d in soc['rf']['tiles'][k].items()} for k in ('dac', 'adc')}

    def clocks_locked(self):
        return {k: {int(t): True for t in self.soc['rf']['tiles'][k]} for k in ('dac', 'adc')}

    def tile_states(self):
        return {k: {int(t): 15 for t in self.soc['rf']['tiles'][k]} for k in ('dac', 'adc')}

    def configure_sample_rates(self, dac_sample_rates=None, adc_sample_rates=None):
        self.calls.append(('configure_sample_rates', dac_sample_rates, adc_sample_rates))
        for kind, rates in (('dac', dac_sample_rates), ('adc', adc_sample_rates)):
            for t, fs in (rates or {}).items():
                tiles = self.soc['rf']['tiles'][kind]
                key = t if t in tiles else str(t)
                if fs > self.orig[kind][key] + 1e-6:
                    raise RuntimeError('sample rate can only be lowered')
                tiles[key]['fs'] = fs
        img = self.soc.alias
        if dac_sample_rates and img in ('r31', 'sgb') and any(int(t) in (1, 2, 3) for t in dac_sample_rates) \
                and 'b11_absent' not in self.soc.flags:
            changed = any(abs(fs - self.orig['dac'][str(t) if str(t) in self.orig['dac'] else t]) > 1e-6
                          for t, fs in dac_sample_rates.items())
            if changed:
                self.soc._stuck = True

    def _get_block(self, blocktype, blockname):
        return self.blocks.setdefault((blocktype, blockname), FakeDacBlock())

    def get_dac_curr(self, blockname):
        return 20000

    def get_nyquist(self, blockname, blocktype='dac'):
        return 1

    def get_mixer_freq(self, blockname, blocktype='dac'):
        return 0.0

    def _dsa(self):
        box = getattr(self.soc, 'box', None)
        return box.dsa if box is not None else self.blocks.setdefault('dsa', {})

    def get_adc_attenuator(self, blockname):
        return float(self._dsa().get(blockname, 0.0))

    def set_adc_attenuator(self, blockname, attenuation):
        self._dsa()[blockname] = float(np.round(attenuation))


class FakeSoc(QickConfig):
    TPROC_VERSION = 2

    def __init__(self, cfg_path, alias, scenario='good', reload_index=0, out_dir=None):
        flags = set(scenario.split('+'))
        for fl in flags:
            if fl not in SCENARIOS:
                raise ValueError('unknown fake scenario %r; known: %s' % (fl, ', '.join(SCENARIOS)))
        with open(cfg_path) as f:
            cfg = json.load(f)
        import qick
        cfg['sw_version'] = qick.__version__        # no version-mismatch warning
        super().__init__(cfg)
        self.cfg_path = cfg_path
        self.alias = alias
        self.scenario = scenario
        self.flags = flags
        self.out_dir = out_dir
        self.reload_index = reload_index
        from bt_harness import manifest_entry
        uid = int(manifest_entry(alias)['uid'], 16)
        if scenario == 'wrong_uid':
            uid ^= 0x1
        self.fw_uid_gpio = FakeGpio({0x0: uid, 0x8: 1})
        present = bool(flags & {'box', 'fridge'})
        self.rfb_gate_gpio = FakeGateGpio(present=present, broken='gate_broken' in flags)
        self.box = None
        if present:
            # a load: the gate is closed (outputs high-impedance) and the RF-ADC attenuators read 0 dB
            self.box = FakeBox.load(out_dir, flags)
            for k in self.box.dsa:
                self.box.dsa[k] = 0.0
            self.rfb_control = fake_rfb_control(self.box, self.fake_bus_open)
        self.tproc = FakeTproc(self)
        self.rf = FakeRf(self)
        self.calls = []
        self.rng = np.random.default_rng(1234 + reload_index)
        self._prog = None
        self._plan = {}
        self._running = False
        self._a_stopped = False
        self._stale = False
        self._stuck = scenario == 'stuck'
        self._dmem = {}
        self._stream = None
        self._bias = {}
        self._zc = {}                    # DAC blockname -> stage settings (images with the stage)
        self._qmc = {}

    @classmethod
    def for_image(cls, alias, scenario='good', reload_index=0, out_dir=None):
        return cls(os.path.join(HERE, 'mock', 'soccfg_%s.json' % alias), alias, scenario, reload_index, out_dir)

    def fake_reload(self):
        if self.box is not None:
            self.box.save(self.out_dir)
        return FakeSoc(self.cfg_path, self.alias, self.scenario, self.reload_index + 1, self.out_dir)

    def fake_bus_open(self):
        return bool(self.rfb_gate_gpio.ctrl & 1) and self.rfb_gate_gpio.present

    def fake_save_box(self):
        if self.box is not None and self.out_dir:
            self.box.save(self.out_dir)

    def clear_interrupts(self, max_attempts=5, error_on_interrupt=False, error_on_persist=True, warn=True):
        self.calls.append('clear_interrupts')
        return True

    def fake_adc_flags(self, adc):
        """Over range while an RF In amplifier feeding this ADC is on with the RF-ADC attenuator below 3 dB."""
        if self.box is None:
            return 0
        t, b = int(adc[0]), int(adc[1])
        slot, ch = 2 * (t - 1) + b // 2, b % 2
        amp = (self.box.out.get(('adc', slot), 0) >> ch) & 1
        return 0x08000000 if amp and self.box.dsa.get(adc, 0) < 3 else 0

    def fake_rfb(self):
        self.calls.append('RFQickSoc216V1')
        return self

    def fake_answer(self, text):
        t = text.lower()
        if 'delay' in t:
            return 3.34
        if 'amplitude ratio' in t:
            return 0.1
        if 'tone power' in t:
            return -10.0
        if 'rise time' in t:
            return 120.0
        if '[code ' in t:
            # t12 DC levels: 10 uV per 16-bit unit through the static-step model of generator 1's DAC
            code = float(t.split('[code ')[1].split(']')[0])
            return 0.01 * float(self._dac_static(np.array([code]), 1)[0])
        if 'zero crossing on the scope' in t:
            return 0.01 * self._delta(1)
        return 0.0

    # ---------------------------------------------------------------- recorder
    def __getattr__(self, name):
        if name.startswith('_'):
            raise AttributeError(name)

        def recorder(*args, **kwargs):
            self.calls.append(name)
            RECORDED.add(name)
        return recorder

    def fake_program(self, prog):
        self._prog = prog
        self._plan = dict(prog.cfg.get('plan', {}))

    # ---------------------------------------------------------------- tProc
    def start_src(self, src):
        self.calls.append('start_src')
        self.tproc.tproc_cfg = (self.tproc.tproc_cfg | (1 << 10)) if src == 'external' else \
            (self.tproc.tproc_cfg & ~(1 << 10))

    def stop_tproc(self, lazy=False):
        self.calls.append('stop_tproc')
        self.tproc.stop()

    def clear_tproc_counter(self, addr):
        self.calls.append('clear_tproc_counter')

    def start_tproc(self):
        self.calls.append('start_tproc')
        if self._plan.get('case') == 'stale_A':
            self._running = True
        else:
            # a program after a stopped A: the stale entry survives only without the held-push fix
            if 'stale_bug' in self.flags and self._a_stopped:
                self._stale = True
            self._a_stopped = False
            self._running = False
        self.tproc.reg9 = self._flags()
        if self._plan.get('kind') == 'feedback':
            p = self._plan
            stale = p['d_us'] * 1e3 < FB_LATENCY_NS
            v = 20000 if stale else 30
            self._dmem[p['addr']] = v
            self._dmem[p['addr'] + 1] = (-v) % 2 ** 32

    def _flags(self):
        p = self._plan
        case = p.get('case')
        if 'no_flags' in self.flags or p.get('kind') != 'flags':
            return 9
        port = self['readouts'][p.get('ro', 0)]['trigger_port']
        late = 9 | (1 << 11) | (1 << 23) | (port << 16)
        if case in ('out_of_order', 'library', 'too_close'):
            return late
        if case == 'spacing':
            return late if p['spacing'] < 0.05 else 9
        if case == 'stale_B':
            stale, self._stale = self._stale, False
            return late if stale else 9
        if case == 'nopause':
            return (9 | (1 << 8)) if self.tproc.tproc_cfg & (1 << 11) else 9
        return 9

    def get_tproc_counter(self, addr):
        if self._stuck or self._prog is None:
            return 0
        return int(np.prod(self._prog.loop_dims))

    def check_tproc_queues(self):
        reg = self.tproc.reg9
        names = tproc_queue_overflows(reg)
        if names:
            raise RuntimeError(tproc_queue_overflow_message(names))
        late = tproc_late_dispatches(reg)
        if late:
            raise RuntimeError(tproc_late_message(late, tproc_first_late(reg)))

    def read_mem(self, length, mem_sel='dmem', addr=0):
        return np.array([self._dmem.get(addr + i, 0) for i in range(length)], dtype=np.uint32)

    # ---------------------------------------------------------------- readout data
    def _gen_delay_us(self, g):
        gcfg = self['gens'][g]
        if gcfg['type'] == 'axis_sg_b_v1' and 'sgb_no_delay' not in self.flags:
            return gcfg.get('latency_vs_v6', 2) / gcfg['f_fabric']
        return 0.0

    def _gen_amp(self, g):
        if self['gens'][g]['type'] == 'axis_sg_b_v1' and 'sgb_half' in self.flags:
            return AMP / 2
        return AMP

    def _effective_gain(self, p, g):
        greg = p.get('greg')
        if greg is None:
            return 1.0
        if greg == 0:
            return 0.0
        mode = self.rf._get_block('dac', self['gens'][g]['dac']).DecoderMode
        floor = FLOOR_LIN if mode == 2 else FLOOR_SNR
        return (greg + floor * math.exp(-greg / 40.0)) / greg

    def _window(self, ch, nsamp, shot, with_noise=True):
        """Complex samples of one readout window of the current plan."""
        p = self._plan
        ro = self['readouts'][ch]
        ts = 1.0 / ro['f_output']
        kind = p.get('kind')
        if with_noise:
            noise = self.rng.normal(0, NOISE, nsamp) + 1j * self.rng.normal(0, NOISE, nsamp)
        else:
            noise = np.zeros(nsamp, complex)
        if kind not in ('loopback',):
            if kind == 'noise' and self.alias == 'intclk':
                # an interleaving spur at fs/4 when it falls in the band
                f_sp = ro['fs'] / 4 - p['freq']
                if abs(f_sp) < 0.4 * ro['f_output']:
                    noise = noise + 300 * np.exp(2j * np.pi * f_sp * np.arange(nsamp) * ts)
            return noise
        g = p['gen']
        f = p['freq']
        fridge = 'fridge' in self.flags
        d = (FRIDGE_US if fridge else LOOP_US) + self._gen_delay_us(g)
        t_win0 = math.ceil(p['trig_t'] / ts - 1e-9) * ts
        t = t_win0 + np.arange(nsamp) * ts
        env = np.zeros(nsamp)
        busy_until = -1e9
        for (t0, length, gain) in p['segments']:
            start = max(t0, busy_until)              # generator queue: back to back
            busy_until = start + length
            a, b = start + d, start + length + d
            frac = np.clip((np.minimum(t + ts, b) - np.maximum(t, a)) / ts, 0, 1)
            shape = frac
            if p.get('shape') == 'gauss':
                c = 0.5 * (a + b)
                shape = frac * np.exp(-0.5 * ((t + ts / 2 - c) / p['sigma']) ** 2)
            env = env + gain * shape
        phase = -2 * np.pi * f * d + 0.3 * g
        if not p.get('reset_gen', True):
            phase += 0.7                  # phase from program start; 'good': the same after every load
        amp = self._gen_amp(g) * self._effective_gain(p, g)
        if 'sig' in p and p['sig']['kind'] == 'wave':
            # a DC-coupled readback of a commanded level x(t) (16-bit units), at baseband
            x = np.interp(t - p['sig']['t0'] - d, p['sig']['t'], p['sig']['x'], left=0.0, right=0.0)
            y = self._dac_static(x, g)
            return AMP * y / self['gens'][g]['maxv'] + noise
        if 'sig' in p:
            amp = amp * self._zc_resp(p, g) / self['gens'][g]['maxv']
        if fridge:
            lin, sat = self._fridge_gain(g, ch, f)
            sig = lin * (amp / AMP) * env * np.exp(1j * phase)
            sig = sig / (1 + (np.abs(sig) / sat) ** 6) ** (1 / 6.0)
            return sig + noise
        return amp * env * np.exp(1j * phase) + noise

    def _fridge_gain(self, g, ro_ch, f):
        """Complex path gain (readout units per unit generator gain) and the saturation level, from the
        card settings in the fake box."""
        b = self.box
        t, k = [int(x) for x in self['gens'][g]['dac']]
        rail = (b.out.get(('dac', t), 0) >> ((k + 1) % 2)) & 1
        att = b.att.get(('dac', t, 2 * k), 31.75) + b.att.get(('dac', t, 2 * k + 1), 31.75)
        adc = self['readouts'][ro_ch]['adc']
        at, ab = int(adc[0]), int(adc[1])
        rs, rc = 2 * (at - 1) + ab // 2, ab % 2
        amp = (b.out.get(('adc', rs), 0) >> rc) & 1
        rfin = b.att.get(('adc', rs, rc), 31.75)
        dsa = b.dsa.get(adc, 0.0)
        if not (rail and amp):
            return 0.0, 1e9
        after = 10 ** (-(rfin - 30) / 20) * 10 ** (-(dsa - 20) / 20)      # gain after the compression point
        lin = FRIDGE_AMP * 10 ** (-(att - 6) / 20) * after
        knee = KNEE_CARD if rfin < 28 else KNEE_COMPRESSED if 'compressed' in self.flags else KNEE
        return lin * s21(f, self.flags), FRIDGE_AMP * knee * after

    def _shots(self):
        return int(np.prod(self._prog.loop_dims)) if self._prog is not None else 1

    def _wgt(self, ch):
        """Gain of a weighted buffer running the library's default weights (the firmware returns
        floor(gain * x)), or None (plain buffer or declared weights: data as is)."""
        if not self['readouts'][ch].get('has_weights') or self._prog.ro_chs[ch].get('weights') is not None:
            return None
        return (2**15 - 2) / 2**16

    def get_decimated(self, ch, address=0, length=None):
        rocfg = self._prog.ro_chs[ch]
        n = rocfg['length']
        nshots = length // n
        z = np.concatenate([self._window(ch, n, s) for s in range(nshots)])
        g = self._wgt(ch)
        if g is not None:
            z = g * z
            return np.stack([np.floor(z.real), np.floor(z.imag)], -1).astype(np.int32)
        return np.stack([z.real, z.imag], -1).round().astype(np.int32)

    def _acc(self, ch, nshots):
        rocfg = self._prog.ro_chs[ch]
        n = rocfg['length']
        sig = self._window(ch, n, 0, with_noise=False).sum() if self._plan.get('kind') == 'loopback' else 0
        sd = NOISE * math.sqrt(n)
        z = sig + self.rng.normal(0, sd, nshots) + 1j * self.rng.normal(0, sd, nshots)
        g = self._wgt(ch)
        if g is not None:
            z = g * z - (1 - 2 / 2**16) / 2 * n * (1 + 1j)      # sum of n floors
        return np.stack([z.real, z.imag], -1).round().astype(np.int64)

    def get_accumulated(self, ch, address=0, length=None):
        return self._acc(ch, length)

    def start_readout(self, total_shots, counter_addr=1, ch_list=None, reads_per_shot=1, stride=None):
        self.calls.append('start_readout')
        self._stream = {'total': total_shots, 'ch_list': ch_list, 'reads': reads_per_shot}

    def poll_data(self, totaltime=0.1, timeout=None):
        s = self._stream
        if s is None:
            return []
        self._stream = None
        period = self._plan.get('period')
        limit = 1.5 if 'slow_streamer' in self.flags else 0.5
        if period is not None and period < limit:
            try:
                raise RuntimeError('Overflowed the averages buffer (fake)')
            except RuntimeError as e:
                raise RuntimeError('exception in readout loop') from e
        stride = max(1, int(0.1 * self['readouts'][s['ch_list'][0]]['avg_maxlen'] / max(s['reads'])))
        out = []
        done = 0
        i = 0
        while done < s['total']:
            n = min(stride, s['total'] - done)
            data = [self._acc(ch, n * r) for ch, r in zip(s['ch_list'], s['reads'])]
            i += 1
            done += n
            out.append((n, (data, (i * 0.5e-3, done, 0, n))))
        return out

    # ---------------------------------------------------------------- t12: the DAC around code 0
    def _delta(self, g):
        if 'glitch' in self.flags or 'adcside' in self.flags or 'lowbits' in self.flags:
            return 0.0
        mode = self.rf._get_block('dac', self['gens'][g]['dac']).DecoderMode
        return DELTA_LIN if mode == 2 else DELTA_SNR

    def _dac_static(self, x, g):
        return x + 0.5 * self._delta(g) * np.where(x >= 0, 1.0, -1.0)

    def _dither(self, st, n):
        k = st['dither_bits']
        if not k:
            return 0.0
        D = 2 ** k
        u = self.rng.integers(0, D, n + 1).astype(float)
        v = self.rng.integers(0, D, n).astype(float)
        shape = st['dither_shape']
        if shape == 'rpdf':
            return 2 * u[1:] - (D - 1)
        if shape == 'tpdf':
            return u[1:] - v
        if shape == 'tpdf_hp':
            return u[1:] - u[:-1]
        return u[1:] + u[:-1] - (D - 1)

    def _zc_resp(self, p, g):
        """Complex amplitude (16-bit units) at the readout frequency of what the DAC puts out for the
        plan's digital signal, through the stage (offset, dither, raw codes) and the DAC model."""
        gcfg = self['gens'][g]
        fs = gcfg['fs']
        n = np.arange(8192)
        sig = p['sig']
        st = self._zc.get(gcfg['dac'])
        if st and st['raw'] == 'sign':
            x = np.zeros(n.size)
            for (fd, reg, ph) in sig['tones']:
                x += reg * np.cos(2 * np.pi * fd * n / fs + np.radians(ph))
            on = np.any([reg != 0 for (_, reg, _) in sig['tones']])
            x = np.where(x >= 0, st['c1'], st['c0']).astype(float) if (on or not st['raw_gate']) else x
        elif st and st['raw'] == 'square':
            per = st['period'] * gcfg['samps_per_clk']
            x = np.where((n // per) % 2 == 0, st['c0'], st['c1']).astype(float)
        elif st and st['raw'] == 'const':
            x = np.full(n.size, float(st['c0']))
        else:
            x = np.zeros(n.size)
            for (fd, reg, ph) in sig['tones']:
                x += reg * np.cos(2 * np.pi * fd * n / fs + np.radians(ph))
            if st:
                x = x + st['offset'] + self._dither(st, n.size)
        fr = sig['ro_fdig']
        w = np.hanning(n.size)
        ph = np.exp(-2j * np.pi * fr * n / fs)
        if 'lowbits' in self.flags:
            c = np.floor(np.floor(x) / 4).astype(np.int64)
            scale = 1.0 if self.rf._get_block('dac', gcfg['dac']).DecoderMode != 2 else 0.87
            rot = np.exp(1j * np.radians(LOWBITS_ROT_DEG))
            u = c & 0x3fff
            e = sum(dw * ((u >> j) & 1) for j, dw in enumerate(LOWBITS_DW)) * scale
            resp = 2 * np.sum(w * 4 * c * ph) / np.sum(w) + rot * 2 * np.sum(w * e * ph) / np.sum(w)
            return resp
        y = self._dac_static(x, g)
        resp = 2 * np.sum(w * y * ph) / np.sum(w)
        if 'glitch' in self.flags:
            # an impulse of fixed area per crossing: its fundamental grows with the crossing rate
            s = np.sign(x)
            crossings = np.count_nonzero(s[1:] != s[:-1]) / (n.size / fs)      # per us
            resp += GLITCH * crossings / 2 * resp / (abs(resp) + 1e-12)
        if 'adcside' in self.flags:
            att = self.rf.get_adc_attenuator(self['readouts'][p['ro']]['adc'])
            lvl = abs(resp) * 10 ** (-att / 20)
            if lvl > 0:
                resp *= (lvl + FLOOR_SNR * math.exp(-lvl / 40)) / lvl
        return resp

    def set_dac_zc(self, ch, **kw):
        from qick.dac_zc_regs import zc_encode, zc_decode
        self.calls.append('set_dac_zc')
        RECORDED.add('set_dac_zc')
        gcfg = self['gens'][ch] if not isinstance(ch, str) else None
        if gcfg is None or 'zc' not in gcfg:
            raise RuntimeError('DAC has no zero-crossing stage in this firmware')
        self._zc[gcfg['dac']] = zc_decode(zc_encode(**kw))
        return dict(self._zc[gcfg['dac']])

    def get_dac_zc(self, ch):
        from qick.dac_zc_regs import zc_encode, zc_decode
        self.calls.append('get_dac_zc')
        RECORDED.add('get_dac_zc')
        gcfg = self['gens'][ch]
        if 'zc' not in gcfg:
            raise RuntimeError('DAC has no zero-crossing stage in this firmware')
        return dict(self._zc.get(gcfg['dac'], zc_decode(zc_encode())))

    def dac_zc_off(self, ch=None):
        self.calls.append('dac_zc_off')
        RECORDED.add('dac_zc_off')
        if ch is None:
            self._zc.clear()
        else:
            self._zc.pop(self['gens'][ch]['dac'], None)

    def set_dac_qmc_offset(self, ch, offset):
        """The fake takes the QMC offset as having no effect on a bypassed datapath (unverified on hardware)."""
        self.calls.append('set_dac_qmc_offset')
        RECORDED.add('set_dac_qmc_offset')
        self._qmc[self['gens'][ch]['dac']] = int(offset)
        return int(offset)

    def get_dac_settings(self, ch):
        self.calls.append('get_dac_settings')
        RECORDED.add('get_dac_settings')
        b = self.rf._get_block('dac', self['gens'][ch]['dac'])
        return {'DecoderMode': b.DecoderMode, 'decoder_mode': 'linearity' if b.DecoderMode == 2 else 'snr',
                'DataPathMode': b.DataPathMode, 'NyquistZone': b.NyquistZone, 'InvSincFIR': b.InvSincFIR,
                'OutputCurr': b.OutputCurr, 'InterpolationFactor': b.InterpolationFactor,
                'QMCSettings': {'OffsetCorrectionFactor': self._qmc.get(self['gens'][ch]['dac'], 0)},
                'MixerSettings': dict(b.MixerSettings), 'dac_power': '20mA'}

    # ---------------------------------------------------------------- bias (RF board)
    def rfb_set_bias(self, bias_ch, v):
        code = round((v + 10) / 20 * 2 ** 20)
        self._bias[bias_ch] = code * 20 / 2 ** 20 - 10
        return self._bias[bias_ch]

    def rfb_get_bias(self, bias_ch):
        return self._bias.get(bias_ch, 0.0)
