"""Lab library: explicit settings (ideas tracker: nothing silently changes a program).

QickProgramV2.lab_settings() / describe() list everything the library decided for a compiled program, and
print(prog) includes them. STRICT_DISPATCH turns the late-dispatch warning into an error; the library never
moves an instruction. Configuration: the mock zc image (period 28, late flag, gen 0 sg_b with TIME_ZERO,
three dynamic readouts on tProc wave port 4).
"""
import json
import logging
import os

import pytest

from qick import QickConfig
from qick import asm_v2
from qick.asm_v2 import QickProgramV2, AveragerProgramV2

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = os.path.join(HERE, '..', 'board-tests', 'mock', 'soccfg_zc.json')


def soccfg(period=28, late_flags=True):
    with open(CFG) as f:
        cfg = json.load(f)
    cfg['tprocs'][0]['time_sync_period'] = period
    cfg['tprocs'][0]['late_flags'] = late_flags
    return QickConfig(cfg)


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(asm_v2, 'DEFAULT_PHASE_REF', 'free')


class Shot(AveragerProgramV2):
    def _initialize(self, cfg):
        self.declare_gen(ch=1, nqz=1)
        self.declare_gen(ch=2, nqz=1)
        self.declare_readout(ch=0, length=1.0)
        self.declare_readout(ch=1, length=1.0)
        self.add_readoutconfig(ch=0, name='ro0', freq=100, gen_ch=1)
        self.add_readoutconfig(ch=1, name='ro1', freq=120, gen_ch=2)
        self.add_pulse(ch=1, name='big', style='const', freq=100, phase=0, gain=0.5, length=0.1)
        self.add_gauss(ch=2, name='g', sigma=0.02, length=0.08, even_length=True)
        self.add_pulse(ch=2, name='ft', style='flat_top', envelope='g', freq=50, phase=0, gain=0.01, length=0.2)

    def _body(self, cfg):
        self.send_readoutconfig(ch=0, name='ro0', t=cfg.get('t_ro', 0.2))
        self.send_readoutconfig(ch=1, name='ro1', t=cfg.get('t_ro', 0.2) + 0.02)
        self.pulse(ch=1, name='big', t=0.6)
        self.pulse(ch=2, name='ft', t=0.6)
        self.trigger(ros=[0, 1], t=0.6)


class ShotT0(Shot):
    PHASE_REF = 't0'


def test_settings_listed():
    prog = ShotT0(soccfg(), reps=3, final_delay=1.0, cfg={})
    d = prog.lab_settings()
    pr = d['phase_ref']
    T0 = pr['t0']
    assert T0 % 28 == 0 and T0 >= 84      # first period tick the core reaches in time after the start (slab/sim/t0_reset/)
    assert pr['gens'][1] == {'mode': 't0', 'source': 'PHASE_REF'}
    assert pr['ros'][1]['mode'] == 't0'
    # the library's resets at T0 are listed as such; readout 1 in slot 1, 28 cycles later
    by = {(r.get('gen'), r.get('ro')): (r['cycles'], r['by']) for r in d['phase_resets']}
    assert by[(1, None)] == (T0, 'library (phase_ref t0)')
    assert by[(None, 1)] == (T0 + 28, 'library (phase_ref t0)')
    comp = d['ro_phase_comp']['ro1']
    assert comp['slot'] == 1 and comp['cycles'] == 28 and isinstance(comp['phase_added'], int) and comp['phase_added']
    # the 'auto' plan (opt-in mode): gen 1 at half scale needs none, the small flat-top on gen 2 does;
    # the register state is unknown without a soc or a load
    assert d['dither']['auto_plan'][1]['dither'] is False
    assert d['dither']['auto_plan'][2]['dither'] is True and 'below 1024' in d['dither']['auto_plan'][2]['why']
    assert d['dither']['state'] is None
    # flat-top words stamped t + 3k on late-flag firmware
    st = [x for x in d['stamps'] if "'ft'" in x['what']]
    assert st and st[0]['offsets'] == [0, 3, 6]
    # dispatch margins, no late entries with a long final_delay
    dp = d['dispatch']
    assert dp['final_delay'] == 1.0 and dp['needed'] == asm_v2.LATE_LEAD
    assert dp['min_margin_loop_top'] is not None and dp['min_margin_loop_top'] > 0 and not dp['late']
    text = prog.describe()
    for s in ("T0 = %d" % T0, "library (phase_ref t0)", "readout phase compensation", "dither: not known", "word stamps",
              "smallest margin", "warnings:"):
        assert s in text
    listing = str(prog)
    assert "lab settings:" in listing
    assert "macros added by the library (phase_ref 't0'):" in listing and "phrst_gen1" in listing


