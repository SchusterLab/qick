#!/usr/bin/env python3
"""T06 output floor at small gain (F7, UPSTREAM-LOG B9): measure the output against the gain register
from 0 to 16384, find the floor (B9: about 0.0023 of full scale, i.e. about 75 gain-register units, for
gain registers 1 to about 40, following the pulse's phase and sign), and repeat with the RF-DAC decoder in
the other mode (max SNR <-> max linearity) to test the hypothesis that the floor is the DAC's mid-scale
transition. Also reads back the DAC block settings (decoder mode, output current, datapath, inverse sinc,
Nyquist zone, mixer).

Method: a const pulse with phase reset, looped back into a readout window inside the pulse, averaged over
--reps shots. The averaged I/Q is projected on the phase seen at large gain; k (readout units per gain
unit) comes from the gains >= 1024; floor = projection/k - gain, in gain-register units, median over gains
1-32. Pass/fail is on the measurement being good enough to see a 75-unit floor (linearity at large gain
within 1 %, noise below 5 units) and on the DAC settings being read back and restored; the floor values in
each decoder mode are the result.

The DC-offset variant of F7 (an always-positive offset on RF-out channels) is not here: the RF data
converter has no DAC DC-offset control and neither generator type has one (see README).

Cabling: one coax cable, DAC output of --gen (default generator 1, DAC tile 0 block 1) to the ADC input
of readout 0, optionally through up to 10 dB attenuation. The largest output is gain 0.5 (-6 dBFS).

--board box --path fridge: the same sweep through RF Out -> cryostat feedline -> RF In (README, "Through
the fridge"), at a frequency the path set-up chose away from resonances. Gains above the drive cap are
dropped, so the sweep tops out at the cap (about -16 dBFS with the defaults) and "large" means the top
three octaves of what is left (the top four on the loopback). Everything is relative to the large-gain slope, so the unknown path gain
cancels; the floor in gain-register units is the result, as on the loopback.
"""
import sys

import numpy as np

import bt_box
import bt_harness as H
from bt_harness import iq

IMAGES = ('r31', 'sgb', 'intclk')
DECODER = {1: 'max SNR', 2: 'max linearity'}


def add_args(p):
    p.add_argument('--gen', type=int, default=None, help='default 1; fridge: the feedline\'s generator')
    p.add_argument('--ro', type=int, default=None, help='default 0; fridge: the feedline\'s readout')
    p.add_argument('--freq', type=float, default=600.0, help='MHz')
    p.add_argument('--gains', default='0,1,2,4,8,16,32,64,128,256,512,1024,2048,4096,8192,16384',
                   help='gain-register values')
    p.add_argument('--reps', type=int, default=2000)
    p.add_argument('--repeats-at-zero', type=int, default=5)
    p.add_argument('--decoder', choices=['both', 'current'], default='both',
                   help='also measure with the decoder in the other mode (default both)')
    bt_box.add_path_args(p)


def program(soccfg, g, ro, f, greg, reps, delay=0.0):
    """A const pulse and a 1 us window inside it; delay (us) shifts the window for a long path."""
    from qick.asm_v2 import AveragerProgramV2
    maxv = soccfg['gens'][g]['maxv']
    gain = greg / maxv
    nqz = bt_box.nqz_for(soccfg, g, f)
    plen, trig = 1.6 + delay, 0.5 + delay

    class P(AveragerProgramV2):
        def _initialize(self, cfg):
            self.declare_gen(ch=g, nqz=nqz)
            self.declare_readout(ch=ro, length=1.0)
            self.add_readoutconfig(ch=ro, name='rc', freq=f, gen_ch=g)
            self.add_pulse(ch=g, name='p', style='const', freq=f, phase=0, gain=gain, length=plen)

        def _body(self, cfg):
            self.send_readoutconfig(ch=ro, name='rc', t=0)
            self.reset_phases()
            self.pulse(ch=g, name='p', t=0.1)
            self.trigger(ros=[ro], t=trig)
    plan = {'kind': 'loopback', 'gen': g, 'ro': ro, 'freq': f, 'gain': gain, 'pulse_t': 0.1, 'trig_t': trig,
            'ro_len': 1.0, 'shape': 'const', 'reset_gen': True, 'segments': [(0.1, plen, gain)], 'greg': greg}
    return P(soccfg, reps=reps, final_delay=1.0, align=True, cfg={'plan': plan})


def dac_settings(board, blockname):
    out = {}
    blk = board.dac_block(blockname)
    for name in ('DecoderMode', 'OutputCurr', 'DataPathMode', 'InvSincFIR', 'NyquistZone', 'MixerSettings',
                 'InterpolationFactor'):
        try:
            v = getattr(blk, name)
            out[name] = v if isinstance(v, (int, float, str)) else dict(v) if hasattr(v, 'keys') else str(v)
        except Exception as e:
            out[name] = 'unreadable: %s' % (type(e).__name__,)
    for name, fn in (('dac_curr_uA', lambda: board.rf.get_dac_curr(blockname)),
                     ('nyquist', lambda: board.rf.get_nyquist(blockname)),
                     ('mixer_freq', lambda: board.rf.get_mixer_freq(blockname))):
        try:
            out[name] = fn()
        except Exception as e:
            out[name] = 'unreadable: %s' % (type(e).__name__,)
    return out


