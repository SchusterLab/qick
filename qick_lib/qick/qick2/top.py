"""QICK II firmware built by the configurator (firmware/qick2, slab/notes/qick2-top.md).

Two layers:

``Qick2Core(mmio, desc)``
    The QICK II fabric through its 16 MB AXI window: system registers and time base, the
    software command port, tone players (``player_drv.Player``), generators and their
    envelope ports, raw captures and the conductor. ``mmio`` is anything with
    ``read(offset)`` and ``write(offset, value)`` over the window (``pynq.MMIO``, or the
    fake in ``qick2.top_fake`` for dry runs). Needs no pynq.

``Qick2Soc(bitfile)``
    On the board: loads the image through the lab's ``QickBoxSoc`` (RF data converter,
    reference clocks, the QICK box and its cards, the RF-board output gate), without a
    tProc, and adds ``soc.q2``, a ``Qick2Core``. The image's description
    ``<name>.q2.json`` sits next to the bitfile.

Times: the system time counts G clocks (599.04 MHz with the integer plan, N = 39) from the
last time zero. A tone player's time is the system time plus ``desc['player_offset']``
(measured in simulation); a ``startAt`` for system time t carries t + that offset.
"""
import json
import os
import time
from fractions import Fraction

import numpy as np

from . import player_drv as drv
from . import trig

SYS_ID = 0x51325450       # "Q2TP"

# q2_sys
SYS_REGS = dict(ID=0x00, VERSION=0x04, CFG_HASH=0x08, UID=0x0C, CTRL=0x10, STATUS=0x14, TIME_LO=0x18,
                TIME_HI=0x1C, FLAGS=0x20, GCLK_KHZ=0x24, NTZ=0x28)
# q2_cmd_sw
CMD_REGS = dict(DATA0=0x00, TARGET=0x18, PUSH=0x1C, STATUS=0x20, NPUSH=0x24, INFO=0x28, NBAD=0x2C)
# q2_capture (q2_rawcap: the same, plus PAGE)
CAP_REGS = dict(CTRL=0x00, START_LO=0x04, START_HI=0x08, LEN=0x0C, STATUS=0x10, INFO=0x14, T0_LO=0x18, T0_HI=0x1C,
                PAGE=0x20)
# q2_avg (slab/notes/qick2-avgcap.md section 12.4)
AVG_REGS = dict(CTRL=0x00, CMD=0x04, STATUS=0x08, INFO=0x0C, NBINS=0x10, NROWS=0x14, PRESUM=0x18, SHIFT=0x1C,
                RADDR=0x20, RDATA=0x24)
AVG_SPACE = dict(entry=0, header=1, status=2)
# window tags (q2_core's result collector, sw/qick2.h)
TAG_LAST = 0x8000         # the bit goes to bit tag[3:0] of the result word and the word is complete
TAG_BIT = 0x4000          # the bit goes to bit tag[3:0]; more windows follow
                          # tag[15:14] = 00: an averaged window, tag[14:0] = its row; its bit goes nowhere
# q2_cond (PS side)
COND_REGS = dict(CTRL=0x00, STATUS=0x04, LADDR=0x08, LDATA=0x0C, LREAD=0x10, RDATA=0x14, MARK=0x18, NMARK=0x1C,
                 MODE=0x20, RES=0x24, INFO=0x28, NPUSH=0x2C)
# axis_sg_b_v1 (the v6 register map: envelope load)
GEN_REGS = dict(START_ADDR=0x00, WE=0x04)


class LateError(RuntimeError):
    """Something was scheduled for a time that had already passed when it reached the fabric
    (a capture armed late, a start pushed too late): raise the lead (Qick2Core.lead_cycles)."""


