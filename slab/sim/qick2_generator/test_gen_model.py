"""Model-level tests of gen_model.py (no simulator): chirp phase against its closed form,
gain ramps landing exactly, sample-resolution placement and back-to-back pulses.
Run:  python -m pytest slab/sim/qick2_generator/test_gen_model.py"""
import os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen_model as gm

rng = np.random.default_rng(3)
ENV = np.full((64, 16, 2), 0, dtype=np.int64); ENV[:, :, 0] = 20000


def _p(**kw):
    p = dict(pinc=0, phase=0, gain=32767, grate=0, frate=0, dc=0, addr=0, dur=16,
             outsel=2, hold=0, toframe=0)
    p.update(kw)
    return p


def test_chirp_closed_form():
    """phase(n) = floor of phi0 + f0 n + (rate/2) n^2 with f0 = f - rate/2 (mod 2^32), and
    equal to the running sum of the per-sample frequencies; exact for rf = 0 rates."""
    for _ in range(200):
        f = int(rng.integers(0, 1 << 32)); ph = int(rng.integers(0, 1 << 32))
        fr = int(rng.integers(-(1 << 40), 1 << 40)) & gm.M48
        t = int(rng.integers(0, 1 << 32)); p = _p(pinc=f, phase=ph, frate=fr)
        phase0 = (f * t + ph) % (1 << 32)
        acc = phase0 * gm.R
        for n in range(0, 600, 7):
            th = gm.phase_at(p, t + n, n)
            # running sum of per-sample frequencies (f R + frate m), m < n, in R units
            run = (phase0 * gm.R + f * gm.R * n + fr * gm.tri(n)) % (1 << 48)
            assert th == run >> 16
            cf = gm.chirp_closed_form(dict(p, phase0=phase0), n)
            d = (th - cf) % (1 << 32)
            assert min(d, (1 << 32) - d) <= 1.0          # floor of the exact value
    # rate a whole number of 2^-32 turns per sample^2 (rf part zero): exact integer form
    for _ in range(50):
        f = int(rng.integers(0, 1 << 32)); r = int(rng.integers(-1000, 1000))
        p = _p(pinc=f, frate=(r * gm.R) & gm.M48)
        for n in range(300):
            assert gm.phase_at(p, n, n) == (f * n + r * n * (n - 1) // 2) % (1 << 32)


def test_ramp_lands_exactly():
    """grate = ceil((g1 - g0) R / N): gain(N) = g1 exactly, monotone, for N <= R."""
    for _ in range(3000):
        g0, g1 = (int(x) for x in rng.integers(-32768, 32768, 2))
        N = int(rng.choice([1, 2, 3, int(rng.integers(1, 1 << 16))]))
        gr = gm.ramp_rate_landing(g0, g1, N)
        g = lambda n: (g0 * gm.R + gr * n) >> 16
        assert g(N) == g1
        assert g(0) == g0
        mid = [g(n) for n in (N // 3, N // 2, N - 1)]
        assert all(min(g0, g1) <= v <= max(g0, g1) for v in mid)


def test_baseband_ramp_holds_target():
    cfg = dict(SR=1, RAMPS=1, BB=1)
    for _ in range(50):
        g0, g1 = (int(x) for x in rng.integers(-30000, 30000, 2))
        d = int(rng.integers(2, 200)); sub = int(rng.integers(0, 16))
        p = _p(gain=g0, grate=gm.ramp_rate_landing(g0, g1, d - 1), dur=d, outsel=1)
        y, _ = gm.expected([(1, sub, p)], 20, ENV, 6, cfg)
        f = y.reshape(-1); st = 16 + sub
        assert f[st] == g0 and f[st + d - 1] == g1
        assert (f[st + d:] == g1).all() and (f[:st] == 0).all()


def test_each_lane_offset_and_step():
    cfg = dict(SR=1)
    for sub in range(16):
        for d in (1, 15, 16, 17, 96):
            y, _ = gm.expected([(2, sub, _p(dur=d))], 12, ENV, 6, cfg)
            f = y.reshape(-1); nz = np.nonzero(f)[0]
            assert nz[0] == 32 + sub and nz[-1] == 32 + sub + d - 1 and len(nz) == d


def test_back_to_back_in_one_clock():
    """A ends at sample S, B starts at S in the same clock: no gap, no overlap."""
    cfg = dict(SR=1)
    for _ in range(100):
        sa = int(rng.integers(0, 16)); da = int(rng.integers(17, 60))
        sb = 16 * 2 + sa + da
        pa = _p(dur=da, gain=10000); pb = _p(dur=20, gain=-10000, addr=1)
        y, _ = gm.expected([(2, sa, pa), (sb // 16, sb % 16, pb)], 12, ENV, 6, cfg)
        f = y.reshape(-1)
        assert (f[32 + sa:sb] > 0).all() and (f[sb:sb + 20] < 0).all()
        assert (f[:32 + sa] == 0).all() and (f[sb + 20:] == 0).all()


def _cw(**kw):
    return _p(**dict(dict(dur=16 * 40, outsel=1, gain=20000, pinc=123456789), **kw))


def test_mod_zero_is_identity():
    """Streaming modulation tied to zero: output identical to the build without it."""
    pulses = [(2, 5, _cw()), (45, 0, _p(dur=100, outsel=0, gain=-20000, pinc=99, phase=7))]
    K = 60
    for cfg in (dict(SR=1, RAMPS=1), dict(SR=0), dict(SR=1, RAMPS=1, BB=1)):
        y0, _ = gm.expected(pulses, K, ENV, 6, cfg)
        z = np.zeros(K, dtype=np.int64)
        y1, _ = gm.expected(pulses, K, ENV, 6, cfg, mod=(z, z, z))
        assert (y0 == y1).all()


def test_mod_frequency_step_phase_continuous():
    """A frequency offset step changes the per-sample phase advance from pinc to pinc + step
    at the first sample of the clock it reaches, with no phase jump."""
    K = 50
    fm = np.zeros(K, dtype=np.int64); fm[20:] = 1 << 24
    _, _, _, A = gm.mod_streams(fm, np.zeros(K), np.zeros(K))
    p = _cw()
    th = [(gm.phase_at(p, i, i - 32, True) + A[i // 16] + (i % 16) * int(fm[i // 16])) & gm.M32
          for i in range(32, 16 * K)]
    adv = [(th[k + 1] - th[k]) & gm.M32 for k in range(len(th) - 1)]
    first = adv.index((p["pinc"] + (1 << 24)) & gm.M32) + 32
    assert set(adv) == {p["pinc"], p["pinc"] + (1 << 24)} and first == 16 * 20


def test_mod_amplitude_clips():
    """gain + mod_amp saturates to 16 bits (no wrap), on the baseband build (output = gain)."""
    pulses = [(1, 0, _cw(gain=30000)), (44, 0, _cw(gain=-30000))]
    K = 90
    am = np.zeros(K, dtype=np.int64); am[5:10] = 32767; am[50:55] = -32768; am[20:25] = -1000
    z = np.zeros(K, dtype=np.int64)
    y, _ = gm.expected(pulses, K, ENV, 6, dict(SR=1, RAMPS=1, BB=1), mod=(z, z, am))
    assert (y[5:10] == 32767).all() and (y[50:55] == -32768).all() and (y[20:25] == 29000).all()
