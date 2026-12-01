"""QICK II readout (slab/sim/qick2_readout/ro_model.py): the bit-exact model of the
recommended candidate, against an ideal float demodulator, against today's dynamic
readout, and its timing rules. The RTL is checked against the same model by
slab/sim/qick2_readout/check_rtl.py (xsim).

Run:  .venv/bin/python -m pytest slab/tests/test_qick2_readout.py
"""
import os
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'sim', 'qick2_readout'))
import ro_model as rm      # noqa: E402
import numerics_ro as nr   # noqa: E402

A = rm.Cfg(L=8, CPLX=0, W=1)
B = rm.Cfg(L=1, CPLX=1, W=1)


def rec(**kw):
    r = dict(S=0, sub=0, nm1=0, pinc=0, phase=0, wen=0, waddr=0, thr=0, tag=1, trace=0)
    r.update(kw)
    return r


def tone_words(cfg, T0, nclk, f, amp, ph, sigma=0.0, seed=0):
    g = np.random.default_rng(seed)
    xs = nr.tone(nclk * cfg.L, f, amp, ph, n0=cfg.L * T0, cplx=bool(cfg.CPLX))
    if sigma:
        xs = xs + g.normal(0, sigma, xs.shape) + (1j * g.normal(0, sigma, xs.shape) if cfg.CPLX else 0)
    return nr.words(xs, cfg.L, cfg.CPLX)


# ------------------------------------------------------------------ numerics
def test_carrier_is_the_generators():
    th = np.random.default_rng(1).integers(0, 1 << 32, 10000)
    c, s = rm.carrier(th)
    c2, s2 = nr.rm.gnum.cand_rtl_carrier(th)
    assert (c == c2).all() and (s == s2).all()
    ph = th * 2 * np.pi / 2**32
    err = np.maximum(abs(c / rm.LO_AMP - np.cos(ph)), abs(s / rm.LO_AMP - np.sin(ph)))
    assert err.max() * 32768 < 0.6            # generator note: max 0.52 LSB16


@pytest.mark.parametrize("cfg", [A, B], ids=["A", "B"])
@pytest.mark.parametrize("weights", [False, True], ids=["boxcar", "weights"])
def test_against_float_reference(cfg, weights):
    """Gain and phase within a few ppm / urad of the float demodulator; the additive part
    is the per-clock rounding, unbiased, at its predicted size."""
    r = nr.error_budget(cfg, nwin=80, weights=weights)
    assert abs(r['gain_mean']) < 2e-6 and abs(r['ph_mean']) < 5e-6
    assert r['gain_max'] < 1e-4 and r['ph_max'] < 1e-4
    a = nr.additive_budget(cfg, nwin=80, weights=weights)
    assert 0.8 < a['rms_norm'] < 1.2
    assert abs(a['bias']) < 1.5               # rms is 3..8 LSB; mean of 160 errors


def test_lo_spurs():
    assert nr.lo_spur(trials=3) < -100


@pytest.mark.parametrize("cfg", [A, B], ids=["A", "B"])
def test_absolute_time_phase(cfg):
    """A tone at the window frequency reads the same phase in windows at any start time,
    with no reset: equal to the float reference's phase at every start, and the same
    at every start up to the real input's image leaking through the window (A only:
    at most about 1 / (N sin(2 pi f)) rad). Windows are additive (two halves sum to the
    whole, to rounding)."""
    pinc = 0x1A2B3C4D
    f = pinc / 2**32
    x = tone_words(cfg, 0, 3000, f, 15000, 0.7)
    phs = []
    N = 300 * cfg.L
    for T in [5, 123, 777, 2001, 2500]:
        r = rec(nm1=N - 1, pinc=pinc, phase=0)
        I, Q, _ = rm.integrate(x[T:T + 300], T, r, [0], cfg)
        ref = rm.ideal(x[T:T + 300], T, r, [0], cfg)
        assert abs(np.angle(complex(I, Q) / ref)) < 1e-5
        phs.append(np.angle(complex(I, Q)))
    image = 0 if cfg.CPLX else 1.5 / (N * abs(np.sin(2 * np.pi * f)))
    assert np.ptp(phs) < 2 * image + 1e-5
    assert abs(phs[0] - 0.7) < image + 1e-4
    I, Q, _ = rm.integrate(x[100:300], 100, rec(nm1=200 * cfg.L - 1, pinc=pinc), [0], cfg)
    I1, Q1, _ = rm.integrate(x[100:200], 100, rec(nm1=100 * cfg.L - 1, pinc=pinc), [0], cfg)
    I2, Q2, _ = rm.integrate(x[200:300], 200, rec(nm1=100 * cfg.L - 1, pinc=pinc), [0], cfg)
    assert abs(I - I1 - I2) <= 1 and abs(Q - Q1 - Q2) <= 1


