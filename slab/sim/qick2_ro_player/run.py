"""Readout windows from a player's blocks (ro_play.sv; slab/notes/qick2-readout-player.md), simulated with the RTL of qick2_player_axi and q2_ro.

    python3 run.py WORKDIR [DIRECT 0|1] [LEAD] [QD] [stripped]
    python3 run.py ooc WORKDIR MODE            (size and timing: ooc())

Cases, each a block started by one command: isolated windows of several templates with tags from a slot; bursts of 16 windows; long chains
without a gap, for window lengths from one R clock up. Every window is compared with the plan (start, tag, no flag) and the chain's
sums with one long window of a second readout that gets its commands from the bench; the same windows are also timed on the command path."""
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO, "qick_lib"))
from qick.qick2 import player_drv as drv                       # noqa: E402
from qick.qick2.player_emu import Slot, Tables                 # noqa: E402
VSH = os.environ.get("VIVADO_SHELL", "/opt/xilinx/vivado-shell")
FW = os.path.join(REPO, "firmware")
OFF = 6                                                        # player time - system time of the image's other players
PINC = 0x12345678


def patched():
    """q2_ro with the second word port (DIRECT = 1): two ports and one more source of its R-side word register."""
    s = open(os.path.join(FW, "qick2", "hdl", "q2_ro.sv")).read()
    for a, b in (("   output reg             rb_valid_g,\n", "   input  wire            p_tog,\n   input  wire [65:0]     p_w,\n   output reg             rb_valid_g,\n"),
                 ("      if (r_ack != tog_r) begin\n", "      if (pt_r != pt_seen) begin\n         pt_seen <= pt_r; c_w_v <= 1'b1;\n"
                  "         c_w <= {1'b1, 3'd1, 6'd0, pw_r[49:44], 72'd0, 6'd0, pw_r[41:0], pw_r[65:50], 14'd0, pw_r[43:42]};\n      end else if (r_ack != tog_r) begin\n"),
                 ("reg bad_q = 1'b0, fl_clr = 1'b0;\n",
                  "reg bad_q = 1'b0, fl_clr = 1'b0;\nreg pt_r = 1'b0, pt_seen = 1'b0; reg [65:0] pw_r;\nalways_ff @(posedge rclk) begin pt_r <= p_tog; pw_r <= p_w; end\n"
                  "reg [79:0] c_w2;                       // c_w as of the template read: the next word may come in the clock after\n"
                  "always_ff @(posedge rclk) c_w2 <= c_w[79:0];\n"),
                 ("{1'b0, c_w[79:33]}", "{1'b0, c_w2[79:33]}"), ("{c_w[32], c_w[1:0]}", "{c_w2[32], c_w2[1:0]}"), ("<= c_w[31:16]", "<= c_w2[31:16]")):
        assert s.count(a) == 1, a
        s = s.replace(a, b)
    return s


def win(tpl, T, sub, tag):
    return (tag << 16) | sub | (T << 32) | (tpl << 152) | (1 << 164) | (1 << 167)


def stripped(s):
    """qick2_player.sv with constants in the pulse fields a window does not use: what is left is the template (env [3:0]), the tag (gain,
    immediate or a slot), the first sample (freq [1:0]) and the time offset. The logic behind the rest goes in synthesis."""
    a = "      pq1 <= pmem[e.pulse];\n"
    b = "logic [PWW-1:0] pq1, pq2, pq3;\n"
    assert s.count(a) == 1 and s.count(b) == 1
    s = s.replace(a, "      pq1 <= wonly(pmem[e.pulse]);\n")
    return s.replace(b, b + """function automatic logic [PWW-1:0] wonly(input logic [PWW-1:0] x);
   pulse_t p, q;
   p = pulse_t'(x);  q = '0;
   q.toff_en = p.toff_en;  q.toff = p.toff;  q.gain_s = p.gain_s;  q.gain = p.gain;  q.env[3:0] = p.env[3:0];  q.freq[1:0] = p.freq[1:0];
   q.dur = DIMW'(16);
   return q;
endfunction
""")


SRC_PLAYER = ("ip/qick2_player_v1/src/qick2_player.sv", "ip/qick2_player_v1/src/qick2_player_axi.sv", "hdl/fifo_xpm.sv")
SRC_RO = ("ip/qick2_readout_v1/src/qick2_ro_pkg.sv", "ip/qick2_readout_v1/src/qick2_ro_tone.sv", "ip/qick2_readout_v1/src/qick2_readout.sv")


