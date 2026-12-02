"""Bit-exact check of cand_gen.sv (candidate B with its build options) against gen_model.py.

Builds a command schedule in sections (each a test the lab head asked for), runs xsim once
per build configuration, and compares every output word and every ramp-end report.

    python check_rtl.py WORKDIR [CONFIG ...]     # configs: base sr ramps full bb half
                                                 #   ramps1 full1 bb1 (gain order 1)

Sections (cycles of the schedule):
  offsets   a pulse starting at each of the 16 lane offsets (isolated)
  step10ns  10 ns pulses (96 samples) with the start stepped by one sample, then the
            duration stepped by one sample (88..104)
  shared    two pulses in one clock: back-to-back chains (no gap, no overlap), a start
            cutting a pulse short, a pulse ending and the next starting later in one clock
  dense     a command on every cycle, random sub-clock offsets, durations 1..40
  chirp     long pulses with frequency and gain ramps, some with a ramp-end report
  landing   baseband-style ramps on outsel 1 from g0 to exactly g1, then hold
  quad      order-2 chains (Gaussian, cosine, flat-top edges from qick.drivers.gain_segments)
            on outsel 1 and 0, and single segments with random curvature landing on targets
Random entries with ramps also carry a random gacc (any exponent: wrap and saturation).
Needs Vivado's xsim (through /opt/xilinx/vivado-shell).
"""
import os, subprocess, sys
import numpy as np
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import gen_model as gm
sys.path.insert(0, os.path.normpath(f"{here}/../../../qick_lib"))
from qick.drivers import gain_segments as gs

CONFIGS = {   # name: (SR, RAMPS, BB, COMPAT_HALF, GORD)
    "base": (0, 0, 0, 0, 2), "sr": (1, 0, 0, 0, 2), "ramps": (0, 1, 0, 0, 2),
    "full": (1, 1, 0, 0, 2), "bb": (1, 1, 1, 0, 2), "half": (0, 0, 0, 1, 2),
    "ramps1": (0, 1, 0, 0, 1), "full1": (1, 1, 0, 0, 1), "bb1": (1, 1, 1, 0, 1),
}
L, NE, NT, NC = 16, 12, 9, 1300
rng = np.random.default_rng(11)
work = os.path.abspath(sys.argv[1])
names = sys.argv[2:] or list(CONFIGS)
os.makedirs(work, exist_ok=True)

# ------------------------------------------------------------------ schedule
cmds = {}          # cycle -> (sub, entry dict)
sections = []      # (name, first cycle, last cycle)

def entry(**kw):
    p = dict(pinc=int(rng.integers(0, 1 << 32)), phase=int(rng.integers(0, 1 << 32)),
             gain=int(rng.choice([32767, -32768, int(rng.integers(-32768, 32768))])),
             grate=0, frate=0, dc=int(rng.integers(-200, 201)) if rng.random() < 0.3 else 0,
             addr=int(rng.integers(0, (1 << NE) - 80)), dur=int(rng.integers(1, 60)),
             outsel=int(rng.choice([0, 0, 0, 0, 1, 2, 3])), hold=int(rng.random() < 0.5),
             toframe=0, gacc=0)
    if rng.random() < 0.4:      # ramps (ignored by builds without them)
        p["frate"] = int(rng.choice([rng.integers(0, 1 << 48), rng.integers(0, 1 << 30),
                                     (1 << 48) - int(rng.integers(1, 1 << 30))]))
        p["grate"] = int(rng.integers(-(1 << 22), 1 << 22))
        p["toframe"] = int(rng.random() < 0.5)
        if rng.random() < 0.5:  # gain curvature (order-2 builds), any exponent
            p["gacc"] = int(rng.integers(0, 1 << 28))
    p.update(kw)
    return p

def put(c, sub, p):
    assert c not in cmds, c
    cmds[c] = (sub, p)

c = 4
s0 = c
for s in range(16):                                    # offsets
    put(c, s, entry(dur=40 + s)); c += 6
sections.append(("offsets", s0, c)); s0 = c
for d in range(16):                                    # 10 ns, start stepped by one sample
    put(c, d, entry(dur=96)); c += 8
for d in range(88, 105):                               # 10 ns, duration stepped by one sample
    put(c, 7, entry(dur=d)); c += 8
