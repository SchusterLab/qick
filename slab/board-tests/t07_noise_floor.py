#!/usr/bin/env python3
"""T07 noise floor and unit conversion (H5, UPSTREAM-LOG B13): calibrate readout counts in dBm with a
spectrum analyser and a known pad, then check the readout's noise floor in dBm/Hz with the ADC input
terminated against the converter's data-sheet noise.

Guided steps (the script waits at each; numbers can also be given on the command line):
  1  analyser  DAC output of --gen to the spectrum analyser; the script plays a CW tone at --freq, gain
               --gain; you type the tone power the analyser shows (--analyser-dbm).
  2  pad       the same DAC output through a pad of --pad-db (default 20 dB) into the ADC input of
               readout 0; the script measures the tone in readout counts. Counts -> dBm at the ADC input.
  3  noise     a 50 ohm terminator on the ADC input instead; the script records decimated noise and
               computes its density.
Results: readout counts at the ADC input for 0 dBm, the noise density in dBm/Hz, and the implied ADC
full scale. Pass rules are wide because the reference numbers are data-sheet estimates, not lab
measurements (README): noise density -155 to -140 dBm/Hz, flat within 3 dB across the central 80 % of
the decimated band; implied full-scale input -3 to +5 dBm is reported but does not decide (it assumes a full-scale sine
reads 2**15 readout units).
Which "unit conversion" H5 meant is a question for the lab head (README); this is counts to dBm.

Cabling: as in the steps. Never connect the DAC to the ADC without the pad in this test (the tone is
near full scale). Nothing else connected.
"""
import sys

import numpy as np

import bt_harness as H
from bt_harness import iq

IMAGES = ('r31', 'sgb', 'intclk')


def add_args(p):
    p.add_argument('--gen', type=int, default=1)
    p.add_argument('--ro', type=int, default=0)
    p.add_argument('--freq', type=float, default=600.0, help='MHz')
    p.add_argument('--gain', type=float, default=0.5)
    p.add_argument('--pad-db', type=float, default=20.0)
    p.add_argument('--analyser-dbm', type=float, default=None, help='tone power read on the analyser (step 1)')
    p.add_argument('--cw-seconds', type=float, default=30.0, help='how long the tone plays in step 1')
    p.add_argument('--noise-us', type=float, default=40.0, help='noise record length (us)')


def tone_program(soccfg, g, ro, f, gain, reps, with_readout=True, length=1.6):
    from qick.asm_v2 import AveragerProgramV2

    class P(AveragerProgramV2):
        def _initialize(self, cfg):
            self.declare_gen(ch=g, nqz=1)
            if with_readout:
                self.declare_readout(ch=ro, length=1.0)
                self.add_readoutconfig(ch=ro, name='rc', freq=f, gen_ch=g)
            self.add_pulse(ch=g, name='p', style='const', freq=f, phase=0, gain=gain, length=length)

        def _body(self, cfg):
            if with_readout:
                self.send_readoutconfig(ch=ro, name='rc', t=0)
                self.reset_phases()
            if with_readout:
                self.pulse(ch=g, name='p', t=0.1)
                self.trigger(ros=[ro], t=0.5)
            else:
                # back-to-back pulses: a continuous tone
                self.pulse(ch=g, name='p', t=0)
                self.delay(length)
    plan = {'kind': 'loopback', 'gen': g, 'ro': ro, 'freq': f, 'gain': gain, 'pulse_t': 0.1, 'trig_t': 0.5,
            'ro_len': 1.0, 'shape': 'const', 'reset_gen': True, 'segments': [(0.1, length, gain)],
            'pad_db': None}
    return P(soccfg, reps=reps, final_delay=None if not with_readout else 1.0, align=with_readout, cfg={'plan': plan})


def noise_program(soccfg, ro, f, length_us):
    from qick.asm_v2 import AveragerProgramV2

    class P(AveragerProgramV2):
        def _initialize(self, cfg):
            self.declare_readout(ch=ro, length=length_us)
            self.add_readoutconfig(ch=ro, name='rc', freq=f)

        def _body(self, cfg):
            self.send_readoutconfig(ch=ro, name='rc', t=0)
            self.trigger(ros=[ro], t=0.5)
    plan = {'kind': 'noise', 'ro': ro, 'freq': f, 'ro_len': length_us}
    return P(soccfg, reps=1, final_delay=1.0, cfg={'plan': plan})


