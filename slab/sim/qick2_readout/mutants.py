"""Does the bench catch bugs? Each mutant is one small edit of qick2_ro_tone.sv; check_rtl.py
must report a mismatch for every one.

    python mutants.py WORKDIR [CONFIG]      # default config A
"""
import os
import shutil
import subprocess
import sys

here = os.path.dirname(os.path.abspath(__file__))
src = os.path.normpath(os.path.join(here, "../../../firmware/ip/qick2_readout_v1/src/qick2_ro_tone.sv"))

MUTANTS = [   # (name, old, new)
    ("rounding constant of the lane sum off", "40'sd1024 : 40'sd0", "40'sd1023 : 40'sd0"),
    ("first-lane mask uses > instead of >=", "jm >= c_sub", "jm > c_sub"),
    ("last-lane mask uses < instead of <=", "jm <= c_ll", "jm < c_ll"),
    ("weight address one clock late", "localparam DWA = DLO + LY - 3;", "localparam DWA = DLO + LY - 2;"),
    ("weight rounding constant dropped on Q", "p3 <= m3 + 46'sd16384;", "p3 <= m3;"),
    ("lane phase offset uses k+1", "pk2[kk] <= c_pinc * kk;", "pk2[kk] <= c_pinc * (kk + 1);"),
    ("sin sign in the complex I product", "b_qs <= sinv;", "b_qs <= nsinv;"),
    ("late counted as on time", "wire        h_past  = (h_s != tdec);", "wire        h_past  = 1'b0;"),
    ("overlap compare strict", "(h_s <= e_prev)", "(h_s < e_prev)"),
    ("queue one deeper than built", "wire        drop    = rec_valid && (cnt_after >= QD);",
     "wire        drop    = rec_valid && (cnt_after >= QD + 1);"),
    ("threshold compare strict", "assign res_bit = !accD[48];", "assign res_bit = !accD[48] && (accD != 0);"),
    ("last flag one clock early", "c_last  <= start ? (h_q == 0) : (rem == 1);", "c_last  <= start ? (h_q == 0) : (rem == 2);"),
    ("absolute time not multiplied by L", "c_nt    <= tdec[31:0] << LG;", "c_nt    <= tdec[31:0];"),
]

if __name__ == "__main__":
    work = os.path.abspath(sys.argv[1])
    cfgs = sys.argv[2:] or ["A"]
    os.makedirs(work, exist_ok=True)
    orig = open(src).read()
    caught = 0
    try:
        for i, (name, old, new) in enumerate(MUTANTS):
            assert orig.count(old) == 1, name
            open(src, "w").write(orig.replace(old, new))
            out = ""
            for c in cfgs:
                r = subprocess.run([sys.executable, os.path.join(here, "check_rtl.py"),
                                    os.path.join(work, f"m{i}"), c], capture_output=True, text=True)
                out += r.stdout
            hit = "MISMATCH" in out
            caught += hit
            print(f"{'caught' if hit else 'NOT CAUGHT'}: {name}")
    finally:
        open(src, "w").write(orig)
    print(f"{caught} of {len(MUTANTS)} mutants caught")
