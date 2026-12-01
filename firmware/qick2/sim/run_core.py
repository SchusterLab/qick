"""End-to-end simulation of a generated q2_core, bit-exact against the models.

    python3 run_core.py CONFIG WORKDIR

Generates the design from CONFIG (firmware/qick2/q2cfg), then simulates its q2_core (all the
QICK II fabric; the top adds only pins, the block-design shell and clock buffers) in xsim
with tb_q2core.sv, everything through the AXI-Lite window as the PS would do it:

  1. system registers: ID, configuration hash, UID, G clock, an unmapped region;
  2. per tone: the player's tables (built with qick.qick2.player_drv) and the generator's
     envelope (random), loaded through the player's and generator's registers and the
     envelope port; time zero through q2_sys;
  3. case "overlap": every tone of a channel started at the same time through the command
     port (startAt), so a drive pulse and a readout pulse play at once on one DAC;
  4. case "clip": the same at full gain, so the sum leaves full scale: the DAC word must
     saturate and the channel's clip flag must be set (it was clear after case 3);
  5. a raw capture armed for a time inside case 4, read back, against the ADC words the
     bench fed in; a second capture armed for a time already past (its "late" bit).

Expected DAC words: for each tone, the player emulator (qick.qick2.player_emu) run on the
command arrival times the bench logged gives pulse records, and the generator's bit model
(slab/sim/qick2_generator/numerics.cand_rtl_output) their samples; the tones of a channel
are summed and saturated to 16 bits (q2_sum). The DAC words must equal them sample for
sample at one constant offset (the pipeline latency, reported). The player's flags and
counts are read back and compared with the emulator's.
"""
import os
import shutil
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
Q2 = os.path.normpath(os.path.join(HERE, ".."))
REPO = os.path.normpath(os.path.join(Q2, "..", ".."))
sys.path.insert(0, Q2)
sys.path.insert(0, os.path.join(REPO, "qick_lib"))
sys.path.insert(0, os.path.join(REPO, "slab", "sim", "qick2_generator"))
import numerics as gm  # noqa: E402
from q2cfg import schema, gen  # noqa: E402
from qick.qick2 import player_drv as drv  # noqa: E402
from qick.qick2.player_emu import Player, Slot  # noqa: E402

VSH = os.environ.get("VIVADO_SHELL", "/opt/xilinx/vivado-shell")
L, NENV = 16, 9
P_OUT = 15
CAP_LEN = 64
UID = 0x1234ABCD
SYS_ID = 0x51325450


def tone_program(k, big):
    """Tables of tone k: tone 0 the drive-like program of the player bench (four pulses, a
    virtual Z, the first gain from slot 0); other tones one long readout-like pulse that
    overlaps them. big: gains near full scale."""
    cfg = drv.default_cfg()
    fa, fb, fd = 0x0A3D70A4, 0x147AE148, 0x2E147AE1
    g = 32000 if big else 1
    if k == 0:
        return cfg, drv.compile_pulses([
            dict(t=0, freq=fa, gain=Slot(0), env=0, dur=16),
            dict(t=1, freq=fb, gain=min(32000, 9000 * g), env=1, dur=32),
            dict(t=3, freq=fa, gain=min(32000, 8000 * g), env=4, dur=16, frame=1, inc=1 << 30, when="before"),
            dict(t=4, freq=fd, phase=0x40000000, gain=min(32000, 7000 * g), env=5, dur=48),
        ], cfg, reps=2, length=8)
    f = (0x3B000000 + 0x01234567 * k) & 0xFFFFFFFF
    return cfg, drv.compile_pulses([dict(t=1, freq=f, phase=0x1000 * k, gain=min(32000, 8000 * g), env=0, dur=8 * L)],
                                   cfg, reps=1, length=10)


