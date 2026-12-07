"""Lab library: the 't0' phase resets the library adds at the start of a program are dispatched on time.

Board run 2026-12-07: declare_gen(0, phase_ref='t0') with 't0' readouts compiled without a warning and failed at run
time with the late flag on wave port 0. In xsim of the tProc (slab/sim/t0_reset/) the core pushes the entry of the
first timed instruction about 61 t_clk after time zero, so the resets at the old T0 = 28 cycles were 33-39 t_clk late.
Now T0 is chosen from that start model, the dispatch check uses the same model for every entry before the first wait,
the library's resets are pushed in time order, and a late library entry is a compile error.

Configuration: the mock zc image (time-sync period 28, readouts 0-2 on tProc wave port 4, gen 0 on port 0).
"""
import json
import logging
import os

import pytest

from qick import QickConfig
from qick import asm_v2
from qick.asm_v2 import AveragerProgramV2

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = os.path.join(HERE, '..', 'board-tests', 'mock', 'soccfg_zc.json')


def soccfg():
    with open(CFG) as f:
        return QickConfig(json.load(f))


class T0Shot(AveragerProgramV2):
    """The board program: gen 0 and the readouts 't0', readout configs at 0.5 us, pulse at 1.0, trigger at 2.5."""
    def _initialize(self, cfg):
        self.declare_gen(ch=0, nqz=1, phase_ref='t0')
        for ro in cfg['ros']:
            self.declare_readout(ch=ro, length=1.0, phase_ref='t0')
            self.add_readoutconfig(ch=ro, name='ro%d' % ro, freq=100, gen_ch=0)
        self.add_pulse(ch=0, name='p', style='const', freq=100, phase=0, gain=0.5, length=0.1)

    def _body(self, cfg):
        for i, ro in enumerate(cfg['ros']):
            self.send_readoutconfig(ch=ro, name='ro%d' % ro, t=0.5 + 0.02*i)
        self.pulse(ch=0, name='p', t=1.0)
        self.trigger(ros=cfg['ros'], t=2.5)
        self.delay_auto(1.0)


def build(ros, **kw):
    return T0Shot(soccfg(), reps=200, final_delay=None, initial_delay=1.0, cfg={'ros': ros}, **kw)


def late_msgs(caplog):
    return [r.getMessage() for r in caplog.records if 'dispatched late' in r.getMessage()]


@pytest.mark.parametrize("ros,t0", [([0], 84), ([1, 0], 84), ([1, 2, 0], 112)])
def test_board_program_on_time(caplog, ros, t0):
    with caplog.at_level(logging.WARNING):
        p = build(ros)
    assert late_msgs(caplog) == []
    assert p._phase_refs['t0'] == t0
    start = [l for l in p._time_grid.leads if l['kind'] == 'start']
    resets = [l for l in start if 'phrst' in l['what']]
    assert len(resets) == 1 + len(ros) and all(l['lead'] >= asm_v2.LATE_LEAD for l in resets)


def test_resets_pushed_in_time_order():
    # readouts sharing port 4: their resets (T0, T0+28, T0+56) must be pushed in that order, whatever the declaration order
    p = build([1, 2, 0])
    port4 = [int(i['TIME'].lstrip('@')) for i in p.prog_list
             if i.get('CMD') == 'WPORT_WR' and i.get('DST') == '4' and 'TIME' in i]
    assert port4[:3] == [112, 140, 168]


def test_late_library_reset_is_an_error(monkeypatch):
    # the old T0 (28 cycles): the check covers the library's own entries and refuses to compile
    monkeypatch.setattr(AveragerProgramV2, 'phase_ref_t0', lambda self, entries=1: 28)
    with pytest.raises(RuntimeError, match="library's own phase resets.*library error"):
        build([0])


def test_user_entry_soon_after_start_warns(caplog):
    class Early(T0Shot):
        PHASE_REF = None

        def _initialize(self, cfg):
            self.declare_gen(ch=0, nqz=1, phase_ref='free')
            self.add_pulse(ch=0, name='p', style='const', freq=100, phase=0, gain=0.5, length=0.1)

        def _body(self, cfg):
            self.pulse(ch=0, name='p', t=0.05)     # 21 cycles after time zero: before the core gets there
            self.delay_auto(1.0)
    with caplog.at_level(logging.WARNING):
        Early(soccfg(), reps=2, final_delay=None, initial_delay=0, cfg={})
    m = late_msgs(caplog)
    assert len(m) == 1 and 'after the program start' in m[0] and "pulse 'p' on gen 0" in m[0]
