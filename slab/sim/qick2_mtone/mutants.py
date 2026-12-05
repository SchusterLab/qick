"""Mutant runs of q2_mtone_top: each mutant is one edit of the RTL; check_mtone.py must fail on it.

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
RTL = os.path.join(FW, "qick2", "hdl", "q2_mtone_top.sv")

# (name, old, new, config, expected to survive: reason or None)
MUTANTS = [
    ("phase offset not added", "fk_s[1][k] <= tf_m[k][set_a] + phase_a;", "fk_s[1][k] <= tf_m[k][set_a];", "t3s4", None),
    ("gain product not rounded", "pr_d[k] <= pm_c[k] + 32'sd16384;", "pr_d[k] <= pm_c[k];", "t3s4", None),
    ("gain product wraps", "sat_g = (r > 32767) ? 16'h7FFF : (r < -32768) ? 16'h8000 : r[15:0];", "sat_g = r[15:0];", "t3s4", None),
    ("gain product shift 16", "r = p >>> 15;", "r = p >>> 16;", "t3s4", None),
    ("word gain ignored", "pm_c[k] <= gk_b[k] * gw_b;", "pm_c[k] <= gk_b[k] <<< 15;", "t3s4", None),
    ("gain one stage early", "gk_e[k] <= sat_g(pr_d[k]);", "gk_e[k] <= sat_g(pm_c[k] + 32'sd16384);", "t3s4", None),
    ("set from pinc bits 2:1", "wire [SW-1:0] set_a = (NS > 1) ? pinc_a[SW-1:0] : '0;", "wire [SW-1:0] set_a = (NS > 1) ? pinc_a[SW:1] : '0;", "t3s4", None),
    ("time base one clock early", ".clk(aclk), .t(t_s[D_MT]),", ".clk(aclk), .t(t_s[D_MT-1]),", "t3s4", None),
    ("event one clock early", ".ev_valid(ev_s[D_MT]),", ".ev_valid(ev_s[D_MT-1]),", "t3s4", None),
    ("pinc one stage early", ".ev_pinc(pk_s[D_MT][k]),", ".ev_pinc(pk_s[D_MT-1][k]),", "t3s4", None),
    ("outsel one stage early", ".ev_outsel(os_s[D_MT]),", ".ev_outsel(os_s[D_MT-1]),", "t3s4", None),
    ("hold inverted", "hold_s[1] <= ~stdy_a;", "hold_s[1] <= stdy_a;", "t3s4", None),
    ("table field 1 never written", "if (tw_f == 2'd1) tf_m[k][tw_s] <= tw_data;", "if (tw_f == 2'd3) tf_m[k][tw_s] <= tw_data;", "t3s4", None),
    ("tone decode on bit 0 only", "if (tw_en && tw_k == k) begin", "if (tw_en && tw_k[0] == k[0]) begin", "t6s16", None),
    ("table pinc set ignored", "if (tw_f == 2'd0) tp_m[k][tw_s] <= tw_data;", "if (tw_f == 2'd0) tp_m[k][0] <= tw_data;", "t3s4", None),
    ("table index lane bits shifted", "wire [TW-1:0] wf_tidx = {wf_dout[32 +: N], wf_dout[N+33 +: LW]} ;",
     "wire [TW-1:0] wf_tidx = {wf_dout[32 +: N], wf_dout[N+32 +: LW]} ;", "t3s4", None),
    ("table write goes to the envelope too", "uw_en   <= !wf_empty && !wf_tab;", "uw_en   <= !wf_empty;", "t3s4", None),
    ("envelope byte lane from the address bit", "uw_be   <= {{(L*4-4){1'b0}}, 4'hf} << (4 * wf_dout[N+33 +: LW]);",
     "uw_be   <= {{(L*4-4){1'b0}}, 4'hf} << (4 * wf_dout[N+32 +: LW]);", "t3s4", None),
    ("address one stage early", ".ev_addr(addr_s[D_MT]),", ".ev_addr(addr_s[D_MT-1]),", "t3s4", None),
    ("nsamp 0 not 65536", "dur_s[1] <= {(nsamp0 == 16'd0), nsamp0};", "dur_s[1] <= {1'b0, nsamp0};", "t3s4",
     "nsamp 0 (65536 clocks) is not in the schedule (a 122 us word)"),
    ("envelope address from the last core", "assign env_raddr = env_raddr_c[0][N-1:0];", "assign env_raddr = env_raddr_c[NT-1][N-1:0];", "t3s4",
     "equivalent: every core computes the same address"),
]


def run_one(work, i, m):
    name, old, new, cfg, why = m
    src = open(RTL).read()
    assert src.count(old) == 1, (name, src.count(old))
    root = os.path.join(work, f"m{i:02d}")
    os.makedirs(os.path.join(root, "qick2", "hdl"), exist_ok=True)
    open(os.path.join(root, "qick2", "hdl", "q2_mtone_top.sv"), "w").write(src.replace(old, new))
    env = dict(os.environ, MTONE_SRC_ROOT=root)
    r = subprocess.run([sys.executable, os.path.join(HERE, "check_mtone.py"), os.path.join(root, "w"), cfg],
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
