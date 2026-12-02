"""Play the same envelope and wave words through axis_signal_gen_v6 and axis_sg_b_v1 (xsim)
and compare the DAC streams.  Usage: [GEN_PIPE="PIPE_IN=1 ..."] run_compare.py WORKDIR [COMPAT_HALF [TZ]]
The Xilinx DDS core of v6 is replaced by dds_compiler_0_model.sv (ideal sin/cos, rounded),
so differences in the carrier's last bit are B's table error, not v6's."""
import os, sys, subprocess
import numpy as np

here = os.path.dirname(os.path.abspath(__file__))
repo = os.path.normpath(f"{here}/../../../..")
work = sys.argv[1]; half = int(sys.argv[2]) if len(sys.argv) > 2 else 1
tz = int(sys.argv[3]) if len(sys.argv) > 3 else 0
os.makedirs(work, exist_ok=True)
fw = f"{repo}/firmware"
v6 = f"{fw}/ip/axis_signal_gen_v6/src"; bsrc = f"{fw}/ip/axis_sg_b_v1/src"
vhdl = [f"{v6}/synchronizer_n.vhd", f"{v6}/axi_slv_sg_v6.vhd", f"{v6}/data_writer.vhd"]
vlog = [f"{fw}/hdl/bram_dp_xpm.sv", f"{fw}/hdl/fifo_xpm.sv", f"{fw}/hdl/fifo_dc_axi_xpm.sv", f"{v6}/latency_reg.v", f"{v6}/ctrl_sg_v6.sv",
        f"{v6}/signal_gen.v", f"{v6}/signal_gen_top.v", f"{v6}/axis_signal_gen_v6.v",
        f"{here}/dds_compiler_0_model.sv", f"{bsrc}/cand_gen_pkg.sv", f"{bsrc}/cand_gen_core.sv",
        f"{bsrc}/sg_b_top.sv", f"{bsrc}/sg_b_envmem.sv", f"{bsrc}/axis_sg_b_v1.v", f"{here}/tb_v6_vs_b.sv"]
for p in vhdl + vlog:
    subprocess.run(["cp", p, work], check=True)
# Verilog copies without a `timescale get one. (--override_timeunit instead breaks the XPM
# asynchronous FIFO model: its wr_rst_busy never falls.)
for p in vlog:
    q = os.path.join(work, os.path.basename(p)); t = open(q).read()
    if "`timescale" not in t:
        open(q, "w").write("`timescale 1ns/1ps\n" + t)

# ---------------------------------------------------------------- stimulus
NS = 1024                                   # envelope samples (64 words)
k = np.arange(NS)
I = np.round(28000 * np.exp(-0.5 * ((k % 256 - 128) / 40.0) ** 2) * np.cos(k / 37.0)).astype(int)
Q = np.round(20000 * np.exp(-0.5 * ((k % 256 - 128) / 40.0) ** 2) * np.sin(k / 23.0)).astype(int)
with open(f"{work}/env.hex", "w") as f:
    for i, q in zip(I, Q):
        f.write(f"{((q & 0xffff) << 16) | (i & 0xffff):08x}\n")

def word(freq, phase, addr, gain, nsamp, outsel=0, mode=0, stdysel=0, phrst=0):
    return (freq | phase << 32 | addr << 64 | (gain & 0xffff) << 96 | nsamp << 128 |
            outsel << 144 | mode << 146 | stdysel << 147 | phrst << 148)