def sweep(board, args, gains, label, res):
    vals = []
    for r in gains:
        d = board.acquire(program(board.soc, args.gen, args.ro, args.freq, r, args.reps, args.delay))
        vals.append(iq(np.asarray(d[0]).reshape(-1, 2)[0]))
    zero = []
    for i in range(args.repeats_at_zero):
        d = board.acquire(program(board.soc, args.gen, args.ro, args.freq, 0, args.reps, args.delay))
        zero.append(iq(np.asarray(d[0]).reshape(-1, 2)[0]))
    vals = np.array(vals)
    zero = np.array(zero)
    big = gains >= gains.max() / args.big_div
    ref = vals[big].sum()
    phi = np.angle(ref)
    proj = (vals * np.exp(-1j * phi)).real
    k = np.dot(proj[big], gains[big]) / np.dot(gains[big], gains[big])
    lin_err = np.max(np.abs(proj[big] / k - gains[big]) / gains[big])
    noise = float(np.std((zero * np.exp(-1j * phi)).real) / abs(k))
    small = (gains >= 1) & (gains <= 32)
    floor = float(np.median(proj[small] / k - gains[small]))
    res.store('%s_proj' % label, proj)
    res.store('%s_quad' % label, (vals * np.exp(-1j * phi)).imag)
    res.measure('%s: readout units per gain unit' % label, float(k))
    res.measure('%s: floor (gain-register units, gains 1-32)' % label, floor)
    res.measure('%s: floor (fraction of full scale)' % label, floor / board.cfg['gens'][args.gen]['maxv'])
    res.between('%s: linearity at gains >= %d' % (label, gains.max() // args.big_div), float(lin_err), 0.0, 0.01)
    res.between('%s: noise at gain 0 (gain-register units)' % label, noise, 0.0, 5.0)
    return {'proj': proj, 'k': k, 'floor': floor}


def body(board, args, res):
    if args.path == 'fridge':
        bt_box.fridge_channels(board, args)
    args.gen = 1 if args.gen is None else args.gen
    args.ro = 0 if args.ro is None else args.ro
    g, ro = args.gen, args.ro
    board.allow(gens=[g], ros=[ro])
    blockname = board.cfg['gens'][g]['dac']
    gains = np.array([int(x) for x in args.gains.split(',')])
    args.delay = 0.0
    args.big_div = 16
    if args.path == 'fridge':
        args.big_div = 8
        board.prompt('The fridge input on the RF Out of generator %d (DAC %s); the fridge output into the RF In of '
                     'readout %d (ADC %s).' % (g, blockname, ro, board.cfg['readouts'][ro]['adc']))
        path = bt_box.maybe_fridge(board, args, res, gens=[g], ro=ro, ref_gen=g)
        args.freq = path.freq
        args.delay = path.delay_us
        top = int(board.gain_cap * board.cfg['gens'][g]['maxv'])
        kept = gains[gains <= top]
        res.note('gains above the cap (%d register units) dropped: %s' % (top, gains[gains > top].tolist()))
        gains = kept
        if np.sum(gains >= gains.max() / args.big_div) < 3 or np.sum((gains >= 1) & (gains <= 32)) < 2:
            raise H.Abort('too few gains under the cap for the fit: give --gains with more values below %d' % top)
    else:
        board.prompt('Cable from generator %d output (DAC %s) to readout %d input (ADC %s).'
                     % (g, blockname, ro, board.cfg['readouts'][ro]['adc']))
    s0 = dac_settings(board, blockname)
    res.measure('DAC %s settings' % blockname, s0)
    mode0 = s0.get('DecoderMode')
    res.check('decoder mode read back', isinstance(mode0, int), mode0, '1 (max SNR) or 2 (max linearity)')
    first = sweep(board, args, gains, 'decoder %s' % DECODER.get(mode0, mode0), res)
    results = {mode0: first}
    if args.decoder == 'both' and mode0 in DECODER:
        other = 3 - mode0
        blk = board.dac_block(blockname)
        try:
            blk.DecoderMode = other
            got = blk.DecoderMode
            res.check('decoder mode set to %s' % DECODER[other], got == other, got, other)
            if got == other:
                results[other] = sweep(board, args, gains, 'decoder %s' % DECODER[other], res)
        finally:
            blk.DecoderMode = mode0
            back = board.dac_block(blockname).DecoderMode
            res.check('decoder mode restored', back == mode0, back, mode0)
    if len(results) == 2:
        f_snr, f_lin = results[1]['floor'], results[2]['floor']
        res.measure('floor ratio linearity/SNR', f_lin / f_snr if f_snr else float('nan'))
        res.check('hypothesis: max-linearity decoder removes most of the floor', abs(f_lin) < abs(f_snr) / 3,
                  [f_snr, f_lin], 'linearity floor < SNR floor / 3', 'gain units', required=False)
    res.store('gains', gains)

    def draw(ax):
        for m, r in results.items():
            x = np.maximum(gains, 0.5)
            ax.loglog(x, np.maximum(np.abs(r['proj'] / r['k']), 1e-2), 'o-', label='decoder %s' % DECODER.get(m, m))
        ax.loglog(x, x, 'k--', label='ideal')
        ax.set_xlabel('gain register')
        ax.set_ylabel('output, gain-register units')
        ax.legend()
        ax.grid(True, which='both')
    res.plot(draw)


def main(argv=None):
    return H.main('t06_output_floor', __doc__, IMAGES, 'r31', add_args, body, argv)


if __name__ == '__main__':
    sys.exit(main())
