"""q2_bits (readout results to the players, with derived bits) against the emulator's rule for it
(top_emu.Q2Emu._player_bits), and mutants it must catch.

    python bits_bench.py WORKDIR

Random segments: windows from four readouts in the same and in neighbouring cycles, second bits, random masks,
parity and at-least entries, entries that write the same bit, bits that repeat before their entry is full.
"""
import os
import subprocess
import sys
import types
from multiprocessing.pool import ThreadPool

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO, "qick_lib"))
from qick.qick2 import top_emu                                                     # noqa: E402

SRC = os.path.join(REPO, "firmware", "qick2", "hdl", "q2_bits.sv")
VSH = os.environ.get("VIVADO_SHELL", "/opt/xilinx/vivado-shell")
NR, KD, NT = 4, 4, 3
BUS = top_emu.RO_BITS_G - 3      # the emulator counts from the result bus; here the bits enter 3 G before they leave
M = [
    ("direct_mask", "(we2 & cg[15:0]) | dwe", "we2 | dwe"),
    ("second_off", "sb_v & {NR{cg[31]}}", "sb_v"),
    ("second_index", "sv[r] && si[4*r +: 4] == 4'(i)", "sv[r] && fi[4*r +: 4] == 4'(i)"),
    ("mask", "h <= we2 & mask;", "h <= we2;"),
    ("late_value", "(h[i] ? hd[i] : v[i])", "(h[i] && !f[i] ? hd[i] : v[i])"),
    ("no_restart", "f <= (all || !en) ? ~mask : fn;", "f <= !en ? ~mask : fn;"),
    ("parity", "der[k][24] ? n[0]", "der[k][24] ? n[1]"),
    ("at_least", "n >= der[k][20:16]", "n > der[k][20:16]"),
    ("count", "3'(v[4*j+3])", "3'(v[4*j+2])"),
    ("one_player", "((we2 & cg[15:0]) | dwe)", "((we2 & cg[15:0]) | (i == 2 ? 16'd0 : dwe))"),
    ("derived_wins", "(wd2 & ~dwe) | dwd", "wd2 | dwd"),
    ("no_repeat_flag", "if (en && |(h & f)) rep[k] <= 1'b1;", ""),
    ("repeat_stays", "if (cl[2] ^ cl[1]) rep[k] <= 1'b0;", ""),
    ("readout_3", "for (int r = 0; r < NR; r++) begin", "for (int r = 0; r < NR - 1; r++) begin"),
]


def stimulus(rng, nseg=30, n=400):
    """[(ctrl, der, [per cycle: {readout: (first (index, bit), second (index, bit) or None)}])]"""
    out = []
    for _ in range(nseg):
        width = int(rng.choice([4, 8, 16]))
        der = []
        for _ in range(KD):
            m = int(rng.integers(1, 1 << width))
            der.append(m | int(rng.integers(0, bin(m).count("1") + 2)) << 16 | int(rng.integers(0, 2)) << 24 | int(rng.integers(0, 16)) << 28)
        ctrl = int(rng.integers(0, 1 << 20)) | int(rng.integers(0, 2)) << 31
        rate, cyc = rng.choice([0.05, 0.3, 1.0]), []
        for _ in range(n):
            c = {}
            for r in range(NR):
                if rng.random() < rate:
                    c[r] = ((int(rng.integers(0, width)), int(rng.integers(0, 2))),
                            (int(rng.integers(0, width)), int(rng.integers(0, 2))) if rng.random() < 0.4 else None)
            cyc.append(c)
        out.append((ctrl, der, cyc))
    return out


def run(work, name, src, segs):
    d = os.path.join(work, name)
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "q2_bits.sv"), "w").write(src)
    with open(os.path.join(d, "stim.txt"), "w") as f:
        f.write("r 0\nr 4\n")
        for ctrl, der, cyc in segs:
            f.write("w 8 0\n" + "".join("w %x %x\n" % (16 + 4 * k, x) for k, x in enumerate(der)) + "w c 0\nw 8 %x\nr c\ns %d\n" % (ctrl, len(cyc)))
            for c in cyc:
                fv = fb = sv = sb = fi = si = 0
                for r, (a, b) in c.items():
                    fv |= 1 << r
                    fi |= a[0] << 4 * r
                    fb |= a[1] << r
                    if b:
                        sv |= 1 << r
                        si |= b[0] << 4 * r
                        sb |= b[1] << r
                f.write("%x\n" % (fv | fb << NR | sv << 2 * NR | sb << 3 * NR | fi << 4 * NR | si << 8 * NR))
            f.write("r c\n")
    sh = ("set -e; cd %s; xvlog -sv q2_bits.sv %s/tb_bits.sv > v.log 2>&1; xelab -debug off tb_bits -s snap > e.log 2>&1; xsim snap -R > x.log 2>&1" % (d, HERE))
    subprocess.run(["nice", "-n", "15", VSH, "bash", "-c", sh], check=True, capture_output=True)
    return compare(os.path.join(d, "out.txt"), segs)


