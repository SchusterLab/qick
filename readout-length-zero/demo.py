"""Readout length that rounds to 0 samples is accepted; the buffer then opens a 2**32-sample window.

Usage: python demo.py /path/to/qick/checkout

Runs offline, no stubs: it compiles a real AveragerProgramV2 with the checkout's library against
the ZCU216 tProc v2 configuration shipped in the same checkout
(firmware/testbench/qick_testbench/soccfg.json, readout at 307.2 MHz), with a readout length of
0.001 us (0.3 samples, rounds to 0), and shows the window length that config_bufs() would write
to the buffer's LEN register (QickProgram.config_bufs passes ro_chs[ch]['length'] to
soc.config_avg / config_buf unchanged).

What the firmware does with 0 is read from the RTL, not run here: axis_avg_buffer/src/avg.sv
loads len_r <= LEN_REG - 1 into a 32-bit register (line 191) and leaves AVG_ST only when
cnt == len_r, so the window is 2**32 samples (about 14 s at 307.2 MHz); START_REG does not
abort AVG_ST, so the buffer also stays busy into the next acquisition.
"""
import sys, os, logging

sys.path.insert(0, os.path.join(sys.argv[1], 'qick_lib'))
import qick
from qick import QickConfig
from qick.asm_v2 import AveragerProgramV2

print("qick library:", os.path.dirname(qick.__file__), "version", qick.__version__)
logging.getLogger('qick').setLevel(logging.ERROR)

soccfg = QickConfig(os.path.join(sys.argv[1], 'firmware', 'testbench', 'qick_testbench', 'soccfg.json'))


class ShortRead(AveragerProgramV2):
    def _initialize(self, cfg):
        self.declare_readout(ch=0, length=cfg['length'])
        self.add_readoutconfig(ch=0, name="rc", freq=100)
    def _body(self, cfg):
        self.send_readoutconfig(ch=0, name="rc", t=0)
        self.trigger(ros=[0], t=0.5)


def try_length(us):
    try:
        prog = ShortRead(soccfg, reps=1, final_delay=1.0, cfg={'length': us})
    except RuntimeError as e:
        return None, str(e)
    return prog.ro_chs[0]['length'], None


ok = True
for us in [0.001, 0.0]:
    n, err = try_length(us)
    if err:
        print("length %g us: refused: %s" % (us, err))
    else:
        print("length %g us: accepted; LEN register would be written with %d -> avg.sv window of %d samples (%.1f s at %.1f MHz)"
              % (us, n, (n - 1) % 2**32 + 1, ((n - 1) % 2**32 + 1)/soccfg['readouts'][0]['f_fabric']/1e6, soccfg['readouts'][0]['f_fabric']))
        ok = False
n, err = try_length(0.01)
print("control, length 0.01 us:", "refused (BUG in the check)" if err else "accepted, %d samples" % n)
if err:
    ok = False
print("VERDICT:", "OK - zero-length readouts are refused" if ok else "BUG - a zero-length readout is accepted")
