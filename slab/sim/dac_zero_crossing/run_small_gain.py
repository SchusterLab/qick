#!/usr/bin/env python3
"""Small-gain audit of the full-speed generators (B9 / F7, slab/notes/dac-zero-crossing.md).

    python3 run_small_gain.py WORKDIR [--quick]

Plays constant-amplitude pulses through axis_signal_gen_v6 (with the real DDS Compiler 6.0
simulation model, generated from the IP's .xci by Vivado) and axis_sg_b_v1 (COMPAT_HALF 1,
as in the -sgb images) in xsim, at gain registers 0..64 and a few large ones, both signs,
phases 0/90/180/270 degrees, three frequencies (exactly fs/4 and fs/8, and 600 MHz, which
is incommensurate with the sample rate), outsel "dds" (const pulses) and "product" (a flat
envelope). Then:

1. v6 bit-exact check: the output words are recomputed from the dumped raw DDS outputs with
   the RTL's arithmetic (signal_gen.v: product [31:16], gain [30:15], both floors) and must
   match on every active sample.
2. Per pulse: DC (mean, in LSB16), the fundamental's in-phase and quadrature error against
   the ideal g * A (LSB16), odd symmetry (pulse at phase p+180 versus -pulse at p), codes
   used; and the same after the RF-DAC's 14-bit step (both truncation and rounding of the two
   LSBs, since PG269 does not say which).
3. Summary lines: the largest digital "floor" (fundamental error in gain-register units at
   gains 1..40), to compare with the measured 75 units.

Needs /opt/xilinx/vivado-shell (Vivado 2024.1). About 10 minutes for the full set.
"""
import os
import subprocess
import sys

import numpy as np

here = os.path.dirname(os.path.abspath(__file__))
repo = os.path.normpath(os.path.join(here, "../../.."))
fw = os.path.join(repo, "firmware")
v6 = os.path.join(fw, "ip/axis_signal_gen_v6/src")
bsrc = os.path.join(fw, "ip/axis_sg_b_v1/src")
VSH = "/opt/xilinx/vivado-shell"


def sh(cmd):
    # apptainer binds the current directory, not /home/projects: run from inside the checkout
    subprocess.run([VSH, "bash", "-c", cmd], check=True, cwd=repo)


def ensure_dds_model(work):
    """Vivado-generated simulation wrapper of v6's dds_compiler_0 (cached in WORKDIR/ip)."""
    out = os.path.join(work, "ip/dds_compiler_0.vhd")
    if os.path.exists(out):
        return out
    ipd = os.path.join(work, "ip")
    os.makedirs(ipd, exist_ok=True)
    tcl = os.path.join(ipd, "gen.tcl")
    with open(tcl, "w") as f:
        f.write("create_project -in_memory -part xczu49dr-ffvf1760-2-e\n"
                "import_ip %s/dds_compiler_0/dds_compiler_0.xci\n"
                "catch {upgrade_ip [get_ips]}\n"
                "generate_target simulation [get_ips] -force\n"
                "set f [lindex [get_files -of_objects [get_files dds_compiler_0.xci] *sim/dds_compiler_0.vhd] 0]\n"
                "file copy -force $f %s\n" % (v6, out))
    sh("cd %s && vivado -mode batch -nojournal -nolog -source gen.tcl > gen.log 2>&1" % ipd)
    return out


def word(freq, phase, addr, gain, nsamp, outsel=0, mode=0, stdysel=1, phrst=1):
    return (freq | phase << 32 | addr << 64 | (gain & 0xffff) << 96 | nsamp << 128 |
            outsel << 144 | mode << 146 | stdysel << 147 | phrst << 148)


FS = 9584.64
FREQS = {"fs/4": 1 << 30, "fs/8": 1 << 29, "600MHz": int(round(600.0 / FS * 2**32))}
PHASES = {0: 0, 90: 1 << 30, 180: 1 << 31, 270: 3 << 30}
OUTSEL = {"dds": 1, "product": 0}
ENV_I = 32766       # flat envelope for the product path (the library's maxv)
NSAMP = 32          # clocks per pulse (512 samples)
GAP = 16