def body(board, args, res):
    g, ro = args.gen, args.ro
    board.allow(gens=[g], ros=[ro])
    cfg = board.cfg
    fs_out = cfg['readouts'][ro]['f_output'] * 1e6      # decimated sample rate, Hz

    # step 1: analyser
    board.prompt('Step 1: DAC output of generator %d (DAC %s) to the spectrum analyser input. Nothing else.'
                 % (g, cfg['gens'][g]['dac']))
    p_dbm = args.analyser_dbm
    if p_dbm is None:
        # a tone that plays for cw_seconds: one long pulse repeated with no gap
        seg = 50.0
        reps = int(args.cw_seconds * 1e6 / seg)
        board.run(tone_program(board.soc, g, ro, args.freq, args.gain, reps, with_readout=False, length=seg),
                  wait_s=0.2)
        p_dbm = board.ask_number('Tone power at %.1f MHz on the analyser, dBm (marker, RBW <= 100 kHz)' % args.freq)
        board.stop()
    if p_dbm is None:
        raise H.Skip('no analyser reading given')
    res.measure('tone power at the DAC output (analyser)', p_dbm, 'dBm')

    # step 2: through the pad into the ADC
    board.prompt('Step 2: the same DAC output through the %.1f dB pad into readout %d input (ADC %s).'
                 % (args.pad_db, ro, cfg['readouts'][ro]['adc']))
    d = board.acquire(tone_program(board.soc, g, ro, args.freq, args.gain, 200))
    z = iq(np.asarray(d[0]).reshape(-1, 2)[0])
    p_adc = p_dbm - args.pad_db
    counts_per_rt_mw = abs(z) / 10 ** (p_adc / 20)
    res.measure('tone in readout units (window average)', abs(z))
    res.measure('tone power at the ADC input', p_adc, 'dBm')
    res.measure('readout units for 0 dBm at the ADC input', counts_per_rt_mw)

    # step 3: terminated input
    board.prompt('Step 3: replace the cable at readout %d input by a 50 ohm terminator.' % ro)
    dd = board.acquire_decimated(noise_program(board.soc, ro, args.freq, args.noise_us))
    x = iq(np.asarray(dd[0]).reshape(-1, 2))
    x = x - x.mean()
    n = len(x)
    win = np.hanning(n)
    spec = np.abs(np.fft.fftshift(np.fft.fft(x * win))) ** 2 / (fs_out * np.sum(win ** 2))   # units^2/Hz
    freqs = np.fft.fftshift(np.fft.fftfreq(n, 1 / fs_out))
    central = np.abs(freqs) <= 0.4 * fs_out
    # decimated samples are window-sample values; the tone calibration is a window average of the same
    # samples, so the same scale applies: dBm/Hz = 10 log10(S / counts_per_rt_mw^2)
    psd_dbm_hz = 10 * np.log10(spec / counts_per_rt_mw ** 2)
    level = float(np.median(psd_dbm_hz[central]))
    # flatness on 32 sub-bands (median per band, so spurs do not count)
    bands = np.array_split(psd_dbm_hz[central], 32)
    flat = float(np.max([np.median(b) for b in bands]) - np.min([np.median(b) for b in bands]))
    res.store('noise_psd_dbm_hz', psd_dbm_hz)
    res.store('noise_freq_hz', freqs)
    res.between('noise density at the ADC input', level, -155.0, -140.0, 'dBm/Hz')
    res.between('noise flatness across the central 80 % (sub-band medians)', flat, 0.0, 3.0, 'dB')
    # implied full scale: the readout's full-scale amplitude is maxv-like 2**15 for a full-scale sine
    fs_units = 2 ** 15
    fs_dbm = 20 * np.log10(fs_units / counts_per_rt_mw)
    res.between('implied ADC full-scale input', float(fs_dbm), -3.0, 5.0, 'dBm', required=False)
    res.note('The full-scale estimate assumes a full-scale ADC sine reads 2**15 readout units in a window '
             'average; that scale is part of what this test checks.')
    res.measure('noise density, dBFS/Hz (relative to the implied full scale)', level - float(fs_dbm), 'dBFS/Hz')

    def draw(ax):
        ax.plot((freqs + args.freq * 1e6) / 1e6, psd_dbm_hz, lw=0.5)
        ax.axhline(level, color='k', ls='--', label='median %.1f dBm/Hz' % level)
        ax.set_xlabel('MHz')
        ax.set_ylabel('dBm/Hz at ADC input')
        ax.legend()
    res.plot(draw)


def main(argv=None):
    return H.main('t07_noise_floor', __doc__, IMAGES, 'r31', add_args, body, argv)


if __name__ == '__main__':
    sys.exit(main())
