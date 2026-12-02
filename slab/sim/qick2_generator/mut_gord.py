"""Mutants of the order-2 gain logic (GORD = 2) in cand_gen_core.sv / cand_gen.sv.

Each mutant is one textual change to the new logic. It is run in xsim on the schedule that
check_rtl.py wrote (WORKDIR, after `check_rtl.py WORKDIR bb full ramps`) and its output
words and ramp-end reports are compared with the unmutated run (bit-exact to gen_model).
A mutant is killed when any word differs, in the first configuration that shows it (bb,
then full, then ramps). Survivors are listed; each must be resolved by a new test or by
an exhaustive search showing it is equivalent (see EQUIV below).

    python mut_gord.py WORKDIR [NAME ...]
"""
import os, re, shutil, subprocess, sys
here = os.path.dirname(os.path.abspath(__file__))
ip = os.path.normpath(f"{here}/../../../firmware/ip/axis_sg_b_v1/src")
CORE, TOP = "cand_gen_core.sv", "cand_gen.sv"

# (name, file, old, new, occurrence (1-based) or 0 for the only one)
M = [
    ("d2_exp_bit", CORE, "<< p1_ga[27:23];", "<< p1_ga[26:23];", 0),
    ("d2_sign", CORE, "d2_2 <= {{(GA-23){p1_ga[22]}}", "d2_2 <= {{(GA-23){1'b0}}", 0),
    ("ga_lsb", CORE, "p1_ga <= G2 ? ev_gacc : 28'd0;", "p1_ga <= G2 ? {ev_gacc[27:1], 1'b0} : 28'd0;", 0),
    ("gr1x_sign", CORE, "gr1x = {{(GA-32){p1_gr[31]}}, p1_gr};", "gr1x = {{(GA-32){1'b0}}, p1_gr};", 0),
    ("sd1b_shift", CORE, "(p1_s[3] ? (gr1x << 3)", "(p1_s[3] ? (gr1x << 2)", 0),
    ("sd1a_bit1", CORE, "(p1_s[1] ? (gr1x << 1)", "(p1_s[1] ? gr1x", 0),
    ("c8g_plus", CORE, "c8g  <= ({4'd0, p1_s} * ({4'd0, p1_s} + 8'd1)) >> 1;", "c8g  <= ({4'd0, p1_s} * ({4'd0, p1_s} - 8'd1)) >> 1;", 0),
    ("sd2a_bit1", CORE, "(s2[1] ? (d2_2 << 1)", "(s2[1] ? d2_2", 0),
    ("sd2b_bit3", CORE, "(s2[3] ? (d2_2 << 3)", "(s2[3] ? (d2_2 << 2)", 0),
    ("s2_field", CORE, "wire [3:0]  s2  = pk[2][PW-1-1 -: 4];", "wire [3:0]  s2  = pk[3][PW-1-1 -: 4];", 0),
    ("tda_bit0", CORE, "(c8g[0] ? d2_2 : {GA{1'b0}})", "(c8g[1] ? d2_2 : {GA{1'b0}})", 0),
    ("tdc_bit5", CORE, "(c8g[5] ? (d2_2 << 5)", "(c8g[5] ? (d2_2 << 4)", 0),
    ("tdd_bit7", CORE, "(c8g[7] ? (d2_2 << 7)", "(c8g[7] ? (d2_2 << 6)", 0),
    ("tdd_bit6", CORE, "(c8g[6] ? (d2_2 << 6)", "(c8g[6] ? (d2_2 << 5)", 0),
    ("d120", CORE, "d120 <= (d2_2 << 7) - (d2_2 << 3);", "d120 <= (d2_2 << 7) - (d2_2 << 4);", 0),
    ("va_g_shift", CORE, "va   <= ({{(GA-16){g3[15]}}, g3} << 32)", "va   <= ({{(GA-16){g3[15]}}, g3} << 31)", 0),
    ("va_sd1_shift", CORE, "- (sd1 << 16);", "- (sd1 << 15);", 0),
    ("g3_field", CORE, "wire [15:0] g3  = pk[3]", "wire [15:0] g3  = pk[4]", 0),
    ("gr4_field", CORE, "wire [31:0] gr4 = pk[4][PW-1-1-4-(DURW+1)-32-48 -: 32];\n      wire [GA-1:0] gr1x",
     "wire [31:0] gr4 = pk[5][PW-1-1-4-(DURW+1)-32-48 -: 32];\n      wire [GA-1:0] gr1x", 0),
    ("d1s_sign", CORE, "<< 16) - sd2;", "<< 16) + sd2;", 0),
    ("d1s_shift", CORE, "d1s  <= ({{(GA-32){gr4[31]}}, gr4} << 16)", "d1s  <= ({{(GA-32){gr4[31]}}, gr4} << 15)", 0),
    ("td_drop", CORE, "td   <= tdab + tdcd;", "td   <= tdab;", 0),
    ("v0_sign", CORE, "v0   <= va5 + td;", "v0   <= va5 - td;", 0),
    ("kg0_shift", CORE, "kg0 <= (d1s << 4) + d120_5;", "kg0 <= (d1s << 3) + d120_5;", 0),
    ("kg0_d120", CORE, "kg0 <= (d1s << 4) + d120_5;", "kg0 <= (d1s << 4);", 0),
    ("n_g1", CORE, "n_g1 <= v0 + kg0;", "n_g1 <= v0;", 0),
    ("n_kg1", CORE, "n_kg1 <= kg0 + (d2_6 << 8);", "n_kg1 <= kg0 + (d2_6 << 7);", 0),
    ("n_d10", CORE, "n_d10 <= d1s6;", "n_d10 <= d1s;", 0),
    ("n_d11", CORE, "n_d11 <= d1s6 + (d2_6 << 4);", "n_d11 <= d1s6 + (d2_6 << 3);", 0),
    ("n_d2", CORE, "n_d2 <= d2_6;", "n_d2 <= d2_5;", 0),
    ("st_g", CORE, "c_g <= c_g + c_kg;", "c_g <= c_g + (c_gr << 4);", 0),
    ("st_kg", CORE, "c_kg <= c_kg + (c_d2 << 8);", "c_kg <= c_kg + (c_d2 << 7);", 0),
    ("st_d1", CORE, "c_gr <= c_gr + (c_d2 << 4);", "c_gr <= c_gr;", 0),
    ("st_d2_load", CORE, "c_kg <= n_kg1; c_d2 <= n_d2;", "c_kg <= n_kg1; c_d2 <= c_d2;", 0),
    ("st_kg_load", CORE, "c_kg <= n_kg1; c_d2 <= n_d2;", "c_kg <= c_kg; c_d2 <= n_d2;", 0),
    ("st_d1_load", CORE, "c_gr <= G2 ? n_d11 : n_gr;", "c_gr <= G2 ? n_d10 : n_gr;", 0),
    ("zc_d2_new", CORE, "zc_d2[gq] <= n_d2;", "zc_d2[gq] <= c_d2;", 0),
    ("zc_d2_cur", CORE, "zc_d2[gq] <= c_d2;", "zc_d2[gq] <= n_d2;", 0),
    ("zc_gr_new", CORE, "zc_gr[gq] <= G2 ? n_d10 : n_gr;", "zc_gr[gq] <= G2 ? n_d11 : n_gr;", 0),
    ("zn_gr", CORE, "zn_gr[gq] <= G2 ? n_d10 : n_gr;", "zn_gr[gq] <= G2 ? n_d11 : n_gr;", 0),
    ("zn_d2", CORE, "zn_d2[gq] <= n_d2;", "zn_d2[gq] <= c_d2;", 0),
    ("lane_own_d2", CORE, "d2x = own ? zn_d2[G] : zc_d2[G];", "d2x = zc_d2[G];", 0),
    ("lane_grx_sign", CORE, "grx = own ? $signed(zn_gr[G]) : $signed(zc_gr[G]);", "grx = own ? zn_gr[G] : zc_gr[G];", 0),
    ("lane_tga", CORE, "tga <= (TSA > 0) ? sh(d2x, TA1) + sh(d2x, TA2)", "tga <= (TSA > 0) ? sh(d2x, TA1) - sh(d2x, TA2)", 0),
    ("lane_tgb", CORE, "tgb <= (TSB2 > 0) ? sh(d2x, TB1) + sh(d2x, TB2)", "tgb <= (TSB2 > 0) ? sh(d2x, TB1)", 0),
    ("lane_tgs", CORE, "tgs <= (TSB > 0) ? tga + tgb : tga - tgb;", "tgs <= (TSB > 0) ? tga + tgb : tga + tgb;", 0),
    ("lane_gu", CORE, "gu <= gg2 + g2;", "gu <= gg2;", 0),
    ("lane_gj", CORE, "gj <= gu + tgs3;", "gj <= gu - tgs3;", 0),
    ("lane_gsh", CORE, "gsh = $signed(gj) >>> 32;", "gsh = $signed(gj) >>> 31;", 0),
    ("lane_sat_hi", CORE, "gain_th <= (gsh > 32767)", "gain_th <= (gsh > 32766)", 2),
    ("lane_sat_lo", CORE, "(gsh < -32768) ? 16'h8000", "(gsh < -32767) ? 16'h8000", 2),
    ("ga_width", CORE, "localparam GA  = G2 ? 56 : 54;", "localparam GA  = G2 ? 57 : 54;", 0),
    ("gt_stage", CORE, "localparam GT  = G2 ? TH + 1 : TH;", "localparam GT  = TH;", 0),
    ("tab_gacc", TOP, ".ev_gacc(tab_q2[255:228])", ".ev_gacc(tab_q2[254:227])", 0),
]