def stimulus(quick):
    gains = list(range(0, 65)) + [-1, -2, -3, -4, -8, -16, -40, 100, 1000, 8192, 32766]
    if quick:
        gains = [0, 1, 2, 3, 4, 8, 16, 40, -1, -4, 1000, 32766]
    pulses = []
    for osel in OUTSEL:
        for fname in FREQS:
            for ph in PHASES:
                for g in gains:
                    pulses.append(dict(outsel=osel, freq=fname, phase=ph, gain=g))
    return pulses


def lanes(h, n=16, bits=16):
    v = int(h, 16)
    a = np.array([(v >> (bits * j)) & ((1 << bits) - 1) for j in range(n)], dtype=np.int64)
    return np.where(a >= 1 << (bits - 1), a - (1 << bits), a)


def run(work, quick):
    os.makedirs(work, exist_ok=True)
    dds = ensure_dds_model(work)
    pulses = stimulus(quick)
    with open(os.path.join(work, "env.hex"), "w") as f:
        for _ in range(NSAMP * 16):
            f.write("%08x\n" % (ENV_I & 0xffff))
    with open(os.path.join(work, "waves.hex"), "w") as f:
        for k, p in enumerate(pulses):
            w = word(FREQS[p["freq"]], PHASES[p["phase"]], 0, p["gain"], NSAMP, outsel=OUTSEL[p["outsel"]])
            f.write("%08x %040x\n" % (50 + k * (NSAMP + GAP), w))
    vhdl = [os.path.join(v6, x) for x in ("synchronizer_n.vhd", "axi_slv_sg_v6.vhd", "data_writer.vhd")] + [dds]
    vlog = [os.path.join(fw, "hdl", x) for x in ("bram_dp_xpm.sv", "fifo_xpm.sv", "fifo_dc_axi_xpm.sv")] + \
           [os.path.join(v6, x) for x in ("latency_reg.v", "ctrl_sg_v6.sv", "signal_gen.v", "signal_gen_top.v",
                                         "axis_signal_gen_v6.v")] + \
           [os.path.join(bsrc, x) for x in ("cand_gen_pkg.sv", "cand_gen_core.sv", "sg_b_top.sv", "axis_sg_b_v1.v")] + \
           [os.path.join(here, "tb_small_gain.sv")]
    for p in vhdl + vlog:
        q = os.path.join(work, os.path.basename(p))
        t = open(p).read()
        if p.endswith((".v", ".sv")) and "`timescale" not in t:
            t = "`timescale 1ns/1ps\n" + t
        open(q, "w").write(t)
    cmd = ("set -e; cd %s; xvhdl %s > xvhdl.log; xvlog -sv %s $XILINX_VIVADO/data/verilog/src/glbl.v > xvlog.log; "
           "xelab -debug off -L xpm -L unisims_ver -L dds_compiler_v6_0_25 -L xbip_utils_v3_0_13 "
           "-L axi_utils_v2_0_9 -L xbip_dsp48_addsub_v3_0_9 -L c_addsub_v12_0_18 tb_small_gain glbl -s tb > xelab.log; "
           "xsim tb -R > xsim.log"
           % (work, " ".join(os.path.basename(p) for p in vhdl), " ".join(os.path.basename(p) for p in vlog)))
    sh(cmd)
    return pulses


def load(work):
    A, TA, B, TB, D = [], [], [], [], []
    for line in open(os.path.join(work, "dout.hex")):
        da, ta, db, tb, dd = line.split()
        bad = any(c in "xXzZ" for c in da + db)
        A.append(np.zeros(16, np.int64) if bad else lanes(da))
        B.append(np.zeros(16, np.int64) if bad else lanes(db))
        TA.append(int(ta) if ta in "01" else 0)
        TB.append(int(tb) if tb in "01" else 0)
        D.append(None if any(c in "xXzZ" for c in dd) else dd)
    return np.array(A), np.array(TA), np.array(B), np.array(TB), D


def runs(mask):
    """(start, stop) of runs of True."""
    m = np.concatenate([[0], mask.astype(int), [0]])
    d = np.diff(m)
    return list(zip(np.where(d == 1)[0], np.where(d == -1)[0]))


