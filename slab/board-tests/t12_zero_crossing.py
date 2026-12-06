#!/usr/bin/env python3
"""T12 zero crossing (F7, UPSTREAM-LOG B9): find where the small-gain output floor comes from.

B9: at gain registers 1 to about 40 the RF-DAC output is about 75 gain-register units (0.0023 of full
scale) too large, following the pulse's phase and sign. The generators are not the cause: a bit-exact
simulation of every tile-0 generator puts their error below 0.6 units (slab/sim/dac_zero_crossing,
slab/notes/dac-zero-crossing.md). This test measures the transfer curve and fits

    y = k * (g + F * sign(g)) + c                    (g: signed gain register, phase 180 for g < 0)

and, from the same points, the complex excess E(g) = (z(g) - z(-g)) / (2 k) - g, k complex from the
large gains (the phase-0/180 difference over a large tone). A static step at mid-scale (H1) gives a
constant, in-phase E. The per-bit model (H7: the RF-DAC drops the two low bits by truncation, and its
low binary bits are light and lag, so the error sits at every binary carry) gives an E that
is the same for gain registers 1-4 (only codes -1 and 0 occur), changes at 5 (codes -2 and +1 appear),
decays with amplitude, and keeps one angle (slab/sim/dac_zero_crossing/code_model.py fits it).

"linear plus a sign-dependent step": F, with its uncertainty, is the floor in gain-register units. A
constant leak (another source at the same frequency, the readout's own offset) is in c and cannot
mimic F, which flips with the sign of the pulse. Each part below repeats the fit under one change, and
the script prints one verdict line per hypothesis (README of the note: H1 static mid-scale step,
H2 glitch at each crossing, H3 digital, H4 decoder, H5 ADC side, H6 analog after the DAC, H7 low binary bits).

Parts (--parts, comma list, or 'quick' or 'all'; they run in this order, shortest path to a verdict
first):
  refs      no-pulse and gain-0 references; previous-shot leakage (a large pulse after the window with
            a short final delay). These are the exclusions: they must be clean for the rest to count.
  transfer  the transfer curve from gain 1 upward on a log grid, both signs, long coherent averaging
  decoder   the same in the other RF-DAC decoder mode (max SNR <-> max linearity), then restored
  freq      F at exactly fs/4 (phase 0 and 45), exactly fs/8, and an incommensurate frequency (--freq)
  phase     F at pulse phases 0, 45, 90, 135 degrees
  adc       F with the RF-ADC attenuator 6 dB higher (an ADC-side floor follows the ADC level)
  qmc       F with the RF-DAC QMC offset set (library set_dac_qmc_offset; whether QMC acts on the
            bypassed tile-0 datapath is unverified: this part answers it)
  offset    F with the zc stage's DC offset beyond the small amplitudes (zc image only)
  dither    F with zc dither, white and high-pass shaped (zc image only)
  square    zc two-level square around 0 against the same square away from 0: the step at code 0
            directly (zc image only; sign mode, so the square is phase-locked to the pulse)
  pairs     zc sign mode: each adjacent pair of 14-bit codes (c, c+1) for c in --pair-range and the wide
            pairs (-N, N-1) for N in --wide, and the per-bit patterns 0|2^k and 0|2^k-1 (--bits), as a
            pulse-gated two-level pattern at --freq, phase 0/180: the level difference of every pair,
            so the level error e(c) code by code and each bit's weight error (zc image only)
  ditherfix the small-gain set with the stage's pulse-gated RPDF dither off and at --fix-bits (default
            9 and 11): the transparent fix (QickSoc(dac_dither=...)), as checked on a board (zc image only)
  nqz       F in Nyquist zone 2 (--nqz2-freq)
  harm      2nd and 3rd harmonic against amplitude
  imd       two-tone third-order intermodulation against amplitude (arb envelope, tones f +/- delta)
  atten     F at two RF Out attenuations (QICK box only, --board box; written-only attenuators: the
            first setting is put back at the end)
  dc        DC output (--dc-gen, e.g. a generator on the DC Out card): low-frequency sine transfer,
            steps around code 0, slow ramps through 0 in both directions, settling after a sign
            change; --dc-readback adc (a readout with a DC-coupled input; the bare ZCU216 inputs are
            not) or external (a DMM/scope; the operator types what it reads)
quick = refs,transfer,decoder,freq; all = every part that applies to the image and board.

Images: r31 and sgb (no new fabric needed except offset, dither, square: those SKIP there), and zc
(everything). Cabling: generator --gen (default 1: DAC 01) into readout --ro (default 0), as T06.
Nothing here writes anything but the generator, readout, decoder mode, QMC offset, the zc stage and
(--board box) the RF Out attenuators of --gen; each is put back at the end.
"""
import math
import sys

import numpy as np

import bt_box
import bt_harness as H
from bt_harness import iq

IMAGES = ('r31', 'sgb', 'zc')
ORDER = ['refs', 'transfer', 'decoder', 'freq', 'phase', 'adc', 'offset', 'dither', 'ditherfix', 'square', 'pairs',
         'qmc', 'nqz',
         'harm', 'imd', 'atten', 'dc']
QUICK = ['refs', 'transfer', 'decoder', 'freq']
DECODER = {1: 'max SNR', 2: 'max linearity'}
PLEN, TRIG, RO_LEN, PULSE_T = 1.6, 0.5, 1.0, 0.1


def add_args(p):
    p.add_argument('--parts', default='quick', help='comma list of %s, or quick, or all (default quick)' % ','.join(ORDER))
    p.add_argument('--gen', type=int, default=1)
    p.add_argument('--ro', type=int, default=0)
    p.add_argument('--freq', type=float, default=1000.3, help='incommensurate test frequency, MHz')
    p.add_argument('--small', default='1,2,3,4,5,6,8,12,16,20,24,32,40,48,64,128',
                   help='small gain registers (both signs); 1-5 and 16/20, 32/40 locate the code changes')
    p.add_argument('--large', default='1024,2048,4096,8192,16384', help='large gain registers (slope k)')
    p.add_argument('--reps', type=int, default=4000, help='shots averaged per point')
    p.add_argument('--rounds', type=int, default=1)
    p.add_argument('--zeros', type=int, default=4, help='gain-0 repeats (noise estimate)')
    p.add_argument('--final-delay', type=float, default=1.0, help='us between shots')
    p.add_argument('--offset', type=int, default=256, help='zc offset (16-bit units) for part offset')
    p.add_argument('--dither-bits', default='4,6,8', help='zc dither amplitudes (bits) for part dither')
    p.add_argument('--qmc', default='-256,256', help='QMC offsets for part qmc')
    p.add_argument('--sq-period', type=int, default=4, help='zc square half-period, fabric clocks (fundamental '
                   'f_fabric / (2 P): 74.88 MHz on tile 0 for P = 4)')
    p.add_argument('--sq-levels', default='8,16,32,64', help='zc square half-amplitudes c (levels +c, -c)')
    p.add_argument('--sq-away', type=int, default=2048, help='zc square: the same square around this level')
    p.add_argument('--pair-range', default='-16,16', help='part pairs: adjacent 14-bit code pairs (c, c+1), c from a to b-1')
    p.add_argument('--wide', default='1,2,4,8,16,32,64', help='part pairs: wide pairs (-N, N-1), 14-bit codes')
    p.add_argument('--bits', type=int, default=9, help='part pairs: per-bit patterns up to bit k (0|2^k, 0|2^k-1)')
    p.add_argument('--fix-bits', default='9,11', help='part ditherfix: RPDF dither bits to try (besides off)')
    p.add_argument('--pair-reg', type=int, default=8192, help='part pairs: gain register of the pulse (only its sign is used)')
    p.add_argument('--nqz2-freq', type=float, default=5800.0, help='MHz, Nyquist zone 2 of the DAC')
    p.add_argument('--harm-freq', type=float, default=500.3, help='MHz, fundamental for part harm')
    p.add_argument('--imd-delta', type=float, default=10.0, help='MHz, tone spacing / 2 for part imd')
    p.add_argument('--amps', default='16,32,64,128,256,1024,4096', help='amplitudes for harm and imd')
    p.add_argument('--adc-step', type=float, default=6.0, help='dB added to the RF-ADC attenuator in part adc')
    p.add_argument('--att-steps', default='6,0;16,0', help='part atten: RF Out attenuations "a,b;a,b" (dB per stage)')
    p.add_argument('--dc-gen', type=int, default=None, help='generator for part dc (e.g. one on the DC Out card)')
    p.add_argument('--dc-readback', choices=['adc', 'external'], default='external')
    p.add_argument('--dc-sine-freq', type=float, default=20.0, help='MHz, low-frequency sine for part dc')
    p.add_argument('--dc-levels', default='1,2,4,8,16,32,64', help='part dc: levels around 0 (both signs)')
    p.add_argument('--ramp-us', type=float, default=1.2, help='part dc: ramp duration each way')
    p.add_argument('--ramp-amp', type=int, default=256, help='part dc: ramp from -A to +A (16-bit units)')
    bt_box.add_path_args(p)


