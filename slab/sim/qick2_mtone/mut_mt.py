"""Mutants of mt_core.sv (multi-tone readout generator).

Each mutant is one textual change. It runs in xsim on the stimulus that check_mt.py wrote
(WORKDIR, after `check_mt.py WORKDIR`) and its output (words, clip, dvalid) is compared
with the unmutated run, which is bit-exact to mt_model.py. A mutant is killed when any line
differs, in the first configuration that shows it (CFGS order). Survivors are listed; each
must be resolved by a new test or by a search showing it is equivalent.

    python mut_mt.py WORKDIR [NAME ...]
"""
import os, shutil, subprocess, sys
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import check_mt as cm                        # noqa: E402

ip = os.path.normpath(f"{here}/../../../firmware/ip/qick2_mtone_v1/src")
CORE = "mt_core.sv"
CFGS = ["edges", "random", "loud", "flat", "n8", "fall"]

M = [
    ("seq_fl_sub", "ev_nclk - sumL[16:0]", "ev_nclk - Lr[16:0]"),
    ("seq_hf", "hf = ({1'b0, ev_nclk} > sumL);", "hf = ({1'b0, ev_nclk} >= sumL);"),
    ("seq_first", "s0 = hf ? nx_f[NSL] : nx_n[NSL];", "s0 = nx_f[NSL];"),
    ("seq_left_first", "? fl : ln_f[NSL]) : ln_n[NSL];", "? fl - 1'b1 : ln_f[NSL]) : ln_n[NSL];"),
    ("seq_left_first_n", "? fl : ln_f[NSL]) : ln_n[NSL];", "? fl : ln_f[NSL]) : ln_f[NSL];"),
    ("seq_rem", "rem <= ev_nclk - 1'b1;", "rem <= ev_nclk;"),
    ("seq_next_left", "left == 17'd1 && sl != SEND", "left == 17'd2 && sl != SEND"),
    ("seq_next_cont", "if (cont && left == 17'd1", "if (left == 17'd1"),
    ("seq_next_tab", "s0 = hasf ? nx_f[sl] : nx_n[sl];", "s0 = nx_f[sl];"),
    ("seq_left_next", "? flen : ln_f[sl]) : ln_n[sl];", "? flen + 1'b1 : ln_f[sl]) : ln_n[sl];"),
    ("seq_left_next_n", "? flen : ln_f[sl]) : ln_n[sl];", "? flen : ln_f[sl]) : ln_f[sl];"),
    ("seq_emit", "sl <= s0;  emit <= (s0 != SEND);\n         left <= hasf ?",
     "sl <= s0;  emit <= 1'b0;\n         left <= hasf ?"),
    ("tab_Lf", "b = b + sg_len[16*(NS+i) +: 16];", "b = b + sg_len[16*i +: 16];"),
    ("tab_slen_fall", "{1'b0, sg_len[16*(i-1) +: 16]}", "{1'b0, sg_len[16*i +: 16]}"),
    ("tab_nf_flat", "if (i == NS) nf = i;", "if (i == NS) nf = nf;"),
    ("tab_nn", "nf = i; nn = i;", "nf = i; nn = nn;"),
    ("tab_ln_f", "ln_f[i] <= (nx_f[i] == SEND || nx_f[i] == NS) ? 17'd0 : slen[nx_f[i]];",
     "ln_f[i] <= (nx_f[i] == SEND || nx_f[i] == NS) ? 17'd0 : slen[nx_f[i]] - 1'b1;"),
    # (slen[nx_n[i]] in place of slen[nx_f[i]] is equivalent: the two tables differ only where
    #  nx_f[i] is the flat, which is masked here and read from fl/flen instead)
    ("tab_ln_n", "ln_n[i] <= (nx_n[i] == SEND) ? 17'd0 : slen[nx_n[i]];", "ln_n[i] <= (nx_n[i] == SEND) ? 17'd0 : slen[nx_n[i]] + 1'b1;"),
    # (the value at nx_n == SEND is a don't-care: sl becomes SEND and left is not read then)
    ("tab_sumL", "sumL <= Lr + Lf;", "sumL <= Lr + Lf + 1'b1;"),
    ("ev_dur", "e_dur <= {((sl == NS) ? flen : slen[sl]), 4'd0};", "e_dur <= {1'b0, ((sl == NS) ? flen : slen[sl]), 3'd0};"),
    ("ev_r_fall", "(sl > NS) ? sl - 1 : 0;", "(sl > NS) ? sl : 0;"),
    ("ev_etop", "e_g  <= (sl == NS) ? etop  :", "e_g  <= (sl == NS) ? 16'd32767 :"),
    ("ev_gacc", "e_ga <= (sl == NS) ? 28'd0 : sg_gacc[28*r +: 28];", "e_ga <= 28'd0;"),
    ("ev_grate", "e_gr <= (sl == NS) ? 32'd0 : sg_grate[32*r +: 32];", "e_gr <= sg_grate[32*r +: 32];"),
    ("pd_new", "pd[0] <= ev_valid ? ev_phase : php1;", "pd[0] <= php1;"),
    ("md_new", "md[0] <= ev_valid ? ev_mask :", "md[0] <= ev_valid ? mask1 :"),
    ("jf_wrap", "facc <= (jc == 4'd15) ? 32'd0", "facc <= (jc == 4'd14) ? 32'd0"),
    ("tone_phase", "pa <= tph[32*gk +: 32] + pd[gk];", "pa <= tph[32*gk +: 32];"),
    ("tone_t", "tr <= td[gk];", "tr <= td[0];"),
    ("tone_m8", "m8 <= m7 + pp7;", "m8 <= m7 + pp6;"),
    ("ft_s12", "s12 <= q1r + q2r;", "s12 <= q1r;"),
    ("ft_shift", "m7 <= q0s + {s12, 17'd0};", "m7 <= q0s + {s12[13:0], 18'd0};"),
    ("ft_q1", "q1 <= ah * bl;", "q1 <= ah * bh;"),
    ("ft_split", "al <= fr[16:0];", "al <= {1'b0, fr[15:0]};"),
    ("lane_jf", "th <= pb + jf[gj];", "th <= pb + jf[(gj + 1) % L];"),
    ("tab_ib", "ib <= ~th[29:20];", "ib <= th[29:20];"),
    ("dk_xor", "dk8 <= dkr[fd7b ^ 8'h80];", "dk8 <= dkr[fd7b];"),
    ("mn_sel", "mn6 <= q9[0] ? s0 : c0;", "mn6 <= q9[1] ? s0 : c0;"),
    ("ot_sel", "ot6 <= q9[0] ? c0[16:9] : s0[16:9];", "ot6 <= q9[0] ? c0[15:8] : s0[15:8];"),
    ("tay_p3", "p3 <= dk6 * $signed({1'b0, ot6[7:6]});", "p3 <= dk6 * $signed({1'b0, ot6[6:5]});"),
    ("tay_z9", "z9 <= pa8 + (pb8 <<< 4);", "z9 <= pa8 + (pb8 <<< 3);"),
    ("tay_round", "cr <= (z9 + 19'sd512) >>> 10;", "cr <= (z9 + 19'sd511) >>> 10;"),
    ("tay_sign", "$signed({1'b0, mn10}) + cr : $signed({1'b0, mn10}) - cr;", "$signed({1'b0, mn10}) - cr : $signed({1'b0, mn10}) + cr;"),
    ("fold_neg", "(q11 == 2'd1 || q11 == 2'd2)", "(q11 == 2'd2 || q11 == 2'd3)"),
    ("ak_stage", "ak <= mk[CA-1] ? ag : 16'sd0;", "ak <= mk[CA-2] ? ag : 16'sd0;"),
    ("mk_bit", "mk[2] <= md[gk][gk];", "mk[2] <= md[gk][0];"),
    ("casc_round", "p <= m + 40'sd65536;", "p <= m + 40'sd65535;"),
    ("casc_sum", "p <= $signed(pv[gk-1][40*gj +: 40]) + m;", "p <= m;"),
    ("x_shift", "assign x_in[20*gj +: 20] = pl >>> 17;", "assign x_in[20*gj +: 20] = pl >>> 16;"),
    ("eg_round", "egm <= ea * ga + 32'sd16384;", "egm <= ea * ga;"),
    ("eg_gate", "eg <= ac2 ? (egm >>> 15) : 17'sd0;", "eg <= (egm >>> 15);"),
    ("y_round", "yp <= ym + 37'sd16384;", "yp <= ym + 37'sd16383;"),
    ("sat_hi", "(yv > 22'sd32767) ? 16'h7fff", "(yv > 22'sd32767) ? 16'h7ffe"),
    ("sat_lo", "(yv < -22'sd32768) ? 16'h8000", "(yv < -22'sd32768) ? 16'h8001"),
    ("clip_hi", "cl[gj] <= (yv > 22'sd32767) || (yv < -22'sd32768);", "cl[gj] <= (yv < -22'sd32768);"),
    ("clip_lo", "cl[gj] <= (yv > 22'sd32767) || (yv < -22'sd32768);", "cl[gj] <= (yv > 22'sd32767);"),
    ("dvalid", "dvalid <= av[AS+4];", "dvalid <= av[AS+3];"),
    ("ad_new", "ad[1] <= ev_valid || cont;", "ad[1] <= cont;"),
    ("gd_new", "gd[1] <= ev_valid ? ev_gain : g1;", "gd[1] <= g1;"),
    ("x_delay", ".D(AS - 1 - XS)) x_dly", ".D(AS - XS)) x_dly"),
    ("e_delay", ".D(AS - 1 - ES)) e_dly", ".D(AS - ES)) e_dly"),
    ("pl", "localparam PL  = 35;", "localparam PL  = 34;"),
]
# Survivors shown equivalent by argument (each line is the reason; the mutant also
# survives every configuration above):
#   seq_next_cont: without "cont", the sequencer also advances in the last clock of a pulse;
#     the slot it emits plays in clocks outside every pulse (a start emits its own first slot
#     in its own clock and overrides), where the output is 0 (eg = 0 by the ad gate, and
#     x = 0 since the mask is 0 there).
#   eg_gate: idle clocks have mask 0, so every a_k is 0 and x = (0 + 2^16) >> 17 = 0;
#     y = 0 whatever eg; the gate and the idle mask are two redundant guards of the same zero.
ARGUED = {"seq_next_cont", "eg_gate"}
EQUIV = {}


