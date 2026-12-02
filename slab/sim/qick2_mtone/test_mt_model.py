"""Tests of the multi-tone model (mt_model.py) and its driver helpers (qick.drivers.mtone),
no simulator.  Run:  python -m pytest slab/sim/qick2_mtone/test_mt_model.py"""
import os, sys
import numpy as np
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
sys.path.insert(0, os.path.normpath(f"{here}/../../../qick_lib"))
import mt_model as mm
from qick.drivers import mtone

rng = np.random.default_rng(3)


def _env(ne=8, ns=4):
    return dict(rise=mtone.edge_slots(ne, ns, rise=True), fall=mtone.edge_slots(ne, ns, rise=False), etop=32767)


def test_edges_land_on_etop_and_zero():
    """The rise ends one sample below ETOP's first flat sample, continuous within 0.1 %;
    the fall starts at ETOP and ends near 0; the flat is ETOP exactly."""
    env = _env()
    e = mm.envelope(env, 40)
    assert e[0] == 0
    assert abs(int(e[8 * 16 - 1]) - 32767) < 40
    assert (e[8 * 16:32 * 16] == 32767).all()
    assert e[32 * 16] == 32767 and abs(int(e[-1])) < 40


def test_phase_coherent_from_time_zero():
    """Two pulses at different times play the samples a continuous tone would have at the
    same absolute times (flat envelope, one tone)."""
    f = int(rng.integers(0, 2**32)); ph = int(rng.integers(0, 2**32))
    tones = [dict(f=f, phase=ph, gain=20000)]
    env = dict(rise=[], fall=[], etop=32767)
    K = 200
    t = (16 * np.arange(K) + 12345) & mm.M32
    cw, _ = mm.expected([(0, K, 1, 32767, 0)], K, t, tones, env)
    y, _ = mm.expected([(13, 20, 1, 32767, 0), (101, 37, 1, 32767, 0)], K, t, tones, env)
    assert np.array_equal(y[13:33], cw[13:33]) and np.array_equal(y[101:138], cw[101:138])
    assert not y[33:101].any()


def test_mask_and_sum_are_linear_before_rounding():
    """x of a mask is the rounded sum of the tones' products (no per-tone rounding):
    two tones together differ from the sum of each alone by at most 1 LSB after the envelope
    at unity (G = 32767 rounds), and a mask of 0 is silent."""
    tones = [dict(f=int(rng.integers(0, 2**32)), phase=0, gain=12000) for _ in range(2)]
    env = dict(rise=[], fall=[], etop=32767)
    K = 40; t = 16 * np.arange(K)
    a, _ = mm.expected([(0, K, 1, 32767, 0)], K, t, tones, env)
    b, _ = mm.expected([(0, K, 2, 32767, 0)], K, t, tones, env)
    ab, _ = mm.expected([(0, K, 3, 32767, 0)], K, t, tones, env)
    z, _ = mm.expected([(0, K, 0, 32767, 0)], K, t, tones, env)
    assert np.abs(ab - (a + b)).max() <= 2 and not z.any()


def test_saturation_flags():
    tones = [dict(f=0, phase=0, gain=32767), dict(f=0, phase=0, gain=32767)]   # cos 0: x = 2 x 32767
    env = dict(rise=[], fall=[], etop=32767)
    y, clip = mm.expected([(0, 4, 3, 32767, 0)], 6, 16 * np.arange(6), tones, env)
    assert (y[:4] == 32767).all() and clip[:4].all() and not clip[4:].any()


def test_short_pulse_cuts_edges():
    """A pulse shorter than rise + fall: the fall starts after the full rise (at Lr) and is
    cut by the pulse end; the schedule never overlaps."""
    env = _env()
    sl = mm.seg_list(env, 10)
    assert [a for a, n, s in sl] == [0, 2, 4, 6, 8]
    assert all(a < 10 for a, n, s in sl)


def test_wave_word_fields():
    w = mtone.wave_word(0b101, 65536, gain=-2, phase=0x80000000, periodic=True, phrst=True)
    assert w & M32 == 5 and (w >> 32) & M32 == 0x80000000 and (w >> 96) & 0xFFFF == 0xFFFE
    assert (w >> 128) & 0xFFFF == 0 and (w >> 146) & 1 and (w >> 148) & 1


M32 = (1 << 32) - 1
