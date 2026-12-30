"""Lab library: weighted readout buffers with the library's default weights (no weights declared).

The firmware computes y = floor(x * (wQ - j*wI) / 2**16) per decimated sample (slab/notes/weighted-readout.md).
The default weights are (wI, wQ) = (0, WGT_DEFAULT) = (0, -2**15), so y = floor(-x/2), and _wgt_correction()
maps processed data back to an averaging buffer's scale and offset: (y + bias) / gain.
"""
import numpy as np
import pytest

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


def corrected_mean(x):
    gain, bias = Stub(True)._wgt_correction(0, {'weights': None})
    y = firmware(x, 0, WGT_DEFAULT)
    return (y.mean() + bias * (1 + 1j)) / gain


def test_default_weight_is_an_int16():
    assert np.int16(WGT_DEFAULT) == WGT_DEFAULT


def test_default_weights_are_a_real_gain():
    rng = np.random.default_rng(1)
    x = np.round(rng.normal(0, 300, 20000)) + 1j * np.round(rng.normal(0, 300, 20000)) + (40 + 25j)
    back = corrected_mean(x)
    assert abs(back - x.mean()) < 0.02
    # upstream's default rotated by -90 degrees and halved
    y_old = firmware(x, 2**15 - 2, 0)
    assert abs(np.angle((y_old.mean() + 0.5 + 0.5j) / x.mean(), deg=True) + 90) < 1


@pytest.mark.parametrize('sigma', [1.0, 1.5, 3.0, 8.0])
@pytest.mark.parametrize('mean', [-2.0, 0.0, 0.4, 1.0, 3.0])
def test_offset_does_not_depend_on_the_signal(sigma, mean):
    """Small signals (a few LSB) in noise: the corrected mean is the input mean, whatever its sign or size.
    (With (0, 32766) and a fixed -0.5 offset the error is up to about 0.5 LSB and changes with the signal.)"""
    rng = np.random.default_rng(int(10 * sigma + mean + 100))
    n = 400000
    x = np.round(mean + rng.normal(0, sigma, n)) + 1j * np.round(-mean + rng.normal(0, sigma, n))
    assert abs(corrected_mean(x) - x.mean()) < 0.015


def test_no_correction_for_declared_weights_or_plain_buffers():
    assert Stub(True)._wgt_correction(0, {'weights': np.zeros((4, 2), np.int16)}) is None
    assert Stub(False)._wgt_correction(0, {'weights': None}) is None
