"""Lab library: selectable phase reference per channel ('free' or 't0'), answering ideas tracker F12.

Configuration: the mock zc image (slab/board-tests/mock/soccfg_zc.json): time-sync period 28, gen 0 axis_sg_b_v1
(TIME_ZERO), gens 1-3 axis_signal_gen_v6, three dynamic readouts on tProc wave port 4 (DDS at 2457.6 MHz, tProc
time at 430.08 MHz, so one period is 160 DDS samples).

- 'free' is the library default on every firmware (ideas tracker F13): no resets, no compensation, the program
  byte-identical to PHASE_REF='free'. 't0' only where written: declare_gen/declare_readout(phase_ref='t0'), PHASE_REF
  on the class, or qick.asm_v2.DEFAULT_PHASE_REF set by the user (these tests set it).
- 't0': a phase reset at T0 on every such generator and tProc-configured readout the program doesn't
  reset itself; readouts sharing port 4 in slots 28 cycles apart; the rest of the program unchanged. T0 is the first
  period tick at which the core, after the program start (measured in xsim, slab/sim/t0_reset/), can push all the
  library's resets on time: 84 cycles for up to 2 't0' channels, 112 for 3 to 6.
- The k-th readout on the port gets +freqreg * 160k on the phase of every one of its configs (swept frequencies too).
- A 't0' channel used before T0 is an error (no fallback to 'free').
"""
import json
import logging
import os

import pytest

from qick import QickConfig
from qick import asm_v2
from qick.asm_v2 import QickProgramV2, AveragerProgramV2, QickRawParam

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = os.path.join(HERE, '..', 'board-tests', 'mock', 'soccfg_zc.json')
P = 28
T0_2 = 84    # T0 with up to two 't0' channels
T0_4 = 112   # T0 with three to six
M = 160   # DDS samples per period (2457.6 / 430.08 * 28)


def soccfg(period=P):
    with open(CFG) as f:
        cfg = json.load(f)
    cfg['tprocs'][0]['time_sync_period'] = period
    return QickConfig(cfg)


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    # these tests are about 't0', so they ask for it as a user would, through the module default
    monkeypatch.setattr(asm_v2, 'DEFAULT_PHASE_REF', 't0')


def words(prog, port):
    return [(int(i['TIME'].lstrip('@')), i['ADDR']) for i in prog.prog_list
            if i.get('CMD') == 'WPORT_WR' and i.get('DST') == str(port) and 'TIME' in i]


def times(prog, port):
    return [t for t, _ in words(prog, port)]


def make(cfg, body=None, gens=(0, 1), ros=(0, 1), gen_ref=None, ro_ref=None, freq=100, cls=QickProgramV2, **attrs):
    prog = cls(cfg)
    for k, v in attrs.items():
        setattr(prog, k, v)
    for ch in gens:
        prog.declare_gen(ch=ch, nqz=1, phase_ref=(gen_ref or {}).get(ch))
        prog.add_pulse(ch=ch, name='p%d' % ch, style='const', freq=100, phase=0, gain=0.5, length=0.1)
    for ch in ros:
        prog.declare_readout(ch=ch, length=0.5, phase_ref=(ro_ref or {}).get(ch))
        prog.add_readoutconfig(ch=ch, name='ro%d' % ch, freq=freq, gen_ch=gens[0], phase=10)
    if body is None:
        def body(p):
            p.delay(0.5)
            for ch in ros:
                p.send_readoutconfig(ch=ch, name='ro%d' % ch, t=0.1*ch)
            for ch in gens:
                p.pulse(ch=ch, name='p%d' % ch, t=0)
    body(prog)
    prog.end()
    prog.compile()
    return prog


def wave(prog, pulse):
    return prog._get_wave(prog.pulses[pulse].get_wavenames()[0])


def val(x):
    return int(x.start if isinstance(x, QickRawParam) else x) % 2**32