def v6_model(D, A, TA, pulses, segs):
    """Recompute v6 outputs from the raw DDS dump; returns (latency, mismatching samples, checked samples)."""
    cos = np.zeros((len(D), 16), np.int64)
    sin = np.zeros((len(D), 16), np.int64)
    for n, dd in enumerate(D):
        if dd is None:
            continue
        v = int(dd, 16)
        u = np.array([(v >> (32 * j)) & 0xffffffff for j in range(16)], dtype=np.int64)
        c = u & 0xffff
        cos[n] = np.where(c >= 32768, c - 65536, c)
        s = (u >> 16) & 0xffff
        sin[n] = np.where(s >= 32768, s - 65536, s)
    best = None
    for lat in range(4, 20):
        bad = tot = 0
        for (s, e), p in zip(segs, pulses):
            c = cos[s - lat:e - lat]
            sn = sin[s - lat:e - lat]
            g = p["gain"]
            if p["outsel"] == "dds":
                x = c
            else:
                # product: (c*I - s*Q)[31:16], Q = 0; the envelope path has 5 more registers than the DDS
                # path, aligned in the RTL, so the same DDS sample multiplies the same envelope sample
                x = (c * ENV_I - sn * 0) >> 16
            y = (x * g) >> 15
            y = ((y + 32768) & 0xffff) - 32768
            got = A[s:e]
            bad += int(np.sum(got != y))
            tot += got.size
        if best is None or bad < best[1]:
            best = (lat, bad, tot)
    return best


def analyse_pulse(y, fname, ph, g, A_full):
    """y: (nclk, 16) samples of one pulse. Ideal: g/32768 * A_full * cos(2 pi f n + ph)."""
    y = y.ravel().astype(float)
    n = np.arange(len(y)) + 16          # the first clock of the pulse is dropped
    f = FREQS[fname] / 2**32
    th = 2 * np.pi * f * n + np.deg2rad(ph)
    M = np.stack([np.ones_like(n, float), np.cos(th), -np.sin(th)], axis=1)
    coef, *_ = np.linalg.lstsq(M, y, rcond=None)
    ideal = g / 32768.0 * A_full
    return dict(dc=coef[0], amp=coef[1] + 1j * coef[2], ideal=ideal)


def dac14(y, mode):
    if mode == "trunc":
        return (y >> 2) * 4
    return np.clip(((y + 2) >> 2) * 4, -32768, 32764)


def analyse(work, pulses):
    A, TA, B, TB, D = load(work)
    segA = [r for r in runs(TA == 1)]
    print("v6: %d active runs for %d pulses" % (len(segA), len(pulses)))
    assert len(segA) == len(pulses), "pulse segmentation failed"
    lat, bad, tot = v6_model(D, A, TA, pulses, segA)
    print("v6 bit-exact check against the RTL arithmetic on the dumped DDS outputs: latency %d, "
          "%d of %d samples differ" % (lat, bad, tot))
    # B: same pulses; find its offset from v6 by matching the large-gain pulses
    nzA = np.any(A != 0, axis=1)
    big = [i for i, p in enumerate(pulses) if p["gain"] == max(q["gain"] for q in pulses)]
    best = None
    for d in range(-10, 30):
        err = 0
        for i in big[:4]:
            s, e = segA[i]
            err += np.abs(B[s + d:e + d] - A[s:e]).max()
        if best is None or err < best[1]:
            best = (d, err)
    dB = best[0]
    print("candidate B: offset %+d clocks from v6 (max |B - v6| on 4 full-scale pulses: %d LSB16)" % best)
    segB = [(s + dB, e + dB) for s, e in segA]
    rows = []
    for gen, Y, segs in (("v6", A, segA), ("B", B, segB)):
        for (s, e), p in zip(segs, pulses):
            y = Y[s + 1:e - 1]          # drop the first and last clock (pulse edges)
            if p["outsel"] == "dds":
                A_full = 32767.0
            else:
                A_full = ENV_I * 32767.0 / 65536.0   # half scale (B with COMPAT_HALF 1 matches to < 1e-4)
            r = analyse_pulse(y, p["freq"], p["phase"], p["gain"], A_full)
            r.update(gen=gen, **p)
            r["codes"] = int(len(np.unique(y)))
            for m in ("trunc", "round"):
                r14 = analyse_pulse(dac14(y, m), p["freq"], p["phase"], p["gain"], A_full)
                r["amp_14" + m] = r14["amp"]
                r["dc_14" + m] = r14["dc"]
            r["y"] = y
            rows.append(r)
    # as on the board (T06): project on the phase of the largest-gain pulse of the same kind
    gmax = max(p["gain"] for p in pulses)
    ref = {(r["gen"], r["outsel"], r["freq"], r["phase"]): r["amp"] for r in rows if r["gain"] == gmax}
    for r in rows:
        u = ref[(r["gen"], r["outsel"], r["freq"], r["phase"])]
        u = np.conj(u) / abs(u)
        r["amp_i"], r["amp_q"] = (r["amp"] * u).real, (r["amp"] * u).imag
        r["err_i"] = r["amp_i"] - r["ideal"]
        for m in ("trunc", "round"):
            r["err_i_14" + m] = (r["amp_14" + m] * u).real - r["ideal"]
    return rows