class Vec:
    def __init__(self):
        self.lines = []

    def w(self, a, v):
        self.lines.append(f"w {a:x} {v & 0xFFFFFFFF:x}")

    def r(self, a):
        self.lines.append(f"r {a:x}")

    def p(self, a, bit, val):
        self.lines.append(f"p {a:x} {bit} {val}")

    def mark(self, s):
        self.lines.append(f"mark {s}")

    def g(self, t):
        self.lines.append(f"g {t}")

    def n(self, k):
        self.lines.append(f"n {k}")


def main():
    cfgpath, work = sys.argv[1], os.path.abspath(sys.argv[2])
    c, _ = schema.normalize(schema.load(cfgpath))
    gdir = os.path.join(work, "gen")
    out = gen.generate(c, gdir, uid=UID)
    P, desc = out["plan"], out["desc"]
    n = c["name"].replace("-", "_")
    reg = {r["name"]: (r["region"] << 16) for r in P["regions"]}
    tones = P["tones"]
    NT = len(tones)
    rng = np.random.default_rng(7)
    envs = [rng.integers(-23170, 23171, (NENV + 4, L, 2), dtype=np.int64) for _ in tones]
    for e in envs:
        e[NENV:] = 0
    # envelopes for the clip case: near full scale (the generator's envelope range)
    v = Vec()
    v.mark("sys")
    for off in (0x00, 0x04, 0x08, 0x0C, 0x24):
        v.r(reg["sys"] + off)
    v.r(0xFF0000)                       # unmapped region
    v.r(reg["cmd"] + 0x28)
    v.r(reg["player0"] + drv.INFO)
    v.work = work
    os.makedirs(work, exist_ok=True)
    progs = {}
    for case in ("overlap", "clip", "cond"):
        progs[case] = [tone_program(t["k"] if t["k"] == 0 else 1 + t["index"], case == "clip") for t in tones]
    # load: per tone, envelope then tables of the first case; the second case's tables are
    # loaded after the first case has played
    for t in tones:
        i = t["index"]
        v.mark(f"env{i}")
        v.w(reg[f"gen{i}"] + 0x00, 0)
        v.w(reg[f"gen{i}"] + 0x04, 1)
        for a in range(NENV):
            for j in range(L):
                e = envs[i]
                v.w(reg[f"env{i}"], ((int(e[a, j, 1]) & 0xFFFF) << 16) | (int(e[a, j, 0]) & 0xFFFF))
        v.w(reg[f"gen{i}"] + 0x04, 0)
    TZ_WAIT = 400

    def load_tables(case):
        for t in tones:
            i = t["index"]
            cfg, (tb, b) = progs[case][i]
            v.mark(f"tables{i}_{case}")
            v.w(reg[f"player{i}"] + drv.CTRL, 1)
            for kind, off, val in drv.load_ops(tb):
                if kind == "w":
                    v.w(reg[f"player{i}"] + off, val)
                else:
                    v.p(reg[f"player{i}"] + drv.STATUS, 0, 0)
            v.w(reg[f"player{i}"] + drv.CTRL, 0)

    pushed = {t["index"]: [] for t in tones}

    def push(i, word):
        for k in range(6):
            v.w(reg["cmd"] + 4 * k, (word >> (32 * k)) & 0xFFFFFFFF)
        v.w(reg["cmd"] + 0x18, i)
        v.w(reg["cmd"] + 0x1C, 1)
        pushed[i].append(word)

    load_tables("overlap")
    v.mark("timezero")
    v.w(reg["sys"] + 0x10, 1)
    v.g(TZ_WAIT)
    starts = {}
    T_CAP = None
    for case, tg in (("overlap", 2000), ("clip", 12000 + 12000 * NT)):
        if case == "clip":
            load_tables("clip")
        v.g(tg)
        v.mark(f"cmds_{case}")
        T = tg + 2500 + 20                       # player time (system time + T_OFF): well ahead
        starts[case] = T
        for t in tones:
            i = t["index"]
            cfg, (tb, b) = progs[case][i]
            if t["k"] == 0:
                push(i, drv.cmd_slot(0, 20000 if case == "overlap" else 32000))
            push(i, drv.cmd_start_at(b, T))
        if case == "clip":
            # a capture over the clip case's pulses (system time = player time - T_OFF)
            T_CAP = T - 20 - 16
            for k in range(len(c["captures"])):
                v.w(reg[f"cap{k}"] + 0x04, T_CAP)
                v.w(reg[f"cap{k}"] + 0x08, 0)
                v.w(reg[f"cap{k}"] + 0x0C, CAP_LEN - 1)
                v.w(reg[f"cap{k}"] + 0x00, 1)
                v.r(reg[f"cap{k}"] + 0x10)
        v.p(reg["cmd"] + 0x20, 2, 1)             # every word has left for its player
        v.g(T + 300)
        v.mark(f"done_{case}")
        v.r(reg["sys"] + 0x20)                   # clip flags
        v.r(reg["cmd"] + 0x20)
        v.r(reg["cmd"] + 0x24)
        for t in tones:
            i = t["index"]
            v.w(reg[f"player{i}"] + drv.SNAP, 1)
            v.p(reg[f"player{i}"] + drv.STATUS, 1, 0)
            for off in (drv.FLAGS, drv.NPULSE, drv.NCMD):
                v.r(reg[f"player{i}"] + off)
        if case == "overlap":
            v.w(reg["sys"] + 0x10, 2)                # clear the sticky flags
            v.n(20)
            v.r(reg["sys"] + 0x20)
    for k in range(len(c["captures"])):
        v.mark(f"cap{k}")
        v.p(reg[f"cap{k}"] + 0x10, 2, 1)
        for off in (0x10, 0x18, 0x1C):
            v.r(reg[f"cap{k}"] + off)
        for a in range(CAP_LEN * 4):
            v.r(reg[f"cap{k}_data"] + 4 * a)
        # armed for a time already past: starts at once, "late"
        v.w(reg[f"cap{k}"] + 0x04, 5)
        v.w(reg[f"cap{k}"] + 0x0C, 3)
        v.w(reg[f"cap{k}"] + 0x00, 1)
        v.p(reg[f"cap{k}"] + 0x10, 2, 1)
        v.r(reg[f"cap{k}"] + 0x10)
    cond = None
    if c.get("conductor"):
        cond = cond_phase(c, v, reg, load_tables, progs)
    v.mark("end")

    # ---------------------------------------------------------------- bench files, simulation
    os.makedirs(work, exist_ok=True)
    with open(os.path.join(work, "vec.txt"), "w") as f:
        f.write("\n".join(v.lines) + "\n")
    nd, na = len(P["dac_blocks"]), len(c["captures"])
    conv = "".join(f", .dac{d}_tdata(dac[{k}])" for k, d in enumerate(P["dac_blocks"]))
    conv += "".join(f", .adc{cp['adc']}_tdata(adc[{k}])" for k, cp in enumerate(c["captures"]))
    probes = []
    for t in tones:
        i = t["index"]
        pl, gg = f"u_core.u_player{i}", f"u_core.u_gen{i}.sg_b_top_i"
        probes.append(
            f"always @(posedge gclk) begin "
            f"if ({pl}.m_wave_axis_tvalid) $fdisplay(fo, \"push {i} %0d\", {pl}.t_now); "
            f"if ({gg}.fifo_rd_en) $fdisplay(fo, \"issue {i} %0d\", {gg}.tcnt + 16); "
            f"if ({pl}.cmd_valid || {pl}.tslot_valid || {pl}.slot_we != 0 || {pl}.frame_we != 0 || {pl}.bus_we != 0) "
            f"$fdisplay(fo, \"arr {i} %0d\", {pl}.t_now); end")
    if c.get("conductor"):
        u = "u_core.u_cond"
        probes.append(
            f"always @(posedge gclk) begin "
            f"if ({u}.m_tvalid && {u}.m_tready) $fdisplay(fo, \"cpush %0d %h\", {u}.m_target, {u}.m_tdata); "
            f"if ({u}.acc && {u}.is_io && {u}.r_we && {u}.r_addr[5:2] == 4'd6) $fdisplay(fo, \"cmark %0d\", {u}.r_wdata); end")
    probes.append("always @(posedge gclk) if (u_core.u_sys.t_now == 1000) "
                  "$fdisplay(fo, \"delta %0d\", u_core.u_player0.t_now - u_core.u_sys.t_now);")
    with open(os.path.join(work, "tb_cfg.svh"), "w") as f:
        f.write(f"`define Q2_CORE q2_core_{n}\n`define ND {max(1, nd)}\n`define NA {max(1, na)}\n"
                f"`define CONV_PORTS {conv}\n`define T_PLAYER u_core.u_player0.t_now\n"
                f"`define PROBES {' '.join(probes)}\n")
    srcs = [os.path.join(gdir, s) for s in open(os.path.join(gdir, f"sources_{n}.f")).read().split()
            if not s.endswith(f"q2_top_{n}.sv") and not s.endswith("rfb_gate.v")]
    shutil.copy(os.path.join(HERE, "tb_q2core.sv"), work)
    vhd = [s for s in srcs if s.endswith(".vhd")]
    sv = [s for s in srcs if not s.endswith(".vhd")]
    adclo, adchi = T_CAP - 100, T_CAP + 2 * CAP_LEN + 100
    script = (f"set -e; cd {work}; "
              f"xvhdl {' '.join(vhd)} > xvhdl.log 2>&1 || {{ grep ERROR xvhdl.log; exit 1; }}; "
              f"xvlog -sv -i {work} {' '.join(sv)} tb_q2core.sv $XILINX_VIVADO/data/verilog/src/glbl.v "
              "> xvlog.log 2>&1 || { grep ERROR xvlog.log; exit 1; }; "
              "xelab -debug off tb_q2core glbl -L xpm -L unisims_ver -s core > xelab.log 2>&1 "
              "|| { grep ERROR xelab.log; exit 1; }; "
              f"xsim core -R -testplusarg VEC=vec.txt -testplusarg OUT=out.txt -testplusarg ADCLO={adclo} "
              f"-testplusarg ADCHI={adchi} > xsim.log 2>&1 || {{ tail xsim.log; exit 1; }}")
    with open(os.path.join(work, "sim.sh"), "w") as f:
        f.write(script + "\n")
    if "--nosim" not in sys.argv:
        subprocess.run(["nice", "-n", "15", VSH, "bash", os.path.join(work, "sim.sh")], check=True)
    return check(c, P, desc, work, v, progs, pushed, envs, starts, T_CAP, cond)


