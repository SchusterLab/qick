"""With a short final_delay, the first timed entry of every shot after the first is scheduled
at (or before) the moment the tProc is released from the end-of-shot WAIT, so it is pushed late.

Usage: python demo.py /path/to/qick/checkout

Runs offline, no stubs: it compiles a real AveragerProgramV2 with the checkout's library against
the ZCU216 tProc v2 configuration shipped in the same checkout
(firmware/testbench/qick_testbench/soccfg.json), and reads the generated assembly (prog.asm()).

From the assembly alone it finds, for the loop body's first timed instruction (a readout config
and a pulse at t=0):
  - the time the end-of-shot WAIT releases the core, relative to the shot's reference time;
  - the reference-time increment (TIME inc_ref) that ends the shot;
  - the instructions the core must execute between the WAIT and that timed instruction.
The entry's time in the next shot, measured from the WAIT release, is inc_ref - wait. The core
executes at most one instruction per core clock (f_time/f_core timing clocks), so if that slack is
less than (instructions in between) x (f_time/f_core), the entry is certainly reached after its
time. The dispatcher needs some further lead on top of that; how late the entry then leaves was
measured in RTL simulation and in upstream's QickEmu emulator, not in this demo.

This is a documentation fix: the verdict on the fixed library is about whether the final_delay
docstring warns of it; the program itself compiles the same.
"""
import sys, os, re, logging

sys.path.insert(0, os.path.join(sys.argv[1], 'qick_lib'))
import qick
from qick import QickConfig
from qick.asm_v2 import AveragerProgramV2

print("qick library:", os.path.dirname(qick.__file__), "version", qick.__version__)
logging.getLogger('qick').setLevel(logging.ERROR)

soccfg = QickConfig(os.path.join(sys.argv[1], 'firmware', 'testbench', 'qick_testbench', 'soccfg.json'))
tp = soccfg['tprocs'][0]
ratio = tp['f_time']/tp['f_core']


class Shot(AveragerProgramV2):
    def _initialize(self, cfg):
        self.declare_gen(ch=0, nqz=1)
        self.declare_readout(ch=0, length=1.0)
        self.add_readoutconfig(ch=0, name="rc", freq=100)
        self.add_pulse(ch=0, name="p", style="const", freq=100, phase=0, gain=0.5, length=0.2)
    def _body(self, cfg):
        self.send_readoutconfig(ch=0, name="rc", t=0)
        self.pulse(ch=0, name="p", t=0)
        self.trigger(ros=[0], t=0.3)


def analyse(final_delay):
    lines = [l.strip() for l in Shot(soccfg, reps=4, final_delay=final_delay).asm().splitlines() if l.strip()]
    top = lines.index('reps:')
    first = next(i for i in range(top, len(lines)) if re.search(r'@(\d+)', lines[i]) and not lines[i].startswith('WAIT'))
    t_first = int(re.search(r'@(\d+)', lines[first]).group(1))
    iw = next(i for i in range(top, len(lines)) if lines[i].startswith('WAIT'))
    t_wait = int(re.search(r'@(\d+)', lines[iw]).group(1))
    inc = int(re.search(r'TIME #(\d+) inc_ref', lines[iw+1]).group(1))
    # instructions from the WAIT to the jump back, then from the loop top to the first timed one
    jump = next(i for i in range(iw, len(lines)) if lines[i].startswith('JUMP') and '-if(' in lines[i])
    n_between = (jump - iw) + (first - top - 1)
    slack = inc + t_first - t_wait
    return slack, n_between, lines[first]


late_any = False
for fd in [0, 0.05, 0.1, 0.2, 1.0]:
    slack, n, inst = analyse(fd)
    need = n*ratio
    certainly_late = slack < need
    late_any |= certainly_late and fd == 0
    print("final_delay %.2f us: first entry of the next shot ('%s') is %d t_clk after the WAIT release; "
          "the core must first execute %d instructions (>= %.1f t_clk) -> %s"
          % (fd, inst, slack, n, need, "certainly pushed after its time" if certainly_late else "not certainly late from this count alone"))

doc = AveragerProgramV2.__doc__
warned = "played late" in doc
print("final_delay docstring warns about late entries:", warned)
if not late_any:
    print("VERDICT: no late entry found (unexpected)")
elif warned:
    print("VERDICT: OK (documented) - the entry is still late with final_delay=0, and the docstring now says so")
else:
    print("VERDICT: BUG - with final_delay=0 the next shot's first entry is scheduled before the core can reach it, and the docstring says 0 will be fine for simple programs")
