"""Integration bench: tProc-port command words -> qick2_player_axi -> candidate B (sg_b_top,
the v6 wave word) -> DAC words, against the emulator.

    python integ_check.py WORKDIR [GEN_FW]

GEN_FW: the firmware tree whose generator is used (default this repository's firmware/;
e.g. an export of another branch). The program is built with the driver
(qick.qick2.player_drv): a pulse list compiled to one block (4 pulses, back to back, a
virtual Z on frame 1, a phase offset, the first pulse's gain from slot 0), played three
times per start; the tables go in through the wrapper's AXI-Lite port; the commands (slot
write, start, a timed slot write for the third iteration, result bits, a timed start of a
second pass, and after them one of today's wave words, passed through to the generator)
arrive on the tProc port. The emulator runs the same commands; its pulse
records through candidate B's bit model (numerics.cand_rtl_output) give the expected DAC
samples, and its flags the expected read-back. Case integ_late sends the timed slot write
one cycle late (inside the last kE cycles): the slot-late flag, the late flag and the first
fault (a slot write) must be read back, and the third iteration must keep the old gain.

First run with T_OFF = 0 measures the generator's issue delay D (the sample counter at the
issue of each word against the player's start cycle); the second run uses
T_OFF = P_OUT + 1 + D and must match sample for sample.

Ramps (CHIRP = 1, RAMPS = 1: the player's 240-bit wave word into sg_b_top built with ramps, as
a QICK II image with [player] chirp = true): the same program with a chirp (rampEnd
toFrameStart, so the next pulses on frame 0 follow it), a falling chirp with a falling gain
ramp, and a rising gain ramp that saturates; the DAC words must equal the generator's ramp
rules (emu/samples.py) sample for sample, the 'unsupported' flag must stay clear, and the
DAC latency must be the run without ramps' + 2 (gen_model LATENCY ramps1 - base). The same
ramped program on the v6 word (CHIRP = 1, RAMPS = 0) must set 'unsupported' and play flat.

Third (XING = 1): the real crossing. The tProc time clock and the generator clock in the
ZCU216 standard ratio 28 : 39, the words leaving the tProc port at tProc times and crossing
through axis_cdcsync_v1's RTL; the second pass and the timed slot write carry tProc times
(converted in the wrapper). Run at several phases of t_clk against aclk. The emulator gets
the arrival cycles the bench logs and the times converted in Python
(player_drv.tproc_to_player, independent of the RTL); the times the RTL converted must equal
them, and the DAC words, flags and counts must match as above. Also reported: the arrival
latency (player cycles from the tProc port), and the end-to-end latency from the tProc port
to the first DAC word of a pulse.
"""
import os
import shutil
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO, "qick_lib"))
sys.path.insert(0, os.path.join(REPO, "slab", "sim", "qick2_generator"))
import numerics as gm  # noqa: E402
from qick.qick2 import player_drv as drv  # noqa: E402
from qick.qick2.player_emu import Player, Slot  # noqa: E402

VSH = os.environ.get("VIVADO_SHELL", "/opt/xilinx/vivado-shell")
L, NENV = 16, 9
# QICK2_PLAYER_SLIM=1: the player and the generator built with SLIM = 1 (and PASS = 0: today's wave
# word is dropped and sets 'unsupported')
SLIM = int(os.environ.get("QICK2_PLAYER_SLIM", "0"))


def p_out(chirp=0):
    """qick2_player P_OUT: 15, or 6 with SLIM and no ramps (no wait for the ramp products)."""
    return 6 if SLIM and not chirp else 15


P_OUT = p_out()
RATIO = drv.ZCU216_RATIO     # XING = 1: aclk / t_clk
TCLK_PS, ACLK_PS = 2340, 1680
TPHS = (0, 560, 1120)        # t_clk phase against aclk (ps)
CMD_LAT = 10                 # qick2_player_axi.CMD_LAT for TP_NUM / TP_DEN = 39 / 28 (8 + 2)
PLAYER = os.path.join(REPO, "firmware", "ip", "qick2_player_v1", "src")