def cond_phase(c, v, reg, load_tables, progs):
    """Conductor case: the step-2 C program (sw/s2_test.c), built with the standard RISC-V
    GCC, loaded through the loader, run; it plays both tones of channel 0 at once, then
    waits for a result (written by the PS here) and starts one tone or the other."""
    kb = c["conductor"]["memory_kb"]
    sw = os.path.join(Q2, "sw")
    prefix = os.path.join(v.work, "s2_test")
    subprocess.run([os.path.join(sw, "build.sh"), prefix, os.path.join(sw, "s2_test.c"), str(kb)], check=True)
    words = [int(x, 16) for x in open(prefix + ".hex").read().split()]
    cr = reg["cond"]
    load_tables("cond")
    v.mark("cond_load")
    v.w(cr + 0x00, 0)
    v.w(cr + 0x08, 0)
    for w in words:
        v.w(cr + 0x0C, w)
        v.p(cr + 0x04, 2, 0)
    v.w(cr + 0x08, 0)
    for k in range(4):
        v.w(cr + 0x10, 1)
        v.p(cr + 0x04, 2, 0)
        v.r(cr + 0x14)
    blocks = [progs["cond"][i][1][1] for i in range(2)]
    v.w(cr + 0x20, blocks[0] | (blocks[1] << 8))
    v.mark("cond_run")
    v.w(cr + 0x00, 1)
    v.p(cr + 0x1C, 0, 1)                 # the first mark: the first commands are being pushed
    v.n(1500)                            # 15 us: past the first start (LEAD 3000 G cycles = 5 us)
    v.w(cr + 0x24, 1)                    # the result: bit 0 set
    v.p(cr + 0x04, 1, 1)                 # DONE
    v.n(1000)
    v.mark("cond_done")
    for off in (0x04, 0x18, 0x1C, 0x2C, 0x28):
        v.r(cr + off)
    for i in range(2):
        v.w(reg[f"player{i}"] + drv.SNAP, 1)
        v.p(reg[f"player{i}"] + drv.STATUS, 1, 0)
        for off in (drv.FLAGS, drv.NPULSE, drv.NCMD):
            v.r(reg[f"player{i}"] + off)
    return dict(words=words, blocks=blocks)


