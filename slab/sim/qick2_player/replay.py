"""Replay model runs through the RTL player (xsim) record for record and flag for flag.

    python replay.py [--early=E] [--cut=SEED] [--plusargs=A=1,B=2] WORKDIR CASES.json [...]

Each JSON file is a list of cases in the form of ``lake exe player export`` (tables,
inputs, and the model's log, flags and first fault under "expect"); examples.py writes the
worked examples in the same form from the emulator. Cases are grouped by build
parameters; each group is elaborated once (generics of tb_replay) and run in one xsim
session. Every record the RTL prints is compared with the expected log, then the flags
and the first fault. Vivado's xsim runs through /opt/xilinx/vivado-shell, niced; WORKDIR
must be visible inside the container (/tmp or /home/slab). With --early=E every start
command (time-stamped) reaches the player up to E cycles before the model's arrival; the
records must not change.

--cut=SEED runs each case first cut short at a random cycle (its output not compared),
so the reset before the full case lands while the player is busy (the bench resets for
two cycles before every case; the model has no reset input). --plusargs passes
+NAME=VALUE to xsim, e.g. ACC_POISON=1 (the accumulators X in every reset cycle) or
ACC_POISON=2,ACC_SEED=7 (random values); see qick2_player.sv.
"""
import json
import random
import os
import shutil
import subprocess
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, HERE)
from layout import Widths, case_vectors  # noqa: E402

VSH = os.environ.get("VIVADO_SHELL", "/opt/xilinx/vivado-shell")
RTL = os.environ.get("QICK2_PLAYER_RTL",            # another copy, e.g. a mutant (mutants.py)
                     os.path.join(REPO, "firmware", "ip", "qick2_player_v1", "src", "qick2_player.sv"))


KEYS = ("spc", "pw", "rf", "gw", "sw", "nFrames", "nSlots", "nLevels", "overlapOK", "kE", "dlead",
        "cnotice", "fifo", "lw", "pipe")
NAMES = ("SPC", "PW", "RF", "GW", "SW", "NF", "NS", "NL", "OVERLAP_OK", "KE", "D_LEAD", "CNOTICE",
         "FIFO", "LW", "PIPE")


def cfg_key(c):
    return tuple(int(c[k]) for k in KEYS)


def generics(k):
    names = NAMES
    return " ".join(f"-generic_top {n}={v}" for n, v in zip(names, k))


PLUSARGS = []


def compile_all(work, keys):
    shutil.copy(RTL, os.path.join(work, "qick2_player.sv"))
    shutil.copy(os.path.join(HERE, "tb_replay.sv"), work)
    lines = ["set -e", f"cd {work}",
             "xvlog -sv qick2_player.sv tb_replay.sv > xvlog.log 2>&1 || { grep -E 'ERROR|WARN' xvlog.log; exit 1; }"]
    for i, k in enumerate(keys):
        lines.append(f"xelab -debug off tb_replay {generics(k)} -s snap{i} > xelab{i}.log 2>&1 "
                     f"|| {{ grep ERROR xelab{i}.log; exit 1; }}")
    for i, _ in enumerate(keys):
        # xsim 2024.1 has been seen to crash once on exit after $finish (not reproducible):
        # run again once; replay.py checks that every case's output is complete
        extra = "".join(f" -testplusarg {a}" for a in PLUSARGS)
        run = f"xsim snap{i} -R -testplusarg VEC=vec{i}.txt -testplusarg OUT=out{i}.txt{extra} > xsim{i}.log 2>&1"
        lines.append(f"{run} || {run} || {{ tail -20 xsim{i}.log; exit 1; }}")
    with open(os.path.join(work, "sim.sh"), "w") as f:
        f.write("\n".join(lines) + "\n")
    subprocess.run(["nice", "-n", "15", VSH, "bash", os.path.join(work, "sim.sh")], check=True)


def parse_out(path):
    cases, cur = {}, None
    for line in open(path):
        r = json.loads(line)
        if r[0] == "case":
            cur = {"log": [], "flags": None, "first": None, "odd": []}
            cases[r[1]] = cur
        elif r[0] == "flags":
            cur["flags"] = dict(zip(("late", "overlap", "stale", "underrun"), r[1:]))
        elif r[0] == "first":
            cur["first"] = None if r[1] is None else dict(zip(("kind", "t", "blk", "addr"), r[1:]))
        elif r[0] == "end":
            pass
        elif r[0] == "MORE_QUEUED":
            cur["log"].append(r)
        elif r[0].isupper():
            cur["odd"].append(r)
        else:
            cur["log"].append(r)
    return cases


