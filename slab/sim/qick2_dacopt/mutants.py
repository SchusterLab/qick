#!/usr/bin/env python3
"""Mutants of q2_dacopt.sv / q2_sum.sv: each must fail check.py. Usage: mutants.py WORK_DIR."""
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
HDL = os.path.abspath(os.path.join(HERE, "..", "..", "..", "firmware", "qick2", "hdl"))
PY = sys.executable

MUTANTS = [
    ("hp_next_lane", "q2_dacopt.sv", "(j == 0) ? r[L-1] : rn[j - 1]", "(j == L - 1) ? rn[0] : rn[j + 1]"),
    ("no_first_reset", "q2_dacopt.sv", "(j == 0) ? 11'd0 : rn[j - 1]", "(j == 0) ? r[L-1] : rn[j - 1]"),
    ("white_bias", "q2_dacopt.sv", ": 18'($signed({1'b0, An})));", ": 18'($signed({1'b0, An})) - 18'sd1);"),
    ("od_16bit", "q2_sum.sv", "SW'($signed(od[18*j +: 18]))", "SW'($signed(od[18*j +: 16]))"),
    ("ramp_overshoot", "q2_dacopt.sv", "nb_r <= (vx < eb) ? ((vx > bm) ? eb : up)", "nb_r <= (vx < eb) ? up"),
    ("square_period", "q2_dacopt.sv", ": 24'(a_half[23:4]) - 24'd1;", ": 24'(a_half[23:4]);"),
    ("ramp_down_clamp", "q2_dacopt.sv", "ap <= ea_n + st_n;", "ap <= ea_n;"),
    ("ramp_period", "q2_dacopt.sv", ": a_half - 24'd1)", ": a_half)"),
    ("seed_zero", "q2_dacopt.sv", "s0 = (s0 == 32'd0) ? 32'h9E3779B9 * 32'(j + 1) : s0;", "s0 = s0;"),
    ("raw_clip", "q2_sum.sv", "         c_r[j] <= 1'b0;", "         c_r[j] <= (s_r[j] > 32767) || (s_r[j] < -32768);"),
    ("lowpass_sign", "q2_dacopt.sv", "(shn == 2'd2) ? 18'($signed({1'b0, Mn}))", "(shn == 2'd2) ? 18'($signed({1'b0, An}))"),
    ("next_r_mask", "q2_dacopt.sv", "rn[j] = 11'(xn[11:0] & M);", "rn[j] = 11'(xn[11:0] & Mn);"),
    ("r_lag", "q2_dacopt.sv", "dterm(rn[j], (j == 0) ? r[L-1]", "dterm(r[j], (j == 0) ? r[L-1]"),
    ("ramp_min_period", "q2_dacopt.sv", "((a_half < 24'd2) ? 24'd1 : a_half - 24'd1)", "((a_half < 24'd2) ? 24'd0 : a_half - 24'd1)"),
    ("r14_tie", "q2_sum.sv", "s_r[j][2] & |s_r[j][1:0], 2'b00}", "s_r[j][2], 2'b00}"),
    ("r14_sat", "q2_sum.sv", "lo = (s_r[j] <= -32764);", "lo = (s_r[j] < -32764);"),
    ("r14_no_two", "q2_dacopt.sv", "(a_ctrl[6] ? 18'sd2 : 18'sd0)\n             - (", "18'sd0\n             - ("),
    ("r14_no_two_nodither", "q2_dacopt.sv", "cst0 <= 18'($signed(a_off)) + (a_ctrl[6] ? 18'sd2 : 18'sd0);", "cst0 <= 18'($signed(a_off));"),
    ("bounce_ignored", "q2_dacopt.sv", "flip = (tgb ? eqb_r : eqa_r) && bounce;", "flip = 1'b0;"),
]


def main():
    work = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "work_mut")
    only = os.environ.get("MUTANTS")
    res = []
    for name, fn, a, b in MUTANTS:
        if only and name not in only.split(","):
            continue
        d = os.path.join(work, name)
        os.makedirs(d, exist_ok=True)
        for f in ("q2_dacopt.sv", "q2_sum.sv"):
            shutil.copy(os.path.join(HDL, f), d)
        s = open(os.path.join(d, fn)).read()
        assert s.count(a) == 1, (name, a)
        open(os.path.join(d, fn), "w").write(s.replace(a, b))
        r = subprocess.run([PY, os.path.join(HERE, "check.py"), os.path.join(d, "run")],
                           env=dict(os.environ, DACOPT_RTL=d), capture_output=True, text=True)
        last = (r.stdout.strip().splitlines() or ["(no output)"])[-1]
        killed = r.returncode != 0
        res.append((name, killed))
        print(f"{name}: {'killed' if killed else 'SURVIVED'}: {last[:160]}", flush=True)
        shutil.rmtree(os.path.join(d, "run"), ignore_errors=True)
    print("MUTANTS", "all killed" if all(k for _, k in res) else "some survived")
    return 0 if all(k for _, k in res) else 1


if __name__ == "__main__":
    sys.exit(main())
