"""Does the bench catch bugs? Each mutant is one small edit of qick2_ro_tone.sv; check_rtl.py
must report a mismatch for every one.

    python mutants.py WORKDIR [CONFIG]      # default configs A and B2; JOBS at once (default 4)
"""
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

here = os.path.dirname(os.path.abspath(__file__))
src = os.path.normpath(os.path.join(here, "../../../firmware/ip/qick2_readout_v1/src/qick2_ro_tone.sv"))

MUTANTS = [   # (name, old, new)
    ("rounding constant of the lane sum off", "48'd1024 : 48'd0", "48'd1023 : 48'd0"),
    ("first-lane mask uses > instead of >=", "jm >= c_sub", "jm > c_sub"),
    ("last-lane mask uses < instead of <=", "jm <= c_ll", "jm < c_ll"),
    ("weight address one clock late", "localparam DWA = DLO + LY - 3;", "localparam DWA = DLO + LY - 2;"),
    ("weight rounding constant dropped on Q", "p3 <= m3 + 46'sd16384;", "p3 <= m3;"),
    ("lane offset 7 is 8", "(c_pinc << 3) - c_pinc", "(c_pinc << 3)"),
    ("lane offset 3 is 2", "(kk == 3) ? c_pinc : 32'd0", "32'd0"),
    ("sin sign in the complex I product", ".c(48'd0), .neg(sn)", ".c(48'd0), .neg(~sn)"),
    ("late counted as on time", "wire        h_past  = (h_s != tdec);", "wire        h_past  = 1'b0;"),
    ("overlap compare strict", "(h_s <= e_prev)", "(h_s < e_prev)"),
    ("queue one deeper than built", "wire        drop    = rec_valid && (cnt_after >= QD);",
     "wire        drop    = rec_valid && (cnt_after >= QD + 1);"),
    ("threshold compare strict", "assign res_bit = !accD[48];", "assign res_bit = !accD[48] && (accD != 0);"),
    ("last flag one clock early", "c_last  <= start ? (h_q == 0) : (rem == 1);", "c_last  <= start ? (h_q == 0) : (rem == 2);"),
    ("absolute time not multiplied by L", "c_nt    <= tdec[31:0] << LG;", "c_nt    <= tdec[31:0];"),
    # the carrier's fold in the DSPs
    ("table addresses not swapped in odd quadrants", "iu <= th[29:20] ^ {10{~th[30]}};", "iu <= ~th[29:20];"),
    ("dk without the quadrant's sign", "kad <= {qd[7][0],", "kad <= {1'b1,"),
    ("rounding 511 + q[0]: always 512", "qd[13][0], {9{~qd[13][0]}}", "1'b1, 9'd0"),
    ("rounding 511 + q[0]: always 511", "qd[13][0], {9{~qd[13][0]}}", "1'b0, 9'h1ff"),
    ("no bias on the correction's low field", "{2{1'b1, 7'd0,", "{2{1'b0, 7'd0,"),
    ("correction's top bit not inverted", "fu9 <= $signed({~tp[35],", "fu9 <= $signed({tp[35],"),
    ("cos sign from q[1] alone", "cn <= qd[17][1] ^ qd[17][0];", "cn <= qd[17][1];"),
    ("sin sign a clock early", "sn <= qd[17][1];", "sn <= qd[16][1];"),
    ("sin side adds its correction", "SUB ? 5'b01100 : 5'b00100", "5'b00100"),
    ("cos side table value a clock early", ".a({10'd0, ud[15]}), .d(27'(fv10)), .b(xi)", ".a({10'd0, ud[14]}), .d(27'(fv10)), .b(xi)"),
    ("mask ignored", ".RSTB(bz)", ".RSTB(1'b0)"),
]


def one(a):
    i, name, old, new, cfgs, work, orig = a
    assert orig.count(old) >= 1, name
    d = os.path.join(work, f"m{i}")
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "qick2_ro_tone.sv"), "w").write(orig.replace(old, new))
    r = subprocess.run([sys.executable, os.path.join(here, "check_rtl.py"), d, *cfgs], capture_output=True, text=True,
                       env=dict(os.environ, RO_TONE=os.path.join(d, "qick2_ro_tone.sv")))
    hit = "MISMATCH" in r.stdout
    print(f"{'caught' if hit else 'NOT CAUGHT' if 'BIT-EXACT' in r.stdout else 'BROKEN'}: {name}", flush=True)
    shutil.rmtree(d)
    return hit


if __name__ == "__main__":
    work = os.path.abspath(sys.argv[1])
    cfgs = sys.argv[2:] or ["A", "B2"]
    orig = open(src).read()
    with ThreadPoolExecutor(int(os.environ.get("JOBS", 4))) as ex:
        res = list(ex.map(one, [(i, *m, cfgs, work, orig) for i, m in enumerate(MUTANTS)]))
    print(f"{sum(res)} of {len(MUTANTS)} mutants caught")
