"""Row-table sweeps and single shots with feedback: the host side of sw/s3_rows.c and sw/s3_shots.c.

``RowSweep`` (s3_rows.hex): every row of an averaged sweep names its own drive block, up to four
drive slot values, a frame reset and the readout time, so one run interleaves different pulse
sequences (envelope shapes, DRAG pairs, virtual-Z phases, chirps) with reference rows. The drive
tone's envelopes and blocks are collected first (``envelope``, ``block``), then loaded together:

    rs = RowSweep(q2, "drive", "readout", "ro0")
    a = rs.envelope("gauss", samples)                      # address in 16-sample words
    b = rs.block("x90y180", [dict(t=0, freq=fw, gain=g90, env=a, dur=n, phase=Slot(1)), ...])
    rs.load(readout_word, ro_len)
    rs.configure([Row(b, D, {1: 0, 2: PH90}), ...], nsamp, pinc, shots=..., reps=..., period=...)
    rs.run(words); counts, mean, rows = rs.read()

``Shots`` (s3_shots.hex): single shots with readout rounds and conditional pulses (active
reset, conditional pi), each window's result read from the readout's FIFO.

Both share the envelope / block bookkeeping of ``_DriveTables``. Times are G cycles.
"""
import math

import numpy as np

from . import player_drv as drv
from .player_emu import Slot, Tables

NHDR, ROWW, MAX_ROWS = 16, 6, 60
STACK_BYTES = 256            # the top of the conductor RAM the stack needs (parameter block below it)
MIN_PERIOD_G = 2000
ALIGN_BITS = 10
SET_FRAMES = 1 << 4
SHOTS_NHDR, SHOTS_MAX_ROWS, MAX_ROUNDS = 24, 32, 15
TAG_LAST = 0x8000


def len_g(n):
    """DAC samples to G cycles, rounded up."""
    return (int(n) + 15) // 16


def s32(v):
    v = int(v) & 0xFFFFFFFF
    return v - (1 << 32) if v >= 1 << 31 else v


class Row:
    """One row of a RowSweep: drive ``block`` (None: no drive), readout start ``D`` (G cycles after
    the shot's start; made even by the program), drive ``slots`` {index: value} written before every
    shot of the row, ``frames``: set both drive frames to 0 first (every shot starts from frame 0),
    ``template``: the averaged window's template, ``label``: for the caller."""

    def __init__(self, block, D, slots=None, frames=True, template=1, label=None, **info):
        self.block, self.D, self.slots = block, int(D), dict(slots or {})
        self.frames, self.template, self.label, self.info = bool(frames), int(template), label, info
        for i in self.slots:
            if not 0 <= i < 4:
                raise ValueError("slots 0..3")

    def words(self):
        fl = sum(1 << i for i in self.slots) | (SET_FRAMES if self.frames else 0)
        sv = [s32(self.slots.get(i, 0)) for i in range(4)]
        b = 0xFFFF if self.block is None else int(self.block)
        if not 0 <= b <= 0xFFFF or not 0 <= self.template <= 0xFF:
            raise ValueError("block 0..65534, template 0..255")
        return [s32(b | (fl << 16) | (self.template << 24)), self.D] + sv


def row_params(rows, shots=1, reps=1, period=4096, woff=0, lead=20000, tdrv=0, tro=1, target=2, rgain=0, rblock=0,
               align=ALIGN_BITS):
    """The parameter block (list of int32) for s3_rows.c; checks what the program cannot."""
    if not 1 <= len(rows) <= MAX_ROWS:
        raise ValueError("1..%d rows" % MAX_ROWS)
    if shots < 1 or reps < 1:
        raise ValueError("shots and reps must be >= 1")
    if period < MIN_PERIOD_G:
        raise ValueError("period %d G: at least %d (the conductor's time per shot)" % (period, MIN_PERIOD_G))
    if period % (1 << align):
        raise ValueError("period %d G: a multiple of 2^%d (ALIGN)" % (period, align))
    if woff % 2:
        raise ValueError("woff must be even (windows on R edges)")
    if not 1 <= align <= 20:
        raise ValueError("align: 1..20 bits")
    p = [len(rows), shots, reps, period, woff, lead, tdrv, tro, target, rgain, rblock, align, 0, 0, 0, 0]
    for r in rows:
        if r.D < 0:
            raise ValueError("D >= 0")
        p += r.words()
    if 4 * len(p) > 2048 - STACK_BYTES:
        raise ValueError("parameter block of %d bytes: the top 2 KB of the conductor RAM also hold the stack" % (4 * len(p)))
    return [s32(x) for x in p]


