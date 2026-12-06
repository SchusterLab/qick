"""Bit-exact check of q2_mtbl_top (band-limited multi-tone block) against mtbl_model.py, one xsim run
per configuration. Two constants are fitted per run segment: the push-to-output delay D and the
time origin T0 (both global); the baseband word (xbb) is compared too, at one fitted offset.

    python check_mtbl.py WORKDIR [CONFIG ...]      # configs below; default: all

Sections: isolated words (every outsel, hold and no hold, extreme gains, sets with every gain 0,
sets whose tones span the passband and sets with random frequencies), back-to-back bursts
(queued words, nsamp 1..4: the filter tail of one pulse runs into the next), a table rewrite
between runs, long words. Mutants (mutants.py) edit the RTL and run this check. Needs xsim.
"""
import os
import shutil
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import mtbl_model as bm  # noqa: E402

FW = os.path.normpath(os.path.join(HERE, "..", "..", "..", "firmware"))
CONFIGS = {"t3s4": dict(NT=3, NS=4, PI=0, PP=0), "t6s16": dict(NT=6, NS=16, PI=1, PP=1),
           "t1s1": dict(NT=1, NS=1, PI=0, PP=0)}
N = int(os.environ.get("MTBL_N", "8"))   # envelope words 2^N (12: 4096, the long readout envelope)
SOURCES_V = ["ip/axis_signal_gen_v6/src/synchronizer_n.vhd", "ip/axis_signal_gen_v6/src/data_writer.vhd"]
SOURCES_SV = ["ip/axis_sg_b_v1/src/cand_gen_pkg.sv", "ip/axis_sg_b_v1/src/cand_gen_core.sv",
              "qick2/hdl/q2_mtbl_coef.svh", "qick2/hdl/q2_hb2x.sv", "qick2/hdl/q2_mtbl_top.sv",
              "hdl/fifo_xpm.sv", "hdl/fifo_dc_axi_xpm.sv"]
BAND = int(0.4 * 2 ** 29)          # half the passband in frequency-word units (fb / 2 = 2^29 x 0.5)


