"""Bit-exact check of qick2_readout (firmware/ip/qick2_readout_v1) against ro_model.py.

Builds a schedule of window records in sections, random input words (noise, tones at the
windows' frequencies, full-scale extremes) and random weights, runs xsim once per build
configuration, and compares every result record, result-bus bit, trace sample and fault
event, and the final flags and first fault, clock for clock.

    python check_rtl.py WORKDIR [CONFIG ...]     # configs: A A0 B B0 B2

Sections:
  lanes     a window starting at each lane, lengths 1..60 samples (isolated)
  lengths   lengths 1..24 samples at random lanes, and long windows (hundreds of clocks)
  chain     back-to-back windows, zero gap (each starts the clock after the last ends)
  dense     a one-clock window on every clock, then two-clock windows
  weights   windows with random complex weights (wen = 1) and thresholds near the result
  trace     windows with trace = 1
  faults    late (short notice), overlap (start inside the previous window), dropped
            (more records than the queue holds while the head waits)
WORKDIR must be visible inside the Vivado container (/tmp on the lab machine).
"""
import os
import subprocess
import sys

import numpy as np

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import ro_model as rm  # noqa: E402

CONFIGS = {   # name: (L, CPLX, W)
    "A": (8, 0, 1), "A0": (8, 0, 0), "B": (1, 1, 1), "B0": (1, 1, 0), "B2": (2, 1, 1),
}
NW, RSTC = 10, 1100
QD = int(os.environ.get("RO_QD", 4))   # record queue depth built and modelled (RO_QD=64: the deeper queue)
T0 = 0x11FFFF800          # = tb_ro.T0; 8 T wraps 2^32 inside the run
# RO_CORNERS=<seed>: corner values (inputs, weights, frequencies, phases, thresholds), 400 one-clock windows in a row.
# RO_T0: the system time at the start (default T0)
CORNERS = int(os.environ.get("RO_CORNERS", 0))
T0 = int(os.environ.get("RO_T0", str(T0)), 0)
rng = np.random.default_rng(CORNERS or 29)


def corner(r):
    m = (1 << 32) - 1
    r["pinc"] = [0, 1, m, 1 << 31, (1 << 31) - 1, (1 << 31) + 1, int(rng.integers(0, 8)) << 29, m - int(rng.integers(0, 1 << 24)),
                 int(rng.integers(1 << 31, 1 << 32))][int(rng.integers(0, 9))] & m
    b = int(rng.integers(0, 8)) << 29 if rng.random() < 0.6 else int(rng.integers(0, 1 << 11)) << 21
    r["phase"] = (b + int(rng.integers(-2, 3))) & m
    r["thr"] = int(rng.choice([0, (1 << 47) - 1, 1 << 47, (1 << 48) - 1]))
    return r


def u(v, bits):
    return int(v) & ((1 << bits) - 1)


