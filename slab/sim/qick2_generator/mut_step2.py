"""Mutants of the zero-latency timing changes (step 2 of the in-design margin plan, note §16)
in cand_gen_core.sv and sg_b_top.sv.

Core mutants run on the schedule that check_rtl.py wrote (CORE_WORK, after
`check_rtl.py CORE_WORK`), compared with its unmutated output, in the configurations in turn
(base, half, ramps, full, bb), then on the drop-in differential bench. Drop-in mutants run
on the differential bench tb_tzdiff.sv (TZ_WORK: the new sg_b_top against the HEAD copy,
sg_b_top_old, built by run_tzdiff.py); a mutant
is killed when any output word differs from the reference.

    python mut_step2.py CORE_WORK TZ_WORK [NAME ...]

The copies of a replicated register are identical by construction, so a mutant that makes
one consumer read another copy is equivalent; the mutants below instead make one copy
stale or wrong, which is what a broken replication would do.
"""
import os, shutil, subprocess, sys
here = os.path.dirname(os.path.abspath(__file__))
ip = os.path.normpath(f"{here}/../../../firmware/ip/axis_sg_b_v1/src")
CORE, TOP = "cand_gen_core.sv", "sg_b_top.sv"
VSH = "/opt/xilinx/vivado-shell"

# (name, file, old, new)
M = [
    # f t: cross terms added with the product registers
    ("ft_m12_sub", CORE, "m12r <= m1[14:0] + m2[14:0];", "m12r <= m1[14:0] - m2[14:0];"),
    ("ft_m12_bits", CORE, "m12r <= m1[14:0] + m2[14:0];", "m12r <= m1[14:0] + m2[13:0];"),
    ("ft_m12_shift", CORE, "phi_lo <= m0r[31:0] + {m12r, 17'd0};", "phi_lo <= m0r[31:0] + {m12r[13:0], 18'd0};"),
    ("ft_m0r", CORE, "m0r <= m0; m12r", "m0r <= m0 + 1'b1; m12r"),
    # pulse-end flags and the replicated valid bit
    ("pk_end_slice", CORE, "pk[PD-1][PW-1-1-4 -: (DURW+1)]", "pk[PD-1][PW-1-1-3 -: (DURW+1)]"),
    ("pk_nz", CORE, "n_nz <= (p_end != 0);", "n_nz <= (p_end > 1);"),
    ("pk_gt16", CORE, "n_gt16 <= (p_end > 16);", "n_gt16 <= (p_end >= 16);"),
    ("pk_v_src", CORE, "n_vr <= {NG_V{pk[PD-1][PW-1]}};", "n_vr <= {NG_V{pk[PD][PW-1]}};"),
    ("pk_v_group", CORE, "if (SR == 0 && n_vr[gq]) begin", "if (SR == 0 && n_vr[gq] && gq != 2) begin"),
    ("pk_v_zact", CORE, "z_act[jj] <= n_vr[5] ? n_nz : c_act;", "z_act[jj] <= 1'b0 ? n_nz : c_act;"),
    ("pk_v_zcw", CORE, "if (SR == 0 && n_vr[5]) begin zc_w", "if (SR == 0 && 1'b0) begin zc_w"),
    ("pk_v_state", CORE, "   if (n_vr[4]) begin\n", "   if (1'b0) begin\n"),
    ("pk_v_copy", CORE, "n_vr <= {NG_V{pk[PD-1][PW-1]}};", "n_vr <= {pk[PD-1][PW-1], 1'b0, {(NG_V-2){pk[PD-1][PW-1]}}};"),
    # output stage copies
    ("out_dact", CORE, "dact_o <= dact[CA+6];", "dact_o <= dact[CA+5];"),
    ("out_last_lane", CORE, "if (dact_o[L-1]) begin last_rl[jo]", "if (dact_o[L-1] && jo != 5) begin last_rl[jo]"),
    # (hold_all[L-2] in place of hold_all[L-1] is equivalent here: this output stage exists
    #  only with SR = 0, where no lane owns a new pulse, so every lane's hold bit comes from
    #  the same group copy and the 16 bits are equal; a stuck copy is tested instead)
    ("out_hold_copy", CORE, "last_hl[jo] <= hold_all[L-1];", "last_hl[jo] <= (jo == 3) ? 1'b1 : hold_all[L-1];"),
    ("out_last_src", CORE, "last_rl[jo] <= ysat_all[16*(L-1) +: 16];", "last_rl[jo] <= ysat_all[16*(L-2) +: 16];"),
    # time zero
    ("tz_load", TOP, "else if (tze) tcnt <= TZ_LOAD + L;", "else if (tze) tcnt <= TZ_LOAD;"),
    ("tz_mux", TOP, "wire [31:0] t_core = tze ? TZ_LOAD : tcnt;", "wire [31:0] t_core = tcnt;"),
    ("tz_prio", TOP, "if (rd3 && w_phrst) tcnt <= 32'd0;\n      else if (tze) tcnt <= TZ_LOAD + L;",
                     "if (tze) tcnt <= TZ_LOAD + L;\n      else if (rd3 && w_phrst) tcnt <= 32'd0;"),
    ("tz_reset", TOP, "tcnt <= 32'd0;  tze <= 1'b0;", "tcnt <= 32'd0;"),
    ("tz_src", TOP, "tze <= tzero;", "tze <= tzero && !ev_v;"),
    # issue-control copies
    ("cp_fifo_rd", TOP, "assign fifo_rd_en = done_c[0] & ~fifo_empty;", "assign fifo_rd_en = lastc_c[0] & ~fifo_empty;"),
    ("cp_rd2", TOP, "rd2 = done_c[2] & ~fifo_empty", "rd2 = lastc_c[2] & ~fifo_empty"),
    ("cp_rd3", TOP, "rd3 = done_c[3] & ~fifo_empty", "rd3 = act_c[3] & ~fifo_empty"),
    ("cp_act0", TOP, "act_c <= {NCP{act_n}};", "act_c <= {act_n, act_n, act_n, act_c[0]};"),
    ("cp_lastc2", TOP, "lastc_c <= {NCP{lastc_n}};", "lastc_c <= {lastc_n, lastc_c[2], lastc_n, lastc_n};"),
    ("cp_lastc_hold", TOP, "act_n = act_c[1];  lastc_n = lastc_c[1];", "act_n = act_c[1];  lastc_n = 1'b0;"),
    ("cp_periodic", TOP, "end else if (done_c[1] && act_c[1] && mode_a) begin", "end else if (done_c[1] && mode_a) begin"),
]
EQUIV = {}
# Equivalent by argument (survive every bench; the reason, as for mut_mt.py):
#   cp_lastc_hold: lastc_n defaults to 0 instead of keeping lastc. The only branches that keep
#     it are the one that clears act and reset; with act = 0, done = !act || lastc = 1 whatever
#     lastc is, and the next word sets lastc before it is read again.
#   cp_periodic: without act in the replay condition. act = 0 with mode_a = 1 never happens:
#     mode_a is set only with act (a word is taken), a periodic word keeps act at 1 (it
#     replays, never reaches the branch that clears act), and reset clears both.
ARGUED = {"cp_lastc_hold", "cp_periodic"}