def build_vectors(cfg, rng):
    NT, NS = cfg["NT"], cfg["NS"]
    env = rng.integers(-32768, 32768, size=(1 << N, 16, 2))
    env[3] = 32767
    env[4] = -32768
    env[5, :, 0] = 32767
    env[5, :, 1] = 0
    lines = []

    def table():
        t = bm.Table(NT, NS)
        for s in range(NS):
            kind = s % 4      # 0 spans the passband, 1 random frequencies, 2 every gain 0, 3 narrow
            f0 = int(rng.integers(0, 1 << 32))
            for k in range(NT):
                if kind == 1:
                    t.pinc[s][k] = int(rng.integers(0, 1 << 32))
                elif kind == 3:
                    t.pinc[s][k] = (f0 + int(rng.integers(-BAND // 8, BAND // 8))) & bm.M32
                else:
                    t.pinc[s][k] = (f0 + int(rng.integers(-BAND, BAND))) & bm.M32
                t.phase[s][k] = int(rng.integers(0, 1 << 32))
                if kind == 2:
                    t.gain[s][k] = 0
                elif kind == 3:
                    t.gain[s][k] = int(rng.integers(-32768 // NT, 32768 // NT))
                else:
                    t.gain[s][k] = int(rng.choice([32767, -32768, 0, int(rng.integers(-32768, 32768))]))
        t.gain[0][0] = 20000
        if NS == 1:
            t.gain[0] = [12000] * NT
        return t

    def write_table(t, sets=None):
        for base, vals in t.words(sets):
            lines.append(f"S {(1 << (N + 4)) + base:x} {len(vals)} " + " ".join(f"{v & 0xFFFFFFFF:x}" for v in vals))

    vals = [((int(env[w, j, 1]) & 0xFFFF) << 16) | (int(env[w, j, 0]) & 0xFFFF) for w in range(1 << N) for j in range(16)]
    lines.append(f"S 0 {len(vals)} " + " ".join(f"{v:x}" for v in vals))
    t = table()
    write_table(t)
    segs = []

    def word(s, **kw):
        w = dict(pinc=(int(rng.integers(0, 1 << 32)) & ~((1 << max(1, (NS - 1).bit_length())) - 1)) | s,
                 phase=int(rng.integers(0, 1 << 32)), addr=int(rng.integers(0, 1 << N)),
                 gain=int(rng.choice([32767, -32768, 0, int(rng.integers(-32768, 32768))])),
                 nsamp=int(rng.integers(1, 9)), outsel=int(rng.choice([0, 0, 0, 1, 2, 3])),
                 stdy=int(rng.integers(0, 2)), mode=0, phrst=0)
        if NS == 1:
            w["pinc"] = int(rng.integers(0, 1 << 32))
        w.update(kw)
        return w

    def segment(words_at, tab, ncyc):
        words_at = words_at + [(words_at[-1][0] + 200, word(0, outsel=3, nsamp=1, stdy=1))]
        lines.append("Z")
        for c, w in words_at:
            lines.append(f"W {c} {bm.word160(w):x}")
        lines.append(f"R {ncyc}")
        segs.append(dict(words=words_at, table=tab.copy()))

    def first():
        return word(0, gain=30000, outsel=1, nsamp=4, stdy=0)

    wa, c = [(10, first())], 120
    for i in range(40):
        wa.append((c, word(int(rng.integers(0, NS)))))
        c += 70
    segment(wa, t, 400)
    wa, c = [(10, first())], 120
    for b in range(10):
        for i in range(int(rng.integers(3, 9))):
            wa.append((c + i, word(int(rng.integers(0, NS)), nsamp=int(rng.integers(1, 5)))))
        c += 130
    segment(wa, t, 400)
    t2 = t.copy()
    sets = sorted(set(int(x) for x in rng.integers(0, NS, size=max(1, NS // 2))))
    for s in sets:
        for k in range(NT):
            t2.pinc[s][k] = int(rng.integers(0, 1 << 32))
            t2.phase[s][k] = int(rng.integers(0, 1 << 32))
            t2.gain[s][k] = int(rng.integers(-32768, 32768))
    t2.gain[0][0] = 20000
    write_table(t2, sets + ([0] if 0 not in sets else []))
    wa, c = [(10, first())], 120
    for s in list(range(NS)) * 2:
        wa.append((c, word(s)))
        c += 60
    segment(wa, t2, 400)
    wa, c = [(10, first())], 120
    for i in range(6):
        n = int(rng.integers(20, 120))
        wa.append((c, word(int(rng.integers(0, NS)), nsamp=n, addr=5 if i == 0 else int(rng.integers(0, 1 << N)))))
        c += n + 40
    segment(wa, t2, 300)
    return env, lines, segs


def run(name, cfg, work):
    d = os.path.join(work, name)
    os.makedirs(d, exist_ok=True)
    rng = np.random.default_rng(sum(name.encode()) * 7907)
    env, lines, segs = build_vectors(cfg, rng)
    open(os.path.join(d, "vec.txt"), "w").write("\n".join(lines) + "\n")
    src_root = os.environ.get("MTBL_SRC_ROOT", FW)
    sd = os.path.join(d, "src")
    os.makedirs(sd, exist_ok=True)
    for s in SOURCES_V + SOURCES_SV:
        shutil.copy(os.path.join(src_root if s.startswith("qick2/") else FW, s), sd)
    shutil.copy(os.path.join(HERE, "tb_mtbl.sv"), sd)
    vh = " ".join(os.path.join(sd, os.path.basename(s)) for s in SOURCES_V)
    sv = " ".join(os.path.join(sd, os.path.basename(s)) for s in SOURCES_SV if s.endswith(".sv"))
    gen = " ".join(f"-generic_top {k}={v}" for k, v in (("N", N), ("NT", cfg["NT"]), ("NS", cfg["NS"]),
                                                       ("PI", cfg["PI"]), ("PP", cfg["PP"])))
    script = (f"set -e; cd {d}; xvhdl {vh} > xvhdl.log 2>&1 || {{ grep ERROR xvhdl.log; exit 1; }}; "
              f"xvlog -sv -i {sd} {sv} {sd}/tb_mtbl.sv $XILINX_VIVADO/data/verilog/src/glbl.v > xvlog.log 2>&1 "
              f"|| {{ grep ERROR xvlog.log; exit 1; }}; xelab -debug off {gen} tb_mtbl glbl -L xpm -L unisims_ver "
              f"-s tb > xelab.log 2>&1 || {{ grep ERROR xelab.log; exit 1; }}; "
              f"xsim tb -R -testplusarg VEC=vec.txt -testplusarg OUT=out.txt > xsim.log 2>&1 || {{ tail xsim.log; exit 1; }}")
    r = subprocess.run(["/opt/xilinx/vivado-shell", "bash", "-c", script])
    if r.returncode:
        print(f"{name}: simulation failed")
        return False
    return compare(name, cfg, env, segs, os.path.join(d, "out.txt"))


def parse(path):
    segs, cur, par = [], None, None
    for line in open(path):
        f = line.split()
        if f[0] == "P":
            par = [int(x) for x in f[1:]]
            continue
        if f[0] == "Z":
            cur = []
            segs.append(cur)
            continue
        cur.append((int(f[0]), int(f[1]), int(f[2], 16), int(f[3], 16)))
    return par, segs


def lanes(v, n=16):
    return [((v >> (16 * j)) & 0xFFFF) - (65536 if (v >> (16 * j)) & 0x8000 else 0) for j in range(n)]


def fit(seg, env, K, row, c0, tcnt, lmax=200):
    w0 = seg["words"][0]
    for lz in range(lmax):
        if c0 - lz not in tcnt:
            continue
        T0 = tcnt[c0 - lz] // 16 - c0
        y = bm.expected([w0], seg["table"], c0 + 8, env, N, c0 - w0[0], T0)   # + 8: the interpolator looks ahead
        if list(y[c0]) == list(row):
            return T0, lz
    return None, None


def compare(name, cfg, env, segs, out):
    par, got = parse(out)
    ok = True
    ntot = bad = nonzero = 0
    for si, (seg, g) in enumerate(zip(segs, got)):
        K = max(c for c, _, _, _ in g) + 1
        tcnt = {c: t for c, t, _, _ in g}
        rt = np.zeros((K, 16), dtype=np.int64)
        xb = np.zeros((K, 4), dtype=np.int64)
        for c, _, m, x in g:
            rt[c] = lanes(m)
            xb[c] = lanes(x, 4)
        nz = np.nonzero((rt != 0).any(axis=1))[0]
        P0 = seg["words"][0][0]
        D = int(nz[0]) - P0
        T0, lz = fit(seg, env, K, rt[nz[0]], int(nz[0]), tcnt)
        y, pt = bm.expected(seg["words"], seg["table"], K, env, N, D, T0 or 0, parts=True)
        dm = int((y != rt).any(axis=1).sum())
        # baseband: model clock c is RTL xbb clock c - X for one X
        mb = np.stack([pt["xi"].reshape(K, 2)[:, 0], pt["xq"].reshape(K, 2)[:, 0],
                       pt["xi"].reshape(K, 2)[:, 1], pt["xq"].reshape(K, 2)[:, 1]], axis=1)
        best = None
        for X in range(0, 120):
            dd = int((mb[X:] != xb[:K - X]).any(axis=1).sum())
            if best is None or dd < best[1]:
                best = (X, dd)
        bad += dm
        ntot += K
        nonzero += int((rt != 0).any(axis=1).sum())
        if dm or T0 is None:
            ok = False
            idx = np.argwhere((y != rt).any(axis=1))
            if len(idx):
                c = int(idx[0][0])
                print(f"  {name} segment {si} clock {c}: rtl {list(rt[c])}\n    model {list(y[c])}")
        print(f"  {name} segment {si}: {len(seg['words'])} words, {K} clocks, D = {D}, T0 = {T0} (issue to "
              f"output {lz}), output words differing from the model: {dm}; baseband at offset {best[0]}: "
              f"{best[1]} differ")
    print(f"{name}: (DMAX, A_OFF, LX) = {tuple(par)}; {ntot} clocks ({nonzero} not zero), {bad} differ from "
          f"the model: {'ok' if ok else 'FAIL'}")
    return ok


if __name__ == "__main__":
    work = os.path.abspath(sys.argv[1])
    names = sys.argv[2:] or list(CONFIGS)
    res = [run(n, CONFIGS[n], work) for n in names]
    print("RESULT", "ok" if all(res) else "FAIL")
    sys.exit(0 if all(res) else 1)