def compare(path, segs):
    """(first difference or None, writes compared, repeats seen)"""
    got = [ln.split() for ln in open(path)]
    if [x[2] for x in got[:2]] != ["51324249", "00%02x%02x%02x" % (KD, NR, NT)]:
        return "ID or INFO %s" % got[:2], 0, 0
    marks = [i for i, x in enumerate(got) if x[0] == "s"]
    nw = nrep = 0
    for j, (ctrl, der, cyc) in enumerate(segs):
        t0, end = int(got[marks[j]][1]), marks[j + 1] if j + 1 < len(marks) else len(got)
        if int(got[marks[j]][2]) != ctrl >> 31 or int(got[marks[j] - 1][2], 16):
            return "segment %d: second bits or STATUS before it" % j, nw, nrep
        rows = [x for x in got[marks[j] + 1:end] if x[0] == "w"]
        have = [{} for _ in range(NT)]
        for _, t, p, e, v in rows:
            for b in range(16):
                if int(e, 16) >> b & 1:
                    have[int(p)][(int(t) - t0, b)] = int(v, 16) >> b & 1
        wins = [types.SimpleNamespace(tag=0x8000 | a[0] | (0x2000 | b[0] << 9 if b else 0), bit=a[1], bit2=b[1] if b else 0, bit_at_g=t - BUS)
                for t, c in enumerate(cyc) for a, b in c.values()]
        want = {(t, b): v for t, b, v in top_emu.Q2Emu._player_bits(types.SimpleNamespace(_bits=dict(ctrl=ctrl, der=der)), wins)}
        for p in range(NT):
            if have[p] != want:
                x = sorted(set(have[p].items()) ^ set(want.items()))[0]
                return "segment %d player %d: first difference %s (RTL has it: %s)" % (j, p, x, x in have[p].items()), nw, nrep
        nw += len(want)
        rep = 0
        for k, d in enumerate(der):
            seen, m = set(), d & 0xFFFF
            for c in cyc if ctrl >> (16 + k) & 1 else []:
                hit = {i for a, b in c.values() for i in [a[0]] + ([b[0]] if b and ctrl >> 31 else []) if m >> i & 1}
                rep |= bool(hit & seen) << k
                seen |= hit
                if len(seen) == bin(m).count("1"):
                    seen = set()
        st = [x for x in got[marks[j] + 1:end] if x[0] == "r"][0]
        if int(st[2], 16) != rep:
            return "segment %d: STATUS %s, repeats %x" % (j, st[2], rep), nw, nrep
        nrep += bin(rep).count("1")
    return None, nw, nrep


def main():
    work, src = os.path.abspath(sys.argv[1]), open(SRC).read()
    jobs = [("none%d" % s, None, None, s) for s in (1, 2)] + [m + (1,) for m in M]
    problems = 0

    def job(a):
        name, old, new, seed = a
        if old and src.count(old) != 1:
            return name, "%d places match" % src.count(old), 0, 0, False
        r = run(work, name, src.replace(old, new) if old else src, stimulus(np.random.default_rng(seed)))
        return (name,) + r + ((r[0] is None) == (old is None),)
    with ThreadPool(6) as p:
        for name, what, nw, nr, ok in p.imap(job, jobs):
            problems += not ok
            print("%-15s %s  %s" % (name, "ok   " if ok else "WRONG", what or "%d writes per player and %d repeat flags equal" % (nw, nr)), flush=True)
    print("SUMMARY: %d runs, %d problems" % (len(jobs), problems))
    return bool(problems)


if __name__ == "__main__":
    sys.exit(main())
