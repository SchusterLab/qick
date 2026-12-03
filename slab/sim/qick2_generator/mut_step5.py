"""Mutants of the changes after build H (note §16.4): copies of the pulse valid bit per group
of state registers, n_w + 1 precomputed, the carrier fold's quadrant copies and the
FOLD_NEG option in cand_gen_core.sv; the samples-left copy, nsamp0 - 1 and the word data
registers without reset in sg_b_top.sv.

Uses the runner of mut_step2.py: core mutants on the check_rtl.py schedule (CORE_WORK, the
default build, from `check_rtl.py CORE_WORK`) in base (FOLD_NEG 1), half, ramps (FOLD_NEG 1)
and full, then on the drop-in differential bench; drop-in mutants on the differential bench
(TZ_WORK, from `run_tzdiff.py TZ_WORK fc1f652d`).

    python mut_step5.py CORE_WORK TZ_WORK [NAME ...]

As in mut_step2.py, a mutant that makes a consumer read another copy of a replicated
register is equivalent by construction; these mutants change values or timing instead.
"""
import mut_step2 as m2

CORE, TOP = m2.CORE, m2.TOP
m2.CFG = {"base": dict(SR=0, RAMPS=0, BB=0, COMPAT_HALF=0, FOLD_NEG=1),
          "half": dict(SR=0, RAMPS=0, BB=0, COMPAT_HALF=1, FOLD_NEG=0),
          "ramps": dict(SR=0, RAMPS=1, BB=0, COMPAT_HALF=0, FOLD_NEG=1),
          "full": dict(SR=1, RAMPS=1, BB=0, COMPAT_HALF=0, FOLD_NEG=0)}
# GORD = 1 (order-1 gain, G_g1) only in ramps1: the runner below takes GORD from CFG
m2.CFG["ramps1"] = dict(SR=0, RAMPS=1, BB=0, COMPAT_HALF=0, FOLD_NEG=0, GORD=1)
# Equivalent by argument:
#   left_dec: left also counts down while done. With done and no new word and no replay,
#     act clears; left is read only (lastc_n = left == 1) in the branch where done = 0, and
#     every word that makes done = 0 again starts with a load of left (rd4 or the replay).
m2.ARGUED = {"left_dec"}

import os, shutil
def run_core(cw, name, text, cfg):
    d = f"{cw}/mut/{name}_{cfg}"
    shutil.rmtree(d, ignore_errors=True); os.makedirs(d)
    for fn in ("tab.hex", "env.hex", "sched.hex", "tb_cand_gen.sv", "cand_gen_pkg.sv", "cand_gen.sv"):
        shutil.copy(f"{cw}/{fn}" if os.path.exists(f"{cw}/{fn}") else f"{m2.here}/{fn}", d)
    open(f"{d}/{CORE}", "w").write(text)
    nc = sum(1 for _ in open(f"{cw}/sched.hex"))
    gen = " ".join(f"-generic_top {k}={v}" for k, v in dict(dict(GORD=2, MOD=0), **m2.CFG[cfg], NC=nc).items())
    ok = m2.sh(f"set -e; cd {d}; xvlog -sv cand_gen_pkg.sv {CORE} cand_gen.sv tb_cand_gen.sv > xvlog.log 2>&1; "
               f"xelab -debug off {gen} tb_cand_gen -s tb > xelab.log 2>&1; xsim tb -R > xsim.log 2>&1")
    if not ok:
        return "compile-error"
    same = (open(f"{d}/dout.hex").read() == open(f"{cw}/{cfg}/dout.hex").read() and
            open(f"{d}/q.txt").read() == open(f"{cw}/{cfg}/q.txt").read())
    shutil.rmtree(d, ignore_errors=True)
    return "survived" if same else "killed"
