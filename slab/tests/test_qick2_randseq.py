"""Random gates drawn by the tone player itself: a random schedule entry plays one of an aligned
group of 2^rsel pulse-table entries (player_emu's PRNG, qick.qick2.randseq); design
slab/notes/qick2-randseq.md.

Run:  .venv/bin/python -m pytest slab/tests/test_qick2_randseq.py
"""
import math
import os
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', '..', 'qick_lib'))

from qick.qick2.player_emu import (  # noqa: E402
    Cfg, Tables, Player, Slot, Stop, Fixed, Inp, Cmd, xorshift32, seed_state, rand_draws, SEED_ZERO)
from qick.qick2 import player_drv as drv  # noqa: E402
from qick.qick2 import randseq as R  # noqa: E402

C = Cfg().cnotice
Q = 1 << 30


def test_xorshift_reference_and_zero_seed():
    # Marsaglia's xorshift32 (13, 17, 5) from 1: first values
    x, out = 1, []
    for _ in range(3):
        x = xorshift32(x)
        out.append(x)
    assert out == [270369, 67634689, 2647435461]
    assert seed_state(0) == SEED_ZERO and seed_state(5) == 5


def _group_tables(rsel=2):
    tb = Tables()
    for k in range(1 << rsel):                 # entries that differ in every field
        tb.pulse(freq=100 + k, phase=k * 12345, gain=1000 + 7 * k, dur=32 + 16 * (k % 2))
    plain = tb.pulse(freq=5, gain=10, dur=32)
    return tb, plain


def test_one_draw_per_random_entry_selects_the_pulse():
    tb, plain = _group_tables(2)
    b = tb.block([(0, 0, 0, 2), (plain, 3), (0, 6, 0, 2), (0, 9, 0, 2)], length=12, reps=3)
    res = Player(tb).run(C + 50, {0: Inp(cmds=[Cmd.seed(99), Cmd.start(b)])})
    assert not res.flags.any()
    evs = res.pulses
    rnd = [e for e in evs if e.pulse != plain]
    want = rand_draws(99, len(rnd), 2)
    assert [e.pulse for e in rnd] == want
    for e in rnd:                              # the drawn entry's own fields are played
        p = tb.pulses[e.pulse]
        assert (e.freq, e.ph0, e.gain, e.dur) == (p.freq, p.phase, p.gain, p.dur)
    assert all(e.rnd == 0 for e in evs if e.pulse == plain)


def test_group_with_virtual_z_entries():
    group = R.gate_group(100, 8000, virtual_z=True)
    tb, b0, gc = R.rb_tables(30, group, 100)
    res = Player(tb).run(C + gc * 31 + 4, {0: Inp(cmds=[Cmd.seed(7), Cmd.start(b0)])})
    idx = R.walk(7, 30, 4)
    assert [e.pulse for e in res.pulses[:30]] == idx
    frame = 0
    for e, k in zip(res.pulses, idx):
        frame = (frame + (k >> 2) * Q) % R.TURN
        assert e.frame == frame and e.ph0 == (k & 3) * Q


def test_reseed_repeats_the_sequence():
    tb, _ = _group_tables(3)
    b = tb.block([(0, 0, 0, 3), (0, 3, 0, 3)], length=6, reps=4)
    inp = {0: Inp(cmds=[Cmd.seed(1234), Cmd.start(b)]), 60: Inp(cmds=[Cmd.seed(1234), Cmd.start(b)])}
    evs = Player(tb).run(130, inp).pulses
    assert len(evs) == 16
    assert [e.pulse for e in evs[:8]] == [e.pulse for e in evs[8:]]


def test_builder_rejects_bad_random_entries():
    tb, _ = _group_tables(2)
    with pytest.raises(ValueError):
        tb.block([(1, 0, 0, 2)], length=4)          # not aligned
    with pytest.raises(ValueError):
        tb.block([(0, 0, 0, 5)], length=4)          # group of 32
    tb2 = Tables()
    tb2.pulse(freq=1, toff=0)
    tb2.pulse(freq=1)
    with pytest.raises(ValueError):
        tb2.block([(0, 0, 0, 1)], length=4)         # time offsets differ in the group


def test_seed_command_word_and_rtl_encoding_refused():
    cmds, bus = drv.decode(drv.cmd_seed(0xABCDEF), Cfg())
    assert cmds == [Cmd.seed(0xABCDEF)] and bus == []
    tb, _ = _group_tables(1)
    tb.block([(0, 0, 0, 1)], length=4)
    with pytest.raises(ValueError):
        drv.load_ops(tb)                                    # not in the RTL yet


def test_clifford_table():
    els, nxt = R.clifford_tables()
    assert len(els) == 24
    for c in range(24):
        for k in range(4):
            v = R.rot(k * math.pi / 2, math.pi / 2) @ els[c]
            w = els[nxt[c][k]]
            assert abs(abs(np.trace(w.conj().T @ v)) - 2) < 1e-9     # equal up to a phase


def _rb(m, group, seed, g90=8000):
    tb, b0, gc = R.rb_tables(m, group, 0x12345678)
    idx = R.walk(seed, m, len(group).bit_length() - 1)
    u, frame = R.sequence_unitary(group, idx, g90)
    gain, ph, _, _ = R.recovery(u, frame, g90)
    res = Player(tb).run(C + gc * (m + 1) + 4,
                         {0: Inp(cmds=[Cmd.seed(seed), Cmd.slot(0, gain), Cmd.slot(1, ph), Cmd.start(b0)])})
    return res, idx, gc


@pytest.mark.parametrize("m,vz", [(1, False), (2, True), (3, False), (1000, True), (3001, False)])
def test_rb_back_to_back_with_recovery(m, vz):
    group = R.gate_group(0x12345678, 8000, gains=[8000, 8003, 7998, 8001],
                         phases=[0, Q + 99, 2 * Q - 5000, 3 * Q + 7], virtual_z=vz)
    res, idx, gc = _rb(m, group, 4242 + m)
    assert not res.flags.any() and res.first is None
    evs = res.pulses
    assert [e.t for e in evs] == [C + gc * k for k in range(m + 1)]     # back to back, every 2 cycles
    assert [e.pulse for e in evs[:m]] == idx
    assert abs(R.unitary_of_pulses(evs, 8000)[0, 0]) ** 2 > 1 - 1e-6


def test_mismatched_entries_need_their_own_unitaries():
    """-X/2 1 % stronger than +X/2: the recovery from the actual entries returns |0>; one
    computed as if the entries were phase copies does not."""
    m, g90 = 3000, 8000
    group = R.gate_group(0x12345678, g90, gains=[g90, g90, round(g90 * 1.01), g90])
    res, idx, _ = _rb(m, group, 77)
    evs = res.pulses
    assert abs(R.unitary_of_pulses(evs, g90)[0, 0]) ** 2 > 1 - 1e-6
    un, fn = R.sequence_unitary(R.gate_group(0x12345678, g90), idx, g90)
    gn, pn, _, _ = R.recovery(un, fn, g90)
    rec = R.rot(2 * math.pi * ((evs[m].frame + pn) % R.TURN) / R.TURN, (math.pi / 2) * gn / g90)
    assert abs((rec @ R.unitary_of_pulses(evs[:m], g90))[0, 0]) ** 2 < 0.99


def test_two_players_independent_seeds():
    group = R.gate_group(0x1000, 8000)
    a, ia, _ = _rb(300, group, 1)
    b, ib, _ = _rb(300, group, 2)
    assert ia != ib
    for res in (a, b):
        assert abs(R.unitary_of_pulses(res.pulses, 8000)[0, 0]) ** 2 > 1 - 1e-6
