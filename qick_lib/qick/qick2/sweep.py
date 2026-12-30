"""Swept experiments averaged per row: the host side of the conductor program sw/s3_sweep.c.

One program (``s3_sweep.hex``, delivered with every image that has an averager) covers the
experiments a user runs first on a qubit, each a sweep of one parameter (a row per value):

    kind            row value                      experiment
    "readout_freq"  readout frequency (MHz)        resonator spectroscopy (drive gain 0: no drive)
    "drive_freq"    drive frequency (MHz)          qubit spectroscopy
    "gain"          drive amplitude (gain word)    Rabi against amplitude
    "length"        drive length (DAC samples)     Rabi against length
    "delay"         wait before the readout (G)    T1
    "ramsey"        wait between two pulses (G)    Ramsey; the second pulse's phase advanced by
                                                   2 pi detune x (pulse length + wait)
    "readout_gain"  readout amplitude (gain word)  readout trace against amplitude

(aliases: rspec, qspec, rabi, t1). Everything the program does comes from the parameter block
and MODE, which this module writes; the frequencies of a frequency sweep are written as matched
generator and readout words (qick.qick2.top.matched_words), so the readout phase does not drift
from row to row.

    sw = Sweep(q2, drive_tone=0, readout_tone=1, readout=0)
    sw.load("ramsey", drive_word, readout_word, max_len=..., ro_len=..., drive_env=gauss, max_wait=...)
    sw.configure("ramsey", waits, nsamp, pinc, shots=..., reps=..., period=..., woff=..., detune_mhz=0.5, ...)
    sw.run(words); counts, mean, rows = sw.read()

Per shot (s3_sweep.c): the drive block at T, the readout at T + D, an averaged window (template
1, or 1 + row for "readout_freq") WOFF after the readout's start. ``plan()`` returns every shot's
times and values, so that a caller (or a test) can check what the fabric did. Against shots
timed from Python (each a few register writes of about 90 us and a lead of milliseconds: about
100 shots/s on the BF1 board), the program runs one shot per PERIOD: the rate is set by the
qubit's relaxation, not by the host.
"""
import math

from . import player_drv as drv
from .player_emu import Bounds, Slot

KINDS = {"gain": 0, "length": 1, "delay": 2, "ramsey": 3, "drive_freq": 4, "readout_freq": 5, "readout_gain": 0}
ALIASES = {"rabi": "gain", "t1": "delay", "qspec": "drive_freq", "rspec": "readout_freq"}
NHDR = 16
MAX_ROWS = 48
PROGRAM = "s3_sweep"
# shortest shot period (G cycles) the program keeps up with on a G/2 conductor: a shot is up to
# seven pushes after the wait for the previous readout. The emulator's cycle model keeps up at
# 800 (1000 for Ramsey); the core bench showed every shot late at 800 with the length kind.
MIN_PERIOD_G = 2000


def kind_of(kind):
    k = ALIASES.get(kind, kind)
    if k not in KINDS:
        raise ValueError("kind must be one of %s (or %s)" % (sorted(KINDS), sorted(ALIASES)))
    return k


def len_g(n):
    """DAC samples to G cycles, rounded up."""
    return (int(n) + 15) // 16


def shot_delay(kind, v, dlen, gap):
    """D (G cycles, even): readout start after the drive start, as s3_sweep.c computes it."""
    kind = kind_of(kind)
    lg = len_g(v if kind == "length" else dlen)
    D = lg + int(gap)
    if kind == "delay":
        D += int(v)
    elif kind == "ramsey":
        D += lg + int(v)
    return (D + 1) & ~1


def dph_word(detune_mhz, g_mhz):
    """Ramsey phase advance per G cycle (32-bit turn fraction) for an artificial detuning."""
    return int(round(detune_mhz / g_mhz * 2 ** 32)) & 0xFFFFFFFF


