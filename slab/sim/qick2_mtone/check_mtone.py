"""Bit-exact check of q2_mtone_top (multi-tone block) two ways, in one xsim run per configuration:

  ref    every tone's output, every clock, equals axis_sg_b_v1's generator core (sg_b_top with
         EXTRA_LAT = 4) given the same word with the tone's frequency, phase and gain put in
         (the stated equivalence; latency and carrier phase included);
  model  every tone's output equals mtone_model.py (gen_model.py's sample rules per tone, the
         v6 issue rule, the set lookup and the gain product), with two constants fitted per run
         segment: the push-to-output delay D and the time origin Z (both global).

    python check_mtone.py WORKDIR [CONFIG ...]      # configs below; default: all

Sections: isolated words (every outsel, hold and no hold, extreme gains, the set index in the low
bits of pinc with random high bits), back-to-back bursts (queued words, nsamp 1..4), a table
rewrite between runs (the next word that selects a rewritten set plays the new values), long
words. Mutants (mutants.py) edit the RTL and run this check. Needs xsim (/opt/xilinx/vivado-shell).
"""
import os
import shutil
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import mtone_model as mm  # noqa: E402

FW = os.path.normpath(os.path.join(HERE, "..", "..", "..", "firmware"))
CONFIGS = {"t3s4": dict(NT=3, NS=4, HALF=0), "t6s16": dict(NT=6, NS=16, HALF=0),
           "t1s1": dict(NT=1, NS=1, HALF=0), "t2half": dict(NT=2, NS=2, HALF=1)}
N = 8
SOURCES_V = ["ip/axis_signal_gen_v6/src/synchronizer_n.vhd", "ip/axis_signal_gen_v6/src/data_writer.vhd"]
SOURCES_SV = ["ip/axis_sg_b_v1/src/cand_gen_pkg.sv", "ip/axis_sg_b_v1/src/cand_gen_core.sv",
              "ip/axis_sg_b_v1/src/sg_b_envmem.sv", "ip/axis_sg_b_v1/src/sg_b_top.sv", "qick2/hdl/q2_mtone_top.sv",
              "hdl/fifo_xpm.sv", "hdl/fifo_dc_axi_xpm.sv"]    # the FIFOs have no timescale: after one that has