def ooc(work, mode):
    """Out-of-context synthesis, placement and routing (ooc.tcl) of rop_ooc.sv: mode 0 the readout alone, 1 and 2 with a player
    in front (DIRECT = 0, 1), 3 as 2 with a player of what windows need (stripped()), 4 as 3 with small tables (64 pulses, 1024
    schedule entries, 64 blocks; for its size only: the loader does not know its word layout)."""
    os.makedirs(work, exist_ok=True)
    open(os.path.join(work, "q2_ro.sv"), "w").write(patched() if mode >= 2 else open(os.path.join(FW, "qick2", "hdl", "q2_ro.sv")).read())
    for x in SRC_PLAYER + SRC_RO:
        shutil.copy(os.path.join(FW, x), work)
    for x in ("ro_play.sv", "rop_ooc.sv", "ooc.tcl"):
        shutil.copy(os.path.join(HERE, x), work)
    if mode >= 3:
        p = os.path.join(work, "qick2_player.sv")
        s = stripped(open(p).read())
        open(p, "w").write(s)
    if mode == 4:
        p = os.path.join(work, "qick2_player_axi.sv")
        s = open(p).read()
        a = "PAW = 8, SAW = 12, BAW = 8, TAW = 8"
        assert s.count(a) == 1
        open(p, "w").write(s.replace(a, "PAW = 6, SAW = 10, BAW = 6, TAW = 6"))
    subprocess.run(["nice", "-n", "10", VSH, "bash", "-c", "cd %s && vivado -mode batch -nojournal -log v.log -source ooc.tcl -tclargs %d > out.txt 2>&1; "
                    "grep '^RES\\|^ERROR' v.log" % (work, mode)], check=True)