# Equivalent mutants, shown by exhaustive search over the inputs that reach them
def equiv_tdd_bit7():
    """c8g = sub (sub + 1) / 2 for sub = 0..15 is at most 120 < 128: bit 7 is never set, so
    any change to the c8g[7] term cannot change the output."""
    vals = [s * (s + 1) // 2 for s in range(16)]
    return max(vals) < 128, f"max tri(sub+1) = {max(vals)}"
def _sat_search(hi, lo):
    """All 2^24 values of the 24-bit gsh: the mutated saturation equals the original."""
    import numpy as np
    g = np.arange(-(1 << 23), 1 << 23, dtype=np.int64)
    ref = np.where(g > 32767, 32767, np.where(g < -32768, -32768, g))
    mut = np.where(g > hi, 32767, np.where(g < lo, -32768, g))
    return bool((ref == mut).all()), f"all {len(g)} values of gsh give the same 16-bit gain"
EQUIV = {"tdd_bit7": equiv_tdd_bit7,
         "lane_sat_hi": lambda: _sat_search(32766, -32768),
         "lane_sat_lo": lambda: _sat_search(32767, -32767)}

CFG = {"bb": dict(SR=1, RAMPS=1, BB=1, GORD=2), "full": dict(SR=1, RAMPS=1, BB=0, GORD=2),
       "ramps": dict(SR=0, RAMPS=1, BB=0, GORD=2),
       "bb1": dict(SR=1, RAMPS=1, BB=1, GORD=1), "full1": dict(SR=1, RAMPS=1, BB=0, GORD=1),
       "ramps1": dict(SR=0, RAMPS=1, BB=0, GORD=1)}
# Mutants of lines shared with the order-1 build are also run there (after the order-2 runs)
ALSO1 = {"lane_grx_sign"}


def run(work, name, files, cfg):
    d = f"{work}/mut/{name}_{cfg}"
    shutil.rmtree(d, ignore_errors=True); os.makedirs(d)
    for fn in ("tab.hex", "env.hex", "sched.hex", "tb_cand_gen.sv", "cand_gen_pkg.sv"):
        shutil.copy(f"{work}/{fn}", d)
    for fn, text in files.items():
        open(f"{d}/{fn}", "w").write(text)
    nc = sum(1 for _ in open(f"{work}/sched.hex"))
    gen = " ".join(f"-generic_top {k}={v}" for k, v in dict(CFG[cfg], COMPAT_HALF=0, NC=nc).items())
    script = (f"set -e; cd {d}; xvlog -sv cand_gen_pkg.sv cand_gen_core.sv cand_gen.sv tb_cand_gen.sv > xvlog.log 2>&1; "
              f"xelab -debug off {gen} tb_cand_gen -s tb > xelab.log 2>&1; xsim tb -R > xsim.log 2>&1")
    r = subprocess.run(["/opt/xilinx/vivado-shell", "bash", "-c", script])
    if r.returncode != 0:
        return "compile-error"
    same = (open(f"{d}/dout.hex").read() == open(f"{work}/{cfg}/dout.hex").read() and
            open(f"{d}/q.txt").read() == open(f"{work}/{cfg}/q.txt").read())
    shutil.rmtree(d, ignore_errors=True)
    return "survived" if same else "killed"


def main():
    work = os.path.abspath(sys.argv[1]); only = sys.argv[2:]
    src = {CORE: open(f"{ip}/{CORE}").read(), TOP: open(f"{here}/{TOP}").read()}
    res = {}
    for name, fn, old, new, occ in M:
        if only and name not in only:
            continue
        t = src[fn]
        n = t.count(old)
        if occ == 0 and n != 1 or occ > n:
            res[name] = f"BAD PATTERN ({n})"; print(name, res[name], flush=True); continue
        i = -1
        for _ in range(max(occ, 1)):
            i = t.index(old, i + 1)
        files = dict(src); files[fn] = t[:i] + new + t[i + len(old):]
        out = "survived"
        for cfg in ("bb", "full", "ramps") + (("bb1", "full1", "ramps1") if name in ALSO1 else ()):
            out = run(work, name, files, cfg)
            if out != "survived":
                out = f"{out} ({cfg})"; break
        if out == "survived" and name in EQUIV:
            ok, why = EQUIV[name]()
            out = f"equivalent, shown by search: {why}" if ok else f"survived; search FAILED: {why}"
        res[name] = out
        print(f"{name:16s} {out}", flush=True)
    k = sum(v.startswith("killed") for v in res.values())
    e = sum(v.startswith("equivalent") for v in res.values())
    print(f"{len(res)} mutants: {k} killed, {e} equivalent (search), {len(res) - k - e} other")


if __name__ == "__main__":
    main()