# ----------------------------------------------------------------------------------------------- programs

def fold(f, fs):
    """The digital frequency (0..fs/2) a physical frequency f comes from."""
    f = f % fs
    return fs - f if f > fs / 2 else f


def tone_prog(soccfg, g, ro, f, reg, phase, reps, ro_f=None, nqz=None, final_delay=1.0, after=False,
              env=None, sig=None, no_pulse=False, mixer=None):
    """One const (or arb, env=(I, Q) in DAC units) pulse of gain register |reg| (phase +180 for reg < 0)
    and a 1 us window inside it at ro_f (default f). after=True puts the pulse after the window instead
    (previous-shot leakage); no_pulse leaves the generator silent."""
    from qick.asm_v2 import AveragerProgramV2
    gcfg = soccfg['gens'][g]
    maxv = gcfg['maxv']
    ro_f = f if ro_f is None else ro_f
    nqz = bt_box.nqz_for(soccfg, g, f) if nqz is None else nqz
    ph = (phase + (180.0 if reg < 0 else 0.0)) % 360
    gain = 1.0 if env is not None else abs(reg) / maxv
    pulse_t = TRIG + RO_LEN + 0.5 if after else PULSE_T
    fs = gcfg['fs']

    class P(AveragerProgramV2):
        def _initialize(self, cfg):
            if mixer is None:
                self.declare_gen(ch=g, nqz=nqz)
            else:
                self.declare_gen(ch=g, nqz=nqz, mixer_freq=mixer)
            self.declare_readout(ch=ro, length=RO_LEN)
            self.add_readoutconfig(ch=ro, name='rc', freq=ro_f, gen_ch=g)
            if env is not None:
                self.add_envelope(ch=g, name='e', idata=env[0], qdata=env[1])
                self.add_pulse(ch=g, name='p', style='arb', envelope='e', freq=f, phase=ph, gain=gain)
            else:
                self.add_pulse(ch=g, name='p', style='const', freq=f, phase=ph, gain=gain, length=PLEN)

        def _body(self, cfg):
            self.send_readoutconfig(ch=ro, name='rc', t=0)
            self.reset_phases()
            if not no_pulse:
                self.pulse(ch=g, name='p', t=pulse_t)
            self.trigger(ros=[ro], t=TRIG)
    if sig is None:
        sig = {'kind': 'tones', 'tones': [(fold(f, fs), 0 if no_pulse else reg, phase)]}
    sig = dict(sig, ro_fdig=fold(ro_f, fs))
    plan = {'kind': 'loopback', 'gen': g, 'ro': ro, 'freq': ro_f, 'trig_t': TRIG, 'ro_len': RO_LEN,
            'shape': 'const', 'reset_gen': True, 'segments': [] if no_pulse else [(pulse_t, PLEN, 1.0)],
            'sig': sig, 'gain': gain}
    return P(soccfg, reps=reps, final_delay=final_delay, align=True, cfg={'plan': plan})


def point(board, args, prog):
    d = board.acquire(prog, rounds=args.rounds)
    return iq(np.asarray(d[0]).reshape(-1, 2)[0])


# ----------------------------------------------------------------------------------------------- the fit

def fit_step(g, z, sigma):
    """Fit y = k g + b sign(g) + c to the projection of z on the large-gain phase; return F = b/k with
    its 1-sigma uncertainty, k, c, the phase and the large-gain linearity."""
    g = np.asarray(g, float)
    z = np.asarray(z, complex)
    big = np.abs(g) >= 1000
    phi = np.angle(np.sum(z[big] * np.sign(g[big])))
    y = (z * np.exp(-1j * phi)).real
    A = np.column_stack([g, np.sign(g), np.ones_like(g)])
    sol, *_ = np.linalg.lstsq(A, y, rcond=None)
    k, b, c = sol
    cov = sigma ** 2 * np.linalg.inv(A.T @ A)
    F = b / k
    sF = abs(F) * math.sqrt(cov[1, 1] / b ** 2 + cov[0, 0] / k ** 2) if b else math.sqrt(cov[1, 1]) / abs(k)
    # linearity from the largest gains only: the low binary bits leave about 1 % at gain ~1000 (F7 note)
    sel = np.abs(g) >= 4000 if np.any(np.abs(g) >= 4000) else big
    lin = float(np.max(np.abs((y - A @ sol)[sel] / (k * g[sel])))) if np.any(sel) else float('nan')
    return {'F': float(F), 'sF': float(sF), 'k': float(k), 'c': float(c / k), 'phi': float(phi), 'lin': lin,
            'y': y, 'g': g, 'resid': (y - A @ sol) / k}


def run_curve(board, args, res, label, f, phase=0.0, ro_f=None, nqz=None, mixer=None, g=None):
    """Signed small gains, large gains, repeated gain-0: the fit and its numbers, recorded under label."""
    g = args.gen if g is None else g
    small = [int(x) for x in args.small.split(',')]
    large = [int(x) for x in args.large.split(',')]
    regs = [-r for r in reversed(small)] + small + large
    zs = [point(board, args, tone_prog(board.soc, g, args.ro, f, r, phase, args.reps, ro_f, nqz,
                                       args.final_delay, mixer=mixer)) for r in regs]
    zeros = [point(board, args, tone_prog(board.soc, g, args.ro, f, 0, phase, args.reps, ro_f, nqz,
                                          args.final_delay, mixer=mixer)) for _ in range(args.zeros)]
    fit = fit_step(regs, zs, 1.0)
    zz = np.array(zeros) * np.exp(-1j * fit['phi'])
    sigma = float(np.sqrt(np.mean(np.abs(zz - zz.mean()) ** 2) / 2)) if len(zeros) > 1 else 1.0
    sigma = max(sigma, 1e-9)
    fit = fit_step(regs, zs, sigma)
    fit['noise'] = sigma / abs(fit['k'])
    fit.update(excess(regs, zs, sigma))
    res.store('%s_regs' % label, np.array(regs))
    res.store('%s_z' % label, np.stack([np.real(zs), np.imag(zs)], -1))
    res.store('%s_zeros' % label, np.stack([np.real(zeros), np.imag(zeros)], -1))
    res.measure('%s: F (gain-register units)' % label, fit['F'])
    res.measure('%s: F 1-sigma' % label, fit['sF'])
    res.measure('%s: readout units per gain unit' % label, fit['k'])
    res.measure('%s: constant term (gain units)' % label, fit['c'])
    print('  %-34s F = %7.2f +/- %5.2f gain units   (noise %.2f, linearity %.2g)'
          % (label, fit['F'], fit['sF'], fit['noise'], fit['lin']))
    return fit


