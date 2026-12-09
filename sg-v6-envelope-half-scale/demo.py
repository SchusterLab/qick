"""envelope pulses reach half the amplitude of const pulses.

Usage: python demo.py <path of a qick checkout>

Offline, nothing stubbed, no simulator. From the checkout:
1. reads the product quantization and the gain stage out of axis_signal_gen_v6/src/signal_gen.v and
   axis_sg_int4_v2/src/signal_gen.v, and evaluates them in integer arithmetic for a full-scale
   envelope on a full-scale DDS sample, against the DDS-only path (the arithmetic transcribed from the
   RTL slices, not an RTL simulation);
2. compiles a "const" and an "arb" pulse at the same gain with the library and prints the gain registers;
3. checks whether the add_pulse() docstring says that envelope pulses reach half.
"""
import sys, re, json

q = sys.argv[1]
sys.path.insert(0, q + '/qick_lib')
from qick import QickConfig
from qick.asm_v2 import AveragerProgramV2, QickProgramV2

def sl(x, hi, lo):  # signed bit slice of a two's complement integer
    w = hi - lo + 1
    v = (x >> lo) & ((1 << w) - 1)
    return v - (1 << w) if v >> (w - 1) else v

half_everywhere = True
for gen in ['axis_signal_gen_v6', 'axis_sg_int4_v2']:
    s = open(q + '/firmware/ip/%s/src/signal_gen.v' % gen).read()
    m = re.search(r'assign\s+prod_y_real\[i\]\s*=\s*prod_y_full_real\[i\]\[(\d+):(\d+)\]', s)
    g = re.search(r'\[(\d+)\s*-:\s*16\]', s)
    hi, lo = int(m.group(1)), int(m.group(2))
    ghi = int(g.group(1))
    env = dds = 32767        # full-scale envelope sample, full-scale DDS sample (cos = 1)
    gain = 32766             # gain register at 1.0 (gain_la is signed 16-bit; the library's maxv is 2**15-2)
    prod = sl(dds * env, hi, lo)              # product path, quantized as in the RTL
    out_prod = sl(prod * gain, ghi, ghi - 15)  # gain stage
    out_dds = sl(dds * gain, ghi, ghi - 15)
    ratio = out_prod / out_dds
    print("%-20s product keeps [%d:%d], gain stage keeps [%d -: 16]: full-scale envelope x full-scale DDS at gain 1 -> %d, DDS only -> %d (ratio %.3f)"
          % (gen, hi, lo, ghi, out_prod, out_dds, ratio))
    half_everywhere &= abs(ratio - 0.5) < 0.001

soccfg = QickConfig(json.load(open(q + '/firmware/testbench/qick_testbench/soccfg.json')))
class P(AveragerProgramV2):
    def _initialize(self, cfg):
        self.declare_gen(ch=0, nqz=1)
        self.add_envelope(ch=0, name="flat", idata=[soccfg['gens'][0]['maxv']] * 64)
        self.add_pulse(ch=0, name="c", style="const", freq=100, phase=0, gain=0.5, length=0.1)
        self.add_pulse(ch=0, name="a", style="arb", freq=100, phase=0, gain=0.5, envelope="flat")
    def _body(self, cfg):
        self.pulse(ch=0, name="c", t=0)
        self.pulse(ch=0, name="a", t=0.2)
p = P(soccfg, reps=1, final_delay=1.0)
gainreg = {n: p.waves[p.wave2idx[p.list_pulse_waveforms(n)[0]]].gain.start for n in ['c', 'a']}
print("library, gain 0.5: const gain register %s, arb gain register %s (the same: the halving is in the firmware)"
      % (gainreg['c'], gainreg['a']))

doc = QickProgramV2.add_pulse.__doc__
documented = 'half' in doc.split('gain :')[1].split('phrst :')[0]
print("add_pulse() gain docstring says envelope pulses reach half:", documented)
if not half_everywhere:
    print("VERDICT: FAIL - the RTL slices do not give one half; the premise is wrong")
elif documented:
    print("VERDICT: OK - documented: envelope pulses reach half the amplitude of const pulses (by design)")
else:
    print("VERDICT: BUG (documentation) - envelope pulses reach half the amplitude of const pulses and the gain docstring does not say so")
