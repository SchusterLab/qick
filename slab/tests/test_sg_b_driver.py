"""Off-board tests for the axis_sg_b_v1 driver (QICK II candidate-B generator, lab only).

The block keeps axis_signal_gen_v6's registers and wave word, so the driver is
AxisSignalGen with a different configuration, and a program for a v6 channel must
compile to the same machine code when the channel is axis_sg_b_v1.

The generator driver needs pynq, so these tests give it a stand-in register file.

Run:  .venv/bin/python -m pytest slab/tests
"""
import copy
import json
import os
import sys
import types

import numpy as np
import pytest

import qick  # before the pynq stand-in, so the package imports as on a PC
from qick import QickConfig
from qick.asm_v2 import AveragerProgramV2

HERE = os.path.dirname(os.path.abspath(__file__))
CFG_PATH = os.path.join(HERE, '..', '..', 'firmware', 'testbench', 'qick_testbench', 'soccfg.json')


class _MMIO:
    def __init__(self):
        self.array = np.zeros(16, dtype=np.uint32)


@pytest.fixture
def gen_module(monkeypatch):
    overlay = types.ModuleType('pynq.overlay')

    class DefaultIP:
        def __init__(self, description):
            self.mmio = _MMIO()
    overlay.DefaultIP = DefaultIP
    buffer = types.ModuleType('pynq.buffer')
    buffer.allocate = lambda *a, **k: None
    pynq = types.ModuleType('pynq')
    pynq.overlay, pynq.buffer = overlay, buffer
    for name, mod in (('pynq', pynq), ('pynq.overlay', overlay), ('pynq.buffer', buffer)):
        monkeypatch.setitem(sys.modules, name, mod)
    for name in ('qick.ip', 'qick.drivers.generator'):
        monkeypatch.delitem(sys.modules, name, raising=False)
    import qick.drivers.generator as g
    yield g
    for name in ('qick.ip', 'qick.drivers.generator'):
        sys.modules.pop(name, None)


def _description(**params):
    p = {'N': 12, 'COMPAT_HALF': 1, 'TIME_ZERO': 1}
    p.update(params)
    return {'type': 'xilinx.com:module_ref:axis_sg_b_v1:1.0', 'fullpath': 'axis_sg_b_v1_0',
            'parameters': {k: str(v) for k, v in p.items()}}


def test_binds_module_reference(gen_module):
    assert 'xilinx.com:module_ref:axis_sg_b_v1:1.0' in gen_module.AxisSgB.bindto
    assert issubclass(gen_module.AxisSgB, gen_module.AxisSignalGen)


def test_config(gen_module):
    gen = gen_module.AxisSgB(_description())
    assert gen['type'] == 'axis_sg_b_v1'
    assert gen['maxlen'] == 2**12 * 16
    assert gen['samps_per_clk'] == 16
    assert gen['has_dds'] and gen['b_dds'] == 32 and gen['b_phase'] == 32
    assert gen['complex_env'] and gen['maxv'] == 2**15 - 2
    assert gen['compat_half'] is True and gen['time_zero'] is True
    gen = gen_module.AxisSgB(_description(N=10, COMPAT_HALF=0, TIME_ZERO=0))
    assert gen['maxlen'] == 2**10 * 16
    assert gen['compat_half'] is False and gen['time_zero'] is False


def test_registers_as_v6(gen_module):
    """Envelope load uses START_ADDR_REG (0) and WE_REG (1), as axis_signal_gen_v6."""
    gen = gen_module.AxisSgB(_description())
    assert gen.REGISTERS['start_addr_reg'] == 0 and gen.REGISTERS['we_reg'] == 1
    gen.start_addr_reg = 1234
    gen.we_reg = 1
    assert gen.mmio.array[0] == 1234 and gen.mmio.array[1] == 1


class Prog(AveragerProgramV2):
    def _initialize(self, cfg):
        self.declare_gen(ch=0, nqz=1)
        self.add_gauss(ch=0, name='g', sigma=0.02, length=0.1)
        self.add_pulse(ch=0, name='p', style='arb', envelope='g', freq=321.0, phase=30, gain=0.7)
        self.add_pulse(ch=0, name='c', style='const', freq=100, phase=0, gain=0.5, length=0.1,
                       phrst=1)

    def _body(self, cfg):
        self.pulse(ch=0, name='c', t=0)
        self.pulse(ch=0, name='p', t=0.2)


def _compiled(gen_type):
    with open(CFG_PATH) as f:
        cfg = json.load(f)
    cfg = copy.deepcopy(cfg)
    cfg['gens'][0]['type'] = gen_type
    prog = Prog(QickConfig(cfg), reps=3, final_delay=1.0)
    prog.compile()
    return prog


def test_program_same_as_v6():
    """Same program, v6 channel or B channel: same tProc code, same envelope data."""
    a, b = _compiled('axis_signal_gen_v6'), _compiled('axis_sg_b_v1')
    assert a.binprog == b.binprog
    ea, eb = a.envelopes[0]['envs'], b.envelopes[0]['envs']
    assert ea.keys() == eb.keys() and len(ea) == 1
    for k in ea:
        assert ea[k]['addr'] == eb[k]['addr']
        assert np.array_equal(ea[k]['data'], eb[k]['data'])


def test_tz_free_bit(gen_module):
    """TZ_FREE (register 2, bit 0) selects 'free' on images that have it (TZ_FREE_BIT parameter)."""
    gen = gen_module.AxisSgB(_description(TZ_FREE_BIT=1))
    assert gen['has_tz_free'] is True
    assert gen.mmio.array[2] & 1 == 0          # after init: time-zero load on ('t0')
    gen.set_phase_ref('free')
    assert gen.mmio.array[2] == 1
    gen.set_phase_ref('t0')
    assert gen.mmio.array[2] == 0
    with pytest.raises(ValueError):
        gen.set_phase_ref('zero')
    # older images: no bit, so 't0' is all there is
    old = gen_module.AxisSgB(_description())
    assert old['has_tz_free'] is False
    old.set_phase_ref('t0')
    with pytest.raises(RuntimeError, match='no TZ_FREE bit'):
        old.set_phase_ref('free')
    # built without TIME_ZERO: 'free' only
    nz = gen_module.AxisSgB(_description(TIME_ZERO=0, TZ_FREE_BIT=1))
    nz.set_phase_ref('free')
    with pytest.raises(RuntimeError, match='without TIME_ZERO'):
        nz.set_phase_ref('t0')