def excess(regs, zs, sigma):
    """E(|g|) = (z(g) - z(-g)) / (2 kc) - |g|, kc complex from the large gains, in gain units; its sigma."""
    z = dict(zip(regs, zs))
    big = [r for r in regs if abs(r) >= 1000]
    kc = np.mean([z[r] / r for r in big])
    E = {r: complex((z[r] - z[-r]) / (2 * kc) - r) for r in regs if 0 < r < 1000 and -r in z}
    return {'E': E, 'kc': complex(kc), 'sE': sigma / abs(kc) / math.sqrt(2)}


def code_shape(E, sE):
    """Amplitude shape of the excess: plateau over registers 1-4, change at 5, decay by the largest small
    register, angle spread over the registers where |E| is well above noise."""
    rs = sorted(E)
    lo = [E[r] for r in rs if r <= 4]
    out = {'n': len(rs)}
    if len(lo) >= 2:
        m = np.mean(lo)
        out['plateau'] = float(max(abs(e - m) for e in lo))
        out['plateau_ok'] = out['plateau'] <= max(3 * sE, 0.1 * abs(m))
        out['E14'] = complex(m)
        if 5 in E:
            out['break5'] = float(abs(E[5] - m))
    top = [r for r in rs if r >= 32]
    if top and lo:
        out['decay'] = float(abs(E[top[-1]]) / max(abs(np.mean(lo)), 1e-12))
        out['r_top'] = top[-1]
    strong = [E[r] for r in rs if abs(E[r]) > max(5 * sE, 0.2 * max(abs(e) for e in E.values()))]
    if strong:
        ang = np.degrees(np.angle(strong))
        a0 = np.degrees(np.angle(np.mean(np.exp(1j * np.radians(ang)))))
        out['angle'] = float(a0)
        out['angle_spread'] = float(np.max(np.abs((ang - a0 + 180) % 360 - 180)))
    return out


def h1_shape(f, fs, phase):
    """What H1 (y = x + d/2 sign(x)) predicts for F at this frequency and phase, relative to an
    incommensurate frequency: the fundamental of the sampled sign(cos) over its continuous-time 4/pi.
    1 for incommensurate tones; 0.785 at fs/4 phase 0 (half the samples on code 0), 1.11 at fs/4 phase 45."""
    n = np.arange(1 << 16)
    th = 2 * np.pi * fold(f, fs) / fs * n + np.radians(phase)
    s = np.where(np.cos(th) >= -1e-12, 1.0, -1.0)
    return float(2 * np.mean(s * np.cos(th)) / (4 / np.pi))


def sig_level(F, sF):
    return abs(F) > 3 * sF


def ratio(a, b):
    return a['F'] / b['F'] if b['F'] else float('nan')


def same(a, b, tol=0.25):
    """Two F values agree within tol (relative) or within 3 combined sigma."""
    d = abs(a['F'] - b['F'])
    return d <= 3 * math.hypot(a['sF'], b['sF']) or d <= tol * max(abs(a['F']), abs(b['F']))


# ----------------------------------------------------------------------------------------------- parts

def part_refs(board, args, res, R):
    g, f = args.gen, args.freq
    nop = [point(board, args, tone_prog(board.soc, g, args.ro, f, 0, 0, args.reps, no_pulse=True))
           for _ in range(args.zeros)]
    big = int(args.large.split(',')[-1])
    late_short = point(board, args, tone_prog(board.soc, g, args.ro, f, big, 0, args.reps, final_delay=0.3,
                                              after=True))
    late_long = point(board, args, tone_prog(board.soc, g, args.ro, f, big, 0, args.reps, final_delay=20.0,
                                             after=True))
    on = point(board, args, tone_prog(board.soc, g, args.ro, f, big, 0, args.reps))
    k = abs(on) / big
    dz = np.array(nop) - np.mean(nop)
    noise = float(np.sqrt(np.sum(np.abs(dz) ** 2) / max(1, dz.size - 1))) / k + 1e-12
    res.store('refs_nopulse', np.stack([np.real(nop), np.imag(nop)], -1))
    R['refs'] = {'k': k, 'nopulse': abs(np.mean(nop)) / k, 'leak_short': abs(late_short - np.mean(nop)) / k,
                 'leak_long': abs(late_long - np.mean(nop)) / k, 'noise': noise}
    for key, v in R['refs'].items():
        res.measure('refs: %s (gain units)' % key if key != 'k' else 'refs: k (readout units per gain unit)', v)
    lim = max(2.0, 5 * noise)
    res.between('refs: no-pulse level (gain units)', R['refs']['nopulse'], 0, lim)
    res.between('refs: previous-shot leakage, 0.3 us final delay (gain units)', R['refs']['leak_short'], 0, lim)
    res.between('refs: previous-shot leakage, 20 us final delay (gain units)', R['refs']['leak_long'], 0, lim)


def part_transfer(board, args, res, R):
    fit = run_curve(board, args, res, 'transfer', args.freq)
    R['transfer'] = fit
    res.between('transfer: linearity at large gain', fit['lin'], 0.0, 0.01)
    res.between('transfer: noise (gain units)', fit['noise'], 0.0, 5.0)
    res.between('transfer: F uncertainty (gain units)', fit['sF'], 0.0, 5.0)
    yl = fit['y'] / fit['k']

    def draw(ax):
        gg = fit['g']
        sel = np.abs(gg) < 1000
        ax.plot(gg[sel], yl[sel] - fit['c'], 'o', label='measured')
        x = np.linspace(gg[sel].min(), gg[sel].max(), 200)
        ax.plot(x, x, 'k--', label='ideal')
        ax.plot(x, x + fit['F'] * np.sign(x), 'r-', label='fit F=%.1f' % fit['F'])
        ax.set_xlabel('signed gain register')
        ax.set_ylabel('output, gain units')
        ax.legend()
        ax.grid(True)
    res.plot(draw)


def part_decoder(board, args, res, R):
    blockname = board.cfg['gens'][args.gen]['dac']
    blk = board.dac_block(blockname)
    mode0 = blk.DecoderMode
    res.check('decoder mode read back', mode0 in DECODER, mode0, '1 or 2')
    if mode0 not in DECODER:
        return
    R.setdefault('decoder', {})[mode0] = R.get('transfer') or run_curve(board, args, res, 'decoder %s' % DECODER[mode0],
                                                                        args.freq)
    other = 3 - mode0
    try:
        blk.DecoderMode = other
        got = blk.DecoderMode
        res.check('decoder mode set to %s' % DECODER[other], got == other, got, other)
        if got == other:
            R['decoder'][other] = run_curve(board, args, res, 'decoder %s' % DECODER[other], args.freq)
    finally:
        blk.DecoderMode = mode0
        back = board.dac_block(blockname).DecoderMode
        res.check('decoder mode restored', back == mode0, back, mode0)


def part_freq(board, args, res, R):
    fs = board.cfg['gens'][args.gen]['fs']
    fq, fe = fs / 4, fs / 8
    for name, f in (('fs/4', fq), ('fs/8', fe)):
        try:
            reg = board.soc.freq2reg(f, gen_ch=args.gen)
            b = board.cfg['gens'][args.gen]['b_dds']
            res.check('%s is exact on the generator (frequency register)' % name,
                      reg == (1 << b) * f / fs, reg, (1 << b) * f / fs, required=False)
        except Exception as e:
            res.note('frequency register of %s not checked: %s' % (name, e))
    R['freq'] = {
        'fs/4 phase 0': run_curve(board, args, res, 'freq fs/4 phase 0', fq, 0.0),
        'fs/4 phase 45': run_curve(board, args, res, 'freq fs/4 phase 45', fq, 45.0),
        'fs/8': run_curve(board, args, res, 'freq fs/8', fe, 22.5),
        'incommensurate': R.get('transfer') or run_curve(board, args, res, 'freq %.4g MHz' % args.freq, args.freq),
    }
    R['freq_mhz'] = {'fs/4 phase 0': fq, 'fs/4 phase 45': fq, 'fs/8': fe, 'incommensurate': args.freq}
    R['freq_phase'] = {'fs/4 phase 0': 0.0, 'fs/4 phase 45': 45.0, 'fs/8': 22.5, 'incommensurate': 0.0}
    R['fs'] = fs