def test_coherent_with_generator_integer_plan():
    """Integer clock plan: DAC rate = 4 x ADC rate. A generator tone with 32-bit word g at
    the DAC rate is read with the word 4 g mod 2^32 at the ADC rate; the result's phase is
    the same in every window, whatever its start time (no phase reset anywhere), up to
    the real input's image (bound as above)."""
    g = 0x0BCDEF12
    pinc = (4 * g) & 0xFFFFFFFF
    delay = 37                                      # DAC samples, any fixed delay
    n = np.arange(8 * 2000)
    th = ((g * (4 * n - delay) + 0x40000000) & 0xFFFFFFFF) * 2 * np.pi / 2**32
    x = nr.quant(12000 * np.cos(th)).reshape(-1, 8)
    phs = []
    for T in [10, 333, 901, 1500]:
        I, Q, _ = rm.integrate(x[T:T + 200], T, rec(nm1=1599, pinc=pinc), [0], A)
        phs.append(np.angle(complex(I, Q)))
    expect = ((0x40000000 - g * delay) & 0xFFFFFFFF) * 2 * np.pi / 2**32
    image = 1.5 / (1600 * abs(np.sin(2 * np.pi * pinc / 2**32)))
    assert np.ptp(phs) < 2 * image
    assert abs(np.angle(np.exp(1j * (phs[0] - expect)))) < image + 1e-4


def test_gain_and_convention_vs_today():
    """Today's dyn readout + average reports 0.000504 x the conjugate of this model's
    value for the same window (tone in the passband)."""
    pinc = int(0.0812 * 2**32)
    cfg = rm.Cfg(L=8, CPLX=0, W=0)
    T0, nclk = 1000, 307
    f = pinc / 2**32 + 1e-4
    xs = nr.tone(nclk * 8 + 460, f, 20000, 1.1, n0=8 * T0 - 60)
    xx = nr.quant(xs)
    I, Q, _ = rm.integrate(xx[60:60 + nclk * 8].reshape(-1, 8), T0,
                           rec(nm1=nclk * 8 - 1, pinc=pinc), [0], cfg)
    td = nr.today(xx, 8 * T0 - 60, pinc, 0, nclk)
    r = np.conj(td) / complex(I, Q)
    assert abs(abs(r) - 0.000504) < 2e-6
    assert abs(np.angle(r)) < 5e-3


def test_weights():
    """wen = 0 is weight 1 exactly; a weight of modulus 1 rotates the result."""
    cfg = A
    x = tone_words(cfg, 0, 100, 0.01, 10000, 0.3, sigma=5)
    r0 = rec(nm1=799, pinc=int(0.01 * 2**32))
    I0, Q0, _ = rm.integrate(x, 0, r0, [0] * 1024, cfg)
    a = 0.9
    w = int(round(32767 * np.cos(a))) & 0xFFFF | ((int(round(32767 * np.sin(a))) & 0xFFFF) << 16)
    I1, Q1, _ = rm.integrate(x, 0, dict(r0, wen=1, waddr=5), [w] * 1024, cfg)
    z = complex(I1, Q1) / complex(I0, Q0)
    assert abs(np.angle(z) - a) < 1e-3 and abs(abs(z) - 32767 / 32768) < 1e-3


def test_threshold_bit():
    cfg = rm.Cfg(L=8, CPLX=0, W=0)
    x = tone_words(cfg, 0, 200, 0.02, 9000, 0.0)
    r = rec(nm1=479, pinc=int(0.02 * 2**32))
    A0 = rm.DLO + 1
    I, _, _ = rm.integrate(x[A0:A0 + 60], A0, r, [0], cfg)
    for thr, bit in [(I, 1), (I + 1, 0), (-(1 << 47), 1)]:
        out = rm.run(x, 0, {0: dict(r, S=A0, thr=thr & ((1 << 48) - 1))}, [0], cfg, 100)
        assert out['res'][0][1]['bit'] == bit and out['res'][0][1]['I'] == I


