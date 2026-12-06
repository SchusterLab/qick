"""Lab library: per-program dither plan for QickSoc(dac_dither='auto') (QickProgramV2.dac_peaks/dac_dither_plan).

An output gets dither for a program only if that program plays a pulse on it whose peak is below ZC_DITHER_BELOW
(1024 of 32768); the minimum over a sweep; arb/flat-top at half scale (B21); config_all() hands the plan to the
soc before the program is loaded.
"""
import json
import os

import numpy as np
import pytest

from qick import QickConfig
from qick import asm_v2
from qick.asm_v2 import AveragerProgramV2, QickSweep1D

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = os.path.join(HERE, '..', 'board-tests', 'mock', 'soccfg_zc.json')


def soccfg():
    with open(CFG) as f:
        return QickConfig(json.load(f))


class Prog(AveragerProgramV2):
    PHASE_REF = 'free'

    def _initialize(self, cfg):
        for ch in (0, 1, 2, 3):
            self.declare_gen(ch=ch, nqz=1)
            self.add_gauss(ch=ch, name='g', sigma=0.02, length=0.08, even_length=True)
        self.add_loop('a', 5)
        for ch, (style, gain) in cfg['pulses'].items():
            kw = dict(style=style, freq=100, phase=0, gain=gain)
            if style in ('const', 'flat_top'):
                kw['length'] = 0.1
            if style in ('arb', 'flat_top'):
                kw['envelope'] = 'g'
            self.add_pulse(ch=ch, name='p%d' % ch, **kw)

    def _body(self, cfg):
        for ch in cfg['pulses']:
            self.pulse(ch=ch, name='p%d' % ch, t=0)


def test_peaks_and_plan():
    full = 32766
    prog = Prog(soccfg(), reps=1, final_delay=1.0, cfg={'pulses': {
        0: ('const', 0.02),                         # 655: dithered
        1: ('arb', 0.05),                           # gauss peak ~maxv, half scale: ~819: dithered
        2: ('flat_top', QickSweep1D('a', 0.5, 0.9)),   # half scale, minimum of the sweep: ~8191: bypass
    }})
    peaks = prog.dac_peaks()
    assert sorted(peaks) == [0, 1, 2]                  # gen 3 plays nothing
    assert abs(peaks[0] - 0.02*full) < 2
    assert 700 < peaks[1] < 0.05*full/2 + 2
    assert abs(peaks[2] - 0.5*full/2) < 2
    plan = prog.dac_dither_plan()
    assert {g: w for g, (w, _) in plan.items()} == {0: True, 1: True, 2: False}


def test_sweep_through_zero_and_threshold_override():
    prog = Prog(soccfg(), reps=1, final_delay=1.0, cfg={'pulses': {0: ('const', QickSweep1D('a', -0.5, 0.5))}})
    assert prog.dac_peaks()[0] == 0
    big = Prog(soccfg(), reps=1, final_delay=1.0, cfg={'pulses': {0: ('const', 0.05)}})   # ~1638
    assert big.dac_dither_plan()[0][0] is False
    big.ZC_DITHER_BELOW = 2000
    assert big.dac_dither_plan()[0][0] is True


def test_config_all_hands_plan_to_soc():
    prog = Prog(soccfg(), reps=1, final_delay=1.0, cfg={'pulses': {0: ('const', 0.01), 1: ('const', 0.9)}})
    calls = []

    class Soc:
        def program_dac_dither(self, plan):
            calls.append(plan)
    prog._config_lab(Soc())
    assert calls == [{0: (True, 327), 1: (False, 29489)}]
    # a soc without the method (upstream library or firmware): nothing happens
    prog._config_lab(object())