def part_phase(board, args, res, R):
    R['phase'] = {ph: run_curve(board, args, res, 'phase %d' % ph, args.freq, float(ph)) for ph in (0, 45, 90, 135)}


def part_adc(board, args, res, R):
    adc = board.cfg['readouts'][args.ro]['adc']
    try:
        a0 = float(board.rf.get_adc_attenuator(adc))
    except Exception as e:
        res.note('part adc: the RF-ADC attenuator of %s is not readable (%s): skipped' % (adc, e))
        return
    base = R.get('transfer') or run_curve(board, args, res, 'adc %g dB' % a0, args.freq)
    try:
        board.rf.set_adc_attenuator(adc, a0 + args.adc_step)
        up = run_curve(board, args, res, 'adc %g dB' % (a0 + args.adc_step), args.freq)
    finally:
        board.rf.set_adc_attenuator(adc, a0)
        res.within('RF-ADC attenuator restored (dB)', float(board.rf.get_adc_attenuator(adc)), a0, 0.01)
    R['adc'] = (base, up)


def has_zc(board, args, res, part):
    if 'zc' not in board.cfg['gens'][args.gen]:
        res.note('part %s needs the zc image (a dac_zc stage in front of generator %d\'s DAC): skipped' % (part, args.gen))
        return False
    board.cleanups.append(lambda: board.soc.dac_zc_off(args.gen))
    return True


def part_offset(board, args, res, R):
    if not has_zc(board, args, res, 'offset'):
        return
    base = R.get('transfer') or run_curve(board, args, res, 'offset 0', args.freq)
    out = {0: base}
    for off in (args.offset, -args.offset):
        got = board.soc.set_dac_zc(args.gen, offset=off)
        res.check('zc offset %d read back' % off, got['offset'] == off, got['offset'], off)
        out[off] = run_curve(board, args, res, 'offset %+d' % off, args.freq)
    board.soc.dac_zc_off(args.gen)
    R['offset'] = out


def part_dither(board, args, res, R):
    if not has_zc(board, args, res, 'dither'):
        return
    base = R.get('transfer') or run_curve(board, args, res, 'dither off', args.freq)
    out = {('off', 0): base}
    for k in [int(x) for x in args.dither_bits.split(',')]:
        for shape in ('tpdf', 'tpdf_hp'):
            board.soc.set_dac_zc(args.gen, dither_bits=k, dither_shape=shape, seed=12345)
            out[(shape, k)] = run_curve(board, args, res, 'dither %s %d bits' % (shape, k), args.freq)
    board.soc.dac_zc_off(args.gen)
    R['dither'] = out


def level_diff(board, args, c0, c1, f, k):
    """Sign mode, pulse-gated: the pattern C1 (16-bit word) where the pulse's sample is >= 0, C0 where
    it is < 0, at f, phase 0 minus phase 180 over 2, over the complex gain kc. For an ideal DAC this is
    (C1 - C0) * 2/pi in gain units."""
    board.soc.set_dac_zc(args.gen, raw='sign', c0=int(c0), c1=int(c1), raw_gate=True)
    z0 = point(board, args, tone_prog(board.soc, args.gen, args.ro, f, args.pair_reg, 0, args.reps))
    z1 = point(board, args, tone_prog(board.soc, args.gen, args.ro, f, -args.pair_reg, 0, args.reps))
    return complex((z0 - z1) / 2 / k)


def large_k(board, args, f):
    big = int(args.large.split(',')[-1])
    z0 = point(board, args, tone_prog(board.soc, args.gen, args.ro, f, big, 0, args.reps))
    z1 = point(board, args, tone_prog(board.soc, args.gen, args.ro, f, -big, 0, args.reps))
    return complex((z0 - z1) / 2 / big)


def part_ditherfix(board, args, res, R):
    """The small-gain set (complex excess E) with the stage's pulse-gated RPDF dither off and on, as
    QickSoc(dac_dither=...) / set_dac_dither() set it."""
    if not has_zc(board, args, res, 'ditherfix'):
        return
    out = {0: R.get('transfer') or run_curve(board, args, res, 'ditherfix off', args.freq)}
    for kb in [int(x) for x in args.fix_bits.split(',')]:
        got = board.soc.set_dac_zc(args.gen, dither_bits=kb, dither_shape='rpdf', dither_gate=True)
        res.check('zc dither %d bits read back' % kb, got['dither_bits'] == kb, got['dither_bits'], kb)
        out[kb] = run_curve(board, args, res, 'ditherfix rpdf %d bits' % kb, args.freq)
    board.soc.dac_zc_off(args.gen)
    rows = {}
    for kb, fit in out.items():
        small = [r for r in sorted(fit['E']) if r <= 64]
        rows[kb] = {'max_small': float(max(abs(fit['E'][r]) for r in small)), 'noise': fit['noise'],
                    'E': {r: (round(fit['E'][r].real, 2), round(fit['E'][r].imag, 2)) for r in small}}
        res.measure('ditherfix: excess at gain <= 64, dither %s (gain units, I/Q)' % (kb or 'off'), rows[kb]['E'])
        res.measure('ditherfix: largest |excess| at gain <= 64, dither %s' % (kb or 'off'), rows[kb]['max_small'])
        print('  ditherfix %-4s largest |excess| at gain <= 64: %.1f (noise %.2f)'
              % (kb or 'off', rows[kb]['max_small'], fit['noise']))
    R['ditherfix'] = rows


def part_square(board, args, res, R):
    if not has_zc(board, args, res, 'square'):
        return
    gcfg = board.cfg['gens'][args.gen]
    P = args.sq_period
    f_sq = gcfg['f_fabric'] / (2 * P)
    k = large_k(board, args, f_sq)
    rows = []
    for c in [int(x) for x in args.sq_levels.split(',')] + [1024]:
        rows.append((c, level_diff(board, args, -c, c, f_sq, k),
                     level_diff(board, args, args.sq_away - c, args.sq_away + c, f_sq, k)))
    board.soc.dac_zc_off(args.gen)
    # |cross| = (2c + d) 2/pi, |away| = 2c 2/pi (gain units): the step d at code 0
    cs = np.array([r[0] for r in rows], float)
    cr = np.array([r[1] for r in rows])
    aw = np.array([r[2] for r in rows])
    d = cr.real * math.pi / 2 - 2 * cs
    res.store('square_levels', cs)
    res.store('square_cross', np.stack([cr.real, cr.imag], -1))
    res.store('square_away', np.stack([aw.real, aw.imag], -1))
    dmed = float(np.median(d[:-1]))
    res.measure('square: step at code 0 (16-bit units, median over small levels)', dmed)
    res.measure('square: step per level', dict(zip(cs[:-1].astype(int).tolist(), d[:-1].round(2).tolist())))
    away_lin = float(np.max(np.abs(np.abs(aw[:-1]) * math.pi / 2 / (2 * cs[:-1]) - 1)))
    res.measure('square: away-from-0 linearity (fraction)', away_lin)
    R['square'] = {'d': dmed, 'F_equiv': 2 * dmed / math.pi, 'away_lin': away_lin, 'f': f_sq}
    print('  square: step at 0 = %.1f units (F equivalent %.1f), away-from-0 linearity %.3f'
          % (dmed, 2 * dmed / math.pi, away_lin))


