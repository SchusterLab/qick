"""q2_clktree ([clocks] tile_sync): the same phase of every clock against SYSREF after every reset, and
wrong versions that the bench must catch.

    python sync_bench.py WORKDIR [case ...]

Vivado's simulator with the primitive models (BUFGCE_DIV, MMCM), so WORKDIR has to be a folder the tool's
shell sees (/scratch/...). The cases n35 and n38 are the design with a multiplier that is not a multiple of 4: the MMCM
then locks in one of 4 or 2 phases, which is why the configuration refuses them.
"""
import os
import subprocess
import sys
from multiprocessing.pool import ThreadPool

HERE = os.path.dirname(os.path.abspath(__file__))
HDL = os.path.normpath(os.path.join(HERE, "..", "..", "..", "firmware", "qick2", "hdl"))
VSH = os.environ.get("VIVADO_SHELL", "/opt/xilinx/vivado-shell")
FILES = ("q2_sysref_div.sv", "q2_clktree.sv", "q2_clkregs.sv")
GUARD = ("q2_clktree.sv", "if (N % 4 != 0)", "if (0)")
# the MMCM takes a different number of input cycles to lock each time (a real one does; the model does not)
LOCKTIME = ("q2_sysref_div.sv", "if (n == '1) mmcm_rst", "if (n == '1 && $urandom % 37 == 0) mmcm_rst")
# name: (N, edits, text a BAD line must contain; None: has to pass)
CASES = {
    "good36": (36, [], None),
    "good40": (40, [], None),
    "lock36": (36, [LOCKTIME], None),
    "lock40": (40, [LOCKTIME], None),
    "unaligned": (36, [("q2_sysref_div.sv", "else if (rise) run", "else run")], "phase of clk_div"),
    "no_arming": (36, [("q2_sysref_div.sv", "if (arm != ARM) arm <= arm + 1'b1;\n      else if (rise)",
                        "if (rise || s[0])")], "phase of clk_div"),
    "follows": (36, [("q2_sysref_div.sv", "if (rise && ph != 2'd3) slip <= 1'b1;",
                      "if (rise && ph != 2'd3) begin slip <= 1'b1; run <= 1'b0; n <= '0; ph <= '0; clr <= 1'b1; ce <= 1'b0; end")], "clk_div"),
    "no_slip": (36, [("q2_sysref_div.sv", "slip <= 1'b1", "slip <= 1'b0")], "slip not seen"),
    "ce_place": (36, [("q2_sysref_div.sv", "CE_AT = 10", "CE_AT = 8")], "too near an edge of C"),
    "axi_side": (36, [("q2_clktree.sv", "&& !(lk && !full)", "")], "AXI side not in reset"),
    "early_ok": (36, [("q2_clktree.sv", "wire      full = okc == '1;", "wire      full = okc == 7'd1;")], "in reset before clk_ok"),
    "n35": (35, [GUARD, LOCKTIME], "phase of"),
    "n38": (38, [GUARD, LOCKTIME], "phase of"),
}


def run(work, case):
    n, edits, want = CASES[case]
    d = os.path.join(work, case)
    os.makedirs(d, exist_ok=True)
    src = {f: open(os.path.join(HDL, f)).read() for f in FILES}
    for f, a, b in edits:
        assert src[f].count(a) == 1, (case, a)
        src[f] = src[f].replace(a, b)
    src["tb_sync.sv"] = open(os.path.join(HERE, "tb_sync.sv")).read()
    for f, t in src.items():
        with open(os.path.join(d, f), "w") as h:
            h.write(t)
    cmd = (f"cd {d} && xvlog -sv -d TB_N={n} {' '.join(src)} > xvlog.log && xvlog $XILINX_VIVADO/data/verilog/src/glbl.v >> xvlog.log && "
           "xelab -debug off -L unisims_ver tb_sync glbl -s tb > xelab.log && xsim tb -R > xsim.log")
    r = subprocess.run([VSH, "bash", "-c", cmd], capture_output=True, text=True)
    log = os.path.join(d, "xsim.log")
    out = open(log).read() if os.path.exists(log) else ""
    bads = [x for x in out.splitlines() if x.startswith("BAD")]
    if r.returncode or "RESULT" not in out:
        return case, False, "did not run (see %s): %s" % (d, (r.stdout + r.stderr)[-300:])
    if want is None:
        return case, "RESULT ok N=%d bad=0" % n in out, "; ".join(bads[:3]) or "no BAD line"
    return case, any(want in b for b in bads), "caught: " + next((b for b in bads if want in b), "NOT, only " + "; ".join(bads[:3]))


def main(work, cases):
    with ThreadPool(4) as p:
        res = p.map(lambda c: run(work, c), cases or list(CASES))
    for case, ok, why in res:
        print("%-10s %s  %s" % (case, "ok    " if ok else "FAILED", why))
    return 0 if all(r[1] for r in res) else 1


if __name__ == "__main__":
    sys.exit(main(os.path.abspath(sys.argv[1]), sys.argv[2:]))
