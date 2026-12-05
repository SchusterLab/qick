#!/usr/bin/env python3
"""T08 integer clock plan (C1): image intclk locks and runs at every plan N = 35 to 39, and how long a
plan change takes; ADC-side spurs at N = 39 against the plan's predicted positions.

The image is built for N = 39 (B = 7.68 N MHz = 299.52 MHz): DAC tile 0 at 245.76 N, DAC tiles 1-3 at
122.88 N (x4 interpolation), ADC tiles at 61.44 N Msps; the tProc runs from ADC tile 2's fabric clock
through an MMCM (time clock 1.5 B, core 0.5 B) that mmcm_relock.v resets if it stays unlocked 655 us.
For each N in --plans (default 38, 37, 36, 35, then back to 39) the script changes every tile's rate
(QickSoc.rf.configure_sample_rates), then measures
  lock time     until every tile PLL is locked and every tile is running (state 15)
  restart time  until the tProc has run an empty 1000-shot loop to its end (expected within about 1 ms
                plus tile restart; no number has been measured)
  rates         read back from the converter: equal to the request within 1 kHz.
Pass: every plan locks, runs and reads back, and the image ends at N = 39 with the tProc running.

Spurs (--spurs, default on): readout 0 decimated captures, input terminated or open, at readout
frequencies spread over 0-1.2 GHz. Every peak 25 dB above the local noise is listed with its RF
frequency and whether it falls within 1 MHz of a predicted line: multiples of B/2 (149.76 MHz),
fs_ADC/4 interleaving lines (599.04 MHz) and the Nyquist edge (1198.08 MHz). Information only.
Readout frequencies after a plan change would be wrong (the library keeps the N = 39 configuration),
so spurs are measured at N = 39 only.

Cabling: none (a 50 ohm terminator on readout 0's ADC input is better for the spur list). Nothing is
driven. Image intclk only.
"""
import sys
import time

import numpy as np

import bt_harness as H
from bt_harness import iq

IMAGES = ('intclk',)


def add_args(p):
    p.add_argument('--plans', default='38,37,36,35,39', help='N values in order; the last must be 39')
    p.add_argument('--ro', type=int, default=0)
    p.add_argument('--no-spurs', dest='spurs', action='store_false')
    p.add_argument('--spur-freqs', default='120,360,600,840,1080', help='readout centre frequencies, MHz')


def rates_for(board, n):
    tiles = board.cfg['rf']['tiles']
    dac = {int(t): (245.76 if int(t) == 0 else 122.88) * n for t in tiles['dac']}
    adc = {int(t): 61.44 * n for t in tiles['adc']}
    return dac, adc


def noise_program(soccfg, ro, f, length_us=20.0):
    from qick.asm_v2 import AveragerProgramV2

    class P(AveragerProgramV2):
        def _initialize(self, cfg):
            self.declare_readout(ch=ro, length=length_us)
            self.add_readoutconfig(ch=ro, name='rc', freq=f)

        def _body(self, cfg):
            self.send_readoutconfig(ch=ro, name='rc', t=0)
            self.trigger(ros=[ro], t=0.5)
    return P(soccfg, reps=1, final_delay=1.0, cfg={'plan': {'kind': 'noise', 'ro': ro, 'freq': f, 'ro_len': length_us}})


def spurs(board, args, res):
    ro = args.ro
    cfg = board.cfg
    fs_out = cfg['readouts'][ro]['f_output']
    fs_adc = cfg['readouts'][ro]['fs']
    b = 7.68 * 39
    predicted = sorted(set([round(k * b / 2, 3) for k in range(1, 9)] +
                           [round(k * fs_adc / 4, 3) for k in range(1, 3)] + [round(fs_adc / 2, 3)]))
    found = []
    for fc in [float(x) for x in args.spur_freqs.split(',')]:
        d = board.acquire_decimated(noise_program(board.soc, ro, fc))
        x = iq(np.asarray(d[0]).reshape(-1, 2))
        x = x - x.mean()
        n = len(x)
        spec = 10 * np.log10(np.abs(np.fft.fftshift(np.fft.fft(x * np.hanning(n)))) ** 2 + 1e-12)
        fr = np.fft.fftshift(np.fft.fftfreq(n, 1 / fs_out))
        keep = np.abs(fr) <= 0.4 * fs_out
        floor = np.median(spec[keep])
        for i in np.nonzero(keep & (spec > floor + 25))[0]:
            if spec[i] < spec[max(i - 1, 0)] or spec[i] < spec[min(i + 1, n - 1)]:
                continue                       # local maxima only
            cands = [fc + fr[i], fc - fr[i]]   # the decimated spectrum may be flipped
            near = [min(abs(c - p) for p in predicted) for c in cands]
            j = int(np.argmin(near))
            found.append({'centre_MHz': fc, 'offset_MHz': float(fr[i]), 'rf_MHz': float(cands[j]),
                          'above_floor_dB': float(spec[i] - floor), 'explained': bool(near[j] <= 1.0)})
    res.measure('predicted spur lines', predicted, 'MHz')
    res.measure('spurs found', found)
    unexplained = [s for s in found if not s['explained']]
    res.check('spurs: every peak at a predicted line', not unexplained, len(unexplained), 0, 'unexplained peaks',
              required=False)


