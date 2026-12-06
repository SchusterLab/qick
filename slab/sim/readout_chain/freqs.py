"""Readout frequency registers for slab/sim/readout_chain: for each frequency, compile the board run's recipe
(const pulse on gen 0, readout 0 matched to gen 0, config at 0.5 us, trigger at 2.5 us) and print the generator's
actual frequency and the readout config's frequency register (32 bits, hex).
usage: freqs.py QICK_LIB_DIR SOCCFG_JSON F1,F2,...
"""
import sys, json, numpy as np
sys.path.insert(0, sys.argv[1])
from qick.qick_asm import QickConfig
from qick.asm_v2 import AveragerProgramV2
cfg = QickConfig(json.load(open(sys.argv[2])))
fl = [float(x) for x in sys.argv[3].split(',')]
class P(AveragerProgramV2):
    def _initialize(self, c):
        self.declare_gen(ch=0, nqz=2)
        self.declare_readout(ch=0, length=c['len'])
        self.add_readoutconfig(ch=0, name="ro", freq=c['f'], gen_ch=0)
        self.add_pulse(ch=0, name="p", ro_ch=0, style="const", freq=c['f'], length=8, phase=0, gain=0.03)
    def _body(self, c):
        self.send_readoutconfig(ch=0, name="ro", t=0.5)
        self.pulse(ch=0, name="p", t=1.0)
        self.trigger(ros=[0], t=2.5)
for f in fl:
    p = P(cfg, reps=300, final_delay=1.0, cfg={'f': f, 'len': 6.0})
    w = p.pulses['ro'].waveforms[0]
    fr = w.freq.start if hasattr(w.freq, 'start') else w.freq
    fr = int(fr) & 0xffffffff
    # the frequency the generator actually makes (rounded to the common grid)
    fg = p.reg2freq(p.pulses['p'].waveforms[0].freq.start, gen_ch=0) if hasattr(p, 'reg2freq') else f
    print("%.9f %08x" % (fg, fr))
