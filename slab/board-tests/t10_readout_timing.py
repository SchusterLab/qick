#!/usr/bin/env python3
"""T10 readout timing (A10, notes/readout-limits.md): streamer throughput, time per decimated round,
feedback latency, and how the readout window start depends on the trigger's phase in the clock pattern.

  streamer    acquire() of 0.1 us windows on readout 0 at shot periods of 2, 1, 0.5, 0.3 us: which rates
              finish without "Overflowed the averages buffer", and the streamer's loop time from its
              transfer statistics (estimate: about 0.5 ms; stall of 2-3 ms at 3.3 M readouts/s fills the
              buffer). Pass: 2 and 1 us run clean.
  rounds      acquire_decimated() of one 1 us window, 20 rounds: time per round (estimate 1-3 ms on the
              board). Pass: below 10 ms.
  feedback    (loopback) window 1 during a pulse, window 2 without; read_input() at a time d after window
              2 ends, swept in tProc cycles: the smallest d that returns window 2's value is the feedback
              latency (estimate 70-90 ns at stock clocks). Pass: a transition is found below 300 ns and
              repeats within 2 tProc cycles; the number is the result.
  phase       (loopback) the readout trigger stepped by one tProc cycle over one time-sync period (28 cycles
              on r31/sgb, 3 on intclk) against a fixed pulse, 20 shots each: the pulse edge in the window
              must not move from shot to shot (simulation: window start 3 readout cycles after the next
              readout clock edge; some builds jitter by one readout cycle at 1 of 7 phases). Pass: no phase
              moves by more than one readout sample, and at most ceil(period/7) phases move at all.

Cabling: none for streamer and rounds (--no-loopback runs only those). For feedback and phase: one coax
cable from generator --gen's output (default generator 1, DAC tile 0 block 1) to readout 0's input,
optionally through up to 10 dB attenuation.

--board box --path fridge: feedback and phase through RF Out -> cryostat feedline -> RF In (README,
"Through the fridge"), at the frequency, gain and delay the path set-up found; every window moves by the
path delay. The phase part looks at single shots: if the per-sample SNR through the fridge is below
10 dB its checks are reported for information only (the averaged edge is still recorded).
"""
import math
import sys
import time

import numpy as np

import bt_box
import bt_harness as H
from bt_harness import iq, rising_edge

IMAGES = ('r31', 'sgb', 'intclk')


def add_args(p):
    p.add_argument('--ro', type=int, default=None, help='default 0; fridge: the feedline\'s readout')
    p.add_argument('--gen', type=int, default=None, help='default 1; fridge: the feedline\'s generator')
    p.add_argument('--freq', type=float, default=600.0)
    p.add_argument('--gain', type=float, default=0.5)
    p.add_argument('--no-loopback', dest='loopback', action='store_false', help='only the no-cable parts')
    p.add_argument('--periods', default='2.0,1.0,0.5,0.3', help='streamer shot periods, us')
    p.add_argument('--stream-seconds', type=float, default=0.3, help='length of each streamer run')
    p.add_argument('--fb-max-ns', type=float, default=300.0)
    p.add_argument('--fb-step', type=int, default=2, help='feedback sweep step, tProc cycles')
    p.add_argument('--fb-repeats', type=int, default=3)
    bt_box.add_path_args(p)


# ---------------------------------------------------------------------------------------- streamer

def stream_program(soccfg, ro, period, reps):
    from qick.asm_v2 import AveragerProgramV2

    class P(AveragerProgramV2):
        def _initialize(self, cfg):
            self.declare_readout(ch=ro, length=0.1)
            self.add_readoutconfig(ch=ro, name='rc', freq=100.0)
            self.send_readoutconfig(ch=ro, name='rc', t=0)

        def _body(self, cfg):
            self.trigger(ros=[ro], t=0)
            self.delay(period)
    plan = {'kind': 'stream', 'ro': ro, 'period': period}
    return P(soccfg, reps=reps, final_delay=None, cfg={'plan': plan})


