"""One loop of q2_follow against its exact model (qick_lib/qick/qick2/follow.py), and mutants the bench must catch.

    python follow_bench.py WORKDIR          (WORKDIR where the Vivado shell can read it, not under /home)
"""
import os
import shutil
import subprocess
import sys
from multiprocessing.pool import ThreadPool

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "qick_lib", "qick", "qick2"))
import follow as FM  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
HDL = os.path.normpath(os.path.join(HERE, "..", "..", "..", "firmware", "qick2", "hdl"))
VSH = os.environ.get("VIVADO_SHELL", "/opt/xilinx/vivado-shell")
KEYS1, KEYS2 = ("mix", "useq", "low", "fire", "k", "sh", "d", "hold"), ("pinc", "p0", "y0", "sp", "thh", "thl", "kp", "ki", "u0", "lo", "hi")
M = [("cos_phase", "ph <= phn;", "ph <= tf ? p0 + pinc : phn;"), ("mix_off", "!mix ? 18'sd65536 : n2", "n2"), ("cos_sign", "ph[31] ^ ph[30];", "ph[31];"), ("cos_mirror", "ph[30] ? ~ph[29:22]", "ph[30] ? -ph[29:22]"), ("quadrature", "useq ? tq : ti", "ti"),
     ("round", "28'(pr4 >>> 16)", "28'((pr4 + 32768) >>> 16)"), ("leak", "a + 44'(m5) - ak", "a + 44'(m5) - (ak >>> 1)"),
     ("preset", "begin a <= a0k;  y6 <= y0;  hc <= hold;", "begin a <= a0k;  hc <= hold;"), ("no_hold", "hc <= hold;", "hc <= '0;"),
     ("hold_1", "hc <= hc - 1;", "hc <= hc == 1 ? 1 : hc - 1;"), ("fire_off", "fe && v6", "v6"), ("polarity", "low ? y6 <= thl : y6 >= thh", "y6 >= thh"), ("edge", "low ? y6 <= thl", "low ? y6 < thl"),
     ("hyst", "su <= y6 >= thh ? 1'b1 : y6 <= thl ? 1'b0 : state", "su <= y6 >= thh"), ("fired_lost", "fu <= pend | fire", "fu <= pend"),
     ("pend_stays", "pend <= 1'b0; end\n      end", "end\n      end"), ("period", "n <= (n == d) ? '0", "n <= (n + 1 == d) ? '0"),
     ("setpoint", "29'(yu) - 29'(sp)", "29'(yu) + 29'(sp)"), ("sum_clamp", "zs < -ZM ? 48'(-ZM)", "zs < -ZM ? 48'(ZM)"), ("windup", "z <= zc;\n   end", "z <= zc;\n   end if (q[8]) z <= zc;"),
     ("clamp_lo", "us0 < 50'(lo) ? lo", "us0 < 50'(lo) ? hi"), ("sum_kept", "z <= '0;  q <= '0;", "q <= '0;"), ("stale_update", "z <= '0;  q <= '0;", "z <= '0;"),
     ("start_state", "state <= 1'b0;  fires", "fires"), ("early_bits", "assign bf = fu;", "assign bf = pend;"), ("shift", "w >>> sh", "w >>> sh[3:0]"), ("fires_kept", "fires <= '0;  y6 <= y0;", "y6 <= y0;")]


