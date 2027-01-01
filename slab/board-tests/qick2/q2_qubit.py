"""Shared parts of the qubit tests q2t11..q2t14 (QICK II image with a conductor, a readout and an averager,
a transmon on the drive and readout tones).

* ``add_common``: the qubit and readout arguments (as q2t09_qubit: --freq-q, --freq-r, --amp-r,
  --read-us, --woff-ns, --window-ns, --period-us, --pi-amp, --sigma-ns, ...).
* ``Setup``: tones (by name), cards, zones, the readout pulse and window, period and words.
* ``program``: a conductor program from the image directory, or built against its q2_build.h
  when the RISC-V GCC is on this host (dry runs on a delivery that predates the program).
* envelopes (Gaussian, flat, Hann, triangle, DRAG) and their areas.
* ``block_events`` / ``QubitSim``: the dry run's planted transmon. The drive block's pulses are
  resolved as the player model resolves them (slots, frames, increments, ramp ends: the same
  arithmetic as player_emu, checked against it in slab/tests), turned into the generator's
  samples (envelope x gain ramp x phase with frequency ramp) and integrated on a three-level
  transmon (anharmonicity, T1, T2) in the frame of its own frequency. The response then goes
  through the dispersive readout of q2t06's fake (so the planted numbers follow the physics,
  not the test's expectations).
* ``run_rows``: one s3_rows run with q2t06's checks (DONE, MARK, per-row counts, averager
  counters and flags, player flags, the emulator's prediction), the per-row points and the
  population relative to the reference rows 'g' (no drive) and 'e' (a pi pulse).
"""
import os
import subprocess
import time

import numpy as np

import q2_fit as F
import q2_harness as Q
from q2t01_tone import filt

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
SW = os.path.join(REPO, 'firmware', 'qick2', 'sw')
GCC_BIN = os.environ.get('GCC_BIN', os.path.expanduser('~/.local/opt/xpack/xpack-riscv-none-elf-gcc-15.2.0-1/bin'))
MAX_ROWS = 60                       # s3_rows.c


def add_common(p, reps=500, period_us=4500.0):
    p.add_argument('--program', default=None,
                   help='conductor program .hex (default: in the image directory, else built from firmware/qick2/sw '
                        'against the image\'s q2_build.h when the RISC-V GCC is on this host)')
    p.add_argument('--drive-tone', default=None, help="drive tone (default: the tone named 'drive', else the first of the only drive channel; with several drive channels there is no default)")
    p.add_argument('--read-tone', default=None,
                   help="readout tone (default: the image's only readout tone, or the last tone of the only channel)")
    p.add_argument('--readout', default=None,
                   help='readout block, name or index (default: the only one, or the one with the name of the readout tone; tests with an averager use the averager\'s)')
    p.add_argument('--freq-q', type=float, default=None, help='qubit (drive) frequency, MHz')
    p.add_argument('--freq-r', type=float, default=None, help='readout frequency, MHz')
    p.add_argument('--amp-r', type=float, default=Q.DEFAULT_AMP, help='readout amplitude (default %(default)s)')
    p.add_argument('--read-us', type=float, default=2.0, help='readout pulse length')
    p.add_argument('--woff-ns', type=float, default=600.0, help='window start after the readout pulse start')
    p.add_argument('--read-early-ns', type=float, default=0.0, help='the readout pulse may end this long before the window does: what it plays later than the '
                   'signal\'s travel time before the end of the window is never seen (default: the window lies inside the pulse)')
    p.add_argument('--window-ns', type=float, default=1000.0, help='window length')
    p.add_argument('--period-us', type=float, default=period_us, help='shot period (relaxation; default %(default)s)')
    p.add_argument('--pi-amp', type=float, default=None,
                   help='pi amplitude of the Gaussian drive pulse (--sigma-ns, +-2 sigma), e.g. from q2t09_qubit; '
                        'required on a board')
    p.add_argument('--sigma-ns', type=float, default=20.0, help='Gaussian sigma of the reference pulse (+-2 sigma)')
    p.add_argument('--gap-ns', type=float, default=10.0, help='readout start after the last drive pulse')
    p.add_argument('--reps', type=int, default=reps, help='round-robin repetitions (one shot per row each)')
    p.add_argument('--presum', type=int, default=4, help='trace samples per averager bin, 1 .. 16')
    p.add_argument('--shift', type=int, default=None)
    p.add_argument('--dac-att', type=float, nargs=2, default=[20.0, 20.0], metavar=('ATT1', 'ATT2'))
    p.add_argument('--adc-att', type=float, default=20.0)
    p.add_argument('--dac-filter', default='bypass')
    p.add_argument('--adc-filter', default='bypass')
    p.add_argument('--zone', type=int, default=None, choices=[1, 2], help='readout DAC Nyquist zone (default: auto)')
    p.add_argument('--emulate', default='auto', choices=['auto', 'on', 'off'],
                   help='check the per-row counts against the image emulator (auto: when one repetition is at most '
                        '--emulate-max-cycles G cycles)')
    p.add_argument('--emulate-max-cycles', type=float, default=1.5e6)
    p.add_argument('--fake-anharm-mhz', type=float, default=-150.0,
                   help='dry run only: anharmonicity of the planted transmon (MHz)')


