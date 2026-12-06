#!/usr/bin/env python3
"""Bench of the DAC output options (firmware/qick2/hdl/q2_dacopt.sv + q2_sum.sv OPT = 1) against
the model qick.qick2.dacopt. Usage: check.py WORK_DIR  (xsim through the Vivado shell, niced).

Checks, per segment between APPLY writes:
- before any APPLY, after one of all-zero registers, and while only written (not applied), the
  OPT = 1 channel equals the OPT = 0 channel bit for bit (words and clip flag), same latency;
- with settings applied: every output word and clip flag equals the model (offset, dither of
  each shape and amplitude, saturation, raw constant and square waves of each half-period kind)
  from the clock the settings arrive (found once per APPLY within 0..23 G clocks of the write's
  start, then exact to the next APPLY); the tone-sum latency is that of OPT = 0;
- register read-back, ID, STATUS;
- the dither's statistics over long segments (mean, variance, lag-1 correlation) against
  dacopt.dither_stats.
Environment: DACOPT_RTL=dir with q2_dacopt.sv and q2_sum.sv (a mutant), VIVADO_SHELL.
"""
import os
import shutil
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO, "qick_lib"))
from qick.qick2 import dacopt as DO  # noqa: E402

VSH = os.environ.get("VIVADO_SHELL", "/opt/xilinx/vivado-shell")
RTL = os.environ.get("DACOPT_RTL", os.path.join(REPO, "firmware", "qick2", "hdl"))
K, L = 2, 16
R = DO.REG

