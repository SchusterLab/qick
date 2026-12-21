"""Random gates drawn by the tone player itself (player_emu's PRNG source, qick.qick2.randseq):
design slab/notes/qick2-randseq.md.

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
from qick.qick2 import player_layout as lay  # noqa: E402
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


def test_one_draw_per_drawing_pulse_in_schedule_order():
    tb = Tables()
    g = tb.pulse(freq=100, gain=1000, dur=32, rph=2)
    plain = tb.pulse(freq=100, gain=1000, dur=32)          # draws nothing
    b = tb.block([(g, 0), (plain, 2), (g, 4), (g, 6)], length=8, reps=3)
    res = Player(tb).run(C + 30, {0: Inp(cmds=[Cmd.seed(99), Cmd.start(b)])})
    assert not res.flags.any()
    evs = res.pulses
    drawn = [e for e in evs if e.pulse == g]
    want = rand_draws(99, len(drawn), 2)
    assert [e.ph0 for e in drawn] == [r << 30 for r, _ in want]
    assert all(e.rnd == 0 and e.ph0 == 0 for e in evs if e.pulse == plain)


def test_random_frame_increment_is_a_virtual_z():
    tb = Tables()
    g = tb.pulse(freq=100, gain=1000, dur=32, rph=2, rinc=2, when="before")
    b = tb.block([(g, 0), (g, 2), (g, 4)], length=6, reps=10)
    res = Player(tb).run(C + 70, {0: Inp(cmds=[Cmd.seed(7), Cmd.start(b)])})
    axes, frame = R.walk(7, 30, 2, 2)
    assert [(e.frame + e.ph0) % R.TURN for e in res.pulses] == axes
    assert res.pulses[-1].frame == frame


def test_reseed_repeats_the_sequence():
    tb = Tables()
    g = tb.pulse(freq=100, gain=1000, dur=32, rph=2)
    b = tb.block([(g, 0), (g, 2), (g, 4)], length=6, reps=4)
    inp = {0: Inp(cmds=[Cmd.seed(1234), Cmd.start(b)]), 60: Inp(cmds=[Cmd.seed(1234), Cmd.start(b)])}
    evs = Player(tb).run(130, inp).pulses
    assert len(evs) == 24
    assert [e.ph0 for e in evs[:12]] == [e.ph0 for e in evs[12:]]


def test_builder_rejects_bad_random_fields():
    tb = Tables()
    with pytest.raises(ValueError):
        tb.pulse(freq=1, rph=5)
    with pytest.raises(ValueError):
        tb.pulse(freq=1, rinc=2)                            # no 'when'


def test_seed_command_word_and_rtl_encoding_refused():
    cmds, bus = drv.decode(drv.cmd_seed(0xABCDEF), Cfg())
    assert cmds == [Cmd.seed(0xABCDEF)] and bus == []
    tb, _ = drv.compile_pulses([dict(t=0, freq=5, gain=100, env=0, dur=32, rph=2)])
    assert tb.pulses[0].rph == 2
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


@pytest.mark.parametrize("m,rinc", [(1, 0), (2, 2), (3, 0), (1000, 2), (3001, 2)])
def test_rb_back_to_back_with_recovery(m, rinc):
    g90 = 8000
    tb, b0, gc = R.rb_tables(m, 0x12345678, g90, rph=2, rinc=rinc)
    seed = 4242 + m
    axes, frame = R.walk(seed, m, 2, rinc)
    gain, ph, _, _ = R.recovery(R.walk_unitary(axes), frame, g90)
    res = Player(tb).run(C + gc * (m + 1) + 4,
                         {0: Inp(cmds=[Cmd.seed(seed), Cmd.slot(0, gain), Cmd.slot(1, ph), Cmd.start(b0)])})
    assert not res.flags.any() and res.first is None
    evs = res.pulses
    assert [e.t for e in evs] == [C + gc * k for k in range(m + 1)]     # back to back, every 2 cycles
    assert [(e.frame + e.ph0) % R.TURN for e in evs[:m]] == axes
    assert abs(R.unitary_of_pulses(evs, g90)[0, 0]) ** 2 > 1 - 1e-6


def test_two_players_independent_seeds():
    g90 = 8000
    outs = []
    for seed in (1, 2):
        tb, b0, gc = R.rb_tables(300, 0x1000, g90, rph=2)
        axes, frame = R.walk(seed, 300)
        gain, ph, _, _ = R.recovery(R.walk_unitary(axes), frame, g90)
        res = Player(tb).run(C + gc * 301 + 4,
                             {0: Inp(cmds=[Cmd.seed(seed), Cmd.slot(0, gain), Cmd.slot(1, ph), Cmd.start(b0)])})
        outs.append([e.ph0 for e in res.pulses[:300]])
        assert abs(R.unitary_of_pulses(res.pulses, g90)[0, 0]) ** 2 > 1 - 1e-6
    assert outs[0] != outs[1]