def rtl_log(log):
    """The model's log as the RTL gives it: several queued records of one cycle (commands
    for one time) are one queued record, the first in arrival order, and a count
    (MORE_QUEUED n). slab/notes/qick2-player-rtl.md, differences from the model, 3."""
    out, i = [], 0
    while i < len(log):
        r = log[i]
        if r[0] != "queued":
            out.append(r)
            i += 1
            continue
        j = i + 1
        while j < len(log) and log[j][0] == "queued" and log[j][3] == r[3]:
            j += 1
        out.append(r)
        if j - i > 1:
            out.append(["MORE_QUEUED", j - i])
        i = j
    return out


def compare(case, got):
    exp = case["expect"]
    if got is None:
        return "no output"
    odd = list(got["odd"])
    if case.get("expectLost"):           # an RTL-only command the RTL must drop (queue full)
        if ["CMD_LOST"] not in odd:
            return "the RTL-only command not dropped (no CMD_LOST)"
        odd.remove(["CMD_LOST"])
    if odd:
        return f"bench: {odd[:3]}"
    a, b = got["log"], rtl_log(exp["log"])
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            return f"record {i}: rtl {x} model {y}"
    if len(a) != len(b):
        return f"{len(a)} records from the RTL, {len(b)} from the model; next: " \
               f"{(a[len(b)] if len(a) > len(b) else b[len(a)])}"
    if got["flags"] != exp["flags"]:
        return f"flags rtl {got['flags']} model {exp['flags']}"
    if got["first"] != exp["first"]:
        return f"first fault rtl {got['first']} model {exp['first']}"
    return None


def main():
    args = sys.argv[1:]
    early = 0
    cut = None
    while args[0].startswith("--"):
        a = args.pop(0)
        if a.startswith("--early="):
            early = int(a.split("=")[1])
        elif a.startswith("--cut="):
            cut = random.Random(int(a.split("=")[1]))
        elif a.startswith("--plusargs="):
            PLUSARGS.extend(a.split("=", 1)[1].split(","))
        else:
            raise SystemExit(f"unknown option {a}")
    work = os.path.abspath(args[0])
    os.makedirs(work, exist_ok=True)
    cases = []
    for fn in args[1:]:
        cases += json.load(open(fn))
    groups = defaultdict(list)
    for c in cases:
        groups[cfg_key(c["cfg"])].append(c)
    keys = sorted(groups)
    for i, k in enumerate(keys):
        cfg = groups[k][0]["cfg"]
        if cfg["pipe"] not in (12, 13) or cfg["lmin"] != 6 or cfg["dq"] != 4:
            raise SystemExit("the RTL's pipeline, minimum block length and descriptor queue "
                             "are 12 or 13, 6 and 4 cycles/iterations")
        W = Widths(spc=cfg["spc"], pw=cfg["pw"], rf=cfg["rf"], gw=cfg["gw"], sw=cfg["sw"], LW=cfg.get("lw", 4))
        with open(os.path.join(work, f"vec{i}.txt"), "w") as f:
            for c in groups[k]:
                runs = [c]
                if cut is not None and c["ncycles"] > 20:
                    runs = [dict(c, name=c["name"] + "#cut", ncycles=cut.randrange(10, c["ncycles"])), c]
                for r in runs:
                    f.write("\n".join(case_vectors(r, W, cfg["nSlots"], cfg["nLevels"], cfg["nFrames"], early)) + "\n")
    compile_all(work, keys)
    nfail = npulse = nrec = nflag = 0
    for i, k in enumerate(keys):
        got = parse_out(os.path.join(work, f"out{i}.txt"))
        gf = 0
        for c in groups[k]:
            err = compare(c, got.get(c["name"]))
            if err:
                nfail += 1
                gf += 1
                if nfail <= 10:
                    print(f"FAIL {c['name']} {k}: {err}")
            npulse += sum(1 for r in c["expect"]["log"] if r[0] == "pulse")
            nrec += len(c["expect"]["log"])
            nflag += any(c["expect"]["flags"].values())
        print(f"config {','.join(NAMES)} = {k}: {len(groups[k])} cases, {gf} failures")
    print(f"total: {len(cases)} cases, {nrec} records ({npulse} pulse starts), "
          f"{nflag} with a flag set; failures {nfail}")
    return 1 if nfail else 0


if __name__ == "__main__":
    sys.exit(main())
