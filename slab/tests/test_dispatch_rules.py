"""Lab library: tProc v2 dispatch rules at compile time, and the readout phase with TIME_ZERO generators.

Configuration: the mock zc image (slab/board-tests/mock/soccfg_zc.json): tProc with LATE_FLAG and a time-sync
period of 28, gen 0 axis_sg_b_v1 with TIME_ZERO, three dynamic readouts configured through tProc wave port 4.

- Multi-word pulses on firmware with the late flag: word k is stamped t + 3k (the port pops one word per 3 t_clk,
  so the dispatch is unchanged, and equal stamps would be flagged late; checked in xsim on qproc_dispatcher).
- Entries less than LATE_LEAD after time zero, or less than PORT_GAP after the previous entry on their port,
  give a compile-time warning.
- reset_phases() on several readouts sharing a port staggers them by the period.
- A TIME_ZERO generator with a readout that is never phase-reset gives a warning; RO_PHASE_AT_ZERO adds the reset.
"""
import copy
import json
import logging
import os

import pytest

from qick import QickConfig
from qick import asm_v2
from qick.asm_v2 import QickProgramV2, AveragerProgramV2

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = os.path.join(HERE, '..', 'board-tests', 'mock', 'soccfg_zc.json')
P = 28


def soccfg(late_flags=True):
    with open(CFG) as f:
        cfg = json.load(f)
    cfg['tprocs'][0]['late_flags'] = late_flags
    return QickConfig(cfg)


def wport_words(prog, port):
    return [int(i['TIME'].lstrip('@')) for i in prog.prog_list
            if i.get('CMD') == 'WPORT_WR' and i.get('DST') == str(port) and 'TIME' in i]


def flat_top_prog(cfg, t=0.3):
    prog = QickProgramV2(cfg)
    prog.declare_gen(ch=1, nqz=1)
    prog.add_gauss(ch=1, name='g', sigma=0.02, length=0.08, even_length=True)
    prog.add_pulse(ch=1, name='ft', style='flat_top', envelope='g', freq=50, phase=0, gain=0.3, length=0.2)
    prog.pulse(ch=1, name='ft', t=t)
    prog.end()
    prog.compile()
    return prog


def test_multiword_stamps():
    cfg = soccfg(True)
    t = cfg.us2cycles(0.3)
    port = cfg['gens'][1]['tproc_ch']
    assert wport_words(flat_top_prog(cfg), port) == [t, t + 3, t + 6]
    # without the late flag: upstream's equal stamps
    cfg0 = soccfg(False)
    assert wport_words(flat_top_prog(cfg0), port) == [t, t, t]


def ro_prog(cfg, body, **kw):
    prog = QickProgramV2(cfg)
    for k, v in kw.items():
        setattr(prog, k, v)
    prog.declare_gen(ch=0, nqz=1)
    for ch in (0, 1):
        prog.declare_readout(ch=ch, length=0.5)
        prog.add_readoutconfig(ch=ch, name='ro%d' % ch, freq=100, gen_ch=0)
    prog.add_pulse(ch=0, name='p', style='const', freq=100, phase=0, gain=0.5, length=0.1)
    body(prog)
    prog.end()
    prog.compile()
    return prog


def late_msgs(caplog):
    return [r.getMessage() for r in caplog.records if 'dispatched late' in r.getMessage()]


def test_config_at_time_zero_warns(caplog):
    def body(p):
        p.send_readoutconfig(ch=0, name='ro0', t=0)
        p.reset_phases(gens=[0], ros=[0, 1], t=0.1)
    with caplog.at_level(logging.WARNING):
        ro_prog(soccfg(), body)
    m = late_msgs(caplog)
    assert len(m) == 1 and 'pushed at least 10 cycles' in m[0] and "readout config 'ro0'" in m[0]


def test_same_port_warns(caplog):
    def body(p):
        p.delay(0.5)
        p.send_readoutconfig(ch=0, name='ro0', t=0)
        p.send_readoutconfig(ch=1, name='ro1', t=p.cycles2us(2))
        p.reset_phases(gens=[0], ros=[0, 1], t=0.1)
    with caplog.at_level(logging.WARNING):
        ro_prog(soccfg(), body)
    m = late_msgs(caplog)
    assert len(m) == 1 and '2 cycles after' in m[0] and 'wave port 4' in m[0]


def test_clean_program_is_silent(caplog):
    def body(p):
        p.delay(0.5)
        p.send_readoutconfig(ch=0, name='ro0', t=0)
        p.send_readoutconfig(ch=1, name='ro1', t=p.cycles2us(3))
        p.reset_phases(gens=[0], ros=[0, 1])
        p.pulse(ch=0, name='p', t=0)
        p.trigger(ros=[0, 1], t=0.1)
    with caplog.at_level(logging.WARNING):
        ro_prog(soccfg(), body)
    assert not late_msgs(caplog)
    assert not [r for r in caplog.records if 'TIME_ZERO' in r.getMessage()]


def test_reset_phases_staggers_shared_port():
    def body(p):
        p.delay(0.5)
        p.reset_phases(gens=[0], ros=[0, 1])
    prog = ro_prog(soccfg(), body)
    times = wport_words(prog, 4)
    assert len(times) == 2 and times[1] - times[0] == P
    ro = [r for r in prog._time_grid.resets if 'ro' in r]
    assert [r['on_grid'] for r in ro] == [True, True]
    assert ro[1]['cycles'] - ro[0]['cycles'] == P


def test_time_zero_warning(caplog):
    def body(p):
        p.delay(0.5)
        p.send_readoutconfig(ch=0, name='ro0', t=0)
        p.send_readoutconfig(ch=1, name='ro1', t=0.05)
        p.pulse(ch=0, name='p', t=0)
    with caplog.at_level(logging.WARNING):
        ro_prog(soccfg(), body)
    m = [r.getMessage() for r in caplog.records if 'TIME_ZERO' in r.getMessage()]
    assert len(m) == 1 and 'readout(s) [0, 1]' in m[0]


def test_auto_reset_opt_in(caplog):
    def body(p):
        p.delay(0.5)
        p.send_readoutconfig(ch=0, name='ro0', t=0)
        p.send_readoutconfig(ch=1, name='ro1', t=0.05)
        p.pulse(ch=0, name='p', t=0)
    cfg = soccfg()
    off = ro_prog(cfg, body)
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        on = ro_prog(cfg, body, RO_PHASE_AT_ZERO=True)
    assert not [r for r in caplog.records if 'TIME_ZERO' in r.getMessage() or 'dispatched late' in r.getMessage()]
    # two phrst configs at ticks 28 and 56 (the first legal ticks >= 20, one period apart on the shared port)
    assert wport_words(on, 4)[:2] == [P, 2 * P]
    assert [(r['ro'], r['cycles'], r['on_grid']) for r in on._time_grid.resets] == [(0, P, True), (1, 2 * P, True)]
    # the rest of the program is unchanged: same stamps after them
    assert wport_words(on, 4)[2:] == wport_words(off, 4)
    assert wport_words(on, 0) == wport_words(off, 0)
    # module default
    asm_v2.AUTO_RO_PHASE_AT_ZERO = True
    try:
        assert wport_words(ro_prog(cfg, body), 4) == wport_words(on, 4)
    finally:
        asm_v2.AUTO_RO_PHASE_AT_ZERO = False