FRATE = 0x0003_1234_5678                       # per sample, 16 fractional bits
GRATE_DN = (-(150 << 16) - 0x1234) % (1 << 32)   # -150.07 gain LSB per sample (signed 32-bit word)
GRATE_UP = (900 << 16) + 0x0ABC                  # +900.04 per sample: 20000 -> full scale in 14 samples


def program(late, ramps=False):
    cfg = drv.default_cfg()
    Q = 1 << 30
    fa, fb, fd = 0x0A3D70A4, 0x147AE148, 0x2E147AE1
    rk = (lambda **kw: kw) if ramps else (lambda **kw: {})
    tb, b = drv.compile_pulses([
        dict(t=0, freq=fa, gain=Slot(0), env=0, dur=16),
        dict(t=1, freq=fb, gain=15000, env=1, dur=32, **rk(frate=FRATE, rampEnd="toFrameStart")),
        dict(t=3, freq=fa, gain=20000, env=4, dur=16, frame=1, inc=Q, when="before", **rk(grate=GRATE_UP)),
        dict(t=4, freq=fd, phase=0x40000000, gain=12000, env=5, dur=48,
             **rk(frate=(-FRATE) % (1 << 48), grate=GRATE_DN)),
    ], cfg, reps=3, length=8)
    return cfg, tb, b


def commands(cfg, b, base, late):
    """[(player time at the player, word)]; base: player time of the first."""
    start = base + 1 + cfg.cnotice              # the start command's block start
    T3 = start + 16                              # the third iteration
    tw = T3 - cfg.kE + (1 if late else -6)       # timed write: in time, or one cycle late
    s2 = start + 3 * 8 + 6                       # a second pass, timed
    # after the program: today's wave word (conf bit 15 clear), passed to the generator
    v6 = 0x0A3D70A4 | (0 << 32) | (2 << 64) | (10000 << 88) | (2 << 120)
    return [(base, drv.cmd_slot(0, 20000)),
            (base + 1, drv.cmd_start(b)),
            (base + 3, drv.cmd_bits(0x3, 0x1)),
            (tw, drv.cmd_slot_at(0, 9000, T3)),
            (s2 - cfg.cnotice - 2, drv.cmd_start_at(b, s2)),
            (s2 + 3 * 8 + 40, v6)]


def vectors(name, tb, sched, env, ncyc_after):
    out = [f"case {name}"]
    for kind, off, v in drv.load_ops(tb):
        out.append(f"a {off:x} {v:x}" if kind == "w" else "W")
    out.append(f"e 0 {NENV * L}")
    for a in range(NENV):
        for j in range(L):
            out.append(f"{((int(env[a, j, 1]) & 0xffff) << 16) | (int(env[a, j, 0]) & 0xffff):08x}")
    out.append("a 0 0")                          # release the player
    out.append("z")
    for t, w in sched:
        out.append(f"c {t} {w:042x}")
    out.append(f"r {ncyc_after}")
    return out


