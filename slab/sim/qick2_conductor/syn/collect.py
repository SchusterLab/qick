"""Summarise OOC results: collect.py OUTROOT JOBLIST... > results/fpga.txt
One line per job: name, period, WNS, fmax = 1/(period - WNS), LUT, FF, BRAM tiles, DSP."""
import os
import re
import sys


def num(txt, pat):
    m = re.search(pat, txt, re.M)
    return m.group(1) if m else "-"


root = sys.argv[1]
PER = {}
for jl in sys.argv[2:]:
    for line in open(jl):
        f = line.split()
        if len(f) == 4 and not f[0].startswith('#'):
            PER[f[0]] = float(f[3])
print(f"{'job':28s} {'period':>7s} {'WNS':>7s} {'fmax':>7s} {'LUT':>6s} {'FF':>6s} {'BRAM':>5s} {'DSP':>4s}")
for name in sorted(os.listdir(root)):
    t = os.path.join(root, name, "timing.txt")
    u = os.path.join(root, name, "util.txt")
    if not os.path.exists(t):
        continue
    tt, ut = open(t).read(), open(u).read() if os.path.exists(u) else ""
    m = re.search(r"WNS\(ns\).*\n.*\n\s*(-?[\d.]+)", tt)
    wns = float(m.group(1)) if m else None
    per = PER.get(name, float('nan'))
    fmax = 1000.0 / (per - wns) if wns is not None and per == per else float("nan")
    lut = num(ut, r"^\|\s*CLB LUTs\*?\s*\|\s*(\d+)")
    ff = num(ut, r"^\|\s*CLB Registers\s*\|\s*(\d+)")
    bram = num(ut, r"^\|\s*Block RAM Tile\s*\|\s*([\d.]+)")
    dsp = num(ut, r"^\|\s*DSPs\s*\|\s*(\d+)")
    print(f"{name:28s} {per:7.3f} {wns if wns is not None else float('nan'):7.3f} {fmax:7.1f} {lut:>6s} {ff:>6s} {bram:>5s} {dsp:>4s}")