def build_vectors(cfg, rng):
    NT, NS = cfg["NT"], cfg["NS"]
    env = rng.integers(-32768, 32768, size=(1 << N, 16, 2))
    env[3] = 32767
    env[4] = -32768
    tabs = []
    lines = []

    def table():
        t = mm.Table(NT, NS)
        for s in range(NS):
            for k in range(NT):
                t.pinc[s][k] = int(rng.integers(0, 1 << 32))
                t.phase[s][k] = int(rng.integers(0, 1 << 32))
                t.gain[s][k] = int(rng.choice([32767, -32768, 0, int(rng.integers(-32768, 32768))]))
        t.gain[0][0] = 20000
        return t

    def write_table(t, sets=None):
        ws = t.words(sets)
        for base, vals in ws:
            lines.append(f"S {(1 << (N + 4)) + base:x} {len(vals)} " + " ".join(f"{v & 0xFFFFFFFF:x}" for v in vals))

    # envelope (every sample, 16 per word)
    vals = [((int(env[w, j, 1]) & 0xFFFF) << 16) | (int(env[w, j, 0]) & 0xFFFF) for w in range(1 << N) for j in range(16)]
    lines.append(f"S 0 {len(vals)} " + " ".join(f"{v:x}" for v in vals))
    if os.environ.get("MTONE_ENV_TWICE"):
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
        # end with a word that does not hold, so the next segment starts from idle 0
        words_at = words_at + [(words_at[-1][0] + 200, word(0, outsel=3, nsamp=1, stdy=1))]
        lines.append("Z")
        for c, w in words_at:
            refs = [mm.word160(mm.tone_word(w, tab, k)) for k in range(NT)]
            lines.append(f"W {c} {mm.word160(w):x} " + " ".join(f"{r:x}" for r in refs))
        lines.append(f"R {ncyc}")
        segs.append(dict(words=words_at, table=tab.copy()))

    def first():
        return word(0, gain=30000, outsel=1, nsamp=4, stdy=0)

    # isolated words
    wa, c = [(10, first())], 80
    for i in range(40):
        wa.append((c, word(int(rng.integers(0, NS)))))
        c += 60
    segment(wa, t, 400)
    # bursts: words pushed on consecutive cycles (queued)
    wa, c = [(10, first())], 80
    for b in range(10):
        for i in range(int(rng.integers(3, 9))):
            wa.append((c + i, word(int(rng.integers(0, NS)), nsamp=int(rng.integers(1, 5)))))
        c += 120
    segment(wa, t, 400)
    # rewrite part of the table, then play every set
    t2 = t.copy()
    sets = sorted(set(int(x) for x in rng.integers(0, NS, size=max(1, NS // 2))))
    for s in sets:
        for k in range(NT):
            t2.pinc[s][k] = int(rng.integers(0, 1 << 32))
            t2.phase[s][k] = int(rng.integers(0, 1 << 32))
            t2.gain[s][k] = int(rng.integers(-32768, 32768))
    t2.gain[0][0] = 20000
    write_table(t2, sets + ([0] if 0 not in sets else []))
    wa, c = [(10, first())], 80
    for s in list(range(NS)) * 2:
        wa.append((c, word(s)))
        c += 50
    segment(wa, t2, 400)
    # long words
    wa, c = [(10, first())], 80
    for i in range(6):
        n = int(rng.integers(20, 120))
        wa.append((c, word(int(rng.integers(0, NS)), nsamp=n)))
        c += n + 30
    segment(wa, t2, 300)
    return env, lines, segs


def run(name, cfg, work):
    d = os.path.join(work, name)
    os.makedirs(d, exist_ok=True)
    rng = np.random.default_rng(sum(name.encode()) * 7919)
    env, lines, segs = build_vectors(cfg, rng)
    open(os.path.join(d, "vec.txt"), "w").write("\n".join(lines) + "\n")
    # the simulator's container sees only the work area: copy the sources there
    src_root = os.environ.get("MTONE_SRC_ROOT", FW)      # mutants: the edited q2_mtone_top.sv
    sd = os.path.join(d, "src")
    os.makedirs(sd, exist_ok=True)
    for s in SOURCES_V + SOURCES_SV:
        shutil.copy(os.path.join(src_root if s.startswith("qick2/") else FW, s), sd)
    shutil.copy(os.path.join(HERE, "tb_mtone.sv"), sd)
    vh = " ".join(os.path.join(sd, os.path.basename(s)) for s in SOURCES_V)
    sv = " ".join(os.path.join(sd, os.path.basename(s)) for s in SOURCES_SV)
    gen = " ".join(f"-generic_top {k}={v}" for k, v in (("N", N), ("NT", cfg["NT"]), ("NS", cfg["NS"]),
                                                       ("HALF", cfg["HALF"])))
    script = (f"set -e; cd {d}; xvhdl {vh} > xvhdl.log 2>&1 || {{ grep ERROR xvhdl.log; exit 1; }}; "
              f"xvlog -sv {sv} {sd}/tb_mtone.sv $XILINX_VIVADO/data/verilog/src/glbl.v > xvlog.log 2>&1 "
              f"|| {{ grep ERROR xvlog.log; exit 1; }}; xelab -debug off {gen} tb_mtone glbl -L xpm -L unisims_ver "
              f"-s tb > xelab.log 2>&1 || {{ grep ERROR xelab.log; exit 1; }}; "
              f"xsim tb -R -testplusarg VEC=vec.txt -testplusarg OUT=out.txt > xsim.log 2>&1 || {{ tail xsim.log; exit 1; }}")
    r = subprocess.run(["/opt/xilinx/vivado-shell", "bash", "-c", script])
    if r.returncode:
        print(f"{name}: simulation failed")
        return False
    return compare(name, cfg, env, segs, os.path.join(d, "out.txt"))


def parse(path, NT):
    segs, cur = [], None
    for line in open(path):
        f = line.split()
        if f[0] == "Z":
            cur = []
            segs.append(cur)
            continue
        cur.append((int(f[0]), int(f[1]), [int(x, 16) for x in f[2:2 + NT]], [int(x, 16) for x in f[2 + NT:2 + 2 * NT]]))
    return segs


def lanes(v):
    return [((v >> (16 * j)) & 0xFFFF) - (65536 if (v >> (16 * j)) & 0x8000 else 0) for j in range(16)]


def compare(name, cfg, env, segs, out):
    NT = cfg["NT"]
    got = parse(out, NT)
    ok = True
    nref = nmod = bad_ref = bad_mod = nonzero = 0
    for si, (seg, g) in enumerate(zip(segs, got)):
        K = max(c for c, _, _, _ in g) + 1
        tcnt = {c: t for c, t, _, _ in g}
        mt = np.zeros((NT, K, 16), dtype=np.int64)
        rf = np.zeros((NT, K, 16), dtype=np.int64)
        for c, _, m, r in g:
            for k in range(NT):
                mt[k, c] = lanes(m[k])
                rf[k, c] = lanes(r[k])
        d_ref = int((mt != rf).any(axis=2).sum())
        bad_ref += d_ref
        nref += NT * K
        nonzero += int((mt != 0).any(axis=2).sum())
        # model: fit D (push to first output clock) and Z (time origin) on tone 0's first word
        nz = np.nonzero((mt[0] != 0).any(axis=1))[0]
        P0 = seg["words"][0][0]
        D = int(nz[0]) - P0
        Z = mm.fit_origin(seg["words"][0][1], seg["table"], env, N, cfg["HALF"], mt[0, nz[0]], int(nz[0]), tcnt)
        y = mm.expected(seg["words"], seg["table"], NT, K, env, N, cfg["HALF"], D, Z if Z is not None else 0)
        d_mod = int((y != mt).any(axis=2).sum())
        bad_mod += d_mod
        nmod += NT * K
        if d_ref or d_mod or Z is None:
            ok = False
            idx = np.argwhere((mt != rf).any(axis=2) | (y != mt).any(axis=2))
            if len(idx):
                k, c = idx[0]
                print(f"  {name} segment {si} tone {k} clock {c}: rtl {list(mt[k, c])}\n    ref {list(rf[k, c])}\n    model {list(y[k, c])}")
        print(f"  {name} segment {si}: {len(seg['words'])} words, {K} clocks x {NT} tones, D = {D}, Z = {Z}: "
              f"against the generator {d_ref} words differ, against the model {d_mod}")
    print(f"{name}: {nref} tone-clocks ({nonzero} not zero) against the generator, {bad_ref} differ; "
          f"against the model {bad_mod} differ: {'ok' if ok else 'FAIL'}")
    return ok


if __name__ == "__main__":
    work = os.path.abspath(sys.argv[1])
    names = sys.argv[2:] or list(CONFIGS)
    res = [run(n, CONFIGS[n], work) for n in names]
    print("RESULT", "ok" if all(res) else "FAIL")
    sys.exit(0 if all(res) else 1)
