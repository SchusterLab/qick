"""Tests of the waveform compiler prototype: pytest test_wavecomp.py"""
import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wavecomp as w    # noqa: E402


def rebuilt(r):
    return np.concatenate([w.effective(s) for s in r.segments])


def check(r, z, tol):
    """Independent of the compiler's own bookkeeping: segments tile the pulse on G clocks and
    the rebuilt envelope is within tolerance of the user's array, sample by sample."""
    p = 0
    for s in r.segments:
        assert s.n0 == p and s.n0 % 16 == 0 and s.n >= 16
        p += s.n
    E = rebuilt(r)
    assert len(E) == p >= len(z)
    assert np.max(np.abs(E[:len(z)] - 32767 * z)) <= tol + 1e-9
    assert r.model_ok and r.max_err <= tol
    assert r.words == sum(s.words for s in r.segments)


@pytest.mark.parametrize("name,z,words", [
    ("readout", w.flat_top(20e-6, 10e-9), 16), ("drag10", w.drag(10e-9, 0.5e-9), 0),
    ("drag4", w.drag(4e-9, 0.5e-9), 6), ("cosine", w.cos_flat(1e-6, 20e-9), 12),
    ("chirp", w.chirp_in_envelope(5e-6, 100e6), 20), ("sweep", w.hs_sweep(10e-6, 20e6), 600),
    ("oc50", w.smooth_random(2e-6, 50e6, 5), 400)])
def test_pulses(name, z, words):
    r = w.compile_envelope(z)
    check(r, z, 1.0)
    assert r.words <= words, r.table()


def test_noise_falls_back_to_every_sample():
    z = w.white(0.5e-6)
    r = w.compile_envelope(z)
    check(r, z, 1.0)
    assert r.words == r.words_r1


def test_too_long_fails_with_reason():
    with pytest.raises(w.CompileError, match=r"needs \d+ envelope words.*available 512 words"):
        w.compile_envelope(w.white(2e-6), max_words=512)


def test_budgets_trade_then_fail():
    z = w.hs_sweep(10e-6, 20e6)
    free = w.compile_envelope(z)
    r = w.compile_envelope(z, max_words=free.words - 1)     # pays with table entries instead
    check(r, z, 1.0)
    assert r.words < free.words and len(r.segments) > len(free.segments)
    with pytest.raises(w.CompileError, match="3 segments"):
        w.compile_envelope(z, max_words=free.words - 1, max_segments=3)


def test_restricted_primitives_fail_with_place():
    with pytest.raises(w.CompileError, match="no primitive meets"):
        w.compile_envelope(w.drag(4e-9, 0.5e-9), allow={"a0", "p0"})


def test_overrange():
    with pytest.raises(w.CompileError, match="full scale"):
        w.compile_envelope(1.2 * np.ones(64, complex), scale=1)


def test_force():
    z = w.cos_flat(1e-6, 40e-9)
    r = w.compile_envelope(z, force=[(0, 40, {"kind": "mem", "R": 1})])
    check(r, z, 1.0)
    assert r.segments[0].forced and r.segments[0].prm["R"] == 1
    bad = [(0, 40, {"kind": "mem", "R": 16, "interp": "linear"})]
    with pytest.raises(w.CompileError, match="exceeds tolerance"):
        w.compile_envelope(z, force=bad)
    r = w.compile_envelope(z, force=bad, strict=False)
    assert r.max_err > 1 and "forced" in r.table()


def test_integer_arrays_as_add_envelope():
    z = w.drag(10e-9, 0.5e-9)
    i, q = (np.round(32766 * x).astype(int) for x in (z.real, z.imag))
    r = w.compile_envelope(i, q)
    check(r, (i + 1j * q) / 32767, 1.5)
    assert r.words <= 4, r.table()


def test_other_sample_rate():
    fs = w.FS / 20                                   # an int4 generator's envelope rate
    t = np.arange(800) / fs
    z = 0.8 * np.exp(-((t - 0.9e-6) / 0.15e-6) ** 2 / 2) + 0j
    r = w.compile_envelope(z, fs=fs)
    # +-6 sigma is wider than the unit table (+-4), so this one is stored, at FS/16
    assert r.model_ok and r.max_err <= 1 and r.words <= r.words_r1 / 16 + 4
    n = np.arange(100, 700)
    assert np.max(np.abs(rebuilt(r)[20 * n] / 32767 - z[n])) < 1e-4


def test_energy_criterion():
    z = w.smooth_random(1e-6, 50e6, 7)
    a, b = (w.compile_envelope(z, tol_lsb=8, tol_rms_db=d) for d in (None, -88))
    assert b.rms_db <= -88 < a.rms_db and b.words > a.words


def test_interp_matches_scalar_definition():
    rng = np.random.default_rng(0)
    for kind in ("linear", "cubic", "quintic", "catmull"):
        for R in (2, 4, 8, 16):
            W = w.weights(R, kind)
            assert np.all(W.sum(axis=1) == 1 << w.WB)
            S = rng.integers(-30000, 30000, 8 + W.shape[1] - 1)
            y = w.interp(S, R, kind, 8 * R)
            for m in range(8 * R):
                acc = sum(int(W[m % R, t]) * int(S[m // R + t]) for t in range(W.shape[1]))
                v = (acc + 2 ** (w.WB - w.SF - 1)) >> (w.WB - w.SF)
                assert y[m] == max(-32768 * 4, min(32767 * 4, v))


def test_ramps_match_gen_model_to_the_last_sample():
    """gen_model over whole segments, not only the window compile_envelope checks."""
    r = w.compile_envelope(w.hs_sweep(3e-6, 20e6),
                           allow={"a0", "a1", "a2", "p0", "p1", "p2", "R1"})
    pol = [s for s in r.segments if s.kind == "polar"]
    assert 2 in {s.prm["a"] for s in pol} and 2 in {s.prm["p"] for s in pol}
    for s in sorted(pol, key=lambda s: -s.n)[:3]:
        assert w.gen_model_window(s, 0x2B3C1D07, 0x12345678, 16 * 1000, nwin=s.n)


@pytest.mark.parametrize("z", [w.flat_top(20e-6, 10e-9), w.cos_flat(5e-6, 20e-9)])
def test_looser_tolerance_does_not_cost_memory(z):
    """A long stored segment must not swallow the free plateau."""
    for tol in (1, 4, 16):
        r = w.compile_envelope(z, tol_lsb=tol, verify=False)
        assert r.words <= 24, r.table()
