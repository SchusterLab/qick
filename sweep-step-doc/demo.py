"""A swept frequency step is rounded down to the generator/readout matching grid.

Usage: python demo.py /path/to/qick/checkout

Runs offline, no stubs: it compiles a real AveragerProgramV2 with the checkout's library against
the ZCU216 tProc v2 configuration shipped in the same checkout
(firmware/testbench/qick_testbench/soccfg.json: DAC 9584.64 MS/s, readout 2457.6 MS/s), sweeping a
pulse frequency that is matched to readout 0 (ro_ch=0 on the pulse, gen_ch=0 on the readout config),
and reads back the frequencies actually used with get_pulse_param().

It prints the nominal and the actual step for a few steps, and checks whether the QickSweep1D
docstring tells the user that the step is rounded. This is a documentation item: the rounding is
deliberate (the library truncates steps "to avoid overflow"); the point is that users computing
a phase slope from the nominal step get it wrong.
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
N = 11


class FreqSweep(AveragerProgramV2):
    def _initialize(self, cfg):
        self.declare_gen(ch=0, nqz=2)
        self.declare_readout(ch=0, length=1.0)
        self.add_loop("f", N)
        f = QickSweep1D("f", 6000, 6000 + cfg['step']*(N-1))
        self.add_readoutconfig(ch=0, name="rc", freq=f, gen_ch=0)
        self.add_pulse(ch=0, name="p", ro_ch=0, style="const", freq=f, phase=0, gain=0.5, length=0.5)
    def _body(self, cfg):
        self.send_readoutconfig(ch=0, name="rc", t=0)
        self.pulse(ch=0, name="p", t=0.1)
        self.trigger(ros=[0], t=0.1)


rows = []
for step in [0.010, 0.020, 0.100, 1.0]:
    prog = FreqSweep(soccfg, reps=1, final_delay=1.0, cfg={'step': step})
    f = np.asarray(prog.get_pulse_param("p", "freq", as_array=True))
    actual = np.diff(f).mean()
    rows.append((step, actual))
    print("nominal step %.6f MHz -> actual %.9f MHz (last point %.6f MHz instead of %.6f; %.4g%% short)"
          % (step, actual, f[-1], 6000 + step*(N-1), 100*(1 - actual/step)))

doc = QickSweep1D.__doc__
documented = "rounded" in doc
print("QickSweep1D docstring mentions that the step is rounded:", documented)
print("VERDICT:", "OK (documented)" if documented else "BUG (documentation) - the step is rounded down and the docstring does not say so")
