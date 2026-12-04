"""Do the benches catch bugs? Each mutant is one small edit of q2_avg.sv or q2_rawcap.sv
(written to a copy; the source is not touched); check_rtl.py or check_raw.py must report a
mismatch for every one.

    python mutants.py WORKDIR [avg|raw [CONFIG]]   # default: avg on config block; raw on ultra
"""
import os
import subprocess
import sys

here = os.path.dirname(os.path.abspath(__file__))
hdl = os.path.normpath(os.path.join(here, "../../../firmware/qick2/hdl"))

MUTANTS = [   # (name, old, new)
    ("data forwarding removed", "if (hit[j]) old = hd[j];", "if (1'b0) old = hd[j];"),
    ("data forwarding takes the oldest pending value",
     "for (int j = F; j >= 1; j--) if (hit[j]) old = hd[j];", "for (int j = 1; j <= F; j++) if (hit[j]) old = hd[j];"),
    ("forwarding one op too short (RL instead of RL + 1)", "localparam int F  = RL + 3;", "localparam int F  = RL;"),
    ("header forwarding removed", "if (ghit[j]) hold = gd[j];", "if (1'b0) hold = gd[j];"),
    ("bin address off by one", "pa[0] <= AW'(mul4 + w4[OW-17 -: AW+1]);", "pa[0] <= AW'(mul4 + w4[OW-17 -: AW+1] + 1'b1);"),
    ("row times NBINS truncated to 3 bits of row", "mul4 <= ra3 * rb3;", "mul4 <= ra3[2:0] * rb3;"),
    ("late and overlapping windows accumulated", "else if (e0 != 2'd0)", "else if (1'b0)"),
    ("decision event taken one clock early", "wire [1:0] e0 = evd[EVD];", "wire [1:0] e0 = evd[EVD-1];"),
    ("I sum wraps instead of saturating", "if (sI > IMAX)      begin", "if (1'b0)          begin"),
    ("P sum wraps instead of saturating", "if (sP[AP])         begin nP = '1;", "if (1'b0)           begin nP = '1;"),
    ("rounding constant one bit too high", "(32'sd1 <<< (sh - 1))", "(32'sd1 <<< sh)"),
    ("input saturation off (wraps to 18 bits)", "if (t > 32'sd131071)       begin", "if (1'b0)                  begin"),
    ("sequence number not stepped at bin 0", "o_sinc = 2'((n_b == 0) ? 1 : 0)", "o_sinc = 2'((n_b == 0) ? 0 : 0)"),
    ("count stepped at the wrong bin", "o_cinc = (n_b == nb_r - 1);", "o_cinc = (n_b == 0);"),
    ("short window not closed (row left odd, not bad)", "if (n_b != 0 && n_b < nb_r) begin", "if (1'b0) begin"),
    ("pre-sum not cleared at a first sample", "n_b = '0; n_s = '0; n_psI = '0; n_psQ = '0;", "n_b = '0; n_s = '0; n_psQ = '0;"),
    ("abort does not turn the next window off", "if (in_win)                                 c_off = 1'b1;\n         else if (tag0[15])",
     "if (1'b0)                                   c_off = 1'b1;\n         else if (tag0[15])"),
    ("host read captured one clock early", "if (hrd[RL-1]) begin", "if (hrd[RL-2]) begin"),
    ("row overflow bit not set by a saturating op", "hnew[64]    = hold[64] | sat_r;", "hnew[64]    = hold[64];"),
]

RAW_MUTANTS = [
    ("start compared with START, not START - 2 (one R clock late)",
     "start_r <= (start_q >= 48'd2) ? start_q - 48'd2 : 48'd0;", "start_r <= start_q;"),
    ("write address starts at 1", "writing <= 1'b1; wa <= '0;", "writing <= 1'b1; wa <= 1;"),
    ("one word too few", "if (wa == len_r) begin", "if (wa == len_r - 1'b1) begin"),
    ("T0 taken from the delayed time", "t0 <= tg2;", "t0 <= t_r;"),
    ("late flag never set", "if (first) late <= 1'b1;", "if (1'b0) late <= 1'b1;"),
    ("abort ignored", "end else if (ab_s[2] ^ ab_s[1]) begin", "end else if (1'b0) begin"),
    ("PAGE ignored", "rq_a <= AW'({page_q, m_araddr[2 + LW +: OW]});", "rq_a <= AW'(m_araddr[2 + LW +: OW]);"),
    ("read word kept one clock early", "if (rp[RL]) begin", "if (rp[RL-1]) begin"),
    ("lane select off by one", "m_rdata <= rres[32*rsel +: 32];", "m_rdata <= rres[32*(rsel + 1'b1) +: 32];"),
    ("ADC word written unregistered (one R clock late)", ".dina(xd)", ".dina(x)"),
]

TARGETS = {   # name: (source, mutants, checker, environment variable, default config)
    "avg": ("q2_avg.sv", MUTANTS, "check_rtl.py", "Q2AVG_SRC", "block"),
    "raw": ("q2_rawcap.sv", RAW_MUTANTS, "check_raw.py", "Q2RAW_SRC", "ultra"),
}

if __name__ == "__main__":
    work = os.path.abspath(sys.argv[1])
    tgt = sys.argv[2] if len(sys.argv) > 2 else "avg"
    fname, muts, checker, envvar, cfg = TARGETS[tgt]
    cfg = sys.argv[3] if len(sys.argv) > 3 else cfg
    os.makedirs(work, exist_ok=True)
    orig = open(os.path.join(hdl, fname)).read()
    caught = 0
    for i, (name, old, new) in enumerate(muts):
        assert orig.count(old) == 1, name
        d = os.path.join(work, f"m{i}")
        os.makedirs(d, exist_ok=True)
        mf = os.path.join(d, "src", fname)
        os.makedirs(os.path.dirname(mf), exist_ok=True)
        open(mf, "w").write(orig.replace(old, new))
        r = subprocess.run([sys.executable, os.path.join(here, checker), d, cfg],
                           capture_output=True, text=True, env=dict(os.environ, **{envvar: mf}))
        hit = "MISMATCH" in r.stdout
        caught += hit
        print(f"{'caught' if hit else 'NOT CAUGHT'}: {name}", flush=True)
    print(f"{caught} of {len(muts)} mutants caught")
