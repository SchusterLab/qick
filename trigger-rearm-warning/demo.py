"""A readout trigger that comes too soon after the previous window is accepted silently.

Usage: python demo.py /path/to/qick/checkout

Runs offline, no stubs: it compiles a real AveragerProgramV2 with the checkout's library against
the ZCU216 tProc v2 configuration shipped in the same checkout
(firmware/testbench/qick_testbench/soccfg.json: axis_dyn_readout_v1 + axis_avg_buffer at 307.2 MHz).

The program triggers readout 0 twice per shot: a window of L = 10 readout cycles, then a second
trigger 2 readout cycles after the first window's end. The accumulated buffer (axis_avg_buffer,
avg.sv) leaves its window through QOUT_ST, WRITE_MEM_ST and WAIT_TRIGGER_ST before TRIGGER_ST can
see a new trigger, so a trigger in that gap is ignored with no flag; that window has no entry and
every later result shifts by one. The firmware behaviour is from reading avg.sv and from an RTL
simulation of the buffer (not part of this demo). What the demo shows is the library side: upstream
compiles the program without a word; the fix logs a warning. A control with a gap of 8 cycles must
compile silently on both.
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
f_ro = soccfg['readouts'][0]['f_fabric']
L = 10


class TwoReads(AveragerProgramV2):
    def _initialize(self, cfg):
        self.declare_readout(ch=0, length=L/f_ro)
        self.add_readoutconfig(ch=0, name="rc", freq=100)
    def _body(self, cfg):
        self.send_readoutconfig(ch=0, name="rc", t=0)
        self.trigger(ros=[0], t=0.5)
        self.trigger(ros=[0], t=0.5 + (L + cfg['gap'])/f_ro)


def compile_with_gap(gap):
    h.msgs.clear()
    TwoReads(soccfg, reps=1, final_delay=1.0, cfg={'gap': gap})
    return [m for m in h.msgs if 'eadout' in m and 'version mismatch' not in m]


bad = compile_with_gap(2)
ctl = compile_with_gap(8)
print("gap of 2 readout cycles after a %d-cycle window:" % L, bad if bad else "no warning")
print("control, gap of 8 readout cycles:", ctl if ctl else "no warning")
if ctl:
    print("VERDICT: BUG in the check (control warned)")
elif bad:
    print("VERDICT: OK - the library warns about the trigger the buffer may ignore")
else:
    print("VERDICT: BUG - the library accepts a trigger the buffer will ignore, silently")
