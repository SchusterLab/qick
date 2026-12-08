"""A readout configuration sent while that readout's window is open is accepted silently.

Usage: python demo.py /path/to/qick/checkout

Runs offline, no stubs: it compiles real AveragerProgramV2 programs with the checkout's library
against the ZCU216 tProc v2 configuration shipped in the same checkout
(firmware/testbench/qick_testbench/soccfg.json: axis_dyn_readout_v1, tProc-configured).

The program opens a 1 us window on readout 0 at t = 0.5 us and sends a second readout
configuration (another frequency) at t = 1.0 us, in the middle of the window. axis_dyn_readout_v1
pops a configuration from its queue and applies it to the DDS whatever the buffer is doing
(read from ctrl_dyn_ro_v1.sv), so the second half of the window is measured at the new frequency.
The firmware side is read from the RTL, not run here. What the demo shows is the library side:
upstream compiles the program without a word; the fix logs a warning. Controls (config after the
window, config before the window but written after the trigger in program order) must compile
silently on both.
"""
import sys, os, logging

sys.path.insert(0, os.path.join(sys.argv[1], 'qick_lib'))
import qick
from qick import QickConfig
from qick.asm_v2 import AveragerProgramV2

print("qick library:", os.path.dirname(qick.__file__), "version", qick.__version__)


class Collect(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.msgs = []
    def emit(self, record):
        self.msgs.append(record.getMessage())

h = Collect()
logging.getLogger('qick').addHandler(h)
logging.getLogger('qick').propagate = False

soccfg = QickConfig(os.path.join(sys.argv[1], 'firmware', 'testbench', 'qick_testbench', 'soccfg.json'))


class Reconfig(AveragerProgramV2):
    def _initialize(self, cfg):
        self.declare_readout(ch=0, length=1.0)
        self.add_readoutconfig(ch=0, name="rc_a", freq=100)
        self.add_readoutconfig(ch=0, name="rc_b", freq=200)
    def _body(self, cfg):
        self.send_readoutconfig(ch=0, name="rc_a", t=0)
        self.trigger(ros=[0], t=0.5)
        self.send_readoutconfig(ch=0, name="rc_b", t=cfg['t_b'])


def compile_with(t_b):
    h.msgs.clear()
    Reconfig(soccfg, reps=1, final_delay=1.0, cfg={'t_b': t_b})
    return [m for m in h.msgs if 'version mismatch' not in m]


bad = compile_with(1.0)
ctl1 = compile_with(1.6)
ctl2 = compile_with(0.2)
print("config at 1.0 us, inside the window 0.5-1.5 us:", bad if bad else "no warning")
print("control, config at 1.6 us (after the window):", ctl1 if ctl1 else "no warning")
print("control, config at 0.2 us (before the window):", ctl2 if ctl2 else "no warning")
if ctl1 or ctl2:
    print("VERDICT: BUG in the check (a control warned)")
elif bad:
    print("VERDICT: OK - the library warns about the configuration inside the window")
else:
    print("VERDICT: BUG - the library accepts a configuration inside an open window, silently")