def run(work, name, text, cfg):
    g = f"{work}/{cfg}"
    d = f"{work}/mut/{name}_{cfg}"
    shutil.rmtree(d, ignore_errors=True); os.makedirs(d)
    for fn in ("cfg.hex", "stim.hex", "tb_mt_core.sv", "cand_gen_pkg.sv", "cand_gen_core.sv"):
        shutil.copy(f"{g}/{fn}", d)
    open(f"{d}/{CORE}", "w").write(text)
    p = cm.CONFIGS[cfg]
    nt, ns = p.get("NT", 6), p.get("NS", 4)
    script = (f"set -e; cd {d}; xvlog -sv cand_gen_pkg.sv cand_gen_core.sv {CORE} tb_mt_core.sv > xvlog.log 2>&1; "
              f"xelab -debug off -generic_top NT={nt} -generic_top NS={ns} -generic_top K={p.get('K', 1500)} "
              f"tb_mt_core -s tb > xelab.log 2>&1; xsim tb -R > xsim.log 2>&1")
    r = subprocess.run(["nice", "-n", "15", cm.VSH, "bash", "-c", script])
    if r.returncode != 0:      # the simulator's C compile fails now and then under load: retry once
        r = subprocess.run(["nice", "-n", "15", cm.VSH, "bash", "-c", script])
    if r.returncode != 0:
        return "compile-error"
    same = open(f"{d}/out.txt").read() == open(f"{g}/out.txt").read()
    shutil.rmtree(d, ignore_errors=True)
    return "survived" if same else "killed"


def main():
    work = os.path.abspath(sys.argv[1]); only = sys.argv[2:]
    src = open(f"{ip}/{CORE}").read()
    res = {}
    for name, old, new in M:
        if only and name not in only:
            continue
        n = src.count(old)
        if n != 1:
            res[name] = f"BAD PATTERN ({n})"; print(name, res[name], flush=True); continue
        text = src.replace(old, new)
        out = "survived"
        for cfg in (os.environ.get("MUT_CFGS", "").split() or CFGS):
            out = run(work, name, text, cfg)
            if out != "survived":
                out = f"{out} ({cfg})"; break
        if out == "survived" and name in ARGUED:
            out = "equivalent (argument in ARGUED)"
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
