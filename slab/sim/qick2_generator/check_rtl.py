"""Generate random pulse tables, envelopes and a command schedule (a new pulse on up to
every cycle), run cand_gen.sv in xsim, and compare its output bit for bit against
numerics.cand_rtl_output.  Needs Vivado's xsim (run through /opt/xilinx/vivado-shell).

    python check_rtl.py WORKDIR      # writes vectors, runs xsim in WORKDIR, compares
"""
import os, subprocess, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numerics as m

L, NE, NT, NC, TAIL = 16, 12, 9, 600, 40
rng = np.random.default_rng(7)
here = os.path.dirname(os.path.abspath(__file__))
work = os.path.abspath(sys.argv[1])
os.makedirs(work, exist_ok=True)

# pulse table: pinc, phase, gain, addr, len (1..4 mostly, some long), dc
nt = 1 << NT
pinc = rng.integers(0, 1 << 32, nt, dtype=np.int64)
phase = rng.integers(0, 1 << 32, nt, dtype=np.int64)
gain = rng.integers(-32767, 32768, nt, dtype=np.int64)
gain[:8] = 32767
length = rng.choice([1, 1, 2, 3, 4, 7, 20], nt).astype(np.int64)
addr = rng.integers(0, (1 << NE) - 32, nt, dtype=np.int64)
dc = np.where(rng.random(nt) < 0.3, rng.integers(-200, 201, nt), 0).astype(np.int64)
env = rng.integers(-23170, 23171, (1 << NE, L, 2), dtype=np.int64)     # [word, lane, I/Q]

def u(x, bits): return int(x) & ((1 << bits) - 1)
with open(f"{work}/tab.hex", "w") as f:
    for i in range(nt):
        w = (u(dc[i], 16) << 112) | (u(length[i], 16) << 96) | (u(addr[i], 16) << 80) | \
            (u(gain[i], 16) << 64) | (u(phase[i], 32) << 32) | u(pinc[i], 32)
        f.write(f"{w:032x}\n")
with open(f"{work}/env.hex", "w") as f:
    for a in range(1 << NE):
        w = 0
        for j in range(L):
            w |= (u(env[a, j, 1], 16) << (32 * j + 16)) | (u(env[a, j, 0], 16) << (32 * j))
        f.write(f"{w:0{L*8}x}\n")
with open(f"{work}/sintab.hex", "w") as f:
    f.writelines(f"{int(v):05x}\n" for v in m.RTL_TAB)
with open(f"{work}/dkrom.hex", "w") as f:
    # index = (fd - 128) mod 256 as cand_gen.sv uses it (fd ^ 0x80); value round(d*pi), d = signed index
    vals = [int(np.round((i - 256 if i >= 128 else i) * np.pi)) for i in range(256)]
    f.writelines(f"{v & 0x3ff:03x}\n" for v in vals)
valid = rng.random(NC) < 0.6
valid[:20] = True                                   # a pulse on every cycle at the start
idx = rng.integers(0, nt, NC)
with open(f"{work}/sched.hex", "w") as f:
    f.writelines(f"{(int(v) << NT) | int(i):03x}\n" for v, i in zip(valid, idx))

for name in ["cand_gen.sv", "tb_cand_gen.sv"]:
    subprocess.run(["cp", f"{here}/{name}", work], check=True)
script = ("set -e; cd %s; xvlog -sv cand_gen.sv tb_cand_gen.sv > xvlog.log; "
          "xelab -debug off tb_cand_gen -s tb > xelab.log; xsim tb -R > xsim.log" % work)
subprocess.run(["/opt/xilinx/vivado-shell", "bash", "-c", script], check=True)

# model: command presented in cycle c reaches the pulse-state stage in cycle c+4
ncyc = NC + TAIL
cmd = np.zeros(ncyc, dtype=bool); cid = np.zeros(ncyc, dtype=np.int64)
cmd[:NC] = valid; cid[:NC] = idx
state = []
act, left, ea, cur = False, 0, 0, 0
for n in range(ncyc):
    c = n - 4                                       # command presented in cycle n-4
    if 0 <= c < ncyc and cmd[c]:
        k = cid[c]; act, left, ea, cur = length[k] != 0, length[k] - 1, addr[k], k
    elif act:
        act, left, ea = left != 0, left - 1, ea + 1
    state.append((act, ea, cur))

got, nx = [], 0
for line in open(f"{work}/dout.hex"):
    if "x" in line or "z" in line:             # pipeline not yet filled after reset
        nx += 1; line = "0"
    w = int(line, 16)
    got.append([((w >> (16 * j)) & 0xffff) for j in range(L)])
print(f"words with X (pipeline filling after reset): {nx}")
got = np.array(got, dtype=np.int64)
got = np.where(got >= 32768, got - 65536, got)

def model(lat, t0):
    out = np.zeros_like(got)
    for n, (a, e, k) in enumerate(state):
        r = n + lat
        if not a or r >= len(out): continue
        t = (t0 + 16 * n + np.arange(L)) % (1 << 32)
        th = (pinc[k] * t + phase[k]) % (1 << 32)
        out[r] = m.cand_rtl_output(th, env[e, :, 0], env[e, :, 1], gain[k], dc[k])
    return out

best = None
for lat in range(14, 26):
    for t0 in range(-64, 65, 16):
        mo = model(lat, t0)
        ok = (mo == got).all(axis=1).sum()
        if best is None or ok > best[0]: best = (ok, lat, t0)
ok, lat, t0 = best
active = sum(a for a, _, _ in state)
print(f"cycles compared {len(got)}, active words {active}, matching words {ok} "
      f"(pipeline offset {lat} cycles after the state stage, t0 {t0})")
mo = model(lat, t0)
bad = np.nonzero((mo != got).any(axis=1))[0]
print("mismatching cycles:", bad[:20], "max |diff|", np.abs(mo - got).max())