pick_tones = Q.pick_tones                # by name; defaults only where the image leaves no choice
need_image = Q.need_image


def has_ramps(tone):
    """Does this tone play frequency and gain ramps? Both ends must have them: the player built with
    CHIRP = 1 (description tones[].player.params.CHIRP) and a generator that takes the ramp fields
    (tones[].generator.ramps). A player with CHIRP = 1 in front of a generator without ramps (the v6
    wave word) plays every ramp flat and raises its 'unsupported' flag. A missing key means no ramps
    (descriptions written before the field existed)."""
    chirp = ((tone.get('player') or {}).get('params') or {}).get('CHIRP', 0)
    gen_ramps = (tone.get('generator') or {}).get('ramps', 0)
    return bool(chirp) and bool(gen_ramps)


def ramps_raise_unsupported(tone):
    """Does a ramp on this tone set the player's 'unsupported' flag? Only with CHIRP = 1 in front of a
    generator without ramps (the wrapper sees the rate and cannot pass it on). A CHIRP = 0 player
    drops frate, grate and the ramp end at its table read: the pulse plays flat and no flag is set."""
    chirp = ((tone.get('player') or {}).get('params') or {}).get('CHIRP', 0)
    return bool(chirp) and not (tone.get('generator') or {}).get('ramps', 0)


def program(board, args, res, name):
    """Words of conductor program `name` (.hex): --program, the image directory, else built here."""
    from qick.qick2 import top
    path = args.program or os.path.join(args.image_dir, name + '.hex')
    if os.path.exists(path):
        res.measure('program', os.path.basename(path))
        return top.read_hex(path)
    if args.program:
        raise Q.Abort('%s not found' % path)
    gcc = os.path.join(GCC_BIN, 'riscv-none-elf-gcc')
    hdr = os.path.join(args.image_dir, 'q2_build.h')
    if not (os.path.exists(gcc) and os.path.exists(hdr)):
        raise Q.Abort('%s not in the image directory and no RISC-V GCC here to build it: deliver the image with '
                      '`q2.py deliver --add-programs DELIVERY OUT` (firmware/qick2)' % (name + '.hex'))
    out = os.path.join(os.path.abspath(args.out), 'programs-%s' % args.image)
    os.makedirs(out, exist_ok=True)
    kb = str(board.desc['conductor'].get('memory_kb', 16))
    subprocess.run([os.path.join(SW, 'build.sh'), os.path.join(out, name), os.path.join(SW, name + '.c'), kb,
                    '-I' + args.image_dir], check=True, stdout=subprocess.DEVNULL)
    res.note('%s.hex is not in the image directory: built from firmware/qick2/sw/%s.c against its q2_build.h (%s)'
             % (name, name, out))
    res.measure('program', name + '.hex (built here)')
    return top.read_hex(os.path.join(out, name + '.hex'))


# ---------------------------------------------------------------------------------------------- envelopes
def gauss_env(sigma_ns, fs, trunc=2.0):
    """Gaussian of sigma_ns truncated at +-trunc sigma, as q2t06_sweep.drive_envelope (fs: DAC samples per
    ns; the edge length rounded to whole 16-sample words). Returns float samples (full scale 32767)."""
    sig = sigma_ns * fs
    nedge = int(round(trunc * sig / 16.0)) * 16
    x = np.arange(nedge)
    rise = np.exp(-0.5 * ((x - nedge) / sig) ** 2)
    return 32767 * np.concatenate([rise, rise[::-1]])


def gauss_deriv(sigma_ns, fs, trunc=2.0):
    """d/dt of gauss_env in LSB per ns."""
    sig = sigma_ns * fs
    nedge = int(round(trunc * sig / 16.0)) * 16
    x = np.arange(nedge)
    rise = np.exp(-0.5 * ((x - nedge) / sig) ** 2)
    d = -(x - nedge) / sig ** 2 * rise * fs
    return 32767 * np.concatenate([d, -d[::-1]])


def drag_env(sigma_ns, fs, beta_ns, trunc=2.0):
    """DRAG: I = the Gaussian, Q = beta x dI/dt (beta in ns)."""
    return gauss_env(sigma_ns, fs, trunc) + 1j * beta_ns * gauss_deriv(sigma_ns, fs, trunc)


