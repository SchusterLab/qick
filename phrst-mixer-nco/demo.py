"""phrst on a generator that uses the RF-DAC mixer, or on a readout matched to one.

Usage: python demo.py <path of a qick checkout>

Offline. Nothing is stubbed in the library; the program is compiled for real.
The firmware description is upstream's firmware/testbench/qick_testbench/soccfg.json
(standard ZCU216, one generator, an axis_signal_gen_v6, which has no mixer), with a
copy of that generator added as generator 1 and relabelled as an axis_sg_int4_v2 with a mixer. That relabelling is the
only made-up part: it gives the library a mixer generator to compile for; its clock
numbers are the v6 ones, which does not matter for what is checked here.

Checks, for each case: is a warning logged, and do the add_pulse()/add_readoutconfig()
docstrings say that phrst does not reset the mixer NCO.
"""
import sys, json, logging, io, copy

qick_path = sys.argv[1]
sys.path.insert(0, qick_path + '/qick_lib')
from qick import QickConfig
from qick.asm_v2 import AveragerProgramV2, QickProgramV2

cfgdict = json.load(open(qick_path + '/firmware/testbench/qick_testbench/soccfg.json'))
g = copy.deepcopy(cfgdict['gens'][0])
cfgdict['gens'].append(g)
g['type'] = 'axis_sg_int4_v2'
g['has_mixer'] = True
soccfg = QickConfig(cfgdict)

MIXGEN, V6GEN, RO = 1, 0, 0

class Prog(AveragerProgramV2):
    def _initialize(self, cfg):
        self.declare_gen(ch=MIXGEN, nqz=1, mixer_freq=cfg['mixer_freq'])
        self.declare_gen(ch=V6GEN, nqz=1)
        self.declare_readout(ch=RO, length=1.0)
        gen = cfg['gen']
        f = cfg['mixer_freq'] + 100 if gen == MIXGEN else 100
        self.add_pulse(ch=gen, name="p", style="const", freq=f, phase=0, gain=0.5, length=0.5, phrst=cfg['phrst_gen'])
        self.add_readoutconfig(ch=RO, name="ro", freq=f, gen_ch=gen, phrst=cfg['phrst_ro'])
    def _body(self, cfg):
        self.send_readoutconfig(ch=RO, name="ro", t=0)
        self.pulse(ch=cfg['gen'], name="p", t=0.1)
        self.trigger(ros=[RO], t=0.1)

# capture warnings from the qick loggers
buf = io.StringIO()
h = logging.StreamHandler(buf)
h.setLevel(logging.WARNING)
logging.getLogger('qick').addHandler(h)
logging.getLogger('qick').setLevel(logging.WARNING)

def run(name, **cfg):
    buf.seek(0); buf.truncate()
    p = Prog(soccfg, reps=10, final_delay=1.0, cfg=cfg)
    w = [l for l in buf.getvalue().splitlines() if 'phrst' in l]
    print("%-50s phrst warnings: %s" % (name, w if w else "none"))
    return bool(w)

import qick
print("qick library:", qick.__file__)
should = {}   # phrst with a nonzero mixer frequency on the path
should[1] = run('gen with mixer 1000 MHz, phrst on pulse', gen=MIXGEN, mixer_freq=1000, phrst_gen=1, phrst_ro=0)
should[2] = run('readout matched to it, phrst on readout', gen=MIXGEN, mixer_freq=1000, phrst_gen=0, phrst_ro=1)
shouldnot = {}  # must stay silent
shouldnot[1] = run('gen with mixer 1000 MHz, no phrst', gen=MIXGEN, mixer_freq=1000, phrst_gen=0, phrst_ro=0)
shouldnot[2] = run('gen with mixer at 0 MHz, phrst on both', gen=MIXGEN, mixer_freq=0, phrst_gen=1, phrst_ro=1)
shouldnot[3] = run('v6 gen (no mixer), phrst on both', gen=V6GEN, mixer_freq=1000, phrst_gen=1, phrst_ro=1)

doc_gen = 'NCO' in (QickProgramV2.add_pulse.__doc__ or '')
doc_ro = 'NCO' in (QickProgramV2.add_readoutconfig.__doc__ or '')
print("add_pulse docstring mentions the mixer NCO:", doc_gen)
print("add_readoutconfig docstring mentions the mixer NCO:", doc_ro)

warned = all(should.values())
documented = doc_gen and doc_ro
if any(shouldnot.values()):
    print("VERDICT: FAIL - a warning was given where no mixer is involved")
elif not warned and not documented:
    print("VERDICT: BUG - phrst with a mixer on the path compiles silently, and the docstrings do not say the mixer NCO is not reset")
else:
    parts = []
    if warned: parts.append("warned at compile time")
    if documented: parts.append("documented in the docstrings")
    print("VERDICT: OK - " + " and ".join(parts) + "; no warning where no mixer is involved")
