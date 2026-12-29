"""Replay model runs through the RTL player (xsim) record for record and flag for flag.

    python replay.py [--early=E] WORKDIR CASES.json [CASES.json ...]

Each JSON file is a list of cases in the form of ``lake exe player export`` (tables,
inputs, and the model's log, flags and first fault under "expect"); examples.py writes the
worked examples in the same form from the emulator. Cases are grouped by build
parameters; each group is elaborated once (generics of tb_replay) and run in one xsim
session. Every record the RTL prints is compared with the expected log, then the flags
and the first fault. Vivado's xsim runs through /opt/xilinx/vivado-shell, niced; WORKDIR
must be visible inside the container (/tmp or /home/slab). With --early=E every start
command (time-stamped) reaches the player up to E cycles before the model's arrival; the
records must not change.
"""
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, HERE)
from layout import Widths, case_vectors  # noqa: E402

VSH = os.environ.get("VIVADO_SHELL", "/opt/xilinx/vivado-shell")
RTL = os.environ.get("QICK2_PLAYER_RTL",            # another copy, e.g. a mutant (mutants.py)
                     os.path.join(REPO, "firmware", "ip", "qick2_player_v1", "src", "qick2_player.sv"))


KEYS = ("spc", "pw", "rf", "gw", "sw", "nFrames", "nSlots", "nLevels", "overlapOK", "kE", "dlead",
        "cnotice", "fifo", "lw")
NAMES = ("SPC", "PW", "RF", "GW", "SW", "NF", "NS", "NL", "OVERLAP_OK", "KE", "D_LEAD", "CNOTICE",
         "FIFO", "LW")


def cfg_key(c):
    return tuple(int(c[k]) for k in KEYS) + (int(c.get("ledger", False)),)


def generics(k):
    names = NAMES
    g = " ".join(f"-generic_top {n}={v}" for n, v in zip(names, k))
    if k[len(KEYS)]:                                    # the frame ledger needs the slim build without ramps
        g += " -generic_top FRM=1 -generic_top SLIM=1 -generic_top CHIRP=0"
        return g
    if os.environ.get("QICK2_PLAYER_CMDQ"):             # start-command queue depth (default the RTL's 8)
        g += f" -generic_top CMDQ={int(os.environ['QICK2_PLAYER_CMDQ'])}"
    if os.environ.get("QICK2_PLAYER_SLIM"):             # the build with fewer LUTs (default 0)
        g += f" -generic_top SLIM={int(os.environ['QICK2_PLAYER_SLIM'])}"
    if os.environ.get("QICK2_PLAYER_TS_CMD"):           # the wrapper's single time input (examples.py's cases)
        g += f" -generic_top TS_CMD={int(os.environ['QICK2_PLAYER_TS_CMD'])}"
    if os.environ.get("QICK2_PLAYER_CHIRP"):            # default 1; 0: with cases from noramps.py
        g += f" -generic_top CHIRP={int(os.environ['QICK2_PLAYER_CHIRP'])}"
    return g


def compile_all(work, keys, lock=False):
    src = open(RTL).read()
    if lock:        # a block word rewritten just before the block is entered (undefined use) trips the
        src = src.replace("$fatal(1, ", "$error(")      # RTL's checks in both players: report, do not stop
    open(os.path.join(work, "qick2_player.sv"), "w").write(src)
    shutil.copy(os.path.join(HERE, "tb_replay.sv"), work)
    lines = ["set -e", f"cd {work}",
             f"xvlog -sv {'-d LOCK' if lock else ''} qick2_player.sv tb_replay.sv > xvlog.log 2>&1 || {{ grep -E 'ERROR|WARN' xvlog.log; exit 1; }}"]
    for i, k in enumerate(keys):
        lines.append(f"xelab -debug off tb_replay {generics(k)} -s snap{i} > xelab{i}.log 2>&1 "
                     f"|| {{ grep ERROR xelab{i}.log; exit 1; }}")
    for i, _ in enumerate(keys):
        # xsim 2024.1 has been seen to crash once on exit after $finish (not reproducible):
        # run again once; replay.py checks that every case's output is complete
        run = f"xsim snap{i} -R -testplusarg VEC=vec{i}.txt -testplusarg OUT=out{i}.txt > xsim{i}.log 2>&1"
        lines.append(f"{run} || {run} || {{ tail -20 xsim{i}.log; exit 1; }}")
    with open(os.path.join(work, "sim.sh"), "w") as f:
        f.write("\n".join(lines) + "\n")
    subprocess.run(["nice", "-n", "15", VSH, "bash", os.path.join(work, "sim.sh")], check=True)