def flat_env(n):
    return np.full(int(n), 32767.0)


def hann_env(n):
    k = np.arange(int(n))
    return 32767 * 0.5 * (1 - np.cos(2 * np.pi * (k + 0.5) / n))


def tri_env(n):
    k = np.arange(int(n))
    return 32767 * (1 - np.abs(2 * (k + 0.5) / n - 1))


def area_ns(env, fs):
    """Area of an envelope's I part at full scale: sum / 32767 / fs (ns)."""
    return float(np.sum(np.real(env))) / 32767.0 / fs


def whole_g(ns, fs):
    """A length in ns as DAC samples, whole 16-sample clocks (at least one)."""
    return max(16, 16 * int(round(ns * fs / 16.0)))


def turns(deg):
    """Degrees as a 32-bit turn fraction (pulse phase, frame increment)."""
    return int(round(deg / 360.0 * 2 ** 32)) & 0xFFFFFFFF


# ---------------------------------------------------------------------------------------------- setup
class Setup:
    """Tones, cards, zones, readout pulse and window for a qubit test (q2t06's sequence)."""

    def __init__(self, board, args, res, need_avg=True, drive_freqs=(), long_read=False):
        q2, d = board.q2, board.desc
        Q.need_image(board, need_avg)
        if args.freq_q is None or args.freq_r is None:
            if not board.fake:
                raise Q.Abort('--freq-q and --freq-r are required on a board (MHz)')
            args.freq_q, args.freq_r = 1500.0, 5500.0
        if args.pi_amp is None:
            if not board.fake:
                raise Q.Abort('--pi-amp is required on a board (the Gaussian pi amplitude: q2t09_qubit measures it)')
            args.pi_amp = round(0.6 * board.limits['scan'], 4)
            res.note('dry run: --pi-amp %.4f (0.6 x the scan range)' % args.pi_amp)
        self.board, self.q2, self.d = board, q2, d
        self.g = d['clocks']['G_MHz'] / 1000.0                  # G cycles per ns
        self.fs = d['clocks']['dac_fs_MSps'] / 1000.0           # DAC samples per ns
        self.fs_adc = d['clocks']['adc_fs_MSps']
        self.t_drv, self.t_read = pick_tones(d, args.drive_tone, args.read_tone)
        if self.t_read.get('multi'):
            raise Q.Abort('readout tone %s is a multi-tone block: these tests take a single-tone readout'
                          % self.t_read['name'])
        res.measure('drive tone', self.t_drv['name'])
        res.measure('readout tone', self.t_read['name'])
        if need_avg:
            self.av = d['averagers'][0]
            self.ro = d['readouts'][self.av['readout']]
        else:
            self.av, self.ro = None, Q.pick_readout(d, args.readout, self.t_read['name'])
        res.measure('readout', self.ro['name'])
        print('  readout %s on ADC %s' % (self.ro['name'], self.ro['adc']))
        board.will_drive([self.t_drv, self.t_read])
        self.rgain = board.gain_word(args.amp_r)
        self.pi_amp = args.pi_amp
        board.gain_word(args.pi_amp)
        self.drive_mem = self.t_drv['generator']['env_words'] * 16
        self.ramps = has_ramps(self.t_drv)
        res.measure('drive tone plays ramps (player CHIRP and generator ramps)', self.ramps)
        c_drv, c_read = self.t_drv['channel'], self.t_read['channel']
        board.set_dac_card(c_read, args.dac_att[0], args.dac_att[1], filt(args.dac_filter))
        if c_drv != c_read:
            board.set_dac_card(c_drv, args.dac_att[0], args.dac_att[1], filt(args.dac_filter))
        board.set_ro_card(self.ro['index'], args.adc_att, filt(args.adc_filter))
        fq = [args.freq_q] + list(drive_freqs)
        if c_drv == c_read:
            board.dac_zone(c_read, [args.freq_r] + fq, args.zone)
        else:
            board.dac_zone(c_read, [args.freq_r], args.zone)
            board.dac_zone(c_drv, fq, None)
        self.nr, args.woff_ns, args.window_ns = Q.fit_readout(board, self.t_read['index'], args.read_us * 1000,
                                                              args.woff_ns, args.window_ns, res, args.read_early_ns, long_read)
        self.pieces, self.piece = Q.read_pieces(self.t_read, self.nr) if long_read else (1, self.nr // 16)   # S1.readout_tables plays them
        self.f_r_gen, self.pinc, _ = q2.matched_freq_words(args.freq_r)
        self.fw_q = q2.freq_word(args.freq_q)
        nclk = int(round(args.window_ns * self.fs_adc / 1000.0)) // 8
        self.nbins = max(1, nclk // args.presum)
        self.nsamp = 8 * self.nbins * args.presum
        self.woff = 2 * (int(round(args.woff_ns * self.g)) // 2)
        self.gap = int(round(args.gap_ns * self.g))
        self.args = args

    def period(self, align_bits=10):
        """--period-us in G cycles, rounded up to a multiple of 2^align_bits (s3_rows' alignment)."""
        p = int(round(self.args.period_us * 1000 * self.g))
        return ((p + (1 << align_bits) - 1) >> align_bits) << align_bits

    def ref_pulse(self):
        """(samples, area_ns) of the Gaussian reference pulse."""
        e = gauss_env(self.args.sigma_ns, self.fs)
        return e, area_ns(e, self.fs)

    def check_drive_len(self, n, what):
        if n > self.drive_mem:
            raise Q.Abort('%s: %.0f ns is longer than tone %s\'s envelope memory (%.0f ns)'
                          % (what, n / self.fs, self.t_drv['name'], self.drive_mem / self.fs))


# ---------------------------------------------------------------------------------------------- planted transmon
def block_events(tb, b, slots, frames=(0, 0), t_player=0, ramps=True):
    """The pulse starts of block b for one pass (its reps), as the player model resolves them
    (player_emu.Player._start: slots, frame increments before/after, ramp ends), with the block
    starting at player cycle t_player. Returns dicts t, tAbs, freq, phase (the start phase word:
    freq x tAbs + frame + phase), gain, env, dur, frate, grate (signed), q, frame. ramps False: as a
    player built with CHIRP = 0 (no ramps, ramp end ignored)."""
    from qick.qick2.player_emu import Slot, to_signed, tri
    c = tb.cfg
    blk = tb.blocks[b]
    fr = dict(enumerate(frames))
    get = lambda s: slots[s.i % c.nSlots] % c.smask if isinstance(s, Slot) else s   # noqa: E731
    out = []
    for it in range(blk.reps):
        base = t_player + it * blk.len
        for a in range(blk.start, blk.start + blk.n):
            e = tb.sched[a]
            p = tb.pulses[e.pulse]
            toff = 0 if p.toff is None else slots[p.toff % c.nSlots]
            S = base + e.dt + toff
            fi = p.frame % c.nFrames
            inc = get(p.inc)
            f0 = fr.get(fi, 0)
            fb = (f0 + inc) % c.mask if p.when == 'before' else f0
            fa = (fb + inc) % c.mask if p.when == 'after' else fb
            dur = get(p.dur)
            frate = get(p.frate) % c.emask if ramps else 0
            grate = to_signed(c.gw + c.rf, get(p.grate)) if ramps else 0
            sub = e.sub % c.spc
            tAbs = S * c.spc + sub
            dF = (frate * dur % c.emask) >> c.rf
            qa = (frate * tri(dur) % c.emask) >> c.rf
            end = p.rampEnd if ramps else 'coherent'
            q = ((qa - dF * (tAbs + dur)) % c.mask if end == 'toFrame' else qa % c.mask if end == 'toFrameStart' else 0)
            frq = get(p.freq) % c.mask
            ph0 = get(p.phase)
            out.append(dict(t=S, tAbs=tAbs, freq=frq, phase=(frq * tAbs + fb + ph0) % c.mask,
                            gain=to_signed(c.gw, get(p.gain)), env=p.env, dur=dur, frate=frate, grate=grate, q=q,
                            frame=fb, pulse=e.pulse))
            fr[fi] = (fa + q) % c.mask
    return out


class QubitSim:
    """Three-level transmon driven by a tone's pulse starts (block_events), in the frame of the qubit
    frequency: H = alpha |2><2| + (Omega / 2) (eps a + h.c.), eps = the generator's complex amplitude
    (gain x envelope x exp(j phase), full scale 1) times exp(-j 2 pi f_q t). (eps on a, not on a^+: the DAC
    plays Re[z exp(+j w t)], and a turns as exp(-j w t). The other way round is a transmon with the opposite anharmonicity: DRAG with the wrong sign.) Free evolution between
    pulses, and T1 (cascade 2 -> 1 -> 0) and T2 also for each pulse's length after its unitary. fq: dict
    f_q (MHz), T1, T2 (us), alpha (MHz), omega (rad/ns at full scale), thermal (excited population at
    the start)."""

    def __init__(self, fq, cfg, fs, env_mem, step=4):
        self.fq, self.cfg, self.fs, self.env = fq, cfg, fs, np.asarray(env_mem, dtype=complex)
        self.step = step
        self.fqw = fq['f_q'] / (fs * 1000.0) * 2 ** 32          # qubit frequency, words per DAC sample
        a = np.zeros((3, 3))
        a[0, 1], a[1, 2] = 1.0, np.sqrt(2.0)
        self.adag = a.T.copy()

    def eps(self, ev, t_ref):
        """Complex drive amplitude per played sample of a pulse (qubit frame, full scale 1)."""
        c = self.cfg
        R = 1 << c.rf
        n = 16 * ((ev['dur'] + 15) // 16)                       # the generator plays whole clocks
        k = np.arange(n, dtype=object)
        th = ((ev['phase'] - ev['freq'] * t_ref) * R + ev['freq'] * R * k
              + (ev['frate'] * (k * (k - 1) // 2)) % c.emask) % c.emask // R
        th = np.array([float(x) for x in th])
        g = np.clip(np.array([(ev['gain'] * R + ev['grate'] * int(x)) // R for x in k], dtype=float), -32768, 32767)
        a0, env = 16 * ev['env'], ev.get('mem', self.env)       # mem: the envelope memory of another tone
        E = np.zeros(n, dtype=complex)
        m = max(0, min(n, len(env) - a0))
        E[:m] = env[a0:a0 + m]
        ph_q = np.fmod(self.fqw * (ev['tAbs'] - t_ref + np.arange(n, dtype=float)), 2 ** 32)
        return g / 32767.0 * E / 32767.0 * np.exp(2j * np.pi * (th - ph_q) / 2 ** 32)

    def _phi(self, ev, t_ref):
        """The pulse's constant drive phase in the qubit frame (radians): eps(ev) = eps(phi = 0) x exp(j phi)."""
        c = int((ev['phase'] - ev['freq'] * t_ref) % (1 << self.cfg.pw))
        q = np.fmod(self.fqw * float(ev['tAbs'] - t_ref), 2.0 ** 32)
        return 2 * np.pi * ((c - q) % 2 ** 32) / 2 ** 32

    def pulse_unitary(self, ev, t_ref):
        """The pulse's unitary; pulses without ramps that differ only in their drive phase share one
        computation: U(phi) = D U(phi0) D^+, D = diag(1, e^{-j dphi}, e^{-2 j dphi}) (a phase on the drive
        is a rotation about z of the three levels)."""
        if ev['frate'] == 0 and ev['grate'] == 0:
            cache = self.__dict__.setdefault('_ucache', {})
            key = (ev['gain'], ev['env'], ev['dur'], ev['freq'], id(ev.get('mem')))
            phi = self._phi(ev, t_ref)
            if key in cache:
                U0, phi0 = cache[key]
                d = np.exp(-1j * (phi - phi0) * np.arange(3))
                return (d[:, None] * U0) * np.conj(d)[None, :]
            U = self._pulse_unitary(ev, t_ref)
            cache[key] = (U, phi)
            return U
        return self._pulse_unitary(ev, t_ref)

    def _pulse_unitary(self, ev, t_ref):
        return self._unitary(self.eps(ev, t_ref))

    def _unitary(self, e):
        """The unitary of a drive given sample by sample."""
        s = self.step
        m = len(e) // s
        e = e[:m * s].reshape(m, s).mean(axis=1)
        dt = s / self.fs
        om = self.fq['omega']
        al = 2 * np.pi * self.fq['alpha'] * 1e-3
        H = np.zeros((m, 3, 3), dtype=complex)
        H[:, 2, 2] = al
        H += 0.5 * om * (e[:, None, None] * self.adag.T[None] + np.conj(e)[:, None, None] * self.adag[None])
        w, V = np.linalg.eigh(H)
        Us = V * np.exp(-1j * w * dt)[:, None, :] @ np.conj(np.transpose(V, (0, 2, 1)))
        U = np.eye(3, dtype=complex)
        for u in Us:
            U = u @ U
        return U

    def wait(self, rho, tau_ns):
        if tau_ns <= 0:
            return rho
        g1 = np.exp(-tau_ns / (self.fq['T1'] * 1000.0))
        d2 = np.exp(-tau_ns / (self.fq['T2'] * 1000.0))
        r = rho.copy()
        p1, p2 = rho[1, 1].real, rho[2, 2].real
        r[2, 2] = p2 * g1 ** 2
        r[1, 1] = p1 * g1 + 2 * p2 * (g1 - g1 ** 2)
        r[0, 0] = 1 - r[1, 1] - r[2, 2]
        al = 2 * np.pi * self.fq['alpha'] * 1e-3
        ph = np.exp(-1j * np.array([0.0, 0.0, al]) * tau_ns)
        for i, j, dec in ((0, 1, d2), (1, 2, d2), (0, 2, d2 ** 2)):
            r[i, j] = rho[i, j] * dec * ph[i] * np.conj(ph[j])
            r[j, i] = np.conj(r[i, j])
        return r

    def decay(self, rho, tau_ns):
        """T1 and T2 over tau_ns without the free evolution (applied after a pulse's unitary, which holds
        the evolution during the pulse): decoherence during gates, so back-to-back sequences decay too."""
        if tau_ns <= 0:
            return rho
        g1 = np.exp(-tau_ns / (self.fq['T1'] * 1000.0))
        d2 = np.exp(-tau_ns / (self.fq['T2'] * 1000.0))
        r = rho.copy()
        p1, p2 = rho[1, 1].real, rho[2, 2].real
        r[2, 2] = p2 * g1 ** 2
        r[1, 1] = p1 * g1 + 2 * p2 * (g1 - g1 ** 2)
        r[0, 0] = 1 - r[1, 1] - r[2, 2]
        for i, j, dec in ((0, 1, d2), (1, 2, d2), (0, 2, d2 ** 2)):
            r[i, j] = rho[i, j] * dec
            r[j, i] = np.conj(r[i, j])
        return r

    def run(self, events, t_readout_abs=None, start=None):
        """Excited population (levels 1 and 2) after the pulses, at t_readout_abs (DAC samples, the
        events' clock; default the end of the last pulse). start: (level, time) a readout before found, instead of rest."""
        th = self.fq.get('thermal', 0.0)
        rho = np.diag([1 - th, th, 0.0]).astype(complex)
        if start is not None:
            rho = np.diag([float(k == start[0]) for k in range(3)]).astype(complex)
            if not events:
                return float((lambda x: x[1, 1] + x[2, 2])(self.wait(rho, (t_readout_abs - start[1]) / self.fs)).real)
            rho = self.wait(rho, (min(e['tAbs'] for e in events) - start[1]) / self.fs)
        if events:
            evs = sorted(events, key=lambda e: e['tAbs'])
            t_ref = evs[0]['tAbs']
            t = t_ref
            ends = lambda ev: ev['tAbs'] + 16 * ((ev['dur'] + 15) // 16)                 # noqa: E731
            groups = []                                         # pulses of several tones that overlap act together: their drives add
            for ev in evs:
                if groups and ev['tAbs'] < max(map(ends, groups[-1])):
                    groups[-1].append(ev)
                else:
                    groups.append([ev])
            for group in groups:
                ev = group[0]
                rho = self.wait(rho, (ev['tAbs'] - t) / self.fs)
                if len(group) > 1:
                    t = max(map(ends, group))
                    e = np.zeros(int(t - ev['tAbs']), dtype=complex)
                    for x in group:
                        k = int(x['tAbs'] - ev['tAbs'])
                        y = self.eps(x, t_ref)
                        e[k:k + len(y)] += y
                    U = self._unitary(e)
                    rho = self.decay(U @ rho @ np.conj(U.T), len(e) / self.fs)
                    continue
                if ev['gain'] != 0 or ev['grate'] != 0:
                    U = self.pulse_unitary(ev, t_ref)
                    rho = U @ rho @ np.conj(U.T)
                    rho = self.decay(rho, 16 * ((ev['dur'] + 15) // 16) / self.fs)   # T1, T2 during the pulse
                t = ev['tAbs'] + 16 * ((ev['dur'] + 15) // 16)
            if t_readout_abs is not None:
                rho = self.wait(rho, (t_readout_abs - t) / self.fs)
        return float((rho[1, 1] + rho[2, 2]).real)


def fake_qubit(board, args, st):
    """Dry run: the planted transmon, fixed at the first call of the session: qubit 5 kHz above
    --freq-q, resonator dip 0.25 MHz above --freq-r (dispersive shift 0.5 MHz: the readout sits between
    the two states' lines), kappa 0.6 MHz, T1 250 us, T2* 60 us, anharmonicity --fake-anharm-mhz,
    thermal population 2 %, and a Rabi rate that makes the Gaussian reference pulse a pi pulse at 1.03 x
    --pi-amp (Setup sets --pi-amp to 0.6 x the amplitude limit when a dry run has none)."""
    fq = getattr(board, 'fake_transmon', None)
    if fq is None:
        _, area = st.ref_pulse()
        pi = 1.03 * args.pi_amp
        fq = board.fake_transmon = dict(f_r=args.freq_r + 0.25, kappa=0.6, chi=0.5, A=40.0, amp_r=args.amp_r,
                                        f_q=args.freq_q + 0.005, T1=250.0, T2=60.0, alpha=args.fake_anharm_mhz,
                                        thermal=0.02, omega=np.pi / (pi * area), pi_amp=pi)
    return fq


def fake_readout_point(fq, freq_r, amp_r, pe):
    """The dispersive readout's mean point (complex, LSB) for excited population pe (q2t06's fake)."""
    pe = np.asarray(pe, dtype=float)
    s = lambda f0: 1 - 0.8 * (fq['kappa'] / 2) / (fq['kappa'] / 2 + 1j * (freq_r - f0))   # noqa: E731
    z = (1 - pe) * s(fq['f_r']) + pe * s(fq['f_r'] - fq['chi'])
    return fq['A'] * (amp_r / fq['amp_r']) * np.exp(0.7j) * z


def simulate_rows(board, args, st, tbl, rows, ramps=True):
    """Dry run: excited population per row of a RowSweep (its drive tables and envelopes)."""
    fq = fake_qubit(board, args, st)
    sim = QubitSim(fq, tbl.cfg, st.fs, tbl.env_samples())
    off = board.desc['timing']['player_time_offset']
    pe = []
    for r in rows:
        starts = r.info.get('starts') if hasattr(r, 'info') else None
        if r.block is None and not starts:
            pe.append(fq['thermal'])
            continue
        slots = [r.slots.get(i, 0) for i in range(4)]
        if starts:                         # several blocks started by the conductor: (block, start in G cycles
            evs = []                       # [, {slot: value} written for it])
            for st_ in starts:
                b, dt = st_[0], st_[1]
                sl = slots
                if len(st_) > 2:
                    sl = list(slots)
                    for i, v in st_[2].items():
                        sl[i] = v
                evs += block_events(tbl.dtb, b, sl, t_player=off + dt, ramps=ramps)
        else:
            evs = block_events(tbl.dtb, r.block, slots, t_player=off, ramps=ramps)
        t_ro = 16 * (off + ((r.D + 1) & ~1))
        pe.append(sim.run(evs, t_ro))
    return np.array(pe)


# ---------------------------------------------------------------------------------------------- one run
class RunResult(dict):
    pass


def calibrate(z, labels):
    """Population per row relative to the reference rows: P = Re[(z - z_g) conj(z_e - z_g)] / |z_e - z_g|^2
    with z_g, z_e the mean points of the rows labelled 'g' and 'e'. (P, z_g, z_e) or (None, ...)."""
    z = np.asarray(z)
    lg = [i for i, l_ in enumerate(labels) if l_ == 'g']
    le = [i for i, l_ in enumerate(labels) if l_ == 'e']
    if not lg or not le:
        return None, None, None
    zg, ze = np.mean(z[lg]), np.mean(z[le])
    d = ze - zg
    if abs(d) == 0:
        return None, zg, ze
    return ((z - zg) * np.conj(d)).real / abs(d) ** 2, zg, ze


def run_rows(board, args, res, st, rs, rows, words, name, expect_unsupported=False, ramps_sim=True, reps=None):
    """One s3_rows run (rows: list of rows.Row, the reference rows labelled 'g' and 'e'); returns a
    RunResult: z (complex per-row means), P (population relative to the references, or None),
    sigma_P (per-row noise of P), mean (traces), counts, seconds."""
    q2 = board.q2
    ro, av = st.ro, st.av
    reps = args.reps if reps is None else reps
    if len(rows) > MAX_ROWS:
        raise Q.Abort('%s: %d rows; s3_rows takes at most %d' % (name, len(rows), MAX_ROWS))
    try:
        p = rs.configure(rows, st.nsamp, st.pinc, shots=1, reps=reps, period=st.period(), woff=st.woff,
                         rgain=st.rgain, nbins=st.nbins, presum=args.presum, shift=args.shift)
    except ValueError as e:
        raise Q.Abort('%s: %s' % (name, e))
    n = rs.nshots()
    secs_est = n * p[3] / (board.desc['clocks']['G_MHz'] * 1e6)
    print('--- %s: %d rows x %d repetitions, period %.1f us: about %.0f s of shots'
          % (name, len(rows), reps, p[3] / st.g / 1000, secs_est), flush=True)
    res.measure('%s: parameter block' % name, p)
    q2.clear_flags()
    q2.ro_results(ro['index'])
    t_begin = time.time()
    cs = rs.run(words)
    secs = time.time() - t_begin
    if board.fake:                                    # the fake conductor does not run programs
        for sh in rs.plan(0):
            q2.ro_avg_window(ro['index'], sh['template'], 1000, sh['row'])
        cs['mark'] = n
        pe = simulate_rows(board, args, st, rs, rows, ramps=ramps_sim)
        board.window.plant_rows(av['name'], fake_readout_point(fake_qubit(board, args, st), args.freq_r, args.amp_r,
                                                                pe))
    cnt, mean, _ = rs.read()
    ctr = q2.avg_counters(av['name'])
    ast = q2.avg_status(av['name'])
    fl = q2.flags()
    z = np.array([np.mean(r_) for r_ in mean])
    res.measure('%s: seconds (load, run, wait)' % name, round(secs, 3), 's')
    res.check('%s: conductor DONE' % name, cs['done'] or board.fake, cs['done'], True)
    res.check('%s: shots the conductor reports (last MARK)' % name, cs['mark'] == n, cs['mark'], n)
    res.check('%s: every row has reps complete windows' % name, bool((cnt == reps).all()), cnt.tolist(), reps)
    res.check('%s: averager accepted = rows x reps, nothing late, beyond the rows or off' % name,
              ctr['accepted'] == n and ctr['late'] == 0 and ctr['row'] == 0 and ctr['off'] == 0,
              {k: ctr[k] for k in ('accepted', 'late', 'row', 'off')}, n)
    res.check('%s: averager no saturation, length or abort flag' % name,
              not (ast['sat_in'] or ast['sat_acc'] or ast['length'] or ast['abort']), ast, 'clear')
    if not board.fake:
        for tn in (st.t_drv, st.t_read):
            snap = q2.player(tn['index']).snapshot()
            bad = [k for k in ('late', 'overlap', 'stale', 'underrun', 'cmd_lost', 'slot_late') if snap.get(k)]
            res.check('%s: player %s no late, overlap or lost-command flag' % (name, tn['name']), not bad, bad, 'none')
            if tn is st.t_drv:
                res.check('%s: player %s unsupported flag %s' % (name, tn['name'], 'set (ramps on a tone without ramps)'
                                                                 if expect_unsupported else 'clear'),
                          bool(snap.get('unsupported')) == expect_unsupported, snap.get('unsupported'),
                          expect_unsupported, required=not expect_unsupported)
    res.check('%s: system flags clear' % name, not any(fl.values()), fl, 'all False')
    em_cycles = len(rows) * max(2000, rs.need + 400)
    if args.emulate == 'on' or (args.emulate == 'auto' and em_cycles <= args.emulate_max_cycles):
        print('  emulating one repetition (%d G cycles) ...' % em_cycles, flush=True)
        pr = rs.emulate(words, 100000, short=True)
        pc = [c_ * reps for c_ in pr.avg.get(ro['name'], {}).get('count', [])]
        res.check('%s: emulator predicts the same per-row counts (one repetition, scaled)' % name, pc == cnt.tolist(),
                  pc, cnt.tolist())
        res.check('%s: emulator: no player flag' % name, not any(any(v.values()) for v in pr.flags.values()),
                  pr.flags, 'none')
    else:
        res.note('%s: emulator check skipped (--emulate %s, %d G cycles > %d)'
                 % (name, args.emulate, em_cycles, args.emulate_max_cycles))
    labels = [r.label for r in rows]
    P, zg, ze = calibrate(z, labels)
    sP = None
    if P is not None:
        s_ax = F.trace_noise(mean, float(np.angle(ze - zg)))
        sP = s_ax / abs(ze - zg) if s_ax else None
        res.measure('%s: reference points g, e (LSB)' % name, [[zg.real, zg.imag], [ze.real, ze.imag]])
        res.measure('%s: readout contrast |z_e - z_g|' % name, round(float(abs(ze - zg)), 3), 'LSB')
    return RunResult(z=z, P=P, sigma_P=sP, mean=mean, counts=cnt, seconds=secs, labels=labels, zg=zg, ze=ze)


def ref_rows(rs, st, blocks, Row):
    """The two reference rows: 'g' (no drive) and 'e' (the Gaussian pi pulse, block blocks['pi'])."""
    D = len_d(rs, blocks['pi'], st)
    return [Row(None, D, label='g'), Row(blocks['pi'], D, label='e')]


def len_d(rs, b, st):
    """Readout start after the shot start for drive block b: its length + the gap (G cycles)."""
    return rs.dtb.blocks[b].len + st.gap


def add_pi_block(rs, st):
    """The Gaussian reference pi pulse as an envelope and a block; returns the block index."""
    e, _ = st.ref_pulse()
    a = rs.envelope('ref_gauss', e)
    gw = st.board.gain_word(st.pi_amp)
    return rs.block('pi', [dict(t=0, freq=st.fw_q, gain=gw, env=a, dur=len(e))])


def store_run(res, name, x, out):
    res.store('%s_x' % name, np.asarray(x))
    res.store('%s_I' % name, out['z'].real)
    res.store('%s_Q' % name, out['z'].imag)
    if out['P'] is not None:
        res.store('%s_P' % name, out['P'])