def params(kind, values, shots=1, reps=1, period=2000, woff=0, gap=8, dgain=0, dlen=16, rgain=0, lead=20000,
           tdrv=0, tro=1, ro_target=None, nt=None, dph=0):
    """The parameter block (list of int32) for s3_sweep.c; checks what the program cannot."""
    kind = kind_of(kind)
    vals = [int(v) for v in values]
    if not 1 <= len(vals) <= MAX_ROWS:
        raise ValueError("1..%d rows" % MAX_ROWS)
    if shots < 1 or reps < 1:
        raise ValueError("shots and reps must be >= 1")
    if period < MIN_PERIOD_G:
        raise ValueError("period %d G: at least %d (the conductor's time per shot)" % (period, MIN_PERIOD_G))
    if period % 2 or woff % 2:
        raise ValueError("period and woff must be even (windows on R edges)")
    if kind == "length" and (min(vals) < 16 or any(v % 16 for v in vals)):
        raise ValueError("lengths: whole G clocks (multiples of 16 DAC samples: the generators play whole "
                         "clocks), >= 16 (a zero point: use kind 'gain' with gain 0)")
    if dlen % 16:
        raise ValueError("drive length %d: a multiple of 16 DAC samples (whole G clocks)" % dlen)
    if kind in ("delay", "ramsey") and min(vals) < 0:
        raise ValueError("waits >= 0")
    if dlen < 1:
        raise ValueError("drive length >= 1 DAC sample")
    if ro_target is None:
        if nt is None:
            raise ValueError("ro_target or nt needed")
        ro_target = nt
    p = [KINDS[kind], len(vals), shots, reps, period, woff, gap, dgain, dlen, rgain, lead, tdrv, tro, ro_target,
         int(kind == "readout_gain"), dph & 0xFFFFFFFF]
    return [x - (1 << 32) if x >= 1 << 31 else x for x in p] + [v - (1 << 32) if v >= 1 << 31 else v for v in vals]


