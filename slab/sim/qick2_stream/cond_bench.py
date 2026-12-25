"""The conductor's port of q2_stream (tb_cond.sv), and mutants it must catch.

    python cond_bench.py WORKDIR            # both conductor clocks, two seeds; then the mutants
"""
import os
import subprocess
import sys
from multiprocessing.pool import ThreadPool

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
FW = os.path.normpath(os.path.join(HERE, "..", "..", "..", "firmware", "qick2"))
VSH = os.environ.get("VIVADO_SHELL", "/opt/xilinx/vivado-shell")
SRC = ["hdl/q2_stream_ch.sv", "hdl/q2_stream_rd.sv", "hdl/q2_stream.sv", "sim/stream_mem.sv"]
S = "hdl/q2_stream.sv"
M = [
    ("ps_and_cond", S, "if (COND && nt_s[1] != nt_q) begin nt_q", "if (COND && nt_s[1] != nt_q) begin mt_q <= mt_s[1];  nt_q"),
    ("early_answer", S, "if (pa && idle) begin", "if (pa) begin"),
    ("no_idle", S, "if (pw && idle) begin", "if (pw) begin"),
    ("client_range", S, "cs_wdata[11:4] <= 8'(NT)", "1'b1"),
    ("no_answer", S, "pw <= 1'b1;  a_r <= cs_wdata[11:0];  cs_rv <= 1'b0; end", "pw <= 1'b1;  a_r <= cs_wdata[11:0];  cs_rv <= 1'b0; end else cs_rv <= 1'b0;"),
    ("word_twice", S, "pd <= 1'b0;  wr <= 1'b1;", "pd <= 1'b0;  wr <= !wd[0];"),
    ("high_half", S, "3'd5: cs_rdata <= hi;", "3'd5: cs_rdata <= wd[63:32];"),
    ("stop_data", S, "pa <= 1'b0;  pd <= 1'b0;  cs_rv <= 1'b0;  so_v", "pa <= 1'b0;  cs_rv <= 1'b0;  so_v"),
    ("index", S, "so_i <= cs_wdata[3:0];", "so_i <= {1'b0, cs_wdata[2:0]};"),
    ("base_bits", S, "mt_base <= n_base;", "mt_base <= {n_base[21:1], 1'b0};"),
]


def one(a):
    work, (name, f, old, new), args = a
    d = os.path.join(work, name + "".join(args).replace("=", ""))
    os.makedirs(d, exist_ok=True)
    for x in SRC:
        s = open(os.path.join(FW, x)).read()
        if x == f:
            if s.count(old) != 1:
                return name, args, "%d places match" % s.count(old)
            s = s.replace(old, new)
        open(os.path.join(d, os.path.basename(x)), "w").write(s)
    rng = np.random.default_rng(1)
    with open(os.path.join(d, "smem.hex"), "w") as g:
        g.write("\n".join(rng.bytes(32).hex() for _ in range(1 << 14)) + "\n")
    sh = ("set -e; cd %s; cp %s/tb_cond.sv .; xvlog -sv %s tb_cond.sv > v.log 2>&1 || { grep ERROR v.log; exit 1; }; "
          "xvlog $XILINX_VIVADO/data/verilog/src/glbl.v > /dev/null; xelab -debug off -L xpm tb_cond glbl -s snap > e.log 2>&1 || { grep ERROR e.log; exit 1; }; "
          "xsim snap -R %s > x.log 2>&1; grep -E 'BAD|PASS|FAIL|Fatal' x.log" % (d, HERE, " ".join(os.path.basename(x) for x in SRC),
                                                                         " ".join("-testplusarg " + x for x in args)))
    r = subprocess.run(["nice", "-n", "15", VSH, "bash", "-c", sh], capture_output=True, text=True)
    return name, args, (r.stdout + r.stderr[-300:]).strip()


def main():
    work = os.path.abspath(sys.argv[1])
    ref = [(work, ("none", None, None, None), ["CG=%d" % g, "SEED=%d" % s]) for g in (0, 1) for s in (1, 2)]
    jobs = ref + [(work, m, ["CG=1", "SEED=4"] if m[0] == "no_idle" else ["CG=0", "SEED=1"]) for m in M]
    bad = 0
    with ThreadPool(6) as p:
        for name, args, out in p.imap(one, jobs):
            good = "PASS" in out and "BAD" not in out
            ok = good if name == "none" else (not good and "places" not in out and "ERROR" not in out)
            bad += not ok
            print(flush=True, end="\n", *["%-14s %-12s %s  %s" % (name, " ".join(args), "ok " if ok else "WRONG", " | ".join(out.splitlines())[-260:] if name == "none" or not ok else "caught: " + out.splitlines()[0][:150])])
    print("SUMMARY: %d runs, %d problems" % (len(jobs), bad))
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