# (name, amp, settings for encode or None = all zero, G clocks)
SEGMENTS = [
    ("idle", 1000, "none", 300),
    ("offset +1000", 1000, dict(offset=1000), 300),
    ("offset -32768, full-scale tones (saturation)", 32768, dict(offset=-32768), 300),
    ("offset +20000, half-scale tones (clip high)", 16000, dict(offset=20000), 300),
    ("written, not applied", 1000, "write_only", 300),
    ("offset -32768 + dither K10, full-scale tones (od beyond 16 bits)", 32768, dict(offset=-32768, dither=10, seed=3), 300),
    ("offset +32767 + lowpass dither K10, full-scale tones", 32768, dict(offset=32767, dither=10, shape="lowpass", seed=4), 300),
    ("dither K0 white", 200, dict(dither=0), 300),
    ("dither K3 highpass", 200, dict(dither=3, shape="highpass", seed=7), 300),
    ("dither K10 lowpass + offset -5", 30000, dict(dither=10, shape="lowpass", offset=-5, seed=0xDEADBEEF), 300),
    ("dither K5 white, seed = lane 0's constant", 50, dict(dither=5, seed=DO.GOLD), 300),
    ("dither K6 white long (statistics)", 1, dict(dither=6, seed=99), 4000),
    ("dither K6 highpass long (statistics)", 1, dict(dither=6, shape="highpass", seed=99), 4000),
    ("dither K6 lowpass long (statistics)", 1, dict(dither=6, shape="lowpass", seed=99), 4000),
    ("raw constant -1, full-scale tones (no clip flag)", 32768, dict(mode="const", codes=(-1, 0)), 200),
    ("raw square -1/0 half 1", 1000, dict(mode="square", codes=(-1, 0), half=1), 200),
    ("raw square 0/+1 half 2", 1000, dict(mode="square", codes=(0, 1), half=2), 200),
    ("raw square -N/N-1 half 4", 1000, dict(mode="square", codes=(-64, 63), half=4), 200),
    ("raw square FS/4 half 8", 1000, dict(mode="square", codes=(8191, 8192), half=8), 200),
    ("raw square -FS/2 half 16", 1000, dict(mode="square", codes=(-16385, -16384), half=16), 200),
    ("raw square full half 48 with dither on (ignored)", 1000,
     dict(mode="square", codes=(-32768, 32767), half=48, dither=4, offset=9), 300),
    ("raw square half 4096 (256 G)", 1000, dict(mode="square", codes=(100, -100), half=4096), 1200),
    ("raw ramp -40 -> +42, 4 codes per 3 G, hold", 1000, dict(mode="ramp", codes=(-40, 42), step=4, clocks=3), 300),
    ("raw ramp +12 <-> -12, 1 code per 2 G (the shortest), bounce", 1000, dict(mode="ramp", codes=(12, -12), step=1, clocks=2, bounce=True), 300),
    ("raw ramp full scale, 65535 codes per 5 G, bounce", 1000,
     dict(mode="ramp", codes=(-32768, 32767), step=65535, clocks=5, bounce=True), 300),
    ("raw ramp -41 <-> 40, 4 codes per 2 G, bounce (clamped at both ends)", 1000,
     dict(mode="ramp", codes=(-41, 40), step=4, clocks=2, bounce=True), 300),
    ("raw ramp 40 -> -42, 4 codes per 2 G, hold (clamped going down)", 1000,
     dict(mode="ramp", codes=(40, -42), step=4, clocks=2), 100),
    ("raw ramp, HALF 0 written directly (plays as 2 G per step), bounce", 1000,
     dict(mode="ramp", codes=(-5, 5), step=1, clocks=2, bounce=True, _regs=dict(HALF=0)), 100),
    ("raw ramp, HALF 1 written directly (plays as 2 G per step)", 1000,
     dict(mode="ramp", codes=(5, -5), step=1, clocks=2, _regs=dict(HALF=1)), 60),
    ("raw ramp A = B (hold)", 1000, dict(mode="ramp", codes=(-4, -4), step=8, clocks=2, bounce=True), 100),
    ("round14, tones near zero", 8, dict(round14=True), 400),
    ("round14 + offset -2 + dither K2, tones +-20000 (both clip ends)", 20000,
     dict(round14=True, offset=-2, dither=2, seed=5), 400),
    ("round14 at the clip edges: offset -32768, tones -2..0 (q = -8192 saturates)", 1,
     dict(round14=True, offset=-32768), 100),
    ("round14 at the clip edges: offset +32767, tones -2..0 (q = 8192 saturates)", 1,
     dict(round14=True, offset=32767), 100),
    ("round14 at the clip edges: offset -32766, tones -2..0 (s = -32764 saturates)", 1,
     dict(round14=True, offset=-32766), 100),
    ("round14 with raw square (round not applied)", 1000, dict(round14=True, mode="square", codes=(-1, 2), half=1), 100),
    ("all zero applied", 1000, "zero", 300),
    ("offset +3 again", 4, dict(offset=3), 300),
    ("all zero applied again", 1000, "zero", 300),
]


def enc(st):
    """Registers of a segment's settings; "_regs" overrides words after encoding (values the
    library refuses, e.g. a ramp's HALF 0 or 1, which the RTL plays as 2)."""
    if st == "zero":
        return DO.encode()
    st = dict(st)
    over = st.pop("_regs", {})
    r = DO.encode(**st)
    r.update(over)
    return r


def vectors():
    out = ["w 04 00000000"]
    for name, amp, st, n in SEGMENTS:
        out.append(f"amp {amp}")
        if st == "none":
            pass
        elif st == "write_only":
            r = DO.encode(dither=7, offset=-1234)
            out += [f"w {R['CTRL']:02x} {r['CTRL']:08x}", f"w {R['OFFSET']:02x} {r['OFFSET']:08x}",
                    f"r {R['CTRL']:02x}", f"r {R['OFFSET']:02x}", f"r {R['STATUS']:02x}"]
        else:
            r = enc(st)
            for k_ in ("CTRL", "OFFSET", "RAW", "HALF", "SEED", "STEP"):
                out.append(f"w {R[k_]:02x} {r[k_]:08x}")
            out += [f"r {R[k_]:02x}" for k_ in ("ID", "CTRL", "OFFSET", "RAW", "HALF", "SEED", "STEP")]
            out.append(f"w {R['APPLY']:02x} 00000001")
            out.append(f"r {R['STATUS']:02x}")
        out.append(f"g {n}")
    return out