def expected(cfg, res, t0, env, nclk, ramps=True):
    """DAC samples of the records; with ramps the generator's RAMPS = 1, gain order 1 rules
    (frate, grate are 0 without them; ramps=False plays them flat, as the v6 word does)."""
    R = 1 << 16
    exp = np.zeros((nclk, L), dtype=np.int64)
    for e in res.pulses:
        fr, gr = (e.frate % (1 << 48), e.grate) if ramps else (0, 0)
        for n in range(e.dur):
            s = (e.t + t0) * L + e.sub + n
            base = (e.phase + e.freq * L * t0 + e.freq * n) % (1 << 32)
            th = ((R * base + fr * (n * (n - 1) // 2)) % (1 << 48)) >> 16
            g = max(-32768, min(32767, (e.gain * R + gr * n) >> 16))
            w, j = e.env + n // L, n % L
            exp[s // L, s % L] = gm.cand_rtl_output(np.array([th]), env[w, j, 0], env[w, j, 1], g)[0]
    return exp


def parse(path):
    cases, cur = {}, None
    for line in open(path):
        f = line.split()
        if f[0] == "case":
            cur = cases.setdefault(f[1], {"dac": {}, "dacps": {}, "push": [], "issue": [], "snap": {},
                                          "arr": [], "rel": [], "zero": None})
        elif f[0] == "dac":
            if "x" in f[2] or "z" in f[2]:
                continue
            w = int(f[2], 16)
            cur["dac"][int(f[1])] = [((w >> (16 * j)) & 0xffff) for j in range(L)]
            cur["dacps"][int(f[1])] = int(f[3])
        elif f[0] == "arr":
            cur["arr"].append(tuple(int(x) for x in f[1:4]))
        elif f[0] == "rel":
            cur["rel"].append((int(f[1]), int(f[2])))
        elif f[0] == "zero":
            cur["zero"] = int(f[1])
        elif f[0] == "push":
            cur["push"].append((int(f[1]), int(f[2])))
        elif f[0] == "issue":
            cur["issue"].append((int(f[1]), int(f[2])))
        elif f[0] == "snap":
            cur["snap"][int(f[1])] = int(f[2])
    return cases


def sim(work, gen_fw, t_off, vec, xing=0, tphs=(0,), chirp=0, ramps=0):
    os.makedirs(work, exist_ok=True)
    with open(os.path.join(work, "vec.txt"), "w") as f:
        f.write("\n".join(vec) + "\n")
    cdc = os.path.join(gen_fw, "ip", "axis_cdcsync_v1", "src")
    srcs = [os.environ.get("QICK2_PLAYER_RTL", os.path.join(PLAYER, "qick2_player.sv")), os.path.join(PLAYER, "qick2_player_axi.sv"),
            os.path.join(cdc, "cdcsync.sv"), os.path.join(cdc, "axis_cdcsync_v1.sv"),
            os.path.join(HERE, "tb_integ.sv")]
    gsv = [os.path.join(gen_fw, "ip", "axis_sg_b_v1", "src", f) for f in ("cand_gen_pkg.sv", "cand_gen_core.sv", "sg_b_envmem.sv", "sg_b_top.sv")
           if os.path.exists(os.path.join(gen_fw, "ip", "axis_sg_b_v1", "src", f))]
    gsv += [p for p in (os.path.join(gen_fw, "hdl", f) for f in ("fifo_xpm.sv", "bram_dp_xpm.sv", "fifo_dc_axi_xpm.sv"))
            if os.path.exists(p)]
    vhd = [os.path.join(gen_fw, "ip", "axis_signal_gen_v6", "src", f) for f in ("synchronizer_n.vhd", "data_writer.vhd")]
    for p in srcs + gsv + vhd:
        shutil.copy(p, work)
    b = os.path.basename
    script = (f"set -e; cd {work}; "
              f"xvhdl {' '.join(b(p) for p in vhd)} > xvhdl.log 2>&1 || {{ grep ERROR xvhdl.log; exit 1; }}; "
              f"xvlog -sv {' '.join(b(p) for p in gsv + srcs)} $XILINX_VIVADO/data/verilog/src/glbl.v > xvlog.log 2>&1 "
              "|| { grep ERROR xvlog.log; exit 1; }; "
              f"xelab -debug off tb_integ glbl -L xpm -L unisims_ver -generic_top T_OFF={t_off} "
              f"-generic_top XING={xing} -generic_top CHIRP={chirp} -generic_top RAMPS={ramps} -generic_top SLIM={SLIM} -s integ "
              "> xelab.log 2>&1 || { grep ERROR xelab.log; exit 1; }; ")
    for ph in tphs:
        script += (f"xsim integ -R -testplusarg VEC=vec.txt -testplusarg OUT=out{ph}.txt -testplusarg TPH={ph} "
                   f"> xsim{ph}.log 2>&1 || {{ tail xsim{ph}.log; exit 1; }}; ")
    with open(os.path.join(work, "sim.sh"), "w") as f:
        f.write(script + "\n")
    subprocess.run(["nice", "-n", "15", VSH, "bash", os.path.join(work, "sim.sh")], check=True)
    got = {ph: parse(os.path.join(work, f"out{ph}.txt")) for ph in tphs}
    return got if xing else got[tphs[0]]


def main():
    work = os.path.abspath(sys.argv[1])
    gen_fw = os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 else os.path.join(REPO, "firmware")
    rng = np.random.default_rng(3)
    env = rng.integers(-23170, 23171, (NENV + 4, L, 2), dtype=np.int64)
    env[NENV:] = 0

    def build(t_off, ramps=False):
        vec, runs = [], {}
        for name, late in (("integ_seq", False), ("integ_late", True)):
            cfg, tb, b = program(late, ramps)
            name += "_ramps" if ramps else ""
            base = t_off + 30                     # player time of the first command
            t0 = base - 10                        # model time 0
            sched = commands(cfg, b, base, late)
            res = Player(tb).run(200, drv.cmd_inputs(sched, cfg, t0))
            vec += vectors(name, tb, sched, env, 120)
            runs[name] = (cfg, res, t0, sched)
        return vec, runs

    # 1. measure the generator's issue delay
    vec, runs = build(0)
    got = sim(os.path.join(work, "cal"), gen_fw, 0, vec)
    d = set()
    for name in runs:
        g = got[name]
        for (pc, tnow), (ic, tc) in list(zip(g["push"], g["issue"]))[:len(runs[name][1].pulses)]:
            d.add(tc // L - (tnow - 1 - P_OUT))
    if len(d) != 1:
        print("issue delay not constant:", d)
        return 1
    t_off = d.pop()
    print(f"T_OFF = {t_off} (P_OUT {P_OUT} + 1 + generator issue delay {t_off - P_OUT - 1})")
    # 2. the run that must match
    vec, runs = build(t_off)
    got = sim(os.path.join(work, "run"), gen_fw, t_off, vec)
    fails = 0
    for name, (cfg, res, t0, sched) in runs.items():
        fails += not compare(name, cfg, res, t0, sched, got[name], env, t_off)
    off0 = got["integ_seq"]["_off"]
    fails += ramps_check(work, gen_fw, t_off, env, build, off0)
    fails += xing_check(work, gen_fw, t_off, env)
    return 1 if fails else 0


def ramps_check(work, gen_fw, t_off, env, build, off0):
    """The ramped program through CHIRP = 1 / RAMPS = 1 (bit-exact, 'unsupported' clear, latency +2),
    and through CHIRP = 1 on the v6 word (flat, 'unsupported' set)."""
    fails = 0
    t_off += p_out(1) - p_out(0)
    vec, runs = build(t_off, ramps=True)
    nr = sum(1 for e in runs["integ_seq_ramps"][1].pulses if e.frate or e.grate)
    print(f"ramps: {nr} of {len(runs['integ_seq_ramps'][1].pulses)} pulses ramped (integ_seq_ramps)")
    got = sim(os.path.join(work, "ramps"), gen_fw, t_off, vec, chirp=1, ramps=1)
    for name, (cfg, res, t0, sched) in runs.items():
        fails += not compare(name, cfg, res, t0, sched, got[name], env, t_off, chirp=1)
        d = got[name]["_off"] - off0      # (T_OFF moves with P_OUT, so the player's own latency cancels)
        print(f"   DAC latency with ramps - without: {d} (want 2): {'ok' if d == 2 else 'FAIL'}")
        fails += d != 2
    got = sim(os.path.join(work, "ramps_v6"), gen_fw, t_off, vec, chirp=1, ramps=0)
    for name, (cfg, res, t0, sched) in runs.items():
        fails += not compare(name + "_v6word", cfg, res, t0, sched, got[name], env, t_off, ramps=False, chirp=1)
    return fails


def compare(name, cfg, res, t0, sched, g, env, t_off, quiet=False, ramps=True, chirp=0):
    """DAC words, flags, first fault and counts against the emulator; True if all agree. ramps=False:
    a ramped program on the v6 word (CHIRP = 1, RAMPS = 0): flat samples, 'unsupported' expected."""
    if True:
        assert all(tc // L == tnow - 1 - p_out(chirp) for (_, tnow), (_, tc) in list(zip(g["push"], g["issue"]))[:len(res.pulses)])
        nclk = max(e.t + t0 for e in res.pulses) + 8
        exp = expected(cfg, res, t0, env, nclk, ramps)
        lo = min(e.t + t0 for e in res.pulses) - 2
        best = None
        for off in range(-t_off - 60, 60):
            gg = np.array([g["dac"].get(k + off, [0] * L) for k in range(lo, nclk)], dtype=np.int64)
            gg = np.where(gg >= 32768, gg - 65536, gg)
            ok = int((gg == exp[lo:]).all(axis=1).sum())
            if best is None or ok > best[0]:
                best = (ok, off, gg)
        ok, off, gg = best
        bad = int((gg != exp[lo:]).sum())
        active = int((exp[lo:] != 0).any(axis=1).sum())
        s = g["snap"]
        fl = s[0x40]
        want = dict(late=res.flags.late, overlap=res.flags.overlap, stale=res.flags.stale,
                    underrun=res.flags.underrun, slot_late=any(r[0] == "slotLate" for r in res.log))
        have = dict(late=bool(fl & 1), overlap=bool(fl & 2), stale=bool(fl & 4), underrun=bool(fl & 8),
                    slot_late=bool(fl & 32))
        extra = dict(cmd_lost=bool(fl & 16), wave_lost=bool(fl & 64), unsupported=bool(fl & 128))
        ffv = bool(fl & (1 << 9))
        first_ok = (ffv == (res.first is not None))
        if res.first is not None and ffv:
            first_ok = (((fl >> 11) & 3) == ("late", "overlap", "stale", "underrun").index(res.first.kind)
                        and s[0x4C] == res.first.t + t0 and (s[0x44] & 0xFF) == res.first.blk)
            slotw = bool(fl & (1 << 10))
            first_ok = first_ok and slotw == any(r == ("slotLate", res.first.blk, res.first.t) for r in res.log)
        npass = sum(1 for _, w in sched if not (w >> 167) & 1)
        want_drop = bool(SLIM and npass)                # PASS = 0: today's word dropped and flagged
        npass = 0 if SLIM else npass
        npulse_ok = (s[0x64] == len(res.pulses) + npass and s[0x68] == len(sched)
                     and len(g["issue"]) == len(res.pulses) + npass)
        want_unsup = not ramps and any(e.frate or e.grate for e in res.pulses) or want_drop
        good = (bad == 0 and have == want and first_ok and npulse_ok and not extra["cmd_lost"]
                and not extra["wave_lost"] and extra["unsupported"] == want_unsup)
        print(f"{name}: {len(res.pulses)} pulses, {active} clocks with output; DAC words equal "
              f"{ok}/{nclk - lo} (offset {off}), samples differing {bad}; flags {have} "
              f"(emulator {want}), first fault {'agrees' if first_ok else 'DIFFERS'}, "
              f"counts {'agree' if npulse_ok else 'DIFFER'}, other {extra}: {'ok' if good else 'FAIL'}")
        gains = [e.gain for e in res.pulses if e.addr % 4 == 0]
        print(f"   slot-0 gain per iteration (emulator): {gains}")
        g["_off"] = off
        return good


def xing_commands(b, late):
    """[(tProc release time, word)]: slot write, start (arrival + cnotice), result bits, a
    second pass at a tProc time, a timed slot write for its third iteration at a tProc time
    (in time, or late), today's wave word."""
    S2 = 120                                   # second pass, tProc time
    T3 = S2 + 11                               # its third iteration: f(T3) - f(S2) is 15 or 16
    v6 = 0x0A3D70A4 | (0 << 32) | (2 << 64) | (10000 << 88) | (2 << 120)
    out = [(20, drv.cmd_slot(0, 20000)), (21, drv.cmd_start(b)), (23, drv.cmd_bits(0x3, 0x1)),
           (S2 - 50, drv.cmd_start_at(b, S2, tproc=True)),
           (T3 - (25 if late else 50), drv.cmd_slot_at(0, 9000, T3, tproc=True)),
           (200, v6)]
    return sorted(out)


def xing_check(work, gen_fw, t_off, env):
    """The real crossing at several t_clk phases; see the module docstring."""
    num, den = RATIO
    f = lambda T: drv.tproc_to_player(T, num, den)
    cases = {}
    vec = []
    for name, late in (("x_seq", False), ("x_late", True)):
        cfg, tb, b = program(late)
        cmds = xing_commands(b, late)
        cases[name] = (cfg, tb, b, cmds)
        vec += vectors(name, tb, cmds, env, 150)
    got = sim(os.path.join(work, "xing"), gen_fw, t_off, vec, xing=1, tphs=TPHS)
    fails, lat_arr, lat_start, lat_at, lat_pass = 0, set(), set(), set(), set()
    for ph in TPHS:
        for name, (cfg, tb, b, cmds) in cases.items():
            g = got[ph][name]
            player = [(t, w) for t, w in cmds if (w >> 167) & 1]
            if len(g["arr"]) != len(player):
                print(f"{name} TPH {ph}: {len(g['arr'])} arrivals for {len(player)} commands: FAIL")
                fails += 1
                continue
            sched, conv_ok = [], True
            for (tp, w), (ta, ct, tt) in zip(player, g["arr"]):
                sched.append((ta, w))
                op, idx = (w >> 164) & 7, (w >> 152) & 0xFFF
                T = ((w >> 32) & 0xFFFFFFFF) | (((w >> 64) & 0xFFFF) << 32)
                if idx & drv.TPROC_FLAG:
                    conv_ok &= (ct if op == drv.OP_START_AT else tt) == f(T)
                # the player's time at arrival against the release's tProc time, converted
                lat_arr.add(ta - t_off - f(tp))
            t0 = sched[0][0] - 10
            res = Player(tb).run(260, drv.cmd_inputs(sched, cfg, t0, RATIO))
            print(f"TPH {ph} ps, ", end="")
            counted = sched + [(0, w) for _, w in cmds if not (w >> 167) & 1]   # all words, for the counts
            ok = compare(name, cfg, res, t0, counted, g, env, t_off) and conv_ok
            if not conv_ok:
                print("   times converted by the RTL differ from tproc_to_player: FAIL")
            fails += not ok
            # latencies (simulation ps; cycles of aclk; the hardware's ns from the cycles)
            off = g["_off"]
            rel = dict(g["rel"])
            pulses = sorted(res.pulses, key=lambda e: e.t)
            p_start = pulses[0]                  # the first pass's first pulse (op start)
            ps_dac = g["dacps"][p_start.t + t0 + off]
            lat_start.add(round((ps_dac - rel[21]) / ACLK_PS, 2))
            p_at = [e for e in pulses if e.t + t0 >= f(120)][0]   # the second pass's first pulse
            ps_dac2 = g["dacps"][p_at.t + t0 + off]
            # tProc time 120 begins at the t_clk edge where t_abs becomes 120
            lat_at.add(round((ps_dac2 - (g["zero"] + 119 * TCLK_PS)) / ACLK_PS, 2))
            # today's wave word (released at 200): its first non-zero DAC word
            late_words = [k for k, v in g["dac"].items() if g["dacps"][k] > rel[200] and any(v)]
            if SLIM:
                fails += bool(late_words)                 # dropped: nothing may come out
                lat_pass.add(0)
            else:
                lat_pass.add(round((g["dacps"][min(late_words)] - rel[200]) / ACLK_PS, 2))
    print(f"arrival: player time at the player - T_OFF - ceil(39 T_release / 28): {sorted(lat_arr)} cycles")
    print(f"start: tProc port to the pulse's first DAC word: {sorted(lat_start)} aclk cycles "
          f"({min(lat_start) * 1.6693:.1f} - {max(lat_start) * 1.6693:.1f} ns at 599.04 MHz)")
    print(f"wave word passed (today's path): tProc port to its first DAC word: {sorted(lat_pass)} aclk cycles "
          f"({min(lat_pass) * 1.6693:.1f} - {max(lat_pass) * 1.6693:.1f} ns)")
    print(f"startAt (tProc time): first DAC word after its tProc time: {sorted(lat_at)} aclk cycles "
          f"({min(lat_at) * 1.6693:.1f} - {max(lat_at) * 1.6693:.1f} ns)")
    return fails


if __name__ == "__main__":
    sys.exit(main())