def nyquist_zone(f_mhz, fs_mhz):
    """Nyquist zone (1, 2, ...) of f_mhz at sample rate fs_mhz."""
    if f_mhz < 0:
        raise ValueError('negative frequency %r' % f_mhz)
    return int(f_mhz // (fs_mhz / 2)) + 1


def alias(f_mhz, fs_mhz):
    """Where a tone at f_mhz appears after sampling at fs_mhz: (frequency 0 .. fs/2, inverted).
    inverted is True in even Nyquist zones (the spectrum is mirrored: the phase of the sampled
    tone runs backwards). A frequency word computed from f_mhz itself (mod fs, as
    ro_freq_word does) already has the right sign; the alias is for spectra and plots."""
    r = f_mhz % fs_mhz
    return (min(r, fs_mhz - r), r > fs_mhz / 2)


def rate_ratio(fs_dac_mhz, fs_adc_mhz):
    """DAC samples per ADC sample as a fraction p / q (4 on the integer clock plan: DAC 32 B,
    ADC 8 B)."""
    return Fraction(int(round(fs_dac_mhz * 1000)), int(round(fs_adc_mhz * 1000)))


def matched_words(f_mhz, fs_dac_mhz, fs_adc_mhz):
    """(generator word, readout word, frequency played in MHz) for a tone at f_mhz, any Nyquist
    zone of either converter. The two words are the same frequency exactly: readout word =
    generator word x (DAC samples per ADC sample), mod 2^32, so the demodulated phase of a pulse
    is the same at every point of a sweep and from shot to shot (it does not drift with time).
    Rounding the two words separately (freq_word, ro_freq_word) leaves them up to half an LSB
    apart each, which turns the readout phase by 2 pi x (difference in Hz) x (time since time
    zero): hundreds of degrees over a sweep. With a ratio p / q that is not an integer the
    generator word is rounded to a multiple of q."""
    r = rate_ratio(fs_dac_mhz, fs_adc_mhz)
    K = int(round(f_mhz / fs_dac_mhz * 2 ** 32 / r.denominator)) * r.denominator
    kg = K & 0xFFFFFFFF
    kr = (K * r.numerator // r.denominator) & 0xFFFFFFFF
    return kg, kr, K * fs_dac_mhz / 2 ** 32


def ro_word_for(gen_word, fs_dac_mhz, fs_adc_mhz):
    """The readout word of the frequency a generator word plays (exact when DAC samples per ADC
    sample is an integer, as on the integer clock plan; else ValueError)."""
    r = rate_ratio(fs_dac_mhz, fs_adc_mhz)
    if r.denominator != 1:
        raise ValueError('DAC / ADC rate %s is not an integer: use matched_words' % r)
    return (gen_word * r.numerator) & 0xFFFFFFFF


def queue_limits(desc):
    """{'starts': {tone index (or trigger output's command target): startAt commands its player holds}, 'windows': {readout index:
    windows it holds}}: one more is dropped (player cmd_lost; readout flag dropped). From the
    description (tones[].player.start_queue, readouts[].window_queue); descriptions written
    before 2026-12-05 (images up to R) lack them and get the RTL defaults, 8 and 4. The player's
    params.FIFO (32) is its pulse-record FIFO to the generator, not a command limit."""
    return dict(starts={**{t['index']: t['player'].get('start_queue', 8) for t in desc['tones']},
                        **{t['target']: t['player']['start_queue'] for t in trig.triggers(desc)}},
                windows={r['index']: r.get('window_queue', 4) for r in desc.get('readouts', [])})


def pace(shots, limits, margin=0):
    """Earliest system time at which each shot's commands may be pushed so that no queue holds
    more than its limit. shots: list of dicts with 'starts' [(tone, T)] and 'windows' [(readout,
    T)] (system times, shots in push order); limits: queue_limits(desc). A command leaves its
    queue when its time comes (a start when it starts, a window when it opens), so the i-th
    command of a queue of depth n may be pushed once the (i - n)-th one's time has passed.
    Returns a list of times (0: at once); push shot k only when the system time is past
    pace(...)[k] + margin."""
    hist = {}
    out = []
    for sh in shots:
        t_ok = 0
        for kind, key in (('starts', 'starts'), ('windows', 'windows')):
            for q, T in sh.get(key, []):
                h = hist.setdefault((kind, q), [])
                n = limits[kind][q]
                if len(h) >= n:
                    t_ok = max(t_ok, h[-n] + margin)
                h.append(T)
        out.append(t_ok)
    return out


def load_description(path):
    with open(path) as f:
        d = json.load(f)
    if d.get('format') != 'qick2-description':
        raise ValueError('%s is not a QICK II description' % path)
    return d


class _Region:
    """One 64 KB region of the window: offsets relative to it."""

    def __init__(self, mmio, base):
        self.mmio, self.base = mmio, base

    def read(self, off):
        return int(self.mmio.read(self.base + off)) & 0xFFFFFFFF

    def write(self, off, value):
        self.mmio.write(self.base + off, int(value) & 0xFFFFFFFF)


class Qick2Core:
    def __init__(self, mmio, desc):
        self.mmio = mmio
        self.desc = desc
        wb = desc['window']['base']
        self.regions = {r['name']: _Region(mmio, r['addr'] - wb) for r in desc['regions']}
        self.sys = self.regions['sys']
        self.fs_dac = desc['clocks']['dac_fs_MSps']
        self.fs_adc = desc['clocks']['adc_fs_MSps']
        self.f_g = desc['clocks']['G_MHz']
        self.player_offset = desc.get('timing', {}).get('player_time_offset', 15)

    # ------------------------------------------------------------------ DAC output options
    def _dacopt(self, channel):
        ch = self.desc['channels'][channel] if isinstance(channel, int) else \
            next(c for c in self.desc['channels'] if c['name'] == channel or c['dac'] == channel)
        if not ch.get('output_options'):
            raise KeyError('channel %s (DAC %s) has no output options in this image (configuration: '
                           'channels[].output_options = true)' % (ch['name'], ch['dac']))
        return self.regions['dacopt%d' % ch['index']]

    def has_dac_options(self, channel):
        try:
            self._dacopt(channel)
            return True
        except KeyError:
            return False

    def dac_options(self, channel, timeout=0.1, **settings):
        """Set a channel's DAC output options (qick.qick2.dacopt.encode: mode tones|const|square|ramp,
        dither K or None, shape white|highpass|lowpass, offset, codes (A, B), half, seed, step,
        clocks, bounce, round14) and apply them together. dac_options(ch) turns everything off
        (the plain tone sum). Returns the settings read back."""
        from . import dacopt as DO
        r = self._dacopt(channel)
        regs = DO.encode(**settings)
        for k in ('CTRL', 'OFFSET', 'RAW', 'HALF', 'SEED', 'STEP'):
            r.write(DO.REG[k], regs[k])
        r.write(DO.REG['APPLY'], 1)
        t0 = time.time()
        while r.read(DO.REG['STATUS']) & 1:
            if time.time() - t0 > timeout:
                raise RuntimeError('DAC options of channel %r: APPLY not taken (G clock running?)' % (channel,))
        got = self.dac_options_read(channel)
        want = DO.decode(regs)
        if got != want:
            raise RuntimeError('DAC options of channel %r read back %r, wrote %r' % (channel, got, want))
        return got

    def dac_options_read(self, channel):
        from . import dacopt as DO
        r = self._dacopt(channel)
        if r.read(DO.REG['ID']) != DO.ID:
            raise RuntimeError('DAC options region of channel %r: ID %#x' % (channel, r.read(DO.REG['ID'])))
        return DO.decode({k: r.read(DO.REG[k]) for k in ('CTRL', 'OFFSET', 'RAW', 'HALF', 'SEED', 'STEP')})

    # ------------------------------------------------------------------ identity, time
    def info(self):
        r = self.sys.read
        return dict(id=r(SYS_REGS['ID']), version=r(SYS_REGS['VERSION']), cfg_hash=r(SYS_REGS['CFG_HASH']),
                    uid=r(SYS_REGS['UID']), gclk_khz=r(SYS_REGS['GCLK_KHZ']), status=r(SYS_REGS['STATUS']),
                    ntz=r(SYS_REGS['NTZ']))

    def check_identity(self):
        """Problems (list of strings; empty: the fabric is the one the description describes)."""
        i = self.info()
        p = []
        if i['id'] != SYS_ID:
            p.append('system ID 0x%08X, expected 0x%08X (not a QICK II image, or the window is wrong)' % (i['id'], SYS_ID))
        if i['cfg_hash'] != int(self.desc['cfg_hash'], 16):
            p.append('configuration hash 0x%08X, the description says %s' % (i['cfg_hash'], self.desc['cfg_hash']))
        if self.desc.get('uid') and i['uid'] != int(self.desc['uid'], 16):
            p.append('UID 0x%08X, the description says %s' % (i['uid'], self.desc['uid']))
        if i['gclk_khz'] != int(round(self.f_g * 1000)):
            p.append('G clock %d kHz, the description says %.3f MHz' % (i['gclk_khz'], self.f_g))
        for av in self.desc.get('averagers', []):
            v = self.regions[av['name']].read(AVG_REGS['INFO'])
            want = av['AW'] | (av['RB'] << 8) | (av['RL'] << 16) | (int(av['mem'] == 'ultra') << 20) | (av['version'] << 24)
            if v != want:
                p.append('averager %s: INFO 0x%08X, the description says 0x%08X' % (av['name'], v, want))
        for t in trig.triggers(self.desc):
            v, w = (self._dig(t['name']).read(trig.REGS[k]) for k in ('ID', 'INFO'))
            if v != trig.DIG_ID or w != len(t['pins']) | t['delay_clocks'] << 8:
                p.append('trigger output %s: ID 0x%08X, INFO 0x%08X, not %d pins with delay %d' % (t['name'], v, w, len(t['pins']), t['delay_clocks']))
        for c in self.desc.get('captures', []):
            if c.get('type') == 'q2_rawcap':
                v = self.regions['cap%d' % c['index']].read(CAP_REGS['INFO'])
                if v >> 29 != c['version'] or ((v >> 8) & 0xFF) != c['words'].bit_length() - 1:
                    p.append('capture %s: INFO 0x%08X, not a q2_rawcap of %d words' % (c['name'], v, c['words']))
        return p

    def time(self):
        """System time, G cycles since the last time zero (TIME_LO read latches TIME_HI)."""
        lo = self.sys.read(SYS_REGS['TIME_LO'])
        return lo | (self.sys.read(SYS_REGS['TIME_HI']) << 32)

    def io_cost(self, n=16):
        """Measured cost of one register access from this host, seconds: dict(write, read). The
        writes go to the system CTRL register with value 0 (no action). On a board through
        pynq.MMIO about 90 us each were seen; size leads from this (lead_cycles)."""
        t1 = time.perf_counter()
        for _ in range(n):
            self.sys.write(SYS_REGS['CTRL'], 0)
        t2 = time.perf_counter()
        for _ in range(n):
            self.sys.read(SYS_REGS['TIME_LO'])
        t3 = time.perf_counter()
        self._io = dict(write=(t2 - t1) / n, read=(t3 - t2) / n)
        return dict(self._io)

    def lead_cycles(self, n_access, factor=4.0, floor_s=0.002):
        """G cycles to schedule ahead of the time read now, for n_access register accesses that
        must reach the fabric first: factor x n_access x the measured cost (io_cost, measured on
        first use), at least floor_s."""
        io = getattr(self, '_io', None) or self.io_cost()
        dt = max(floor_s, factor * n_access * max(io['write'], io['read']))
        return int(np.ceil(dt * self.desc['clocks']['G_MHz'] * 1e6))

    def check_ahead(self, t_sys, what='the start', guard=64):
        """Raise LateError if system time t_sys (minus guard G cycles: a player's notice) has
        already passed: call after pushing or arming everything scheduled for t_sys."""
        now = self.time()
        if now > t_sys - guard:
            g = self.desc['clocks']['G_MHz']
            raise LateError('%s at system time %d had passed when everything was written (now %d, %.1f us late '
                            'with a %d-cycle guard): increase the lead' % (what, t_sys, now, (now - t_sys + guard) / g, guard))
        return t_sys - now

    def time_zero(self, timeout=0.1):
        self.sys.write(SYS_REGS['CTRL'], 1)
        t0 = time.time()
        while self.sys.read(SYS_REGS['STATUS']) & 8:       # request still crossing
            if time.time() - t0 > timeout:
                raise TimeoutError('time zero not acknowledged')

    def flags(self):
        """Sticky flags since the last time zero or clear: {'clip<i>': bool} per channel (sum
        beyond full scale), {'ro<k>': bool} per readout (a window late, overlapping, dropped,
        or a result lost)."""
        f = self.sys.read(SYS_REGS['FLAGS'])
        out = {'clip%d' % ch['index']: bool((f >> ch['flag_bit']) & 1) for ch in self.desc['channels']}
        out.update({'ro%d' % r['index']: bool((f >> r['flag_bit']) & 1) for r in self.desc.get('readouts', [])})
        return out

    def clear_flags(self):
        self.sys.write(SYS_REGS['CTRL'], 2)

    # ------------------------------------------------------------------ tones
    def tone(self, name_or_index):
        for t in self.desc['tones']:
            if t['index'] == name_or_index or t['name'] == name_or_index:
                return t
        raise KeyError('no tone %r; tones: %s' % (name_or_index, [t['name'] for t in self.desc['tones']]))

    # ------------------------------------------------------------------ trigger outputs ([[triggers]], trig.py)
    # player, player_cfg, load_tables, push and start_at take a trigger output's name (or its command target) like a tone's.
    def trigger(self, name_or_target):
        t = trig.find(self.desc, name_or_target)
        if t is None:
            raise KeyError('no trigger output %r; trigger outputs: %s' % (name_or_target, [t['name'] for t in trig.triggers(self.desc)]))
        return t

    def _dig(self, tr):
        return self.regions['dig%d' % self.trigger(tr)['index']]

    def trigger_force(self, tr, pins=(), levels=()):
        """Hold ``pins`` of a trigger output at a level, whatever its pulses say: high for those in ``levels``, low for the rest of
        ``pins`` (before the inversion of an active-low pin). trigger_force(tr) lets go of all. For cable checks."""
        t = self.trigger(tr)
        self._dig(tr).write(trig.REGS['FORCE'], trig.mask(t, pins) | (trig.mask(t, levels) << 16))

    def trigger_invert(self, tr, pins=()):
        """The active-low pins of a trigger output (all others active high), until the next load of the image (configuration: invert)."""
        self._dig(tr).write(trig.REGS['INVERT'], trig.mask(self.trigger(tr), pins))

    def trigger_levels(self, tr):
        """{pin: level now} as driven, inversion included."""
        t = self.trigger(tr)
        v = self._dig(tr).read(trig.REGS['STATUS'])
        return {p: v >> k & 1 for k, p in enumerate(t['pins'])}

    def player(self, tone):
        tr = trig.find(self.desc, tone)
        if tr:
            return drv.Player(self.regions['tplayer%d' % tr['index']], channel=tr['name'])
        t = self.tone(tone)
        return drv.Player(self.regions['player%d' % t['index']], ledger=self.has_frames(t), nframes=self.frame_count(t['index']), channel=drv.channel_name(self.desc, t['index']))

    def has_frames(self, tone=0):
        """Phase frames with rates ([player] frames; slab/notes/qick2-frames.md)? How many: frame_count."""
        t = tone if isinstance(tone, dict) else self.tone(tone)
        return bool(((t.get('player') or {}).get('params') or {}).get('FRAMES', 0))

    def frame_count(self, tone=0):
        """Phase frames of a tone: its channel's frame_count (1 to 8) in an image with [player] frames, else 2."""
        return drv.frame_count(self.desc, self.tone(tone)['index'])

    def freq_word(self, f_mhz):
        """Generator frequency word for f_mhz at the DAC rate, any Nyquist zone (mod fs: a tone
        at fs/2 < f < fs is the second-zone image of fs - f, with the phase the word gives;
        put the DAC in zone 2, mixed mode, for it: dac_zone / the RFDC's set_nyquist)."""
        return int(round(f_mhz / self.fs_dac * 2 ** 32)) & 0xFFFFFFFF

    def load_envelope(self, tone, i, q, addr=0):
        """Envelope samples (int16 arrays i, q; 16 samples per word) into the generator of
        `tone`, from sample `addr`."""
        t = self.tone(tone)
        i, q = np.asarray(i, dtype=np.int64), np.asarray(q, dtype=np.int64)
        if i.shape != q.shape or i.ndim != 1:
            raise ValueError('i and q: 1-D arrays of the same length')
        if np.any(np.abs(i) > 32767) or np.any(np.abs(q) > 32767):
            raise ValueError('envelope samples beyond 16 bits')
        if addr + len(i) > t['generator']['env_words'] * 16:
            raise ValueError('envelope does not fit (%d samples from %d; memory %d)'
                             % (len(i), addr, t['generator']['env_words'] * 16))
        g = self.regions['gen%d' % t['index']]
        e = self.regions['env%d' % t['index']]
        g.write(GEN_REGS['START_ADDR'], addr)
        g.write(GEN_REGS['WE'], 1)
        for a, b in zip(i, q):
            e.write(0, ((int(b) & 0xFFFF) << 16) | (int(a) & 0xFFFF))
        g.write(GEN_REGS['WE'], 0)

    def load_tone_set(self, tone, s, freqs_mhz, phases_deg=None, gains=None, freq_words=None):
        """Tone set `s` of a multi-tone block (description tones[].multi; q2_mtone): one
        frequency (MHz), phase (degrees) and gain (-1..1 of full scale) per tone of the block.
        A pulse of the block's player picks the set with the low bits of its frequency word
        (frequency word mod sets: use set_freq_word); tone k then plays at freqs_mhz[k] with
        phase phases_deg[k] + the pulse's phase and gain gains[k] x the pulse's gain. Write
        sets between runs: a write meets any pulse that reads the set in that clock.
        freq_words: generator frequency words in place of freqs_mhz (e.g. the generator word of
        matched_freq_words, so that a readout demodulates the tone at exactly its frequency)."""
        t = self.tone(tone)
        m = t.get('multi')
        if not m:
            raise ValueError('tone %r is not a multi-tone block' % t['name'])
        nt, ns = m['count'], m['sets']
        if not 0 <= s < ns:
            raise ValueError('set %d: the block has sets 0..%d' % (s, ns - 1))
        phases_deg = [0.0] * nt if phases_deg is None else list(phases_deg)
        gains = [1.0 / nt] * nt if gains is None else list(gains)
        if freq_words is None:
            freq_words = [self.freq_word(f) for f in freqs_mhz]
        if not len(freq_words) == len(phases_deg) == len(gains) == nt:
            raise ValueError('one frequency, phase and gain per tone (%d tones)' % nt)
        words = []
        for k in range(1 << m['kw']):
            if k < nt:
                g = int(round(gains[k] * 32767))
                if not -32768 <= g <= 32767:
                    raise ValueError('gain %r beyond -1..1' % gains[k])
                words += [int(freq_words[k]) & 0xFFFFFFFF, int(round(phases_deg[k] / 360 * 2 ** 32)) & 0xFFFFFFFF,
                          g & 0xFFFF, 0]
            else:
                words += [0, 0, 0, 0]
        g_ = self.regions['gen%d' % t['index']]
        e = self.regions['env%d' % t['index']]
        g_.write(GEN_REGS['START_ADDR'], m['table_base'] + ((s << m['kw']) << 2))
        g_.write(GEN_REGS['WE'], 1)
        for w in words:
            e.write(0, w)
        g_.write(GEN_REGS['WE'], 0)

    def set_freq_word(self, tone, s):
        """The frequency word a pulse of multi-tone block `tone` carries to play tone set s
        (only its low bits count)."""
        return s % self.tone(tone)['multi']['sets']

    def player_cfg(self, tone=None):
        """The player model's configuration for this image (player_drv.default_cfg with the
        image's PIPE, description timing.player_pipe, and the tone's phase frames with [player] frames): compile tables with it
        so that the emulator predicts this image's flags. ``tone`` may be left out if every channel has the same number of
        frames; with it, an error about a frame names the channel."""
        pipe = self.desc.get('timing', {}).get('player_pipe', 12)
        if tone is not None and trig.find(self.desc, tone):
            return drv.default_cfg(pipe=pipe)
        if not self.desc['tones'] or not self.has_frames():
            return drv.default_cfg(pipe=pipe)
        counts = {t['name']: self.frame_count(t['index']) for t in self.desc['tones']}
        if tone is None and len(set(counts.values())) > 1:
            raise ValueError('the channels of this image have different numbers of phase frames (%s): player_cfg(tone)' % counts)
        i = 0 if tone is None else self.tone(tone)['index']
        return drv.default_cfg(pipe=pipe, ledger=True, nframes=self.frame_count(i),
                               channel='' if tone is None else drv.channel_name(self.desc, i))

    def load_tables(self, tone, tables, stream=(), opens=None):
        """Write a tone player's tables (player_drv.compile_pulses output) and release it.
        The player is held in reset for the whole load (Player.load): commands that reach it
        while held are dropped (not queued), and every table write is acknowledged before the
        release, so a load from here cannot meet a command. Load before the run: a load during
        one stops that tone and drops what the conductor pushes to it meanwhile.
        Do not write tables any other way while the player runs (Player.mmio, or load_ops
        without the hold): in the player of images K and L (lab/qick2-player-build 75acd21b) a
        block-table write in the same clock cycle as a start command for that block is a
        block-RAM read/write collision and the start reads an undefined entry (fixed in
        ff94b176: the written entry is seen by a command in the same cycle or later).
        ``stream``, ``opens``: stream blocks and what blocks open (images with [player] stream;
        player_drv.load_ops, stream_drv.py)."""
        p = self.player(tone)
        if (stream or opens) and trig.find(self.desc, tone):
            raise RuntimeError('a trigger output plays no streams')
        if (stream or opens) and not self.desc.get('stream'):
            raise RuntimeError('this image has no sequence streaming ([player] stream)')
        p.load(tables, stream=stream, opens=opens)
        p.release()

    def push(self, tone, word, target=None):
        """A 168-bit command word to `tone` (or to command target `target`: a readout's
        index is desc['readouts'][k]['target']) through the software command port."""
        c = self.regions['cmd']
        for k in range(6):
            c.write(CMD_REGS['DATA0'] + 4 * k, (word >> (32 * k)) & 0xFFFFFFFF)
        if target is None:
            tr = trig.find(self.desc, tone)
            target = tr['target'] if tr else self.tone(tone)['index']
        c.write(CMD_REGS['TARGET'], target)
        c.write(CMD_REGS['PUSH'], 1)
        st = c.read(CMD_REGS['STATUS'])
        if st & 2:
            c.write(CMD_REGS['STATUS'], 2)
            raise RuntimeError('command port FIFO was full: the word was dropped')

    def start_at(self, tone, block, t_sys):
        """Start `block` of `tone`'s tables at system time t_sys."""
        self.push(tone, drv.cmd_start_at(block, t_sys + self.player_offset))

    # ------------------------------------------------------------------ readouts (q2_ro)
    def readout(self, name_or_index):
        for r in self.desc.get('readouts', []):
            if r['index'] == name_or_index or r['name'] == name_or_index:
                return r
        raise KeyError('no readout %r; readouts: %s' % (name_or_index, [r['name'] for r in self.desc.get('readouts', [])]))

    def _ro(self, ro):
        return self.regions['ro%d' % self.readout(ro)['index']]

    def matched_freq_words(self, f_mhz):
        """(generator word, readout word, frequency played): the same frequency exactly in both
        (module matched_words). Use these, not freq_word and ro_freq_word, whenever a readout
        demodulates a tone this image plays: the readout phase is then stationary."""
        return matched_words(f_mhz, self.fs_dac, self.fs_adc)

    def ro_word_for(self, gen_word):
        """The readout word of the frequency a generator (or tone-table) word plays."""
        return ro_word_for(gen_word, self.fs_dac, self.fs_adc)

    def queue_limits(self):
        """Pending startAt commands per player and windows per readout (module queue_limits)."""
        return queue_limits(self.desc)

    def ro_freq_word(self, f_mhz):
        """Readout frequency word per ADC sample for a tone at f_mhz, any Nyquist zone: pass
        the RF frequency itself (the word is taken mod fs, which gives the alias with the
        right sign in inverted zones); the alias in 0 .. fs/2 also works in odd zones.
        Rounded on its own: to demodulate a tone this image plays use matched_freq_words or
        ro_word_for (the phase drifts otherwise)."""
        return int(round(f_mhz / self.fs_adc * 2 ** 32)) & 0xFFFFFFFF

    def ro_template(self, ro, idx, pinc, phase=0, nsamp=128, weights=False, waddr=0, thr=0, trace=False,
                    timeout=0.1):
        """Write window template idx: frequency word pinc, phase, length nsamp ADC samples,
        weights on from waddr, threshold thr (bit = I >= thr, 48-bit signed)."""
        r = self._ro(ro)
        if not 1 <= nsamp <= 1 << 24:
            raise ValueError('window length 1 .. 2^24 samples')
        r.write(RO_REGS['TADDR'], idx)
        r.write(RO_REGS['TPINC'], pinc)
        r.write(RO_REGS['TPHASE'], phase)
        r.write(RO_REGS['TNM1'], nsamp - 1)
        r.write(RO_REGS['TCTL'], (waddr & 0xFFFF) | (int(bool(weights)) << 16) | (int(bool(trace)) << 17))
        r.write(RO_REGS['TTHR_LO'], thr & 0xFFFFFFFF)
        r.write(RO_REGS['TTHR_HI'], (thr >> 32) & 0xFFFF)
        r.write(RO_REGS['TWRITE'], 1)
        self._ro_wait(r, timeout)

    def threshold2(self, ro, thr):
        """Second threshold of readout ``ro`` ([player] bits; one for all its templates): a feedback window with
        tag bit 13 also writes I >= thr into result bit tag[12:9] (tag2()), once bits_config(second=True)."""
        if not self.desc.get('bits'):
            raise RuntimeError('this image has no second threshold ([player] bits)')
        r = self.regions['ro%d' % self.readout(ro)['index']]
        r.write(RO_REGS['THR2_LO'], int(thr) & 0xFFFFFFFF)
        r.write(RO_REGS['THR2_HI'], (int(thr) >> 32) & 0xFFFF)

    def bits_config(self, direct=(), second=False, derived=()):
        """Readout results straight to every tone player ([player] bits; slab/notes/qick2-bits.md). Call it while
        no feedback window is being played.
        ``direct``: result bits (0..15) a window's own bit reaches; ``second``: windows' second bits on;
        ``derived``: up to desc['bits']['derived'] entries dict(bits=[..], out=bit, parity=True) or
        dict(bits=[..], out=bit, at_least=n): written once all of ``bits`` have come from the readouts.
        Returns (CTRL, entries) for the emulator (Q2Emu.result_bits). bits_config() turns everything off."""
        d = self.desc.get('bits')
        if not d:
            raise RuntimeError('this image has no result bits to the players ([player] bits)')
        if len(derived) > d['derived']:
            raise ValueError('%d derived entries; the image has %d' % (len(derived), d['derived']))
        der = []
        for e in derived:
            m = 0
            for b in e['bits']:
                m |= 1 << b
            n = e.get('at_least', 0)
            if not 0 < m < 1 << 16 or not 0 <= e['out'] < 16 or bool(e.get('parity')) == ('at_least' in e) or not 0 <= n < 32:
                raise ValueError('derived entry %r: bits 0..15, out 0..15, and parity=True or at_least=n' % (e,))
            der.append(m | n << 16 | int(bool(e.get('parity'))) << 24 | e['out'] << 28)
        ctrl = sum(1 << b for b in set(direct)) | (1 << len(der)) - 1 << 16 | int(second) << 31
        r = self.regions['bits']
        r.write(BITS_REGS['CTRL'], 0)
        for k in range(d['derived']):
            r.write(BITS_REGS['DER0'] + 4 * k, der[k] if k < len(der) else 0)
        r.write(BITS_REGS['STATUS'], 0)
        r.write(BITS_REGS['CTRL'], ctrl)
        return ctrl, der

    def bits_repeated(self):
        """Derived entries that saw one of their bits twice before the others came (cleared by bits_config)."""
        s = self.regions['bits'].read(BITS_REGS['STATUS'])
        return [k for k in range(self.desc['bits']['derived']) if s >> k & 1]

    def follow_config(self, loop, ro, every, k, tag, **kw):
        """Feedback during a measurement ([follow] loops; slab/notes/qick2-follow.md): loop 0 or 1 follows the trace of the
        windows of readout ``ro`` that carry ``tag`` (their template must have trace on) and steers a player's slot, or answers
        with result bits. The other settings: qick.qick2.follow.settings; steer=dict(player=...) takes a tone's name or index.
        The bits reach the players as those of a window do: name them in bits_config(direct=...), before this call; ``state_bit``
        goes the way of a second bit, so it needs second=True there too (found on a board, 2026-12-28).
        Call it while no such window is open. Returns the settings, for the emulator (Q2Emu.follow)."""
        from . import follow as fo
        d = self.desc.get('follow')
        if not d:
            raise RuntimeError('this image has no feedback loops ([follow] loops)')
        if not 0 <= loop < d['loops']:
            raise ValueError('loop %r: the image has %d' % (loop, d['loops']))
        rr = self.readout(ro)
        if kw.get('steer') is not None:
            kw['steer'] = dict(kw['steer'], player=self.tone(kw['steer']['player'])['index'])
        c = fo.settings(every, k, tag, **kw)
        c['readout'] = rr['name']
        if c['state_bit'] is not None and not self.regions['bits'].read(BITS_REGS['CTRL']) >> 31 & 1:
            raise RuntimeError('state_bit goes to the players as a second bit: call bits_config(direct=[%d], second=True) first' % c['state_bit'])
        r, b = self.regions['follow'], fo.STEP * loop
        r.write(b + fo.REGS['CTRL'], 0)
        for off, v in fo.registers(c, rr['index']):
            r.write(b + off, v)
        return c

    def follow_off(self):
        """Turn every feedback loop off."""
        from . import follow as fo
        for k in range(self.desc['follow']['loops']):
            self.regions['follow'].write(fo.STEP * k + fo.REGS['CTRL'], 0)

    def follow_log(self, loop):
        """After a window: dict(y, value, fired, state (arrays, the window's first updates, up to desc['follow']['log']), fires
        (crossings of the whole window))."""
        from . import follow as fo
        r, b = self.regions['follow'], fo.STEP * loop
        n, fires = r.read(b + fo.REGS['LOGN']), r.read(b + fo.REGS['FIRES'])
        y, u = np.zeros(n, dtype=np.int64), np.zeros(n, dtype=np.int64)
        for j in range(n):
            r.write(b + fo.REGS['LADDR'], j)
            y[j], u[j] = r.read(b + fo.REGS['LOGY']), r.read(b + fo.REGS['LOGU'])
        v = y & 0xFFFFFFF
        return dict(y=v - ((v >> 27) << 28), value=u - ((u >> 31) << 32), fired=y >> 31 & 1, state=y >> 30 & 1, fires=fires)

    @staticmethod
    def _ro_wait(r, timeout):
        t0 = time.time()
        while r.read(RO_REGS['STATUS']) & (1 << 10):
            if time.time() - t0 > timeout:
                raise TimeoutError('readout loader busy')

    def ro_weights(self, ro, wr, wi, addr=0, timeout=0.1):
        """Integration weights (int16 arrays, one complex weight per R clock = 8 samples)."""
        r = self._ro(ro)
        r.write(RO_REGS['WADDR'], addr)
        for a, b in zip(np.asarray(wr, dtype=np.int64), np.asarray(wi, dtype=np.int64)):
            if abs(a) > 32767 or abs(b) > 32767:
                raise ValueError('weights beyond 16 bits')
            r.write(RO_REGS['WDATA'], ((int(b) & 0xFFFF) << 16) | (int(a) & 0xFFFF))
            self._ro_wait(r, timeout)

    def ro_window(self, ro, tpl, t_sys, sub=0, tag=TAG_LAST):
        """A window with template tpl whose first ADC sample is 4 t_sys + sub (system time,
        G cycles). tag[3:0]: bit of the conductor's result word, written when tag[15] (TAG_LAST:
        completes the word) or tag[14] (TAG_BIT) is set; tag[15:14] = 00: an averaged window
        (row tag[14:0]), whose bit goes nowhere."""
        rr = self.readout(ro)
        self.push(None, ro_word(tpl, t_sys, sub, tag), target=rr['target'])

    def ro_avg_window(self, ro, tpl, t_sys, p, sub=0):
        """An averaged window: the averager on this readout adds its trace (template tpl must
        have trace on) to row p. Start every shot's window at the same phase (same offset from
        the pulse, same sub, even t_sys) so the bins line up."""
        if not 0 <= p < 1 << 14:
            raise ValueError('row 0 .. 16383')
        self.ro_window(ro, tpl, t_sys, sub, tag=p)

    def ro_skip_averaged_results(self, ro, skip=True):
        """RMODE[0]: results of averaged windows (tag[15:14] = 00) are not written to the result
        FIFO, so a long averaging run neither fills it nor sets LOST (and the readout's fault
        flag). Set while no window is being issued."""
        self._ro(ro).write(RO_REGS['RMODE'], int(bool(skip)))

    def ro_status(self, ro):
        st = self._ro(ro).read(RO_REGS['STATUS'])
        return dict(nonempty=bool(st & 1), full=bool(st & 2), lost=bool(st & 4), badcmd=bool(st & 8),
                    late=bool(st & 16), overlap=bool(st & 32), dropped=bool(st & 64),
                    first_fault=((st >> 8) & 3) if st & 128 else None, busy=bool(st & 1024),
                    template_race=bool(st & 2048),
                    nres=self._ro(ro).read(RO_REGS['NRES']))

    def ro_results(self, ro, n=None):
        """Pop up to n results (all available if None): dicts tag, seq, A (R clock of the first
        word), I, Q, bit, late, overlap."""
        r = self._ro(ro)
        out = []
        while (n is None or len(out) < n) and r.read(RO_REGS['STATUS']) & 1:
            w = [r.read(RO_REGS['RES0'] + 4 * k) for k in range(7)]
            r.write(RO_REGS['CTRL'], 1)
            out.append(decode_result(w))
        return out

    # ------------------------------------------------------------------ captures
    def capture(self, name_or_index):
        for c in self.desc['captures']:
            if c['index'] == name_or_index or c['name'] == name_or_index:
                return c
        raise KeyError('no capture %r' % (name_or_index,))

    def capture_arm(self, cap, t_start, nwords=None):
        """Capture nwords words of 8 ADC samples from the first R clock whose system time is at
        or after t_start (T0 = t_start or t_start + 1; see capture_status)."""
        c = self.capture(cap)
        n = c['words'] if nwords is None else int(nwords)
        if not 1 <= n <= c['words']:
            raise ValueError('nwords 1..%d' % c['words'])
        r = self.regions['cap%d' % c['index']]
        self._cap_start = getattr(self, '_cap_start', {})
        self._cap_start[c['index']] = int(t_start)
        r.write(CAP_REGS['START_LO'], t_start & 0xFFFFFFFF)
        r.write(CAP_REGS['START_HI'], (t_start >> 32) & 0xFFFF)
        r.write(CAP_REGS['LEN'], n - 1)
        r.write(CAP_REGS['CTRL'], 1)

    def capture_status(self, cap):
        r = self.regions['cap%d' % self.capture(cap)['index']]
        s = r.read(CAP_REGS['STATUS'])
        return dict(armed=bool(s & 1), writing=bool(s & 2), done=bool(s & 4), late=bool(s & 8),
                    t0=r.read(CAP_REGS['T0_LO']) | (r.read(CAP_REGS['T0_HI']) << 32))

    def capture_read(self, cap, nwords=None, timeout=1.0, allow_late=False):
        """Wait for the capture, return (samples int16 array, t0 system time of sample 0).
        A capture whose start time had passed when it was armed starts at once and sets its
        late bit: that raises LateError (the samples are not those asked for) unless
        allow_late."""
        c = self.capture(cap)
        n = c['words'] if nwords is None else int(nwords)
        t1 = time.time()
        while True:
            st = self.capture_status(cap)
            if st['done']:
                break
            if time.time() - t1 > timeout:
                raise TimeoutError('capture %s not done: %s' % (c['name'], st))
        if st['late'] and not allow_late:
            ts = getattr(self, '_cap_start', {}).get(c['index'])
            raise LateError('capture %s was armed after its start time %s had passed: it started at %d (%s G '
                            'cycles late); increase the lead' % (c['name'], ts, st['t0'],
                                                                 '?' if ts is None else st['t0'] - ts))
        d = self.regions['cap%d_data' % c['index']]
        r = self.regions['cap%d' % c['index']]
        spw = c['samples_per_word'] // 2                  # 32-bit reads per word
        pw = c.get('page_words', c['words'])              # q2_rawcap: words shown per page (PAGE register)
        words = []
        for pg in range((n + pw - 1) // pw):
            if c.get('type') == 'q2_rawcap':
                r.write(CAP_REGS['PAGE'], pg)
            k = min(pw, n - pw * pg) * spw
            words += [d.read(4 * j) for j in range(k)]
        words = np.array(words, dtype=np.uint32)
        x = np.empty(2 * len(words), dtype=np.int16)
        x[0::2] = (words & 0xFFFF).astype(np.uint16).view(np.int16)
        x[1::2] = (words >> 16).astype(np.uint16).view(np.int16)
        return x, st['t0']

    # ------------------------------------------------------------------ averagers (q2_avg)
    def averager(self, name_or_index):
        """The averager's description entry, by its name ('avg0'), its index, or its readout's name."""
        for a in self.desc.get('averagers', []):
            if name_or_index in (a['name'], a['index'], a['readout_name']):
                return a
        raise KeyError('no averager %r; averagers: %s' % (name_or_index, [a['name'] for a in self.desc.get('averagers', [])]))

    def _av(self, av):
        return self.regions[self.averager(av)['name']]

    def avg_configure(self, av, nbins, nrows, presum=1, shift=0, clear=True, timeout=0.1):
        """Disable, write the configuration (nbins bins of presum trace samples per row, nrows rows,
        right shift before rounding to 18 bits), clear the table if asked, enable. A window gives
        one trace sample per R clock (8 ADC samples): choose nbins * presum = its length / 8."""
        a = self.averager(av)
        if not (1 <= nbins and 1 <= nrows <= a['rows_max'] and nbins * nrows <= a['entries']):
            raise ValueError('averager %s: nbins x nrows <= %d, nrows <= %d' % (a['name'], a['entries'], a['rows_max']))
        if not (1 <= presum <= 16 and 0 <= shift <= 15):
            raise ValueError('presum 1..16, shift 0..15')
        r = self._av(av)
        r.write(AVG_REGS['CTRL'], 0)
        for k, v in (('NBINS', nbins), ('NROWS', nrows), ('PRESUM', presum), ('SHIFT', shift)):
            r.write(AVG_REGS[k], v)
        if clear:
            self.avg_clear(av, timeout=timeout)
        r.write(AVG_REGS['CTRL'], 1)
        for _ in range(3):                    # STATUS reaches AXI through a synchroniser
            st = self.avg_status(av)
            if st['config_valid']:
                break
        if not st['config_valid']:
            raise RuntimeError('averager %s refused the configuration: %s' % (a['name'], st))
        self._avg_cfg = getattr(self, '_avg_cfg', {})
        self._avg_cfg[a['name']] = dict(nbins=nbins, nrows=nrows, presum=presum, shift=shift)

    def avg_enable(self, av, on=True):
        self._av(av).write(AVG_REGS['CTRL'], int(bool(on)))

    def avg_clear(self, av, counters_only=False, timeout=0.1):
        """Clear the table, row headers, counters and flags (or only the counters and flags);
        a clear waits for the window being summed."""
        r = self._av(av)
        r.write(AVG_REGS['CMD'], 2 if counters_only else 1)
        t0 = time.time()
        # done = two reads in a row with "clearing" low (image P passes STATUS through a gate
        # before the synchroniser; a hand-over glitch could read low once)
        while (r.read(AVG_REGS['STATUS']) & 2) or (r.read(AVG_REGS['STATUS']) & 2):
            if time.time() - t0 > timeout:
                raise TimeoutError('averager clear not done')

    def avg_status(self, av):
        s = self._av(av).read(AVG_REGS['STATUS'])
        return dict(running=bool(s & 1), clearing=bool(s & 2), read_busy=bool(s & 4), config_valid=bool(s & 8),
                    sat_in=bool(s & 16), sat_acc=bool(s & 32), length=bool(s & 64), abort=bool(s & 128))

    def avg_read6(self, av, space, index):
        """The six RDATA words of one entry (space 'entry', index p * nbins + b), row header
        ('header', p) or status block ('status', 0 or 1)."""
        r = self._av(av)
        r.write(AVG_REGS['RADDR'], (AVG_SPACE.get(space, space) << 28) | index)
        return [r.read(AVG_REGS['RDATA'] + 4 * k) for k in range(6)]

    def avg_counters(self, av):
        acc, late, row, off, ign, fl = self.avg_read6(av, 'status', 0)
        fs = self.avg_read6(av, 'status', 1)
        return dict(accepted=acc, late=late, row=row, off=off, ignored=ign, sat_in=bool(fl & 1),
                    sat_acc=bool(fl & 2), length=bool(fl & 4), abort=bool(fl & 8),
                    first_sat=(fs[0], fs[1]) if fl & 16 else None)

    def avg_row(self, av, p, nbins=None, tries=10):
        """Row p, consistent while windows keep arriving (header, entries, header again: equal
        even sequence numbers). Returns dict count, I, Q, P (int arrays of sums over windows of
        the per-bin values), ovf, bad, seq, and mean = (I + jQ) / count in the averager's
        units (one bin value = round(sum of presum trace samples >> shift))."""
        a = self.averager(av)
        nb = nbins or getattr(self, '_avg_cfg', {}).get(a['name'], {}).get('nbins')
        if nb is None:
            raise ValueError('nbins: configure the averager first (avg_configure) or give it')

        def s64(lo, hi):
            v = (hi << 32) | lo
            return v - (1 << 64) if v >> 63 else v
        for _ in range(tries):
            h1 = self.avg_read6(av, 'header', p)
            if h1[1] & 1:
                continue                     # a window is writing the row
            ent = [self.avg_read6(av, 'entry', p * nb + b) for b in range(nb)]
            h2 = self.avg_read6(av, 'header', p)
            if h2[:3] == h1[:3]:
                I = np.array([s64(e[0], e[1]) for e in ent], dtype=np.int64)
                Q = np.array([s64(e[2], e[3]) for e in ent], dtype=np.int64)
                P = np.array([(e[5] << 32) | e[4] for e in ent], dtype=np.uint64)
                cnt = h1[0]
                mean = (I + 1j * Q) / cnt if cnt else np.full(nb, np.nan + 0j)
                return dict(count=cnt, seq=h1[1], ovf=bool(h1[2] & 1), bad=bool(h1[2] & 2), I=I, Q=Q, P=P, mean=mean)
        raise TimeoutError('averager row %d kept changing over %d tries' % (p, tries))

    def avg_rows(self, av, nrows=None, nbins=None):
        """Every row: (count array, mean complex array nrows x nbins, list of row dicts)."""
        a = self.averager(av)
        cfg = getattr(self, '_avg_cfg', {}).get(a['name'], {})
        nr = nrows or cfg.get('nrows')
        rows = [self.avg_row(av, p, nbins=nbins) for p in range(nr)]
        return np.array([r['count'] for r in rows]), np.array([r['mean'] for r in rows]), rows

    # ------------------------------------------------------------------ conductor
    def cond_load(self, words, verify=True):
        """Hold the conductor and write its program (32-bit words from 0x80000000)."""
        r = self.regions['cond']
        r.write(COND_REGS['CTRL'], 0)
        r.write(COND_REGS['LADDR'], 0)
        for w in words:
            r.write(COND_REGS['LDATA'], w)
            self._cond_wait(r)
        if verify:
            r.write(COND_REGS['LADDR'], 0)
            for k, w in enumerate(words):
                r.write(COND_REGS['LREAD'], 1)
                self._cond_wait(r)
                got = r.read(COND_REGS['RDATA'])
                if got != w:
                    raise RuntimeError('conductor RAM word %d reads 0x%08X, wrote 0x%08X' % (k, got, w))

    def cond_params(self, values):
        """Write the parameter block (sw/qick2.h Q2_PARAMS: RAM end - 2 KB) while the conductor is held."""
        r = self.regions['cond']
        r.write(COND_REGS['CTRL'], 0)
        r.write(COND_REGS['LADDR'], self.desc['conductor']['memory_kb'] * 1024 - PARAMS_OFFSET)
        for v in values:
            r.write(COND_REGS['LDATA'], int(v) & 0xFFFFFFFF)
            self._cond_wait(r)

    def cond_write(self, offset, values):
        """Write 32-bit words into the conductor's RAM from byte ``offset`` on (data of a program: s3_seq's events). Holds the conductor."""
        r = self.regions['cond']
        if offset % 4 or offset + 4 * len(values) > self.desc['conductor']['memory_kb'] * 1024 - PARAMS_OFFSET:
            raise ValueError('the words do not fit below the parameter block')
        r.write(COND_REGS['CTRL'], 0)
        r.write(COND_REGS['LADDR'], offset)
        for v in values:
            r.write(COND_REGS['LDATA'], int(v) & 0xFFFFFFFF)
            self._cond_wait(r)

    def cond_read(self, offset, n):
        """n 32-bit words of the conductor's RAM from byte ``offset`` on (what a program left there). Holds the conductor: after its end."""
        r = self.regions['cond']
        r.write(COND_REGS['CTRL'], 0)
        r.write(COND_REGS['LADDR'], offset)
        out = []
        for _ in range(n):
            r.write(COND_REGS['LREAD'], 1)
            self._cond_wait(r)
            out.append(r.read(COND_REGS['RDATA']))
        return out

    @staticmethod
    def _cond_wait(r, timeout=0.1):
        t0 = time.time()
        while r.read(COND_REGS['STATUS']) & 4:
            if time.time() - t0 > timeout:
                raise TimeoutError('conductor loader busy')

    def cond_run(self, mode=0):
        r = self.regions['cond']
        r.write(COND_REGS['MODE'], mode)
        r.write(COND_REGS['CTRL'], 1)

    def cond_stop(self):
        self.regions['cond'].write(COND_REGS['CTRL'], 0)

    def cond_status(self):
        r = self.regions['cond']
        s = r.read(COND_REGS['STATUS'])
        return dict(running=bool(s & 1), done=bool(s & 2), mark=r.read(COND_REGS['MARK']),
                    nmark=r.read(COND_REGS['NMARK']), npush=r.read(COND_REGS['NPUSH']))

    def cond_result(self, bits):
        """Give the conductor a result (until the readout does, step 3)."""
        self.regions['cond'].write(COND_REGS['RES'], bits & 0xFFFF)


RO_REGS = dict(CTRL=0x00, STATUS=0x04, INFO=0x08, NRES=0x0C, TADDR=0x10, TPINC=0x14, TPHASE=0x18, TNM1=0x1C,
               TCTL=0x20, TTHR_LO=0x24, TTHR_HI=0x28, TWRITE=0x2C, WADDR=0x30, WDATA=0x34, FF_TIME=0x38,
               FF_TAG=0x3C, RES0=0x40, RMODE=0x5C, THR2_LO=0x60, THR2_HI=0x64)
BITS_REGS = dict(ID=0x00, INFO=0x04, CTRL=0x08, STATUS=0x0C, DER0=0x10)      # q2_bits ([player] bits)
BITS_ID = 0x51324249
RO_WINDOW = 1
PARAMS_OFFSET = 2048        # conductor parameter block: RAM end - 2 KB (firmware/qick2/sw/qick2.h)


def tag2(b):
    """Tag bits that send a feedback window's second bit to result bit b ([player] bits)."""
    return 0x2000 | (b & 15) << 9


def ro_word(tpl, t_sys, sub=0, tag=0x8000):
    """Readout window command word (q2_ro): T = system time, idx = template, data = tag << 16 | sub."""
    return ((tag & 0xFFFF) << 16) | (sub & 3) | ((t_sys & ((1 << 48) - 1)) << 32) | (tpl << 152) \
        | (RO_WINDOW << 164) | (1 << 167)


def decode_result(w):
    sx = lambda v: v - (1 << 48) if v >> 47 else v   # noqa: E731
    return dict(tag=w[0] & 0xFFFF, overlap=(w[0] >> 29) & 1, late=(w[0] >> 30) & 1, bit=(w[0] >> 31) & 1, seq=w[1],
                A=w[2] | ((w[3] & 0xFFFF) << 32), I=sx((w[3] >> 16) | (w[4] << 16)), Q=sx(w[5] | ((w[6] & 0xFFFF) << 32)))


def read_hex(path):
    """A program image from firmware/qick2/sw/build.sh (.hex: one word per line)."""
    with open(path) as f:
        return [int(x, 16) for x in f.read().split()]


def _qick2_soc_class():
    """Qick2Soc: defined on demand (it needs pynq and the lab's QickBoxSoc)."""
    from pynq import MMIO
    from ..qick import RFDC
    from ..qickbox import QickBoxSoc

    class Qick2Soc(QickBoxSoc):
        """QickBoxSoc without a tProc, plus ``self.q2`` (a Qick2Core) for a configurator image."""

        def __init__(self, bitfile, description=None, **kwargs):
            desc = load_description(description or os.path.splitext(bitfile)[0] + '.q2.json')
            groups = [[('dac', t) for t in desc['rfdc']['dac_tiles']] + [('adc', t) for t in desc['rfdc']['adc_tiles']]]
            orig = RFDC.map_clocks

            def map_clocks(rf, soc):
                # the converter fabric clocks come from the SystemVerilog top (one root: RF-DAC
                # tile clock), which the .hwh cannot trace: take the groups from the description
                rf._read_freqs()
                rf.cfg['clk_groups'] = groups
            RFDC.map_clocks = map_clocks
            try:
                super().__init__(bitfile=bitfile, no_tproc=True, **kwargs)
            finally:
                RFDC.map_clocks = orig
            self.q2desc = desc
            w = desc['window']
            self.q2 = Qick2Core(MMIO(w['base'], w['range']), desc)
            probs = self.q2.check_identity()
            if probs:
                raise RuntimeError('QICK II image does not match its description: ' + '; '.join(probs))
            self['qick2'] = {k: desc[k] for k in ('name', 'uid', 'cfg_hash', 'clocks')}
            self.tile_sync = None
            if desc['rfdc'].get('mts'):
                # [clocks] tile_sync: after a load, start the fabric clocks on SYSREF and align every converter tile to
                # it; without a load, only check that this was done. Raises TileSyncError when it fails.
                from . import tilesync
                self.tile_sync = tilesync.TileSync(self.q2, tilesync.XrfdcConverters(self.rf))
                if kwargs.get('download', True):
                    self.tile_sync.run(reset=True, why='load')
                else:
                    self.tile_sync.attach()
                self['tile_sync'] = self.tile_sync.record
    return Qick2Soc


def Qick2Soc(bitfile, description=None, **kwargs):
    return _qick2_soc_class()(bitfile, description=description, **kwargs)
