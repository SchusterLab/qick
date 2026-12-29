"""Check that the replay catches bugs: one-line mutants of qick2_player.sv, each replayed
on the given cases; every mutant must fail some case.

    python mutants.py WORKDIR CASES.json [CASES.json ...]

MUTANTS=slim or MUTANTS=frames in the environment: the other two lists.
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
SRC = os.path.join(REPO, "firmware", "ip", "qick2_player_v1", "src", "qick2_player.sv")

MUTANTS = [
    ("lookup bits written in the entry cycle not counted",
     "ws_e = ent_r ? i2.bwe : (ws_r | i2.bwe);", "ws_e = ent_r ? '0 : (ws_r | i2.bwe);"),
    ("no queued comparator (late command flagged only when it starts)",
     "qz_r[i] <= i1.v && cq_v[i] && cq_z[i] && !(bF && QIW'(i) == ch_r);", "qz_r[i] <= 1'b0;"),
    ("an arrival due now not recorded as queued",
     "arr_q  = arr_ok && i1.dle[1] && !i1.dle[0];", "arr_q  = 1'b0;"),
    ("slot writes applied a cycle late",
     "if (i1.swe[i]) sbase_r[i] <= i1.swd[i*SW +: SW];",
     "if (i2.swe[i]) sbase_r[i] <= i2.swd[i*SW +: SW];"),
    ("timed slot write one cycle late not flagged (silent shift to the next pass)",
     "assign tl_arr = i1.v && i1.tv && ((SLIM ? i1.xslt : i1.xs < 0) || th_v[i1.ti]);",
     "assign tl_arr = i1.v && i1.tv && ((SLIM ? i1.xslt : i1.xs < -1) || th_v[i1.ti]);"),
    ("timed slot write over a held one not flagged",
     "assign tl_arr = i1.v && i1.tv && ((SLIM ? i1.xslt : i1.xs < 0) || th_v[i1.ti]);",
     "assign tl_arr = i1.v && i1.tv && (SLIM ? i1.xslt : i1.xs < 0);"),
    ("held timed slot write applied a cycle late",
     "th_z[i] <= SLIM ? i1.xs1 : i1.xs == 1;", "th_z[i] <= SLIM ? i1.xs1 : i1.xs == 0;"),
    ("toFrameStart treated as toFrame",
     "PW'(qm[MP-2] >> RF) - (rp[SHORT ? 0 : 2*MP-2].ramp_end[0] ? pm[MP-2] : '0);",
     "PW'(qm[MP-2] >> RF) - pm[MP-2];"),
    ("ramp end uses n^2/2 instead of n(n-1)/2",
     "ddq <= ddp[MP-2] - (EPW+1)'(rp[SHORT ? 0 : MP-2].dur);", "ddq <= ddp[MP-2];"),
    ("toFrame continues the starting frequency (the old rule)",
     "PW'(qm[MP-2] >> RF) - (rp[SHORT ? 0 : 2*MP-2].ramp_end[0] ? pm[MP-2] : '0);",
     "PW'(qm[MP-2] >> RF);"),
    ("frame write applied after the cycle's pulse",
     "f0 = pr.fwv ? pr.fwd : frm_x[pr.fi];", "f0 = frm_x[pr.fi];"),
    ("late compare on 8 bits of time",
     "pr.late <= r.S != r.t;", "pr.late <= r.S[7:0] != r.t[7:0];"),
    ("loop test off by one",
     "condNow = (c + 1'b1) < {1'b0, cd_r.l_count};", "condNow = c < {1'b0, cd_r.l_count};"),
    ("loop test without the block's own level clear",
     "c = (cd_r.lvl_en && (cd_r.lvl % NL) == (cd_r.l_lvl % NL)) ? '0 :", "c = (1'b0) ? '0 :"),
    ("lookup decided one cycle late",
     "last_r && !dec_e && rA_le(DK - 1);", "last_r && !dec_e && rA_le(DK - 2);"),
    ("boundary does not wait for the target word",
     "gAn = !last_r || (isLook ? (dec_e && !dF_r && dcge_r) :", "gAn = !last_r || (isLook ? dec_e :"),
    ("minimum block length not waited for",
     "(isFetch ? fwn_r : 1'b1));", "1'b1);"),
    ("time offset left out of the start time",
     "n.S = e4.S + TW'(e4.tof);", "n.S = e4.S;"),
    ("iteration entered one cycle early",
     "aFn  = !aF_r && !bF_r && run_r && rAle1_r &&", "aFn  = !aF_r && !bF_r && run_r && rA_le(2) &&"),
    ("command started one cycle early",
     "(cq_hz[i] && cq_lo[i] <= 3);", "(cq_hz[i] && cq_lo[i] <= 4);"),
    ("command block word not waited for",
     "rdHn  = arrH ? (1 >= CR) : (cq_age[ch_r] + 1 >= CR);", "rdHn  = 1'b1;"),
    ("command start in the cycle after a boundary",
     "bFn = !aF_r && !bF_r && roomn && hdH",
     "bFn = roomn && hdH"),
    ("iterations outstanding not limited",
     "roomn = (nseen_r - fin1_r) < DQ;", "roomn = 1'b1;"),
    ("a finish seen one cycle early",
     "nseen_r <= nseen_r + hand - fin1_r;", "nseen_r <= nseen_r + hand - efin;"),
    ("FIFO credit off by one",
     "lt[m] = int'(cnt_f_r) < FIFO + 2 - m;", "lt[m] = int'(cnt_f_r) <= FIFO + 2 - m;"),
    ("dropped record keeps its credit",
     "n = {1'b0, cnt_f_r} + emit - start_p - drop_p;", "n = {1'b0, cnt_f_r} + emit - start_p;"),
    ("order check ignores the previous record",
     "bad  = good && ((lstSv_r && e5.S <= lstS_r) || e5.dend <= e5.S);", "bad  = good && (e5.dend <= e5.S);"),
    ("no gap check",
     "gap = !Rv[0] && !Av && hz[PIPE-2].v && hz[PIPE-2].le;", "gap = 1'b0;"),
    ("horizon compare one cycle early",
     "hzl_r <= hz[0].H[HZL-1:0] <= tHz_r[HZL-1:0];", "hzl_r <= hz[0].H[HZL-1:0] < tHz_r[HZL-1:0];"),
    ("horizon ignores the iteration just handed over",
     "else if (push_r)      begin hz[0].v <= hzv_r; hz[0].H <= base_r; hz[0].b <= cb_r; end\n", ""),
    ("an arrival's due flag for the next cycle taken from this cycle",
     "if (k < 3) le_r[k] <= at[k] ? A.le1 :", "if (k < 3) le_r[k] <= at[k] ? A.le :"),
    ("front flags not shifted with a pop",
     "(popR ? le1_r[k+1] : le1_r[k]);", "le1_r[k];"),
    ("late decision not flagged",
     "d.late = dF_r && dlate_r;", "d.late = 1'b0;"),
    ("re-entered lookup block keeps the old decision",
     "dec_e = ent_r ? 1'b0 : dec_r;", "dec_e = dec_r;"),
    ("missing pulse not detected",
     "e4.mP <= !e3b.mE && ({1'b0, e.pulse} >= np_r);", "e4.mP <= 1'b0;"),
    ("late boundary not flagged",
     "la = aF && !zA_r;", "la = 1'b0;"),
    ("start command does not clear the loop counters",
     "if (bFa_r[0]) cnt_r[j] <= '0;", "if (1'b0) cnt_r[j] <= '0;"),
]

# mutants of the SLIM = 1 code, caught by replay.py --lock (or by the RTL's own checks)
SLIM_MUTANTS = [
    ("a start very late at arrival read from the low bits of its time",
     "cq_vl[i] <= {2{i1.xvl}};", "cq_vl[i] <= '0;"),
    ("command block word read a cycle earlier without the bypass",
     "bq0 <= bmemC[RDLATE ? i1.cb : cmd_blk];", "bq0 <= bmemC[cmd_blk];"),
    ("held timed slot write applied a cycle late",
     "THW'(th_c[i] >> (j*THW)) == THW'(tk[3] >> (j*THW))", "THW'(th_c[i] >> (j*THW)) == THW'(tk[2] >> (j*THW))"),
    ("held timed slot write due in the cycle after it arrived missed",
     "(th_n[i] ? &th_a : &th_e[i])", "(!th_n[i] && &th_e[i])"),
    ("held timed slot write compared with the time held before it", "(th_n[i] ? &th_a : &th_e[i])", "&th_e[i]"),
    ("held timed slot write compared in all parts but one", "(th_n[i] ? &th_a : &th_e[i])", "(th_n[i] ? &th_a : &th_e[i][THS-1:1])"),
    ("the head's readiness of the popped slot", "(bF ? rn[chT1_r] : rn[chT_r])", "rn[chT_r]"),
    ("queued start due a cycle late",
     "cq_e3[i] <= cq_T[i] == tk[4];  cq_due3[i] <= cq_due3[i] || cq_T[i] == tk[4];",
     "cq_e3[i] <= cq_T[i] == tk[3];  cq_due3[i] <= cq_due3[i] || cq_T[i] == tk[3];"),
    ("rA flag of the wrong candidate",
     "rAhz_r  <= bEntA ? cz_h[2] : aSuccA ? cz_h[1] : cz_h[0];", "rAhz_r  <= bEntA ? cz_h[2] : cz_h[0];"),
    ("accumulator not cleared at a link that resets the level",
     "acl_r[j] <= last_r && lbs_r[j];", "acl_r[j] <= 1'b0;"),
    ("loop count compared on level 0 only",
     "(j == 0) && ({1'b0, cnt_r[cd_r.l_lvl % NL]} + 1'b1)", "(j == 0) && ({1'b0, cnt_r[0]} + 1'b1)"),
    ("payload of an unresolved record written",
     "pw_we = SLIM ? ep[EPW_].v && ep[EPW_].good : Av;", "pw_we = SLIM ? ep[EPW_].v : Av;"),
    # slab/notes/qick2-lean.md
    ("accumulator not cleared at a level's last", "acz_r[j] <= bFa_r[0] || (aLast && lc_r[j] && !lb_r[j]);", "acz_r[j] <= bFa_r[0];"),
    ("accumulator cleared where the link steps it", "(aLast && lc_r[j] && !lb_r[j]);", "(aLast && lc_r[j]);"),
    ("accumulator not stepped by the loop link", "ace_r[j] <= (aRep && rs_r[j]) || (aLast && lb_r[j]);", "ace_r[j] <= (aRep && rs_r[j]);"),
    ("snapshot written a cycle early", "spw_v = SLIM ? sp3d_v : sp3_v;  assign spw_id = SLIM ? sp3d_id : sp3_id;", "spw_v = sp3_v;  assign spw_id = sp3_id;"),
    ("snapshot takes the slot base a cycle early", "if (sbE_r[i]) sbase_r[i] <= sbT_r[i] ? i2.td : sbH_r[i] ? th_d[i] : i2.swd[i*SW +: SW];",
     "if (i1.swe[i] || (i1.tio[i] ? i1.xsle : th_f[i])) sbase_r[i] <= i1.tio[i] && i1.xsle ? i1.td : !i1.tio[i] && th_f[i] ? th_d[i] : i1.swd[i*SW +: SW];"),
    ("timed slot write due at arrival not taken", "sbT_r[i] <= i1.tio[i] && i1.xsle;", "sbT_r[i] <= 1'b0;"),
    ("held slot write lost to the untimed data", "sbH_r[i] <= !i1.tio[i] && th_f[i];", "sbH_r[i] <= 1'b0;"),
    ("held slot write does not enable the base", "(i1.tio[i] ? i1.xsle : th_f[i]);", "(i1.tio[i] && i1.xsle);"),
    ("early timed slot write applied at arrival", "(i1.tio[i] ? i1.xsle : th_f[i]);", "(i1.tio[i] || th_f[i]);"),
    ("step written to every level of its slot", "sp_slot % NS == i && sp_lvl % NL == j;", "sp_slot % NS == i;"),
    ("step written to every slot of its level", "sp_slot % NS == i && sp_lvl % NL == j;", "sp_lvl % NL == j;"),
    ("block of a command found late from the wrong slot", "qb = cq_bm[qsi];", "qb = cq_bm[0];"),
    ("block of the slot behind the head", "hb_r <= SLIM ? Bhd : cq_b[chW_r];", "hb_r <= SLIM ? Bhd1 : cq_b[chW_r];"),
    ("last entry of a one-entry descriptor missed when queued", "? pn == 1 : k_r + 1'b1 ==", "? 1'b0 : k_r + 1'b1 =="),
    ("last entry flag of the finished descriptor", "? pn == 1 : dn1_r[h1])", "? pn == 1 : dn1_r[dhp_r])"),
    ("command time equal to the third compare missed", "cl4 = cl3 || ce3;", "cl4 = cl3;"),
    ("command time equal to the last compare missed", "dle: {cl4 || ce4,", "dle: {cl4,"),
    ("arrival due in the next cycle missed", "ep[8+EX].le1 <= aLe || aEq1;", "ep[8+EX].le1 <= aLe;"),
    ("arrival due in two cycles missed", "ep[8+EX].le2 <= aLe || aEq1 || ep[7+EX].r.S == tA2_r;", "ep[8+EX].le2 <= aLe || aEq1;"),
    ("arrival time copy a cycle off", "tA_r  <= SLIM ? tA1_r :", "tA_r  <= SLIM ? tA2_r :"),
    ("increment before the pulse left out", "ps_incb <= pr.incb;", "ps_incb <= '0;"),
]

# mutants of the frame ledger (FRM = 1), caught with frames_cases.py's cases: MUTANTS=frames
FRAMES_MUTANTS = [
    ("rate not applied in the cycle of a load", "dl_r[i] <= (rp[0].v && rp[0].ld ? fpw_r[i] : rt_r[i])", "dl_r[i] <= (rp[0].v && rp[0].ld ? '0 : rt_r[i])"),
    ("old rate in the cycle of a load", "dl_r[i] <= (rp[0].v && rp[0].ld ? fpw_r[i] : rt_r[i])", "dl_r[i] <= rt_r[i]"),
    ("load does not take the rates", "if (rp[0].v && rp[0].ld) rt_r[i] <= fpw_r[i];", ""),
    ("the loading pulse reads the old frame", "if (FRM && r.ld) begin pr.fwv", "if (FRM && 1'b0) begin pr.fwv"),
    ("a write beats a load in its cycle", "st_r[i] ? 2'd3 : (rp[0].v && rp[0].ld) ? 2'd2 : fwe_d[FPD-1][i] ? 2'd1", "st_r[i] ? 2'd3 : fwe_d[FPD-1][i] ? 2'd1 : (rp[0].v && rp[0].ld) ? 2'd2"),
    ("set treated as add", "&& rs.when_ == 2'd3;", "&& 1'b0;"),
    ("set of the wrong frame", "st_r[i] <= rs.v && rs.fi == FXW'(i)", "st_r[i] <= rs.v && rs.fi[1:0] == 2'(i)"),
    ("increment at every frame", "if (!rs.v || rs.fi != FXW'(i) || rs.when_ == 2'd0)", "if (!rs.v || rs.when_ == 2'd0)"),
    ("increment without 'when'", "|| rs.when_ == 2'd0) ig_r", ") ig_r"),
    ("prepared value a cycle late", "fpp_q[i] <= fpp_r[i];", "if (!(rp[0].v && rp[0].ld)) fpp_q[i] <= fpp_r[i];"),
    ("prepared frame seen a stage early", "fs_r[i] == 2'd2 ? fpp_q[i]", "fs_r[i] == 2'd2 ? fpp_r[i]"),
    ("prepared rate written to the frame too", "pw_i[FPD-2] == 4'(i))", "pw_i[FPD-2][2:0] == 3'(i))"),
    # fewer than eight frames (cases with 3 and 3x)
    ("a missing frame aliases onto one that is there", "r.fi = FRM ? FXW'(p.frame)", "r.fi = FRM ? FXW'(p.frame[2:0] % NF)"),
    ("a missing frame reads the last one", "frm_x[i] = '0;", "frm_x[i] = frm_r[NF-1];"),
    ("a loading pulse reads a missing prepared frame", "fpp_x[i] = '0;", "fpp_x[i] = fpp_r[0];"),
    ("rates right behind the frames", "pw_i[FPD-2] == 4'(8 + i))", "pw_i[FPD-2] == 4'(NF + i))"),
    ("a missing frame is not reported", "ps_nofr <= FRM && 4'(pr.fi) >= 4'(NF);", "ps_nofr <= 1'b0;"),
    ("the last frame reported as missing", "ps_nofr <= FRM && 4'(pr.fi) >= 4'(NF);", "ps_nofr <= FRM && 4'(pr.fi) >= 4'(NF - 1);"),
    ("rates survive a reset", "if (rst_i) begin rt_r[i] <= '0;  dl_r[i] <= '0; end", "if (rst_i && $isunknown(dl_r[i])) begin rt_r[i] <= '0;  dl_r[i] <= '0; end"),
    ("an update counted as an overlap", "&& !pr.upd &&", "&&"),
    # the record FIFO's registers: popped while all four are full only in these dense cases
    ("a record behind a pop overwritten by the arrival", "Rv[(k+1)%4] && k < 3 ? R", "Rv[(k+1)%4] && k < 2 ? R"),
    ("an arrival behind a pop lost", "Rv[(k+1)%4] && k < 3 ? R", "k < 3 ? R"),
    ("a waiting record overwritten", "else if (!Rv[k]) R[k] <= A.r;", "else R[k] <= A.r;"),
]


# not caught by any case: a late start always follows an earlier late fault, so the sticky flag and the first fault
# are already set (slab/notes/qick2-player-rtl.md)
EQUIVALENT = {"late compare on 8 bits of time"}


def main():
    work = os.path.abspath(sys.argv[1])
    os.makedirs(work, exist_ok=True)
    src = open(SRC).read()
    slim = os.environ.get("MUTANTS") == "slim"
    muts = SLIM_MUTANTS if slim else FRAMES_MUTANTS if os.environ.get("MUTANTS") == "frames" else MUTANTS
    only = os.environ.get("ONLY") if muts is not MUTANTS else os.environ.get("MUTANTS")     # e.g. MUTANTS=6 (or ONLY=6 with a list) to rerun one
    caught = ran = 0
    for k, (name, old, new) in enumerate(muts):
        if only is not None and str(k) not in only.split(","):
            continue
        if src.count(old) != 1:
            raise SystemExit(f"mutant {k}: pattern found {src.count(old)} times")
        path = os.path.join(work, f"mut{k}.sv")
        ran += 1
        open(path, "w").write(src.replace(old, new))
        env = dict(os.environ, QICK2_PLAYER_RTL=path)
        r = subprocess.run([sys.executable, os.path.join(HERE, "replay.py")] + ["--lock"] * slim + [os.path.join(work, f"m{k}")]
                           + sys.argv[2:], env=env, capture_output=True, text=True)
        last = [l for l in r.stdout.splitlines() if l.startswith(("total", "lockstep"))]
        failed = r.returncode != 0
        if slim and not failed:              # code that both players share shows no difference in lockstep: against the model's traces
            r = subprocess.run([sys.executable, os.path.join(HERE, "replay.py"), os.path.join(work, f"n{k}")] + sys.argv[2:],
                               env=dict(env, QICK2_PLAYER_SLIM="1"), capture_output=True, text=True)
            last = [l for l in r.stdout.splitlines() if l.startswith("total")]
            failed = r.returncode != 0
        same = name in EQUIVALENT and not failed
        caught += failed or same
        print(f"mutant {k} ({name}): {'caught' if failed else 'equivalent, as known' if same else 'NOT CAUGHT'}; {last[-1] if last else r.stderr[-300:]}")
    print(f"{caught} of {ran} mutants caught or known to be equivalent")
    return 0 if caught == ran else 1


if __name__ == "__main__":
    sys.exit(main())
