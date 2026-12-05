"""Mutant runs of q2_mtbl_top and q2_hb2x: each mutant is one edit of the RTL; check_mtbl.py must
fail on it.

    python mutants.py WORKDIR [JOBS]

Prints, per mutant, caught or survived. A survivor is either a gap in the bench or an equivalent
edit; the list says which ones are expected to survive and why.
"""
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
FW = os.path.normpath(os.path.join(HERE, "..", "..", "..", "firmware"))
HDL = os.path.join(FW, "qick2", "hdl")
T, H = "q2_mtbl_top.sv", "q2_hb2x.sv"

# (name, file, old, new, config, expected to survive: reason or None)
MUTANTS = [
    ("carrier = lowest tone", T, "fc <= vl[LK][0] ? 32'(({1'b0, mn[LK][0]} + {1'b0, mx[LK][0]}) >> 1)", "fc <= vl[LK][0] ? mn[LK][0]", "t3s4", None),
    ("carrier counts silent tones", T, "vl[0][k] = (k < NT) && (g1[k] != 0);", "vl[0][k] = (k < NT);", "t3s4", None),
    ("carrier min/max signed", T, ": (mn[lv-1][2*k] < mn[lv-1][2*k+1]) ? mn[lv-1][2*k] : mn[lv-1][2*k+1];",
     ": ($signed(mn[lv-1][2*k]) < $signed(mn[lv-1][2*k+1])) ? mn[lv-1][2*k] : mn[lv-1][2*k+1];", "t3s4", None),
    ("carrier of an all-silent set 0", T, ": fd[S_FC-1][0];", ": 32'd0;", "t3s4",
     "equivalent: a set with every gain 0 has baseband 0, so the carrier is never seen"),
    ("theta at sample 4", T, "n5 <= ev[S_FC].t + 32'd5;", "n5 <= ev[S_FC].t + 32'd4;", "t3s4", None),
    ("theta cross term dropped", T, "q_m[k]  <= p_hl[k][15:0] + p_lh[k][15:0];", "q_m[k]  <= p_hl[k][15:0];", "t3s4", None),
    ("table phase not added", T, "th_i[k] <= q_ll[k] + {q_m[k], 16'd0} + phd[S_FC+3][k];", "th_i[k] <= q_ll[k] + {q_m[k], 16'd0};", "t3s4", None),
    ("table phase one stage late", T, "th_i[k] <= q_ll[k] + {q_m[k], 16'd0} + phd[S_FC+3][k];", "th_i[k] <= q_ll[k] + {q_m[k], 16'd0} + phd[S_FC+2][k];", "t3s4", None),
    ("lane 1 at 16 d", T, "tl1[k] <= th0[k] + d8[k];", "tl1[k] <= th0[k] + d16[k];", "t3s4", None),
    ("NCO step 8 d", T, "else th0[k] <= th0[k] + d16[k];", "else th0[k] <= th0[k] + d8[k];", "t3s4", None),
    ("cosine offset 4095", T, "automatic logic [13:0] ic = ix + 14'd4096;", "automatic logic [13:0] ic = ix + 14'd4095;", "t3s4", None),
    ("no quarter-wave mirror", T, "ra[k][l][0] <= ix[12] ? ~ix[11:0] : ix[11:0];", "ra[k][l][0] <= ix[11:0];", "t3s4", None),
    ("no sine sign", T, "rn[k][l][0][0] <= ix[13];", "rn[k][l][0][0] <= 1'b0;", "t3s4", None),
    ("tone gain one stage early", T, "pg[k][l][u] <= gl[5][k] * cs[k][l][u];", "pg[k][l][u] <= gl[4][k] * cs[k][l][u];", "t3s4", None),
    ("sum not rounded", T, "sr[l] <= 21'((sm[LK][0][l][1] + 36'sd16384) >>> 15);", "sr[l] <= 21'(sm[LK][0][l][1] >>> 15);", "t3s4", None),
    ("envelope lane 5 for both", T, "automatic logic [31:0] e = l ? ev13[SE] : ev5[SE];", "automatic logic [31:0] e = ev5[SE];", "t3s4", None),
    ("envelope lane 13 written from lane 12", T, "if (uw_en && uw_be[4*13]) em13[uw_addr] <= uw_data[31:0];", "if (uw_en && uw_be[4*12]) em13[uw_addr] <= uw_data[31:0];", "t3s4", None),
    ("complex product sign", T, "xs[l][0] <= 38'(xm[l][0]) - 38'(xm[l][1]) + 38'sd16384;", "xs[l][0] <= 38'(xm[l][0]) + 38'(xm[l][1]) + 38'sd16384;", "t3s4", None),
    ("baseband wraps", T, "r15s = (r > 32767) ? 16'h7FFF : (r < -32768) ? 16'h8000 : r[15:0];", "r15s = r[15:0];", "t3s4", None),
    ("outsel 1 keeps the envelope", T, "ein[l] <= (oe[SE] == 2'd1) ? 16'sd32767 : $signed(e[15:0]);",
     "ein[l] <= $signed(e[15:0]);", "t3s4", None),
    ("envelope product not rounded", T, "xs[l][1] <= 38'(xm[l][2]) + 38'(xm[l][3]) + 38'sd16384;", "xs[l][1] <= 38'(xm[l][2]) + 38'(xm[l][3]);", "t3s4", None),
    ("window one stage early", T, "always @(posedge aclk) begin ac1 <= ac[SE]; ac2 <= ac1; ac3 <= ac2; ac4 <= ac3; end",
     "always @(posedge aclk) begin ac1 <= ac[SE]; ac2 <= ac1; ac3 <= ac2; ac4 <= ac2; end", "t3s4", None),
    ("window one clock long", T, "rem <= ev[S_TH].dur - 17'd1;", "rem <= ev[S_TH].dur;", "t3s4", None),
    ("half-band rounding at 2^15", H, "ri <= ti[LV][0] + (SWD'(1) <<< (CW - 2));", "ri <= ti[LV][0] + (SWD'(1) <<< (CW - 3));", "t3s4", None),
    ("half-band wraps", H, "rs = (r > 32767) ? 16'sh7FFF : (r < -32768) ? 16'sh8000 : r[15:0];", "rs = r[15:0];", "t3s4", None),
    ("half-band one tap short", H, "ai[jj] <= xi[B - jj] + xi[B + 1 + jj];", "ai[jj] <= (jj == NP - 1) ? 17'sd0 : xi[B - jj] + xi[B + 1 + jj];", "t3s4", None),
    ("re-lane from one word", T, "xal <= {x16[0 +: 11*32], x16_d[11*32 +: 5*32]};", "xal <= {x16[0 +: 11*32], x16[11*32 +: 5*32]};", "t3s4", None),
    ("ring write one word late", T, "localparam int A_OFF = LX + D1 + D2 + D3 + 2;", "localparam int A_OFF = LX + D1 + D2 + D3 + 3;", "t3s4", None),
    ("core event one clock early", T, "localparam int DC   = A_OFF + 1 - EC;", "localparam int DC   = A_OFF - EC;", "t6s16", None),
    ("core event one clock late", T, "localparam int DC   = A_OFF + 1 - EC;", "localparam int DC   = A_OFF + 2 - EC;", "t3s4",
     "equivalent here: the block is one clock later (the check fits the latency); the configurator's "
     "equalisation takes D_BL from the same formula, and run_core's system bench checks the absolute time"),
    ("set from pinc bits 2:1", T, "wire [SW-1:0] set_a = (NS > 1) ? pinc_a[SW-1:0] : '0;", "wire [SW-1:0] set_a = (NS > 1) ? pinc_a[SW:1] : '0;", "t3s4", None),
    ("word gain ignored", T, ".ev_gain(ev[DMAX].gw),", ".ev_gain(16'sd32767),", "t3s4", None),
    ("carrier one stage stale", T, ".ev_pinc(fc_d[DMAX]),", ".ev_pinc(fc_d[DMAX-1]),", "t3s4", None),
    ("outsel 1 not mapped to 0", T, ".ev_outsel(ev[DMAX].os == 2'd1 ? 2'd0 : ev[DMAX].os),", ".ev_outsel(ev[DMAX].os),", "t3s4", None),
    ("hold inverted", T, "ev[0].hold = ~stdy_a;", "ev[0].hold = stdy_a;", "t3s4", None),
    ("table field 1 never written", T, "if (tw_f == 2'd1) tf_m[k][tw_s] <= tw_data;", "if (tw_f == 2'd3) tf_m[k][tw_s] <= tw_data;", "t3s4", None),
]