def streamer(board, args, res):
    rows = []
    for period in [float(x) for x in args.periods.split(',')]:
        reps = int(args.stream_seconds * 1e6 / period)
        prog = stream_program(board.soc, args.ro, period, reps)
        t0 = time.perf_counter()
        err = None
        try:
            board.acquire(prog)
        except RuntimeError as e:
            err = str(e).splitlines()[0]
            cause = e.__cause__
            if cause is not None:
                err += ' (%s)' % str(cause).splitlines()[0]
        wall = time.perf_counter() - t0
        st = [s for s in getattr(prog, 'stats', []) if s]
        el = np.array([s[0] for s in st])
        loop = float(np.median(np.diff(el))) if len(el) > 2 else float('nan')
        per = float(np.median([s[3] for s in st])) if st else float('nan')
        rows.append({'period_us': period, 'reps': reps, 'error': err, 'wall_s': wall,
                     'transfers': len(st), 'median_transfer_interval_ms': loop * 1e3, 'median_shots_per_transfer': per})
        res.measure('streamer at %g us' % period, rows[-1])
    res.measure('streamer table', rows)
    for r in rows:
        res.check('streamer at %g us period runs clean' % r['period_us'], r['error'] is None,
                  r['error'] or 'ok', 'ok', required=r['period_us'] >= 1.0)
    ok = [r['period_us'] for r in rows if r['error'] is None]
    res.measure('fastest clean period', min(ok) if ok else None, 'us')
    return rows


# ---------------------------------------------------------------------------------------- rounds

def rounds(board, args, res):
    from qick.asm_v2 import AveragerProgramV2
    ro = args.ro

    class P(AveragerProgramV2):
        def _initialize(self, cfg):
            self.declare_readout(ch=ro, length=1.0)
            self.add_readoutconfig(ch=ro, name='rc', freq=100.0)
            self.send_readoutconfig(ch=ro, name='rc', t=0)

        def _body(self, cfg):
            self.trigger(ros=[ro], t=0)
    prog = P(board.soc, reps=1, final_delay=1.0, cfg={'plan': {'kind': 'noise', 'ro': ro, 'freq': 100.0, 'ro_len': 1.0}})
    board.acquire_decimated(prog, rounds=2)          # warm up
    n = 20
    t0 = time.perf_counter()
    board.acquire_decimated(prog, rounds=n)
    per = (time.perf_counter() - t0) / n
    res.between('time per decimated round', per * 1e3, 0.0, 10.0, 'ms')


# ---------------------------------------------------------------------------------------- feedback

W = 0.5                    # us, readout windows


def feedback_program(soccfg, g, ro, f, gain, d_us, addr, delay=0.0):
    from qick.asm_v2 import AveragerProgramV2
    t1 = 0.3 + delay
    t2 = t1 + W + 1.0
    nqz = bt_box.nqz_for(soccfg, g, f)

    class P(AveragerProgramV2):
        def _initialize(self, cfg):
            self.declare_gen(ch=g, nqz=nqz)
            self.declare_readout(ch=ro, length=W)
            self.add_readoutconfig(ch=ro, name='rc', freq=f, gen_ch=g)
            self.add_pulse(ch=g, name='p', style='const', freq=f, phase=0, gain=gain, length=W + 0.6)

        def _body(self, cfg):
            self.send_readoutconfig(ch=ro, name='rc', t=0)
            self.reset_phases()
            self.pulse(ch=g, name='p', t=0.1)
            self.trigger(ros=[ro], t=t1)
            self.trigger(ros=[ro], t=t2)
            self.wait(t2 + W + d_us)
            self.read_input(ro)
            self.write_dmem(addr=addr, src='s_port_l')
            self.write_dmem(addr=addr + 1, src='s_port_h')
    plan = {'kind': 'feedback', 'gen': g, 'ro': ro, 'freq': f, 'gain': gain, 'd_us': d_us, 'addr': addr}
    return P(soccfg, reps=1, final_delay=1.0, align=True, cfg={'plan': plan})


