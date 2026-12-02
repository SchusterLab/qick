"""Mutants of the pipeline options of cand_gen_core.sv (PIPE_IN, PIPE_PH, PIPE_DSP, PIPE_OUT;
step 3 of the in-design margin plan, note §16.2).

Each mutant is one textual change to the logic the options add. It runs with every option on
(GEN_PIPE below), on the schedule that `GEN_PIPE="..." check_rtl.py WORK` wrote, and is
compared with that unmutated run (bit-exact to gen_model with the latency of
gen_model.latency()), in the configurations in turn (base, half, ramps, full, bb, basem).

    python mut_step3.py WORK [NAME ...]
"""
import os, shutil, subprocess, sys
here = os.path.dirname(os.path.abspath(__file__))
ip = os.path.normpath(f"{here}/../../../firmware/ip/axis_sg_b_v1/src")
CORE = "cand_gen_core.sv"
VSH = "/opt/xilinx/vivado-shell"
PIPE = dict(PIPE_IN=1, PIPE_PH=1, PIPE_DSP=3, PIPE_OUT=1)

# (name, old, new, occurrence: 0 = the only one, k = the k-th)
M = [
    # PIPE_IN: lane input register
    ("in_f_early", "assign fx = fx_r; assign phx = phx_r;", "assign fx = fx_s; assign phx = phx_r;", 0),
    ("in_ph_early", "assign fx = fx_r; assign phx = phx_r;", "assign fx = fx_r; assign phx = phx_s;", 0),
    ("in_os_early", "assign d2x = d2x_r; assign osx = osx_r;", "assign d2x = d2x_r; assign osx = osx_s;", 0),
    ("in_dc_early", "assign dcx = dcx_r; assign hdx = hdx_r; assign gnx = gnx_r;\n   end else",
                    "assign dcx = dcx_s; assign hdx = hdx_r; assign gnx = gnx_r;\n   end else", 0),
    ("in_gn_early", "assign dcx = dcx_r; assign hdx = hdx_r; assign gnx = gnx_r;\n   end else",
                    "assign dcx = dcx_r; assign hdx = hdx_r; assign gnx = gnx_s;\n   end else", 0),
    ("in_gr_early", "assign gx = gx_r; assign grx_w = grx_r;", "assign gx = gx_r; assign grx_w = grx_s;", 0),
    ("in_g_early", "assign gx = gx_r; assign grx_w = grx_r;", "assign gx = gx_s; assign grx_w = grx_r;", 0),
    ("in_fr_early", "assign frx = frx_r;", "assign frx = frx_s;", 0),
    ("in_hd_early", "assign dcx = dcx_r; assign hdx = hdx_r; assign gnx = gnx_r;\n   end else",
                    "assign dcx = dcx_r; assign hdx = hdx_s; assign gnx = gnx_r;\n   end else", 0),
    ("in_s2", "localparam S2 = 2 + PIPE_IN;", "localparam S2 = 2;", 0),
    ("in_mph", "wire [31:0] mphs = (PIPE_IN != 0) ? mphd : mph;", "wire [31:0] mphs = mph;", 0),
    # PIPE_PH: split phase add
    ("ph_carry", "th <= {hp + hf + lo[16], lo[15:0]};", "th <= {hp + hf, lo[15:0]};", 0),
    ("ph_lo", "lo <= {1'b0, ph2[15:0]} + {1'b0, f2[15:0]};", "lo <= {1'b0, ph2[15:0]} + {2'b0, f2[14:0]};", 0),
    ("ph_hi", "hp <= ph2[31:16];  hf <= f2[31:16];", "hp <= ph2[31:16];  hf <= f2[30:15];", 0),
    ("ph_gain", "gain_th <= gn3;", "gain_th <= gn2;", 0),
    ("ph_r_carry", "th <= {hu + ht + lo[24], lo[23:16]};", "th <= {hu + ht, lo[23:16]};", 0),
    ("ph_r_lo", "lo <= {1'b0, u[23:0]} + {1'b0, ts3[23:0]};", "lo <= {1'b0, u[23:0]} + {2'b0, ts3[22:0]};", 0),
    ("ph_r_g1", "if (PIPE_PH != 0) begin : G_gd always @(posedge clk) gain_th <= gsat; end",
                "if (0) begin : G_gd always @(posedge clk) gain_th <= gsat; end", 1),
    ("ph_r_g2", "if (PIPE_PH != 0) begin : G_gd always @(posedge clk) gain_th <= gsat; end",
                "if (0) begin : G_gd always @(posedge clk) gain_th <= gsat; end", 2),
    # PIPE_DSP: second input registers
    ("xd_c", "assign cam = cab; assign sam = sab;", "assign cam = ca; assign sam = sab;", 0),
    ("xd_s", "assign cam = cab; assign sam = sab;", "assign cam = cab; assign sam = sa;", 0),
    ("xd_i", "assign iam = iab; assign qam = qab;", "assign iam = ia1; assign qam = qab;", 0),
    ("xd_rk", "(osd[CA+XD] == 2'd0)", "(osd[CA] == 2'd0)", 0),
    ("xd_e", "wire signed [15:0] ex = (XD != 0) ? e5 : e4;", "wire signed [15:0] ex = e4;", 0),
    ("xd_xs", "localparam XS  = CA + 3 + XD;", "localparam XS  = CA + 3;", 0),
    ("yd_g", "assign xam = xab; assign gam = gab;", "assign xam = xab; assign gam = ga;", 0),
    ("yd_x", "assign xam = xab; assign gam = gab;", "assign xam = xa; assign gam = gab;", 0),
    ("yd_oy", "localparam OY  = XS + 4 + YD;", "localparam OY  = XS + 4;", 0),
    # PIPE_OUT: registered saturated sample
    ("out_hold", "ysr <= ysat; hr <= hd[OY];", "ysr <= ysat; hr <= hd[OY-1];", 0),
    ("out_dact", "dact_o <= dact[OY-1+PIPE_OUT];", "dact_o <= dact[OY-1];", 0),
    ("out_scan_a", "a8 <= dact[OY+PIPE_OUT];", "a8 <= dact[OY];", 0),
    ("out_scan_h", "hz8[js] <= dact[OY+PIPE_OUT][js];", "hz8[js] <= dact[OY][js];", 0),
]
EQUIV = {}
CFG = {"base": dict(SR=0, RAMPS=0, BB=0, COMPAT_HALF=0, MOD=0), "half": dict(SR=0, RAMPS=0, BB=0, COMPAT_HALF=1, MOD=0),
       "ramps": dict(SR=0, RAMPS=1, BB=0, COMPAT_HALF=0, MOD=0), "full": dict(SR=1, RAMPS=1, BB=0, COMPAT_HALF=0, MOD=0),
       "bb": dict(SR=1, RAMPS=1, BB=1, COMPAT_HALF=0, MOD=0), "basem": dict(SR=0, RAMPS=0, BB=0, COMPAT_HALF=0, MOD=1)}
