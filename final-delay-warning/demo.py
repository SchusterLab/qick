"""with a short final_delay, the first entry of each later shot is scheduled before the tProc can push it.

Usage: python demo.py <path of a qick checkout>

Offline, nothing stubbed: programs are compiled for real against upstream's
firmware/testbench/qick_testbench/soccfg.json (standard ZCU216 tProc v2: 430.08 MHz timing clock;
the file gives f_core = 200 MHz). For each case it prints the compiled end of shot, the slack between
the end-of-shot WAIT time and the next shot's first entry, the number of instructions the core executes in
between (from the compiled program), and the warnings the library logs.

What is certain, from the instruction set alone: a WAIT releases no earlier than its time, and the core executes at
most one instruction per core clock, so an entry with slack < (instructions in between) core clocks is pushed after
its time and is dispatched late. Cases with more slack can still be late (the RTL simulation of the tProc in
an RTL simulation shows lateness up to final_delay 0.1 us); a check that only
claims what is certain cannot see those.
"""
import sys, json, logging, io

qick_path = sys.argv[1]
sys.path.insert(0, qick_path + '/qick_lib')
from qick import QickConfig
from qick.asm_v2 import AveragerProgramV2, QickSweep1D

soccfg = QickConfig(json.load(open(qick_path + '/firmware/testbench/qick_testbench/soccfg.json')))
tp = soccfg['tprocs'][0]
RATIO = tp['f_time'] / tp['f_core']

class Shot(AveragerProgramV2):
    def _initialize(self, cfg):
        self.declare_gen(ch=0, nqz=1)
        self.declare_readout(ch=0, length=1.0)
        self.add_readoutconfig(ch=0, name='ro', freq=100, gen_ch=0)
        self.add_pulse(ch=0, name='p', style='const', freq=100, phase=0, gain=0.5, length=0.1)
        if cfg.get('inner'): self.add_loop("inner", cfg['inner'])
    def _body(self, cfg):
        self.send_readoutconfig(ch=0, name='ro', t=cfg['t_ro'])
        self.pulse(ch=0, name='p', t=0.6)
        self.trigger(ros=[0], t=0.6)

buf = io.StringIO()
h = logging.StreamHandler(buf); h.setLevel(logging.WARNING)
logging.getLogger('qick').addHandler(h); logging.getLogger('qick').setLevel(logging.WARNING)

def slack_and_count(p):
    """From the compiled program: slack (t_clk) of the next shot's first entry after the end-of-shot WAIT,
    and the instructions executed in between (following the loop-back jump)."""
    pl = p.prog_list
    iw = max(i for i, x in enumerate(pl) if x['CMD'] == 'WAIT')
    t_wait = int(pl[iw]['TIME'][1:])
    ref = 0; n = 0; i = iw + 1; label = None
    while True:
        x = pl[i]
        if x['CMD'] == 'TIME': ref += int(x['LIT'][1:])
        if x['CMD'] == 'REG_WR' and x.get('SRC') == 'label': label = x['LABEL']
        if x['CMD'] == 'JUMP':
            n += 1
            i = [k for k, y in enumerate(pl) if y['P_ADDR'] == int(p.labels[label][1:])][0]
            continue
        if x['CMD'] in ('WPORT_WR', 'TRIG') and 'TIME' in x:
            return ref + int(x['TIME'][1:]) - t_wait, n
        n += 1; i += 1

def run(name, fd, t_ro=0.0, inner=None, sim=None, fw=0):
    buf.seek(0); buf.truncate()
    p = Shot(soccfg, reps=4, final_delay=fd, final_wait=fw, cfg={'t_ro': t_ro, 'inner': inner})
    w = [l for l in buf.getvalue().splitlines() if 'WAIT' in l]
    s, n = slack_and_count(p)
    certain = s < n * RATIO
    print("%-40s slack %4d t_clk, %d instructions (>= %.1f t_clk): %-16s | RTL sim: %-28s | library: %s"
          % (name, s, n, n * RATIO, "certainly late" if certain else "not certain", sim or "not simulated",
             ("WARNING: " + w[0]) if w else "no warning"))
    return certain, bool(w)

import qick
print("qick library:", qick.__file__, "version", qick.__version__)
print("f_time %.2f MHz, f_core %.2f MHz: %.2f t_clk per instruction at least" % (tp['f_time'], tp['f_core'], RATIO))
print()
cases = [
    ("final_delay 0", dict(fd=0.0, sim="43-47 t_clk late, shots 2-4")),
    ("final_delay 0.02 us", dict(fd=0.02)),
    ("final_delay 0.05 us", dict(fd=0.05, sim="19-26 t_clk late, shots 2-4")),
    ("final_delay 0.1 us", dict(fd=0.1, sim="4 t_clk late in shot 2 only")),
    ("final_delay 1 us", dict(fd=1.0, sim="on time")),
    ("final_delay 0, entry at 0.5 us", dict(fd=0.0, t_ro=0.5, sim="on time")),
    ("final_delay 0, inner loop of 3", dict(fd=0.0, inner=3)),
    ("final_delay 0.2, final_wait 0.2", dict(fd=0.2, fw=0.2)),
]
res = [(name, run(name, **kw)) for name, kw in cases]

# a program the check must leave alone: final_delay swept (TIME from a register), so nothing is certain
buf.seek(0); buf.truncate()
p = Shot(soccfg, reps=4, final_delay=QickSweep1D("reps", 0.0, 1.0), cfg={'t_ro': 0.0, 'inner': None})
print("%-40s library: %s" % ("final_delay swept 0 to 1 us", "no warning" if 'WAIT' not in buf.getvalue() else buf.getvalue().strip()))

missed = [n for n, (c, w) in res if c and not w]
false = [n for n, (c, w) in res if w and not c]
print()
if false:
    print("VERDICT: FAIL - warning where lateness is not certain:", false)
elif missed:
    print("VERDICT: BUG - entries certainly pushed after their time compile without a warning:", missed)
else:
    print("VERDICT: OK - every certainly-late case warns, nothing else does (cases late only in simulation, e.g. 0.05 and 0.1 us, are not claimed)")
