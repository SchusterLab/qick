#!/usr/bin/env python3
"""T04 new generator against old: axis_sg_b_v1 (generator 0) against axis_signal_gen_v6 (generator 1)
on DAC tile 0 of image sgb (A12).

Both generators sit on DAC tile 0 (same 9584.64 Msps converter clock, same 599.04 MHz fabric clock).
The same programs run on each, looped back into readout 0 with phase resets on generator and readout:

  amplitude   const pulse, gain --gain, at every frequency: B/v6 = 0 dB +/- 0.5 dB (COMPAT_HALF=1: B
              is scaled like v6)
  delay       phase of the received pulse against frequency; the slope of (B - v6) gives B's extra delay:
              2 generator clocks = 3.339 ns +/- 0.4 ns (AxisSgB.LAT_VS_V6). The pulse edges give a coarse
              value that must agree within 1.5 ns.
  coherence   10 repeats at one frequency: phase spread below 1 degree on each generator
  envelope    Gaussian pulse: |B| against |v6| shifted by the measured delay: correlation >= 0.99,
              peak ratio 0 dB +/- 0.5 dB
  burst       16 back-to-back const pulses of 5 and 8 generator clocks, alternating gain, dispatched every
              3 tProc cycles (the fastest a tProc wave port can dispatch): no late flag, and B's trace
              matches v6's (correlation >= 0.95). 3-clock pulses are run too, for information: the tProc
              cannot keep up with them, so both generators show the same gaps. A pulse every generator
              clock needs the QICK II player, which no image has.
  time zero   (information) B's phase with only the readout reset, after each of --reloads bitstream
              loads: either constant, or stepping by one generator clock of phase (synchroniser note in
              qick2-generator.md section 8)

Cabling (default --cabling swap): ONE coax cable, with at least 10 dB attenuation (optional), from the
DAC output of generator 1 (DAC tile 0 block 1) to the ADC input of readout 0 (ADC tile 2 block 0). The
script asks you to move the cable's DAC end to generator 0's output (DAC tile 0 block 0) and back again.
One cable moved between the two outputs takes cable and ADC out of the comparison. With
--cabling combiner both DAC outputs go through a two-way combiner into the ADC: no moving, but the two
paths' length difference adds to the measured delay (give it with --path-skew-ns if known).
No other output is driven. Nothing else may be connected to the ADC.

--scope: instead of the loopback, play identical pulses on generators 0 and 1 together (with a 3.3 V
trigger on PMOD0 pin 0) for --scope-seconds, and type the delay and amplitude you read on an oscilloscope
of at least 4 GHz bandwidth: expected 3.34 ns and equal amplitude.

Both modes also check amplitude tracking: B/v6 at gains g, g/2 and g/4 stays the same within 0.3 dB
(each trace fitted as a multiple of the same generator's trace at g, so the path cancels).

--board box --path fridge (README, "Through the fridge"): the same comparison through RF Out -> cryostat
feedline -> RF In on a QICK box, after box_session.py start. The feedline comes from the site file
(--feedline; its generator must be B, generator 0 on the lab images). The box is set up and restored by
bt_box (bias never touched), the drive is capped at the operating point, and the path is characterised
first: a sweep picks a frequency clear of resonances and of the site file's excluded bands (tone and DAC
image), or --fridge-freq; the delay is measured; and the drive is stepped down from --drive-gain until
+/-6 dB steps give +/-6 dB (the receive chain compresses before the card at high drive). Every criterion
is relative, generator B against v6 at the same settings:
  - the frequency points are f0 +/- --span/2, minus excluded ones;
  - with --cabling swap (default) the feedline's fridge input cable starts on B's output, as the
    measurement has it; the script asks you to move it to v6's output (unplugging that output's own
    cable for the duration) and back again, so the cabling ends as it was found;
  - with --cabling combiner both RF Out chains go through a two-way combiner in front of the fridge input,
    and the two generators are measured interleaved, alternating order at every point;
  - delay, coherence (spread of the B - v6 phase difference), envelope, bursts and tracking as above;
  - the absolute amplitude ratio includes the difference between RF Out chains 0 and 1 (attenuator
    accuracy alone is +/-(0.3 dB + 7 %)), so its tolerance is --amp-tol-db (default 1.5 dB here);
  - no time-zero reloads (a load resets the RF-ADC attenuator and closes the gate).
"""
import sys

