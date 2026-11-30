"""The lab head's rule for the phase after a chirp, stated literally and checked bit-exact:
"the phase should be what the phase would have been if the starting frequency had been
running the whole time, i.e. sin(w0 (t - t0))".

    python chirp_check.py WORKDIR GEN_ROOT

GEN_ROOT: a tree of lab/qick2-generator (``git archive origin/lab/qick2-generator
firmware/ip/axis_sg_b_v1 slab/sim/qick2_generator``): its cand_gen_core with
sample-resolution starts and ramps (SR = 1, RAMPS = 1) and its bit model gen_model.py.

Program (one block, started at model cycle 0, frame 0, flat envelope):
  a pulse at w0 (clock 0, 64 samples); a chirp w0 -> w1 (clock 6, 165 samples, so it ends
  inside a clock); a later pulse at w0 (clock 20, 64 samples); a later pulse at w1
  (clock 26, 32 samples).
Reference: one uninterrupted pulse at w0 from clock 0 to the end, same frame and phase.
Each ramp end (coherent, toFrame, toFrameStart) is one case.

Checks:
  1. the player RTL's records equal the emulator's (as replay.py);
  2. the generator's DAC words equal gen_model's expectation from the emulator's records,
     for every case and the reference (bit-exact);
  3. his sentence: the later w0 pulse's samples equal the reference's samples in the same
     window, in the bit model and in the RTL output;
  4. the chirp's first sample has the reference's phase (w0 x t_abs + frame + phase), and
     during the chirp the phase leads the reference by frate tri(n) / R (n samples in).
"""
import os
import shutil
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from examples import to_case, cfg_dict  # noqa: E402
from layout import Widths, case_vectors  # noqa: E402
from replay import parse_out, compare, RTL, VSH  # noqa: E402
from qick.qick2.player_emu import Cfg, Tables, Inp, Cmd  # noqa: E402

L, NE = 16, 8
W0 = 0x0A3D70A4                 # 0.04 of the sample rate
FRATE = 0x0014_0000_1235        # per sample, 16 fractional bits: about 0.05 sweep over the chirp
CH_AT, CH_DUR, P2_AT, P3_AT, END = 6, 165, 20, 26, 30
AMP = 30000


def build(cfg):
    w1 = (W0 + (FRATE * CH_DUR >> cfg.rf)) % cfg.mask      # the chirp's final frequency
    cases = []
    for re in ("coherent", "toFrame", "toFrameStart"):
        tb = Tables(cfg)
        p0 = tb.pulse(freq=W0, gain=20000, env=0, dur=64)
        ch = tb.pulse(freq=W0, gain=20000, env=0, dur=CH_DUR, frate=FRATE, rampEnd=re)
        p2 = tb.pulse(freq=W0, gain=20000, env=0, dur=64)
        p3 = tb.pulse(freq=w1, gain=20000, env=0, dur=32)
        tb.block([(p0, 0), (ch, CH_AT), (p2, P2_AT), (p3, P3_AT)], length=END)
        cases.append(to_case(f"chirp_{re}", tb, {0: Inp(cmds=[Cmd.start(0)])}, cfg.cnotice + END + 8))
    tb = Tables(cfg)
    r = tb.pulse(freq=W0, gain=20000, env=0, dur=END * L)
    tb.block([(r, 0)], length=END)
    cases.append(to_case("chirp_reference", tb, {0: Inp(cmds=[Cmd.start(0)])}, cfg.cnotice + END + 8))
    for c in cases:
        c["cfg"] = cfg_dict(cfg)
    return cases, w1


def pulses_of(case):
    return [r[1] for r in case["expect"]["log"] if r[0] == "pulse"]


def gm_pulses(case, M32):
    out = []
    for e in pulses_of(case):
        k, sub = divmod(e["tAbs"], L)
        out.append((k, sub, dict(pinc=e["freq"], phase=(e["frame"] + e["ph0"]) & M32, gain=e["gain"],
                                 grate=e["grate"] & M32, frate=e["frate"], dc=0, addr=e["env"],
                                 dur=e["dur"], outsel=0, hold=0, toframe=0)))
    return out