def build(cfg):
    """Records keyed by bench cycle (t_now = T0 + cycle), sections."""
    L, dlo = cfg.L, rm.DLO
    recs, sections = {}, []
    tagn = [0]

    def rec(S, sub, n, **kw):
        tagn[0] += 1
        r = dict(S=T0 + S, sub=sub if L > 1 else 0, nm1=n - 1,
                 pinc=int(rng.integers(0, 1 << 32)), phase=int(rng.integers(0, 1 << 32)),
                 wen=0, waddr=int(rng.integers(0, 1 << NW)), thr=0, tag=tagn[0] & 0xFFFF,
                 trace=0)
        if CORNERS:
            r = corner(r)
        r.update(kw)
        return r

    def put(cyc, r):
        assert cyc not in recs, cyc
        recs[cyc] = r

    def clocks(sub, n):
        return (sub + n - 1) // L + 1

    # an on-time record arrives NOTICE cycles before its decision clock (S - dlo), so the
    # queue holds at most a few records
    NOTICE = 2
    S = RSTC + 10 + dlo + NOTICE        # start clock (cycle units) of the next window
    s0 = S

    def advance(sub, n, gap):
        nonlocal S
        S += clocks(sub, n) + gap

    def put_on_time(r):
        put(r["S"] - T0 - dlo - NOTICE, r)

    for sub in range(L):                # lanes
        n = int(rng.integers(1, 61))
        put_on_time(rec(S, sub, n)); advance(sub, n, 3)
    sections.append(("lanes", s0, S)); s0 = S
    for n in list(range(1, 25)) + [300 * L + 5, 97 * L, 513]:   # lengths
        sub = int(rng.integers(0, L))
        put_on_time(rec(S, sub, n)); advance(sub, n, 2)
    sections.append(("lengths", s0, S)); s0 = S
    for _ in range(30):                 # chain: next window starts the clock after
        sub = int(rng.integers(0, L)); n = int(rng.integers(1, 6 * L))
        put_on_time(rec(S, sub, n)); advance(sub, n, 0)
    S += 2
    sections.append(("chain", s0, S)); s0 = S
    for _ in range(400 if CORNERS else 60):   # dense: one-clock windows on every clock
        n = int(rng.integers(1, L + 1)); sub = int(rng.integers(0, L - n + 1))
        put_on_time(rec(S, sub, n)); advance(sub, n, 0)
    for _ in range(30):                 # two-clock windows
        put_on_time(rec(S, 0, 2 * L)); advance(0, 2 * L, 0)
    S += 2
    sections.append(("dense", s0, S)); s0 = S
    for _ in range(40):                 # weights, thresholds
        sub = int(rng.integers(0, L)); n = int(rng.integers(1, 40 * L))
        r = rec(S, sub, n, wen=1 if cfg.W else 0)
        r["thr"] = u(int(rng.integers(-(1 << 22), 1 << 22)) * n // L, 48)
        put_on_time(r); advance(sub, n, int(rng.integers(0, 3)))
    sections.append(("weights", s0, S)); s0 = S
    for _ in range(12):                 # trace
        sub = int(rng.integers(0, L)); n = int(rng.integers(1, 12 * L))
        put_on_time(rec(S, sub, n, trace=1, wen=int(rng.random() < 0.5) if cfg.W else 0))
        advance(sub, n, int(rng.integers(0, 2)))
    sections.append(("trace", s0, S)); s0 = S
    # faults: records sent with too little notice (late), starting inside the previous
    # window (overlap), and a burst while the head waits far ahead (dropped)
    c = S - dlo + 10
    S = c + dlo + 30
    for k in range(6):                  # late: arrival at S2 - dlo + k, k = 0..3 (on time needs <= S2 - dlo - 1)
        n = 3 * L
        put(c, rec(S, 0, n))
        S2 = S + 3 + 5
        kk = int(rng.integers(0, 4))
        put(S2 - dlo + kk, rec(S2, int(rng.integers(0, L)), L))
        c = S2 - dlo + kk + 8; S = c + dlo + 30
    for k in range(4):
        n = 10 * L
        put(S - dlo - 5, rec(S, 0, n))
        put(S - dlo - 4, rec(S + int(rng.integers(1, 10)), int(rng.integers(0, L)), 2 * L))   # overlap
        S += 10 + 2 + 6
    c = S - dlo
    c += 10; S = c + 400
    for k in range(QD + 3):             # burst: head waits 400 clocks; QD fit, 3 dropped
        put(c, rec(S + 4 * k, 0, 2 * L)); c += 1
    S += 4 * (QD + 3) + 10
    sections.append(("faults", s0, S))
    return recs, sections, S + 60


def inputs(cfg, recs, NC):
    """Input words for cycles 0..NC-1: noise + tones at some windows' frequencies."""
    L = cfg.L
    shape = (NC, L, 2) if cfg.CPLX else (NC, L)
    x = rng.normal(0, 3000, shape)
    n = (np.arange(NC) * L)[:, None] + np.arange(L)[None, :]
    for r in list(recs.values())[::5]:
        f = r["pinc"] / 2**32
        a = rng.uniform(2000, 12000)
        ph = rng.uniform(0, 2 * np.pi)
        if cfg.CPLX:
            x[..., 0] += a * np.cos(2 * np.pi * f * n + ph)
            x[..., 1] += a * np.sin(2 * np.pi * f * n + ph)
        else:
            x += a * np.cos(2 * np.pi * f * n + ph)
    x = np.clip(np.round(x), -32768, 32767).astype(np.int64)
    ext = rng.random(shape) < 0.01                       # full-scale extremes
    x[ext] = rng.choice([-32768, 32767], int(ext.sum()))
    if CORNERS:                                          # full scale: random signs, or the signs that add up most
        x = rng.choice([32767, -32768, -32768, 32767, -32767, 0], shape).astype(np.int64)
        for r in recs.values():
            q = (r["sub"] + r["nm1"]) // L
            c0 = r["S"] - T0
            if c0 < 0 or c0 + q >= NC or rng.random() < 0.3:
                continue
            nn = (L * (r["S"] + np.arange(q + 1)))[:, None] + np.arange(L)[None, :]
            c, s = rm.carrier((r["pinc"] * (nn & 0xFFFFFFFF) + r["phase"]) & 0xFFFFFFFF)
            f = lambda v, sg: np.where(v * sg >= 0, 32767, -32768)
            sg = int(rng.choice([1, -1]))
            if cfg.CPLX:
                a, b = (c, s) if rng.random() < 0.5 else (-s, c)
                x[c0:c0 + q + 1, :, 0] = f(a, sg); x[c0:c0 + q + 1, :, 1] = f(b, sg)
            else:
                x[c0:c0 + q + 1] = f(c if rng.random() < 0.5 else s, sg)
    return x


def run(name, work):
    L, CPLX, W = CONFIGS[name]
    cfg = rm.Cfg(L=L, CPLX=CPLX, W=W, NW=NW, QD=QD)
    recs, sections, NC = build(cfg)
    x = inputs(cfg, recs, NC)
    wmem = [u(int(rng.integers(-32768, 32768)), 16) | (u(int(rng.integers(-32768, 32768)), 16) << 16)
            for _ in range(1 << NW)]
    for i in rng.integers(0, 1 << NW, 20):              # some full-scale weights
        wmem[int(i)] = u(-32768, 16) | (u(32767, 16) << 16)
    if CORNERS:
        wmem = [u(int(rng.choice([32767, -32768])), 16) | (u(int(rng.choice([32767, -32768])), 16) << 16) for _ in range(1 << NW)]
    # thresholds exactly at the result: a model pre-pass gives each window's I (the threshold
    # does not change I), then a third of the threshold windows get thr = I and a third I + 1
    pre = rm.run(x, T0, {T0 + c: r for c, r in recs.items()}, wmem, cfg, NC + 40)
    i_of = {r["tag"]: r["I"] for _, r in pre["res"]}
    thr_recs = [r for _, r in sorted(recs.items()) if r["thr"] != 0 and r["tag"] in i_of]
    for j, r in enumerate(thr_recs):
        if j % 3 < 2:
            r["thr"] = u(i_of[r["tag"]] + (j % 3), 48)
    d = os.path.join(work, name)
    os.makedirs(d, exist_ok=True)
    with open(f"{d}/x.hex", "w") as f:
        for t in range(NC):
            w = 0
            for k in range(L):
                if CPLX:
                    w |= (u(x[t, k, 0], 16) << (32 * k)) | (u(x[t, k, 1], 16) << (32 * k + 16))
                else:
                    w |= u(x[t, k], 16) << (16 * k)
            f.write(f"{w:x}\n")
    with open(f"{d}/rec.hex", "w") as f:
        for t in range(NC):
            if t in recs:
                r = recs[t]
                w = (1 | u(r["S"], 48) << 1 | u(r["sub"], 3) << 49 | u(r["nm1"], 24) << 52 |
                     u(r["pinc"], 32) << 76 | u(r["phase"], 32) << 108 | r["wen"] << 140 |
                     u(r["waddr"], NW) << 141 | u(r["thr"], 48) << (141 + NW) |
                     u(r["tag"], 16) << (189 + NW) | r["trace"] << (205 + NW))
            else:
                w = 0
            f.write(f"{w:x}\n")
    with open(f"{d}/w.hex", "w") as f:
        for v in wmem:
            f.write(f"{v:08x}\n")
    src = os.path.normpath(os.path.join(here, "../../../firmware/ip/qick2_readout_v1/src"))
    for fn in ["qick2_ro_pkg.sv", "qick2_ro_tone.sv", "qick2_readout.sv"]:
        subprocess.run(["cp", os.environ["RO_TONE"] if fn == "qick2_ro_tone.sv" and "RO_TONE" in os.environ else f"{src}/{fn}", d], check=True)
    subprocess.run(["cp", f"{here}/tb_ro.sv", d], check=True)
    gen = " ".join(f"-generic_top {k}={v}" for k, v in
                   dict(L=L, CPLX=CPLX, W=W, NW=NW, QD=QD, NC=NC, RSTC=RSTC, T0=f"48'h{T0:012x}".replace("'", "\\'")).items())
    script = (f"set -e; cd {d}; xvlog -sv qick2_ro_pkg.sv qick2_ro_tone.sv qick2_readout.sv tb_ro.sv $XILINX_VIVADO/data/verilog/src/glbl.v > xvlog.log; "
              f"xelab -debug off {gen} tb_ro glbl -L unisims_ver -s tb > xelab.log; xsim tb -R > xsim.log")
    for attempt in range(2):
        rr = subprocess.run(["nice", "-n", "15", "/opt/xilinx/vivado-shell", "bash", "-c", script])
        if rr.returncode == 0:
            break
    got = {"R": [], "B": [], "T": [], "F": [], "S": None, "X": []}
    def num(v):          # an X or Z digit in a logged value is kept as text and flagged
        try:
            return int(v)
        except ValueError:
            got["X"].append(v)
            return v
    for line in open(f"{d}/out.txt"):
        p = line.split()
        if p[0] == "S":
            got["S"] = [num(v) for v in p[1:]]
        else:
            got[p[0]].append(tuple(num(v) for v in p[1:]))
    # model; bench arrivals keyed by t_now
    arr = {T0 + c: r for c, r in recs.items()}
    m = rm.run(x, T0, arr, wmem, cfg, NC + 40)
    M48 = (1 << 48) - 1                                  # (times are 48-bit counters: RO_T0 near the wrap)
    exp_R = [(t & M48, r["tag"], r["seq"], r["A"] & M48, r["I"], r["Q"], r["bit"], r["late"], r["ovl"])
             for t, r in m["res"]]
    exp_B = [(t & M48, b["bit"], b["tag"]) for t, b in m["rb"]]
    exp_T = [(t & M48, s["I"], s["Q"], s["tag"], s["first"], s["last"]) for t, s in m["tr"]]
    exp_F = sorted((t & M48, k) for k, t, _ in m["faults"])
    ff = m["ff"]
    exp_S = [m["flags"][1], m["flags"][2], m["flags"][3], int(ff is not None),
             ff["kind"] if ff else 0, ff["time"] & M48 if ff else 0, ff["tag"] if ff else 0]
    ok = True
    print(f"[{name}] L={L} CPLX={CPLX} W={W}: lat res/rb {cfg.lat('res')}, trace {cfg.lat('tr')}, "
          f"decision lead {rm.DLO}")
    for key, exp in (("R", exp_R), ("B", exp_B), ("T", exp_T), ("F", exp_F)):
        g = sorted(got[key]) if key == "F" else got[key]
        same = g == exp
        ok &= same
        nm = sum(1 for a, b in zip(g, exp) if a == b)
        print(f"    {key}: {len(g)} events from the RTL, {len(exp)} from the model: "
              f"{'all identical' if same else f'DIFFER ({nm} equal in order)'}")
        if not same:
            for a, b in zip(g, exp):
                if a != b:
                    print("      first difference: rtl", a, " model", b)
                    break
    same = got["S"] == exp_S
    ok &= same and not got["X"]
    print(f"    flags/first fault: rtl {got['S']} model {exp_S}: {'identical' if same else 'DIFFER'}"
          f"{'; X values seen' if got['X'] else ''}")
    # per-section coverage
    starts = m["starts"]
    for sname, a, b in sections:
        nwin = sum(1 for t, _ in starts if T0 + a <= t < T0 + b)
        print(f"    {sname:8s} clocks {a}-{b}: {nwin} windows")
    nf = {k: sum(1 for kk, _, _ in m["faults"] if kk == k) for k in (1, 2, 3)}
    print(f"    faults in the schedule: late {nf[1]}, overlap {nf[2]}, dropped {nf[3]}")
    thr_of = {r["tag"]: r["thr"] for r in recs.values()}
    eq = sum(1 for _, r in m["res"] if thr_of.get(r["tag"]) == u(r["I"], 48))
    eq1 = sum(1 for _, r in m["res"] if thr_of.get(r["tag"]) == u(r["I"] + 1, 48))
    ty = [abs(v) for _, s in m["tr"] for v in (s["I"], s["Q"])]
    print(f"    largest trace value {max(ty, default=0)} (of 2^24 = {1 << 24} at L (CPLX + 1) = 8)")
    print(f"    thresholds: {eq} windows with thr = I, {eq1} with thr = I + 1")
    return ok


if __name__ == "__main__":
    work = os.path.abspath(sys.argv[1])
    names = sys.argv[2:] or list(CONFIGS)
    os.makedirs(work, exist_ok=True)
    try:
        allok = all([run(nm, work) for nm in names])
    except Exception as e:   # a run that cannot be compared is a failure, never a pass
        print(f"check failed: {e!r}")
        allok = False
    print("ALL CONFIGURATIONS BIT-EXACT" if allok else "MISMATCH")
