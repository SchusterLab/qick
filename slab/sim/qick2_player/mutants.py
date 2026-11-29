"""Check that the replay catches bugs: one-line mutants of qick2_player.sv, each replayed
on the given cases; every mutant must fail some case.

    python mutants.py WORKDIR CASES.json [CASES.json ...]
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
SRC = os.path.join(REPO, "firmware", "ip", "qick2_player_v1", "src", "qick2_player.sv")

MUTANTS = [
    ("lookup bits valid only if written after the entry cycle",
     "for (int j = 0; j < NBUS; j++) ws_n[j] = (ent ? 1'b0 : ws_r[j]) | bus_we[j];",
     "for (int j = 0; j < NBUS; j++) ws_n[j] = (ent ? 1'b0 : ws_r[j] | bus_we[j]);"),
    ("no overrun comparator (late block end flagged only when taken)",
     "end else if (run_r && more_r && edue && !ov_r) begin", "end else if (1'b0) begin"),
    ("no queued comparator (late command flagged only when it starts)",
     "vm[i] = (i < qn_r) && qeq_r[i];", "vm[i] = 1'b0;"),
    ("slot snapshot takes the slot writes of the cycle after the entry",
     "p1_r[i] <= sbase_r[i] + acc_r[i][0]", "p1_r[i] <= sbase_n[i] + acc_r[i][0]"),
    ("ramp end uses n^2/2 instead of n(n-1)/2",
     "rsd1 <= (EPW+1)'(r.dur) - 1'b1;", "rsd1 <= (EPW+1)'(r.dur);"),
    ("frame write applied after the cycle's pulse",
     "f0 = fw[pr.fi];", "f0 = frm_r[pr.fi];"),
    ("late compare on 8 bits of time",
     "ceq_r <= rp[2*MP-2].S == rp[2*MP-2].t;", "ceq_r <= rp[2*MP-2].S[7:0] == rp[2*MP-2].t[7:0];"),
    ("loop test read ahead off by one",
     "else                                                cX1 = cp1_r[li];",
     "else                                                cX1 = {1'b0, cnt_r[li]};"),
    ("lookup decided one cycle late",
     "dnear_n = ent ? cX.dnext : (r_r <= DL0);", "dnear_n = ent ? cX.dnext : (r_r < DL0);"),
    ("boundary does not wait for the target word",
     "drdy_n = !ent && !dfire && dec_r && (dlc_r <= 8'd1);", "drdy_n = !ent && !dfire && dec_r;"),
    ("schedule stream: entry k+1 taken from the queue's second slot",
     "if (kge_r) nx = (sqn_r != 0) ? sq_r[0] : s_q2;", "if (kge_r) nx = (sqn_r > 1) ? sq_r[1] : s_q2;"),
    ("time offset ignored in the due test",
     "- (e.toff_en ? RW'(snap_r[e.toff % NS]) : RW'(0));", ";"),
    ("time-offset lead not waited for",
     "(!sl_r[RW-1] && (!ec_r.toff_en || wc_r >= 3'(TL))));", "(!sl_r[RW-1]));"),
    ("loop test read ahead without the block's own level clear",
     "if (S_r.lvl_en && (S_r.lvl % NL) == li)              cX1",
     "if (1'b0)              cX1"),
    ("entry 0 of an entered block compared with the wrong elapsed time",
     "cA = cand(S_r,  elA0,", "cA = cand(S_r,  elA1,"),
    ("block end due one cycle early",
     "edue = r_r[RW-1];", "edue = r_r[RW-1] || r_r == 0;"),
    ("successor link taken before the minimum block length",
     "default:   rdyL = (wc_r >= 3'(L_MIN));", "default:   rdyL = 1'b1;"),
    ("command started before its word is read",
     "popped = !runA && (qn_r != 0) && qle_r[0] && (hrdy_r || hbm_r);",
     "popped = !runA && (qn_r != 0) && qle_r[0];"),
    ("time-offset slack not refreshed when the snapshot is ready",
     "else if (ec_r.toff_en && wc_r == 3'd3) sl_n", "else if (1'b0) sl_n"),
    ("entry-time decision reads the bits of the following cycle",
     "cD = cand(cd_r, '0, '0, '0, 1'b1, ns_r, np_r, ws_r, bv_r);",
     "cD = cand(cd_r, '0, '0, '0, 1'b1, ns_r, np_r, ws_r | bus_we, bv_n);"),
    ("entry-time decision lead counted from the following cycle",
     "dec_n = 1'b1; dlc_n = 8'(D_LEAD - 2);", "dec_n = 1'b1; dlc_n = 8'(D_LEAD - 1);"),
    ("command started from the elapsed time of the wrong queue slot",
     "elB_n = popped ? dd1 : dd0;", "elB_n = dd0;"),
]


def main():
    work = os.path.abspath(sys.argv[1])
    os.makedirs(work, exist_ok=True)
    src = open(SRC).read()
    only = os.environ.get("MUTANTS")        # e.g. MUTANTS=6 to rerun one
    caught = ran = 0
    for k, (name, old, new) in enumerate(MUTANTS):
        if only is not None and str(k) not in only.split(","):
            continue
        if src.count(old) != 1:
            raise SystemExit(f"mutant {k}: pattern found {src.count(old)} times")
        path = os.path.join(work, f"mut{k}.sv")
        ran += 1
        open(path, "w").write(src.replace(old, new))
        env = dict(os.environ, QICK2_PLAYER_RTL=path)
        r = subprocess.run([sys.executable, os.path.join(HERE, "replay.py"), os.path.join(work, f"m{k}")]
                           + sys.argv[2:], env=env, capture_output=True, text=True)
        last = [l for l in r.stdout.splitlines() if l.startswith("total")]
        failed = r.returncode != 0
        caught += failed
        print(f"mutant {k} ({name}): {'caught' if failed else 'NOT CAUGHT'}; {last[-1] if last else r.stderr[-300:]}")
    print(f"{caught} of {ran} mutants caught")
    return 0 if caught == ran else 1


if __name__ == "__main__":
    sys.exit(main())
