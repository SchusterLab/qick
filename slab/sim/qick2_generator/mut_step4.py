"""Mutants of the zero-latency changes after build G (note §16.3): the pre-added phase
increment for n_phi1 (no ramps) and the select form of the carrier's Taylor products.

Runs with the default build (all PIPE_* = 0) on the schedule that `check_rtl.py WORK` wrote,
compared with that unmutated run, in base, half, ramps, full and basem in turn. Uses the
runner of mut_step3.py.

    python mut_step4.py WORK [NAME ...]
"""
import mut_step3 as m3

m3.PIPE = {}
m3.CFG = {k: v for k, v in m3.CFG.items() if k in ("base", "half", "ramps", "full", "basem")}
m3.ONLY1 = set()
m3.M = [
    # n_phi1 = phi_lo + (phase + 16 pinc), no ramps
    ("ph_shift", "ppd4 <= phd3 + (pinc3 << 4);", "ppd4 <= phd3 + (pinc3 << 3);", 0),
    ("ph_phase_late", "ppd4 <= phd3 + (pinc3 << 4);", "ppd4 <= phd4 + (pinc3 << 4);", 0),
    ("ph_pinc_late", "wire [31:0] pinc3 = pk[3][", "wire [31:0] pinc3 = pk[4][", 2),   # 1: the ramps one
    ("ph_lo_src", "pp5 <= phi_lo + ppd4;", "pp5 <= phi_n5 + ppd4;", 0),
    ("ph_n1_src", "n_phi1 <= pp5;", "n_phi1 <= phi_n5;", 0),
    # dk * digit as a select
    ("ds_0", "2'd0: dsel = 13'sd0;", "2'd0: dsel = dk;", 0),
    ("ds_1", "2'd1: dsel = dk;", "2'd1: dsel = dk3;", 0),
    ("ds_2", "2'd2: dsel = dk <<< 1;", "2'd2: dsel = dk;", 0),
    ("ds_3", "default: dsel = dk3;", "default: dsel = dk <<< 1;", 0),
    ("dk3c_val", "dk3c <= 12'sd3 * dk8b;", "dk3c <= 12'sd2 * dk8b;", 0),
    ("dk3s_late", "dk3s <= 12'sd3 * dk8b;", "dk3s <= 12'sd3 * dk8;", 0),
    ("dk9c_late", "dk9c <= dk8b;", "dk9c <= dk8;", 0),
    ("dk9s_late", "dk9s <= dk8b;", "dk9s <= dk8;", 0),
    ("cp_digit", "cp1 <= dsel(dk9c, dk3c, c0[12:11]);", "cp1 <= dsel(dk9c, dk3c, c0[11:10]);", 0),
    ("sp_digit", "sp3 <= dsel(dk9s, dk3s, s0[16:15]);", "sp3 <= dsel(dk9s, dk3s, s0[15:14]);", 0),
]

if __name__ == "__main__":
    m3.main()
