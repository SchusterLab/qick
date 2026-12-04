"""Check of q2_rawcap (firmware/qick2/hdl/q2_rawcap.sv) against raw_model.py in xsim.

    python check_raw.py WORKDIR [CONFIG ...]     # configs below; default: all

Captures, each followed by STATUS, T0 and a dump through the data region (and PAGE):
  full      every word, on time (START of either parity relative to the R clocks)
  short     101 words over the full one: words beyond LEN must keep the old capture
  late      START already past at the arm: late flag, T0 > START, words from T0
  abort-w   aborted while waiting: nothing written, not done
  abort-x   aborted while writing: a prefix written, the rest kept, not done
  one       LEN = 0
  random    random START offsets and lengths
then a final dump of the whole memory. Every word is compared with the model's.
"""
import os
import random
import subprocess
import sys

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
from raw_model import RawModel, word, words32  # noqa: E402

SRC = os.environ.get("Q2RAW_SRC") or os.path.normpath(os.path.join(here, "../../../firmware/qick2/hdl/q2_rawcap.sv"))
CONFIGS = {   # name: AW, RL, MEM
    "ultra": (13, 4, "ultra"),     # two pages
    "block": (12, 2, "block"),     # q2_capture's size: one page
    "ultra3": (13, 3, "ultra"),
}


def build(AW, seed=1):
    rng = random.Random(seed)
    cmds, kinds = [], []
    n = 1 << AW

    def cap(kind, delta, ln, dump_hi, extra=()):
        cmds.append(f"ARM {delta} {ln}")
        cmds.append("WAIT 10")
        cmds.extend(extra)
        if kind in ("full", "short", "late", "one", "random"):
            cmds.append("POLL 2 1")
        cmds.append("STAT")
        cmds.append(f"DUMP 0 {min(dump_hi, n - 1)}")
        kinds.append(kind)

    cap("full", 600 + rng.randrange(2), n - 1, n - 1)
    cap("short", 777, 100, 120)
    cap("late", -51, 50, 60)
    cap("abort-w", 20000, 20, 30, extra=("WAIT 30", "ABORT", "WAIT 30"))
    cap("abort-x", 400, 3000, 3010, extra=("POLL 1 1", "WAIT 50", "ABORT", "WAIT 30"))
    cap("one", 601, 0, 3)
    for _ in range(8):
        ln = rng.randrange(0, 300)
        cap("random", rng.randrange(300, 2000), ln, ln + 3)
    cap("late", -1000 - rng.randrange(2), 200, 210)
    cmds.append(f"DUMP 0 {n - 1}")
    cmds.append("END")
    return cmds, kinds