def part_pairs(board, args, res, R):
    """Adjacent and wide code pairs through the sign mode: the level difference of each pair against
    the ideal 4 (c1 - c0) in 16-bit units. Adjacent pairs give e(c+1) - e(c) code by code (times the
    rotation): summed they give the table relative to its first code."""
    if not has_zc(board, args, res, 'pairs'):
        return
    f = args.freq
    k_ = large_k(board, args, f)
    a, b = [int(x) for x in args.pair_range.split(',')]
    adj = {}
    for c in range(a, b):
        L = level_diff(board, args, 4 * c, 4 * (c + 1), f, k_)
        adj[c] = L * math.pi / 2 - 4            # e(c+1) - e(c), 16-bit units, complex
    wide = {}
    for N in [int(x) for x in args.wide.split(',')]:
        L = level_diff(board, args, -4 * N, 4 * (N - 1), f, k_)
        wide[N] = L * math.pi / 2 - 4 * (2 * N - 1)
    bits = {}
    for k in range(args.bits + 1):
        for hi in ((2 ** k, 2 ** k - 1) if k >= 2 else (2 ** k,)):
            L = level_diff(board, args, 0, 4 * hi, f, k_)
            bits[hi] = L * math.pi / 2 - 4 * hi        # error of the level of code hi against code 0
    board.soc.dac_zc_off(args.gen)
    res.store('pairs_bits', np.array([[h, bits[h].real, bits[h].imag] for h in sorted(bits)]))
    res.measure('pairs: per-bit pattern errors (code hi against 0: |error| 16-bit units, angle)',
                {h: (round(abs(bits[h]), 2), round(float(np.degrees(np.angle(bits[h]))), 1)) for h in sorted(bits)})
    cs = sorted(adj)
    table = np.concatenate([[0], np.cumsum([adj[c] for c in cs])])     # e(c) - e(a), c = a..b
    res.store('pairs_adjacent', np.array([[c, adj[c].real, adj[c].imag] for c in cs]))
    res.store('pairs_wide', np.array([[N, wide[N].real, wide[N].imag] for N in sorted(wide)]))
    res.store('pairs_table', np.array([[a + i, t.real, t.imag] for i, t in enumerate(table)]))
    worst = sorted(cs, key=lambda c: -abs(adj[c]))[:3]
    res.measure('pairs: largest adjacent-pair errors (pair: |e(c+1)-e(c)|, angle)',
                {'%d/%d' % (c, c + 1): (round(abs(adj[c]), 2), round(float(np.degrees(np.angle(adj[c]))), 1)) for c in worst})
    res.measure('pairs: wide-pair errors (N: |error| 16-bit units)', {N: round(abs(wide[N]), 2) for N in sorted(wide)})
    R['pairs'] = {'adj': adj, 'wide': wide, 'worst': worst}
    print('  pairs: largest adjacent-pair errors at %s; wide pairs %s'
          % (', '.join('%d/%d %.1f' % (c, c + 1, abs(adj[c])) for c in worst),
             ', '.join('%d: %.1f' % (N, abs(wide[N])) for N in sorted(wide))))


def part_qmc(board, args, res, R):
    try:
        s0 = board.soc.get_dac_settings(args.gen)
        q0 = int(s0['QMCSettings']['OffsetCorrectionFactor'])
    except Exception as e:
        res.note('part qmc: QMC settings not readable (%s): skipped' % e)
        return
    base = R.get('transfer') or run_curve(board, args, res, 'qmc 0', args.freq)
    out = {q0: base}
    try:
        for q in [int(x) for x in args.qmc.split(',')]:
            got = board.soc.set_dac_qmc_offset(args.gen, q)
            res.check('QMC offset %d read back' % q, got == q, got, q, required=False)
            out[q] = run_curve(board, args, res, 'qmc %+d' % q, args.freq)
    finally:
        board.soc.set_dac_qmc_offset(args.gen, q0)
    R['qmc'] = out


def part_nqz(board, args, res, R):
    fs = board.cfg['gens'][args.gen]['fs']
    if not fs / 2 < args.nqz2_freq < fs:
        res.note('part nqz: %g MHz is not in zone 2 of the DAC (%g..%g MHz): skipped' % (args.nqz2_freq, fs / 2, fs))
        return
    R['nqz'] = (R.get('transfer') or run_curve(board, args, res, 'nqz 1', args.freq),
                run_curve(board, args, res, 'nqz 2 at %g MHz' % args.nqz2_freq, args.nqz2_freq, nqz=2))


def part_harm(board, args, res, R):
    f = args.harm_freq
    amps = [int(x) for x in args.amps.split(',')]
    out = {}
    for h in (1, 2, 3):
        out[h] = np.array([abs(point(board, args, tone_prog(board.soc, args.gen, args.ro, f, a, 0, args.reps,
                                                            ro_f=h * f))) for a in amps])
    k = out[1][-1] / amps[-1]
    for h in (1, 2, 3):
        res.store('harm_h%d' % h, out[h] / k)
    slope3 = float(np.polyfit(np.log(amps[:-1]), np.log(np.maximum(out[3][:-1] / k, 1e-3)), 1)[0])
    res.measure('harm: HD3 (gain units) per amplitude', dict(zip(amps, (out[3] / k).round(2).tolist())))
    res.measure('harm: HD2 (gain units) per amplitude', dict(zip(amps, (out[2] / k).round(2).tolist())))
    res.measure('harm: log-log slope of HD3 against amplitude', slope3)
    R['harm'] = {'slope3': slope3, 'hd3': out[3] / k, 'hd2': out[2] / k, 'amps': amps}
    print('  harm: HD3 slope %.2f (static step: about 0 below the step size; a polynomial: 3)' % slope3)


def part_imd(board, args, res, R):
    gcfg = board.cfg['gens'][args.gen]
    f, dl = args.freq, args.imd_delta
    fs, spc = gcfg['fs'], gcfg['samps_per_clk']
    n = min(int(PLEN * fs), gcfg['maxlen']) // spc * spc
    t = np.arange(n) / fs
    amps = [int(x) for x in args.amps.split(',')]
    im, main = [], []
    for a in amps:
        env = (np.round(a * np.cos(2 * np.pi * dl * t)), np.zeros(n))
        sig = {'kind': 'tones', 'tones': [(fold(f - dl, fs), a / 2, 0.0), (fold(f + dl, fs), a / 2, 0.0)]}
        main.append(abs(point(board, args, tone_prog(board.soc, args.gen, args.ro, f, a, 0, args.reps, ro_f=f - dl,
                                                     env=env, sig=sig))))
        im.append(abs(point(board, args, tone_prog(board.soc, args.gen, args.ro, f, a, 0, args.reps, ro_f=f - 3 * dl,
                                                   env=env, sig=sig))))
    main, im = np.array(main), np.array(im)
    k = main[-1] / (amps[-1] / 2)
    slope = float(np.polyfit(np.log(amps[:-1]), np.log(np.maximum(im[:-1] / k, 1e-3)), 1)[0])
    res.store('imd_im3', im / k)
    res.measure('imd: IM3 (gain units) per amplitude', dict(zip(amps, (im / k).round(2).tolist())))
    res.measure('imd: log-log slope of IM3 against amplitude', slope)
    R['imd'] = {'slope': slope}
    print('  imd: IM3 slope %.2f' % slope)


