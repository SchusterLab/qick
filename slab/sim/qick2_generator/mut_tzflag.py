"""Mutants of the TZ_FLAG option of sg_b_top.sv (note §16.6), on the differential bench
with the new sg_b_top at TZ_FLAG = 1 (TZ_WORK from `TZF=1 run_tzdiff.py TZ_WORK REF`, its
tb_tzdiff.sv set to TZF = 1 by this script), and at TZ_FLAG = 0 (TZ0_WORK).

    python mut_tzflag.py TZ_WORK TZ0_WORK
"""
import re, sys
import mut_step2 as m2
TOP = m2.TOP
M = [
    ("tzf_flag", TOP, "wire t_zero = (TZ_FLAG != 0) ? t_time_zero_i :", "wire t_zero = (TZ_FLAG != 0) ? 1'b0 :"),
    ("tzf_prev", TOP, "   tz_prev <= t_zero;", "   tz_prev <= t_time_zero_i;"),
    ("tzf_edge", TOP, "if (!t_zero && tz_prev) tz_tog <= ~tz_tog;", "if (t_zero && tz_prev) tz_tog <= ~tz_tog;"),
    ("tzf_cmp", TOP, ": (t_time_abs_i == 48'd0);", ": (t_time_abs_i[31:0] == 32'd0);"),
]
if __name__ == "__main__":
    tw, tw0 = sys.argv[1], sys.argv[2]
    p = f"{tw}/tb_tzdiff.sv"; s = open(p).read()
    open(p, "w").write(re.sub(r"parameter int TZF = \d;", "parameter int TZF = 1;", s))
    src = open(f"{m2.ip}/{TOP}").read()
    res = {}
    for name, fn, old, new in M:
        assert src.count(old) == 1, name
        text = src.replace(old, new)
        out = m2.run_tz(tw, name, {fn: text})
        if out == "survived":
            out = m2.run_tz(tw0, name, {fn: text}) + " (TZ_FLAG 0)"
        else:
            out += " (TZ_FLAG 1)"
        res[name] = out; print(f"{name:10s} {out}", flush=True)
    k = sum(v.startswith("killed") for v in res.values())
    print(f"{len(res)} mutants: {k} killed")
