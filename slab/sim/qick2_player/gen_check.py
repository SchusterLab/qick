"""Step 3: the player's start records drive candidate B's datapath; compare DAC samples.

    python gen_check.py WORKDIR

Two cases, both replayed record for record against the emulator as in replay.py, and
the generator's output compared word for word:

* ``gen_seq``: back-to-back pulses on consecutive clocks with different frequencies and
  envelopes, a two-clock pulse, a virtual Z (frame increment 'before') and a pulse on the
  incremented frame, a pulse with a phase offset; the block repeats, so the frame
  increments accumulate. Whole clocks only (sub = 0, durations multiples of 16).
  Expected samples: the emulator's start records at sample resolution (sample n of a pulse
  has phase Ev.phase_at(n), envelope sample n) through numerics.cand_rtl_output, the bit
  model of candidate B. Must match exactly.
* ``gen_sub``: one pulse starting at a sub-clock offset (sub = 5) with a duration that is
  not a multiple of 16 (40). The generator plays whole clocks from the start clock, so the
  output differs from the sample-resolution expectation; the script counts the samples
  that differ (what the generator lacks, measured).

Chirps are not compared: candidate B has no frequency or gain ramp.
"""
import json
import os
import shutil
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(REPO, "slab", "sim", "qick2_generator"))
import numerics as gm  # noqa: E402
from examples import to_case, cfg_dict  # noqa: E402
from layout import Widths, case_vectors  # noqa: E402
from replay import parse_out, compare, RTL, VSH  # noqa: E402
from qick.qick2.player_emu import Cfg, Tables  # noqa: E402

L, NE = 16, 8
GEN_SRC = os.path.join(REPO, "firmware", "ip", "axis_sg_b_v1", "src")


def build():
    cfg = Cfg()
    Q = 1 << 30
    tb = Tables(cfg)
    fa, fb, fc, fd = 0x0A3D70A4, 0x147AE148, 0x051EB852, 0x2E147AE1
    p0 = tb.pulse(freq=fa, gain=20000, env=0, dur=16)
    p1 = tb.pulse(freq=fb, gain=15000, env=1, dur=16)
    p2 = tb.pulse(freq=fc, gain=25000, env=2, dur=32)
    p3 = tb.pulse(freq=fa, gain=20000, env=4, dur=16, frame=1, inc=Q, when="before")
    p4 = tb.pulse(freq=fa, gain=20000, env=4, dur=16, frame=1)
    p5 = tb.pulse(freq=fd, phase=0x40000000, gain=12000, env=5, dur=48)
    tb.block([(p0, 0), (p1, 1), (p2, 2), (p3, 4), (p4, 5), (p5, 8)], length=12, reps=2)
    from qick.qick2.player_emu import Inp, Cmd
    seq = to_case("gen_seq", tb, {6: Inp(cmds=[Cmd.start(0)])}, 44 + cfg.cnotice)
    tb2 = Tables(cfg)
    p6 = tb2.pulse(freq=fb, gain=20000, env=8, dur=40)
    tb2.block([(p6, 0, 5)], length=4)
    sub = to_case("gen_sub", tb2, {6: Inp(cmds=[Cmd.start(0)])}, 24 + cfg.cnotice)
    for c in (seq, sub):
        c["cfg"] = cfg_dict(cfg)
    return cfg, [seq, sub]


def expected_samples(cfg, case, env, nclk):
    """Sample-resolution expectation: emulator records x candidate B's bit model."""
    out = np.zeros(nclk * L, dtype=np.int64)
    for r in case["expect"]["log"]:
        if r[0] != "pulse":
            continue
        e = r[1]
        for n in range(e["dur"]):
            s = e["tAbs"] + n
            th = (e["phase"] + e["freq"] * n) % (1 << 32)      # Ev.phase_at with no ramp
            w, j = e["env"] + n // L, n % L
            out[s] = gm.cand_rtl_output(np.array([th]), env[w, j, 0], env[w, j, 1], e["gain"])[0]
    return out.reshape(nclk, L)


def main():
    work = os.path.abspath(sys.argv[1])
    os.makedirs(work, exist_ok=True)
    cfg, cases = build()
    rng = np.random.default_rng(3)
    env = rng.integers(-23170, 23171, (1 << NE, L, 2), dtype=np.int64)
    with open(os.path.join(work, "env.hex"), "w") as f:
        for a in range(1 << NE):
            w = 0
            for j in range(L):
                w |= ((int(env[a, j, 1]) & 0xffff) << (32 * j + 16)) | ((int(env[a, j, 0]) & 0xffff) << (32 * j))
            f.write(f"{w:0{L*8}x}\n")
    W = Widths(spc=16, pw=32, rf=16, gw=16, sw=32)
    with open(os.path.join(work, "vec.txt"), "w") as f:
        for c in cases:
            f.write("\n".join(case_vectors(c, W, cfg.nSlots, cfg.nLevels, cfg.nFrames)) + "\n")
    for fn in (RTL, os.path.join(HERE, "tb_replay.sv"), os.path.join(GEN_SRC, "cand_gen_pkg.sv"),
               os.path.join(GEN_SRC, "cand_gen_core.sv")):
        shutil.copy(fn, work)
    script = (f"set -e; cd {work}; "
              "xvlog -sv -d GEN -d GEN_ANY cand_gen_pkg.sv cand_gen_core.sv qick2_player.sv tb_replay.sv > xvlog.log 2>&1 "
              "|| { grep ERROR xvlog.log; exit 1; }; "
              "xelab -debug off tb_replay -s gen > xelab.log 2>&1 || { grep ERROR xelab.log; exit 1; }; "
              "xsim gen -R -testplusarg VEC=vec.txt -testplusarg OUT=out.txt -testplusarg DAC=dac.txt "
              "-testplusarg ENV=env.hex > xsim.log 2>&1 || { tail xsim.log; exit 1; }")
    with open(os.path.join(work, "sim.sh"), "w") as f:
        f.write(script + "\n")
    subprocess.run(["nice", "-n", "15", VSH, "bash", os.path.join(work, "sim.sh")], check=True)

    got = parse_out(os.path.join(work, "out.txt"))
    for c in cases:
        err = compare(c, got.get(c["name"]))
        print(f"{c['name']}: records {'match' if err is None else 'DIFFER: ' + err}")
    # DAC words, split per case (time restarts at 0)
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
    res = {}
    for c, dac in zip(cases, runs):
        nclk = c["ncycles"] + 8
        exp = expected_samples(cfg, c, env, nclk)
        best = None
        for lat in range(10, 80):
            g = np.array([dac.get(k + lat, [0] * L) for k in range(nclk)], dtype=np.int64)
            g = np.where(g >= 32768, g - 65536, g)
            ok = int((g == exp).all(axis=1).sum())
            nz = int((g != 0).any(axis=1).sum())
            if best is None or ok > best[0] or (ok == best[0] and nz > best[3]):
                best = (ok, lat, g, nz)
        ok, lat, g, _ = best
        bad = int((g != exp).sum())
        active = int((exp != 0).any(axis=1).sum())
        print(f"{c['name']}: {nclk} clocks ({active} with a pulse), offset {lat} cycles from the "
              f"control stage to the DAC word; words equal {ok}/{nclk}; samples differing {bad} "
              f"of {nclk * L}; max |diff| {int(np.abs(g - exp).max())}")
        res[c["name"]] = dict(lat=lat, words_equal=ok, nclk=nclk, samples_differing=bad)
    json.dump(res, open(os.path.join(work, "gen_result.json"), "w"))
    return 0 if res["gen_seq"]["samples_differing"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