def test_default_t0_resets_at_T0():
    cfg = soccfg()
    prog = make(cfg)
    refs = prog.phase_refs()
    assert refs == {'gens': {0: 't0', 1: 't0'}, 'ros': {0: 't0', 1: 't0'}, 't0': T0_4}
    # one reset per generator at T0, readouts in slots on port 4
    assert times(prog, 0)[0] == T0_4 and times(prog, 1)[0] == T0_4
    assert times(prog, 4)[:2] == [T0_4, T0_4 + P]
    assert [(r.get('gen', r.get('ro')), r['cycles'], r['on_grid']) for r in prog._time_grid.resets] == \
        [(0, T0_4, True), (1, T0_4, True), (0, T0_4, True), (1, T0_4 + P, True)]
    # the rest of the program is where it was with 'free'
    free = make(cfg, PHASE_REF='free')
    assert not free._time_grid.resets
    assert times(prog, 4)[2:] == times(free, 4)
    assert times(prog, 0)[1:] == times(free, 0) and times(prog, 1)[1:] == times(free, 1)


def test_readout_slot_phase_compensation():
    cfg = soccfg()
    prog = make(cfg)
    free = make(cfg, PHASE_REF='free')
    for name in ('ro0', 'ro0_phrst'):
        assert val(wave(prog, name).phase) == val(wave(free, 'ro0').phase)
    # readout 1 is reset one period (160 DDS samples) after T0: its configs carry that much more phase
    want = (val(wave(free, 'ro1').phase) + val(wave(free, 'ro1').freq)*M) % 2**32
    assert val(wave(prog, 'ro1').phase) == want
    assert val(wave(prog, 'ro1_phrst').phase) == want


def test_swept_frequency_compensation():
    cfg = soccfg()

    class Sweep(AveragerProgramV2):
        def _initialize(self, c):
            self.declare_gen(ch=0, nqz=1)
            self.declare_readout(ch=0, length=0.5)
            self.declare_readout(ch=1, length=0.5)
            self.add_loop('f', 5)
            self.add_readoutconfig(ch=0, name='ro0', freq=100, gen_ch=0)
            self.add_readoutconfig(ch=1, name='ro1', freq=asm_v2.QickSweep1D('f', 100, 120), gen_ch=0, phase=10)

        def _body(self, c):
            self.send_readoutconfig(ch=0, name='ro0', t=0)
            self.send_readoutconfig(ch=1, name='ro1', t=0.1)
            self.trigger(ros=[0, 1], t=0.2)

    prog = Sweep(cfg, reps=1, final_delay=1.0)
    w = wave(prog, 'ro1')
    assert isinstance(w.phase, QickRawParam) and w.phase.par == 'phase'
    fstep, pstep = w.freq.steps['f']['step'], w.phase.steps['f']['step']
    assert pstep == M*fstep and fstep != 0
    assert (w.phase.start - M*w.freq.start) % 2**32 == prog.deg2reg(10, gen_ch=None, ro_ch=1) % 2**32


def test_library_default_is_free(monkeypatch):
    # the library's own default is 'free' on every firmware (ideas tracker F13): no resets, no compensation,
    # the program word for word the same as with PHASE_REF='free', with or without a period
    monkeypatch.setattr(asm_v2, 'DEFAULT_PHASE_REF', 'free')
    for period in (0, P):
        cfg = soccfg(period=period)
        a = make(cfg)
        b = make(cfg, PHASE_REF='free')
        assert a.phase_refs()['gens'] == {0: 'free', 1: 'free'} and a.phase_refs()['ros'] == {0: 'free', 1: 'free'}
        assert not a._time_grid.resets and not a.lab_settings()['ro_phase_comp']
        assert a.dump_prog() == b.dump_prog()
    # a channel or the class can still ask for 't0'
    assert make(cfg, gen_ref={1: 't0'}).phase_refs()['gens'] == {0: 'free', 1: 't0'}
    assert make(cfg, PHASE_REF='t0').phase_refs()['gens'] == {0: 't0', 1: 't0'}


def test_t0_without_period_warns(caplog):
    cfg = soccfg(period=0)
    with caplog.at_level(logging.WARNING):
        prog = make(cfg, PHASE_REF='t0')
    assert any('without a time-sync period' in r.getMessage() for r in caplog.records)
    # T0 is the start model unrounded (2*(31 + 3*3) + 10 t_clk), readout slots PORT_GAP apart
    assert times(prog, 4)[:2] == [90, 93]