def main():
    work = os.path.abspath(sys.argv[1])
    root = os.path.abspath(sys.argv[2])
    sys.path.insert(0, os.path.join(root, "slab", "sim", "qick2_generator"))
    import gen_model as gm
    os.makedirs(work, exist_ok=True)
    cfg = Cfg()
    cases, w1 = build(cfg)
    M32 = (1 << 32) - 1
    env = np.zeros((1 << NE, L, 2), dtype=np.int64)
    env[:, :, 0] = AMP                                     # flat: I = AMP, Q = 0
    with open(os.path.join(work, "env.hex"), "w") as f:
        for a in range(1 << NE):
            w = 0
            for j in range(L):
                w |= (int(env[a, j, 0]) & 0xffff) << (32 * j)
            f.write(f"{w:0{L * 8}x}\n")
    nclk = cfg.cnotice + END + 16
    gcfg = dict(SR=1, RAMPS=1)
    exp = {c["name"]: gm.expected(gm_pulses(c, M32), nclk, env, NE, gcfg)[0] for c in cases}
    ref = exp["chirp_reference"].reshape(-1)
    fails = 0

    print(f"w0 = {W0:#010x}, chirp frate {FRATE:#x} per sample (16 fractional bits), {CH_DUR} samples, "
          f"w1 = {w1:#010x}")
    # --- the bit model: his sentence, and the chirp's phase against w0 x t_abs
    for c in cases[:3]:
        ps = pulses_of(c)
        p0, ch, p2, p3 = ps
        y = exp[c["name"]].reshape(-1)
        s2 = slice(p2["tAbs"], p2["tAbs"] + p2["dur"])
        same = bool((y[s2] == ref[s2]).all())
        nd = int((y[s2] != ref[s2]).sum())
        rph = (W0 * p2["tAbs"] + p0["frame"] + p0["ph0"]) & M32       # the reference's phase there
        dph = (p2["phase"] - rph) & M32
        print(f"{c['name']}: frame after the chirp {p2['frame']:#010x} (q = {ch['q']:#x}); later w0 pulse: "
              f"start phase - w0 x t_abs phase = {dph:#010x}; samples equal to the uninterrupted w0 tone: "
              f"{'all' if same else f'no, {nd} of {p2["dur"]} differ'}")
        if c["name"] == "chirp_coherent" and not same:
            fails += 1
        # the chirp itself
        first = (gm.phase_at(dict(pinc=ch["freq"], phase=(ch["frame"] + ch["ph0"]) & M32, frate=ch["frate"]),
                             ch["tAbs"], 0) - (W0 * ch["tAbs"] + p0["frame"] + p0["ph0"])) & M32
        lead = [((gm.phase_at(dict(pinc=ch["freq"], phase=(ch["frame"] + ch["ph0"]) & M32, frate=ch["frate"]),
                              ch["tAbs"] + n, n) - (W0 * (ch["tAbs"] + n) + p0["frame"] + p0["ph0"])) & M32)
                for n in range(ch["dur"])]
        want = [((FRATE * (n * (n - 1) // 2)) & ((1 << 48) - 1)) >> 16 for n in range(ch["dur"])]
        sc = slice(ch["tAbs"], ch["tAbs"] + 1)
        print(f"   chirp: first-sample phase - w0 x t_abs phase = {first:#x}; first sample equal to the "
              f"reference's: {bool((y[sc] == ref[sc]).all())}; phase lead during the chirp = "
              f"floor(frate tri(n) / R) for all {ch['dur']} samples: {lead == want}")
        if first != 0 or lead != want:
            fails += 1

    # --- through the player RTL and the generator core
    W = Widths(spc=16, pw=32, rf=16, gw=16, sw=32)
    with open(os.path.join(work, "vec.txt"), "w") as f:
        for c in cases:
            f.write("\n".join(case_vectors(c, W, cfg.nSlots, cfg.nLevels, cfg.nFrames)) + "\n")
    gsrc = os.path.join(root, "firmware", "ip", "axis_sg_b_v1", "src")
    for fn in (RTL, os.path.join(HERE, "tb_replay.sv"), os.path.join(gsrc, "cand_gen_pkg.sv"),
               os.path.join(gsrc, "cand_gen_core.sv")):
        shutil.copy(fn, work)
    script = (f"set -e; cd {work}; "
              "xvlog -sv -d GENR -d GEN_ANY cand_gen_pkg.sv cand_gen_core.sv qick2_player.sv tb_replay.sv "
              "> xvlog.log 2>&1 || { grep ERROR xvlog.log; exit 1; }; "
              "xelab -debug off tb_replay -s genr > xelab.log 2>&1 || { grep ERROR xelab.log; exit 1; }; "
              "xsim genr -R -testplusarg VEC=vec.txt -testplusarg OUT=out.txt -testplusarg DAC=dac.txt "
              "-testplusarg ENV=env.hex > xsim.log 2>&1 || { tail xsim.log; exit 1; }")
    with open(os.path.join(work, "sim.sh"), "w") as f:
        f.write(script + "\n")
    subprocess.run(["nice", "-n", "15", VSH, "bash", os.path.join(work, "sim.sh")], check=True)
    got = parse_out(os.path.join(work, "out.txt"))
    for c in cases:
        err = compare(c, got.get(c["name"]))
        print(f"{c['name']}: RTL records {'match the emulator' if err is None else 'DIFFER: ' + err}")
        fails += err is not None
    runs, cur, last = [], None, None
    for line in open(os.path.join(work, "dac.txt")):
        t, h = line.split()
        t = int(t)
        if last is None or t < last:
            cur = {}
            runs.append(cur)
        last = t
        if "x" in h or "z" in h:
            continue
        w = int(h, 16)
        cur[t] = [((w >> (16 * j)) & 0xffff) for j in range(L)]
    rtl = {}
    for c, dac in zip(cases, runs):
        e = exp[c["name"]]
        best = None
        for lat in range(0, 80):
            g = np.array([dac.get(k + lat, [0] * L) for k in range(nclk)], dtype=np.int64)
            g = np.where(g >= 32768, g - 65536, g)
            ok = int((g == e).all(axis=1).sum())
            if best is None or ok > best[0]:
                best = (ok, lat, g)
        ok, lat, g = best
        rtl[c["name"]] = g.reshape(-1)
        nz = int((e != 0).any(axis=1).sum())
        print(f"{c['name']}: generator DAC words equal to the bit model {ok}/{nclk} ({nz} with output; "
              f"latency {lat}), samples differing {int((g != e).sum())}")
        fails += ok != nclk
    rref = rtl["chirp_reference"]
    for c in cases[:3]:
        p2 = pulses_of(c)[2]
        s2 = slice(p2["tAbs"], p2["tAbs"] + p2["dur"])
        nd = int((rtl[c["name"]][s2] != rref[s2]).sum())
        print(f"{c['name']}: RTL + generator, later w0 pulse vs the uninterrupted w0 tone (RTL): "
              f"{'identical' if nd == 0 else f'{nd} of {p2["dur"]} samples differ'}")
        if c["name"] == "chirp_coherent" and nd:
            fails += 1
    print("FAIL" if fails else "ok")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