def report(rows):
    def sel(**kw):
        return [r for r in rows if all(r[k] == v for k, v in kw.items())]
    print()
    print("Gain 0: max |sample| over all gain-0 pulses: v6 %d, B %d" % (
        max(np.abs(r["y"]).max() for r in sel(gen="v6", gain=0)),
        max(np.abs(r["y"]).max() for r in sel(gen="B", gain=0))))
    for gen in ("v6", "B"):
        for osel in OUTSEL:
            print("\n%s, outsel %s: per gain, worst over freq x phase (LSB16 = gain-register units for dds)" % (gen, osel))
            print("  gain    DC     err_in-phase   |quad|   err_14trunc  err_14round  codes  odd-sym max|y(p)+y(p+180)|")
            gains = sorted(set(r["gain"] for r in sel(gen=gen, outsel=osel)))
            for g in gains:
                rs = sel(gen=gen, outsel=osel, gain=g)
                dc = max((r["dc"] for r in rs), key=abs)
                ei = max((r["err_i"] for r in rs), key=abs)
                q = max(abs(r["amp_q"]) for r in rs)
                e14t = max((r["err_i_14trunc"] for r in rs), key=abs)
                e14r = max((r["err_i_14round"] for r in rs), key=abs)
                codes = max(r["codes"] for r in rs)
                odd = 0
                for fname in FREQS:
                    for ph in (0, 90):
                        a = [r for r in rs if r["freq"] == fname and r["phase"] == ph][0]["y"]
                        b = [r for r in rs if r["freq"] == fname and r["phase"] == ph + 180][0]["y"]
                        odd = max(odd, int(np.abs(a + b).max()))
                if g <= 16 or g in (24, 32, 40, 48, 64) or g < 0 or g >= 100:
                    print("  %6d %+6.2f   %+8.3f      %7.3f    %+8.3f    %+8.3f   %4d   %d"
                          % (g, dc, ei, q, e14t, e14r, codes, odd))
            small = [r for r in sel(gen=gen, outsel=osel) if 1 <= r["gain"] <= 40]
            ei = np.array([r["err_i"] for r in small])
            print("  gains 1..40: fundamental error in-phase: median %+.3f, worst %+.3f LSB16; "
                  "after 14-bit truncation worst %+.3f, rounding worst %+.3f"
                  % (np.median(ei), ei[np.argmax(np.abs(ei))],
                     max((r["err_i_14trunc"] for r in small), key=abs), max((r["err_i_14round"] for r in small), key=abs)))
            dcs = np.array([r["dc"] for r in small])
            print("  gains 1..40: DC: median %+.3f, worst %+.3f LSB16" % (np.median(dcs), dcs[np.argmax(np.abs(dcs))]))


if __name__ == "__main__":
    work = sys.argv[1]
    quick = "--quick" in sys.argv
    pulses = run(work, quick) if "--analyse-only" not in sys.argv else stimulus(quick)
    rows = analyse(work, pulses)
    report(rows)