def run_one(work, i, m):
    name, fn, old, new, cfg, why = m
    src = open(os.path.join(HDL, fn)).read()
    assert src.count(old) == 1, (name, src.count(old))
    root = os.path.join(work, f"m{i:02d}")
    os.makedirs(os.path.join(root, "qick2", "hdl"), exist_ok=True)
    for f in (T, H, "q2_mtbl_coef.svh"):
        shutil.copy(os.path.join(HDL, f), os.path.join(root, "qick2", "hdl", f))
    open(os.path.join(root, "qick2", "hdl", fn), "w").write(src.replace(old, new))
    env = dict(os.environ, MTBL_SRC_ROOT=root)
    r = subprocess.run([sys.executable, os.path.join(HERE, "check_mtbl.py"), os.path.join(root, "w"), cfg],
                       env=env, capture_output=True, text=True)
    caught = r.returncode != 0
    shutil.rmtree(os.path.join(root, "w"), ignore_errors=True)
    tail = [l for l in r.stdout.splitlines() if l.startswith(cfg + ":") or "failed" in l]
    return i, name, caught, why, tail[-1] if tail else r.stdout[-200:]


def main():
    work = os.path.abspath(sys.argv[1])
    jobs = int(sys.argv[2]) if len(sys.argv) > 2 else 4
    os.makedirs(work, exist_ok=True)
    with ThreadPoolExecutor(jobs) as ex:
        res = sorted(ex.map(lambda a: run_one(work, *a), enumerate(MUTANTS)))
    ncaught = 0
    for i, name, caught, why, tail in res:
        ncaught += caught
        note = "" if caught else (f" (expected: {why})" if why else " (UNEXPECTED)")
        print(f"{i:2d} {'caught  ' if caught else 'survived'} {name}{note}: {tail}")
    unexpected = [n for i, n, c, w, _ in res if not c and not w]
    print(f"mutants {len(res)}: caught {ncaught}; survived {len(res) - ncaught}, unexpected {len(unexpected)}")
    sys.exit(1 if unexpected else 0)


if __name__ == "__main__":
    main()