f1, f2 = 0x0C49BA5E, 0x2A3D70A4            # about 0.048 and 0.165 of the sample rate
W = [  # (cycle pushed, word)
    (20, word(f1, 0x00000000, 0, 30000, 10, phrst=1)),
    (21, word(f2, 0x40000000, 10, 32767, 2)),
    (22, word(f1, 0x12345678, 12, -20000, 7)),
    (23, word(f2, 0, 0, 20000, 5, outsel=1)),
    (24, word(0, 0, 20, 25000, 3, outsel=2)),
    (25, word(f1, 0, 0, 32767, 2, outsel=3)),
    (26, word(f2, 0x80000000, 30, 30000, 4, stdysel=0)),   # idle afterwards: last value
    (120, word(f1, 0x20000000, 5, 30000, 6, stdysel=1)),   # idle afterwards: zero
    (200, word(f2, 0, 40, 30000, 3, mode=1)),              # periodic until the next word
    (260, word(f1, 0, 0, 30000, 8, phrst=1, stdysel=1)),
    (400, word(f2, 0x1000000, 0, 32767, 64, stdysel=1)),
]
with open(f"{work}/waves.hex", "w") as f:
    for c, w in W:
        f.write(f"{c:08x} {w:040x}\n")

# B's pipeline options from the environment, as check_rtl.py: GEN_PIPE="PIPE_IN=1 PIPE_DSP=3"
PIPEG = " ".join(f"-generic_top {kv}" for kv in os.environ.get("GEN_PIPE", "").split())
cmd = (("set -e; cd %s; xvhdl %s > xvhdl.log; xvlog -sv %s > xvlog.log; "
        "xelab -debug off -L xpm -L unisims_ver -generic_top COMPAT_HALF=%d -generic_top TZ=%d " + PIPEG + " tb_v6_vs_b glbl -s tb "
        "> xelab.log; xsim tb -R > xsim.log")
       % (work, " ".join(os.path.basename(p) for p in vhdl),
          " ".join(os.path.basename(p) for p in vlog) + " $XILINX_VIVADO/data/verilog/src/glbl.v", half, tz))
subprocess.run(["/opt/xilinx/vivado-shell", "bash", "-c", cmd], check=True)

# ---------------------------------------------------------------- compare
def lanes(h):
    if "x" in h.lower() or "z" in h.lower():
        return None
    v = int(h, 16)
    a = np.array([(v >> (16 * j)) & 0xffff for j in range(16)])
    return np.where(a >= 32768, a - 65536, a)
A, B, VA, VB = [], [], [], []
for line in open(f"{work}/dout.hex"):
    n, da, ta, db, tb = line.split()
    la, lb = lanes(da), lanes(db)
    A.append(la if la is not None else np.zeros(16, int)); B.append(lb if lb is not None else np.zeros(16, int))
A = np.array(A); B = np.array(B)
first = lambda X: int(np.argmax(np.any(X != 0, axis=1)))
fa, fb = first(A), first(B)
print(f"first nonzero output word: v6 cycle {fa}, B cycle {fb} (B - v6 = {fb - fa} cycles)")
best = None
for d in range(-40, 41):
    a = A[max(0, -d):len(A) - max(0, d)]; b = B[max(0, d):len(B) - max(0, -d)]
    err = np.abs(a - b).max(axis=1)
    score = np.sum(err <= 8)
    if best is None or score > best[0]:
        best = (score, d, err)
score, d, err = best
print(f"best alignment: B later by {d} cycles; words within 8 LSB: {score}/{len(err)}")
a = A[max(0, -d):len(A) - max(0, d)]; b = B[max(0, d):len(B) - max(0, -d)]
diff = b - a
act = np.any((a != 0) | (b != 0), axis=1)
print(f"active words {act.sum()}, max |B - v6| {np.abs(diff[act]).max()}, "
      f"mean (B - v6) {diff[act].mean():+.3f}, rms {np.sqrt((diff[act]**2).mean()):.3f}")
bad = np.where(np.abs(diff).max(axis=1) > 8)[0]
print("words differing by more than 8 LSB (v6 cycle):", (bad + max(0, -d)).tolist()[:40])
hist = np.bincount(np.minimum(np.abs(diff[act]).ravel(), 10))
print("histogram |diff| 0..10+:", hist.tolist())
np.save(f"{work}/A.npy", A); np.save(f"{work}/B.npy", B)
