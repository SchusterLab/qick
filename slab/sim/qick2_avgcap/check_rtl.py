"""Bit-exact check of q2_avg (firmware/qick2/hdl/q2_avg.sv) against avg_model.py in xsim.

    python check_rtl.py WORKDIR [CONFIG ...]     # configs below; default: all

Phases (each with its own configuration, set through the AXI registers while idle):
  basic     5-bin rows, M = 1: random rows, gaps of 0-5 clocks, back to back on one row,
            late and overlapping windows (ev_dec), feedback windows (tag[15]), rows >= NROWS
  rr        4-bin rows, M = 3, shift 2: the row changes every window, zero gap
  hazard1   1-bin rows, M = 1: one-clock windows back to back on one row, on 2 and 3
            alternating rows, random (the same-address case at every forwarding distance)
  hazard2   2-bin rows, M = 1: the same with two-clock windows
  sat       full-scale input with M = 16: SAT_IN; I, Q and P sums saturate (narrow sums in
            the bench configurations), first saturating (row, bin)
  lengths   3-bin rows, M = 2: exact, short (bad rows), partial, long windows; a window with
            no last sample (abort) at each bin; samples outside a window; 1-sample windows;
            counters cleared alone (CMD[1]) first
  reads     6-bin rows, M = 4: rows read through AXI while windows keep arriving; a read
            between equal even sequence numbers must equal the model's row at that point
  off       windows while disabled, then with an invalid configuration (NBINS * NROWS > 2^AW)
At the end every entry, header and the status block are read and compared.
WORKDIR must be visible inside the Vivado container (/tmp on the lab machine).
"""
import os
import random
import subprocess
import sys

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
from avg_model import AvgModel  # noqa: E402

SRC = os.environ.get("Q2AVG_SRC") or os.path.normpath(os.path.join(here, "../../../firmware/qick2/hdl/q2_avg.sv"))
CONFIGS = {   # name: AW, RB, RL, EVD, AI, AP, MEM
    "block": (8, 4, 2, 5, 22, 40, "block"),
    "ultra": (8, 4, 4, 22, 22, 40, "ultra"),
    "wide":  (8, 4, 3, 9, 40, 64, "block"),
}
RADDR, CTRL, CMD, NBINS, NROWS, PRESUM, SHIFT = 0x20, 0x00, 0x04, 0x10, 0x14, 0x18, 0x1C


class Gen:
    def __init__(self, cfg, seed):
        self.AW, self.RB, self.RL, self.EVD, self.AI, self.AP, self.MEM = cfg
        self.rng = random.Random(seed)
        self.r = []            # stream lines: [tv, tf, tl, tag, ti, tq, ev] or ("WAIT", k)
        self.a = []            # AXI commands: (cyc, text)
        self.ncyc = 0
        self.mark = 0
        self.m = AvgModel(self.AW, self.RB, self.AI, self.AP)
        self.model_steps = []  # the model is run over the whole stream after generation
        self.reads = []

    # stream ----------------------------------------------------------------
    def idle(self, n):
        for _ in range(n):
            self.r.append([0, 0, 0, 0, 0, 0, 0]); self.ncyc += 1

    def window(self, tag, n, ev=0, amp=1 << 14, last=True, first=True, vals=None):
        """n samples; ev is placed EVD clocks before the first sample."""
        start = len(self.r)
        for k in range(n):
            if vals is not None:
                ti, tq = vals
            else:
                ti = int(self.rng.gauss(0, amp)); tq = int(self.rng.gauss(0, amp))
                lim = (1 << 26) - 1
                ti = max(-lim - 1, min(lim, ti)); tq = max(-lim - 1, min(lim, tq))
            self.r.append([1, int(first and k == 0), int(last and k == n - 1), tag, ti, tq, 0])
            self.ncyc += 1
        if ev and first:
            j = start - self.EVD
            assert j >= 0 and not isinstance(self.r[j], tuple) and self.r[j][6] == 0
            self.r[j][6] = ev

    # AXI ---------------------------------------------------------------------
    def axi(self, text, cyc=None):
        self.a.append((self.ncyc if cyc is None else cyc, text))

    def phase(self, cfg, clear=False, clear_counters=False, enable=True):
        """End the current phase (idle tail), configure, wait for the AXI side."""
        self.idle(self.EVD + 40)
        if clear and self.mark > 0:             # check the table before it is cleared
            self.dump()
        self.axi(f"W {CTRL} 0")
        if clear:
            self.axi("CLR")
        if clear_counters:
            self.axi(f"W {CMD} 2")
        nb, nr, mm, sh = cfg
        for reg, v in ((NBINS, nb), (NROWS, nr), (PRESUM, mm), (SHIFT, sh)):
            self.axi(f"W {reg} {v}")
        if enable:
            self.axi(f"W {CTRL} 1")
        self.mark += 1
        self.axi(f"MARK {self.mark}")
        self.r.append(("WAIT", self.mark))
        self.model_steps.append(("phase", cfg, clear, clear_counters, enable))
        self.idle(self.EVD + 30)
        self.cfg = cfg

    def dump(self):
        self.axi(f"DUMP {1 << self.AW} {1 << self.RB}")
        self.model_steps.append(("dump",))

    def read_row(self, row):
        self.axi(f"ROW {row} {self.cfg[0]}")


