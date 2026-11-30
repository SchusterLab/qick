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
     "ws_n = ent ? (Ee ? (wE | wO) : wO) : (ws_r | wE | wO);",
     "ws_n = ent ? (Ee ? wO : '0) : (ws_r | wE | wO);"),
    ("no overrun comparator (late block end flagged only when taken)",
     "ovrE  = run_r && w0_r.v && edueE && !ov_r;", "ovrE  = 1'b0;"),
    ("no queued comparator (late command flagged only when it starts)",
     "if (i < qn_r && qeE_r[i]) begin c = c + 1; if (f < 0) f = i; end", "if (1'b0) begin c = c + 1; if (f < 0) f = i; end"),
    ("slot snapshot takes the odd cycle's slot writes when entered at the even",
     "snb_n[i] = Ee ? sbE[i] : sbase_n[i];", "snb_n[i] = sbase_n[i];"),
    ("ramp end uses n^2/2 instead of n(n-1)/2",
     "ddq <= ddp[MP-2] - (EPW+1)'(rp[MP-2].dur);", "ddq <= ddp[MP-2];"),
    ("frame write applied after the cycle's pulse",
     "f0 = fw[pr.fi];", "f0 = frm_r[pr.fi];"),
    ("late compare on 8 bits of time",
     "ceq_r <= rp[2*MP-2].S == rp[2*MP-2].t;", "ceq_r <= rp[2*MP-2].S[7:0] == rp[2*MP-2].t[7:0];"),
    ("loop test read ahead off by one",
     "else                                                cX1 = cp1_r[li];",
     "else                                                cX1 = {1'b0, cnt_r[li]};"),
    ("lookup decided one cycle late (even cycle)",
     "fl[k][2] = (rv[k] <= DLm1);", "fl[k][2] = (rv[k] < DLm1);"),
    ("boundary does not wait for the target word",
     "NX_LOOKUP: begin rdyE = (LW == 0) || (dec_r && dz0_r);", "NX_LOOKUP: begin rdyE = (LW == 0) || dec_r;"),
    ("schedule stream: bank order ignored",
     "e = entry_t'((sw1_r ^ (i == 1)) ? s1_q : s0_q);", "e = entry_t'((i == 1) ? s1_q : s0_q);"),
    ("time offset ignored in the due test",
     "tv = s4[j].e.toff_en ? snc[s4[j].e.toff % NS] : '0;", "tv = '0;"),
    ("time-offset lead not waited for",
     "(dE0_r && (!w0_r.e.toff_en || we_r >= 3'(TL)));", "(dE0_r);"),
    ("loop test read ahead without the block's own level clear",
     "if (S_r.lvl_en && (S_r.lvl % NL) == li)              cX1",
     "if (1'b0)              cX1"),
    ("entry 0 of an entered block compared with the wrong elapsed time",
     "cAe = cand(S_r,  elRe, 1'b1,", "cAe = cand(S_r,  elRe + 1'b1, 1'b1,"),
    ("block end due one cycle early",
     "fl[k][0] = rv[k][RW-1];", "fl[k][0] = rv[k][RW-1] || (rv[k] == '0);"),
    ("successor link taken before the minimum block length",
     "default:   begin rdyE = (we_r >= 3'(L_MIN)); rdyO = (we_r >= 3'(L_MIN - 1)); end",
     "default:   begin rdyE = 1'b1; rdyO = 1'b1; end"),
    ("pair rule ignored (boundary in the cycle after an odd-cycle event)",
     "fireE = run_r && !w0_r.v && edueE && (!last_r || rdyE) && !evo_r;",
     "fireE = run_r && !w0_r.v && edueE && (!last_r || rdyE);"),
    ("a new iteration's first tokens use the old snapshot bank",
     "tkE = tfill(tkE, cX.hx, cX.ix, base_n, cb_n, !bk_r); end", "tkE = tfill(tkE, cX.hx, cX.ix, base_n, cb_n, bk_r); end"),
    ("command started from the elapsed time of the wrong queue slot",
     "elB_n = (qn_r > 1) ? RW'(te + 2'd2 - qT_r[1])", "elB_n = (qn_r > 1) ? RW'(te + 2'd2 - qT_r[0])"),
    ("short notice not flagged at arrival",
     "crE.s_valid = shE;", "crE.s_valid = 1'b0;"),
    ("short-notice command started at its time, before arrival + notice",
     "TeE = shE ? te + TW'(CNOTICE) : inE.ct;", "TeE = inE.ct;"),
    ("odd-cycle arrival's notice counted from the even cycle",
     "shO = inO.cv && (inO.ct < to_ + TW'(CNOTICE));", "shO = inO.cv && (inO.ct < te + TW'(CNOTICE));"),
    ("serialiser: odd cycle's token first",
     "s   = first ? tkE_r : tkO_r;", "s   = first ? tkO_r : tkE_r;"),
    ("odd cycle's read uses entry k's slack after entry k was read",
     "dOx   = goCE ? dO1_r : dO0_r;", "dOx   = dO0_r;"),
    ("odd-cycle decision's lead counted from the even cycle",
     "dlc_n = 8'(D_LEAD - 1); taddr_n = bCO.taddr;", "dlc_n = 8'(D_LEAD - 2); taddr_n = bCO.taddr;"),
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
