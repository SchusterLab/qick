"""Tests of qick.drivers.gain_segments (the compiler side of the gain ramps) against
gen_model.py (no simulator).
Run:  python -m pytest slab/sim/qick2_generator/test_gain_segments.py"""
import os, sys
import numpy as np
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
sys.path.insert(0, os.path.normpath(f"{here}/../../../qick_lib"))
import gen_model as gm
from qick.drivers import gain_segments as gs

rng = np.random.default_rng(7)


def _model(entries, order, bb=True):
    """gen_model output of a chain of outsel-1 entries on a baseband channel (= the gain)."""
    pulses, t = [], 0
    for e in entries:
        p = dict(pinc=0, phase=0, gain=e["gain"], grate=e["grate"], gacc=e.get("gacc", 0), frate=0,
                 dc=0, addr=0, dur=e["dur"], outsel=1, hold=1, toframe=0)
        pulses.append((t // 16, t % 16, p)); t += e["dur"]
    K = t // 16 + 2
    y, _ = gm.expected(pulses, K, np.zeros((1, 16, 2), dtype=np.int64), 0,
                       dict(SR=1, RAMPS=1, BB=1, GORD=order))
    return y.reshape(-1)[:t]


def test_play_equals_model_random_fields():
    """Forward-difference playback equals the model's closed form for random fields, with
    wrap (56 bits) and saturation."""
    for _ in range(400):
        e = dict(gain=int(rng.integers(-32768, 32768)), grate=int(rng.integers(-(1 << 31), 1 << 31)),
                 gacc=int(rng.integers(0, 1 << 28)), dur=int(rng.integers(1, 200)))
        assert (gs.play([e]) == [gm.gain_o2(e, n) for n in range(e["dur"])]).all()


def test_chains_equal_model_and_land():
    for order in (1, 2):
        for shape, ns in (("gauss", 96), ("cosine", 200), ("edge", 160), ("gauss", 384)):
            ents, rep = gs.envelope_chain(shape, ns, order=order, place="opt")
            z = gs.play(ents, order)
            assert (z == _model(ents, order)).all()
            t = 0
            for e in ents:                      # every segment starts on its knot value
                assert z[t] == e["gain"]
                t += e["dur"]
            assert rep["segments"] == ns // 16


def test_landing_exact_any_curvature():
    """The gain at sample N is g1 for every length up to 2^16 and any curvature that fits."""
    n_ok = 0
    for _ in range(600):
        g0, g1 = [int(x) for x in rng.integers(-32768, 32768, 2)]
        N = int(rng.choice([int(rng.integers(1, 40)), int(rng.integers(1, 1 << 16)), 1 << 16]))
        d2 = float(rng.normal()) * 2.0 ** 32 * float(rng.choice([1e-6, 1e-2, 1.0, 50.0]))
        try:
            e = gs.segment(g0, g1, N, d2)
        except ValueError:
            continue                            # slope beyond 32-bit grate
        e1 = dict(e, dur=N + 1)
        v = gs.play([e1])
        assert v[-1] == g1
        assert gm.gain_o2(e, N) == g1
        n_ok += 1
    assert n_ok > 300


def test_order1_entries_same_on_both_orders():
    """gacc = 0 entries play identically on order-1 and order-2 builds (no wrap here)."""
    for _ in range(300):
        e = dict(gain=int(rng.integers(-32768, 32768)), grate=int(rng.integers(-(1 << 22), 1 << 22)),
                 gacc=0, dur=int(rng.integers(1, 3000)))
        assert (gs.play([e], 1) == gs.play([e], 2)).all()


def test_gacc_encoding():
    for _ in range(2000):
        d2 = float(rng.normal()) * 2.0 ** float(rng.uniform(-10, 50))
        f, d2q = gs.encode_gacc(d2)
        assert gs.decode_gacc(f) == d2q == gm.gacc_d2(f)
        assert abs(d2q - d2) <= max(0.5, abs(d2) * 2.0 ** -21)


def test_table_word_layout():
    e = dict(gain=-2, grate=-3, gacc=(1 << 28) - 1, dur=(1 << 21) - 1)
    w = gs.table_word(e, pinc=1, phase=2, addr=3, dc=4, outsel=1, hold=1, toframe=1, frate=5)
    assert (w >> 228) == (1 << 28) - 1 and w < (1 << 256)
    assert (w >> 196) & 0xFFFFFFFF == (1 << 32) - 3
    assert (w >> 117) & 0x7FF == 0               # the free bits stay free


def test_error_budget():
    """Order 2 with the budget of one start per clock: 20 ns Gaussian (192 samples, 12
    segments) within 4 LSB14 of the 16-bit-rounded ideal (1 LSB14 needs 16-20 segments,
    section 11.6); order 1 is 30 times worse."""
    _, r2 = gs.envelope_chain("gauss", 192, order=2, place="opt")
    _, r1 = gs.envelope_chain("gauss", 192, order=1, place="opt")
    assert r2["max_err_lsb14"] < 4.0 and r1["max_err_lsb14"] > 30 * r2["max_err_lsb14"]
    ents, r = gs.envelope_chain("gauss", 384, order=2, max_err_lsb14=1.0)
    assert r["max_err_lsb14"] <= 1.0 and r["segments"] <= 24