# ------------------------------------------------------------------ timing rules
def test_sample_resolution_windows():
    """A window from lane sub with n samples uses exactly samples 8A + sub .. + n - 1."""
    cfg = rm.Cfg(L=8, CPLX=0, W=0)
    g = np.random.default_rng(3)
    x = g.integers(-3000, 3000, (40, 8))
    for sub in range(8):
        for n in [1, 2, 7, 8, 9, 17]:
            I, Q, _ = rm.integrate(x[3:3 + (sub + n - 1) // 8 + 1], 3, rec(sub=sub, nm1=n - 1), [0], cfg)
            # pinc = phase = 0: constant LO; one rounding per clock
            c, s = rm.carrier(np.zeros(1, dtype=np.int64))
            flat = np.zeros(40 * 8, dtype=np.int64)
            flat[24 + sub:24 + sub + n] = x.reshape(-1)[24 + sub:24 + sub + n]
            per = flat.reshape(-1, 8).sum(axis=1)
            assert I == sum((int(v) * int(c[0]) + 1024) >> 11 for v in per[3:3 + (sub + n - 1) // 8 + 1])
            assert Q == sum((-int(v) * int(s[0]) + 1024) >> 11 for v in per[3:3 + (sub + n - 1) // 8 + 1])


def run_rules(arrivals, cfg=rm.Cfg(L=8, CPLX=0, W=0, QD=4), ncyc=400):
    x = np.zeros((ncyc + 200, cfg.L), dtype=np.int64)
    return rm.run(x, 0, arrivals, [0], cfg, ncyc)


def test_on_time_and_back_to_back():
    D = rm.DLO
    arr = {0: rec(S=D + 1, nm1=15, tag=1), 1: rec(S=D + 3, nm1=7, tag=2), 2: rec(S=D + 4, nm1=0, tag=3)}
    out = run_rules(arr)
    assert out['starts'] == [(D + 1, 1), (D + 3, 2), (D + 4, 3)]
    assert out['faults'] == [] and out['ff'] is None
    # results at fixed latency after each window's last clock
    lat = rm.Cfg(L=8, CPLX=0, W=0).lat('res')
    assert [t for t, _ in out['res']] == [D + 2 + lat, D + 3 + lat, D + 4 + lat]


def test_late_overlap_dropped():
    D = rm.DLO
    # late: arrives at clock 10 for S = 10 + D (on time needs arrival <= S - D - 1)
    out = run_rules({10: rec(S=10 + D, nm1=7, tag=5)})
    assert out['faults'] == [(1, 11, 5)] and out['starts'] == [(11 + D, 5)]
    assert out['res'][0][1]['late'] == 1 and out['flags'] == {1: 1, 2: 0, 3: 0}
    # overlap: second window starts inside the first; it runs right after it
    out = run_rules({0: rec(S=D + 5, nm1=8 * 10 - 1, tag=1), 1: rec(S=D + 9, nm1=7, tag=2)})
    assert out['starts'] == [(D + 5, 1), (D + 15, 2)]
    assert out['faults'] == [(2, 15, 2)] and out['res'][1][1]['ovl'] == 1
    # dropped: the head waits, the queue (4) is full, the 5th and 6th are dropped
    arr = {c: rec(S=300 + 2 * c, nm1=7, tag=c) for c in range(6)}
    out = run_rules(arr)
    assert [f[0] for f in out['faults']] == [3, 3] and [f[2] for f in out['faults']] == [4, 5]
    assert out['ff'] == dict(kind=3, time=4, tag=4) and len(out['starts']) == 4


def test_first_fault_latch_order():
    D = rm.DLO
    arr = {10: rec(S=10 + D, nm1=7, tag=7),                 # late, decided at 11
           40: rec(S=40 + D + 1, nm1=7, tag=8)}             # on time
    out = run_rules(arr)
    assert out['ff'] == dict(kind=1, time=11, tag=7) and len(out['faults']) == 1


def test_latencies():
    """Pipeline constants (measured on the RTL by check_rtl.py): last word to result /
    result-bus bit, in clocks of 307.2 MHz."""
    assert rm.Cfg(L=8, CPLX=0, W=1).lat('rb') == 12
    assert rm.Cfg(L=8, CPLX=0, W=0).lat('rb') == 8
    assert rm.Cfg(L=1, CPLX=1, W=1).lat('rb') == 10
    assert rm.Cfg(L=1, CPLX=1, W=0).lat('rb') == 6
    assert rm.DLO == 16