def dac_compare(label, s, got, fails):
    """DAC words `got` {player time: 256-bit word} against the expected samples s[time, lane]
    at one constant offset; returns the offset."""
    act = np.nonzero((s != 0).any(axis=1))[0]
    lo, hi = int(act.min()) - 4, int(act.max()) + 4
    R = 120
    ts = np.arange(lo - R, hi + R)
    arr = np.array([[(got.get(int(tt), 0) >> (16 * j)) & 0xFFFF for j in range(L)] for tt in ts], dtype=np.int64)
    arr = np.where(arr >= 32768, arr - 65536, arr)
    best = None
    for off in range(-R, R):
        gg = arr[R + off: R + off + hi - lo]
        ok = int((gg == s[lo:hi]).all(axis=1).sum())
        if best is None or ok > best[0]:
            best = (ok, off, gg)
    ok, off, gg = best
    bad = int((gg != s[lo:hi]).sum())
    stray = [tt for tt in got if lo + off - 50 <= tt < hi + off + 50 and not (lo + off <= tt < hi + off)]
    nsat = int((np.abs(s[lo:hi]) >= 32767).sum())
    good = bad == 0 and not stray
    print(f"{label}: {len(act)} clocks with output, words equal {ok}/{hi - lo} at offset {off}, samples "
          f"differing {bad}, saturated samples {nsat}; stray words {len(stray)}: {'ok' if good else 'FAIL'}")
    if not good:
        fails.append(label)
    return off


