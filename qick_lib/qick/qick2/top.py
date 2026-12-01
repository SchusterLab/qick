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

import numpy as np

from . import player_drv as drv

SYS_ID = 0x51325450       # "Q2TP"

# q2_sys
SYS_REGS = dict(ID=0x00, VERSION=0x04, CFG_HASH=0x08, UID=0x0C, CTRL=0x10, STATUS=0x14, TIME_LO=0x18,
                TIME_HI=0x1C, FLAGS=0x20, GCLK_KHZ=0x24, NTZ=0x28)
# q2_cmd_sw
CMD_REGS = dict(DATA0=0x00, TARGET=0x18, PUSH=0x1C, STATUS=0x20, NPUSH=0x24, INFO=0x28, NBAD=0x2C)
# q2_capture
CAP_REGS = dict(CTRL=0x00, START_LO=0x04, START_HI=0x08, LEN=0x0C, STATUS=0x10, INFO=0x14, T0_LO=0x18, T0_HI=0x1C)
# q2_cond (PS side)
COND_REGS = dict(CTRL=0x00, STATUS=0x04, LADDR=0x08, LDATA=0x0C, LREAD=0x10, RDATA=0x14, MARK=0x18, NMARK=0x1C,
                 MODE=0x20, RES=0x24, INFO=0x28, NPUSH=0x2C)
# axis_sg_b_v1 (the v6 register map: envelope load)
GEN_REGS = dict(START_ADDR=0x00, WE=0x04)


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
        self.player_offset = desc.get('player_offset', 20)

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
        return p

    def time(self):
        """System time, G cycles since the last time zero (TIME_LO read latches TIME_HI)."""
        lo = self.sys.read(SYS_REGS['TIME_LO'])
        return lo | (self.sys.read(SYS_REGS['TIME_HI']) << 32)

    def time_zero(self, timeout=0.1):
        self.sys.write(SYS_REGS['CTRL'], 1)
        t0 = time.time()
        while self.sys.read(SYS_REGS['STATUS']) & 8:       # request still crossing
            if time.time() - t0 > timeout:
                raise TimeoutError('time zero not acknowledged')

    def flags(self):
        """Sticky flags: {'clip<i>': bool} per channel."""
        f = self.sys.read(SYS_REGS['FLAGS'])
        return {k: bool((f >> i) & 1) for i, k in enumerate(sorted(self.desc['flags'], key=lambda s: int(s[4:])))}

    def clear_flags(self):
        self.sys.write(SYS_REGS['CTRL'], 2)

    # ------------------------------------------------------------------ tones
    def tone(self, name_or_index):
        for t in self.desc['tones']:
            if t['index'] == name_or_index or t['name'] == name_or_index:
                return t
        raise KeyError('no tone %r; tones: %s' % (name_or_index, [t['name'] for t in self.desc['tones']]))

    def player(self, tone):
        return drv.Player(self.regions['player%d' % self.tone(tone)['index']])

    def freq_word(self, f_mhz):
        """Generator frequency word for f_mhz at the DAC rate (full band, first Nyquist zone
        for 0 < f < fs/2)."""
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

    def load_tables(self, tone, tables):
        p = self.player(tone)
        p.load(tables)
        p.release()

    def push(self, tone, word):
        """A 168-bit player command word to `tone` through the software command port."""
        c = self.regions['cmd']
        for k in range(6):
            c.write(CMD_REGS['DATA0'] + 4 * k, (word >> (32 * k)) & 0xFFFFFFFF)
        c.write(CMD_REGS['TARGET'], self.tone(tone)['index'])
        c.write(CMD_REGS['PUSH'], 1)
        st = c.read(CMD_REGS['STATUS'])
        if st & 2:
            c.write(CMD_REGS['STATUS'], 2)
            raise RuntimeError('command port FIFO was full: the word was dropped')

    def start_at(self, tone, block, t_sys):
        """Start `block` of `tone`'s tables at system time t_sys."""
        self.push(tone, drv.cmd_start_at(block, t_sys + self.player_offset))

    # ------------------------------------------------------------------ captures
    def capture(self, name_or_index):
        for c in self.desc['captures']:
            if c['index'] == name_or_index or c['name'] == name_or_index:
                return c
        raise KeyError('no capture %r' % (name_or_index,))

    def capture_arm(self, cap, t_start, nwords=None):
        c = self.capture(cap)
        n = c['words'] if nwords is None else int(nwords)
        if not 1 <= n <= c['words']:
            raise ValueError('nwords 1..%d' % c['words'])
        r = self.regions['cap%d' % c['index']]
        r.write(CAP_REGS['START_LO'], t_start & 0xFFFFFFFF)
        r.write(CAP_REGS['START_HI'], (t_start >> 32) & 0xFFFF)
        r.write(CAP_REGS['LEN'], n - 1)
        r.write(CAP_REGS['CTRL'], 1)

    def capture_status(self, cap):
        r = self.regions['cap%d' % self.capture(cap)['index']]
        s = r.read(CAP_REGS['STATUS'])
        return dict(armed=bool(s & 1), writing=bool(s & 2), done=bool(s & 4), late=bool(s & 8),
                    t0=r.read(CAP_REGS['T0_LO']) | (r.read(CAP_REGS['T0_HI']) << 32))

    def capture_read(self, cap, nwords=None, timeout=1.0):
        """Wait for the capture, return (samples int16 array, t0 system time of sample 0)."""
        c = self.capture(cap)
        n = c['words'] if nwords is None else int(nwords)
        t1 = time.time()
        while True:
            st = self.capture_status(cap)
            if st['done']:
                break
            if time.time() - t1 > timeout:
                raise TimeoutError('capture %s not done: %s' % (c['name'], st))
        d = self.regions['cap%d_data' % c['index']]
        words = np.array([d.read(4 * k) for k in range(n * c['samples_per_word'] // 2)], dtype=np.uint32)
        x = np.empty(2 * len(words), dtype=np.int16)
        x[0::2] = (words & 0xFFFF).astype(np.uint16).view(np.int16)
        x[1::2] = (words >> 16).astype(np.uint16).view(np.int16)
        return x, st['t0']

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
    return Qick2Soc


def Qick2Soc(bitfile, description=None, **kwargs):
    return _qick2_soc_class()(bitfile, description=description, **kwargs)
