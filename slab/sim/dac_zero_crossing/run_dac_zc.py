#!/usr/bin/env python3
"""Check the zero-crossing stage dac_zc (firmware/projects/slab_tprocv2_216/hdl/dac_zc.v) bit for
bit against a clock-level model, in xsim.

    python3 run_dac_zc.py WORKDIR

Configuration phases (written over AXI-Lite, then UPDATE), one every 700 clocks:
  0  everything off (reset): output = input delayed 6 clocks
  1  ch0 offset +37; ch1 RPDF dither k=3; ch2 TPDF k=5 gated by tvalid, offset -100; ch3 raw const -1
  2  ch0 offset +32767 (saturation); ch1 high-pass TPDF k=12; ch2 low-pass TPDF k=1; ch3 square -2/+1, P=3
  3  ch0 all off again; ch1 triangle -300..300, 4.5 LSB / 2 clocks, + TPDF k=2; ch2 dither on, k=0;
     ch3 triangle with C0 > C1 (holds C0)
  4  ch0 offset -32768 with dither k=12 RPDF (negative saturation); ch1 off; ch2 square P=0; ch3 off
  5  ch0 sign mode -1/0; ch1 sign mode -16/15 gated by tvalid; ch2 square -3/2 gated by tvalid;
     ch3 sign mode over triangle (sign wins) with offset +5
Every phase also checks that the bits are those of the model. Inputs: full-range random, small
values around 0, values near both rails; tvalid in windows.
"""
import os
import subprocess
import sys

import numpy as np

here = os.path.dirname(os.path.abspath(__file__))
repo = os.path.normpath(os.path.join(here, "../../.."))
HDL = os.path.join(repo, "firmware/projects/slab_tprocv2_216/hdl/dac_zc.v")
L, NCH = 16, 4
M32 = 0xffffffff


def ctrl(off=0, dith=0, gate=0, shape=0, k=0, raw=0, sign=0, rgate=0):
    return off | dith << 1 | gate << 2 | shape << 4 | k << 8 | raw << 12 | sign << 14 | rgate << 15


def raw_reg(c0, c1):
    return (c0 & 0xffff) | (c1 & 0xffff) << 16


PHASES = {
    1: {0: dict(ctrl=ctrl(off=1), off=37),
        1: dict(ctrl=ctrl(dith=1, shape=0, k=3), seed=1),
        2: dict(ctrl=ctrl(off=1, dith=1, gate=1, shape=1, k=5), off=-100, seed=0xdeadbeef),
        3: dict(ctrl=ctrl(raw=1), raw=raw_reg(-1, 0))},
    2: {0: dict(ctrl=ctrl(off=1), off=32767),
        1: dict(ctrl=ctrl(dith=1, shape=2, k=12), seed=7),
        2: dict(ctrl=ctrl(dith=1, shape=3, k=1)),
        3: dict(ctrl=ctrl(raw=2), raw=raw_reg(-2, 1), per=3)},
    3: {0: dict(ctrl=0, off=0),
        1: dict(ctrl=ctrl(raw=3, dith=1, shape=1, k=2), raw=raw_reg(-300, 300), step=0x48000),
        2: dict(ctrl=ctrl(dith=1, k=0)),
        3: dict(ctrl=ctrl(raw=3), raw=raw_reg(5, -5), step=0x10000)},
    4: {0: dict(ctrl=ctrl(off=1, dith=1, shape=0, k=12), off=-32768),
        1: dict(ctrl=0),
        2: dict(ctrl=ctrl(raw=2), raw=raw_reg(100, -100), per=0),
        3: dict(ctrl=0)},
    5: {0: dict(ctrl=ctrl(sign=1), raw=raw_reg(-1, 0)),
        1: dict(ctrl=ctrl(sign=1, rgate=1), raw=raw_reg(-16, 15)),
        2: dict(ctrl=ctrl(raw=2, rgate=1), raw=raw_reg(-3, 2), per=2),
        3: dict(ctrl=ctrl(raw=3, sign=1, off=1), raw=raw_reg(-7, 7), off=5, step=0x10000)},
}
REG = dict(ctrl=0x00, off=0x04, raw=0x08, per=0x0C, step=0x10, seed=0x14)


def write_cfg(path):
    """cfg.hex and, per channel, the list of shadow states at each UPDATE."""
    shadows = {c: [] for c in range(NCH)}
    cur = {c: dict(ctrl=0, off=0, raw=0, per=0, step=0, seed=0) for c in range(NCH)}
    with open(path, "w") as f:
        for ph in sorted(PHASES):
            for c, regs in PHASES[ph].items():
                for name, v in regs.items():
                    cur[c][name] = v & M32
                    f.write("%x %x %x\n" % (ph, 0x20 * c + REG[name], v & M32))
                f.write("%x %x %x\n" % (ph, 0x20 * c + 0x18, 1))
                shadows[c].append(dict(cur[c]))
    return shadows