def build(cfg, seed=1):
    g = Gen(cfg, seed)
    rng = g.rng
    nrmax = 1 << g.RB
    # ---------------------------------------------------------------- basic
    g.phase((5, 8, 1, 3), clear=True)
    for _ in range(120):
        u = rng.random()
        tag = rng.randrange(8)
        ev = 0
        if u < 0.12:
            ev = rng.choice((1, 2))
        elif u < 0.17:
            tag |= 0x8000 | rng.randrange(1 << 14)
        elif u < 0.22:
            tag = rng.randrange(8, 300)
        reps = rng.choice((1, 1, 1, 3))
        for _ in range(reps):
            g.window(tag, 5, ev=ev, amp=1 << rng.randrange(8, 20))
            g.idle(rng.choice((0, 0, 0, 1, 2, 5)))
    # ---------------------------------------------------------------- round robin by shot
    g.phase((4, nrmax, 3, 2))
    row = 0
    for _ in range(100):
        g.window(row, 12, amp=1 << 16)
        row = (row + 1 + rng.randrange(3)) % nrmax
    # ---------------------------------------------------------------- hazards
    for nb in (1, 2):
        g.phase((nb, nrmax, 1, 0), clear=True)
        seqs = [[0] * 30, [0, 1] * 15, [0, 1, 2] * 10, [rng.randrange(4) for _ in range(60)],
                [rng.randrange(2) for _ in range(60)]]
        for s in seqs:
            for r in s:
                g.window(r, nb, amp=1 << 15)
            g.idle(rng.randrange(0, 4))
            for r in s[:12]:                           # gaps of 1..RL+3 between same-row windows
                g.window(r, nb, amp=1 << 15)
                g.idle(rng.randrange(0, g.RL + 4))
    # ---------------------------------------------------------------- saturation
    g.phase((2, 4, 16, 0), clear=True)
    big = (1 << 26) - 1
    for k in range(40):
        g.window(k % 2, 32, vals=(big, -big - 1) if k % 3 else (big, big))
        g.idle(rng.randrange(3))
    # row 1 again until P = sum of vI^2 + vQ^2 (2^35 per op at full scale) passes 2^AP - 1 when
    # AP <= 41 (the narrow bench configurations): 20 ops so far per entry, 2^(AP-35) needed
    if g.AP <= 41:
        for k in range((1 << (g.AP - 35)) - 20 + 4):
            g.window(1, 32, vals=(big, big))
            g.idle(rng.randrange(3))
    for k in range(10):
        g.window(2 + (k % 2), 32, amp=1 << 25)
    # ---------------------------------------------------------------- lengths and aborts
    g.phase((3, 8, 2, 1), clear_counters=True)
    for _ in range(3):
        for n in (6, 4, 1, 9, 8, 2, 7, 5, 3):
            g.window(rng.randrange(8), n, amp=1 << 12)
            g.idle(rng.choice((0, 2)))
        for nb_done in range(0, 5):                    # no tl after 2 * nb_done samples (+1)
            g.window(rng.randrange(8), 2 * nb_done + rng.randrange(2) + 1, last=False, amp=1 << 12)
            g.window(rng.randrange(8), 6, amp=1 << 12)  # aborts the previous, counted off
            g.idle(1)
        g.window(3, 2, first=False, amp=1 << 12)        # samples outside any window
        g.idle(2)
        g.window(5, 1, amp=1 << 12)                     # tf and tl together
        g.idle(3)
        g.window(5, 6, amp=1 << 12)
    # ---------------------------------------------------------------- reads while running
    g.phase((6, 8, 4, 4), clear=True)
    t_next = g.ncyc + 200
    for _ in range(320):
        if g.ncyc >= t_next:
            g.read_row(rng.randrange(3))
            t_next = g.ncyc + rng.randrange(150, 600)
        g.window(rng.randrange(3), 24, amp=1 << 13)
        g.idle(rng.choice((0, 0, 1, 3)))
    # ---------------------------------------------------------------- off
    g.phase((6, 8, 4, 4), enable=False)
    for _ in range(10):
        g.window(rng.randrange(8), 24); g.idle(2)
    g.phase((1 << g.AW, 2, 1, 0))                      # NBINS * NROWS > 2^AW
    for _ in range(5):
        g.window(0, 4); g.idle(2)
    g.idle(60)
    g.dump()
    g.axi("END", cyc=g.ncyc)
    return g