# order 1 gain (G_g1) exists only with GORD = 1
CFG1 = {"ramps1": dict(SR=0, RAMPS=1, BB=0, COMPAT_HALF=0, MOD=0, GORD=1)}
ONLY1 = {"ph_r_g1"}


def run(cw, name, text, cfg, params):
    d = f"{cw}/mut/{name}_{cfg}"
    shutil.rmtree(d, ignore_errors=True); os.makedirs(d)
    for fn in ("tab.hex", "env.hex", "sched.hex", "tb_cand_gen.sv", "cand_gen_pkg.sv", "cand_gen.sv"):
        shutil.copy(f"{cw}/{fn}", d)
    shutil.copy(f"{cw}/mod.hex", d)
    open(f"{d}/{CORE}", "w").write(text)
    nc = sum(1 for _ in open(f"{cw}/sched.hex"))
    gen = " ".join(f"-generic_top {k}={v}" for k, v in dict(dict(GORD=2), **params, **PIPE, NC=nc).items())
    script = (f"set -e; cd {d}; xvlog -sv cand_gen_pkg.sv {CORE} cand_gen.sv tb_cand_gen.sv > xvlog.log 2>&1; "
              f"xelab -debug off {gen} tb_cand_gen -s tb > xelab.log 2>&1; xsim tb -R > xsim.log 2>&1")
    ok = False
    for _ in range(2):          # the simulator's C compile fails now and then under load: retry once
        if subprocess.run(["nice", "-n", "15", VSH, "bash", "-c", script]).returncode == 0:
            ok = True; break
    if not ok:
        return "compile-error"
    same = (open(f"{d}/dout.hex").read() == open(f"{cw}/{cfg}/dout.hex").read() and
            open(f"{d}/q.txt").read() == open(f"{cw}/{cfg}/q.txt").read())
    shutil.rmtree(d, ignore_errors=True)
    return "survived" if same else "killed"


def main():
    cw = os.path.abspath(sys.argv[1]); only = sys.argv[2:]
    src = open(f"{ip}/{CORE}").read()
    res = {}
    for name, old, new, occ in M:
        if only and name not in only:
            continue
        n = src.count(old)
        if (occ == 0 and n != 1) or occ > n:
            res[name] = f"BAD PATTERN ({n})"; print(f"{name:14s} {res[name]}", flush=True); continue
        i = -1
        for _ in range(max(occ, 1)):
            i = src.index(old, i + 1)
        text = src[:i] + new + src[i + len(old):]
        cfgs = CFG1 if name in ONLY1 else CFG
        out = "survived"
        for cfg, params in cfgs.items():
            out = run(cw, name, text, cfg, params)
            if out != "survived":
                out = f"{out} ({cfg})"; break
        if out == "survived" and name in EQUIV:
            ok, why = EQUIV[name]()
            out = f"equivalent, shown by search: {why}" if ok else f"survived; search FAILED: {why}"
        res[name] = out
        print(f"{name:14s} {out}", flush=True)
    k = sum(v.startswith("killed") for v in res.values())
    e = sum(v.startswith("equivalent") for v in res.values())
    print(f"{len(res)} mutants: {k} killed, {e} equivalent, {len(res) - k - e} other")


if __name__ == "__main__":
    main()
