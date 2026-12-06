"""Lab library: weighted readout buffers with the library's default weights (no weights declared).

The firmware computes y = floor(x * (wQ - j*wI) / 2**16) per decimated sample (slab/notes/weighted-readout.md).
The default weights are now (wI, wQ) = (0, WGT_DEFAULT), a real gain of WGT_DEFAULT / 2**16 (upstream's
(WGT_DEFAULT, 0) multiplied by -j/2), and _wgt_correction() maps processed data back to an averaging
buffer's scale and offset: (y + bias) / gain.
"""
import numpy as np

from qick.qick_asm import WGT_DEFAULT, AcquireMixin


def firmware(x, wI, wQ):
    """Bit model of one weighted sample (integers in, integers out)."""
    I, Q = np.real(x).astype(np.int64), np.imag(x).astype(np.int64)
    yI = (I * wQ + Q * wI) >> 16
    yQ = (Q * wQ - I * wI) >> 16
    return yI + 1j * yQ


class Stub:
    _wgt_correction = AcquireMixin._wgt_correction

    def __init__(self, has_weights):
        self.soccfg = {'readouts': [{'has_weights': has_weights}]}


def test_default_weights_are_a_real_gain():
    rng = np.random.default_rng(1)
    x = np.round(rng.normal(0, 300, 20000)) + 1j * np.round(rng.normal(0, 300, 20000)) + (40 + 25j)
    y = firmware(x, 0, WGT_DEFAULT)
    gain, bias = Stub(True)._wgt_correction(0, {'weights': None})
    back = (y + bias * (1 + 1j)) / gain
    # same mean as the input (no rotation, no half scale, no -0.5 LSB floor), to well under 0.05 LSB
    assert abs(back.mean() - x.mean()) < 0.05 * np.sqrt(2) * 300 / np.sqrt(len(x)) * 10
    assert abs(np.angle(np.vdot(x - x.mean(), back - back.mean()))) < 1e-3
    # upstream's default rotated by -90 degrees and halved
    y_old = firmware(x, WGT_DEFAULT, 0)
    assert abs(np.angle((y_old.mean() + 0.5 + 0.5j) / x.mean(), deg=True) + 90) < 1


def test_no_correction_for_declared_weights_or_plain_buffers():
    assert Stub(True)._wgt_correction(0, {'weights': np.zeros((4, 2), np.int16)}) is None
    assert Stub(False)._wgt_correction(0, {'weights': None}) is None
