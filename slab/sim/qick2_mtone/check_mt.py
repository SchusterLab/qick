"""Bit-exact check of mt_core.sv (multi-tone readout generator) against mt_model.py in xsim.

Usage: check_mt.py WORKDIR [CONFIG ...]     configs: see CONFIGS (default: all)
Each configuration: tone and envelope registers, then a schedule of random pulses
(back to back, with gaps, shorter and longer than the edges, random masks, gains of both
signs including full scale, random common phases) with the sample time mostly advancing by
16 and sometimes jumping. Checks every output word (and the clip flag) at one constant
latency, and reports that latency.
"""
import os, sys, subprocess, shutil
import numpy as np

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
sys.path.insert(0, os.path.normpath(f"{here}/../../../qick_lib"))
import mt_model as mm                                    # noqa: E402
from qick.drivers import gain_segments as gs             # noqa: E402

fw = os.path.normpath(f"{here}/../../../firmware/ip")
SRC = [f"{fw}/axis_sg_b_v1/src/cand_gen_pkg.sv", f"{fw}/axis_sg_b_v1/src/cand_gen_core.sv",
       f"{fw}/qick2_mtone_v1/src/mt_core.sv", f"{here}/tb_mt_core.sv"]
VSH = "/opt/xilinx/vivado-shell"
M32 = (1 << 32) - 1


def edge_segments(nclk_edge, nseg, amp=32767, rise=True):
    """Raised-cosine edge as nseg order-2 segments with knots on clock boundaries."""
    n = nclk_edge * 16
    f = (lambda u: 0.5 - 0.5 * np.cos(np.pi * u)) if rise else (lambda u: 0.5 + 0.5 * np.cos(np.pi * u))
    kn = [round(i * nclk_edge / nseg) for i in range(nseg + 1)]
    segs = []
    for a, b in zip(kn[:-1], kn[1:]):
        if b == a:
            continue
        A, B = 16 * a, 16 * b
        ya, ym, yb = amp * f(A / n), amp * f((A + B) / 2 / n), amp * f(B / n)
        e = gs.poly_segment([ya, -3 * ya + 4 * ym - yb, 2 * ya - 4 * ym + 2 * yb], B - A, 2)
        segs.append(dict(gain=e["gain"], grate=e["grate"], gacc=e["gacc"], len=b - a))
    return segs


def rand_seg(rng, maxlen=5):
    return dict(gain=int(rng.integers(-32768, 32768)), grate=int(rng.integers(-2**31, 2**31)),
                gacc=int(rng.integers(0, 2**28)), len=int(rng.integers(0, maxlen + 1)))