import numpy as np

import bt_box
import bt_harness as H
from bt_harness import iq, plateau, rising_edge, db, wrap_deg

IMAGES = ('sgb',)


def add_args(p):
    p.add_argument('--b-gen', type=int, default=None, help='generator with axis_sg_b_v1 (default 0; fridge: the '
                                                           'feedline\'s generator, which must be it)')
    p.add_argument('--v6-gen', type=int, default=1, help='v6 generator to compare with (default 1, same tile)')
    p.add_argument('--ro', type=int, default=None, help='default 0; fridge: the feedline\'s readout')
    p.add_argument('--cabling', choices=['swap', 'combiner'], default='swap',
                   help='swap (default: one cable moved between the two outputs) or combiner')
    p.add_argument('--path-skew-ns', type=float, default=0.0,
                   help='combiner only: (path from B) - (path from v6), ns, subtracted from the delay')
    p.add_argument('--gain', type=float, default=0.3)
    p.add_argument('--fmin', type=float, default=400.0, help='MHz')
    p.add_argument('--fmax', type=float, default=1000.0, help='MHz')
    p.add_argument('--nf', type=int, default=21)
    p.add_argument('--reps', type=int, default=None, help='shots per point (default 20, fridge 60)')
    p.add_argument('--avg-rounds', type=int, default=None,
                   help='rounds averaged for the envelope, burst and tracking traces (default 1, fridge 10)')
    p.add_argument('--span', type=float, default=60.0, help='fridge: frequency span around the test frequency, MHz')
    p.add_argument('--amp-tol-db', type=float, default=None, help='B/v6 amplitude tolerance (default 0.5, fridge 1.5)')
    p.add_argument('--trig-offset', type=float, default=0.0, help='readout window start after the pulse, us')
    p.add_argument('--reloads', type=int, default=2, help='bitstream reloads for the time-zero check (0 skips)')
    p.add_argument('--scope', action='store_true', help='oscilloscope mode (see above)')
    p.add_argument('--scope-seconds', type=float, default=60.0)
    bt_box.add_path_args(p)


# --------------------------------------------------------------------------------------------
# programs

PULSE_T = 0.1          # us after the phase reset
RO_LEN = 0.8           # us readout window


def make_program(soccfg, g, ro, f, kind, args, reps=None, burst_len=None, scale=1.0):
    """One shot: readout config, phase reset, the pulse(s) on generator g, one readout window."""
    from qick.asm_v2 import AveragerProgramV2
    gain = args.gain * scale
    nqz = bt_box.nqz_for(soccfg, g, f)
    gcfg = soccfg['gens'][g]
    t_gen = 1.0 / gcfg['f_fabric']                      # us per generator clock
    dt_disp = 3.0 / soccfg['tprocs'][0]['f_time']        # fastest dispatch on one wave port
    plan = {'kind': 'loopback', 'gen': g, 'ro': ro, 'freq': f, 'gain': gain, 'pulse_t': PULSE_T,
            'trig_t': PULSE_T + args.trig_offset, 'ro_len': RO_LEN, 'shape': kind,
            'reset_gen': kind != 'timezero', 'segments': []}
    if kind in ('const', 'timezero'):
        plan['segments'] = [(PULSE_T, 0.2, gain)]
    elif kind == 'gauss':
        plan['sigma'] = 0.02
        plan['segments'] = [(PULSE_T, 0.1, gain)]
    elif kind == 'burst':
        plan['segments'] = [(PULSE_T + k * dt_disp, burst_len * t_gen, gain * (1.0 if k % 2 == 0 else 0.5))
                            for k in range(16)]
        plan['burst_len'] = burst_len

    class P(AveragerProgramV2):
        def _initialize(self, cfg):
            self.declare_gen(ch=g, nqz=nqz)
            self.declare_readout(ch=ro, length=RO_LEN)
            self.add_readoutconfig(ch=ro, name='rc', freq=f, gen_ch=g)
            if kind == 'gauss':
                self.add_gauss(ch=g, name='env', sigma=0.02, length=0.1)
                self.add_pulse(ch=g, name='p', style='arb', envelope='env', freq=f, phase=0, gain=gain)
            elif kind == 'burst':
                self.add_pulse(ch=g, name='hi', style='const', freq=f, phase=0, gain=gain,
                               length=burst_len * t_gen)
                self.add_pulse(ch=g, name='lo', style='const', freq=f, phase=0, gain=gain * 0.5,
                               length=burst_len * t_gen)
            else:
                self.add_pulse(ch=g, name='p', style='const', freq=f, phase=0, gain=gain, length=0.2)

        def _body(self, cfg):
            self.send_readoutconfig(ch=ro, name='rc', t=0)
            if kind == 'timezero':
                self.reset_phases(gens=[], ros=[ro])
            else:
                self.reset_phases()
            if kind == 'burst':
                for k in range(16):
                    self.pulse(ch=g, name='hi' if k % 2 == 0 else 'lo', t=PULSE_T + k * dt_disp)
            else:
                self.pulse(ch=g, name='p', t=PULSE_T)
            self.trigger(ros=[ro], t=PULSE_T + args.trig_offset)
    return P(soccfg, reps=reps or args.reps, final_delay=1.0, align=True, cfg={'plan': plan})