class Sweep:
    """Host side of s3_sweep.c on a Qick2Core ``q2`` (qick.qick2.top) of an image with a
    conductor and an averager on ``readout``."""

    def __init__(self, q2, drive_tone, readout_tone, readout=0, averager=None):
        self.q2 = q2
        d = q2.desc
        if d.get("conductor") is None or not d.get("averagers"):
            raise ValueError("this image has no conductor or no averager")
        self.desc = d
        self.tdrv = q2.tone(drive_tone)["index"]
        self.tro = q2.tone(readout_tone)["index"]
        ros = d["readouts"]
        self.ro = ros[readout]["index"] if isinstance(readout, int) else next(r["index"] for r in ros
                                                                                 if r["name"] == readout)
        avs = [a for a in d["averagers"] if a["readout"] == self.ro]
        if not avs:
            raise ValueError("readout %d has no averager" % self.ro)
        self.av = avs[0] if averager is None else next(a for a in avs if a["name"] == averager)
        self.target = len(d["tones"]) + self.ro
        self.tables = {}
        self.p = None
        self.mode = None
        self.load_kind = None

    # -------------------------------------------------------------- frequencies
    def freq_rows(self, freqs_mhz):
        """(generator words, readout words) of a frequency sweep, each pair the same frequency
        exactly (Qick2Core.matched_freq_words); any Nyquist zone. For a plain generator (the
        drive); for the readout tone use readout_freq_rows (a multi-tone block needs tone sets)."""
        pairs = [self.q2.matched_freq_words(f) for f in freqs_mhz]
        return [p[0] for p in pairs], [p[1] for p in pairs]

    def _ro_multi(self):
        return self.q2.tone(self.tro).get("multi")

    def _load_ro_set(self, s, gen_word):
        """Tone set s of a multi-tone readout block: tone 0 at gen_word with gain 1, the others
        gain 0 (at the same word: a band-limited block's carrier is the centre of the tones with
        gain != 0, so this tone sits on the carrier)."""
        m = self._ro_multi()
        nt = m["count"]
        self.q2.load_tone_set(self.tro, s, None, gains=[1.0] + [0.0] * (nt - 1), freq_words=[gen_word] * nt)

    def readout_words(self, f_mhz):
        """(pulse frequency word, readout word) of the readout tone at f_mhz, the same frequency
        exactly in both. A multi-tone readout block (description tones[].multi) takes its
        frequency from a tone set, not from the pulse: tone set 0 is written (one tone at f_mhz)
        and the pulse word selects it."""
        g, r, _ = self.q2.matched_freq_words(f_mhz)
        if not self._ro_multi():
            return g, r
        self._load_ro_set(0, g)
        return self.q2.set_freq_word(self.tro, 0), r

    def readout_freq_rows(self, freqs_mhz):
        """(pulse words, readout words) of a readout frequency sweep ("readout_freq"). On a
        multi-tone readout block row r is tone set r (written here, one tone at freqs_mhz[r]) and
        its pulse word selects that set: at most `sets` rows."""
        pairs = [self.q2.matched_freq_words(f) for f in freqs_mhz]
        m = self._ro_multi()
        if not m:
            return [p[0] for p in pairs], [p[1] for p in pairs]
        if len(pairs) > m["sets"]:
            raise ValueError("readout_freq on the multi-tone block %s: at most %d rows (one tone set each)"
                             % (self.q2.tone(self.tro)["name"], m["sets"]))
        for s_, p in enumerate(pairs):
            self._load_ro_set(s_, p[0])
        return [self.q2.set_freq_word(self.tro, s_) for s_ in range(len(pairs))], [p[1] for p in pairs]

    # -------------------------------------------------------------- tables
    def drive_tables(self, kind, freq_word, max_len, max_wait=0):
        """Drive block for `kind`: gain from slot 0, length (DAC samples, 1..max_len) from slot
        1, envelope 0; "drive_freq": frequency from slot 2; "ramsey": a second pulse
        ceil(max_len / 16) cycles after the first plus slot 3 (0..max_wait), phase from slot 2."""
        kind = kind_of(kind)
        L = len_g(max_len)
        p1 = dict(t=0, freq=Slot(2) if kind == "drive_freq" else freq_word, gain=Slot(0), env=0, dur=Slot(1))
        if kind != "ramsey":
            return drv.compile_pulses([p1], reps=1, length=L, bounds=Bounds(lo={1: 1}, hi={1: max_len}))
        p2 = dict(t=L, freq=freq_word, gain=Slot(0), env=0, dur=Slot(1), phase=Slot(2), toff=3)
        return drv.compile_pulses([p1, p2], reps=1, length=2 * L + max_wait,
                                  bounds=Bounds(lo={1: 1, 3: 0}, hi={1: max_len, 3: max_wait}))

    def readout_tables(self, kind, freq_word, ro_len):
        """Readout block: one pulse of ro_len DAC samples, gain from slot 0, envelope 0;
        "readout_freq": frequency from slot 1."""
        f = Slot(1) if kind_of(kind) == "readout_freq" else freq_word
        return drv.compile_pulses([dict(t=0, freq=f, gain=Slot(0), env=0, dur=ro_len)], reps=1, length=len_g(ro_len))

    def load(self, kind, drive_freq_word, readout_freq_word, max_len, ro_len, drive_env=None, ro_env=None,
             max_wait=0):
        """Envelopes (default flat, full scale, as long as the longest pulse; a drive envelope
        may be shaped, e.g. Gaussian, complex for DRAG) and both blocks for `kind`. For
        "ramsey" max_len is the pulse length (both pulses) and max_wait the longest wait (G)."""
        import numpy as np
        kind = kind_of(kind)
        for tone, n, env in ((self.tdrv, max_len, drive_env), (self.tro, ro_len, ro_env)):
            n16 = 16 * len_g(n)
            e = np.full(n16, 32767, dtype=np.int64) if env is None else np.asarray(env)
            if len(e) < n:
                raise ValueError("an envelope of %d samples for pulses up to %d" % (len(e), n))
            if np.iscomplexobj(e):
                self.q2.load_envelope(tone, np.round(e.real).astype(np.int64), np.round(e.imag).astype(np.int64))
            else:
                self.q2.load_envelope(tone, np.round(e).astype(np.int64), np.zeros(len(e), dtype=np.int64))
        self.tables[self.tdrv] = self.drive_tables(kind, drive_freq_word, max_len, max_wait)
        self.tables[self.tro] = self.readout_tables(kind, readout_freq_word, ro_len)
        self.q2.load_tables(self.tdrv, self.tables[self.tdrv][0])
        self.q2.load_tables(self.tro, self.tables[self.tro][0])
        self.max_len, self.max_wait, self.load_kind = max_len, max_wait, kind

    # -------------------------------------------------------------- run
    def configure(self, kind, values, nsamp, pinc, shots=1, reps=1, period=2000, woff=None, gap=8, dgain=0,
                  dlen=16, rgain=0, lead=20000, nbins=None, presum=1, shift=None, phase=0, detune_mhz=0.0,
                  ro_words=None):
        """Templates (1: the averaged window, trace on; for "readout_freq" 1 + row with
        ro_words[row]), averager, parameter block. values: the rows in the program's units
        (gain words, DAC samples, G cycles, generator frequency words: see the module)."""
        q2 = self.q2
        kind = kind_of(kind)
        if kind != self.load_kind:
            raise ValueError("the blocks loaded are for %r: load(%r, ...) first" % (self.load_kind, kind))
        if kind == "length" and max(values) > self.max_len:
            raise ValueError("a length beyond the envelope loaded (%d samples)" % self.max_len)
        if kind != "length" and dlen > self.max_len:
            raise ValueError("drive length %d beyond the envelope loaded (%d samples)" % (dlen, self.max_len))
        if kind == "ramsey":
            if len_g(dlen) != len_g(self.max_len):
                raise ValueError("ramsey: the pulse length (%d) must fill the loaded length's G cycles (%d)"
                                 % (dlen, self.max_len))
            if max(values) > self.max_wait:
                raise ValueError("a wait beyond max_wait (%d G) given to load()" % self.max_wait)
        if kind == "readout_freq":
            ntpl = self.desc["readouts"][self.ro].get("templates", 16)
            if ro_words is None or len(ro_words) != len(values):
                raise ValueError("readout_freq: one readout word per row (Sweep.freq_rows)")
            if len(values) > ntpl - 1:
                raise ValueError("readout_freq: at most %d rows (one template each)" % (ntpl - 1))
        if woff is None:
            woff = 2 * ((self.desc["timing"]["dac_latency"] + 17) // 2)
        nb = nbins or max(1, nsamp // (8 * presum))
        if nb * len(values) > self.av["entries"]:
            raise ValueError("rows x bins = %d > %d entries" % (nb * len(values), self.av["entries"]))
        dph = dph_word(detune_mhz, self.desc["clocks"]["G_MHz"]) if kind == "ramsey" else 0
        self.p = params(kind, values, shots, reps, period, woff, gap, dgain, dlen, rgain, lead, self.tdrv, self.tro,
                        self.target, dph=dph)
        need = max(shot_delay(kind, v, dlen, gap) for v in values) + woff + nsamp // 4 + 64
        if need > period:
            raise ValueError("a shot (drive, readout, window: %d G) does not fit in the period %d" % (need, period))
        self.kind, self.values, self.nsamp, self.nbins, self.dph = kind, list(values), nsamp, nb, dph
        self.need = need
        never = (1 << 47) - 1
        self.tpl = {}
        for t, w in ([(1 + r, w) for r, w in enumerate(ro_words)] if kind == "readout_freq" else [(1, pinc)]):
            q2.ro_template(self.ro, t, w, phase, nsamp, thr=never, trace=True)
            self.tpl[t] = w
        sh = shift if shift is not None else int(math.ceil(math.log2(presum))) + 8
        q2.avg_configure(self.av["name"], nb, len(values), presum=presum, shift=sh, clear=True)
        q2.ro_skip_averaged_results(self.ro, True)
        self.presum, self.shift, self.pinc, self.phase = presum, sh, pinc, phase
        self.mode = self.tables[self.tdrv][1] | (self.tables[self.tro][1] << 8)
        return self.p

    def run(self, words, timeout=None):
        """Load the program and the parameter block, run, wait for DONE. Returns the conductor status."""
        import time
        q2 = self.q2
        q2.cond_load(words, verify=True)
        q2.cond_params(self.p)
        q2.cond_run(mode=self.mode)
        n = len(self.values) * self.p[2] * self.p[3]
        t_run = n * self.p[4] / (self.desc["clocks"]["G_MHz"] * 1e6)
        t_end = time.time() + (timeout if timeout is not None else 2 + 2 * t_run)
        while not q2.cond_status()["done"] and time.time() < t_end:
            time.sleep(min(0.01, t_run / 10 + 1e-4))
        return q2.cond_status()

    def read(self):
        """(per-row counts, mean trace per row (complex, rows x bins), raw rows) from the averager."""
        cnt, mean, rows = self.q2.avg_rows(self.av["name"])
        self.q2.ro_skip_averaged_results(self.ro, False)
        return cnt, mean, rows

    # -------------------------------------------------------------- prediction
    def plan(self, T0=0):
        """Every shot as s3_sweep.c schedules it, times relative to T0 (the first MARK): dicts with
        k, rep, row, shot, t_drive (None: no drive, gain 0), t_drive2 and phase2 (Ramsey's second
        pulse), t_readout, t_window, template, gain, length, drive_freq (slot word or None),
        readout_gain, readout_freq (slot word or None)."""
        kind, vals = self.kind, self.values
        _, nrows, shots, reps, period, woff, gap, dgain, dlen, rgain = self.p[:10]
        out, k = [], 0
        for r in range(reps):
            for p, v in enumerate(vals):
                g, ln, rg, df, rf, tpl = dgain, dlen, rgain, None, None, 1
                if kind == "readout_gain":
                    rg = v
                elif kind == "gain":
                    g = v
                elif kind == "length":
                    ln = v
                elif kind == "drive_freq":
                    df = v & 0xFFFFFFFF
                elif kind == "readout_freq":
                    rf, tpl = v & 0xFFFFFFFF, 1 + p
                D = shot_delay("gain" if kind == "readout_gain" else kind, v, dlen, gap)
                lg = len_g(ln)
                for s in range(shots):
                    T = T0 + k * period
                    sh = dict(k=k, rep=r, row=p, shot=s, t_drive=T if g != 0 else None, t_readout=T + D,
                              t_window=T + D + woff, template=tpl, gain=g, length=ln, drive_freq=df,
                              readout_gain=rg, readout_freq=rf, t_drive2=None, phase2=None)
                    if kind == "ramsey" and g != 0:
                        sh.update(t_drive2=T + lg + v, phase2=(self.dph * (lg + v)) & 0xFFFFFFFF)
                    out.append(sh)
                    k += 1
        return out

    def emulate(self, words, mark, model=None, short=False):
        """top_emu run of the program with these tables, templates and averager, aligned on the
        first MARK; model(window) -> (I, Q, bit) or None (zeros). Returns the emulator's Result.
        short: one repetition of one shot per row at the shortest period that holds a shot (a
        board run's emulation in seconds, not minutes; the counts then scale by shots x reps)."""
        from . import top_emu
        if short:
            saved = self.p
            self.p = list(saved)
            self.p[2], self.p[3] = 1, 1
            self.p[4] = max(2000, (self.need + 400 + 1) & ~1)
            try:
                return self.emulate(words, mark, model)
            finally:
                self.p = saved
        em = top_emu.Q2Emu(self.desc)
        for t, tb in self.tables.items():
            em.tables(t, (self.q2.player_cfg(t) if hasattr(self.q2, 'player_cfg') else drv.default_cfg(), tb))
        name = self.desc["readouts"][self.ro]["name"]
        for t, w in self.tpl.items():
            em.template(name, t, w, self.phase, self.nsamp - 1, thr=(1 << 47) - 1, trace=1)
        em.averager(name, self.nbins, len(self.values), self.presum, self.shift)
        em.measure_with(model or (lambda w: (0, 0, 0)))
        end = max(sh["t_window"] for sh in self.plan(mark)) + self.nsamp // 4 + 2000
        return em.run_aligned(words, self.mode, mark, params=self.p, until=end)
