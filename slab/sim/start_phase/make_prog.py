"""Latency-vs-start bench program: BF1's latency program (docs/zc/zc_test.py Lat) with shorter blocks: block k
(k=0..27) at t0_k = (k+2)*112 ticks, pulse on gen 0 at t0_k + k, trigger of readout 0 at t0_k + 60."""
import json, os, sys
from qick import QickConfig
from qick.asm_v2 import AveragerProgramV2
R = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')
sys.path.insert(0, os.path.join(R, 'sim', 'fifo_overflow'))
from make_prog import words  # noqa: E402
CFG = os.path.join(R, 'board-tests', 'mock', 'soccfg_zc.json')


class Lat(AveragerProgramV2):
    def _initialize(self, cfg):
        self.declare_gen(ch=0, nqz=1)
        self.declare_readout(ch=0, length=0.1)
        self.add_pulse(ch=0, name='p', style='const', length=0.02, freq=100, phase=0, gain=0.5)

    def _body(self, cfg):
        for k in range(28):
            t0 = (k + 2) * 112
            self.pulse(ch=0, name='p', t=self.cycles2us(t0 + k))
            self.trigger(ros=[0], t=self.cycles2us(t0 + 60))
        self.delay_auto(0.1)


outdir = sys.argv[1]
with open(CFG) as f:
    soccfg = QickConfig(json.load(f))
p = Lat(soccfg, reps=1, final_delay=None, initial_delay=1.0, cfg={})
os.makedirs(outdir, exist_ok=True)
open(os.path.join(outdir, 'prog.mem'), 'w').write('\n'.join(words(p.binprog['pmem'], 3)) + '\n')
open(os.path.join(outdir, 'wave.mem'), 'w').write('\n'.join(words(p.binprog['wmem'], 6)) + '\n')
d = p.binprog['dmem']
open(os.path.join(outdir, 'dmem.mem'), 'w').write('\n'.join('%08x' % (int(x) & 0xffffffff) for x in (d if d is not None else [0])) + '\n')
open(os.path.join(outdir, 'prog.asm'), 'w').write(p.asm())

