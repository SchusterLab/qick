"""Mutants of the generator's carrier fold in the DSPs, the lane phase in a DSP and the saturation
(cand_gen_core.sv FOLD_DSP, TH_DSP; slab/notes/qick2-lean.md): check_rtl.py must report a mismatch for every one.

    python mut_lean.py WORKDIR      # JOBS=4 at once; WORKDIR visible inside the Vivado container
"""
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

here = os.path.dirname(os.path.abspath(__file__))
src = os.path.normpath(f"{here}/../../../firmware/ip/axis_sg_b_v1/src/cand_gen_core.sv")
FOLD, SLIM = "TAY_DSP=1 FOLD_DSP=1", "TAY_DSP=1 FOLD_DSP=1 TH_DSP=1 OS_ENV=0 OS_DDS=0 HOLD=0 PIPE_OUT=1"
MUTANTS = [   # (name, build, configuration, old, new)
    ("table addresses not swapped in odd quadrants", SLIM, "base", "iu <= th[29:20] ^ {10{~th[30]}};", "iu <= ~th[29:20];"),
    ("dk without the quadrant's sign", SLIM, "base", "kad <= {qd[TH+1][0],", "kad <= {1'b1,"),
    ("dk negated in the wrong half of the ROM", SLIM, "base", "(ik >= 256) ? dkrom", "(ik < 256) ? dkrom"),
    ("dk ROM ports exchanged", SLIM, "base", "= {b4, a4};", "= {a4, b4};"),
    ("rounding 511 + q[0]: always 512", SLIM, "base", "qd[TH+7][0], {9{~qd[TH+7][0]}}", "1'b1, 9'd0"),
    ("rounding 511 + q[0]: always 511", SLIM, "base", "qd[TH+7][0], {9{~qd[TH+7][0]}}", "1'b0, 9'h1ff"),
    ("no bias on the correction's low field", SLIM, "base", "{2{1'b1, 7'd0,", "{2{1'b0, 7'd0,"),
    ("correction's top bit not inverted", SLIM, "base", "fv9 <= $signed({~tp[17],", "fv9 <= $signed({tp[17],"),
    ("cos sign from q[1] alone", SLIM, "base", "cn <= qd[CA-1][1] ^ qd[CA-1][0];", "cn <= qd[CA-1][1];"),
    ("sin sign a clock early", SLIM, "base", "snn <= ~qd[CA][1];", "snn <= ~qd[CA-1][1];"),
    ("sin side adds its correction", SLIM, "base", "PRE == 2 ? 5'b01100", "PRE == 2 ? 5'b00100"),
    ("cos side table value a clock early", SLIM, "base", ".a({10'd0, ud[TH+9]})", ".a({10'd0, ud[TH+8]})"),
    ("half-scale rounding constant", FOLD, "half", "half1 ? 48'd131072", "half1 ? 48'd65536"),
    ("half-scale shift", FOLD, "half", "half19 ? pp2[35:18]", "half19 ? pp2[34:17]"),
    ("carrier-only output takes I", FOLD, "base", "iw = (osd[CA-1] == 2'd1) ? 16'sd32767 : ei", "iw = ei"),
    ("carrier-only output keeps Q", FOLD, "base", "qw = (osd[CA-1] == 2'd1) ? 16'sd0 : eq", "qw = eq"),
    ("lane phase: high six bits of j f dropped", SLIM, "base", "phx[31:26] + jhi(fx[31:26])", "phx[31:26]"),
    ("lane phase: j f[31:26] not times j", SLIM, "base", "jhi = h * j;", "jhi = h;"),
    ("lane phase: product with j + 1", SLIM, "base", ".b(18'(j)), .c({16'd0, pc1})", ".b(18'(j + 1)), .c({16'd0, pc1})"),
    ("saturation to the wrong side", SLIM, "base", "{y[19], {15{~y[19]}}}", "{~y[19], {15{y[19]}}}"),
    ("no saturation", SLIM, "base", "wire yov = (y[19:15] != {5{y[19]}});", "wire yov = 1'b0;"),
    ("saturation misses the lowest overflow bit", SLIM, "base", "(y[19:15] != {5{y[19]}})", "(y[19:16] != {4{y[19]}})"),
]


def one(a):
    i, (name, build, cfg, old, new), work, orig = a
    assert orig.count(old) == 1, (name, orig.count(old))
    d = f"{work}/m{i}"
    os.makedirs(f"{d}/src", exist_ok=True)
    open(f"{d}/src/cand_gen_core.sv", "w").write(orig.replace(old, new))
    r = subprocess.run([sys.executable, os.environ.get("CHECK", f"{here}/check_rtl.py"), d, cfg], capture_output=True, text=True,
                       env=dict(os.environ, GEN_PIPE=build, GEN_CORE=f"{d}/src/cand_gen_core.sv"))
    hit = "MISMATCH" in r.stdout
    print(f"{'caught' if hit else 'NOT CAUGHT' if 'BIT-EXACT' in r.stdout else 'BROKEN'}: {name}", flush=True)
    shutil.rmtree(d)
    return hit


if __name__ == "__main__":
    work, orig = os.path.abspath(sys.argv[1]), open(src).read()
    with ThreadPoolExecutor(int(os.environ.get("JOBS", 4))) as ex:
        res = list(ex.map(one, [(i, m, work, orig) for i, m in enumerate(MUTANTS)]))
    print(f"{sum(res)} of {len(MUTANTS)} mutants caught")
