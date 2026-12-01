"""A stand-in for a QICK II image's AXI window, for dry runs of the board tests (no board).

``FakeWindow(desc)`` answers the registers ``Qick2Core`` uses with plausible values: the
system registers from the description, a time base running at the G clock from host time,
idle players and command port, a conductor that "runs" a program by marking and finishing,
and captures that return ``inject``ed tones plus noise. It checks the scripts' logic and
arithmetic only; it models none of the firmware's behaviour.
"""
import time

import numpy as np

from . import top


class FakeWindow:
    def __init__(self, desc, seed=1, noise_lsb=4.0):
        self.desc = desc
        self.wb = desc['window']['base']
        self.by_off = {r['addr'] - self.wb: r for r in desc['regions']}
        self.t_start = time.time()
        self.f_g = desc['clocks']['G_MHz'] * 1e6
        self.mem = {}
        self.tones = []           # (f_MHz, amplitude in ADC LSB) per capture: see inject
        self.rng = np.random.default_rng(seed)
        self.noise = noise_lsb
        self.cap_start = {}
        self.cond = dict(run=0, done=0, nmark=0, mark=0, mode=0, laddr=0, ram={})
        self.writes = []
        self.ro = {}              # per readout: queued fake results (seven words each)
        self.ro_bits = None       # fake bits for windows, cycled (see push_window)

    def inject(self, tones):
        """Tones the fake captures will contain: [(f_MHz, amplitude_lsb)]."""
        self.tones = list(tones)

    def _now(self):
        return int((time.time() - self.t_start) * self.f_g)

    def _region(self, off):
        base = off & ~0xFFFF
        return self.by_off.get(base), off & 0xFFFF

    def read(self, off):
        r, o = self._region(off)
        if r is None:
            return 0xDEADBEEF
        t = r['type']
        if t == 'q2_sys':
            S = top.SYS_REGS
            return {S['ID']: top.SYS_ID, S['VERSION']: 0x00010001, S['CFG_HASH']: int(self.desc['cfg_hash'], 16),
                    S['UID']: int(self.desc['uid'], 16) if self.desc.get('uid') else 0,
                    S['STATUS']: 0x7, S['GCLK_KHZ']: int(round(self.desc['clocks']['G_MHz'] * 1000)),
                    S['TIME_LO']: self._now() & 0xFFFFFFFF, S['TIME_HI']: self._now() >> 32}.get(o, 0)
        if t == 'q2_cmd_sw':
            return {top.CMD_REGS['STATUS']: 0x4, top.CMD_REGS['INFO']: len(self.desc['tones'])}.get(o, 0)
        if t == 'q2_capture':
            k = r['capture']
            if o == top.CAP_REGS['STATUS']:
                return 0x4 if k in self.cap_start else 0
            if o == top.CAP_REGS['T0_LO']:
                return self.cap_start.get(k, 0) & 0xFFFFFFFF
            return 0
        if t == 'q2_capture_data':
            k = r['capture']
            n = o // 4
            x = self._samples(k, 2 * n + 2)
            return (int(x[2 * n]) & 0xFFFF) | ((int(x[2 * n + 1]) & 0xFFFF) << 16)
        if t == 'q2_ro':
            q = self.ro.setdefault(r['readout'], dict(res=[]))
            if o == top.RO_REGS['STATUS']:
                return int(bool(q['res']))
            if o == top.RO_REGS['NRES']:
                return q.get('n', 0)
            if top.RO_REGS['RES0'] <= o < top.RO_REGS['RES0'] + 28 and q['res']:
                return q['res'][0][(o - top.RO_REGS['RES0']) // 4]
            return 0
        if t == 'q2_cond':
            c, R = self.cond, top.COND_REGS
            if o == R['STATUS']:
                return c['run'] | (c['done'] << 1)
            if o == R['RDATA']:
                return c['ram'].get(c['laddr'] - 4, 0)
            return {R['MARK']: c['mark'], R['NMARK']: c['nmark'], R['MODE']: c['mode'], R['INFO']: 0x10E,
                    R['NPUSH']: 4 if c['done'] else 0}.get(o, 0)
        return 0

    def _samples(self, k, n):
        key = ('cap', k)
        if key not in self.mem or len(self.mem[key]) < n:
            cap = self.desc['captures'][k]
            N = cap['words'] * cap['samples_per_word']
            ts = np.arange(N) / (self.desc['clocks']['adc_fs_MSps'] * 1e6)
            x = self.rng.normal(0, self.noise, N)
            for f, a in self.tones:
                x += a * np.cos(2 * np.pi * f * 1e6 * ts + self.rng.uniform(0, 2 * np.pi))
            self.mem[key] = np.clip(np.round(x), -32768, 32767).astype(np.int16)
        return self.mem[key]

    def write(self, off, value):
        self.writes.append((off, value))
        r, o = self._region(off)
        if r is None:
            return
        if r['type'] == 'q2_capture' and o == top.CAP_REGS['CTRL'] and value & 1:
            self.cap_start[r['capture']] = self._now()
            self.mem.pop(('cap', r['capture']), None)
        if r['type'] == 'q2_ro' and o == top.RO_REGS['CTRL'] and value & 1:
            q = self.ro.get(r['readout'])
            if q and q['res']:
                q['res'].pop(0)
        if r['type'] == 'q2_cmd_sw' and o == top.CMD_REGS['PUSH']:
            self._cmd_push()
        if r['type'] == 'q2_cond':
            c, R = self.cond, top.COND_REGS
            if o == R['CTRL']:
                c['run'] = value & 1
                if c['run']:
                    c['nmark'], c['mark'], c['done'] = 2, self._now() + 3000, 1
                else:
                    c['done'] = 0
            elif o == R['LADDR']:
                c['laddr'] = value
            elif o == R['LDATA']:
                c['ram'][c['laddr']] = value
                c['laddr'] += 4
            elif o == R['LREAD']:
                c['laddr'] += 4
            elif o == R['MODE']:
                c['mode'] = value

    def _cmd_push(self):
        """A window pushed to a readout gets a fake result (noise-like I, Q; bit from ro_bits)."""
        cmd = {o: v for (off, v) in self.writes[-8:] for o in [off]}
        base = next(rr['addr'] - self.wb for rr in self.desc['regions'] if rr['type'] == 'q2_cmd_sw')
        tgt = cmd.get(base + top.CMD_REGS['TARGET'])
        nt = len(self.desc['tones'])
        if tgt is None or tgt < nt:
            return
        k = tgt - nt
        q = self.ro.setdefault(k, dict(res=[]))
        q['n'] = q.get('n', 0) + 1
        d0 = cmd.get(base, 0)
        bit = 0
        if self.ro_bits:
            bit = self.ro_bits[(q['n'] - 1) % len(self.ro_bits)]
        I = int(self.rng.normal(0, 1e4)) & ((1 << 48) - 1)
        Q = int(self.rng.normal(0, 1e4)) & ((1 << 48) - 1)
        q['res'].append([(d0 >> 16) | (bit << 31), q['n'] - 1, 0, (I & 0xFFFF) << 16, I >> 16, Q & 0xFFFFFFFF, Q >> 32])