def test_free_program_lists_nothing_inserted():
    # the library default ('free'): nothing inserted
    prog = Shot(soccfg(late_flags=False), reps=2, final_delay=1.0, cfg={})
    d = prog.lab_settings()
    assert all(r['by'] != 'library (phase_ref t0)' for r in d['phase_resets'])
    assert not d['ro_phase_comp'] and not d['stamps'] and not d['align']
    assert set(v['source'] for v in d['phase_ref']['gens'].values()) == {'library default'}


def test_late_entry_listed_and_strict(caplog):
    # readout config at t=0 of the shot, final_delay 0: late from the second shot on (B30), a warning by default
    with caplog.at_level(logging.WARNING, logger='qick.asm_v2'):
        prog = Shot(soccfg(), reps=3, final_delay=0.0, cfg={'t_ro': 0.0})
    d = prog.lab_settings()
    dp = d['dispatch']
    assert dp['late'] and dp['strict'] is False
    top = [l for l in dp['leads'] if l['kind'] == 'loop_top' and l['margin'] < 0]
    assert top and all(l['late_est'] and l['late_est'] > 30 for l in top)
    # the warning that was logged is also in the settings
    assert any('dispatched late' in w for w in d['warnings'])
    assert 'predicted late by about' in prog.describe()

    class Strict(Shot):
        STRICT_DISPATCH = True
    with pytest.raises(RuntimeError, match='STRICT_DISPATCH'):
        Strict(soccfg(), reps=3, final_delay=0.0, cfg={'t_ro': 0.0})
    # strict and on time: compiles, and is identical to the non-strict program
    a = Strict(soccfg(), reps=3, final_delay=1.0, cfg={})
    b = Shot(soccfg(), reps=3, final_delay=1.0, cfg={})
    assert a.binprog == b.binprog


def test_module_strict(monkeypatch):
    monkeypatch.setattr(asm_v2, 'STRICT_DISPATCH', True)
    with pytest.raises(RuntimeError, match='dispatched late'):
        Shot(soccfg(), reps=3, final_delay=0.0, cfg={'t_ro': 0.0})


def test_early_t0_refused_and_align_listed():
    class Early(Shot):
        def _body(self, cfg):
            # gen 1 used at t=0, before T0; reset_phases() on gen 2 in the shot needs the grid
            self.pulse(ch=1, name='big', t=0)
            self.reset_phases(gens=[2], ros=[])
            self.pulse(ch=2, name='ft', t=0.1)
    # 't0' asked for gen 1 and used before T0: an error, no fallback
    class EarlyT0(Early):
        PHASE_REF = 't0'
    with pytest.raises(RuntimeError, match="gen 1 has phase_ref 't0'"):
        EarlyT0(soccfg(), reps=2, final_delay=0.33, initial_delay=0.0, align=True, cfg={})
    # the shot has a reset: not padded by default (an error), padded and listed with align=True
    with pytest.raises(RuntimeError, match='align=None pads nothing'):
        Early(soccfg(), reps=2, final_delay=0.33, initial_delay=0.0, cfg={})
    prog = Early(soccfg(), reps=2, final_delay=0.33, initial_delay=0.0, align=True, cfg={})
    d = prog.lab_settings()
    assert d['phase_ref']['gens'][1] == {'mode': 'free', 'source': 'library default'}
    assert any(r['by'] == 'reset_phases()' for r in d['phase_resets'])
    assert d['align'] and all(a['by'] == 'align=True' for a in d['align'])
    assert any(a['cycles'] > a['from_cycles'] for a in d['align'])
    assert 'grid padding' in prog.describe()


def test_dither_state_reported():
    # the state actually in the stage registers, as read from the soc (or recorded at load)
    class Soc:
        _dac_dither_mode = 'rf'
        def dac_dither_state(self):
            return {1: {'dither_bits': 9, 'dither_shape': 'rpdf', 'dither_gate': True, 'offset': 0}, 2: {'dither_bits': 0}}
        def __getitem__(self, k):
            return {'mode': 'rf', 'gens': {}}
        def program_dac_dither(self, plan):
            return None
    prog = Shot(soccfg(), reps=1, final_delay=1.0, cfg={})
    d = prog.lab_settings(Soc())['dither']
    assert d['mode'] == 'rf' and d['state'][1] == {'dither_bits': 9, 'dither_shape': 'rpdf', 'dither_gate': True}
    prog._config_lab(Soc())
    d = prog.lab_settings()['dither']
    assert d['mode'] == 'rf' and d['state'][2] == {'dither_bits': 0}
    assert "gen 1: {'dither_bits': 9" in prog.describe()


def test_weights_say_raw_is_uncorrected():
    # default weights: acquire() corrects, get_raw() does not; lab_settings and describe() say so
    prog = Shot(soccfg(late_flags=False), reps=2, final_delay=1.0, cfg={})
    w = prog.lab_settings()['weights']
    assert set(w) == {0, 1}
    for v in w.values():
        assert v['default_weights'] and v['raw_uncorrected']
        assert v['gain'] == pytest.approx(0.5, abs=1e-4)
    assert "get_raw() and get_decimated() of the soc are uncorrected" in prog.describe()