def cond_check(c, P, g, reads, cond, progs, envs, arr_all, pushed, fails):
    rb = [val for _, val in reads("cond_load")]
    ok = rb == cond["words"][:4]
    print(f"conductor: program {len(cond['words'])} words; loader read-back of the first 4 "
          f"{'agrees' if ok else 'DIFFERS'}")
    if not ok:
        fails.append("loader read-back")
    m = g["cmark"]
    b0, b1 = cond["blocks"]
    want = []
    if len(m) == 2:
        want = [(0, drv.cmd_slot(0, 20000)), (0, drv.cmd_start_at(b0, m[0])), (1, drv.cmd_start_at(b1, m[0])),
                (0, drv.cmd_start_at(b0, m[1]))]
    ok = g["cpush"] == want
    print(f"conductor: marks {m}; {len(g['cpush'])} words pushed, equal to the words the program means "
          f"(player_drv encodings): {'ok' if ok else 'FAIL'}")
    if not ok:
        fails.append("conductor words")
        for a, b in zip(g["cpush"], want):
            print(f"   got {a[0]} {a[1]:042x}\n  want {b[0]} {b[1]:042x}")
        return
    sched = {}
    for i in range(2):
        cw = [w for tg, w in g["cpush"] if tg == i]
        sched[i] = list(zip(arr_all[i][len(pushed[i]):], cw))
    t0 = min(a for i in sched for a, _ in sched[i]) - 10
    exps, res_all = [], {}
    for i in range(2):
        cfg, (tb, b) = progs["cond"][i]
        res = Player(tb).run(m[1] + 400 - t0, drv.cmd_inputs(sched[i], cfg, t0))
        res_all[i] = res
        exps.append(expected_tone(res, t0, envs[i], m[1] + 400))
        print(f"conductor case, tone {i}: {len(res.pulses)} pulses (emulator)")
    sm = np.clip(np.sum(exps, axis=0), -32768, 32767)
    dk = P["dac_blocks"].index(c["channels"][0]["dac"])
    dac_compare("conductor case, channel 0 (both tones at the first start, tone 0 again after the result)",
                sm, g["dac"].get(dk, {}), fails)
    rr = [val for _, val in reads("cond_done")]
    st, mark, nmark, npush = rr[0], rr[1], rr[2], rr[3]
    ok = (st & 3) == 3 and mark == m[1] and nmark == 2 and npush == 4
    print(f"conductor status 0x{st:X} (running, done), MARK {mark}, NMARK {nmark}, NPUSH {npush}: {'ok' if ok else 'FAIL'}")
    if not ok:
        fails.append("conductor status")
    k = 5
    for i in range(2):
        fl, npulse, ncmd = rr[k], rr[k + 1], rr[k + 2]
        k += 3
        res = res_all[i]
        okp = (fl & 0xFF) == 0 and npulse == len(res.pulses) and ncmd == len(sched[i]) and not res.flags.late
        print(f"   tone {i}: flags 0x{fl & 0xFF:X}, pulses {npulse} (emulator {len(res.pulses)}), commands {ncmd}: "
              f"{'ok' if okp else 'FAIL'}")
        if not okp:
            fails.append(f"conductor case tone {i}")
    # latency: the result written by the PS to the conductor is not a hardware path; the
    # conductor's own: the time from TIME read to the push of the last word is in the marks