def run_model(g):
    """Model over the stream; returns the model and, per read, nothing (snapshots are kept)."""
    m = g.m
    steps = iter(g.model_steps)
    lines = g.r
    m.dumps = []

    def snapshot():
        m.dumps.append(([m.entry_words(a) for a in range(1 << g.AW)],
                        [m.header_words(r) for r in range(1 << g.RB)],
                        m.status_words(), m.fs_words()[:2] if m.fs_valid else None,
                        (m.nacc, m.nlate, m.nrow, m.noff, m.nign, m.f_satin, m.f_satacc, m.f_len, m.f_abort)))

    # ev aligned to the first sample: ev of line j + EVD
    for j, ln in enumerate(lines):
        if isinstance(ln, tuple):
            st = next(steps)
            while st[0] == "dump":
                snapshot()
                st = next(steps)
            _, cfg, clear, cc, en = st
            m.disable()
            if clear:
                m.clear()
            if cc:
                m.clear_counters()
            if en:
                m.enable(*cfg)
            continue
        tv, tf, tl, tag, ti, tq, _ = ln
        ev = 0
        if tf:
            jj, k = j, 0
            while k < g.EVD:            # count EVD real lines back
                jj -= 1
                if not isinstance(lines[jj], tuple):
                    k += 1
            ev = lines[jj][6]
        m.step(tv, tf, tl, tag, ti, tq, ev)
    for st in steps:
        if st[0] == "dump":
            snapshot()
    return m


def write_inputs(g, d):
    with open(os.path.join(d, "r.txt"), "w") as f:
        for ln in g.r:
            if isinstance(ln, tuple):
                f.write(f"-1 {ln[1]} 0 0 0 0 0\n")
            else:
                f.write(" ".join(str(x) for x in ln) + "\n")
    with open(os.path.join(d, "a.txt"), "w") as f:
        for cyc, t in g.a:
            f.write(f"{cyc} {t}\n")