def feedback(board, args, res):
    cfg = board.cfg
    f_time = cfg['tprocs'][0]['f_time']
    addr = 1000           # a literal data-memory address must fit the instruction's 11-bit field
    ticks = np.arange(0, int(args.fb_max_ns * 1e-3 * f_time) + 1, args.fb_step)
    mags = np.zeros((args.fb_repeats, len(ticks)))
    for r in range(args.fb_repeats):
        for i, k in enumerate(ticks):
            prog = feedback_program(board.soc, args.gen, args.ro, args.freq, args.gain, k / f_time, addr, args.delay)
            board.run(prog, wait_s=0.005)
            v = board.read_dmem(addr, 2).astype(np.int64)
            v = np.where(v >= 2 ** 31, v - 2 ** 32, v)       # 32-bit signed
            mags[r, i] = math.hypot(v[0], v[1])
    big, small = np.median(mags[:, 0]), np.median(mags[:, -1])
    res.measure('feedback: value read at d=0 (window 1, stale)', float(big))
    res.measure('feedback: value read at d=max (window 2, new)', float(small))
    valid = big > 10 * max(small, 1.0)
    res.check('feedback: pulse window and empty window distinguishable', valid, [float(big), float(small)],
              'stale >> new')
    thr = math.sqrt(max(big, 1) * max(small, 1))
    lat = []
    for r in range(args.fb_repeats):
        new = np.nonzero(mags[r] < thr)[0]
        lat.append(ticks[new[0]] / f_time * 1e3 if len(new) else float('nan'))
    lat = np.array(lat)
    res.store('feedback_ticks', ticks)
    res.store('feedback_mag', mags)
    res.measure('feedback latency per repeat', lat.tolist(), 'ns')
    found = bool(np.all(np.isfinite(lat)))
    res.check('feedback: transition found below %g ns' % args.fb_max_ns, found, lat.tolist(), 'finite', 'ns')
    if found:
        res.measure('feedback latency after the window end', float(np.median(lat)), 'ns')
        res.between('feedback: repeats agree', float(lat.max() - lat.min()), 0.0, 2 * 1e3 / f_time + 1e-9, 'ns')
        res.check('feedback latency in the estimated 70-90 ns', 70 <= np.median(lat) <= 90, float(np.median(lat)),
                  [70, 90], 'ns', required=False)

    def draw(ax):
        for r in range(args.fb_repeats):
            ax.semilogy(ticks / f_time * 1e3, np.maximum(mags[r], 1), 'o-', ms=3)
        ax.axhline(thr, color='k', ls='--')
        ax.set_xlabel('read_input time after window 2 ends (ns)')
        ax.set_ylabel('|I,Q| read')
    res.plot(draw)


# ---------------------------------------------------------------------------------------- phase

def phase_program(soccfg, g, ro, f, gain, k, shots, delay=0.0):
    from qick.asm_v2 import AveragerProgramV2
    f_time = soccfg['tprocs'][0]['f_time']
    t_p = 0.5
    t_trig = t_p - 0.05 + k / f_time + delay
    nqz = bt_box.nqz_for(soccfg, g, f)

    class P(AveragerProgramV2):
        def _initialize(self, cfg):
            self.declare_gen(ch=g, nqz=nqz)
            self.declare_readout(ch=ro, length=0.4)
            self.add_readoutconfig(ch=ro, name='rc', freq=f, gen_ch=g)
            self.add_pulse(ch=g, name='p', style='const', freq=f, phase=0, gain=gain, length=0.2)
            self.send_readoutconfig(ch=ro, name='rc', t=0)

        def _body(self, cfg):
            self.pulse(ch=g, name='p', t=t_p)
            self.trigger(ros=[ro], t=t_trig)
    plan = {'kind': 'loopback', 'gen': g, 'ro': ro, 'freq': f, 'gain': gain, 'pulse_t': t_p, 'trig_t': t_trig,
            'ro_len': 0.4, 'shape': 'const', 'reset_gen': False, 'segments': [(t_p, 0.2, gain)], 'phase_k': k}
    return P(soccfg, reps=shots, final_delay=1.0, align=True, cfg={'plan': plan})