m2.run_core = run_core
m2.M = [
    # pulse state: valid-bit groups and n_w + 1
    ("cw_n1_inc", CORE, "n_w1 <= pk[PD-1][2+1 +: NE] + 1'b1;", "n_w1 <= pk[PD-1][2+1 +: NE];"),
    ("cw_n1_field", CORE, "n_w1 <= pk[PD-1][2+1 +: NE] + 1'b1;", "n_w1 <= pk[PD-1][2 +: NE] + 1'b1;"),
    ("cw_src", CORE, "c_w <= n_w1; c_s <= n_s;", "c_w <= n_w; c_s <= n_s;"),
    ("cs_keep", CORE, "c_w <= n_w1; c_s <= n_s;", "c_w <= n_w1;"),
    ("zc_g_src", CORE, "zc_phi[gq] <= n_phi0; zc_g[gq] <= n_g0;", "zc_phi[gq] <= n_phi0; zc_g[gq] <= n_g1;"),
    ("zc_phi_src", CORE, "zc_phi[gq] <= n_phi0; zc_g[gq] <= n_g0;", "zc_phi[gq] <= n_phi1; zc_g[gq] <= n_g0;"),
    ("zc_split_sr", CORE, "if (SR == 0 && n_vr[9+gq]) begin", "if (n_vr[9+gq]) begin"),
    ("c_g2_sel", CORE, "end else if (G2) begin\n      c_kg", "end else if (!G2) begin\n      c_kg"),
    ("c_g1_inc", CORE, "else c_g <= c_g + ({{(GA-32){c_gr[GRW-1]}}, c_gr} << 4);",
                       "else c_g <= c_g + ({{(GA-32){c_gr[GRW-1]}}, c_gr} << 3);"),
    ("c_g2_inc", CORE, "else if (G2) c_g <= c_g + c_kg;", "else if (G2) c_g <= c_g + c_gr;"),
    # fold
    ("fq_cos1", CORE, "2'd1: cosv <= ns11w;", "2'd1: cosv <= nc11w;"),
    ("fq_cos3", CORE, "2'd3: cosv <=  s11;", "2'd3: cosv <=  c11;"),
    ("fq_sin2", CORE, "2'd2: sinv <= ns11w;", "2'd2: sinv <= nc11w;"),
    ("fq_sin1", CORE, "2'd1: sinv <=  c11;", "2'd1: sinv <=  s11;"),
    ("fq_s_late", CORE, "q11c <= q12;  q11s <= q12;", "q11c <= q12;  q11s <= q10;"),
    ("fq_c_late", CORE, "q11c <= q12;  q11s <= q12;", "q11c <= q10;  q11s <= q12;"),
    ("fn_ns12", CORE, "ns12 <= -$signed({1'b0, s10});", "ns12 <= -$signed({1'b0, s12});"),
    ("fn_nc12", CORE, "nc12 <= -$signed({1'b0, c10});", "nc12 <= $signed({1'b0, c10});"),
    ("fn_ns11", CORE, "ns11 <= ns12 - csr;", "ns11 <= ns12 + csr;"),
    ("fn_nc11", CORE, "nc11 <= nc12 + ccr;", "nc11 <= nc12 - ccr;"),
    ("fnn_neg", CORE, "assign ns11w = -s11;", "assign ns11w = ~s11;"),
    # drop-in: samples left, nsamp0 - 1, word registers
    ("left_load", TOP, "if (rd4) left <= w_nsamp - 1;", "if (rd4) left <= w_nsamp;"),
    ("left_per", TOP, "left <= nsamp0m;", "left <= nsamp0;"),
    ("left_dec", TOP, "else if (!done_c[4]) left <= left - 1;", "else left <= left - 1;"),
    ("nsm_val", TOP, "nsamp0m <= w_nsamp - 1;", "nsamp0m <= w_nsamp;"),
    ("cp4_stale", TOP, "act_c <= {NCP{act_n}};", "act_c <= {act_c[4], act_n, act_n, act_n, act_n};"),
    ("data_late", TOP, "   if (rd2) begin\n      addr0", "   if (ev_v) begin\n      addr0"),
    ("data_pinc", TOP, "pinc_a <= w_pinc;  phase_a <= w_phase;", "pinc_a <= w_phase;  phase_a <= w_phase;"),
]

if __name__ == "__main__":
    m2.main()
