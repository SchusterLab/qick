"""pulse gains are truncated toward zero when converted to the gain register.

Usage: python demo.py /path/to/qick/checkout

Runs offline, no stubs: it compiles real AveragerProgramV2 programs with the checkout's library
against the ZCU216 tProc v2 configuration shipped in the same checkout
(firmware/testbench/qick_testbench/soccfg.json, axis_signal_gen_v6, maxv = 32766), and reads
the gain register value back with get_pulse_param().

For each requested gain g (in units of one register step, 1/32766 of full scale) it prints the
register value the library chose. Truncation gives floor(|g|) with the sign of g, so the mean
error is -0.5 step toward zero and a gain of 0.9 step becomes 0 (upstream warns about that case).

Verdicts:
  default (no option set): the register values must be the truncated ones on both upstream and
  the fix, i.e. the fix changes nothing for existing programs.
  ROUND_GAINS = True: upstream ignores the attribute (still truncates) -> BUG (no way to round);
  the fix rounds to the nearest step for fixed gains -> OK. Swept gains keep truncation.
"""
import sys, os, logging
import numpy as np

sys.path.insert(0, os.path.join(sys.argv[1], 'qick_lib'))
import qick
from qick import QickConfig
from qick.asm_v2 import AveragerProgramV2, QickSweep1D

print("qick library:", os.path.dirname(qick.__file__), "version", qick.__version__)
logging.getLogger('qick').setLevel(logging.ERROR)

soccfg = QickConfig(os.path.join(sys.argv[1], 'firmware', 'testbench', 'qick_testbench', 'soccfg.json'))
maxv = soccfg['gens'][0]['maxv']
steps = [0.9, 1.7, 2.5001, 10.6, -3.6, 32765.6]


class Gains(AveragerProgramV2):
    def _initialize(self, cfg):
        self.declare_gen(ch=0, nqz=1)
        for i, g in enumerate(steps):
            self.add_pulse(ch=0, name="p%d" % i, style="const", freq=100, phase=0, gain=g/maxv, length=0.1)
        self.add_loop("sw", 5)
        self.add_pulse(ch=0, name="sweep", style="const", freq=100, phase=0, gain=QickSweep1D("sw", 1.7/maxv, 9.7/maxv), length=0.1)
    def _body(self, cfg):
        for i in range(len(steps)):
            self.pulse(ch=0, name="p%d" % i, t=0.2*i)
        self.pulse(ch=0, name="sweep", t=0.2*len(steps))


class GainsRounded(Gains):
    ROUND_GAINS = True


def regs(cls):
    prog = cls(soccfg, reps=1, final_delay=1.0)
    fixed = [int(round(prog.get_pulse_param("p%d" % i, "gain")*maxv)) for i in range(len(steps))]
    swept = [int(round(x*maxv)) for x in prog.get_pulse_param("sweep", "gain", as_array=True)]
    return fixed, swept


trunc = [int(np.trunc(g)) for g in steps]
rnd = [int(np.round(g)) for g in steps]
d_fixed, d_swept = regs(Gains)
r_fixed, r_swept = regs(GainsRounded)
print("requested (steps):        ", steps)
print("default registers:        ", d_fixed, " swept 1.7..9.7:", d_swept)
print("ROUND_GAINS=True registers:", r_fixed, " swept 1.7..9.7:", r_swept)
ok_default = (d_fixed == trunc)
print("default unchanged (truncation):", "yes" if ok_default else "NO - default behaviour changed")
if not ok_default:
    print("VERDICT: BUG in the fix (default changed)")
elif r_fixed == rnd and r_swept == d_swept:
    print("VERDICT: OK - default truncates as before; ROUND_GAINS=True rounds fixed gains to the nearest step")
else:
    print("VERDICT: BUG - gains are truncated toward zero and there is no way to ask for rounding")