def words(h, n):
    v = int(h, 16)
    return [((v >> (16 * i)) & 0xFFFF) - (0x10000 if (v >> (16 * i)) & 0x8000 else 0) for i in range(n)]


def run(work):
    os.makedirs(work, exist_ok=True)
    with open(os.path.join(work, "vec.txt"), "w") as f:
        f.write("\n".join(vectors()) + "\n")
    for fn in (os.path.join(RTL, "q2_dacopt.sv"), os.path.join(RTL, "q2_sum.sv"), os.path.join(HERE, "tb_dacopt.sv")):
        shutil.copy(fn, work)          # the Vivado container sees the work directory, not the repository
    script = (f"set -e; cd {work}; xvlog -sv q2_dacopt.sv q2_sum.sv tb_dacopt.sv > xvlog.log 2>&1 "
              "|| { grep -E 'ERROR' xvlog.log; exit 1; }; xelab -debug off tb_dacopt -s tb > xelab.log 2>&1 "
              "|| { grep ERROR xelab.log; exit 1; }; xsim tb -R -testplusarg VEC=vec.txt -testplusarg OUT=out.txt "
              "> xsim.log 2>&1 || { tail xsim.log; exit 1; }")
    subprocess.run(["nice", "-n", "15", VSH, "bash", "-c", script], check=True)


