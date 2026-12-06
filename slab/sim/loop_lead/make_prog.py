"""Program for the loop-lead testbench: a readout config at T_RO us of the body of an AveragerProgramV2
(then a pulse and a readout trigger at 0.6 us, a 1 us window), the usual end of shot with FINAL_DELAY, REPS shots.

usage: make_prog.py OUTDIR FINAL_DELAY_US T_RO_US [REPS]
"""
import json, os, sys
from qick import QickConfig
from qick.asm_v2 import AveragerProgramV2

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'fifo_overflow'))
from make_prog import words  # noqa: E402
CFG = os.path.join(HERE, '..', '..', 'board-tests', 'mock', 'soccfg_zc.json')


class Shot(AveragerProgramV2):
    RO_PHASE_AT_ZERO = False

    def _initialize(self, cfg):
        self.declare_gen(ch=0, nqz=1)
        self.declare_readout(ch=0, length=1.0)
        self.add_readoutconfig(ch=0, name='ro', freq=100, gen_ch=0)
        self.add_pulse(ch=0, name='p', style='const', freq=100, phase=0, gain=0.5, length=0.1)

    def _body(self, cfg):
        self.send_readoutconfig(ch=0, name='ro', t=cfg['t_ro'])
        self.pulse(ch=0, name='p', t=0.6)
        self.trigger(ros=[0], t=0.6)


def main():
    outdir, fd, tro = sys.argv[1], float(sys.argv[2]), float(sys.argv[3])
    reps = int(sys.argv[4]) if len(sys.argv) > 4 else 4
    with open(CFG) as f:
        soccfg = QickConfig(json.load(f))
    p = Shot(soccfg, reps=reps, final_delay=fd, cfg={'t_ro': tro})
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
