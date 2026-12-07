"""Program for the t0-reset testbench: the board program of 2026-12-07 (gen 0 and the readouts declared
phase_ref='t0', readout configs at 0.5 us, pulse at 1.0, trigger at 2.5, delay_auto(1.0), initial_delay 1.0,
final_delay None), REPS shots. The library adds the phase resets at T0 at the start of the program.

usage: make_prog.py OUTDIR ROS [REPS]     (ROS: comma-separated readouts, e.g. 1,2,0)
Environment T0=<cycles> forces T0 (e.g. T0=28, the value before the fix) to reproduce the late dispatch.
"""
import json, os, sys
from qick import QickConfig
from qick.asm_v2 import AveragerProgramV2

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'fifo_overflow'))
from make_prog import words  # noqa: E402
CFG = os.path.join(HERE, '..', '..', 'board-tests', 'mock', 'soccfg_zc.json')


class Shot(AveragerProgramV2):
    def _initialize(self, cfg):
        self.declare_gen(ch=0, nqz=1, phase_ref='t0')
        for ro in cfg['ros']:
            self.declare_readout(ch=ro, length=1.0, phase_ref='t0')
            self.add_readoutconfig(ch=ro, name='ro%d' % ro, freq=100, gen_ch=0)
        self.add_pulse(ch=0, name='p', style='const', freq=100, phase=0, gain=0.5, length=0.1)

    def _body(self, cfg):
        # readouts share wave port 4: their configs 0.02 us apart (one port entry per 3 cycles)
        for i, ro in enumerate(cfg['ros']):
            self.send_readoutconfig(ch=ro, name='ro%d' % ro, t=0.5 + 0.02*i)
        self.pulse(ch=0, name='p', t=1.0)
        self.trigger(ros=cfg['ros'], t=2.5)
        self.delay_auto(1.0)


def main():
    outdir, ros = sys.argv[1], [int(x) for x in sys.argv[2].split(',')]
    reps = int(sys.argv[3]) if len(sys.argv) > 3 else 3
    with open(CFG) as f:
        soccfg = QickConfig(json.load(f))
    if os.environ.get('T0'):
        Shot.phase_ref_t0 = lambda self, entries=1: int(os.environ['T0'])
    p = Shot(soccfg, reps=reps, final_delay=None, initial_delay=1.0, cfg={'ros': ros})
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, 'prog.mem'), 'w') as f:
        f.write('\n'.join(words(p.binprog['pmem'], 3)) + '\n')
    with open(os.path.join(outdir, 'wave.mem'), 'w') as f:
        f.write('\n'.join(words(p.binprog['wmem'], 6)) + '\n')
    d = p.binprog['dmem']
    with open(os.path.join(outdir, 'dmem.mem'), 'w') as f:
        f.write('\n'.join('%08x' % (int(x) & 0xffffffff) for x in (d if d is not None else [0])) + '\n')
    with open(os.path.join(outdir, 'prog.asm'), 'w') as f:
        f.write(p.asm())


if __name__ == '__main__':
    main()
