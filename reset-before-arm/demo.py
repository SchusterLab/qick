"""Demo: AcquireMixin.prepare_round() arms the readout buffers before it resets the tProc, so a
readout trigger left high by a stopped tProc v2 program is still high when the buffer is armed.

Usage:  python demo.py /path/to/qick/checkout

Runs offline on a PC. Nothing from the board is needed; only qick.qick_asm is imported (it needs no
pynq). What is stubbed:
  - the QickSoc: FakeSoc records the order of the calls prepare_round() makes (config_avg,
    enable_buf, reload_mem, clear_tproc_counter, prepare_round, start_src) and carries a
    two-line model of the hardware state:
      * tProc v2 trigger output to the readout: left HIGH by the previous (stopped) program;
        clear_tproc_counter() on tProc v2 is a tProc reset (TPROC_CTRL P_RST), which clears the
        trigger outputs (qproc_dispatcher.sv: port_trig_r <= 0 on time_rst) -> LOW;
      * the accumulated buffer (avg.sv) starts capturing when it is enabled and captures at once
        if its trigger input is already high (see the SchusterLab fork's slab/sim/avg_rearm/ for an
        RTL simulation of avg.sv showing this).
  - the program: a namespace holding the attributes prepare_round() reads (acquire_params,
    acc_buf, ro_chs, counter_addr); AbsQickProgram.config_bufs is the real method.
The code exercised is the real AcquireMixin.prepare_round and AbsQickProgram.config_bufs of the
checkout (qick/qick_asm.py). The consequence (a spurious capture) comes from the model above, not
from running firmware.
Prints BUG (exit 1) or OK (exit 0).
"""
import os
import sys
import types

CHECKOUT = os.path.abspath(sys.argv[1])
sys.path.insert(0, os.path.join(CHECKOUT, 'qick_lib'))

import numpy as np  # noqa: E402
import qick  # noqa: E402
print("qick from:", qick.__file__)
assert qick.__file__.startswith(CHECKOUT), "imported the wrong qick"
from qick import qick_asm  # noqa: E402


class FakeSoc:
    TPROC_VERSION = 2

    def __init__(self):
        self.calls = []
        self.trigger_high = True          # left high by the previous, stopped program
        self.spurious = []

    def config_avg(self, ch, **kw):
        self.calls.append('config_avg(%d)' % ch)

    def config_buf(self, ch, **kw):
        self.calls.append('config_buf(%d)' % ch)

    def enable_buf(self, ch, enable_avg=True, enable_buf=True):
        self.calls.append('enable_buf(%d)   <- buffer armed; trigger is %s'
                          % (ch, 'HIGH' if self.trigger_high else 'low'))
        if self.trigger_high:
            self.spurious.append(ch)      # avg.sv captures a window at address 0 at once

    def reload_mem(self):
        self.calls.append('reload_mem()')

    def clear_tproc_counter(self, addr):
        self.calls.append('clear_tproc_counter()   <- tProc v2 reset, trigger outputs cleared')
        self.trigger_high = False

    def prepare_round(self):
        self.calls.append('soc.prepare_round()')

    def start_src(self, src):
        self.calls.append('start_src(%r)' % src)


failures = []
for acq_type in ('accumulated', 'decimated'):
    soc = FakeSoc()
    prog = types.SimpleNamespace(
        acquire_params={'soc': soc, 'type': acq_type, 'start_src': 'internal'},
        acc_buf=[np.zeros((4, 2), dtype=np.int64)],
        ro_chs={0: {'length': 100, 'edge_counting': False, 'high_threshold': 0, 'low_threshold': 0}},
        counter_addr=1)
    prog.config_bufs = types.MethodType(qick_asm.AbsQickProgram.config_bufs, prog)
    qick_asm.AcquireMixin.prepare_round(prog)
    print("\nprepare_round() for %s acquisition, calls in order:" % acq_type)
    for c in soc.calls:
        print("   " + c)
    if soc.spurious:
        print("   -> readout %s armed while its trigger was high: the first window is captured at once,"
              " every later measurement lands one address late" % soc.spurious)
        failures.append("%s: buffer armed before the tProc reset" % acq_type)
    else:
        print("   -> buffer armed after the trigger was cleared: no spurious capture")

print()
if failures:
    print("VERDICT: BUG - " + "; ".join(failures))
    sys.exit(1)
print("VERDICT: OK - the tProc is reset before any readout buffer is armed")
