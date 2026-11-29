"""QICK II bias player: the reference model (qick.qick2.bias_emu) against stored RTL results,
and rules checked on the model alone.

slab/tests/data/qick2_bias_rtl.json holds what the xsim testbench observed for every case of
slab/sim/bias_player/cases.py (DAC updates at the DAC models, registers, timing). Replaying
it needs no Vivado: each case is rebuilt, run through the model, and compared as the
testbench's own check does. Regenerate with

    slab/sim/bias_player/run.sh WORK && python slab/sim/bias_player/cases.py export WORK slab/tests/data/qick2_bias_rtl.json

Run:  .venv/bin/python -m pytest slab/tests
"""
import importlib.util
import json
import os
import random

import pytest

from qick.qick2.bias_emu import Cfg, Entry, Program, Player, A, SA, FB, M_HOLD

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, 'data', 'qick2_bias_rtl.json')
spec = importlib.util.spec_from_file_location(
    'bias_cases', os.path.join(HERE, '..', 'sim', 'bias_player', 'cases.py'))
cases = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cases)

with open(DATA) as f:
    RTL = json.load(f)


@pytest.mark.parametrize('name', sorted(cases.CASES))
def test_replay_rtl(name):
    r = dict(RTL[name])
    r['regs'] = {int(k): v for k, v in r['regs'].items()}
    r['updates'] = [tuple(u) for u in r['updates']]
    fails, n, note = cases.check_parsed(name, r)
    assert not fails, fails


def test_replay_detects_a_model_bug(monkeypatch):
    """The replay is sensitive: a ramp that overshoots by one LSB before landing breaks it."""
    import qick.qick2.bias_emu as emu
    orig = emu.Player._compute

    def bad(self, cc, s, b, k):
        orig(self, cc, s, b, k)
        for key, (dac, code) in list(self.frame_req.items()):
            if key[0] == s and dac == 0:
                self.frame_req[key] = (dac, code + 1)
    monkeypatch.setattr(emu.Player, '_compute', bad)
    r = dict(RTL['ramps8'])
    r['regs'] = {int(k): v for k, v in r['regs'].items()}
    r['updates'] = [tuple(u) for u in r['updates']]
    fails, _, _ = cases.check_parsed('ramps8', r)
    assert fails


# ----------------------------------------------------------------------------- the model alone

def _ready(cfg, codes, t=20):
    ev = [(t, 'u', A.OWNER, 1)]
    c = t + cfg.slot_clk + 300
    for d in range(cfg.n_dac):
        ev.append((c + d, 's', SA.LOAD + d, codes[d]))
    return ev, c + cfg.cycle + 100


def test_random_ramps_land_and_respect_slew():
    """Random targets, rates and slew limits: every ramp ends on its (clipped) target and no
    update moves a DAC by more than its slew limit or outside its window."""
    rnd = random.Random(20261129)
    cfg = Cfg()
    checked = []
    for trial in range(30):
        codes = [rnd.randrange(1 << 20) for _ in range(8)]
        ev, c = _ready(cfg, codes)
        lo = [max(0, x - rnd.randrange(1 << 18)) for x in codes]
        hi = [min((1 << 20) - 1, x + rnd.randrange(1 << 18)) for x in codes]
        slew = [rnd.choice([None, rnd.randrange(1, 1 << 30)]) for _ in range(8)]
        for d in range(8):
            ev += [(c, 's', SA.MIN + d, lo[d]), (c + 1, 's', SA.MAX + d, hi[d])]
            c += 2
            if slew[d] is not None:
                ev += [(c, 's', SA.SLEW_LO + d, slew[d] & 0xFFFFFFFF), (c + 1, 's', SA.SLEW_HI + d, 0)]
                c += 2
        tgt = [rnd.randrange(1 << 20) for _ in range(8)]
        rate = [rnd.choice([0, rnd.randrange(1, 1 << 34)]) for _ in range(8)]
        prog = Program(length=10**9, lists={d: [Entry(dt=rnd.randrange(20000), target=tgt[d], ramp=rate[d] > 0,
                                                      rate=rate[d])] for d in range(8)})
        ev += prog.writes(c + 10)
        c += 200
        ev.append((c, 'cmd', 1, c + 1000))
        p = Player(cfg, g0=10, dac_codes=codes).run(ev, until=c + 400 * cfg.cycle)
        for d in range(8):
            seq = [codes[d]] + [code for dd, _, code, _ in p.updates if dd == d]
            want = min(max(tgt[d], lo[d]), hi[d])
            lim = (slew[d] if slew[d] is not None else 1 << 44)
            for a, b in zip(seq, seq[1:]):
                # a code step is at most the slew limit rounded up to whole codes
                assert abs(b - a) <= (lim >> FB) + 1
            assert all(lo[d] <= x <= hi[d] for x in seq[1:])
            step = min(x for x in (rate[d] or None, slew[d]) if x) if (rate[d] or slew[d]) else None
            n_need = 1 if step is None else -(-abs(want - codes[d]) * (1 << FB) // step) + 1
            if n_need < 350:
                assert seq[-1] == want and p.d[d].mode == M_HOLD, (trial, d)
                checked.append(d)
    assert len(checked) > 60


def test_no_frame_without_a_change():
    cfg = Cfg()
    codes = [123456 + d for d in range(8)]
    ev, c = _ready(cfg, codes)
    prog = Program(length=cfg.cycle, n0=50, lists={d: [Entry(dt=0, target=codes[d])] for d in range(8)})
    ev += prog.writes(c)
    ev.append((c + 300, 'cmd', 1, c + 2000))
    p = Player(cfg, g0=10, dac_codes=codes).run(ev, until=c + 60 * cfg.cycle)
    assert p.updates == [] and p.flags()['first'] is None


def test_unadopted_dac_is_never_driven():
    cfg = Cfg()
    ev = [(20, 'u', A.OWNER, 1)]
    prog = Program(length=10**6, lists={0: [Entry(dt=0, target=5)]})
    ev += prog.writes(1000)
    ev.append((1200, 'cmd', 1, 5000))
    p = Player(cfg, g0=10).run(ev, until=20 * cfg.cycle)
    assert p.updates == [] and p.flags()['refused'] == 1
