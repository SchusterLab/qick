"""Offline end-to-end check: a weighted readout buffer with no weights declared must give the same
acquire()/acquire_decimated() results as a plain averaging buffer on the same signal.

The firmware of the lab images (axis_weighted_buffer) computes, per decimated sample,
y = floor(x * (wQ - j*wI) / 2**16) (slab/notes/weighted-readout.md, bit-exact in xsim), and the
accumulated buffer stores the sum of y over the window, in the same word format as the plain
buffer. This test feeds that bit model with the weights the library actually loads
(load_envelopes on a stand-in soc) and runs the library's own processing on the result.

With upstream's default weights and no correction, a small signal comes back rotated by -90
degrees, halved, and shifted by about -0.5 on I and Q (the floor), so its magnitude depends on
the signal's phase: a resonator sweep looks scrambled, and differently on each bitstream load.
"""
import copy
import json
import os

import numpy as np
import pytest

from qick import QickConfig
from qick.asm_v2 import AveragerProgramV2

HERE = os.path.dirname(os.path.abspath(__file__))
CFG_PATH = os.path.join(HERE, '..', '..', 'firmware', 'testbench', 'qick_testbench', 'soccfg.json')


def soccfgs():
    with open(CFG_PATH) as f:
        plain = json.load(f)
    weighted = copy.deepcopy(plain)
    weighted['readouts'][0]['has_weights'] = True
    weighted['readouts'][0]['wgt_maxlen'] = 8192
    return QickConfig(plain), QickConfig(weighted)


class Prog(AveragerProgramV2):
    def _initialize(self, cfg):
        self.declare_gen(ch=0, nqz=1)
        self.declare_readout(ch=0, length=0.3)
        self.add_readoutconfig(ch=0, name='ro', freq=100, gen_ch=0)

    def _body(self, cfg):
        self.send_readoutconfig(ch=0, name='ro', t=0)
        self.trigger(ros=[0], t=0.1)


class WeightSoc:
    """Stand-in for QickSoc.load_envelope/load_weights: records the weights the library loads."""
    def __init__(self):
        self.weights = {}

    def load_envelope(self, ch, data, addr):
        pass

    def load_weights(self, ch, data):
        self.weights[ch] = np.asarray(data, dtype=np.int16)


def firmware(x, w):
    """Bit model of the weighted buffer, per sample; x: complex integer samples, w: (N, 2) int16."""
    wI, wQ = w[:len(x), 0].astype(np.int64), w[:len(x), 1].astype(np.int64)
    I, Q = np.real(x).astype(np.int64), np.imag(x).astype(np.int64)
    return ((I * wQ + Q * wI) >> 16) + 1j * ((Q * wQ - I * wI) >> 16)


def make_prog(soccfg, reps):
    prog = Prog(soccfg, reps=reps, final_delay=1.0, cfg={})
    soc = WeightSoc()
    prog.load_envelopes(soc)
    return prog, soc.weights.get(0)


def samples(rng, reps, length, amp, phase):
    """Decimated ADC samples: a small tone at DC after down-conversion, plus noise, as integers."""
    x = amp * np.exp(1j * phase) + rng.normal(0, 1.5, (reps, length)) + 1j * rng.normal(0, 1.5, (reps, length))
    return np.round(x.real) + 1j * np.round(x.imag)


def to_words(acc):
    return np.stack([acc.real, acc.imag], axis=-1).astype(np.int64)


def averaged(prog, x, w):
    """acquire()'s averaged result for one readout, from per-shot windows x (reps, length)."""
    y = x if w is None else np.array([firmware(row, w) for row in x])
    acc = to_words(y.sum(axis=1)).reshape((*prog.loop_dims, 1, 2))
    prog.acquire_params = {'threshold': None, 'angle': None, 'remove_offset': True}
    return prog._process_accumulated([acc])[0].reshape(-1)


def decimated(prog, x, w):
    """acquire_decimated()'s result for one readout and one shot."""
    y = x if w is None else firmware(x, w)
    prog.acquire_params = {'remove_offset': True}
    return prog._process_decimated([to_words(y)])[0]