CFG = {"base": dict(SR=0, RAMPS=0, BB=0, COMPAT_HALF=0), "half": dict(SR=0, RAMPS=0, BB=0, COMPAT_HALF=1),
       "ramps": dict(SR=0, RAMPS=1, BB=0, COMPAT_HALF=0), "full": dict(SR=1, RAMPS=1, BB=0, COMPAT_HALF=0),
       "bb": dict(SR=1, RAMPS=1, BB=1, COMPAT_HALF=0)}


def sh(script):
    r = subprocess.run(["nice", "-n", "15", VSH, "bash", "-c", script])
    if r.returncode != 0:          # the simulator's C compile fails now and then under load: retry once
        r = subprocess.run(["nice", "-n", "15", VSH, "bash", "-c", script])
    return r.returncode == 0


def run_core(cw, name, text, cfg):
    d = f"{cw}/mut/{name}_{cfg}"
    shutil.rmtree(d, ignore_errors=True); os.makedirs(d)
    for fn in ("tab.hex", "env.hex", "sched.hex", "tb_cand_gen.sv", "cand_gen_pkg.sv", "cand_gen.sv"):
        shutil.copy(f"{cw}/{fn}" if os.path.exists(f"{cw}/{fn}") else f"{here}/{fn}", d)
    open(f"{d}/{CORE}", "w").write(text)
    nc = sum(1 for _ in open(f"{cw}/sched.hex"))
    gen = " ".join(f"-generic_top {k}={v}" for k, v in dict(CFG[cfg], GORD=2, MOD=0, NC=nc).items())
    ok = sh(f"set -e; cd {d}; xvlog -sv cand_gen_pkg.sv {CORE} cand_gen.sv tb_cand_gen.sv > xvlog.log 2>&1; "
            f"xelab -debug off {gen} tb_cand_gen -s tb > xelab.log 2>&1; xsim tb -R > xsim.log 2>&1")
    if not ok:
        return "compile-error"
    same = (open(f"{d}/dout.hex").read() == open(f"{cw}/{cfg}/dout.hex").read() and
            open(f"{d}/q.txt").read() == open(f"{cw}/{cfg}/q.txt").read())
    shutil.rmtree(d, ignore_errors=True)
    return "survived" if same else "killed"