class _DriveTables:
    """Envelopes and blocks of the drive tone, collected and then loaded together."""

    def __init__(self, q2, drive_tone, readout_tone, readout=0):
        self.q2 = q2
        d = q2.desc
        if d.get("conductor") is None or not d.get("readouts"):
            raise ValueError("this image has no conductor or no readout")
        self.desc = d
        self.tdrv = q2.tone(drive_tone)["index"]
        self.tro = q2.tone(readout_tone)["index"]
        ros = d["readouts"]
        self.ro = ros[readout]["index"] if isinstance(readout, int) else next(r["index"] for r in ros
                                                                                 if r["name"] == readout)
        self.target = ros[self.ro]["target"] if "target" in ros[self.ro] else len(d["tones"]) + self.ro
        # the two channels may have different numbers of phase frames
        self.cfg, self.rcfg = [q2.player_cfg(t) if hasattr(q2, "player_cfg") else drv.default_cfg() for t in (self.tdrv, self.tro)]
        self.dtb = Tables(self.cfg)
        self.envs = {}            # name -> (address in words, samples (complex))
        self.env_top = 0          # next free word
        self.blocks = {}          # name -> (block index, pulses, length)
        self.rtb = None
        self.mem_words = q2.tone(self.tdrv)["generator"]["env_words"]

    def envelope(self, name, samples):
        """Reserve drive envelope memory for ``samples`` (real or complex, int16 range; padded with
        zeros to whole 16-sample words); returns its address in words (a pulse's ``env``)."""
        if name in self.envs:
            raise ValueError("envelope %r already defined" % name)
        e = np.asarray(samples)
        n16 = 16 * len_g(len(e))
        if self.env_top + n16 // 16 > self.mem_words:
            raise ValueError("drive envelope memory full: %r needs %d words from %d (memory %d words)"
                             % (name, n16 // 16, self.env_top, self.mem_words))
        z = np.zeros(n16, dtype=complex)
        z[:len(e)] = e
        if np.max(np.abs(z.real)) > 32767 or np.max(np.abs(z.imag)) > 32767:
            raise ValueError("envelope %r beyond 16 bits" % name)
        a = self.env_top
        self.envs[name] = (a, z)
        self.env_top += n16 // 16
        return a

    def env_samples(self):
        """Complex samples of the whole drive envelope memory as loaded (zeros where unused)."""
        out = np.zeros(16 * max(self.env_top, 1), dtype=complex)
        for a, z in self.envs.values():
            out[16 * a:16 * a + len(z)] = z
        return out

    def block(self, name, pulses, length=None, bounds=None):
        """Compile a drive block (player_drv.compile_pulses into the shared tables); returns its index."""
        if name in self.blocks:
            raise ValueError("block %r already defined" % name)
        _, b = drv.compile_pulses(pulses, cfg=self.cfg, tables=self.dtb, length=length, bounds=bounds)
        self.blocks[name] = (b, [dict(p) for p in pulses], self.dtb.blocks[b].len)
        return b

    def _load(self, readout_freq_word, ro_len, ro_env=None):
        q2 = self.q2
        if self.envs:
            e = self.env_samples()
            q2.load_envelope(self.tdrv, np.round(e.real).astype(np.int64), np.round(e.imag).astype(np.int64))
        n16 = 16 * len_g(ro_len)
        er = np.full(n16, 32767, dtype=np.int64) if ro_env is None else np.asarray(ro_env)
        q2.load_envelope(self.tro, np.round(np.real(er)).astype(np.int64), np.round(np.imag(er)).astype(np.int64))
        self.rtb = drv.compile_pulses([dict(t=0, freq=readout_freq_word, gain=Slot(0), env=0, dur=ro_len)], cfg=self.rcfg, reps=1, length=len_g(ro_len))
        q2.load_tables(self.tdrv, self.dtb)
        q2.load_tables(self.tro, self.rtb[0])
        self.ro_len = ro_len

    def _emu(self):
        from . import top_emu
        em = top_emu.Q2Emu(self.desc)
        em.tables(self.tdrv, (self.cfg, self.dtb))
        em.tables(self.tro, (self.rcfg, self.rtb[0]))
        return em


class RowSweep(_DriveTables):
    """Host side of s3_rows.c on a Qick2Core ``q2`` of an image with a conductor and an averager."""

    PROGRAM = "s3_rows"

    def __init__(self, q2, drive_tone, readout_tone, readout=0, averager=None):
        super().__init__(q2, drive_tone, readout_tone, readout)
        avs = [a for a in self.desc.get("averagers", []) if a["readout"] == self.ro]
        if not avs:
            raise ValueError("readout %d has no averager" % self.ro)
        self.av = avs[0] if averager is None else next(a for a in avs if a["name"] == averager)
        self.p = None

    def load(self, readout_freq_word, ro_len, ro_env=None):
        """Load the drive envelopes and blocks collected so far, and the readout block (one pulse of
        ro_len DAC samples, gain from slot 0)."""
        self._load(readout_freq_word, ro_len, ro_env)

    def configure(self, rows, nsamp, pinc, shots=1, reps=1, period=4096, woff=None, rgain=0, lead=20000, nbins=None,
                  presum=1, shift=None, phase=0, align=ALIGN_BITS):
        """Template 1 (the averaged window, trace on), averager, parameter block."""
        q2 = self.q2
        if self.rtb is None:
            raise ValueError("load() first")
        for r in rows:
            if r.block is not None and not 0 <= r.block < len(self.dtb.blocks):
                raise ValueError("row block %r is not loaded" % r.block)
        if woff is None:
            woff = 2 * ((self.desc["timing"]["dac_latency"] + 17) // 2)
        nb = nbins or max(1, nsamp // (8 * presum))
        if nb * len(rows) > self.av["entries"]:
            raise ValueError("rows x bins = %d > %d entries" % (nb * len(rows), self.av["entries"]))
        self.p = row_params(rows, shots, reps, period, woff, lead, self.tdrv, self.tro, self.target, rgain,
                            self.rtb[1], align)
        # a shot: the readout and its window after D, and the drive block's whole length (a block
        # still running at the next shot's start would make that start late)
        need = max(max(((r.D + 1) & ~1) + max(woff + nsamp // 4, len_g(self.ro_len)),
                       0 if r.block is None else self.dtb.blocks[r.block].len) for r in rows) + 64
        if need > period:
            raise ValueError("a shot (drive, readout, window: %d G) does not fit in the period %d" % (need, period))
        self.rows, self.nsamp, self.nbins, self.need = list(rows), nsamp, nb, need
        never = (1 << 47) - 1
        tpls = sorted(set(r.template for r in rows))
        for t in tpls:
            q2.ro_template(self.ro, t, pinc, phase, nsamp, thr=never, trace=True)
        self.tpl = {t: pinc for t in tpls}
        sh = shift if shift is not None else int(math.ceil(math.log2(presum))) + 8
        q2.avg_configure(self.av["name"], nb, len(rows), presum=presum, shift=sh, clear=True)
        q2.ro_skip_averaged_results(self.ro, True)
        self.presum, self.shift, self.pinc, self.phase = presum, sh, pinc, phase
        return self.p

    def run(self, words, timeout=None):
        """Load the program and the parameter block, run, wait for DONE. Returns the conductor status."""
        import time
        q2 = self.q2
        q2.cond_load(words, verify=True)
        q2.cond_params(self.p)
        q2.cond_run(mode=0)
        t_run = self.nshots() * self.p[3] / (self.desc["clocks"]["G_MHz"] * 1e6)
        t_end = time.time() + (timeout if timeout is not None else 2 + 2 * t_run)
        while not q2.cond_status()["done"] and time.time() < t_end:
            time.sleep(min(0.01, t_run / 10 + 1e-4))
        return q2.cond_status()

    def nshots(self):
        return self.p[0] * self.p[1] * self.p[2]

    def read(self):
        """(per-row counts, mean trace per row (complex, rows x bins), raw rows) from the averager."""
        cnt, mean, rows = self.q2.avg_rows(self.av["name"])
        self.q2.ro_skip_averaged_results(self.ro, False)
        return cnt, mean, rows

    def plan(self, T0=0):
        """Every shot as s3_rows.c schedules it, times relative to T0 (the first MARK, aligned):
        dicts k, rep, row, shot, t_drive (None: no drive), block, t_readout, t_window, template."""
        nrows, shots, reps, period, woff = self.p[0], self.p[1], self.p[2], self.p[3], self.p[4]
        out, k = [], 0
        for rep in range(reps):
            for p, r in enumerate(self.rows[:nrows]):
                D = (r.D + 1) & ~1
                for s in range(shots):
                    T = T0 + k * period
                    out.append(dict(k=k, rep=rep, row=p, shot=s, t_drive=None if r.block is None else T,
                                    block=r.block, t_readout=T + D, t_window=T + D + woff, template=r.template))
                    k += 1
        return out

    def emulate(self, words, mark, model=None, short=True):
        """top_emu run of the program with these tables, templates and averager, aligned on the first
        MARK. short: one repetition of one shot per row at the shortest aligned period that holds a
        shot (the counts then scale by shots x reps). Returns the emulator's Result."""
        p = list(self.p)
        if short:
            al = p[11]
            p[1], p[2] = 1, 1
            need = max(2000, self.need + 400)
            p[3] = ((need + (1 << al) - 1) >> al) << al
        em = self._emu()
        name = self.desc["readouts"][self.ro]["name"]
        for t, w in self.tpl.items():
            em.template(name, t, w, self.phase, self.nsamp - 1, thr=(1 << 47) - 1, trace=1)
        em.averager(name, self.nbins, len(self.rows), self.presum, self.shift)
        em.measure_with(model or (lambda w: (0, 0, 0)))
        saved = self.p
        self.p = p
        try:
            end = max(sh["t_window"] for sh in self.plan(mark)) + self.nsamp // 4 + 2000
        finally:
            self.p = saved
        return em.run_aligned(words, 0, mark, params=p, until=end)


def shots_params(nshots, gains, period, woff, lead, tdrv, tro, target, rgain, rblock, prep, fb, tpre, rspace, nrounds,
                 fbmask, fbpol, tfb):
    """The parameter block (list of int32) for s3_shots.c; checks what the program cannot."""
    if not 1 <= len(gains) <= SHOTS_MAX_ROWS:
        raise ValueError("1..%d prep rows" % SHOTS_MAX_ROWS)
    if not 1 <= nrounds <= MAX_ROUNDS:
        raise ValueError("1..%d readout rounds" % MAX_ROUNDS)
    if nshots < 1:
        raise ValueError("at least one shot")
    if woff % 2 or tpre % 2 or rspace % 2:
        raise ValueError("woff, tpre and rspace must be even (windows on R edges)")
    if nrounds > 1 and rspace < tfb + 16:
        raise ValueError("rspace %d G: after the feedback pulse (tfb %d G)" % (rspace, tfb))
    if period < tpre + nrounds * rspace + 400:
        raise ValueError("the shot (%d G) does not fit in the period %d G" % (tpre + nrounds * rspace + 400, period))
    p = [nshots, period, woff, lead, tdrv, tro, target, rgain, rblock, -1 if prep is None else prep, fb, tpre, rspace,
         nrounds, fbmask, fbpol, tfb, len(gains)] + [0] * 6 + [int(g) for g in gains]
    return [s32(x) for x in p]


class Shots(_DriveTables):
    """Host side of s3_shots.c: single shots, readout rounds, conditional drive pulses."""

    PROGRAM = "s3_shots"

    def __init__(self, q2, drive_tone, readout_tone, readout=0):
        super().__init__(q2, drive_tone, readout_tone, readout)
        self.p = None
        self.results_max = self.desc["readouts"][self.ro].get("results", 1024)

    def load(self, readout_freq_word, ro_len, ro_env=None):
        self._load(readout_freq_word, ro_len, ro_env)

    def template(self, pinc, nsamp, phase=0, thr=None):
        """Template 0: the single-shot window (bit = I >= thr; thr None: out of reach, bit 0)."""
        thr = (1 << 47) - 1 if thr is None else int(thr)
        self.q2.ro_template(self.ro, 0, pinc, phase & 0xFFFFFFFF, nsamp, thr=thr)
        self.pinc, self.nsamp, self.phase, self.thr = pinc, nsamp, phase & 0xFFFFFFFF, thr

    def configure(self, nshots, gains, period, woff, tpre, rspace, nrounds=1, fbmask=0, fbpol=0, tfb=0, rgain=0,
                  prep=None, fb=None, lead=20000):
        if self.rtb is None:
            raise ValueError("load() first")
        if nshots * nrounds > self.results_max - 8:
            raise ValueError("%d shots x %d rounds: more results than the readout's FIFO holds (%d)"
                             % (nshots, nrounds, self.results_max))
        fbi = 0 if fb is None else fb
        if fbmask and fb is None:
            raise ValueError("feedback rounds need a feedback block")
        self.p = shots_params(nshots, gains, period, woff, lead, self.tdrv, self.tro, self.target, rgain, self.rtb[1],
                              prep, fbi, tpre, rspace, nrounds, fbmask, fbpol, tfb)
        self.q2.ro_skip_averaged_results(self.ro, False)
        return self.p

    def run(self, words, timeout=None):
        """Load, run to DONE, pop every result. Returns (conductor status, results)."""
        import time
        q2 = self.q2
        q2.ro_results(self.ro)                          # empty the FIFO
        q2.cond_load(words, verify=True)
        q2.cond_params(self.p)
        q2.cond_run(mode=0)
        t_run = self.p[0] * self.p[1] / (self.desc["clocks"]["G_MHz"] * 1e6)
        t_end = time.time() + (timeout if timeout is not None else 2 + 2 * t_run)
        while not q2.cond_status()["done"] and time.time() < t_end:
            time.sleep(min(0.01, t_run / 10 + 1e-4))
        return q2.cond_status()

    def plan(self, bits, T0=0):
        """Every round as s3_shots.c schedules it for the given result bits (one per round, in order):
        dicts k, row, round, t_readout, t_window, bit, t_feedback (None: no pulse), t_prep."""
        P = self.p
        nshots, period, woff, tpre, rspace, nrounds, fbmask, fbpol, tfb, nrows = \
            P[0], P[1], P[2], P[11], P[12], P[13], P[14], P[15], P[16], P[17]
        gains = P[SHOTS_NHDR:SHOTS_NHDR + nrows]
        out, i = [], 0
        for k in range(nshots):
            T = T0 + k * period
            p = k % nrows
            for j in range(nrounds):
                Tr = T + tpre + j * rspace
                b = bits[i] if i < len(bits) else 0
                fbt = Tr + tfb if ((fbmask >> j) & 1 and b == ((fbpol >> j) & 1)) else None
                out.append(dict(k=k, row=p, round=j, t_readout=Tr, t_window=Tr + woff, bit=b, t_feedback=fbt,
                                t_prep=T if (j == 0 and P[9] >= 0 and gains[p] != 0) else None,
                                tag=TAG_LAST | (p << 8) | (j << 4)))
                i += 1
        return out

    def emulate(self, words, mark, bits, nshots=None, period=None, max_instr=2_000_000):
        """top_emu run with the given bits (per window, in order); optionally fewer shots and a
        shorter period (the emulator spins through the waits). Returns the emulator's Result."""
        p = list(self.p)
        if nshots is not None:
            p[0] = nshots
        if period is not None:
            p[1] = period
        em = self._emu()
        name = self.desc["readouts"][self.ro]["name"]
        em.template(name, 0, self.pinc, self.phase, self.nsamp - 1, thr=self.thr)
        em.measure_with(lambda w: bits[w.seq] if w.seq < len(bits) else 0)
        return em.run_aligned(words, 0, mark, params=p, max_instr=max_instr)
