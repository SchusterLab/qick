"""axis_mt_v1 (the wrapper) in xsim against mt_model.py: registers written and read back
through AXI-Lite, COMMIT, INFO, the sticky CLIP flag and its clear, and wave words played
by v6's rules (back to back, phrst, nsamp, periodic replay of the last word).

Usage: check_axis_mt.py WORKDIR
"""
import os, sys, subprocess, shutil
import numpy as np

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import mt_model as mm                       # noqa: E402
import check_mt as cm                       # noqa: E402

fw = os.path.normpath(f"{here}/../../../firmware")
SRC = [f"{fw}/ip/axis_sg_b_v1/src/cand_gen_pkg.sv", f"{fw}/ip/axis_sg_b_v1/src/cand_gen_core.sv",
       f"{fw}/ip/qick2_mtone_v1/src/mt_core.sv", f"{fw}/ip/qick2_mtone_v1/src/axis_mt_v1.sv",
       f"{fw}/hdl/fifo_xpm.sv", f"{here}/tb_axis_mt.sv"]
NT, NS, K = 6, 4, 1200
M32 = (1 << 32) - 1


def word(mask, phase, gain, nclk, periodic=0, phrst=0):
    return (mask | phase << 32 | (gain & 0xFFFF) << 96 | (nclk & 0xFFFF) << 128 |
            periodic << 146 | phrst << 148)


def main(work):
    rng = np.random.default_rng(11)
    tones, rise, fall, env = cm.make_config("edges", NT, NS, rng)
    tones[0]["gain"] = 32767; tones[1]["gain"] = 32767          # loud enough to clip with G = 32767
    regs = [(0x00C, env["etop"] & 0xFFFF)]
    for k, tn in enumerate(tones):
        regs += [(0x40 + 16 * k, tn["f"]), (0x44 + 16 * k, tn["phase"]), (0x48 + 16 * k, tn["gain"] & 0xFFFF)]
    for s, sg in enumerate(rise + fall):
        regs += [(0x100 + 16 * s, (sg["len"] << 16) | (sg["gain"] & 0xFFFF)),
                 (0x104 + 16 * s, sg["grate"] & M32), (0x108 + 16 * s, sg["gacc"])]
    W = [(0b111111, 0x12345678, 20000, 30, 0, 1), (0b000101, 0x40000000, -15000, 20, 0, 0),
         (0b110000, 0, 32767, 3, 0, 0), (0b000011, 0x9ABCDEF0, 32767, 40, 0, 0),
         (0b101010, 0x0F0F0F0F, 25000, 25, 1, 0)]
    d = f"{work}/axis_mt"; os.makedirs(d, exist_ok=True)
    for p in SRC:
        shutil.copy(p, d)
    with open(f"{d}/regs.hex", "w") as f:
        for a, v in regs:
            f.write(f"{a:08x}\n{v:08x}\n")
        f.write("ffffffff\n00000000\n")
    with open(f"{d}/words.hex", "w") as f:
        for w in W:
            f.write(f"{word(*w):040x}\n")
    cmd = (f"cd {d} && xvlog -sv {' '.join(os.path.basename(p) for p in SRC)} > xvlog.log 2>&1 && "
           f"xelab -debug off -L xpm -generic_top NT={NT} -generic_top NS={NS} -generic_top NW={len(W)} "
           f"-generic_top K={K} tb_axis_mt glbl -s tb > xelab.log 2>&1 && xsim tb -R > xsim.log 2>&1")
    shutil.copy("/opt/xilinx/Vivado/2024.1/data/verilog/src/glbl.v", d) if os.path.exists(
        "/opt/xilinx/Vivado/2024.1/data/verilog/src/glbl.v") else None
    cmd = cmd.replace("xvlog -sv ", "xvlog glbl.v > xvlog0.log 2>&1 && xvlog -sv ")
    r = subprocess.run(["nice", "-n", "15", cm.VSH, "bash", "-c", cmd])
    if r.returncode:
        print("simulator failed, see", d); return False
    # expected: pulses from clock 0, back to back; the last word repeats (periodic)
    pulses, c = [], 0
    for mask, ph, g, n, per, _ in W:
        pulses.append((c, n, mask, g, ph)); c += n
    while c < K:
        mask, ph, g, n, per, _ = W[-1]
        pulses.append((c, n, mask, g, ph)); c += n
    t = (16 * np.arange(K)) & M32
    exp, eclip = mm.expected(pulses, K, t, tones, env)
    rows = [l.split() for l in open(f"{d}/out.txt")]
    rows = [[v.replace("x", "0") for v in w] for w in rows]
    got = np.array([[int(w[2][64 - 4 * (j + 1):64 - 4 * j], 16) for j in range(16)] for w in rows], dtype=np.int64)
    got = np.where(got >= 32768, got - 65536, got)
    gclip = np.array([int(w[0]) for w in rows], dtype=bool)
    fg = next(i for i in range(len(got)) if got[i].any()); fe = next(i for i in range(K) if exp[i].any())
    off = fg - fe
    n = len(got) - off
    same = np.array_equal(got[off:], exp[:n]); samec = np.array_equal(gclip[off:], eclip[:n])
    ax = {}
    rb_ok = True
    for l in open(f"{d}/axi.txt"):
        p = l.split()
        if p[0] == "R":
            a = int(p[1], 16); v = int(p[2], 16)
            want = dict(regs)[a]
            rb_ok &= (v == want)
        else:
            ax[p[0]] = int(p[1], 16)
    print(f"[axis_mt] words matching {int(np.sum((got[off:] == exp[:n]).all(axis=1)))}/{n} "
          f"({'bit-exact' if same else 'MISMATCH'}); clip per word {'matches' if samec else 'DIFFERS'} "
          f"({int(eclip[:n].sum())} clipped words)")
    print(f"  register read-back {'equal' if rb_ok else 'DIFFERS'} ({len(regs)} registers); INFO {ax['INFO']:08x} "
          f"(expected {0x4D310000 | NS << 8 | NT:08x}); STATUS after COMMIT {ax['STATUS_AFTER_COMMIT']:x}, "
          f"settled {ax['STATUS_SETTLED']:x}; CLIP sticky at the end {ax['STATUS_END'] >> 1 & 1}, after clear "
          f"{ax['STATUS_CLEARED'] >> 1 & 1}")
    ok = (same and samec and rb_ok and ax["INFO"] == (0x4D310000 | NS << 8 | NT) and ax["STATUS_SETTLED"] & 1 == 0
          and (ax["STATUS_END"] >> 1 & 1) == int(eclip.any()) and (ax["STATUS_CLEARED"] >> 1 & 1) == 0)
    print("WRAPPER OK" if ok else "WRAPPER MISMATCH")
    return ok


if __name__ == "__main__":
    main(sys.argv[1])
