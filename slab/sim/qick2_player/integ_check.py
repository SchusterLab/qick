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
P_OUT = 15                   # qick2_player: FSD + 1
PLAYER = os.path.join(REPO, "firmware", "ip", "qick2_player_v1", "src")


def program(late):
    cfg = drv.default_cfg()
    Q = 1 << 30
    fa, fb, fd = 0x0A3D70A4, 0x147AE148, 0x2E147AE1
    tb, b = drv.compile_pulses([
        dict(t=0, freq=fa, gain=Slot(0), env=0, dur=16),
        dict(t=1, freq=fb, gain=15000, env=1, dur=32),
        dict(t=3, freq=fa, gain=20000, env=4, dur=16, frame=1, inc=Q, when="before"),
        dict(t=4, freq=fd, phase=0x40000000, gain=12000, env=5, dur=48),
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


def expected(cfg, res, t0, env, nclk):
    exp = np.zeros((nclk, L), dtype=np.int64)
    for e in res.pulses:
        for n in range(e.dur):
            s = (e.t + t0) * L + e.sub + n
            th = (e.phase + e.freq * L * t0 + e.freq * n) % (1 << 32)
            w, j = e.env + n // L, n % L
            exp[s // L, s % L] = gm.cand_rtl_output(np.array([th]), env[w, j, 0], env[w, j, 1], e.gain)[0]
    return exp


def parse(path):
    cases, cur = {}, None
    for line in open(path):
        f = line.split()
        if f[0] == "case":
            cur = cases.setdefault(f[1], {"dac": {}, "push": [], "issue": [], "snap": {}})
        elif f[0] == "dac":
            if "x" in f[2] or "z" in f[2]:
                continue
            w = int(f[2], 16)
            cur["dac"][int(f[1])] = [((w >> (16 * j)) & 0xffff) for j in range(L)]
        elif f[0] == "push":
            cur["push"].append((int(f[1]), int(f[2])))
        elif f[0] == "issue":
            cur["issue"].append((int(f[1]), int(f[2])))
        elif f[0] == "snap":
            cur["snap"][int(f[1])] = int(f[2])
    return cases


def sim(work, gen_fw, t_off, vec):
    os.makedirs(work, exist_ok=True)
    with open(os.path.join(work, "vec.txt"), "w") as f:
        f.write("\n".join(vec) + "\n")
    srcs = [os.path.join(PLAYER, "qick2_player.sv"), os.path.join(PLAYER, "qick2_player_axi.sv"),
            os.path.join(HERE, "tb_integ.sv")]
    gsv = [os.path.join(gen_fw, "ip", "axis_sg_b_v1", "src", f) for f in ("cand_gen_pkg.sv", "cand_gen_core.sv", "sg_b_top.sv")]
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
              f"xelab -debug off tb_integ glbl -L xpm -L unisims_ver -generic_top T_OFF={t_off} -s integ "
              "> xelab.log 2>&1 || { grep ERROR xelab.log; exit 1; }; "
              "xsim integ -R -testplusarg VEC=vec.txt -testplusarg OUT=out.txt > xsim.log 2>&1 || { tail xsim.log; exit 1; }")
    with open(os.path.join(work, "sim.sh"), "w") as f:
        f.write(script + "\n")
    subprocess.run(["nice", "-n", "15", VSH, "bash", os.path.join(work, "sim.sh")], check=True)
    return parse(os.path.join(work, "out.txt"))


def main():
    work = os.path.abspath(sys.argv[1])
    gen_fw = os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 else os.path.join(REPO, "firmware")
    rng = np.random.default_rng(3)
    env = rng.integers(-23170, 23171, (NENV + 4, L, 2), dtype=np.int64)
    env[NENV:] = 0

    def build(t_off):
        vec, runs = [], {}
        for name, late in (("integ_seq", False), ("integ_late", True)):
            cfg, tb, b = program(late)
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
        g = got[name]
        assert all(tc // L == tnow - 1 - P_OUT for (_, tnow), (_, tc) in list(zip(g["push"], g["issue"]))[:len(res.pulses)])
        nclk = max(e.t + t0 for e in res.pulses) + 8
        exp = expected(cfg, res, t0, env, nclk)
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
        npulse_ok = (s[0x64] == len(res.pulses) + npass and s[0x68] == len(sched)
                     and len(g["issue"]) == len(res.pulses) + npass)
        good = bad == 0 and have == want and first_ok and npulse_ok and not any(extra.values())
        fails += not good
        print(f"{name}: {len(res.pulses)} pulses, {active} clocks with output; DAC words equal "
              f"{ok}/{nclk - lo} (offset {off}), samples differing {bad}; flags {have} "
              f"(emulator {want}), first fault {'agrees' if first_ok else 'DIFFERS'}, "
              f"counts {'agree' if npulse_ok else 'DIFFER'}, other {extra}: {'ok' if good else 'FAIL'}")
        gains = [e.gain for e in res.pulses if e.addr % 4 == 0][:3]
        print(f"   slot-0 gain per iteration (emulator): {gains}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