def check(work):
    C, applies, reads = [], [], []
    for line in open(os.path.join(work, "out.txt")):
        f = line.split()
        if f[0] == "c":
            if "x" in line:                 # before the registers' first clock
                continue
            C.append((int(f[1]), f[2], f[3], f[4], int(f[5]), int(f[6])))
        elif f[0] == "a":
            applies.append(int(f[1]))
        elif f[0] == "rd":
            reads.append((int(f[1], 16), int(f[2], 16)))
    clk0 = C[0][0]
    din = np.array([words(c[1], K * L) for c in C])
    dopt = np.array([words(c[2], L) for c in C])
    dref = np.array([words(c[3], L) for c in C])
    copt = np.array([c[4] for c in C])
    cref = np.array([c[5] for c in C])
    tsum = din.reshape(len(C), K, L).sum(axis=1)
    fails = []
    # latency of the plain channel
    lat = None
    for d_ in range(1, 8):
        y = np.clip(tsum[:-d_], -32768, 32767)
        if np.array_equal(y[100:], dref[d_ + 100:]):
            lat = d_
            break
    print(f"OPT = 0 channel: output = saturated tone sum {lat} G clocks later: {'ok' if lat else 'FAIL'}")
    if not lat:
        return ["latency"]
    # segments
    seg_applied = [s for s in SEGMENTS if s[2] not in ("none", "write_only")]
    if len(applies) != len(seg_applied):
        fails.append("apply count")
        print(f"APPLY writes {len(applies)}, segments {len(seg_applied)}: FAIL")
    starts = [a - clk0 for a in applies] + [len(C)]
    # before the first apply: equal to OPT = 0
    pre = slice(0, starts[0])
    ok = np.array_equal(dopt[pre], dref[pre]) and np.array_equal(copt[pre], cref[pre])
    print(f"before any APPLY ({starts[0]} clocks, idle and register writes): OPT = 1 equals OPT = 0: {'ok' if ok else 'FAIL'}")
    if not ok:
        fails.append("before apply")
    delays = []
    stats = {}
    for i, seg in enumerate(seg_applied):
        name, amp, st, n = seg
        regs = enc(st)
        a0, a1 = starts[i], starts[i + 1]
        found = None
        for dly in range(0, 24):
            c0 = a0 + dly                     # first G clock (row) whose output has the new settings
            od, re, rw, r4 = DO.sequence(regs, a1 - c0 + 1)
            good = True
            for row in range(c0, min(a1 + 3, len(C))):
                m = row - c0
                if m >= len(od):
                    break
                if row >= a1 and m >= 0:
                    # the next APPLY's arrival is checked by the next segment; stop at the earliest
                    break
                t = tsum[row - lat]
                y, cl = DO.output(t, od[m], re[m], rw[m], r4[m])
                if list(dopt[row]) != y or (row + 1 < len(C) and bool(copt[row + 1]) != cl):
                    good = False
                    break
            if good:
                found = dly
                break
        ok = found is not None
        delays.append(found)
        extra = ""
        if ok and st == "zero":
            seg_rows = slice(a0 + found, a1)
            same = np.array_equal(dopt[seg_rows], dref[seg_rows]) and np.array_equal(copt[seg_rows], cref[seg_rows])
            extra = f"; equal to OPT = 0: {'ok' if same else 'FAIL'}"
            ok = ok and same
        if ok and n >= 4000:
            # (the next segment's tone amplitude starts with its register writes, before its APPLY)
            rows = slice(a0 + found + 2, a1 - 600)
            d = (dopt[rows] - tsum[np.arange(a0 + found + 2, a1 - 600) - lat]).ravel()
            s = DO.dither_stats(st["dither"], st.get("shape", "white"))
            lag1 = float(np.corrcoef(d[:-1], d[1:])[0, 1])
            want1 = {"white": 0.0, "highpass": -0.5, "lowpass": 0.5}[st.get("shape", "white")]
            sd = s["rms"]
            okst = (abs(d.mean() - s["mean"]) < 5 * sd / np.sqrt(len(d)) + 0.01 and abs(d.var() / s["var"] - 1) < 0.05
                    and abs(lag1 - want1) < 0.03 and d.min() >= s["lo"] and d.max() <= s["hi"])
            stats[name] = (d.mean(), d.var(), s["var"], lag1)
            extra = (f"; samples {len(d)}: mean {d.mean():+.3f} (want {s['mean']:+.2f}), variance {d.var():.1f} "
                     f"(want {s['var']:.1f}), lag-1 correlation {lag1:+.3f} (want {want1:+.1f}), range "
                     f"[{d.min()}, {d.max()}] within [{s['lo']}, {s['hi']}]: {'ok' if okst else 'FAIL'}")
            ok = ok and okst
        print(f"{name}: {a1 - a0} clocks, settings arrive {found} G clocks after the APPLY write starts, then every "
              f"word and clip flag equals the model{extra}: {'ok' if ok else 'FAIL'}")
        if not ok:
            fails.append(name)
    # register reads
    exp = []
    for name, amp, st, n in SEGMENTS:
        if st == "none":
            continue
        if st == "write_only":
            r = DO.encode(dither=7, offset=-1234)
            exp += [(R["CTRL"], r["CTRL"]), (R["OFFSET"], r["OFFSET"]), (R["STATUS"], None)]
            continue
        r = enc(st)
        exp += [(R["ID"], DO.ID)] + [(R[k_], r[k_]) for k_ in ("CTRL", "OFFSET", "RAW", "HALF", "SEED", "STEP")]
        exp.append((R["STATUS"], None))
    okr = len(exp) == len(reads) and all(a == b and (w is None or w == v) for (a, w), (b, v) in zip(exp, reads))
    print(f"register reads: {len(reads)}, ID and read-back equal what was written: {'ok' if okr else 'FAIL'}")
    if not okr:
        fails.append("reads")
    st_vals = [v for (a, v) in reads if a == R["STATUS"]]
    print(f"STATUS after APPLY writes (pending bit): {sorted(set(st_vals))}")
    print(f"arrival delays: {sorted(set(d for d in delays if d is not None))} G clocks")
    return fails


def main():
    work = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "work_dacopt")
    if "--nosim" not in sys.argv:
        run(work)
    fails = check(work)
    print("RESULT", "ok" if not fails else "FAIL: " + "; ".join(fails))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
