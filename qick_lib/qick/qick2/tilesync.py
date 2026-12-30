"""RF converter multi-tile sync of a QICK II image built with [clocks] tile_sync (slab/notes/qick2-phase.md 5.1).

The fabric clocks of such an image come from the clock chip and have one phase against its SYSREF. The sync
gives every converter tile a fixed latency against the same SYSREF. ``Qick2Soc`` runs it after every load; it
has to run again after a restart of any tile (``restart_tiles`` does both)::

    soc.tile_sync.record                    # what the last sync found: latencies, offsets, status
    soc.tile_sync.restart_tiles(dac=[0])    # StartUp of these tiles, then a sync of all
    soc.tile_sync.run()                     # sync again. Not while anything plays: the outputs jump

Any failure is a TileSyncError: without the sync the path delay is a new one after each load, which nothing
downstream would notice. The record of the last sync is also kept in the fabric (q2_clkregs, cleared by a load), so
that a process that attaches to the loaded image finds it and leaves the converters as they are.
"""
import os
import time

# q2_clkregs (region "clktree")
CLK_REGS = dict(ID=0x00, STATUS=0x04, CTRL=0x08, NOTE=0x40)
CLK_ID = 0x51324354
NOTE_ID = 0x53594E01      # note[0] of a finished sync; the words after it: _pack

# XRFdc_MultiConverter_Sync status (the driver's names)
STATUS_BITS = {1: 'not supported by this device', 2: 'timeout', 4: 'marker run', 8: 'marker mismatch: the tiles did not agree',
               16: 'a delay beyond the range', 32: 'target latency below the largest latency found', 64: 'converters not ready',
               128: 'DTC code invalid', 512: 'sync not enabled in the image', 2048: 'SYSREF gate error',
               4096: 'SYSREF frequency not measured (is it running?)', 8192: 'bad reference tile'}


class TileSyncError(RuntimeError):
    """The tiles are not synchronised. ``record``: what was found up to there."""

    def __init__(self, msg, record=None):
        super().__init__('tile sync: ' + msg)
        self.record = record or {}


def describe_status(code):
    names = [t for b, t in STATUS_BITS.items() if code & b]
    rest = code & ~sum(STATUS_BITS)
    return ', '.join(names + (['unknown bits 0x%X' % rest] if rest else [])) + ' (status 0x%X)' % code


class XrfdcConverters:
    """The board's RF data converter driver (pynq's xrfdc), as TileSync uses it."""

    def __init__(self, rf):
        self.rf = rf

    def restart(self, kind, tile):
        self.rf._get_tile(kind, tile).StartUp()

    def locked(self):
        return self.rf.clocks_locked()

    @staticmethod
    def _driver():
        import xrfdc
        try:                                    # declared already (boards.py, or an xrfdc patched for it)
            xrfdc._ffi.typeof('XRFdc_MultiConverter_Sync_Config')
        except Exception:
            here = os.path.dirname(os.path.abspath(__file__))
            with open(os.path.join(here, '..', 'ipq_pynq_utils', 'ipq_pynq_utils', 'data', 'xrfdc_cdefs.h')) as f:
                xrfdc._ffi.cdef(f.read())
        return xrfdc._ffi, xrfdc._lib

    def sync(self, kind, tiles, ref, target):
        """One XRFdc_MultiConverter_Sync over the tiles; (status, marker delay, offsets[4], latencies[4])."""
        ffi, lib = self._driver()
        cfg = ffi.new('XRFdc_MultiConverter_Sync_Config *')
        lib.XRFdc_MultiConverter_Init(cfg, ffi.NULL, ffi.NULL, ref)
        cfg.RefTile = ref
        cfg.Tiles = sum(1 << t for t in tiles)
        cfg.SysRef_Enable = 1
        cfg.Target_Latency = target
        st = lib.XRFdc_MultiConverter_Sync(self.rf._instance, lib.XRFDC_DAC_TILE if kind == 'dac' else lib.XRFDC_ADC_TILE, cfg)
        return int(st), int(cfg.Marker_Delay), [int(x) for x in cfg.Offset], [int(x) for x in cfg.Latency]