def check(AW, kinds, out):
    lines = [ln.split() for ln in open(out).read().split("\n") if ln.strip()]
    bad = []
    rt = next(int(ln[1]) for ln in lines if ln[0] == "RT")
    info = next(int(ln[1]) for ln in lines if ln[0] == "INFO")
    if info & 0xFFFFFF != (8 | (AW << 8) | (16 << 16)) or info >> 29 != 1:
        bad.append(f"INFO {info:#x}")
    st0 = next(int(ln[1]) for ln in lines if ln[0] == "STAT0")
    if st0 != 0:
        bad.append(f"STATUS after reset {st0}")
    m = RawModel(AW, rt)
    k = -1
    arm = None
    pending = None          # (kind, start, len, tarm) waiting for STAT
    abort_x = None          # (t0, len): the prefix length comes from the dump
    for ln in lines:
        if ln[0] == "ARM":
            k += 1
            arm = (kinds[k], int(ln[1]), int(ln[2]), int(ln[3]))
        elif ln[0] in ("POLLTIMEOUT", "EOF") or ln[0] == "TIMEOUT":
            bad.append(" ".join(ln))
        elif ln[0] == "STAT":
            kind, start, n, tarm = arm
            st, t0 = int(ln[1]), int(ln[2])
            if kind in ("full", "short", "one", "random", "late"):
                exp_st = 12 if kind == "late" else 4
                if st != exp_st:
                    bad.append(f"capture {k} ({kind}): STATUS {st} != {exp_st}")
                if kind == "late":
                    if not (start < t0 <= tarm + 200 and (t0 - rt) % 2 == 0):
                        bad.append(f"capture {k} (late): T0 {t0}, START {start}, armed at {tarm}")
                elif t0 != m.t0_on_time(start):
                    bad.append(f"capture {k} ({kind}): T0 {t0} != {m.t0_on_time(start)} (START {start})")
                m.write(t0, n + 1)
            elif kind == "abort-w":
                if st != 0:
                    bad.append(f"capture {k} (abort while waiting): STATUS {st} != 0")
            elif kind == "abort-x":
                if st != 0:
                    bad.append(f"capture {k} (abort while writing): STATUS {st} != 0")
                if t0 != m.t0_on_time(start):
                    bad.append(f"capture {k} (abort while writing): T0 {t0} != {m.t0_on_time(start)}")
                abort_x = (t0, n, 0)
        elif ln[0] == "D":
            w = int(ln[1])
            got = [int(x) for x in ln[2:6]]
            if abort_x is not None:           # dump after an abort while writing: words 0 .. j - 1 new
                t0, n, j = abort_x
                if w == j and j <= n and got == words32(word(t0 + 2 * w)):
                    m.mem[w] = word(t0 + 2 * w)
                    abort_x = (t0, n, j + 1)
                    continue
                if not (0 < j <= n):
                    bad.append(f"abort while writing: {j} words written of {n + 1}")
                abort_x = None
            exp = words32(m.mem[w])
            if got != exp:
                bad.append(f"word {w}: {got} != model {exp}")
    if abort_x is not None:
        bad.append("abort while writing: dump ended inside the capture")
    if k + 1 != len(kinds):
        bad.append(f"{k + 1} captures of {len(kinds)}")
    if not lines or lines[-1][0] != "END":
        bad.append("log does not end with END")
    return bad


def run(work, name, seed=1):
    AW, RL, MEM = CONFIGS[name]
    d = os.path.join(work, name)
    os.makedirs(d, exist_ok=True)
    cmds, kinds = build(AW, seed)
    open(os.path.join(d, "a.txt"), "w").write("\n".join(cmds) + "\n")
    subprocess.run(["cp", SRC, os.path.join(here, "tb_raw.sv"), d], check=True)
    gen = f"-generic_top AW={AW} -generic_top RL={RL} -generic_top MEM={MEM}"
    script = (f"set -e; cd {d}; rm -f out.txt; xvlog -sv q2_rawcap.sv tb_raw.sv > xvlog.log 2>&1 || {{ grep ERROR xvlog.log; exit 1; }}; "
              f"xelab -debug off {gen} tb_raw -L xpm -s tb > xelab.log 2>&1 || {{ grep ERROR xelab.log; exit 1; }}; "
              f"xsim tb -R > xsim.log 2>&1")
    rr = subprocess.run(["nice", "-n", "15", "/opt/xilinx/vivado-shell", "bash", "-c", script])
    out = os.path.join(d, "out.txt")
    if rr.returncode != 0 or not os.path.exists(out):
        print(f"{name}: MISMATCH (simulation failed, see {d})")
        return False
    try:
        bad = check(AW, kinds, out)
    except (ValueError, IndexError, StopIteration) as e:
        print(f"{name}: MISMATCH (log not readable: {e!r}, see {d})")
        return False
    nd = sum(1 for ln in open(out) if ln.startswith("D "))
    if bad:
        print(f"{name}: MISMATCH ({len(bad)}): {len(kinds)} captures, {nd} words read")
        for b in bad[:12]:
            print("   ", b)
        return False
    print(f"{name}: ok: {len(kinds)} captures ({', '.join(sorted(set(kinds)))}), {nd} words read and compared")
    return True


if __name__ == "__main__":
    work = os.path.abspath(sys.argv[1])
    names = sys.argv[2:] or list(CONFIGS)
    res = [run(work, n) for n in names]
    sys.exit(0 if all(res) else 1)