sections.append(("step10ns", s0, c)); s0 = c
for chain in range(6):                                 # back-to-back chains
    t = 16 * c + int(rng.integers(0, 16))
    for _ in range(5):
        d = int(rng.integers(17, 70))
        put(t // 16, t % 16, entry(dur=d))
        t += d
    c = t // 16 + 3
for _ in range(6):                                     # a start cutting the previous short
    t = 16 * c + int(rng.integers(0, 16))
    put(t // 16, t % 16, entry(dur=200))
    t2 = t + int(rng.integers(17, 60))
    put(t2 // 16, t2 % 16, entry(dur=30))
    c = t2 // 16 + 4
for _ in range(6):                                     # end at lane a, next start at lane b > a
    a = int(rng.integers(1, 8)); b = int(rng.integers(a + 1, 16))
    put(c, 0, entry(dur=32 + a))
    put(c + 2, b, entry(dur=25))
    c += 6
sections.append(("shared", s0, c)); s0 = c
for _ in range(100):                                   # dense
    put(c, int(rng.integers(0, 16)), entry(dur=int(rng.integers(1, 41)))); c += 1
c += 4
sections.append(("dense", s0, c)); s0 = c
for _ in range(8):                                     # chirps
    p = entry(dur=int(rng.integers(150, 400)), outsel=0)
    p["frate"] = int(rng.integers(0, 1 << 48)) if rng.random() < 0.5 else int(rng.integers(0, 1 << 32))
    p["grate"] = int(rng.integers(-(1 << 18), 1 << 18)); p["toframe"] = 1
    p["gain"] = int(rng.integers(-20000, 20000))
    put(c, int(rng.integers(0, 16)), p); c += p["dur"] // 16 + 2
sections.append(("chirp", s0, c)); s0 = c
landing = []
for _ in range(10):                                    # ramp from g0 to exactly g1, then hold
    g0, g1 = int(rng.integers(-30000, 30000)), int(rng.integers(-30000, 30000))
    d = int(rng.integers(20, 300))
    p = entry(dur=d, outsel=1, gain=g0, grate=gm.ramp_rate_landing(g0, g1, d - 1), dc=0,
              hold=1, frate=0, toframe=0, gacc=0)
    sub = int(rng.integers(0, 16))
    put(c, sub, p); landing.append((c, sub, p, g1))
    c += d // 16 + 4
sections.append(("landing", s0, c)); s0 = c
quadland = []                                          # order-2 chains and segments
for shape, ns, os_ in (("gauss", 96, 1), ("cosine", 192, 1), ("edge", 160, 1), ("gauss", 384, 0),
                       ("cosine", 100, 1), ("edge", 48, 0), ("gauss", 200, 1)):
    ents, _ = gs.envelope_chain(shape, ns, order=2, amp=int(rng.choice([32767, -20000, 12345])),
                                place=str(rng.choice(["uniform", "opt"])))
    t = 16 * c + int(rng.integers(0, 16))
    for e in ents:
        p = entry(dur=e["dur"], outsel=os_, gain=e["gain"], grate=e["grate"], gacc=e["gacc"],
                  frate=0, toframe=0, dc=0, hold=1)
        put(t // 16, t % 16, p); quadland.append((t // 16, t % 16, p, None))
        t += e["dur"]
    c = t // 16 + 3
for _ in range(12):                                    # single segments, random curvature
    g0, g1 = int(rng.integers(-30000, 30000)), int(rng.integers(-30000, 30000))
    d = int(rng.integers(16, 200))
    d2 = float(rng.normal()) * 2.0 ** 32 * 4 * 20000 / d ** 2
    e = gs.segment(g0, g1, d - 1, d2)
    p = entry(dur=d, outsel=1, gain=g0, grate=e["grate"], gacc=e["gacc"], dc=0, hold=1, frate=0, toframe=0)
    sub = int(rng.integers(0, 16))
    put(c, sub, p); quadland.append((c, sub, p, g1))
    c += d // 16 + 4
sections.append(("quad", s0, c))
assert c < NC - 10, c
cyc = sorted(cmds)
assert len(cyc) <= 1 << NT
pulses = [(k, cmds[k][0], cmds[k][1]) for k in cyc]

def u(x, bits): return int(x) & ((1 << bits) - 1)
with open(f"{work}/tab.hex", "w") as f:
    for i in range(1 << NT):
        if i < len(pulses):
            p = pulses[i][2]
            w = (u(p["pinc"], 32) | u(p["phase"], 32) << 32 | u(p["gain"], 16) << 64 |
                 u(p["addr"], 16) << 80 | u(p["dur"], 21) << 96 | u(p["dc"], 16) << 128 |
                 p["outsel"] << 144 | p["hold"] << 146 | p["toframe"] << 147 |
                 u(p["frate"], 48) << 148 | u(p["grate"], 32) << 196 | u(p["gacc"], 28) << 228)
            assert w == gs.table_word(p, pinc=p["pinc"], phase=p["phase"], addr=p["addr"], dc=p["dc"],
                                      outsel=p["outsel"], hold=p["hold"], toframe=p["toframe"],
                                      frate=p["frate"])
        else:
            w = 0
        f.write(f"{w:064x}\n")
env = rng.integers(-23170, 23171, (1 << NE, L, 2), dtype=np.int64)
env[:, :, :][rng.random((1 << NE, L)) < 0.02] = 32767          # some full-scale samples
with open(f"{work}/env.hex", "w") as f:
    for a in range(1 << NE):
        w = 0
        for j in range(L):
            w |= (u(env[a, j, 1], 16) << (32 * j + 16)) | (u(env[a, j, 0], 16) << (32 * j))
        f.write(f"{w:0{L*8}x}\n")
with open(f"{work}/sched.hex", "w") as f:
    for n in range(NC):
        if n in cmds:
            f.write(f"{(1 << (NT + 4)) | (cmds[n][0] << NT) | cyc.index(n):04x}\n")
        else:
            f.write("0000\n")

ip = os.path.normpath(f"{here}/../../../firmware/ip/axis_sg_b_v1/src")
for name in [f"{here}/cand_gen.sv", f"{ip}/cand_gen_core.sv", f"{ip}/cand_gen_pkg.sv", f"{here}/tb_cand_gen.sv"]:
    subprocess.run(["cp", name, work], check=True)

def run(cfgname):
    SR, RAMPS, BB, HALF, GORD = CONFIGS[cfgname]
    d = f"{work}/{cfgname}"; os.makedirs(d, exist_ok=True)
    for fn in ["cand_gen.sv", "cand_gen_core.sv", "cand_gen_pkg.sv", "tb_cand_gen.sv", "tab.hex", "env.hex", "sched.hex"]:
        subprocess.run(["cp", f"{work}/{fn}", d], check=True)
    gen = " ".join(f"-generic_top {k}={v}" for k, v in
                   dict(SR=SR, RAMPS=RAMPS, BB=BB, COMPAT_HALF=HALF, GORD=GORD, NC=NC).items())
    script = (f"set -e; cd {d}; xvlog -sv cand_gen_pkg.sv cand_gen_core.sv cand_gen.sv tb_cand_gen.sv > xvlog.log; "
              f"xelab -debug off {gen} tb_cand_gen -s tb > xelab.log; xsim tb -R > xsim.log")
    for attempt in range(2):
        r = subprocess.run(["/opt/xilinx/vivado-shell", "bash", "-c", script])
        if r.returncode == 0: break
    got = []
    for line in open(f"{d}/dout.hex"):
        if "x" in line.lower() or "z" in line.lower(): line = "0"
        w = int(line, 16)
        got.append([((w >> (16 * j)) & 0xffff) for j in range(L)])
    got = np.array(got, dtype=np.int64); got = np.where(got >= 32768, got - 65536, got)
    qgot = [int(x) for x in open(f"{d}/q.txt").read().split()]
    cfg = dict(SR=SR, RAMPS=RAMPS, BB=BB, HALF=HALF, GORD=GORD)
    K = NC + 80
    best = None
    for T0 in range(-6, 7):
        y, q = gm.expected(pulses, K, env, NE, cfg, T0)
        for D in range(15, 60):
            n = min(K - D, len(got) - D)
            ok = int((y[:n] == got[D:D + n]).all(axis=1).sum())
            if best is None or ok > best[0]: best = (ok, T0, D, y, q)
    ok, T0, D, y, q = best
    n = min(K - D, len(got) - D)
    bad = np.nonzero((y[:n] != got[D:D + n]).any(axis=1))[0]
    print(f"[{cfgname}] SR={SR} RAMPS={RAMPS} BB={BB} HALF={HALF} GORD={GORD}: latency {D} cycles from command, "
          f"T0 {T0}; words matching {ok}/{n}; ramp-end reports {len(qgot)} "
          f"{'match' if qgot == q else 'DIFFER (model %d)' % len(q)}")
    for name, a, b in sections:
        sl = slice(a, min(b + 3, n))
        nb = int((y[sl] != got[D + a:D + min(b + 3, n)]).any(axis=1).sum())
        active = int((y[sl] != 0).any(axis=1).sum())
        print(f"    {name:9s} clocks {a}-{b}: {'all match' if nb == 0 else f'{nb} differ'} ({active} non-zero words)")
    if len(bad):
        print("    first mismatching clocks:", bad[:10].tolist())
    # landing check on the model output (and so on the RTL when it matches)
    if BB:
        flat = y.reshape(-1); errs = 0
        for k, sub, p, g1 in landing:
            st = 16 * k + (sub if SR else 0); last = st + p["dur"] - 1
            if flat[last] != g1 or flat[last + 1] != g1: errs += 1
        print(f"    landing: {len(landing) - errs}/{len(landing)} ramps end exactly on target and hold it")
        if GORD == 2 and SR:
            # order 2: every chain segment starts on its knot value and the previous segment
            # (or the single segment's would-be next sample) lands on it
            ok2 = 0
            q1 = [x for x in quadland if x[2]["outsel"] == 1]     # output = gain on outsel 1
            for k, sub, p, g1 in q1:
                st = 16 * k + sub
                if g1 is None:
                    ok2 += int(flat[st] == p["gain"])
                else:
                    ok2 += int(flat[st + p["dur"] - 1] == g1 and flat[st + p["dur"]] == g1)
            print(f"    order-2 landing: {ok2}/{len(q1)} knots exact")
            errs += len(q1) - ok2
        if errs:
            return False
    if D != gm.LATENCY[cfgname]:
        print(f"    LATENCY {D} differs from gen_model.LATENCY[{cfgname!r}] = {gm.LATENCY[cfgname]}")
    return len(bad) == 0 and qgot == q and D == gm.LATENCY[cfgname]

allok = all([run(nm) for nm in names])
print("ALL CONFIGURATIONS BIT-EXACT" if allok else "MISMATCH")