def s16(x):
    x &= 0xffff
    return x - 0x10000 if x & 0x8000 else x


def s32(x):
    x &= M32
    return x - (1 << 32) if x & 0x80000000 else x


def xs32(x):
    a = (x ^ (x << 13)) & M32
    b = a ^ (a >> 17)
    return (b ^ (b << 5)) & M32


def seed_of(s, lane, ch):
    t = (s ^ (0x9E3779B9 * (lane + 1)) ^ (0x85EBCA6B * (ch + 1))) & M32
    return 0x6A09E667 if t == 0 else t


class Ch:
    """dac_zc_ch, register by register."""

    def __init__(self, ch):
        self.ch = ch
        self.cfg = dict(off_en=0, dith_en=0, gate=0, shape=0, raw=0, sign=0, rgate=0, k=0, off=0, c0=0, c1=0, per=0, step=0, seed=0)
        self.load_d = 0
        self.sq_lvl = 0; self.sq_cnt = 0; self.tri_acc = 0; self.tri_cand = 0; self.tri_dir = 0; self.tri_ph = 0
        self.raw_val = 0
        self.st = [0] * L; self.um = [0] * L; self.vm = [0] * L; self.um_pl = 0; self.dmax_r = 0
        self.x1 = [0] * L; self.v1 = 0; self.sign_act1 = 0; self.raw_act1 = 0; self.x2 = [0] * L; self.d2 = [0] * L; self.dith_on2 = 0
        self.s3 = [0] * L; self.d3 = [0] * L; self.s4 = [0] * L; self.y5 = [0] * L; self.y6 = [0] * L

    def edge(self, din, vin, load, shadow):
        c = self.cfg
        n = {}
        # configuration
        if load:
            sc = shadow["ctrl"]
            k = (sc >> 8) & 15
            n["cfg"] = dict(off_en=sc & 1, dith_en=(sc >> 1) & 1, gate=(sc >> 2) & 1, shape=(sc >> 4) & 3,
                            k=min(k, 12), raw=(sc >> 12) & 3, sign=(sc >> 14) & 1, rgate=(sc >> 15) & 1, off=s16(shadow["off"]), c0=s16(shadow["raw"]),
                            c1=s16(shadow["raw"] >> 16), per=shadow["per"] & 0xffffff, step=s32(shadow["step"]),
                            seed=shadow["seed"])
        mask = (1 << c["k"]) - 1
        # raw generator
        lo, hi = c["c0"] << 16, c["c1"] << 16
        if self.load_d:
            r = dict(sq_lvl=0, sq_cnt=0, tri_acc=lo, tri_cand=lo, tri_dir=0, tri_ph=0, raw_val=c["c0"])
        else:
            r = dict(sq_lvl=self.sq_lvl, sq_cnt=self.sq_cnt, tri_acc=self.tri_acc, tri_cand=self.tri_cand,
                     tri_dir=self.tri_dir, tri_ph=self.tri_ph)
            per_m1 = 0 if c["per"] == 0 else c["per"] - 1
            if self.sq_cnt == per_m1:
                r["sq_cnt"] = 0; r["sq_lvl"] = 1 - self.sq_lvl
            else:
                r["sq_cnt"] = (self.sq_cnt + 1) & 0xffffff
            r["tri_ph"] = 1 - self.tri_ph
            stp = c["step"] & 0x7fffffff          # 33-bit accumulator, unsigned 31-bit step: no wrap
            if not self.tri_ph:
                r["tri_cand"] = self.tri_acc - stp if self.tri_dir else self.tri_acc + stp
            elif not self.tri_dir:
                if self.tri_cand >= hi:
                    r["tri_acc"] = hi; r["tri_dir"] = 1
                else:
                    r["tri_acc"] = self.tri_cand
            else:
                if self.tri_cand <= lo:
                    r["tri_acc"] = lo; r["tri_dir"] = 0
                else:
                    r["tri_acc"] = self.tri_cand
            if c["raw"] == 2:
                r["raw_val"] = c["c1"] if self.sq_lvl else c["c0"]
            elif c["raw"] == 3:
                r["raw_val"] = s16(self.tri_acc >> 16) if c["c0"] < c["c1"] else c["c0"]
            else:
                r["raw_val"] = c["c0"]
        # dither sources
        if load:
            st = [seed_of(shadow["seed"], j, self.ch) for j in range(L)]
        else:
            st = [xs32(s) for s in self.st]
        um = [s & 0x1fff & mask for s in self.st]           # registered masked uniforms (timing)
        vm = [(s >> 16) & 0x1fff & mask for s in self.st]
        um_pl, dmax_r = self.um[L - 1], mask
        # datapath
        dmax = self.dmax_r
        x2, d2, s3, d3, s4, y5 = [], [], [], [], [], []
        for j in range(L):
            if self.sign_act1:
                x2.append(c["c0"] if self.x1[j] < 0 else c["c1"])
            elif self.raw_act1:
                x2.append(self.raw_val)
            else:
                x2.append(self.x1[j])
            u, v = self.um[j], self.vm[j]
            up = self.um_pl if j == 0 else self.um[j - 1]
            d = [2 * u - dmax, u - v, u - up, u + up - dmax][c["shape"]]
            d2.append(d)
            s3.append(self.x2[j] + (c["off"] if c["off_en"] else 0))
            d3.append(self.d2[j] if self.dith_on2 else 0)
            s4.append(self.s3[j] + self.d3[j])
            y5.append(max(-32768, min(32767, self.s4[j])))
        sign_act1 = int(c["sign"] and ((not c["rgate"]) or vin))
        raw_act1 = int((not c["sign"]) and c["raw"] != 0 and ((not c["rgate"]) or vin))
        dith_on2 = int(c["dith_en"] and c["k"] != 0 and ((not c["gate"]) or self.v1))
        # commit
        if "cfg" in n:
            self.cfg = n["cfg"]
        self.load_d = load
        for kk, vv in r.items():
            setattr(self, kk, vv)
        self.st, self.um, self.vm, self.um_pl, self.dmax_r = st, um, vm, um_pl, dmax_r
        self.y6 = self.y5
        self.y5, self.s4, self.d3, self.s3 = y5, s4, d3, s3
        self.d2, self.x2, self.dith_on2 = d2, x2, dith_on2
        self.x1, self.v1 = list(din), vin
        self.sign_act1, self.raw_act1 = sign_act1, raw_act1
        return [y & 0xffff for y in self.y6]