def stimulus(rng, nw=90):
    """[(config, gap, I, Q)]"""
    out = []
    for w in range(nw):
        n, k = int(rng.integers(20, 1500)), int(rng.integers(0, 16) if w % 3 == 0 else rng.integers(0, 8))
        A = 2.0 ** rng.uniform(8, 25.5)
        c = dict(FM.DEFAULT, mix=int(rng.integers(0, 2)), useq=int(rng.integers(0, 2)), low=int(rng.integers(0, 2)), fire=int(rng.integers(0, 5) > 0), k=k, sh=int(rng.integers(0, 32)),
                 d=int(rng.integers(15, 60)), hold=int(rng.choice([0, 1, 2, 7, 100])), pinc=int(rng.integers(0, 1 << 32)) if rng.random() < .5 else int(rng.integers(0, 1 << 26)),
                 p0=int(rng.integers(0, 1 << 32)))
        c["y0"], c["sp"] = int(rng.uniform(-A, A)), int(rng.uniform(-A, A))
        a, b = sorted(int(x) for x in rng.uniform(-.6 * A, .6 * A, 2))
        c["thl"], c["thh"] = (a, b) if rng.random() < .9 else (a, a)
        if rng.random() < .25:                              # thresholds on values that the filter takes exactly
            c.update(k=0, mix=0)
            c["thl"] = c["thl"] >> 6 << 6
        c["kp"], c["ki"] = (int(rng.integers(-(1 << 17), 1 << 17)) if rng.random() < .85 else 0 for _ in range(2))
        span = 2.0 ** rng.uniform(6, 31)
        c["u0"] = int(rng.uniform(-span, span))
        c["lo"], c["hi"] = sorted(int(np.clip(x, -(1 << 31), (1 << 31) - 1)) for x in rng.uniform(-2 * span, 2 * span, 2))
        level = np.repeat(rng.choice([-1., 1.], n // 200 + 1), 200)[:n] * A * .7
        z = [np.clip(level * q + A * rng.normal(size=n) * .5, -(1 << 26), (1 << 26) - 1).astype(int) for q in (1, -1)]
        if c["mix"] == 0 and c["k"] == 0:
            z = [v >> 6 << 6 for v in z]
            c["thh"] = max(c["thl"], c["thh"])
        if out and out[-1][1] < 40:                          # soon after the one before: with its settings
            c = out[-1][0]
        gap = int(rng.integers(1, 20)) if rng.random() < .5 and w < nw - 1 else 40
        if gap < 20 and rng.random() < .7:                   # an update on its way when the next window starts
            m = (n - 1) // (c["d"] + 1) * (c["d"] + 1) + 1 + int(rng.integers(0, 4))
            z, gap = [v[:m] for v in z] if 20 < m <= n else z, int(rng.integers(1, 6))
        out.append((c, gap, z[0], z[1]))
    # the sum at its bounds
    c = dict(FM.DEFAULT, k=0, d=15, ki=(1 << 17) - 1, kp=0, sh=16, hold=0)
    for s in (1, -1):
        out.append((c, 40, np.full(1400, s * ((1 << 26) - 1)), np.zeros(1400, int)))
    return out


def run(work, name, src, wins):
    d = os.path.join(work, name)
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "dut.sv"), "w").write(src)
    shutil.copy(os.path.join(HERE, "tb_follow_loop.sv"), d)
    with open(os.path.join(d, "stim.txt"), "w") as f:
        for c, gap, i, q in wins:
            f.write(" ".join(str(x) for x in [len(i), gap] + [c.get(k, 0) for k in KEYS1] + [c[k] for k in KEYS2]) + "\n")
            f.write("\n".join("%d %d" % x for x in zip(i, q)) + "\n")
    sh = "set -e; cd %s; xvlog -sv dut.sv tb_follow_loop.sv > v.log 2>&1; xelab -debug off tb_follow_loop -s snap > e.log 2>&1; xsim snap -R > x.log 2>&1" % d
    r = subprocess.run(["nice", "-n", "15", VSH, "bash", "-c", sh], capture_output=True, text=True)
    if r.returncode or not os.path.exists(os.path.join(d, "out.txt")):
        return "the simulation failed: see %s" % d, 0, 0
    return compare(os.path.join(d, "out.txt"), wins)


def compare(path, wins):
    """(first difference or None, updates compared, fires)"""
    rows = [ln.split() for ln in open(path)]
    marks = [i for i, x in enumerate(rows) if x[0] == "w"]
    if len(marks) != len(wins):
        return "%d windows of %d" % (len(marks), len(wins)), 0, 0
    want, nu, nf = [], 0, 0
    t0s = [int(rows[m][1]) for m in marks]
    ends = marks[1:] + [len(rows)]
    for j, (c, gap, i, q) in enumerate(wins):
        ups, fires = FM.run(c, q if c.get("useq") else i)
        dead = t0s[j + 1] + STOP if j + 1 < len(wins) else 1 << 60         # what is still in the law when the next window starts is dropped
        want += [(j, t0s[j] + u[0] + LAT) + tuple(u[1:]) for u in ups if t0s[j] + u[0] + LAT <= dead]
        f = [x[1] for x in rows[marks[j]:ends[j]] if x[0] == "f"]
        if gap >= 40 and f != [str(fires)]:
            return "window %d: %s fires, %d expected" % (j, f, fires), nu, nf
        nf += fires
    bits = {int(x[1]): x[2:] for x in rows if x[0] == "b"}               # the same bits, BITS clocks earlier
    for w in want:
        if bits.get(w[1] - BITS) != [str(v) for v in w[4:]]:
            return "window %d: bits %s, expected %s" % (w[0], bits.get(w[1] - BITS), w[4:]), nu, nf
    got = [x[1:] for x in rows if x[0] == "u"]
    for g, w in zip(got, want):
        if g != [str(v) for v in w[1:]]:
            return "window %d: %s, expected %s" % (w[0], " ".join(g), " ".join(map(str, w[1:]))), nu, nf
        nu += 1
    return (None if len(got) == len(want) else "%d updates, %d expected" % (len(got), len(want))), nu, nf


LAT = 17      # R clocks from a sample at the port to the clock in which the bench sees the update after it
BITS = 10     # the bits leave this many R clocks before the value
STOP = 7      # the latest update after a window's first sample that still belongs to the window before (same clock count)


def main():
    work, src = os.path.abspath(sys.argv[1]), open(os.path.join(HDL, "q2_follow.sv")).read()
    jobs = [("none%d" % s, None, None, s) for s in (1, 2, 3)] + [m + (1,) for m in M]
    bad = 0

    def job(a):
        name, old, new, seed = a
        if old and src.count(old) != 1:
            return name, "%d places match" % src.count(old), 0, 0, False
        r = run(work, name, src.replace(old, new) if old else src, stimulus(np.random.default_rng(seed)))
        return (name,) + r + ((r[0] is None) == (old is None) and "simulation failed" not in (r[0] or ""),)
    with ThreadPool(12) as p:
        for name, what, nu, nf, ok in p.imap(job, jobs if len(sys.argv) < 3 else jobs[:int(sys.argv[2])]):
            bad += not ok
            print("%-13s %s  %s" % (name, "ok   " if ok else "WRONG", what or "%d updates and %d fires equal" % (nu, nf)), flush=True)
    print("SUMMARY: %d problems" % bad)
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
