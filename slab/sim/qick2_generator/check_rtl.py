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
GEN_CORNERS=<seed> in the environment: corner values instead (extreme gains, I and Q at full scale together,
boundary and negative frequencies, the time counter wrapping).
Needs Vivado's xsim (through /opt/xilinx/vivado-shell).
"""
import os, subprocess, sys
import numpy as np
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import gen_model as gm
sys.path.insert(0, os.path.normpath(f"{here}/../../../qick_lib"))
from qick.drivers import gain_segments as gs

CONFIGS = {   # name: (SR, RAMPS, BB, COMPAT_HALF, GORD, MOD)   MOD 2: input tied to zero
    "base": (0, 0, 0, 0, 2, 0), "sr": (1, 0, 0, 0, 2, 0), "ramps": (0, 1, 0, 0, 2, 0),
    "full": (1, 1, 0, 0, 2, 0), "bb": (1, 1, 1, 0, 2, 0), "half": (0, 0, 0, 1, 2, 0),
    "ramps1": (0, 1, 0, 0, 1, 0), "full1": (1, 1, 0, 0, 1, 0), "bb1": (1, 1, 1, 0, 1, 0),
    "basem": (0, 0, 0, 0, 2, 1), "fullm": (1, 1, 0, 0, 2, 1), "bbm": (1, 1, 1, 0, 2, 1),
    "halfm": (0, 0, 0, 1, 2, 1), "fullz": (1, 1, 0, 0, 2, 2), "basez": (0, 0, 0, 0, 2, 2),
}
ZREF = {"fullz": "full", "basez": "base"}      # MOD on, input zero: output must equal these
L, NE, NT, NC = 16, 12, 9, 1500
# GEN_CORNERS=<seed>: the same sections with corner values (corner() below), 280 starts on consecutive clocks,
# and the sample time starting T_WRAP clocks before it wraps 2^32
CORNERS = int(os.environ.get("GEN_CORNERS", 0))
T_WRAP = 700 if CORNERS else 0
if CORNERS: NC = 1700
rng = np.random.default_rng(CORNERS or 11)
FS = [32767, -32768]

def corner(p):
    """Extreme values: gain, frequency (0, half the rate, one step either side, small negative), phase one step
    around every octant and every step of the sine table, dc, ramp rates."""
    m = (1 << 32) - 1
    p["gain"] = int(rng.choice(FS + FS + [-32767, 0, 1, -1, 16384]))
    k = int(rng.integers(0, 8))
    p["pinc"] = [0, 1, m, 1 << 31, (1 << 31) - 1, (1 << 31) + 1, int(rng.integers(0, 8)) << 29,
                 m - int(rng.integers(0, 1 << 24))][k] & m
    if rng.random() < 0.3: p["pinc"] = int(rng.integers(1 << 31, 1 << 32))
    b = int(rng.integers(0, 8)) << 29 if rng.random() < 0.6 else int(rng.integers(0, 1 << 11)) << 21
    p["phase"] = (b + int(rng.integers(-2, 3))) & m
    p["dc"] = int(rng.choice([0, 0, 0, 0, 0, 0, 32767, -32768]))
    if p["frate"]: p["frate"] = int(rng.choice([1, (1 << 48) - 1, 1 << 47, (1 << 47) - 1, int(rng.integers(0, 1 << 48))]))
    if p["grate"]: p["grate"] = int(rng.choice([(1 << 31) - 1, -(1 << 31), 1, -1, int(rng.integers(-(1 << 22), 1 << 22))]))
    return p
work = os.path.abspath(sys.argv[1])
names = sys.argv[2:] or list(CONFIGS)
# pipeline options (cand_gen_core.sv PIPE_*), from the environment, e.g. GEN_PIPE="PIPE_IN=1 PIPE_DSP=3";
# the expected latencies follow them (gen_model.latency)
PIPE = dict(kv.split("=") for kv in os.environ.get("GEN_PIPE", "").split())
PIPE = {k: int(v) for k, v in PIPE.items()}
assert set(PIPE) <= {"PIPE_IN", "PIPE_PH", "PIPE_DSP", "PIPE_OUT", "FOLD_NEG", "TAY_DSP", "FOLD_DSP", "TH_DSP", "OS_ENV", "OS_DDS", "HOLD"}, PIPE   # from FOLD_NEG on: area only
# OS_ENV=0 (no outsel 2, 3), OS_DDS=0 (no outsel 1) and HOLD=0 (no hold of the last sample): the schedule keeps to what those builds play
OS_ENV, OS_DDS, HOLD = PIPE.get("OS_ENV", 1), PIPE.get("OS_DDS", 1), PIPE.get("HOLD", 1)
if PIPE: print(f"pipeline options {PIPE}: +{gm.pipe_clocks(PIPE)} clocks")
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
    if CORNERS: p = corner(p)
    p.update(kw)
    return p

def put(c, sub, p):
    assert c not in cmds, c
    if not OS_ENV: p["outsel"] &= 1
    if not OS_DDS: p["outsel"] &= 2
    if not HOLD: p["hold"] = 0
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
for _ in range(280 if CORNERS else 100):               # dense
    put(c, int(rng.integers(0, 16)), entry(dur=int(rng.integers(1, 41)))); c += 1
c += 4
sections.append(("dense", s0, c)); s0 = c
for _ in range(8):                                     # chirps
    p = entry(dur=int(rng.integers(150, 400)), outsel=0)
    p["frate"] = int(rng.integers(0, 1 << 48)) if rng.random() < 0.5 else int(rng.integers(0, 1 << 32))
    p["grate"] = int(rng.integers(-(1 << 18), 1 << 18)); p["toframe"] = 1
    p["gain"] = int(rng.integers(-20000, 20000))
    if CORNERS: p = corner(p)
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
sections.append(("quad", s0, c)); s0 = c
# modulation step: a CW tone (outsel 1) with a quiet modulation input except one frequency
# step, then a phase step and an amplitude step (MOD builds); elsewhere the input is random
c += 4
cw = entry(dur=16 * 150, outsel=1, gain=20000, grate=0, gacc=0, frate=0, toframe=0, dc=0, hold=0,
           pinc=int(rng.integers(0, 1 << 32)))
put(c, 0, cw); step_c0 = c
c += 150 + 3
sections.append(("modstep", s0, c))
assert c < NC - 10, c
mods = np.zeros((NC, 3), dtype=np.int64)            # input cycle -> (freq, phase, amp)
for n in range(150, NC):
    r = rng.random()
    if n % 97 < 40:                                 # dense: a new value every cycle
        mods[n] = [int(rng.integers(-(1 << 31), 1 << 31)) if r < 0.2 else int(rng.integers(-(1 << 20), 1 << 20)),
                   int(rng.integers(-(1 << 31), 1 << 31)), int(rng.choice([32767, -32768, int(rng.integers(-32768, 32768))]))]
    else:                                           # hold the previous value
        mods[n] = mods[n - 1]
q0, q1 = step_c0 - 60, step_c0 + 160                # quiet around the CW tone, with steps
mods[q0:q1] = 0
STEP_F, STEP_P, STEP_A = 1 << 22, 1 << 30, 9000
mods[step_c0 + 40:q1, 0] = STEP_F                   # frequency step at input cycle step_c0 + 40
mods[step_c0 + 80:q1, 1] = STEP_P                   # phase step
mods[step_c0 + 110:q1, 2] = STEP_A                  # amplitude step (20000 + 9000: no clip)
mods[step_c0 + 130:q1, 2] = 32767                   # clip: 20000 + 32767 -> 32767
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
if CORNERS: env = rng.choice([32767, 32767, -32768, -32768, -32767, 0, 1, -1, 23170], (1 << NE, L, 2)).astype(np.int64)
with open(f"{work}/env.hex", "w") as f:
    for a in range(1 << NE):
        w = 0
        for j in range(L):
            w |= (u(env[a, j, 1], 16) << (32 * j + 16)) | (u(env[a, j, 0], 16) << (32 * j))
        f.write(f"{w:0{L*8}x}\n")
def u80(fr, ph, am): return (u(am, 16) << 64) | (u(ph, 32) << 32) | u(fr, 32)
with open(f"{work}/mod.hex", "w") as f:
    for n in range(NC):
        f.write(f"{u80(*mods[n]):020x}\n")
with open(f"{work}/modz.hex", "w") as f:
    for n in range(NC):
        f.write(f"{0:020x}\n")
with open(f"{work}/sched.hex", "w") as f:
    for n in range(NC):
        if n in cmds:
            f.write(f"{(1 << (NT + 4)) | (cmds[n][0] << NT) | cyc.index(n):04x}\n")
        else:
            f.write("0000\n")

ip = os.path.normpath(f"{here}/../../../firmware/ip/axis_sg_b_v1/src")
for name in [f"{here}/cand_gen.sv", os.environ.get("GEN_CORE", f"{ip}/cand_gen_core.sv"), f"{ip}/cand_gen_pkg.sv", f"{here}/tb_cand_gen.sv"]:
    subprocess.run(["cp", name, work], check=True)

def run(cfgname):
    SR, RAMPS, BB, HALF, GORD, MOD = CONFIGS[cfgname]
    d = f"{work}/{cfgname}"; os.makedirs(d, exist_ok=True)
    for fn in ["cand_gen.sv", "cand_gen_core.sv", "cand_gen_pkg.sv", "tb_cand_gen.sv", "tab.hex", "env.hex", "sched.hex"]:
        subprocess.run(["cp", f"{work}/{fn}", d], check=True)
    subprocess.run(["cp", f"{work}/{'modz' if MOD == 2 else 'mod'}.hex", f"{d}/mod.hex"], check=True)
    gen = " ".join(f"-generic_top {k}={v}" for k, v in
                   dict(SR=SR, RAMPS=RAMPS, BB=BB, COMPAT_HALF=HALF, GORD=GORD, MOD=int(MOD > 0), NC=NC, T_START=((1 << 32) - 16 * T_WRAP) & 0xFFFFFFFF, **PIPE).items())
    script = (f"set -e; cd {d}; xvlog -sv cand_gen_pkg.sv cand_gen_core.sv cand_gen.sv tb_cand_gen.sv $XILINX_VIVADO/data/verilog/src/glbl.v > xvlog.log; "
              f"xelab -debug off {gen} tb_cand_gen glbl -L unisims_ver -s tb > xelab.log; xsim tb -R > xsim.log")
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
    if MOD == 2:
        same = open(f"{d}/dout.hex").read() == open(f"{work}/{ZREF[cfgname]}/dout.hex").read()
        print(f"[{cfgname}] MOD = 1 with the input tied to zero: output "
              f"{'byte-identical to' if same else 'DIFFERS from'} [{ZREF[cfgname]}] (MOD = 0)")
        return same
    if MOD == 1:
        # latency from the input to the output word: search (T0 from the pulse-only search)
        D = gm.latency({"basem": "base", "fullm": "full", "bbm": "bb", "halfm": "half"}[cfgname], PIPE)
        def modarr(LM):
            k = np.arange(K) + D - LM
            ok_ = (k >= 0) & (k < NC)
            a = np.zeros((K, 3), dtype=np.int64); a[ok_] = mods[k[ok_]]
            return (a[:, 0], a[:, 1], a[:, 2])
        for T0 in ([3] if not BB else [0]):
            for LM in range(5, 60):
                y, q = gm.expected(pulses, K, env, NE, cfg, T0 - T_WRAP, mod=modarr(LM))
                n = min(K - D, len(got) - D)
                ok = int((y[:n] == got[D:D + n]).all(axis=1).sum())
                if best is None or ok > best[0]: best = (ok, T0, D, y, q, LM)
                if ok == n: break
            if best[0] == n: break
        ok, T0, D, y, q, LM = best
        print(f"    modulation latency (input value to the output word it affects): {LM} clocks")
        if LM != gm.mod_latency(cfgname, PIPE):
            print(f"    MOD_LATENCY {LM} differs from gen_model.mod_latency({cfgname!r}) = {gm.mod_latency(cfgname, PIPE)}")
        stepok = stepcheck(y, D, LM, T0, cfg, modarr, BB)
    else:
        for T0 in range(-6, 7):
            y, q = gm.expected(pulses, K, env, NE, cfg, T0 - T_WRAP)
            for D in range(15, 60):
                n = min(K - D, len(got) - D)
                ok = int((y[:n] == got[D:D + n]).all(axis=1).sum())
                if best is None or ok > best[0]: best = (ok, T0, D, y, q)
        ok, T0, D, y, q = best[:5]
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
    print(f"    samples at +/- full scale: {int((y == 32767).sum())} / {int((y == -32768).sum())}")
    if len(bad):
        print("    first mismatching clocks:", bad[:10].tolist())
    # landing check on the model output (and so on the RTL when it matches)
    if BB and not MOD:                  # (the random modulation changes the gains)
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
    if MOD:
        return len(bad) == 0 and qgot == q and LM == gm.mod_latency(cfgname, PIPE) and stepok
    if D != gm.latency(cfgname, PIPE):
        print(f"    LATENCY {D} differs from gen_model.latency({cfgname!r}) = {gm.latency(cfgname, PIPE)}")
    return len(bad) == 0 and qgot == q and D == gm.latency(cfgname, PIPE)


def stepcheck(y, D, LM, T0, cfg, modarr, bb):
    """Around the CW tone (model output; equal to the RTL when all words match):
    carrier builds: the frequency step first changes output word step_c0 + 40 + LM (a model
    run without the step agrees up to the word before), and the carrier phase stays
    continuous: the sample-to-sample advance is pinc before the step and pinc + step after,
    never anything else. Baseband build (output = gain on outsel 1): the amplitude step
    gives 20000 + 9000 and the clip gives 32767 (20000 + 32767 clipped, not wrapped)."""
    st = 16 * step_c0
    flat = y.reshape(-1)
    if not bb:
        fm, pm, am = [a.copy() for a in modarr(LM)]
        k0 = step_c0 + 40 + LM - D
        fm2 = fm.copy(); fm2[k0:k0 + 300] = np.where(fm2[k0:k0 + 300] == STEP_F, 0, fm2[k0:k0 + 300])
        y2, _ = gm.expected(pulses, NC + 80, env, NE, cfg, T0, mod=(fm2, pm, am))
        dif = np.nonzero((y2 != y).any(axis=1))[0]
        first = int(dif[0]) if len(dif) else None
        ffm, ppm, aam, A = gm.mod_streams(fm, pm, am)
        th = []
        k1 = step_c0 + 80 + LM - D                  # the phase step's first word: stop before it
        for k in range(16 * (k1 - step_c0)):
            c, jl = divmod(st + k, 16)
            th.append((gm.phase_at(cw, 16 * T0 + st + k, k, True) + A[c] + jl * ffm[c] + ppm[c]) & gm.M32)
        adv = sorted({(th[k + 1] - th[k]) & gm.M32 for k in range(len(th) - 1)})
        exp = sorted({cw["pinc"] & gm.M32, (cw["pinc"] + STEP_F) & gm.M32})
        print(f"    step: frequency step at input cycle {step_c0 + 40} first changes output word "
              f"{None if first is None else first + D} (expected {step_c0 + 40 + LM}); phase continuous "
              f"(advance per sample only pinc, pinc + step): {adv == exp}")
        return first == k0 and adv == exp
    ka = step_c0 + 130 + LM - D; kb = step_c0 + 110 + LM - D
    vb = set(flat[16 * kb:16 * (kb + 4)].tolist()); va = set(flat[16 * ka:16 * (ka + 4)].tolist())
    print(f"    amplitude: 20000 + 9000 -> {sorted(vb)}; 20000 + 32767 -> {sorted(va)} (clip to 32767, no wrap)")
    return vb == {29000} and va == {32767}


allok = all([run(nm) for nm in names])
print("ALL CONFIGURATIONS BIT-EXACT" if allok else "MISMATCH")