def test_channel_used_before_T0(caplog):
    cfg = soccfg()

    def body(p):
        p.pulse(ch=1, name='p1', t=0)
        p.delay(0.5)
        p.send_readoutconfig(ch=0, name='ro0', t=0)
    # 't0' (here from the module default) on a channel used before T0: refused, no fallback to 'free'
    with pytest.raises(RuntimeError, match="gen 1 has phase_ref 't0', but the program sends it"):
        make(cfg, body=body)
    # the same with the channel declared 'free': compiles, gen 1 gets no reset, gen 0 does
    prog = make(cfg, body=body, gen_ref={1: 'free'})
    assert times(prog, 1) == [0]
    assert times(prog, 0) == [T0_2]


def test_program_resets_itself():
    cfg = soccfg()

    def body(p):
        p.delay(0.5)
        p.reset_phases(gens=[1], ros=[1])
        p.send_readoutconfig(ch=0, name='ro0', t=0)
        p.pulse(ch=1, name='p1', t=0)
    prog = make(cfg, body=body)
    # gen 1 and readout 1 are reset by the program, not at T0; gen 0 and readout 0 at T0
    assert [t for t in times(prog, 1) if t == T0_4] == []
    assert times(prog, 0)[0] == T0_4
    assert times(prog, 4)[0] == T0_4
    # readout 1 keeps its slot (one period after the requested time) in reset_phases()
    ro1 = [r for r in prog._time_grid.resets if r.get('ro') == 1]
    gen1 = [r for r in prog._time_grid.resets if r.get('gen') == 1]
    assert ro1[0]['cycles'] - gen1[0]['cycles'] == P


def test_explicit_refusals():
    cfg = soccfg()
    with pytest.raises(RuntimeError, match="phase_ref must be"):
        make(cfg, gen_ref={1: 'zero'})


def test_no_session_note(caplog):
    # 't0' is only ever explicit now, so there is no once-per-session note
    cfg = soccfg()
    with caplog.at_level(logging.WARNING):
        make(cfg)
    assert not [r for r in caplog.records if 'shown once' in r.getMessage()]


def test_ro_phase_at_zero_alias():
    cfg = soccfg()
    a = make(cfg, PHASE_REF='t0')
    asm_v2.DEFAULT_PHASE_REF = 'free'
    try:
        b = make(cfg, RO_PHASE_AT_ZERO=True)
    finally:
        asm_v2.DEFAULT_PHASE_REF = 't0'
    assert a.dump_prog() == b.dump_prog()


def test_averager_timeline_unchanged():
    # the resets don't count for delay_auto(): initial_delay ends where it did
    cfg = soccfg()

    class Shot(AveragerProgramV2):
        def _initialize(self, c):
            self.declare_gen(ch=1, nqz=1)
            self.add_pulse(ch=1, name='p', style='const', freq=100, phase=0, gain=0.5, length=0.1)

        def _body(self, c):
            self.pulse(ch=1, name='p', t=0)
    a = Shot(cfg, reps=2, final_delay=1.0)
    b = Shot(cfg, reps=2, final_delay=1.0)
    b_free = type('F', (Shot,), {'PHASE_REF': 'free'})(cfg, reps=2, final_delay=1.0)
    assert times(a, 1)[0] == T0_2
    assert times(a, 1)[1:] == times(b_free, 1)
    assert a.dump_prog() == b.dump_prog()


def test_sgb_tz_free_written_at_load():
    # an sg_b image with the TZ_FREE bit gets the program's mode when the program is loaded
    with open(CFG) as f:
        c = json.load(f)
    c['gens'][0]['has_tz_free'] = True
    cfg = QickConfig(c)
    calls = []

    class Soc:
        def set_gen_phase_refs(self, refs):
            calls.append(refs)
    make(cfg, PHASE_REF='free')._config_lab(Soc())
    make(cfg)._config_lab(Soc())
    assert calls == [{0: 'free'}, {0: 't0'}]
    # images without the bit: nothing written
    calls.clear()
    make(soccfg())._config_lab(Soc())
    assert calls == []