def make_config(name, NT, NS, rng):
    tones = [dict(f=int(rng.integers(0, 2**32)), phase=int(rng.integers(0, 2**32)),
                  gain=int(rng.integers(-32768, 32768) // (1 if name == "loud" else NT)))
             for _ in range(NT)]
    if name in ("edges", "loud", "n8", "n1"):
        rise = edge_segments(8, min(NS, 4), rise=True)
        fall = edge_segments(8, min(NS, 4), rise=False)
        etop = 32767
    elif name == "random":
        rise = [rand_seg(rng) for _ in range(NS)]
        fall = [rand_seg(rng) for _ in range(NS)]
        etop = int(rng.integers(-32768, 32768))
    elif name == "fall":                     # no rise: the first slot is the flat or the fall
        rise, fall, etop = [], edge_segments(6, 3, rise=False), 32767
    elif name == "flat":
        rise, fall, etop = [], [], 30000
    else:
        raise ValueError(name)
    pad = lambda s: s + [dict(gain=0, grate=0, gacc=0, len=0)] * (NS - len(s))
    env = dict(rise=[s for s in rise if s["len"]], fall=[s for s in fall if s["len"]], etop=etop)
    return tones, pad(rise), pad(fall), env


def schedule(K, NT, rng, env):
    Lr = sum(s["len"] for s in env["rise"]); Lf = sum(s["len"] for s in env["fall"])
    pulses, c = [], 5
    while c < K - 60:
        kind = rng.integers(0, 4)
        nclk = int({0: rng.integers(1, 4), 1: rng.integers(1, Lr + Lf + 3),
                    2: rng.integers(Lr + Lf, Lr + Lf + 40), 3: rng.integers(1, 120)}[kind])
        mask = int(rng.integers(0, 1 << NT))
        G = int(rng.choice([32767, -32768, int(rng.integers(-32768, 32768))]))
        php = int(rng.integers(0, 2**32))
        pulses.append((c, nclk, mask, G, php))
        gap = int(rng.choice([0, 0, nclk, nclk + int(rng.integers(1, 20))]))
        c += max(1, gap if gap else int(rng.integers(1, nclk + 1)))
    t = np.zeros(K, dtype=np.int64); v = int(rng.integers(0, 2**32)) & ~15
    for i in range(K):
        if rng.random() < 0.01:
            v = int(rng.integers(0, 2**32))
        t[i] = v; v = (v + 16) & M32
    return pulses, t


def run(work, name, NT=6, NS=4, K=1500, seed=1):
    rng = np.random.default_rng(seed)
    tones, rise, fall, env = make_config(name, NT, NS, rng)
    pulses, t = schedule(K, NT, rng, env)
    d = f"{work}/{name}"
    os.makedirs(d, exist_ok=True)
    for p in SRC:
        shutil.copy(p, d)
    cfg = ([tn["f"] for tn in tones] + [tn["phase"] for tn in tones] + [tn["gain"] & 0xFFFF for tn in tones]
           + [s["gain"] & 0xFFFF for s in rise + fall] + [s["grate"] & M32 for s in rise + fall]
           + [s["gacc"] for s in rise + fall] + [s["len"] for s in rise + fall] + [env["etop"] & 0xFFFF])
    with open(f"{d}/cfg.hex", "w") as f:
        f.write("\n".join(f"{x:08x}" for x in cfg) + "\n")
    st = np.zeros((K, 6), dtype=np.int64); st[:, 0] = t
    for c0, nclk, mask, G, php in pulses:
        st[c0] = [t[c0], 1, nclk, mask, G & 0xFFFF, php]
    with open(f"{d}/stim.hex", "w") as f:
        f.write("\n".join(f"{int(x):08x}" for x in st.reshape(-1)) + "\n")
    cmd = (f"cd {d} && xvlog -sv {' '.join(os.path.basename(p) for p in SRC)} > xvlog.log 2>&1 && "
           f"xelab -debug off -generic_top NT={NT} -generic_top NS={NS} -generic_top K={K} tb_mt_core "
           f"-s tb > xelab.log 2>&1 && xsim tb -R > xsim.log 2>&1")
    r = subprocess.run(["nice", "-n", "15", VSH, "bash", "-c", cmd])
    if r.returncode:
        print(f"[{name}] simulator failed, see {d}"); return False
    rows = [l.split() for l in open(f"{d}/out.txt")]
    xrows = [i for i, w in enumerate(rows) if "x" in "".join(w) or "z" in "".join(w)]
    rows = [[v.replace("x", "0").replace("z", "0") for v in w] for w in rows]
    got = np.array([[int(w[2][64 - 4 * (j + 1):64 - 4 * j], 16) for j in range(16)] for w in rows], dtype=np.int64)
    got = np.where(got >= 32768, got - 65536, got)
    gclip = np.array([int(w[0]) for w in rows], dtype=bool)
    gval = np.array([int(w[1]) for w in rows], dtype=bool)
    exp, eclip = mm.expected(pulses, K, t, tones, env)
    first_e = next(i for i in range(K) if exp[i].any())
    first_g = next(i for i in range(K) if got[i].any())
    lat = first_g - first_e
    n = K - lat
    ok = np.array_equal(got[lat:lat + n], exp[:n])
    okc = np.array_equal(gclip[lat:lat + n], eclip[:n])
    active = np.zeros(K, dtype=bool)
    for idx, (c0, nclk, *_r) in enumerate(pulses):
        e = c0 + nclk if idx + 1 == len(pulses) else min(c0 + nclk, pulses[idx + 1][0])
        active[c0:min(e, K)] = True
    okv = np.array_equal(gval[lat:lat + n], active[:n])
    xlate = [i for i in xrows if i >= first_g]
    ok = ok and not xlate
    bad = np.nonzero((got[lat:lat + n] != exp[:n]).any(axis=1))[0]
    print(f"[{name}] NT={NT} NS={NS}: latency {lat} clocks (input clock to output word); "
          f"words matching {n - len(bad)}/{n}; clip flag {'matches' if okc else 'DIFFERS'} "
          f"({int(eclip.sum())} clipped words); dvalid {'matches' if okv else 'DIFFERS'}; "
          f"{len(pulses)} pulses; X words {len(xrows)} (all before the first output word: {not xlate})")
    if len(bad):
        print("   first differing words (input clock):", bad[:10].tolist())
    return ok and okc and okv, lat


CONFIGS = {"edges": dict(), "random": dict(seed=2), "flat": dict(seed=3), "loud": dict(seed=4),
           "n8": dict(NT=8, seed=5), "n1": dict(NT=1, NS=2, seed=6),
           "fall": dict(seed=7)}

if __name__ == "__main__":
    work = sys.argv[1]
    names = sys.argv[2:] or list(CONFIGS)
    res = [run(work, n, **CONFIGS[n]) for n in names]
    lats = {r[1] for r in res if r}
    print("ALL BIT-EXACT" if all(r and r[0] for r in res) else "MISMATCH", "latencies", sorted(lats))