def shots(d):
    """acquire_decimated() data of one readout -> (shots, samples) complex."""
    a = np.asarray(d, dtype=float)
    if a.ndim == 2:
        a = a[None]
    return iq(a)


def measure_pulse(board, g, ro, f, kind, args, reps=None, burst_len=None, scale=1.0, rounds=1):
    prog = make_program(board.soc, g, ro, f, kind, args, reps=reps, burst_len=burst_len, scale=scale)
    late = None
    try:
        d = board.acquire_decimated(prog, rounds=rounds)[0]
    except RuntimeError as e:
        if 'late' not in str(e) and 'overflow' not in str(e):
            raise
        late = str(e)
        d = None
    if d is None:
        return None, late
    z = shots(d)
    ts = 1.0 / board.cfg['readouts'][ro]['f_output'] * 1e3    # ns per decimated sample
    zm = z.mean(axis=0)
    top = plateau(zm)
    mean_top = zm[top].mean()
    return {'z': zm, 'shots': z, 'ts': ts, 'amp': abs(mean_top), 'phase': np.degrees(np.angle(mean_top)),
            'edge_ns': rising_edge(zm, ts),
            'shot_phase_std': float(np.std(wrap_deg(np.degrees(np.angle(z[:, top].mean(axis=1))) -
                                                    np.degrees(np.angle(mean_top)))))}, late


