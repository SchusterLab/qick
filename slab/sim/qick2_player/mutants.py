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
    ("lookup validity window starts after the iteration's start",
     "(bt_n[bit_] >= base_n)", "(bt_n[bit_] > base_n)"),
    ("no overrun comparator (late block end flagged only when taken)",
     "end else if (k_r < cd_r.n && D <= t && !ov_r) begin", "end else if (1'b0) begin"),
    ("no queued comparator (late command flagged only when it starts)",
     "if (i < nv && (vT[i] == t || (vnew[i] && vT[i] < t))) begin", "if (1'b0) begin"),
    ("slot snapshot misses this cycle's slot writes",
     "snap_n[i] = sbase_n[i];\n            for (int j = 0; j < NL; j++) snap_n[i] = snap_n[i] + acc_n[i][j];\n         end\n      end\n   end",
     "snap_n[i] = sbase_r[i];\n            for (int j = 0; j < NL; j++) snap_n[i] = snap_n[i] + acc_n[i][j];\n         end\n      end\n   end"),
    ("ramp end uses n^2/2 instead of n(n-1)/2",
     "((EPW+1)'(r3.dur) - 1'b1)", "((EPW+1)'(r3.dur))"),
    ("frame write applied after the cycle's pulse",
     "f0 = fw[r5.fi];", "f0 = frm_r[r5.fi];"),
    ("late compare on 8 bits of time",
     "cr.c_late = (S != t);", "cr.c_late = (S[7:0] != t[7:0]);"),
    ("loop counter test off by one",
     "lcond = {1'b0, cnt_n[li]} + 1'b1 < {1'b0, cd_r.l_count};",
     "lcond = {1'b0, cnt_n[li]} < {1'b0, cd_r.l_count};"),
    ("lookup decided one cycle late",
     "base_n + TW'(cd_n.len) <= t + TW'(D_LEAD)) begin", "base_n + TW'(cd_n.len) < t + TW'(D_LEAD)) begin"),
    ("boundary does not wait for the target word",
     "(dec_r && dlc_r == 0);", "dec_r;"),
    ("schedule port: entry k+1 not taken after an advance",
     "else                    e = adv_r ? sy : sx;", "else                    e = sx;"),
    ("time-offset copy in the entry ignored",
     "toffv = e.toff_en ? snap_n[e.toff % NS] : '0;", "toffv = '0;"),
    ("loop test read ahead without the block's own level clear",
     "condC_n = ((cd_n.lvl_en && (cd_n.lvl % NL) == li) ? (CNTW+1)'(1)",
     "condC_n = ((1'b0) ? (CNTW+1)'(1)"),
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
