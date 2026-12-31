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


class FakeConverters:
    """The RF converters as qick2.tilesync sees them. A tile's latency is a new random one at each restart and the
    target after a sync; ``delay[kind, tile]`` is the present one, in samples. ``fail``: {kind: status} of the sync."""

    def __init__(self, seed=1):
        self.rng = np.random.default_rng(seed)
        self.delay = {(k, t): self._new() for k in ('dac', 'adc') for t in range(4)}
        self.fail, self.unlocked, self.calls = {}, set(), []

    def _new(self):
        return int(self.rng.integers(200, 264))

    def restart(self, kind, tile):
        self.calls.append(('restart', kind, tile))
        self.delay[kind, tile] = self._new()

    def locked(self):
        return {k: {t: (k, t) not in self.unlocked for t in range(4)} for k in ('dac', 'adc')}

    def sync(self, kind, tiles, ref, target):
        self.calls.append(('sync', kind, tuple(tiles), ref, target))
        lat = [self.delay[kind, t] if t in tiles else 0 for t in range(4)]
        st = self.fail.get(kind, 0) or (8192 if ref not in tiles else 32 if 0 <= target < max(lat) else 0)
        if st:
            return st, 0, [0] * 4, [0] * 4
        to = target if target >= 0 else max(lat)
        for t in tiles:
            self.delay[kind, t] = to
        return 0, 15, [to - lat[t] if t in tiles else 0 for t in range(4)], lat