@pytest.mark.parametrize('phase_deg', [0, 45, 100, 200, 300])
def test_weighted_default_reads_as_plain_buffer(phase_deg):
    plain_cfg, wgt_cfg = soccfgs()
    reps = 2000
    plain, w_none = make_prog(plain_cfg, reps)
    wgt, w = make_prog(wgt_cfg, reps)
    assert w_none is None and w is not None
    length = wgt.ro_chs[0]['length']
    x = samples(np.random.default_rng(phase_deg), reps, length, amp=1.0, phase=np.radians(phase_deg))
    a_plain, a_wgt = averaged(plain, x, None), averaged(wgt, x, w)
    # same signal, same answer: scale, rotation and offset all match the plain buffer
    # (tolerance: a few times the statistical error of the floor's noise, about 1.5/sqrt(reps*length))
    assert np.allclose(a_wgt, a_plain, atol=0.02), (a_plain, a_wgt)


def test_decimated_weighted_default_reads_as_plain_buffer():
    plain_cfg, wgt_cfg = soccfgs()
    plain, _ = make_prog(plain_cfg, 1)
    wgt, w = make_prog(wgt_cfg, 1)
    length = wgt.ro_chs[0]['length']
    # one shot, 200 shots' worth of samples averaged after processing to beat the noise
    rng = np.random.default_rng(7)
    xs = samples(rng, 200, length, amp=3.0, phase=np.radians(130))
    d_plain = np.mean([decimated(plain, row, None) for row in xs], axis=0)
    d_wgt = np.mean([decimated(wgt, row, w) for row in xs], axis=0)
    assert np.allclose(d_wgt.mean(axis=0), d_plain.mean(axis=0), atol=0.03)
    # sample by sample, within the floor's scatter
    assert np.abs(d_wgt - d_plain).max() < 0.5


def test_plain_buffer_unchanged():
    """Stock images (no weighted buffer): acquire() returns sum/length - iq_offset, as upstream."""
    plain_cfg, _ = soccfgs()
    reps = 50
    prog, w = make_prog(plain_cfg, reps)
    assert w is None
    length = prog.ro_chs[0]['length']
    x = samples(np.random.default_rng(3), reps, length, amp=5.0, phase=1.0)
    expect = x.sum(axis=1).mean() / length - plain_cfg['readouts'][0]['iq_offset']
    got = averaged(prog, x, None)
    assert got[0] == pytest.approx(expect.real) and got[1] == pytest.approx(expect.imag)


def test_declared_weights_not_corrected():
    """Declared weights are the user's own matched filter: the library loads them and leaves the data as the
    firmware returns them (sum of floor(x * (wQ - j*wI) / 2**16) over the window, divided by the length)."""
    _, wgt_cfg = soccfgs()

    class Declared(Prog):
        def _initialize(self, cfg):
            self.declare_gen(ch=0, nqz=1)
            n = self.us2cycles(0.3, ro_ch=0)
            self.declare_readout(ch=0, length=0.3, weights=np.tile(np.array([[1000, 20000]], np.int16), (n, 1)))
            self.add_readoutconfig(ch=0, name='ro', freq=100, gen_ch=0)

    prog = Declared(wgt_cfg, reps=10, final_delay=1.0, cfg={})
    soc = WeightSoc()
    prog.load_envelopes(soc)
    w = soc.weights[0]
    assert (w[:, 0] == 1000).all() and (w[:, 1] == 20000).all()
    x = samples(np.random.default_rng(5), 10, prog.ro_chs[0]['length'], amp=40.0, phase=0.3)
    y = np.array([firmware(row, w) for row in x])
    expect = y.sum(axis=1).mean() / prog.ro_chs[0]['length'] - wgt_cfg['readouts'][0]['iq_offset']
    got = averaged(prog, x, w)
    assert got[0] == pytest.approx(expect.real) and got[1] == pytest.approx(expect.imag)