def parse(path):
    g = dict(rd=[], dac={}, adc={}, arr={}, push={}, issue={}, marks=[], cpush=[], cmark=[], delta=[])
    for line in open(path):
        f = line.split()
        if not f:
            continue
        if f[0] == "rd":
            g["rd"].append((int(f[1], 16), int(f[2], 16) if "x" not in f[2].lower() else None, len(g["marks"])))
        elif f[0] in ("dac", "adc") and any(ch in f[3] for ch in "xXzZ"):
            g.setdefault("unknown", []).append(line)
        elif f[0] == "dac":
            g["dac"].setdefault(int(f[1]), {})[int(f[2])] = int(f[3], 16)
        elif f[0] == "adc":
            g["adc"].setdefault(int(f[1]), {})[int(f[2])] = int(f[3], 16)
        elif f[0] in ("arr", "push", "issue"):
            g[f[0]].setdefault(int(f[1]), []).append(int(f[2]))
        elif f[0] == "cpush":
            g["cpush"].append((int(f[1]), int(f[2], 16)))
        elif f[0] == "cmark":
            g["cmark"].append(int(f[1]))
        elif f[0] == "delta":
            g["delta"].append(int(f[1]))
        elif f[0] == "mark":
            g["marks"].append(f[1])
    return g


def expected_tone(res, t0, env, nclk):
    exp = np.zeros((nclk, L), dtype=np.int64)
    for e in res.pulses:
        for k in range(e.dur):
            s = (e.t + t0) * L + e.sub + k
            th = (e.phase + e.freq * L * t0 + e.freq * k) % (1 << 32)
            w, j = e.env + k // L, k % L
            exp[s // L, s % L] = gm.cand_rtl_output(np.array([th]), env[w, j, 0], env[w, j, 1], e.gain)[0]
    return exp


def check(c, P, desc, work, v, progs, pushed, envs, starts, T_CAP, cond=None):
    g = parse(os.path.join(work, "out.txt"))
    fails = []
    marks = g["marks"]

    def reads(mark):
        k = marks.index(mark) + 1
        return [(a, val) for a, val, m in g["rd"] if m == k]

    reg = {r["name"]: (r["region"] << 16) for r in P["regions"]}
    # 1. system registers
    rs = dict(reads("sys"))
    want = {reg["sys"]: SYS_ID, reg["sys"] + 4: (gen.REGMAP_VERSION << 16) | gen.DESC_VERSION,
            reg["sys"] + 8: gen.cfg_hash(c), reg["sys"] + 0xC: UID,
            reg["sys"] + 0x24: int(round(P["clocks"]["G_MHz"] * 1000)), 0xFF0000: 0xDEADBEEF}
    for a, w in want.items():
        ok = rs.get(a) == w
        print(f"sys read 0x{a:06X} = {rs.get(a) if rs.get(a) is None else hex(rs.get(a))} (want 0x{w:X}): {'ok' if ok else 'FAIL'}")
        if not ok:
            fails.append(f"register 0x{a:06X}")
    info = rs.get(reg["cmd"] + 0x28)
    print(f"cmd INFO NT = {info & 0xFF}: {'ok' if (info & 0xFF) == len(P['tones']) else 'FAIL'}")
    pinfo = rs.get(reg["player0"] + drv.INFO)
    t_off = pinfo & 0xFF
    print(f"player INFO: T_OFF {t_off}, cnotice {(pinfo >> 8) & 0xFF}, kE {(pinfo >> 16) & 0xFF}, CMD_LAT {pinfo >> 24}")

    # 2. T_OFF consistency: the generator issues each word at the sample count the player meant
    for t in P["tones"]:
        i = t["index"]
        pu, iss = g["push"].get(i, []), g["issue"].get(i, [])
        d = {tc // L - (tn - 1 - P_OUT) for tn, tc in zip(pu, iss)}
        print(f"tone {i}: {len(pu)} wave words pushed, {len(iss)} issued; issue delay - T_OFF + P_OUT + 1: "
              f"{sorted(d)} (0 = T_OFF right)")
        if d != {0} and d:
            fails.append(f"T_OFF tone {i}: {d}")

    # 3. DAC words per case and channel
    arr_all = {i: list(g["arr"].get(i, [])) for i in pushed}
    for i in pushed:
        ncw = sum(1 for tg, _ in g["cpush"] if tg == i)
        if len(arr_all[i]) != len(pushed[i]) + ncw:
            fails.append(f"tone {i}: {len(arr_all[i])} arrivals for {len(pushed[i])} + {ncw} words")
            print(f"tone {i}: {len(arr_all[i])} arrivals for {len(pushed[i])} + {ncw} words: FAIL")
            return 1
    words_per_case = {}
    for t in P["tones"]:
        i = t["index"]
        k = 0
        for case in ("overlap", "clip"):
            nw = 2 if t["k"] == 0 else 1
            words_per_case[(i, case)] = list(zip(arr_all[i][k:k + nw], pushed[i][k:k + nw]))
            k += nw
    results = {}
    for case in ("overlap", "clip"):
        t0 = min(a for t in P["tones"] for a, _ in words_per_case[(t["index"], case)]) - 10
        ch_exp = {}
        for t in P["tones"]:
            i = t["index"]
            cfg, (tb, b) = progs[case][i]
            sched = words_per_case[(i, case)]
            res = Player(tb).run(starts[case] - t0 + 300, drv.cmd_inputs(sched, cfg, t0))
            results[(i, case)] = res
            nclk = starts[case] + 200
            e = expected_tone(res, t0, envs[i], nclk)
            ch_exp.setdefault(t["channel"], []).append(e)
            fl = res.flags
            print(f"case {case}, tone {i}: {len(res.pulses)} pulses; emulator flags late {fl.late} overlap "
                  f"{fl.overlap} stale {fl.stale} underrun {fl.underrun}")
        for ci, exps in ch_exp.items():
            sm = np.sum(exps, axis=0)
            clip = bool(((sm > 32767) | (sm < -32768)).any())
            sm = np.clip(sm, -32768, 32767)
            dk = P["dac_blocks"].index(c["channels"][ci]["dac"])
            off = dac_compare(f"case {case}, channel {c['channels'][ci]['name']} (DAC {c['channels'][ci]['dac']}, "
                              f"{len(exps)} tones; sum beyond full scale: {clip})", sm, g["dac"].get(dk, {}), fails)
            results[("off", case, ci)] = off
            results[("clip", case, ci)] = clip
        # flags read back after this case
        rr = reads(f"done_{case}")
        fl_sys = rr[0][1]
        want_clip = sum(1 << ci for ci in range(len(c["channels"])) if results.get(("clip", case, ci)))
        okc = fl_sys == want_clip
        print(f"case {case}: system FLAGS 0x{fl_sys:X} (clip expected 0x{want_clip:X}): {'ok' if okc else 'FAIL'}; "
              f"cmd STATUS 0x{rr[1][1]:X}, pushed {rr[2][1]}")
        if not okc:
            fails.append(f"clip flag case {case}")
        k = 3
        for t in P["tones"]:
            i = t["index"]
            fl, npulse, ncmd = rr[k][1], rr[k + 1][1], rr[k + 2][1]
            k += 3
            res = results[(i, case)]
            want = dict(late=res.flags.late, overlap=res.flags.overlap, stale=res.flags.stale, underrun=res.flags.underrun)
            have = dict(late=bool(fl & 1), overlap=bool(fl & 2), stale=bool(fl & 4), underrun=bool(fl & 8))
            other = fl & (16 | 64 | 128)
            # counts are since the last release (tables load holds the player): this case only
            okp = have == want and not other and npulse == len(res.pulses) and ncmd == len(words_per_case[(i, case)])
            print(f"   tone {i}: flags {have} (emulator {want}), other 0x{other:X}, pulses {npulse} "
                  f"(emulator {len(res.pulses)}), commands {ncmd}: {'ok' if okp else 'FAIL'}")
            if not okp:
                fails.append(f"player flags tone {i} case {case}")
    rr = reads("done_overlap")
    cleared = rr[-1][1]
    print(f"system FLAGS after clear: 0x{cleared:X}: {'ok' if cleared == 0 else 'FAIL'}")
    if cleared:
        fails.append("flag clear")
    # 4. captures
    for k, cp in enumerate(c["captures"]):
        rr = reads(f"cap{k}")
        st, t0lo, t0hi = rr[0][1], rr[1][1], rr[2][1]
        T0 = t0lo | (t0hi << 32)
        data = [val for _, val in rr[3:3 + CAP_LEN * 4]]
        adc = g["adc"].get(k, {})
        bad, miss = 0, 0
        for w in range(CAP_LEN):
            x = adc.get(T0 + 2 * w)
            if x is None:
                miss += 1
                continue
            got = 0
            for q in range(4):
                got |= data[4 * w + q] << (32 * q)
            bad += got != x
        st2 = rr[-1][1]
        okc = st & 4 and not st & 8 and bad == 0 and miss == 0 and T0 >= T_CAP and T0 - T_CAP <= 4
        print(f"capture {k} ({cp['name']}, ADC {cp['adc']}): STATUS 0x{st:X}, T0 {T0} (asked {T_CAP}: "
              f"+{T0 - T_CAP} G cycles), {CAP_LEN} words, differing {bad}, not in the bench log {miss}: "
              f"{'ok' if okc else 'FAIL'}")
        okl = bool(st2 & 8) and bool(st2 & 4)
        print(f"capture {k} armed for a past time: STATUS 0x{st2:X} (done and late expected): {'ok' if okl else 'FAIL'}")
        if not okc:
            fails.append(f"capture {k}")
        if not okl:
            fails.append(f"capture {k} late")
    if cond is not None:
        cond_check(c, P, g, reads, cond, progs, envs, arr_all, pushed, fails)
    if g["delta"]:
        print(f"player time - system time: {g['delta'][-1]} G cycles (a startAt for system time t: T = t + this)")
    # latency: system time of the startAt to the first DAC word (offset found above)
    for case in ("overlap", "clip"):
        for ci in range(len(c["channels"])):
            print(f"latency, case {case}: DAC word for player time T appears at player time T + "
                  f"{results[('off', case, ci)]} at the DAC port of q2_core")
    print("RESULT", "ok" if not fails else "FAIL: " + "; ".join(fails))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