class TileSync:
    KINDS = ('dac', 'adc')
    LOCK_S = 1.0              # longest wait for the fabric clocks after a reset

    def __init__(self, q2, converters):
        self.q2, self.conv = q2, converters
        self.mts = q2.desc['rfdc']['mts']
        self.reg = q2.regions['clktree']
        self.tiles = {k: [int(t) for t in self.mts[k + '_tiles']] for k in self.KINDS}
        self.record = None

    # ------------------------------------------------------------------ clock tree
    def clock_status(self):
        s = self.reg.read(CLK_REGS['STATUS'])
        d = {n: bool(s >> i & 1) for i, n in enumerate(('locked', 'running', 'aligned', 'sysref', 'pl_clk', 'slip', 'lost'))}
        d['locks'] = s >> 8 & 0xFF
        return d

    def _clock_problem(self, st):
        """What is wrong with the clock tree, first cause first; None: nothing."""
        if not st['pl_clk']:
            return 'no PL_CLK from the clock chip'
        if not st['sysref']:
            return 'no SYSREF at the fabric (the clock chip has to send it all the time, to PL_SYSREF and to the converters)'
        if not st['aligned']:
            return 'the clock divider has not started, although SYSREF is there'
        if not st['locked'] or not st['running']:
            return 'the fabric clock MMCM is not locked'
        if st['slip']:
            return ('SYSREF edges arrive at different phases of the fabric clock: it is sampled at its own edge, or it does '
                    'not come from the same clock chip')
        if st['lost']:
            return 'the fabric clock lost its lock since it was started'
        return None

    def check_clocks(self):
        """TileSyncError unless the clock tree runs, aligned to SYSREF, at the frequency of the description."""
        if self.reg.read(CLK_REGS['ID']) != CLK_ID:
            raise TileSyncError('no clock registers in this image (ID 0x%08X)' % self.reg.read(CLK_REGS['ID']))
        st = self.clock_status()
        bad = self._clock_problem(st)
        if bad:
            raise TileSyncError(bad, dict(clocks=st))
        # PL_CLK is only good for the G clock it makes: count it against this computer's clock
        for _ in range(3):
            a0 = time.perf_counter()
            n0 = self.q2.time()
            a1 = time.perf_counter()
            time.sleep(0.03)
            b0 = time.perf_counter()
            n1 = self.q2.time()
            b1 = time.perf_counter()
            lo, hi = (n1 - n0) / (b1 - a0) / 1e6, (n1 - n0) / (b0 - a1) / 1e6
            if lo * 0.99 <= self.q2.f_g <= hi * 1.01:
                return st
        raise TileSyncError('the G clock runs at %.1f to %.1f MHz, the description says %.2f MHz: PL_CLK is not %.2f MHz'
                            % (lo, hi, self.q2.f_g, self.mts['pl_clk_MHz']), dict(clocks=st))

    def reset_clocks(self):
        """Start the divider and the MMCM again. Every block on the fabric clocks is reset with them, so only
        right after a load, before anything is set up."""
        self.reg.write(CLK_REGS['NOTE'], 0)
        self.reg.write(CLK_REGS['CTRL'], 1)
        time.sleep(0.001)
        t0 = time.time()
        while not self.clock_status()['running']:
            if time.time() - t0 > self.LOCK_S:
                st = self.clock_status()
                raise TileSyncError(self._clock_problem(st) or 'the fabric clocks did not start', dict(clocks=st))
            time.sleep(0.001)
        time.sleep(0.001)

    # ------------------------------------------------------------------ sync
    def run(self, reset=False, why='sync'):
        """Check the clocks (reset: start them again first, and restart every tile on them), then sync the DAC and
        the ADC tiles. Returns the record; TileSyncError on any failure."""
        self.record = None
        self.reg.write(CLK_REGS['NOTE'], 0)
        if reset:
            self.reset_clocks()
            for k in self.KINDS:
                for t in self.tiles[k]:
                    self._restart(k, t)
        rec = dict(version=1, why=why, clocks=self.check_clocks())
        lk = self.conv.locked()
        bad = ['%s tile %d' % (k.upper(), t) for k in self.KINDS for t in self.tiles[k] if not lk[k].get(t)]
        if bad:
            raise TileSyncError('the PLL of %s is not locked' % ', '.join(bad), rec)
        for k in self.KINDS:
            if not self.tiles[k]:
                continue
            ref, target = self.mts['ref_tile'][k], self.mts['target_latency'][k]
            status, marker, off, lat = self.conv.sync(k, self.tiles[k], ref, target)
            rec[k] = dict(tiles=self.tiles[k], ref_tile=ref, target=target, status=status, marker_delay=marker,
                          latency={str(t): lat[t] for t in self.tiles[k]}, offset={str(t): off[t] for t in self.tiles[k]})
            if status:
                raise TileSyncError('%s tiles %s: %s' % (k.upper(), self.tiles[k], describe_status(status)), rec)
        rec['clocks'] = self.check_clocks()              # still running, and SYSREF steady meanwhile
        self._store(rec)
        self.record = rec
        return rec

    def _restart(self, kind, tile):
        try:
            self.conv.restart(kind, tile)
        except Exception as e:
            raise TileSyncError('restart of %s tile %d failed: %s' % (kind.upper(), tile, e))

    def restart_tiles(self, dac=(), adc=()):
        """StartUp of these tiles, then a sync of all tiles."""
        self.reg.write(CLK_REGS['NOTE'], 0)
        for k, ts in (('dac', dac), ('adc', adc)):
            for t in ts:
                self._restart(k, int(t))
        return self.run(why='tile restart')

    def attach(self):
        """For an image that is already loaded: the record of its last sync, with the clocks checked. The
        converters are left alone. If no sync ran since the load (another program loaded it), it runs now."""
        rec = self._stored()
        if rec is None:
            return self.run(reset=True, why='first use of a loaded image')
        rec['clocks'] = self.check_clocks()
        self.record = rec
        return rec

    # ------------------------------------------------------------------ the record in the fabric
    def _pack(self, rec):
        """Twelve words: targets, marker delays, latencies and offsets by tile, 16 bits each, and their sum."""
        v = []
        for f in ('target', 'marker_delay'):
            v += [rec.get(k, {}).get(f, 0) for k in self.KINDS]
        for f in ('latency', 'offset'):
            for k in self.KINDS:
                v += [rec.get(k, {}).get(f, {}).get(str(t), 0) for t in range(4)]
        if any(not -32768 <= x < 32768 for x in v):
            return None
        w = [(a & 0xFFFF) | (b & 0xFFFF) << 16 for a, b in zip(v[::2], v[1::2])]
        return [NOTE_ID] + w + [(sum(w) ^ 0xFFFFFFFF) & 0xFFFFFFFF]

    def _store(self, rec):
        w = self._pack(rec)
        if w is None:                 # out of range: not kept, an attaching process syncs again
            return
        for i in list(range(1, len(w))) + [0]:           # the ID last
            self.reg.write(CLK_REGS['NOTE'] + 4 * i, w[i])

    def _stored(self):
        n = [self.reg.read(CLK_REGS['NOTE'] + 4 * i) for i in range(12)]
        if n[0] != NOTE_ID or n[11] != (sum(n[1:11]) ^ 0xFFFFFFFF) & 0xFFFFFFFF:
            return None
        v = []
        for w in n[1:11]:
            v += [x - 0x10000 if x >> 15 else x for x in (w & 0xFFFF, w >> 16)]
        rec = dict(version=1, why='found: synced by an earlier process')
        for i, k in enumerate(self.KINDS):
            if self.tiles[k]:
                rec[k] = dict(tiles=self.tiles[k], ref_tile=self.mts['ref_tile'][k], target=v[i], status=0, marker_delay=v[2 + i],
                              latency={str(t): v[4 + 4 * i + t] for t in self.tiles[k]},
                              offset={str(t): v[12 + 4 * i + t] for t in self.tiles[k]})
        return rec