class FakeWindow:
    def __init__(self, desc, seed=1, noise_lsb=4.0):
        self.desc = desc
        self.wb = desc['window']['base']
        self.by_off = {r['addr'] - self.wb: r for r in desc['regions']}
        # system time starts T0_S in (a board's time counts from its last time zero, usually long
        # before a script): a time added to itself is then seconds ahead, which _far catches
        self.t_start = time.time() - self.T0_S
        self.f_g = desc['clocks']['G_MHz'] * 1e6
        self.mem = {}
        self.tones = []           # (f_MHz, amplitude in ADC LSB) per capture: see inject
        self.rng = np.random.default_rng(seed)
        self.noise = noise_lsb
        self.cap_start = {}
        self.cap_late = {}
        self.cap_req = {}         # START written per capture (lo, hi)
        self.cond = dict(run=0, done=0, nmark=0, mark=0, mode=0, laddr=0, ram={})
        self.writes = []
        self.str_reg, self.str_tab, self.str_bursts = {}, {}, 0      # q2_stream: BASE and LEN, the table, BURSTS
        self.ro = {}              # per readout: queued fake results (seven words each)
        self.ro_bits = None       # fake bits for windows, cycled (see push_window)
        self.ro_model = None      # or a callable (readout, tag) -> (I, Q, bit): a planted single-shot response
        self.page = {}            # q2_rawcap PAGE per capture
        self.avg = {}             # per averager: registers, rows' window counts
        self.dig = {}             # (trigger output, offset): q2_dig registers as written
        self.dacopt = {}          # per channel: q2_dacopt registers (written values; APPLY counts)
        self.bits = {}            # q2_bits registers
        self.clk_fault = None     # q2_clkregs ([clocks] tile_sync): no_pl_clk, no_sysref, no_lock, slip or lost
        self.clk = dict(locks=1, note={})
        self.planted = {}         # per averager: per-row mean bin value (complex), see plant_rows

    def plant_rows(self, av, means):
        """Averager av's rows will read as these per-row mean bin values (complex, in the
        averager's units) plus noise, instead of noise only (a planted response for dry runs)."""
        self.planted[av] = np.asarray(means, dtype=complex).ravel()
        self.avg.setdefault(av, dict(regs={}, count={}, acc=0, row=0, raddr=0))['ent'] = {}

    def inject(self, tones):
        """Tones the fake captures will contain: [(f_MHz, amplitude_lsb)] with a new random phase
        in every capture, or (f_MHz, amplitude_lsb, phase_deg): coherent with system time (phase
        phase_deg at ADC sample 0 of time zero), as a tone from a generator through converters of
        fixed latency."""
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
        if t in ('q2_capture', 'q2_rawcap'):
            k = r['capture']
            cap = self.desc['captures'][k]
            if o == top.CAP_REGS['STATUS']:
                return (0x4 | (8 if self.cap_late.get(k) else 0)) if k in self.cap_start else 0
            if o == top.CAP_REGS['T0_LO']:
                return self.cap_start.get(k, 0) & 0xFFFFFFFF
            if o == top.CAP_REGS['T0_HI']:
                return self.cap_start.get(k, 0) >> 32
            if o == top.CAP_REGS['INFO']:
                v = 8 | ((cap['words'].bit_length() - 1) << 8) | (16 << 16)
                return v | ((1 << 29) | (1 << 28) | (cap.get('RL', 4) << 24) if t == 'q2_rawcap' else 0)
            if o == top.CAP_REGS['PAGE']:
                return self.page.get(k, 0)
            return 0
        if t in ('q2_capture_data', 'q2_rawcap_data'):
            k = r['capture']
            cap = self.desc['captures'][k]
            n = o // 4 + (self.page.get(k, 0) * cap.get('page_words', cap['words']) * 4 if t == 'q2_rawcap_data' else 0)
            x = self._samples(k, 2 * n + 2)
            return (int(x[2 * n]) & 0xFFFF) | ((int(x[2 * n + 1]) & 0xFFFF) << 16)
        if t == 'q2_avg':
            return self._avg_read(r, o)
        if t == 'q2_dig':
            from . import trig
            np_ = len(self.desc['triggers'][r['trigger']]['pins'])
            if o == trig.REGS['STATUS']:                                # idle or forced: no pulses are simulated here
                t = self.desc['triggers'][r['trigger']]
                f = self.dig.get((r['trigger'], trig.REGS['FORCE']), 0)
                return (f >> 16 & f & 0xFF) ^ self.dig.get((r['trigger'], trig.REGS['INVERT']), trig.mask(t, t.get('invert', [])))
            return {trig.REGS['ID']: trig.DIG_ID, trig.REGS['INFO']: np_ | self.desc['triggers'][r['trigger']]['delay_clocks'] << 8}.get(
                o, self.dig.get((r['trigger'], o), 0))
        if t == 'q2_dacopt':
            from . import dacopt as DO
            if o == DO.REG['ID']:
                return DO.ID
            if o == DO.REG['STATUS']:
                return 0
            return self.dacopt.get(r['channel'], {}).get(o, 0)
        if t == 'q2_ro':
            q = self.ro.setdefault(r['readout'], dict(res=[]))
            if o == top.RO_REGS['STATUS']:
                return int(bool(q['res']))
            if o == top.RO_REGS['NRES']:
                return q.get('n', 0)
            if top.RO_REGS['RES0'] <= o < top.RO_REGS['RES0'] + 28 and q['res']:
                return q['res'][0][(o - top.RO_REGS['RES0']) // 4]
            return 0
        if t == 'q2_bits':
            return {top.BITS_REGS['ID']: top.BITS_ID, top.BITS_REGS['STATUS']: 0}.get(o, self.bits.get(o, 0))
        if t == 'q2_clkregs':
            from . import tilesync as TS
            st = {None: 0x1F, 'no_pl_clk': 0x00, 'no_sysref': 0x10, 'no_lock': 0x1C, 'slip': 0x3F, 'lost': 0x5F}[self.clk_fault]
            return {TS.CLK_REGS['ID']: TS.CLK_ID, TS.CLK_REGS['STATUS']: st | self.clk['locks'] << 8}.get(o, self.clk['note'].get(o, 0))
        if t == 'q2_stream':                  # stream_drv.REGS; READY: every tone (no player runs here)
            return {0x00: 0x51325354, 0x04: 0x01101000 | len(self.desc['tones']), 0x08: 1,
                    0x0C: (1 << len(self.desc['tones'])) - 1, 0x1C: self.str_bursts}.get(o, 0)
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
            fs = self.desc['clocks']['adc_fs_MSps']
            n0 = self.cap_start.get(k, 0) * int(round(fs / self.desc['clocks']['G_MHz']))   # ADC sample of T0
            for tone in self.tones:
                f, a = tone[:2]
                if len(tone) > 2:
                    c0 = (f / fs * n0) % 1.0
                    x += a * np.cos(2 * np.pi * ((c0 + f / fs * np.arange(N)) % 1.0) + np.radians(tone[2]))
                else:
                    x += a * np.cos(2 * np.pi * f * 1e6 * ts + self.rng.uniform(0, 2 * np.pi))
            self.mem[key] = np.clip(np.round(x), -32768, 32767).astype(np.int16)
        return self.mem[key]

    def write(self, off, value):
        self.writes.append((off, value))
        r, o = self._region(off)
        if r is None:
            return
        if r['type'] == 'q2_rawcap' and o == top.CAP_REGS['PAGE']:
            self.page[r['capture']] = value
        if r['type'] == 'q2_bits':
            self.bits[o] = value
        if r['type'] == 'q2_clkregs':
            if o >= 0x40:
                self.clk['note'][o] = value
            elif o == 0x08 and value & 1:
                self.clk['locks'] = (self.clk['locks'] + 1) & 0xFF
        if r['type'] == 'q2_stream':
            self.str_reg[o] = value
            if o == 0x18:
                self.str_tab[(value >> 4 & 0xFF, value & 15)] = (self.str_reg.get(0x10, 0), self.str_reg.get(0x14, 0))
        if r['type'] == 'q2_avg':
            self._avg_write(r, o, value)
        if r['type'] == 'q2_dig':
            self.dig[r['trigger'], o] = value
        if r['type'] == 'q2_dacopt':
            from . import dacopt as DO
            d = self.dacopt.setdefault(r['channel'], {})
            if o == DO.REG['APPLY']:
                d['applied'] = d.get('applied', 0) + 1
                d['active'] = {k: d.get(v, 0) for k, v in DO.REG.items()}
            else:
                mask = {DO.REG['CTRL']: 0xFFF, DO.REG['OFFSET']: 0xFFFF, DO.REG['HALF']: 0xFFFFFF,
                        DO.REG['STEP']: 0xFFFF}.get(o, 0xFFFFFFFF)
                d[o] = value & mask
        if r['type'] in ('q2_capture', 'q2_rawcap') and o in (top.CAP_REGS['START_LO'], top.CAP_REGS['START_HI']):
            lo, hi = self.cap_req.get(r['capture'], (0, 0))
            self.cap_req[r['capture']] = (value, hi) if o == top.CAP_REGS['START_LO'] else (lo, value)
        if r['type'] in ('q2_capture', 'q2_rawcap') and o == top.CAP_REGS['CTRL'] and value & 1:
            # as q2_capture: starts at its time, or at once (late bit) if that time has passed
            lo, hi = self.cap_req.get(r['capture'], (0, 0))
            want, now = lo | (hi << 32), self._now()
            self._far(want, now, 'capture %s start' % r['capture'])
            self.cap_start[r['capture']] = max(want, now)
            self.cap_late[r['capture']] = now > want
            self.mem.pop(('cap', r['capture']), None)
        if r['type'] == 'q2_ro' and o == top.RO_REGS['RMODE']:
            self.ro.setdefault(r['readout'], dict(res=[]))['rmode'] = value & 1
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
            elif o == R['RES']:
                # s2_test.c: the second start (and mark) 0.1 s after the result
                c['mark'] = (self._now() + int(0.1 * self.f_g)) & 0xFFFFFFFF

    FAR_S = 2.0
    T0_S = 5.0

    def _far(self, t, now, what):
        """A time more than FAR_S ahead is a scheduling bug (e.g. time() added to a time that
        already includes it): on the board such a window holds the readout's queue until then,
        and every later window is dropped (as on BF1 with image U2, q2t07 held rows)."""
        if t - now > self.FAR_S * self.f_g:
            raise RuntimeError('fake window: %s at system time %d, %.1f s ahead of now (%d): a time added twice?'
                               % (what, t, (t - now) / self.f_g, now))

    def _cmd_push(self):
        """A window pushed to a readout gets a fake result (noise-like I, Q; bit from ro_bits)."""
        cmd = {o: v for (off, v) in self.writes[-8:] for o in [off]}
        base = next(rr['addr'] - self.wb for rr in self.desc['regions'] if rr['type'] == 'q2_cmd_sw')
        tgt = cmd.get(base + top.CMD_REGS['TARGET'])
        nt = len(self.desc['tones'])
        if tgt is None or not nt <= tgt < nt + len(self.desc.get('readouts', [])):
            return
        k = tgt - nt
        d0w = cmd.get(base, 0)
        self._far(cmd.get(base + 4, 0) | ((cmd.get(base + 8, 0) & 0xFFFF) << 32), self._now(), 'readout %d window' % k)
        for a in self.desc.get('averagers', []):
            st = self.avg.get(a['name'])
            if a['readout'] == k and st and st['regs'].get(0, 0) & 1 and not (d0w >> 30) & 3:
                p = (d0w >> 16) & 0x7FFF
                if p < st['regs'].get(top.AVG_REGS['NROWS'], 0):
                    st['count'][p] = st['count'].get(p, 0) + 1
                    st['acc'] += 1
                else:
                    st['row'] += 1
        q = self.ro.setdefault(k, dict(res=[]))
        if q.get('rmode') and not (d0w >> 30) & 3:
            return                        # RMODE: an averaged window's result skips the FIFO
        q['n'] = q.get('n', 0) + 1
        d0 = cmd.get(base, 0)
        bit = 0
        if self.ro_bits:
            bit = self.ro_bits[(q['n'] - 1) % len(self.ro_bits)]
        if self.ro_model is not None:
            i_, q_, bit = self.ro_model(k, (d0 >> 16) & 0xFFFF)
            I, Q = int(round(i_)) & ((1 << 48) - 1), int(round(q_)) & ((1 << 48) - 1)
        else:
            I = int(self.rng.normal(0, 1e4)) & ((1 << 48) - 1)
            Q = int(self.rng.normal(0, 1e4)) & ((1 << 48) - 1)
        q['res'].append([(d0 >> 16) | (bit << 31), q['n'] - 1, 0, (I & 0xFFFF) << 16, I >> 16, Q & 0xFFFFFFFF, Q >> 32])


    # ------------------------------------------------------------------ q2_avg stand-in
    def _avg_state(self, r):
        a = next(x for x in self.desc['averagers'] if x['name'] == r['name'])
        return a, self.avg.setdefault(a['name'], dict(regs={}, count={}, acc=0, row=0, raddr=0))

    def _avg_write(self, r, o, value):
        a, st = self._avg_state(r)
        A = top.AVG_REGS
        if o == A['CMD'] and value & 1:
            st['count'], st['acc'], st['row'], st['ent'] = {}, 0, 0, {}
        elif o == A['RADDR']:
            st['raddr'] = value
        else:
            st['regs'][o] = value

    def _avg_read(self, r, o):
        a, st = self._avg_state(r)
        A, g = top.AVG_REGS, st['regs']
        nb, nr = g.get(A['NBINS'], 0), g.get(A['NROWS'], 0)
        if o == A['STATUS']:
            ok = 1 <= nb and 1 <= nr <= a['rows_max'] and nb * nr <= a['entries']
            return (g.get(A['CTRL'], 0) & 1) | (int(ok) << 3)
        if o == A['INFO']:
            return a['AW'] | (a['RB'] << 8) | (a['RL'] << 16) | (int(a['mem'] == 'ultra') << 20) | (a['version'] << 24)
        if o in (A['CTRL'], A['NBINS'], A['NROWS'], A['PRESUM'], A['SHIFT']):
            return g.get(o, 0)
        if o == A['RADDR']:
            return st['raddr']
        if A['RDATA'] <= o < A['RDATA'] + 24:
            k = (o - A['RDATA']) // 4
            space, idx = (st['raddr'] >> 28) & 3, st['raddr'] & 0xFFFFFFF
            if space == 1:
                n = st['count'].get(idx, 0)
                return [n, 2 * n, 0, 0, 0, 0][k]
            if space == 2:
                return ([st['acc'], 0, st['row'], 0, 0, 0] if idx == 0 else [0] * 6)[k]
            p = idx // nb if nb else 0
            n = st['count'].get(p, 0)
            ent = st.setdefault('ent', {})
            if (idx, n) not in ent:   # one draw per entry, so its six words agree (sums can be negative)
                pl = self.planted.get(a['name'])
                m = pl[p] if pl is not None and p < len(pl) else 0j
                v = [int(round(n * m.real + self.rng.normal(0, 100 * max(n, 1) ** 0.5))),
                     int(round(n * m.imag + self.rng.normal(0, 100 * max(n, 1) ** 0.5)))]
                ent[(idx, n)] = [v[0] & 0xFFFFFFFF, (v[0] >> 32) & 0xFFFFFFFF, v[1] & 0xFFFFFFFF,
                                 (v[1] >> 32) & 0xFFFFFFFF, (n * 10000) & 0xFFFFFFFF, 0]
            return ent[(idx, n)][k]
        return 0
