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
    monkeypatch.setattr(asm_v2, 'DEFAULT_PHASE_REF', None)
    monkeypatch.setattr(asm_v2, '_PHASE_REF_NOTED', True)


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


def test_settings_listed():
    prog = Shot(soccfg(), reps=3, final_delay=1.0, cfg={})
    d = prog.lab_settings()
    pr = d['phase_ref']
    assert pr['t0'] == 28
    assert pr['gens'][1] == {'mode': 't0', 'source': 'library default'}
    assert pr['ros'][1]['mode'] == 't0'
    # the library's resets at T0 are listed as such; readout 1 in slot 1, 28 cycles later
    by = {(r.get('gen'), r.get('ro')): (r['cycles'], r['by']) for r in d['phase_resets']}
    assert by[(1, None)] == (28, 'library (phase_ref t0)')
    assert by[(None, 1)] == (56, 'library (phase_ref t0)')
    comp = d['ro_phase_comp']['ro1']
    assert comp['slot'] == 1 and comp['cycles'] == 28 and isinstance(comp['phase_added'], int) and comp['phase_added']
    # dither plan: gen 1 at half scale needs none, the small flat-top on gen 2 does
    assert d['dither']['plan'][1]['dither'] is False
    assert d['dither']['plan'][2]['dither'] is True and 'below 1024' in d['dither']['plan'][2]['why']
    # flat-top words stamped t + 3k on late-flag firmware
    st = [x for x in d['stamps'] if "'ft'" in x['what']]
    assert st and st[0]['offsets'] == [0, 3, 6]
    # dispatch margins, no late entries with a long final_delay
    dp = d['dispatch']
    assert dp['final_delay'] == 1.0 and dp['needed'] == asm_v2.LATE_LEAD
    assert dp['min_margin_loop_top'] is not None and dp['min_margin_loop_top'] > 0 and not dp['late']
    text = prog.describe()
    for s in ("T0 = 28", "library (phase_ref t0)", "readout phase compensation", "dither plan", "word stamps",
              "smallest margin", "warnings:"):
        assert s in text
    listing = str(prog)
    assert "lab settings:" in listing
    assert "macros added by the library (phase_ref 't0'):" in listing and "phrst_gen1" in listing


def test_free_program_lists_nothing_inserted(monkeypatch):
    monkeypatch.setattr(asm_v2, 'DEFAULT_PHASE_REF', 'free')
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


def test_fallback_and_align_listed():
    class Early(Shot):
        def _body(self, cfg):
            # gen 1 used at t=0, before T0: stays 'free'; reset_phases() on gen 2 makes the shot align to the grid
            self.pulse(ch=1, name='big', t=0)
            self.reset_phases(gens=[2], ros=[])
            self.pulse(ch=2, name='ft', t=0.1)
    prog = Early(soccfg(), reps=2, final_delay=0.33, initial_delay=0.0, cfg={})
    d = prog.lab_settings()
    assert d['phase_ref']['gens'][1]['mode'] == 'free'
    assert d['phase_ref']['gens'][1]['source'].startswith("fallback to 'free'")
    assert any(r['by'] == 'reset_phases()' for r in d['phase_resets'])
    assert d['align'] and all('align=None' in a['by'] for a in d['align'])
    assert any(a['cycles'] > a['from_cycles'] for a in d['align'])
    assert any('stays phase_ref' in w for w in d['warnings'])
    assert 'grid padding' in prog.describe()
