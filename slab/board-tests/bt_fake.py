"""A stand-in for a ZCU216 running one of the lab images, for --dry-run and the offline tests.

FakeSoc is a QickConfig built from mock/soccfg_<image>.json, so the test programs compile exactly as
they would against the board. Methods that program code calls on a QickSoc either produce simulated data
(get_decimated, get_accumulated, poll_data, get_tproc_counter, read_mem, the tProc flag register) or are
recorded in .calls; the offline tests check that every recorded name exists on the real QickSoc, so a
misspelt call cannot hide here.

The simulated physics is deliberately simple and is not evidence about the hardware: a loopback with a
fixed delay and gain, white noise, the generator B delayed by its documented 2 clocks, the output floor of
B9, the tProc flags the notes predict. Scenarios (--fake NAME) break one thing each so the offline tests
can check that the scripts report FAIL when they should.
"""
import json
import math
import os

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
}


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
                and self.soc.scenario != 'b11_absent':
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


class FakeSoc(QickConfig):
    TPROC_VERSION = 2

    def __init__(self, cfg_path, alias, scenario='good', reload_index=0):
        if scenario not in SCENARIOS:
            raise ValueError('unknown fake scenario %r; known: %s' % (scenario, ', '.join(SCENARIOS)))
        with open(cfg_path) as f:
            cfg = json.load(f)
        import qick
        cfg['sw_version'] = qick.__version__        # no version-mismatch warning
        super().__init__(cfg)
        self.cfg_path = cfg_path
        self.alias = alias
        self.scenario = scenario
        self.reload_index = reload_index
        from bt_harness import manifest_entry
        uid = int(manifest_entry(alias)['uid'], 16)
        if scenario == 'wrong_uid':
            uid ^= 0x1
        self.fw_uid_gpio = FakeGpio({0x0: uid, 0x8: 1})
        self.rfb_gate_gpio = FakeGateGpio(present=(scenario == 'box'), broken=(scenario == 'gate_broken'))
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

    @classmethod
    def for_image(cls, alias, scenario='good', reload_index=0):
        return cls(os.path.join(HERE, 'mock', 'soccfg_%s.json' % alias), alias, scenario, reload_index)

    def fake_reload(self):
        return FakeSoc(self.cfg_path, self.alias, self.scenario, self.reload_index + 1)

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
            if self.scenario == 'stale_bug' and self._a_stopped:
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
        if self.scenario == 'no_flags' or p.get('kind') != 'flags':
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
        if gcfg['type'] == 'axis_sg_b_v1' and self.scenario != 'sgb_no_delay':
            return gcfg.get('latency_vs_v6', 2) / gcfg['f_fabric']
        return 0.0

    def _gen_amp(self, g):
        if self['gens'][g]['type'] == 'axis_sg_b_v1' and self.scenario == 'sgb_half':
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
        d = LOOP_US + self._gen_delay_us(g)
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
        return amp * env * np.exp(1j * phase) + noise

    def _shots(self):
        return int(np.prod(self._prog.loop_dims)) if self._prog is not None else 1

    def get_decimated(self, ch, address=0, length=None):
        rocfg = self._prog.ro_chs[ch]
        n = rocfg['length']
        nshots = length // n
        z = np.concatenate([self._window(ch, n, s) for s in range(nshots)])
        return np.stack([z.real, z.imag], -1).round().astype(np.int32)

    def _acc(self, ch, nshots):
        rocfg = self._prog.ro_chs[ch]
        n = rocfg['length']
        sig = self._window(ch, n, 0, with_noise=False).sum() if self._plan.get('kind') == 'loopback' else 0
        sd = NOISE * math.sqrt(n)
        z = sig + self.rng.normal(0, sd, nshots) + 1j * self.rng.normal(0, sd, nshots)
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
        limit = 1.5 if self.scenario == 'slow_streamer' else 0.5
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

    # ---------------------------------------------------------------- bias (RF board)
    def rfb_set_bias(self, bias_ch, v):
        code = round((v + 10) / 20 * 2 ** 20)
        self._bias[bias_ch] = code * 20 / 2 ** 20 - 10
        return self._bias[bias_ch]

    def rfb_get_bias(self, bias_ch):
        return self._bias.get(bias_ch, 0.0)