def trigger_phase(board, args, res):
    cfg = board.cfg
    period = max(int(cfg['tprocs'][0].get('time_sync_period', 1)), 1)
    ts = 1e3 / cfg['readouts'][args.ro]['f_output']
    tick = 1e3 / cfg['tprocs'][0]['f_time']
    edges = []
    for k in range(period):
        d = board.acquire_decimated(phase_program(board.soc, args.gen, args.ro, args.freq, args.gain, k, 20,
                                                  args.delay))[0]
        z = iq(np.asarray(d, dtype=float).reshape(20, -1, 2))
        edges.append([rising_edge(zz, ts) for zz in z])
    edges = np.array(edges)                       # (period, shots), ns in window
    spread = np.nanmax(edges, axis=1) - np.nanmin(edges, axis=1)
    moving = int(np.sum(spread > 0.5 * ts))
    res.store('phase_edges_ns', edges)
    res.measure('readout sample', ts, 'ns')
    res.measure('edge spread per phase (ns)', spread.tolist())
    res.measure('phases with shot-to-shot movement', moving)
    res.between('largest shot-to-shot edge movement', float(np.nanmax(spread)), 0.0, 1.5 * ts, 'ns',
                required=args.single_shot_ok)
    res.between('phases that move', moving, 0, math.ceil(period / 7), required=args.single_shot_ok)
    # the edge plus the trigger offset should stay within one readout cycle (quantised window start)
    absolute = np.nanmean(edges, axis=1) + np.arange(period) * tick
    res.measure('edge + trigger offset, max - min (quantisation, about one readout cycle)',
                float(absolute.max() - absolute.min()), 'ns')

    def draw(ax):
        for s in range(edges.shape[1]):
            ax.plot(np.arange(period), edges[:, s], '.', color='C0', alpha=0.4)
        ax.set_xlabel('trigger offset (tProc cycles)')
        ax.set_ylabel('pulse edge in window (ns)')
    res.plot(draw)


def body(board, args, res):
    if args.path == 'fridge':
        bt_box.fridge_channels(board, args)
    args.gen = 1 if args.gen is None else args.gen
    args.ro = 0 if args.ro is None else args.ro
    gens = [args.gen] if args.loopback else []
    board.allow(gens=gens, ros=[args.ro])
    args.delay = 0.0
    args.single_shot_ok = True
    streamer(board, args, res)
    rounds(board, args, res)
    if not args.loopback:
        res.note('feedback and phase parts skipped (--no-loopback)')
        return
    if args.path == 'fridge':
        board.prompt('The fridge input on the RF Out of generator %d (DAC %s); the fridge output into the RF In of '
                     'readout %d (ADC %s).' % (args.gen, board.cfg['gens'][args.gen]['dac'], args.ro,
                                               board.cfg['readouts'][args.ro]['adc']))
        path = bt_box.maybe_fridge(board, args, res, gens=[args.gen], ro=args.ro, ref_gen=args.gen)
        args.freq, args.gain, args.delay = path.freq, path.gain, path.delay_us
        n = int(0.5 * board.cfg['readouts'][args.ro]['f_output'])
        per_sample = path.snr - 10 * math.log10(n)
        res.measure('fridge: per-sample SNR (estimate from the per-shot SNR)', per_sample, 'dB')
        args.single_shot_ok = per_sample >= 20.0
        if not args.single_shot_ok:
            res.note('per-sample SNR %.1f dB < 20 dB: the single-shot phase checks are information only (lower the '
                     'RF-ADC attenuator with --dsa-min for them)' % per_sample)
    else:
        board.prompt('Cable from generator %d output (DAC %s) to readout %d input (ADC %s).'
                     % (args.gen, board.cfg['gens'][args.gen]['dac'], args.ro, board.cfg['readouts'][args.ro]['adc']))
    feedback(board, args, res)
    trigger_phase(board, args, res)


def main(argv=None):
    return H.main('t10_readout_timing', __doc__, IMAGES, 'r31', add_args, body, argv)


if __name__ == '__main__':
    sys.exit(main())