def compare(g, m, out):
    lines = open(out).read().split("\n")
    bad = []
    rows_ok = rows_retry = 0
    i = 0
    de = dh = 0
    nd = -1
    while i < len(lines):
        ln = lines[i].split()
        if not ln:
            i += 1; continue
        if ln[0] == "ROW":
            row, nb = int(ln[1]), int(ln[2])
            h1 = [int(x) for x in lines[i + 1].split()[1:]]
            ents = [[int(x) for x in lines[i + 2 + k].split()[1:]] for k in range(nb)]
            h2 = [int(x) for x in lines[i + 2 + nb].split()[1:]]
            i += 3 + nb
            if h1[1] == h2[1] and h1[1] % 2 == 0 and h1 == h2:
                key = (row, h1[1])
                if key not in m.snap:
                    bad.append(f"read of row {row} with seq {h1[1]}: no such model state")
                    continue
                cnt, ovf, bd, vals = m.snap[key]
                from avg_model import words_entry
                exp = [words_entry(*v) for v in vals]
                if [cnt, h1[1], ovf | (bd << 1)] != h1[:3] or exp != ents:
                    bad.append(f"read of row {row} seq {h1[1]}: {h1} {ents} != model {cnt} {exp}")
                rows_ok += 1
            else:
                rows_retry += 1
            continue
        if ln[0] == "DUMP":
            if nd >= 0 and (de != (1 << g.AW) or dh != (1 << g.RB)):
                bad.append(f"dump {nd} incomplete: {de} entries, {dh} headers")
            nd += 1; de = dh = 0
            ents, hdrs, stw, fsw, _ = m.dumps[nd]
        elif ln[0] == "DE":
            w = [int(x) for x in ln[1:]]
            if w != ents[de]:
                bad.append(f"dump {nd} entry {de}: {w} != model {ents[de]}")
            de += 1
        elif ln[0] == "DH":
            w = [int(x) for x in ln[1:]]
            if w != hdrs[dh]:
                bad.append(f"dump {nd} header {dh}: {w} != model {hdrs[dh]}")
            dh += 1
        elif ln[0] == "DS":
            w = [int(x) for x in ln[1:]]
            if w != stw:
                bad.append(f"dump {nd} status {w} != model {stw}")
        elif ln[0] == "DF":
            w = [int(x) for x in ln[1:]]
            if fsw is not None and w[:2] != fsw:
                bad.append(f"dump {nd} first saturation {w[:2]} != model {fsw}")
        i += 1
    if nd + 1 != len(m.dumps) or de != (1 << g.AW) or dh != (1 << g.RB):
        bad.append(f"dumps: {nd + 1} of {len(m.dumps)}, last with {de} entries, {dh} headers")
    return bad, rows_ok, rows_retry


def run(work, name, seed=1):
    cfg = CONFIGS[name]
    d = os.path.join(work, name)
    os.makedirs(d, exist_ok=True)
    g = build(cfg, seed)
    m = run_model(g)
    write_inputs(g, d)
    subprocess.run(["cp", SRC, os.path.join(here, "tb_avg.sv"), d], check=True)
    AW, RB, RL, EVD, AI, AP, MEM = cfg
    gen = (f"-generic_top AW={AW} -generic_top RB={RB} -generic_top RL={RL} -generic_top EVD={EVD} "
           f"-generic_top AI={AI} -generic_top AP={AP} -generic_top MEM={MEM}")
    script = (f"set -e; cd {d}; xvlog -sv q2_avg.sv tb_avg.sv > xvlog.log 2>&1 || {{ grep ERROR xvlog.log; exit 1; }}; "
              f"xelab -debug off {gen} tb_avg -L xpm -s tb > xelab.log 2>&1 || {{ grep ERROR xelab.log; exit 1; }}; "
              f"xsim tb -R > xsim.log 2>&1")
    rr = subprocess.run(["nice", "-n", "15", "/opt/xilinx/vivado-shell", "bash", "-c", script])
    out = os.path.join(d, "out.txt")
    if rr.returncode != 0 or not os.path.exists(out):
        print(f"{name}: MISMATCH (simulation failed, see {d})")
        return False
    try:
        bad, ok, retry = compare(g, m, out)
    except (ValueError, IndexError) as e:      # X or Z in the log, or a short log
        print(f"{name}: MISMATCH (log not readable: {e!r}, see {d})")
        return False
    tot = [sum(d[4][k] for d in m.dumps) for k in range(5)]
    fl = [max(d[4][k] for d in m.dumps) for k in range(5, 9)]
    stats = (f"{len(m.dumps)} dumps; windows {tot[0]} accepted, {tot[1]} late, {tot[2]} row, {tot[3]} off, "
             f"{tot[4]} ignored; flags seen satin {fl[0]} satacc {fl[1]} len {fl[2]} abort {fl[3]}; "
             f"row reads consistent {ok}, retried {retry}; {len(g.r)} stream clocks")
    if bad:
        print(f"{name}: MISMATCH ({len(bad)}): {stats}")
        for b in bad[:12]:
            print("   ", b)
        return False
    print(f"{name}: ok: {stats}")
    return True


if __name__ == "__main__":
    work = os.path.abspath(sys.argv[1])
    names = sys.argv[2:] or list(CONFIGS)
    res = [run(work, n) for n in names]
    sys.exit(0 if all(res) else 1)