def run_tz(tw, name, files):
    d = f"{tw}/mut/{name}"
    shutil.rmtree(d, ignore_errors=True); os.makedirs(d)
    for fn in os.listdir(tw):
        if os.path.isfile(f"{tw}/{fn}") and fn.endswith((".sv", ".vhd", ".v")):
            shutil.copy(f"{tw}/{fn}", d)
    for fn, text in files.items():
        t = text if "`timescale" in text else "`timescale 1ns/1ps\n" + text
        open(f"{d}/{fn}", "w").write(t)
    ok = sh(f"set -e; cd {d}; xvhdl synchronizer_n.vhd data_writer.vhd > xvhdl.log 2>&1; "
            f"xvlog -sv cand_gen_pkg.sv cand_gen_core.sv cand_gen_core_old.sv sg_b_envmem.sv fifo_xpm.sv "
            f"fifo_dc_axi_xpm.sv sg_b_top.sv sg_b_top_old.sv tb_tzdiff.sv > xvlog.log 2>&1; "
            f"xvlog $XILINX_VIVADO/data/verilog/src/glbl.v > glbl.log 2>&1; "
            f"xelab -debug off -L xpm -L unisims_ver tb_tzdiff glbl -s tb > xelab.log 2>&1; xsim tb -R > xsim.log 2>&1")
    if not ok:
        return "compile-error"
    line = [l for l in open(f"{d}/xsim.log") if l.startswith("TZDIFF")]
    if not line:
        return "no-result"
    shutil.rmtree(d, ignore_errors=True)
    return "survived" if line[0].rstrip().endswith("mismatches 0") else "killed"


def main():
    cw, tw = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2]); only = sys.argv[3:]
    src = {CORE: open(f"{ip}/{CORE}").read(), TOP: open(f"{ip}/{TOP}").read()}
    res = {}
    for name, fn, old, new in M:
        if only and name not in only:
            continue
        n = src[fn].count(old)
        if n != 1:
            res[name] = f"BAD PATTERN ({n})"; print(f"{name:16s} {res[name]}", flush=True); continue
        text = src[fn].replace(old, new)
        out = "survived"
        if fn == CORE:
            for cfg in CFG:
                out = run_core(cw, name, text, cfg)
                if out != "survived":
                    out = f"{out} ({cfg})"; break
        if out == "survived":
            out = run_tz(tw, name, {fn: text})
            if out != "survived":
                out = f"{out} (drop-in differential)"
        if out == "survived" and name in ARGUED:
            out = "equivalent (argument in ARGUED)"
        if out == "survived" and name in EQUIV:
            ok, why = EQUIV[name]()
            out = f"equivalent, shown by search: {why}" if ok else f"survived; search FAILED: {why}"
        res[name] = out
        print(f"{name:16s} {out}", flush=True)
    k = sum(v.startswith("killed") for v in res.values())
    e = sum(v.startswith("equivalent") for v in res.values())
    print(f"{len(res)} mutants: {k} killed, {e} equivalent, {len(res) - k - e} other")


if __name__ == "__main__":
    main()