def body(board, args, res):
    board.allow(ros=[args.ro] if args.spurs else [])
    plans = [int(x) for x in args.plans.split(',')]
    if plans[-1] != 39:
        raise H.Abort('--plans must end at 39 so the image is left as built')
    ok, dt, locked, states = H.wait_tiles(board, timeout=0.5)
    res.check('N=39 after load: tiles locked and running', ok, states)
    alive, count, secs = H.tproc_alive(board)
    res.check('N=39 after load: tProc runs', alive, count, 1000)
    if args.spurs:
        spurs(board, args, res)
    table = []
    for n in plans:
        dac, adc = rates_for(board, n)
        t0 = time.perf_counter()
        err = None
        try:
            board.rf.configure_sample_rates(dac_sample_rates=dac, adc_sample_rates=adc)
        except Exception as e:
            err = '%s: %s' % (type(e).__name__, e)
        t_call = time.perf_counter() - t0
        ok, t_lock, locked, states = H.wait_tiles(board, timeout=2.0)
        alive, count, t_alive = H.tproc_alive(board, timeout=2.0)
        tiles = board.cfg['rf']['tiles']
        got = {'dac': {int(t): tiles['dac'][t]['fs'] for t in tiles['dac']},
               'adc': {int(t): tiles['adc'][t]['fs'] for t in tiles['adc']}}
        rates_ok = all(abs(got['dac'][t] - dac[t]) < 1e-3 for t in dac) and \
            all(abs(got['adc'][t] - adc[t]) < 1e-3 for t in adc)
        row = {'N': n, 'error': err, 'call_s': t_call, 'lock_s': t_lock, 'locked': ok, 'tproc_alive': alive,
               'tproc_count': count, 'tproc_s': t_alive, 'rates_ok': rates_ok, 'rates': got}
        table.append(row)
        res.check('N=%d: rate change accepted' % n, err is None, err or 'ok', 'ok')
        res.check('N=%d: tiles locked and running' % n, ok, states)
        res.check('N=%d: rates read back' % n, rates_ok, got, {'dac': dac, 'adc': adc})
        res.check('N=%d: tProc runs after the change' % n, alive, count, 1000)
        res.measure('N=%d: configure call' % n, t_call, 's')
        res.measure('N=%d: tiles locked after the call' % n, t_lock, 's')
        res.measure('N=%d: empty loop done after lock' % n, t_alive, 's')
    res.measure('plan table', table)
    res.store('plan_N', [r['N'] for r in table])
    res.store('plan_call_s', [r['call_s'] for r in table])
    res.store('plan_lock_s', [r['lock_s'] for r in table])

    def draw(ax):
        ax.plot([r['N'] for r in table], [r['call_s'] * 1e3 for r in table], 'o', label='configure call')
        ax.plot([r['N'] for r in table], [r['lock_s'] * 1e3 for r in table], 's', label='lock after call')
        ax.plot([r['N'] for r in table], [r['tproc_s'] * 1e3 for r in table], '^', label='1000-shot loop after lock')
        ax.set_xlabel('plan N')
        ax.set_ylabel('ms')
        ax.legend()
    res.plot(draw)


def main(argv=None):
    return H.main('t08_clock_plan', __doc__, IMAGES, 'intclk', add_args, body, argv)


if __name__ == '__main__':
    sys.exit(main())