def parse_out(path):
    cases, cur = {}, None
    for line in open(path):
        r = json.loads(line)
        if r[0] == "case":
            cur = {"log": [], "flags": None, "first": None, "odd": [], "frm": []}
            cases[r[1]] = cur
        elif r[0] == "flags":
            cur["flags"] = dict(zip(("late", "overlap", "stale", "underrun"), r[1:]))
        elif r[0] == "first":
            cur["first"] = None if r[1] is None else dict(zip(("kind", "t", "blk", "addr"), r[1:]))
        elif r[0] == "frm":
            cur["frm"].append(r[1:])
        elif r[0] == "nofr":
            cur["nofr"] = r[1]
        elif r[0] == "end":
            pass
        elif r[0].isupper():
            cur["odd"].append(r)
        else:
            cur["log"].append(r)
    return cases


def compare(case, got):
    exp = case["expect"]
    if got is None:
        return "no output"
    if got["odd"]:
        return f"bench: {got['odd'][:3]}"
    a, b = got["log"], exp["log"]
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            return f"record {i}: rtl {x} model {y}"
    if len(a) != len(b):
        return f"{len(a)} records from the RTL, {len(b)} from the model; next: " \
               f"{(a[len(b)] if len(a) > len(b) else b[len(a)])}"
    for r in got["frm"]:
        if r[1:] != exp["frames"][r[0]]:
            return f"frames of cycle {r[0]}: rtl {r[1:]} model {exp['frames'][r[0]]}"
    if case["cfg"].get("ledger") and len(got["frm"]) < case["ncycles"] // 3 - 2:
        return f"{len(got['frm'])} frame records"
    if case["cfg"].get("ledger") and got.get("nofr") != exp["no_frame"]:
        return f"a frame that is not there: rtl {got.get('nofr')} model {exp['no_frame']}"
    if got["flags"] != exp["flags"]:
        return f"flags rtl {got['flags']} model {exp['flags']}"
    if got["first"] != exp["first"]:
        return f"first fault rtl {got['first']} model {exp['first']}"
    return None


def main():
    args = sys.argv[1:]
    early = 0
    if args[0].startswith("--early="):
        early = int(args.pop(0).split("=")[1])
    lock = args[0] == "--lock"      # default and SLIM players side by side, inputs disturbed (tb_replay LOCK)
    if lock:
        args.pop(0)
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
        if cfg["pipe"] != 12 or cfg["lmin"] != 6 or cfg["dq"] != 4:
            raise SystemExit("the RTL's pipeline, minimum block length and descriptor queue "
                             "are 12, 6 and 4 cycles/iterations")
        W = Widths(spc=cfg["spc"], pw=cfg["pw"], rf=cfg["rf"], gw=cfg["gw"], sw=cfg["sw"], LW=cfg.get("lw", 4), FIW=4 if cfg.get("ledger") else 2)
        with open(os.path.join(work, f"vec{i}.txt"), "w") as f:
            for c in groups[k]:
                f.write("\n".join(case_vectors(c, W, cfg["nSlots"], cfg["nLevels"], cfg["nFrames"], early)) + "\n")
    compile_all(work, keys, lock)
    if lock:
        bad = 0
        for i, k in enumerate(keys):
            log = open(os.path.join(work, f"xsim{i}.log")).read()
            res = [ln for ln in log.splitlines() if ln.startswith("LOCK") or "Fatal" in ln]
            chk = Counter(re.sub(r"\(t=.*|\d+", "", ln) for ln in log.splitlines() if ln.startswith("Error: "))
            print(f"config {k}: {len(groups[k])} cases; " + "\n   ".join(res[-1:] + res[:5 if len(res) > 1 else 0]))
            for m, n in chk.items():
                print(f"   self-check, {n} times: {m}")
            bad += not (len(res) == 1 and res[0].endswith(" 0 differences"))
        print(f"lockstep: {len(keys)} configurations, {bad} with differences")
        return 1 if bad else 0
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
