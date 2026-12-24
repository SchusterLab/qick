#!/usr/bin/env python3
"""Q2DDR measure the ZCU216's PL DDR4 under the QICK II streaming pattern (image qick2-ddr-bench).

Fills the 4 GiB with a pattern, reads it all back, then measures: latency without load; read rate
with every reader as fast as it goes; and the streaming pattern (16 channel rings and the
conductor, paced, with and without a writer that takes the memory in 2 us pieces): the highest
rate without an underrun, how far the rings fall, and what depth is enough. Every byte read is
compared with what was written. Notes: slab/notes/qick2-ddr-bench.md.

Exit code: 0 no data error, 1 data, response or protocol errors (or the self-check failed),
2 the script or the board failed, 3 wrong image or the memory did not calibrate. Rates and
underruns do not decide pass or fail: they are the result. The image has no converters and drives
no output pin except the DDR4's.
"""
import argparse
import json
import os
import sys
import time
import traceback

import numpy as np

import q2_harness as Q

H = Q.H
F_UI = 333.25e6                       # memory controller user clock, Hz (32 bytes per cycle: 10.66 GB/s)
SEED_A, SEED_W = 0x51C0DE01, 0x0DDBA115
REGION = 27                           # log2 bytes per reader: 17 x 128 MiB
WBASE, WREGION = 0xC0000000, 28       # the writer's own 256 MiB
NR, COND = 17, 16                     # readers; the last one stands for the conductor
KEYS = ['cyc_lo', 'cyc_hi', 'beats_lo', 'beats_hi', 'wbeats_lo', 'wbeats_hi', 'checked_lo', 'checked_hi',
        'lat_first', 'lat_min', 'lat_max', 'lat_last_max', 'lat_sum_lo', 'lat_sum_hi', 'lat_cnt', 'gap_max',
        'err_beats', 'err_lanes', 'err_addr', 'err_xor', 'err_rresp', 'err_bresp', 'err_proto', 'prefill',
        'primed', 'inflight', 'wbursts', 'wdropped', 'arstall']
ERRS = ('err_beats', 'err_rresp', 'err_bresp', 'err_proto')