def main():
    if sys.argv[1] == "ooc":
        return ooc(os.path.abspath(sys.argv[2]), int(sys.argv[3]))
    work = os.path.abspath(sys.argv[1])
    direct, lead, qd = (int(x) for x in (sys.argv[2:5] + ["0", "64", "16"][min(len(sys.argv) - 2, 3):]))
    os.makedirs(work, exist_ok=True)
    V = []
    w = lambda k, a, v: V.append("w %x %x" % (k << 16 | a, v & 0xFFFFFFFF))                  # noqa: E731
    # templates 0..5: 1, 2, 3, 4, 8, 16 R clocks; 6: 13 samples (starts within a clock); 7: the long one of the reference
    nR = {0: 1, 1: 2, 2: 3, 3: 4, 4: 8, 5: 16}
    nsamp = {**{k: 8 * n for k, n in nR.items()}, 6: 13}
    chain = {k: max(40, 200 // n) for k, n in nR.items()}

    def template(k, idx, n):
        for a, x in ((0x10, idx), (0x14, PINC), (0x18, 0), (0x1C, n - 1), (0x20, 0), (0x24, 0), (0x28, 0), (0x2C, 1)):
            w(k, a, x)
        V.append("p %x 10 0" % (k << 16 | 4))
    for i, n in nsamp.items():
        template(1, i, n)
        template(2, i, n)
    for i, n in nR.items():
        template(2, 8 + i, 8 * n * chain[i])
    tb = Tables(drv.default_cfg())
    p = {}
    for i in nsamp:
        for s in (0, 3):
            p[i, s] = tb.pulse(env=i, gain=Slot(0), freq=s, dur=16)
    plans = []                                                 # (name, block, [(dt, template, sub)], the tag, length)

    def case(name, ws, tag):
        b = tb.block([(p[i, s], dt) for dt, i, s in ws], length=max(ws[-1][0] + 2, 40))
        plans.append((name, b, ws, tag))
    case("isolated", [(0, 0, 0), (60, 3, 0), (121, 6, 3), (200, 5, 0), (301, 1, 0)], 0x4123)
    for i, n in nR.items():
        case("burst of 16, %d R" % n, [(2 * n * j, i, 0) for j in range(16)], 0x4200 + i)
    for i, n in nR.items():
        case("chain of %d, %d R" % (chain[i], n), [(2 * n * j, i, 0) for j in range(chain[i])], 0x4300 + i)
    w(0, drv.CTRL, 1)
    for kind, off, val in drv.load_ops(tb):
        if kind == "w":
            w(0, off, val)
        else:
            V.append("p %x 0 0" % drv.STATUS)
    w(0, drv.CTRL, 0)
    V += ["z", "g 400"]
    T = 3000
    want = []
    for name, b, ws, tag in plans:
        V += ["mark " + name.replace(" ", "_"), "c 0 %x" % drv.cmd_slot(0, tag), "c 0 %x" % drv.cmd_start_at(b, T + OFF)]
        if name.startswith("chain"):
            V.append("c 2 %x" % win(8 + ws[0][1], T, 0, 0x4000))
        want.append([(T + dt, i, s, tag) for dt, i, s in ws])
        T += ws[-1][0] + 600 + ws[-1][0] % 2                     # even: a window that starts within an R clock ends within one
        V.append("g %d" % (T - 300))
        T += 300
    # the command path alone: the same windows, one word after the other as fast as the port takes them
    V.append("mark commands")
    for j in range(14):
        V.append("c 1 %x" % win(3, T + 1200 + 16 * j, 0, 0x4400 + j))
    V += ["g %d" % (T + 2600), "w %x 1" % drv.SNAP, "p %x 1 0" % drv.STATUS, "r %x" % drv.FLAGS, "r 10004", "mark end"]
    with open(os.path.join(work, "vec.txt"), "w") as f:
        f.write("\n".join(V) + "\n")
    with open(os.path.join(work, "cfg.svh"), "w") as f:
        f.write("`define LEAD %d\n`define DIRECT %d\n`define QD %d\n%s" % (lead, direct, qd, "`define PP\n" if direct else ""))
    ro = os.path.join(work, "q2_ro.sv")
    with open(ro, "w") as f:
        f.write(patched() if direct else open(os.path.join(FW, "qick2", "hdl", "q2_ro.sv")).read())
    src = [os.path.join(FW, x) for x in SRC_PLAYER + SRC_RO] + \
        [ro, os.path.join(HERE, "ro_play.sv"), os.path.join(HERE, "tb_rop.sv")]
    for f in src:                                              # the tools see only the work directory
        if os.path.dirname(f) != work:
            shutil.copy(f, work)
    if len(sys.argv) > 5 and sys.argv[5] == "stripped":
        s = stripped(open(os.path.join(work, "qick2_player.sv")).read())
        with open(os.path.join(work, "qick2_player.sv"), "w") as f:
            f.write(s)
    src = [os.path.basename(f) for f in src]
    sh = ("set -e; cd %s; xvlog -sv -i . %s $XILINX_VIVADO/data/verilog/src/glbl.v > xvlog.log 2>&1 || { grep ERROR xvlog.log; exit 1; }; "
          "xelab -debug off tb_rop glbl -L xpm -L unisims_ver -s s > xelab.log 2>&1 || { grep ERROR xelab.log; exit 1; }; xsim s -R > xsim.log 2>&1; grep -i 'error\\|fatal' xsim.log || true" % (work, " ".join(src)))
    subprocess.run(["nice", "-n", "15", VSH, "bash", "-c", sh], check=True)
    # ------------------------------------------------------------------ results per case
    got, m = {}, None
    for ln in open(os.path.join(work, "out.txt")):
        f = ln.split()
        if f[0] == "mark":
            m = got[f[1]] = dict(rec=[], res=[], ref=[], wave=[], drop=0, con=[])
        elif m is None:
            continue
        elif f[0] == "rec" and f[1] == "0":
            m["rec"].append([int(x) for x in f[2:]])
        elif f[0] == "res":
            m["res" if f[1] == "0" else "ref"].append([int(x) for x in f[2:]])
        elif f[0] == "wave":
            m["wave"].append(int(f[1]))
        elif f[0] == "drop":
            m["drop"] += 1
        elif f[0] == "con":
            m["con"].append(int(f[1]))
        elif f[0] == "rd":
            m.setdefault("rd", []).append(int(f[2], 16))
    print("DIRECT %d, LEAD %d, QD %d" % (direct, lead, qd))
    bad = 0
    for (name, b, ws, tag), wn in zip(plans, want):
        g = got[name.replace(" ", "_")]
        ok_t = [(a, t) for a, t, *_ in g["res"]] == [(T // 2, tg) for T, _, _, tg in wn]
        flags = sum(r[2] | r[3] for r in g["res"])
        slack = min([2 * (s - (tr + 17)) for s, sub, tg, tr in g["rec"]] or [None])      # G cycles left before a record would be late
        s = ""
        if name.startswith("chain") and g["ref"] and g["res"]:
            dI = [sum(r[4 + k] for r in g["res"]) - g["ref"][0][4 + k] for k in (0, 1)]
            s = ", sum of the parts - one window: %d, %d (of %d)" % (dI[0], dI[1], abs(g["ref"][0][4]))
        ok = ok_t and not flags and all(r[1] < 4 for r in g["rec"] if name[0] != "i") and not g["drop"]
        bad += not ok
        print("%-24s %3d of %3d windows, starts and tags %s, late or overlapping %d, dropped flag %d, slack %s G%s: %s" % (
            name, len(g["res"]), len(ws), "right" if ok_t else "WRONG", flags, g["drop"], slack, s, "ok" if ok else "FAIL"))
    c = got["commands"]
    d = [b - a for a, b in zip(c["con"], c["con"][1:])]
    print("command port: a word every %s G" % sorted(set(d)))
    print("player flags 0x%x, readout status 0x%x; %d cases fail" % (got["commands"]["rd"][0], got["commands"]["rd"][1], bad))


main()