def run(work):
    os.makedirs(work, exist_ok=True)
    shadows = write_cfg(os.path.join(work, "cfg.hex"))
    for p in (HDL, os.path.join(here, "tb_dac_zc.sv")):
        open(os.path.join(work, os.path.basename(p)), "w").write(open(p).read())
    cmd = ("set -e; cd %s; xvlog -sv dac_zc.v tb_dac_zc.sv > xvlog.log; xelab -debug off tb_dac_zc -s tbz > xelab.log; "
           "xsim tbz -R > xsim.log" % work)
    subprocess.run(["/opt/xilinx/vivado-shell", "bash", "-c", cmd], check=True, cwd=repo)
    print(open(os.path.join(work, "xsim.log")).read().strip().splitlines()[-6:])
    return shadows


def lanes(h):
    v = int(h, 16)
    return [(v >> (16 * j)) & 0xffff for j in range(L)]


def check(work, shadows):
    rows = [l.split() for l in open(os.path.join(work, "zc_dump.txt"))]
    chans = [Ch(c) for c in range(NCH)]
    nload = [0] * NCH
    bad = [0] * NCH
    tot = [0] * NCH
    stats = {c: {} for c in range(NCH)}
    for n in range(len(rows) - 1):
        for c in range(NCH):
            din, vin, load, _ = rows[n][4 * c:4 * c + 4]
            ld = int(load)
            sh = shadows[c][nload[c]] if ld else None
            if ld:
                nload[c] += 1
            exp = chans[c].edge([s16(x) for x in lanes(din)], int(vin), ld, sh)
            got = lanes(rows[n + 1][4 * c + 3])
            tot[c] += L
            bad[c] += sum(a != b for a, b in zip(exp, got))
            ph = (n // 700)
            stats[c].setdefault(ph, []).extend(s16(x) for x in got)
    for c in range(NCH):
        print("channel %d: %d updates applied; %d of %d output samples differ from the model" % (c, nload[c], bad[c], tot[c]))
    # identity when off: phase 0, every channel
    ident = tot_id = 0
    for n in range(20, 690):
        for c in range(NCH):
            tot_id += L
            ident += lanes(rows[n + 6][4 * c + 3]) != lanes(rows[n][4 * c]) and 1 or 0
    print("phase 0 (all off): output = input 6 clocks earlier on all channels: %s" % ("yes" if ident == 0 else "NO (%d clocks differ)" % ident))
    return sum(bad) == 0 and ident == 0


if __name__ == "__main__":
    work = sys.argv[1]
    sh = run(work) if "--check-only" not in sys.argv else write_cfg(os.path.join(work, "cfg.hex"))
    ok = check(work, sh)
    print("PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)
