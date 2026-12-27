"""Mutants of the streaming hardware that the benches must catch.

    python mutants.py WORKDIR [NAME ...]

Each mutant changes one thing in a copy of the sources; bench.py runs the suites named for it (one channel
or three, all stalls as measured) until one fails. Exit status 1 if a mutant is not caught. The unchanged
sources must pass the same suites (run first, as "none").

Left out, because they change nothing: (1) the reader setting a client's visible position to the new start
when a stream is opened: what was visible before is never beyond that start, so the unpacker sees no data
either way; (2) the player ignoring the unpacker for two cycles after an open: the unpacker clears its outputs
in the same cycle, so this only matters with registers between the two.
"""
import os
import subprocess
import sys
from multiprocessing.pool import ThreadPool

HERE = os.path.dirname(os.path.abspath(__file__))
FW = os.path.normpath(os.path.join(HERE, "..", "..", "..", "firmware"))
P, C, R = ("ip/qick2_player_v1/src/qick2_player.sv", "qick2/hdl/q2_stream_ch.sv", "qick2/hdl/q2_stream_rd.sv")
RB, MX, BR, ST, BD, M3, RO = (["rb", "--gates=5000"], ["mixed", "--cases=20", "--seed=5"], ["branch", "--cases=8", "--seed=5"],
                          ["starve", "--cases=8", "--seed=5"], ["bad", "--cases=20", "--seed=5"], ["mixed", "--n=3", "--cases=3", "--seed=5"],
                              ["reopen", "--cases=8", "--seed=5"])
SP = ["stop", "--cases=4", "--seed=5"]
M = [
    # the horizon compare in two halves (item: one register)
    ("hz_low", P, "(hzg_r || (hze_r && hzl_r))", "(hzg_r || hze_r)", [MX, ST]),
    ("hz_strict", P, "hzl_r <= hz[0].H[HZL-1:0] <= tHz_r[HZL-1:0];", "hzl_r <= hz[0].H[HZL-1:0] < tHz_r[HZL-1:0];", [MX, ST]),
    # player: overrides, counts, faults
    ("ovr_phase", P, "(vq[1:0] == 2'd1) ? vq[33:2]", "(vq[1:0] == 2'd1) ? {vq[33:18], 16'd0}", [MX]),
    ("ovr_gain", P, "ov_g <= e5.st && vq[1:0] == 2'd2", "ov_g <= 1'b0", [MX]),
    ("imm_ph0", P, "imP_r <= !p.phase_s;", "imP_r <= 1'b0;", [MX]),
    ("imm_gain", P, "imG_r <= !p.gain_s;", "imG_r <= 1'b0;", [MX]),
    ("imm_inc", P, "imI_r <= !p.inc_s;", "imI_r <= 1'b0;", [MX]),
    ("imm_over_ovr", P, "if (ov_i) ep[8+EX]", "if (ov_i && !imI_r) ep[8+EX]", [MX]),
    ("ovr_inc", P, "ov_i <= e5.st && vq[1:0] == 2'd3", "ov_i <= vq[1:0] == 2'd3", [MX]),
    ("no_toff", P, "assign rqx = {rq_r[7:0], pto[rq_r[7:0]]}", "assign rqx = {rq_r[7:0], 4'd0}", [MX]),
    ("no_wait_flag", P, "wait_r <= !popR_s && (wait_r || (i1.v && cred_r && hvS_r));", "wait_r <= 1'b0;", [ST]),
    ("late_edge", P, "aLe && ep[7+EX].r.S != tA_r && !rst_i;", "aLe && ep[7+EX].r.S != tA_r && ep[7+EX].r.S + 1'b1 != tA_r && !rst_i;", [ST]),
    ("no_dry_flag", P, "fr_dr <= STREAM && dry_r && !dryD_r && i1.v;", "fr_dr <= 1'b0;", [ST, BR]),
    ("rec_number", P, "ea   = (STREAM && hvS_r) ? er_r[SAW:0]", "ea   = (STREAM && hvS_r) ? er_r[SAW:0] + 1'b1", [MX]),
    ("open_early", P, "else if (opn_r && nsd_r == 0)", "else if (opn_r)", [BR, MX]),
    ("open_keeps", P, "if (so_valid) begin rwp <= rrE;  rc <= '0;  rec_v <= 1'b0; end", "", [BR, BD]),
    ("flush_b", C, "if (flush) begin wv <= 1'b0;  ov <= 1'b0; end", "if (grst) begin wv <= 1'b0;  ov <= 1'b0; end", [RO]),
    ("flush_p", C, "if (flush) pv <= 1'b0;", "if (grst) pv <= 1'b0;", [RO]),
    ("flush_q", C, "if (flush) begin v1 <= 1'b0;  v2 <= 1'b0; end", "if (grst) begin v1 <= 1'b0;  v2 <= 1'b0; end", [RO]),
    ("start_stream", P, "hmn = cq_m[chWs] || (STREAM && wstx[chWs].st);", "hmn = cq_m[chWs];", [BD]),
    ("stop_waits", P, "Sstr_r && cd_r.next != NX_STOP", "Sstr_r", [SP]),
    ("seg_n", P, "pn = (STREAM && cx_r.st) ? KW'(hn_r)", "pn = (STREAM && cx_r.st) ? KW'(hn_r[11:0])", [RB]),
    # channel
    ("rest_played", C, "assign sr_we = ov && !(og && &od[7:0]);", "assign sr_we = ov;", [MX]),
    ("short_first", C, "if (bo.first) tt <= '0;", "", [MX]),
    ("pad_grid", C, "|| (lastw && 12'(rem) <= {3'd0, wd, 1'b0})", "", [MX]),
    ("empty_seg", C, "exph <= p_zero;", "exph <= 1'b0;", [MX]),
    ("magic", C, "q[63:50] == MAGIC && ", "", [BD]),
    ("vis_early", C, "return !d[PT-1];", "return 1'b1;", [RB, MX]),
    ("rdb_ahead", C, "a_in({gseq, oidx, rp[PT-1:7]})", "a_in({gseq, oidx, 6'(rp[PT-1:7] + 6'd3)})", [RB]),
    ("stall_late", C, "stall <= bn >= 6'd26 || !sh_room;", "stall <= bn >= 6'd32 || !sh_room;", [MX, RB]),
    ("ring_enable", C, "ren <= {4{bn < 6'd26 && sh_room}};", "ren <= {4{bn < 6'd26}};", [MX, RB, ST]),
    ("ring_enable_hi", C, "ren <= {4{bn < 6'd26 && sh_room}};", "ren <= '1;", [MX, RB]),
    ("ring_enable_one", C, "ren <= {4{bn < 6'd26 && sh_room}};", "ren <= {1'b1, {3{bn < 6'd26 && sh_room}}};", [MX, RB]),
    ("len_header", P, "SlenH_r  <= (STREAM && slS_r) ? hh_len : '0;", "SlenH_r  <= '0;", [MX]),
    ("len_header_d", P, "SlenDH_r <= (STREAM && slD_r) ? hh_len : '0;", "SlenDH_r <= '0;", [MX]),
    ("open_index", P, "so_idx <= opi_r;  ", "so_idx <= opsi;  ", [BR, MX]),
    ("start_zero", C, "rp <= {g_start, 7'd0};  rp1 <= {g_start, 7'd1};", "rp <= {g_start[5:4], 11'd0};  rp1 <= {g_start[5:4], 11'd1};", [MX, BR]),
    ("full_time", C, "(wf == 2'd2) ? w[23:8]", "(wf == 2'd2) ? {1'b0, w[22:8]}", [MX]),
    # reader
    ("ring_over", R, "6'(reqb[c] - c_rdb[6*c +: 6]) < 6'(1 << RBW)", "6'(reqb[c] - c_rdb[6*c +: 6]) < 6'((1 << RBW) + 2)", [RB, BR]),
    ("tail", R, "{reqb[ch], pr[28:22]}}", "{reqb[ch] + 6'd1, 7'd0}}", [BD, MX, BR]),
    ("next_addr", R, "pr[21:0] + 1'b1}", "pr[21:0]}", [MX, RB]),
    ("vis_before_data", R, "gdone <= fv[1] ? N'(1) << fc[1] : '0;", "gdone <= (rvalid && !v1) ? N'(1) << cur.c : '0;", [RB, MX]),
    ("wrong_client", R, "c_we <= v1 ? N'(1) << cur.c : '0;", "c_we <= v1 ? N'(1) << oin.c : '0;", [M3]),
    ("table_index", R, "tab[{ch, c_oidx[4*ch +: 4]}]", "tab[{ch, c_oidx[3:0]}]", [M3]),
]