class Gen:
    """The traffic generator's registers. io: read(offset), write(offset, value)."""

    def __init__(self, io):
        self.io = io

    def reader(self, r, base=0, start=0, bpc=0.0, burst=1024, out=4, jump=0, en=True):
        """bpc: drain in bytes per clock (0: no ring, as fast as it goes). jump: random jump every
        this many bursts (0: sequential)."""
        a, blog = 0x800 + 0x40 * r, int(np.log2(burst // 32))
        for k, v in enumerate((base, start, int(round(bpc * 65536)),
                               (jump << 16) | (out << 8) | (blog << 4) | int(en))):
            self.io.write(a + 4 * k, v)

    def off(self):
        for r in range(NR):
            self.io.write(0x80C + 0x40 * r, 0)

    def start(self, seconds=0.1, ring=16384, prime=None, seed=SEED_A, region=REGION, fill=0, wbase=WBASE, wregion=WREGION,
              wburst=1024, wchunk=0, wperiod=0, wevery=0, lat_shift=4, gap_shift=2):
        w = self.io.write
        d = max(4, int(seconds * F_UI))
        prime = max(1024, ring - 2048) if prime is None else prime
        for a, v in ((0x10, int(fill > 0)), (0x14, seed), (0x18, SEED_A if fill else SEED_W), (0x1C, ring), (0x20, prime),
                     (0x24, d & 0xFFFFFFFF), (0x28, d >> 32), (0x2C, region), (0x30, (gap_shift << 8) | lat_shift), (0x34, 400),
                     (0x38, wbase), (0x3C, wregion), (0x40, (wchunk << 16) | int(np.log2(wburst // 32))), (0x44, wperiod),
                     (0x48, wevery), (0x4C, fill), (0x50, 0x1234567), (0x08, 1)):
            w(a, v)

    def finish(self, timeout):
        t0 = time.time()
        while not self.io.read(0x0C) & 1:
            if time.time() - t0 > timeout:
                self.io.write(0x08, 2)
                time.sleep(0.05)
                s = self.io.read(0x0C)
                raise RuntimeError('the run did not end in %.1f s (status 0x%08X after stop, in flight 0x%08X): %s' % (
                    timeout, s, self.io.read(0x80 + 4 * 25), 'the readers never filled their rings' if s & 1 else
                    'the memory stopped answering; load the image again'))
            time.sleep(0.002)

    def result(self, hist=True):
        rd = self.io.read
        d = {k: rd(0x80 + 4 * i) for i, k in enumerate(KEYS)}
        for k in ('cyc', 'beats', 'wbeats', 'checked', 'lat_sum'):
            d[k] = d.pop(k + '_lo') | d.pop(k + '_hi') << 32
        d['readers'] = []
        for r in range(NR):
            if not rd(0x80C + 0x40 * r) & 1:
                continue
            v = [rd(0x820 + 0x40 * r + 4 * k) for k in range(8)]
            d['readers'].append(dict(r=r, paced=rd(0x808 + 0x40 * r) != 0, level_min=v[0] - (v[0] >> 31 << 32), underruns=v[1],
                                     underrun_cyc=v[2], first_underrun_cyc=v[3], wait_max=v[4], lat_max=v[5],
                                     beats=v[6] | v[7] << 32))
        if hist:
            d['lat_hist'] = [rd(0x1000 + 4 * i) for i in range(64)]
            d['gap_hist'] = [rd(0x1100 + 4 * i) for i in range(64)]
        return d


class Fake:
    """Dry run: registers with a crude memory behind them (a fixed efficiency and one worst stall).
    Its numbers mean nothing; it exercises this script. corrupt: every run reports a data error."""

    def __init__(self, corrupt=False):
        self.m, self.corrupt = {0: 0x44445242, 4: 0x01114020}, corrupt

    def read(self, a):
        return int(self.m.get(a, 0)) & 0xFFFFFFFF

    def write(self, a, v):
        self.m[a] = int(v) & 0xFFFFFFFF
        if a == 8 and v & 1:
            self.run()

    def run(self):
        m, g = self.m, lambda k: self.m.get(k, 0)
        for a in list(m):
            if 0x80 <= a < 0x100 or 0x1000 <= a or (0x800 <= a < 0x1000 and a & 0x20):
                m[a] = 0
        cyc = g(0x24) | g(0x28) << 32
        put = lambda k, v: m.__setitem__(0x80 + 4 * KEYS.index(k), int(v) & 0xFFFFFFFF)
        put2 = lambda k, v: (put(k + '_lo', v), put(k + '_hi', int(v) >> 32))
        put2('cyc', cyc)
        m[0x0C] = 0x10501
        if g(0x10):
            put2('cyc', g(0x4C) * 40), put2('wbeats', g(0x4C) * 32), put('wbursts', g(0x4C))
            return
        on = [r for r in range(NR) if g(0x80C + 0x40 * r) & 1]
        rate = {r: g(0x808 + 0x40 * r) / 65536 for r in on}
        wr = (g(0x40) >> 16) * 1024 / g(0x44) if g(0x44) else 0.0
        cap, need = 32 * 0.72 - wr, sum(rate.values())
        free = [r for r in on if not rate[r]]
        got = {r: (cap / len(free) if not rate[r] else rate[r] * min(1.0, cap / need)) for r in on}
        beats, ring = 0, g(0x1C)
        for r in on:
            b, a = int(got[r] * cyc / 32), 0x820 + 0x40 * r
            lvl = ring - 1024 - rate[r] * 900 if need <= cap else -min(2 ** 22, (need - cap) / len(on) * cyc)
            late = rate[r] > 0 and lvl < 0
            for k, v in enumerate((lvl if rate[r] else 0x7FFFFF, late, 1000 * late, 5000 if late else -1, 200, 900, b, b >> 32)):
                m[a + 4 * k] = int(v) & 0xFFFFFFFF
            beats += b
        if g(0x2C) == 0:
            beats = max(beats, 2 ** 27)
        n = beats // 32
        put2('beats', beats), put2('checked', beats), put('wbursts', wr * cyc / 1024), put2('wbeats', wr * cyc / 32)
        put('lat_first', 60), put('lat_min', 55), put('lat_max', 900), put('lat_last_max', 930), put2('lat_sum', n * 80)
        put('lat_cnt', n), put('gap_max', 170)
        m[0x1000 + 4 * 5], m[0x1100 + 4 * 40] = n, 100
        want = SEED_W if g(0x800) == WBASE else SEED_A
        put('err_beats', beats if g(0x14) != want else int(self.corrupt))


class Bench:
    def __init__(self, args, res, gen):
        self.a, self.res, self.g = args, res, gen
        self.rows, self.t0 = [], time.time()
        self.rng = np.random.default_rng(1)
        self.max_reads = {}

    # ---- one run
    def readers(self, n, layout, gbps=None, burst=1024, out=4, conductor=False, fast=None):
        """n channel readers; layout: aligned (sequential, all start at offset 0: every reader wants the
        same bank), seq (sequential from random offsets), jump16k (a random place every 16 KB),
        random (a random place every burst). gbps: total of the channels, None: unpaced.
        fast: this rate for channel 0 alone, the others share the rest."""
        self.g.off()
        jump = {'aligned': 0, 'seq': 0, 'jump16k': max(1, 16384 // burst), 'random': 1}[layout]
        for r in range(n):
            start = 0 if layout == 'aligned' else int(self.rng.integers(0, 1 << (REGION - 12))) << 12
            rate = 0.0 if gbps is None else gbps / n if fast is None else fast if r == 0 else (gbps - fast) / (n - 1)
            self.g.reader(r, r << REGION, start, rate * 1e9 / F_UI, burst, out, jump)
        if conductor:                       # 64-byte reads at random places, one at a time, 50 MB/s
            self.g.reader(COND, COND << REGION, 0, 0.05e9 / F_UI, 64, 1, 1)

    def run(self, what, seconds, show=True, expect_errors=False, **kw):
        self.g.start(seconds, **kw)
        # the rings may never fill when the memory is too slow for them: that ends as an error
        self.g.finish(seconds + 3.0)
        d = self.g.result()
        s = d['cyc'] / F_UI
        ch = [r for r in d['readers'] if r['paced'] and r['r'] != COND]
        d.update(what=what, seconds=s, read_GBps=d['beats'] * 32 / s / 1e9, write_GBps=d['wbeats'] * 32 / s / 1e9,
                 lat_mean_ns=d['lat_sum'] / max(1, d['lat_cnt']) / F_UI * 1e9, lat_max_ns=d['lat_max'] / F_UI * 1e9,
                 lat_min_ns=d['lat_min'] / F_UI * 1e9, gap_max_ns=d['gap_max'] / F_UI * 1e9,
                 wait_max_ns=max([r['wait_max'] for r in d['readers']] or [0]) / F_UI * 1e9,
                 underruns=sum(r['underruns'] for r in d['readers']), prefill_us=d['prefill'] / F_UI * 1e6)
        d['settings'] = {k: v for k, v in kw.items()}
        if ch:
            ring = kw.get('ring', 16384)
            d['level_min'] = min(r['level_min'] for r in ch)
            d['ring'], d['drop'] = ring, ring - d['level_min']
        bad = sum(d[k] for k in ERRS)
        d['errors'] = bad
        if bad and not expect_errors:
            self.res.note('%s: %d wrong beats of %d (first at 0x%08X, difference 0x%08X), %d read and %d write error '
                          'responses, %d protocol errors' % (what, d['err_beats'], d['checked'], d['err_addr'], d['err_xor'],
                                                              d['err_rresp'], d['err_bresp'], d['err_proto']))
        if not expect_errors:
            self.rows.append(d)
        if show:
            self.line(d)
        return d

    HEAD = ('%-46s %6s %6s %7s %8s %8s %8s %8s %9s %6s' % ('run', 'read', 'write', 'lat', 'lat max', 'gap max', 'wait max',
                                                       'min lvl', 'underruns', 'errors'))
    UNIT = ('%-46s %6s %6s %7s %8s %8s %8s %8s %9s %6s' % ('', 'GB/s', 'GB/s', 'ns', 'ns', 'ns', 'ns', 'bytes', '', ''))

    def section(self, name):
        self.res.measure('elapsed at: %s' % name, round(time.time() - self.t0, 1), 's')
        print('\n%s\n%s\n%s' % (name, self.HEAD, self.UNIT))

    def line(self, d):
        print('%-46s %6.2f %6.2f %7.0f %8.0f %8.0f %8.0f %8s %9d %6d' % (
            d['what'], d['read_GBps'], d['write_GBps'], d['lat_mean_ns'], d['lat_max_ns'], d['gap_max_ns'], d['wait_max_ns'],
            d.get('level_min', '-'), d['underruns'], d['errors']))

    WRITES = dict(none={}, hog=dict(wchunk=20, wperiod=int(50e-6 * F_UI)))    # 20 KB (2 us of bus) every 50 us

    # ---- the measurements
    def memory(self):
        """Fill 4 GiB, read all of it back, and show that a wrong expectation is reported."""
        res = self.res
        self.section('memory: fill and read back 4 GiB')
        self.g.off()
        d = self.run('fill 4 GiB', 0, fill=1 << 22, wbase=0, wregion=0)
        res.check('fill wrote every burst', d['wbursts'] == 1 << 22 and d['wbeats'] == 1 << 27, d['wbeats'], 1 << 27)
        self.g.reader(0, 0, 0, 0.0, 1024, 16)
        d = self.run('read back 4 GiB (one reader)', 0.7, region=0)
        if d['checked'] < 1 << 27:                                     # slower than 6.1 GB/s
            d = self.run('read back 4 GiB, longer', 0.8 * (1 << 27) / d['checked'], region=0)
        res.check('every beat of the 4 GiB was read', d['checked'] >= 1 << 27, d['checked'], '>= %d' % (1 << 27))
        n = self.run('self-check: wrong seed', 0.001, show=False, expect_errors=True, region=0, seed=SEED_A ^ 1)
        res.check('self-check: with a wrong seed every beat is an error', n['err_beats'] == n['checked'] > 0, n['err_beats'],
                  n['checked'])

    def latency(self):
        self.section('no load: one reader, one burst at a time')
        for burst in (64, 1024):
            for layout in ('seq', 'random'):
                self.readers(1, layout, burst=burst, out=1)
                d = self.run('%d B %s' % (burst, layout), 0.2, lat_shift=2)
                self.res.measure('latency without load, %d B %s: mean, max' % (burst, layout),
                                 [round(d['lat_mean_ns']), round(d['lat_max_ns'])], 'ns')

    def saturate(self):
        self.section('as fast as it goes (4 bursts outstanding per reader)')
        for layout in ('aligned', 'seq', 'jump16k', 'random'):
            for n in (1, 4, 16):
                for burst in (256, 1024, 4096):
                    self.readers(n, layout, burst=burst)
                    d = self.run('%2d readers, %4d B, %s' % (n, burst, layout), 0.1)
                    self.max_reads[(n, burst, layout)] = d['read_GBps']
        self.section('as fast as it goes, 16 readers, 1024 B: outstanding bursts and writes')
        for out in (1, 2, 8, 16):
            self.readers(16, 'jump16k', out=out)
            self.run('jump16k, %d outstanding' % out, 0.1)
        for name, kw in (('2 us of writes every 50 us', self.WRITES['hog']), ('1 write per 20 reads', dict(wevery=20)),
                         ('1 write per 4 reads', dict(wevery=4))):
            self.readers(16, 'jump16k')
            self.run('jump16k, %s' % name, 0.1, **kw)
        v = {k[2]: round(x, 2) for k, x in self.max_reads.items() if k[:2] == (16, 1024)}
        self.res.measure('sustained read rate, 16 readers, 1 KB bursts', v, 'GB/s')
        self.res.check('design assumption: 6.3 GB/s sustained (worst layout)', min(v.values()) >= 6.3, min(v.values()), 6.3,
                       'GB/s', rule='>= 6.3', required=False)

    def clean(self, d):
        return d['underruns'] == 0

    def paced(self):
        best = {}
        for layout in ('seq', 'jump16k', 'random'):
            for wr in ('none', 'hog'):
                self.section('16 rings of 16 KB and the conductor, %s, writes: %s' % (layout, wr))
                lo, hi = 0.0, None
                for gbps in (4.3, 5.7, 6.3, 7.0, 8.0, 9.0):
                    self.readers(16, layout, gbps, conductor=True)
                    if self.clean(self.run('%.2f GB/s' % gbps, 0.3, **self.WRITES[wr])):
                        lo = gbps
                    else:
                        hi = gbps
                        break
                if hi is not None:
                    for _ in range(5):
                        x = (lo + hi) / 2
                        self.readers(16, layout, x, conductor=True)
                        if self.clean(self.run('%.2f GB/s' % x, 0.3, show=False, **self.WRITES[wr])):
                            lo = x
                        else:
                            hi = x
                    self.line(self.rows[-1])
                best['%s, writes %s' % (layout, wr)] = round(lo, 2)
        self.res.measure('highest total rate of 16 channels without an underrun (0.3 s, 16 KB rings)', best, 'GB/s')
        for need, why in ((4.3, '16 channels, 1 B per 3.7 ns'), (5.7, 'planning figure')):
            self.res.check('design: %.1f GB/s without an underrun (%s)' % (need, why), min(best.values()) >= need,
                           min(best.values()), need, 'GB/s', rule='>= %.1f' % need, required=False)

    def rings(self):
        need = {}
        for name, gbps, fast in (('16 x 0.27', 4.3, None), ('16 x 0.36', 5.7, None), ('one at 2.15, 15 x 0.27', 6.2, 2.15)):
            self.section('ring depth: %s GB/s, jump16k, writes: hog' % name)
            for ring in (2048, 4096, 8192, 16384, 32768):
                self.readers(16, 'jump16k', gbps, conductor=True, fast=fast)
                d = self.run('ring %5d B' % ring, 0.3, ring=ring, **self.WRITES['hog'])
                if self.clean(d):
                    need.setdefault(name, ring)
                else:
                    need.pop(name, None)
        self.res.measure('smallest ring without an underrun (0.3 s)', need, 'bytes')

    def soak(self):
        self.section('long runs (%.0f s each), writes: hog' % self.a.soak_s)
        for gbps, layout in ((4.3, 'jump16k'), (5.7, 'jump16k')):
            self.readers(16, layout, gbps, conductor=True)
            d = self.run('%.1f GB/s, %s' % (gbps, layout), self.a.soak_s, **self.WRITES['hog'])
            rate = gbps / 16
            self.res.measure('%.1f GB/s for %.0f s: longest gap, longest latency, ring drop' % (gbps, d['seconds']),
                             [round(d['gap_max_ns']), round(d['lat_max_ns']), d['drop']], 'ns, ns, bytes')
            self.res.measure('%.1f GB/s: the ring drop in time' % gbps, round(d['drop'] / rate / 1000, 2), 'us')
            self.res.check('design: 16 KB rings hold for %.0f s at %.1f GB/s' % (d['seconds'], gbps), self.clean(d),
                           d['underruns'], 0, 'underruns', required=False)
            span = min(d['wbursts'] * 1024, 1 << WREGION)
            self.verify_writes(int(np.log2(span)) if span >= 4096 else 0)

    def verify_writes(self, l2):
        """Read back what the writer left (its first 2^l2 bytes) with the writer's own seed."""
        if not self.res.check('the writer wrote', l2 > 0, 1 << l2, '>= 4096', 'bytes'):
            return
        self.g.off()
        self.g.reader(0, WBASE, 0, 0.0, 1024, 16)
        d = self.run('read back the writes (%d MiB)' % (2 ** l2 >> 20), max(0.01, 2 ** l2 / 5e9), region=l2, seed=SEED_W)
        self.res.check('the read back covers the writes', d['checked'] * 32 >= 2 ** l2, d['checked'] * 32, 2 ** l2, 'bytes')


# ---- the image
def connect(args, res):
    """Check and, if needed, load the image; the generator's registers once the memory is calibrated."""
    if args.dry_run:
        res.note('DRY RUN: simulated registers, the numbers are not measurements')
        return Fake(args.fake_error)
    bj = os.path.join(args.image_dir, 'build.json')
    info = json.load(open(bj)) if os.path.exists(bj) else {}
    if info.get('kind') != 'qick2-ddr-bench':
        raise H.Abort('%s is not a delivery of the DDR4 benchmark image' % args.image_dir)
    bit, hwh = (os.path.join(args.image_dir, info['files'][k]) for k in ('bit', 'hwh'))
    for k, p in (('bit', bit), ('hwh', hwh)):
        if H.sha256(p) != info['sha256'][k]:
            raise H.Abort('sha256 of %s is not the one in build.json' % p)
    res.firmware = dict(image=info['name'], build_uid=info['uid'], source_commit=info['source_commit'], sha256=info['sha256'])
    res.measure('DAC_AVTT before', Q.read_avtt(), 'V')
    plan = Q.load_plan(args.load, info, Q.pl_bitfile(), server=Q.server_load(), own_bit=bit)
    res.firmware['load'] = plan
    print('%s: %s' % (plan['action'], plan['why']))
    import pynq
    if plan['action'] == 'download':
        pynq.Overlay(bit)
        time.sleep(0.5)
    reg = info['registers']
    gpio = pynq.MMIO(reg['uid'], 0x1000)
    uid = gpio.read(0) & 0xFFFFFFFF
    if uid != int(info['uid'], 16):
        raise H.Abort('the FPGA holds UID 0x%08X, this image is %s: nothing touched' % (uid, info['uid']))
    stat = pynq.MMIO(reg['status'], 0x1000)
    t0 = time.time()
    while stat.read(0) & 3 != 3 and time.time() - t0 < 5:
        time.sleep(0.05)
    s = stat.read(0)
    f = stat.read(8) * 64 / 2 ** 20 * 100e6
    res.measure('memory status register', hex(s))
    res.measure('memory user clock (against the 100 MHz PS clock)', round(f / 1e6, 3), 'MHz')
    # the generator's bus runs on the memory's clock: reading it without that clock would hang the PS
    if s & 3 != 3:
        raise H.Abort('the PL DDR4 did not calibrate (status 0x%08X, user clock %.2f MHz): generator not touched' % (s, f / 1e6))
    if abs(f / F_UI - 1) > 0.002:
        raise H.Abort('the memory user clock is %.3f MHz, not %.3f: generator not touched' % (f / 1e6, F_UI / 1e6))
    return pynq.MMIO(reg['generator'], 0x10000)


def main(argv=None):
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--image', required=True, help='delivered build directory (has build.json)')
    p.add_argument('--out', default=os.path.join(os.getcwd(), 'board-test-results'))
    p.add_argument('--load', default='auto', choices=['auto', 'download', 'attach'], help='as the q2t tests')
    p.add_argument('--soak-s', type=float, default=20.0, help='length of each of the two long runs, s')
    p.add_argument('--only', nargs='+', choices=['latency', 'saturate', 'paced', 'rings', 'soak'],
                   help='run only these parts (the fill and the read back always run)')
    p.add_argument('--dry-run', action='store_true', help='no board: simulated registers')
    p.add_argument('--fake-error', action='store_true', help='with --dry-run: every run has a data error')
    args = p.parse_args(argv)
    args.image_dir = os.path.abspath(args.image)
    args.image = os.path.basename(args.image_dir.rstrip('/'))
    res = H.Result('q2ddr_bench', args, __doc__)
    b = None
    try:
        gen = Gen(connect(args, res))
        if gen.io.read(0) != 0x44445242:
            raise H.Abort('generator ID reads 0x%08X' % gen.io.read(0))
        b = Bench(args, res, gen)
        b.memory()
        for part in args.only or ('latency', 'saturate', 'paced', 'rings', 'soak'):
            getattr(b, part)()
        gen.off()
        print()
        bad = sum(r['errors'] for r in b.rows)
        res.check('no data, response or protocol error in %d runs' % len(b.rows), bad == 0, bad, 0)
        res.measure('bytes checked', sum(r['checked'] for r in b.rows) * 32)
        if not args.dry_run:
            res.measure('DAC_AVTT after', Q.read_avtt(), 'V')
        res.finish()
    except H.Abort as e:
        res.set_status('ABORT', str(e))
    except KeyboardInterrupt:
        res.set_status('ERROR', 'interrupted by the operator')
    except Exception as e:
        res.set_status('ERROR', '%s: %s' % (type(e).__name__, e))
        traceback.print_exc()
    if b is not None:
        res.measure('runs', b.rows)
        if res.status == 'ERROR' and any(r['errors'] for r in b.rows):
            res.set_status('FAIL', 'data errors, then: ' + res.reason)
    files = res.save(args.out)
    for k, v in res.measured.items():
        if k != 'runs' and not k.startswith('elapsed'):
            print('  %s: %s %s' % (k, v['value'], v['unit']))
    print('=== q2ddr_bench: %s %s (%.0f s)\n    result: %s' % (res.status, res.reason, time.time() - res.t0, files['json']))
    return H.EXIT_CODES[res.status]


if __name__ == '__main__':
    sys.exit(main())