def run_sets(board, pairs, args, freqs, res):
    """Everything measured on the generators in pairs [(g, label)]. With two generators (combiner) they
    are interleaved: at every point both are measured, the order alternating from point to point."""
    outs = {lab: {'const': [], 'gauss': None, 'burst': {}, 'repeat_phase': [], 'track': {}} for _, lab in pairs}

    def order(i):
        return pairs if i % 2 == 0 else pairs[::-1]
    for i, f in enumerate(freqs):
        for g, lab in order(i):
            m, late = measure_pulse(board, g, args.ro, f, 'const', args)
            if m is None:
                raise RuntimeError('generator %d, %.1f MHz: unexpected tProc flag: %s' % (g, f, late))
            outs[lab]['const'].append(m)
    fmid = freqs[len(freqs) // 2]
    for i in range(10):
        for g, lab in order(i):
            m, _ = measure_pulse(board, g, args.ro, fmid, 'const', args)
            outs[lab]['repeat_phase'].append(m['phase'])
    nr = args.avg_rounds
    for g, lab in pairs:
        outs[lab]['gauss'], _ = measure_pulse(board, g, args.ro, fmid, 'gauss', args, rounds=nr)
    for L in (8, 5, 3):
        for g, lab in pairs:
            outs[lab]['burst'][L] = measure_pulse(board, g, args.ro, fmid, 'burst', args, burst_len=L, rounds=nr)
    for k in (1.0, 0.5, 0.25):
        for g, lab in pairs:
            m, _ = measure_pulse(board, g, args.ro, fmid, 'const', args, scale=k, rounds=3 * nr)
            outs[lab]['track'][k] = m['z']
    for _, label in pairs:
        out = outs[label]
        res.store('%s_amp' % label, [m['amp'] for m in out['const']])
        res.store('%s_phase_deg' % label, [m['phase'] for m in out['const']])
        res.store('%s_edge_ns' % label, [m['edge_ns'] for m in out['const']])
        res.store('%s_const_trace_fmid' % label, np.stack([out['const'][len(freqs) // 2]['z'].real,
                                                           out['const'][len(freqs) // 2]['z'].imag], -1))
    return outs


def shift(z, ns, ts):
    """|z| delayed by ns (linear interpolation)."""
    n = np.arange(len(z))
    return np.interp(n - ns / ts, n, np.abs(z), left=0, right=0)


def corr(a, b):
    a = a - a.mean()
    b = b - b.mean()
    return float(np.dot(a, b) / np.sqrt(np.dot(a, a) * np.dot(b, b)))


# --------------------------------------------------------------------------------------------


def scope_mode(board, args, res):
    from qick.asm_v2 import AveragerProgramV2
    gb, gv, f = args.b_gen, args.v6_gen, 0.5 * (args.fmin + args.fmax)
    board.allow(gens=[gb, gv], ros=[])

    class P(AveragerProgramV2):
        def _initialize(self, cfg):
            for g in (gb, gv):
                self.declare_gen(ch=g, nqz=1)
                self.add_pulse(ch=g, name='p%d' % g, style='const', freq=f, phase=0, gain=args.gain, length=0.05)

        def _body(self, cfg):
            self.reset_phases()
            self.trigger(pins=[0], t=0.1)
            for g in (gb, gv):
                self.pulse(ch=g, name='p%d' % g, t=0.1)
    reps = int(args.scope_seconds / 2e-6)
    prog = P(board.soc, reps=reps, final_delay=2.0, align=True, cfg={'plan': {'kind': 'scope', 'freq': f}})
    board.prompt('Connect DAC outputs of generator %d and %d to two oscilloscope inputs (50 ohm), and PMOD0 '
                 'pin 0 to the trigger input. Nothing else.' % (gb, gv))
    board.run(prog, wait_s=0.5)
    dt = board.ask_number('Delay of generator %d after generator %d, ns (pulse edges or carrier)' % (gb, gv))
    ratio = board.ask_number('Amplitude ratio generator %d / generator %d, dB' % (gb, gv))
    board.stop()
    if dt is not None:
        res.within('scope: B delay after v6', dt, 3.339, 0.3, 'ns')
    if ratio is not None:
        res.within('scope: B/v6 amplitude', ratio, 0.0, 0.5, 'dB')


def body(board, args, res):
    fridge = args.path == 'fridge'
    if args.scope and fridge:
        raise H.Abort('--scope is a bare-board mode')
    if fridge:
        bt_box.fridge_channels(board, args, attrs=('b_gen', 'ro'))
    args.b_gen = 0 if args.b_gen is None else args.b_gen
    args.ro = 0 if args.ro is None else args.ro
    if args.scope:
        return scope_mode(board, args, res)
    if args.reps is None:
        args.reps = 60 if fridge else 20
    if args.avg_rounds is None:
        args.avg_rounds = 10 if fridge else 1
    if args.amp_tol_db is None:
        args.amp_tol_db = 1.5 if fridge else 0.5
    gb, gv, ro = args.b_gen, args.v6_gen, args.ro
    cfg = board.cfg
    if cfg['gens'][gb]['type'] != 'axis_sg_b_v1' or cfg['gens'][gv]['type'] != 'axis_signal_gen_v6':
        raise H.Abort('generator %d must be axis_sg_b_v1 and %d axis_signal_gen_v6 (found %s, %s)'
                      % (gb, gv, cfg['gens'][gb]['type'], cfg['gens'][gv]['type']))
    lat_clocks = cfg['gens'][gb].get('latency_vs_v6', 2)
    t_gen_ns = 1e3 / cfg['gens'][gb]['f_fabric']
    expect_ns = lat_clocks * t_gen_ns
    res.measure('expected extra delay of B', expect_ns, 'ns')
    if fridge:
        board.allow(gens=[gb], ros=[ro])
        if args.cabling == 'combiner':
            board.allow(gens=[gv, gb], ros=[ro])
            board.prompt('RF Out of generators %d and %d (DAC %s and %s) through a two-way combiner, equal cables, '
                         'into the fridge input; the fridge output into the RF In of readout %d (ADC %s).'
                         % (gb, gv, cfg['gens'][gb]['dac'], cfg['gens'][gv]['dac'], ro, cfg['readouts'][ro]['adc']))
        else:
            board.prompt('The feedline\'s fridge input cable on the RF Out of generator %d (DAC %s), as the '
                         'measurement has it; the fridge output into the RF In of readout %d (ADC %s).'
                         % (gb, cfg['gens'][gb]['dac'], ro, cfg['readouts'][ro]['adc']))
        path = bt_box.maybe_fridge(board, args, res, gens=[gb, gv], ro=ro, ref_gen=gb)
        args.gain = path.gain
        args.trig_offset = path.trig_offset_us
        if args.reloads:
            res.note('time-zero reloads skipped on the fridge path')
            args.reloads = 0
        freqs = path.freq + np.linspace(-args.span / 2, args.span / 2, args.nf)
        freqs = np.array([f for f in freqs if not path.avoid(f)])
    else:
        freqs = np.linspace(args.fmin, args.fmax, args.nf)
    res.store('freqs_MHz', freqs)

    if args.cabling == 'swap':
        # loopback: v6 first, then B, then v6 again. Fridge: the cable starts on B's output (the feedline's
        # own drive), so B first, then v6, then back to B, which leaves the cabling as it was found.
        dac = lambda g: cfg['gens'][g]['dac']
        if fridge:
            (g1, l1), (g2, l2) = (gb, 'b'), (gv, 'v6')
        else:
            (g1, l1), (g2, l2) = (gv, 'v6'), (gb, 'b')
            board.prompt('Cable from generator %d output (DAC tile 0 block %s) to readout %d input (ADC %s).'
                         % (gv, dac(gv)[1], ro, cfg['readouts'][ro]['adc']))
        board.allow(gens=[g1], ros=[ro])
        first = run_sets(board, [(g1, l1)], args, freqs, res)[l1]
        if fridge:
            board.prompt('Move the feedline\'s fridge input cable from DAC %s (generator %d) to DAC %s (generator %d). '
                         'Unplug the cable that is on DAC %s now (another feedline\'s drive) and leave it open; it '
                         'goes back at the next prompt.' % (dac(gb), gb, dac(gv), gv, dac(gv)))
        else:
            board.prompt('Move the cable to generator %d\'s output (DAC %s).' % (g2, dac(g2)))
        board.allow(gens=[g2], ros=[ro])
        second = run_sets(board, [(g2, l2)], args, freqs, res)[l2]
        # time zero needs the cable on B: after the second set on the loopback (no reloads on the fridge)
        tz = time_zero(board, args, res, freqs) if args.reloads and not fridge else None
        if fridge:
            board.prompt('Move the fridge input cable back to DAC %s (generator %d) and plug the other cable back '
                         'into DAC %s, as found (reseat check).' % (dac(gb), gb, dac(gv)))
        else:
            board.prompt('Move the cable back to generator %d output (reseat check).' % g1)
        board.allow(gens=[g1], ros=[ro])
        outs = {l1: first, l2: second}
        v6, b = outs['v6'], outs['b']
        fmid = freqs[len(freqs) // 2]
        again, _ = measure_pulse(board, g1, ro, fmid, 'const', args)
        ref = first['const'][len(freqs) // 2]
        reseat_db = db(again['amp'] / ref['amp'])
        reseat_deg = float(wrap_deg(again['phase'] - ref['phase']))
        res.within('reseat: %s amplitude repeats' % l1, reseat_db, 0.0, 0.5 if fridge else 0.3, 'dB')
        res.within('reseat: %s phase repeats' % l1, reseat_deg, 0.0, 5.0, 'deg', required=not fridge)
    else:
        board.allow(gens=[gv, gb], ros=[ro])
        if not fridge:
            board.prompt('Generators %d and %d outputs through a two-way combiner into readout %d input.' % (gb, gv, ro))
        outs = run_sets(board, [(gv, 'v6'), (gb, 'b')], args, freqs, res)
        v6, b = outs['v6'], outs['b']
        tz = time_zero(board, args, res, freqs) if args.reloads else None

    # amplitude
    ratios = np.array([db(mb['amp'] / mv['amp']) for mb, mv in zip(b['const'], v6['const'])])
    res.store('amp_ratio_dB', ratios)
    res.within('amplitude B/v6 (mean over frequency)', float(ratios.mean()), 0.0, args.amp_tol_db, 'dB')
    res.check('amplitude B/v6 at every frequency within %g dB of its mean' % 0.5,
              bool(np.all(np.abs(ratios - ratios.mean()) <= 0.5)), float(np.max(np.abs(ratios - ratios.mean()))),
              '<= 0.5', 'dB')
    # tracking: each generator's trace at g/2 and g/4 fitted as a multiple of its own trace at g (least
    # squares over the whole window, so noise in single samples matters little); B against v6
    def scale(z, ref):
        return float(np.real(np.vdot(ref, z)) / np.real(np.vdot(ref, ref)))
    track = {k: db(scale(b['track'][k], b['track'][1.0]) / scale(v6['track'][k], v6['track'][1.0]))
             for k in (1.0, 0.5, 0.25)}
    res.measure('amplitude B/v6 at gain x1, x1/2, x1/4, relative to x1', [track[k] for k in (1.0, 0.5, 0.25)], 'dB')
    res.between('amplitude tracking: B/v6 the same at g, g/2, g/4 (spread)',
                float(max(track.values()) - min(track.values())), 0.0, 0.3, 'dB')

    # delay: the pulse edges give a coarse value that resolves whole turns of phase; the phase slope
    # against frequency gives the fine value
    edge_ns = float(np.nanmean([mb['edge_ns'] - mv['edge_ns'] for mb, mv in zip(b['const'], v6['const'])])) \
        - args.path_skew_ns
    raw = np.radians([mb['phase'] - mv['phase'] for mb, mv in zip(b['const'], v6['const'])])
    coarse = -2 * np.pi * freqs * (edge_ns + args.path_skew_ns) * 1e-3
    dphi = coarse + np.angle(np.exp(1j * (raw - coarse)))
    slope, icpt = np.polyfit(freqs, np.degrees(dphi), 1)            # deg per MHz
    tau_ns = -slope / 360.0 * 1e3 - args.path_skew_ns
    resid = np.degrees(dphi) - np.polyval([slope, icpt], freqs)
    res.store('dphase_deg', np.degrees(dphi))
    res.measure('phase-slope fit residual rms', float(np.sqrt(np.mean(resid ** 2))), 'deg')
    res.within('extra delay of B (phase slope)', tau_ns, expect_ns, 0.4, 'ns')
    res.measure('phase intercept B - v6 (path and block difference)', float(wrap_deg(icpt)), 'deg')
    res.within('extra delay of B (pulse edges)', edge_ns, tau_ns, 1.5, 'ns')

    # coherence: in the fridge the path's own phase drifts, so only the B - v6 difference must hold still
    for lab, s in (('B', b), ('v6', v6)):
        std = float(np.std(wrap_deg(np.array(s['repeat_phase']) - s['repeat_phase'][0])))
        res.between('phase spread over 10 runs, %s' % lab, std, 0.0, 1.0, 'deg', required=not fridge)
        res.measure('shot-to-shot phase spread within a run, %s' % lab, s['const'][0]['shot_phase_std'], 'deg')
    if args.cabling == 'combiner':
        dd = wrap_deg(np.array(b['repeat_phase']) - np.array(v6['repeat_phase']))
        res.between('phase spread of B - v6 over 10 interleaved runs', float(np.std(wrap_deg(dd - dd[0]))),
                    0.0, 1.0, 'deg')

    # envelope
    ts = b['gauss']['ts']
    gb_abs = np.abs(b['gauss']['z'])
    gv_abs = shift(v6['gauss']['z'], tau_ns, ts)
    c = corr(gb_abs, gv_abs)
    res.between('Gaussian envelope: correlation B with delayed v6', c, 0.99, 1.0)
    res.within('Gaussian peak ratio B/v6', db(gb_abs.max() / np.abs(v6['gauss']['z']).max()), 0.0, 0.5, 'dB')

    # burst
    for L in (8, 5, 3):
        (mb, lb), (mv, lv) = b['burst'][L], v6['burst'][L]
        req = L >= 5
        res.check('burst of %d-clock pulses: no late flag on B' % L, lb is None, lb or 'clean', 'clean', required=req)
        res.check('burst of %d-clock pulses: no late flag on v6' % L, lv is None, lv or 'clean', 'clean', required=req)
        if mb is not None and mv is not None:
            cc = corr(np.abs(mb['z']), shift(mv['z'], tau_ns, ts))
            res.between('burst of %d-clock pulses: B matches delayed v6' % L, cc, 0.95, 1.0, required=req)
            res.store('burst%d_b' % L, np.abs(mb['z']))
            res.store('burst%d_v6' % L, np.abs(mv['z']))

    def draw_phase(ax):
        ax.plot(freqs, np.degrees(dphi), 'o', label='phase B - v6')
        ax.plot(freqs, np.polyval([slope, icpt], freqs), '-', label='fit: %.3f ns' % tau_ns)
        ax.plot(freqs, icpt - 360 * freqs * expect_ns * 1e-3, '--', label='expected slope %.3f ns' % expect_ns)
        ax.set_xlabel('MHz')
        ax.set_ylabel('deg')
        ax.legend()
        ax.grid(True)

    def draw_traces(ax):
        n = np.arange(len(b['gauss']['z'])) * ts
        ax.plot(n, np.abs(v6['const'][len(freqs) // 2]['z']), label='v6 const')
        ax.plot(n, np.abs(b['const'][len(freqs) // 2]['z']), label='B const')
        ax.plot(n, np.abs(v6['gauss']['z']), label='v6 gauss')
        ax.plot(n, gb_abs, label='B gauss')
        if b['burst'][5][0] is not None and v6['burst'][5][0] is not None:
            ax.plot(n, np.abs(v6['burst'][5][0]['z']), label='v6 burst 5')
            ax.plot(n, np.abs(b['burst'][5][0]['z']), label='B burst 5')
        ax.set_xlabel('ns in readout window')
        ax.set_ylabel('|IQ|')
        ax.legend(fontsize=7)
    res.plot(draw_phase)
    res.plot(draw_traces)


def time_zero(board, args, res, freqs):
    """Information: B's phase relative to a reset readout, without a generator reset, over reloads."""
    gb = args.b_gen
    fmid = freqs[len(freqs) // 2]
    phases = []
    for i in range(args.reloads + 1):
        if i:
            board.reload()
            board.allow(gens=[gb], ros=[args.ro])
        m, _ = measure_pulse(board, gb, args.ro, fmid, 'timezero', args)
        phases.append(m['phase'])
    phases = np.array(phases)
    step_deg = 360.0 * fmid / board.cfg['gens'][gb]['f_fabric']   # phase of one generator clock
    d = wrap_deg(phases - phases[0])
    in_steps = np.abs(wrap_deg(d - step_deg * np.round(d / step_deg)))
    res.store('timezero_phase_deg', phases)
    res.measure('time zero: phase after each load', phases.tolist(), 'deg')
    res.measure('time zero: one generator clock of phase at %.1f MHz' % fmid, float(wrap_deg(step_deg)), 'deg')
    res.check('time zero: phase constant or in whole generator clocks', bool(np.all(in_steps < 5)),
              d.tolist(), 'multiples of one clock', 'deg', required=False)
    return phases


def main(argv=None):
    return H.main('t04_sgb_vs_v6', __doc__, IMAGES, 'sgb', add_args, body, argv)


if __name__ == '__main__':
    sys.exit(main())