def one(a):
    work, (name, f, old, new, suites) = a
    d = os.path.join(work, name)
    os.makedirs(d, exist_ok=True)
    for x in (P, C, R):
        s = open(os.path.join(FW, x)).read()
        if x == f:
            if s.count(old) != 1:
                return name, None, "%d places match" % s.count(old)
            s = s.replace(old, new)
        with open(os.path.join(d, os.path.basename(x)), "w") as g:
            g.write(s)
    for s in suites:
        r = subprocess.run([sys.executable, os.path.join(HERE, "bench.py"), os.path.join(d, s[0])] + s, capture_output=True,
                           text=True, env=dict(os.environ, QICK2_STREAM_RTL=d))
        out = (r.stdout + r.stderr[-300:]).strip()
        if r.returncode:
            return name, "syntax" not in out and "ERROR" not in out, s[0] + ": " + out.splitlines()[0][:200]
    return name, False, "not caught by " + ", ".join(s[0] for s in suites)


def main():
    work = os.path.abspath(sys.argv[1])
    sel = [m for m in M if not sys.argv[2:] or m[0] in sys.argv[2:]]
    ref = ("none", None, None, None, [RB, MX, BR, ST, BD, M3, RO])
    with ThreadPool(int(os.environ.get("JOBS", "6"))) as p:
        res = p.map(one, [(work, m) for m in ([ref] if not sys.argv[2:] else []) + sel], 1)
    bad = 0
    for name, ok, why in res:
        if name == "none":
            ok = why.startswith("not caught")
            why = "unchanged sources pass" if ok else why
        bad += not ok
        print("%-16s %s  %s" % (name, "ok " if ok else "BAD", why))
    print("SUMMARY: %d mutants, %d problems" % (len(sel), bad))
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