def part_atten(board, args, res, R):
    if args.board != 'box':
        res.note('part atten: RF Out attenuators exist only on a QICK box (--board box): skipped')
        return
    io = bt_box.BoxIO(board.soc)
    slot, chain = bt_box.gen_location(board.cfg, args.gen)
    settings = [[float(x) for x in s.split(',')] for s in args.att_steps.split(';')]

    def put(att):
        for stage, db in enumerate(att):
            io.set_att('dac', slot, chain, stage, db)

    board.cleanups.append(lambda: put(settings[0]))
    out = {}
    for att in settings:
        put(att)
        out[tuple(att)] = run_curve(board, args, res, 'RF Out %s dB' % '+'.join('%g' % a for a in att), args.freq)
    res.note('RF Out attenuators of slot %d chain %d left at %s dB (the attenuators are write-only: run '
             'box_session.py end to return the box to its recorded state)' % (slot, chain, settings[0]))
    R['atten'] = out


# ----------------------------------------------------------------------------------------------- DC output

def wave_prog(soccfg, g, ro, t_us, x_units, reps, mixer=0.0):
    """An arb envelope (I = x, 16-bit units, Q = 0) at frequency 0 and a decimated window over it."""
    from qick.asm_v2 import AveragerProgramV2
    gcfg = soccfg['gens'][g]
    rate = gcfg['f_fabric'] * gcfg['samps_per_clk'] / gcfg.get('interpolation', 1) \
        if gcfg.get('interpolation', 1) > 1 else gcfg['fs']
    rate = gcfg.get('f_dds', rate) if 'int4' in gcfg['type'] else rate
    spc = gcfg['samps_per_clk']
    n = int(round(t_us[-1] * rate)) // spc * spc
    n = min(n, gcfg['maxlen'] // spc * spc)
    tt = np.arange(n) / rate
    idata = np.clip(np.round(np.interp(tt, t_us, x_units)), -gcfg['maxv'], gcfg['maxv'])
    length = n / rate + 0.4

    class P(AveragerProgramV2):
        def _initialize(self, cfg):
            if gcfg.get('has_mixer'):
                self.declare_gen(ch=g, nqz=1, mixer_freq=mixer)
            else:
                self.declare_gen(ch=g, nqz=1)
            self.declare_readout(ch=ro, length=length)
            self.add_readoutconfig(ch=ro, name='rc', freq=0, gen_ch=g)
            self.add_envelope(ch=g, name='e', idata=idata, qdata=np.zeros(n))
            self.add_pulse(ch=g, name='p', style='arb', envelope='e', freq=0, phase=0, gain=1.0)

        def _body(self, cfg):
            self.send_readoutconfig(ch=ro, name='rc', t=0)
            self.reset_phases()
            self.pulse(ch=g, name='p', t=0.3)
            self.trigger(ros=[ro], t=0.1)
    plan = {'kind': 'loopback', 'gen': g, 'ro': ro, 'freq': 0.0, 'trig_t': 0.1, 'ro_len': length,
            'shape': 'const', 'reset_gen': True, 'segments': [(0.3, n / rate, 1.0)],
            'sig': {'kind': 'wave', 't0': 0.3, 't': list(tt), 'x': list(idata)}}
    return P(soccfg, reps=reps, final_delay=2.0, align=True, cfg={'plan': plan}), tt, idata


def dec_reps(board, args, length_us):
    """Shots per round and rounds for a decimated trace: the buffer holds length x shots samples."""
    ro = board.cfg['readouts'][args.ro]
    per = max(1, ro['buf_maxlen'] // int(math.ceil(length_us * ro['f_output']) + 1))
    return per, min(50, max(1, int(math.ceil(args.reps / per))))


def trace(board, args, prog, rounds=1):
    d = np.asarray(board.acquire_decimated(prog, rounds=rounds)[0], dtype=float)
    if d.ndim == 3:
        d = d[0]
    return iq(d)


def part_dc(board, args, res, R):
    g = args.dc_gen
    if g is None:
        res.note('part dc: give --dc-gen (the generator driving the DC output under test): skipped')
        return
    gcfg = board.cfg['gens'][g]
    board.allow(gens=sorted(board.gens | {g}), ros=sorted(board.ros))
    out = {}
    # 1. low-frequency sine: works through an AC-coupled readback
    board.prompt('Generator %d (DAC %s) to readout %d for the sine%s.' % (
        g, gcfg['dac'], args.ro, ' and the traces (a DC-coupled input)' if args.dc_readback == 'adc'
        else '; a DMM and a scope on the output for the levels and ramps'))
    out['sine'] = run_curve(board, args, res, 'dc gen %d sine %g MHz' % (g, args.dc_sine_freq), args.dc_sine_freq,
                            mixer=0.0 if gcfg.get('has_mixer') else None, g=g)
    res.between('dc sine: linearity at large gain', out['sine']['lin'], 0.0, 0.01)
    res.between('dc sine: F uncertainty (gain units)', out['sine']['sF'], 0.0, 5.0)
    levels = [int(x) for x in args.dc_levels.split(',')]
    lv = [-x for x in reversed(levels)] + [0] + levels
    A = args.ramp_amp
    if args.dc_readback == 'external':
        res.note('part dc: external readback. Each level is held while the operator reads the DC output.')
        vals = []
        for x in lv:
            board.run(wave_prog(board.soc, g, args.ro, [0, 50.0], [x, x], 1)[0], wait_s=0)
            v = board.ask_number('DC level of generator %d at [code %d] (mV, as read on the meter)' % (g, x))
            vals.append(v)
        if any(v is None for v in vals):
            res.note('part dc: not every level was read: no step fit')
        else:
            y = np.array(vals, float)
            x = np.array(lv, float)
            M = np.column_stack([x, np.sign(x), np.ones_like(x)])
            sol, *_ = np.linalg.lstsq(M, y, rcond=None)
            out['steps'] = {'F': sol[1] / sol[0], 'k_mV': sol[0]}
            res.measure('dc steps: step at 0 (16-bit units, half-step each side)', float(sol[1] / sol[0]))
        res.note('part dc: ramps and settling need a scope with external readback: run with a scope on the '
                 'output and --dc-readback adc on a DC-coupled readout for the automatic analysis')
        for name, (tt, xx) in {'ramp up': ([0, args.ramp_us], [-A, A]), 'ramp down': ([0, args.ramp_us], [A, -A])}.items():
            board.run(wave_prog(board.soc, g, args.ro, tt, xx, 100000)[0], wait_s=0)
            s = board.ask_number('%s: step at the zero crossing on the scope (mV; 0 if none)' % name)
            out[name] = s
            res.measure('dc %s: step seen on the scope (mV)' % name, s)
    else:
        res.note('part dc: ADC readback assumes a DC-coupled path into readout %d (the bare ZCU216 RF inputs are '
                 'AC-coupled: there ramps and steps come out differentiated and these fits do not apply)' % args.ro)
        # steps around 0: a staircase, each level 0.1 us
        hold = 0.15
        ts, xs = [], []
        for i, x in enumerate(lv):
            ts += [i * hold, (i + 1) * hold - 1e-4]
            xs += [x, x]
        per, rounds = dec_reps(board, args, ts[-1] + 0.4)
        prog, tt, xi = wave_prog(board.soc, g, args.ro, ts, xs, per)
        z = trace(board, args, prog, rounds)
        out['steps'] = staircase_fit(board, res, z, prog, lv, hold, g)
        for name, xx in (('ramp up', [-A, A]), ('ramp down', [A, -A])):
            per, rounds = dec_reps(board, args, args.ramp_us + 0.4)
            prog, tt, xi = wave_prog(board.soc, g, args.ro, [0, args.ramp_us], xx, per)
            z = trace(board, args, prog, rounds)
            out[name] = ramp_fit(board, res, z, prog, name, g)
        if 'ramp up' in out and 'ramp down' in out and out['ramp up'] and out['ramp down']:
            hyst = out['ramp up']['x0'] - out['ramp down']['x0']
            res.measure('dc ramps: crossing point up minus down (16-bit units)', hyst)
        out['settle'] = settle(board, args, res, g)
    R['dc'] = out


def window_times(board, prog):
    ro = prog.cfg['plan']['ro']
    ts = 1.0 / board.cfg['readouts'][ro]['f_output']
    return 0.1 + np.arange(10 ** 6) * ts


def path_delay(t, y, sig):
    """The output-to-readback delay (us): the shift of the commanded x(t) that best matches the trace."""
    best, tau = -1.0, 0.0
    for d in np.arange(0, 1.0, (t[1] - t[0]) if t.size > 1 else 0.01):
        x = np.interp(t - sig['t0'] - d, sig['t'], sig['x'], left=0.0, right=0.0)
        if np.std(x) == 0:
            continue
        c = abs(np.corrcoef(x, y)[0, 1])
        if c > best:
            best, tau = c, d
    return float(tau)


def staircase_fit(board, res, z, prog, lv, hold, g):
    p = prog.cfg['plan']
    y = z.real
    t = window_times(board, prog)[:y.size]
    tau = path_delay(t, y, p['sig'])
    res.measure('dc steps: path delay found (us)', tau)
    t0 = p['segments'][0][0] + tau
    means = []
    for i in range(len(lv)):
        a, b = t0 + i * hold + 0.3 * hold, t0 + (i + 1) * hold - 0.2 * hold
        sel = (t >= a) & (t < b)
        means.append(float(np.mean(y[sel])) if np.any(sel) else float('nan'))
    x = np.array(lv, float)
    m = np.array(means)
    ok = np.isfinite(m)
    M = np.column_stack([x, np.sign(x), np.ones_like(x)])[ok]
    sol, *_ = np.linalg.lstsq(M, m[ok], rcond=None)
    F = float(sol[1] / sol[0]) if sol[0] else float('nan')
    res.store('dc_steps_means', m)
    res.measure('dc steps: half-step at 0 (16-bit units)', F)
    print('  dc steps: half-step at code 0 = %.2f units' % F)
    return {'F': F, 'means': m}


def ramp_fit(board, res, z, prog, name, g):
    p = prog.cfg['plan']
    y = z.real
    t = window_times(board, prog)[:y.size]
    tau = path_delay(t, y, p['sig'])
    x = np.interp(t - p['sig']['t0'] - tau, p['sig']['t'], p['sig']['x'], left=np.nan, right=np.nan)
    ok = np.isfinite(x) & (np.abs(x) > 2)
    if np.sum(ok) < 10:
        res.note('dc %s: too few samples on the ramp' % name)
        return None
    M = np.column_stack([x[ok], np.sign(x[ok]), np.ones(np.sum(ok))])
    sol, *_ = np.linalg.lstsq(M, y[ok], rcond=None)
    F = float(sol[1] / sol[0])
    x0 = float(-sol[2] / sol[0])
    res.measure('dc %s: half-step at 0 (16-bit units)' % name, F)
    res.measure('dc %s: crossing point (16-bit units)' % name, x0)
    print('  dc %s: half-step %.2f, zero at %.2f units' % (name, F, x0))
    return {'F': F, 'x0': x0}


def settle(board, args, res, g):
    """A step +a -> -a (crossing 0) against K+a -> K-a (not crossing): time to within 10 % after the edge."""
    a, K, t1 = 32, 1024, 0.6
    out = {}
    for name, (lo, hi) in (('cross', (-a, a)), ('away', (K - a, K + a))):
        per, rounds = dec_reps(board, args, 2 * t1 + 0.4)
        prog, tt, xi = wave_prog(board.soc, g, args.ro, [0, t1, t1 + 1e-3, 2 * t1], [hi, hi, lo, lo], per)
        z = trace(board, args, prog, rounds)
        y = z.real
        t = window_times(board, prog)[:y.size]
        edge = prog.cfg['plan']['sig']['t0'] + t1 + path_delay(t, y, prog.cfg['plan']['sig'])
        pre = (t > edge - 0.25) & (t < edge - 0.05)
        post = (t > edge + 0.35) & (t < edge + 0.55)
        if not (np.any(pre) and np.any(post)):
            out[name] = None
            continue
        y0, y1 = np.mean(y[pre]), np.mean(y[post])
        after = (t >= edge) & (t < edge + 0.55)
        ys = np.convolve(y, np.ones(8) / 8, mode='same')          # 8 samples (26 ns) against the noise
        err = np.abs(ys[after] - y1) / (abs(y1 - y0) + 1e-12)
        bad = np.nonzero(err > 0.1)[0]
        ts = float(t[after][bad[-1]] - edge) if bad.size else 0.0
        out[name] = {'t_settle_us': ts, 'step': float(y1 - y0)}
        res.measure('dc settle %s: time to 10 %% after the edge (us)' % name, ts)
    if out.get('cross') and out.get('away'):
        res.measure('dc settle: crossing minus away (us)', out['cross']['t_settle_us'] - out['away']['t_settle_us'])
    return out


# ----------------------------------------------------------------------------------------------- verdicts

def verdicts(res, R):
    """One line per hypothesis, from whatever parts ran."""
    lines = []

    def say(h, verdict, why):
        lines.append('%-34s %-14s %s' % (h, verdict, why))
        res.check('verdict %s' % h, True, verdict, rule=why, required=False)

    tr = R.get('transfer')
    refs = R.get('refs')
    if refs:
        clean = max(refs['nopulse'], refs['leak_short'], refs['leak_long']) <= max(2.0, 5 * refs['noise'])
        say('X  measurement artefacts', 'excluded' if clean else 'PRESENT',
            'no-pulse %.2f, previous-shot leakage %.2f / %.2f gain units; F flips with the pulse sign, so a '
            'constant leak (another source at f) is in c, not F' % (refs['nopulse'], refs['leak_short'], refs['leak_long']))
    if tr:
        say('floor present', 'yes' if sig_level(tr['F'], tr['sF']) else 'no',
            'F = %.2f +/- %.2f gain units at %.4g MHz' % (tr['F'], tr['sF'], R.get('args_freq', 0)))
    fr = R.get('freq')
    if fr:
        b = fr['incommensurate']
        fs = R['fs']
        rows, ok1 = [], True
        for name in ('fs/8', 'fs/4 phase 45', 'fs/4 phase 0'):
            pred = h1_shape(R['freq_mhz'][name], fs, R['freq_phase'][name]) / \
                h1_shape(R['freq_mhz']['incommensurate'], fs, 0.0)
            meas = ratio(fr[name], b)
            err = abs(meas) * math.hypot(fr[name]['sF'] / (abs(fr[name]['F']) + 1e-12), b['sF'] / (abs(b['F']) + 1e-12))
            good = abs(meas - pred) <= max(0.15 * abs(pred), 3 * err)
            ok1 &= good
            rows.append('%s %.2f (H1 %.2f)' % (name, meas, pred))
        shp = code_shape(tr['E'], tr['sE']) if tr else {}
        flat = shp.get('decay', 1.0) > 0.6
        if not flat:
            rows.append('but the excess decays with amplitude (%.2f of its small-gain value at %d)'
                        % (shp['decay'], shp['r_top']))
        say('H1 static mid-scale step', 'consistent' if ok1 and flat and sig_level(b['F'], b['sF']) else 'contradicted',
            'F relative to %.4g MHz: %s' % (R['freq_mhz']['incommensurate'], ', '.join(rows)))
        f4, f8 = R['freq_mhz']['fs/4 phase 45'], R['freq_mhz']['fs/8']
        r48 = ratio(fr['fs/4 phase 45'], fr['fs/8'])
        say('H2 glitch at each crossing', 'consistent' if abs(r48 - f4 / f8) < 0.3 * f4 / f8 else 'contradicted',
            'F would scale with the crossing rate: fs/4 over fs/8 = %.2f, glitch %.1f' % (r48, f4 / f8))
    if tr and tr.get('E'):
        shp = code_shape(tr['E'], tr['sE'])
        if 'plateau_ok' in shp and 'decay' in shp and 'angle' in shp:
            ok = shp['plateau_ok'] and shp['decay'] < 0.6 and shp['angle_spread'] < 20 and \
                abs(shp['E14']) > 5 * tr['sE']
            say('H7 low bits (truncate + per-bit)', 'consistent' if ok else 'contradicted',
                'excess at registers 1-4 %.1f at %.0f deg (spread %.1f), change at 5 %s, %.2f of it left at %d, '
                'angle spread %.0f deg' % (abs(shp['E14']), np.degrees(np.angle(shp['E14'])), shp['plateau'],
                                           '%.1f' % shp['break5'] if 'break5' in shp else 'not measured',
                                           shp['decay'], shp['r_top'], shp['angle_spread']))
        else:
            say('H7 low bits (truncate + per-bit)', 'cannot tell', 'needs gain registers 1-4 and one >= 32 in --small')
    dec = R.get('decoder')
    if dec and len(dec) == 2:
        rr = dec[2]['F'] / dec[1]['F'] if dec[1]['F'] else float('nan')
        say('H4 decoder (mid-scale cells)', 'yes' if abs(rr) < 1 / 3 else 'no',
            'F linearity / F SNR = %.2f (max SNR %.1f, max linearity %.1f)' % (rr, dec[1]['F'], dec[2]['F']))
        say('H3 digital (generator)', 'excluded' if not same(dec[1], dec[2]) else 'not excluded by decoder',
            'a digital floor does not depend on the decoder; simulation: generator error < 0.6 units')
    elif tr:
        say('H3 digital (generator)', 'excluded' if abs(tr['F']) > 2 else 'cannot tell',
            'simulation: generator error < 0.6 units; measured F %.1f' % tr['F'])
    if R.get('adc'):
        a, b = R['adc']
        say('H5 ADC side', 'yes' if not same(a, b) else 'excluded',
            'F with the RF-ADC attenuator up: %.1f against %.1f' % (b['F'], a['F']))
    if R.get('atten'):
        v = list(R['atten'].values())
        say('H6 analog after the DAC', 'yes' if not same(v[0], v[-1]) else 'excluded',
            'F at the RF Out attenuations: %s' % ', '.join('%.1f' % x['F'] for x in v))
    if R.get('nqz'):
        a, b = R['nqz']
        say('   Nyquist zone 2', 'same F' if same(a, b) else 'different F',
            'H1 predicts the same F in gain units: %.1f against %.1f' % (b['F'], a['F']))
    if R.get('offset'):
        o = R['offset']
        offs = [k for k in o if k != 0]
        gone = all(abs(o[k]['F']) < max(3 * o[k]['sF'], abs(o[0]['F']) / 5) for k in offs)
        say('   zc offset removes it', 'yes' if gone else 'no',
            'H1 and H2: no crossing, no floor. F at offsets %s: %s' % (offs, ', '.join('%.1f' % o[k]['F'] for k in offs)))
    if R.get('dither'):
        d = R['dither']
        base = d[('off', 0)]['F']
        best = min((v['F'] for k, v in d.items() if k[0] != 'off'), key=abs)
        worst = max((v['F'] for k, v in d.items() if k[0] != 'off'), key=abs)
        say('   zc dither', 'reduces' if abs(best) < abs(base) / 3 else ('increases' if abs(worst) > 1.5 * abs(base) else 'little effect'),
            'H1: dither linearizes the step (F down); H2: more crossings (F up). F off %.1f, best %.1f, worst %.1f'
            % (base, best, worst))
    if R.get('square'):
        s = R['square']
        say('   zc raw square', 'step %.0f units' % s['d'],
            'the step at code 0 itself (F equivalent %.1f); away from 0 linear to %.3f' % (s['F_equiv'], s['away_lin']))
    if R.get('ditherfix'):
        d = R['ditherfix']
        base = d[0]['max_small']
        ons = {k: v['max_small'] for k, v in d.items() if k}
        best = min(ons, key=ons.get)
        say('   zc dither fix (RPDF, gated)', 'removes it' if ons[best] < max(base / 10, 3 * d[best]['noise'] + 1)
            else ('reduces' if ons[best] < base / 2 else 'little effect'),
            'largest |excess| at gain <= 64: off %.1f, %s' % (base, ', '.join('%d bits %.1f' % kv for kv in sorted(ons.items()))))
    if R.get('pairs'):
        p = R['pairs']
        say('   zc code pairs', 'worst %s' % '/'.join('%d,%d' % (c, c + 1) for c in p['worst'][:1]),
            'largest |e(c+1) - e(c)|: %s (16-bit units; H7 predicts them at the binary carries, largest at -1/0)'
            % ', '.join('%d/%d %.1f' % (c, c + 1, abs(p['adj'][c])) for c in p['worst']))
    if R.get('qmc'):
        q = R['qmc']
        keys = sorted(q)
        moved = any(not same(q[keys[0]], q[k]) for k in keys[1:])
        say('   QMC offset on tile 0', 'acts' if moved else 'no effect seen',
            'F at QMC offsets %s: %s' % (keys, ', '.join('%.1f' % q[k]['F'] for k in keys)))
    if R.get('harm'):
        s = R['harm']['slope3']
        say('   HD3 against amplitude', 'step-like' if s < 1.5 else 'polynomial',
            'log-log slope %.2f (static step: ~0 at amplitudes above the step; cubic: 3)' % s)
    if R.get('imd'):
        s = R['imd']['slope']
        say('   IM3 against amplitude', 'step-like' if s < 1.5 else 'polynomial', 'log-log slope %.2f' % s)
    if R.get('dc'):
        d = R['dc']
        say('   DC output, sine', 'F %.1f +/- %.1f' % (d['sine']['F'], d['sine']['sF']),
            'the same fit at %g MHz on the DC generator' % R.get('dc_sine', 0))
        if d.get('steps'):
            say('   DC output, steps', 'half-step %.2f' % d['steps']['F'], 'levels around code 0')
    print('\nverdicts:')
    for ln in lines:
        print('  ' + ln)
    res.measure('verdicts', lines)


def body(board, args, res):
    parts = ORDER if args.parts == 'all' else QUICK if args.parts == 'quick' else [x.strip() for x in args.parts.split(',')]
    for p in parts:
        if p not in ORDER:
            raise H.Abort('unknown part %r; parts: %s' % (p, ', '.join(ORDER)))
    parts = [p for p in ORDER if p in parts]
    if args.path == 'fridge':
        raise H.Skip('T12 runs on a loopback cable (or a box RF Out -> RF In cable), not through the fridge')
    board.allow(gens=[args.gen], ros=[args.ro])
    blockname = board.cfg['gens'][args.gen]['dac']
    board.prompt('Cable from generator %d output (DAC %s) to readout %d input (ADC %s).'
                 % (args.gen, blockname, args.ro, board.cfg['readouts'][args.ro]['adc']))
    try:
        res.measure('DAC %s settings' % blockname, board.soc.get_dac_settings(args.gen))
    except Exception as e:
        res.note('DAC settings not read back (%s)' % e)
    res.measure('zc stage', board.cfg['gens'][args.gen].get('zc'))
    R = {'args_freq': args.freq, 'dc_sine': args.dc_sine_freq}
    for p in parts:
        print('-- part %s' % p)
        globals()['part_' + p](board, args, res, R)
    verdicts(res, R)


def main(argv=None):
    return H.main('t12_zero_crossing', __doc__, IMAGES, 'r31', add_args, body, argv)


if __name__ == '__main__':
    sys.exit(main())
